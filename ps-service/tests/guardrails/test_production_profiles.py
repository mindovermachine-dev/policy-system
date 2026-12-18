"""Production profile guard: the base and the production profiles carry no evaluator setting.

`values.yaml` is the production-safe base, and `values-azure.yaml` and `values-non-azure.yaml` are
the production profiles. Each is rendered with the real `helm`, and the render must hold no
NodePort Service, no `ollama` language model and no FalkorDB browser: those belong in
`values-eval.yaml` only. The guard also runs on a copy of the chart whose `values.yaml` has a
NodePort default, so a check that cannot fail does not pass.

The values files are also checked as data: `isProductionProfile` is false only for the evaluator,
and `values-azure.yaml` repeats no value of `values.yaml`.
"""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING, Any, cast

import pytest
import yaml

from guardrails.chart_render import CHART_DIR, render, require_helm, require_subchart_archives

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

PLACEHOLDER_VALUES = (
    "llm.azure.apiKey=placeholder-api-key",
    "llm.azure.apiBase=https://llm.example.invalid",
    "psService.localTestBypass.enabled=true",
)
"""The chart refuses to render without credentials or authentication; these satisfy it."""

PRODUCTION_PROFILES: Mapping[str, Sequence[str]] = {
    "values.yaml": (),
    "values-azure.yaml": ("values-azure.yaml",),
    "values-non-azure.yaml": ("values-non-azure.yaml",),
}
"""Each production render, keyed by the values file it checks."""

BROWSER_TEMPLATE = "falkordb-browser"
MODEL_VARIABLES = ("PS_LLMINTERFACE_MODEL", "PS_LLMINTERFACE_EMBED_MODEL")


def _environment(document: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
    spec = document.get("spec", {}).get("template", {}).get("spec", {})
    for container in [*spec.get("initContainers", []), *spec.get("containers", [])]:
        yield from container.get("env", []) or []


def evaluator_settings(documents: Sequence[Mapping[str, Any]]) -> list[str]:
    """Return one line for each evaluator setting in a render, naming the resource or key."""
    findings: list[str] = []
    for document in documents:
        kind = document.get("kind")
        name = document.get("metadata", {}).get("name", "")
        if kind == "Service" and document.get("spec", {}).get("type") == "NodePort":
            findings.append(f"Service {name} has type NodePort")
        if BROWSER_TEMPLATE in name:
            findings.append(f"{kind} {name} is the FalkorDB browser")
        for variable in _environment(document):
            value = str(variable.get("value", ""))
            if variable.get("name") in MODEL_VARIABLES and value.startswith("ollama/"):
                findings.append(
                    f"{kind} {name} sets {variable['name']}={value} (llm.provider: ollama)"
                )
            if variable.get("name") == "OLLAMA_API_BASE":
                findings.append(f"{kind} {name} sets OLLAMA_API_BASE (llm.provider: ollama)")
    return findings


def _render(chart_dir: Path, values_files: Sequence[str]) -> list[dict[str, Any]]:
    helm = require_helm()
    require_subchart_archives(chart_dir)
    return render(
        helm,
        chart_dir,
        PLACEHOLDER_VALUES,
        values_files=[chart_dir / name for name in values_files],
    )


def _load(name: str) -> dict[str, Any]:
    return cast("dict[str, Any]", yaml.safe_load((CHART_DIR / name).read_text("utf-8")))


def _leaves(values: Mapping[str, Any], prefix: str = "") -> Iterator[tuple[str, Any]]:
    """Yield (dotted key, value) for each leaf; a list is a leaf, because Helm replaces lists."""
    for key, value in values.items():
        path = f"{prefix}{key}"
        if isinstance(value, dict) and value:
            yield from _leaves(cast("dict[str, Any]", value), f"{path}.")
        else:
            yield path, value


def _lookup(values: Mapping[str, Any], dotted: str) -> tuple[bool, Any]:
    current: Any = values
    for part in dotted.split("."):
        if not isinstance(current, dict) or part not in current:
            return False, None
        current = cast("dict[str, Any]", current)[part]
    return True, current


@pytest.mark.parametrize("values_file", sorted(PRODUCTION_PROFILES))
def test_production_render_has_no_evaluator_setting(values_file: str) -> None:
    findings = evaluator_settings(_render(CHART_DIR, PRODUCTION_PROFILES[values_file]))

    assert findings == [], (
        f"the render of {values_file} has evaluator settings: {'; '.join(findings)}. How to fix: "
        "keep values.yaml production-safe and move the setting to values-eval.yaml"
    )


def test_the_evaluator_render_shows_the_guard_can_find_a_setting() -> None:
    findings = evaluator_settings(_render(CHART_DIR, ("values-eval.yaml",)))

    assert any("NodePort" in finding for finding in findings)
    assert any(BROWSER_TEMPLATE in finding for finding in findings)


def test_the_guard_finds_the_ollama_provider() -> None:
    documents = render(
        require_helm(),
        CHART_DIR,
        ("psService.localTestBypass.enabled=true", "llm.provider=ollama"),
    )

    assert any("ollama" in finding for finding in evaluator_settings(documents))


def test_a_nodeport_default_in_values_yaml_fails_the_guard(tmp_path: Path) -> None:
    chart = tmp_path / "policy-system"
    shutil.copytree(CHART_DIR, chart)
    values = chart / "values.yaml"
    base = yaml.safe_load(values.read_text("utf-8"))
    base["psService"]["service"]["type"] = "NodePort"
    values.write_text(yaml.safe_dump(base), "utf-8")

    findings = evaluator_settings(_render(chart, ()))

    assert any("NodePort" in finding for finding in findings)


@pytest.mark.parametrize(
    ("values_file", "expected"),
    [
        ("values.yaml", True),
        ("values-eval.yaml", False),
        ("values-azure.yaml", True),
        ("values-non-azure.yaml", True),
    ],
)
def test_is_production_profile_is_false_only_for_the_evaluator(
    values_file: str, *, expected: bool
) -> None:
    merged = _load("values.yaml")
    merged.update({k: v for k, v in _load(values_file).items() if k == "isProductionProfile"})

    assert merged["isProductionProfile"] is expected


def test_values_azure_repeats_no_value_of_the_base() -> None:
    base = _load("values.yaml")
    repeated = [
        key
        for key, value in _leaves(_load("values-azure.yaml"))
        if _lookup(base, key) == (True, value)
    ]

    assert repeated == [], (
        f"values-azure.yaml sets {', '.join(repeated)} to the value values.yaml already has. "
        "How to fix: delete those keys from values-azure.yaml"
    )
