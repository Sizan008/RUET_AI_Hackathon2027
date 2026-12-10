"""A conservative parser. Unrecognised wording is sent to the compiler adapter."""
import json
import re

REASONS = {
    "an account takeover": "ACCOUNT_TAKEOVER", "mule activity": "MULE_ACTIVITY",
    "a social engineering scam": "SOCIAL_ENGINEERING_SCAM", "card testing": "CARD_TESTING",
    "a dormant reactivation": "DORMANT_REACTIVATION", "no fraud reason": "NONE",
}
OUTCOME = re.compile(
    r"\b(approve|hold|decline) it(?: for the analysts)? (?:as |with )("
    + "|".join(REASONS) + r")(?:,? (?:and )?(freeze the account))?\b"
)
STOP = re.compile(r"\b(don't check any further rules|keep checking the rest)\b")
QUOTED = re.compile(r'"(?:\\.|[^"\\])*"')


class Unsupported(ValueError):
    pass


def dissect(text):
    # Hide quoted literals before lowercasing or interpreting connectors.
    literals = []
    def protect(match):
        literals.append(json.loads(match[0]))
        return f"§{len(literals)-1}§"
    words = " ".join(QUOTED.sub(protect, text).replace("’", "'").lower().split())
    outcomes, stops = list(OUTCOME.finditer(words)), list(STOP.finditer(words))
    if len(outcomes) != 1 or len(stops) != 1:
        # Outcome fragments can occur in separate clauses. Recover only explicit
        # keywords, then let the model translate the condition from the original text.
        actions = re.findall(r"\b(approve|hold|decline) it\b", words)
        reasons = [reason for label, reason in REASONS.items() if label in words]
        freeze = "freeze the account" in words
        if len(actions) != 1 or len(reasons) != 1 or len(stops) != 1 or (freeze and actions[0] != "decline"):
            raise Unsupported("unrecognised outcome")
        outcome = {"decision": actions[0].upper(), "reason": reasons[0], "freeze": freeze}
        return "", literals, outcome, stops[0][1].startswith("don't")
    action, stop = outcomes[0], stops[0]
    decision, reason, freeze = action.groups()
    if freeze and decision != "decline":
        raise Unsupported("invalid freeze")
    condition = words[:action.start()] + " " + words[action.end():]
    condition = STOP.sub("", condition).strip(" .,")
    condition = re.sub(r"[,.]?\s*(?:and|once that matches,?)?\s*$", "", condition).strip(" .,")
    condition = re.sub(r"^(?:if|when)\s+", "", condition)
    condition = re.sub(r",?\s*then$", "", condition).strip(" .,")
    return condition, literals, {"decision": decision.upper(), "reason": REASONS[reason], "freeze": bool(freeze)}, stop[1].startswith("don't")


def leaf(fact, op, value):
    return {"fact": fact, "op": op, "value": value}


def number_test(words):
    words = re.sub(r"\b(?:taka|minutes ago)\b", "", words)
    words = " ".join(words.split())
    for pattern, op in [
        (r"(?:at least (-?\d+)|(-?\d+) or more)", "gte"),
        (r"(?:no more than (-?\d+)|(-?\d+) or less)", "lte"),
        (r"more than (-?\d+)", "gt"), (r"less than (-?\d+)", "lt"),
        (r"(?:equal to |the number )?(-?\d+)", "eq"),
    ]:
        match = re.fullmatch(pattern, words)
        if match:
            return op, int(next(x for x in match.groups() if x is not None))
    raise Unsupported(words)


# Common plain-English field names. Other paraphrases take the model path.
FIELD_NAMES = {
    "amount": "event.amount", "available balance": "account.balance",
    "memo": "event.memo", "transfer rail": "event.rail", "merchant's country": "event.merchant.country",
    "merchant's category": "event.merchant.category", "payee's name": "event.counterparty.name",
    "customer's segment": "event.customer.segment", "customer's age band": "event.customer.age_band",
    "biller category": "event.biller_category", "last reset method": "f.last_reset_method",
    "last transfer memo": "f.last_memo", "dhaka clock hour": "txn.hour",
    "customer's average monthly outgoing amount": "event.customer.avg_monthly_out",
    "whether the payee is new": "counterparty.is_new",
}
ENUMS = set("NPSB BEFTN RTGS INTERNAL STUDENT SALARIED BUSINESS ELDERLY EXPAT_FAMILY GENERAL ONLINE POS FRAUD LEGIT".split())


def scalar(words, literals):
    match = re.fullmatch(r"(?:the string )?§(\d+)§", words)
    if match:
        return literals[int(match[1])]
    if re.fullmatch(r"(?:the number )?-?\d+", words):
        return int(words.split()[-1])
    if words in ("true", "false", "null"):
        return json.loads(words)
    if words.upper() in ENUMS:
        return words.upper()
    raise Unsupported(words)


def field_condition(words, literals):
    words = words.removeprefix("the ")
    for phrase, name in FIELD_NAMES.items():
        if not words.startswith(phrase + " "):
            continue
        tail = words[len(phrase) + 1:]
        if tail == "is missing or null":
            return leaf(name, "is_missing", None)
        for prefix, op in [("is one of", "in"), ("is none of", "not_in"),
                           ("contains any of these, ignoring case", "contains_any")]:
            if tail.startswith(prefix):
                items = tail[len(prefix):].removeprefix(" these").lstrip(":, ")
                if re.fullmatch(r"an empty list(?: of (?:strings|values))?(?:, which is (?:always|never) true)?", items):
                    return leaf(name, op, [])
                values = [scalar(item, literals) for item in re.split(r", or |, and |, | or | and ", items)]
                return leaf(name, op, values)
        for prefix, op in [("is not equal to ", "neq"), ("is something other than ", "neq"),
                           ("is equal to ", "eq"), ("equals ", "eq"), ("is ", "eq")]:
            if tail.startswith(prefix):
                rhs = tail[len(prefix):]
                try:
                    return leaf(name, op, scalar(rhs, literals))
                except Unsupported:
                    if op != "eq":
                        raise
                    return leaf(name, *number_test(rhs))
        break
    raise Unsupported(words)


def atom(words, literals):
    m = re.fullmatch(r"(?:the |their |this )?(?:customer's )?(?:latest )?sim (?:swap was|was swapped) (.+)", words)
    if m:
        return leaf("f.mins_since_sim_swap", *number_test(m[1]))
    if re.fullmatch(r"(?:it's |it is )?a transfer to a payee (?:they have|this customer has) never paid before", words):
        return leaf("counterparty.is_new", "eq", True)
    m = re.fullmatch(r"(?:the |this )?customer has failed to log in (.+?) times in the (\d+) minutes before this (?:one|event)", words)
    if m:
        window = int(m[2])
        name = "f.failed_25m" if window == 25 else f"f.failed_logins_{window}m"
        return leaf(name, *number_test(m[1]))
    m = re.fullmatch(r"(?:the|this) account (?:has already sent|already made) (.+?) outgoing payments? "
                     r"\((?:a )?transfers?, mfs cash-outs?, card payments? or bill payments?\) in the (\d+) minutes before this (?:one|event)", words)
    if m:
        window = int(m[2])
        name = "f.out_cnt_60m" if window == 60 else f"f.out_count_{window}m"
        return leaf(name, *number_test(m[1]))
    try:
        return field_condition(words, literals)
    except Unsupported:
        pass
    m = re.fullmatch(r"(?:the transfer is |it is |it's )?sent by (npsb|beftn|rtgs|internal)", words)
    if m:
        return leaf("event.rail", "eq", m[1].upper())
    m = re.fullmatch(r"(?:the )?(?:customer is |customer is an? )?(elderly|salaried|business|student|general)(?: customers?)?", words)
    if m:
        return leaf("event.customer.segment", "eq", m[1].upper())
    for label, kind in [("transfer", "TRANSFER"), ("mfs cash-out", "MFS_CASHOUT"),
                        ("card payment", "CARD_TXN"), ("bill payment", "BILL_PAY")]:
        if words in ("this is a " + label, "it is a " + label, "it's a " + label):
            return leaf("event.type", "eq", kind)
    raise Unsupported(words)


def parse_condition(words, literals):
    if words.startswith("it is not the case that "):
        inside = words.removeprefix("it is not the case that ")
        if not inside.startswith(("both ", "either ")):
            return {"not": atom(inside, literals)}
        return {"not": parse_condition(inside, literals)}
    if words == "all of an empty list of conditions are met, which is always true":
        return {"all": []}
    try:
        return atom(words, literals)
    except Unsupported:
        pass
    words = words.removeprefix("three things come together: ").removeprefix("both ")
    children = re.split(r", and on top of both of those |, and |, (?=it's a transfer)", words)
    if len(children) > 1:
        return {"all": [parse_condition(c, literals) for c in children]}
    if words.startswith("either "):
        # Only accept a split when both complete phrases parse.
        tail = words.removeprefix("either ")
        for sep in re.finditer(" or ", tail):
            try:
                return {"any":[atom(tail[:sep.start()], literals), atom(tail[sep.end():], literals)]}
            except Unsupported:
                continue
    if " and " in words:
        return {"all":[atom(c, literals) for c in words.split(" and ")]}
    raise Unsupported(words)
