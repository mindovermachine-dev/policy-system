---
title: Audit
description: The tamper-evident record of who did what.
---

Audit keeps the insert-only record of who did what to which resource, and when. Every component of PS Service that needs such a record writes it through this one, into a hash-chained table in the PS state Postgres. [Authorization](../authorization/) gates who may read and verify the trail.

## Domain Concepts

### Audit event

An operational record of who did what. It is not a concept of the PS Conceptual Model, never a FalkorDB graph node and never exposed via Cypher.

#### Constraints

| Constraint | Description |
|---|---|
| Insert-only | The database refuses any change or removal of a row, in two layers; see [Insert-only storage](#insert-only-storage). `AuditStore` also defines no update or delete method |
| Tamper-evident hash chain | The database gives every row a gapless `chain_seq`, the hash of the previous row (`prev_row_hash`) and its own `row_hash`, in the inserting transaction, whichever writer inserts. Values a caller supplies for these columns are overwritten; see [Hash chain](#hash-chain) |
| Tamper-evident only | The chain shows a changed, deleted, reordered or truncated row. It does not stop or detect a database superuser or full database compromise that rewrites the entire chain and its head consistently: the hash is unkeyed and there is no external anchor |
| Typed `details` per action | Every `action` string must be registered (via `register_audit_action`) with a Pydantic model that forbids extra fields. `details` is validated against that model before any row is written |
| Same-transaction write | `record` uses the caller's own already-open cursor/transaction — the audit row commits or rolls back atomically together with the state change it documents |
| Standalone write for pre-mutation denials | `record_standalone` opens its own connection/transaction for a denial recorded before any state-changing store method is ever called (e.g. an access-denied grant/revoke) |
| Newest-first, keyset-paginated reads | `query` orders by `(occurred_at, id) DESC` and paginates via an opaque cursor encoding the last row's own `(occurred_at, id)` — never `OFFSET`, whose cost grows with an ever-growing, never-pruned table |
| Extensible registries, not closed enums | Both the action→`details`-model registry and the known-resource-type set are plain module-level registries a new component registers into at import time — never edited here |
| Opening row fail-closed, terminal row best-effort | For an operation whose effect is outside Postgres, the `applied` opening row is written before the effect. If it cannot be written, the operation does not run (REST 503, MCP `error[<code>]:`). A terminal row that cannot be written is logged with the run id, and the caller's result is unchanged |
| No secrets or free text | A row carries an enumerated `reason_code` for a failure and never an invite token, URL, credential, exception message, stack trace or internal path |
| Attributable facts only | A row is written only for a fact that can be attributed to an actor; see [What is not recorded](#what-is-not-recorded) |
| Allow-listed `details` filter | `query` can match `details ->> key = value` only for the keys in `AUDIT_DETAILS_FILTER_KEYS` (`celex`, `regulatory_instrument_id`, `instrument_id`); each key maps to a fixed SQL fragment and an expression index (migration 0002), the value is a bound parameter |

#### Attributes

| Attribute | Description | Type | Min | Max | Rules |
|---|---|---|---|---|---|
| `id` | Row identity | UUID | — | — | Required |
| `occurred_at` | When the event was recorded | datetime | — | — | Required |
| `actor_subject` / `actor_issuer` | The acting principal's identity, or a fixed sentinel (e.g. `system:bootstrap`) for a system-originated event | string | — | — | Required |
| `action` | A registered action name (e.g. `access_role.grant`, `policy.approve`) | string | — | — | Required; must be registered with a typed `details` model |
| `resource_type` | A registered resource type (e.g. `principal`, `policy`) | string | — | — | Required; must be registered |
| `resource_id` | The affected resource's own id | string | — | — | Required |
| `outcome` | `applied` \| `rejected` \| `failed`: whether the effect happened | enum | — | — | Required |
| `details` | The action's own typed payload | object | — | — | Required; validated against `action`'s registered model, extra fields forbidden, `None`-valued fields omitted rather than stored as `null` |
| `chain_seq` | The row's position in the hash chain | integer | 1 | — | Required; assigned by the database, unique and gapless |
| `prev_row_hash` / `row_hash` | The hash of the previous row, and of this row | string | — | — | Required; assigned by the database |

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python package) | None (`psycopg[binary]`, `pydantic`) | Python 3.14 | `ps-service/src/ps_service/audit/` | `ps_service.audit` |

### A standalone component

Audit is not nested under any one consumer, even though `audit_events` lives in the PS state Postgres that several components share. Each emitting component registers its own typed `details` models in the extensible registry, and never edits this package.

| Component | Actions |
|---|---|
| [Authorization](../authorization/) | `access_role.grant`, `access_role.revoke`, `access_role.bootstrap`, `access_role.bootstrap_rejected`, `access.gate` |
| [Passkey Signing](../passkey-signing/) | `passkey.enroll`, `passkey.revoke` |
| [Invitations](../invitations/) | `user.invite`, `owner.enrolment_link` |
| [MCP Interface](../mcp-interface/) | `query.cypher` |
| [Policy Lifecycle](../policy-lifecycle/) | `policy.create_draft`, `policy.propose`, `policy.approve`, `policy.reject`, `policy.revert`, `policy.auto_deprecate` |
| [Graph Cleanup](../graph-cleanup/) | `capability.merge`, `capability.unmerge`, `capability.split`, `capability.release_governance`, `obligation.merge`, `obligation.unmerge`, `role.merge`, `role.unmerge` |
| [Runtime Config](../runtime-config/) | `runtime_config.set`, `runtime_config.reset` |
| [Ingestion Runs](../ingestion-runs/) | `ingestion_run.submit`, `ingestion_run.complete` |
| [Restore](../restore/) | `instrument.restore` |
| REST entry-point layer (`ps-service/src/ps_service/api/`) | `near_miss.resolve`, `export.instrument` |

### Writing a row

- **`record`** never opens its own connection. It runs on the caller's open cursor, so the audit row and the state change it documents share one transaction. Call it as the last statement before the commit: the insert locks the chain head until the transaction ends, and taking that lock last keeps it out of any deadlock cycle.
- **`record_standalone`** and **`record_standalone_with_event_id`** open their own connection and transaction, for a row with no state change to join. The second returns the id of the new row.
- **`record_opening_row`**, **`record_opening_row_with_event_id`** and **`record_follow_up_row`** (`audit/emit.py`) add the failure policy on top: the opening row is fail-closed, the follow-up row is best-effort.

`resolve_audit_actor` decides who a row is attributed to: the verified caller, or `system:local-test-bypass` when there is no caller and the local-test bypass is active. With neither, it raises, so a row is never attributed to a guessed identity.

The component reuses `ps_service.persistence.connect_from_config` for its connections, rather than a parallel configuration. Its own ordinary migration directory creates the table, and the shared [Persistence](../persistence/) runner applies it.

### Reading the trail

The pagination cursor of `query` is an opaque, base64-encoded `"{occurred_at_iso}|{id}"` token. Callers must only pass it back unchanged, and never rely on its internal shape.

### Dependency health

Every Postgres call on the component's own connection (`record_standalone`, `query`, `verify_integrity`) feeds [Dependency Health](../dependency-health/). A failure marks the shared PS state Postgres unhealthy, and the next success marks it healthy again. The stores of other components feed the same signal.

### Insert-only storage

`audit_events` lives in the `audit_log` schema, so every statement against it is schema-qualified.

1. The application role holds only `SELECT` and `INSERT` on `audit_log.audit_events`.
2. Triggers refuse `UPDATE`, `DELETE` and `TRUNCATE` to the role that owns the table. They stay enabled in replica mode.

Only two code paths insert into the table: the audit store, and the system-audit insert of the [Graph Write Gateway](../graph-write-gateway/). A repository test enforces this.

### Hash chain

The database computes the chain, not Python. One trigger function locks the chain-head row and assigns `chain_seq`, `prev_row_hash` and `row_hash`. Every writer is therefore chained the same way: the audit store, the gateway's system-audit insert and a raw insert. The newest link is also kept in `audit_log.audit_chain_head`.

The canonical form, `ps-audit-v1`, has length-prefixed fields, a fixed field order and a locale-independent time and JSON rendering. The form and the hash are defined once, in database functions that the backfill, the chain trigger and the verifier all call. Neither is reimplemented in Python.

The head-row lock serialises concurrent writers and is held until the writer's transaction ends. Two writers never take the same sequence number, and a rolled-back insert leaves no gap. The cost is that audit inserts are serial. A function-level `lock_timeout` of 10 seconds bounds the wait, so a stalled earlier writer produces a named error instead of an unbounded wait.

### Rows with special rules

#### Role-gate denials

A verified caller denied by a request gate (MCP tool or REST route) gets one best-effort `access.gate` row.

- Outcome `rejected`; the actor is the denied principal.
- Resource type `operation`, with the operation name as `resource_id`.
- The details hold only the required role.

Internal role checks (the sign-time re-check, service-layer assertions) write no `access.gate` row. A denied `grant` or `revoke` writes its `access_role.*` `rejected` row and no second one.

#### Passkey enrolment

One best-effort `passkey.enroll` row is written after the credential is stored.

- Outcome `applied`; the actor is the `(sub, iss)` bound to the pending approval.
- Resource type `pending_approval`; `proof` is `approval_code`.

No `passkey.sign` row exists: a signed action's own effect row is the record.

#### Passkey reset

One fail-closed `passkey.revoke` row is written per signing revoke, before the `ps_signing` COMMIT.

- Outcome `applied`; the actor is `system:owner-passkey-reset`/`system`. Cluster access is the only authorization, so PS Service does not know the operator.
- Resource type `principal`, with the revoked subject as `resource_id`.
- The details hold the revoked issuer, `credentials_deleted` and `voided_approval_ids`.

A COMMIT that fails after it is followed by a best-effort `failed` row with `reason_code` `signing_store_unavailable`.

The Authentik side of an owner passkey reset is not in this trail. Its record is the line that the deploy script prints.

#### `run-cypher` use

One best-effort `query.cypher` row is written per `run-cypher` tool call. The tool writes it, never Query Engine or another in-process caller.

- Outcome `applied`, `rejected` or `failed`; resource type `query`.
- The details hold only `row_count`, `truncated` and an enumerated `reason_code`, never the query text or a database error text.

No row is written when the service configuration cannot be loaded, because no audit store exists then.

#### Restore terminal rows

The `details.status` of an `instrument.restore` terminal row says how the restore ended.

| `details.status` | Outcome | Meaning |
|---|---|---|
| `succeeded` | `applied` | The restore is done |
| `failed` | `failed` | The restore failed; `reason_code` says why |
| `rejected` | `rejected` | The graph write gateway refused the restore's group and nothing was logged; `reason_code` is `group_rejected` |
| `committed_apply_pending` | `applied` | The restore is in the graph log and is applied on recovery |

Every graph log group of the restore carries the event id of the opening row.

### What is not recorded

- Authentication outcomes. The identity provider's event log is the record.
- Failed authentication, and denials of a caller with no verified identity. No actor exists.
- Rejected passkey steps.
- Read tools other than `run-cypher`.

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/audit/__init__.py` | Package front door | — |
| `ps-service/src/ps_service/audit/models.py` | `AuditDetails` (base Pydantic type, `extra="forbid"`), `register_audit_action`/`resolve_details_model`, `register_audit_resource_type`/`is_known_resource_type`, `AuditEventRow`/`AuditQueryFilters`/`AuditQueryPage`, `AuditChainVerification`/`AuditChainBreak`, `AUDIT_DETAILS_FILTER_KEYS` | — |
| `ps-service/src/ps_service/audit/store.py` | `AuditStore` Protocol; `PsycopgAuditStore` — `record` (cursor-scoped), `record_standalone` (own connection), `record_standalone_with_event_id` (the same, returning the row id; `EventIdAuditStore` Protocol), `query` (keyset-paginated read), `verify_integrity` (read-only chain verification, on the `AuditChainVerifier` Protocol) | Record, RecordStandalone, RecordStandaloneWithEventId, Query, VerifyIntegrity |
| `ps-service/src/ps_service/audit/actor.py` | `resolve_audit_actor`, `LOCAL_TEST_BYPASS_AUDIT_ACTOR` — who an audited operation is attributed to | ResolveAuditActor |
| `ps-service/src/ps_service/audit/emit.py` | `AuditContext`, `AuditTarget`, `record_opening_row`, `record_opening_row_with_event_id`, `record_follow_up_row` — lifecycle primitives shared by every emitting component; the module docstring holds the row-shape conventions | RecordOpeningRow, RecordFollowUpRow |
| `ps-service/src/ps_service/audit/errors.py` | `AuditUnknownActionError`, `AuditInvalidDetailsError`, `AuditPostgresUnavailableError`, `AuditPersistenceError`, `AuditInvalidCursorError`, `AuditActorUnresolvedError`, `AuditTrailUnavailableError` | — |
| `ps-service/src/ps_service/audit/migrations/0001_audit_events.sql` | `audit_events` table schema (created in `public`; ordinary audit migrations written later must qualify the table as `audit_log.audit_events`) | — |
| `ps-service/src/ps_service/audit/migrations/0002_audit_events_details_indexes.sql` | One expression index per allow-listed `details` filter key | — |
| `ps-service/src/ps_service/audit/privileged_migrations/0001_audit_log_insert_only_hash_chain.sql` | Component `audit_integrity`, applied only by the admin-credential privileged runner, after `graph_gateway`, in one transaction: moves `audit_events` into the `audit_log` schema owned by the non-login owner role, adds the chain columns and head table, backfills pre-existing rows, installs the hash and `verify_chain` functions, the chain trigger and the insert-only triggers, and sets the final privileges | — |

## Actions

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| Record | Validate `details` against `action`'s registered model, then insert one `audit_log.audit_events` row on the caller's own open cursor/transaction | No (internal call — the caller has already authenticated/authorized its own action) | n/a (this component enforces no access control of its own) | `action` is registered with a typed `details` model; caller already holds an open cursor/transaction | One row inserted and its id returned, uncommitted (commits with the caller's own transaction) | Writes `audit_events` (PS state Postgres), within the caller's transaction | None beyond the caller's own connection | < 5ms | No (each call appends a new row; never idempotent by design — insert-only) | `AuditUnknownActionError` for an unregistered `action`; `AuditInvalidDetailsError` for `details` that fails validation — both raised before any `INSERT`; a driver error propagates unchanged |
| RecordStandalone | Open its own connection/transaction, call Record, commit | No (internal call) | n/a | Same as Record | Same as Record, committed in its own transaction | Writes `audit_events` (PS state Postgres), opens/commits its own connection | PS state Postgres | Not yet set — bounded by one Postgres round trip | No (insert-only) | `AuditPostgresUnavailableError` (connection could not be opened) vs. `AuditPersistenceError` (connection opened, insert failed) — distinct failure phases; `AuditUnknownActionError`/`AuditInvalidDetailsError` propagate unchanged |
| RecordStandaloneWithEventId | Same as RecordStandalone, for a caller that links a later write to the audit row | No (internal call) | n/a | Same as Record | Same as RecordStandalone; returns the new row's id | Same as RecordStandalone | PS state Postgres | Not yet set — bounded by one Postgres round trip | No (insert-only) | Same as RecordStandalone |
| RecordOpeningRow | Write the `applied` row of an operation before its effect, fail-closed; `record_opening_row_with_event_id` also returns the row's id | No (internal call) | n/a | Same as Record; the operation has not run | One committed `applied` row | Same as RecordStandalone; a failed write emits one log entry with the error class name | PS state Postgres | Not yet set — bounded by one Postgres round trip | No (insert-only) | Any audit error raises `AuditTrailUnavailableError` with a fixed message; the caller must not run the operation |
| RecordFollowUpRow | Write a terminal or follow-up row after an operation's effect, best-effort | No (internal call) | n/a | Same as Record | Returns `True` when the row was written, else `False` | Same as RecordOpeningRow | PS state Postgres | Not yet set — bounded by one Postgres round trip | No (insert-only) | An audit error is logged and swallowed; the caller's result is unchanged |
| ResolveAuditActor | Decide the `(subject, issuer)` pair a row is attributed to | No (internal call) | n/a | None | The verified caller, or the local-test-bypass sentinel | None | None | CPU-only | Yes | `AuditActorUnresolvedError` when there is no verified caller and the bypass is inactive; the caller must reject the operation |
| Query | Return one filtered, newest-first, paginated page of `audit_log.audit_events` | No (internal call — gated by the calling component's own access check, e.g. Authorization's `ListAuditEvents`) | n/a (this component enforces no access control of its own — filter *validity* is the caller's responsibility) | `cursor`, if given, decodes to a well-formed pagination token | One page of events (≤ `page_size`) plus `next_cursor` (`None` once no further page remains) | None (read-only) | PS state Postgres | Not yet set — bounded by one Postgres read | Yes | `AuditPostgresUnavailableError`; `AuditInvalidCursorError` for a malformed `cursor` |
| VerifyIntegrity | Recompute the whole hash chain inside the database in one consistent snapshot and compare the last row with the recorded head | No (internal call — gated by the calling component's own access check, e.g. Authorization's `VerifyAuditLog`) | n/a (this component enforces no access control of its own) | The state Postgres is reachable; the privileged `audit_integrity` migration is applied | An `AuditChainVerification`: `intact`, `rows_checked`, `head_chain_seq` and, when not intact, the first break (`sequence_gap`, `prev_hash_mismatch`, `row_hash_mismatch` or `head_mismatch`, with the row's `chain_seq`, `id` and `occurred_at`; a `head_mismatch` names no row) | None (read-only; opens its own repeatable-read connection; emits one `audit`/`verify_integrity` log entry) | PS state Postgres | Not yet set — one pass over every row, linear in the size of the trail | Yes | `AuditPostgresUnavailableError`; a tampered trail is a result, not an error |
