import json
from collections import Counter

from .features import Facts
from .rule_tree import evaluate


class Ledger:
    def __init__(self, config):
        self.balances = {a["account_id"]: a["balance"] for a in config["accounts"]}
        self.capacity = config["hold_capacity_per_hour"]
        self.hourly = Counter()
        self.open_holds = {}
        self.transfer_payees = {}
        self.fraud_payees = set()
        self.frozen = set()

    def settle(self, ref, verdict):
        if verdict == "FRAUD" and ref in self.transfer_payees:
            self.fraud_payees.add(self.transfer_payees[ref])
        held = self.open_holds.pop(ref, None)
        if held:
            source, destination, amount = held
            if verdict == "FRAUD":
                self.balances[source] += amount
            elif destination is not None:
                self.balances[destination] += amount

    def transact(self, event, history, rules, default):
        source, amount = event["account_id"], event["amount"]
        balance = self.balances[source]
        facts = None
        reasons, matched, actions = ["NONE"], [], []
        if event["type"] == "TRANSFER":
            self.transfer_payees[event["seq"]] = event["counterparty"]["account_id"]
        if event["type"] in ("SALARY_CREDIT", "REMITTANCE_IN"):
            self.balances[source] += amount
            decision, why = "APPROVE", "Incoming funds credited."
        elif source in self.frozen:
            decision, reasons, why = "DECLINE", ["ACCOUNT_FROZEN"], "Source account is frozen."
        elif balance < amount:
            decision, reasons, why = "DECLINE", ["INSUFFICIENT_FUNDS"], "Available balance is below the requested amount."
        else:
            resolver = Facts(event, history, balance, self.fraud_payees)
            decision, reasons, matched, freeze, facts = evaluate(rules, default, resolver)
            label = ", ".join(matched) if matched else "the ruleset default"
            why = f"{decision} by {label} ({', '.join(reasons)})"
            if facts:
                why += "; facts: " + ", ".join(f"{key}={json.dumps(value)}" for key, value in facts.items())
            why += "."
            hour = event["ts"][:13]
            destination = None
            if event.get("rail") == "INTERNAL":
                destination = event["counterparty"]["account_id"]
            if decision == "HOLD" and self.hourly[hour] >= self.capacity:
                decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
                why += " Hourly hold capacity was exhausted."
            if decision == "DECLINE" and freeze:
                self.frozen.add(source)
                actions.append({"type": "FREEZE", "account_id": source})
            if decision in ("APPROVE", "HOLD"):
                self.balances[source] -= amount
            if decision == "HOLD":
                self.hourly[hour] += 1
                self.open_holds[event["seq"]] = (source, destination, amount)
            elif decision == "APPROVE" and destination is not None:
                self.balances[destination] += amount
        body = {"decision": decision, "reason_codes": reasons, "matched_rules": matched,
                "actions": actions, "balance_after": self.balances[source], "explanation": why}
        if facts is not None:
            body["facts"] = facts
        return body
