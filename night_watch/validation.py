"""Validate the wire format before a request can take a sequence slot."""
import json
import re
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError


class EventError(Exception):
    def __init__(self, code: str, status: int = 400):
        super().__init__(code)
        self.code = code
        self.status = status


def timestamp(value: str) -> str:
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\+06:00", value):
        raise ValueError("expected Bangladesh timestamp in whole seconds")
    datetime.fromisoformat(value)
    return value


def calendar_date(value: str) -> str:
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("expected YYYY-MM-DD")
    date.fromisoformat(value)
    return value


class Block(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")


Timestamp = Annotated[str, AfterValidator(timestamp)]
Positive = Annotated[int, Field(gt=0)]
Nonnegative = Annotated[int, Field(ge=0)]


class Customer(Block):
    id: str
    segment: Literal["STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"]
    age_band: Literal["18-25", "26-35", "36-45", "46-59", "60+"]
    avg_monthly_out: Nonnegative
    home_geo: str
    account_age_days: Nonnegative
    last_active_days: Nonnegative


class Beneficiary(Block):
    account_id: str
    bank: str
    name: str


class Counterparty(Beneficiary):
    first_seen: Annotated[str, AfterValidator(calendar_date)] | None


class Merchant(Block):
    id: str
    category: str
    country: str


class Account(Block):
    account_id: str
    customer_id: str
    balance: Nonnegative


class Rule(Block):
    id: str
    priority: int
    enabled: bool
    text: str


class Outcome(Block):
    decision: Literal["APPROVE", "HOLD", "DECLINE"]
    reason: Literal["NONE", "ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM",
                    "CARD_TESTING", "DORMANT_REACTIVATION"]


class Ruleset(Block):
    version: str
    default: Outcome
    rules: list[Rule]


class Config(Block):
    night_start: Timestamp
    night_end: Timestamp
    hold_capacity_per_hour: Nonnegative
    gap_timeout_ms: Positive
    accounts: list[Account]
    rules: Ruleset


class Envelope(Block):
    session_id: str
    seq: Positive
    type: str
    ts: Timestamp
    received_at: Timestamp


class CustomerEvent(Envelope):
    customer: Customer


class MoneyEvent(CustomerEvent):
    account_id: str
    amount: Positive


class Transfer(MoneyEvent):
    rail: Literal["NPSB", "BEFTN", "RTGS", "INTERNAL"]
    device_id: str
    geo: str
    counterparty: Counterparty
    memo: str | None = None


class Cashout(MoneyEvent):
    agent_id: str
    geo: str
    memo: str | None = None


class Card(MoneyEvent):
    card_id: str
    merchant: Merchant
    entry_mode: Literal["ONLINE", "POS"]


class Start(Envelope):
    config: Config


class Update(Envelope):
    rules: Ruleset


class Login(CustomerEvent):
    device_id: str
    geo: str
    success: bool


class DeviceChange(CustomerEvent):
    old_device_id: str
    new_device_id: str


class PasswordReset(CustomerEvent):
    device_id: str
    method: str


class BeneficiaryAdd(CustomerEvent):
    beneficiary: Beneficiary


class Bill(MoneyEvent):
    biller_category: str


class Salary(MoneyEvent):
    source: str


class Remittance(MoneyEvent):
    source_country: str


class Verdict(Envelope):
    ref_seq: Positive
    verdict: Literal["FRAUD", "LEGIT"]


EVENTS = {
    "SESSION_START": Start,
    "SESSION_END": Envelope,
    "RULES_UPDATE": Update,
    "LOGIN": Login,
    "SIM_SWAP": CustomerEvent,
    "DEVICE_CHANGE": DeviceChange,
    "PASSWORD_RESET": PasswordReset,
    "BENEFICIARY_ADD": BeneficiaryAdd,
    "TRANSFER": Transfer,
    "MFS_CASHOUT": Cashout,
    "CARD_TXN": Card,
    "BILL_PAY": Bill,
    "SALARY_CREDIT": Salary,
    "REMITTANCE_IN": Remittance,
    "ANALYST_VERDICT": Verdict,
}


def reject_constant(value: str):
    raise ValueError(value)


def parse_event(body: bytes) -> dict:
    try:
        payload = json.loads(body, parse_constant=reject_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise EventError("MALFORMED_JSON") from None
    if not isinstance(payload, dict):
        raise EventError("MALFORMED_JSON")
    kind = payload.get("type")
    if kind is None:
        raise EventError("MISSING_FIELD")
    if not isinstance(kind, str):
        raise EventError("INVALID_FIELD")
    if kind not in EVENTS:
        raise EventError("UNKNOWN_TYPE")
    try:
        event = EVENTS[kind].model_validate(payload).model_dump(exclude_unset=True)
    except ValidationError as exc:
        error = exc.errors(include_url=False)[0]
        missing = error["type"] == "missing" or error.get("input") is None
        raise EventError("MISSING_FIELD" if missing else "INVALID_FIELD") from None
    if event["received_at"] < event["ts"]:
        raise EventError("INVALID_FIELD")
    if kind == "SESSION_START":
        cfg = event["config"]
        accounts = cfg["accounts"]
        if (event["seq"] != 1 or cfg["night_end"] < cfg["night_start"]
                or len({a["account_id"] for a in accounts}) != len(accounts)
                or len({a["customer_id"] for a in accounts}) != len(accounts)):
            raise EventError("INVALID_FIELD")
    return event
