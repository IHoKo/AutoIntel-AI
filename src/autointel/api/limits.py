"""Protect the OpenAI bill from too many questions."""

import time
from collections import Counter, deque
from collections.abc import Callable
from datetime import UTC, date, datetime
from ipaddress import ip_address, ip_network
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


def visitor_key(address: str) -> str:
    """Treat a whole IPv6 home network as one visitor, because it has endless addresses."""
    try:
        parsed = ip_address(address)
    except ValueError:
        return "unknown"
    return str(ip_network(f"{parsed}/64", strict=False)) if parsed.version == 6 else str(parsed)


def _today() -> date:
    return datetime.now(UTC).date()


class VisitorLimit:
    """Allow each visitor a number of questions a day. Addresses stay in memory only."""

    def __init__(self, per_day: int, today: Callable[[], date] = _today) -> None:
        self._per_day = per_day
        self._today = today
        self._day = today()
        self._asked: Counter[str] = Counter()
        self._lock = Lock()

    def allow(self, address: str) -> bool:
        key = visitor_key(address)
        with self._lock:
            if self._today() != self._day:
                self._day = self._today()
                self._asked.clear()
            if self._asked[key] >= self._per_day:
                return False
            self._asked[key] += 1
            return True
