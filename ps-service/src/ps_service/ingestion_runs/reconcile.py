"""Reconcile ingestion runs left `running` with no worker: mark them `failed` as interrupted.

A run's worker is a daemon thread (`ps_service.ingestion_runs.dispatch`), so a pod that stops
mid-run leaves its row `running`, and a worker whose terminal write fails leaves it too. Two
callers repair such rows through the one function here:

- `get-ingestion-status` (`ps_service.mcp_interface.ingestion_tools`) reconciles the run it
  polls, which covers a lost terminal write while the process keeps running.
- Startup (`ps_service.main`) reconciles every `running` row once, right after the state
  migrations and before any request is served. The in-flight registry is process-local and
  the deployment runs one replica whose old pod stops before the new one starts
  (`maxSurge: 0`), so no worker of this process can own a row that is `running` at startup.

Every write is `IngestionRunStore.complete_run`, a single-winner compare-and-swap audited under
`system:ingestion-run-reconciler`; only the call that wins it records a failed run in Metrics.
Nothing here raises: a store failure is logged by exception class only and the row stays
`running` for the next attempt.
"""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from ps_service.ingestion_runs.audit_actions import INGESTION_RUN_RECONCILER_ACTOR
from ps_service.ingestion_runs.dispatch import is_run_in_flight
from ps_service.logging.errors import LoggingLifecycleError
from ps_service.logging.facade import emit_log_entry
from ps_service.metrics import record_ingestion_run

if TYPE_CHECKING:
    from ps_service.ingestion_runs.models import IngestionRunRow
    from ps_service.ingestion_runs.store import IngestionRunStore

_COMPONENT = "ingestion_runs"
_RECONCILE_ACTION = "ingestion_run_reconcile"
_STARTUP_RECONCILE_ACTION = "startup_reconcile"

RECONCILER_AUDIT_ACTOR = (INGESTION_RUN_RECONCILER_ACTOR, INGESTION_RUN_RECONCILER_ACTOR)
"""Audit actor of a run completed by reconciliation rather than by its own worker."""

INTERRUPTED_RUN_ERROR = (
    "error[ingestion_run_interrupted]: "
    "the ingestion run was interrupted before it finished; its outcome is unknown"
)
"""The fixed `error` text stored on a reconciled run, as `get-ingestion-status` returns it."""


def reconcile_orphaned_run(store: IngestionRunStore, row: IngestionRunRow) -> IngestionRunRow:
    """Mark `row` failed (interrupted) if it is `running` and no in-process worker holds it.

    Args:
        store: The ingestion-run store to write through.
        row: The row as last read.

    Returns:
        The row read again after the write, or `row` unchanged when it needed no repair, when
        the store failed, or when the row vanished.

    Side Effects:
        At most one `complete_run` write and one read. The call that wins the write records one
        failed run in Metrics, aged from the row's submission time. A store error is logged
        (exception class only) and never raised.
    """
    if not _needs_repair(row):
        return row
    try:
        _complete_as_interrupted(store, row)
        reread = store.get_run(row.run_id)
    except Exception as exc:  # noqa: BLE001 -- a failed reconciliation must never fail its caller
        _log(_RECONCILE_ACTION, "failed", run_id=row.run_id, reason=type(exc).__name__)
        return row
    return reread if reread is not None else row


def reconcile_interrupted_runs_at_startup(store: IngestionRunStore) -> int:
    """Mark every `running` row failed (interrupted); run once at startup, before serving.

    Args:
        store: The ingestion-run store to read and write through.

    Returns:
        How many rows this call moved out of `running`.

    Side Effects:
        One `list_running_runs` read, then one `complete_run` write per row that needs repair.
        Each won write records one failed run in Metrics. Emits one `startup_reconcile` log
        entry with the counts, or with the exception class when listing failed; a failed write
        is logged per row and the remaining rows are still tried. Never raises.
    """
    try:
        rows = store.list_running_runs()
    except Exception as exc:  # noqa: BLE001 -- startup must go on; the poll path still repairs
        _log(_STARTUP_RECONCILE_ACTION, "failed", reason=type(exc).__name__)
        return 0
    reconciled = 0
    failed = 0
    for row in rows:
        if not _needs_repair(row):
            continue
        try:
            if _complete_as_interrupted(store, row):
                reconciled += 1
        except Exception as exc:  # noqa: BLE001 -- one bad row must not stop the others
            failed += 1
            _log(_RECONCILE_ACTION, "failed", run_id=row.run_id, reason=type(exc).__name__)
    _log(
        _STARTUP_RECONCILE_ACTION,
        "success" if failed == 0 else "partial",
        running=len(rows),
        reconciled=reconciled,
        failed=failed,
    )
    return reconciled


def _needs_repair(row: IngestionRunRow) -> bool:
    return row.status == "running" and not is_run_in_flight(row.run_id)


def _complete_as_interrupted(store: IngestionRunStore, row: IngestionRunRow) -> bool:
    """Write the interrupted outcome; record the failed run when this call won. May raise."""
    won = store.complete_run(
        row.run_id,
        status="failed",
        result=None,
        error=INTERRUPTED_RUN_ERROR,
        reason_code="interrupted",
        audit_actor=RECONCILER_AUDIT_ACTOR,
    )
    if won:
        record_ingestion_run("failed", (datetime.now(UTC) - row.submitted_at).total_seconds())
    return won


def _log(action: str, outcome: str, *, run_id: str | None = None, **extra: object) -> None:
    # Diagnostics only: a process with no configured default emitter must still work.
    with contextlib.suppress(LoggingLifecycleError):
        emit_log_entry(
            component=_COMPONENT, action=action, outcome=outcome, run_id=run_id, extra=extra
        )


__all__ = [
    "INTERRUPTED_RUN_ERROR",
    "RECONCILER_AUDIT_ACTOR",
    "reconcile_interrupted_runs_at_startup",
    "reconcile_orphaned_run",
]
