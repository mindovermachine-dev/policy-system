"""The chart's defaults agree with the service's own defaults and with the deploy script.

The chart renders every startup setting below into the PS Service environment, so a default that
drifted from the one PS Service uses when the variable is unset (the `ServiceConfig` default, or
what `load_config()` returns with no `PS_*` variable set) would silently change behaviour for
operators who leave the value alone. The startup probe window must also cover the discovery retry
budget and still fit inside the wait the deploy script gives `helm upgrade`. The pod's termination
grace period is derived from the graceful-shutdown window plus the service's default shutdown stop
budget, which the chart carries as a literal, so that literal must equal the service default.
"""

from __future__ import annotations

import math
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, TypeIs, cast

import yaml

from ps_service.config import ServiceConfig, load_config

if TYPE_CHECKING:
    import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
VALUES_FILE = REPO_ROOT / "charts" / "policy-system" / "values.yaml"
DEPLOY_SCRIPT = REPO_ROOT / "scripts" / "deploy-ps-prod.sh"
HELPERS_FILE = REPO_ROOT / "charts" / "policy-system" / "templates" / "_helpers.tpl"

# Process boot plus one discovery attempt that starts just before the budget ends (30 s timeout).
_STARTUP_MARGIN_SECONDS = 90


def _ps_service_values() -> dict[str, object]:
    values = cast("dict[str, object]", yaml.safe_load(VALUES_FILE.read_text(encoding="utf-8")))
    return cast("dict[str, object]", values["psService"])


def _is_mapping(value: object) -> TypeIs[dict[str, object]]:
    """Narrow a `values.yaml` node to a mapping (the chart's keys are always strings)."""
    return isinstance(value, dict)


def _ps_service_section(name: str) -> dict[str, object]:
    section = _ps_service_values()[name]
    assert _is_mapping(section), f"psService.{name} in values.yaml is not a mapping"
    return section


def _compiled_defaults() -> ServiceConfig:
    return ServiceConfig(
        host="127.0.0.1", port=8000, graceful_shutdown_seconds=10, logging_dir=None
    )


def _load_config_defaults(monkeypatch: pytest.MonkeyPatch) -> ServiceConfig:
    for name in [name for name in os.environ if name.startswith("PS_")]:
        monkeypatch.delenv(name)
    return load_config()


def _helm_wait_seconds() -> int:
    script = DEPLOY_SCRIPT.read_text(encoding="utf-8")
    match = re.search(r"helm upgrade --install.*?--timeout (\d+)m", script, re.DOTALL)
    assert match is not None, "the helm upgrade --install timeout is not found in the script"
    return int(match.group(1)) * 60


def _chart_budget() -> int:
    auth = cast("dict[str, object]", _ps_service_values()["auth"])
    return cast("int", auth["discoveryRetryBudgetSeconds"])


def test_chart_default_max_request_body_bytes_matches_compiled_default() -> None:
    assert (
        _ps_service_values()["maxRequestBodyBytes"] == _compiled_defaults().max_request_body_bytes
    )


def test_chart_default_max_upstream_response_bytes_matches_compiled_default() -> None:
    assert (
        _ps_service_values()["maxUpstreamResponseBytes"]
        == _compiled_defaults().max_upstream_response_bytes
    )


def test_chart_default_graceful_shutdown_seconds_matches_load_config_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert (
        _ps_service_values()["gracefulShutdownSeconds"]
        == _load_config_defaults(monkeypatch).graceful_shutdown_seconds
    )


def _chart_stop_budget_seconds() -> int:
    match = re.search(r"\$stopBudgetSeconds := (\d+)", HELPERS_FILE.read_text(encoding="utf-8"))
    assert match is not None, "the chart's stop-budget literal is not found in _helpers.tpl"
    return int(match.group(1))


def test_chart_stop_budget_literal_matches_load_config_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert (
        _chart_stop_budget_seconds()
        == _load_config_defaults(monkeypatch).shutdown_stop_budget_seconds
    )


def _query_values() -> dict[str, object]:
    return _ps_service_section("query")


def test_chart_default_query_timeout_ms_matches_load_config_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _query_values()["timeoutMs"] == _load_config_defaults(monkeypatch).query_timeout_ms


def test_chart_default_query_row_cap_matches_load_config_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _query_values()["rowCap"] == _load_config_defaults(monkeypatch).query_row_cap


def test_chart_default_ingestion_runs_max_in_flight_matches_load_config_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ingestion_runs = _ps_service_section("ingestionRuns")

    assert (
        ingestion_runs["maxInFlight"]
        == _load_config_defaults(monkeypatch).ingestion_runs_max_in_flight
    )


def test_chart_default_curated_source_allow_insecure_http_matches_load_config_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    curated_source = _ps_service_section("curatedSource")

    assert (
        curated_source["allowInsecureHttp"]
        == _load_config_defaults(monkeypatch).curated_source_allow_insecure_http
    )


def test_chart_default_discovery_budget_matches_compiled_default() -> None:
    assert _chart_budget() == _compiled_defaults().auth_discovery_retry_budget_seconds


def test_default_budget_is_shorter_than_the_helm_wait_timeout() -> None:
    assert _chart_budget() < _helm_wait_seconds()


def test_startup_window_covers_the_retry_budget_and_fits_the_helm_timeout() -> None:
    probes = cast("dict[str, dict[str, int]]", _ps_service_values()["probes"])
    period = probes["startup"]["periodSeconds"]
    budget = _chart_budget()

    threshold = math.ceil((budget + _STARTUP_MARGIN_SECONDS) / period)
    window = threshold * period

    assert window >= budget + _STARTUP_MARGIN_SECONDS
    assert window < _helm_wait_seconds()


def test_default_ready_reprobe_deadline_is_below_the_chart_readiness_timeout() -> None:
    probes = cast("dict[str, object]", _ps_service_values()["probes"])
    readiness = cast("dict[str, object]", probes["readiness"])
    timeout_seconds = cast("int", readiness["timeoutSeconds"])

    assert _compiled_defaults().ready_reprobe_deadline_seconds < timeout_seconds


def test_chart_default_rate_limits_match_load_config_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rate_limit = _ps_service_section("rateLimit")
    limits = _load_config_defaults(monkeypatch).rate_limits

    assert rate_limit == {
        "windowSeconds": limits.window_seconds,
        "addressRequests": limits.address_requests,
        "principalRequests": limits.principal_requests,
        "principalCostlyRequests": limits.principal_costly_requests,
        "maxTrackedKeys": limits.max_tracked_keys,
    }


def test_chart_default_forwarded_allow_ips_match_load_config_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert (
        tuple(cast("list[str]", _ps_service_values()["forwardedAllowIps"]))
        == _load_config_defaults(monkeypatch).forwarded_allow_ips
    )
