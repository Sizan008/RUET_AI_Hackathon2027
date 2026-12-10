from dataclasses import dataclass, field

from .compiler import CompilationFailed, Compiler
from .ledger import Ledger
from .validation import EventError


@dataclass
class NightState:
    accounts: dict
    rules: dict
    ledger: Ledger
    compiled: list = field(default_factory=list)
    history: list = field(default_factory=list)
    ended: bool = False

    @classmethod
    def from_config(cls, config: dict):
        return cls({a["account_id"]: a for a in config["accounts"]}, config["rules"], Ledger(config))

    def check_accounts(self, event: dict) -> None:
        if "amount" not in event:
            return
        source = self.accounts.get(event["account_id"])
        if source is None:
            raise EventError("UNKNOWN_ACCOUNT")
        if source["customer_id"] != event["customer"]["id"]:
            raise EventError("INVALID_FIELD")
        if event.get("rail") == "INTERNAL":
            destination = event["counterparty"]["account_id"]
            if destination not in self.accounts:
                raise EventError("UNKNOWN_ACCOUNT")
            if destination == event["account_id"]:
                raise EventError("INVALID_FIELD")


class EventProcessor:
    def __init__(self, compiler=None):
        self.compiler = compiler or Compiler()

    async def __call__(self, state, event, remaining):
        if state.ended or (state.history and event["ts"] <= state.history[-1]["ts"]):
            raise EventError("INVALID_FIELD")
        status = 200
        body = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
        kind = event["type"]
        if kind in ("SESSION_START", "RULES_UPDATE"):
            raw = event["config"]["rules"] if kind == "SESSION_START" else event["rules"]
            try:
                compiled = await self.compiler.ruleset(raw, remaining)
            except CompilationFailed:
                status, body = 422, {"error": "COMPILATION_FAILED"}
            else:
                state.compiled, state.rules = compiled, raw
        elif kind == "ANALYST_VERDICT":
            state.ledger.settle(event["ref_seq"], event["verdict"])
        elif kind == "SESSION_END":
            state.ended = True
        elif "amount" in event:
            body = state.ledger.transact(event, state.history, state.compiled, state.rules["default"])
        state.history.append(event)
        return status, body
