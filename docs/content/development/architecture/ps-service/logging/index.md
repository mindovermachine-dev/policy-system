---
title: Logging
description: Structured log entries with a run id.
---

Logging writes the structured log entries of every PS Service component to one JSONL file. It also binds a run ID, so that all entries of one pipeline run or request can be found together.

## Domain Concepts

None — shared infrastructure utility.

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python package) | structlog | Python 3.14 | `ps-service/src/ps_service/logging/` | `ps_service.logging` |

Logging is operational and pipeline tracing, not a tamper-evident record of caller identity or access. The [Audit](../audit/) component holds the accountable trail.

### Run ID

The correlation ID (`run_id`) is bound where a primary use case starts, not at every internal call:

- each MCP tool call, except `get-domain-concepts`, which writes no entry of its own
- each REST request that uses the run-id dependency (`provide_run_id`)
- each pipeline run: ingestion, restoration, a change-check sweep and each re-ingest that the sweep starts

Once bound, the ID is on every later entry of that call chain. It follows work into a thread pool or an `asyncio` task, but not into a raw `threading.Thread`, which must bind it again. Entries from startup and from maintenance threads, such as the drift check, carry no `run_id`.

### Fields

The fields follow a convention, not an enforced schema: `component`, `action`, `entity_id` (one or several), `outcome`, `duration_ms`, `run_id` and `timestamp`. Anything else goes in `extra`. The outcome vocabulary is not a closed set.

- Log entries carry no user identifier; actor attribution is in the Audit component.
- What contributors may log, and which outcome labels exist, is in [Logging Conventions](../../../coding-standards/python/#logging-conventions).

### Sink

- The sink is a file named `ps-service.jsonl` in `PS_LOGGING_DIR`, or in `logs/` at the repository root when that variable is not set.
- There is no log rotation.
- One writer thread per process drains an unbounded in-process queue, so a caller never waits for the disk.
- At a normal exit the process waits up to 5 seconds for the queue to drain. A hard kill loses the entries still in the queue.
- A write failure never reaches the calling component, because logging must not break the pipeline it observes. The line goes to stderr instead.
- Logging before `configure()` has installed an emitter is a wiring error and does raise (`LoggingLifecycleError`).

### Failure detail for the operator

When the service entrypoint starts the process, every entry with exactly `outcome="failed"` goes to stderr as well as to the file, so `kubectl logs` shows it. Other labels, such as `failure`, `error` and `warning`, go to the file only. The mirror is off by default, for example in tests.

Every entry that records the text of a caught exception passes it through `failure_detail`, which makes the text safe to log:

- It removes bearer and basic tokens, `key|token|secret|password|authorization=` values, URLs, `host:port` tokens and paths.
- It cuts the text to 300 characters.
- It never raises: when the exception's own `__str__` fails, it returns the class name.

No entry carries a traceback or the `repr` of an exception.

When an ingestion pipeline stage or a restore stage fails with an unexpected exception, the entry carries `failing_stage`, `exception_type` and `detail`.

The HTTP response then carries only the generic `<stage> failed`. A known domain error is different: its scrubbed message goes into the response, and no such entry is written.

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/logging/errors.py` | Component-specific exception types (`LoggingConfigurationError`, `LoggingLifecycleError`) | — |
| `ps-service/src/ps_service/logging/models.py` | Log entry record shape and JSON serialization | EmitLogEntry (record shape) |
| `ps-service/src/ps_service/logging/run_context.py` | Correlation-ID bind/unbind for a call chain | BindRunContext |
| `ps-service/src/ps_service/logging/emitter.py` | Non-blocking write path, including the write-failure fallback | EmitLogEntry (write path) |
| `ps-service/src/ps_service/logging/redaction.py` | `scrub_text` and `failure_detail`: one redaction rule for log fields and response messages | — |
| `ps-service/src/ps_service/logging/facade.py` | Process-wide entry point and default sink resolution | EmitLogEntry (public API), BindRunContext (via re-export) |
| `ps-service/src/ps_service/logging/__init__.py` | Package front door — re-exports only | — |

## Actions

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| BindRunContext | Generate (or accept) a run ID and bind it so all subsequent log entries in this call chain include it | No (internal call) | n/a | Called at a primary-use-case entry point | `run_id` bound for the current call chain; the previous binding is restored at the end of the block | None | None | < 1ms | Yes, for a given run ID | n/a |
| EmitLogEntry | Accept structured fields from a calling component and write a JSON entry to the active log file | No (internal call) | n/a | Logging initialized at process start | Entry appended to the active log file | Writes to `ps-service.jsonl` in the log directory | Local filesystem | < 10ms, non-blocking | Yes (each entry independent) | Write failure falls back to stderr, never raised to the caller; `LoggingLifecycleError` when no emitter is configured |
