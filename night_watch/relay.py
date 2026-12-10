"""Session-independent model transport; the compiler still validates every reply."""
import asyncio
import secrets
from uuid import uuid4

from fastapi import WebSocket, WebSocketDisconnect

from .compiler import CompilationFailed


class ModelRelay:
    def __init__(self, token):
        if len(token) < 32 or not token.isascii():
            raise ValueError("Configure a long ASCII MODEL_RELAY_TOKEN")
        self.authorization = ("Bearer " + token).encode()
        self.worker = None
        self.pending = {}

    async def serve(self, ws: WebSocket):
        supplied = ws.headers.get("authorization", "").encode()
        if not secrets.compare_digest(supplied, self.authorization) or self.worker is not None:
            await ws.close(code=1008)
            return
        self.worker = ws
        try:
            await ws.accept()
            await ws.send_json({"ready": True})
            while True:
                message = await ws.receive_json()
                future = self.pending.get(message["id"])
                if future is not None and not future.done():
                    if "tree" in message:
                        future.set_result(message["tree"])
                    else:
                        future.set_exception(CompilationFailed("Inference worker failed"))
        except (WebSocketDisconnect, OSError, ValueError, KeyError, TypeError):
            pass
        finally:
            self.worker = None
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(CompilationFailed("Inference worker disconnected"))

    async def condition(self, text):
        if self.worker is None:
            raise CompilationFailed("Inference worker is offline")
        job = uuid4().hex
        future = asyncio.get_running_loop().create_future()
        self.pending[job] = future
        try:
            await self.worker.send_json({"id": job, "rule": text})
            return await future
        except (WebSocketDisconnect, RuntimeError, OSError) as exc:
            raise CompilationFailed("Inference worker transport failed") from exc
        finally:
            self.pending.pop(job, None)
            if future.done() and not future.cancelled():
                future.exception()
            else:
                future.cancel()
