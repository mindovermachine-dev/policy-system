---
title: Troubleshooting
description: Find the cause of an error from its message or symptom.
---

Start with the state of the service:

```bash
ps-cli auth login
ps-cli get health
```

When you are logged in, the report names every unhealthy dependency. Without a login, it shows only whether the
service is ready.

| Dependency in `unhealthy_dependencies` | Makes the service `not_ready` | What to check |
| --- | --- | --- |
| `falkordb` | Yes | [FalkorDB does not answer](#falkordb-does-not-answer) |
| `state_postgres` | Yes | [The state database does not answer](#the-state-database-does-not-answer) |
| `graph_replay` | Yes | PS Service is rebuilding the graphs. See [What happens at startup](../graphs/#what-happens-at-startup). |
| `llm_interface` | No | [LLM Interface is unavailable](#llm-interface-is-unavailable) |
| `cellar_eli` | No | [Cellar or ELI error](#cellar-or-eli-error) |
| `passkey_signing_postgres` | No | [Approvals fail](#approvals-fail) |

`health: alive` with `ready: not_ready` means that one of the first three is down or not finished, or that a
[required ingestion setting](#ingestion-fails-with-a-configuration-error) is missing.

## Connection and login

| Symptom | Cause and fix |
| --- | --- |
| `ps-cli` reports "Could not reach PS Service" | Check the address with `ps-cli config get-contexts` and `echo $PS_CLI_SERVICE_URL`. Check that PS Service runs there. |
| `ps-cli` says that a context does not exist | The error lists the valid names. Select one with `ps-cli config use-context <name>`, or [create the context](../../reference/ps-cli/#contexts). |
| `ps-cli` says that `targets.toml` contains invalid TOML | The message names the file and the line. Correct it, or delete the file and create the contexts again. |
| `ps-cli` says that there is no context to authenticate | A login needs a [context](../../reference/ps-cli/#contexts). Create and select one, and remove `PS_CLI_SERVICE_URL` if it is set. |
| `ps-cli auth login` reports "Could not verify the TLS certificate of ..." (evaluator) | The local CA is not in the trust store of the operating system. [Trust it](../../get-started/evaluate/client/#2-trust-the-certificate-authority). On the server, `scripts/deploy-ps-eval.sh --apply-host-setup` does this on macOS only. "Could not reach ..." means instead that the host is unreachable. |
| The browser shows a certificate warning, or refuses the passkey (evaluator) | The browser does not trust the local CA, or the hosts file does not map the hostname. Passkeys need a trusted HTTPS address. See [Connect a computer to the evaluator](../../get-started/evaluate/client/). |
| Every request gets `401` although the token is new | PS Service cannot reach the identity provider or its keys (JWKS), or the issuer or audience of the token does not match `PS_AUTH_ISSUER` or `PS_AUTH_AUDIENCE`. Look in `kubectl logs` for the unauthenticated entries and their reason. The service can still be `ready`. |
| Requests get `429` with `rate_limited` | The user or the client address sent more requests than the [rate limit](../../reference/service-limits/#request-rate) allows. Wait the seconds in `Retry-After`. If many users share one address, for example behind a NAT or a hosted MCP connector, raise `psService.rateLimit.addressRequests`. If every client gets the same limit, check that the ingress controller's pods are in `psService.forwardedAllowIps`. The `throttling` log entries name the limit that was hit. |
| An owner or invitation link says "No recovery flow set", or the script waits for the blueprint | The Authentik blueprint is not applied yet. This takes about a minute on a new installation. Wait until the Authentik worker is Ready, then run the script again. |
| An invitation link no longer works | The link works once and expires after 30 minutes. A link preview in a chat or mail program can use it before the user does. Create a new invitation. |
| `ps-cli auth login` opens a page that does not exist (`404`) | The brand in Authentik has no flow for device codes. The bundled blueprint sets `flow_device_code` to `ps-login`. In your own Authentik, set it yourself. |
| `ps-cli auth login` is refused because of an empty scope | `psService.auth.scopes` is not set. See [Scopes](../../reference/identity-provider/#scopes). |
| The login page asks for a password | The brand in Authentik does not use the flow `ps-login`, or the page was opened at the address of `default-authentication-flow`. Set `flow_authentication` of the brand to `ps-login`. |

### Authentik rejected the shared API token

The deploy script stops with this message (HTTP 401 or 403) before it creates the owner. It never prints the token. Authentik applies
`AUTHENTIK_BOOTSTRAP_TOKEN` only once and never replaces it. If the Secret `policy-system-authentik-api-token`
changes later, it no longer matches the token in Authentik. Never change that Secret alone.

On an evaluator with no data to keep, it is simpler to [recreate the cluster](../evaluator/#recreate-the-kind-cluster). Otherwise, put a
token that Authentik accepts in the Secret:

1. [Open the Authentik admin UI](../access/#open-the-authentik-admin-ui) as `akadmin`.
2. Under **Directory** > **Tokens and App passwords**, create a token with the intent **API Token** for an administrator who is not the
   owner, such as `akadmin`. Turn off **Expiring**. Copy the key of the token.
3. Enter the key when the terminal waits for it. It is not shown.

   ```bash
   read -rs AUTHENTIK_TOKEN
   ```

4. Write it to the Secret. The command does not print it, and later upgrades keep it.

   ```bash
   kubectl patch secret policy-system-authentik-api-token --patch-file <(
     printf '{"stringData": {"PS_AUTHENTIK_API_TOKEN": "%s"}}' "$AUTHENTIK_TOKEN"
   )
   ```

5. Restart PS Service, which reads the token only when it starts:

   ```bash
   kubectl rollout restart deployment/policy-system-ps-service
   ```

6. Run the deploy script again.

Do not follow the part of the error message about `psService.authentik.existingSecret`. The deploy scripts read only the Secret above.

## The service does not start or stay ready

### FalkorDB does not answer

Calls fail with `GraphUnavailableError`, or `falkordb` stays in `unhealthy_dependencies` and `/readyz` answers `503`.

When FalkorDB accepts connections but does not answer, each call fails after `PS_FALKORDB_SOCKET_TIMEOUT_SECONDS`
(30 s by default). PS Service makes four attempts before it reports the graph as unavailable.

1. Check the logs, CPU and memory of the FalkorDB pod.
2. If the graph is only large, raise the socket timeout. It must stay above `PS_QUERY_TIMEOUT_MS`.

### The state database does not answer

| Symptom | Cause | Fix |
| --- | --- | --- |
| The PS Service pod restarts, and its log shows that the state migration step failed | The state Postgres did not accept a connection within `PS_STATE_POSTGRES_CONNECT_TIMEOUT_SECONDS` (5 s by default, at least 2 s). PS Service does not start without it. | Check the `ps-postgres` pod, and the Service and NetworkPolicy in front of it. |
| A request fails with an "unavailable" error, and `state_postgres` is in `unhealthy_dependencies` | The database did not answer in time, or a statement took longer than `PS_STATE_POSTGRES_STATEMENT_TIMEOUT_MS` (30 s by default) and was cancelled. The message holds no SQL or host. The pod log has the error class. | If a long statement is expected, for example `verify-audit-log` on a large audit table, raise the statement timeout. |

### `/readyz` stays at 503 after an outage

PS Service recovers on its own after FalkorDB or the state Postgres answers again, and no restart is needed. This
takes about `PS_SERVICE_READY_REPROBE_MIN_INTERVAL_SECONDS`.

If it stays at `503`, the dependency is still unreachable. Read `unhealthy_dependencies` and the `ready_reprobe`
entries in the pod log, which give the exception class only. Then check the dependency itself.

### A setting is refused at startup

| The error names | Cause | Fix |
| --- | --- | --- |
| `PS_FALKORDB_GRAPH` | The variable is set but empty. | Set it to the name of the graph, or remove it to use `policy_system`. Then restart. |
| `PS_FALKORDB_SOCKET_TIMEOUT_SECONDS` and `PS_QUERY_TIMEOUT_MS` | The socket timeout must be longer than the query timeout. | Raise the socket timeout or lower the query timeout. |

See [Service limits and timeouts](../../reference/service-limits/).

### A pod restarts with `OOMKilled`

The container used more memory than its limit. Raise the limit in the chart values:

| Workload | Value |
| --- | --- |
| PS Service | `psService.resources` |
| FalkorDB | `falkordb.resources` |
| PS Postgres | `psPostgres.resources` |
| Authentik Postgres | `authentik.postgres.resources` |
| `ps-state-provision` Job | `psPostgres.provisioning.resources` |

A restart of FalkorDB loses no data, because PS Service rebuilds the graph from the log. A large graph needs a higher
limit.

## Ingestion

### Ingestion fails with a configuration error

This affects `ingest document`, `ingest-regulation` and `start-ingestion`. One of these settings of PS Service is
probably missing:

- `PS_LLMINTERFACE_MODEL`
- `PS_LLMINTERFACE_EMBED_MODEL`
- `PS_COMPANYMERGE_CAPABILITY_MERGE_THRESHOLD`
- `PS_COMPANYMERGE_CAPABILITY_REVIEW_THRESHOLD`
- `PS_COMPANYMERGE_ROLE_REVIEW_THRESHOLD`

See the [values reference](../../reference/helm-values/).

### LLM Interface is unavailable

`ingest document`, `ingest-regulation`, `start-ingestion` or `check-regulations` fails at once, before any ingestion
work. Check the LLM provider settings of PS Service, and the state of `llm_interface` in `ps-cli get health`.

### Cellar or ELI error

Ingestion fails at the first stage. The EU publication service is unreachable, or returned a document that cannot be
read. Try again later.

### An ingestion failed with `ingestion_run_interrupted`

The pod stopped while an ingestion from `start-ingestion` was running. When PS Service starts again, it marks every run that
was still `running` as `failed` with `error[ingestion_run_interrupted]`, because its outcome is unknown. Start the ingestion
again.

If a run still shows `running` after a restart, the startup check could not reach the PS state Postgres: look for a
`startup_reconcile` entry with outcome `failed` in the log of the service. The next `get-ingestion-status` call for that run
marks it `failed`.

### Find the cause of a failed ingestion

The caller gets only a general message, such as `merge failed` or `internal_error` ("An internal error occurred.").
The cause is in the log of the service:

- `kubectl logs <ps-service pod>` shows every failed entry.
- `ps-service.jsonl`, in the directory that `PS_LOGGING_DIR` sets, holds all entries.

| Failure | Find it with | Fields |
| --- | --- | --- |
| A stage failed | `grep failing_stage ps-service.jsonl` | `failing_stage`, for example `merge` |
| `internal_error`: an exception that no handler names, for example an unreachable graph before any stage ran, or on a route that is not an ingestion | `grep <run_id> ps-service.jsonl`, with the `run_id` of the response, or `grep unhandled_request_error ps-service.jsonl` | `component` `api`, `action` `unhandled_request_error`. A request without a run has no `run_id`. |
| An MCP tool failed, and the caller sees `error[internal_error]: an unexpected error occurred` | `grep <run_id> ps-service.jsonl`, or `grep '"action": "<tool name>"' ps-service.jsonl` | `component` `mcp_interface`, `action` is the name of the tool. The `started` and `failed` entries have the same `run_id`. |
| A run from `start-ingestion` failed in the background | `grep <run_id> ps-service.jsonl`, with the run id that `start-ingestion` returned, or `grep background_ingestion_run ps-service.jsonl` | `component` `mcp_interface`, `action` `background_ingestion_run` |

Every one of these entries has `outcome` `failed`, `exception_type` and `detail`.

`detail` is the message of the exception, cut to 300 characters. Tokens, the values of `key`, `token`, `secret` and
`password`, URLs, host and port pairs, and file paths are removed. If it does not say enough, repeat the call on a test
instance.

`kubectl logs` also shows the uvicorn traceback `Exception in ASGI application`. It has no `run_id`, so use the
`unhandled_request_error` line next to it.

`get-ingestion-status` returns the `status`, `stage`, `result` and `error` of a run. Failures that PS Service names
itself, such as `access_denied` (a `403` for a caller without the required role), are in the response and have no
`detail` entry.

## Graph writes

### Graph writes are unavailable

A request fails with HTTP 503 "graph writes are unavailable: the graph write gateway is not running".

PS Service writes graphs only through the Graph Write Gateway, which needs the PS state database. Either that database
is not configured, or the gateway could not be created at startup. There is no direct write to FalkorDB instead.

1. Configure the state database. See [Graph mutation log](../upgrade-notes/#graph-mutation-log).
2. Restart PS Service.
3. Repeat the request, as the table says.

| Operation | What the caller sees | What to know |
| --- | --- | --- |
| Ingestion, including the Domain Mapper (extraction and derivation), the merge stage of Company Merge, and a re-ingest that continues at one of these stages | `503` | Nothing was written. |
| Resolving a near miss, or signing a near-miss merge approval | `503` | The approval stays pending. Sign it again after the restart. |
| Restore: `POST /restorations` and `POST /restorations/from-catalog` | `503`, before any graph is read | Nothing was written. |
| Restore: the `restore-instrument` tool | `error[graph_write_unavailable]: ...` with the same text | Nothing was written. |
| Policy Lifecycle: the tools that create, edit, add to or move a Policy, and `get-policy` when an old Policy has no `status` or `version` yet | `error[graph_write_unavailable]: ...` with the same text | Nothing was written, and there is no audit row. |
| Graph Cleanup, when an approval is signed | No `503`. The Compliance Officer is told that the edit could not be completed. | The edit was not made. The audit trail has an `applied` row and then a `failed` row. Read the outcome with `check-cleanup-approval`, and preview again after the restart. |
| Regulatory Change Monitor: `POST /change-checks`, including a `finalize` or link-only re-ingest | `503`, before any graph is opened | Nothing was written. |
| Regulatory Change Monitor: the `check-regulations` tool | `error[graph_write_unavailable]: ...` with the same text | Nothing was written. |
| Export: `POST /exports` | `503` | Nothing was written. Export needs the gateway to store missing embeddings, and the PS state database. |

If an approval is signed while the graph is behind its log, it is settled when the graph has caught up. Until then,
`check-cleanup-approval` gives no outcome.

A `503` from the audit trail is a different error: the audit row of the run could not be recorded. Nothing was written,
and you can repeat the request.

A link-only or `finalize` re-ingest writes the audit rows `ingestion_run.submit` and `ingestion_run.complete`. Each
export writes one `export.instrument` row.

### A restore is committed but not applied

The audit trail shows `committed_apply_pending`, or the error is `RestoreApplyPendingError`. Writes to `policy_system`, or
to the `_native` or `_baseline` graph of the instrument, are refused as blocked.

The restore is in the graph log, but the swap that makes it visible did not finish, because FalkorDB was unreachable or
refused it. Nothing of the instrument is visible until it finishes.

1. Make FalkorDB available.
2. Restart `ps-service`. It finishes the swap of all three graphs together. Do not restore the instrument again.

Use this last resort only if FalkorDB cannot do the swap. Rebuild each of the three graphs from its log with
`replay_graph` of the gateway, in ascending graph-name order. Do it at a quiet time, because a reader can see the three
graphs in different states until you are done. Writes are possible again when every graph is at the head of its log.

## Reviews, approvals and exports

### Approvals fail

Approving a graph cleanup edit (a near-miss merge batch included) fails or never completes. If the
database did not answer at startup, `passkey_signing_postgres` is also in `unhealthy_dependencies`,
with a warning in the log. PS Service checks this only at startup, so the list does not show a later
outage or recovery.

Passkey signing has its own database, `ps_signing`. The database did not answer within
`PS_PASSKEYSIGNING_POSTGRES_CONNECT_TIMEOUT_SECONDS` (5 s by default), or a statement took longer than
`PS_PASSKEYSIGNING_POSTGRES_STATEMENT_TIMEOUT_MS`. The rest of the system keeps working.

Check the `ps_signing` database. When it works again, request a new approval.

### An export is refused

`ps-cli export instrument` or `POST /exports` fails with HTTP 409, or with HTTP 500 if the graph cannot be read.

| Error | Cause | Fix |
| --- | --- | --- |
| `export_unresolved_near_misses` | The instrument has near-miss reviews that are not resolved. The message gives their number and ids. | Resolve them with `list-near-misses` and `resolve-near-miss`, or with the `ps-near-miss-review` skill. Then export again. You cannot skip this check. |
| `review_kind_unsupported` | A stored review has a kind that PS Service does not know. The message names it. | none. Listing and resolving refuse it in the same way. |
| HTTP 500 | PS Service cannot read the graph that holds the reviews (`PS_FALKORDB_GRAPH`, by default `policy_system`). | Make the graph available. |

A refused export does nothing: it writes no audit row, embedding, file or `catalog.json`. The check exists because an
export does not contain review decisions, so it would publish Capabilities or Roles that nobody reviewed.

### The near-miss list is too long, or a duplicate is missing

A pair becomes a review when its best similarity score is at or above the review threshold and below the merge
threshold.

| Reviews of | Setting | Chart value | Default |
| --- | --- | --- | --- |
| Capabilities | `PS_COMPANYMERGE_CAPABILITY_REVIEW_THRESHOLD` | `psService.companyMerge.capabilityReviewThreshold` | `0.43` |
| Two Roles of one instrument | `PS_COMPANYMERGE_ROLE_REVIEW_THRESHOLD` | `psService.companyMerge.roleReviewThreshold` | `0.80`, provisional until it is calibrated on a live CRA run |

- Raise the threshold to get fewer reviews. Reviews that are already stored stay.
- Lower it to find more candidates. Pairs that scored too low earlier were not recorded, so they do not come back.

The review threshold must not be higher than the merge threshold, or PS Service does not start. A Role review is never
merged automatically.

The default for Capabilities is just below the lowest score of a known duplicate (0.4359). That set has only 10 true pairs,
so lower the value if a real duplicate is missing.
