"""The docs describe the near-miss merge batch flow and no one-review merge.

Reads the real markdown and source files off disk; no fakes. A near miss is merged only through
`merge-near-misses`, one passkey approval for the reviews the officer chose, and read back with
`check-near-miss-merges`. The statements below are the ones a reader relies on: which tools exist,
who may call them, what is signed once, what each merge writes, and what `unsettled` means.
"""

from __future__ import annotations

from pathlib import Path

from ps_test_support.architecture_pages import all_pages, system_path

_REPO = Path(__file__).resolve().parents[3]
_NEAR_MISS_PAGE = _REPO / "docs" / "content" / "use" / "near-misses" / "index.md"
_AUDIT_PAGE = _REPO / "docs" / "content" / "operate" / "audit-log" / "index.md"
_TROUBLESHOOTING = _REPO / "docs" / "content" / "operate" / "troubleshooting" / "index.md"
_README = _REPO / "README.md"
_SKILLS_README = _REPO / "ps-skills" / "readme.md"
_CUC_06 = system_path("ps-client/use-cases/resolve-near-miss")
_EMIT = _REPO / "ps-service" / "src" / "ps_service" / "audit" / "emit.py"


def _text(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


def test_near_miss_page_describes_the_batch_flow_and_the_status_tool() -> None:
    section = _text(_NEAR_MISS_PAGE)

    for phrase in (
        "`merge-near-misses`",
        "`check-near-miss-merges`",
        "One approval can cover any number of reviews",
        "Claude does not choose them for you",
        "No approval is created until you have accepted them all",
        "`merged`",
        "`failed`",
        "`unsettled`",
        "not yet known",
    ):
        assert phrase in section, phrase
    assert "one at a time" in section


def test_audit_page_table_describes_one_row_per_batch_merge() -> None:
    text = _text(_AUDIT_PAGE).lower()

    assert "each merge of a batch writes its own `capability.merge` or `role.merge` row" in text


def test_readme_names_the_batch() -> None:
    assert "many near-miss merges under one passkey approval" in _text(_README)
    skills = _text(_SKILLS_README)
    assert "merges a set of chosen near-miss reviews under one passkey approval" in skills


def test_operations_guide_names_the_batch_in_the_signing_failure_row() -> None:
    text = _text(_TROUBLESHOOTING)

    assert "a near-miss merge batch included" in text
    assert "a near-miss Capability merge included" not in text


def test_emit_conventions_describe_one_row_per_batch_merge() -> None:
    text = " ".join(_EMIT.read_text(encoding="utf-8").split())

    assert "Passkey-approved near-miss merge batch" in text
    assert "one `capability.merge` or `role.merge` row per merge" in text
    assert "a `failed` row for a merge that did not happen" in text


def test_architecture_lists_the_new_tools_in_the_authorization_table_and_the_action_rows() -> None:
    text = all_pages()

    assert "| `merge-near-misses` | `ComplianceOfficer`, explicit grant | Refused |" in text
    assert "| `check-near-miss-merges` | Real authenticated session;" in text
    assert "| MergeNearMisses |" in text
    assert "| CheckNearMissMerges |" in text
    assert "near_miss_batch.py`" in text
    assert "near_miss_batch_status.py`" in text
    assert "`unsettled`" in text
    assert "| `resolve-near-miss` | None | Accepted | `near_miss_tools.py` |" in text


def test_architecture_no_longer_describes_the_single_merge_entry_point() -> None:
    text = all_pages()

    assert "`resolve-near-miss` (`merge`)" not in text
    assert "resolve-near-miss(merge)" not in text
    assert 'resolve-near-miss(..., "merge")' not in text
    assert "GET /near-misses/approvals" not in text
    assert "`keep-separate` or `merge`" not in text


def test_cuc_06_describes_one_approval_for_a_chosen_set() -> None:
    text = _text(_CUC_06)

    assert "one passkey approval" in text
    assert "`merge-near-misses`" in text
    assert "`check-near-miss-merges`" in text
    assert "chosen set" in text
    assert "`unsettled`" in text
    assert "acknowledg" in text
    assert "`resolve-near-miss`" in text
    assert "(`merge-roles`, same `ComplianceOfficer`" not in text
