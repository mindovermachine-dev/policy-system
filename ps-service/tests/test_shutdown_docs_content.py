"""Content lint: the docs describe the shutdown stop budget.

The architecture doc and the Helm values reference both name it. Anchors are quoted text,
never line numbers.
"""

from __future__ import annotations

from pathlib import Path

from ps_test_support.architecture_pages import all_pages, component_page

_REPO = Path(__file__).resolve().parents[2]
_VALUES_REFERENCE = _REPO / "docs" / "content" / "reference" / "helm-values" / "index.md"
_BUDGET_SETTING = "PS_SERVICE_SHUTDOWN_STOP_BUDGET_SECONDS"


def test_architecture_doc_has_no_fixed_reconciler_stop_timeout() -> None:
    assert "stop_reconciler(timeout=5.0)" not in all_pages()


def test_architecture_process_harness_names_the_shutdown_stop_budget() -> None:
    section = component_page("Process Harness")

    assert _BUDGET_SETTING in section


def test_values_reference_documents_the_termination_grace_formula() -> None:
    text = _VALUES_REFERENCE.read_text(encoding="utf-8")

    assert "terminationGracePeriodSeconds" in text
    assert "`gracefulShutdownSeconds + 15 + 5`" in text
    assert _BUDGET_SETTING in text
