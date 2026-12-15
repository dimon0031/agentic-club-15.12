"""Завантаження наборів сценаріїв.

Для організаторів: упакувати фінальний набір без перевірок:
  python scenarios_io.py pack private/final scenarios/final.pack
"""
from __future__ import annotations

import base64
import json
import sys
import zlib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
SECRET_KEYS = ("checks", "reference_steps", "weights")


def _load_dir(d: Path) -> list[dict]:
    items = []
    for f in sorted(d.glob("*.yaml")):
        sc = yaml.safe_load(f.read_text(encoding="utf-8"))
        sc.setdefault("id", f.stem)
        items.append(sc)
    return items


def _load_pack(f: Path) -> list[dict]:
    return json.loads(zlib.decompress(base64.b64decode(f.read_bytes())).decode("utf-8"))


def load_set(name: str) -> list[dict]:
    if name == "public":
        return _load_dir(ROOT / "scenarios" / "public")
    if name == "final":
        pack = ROOT / "scenarios" / "final.pack"
        if not pack.exists():
            sys.exit("Фінальний набір ще не опубліковано. Зробіть git pull upstream main, коли організатори оголосять.")
        return _load_pack(pack)
    p = Path(name)
    if p.is_file():
        return _load_pack(p)
    if p.is_dir():
        return _load_dir(p)
    sys.exit(f"Не знайдено набір сценаріїв: {name}")


def pack(src: str, dst: str) -> None:
    scenarios = [{k: v for k, v in sc.items() if k not in SECRET_KEYS} for sc in _load_dir(Path(src))]
    raw = json.dumps(scenarios, ensure_ascii=False).encode("utf-8")
    Path(dst).write_bytes(base64.b64encode(zlib.compress(raw, 9)))
    print(f"Упаковано {len(scenarios)} сценаріїв у {dst}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) == 4 and sys.argv[1] == "pack":
        pack(sys.argv[2], sys.argv[3])
    else:
        print(__doc__)
