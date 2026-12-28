import uuid

from vwkanban.mcp.limit import RateLimit


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def test_burst_then_steady_rate_per_key():
    clock = Clock()
    limit = RateLimit(rate=5, burst=3, clock=clock)
    a, b = uuid.uuid4(), uuid.uuid4()
    assert [limit.take(a) for _ in range(3)] == [0, 0, 0]
    assert limit.take(a) == 0.2  # one call refills in 1/5 s
    assert limit.take(b) == 0  # another token has its own bucket
    clock.t = 0.2
    assert limit.take(a) == 0
    assert limit.take(a) > 0
    clock.t = 100
    assert [limit.take(a) for _ in range(3)] == [0, 0, 0]  # refills only up to the burst
    assert limit.take(a) > 0
