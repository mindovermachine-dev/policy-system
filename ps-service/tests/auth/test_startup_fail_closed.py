"""PS Service refuses to start on absent config or failed discovery.

The first tests cover the fail-closed *presence* check. The discovery tests
below cover the "both set" branch: OIDC discovery fetch + asymmetric-algorithm
allow-list math -- exercised via
`resolve_auth_context` directly with an injected fake `transport`, per
`ps_service.auth.discovery.DiscoveryTransport`'s DI seam. No real HTTP
server here (the mock-OIDC-provider tests cover that).
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Self

import pytest

from ps_service.auth.errors import AuthConfigurationError, AuthDiscoveryError
from ps_service.auth.models import AuthContext
from ps_service.auth.startup import resolve_auth_context
from ps_service.config import ServiceConfig
from ps_service.main import create_app


def _config(**overrides: object) -> ServiceConfig:
    defaults: dict[str, object] = {
        "host": "127.0.0.1",
        "port": 8000,
        "graceful_shutdown_seconds": 10,
        "logging_dir": None,
        "is_local_test_bypass_active": False,
        # Unconditional: `require_authentik_credential_configured`
        # carries no bypass exemption, so every test in this file needs both
        # set, including the ones below that raise before ever reaching it
        # (harmless to those) and the one bypass=True "does not raise" test.
        "authentik_api_token": "test-authentik-token",
        "authentik_base_url": "https://authentik.example.com",
    }
    defaults.update(overrides)
    return ServiceConfig(**defaults)  # pyright: ignore[reportArgumentType]  # dict-unpacked kwargs


def test_create_app_raises_naming_both_vars_when_issuer_and_audience_both_unset() -> None:
    with pytest.raises(AuthConfigurationError) as excinfo:
        create_app(_config())

    message = str(excinfo.value)
    assert "PS_AUTH_ISSUER and PS_AUTH_AUDIENCE are unset" in message
    assert "PS_SERVICE_LOCAL_TEST_BYPASS" in message


def test_create_app_raises_naming_only_audience_when_issuer_is_set() -> None:
    with pytest.raises(AuthConfigurationError) as excinfo:
        create_app(_config(auth_issuer="https://issuer.example.com"))

    message = str(excinfo.value)
    assert "PS_AUTH_AUDIENCE is unset" in message
    assert "PS_SERVICE_LOCAL_TEST_BYPASS" in message


def test_create_app_raises_naming_only_issuer_when_audience_is_set() -> None:
    with pytest.raises(AuthConfigurationError) as excinfo:
        create_app(_config(auth_audience="https://api.example.com"))

    message = str(excinfo.value)
    assert "PS_AUTH_ISSUER is unset" in message
    assert "PS_SERVICE_LOCAL_TEST_BYPASS" in message


def test_create_app_does_not_raise_when_bypass_active_even_with_both_unset() -> None:
    app = create_app(_config(is_local_test_bypass_active=True))

    assert app.state.auth_context is None


_ISSUER = "https://issuer.example.com"
_AUDIENCE = "https://api.example.com"


class _FakeDiscoveryResponse:
    """A minimal stand-in for what `urllib.request.urlopen` returns: a
    context manager whose `read()` yields the body bytes.
    """

    def __init__(self, body: bytes) -> None:
        self._body = body

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None

    def read(self, amount: int, /) -> bytes:
        chunk, self._body = self._body[:amount], self._body[amount:]
        return chunk


class _ScriptedDiscoveryTransport:
    """Returns a fixed discovery-document body, recording the request it received.

    Mocking at the transport boundary, per L2 Testing Patterns -- mirrors
    `tests/ingestion/adapters/cellar_eli/test_fetch.py`'s `_RecordingTransport`.
    """

    def __init__(self, document: dict[str, object]) -> None:
        self._body = json.dumps(document).encode("utf-8")
        self.requests: list[urllib.request.Request] = []

    def __call__(
        self, request: urllib.request.Request, /, *, timeout: float
    ) -> _FakeDiscoveryResponse:
        self.requests.append(request)
        return _FakeDiscoveryResponse(self._body)


class _FailingDiscoveryTransport:
    """Simulates a network-level discovery-fetch failure (e.g. connection refused)."""

    def __call__(
        self, request: urllib.request.Request, /, *, timeout: float
    ) -> _FakeDiscoveryResponse:
        raise urllib.error.URLError("connection refused")


def test_resolve_auth_context_builds_context_from_successful_discovery() -> None:
    transport = _ScriptedDiscoveryTransport(
        {
            "jwks_uri": f"{_ISSUER}/jwks.json",
            "id_token_signing_alg_values_supported": ["RS256"],
        }
    )

    context = resolve_auth_context(
        _config(auth_issuer=_ISSUER, auth_audience=_AUDIENCE),
        transport=transport,
    )

    assert context == AuthContext(
        issuer=_ISSUER,
        audience=_AUDIENCE,
        cli_client_id=None,
        scopes=(),
        jwks_uri=f"{_ISSUER}/jwks.json",
        allowed_algorithms=frozenset({"RS256"}),
    )
    assert len(transport.requests) == 1
    assert transport.requests[0].full_url == f"{_ISSUER}/.well-known/openid-configuration"


def test_resolve_auth_context_raises_naming_issuer_when_discovery_fetch_fails() -> None:
    with pytest.raises(AuthDiscoveryError) as excinfo:
        resolve_auth_context(
            _config(
                auth_issuer=_ISSUER, auth_audience=_AUDIENCE, auth_discovery_retry_budget_seconds=0
            ),
            transport=_FailingDiscoveryTransport(),
        )

    assert _ISSUER in str(excinfo.value)


def test_resolve_auth_context_raises_naming_issuer_when_jwks_uri_is_absent() -> None:
    transport = _ScriptedDiscoveryTransport({"id_token_signing_alg_values_supported": ["RS256"]})

    with pytest.raises(AuthDiscoveryError) as excinfo:
        resolve_auth_context(
            _config(auth_issuer=_ISSUER, auth_audience=_AUDIENCE),
            transport=transport,
        )

    assert _ISSUER in str(excinfo.value)


def test_resolve_auth_context_raises_naming_issuer_when_no_recognized_algorithm_advertised() -> (
    None
):
    transport = _ScriptedDiscoveryTransport(
        {
            "jwks_uri": f"{_ISSUER}/jwks.json",
            "id_token_signing_alg_values_supported": ["HS256"],
        }
    )

    with pytest.raises(AuthDiscoveryError) as excinfo:
        resolve_auth_context(
            _config(auth_issuer=_ISSUER, auth_audience=_AUDIENCE),
            transport=transport,
        )

    assert _ISSUER in str(excinfo.value)


class _AuthentikShapedFailingDiscoveryTransport:
    """Simulates a discovery-fetch failure whose underlying transport exception carries an
    internal-looking detail (a synthetic marker standing in for e.g. an internal hostname or
    error code) -- the "leaks no internal config" half of the requirement, exercised
    against an issuer URL shaped like a real bundled-Authentik issuer.
    """

    def __call__(
        self, request: urllib.request.Request, /, *, timeout: float
    ) -> _FakeDiscoveryResponse:
        raise urllib.error.URLError(
            "Failed to establish a new connection: [Errno 111] Connection refused to "
            "internal-authentik-postgres.svc.cluster.local:5432 (INTERNAL_ERROR_CODE_7734)"
        )


_SENSITIVE_MARKER = "INTERNAL_ERROR_CODE_7734"
_AUTHENTIK_SHAPED_ISSUER = "https://auth-a1b2c3d4.eastus.cloudapp.azure.com/application/o/ps-cli/"


def test_resolve_auth_context_discovery_failure_names_issuer_but_not_raw_exception_text() -> None:
    """An unreachable/misconfigured Authentik issuer's `AuthDiscoveryError` must
    name the issuer (actionable) and must NOT embed the underlying transport exception's own
    text (non-leaking). `from exc` is still preserved -- the full chain remains available via
    `__cause__`/a log-viewer's stderr traceback, a separate mechanism from this message's own
    `str()`, which is what this assertion actually governs.
    """
    with pytest.raises(AuthDiscoveryError) as excinfo:
        resolve_auth_context(
            _config(
                auth_issuer=_AUTHENTIK_SHAPED_ISSUER,
                auth_audience=_AUDIENCE,
                auth_discovery_retry_budget_seconds=0,
            ),
            transport=_AuthentikShapedFailingDiscoveryTransport(),
        )

    message = str(excinfo.value)
    assert _AUTHENTIK_SHAPED_ISSUER in message
    assert _SENSITIVE_MARKER not in message
    assert excinfo.value.__cause__ is not None


def test_resolve_auth_context_allow_list_excludes_symmetric_and_none_from_mixed_list() -> None:
    transport = _ScriptedDiscoveryTransport(
        {
            "jwks_uri": f"{_ISSUER}/jwks.json",
            "id_token_signing_alg_values_supported": [
                "RS256",
                "HS256",
                "ES384",
                "none",
                "PS512",
            ],
        }
    )

    context = resolve_auth_context(
        _config(auth_issuer=_ISSUER, auth_audience=_AUDIENCE),
        transport=transport,
    )

    assert context is not None
    assert context.allowed_algorithms == frozenset({"RS256", "ES384", "PS512"})
