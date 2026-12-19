"""Tests for the `ComplianceOfficer` authz gate on the `restore-instrument` MCP
tool: a caller who is only `AuthenticatedUser`,
or who holds `SystemAdmin`/`SystemOwner` without an explicit `ComplianceOfficer`
grant, is denied -- no implicit hierarchy override, is denied; a
`ComplianceOfficer`-holding caller's call succeeds exactly as the tool already
documents.

Mirrors `test_catalog_source_authz_gate.py`/`test_ingest_regulation_authz_gate.py`
exactly: `_verified_actor`/`_fake_store_factory`/`FakeAccessRoleStore`/
`RaisingAccessRoleStore` are local copies of those files' own helpers.

Every test here binds a real, non-bypass `AccessToken` (`_verified_actor`), so
`config.is_local_test_bypass_active` is `False` and the new
declarative role gate (`tool_gates`) in `restore-instrument`'s body
actually runs -- distinct from every test in `test_restore_instrument_tool.py`,
which drives the tool under the local-test bypass (or, for its own real-token
test, now seeds a `ComplianceOfficer` grant via `_grant_compliance_officer`)
and needs no change here.

`_INSTRUMENT_ID`/`_use_fake_restore_infra`/`_valid_transport`/
`_set_merge_threshold` are imported directly from
`test_restore_instrument_tool.py` rather than re-declared, so this file can
never silently drift from that file's own restore-artifact fixtures.

`build_default_restore_from_catalog_dependencies`'s DI seam is narrowed
so `restore` is always the real, shipped `restore_instrument` -- this file's own denial/
outage tests never even reach `build_default_restore_from_catalog_dependencies()` at all
(the authz gate in `mcp_server.py`'s `restore-instrument` tool body returns before that call
is ever made), so they need no restore-dependency wiring whatsoever; only the one success
test still needs the real restore path, via the same `_use_fake_restore_infra`
`test_restore_instrument_tool.py`'s own happy-path tests use -- its `open_db` default
is a real, stateful FalkorDB stand-in, so this file needs no
staging-specific wiring of its own either.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from typing import TYPE_CHECKING

import pytest
from audit._fakes import InMemoryAuditStore, audit_store_factory
from authz._fakes import (  # pyright: ignore[reportPrivateUsage]  -- `tests/authz/` is an importable package (has `__init__.py`); this cross-package import mirrors `test_access_role_tools.py`'s own convention
    FakeAccessRoleStore,
    RaisingAccessRoleStore,
)
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken
from mcp.types import CallToolResult, TextContent

from mcp_interface.test_access_role_tools import (
    _override,  # pyright: ignore[reportPrivateUsage]  # reuse the access-role tool tests' override helpers
    _server,  # pyright: ignore[reportPrivateUsage]  # reuse the access-role tool tests' override helpers
)
from mcp_interface.test_restore_instrument_tool import (
    _INSTRUMENT_ID,  # pyright: ignore[reportPrivateUsage]  -- same reuse
    _set_merge_threshold,  # pyright: ignore[reportPrivateUsage]  -- same reuse
    _use_fake_restore_infra,  # pyright: ignore[reportPrivateUsage]  -- reuse this issue's own "zero changes to that file" fixtures verbatim rather than re-declaring them, mirrors `test_ingest_regulation_authz_gate.py`'s own cross-module private-import convention
    _valid_transport,  # pyright: ignore[reportPrivateUsage]  -- same reuse
)
from ps_service.authz.models import AccessRole
from ps_service.logging import configure

if TYPE_CHECKING:
    from collections.abc import Generator

_SYSTEM_OWNER_SUBJECT = "existing-system-owner"
_NON_ADMIN_SUBJECT = "authenticated-user-only-caller"
_SYSTEM_ADMIN_SUBJECT = "system-admin-without-grant"
_COMPLIANCE_OFFICER_SUBJECT = "granted-compliance-officer"
_CALLER_ISSUER = "https://issuer.example.com/"

_ACCESS_DENIED_MESSAGE = (
    "error[access_denied]: You do not have the required access role for this action."
)


@pytest.fixture(autouse=True)
def _audit_store_fixture(monkeypatch: pytest.MonkeyPatch) -> InMemoryAuditStore:  # pyright: ignore[reportUnusedFunction]  # autouse
    """The permitted call writes `instrument.restore` rows: keep them off Postgres."""
    store = InMemoryAuditStore()
    _override(monkeypatch, audit_store_factory=audit_store_factory(store))
    return store


@contextlib.contextmanager
def _verified_actor(*, sub: str, iss: str = _CALLER_ISSUER) -> Generator[None]:
    """Bind a real, verified `AccessToken` onto the MCP SDK's own auth contextvar.

    Local copy of `test_catalog_source_authz_gate.py`'s own `_verified_actor`
    -- deliberately never sets `PS_SERVICE_LOCAL_TEST_BYPASS`, so
    `config.is_local_test_bypass_active` stays `False` throughout this file --
    the gate under test must run.
    """
    access_token = AccessToken(
        token="test-token", client_id="test-client", scopes=[], subject=sub, claims={"iss": iss}
    )
    token = auth_context_var.set(AuthenticatedUser(access_token))
    try:
        yield
    finally:
        auth_context_var.reset(token)


def _fake_store_factory(store: object) -> object:
    """An `AccessRoleStore`-shaped factory returning the same fake store every call.

    Installed as the environment's `role_store_factory` -- the gated tool body calls it as
    `factory(config, audit_store=<the audit store>)`, so this must accept (and ignore) both the
    positional `config` and the `audit_store` keyword.
    """

    def _factory(_config: object, **_kwargs: object) -> object:
        return store

    return _factory


def _seeded_store() -> FakeAccessRoleStore:
    """A store with one already-bootstrapped `SystemOwner` under a *different*
    subject, so a later real caller in these tests never wins the
    once-ever bootstrap race themselves and instead genuinely defaults to
    `AuthenticatedUser` alone -- the precondition the denial tests actually
    need.
    """
    store = FakeAccessRoleStore(expected_owner=(_SYSTEM_OWNER_SUBJECT, _CALLER_ISSUER))
    store.bootstrap_first_owner((_SYSTEM_OWNER_SUBJECT, _CALLER_ISSUER))
    return store


def _call_restore_instrument() -> CallToolResult:
    result = asyncio.run(
        _server().call_tool("restore-instrument", {"instrument_id": _INSTRUMENT_ID})
    )
    assert isinstance(result, CallToolResult)
    return result


def _text(result: CallToolResult) -> str:
    block = result.content[0]
    assert isinstance(block, TextContent)
    return block.text


def test_authenticated_user_only_caller_is_denied(monkeypatch: pytest.MonkeyPatch) -> None:
    """A real, non-bypass caller holding only `AuthenticatedUser`
    (never elevated) gets the fixed access-denied message, and no restore
    dependency is ever wired up at all -- the role gate denies before
    `build_default_restore_from_catalog_dependencies()` is ever called
    (confirmed by reading `restore-instrument`'s own body), so this test
    needs no restore-dependency wiring whatsoever.
    """
    configure()
    store = _seeded_store()
    _override(monkeypatch, role_store_factory=_fake_store_factory(store))

    with _verified_actor(sub=_NON_ADMIN_SUBJECT):
        result = _call_restore_instrument()

    assert result.is_error is False
    assert _text(result) == _ACCESS_DENIED_MESSAGE


def test_system_admin_without_explicit_grant_is_denied(monkeypatch: pytest.MonkeyPatch) -> None:
    """The role gate's own non-hierarchical contract for
    `ComplianceOfficer` -- a caller holding `SystemAdmin` (but never
    separately granted `ComplianceOfficer`) is still denied, proving no
    implicit admin override reaches this gate. No restore-dependency wiring
    needed, see `test_authenticated_user_only_caller_is_denied`'s own
    docstring.
    """
    configure()
    store = _seeded_store()
    store.grant(
        actor=(_SYSTEM_OWNER_SUBJECT, _CALLER_ISSUER),
        target=(_SYSTEM_ADMIN_SUBJECT, _CALLER_ISSUER),
        access_role=AccessRole.SYSTEM_ADMIN,
    )
    _override(monkeypatch, role_store_factory=_fake_store_factory(store))

    with _verified_actor(sub=_SYSTEM_ADMIN_SUBJECT):
        result = _call_restore_instrument()

    assert result.is_error is False
    assert _text(result) == _ACCESS_DENIED_MESSAGE


def test_system_owner_without_explicit_grant_is_denied(monkeypatch: pytest.MonkeyPatch) -> None:
    """The same non-hierarchical proof, for the sole bootstrapped
    `SystemOwner` themselves -- unlike a `SystemAdmin`-minimum gate (where
    `SystemOwner` is deliberately also satisfying), a `ComplianceOfficer`
    minimum is exact-match only, so even `SystemOwner` needs its own
    explicit grant. No restore-dependency wiring needed, see
    `test_authenticated_user_only_caller_is_denied`'s own docstring.
    """
    configure()
    store = _seeded_store()
    _override(monkeypatch, role_store_factory=_fake_store_factory(store))

    with _verified_actor(sub=_SYSTEM_OWNER_SUBJECT):
        result = _call_restore_instrument()

    assert result.is_error is False
    assert _text(result) == _ACCESS_DENIED_MESSAGE


def test_caller_holding_compliance_officer_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    """A caller granted `ComplianceOfficer` succeeds exactly as
    `test_restore_instrument_tool.py`'s own happy path already documents --
    no change to the tool's own success-path response shape. This is the one
    test in this file that reaches the real restore path, so it (alone)
    needs the same restore-dependency wiring that file's own happy-path
    tests use.
    """
    configure()
    store = _seeded_store()
    store.grant(
        actor=(_SYSTEM_OWNER_SUBJECT, _CALLER_ISSUER),
        target=(_COMPLIANCE_OFFICER_SUBJECT, _CALLER_ISSUER),
        access_role=AccessRole.COMPLIANCE_OFFICER,
    )
    _override(monkeypatch, role_store_factory=_fake_store_factory(store))
    _set_merge_threshold(monkeypatch)
    _use_fake_restore_infra(monkeypatch, _valid_transport())

    with _verified_actor(sub=_COMPLIANCE_OFFICER_SUBJECT):
        result = _call_restore_instrument()

    assert result.is_error is False
    body = json.loads(_text(result))
    assert body["instrument_id"] == _INSTRUMENT_ID
    assert [s["stage"] for s in body["stages"]] == [
        "verified",
        "staged",
        "merged_and_finalized",
    ]


def test_store_outage_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """A simulated store outage surfaces the distinct
    `authorization_store_unavailable` result, never a silent default/success.
    No restore-dependency wiring needed, see
    `test_authenticated_user_only_caller_is_denied`'s own docstring.
    """
    configure()
    _override(monkeypatch, role_store_factory=_fake_store_factory(RaisingAccessRoleStore()))

    with _verified_actor(sub=_NON_ADMIN_SUBJECT):
        result = _call_restore_instrument()

    assert result.is_error is False
    assert _text(result) == (
        "error[authorization_store_unavailable]: "
        "The authorization store is temporarily unavailable."
    )
