"""Run practice, a missing-slot + model update, and 30 concurrent payments."""
import argparse
import asyncio
import json
import secrets
from datetime import datetime, timedelta
from pathlib import Path
from time import monotonic
from uuid import uuid4

import httpx


async def wait_until_ready(client):
    async def poll():
        while True:
            began = monotonic()
            try:
                r = await client.get("/health", timeout=4)
                if r.status_code == 200 and r.json() == {"status": "ok"}:
                    return
            except (httpx.HTTPError, ValueError):
                pass
            await asyncio.sleep(max(0, 5 - (monotonic() - began)))
    await asyncio.wait_for(poll(), 90)


class Check:
    def __init__(self, client):
        self.client = client
        self.rows = []

    async def send(self, case, event, expected_status, expected):
        started = monotonic()
        row = {"case": case, "seq": event["seq"], "ok": False}
        self.rows.append(row)
        try:
            r = await asyncio.wait_for(self.client.post("/decide", json=event), 8)
            elapsed = monotonic() - started
            body = r.json()
            row.update(status=r.status_code, seconds=round(elapsed, 6), decision=body.get("decision"))
            if (elapsed >= 8 or r.status_code != expected_status
                    or any(body.get(k) != v for k, v in expected.items())
                    or ("amount" in event and r.status_code == 200 and not body.get("explanation"))):
                raise ValueError(f"{case} seq {event['seq']}: expected {expected_status} {expected}, got {r.status_code} {body}")
            row["ok"] = True
            return body
        finally:
            row.setdefault("seconds", round(monotonic() - started, 6))

    async def practice(self, night):
        session = uuid4().hex
        deliveries = {row["event"]["seq"]: row for row in night["deliveries"]}
        waves = {seq: wave["order"] for wave in night["waves"] for seq in wave.get("order", [])}
        sent = set()
        async def send_one(seq, delay):
            await asyncio.sleep(delay)
            row = deliveries[seq]
            expected = {k:v for k,v in row["body"].items() if k != "explanation"}
            body = await self.send("practice", {**row["event"], "session_id": session}, row["status"], expected)
            if seq == 6:
                print("Practice seq 6:", body["decision"], body["matched_rules"], body["balance_after"])
        for seq in deliveries:
            if seq not in sent:
                order = waves.get(seq, [seq])
                await asyncio.gather(*(send_one(s, i * .03) for i, s in enumerate(order)))
                sent.update(order)


ACK = {"decision": "ACK", "actions": [], "matched_rules": [], "reason_codes": ["NONE"]}


async def stress(check, night):
    # Reuse official account and customer field shapes in an independent night.
    session = uuid4().hex
    start = night["deliveries"][0]["event"]
    money = next(row["event"] for row in night["deliveries"] if row["event"]["type"] == "TRANSFER")
    origin = datetime.fromisoformat(start["ts"])
    def envelope(seq, kind):
        stamp = (origin + timedelta(seconds=seq)).isoformat()
        return {"session_id": session, "seq": seq, "ts": stamp, "received_at": stamp, "type": kind}

    threshold = 100000 + secrets.randbelow(9000000)
    opening = 4 * threshold
    rules = {"version": "initial", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}
    config = {**start["config"], "gap_timeout_ms": 1500, "hold_capacity_per_hour": 40,
              "accounts": [{**a, "balance": opening} for a in start["config"]["accounts"]], "rules": rules}
    await check.send("start", {**envelope(1, "SESSION_START"), "config": config}, 200, ACK)
    # This paraphrase takes the fallback branch. A fresh threshold exercises a new cache key.
    text = (f"If the amount of this payment is at least {threshold} Taka, hold it as mule activity "
            "and keep checking the rest.")
    updated = {**rules, "version": "probe", "rules": [{"id":"timing","priority":1,"enabled":True,"text":text}]}
    await check.send("gap-and-compile", {**envelope(3, "RULES_UPDATE"), "rules": updated}, 200, ACK)
    if check.rows[-1]["seconds"] < config["gap_timeout_ms"] / 1000:
        raise ValueError("Missing sequence was skipped before the configured gap expired")
    await check.send("skipped-slot", envelope(2, "SESSION_END"), 409, {"error": "STALE_SEQ"})
    balance = opening
    def payment(seq, amount):
        return {**money, **envelope(seq, "TRANSFER"), "rail": "NPSB", "amount": amount}
    for seq, delta in enumerate((-1, 0, 1), 4):
        amount = threshold + delta
        balance -= amount
        expected = {"decision": "APPROVE" if delta < 0 else "HOLD", "balance_after": balance,
                    "matched_rules": [] if delta < 0 else ["timing"],
                    "reason_codes": ["NONE"] if delta < 0 else ["MULE_ACTIVITY"], "actions": []}
        await check.send("boundary", payment(seq, amount), 200, expected)
    async def small(seq):
        return await check.send("burst", payment(seq, 1), 200, {"decision":"APPROVE",
                                "balance_after": balance - (seq - 6), "matched_rules": [],
                                "actions": [], "reason_codes":["NONE"]})
    results = await asyncio.gather(*(small(seq) for seq in range(36, 6, -1)), return_exceptions=True)
    for result in results:
        if isinstance(result, BaseException):
            raise result
    await check.send("end", envelope(37, "SESSION_END"), 200, ACK)


async def run(args):
    report = {"base_url": args.base_url, "passed": False, "requests": []}
    try:
        async with httpx.AsyncClient(base_url=args.base_url, trust_env=False, timeout=8) as client:
            check = Check(client)
            report["requests"] = check.rows
            await wait_until_ready(client)
            night = json.loads(args.file.read_text(encoding="utf-8"))
            await check.practice(night)
            await stress(check, night)
            report["passed"] = True
    except (ValueError, OSError, httpx.HTTPError, asyncio.TimeoutError) as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if not report["passed"]:
        raise SystemExit(f"FAIL: {report.get('error')}. Details in {args.report}")
    for name in ("practice", "gap-and-compile", "burst"):
        times = [r["seconds"] for r in check.rows if r["case"] == name]
        print(f"{name}: {len(times)} requests, slowest {max(times):.3f}s")
    print(f"PASS: {len(check.rows)} requests under 8s. Report: {args.report}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--report", type=Path, default=Path("phase4-report.json"))
    asyncio.run(run(parser.parse_args()))
