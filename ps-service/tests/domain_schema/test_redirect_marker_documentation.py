"""Every document passage that lists the redirect markers names `ResolvedCapability` too.

`REDIRECT_MARKER_LABELS` in `domain_schema/vocabulary_exceptions.py` holds the `Merged<Kind>`
markers a cleanup merge leaves and the `ResolvedCapability` marker Company Merge leaves for a
semantic Capability resolution. The passages pinned here enumerate that set, an exclusion set
built from it, what Company Merge follows, or how a raw-Cypher reader should treat the markers,
so each must name the resolution marker as well. Passages that describe what one cleanup merge,
unmerge or near-miss merge writes per kind are not pinned: those never write or read a
`ResolvedCapability`.

Each passage is found by quoted anchor text, never by line number. A passage is the paragraph,
list item or table row holding the anchor.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from ps_test_support.architecture_pages import component_path, system_path

_REPO = Path(__file__).resolve().parents[3]
_COMPANY_MERGE = component_path("Company Merge")
_EXPORT = component_path("Export")
_RESTORE = component_path("Restore")
_GRAPH_CLEANUP = component_path("Graph Cleanup")
_GRAPH_WRITE_GATEWAY = component_path("Graph Write Gateway")
_COMPONENTS = system_path("components")
_DUPLICATES = _REPO / "docs" / "content" / "concepts" / "duplicates" / "index.md"
_DC_PACKAGED = (
    _REPO / "ps-service" / "src" / "ps_service" / "mcp_interface" / "ps-domain-concepts.md"
)
_CLEANUP_PAGE = _REPO / "docs" / "content" / "use" / "duplicates" / "index.md"
_SKILLS = _REPO / "ps-skills" / "ps-plugin" / "skills"
_QNA = _SKILLS / "ps-qna" / "SKILL.md"
_UNMERGE = _SKILLS / "ps-graph-cleanup" / "references" / "unmerge.md"

_RESOLUTION_MARKER = "ResolvedCapability"
_CAPABILITY_LIFECYCLE = "**Lifecycle:** Either pre-populated as part of a canonical capability"

# A line that opens a new passage: a list item, a numbered item, a table row or a heading.
_PASSAGE_START = re.compile(r"^\s*(?:[-*]\s|\d+\.\s|\||#)")

_PASSAGES = [
    pytest.param(
        _COMPANY_MERGE,
        "- Groups: the merge stage submits one group per write step",
        id="ca-groups",
    ),
    pytest.param(
        _COMPANY_MERGE,
        "- A Capability id that matches a `MergedCapability` marker",
        id="ca-capability-redirect",
    ),
    pytest.param(
        _EXPORT,
        "- Serializes per-instrument `{short}_baseline`/`{short}_native` graphs only",
        id="ca-export",
    ),
    pytest.param(
        _RESTORE,
        "- A restored baseline never carries a cleanup marker",
        id="ca-restore",
    ),
    pytest.param(
        _GRAPH_CLEANUP,
        "| Capability merge markers |",
        id="ca-cleanup-capability-markers",
    ),
    pytest.param(
        _GRAPH_CLEANUP,
        "- Company Merge keeps its add/merge-only contract",
        id="ca-company-merge-contract",
    ),
    pytest.param(_GRAPH_CLEANUP, "**Curated content and restore:**", id="ca-curated-content"),
    pytest.param(_GRAPH_CLEANUP, "**Readers need no merge filter:**", id="ca-readers"),
    pytest.param(_GRAPH_WRITE_GATEWAY, "**operational labels:**", id="ca-operational-labels"),
    pytest.param(_COMPONENTS, "| [Company Merge](", id="components-company-merge"),
    pytest.param(_DC_PACKAGED, _CAPABILITY_LIFECYCLE, id="domain-concepts-packaged"),
    pytest.param(_DUPLICATES, "Markers can form a chain", id="site-duplicates"),
    pytest.param(
        _CLEANUP_PAGE, "| `ResolvedCapability` | `id` of the replaced", id="use-duplicates"
    ),
    pytest.param(_QNA, "A `MergedCapability` node", id="ps-qna-skill"),
    pytest.param(_UNMERGE, "It takes only `merged_id`", id="ps-graph-cleanup-unmerge"),
]


def _passages_holding(path: Path, anchor: str) -> list[str]:
    """Every paragraph, list item or table row of `path` whose lines contain `anchor`."""
    passages: list[list[str]] = []
    current: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or (_PASSAGE_START.match(line) and current):
            if current:
                passages.append(current)
            current = []
        if line.strip():
            current.append(line)
    if current:
        passages.append(current)
    return ["\n".join(lines) for lines in passages if anchor in "\n".join(lines)]


@pytest.mark.parametrize(("path", "anchor"), _PASSAGES)
def test_passage_listing_the_merge_markers_names_the_resolution_marker(
    path: Path, anchor: str
) -> None:
    passages = _passages_holding(path, anchor)

    assert passages, f"anchor {anchor!r} not found in {path.relative_to(_REPO)}"
    for passage in passages:
        assert _RESOLUTION_MARKER in passage, passage
