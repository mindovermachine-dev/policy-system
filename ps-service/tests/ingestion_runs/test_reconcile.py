"""Startup reconciliation of ingestion runs left `running` by an earlier process.

Runs against the in-memory store, which has the real store's compare-and-swap and audit
semantics (`tests/ingestion_runs/test_store.py` holds both to one contract).
"""

from __future__ import annotations

import dataclasses
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from metrics._scrape import samples

from ingestion_runs._fakes import InMemoryIngestionRunStore
from ps_service.ingestion_runs import IngestionRunRow, dispatch
from ps_service.ingestion_runs.reconcile import (
    INTERRUPTED_RUN_ERROR,
    RECONCILER_AUDIT_ACTOR,
    reconcile_interrupted_runs_at_startup,
    reconcile_orphaned_run,
)
from ps_service.logging import facade
from ps_service.metrics import build_metrics

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from ps_service.metrics import MetricsHandle

_ACTOR = ("actor-subject", "https://issuer.example.com/")
_CELEX = "32024R2847"
_SHORT_NAME = "secret-short-name"
_RUNS = "ps_service_ingestion_runs_total"
_DURATION_SUM = "ps_service_ingestion_run_duration_seconds_sum"


@pytest.fixture
def handle() -> Iterator[MetricsHandle]:
    metrics = build_metrics()
    yield metrics
    metrics.shutdown()


_RECONCILE_ACTIONS = frozenset({"startup_reconcile", "ingestion_run_reconcile"})


@pytest.fixture
def logged(tmp_path: Path) -> Iterator[Callable[[], list[dict[str, object]]]]:
    """Real logging into a temporary file; the callable drains it and returns reconcile entries."""
    log_path = tmp_path / "reconcile.jsonl"
    saved = facade._atexit_registered  # pyright: ignore[reportPrivateUsage]
    facade.configure(log_path=log_path)

    def read() -> list[dict[str, object]]:
        facade.reset_for_tests()  # drain the queue and join the writer thread before reading
        lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
        return [
            {k: v for k, v in line.items() if k != "timestamp"}
            for line in lines
            if line.get("component") == "ingestion_runs"
            and line.get("action") in _RECONCILE_ACTIONS
        ]

    yield read
    facade.reset_for_tests()
    facade._atexit_registered = saved  # pyright: ignore[reportPrivateUsage]


@pytest.fixture(autouse=True)
def _empty_registry() -> Iterator[None]:  # pyright: ignore[reportUnusedFunction]  # pytest autouse fixture
    dispatch.reset_for_tests()
    yield
    dispatch.reset_for_tests()


def _left_running(store: InMemoryIngestionRunStore, *, age_seconds: float = 0.0) -> str:
    """A row a stopped process left `running`: created, never completed, no slot held."""
    run_id = str(uuid.uuid4())
    store.create_run(run_id=run_id, celex=_CELEX, short_name=run_id, actor=_ACTOR)
    if age_seconds:
        store.rows[run_id] = dataclasses.replace(
            store.rows[run_id], submitted_at=datetime.now(UTC) - timedelta(seconds=age_seconds)
        )
    return run_id


def _completions(store: InMemoryIngestionRunStore, run_id: str) -> list[object]:
    return [
        e
        for e in store.audit_entries
        if e.resource_id == run_id and e.entry.action == "ingestion_run.complete"
    ]


def _runs(metrics: MetricsHandle) -> dict[str, float]:
    return {s.labels["outcome"]: s.value for s in samples(metrics.render()[0], _RUNS)}


def test_every_running_row_is_failed_as_interrupted(handle: MetricsHandle) -> None:
    del handle
    store = InMemoryIngestionRunStore()
    first, second = _left_running(store), _left_running(store)

    assert reconcile_interrupted_runs_at_startup(store) == 2

    for run_id in (first, second):
        row = store.rows[run_id]
        assert (row.status, row.result, row.error) == ("failed", None, INTERRUPTED_RUN_ERROR)
        assert row.finished_at is not None


def test_finished_rows_are_left_alone() -> None:
    store = InMemoryIngestionRunStore()
    done = _left_running(store)
    store.complete_run(done, status="succeeded", result={"ok": True}, error=None)
    before = store.rows[done]

    assert reconcile_interrupted_runs_at_startup(store) == 0
    assert store.rows[done] == before


def test_no_running_rows_writes_nothing(handle: MetricsHandle) -> None:
    store = InMemoryIngestionRunStore()

    assert reconcile_interrupted_runs_at_startup(store) == 0

    assert store.audit_entries == []
    assert store.complete_wins == {}
    assert _runs(handle) == {}


def test_a_row_held_by_a_worker_of_this_process_is_never_reconciled() -> None:
    store = InMemoryIngestionRunStore()
    run_id = _left_running(store)
    dispatch.reserve_run_slot(run_id, short_name="held", max_in_flight_runs=1)

    assert reconcile_interrupted_runs_at_startup(store) == 0
    assert store.rows[run_id].status == "running"


class _FinishesBeforeTheWrite(InMemoryIngestionRunStore):
    """Lists a row as `running`, then lets its own worker finish it before any other write."""

    def list_running_runs(self) -> list[IngestionRunRow]:
        rows = super().list_running_runs()
        for row in rows:
            self.complete_run(row.run_id, status="succeeded", result={"ok": True}, error=None)
        return rows


def test_a_row_finished_between_the_list_and_the_write_keeps_its_result(
    handle: MetricsHandle,
) -> None:
    store = _FinishesBeforeTheWrite()
    run_id = _left_running(store)

    assert reconcile_interrupted_runs_at_startup(store) == 0

    assert (store.rows[run_id].status, store.rows[run_id].result) == ("succeeded", {"ok": True})
    assert len(_completions(store, run_id)) == 1
    assert _runs(handle) == {}


def test_startup_then_a_poll_audits_and_counts_the_run_once(handle: MetricsHandle) -> None:
    store = InMemoryIngestionRunStore()
    run_id = _left_running(store)

    reconcile_interrupted_runs_at_startup(store)
    polled = reconcile_orphaned_run(store, store.rows[run_id])

    assert polled.status == "failed"
    assert len(_completions(store, run_id)) == 1
    assert store.complete_wins == {run_id: 1}
    assert _runs(handle) == {"failed": 1.0}


def test_an_unavailable_store_is_logged_by_class_and_never_raises(
    logged: Callable[[], list[dict[str, object]]],
) -> None:
    """Listing fails."""
    store = InMemoryIngestionRunStore()
    run_id = _left_running(store)
    store.unavailable = True

    assert reconcile_interrupted_runs_at_startup(store) == 0

    assert logged() == [
        {
            "component": "ingestion_runs",
            "action": "startup_reconcile",
            "outcome": "failed",
            "reason": "IngestionRunStoreUnavailableError",
        }
    ]
    store.unavailable = False
    assert store.rows[run_id].status == "running"


def test_a_failed_write_skips_only_that_row_and_the_poll_repairs_it_later(
    logged: Callable[[], list[dict[str, object]]],
) -> None:
    """One write fails; the rest go on and the poll path still repairs."""
    store = InMemoryIngestionRunStore()
    broken, fine = _left_running(store, age_seconds=60), _left_running(store)
    store.fail_next_complete = 1

    assert reconcile_interrupted_runs_at_startup(store) == 1

    assert (store.rows[broken].status, store.rows[fine].status) == ("running", "failed")
    entries = logged()
    assert (entries[0]["action"], entries[0]["run_id"], entries[0]["reason"]) == (
        "ingestion_run_reconcile",
        broken,
        "IngestionRunPersistenceError",
    )
    assert (entries[-1]["outcome"], entries[-1]["failed"]) == ("partial", 1)
    assert reconcile_orphaned_run(store, store.rows[broken]).status == "failed"


def test_a_reconciled_row_is_audited_under_the_reconciler_with_reason_interrupted() -> None:
    store = InMemoryIngestionRunStore()
    run_id = _left_running(store)

    reconcile_interrupted_runs_at_startup(store)

    (completion,) = [e for e in store.audit_entries if e.entry.action == "ingestion_run.complete"]
    assert completion.resource_id == run_id
    assert completion.actor == RECONCILER_AUDIT_ACTOR
    assert completion.actor == ("system:ingestion-run-reconciler",) * 2
    assert completion.entry.outcome == "failed"
    assert completion.entry.details["reason_code"] == "interrupted"


def test_a_reconciled_row_counts_one_failed_run_aged_from_its_submission(
    handle: MetricsHandle,
) -> None:
    store = InMemoryIngestionRunStore()
    _left_running(store, age_seconds=90)

    reconcile_interrupted_runs_at_startup(store)

    assert _runs(handle) == {"failed": 1.0}
    [total] = [s.value for s in samples(handle.render()[0], _DURATION_SUM)]
    assert 90.0 <= total < 120.0


def test_the_summary_log_entry_carries_counts_only(
    logged: Callable[[], list[dict[str, object]]],
) -> None:
    store = InMemoryIngestionRunStore()
    run_id = str(uuid.uuid4())
    store.create_run(run_id=run_id, celex=_CELEX, short_name=_SHORT_NAME, actor=_ACTOR)

    reconcile_interrupted_runs_at_startup(store)

    entries = logged()
    assert entries == [
        {
            "component": "ingestion_runs",
            "action": "startup_reconcile",
            "outcome": "success",
            "running": 1,
            "reconciled": 1,
            "failed": 0,
        }
    ]
    text = repr(entries)
    for secret in (_CELEX, _SHORT_NAME, INTERRUPTED_RUN_ERROR, _ACTOR[0]):
        assert secret not in text


def test_an_unexpected_store_exception_never_escapes() -> None:
    class _Exploding(InMemoryIngestionRunStore):
        def list_running_runs(self) -> list[IngestionRunRow]:
            raise RuntimeError

    assert reconcile_interrupted_runs_at_startup(_Exploding()) == 0
