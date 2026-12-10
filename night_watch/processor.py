from dataclasses import dataclass, field

from .validation import EventError


@dataclass
class NightState:
    accounts: dict
    rules: dict
    history: list = field(default_factory=list)
    ended: bool = False

    @classmethod
    def from_config(cls, config: dict):
        return cls({a["account_id"]: a for a in config["accounts"]}, config["rules"])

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


def process_event(state: NightState, event: dict) -> tuple[int, dict]:
    """Called exactly once per admitted sequence, in event order."""
    if state.ended or (state.history and event["ts"] <= state.history[-1]["ts"]):
        raise EventError("INVALID_FIELD")
    if event["type"] == "RULES_UPDATE":
        state.rules = event["rules"]
    if event["type"] == "SESSION_END":
        state.ended = True
    state.history.append(event)
    if "amount" in event:
        # The Phase 3 ledger will supply the graded money response here.
        return 501, {"error": "MONEY_ENGINE_PENDING"}
    return 200, {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
