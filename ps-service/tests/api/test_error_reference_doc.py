"""The error-responses reference page lists every error code PS Service can return."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from ps_service.api.error_codes import API_ERROR_CODES, INTERNAL_ERROR_CODE
from ps_service.mcp_interface.tool_errors import (
    GRAPH_UNAVAILABLE_CODE,
    MCP_ERROR_CODES,
    UNAUTHENTICATED_CODE,
)
from ps_service.passkey_signing.outcome_errors import LEGACY_OUTCOME_ERROR_CODE
from ps_service.throttling import RATE_LIMITED_CODE

_REPO_ROOT = Path(__file__).resolve().parents[3]
_PAGE = _REPO_ROOT / "docs/content/reference/error-responses/index.md"
_SOURCE_ROOT = _REPO_ROOT / "ps-service/src/ps_service"
_OUTCOME_ERROR_TYPES = frozenset({"OutcomeError", "NearMissMergeError"})
_ROW = re.compile(r"^\| `([a-z_]+)` \|(?: (\d{3}) \|)?", re.MULTILINE)


def _section(heading: str) -> str:
    """Return the text of one `## ` section of the page."""
    text = _PAGE.read_text(encoding="utf-8")
    start = text.index(f"## {heading}\n")
    end = text.find("\n## ", start + 1)
    return text[start : end if end != -1 else len(text)]


def _rows(heading: str) -> dict[str, str | None]:
    """Map each code row of a section's table to its HTTP status column, if it has one."""
    return {code: status or None for code, status in _ROW.findall(_section(heading))}


def _literal_code(call: ast.Call) -> str | None:
    """Return the code an `OutcomeError(...)` or `NearMissMergeError(...)` call passes literally."""
    for keyword in call.keywords:
        if keyword.arg == "code" and isinstance(keyword.value, ast.Constant):
            return str(keyword.value.value)
    if call.args and isinstance(call.args[0], ast.Constant):
        return str(call.args[0].value)
    return None


def _outcome_codes_in_source() -> set[str]:
    """Collect every literal code an outcome error is built with in the service source."""
    codes: set[str] = set()
    for path in _SOURCE_ROOT.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in _OUTCOME_ERROR_TYPES
                and (code := _literal_code(node)) is not None
            ):
                codes.add(code)
    return codes


def test_every_rest_error_code_is_listed_with_its_http_status() -> None:
    rows = _rows("REST error codes")

    for entry in API_ERROR_CODES:
        assert rows.get(entry.code) == str(entry.http_status), entry.code
    assert rows.get(INTERNAL_ERROR_CODE) == "500"
    assert rows.get(UNAUTHENTICATED_CODE) == "401"
    assert rows.get(RATE_LIMITED_CODE) == "429"


def test_every_mcp_only_error_code_is_listed() -> None:
    rows = _rows("MCP tool errors")
    rest_codes = {entry.code for entry in API_ERROR_CODES}

    for entry in MCP_ERROR_CODES:
        assert entry.code in rows or entry.code in rest_codes, entry.code
    assert GRAPH_UNAVAILABLE_CODE in rows
    assert UNAUTHENTICATED_CODE in rows


def test_every_approval_outcome_error_code_is_listed() -> None:
    rows = _rows("Approval outcome errors")
    expected = _outcome_codes_in_source() | {LEGACY_OUTCOME_ERROR_CODE}

    assert expected <= set(rows), sorted(expected - set(rows))
    assert "approval_stale" in expected
