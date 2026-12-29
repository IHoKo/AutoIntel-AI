"""Protect the OpenAI bill from too many questions."""

import time
from collections import deque
from collections.abc import Callable
from threading import Lock


class RateLimit:
    """Allow a number of questions in any 60 seconds, for all visitors together."""

    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._per_minute = per_minute
        self._clock = clock
        self._times: deque[float] = deque()
        self._lock = Lock()

    def allow(self) -> bool:
        with self._lock:
            now = self._clock()
            while self._times and now - self._times[0] >= 60:
                self._times.popleft()
            if len(self._times) >= self._per_minute:
                return False
            self._times.append(now)
            return True
