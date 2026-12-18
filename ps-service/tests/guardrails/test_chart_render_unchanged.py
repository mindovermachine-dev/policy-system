"""Chart render guard: the rendered chart matches committed snapshots.

The chart is rendered with the real `helm` for the production-safe base (no profile file) and
for each profile file (`values-eval.yaml`, `values-azure.yaml`, `values-non-azure.yaml`), each
with fixed placeholder credentials, and compared with the snapshots in
`ps-service/tests/fixtures/chart-render`. A chart change that alters a rendered manifest fails
here until the snapshot is re-recorded, so every change to what the chart renders is a visible
diff in review.

Two things vary between renders and are normalised before comparing: the values the chart
generates at random (passwords and tokens in Secrets), and the chart version, which every
release bumps. The fixed placeholder credentials stay as they are, so the snapshot shows which
Secret keys the chart renders.

To re-record after an intended change, run with `UPDATE_CHART_RENDER_SNAPSHOTS=1`.
"""

from __future__ import annotations

import os
import re
from typing import TYPE_CHECKING

import pytest
import yaml

from guardrails.chart_render import (
    CHART_DIR,
    render_text,
    require_helm,
    require_subchart_archives,
)
from guardrails.migration_sources import REPO_ROOT

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

SNAPSHOT_DIR = REPO_ROOT / "ps-service" / "tests" / "fixtures" / "chart-render"
UPDATE_VARIABLE = "UPDATE_CHART_RENDER_SNAPSHOTS"

PLACEHOLDER_API_KEY = "placeholder-api-key"
PLACEHOLDER_API_BASE = "https://llm.example.invalid"
GENERATED_VALUE = "<generated>"
CHART_VERSION = "<chart-version>"

PLACEHOLDER_VALUES = (
    f"llm.azure.apiKey={PLACEHOLDER_API_KEY}",
    f"llm.azure.apiBase={PLACEHOLDER_API_BASE}",
    "psService.localTestBypass.enabled=true",
)
"""Settings every profile needs to render: they keep the azure provider and no identity provider,
and the chart refuses to render without credentials or authentication. The LLM Secret is not
supplied through `llm.existingSecret`, so the chart renders it and the snapshot shows its keys."""

PROFILES: Mapping[str, Sequence[str]] = {
    "base": (),
    "eval": ("values-eval.yaml",),
    "azure": ("values-azure.yaml",),
    "non-azure": ("values-non-azure.yaml",),
}

SECRET_ENTRY = re.compile(r'^(  [A-Za-z0-9_.-]+): "(.*)"$', re.MULTILINE)
DOCUMENT_SEPARATOR = re.compile(r"^---$", re.MULTILINE)


def _chart_version() -> str:
    chart = yaml.safe_load((CHART_DIR / "Chart.yaml").read_text("utf-8"))
    return str(chart["version"])


def _normalise_secret(document: str) -> str:
    """Replace each Secret entry the chart generates at random, keeping the fixed placeholders."""

    def keep_placeholder(entry: re.Match[str]) -> str:
        if entry.group(2) == PLACEHOLDER_API_KEY:
            return entry.group(0)
        return f'{entry.group(1)}: "{GENERATED_VALUE}"'

    return SECRET_ENTRY.sub(keep_placeholder, document)


def normalise(manifest: str, chart_version: str) -> str:
    """Return `manifest` with generated Secret values and the chart version replaced."""
    documents = DOCUMENT_SEPARATOR.split(manifest)
    normalised = [
        _normalise_secret(document)
        if re.search(r"^kind: Secret$", document, re.MULTILINE)
        else document
        for document in documents
    ]
    return "---".join(normalised).replace(chart_version, CHART_VERSION)


def _render_profile(values_files: Sequence[str]) -> str:
    helm = require_helm()
    require_subchart_archives()
    manifest = render_text(
        helm,
        CHART_DIR,
        PLACEHOLDER_VALUES,
        values_files=[CHART_DIR / name for name in values_files],
    )
    return normalise(manifest, _chart_version())


def _snapshot_path(profile: str) -> Path:
    return SNAPSHOT_DIR / f"{profile}.snap"


@pytest.mark.parametrize("profile", sorted(PROFILES))
def test_chart_render_matches_the_committed_snapshot(profile: str) -> None:
    rendered = _render_profile(PROFILES[profile])
    snapshot = _snapshot_path(profile)
    if os.environ.get(UPDATE_VARIABLE) == "1":
        snapshot.parent.mkdir(parents=True, exist_ok=True)
        snapshot.write_text(rendered, "utf-8")
    assert snapshot.is_file(), (
        f"{snapshot} is missing. How to fix: run with {UPDATE_VARIABLE}=1 on the unchanged chart"
    )
    assert rendered == snapshot.read_text("utf-8"), (
        f"the {profile} render differs from {snapshot}. If the change is intended, re-record with "
        f"{UPDATE_VARIABLE}=1 and review the snapshot diff"
    )


def test_generated_secret_values_do_not_change_the_normalised_render() -> None:
    first = _render_profile(PROFILES["eval"])
    second = _render_profile(PROFILES["eval"])
    assert first == second
