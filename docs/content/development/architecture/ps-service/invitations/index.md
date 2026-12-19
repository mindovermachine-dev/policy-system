---
title: Invitations
description: Creates enrollment invitations in Authentik.
---

Invitations creates the links on which people register with Authentik, the bundled identity provider. It serves the `invite-user` MCP tool, and an operator command that gives the first owner a passkey link.

## Domain Concepts

None. The created invitation is a resource in Authentik (an invitation-stage `Invitation` object), not a concept of the PS Conceptual Model.

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python package) | None (`urllib.request` HTTP POST, injectable transport) | Python 3.14 | `ps-service/src/ps_service/invitations/` | `ps_service.invitations` |

The component is named for what it does, not for the vendor it calls.

### Credential

Every call to Authentik uses PS Service's own configured service credential, never a token supplied by a caller.

| Variable | Required | Meaning |
|---|---|---|
| `PS_AUTHENTIK_API_TOKEN` | Yes | The service credential, sent as a bearer token |
| `PS_AUTHENTIK_BASE_URL` | Yes | The address PS Service reaches Authentik at |
| `PS_AUTHENTIK_PUBLIC_URL` | No; defaults to the base URL | The address a browser reaches Authentik at; every link is built on it |

`create_app` never returns an app if either required variable is unset. This check has no exception for the local-test bypass, unlike the bootstrap-owner check of [Authorization](../authorization/). Skipping it would let the process start and then fail on the first `invite-user` call.

Error messages carry only the HTTP status code or the exception type name, never the raw exception or the token. The outbound request carries a bearer credential, and the text of a transport exception could echo it.

### Enrollment invite

`create_invitation` calls `POST {PS_AUTHENTIK_BASE_URL}/api/v3/stages/invitation/invitations/` with a JSON body:

| Field | Value |
|---|---|
| `name` | `ps-invite-<random>` |
| `single_use` | `true` |
| `fixed_data` | `{"email": <invitee>}` |
| `expires` | Call time + 30 minutes, timezone-aware ISO-8601 |

Authentik requires `name` to be unique. The random suffix, instead of the email, lets a repeat invite to the same address coexist with one that is still pending. An unredeemed invite lapses 30 minutes after creation. This period is fixed, not configurable.

The redemption URL is built from the returned `pk`, with no separate lookup call: `{link base}/if/flow/ps-invite-enrollment/?itoken=<pk>`. The link base is `PS_AUTHENTIK_PUBLIC_URL`, or `PS_AUTHENTIK_BASE_URL` when that is unset.

The component performs no authorization check of its own. The `invite-user` tool requires `SystemAdmin` or above through [Authorization](../authorization/), except under the local-test bypass, which skips the gate. The tool is MCP-only: there is no REST route.

### Audit of an invite

`invite_user_audited` writes one `user.invite` row before the Authentik call. Its outcome is `applied`, and the invitee email is both `invitee_email` and the resource id.

- **Fail-closed opening row.** If the row cannot be written, no invite is created and the tool returns `error[audit_trail_unavailable]: The audit trail is temporarily unavailable; the operation was not performed.`.
- **Best-effort `failed` row.** It follows if the call fails, with an enumerated `reason_code`: `upstream_http_error`, `upstream_unreachable` or `unexpected_error`.
- **No secrets.** The `itoken` and `invite_url` never reach a row or a log line. The email is not logged.

### Owner link

A new installation has no account that can sign in. `python -m ps_service.invitations.owner_link` gives the bootstrap owner (`PS_AUTHZ_BOOTSTRAP_OWNER_SUBJECT`) a link to register a passkey. It runs only inside the PS Service pod (`kubectl exec`), and no REST route or MCP tool exposes it.

The command works in this order:

1. It checks the service credential.
2. It waits for the bundled blueprint, and applies it again after an `error`, up to three times.
3. It looks up the owner. An owner with a registered authenticator gets no link, and nothing changes.
4. It writes the `owner.enrolment_link` audit row, fail-closed, with the actor `system:owner-enrolment`. Nothing is created before this row exists.
5. It creates the owner in the Authentik administrator group, without a password, when the account is missing.
6. It prints a recovery link on the link base, valid for 30 minutes.

If the link cannot be created for an account that this run created, the account is deleted again. An account that existed before is never deleted. The link, the email and the credential are never logged.

`scripts/lib/authentik-owner.sh` performs the same steps for the deploy scripts.

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/invitations/__init__.py` | Package front door — re-exports `invite_user_audited`, `create_invitation`, `InvitationResult`, `AuthentikTransport`, `require_authentik_credential_configured`, the `user.invite` action and its details model, and the credential and invitation errors | — |
| `ps-service/src/ps_service/invitations/client.py` | `create_invitation` — builds and sends the Authentik invitation-stage POST, injectable-transport (`AuthentikTransport` Protocol, defaults to `urllib.request.urlopen`); `InvitationResult(itoken, invite_url)` | CreateInvitation |
| `ps-service/src/ps_service/invitations/service.py` | `invite_user_audited` — writes the `user.invite` rows around `create_invitation` | CreateInvitation |
| `ps-service/src/ps_service/invitations/owner_enrolment.py` | `issue_owner_link` — creates the configured owner in Authentik when missing and returns a single-use passkey link | IssueOwnerLink |
| `ps-service/src/ps_service/invitations/owner_link.py` | Operator command `python -m ps_service.invitations.owner_link` that prints the link | IssueOwnerLink |
| `ps-service/src/ps_service/invitations/audit_actions.py` | Typed `details` for the `user.invite` and `owner.enrolment_link` audit actions, and the `user` resource type, registered with Audit | — |
| `ps-service/src/ps_service/invitations/startup.py` | `require_authentik_credential_configured` — fail-closed presence check for `PS_AUTHENTIK_API_TOKEN`/`PS_AUTHENTIK_BASE_URL`, called once from `create_app`, unconditionally (no local-test-bypass carve-out) | RequireAuthentikCredentialConfigured |
| `ps-service/src/ps_service/invitations/errors.py` | `AuthentikCredentialConfigurationError`, `AuthentikInvitationError`, `OwnerLinkError` | — |

## Actions

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| RequireAuthentikCredentialConfigured | Fail closed at process startup unless both `PS_AUTHENTIK_API_TOKEN` and `PS_AUTHENTIK_BASE_URL` are configured | No (startup-only, internal) | n/a | `create_app` is being constructed | Returns `None` when both are set | None | None | Once per process start | Yes (idempotent given the same config) | Raises `AuthentikCredentialConfigurationError` naming exactly which configuration field(s) are unset (`authentik_api_token`, `authentik_base_url`); it always runs, also under the local-test bypass |
| CreateInvitation | Create a single-use Authentik enrollment invite for a target email, on behalf of the `invite-user` MCP tool | No (internal call — the gating `invite-user` MCP tool's own `SystemAdmin`-or-above check, via the shared `ps.service.authz` component, happens before this is ever called) | n/a (enforced by the calling MCP tool, not this component) | `RequireAuthentikCredentialConfigured` succeeded at startup | Returns an `InvitationResult(itoken, invite_url)` | One `POST` to Authentik's invitation-stage API, using PS Service's own service credential — no local state written. Also records one `user.invite` audit row (the invitee email, `applied`) before the Authentik call, and a `failed` row with an enumerated `reason_code` if the call fails; never the token or URL | Authentik, shared Audit component | Bounded by a 30-second request timeout; no target set | No (each call mints a new invitation `name`/`pk`, even for the same email) | Any failure (DNS, connection refused, timeout, a non-2xx HTTP status, a malformed response) raises `AuthentikInvitationError`, naming at most the HTTP status code or exception type — never the token, never the raw response body. If the opening audit row cannot be written the call is not made and the tool returns `error[audit_trail_unavailable]: The audit trail is temporarily unavailable; the operation was not performed.` |
| IssueOwnerLink | Give a new installation its first account and a link to register a passkey | No (operator command; needs `kubectl exec` access to the pod) | n/a | Authentik is running; the bootstrap owner is an email address | The owner exists in Authentik and a single-use link is printed, or the owner is already registered and nothing changed | Creates an account and a recovery link in Authentik; records one `owner.enrolment_link` audit row before doing so | Authentik admin API, shared Audit component | Seconds; up to about three minutes while Authentik finishes its setup | Yes (a repeat run issues a new link until a passkey is registered) | Raises `OwnerLinkError` with an enumerated `reason_code`; the command prints the message to stderr and exits 1; if the opening row was already written, a best-effort `failed` audit row follows it. If the opening row cannot be written, nothing is created and the command exits 1 |
