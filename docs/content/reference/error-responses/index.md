---
title: Error responses
description: The REST error body, every error code with its HTTP status, MCP tool errors and approval outcome errors.
---

## REST error body

Every REST error response of PS Service has this JSON body:

```json
{
  "error": {
    "code": "celex_already_ingested",
    "message": "...",
    "failing_stage": null
  },
  "run_id": null
}
```

| Field | Type | Value |
| --- | --- | --- |
| `error.code` | string | One of the codes in [REST error codes](#rest-error-codes) |
| `error.message` | string | A message safe to show to the caller; it never holds a token, a request path, a query or a stack trace |
| `error.failing_stage` | string or `null` | The name of the stage that failed, for a stage failure; otherwise `null` |
| `run_id` | string or `null` | The run id of the request, if one was bound; otherwise `null` |

Two endpoints keep their own body, also when they fail:

| Endpoint | Body |
| --- | --- |
| `/livez` | `200` `{"status": "alive"}` |
| `/readyz` | `200` `{"status": "ready"}` or `503` `{"status": "not_ready"}` |

See [Status and metrics](../status-and-metrics/) for both probes.

## REST error codes

| Code | HTTP status | Returned when |
| --- | --- | --- |
| `access_denied` | 403 | The caller's access roles do not allow the action |
| `audit_trail_unavailable` | 503 | The opening audit row could not be written, so the operation was not performed |
| `authorization_store_unavailable` | 503 | The state Postgres could not be reached for a role-gated action |
| `catalog_identifier_not_found` | 404 | A `POST /ingestions` request named a CELEX that does not exist on Cellar/ELI |
| `catalog_source_override_unavailable` | 503 | The catalog-source override could not be read |
| `celex_already_ingested` | 409 | The CELEX is already in the live graph |
| `curated_source_unavailable` | 502 | The configured curated-content source could not be fetched |
| `export_config_incomplete` | 503 | The configuration has no embedding model, which export needs |
| `export_instrument_not_found` | 404 | A `POST /exports` `instrument_id` names no ingested instrument |
| `export_stage_failed` | 502 | An export stage failed; `failing_stage` names it |
| `export_unresolved_near_misses` | 409 | The instrument of a `POST /exports` still has unresolved near-miss reviews |
| `graph_write_unavailable` | 503 | No Graph Write Gateway exists, so the request would have to write to a graph directly |
| `ingestion_config_incomplete` | 503 | The configuration is missing a value the pipeline needs |
| `internal_error` | 500 | An unexpected error; the message is always `An internal error occurred.` |
| `internal_seed_invalid` | 422 | An internal seed document is malformed, carries an unknown label, or is not internal |
| `invalid_access_role` | 400 | A grant or revoke named an access role outside the roles this flow manages |
| `invalid_audit_query_filter` | 400 | An audit query filter or pagination argument is invalid |
| `method_not_allowed` | 405 | The route does not accept the method; the `Allow` header lists the methods it accepts |
| `not_found` | 404 | No route matches the path |
| `owner_required` | 401 | A `POST /ingestions` internal seed carries a Policy but the caller is not verified |
| `pending_approval_invalid_or_expired` | 404 | The code or state of an `/approvals/{id}/*` call failed verification |
| `pending_review_not_found` | 404 | A `POST /near-misses/{review_id}/resolve` review id does not exist or was already resolved |
| `pipeline_stage_failed` | 502 | An ingestion pipeline stage failed and later stages were skipped; `failing_stage` names it |
| `rate_limited` | 429 | The caller sent more requests than its [rate limit](../service-limits/#request-rate) allows; the `Retry-After` header gives the seconds to wait |
| `request_body_too_large` | 413 | The request body, by its `Content-Length` or as it is read, exceeds the configured maximum body size |
| `restore_artifact_rejected` | 422 | A `POST /restorations` artifact failed integrity or schema-version verification |
| `restore_instrument_id_ambiguous` | 409 | The `instrument_id` matches more than one catalog entry, ignoring letter case |
| `restore_instrument_id_not_found` | 404 | The `instrument_id` matches no catalog entry in any letter case |
| `restore_stage_failed` | 502 | A restore stage failed; `failing_stage` names it |
| `review_kind_unsupported` | 409 | A stored near-miss review has a kind that PS Service cannot resolve |
| `self_grant_revoke_blocked` | 403 | The caller tried to grant or revoke one of their own access roles |
| `service_not_ready` | 503 | PS Service is still starting; the `Retry-After` header gives the seconds to wait |
| `short_name_collision` | 409 | The `short_name` is already claimed by an instrument with a different CELEX |
| `signing_host_not_allowed` | 421 | An `/approvals/{id}/*` POST arrived on a `Host` that is not configured |
| `system_owner_floor_violation` | 403 | The revoke would leave no active SystemOwner |
| `unauthenticated` | 401 | The request has no valid token; the `WWW-Authenticate` header names the resource metadata URL |
| `validation_error` | 422 | The request failed validation; the message is always `Request validation failed.` |

Any other HTTP error status gets a code made from its standard reason phrase, in lower case with underscores, and
that phrase followed by a full stop as its message.

## MCP tool errors

An MCP tool that fails returns a text result in this form:

```text
error[<code>]: <message>
```

An `/mcp` request over the [rate limit](../service-limits/#request-rate) is refused before it reaches a tool: it
gets the HTTP `429` REST error body with the code `rate_limited` and a `Retry-After` header, not a tool result.

The code is the REST code of the same error when it has one, for example
`error[access_denied]: ...`. An error with no REST code uses one of the codes below. An unexpected error returns
`error[internal_error]: an unexpected error occurred`.

| Code | Returned when |
| --- | --- |
| `approval_status_unavailable` | The status of an approval could not be settled |
| `audit_trail_unreadable` | The audit trail could not be read |
| `curated_source_unavailable` | Fetching from the configured curated-content source failed |
| `domain_concepts_unavailable` | The `ps-domain-concepts` resource is unavailable |
| `graph_cleanup_rejected` | The cleanup operation is not allowed on the current graph state |
| `graph_unavailable` | The policy graph could not be read or written |
| `graph_unseeded` | The target graph has no content, so the query was not run |
| `ingestion_run_capacity_exceeded` | Another ingestion run would exceed the configured number of runs in progress |
| `ingestion_run_in_progress` | A run for the same `short_name` is already in progress |
| `ingestion_run_interrupted` | The ingestion run was interrupted before it finished; its outcome is unknown |
| `ingestion_run_store_unavailable` | The ingestion run store failed |
| `invitation_failed` | The Authentik invitation could not be created |
| `llm_interface_unavailable` | The LLM Interface is unavailable |
| `pending_approval_not_found` | No pending approval of the caller has that id |
| `policy_capability_already_governed` | `create-policy-draft` named Capabilities already governed by a Policy |
| `policy_capability_not_found` | `create-policy-draft` named Capabilities that do not exist |
| `policy_control_not_found` | No Control has that id |
| `policy_draft_access_denied` | The caller tried to read or act on a draft Policy they do not own |
| `policy_governance_conflict` | `approve-policy` found that the Capabilities governed by the superseded Policy changed |
| `policy_incomplete_for_proposal` | A Policy was proposed with no Standard attached |
| `policy_invalid_status_transition` | The lifecycle action is not allowed from the Policy's status |
| `policy_not_found` | No Policy has that id |
| `policy_self_approval_blocked` | The owner of a Policy tried to approve or reject it |
| `policy_standard_not_found` | No Standard has that id |
| `policy_supersede_prior_not_approved` | `supersedes_policy_id` names a Policy that is not `approved` |
| `policy_title_already_exists` | The title of a `create-policy-draft` call is already used by a Policy |
| `query_failed` | The graph database failed while the query ran |
| `runtime_config_invalid_value` | A value failed its setting's type check or validator |
| `runtime_config_unavailable` | The state Postgres could not be reached or read |
| `runtime_config_write_failed` | A `set` or `reset` write, or its audit row, failed |
| `unauthenticated` | The tool needs an authenticated caller and the call has none |
| `unknown_argument` | The tool call passed an argument the tool does not accept |
| `write_clause_rejected` | The query contains a write clause, so it was not run |

## Approval outcome errors

A signed approval that did not carry out its action has an `error` object in its `outcome`. Each item of a
`merge-near-misses` batch outcome has the same object in its `error` field.

```json
{ "error": { "code": "approval_stale", "message": "..." } }
```

| Code | Returned when |
| --- | --- |
| `acknowledgment_missing` | The governance change was not acknowledged in the approval; nothing was changed |
| `action_not_audited` | The action was not performed because it could not be audited; nothing was changed |
| `action_write_failed` | The action could not be completed; check the approval's status before retrying |
| `approval_action_failed` | The action could not be carried out because of an unexpected error |
| `approval_failed` | The approval was stored before outcome errors had codes; the message is the stored text |
| `approval_interrupted` | The approved action did not take effect |
| `approval_signer_refused` | Someone other than the person the approval was issued to signed it |
| `approval_stale` | The graph changed since the preview; nothing was changed |
| `approval_unusable` | The approval could not be executed |
| `approval_voided` | The approver's signing passkeys were reset, which cancelled the approval |
| `approver_role_revoked` | The approver no longer holds the required role |
| `audit_trail_unreadable` | The audit trail could not be read; nothing was changed |
| `graph_cleanup_rejected` | The cleanup operation is no longer allowed on the current graph state |
| `graph_unavailable` | The policy graph database could not be reached; nothing was changed |
