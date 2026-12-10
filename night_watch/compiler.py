"""Compile enabled rules once, sharing a bounded cache across sessions."""
import asyncio
import json
import os
from collections import OrderedDict
from dataclasses import asdict

import httpx

from .english import Unsupported, dissect, parse_condition
from .features import BUILTINS, EVENT_PATHS, FEATURES
from .rule_tree import OPS, leaves, valid


class CompilationFailed(Exception):
    pass


class Ollama:
    async def condition(self, text):
        catalog = {f"f.{key}": asdict(spec) for key, spec in FEATURES.items()}
        glossary = {
            "event.amount": "amount of this payment in whole Taka",
            "since": "whole minutes since latest matching event",
            "latest": "latest matching event's field, even if missing",
            "big": "amount >= 10000", "small": "amount <= 100",
            "failed": "unsuccessful login", "successful": "successful login",
            "new_payee": "first_seen absent or null",
            "txn.amount_pct_of_monthly_avg": "floor(amount*100/max(1,avg_monthly_out))",
            "counterparty.is_new": "never paid before",
            "counterparty.first_seen_days": "calendar days since first payment",
            "txn.geo_is_home": "current geo equals customer's home",
        }
        prompt = (
            "Translate only the condition of the supplied banking rule to a JSON tree. "
            "Leaf: {fact,op,value}. Groups: {all:[...]}, {any:[...]}, {not:child}. "
            "Use an undefined fact name for unknown meanings/windows. Keep quoted literals exactly. "
            "Preserve group scope, strict types and explicit comparisons. Output only the tree. "
            "Each history feature specifies matching types and key, minutes, operation, field, "
            "current-event inclusion and filter. Use only the reference below.\n"
            + json.dumps({"ops": sorted(OPS), "builtins": sorted(BUILTINS), "glossary": glossary,
                          "event_fields": sorted("event."+p for p in EVENT_PATHS), "features": catalog},
                         separators=(",", ":"))
        )
        url = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
        async with httpx.AsyncClient(timeout=None, trust_env=False) as client:
            response = await client.post(url + "/api/chat", json={
                "model": os.getenv("LLM_MODEL", "qwen2.5:3b"), "stream": False,
                "format": "json", "options": {"temperature": 0, "num_ctx": 8192},
                "messages": [{"role": "system", "content": prompt}, {"role": "user", "content": text}],
            })
            response.raise_for_status()
            return json.loads(response.json()["message"]["content"])


class Compiler:
    def __init__(self, model=None):
        self.model = model or Ollama()
        self.cache = OrderedDict()
        self.timeout = float(os.getenv("LLM_TIMEOUT_SECONDS", "5"))

    async def rule(self, text):
        if text in self.cache:
            self.cache.move_to_end(text)
            return self.cache[text]
        words, literals, outcome, stop = dissect(text)
        try:
            tree = parse_condition(words, literals)
        except Unsupported:
            tree = await self.model.condition(text)
            if not valid(tree):
                raise CompilationFailed("invalid model condition")
            for comparison in leaves(tree):
                if comparison["fact"] == "txn.amount":
                    comparison["fact"] = "event.amount"
        else:
            if not valid(tree):
                raise CompilationFailed("invalid parsed condition")
        values = []
        for comparison in leaves(tree):
            value = comparison["value"]
            values.extend(value if isinstance(value, list) else [value])
        if any(literal not in values for literal in literals):
            raise CompilationFailed("compiled condition lost a quoted literal")
        result = {"when": tree, "then": outcome, "stop": stop}
        self.cache[text] = result
        if len(self.cache) > 256:
            self.cache.popitem(last=False)
        return result

    async def ruleset(self, raw, remaining):
        async def compile_all():
            compiled = []
            for r in sorted(raw["rules"], key=lambda r: (r["priority"], r["id"])):
                if r["enabled"]:
                    compiled.append({"id": r["id"], **await self.rule(r["text"])})
            return compiled
        try:
            return await asyncio.wait_for(compile_all(), max(0, min(remaining, self.timeout)))
        except (asyncio.TimeoutError, httpx.HTTPError, ValueError, KeyError, TypeError, RecursionError) as exc:
            raise CompilationFailed("could not compile complete ruleset") from exc
