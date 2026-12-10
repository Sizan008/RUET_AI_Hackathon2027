"""Replay the organizer's Night 0 sample and compare every graded reply."""
import asyncio
import json
import unittest
from pathlib import Path

import httpx

from night_watch.main import create_app

FIXTURE = Path(__file__).parent / "fixtures" / "night_0.json"


def graded(body):
    # The problem statement says the explanation is not scored.
    return {k: v for k, v in body.items() if k != "explanation"}


class NightZeroReplay(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.night = json.loads(FIXTURE.read_text())
        self.by_seq = {d["event"]["seq"]: d for d in self.night["deliveries"]}
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://local")
        self.addAsyncCleanup(self.client.aclose)

    def plan(self):
        """Send groups: an out-of-order wave is one group in its listed order."""
        waves = {s: w["order"] for w in self.night["waves"] if w["kind"] == "ooo" for s in w["order"]}
        groups, seen = [], set()
        for d in self.night["deliveries"]:
            seq = d["event"]["seq"]
            if seq not in seen:
                group = waves.get(seq, [seq])
                groups.append(group)
                seen.update(group)
        return groups

    def check(self, seq, response):
        expected = self.by_seq[seq]
        with self.subTest(seq=seq, type=expected["event"]["type"]):
            self.assertEqual(response.status_code, expected["status"])
            self.assertEqual(graded(response.json()), graded(expected["body"]))
            if "explanation" in expected["body"]:
                self.assertIsInstance(response.json().get("explanation"), str)

    async def test_replay_matches_expected_replies(self):
        for group in self.plan():
            tasks = []
            for seq in group:
                tasks.append(asyncio.create_task(self.client.post("/decide", json=self.by_seq[seq]["event"])))
                await asyncio.sleep(0.02)  # keep the wave's arrival order
            for seq, response in zip(group, await asyncio.gather(*tasks)):
                self.check(seq, response)
        # Every delivery again: duplicates must get the stored reply.
        for seq in sorted(self.by_seq):
            self.check(seq, await self.client.post("/decide", json=self.by_seq[seq]["event"]))
