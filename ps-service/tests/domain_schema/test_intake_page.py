"""The intake format page of the site lists exactly what the intake schema accepts.

People and AI assistants write import files from this page, so a property it leaves out is never
used, and one it invents gets a file refused. Reads the real page and the generated schema.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from ps_service.domain_schema import DOMAIN_SCHEMA
from ps_service.domain_schema.intake import generate_intake_schema
from ps_service.ingestion.adapters.internal_seed.schema import validate_seed_document

_REPO = Path(__file__).resolve().parents[3]
_PAGE = (_REPO / "docs/content/reference/intake-format/index.md").read_text("utf-8")
_DEFS = json.loads(generate_intake_schema(DOMAIN_SCHEMA))["$defs"]
_LABELS = _DEFS["nodeLabel"]["enum"]


def _section(heading: str) -> str:
    """The text from `heading` to the next heading of any level."""
    after = _PAGE.split(f"\n{heading}\n", 1)[1]
    return re.split(r"^#{2,3} ", after, maxsplit=1, flags=re.MULTILINE)[0]


def _rows(section: str) -> list[list[str]]:
    """The cells of each table row whose first cell is a code span."""
    return [
        [cell.strip() for cell in line.strip("|").split("|")]
        for line in section.splitlines()
        if line.startswith("| `")
    ]


@pytest.mark.parametrize("label", _LABELS)
def test_page_lists_the_properties_of_each_node_and_which_are_required(label: str) -> None:
    definition = _DEFS[f"{label[0].lower()}{label[1:]}Properties"]
    rows = _rows(_section(f"### `{label}`"))

    assert {row[0].strip("`"): row[1] for row in rows} == {
        name: "Yes" if name in definition["required"] else "No" for name in definition["properties"]
    }


@pytest.mark.parametrize("label", _LABELS)
def test_page_names_every_allowed_value(label: str) -> None:
    definition = _DEFS[f"{label[0].lower()}{label[1:]}Properties"]
    values = {row[0].strip("`"): row[2] for row in _rows(_section(f"### `{label}`"))}

    for name, spec in definition["properties"].items():
        for allowed in [*spec.get("enum", []), *([spec["const"]] if "const" in spec else [])]:
            assert f"`{allowed}`" in values[name], f"{label}.{name}: {allowed}"


def test_page_lists_every_edge_type() -> None:
    listed = {row[0].strip("`") for row in _rows(_section("## Edges"))}

    assert listed == set(_DEFS["edge"]["properties"]["type"]["enum"])


def test_example_on_the_page_is_accepted_by_the_schema() -> None:
    example = _PAGE.split("\n## Example\n", 1)[1].split("```json\n", 1)[1].split("```", 1)[0]

    validate_seed_document(json.loads(example))
