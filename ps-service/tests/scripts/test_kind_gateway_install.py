"""Offline checks for `scripts/ci/kind-gateway-install.sh` and the files of `deploy/kind-gateway`.

No cluster is needed: the values are rendered with `helm template`, and the script's manifest
assertion runs on that render and on manifests built to fail it.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "ci" / "kind-gateway-install.sh"
KIND_DIR = REPO_ROOT / "deploy" / "kind-gateway"
CHART_DIR = REPO_ROOT / "charts" / "policy-system"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "chart-gateway-kind.yml"
HOST = "ps.gateway.test"
SUBPROCESS_TIMEOUT_SECONDS = 120.0


def _helm() -> str:
    found = shutil.which("helm") or str(Path.home() / ".local" / "bin" / "helm")
    if not Path(found).exists():
        pytest.skip("helm is not installed")
    return found


def _script(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        ["bash", str(SCRIPT), *args],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
        timeout=SUBPROCESS_TIMEOUT_SECONDS,
    )


def _render() -> str:
    arguments = _script("chart-args").stdout.splitlines()
    assert arguments[0] == str(CHART_DIR)
    result = subprocess.run(  # noqa: S603
        [_helm(), "template", "policy-system", *arguments],
        capture_output=True,
        text=True,
        check=True,
        timeout=SUBPROCESS_TIMEOUT_SECONDS,
    )
    return result.stdout


def _documents(text: str) -> list[dict[str, Any]]:
    return [d for d in yaml.safe_load_all(text) if isinstance(d, dict)]


def test_release_renders_routes_for_the_gateway_and_no_ingress_or_nodeport() -> None:
    documents = _documents(_render())

    kinds = [d["kind"] for d in documents]
    routes = [d for d in documents if d["kind"] == "HTTPRoute"]
    assert len(routes) == 2
    for route in routes:
        assert route["spec"]["hostnames"] == [HOST]
        [parent] = route["spec"]["parentRefs"]
        assert (parent["name"], parent["namespace"]) == ("public-gateway", "gateway-system")
    assert "Ingress" not in kinds
    assert not [
        d for d in documents if d["kind"] == "Service" and d["spec"].get("type") == "NodePort"
    ]


def test_manifest_assertion_accepts_the_render(tmp_path: Path) -> None:
    manifest = tmp_path / "render.yaml"
    manifest.write_text(_render(), encoding="utf-8")

    result = _script("assert-manifest", str(manifest))

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("manifest", "message"),
    [
        ("spec:\n  hostAliases:\n    - ip: 10.0.0.1\n", "hostAliases"),
        ("spec:\n  type: NodePort\n", "NodePort"),
        ('spec:\n  type: "NodePort"\n', "NodePort"),
    ],
)
def test_manifest_assertion_rejects_host_aliases_and_nodeports(
    tmp_path: Path, manifest: str, message: str
) -> None:
    path = tmp_path / "manifest.yaml"
    path.write_text(manifest, encoding="utf-8")

    result = _script("assert-manifest", str(path))

    assert result.returncode == 1
    assert message in result.stderr


def test_gateway_listens_on_443_for_the_host_and_the_proxy_node_port_is_mapped_to_it() -> None:
    documents = _documents((KIND_DIR / "gateway.yaml").read_text(encoding="utf-8"))
    gateway = next(d for d in documents if d["kind"] == "Gateway")
    proxy = next(d for d in documents if d["kind"] == "EnvoyProxy")
    cluster = yaml.safe_load((KIND_DIR / "cluster.yaml").read_text(encoding="utf-8"))

    [listener] = gateway["spec"]["listeners"]
    assert (listener["port"], listener["protocol"], listener["hostname"]) == (443, "HTTPS", HOST)
    [patched_port] = proxy["spec"]["provider"]["kubernetes"]["envoyService"]["patch"]["value"][
        "spec"
    ]["ports"]
    [mapping] = cluster["nodes"][0]["extraPortMappings"]
    assert mapping["containerPort"] == patched_port["nodePort"]
    assert mapping["hostPort"] == 443
    assert mapping["listenAddress"] == "127.0.0.1"


def test_values_name_the_gateway_the_host_and_authentik_under_auth() -> None:
    values = yaml.safe_load((KIND_DIR / "values.yaml").read_text(encoding="utf-8"))

    assert values["psService"]["publicUrl"] == f"https://{HOST}"
    assert values["psService"]["auth"]["issuer"].startswith(f"https://{HOST}/auth/")
    assert values["authentik"]["enabled"] is True
    assert values["gatewayApi"]["enabled"] is True
    assert values["gatewayApi"]["parentRef"]["name"] == "public-gateway"
    assert values["gatewayApi"]["parentRef"]["listener"] == "https"


def test_workflow_creates_the_cluster_and_runs_each_step_of_the_script() -> None:
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["gateway"]["steps"]

    runs = [step["run"] for step in steps if "run" in step]
    for command in ("gateway", "chart", "verify"):
        assert f"scripts/ci/kind-gateway-install.sh {command}" in runs
    [kind_step] = [s for s in steps if str(s.get("uses", "")).startswith("helm/kind-action@")]
    assert kind_step["with"]["config"] == "deploy/kind-gateway/cluster.yaml"


def test_workflow_runs_on_a_push_to_issue_branches_and_on_request() -> None:
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    triggers = workflow.get("on", workflow.get(True))

    assert "pull_request" not in triggers
    assert "[0-9]*" in triggers["push"]["branches"]
    assert "scripts/ci/kind-gateway-install.sh" in triggers["push"]["paths"]
    assert "workflow_dispatch" in triggers


def test_coredns_answers_the_host_from_a_hosts_entry() -> None:
    result = _script("coredns-hosts", "10.96.0.7")

    assert result.returncode == 0, result.stderr
    assert result.stdout == f"hosts {{\n        10.96.0.7 {HOST}\n        fallthrough\n    }}"


def test_values_keep_the_authentik_environment_of_the_chart() -> None:
    values = yaml.safe_load((KIND_DIR / "values.yaml").read_text(encoding="utf-8"))

    assert "global" not in values["authentik"]


def test_workflow_runs_the_in_cluster_diagnosis_on_failure() -> None:
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    steps = workflow["jobs"]["gateway"]["steps"]

    [diagnostics] = [s for s in steps if s.get("if") == "failure()"]
    assert "scripts/ci/kind-gateway-install.sh diagnose" in diagnostics["run"]


def test_diagnosis_runs_inside_the_ps_service_container() -> None:
    script = (REPO_ROOT / "scripts/ci/kind-gateway-install.sh").read_text(encoding="utf-8")

    assert "exec" in script and "-c ps-service" in script
    assert "getaddrinfo" in script and "urlopen" in script and "/ps-trust/bundle.crt" in script


@pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl is not installed")
def test_gateway_certificate_verifies_strictly(tmp_path: Path) -> None:
    result = _script("gateway-tls", str(tmp_path))
    assert result.returncode == 0, result.stderr

    openssl = shutil.which("openssl")
    assert openssl
    text = subprocess.run(  # noqa: S603 - openssl is a shutil.which-resolved path; args are literals
        [openssl, "x509", "-in", str(tmp_path / "ca.pem"), "-noout", "-text"],
        capture_output=True,
        text=True,
        check=True,
        timeout=SUBPROCESS_TIMEOUT_SECONDS,
    ).stdout
    assert "CA:TRUE" in text
    assert "Certificate Sign" in text
    assert "Subject Key Identifier" in text
    assert "Authority Key Identifier" in text

    verify = subprocess.run(  # noqa: S603 - openssl is a shutil.which-resolved path; args are literals
        [
            openssl,
            "verify",
            "-x509_strict",
            "-CAfile",
            str(tmp_path / "ca.pem"),
            str(tmp_path / "leaf.pem"),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=SUBPROCESS_TIMEOUT_SECONDS,
    )
    assert verify.returncode == 0, verify.stderr
