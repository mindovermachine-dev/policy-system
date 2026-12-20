"""The signing-key set is read under the upstream response limit and never through a redirect."""

from __future__ import annotations

import asyncio
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING

import jwt
import pytest

from ps_service.auth.key_set_client import BoundedPyJWKClient
from ps_service.auth.models import AuthContext
from ps_service.auth.verifier import PsTokenVerifier
from ps_service.upstream_response import configure_max_response_bytes
from ps_test_support.mock_oidc_provider import (
    mock_oidc_provider_fixture,  # noqa: F401  # pyright: ignore[reportUnusedImport]
)

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from pathlib import Path

    from ps_service.logging.emitter import LogEmitter
    from ps_test_support.mock_oidc_provider import MockOidcProvider

    type MakeEmitter = Callable[..., tuple[LogEmitter, Path]]

_AUDIENCE = "ps-service"


def _verifier(provider: MockOidcProvider, *, emitter: LogEmitter) -> PsTokenVerifier:
    auth_context = AuthContext(
        issuer=provider.issuer,
        audience=_AUDIENCE,
        cli_client_id=None,
        scopes=(),
        jwks_uri=provider.jwks_uri,
        allowed_algorithms=frozenset({"RS256"}),
    )
    return PsTokenVerifier(auth_context, emitter=emitter)


@contextmanager
def _redirecting_server(location: str) -> Generator[str]:
    """Serve a 302 to `location` for every GET; yields the server's URL."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(302)
            self.send_header("Location", location)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            del format, args

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/jwks.json"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_key_set_within_the_limit_is_fetched_and_parsed(
    mock_oidc_provider: MockOidcProvider,
) -> None:
    client = BoundedPyJWKClient(mock_oidc_provider.jwks_uri)

    assert client.fetch_data() == mock_oidc_provider.jwks_document()


def test_key_set_over_the_limit_raises_a_connection_error_naming_the_url(
    mock_oidc_provider: MockOidcProvider,
) -> None:
    configure_max_response_bytes(10)
    client = BoundedPyJWKClient(mock_oidc_provider.jwks_uri)

    with pytest.raises(jwt.PyJWKClientConnectionError) as raised:
        client.fetch_data()

    assert mock_oidc_provider.jwks_uri in str(raised.value)
    assert "10-byte limit" in str(raised.value)


def test_key_set_over_the_limit_rejects_the_token_and_caches_nothing(
    mock_oidc_provider: MockOidcProvider, make_emitter: MakeEmitter
) -> None:
    emitter, _ = make_emitter()
    verifier = _verifier(mock_oidc_provider, emitter=emitter)
    token = mock_oidc_provider.mint_token(sub="alice", aud=_AUDIENCE)
    configure_max_response_bytes(10)

    assert asyncio.run(verifier.verify_token(token)) is None

    configure_max_response_bytes(1_000_000)
    requests_before = mock_oidc_provider.jwks_request_count
    assert asyncio.run(verifier.verify_token(token)) is not None
    # A fresh fetch, so the refused key set was not cached.
    assert mock_oidc_provider.jwks_request_count == requests_before + 1


def test_key_set_behind_a_redirect_is_refused(mock_oidc_provider: MockOidcProvider) -> None:
    with _redirecting_server(mock_oidc_provider.jwks_uri) as redirecting_url:
        client = BoundedPyJWKClient(redirecting_url)

        with pytest.raises(jwt.PyJWKClientConnectionError):
            client.fetch_data()
