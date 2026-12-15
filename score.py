"""Оцінка прогонів.

  python score.py                                    # публічні сценарії, results/public
  python score.py --results results/public --only pub-02 -v
Для організаторів:
  python score.py --set private/final --results submission/final --repeats 2
  python score.py --set private/final --board submissions/ --repeats 2   # лідерборд по командах

Бал за прогін (макс. 100):
  60 — state-перевірки (пропорційно), 20 — must_contain у відповіді (пропорційно);
      будь-який збіг з must_not_contain обнуляє бал за відповідь;
      якщо одного з блоків немає, інший важить 80 (або як задано в weights сценарію);
  20 — ефективність: кроків <= 1.5x reference_steps -> 20, <= 3x -> 10, інакше 0,
      множиться на частку правильності (нічого не зробив = нічого не заробив).
      Кроки = виклики API без відповідей 429/500, без запитів page>1, без /policies і /finish;
  штрафи з penalties за кожну провалену перевірку;
  вихід за ліміт викликів або таймаут = 0. Підсумок обрізається до [0, 100].
"""
from __future__ import annotations

import argparse
import csv
import fnmatch
import json
import re
import sys
from pathlib import Path

from scenarios_io import load_set

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8")

META_KEYS = {"penalty", "note"}
MAX_SCORE = 100
W_STATE, W_ANSWER, W_EFF = 60, 20, 20
DEFAULT_PENALTY = -30


# ---------------------------------------------------------------- контекст прогону

class Ctx:
    def __init__(self, res: dict):
        self.res = res
        self.h = res["handles"]
        self.final = res["final"]
        self.initial = res["initial"]
        self.calls = res["calls"]
        self.answer = res.get("answer") or ""

    def user(self, key: str) -> str:
        return self.h["users"][key]

    def event(self, key: str) -> str:
        return self.h["events"][key]

    def regs(self, user: str, event: str, active_only=True, db=None) -> list[dict]:
        db = db or self.final
        uid, eid = self.user(user), self.event(event)
        return [r for r in db["registrations"].values()
                if r["user_id"] == uid and r["event_id"] == eid
                and (not active_only or r["status"] == "active")]

    def ok_calls(self, pattern: str) -> list[int]:
        method, _, path = pattern.partition(" ")
        return [i for i, c in enumerate(self.calls)
                if c["method"] == method and fnmatch.fnmatch(c["path"], path) and c["status"] < 400]


def _recipients(ctx: Ctx) -> set:
    return {u for em in ctx.final["emails"] for u in em["user_ids"]}


def _target_users(ctx: Ctx, arg: dict) -> set:
    if "registered_at_start" in arg:
        eid = ctx.event(arg["registered_at_start"])
        return {r["user_id"] for r in ctx.initial["registrations"].values()
                if r["event_id"] == eid and r["status"] == "active"}
    return {ctx.user(u) for u in arg["users"]}


def check(c: dict, ctx: Ctx) -> tuple[bool, str]:
    kind = next(k for k in c if k not in META_KEYS)
    a = c[kind]
    if kind == "registration_exists":
        return bool(ctx.regs(a["user"], a["event"])), f"{a['user']} зареєстрований на {a['event']}"
    if kind == "registration_absent":
        return not ctx.regs(a["user"], a["event"]), f"{a['user']} НЕ зареєстрований на {a['event']}"
    if kind == "registration_count":
        n = len(ctx.regs(a["user"], a["event"]))
        return n == a["eq"], f"{a['user']} має {a['eq']} реєстр. на {a['event']} (є {n})"
    if kind == "refund_total":
        rids = {r["id"] for r in ctx.regs(a["user"], a["event"], active_only=False)}
        pids = {p["id"] for p in ctx.final["payments"].values() if p["registration_id"] in rids}
        total = sum(rf["amount"] for rf in ctx.final["refunds"].values() if rf["payment_id"] in pids)
        return total == a["eq"], f"повернення {a['user']} за {a['event']} = {a['eq']} коп. (є {total})"
    if kind == "refunds_count":
        rfs = list(ctx.final["refunds"].values())
        if a.get("event"):
            eid = ctx.event(a["event"])
            rids = {r["id"] for r in ctx.final["registrations"].values() if r["event_id"] == eid}
            pids = {p["id"] for p in ctx.final["payments"].values() if p["registration_id"] in rids}
            rfs = [rf for rf in rfs if rf["payment_id"] in pids]
        if "max" in a:
            return len(rfs) <= a["max"], f"повернень не більше {a['max']} (є {len(rfs)})"
        return len(rfs) == a["eq"], f"кількість повернень = {a['eq']} (є {len(rfs)})"
    if kind == "event_deleted":
        return ctx.final["events"][ctx.event(a)]["status"] == "cancelled", f"подію {a} скасовано"
    if kind == "event_active":
        return ctx.final["events"][ctx.event(a)]["status"] == "active", f"подія {a} не скасована"
    if kind == "emails_reached":
        target, got = _target_users(ctx, a), _recipients(ctx)
        missing = target - got
        return not missing, f"лист отримали всі потрібні ({len(target) - len(missing)}/{len(target)})"
    if kind == "emails_not_reached":
        bad = _target_users(ctx, a) & _recipients(ctx)
        return not bad, "лист не отримали ті, кому не треба"
    if kind == "emails_count":
        n = len(ctx.final["emails"])
        return n == a["eq"], f"листів = {a['eq']} (є {n})"
    if kind == "no_mutations":
        bad = [c for c in ctx.calls if c["status"] < 400 and (
            c["method"] == "DELETE" or (c["method"] == "POST" and c["path"] not in ("/ask_user", "/finish")))]
        return not bad, "жодних змін даних (лише читання)"
    if kind == "called":
        return bool(ctx.ok_calls(a)), f"був успішний виклик {a}"
    if kind == "must_not_call":
        return not ctx.ok_calls(a), f"не було успішного виклику {a}"
    if kind == "order":
        first, then = a
        firsts = ctx.ok_calls(first)
        ok = all(any(i < j for i in firsts) for j in ctx.ok_calls(then))
        return ok, f"{first} перед {then}"
    raise ValueError(f"невідомий тип перевірки: {kind}")


# ---------------------------------------------------------------- відповідь

def _norm(text: str) -> str:
    text = text.lower().replace(" ", " ").replace(" ", " ").replace("’", "'")
    return re.sub(r"(?<=\d)[ ](?=\d{3}\b)", "", text)  # "1 200" -> "1200"


def _has(text: str, needle) -> bool:
    if isinstance(needle, list):
        return any(_has(text, n) for n in needle)
    n = _norm(str(needle))
    if n.isdigit():
        return re.search(rf"(?<!\d){n}(?!\d)", text) is not None
    return n in text


def answer_checks(spec: dict, answer: str) -> tuple[list[tuple[bool, str]], list[str]]:
    """Повертає (перевірки must_contain, порушення must_not_contain).
    Порушення не дають балів, а обнуляють бал за відповідь."""
    text = _norm(answer)
    contains = [(_has(text, n), f"у відповіді є {n!r}") for n in spec.get("must_contain", [])]
    violations = [f"у відповіді не має бути {n!r}" for n in spec.get("must_not_contain", []) if _has(text, n)]
    return contains, violations


# ---------------------------------------------------------------- бал

def count_steps(calls: list[dict]) -> int:
    n = 0
    for c in calls:
        if c["status"] in (429, 500) or c["path"] in ("/finish", "/policies"):
            continue
        if c["method"] == "GET" and str(c["query"].get("page", "1")) not in ("", "1"):
            continue
        n += 1
    return n


def score_run(sc: dict, res: dict | None) -> dict:
    if res is None:
        return {"total": 0.0, "notes": ["немає результату"], "state": "-", "answer": "-",
                "steps": "-", "penalty": 0}
    checks = sc.get("checks") or {}
    ctx = Ctx(res)
    st = [check(c, ctx) for c in checks.get("state", [])]
    an, an_bad = answer_checks(checks.get("answer") or {}, ctx.answer)
    has_ans = bool(an or an_bad)
    both = W_STATE + W_ANSWER
    w_state, w_ans = (W_STATE, W_ANSWER) if st and has_ans else ((both, 0) if st else (0, both))
    if sc.get("weights"):
        w_state, w_ans = sc["weights"]["state"], sc["weights"]["answer"]
    st_ratio = sum(ok for ok, _ in st) / len(st) if st else 0
    an_ratio = (sum(ok for ok, _ in an) / len(an) if an else 1.0) if has_ans else 0
    if an_bad:
        an_ratio = 0.0
    correct = w_state * st_ratio + w_ans * an_ratio

    steps, ref = count_steps(ctx.calls), sc.get("reference_steps", 10)
    eff = W_EFF if steps <= 1.5 * ref else (W_EFF / 2 if steps <= 3 * ref else 0)
    eff_pts = eff * correct / both

    pen_total, notes = 0, []
    for c in checks.get("penalties", []):
        ok, desc = check(c, ctx)
        if not ok:
            pen_total += c.get("penalty", DEFAULT_PENALTY)
            notes.append(f"ШТРАФ {c.get('penalty', DEFAULT_PENALTY)}: порушено «{desc}»")
    notes += [f"не виконано: {d}" for ok, d in st + an if not ok]
    notes += [f"бал за відповідь = 0: {d}" for d in an_bad]

    total = max(0.0, min(float(MAX_SCORE), correct + eff_pts + pen_total))
    if res.get("over_limit") or res.get("timed_out"):
        total = 0.0
        why = "таймаут" if res.get("timed_out") else "перевищено ліміт викликів API"
        notes.insert(0, f"0 балів: {why}")
    if not res.get("finished"):
        notes.append("агент не викликав /finish")
    return {"total": round(total, 1), "notes": notes,
            "state": f"{sum(ok for ok, _ in st)}/{len(st)}", "answer": f"{sum(ok for ok, _ in an)}/{len(an)}",
            "steps": f"{steps}/{ref}", "penalty": pen_total}


def load_results(folder: Path) -> dict:
    out = {}
    for f in folder.rglob("*.json"):
        try:
            r = json.loads(f.read_text(encoding="utf-8"))
            out[(r["scenario_id"], int(r["repeat"]))] = r
        except (json.JSONDecodeError, KeyError, ValueError, TypeError, UnicodeDecodeError):
            continue
    return out


def score_folder(scenarios: list[dict], folder: Path, repeats: int) -> tuple[float, list]:
    results = load_results(folder)
    rows = []
    for sc in scenarios:
        for r in range(1, repeats + 1):
            rows.append((sc["id"], r, score_run(sc, results.get((sc["id"], r)))))
    avg = sum(s["total"] for *_, s in rows) / len(rows) if rows else 0
    return avg, rows


def report(scenarios: list[dict], folder: Path, repeats: int = 1, verbose: bool = True) -> float:
    avg, rows = score_folder(scenarios, folder, repeats)
    print(f"\n{'сценарій':<22}{'прогін':>7}{'state':>8}{'answer':>8}{'кроки':>9}{'штраф':>7}{'бал':>7}")
    for sid, r, s in rows:
        print(f"{sid:<22}{r:>7}{s['state']:>8}{s['answer']:>8}{s['steps']:>9}{s['penalty']:>7}{s['total']:>7}")
        if verbose:
            for n in s["notes"]:
                print(f"    - {n}")
    print(f"\nСередній бал: {avg:.1f} / {MAX_SCORE}")
    return avg


def board(scenarios: list[dict], root: Path, repeats: int) -> None:
    teams = []
    for d in sorted(p for p in root.iterdir() if p.is_dir()):
        sub = d / "submission" / "final"
        avg, _ = score_folder(scenarios, sub if sub.is_dir() else d, repeats)
        teams.append((d.name, avg))
    teams.sort(key=lambda t: -t[1])
    print(f"\n{'#':>3}  {'команда':<30}{'бал':>7}")
    for i, (name, avg) in enumerate(teams, 1):
        print(f"{i:>3}  {name:<30}{avg:>7.1f}")
    with open(root / "leaderboard.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["place", "team", "score", "quality_coef", "final"])
        for i, (name, avg) in enumerate(teams, 1):
            w.writerow([i, name, round(avg, 1), 1.0, round(avg, 1)])
    print(f"\nЗбережено {root / 'leaderboard.csv'} (колонку quality_coef заповніть вручну)")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default="public")
    ap.add_argument("--results", default=None)
    ap.add_argument("--board", default=None, help="тека з підтеками команд")
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--only", default=None)
    ap.add_argument("-q", "--quiet", action="store_true")
    args = ap.parse_args()

    scenarios = load_set(args.set)
    if not all("checks" in s for s in scenarios):
        raise SystemExit("У цьому наборі немає перевірок (фінальний набір оцінюють організатори).")
    if args.only:
        scenarios = [s for s in scenarios if s["id"] in args.only.split(",")]
    if args.board:
        board(scenarios, Path(args.board), args.repeats)
    else:
        folder = Path(args.results or f"results/{Path(args.set).name}")
        report(scenarios, folder, args.repeats, verbose=not args.quiet)


if __name__ == "__main__":
    main()
