"""Request throttling through a real `create_app`: REST, `/mcp`, proxy headers, logs and metrics."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from fastapi.testclient import TestClient
from metrics._app import auth_enabled_config
from metrics._scrape import samples

from ps_service import main as main_module
from ps_service.config import RateLimitSettings
from ps_service.logging import facade
from ps_service.main import create_app

if TYPE_CHECKING:
    from pathlib import Path

    from httpx2 import Response

_ALICE = {"Authorization": "Bearer token-alice"}
_BOB = {"Authorization": "Bearer token-bob"}
_READ_ROUTE = "/catalog"
_COSTLY_ROUTE = "/exports"
_MCP_ROUTE = "/mcp/"
_MCP_HEADERS = {"Accept": "application/json, text/event-stream"}
_UNLIMITED = 1_000_000


def _limits(
    *, address: int = _UNLIMITED, principal: int = _UNLIMITED, costly: int = _UNLIMITED
) -> RateLimitSettings:
    return RateLimitSettings(
        window_seconds=60,
        address_requests=address,
        principal_requests=principal,
        principal_costly_requests=costly,
    )


def _client(limits: RateLimitSettings, **overrides: object) -> TestClient:
    config = auth_enabled_config(rate_limits=limits, **overrides)
    return TestClient(create_app(config), raise_server_exceptions=False)


def _mcp_call(client: TestClient, headers: dict[str, str]) -> Response:
    return client.post(
        _MCP_ROUTE,
        headers={**headers, **_MCP_HEADERS},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )


def _throttle_entries(log_path: Path) -> list[dict[str, Any]]:
    """Drain the default emitter, then return its `throttling` entries; call once, at the end."""
    saved = facade._atexit_registered  # pyright: ignore[reportPrivateUsage]
    facade.reset_for_tests()
    facade._atexit_registered = saved  # pyright: ignore[reportPrivateUsage]
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    return [entry for entry in lines if entry.get("component") == "throttling"]


# --- Group 1: identity of the caller -----------------------------------------------------------


def test_an_address_over_its_limit_gets_429_before_any_token_check(
    verified_tokens: list[str],
) -> None:
    client = _client(_limits(address=2))
    for _ in range(2):
        client.get(_READ_ROUTE, headers={"Authorization": "Bearer not-a-valid-token"})
    checks_before = len(verified_tokens)

    response = client.get(_READ_ROUTE, headers={"Authorization": "Bearer not-a-valid-token"})

    assert response.status_code == 429
    assert len(verified_tokens) == checks_before


def test_an_address_over_its_limit_gets_429_on_an_anonymous_route() -> None:
    client = _client(_limits(address=1))
    client.get("/status")

    assert client.get("/status").status_code == 429


def test_a_principal_over_its_read_limit_gets_429() -> None:
    client = _client(_limits(principal=2))
    first = [client.get(_READ_ROUTE, headers=_ALICE).status_code for _ in range(2)]

    response = client.get(_READ_ROUTE, headers=_ALICE)

    assert 429 not in first
    assert response.status_code == 429


def test_a_principal_over_its_costly_limit_gets_429_on_mcp() -> None:
    client = _client(_limits(costly=1))
    first = _mcp_call(client, _ALICE)

    response = _mcp_call(client, _ALICE)

    assert first.status_code != 429
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "rate_limited"


def test_a_principal_has_one_costly_budget_across_rest_and_mcp() -> None:
    client = _client(_limits(costly=1))
    client.post(_COSTLY_ROUTE, headers=_ALICE, json={})

    assert _mcp_call(client, _ALICE).status_code == 429


def test_forwarded_for_from_an_untrusted_peer_is_ignored() -> None:
    # The test client's peer is the literal host "testclient", which is not in the trusted list.
    client = _client(_limits(address=2), forwarded_allow_ips=("10.0.0.0/8",))
    for index in range(2):
        client.get("/status", headers={"X-Forwarded-For": f"203.0.113.{index}"})

    response = client.get("/status", headers={"X-Forwarded-For": "203.0.113.99"})

    assert response.status_code == 429


def test_forwarded_for_from_a_trusted_peer_names_the_client_address() -> None:
    client = _client(_limits(address=1), forwarded_allow_ips=("testclient",))

    statuses = [
        client.get("/status", headers={"X-Forwarded-For": f"203.0.113.{index}"}).status_code
        for index in range(3)
    ]

    assert 429 not in statuses


# --- Group 2: core behaviour ---------------------------------------------------------------------


def test_another_principal_is_not_affected_by_a_throttled_one() -> None:
    client = _client(_limits(principal=1))
    client.get(_READ_ROUTE, headers=_ALICE)
    assert client.get(_READ_ROUTE, headers=_ALICE).status_code == 429

    assert client.get(_READ_ROUTE, headers=_BOB).status_code != 429


def test_a_used_up_costly_budget_leaves_the_read_budget_intact() -> None:
    client = _client(_limits(costly=1))
    client.post(_COSTLY_ROUTE, headers=_ALICE, json={})
    assert client.post(_COSTLY_ROUTE, headers=_ALICE, json={}).status_code == 429

    assert client.get(_READ_ROUTE, headers=_ALICE).status_code != 429


@pytest.mark.parametrize("path", ["/livez", "/readyz", "/metrics"])
def test_probes_and_the_scrape_route_are_never_throttled(path: str) -> None:
    client = _client(_limits(address=1, principal=1, costly=1))

    statuses = [client.get(path).status_code for _ in range(5)]

    assert 429 not in statuses


# --- Group 3: configuration ----------------------------------------------------------------------


def test_a_zero_limit_turns_that_limit_off() -> None:
    client = _client(_limits(address=0, principal=0))

    statuses = [client.get(_READ_ROUTE, headers=_ALICE).status_code for _ in range(5)]

    assert 429 not in statuses


def test_a_zero_limit_logs_one_startup_warning_naming_it(configured_logging: Path) -> None:
    config = auth_enabled_config(rate_limits=_limits(costly=0))

    main_module._emit_startup_warnings(config)  # pyright: ignore[reportPrivateUsage]  # the warnings are written by lifespan, which would also probe every dependency

    saved = facade._atexit_registered  # pyright: ignore[reportPrivateUsage]
    facade.reset_for_tests()
    facade._atexit_registered = saved  # pyright: ignore[reportPrivateUsage]
    lines = [
        json.loads(line) for line in configured_logging.read_text(encoding="utf-8").splitlines()
    ]
    disabled = [line["rate_limit_disabled"] for line in lines if "rate_limit_disabled" in line]
    assert disabled == ["PS_SERVICE_RATE_LIMIT_PRINCIPAL_COSTLY_REQUESTS"]


# --- Group 4: error handling ---------------------------------------------------------------------


def test_the_429_carries_the_error_body_and_retry_after_and_nothing_about_the_caller() -> None:
    client = _client(_limits(principal=1))
    client.get(_READ_ROUTE, headers=_ALICE)

    response = client.get(_READ_ROUTE, headers=_ALICE)

    assert response.status_code == 429
    assert response.headers["Retry-After"] == "60"
    assert response.json() == {
        "error": {
            "code": "rate_limited",
            "message": "Too many requests; retry after 60 seconds.",
            "failing_stage": None,
        },
        "run_id": None,
    }
    for secret in ("token-alice", "alice", "testclient"):
        assert secret not in response.text


# --- Group 5: audit and observability ------------------------------------------------------------


def test_a_throttled_request_writes_one_log_entry_without_the_token(
    configured_logging: Path,
) -> None:
    client = _client(_limits(principal=1))
    client.get(_READ_ROUTE, headers=_ALICE)
    client.get(_READ_ROUTE, headers=_ALICE)

    entries = _throttle_entries(configured_logging)

    assert len(entries) == 1
    entry = entries[0]
    assert entry["outcome"] == "throttled"
    assert entry["limit"] == "principal"
    assert entry["route_group"] == "default"
    assert entry["principal_sub"] == "alice"
    assert "token-alice" not in json.dumps(entry)


def test_an_address_throttled_request_is_logged_as_anonymous(configured_logging: Path) -> None:
    client = _client(_limits(address=1))
    client.get("/status")
    client.get("/status")

    entries = _throttle_entries(configured_logging)

    assert [(entry["limit"], entry["principal_sub"]) for entry in entries] == [
        ("address", "anonymous")
    ]
    assert "testclient" not in json.dumps(entries)


def test_a_throttled_request_is_counted_under_its_route_template_with_status_429() -> None:
    client = _client(_limits(principal=1))
    client.get(_READ_ROUTE, headers=_ALICE)
    client.get(_READ_ROUTE, headers=_ALICE)

    series = {
        (sample.labels["http_route"], sample.labels["http_response_status_code"]): sample.value
        for sample in samples(
            client.get("/metrics").content, "http_server_request_duration_seconds_count"
        )
    }

    assert series[(_READ_ROUTE, "429")] == 1.0
