"""Tests for the `PS_SERVICE_RATE_LIMIT_*` and `PS_SERVICE_FORWARDED_ALLOW_IPS` settings."""

from __future__ import annotations

import pytest

from ps_service.config import RateLimitSettings, ServiceConfigurationError, load_config

_LIMIT_VARIABLES = (
    "PS_SERVICE_RATE_LIMIT_WINDOW_SECONDS",
    "PS_SERVICE_RATE_LIMIT_ADDRESS_REQUESTS",
    "PS_SERVICE_RATE_LIMIT_PRINCIPAL_REQUESTS",
    "PS_SERVICE_RATE_LIMIT_PRINCIPAL_COSTLY_REQUESTS",
    "PS_SERVICE_RATE_LIMIT_MAX_TRACKED_KEYS",
)


@pytest.fixture(autouse=True)
def _unset_throttling_variables(  # pyright: ignore[reportUnusedFunction]  # pytest autouse fixture — invoked by name-collection, never referenced in-module
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in (*_LIMIT_VARIABLES, "PS_SERVICE_FORWARDED_ALLOW_IPS"):
        monkeypatch.delenv(name, raising=False)


def test_unset_variables_resolve_to_the_defaults() -> None:
    config = load_config()

    assert config.rate_limits == RateLimitSettings(
        window_seconds=60,
        address_requests=1200,
        principal_requests=600,
        principal_costly_requests=120,
        max_tracked_keys=10_000,
    )
    assert config.forwarded_allow_ips == (
        "127.0.0.1",
        "::1",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "fc00::/7",
    )


def test_each_variable_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    for value, name in enumerate(_LIMIT_VARIABLES, start=1):
        monkeypatch.setenv(name, str(value))

    assert load_config().rate_limits == RateLimitSettings(
        window_seconds=1,
        address_requests=2,
        principal_requests=3,
        principal_costly_requests=4,
        max_tracked_keys=5,
    )


@pytest.mark.parametrize("name", _LIMIT_VARIABLES)
@pytest.mark.parametrize("value", ["abc", "1.5", "-1", ""])
def test_a_value_that_is_not_a_whole_number_or_is_negative_is_refused_naming_the_variable(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ServiceConfigurationError, match=name):
        load_config()


@pytest.mark.parametrize(
    "name", ["PS_SERVICE_RATE_LIMIT_WINDOW_SECONDS", "PS_SERVICE_RATE_LIMIT_MAX_TRACKED_KEYS"]
)
def test_a_zero_window_or_tracked_key_cap_is_refused(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.setenv(name, "0")

    with pytest.raises(ServiceConfigurationError, match=name):
        load_config()


@pytest.mark.parametrize(
    "name",
    [
        "PS_SERVICE_RATE_LIMIT_ADDRESS_REQUESTS",
        "PS_SERVICE_RATE_LIMIT_PRINCIPAL_REQUESTS",
        "PS_SERVICE_RATE_LIMIT_PRINCIPAL_COSTLY_REQUESTS",
    ],
)
def test_a_zero_limit_is_accepted(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.setenv(name, "0")

    load_config()


def test_forwarded_allow_ips_reads_addresses_and_networks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PS_SERVICE_FORWARDED_ALLOW_IPS", " 10.1.2.3 , 10.244.0.0/16,::1")

    assert load_config().forwarded_allow_ips == ("10.1.2.3", "10.244.0.0/16", "::1")


def test_forwarded_allow_ips_accepts_a_lone_star(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PS_SERVICE_FORWARDED_ALLOW_IPS", "*")

    assert load_config().forwarded_allow_ips == ("*",)


@pytest.mark.parametrize("value", ["", "proxy.example.com", "10.0.0.0/8,*", "10.0.0.300"])
def test_forwarded_allow_ips_refuses_an_entry_that_is_not_an_address(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("PS_SERVICE_FORWARDED_ALLOW_IPS", value)

    with pytest.raises(ServiceConfigurationError, match="PS_SERVICE_FORWARDED_ALLOW_IPS"):
        load_config()
