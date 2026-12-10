"""Replay the organiser's practice file against a running local API."""
import argparse
import asyncio
import json
from pathlib import Path
from time import monotonic
from uuid import uuid4

import httpx


async def replay(filename, base_url):
    night = json.loads(filename.read_text(encoding="utf-8"))
    deliveries = night["deliveries"]
    wave_by_seq = {seq: wave["order"] for wave in night["waves"] for seq in wave.get("order", [])}
    by_seq = {row["event"]["seq"]: row for row in deliveries}
    completed = set()
    session = "practice-" + uuid4().hex
    async with httpx.AsyncClient(base_url=base_url, timeout=8, trust_env=False) as client:
        async def send(seq, delay):
            await asyncio.sleep(delay)
            row = by_seq[seq]
            began = monotonic()
            response = await client.post("/decide", json={**row["event"], "session_id": session})
            elapsed = monotonic() - began
            body = response.json()
            expected = row["body"]
            print(f"seq={seq} HTTP {response.status_code} {elapsed:.3f}s", json.dumps(body, ensure_ascii=False))
            graded = {k:v for k,v in expected.items() if k != "explanation"}
            if (elapsed >= 8 or response.status_code != row["status"]
                    or any(body.get(k) != v for k,v in graded.items())
                    or ("amount" in row["event"] and not body.get("explanation"))):
                raise SystemExit(f"FAIL seq={seq}, expected {graded}")
        for row in deliveries:
            seq = row["event"]["seq"]
            if seq in completed:
                continue
            order = wave_by_seq.get(seq, [seq])
            await asyncio.gather(*(send(s, index * .03) for index,s in enumerate(order)))
            completed.update(order)
    print(f"PASS {len(completed)} deliveries")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    asyncio.run(replay(args.file, args.base_url))
