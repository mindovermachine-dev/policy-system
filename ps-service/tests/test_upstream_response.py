"""Tests for `ps_service.upstream_response`, the bounded read of upstream response bodies."""

from __future__ import annotations

import io

import pytest

from ps_service.upstream_response import (
    DEFAULT_MAX_RESPONSE_BYTES,
    UpstreamResponseTooLargeError,
    configure_max_response_bytes,
    max_response_bytes,
    read_response_body,
)


class _EndlessBody:
    """A response body that never ends, recording how many bytes were read from it."""

    def __init__(self) -> None:
        self.bytes_read = 0

    def read(self, amount: int, /) -> bytes:
        self.bytes_read += amount
        return b"x" * amount


def test_default_limit_is_100_mebibytes() -> None:
    assert max_response_bytes() == DEFAULT_MAX_RESPONSE_BYTES == 104_857_600


def test_configure_replaces_the_limit() -> None:
    configure_max_response_bytes(1024)

    assert max_response_bytes() == 1024


@pytest.mark.parametrize("max_bytes", [0, -1])
def test_configure_rejects_a_limit_that_is_not_positive(max_bytes: int) -> None:
    with pytest.raises(ValueError, match="must be positive"):
        configure_max_response_bytes(max_bytes)


def test_body_at_the_limit_is_returned_whole() -> None:
    configure_max_response_bytes(10)

    assert read_response_body(io.BytesIO(b"0123456789")) == b"0123456789"


def test_empty_body_is_returned_as_empty_bytes() -> None:
    assert read_response_body(io.BytesIO(b"")) == b""


def test_body_longer_than_one_read_chunk_is_returned_whole() -> None:
    body = bytes(range(256)) * 1024

    assert read_response_body(io.BytesIO(body)) == body


def test_body_one_byte_over_the_limit_raises() -> None:
    configure_max_response_bytes(10)

    with pytest.raises(UpstreamResponseTooLargeError) as raised:
        read_response_body(io.BytesIO(b"0123456789A"))

    assert raised.value.max_bytes == 10


def test_endless_body_stops_one_byte_past_the_limit() -> None:
    configure_max_response_bytes(100_000)
    body = _EndlessBody()

    with pytest.raises(UpstreamResponseTooLargeError):
        read_response_body(body)

    assert body.bytes_read == 100_001


def test_too_large_error_names_the_limit_and_no_body_bytes() -> None:
    configure_max_response_bytes(10)

    with pytest.raises(UpstreamResponseTooLargeError) as raised:
        read_response_body(io.BytesIO(b"secret-body-content"))

    assert "10-byte limit" in str(raised.value)
    assert "secret" not in str(raised.value)
