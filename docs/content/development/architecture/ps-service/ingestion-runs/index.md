---
title: Ingestion Runs
description: Tracks ingestions that were started over MCP.
---

Ingesting a regulation takes minutes, so the `start-ingestion` MCP tool returns at once and the work continues on a background
thread. Ingestion Runs stores the status and result of each such run in the PS state Postgres, where `get-ingestion-status`
reads it. It also limits how many runs execute at the same time. The [MCP Interface](../mcp-interface/) is its only caller.

## Domain Concepts

### Ingestion run

An operational record of one catalog ingestion submitted through the `start-ingestion` MCP tool. It holds a run's progress and outcome so that a caller can poll. It is not a concept of the PS Conceptual Model, and the permanent who-did-what record stays in [Audit](../audit/). Synchronous ingestions and the re-ingests of a change check have no row here.

#### Constraints

| Constraint | Description |
|---|---|
| Application-supplied id | `run_id` is the uuid4 that the submitting call's run context already holds, never defaulted by the database, so one id correlates log entries, the live-stage registry, the audit rows and the row. It is random, so a caller cannot enumerate other callers' runs |
| Single-winner terminal write | A run leaves `running` exactly once: the terminal write is a compare-and-swap (`UPDATE ... WHERE status = 'running'`), so a second writer loses and the first result is kept |
| Process-local in-flight registry | The runs that hold a slot are in memory (`dispatch.py`), which assumes the single-replica deployment. A slot is released only after the worker has tried its terminal write |
| At most one in-flight run per `short_name` | A second submission for a `short_name` that already has a run in flight is rejected with `error[ingestion_run_in_progress]: an ingestion run for short_name '<short_name>' is already in progress; ...` before any row or thread exists. This check runs before the cap check, so a duplicate gets the more specific text |
| Bounded in-flight runs | At most `PS_INGESTIONRUNS_MAX_IN_FLIGHT` runs execute concurrently in the process. A submission over the cap is rejected with `error[ingestion_run_capacity_exceeded]: too many ingestion runs are already in progress (limit N); wait for one to finish, then try again`, with no row or thread created. The check-and-reserve is atomic under the registry lock |
| Audited in the same transaction | Accepting a run writes one `ingestion_run.submit` audit row, and the winning terminal write one `ingestion_run.complete` row. Each is in the same transaction as the `ingestion_runs` change, so neither exists without the other. A lost compare-and-swap writes no audit row |
| Sanitized error text only | A failed run stores only the `error[<code>]:` text that `ingest-regulation` would have returned, the fixed generic message, or the fixed interrupted message. It never stores a stack trace or internal detail |

#### Attributes (`ingestion_runs` row)

| Attribute | Description | Type | Min | Max | Rules |
|---|---|---|---|---|---|
| `run_id` | The run's correlation id | uuid | — | — | Primary key; supplied by the application |
| `celex` | The CELEX identifier submitted | text | — | — | Required |
| `short_name` | The `short_name` submitted | text | — | — | Required |
| `actor_subject` | The submitting caller's subject (the fixed sentinel `system:local-test-bypass` under the local-test bypass) | text | — | — | Required |
| `actor_issuer` | The submitting caller's issuer | text | — | — | Required |
| `status` | `running`, `succeeded` or `failed` | text | — | — | Required; CHECK-constrained; default `running` |
| `result` | The success summary, as `ingest-regulation` returns it | jsonb | — | — | Required when `succeeded` (CHECK) |
| `error` | The sanitized failure text | text | — | — | Required when `failed` (CHECK) |
| `submitted_at` | When the run was submitted | datetime | — | — | Required; set by the database |
| `finished_at` | When the run reached a terminal status | datetime | — | — | Set exactly when `status` is not `running` (CHECK) |

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python package) | None (`psycopg[binary]`) | Python 3.14 | `ps-service/src/ps_service/ingestion_runs/` | `ps_service.ingestion_runs` |

### Admission control

- `PS_INGESTIONRUNS_MAX_IN_FLIGHT` caps concurrent runs. It is optional, a positive integer, default 1. Any other value stops
  the service at startup. The Helm chart sets it from `psService.ingestionRuns.maxInFlight` (default 1).
- The registry is process-local, so the cap is per process and assumes `replicas: 1`.
- Run ids are uuid4, so concurrent runs never share a row, a live-stage key or a log `run_id`.

### Background workers

- Workers are daemon threads, so a graceful shutdown never waits on a multi-minute ingestion. A run that is cut short keeps a
  `running` row until the next startup marks it `failed` as interrupted (ReconcileInterruptedRunsAtStartup under
  [Actions](#actions)). A status poll also repairs the run it reads (ReconcileOrphanedRun), which covers a terminal write that
  failed while the process kept running.
- The startup check relies on the single-replica deployment: the old pod stops before the new one starts (`maxSurge: 0`), so
  at startup no live worker can own a `running` row.
- The worker writes the terminal row on its own connection, independent of the submitting call.

### Store and migrations

- The store follows Passkey Signing's pending-approval store: an `IngestionRunStore` Protocol, a `PsycopgIngestionRunStore`, a
  per-call connection (no pool), a single-winner compare-and-swap and its own `migrations/` directory.
- **No own migration runner.** The migration directory is registered with the shared `ps_service.persistence` runner, because
  `ingestion_runs` is ordinary `ps_state` data. That runner is component-agnostic (`MigrationSource`), so components need not
  each carry their own connection or migration machinery. Passkey Signing has a separate runner only because its data is in
  another database, `ps_signing`.
- `get_run` of text that is not a UUID returns `None` without a database call, because Postgres raises an error when a `uuid`
  column is compared with such text.
- Every real Postgres call feeds Dependency Health, the same signal that the stores of Authorization, Audit and Runtime Config
  feed.

### Audit trail

`ps-service/src/ps_service/ingestion_runs/audit_actions.py` registers two actions, as Runtime Config does, and the store writes
them through `AuditStore.record` on its own cursor. The resource type is `ingestion_run` and `resource_id` is the `run_id`.

| Action | When | `outcome` | Status in `details` |
|---|---|---|---|
| `ingestion_run.submit` | The run was accepted | `applied` (the *submission* was applied) | `started` |
| `ingestion_run.complete` | The run succeeded | `applied` | `succeeded` |
| `ingestion_run.complete` | The run failed | `failed` | `failed`, with a `reason_code` |

- `audit_events.outcome` allows only `applied`, `rejected` and `failed`, so the started state is in `details.status`.
- `details` also holds the `celex` and the `trigger`, which is always `async_ingest` for these rows. A completion adds the
  counts of new Obligations, new Capabilities and matched Capabilities.
- A failure is described by an enumerated `reason_code` (for example `pipeline_stage_failed` or `interrupted`). The `error[<code>]:`
  text is only on the run row, never in the audit row.
- A completion is audited under the submitter, read from the compare-and-swap's `RETURNING`. A run that was reconciled,
  at startup or by a status poll, is audited under the sentinel `system:ingestion-run-reconciler` (subject and issuer), passed as `audit_actor`.
- If the audit write fails, the whole transaction rolls back and the store raises `IngestionRunPersistenceError`.
- The started/succeeded/failed log lines of `tool_core`'s `run_mcp_action` are operational logs, not the audit record.

The same two actions are used by synchronous ingestions, change-check re-ingests and the pipeline's own
[system audit row](../ingestion/#audit-anchor). Those rows are written elsewhere, not by this store.

### Failures

The store fails closed. A connection or read failure raises `IngestionRunStoreUnavailableError`, a write failure
`IngestionRunPersistenceError`. Both carry fixed messages, never host, port or driver text. Log entries carry the run id and
the exception class name only.

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/ingestion_runs/__init__.py` | Package front door; `MIGRATIONS_DIR` | — |
| `ps-service/src/ps_service/ingestion_runs/models.py` | `IngestionRunRow`, `IngestionRunStatus` | — |
| `ps-service/src/ps_service/ingestion_runs/errors.py` | `IngestionRunStoreError` (base), `IngestionRunStoreUnavailableError`, `IngestionRunPersistenceError`; outside that base: `IngestionRunInvalidCompletionError`, `IngestionRunCapacityExceededError`, `IngestionRunAlreadyInProgressError` | — |
| `ps-service/src/ps_service/ingestion_runs/audit_actions.py` | `ingestion_run.submit` / `ingestion_run.complete` audit actions: typed `IngestionRunSubmitDetails` / `IngestionRunCompleteDetails`, the `IngestionTrigger` and `IngestionReasonCode` values, pure entry builders, registered with `ps_service.audit` at import | — |
| `ps-service/src/ps_service/ingestion_runs/store.py` | `IngestionRunStore` Protocol; `PsycopgIngestionRunStore` — `create_run`, `get_run`, `list_running_runs`, `complete_run` | CreateRun, GetRun, ListRunningRuns, CompleteRun |
| `ps-service/src/ps_service/ingestion_runs/dispatch.py` | Process-local in-flight registry and background-thread launcher: `reserve_run_slot`, `release_run_slot`, `is_run_in_flight`, `in_flight_run_count`, `start_background_run` | ReserveRunSlot, ReleaseRunSlot, StartBackgroundRun |
| `ps-service/src/ps_service/ingestion_runs/reconcile.py` | Marks runs left `running` with no worker as `failed` (interrupted): `reconcile_orphaned_run`, `reconcile_interrupted_runs_at_startup`, `INTERRUPTED_RUN_ERROR`, `RECONCILER_AUDIT_ACTOR` | ReconcileOrphanedRun, ReconcileInterruptedRunsAtStartup |
| `ps-service/src/ps_service/ingestion_runs/migrations/` | `ingestion_runs` table schema (`0001_ingestion_runs.sql`) | — |

## Actions

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| CreateRun | Insert one row with status `running` | No (internal call — the MCP tool enforces the `ComplianceOfficer` gate) | n/a | `run_id` is a fresh uuid4; its slot is reserved | The row exists with status `running` | Inserts into `ingestion_runs`; writes the `ingestion_run.submit` audit row | PS state Postgres | Bounded by one transaction of two inserts | No | `IngestionRunStoreUnavailableError`; `IngestionRunPersistenceError` (an insert failed, rolled back) |
| GetRun | Read one row by primary key | No (internal call) | n/a | None | The row, or `None` for an unknown or non-UUID id | None (read-only) | PS state Postgres | Bounded by one Postgres read | Yes | `IngestionRunStoreUnavailableError` |
| ListRunningRuns | Read every row whose status is still `running`, oldest submission first | No (internal call) | n/a | None | The `running` rows; empty when there are none | None (read-only) | PS state Postgres | Bounded by one Postgres read | Yes | `IngestionRunStoreUnavailableError` |
| CompleteRun | Flip a `running` row to `succeeded` or `failed`, once | No (internal call) | n/a | A `reason_code` is given exactly when the status is `failed` | `True` for the single call that flipped the row. `False` for any later call, which leaves the first result in place, and for an unknown id | Updates `ingestion_runs`; the winning call writes the `ingestion_run.complete` audit row | PS state Postgres | Bounded by one transaction: one update and one insert | Yes (single-winner compare-and-swap) | `IngestionRunInvalidCompletionError` (wrong `reason_code`; nothing is read or written); `IngestionRunStoreUnavailableError`; `IngestionRunPersistenceError` (a write failed, rolled back) |
| ReserveRunSlot | Atomically admit a run and reserve its in-flight slot before its row is written (rejects a duplicate in-flight `short_name`, then a submission over the `PS_INGESTIONRUNS_MAX_IN_FLIGHT` cap) | No (internal call) | n/a | None | The run id is in the in-flight registry | Mutates the process-local registry | None | Immediate | No (a second call for the same run is rejected as a duplicate `short_name`) | `IngestionRunAlreadyInProgressError` or `IngestionRunCapacityExceededError`, mapped by StartIngestion to `error[<code>]: <message>` with nothing written |
| ReleaseRunSlot | Free a run's slot: when the worker ends, or on any failure before it starts | No (internal call) | n/a | None | The run id is not in the in-flight registry | Mutates the process-local registry | None | Immediate | Yes (a no-op without a slot) | None |
| StartBackgroundRun | Run a unit of work on a daemon thread and release the run's slot when it ends, however it ends | No (internal call) | n/a | A slot is reserved for the run id | The work ran on another thread; the slot is released afterwards | Starts a thread | None | Immediate (the work itself takes minutes) | No | A thread that cannot start releases its slot and raises `RuntimeError` |
| ReconcileOrphanedRun | Mark a `running` row that no in-process worker holds as `failed` (interrupted), so a lost terminal write or a process restart never leaves a run `running` forever (`reconcile_orphaned_run` in `ps-service/src/ps_service/ingestion_runs/reconcile.py`, invoked by GetIngestionStatus in MCP Interface) | No (internal call — the MCP tool enforces the `ComplianceOfficer` gate) | n/a | The row is `running` and its run id is not in the in-flight registry | The row is `failed` with the fixed interrupted message, or unchanged when the store failed. If a worker finished first, its result is returned | A CompleteRun write with `reason_code` `interrupted`; the winning call records a failed run in Metrics | PS state Postgres | Bounded by one CompleteRun and one read | Yes (single-winner compare-and-swap) | Any store error is logged (exception class only) and the row is returned unchanged; it never becomes the poll's error |
| ReconcileInterruptedRunsAtStartup | Mark every `running` row as `failed` (interrupted) once at startup, so a run cut short by a stopped pod does not stay `running` until someone polls it (`reconcile_interrupted_runs_at_startup` in `ps-service/src/ps_service/ingestion_runs/reconcile.py`, called by the PS Service lifespan right after the state migrations and before any request is served; skipped when PS state Postgres is not configured) | No (internal call at startup) | n/a | The state migrations are applied. No worker of the new process holds a slot | Each `running` row is `failed` with the fixed interrupted message, unless another writer finished it first or its write failed | ListRunningRuns, then one CompleteRun per row with `reason_code` `interrupted`, audited under `system:ingestion-run-reconciler`; each winning write records a failed run in Metrics; one `startup_reconcile` log entry with the counts only | PS state Postgres | Bounded by one read and one CompleteRun per `running` row | Yes (single-winner compare-and-swap; a second call finds no `running` rows) | Never stops startup: a failed read or store build is logged by exception class and startup goes on; a failed write is logged for its row and the other rows are still tried. Rows left `running` are repaired by ReconcileOrphanedRun on the next poll |
