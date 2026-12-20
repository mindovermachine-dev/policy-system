"""Tests for `TokenBucketLimiter`: burst, refill, key independence and the tracked-key bound."""

from __future__ import annotations

import pytest

from ps_service.throttling import TokenBucketLimiter


class _Clock:
    """A settable monotonic clock."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _limiter(
    clock: _Clock, *, limit: int = 3, window: int = 60, keys: int = 100
) -> TokenBucketLimiter:
    return TokenBucketLimiter(
        limit=limit, window_seconds=window, max_tracked_keys=keys, clock=clock
    )


def test_a_key_may_send_the_limit_in_a_burst_and_is_refused_after() -> None:
    limiter = _limiter(_Clock(), limit=3)

    allowed = [limiter.try_acquire("a") for _ in range(3)]

    assert allowed == [None, None, None]
    assert limiter.try_acquire("a") == 20  # one token refills every 60 / 3 seconds


def test_a_refused_key_is_allowed_again_after_the_retry_time() -> None:
    clock = _Clock()
    limiter = _limiter(clock, limit=3)
    for _ in range(3):
        limiter.try_acquire("a")
    retry_after = limiter.try_acquire("a")
    assert retry_after is not None

    clock.now += retry_after

    assert limiter.try_acquire("a") is None


def test_the_retry_time_is_never_below_one_second() -> None:
    limiter = _limiter(_Clock(), limit=600, window=1)
    for _ in range(600):
        limiter.try_acquire("a")

    assert limiter.try_acquire("a") == 1


def test_one_key_over_its_limit_does_not_affect_another_key() -> None:
    limiter = _limiter(_Clock(), limit=1)
    limiter.try_acquire("a")

    assert limiter.try_acquire("a") is not None
    assert limiter.try_acquire("b") is None


def test_new_keys_past_the_cap_share_the_overflow_bucket_and_memory_stays_bounded() -> None:
    limiter = _limiter(_Clock(), limit=2, keys=3)
    for key in ("a", "b", "c"):
        limiter.try_acquire(key)

    flood = [limiter.try_acquire(f"new-{index}") for index in range(1000)]

    assert limiter.tracked_key_count == 3
    assert flood[:2] == [None, None]
    assert all(retry_after is not None for retry_after in flood[2:])


def test_a_flood_of_new_keys_does_not_reset_a_tracked_key_that_is_over_its_limit() -> None:
    limiter = _limiter(_Clock(), limit=1, keys=1)
    limiter.try_acquire("a")
    assert limiter.try_acquire("a") is not None

    for index in range(100):
        limiter.try_acquire(f"new-{index}")

    assert limiter.try_acquire("a") is not None


def test_a_tracked_key_whose_bucket_refilled_makes_room_for_a_new_key() -> None:
    clock = _Clock()
    limiter = _limiter(clock, limit=1, window=10, keys=1)
    limiter.try_acquire("a")
    clock.now += 10

    limiter.try_acquire("b")

    assert limiter.tracked_key_count == 1
    assert limiter.try_acquire("b") is not None  # "b" has its own, now empty, bucket


@pytest.mark.parametrize(("limit", "window", "keys"), [(0, 60, 10), (10, 0, 10), (10, 60, 0)])
def test_a_number_below_one_is_refused(limit: int, window: int, keys: int) -> None:
    with pytest.raises(ValueError, match="at least 1"):
        TokenBucketLimiter(limit=limit, window_seconds=window, max_tracked_keys=keys)
