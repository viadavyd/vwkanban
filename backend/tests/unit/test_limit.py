import uuid

from vwkanban.limit import RateLimit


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


def test_give_back_undoes_a_take_but_never_adds_calls():
    limit = RateLimit(rate=0.001, burst=2, clock=lambda: 0.0)
    limit.give_back("a")  # never taken: nothing
    for _ in range(5):
        assert limit.take("a") == 0
        limit.give_back("a")
    assert [limit.take("a") == 0 for _ in range(3)] == [True, True, False]
