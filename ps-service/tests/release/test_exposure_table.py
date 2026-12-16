"""The security pages list exactly what the evaluator and the production chart expose.

Reads the real files off disk; no fakes. The table of the evaluator must agree with
`deploy/kind/cluster.yaml`, and the tables of production with the public paths of the chart. A row
counts as off-loopback when its address cell says `all interfaces` or `0.0.0.0`, and as loopback
when it names `127.0.0.1:<port>`.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[3]
_SECURITY = _REPO / "docs" / "content" / "reference" / "evaluator-security" / "index.md"
_PRODUCTION = _REPO / "docs" / "content" / "reference" / "production-security" / "index.md"
_CHART_FILES = _REPO / "charts" / "policy-system" / "files"
_CLUSTER = _REPO / "deploy" / "kind" / "cluster.yaml"
_HEADING = "## What is exposed"
_LOOPBACK_ADDRESS = re.compile(r"`127\.0\.0\.1:(\d+)`")
_HOST_PORT = re.compile(r"[Hh]ost port `(\d+)`")


def _table_rows() -> list[list[str]]:
    text = _SECURITY.read_text()
    section = text.split(_HEADING, 1)[1].split("\n## ", 1)[0]
    rows = [line for line in section.splitlines() if line.startswith("| ")]
    cells = [[c.strip() for c in row.strip().strip("|").split("|")] for row in rows]
    return [r for r in cells if r[0] != "Listener" and not set(r[0]) <= {"-", " "}]


def _table_non_loopback_ports() -> set[int]:
    ports: set[int] = set()
    for row in _table_rows():
        address = row[1]
        if "all interfaces" in address or "0.0.0.0" in address:
            ports.update(int(p) for p in _HOST_PORT.findall(address))
    return ports


def _table_loopback_ports() -> set[int]:
    return {int(p) for row in _table_rows() for p in _LOOPBACK_ADDRESS.findall(row[1])}


def _cluster_ports() -> tuple[set[int], set[int]]:
    config = yaml.safe_load(_CLUSTER.read_text())
    mappings = config["nodes"][0]["extraPortMappings"]
    loopback = {"127.0.0.1", "::1"}
    off = {m["hostPort"] for m in mappings if m.get("listenAddress", "0.0.0.0") not in loopback}
    on = {m["hostPort"] for m in mappings if m.get("listenAddress", "0.0.0.0") in loopback}
    return off, on


def test_exposure_table_non_loopback_set_equals_cluster_yaml() -> None:
    cluster_off, _ = _cluster_ports()

    assert _table_non_loopback_ports() == cluster_off
    assert cluster_off, "the cluster must expose the ingress controller port"


def test_exposure_table_rows_cover_every_cluster_mapping() -> None:
    _, cluster_loopback = _cluster_ports()

    assert _table_loopback_ports() == cluster_loopback


@pytest.mark.parametrize(
    ("allowlist", "heading"),
    [
        ("ps-service-public-paths.txt", "### Public paths of PS Service"),
        ("authentik-public-paths.txt", "### Public paths of Authentik"),
    ],
)
def test_production_page_lists_exactly_the_public_paths_of_the_chart(
    allowlist: str, heading: str
) -> None:
    public = {
        line
        for line in (_CHART_FILES / allowlist).read_text().splitlines()
        if line and not line.startswith("#")
    }
    after = _PRODUCTION.read_text().split(f"{heading}\n", 1)[1]
    section = re.split(r"^#{2,3} ", after, maxsplit=1, flags=re.MULTILINE)[0]
    cells = " ".join(line.split("|")[1] for line in section.splitlines() if line[:1] == "|")

    assert set(re.findall(r"`(/[^`]+)`", cells)) == public
