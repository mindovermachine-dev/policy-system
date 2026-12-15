"""Hold the example values file on the Helm install page to the chart it configures.

Operators copy the file from `docs/content/install/server/index.md`, so it must render with the
release name the page uses, and must not ask a non-Azure cluster for Azure disks.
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
EXAMPLE_HOST = "ps.example.com"
AZURE_PROVISIONER = "disk.csi.azure.com"


@pytest.fixture(scope="module")
def rendered(tmp_path_factory: pytest.TempPathFactory) -> str:
    """Return the chart rendered with the page's values file, as one YAML text."""
    page = INSTALL_PAGE.read_text("utf-8")
    blocks = re.findall(r"^```yaml\n(.*?)^```$", page, flags=re.MULTILINE | re.DOTALL)
    examples = [block for block in blocks if block.startswith("isProductionProfile:")]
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
