"""Event bus: fan-out of live events to WebSocket clients (thread-safe).

Agents run inside LangGraph worker threads; they call bus.emit(...) and the
message is scheduled onto the FastAPI event loop.
"""
import asyncio
import json
import threading
import time
from collections import deque
from contextlib import contextmanager
from typing import Any


class Bus:
    def __init__(self) -> None:
        self.loop: asyncio.AbstractEventLoop | None = None
        self.clients: set = set()
        self.recent: deque = deque(maxlen=500)
        self.traces: deque = deque(maxlen=400)
        self._lock = threading.Lock()
        self._local = threading.local()

    @contextmanager
    def muted(self):
        """Inside this block, traces from this thread are dropped (what-if runs must not look like real decisions)."""
        self._local.muted = True
        try:
            yield
        finally:
            self._local.muted = False

    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop

    def connect(self, ws) -> None:
        """Add an accepted, signed-in socket to the broadcast list."""
        self.clients.add(ws)

    def disconnect(self, ws) -> None:
        self.clients.discard(ws)

    def emit(self, type_: str, payload: Any, keep: bool = True) -> None:
        msg = {"type": type_, "ts": time.time(), "payload": payload}
        if keep:
            with self._lock:
                self.recent.append(msg)
        loop = self.loop
        if loop is None or loop.is_closed() or not self.clients:
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            loop.create_task(self._broadcast(msg))
        else:
            asyncio.run_coroutine_threadsafe(self._broadcast(msg), loop)

    async def _broadcast(self, msg: dict) -> None:
        data = json.dumps(msg, default=str, ensure_ascii=False)
        dead = []
        for ws in list(self.clients):
            try:
                await ws.send_text(data)
            except Exception:
                dead.append(ws)
        for d in dead:
            self.clients.discard(d)

    def trace(self, agent: str, message: str, source: str = "rules", data: Any = None,
              disruption_id: str | None = None, level: str = "info") -> None:
        if getattr(self._local, "muted", False):
            return
        t = {
            "agent": agent,
            "message": message,
            "source": source,
            "data": data,
            "disruption_id": disruption_id,
            "level": level,
            "ts": time.time(),
        }
        with self._lock:
            self.traces.append(t)
        self.emit("trace", t, keep=False)

    def reset(self) -> None:
        with self._lock:
            self.recent.clear()
            self.traces.clear()


bus = Bus()
