"""Chart guard: a NetworkPolicy admits ingress to PS Service on TCP 8000 only.

The chart is rendered with the real `helm`. With `psService.networkPolicy.ingressFrom` empty the
policy admits every source on that port, because the chart cannot know where an ingress
controller, Gateway data plane or NodePort client sits; with peers set, it admits only them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from guardrails.chart_render import CHART_DIR, render, require_helm, require_subchart_archives

if TYPE_CHECKING:
    from collections.abc import Sequence

BASE_VALUES = ("llm.provider=ollama", "psService.localTestBypass.enabled=true")
POLICY_NAME = "ps-policy-system-ps-service"


def _policy(values: Sequence[str] = ()) -> dict[str, Any]:
    require_subchart_archives(CHART_DIR)
    documents = render(require_helm(), CHART_DIR, (*BASE_VALUES, *values))
    policies = [
        d
        for d in documents
        if d.get("kind") == "NetworkPolicy" and d["metadata"]["name"] == POLICY_NAME
    ]
    assert len(policies) == 1, f"expected one NetworkPolicy {POLICY_NAME}, found {len(policies)}"
    return policies[0]


def test_the_policy_selects_the_ps_service_pods() -> None:
    selector = _policy()["spec"]["podSelector"]["matchLabels"]

    assert selector["app.kubernetes.io/component"] == "ps-service"
    assert selector["app.kubernetes.io/instance"] == "ps"


def test_the_policy_admits_ingress_on_tcp_8000_only() -> None:
    spec = _policy()["spec"]

    assert spec["policyTypes"] == ["Ingress"]
    assert [rule["ports"] for rule in spec["ingress"]] == [[{"protocol": "TCP", "port": 8000}]]


def test_without_ingress_sources_every_source_is_admitted() -> None:
    (rule,) = _policy()["spec"]["ingress"]

    assert "from" not in rule


def test_ingress_sources_from_values_are_the_only_ones_admitted() -> None:
    peer = (
        "psService.networkPolicy.ingressFrom[0].namespaceSelector.matchLabels"
        ".kubernetes\\.io/metadata\\.name=ingress-nginx"
    )

    (rule,) = _policy((peer,))["spec"]["ingress"]

    assert rule["from"] == [
        {"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "ingress-nginx"}}}
    ]
    assert rule["ports"] == [{"protocol": "TCP", "port": 8000}]
