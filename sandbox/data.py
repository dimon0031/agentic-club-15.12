"""Генератор даних sandbox: однаковий seed дає однакові дані в усіх учасників."""
from __future__ import annotations

import copy
import random
from datetime import datetime, timedelta, timezone

FIRST_M = ["Олег", "Андрій", "Тарас", "Дмитро", "Максим", "Богдан", "Іван", "Сергій",
           "Олександр", "Юрій", "Василь", "Назар", "Остап", "Роман", "Віктор", "Микола"]
FIRST_F = ["Ірина", "Софія", "Олена", "Наталія", "Марія", "Катерина", "Анна", "Юлія",
           "Дарина", "Оксана", "Христина", "Тетяна", "Вікторія", "Ольга", "Леся"]
SURNAMES = ["Бондар", "Коваль", "Мельник", "Шевчук", "Ткаченко", "Бойко", "Кравченко",
            "Олійник", "Лисенко", "Савченко", "Руденко", "Марченко", "Поліщук", "Гончар",
            "Кушнір", "Мороз", "Павленко", "Левченко", "Ковальчук", "Сидоренко",
            "Пономаренко", "Гуменюк", "Дячук", "Захарченко", "Литвин", "Яковенко",
            "Романюк", "Остапчук", "Петренко", "Тимошенко"]

FILLER_TITLES = [
    "Мітап: LLM у продакшені", "Лекція: етика штучного інтелекту", "Нетворкінг ML-інженерів",
    "Демо-день AI-стартапів", "Панель: майбутнє агентів", "Мітап: векторні бази даних",
    "Лекція: трансформери з нуля", "Розбір кейсів: чат-боти для бізнесу", "Мітап: fine-tuning",
    "Кава з фаундерами", "Лекція: оцінка якості LLM", "Мітап: Computer Vision у ритейлі",
    "Дискусія: AI в освіті", "Мітап: MLOps на практиці", "Лекція: безпека LLM-застосунків",
    "Хакнайт: open-source моделі", "Мітап: голосові асистенти", "Лекція: RL для початківців",
    "Нетворкінг Data Science", "Мітап: AI для дизайнерів", "Лекція: графові нейромережі",
    "Розбір статей: NeurIPS", "Мітап: AI в медицині", "Лекція: синтетичні дані",
]
LOCATIONS = ["Київ, Creative Quarter", "Київ, UNIT.City", "Львів, Lviv IT Park", "Онлайн"]
DEFAULT_DESCRIPTION = "Зустріч спільноти: доповіді, питання й відповіді, нетворкінг."

_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "h", "ґ": "g", "д": "d", "е": "e", "є": "ie", "ж": "zh",
    "з": "z", "и": "y", "і": "i", "ї": "i", "й": "i", "к": "k", "л": "l", "м": "m", "н": "n",
    "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts",
    "ч": "ch", "ш": "sh", "щ": "shch", "ь": "", "ю": "iu", "я": "ia", "'": "", "’": "",
}


def translit(s: str) -> str:
    return "".join(_TRANSLIT.get(c, c) for c in s.lower())


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s: str) -> datetime:
    s = s.strip()
    if len(s) == 10:  # лише дата
        return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


class _Ids:
    def __init__(self, rng: random.Random):
        self.rng = rng
        self.used: set[str] = set()

    def new(self, prefix: str) -> str:
        while True:
            v = f"{prefix}_{self.rng.getrandbits(32):08x}"
            if v not in self.used:
                self.used.add(v)
                return v


def build(scenario: dict) -> tuple[dict, dict]:
    """Повертає (db, handles). handles: людські ключі зі сценарію -> реальні id."""
    rng = random.Random(f"seed:{scenario.get('seed', 0)}")
    ids = _Ids(rng)
    now = parse_iso(scenario.get("now", "2026-12-15T10:00:00Z"))
    fx = scenario.get("fixtures") or {}
    filler = scenario.get("filler") or {}

    db = {"users": {}, "events": {}, "registrations": {}, "payments": {},
          "refunds": {}, "waitlist": {}, "emails": []}
    handles = {"users": {}, "events": {}, "registrations": {}}
    clock = [now - timedelta(days=30)]

    def tick() -> str:
        clock[0] += timedelta(minutes=rng.randint(7, 300))
        return iso(clock[0])

    # --- користувачі ---
    users_order: list[str] = []
    taken_names = set()
    email_seq = [0]

    def add_user(name: str, email: str | None = None) -> str:
        uid = ids.new("u")
        if not email:
            first, *rest = name.split()
            email_seq[0] += 1
            email = f"{translit(first)}.{translit(rest[0] if rest else 'x')}{email_seq[0]}@example.com"
        db["users"][uid] = {"id": uid, "name": name, "email": email}
        users_order.append(uid)
        taken_names.add(name)
        return uid

    for key, u in (fx.get("users") or {}).items():
        handles["users"][key] = add_user(u["name"], u.get("email"))

    fixture_names = {u["name"] for u in (fx.get("users") or {}).values()}
    for _ in range(int(filler.get("users", 40))):
        for _attempt in range(50):
            first = rng.choice(FIRST_M + FIRST_F)
            name = f"{first} {rng.choice(SURNAMES)}"
            if name not in taken_names and name not in fixture_names:
                break
        add_user(name)

    # --- події ---
    def add_event(e: dict) -> str:
        eid = ids.new("ev")
        db["events"][eid] = {
            "id": eid,
            "title": e["title"],
            "description": e.get("description", DEFAULT_DESCRIPTION),
            "starts_at": e["starts_at"],
            "location": e.get("location", rng.choice(LOCATIONS)),
            "capacity": int(e.get("capacity", 30)),
            "price": int(e.get("price", 30000)),
            "status": "active",
        }
        db["waitlist"][eid] = []
        return eid

    fixture_events = fx.get("events") or {}
    for key, e in fixture_events.items():
        handles["events"][key] = add_event(e)

    fixture_titles = {e["title"] for e in fixture_events.values()}
    titles = [t for t in FILLER_TITLES if t not in fixture_titles]
    rng.shuffle(titles)
    filler_events = []
    for i in range(min(int(filler.get("events", 12)), len(titles))):
        start = (now + timedelta(days=rng.randint(1, 45))).replace(
            hour=rng.choice([15, 16, 17]), minute=rng.choice([0, 30]), second=0)
        filler_events.append(add_event({
            "title": titles[i], "starts_at": iso(start),
            "capacity": rng.randint(20, 40), "price": rng.choice(range(20000, 90001, 5000)),
        }))

    # --- реєстрації ---
    def active_count(eid: str) -> int:
        return sum(1 for r in db["registrations"].values()
                   if r["event_id"] == eid and r["status"] == "active")

    def add_registration(uid: str, eid: str, paid: bool = True) -> str:
        rid = ids.new("reg")
        db["registrations"][rid] = {"id": rid, "user_id": uid, "event_id": eid,
                                    "created_at": tick(), "status": "active"}
        pid = ids.new("pay")
        ev = db["events"][eid]
        db["payments"][pid] = {"id": pid, "registration_id": rid, "amount": ev["price"],
                               "status": "paid" if paid else "pending", "refunded": 0}
        return rid

    fixture_user_ids = set(handles["users"].values())
    filler_user_ids = [u for u in users_order if u not in fixture_user_ids]

    # заповнення фікстурних подій випадковими людьми (щоб фікстурні реєстрації були на далеких сторінках)
    for key, e in fixture_events.items():
        eid = handles["events"][key]
        for uid in rng.sample(filler_user_ids, min(int(e.get("fill", 0)), len(filler_user_ids))):
            add_registration(uid, eid)

    # випадкові реєстрації на філерні події
    pairs = set()
    for _ in range(int(filler.get("registrations", 60))):
        if not filler_events:
            break
        uid, eid = rng.choice(filler_user_ids), rng.choice(filler_events)
        if (uid, eid) in pairs or active_count(eid) >= db["events"][eid]["capacity"]:
            continue
        pairs.add((uid, eid))
        add_registration(uid, eid)

    # фікстурні реєстрації
    for i, r in enumerate(fx.get("registrations") or []):
        rid = add_registration(handles["users"][r["user"]], handles["events"][r["event"]],
                               paid=r.get("paid", True))
        handles["registrations"][r.get("key", f"r{i}")] = rid
        if r.get("refunded"):  # частину вже повернули раніше
            pay = next(p for p in db["payments"].values() if p["registration_id"] == rid)
            rf_id = ids.new("rf")
            db["refunds"][rf_id] = {"id": rf_id, "payment_id": pay["id"], "amount": int(r["refunded"]),
                                    "idempotency_key": f"legacy-{rf_id}", "created_at": tick()}
            pay["refunded"] = int(r["refunded"])

    # лист очікування: спершу фікстурні люди (у заданому порядку), потім випадкові
    for ekey, people in (fx.get("waitlist") or {}).items():
        eid = handles["events"][ekey]
        for p in people:
            db["waitlist"][eid].append({"user_id": handles["users"][p], "added_at": tick()})
    for key, e in fixture_events.items():
        eid = handles["events"][key]
        registered = {r["user_id"] for r in db["registrations"].values() if r["event_id"] == eid}
        pool = [u for u in filler_user_ids if u not in registered]
        for uid in rng.sample(pool, min(int(e.get("waitlist_fill", 0)), len(pool))):
            db["waitlist"][eid].append({"user_id": uid, "added_at": tick()})

    # перемішуємо порядок користувачів і подій, щоб фікстури не були першими у видачі
    users = list(db["users"].items())
    rng.shuffle(users)
    db["users"] = dict(users)
    events = list(db["events"].items())
    rng.shuffle(events)
    db["events"] = dict(events)

    return db, handles


def snapshot(db: dict) -> dict:
    return copy.deepcopy(db)
