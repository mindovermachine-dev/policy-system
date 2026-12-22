"""Tests for ``ps_service.logging.redaction``: the one redaction rule for log fields."""

from __future__ import annotations

import pytest

from ps_service.logging.redaction import FAILURE_DETAIL_MAX_LEN, failure_detail


class _UnprintableError(Exception):
    """An exception whose own ``__str__`` raises."""

    def __str__(self) -> str:
        message = "cannot render"
        raise ValueError(message)


def test_failure_detail_redacts_every_secret_and_location_shape() -> None:
    exc = RuntimeError(
        "Bearer tok-1 api_key=tok-2 https://db.example/x db.internal:5432 /srv/data/db"
    )

    detail = failure_detail(exc)

    for leaked in ("tok-1", "tok-2", "db.example", "db.internal", "5432", "/srv/data"):
        assert leaked not in detail
    assert "[redacted-secret]" in detail
    assert "[redacted-url]" in detail
    assert "[redacted-addr]" in detail
    assert "[redacted-path]" in detail


def test_failure_detail_caps_the_text() -> None:
    assert len(failure_detail(RuntimeError("x" * 5000))) == FAILURE_DETAIL_MAX_LEN


def test_failure_detail_of_an_empty_message_is_empty() -> None:
    assert failure_detail(RuntimeError()) == ""


def test_failure_detail_never_reads_the_repr() -> None:
    assert failure_detail(RuntimeError("plain")) == "plain"


def test_failure_detail_falls_back_to_the_class_name_when_str_raises() -> None:
    """A broken ``__str__`` must not mask the failure the caller is logging."""
    assert failure_detail(_UnprintableError()) == "_UnprintableError"


@pytest.mark.parametrize("message", ["", "no secrets here", "HTTP 503 Service Unavailable"])
def test_failure_detail_leaves_harmless_text_unchanged(message: str) -> None:
    assert failure_detail(RuntimeError(message)) == message
