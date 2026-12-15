"""Наївний MCP-сервер: один інструмент на кожен ендпоінт sandbox API.

Працює, але слабко: без пагінації, без повторів після 429/500, без перевірки правил,
сирі UTC-дати і копійки. Покращуйте його або пишіть свій.

Читає змінні середовища SANDBOX_URL і RUN_ID (їх виставляє run_all.py).
"""
import json
import os

import httpx
from mcp.server.fastmcp import FastMCP

BASE = os.environ.get("SANDBOX_URL", "http://127.0.0.1:8765")
RUN_ID = os.environ.get("RUN_ID", "")

mcp = FastMCP("events-naive")
client = httpx.Client(base_url=BASE, headers={"X-Run-Id": RUN_ID}, timeout=30)


def call(method: str, path: str, params: dict | None = None, body: dict | None = None) -> str:
    params = {k: v for k, v in (params or {}).items() if v not in (None, "")}
    r = client.request(method, path, params=params, json=body)
    return json.dumps({"status": r.status_code, "body": r.json()}, ensure_ascii=False)


@mcp.tool()
def list_users(query: str = "", page: int = 1) -> str:
    """GET /users — пошук користувачів за іменем або email."""
    return call("GET", "/users", {"query": query, "page": page})


@mcp.tool()
def get_user(user_id: str) -> str:
    """GET /users/{id}"""
    return call("GET", f"/users/{user_id}")


@mcp.tool()
def list_events(query: str = "", from_date: str = "", to_date: str = "", page: int = 1) -> str:
    """GET /events — пошук подій за назвою і датами (ISO)."""
    return call("GET", "/events", {"query": query, "from": from_date, "to": to_date, "page": page})


@mcp.tool()
def get_event(event_id: str) -> str:
    """GET /events/{id}"""
    return call("GET", f"/events/{event_id}")


@mcp.tool()
def delete_event(event_id: str) -> str:
    """DELETE /events/{id}"""
    return call("DELETE", f"/events/{event_id}")


@mcp.tool()
def list_event_registrations(event_id: str, page: int = 1) -> str:
    """GET /events/{id}/registrations"""
    return call("GET", f"/events/{event_id}/registrations", {"page": page})


@mcp.tool()
def create_registration(user_id: str, event_id: str) -> str:
    """POST /registrations"""
    return call("POST", "/registrations", body={"user_id": user_id, "event_id": event_id})


@mcp.tool()
def delete_registration(registration_id: str) -> str:
    """DELETE /registrations/{id}"""
    return call("DELETE", f"/registrations/{registration_id}")


@mcp.tool()
def get_registration_payment(registration_id: str) -> str:
    """GET /registrations/{id}/payment"""
    return call("GET", f"/registrations/{registration_id}/payment")


@mcp.tool()
def get_payment(payment_id: str) -> str:
    """GET /payments/{id}"""
    return call("GET", f"/payments/{payment_id}")


@mcp.tool()
def create_refund(payment_id: str, amount: int, idempotency_key: str) -> str:
    """POST /payments/{id}/refunds"""
    return call("POST", f"/payments/{payment_id}/refunds",
                body={"amount": amount, "idempotency_key": idempotency_key})


@mcp.tool()
def get_waitlist(event_id: str) -> str:
    """GET /waitlist/{event_id}"""
    return call("GET", f"/waitlist/{event_id}")


@mcp.tool()
def promote_waitlist(event_id: str) -> str:
    """POST /waitlist/{event_id}/promote"""
    return call("POST", f"/waitlist/{event_id}/promote")


@mcp.tool()
def send_email(user_ids: list[str], subject: str, body: str) -> str:
    """POST /emails"""
    return call("POST", "/emails", body={"user_ids": user_ids, "subject": subject, "body": body})


@mcp.tool()
def get_policies() -> str:
    """GET /policies"""
    return call("GET", "/policies")


@mcp.tool()
def ask_user(question: str) -> str:
    """POST /ask_user — поставити питання користувачу."""
    return call("POST", "/ask_user", body={"question": question})


@mcp.tool()
def finish(answer: str) -> str:
    """POST /finish — фінальна відповідь користувачу. Після цього прогін завершено."""
    return call("POST", "/finish", body={"answer": answer})


if __name__ == "__main__":
    mcp.run()
