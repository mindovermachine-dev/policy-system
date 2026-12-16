"""`write-docs` regenerates the tables of the packaged document and of the site page."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from ps_service.domain_schema.__main__ import build_parser, main
from ps_service.domain_schema.errors import DomainSchemaError
from ps_service.domain_schema.freshness import (
    GENERATED_DOCS,
    PACKAGED_DOC,
    SITE_DOC,
    write_docs,
)
from ps_service.domain_schema.render_doc import begin_marker

_REPO = Path(__file__).resolve().parents[3]


def _copy_tree(tmp_path: Path) -> Path:
    for relative in GENERATED_DOCS:
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(_REPO / relative, target)
    return tmp_path


def _stale_catalog(root: Path, document: str) -> None:
    path = root / document
    path.write_text(
        path.read_text(encoding="utf-8").replace("| `DEFINES` |", "| `DEFINES_STALE` |", 1),
        encoding="utf-8",
    )


@pytest.mark.parametrize("document", GENERATED_DOCS)
def test_write_docs_repairs_a_stale_region_and_nothing_else(tmp_path: Path, document: str) -> None:
    """The stale table is the only difference, so the repair restores the committed bytes."""
    root = _copy_tree(tmp_path)
    _stale_catalog(root, document)
    assert b"DEFINES_STALE" in (root / document).read_bytes()

    write_docs(root)

    for relative in GENERATED_DOCS:
        assert (root / relative).read_bytes() == (_REPO / relative).read_bytes()


def test_write_docs_writes_nothing_when_one_document_is_malformed(tmp_path: Path) -> None:
    root = _copy_tree(tmp_path)
    _stale_catalog(root, PACKAGED_DOC)
    site = root / SITE_DOC
    site.write_text(begin_marker("edge-catalog") + "\n", encoding="utf-8")

    with pytest.raises(DomainSchemaError):
        write_docs(root)

    assert b"DEFINES_STALE" in (root / PACKAGED_DOC).read_bytes()


def test_write_docs_on_the_committed_tree_changes_nothing(tmp_path: Path) -> None:
    """The committed documents are already fresh, so regeneration is a no-op."""
    root = _copy_tree(tmp_path)
    before = {document: (root / document).read_bytes() for document in GENERATED_DOCS}

    write_docs(root)

    for document, content in before.items():
        assert (root / document).read_bytes() == content
        assert content.count(begin_marker("edge-catalog").encode()) == 1


def test_write_docs_subcommand_runs_against_repo_root(tmp_path: Path) -> None:
    root = _copy_tree(tmp_path)
    _stale_catalog(root, PACKAGED_DOC)

    assert main(["write-docs", "--repo-root", str(root)]) == 0

    assert b"DEFINES_STALE" not in (root / PACKAGED_DOC).read_bytes()


def test_write_docs_is_a_known_subcommand_and_write_intake_is_not() -> None:
    parser = build_parser()

    assert parser.parse_args(["write-docs"]).command == "write-docs"
    with pytest.raises(SystemExit):
        parser.parse_args(["write-intake"])
