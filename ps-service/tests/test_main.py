"""Unit tests for the `ps_service.main` process harness (FastAPI app, liveness, readiness).

Uses `TestClient` in two distinct modes:
- Bare `TestClient(app).get(...)`: never runs `lifespan` (no context manager
  entry), so it proves liveness/readiness behavior *before* startup completes.
- `with TestClient(app) as client:`: runs the full async `lifespan` startup
  (and shutdown, on exit) synchronously via Starlette's internal portal.
"""

from __future__ import annotations

import ast
import asyncio
import dataclasses
import inspect
import json
import threading
import time
import tomllib
import uuid
from contextlib import asynccontextmanager
from importlib.metadata import version as installed_version
from pathlib import Path
from typing import TYPE_CHECKING, Any, Self, cast
from unittest.mock import Mock

import psycopg
import pytest
import redis.exceptions
from fastapi import FastAPI
from fastapi.testclient import TestClient
from graph_gateway._fakes import GatewayRig
from graph_gateway.live_endpoints import FALKORDB_TEST_TIMEOUTS, falkordb_endpoint
from graph_gateway.live_postgres import committed_audit_event
from graph_gateway.silent_peer import silent_peer
from ingestion_runs._fakes import InMemoryIngestionRunStore
from mcp.server.auth.provider import AccessToken
from metrics._scrape import samples
from persistence.provisioned_postgres import Provisioned, provision_graph_log

import ps_service.main as main_module
from ps_service import dependency_health
from ps_service.api.error_handlers import error_body
from ps_service.auth.verifier import PsTokenVerifier
from ps_service.config import ServiceConfig, load_config
from ps_service.dependency_health import registry
from ps_service.graph_gateway.connection import connect as connect_falkordb
from ps_service.graph_gateway.connection import select_graph
from ps_service.graph_gateway.digest import canonical_digest
from ps_service.graph_gateway.errors import GraphReplayGatedError
from ps_service.graph_gateway.gateway import GatewaySettings, GraphWriteGateway
from ps_service.graph_gateway.models import (
    DigestCheckpoint,
    MutationGroup,
    StartupReplayReport,
    UpsertNode,
)
from ps_service.graph_gateway.replay_state import read_replay_state
from ps_service.graph_gateway.store import PsycopgGraphLogStore
from ps_service.ingestion import falkordb_client as ingestion_falkordb_client
from ps_service.ingestion.errors import IngestionConfigurationError
from ps_service.llm_interface import LlmProviderError
from ps_service.logging.errors import LoggingConfigurationError
from ps_service.logging.facade import (
    configure,
    emit_log_entry,
    reset_for_tests,
    resolve_default_log_path,
)
from ps_service.main import create_app
from ps_service.mcp_interface import cypher_tools
from ps_service.mcp_interface.http_transport import MCP_HTTP_MOUNT_PATH
from ps_service.passkey_signing.store import (
    connect_from_config as connect_passkey_signing_postgres_from_config,
)
from ps_service.persistence import PrivilegedMigrationMissingError
from ps_service.persistence import (
    check_connectivity_from_config as check_state_postgres_connectivity,
)
from ps_service.persistence import connect_from_config as connect_state_postgres_from_config
from ps_service.query_engine import falkordb_client
from ps_test_support.required_startup_env import REQUIRED_STARTUP_ENV

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable

    import httpx
    from fastapi.responses import JSONResponse
    from fastapi.routing import APIRoute
    from mcp.server import MCPServer
    from starlette.applications import Starlette

    from ps_service.auth.models import AuthContext
    from ps_service.graph_gateway.connection import GraphQueryResult
    from ps_service.graph_gateway.connection import WritableGraph as GraphHandle

    type ReadLines = Callable[[Path], list[dict[str, object]]]

_FORBIDDEN_IMPORT_PREFIXES = (
    "ps_service.domain_mapper",
    "ps_service.company_merge",
    "ps_service.query_engine",
    "ps_service.change_monitor",
)

_JSON_RPC_ACCEPT = "application/json, text/event-stream"

_LEAK_SHAPED_KEYS = frozenset({"path", "config", "env", "traceback"})


@pytest.fixture(autouse=True)
def _stub_dependency_checks_as_healthy(  # pyright: ignore[reportUnusedFunction]  # pytest autouse fixture — invoked by name-collection, never referenced in-module
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Default every dependency probe `_check_dependencies_at_startup` calls
    to succeed, so every pre-existing test below (written before real dependencies
    existed) keeps working without a real FalkorDB/LLM Provider/Cellar-ELI to talk to.

    Tests that specifically exercise the readiness-gating behavior override
    one of these via their own `monkeypatch` fixture argument — the same
    function-scoped `MonkeyPatch` instance as this fixture's, so a test's own
    `setattr` composes with (and can override) this default. A stub that
    succeeds never calls `mark_healthy`/`mark_unhealthy` itself, which is
    fine: `ps_service.dependency_health`'s registry already treats a
    never-recorded dependency as healthy by default, and `conftest.py`'s
    autouse fixture resets it before every test.

    `check_state_postgres_connectivity` is stubbed here too --
    unlike `check_passkey_signing_postgres_connectivity` (a genuine no-op
    when unconfigured, so it never needed a stub), PS state Postgres's own
    connectivity check deliberately raises even when unconfigured (a
    fail-closed divergence from Passkey Signing's own precedent), so
    without this stub every test in this file that runs `lifespan` startup
    would pick up a spurious `state_postgres` entry in `unhealthy_dependencies`
    and an extra startup warning log line, purely from `_complete_config()`
    leaving `state_postgres_host` at its `None` default -- unrelated to
    whatever readiness/logging behavior each test actually exercises.
    """

    def stub_check_falkordb_connectivity(config: ServiceConfig) -> None:
        """No-op FalkorDB connect-and-check: a healthy dependency by default."""

    def stub_check_llm_interface_connectivity(config: ServiceConfig) -> None:
        """No-op LLM Interface connectivity probe: a healthy dependency by default."""

    def stub_check_cellar_eli_connectivity() -> None:
        """No-op Cellar/ELI connectivity probe: a healthy dependency by default."""

    def stub_check_state_postgres_connectivity(config: ServiceConfig) -> None:
        """No-op PS state Postgres connectivity probe: a healthy dependency by default."""

    monkeypatch.setattr(
        main_module, "check_falkordb_connectivity", stub_check_falkordb_connectivity
    )
    monkeypatch.setattr(
        main_module, "check_llm_interface_connectivity", stub_check_llm_interface_connectivity
    )
    monkeypatch.setattr(
        main_module, "check_cellar_eli_connectivity", stub_check_cellar_eli_connectivity
    )
    monkeypatch.setattr(
        main_module, "check_state_postgres_connectivity", stub_check_state_postgres_connectivity
    )


_DETAIL_TOKEN = "readiness-detail-token"
_DETAIL_HEADERS = {"Authorization": f"Bearer {_DETAIL_TOKEN}"}


@pytest.fixture(autouse=True)
def _accept_the_detail_token(  # pyright: ignore[reportUnusedFunction]  # pytest autouse fixture — invoked by name-collection, never referenced in-module
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Make the verifier accept `_DETAIL_TOKEN` as a valid access token and reject any other.

    Every app in this file builds its verifier from a fake discovery document, so there is no
    real signing key to mint a token with; this stands in for a successful verification.
    """

    async def verify_token(self: PsTokenVerifier, token: str) -> AccessToken | None:
        if token != _DETAIL_TOKEN:
            return None
        return AccessToken(token=token, client_id="detail-reader", scopes=[])

    # detroit-exception: the verifier's cryptographic path needs a real IdP signing key; the
    # readiness detail gate under test only depends on its accept/reject answer
    monkeypatch.setattr(PsTokenVerifier, "verify_token", verify_token)


@dataclasses.dataclass(frozen=True)
class _ProbedDetail:
    """The readiness probe's answer and the verified `/status` detail for one recorded state.

    `status_code` is the probe's; `body` is the verified `/status` body without `version`.
    """

    status_code: int
    body: dict[str, Any]
    text: str

    def json(self) -> dict[str, Any]:
        """The verified status detail."""
        return self.body


def _readiness_detail(client: TestClient) -> _ProbedDetail:
    """Poll `/readyz` (re-probe and latch), then read the verified detail from `/status`.

    The probe's status and the detail's status must agree, since both read the same recorded
    readiness.
    """
    probe = client.get("/readyz")
    detail = client.get("/status", headers=_DETAIL_HEADERS)
    body = cast("dict[str, Any]", detail.json())
    assert body.pop("version") == installed_version("ps-service")
    assert body["status"] == probe.json()["status"]
    return _ProbedDetail(status_code=probe.status_code, body=body, text=detail.text)


def _fake_fetch_discovery_document(issuer: str, **_kwargs: object) -> dict[str, Any]:
    """A successful discovery document, exactly matching `_stub_resolve_auth_context`'s
    old hardcoded `AuthContext` fields (`jwks_uri`, `RS256`-only algorithm support), so every
    pre-existing assertion in this file keeps passing unchanged.

    Mirrors `tests/invitations/test_startup.py`'s/`tests/authz/
    test_bootstrap_owner_startup_fail_closed.py`'s own helper of the same shape.
    """
    return {
        "jwks_uri": f"{issuer}/jwks.json",
        "id_token_signing_alg_values_supported": ["RS256"],
    }


@pytest.fixture(autouse=True)
def _stub_auth_discovery(  # pyright: ignore[reportUnusedFunction]  # pytest autouse fixture — invoked by name-collection, never referenced in-module
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Autouse: exercise the real `resolve_auth_context`, faking only the one real network
    boundary beneath it (`fetch_discovery_document`, already an approved boundary target).

    This file exercises the process harness (logging, readiness, the
    local-test bypass, uvicorn wiring) -- none of its tests are about OIDC
    discovery itself, which is `tests/auth/test_startup_fail_closed.py`'s
    job. Without this stub, `_complete_config()`'s fake
    `https://issuer.example.com` pair (and `_delenv_all_ps_service_vars`'s
    equivalent env vars) would make `create_app` attempt a real,
    doomed-to-fail network fetch for nearly every test in this file. Unlike
    the previous `_stub_resolve_auth_context` (a hand-rolled reimplementation
    of `resolve_auth_context`'s own bypass/presence/discovery decision
    logic one layer above the true boundary), this fakes only
    `fetch_discovery_document` -- `resolve_auth_context` itself, including its
    bypass check, missing-config error, and discovery-document validation, now
    runs for real on every test in this file.
    """
    monkeypatch.setattr(
        "ps_service.auth.startup.fetch_discovery_document", _fake_fetch_discovery_document
    )


def _complete_config(**overrides: object) -> ServiceConfig:
    """A `ServiceConfig` with every `INGESTION_REQUIRED_CONFIG_FIELDS` value set.

    The baseline for `app` below and any other fixture that needs `/readyz`'s
    startup gate to be reachable — the readiness-gated-on-config-completeness
    tests further down build their own incomplete configs directly instead of
    using this helper. `auth_issuer`/`auth_audience` default to a fake
    placeholder pair: `create_app` fails closed
    (`AuthConfigurationError`) unless the local-test bypass is active or both
    are set, and this helper's own callers have nothing to do with auth or
    the bypass -- defaulting the auth pair here (rather than forcing the
    bypass on) deliberately leaves `is_local_test_bypass_active` at its own
    `False` default, so this file's many bypass-semantics tests (which build
    `ServiceConfig`/call `_complete_config` expecting bypass-inactive
    behavior) are undisturbed. A test exercising the new fail-closed
    behavior overrides the auth pair directly via
    `_complete_config(auth_issuer=None, auth_audience=None)`.

    Same rationale applies to `authz_bootstrap_owner_subject`/`_issuer`:
    `create_app` also fails closed
    (`AccessRoleBootstrapConfigurationError`) unless the local-test bypass is
    active or both are set, so a fake placeholder pair is defaulted here too.

    `authentik_api_token`/`authentik_base_url` are also
    defaulted here -- unlike the pairs above, `create_app`'s check for these
    (`require_authentik_credential_configured`) is unconditional, with no
    local-test-bypass exemption, so every test funnelling through this
    helper needs both set regardless of `is_local_test_bypass_active`.
    """
    defaults: dict[str, object] = {
        "host": "127.0.0.1",
        "port": 8000,
        "graceful_shutdown_seconds": 10,
        "logging_dir": None,
        "llm_interface_model": "azure/gpt-5.4-mini",
        "llm_interface_embed_model": "azure/text-embedding-3-small",
        "company_merge_capability_merge_threshold": 0.85,
        "company_merge_capability_review_threshold": 0.5,
        "company_merge_role_review_threshold": 0.8,
        "auth_issuer": "https://issuer.example.com",
        "auth_audience": "https://api.example.com",
        "authz_bootstrap_owner_subject": "first-owner-subject",
        "authz_bootstrap_owner_issuer": "https://issuer.example.com",
        "public_url": "https://ps.example.com",
        "authentik_api_token": "test-authentik-token",
        "authentik_base_url": "https://authentik.example.com",
    }
    defaults.update(overrides)
    return ServiceConfig(**defaults)  # pyright: ignore[reportArgumentType]  # dict-unpacked kwargs


@pytest.fixture
def app() -> FastAPI:
    """Build a fresh app instance via `create_app`.

    Uses the default host/port/timeout values; `logging_dir=None` preserves
    `conftest.py`'s existing `PS_LOGGING_DIR` isolation fixture behavior
    (falls back to `resolve_default_log_path()`, which reads the env var).
    Ingestion-required config fields are all set (see `_complete_config`) so
    tests that do not exercise config completeness keep passing.
    """
    return create_app(_complete_config())


def test_livez_returns_200_and_alive_before_lifespan_runs(app: FastAPI) -> None:
    """GET /livez via a bare (never-entered) TestClient returns 200 and 'alive' alone."""
    response = TestClient(app).get("/livez")

    assert response.status_code == 200
    assert response.json() == {"status": "alive"}


def test_livez_body_has_no_version_key(app: FastAPI) -> None:
    """The liveness probe carries no version; the client-facing version is served by `/status`."""
    with TestClient(app) as client:
        response = client.get("/livez")

    assert response.status_code == 200
    assert "version" not in response.json()


def test_ready_returns_503_and_not_ready_status_before_lifespan_runs(app: FastAPI) -> None:
    """GET /readyz via a bare (never-entered) TestClient returns 503 and 'not_ready'."""
    response = _readiness_detail(TestClient(app))

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "unhealthy_dependencies": [],
        "gated_graphs": [],
    }


def test_ready_returns_ready_once_lifespan_startup_completes(app: FastAPI) -> None:
    """Entering TestClient as a context manager runs `lifespan` startup, flipping
    /readyz to 'ready'.
    """
    with TestClient(app) as client:
        response = _readiness_detail(client)

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "unhealthy_dependencies": [], "gated_graphs": []}


def test_readyz_body_is_status_only_when_not_ready(app: FastAPI) -> None:
    """A not-ready probe answers 503 with the status and nothing about dependencies or graphs."""
    response = TestClient(app).get("/readyz")

    assert response.status_code == 503
    assert response.json() == {"status": "not_ready"}


def test_readyz_body_is_status_only_when_ready(app: FastAPI) -> None:
    """A ready service answers the probe with 200 and the status alone."""
    with TestClient(app) as client:
        response = client.get("/readyz")

    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_readyz_never_names_an_unhealthy_dependency_that_status_names_to_a_verified_caller(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI
) -> None:
    """A failing gating dependency flips the probe to 503; only `/status` names it."""

    def failing_probe(config: ServiceConfig) -> None:
        error = IngestionConfigurationError("FalkorDB connection failed")
        dependency_health.mark_unhealthy(dependency_health.FALKORDB, error=error)
        raise error

    monkeypatch.setattr(main_module, "check_falkordb_connectivity", failing_probe)

    with TestClient(app) as client:
        probe = client.get("/readyz", headers=_DETAIL_HEADERS)
        detail = _status_detail(client)

    assert probe.status_code == 503
    assert probe.json() == {"status": "not_ready"}
    assert detail.json()["unhealthy_dependencies"] == ["falkordb"]


@pytest.mark.parametrize("path", ["/livez", "/readyz"])
@pytest.mark.parametrize(
    "header",
    [f"Bearer {_DETAIL_TOKEN}", "Bearer not-the-token", "Basic abc", None],
    ids=["valid-token", "rejected-token", "basic", "none"],
)
def test_probe_body_ignores_the_authorization_header(
    path: str, header: str | None, monkeypatch: pytest.MonkeyPatch, app: FastAPI
) -> None:
    """The probes never read `Authorization`: the body is the anonymous one, no token is checked."""
    calls: list[str] = []

    async def counting_verify_token(self: PsTokenVerifier, token: str) -> AccessToken | None:
        calls.append(token)
        return AccessToken(token=token, client_id="detail-reader", scopes=[])

    # detroit-exception: the verifier's cryptographic path needs a real IdP signing key; the
    # behaviour under test is that the probes never reach the verifier at all
    monkeypatch.setattr(PsTokenVerifier, "verify_token", counting_verify_token)
    headers = {} if header is None else {"Authorization": header}

    with TestClient(app) as client:
        anonymous = client.get(path)
        response = client.get(path, headers=headers)

    assert response.status_code == anonymous.status_code
    assert response.json() == anonymous.json()
    assert calls == []


def test_readyz_under_the_bypass_is_status_only() -> None:
    """With the local-test bypass there is no verifier, and the probe body is the status alone."""
    config = _complete_config(
        is_local_test_bypass_active=True, auth_issuer=None, auth_audience=None
    )
    app = create_app(config)

    with TestClient(app) as client:
        plain = client.get("/readyz")
        with_bearer = client.get("/readyz", headers=_DETAIL_HEADERS)

    assert plain.json() == {"status": "ready"}
    assert with_bearer.json() == {"status": "ready"}


_RETIRED_PROBE_PATHS = tuple(f"/{name}" for name in ("health", "ready"))


@pytest.mark.parametrize("caller", ["anonymous", "verified-token", "replay-running"])
@pytest.mark.parametrize("retired", _RETIRED_PROBE_PATHS)
def test_retired_probe_paths_answer_like_a_path_that_never_existed(
    caller: str, retired: str
) -> None:
    """A retired probe path gets exactly the answer of a path the app never had."""
    app = create_app(_complete_config())
    if caller == "replay-running":
        _hold_replay()
    headers = _DETAIL_HEADERS if caller == "verified-token" else {}

    with TestClient(app) as client:
        old = client.get(retired, headers=headers)
        unknown = client.get("/no-such-path", headers=headers)

    assert old.status_code == unknown.status_code
    assert old.content == unknown.content
    assert old.headers.get("content-type") == unknown.headers.get("content-type")


def test_retired_probe_paths_are_on_no_exempt_list() -> None:
    from ps_service.auth import middleware

    for retired in _RETIRED_PROBE_PATHS:
        assert retired not in middleware._EXEMPT_PATHS  # pyright: ignore[reportPrivateUsage]  # the exempt list itself is under test
        assert retired not in main_module._REPLAY_GATE_EXEMPT_PATHS  # pyright: ignore[reportPrivateUsage]  # the exempt list itself is under test


def test_lifespan_calls_configure_before_emit_log_entry(tmp_path: Path, app: FastAPI) -> None:
    """`configure()` runs before any `emit_log_entry()` call during lifespan startup.

    Exercises the real Logging facade (no monkeypatching): `emit_log_entry`'s own real
    contract raises `LoggingLifecycleError` if no default emitter has been installed yet, so
    `lifespan` completing without that error, *and* leaving behind a real written log entry,
    is itself proof `configure()` already ran before `emit_log_entry` was first called --
    state/output, not a call-order interaction list.
    """
    with TestClient(app):
        pass

    reset_for_tests()  # drain the emitter's queue and join its writer thread before reading

    log_path = tmp_path / "ps-service.jsonl"
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line]

    assert len(lines) >= 1


def test_lifespan_emits_exactly_one_startup_success_log_entry(tmp_path: Path, app: FastAPI) -> None:
    """Exactly one structured log entry with
    action="startup"/outcome="success" is written.

    Uses the real Logging facade (no monkeypatching), writing to the
    `PS_LOGGING_DIR`-isolated `tmp_path` set up by the autouse conftest
    fixture. Critically, calls `reset_for_tests()` explicitly right after the
    `with` block exits and *before* reading the log file: `LogEmitter.emit()`
    only enqueues an entry, a background writer thread performs the actual
    file write, so reading the file without first draining and joining that
    thread would race and could observe an empty or partial file.
    """
    with TestClient(app):
        pass

    reset_for_tests()  # drain the emitter's queue and join its writer thread before reading

    log_path = tmp_path / "ps-service.jsonl"
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line]
    startup_success_entries = [
        line
        for line in lines
        if line.get("action") == "startup" and line.get("outcome") == "success"
    ]

    assert len(startup_success_entries) == 1


@pytest.mark.parametrize("path", ["/livez", "/readyz", "/status"])
@pytest.mark.parametrize("method", ["post", "put", "delete"])
def test_non_get_request_to_a_probe_or_status_returns_405(
    path: str, method: str, app: FastAPI
) -> None:
    """POST/PUT/DELETE to `/livez`, `/readyz` or `/status` are rejected with 405.

    Likely passes with zero extra code (FastAPI/Starlette auto-405s a path
    registered only for GET) — written anyway as a locked-in regression guard.
    """
    response = getattr(TestClient(app), method)(path)

    assert response.status_code == 405


@pytest.mark.parametrize("path", ["/livez", "/readyz", "/status"])
@pytest.mark.parametrize("method", ["post", "put", "delete"])
def test_405_response_body_does_not_leak_path_config_env_or_traceback(
    path: str, method: str, app: FastAPI
) -> None:
    """The 405 body's key set must not contain any leak-shaped key.

    It need not equal `{"status"}` — the API's 405 error body is fine — it just must not
    leak anything unexpected.
    """
    response = getattr(TestClient(app), method)(path)

    assert response.json().keys().isdisjoint(_LEAK_SHAPED_KEYS)


def _get_bare_livez(app: FastAPI) -> httpx.Response:
    """Helper: bare (never-entered) `TestClient` GET /livez — lifespan never runs."""
    return TestClient(app).get("/livez")  # pyright: ignore[reportReturnType]  # httpx double-build in dep tree: httpx2._models.Response vs httpx._models.Response


def _get_bare_readyz(app: FastAPI) -> httpx.Response:
    """Helper: bare (never-entered) `TestClient` GET /readyz — lifespan never runs."""
    return TestClient(app).get("/readyz")  # pyright: ignore[reportReturnType]  # httpx double-build in dep tree: httpx2._models.Response vs httpx._models.Response


def _get_readyz_after_lifespan_startup(app: FastAPI) -> httpx.Response:
    """Helper: GET /readyz with `lifespan` startup run to completion."""
    with TestClient(app) as client:
        return client.get("/readyz")  # pyright: ignore[reportReturnType]  # httpx double-build in dep tree: httpx2._models.Response vs httpx._models.Response


@pytest.mark.parametrize(
    ("make_response", "expected_status", "expected_keys"),
    [
        (_get_bare_livez, 200, {"status"}),
        (_get_bare_readyz, 503, {"status"}),
        (
            _get_readyz_after_lifespan_startup,
            200,
            {"status"},
        ),
    ],
)
def test_response_body_contains_only_a_status_key(
    make_response: Callable[[FastAPI], httpx.Response],
    expected_status: int,
    expected_keys: set[str],
    app: FastAPI,
) -> None:
    """Every response body's key set is exactly the documented shape.

    Covers every state the probe tests reach: bare `/livez`
    (200, `{"status"}`), bare `/readyz` before `lifespan` runs (503, not
    ready), and `/readyz` after `lifespan` startup completes (200, ready) —
    both `/readyz` states carry `{"status"}` alone — no undocumented key
    ever leaks into any of these responses.
    """
    response = make_response(app)

    assert response.status_code == expected_status
    assert response.json().keys() == expected_keys


@pytest.mark.parametrize("path", ["/livez", "/readyz", "/status"])
def test_unauthenticated_get_never_returns_401_or_403(path: str, app: FastAPI) -> None:
    """Unauthenticated GET to /livez, /readyz or /status
    never returns 401/403.

    Explicit, dedicated test that
    exercises both TestClient states (bare, and after lifespan startup
    completes) even though other `==200` assertions already
    cover this incidentally.
    """
    bare_response = TestClient(app).get(path)
    assert bare_response.status_code not in (401, 403)

    with TestClient(app) as client:
        started_response = client.get(path)
    assert started_response.status_code not in (401, 403)


def test_main_module_does_not_statically_import_any_pipeline_or_query_surface_component() -> None:
    """`main.py` never imports a
    pipeline/query-surface component it doesn't need for its own contract.

    `ps_service.ingestion`/`ps_service.llm_interface` were dropped from
    `_FORBIDDEN_IMPORT_PREFIXES`: `main.py` imports each
    component's `check_connectivity` (`ingestion.falkordb_client.
    check_connectivity_from_config` for FalkorDB) as `/readyz`'s startup
    dependency probes — a
    deliberate, narrow exception to the original decoupling, not a
    reopening of it. `ps_service.api` is dropped for the same reason:
    `create_app` mounts the `ps_service.api` REST router (a single
    top-level `from ps_service.api.routes import build_api_router`), exactly
    as `ingestion`/`llm_interface` were admitted. `ps_service.mcp_interface` is dropped
    for the same reason: `create_app` mounts the
    MCP Interface's Streamable HTTP transport
    (`http_transport.build_streamable_http_app`), exactly as `ps_service.api` was admitted.
    Domain Mapper, Company Merge, Query Engine, and Regulatory Change Monitor
    stay forbidden — the AST scan is non-transitive
    (it parses `main.py`'s source only), and the pipeline stage entry points
    those routes eventually drive are imported lazily, function-local, never
    at `main.py` module load.

    Statically parses `main.py`'s source via `ast` and walks `Import`/
    `ImportFrom` nodes, rather than checking `sys.modules`, so it can't be
    fooled by conditional/lazy imports being missed by an import-based check
    (and also can't be fooled by something else having already imported one
    of these modules elsewhere, polluting `sys.modules`).
    """
    source = inspect.getsource(main_module)
    tree = ast.parse(source)

    imported_names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported_names.append(node.module)
            imported_names.extend(f"{node.module}.{alias.name}" for alias in node.names)

    for name in imported_names:
        assert not name.startswith(_FORBIDDEN_IMPORT_PREFIXES), f"forbidden import found: {name}"


def test_lifespan_startup_failure_propagates_out_of_testclient_enter(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, app: FastAPI
) -> None:
    """Unit half: a `configure()` failure is not swallowed by `lifespan`.

    Forces the real `configure()` to fail for real, no monkeypatching of `configure` itself:
    redirects `PS_LOGGING_DIR` to a path that already exists as a regular file, so
    `resolve_default_log_path()`'s own `log_dir.mkdir(...)` call raises a real `OSError`,
    which `configure()` re-raises as `LoggingConfigurationError` -- then asserts that real
    exception propagates out of `with TestClient(app): pass` rather than being caught
    anywhere along the way, proving startup failures fail fast (L1) instead of being
    silently absorbed.
    """
    blocked_path = tmp_path / "not-a-directory"
    blocked_path.write_text("occupies the path configure() will try to mkdir", encoding="utf-8")
    monkeypatch.setenv("PS_LOGGING_DIR", str(blocked_path))

    with pytest.raises(LoggingConfigurationError), TestClient(app):
        pass


def _delenv_all_ps_service_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear every `PS_SERVICE_*` env var, giving `load_config()` a clean-env precondition.

    Also sets a fake `PS_AUTH_ISSUER`/`PS_AUTH_AUDIENCE` pair, a
    fake `PS_AUTHZ_BOOTSTRAP_OWNER_SUBJECT`/`PS_AUTHZ_BOOTSTRAP_OWNER_ISSUER`
    pair, a fake `PS_PUBLIC_URL`, and `REQUIRED_STARTUP_ENV` (currently
    `PS_AUTHENTIK_API_TOKEN`/`PS_AUTHENTIK_BASE_URL`): these tests call `main()`
    end to end (real `load_config()`, not `_complete_config()`), have nothing to do with auth,
    RBAC bootstrap, or Authentik, and don't set the local-test bypass --
    without fake values, `create_app` would now fail closed
    (`AuthConfigurationError`, then `AccessRoleBootstrapConfigurationError`,
    then `AuthentikCredentialConfigurationError` -- unconditionally, bypass or not -- then
    `AuthConfigurationError` again for the public URL). Kept deliberately independent of the
    bypass (never set here) so a host override to a non-loopback address
    (see the parametrized test below) never collides with
    `_refuse_non_loopback_bypass_bind`'s bypass-active-only guard.
    """
    for name in ("PS_SERVICE_HOST", "PS_SERVICE_PORT", "PS_SERVICE_GRACEFUL_SHUTDOWN_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PS_AUTH_ISSUER", "https://issuer.example.com")
    monkeypatch.setenv("PS_AUTH_AUDIENCE", "https://api.example.com")
    monkeypatch.setenv("PS_AUTHZ_BOOTSTRAP_OWNER_SUBJECT", "first-owner-subject")
    monkeypatch.setenv("PS_AUTHZ_BOOTSTRAP_OWNER_ISSUER", "https://issuer.example.com")
    monkeypatch.setenv("PS_PUBLIC_URL", "https://ps.example.com")
    for key, value in REQUIRED_STARTUP_ENV.items():
        monkeypatch.setenv(key, value)


def test_main_calls_uvicorn_run_with_app_host_and_graceful_shutdown_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With no env overrides, `main()` wires
    `uvicorn.run` with the default config.

    Monkeypatches `uvicorn.run` (as imported into `ps_service.main`) with a
    `Mock` so no real bind happens, then asserts `main()` invokes it with a
    `FastAPI` app instance (identity equality against a fixture app is not
    possible by design — `main()` builds its own app
    internally via `create_app(load_config())`), `host="127.0.0.1"`,
    `port=8000`, and `timeout_graceful_shutdown=10` — the *configuration*
    half. The *behavioral* half (a real process actually
    binding to localhost and honoring the timeout on SIGTERM) is proven
    separately by the subprocess-based integration tests, not here.
    """
    _delenv_all_ps_service_vars(monkeypatch)
    mock_run = Mock()
    # detroit-exception: binding a real socket is unsafe here; call args ARE the spec
    monkeypatch.setattr(main_module.uvicorn, "run", mock_run)

    main_module.main()

    mock_run.assert_called_once()
    call_args, call_kwargs = mock_run.call_args
    assert isinstance(call_args[0], FastAPI)
    assert call_kwargs == {
        "host": "127.0.0.1",
        "port": 8000,
        "timeout_graceful_shutdown": 10,
        "proxy_headers": False,
    }


def test_main_calls_load_config_exactly_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """`main()` resolves configuration via exactly one `load_config()` call.

    Wraps the real `load_config` in a `Mock(wraps=...)` spy so the actual
    resolution behavior is unchanged, mocks `uvicorn.run` so no real bind
    happens, then asserts the spy was invoked exactly once.
    """
    _delenv_all_ps_service_vars(monkeypatch)
    # A `Mock(wraps=...)` spy delegates to the real `load_config` (actual resolution behavior
    # unchanged) -- only the call *count* below is asserted, and that count is the literally
    # specified behavior here, not a stand-in for business logic.
    # detroit-exception: spy-through wrapping the real collaborator; call count IS the spec
    spy_load_config = Mock(wraps=main_module.load_config)
    # detroit-exception: spy-through wrapping the real collaborator; call count IS the spec
    monkeypatch.setattr(main_module, "load_config", spy_load_config)
    # detroit-exception: starting a real ASGI server is unsafe/expensive in a unit test
    monkeypatch.setattr(main_module.uvicorn, "run", Mock())

    main_module.main()

    spy_load_config.assert_called_once()


@pytest.mark.parametrize(
    ("env_var", "env_value", "kwarg", "expected"),
    [
        ("PS_SERVICE_HOST", "0.0.0.0", "host", "0.0.0.0"),
        ("PS_SERVICE_PORT", "9090", "port", 9090),
        ("PS_SERVICE_GRACEFUL_SHUTDOWN_SECONDS", "30", "timeout_graceful_shutdown", 30),
    ],
)
def test_main_honors_ps_service_env_override_in_uvicorn_run_kwargs(
    env_var: str, env_value: str, kwarg: str, expected: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unit half: `main()` reflects a `PS_SERVICE_*` env
    override in `uvicorn.run`'s kwargs.

    Sets exactly one override env var at a time (the other two left cleared),
    mocks `uvicorn.run`, calls `main()`, and asserts the corresponding
    `uvicorn.run` kwarg reflects the overridden value end to end through
    `load_config()` -> `main()`.
    """
    _delenv_all_ps_service_vars(monkeypatch)
    monkeypatch.setenv(env_var, env_value)
    mock_run = Mock()
    # detroit-exception: binding a real socket is unsafe here; call args ARE the spec
    monkeypatch.setattr(main_module.uvicorn, "run", mock_run)

    main_module.main()

    _, call_kwargs = mock_run.call_args
    assert call_kwargs[kwarg] == expected


def test_main_does_not_call_uvicorn_run_when_bypass_refuses_bind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`main()`'s refusal happens strictly before `uvicorn.run`.

    Mirrors `test_main_calls_uvicorn_run_with_app_host_and_graceful_shutdown_timeout`,
    but with the bypass active and a non-loopback host: `main()` must raise
    `LocalTestBypassBindRefusedError` and never reach `uvicorn.run` at all.
    """
    _delenv_all_ps_service_vars(monkeypatch)
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    monkeypatch.setenv("PS_SERVICE_HOST", "0.0.0.0")
    mock_run = Mock()
    # detroit-exception: binding a real socket is unsafe here; the non-call IS the spec
    monkeypatch.setattr(main_module.uvicorn, "run", mock_run)

    with pytest.raises(main_module.LocalTestBypassBindRefusedError):
        main_module.main()

    mock_run.assert_not_called()


def test_main_module_has_zero_os_environ_references() -> None:
    """`main.py` never references `os.environ`, not even via `.get(...)`.

    Stronger than `config.py`'s equivalent check (which permits
    `os.environ.get(...)`): `main.py` must route every env read through
    `ps_service.config.load_config()`, with zero direct `os.environ` access
    of any shape. Statically parses `main.py`'s source via `ast`, mirroring
    `test_main_module_does_not_statically_import_any_pipeline_or_query_surface_component`'s
    technique.
    """
    source = inspect.getsource(main_module)
    tree = ast.parse(source)

    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "environ":
            value = node.value
            is_os_environ = isinstance(value, ast.Name) and value.id == "os"
            assert not is_os_environ, "main.py must never reference os.environ directly"


def test_create_app_instances_have_independent_readiness_state() -> None:
    """Partial, readiness isolation only: two `create_app()` apps
    don't share `app.state.ready`.

    Constructs two independently-configured apps (configs are otherwise
    identical here — this test is scoped to readiness-flag isolation only,
    not config-content independence, which a separate test covers) and
    enters only one's `TestClient` as a context manager (running its
    `lifespan` startup). The other app's `app.state.ready` must remain
    `False`, proving `app.state` is a genuine per-instance object rather
    than a shared module-level flag (the defect the old `_ready` module
    global had).
    """
    config = ServiceConfig(
        host="127.0.0.1",
        port=8000,
        graceful_shutdown_seconds=10,
        logging_dir=None,
        is_local_test_bypass_active=True,
        authentik_api_token="test-authentik-token",
        authentik_base_url="https://authentik.example.com",
    )
    started_app = create_app(config)
    untouched_app = create_app(config)

    with TestClient(started_app):
        pass

    assert untouched_app.state.ready is False


def test_lifespan_calls_configure_with_configs_logging_dir_joined_with_fixed_filename(
    tmp_path: Path,
) -> None:
    """`lifespan` calls `configure(log_path=config.logging_dir / "ps-service.jsonl")`.

    Exercises the real Logging facade (no monkeypatching): constructs a `ServiceConfig` with a
    non-`None` `logging_dir`, then asserts a real log entry lands at exactly
    `config.logging_dir / "ps-service.jsonl"` -- state/output, rather than capturing
    `configure()`'s call kwargs via a stub.

    `config.logging_dir` is a *directory* (matching `PS_LOGGING_DIR`'s
    existing env-var semantics), while `configure(log_path=...)` treats a
    non-`None` `log_path` as a literal *file* path with no directory-to-file
    join of its own (that join only happens inside `resolve_default_log_path()`,
    which only runs when `log_path=None`). So `lifespan` must join
    `config.logging_dir` with the fixed filename `ps-service.jsonl` itself
    before calling `configure()` -- passing the raw directory through would
    make the emitter's writer thread hit `IsADirectoryError` on every write,
    silently swallowed by the Logging facade's fallback-on-write-failure
    contract : no file would ever land at this exact
    path, and the real-state assertion below would fail for exactly that
    reason.
    """
    config = ServiceConfig(
        host="127.0.0.1",
        port=8000,
        graceful_shutdown_seconds=10,
        logging_dir=tmp_path,
        is_local_test_bypass_active=True,
        authentik_api_token="test-authentik-token",
        authentik_base_url="https://authentik.example.com",
    )
    scoped_app = create_app(config)

    with TestClient(scoped_app):
        pass

    reset_for_tests()  # drain the emitter's queue and join its writer thread before reading

    log_path = tmp_path / "ps-service.jsonl"
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line]

    assert len(lines) >= 1


def test_lifespan_mirrors_failed_log_entries_to_stderr(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`lifespan` configures the emitter so `outcome=failed` lines reach stderr.

    A pod's JSONL file is invisible to `kubectl logs`; the failure detail must also be on stderr.
    """
    config = ServiceConfig(
        host="127.0.0.1",
        port=8000,
        graceful_shutdown_seconds=10,
        logging_dir=tmp_path,
        is_local_test_bypass_active=True,
        authentik_api_token="test-authentik-token",
        authentik_base_url="https://authentik.example.com",
    )

    with TestClient(create_app(config)):
        emit_log_entry(component="api", action="ingestion_run", outcome="failed")
        emit_log_entry(component="api", action="ingestion_run", outcome="succeeded")

    reset_for_tests()  # drain the emitter's queue before reading stderr

    mirrored = [line for line in capsys.readouterr().err.splitlines() if line.startswith("{")]
    outcomes = [json.loads(line).get("outcome") for line in mirrored]
    assert "failed" in outcomes
    assert "succeeded" not in outcomes


def test_create_app_instances_do_not_leak_each_others_logging_dir(tmp_path: Path) -> None:
    """Two `create_app()` calls with different `logging_dir`s
    stay independently configured.

    Distinct from `test_create_app_instances_have_independent_readiness_state`
    (which only proves `app.state.ready` isolation): this proves `config`
    *content* itself doesn't leak between `create_app()` instances, using
    REAL file-write assertions rather than kwarg-capture (kwarg-capture
    would not detect a wrong log path; a real file does).

    Only the first app's `TestClient` is entered as a context manager, so
    only its `lifespan` runs; the second app's `lifespan` never runs at all.
    Uses the real Logging facade end to end (no monkeypatching), then, per
    `test_lifespan_emits_exactly_one_startup_success_log_entry`'s established
    pattern, calls `reset_for_tests()` right after the `with` block exits and
    *before* reading any file: `LogEmitter.emit()` only enqueues an entry, a
    background writer thread performs the actual file write, so reading
    without first draining and joining that thread would race.
    """
    first_logging_dir = tmp_path / "first"
    second_logging_dir = tmp_path / "second"

    first_config = ServiceConfig(
        host="127.0.0.1",
        port=8000,
        graceful_shutdown_seconds=10,
        logging_dir=first_logging_dir,
        is_local_test_bypass_active=True,
        authentik_api_token="test-authentik-token",
        authentik_base_url="https://authentik.example.com",
    )
    second_config = ServiceConfig(
        host="127.0.0.1",
        port=8000,
        graceful_shutdown_seconds=10,
        logging_dir=second_logging_dir,
        is_local_test_bypass_active=True,
        authentik_api_token="test-authentik-token",
        authentik_base_url="https://authentik.example.com",
    )
    first_app = create_app(first_config)
    second_app = create_app(second_config)

    with TestClient(first_app):
        pass

    reset_for_tests()  # drain the emitter's queue and join its writer thread before reading

    first_log_path = first_logging_dir / "ps-service.jsonl"
    lines = [
        json.loads(line) for line in first_log_path.read_text(encoding="utf-8").splitlines() if line
    ]
    startup_success_entries = [
        line
        for line in lines
        if line.get("action") == "startup" and line.get("outcome") == "success"
    ]
    assert len(startup_success_entries) == 1

    # second app's lifespan never ran, so configure() was never called with its logging_dir; the
    # writer thread only mkdir()s the parent directory lazily on first write (emitter.py's
    # `_append_line`), so a directory that was never written to never gets created at all.
    assert not second_logging_dir.exists()
    assert second_app.state.ready is False


def test_lifespan_with_none_logging_dir_falls_back_to_resolve_default_log_path(
    tmp_path: Path,
) -> None:
    """Regression guard: `logging_dir=None` still resolves via
    `resolve_default_log_path()`, end to end.

    Guards against a regression where someone "fixes" the `None` branch too
    (e.g. always joining `_LOG_FILENAME`, even when `config.logging_dir` is
    `None`) and breaks the default path, which must keep delegating entirely
    to `resolve_default_log_path()`'s own directory+filename resolution
    (itself driven by `PS_LOGGING_DIR`, isolated to this same `tmp_path` by
    the autouse `_isolate_logging` conftest fixture — no separate `setenv`
    needed here since both fixtures resolve the identical per-test
    `tmp_path`). Uses the real Logging facade end to end and the same
    drain-before-read technique as the sibling real-file-write tests.
    """
    config = ServiceConfig(
        host="127.0.0.1",
        port=8000,
        graceful_shutdown_seconds=10,
        logging_dir=None,
        is_local_test_bypass_active=True,
        authentik_api_token="test-authentik-token",
        authentik_base_url="https://authentik.example.com",
    )
    scoped_app = create_app(config)

    with TestClient(scoped_app):
        pass

    reset_for_tests()  # drain the emitter's queue and join its writer thread before reading

    log_path = tmp_path / "ps-service.jsonl"
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line]
    startup_success_entries = [
        line
        for line in lines
        if line.get("action") == "startup" and line.get("outcome") == "success"
    ]
    assert len(startup_success_entries) == 1


def test_lifespan_emits_warning_log_entry_for_non_loopback_host(tmp_path: Path) -> None:
    """A non-loopback `config.host` (e.g. "0.0.0.0") produces exactly
    one warning log entry.

    The existing `outcome="success"` entry must still also be present (order:
    `configure()` succeeds, then the warning-if-non-loopback entry, then the
    existing success entry) — this proves the warning is additive, not a
    replacement. Uses the real Logging facade end to end and the same
    drain-before-read technique as the sibling real-file-write tests.
    """
    config = _complete_config(host="0.0.0.0")
    non_loopback_app = create_app(config)

    with TestClient(non_loopback_app):
        pass

    reset_for_tests()  # drain the emitter's queue and join its writer thread before reading

    log_path = tmp_path / "ps-service.jsonl"
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line]
    warning_entries = [
        line
        for line in lines
        if line.get("action") == "startup" and line.get("outcome") == "warning"
    ]
    success_entries = [
        line
        for line in lines
        if line.get("action") == "startup" and line.get("outcome") == "success"
    ]

    assert len(warning_entries) == 1
    assert warning_entries[0].get("host") == "0.0.0.0"
    assert len(success_entries) == 1


def test_lifespan_emits_no_warning_log_entry_for_loopback_host(tmp_path: Path) -> None:
    """A loopback `config.host` produces zero warning entries.

    Complements the already-existing `test_lifespan_emits_exactly_one_startup_success_log_entry`
    (which uses the default loopback host and asserts exactly one entry
    total) by making the "zero warnings for loopback" property explicit and
    independently checked.
    """
    config = _complete_config()
    loopback_app = create_app(config)

    with TestClient(loopback_app):
        pass

    reset_for_tests()  # drain the emitter's queue and join its writer thread before reading

    log_path = tmp_path / "ps-service.jsonl"
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line]
    warning_entries = [
        line
        for line in lines
        if line.get("action") == "startup" and line.get("outcome") == "warning"
    ]
    success_entries = [
        line
        for line in lines
        if line.get("action") == "startup" and line.get("outcome") == "success"
    ]

    assert len(warning_entries) == 0
    assert len(success_entries) == 1


def test_lifespan_refuses_when_bypass_active_and_host_not_loopback() -> None:
    """Bypass active + non-loopback host refuses to bind.

    `lifespan()` startup must raise `LocalTestBypassBindRefusedError` before
    any port is bound, and the message must name both facts an operator needs
    to fix this immediately: the bypass being active, and the configured host
    not being loopback.
    """
    config = _complete_config(host="0.0.0.0", is_local_test_bypass_active=True)
    app = create_app(config)

    with (
        pytest.raises(main_module.LocalTestBypassBindRefusedError) as excinfo,
        TestClient(app),
    ):
        pass

    message = str(excinfo.value)
    assert "local-test bypass" in message
    assert "active" in message
    assert "0.0.0.0" in message
    assert "loopback" in message


def test_lifespan_refuses_before_mcp_session_manager_starts_when_bypass_active_and_host_not_loopback(  # noqa: E501 - descriptive test name
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Through the MCP transport: the
    refusal at bypass-active + non-loopback host must fire *before* the MCP
    Streamable HTTP session manager's `lifespan_context` is ever entered, not just
    "probably does because it's earlier in the function" (already covered in
    general by `test_lifespan_refuses_when_bypass_active_and_host_not_loopback`
    above).

    `mcp_asgi_app` is a local variable inside `create_app`, never returned or
    exposed on `app.state`. The seam
    is `main_module.build_streamable_http_app` itself (as imported into
    `ps_service.main`): this wraps it so the real sub-app it returns has its
    `router.lifespan_context` replaced with a recording stand-in *before*
    `create_app` uses it -- mirroring the existing
    `monkeypatch.setattr(main_module, "check_falkordb_connectivity", ...)`
    pattern already used throughout this file. No production code change expected: if
    this fails, the statement order in `main.py` is wrong, not this test.
    """
    entered = False
    real_build_streamable_http_app = main_module.build_streamable_http_app

    def wrapped_build_streamable_http_app(
        *,
        server: MCPServer,
        host: str,
        verifier: PsTokenVerifier | None,
        auth_context: AuthContext | None,
    ) -> Starlette:
        mcp_asgi_app = real_build_streamable_http_app(
            server=server, host=host, verifier=verifier, auth_context=auth_context
        )

        @asynccontextmanager
        async def recording_lifespan_context(app: object) -> AsyncGenerator[None]:
            nonlocal entered
            entered = True
            yield

        mcp_asgi_app.router.lifespan_context = recording_lifespan_context
        return mcp_asgi_app

    # detroit-exception: wraps/delegates to the real fn, only the lifespan hook swaps (case 9)
    monkeypatch.setattr(main_module, "build_streamable_http_app", wrapped_build_streamable_http_app)

    config = _complete_config(host="0.0.0.0", is_local_test_bypass_active=True)
    app = create_app(config)

    with pytest.raises(main_module.LocalTestBypassBindRefusedError), TestClient(app):
        pass

    assert entered is False


def test_lifespan_does_not_refuse_when_bypass_active_and_host_is_loopback() -> None:
    """Bypass active + loopback host starts normally."""
    config = _complete_config(is_local_test_bypass_active=True)
    app = create_app(config)

    with TestClient(app):
        pass


def test_lifespan_still_only_warns_when_bypass_inactive_and_host_not_loopback(
    tmp_path: Path,
) -> None:
    """Regression: bypass inactive (default) + non-loopback host
    is still warning-only, never a refusal.

    Reuses `test_lifespan_emits_warning_log_entry_for_non_loopback_host`'s
    read-log-lines technique to prove that test's assertions hold when the refusal check is present,
    so the bypass-inactive case stays warning-only.
    """
    config = _complete_config(host="0.0.0.0")
    non_loopback_app = create_app(config)

    with TestClient(non_loopback_app):
        pass

    reset_for_tests()  # drain the emitter's queue and join its writer thread before reading

    log_path = tmp_path / "ps-service.jsonl"
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line]
    warning_entries = [
        line
        for line in lines
        if line.get("action") == "startup" and line.get("outcome") == "warning"
    ]

    assert len(warning_entries) == 1
    assert warning_entries[0].get("host") == "0.0.0.0"


def test_lifespan_emits_bypass_warning_entry_when_active(tmp_path: Path) -> None:
    """Bypass active (+ loopback host) emits exactly one
    startup warning entry stating both facts an operator needs — the bypass is
    active, and the guarantee is loopback-only — additive to (not replacing)
    the unconditional `outcome="success"` entry.
    """
    config = _complete_config(is_local_test_bypass_active=True)
    app = create_app(config)

    with TestClient(app):
        pass

    reset_for_tests()  # drain the emitter's queue and join its writer thread before reading

    log_path = tmp_path / "ps-service.jsonl"
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line]
    bypass_warning_entries = [line for line in lines if "local_test_bypass_active" in line]
    success_entries = [
        line
        for line in lines
        if line.get("action") == "startup" and line.get("outcome") == "success"
    ]

    assert len(bypass_warning_entries) == 1
    entry = bypass_warning_entries[0]
    assert entry.get("action") == "startup"
    assert entry.get("outcome") == "warning"
    assert entry.get("local_test_bypass_active") is True
    assert entry.get("bind_scope") == "loopback-only"
    assert len(success_entries) == 1


def test_lifespan_emits_no_bypass_warning_entry_when_inactive(tmp_path: Path) -> None:
    """Bypass inactive (the default) emits
    zero bypass-warning entries — the warning is conditional on the bypass
    actually being active, not unconditional startup noise.
    """
    config = _complete_config()
    app = create_app(config)

    with TestClient(app):
        pass

    reset_for_tests()

    log_path = tmp_path / "ps-service.jsonl"
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line]
    bypass_warning_entries = [line for line in lines if "local_test_bypass_active" in line]

    assert len(bypass_warning_entries) == 0


def test_lifespan_emits_bypass_warning_on_every_start_not_only_first(tmp_path: Path) -> None:
    """Every start, not only the first, gets its own warning.

    Two separate process starts (two independent `create_app` + `TestClient`
    entries, sharing this test's `tmp_path`-backed log sink) each emit their
    own bypass-warning entry; nothing dedups or gates on prior-warning state.
    """
    config = _complete_config(is_local_test_bypass_active=True)

    with TestClient(create_app(config)):
        pass
    with TestClient(create_app(config)):
        pass

    reset_for_tests()

    log_path = tmp_path / "ps-service.jsonl"
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line]
    bypass_warning_entries = [line for line in lines if "local_test_bypass_active" in line]

    assert len(bypass_warning_entries) == 2


def test_lifespan_emits_bypass_warning_entry_every_start_with_mcp_transport_mounted(
    tmp_path: Path,
) -> None:
    """Through the MCP transport: the
    every-start bypass-warning regression guard proven above by
    `test_lifespan_emits_bypass_warning_on_every_start_not_only_first` still
    holds with `lifespan` wrapping its tail in
    `async with mcp_asgi_app.router.lifespan_context(mcp_asgi_app):` --
    proving that nesting did not accidentally move the warning emission to only
    fire once, or suppress it, one level deeper relative to
    `yield`.

    This calls `create_app(config)` TWICE,
    once per `with TestClient(...)` block, producing two independent apps (two
    distinct `mcp_asgi_app`/`StreamableHTTPSessionManager` instances) -- entering
    one `app`'s session manager twice via two separate `TestClient` blocks would
    raise `RuntimeError` (`StreamableHTTPSessionManager.run()` is one-shot per
    the installed SDK), unrelated to `main.py`'s statement order. This exactly
    mirrors the precedent test's own two-independent-`create_app()`-calls
    shape.
    """
    config = _complete_config(is_local_test_bypass_active=True)

    with TestClient(create_app(config)):
        pass
    with TestClient(create_app(config)):
        pass

    reset_for_tests()  # drain the emitter's queue and join its writer thread before reading

    log_path = tmp_path / "ps-service.jsonl"
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line]
    bypass_warning_entries = [line for line in lines if "local_test_bypass_active" in line]

    assert len(bypass_warning_entries) == 2


# --- Dependency-gated readiness --------------------------------


def test_ready_stays_not_ready_after_startup_when_a_dependency_check_fails(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI
) -> None:
    def failing_falkordb_check(config: ServiceConfig) -> None:
        error = IngestionConfigurationError("FalkorDB connection failed at 127.0.0.1:6379")
        dependency_health.mark_unhealthy(dependency_health.FALKORDB, error=error)
        raise error

    monkeypatch.setattr(main_module, "check_falkordb_connectivity", failing_falkordb_check)

    with TestClient(app) as client:
        response = _readiness_detail(client)

    # `check_connectivity_from_config` wraps both the connect step and the
    # `list_graphs()` probe in one `dependency_health`-recording try/except, so
    # a failure anywhere in there lands FalkorDB in
    # `unhealthy_dependencies`, not just an empty list alongside a correct but
    # unhelpful "not_ready" status.
    assert response.json() == {
        "status": "not_ready",
        "unhealthy_dependencies": ["falkordb"],
        "gated_graphs": [],
    }


def test_startup_dependency_failure_emits_a_warning_log_entry_naming_the_dependency(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI, tmp_path: Path
) -> None:
    def failing_llm_check(config: ServiceConfig) -> None:
        raise LlmProviderError("PS_LLMINTERFACE_MODEL is not configured")

    monkeypatch.setattr(main_module, "check_llm_interface_connectivity", failing_llm_check)

    with TestClient(app):
        pass

    reset_for_tests()  # drain the emitter's queue and join its writer thread before reading

    log_path = tmp_path / "ps-service.jsonl"
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line]
    warning_entries = [
        line
        for line in lines
        if line.get("action") == "startup" and line.get("outcome") == "warning"
    ]

    assert any(entry.get("dependency") == "llm_interface" for entry in warning_entries)


def test_all_three_dependency_checks_run_even_when_the_first_one_fails(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI
) -> None:
    """A FalkorDB failure must not short-circuit the LLM Interface/Cellar-ELI
    checks — a single startup should surface every failing dependency, not
    just the first one hit.
    """
    called: list[str] = []

    def failing_falkordb_check(config: ServiceConfig) -> None:
        called.append("falkordb")
        raise IngestionConfigurationError("boom")

    def succeeding_llm_check(config: ServiceConfig) -> None:
        called.append("llm_interface")

    def succeeding_cellar_check() -> None:
        called.append("cellar_eli")

    # detroit-exception: fixed-order/non-short-circuiting across all 3 probes IS the spec here
    monkeypatch.setattr(main_module, "check_falkordb_connectivity", failing_falkordb_check)
    # detroit-exception: fixed-order/non-short-circuiting across all 3 probes IS the spec here
    monkeypatch.setattr(main_module, "check_llm_interface_connectivity", succeeding_llm_check)
    # detroit-exception: fixed-order/non-short-circuiting across all 3 probes IS the spec here
    monkeypatch.setattr(main_module, "check_cellar_eli_connectivity", succeeding_cellar_check)

    with TestClient(app):
        pass

    assert called == ["falkordb", "llm_interface", "cellar_eli"]


# --- Passkey Signing Postgres readiness ---------


def test_passkey_signing_postgres_is_ready_but_not_gating_dependency() -> None:
    """An outage of this optional, pilot-scope Postgres instance must never
    block `/readyz` for the rest of the system -- it is
    tracked (`_READY_DEPENDENCIES`) but never gates (`_GATING_DEPENDENCIES`),
    unlike FalkorDB.

    Reads both private module constants via `getattr` by name (rather than
    `main_module._READY_DEPENDENCIES` attribute-access syntax), mirroring
    this file's own `monkeypatch.setattr(main_module, "_GATING_DEPENDENCIES",
    ...)` precedent for touching these same private names without an
    `reportPrivateUsage` suppression.
    """
    ready_dependencies = cast(
        "tuple[str, ...]",
        getattr(main_module, "_READY_DEPENDENCIES"),  # noqa: B009 - see docstring
    )
    gating_dependencies = cast(
        "tuple[str, ...]",
        getattr(main_module, "_GATING_DEPENDENCIES"),  # noqa: B009 - see docstring
    )

    assert dependency_health.PASSKEY_SIGNING_POSTGRES in ready_dependencies
    assert dependency_health.PASSKEY_SIGNING_POSTGRES not in gating_dependencies


def test_ready_stays_ready_when_only_passkey_signing_postgres_check_fails(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI
) -> None:
    """A failed connection is reflected as unhealthy without ever raising out
    of `/readyz`/crashing startup: `_check_dependencies_at_startup`
    catches the probe's own exception, records it via `dependency_health`, and
    `status` stays `"ready"` since this dependency is deliberately excluded
    from `_GATING_DEPENDENCIES` -- unlike an equivalent FalkorDB failure,
    which does flip `status` to `"not_ready"` (see the FalkorDB-equivalent
    test above).
    """

    def failing_passkey_signing_postgres_check(config: ServiceConfig) -> None:
        error = ConnectionError("Passkey Signing Postgres connection failed")
        dependency_health.mark_unhealthy(dependency_health.PASSKEY_SIGNING_POSTGRES, error=error)
        raise error

    monkeypatch.setattr(
        main_module,
        "check_passkey_signing_postgres_connectivity",
        failing_passkey_signing_postgres_check,
    )

    with TestClient(app) as client:
        response = _readiness_detail(client)

    assert response.json() == {
        "status": "ready",
        "unhealthy_dependencies": ["passkey_signing_postgres"],
        "gated_graphs": [],
    }


def test_migration_runner_is_skipped_at_startup_when_postgres_is_not_configured(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI
) -> None:
    """An environment that never configures Passkey Signing
    Postgres must not even attempt a connection at startup -- `app`'s
    `_complete_config()` leaves `passkey_signing_postgres_host` at its `None`
    default.
    """

    def fail_if_called(config: ServiceConfig) -> object:
        message = "connect_from_config must not be called when Postgres is unconfigured"
        raise AssertionError(message)

    # detroit-exception: raise-if-called trap proving a never-called ordering guarantee (case 3)
    monkeypatch.setattr(
        main_module, "connect_passkey_signing_postgres_for_migrations", fail_if_called
    )

    with TestClient(app):
        pass


@pytest.mark.postgres_live
def test_migration_runner_runs_at_startup_when_postgres_is_configured() -> None:
    """Startup applies pending migrations once via the injected connection.

    `postgres_live`-marked (mirrors `tests/passkey_signing/test_migration_runner.py`'s own
    convention -- there is no meaningful fake for "did this SQL actually apply"): runs the real
    `create_app`/`lifespan` startup path against a real, reachable Passkey Signing Postgres
    instance, then asserts on real applied-migration state (a real `schema_migrations` row)
    afterwards, rather than an `applied_with` interaction-count list on a faked
    `apply_pending_migrations` -- proving startup actually wires the real connection through to
    the real migration runner, not just that some callable was invoked once.
    """
    real_config = load_config()
    assert real_config.passkey_signing_postgres_host is not None, (
        "postgres_live requires PS_PASSKEYSIGNING_POSTGRES_HOST to be set"
    )
    config = _complete_config(
        passkey_signing_postgres_host=real_config.passkey_signing_postgres_host,
        passkey_signing_postgres_port=real_config.passkey_signing_postgres_port,
        passkey_signing_postgres_database=real_config.passkey_signing_postgres_database,
        passkey_signing_postgres_user=real_config.passkey_signing_postgres_user,
        passkey_signing_postgres_password=real_config.passkey_signing_postgres_password,
    )

    with TestClient(create_app(config)):
        pass

    with connect_passkey_signing_postgres_from_config(config) as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM schema_migrations WHERE filename = %(filename)s",
            {"filename": "0001_pending_approvals.sql"},
        )
        recorded = cur.fetchone() is not None

    assert recorded is True


# --- PS state Postgres readiness and fatal migration failure ---


def test_state_postgres_is_ready_and_gating_dependency() -> None:
    """Unlike Passkey Signing Postgres, PS state Postgres backs privileged state (roles, audit,
    runtime config, the catalog override): without it the service cannot serve, so it gates
    `/readyz` -- a first `helm install` must not report ready with no usable store.
    """
    ready_dependencies = cast(
        "tuple[str, ...]",
        getattr(main_module, "_READY_DEPENDENCIES"),  # noqa: B009 - see the passkey twin above
    )
    gating_dependencies = cast(
        "tuple[str, ...]",
        getattr(main_module, "_GATING_DEPENDENCIES"),  # noqa: B009 - see the passkey twin above
    )

    assert dependency_health.STATE_POSTGRES in ready_dependencies
    assert dependency_health.STATE_POSTGRES in gating_dependencies


def test_graph_replay_is_a_gating_and_ready_dependency() -> None:
    """The startup replay of the graph log holds `/readyz`: until it ends
    the pod must not enter Service rotation, so `graph_replay` is a gating dependency like
    FalkorDB and PS state Postgres, and is named in `unhealthy_dependencies` while it runs.
    """
    ready_dependencies = cast(
        "tuple[str, ...]",
        getattr(main_module, "_READY_DEPENDENCIES"),  # noqa: B009 - see the passkey twin above
    )
    gating_dependencies = cast(
        "tuple[str, ...]",
        getattr(main_module, "_GATING_DEPENDENCIES"),  # noqa: B009 - see the passkey twin above
    )

    assert dependency_health.GRAPH_REPLAY == "graph_replay"
    assert dependency_health.GRAPH_REPLAY in ready_dependencies
    assert dependency_health.GRAPH_REPLAY in gating_dependencies


def test_ready_is_not_ready_when_state_postgres_check_fails(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI
) -> None:
    def failing_state_postgres_check(config: ServiceConfig) -> None:
        error = ConnectionError("PS state Postgres connection failed")
        dependency_health.mark_unhealthy(dependency_health.STATE_POSTGRES, error=error)
        raise error

    monkeypatch.setattr(
        main_module, "check_state_postgres_connectivity", failing_state_postgres_check
    )

    with TestClient(app) as client:
        response = _readiness_detail(client)

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "unhealthy_dependencies": ["state_postgres"],
        "gated_graphs": [],
    }


def test_startup_raises_when_state_migrations_cannot_be_applied_and_host_is_configured() -> None:
    """A configured-but-unusable state store is fatal at startup (the process exits and the
    orchestrator restarts it) rather than a warning: a service that cannot migrate its own
    schema must never come up looking healthy.
    """
    config = _complete_config(
        state_postgres_host="127.0.0.1",
        state_postgres_port=59999,
        state_postgres_database="ps_state",
        state_postgres_user="ps_state",
        state_postgres_password="unused",
    )

    with pytest.raises(psycopg.Error), TestClient(create_app(config)):
        pass


def test_startup_skips_state_migrations_when_host_is_unset_and_ready_reports_not_ready(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI
) -> None:
    """Host unset: no connection is even attempted at startup and the process stays up, but
    `/readyz` is `not_ready` via the (real) connectivity probe, which raises when unconfigured.
    """

    def fail_if_called(config: ServiceConfig) -> object:
        message = "connect_from_config must not be called when the state Postgres is unconfigured"
        raise AssertionError(message)

    # detroit-exception: raise-if-called trap proving a never-called ordering guarantee (case 3)
    monkeypatch.setattr(main_module, "connect_state_postgres_for_migrations", fail_if_called)
    # The autouse stub reports every dependency healthy; restore the real probe for this test.
    monkeypatch.setattr(
        main_module, "check_state_postgres_connectivity", check_state_postgres_connectivity
    )

    with TestClient(app) as client:
        response = _readiness_detail(client)

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "unhealthy_dependencies": ["state_postgres"],
        "gated_graphs": [],
    }


def test_startup_against_a_state_postgres_that_never_answers_fails_within_the_connect_bound(
    tmp_path: Path, read_lines: ReadLines
) -> None:
    """A silent state Postgres makes startup fail fatally within the connect timeout.

    The failure entry carries the exception class only, never the host or the driver text.
    """
    with silent_peer() as peer:
        config = dataclasses.replace(
            _complete_config(),
            logging_dir=tmp_path,
            state_postgres_host="127.0.0.1",
            state_postgres_port=peer.port,
            state_postgres_database="ps_state",
            state_postgres_user="ps_state",
            state_postgres_password="unused",
            state_postgres_connect_timeout_seconds=2,
        )
        started = time.monotonic()
        with pytest.raises(psycopg.OperationalError), TestClient(create_app(config)):
            pass
        elapsed = time.monotonic() - started
    reset_for_tests()  # drain the emitter's queue and join its writer thread before reading

    failures = [
        line
        for line in read_lines(tmp_path / "ps-service.jsonl")
        if line.get("component") == "entrypoint" and line.get("outcome") == "failure"
    ]
    assert elapsed <= 2 + 3
    assert len(failures) == 1
    assert failures[0]["dependency"] == "state_postgres"
    assert "127.0.0.1" not in str(failures[0])


def test_startup_against_a_passkey_signing_postgres_that_never_answers_warns_and_comes_up(
    tmp_path: Path, read_lines: ReadLines
) -> None:
    """A silent passkey Postgres degrades only passkey signing: startup warns and completes."""
    with silent_peer() as peer:
        config = dataclasses.replace(
            _complete_config(),
            logging_dir=tmp_path,
            passkey_signing_postgres_host="127.0.0.1",
            passkey_signing_postgres_port=peer.port,
            passkey_signing_postgres_database="ps_signing",
            passkey_signing_postgres_user="ps_signing",
            passkey_signing_postgres_password="unused",
            passkey_signing_postgres_connect_timeout_seconds=2,
        )
        started = time.monotonic()
        with TestClient(create_app(config)) as client:
            ready_after = time.monotonic() - started
            assert client.get("/livez").status_code == 200
    reset_for_tests()  # drain the emitter's queue and join its writer thread before reading

    warnings = [
        line
        for line in read_lines(tmp_path / "ps-service.jsonl")
        if line.get("component") == "entrypoint" and line.get("outcome") == "warning"
    ]
    assert ready_after <= 2 * (2 + 2)  # the migration step and the startup probe each wait once
    assert warnings
    assert {line["dependency"] for line in warnings} == {"passkey_signing_postgres"}


def _config_for_cluster(prov: Provisioned) -> ServiceConfig:
    """A complete config whose state Postgres is the `ps_state` role of the scratch cluster."""
    return dataclasses.replace(
        _complete_config(),
        state_postgres_host=prov.host,
        state_postgres_port=prov.port,
        state_postgres_database=prov.state_db,
        state_postgres_user=prov.state_user,
        state_postgres_password=prov.state_password,
    )


@pytest.mark.postgres_live
def test_startup_after_the_provisioning_cli_on_an_empty_database_applies_nothing_and_comes_up(
    provisioned: Provisioned,
) -> None:
    """Startup wires the real PS state connection to the runner for every component.

    `postgres_live`-marked, like the Passkey Signing twin above: runs the real
    `create_app`/`lifespan` path against a scratch PS Postgres built by the real Helm init
    script and brought up by the provisioning CLI alone (from an empty
    database it applies the ordinary component migrations as `ps_state` and then the privileged
    `graph_gateway` one), with `ps_state` credentials only. Startup then finds every migration
    recorded (audit, access roles, runtime config, ingestion runs, and the graph
    log, which startup only verifies) and applies nothing: the tracking rows, `applied_at`
    included, are unchanged by it.
    """
    provision_graph_log(provisioned)
    config = _config_for_cluster(provisioned)

    with connect_state_postgres_from_config(config) as conn, conn.cursor() as cur:
        cur.execute("SELECT component, filename, applied_at FROM ps_schema_migrations")
        before = set(cur.fetchall())

    with TestClient(create_app(config)):
        pass

    with connect_state_postgres_from_config(config) as conn, conn.cursor() as cur:
        cur.execute("SELECT component, filename, applied_at FROM ps_schema_migrations")
        after = set(cur.fetchall())
    tracked = {(row[0], row[1]) for row in after}
    assert after == before
    assert {
        ("audit", "0001_audit_events.sql"),
        ("audit", "0002_audit_events_details_indexes.sql"),
        ("authz", "0001_access_role_assignments.sql"),
        ("runtime_config", "0001_runtime_config.sql"),
        ("ingestion_runs", "0001_ingestion_runs.sql"),
        ("graph_gateway", "0001_graph_mutation_log.sql"),
        ("graph_gateway", "0002_group_swap_set.sql"),
        ("audit_integrity", "0001_audit_log_insert_only_hash_chain.sql"),
    } <= tracked


@pytest.mark.postgres_live
def test_startup_fails_closed_naming_the_missing_graph_gateway_migration(
    fresh_provisioned: Provisioned,
) -> None:
    """With `ps_state` credentials only and no provisioning, startup fails closed."""
    config = _config_for_cluster(fresh_provisioned)

    with pytest.raises(PrivilegedMigrationMissingError) as raised, TestClient(create_app(config)):
        pass

    assert raised.value.missing_migration == "graph_gateway/0001_graph_mutation_log.sql"
    assert "python -m ps_service.graph_gateway.provision" in str(raised.value)


@pytest.mark.postgres_live
def test_startup_failure_entry_names_the_missing_migration_and_no_connection_detail(
    fresh_provisioned: Provisioned, tmp_path: Path, read_lines: ReadLines
) -> None:
    """The fatal startup log entry carries `missing_migration`, never host or credentials."""
    config = _config_for_cluster(fresh_provisioned)

    with pytest.raises(PrivilegedMigrationMissingError), TestClient(create_app(config)):
        pass
    reset_for_tests()  # drain the emitter's queue and join its writer thread before reading

    failures = [
        line
        for line in read_lines(tmp_path / "ps-service.jsonl")
        if line.get("component") == "entrypoint" and line.get("outcome") == "failure"
    ]
    assert len(failures) == 1
    assert failures[0]["missing_migration"] == "graph_gateway/0001_graph_mutation_log.sql"
    assert failures[0]["reason"] == "PrivilegedMigrationMissingError"
    rendered = str(failures[0])
    assert fresh_provisioned.state_password not in rendered
    assert fresh_provisioned.state_db not in rendered


@pytest.mark.postgres_live
def test_startup_failure_entry_names_the_audit_migration_when_only_it_is_unrecorded(
    fresh_provisioned: Provisioned, tmp_path: Path, read_lines: ReadLines
) -> None:
    """With the graph log in place but no audit tracking row, startup names the audit file."""
    provision_graph_log(fresh_provisioned)
    config = _config_for_cluster(fresh_provisioned)
    with fresh_provisioned.superuser_connect(fresh_provisioned.state_db) as admin:
        admin.execute("DELETE FROM ps_schema_migrations WHERE component = 'audit_integrity'")
    with pytest.raises(PrivilegedMigrationMissingError) as raised, TestClient(create_app(config)):
        pass
    reset_for_tests()  # drain the emitter's queue before reading the log

    audit_file = "audit_integrity/0001_audit_log_insert_only_hash_chain.sql"
    assert raised.value.missing_migration == audit_file
    failures = [
        line
        for line in read_lines(tmp_path / "ps-service.jsonl")
        if line.get("component") == "entrypoint" and line.get("outcome") == "failure"
    ]
    assert len(failures) == 1
    assert failures[0]["missing_migration"] == audit_file
    assert failures[0]["missing_reason"] == "migration_not_recorded"


def test_ready_flips_to_not_ready_when_a_dependency_is_marked_unhealthy_after_successful_startup(
    app: FastAPI,
) -> None:
    """The live gate (`dependency_health`'s registry, read via `is_healthy`),
    not just the one-time startup gate: a call site elsewhere (e.g.
    `graph_writer`'s write path) marking FalkorDB unhealthy mid-run must be
    reflected on the next `/readyz` poll, without needing a restart.
    """
    with TestClient(app) as client:
        assert _readiness_detail(client).json() == {
            "status": "ready",
            "unhealthy_dependencies": [],
            "gated_graphs": [],
        }

        dependency_health.mark_unhealthy(dependency_health.FALKORDB, error=ConnectionError("boom"))

        assert _readiness_detail(client).json() == {
            "status": "not_ready",
            "unhealthy_dependencies": ["falkordb"],
            "gated_graphs": [],
        }


def test_ready_response_has_empty_unhealthy_dependencies_list_when_ready(app: FastAPI) -> None:
    """A fully healthy `/readyz` response names zero unhealthy dependencies."""
    with TestClient(app) as client:
        response = _readiness_detail(client)

    assert response.json() == {"status": "ready", "unhealthy_dependencies": [], "gated_graphs": []}


def test_ready_response_lists_unhealthy_dependency_names_when_not_ready(app: FastAPI) -> None:
    """An unhealthy dependency's name appears in `/readyz`'s response."""
    with TestClient(app) as client:
        dependency_health.mark_unhealthy(dependency_health.FALKORDB, error=ConnectionError("boom"))

        response = _readiness_detail(client)

    assert response.json() == {
        "status": "not_ready",
        "unhealthy_dependencies": ["falkordb"],
        "gated_graphs": [],
    }


def test_ready_response_never_contains_the_raw_mark_unhealthy_error_string(app: FastAPI) -> None:
    """`mark_unhealthy`'s raw error string never leaks into `/readyz`'s
    response — only the dependency's name does.
    """
    with TestClient(app) as client:
        dependency_health.mark_unhealthy(
            dependency_health.FALKORDB,
            error=RuntimeError("super-secret-connection-string-should-never-leak"),
        )

        response = _readiness_detail(client)

    assert "super-secret-connection-string-should-never-leak" not in response.text
    assert response.json()["unhealthy_dependencies"] == ["falkordb"]


def test_ready_stays_ready_when_llm_interface_is_marked_unhealthy_live(app: FastAPI) -> None:
    """Live half: only FalkorDB health determines `/readyz`'s
    status — an LLM Interface outage recorded on the live registry still names
    it in `unhealthy_dependencies` but must not flip `status` to `not_ready`.
    """
    with TestClient(app) as client:
        assert _readiness_detail(client).json() == {
            "status": "ready",
            "unhealthy_dependencies": [],
            "gated_graphs": [],
        }

        dependency_health.mark_unhealthy(
            dependency_health.LLM_INTERFACE, error=ConnectionError("boom")
        )

        assert _readiness_detail(client).json() == {
            "status": "ready",
            "unhealthy_dependencies": ["llm_interface"],
            "gated_graphs": [],
        }


def test_ready_stays_ready_when_cellar_eli_is_marked_unhealthy_live(app: FastAPI) -> None:
    """Live half: a Cellar/ELI outage recorded on the live
    registry still names it in `unhealthy_dependencies` but must not flip
    `status` to `not_ready`.
    """
    with TestClient(app) as client:
        assert _readiness_detail(client).json() == {
            "status": "ready",
            "unhealthy_dependencies": [],
            "gated_graphs": [],
        }

        dependency_health.mark_unhealthy(
            dependency_health.CELLAR_ELI, error=ConnectionError("boom")
        )

        assert _readiness_detail(client).json() == {
            "status": "ready",
            "unhealthy_dependencies": ["cellar_eli"],
            "gated_graphs": [],
        }


def test_ready_self_heals_llm_interface_name_from_unhealthy_dependencies_without_restart(
    app: FastAPI,
) -> None:
    """Through LLM Interface: once a real call marks LLM Interface healthy again, its name
    drops from `unhealthy_dependencies` on the next poll, without a restart. `/readyz` never
    probes it (the probe costs quota), so the recovery has to come from a real call, which this
    test stands in for with `mark_healthy`. `status` stays `ready` throughout, since LLM
    Interface never gates it.
    """
    with TestClient(app) as client:
        dependency_health.mark_unhealthy(
            dependency_health.LLM_INTERFACE, error=ConnectionError("boom")
        )
        assert _readiness_detail(client).json() == {
            "status": "ready",
            "unhealthy_dependencies": ["llm_interface"],
            "gated_graphs": [],
        }

        dependency_health.mark_healthy(dependency_health.LLM_INTERFACE)

        assert _readiness_detail(client).json() == {
            "status": "ready",
            "unhealthy_dependencies": [],
            "gated_graphs": [],
        }


def test_ready_self_heals_cellar_eli_name_from_unhealthy_dependencies_without_restart(
    app: FastAPI,
) -> None:
    """Through Cellar/ELI: once a real call marks Cellar/ELI healthy again, its name drops from
    `unhealthy_dependencies` on the next poll, without a restart. `/readyz` never probes it, so the
    recovery has to come from a real call, which this test stands in for with `mark_healthy`.
    `status` stays `ready` throughout, since Cellar/ELI never gates it.
    """
    with TestClient(app) as client:
        dependency_health.mark_unhealthy(
            dependency_health.CELLAR_ELI, error=ConnectionError("boom")
        )
        assert _readiness_detail(client).json() == {
            "status": "ready",
            "unhealthy_dependencies": ["cellar_eli"],
            "gated_graphs": [],
        }

        dependency_health.mark_healthy(dependency_health.CELLAR_ELI)

        assert _readiness_detail(client).json() == {
            "status": "ready",
            "unhealthy_dependencies": [],
            "gated_graphs": [],
        }


def test_ready_lists_both_llm_interface_and_cellar_eli_when_both_unhealthy_but_stays_ready(
    app: FastAPI,
) -> None:
    """Guards against a "only one dependency at a time"
    blind spot: both non-FalkorDB dependencies unhealthy at once are both
    named, in `_READY_DEPENDENCIES`'s declared order, while `status` stays
    `ready` since FalkorDB itself is untouched.
    """
    with TestClient(app) as client:
        dependency_health.mark_unhealthy(
            dependency_health.LLM_INTERFACE, error=ConnectionError("boom")
        )
        dependency_health.mark_unhealthy(
            dependency_health.CELLAR_ELI, error=ConnectionError("boom")
        )

        response = _readiness_detail(client)

    assert response.json() == {
        "status": "ready",
        "unhealthy_dependencies": ["llm_interface", "cellar_eli"],
        "gated_graphs": [],
    }


def test_ready_is_ready_when_llm_interface_startup_probe_fails_but_falkordb_succeeds(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI
) -> None:
    """Startup half: an LLM Interface probe failure at
    startup must not wedge `app.state.ready` -- only a FalkorDB startup
    failure does. Once `lifespan` completes, `/readyz` reports ready, still
    naming LLM Interface as unhealthy.
    """

    def failing_llm_check(config: ServiceConfig) -> None:
        error = LlmProviderError("PS_LLMINTERFACE_MODEL is not configured")
        dependency_health.mark_unhealthy(dependency_health.LLM_INTERFACE, error=error)
        raise error

    monkeypatch.setattr(main_module, "check_llm_interface_connectivity", failing_llm_check)

    with TestClient(app) as client:
        response = _readiness_detail(client)

    assert response.json() == {
        "status": "ready",
        "unhealthy_dependencies": ["llm_interface"],
        "gated_graphs": [],
    }


def test_ready_is_ready_when_cellar_eli_startup_probe_fails_but_falkordb_succeeds(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI
) -> None:
    """Startup half: a Cellar/ELI probe failure at
    startup must not wedge `app.state.ready` -- only a FalkorDB startup
    failure does. Once `lifespan` completes, `/readyz` reports ready, still
    naming Cellar/ELI as unhealthy.
    """

    def failing_cellar_check() -> None:
        error = IngestionConfigurationError("Cellar/ELI connection failed")
        dependency_health.mark_unhealthy(dependency_health.CELLAR_ELI, error=error)
        raise error

    monkeypatch.setattr(main_module, "check_cellar_eli_connectivity", failing_cellar_check)

    with TestClient(app) as client:
        response = _readiness_detail(client)

    assert response.json() == {
        "status": "ready",
        "unhealthy_dependencies": ["cellar_eli"],
        "gated_graphs": [],
    }


def test_startup_cellar_eli_failure_emits_a_warning_log_entry_naming_the_dependency(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI, tmp_path: Path
) -> None:
    """Through Cellar/ELI: mirrors
    `test_startup_dependency_failure_emits_a_warning_log_entry_naming_the_dependency`
    (LLM Interface) -- a Cellar/ELI startup probe failure must still emit a
    warning log entry naming it, even though it does not affect
    `app.state.ready`.
    """

    def failing_cellar_check() -> None:
        raise IngestionConfigurationError("Cellar/ELI connection failed")

    monkeypatch.setattr(main_module, "check_cellar_eli_connectivity", failing_cellar_check)

    with TestClient(app):
        pass

    reset_for_tests()  # drain the emitter's queue and join its writer thread before reading

    log_path = tmp_path / "ps-service.jsonl"
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line]
    warning_entries = [
        line
        for line in lines
        if line.get("action") == "startup" and line.get("outcome") == "warning"
    ]

    assert any(entry.get("dependency") == "cellar_eli" for entry in warning_entries)


# --- /readyz retries a still-latched gating dependency instead of restarting ---


def test_ready_recovers_once_falkordb_becomes_reachable_after_a_failed_startup_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The exact race of FalkorDB being
    unreachable at ps-service startup, then reachable seconds later.
    `app.state.ready` must not latch `False` forever once the
    startup probe failed; the next `/readyz` poll after recovery reports
    `ready`, with no process restart.
    """
    app = create_app(_complete_config(ready_reprobe_min_interval_seconds=0))
    falkordb_reachable = False

    def flaky_falkordb_check(config: ServiceConfig) -> None:
        if falkordb_reachable:
            dependency_health.mark_healthy(dependency_health.FALKORDB)
            return
        error = IngestionConfigurationError("FalkorDB connection failed at 127.0.0.1:6379")
        dependency_health.mark_unhealthy(dependency_health.FALKORDB, error=error)
        raise error

    monkeypatch.setattr(main_module, "check_falkordb_connectivity", flaky_falkordb_check)

    with TestClient(app) as client:
        assert _readiness_detail(client).json() == {
            "status": "not_ready",
            "unhealthy_dependencies": ["falkordb"],
            "gated_graphs": [],
        }

        falkordb_reachable = True

        assert _readiness_detail(client).json() == {
            "status": "ready",
            "unhealthy_dependencies": [],
            "gated_graphs": [],
        }


def test_ready_keeps_reporting_not_ready_on_repeated_polls_while_falkordb_stays_down(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI
) -> None:
    """A retried gating-dependency probe failing again must not
    raise out of the request handler -- polling `/readyz` repeatedly while
    FalkorDB is still down keeps answering `503 not_ready`, poll after poll.
    """

    def failing_falkordb_check(config: ServiceConfig) -> None:
        error = IngestionConfigurationError("FalkorDB connection failed at 127.0.0.1:6379")
        dependency_health.mark_unhealthy(dependency_health.FALKORDB, error=error)
        raise error

    monkeypatch.setattr(main_module, "check_falkordb_connectivity", failing_falkordb_check)

    with TestClient(app) as client:
        for _ in range(3):
            response = _readiness_detail(client)
            assert response.status_code == 503
            assert response.json() == {
                "status": "not_ready",
                "unhealthy_dependencies": ["falkordb"],
                "gated_graphs": [],
            }


class _FakeFalkorDb:
    """The connection FalkorDB's own client would return: lists graphs, or refuses."""

    def __init__(self, state: dict[str, bool]) -> None:
        self._state = state

    def list_graphs(self) -> list[str]:
        if self._state["down"]:
            raise ConnectionError("secret-host-1234 refused")
        return []


class _FakeStatePostgresConnection:
    """The connection the state store's driver would return: a context manager with a cursor."""

    def __init__(self, state: dict[str, bool]) -> None:
        self._state = state

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> bool:
        return False

    def cursor(self) -> _FakeStatePostgresConnection:
        return self

    def execute(self, sql: str) -> None:
        del sql
        if self._state["down"]:
            raise psycopg.OperationalError("secret-host-1234 refused")


def _fake_connect[T](connection: T) -> Callable[[ServiceConfig], T]:
    """A `connect_from_config` stand-in that hands out `connection` whatever the config."""

    def connect(config: ServiceConfig) -> T:
        del config
        return connection

    return connect


def _gating_gauge(client: TestClient) -> float:
    gauge = "ps_service_dependencies_unhealthy"
    return {s.labels["gating"]: s.value for s in samples(client.get("/metrics").content, gauge)}[
        "true"
    ]


@pytest.mark.parametrize(
    "dependency", [dependency_health.FALKORDB, dependency_health.STATE_POSTGRES]
)
def test_ready_recovers_through_the_real_probe_after_a_mid_run_outage(
    dependency: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real connectivity probe, over a fake driver, is what turns `/readyz` green again."""
    state = {"down": False}
    app = create_app(_complete_config(ready_reprobe_min_interval_seconds=0))

    with TestClient(app) as client:
        assert client.get("/readyz").status_code == 200

        state["down"] = True
        if dependency == dependency_health.FALKORDB:
            monkeypatch.setattr(
                main_module,
                "check_falkordb_connectivity",
                ingestion_falkordb_client.check_connectivity_from_config,
            )
            monkeypatch.setattr(
                "ps_service.ingestion.falkordb_client.connect_from_config",
                _fake_connect(_FakeFalkorDb(state)),
            )
        else:
            monkeypatch.setattr(
                main_module,
                "check_state_postgres_connectivity",
                check_state_postgres_connectivity,
            )
            monkeypatch.setattr(
                "ps_service.persistence.connection.connect_from_config",
                _fake_connect(_FakeStatePostgresConnection(state)),
            )
        dependency_health.mark_unhealthy(dependency, error=RuntimeError("a real call failed"))

        outage = _readiness_detail(client)
        assert outage.status_code == 503
        assert outage.json()["unhealthy_dependencies"] == [dependency]
        assert _gating_gauge(client) == 1

        state["down"] = False

        recovered = _readiness_detail(client)
        assert recovered.status_code == 200
        assert recovered.json() == {
            "status": "ready",
            "unhealthy_dependencies": [],
            "gated_graphs": [],
        }
        assert _gating_gauge(client) == 0


def test_ready_stays_not_ready_and_names_the_dependency_while_the_probe_still_fails(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI
) -> None:
    def failing_falkordb_check(config: ServiceConfig) -> None:
        del config
        error = ConnectionError("secret-host-1234 refused")
        dependency_health.mark_unhealthy(dependency_health.FALKORDB, error=error)
        raise error

    with TestClient(app) as client:
        monkeypatch.setattr(main_module, "check_falkordb_connectivity", failing_falkordb_check)
        dependency_health.mark_unhealthy(
            dependency_health.FALKORDB, error=ConnectionError("secret-host-1234 refused")
        )

        anonymous = client.get("/readyz")
        authenticated = _readiness_detail(client)

    assert anonymous.status_code == 503
    assert anonymous.json() == {"status": "not_ready"}
    assert authenticated.status_code == 503
    assert authenticated.json()["unhealthy_dependencies"] == ["falkordb"]
    assert "secret-host-1234" not in anonymous.text + authenticated.text


class _SeamCalls:
    """Counts of every probe seam `main` calls, with each seam's stand-in installed."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.counts: dict[str, int] = {}
        counting = self._counting
        monkeypatch.setattr(main_module, "check_falkordb_connectivity", counting("falkordb"))
        monkeypatch.setattr(main_module, "check_llm_interface_connectivity", counting("llm"))
        monkeypatch.setattr(main_module, "check_cellar_eli_connectivity", counting("cellar"))
        monkeypatch.setattr(
            main_module, "check_passkey_signing_postgres_connectivity", counting("passkey")
        )
        monkeypatch.setattr(main_module, "check_state_postgres_connectivity", counting("state"))

    def _counting(self, name: str) -> Callable[..., None]:
        def count(*args: object) -> None:
            del args
            self.counts[name] = self.counts.get(name, 0) + 1

        return count

    def snapshot(self) -> dict[str, int]:
        return dict(self.counts)


def test_ready_makes_zero_probe_calls_while_every_gating_dependency_is_healthy(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI
) -> None:
    seams = _SeamCalls(monkeypatch)

    with TestClient(app) as client:
        after_startup = seams.snapshot()
        dependency_health.mark_unhealthy(
            dependency_health.LLM_INTERFACE, error=RuntimeError("quota")
        )
        statuses = [client.get("/readyz").status_code for _ in range(5)]

    assert statuses == [200] * 5
    assert seams.snapshot() == after_startup


def test_ready_does_not_probe_llm_interface_or_cellar_eli_while_unhealthy_and_replay_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    blocked = _BlockedReplay()
    app = _app_replaying(monkeypatch, blocked)
    seams = _SeamCalls(monkeypatch)

    with TestClient(app) as client:
        assert blocked.reached.wait(timeout=5)
        after_startup = seams.snapshot()
        for name in (dependency_health.LLM_INTERFACE, dependency_health.CELLAR_ELI):
            dependency_health.mark_unhealthy(name, error=RuntimeError("down"))
        statuses = [client.get("/readyz").status_code for _ in range(5)]
        blocked.release.set()
        _await_ready(client)

    assert statuses == [503] * 5
    assert seams.snapshot() == after_startup


def test_rapid_ready_polls_reuse_the_last_result_within_the_default_interval(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI
) -> None:
    probes = 0

    def failing_falkordb_check(config: ServiceConfig) -> None:
        nonlocal probes
        del config
        probes += 1
        error = ConnectionError("still down")
        dependency_health.mark_unhealthy(dependency_health.FALKORDB, error=error)
        raise error

    with TestClient(app) as client:
        monkeypatch.setattr(main_module, "check_falkordb_connectivity", failing_falkordb_check)
        dependency_health.mark_unhealthy(dependency_health.FALKORDB, error=ConnectionError("down"))

        statuses = [client.get("/readyz").status_code for _ in range(10)]

    assert statuses == [503] * 10
    assert probes == 1


def test_ready_flips_ready_only_once_every_member_of_an_extended_gating_set_succeeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The `/readyz` re-probe is written against `_GATING_DEPENDENCIES`, not hardcoded to
    FalkorDB by name -- proven here by widening the
    *real* `_GATING_DEPENDENCIES` set to also cover LLM Interface: an already-real dependency
    `_all_dependency_probes` already probes for, not a fabricated identity standing in for a
    future one. `_all_dependency_probes` itself is never replaced -- the real (name, probe)
    wiring for both dependencies runs unmodified, via the same already-approved-boundary
    `check_falkordb_connectivity`/`check_llm_interface_connectivity` substitution pattern this
    file uses throughout -- so this proves the re-probe's own iteration is generic, not that a
    synthetic probe list happens to behave correctly. `app.state.ready` must flip `True` only
    once every gating dependency succeeds, and each is re-probed independently on later polls.
    """
    app = create_app(_complete_config(ready_reprobe_min_interval_seconds=0))
    falkordb_reachable = False
    llm_interface_reachable = False

    def flaky_falkordb_probe(config: ServiceConfig) -> None:
        del config
        if falkordb_reachable:
            dependency_health.mark_healthy(dependency_health.FALKORDB)
            return
        error = ConnectionError("falkordb down")
        dependency_health.mark_unhealthy(dependency_health.FALKORDB, error=error)
        raise error

    def flaky_llm_interface_probe(config: ServiceConfig) -> None:
        del config
        if llm_interface_reachable:
            dependency_health.mark_healthy(dependency_health.LLM_INTERFACE)
            return
        error = ConnectionError("llm interface down")
        dependency_health.mark_unhealthy(dependency_health.LLM_INTERFACE, error=error)
        raise error

    monkeypatch.setattr(main_module, "check_falkordb_connectivity", flaky_falkordb_probe)
    monkeypatch.setattr(main_module, "check_llm_interface_connectivity", flaky_llm_interface_probe)
    # detroit-exception: data-only gating-set widening proving generic iteration (not hardcoded)
    monkeypatch.setattr(
        main_module,
        "_GATING_DEPENDENCIES",
        (dependency_health.FALKORDB, dependency_health.LLM_INTERFACE),
    )

    with TestClient(app) as client:
        assert client.get("/readyz").json()["status"] == "not_ready"

        falkordb_reachable = True

        assert client.get("/readyz").json()["status"] == "not_ready"

        llm_interface_reachable = True

        assert client.get("/readyz").json()["status"] == "ready"


def test_concurrent_ready_polls_run_exactly_one_probe_per_unhealthy_dependency_and_agree(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI
) -> None:
    """Twenty polls in flight at once share one probe per unhealthy gating dependency."""
    release = threading.Event()
    calls: dict[str, int] = {}
    calls_lock = threading.Lock()

    def blocked_probe(name: str) -> Callable[[ServiceConfig], None]:
        def probe(config: ServiceConfig) -> None:
            del config
            with calls_lock:
                calls[name] = calls.get(name, 0) + 1
            assert release.wait(timeout=10)
            raise ConnectionError("still down")

        return probe

    ready_route = cast(
        "APIRoute", next(route for route in app.routes if getattr(route, "path", None) == "/readyz")
    )

    async def poll() -> JSONResponse:
        return cast("JSONResponse", await ready_route.endpoint())

    async def poll_many() -> list[JSONResponse]:
        polls = [asyncio.ensure_future(poll()) for _ in range(20)]
        await asyncio.sleep(0.3)
        release.set()
        return await asyncio.gather(*polls)

    with TestClient(app):
        monkeypatch.setattr(main_module, "check_falkordb_connectivity", blocked_probe("falkordb"))
        monkeypatch.setattr(
            main_module, "check_state_postgres_connectivity", blocked_probe("state_postgres")
        )
        for name in (dependency_health.FALKORDB, dependency_health.STATE_POSTGRES):
            dependency_health.mark_unhealthy(name, error=RuntimeError("down"))
        responses = asyncio.run(poll_many())

    assert calls == {"falkordb": 1, "state_postgres": 1}
    assert {(response.status_code, response.body) for response in responses} == {
        (503, b'{"status":"not_ready"}')
    }
    assert dependency_health.is_healthy(dependency_health.FALKORDB) is False


class _HangingProbes:
    """Gating probes that block on one event, then fail; counts the calls each one gets."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.release = threading.Event()
        self.calls = {"falkordb": 0, "state_postgres": 0}
        self._lock = threading.Lock()
        monkeypatch.setattr(main_module, "check_falkordb_connectivity", self._blocked("falkordb"))
        monkeypatch.setattr(
            main_module, "check_state_postgres_connectivity", self._blocked("state_postgres")
        )

    def _blocked(self, name: str) -> Callable[[ServiceConfig], None]:
        def probe(config: ServiceConfig) -> None:
            del config
            with self._lock:
                self.calls[name] += 1
            self.release.wait(timeout=10)
            raise ConnectionError("secret-host-1234 refused")

        return probe


def _probes_are_blocked(probes: _HangingProbes) -> bool:
    """Wait until both probes are blocked in their dependency calls."""
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if all(count == 1 for count in probes.calls.values()):
            return True
        time.sleep(0.01)
    return False


def _mark_both_gating_dependencies_unhealthy() -> None:
    for name in (dependency_health.FALKORDB, dependency_health.STATE_POSTGRES):
        dependency_health.mark_unhealthy(name, error=RuntimeError("down"))


def test_ready_answers_503_within_one_deadline_when_both_dependencies_hang(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deadline = 0.3
    app = create_app(_complete_config(ready_reprobe_deadline_seconds=deadline))
    with TestClient(app) as client:
        probes = _HangingProbes(monkeypatch)
        _mark_both_gating_dependencies_unhealthy()
        try:
            started = time.monotonic()
            response = client.get("/readyz")
            elapsed = time.monotonic() - started
        finally:
            probes.release.set()

    assert response.status_code == 503
    assert response.json() == {"status": "not_ready"}
    assert deadline * 0.8 <= elapsed < deadline * 2.5
    assert probes.calls == {"falkordb": 1, "state_postgres": 1}


def test_a_hung_probe_never_stalls_livez(monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app(_complete_config(ready_reprobe_deadline_seconds=1.0))
    with TestClient(app) as client:
        probes = _HangingProbes(monkeypatch)
        _mark_both_gating_dependencies_unhealthy()
        ready_answers: list[int] = []
        poller = threading.Thread(
            target=lambda: ready_answers.append(client.get("/readyz").status_code)
        )
        poller.start()
        try:
            assert _probes_are_blocked(probes)
            started = time.monotonic()
            health = client.get("/livez")
            health_elapsed = time.monotonic() - started
            assert ready_answers == []
        finally:
            probes.release.set()
            poller.join(timeout=10)

    assert health.status_code == 200
    assert health_elapsed < 0.5
    assert ready_answers == [503]


def test_ready_answers_503_not_a_5xx_when_a_probe_raises(
    monkeypatch: pytest.MonkeyPatch, app: FastAPI
) -> None:
    with TestClient(app) as client:
        probes = _HangingProbes(monkeypatch)
        probes.release.set()
        _mark_both_gating_dependencies_unhealthy()

        anonymous = client.get("/readyz")
        authenticated = _readiness_detail(client)

    assert (anonymous.status_code, authenticated.status_code) == (503, 503)
    assert anonymous.json() == {"status": "not_ready"}
    assert "secret-host-1234" not in anonymous.text + authenticated.text


def test_ready_reprobe_log_entries_and_body_never_contain_the_probe_error_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, read_lines: ReadLines
) -> None:
    app = create_app(_complete_config(logging_dir=tmp_path, ready_reprobe_min_interval_seconds=0))
    with TestClient(app) as client:
        probes = _HangingProbes(monkeypatch)
        probes.release.set()
        _mark_both_gating_dependencies_unhealthy()

        bodies = [
            client.get("/readyz").text,
            _readiness_detail(client).text,
            client.get("/readyz").text,
        ]
    reset_for_tests()  # drain the emitter's queue and join its writer thread before reading

    lines = read_lines(tmp_path / "ps-service.jsonl")
    entries = [line for line in lines if line.get("action") == "ready_reprobe"]
    assert sorted(str(entry["dependency"]) for entry in entries) == ["falkordb", "state_postgres"]
    assert {entry["outcome"] for entry in entries} == {"failed"}
    assert {entry["error_class"] for entry in entries} == {"ConnectionError"}
    assert "secret-host-1234" not in "".join(bodies)
    assert "secret-host-1234" not in json.dumps(lines)


def test_a_hung_probe_keeps_its_slot_so_later_polls_start_no_second_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = create_app(
        _complete_config(ready_reprobe_deadline_seconds=0.1, ready_reprobe_min_interval_seconds=0)
    )
    with TestClient(app) as client:
        probes = _HangingProbes(monkeypatch)
        _mark_both_gating_dependencies_unhealthy()
        try:
            statuses = [client.get("/readyz").status_code for _ in range(4)]
        finally:
            probes.release.set()

    assert statuses == [503] * 4
    assert probes.calls == {"falkordb": 1, "state_postgres": 1}


def test_ready_authenticated_poll_with_a_slow_verifier_answers_within_the_deadline_anonymously(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def slow_verify_token(self: PsTokenVerifier, token: str) -> AccessToken | None:
        await asyncio.sleep(10)
        return AccessToken(token=token, client_id="detail-reader", scopes=[])

    # detroit-exception: the verifier's cryptographic path needs a real IdP signing key; only its
    # (here, very late) answer matters to the deadline under test
    monkeypatch.setattr(PsTokenVerifier, "verify_token", slow_verify_token)
    app = create_app(_complete_config(ready_reprobe_deadline_seconds=0.2))

    with TestClient(app) as client:
        started = time.monotonic()
        response = _readiness_detail(client)
        elapsed = time.monotonic() - started

    assert response.status_code == 200
    assert response.json() == {"status": "ready"}
    assert elapsed < 1.0


def test_ready_authenticated_poll_still_gets_the_detail_while_a_probe_hangs_within_the_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = create_app(_complete_config(ready_reprobe_deadline_seconds=0.3))
    with TestClient(app) as client:
        probes = _HangingProbes(monkeypatch)
        dependency_health.mark_unhealthy(dependency_health.FALKORDB, error=RuntimeError("down"))
        try:
            response = _readiness_detail(client)
        finally:
            probes.release.set()

    assert response.status_code == 503
    assert response.json()["unhealthy_dependencies"] == ["falkordb"]


# --- Config-completeness-gated readiness -------------


def test_ready_stays_not_ready_after_startup_when_ingestion_config_is_incomplete() -> None:
    """A missing `INGESTION_REQUIRED_CONFIG_FIELDS` value keeps `/readyz` at
    `not_ready` even though every dependency probe succeeds — the same
    outcome a caller would otherwise only discover by getting a 503 from
    `POST /ingestions`.
    """
    incomplete_app = create_app(_complete_config(company_merge_capability_merge_threshold=None))

    with TestClient(incomplete_app) as client:
        response = _readiness_detail(client)

    assert response.json() == {
        "status": "not_ready",
        "unhealthy_dependencies": [],
        "gated_graphs": [],
    }


def test_ready_stays_not_ready_when_only_the_review_threshold_is_unset() -> None:
    """The Capability review threshold is an ingestion-required field: unset keeps `/readyz` at
    `not_ready` and the startup warning names it.
    """
    incomplete_app = create_app(_complete_config(company_merge_capability_review_threshold=None))

    with TestClient(incomplete_app) as client:
        response = _readiness_detail(client)

    assert response.json() == {
        "status": "not_ready",
        "unhealthy_dependencies": [],
        "gated_graphs": [],
    }


def test_ready_stays_not_ready_when_only_the_role_review_threshold_is_unset() -> None:
    """The Role review threshold is an ingestion-required field: unset keeps `/readyz` at
    `not_ready`.
    """
    incomplete_app = create_app(_complete_config(company_merge_role_review_threshold=None))

    with TestClient(incomplete_app) as client:
        response = _readiness_detail(client)

    assert response.json() == {
        "status": "not_ready",
        "unhealthy_dependencies": [],
        "gated_graphs": [],
    }


def test_ready_returns_ready_when_ingestion_config_is_complete() -> None:
    """Regression guard: a fully-set config still reaches `ready` (proves the
    gate lets a complete config through, independent of the
    `app` fixture's own default).
    """
    complete_app = create_app(_complete_config())

    with TestClient(complete_app) as client:
        response = _readiness_detail(client)

    assert response.json() == {"status": "ready", "unhealthy_dependencies": [], "gated_graphs": []}


def test_startup_config_incompleteness_emits_a_warning_log_entry_naming_missing_fields(
    tmp_path: Path,
) -> None:
    incomplete_app = create_app(
        _complete_config(
            llm_interface_model=None,
            company_merge_capability_merge_threshold=None,
            company_merge_capability_review_threshold=None,
            company_merge_role_review_threshold=None,
        )
    )

    with TestClient(incomplete_app):
        pass

    reset_for_tests()  # drain the emitter's queue and join its writer thread before reading

    log_path = tmp_path / "ps-service.jsonl"
    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line]
    warning_entries = [
        line
        for line in lines
        if line.get("action") == "startup" and line.get("outcome") == "warning"
    ]
    missing_config_entries = [
        entry.get("missing_config") for entry in warning_entries if "missing_config" in entry
    ]

    assert missing_config_entries == [
        [
            "llm_interface_model",
            "company_merge_capability_merge_threshold",
            "company_merge_capability_review_threshold",
            "company_merge_role_review_threshold",
        ]
    ]


def test_ready_never_self_heals_missing_config_without_a_restart(app: FastAPI) -> None:
    """Config completeness has no live gate (unlike dependency reachability):
    it is a frozen `ServiceConfig` value, so nothing during the process's
    life can ever make a missing field appear — proving there is no
    equivalent of `dependency_health.mark_healthy` for this gate.
    """
    incomplete_app = create_app(_complete_config(company_merge_capability_merge_threshold=None))

    with TestClient(incomplete_app) as client:
        assert _readiness_detail(client).json() == {
            "status": "not_ready",
            "unhealthy_dependencies": [],
            "gated_graphs": [],
        }
        assert _readiness_detail(client).json() == {
            "status": "not_ready",
            "unhealthy_dependencies": [],
            "gated_graphs": [],
        }


# --- MCP Streamable HTTP transport mounted at the composition root ---


class _FakeQueryResult:
    """Satisfies `GraphQueryResult` structurally (mirrors
    `mcp_interface/test_cypher_tool.py`'s fake, not imported across files, per
    `test_main_integration.py`'s own self-contained-fakes convention).
    """

    def __init__(self, *, header: list[list[object]], result_set: list[object]) -> None:
        self.header = header
        self.result_set = result_set


class _FakeGraphHandle:
    """Satisfies `GraphHandle` structurally: `query()` always returns the scripted result."""

    def __init__(self, *, result: _FakeQueryResult) -> None:
        self._result = result

    def query(self, q: str, params: dict[str, object] | None = None) -> _FakeQueryResult:
        return self._result


class _FakeFalkorDB:
    """Stands in for the eager `falkordb.FalkorDB` client."""

    def __init__(self, handle: _FakeGraphHandle) -> None:
        self._handle = handle

    def select_graph(self, name: str) -> _FakeGraphHandle:
        return self._handle


def _as_dict(value: object) -> dict[str, object]:
    """Narrow an already-`isinstance`-checked JSON value to `dict[str, object]`."""
    assert isinstance(value, dict)
    return cast("dict[str, object]", value)


def _as_list(value: object) -> list[object]:
    """Narrow an already-`isinstance`-checked JSON value to `list[object]`."""
    assert isinstance(value, list)
    return cast("list[object]", value)


def _sse_result(response_text: str) -> dict[str, object]:
    """Extract the JSON-RPC `result` object from an SSE-formatted response body."""
    for line in response_text.splitlines():
        if line.startswith("data:"):
            payload: object = json.loads(line.removeprefix("data:").strip())
            payload_dict = _as_dict(payload)
            return _as_dict(payload_dict["result"])
    pytest.fail(f"no 'data:' line found in SSE body: {response_text!r}")


def _initialize_mcp_session(client: TestClient) -> str:
    """Drive `initialize` -> `notifications/initialized` against the mounted transport,
    returning the session id.
    """
    response = client.post(
        f"{MCP_HTTP_MOUNT_PATH}/",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test-main-client", "version": "0.0.1"},
            },
        },
        headers={"Accept": _JSON_RPC_ACCEPT},
    )
    assert response.status_code == 200
    session_id = response.headers["mcp-session-id"]

    notified = client.post(
        f"{MCP_HTTP_MOUNT_PATH}/",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        headers={"Accept": _JSON_RPC_ACCEPT, "mcp-session-id": session_id},
    )
    assert notified.status_code == 202
    return session_id


def test_create_app_mounts_mcp_streamable_http_transport_at_fixed_path() -> None:
    """`create_app` mounts MCP Interface's Streamable HTTP transport
    at `MCP_HTTP_MOUNT_PATH`, reachable through the same `app`/`TestClient` that
    already serves `/livez` in this file.

    A real JSON-RPC `initialize` request over the ASGI transport (real HTTP
    verbs/headers/JSON-RPC, not an in-process function call) succeeding proves
    the transport is wired through the real composition root, not just the
    standalone factory already proven by `tests/mcp_interface/test_http_transport.py`.

    Builds with the local-test bypass active: this test
    is about transport wiring, not authentication -- `tests/mcp_interface/
    test_mcp_auth.py` covers the genuinely auth-armed mount. Without the
    bypass, `_complete_config()`'s default fake (but non-`None`)
    `auth_issuer`/`auth_audience` pair, combined with this file's own
    `_stub_resolve_auth_context` autouse fixture, would produce a real,
    armed `AuthContext`, and this unauthenticated request would now get 401
    from the MCP SDK's own gate instead of reaching `initialize`.
    """
    app = create_app(_complete_config(is_local_test_bypass_active=True))

    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        response = client.post(
            f"{MCP_HTTP_MOUNT_PATH}/",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "test-main-client", "version": "0.0.1"},
                },
            },
            headers={"Accept": _JSON_RPC_ACCEPT},
        )

    assert response.status_code == 200
    result = _sse_result(response.text)
    server_info = _as_dict(result["serverInfo"])
    assert isinstance(server_info.get("name"), str)


def test_cypher_and_domain_concepts_both_reachable_via_mounted_transport(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Through the real composition root: both the `run-cypher` tool and
    the `psdomain://concepts` resource are reachable over the mounted transport
    in the same session — composing the fact in one test, not two disconnected
    ones (mirrors the established convention).

    Builds with the local-test bypass active for the
    same reason as `test_create_app_mounts_mcp_streamable_http_transport_at_fixed_path`
    above: this test is about tool/resource reachability, not
    authentication.
    """
    fake_graph = _FakeGraphHandle(result=_FakeQueryResult(header=[[0, "id"]], result_set=[["a"]]))

    def _stub_connect(
        host: str, port: int, *, socket_connect_timeout: float, socket_timeout: float
    ) -> _FakeFalkorDB:
        return _FakeFalkorDB(fake_graph)

    monkeypatch.setattr(falkordb_client, "connect", _stub_connect)

    md_file = tmp_path / "ps-domain-concepts.md"
    md_file.write_text("# PS domain concepts\n\nRegulation -> Obligation\n", encoding="utf-8")
    monkeypatch.setattr(cypher_tools, "_domain_concepts_path", lambda: md_file)

    app = create_app(_complete_config(is_local_test_bypass_active=True))

    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        session_id = _initialize_mcp_session(client)

        cypher_response = client.post(
            f"{MCP_HTTP_MOUNT_PATH}/",
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "run-cypher", "arguments": {"query": "MATCH (n) RETURN n.id"}},
            },
            headers={"Accept": _JSON_RPC_ACCEPT, "mcp-session-id": session_id},
        )
        resource_response = client.post(
            f"{MCP_HTTP_MOUNT_PATH}/",
            json={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "resources/read",
                "params": {"uri": "psdomain://concepts"},
            },
            headers={"Accept": _JSON_RPC_ACCEPT, "mcp-session-id": session_id},
        )

    assert cypher_response.status_code == 200
    cypher_result = _sse_result(cypher_response.text)
    assert cypher_result["isError"] is False

    assert resource_response.status_code == 200
    resource_result = _sse_result(resource_response.text)
    contents = _as_list(resource_result["contents"])
    first = _as_dict(contents[0])
    assert first["text"] == md_file.read_text(encoding="utf-8")


def test_query_executed_over_mcp_http_transport_with_bypass_active_logs_no_principal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, read_lines: ReadLines
) -> None:
    """End-to-end scenario: the flagship test of the MCP transport wiring.

    Extends `test_main_integration.py`'s own
    `test_local_test_bypass_active_on_loopback_starts_and_answers_query_without_credential`
    -- which drives `mcp_server.cypher()` in-process, bypassing transport
    entirely -- to the mounted Streamable HTTP transport
    specifically: the *same* fake-FalkorDB shape and the *same* final
    no-principal assertion, but the tool call itself now goes through a real
    JSON-RPC `initialize` -> `notifications/initialized` -> `tools/call`
    exchange over the ASGI transport (`_initialize_mcp_session`, already
    used by `test_cypher_and_domain_concepts_both_reachable_via_mounted_transport`
    above), with no header/token/credential of any kind beyond the mandatory
    `mcp-session-id` the protocol itself requires.
    """
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")

    fake_graph = _FakeGraphHandle(result=_FakeQueryResult(header=[[0, "id"]], result_set=[["a"]]))

    def _stub_connect(
        host: str, port: int, *, socket_connect_timeout: float, socket_timeout: float
    ) -> _FakeFalkorDB:
        return _FakeFalkorDB(fake_graph)

    monkeypatch.setattr(falkordb_client, "connect", _stub_connect)

    config = _complete_config(is_local_test_bypass_active=True, logging_dir=tmp_path)
    app = create_app(config)

    with TestClient(app, base_url=f"http://{config.host}:{config.port}") as client:
        session_id = _initialize_mcp_session(client)

        response = client.post(
            f"{MCP_HTTP_MOUNT_PATH}/",
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "run-cypher", "arguments": {"query": "MATCH (n) RETURN n.id"}},
            },
            headers={"Accept": _JSON_RPC_ACCEPT, "mcp-session-id": session_id},
        )

    assert response.status_code == 200
    result = _sse_result(response.text)
    assert result["isError"] is False

    reset_for_tests()  # drain the emitter's queue and join its writer thread before reading
    lines = read_lines(resolve_default_log_path())
    entry = next(
        line
        for line in lines
        if line.get("component") == "query_engine" and line.get("action") == "execute_cypher_query"
    )
    assert "principal" not in entry


_REPLAY_START_TIMEOUT_SECONDS = 5.0


class _FakeStartupGateway:
    """A startup-replayable gateway that records how it was driven (no Postgres, no FalkorDB)."""

    def __init__(
        self, result: StartupReplayReport | None = None, failure: Exception | None = None
    ) -> None:
        self.result = result if result is not None else StartupReplayReport()
        self.failure = failure
        self.calls: list[str] = []
        self.replay_threads: list[int] = []
        self.stop_timeouts: list[float] = []
        self.replay_started = threading.Event()

    def hold_for_startup_replay(self) -> None:
        self.calls.append("hold")

    def run_startup_replay(self) -> StartupReplayReport:
        self.calls.append("replay")
        self.replay_threads.append(threading.get_ident())
        self.replay_started.set()
        if self.failure is not None:
            raise self.failure
        return self.result

    def gated_graphs(self) -> tuple[str, ...]:
        return ()

    def stop_replay(self) -> None:
        self.calls.append("stop_replay")

    def stop_reconciler(self, timeout: float) -> bool:
        self.calls.append("stop_reconciler")
        self.stop_timeouts.append(timeout)
        return True


def _state_config(**overrides: object) -> ServiceConfig:
    return _complete_config(state_postgres_host="ps-state.invalid", **overrides)


def _startup_replay_entries(read_lines: ReadLines) -> list[dict[str, object]]:
    reset_for_tests()  # drain the emitter's queue and join its writer thread before reading
    return [
        line
        for line in read_lines(resolve_default_log_path())
        if line.get("action") == "graph_gateway_startup_replay"
    ]


async def _start_and_finish_replay(
    config: ServiceConfig, build: Callable[[ServiceConfig], _FakeStartupGateway]
) -> tuple[_FakeStartupGateway | None, int]:
    """Start the replay as the lifespan does, let its task end; return the gateway and thread."""
    gateway, task = await main_module._start_graph_replay_at_startup(  # pyright: ignore[reportPrivateUsage]
        config, build=build
    )
    if task is not None:
        await task
    return cast("_FakeStartupGateway | None", gateway), threading.get_ident()


def test_startup_replay_builds_nothing_when_state_postgres_is_not_configured() -> None:
    built: list[ServiceConfig] = []

    def build(config: ServiceConfig) -> _FakeStartupGateway:
        built.append(config)
        return _FakeStartupGateway()

    gateway, _ = asyncio.run(_start_and_finish_replay(_complete_config(), build))

    assert gateway is None
    assert built == []
    assert dependency_health.is_healthy(dependency_health.GRAPH_REPLAY)


def test_startup_replay_runs_off_the_event_loop_closes_the_gate_first_and_logs_the_outcome(
    read_lines: ReadLines,
) -> None:
    configure(log_path=resolve_default_log_path())
    fake = _FakeStartupGateway(
        StartupReplayReport(replayed=("a", "b"), resumed=("d",), gated=("c",))
    )

    gateway, loop_thread = asyncio.run(_start_and_finish_replay(_state_config(), lambda _c: fake))

    assert gateway is fake
    assert fake.calls == ["hold", "replay"]  # the hold comes before the replay starts
    assert fake.replay_threads != [loop_thread]
    assert dependency_health.is_healthy(dependency_health.GRAPH_REPLAY)
    (entry,) = _startup_replay_entries(read_lines)
    assert entry["outcome"] == "warning"
    assert (entry["replayed_graphs"], entry["resumed_graphs"], entry["gated_graphs"]) == (2, 1, 1)


def test_graph_replay_is_unhealthy_from_the_start_until_the_replay_task_ends() -> None:
    configure(log_path=resolve_default_log_path())
    fake = _FakeStartupGateway()

    async def run() -> tuple[bool, bool]:
        _, task = await main_module._start_graph_replay_at_startup(  # pyright: ignore[reportPrivateUsage]
            _state_config(), build=lambda _c: fake
        )
        assert task is not None
        before = dependency_health.is_healthy(dependency_health.GRAPH_REPLAY)
        await task
        return before, dependency_health.is_healthy(dependency_health.GRAPH_REPLAY)

    assert asyncio.run(run()) == (False, True)


def test_startup_replay_that_fails_keeps_graph_replay_unhealthy_and_logs_the_class_only(
    read_lines: ReadLines,
) -> None:
    configure(log_path=resolve_default_log_path())
    fake = _FakeStartupGateway(failure=RuntimeError("secret-host.internal exploded"))

    gateway, _ = asyncio.run(_start_and_finish_replay(_state_config(), lambda _c: fake))

    assert gateway is fake  # still the object that gates writes
    assert not dependency_health.is_healthy(dependency_health.GRAPH_REPLAY)
    (entry,) = _startup_replay_entries(read_lines)
    assert entry["outcome"] == "failure"
    assert entry["reason"] == "RuntimeError"
    assert "secret-host" not in json.dumps(entry)


def test_work_after_the_replay_runs_once_off_the_event_loop_after_a_replay_that_ended() -> None:
    configure(log_path=resolve_default_log_path())
    threads: list[int] = []

    async def run() -> int:
        await main_module._run_startup_replay(  # pyright: ignore[reportPrivateUsage]
            _FakeStartupGateway(), after_replay=lambda: threads.append(threading.get_ident())
        )
        return threading.get_ident()

    loop_thread = asyncio.run(run())

    assert len(threads) == 1
    assert threads != [loop_thread]


def test_work_after_the_replay_does_not_run_when_the_replay_failed() -> None:
    configure(log_path=resolve_default_log_path())
    ran: list[bool] = []

    asyncio.run(
        main_module._run_startup_replay(  # pyright: ignore[reportPrivateUsage]
            _FakeStartupGateway(failure=RuntimeError("down")), after_replay=lambda: ran.append(True)
        )
    )

    assert ran == []


def test_startup_replay_whose_gateway_cannot_be_built_does_not_block_startup(
    read_lines: ReadLines,
) -> None:
    configure(log_path=resolve_default_log_path())

    def build(_config: ServiceConfig) -> _FakeStartupGateway:
        message = "secret-host.internal"
        raise OSError(message)

    gateway, _ = asyncio.run(_start_and_finish_replay(_state_config(), build))

    assert gateway is None
    assert dependency_health.is_healthy(dependency_health.GRAPH_REPLAY)
    (entry,) = _startup_replay_entries(read_lines)
    assert (entry["outcome"], entry["reason"]) == ("failure", "OSError")


def test_lifespan_replays_the_graph_log_in_the_background_and_stops_it_before_the_reconciler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeStartupGateway()

    def skip_state_migrations(_config: ServiceConfig) -> None:
        """Stand-in for the migration step, which needs a real Postgres."""

    def build_fake(_config: ServiceConfig) -> _FakeStartupGateway:
        return fake

    # detroit-exception: the migration step needs a real Postgres; replay IS the spec
    monkeypatch.setattr(main_module, "_apply_state_migrations_at_startup", skip_state_migrations)
    # detroit-exception: the ingestion-run startup check needs the same real Postgres
    monkeypatch.setattr(
        main_module, "_reconcile_interrupted_ingestion_runs_at_startup", skip_state_migrations
    )
    # detroit-exception: composition-root builder seam handing the lifespan a fake gateway
    monkeypatch.setattr(main_module, "build_default_graph_write_gateway", build_fake)
    app = create_app(_state_config())

    with TestClient(app):
        assert app.state.graph_write_gateway is fake
        assert fake.calls[0] == "hold"
        assert fake.stop_timeouts == []
        # The replay runs on a worker thread; leave the client only once it has started so the
        # recorded order is deterministic on a slow runner.
        assert fake.replay_started.wait(timeout=_REPLAY_START_TIMEOUT_SECONDS), (
            "the startup replay never started"
        )

    assert fake.calls[-2:] == ["stop_replay", "stop_reconciler"]
    assert len(fake.stop_timeouts) == 1
    assert 14.0 < fake.stop_timeouts[0] <= 15.0


@dataclasses.dataclass
class _StoreEnvironment:
    """Stand-in for the production environment: hands out one ingestion-run store."""

    store: InMemoryIngestionRunStore

    def ingestion_run_store(self, _config: ServiceConfig) -> InMemoryIngestionRunStore:
        return self.store


def test_lifespan_reconciles_interrupted_runs_after_the_migrations_and_before_serving(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The startup check runs once, right after the state migrations."""
    calls: list[str] = []

    def record_migrations(_config: ServiceConfig) -> None:
        calls.append("migrations")

    def record_reconcile(_config: ServiceConfig) -> None:
        calls.append("reconcile")

    # detroit-exception: the migration step needs a real Postgres; the order IS the spec
    monkeypatch.setattr(main_module, "_apply_state_migrations_at_startup", record_migrations)
    # detroit-exception: the reconcile step is covered against the store in its own tests
    monkeypatch.setattr(
        main_module, "_reconcile_interrupted_ingestion_runs_at_startup", record_reconcile
    )

    def build_fake(_config: ServiceConfig) -> _FakeStartupGateway:
        return _FakeStartupGateway()

    # detroit-exception: composition-root builder seam handing the lifespan a fake gateway
    monkeypatch.setattr(main_module, "build_default_graph_write_gateway", build_fake)

    with TestClient(create_app(_state_config())):
        assert calls == ["migrations", "reconcile"]


def test_startup_reconcile_fails_every_running_run_through_the_production_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = InMemoryIngestionRunStore()
    run_id = str(uuid.uuid4())
    store.create_run(run_id=run_id, celex="32024R2847", short_name="cra", actor=("s", "i"))
    # detroit-exception: the production environment opens Postgres; the store fake has its CAS
    monkeypatch.setattr(
        main_module, "build_production_environment", lambda: _StoreEnvironment(store)
    )

    main_module._reconcile_interrupted_ingestion_runs_at_startup(_state_config())  # pyright: ignore[reportPrivateUsage]

    assert store.rows[run_id].status == "failed"


def test_startup_reconcile_is_skipped_without_a_state_postgres_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def must_not_build() -> _StoreEnvironment:
        message = "no store may be built without a PS state Postgres host"
        raise AssertionError(message)

    # detroit-exception: proves no connection is attempted when Postgres is unconfigured
    monkeypatch.setattr(main_module, "build_production_environment", must_not_build)

    main_module._reconcile_interrupted_ingestion_runs_at_startup(  # pyright: ignore[reportPrivateUsage]
        _complete_config(state_postgres_host=None)
    )


def test_a_store_that_cannot_be_built_is_logged_by_class_and_startup_goes_on(
    monkeypatch: pytest.MonkeyPatch, read_lines: ReadLines
) -> None:

    def broken() -> _StoreEnvironment:
        message = "secret-host.internal"
        raise OSError(message)

    # detroit-exception: the production environment opens Postgres; this proves the fallback
    monkeypatch.setattr(main_module, "build_production_environment", broken)
    configure()

    main_module._reconcile_interrupted_ingestion_runs_at_startup(_state_config())  # pyright: ignore[reportPrivateUsage]

    reset_for_tests()  # drain the emitter's queue and join its writer thread before reading
    entries = [
        line
        for line in read_lines(resolve_default_log_path())
        if line.get("action") == "startup_reconcile"
    ]
    assert [(e["component"], e["outcome"], e["reason"]) for e in entries] == [
        ("entrypoint", "failed", "OSError")
    ]
    assert "secret-host" not in json.dumps(entries)


class _BlockedReplay:
    """A real gateway over the approved boundary fakes whose startup replay blocks on an event.

    The log holds one group for a graph FalkorDB has lost, so `startup_replay` must rebuild it;
    the in-memory log store calls `on_paged_read` while reading the first page, which is where
    the replay waits (on its worker thread) until the test lets it go.
    """

    def __init__(self) -> None:
        self.rig = GatewayRig()
        self.rig.gateway.submit_group(
            MutationGroup(
                graph="compliance",
                audit_event_id="3f2b8c1e-5d4a-4b7e-9a61-0c2d7e8f9a10",
                primitives=(UpsertNode(label="Capability", id="cap-1", properties={}),),
            )
        )
        self.rig.graphs.open("compliance").flush()
        self.gateway = self.rig.restart()
        self.reached = threading.Event()
        self.release = threading.Event()
        self.rig.store.on_paged_read = self._block

    def _block(self) -> None:
        self.reached.set()
        self.release.wait(timeout=10)

    def build(self, _config: ServiceConfig) -> GraphWriteGateway:
        return self.gateway


def _app_replaying(monkeypatch: pytest.MonkeyPatch, blocked: _BlockedReplay) -> FastAPI:
    def skip_state_migrations(_config: ServiceConfig) -> None:
        """Stand-in for the migration step, which needs a real Postgres."""

    # detroit-exception: the migration step needs a real Postgres; replay IS the spec
    monkeypatch.setattr(main_module, "_apply_state_migrations_at_startup", skip_state_migrations)
    # detroit-exception: the ingestion-run startup check needs the same real Postgres
    monkeypatch.setattr(
        main_module, "_reconcile_interrupted_ingestion_runs_at_startup", skip_state_migrations
    )
    # detroit-exception: composition-root builder seam handing the lifespan the real gateway
    # over the approved boundary fakes
    monkeypatch.setattr(main_module, "build_default_graph_write_gateway", blocked.build)
    return create_app(_state_config())


def _await_ready(client: TestClient) -> int:
    """Poll `/readyz` until it answers 200 (the replay ended) or give up after a few seconds."""
    code = client.get("/readyz").status_code
    for _ in range(100):
        if code == 200:
            break
        time.sleep(0.05)
        code = client.get("/readyz").status_code
    return code


def test_ready_reports_not_ready_while_startup_replay_runs_then_ready_when_it_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    blocked = _BlockedReplay()
    app = _app_replaying(monkeypatch, blocked)

    with TestClient(app) as client:
        assert blocked.reached.wait(timeout=5), "the startup replay never started"
        during = _readiness_detail(client)
        blocked.release.set()
        status_after = _await_ready(client)
        after = _readiness_detail(client)

    assert during.status_code == 503
    assert during.json()["status"] == "not_ready"
    assert dependency_health.GRAPH_REPLAY in during.json()["unhealthy_dependencies"]
    assert status_after == 200
    assert after.json() == {"status": "ready", "unhealthy_dependencies": [], "gated_graphs": []}
    assert blocked.rig.graphs.open("compliance").nodes  # the lost graph was rebuilt


def test_ready_does_not_self_heal_to_ready_while_replay_is_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # FalkorDB and PS state Postgres probe healthy (autouse stubs): only the replay holds `/readyz`.
    blocked = _BlockedReplay()
    app = _app_replaying(monkeypatch, blocked)

    with TestClient(app) as client:
        assert blocked.reached.wait(timeout=5)
        statuses = [client.get("/readyz").status_code for _ in range(5)]
        blocked.release.set()
        _await_ready(client)

    assert statuses == [503] * 5


def test_readyz_is_answered_by_its_own_handler_not_the_replay_gate_while_replay_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """While the replay runs, `/readyz` gives its own 503, which has no `Retry-After`.

    Only the replay gate sets `Retry-After`, so a gated path carries it and `/readyz` must not.
    """
    blocked = _BlockedReplay()
    app = _app_replaying(monkeypatch, blocked)

    with TestClient(app) as client:
        assert blocked.reached.wait(timeout=5), "the startup replay never started"
        readyz = client.get("/readyz")
        gated = client.get("/no-such-path")
        blocked.release.set()
        _await_ready(client)

    assert gated.status_code == 503
    assert gated.headers.get("retry-after") is not None
    assert readyz.status_code == 503
    assert readyz.json() == {"status": "not_ready"}
    assert readyz.headers.get("retry-after") is None


def test_lifespan_does_not_block_startup_on_replay(monkeypatch: pytest.MonkeyPatch) -> None:
    blocked = _BlockedReplay()
    app = _app_replaying(monkeypatch, blocked)

    with TestClient(app) as client:  # entering returned although the replay is still blocked
        assert blocked.reached.wait(timeout=5)
        assert not blocked.release.is_set()
        assert client.get("/livez").status_code == 200  # liveness never waits for the replay
        blocked.release.set()


def test_lifespan_without_state_postgres_has_no_graph_gateway() -> None:
    app = create_app(_complete_config())

    with TestClient(app):
        assert app.state.graph_write_gateway is None


class _GatedGraphsReplay:
    """A real gateway over the boundary fakes with two lost graphs, replayed one after the other.

    `startup_replay` goes through the graphs in name order; the replay of the nth graph waits in
    its first paged read until `release(n)`, so a test can look at the service between the two.
    """

    GRAPHS = ("compliance", "policy_system")

    def __init__(
        self,
        settings: GatewaySettings | None = None,
        *,
        block_first_read_only: bool = False,
        mismatched_checkpoint_of: str | None = None,
    ) -> None:
        self._block_first_read_only = block_first_read_only
        self.rig = GatewayRig(settings=settings)
        for graph in self.GRAPHS:
            self.rig.gateway.submit_group(
                self.group(graph, "cap-1", checkpoint=graph == mismatched_checkpoint_of)
            )
            if graph == mismatched_checkpoint_of:
                self.rig.store.checkpoints[(graph, 1)] = DigestCheckpoint(
                    graph=graph, position=1, canonical_digest="sha256:" + "00" * 32
                )
            self.rig.graphs.open(graph).flush()
        self.gateway = self.rig.restart()
        self._reads = 0
        self._reached = [threading.Event() for _ in self.GRAPHS]
        self._released = [threading.Event() for _ in self.GRAPHS]
        self.rig.store.on_paged_read = self._block

    @staticmethod
    def group(graph: str, node_id: str, *, checkpoint: bool = False) -> MutationGroup:
        return MutationGroup(
            graph=graph,
            checkpoint_requested=checkpoint,
            audit_event_id="3f2b8c1e-5d4a-4b7e-9a61-0c2d7e8f9a10",
            primitives=(UpsertNode(label="Capability", id=node_id, properties={}),),
        )

    def _block(self) -> None:
        index = min(self._reads, len(self.GRAPHS) - 1)
        self._reads += 1
        if self._block_first_read_only and index > 0:
            return
        self._reached[index].set()
        self._released[index].wait(timeout=10)

    def reached(self, index: int) -> bool:
        return self._reached[index].wait(timeout=5)

    def release(self, index: int) -> None:
        self._released[index].set()

    def release_all(self) -> None:
        for index in range(len(self.GRAPHS)):
            self.release(index)

    def build(self, _config: ServiceConfig) -> GraphWriteGateway:
        return self.gateway


def _app_replaying_graphs(monkeypatch: pytest.MonkeyPatch, replay: _GatedGraphsReplay) -> FastAPI:
    def skip_state_migrations(_config: ServiceConfig) -> None:
        """Stand-in for the migration step, which needs a real Postgres."""

    # detroit-exception: the migration step needs a real Postgres; replay IS the spec
    monkeypatch.setattr(main_module, "_apply_state_migrations_at_startup", skip_state_migrations)
    # detroit-exception: the ingestion-run startup check needs the same real Postgres
    monkeypatch.setattr(
        main_module, "_reconcile_interrupted_ingestion_runs_at_startup", skip_state_migrations
    )
    # detroit-exception: composition-root builder seam handing the lifespan the real gateway
    # over the approved boundary fakes
    monkeypatch.setattr(main_module, "build_default_graph_write_gateway", replay.build)
    return create_app(_state_config())


def test_no_graph_accepts_writes_before_its_replay_completes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    replay = _GatedGraphsReplay()
    app = _app_replaying_graphs(monkeypatch, replay)
    first, second = _GatedGraphsReplay.GRAPHS

    with TestClient(app) as client:
        gateway = cast("GraphWriteGateway", app.state.graph_write_gateway)
        assert replay.reached(0), "the startup replay never started"
        for graph in (first, second):
            with pytest.raises(GraphReplayGatedError):
                gateway.submit_group(replay.group(graph, "cap-2"))
        replay.release(0)
        assert replay.reached(1), "the second graph never started its replay"
        gateway.submit_group(replay.group(first, "cap-2"))  # the first graph is open now
        with pytest.raises(GraphReplayGatedError):
            gateway.submit_group(replay.group(second, "cap-2"))  # the second is still closed
        during = client.get("/readyz").status_code
        replay.release(1)
        status_after = _await_ready(client)

    assert during == 503
    assert status_after == 200


def test_shutdown_stops_the_replay_between_pages_and_the_reconciler(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    replay = _GatedGraphsReplay(
        settings=GatewaySettings(replay_page_size=1), block_first_read_only=True
    )
    replay.rig.gateway.submit_group(replay.group(_GatedGraphsReplay.GRAPHS[0], "cap-2"))
    replay.rig.graphs.open(_GatedGraphsReplay.GRAPHS[0]).flush()
    app = _app_replaying_graphs(monkeypatch, replay)
    graph = replay.rig.graphs.open(_GatedGraphsReplay.GRAPHS[0])
    release_when_stopping = threading.Timer(0.3, lambda: replay.release(0))

    with TestClient(app):
        assert replay.reached(0)
        release_when_stopping.start()  # the replay is let go once the shutdown asked it to stop
    release_when_stopping.join()

    state = read_replay_state(graph)
    assert state is not None  # stopped on a page boundary, the progress record is kept
    assert state.state == "in_progress"
    assert state.position < 2  # the second entry of the log was not applied
    assert not replay.gateway.is_reconciling
    assert dependency_health.is_healthy(dependency_health.GRAPH_REPLAY) is False


_FAST_RETRY = GatewaySettings(
    initial_backoff_seconds=0.001, startup_replay_max_backoff_seconds=0.01
)
_OUTAGE = redis.exceptions.ConnectionError("falkordb is down")


def test_infrastructure_error_during_startup_replay_holds_not_ready_and_retries(
    monkeypatch: pytest.MonkeyPatch, read_lines: ReadLines
) -> None:
    replay = _GatedGraphsReplay(settings=_FAST_RETRY)
    replay.release_all()
    graph = replay.rig.graphs.open(_GatedGraphsReplay.GRAPHS[0])
    graph.fail_on_read(_OUTAGE)  # FalkorDB is unreachable at startup, and stays so for a while
    app = _app_replaying_graphs(monkeypatch, replay)

    with TestClient(app) as client:
        deadline = time.monotonic() + 5
        while not _retry_entries(read_lines) and time.monotonic() < deadline:
            time.sleep(0.01)
        during = [_readiness_detail(client) for _ in range(3)]
        graph.heal()
        status_after = _await_ready(client)

    assert [response.status_code for response in during] == [503] * 3
    assert dependency_health.GRAPH_REPLAY in during[0].json()["unhealthy_dependencies"]
    assert _retry_entries(read_lines)
    assert status_after == 200
    assert graph.nodes  # the graph was rebuilt once FalkorDB answered again


def _retry_entries(read_lines: ReadLines) -> list[dict[str, object]]:
    reset_for_tests()  # drain the emitter's queue and join its writer thread before reading
    configure(log_path=resolve_default_log_path())
    return [
        line
        for line in read_lines(resolve_default_log_path())
        if line.get("action") == "startup_replay" and line.get("outcome") == "retry"
    ]


def test_unexpected_replay_exception_keeps_not_ready_and_logs_the_class_only(
    read_lines: ReadLines,
) -> None:
    configure(log_path=resolve_default_log_path())
    fake = _FakeStartupGateway(failure=ValueError("secret-host.internal exploded"))

    asyncio.run(_start_and_finish_replay(_state_config(), lambda _c: fake))

    assert not dependency_health.is_healthy(dependency_health.GRAPH_REPLAY)
    assert fake.calls.count("replay") == 1  # a bug is not retried
    (entry,) = _startup_replay_entries(read_lines)
    assert (entry["outcome"], entry["reason"]) == ("failure", "ValueError")
    assert "secret-host" not in json.dumps(entry)


def test_a_graph_that_fails_replay_stays_gated_while_ready_goes_green_for_the_rest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    replay = _GatedGraphsReplay(mismatched_checkpoint_of=_GatedGraphsReplay.GRAPHS[0])
    replay.release_all()
    app = _app_replaying_graphs(monkeypatch, replay)
    failed, healthy = _GatedGraphsReplay.GRAPHS

    with TestClient(app) as client:
        status = _await_ready(client)
        gateway = cast("GraphWriteGateway", app.state.graph_write_gateway)
        with pytest.raises(GraphReplayGatedError):
            gateway.submit_group(replay.group(failed, "cap-2"))
        gateway.submit_group(replay.group(healthy, "cap-2"))  # the other graph is unaffected

    assert status == 200


def test_ready_lists_a_graph_that_failed_verification_in_gated_graphs_with_status_200(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    replay = _GatedGraphsReplay(mismatched_checkpoint_of=_GatedGraphsReplay.GRAPHS[1])
    replay.release_all()
    app = _app_replaying_graphs(monkeypatch, replay)

    with TestClient(app) as client:
        _await_ready(client)
        response = _readiness_detail(client)

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "unhealthy_dependencies": [],
        "gated_graphs": [_GatedGraphsReplay.GRAPHS[1]],
    }


def test_ready_gated_graphs_is_empty_when_all_graphs_are_healthy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    replay = _GatedGraphsReplay()
    replay.release_all()
    app = _app_replaying_graphs(monkeypatch, replay)

    with TestClient(app) as client:
        _await_ready(client)
        body = _readiness_detail(client).json()

    assert body["gated_graphs"] == []


def test_ready_gated_graphs_is_present_while_replay_is_running_and_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    replay = _GatedGraphsReplay()
    app = _app_replaying_graphs(monkeypatch, replay)

    with TestClient(app) as client:
        assert replay.reached(0)
        body = _readiness_detail(client).json()
        replay.release_all()
        _await_ready(client)

    assert body["gated_graphs"] == []  # waiting for the replay is graph_replay, not a failure


def test_ready_gated_graphs_is_empty_without_a_graph_gateway() -> None:
    app = create_app(_complete_config())

    with TestClient(app) as client:
        body = _readiness_detail(client).json()

    assert body["gated_graphs"] == []


# The read gate: while `graph_replay` is unhealthy no request that could read a
# half-rebuilt graph is served. Only liveness, readiness and the OAuth metadata are exempt.

_REPLAY_GATE_BODY = error_body(
    code="service_not_ready",
    message="PS Service is starting and not ready yet; retry after the Retry-After interval.",
    run_id=None,
)


def _hold_replay() -> None:
    dependency_health.mark_unhealthy(
        dependency_health.GRAPH_REPLAY, error=RuntimeError("the startup replay is running")
    )


def test_rest_route_returns_503_while_graph_replay_is_unhealthy() -> None:
    app = create_app(_complete_config())
    _hold_replay()

    with TestClient(app) as client:
        response = client.get("/catalog")

    assert response.status_code == 503
    assert response.json() == _REPLAY_GATE_BODY
    assert response.headers["retry-after"] == "5"


def test_mcp_path_returns_503_while_graph_replay_is_unhealthy() -> None:
    app = create_app(_complete_config())
    _hold_replay()

    with TestClient(app) as client:
        response = client.post(f"{MCP_HTTP_MOUNT_PATH}/", json={})

    assert response.status_code == 503
    assert response.json() == _REPLAY_GATE_BODY


def test_livez_readyz_status_well_known_and_the_enrolment_done_page_are_not_gated() -> None:
    app = create_app(_complete_config())
    _hold_replay()

    with TestClient(app) as client:
        livez = client.get("/livez")
        done_page = client.get("/enrolled")
        statuses = {
            path: client.get(path).status_code
            for path in ("/readyz", "/status", "/.well-known/oauth-protected-resource")
        }

    assert livez.status_code == 200
    assert livez.json() == {"status": "alive"}
    assert statuses["/readyz"] == 503  # /readyz's own answer, with its own body
    assert statuses["/status"] == 200
    assert statuses["/.well-known/oauth-protected-resource"] != 503
    assert done_page.status_code == 200
    assert "ps-cli auth login" in done_page.text


def test_requests_reach_the_app_again_when_graph_replay_is_healthy() -> None:
    app = create_app(_complete_config())
    _hold_replay()

    with TestClient(app) as client:
        gated = client.get("/catalog")
        dependency_health.mark_healthy(dependency_health.GRAPH_REPLAY)
        open_again = client.get("/catalog")

    assert gated.json() == _REPLAY_GATE_BODY
    assert open_again.json() != _REPLAY_GATE_BODY  # auth answers (401), never the gate


def test_gate_is_inactive_when_no_replay_was_started() -> None:
    app = create_app(_complete_config())

    with TestClient(app) as client:
        response = client.get("/catalog")

    assert response.json() != _REPLAY_GATE_BODY


def test_gate_does_not_touch_non_http_scopes() -> None:
    # A lifespan scope passes through the gate while graph_replay is unhealthy: startup and
    # shutdown of the app (this `with`) work, and so does a request after it.
    app = create_app(_complete_config())
    _hold_replay()

    with TestClient(app) as client:
        assert client.get("/livez").status_code == 200


class _BlockingGraph:
    """A real FalkorDB graph handle whose first query waits until the test lets it go."""

    def __init__(
        self, inner: GraphHandle, reached: threading.Event, release: threading.Event
    ) -> None:
        self._inner = inner
        self._reached = reached
        self._release = release

    def query(self, q: str, params: dict[str, object] | None = None) -> GraphQueryResult:
        self._reached.set()
        self._release.wait(timeout=60)
        return self._inner.query(q, params)


@pytest.mark.falkordb_live
@pytest.mark.postgres_live
def test_service_ready_flow_against_real_stores(
    monkeypatch: pytest.MonkeyPatch, provisioned: Provisioned
) -> None:
    """A wiped FalkorDB is rebuilt from the real log while `/readyz` and the routes say not ready.

    The log is the real `PsycopgGraphLogStore` (provisioned `ps_state` role), the graph a real
    FalkorDB graph. The group is logged with a checkpoint, the graph is deleted, and the service
    starts: its startup replay (held on its first graph query) keeps `/readyz` and every route
    other than `/livez` at 503 until it ends; the rebuilt graph then matches the checkpoint.
    """
    provision_graph_log(provisioned)
    config = _config_for_cluster(provisioned)
    host, port = falkordb_endpoint()
    db = connect_falkordb(host=host, port=port, **FALKORDB_TEST_TIMEOUTS)
    name = f"ready_flow_{uuid.uuid4().hex[:10]}"
    store = PsycopgGraphLogStore(config)
    audit_event_id = committed_audit_event(provisioned)
    reached, release = threading.Event(), threading.Event()

    def build(_config: ServiceConfig) -> GraphWriteGateway:
        return GraphWriteGateway(
            log_store=store,
            graph_opener=lambda graph: cast(
                "GraphHandle", _BlockingGraph(select_graph(db, graph), reached, release)
            ),
        )

    writer = GraphWriteGateway(log_store=store, graph_opener=lambda g: select_graph(db, g))
    writer.submit_group(
        MutationGroup(
            graph=name,
            audit_event_id=audit_event_id,
            primitives=(
                UpsertNode(label="Capability", id="cap-1", properties={"weight": 0.1}),
                UpsertNode(label="Capability", id="cap-2", embedding=(0.1, -0.0, 1 / 3)),
            ),
            checkpoint_requested=True,
        )
    )
    checkpoint = store.read_digest_checkpoint(name, 2)
    assert checkpoint is not None
    db.select_graph(name).delete()  # FalkorDB lost the graph; the applied marker still says 2
    # detroit-exception: composition-root builder seam handing the lifespan a gateway over the
    # real stores, held on its first graph query so the test can look at the service meanwhile
    monkeypatch.setattr(main_module, "build_default_graph_write_gateway", build)

    try:
        with TestClient(create_app(config)) as client:
            assert reached.wait(timeout=30), "the startup replay never queried the graph"
            during = _readiness_detail(client)
            gated_route = client.get("/catalog")
            alive = client.get("/livez")
            release.set()
            status_after = _await_ready(client)
            after = _readiness_detail(client)
        rebuilt = canonical_digest(select_graph(db, name))
    finally:
        release.set()
        if name in set(db.list_graphs()):
            db.select_graph(name).delete()

    assert during.status_code == 503
    assert dependency_health.GRAPH_REPLAY in during.json()["unhealthy_dependencies"]
    assert gated_route.status_code == 503
    assert alive.status_code == 200
    assert status_after == 200
    assert after.json() == {"status": "ready", "unhealthy_dependencies": [], "gated_graphs": []}
    assert rebuilt == checkpoint.canonical_digest


# -- the drift monitor ---------------------------------------------------


class _FakeDriftGateway(_FakeStartupGateway):
    """A startup-replayable gateway that also offers the periodic drift check."""

    def __init__(
        self, result: StartupReplayReport | None = None, failure: Exception | None = None
    ) -> None:
        super().__init__(result, failure)
        self.intervals: list[float] = []
        self.drift_stop_timeouts: list[float] = []

    def start_drift_monitor(self, interval_seconds: float) -> bool:
        self.calls.append("start_drift_monitor")
        self.intervals.append(interval_seconds)
        return True

    def stop_drift_monitor(self, timeout: float) -> bool:
        self.calls.append("stop_drift_monitor")
        self.drift_stop_timeouts.append(timeout)
        return True


def _app_with_gateway(
    monkeypatch: pytest.MonkeyPatch, gateway: object, **config: object
) -> FastAPI:
    def skip_state_migrations(_config: ServiceConfig) -> None:
        """Stand-in for the migration step, which needs a real Postgres."""

    # detroit-exception: the migration step needs a real Postgres; replay IS the spec
    monkeypatch.setattr(main_module, "_apply_state_migrations_at_startup", skip_state_migrations)
    # detroit-exception: the ingestion-run startup check needs the same real Postgres
    monkeypatch.setattr(
        main_module, "_reconcile_interrupted_ingestion_runs_at_startup", skip_state_migrations
    )

    def build(_config: ServiceConfig) -> object:
        return gateway

    # detroit-exception: composition-root builder seam handing the lifespan a fake gateway
    monkeypatch.setattr(main_module, "build_default_graph_write_gateway", build)
    return create_app(_state_config(**config))


def _wait_for_call(gateway: _FakeStartupGateway, call: str) -> None:
    deadline = time.monotonic() + _REPLAY_START_TIMEOUT_SECONDS
    while call not in gateway.calls and time.monotonic() < deadline:
        time.sleep(0.01)
    assert call in gateway.calls, f"{call} never happened: {gateway.calls}"


def test_the_drift_monitor_starts_after_the_startup_replay_ends_and_stops_before_the_replay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeDriftGateway()
    app = _app_with_gateway(monkeypatch, fake, graph_drift_check_interval_seconds=120)

    with TestClient(app):
        _wait_for_call(fake, "start_drift_monitor")
        assert fake.calls[:3] == ["hold", "replay", "start_drift_monitor"]
        assert fake.drift_stop_timeouts == []

    assert fake.intervals == [120]
    assert fake.calls[-3:] == ["stop_drift_monitor", "stop_replay", "stop_reconciler"]
    assert len(fake.drift_stop_timeouts) == 1
    assert 14.0 < fake.drift_stop_timeouts[0] <= 15.0


# -- the shutdown stop budget --------------------------------------------


class _FakeClock:
    """A monotonic clock that moves only when a stop says it took time."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _TimedStopGateway(_FakeDriftGateway):
    """A drift-checked gateway whose stops take a set time on a clock, or raise."""

    def __init__(
        self,
        advance: Callable[[float], None],
        *,
        drift_takes: float = 0.0,
        replay_takes: float = 0.0,
        raises_in: str | None = None,
    ) -> None:
        super().__init__()
        self.advance = advance
        self.drift_takes = drift_takes
        self.replay_takes = replay_takes
        self.raises_in = raises_in

    def _maybe_raise(self, stop: str) -> None:
        if self.raises_in == stop:
            message = "cannot reach secret-host.internal:6379"
            raise RuntimeError(message)

    def stop_drift_monitor(self, timeout: float) -> bool:
        super().stop_drift_monitor(timeout)
        self.advance(self.drift_takes)
        self._maybe_raise("drift")
        return True

    def stop_replay(self) -> None:
        super().stop_replay()
        self.advance(self.replay_takes)
        self._maybe_raise("replay")

    def stop_reconciler(self, timeout: float) -> bool:
        super().stop_reconciler(timeout)
        self._maybe_raise("reconciler")
        return True


class _HangingStopGateway(_FakeDriftGateway):
    """A drift-checked gateway whose drift and reconciler stops ignore their timeout and block."""

    def __init__(self) -> None:
        super().__init__()
        self.release = threading.Event()

    def stop_drift_monitor(self, timeout: float) -> bool:
        super().stop_drift_monitor(timeout)
        self.release.wait(30.0)
        return False

    def stop_reconciler(self, timeout: float) -> bool:
        super().stop_reconciler(timeout)
        self.release.wait(30.0)
        return False


async def _never_ending_replay() -> None:
    await asyncio.Event().wait()


def _shut_down(
    gateway: _FakeStartupGateway,
    *,
    budget_seconds: float,
    replay_ends: bool,
    clock: Callable[[], float] = time.monotonic,
) -> float:
    """Run the lifespan's gateway shutdown against `gateway`; return the real seconds it took."""

    async def run() -> float:
        task = asyncio.create_task(asyncio.sleep(0) if replay_ends else _never_ending_replay())
        if replay_ends:
            await task
        started = time.monotonic()
        try:
            await main_module._shutdown_graph_gateway(  # pyright: ignore[reportPrivateUsage]
                gateway, task, budget_seconds=budget_seconds, clock=clock
            )
            return time.monotonic() - started
        finally:
            task.cancel()

    return asyncio.run(run())


def _shutdown_warnings(read_lines: ReadLines) -> list[dict[str, object]]:
    return [e for e in _startup_replay_entries(read_lines) if e["outcome"] == "warning"]


def test_shutdown_stops_drift_then_replay_then_reconciler_each_with_the_budget_left(
    read_lines: ReadLines,
) -> None:
    configure(log_path=resolve_default_log_path())
    clock = _FakeClock()
    gateway = _TimedStopGateway(clock.advance, drift_takes=14.5, replay_takes=0.25)

    _shut_down(gateway, budget_seconds=15, replay_ends=False, clock=clock)

    _wait_for_call(gateway, "stop_reconciler")
    assert gateway.calls[-3:] == ["stop_drift_monitor", "stop_replay", "stop_reconciler"]
    assert gateway.drift_stop_timeouts == [15.0]
    assert gateway.stop_timeouts == [0.25]  # the replay's own stop time is charged to the deadline
    warnings = [(e["reason"], e["timeout_seconds"]) for e in _shutdown_warnings(read_lines)]
    assert warnings == [("replay_not_stopped", 0.5)]


def test_the_replay_wait_is_bounded_by_the_budget_the_drift_stop_left(
    read_lines: ReadLines,
) -> None:
    configure(log_path=resolve_default_log_path())
    skew = [0.0]

    def skewed_clock() -> float:
        return time.monotonic() + skew[0]

    def advance(seconds: float) -> None:
        skew[0] += seconds

    gateway = _TimedStopGateway(advance, drift_takes=14.0)

    elapsed = _shut_down(gateway, budget_seconds=15, replay_ends=False, clock=skewed_clock)

    # The replay waited its real share (about 1 s), not 0 and not a fixed cap of its own.
    assert 0.7 <= elapsed < 2.5
    _wait_for_call(gateway, "stop_reconciler")
    assert gateway.stop_timeouts[0] < 0.3
    assert "replay_not_stopped" in [e["reason"] for e in _shutdown_warnings(read_lines)]


def test_stops_after_a_spent_budget_are_still_signalled_with_a_zero_wait(
    read_lines: ReadLines,
) -> None:
    configure(log_path=resolve_default_log_path())
    clock = _FakeClock()
    gateway = _TimedStopGateway(clock.advance, drift_takes=20.0)

    elapsed = _shut_down(gateway, budget_seconds=15, replay_ends=False, clock=clock)

    # A replay wait of the full 15 s budget, or any fixed cap of its own, would far exceed this.
    assert elapsed < 2.5
    _wait_for_call(gateway, "stop_reconciler")
    assert gateway.calls[-3:] == ["stop_drift_monitor", "stop_replay", "stop_reconciler"]
    assert gateway.stop_timeouts == [0.0]
    replay_warnings = [
        e for e in _shutdown_warnings(read_lines) if e["reason"] == "replay_not_stopped"
    ]
    assert [e["timeout_seconds"] for e in replay_warnings] == [0.0]


def test_shutdown_with_every_stop_hanging_returns_within_the_budget_and_warns(
    read_lines: ReadLines,
) -> None:
    configure(log_path=resolve_default_log_path())
    gateway = _HangingStopGateway()

    try:
        elapsed = _shut_down(gateway, budget_seconds=1, replay_ends=False)

        # The drift stop uses up the 1 s; replay and reconciler are signalled with 0 left. The
        # hanging stops block until released, so any finite bound proves shutdown did not wait.
        assert 0.95 <= elapsed < 2.5
        assert not gateway.release.is_set()
        _wait_for_call(gateway, "stop_reconciler")
        assert gateway.stop_timeouts == [0.0]
        reasons = {e["reason"] for e in _shutdown_warnings(read_lines)}
        assert {
            "drift_monitor_not_stopped",
            "replay_not_stopped",
            "reconciler_not_stopped",
        } <= reasons
    finally:
        gateway.release.set()


def _late_failing_stop(go: threading.Event, done: threading.Event) -> Callable[[float], bool]:
    """A stop that blocks until `go` is set, then raises; `done` is set once it has raised."""

    def stop(timeout: float) -> bool:
        del timeout
        go.wait(30.0)
        done.set()
        message = "cannot reach secret-host.internal:6379"
        raise RuntimeError(message)

    return stop


def _failure_entries_once_stops_end(read_lines: ReadLines) -> list[dict[str, object]]:
    """Join the shutdown stop threads, then return the startup-replay `failure` log entries."""
    for thread in threading.enumerate():
        if thread.name == "ps-service-shutdown-stop":
            thread.join(_REPLAY_START_TIMEOUT_SECONDS)
    return [e for e in _startup_replay_entries(read_lines) if e["outcome"] == "failure"]


def test_a_stop_that_raises_after_its_wait_expired_is_logged_by_class_only(
    read_lines: ReadLines, capsys: pytest.CaptureFixture[str]
) -> None:
    configure(log_path=resolve_default_log_path())
    go, done = threading.Event(), threading.Event()

    async def run() -> bool:
        stopped = await main_module._run_stop_within(  # pyright: ignore[reportPrivateUsage]
            _late_failing_stop(go, done), 0.05
        )
        go.set()
        assert await asyncio.to_thread(done.wait, 5.0)
        await asyncio.sleep(0.1)  # keeps the loop open while the late failure arrives
        return stopped

    try:
        assert asyncio.run(run()) is False
    finally:
        go.set()

    failures = _failure_entries_once_stops_end(read_lines)
    assert [e["reason"] for e in failures] == ["RuntimeError"]
    assert "secret-host" not in json.dumps(read_lines(resolve_default_log_path()))
    assert "secret-host" not in capsys.readouterr().err


def test_a_stop_that_raises_after_the_loop_closed_is_logged_by_class_only(
    read_lines: ReadLines, capsys: pytest.CaptureFixture[str]
) -> None:
    configure(log_path=resolve_default_log_path())
    go, done = threading.Event(), threading.Event()

    async def run() -> bool:
        return await main_module._run_stop_within(  # pyright: ignore[reportPrivateUsage]
            _late_failing_stop(go, done), 0.05
        )

    try:
        assert asyncio.run(run()) is False
    finally:
        go.set()

    assert done.wait(5.0)
    failures = _failure_entries_once_stops_end(read_lines)
    assert [e["reason"] for e in failures] == ["RuntimeError"]
    assert "secret-host" not in json.dumps(read_lines(resolve_default_log_path()))
    assert "secret-host" not in capsys.readouterr().err


def test_lifespan_stops_the_gateway_within_the_configured_stop_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeDriftGateway()
    app = _app_with_gateway(
        monkeypatch, fake, graph_drift_check_interval_seconds=120, shutdown_stop_budget_seconds=7
    )

    with TestClient(app):
        _wait_for_call(fake, "start_drift_monitor")

    assert fake.calls[-3:] == ["stop_drift_monitor", "stop_replay", "stop_reconciler"]
    assert 6.0 < fake.drift_stop_timeouts[0] <= 7.0
    assert 6.0 < fake.stop_timeouts[0] <= fake.drift_stop_timeouts[0]


@pytest.mark.parametrize("raises_in", ["drift", "replay"])
def test_a_failing_stop_is_logged_by_class_and_the_later_stops_get_the_budget_left(
    raises_in: str, read_lines: ReadLines, capsys: pytest.CaptureFixture[str]
) -> None:
    configure(log_path=resolve_default_log_path())
    clock = _FakeClock()
    gateway = _TimedStopGateway(
        clock.advance, drift_takes=4.0, replay_takes=3.0, raises_in=raises_in
    )

    _shut_down(gateway, budget_seconds=15, replay_ends=True, clock=clock)

    _wait_for_call(gateway, "stop_reconciler")
    assert gateway.calls[-3:] == ["stop_drift_monitor", "stop_replay", "stop_reconciler"]
    assert gateway.stop_timeouts == [8.0]
    entries = _startup_replay_entries(read_lines)
    failures = [e for e in entries if e["outcome"] == "failure"]
    assert [e["reason"] for e in failures] == ["RuntimeError"]
    all_lines = read_lines(resolve_default_log_path())
    assert "secret-host" not in json.dumps(all_lines)
    assert "secret-host" not in capsys.readouterr().err


def test_a_failing_reconciler_stop_is_logged_by_class_and_shutdown_goes_on(
    read_lines: ReadLines, capsys: pytest.CaptureFixture[str]
) -> None:
    configure(log_path=resolve_default_log_path())
    clock = _FakeClock()
    gateway = _TimedStopGateway(clock.advance, raises_in="reconciler")

    _shut_down(gateway, budget_seconds=15, replay_ends=True, clock=clock)

    entries = _startup_replay_entries(read_lines)
    assert [e["reason"] for e in entries if e["outcome"] == "failure"] == ["RuntimeError"]
    assert [e for e in entries if e["outcome"] == "warning"] == []
    all_lines = read_lines(resolve_default_log_path())
    assert "secret-host" not in json.dumps(all_lines)
    assert "secret-host" not in capsys.readouterr().err


def test_the_drift_monitor_is_not_started_when_the_startup_replay_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeDriftGateway(failure=RuntimeError("boom"))
    app = _app_with_gateway(monkeypatch, fake)

    with TestClient(app):
        assert fake.replay_started.wait(timeout=_REPLAY_START_TIMEOUT_SECONDS)

    assert fake.intervals == []
    assert "start_drift_monitor" not in fake.calls


def test_no_gateway_and_so_no_drift_monitor_without_a_state_postgres(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeDriftGateway()
    _app_with_gateway(monkeypatch, fake)  # installs the builder seam
    app = create_app(_complete_config())  # no `state_postgres_host`: nothing to replay or check

    with TestClient(app):
        assert app.state.graph_write_gateway is None

    assert fake.calls == []


def test_ready_and_app_state_are_identical_with_the_drift_monitor_on_and_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def observe(gateway: _FakeStartupGateway) -> tuple[dict[str, object], set[str]]:
        app = _app_with_gateway(monkeypatch, gateway)
        with TestClient(app) as client:
            assert _await_ready(client) == 200
            body = cast("dict[str, object]", _readiness_detail(client).json())
            return body, set(app.state._state)  # pyright: ignore[reportPrivateUsage]

    without_monitor = observe(_FakeStartupGateway())
    with_monitor = observe(_FakeDriftGateway())

    assert with_monitor == without_monitor
    assert with_monitor[0] == {"status": "ready", "unhealthy_dependencies": [], "gated_graphs": []}


def test_a_drift_check_that_cannot_reach_falkordb_leaves_ready_untouched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = GatewayRig()
    rig.gateway.submit_group(
        MutationGroup(
            graph="compliance",
            audit_event_id="3f2b8c1e-5d4a-4b7e-9a61-0c2d7e8f9a10",
            primitives=(UpsertNode(label="Capability", id="cap-1", properties={}),),
            checkpoint_requested=True,
        )
    )

    class _Down:
        def query(
            self, q: str, params: dict[str, object] | None = None, timeout: int | None = None
        ) -> object:
            del q, params, timeout
            raise redis.exceptions.ConnectionError("falkordb is down")

    gateway = GraphWriteGateway(
        log_store=rig.store,
        graph_opener=rig.graphs.open,
        read_graph_opener=lambda _name: _Down(),  # pyright: ignore[reportArgumentType]
        reconciler_wait=lambda _delay: True,
    )
    app = _app_with_gateway(monkeypatch, gateway)

    with TestClient(app) as client:
        assert _await_ready(client) == 200
        result = gateway.check_drift("compliance")  # a checkpoint exists, so the digest is read
        body = _readiness_detail(client).json()

    assert result.status == "failed"
    assert body == {"status": "ready", "unhealthy_dependencies": [], "gated_graphs": []}


# --- The client status endpoint -------------
# `/status` reads the recorded readiness and never probes; it always answers 200 and adds the
# dependency detail only for a caller whose bearer token verifies.


def _status_detail(client: TestClient) -> httpx.Response:
    """GET /status presenting the token the fake verifier accepts."""
    return client.get("/status", headers=_DETAIL_HEADERS)  # pyright: ignore[reportReturnType]  # httpx double-build in dep tree: httpx2._models.Response vs httpx._models.Response


def test_status_without_a_token_returns_status_and_version_only(app: FastAPI) -> None:
    with TestClient(app) as client:
        response = client.get("/status")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert response.json() == {"status": "ready", "version": installed_version("ps-service")}


def test_status_version_matches_the_installed_distribution(app: FastAPI) -> None:
    pyproject_path = Path(__file__).resolve().parents[1] / "pyproject.toml"
    with pyproject_path.open("rb") as handle:
        declared = tomllib.load(handle)["project"]["version"]

    response = TestClient(app).get("/status")

    assert response.json()["version"] == installed_version("ps-service") == declared


def test_status_with_a_rejected_token_is_anonymous_and_not_a_401(app: FastAPI) -> None:
    with TestClient(app) as client:
        response = client.get("/status", headers={"Authorization": "Bearer not-the-token"})

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "version": installed_version("ps-service")}


@pytest.mark.parametrize("header", ["Basic abc", "Bearer", "Bearer   ", _DETAIL_TOKEN])
def test_status_with_a_malformed_authorization_header_is_anonymous(
    header: str, app: FastAPI
) -> None:
    with TestClient(app) as client:
        response = client.get("/status", headers={"Authorization": header})

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "version": installed_version("ps-service")}


def test_status_under_the_local_test_bypass_is_anonymous() -> None:
    config = _complete_config(
        is_local_test_bypass_active=True, auth_issuer=None, auth_audience=None
    )
    app = create_app(config)

    with TestClient(app) as client:
        plain = client.get("/status")
        with_bearer = _status_detail(client)

    anonymous = {"status": "ready", "version": installed_version("ps-service")}
    assert (plain.status_code, with_bearer.status_code) == (200, 200)
    assert plain.json() == anonymous
    assert with_bearer.json() == anonymous


def test_status_with_a_verified_token_adds_unhealthy_dependencies_and_gated_graphs(
    app: FastAPI,
) -> None:
    with TestClient(app) as client:
        response = _status_detail(client)

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "version": installed_version("ps-service"),
        "unhealthy_dependencies": [],
        "gated_graphs": [],
    }


def test_status_detail_lists_every_unhealthy_ready_dependency_gating_or_not(
    app: FastAPI,
) -> None:
    with TestClient(app) as client:
        for name in (
            dependency_health.GRAPH_REPLAY,
            dependency_health.LLM_INTERFACE,
            dependency_health.FALKORDB,
            dependency_health.CELLAR_ELI,
            dependency_health.PASSKEY_SIGNING_POSTGRES,
            dependency_health.STATE_POSTGRES,
        ):
            dependency_health.mark_unhealthy(name, error=RuntimeError("secret-host-1234 down"))
        response = _status_detail(client)

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "not_ready"
    assert body["unhealthy_dependencies"] == [
        dependency_health.FALKORDB,
        dependency_health.LLM_INTERFACE,
        dependency_health.CELLAR_ELI,
        dependency_health.PASSKEY_SIGNING_POSTGRES,
        dependency_health.STATE_POSTGRES,
        dependency_health.GRAPH_REPLAY,
    ]
    assert "secret-host-1234" not in response.text


def test_status_detail_never_contains_the_raw_mark_unhealthy_error_string(
    app: FastAPI,
) -> None:
    with TestClient(app) as client:
        dependency_health.mark_unhealthy(
            dependency_health.LLM_INTERFACE, error=RuntimeError("secret-host-1234 quota")
        )
        anonymous = client.get("/status")
        verified = _status_detail(client)

    assert verified.json()["unhealthy_dependencies"] == [dependency_health.LLM_INTERFACE]
    assert verified.json()["status"] == "ready"
    assert "secret-host-1234" not in anonymous.text + verified.text


def test_status_detail_lists_a_graph_that_failed_verification_in_gated_graphs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    replay = _GatedGraphsReplay(mismatched_checkpoint_of=_GatedGraphsReplay.GRAPHS[1])
    replay.release_all()
    app = _app_replaying_graphs(monkeypatch, replay)

    with TestClient(app) as client:
        _await_ready(client)
        anonymous = client.get("/status")
        verified = _status_detail(client)

    assert anonymous.json() == {"status": "ready", "version": installed_version("ps-service")}
    assert verified.status_code == 200
    assert verified.json()["gated_graphs"] == [_GatedGraphsReplay.GRAPHS[1]]


def test_status_detail_gated_graphs_is_empty_without_a_graph_gateway(app: FastAPI) -> None:
    with TestClient(app) as client:
        body = _status_detail(client).json()

    assert body["gated_graphs"] == []


def test_status_answers_200_while_the_graph_replay_runs(app: FastAPI) -> None:
    with TestClient(app) as client:
        _hold_replay()
        anonymous = client.get("/status")
        verified = _status_detail(client)

    assert (anonymous.status_code, verified.status_code) == (200, 200)
    assert anonymous.json()["status"] == "not_ready"
    assert verified.json()["unhealthy_dependencies"] == [dependency_health.GRAPH_REPLAY]


def test_status_never_answers_401_without_a_token_under_rest_auth(app: FastAPI) -> None:
    with TestClient(app) as client:
        response = client.get("/status")

    assert response.status_code == 200
    assert "www-authenticate" not in response.headers


def _arrange_recorded_state(case: str, app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    """Put the running app into the recorded readiness state `case` names."""
    if case == "gating_dependency_unhealthy":
        probes = _HangingProbes(monkeypatch)
        probes.release.set()  # every re-probe fails at once, so the outage persists
        dependency_health.mark_unhealthy(dependency_health.FALKORDB, error=RuntimeError("down"))
    elif case == "only_llm_interface_unhealthy":
        dependency_health.mark_unhealthy(dependency_health.LLM_INTERFACE, error=RuntimeError("q"))
    elif case == "only_cellar_eli_unhealthy":
        dependency_health.mark_unhealthy(dependency_health.CELLAR_ELI, error=RuntimeError("down"))
    elif case == "startup_latch_pending":
        app.state.ready = False
    elif case == "graph_replay_running":
        _hold_replay()


@pytest.mark.parametrize(
    "case",
    [
        "ready",
        "gating_dependency_unhealthy",
        "only_llm_interface_unhealthy",
        "only_cellar_eli_unhealthy",
        "ingestion_config_incomplete",
        "startup_latch_pending",
        "graph_replay_running",
    ],
)
def test_status_reports_the_same_status_as_the_readiness_probe_for_the_same_recorded_state(
    case: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    overrides: dict[str, object] = (
        {"company_merge_capability_merge_threshold": None}
        if case == "ingestion_config_incomplete"
        else {}
    )
    app = create_app(_complete_config(**overrides))

    with TestClient(app) as client:
        _arrange_recorded_state(case, app, monkeypatch)
        status_response = client.get("/status")
        readiness_response = client.get("/readyz")

    assert status_response.status_code == 200
    assert status_response.json()["status"] == readiness_response.json()["status"]


def test_status_reports_the_same_status_as_the_readiness_probe_before_lifespan_runs(
    app: FastAPI,
) -> None:
    client = TestClient(app)

    status_response = client.get("/status")
    readiness_response = client.get("/readyz")

    assert status_response.status_code == 200
    assert status_response.json()["status"] == readiness_response.json()["status"] == "not_ready"


def test_status_runs_no_probe_and_leaves_the_registry_unchanged_while_a_gating_dependency_is_unhealthy(  # noqa: E501 -- the name states the whole behaviour
    monkeypatch: pytest.MonkeyPatch, app: FastAPI
) -> None:
    with TestClient(app) as client:
        seams = _SeamCalls(monkeypatch)
        dependency_health.mark_unhealthy(dependency_health.FALKORDB, error=RuntimeError("down"))
        before = dict(registry._unhealthy)  # pyright: ignore[reportPrivateUsage]  # the whole recorded state, names and error text
        ready_before = app.state.ready
        bodies = [
            client.get("/status").json(),
            _status_detail(client).json(),
            client.get("/status").json(),
        ]

        assert dict(registry._unhealthy) == before  # pyright: ignore[reportPrivateUsage]  # the whole recorded state, names and error text
        assert app.state.ready == ready_before

    assert seams.counts == {}
    assert [body["status"] for body in bodies] == ["not_ready"] * 3


def test_status_answers_immediately_while_a_probe_hangs(monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app(_complete_config(ready_reprobe_deadline_seconds=1.0))
    with TestClient(app) as client:
        probes = _HangingProbes(monkeypatch)
        _mark_both_gating_dependencies_unhealthy()
        ready_answers: list[int] = []
        poller = threading.Thread(
            target=lambda: ready_answers.append(client.get("/readyz").status_code)
        )
        poller.start()
        try:
            assert _probes_are_blocked(probes)
            started = time.monotonic()
            response = _status_detail(client)
            elapsed = time.monotonic() - started
        finally:
            probes.release.set()
            poller.join(timeout=10)

    assert response.status_code == 200
    assert response.json()["status"] == "not_ready"
    assert elapsed < 0.5


def _install_slow_verifier(monkeypatch: pytest.MonkeyPatch, slow: dict[str, bool]) -> None:
    """Make the verifier accept `_DETAIL_TOKEN`, far past any deadline while `slow["on"]`."""

    async def verify_token(self: PsTokenVerifier, token: str) -> AccessToken | None:
        if slow["on"]:
            await asyncio.sleep(10)
        if token != _DETAIL_TOKEN:
            return None
        return AccessToken(token=token, client_id="detail-reader", scopes=[])

    # detroit-exception: the verifier's cryptographic path needs a real IdP signing key; only its
    # (possibly very late) answer matters to the deadline under test
    monkeypatch.setattr(PsTokenVerifier, "verify_token", verify_token)


def test_status_with_a_slow_verifier_answers_within_the_deadline_anonymously(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_slow_verifier(monkeypatch, {"on": True})
    app = create_app(_complete_config(ready_reprobe_deadline_seconds=0.2))

    with TestClient(app) as client:
        started = time.monotonic()
        response = _status_detail(client)
        elapsed = time.monotonic() - started

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "version": installed_version("ps-service")}
    assert elapsed < 1.0


def _status_token_check_entries(read_lines: ReadLines, tmp_path: Path) -> list[dict[str, object]]:
    reset_for_tests()  # drain the emitter's queue and join its writer thread before reading
    lines = read_lines(tmp_path / "ps-service.jsonl")
    return [line for line in lines if line.get("action") == "status_token_check"]


def test_status_logs_one_failed_entry_for_consecutive_token_deadline_overruns(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, read_lines: ReadLines
) -> None:
    _install_slow_verifier(monkeypatch, {"on": True})
    app = create_app(_complete_config(logging_dir=tmp_path, ready_reprobe_deadline_seconds=0.1))

    with TestClient(app) as client:
        statuses = [_status_detail(client).status_code for _ in range(3)]

    entries = _status_token_check_entries(read_lines, tmp_path)
    assert statuses == [200] * 3
    assert [(e["component"], e["outcome"], e["reason"]) for e in entries] == [
        ("entrypoint", "failed", "deadline_exceeded")
    ]
    assert _DETAIL_TOKEN not in json.dumps(entries)


def test_status_logs_one_succeeded_entry_when_the_token_check_meets_the_deadline_again(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, read_lines: ReadLines
) -> None:
    slow = {"on": True}
    _install_slow_verifier(monkeypatch, slow)
    app = create_app(_complete_config(logging_dir=tmp_path, ready_reprobe_deadline_seconds=0.1))

    with TestClient(app) as client:
        _status_detail(client)
        _status_detail(client)
        slow["on"] = False
        recovered = _status_detail(client)
        _status_detail(client)

    entries = _status_token_check_entries(read_lines, tmp_path)
    assert "unhealthy_dependencies" in recovered.json()
    assert [(e["outcome"], e["reason"]) for e in entries] == [
        ("failed", "deadline_exceeded"),
        ("succeeded", "deadline_met"),
    ]


def test_status_without_a_token_writes_no_status_token_check_entry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, read_lines: ReadLines
) -> None:
    _install_slow_verifier(monkeypatch, {"on": True})
    app = create_app(_complete_config(logging_dir=tmp_path, ready_reprobe_deadline_seconds=0.1))

    with TestClient(app) as client:
        for _ in range(3):
            client.get("/status")
        client.get("/status", headers={"Authorization": "Basic abc"})

    assert _status_token_check_entries(read_lines, tmp_path) == []


def test_status_is_not_gated_while_the_graph_replay_runs() -> None:
    app = create_app(_complete_config())
    _hold_replay()

    with TestClient(app) as client:
        response = client.get("/status")

    assert response.status_code == 200
    assert response.json() == {"status": "not_ready", "version": installed_version("ps-service")}
