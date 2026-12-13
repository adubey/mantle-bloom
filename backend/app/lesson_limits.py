"""A small per-client rate limit for the unauthenticated lesson routes (#1229). No numpy: the
hosted public process uses it before it wakes the simulation worker."""

from __future__ import annotations

import threading
import time
from collections import OrderedDict, deque
from typing import Callable


class RateLimiter:
    """At most `max_events` per `window_s` for each key, remembering at most `max_keys` keys
    (the least recently seen is forgotten first, so a flood of distinct keys cannot grow memory)."""

    def __init__(
        self, max_events: int, window_s: float, max_keys: int = 4096, clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_events = max_events
        self.window_s = window_s
        self.max_keys = max_keys
        self._clock = clock
        self._lock = threading.Lock()
        self._events: OrderedDict[str, deque[float]] = OrderedDict()

    def exhausted(self, key: str) -> bool:
        """Whether `key` is at its limit now, without counting an event."""
        now = self._clock()
        with self._lock:
            events = self._events.get(key)
            if events is None:
                return False
            while events and now - events[0] >= self.window_s:
                events.popleft()
            return len(events) >= self.max_events

    def allow(self, key: str) -> bool:
        now = self._clock()
        with self._lock:
            events = self._events.pop(key, None)
            if events is None:
                events = deque()
            while events and now - events[0] >= self.window_s:
                events.popleft()
            allowed = len(events) < self.max_events
            if allowed:
                events.append(now)
            self._events[key] = events
            while len(self._events) > self.max_keys:
                self._events.popitem(last=False)
            return allowed
