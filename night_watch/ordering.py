"""Single event-loop ownership: queue mutations never span an await."""
import asyncio
from dataclasses import dataclass
from typing import Awaitable, Callable

from .processor import NightState, EventProcessor
from .validation import EventError

Reply = tuple[int, dict]
Processor = Callable[[NightState, dict, float], Awaitable[Reply]]


@dataclass
class Pending:
    event: dict
    result: asyncio.Future
    arrived: float


class SessionQueue:
    def __init__(self, config: dict, processor: Processor):
        self.state = NightState.from_config(config)
        self.processor = processor
        self.worker = None
        self.next_seq = 1
        self.gap_seconds = config["gap_timeout_ms"] / 1000
        self.pending: dict[int, Pending] = {}
        self.completed: dict[int, tuple[dict, Reply]] = {}
        self.timer: asyncio.TimerHandle | None = None

    async def submit(self, event: dict) -> Reply:
        seq = event["seq"]
        if seq in self.completed:
            original, reply = self.completed[seq]
            self.check_duplicate(original, event)
            return reply
        if seq < self.next_seq:
            raise EventError("STALE_SEQ", 409)
        if seq in self.pending:
            slot = self.pending[seq]
            self.check_duplicate(slot.event, event)
        else:
            self.state.check_accounts(event)
            loop = asyncio.get_running_loop()
            slot = Pending(event, loop.create_future(), loop.time())
            self.pending[seq] = slot
            self.schedule()
        # A disconnected caller must not cancel other copies of its request.
        return await asyncio.shield(slot.result)

    @staticmethod
    def check_duplicate(original: dict, event: dict) -> None:
        if original != event:
            raise EventError("PAYLOAD_MISMATCH", 409)

    def schedule(self) -> None:
        if self.worker is None or self.worker.done():
            self.worker = asyncio.create_task(self.drain())

    async def drain(self) -> None:
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None
        loop = asyncio.get_running_loop()
        while self.pending:
            slot = self.pending.get(self.next_seq)
            if slot is None:
                # Every buffered higher slot is evidence of the current gap.
                # Its waiting time carries forward across multiple missing slots.
                deadline = min(p.arrived for p in self.pending.values()) + self.gap_seconds
                if loop.time() < deadline:
                    self.timer = loop.call_at(deadline, self.schedule)
                    return
                self.next_seq = min(self.pending)
                continue
            try:
                remaining = slot.arrived + 7.5 - loop.time()
                reply = await self.processor(self.state, slot.event, remaining)
            except EventError as exc:
                del self.pending[self.next_seq]
                slot.result.set_result((exc.status, {"error": exc.code}))
                continue  # A corrected event may still take this slot.
            except Exception as exc:
                del self.pending[self.next_seq]
                slot.result.set_exception(exc)
                continue
            del self.pending[self.next_seq]
            self.completed[self.next_seq] = (slot.event, reply)
            self.next_seq += 1
            slot.result.set_result(reply)


class SessionStore:
    def __init__(self, processor: Processor | None = None):
        self.processor = processor or EventProcessor()
        self.sessions: dict[str, SessionQueue] = {}

    async def submit(self, event: dict) -> Reply:
        key = event["session_id"]
        if key not in self.sessions:
            if event["type"] != "SESSION_START":
                raise EventError("UNKNOWN_SESSION")
            self.sessions[key] = SessionQueue(event["config"], self.processor)
        return await self.sessions[key].submit(event)
