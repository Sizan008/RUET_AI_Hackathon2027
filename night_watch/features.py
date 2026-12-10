"""The history catalogue follows the key, window and inclusion of each keyword."""
from dataclasses import dataclass
from datetime import date, datetime
from itertools import chain

OUT = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")
CARD = ("CARD_TXN",)
CASH = ("MFS_CASHOUT",)
LOGIN = ("LOGIN",)
TRANSFER = ("TRANSFER",)
ACCOUNT = "account_id"
CUSTOMER = "customer.id"
PAYEE = "counterparty.account_id"


def path(record, name):
    for part in name.split("."):
        if not isinstance(record, dict):
            return None
        record = record.get(part)
    return record


@dataclass(frozen=True)
class Feature:
    kinds: tuple
    key: str
    minutes: int | None = None
    operation: str = "count"
    field: str = "amount"
    include_current: bool = False
    predicate: str = ""


FEATURES = {
    "agents_90m": Feature(CASH, ACCOUNT, 90, "distinct", "agent_id", True),
    "bills_20m": Feature(("BILL_PAY",), ACCOUNT, 20),
    "card_max_120m": Feature(CARD, "card_id", 120, "max", include_current=True),
    "card_max_30m": Feature(CARD, "card_id", 30, "max"),
    "cash_count_60m": Feature(CASH, CUSTOMER, 60),
    "cash_max_45m": Feature(CASH, ACCOUNT, 45, "max"),
    "cashouts_10m": Feature(CASH, ACCOUNT, 10),
    "cp_senders_30m": Feature(TRANSFER, PAYEE, 30, "distinct", ACCOUNT, True),
    "cust_amt_60m": Feature(("TRANSFER", "LOGIN"), CUSTOMER, 60, "sum"),
    "dev_big_60m": Feature(("TRANSFER", "MFS_CASHOUT"), "device_id", 60, predicate="big"),
    "dev_fail_30m": Feature(LOGIN, "device_id", 30, predicate="failed"),
    "dev_people_60m": Feature(("LOGIN", "TRANSFER"), "device_id", 60, "distinct", CUSTOMER),
    "devices_60m": Feature(LOGIN, CUSTOMER, 60, "distinct", "device_id"),
    "last_memo": Feature(TRANSFER, ACCOUNT, operation="latest", field="memo"),
    "last_out_memo": Feature(("TRANSFER", "MFS_CASHOUT"), ACCOUNT, operation="latest", field="memo"),
    "last_reset_method": Feature(("PASSWORD_RESET",), CUSTOMER, operation="latest", field="method"),
    "new_device": Feature(("DEVICE_CHANGE",), CUSTOMER, operation="latest", field="new_device_id"),
    "mins_since_fail": Feature(LOGIN, CUSTOMER, operation="since", predicate="failed"),
    "mins_since_login": Feature(LOGIN, CUSTOMER, operation="since", predicate="successful"),
    "mins_since_out": Feature(OUT, ACCOUNT, operation="since"),
    "out_new_sum_90m": Feature(TRANSFER, ACCOUNT, 90, "sum", predicate="new_payee"),
    "out_sum_30m_inc": Feature(OUT, ACCOUNT, 30, "sum", include_current=True),
    "payers_60m": Feature(TRANSFER, PAYEE, 60, "distinct", ACCOUNT),
    "senders_15m": Feature(TRANSFER, PAYEE, 15, "distinct", ACCOUNT, True),
    "senders_to_cp_60m": Feature(TRANSFER, PAYEE, 60, "distinct", ACCOUNT, True),
    "small_card_10m": Feature(CARD, "card_id", 10, predicate="small"),
    "tr_max_60m": Feature(TRANSFER, ACCOUNT, 60, "max"),
}
for name, window in [("card_30m", 30), ("card_cnt_5m", 5), ("card_count_10m", 10), ("card_txn_15m", 15)]:
    FEATURES[name] = Feature(CARD, "card_id", window)
for window in (20, 25, 30, 45, 60):
    name = "failed_25m" if window == 25 else f"failed_logins_{window}m"
    FEATURES[name] = Feature(LOGIN, CUSTOMER, window, predicate="failed")
for window in (10, 15, 20, 25, 30, 60):
    name = "out_cnt_60m" if window == 60 else f"out_count_{window}m"
    FEATURES[name] = Feature(OUT, ACCOUNT, window)
for window in (15, 30, 60, 90):
    FEATURES[f"out_sum_{window}m"] = Feature(OUT, ACCOUNT, window, "sum")
for suffix, kind in [("device_change", "DEVICE_CHANGE"), ("reset", "PASSWORD_RESET"), ("sim_swap", "SIM_SWAP")]:
    FEATURES["mins_since_" + suffix] = Feature((kind,), CUSTOMER, operation="since")

PREDICATES = {
    "big": lambda e: e.get("amount", 0) >= 10000,
    "small": lambda e: e.get("amount", 101) <= 100,
    "failed": lambda e: e.get("success") is False,
    "successful": lambda e: e.get("success") is True,
    "new_payee": lambda e: path(e, "counterparty.first_seen") is None,
}
EVENT_PATHS = set("""type amount account_id customer.id customer.segment customer.age_band
customer.account_age_days customer.last_active_days customer.avg_monthly_out customer.home_geo
geo device_id rail memo counterparty.account_id counterparty.bank counterparty.name counterparty.first_seen
agent_id card_id merchant.id merchant.category merchant.country entry_mode biller_category source
source_country success old_device_id new_device_id method beneficiary.account_id beneficiary.bank
beneficiary.name ref_seq verdict""".split())

BUILTINS = set("""account.balance txn.hour txn.geo_is_home txn.amount_pct_of_monthly_avg
counterparty.is_new counterparty.first_seen_days counterparty.confirmed_fraud
counterparty.mins_since_beneficiary_add""".split())


class Facts:
    def __init__(self, event, history, balance, fraud_payees):
        self.event = event
        self.history = history
        self.now = datetime.fromisoformat(event["ts"])
        self.balance = balance
        self.fraud_payees = fraud_payees

    def historical(self, spec):
        key = path(self.event, spec.key)
        if key is None:
            return None
        newest = reversed(self.history)
        if spec.include_current:
            newest = chain((self.event,), newest)
        values = []
        count = 0
        for old in newest:
            seconds = int((self.now - datetime.fromisoformat(old["ts"])).total_seconds())
            if spec.minutes is not None and seconds > 60 * spec.minutes:
                break
            if old["type"] not in spec.kinds or path(old, spec.key) != key:
                continue
            if spec.predicate and not PREDICATES[spec.predicate](old):
                continue
            if spec.operation == "since":
                return seconds // 60
            value = path(old, spec.field)
            if spec.operation == "latest":
                return value
            count += 1
            if value is not None:
                values.append(value)
        if spec.operation == "count":
            return count
        if spec.operation == "distinct":
            return len({(type(v), v) for v in values})
        if spec.operation == "sum":
            return sum(values)
        if spec.operation == "max":
            return max(values, default=None)
        return None

    def get(self, name):
        prefix, _, key = name.partition(".")
        e = self.event
        if prefix == "event" and key in EVENT_PATHS:
            return path(e, key)
        if prefix == "f" and key in FEATURES:
            return self.historical(FEATURES[key])
        if name == "account.balance":
            return self.balance
        if name == "txn.hour":
            return self.now.hour
        if name == "txn.geo_is_home" and "geo" in e:
            return e["geo"] == e["customer"]["home_geo"]
        if name == "txn.amount_pct_of_monthly_avg":
            return e["amount"] * 100 // max(1, e["customer"]["avg_monthly_out"])
        if prefix != "counterparty" or e["type"] != "TRANSFER":
            return None
        cp = e["counterparty"]
        if key == "is_new":
            return cp["first_seen"] is None
        if key == "first_seen_days" and cp["first_seen"] is not None:
            return (self.now.date() - date.fromisoformat(cp["first_seen"])).days
        if key == "confirmed_fraud":
            return cp["account_id"] in self.fraud_payees
        if key == "mins_since_beneficiary_add":
            for old in reversed(self.history):
                if (old["type"] == "BENEFICIARY_ADD" and path(old, CUSTOMER) == path(e, CUSTOMER)
                        and path(old, "beneficiary.account_id") == cp["account_id"]):
                    return int((self.now - datetime.fromisoformat(old["ts"])).total_seconds()) // 60
        return None
