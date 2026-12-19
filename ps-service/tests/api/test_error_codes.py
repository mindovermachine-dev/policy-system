"""Tests for `ps_service.api.error_codes`, the code table the REST API and MCP tools share."""

from __future__ import annotations

import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ps_service.api.error_codes import (
    API_ERROR_CODES,
    INTERNAL_ERROR_CODE,
    ApiErrorCode,
    api_error_code_for,
)
from ps_service.api.error_handlers import register_exception_handlers
from ps_service.api.errors import AccessDeniedError, PipelineStageError

_CODE_PATTERN = re.compile(r"^[a-z][a-z_]*$")


def _instance_of(entry: ApiErrorCode) -> Exception:
    """An instance of the entry's type, built without its constructor, whose arguments vary."""
    error = entry.error_type.__new__(entry.error_type)
    if entry.is_stage_failure:
        error.stage = "merge"  # pyright: ignore[reportAttributeAccessIssue]  # stage errors carry `stage` and `reason`
        error.reason = "the stage failed"  # pyright: ignore[reportAttributeAccessIssue]
    return error


def test_every_code_is_lower_snake_case() -> None:
    assert [e.code for e in API_ERROR_CODES if not _CODE_PATTERN.match(e.code)] == []


def test_no_two_error_types_share_a_code_and_no_type_is_listed_twice() -> None:
    codes = [e.code for e in API_ERROR_CODES]
    types = [e.error_type for e in API_ERROR_CODES]

    assert len(set(codes)) == len(codes)
    assert len(set(types)) == len(types)
    assert INTERNAL_ERROR_CODE not in codes


def test_lookup_finds_the_entry_of_the_exact_type() -> None:
    entry = api_error_code_for(AccessDeniedError("denied"))

    assert entry is not None
    assert entry.code == "access_denied"
    assert entry.http_status == 403


def test_lookup_finds_the_entry_of_a_base_class_for_a_subclass() -> None:
    class NarrowerAccessDeniedError(AccessDeniedError):
        pass

    entry = api_error_code_for(NarrowerAccessDeniedError("denied"))

    assert entry is not None
    assert entry.code == "access_denied"


def test_lookup_returns_none_for_an_error_with_no_entry() -> None:
    assert api_error_code_for(RuntimeError("boom")) is None


def test_stage_errors_are_marked_as_stage_failures() -> None:
    entry = api_error_code_for(PipelineStageError(stage="merge", reason="failed"))

    assert entry is not None
    assert entry.is_stage_failure
    assert entry.code == "pipeline_stage_failed"


@pytest.mark.parametrize("entry", API_ERROR_CODES, ids=lambda e: e.code)
def test_a_rest_route_raising_the_type_answers_the_table_status_and_code(
    entry: ApiErrorCode,
) -> None:
    app = FastAPI()
    register_exception_handlers(app)
    exc = _instance_of(entry)

    async def _raise() -> None:
        raise exc

    app.add_api_route("/raise", _raise, methods=["GET"])

    response = TestClient(app, raise_server_exceptions=False).get("/raise")

    assert response.status_code == entry.http_status
    assert response.json()["error"]["code"] == entry.code
    assert (response.json()["error"]["failing_stage"] == "merge") is entry.is_stage_failure
