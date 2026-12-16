"""The evaluator verification page records the measured footprint of the ingress controller.

Reads the real markdown files off disk; no fakes. The record is a table with the controller image
tag, date, host size, and idle and load figures, next to the minimum host size. The steps to repeat
the measurement follow it. The server page of the evaluator states the minimum and links to it.
"""

from __future__ import annotations

import re
from pathlib import Path

_REPO = Path(__file__).resolve().parents[3]
_SERVER_PAGE = _REPO / "docs" / "content" / "get-started" / "evaluate" / "server" / "index.mdx"
_PAGE = _REPO / "docs" / "content" / "development" / "evaluator-verification" / "index.md"
_HEADING = "## Measure the ingress controller"
_PROCEDURE_START = "Do this on a running evaluator"
_RETIRED_FIGURES = ("13 MiB", "19 MiB", "417m", "nginx:1.31.7-alpine", "proxy.resources")
_FIGURE = re.compile(r"\d+(?:\.\d+)? ?(?:MiB|GiB)|\d+m CPU")


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def _section() -> str:
    text = _PAGE.read_text().split(f"{_HEADING}\n", 1)[1]
    return re.split(r"\n#{2,3} ", text, maxsplit=1)[0]


def _sizing_block() -> str:
    return _flat(_section().split(_PROCEDURE_START, 1)[0])


def _procedure() -> str:
    """The steps without the recorded measurement, so neither can stand in for the other."""
    return _section().split(_PROCEDURE_START, 1)[1]


def test_sizing_block_never_carries_the_retired_proxy_figures() -> None:
    block = _sizing_block()

    for retired in _RETIRED_FIGURES:
        assert retired not in block


def test_record_names_tag_date_host_and_figures() -> None:
    block = _sizing_block()

    assert re.search(r"ingress-nginx controller v\d+\.\d+\.\d+", block)
    assert re.search(r"\b20\d{2}-\d{2}-\d{2}\b", block)
    assert re.search(r"\d+ CPUs and \d+(?:\.\d+)? GiB", block)
    assert "Idle" in block
    assert re.search(r"While \d+ clients requested", block), "no figures under load"
    assert len(_FIGURE.findall(block)) >= 4
    assert "has therefore not been validated again" in block


def test_sizing_block_states_the_minimum_host_size() -> None:
    block = _sizing_block()

    assert "needs 4 CPUs and 8 GB" in block
    assert "tested minimum" in block


def test_server_page_states_the_minimum_and_links_to_the_sizing_block() -> None:
    page = _flat(_SERVER_PAGE.read_text())

    assert "4 CPUs and 8 GB is the [tested minimum]" in page
    assert "podman machine init --cpus 4 --memory 8192" in page
    assert "development/evaluator-verification/#measure-the-ingress-controller" in page
    assert "measure-proxy-footprint" not in _sizing_block()


def test_procedure_uses_only_commands_that_exist() -> None:
    procedure = _procedure()

    assert "kubectl" in procedure
    assert "top" in procedure
    assert "metrics-server" in procedure
    assert "cgroup" in procedure
    assert "measure-proxy-footprint" not in procedure
    assert "ingress-nginx" in procedure


def test_procedure_says_to_record_the_result() -> None:
    procedure = _flat(_procedure())

    assert "Record the figures here" in procedure
