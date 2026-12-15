"""Базовий (слабкий) агент: LLM через OpenRouter + інструменти з MCP-сервера.

run_all.py запускає цей файл як окремий процес і передає змінні середовища:
  TASK         — повідомлення користувача
  SANDBOX_URL  — адреса sandbox API
  RUN_ID       — id прогону (заголовок X-Run-Id)
Агент мусить завершити роботу викликом інструмента finish (POST /finish).

Можна змінювати все: промпт, цикл, MCP-сервер (MCP_COMMAND), модель (з дозволених).
"""
import asyncio
import json
import os
import sys
import time
from pathlib import Path

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent.parent
MODEL = os.environ.get("MODEL", "google/gemma-4-31b-it-20260402")
# свій MCP-сервер можна підставити без правок коду: MCP_SERVER=my_mcp/server.py
MCP_COMMAND = [sys.executable, str(ROOT / os.environ.get("MCP_SERVER", "naive_mcp/server.py"))]
MAX_TURNS = 25

SYSTEM_PROMPT = (
    "Ти агент підтримки сервісу подій. Виконай запит користувача за допомогою інструментів. "
    "Коли закінчиш, обов'язково виклич finish з відповіддю користувачу українською."
)


def api_key() -> str:
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        key = (ROOT / "key.txt").read_text(encoding="utf-8").strip()
    return key


HTTP = httpx.Client(timeout=60)  # один клієнт на процес: нове з'єднання і TLS на кожен виклик — це повільно


def llm(messages: list, tools: list) -> dict:
    """Виклик моделі з повторами: ключ спільний, тож 429 від OpenRouter — нормальна річ."""
    for attempt in range(8):
        wait = min(2 * (attempt + 1), 10)
        try:
            r = HTTP.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key()}"},
                json={"model": MODEL, "messages": messages, "tools": tools, "temperature": 0.2},
            )
            if r.status_code == 429:
                wait = float(r.headers.get("Retry-After") or wait)
            data = r.json()
            if "choices" in data:
                return data["choices"][0]["message"]
            print("LLM error:", r.status_code, json.dumps(data, ensure_ascii=False)[:300], flush=True)
        except Exception as e:  # мережа, таймаут, не-JSON
            print("LLM exception:", e, flush=True)
        time.sleep(wait)
    raise RuntimeError("LLM недоступна")


async def main() -> None:
    task = os.environ["TASK"]
    params = StdioServerParameters(command=MCP_COMMAND[0], args=MCP_COMMAND[1:], env=dict(os.environ))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            mcp_tools = (await session.list_tools()).tools
            tools = [{"type": "function", "function": {
                "name": t.name, "description": t.description or "", "parameters": t.inputSchema}}
                for t in mcp_tools]

            messages = [{"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": task}]
            for turn in range(MAX_TURNS):
                try:
                    msg = llm(messages, tools)
                except RuntimeError as e:
                    await session.call_tool("finish", {"answer": "Вибачте, сервіс тимчасово недоступний."})
                    print("finish (LLM down):", e, flush=True)
                    return
                calls = msg.get("tool_calls") or []
                messages.append({"role": "assistant", "content": msg.get("content") or "",
                                 **({"tool_calls": calls} if calls else {})})
                if not calls:
                    # модель відповіла текстом без інструментів — вважаємо це фінальною відповіддю
                    await session.call_tool("finish", {"answer": msg.get("content") or ""})
                    print("finish (text):", (msg.get("content") or "")[:200], flush=True)
                    return
                for c in calls:
                    name = c["function"]["name"]
                    try:
                        args = json.loads(c["function"].get("arguments") or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    res = await session.call_tool(name, args)
                    text = "".join(getattr(x, "text", "") for x in res.content)
                    print(f"[{turn}] {name}({json.dumps(args, ensure_ascii=False)[:150]}) -> {text[:150]}", flush=True)
                    messages.append({"role": "tool", "tool_call_id": c["id"], "content": text})
                    if name == "finish":
                        return
            await session.call_tool("finish", {"answer": "Не встиг виконати запит."})


if __name__ == "__main__":
    asyncio.run(main())
