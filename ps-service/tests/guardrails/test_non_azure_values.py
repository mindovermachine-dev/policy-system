"""Non-Azure values guard: the example values file renders and validates, and the check bites.

`values-non-azure.yaml` is the example for a cluster that is not Azure. It is rendered with the real
`helm`, and `scripts/validate-chart-non-azure.sh` validates the `HTTPRoute` and `ExternalSecret`
objects of the render against the pinned schemas in `deploy/schemas`. The script is the
`trunk-worthy` check, so the tests here run it as it runs there, and run it against a render and a
schema it must reject, so a check that cannot fail does not pass.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from typing import TYPE_CHECKING, Any, cast

import pytest

from guardrails.chart_render import (
    CHART_DIR,
    render,
    render_text,
    require_helm,
    require_subchart_archives,
)
from guardrails.migration_sources import REPO_ROOT

if TYPE_CHECKING:
    from pathlib import Path

VALUES_FILE = CHART_DIR / "values-non-azure.yaml"
SCRIPT = REPO_ROOT / "scripts" / "validate-chart-non-azure.sh"
SCHEMA_DIR = REPO_ROOT / "deploy" / "schemas"
SCRIPT_TIMEOUT_SECONDS = 300.0
AZURE_PROVISIONER = "disk.csi.azure.com"


def _run_script(
    *arguments: str, schema_dir: Path | None = None
) -> subprocess.CompletedProcess[str]:
    """Run the check script with the given extra `helm template` arguments."""
    bash = shutil.which("bash")
    assert bash is not None
    environment = {"PATH": os.environ["PATH"], "HOME": os.environ["HOME"]}
    if schema_dir is not None:
        environment["SCHEMA_DIR"] = str(schema_dir)
    return subprocess.run(  # noqa: S603 - bash is a shutil.which-resolved absolute path; the script and its arguments are test-owned
        [bash, str(SCRIPT), *arguments],
        capture_output=True,
        text=True,
        timeout=SCRIPT_TIMEOUT_SECONDS,
        check=False,
        env=environment,
        cwd=REPO_ROOT,
    )


@pytest.fixture(scope="module")
def documents() -> list[dict[str, Any]]:
    helm = require_helm()
    require_subchart_archives()
    return render(helm, CHART_DIR, [], values_files=[VALUES_FILE])


@pytest.fixture(scope="module")
def manifest_text() -> str:
    helm = require_helm()
    require_subchart_archives()
    return render_text(helm, CHART_DIR, [], values_files=[VALUES_FILE])


def test_the_example_renders_gateway_routes_and_external_secrets(
    documents: list[dict[str, Any]],
) -> None:
    kinds = {document["kind"] for document in documents}

    assert {"HTTPRoute", "ExternalSecret"} <= kinds


def test_the_example_names_no_azure_provisioner(manifest_text: str) -> None:
    assert AZURE_PROVISIONER not in manifest_text


def test_the_example_renders_no_ingress(documents: list[dict[str, Any]]) -> None:
    assert [d for d in documents if d["kind"] == "Ingress"] == []


def test_the_example_renders_no_nodeport_service(documents: list[dict[str, Any]]) -> None:
    node_ports = [
        d["metadata"]["name"]
        for d in documents
        if d["kind"] == "Service" and d["spec"].get("type") == "NodePort"
    ]

    assert node_ports == []


def test_the_example_renders_no_storage_class(documents: list[dict[str, Any]]) -> None:
    assert [d for d in documents if d["kind"] == "StorageClass"] == []


def test_the_check_script_passes_on_the_example() -> None:
    result = _run_script()

    assert result.returncode == 0, result.stdout + result.stderr


def test_the_check_script_rejects_a_nodeport_service() -> None:
    result = _run_script("--set", "falkordb.browser.enabled=true")

    assert result.returncode != 0
    assert "NodePort" in result.stdout + result.stderr


def test_the_check_script_rejects_an_ingress() -> None:
    result = _run_script("--set", "ingress.enabled=true")

    assert result.returncode != 0
    assert "Ingress" in result.stdout + result.stderr


def test_the_check_script_rejects_an_azure_provisioner() -> None:
    result = _run_script(
        "--set",
        "durableStorageClass.existingClassName=",
        "--set",
        f"durableStorageClass.provisioner={AZURE_PROVISIONER}",
    )

    assert result.returncode != 0
    assert AZURE_PROVISIONER in result.stdout + result.stderr


@pytest.mark.parametrize(
    ("schema_file", "kind"),
    [("httproute_v1.json", "HTTPRoute"), ("externalsecret_v1.json", "ExternalSecret")],
)
def test_the_check_script_rejects_an_object_that_breaks_its_schema(
    tmp_path: Path, schema_file: str, kind: str
) -> None:
    schema = cast("dict[str, Any]", json.loads((SCHEMA_DIR / schema_file).read_text("utf-8")))
    schema["required"] = [*schema.get("required", []), "notInTheSchemaOfTheKind"]
    for other in SCHEMA_DIR.glob("*.json"):
        shutil.copy(other, tmp_path / other.name)
    (tmp_path / schema_file).write_text(json.dumps(schema), encoding="utf-8")

    result = _run_script(schema_dir=tmp_path)

    assert result.returncode != 0
    assert kind in result.stdout + result.stderr
