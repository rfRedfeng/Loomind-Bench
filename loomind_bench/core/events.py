"""Lightweight in-process SSE EventBus for live workspace updates."""
from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import Any, Dict, Optional, Set


class EventBus:
    """Thread-safe pub/sub bus broadcasting mutation events to SSE subscribers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._subscribers: Set[asyncio.Queue] = set()

    def set_loop(self, loop: Optional[asyncio.AbstractEventLoop]) -> None:
        with self._lock:
            self._loop = loop

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=64)
        with self._lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        with self._lock:
            self._subscribers.discard(q)

    def publish(self, event_type: str, payload: Optional[Dict[str, Any]] = None) -> None:
        msg = json.dumps(
            {
                "type": event_type,
                "ts": int(time.time()),
                "data": payload or {},
            },
            ensure_ascii=False,
        )
        with self._lock:
            loop = self._loop
            subs = list(self._subscribers)

        if not subs:
            return

        def _deliver() -> None:
            for q in subs:
                try:
                    q.put_nowait(msg)
                except asyncio.QueueFull:
                    try:
                        q.get_nowait()
                        q.put_nowait(msg)
                    except Exception:
                        pass

        if loop is not None and loop.is_running():
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is loop:
                _deliver()
            else:
                loop.call_soon_threadsafe(_deliver)
        else:
            _deliver()
