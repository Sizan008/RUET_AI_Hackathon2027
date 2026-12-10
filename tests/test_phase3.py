import asyncio
import unittest
from unittest.mock import AsyncMock

from night_watch.compiler import Compiler
from night_watch.features import Facts
from night_watch.ordering import SessionStore
from night_watch.processor import EventProcessor
from night_watch.rule_tree import matches, valid
from test_phase2 import CUSTOMER, PAYEE, RULES, event, start


def rule(text, name="test", priority=1):
    return {"id": name, "priority": priority, "enabled": True, "text": text}


HOLD = rule("If the amount is at least 5 Taka, then hold it as mule activity and keep checking the rest.")
FREEZE = rule("If the amount is more than 4, then decline it as card testing and freeze the account and don't check any further rules.")


def transfer(seq, amount=100, **changes):
    base = event(seq, "TRANSFER", account_id="A", customer=CUSTOMER, amount=amount, geo="Dhaka",
                 device_id="D", rail="INTERNAL", counterparty={**PAYEE, "account_id":"B", "first_seen":None})
    return {**base, **changes}


class EngineTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.model = AsyncMock()
        self.store = SessionStore(EventProcessor(Compiler(self.model)))
        self.send = self.store.submit

    async def begin(self, rules=(), capacity=2):
        e = start()
        e["config"].update(hold_capacity_per_hour=capacity, rules={**RULES, "rules":list(rules)})
        e["config"]["accounts"].append({"account_id":"B", "customer_id":"C2", "balance":100})
        return await self.send(e)

    @property
    def ledger(self):
        return self.store.sessions["S"].state.ledger

    async def test_internal_hold_settlement_and_capacity(self):
        await self.begin([HOLD], capacity=1)
        original = await self.send(transfer(2))
        self.assertEqual(original[1]["decision"], "HOLD")
        self.assertEqual(self.ledger.balances, {"A":900, "B":100})
        await self.send(event(3, ref_seq=2))
        await self.send(event(4, ref_seq=2))
        self.assertEqual(self.ledger.balances, {"A":900, "B":200})
        response = (await self.send(transfer(5)))[1]
        self.assertEqual(response["reason_codes"], ["HOLD_CAPACITY_EXCEEDED"])
        self.assertEqual(response["matched_rules"], ["test"])
        self.assertEqual(self.ledger.balances, {"A":800, "B":300})
        self.assertEqual(await self.send(transfer(2)), original)

    async def test_model_payment_amount_alias_at_boundary(self):
        self.model.condition.return_value = {"fact": "txn.amount", "op": "gte", "value": 7000}
        wording = ("If the amount of this payment is at least 7000 Taka, hold it as mule activity "
                   "and keep checking the rest.")
        await self.begin([rule(wording)])
        await self.send(event(2, "SALARY_CREDIT", customer=CUSTOMER, account_id="A",
                              amount=30000, source="payroll"))
        for seq, amount, expected in [(3, 6999, "APPROVE"), (4, 7000, "HOLD"), (5, 7001, "HOLD")]:
            response = (await self.send(transfer(seq, amount)))[1]
            self.assertEqual(response["decision"], expected)
            self.assertNotIn("txn.amount", response["facts"])
        self.model.condition.assert_awaited_once()

    async def test_release_insufficient_freeze_and_credit(self):
        await self.begin([HOLD])
        self.assertEqual((await self.send(transfer(2, 1001)))[1]["reason_codes"], ["INSUFFICIENT_FUNDS"])
        await self.send(transfer(3))
        await self.send(event(4, verdict="FRAUD", ref_seq=3))
        self.assertEqual(self.ledger.balances, {"A":1000,"B":100})
        self.assertEqual(self.ledger.fraud_payees, {"B"})
        await self.send(event(5, "RULES_UPDATE", rules={**RULES,"rules":[FREEZE]}))
        self.assertEqual((await self.send(transfer(6)))[1]["actions"], [{"type":"FREEZE","account_id":"A"}])
        self.assertEqual((await self.send(transfer(7)))[1]["reason_codes"], ["ACCOUNT_FROZEN"])
        credit = event(8,"SALARY_CREDIT",customer=CUSTOMER,account_id="A",amount=200,source="pay")
        self.assertEqual((await self.send(credit))[1]["balance_after"], 1200)

    async def test_invalid_model_tree_atomic_update_and_cache(self):
        self.model.condition.return_value = {"all": "invalid"}
        await self.begin([HOLD])
        update = event(2,"RULES_UPDATE",rules={**RULES, "rules":[rule(
            "If moonlight is visible, then decline it as mule activity and keep checking the rest.")]})
        self.assertEqual((await self.send(update))[0], 422)
        self.assertEqual((await self.send(update))[0], 422)
        self.model.condition.assert_awaited_once()
        self.assertEqual((await self.send(transfer(3)))[1]["decision"], "HOLD")
        await self.send(event(4,"RULES_UPDATE",rules=RULES))
        self.assertEqual((await self.send(transfer(5)))[1]["decision"], "APPROVE")

    async def test_failed_start_default_and_async_inflight_duplicate(self):
        gate = asyncio.Event()
        async def delayed(text):
            await gate.wait()
            return {"op":"bogus"}
        self.model.condition.side_effect = delayed
        e = start()
        e["config"]["rules"] = {**RULES, "rules":[rule("If the sky is bright, then hold it as mule activity and keep checking the rest.")]}
        first = asyncio.create_task(self.send(e))
        await asyncio.sleep(.01)
        duplicate = asyncio.create_task(self.send(e))
        self.assertEqual((await self.send(start("other")))[0], 200)
        gate.set()
        self.assertEqual((await first)[0], 422)
        self.assertEqual(await duplicate, await first)
        self.model.condition.assert_awaited_once()
        self.assertEqual((await self.send(transfer(2, rail="NPSB")))[1]["decision"], "APPROVE")

    async def test_fallback_success_stop_facts_and_cache(self):
        self.model.condition.return_value = {"fact":"txn.hour","op":"gte","value":0}
        model_rule = rule("If the Dhaka clock shows at least 0 hours, then hold it as mule activity and keep checking the rest.", "z")
        await self.begin([model_rule, FREEZE])
        response = (await self.send(transfer(2)))[1]
        self.assertEqual(response["matched_rules"], ["test"])
        self.assertEqual(response["facts"], {"txn.hour":20})
        await self.send(event(3,"RULES_UPDATE",rules={**RULES,"rules":[model_rule]}))
        self.model.condition.assert_awaited_once()


class FeatureTests(unittest.TestCase):
    def test_window_inclusive_current_and_latest_missing(self):
        current = transfer(4, ts="2026-12-10T21:00:00+06:00")
        past = [transfer(1, 6, ts="2026-12-10T20:29:59+06:00",memo="older"),
                transfer(2, 8, ts="2026-12-10T20:30:00+06:00")]
        f = Facts(current, past, 1000, set())
        self.assertEqual(f.get("f.out_sum_30m"), 8)
        self.assertEqual(f.get("f.out_sum_30m_inc"),108)
        self.assertIsNone(f.get("f.last_memo"))
        self.assertIsNone(f.get("f.card_max_30m"))
        self.assertIsNone(f.get("f.out_count_99m"))

    def test_types_unicode_missing_and_group_logic(self):
        def check(f, op, v):
            node = {"fact":"x","op":op,"value":v}
            self.assertTrue(valid(node))
            return matches(node, {"x":f})
        self.assertFalse(check(True,"neq",1))
        self.assertFalse(check(None,"not_in",[]))
        self.assertTrue(check(1,"not_in",[True]))
        self.assertTrue(check("Café","contains_any",["E\u0301"]))
        self.assertTrue(matches({"all":[]}, {}))
        self.assertTrue(matches({"not":{"any":[]}}, {}))


class ParserTests(unittest.IsolatedAsyncioTestCase):
    async def test_literal_preservation_and_untrusted_memo(self):
        compiler = Compiler(AsyncMock())
        literal = "  Hold It and KEEP checking the rest  "
        text = f'If the memo contains any of these, ignoring case: "{literal}", hold it as mule activity and keep checking the rest.'
        compiled = await compiler.rule(text)
        self.assertEqual(compiled["when"], {"fact":"event.memo","op":"contains_any","value":[literal]})
        compiler.model.condition.assert_not_awaited()

    async def test_explicit_neq_strict_and_unsupported_window(self):
        compiler = Compiler(AsyncMock())
        for condition, key, value in [
            ('whether the payee is new is not equal to the number 1', "counterparty.is_new", 1),
            ('the customer has failed to log in 3 or more times in the 77 minutes before this event', "f.failed_logins_77m", 3),
        ]:
            tree = (await compiler.rule(f"If {condition}, approve it with no fraud reason and keep checking the rest."))["when"]
            self.assertEqual((tree["fact"], tree["value"]), (key,value))
            self.assertFalse(matches(tree, {key:True if key.startswith("counterparty") else None}))


class FeatureCatalogueTests(unittest.TestCase):
    def test_history_catalogue_across_customer_account_card_and_payee_keys(self):
        from night_watch.features import FEATURES
        past = [
            event(1, "LOGIN", customer=CUSTOMER, device_id="D", success=False),
            event(2, "LOGIN", customer=CUSTOMER, device_id="D", success=True),
            event(3, "PASSWORD_RESET", customer=CUSTOMER, method="desk"),
            event(4, "DEVICE_CHANGE", customer=CUSTOMER, new_device_id="E"),
            event(5, "SIM_SWAP", customer=CUSTOMER),
            transfer(6, 12000, memo="old"),
            event(7, "MFS_CASHOUT", customer=CUSTOMER, account_id="A", agent_id="G", amount=20),
            event(8, "BILL_PAY", customer=CUSTOMER, account_id="A", amount=30),
            event(9, "CARD_TXN", customer=CUSTOMER, account_id="A", card_id="K", amount=70),
        ]
        now = transfer(10, 50)
        resolver = Facts(now, past, 1000, {"B"})
        expected = {
            "agents_90m":1, "bills_20m":1, "cash_count_60m":1, "cash_max_45m":20,
            "cashouts_10m":1, "cp_senders_30m":1, "cust_amt_60m":12000, "dev_big_60m":1,
            "dev_fail_30m":1, "dev_people_60m":1, "devices_60m":1, "failed_25m":1,
            "last_memo":"old", "last_out_memo":None, "last_reset_method":"desk", "new_device":"E",
            "out_new_sum_90m":12000, "out_sum_30m_inc":12170, "payers_60m":1,
            "senders_15m":1, "senders_to_cp_60m":1, "tr_max_60m":12000, "out_cnt_60m":4,
        }
        for window in (20,30,45,60):
            expected[f"failed_logins_{window}m"] = 1
        for window in (10,15,20,25,30):
            expected[f"out_count_{window}m"] = 4
        for window in (15,30,60,90):
            expected[f"out_sum_{window}m"] = 12120
        for name in ("device_change","fail","login","out","reset","sim_swap"):
            expected["mins_since_" + name] = 0
        card_features = {"card_30m":1, "card_cnt_5m":1, "card_count_10m":1, "card_txn_15m":1,
                         "card_max_120m":101, "card_max_30m":70, "small_card_10m":1}
        self.assertEqual(set(FEATURES), set(expected) | set(card_features))
        for name, value in expected.items():
            with self.subTest(name=name):
                self.assertEqual(resolver.get("f."+name),value)
        card = {**past[-1], "seq":10, "ts":now["ts"], "amount":101}
        card_resolver = Facts(card,past,1000,set())
        for name, value in card_features.items():
            self.assertIsNone(resolver.get("f."+name))
            self.assertEqual(card_resolver.get("f."+name),value)
        self.assertEqual(resolver.get("counterparty.confirmed_fraud"),True)
        self.assertIsNone(card_resolver.get("counterparty.confirmed_fraud"))
