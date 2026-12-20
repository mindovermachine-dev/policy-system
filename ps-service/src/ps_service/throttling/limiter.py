"""A bounded, in-memory token-bucket rate limiter.

Each key (a client address, or a principal in one route group) has its own bucket. A bucket holds
at most `limit` tokens and refills at `limit` tokens per `window_seconds`, so a caller can send
`limit` requests in a burst and then one request every `window_seconds / limit` seconds. A request
takes one token; with no token left it is refused and told how long to wait.

State lives in this process only, so the limits assume one PS Service replica. Memory is bounded
by `max_tracked_keys`: when a new key arrives and the table is full, the least recently used key
is dropped only if its bucket has refilled (dropping it loses nothing). Otherwise the new key
shares one overflow bucket with every other key that could not be tracked, so a flood of new keys
can neither grow memory nor reset the buckets of the keys already tracked.

Not thread-safe. Every call comes from the ASGI event loop and never awaits, so calls cannot
interleave.
"""

from __future__ import annotations

import math
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Hashable


@dataclass
class _Bucket:
    """The tokens one key has left, as of `updated_at` on the limiter's clock."""

    tokens: float
    updated_at: float


class TokenBucketLimiter:
    """Allow at most `limit` requests per `window_seconds` for each key.

    Attributes:
        limit: The bucket size: the most requests one key may send in a burst.
        window_seconds: The time in which an empty bucket refills completely.
    """

    def __init__(
        self,
        *,
        limit: int,
        window_seconds: int,
        max_tracked_keys: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Create an empty limiter.

        Args:
            limit: The most requests one key may send in a burst; at least 1.
            window_seconds: The time in which an empty bucket refills completely; at least 1.
            max_tracked_keys: The most keys tracked at once, besides the overflow bucket; at
                least 1.
            clock: Monotonic time source in seconds; a test can pass its own.

        Raises:
            ValueError: If any of the numbers is below 1.
        """
        if limit < 1 or window_seconds < 1 or max_tracked_keys < 1:
            message = "limit, window_seconds and max_tracked_keys must each be at least 1"
            raise ValueError(message)
        self.limit = limit
        self.window_seconds = window_seconds
        self._max_tracked_keys = max_tracked_keys
        self._refill_per_second = limit / window_seconds
        self._clock = clock
        self._buckets: OrderedDict[Hashable, _Bucket] = OrderedDict()
        self._overflow: _Bucket | None = None

    @property
    def tracked_key_count(self) -> int:
        """The number of keys with their own bucket, not counting the overflow bucket."""
        return len(self._buckets)

    def try_acquire(self, key: Hashable) -> int | None:
        """Take one token from `key`'s bucket if it has one.

        Args:
            key: The caller's key.

        Returns:
            `None` when the request is allowed; otherwise the whole number of seconds, at least
            1, after which the next request from `key` will be allowed.

        Side Effects:
            Updates `key`'s bucket (or the overflow bucket) and may drop the least recently used
            key whose bucket has refilled.
        """
        now = self._clock()
        bucket = self._bucket_for(key, now)
        bucket.tokens = min(
            float(self.limit),
            bucket.tokens + (now - bucket.updated_at) * self._refill_per_second,
        )
        bucket.updated_at = now
        if bucket.tokens >= 1:
            bucket.tokens -= 1
            return None
        return max(1, math.ceil((1 - bucket.tokens) / self._refill_per_second))

    def _bucket_for(self, key: Hashable, now: float) -> _Bucket:
        """Return `key`'s bucket, creating it, or the overflow bucket when the table is full."""
        bucket = self._buckets.get(key)
        if bucket is not None:
            self._buckets.move_to_end(key)
            return bucket
        if len(self._buckets) >= self._max_tracked_keys and not self._drop_refilled_oldest(now):
            if self._overflow is None:
                self._overflow = _Bucket(tokens=float(self.limit), updated_at=now)
            return self._overflow
        bucket = _Bucket(tokens=float(self.limit), updated_at=now)
        self._buckets[key] = bucket
        return bucket

    def _drop_refilled_oldest(self, now: float) -> bool:
        """Drop the least recently used key if its bucket is full again; report whether it was."""
        oldest_key, oldest = next(iter(self._buckets.items()))
        refilled = oldest.tokens + (now - oldest.updated_at) * self._refill_per_second
        if refilled < self.limit:
            return False
        del self._buckets[oldest_key]
        return True


__all__ = ["TokenBucketLimiter"]
