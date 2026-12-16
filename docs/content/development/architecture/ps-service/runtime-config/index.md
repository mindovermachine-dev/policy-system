---
title: Runtime Config
description: Settings that can change while the service runs.
---

Runtime Config stores the settings of PS Service that an operator can change without a restart, in the PS state Postgres. Other components register a key with it and read or write the value through it; every change is written to the [Audit](../audit/) trail.

## Domain Concepts

### Runtime config key

An operational configuration value of PS Service; it is not a concept of the PS Conceptual Model, is never a FalkorDB graph node and is never exposed via Cypher.

#### Constraints

| Constraint | Description |
|---|---|
| Registry-gated, not free-form | Each runtime-mutable value is declared once, in code, as a typed `RuntimeConfigKey` (name, value type, validator, audit projection) — the store rejects an unregistered key, or a value that fails its type check or validator, before any write |
| Re-validated on read | A stored value is re-validated against its key's own validator on every read, not just on write — a row hand-edited out of band to an invalid shape never reaches a caller: `get` raises `RuntimeConfigInvalidValueError`. `set` and `reset` still work on such a row, so it can be repaired, and their audit row then has no `old_value` |
| Same-transaction audit | `set` and `reset` write their row and their `runtime_config.*` audit event in one transaction, advisory-locked on the key — either both apply or neither does |
| Always-audited, even no-ops | A `reset` of a key with no row, and a `set` of a value identical to what's already stored, each still write exactly one audit row |
| Projected audit values only | An audit row's `details` may only ever carry what a key's own `audit_value` projection allows through (e.g. a URL with credentials and query string stripped) — never the raw value, never an unvalidated stored blob |

#### Attributes (`runtime_config` row)

| Attribute | Description | Type | Min | Max | Rules |
|---|---|---|---|---|---|
| `key` | The registered key's unique name (e.g. `curated_source.base_url`) | string | — | — | Required; must be registered |
| `value` | The current value, JSON-encoded | jsonb | — | — | Required; must pass the key's own type check and validator |
| `updated_at` | When this value was last written | datetime | — | — | Required |

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python package) | None (`psycopg[binary]`, `pydantic`) | Python 3.14 | `ps-service/src/ps_service/runtime_config/` | `ps_service.runtime_config` |

### Keys

The `runtime_config` table of the PS state Postgres holds the values. The only registered key is Curated Source's override of the catalog source, `curated_source.base_url`. A new runtime-mutable value costs one `register_runtime_config_key` call, not a new storage pattern.

### Audit

The component depends on the shared Audit component, and not the other way round. It registers its own `runtime_config.set` and `runtime_config.reset` actions in Audit's extensible registry. It writes through Audit's public `AuditStore.record`, on the same cursor as its own upsert or delete. Audit has no config-specific hook.

### Concurrency

`set` and `reset` take an advisory lock on the key (`pg_advisory_xact_lock(hashtext('ps_runtime_config:{key}'))`) before they read the old value. This puts concurrent writers on that key in sequence, also when the key has no row yet.

### Failures

The component fails closed:

- A failed connection, or a failed read in `get`, raises `RuntimeConfigUnavailableError`.
- Any database failure inside a `set` or `reset` transaction raises `RuntimeConfigPersistenceError`, and nothing is applied.
- Both carry fixed messages, never host, port or driver text.
- Log entries carry the key and the exception class name, never the value.

Every real Postgres call is recorded in [Dependency Health](../dependency-health/): a failure marks the shared PS state Postgres unhealthy, and the next success marks it healthy again. The stores of Audit and Ingestion Runs feed the same signal.

### Migrations

The component owns its migration directory. The shared `ps_service.persistence` runner applies it at startup, together with those of Audit, Authorization and Ingestion Runs.

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/runtime_config/__init__.py` | Package front door; `MIGRATIONS_DIR` | — |
| `ps-service/src/ps_service/runtime_config/registry.py` | `RuntimeConfigKey`, `define_runtime_config_key`, `register_runtime_config_key`/`resolve_runtime_config_key`/`require_runtime_config_key`, `prepare_runtime_config_value` — the typed key registry | — |
| `ps-service/src/ps_service/runtime_config/store.py` | `RuntimeConfigStore` Protocol; `PsycopgRuntimeConfigStore` — `get`/`set`/`reset`, each in one transaction with the same-cursor audit write | Get, Set, Reset |
| `ps-service/src/ps_service/runtime_config/audit_actions.py` | Typed `details` models for `runtime_config.set`/`.reset`, registered with the shared Audit component | — |
| `ps-service/src/ps_service/runtime_config/errors.py` | `RuntimeConfigError` (base), `RuntimeConfigUnknownKeyError`, `RuntimeConfigInvalidValueError`, `RuntimeConfigUnavailableError`, `RuntimeConfigPersistenceError` | — |
| `ps-service/src/ps_service/runtime_config/migrations/` | `0001_runtime_config.sql`: the `runtime_config` table | — |

## Actions

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| Get | Read and re-validate the stored value for a registered key | No (internal call — the caller, e.g. Curated Source, enforces its own access check where one applies) | n/a (this component enforces no access control of its own) | `key` is registered | Returns the re-validated value, or `None` if no row exists | None (read-only) | PS state Postgres | Not yet set — bounded by one Postgres read | Yes | `RuntimeConfigUnknownKeyError`; `RuntimeConfigUnavailableError`; `RuntimeConfigInvalidValueError` if a stored row no longer validates |
| Set | Validate a new value for a registered key, then upsert it and write one `runtime_config.set` audit row, in one transaction | No (internal call — the caller enforces its own access check, e.g. `SystemAdmin`-or-above via Authorization for `set-catalog-source`) | n/a (this component enforces no access control of its own) | `key` is registered; `value` passes the key's type check and validator | New value stored; one audit row recorded, `old_value` present when a valid prior value existed | Upserts `runtime_config`, writes `audit_events`, in one transaction | PS state Postgres, shared Audit component | Not yet set — bounded by one Postgres transaction | Yes (re-setting the same value changes only `updated_at`; one audit row is still recorded) | `RuntimeConfigUnknownKeyError`/`RuntimeConfigInvalidValueError` rejected before any connection is opened; `RuntimeConfigUnavailableError`; `RuntimeConfigPersistenceError` (write or audit insert failed, rolled back) |
| Reset | Delete a registered key's row (if any) and write one `runtime_config.reset` audit row, in one transaction | No (internal call — same posture as Set) | n/a (this component enforces no access control of its own) | `key` is registered | Row deleted if present (a no-op is not an error); one audit row recorded regardless | Deletes from `runtime_config`, writes `audit_events`, in one transaction | PS state Postgres, shared Audit component | Not yet set — bounded by one Postgres transaction | Yes | `RuntimeConfigUnknownKeyError`; `RuntimeConfigUnavailableError`; `RuntimeConfigPersistenceError` (delete or audit insert failed, rolled back) |
