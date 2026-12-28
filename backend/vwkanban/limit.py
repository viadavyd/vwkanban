"""Rate limits: a token bucket per key, in memory (one worker). The defaults are for MCP
tool calls (design §3.8), one bucket per agent token. Per token, not per IP: at a hackathon a
whole room shares one IP, and one runaway agent shouldn't slow everyone else's."""

import asyncio
import time
from collections.abc import Callable, Hashable
from dataclasses import dataclass

from vwkanban.errors import ApiError

RATE = 5.0  # tool calls per second, sustained
BURST = 30  # calls allowed at once after a quiet spell

# Reading a whole board (boards/big.py) runs one at a time: at the size limits one takes tens
# of MB. Waiters must not hold a DB connection (commit first), and whoever has it must not
# wait for a board lock.
big_read = asyncio.Lock()


@dataclass
class _Bucket:
    tokens: float
    at: float


class RateLimit:
    def __init__(
        self,
        rate: float = RATE,
        burst: int = BURST,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.rate = rate
        self.burst = burst
        self.clock = clock
        self._buckets: dict[Hashable, _Bucket] = {}

    def take(self, key: Hashable) -> float:
        """Spends one call for `key`. Returns 0 if allowed, else the seconds to wait."""
        now = self.clock()
        if len(self._buckets) > 1000:  # drop buckets idle long enough to be full again
            idle = self.burst / self.rate
            self._buckets = {k: b for k, b in self._buckets.items() if now - b.at < idle}
        b = self._buckets.get(key)
        if b is None:
            b = self._buckets[key] = _Bucket(tokens=float(self.burst), at=now)
        b.tokens = min(float(self.burst), b.tokens + (now - b.at) * self.rate)
        b.at = now
        if b.tokens >= 1:
            b.tokens -= 1
            return 0.0
        return (1 - b.tokens) / self.rate

    def give_back(self, key: Hashable) -> None:
        """Undoes one `take` (a login that turned out right doesn't count)."""
        if b := self._buckets.get(key):
            b.tokens = min(float(self.burst), b.tokens + 1)


def limit_user(limit: RateLimit, user_id: Hashable) -> None:
    """429 when the user is over `limit`."""
    if limit.take(user_id):
        raise ApiError(429, "rate_limited", "too many requests, wait a minute")
