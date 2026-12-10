import asyncio
import unittest
from time import monotonic

import httpx

from night_watch.main import create_app


RULES = {"version": "v1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}
CUSTOMER = {"id": "C1", "segment": "GENERAL", "age_band": "26-35", "avg_monthly_out": 50,
            "home_geo": "Dhaka", "account_age_days": 2, "last_active_days": 1}
PAYEE = {"account_id": "X", "bank": "B", "name": "P"}


def event(seq, kind="ANALYST_VERDICT", session="S", **fields):
    timestamp = f"2026-12-10T20:00:{seq:02}+06:00"
    if kind == "ANALYST_VERDICT":
        fields = {"ref_seq": 1, "verdict": "LEGIT", **fields}
    return {"session_id": session, "seq": seq, "type": kind, "ts": timestamp,
            "received_at": timestamp, **fields}


def start(session="S", gap=1500):
    config = {"night_start": "2026-12-10T20:00:00+06:00",
              "night_end": "2026-12-11T04:00:00+06:00", "gap_timeout_ms": gap,
              "hold_capacity_per_hour": 5, "rules": RULES,
              "accounts": [{"account_id": "A", "customer_id": "C1", "balance": 1000}]}
    return event(1, "SESSION_START", session, config=config)


class ApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = create_app()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://local")
        self.addAsyncCleanup(self.client.aclose)

    async def post(self, payload):
        return await self.client.post("/decide", json=payload)

    def history(self, session="S"):
        return [e["seq"] for e in self.app.state.sessions.sessions[session].state.history]

    def error(self, response, status, code):
        self.assertEqual((response.status_code, response.json()), (status, {"error": code}))

    async def test_reverse_delivery_pending_duplicate_and_conflict(self):
        await self.post(start())
        await self.post(event(2))
        first = asyncio.create_task(self.post(event(4)))
        copy = asyncio.create_task(self.post(event(4)))
        await asyncio.sleep(.02)
        self.assertFalse(first.done())
        self.error(await self.post(event(4, verdict="FRAUD")), 409, "PAYLOAD_MISMATCH")
        await self.post(event(3))
        original, replay = await asyncio.gather(first, copy)
        self.assertEqual(original.status_code, 200)
        self.assertEqual(original.content, replay.content)
        self.assertEqual(self.history(), [1, 2, 3, 4])

    async def test_30_concurrent_arrivals(self):
        await self.post(start())
        began = monotonic()
        replies = await asyncio.gather(*(self.post(event(i)) for i in range(31, 1, -1)))
        self.assertTrue(all(r.status_code == 200 for r in replies))
        self.assertEqual(self.history(), list(range(1, 32)))
        self.assertLess(monotonic() - began, 8)

    async def test_multiple_gaps_stale_and_isolation(self):
        await self.post(start(gap=150))
        await self.post(start("other"))
        began = monotonic()
        pending = asyncio.create_task(self.post(event(7)))
        await asyncio.sleep(.01)
        self.assertEqual((await self.post(event(2, session="other"))).status_code, 200)
        self.assertFalse(pending.done())
        self.assertEqual((await pending).status_code, 200)
        self.assertGreaterEqual(monotonic() - began, .145)
        self.error(await self.post(event(5)), 409, "STALE_SEQ")
        self.assertEqual(self.history(), [1, 7])
        self.assertEqual(self.history("other"), [1, 2])

    async def test_invalid_then_corrected_slot_and_timestamp(self):
        await self.post(start())
        high = asyncio.create_task(self.post(event(3)))
        await asyncio.sleep(.01)
        self.error(await self.post(event(2, ref_seq=True)), 400, "INVALID_FIELD")
        invalid_time = event(2)
        invalid_time["ts"] = start()["ts"]
        self.error(await self.post(invalid_time), 400, "INVALID_FIELD")
        self.assertEqual(self.history(), [1])
        self.assertEqual((await self.post(event(2))).status_code, 200)
        self.assertEqual((await high).status_code, 200)

    async def test_wire_errors_and_session_start_retry(self):
        for raw in (b'[]', b'{', b'null', b'{"x":NaN}'):
            self.error(await self.client.post("/decide", content=raw), 400, "MALFORMED_JSON")
        self.error(await self.post(event(2)), 400, "UNKNOWN_SESSION")
        self.error(await self.post(event(2, "NO_SUCH_TYPE")), 400, "UNKNOWN_TYPE")
        bad = start()
        bad["config"]["accounts"][0]["balance"] = None
        self.error(await self.post(bad), 400, "MISSING_FIELD")
        self.assertEqual(self.app.state.sessions.sessions, {})
        self.assertEqual((await self.post(start())).status_code, 200)
        for ts in ("2026-02-30T20:00:02+06:00", "2026-12-10T20:00:02Z"):
            bad = event(2)
            bad["ts"] = ts
            self.error(await self.post(bad), 400, "INVALID_FIELD")

    async def test_money_validation_and_replay_after_end(self):
        await self.post(start())
        transfer = event(2, "TRANSFER", customer=CUSTOMER, amount=5, account_id="A",
                         rail="NPSB", geo="Dhaka", device_id="D", counterparty={**PAYEE, "first_seen": None})
        for fields, code in [
            ({"account_id": "X"}, "UNKNOWN_ACCOUNT"), ({"rail": "INTERNAL"}, "UNKNOWN_ACCOUNT"),
            ({"amount": True}, "INVALID_FIELD"), ({"amount": 1.5}, "INVALID_FIELD"),
            ({"amount": 0}, "INVALID_FIELD"), ({"memo": 3}, "INVALID_FIELD"),
            ({"counterparty": PAYEE}, "MISSING_FIELD"), ({"rail": "INVALID"}, "INVALID_FIELD"),
        ]:
            self.error(await self.post({**transfer, **fields}), 400, code)
        self.assertEqual(self.history(), [1])
        first = await self.post(transfer)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["decision"], "APPROVE")
        self.assertEqual(first.json()["balance_after"], 995)
        await self.post(event(3, "RULES_UPDATE", rules={**RULES, "version": "v2"}))
        await self.post(event(4, "SESSION_END"))
        replay = await self.post({**transfer, "ignored": 99})
        self.assertEqual((replay.content, replay.status_code), (first.content, first.status_code))
        self.error(await self.post({**transfer, "amount": 4}), 409, "PAYLOAD_MISMATCH")
        self.assertEqual(self.history(), [1, 2, 3, 4])

    async def test_other_event_schemas(self):
        await self.post(start())
        for seq, (kind, fields) in enumerate([
            ("LOGIN", {"device_id": "D", "geo": "Dhaka", "success": False}),
            ("SIM_SWAP", {}),
            ("DEVICE_CHANGE", {"old_device_id": "D", "new_device_id": "E"}),
            ("PASSWORD_RESET", {"device_id": "D", "method": "desk"}),
            ("BENEFICIARY_ADD", {"beneficiary": PAYEE}),
            ("CARD_TXN", {"entry_mode": "POS", "card_id": "K", "merchant": {"id": "M", "category": "food", "country": "BD"}}),
            ("MFS_CASHOUT", {"agent_id": "G", "geo": "Dhaka", "memo": None}),
            ("BILL_PAY", {"biller_category": "water"}),
            ("SALARY_CREDIT", {"source": "payroll"}),
            ("REMITTANCE_IN", {"source_country": "JP"}),
        ], 2):
            if seq >= 7:
                fields.update(account_id="A", amount=10)
            response = await self.post(event(seq, kind, customer=CUSTOMER, **fields))
            self.assertEqual(response.status_code, 200)
            if seq >= 7:
                self.assertIn(response.json()["decision"], ("APPROVE", "HOLD", "DECLINE"))
                self.assertIn("balance_after", response.json())
        self.assertEqual(self.history(), list(range(1, 12)))
