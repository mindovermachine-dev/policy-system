---
title: Authorization
description: Checks access roles and access rules, and stores role assignments.
---

Authorization decides what an authenticated caller may do. It stores the access roles that principals hold, checks them for the MCP tools and the REST routes, and runs the operations that grant and revoke them. [Authentication](../authentication/) establishes the caller's identity first.

## Domain Concepts

### AccessRole assignment

An AccessRole is not the `Role` node of `ps-domain-concepts.md`, which is a regulatory concept scoped to a RegulatoryInstrument. The name is different on purpose.

The types of this component are operational access-control data only. They are never a FalkorDB graph node, never exposed via Cypher and never referenced from `ps-domain-concepts.md`.

#### Constraints

| Constraint | Description |
|---|---|
| Closed role set | `AuthenticatedUser` \| `SystemOwner` \| `SystemAdmin` \| `PolicyManager` \| `ComplianceOfficer` — an unrecognized role name is rejected before any store call |
| `AuthenticatedUser` implicit | Every already-authenticated caller has it; only ever persisted as an explicit row for the principal installed by the bootstrap (`granted_by` is `system:bootstrap`) |
| Once-ever bootstrap | While the `access_role_assignments` table is empty, only the principal that the operator configured (`PS_AUTHZ_BOOTSTRAP_OWNER_SUBJECT`/`_ISSUER`) is granted `SystemOwner` + `AuthenticatedUser`, under an advisory lock, when it first resolves its roles. Every other principal against an empty table gets `AuthenticatedUser` alone, recorded as a distinct `access_role.bootstrap_rejected` audit event |
| SystemOwner floor | Revoking the last active `SystemOwner` is blocked — a pre-mutation rule check, and an advisory-locked recount immediately before the delete that defends against a genuine concurrent-revoke race |
| Self-grant/revoke blocked | A caller may not grant or revoke their own access roles, except a `SystemOwner`, who may grant themselves any role and revoke any role from themselves except `SystemOwner` |
| `SystemAdmin` hierarchy | A `SystemAdmin` minimum gate is also satisfied by `SystemOwner` (never the reverse), so the sole bootstrapped owner is never locked out of a `SystemAdmin`-gated action |

#### Attributes

| Attribute | Description | Type | Min | Max | Rules |
|---|---|---|---|---|---|
| `principal_subject` | The principal's OIDC `sub` | string | — | — | Required |
| `principal_issuer` | The principal's OIDC `iss` | string | — | — | Required; the same `subject` under a different `issuer` is a different principal |
| `access_role` | One of the closed `AccessRole` set | enum | — | — | Required |
| `granted_at` | When this assignment was created | datetime | — | — | Required |
| `granted_by_subject` / `granted_by_issuer` | The granting actor's identity, or the bootstrap sentinel `system:bootstrap` | string | — | — | Required |

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python package) | None (`psycopg[binary]`) | Python 3.14 | `ps-service/src/ps_service/authz/` | `ps_service.authz` |

### One enforcement implementation

`ps_service.authz.service` and the request gate are shared: the MCP tools and the REST dependency call the same functions, so there are never two parallel gating mechanisms.

Decision and enforcement are separate:

- **`check_role` decides.** It is pure and read-only: it reads the roles from the store, never bootstraps, writes nothing and does not raise on a denial. Internal callers that are not request gates use it: the sign-time `ComplianceOfficer` re-check in [Graph Cleanup](../graph-cleanup/) and the service-layer assertions of this component. They write no `access.gate` row.
- **`enforce_role_gate` enforces** (`authz/request_gate.py`). It resolves the caller's roles, bootstrapping the configured first owner, then decides. On a denial of a verified caller it writes one best-effort `access.gate` audit row and raises `AccessDeniedError`.

The request gate is the one enforcement path of three callers:

- the MCP tool wrapper;
- the REST dependency `require_access_role(role, operation=...)`;
- the `PolicyManager` check that [Policy Lifecycle](../policy-lifecycle/) runs for `approve-policy` and `reject-policy`, through an enforcer that the MCP tool hands it.

Policy Lifecycle also calls `resolve_active_roles` directly, to let a `SystemOwner` or `SystemAdmin` edit a draft that another principal owns.

The gate cannot be called without an operation name or an audit store. If the audit write fails, the failure is logged by error class name and the caller still receives the denial. Only facts attributable to an actor are audited, so a caller with no verified identity is denied with an operator-log entry and no row.

### Granting and revoking

`grant_role` and `revoke_role` run the same steps:

1. Reject a role name that this flow does not manage.
2. Check that the actor holds a role that may make the change (table below).
3. Run `block_self_target`. For a revoke of `SystemOwner`, then run `enforce_system_owner_floor`.
4. Change the store.

| Role | The actor must hold, to grant it | The actor must hold, to revoke it |
|---|---|---|
| `SystemOwner` | `SystemOwner` | `SystemOwner` or `SystemAdmin` |
| `SystemAdmin` | `SystemOwner` | `SystemOwner` |
| `PolicyManager` | `SystemOwner` or `SystemAdmin` | `SystemOwner` or `SystemAdmin` |
| `ComplianceOfficer` | `SystemOwner` or `SystemAdmin` | `SystemOwner` or `SystemAdmin` |

Every denial in steps 2 to 4 records an `outcome="rejected"` row through the shared [Audit](../audit/) component before the caller sees the error. Every successful change records an `outcome="applied"` row in the same Postgres transaction as the state change.

`grant_role`, `revoke_role`, `list_assignments` and a winning bootstrap emit a `component="authz"` warning log entry whenever exactly one active `SystemOwner` is left. The response payload of the list, grant and revoke tools reports the same condition as `system_owner_floor_warning`.

### Storage

The component owns its role-assignment table (`access_role_assignments`) in the PS state Postgres, through `PsycopgAccessRoleStore`. Each call opens one short-lived connection, and there is no pool.

`resolve_active_roles` bootstraps the configured first owner, under the constraint above. The winning call's `SystemOwner` count is always 1.

### Failing closed

Any store read or write failure raises `AuthorizationStoreUnavailableError`. It never returns a default or empty result.

This includes a failure to record the audit event of a denied grant or revoke: a denial that cannot be proven durably logged is never returned as-is.

### Access to the audit trail

`list_audit_events` and `verify_audit_log` expose the [Audit](../audit/) component's read paths. Both run this component's own `SystemAdmin`-or-above check (`check_role`) before any query, after the surface's request gate has resolved the caller.

`list_audit_events` then validates every filter before it calls `AuditStore.query`: an unknown `action` or `resource_type`, an inverted time range, a `page_size` over 100 and a `details` key that is not allow-listed are all rejected.

### Who satisfies `ComplianceOfficer`

`ComplianceOfficer` has no hierarchy override: `SystemOwner` and `SystemAdmin` do not satisfy it. It gates the ingestion (either source), restore, export and change-check surfaces, and every Graph Cleanup tool.

Graph Cleanup re-checks it for the approval's actor at execution time, because the role may be revoked between preview and signature.

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/authz/__init__.py` | Package front door | — |
| `ps-service/src/ps_service/authz/models.py` | `AccessRole`, `AccessRoleAssignmentRow`, `AccessRoleGrantEvent` | — |
| `ps-service/src/ps_service/authz/rules.py` | `AccessRule`, `AccessRuleContext`, `AccessRuleResult`, `block_self_target`, `enforce_system_owner_floor` — the ABAC extension point, generic over the context type | — |
| `ps-service/src/ps_service/authz/service.py` | `resolve_active_roles`, `check_role`, `decide_role`, `list_assignments`, `grant_role`, `revoke_role`, `list_audit_events`, `verify_audit_log` — the one shared enforcement implementation | ResolveActiveRoles, CheckRole, ListAssignments, GrantRole, RevokeRole, ListAuditEvents, VerifyAuditLog |
| `ps-service/src/ps_service/authz/request_gate.py` | `RoleGate` (operation name plus minimum role) and `enforce_role_gate` — the request gate every MCP tool wrapper and REST role dependency runs: resolve roles, decide, audit a verified caller's denial as `access.gate`, raise | EnforceRoleGate |
| `ps-service/src/ps_service/authz/store.py` | `AccessRoleStore` Protocol; `PsycopgAccessRoleStore` — the real Postgres-backed implementation, incl. the advisory-locked bootstrap and SystemOwner-floor revoke paths | — |
| `ps-service/src/ps_service/authz/audit_actions.py` | Typed `details` models for `access_role.bootstrap`/`.bootstrap_rejected`/`.grant`/`.revoke` and `access.gate` (required role only), plus the `principal` and `operation` resource types, registered with the shared Audit component | — |
| `ps-service/src/ps_service/authz/errors.py` | `AccessRoleAssignmentPersistenceError`, `AccessRoleSystemOwnerFloorRaceError`, `AccessRoleBootstrapConfigurationError` | — |
| `ps-service/src/ps_service/authz/startup.py` | `require_bootstrap_owner_configured` — fail-closed presence check for the bootstrap-owner identity, called once from `create_app` | RequireBootstrapOwnerConfigured |
| `ps-service/src/ps_service/authz/migrations/0001_access_role_assignments.sql` | `access_role_assignments` table schema | — |

## Actions

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| RequireBootstrapOwnerConfigured | Fail closed at process startup unless the RBAC bootstrap-owner identity is configured, or the local-test bypass is active | No (startup-only, internal) | n/a | `create_app` is being constructed | Returns `None` when the bypass is active, or both `PS_AUTHZ_BOOTSTRAP_OWNER_SUBJECT`/`_ISSUER` are set | None | None | Once per process start | Yes (idempotent given the same config) | Raises `AccessRoleBootstrapConfigurationError` naming exactly which variable(s) are unset and the bypass as the local-only alternative |
| ResolveActiveRoles | Resolve a principal's current active `AccessRole` set, implicitly bootstrapping the configured first owner | No (internal call) | n/a | None | Returns the principal's role set, unioned with `AuthenticatedUser`; a call against an empty store either bootstraps `SystemOwner` (the configured owner) or returns `AuthenticatedUser` alone | On the winning bootstrap call only: inserts `SystemOwner`+`AuthenticatedUser` rows and one `access_role.bootstrap` audit event; on an identity mismatch against an empty store, one `access_role.bootstrap_rejected` audit event | PS state Postgres, shared Audit component | Not yet set — bounded by one or two Postgres round trips | Yes | Never falls open on a store failure — raises `AuthorizationStoreUnavailableError` |
| CheckRole | Decide whether a principal's active roles satisfy a minimum `AccessRole`, with `SystemAdmin` also satisfied by `SystemOwner`; a pure, read-only decision for callers that are not request gates | No (internal call) | Whatever minimum the caller specifies | None | Returns a `RoleDecision` (allowed or denied); `raise_if_denied` raises `AccessDeniedError` | None (read-only; never bootstraps, never writes an audit row) | PS state Postgres (reads the principal's roles only) | Not yet set — bounded by one Postgres read | Yes | Does not raise on denial; propagates `AuthorizationStoreUnavailableError` (fail closed) |
| EnforceRoleGate | Request gate: resolve the caller's roles (bootstrapping the configured first owner), decide, audit a verified caller's denial and raise | No (internal call — the MCP tool wrapper or the REST dependency has resolved the caller first) | Whatever minimum the gate declares, per operation name | A `RoleGate` (operation name, minimum role), an audit store and a role store | Returns normally if satisfied | On a denial of a verified caller: one best-effort `access.gate` audit row (outcome `rejected`, operation as resource, required role as details). No row for a caller with no verified identity | PS state Postgres, shared Audit component | Not yet set — bounded by ResolveActiveRoles plus one audit insert on a denial | Yes | Raises `AccessDeniedError` on a denial, also when the audit write fails (the failure is logged by class name only); propagates `AuthorizationStoreUnavailableError` |
| ListAssignments | Return every `access_role_assignments` row plus the SystemOwner-floor warning | No (internal call — gated by its own CheckRole decision) | `SystemAdmin`-or-above | None | Full roster plus `system_owner_floor_warning: bool` | None (read-only) | PS state Postgres | Not yet set — bounded by one or two Postgres reads | Yes | `AccessDeniedError`/`AuthorizationStoreUnavailableError` |
| GrantRole | Grant one of `SystemOwner`/`SystemAdmin`/`PolicyManager`/`ComplianceOfficer` to a target principal of this process's configured issuer | No (internal call — the calling MCP tool/REST dependency resolves the caller's verified identity first) | Per the fixed grant RBAC table (e.g. granting `SystemAdmin`/`SystemOwner` requires the actor already hold `SystemOwner`) | `access_role` names a role this flow manages; actor is not the target, unless the actor is a `SystemOwner` | Idempotent insert into `access_role_assignments`; one `outcome="applied"` `access_role.grant` audit event in the same transaction | Writes `access_role_assignments` + `audit_events` (PS state Postgres) | PS state Postgres, shared Audit component | Not yet set — bounded by one or two Postgres round trips | Yes (re-granting an already-held role is a no-op insert; the audit event is still appended) | `InvalidAccessRoleError`/`AccessDeniedError`/`SelfGrantOrRevokeBlockedError`/`AuthorizationStoreUnavailableError` — a denial's own audit write failing raises `AuthorizationStoreUnavailableError` instead of returning the original denial |
| RevokeRole | Revoke one of the four roles from a target principal, enforcing the SystemOwner floor | No (internal call) | Per the fixed revoke RBAC table; revoking `SystemOwner` requires `SystemOwner` or `SystemAdmin` | `access_role` names a role this flow manages; actor is not the target, unless the actor is a `SystemOwner` revoking a role other than `SystemOwner`; revoking `SystemOwner` must not leave zero active `SystemOwner`s | Delete (no-op if absent) + one `outcome="applied"` `access_role.revoke` audit event in the same transaction | Writes `access_role_assignments` + `audit_events` | PS state Postgres, shared Audit component | Not yet set — bounded by one or two Postgres round trips | Yes | `InvalidAccessRoleError`/`AccessDeniedError`/`SelfGrantOrRevokeBlockedError`/`SystemOwnerFloorViolationError`/`AuthorizationStoreUnavailableError`; a genuine concurrent-revoke race is caught by the store's own advisory-locked recount (`AccessRoleSystemOwnerFloorRaceError`, translated to the same `SystemOwnerFloorViolationError`) |
| ListAuditEvents | Return one filtered, newest-first, paginated page of `audit_log.audit_events`, gated at this component's own `SystemAdmin`-or-above check | No (internal call) | `SystemAdmin`-or-above | Every filter (including the allow-listed `details` key)/`page_size`/`cursor` valid | One page of events plus `next_cursor` | None (read-only) | PS state Postgres, shared Audit component | Not yet set — bounded by one Postgres read | Yes | `AccessDeniedError`/`InvalidAuditQueryFilterError` (naming the specific invalid filter)/`AuthorizationStoreUnavailableError` |
| VerifyAuditLog | Verify the integrity of the audit trail, gated at this component's own `SystemAdmin`-or-above check, which runs before the store is called | No (internal call) | `SystemAdmin`-or-above | None | The `AuditChainVerification` from the Audit component | None (read-only) | PS state Postgres, shared Audit component | Not yet set — one pass over the trail | Yes | `AccessDeniedError`/`AuthorizationStoreUnavailableError` (also raised when the Audit component cannot run the check) |
