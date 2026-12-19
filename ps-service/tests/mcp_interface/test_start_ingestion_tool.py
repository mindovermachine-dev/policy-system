"""Tests for the `start-ingestion` MCP tool.

The tool validates synchronously, records an `ingestion_runs` row, dispatches the pipeline on a
background thread and returns a `run_id` at once. `get-ingestion-status` is used to poll the run
to its terminal result. Only genuine boundaries are faked: the run store (the approved Postgres
boundary), the graphs and the adapters/LLM callers behind `_use_real_pipeline_stages`.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import threading
import time
import uuid
from typing import TYPE_CHECKING, cast

import pytest
from api._gateway_fakes import installed_process_gateway
from authz._fakes import (
    FakeAccessRoleStore,  # pyright: ignore[reportPrivateUsage]  -- `tests/authz/` is an importable package; mirrors `test_ingestion_run_tools_authz_gate.py`
)
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken

from mcp_interface._ingestion_run_harness import (
    body,
    call_get_ingestion_status,
    call_start_ingestion,
    install_ingestion_run_store,
    isolate_ingestion_runs,
    text,
    use_gated_real_pipeline,
    wait_for_run,
)
from mcp_interface.test_access_role_tools import (
    _override,  # pyright: ignore[reportPrivateUsage]  # reuse the access-role tool tests' override helpers
)
from mcp_interface.test_ingest_regulation_tool import (
    _CELEX,  # pyright: ignore[reportPrivateUsage]  -- reuse the curated-catalog fixture verbatim, mirrors `test_ingest_regulation_authz_gate.py`
    _RID,  # pyright: ignore[reportPrivateUsage]  -- same reuse
    _SHORT_NAME,  # pyright: ignore[reportPrivateUsage]  -- same reuse
    _call_ingest_regulation,  # pyright: ignore[reportPrivateUsage]  -- same reuse
    _configure_complete_llm_env,  # pyright: ignore[reportPrivateUsage]  -- same reuse
    _text,  # pyright: ignore[reportPrivateUsage]  -- same reuse
    _use_real_pipeline_stages,  # pyright: ignore[reportPrivateUsage]  -- same reuse
)
from ps_service.api import run_status
from ps_service.api.catalog import REGULATION_CATALOG
from ps_service.api.graph_write_access import install_graph_write_gateway
from ps_service.authz.models import AccessRole
from ps_service.config import LOCAL_TEST_PRINCIPAL_ID
from ps_service.ingestion_runs import dispatch
from ps_service.logging import configure, resolve_default_log_path
from ps_service.mcp_interface import ingestion_tools

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterator

    from api._fakes import ReadLines
    from ingestion_runs._fakes import InMemoryIngestionRunStore

# The sync tool writes `ingestion_run.*` rows: keep them off Postgres.
pytestmark = pytest.mark.usefixtures("ingest_audit_store")

_BYPASS_ACTOR = ("system:local-test-bypass", "system:local-test-bypass")


@pytest.fixture(autouse=True)
def _isolate(  # pyright: ignore[reportUnusedFunction]  # pytest autouse fixture
) -> Iterator[None]:
    isolate_ingestion_runs()
    yield
    isolate_ingestion_runs()


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> InMemoryIngestionRunStore:
    """Bypass on, complete LLM env, logging configured, run store faked."""
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _configure_complete_llm_env(monkeypatch)
    configure()
    return install_ingestion_run_store(monkeypatch)


def _status(run_id: str) -> dict[str, object]:
    return body(call_get_ingestion_status(run_id))


def test_happy_path_returns_a_run_id_at_once_and_polls_to_the_ingestion_result(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    """Immediate `{run_id, status}`, then the blocking result shape."""
    _ = store
    _use_real_pipeline_stages(monkeypatch)

    started = body(call_start_ingestion(_CELEX, _SHORT_NAME))

    assert set(started) == {"run_id", "status"}
    assert started["status"] == "running"
    run_id = str(started["run_id"])
    wait_for_run(run_id)
    polled = _status(run_id)
    assert set(polled) == {"run_id", "status", "stage", "result", "error"}
    assert polled["status"] == "succeeded"
    assert polled["stage"] is None
    assert polled["error"] is None
    result = cast("dict[str, object]", polled["result"])
    assert isinstance(result, dict)
    assert set(result) == {"run_id", "regulatory_instrument_id", "source", "outcome", "stages"}
    assert result["run_id"] == run_id
    assert result["regulatory_instrument_id"] == _RID
    assert result["source"] == "catalog"
    assert result["outcome"] == "fresh"
    stages = cast("list[dict[str, object]]", result["stages"])
    assert [stage["stage"] for stage in stages] == [
        "ingestion",
        "extraction",
        "derivation",
        "merge",
    ]
    assert all(stage["status"] == "succeeded" for stage in stages)


def test_the_background_run_writes_its_native_graph_under_its_own_system_audit_row(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    """The async path anchors the real ingest stage's group to a system audit row."""
    _ = store
    _use_real_pipeline_stages(monkeypatch)
    gateway = installed_process_gateway()

    run_id = str(body(call_start_ingestion(_CELEX, _SHORT_NAME))["run_id"])
    wait_for_run(run_id)

    assert _status(run_id)["status"] == "succeeded"
    row = gateway.system_audit.rows[0]
    assert (row["action"], row["resource_id"]) == ("ingestion_run.submit", run_id)
    assert cast("dict[str, object]", row["details"])["trigger"] == "async_ingest"
    # the extract and derive stages' groups follow, then the merge's three
    [group, baseline_group, derivation_group, merge_group, obligation_group, capability_group] = (
        gateway.rig.store.groups
    )
    assert group.graph == "cra_native"
    assert group.audit_event_id == gateway.system_audit.ids[0]
    assert baseline_group.graph == "cra_baseline"
    assert baseline_group.audit_event_id == gateway.system_audit.ids[0]
    assert derivation_group.graph == "cra_baseline"
    assert derivation_group.audit_event_id == gateway.system_audit.ids[0]
    assert merge_group.graph == "policy_system"
    assert merge_group.audit_event_id == gateway.system_audit.ids[0]
    assert obligation_group.graph == "policy_system"  # the Obligations are the merge's next group
    assert obligation_group.audit_event_id == gateway.system_audit.ids[0]
    assert capability_group.graph == "policy_system"  # then the minted Capabilities
    assert capability_group.audit_event_id == gateway.system_audit.ids[0]


def test_without_a_gateway_the_background_run_fails_closed_with_a_graph_unavailable_reason(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    _ = store
    _use_real_pipeline_stages(monkeypatch)
    install_graph_write_gateway(None)

    run_id = str(body(call_start_ingestion(_CELEX, _SHORT_NAME))["run_id"])
    wait_for_run(run_id)

    polled = _status(run_id)
    assert polled["status"] == "failed"
    assert "graph writes are unavailable" in str(polled["error"])
    assert installed_process_gateway().rig.store.groups == []


def test_polled_result_equals_the_blocking_tools_response_apart_from_run_id(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    """Same outcome as `ingest-regulation`, apart from `run_id`."""
    _ = store
    _use_real_pipeline_stages(monkeypatch)
    started = body(call_start_ingestion(_CELEX, _SHORT_NAME))
    run_id = str(started["run_id"])
    wait_for_run(run_id)
    async_result = _status(run_id)["result"]
    assert isinstance(async_result, dict)
    async_result = cast("dict[str, object]", async_result)

    _use_real_pipeline_stages(monkeypatch)
    blocking = json.loads(_text(_call_ingest_regulation(_CELEX, _SHORT_NAME)))

    assert {k: v for k, v in async_result.items() if k != "run_id"} == {
        k: v for k, v in blocking.items() if k != "run_id"
    }


def test_a_row_is_recorded_for_the_submission_before_the_call_returns(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    """Exactly one `ingestion_runs` row, under the returned id and the bypass actor."""
    _use_real_pipeline_stages(monkeypatch)

    started = body(call_start_ingestion(_CELEX, _SHORT_NAME))

    assert list(store.rows) == [started["run_id"]]
    row = store.rows[str(started["run_id"])]
    # The recorded short_name is the normalized (upper-case) one.
    assert (row.celex, row.short_name) == (_CELEX, _SHORT_NAME.upper())
    assert (row.actor_subject, row.actor_issuer) == _BYPASS_ACTOR


def test_the_pipeline_receives_the_submitted_run_id_celex_and_mcp_caller_label(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore, read_lines: ReadLines
) -> None:
    """The pipeline gets the same plain arguments as in the blocking tool, and its run log
    carries the fixed MCP caller label rather than the bypass identity.
    """
    _ = store
    emitter = configure()
    _use_real_pipeline_stages(monkeypatch)

    run_id = str(body(call_start_ingestion(_CELEX, _SHORT_NAME))["run_id"])
    wait_for_run(run_id)

    emitter.flush()
    lines = [
        line
        for line in read_lines(resolve_default_log_path())
        if line.get("component") == "api" and line.get("action") == "ingestion_run"
    ]
    assert lines
    for line in lines:
        assert line["run_id"] == run_id
        assert line["source_identifier"] == _CELEX
        assert line["caller"] == "mcp"
        assert LOCAL_TEST_PRINCIPAL_ID not in json.dumps(line)


def test_submission_and_background_run_log_one_correlated_lifecycle_each(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore, read_lines: ReadLines
) -> None:
    """Both the submitting call and the background run log started/succeeded under one run_id."""
    _ = store
    emitter = configure()
    _use_real_pipeline_stages(monkeypatch)

    run_id = str(body(call_start_ingestion(_CELEX, _SHORT_NAME))["run_id"])
    wait_for_run(run_id)

    emitter.flush()
    lines = read_lines(resolve_default_log_path())
    for action in ("start-ingestion", "background_ingestion_run"):
        action_lines = [
            line
            for line in lines
            if line.get("component") == "mcp_interface" and line.get("action") == action
        ]
        assert [line["outcome"] for line in action_lines] == ["started", "succeeded"], action
        assert {line["run_id"] for line in action_lines} == {run_id}, action
        assert all("principal" not in line for line in action_lines), action


def test_run_ids_are_random_uuid4_values_that_differ_between_submissions(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    """Run ids are not sequential or guessable."""
    _ = store
    _use_real_pipeline_stages(monkeypatch)

    other_celex, other_short_name = _second_curated_entry()
    first = str(body(call_start_ingestion(_CELEX, _SHORT_NAME))["run_id"])
    wait_for_run(first)
    second = str(body(call_start_ingestion(other_celex, other_short_name))["run_id"])
    wait_for_run(second)

    for run_id in (first, second):
        assert uuid.UUID(run_id).version == 4
        assert str(uuid.UUID(run_id)) == run_id
    assert first != second


def test_resubmitting_an_ingested_celex_is_rejected_before_any_row_or_thread(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    """An already-ingested CELEX is rejected, as `ingest-regulation` does."""
    _use_real_pipeline_stages(monkeypatch)
    first = str(body(call_start_ingestion(_CELEX, _SHORT_NAME))["run_id"])
    wait_for_run(first)

    rejected = text(call_start_ingestion(_CELEX, _SHORT_NAME))

    assert rejected == (
        "error[celex_already_ingested]: "
        f"CELEX {_CELEX} is already ingested as short_name '{_SHORT_NAME.upper()}'"
    )
    assert set(store.rows) == {first}
    assert dispatch.in_flight_run_count() == 0


def test_a_slot_is_held_only_while_the_run_is_in_flight(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    _ = store
    _use_real_pipeline_stages(monkeypatch)

    run_id = str(body(call_start_ingestion(_CELEX, _SHORT_NAME))["run_id"])
    wait_for_run(run_id)

    assert dispatch.in_flight_run_count() == 0
    assert text(call_get_ingestion_status(run_id)).startswith("{")


def test_start_ingestion_returns_while_the_pipeline_is_still_running(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    """The call returns with the worker provably parked mid-pipeline."""
    pipeline = use_gated_real_pipeline(monkeypatch)
    try:
        started = body(call_start_ingestion(_CELEX, _SHORT_NAME))
        run_id = str(started["run_id"])

        assert started == {"run_id": run_id, "status": "running"}
        assert dispatch.is_run_in_flight(run_id)
        row = store.rows[run_id]
        assert row.status == "running"
        assert row.finished_at is None
    finally:
        pipeline.gate.set()
    wait_for_run(run_id)


def test_polling_a_running_run_reports_the_live_stage_then_clears_it(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    """Running + current stage while parked; succeeded + no stage afterwards."""
    _ = store
    pipeline = use_gated_real_pipeline(monkeypatch)
    try:
        run_id = str(body(call_start_ingestion(_CELEX, _SHORT_NAME))["run_id"])
        deadline = time.monotonic() + 10
        status = _status(run_id)
        while status["stage"] != "extraction" and time.monotonic() < deadline:
            time.sleep(0.01)
            status = _status(run_id)

        assert status == {
            "run_id": run_id,
            "status": "running",
            "stage": "extraction",
            "result": None,
            "error": None,
        }
        assert run_status.get_stage(run_id) == "extraction"
    finally:
        pipeline.gate.set()
    wait_for_run(run_id)

    done = _status(run_id)
    assert done["status"] == "succeeded"
    assert done["stage"] is None


# --- submission failures release the slot and start nothing -------------------------------


def test_a_failed_row_write_at_submit_reports_it_and_starts_nothing(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    """The run could not be recorded, so nothing was started and the slot is free."""
    _use_real_pipeline_stages(monkeypatch)
    store.fail_next_create = 1

    result = text(call_start_ingestion(_CELEX, _SHORT_NAME))

    assert result == (
        "error[ingestion_run_store_unavailable]: The ingestion run could not be recorded."
    )
    assert store.rows == {}
    assert dispatch.in_flight_run_count() == 0


def test_an_unavailable_run_store_at_submit_reports_it_and_releases_the_slot(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    _use_real_pipeline_stages(monkeypatch)
    store.unavailable = True

    result = text(call_start_ingestion(_CELEX, _SHORT_NAME))

    assert result == (
        "error[ingestion_run_store_unavailable]: "
        "The ingestion run store is temporarily unavailable."
    )
    assert dispatch.in_flight_run_count() == 0


def test_an_unexpected_exception_at_submit_is_sanitized_and_releases_the_slot(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    """MIN-2: a non-store error from `create_run` gives the generic text and leaks no slot."""
    _use_real_pipeline_stages(monkeypatch)
    store.raise_on_create = RuntimeError("boom secret 10.0.0.1:6379")

    result = text(call_start_ingestion(_CELEX, _SHORT_NAME))

    assert result == "error[internal_error]: an unexpected error occurred"
    assert "boom" not in result
    assert store.rows == {}
    assert dispatch.in_flight_run_count() == 0


# --- bounded admission and isolation between concurrent runs ------------------------------

_CAP_ERROR = (
    "error[ingestion_run_capacity_exceeded]: "
    "too many ingestion runs are already in progress (limit 1); "
    "wait for one to finish, then try again"
)


def _second_curated_entry() -> tuple[str, str]:
    entry = next(e for e in REGULATION_CATALOG if e.celex != _CELEX)
    return entry.celex, entry.short_name


def _poll_until_stage(run_id: str, stage: str) -> dict[str, object]:
    deadline = time.monotonic() + 10
    status = _status(run_id)
    while status["stage"] != stage and time.monotonic() < deadline:
        time.sleep(0.01)
        status = _status(run_id)
    return status


def _record_launched_runs(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Wrap the worker launcher so a test can see which runs actually got a worker.

    Asserting on the launcher rather than `threading.active_count()` keeps the check about this
    tool: the process-wide count also moves with unrelated helper threads.
    """
    launched: list[str] = []
    real_start_background_run = ingestion_tools.start_background_run

    def _record(run_id: str, work: Callable[[], None]) -> None:
        launched.append(run_id)
        real_start_background_run(run_id, work)

    # detroit-exception: spy-through wrapping the real launcher; launched runs ARE the spec
    monkeypatch.setattr(ingestion_tools, "start_background_run", _record)
    return launched


def test_the_default_cap_admits_one_run_and_rejects_a_second_until_the_first_finishes(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    """Over the cap -> the named rate-limit error; nothing recorded or spawned."""
    monkeypatch.delenv("PS_INGESTIONRUNS_MAX_IN_FLIGHT", raising=False)
    other_celex, other_short_name = _second_curated_entry()
    pipeline = use_gated_real_pipeline(monkeypatch, per_short_name_graphs=True)
    launched = _record_launched_runs(monkeypatch)
    try:
        first = str(body(call_start_ingestion(_CELEX, _SHORT_NAME))["run_id"])
        assert _poll_until_stage(first, "extraction")["status"] == "running"

        rejected = text(call_start_ingestion(other_celex, other_short_name))

        assert rejected == _CAP_ERROR
        assert set(store.rows) == {first}
        assert dispatch.in_flight_run_count() == 1
        assert launched == [first]
        pipeline.release(_SHORT_NAME)
        wait_for_run(first)

        third = body(call_start_ingestion(other_celex, other_short_name))
        pipeline.release(other_short_name)
        wait_for_run(str(third["run_id"]))
    finally:
        pipeline.release_all()

    assert third["status"] == "running"


def test_two_concurrent_runs_are_tracked_and_completed_independently(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    """Distinct run ids, separate stage keys, separate rows and results."""
    monkeypatch.setenv("PS_INGESTIONRUNS_MAX_IN_FLIGHT", "2")
    other_celex, other_short_name = _second_curated_entry()
    pipeline = use_gated_real_pipeline(monkeypatch, per_short_name_graphs=True)
    try:
        run_a = str(body(call_start_ingestion(_CELEX, _SHORT_NAME))["run_id"])
        run_b = str(body(call_start_ingestion(other_celex, other_short_name))["run_id"])
        assert run_a != run_b
        assert _poll_until_stage(run_a, "extraction")["status"] == "running"
        assert _poll_until_stage(run_b, "extraction")["status"] == "running"
        assert run_status.get_stage(run_a) == "extraction"
        assert run_status.get_stage(run_b) == "extraction"
        assert store.rows[run_a].celex == _CELEX
        assert store.rows[run_b].celex == other_celex

        pipeline.release(_SHORT_NAME)
        wait_for_run(run_a)

        done_a = _status(run_a)
        still_b = _status(run_b)
        assert done_a["status"] == "succeeded"
        assert still_b["status"] == "running"
        assert still_b["stage"] == "extraction"
        result_a = cast("dict[str, object]", done_a["result"])
        assert result_a["run_id"] == run_a
        assert result_a["regulatory_instrument_id"] == _RID

        pipeline.release(other_short_name)
        wait_for_run(run_b)

        done_b = _status(run_b)
        assert done_b["status"] == "succeeded"
        result_b = cast("dict[str, object]", done_b["result"])
        assert result_b["run_id"] == run_b
        assert result_b["regulatory_instrument_id"] != _RID
        assert str(result_b["regulatory_instrument_id"]).startswith(other_short_name.upper())
    finally:
        pipeline.release_all()


def test_each_concurrent_runs_background_log_lines_carry_only_its_own_run_id(
    monkeypatch: pytest.MonkeyPatch,
    store: InMemoryIngestionRunStore,
    read_lines: ReadLines,
) -> None:
    """Log correlation does not bleed between simultaneous runs."""
    _ = store
    monkeypatch.setenv("PS_INGESTIONRUNS_MAX_IN_FLIGHT", "2")
    emitter = configure()
    other_celex, other_short_name = _second_curated_entry()
    pipeline = use_gated_real_pipeline(monkeypatch, per_short_name_graphs=True)
    try:
        run_a = str(body(call_start_ingestion(_CELEX, _SHORT_NAME))["run_id"])
        run_b = str(body(call_start_ingestion(other_celex, other_short_name))["run_id"])
        _poll_until_stage(run_a, "extraction")
        _poll_until_stage(run_b, "extraction")
        pipeline.release_all()
        wait_for_run(run_a)
        wait_for_run(run_b)
    finally:
        pipeline.release_all()

    emitter.flush()
    lines = [
        line
        for line in read_lines(resolve_default_log_path())
        if line.get("component") == "mcp_interface"
        and line.get("action") == "background_ingestion_run"
    ]
    for run_id in (run_a, run_b):
        own = [line for line in lines if line["run_id"] == run_id]
        assert [line["outcome"] for line in own] == ["started", "succeeded"]
    assert len(lines) == 4


def test_resubmitting_a_short_name_that_is_in_flight_is_rejected_before_the_cap(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    """OQ-10: same short_name in flight -> the duplicate error, one row, one slot."""
    monkeypatch.setenv("PS_INGESTIONRUNS_MAX_IN_FLIGHT", "2")
    pipeline = use_gated_real_pipeline(monkeypatch)
    try:
        first = str(body(call_start_ingestion(_CELEX, _SHORT_NAME))["run_id"])

        rejected = text(call_start_ingestion(_CELEX, _SHORT_NAME))

        assert rejected == (
            "error[ingestion_run_in_progress]: "
            f"an ingestion run for short_name '{_SHORT_NAME.upper()}' "
            "is already in progress; "
            "wait for it to finish instead of submitting it again"
        )
        assert set(store.rows) == {first}
        assert dispatch.in_flight_run_count() == 1
    finally:
        pipeline.release_all()
    wait_for_run(first)


def test_the_duplicate_short_name_error_wins_over_the_cap_error(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    """OQ-10: with the default cap of 1 reached, a duplicate still gets the duplicate text."""
    _ = store
    monkeypatch.delenv("PS_INGESTIONRUNS_MAX_IN_FLIGHT", raising=False)
    pipeline = use_gated_real_pipeline(monkeypatch)
    try:
        first = str(body(call_start_ingestion(_CELEX, _SHORT_NAME))["run_id"])

        rejected = text(call_start_ingestion(_CELEX, _SHORT_NAME))

        assert rejected.startswith(
            "error[ingestion_run_in_progress]: an ingestion run for short_name "
        )
    finally:
        pipeline.release_all()
    wait_for_run(first)


# --- durable audit trail -------------------------------------------

_SUBJECT = "granted-compliance-officer"
_OWNER = "existing-system-owner"
_ISSUER = "https://issuer.example.com/"
_RECONCILER = ("system:ingestion-run-reconciler", "system:ingestion-run-reconciler")


@contextlib.contextmanager
def _verified_actor(*, sub: str, iss: str = _ISSUER) -> Generator[None]:
    """Bind a real, verified `AccessToken`; never sets the local-test bypass."""
    access_token = AccessToken(
        token="test-token", client_id="test-client", scopes=[], subject=sub, claims={"iss": iss}
    )
    token = auth_context_var.set(AuthenticatedUser(access_token))
    try:
        yield
    finally:
        auth_context_var.reset(token)


def _grant_compliance_officer(monkeypatch: pytest.MonkeyPatch) -> None:
    access = FakeAccessRoleStore(expected_owner=(_OWNER, _ISSUER))
    access.bootstrap_first_owner((_OWNER, _ISSUER))
    access.grant(
        actor=(_OWNER, _ISSUER),
        target=(_SUBJECT, _ISSUER),
        access_role=AccessRole.COMPLIANCE_OFFICER,
    )

    def _factory(_config: object, **_kwargs: object) -> FakeAccessRoleStore:
        return access

    _override(monkeypatch, role_store_factory=_factory)


def test_start_ingestion_audits_the_verified_actor_with_trigger_async_ingest(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore, read_lines: ReadLines
) -> None:
    """The durable audit entry is the proof; the log triad is correlation only."""
    monkeypatch.delenv("PS_SERVICE_LOCAL_TEST_BYPASS")
    emitter = configure()
    _grant_compliance_officer(monkeypatch)
    _use_real_pipeline_stages(monkeypatch)

    with _verified_actor(sub=_SUBJECT):
        run_id = str(body(call_start_ingestion(_CELEX, _SHORT_NAME))["run_id"])
    wait_for_run(run_id)

    submissions = [e for e in store.audit_entries if e.entry.action == "ingestion_run.submit"]
    assert len(submissions) == 1
    (submission,) = submissions
    assert submission.actor == (_SUBJECT, _ISSUER)
    assert submission.resource_id == run_id
    assert submission.entry.outcome == "applied"
    assert submission.entry.details == {
        "celex": _CELEX,
        "short_name": _SHORT_NAME.upper(),
        "status": "started",
        "trigger": "async_ingest",
    }
    # Correlation only (not proof): the operational log line carries the same run_id.
    emitter.flush()
    started = [
        line
        for line in read_lines(resolve_default_log_path())
        if line.get("action") == "start-ingestion" and line.get("outcome") == "started"
    ]
    assert [line["run_id"] for line in started] == [run_id]


def test_the_submission_under_the_local_test_bypass_is_audited_as_the_bypass_actor(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    _use_real_pipeline_stages(monkeypatch)

    run_id = str(body(call_start_ingestion(_CELEX, _SHORT_NAME))["run_id"])
    wait_for_run(run_id)

    submission = next(e for e in store.audit_entries if e.entry.action == "ingestion_run.submit")
    assert submission.actor == _BYPASS_ACTOR
    assert submission.resource_id == run_id


def test_completion_is_audited_once_from_the_workers_own_thread_under_the_submitter(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    """A second entry under the same run_id, written off the submitting thread."""
    _use_real_pipeline_stages(monkeypatch)

    run_id = str(body(call_start_ingestion(_CELEX, _SHORT_NAME))["run_id"])
    wait_for_run(run_id)

    completions = [e for e in store.audit_entries if e.entry.action == "ingestion_run.complete"]
    assert len(completions) == 1
    (completion,) = completions
    assert completion.resource_id == run_id
    assert completion.actor == _BYPASS_ACTOR
    assert completion.entry.outcome == "applied"
    assert completion.entry.details["status"] == "succeeded"
    assert completion.entry.details["trigger"] == "async_ingest"
    assert completion.entry.details["celex"] == _CELEX
    submission = next(e for e in store.audit_entries if e.entry.action == "ingestion_run.submit")
    # Written from the worker's own context, not the (still-open) submitting call's thread.
    assert completion.thread_ident not in {threading.get_ident(), submission.thread_ident}


def test_background_run_failure_records_failed_row_with_reason_pipeline_stage_failed(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    _use_real_pipeline_stages(monkeypatch, extract_error=RuntimeError("boom"))

    run_id = str(body(call_start_ingestion(_CELEX, _SHORT_NAME))["run_id"])
    wait_for_run(run_id)

    (completion,) = [e for e in store.audit_entries if e.entry.action == "ingestion_run.complete"]
    assert completion.resource_id == run_id
    assert completion.entry.outcome == "failed"
    assert completion.entry.details == {
        "status": "failed",
        "celex": _CELEX,
        "trigger": "async_ingest",
        "reason_code": "pipeline_stage_failed",
        "new_obligations": 0,
        "new_capabilities": 0,
        "matched_capabilities": 0,
    }
    # The sanitized text stays on the run row, never in the audit row.
    assert "error" not in completion.entry.details
    assert store.rows[run_id].error == (
        "error[pipeline_stage_failed]: extraction stage failed: extraction failed"
    )


def test_background_run_unexpected_exception_records_unexpected_error_reason(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    _use_real_pipeline_stages(monkeypatch)

    def _boom(run_id: str, outcome: object) -> object:
        _ = (run_id, outcome)
        raise RuntimeError("boom secret 10.0.0.1:6379 /etc/x")

    # detroit-exception: same fault-injection carve-out as `test_get_ingestion_status_tool.py`'s
    # `_to_accepted_response` test (the pure response shaper never fails on well-formed input).
    monkeypatch.setattr(ingestion_tools, "_to_accepted_response", _boom)

    run_id = str(body(call_start_ingestion(_CELEX, _SHORT_NAME))["run_id"])
    wait_for_run(run_id)

    (completion,) = [e for e in store.audit_entries if e.entry.action == "ingestion_run.complete"]
    assert completion.entry.outcome == "failed"
    assert completion.entry.details["reason_code"] == "unexpected_error"
    dumped = json.dumps(completion.entry.details)
    for secret in ("boom", "10.0.0.1", "/etc/x", "Traceback"):
        assert secret not in dumped


def test_a_graph_unavailable_background_run_records_reason_graph_unavailable(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    fixture = _use_real_pipeline_stages(monkeypatch)
    deps = ingestion_tools.build_default_pipeline_dependencies()

    def _raising_native(config: object, short_name: str) -> object:
        _ = (config, short_name)
        message = "connection refused to 10.0.0.1:6379"
        raise ConnectionError(message)

    broken = dataclasses.replace(
        deps, graphs=dataclasses.replace(deps.graphs, native=_raising_native)
    )
    _ = fixture
    # detroit-exception: re-patches only the DI-wiring factory, as `_ingestion_run_harness` does.
    monkeypatch.setattr(ingestion_tools, "build_default_pipeline_dependencies", lambda: broken)

    run_id = str(body(call_start_ingestion(_CELEX, _SHORT_NAME))["run_id"])
    wait_for_run(run_id)

    (completion,) = [e for e in store.audit_entries if e.entry.action == "ingestion_run.complete"]
    assert completion.entry.details["reason_code"] == "graph_unavailable"


def test_completed_run_counts_equal_the_graph_delta(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    """The recorded counts equal what the real merge wrote."""
    fixture = _use_real_pipeline_stages(monkeypatch)

    def _count(label: str) -> int:
        rows = cast(
            "list[list[int]]",
            fixture.single_tenant.query(f"MATCH (n:{label}) RETURN count(n)").result_set,
        )
        return rows[0][0]

    run_id = str(body(call_start_ingestion(_CELEX, _SHORT_NAME))["run_id"])
    wait_for_run(run_id)

    (completion,) = [e for e in store.audit_entries if e.entry.action == "ingestion_run.complete"]
    details = completion.entry.details
    assert details["regulatory_instrument_id"] == _RID
    assert details["outcome"] == "fresh"
    assert _count("Obligation") > 0
    assert details["new_obligations"] == _count("Obligation")
    assert details["new_capabilities"] == _count("Capability")
    assert details["matched_capabilities"] == 0


def test_terminal_audit_failure_is_logged_with_run_id_and_the_run_result_is_unchanged(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore, read_lines: ReadLines
) -> None:
    """A lost terminal write is logged under the run id; the worker's result stands."""
    emitter = configure()
    _use_real_pipeline_stages(monkeypatch)
    store.fail_next_complete = 1

    run_id = str(body(call_start_ingestion(_CELEX, _SHORT_NAME))["run_id"])
    wait_for_run(run_id)

    emitter.flush()
    failed = [
        line
        for line in read_lines(resolve_default_log_path())
        if line.get("action") == "background_ingestion_run"
        and line.get("outcome") == "failed"
        and line.get("run_id") == run_id
    ]
    assert [line.get("reason") for line in failed] == ["IngestionRunPersistenceError"]
    assert [e for e in store.audit_entries if e.entry.action == "ingestion_run.complete"] == []


def test_start_ingestion_writes_no_audit_row_for_a_rejected_identity_check(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    """Documents the sync/async asymmetry (D-A): async rejects before any run (or row) exists."""
    fixture = _use_real_pipeline_stages(monkeypatch)
    _ = fixture
    first = str(body(call_start_ingestion(_CELEX, _SHORT_NAME))["run_id"])
    wait_for_run(first)
    before = len(store.audit_entries)

    result = text(call_start_ingestion(_CELEX, _SHORT_NAME))

    assert result.startswith("error[")
    assert len(store.audit_entries) == before


def test_a_failed_opening_row_starts_no_worker_and_releases_the_slot(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    """No row, no audit entry, no pipeline stage, slot free."""
    fixture = _use_real_pipeline_stages(monkeypatch)
    store.fail_next_create = 1

    assert text(call_start_ingestion(_CELEX, _SHORT_NAME)).startswith("error[")

    assert store.audit_entries == []
    assert fixture.stage_order == []
    assert dispatch.in_flight_run_count() == 0


def test_a_rejected_submission_writes_no_audit_entry(
    monkeypatch: pytest.MonkeyPatch, store: InMemoryIngestionRunStore
) -> None:
    store.fail_next_create = 1
    _use_real_pipeline_stages(monkeypatch)

    assert text(call_start_ingestion(_CELEX, _SHORT_NAME)).startswith("error[")

    assert store.audit_entries == []
