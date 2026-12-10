import operator
from unicodedata import normalize

COMPARE = {"eq": operator.eq, "neq": operator.ne, "gt": operator.gt, "gte": operator.ge,
           "lt": operator.lt, "lte": operator.le}
OPS = set(COMPARE) | {"in", "not_in", "contains_any", "is_missing"}


def valid(node, depth=0):
    if depth > 5 or type(node) is not dict:
        return False
    for group in ("all", "any"):
        if set(node) == {group}:
            return type(node[group]) is list and all(valid(c, depth+1) for c in node[group])
    if set(node) == {"not"}:
        return valid(node["not"], depth+1)
    if set(node) != {"fact", "op", "value"} or type(node["fact"]) is not str or not node["fact"]:
        return False
    op, value = node["op"], node["value"]
    if type(op) is not str or op not in OPS:
        return False
    if op == "is_missing":
        return True
    if op in ("gt", "gte", "lt", "lte"):
        return type(value) is int
    if op in ("in", "not_in", "contains_any"):
        types = (str,) if op == "contains_any" else (str, int, bool, type(None))
        return type(value) is list and all(type(v) in types for v in value)
    return type(value) in (str, int, bool, type(None))


def leaves(node):
    if "fact" in node:
        yield node
    elif "not" in node:
        yield from leaves(node["not"])
    else:
        for child in next(iter(node.values())):
            yield from leaves(child)


def references(node):
    return (comparison["fact"] for comparison in leaves(node))


def matches(node, facts):
    if "all" in node:
        return all(matches(child, facts) for child in node["all"])
    if "any" in node:
        return any(matches(child, facts) for child in node["any"])
    if "not" in node:
        return not matches(node["not"], facts)
    fact = facts[node["fact"]]
    op, value = node["op"], node["value"]
    if op == "is_missing":
        return fact is None
    if fact is None:
        return False
    if op in ("in", "not_in"):
        found = any(type(fact) is type(v) and fact == v for v in value)
        return found if op == "in" else not found
    if op == "contains_any":
        return isinstance(fact, str) and any(normalize("NFC", s).lower() in normalize("NFC", fact).lower() for s in value)
    if type(fact) is not type(value) or (op not in ("eq", "neq") and type(fact) is not int):
        return False
    return COMPARE[op](fact, value)


def evaluate(rules, default, resolver):
    facts = {key: resolver.get(key) for key in sorted({k for r in rules for k in references(r["when"])})}
    matched = []
    for rule in rules:
        if matches(rule["when"], facts):
            matched.append(rule)
            if rule["stop"]:
                break
    outcomes = [r["then"] for r in matched] or [default]
    rank = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}
    decision = max((o["decision"] for o in outcomes), key=rank.get)
    reasons = list(dict.fromkeys(o["reason"] for o in outcomes if o["reason"] != "NONE")) or ["NONE"]
    freeze = any(o.get("freeze") and o["decision"] == "DECLINE" for o in outcomes)
    return decision, reasons, [r["id"] for r in matched], freeze, {k:v for k,v in facts.items() if not k.startswith("event.")}
