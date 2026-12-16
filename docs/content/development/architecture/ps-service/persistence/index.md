---
title: Persistence
description: Connections to PS Postgres, and its migrations.
---

Persistence gives the other components their connections to the PS state Postgres and applies the SQL migrations of that database. The components own their tables and migration files; Persistence only connects, probes, migrates and verifies. It fails closed when the store is not configured or not reachable.

## Domain Concepts

None. Persistence is a shared infrastructure utility, like Logging.

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python package) | None (`psycopg[binary]`) | Python 3.14 | `ps-service/src/ps_service/persistence/` | `ps_service.persistence` |

### Connections

- `connect_from_config` opens one short-lived `psycopg.connect(...)` per call. There is no pool and no connection is kept between calls.
- It fails closed on an unconfigured store: when `PS_STATE_POSTGRES_HOST` is unset it raises `StatePostgresConnectionError` at once, without trying to connect. Every caller (Authorization, Audit, Runtime Config, Ingestion Runs, the Graph Write Gateway) must fail closed too, because a silent no-op would let role-gated actions pass unchecked. Passkey Signing differs: its own probe does nothing when its store is unset, since it has no caller that must fail closed.
- `connect_for_migrations` is used for the startup migrations and the privileged verification. It has no statement timeout (see [Connection bounds](#connection-bounds)).

### Migration runner

- Audit, Authorization, Runtime Config, Ingestion Runs and the Graph Write Gateway own their tables and their migration directories. This package never imports a component package.
- `ps_service.state_migrations` declares the `MigrationSource(component, directory)` entries once, so the service start and the provisioning command apply the same files in the same order. The ordinary sources are `audit`, `authz`, `runtime_config` and `ingestion_runs`. The privileged sources `graph_gateway` and `audit_integrity` are applied only with the admin credential.
- The `.sql` files of a source are applied in filename order, each in its own transaction. A file that is already recorded for its `(component, filename)` pair is skipped, so a second run applies nothing.
- Applied files are recorded in `ps_schema_migrations`. The name differs on purpose from `schema_migrations`, which Passkey Signing's separate runner uses, so the two cannot collide even in the same database.
- Migrations are append-only from the first deployment onward: never edit, renumber or delete an applied file; add a new file with a higher number. The runner never checks the contents of a recorded file again, so an edited file silently diverges from every database that already ran it.

### Privileged migrations

A table owner can always change or drop its own table. Tables whose immutability must not depend on the application role therefore belong to a separate owner role, and `apply_privileged_migrations` creates them.

The operator command `python -m ps_service.graph_gateway.provision` runs it with the admin credential (`PS_STATE_ADMIN_POSTGRES_USER`, `PS_STATE_ADMIN_POSTGRES_PASSWORD`) and the name of the owner role (`PS_STATE_GRAPH_OWNER_ROLE`, default `ps_state_graph_owner`). On one admin connection the command does the following:

1. It applies the ordinary sources with `apply_pending_migrations(..., run_as_role=<application role>)`, so the application role owns those tables as if the service had applied them. A failure here stops the command before any `graph_log` object exists.
2. It creates the owner role if it is absent, without login.
3. It applies the pending `graph_gateway` files, then the `audit_integrity` files. Transactions and tracking are the same as in the ordinary runner, and each object ends up owned by the owner role. The order matters, because `graph_gateway/0001` references `audit_events` by the name it has before `audit_integrity` moves it.

The command refuses to continue if the application role is the owner role or a member of it, if the owner role can log in, or if the application role does not own `ps_schema_migrations`.

It runs as the chart's `ps-state-provision` Job, once per `helm upgrade`. The ordinary startup runner never lists the privileged sources, and the service pod never receives the admin credential.

### Startup verification

After the ordinary migrations, `verify_privileged_migrations_applied` checks the privileged ones, read-only and with application credentials. It runs twice, so that each failure names its own source:

| Source | What must exist, and not be controlled by the application role |
|---|---|
| `graph_gateway` | The five `graph_log` tables |
| `audit_integrity` | The `audit_log` schema, `audit_log.audit_events` and `audit_log.audit_chain_head` |

Each run requires a tracking row for every migration file of the source. The application role controls an object when it owns it or is a member of its owner.

A failure raises `PrivilegedMigrationMissingError`, and startup is fatal. The fixed message names a migration file and the remedy. The file is the one that is not recorded, or the first file of the source when a table, a schema or its ownership is wrong.

### Connection bounds

| Variable | Default | Constraint | Failure symptom | What to tune |
|---|---|---|---|---|
| `PS_STATE_POSTGRES_CONNECT_TIMEOUT_SECONDS` | 5 | Positive, finite number of seconds, rounded up to whole seconds; libpq enforces a 2 second minimum, so a smaller value behaves as 2 | An unreachable or silent server fails the connection within the bound: a request-path call raises the store's fixed unavailable error and marks `state_postgres` unhealthy; at startup the state migration step fails within the bound and is fatal | Raise only for a slow network path |
| `PS_STATE_POSTGRES_STATEMENT_TIMEOUT_MS` | 30000 | Positive integer number of milliseconds | A statement over the limit is cancelled by the server (`QueryCanceled`); the store raises its fixed, sanitized error (no SQL, host or driver text) and marks `state_postgres` unhealthy until the next successful call | Raise for a legitimately long statement, for example `verify_chain` over a large audit table |

- The statement timeout is set only on request-path connections (`connect_from_config`). `connect_for_migrations` is bounded by the connect timeout alone, so a long migration is never cancelled.
- The metrics scrape keeps its own fixed bounds: a 2 second connect timeout and a 2000 ms statement timeout.
- A cancelled statement marks `state_postgres` unhealthy like any other failed call. Dependency Health records the outcome of the most recent call, so the next successful call makes it healthy again. The `/readyz` re-probe, which runs while it reads unhealthy, is such a call.

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/persistence/__init__.py` | Package front door | — |
| `ps-service/src/ps_service/persistence/connection.py` | `connect_from_config`, `connect_for_migrations`, `check_connectivity_from_config` — the PS state Postgres connection helpers and the connectivity probe | CheckConnectivity (PS state Postgres) |
| `ps-service/src/ps_service/persistence/migration_runner.py` | `MigrationSource`, `apply_pending_migrations` (with `run_as_role` and `lock_timeout_seconds`), `MIGRATION_LOCK_KEY` — the component-agnostic SQL migration runner, tracked via `ps_schema_migrations` | ApplyPendingMigrations |
| `ps-service/src/ps_service/persistence/errors.py` | `StatePostgresConnectionError`, `StatePostgresMigrationApplyError`, `StatePostgresMigrationLockError`, `StatePostgresProvisioningError`, `PrivilegedMigrationMissingError` | — |
| `ps-service/src/ps_service/persistence/privileged_migration_runner.py` | `apply_privileged_migrations`, `verify_privileged_migrations_applied` — the admin-credential runner and the read-only startup check | ApplyPrivilegedMigrations, VerifyPrivilegedMigrations |
| `ps-service/src/ps_service/state_migrations.py` | `ORDINARY_STATE_MIGRATION_SOURCES`, `GRAPH_GATEWAY_MIGRATION_SOURCE`, `AUDIT_INTEGRITY_MIGRATION_SOURCE` — the one list of migration sources, kept outside the package because it imports the components | ApplyPendingMigrations, ApplyPrivilegedMigrations, VerifyPrivilegedMigrations |

## Actions

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| CheckConnectivity (PS state Postgres) | Confirm the PS state Postgres instance is reachable — Process Harness's startup probe and its `/readyz` re-probe while it reads unhealthy | No (internal call) | n/a | None | Records the outcome in Dependency Health | One round-trip query (`SELECT 1`) — no write | PS state Postgres | Cheapest real round-trip available; no target set | Yes | Raises `StatePostgresConnectionError` for both an unconfigured store and a configured-but-unreachable one — an unconfigured store is recorded as unhealthy |
| ApplyPendingMigrations | Apply every not-yet-recorded `.sql` migration file of every registered component's migration directory, in list then filename order | No (internal: PS Service startup, and the provision CLI with `run_as_role`) | n/a | `PS_STATE_POSTGRES_HOST` is configured (the composition root makes no call otherwise); with `run_as_role`, the connection may `SET ROLE` to it | Every pending file applied and recorded in `ps_schema_migrations`; returns the filenames actually applied this call (empty on an already-up-to-date database) | Writes DDL plus `ps_schema_migrations` bookkeeping rows, one file's statements + its tracking row per transaction; with `run_as_role` each transaction starts with `SET LOCAL ROLE`, so that role owns the objects; a pending file takes the migration advisory lock and re-checks inside it (a runner with nothing pending never takes it) | PS state Postgres | `lock_timeout_seconds` (default 60) bounds the wait for the advisory lock; otherwise bounded by the pending migrations' own DDL cost | Yes (a repeat run applies nothing new; two concurrent runners record each file once) | `StatePostgresMigrationApplyError` names the failing `component/filename`; a mid-file failure rolls back that file's own transaction, never leaving it half-applied-but-unrecorded; `StatePostgresMigrationLockError` when the lock is not obtained within the timeout; `StatePostgresProvisioningError` (`cannot SET ROLE <role>`) when `run_as_role` cannot be assumed |
| ApplyPrivilegedMigrations | Bring `ps_state` from any state to ready with the admin credential: apply the pending ordinary migrations as the application role (`ApplyPendingMigrations` with `run_as_role`, through `SET ROLE`), then create and migrate the owner-protected tables (the `graph_gateway` component, then the `audit_integrity` component, in that order because `graph_gateway/0001` references `audit_events` by its old name), leaving them owned by a dedicated non-login owner role the application role is not a member of | No (operator command or Helm Job, internal) | n/a | The admin credential and the target database are configured; the admin role can `SET ROLE` to the application role; the database may be empty | Every pending ordinary, `graph_gateway` and `audit_integrity` file applied and recorded in `ps_schema_migrations` (ordinary tables owned by the application role); the owner role exists; the application role holds only the privileges the migration grants; returns the filenames applied (empty when up to date) | Creates the owner role if absent; writes DDL, ownership and grants, and tracking rows (one file's statements and its tracking row per transaction), each pending file under the migration advisory lock | PS state Postgres (admin credential) | The command retries only while no server answers or the server is starting up, within `PS_STATE_PROVISION_CONNECT_TIMEOUT_SECONDS` (default 120); the migration lock wait is bounded by `PS_STATE_PROVISION_LOCK_TIMEOUT_SECONDS` (default 60) | Yes (a repeat run applies nothing) | Refuses to run if the application role is, or is a member of, the owner role, or if the owner role can log in; the command prints one line that names the failing `component/filename` and the error class, or the role or variable at fault, and never SQL, host, password or driver text; an ordinary migration failure exits non-zero before any `graph_log` object is created; an authentication or permission failure exits at once |
| VerifyPrivilegedMigrations | Confirm at startup that the privileged migrations (`graph_gateway` and `audit_integrity`) are in place and the application role does not control the protected tables or the `audit_log` schema | No (startup-only, internal) | n/a | `PS_STATE_POSTGRES_HOST` is configured; the ordinary migrations have been applied | Returns normally only when every privileged migration file is recorded, every protected table exists, and the application role neither owns nor is a member of the owner of any of them | Read-only catalog queries; one log entry per call; no write | PS state Postgres (application credentials only) | One connection, a handful of catalog reads; no target set | Yes | Raises `PrivilegedMigrationMissingError` with fixed text naming a migration file of the failing source (for example `graph_gateway/0001_graph_mutation_log.sql` or `audit_integrity/0001_audit_log_insert_only_hash_chain.sql`), a fixed reason (`migration_not_recorded`, `table_missing`, `state_role_controls_table`, `state_role_controls_schema`) and the remedy; startup treats it as fatal, and the message never carries a host, SQL or driver text |
