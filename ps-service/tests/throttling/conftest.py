"""Fixtures for `ps_service.throttling` tests: a real `create_app` with authentication on."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from api.conftest import (
    configured_logging,  # noqa: F401  # pyright: ignore[reportUnusedImport]  # pytest discovers the fixture by name
)
from mcp.server.auth.provider import AccessToken
from metrics._app import AUTH_ISSUER, fake_discovery_document

from ps_service.auth.verifier import PsTokenVerifier

if TYPE_CHECKING:
    from pathlib import Path

TOKENS = {"token-alice": "alice", "token-bob": "bob"}
"""The bearer tokens the stubbed verifier accepts, each with the `sub` it verifies to."""


@pytest.fixture(autouse=True)
def _stub_auth_discovery(  # pyright: ignore[reportUnusedFunction]  # pytest autouse fixture — invoked by name-collection, never referenced in-module
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fake only the OIDC discovery fetch, the one real network boundary under `create_app`."""
    monkeypatch.setattr("ps_service.auth.startup.fetch_discovery_document", fake_discovery_document)


@pytest.fixture(autouse=True)
def verified_tokens(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Make the verifier accept the `TOKENS` and reject any other; record every token it checks.

    There is no real signing key to mint a token with, so this stands in for a successful
    verification, carrying the `sub` and `iss` claims the principal is read from.
    """
    checked: list[str] = []

    async def verify_token(self: PsTokenVerifier, token: str) -> AccessToken | None:
        checked.append(token)
        sub = TOKENS.get(token)
        if sub is None:
            return None
        return AccessToken(
            token=token,
            client_id="api",
            scopes=[],
            subject=sub,
            claims={"sub": sub, "iss": AUTH_ISSUER},
        )

    # detroit-exception: the verifier's cryptographic path needs a real IdP signing key; the
    # throttle under test only depends on the principal a verified token yields
    monkeypatch.setattr(PsTokenVerifier, "verify_token", verify_token)
    return checked


@pytest.fixture(autouse=True)
def _use_configured_logging(  # pyright: ignore[reportUnusedFunction]  # pytest autouse fixture — invoked by name-collection, never referenced in-module
    configured_logging: Path,  # noqa: F811  # the imported fixture is requested by parameter name
) -> None:
    """Run every test with a real default emitter, as the service has after startup."""
