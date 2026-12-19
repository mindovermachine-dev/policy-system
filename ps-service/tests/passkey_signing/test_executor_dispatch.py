"""Approval-executor registry and `sign/verify` dispatch .

A signed approval runs the executor registered for its `tool_name`; the outcome the
executor returns is stored on the row. An executor that raises stores a generic safe error
(the signature stays consumed). An unregistered `tool_name` never reaches `mark_signed`: the
sign is rejected generically and the row stays pending. Every privileged tool, near-miss
merges included, runs through this registry.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

import pytest
from fastapi.testclient import TestClient

from passkey_signing._fakes import FakePendingApprovalStore, FakeSigningCredentialStore
from passkey_signing._harness import (
    ACTOR_ISSUER,
    ACTOR_SUBJECT,
    ORIGIN,
    RP_ID,
    Authenticator,
    enroll,
    sign_challenge,
)
from ps_service.api.dependencies import provide_pending_approval_store
from ps_service.config import ServiceConfig
from ps_service.logging import configure
from ps_service.main import create_app
from ps_service.passkey_signing import executors
from ps_service.passkey_signing.router import provide_signing_credential_store

if TYPE_CHECKING:
    from collections.abc import Iterator

    from ps_service.passkey_signing.models import PendingApprovalRow

_TOOL = "test-dispatch-tool"
_INVALID_CODE = "pending_approval_invalid_or_expired"
_GENERIC = (
    "this action could not be completed; if you still intend to proceed, ask for a new approval"
)


@pytest.fixture(autouse=True)
def isolated_registry() -> Iterator[None]:
    configure()
    snapshot = dict(executors._EXECUTORS)  # pyright: ignore[reportPrivateUsage]
    try:
        yield
    finally:
        executors._EXECUTORS.clear()  # pyright: ignore[reportPrivateUsage]
        executors._EXECUTORS.update(snapshot)  # pyright: ignore[reportPrivateUsage]


def _config() -> ServiceConfig:
    return ServiceConfig(
        host="127.0.0.1",
        port=8000,
        graceful_shutdown_seconds=10,
        logging_dir=None,
        is_local_test_bypass_active=True,
        authentik_api_token="t",
        authentik_base_url="https://authentik.example.com",
    )


def _post_sign(
    tool_name: str,
) -> tuple[int, dict[str, object], FakePendingApprovalStore, PendingApprovalRow]:
    pending = FakePendingApprovalStore()
    credentials = FakeSigningCredentialStore()
    row, code = pending.create_pending_approval(
        tool_name=tool_name,
        normalized_args={"x": 1},
        actor_subject=ACTOR_SUBJECT,
        actor_issuer=ACTOR_ISSUER,
        display_summary={},
    )
    authenticator = Authenticator()
    enroll(credentials, authenticator)
    app = create_app(_config())
    app.dependency_overrides[provide_pending_approval_store] = lambda: pending
    app.dependency_overrides[provide_signing_credential_store] = lambda: credentials
    client = TestClient(app)
    assertion = authenticator.build_assertion(
        rp_id=RP_ID, origin=ORIGIN, challenge=sign_challenge(row), sign_count=1
    )
    response = client.post(
        f"/approvals/{row.id}/sign/verify", json={"code": code, "credential": assertion}
    )
    return response.status_code, response.json(), pending, row


def _sign(tool_name: str) -> tuple[dict[str, object], FakePendingApprovalStore, PendingApprovalRow]:
    status_code, body, pending, row = _post_sign(tool_name)
    assert status_code == 200
    return body, pending, row


def test_a_registered_executor_runs_with_the_row_and_its_outcome_is_stored() -> None:
    seen: list[str] = []

    def _executor(row: PendingApprovalRow, config: ServiceConfig) -> dict[str, object]:
        seen.append(row.tool_name)
        assert config.port == 8000
        return {"done": True}

    executors.register_approval_executor(_TOOL, _executor)

    body, pending, row = _sign(_TOOL)

    assert seen == [_TOOL]
    assert body == {"status": "signed", "done": True}
    stored = pending.get_by_id(row.id)
    assert stored is not None
    assert stored.status == "signed"
    assert stored.outcome == {"done": True}


def test_an_unregistered_tool_name_is_rejected_generically_and_the_row_stays_pending() -> None:
    """A tool name with no registered executor, for example a retired tool name on an in-flight
    approval, is refused before the signature is consumed.
    """
    status_code, body, pending, row = _post_sign("un" + "merge")

    assert status_code == 404
    assert cast("dict[str, object]", body["error"])["code"] == _INVALID_CODE
    stored = pending.get_by_id(row.id)
    assert stored is not None
    assert (stored.status, stored.outcome) == ("pending", None)


def test_an_executor_that_raises_stores_a_generic_error_without_internal_detail() -> None:
    def _boom(row: PendingApprovalRow, config: ServiceConfig) -> dict[str, object]:
        del row, config
        message = "host=10.1.2.3 password=hunter2"
        raise RuntimeError(message)

    executors.register_approval_executor(_TOOL, _boom)

    body, pending, row = _sign(_TOOL)

    assert body == {
        "status": "signed",
        "error": {"code": "approval_action_failed", "message": _GENERIC},
    }
    stored = pending.get_by_id(row.id)
    assert stored is not None
    assert stored.status == "signed"
    assert "10.1.2.3" not in str(stored.outcome)


def test_registering_a_tool_name_twice_is_rejected() -> None:
    executors.register_approval_executor(_TOOL, lambda _row, _config: {})

    with pytest.raises(ValueError, match="already registered"):
        executors.register_approval_executor(_TOOL, lambda _row, _config: {})


def test_effect_verifier_registry_round_trips() -> None:
    def _verifier(row: PendingApprovalRow, graph: object) -> bool:
        del row, graph
        return True

    executors.register_effect_verifier(_TOOL, _verifier)

    assert executors.resolve_effect_verifier(_TOOL) is _verifier
    assert executors.resolve_effect_verifier("unknown-tool") is None
    executors._VERIFIERS.pop(_TOOL)  # pyright: ignore[reportPrivateUsage]
