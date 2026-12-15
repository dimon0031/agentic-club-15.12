"""Проганяє агента по сценаріях і зберігає логи sandbox для оцінки.

  python run_all.py                                   # публічні сценарії, базовий агент
  python run_all.py --agent "python my_agent.py"      # свій агент
  python run_all.py --only pub-02                     # один сценарій
  python run_all.py -j 8                              # 8 прогонів паралельно (за замовчуванням 4)
  python run_all.py --set final --repeat 2            # фінальний набір (за ~35–40 хв до кінця)
  python run_all.py --serve pub-02                    # лише підняти sandbox для ручних експериментів
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import socket
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import uvicorn

from sandbox import server
from scenarios_io import load_set

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent
DEFAULT_AGENT = "python agent_example/agent.py"


def free_port(preferred: int = 8765) -> int:
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", preferred))
        except OSError:
            s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_sandbox(port: int) -> str:
    # Якщо порт встиг зайняти інший run_all (запуск одночасно), пробуємо випадковий.
    for _ in range(5):
        srv = uvicorn.Server(uvicorn.Config(server.app, host="127.0.0.1", port=port,
                                            log_level="critical"))
        thread = threading.Thread(target=srv.run, daemon=True)
        thread.start()
        while not srv.started and thread.is_alive():
            time.sleep(0.05)
        if srv.started:
            return f"http://127.0.0.1:{port}"
        port = free_port(0)
    sys.exit("Не вдалося підняти sandbox: усі спроби зайняти порт невдалі.")


def kill_tree(proc: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    else:
        proc.kill()


def agent_argv(cmd: str) -> list[str]:
    argv = shlex.split(cmd.replace("\\", "/"))
    if argv and argv[0] in ("python", "python3", "py"):
        argv[0] = sys.executable
    return argv


def run_one(sc: dict, repeat: int, url: str, cmd: str, timeout: int, log_path: Path) -> dict:
    run = server.create_run(sc, repeat)
    env = dict(os.environ, TASK=sc["task"], SANDBOX_URL=url, RUN_ID=run.id,
               PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    t0 = time.time()
    timed_out = False
    with open(log_path, "w", encoding="utf-8") as log:
        proc = subprocess.Popen(agent_argv(cmd), cwd=ROOT, env=env, stdout=log,
                                stderr=subprocess.STDOUT)
        try:
            exit_code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_tree(proc)
            timed_out, exit_code = True, None
    res = run.result()
    res.update({"duration_s": round(time.time() - t0, 1), "timed_out": timed_out,
                "exit_code": exit_code, "agent": cmd, "model": os.environ.get("MODEL")})
    server.RUNS.pop(run.id, None)
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default="public", help="public | final | шлях до теки з yaml")
    ap.add_argument("--agent", default=os.environ.get("AGENT_CMD", DEFAULT_AGENT))
    ap.add_argument("--only", help="id сценарію (або кілька через кому)")
    ap.add_argument("--repeat", type=int, default=None, help="скільки разів проганяти (final: 2)")
    ap.add_argument("--timeout", type=int, default=240, help="секунд на один прогін")
    ap.add_argument("--out", default=None, help="куди писати результати")
    ap.add_argument("--serve", metavar="SCENARIO_ID", help="підняти sandbox з цим сценарієм і чекати")
    ap.add_argument("-j", "--jobs", type=int, default=int(os.environ.get("JOBS", 4)),
                    help="скільки прогонів паралельно (за замовчуванням 4)")
    args = ap.parse_args()

    scenarios = load_set(args.set)
    if args.only or args.serve:
        wanted = set((args.only or args.serve).split(","))
        scenarios = [s for s in scenarios if s["id"] in wanted]
        if not scenarios:
            sys.exit(f"Немає сценаріїв {wanted} у наборі {args.set}")

    url = start_sandbox(free_port())

    if args.serve:
        run = server.create_run(scenarios[0])
        print(f"Sandbox: {url}\nRUN_ID={run.id}\nTASK={scenarios[0]['task']}")
        print(f'Приклад: curl -H "X-Run-Id: {run.id}" "{url}/policies"')
        print("Ctrl+C щоб зупинити.")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            return

    is_final = args.set == "final"
    repeat = args.repeat or (2 if is_final else 1)
    out = Path(args.out) if args.out else (ROOT / ("submission/final" if is_final else f"results/{Path(args.set).name}"))
    (out / "logs").mkdir(parents=True, exist_ok=True)

    jobs = [(s, r) for s in scenarios for r in range(1, repeat + 1)]
    workers = max(1, min(args.jobs, len(jobs)))
    print(f"Sandbox: {url} | агент: {args.agent} | прогонів: {len(jobs)}, паралельно {workers}"
          f" | результати: {out}", flush=True)
    t_start = time.time()

    def work(job):
        sc, r = job
        name = f"{sc['id']}__r{r}"
        res = run_one(sc, r, url, args.agent, args.timeout, out / "logs" / f"{name}.log")
        (out / f"{name}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
        return name, res

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for i, fut in enumerate(as_completed([pool.submit(work, j) for j in jobs]), 1):
            name, res = fut.result()
            elapsed = time.time() - t_start
            eta = elapsed / i * (len(jobs) - i)
            flag = "TIMEOUT" if res["timed_out"] else ("OVER LIMIT" if res["over_limit"] else
                                                         ("ok" if res["finished"] else "без finish"))
            print(f"[{i}/{len(jobs)}] {name}: {res['duration_s']}s, викликів API {len(res['calls'])}, {flag}"
                  f" | минуло {elapsed:.0f}s, лишилось ~{eta:.0f}s", flush=True)

    if all("checks" in s for s in scenarios):
        import score
        score.report(scenarios, out, repeats=repeat)
    else:
        print("Перевірок у цьому наборі немає: бал порахують організатори.")


if __name__ == "__main__":
    main()
