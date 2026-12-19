"""Tests for `ps_service.passkey_signing.outcome_errors`, the error shape of an approval outcome."""

from __future__ import annotations

import ast
from datetime import UTC, datetime
from pathlib import Path

from ps_service.graph_cleanup.near_miss_batch_models import NearMissMergeError, NearMissMergeResult
from ps_service.passkey_signing.outcome_errors import (
    LEGACY_OUTCOME_ERROR_CODE,
    OutcomeError,
    normalize_outcome,
    normalize_outcome_error,
)
from ps_service.passkey_signing.store import (
    _row_from_record,  # pyright: ignore[reportPrivateUsage]  # the one place a stored row is mapped
)


def test_an_outcome_error_is_an_object_under_the_error_key() -> None:
    error = OutcomeError("approval_stale", "the graph changed since the preview")

    assert error.as_outcome() == {
        "error": {"code": "approval_stale", "message": "the graph changed since the preview"}
    }


def test_a_legacy_string_error_becomes_an_object_with_the_same_message() -> None:
    assert normalize_outcome_error("this approval could not be executed") == {
        "code": LEGACY_OUTCOME_ERROR_CODE,
        "message": "this approval could not be executed",
    }


def test_an_object_error_is_left_as_it_is() -> None:
    error = {"code": "approval_stale", "message": "changed"}

    assert normalize_outcome_error(error) == error


def test_normalizing_converts_only_the_error_key_and_leaves_the_rest() -> None:
    outcome: dict[str, object] = {"error": "old text", "merged": False}

    assert normalize_outcome(outcome) == {
        "error": {"code": LEGACY_OUTCOME_ERROR_CODE, "message": "old text"},
        "merged": False,
    }
    assert outcome == {"error": "old text", "merged": False}


def test_normalizing_leaves_a_success_or_an_absent_outcome_unchanged() -> None:
    assert normalize_outcome({"merged": True}) == {"merged": True}
    assert normalize_outcome(None) is None


def test_a_stored_row_with_a_legacy_string_error_is_read_in_the_object_form() -> None:
    now = datetime.now(UTC)
    record: tuple[object, ...] = (
        "approval-1",
        b"hash",
        "merge-capabilities",
        {},
        "subject",
        "issuer",
        b"nonce",
        {},
        "signed",
        {"error": "this approval could not be executed; ask for a new approval"},
        now,
        now,
    )

    row = _row_from_record(record)

    assert row.outcome == {
        "error": {
            "code": LEGACY_OUTCOME_ERROR_CODE,
            "message": "this approval could not be executed; ask for a new approval",
        }
    }


def test_a_batch_result_stored_with_a_legacy_string_error_is_read_in_the_object_form() -> None:
    result = NearMissMergeResult.model_validate(
        {"review_id": "r1", "kind": "Capability", "state": "failed", "error": "old text"}
    )

    assert result.error == NearMissMergeError(code=LEGACY_OUTCOME_ERROR_CODE, message="old text")


_OUTCOME_WRITING_PACKAGES = ("passkey_signing", "graph_cleanup")


def _string_errors_in(source: str) -> list[int]:
    lines: list[int] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values, strict=True):
                is_error_key = isinstance(key, ast.Constant) and key.value == "error"
                is_text = isinstance(value, (ast.Constant, ast.JoinedStr, ast.Name)) and not (
                    isinstance(value, ast.Constant) and value.value is None
                )
                if is_error_key and is_text:
                    lines.append(node.lineno)
    return lines


def test_no_approval_code_writes_a_string_error_into_an_outcome() -> None:
    root = Path(__file__).resolve().parents[2] / "src" / "ps_service"
    offenders = [
        f"{path.relative_to(root)}:{line}"
        for package in _OUTCOME_WRITING_PACKAGES
        for path in sorted((root / package).glob("*.py"))
        for line in _string_errors_in(path.read_text())
    ]

    assert offenders == []
