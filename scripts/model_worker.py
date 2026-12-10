"""Keep the laptop's Ollama on loopback and connect out to the public API."""
import argparse
import asyncio
import getpass
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from night_watch.compiler import Ollama


def socket_url(base):
    url = urlsplit(base)
    local = url.hostname in {"localhost", "127.0.0.1", "::1"}
    if (not url.hostname or url.username or url.password or url.query or url.fragment
            or url.path.strip("/") or not (url.scheme == "https" or local and url.scheme == "http")):
        raise ValueError("Use the HTTPS service origin (HTTP is allowed on loopback)")
    scheme = "wss" if url.scheme == "https" else "ws"
    return f"{scheme}://{url.netloc}/model-relay"


async def serve(ws, model, timeout):
    if json.loads(await ws.recv()).get("ready") is not True:
        raise ValueError("Unexpected relay handshake")
    print("Worker connected. Waiting for model requests.", flush=True)
    tasks = set()
    async def respond(job):
        try:
            tree = await asyncio.wait_for(model.condition(job["rule"]), timeout)
            result = {"id":job["id"], "tree":tree}
        except Exception as exc:
            print("Inference failed:", type(exc).__name__, flush=True)
            result = {"id":job["id"], "error":"inference failed"}
        await ws.send(json.dumps(result))
    def finished(task):
        tasks.discard(task)
        if not task.cancelled():
            task.exception()
    try:
        async for raw in ws:
            job = json.loads(raw)
            if len(tasks) >= 8:
                await ws.send(json.dumps({"id":job["id"], "error":"worker busy"}))
                continue
            task = asyncio.create_task(respond(job))
            tasks.add(task)
            task.add_done_callback(finished)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def run(base):
    load_dotenv(ROOT / ".env")
    url = socket_url(base)
    token = os.getenv("MODEL_RELAY_TOKEN") or getpass.getpass("Render MODEL_RELAY_TOKEN: ")
    if len(token) < 32 or not token.isascii():
        raise SystemExit("Use the generated token from your Render service Environment tab.")
    origin = urlsplit(os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434"))
    if origin.hostname not in {"localhost","127.0.0.1","::1"}:
        raise SystemExit("Set the laptop OLLAMA_BASE_URL to its loopback Ollama service.")
    timeout = float(os.getenv("LLM_TIMEOUT_SECONDS", "5"))
    while True:
        try:
            async with connect(url, additional_headers={"Authorization":"Bearer " + token},
                               open_timeout=15, close_timeout=2, proxy=None) as ws:
                await serve(ws, Ollama(), timeout)
        except (OSError, asyncio.TimeoutError, WebSocketException) as exc:
            print("Relay connection failed:", str(exc), flush=True)
        await asyncio.sleep(5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    asyncio.run(run(parser.parse_args().base_url))
