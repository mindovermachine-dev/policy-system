"""The PS Service architecture pages agree with each other and with the documents around them.

The index lists every component and links its page (and no page is missing from the index), every
component is in the list of all components of the system, and every domain concept in
the mapping table is a heading of the domain model or a term of the mutation log vocabulary.
"""

from __future__ import annotations

import re
from pathlib import Path

from ps_test_support.architecture_pages import (
    SERVICE_PAGES,
    component_page,
    index_page,
    system_page,
)

_REPO = Path(__file__).resolve().parents[3]
_SITE = _REPO / "docs" / "content"
_DOMAIN_MODEL = _SITE / "reference" / "domain-model" / "index.md"
_MUTATION_LOG = _SITE / "concepts" / "mutation-log" / "index.md"
_COMPONENT_ROW = re.compile(
    r"^\| \[([^\]]+)\]\(\./([a-z-]+)/\) \| `(ps\.service\.\w+)` \|", re.MULTILINE
)
# Defined by the adapters of each source, not by the domain model.
_NOT_IN_THE_MODEL = {"Native structural elements"}


def _section(text: str, heading: str) -> str:
    return text.split(f"\n{heading}\n", 1)[1].split("\n## ", 1)[0]


def _components() -> list[tuple[str, str, str]]:
    return _COMPONENT_ROW.findall(_section(index_page(), "## Components"))


def test_the_index_links_exactly_the_component_pages_that_exist() -> None:
    linked = [slug for _, slug, _ in _components()]

    assert len(linked) == len(set(linked))
    assert set(linked) == {page.parent.name for page in SERVICE_PAGES.glob("*/index.md")}


def test_every_component_page_is_titled_as_the_index_names_it() -> None:
    for name, _, _ in _components():
        assert f"\ntitle: {name}\n" in component_page(name), name


def test_every_component_is_in_the_list_of_all_components() -> None:
    section = _section(system_page("components"), "## PS Service")
    rows = [line for line in section.splitlines() if line.startswith("| [")]

    missing = [
        name
        for name, _, path in _components()
        if not any(row.startswith(f"| [{name}](") and row.endswith(f"| {path} |") for row in rows)
    ]

    assert missing == []


def test_the_ps_cli_page_and_the_list_of_all_components_name_the_same_components() -> None:
    own = re.findall(
        r"^\| \[([^\]]+)\]\(#[a-z-]+\) \| `(ps\.cli\.\w+)` \|", system_page("ps-cli"), re.MULTILINE
    )
    listed = re.findall(
        r"^\| \[([^\]]+)\]\(\.\./ps-cli/#[a-z-]+\) \|.*\| (ps\.cli\.\w+) \|$",
        _section(system_page("components") + "\n## ", "## PS-Cli"),
        re.MULTILINE,
    )

    assert own
    assert own == listed


def test_every_mapped_domain_concept_is_defined_on_the_site() -> None:
    model = {
        line.removeprefix("## ").replace(" ", "").lower()
        for line in _DOMAIN_MODEL.read_text(encoding="utf-8").splitlines()
        if line.startswith("## ")
    }
    vocabulary = _section(_MUTATION_LOG.read_text(encoding="utf-8"), "## Vocabulary").lower()
    table = _section(index_page(), "## Domain concepts and their components")
    concepts = [
        line.split("|")[1].strip()
        for line in table.splitlines()
        if line.startswith("| ") and not line.startswith(("| Domain concept", "| ---"))
    ]

    assert concepts
    undefined = [
        concept
        for concept in concepts
        if not any(concept.startswith(name) for name in _NOT_IN_THE_MODEL)
        and concept.replace(" ", "").lower() not in model
        and f"| {concept.lower().removeprefix('canonical ')} |" not in vocabulary
    ]
    assert undefined == []
