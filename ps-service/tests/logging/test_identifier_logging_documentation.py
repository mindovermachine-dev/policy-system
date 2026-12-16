"""Documentation lint for the rule that log entries carry no user identifier.

A whole-tree docs lint, a deliberate exception to the one-to-one `tests/` to `src/` mirror: it
reads the container architecture and the Python coding standard and pins that their statements
about what each log entry carries match the code. Matched phrases are assembled by concatenation
so this file does not match its own scan.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from ps_test_support.architecture_pages import all_pages, component_page

_REPO = Path(__file__).resolve().parents[3]
_PYTHON_STANDARD = (
    _REPO / "docs" / "content" / "development" / "coding-standards" / "python" / "index.md"
)


def _architecture_row(action: str) -> str:
    """Return the container-architecture table row for `action`."""
    prefix = f"| {action} |"
    rows = [line for line in all_pages().splitlines() if line.startswith(prefix)]
    assert len(rows) == 1, f"expected one {action} row, found {len(rows)}"
    return rows[0]


def test_container_architecture_verify_token_row_logs_no_token_claim_on_success() -> None:
    row = _architecture_row("VerifyToken")

    assert "`sub`" + "+" + "`iss` on success" not in row
    assert "`outcome=success` with no token claim" in row


def test_architecture_logging_section_attaches_no_local_test_principal_to_query_entries() -> None:
    text = all_pages()

    assert "attached to every query" + "'s structured log entry" not in text


def test_container_architecture_logging_section_says_log_entries_carry_no_user_identifier() -> None:
    logging_section = component_page("Logging")

    assert (
        "Log entries carry no user identifier; actor attribution is in the Audit component."
        in logging_section
    )


def test_python_standard_target_state_sentence_no_longer_lists_user_identifiers() -> None:
    text = _PYTHON_STANDARD.read_text(encoding="utf-8")
    [target_state] = [line for line in text.splitlines() if "Target state, not current" in line]

    assert "user " + "identifiers" not in target_state
    assert target_state == "- Target state, not current behaviour: a closed outcome vocabulary."


def test_container_architecture_restore_row_names_the_mcp_caller_label_as_the_restore_actor() -> (
    None
):
    row = _architecture_row("RestoreInstrumentFromCatalog")

    assert "`actor` argument is set to that same " + "resolved principal" not in row
    assert "`actor` argument is the fixed MCP caller label `mcp`" in row


_TRIAD_TOOL_ROWS = (
    "IngestRegulation",
    "CheckRegulations",
    "ListNearMisses",
    "ResolveNearMiss",
    "GetCatalogListing",
    "RestoreInstrumentFromCatalog",
)


@pytest.mark.parametrize("action", _TRIAD_TOOL_ROWS)
def test_container_architecture_tool_rows_no_longer_say_the_log_triad_carries_the_principal(
    action: str,
) -> None:
    row = _architecture_row(action)

    assert "carrying the resolved " + "principal" not in row
    assert "actor-identified " + "log lines" not in row
    assert (
        "log triad correlated by one `run_id`; the caller is attributed in the audit trail" in row
    )


@pytest.mark.parametrize("action", _TRIAD_TOOL_ROWS)
def test_container_architecture_tool_rows_close_the_audit_trail_clause_with_punctuation(
    action: str,
) -> None:
    row = _architecture_row(action)

    assert re.search(r"not the log[.,]", row), f"{action}: clause runs into the next sentence"
