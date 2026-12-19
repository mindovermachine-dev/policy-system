---
title: Passkey Signing
description: Approval of an action with a signed passkey.
---

Passkey Signing holds an irreversible graph edit until the person who asked for it signs it with a passkey in a browser. It stores the pending approvals and the enrolled passkeys, serves the approval page, and runs the approved action once the signature is verified. [Graph Cleanup](../graph-cleanup/) creates the approvals and owns the actions.

## Domain Concepts

### Signing credential / Pending approval

These are PS Service's own operational security records, not concepts of the PS Conceptual Model. They are never a FalkorDB graph node and never exposed via Cypher.

#### Constraints

| Constraint | Description |
|---|---|
| Independent relying party | A separate WebAuthn relying party from Authentik's login-time WebAuthn, with its own RP id (PS Service's own hostname, never Authentik's issuer path), its own credential type and its own storage (`signing_credentials`) |
| Separate database | Both tables live in the `ps_signing` database of the PS Postgres server — a database distinct from `ps_state` (Authorization/Audit/Runtime Config), with its own least-privilege role |
| Opaque capability code | A pending approval's high-entropy code is returned to the caller exactly once, at creation; only its `sha256` digest (`code_hash`) is ever persisted — the raw code never reaches storage or a log entry |
| Time-boxed, single-use | A pending approval expires 15 minutes after creation and is consumed exactly once — the `pending` → `signed` transition is an atomic, single-winner compare-and-swap (`UPDATE ... WHERE status = 'pending'`), never a read-then-write |
| No stored challenge | Neither the enrollment nor the signing WebAuthn challenge is ever persisted. Both are recomputed, at the `/options` and the `/verify` step, from fields the row already holds: `id`/`nonce` for enrollment; `tool_name`/`normalized_args`/`actor_subject`/`actor_issuer`/`nonce` for signing |
| Actor-bound | The credential of a signing assertion must belong to the same `(actor_subject, actor_issuer)` as the pending approval. A credential enrolled by another actor never executes the action. If its assertion verifies and the tool has a signing-refusal recorder, the approval is voided and a `failed` row with `reason_code` `signer_not_bound_actor` is recorded; otherwise no row is written. See [Signature by another actor](#signature-by-another-actor) |
| RP-bound credential | A credential counts only for the RP id it was enrolled under. One enrolled under another RP id is not offered for signing and does not count as enrolled |
| Uniform rejection | Every failure of the companion-browser ceremony that concerns the approval or the credential surfaces as the identical generic error (HTTP 404): an unknown id, a wrong or tampered code, an expired or consumed approval, a wrong-actor credential, a lost compare-and-swap race, or a malformed or cryptographically invalid WebAuthn payload. The real reason is recorded server-side only. A `Host` that is not allowed is refused before the approval is read, with HTTP 421 |
| Actor reset | One operation removes everything one actor `(actor_subject, actor_issuer)` can sign with. It never touches another actor's rows, the same subject at another issuer included; see [Actor reset](#actor-reset) |

#### Attributes (`pending_approvals`)

| Attribute | Description | Type | Min | Max | Rules |
|---|---|---|---|---|---|
| `id` | Row identity | string | — | — | Required |
| `code_hash` | `sha256` digest of the one-time capability code | bytes | — | — | Required; the raw code itself is never persisted |
| `tool_name` | The MCP tool this approval was created for (one of the [Graph Cleanup](../graph-cleanup/) tools `merge-capabilities`, `merge-obligations`, `merge-roles`, `release-capability-governance`, `unmerge-entities`, `split-capability`, or `merge-near-misses` for a batch of near-miss merges) | string | — | — | Required |
| `normalized_args` | The tool call's own arguments (e.g. `survivor_id`, `absorbed_id`), canonical-JSON-encoded for the signing challenge | object | — | — | Required |
| `actor_subject` / `actor_issuer` | The requesting caller's verified identity | string | — | — | Required |
| `nonce` | Fresh random bytes, domain-separating this row's challenges from any other | bytes | — | — | Required |
| `display_summary` | The WYSIWYS summary shown to the signer before they approve | object | — | — | Required |
| `status` | `pending` \| `signed` | enum | — | — | Required; `expired` is derived live from `expires_at`, never itself stored |
| `outcome` | The executed action's result (e.g. `survivor_id`/`absorbed_id` with `merged`, or `released`/`unmerged`/`split`; for a batch `merges`, with `winner_id`/`loser_id` per item), or `error`, an object `{"code", "message"}` with a safe message; a row stored with a plain-string `error` is read back with code `approval_failed` | object | — | — | Optional; set only once `status="signed"` |
| `created_at` / `expires_at` | Creation time and its 15-minutes-later expiry | datetime | — | — | Required |

#### Attributes (`signing_credentials`)

| Attribute | Description | Type | Min | Max | Rules |
|---|---|---|---|---|---|
| `id` | Row identity | string | — | — | Required |
| `actor_subject` / `actor_issuer` | The enrolling caller's verified identity | string | — | — | Required |
| `credential_id` | The WebAuthn authenticator's own credential id | bytes | — | — | Required; unique |
| `public_key` | The COSE public key from registration | bytes | — | — | Required; no private key, biometric data, or attestation blob is ever stored |
| `sign_count` | The authenticator's own monotonic signature counter, bumped on every successful signing assertion | integer | — | — | Required |
| `created_at` | Enrollment time | datetime | — | — | Required |
| `rp_id` | The WebAuthn relying-party id the credential was enrolled under | string | — | — | Optional; an enrolment always sets it. A row without it predates the column, is never offered for signing and never counts as enrolled |

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python package) | `webauthn`, FastAPI (companion-browser router), `psycopg[binary]` | Python 3.14 | `ps-service/src/ps_service/passkey_signing/` | `ps_service.passkey_signing` |

The component adds a second, independent factor to irreversible graph edits. Each Graph Cleanup merge, split, release and unmerge needs a verified WebAuthn signature before the write executes. A near-miss merge batch (`merge-near-misses`) is one approval that binds every chosen merge and the review id of each.

### The companion-browser ceremony

The ceremony is served by the same FastAPI app as the REST API:

- `GET /approvals/{id}` returns the page.
- `POST /approvals/{id}/{summary,enroll/options,enroll/verify,sign/options,sign/verify}` runs the steps.

The [Authentication](../authentication/) middleware exempts this path prefix, so the routes are unauthenticated at the bearer-token layer by design. The opaque code of the approval is the only authorization of each request, and this router verifies it. The code travels in the request body. Before that it is in the *fragment* of the approval link, so it never appears in a path or a `Referer` header.

Enrollment and signing challenges are always recomputed from persisted row fields, never read back from a stored value. This is deliberate, and it applies to both ceremonies: the signing challenge cannot drift from the request it was made for.

### Relying party and allowed origins

`PS_PASSKEYSIGNING_ALLOWED_ORIGINS` is an optional, comma-separated list of origins (`scheme://host[:port]`).

| Setting | RP id | Origin | `Host` check |
|---|---|---|---|
| Set | Host of the first origin, whatever `Host` the request carries | The configured origin that the `Host` matches | Every POST route refuses a `Host` outside the list with HTTP 421, before it reads the approval |
| Unset | Host of the request, without the port | Scheme and `Host` of the request | None; startup logs a warning, except under the local-test bypass |

A WebAuthn RP id must be a domain, so an approval link built on a loopback IP address is rewritten to `localhost` (`signable_link_host`).

### Executors

A component registers one approval executor, and optionally one effect verifier, per `tool_name`. Every approval kind runs through this registry, a near-miss merge batch included.

After the signature is consumed, `post_sign_verify` runs the executor registered for the approval's `tool_name`. For a batch, that is the Graph Cleanup `merge-near-misses` executor, which runs each item through the cleanup executor of its kind.

- **No executor:** the request is rejected before the signature is consumed, and the approval stays `pending` until it expires.
- **The executor raises:** one generic safe error is stored as the outcome, and nothing is retried.
- **The executor refuses** (a revoked grant, stale state, a `PendingReview` that is gone or repointed, an unreachable gateway): the refusal is recorded as an `error` object `{"code", "message"}` on the now `signed` row and as a `failed` audit row, never re-raised.

The validity of the signature never depends on whether the write succeeds.

The `normalized_args` of a cleanup approval also carry a digest of the previewed graph state. The signature therefore binds the exact pair and the exact state that the signer saw.

### Who creates and reads an approval

Graph Cleanup creates every approval, the near-miss merge batch included. Only its creator can check it: with `check-cleanup-approval` for the single-edit tools and `check-near-miss-merges` for a batch.

The batch status maps the survivor and absorbed ids of each item to `winner_id` and `loser_id`. `unsettled` is a per-item state that means the outcome is not yet known. It never reaches the signing page, because the sign response carries the stored outcome.

The REST route `POST /near-misses/{review_id}/resolve` only keeps a pair separate.

### Signature by another actor

A component may register one signing-refusal recorder per `tool_name`. Every Graph Cleanup tool that needs an approval has one, `merge-near-misses` included.

When the assertion names a credential of another enrolled actor, the request is always rejected:

- **With a recorder,** the assertion is first verified against that actor's own credential. If it verifies, the approval is voided: it is consumed with a fixed error outcome, so it can never execute. The recorder then writes the owning component's `failed` row under the approval's own action, with the verified signer as actor and `reason_code` `signer_not_bound_actor`. A near-miss batch gets one row per merge. The recorder is best effort: if it fails, the failure is logged and the rejection is unchanged.
- **With an assertion that does not verify, or without a recorder,** no row is written and the approval stays `pending`.

### Audit rows

A row is written only for a fact that can be attributed to an actor.

- **Enrolment** writes one best-effort `passkey.enroll` row, attributed to the approval's bound subject. The caller is identified by the approval code and not by authentication, hence the `proof` field.
- **A rejected ceremony step** writes no row. It stays in the operator log, without the subject.
- **A signed action** writes no `passkey.sign` row. The action's own component records its effect row, with the approver as actor and the approval id.
- **An actor reset** writes a `passkey.revoke` row, described below.

### Actor reset

Actor reset is for a lost or stolen device. In one `ps_signing` transaction it does both of the following:

- It deletes all of the actor's signing credentials, under every `rp_id`.
- It voids every `pending` approval of the actor, expired ones included. Each is consumed with a fixed outcome that tells the requester to ask for a new approval, so its code can no longer enrol, sign or execute. No new status exists.

The next approval that the actor opens reports `needs_enrollment` true, so a new device enrols there. A reset does not end Authentik sign-in: an access token already issued stays valid until it expires, because PS Service verifies access tokens locally by signature and expiry.

**Command.** Actor reset runs only as an operator command inside the PS Service container:

`python -m ps_service.passkey_signing.revoke --subject <s> --issuer <i> [--count-only]`

The container already carries both database configurations: `ps_signing` for the credentials and `ps_state` for the audit row. There is no HTTP or MCP route. Access to the cluster is the only authorization, which is why the audit actor is the system actor `system:owner-passkey-reset` (issuer `system`) and not the operator. The `--reset-owner-passkey` mode of the deploy scripts runs the command through `kubectl exec`, for the owner identity recorded in the release (`psService.authzBootstrapOwner`).

**Output.** The command prints exactly one JSON line on stdout.

| Result | Line | Exit code |
|---|---|---|
| Revoked | `{"status":"revoked","credentials_deleted":N,"voided_approval_ids":[...]}` | 0 |
| Counted (`--count-only`, read-only, writes no audit row) | `{"status":"counted","credentials":N,"pending_approvals":M}` | 0 |
| Failed | `{"status":"failed","reason_code":R}`, where R is `configuration_invalid`, `signing_store_unavailable` or `audit_trail_unavailable` | 1 |

A blank or missing `--subject` or `--issuer` is a usage error: it goes to stderr, with exit code 2 and no JSON line.

The `passkey_revoke` log entry goes to the service's operator log (`ps-service.jsonl` in `PS_LOGGING_DIR`), and a failed entry also to stderr. The output and the log entry never carry the subject or the issuer.

**Audit.** One fail-closed `passkey.revoke` row is written inside the `ps_signing` transaction, before its COMMIT. If it cannot be written, nothing is revoked.

| Field | Value |
|---|---|
| Outcome | `applied` |
| Actor | `system:owner-passkey-reset`/`system` |
| Resource | Type `principal`, id the revoked subject |
| Details | The revoked issuer, the number of credentials deleted and the ids of the approvals voided (zero and empty when there was nothing to revoke) |

If the COMMIT then fails, a best-effort `failed` row follows, with `reason_code` `signing_store_unavailable` and the counts of the transaction that did not commit. Only when that row also cannot be written does an `applied` row stand without its effect, and a re-run completes the reset. The revoked subject is never written to a log entry.

### Storage

Every store method opens, uses and closes its own connection (`connect_from_config`, no pool). The connection helper and the migration runner are separate from the shared [Persistence](../persistence/) component, because this data lives in a different database (`ps_signing`) with its own credentials.

The database is optional. When `PS_PASSKEYSIGNING_POSTGRES_HOST` is unset, startup skips the migrations and the connectivity check. When it is set, a failed migration or check is a logged warning and never stops startup.

### Connection bounds (passkey signing Postgres)

| Variable | Default | Constraint | Failure symptom | What to tune |
|---|---|---|---|---|
| `PS_PASSKEYSIGNING_POSTGRES_CONNECT_TIMEOUT_SECONDS` | 5 | Positive, finite number of seconds; libpq enforces a 2 second minimum | An unreachable or silent server fails the connection within the bound: approvals fail with the stores' fixed errors. At startup it stays a logged warning and marks `passkey_signing_postgres` unhealthy | Raise only for a slow network path |
| `PS_PASSKEYSIGNING_POSTGRES_STATEMENT_TIMEOUT_MS` | 30000 | Positive integer number of milliseconds | A statement over the limit is cancelled (`QueryCanceled`); the store raises its fixed, sanitized error | Raise for a legitimately long statement |

The startup migration connection is bounded by the connect timeout alone.

Only the connectivity check records the health of `passkey_signing_postgres`, and it runs once, at startup. A store call that fails or succeeds later does not change it.

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/passkey_signing/__init__.py` | Package front door | — |
| `ps-service/src/ps_service/passkey_signing/models.py` | `PendingApprovalRow`, `SigningCredentialRow` | — |
| `ps-service/src/ps_service/passkey_signing/service.py` | `_require_pending_and_unexpired`, `_compute_sign_challenge` — shared companion-browser-router helpers | — |
| `ps-service/src/ps_service/passkey_signing/webauthn_rp.py` | `rp_id_and_origin`, `request_host_is_allowed`, `enrollment_challenge`, `build_registration_options`, `verify_registration`, `build_authentication_options`, `verify_authentication`, `signable_link_host` — PS Service's own WebAuthn relying party | — |
| `ps-service/src/ps_service/passkey_signing/router.py` | `build_passkey_signing_router`, `require_allowed_signing_host` — the companion-browser ceremony's `APIRouter`; every POST route refuses a `Host` outside the configured allowed origins (HTTP 421): `GET /approvals/{id}`, `POST /approvals/{id}/summary`, `.../enroll/options`, `.../enroll/verify`, `.../sign/options`, `.../sign/verify` | GetApprovalShell, PostApprovalSummary, PostEnrollOptions, PostEnrollVerify, PostSignOptions, PostSignVerify |
| `ps-service/src/ps_service/passkey_signing/error_handlers.py` | `reject`, `reject_on_webauthn_failure` — maps every router failure mode to the identical generic rejection, logging the real reason server-side only | — |
| `ps-service/src/ps_service/passkey_signing/audit_actions.py` | Typed `details` for the `passkey.enroll` audit action (`proof`, always `approval_code`) and the `passkey.revoke` audit action (`revoked_issuer`, `credentials_deleted`, `voided_approval_ids`, optional `reason_code`), and the `pending_approval` and `principal` resource types, registered with Audit | — |
| `ps-service/src/ps_service/passkey_signing/executors.py` | `register_approval_executor`/`resolve_approval_executor`, `register_effect_verifier`/`resolve_effect_verifier`, `register_signing_refusal_recorder`/`resolve_signing_refusal_recorder`, `SignerIdentity` — the per-`tool_name` registry of what runs on a signed approval, of how a signed approval's effect is later verified, and of who audits an approval another actor signed | — |
| `ps-service/src/ps_service/passkey_signing/store.py` | `PendingApprovalStore` Protocol; `PsycopgPendingApprovalStore`; `connect_from_config`/`connect_for_migrations`/`check_connectivity_from_config` for the `ps_signing` database | CheckConnectivity (Passkey Signing Postgres) |
| `ps-service/src/ps_service/passkey_signing/signing_credential_store.py` | `SigningCredentialStore` Protocol; `PsycopgSigningCredentialStore` | — |
| `ps-service/src/ps_service/passkey_signing/revocation.py` | `SigningRevocationStore` Protocol; `PsycopgSigningRevocationStore`; `revoke_actor_signing`, `read_actor_signing_state`, `PASSKEY_RESET_ACTOR` — actor reset and its read-only count, every statement scoped by `(actor_subject, actor_issuer)` | RevokeActorSigning, CountActorSigning |
| `ps-service/src/ps_service/passkey_signing/revoke.py` | The operator command `python -m ps_service.passkey_signing.revoke` and its one-line JSON output contract | RevokeActorSigning, CountActorSigning |
| `ps-service/src/ps_service/passkey_signing/migration_runner.py` | This component's own hand-rolled migration runner, applied against `ps_signing` (separate from the shared `ps_service.persistence` runner) | — |
| `ps-service/src/ps_service/passkey_signing/errors.py` | `PendingApprovalPersistenceError`, `PasskeySigningPostgresConnectionError`, `MigrationApplyError`, `SigningCredentialPersistenceError`, `SigningRevocationPersistenceError` | — |
| `ps-service/src/ps_service/passkey_signing/migrations/` | `0001_pending_approvals.sql`, `0002_signing_credentials.sql`, `0003_signing_credentials_rp_id.sql` — the `pending_approvals`/`signing_credentials` table schemas | — |

## Actions

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| GetApprovalShell | Serve the generic companion-browser HTML shell for an approval link | No (unauthenticated by design; the per-approval code is the authorization) | n/a | None | Byte-identical HTML regardless of the approval's real state — the handler never looks the row up | `Referrer-Policy: no-referrer` response header | None | < 10ms | Yes | n/a (static content, no lookup) |
| PostApprovalSummary | Verify the opaque code and return the WYSIWYS summary for display | No (unauthenticated; the code is the authorization) | n/a | `code` matches the row's `code_hash`; row is `pending` and unexpired | Returns `{status, display_summary, needs_enrollment}`; `needs_enrollment` is true when the actor has no credential for this RP id | None (read-only) | Passkey Signing Postgres | Not yet set | Yes | `PendingApprovalInvalidOrExpiredError` for any unknown id, wrong code, or expired/consumed row — generic body, real reason logged server-side only |
| PostEnrollOptions | Generate WebAuthn registration ("create") options for a new signing credential | No (unauthenticated; the code is the authorization) | n/a | Code verified; row `pending` and unexpired | Returns `PublicKeyCredentialCreationOptions` (JSON) | None | Passkey Signing Postgres | Not yet set | Yes | `PendingApprovalInvalidOrExpiredError` |
| PostEnrollVerify | Verify a WebAuthn registration response and persist the new signing credential | No (unauthenticated; the code is the authorization) | n/a | Code and pending/unexpired guard re-verified independently of PostEnrollOptions | Returns `{status: "enrolled"}`; a new `signing_credentials` row exists for this approval's actor | Writes `signing_credentials` (`ps_signing`); after the credential insert, one best-effort `passkey.enroll` audit row (outcome `applied`, actor the `(sub, iss)` bound to the pending approval, resource the pending approval id, `proof` `approval_code`) | Passkey Signing Postgres, shared Audit component | Not yet set | No (each successful call enrolls a new credential) | `PendingApprovalInvalidOrExpiredError` — covers a malformed WebAuthn payload or a genuine verification failure too, never left to the app-wide generic 500 handler |
| PostSignOptions | Generate WebAuthn authentication ("get") options for the signing ceremony | No (unauthenticated; the code is the authorization) | n/a | Code verified; row `pending` and unexpired | Returns `PublicKeyCredentialRequestOptions` (JSON), scoped to the credentials that the approval's own actor enrolled under this RP id | None | Passkey Signing Postgres | Not yet set | Yes | `PendingApprovalInvalidOrExpiredError` |
| PostSignVerify | Verify a WebAuthn assertion and, on success, execute the executor registered for the approval's `tool_name` (a near-miss merge batch is a `merge-near-misses` approval) | No (unauthenticated; the code is the authorization) | n/a | Code verified; the assertion's credential belongs to the approval's own actor; cryptographic verification succeeds; an executor is registered for the approval's `tool_name` (checked before the compare-and-swap, so an unregistered kind is rejected and the approval stays `pending`); the `pending`→`signed` compare-and-swap wins | Row flips to `status="signed"`; the credential's `sign_count` is bumped; the registered executor runs (or a safe error is recorded) exactly once; with no Graph Write Gateway a cleanup-kind approval returns the executor's sanitized error and the approval is consumed | Writes `pending_approvals`/`signing_credentials` (`ps_signing`); delegates to the registered executor (for a cleanup kind, Graph Cleanup's, which audits first and submits its writes to the Graph Write Gateway) | Passkey Signing Postgres, Graph Cleanup, Graph Write Gateway | Not yet set | No (the signature and the merge each execute at most once per approval) | `PendingApprovalInvalidOrExpiredError` for every failure mode (unknown id, wrong/expired code, wrong-actor credential, malformed or cryptographically-invalid assertion, no registered executor, a lost compare-and-swap race) — the real reason is recorded server-side only; a wrong-actor assertion that verifies against its own credential, for a tool with a signing-refusal recorder, is still rejected but first voids the approval and is recorded by the owning component as a `failed` row (`signer_not_bound_actor`, the signer as actor), without advancing that credential's `sign_count`; a refusal at execution time (revoked grant, stale state, a vanished `PendingReview`) is recorded as a safe error on the outcome and a `failed` audit row, never re-raised (the signature stays consumed regardless) |
| RevokeActorSigning | Remove everything one actor can sign with: delete all of its signing credentials and void all of its pending approvals | No HTTP or MCP route; operator command in the PS Service container, cluster access is the only authorization | One `(subject, issuer)` pair, given on the command line | Both the `ps_signing` and the `ps_state` databases are configured and reachable | No `signing_credentials` row and no `pending` approval remains for that actor; every other actor's rows are unchanged; prints `{status: "revoked", credentials_deleted, voided_approval_ids}` | Deletes `signing_credentials` and consumes `pending_approvals` with a fixed ask-again outcome (`ps_signing`, one transaction); writes the `passkey.revoke` audit row (`ps_state`) before that transaction commits | Passkey Signing Postgres, shared Audit component | Not yet set — bounded by the Postgres connect and statement timeouts | Yes (a re-run deletes and voids nothing more and writes a zero-count row) | One JSON line `{status: "failed", reason_code}`, exit 1: `configuration_invalid` (nothing done), `audit_trail_unavailable` (the audit row could not be written; nothing changed), `signing_store_unavailable` (the signing database failed; nothing changed, or the COMMIT failed after the audit row and a `failed` follow-up row was attempted) |
| CountActorSigning | Count one actor's signing credentials and pending approvals | No HTTP or MCP route; operator command (`--count-only`) | One `(subject, issuer)` pair | The `ps_signing` database is configured and reachable | Prints `{status: "counted", credentials, pending_approvals}` | None (read-only, no audit row) | Passkey Signing Postgres | Not yet set — one Postgres read | Yes | `{status: "failed", reason_code}`, exit 1 |
| CheckConnectivity (Passkey Signing Postgres) | Confirm the `ps_signing` database is reachable | No (internal call) | n/a | None | Records the outcome in Dependency Health; does nothing when `PS_PASSKEYSIGNING_POSTGRES_HOST` is unset | One round-trip query — no write | Passkey Signing Postgres | Cheapest real round-trip available; no target set | Yes | Raises `PasskeySigningPostgresConnectionError` on failure |
