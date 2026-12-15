"""Read-only validation of run completeness, budgets, penalties and score."""
import argparse
import json
import sys
from pathlib import Path

from scenarios_io import load_set
from score import score_run


def verify(scenarios, folder, repeats, min_score=None):
    expected = {(sc["id"], repeat) for sc in scenarios for repeat in range(1, repeats + 1)}
    found, problems, scores, durations, calls = {}, [], [], [], []
    for path in sorted(folder.glob("*.json")):
        try:
            result = json.loads(path.read_text(encoding="utf-8"))
            key = (result["scenario_id"], result["repeat"])
            if key in found:
                problems.append(f"Дублікат {key}: {path.name}")
            found[key] = result
        except (ValueError, KeyError, TypeError) as exc:
            problems.append(f"Невалідний файл {path.name}: {type(exc).__name__}")
    for key in sorted(expected - found.keys()):
        problems.append(f"Немає результату {key}")
    for key in sorted(found.keys() - expected):
        problems.append(f"Зайвий результат {key}; використайте окрему папку набору")
    indexed = {sc["id"]: sc for sc in scenarios}
    for key in sorted(expected & found.keys()):
        result = found[key]
        log = result.get("calls") or []
        if not result.get("finished") or not result.get("answer", "").strip():
            problems.append(f"{key}: немає завершення з відповіддю")
        if result.get("timed_out") or result.get("over_limit") or result.get("exit_code") != 0:
            problems.append(f"{key}: таймаут, перевищення бюджету або помилка процесу")
        duration = result.get("duration_s", 0)
        if duration > 240 or len(log) > 80:
            problems.append(f"{key}: перевищено 240 секунд або 80 API-викликів")
        if not any(c["path"] == "/finish" and c["status"] < 400 for c in log):
            problems.append(f"{key}: немає успішного /finish у журналі")
        durations.append(duration)
        calls.append(len(log))
        sc = indexed[key[0]]
        if "checks" in sc:
            score = score_run(sc, result)
            scores.append(score["total"])
            if score["penalty"]:
                problems.append(f"{key}: штраф {score['penalty']}")
    average = sum(scores) / len(scores) if scores else None
    if min_score is not None and (average is None or average < min_score):
        problems.append(f"Середній бал {average} нижчий за {min_score} або недоступний")
    summary = {"expected": len(expected), "found": len(expected & found.keys()),
               "average_score": round(average, 2) if average is not None else None,
               "max_duration_s": max(durations, default=0), "max_api_calls": max(calls, default=0),
               "problems": problems}
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--set", default="public")
    parser.add_argument("--results", default="results/public")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--min-score", type=float)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    summary = verify(load_set(args.set), Path(args.results), args.repeats, args.min_score)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return int(bool(summary["problems"]))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
