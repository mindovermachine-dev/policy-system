"""Keep the generated artifacts in step with `DOMAIN_SCHEMA`.

`check_artifacts` regenerates every artifact in memory and reports each one that differs from
the committed bytes. `write_docs` regenerates the marked regions of the two documents that hold
generated tables: the packaged domain-concepts document, which PS Service serves, and the domain
model page of the documentation site. Their prose is independent. Nothing here writes the intake
JSON Schema files: they are only compared, never written.
"""

from __future__ import annotations

import difflib
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ps_service.domain_schema.definition import DOMAIN_SCHEMA
from ps_service.domain_schema.errors import DomainSchemaError, MissingArtifactError
from ps_service.domain_schema.intake import generate_intake_schema
from ps_service.domain_schema.render_doc import find_region_ids, render_regions, replace_regions

if TYPE_CHECKING:
    from pathlib import Path

PACKAGED_DOC = "ps-service/src/ps_service/mcp_interface/ps-domain-concepts.md"
SITE_DOC = "docs/content/reference/domain-model/index.md"
GENERATED_DOCS = (PACKAGED_DOC, SITE_DOC)
INTAKE_COPIES = (
    "docs/artifacts/schemas/internal-regulation-intake.v1.schema.json",
    "ps-service/src/ps_service/api/schemas/internal_regulation_intake_v1.schema.json",
    "ps-cli/src/ps_cli/schemas/internal_regulation_intake_v1.schema.json",
)


@dataclass(frozen=True, slots=True)
class Drift:
    """One artifact that no longer matches what the schema generates.

    Attributes:
        artifact: Repository-relative path of the drifted artifact.
        diff: Unified diff from the committed text to the generated text; or a one-line
            explanation when the artifact cannot be regenerated (for example malformed markers).
    """

    artifact: str
    diff: str


def render_document(text: str) -> str:
    """Return `text` with every generated region regenerated from the schema.

    Args:
        text: A document holding generated-region marker pairs.

    Returns:
        The text with each region body replaced; everything outside the markers is unchanged.

    Raises:
        DomainSchemaError: The markers are malformed, or a region id is unknown.
    """
    return replace_regions(text, render_regions(DOMAIN_SCHEMA))


def write_docs(repo_root: Path) -> None:
    """Regenerate the marked regions of every document in `GENERATED_DOCS`.

    Every document is rendered before the first is written, so a malformed one changes nothing.

    Args:
        repo_root: The repository root the document paths are relative to.

    Side Effects:
        Overwrites the documents (as UTF-8 bytes).

    Raises:
        FileNotFoundError: A document does not exist under `repo_root`.
        DomainSchemaError: A document's region markers are malformed.
    """
    paths = [repo_root / document for document in GENERATED_DOCS]
    rendered = [render_document(path.read_bytes().decode("utf-8")) for path in paths]
    for path, text in zip(paths, rendered, strict=True):
        path.write_bytes(text.encode("utf-8"))


def _read(repo_root: Path, artifact: str) -> str:
    """Return the text of `artifact` under `repo_root`, or raise `MissingArtifactError`."""
    try:
        return (repo_root / artifact).read_bytes().decode("utf-8", errors="replace")
    except FileNotFoundError as error:
        raise MissingArtifactError(artifact) from error


def _diff(artifact: str, committed: str, expected: str) -> Drift | None:
    """Return a `Drift` with the unified diff when the texts differ, else `None`."""
    if committed == expected:
        return None
    lines = difflib.unified_diff(
        committed.splitlines(keepends=True),
        expected.splitlines(keepends=True),
        fromfile=f"{artifact} (committed)",
        tofile=f"{artifact} (generated)",
    )
    return Drift(artifact, "".join(lines))


def _document_drift(artifact: str, committed: str) -> Drift | None:
    """Compare a document with its regeneration; malformed markers count as drift."""
    expected_regions = tuple(render_regions(DOMAIN_SCHEMA))
    try:
        if set(find_region_ids(committed)) != set(expected_regions):
            return Drift(artifact, "generated regions differ from the schema's regions\n")
        return _diff(artifact, committed, render_document(committed))
    except DomainSchemaError as error:
        return Drift(artifact, f"{error}\n")


def check_artifacts(repo_root: Path) -> tuple[Drift, ...]:
    """Return one `Drift` per artifact that differs from its regeneration (empty when fresh).

    Compares each document in `GENERATED_DOCS` with its regeneration, and each intake JSON Schema
    copy with the generated intake schema.

    Args:
        repo_root: The repository root the artifact paths are relative to.

    Returns:
        The drifted artifacts in comparison order; empty when every artifact is up to date.

    Side Effects:
        Reads the compared artifacts; writes nothing.

    Raises:
        MissingArtifactError: when any compared artifact is absent under `repo_root`.
    """
    intake = generate_intake_schema(DOMAIN_SCHEMA)
    drifts = [
        *(_document_drift(doc, _read(repo_root, doc)) for doc in GENERATED_DOCS),
        *(_diff(copy, _read(repo_root, copy), intake) for copy in INTAKE_COPIES),
    ]
    return tuple(drift for drift in drifts if drift is not None)
