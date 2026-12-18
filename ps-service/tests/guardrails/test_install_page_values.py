"""Hold the example values file on the Helm install page to the chart it configures.

Operators copy the file from `docs/content/install/server/index.md`, so it must render with the
release name the page uses, and must not ask a non-Azure cluster for Azure disks. The Authentik
database settings come from the chart's settings ConfigMap, so no example on the install or Argo CD
page repeats them.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import pytest
import yaml

from guardrails.chart_render import CHART_DIR, render, require_helm, require_subchart_archives
from guardrails.migration_sources import REPO_ROOT

if TYPE_CHECKING:
    from pathlib import Path

INSTALL_PAGE = REPO_ROOT / "docs" / "content" / "install" / "server" / "index.md"
ARGOCD_PAGE = REPO_ROOT / "docs" / "content" / "install" / "argocd" / "index.md"
EXAMPLE_HOST = "ps.example.com"
AZURE_PROVISIONER = "disk.csi.azure.com"
AUTHENTIK_SETTINGS_CONFIGMAP = "policy-system-authentik-settings"
AUTHENTIK_DATABASE_SETTING = "AUTHENTIK_POSTGRESQL__"
KIND_TRUSTED_PROXIES = "AUTHENTIK_LISTEN__TRUSTED_PROXY_CIDRS"


@pytest.fixture(scope="module")
def rendered(tmp_path_factory: pytest.TempPathFactory) -> str:
    """Return the chart rendered with the page's values file, as one YAML text."""
    page = INSTALL_PAGE.read_text("utf-8")
    blocks = re.findall(r"^```yaml\n(.*?)^```$", page, flags=re.MULTILINE | re.DOTALL)
    examples = [block for block in blocks if block.startswith("psService:\n  publicUrl:")]
    assert len(examples) == 1, f"expected one full values file on {INSTALL_PAGE}"
    values: Path = tmp_path_factory.mktemp("install-page") / "values.yaml"
    values.write_text(examples[0], "utf-8")
    helm = require_helm()
    require_subchart_archives(CHART_DIR)
    documents = render(helm, CHART_DIR, (), values_files=(values,), release="policy-system")
    return yaml.safe_dump_all(documents)


def test_the_example_values_use_the_default_storage_class(rendered: str) -> None:
    claims = [d for d in yaml.safe_load_all(rendered) if d["kind"] == "PersistentVolumeClaim"]
    assert claims, "no PersistentVolumeClaim rendered, so the storage check proves nothing"
    assert [c["metadata"]["name"] for c in claims if "storageClassName" in c["spec"]] == []
    assert AZURE_PROVISIONER not in rendered


def test_the_example_values_publish_the_host_and_use_the_page_secrets(rendered: str) -> None:
    documents = list(yaml.safe_load_all(rendered))
    ingresses = [d for d in documents if d["kind"] == "Ingress"]
    assert {rule["host"] for d in ingresses for rule in d["spec"]["rules"]} == {EXAMPLE_HOST}
    page = INSTALL_PAGE.read_text("utf-8")
    for command, secret in (("tls", "policy-system-tls"), ("generic", "policy-system-llm")):
        assert f"kubectl create secret {command} {secret} " in page
        assert secret in rendered


@pytest.mark.parametrize("page", [INSTALL_PAGE, ARGOCD_PAGE], ids=["install", "argocd"])
def test_no_values_example_repeats_the_authentik_database_settings(page: Path) -> None:
    blocks = re.findall(
        r"^```yaml\n(.*?)^```$", page.read_text("utf-8"), flags=re.MULTILINE | re.DOTALL
    )
    assert blocks, f"no YAML example on {page}, so the check proves nothing"
    assert [b for b in blocks if AUTHENTIK_DATABASE_SETTING in b] == []


def test_the_example_values_give_authentik_the_chart_settings_and_no_kind_proxies(
    rendered: str,
) -> None:
    deployments = [
        d
        for d in yaml.safe_load_all(rendered)
        if d["kind"] == "Deployment"
        and d["metadata"]["labels"].get("app.kubernetes.io/name") == "authentik"
    ]
    assert {d["metadata"]["labels"]["app.kubernetes.io/component"] for d in deployments} == {
        "server",
        "worker",
    }
    for deployment in deployments:
        container = deployment["spec"]["template"]["spec"]["containers"][0]
        sources = [s.get("configMapRef", {}).get("name") for s in container.get("envFrom", [])]
        names = [e["name"] for e in container.get("env", [])]
        assert AUTHENTIK_SETTINGS_CONFIGMAP in sources
        assert "AUTHENTIK_WEB__PATH" in names
        assert KIND_TRUSTED_PROXIES not in names
        assert [n for n in names if n.startswith(AUTHENTIK_DATABASE_SETTING)] == []
