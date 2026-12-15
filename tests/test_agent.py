import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

from agent_example.agent import execute_tool, fallback_answer, llm, unpack


class AgentTests(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_arguments_do_not_call_tools(self):
        session = SimpleNamespace(call_tool=AsyncMock())
        for raw in ("{broken", "[]", "null", "123"):
            result = await execute_tool(session, {"finish"}, "finish", raw)
            self.assertFalse(result["ok"])
        session.call_tool.assert_not_called()

    async def test_unknown_tool_is_rejected(self):
        session = SimpleNamespace(call_tool=AsyncMock())
        result = await execute_tool(session, {"finish"}, "delete_everything", "{}")
        self.assertFalse(result["ok"])
        session.call_tool.assert_not_called()

    async def test_mcp_failure_is_not_success(self):
        session = SimpleNamespace(call_tool=AsyncMock(side_effect=RuntimeError("broken")))
        result = await execute_tool(session, {"finish"}, "finish", '{"answer":"hello"}')
        self.assertFalse(result["ok"])
        self.assertFalse(result["retryable"])

    def test_invalid_or_error_tool_response(self):
        for text, flag in (("broken", False), ('{"status":500}', False), ('{"ok":true}', True)):
            result = unpack(SimpleNamespace(content=[SimpleNamespace(text=text)], isError=flag))
            self.assertFalse(result["ok"])

    async def test_llm_transient_failure_retries(self):
        statuses = [429, 500, 200]
        def handler(request):
            status = statuses.pop(0)
            return httpx.Response(status, headers={"Retry-After": "0"},
                                  json={"choices": [{"message": {"content": "done"}}]})
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            result = await llm(client, [], [], "test-not-real", time.monotonic() + 10)
        self.assertEqual(result["content"], "done")
        self.assertFalse(statuses)

    async def test_llm_auth_error_fails_without_retry(self):
        count = 0
        def handler(request):
            nonlocal count
            count += 1
            return httpx.Response(401, json={"error": "unauthorized"})
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with self.assertRaises(RuntimeError):
                await llm(client, [], [], "test-not-real", time.monotonic() + 10)
        self.assertEqual(count, 1)

    async def test_llm_deadline_prevents_call(self):
        client = SimpleNamespace(post=AsyncMock())
        with self.assertRaises(RuntimeError):
            await llm(client, [], [], "test-not-real", time.monotonic() - 1)
        client.post.assert_not_called()

    async def test_llm_invalid_json_exhausts_retries(self):
        count = 0
        def handler(request):
            nonlocal count
            count += 1
            return httpx.Response(200, text="bad json")
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with patch("agent_example.agent.asyncio.sleep", new=AsyncMock()):
                with self.assertRaises(RuntimeError):
                    await llm(client, [], [], "test-not-real", time.monotonic() + 100)
        self.assertEqual(count, 4)

    def test_fallback_reports_only_verified_steps(self):
        receipt = "Повернуто 450 грн."
        answer = fallback_answer([receipt, receipt])
        self.assertEqual(answer.count(receipt), 1)
        self.assertIn("не підтверджені", answer)
        self.assertNotIn("реєстрацію скасовано", answer)


if __name__ == "__main__":
    unittest.main()
