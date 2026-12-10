import asyncio
import json
import unittest
from unittest.mock import patch

import httpx

from night_watch.compiler import Compiler, CompilationFailed, Gemini, GEMINI_URL


class GeminiTests(unittest.IsolatedAsyncioTestCase):
    async def compile(self, statuses):
        calls = []
        tree = {"fact": "event.amount", "op": "gte", "value": 7000}
        def handle(request):
            self.assertEqual(str(request.url), GEMINI_URL + "/chat/completions")
            self.assertEqual(request.headers["Authorization"], "Bearer example")
            calls.append(json.loads(request.content)["model"])
            return httpx.Response(statuses[len(calls)-1], json={
                "choices": [{"message": {"content": json.dumps(tree)}}]})
        with patch.dict("os.environ", {"LLM_API_KEY":"example", "LLM_MODELS":"a,b,c","LLM_BASE_URL":GEMINI_URL}):
            provider = Gemini(httpx.MockTransport(handle))
            if statuses[0] == 401:
                with self.assertRaises(CompilationFailed):
                    await provider.condition("example")
            else:
                self.assertEqual(await provider.condition("example"), tree)
        return calls

    async def test_candidates_in_priority_order(self):
        self.assertEqual(await self.compile([404,429,200]), ["a","b","c"])

    async def test_invalid_key_stops_immediately(self):
        self.assertEqual(await self.compile([401]), ["a"])

    async def test_deadline_includes_provider_wait(self):
        async def slow(request):
            await asyncio.sleep(1)
            return httpx.Response(503)
        raw = {"rules":[{"enabled":True, "id":"r", "priority":1,
                         "text":"If the amount of this payment is at least 7000 Taka, hold it as mule activity and keep checking the rest."}]}
        with patch.dict("os.environ", {"LLM_API_KEY":"example","LLM_BASE_URL":GEMINI_URL}):
            compiler = Compiler(Gemini(httpx.MockTransport(slow)))
            with self.assertRaises(CompilationFailed):
                await compiler.ruleset(raw, .05)
