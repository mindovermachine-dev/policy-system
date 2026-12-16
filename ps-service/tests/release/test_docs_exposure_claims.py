"""The documentation states how to limit access to the evaluator and what an upgrade removes.

Reads the real markdown files off disk; no fakes.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from ps_test_support.architecture_pages import system_path, system_paths

_REPO = Path(__file__).resolve().parents[3]
_SITE = _REPO / "docs" / "content"
_EVAL_OVERVIEW = _SITE / "get-started" / "evaluate" / "index.md"
_EVAL_SERVER = _SITE / "get-started" / "evaluate" / "server" / "index.mdx"
_EVAL_CLIENT = _SITE / "get-started" / "evaluate" / "client" / "index.mdx"
_EVAL_SECURITY = _SITE / "reference" / "evaluator-security" / "index.md"
_EVAL_SCRIPT = _SITE / "reference" / "evaluator-script" / "index.md"
_EVAL_PAGES = (_EVAL_OVERVIEW, _EVAL_SERVER, _EVAL_CLIENT, _EVAL_SECURITY, _EVAL_SCRIPT)
_INSTALL_PAGES = tuple(sorted((_SITE / "install").rglob("*.md*")))
_PRODUCTION_SECURITY = _SITE / "reference" / "production-security" / "index.md"
_EVALUATOR_OPERATIONS = _SITE / "operate" / "evaluator" / "index.md"
_OPERATE_PAGES = tuple(sorted((_SITE / "operate").rglob("*.md")))
_USE_PAGES = tuple(sorted((_SITE / "use").rglob("*.md")))
_PS_CLI_REFERENCE = _SITE / "reference" / "ps-cli" / "index.md"
_EXPOSED_HEADING = "## What is exposed"
_UPGRADE_HEADING = "## What an update changes on an older cluster"


def _section(heading: str, path: Path = _EVAL_SECURITY) -> str:
    text = re.sub(r"\s+", " ", path.read_text().split(heading, 1)[1])
    return re.split(r" #{2,4} ", text, maxsplit=1)[0]


def test_limit_access_method_names_port_30443_firewall() -> None:
    section = _section(_EXPOSED_HEADING)

    method = section.split("To limit access to your own machine", 1)[1].split(". ", 1)[0]
    assert "30443" in method
    assert "firewall" in method
    assert "LAN" in method


def test_production_page_lists_every_public_path_of_both_ingresses() -> None:
    page = _PRODUCTION_SECURITY.read_text()
    tables = {
        "ps-service-public-paths.txt": "### Public paths of PS Service",
        "authentik-public-paths.txt": "### Public paths of Authentik",
    }
    for name, heading in tables.items():
        allowlist = {
            line
            for line in (_CHART / "files" / name).read_text().splitlines()
            if line and not line.startswith("#")
        }
        section = re.split(r"^#{2,3} ", page.split(f"{heading}\n", 1)[1], flags=re.MULTILINE)[0]
        cells = " ".join(line.split("|")[1] for line in section.splitlines() if line[:1] == "|")

        assert set(re.findall(r"`(/[^`]+)`", cells)) == allowlist, name


def test_production_page_names_what_is_not_public() -> None:
    section = _section(_EXPOSED_HEADING, _PRODUCTION_SECURITY)

    for surface in ("/livez", "/readyz", "/metrics", "/auth/if/admin/", "/auth/if/user/"):
        assert f"`{surface}`" in section, surface
    assert "port-forward" in section
    assert "not on AKS" in section


def test_upgrade_note_names_8000_removal_and_reenrolment() -> None:
    section = _section(_UPGRADE_HEADING, _EVALUATOR_OPERATIONS)

    assert "127.0.0.1:8000" in section
    assert re.search(r"re-enrol|enrol .* again", section, re.IGNORECASE)
    assert "signing" in section.lower()


_DOC_FILES = (
    *_EVAL_PAGES,
    *_INSTALL_PAGES,
    _PRODUCTION_SECURITY,
    *_OPERATE_PAGES,
    _SITE / "reference" / "identity-provider" / "index.md",
    _REPO / "docs" / "content" / "reference" / "helm-values" / "index.md",
    *_USE_PAGES,
    _PS_CLI_REFERENCE,
    _SITE / "reference" / "roles" / "index.md",
    *system_paths(),
    system_path("azure-deployment"),
    system_path("azure-language-model"),
    _REPO / ".agents" / "skills" / "ps-pentest" / "threat-coverage-map.md",
)
_CLUSTER_YAML = _REPO / "deploy" / "kind" / "cluster.yaml"
_CHART = _REPO / "charts" / "policy-system"
_SCRIPTS = (
    _REPO / "scripts" / "deploy-ps-eval.sh",
    _REPO / "scripts" / "lib" / "local-tls.sh",
)
_AUTHENTIK_ENTRY_CLAIMS = (
    "only LAN" + "-reachable",
    "publishes Authentik on every",
    "Authentik (port 30443)",
    "Authentik's HTTPS " + "NodePort",
    "HTTPS " + "NodePort of the Authentik",
    "node" + "PortHttps",
)
_REMOVED_BLUEPRINT = "authentik-local-tls" + "-blueprint"


def _tracked_texts() -> dict[Path, str]:
    paths = [*_DOC_FILES, _CLUSTER_YAML, *_SCRIPTS, *sorted(_CHART.rglob("*"))]
    return {
        path: path.read_text()
        for path in paths
        if path.is_file()
        and path.suffix in {".md", ".mdx", ".yaml", ".sh", ".tpl", ".txt"}
        and (_CHART not in path.parents or "tests" not in path.relative_to(_CHART).parts)
    }


def test_no_doc_claims_authentik_is_the_only_lan_entry() -> None:
    offenders = [
        f"{path.relative_to(_REPO)}: {needle}"
        for path, text in _tracked_texts().items()
        for needle in _AUTHENTIK_ENTRY_CLAIMS
        if needle in text
    ]

    assert offenders == []


def test_no_doc_claims_ps_service_is_this_machine_only() -> None:
    offenders = [
        f"{path.relative_to(_REPO)}: {line.strip()[:80]}"
        for path in _DOC_FILES
        for line in path.read_text().splitlines()
        if line.startswith("|")
        and "PS Service" in line.split("|")[1]
        and re.search(r"this machine only|not reachable from the lan", line, re.IGNORECASE)
    ]

    assert offenders == []


def test_cluster_yaml_comments_name_the_ingress_controller() -> None:
    comments = " ".join(
        line.lstrip("# ").strip()
        for line in _CLUSTER_YAML.read_text().splitlines()
        if line.lstrip().startswith("#")
    )

    assert "the ingress controller Service https NodePort" in comments
    assert "the ingress controller is the only off-loopback listener" in comments


def test_no_direct_authentik_or_ps_service_host_mapping_anywhere() -> None:
    mappings = yaml.safe_load(_CLUSTER_YAML.read_text())["nodes"][0]["extraPortMappings"]

    assert {mapping["hostPort"] for mapping in mappings} == {3001, 30443}
    for path, text in _tracked_texts().items():
        assert "30" + "800" not in text, path
        assert _REMOVED_BLUEPRINT not in text, path
    assert not (_CHART / "files" / f"{_REMOVED_BLUEPRINT}.yaml").exists()


def test_evaluator_docs_name_no_listener_on_8000() -> None:
    for path in _DOC_FILES:
        if path in {_EVALUATOR_OPERATIONS, _PS_CLI_REFERENCE}:
            continue
        assert "127.0.0.1:8000" not in path.read_text(), path
    for line in _EVALUATOR_OPERATIONS.read_text().splitlines():
        if "127.0.0.1:8000" in line:
            assert "mapping" in line or "on `http" in line or "the former" in line, line
    assert "http://127.0.0.1:8000/mcp/" not in _EVALUATOR_OPERATIONS.read_text()


def test_upgrade_note_appears_exactly_once() -> None:
    text = re.sub(r"\s+", " ", _EVALUATOR_OPERATIONS.read_text())

    assert text.count("Signing credentials that were enrolled") == 1
    assert text.count("is no longer reached on `http://127.0.0.1:8000`") == 1
