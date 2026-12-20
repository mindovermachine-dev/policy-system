---
title: MCP Interface
description: The MCP tools of PS Service, their names and their authorization.
---

MCP Interface exposes PS Service to MCP clients: it registers every tool, checks who may call it and hands the call to the component that owns the behaviour. It runs inside the PS Service process and is served at `/mcp/`.

## Domain Concepts

None — transport layer; it may serve read-only reference content (e.g. the domain schema itself) as an MCP resource, but owns no domain concept node or edge.

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python package) | `mcp` SDK | Python 3.14 | `ps-service/src/ps_service/mcp_interface/` | `ps_service.mcp_interface` |

**Implementation Guidance:**
- Tools hold no business logic. They delegate in-process to the owning component; for example, Query Engine owns the write-clause guard, and it is not repeated here.
- The Policy System Plugin (`ps-plugin`) and its `ps-mcp` connector are the only supported client path.

### Transport

A Streamable HTTP transport is mounted at `/mcp` inside the FastAPI app that also serves the REST entry-point layer (`ps_service/api/`): same process, same container, same port. Clients reach the endpoint at `/mcp/`. It is the **only** transport. There is no stdio transport (a locally spawned child process), because the plugin uses the HTTP endpoint.

### Authentication

- REST and MCP share one token verifier (`ps.service.auth`). [Authentication](../authentication/) describes the configuration (`PS_AUTH_ISSUER`, `PS_AUTH_AUDIENCE`, optional `PS_AUTH_CLI_CLIENT_ID` and `PS_AUTH_SCOPES`). Any OIDC-compliant provider works; production deployments use the bundled Authentik, see [Identity provider](../../../../reference/identity-provider/).
- The check covers the whole `/mcp` surface, not single tools. The server is built without authentication, and `http_transport.py` adds the verifier when the app is created.
- The process refuses to start when neither the authentication configuration nor the local-test bypass (`PS_SERVICE_LOCAL_TEST_BYPASS`) is present.
- The bypass is the one exception to authentication. The process refuses to start with it on a host that is not loopback, and logs a warning at every start while it is active.
- What each tool requires beyond authentication is listed under [MCP tool authorization](#mcp-tool-authorization).

### Tool registration

- Each tool group is one `*_tools.py` module with a `register_<group>_tools(server, environment, gates)` function. No group imports another group.
- A tool receives its stores and its graph opener from the `GateEnvironment` it is bound to, as a hidden first argument. A test can therefore build a server over its own environment.
- Every tool rejects an argument that its published input schema does not declare. The SDK drops such an argument silently, so a caller that still sends a removed parameter would otherwise run a different call than it meant.

### Errors and logging

- A failed tool returns `error[<code>]: <message>`; it does not raise. The code is stable lower snake case: a typed error keeps its REST `error.code`, and the errors only MCP tools report have their own codes in `tool_errors.py`. A client branches on the code, never on the message. Infrastructure failures use fixed texts with no host, port, driver or environment-variable detail; `run-cypher` has one known gap, described in its [action](#actions). An unexpected exception becomes a fixed generic text, and its detail is logged on the server only.
- Input that violates a tool's schema is rejected by the SDK before the role check and before the tool body.
- Every tool except `run-cypher` and `get-domain-concepts` logs a `component="mcp_interface"` entry when it starts and another when it succeeds or fails, under one `run_id`. `run-cypher` gets its log entry from Query Engine. Log entries name no caller; the audit trail does.

### Domain schema for clients

A client without the repository needs the graph vocabulary before it can write a query. Two surfaces serve it:

| Surface | Content | Why |
|---|---|---|
| `get-domain-concepts` tool | A slim schema: node labels, properties with types, enum values and required flag, edges with direction, cardinality and edge properties. No prose or examples | Some MCP hosts (Claude Desktop, observed) let the model call tools but never read resources, so the `ps-qna` skill could not ground its queries there without a tool |
| `psdomain://concepts` resource (`resources/list`, `resources/read`) | `ps-domain-concepts.md` verbatim | The prose and worked examples stay available to a client that can read resources |

- The tool renders `DOMAIN_SCHEMA` from `ps_service.domain_schema`, so it cannot fail from a missing file. It does not return the document, which has about 90,000 characters: too large for hosts such as Claude Code to inline.
- The schema module is the single source of the facts. The property, relationship and edge-catalog tables of the document are generated from it, and `python -m ps_service.domain_schema check` fails when they drift (see [Domain Schema](../domain-schema/)).
- The resource URI holds no filesystem path, so it is the same for a local and a remote server. The file ships inside the `ps_service.mcp_interface` package and is read with `importlib.resources`, so no checkout is needed.

### Tools specified by other components

The [Actions](#actions) table below covers the tools whose contract belongs here. The other tools are specified once, by the component that owns them:

- Graph cleanup: `find-capability-merge-candidates`, `find-duplicate-obligations`, `list-capability-resolutions`, `merge-capabilities`, `merge-obligations`, `merge-roles`, `release-capability-governance`, `split-capability`, `unmerge-entities` and `check-cleanup-approval`, see [Graph Cleanup](../graph-cleanup/#actions). They share one `ComplianceOfficer` gate.
- Policy drafts and transitions: every tool of `policy_draft_tools.py` and `policy_transition_tools.py`, see [Policy Lifecycle](../policy-lifecycle/#actions).
- `set-catalog-source`, `reset-catalog-source` and `get-catalog-source`, see [Curated Source](../curated-source/#actions).
- `invite-user`, see [Invitations](../invitations/#actions).

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/mcp_interface/__init__.py` | Package front door: re-exports `handle_mcp_tool_call` and the two error types, and registers the `query.cypher` audit action on import | — |
| `ps-service/src/ps_service/mcp_interface/mcp_server.py` | MCP server front door; it defines no tool and no transport. `TOOL_GROUP_MODULES` lists every tool-group module with its registration function, in the order in which the MCP tool list presents them. `build_server(environment)` registers every group on a new server and installs the check for unknown arguments. The production server is built once, over `build_production_environment()`, and exported as `server`, with its gate declarations as `TOOL_GATES`. Also exports `handle_mcp_tool_call` | — |
| `ps-service/src/ps_service/mcp_interface/production_environment.py` | `build_production_environment()`: the `GateEnvironment` of the deployed server, with every factory wired to its Postgres store or to the read-only FalkorDB connection; the only module of the package that names the store classes and the connection opener | — |
| `ps-service/src/ps_service/mcp_interface/tool_core.py` | Shared plumbing of every tool group: the server factory `create_server`, `BuiltServer`, the `ToolGate` constants, the `declared_tool` decorator, the caller resolvers, `audit_context`, `resolve_graph`, the graph-opener sanitising, `cleanup_dependencies(environment)` for the graph-cleanup collaborators, and `run_mcp_action`, which binds a `run_id` for each call and logs its start and outcome | — |
| `ps-service/src/ps_service/mcp_interface/near_miss_tools.py` | Near-miss review tool group: `list-near-misses`, `resolve-near-miss`, `merge-near-misses`, `check-near-miss-merges` | `ListNearMisses`, `ResolveNearMiss`, `MergeNearMisses`, `CheckNearMissMerges` |
| `ps-service/src/ps_service/mcp_interface/cypher_tools.py` | Read-only graph query tool group: the `run-cypher` and `get-domain-concepts` tools, the `psdomain://concepts` resource and the injectable entry point `handle_mcp_tool_call` | `HandleMcpToolCall`, `GetDomainConcepts` |
| `ps-service/src/ps_service/mcp_interface/catalog_tools.py` | Catalog, restore and invite tool group: `set-catalog-source`, `reset-catalog-source`, `get-catalog-source`, `invite-user`, `get-catalog-listing`, `restore-instrument` | `GetCatalogListing`, `RestoreInstrumentFromCatalog` |
| `ps-service/src/ps_service/mcp_interface/access_audit_tools.py` | Access-role and audit tool group: `list-access-roles`, `grant-access-role`, `revoke-access-role`, `list-audit-events`, `verify-audit-log` | `GrantAccessRole`, `RevokeAccessRole`, `ListAccessRoles`, `ListAuditEvents`, `VerifyAuditLog` |
| `ps-service/src/ps_service/mcp_interface/ingestion_tools.py` | Ingestion and regulation-change tool group: `ingest-regulation`, `start-ingestion`, `get-ingestion-status`, `check-regulations`, `check-instrument-ingestion-status`; also the background-run worker behind `start-ingestion`; `get-ingestion-status` calls the orphaned-run repair in Ingestion Runs | `IngestRegulation`, `CheckRegulations`, `StartIngestion`, `GetIngestionStatus`, `CheckInstrumentIngestionStatus` |
| `ps-service/src/ps_service/mcp_interface/policy_draft_tools.py` | Policy-draft tool group: `create-policy-draft`, `update-policy-draft`, `add-standard-to-draft`, `update-standard-draft`, `add-control-to-draft`, `update-control-draft`. The SDK validates the typed `fields` and `standards` inputs against `draft_input_models.py` before the tool body runs | — |
| `ps-service/src/ps_service/mcp_interface/policy_transition_tools.py` | Policy-transition tool group: `get-policy`, `propose-policy`, `approve-policy`, `reject-policy`, `revert-policy-to-draft` | — |
| `ps-service/src/ps_service/mcp_interface/draft_input_models.py` | Typed Pydantic input models of the draft tools. The `fields` models are derived at import time from the domain schema (`patchable_fields`, enum values); the `standards` tree is a static model. Their JSON schema is the published input contract of the tools | — |
| `ps-service/src/ps_service/mcp_interface/graph_cleanup_tools.py` | Graph-cleanup tool group: `find-capability-merge-candidates`, `find-duplicate-obligations`, `list-capability-resolutions`, `merge-capabilities`, `merge-obligations`, `merge-roles`, `release-capability-governance`, `split-capability`, `unmerge-entities`, `check-cleanup-approval` | — |
| `ps-service/src/ps_service/mcp_interface/tool_gates.py` | Declarative tool gates: `ToolGate` and its kinds, `GateEnvironment` (the configuration loader, caller resolver, store and graph factories and action runner a tool receives), `bind_environment`, `gated_tool` with the wrapper that runs the request gate before a role-gated tool body, `lifecycle_role_enforcer` for the body gates, and `install_strict_arguments`, which rejects unknown arguments | — |
| `ps-service/src/ps_service/mcp_interface/audit_actions.py` | Typed `details` for the `query.cypher` audit action and the `query` resource type, registered with Audit; the `run-cypher` tool is the emitter | — |
| `ps-service/src/ps_service/mcp_interface/http_transport.py` | Streamable HTTP ASGI transport, mounted by `ps_service.main.create_app`; adds the token verifier to the server, or removes it under the local-test bypass | — |
| `ps-service/src/ps_service/mcp_interface/errors.py` | `McpGraphUnavailableError`, `McpResourceUnavailableError` | — |
| `ps-service/src/ps_service/mcp_interface/tool_errors.py` | The failure format of every tool: `tool_error`, `tool_error_from` (the REST code of a typed error, else its MCP code from `MCP_ERROR_CODES`), `is_tool_error` and `UNEXPECTED_ERROR_MESSAGE` | — |
| `ps-service/src/ps_service/mcp_interface/ps-domain-concepts.md` | The document behind the `psdomain://concepts` resource; its tables are generated from the domain schema | `GetDomainConcepts` |

## Actions

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| HandleMcpToolCall | Accept an MCP `run-cypher` tool call, delegate to Query Engine and return the result over MCP | Yes | None beyond authentication; read-only enforcement is Query Engine's | The graph has content; the query has no write clause | Query Engine's `{columns, rows, row_count, truncated}`, or its `error[<code>]: <message>`, unmodified | Writes one `query.cypher` audit row per call, see [Audit row of `run-cypher`](#audit-row-of-run-cypher). Nothing is written to the graph | Query Engine (internal call), shared Audit component | Bounded by Query Engine's SLA plus MCP transport overhead | Yes | A FalkorDB query rejection is returned as Query Engine's `error[<code>]: <message>`. A failure to open the graph, or a configuration that cannot be loaded, returns a fixed generic `error[<code>]:` string and emits one `outcome="unavailable"` log entry. Known gap: when the database drops between the connection and the query, its error text is returned as is and could carry connection details |
| GetDomainConcepts | Serve the PS domain schema, so that a client without the repository can ground itself in the canonical vocabulary (see [Domain schema for clients](#domain-schema-for-clients)) | Yes | None beyond authentication. It serves a code-defined schema and a packaged document, not graph data | Tool: none. Resource: the packaged `ps-domain-concepts.md` is readable | Tool: the slim schema text. Resource: the file's content | None | Tool: none. Resource: the local filesystem | < 100ms | Yes | The tool cannot fail from a missing file. A missing or unreadable file makes the resource return a fixed `error[<code>]:` string with no path, cause or stack trace |
| IngestRegulation | Accept an MCP `ingest-regulation` tool call, run in-process the ingestion pipeline that `POST /ingestions` also runs, and return the run summary when it ends | Yes | `ComplianceOfficer`, checked before any work starts; the check is skipped only under the local-test bypass | The LLM Interface is healthy. The CELEX resolves on Cellar/ELI and is not in the live graph. `short_name` is well formed (required on every call, normalized to upper case) and, compared case-insensitively, not claimed by a different CELEX in the live graph. The curated catalog is never consulted. `POST /ingestions` applies the same identity check (`resolve_ingestion_entry`) | The shape of `IngestionAcceptedResponse`: `run_id`, `regulatory_instrument_id`, `source`, `outcome` and one `stages` entry per completed stage. `outcome` is `fresh`, or `already_ingested` in the one case described under [Ingestion results and audit rows](#ingestion-results-and-audit-rows) | Writes the native, baseline and single-tenant graphs of the regulation, and an `ingestion_run.submit` (`trigger=sync_ingest`) and `ingestion_run.complete` audit row | Ingestion, Domain Mapper, Company Merge, FalkorDB, Cellar/ELI, the configured LLM provider, shared Audit component | Bounded only by the pipeline's own SLA: minutes, not seconds (a real run has measured ~613s end to end) | No. A CELEX that is already in the graph is rejected. For an identifier not yet merged, LLM extraction is not deterministic, so repeated ingestions can still fragment a reworded Capability | Each of these returns its own `error[<code>]: <message>` before any stage runs: an unavailable LLM Interface, a CELEX that is already ingested (`celex_already_ingested`, 409 on `POST /ingestions`), a `short_name` claimed by a different CELEX, a CELEX not found on Cellar/ELI, an incomplete ingestion configuration, a missing Graph Write Gateway and an unreachable graph. A failing stage names the stage. If the opening audit row cannot be written, nothing runs and the tool returns `error[audit_trail_unavailable]: The audit trail is temporarily unavailable; the operation was not performed.` A failed terminal audit row is only logged, and the result is unchanged. Every call emits a `component="mcp_interface"` started/succeeded/failed log triad correlated by one `run_id`; the caller is attributed in the audit trail, not the log. |
| StartIngestion | Accept an MCP `start-ingestion` tool call: run the checks of `ingest-regulation`, record an `ingestion_runs` row, run the pipeline on a background thread and return a `run_id` at once | Yes | `ComplianceOfficer`, checked before any work starts; the check is skipped only under the local-test bypass, so a denied call creates no row, slot or thread | Same as IngestRegulation | `{run_id, status: "running"}`, returned without waiting for the pipeline. One `ingestion_runs` row exists with status `running`; the background thread records it once as `succeeded` or `failed` | Inserts an `ingestion_runs` row and starts a daemon thread, which writes the same graphs as IngestRegulation. The run store writes the `ingestion_run.submit` (`trigger=async_ingest`) and `ingestion_run.complete` audit rows. A rejected identity check writes no row | [Ingestion Runs](../ingestion-runs/) (PS state Postgres), Ingestion, Domain Mapper, Company Merge, FalkorDB, Cellar/ELI, the configured LLM provider, shared Audit component | The call: graph reads, the Cellar/ELI fetch and one Postgres insert. The run itself: minutes | No. Each call starts a new run with a new `run_id` | A failed check returns the same `error[<code>]: <message>` as IngestRegulation, with no row or thread created. The same holds for a `short_name` that already has a run in flight and for a submission over `PS_INGESTIONRUNS_MAX_IN_FLIGHT` (default 1); the duplicate check comes first. When the run or its opening audit row cannot be stored, the tool returns the store's fixed message, starts no worker and frees the run slot. A failure inside the background run is stored on the row (sanitized) and read through GetIngestionStatus. The call and the background run (`background_ingestion_run`) each log their start and outcome, under the same `run_id` |
| GetIngestionStatus | Accept an MCP `get-ingestion-status` tool call: report the status, live stage and final result or error of a `start-ingestion` run | Yes | `ComplianceOfficer`, checked before any store read, so a denial never reveals whether a `run_id` exists; skipped only under the local-test bypass | A `run_id` of 1-64 characters | One fixed shape `{run_id, status, stage, result, error}`. `unknown`: an id that was never submitted or is not a UUID. `running`: with the current `stage` when known. `succeeded`: `result` is IngestRegulation's success dict. `failed`: `error` is the sanitized `error[<code>]: ...` text | None, except for an orphaned run, see [Orphaned runs](#orphaned-runs) | [Ingestion Runs](../ingestion-runs/) (PS state Postgres), the process-local live-stage registry, shared Audit component | Bounded by one Postgres read, plus one write and one read for an orphaned run | Yes | A store outage returns the fixed `error[ingestion_run_store_unavailable]: The ingestion run store is temporarily unavailable.` An unknown id is a normal `unknown` response, never an error |
| CheckInstrumentIngestionStatus | Accept an MCP `check-instrument-ingestion-status` tool call: report for each of 1 to 25 CELEX ids whether a `RegulatoryInstrument` with that `celex` is in the graph | Yes | None beyond authentication (a plain graph read) | Each id has exactly 10 characters and matches the CELEX pattern of `ingest-regulation` | `{statuses: {<celex>: "ingested" \| "not_yet_ingested" \| "unknown"}}`, one entry per distinct id. Every id is `unknown` when the graph is unreachable or unseeded, or rejects the lookup | None | Query Engine (internal call), FalkorDB (read) | Bounded by one query and Query Engine's seed check | Yes | A graph problem never fails the call; any other unexpected failure returns the fixed generic `error[<code>]:` string |
| CheckRegulations | Accept an MCP `check-regulations` tool call, run in-process the `run_change_check_sweep` that `POST /change-checks` also runs, and return the result per instrument | Yes | `ComplianceOfficer`, checked before any work starts; the check is skipped only under the local-test bypass | The LLM Interface is healthy. The tool takes no parameters: every actively tracked external `regulation` or `directive` in the compliance graph is swept | The shape of `ChangeCheckResponse`: `run_id` and one `instruments` entry per tracked instrument with `instrument_id`, `outcome`, `detail` and `reingest_run_id` | May write the native, baseline and single-tenant graphs of any instrument with a detected amendment. Each re-ingest that writes also writes an `ingestion_run.submit` / `ingestion_run.complete` audit pair (`trigger=amendment_check`), a link-only or `finalize` completion included; an `already_processed` outcome writes nothing. See [Audit rows of a regulation check](#audit-rows-of-a-regulation-check) | Regulatory Change Monitor, FalkorDB, shared Audit component; for a re-ingest also Ingestion, Domain Mapper, Company Merge and the configured LLM provider | Bounded by the poll step's own SLA plus, for each detected amendment, that instrument's re-ingestion (minutes, not seconds) | Partial. The classification step (poll and bucket assignment) is idempotent; a triggered re-ingest has the same LLM-extraction caveat as IngestRegulation | An unhealthy LLM Interface, a missing Graph Write Gateway (reported before any graph is opened) and an unreachable graph each return their own `error[<code>]: <message>`. An opening audit row that cannot be written stops the sweep with `error[audit_trail_unavailable]: The audit trail is temporarily unavailable; the operation was not performed.` The audit pairs of earlier instruments stay recorded. Every call emits a `component="mcp_interface"` started/succeeded/failed log triad correlated by one `run_id`; the caller is attributed in the audit trail, not the log. |
| ListNearMisses | Accept an MCP `list-near-misses` tool call, run in-process the `run_list_near_misses` that `GET /near-misses` also runs, and return every unresolved near-miss review | Yes | None beyond authentication | None; the tool takes no parameters and, unlike the ingestion tools, does not need the LLM Interface | The shape of `PendingReviewListResponse`: a `reviews` list, each entry with `id`, `kind`, `incoming_text`, `nearest_existing_text`, `similarity`, the `incoming` and `existing` context (`description` and `obligations`, each with `text` and `source_refs`) and `shares_obligation` (`null` for a Role review). The ids of the two nodes are left out | None | Company Merge (its `pending_review` read path), FalkorDB | Bounded by a fixed number of single-tenant graph reads (the listing, then per reviewed kind one context read and, for Capability, one shared-Obligation read), whatever the number of reviews; well under a second in practice | Yes | An unreachable graph, while opening it or during any of its reads, returns the generic graph-unavailable `error[<code>]:` string and no partial listing. A stored review of a kind with no registered spec returns an `error[<code>]:` that names the kind, and no review is listed. Every call emits a `component="mcp_interface"` started/succeeded/failed log triad correlated by one `run_id`; the caller is attributed in the audit trail, not the log. |
| ResolveNearMiss | Accept an MCP `resolve-near-miss` tool call and keep the two entities of one pending review separate, through the `run_resolve_near_miss` that `POST /near-misses/{review_id}/resolve` also runs | Yes | None beyond authentication | A `review_id` that names an unresolved `PendingReview`. `decision` is `"keep-separate"`; the input schema rejects any other value | `review_id` and `decision` | Deletes only the `PendingReview` record, as one Graph Write Gateway group. Writes a `near_miss.resolve` audit row (`applied`) before the write, and a `failed` row with a `reason_code` if the write fails | Company Merge (`pending_review`), Graph Write Gateway, FalkorDB (reads), shared Audit component | Bounded by one single-tenant graph write, well under a second in practice | No. A second call with the same `review_id` returns the not-found error | A `review_id` that does not exist or was already resolved returns its own `error[<code>]: <message>` (`PendingReviewNotFoundError`). A review of a kind with no registered spec returns an `error[<code>]:` that names the kind. An unreachable graph returns the generic graph-unavailable `error[<code>]:` string. If the opening audit row cannot be written, the review is untouched and the caller gets the audit-unavailable `error[<code>]:` (REST: 503). The gateway is checked after the not-found check and before the opening audit row, so a process with no gateway writes no audit row; it fails with `GraphWriteUnavailableError` (REST: 503 `graph_write_unavailable`), which the tool returns as the fixed generic `error[<code>]:` string. Every call emits a `component="mcp_interface"` started/succeeded/failed log triad correlated by one `run_id`; the caller is attributed in the audit trail, not the log. |
| MergeNearMisses | Accept an MCP `merge-near-misses` tool call (the chosen `review_ids`, optional `acknowledged_review_ids`) and create one passkey approval that binds every chosen merge, through `create_near_miss_merge_batch` | Yes, with a real session; the local-test bypass is refused | An explicit `ComplianceOfficer` grant (SystemOwner and SystemAdmin do not satisfy it); the grant is checked again when the approver signs | See [Near-miss merge batches](#near-miss-merge-batches) | One `merges` entry per review, in the order given, plus `pending_approval_id`, `approval_url` and `expires_at`. When a Capability merge changes what a Policy governs and its review id is not acknowledged, the result is `acknowledgment_required` with the affected Policy per review, and no approval is created | One `pending_approvals` row for the whole set; nothing to the graph or the audit trail. The merges run when the approver signs | Company Merge (`pending_review`: review reads and the survivor rule), Graph Cleanup (previews, approval, executors), Passkey Signing, Authorization, FalkorDB (reads); at signing also Graph Write Gateway and the shared Audit component | Bounded by the graph reads of the previews and one approval insert; there is no limit on the number of reviews | No. Each call mints a new approval | A refused set returns an `error[<code>]:` string that names every offending review with its state, and creates no approval. A caller without `ComplianceOfficer` gets the access error. An unreachable graph returns the generic graph-unavailable `error[<code>]:` string |
| CheckNearMissMerges | Accept an MCP `check-near-miss-merges` tool call (`pending_approval_id`) and report the status of the caller's own batch and what happened to each merge | Yes, with a real session; the local-test bypass is refused | Only the principal that created the approval. Any other caller, a caller with no session and an id that is not a batch approval get the same not-found error as an unknown id | The id names a batch approval created by the caller | `status` (`pending`, `signed`, or `expired`, which is derived live and never stored) and `merges`: empty until signed, then one entry per review id with `state` (`merged`, `failed` or `unsettled`), `winner_id` and `loser_id` once merged, and `error` when that merge was not carried out | None, except that it settles an interrupted batch, see [Near-miss merge batches](#near-miss-merge-batches). It never runs a merge again | Graph Cleanup (`near_miss_batch_status.py`), Passkey Signing, Audit, FalkorDB (reads) | Bounded by the graph reads and audit queries of the settlement | Yes. A settled outcome is stored once and read back thereafter | An unreachable graph or audit trail while settling returns the same try-again-shortly `error[<code>]:` string as `check-cleanup-approval`; the outcome stays unstored, so a later check retries |
| GetCatalogListing | Accept an MCP `get-catalog-listing` tool call, resolve and fetch the curated catalog in-process as `GET /catalog` does, and return the full listing | Yes | None beyond authentication | None; the tool takes no parameters | The shape of `CuratedCatalogResponse`: an `instruments` list, each entry with `instrument_id`, `title`, `source_type` and `jurisdiction` | None | The configured curated-content source (HTTP(S)), PS state Postgres (override read) | Bounded by one HTTP round trip to the configured source plus one database read of the override | Yes | An unreachable source or a missing or malformed `catalog.json` returns the message of `CuratedSourceFetchError`, which already names the source and the failure. When the override cannot be read, the tool fails closed with a fixed `error[<code>]:` string and never lists the default source in its place. Every call emits a `component="mcp_interface"` started/succeeded/failed log triad correlated by one `run_id`; the caller is attributed in the audit trail, not the log. |
| RestoreInstrumentFromCatalog | Accept an MCP `restore-instrument` tool call, then fetch and restore one curated instrument through the `run_restoration_from_catalog_source` that `POST /restorations/from-catalog` also runs | Yes | `ComplianceOfficer`, checked before any work starts; the check is skipped only under the local-test bypass | A well-formed `instrument_id`: 1 to 128 letters, digits, `_`, `.` or `-`, a letter or digit first, and no `..` (at least as strict as the rule of ps-cli). It must match exactly one entry of the effective curated source, compared case-insensitively | The shape of `RestorationAcceptedResponse`: `instrument_id`, one `stages` entry per completed restore stage, and `near_miss_reviews_created`. The caller owns any draft Policy that the restore imports | Writes `{short}_native`, `{short}_baseline` and the single-tenant graph of the instrument. After the artifact is fetched, writes an `instrument.restore` audit opening row (`applied`, `status=started`, `source=catalog`), and afterwards a terminal row with the outcome and, on failure, a `reason_code`; `POST /restorations` (upload) writes the same rows with `source=upload` | The configured curated-content source (HTTP(S)), PS state Postgres (override read), Graph Write Gateway, FalkorDB, shared Audit component | Bounded by the SLA of the offline dedup step in [Restore](../restore/); no LLM latency | Yes. A repeated restore replaces the instrument's own `{short}_native` and `{short}_baseline` | See [Restore failures](#restore-failures). Every call emits a `component="mcp_interface"` started/succeeded/failed log triad correlated by one `run_id`; the caller is attributed in the audit trail, not the log. The `actor` argument is the fixed MCP caller label `mcp` |
| GrantAccessRole | Accept an MCP `grant-access-role` tool call and grant `access_role` (`SystemOwner`, `SystemAdmin`, `PolicyManager` or `ComplianceOfficer`) to `principal_subject` through `ps.service.authz` | Yes, with a real session; the local-test bypass is refused, see [Access-role tools](#access-role-tools) | Granting `SystemAdmin` or `SystemOwner` requires `SystemOwner`. Granting `PolicyManager` or `ComplianceOfficer` requires `SystemOwner` or `SystemAdmin`. Only a `SystemOwner` may grant a role to themselves | `principal_subject` is non-empty; `access_role` is one of the four roles. The target's issuer is always the configured `PS_AUTH_ISSUER` | `{"principal_subject", "access_role", "granted_by_subject", "system_owner_floor_warning"}` | Inserts the target's row into `access_role_assignments` and appends one `applied` `access_role.grant` audit row in the same transaction. A denial appends one `rejected` row with a reason code instead | PS state Postgres (`ps.service.authz`, shared `ps.service.audit` component) | Not yet set; bounded by a few Postgres round trips | Yes. Granting a role that is already held inserts nothing, but still appends the audit row | Distinct `error[<code>]: <message>` strings for `InvalidAccessRoleError`, `AccessDeniedError`, `SelfGrantOrRevokeBlockedError` and `AuthorizationStoreUnavailableError`. A caller with no real session gets its own `error[<code>]:` string before any store call |
| RevokeAccessRole | Accept an MCP `revoke-access-role` tool call and revoke one of the same four roles from `principal_subject` through `ps.service.authz` | Yes, with a real session; the local-test bypass is refused, see [Access-role tools](#access-role-tools) | Revoking `SystemAdmin` requires `SystemOwner`. Revoking `SystemOwner`, `PolicyManager` or `ComplianceOfficer` requires `SystemOwner` or `SystemAdmin`. Only a `SystemOwner` may revoke a role from themselves, and never `SystemOwner`; this check runs before the floor check | `principal_subject` is non-empty; `access_role` is one of the four roles; revoking `SystemOwner` leaves at least one active `SystemOwner` (the floor) | `{"principal_subject", "access_role", "revoked_by_subject", "system_owner_floor_warning"}` | Deletes the matching `access_role_assignments` row and appends one `applied` `access_role.revoke` audit row in the same transaction. A denial (access, self-revoke or floor) appends one `rejected` row with a reason code instead | PS state Postgres (`ps.service.authz`, shared `ps.service.audit` component) | Not yet set; bounded by a few Postgres round trips | Yes. Revoking a role that is not held deletes nothing, but still appends the audit row | The strings of GrantAccessRole plus one for `SystemOwnerFloorViolationError`. A caller with no real session gets its own `error[<code>]:` string before any store call |
| ListAccessRoles | Accept an MCP `list-access-roles` tool call and report every principal's current `AccessRole` assignments plus the `SystemOwner` floor warning through `ps.service.authz` | Yes, with a real session; the local-test bypass is refused, see [Access-role tools](#access-role-tools) | `SystemAdmin` or `SystemOwner`. The full roster is restricted to elevated callers by design choice | None; the tool takes no parameters | `{"assignments": [{"principal_subject", "principal_issuer", "access_role", "granted_at", "granted_by_subject", "granted_by_issuer"}, ...], "system_owner_floor_warning": bool}` | None, except the one-time bootstrap of the first `SystemOwner`, see [Access-role tools](#access-role-tools) | PS state Postgres (`ps.service.authz`) | Not yet set; bounded by a few Postgres reads | Yes | Distinct `error[<code>]: <message>` strings for `AccessDeniedError` and `AuthorizationStoreUnavailableError`. A caller with no real session gets its own `error[<code>]:` string before any store call |
| ListAuditEvents | Accept an MCP `list-audit-events` tool call and read the shared audit trail, newest first and paginated, filtered by any combination of actor, resource type and id, action, time range and one `details` key | Yes, with a real session; the local-test bypass is refused, see [Access-role tools](#access-role-tools) | `SystemAdmin` or `SystemOwner`, checked after the input schema but before every other filter check and any audit query | Every parameter is optional. Text filters are non-empty; `action` and `resource_type` name registered values; `occurred_from` is not later than `occurred_to`; `page_size` is 1 to 100 (default 25); `cursor` is a token from an earlier page; `details` uses only `celex`, `regulatory_instrument_id` or `instrument_id`, with a non-empty value. All are checked before the audit query runs | `{"events": [{"id", "occurred_at", "actor_subject", "actor_issuer", "action", "resource_type", "resource_id", "outcome", "details"}, ...], "next_cursor": str \| None}`; `next_cursor` is `None` on the last page | None on the audit trail. The role gate can bootstrap the first `SystemOwner` | PS state Postgres (`ps.service.authz` for the role check, `ps.service.audit` for the trail) | Not yet set; bounded by the role reads and one keyset-paginated read | Yes | Distinct `error[<code>]: <message>` strings for `AccessDeniedError`, `InvalidAuditQueryFilterError` (naming the invalid filter) and `AuthorizationStoreUnavailableError` (no host, port or driver detail). A caller with no real session gets its own `error[<code>]:` string before any store call |
| VerifyAuditLog | Accept an MCP `verify-audit-log` tool call and check the integrity of the shared audit trail through `ps.service.audit` | Yes, with a real session; the local-test bypass is refused, see [Access-role tools](#access-role-tools) | `SystemAdmin` or `SystemOwner`, checked before any verification runs | None; the tool takes no parameters | `{intact, rows_checked, head_chain_seq, first_break}`. `first_break` is null when the chain is intact, else it carries `kind`, `chain_seq`, `id` and `occurred_at`; a `head_mismatch` has no broken row and carries only `kind` and `head_chain_seq` | None on the audit trail: a successful check writes no audit row. The role gate can bootstrap the first `SystemOwner` | PS state Postgres, shared Audit and Authorization components | Not yet set; one pass over the trail | Yes | `error[unauthenticated]: access-role management requires a real authenticated caller` for the bypass; `error[access_denied]: You do not have the required access role for this action.`; `error[authorization_store_unavailable]: The authorization store is temporarily unavailable.`; `error[internal_error]: an unexpected error occurred` |

### Audit row of `run-cypher`

The tool writes one `query.cypher` row per call, not Query Engine. The write is best-effort: a failure is logged and the result is unchanged.

- The outcome is `applied`, `rejected` for a write clause, or `failed`.
- The details hold the row count and the truncation flag, or an enumerated `reason_code`. They never hold the query text or a database error text.
- The actor is the verified caller, or the bypass sentinel under the local-test bypass.
- No row is written when the service configuration cannot be loaded or no actor can be resolved.

### Ingestion results and audit rows

- `outcome="already_ingested"` occurs only for a legacy `RegulatoryInstrument` that has no `celex`. The pipeline finds it by its `{short_name}-{version}` id before any stage runs, so `stages` is empty. An instrument that has a `celex` is rejected earlier, by the identity check.
- The `ingestion_run.submit` row of `ingest-regulation` is written before the identity check, with the run id as resource. The terminal `ingestion_run.complete` row holds the instrument id and the counts of new Obligations, new Capabilities and matched Capabilities, or an enumerated `reason_code`.
- A rejected CELEX that is already in the graph still gets a `succeeded` row, with `outcome=already_ingested` and zero counts.
- `start-ingestion` writes its rows through the run store, with the same counts, `celex` and `reason_code`.
- The actor is the verified caller, or `system:local-test-bypass` under the bypass.

### Orphaned runs

A row can stay `running` with no worker behind it, because the worker's terminal write failed or the process restarted. Startup marks every such row of an earlier process as failed (`ReconcileInterruptedRunsAtStartup`). `get-ingestion-status` repairs the row it reads (`ReconcileOrphanedRun`), which covers a failed terminal write while the process keeps running and any row the startup check could not write. Both are in [Ingestion Runs](../ingestion-runs/#actions):

- A compare-and-swap marks it `failed` with `error[ingestion_run_interrupted]: the ingestion run was interrupted before it finished; its outcome is unknown`. A worker that finished first keeps its result.
- The same transaction writes one `ingestion_run.complete` audit row (`reason_code=interrupted`) under the actor `system:ingestion-run-reconciler`.
- A repair that fails never fails the poll: the row is returned as it was read, and the failure is logged by exception class.

### Audit rows of a regulation check

A re-ingest runs the full Ingestion, Domain Mapper, Company Merge pipeline. Its audit pair has the run id of the re-ingest as resource and the caller as actor. The `ingestion_run.complete` row holds the real counts from the Company Merge result, or the failure `reason_code`.

A link-only or `finalize` completion runs no stage. It records its opening row just before its first succession group, and its stage list is empty. The row is needed because every succession group carries the id of the audit row.

### Near-miss merge batches

`merge-near-misses` only previews the merges and creates the approval. It refuses the whole set when one of these is not met:

- At least one review id is given, and none twice.
- Every review exists, is unresolved, has a kind that can be merged and names two live nodes.
- No two reviews share a node.
- The two sides of a Capability review are active and are not governed by two different Policies.
- An acknowledged id is a selected Capability review whose merge changes governance.

Each `merges` entry is the Graph Cleanup preview of that merge: the survivor and absorbed id, `state_digest` and `acknowledged`. A Capability entry adds `policy_case`, the edges to move and `governance`. A Role entry adds `instrument_id` and `moved_obligation_ids`.

When the approver signs, the merges run one after another through the Graph Cleanup executor of their kind. The executor:

1. checks the approver's role again
2. plans the merge again against the current graph and compares the state digest
3. writes the audit row (`capability.merge` or `role.merge`)
4. writes the graph and deletes the `PendingReview` in one gateway group

One failing merge does not stop the others. The stored outcome records `merged` or `failed` per review.

`unsettled` means that the outcome of a merge is not yet known. It is never stored. `check-near-miss-merges` returns it while a signed batch has no stored outcome and is less than five minutes past its expiry, or while the graph has not caught up with its log. After that, the call settles each merge with the effect verifier of its kind:

- A merge that is present in the graph is `merged`.
- An absent merge is `failed` and gets one `failed` audit row, unless the trail already holds one for that absorbed id and approval.

### Restore failures

Each of these returns its own message as `error[<code>]: <message>`:

| Failure | Error | Effect |
|---|---|---|
| The source override cannot be read | `CatalogSourceOverrideUnavailableError` (fixed text) | Fails closed; nothing is fetched |
| The source is unreachable, or the catalog or an artifact is missing or malformed | `CuratedSourceUnavailableError` | Nothing is restored |
| The id matches more than one catalog entry | `RestoreInstrumentIdAmbiguousError`, naming the colliding ids | No artifact is fetched |
| The id matches no catalog entry | `RestoreInstrumentIdNotFoundError`, naming the closest ids | No artifact is fetched |
| The opening audit row cannot be written | `AuditTrailUnavailableError` (REST: 503) | Nothing is restored |
| The service has no Graph Write Gateway | `GraphWriteUnavailableError` | Nothing is restored |
| The checksum or `schema_version` check fails | `RestoreArtifactRejectedError` | Nothing is restored |
| Any other stage fails, or `PS_COMPANYMERGE_CAPABILITY_MERGE_THRESHOLD`, `PS_COMPANYMERGE_CAPABILITY_REVIEW_THRESHOLD` or `PS_COMPANYMERGE_ROLE_REVIEW_THRESHOLD` is missing | `RestoreStageFailedError` | The message names the stage |

An unreachable graph returns the generic graph-unavailable string. An id that is unknown, ambiguous or cannot be fetched writes no audit row.

### Access-role tools

- The local-test bypass is refused for all five tools of `access_audit_tools.py`, not skipped. Role assignments are real, permanent rows keyed by identity, and the fixed bypass principal must never become `SystemOwner` in them. The audit trail is never available under the bypass either.
- A grant or a revoke, and its audit row, commit together. If the audit row of a change or of a denial cannot be written, the tool returns the store-unavailable error and nothing changes.
- The first `SystemOwner` is bootstrapped when the configured bootstrap owner (`PS_AUTHZ_BOOTSTRAP_OWNER_SUBJECT`, `PS_AUTHZ_BOOTSTRAP_OWNER_ISSUER`) makes the first call that resolves roles while no assignment exists. The role gate does this before it decides, so that call succeeds. Any other caller holds `AuthenticatedUser` only.
- `SystemOwner` also satisfies a `SystemAdmin` minimum. Without that, the bootstrapped owner would be locked out.

## Tool naming convention

Every MCP tool name is lower-kebab-case with at least two words, and its first word is a verb from the table below. One verb names one kind of capability, so a client can predict what a tool does from its first word. Adding a verb means adding a row here; a test reads this table and fails for any registered tool whose first word is not listed.

| Verb | Meaning | Example tool |
|---|---|---|
| `add` | Append a child to an existing parent | `add-control-to-draft` |
| `approve` | Record an approval decision on a proposed Policy | `approve-policy` |
| `check` | Report the state of something, such as an approval or an ingestion; `check-regulations` also re-ingests the amendments it finds | `check-cleanup-approval` |
| `create` | Create a new draft entity | `create-policy-draft` |
| `find` | Search the graph for candidates that match a criterion | `find-duplicate-obligations` |
| `get` | Read one named thing, or one fixed reference document | `get-policy` |
| `grant` | Give a principal an access role | `grant-access-role` |
| `ingest` | Run the full ingestion of a regulation and wait for its result | `ingest-regulation` |
| `invite` | Create an enrollment invite for a new user | `invite-user` |
| `list` | Read a collection of the same kind of thing | `list-audit-events` |
| `merge` | Request the merge of two entities of the same kind into one | `merge-capabilities` |
| `propose` | Move a draft Policy to proposed | `propose-policy` |
| `reject` | Record a rejection decision on a proposed Policy | `reject-policy` |
| `release` | Request the release of a Capability from a draft governing Policy | `release-capability-governance` |
| `reset` | Return a setting to its default | `reset-catalog-source` |
| `resolve` | Close a pending review | `resolve-near-miss` |
| `restore` | Load a curated artifact into the graph | `restore-instrument` |
| `revert` | Move a Policy back to an earlier lifecycle status | `revert-policy-to-draft` |
| `revoke` | Take an access role away from a principal | `revoke-access-role` |
| `run` | Execute a caller-supplied query | `run-cypher` |
| `set` | Change a setting to a given value | `set-catalog-source` |
| `split` | Request that an entity is separated back out of the one it was resolved onto | `split-capability` |
| `start` | Begin a background run and return its identifier at once | `start-ingestion` |
| `unmerge` | Request the reversal of an earlier merge | `unmerge-entities` |
| `update` | Change fields of an existing entity | `update-policy-draft` |
| `verify` | Recompute an integrity check and report the result | `verify-audit-log` |

The `merge`, `release`, `split` and `unmerge` tools never edit the graph themselves. They return a preview and create a passkey approval; the edit runs when the approver signs.

## MCP tool authorization

Every tool requires an authenticated caller. The table lists the additional gate each tool enforces and what happens under the local-test bypass:

- **Accepted:** the tool runs. The tools of `policy_draft_tools.py` and `policy_transition_tools.py` use a fixed local-test principal as the caller.
- **Role check skipped:** the tool runs without its role check.
- **Refused:** the tool returns an `error[<code>]:` string, because it needs a real session.

| Tool | Additional gate | Local-test bypass | Module |
|---|---|---|---|
| `run-cypher`, `get-domain-concepts`, `check-instrument-ingestion-status`, `list-near-misses`, `get-catalog-listing` | None | Accepted | `cypher_tools.py`, `ingestion_tools.py`, `near_miss_tools.py`, `catalog_tools.py` |
| `resolve-near-miss` | None | Accepted | `near_miss_tools.py` |
| `merge-near-misses` | `ComplianceOfficer`, explicit grant | Refused | `near_miss_tools.py` |
| `check-near-miss-merges` | Real authenticated session; only the creating caller reads the batch | Refused | `near_miss_tools.py` |
| `ingest-regulation`, `start-ingestion`, `get-ingestion-status`, `check-regulations`, `restore-instrument` | `ComplianceOfficer` | Role check skipped | `ingestion_tools.py`, `catalog_tools.py` |
| `set-catalog-source`, `reset-catalog-source`, `get-catalog-source`, `invite-user` | `SystemAdmin` or `SystemOwner` | Role check skipped | `catalog_tools.py` |
| `grant-access-role`, `revoke-access-role` | Per-role actor requirement (see the two actions above) | Refused | `access_audit_tools.py` |
| `list-access-roles`, `list-audit-events`, `verify-audit-log` | `SystemAdmin` or `SystemOwner` | Refused | `access_audit_tools.py` |
| `create-policy-draft` | Real authenticated session | Accepted | `policy_draft_tools.py` |
| `propose-policy`, `revert-policy-to-draft` | Real authenticated session; owner-only | Accepted | `policy_transition_tools.py` |
| `update-policy-draft`, `add-standard-to-draft`, `update-standard-draft`, `add-control-to-draft`, `update-control-draft` | Policy owner, `SystemOwner` or `SystemAdmin` | Accepted | `policy_draft_tools.py` |
| `get-policy` | Real authenticated session; any Policy in any status, `draft` included | Accepted | `policy_transition_tools.py` |
| `approve-policy`, `reject-policy` | `PolicyManager`, and not the Policy's owner | Accepted; the role is checked for the local-test principal | `policy_transition_tools.py` |
| `find-capability-merge-candidates`, `find-duplicate-obligations`, `list-capability-resolutions`, `merge-capabilities`, `merge-obligations`, `merge-roles`, `release-capability-governance`, `split-capability`, `unmerge-entities`, `check-cleanup-approval` | `ComplianceOfficer` | Refused | `graph_cleanup_tools.py` |

### How a gate is declared

Each tool declares its gate once, with `declared_tool` and a `ToolGate` constant from `tool_core.py`. `tool_gates.py` defines `ToolGate` and registers the declaration in the gate registry of the server. There are four kinds:

| Kind | When access is checked | Used by |
|---|---|---|
| Role | A wrapper checks the role before the tool body | Every tool with a fixed role in the table above, except the two below |
| Body | The service runs the same request gate after it has read the Policy, so an unknown id is reported before an access denial | `approve-policy`, `reject-policy` |
| Self-audited | The service checks the role that the change needs and writes its own denial row | `grant-access-role`, `revoke-access-role` |
| Authenticated only | No role gate; the declaration states a reason. Ownership rules, where they exist, are enforced by the service | All other tools |

### What a denial records

- A verified caller denied by a request gate gets the tool's `error[<code>]:` string and one best-effort `access.gate` audit row: outcome `rejected`, the operation name as resource, and only the required role in the details.
- A caller with no verified identity gets the denial and an operator-log entry, but no audit row, because a row needs an actor.
- `grant-access-role` and `revoke-access-role` write the `access_role.*` `rejected` row and no second row.

### What the build checks

`ps-service/tests/mcp_interface/test_gate_declarations.py` fails for a registered tool or REST route that declares no gate, authenticated-only marker or public-route marker. A REST route that answers every caller (`GET /status`, `GET /enrolled`) is marked public-route with a reason. The test also checks that the public-route paths are exactly the open-list paths of the bearer-token middleware that the REST router serves.

## Two ingestion progress models

`GET /ingestions/{run_id}` returns `IngestionProgressResponse` (`run_id`, `stage`), and the `get-ingestion-status` tool returns `IngestionRunStatusResponse` (`run_id`, `status`, `stage`, `result`, `error`). They look alike but answer different questions, so they do not share a shape:

| | REST `IngestionProgressResponse` | MCP `IngestionRunStatusResponse` |
|---|---|---|
| Source | The in-process stage registry of a synchronous run | The durable run row of a background run started by `start-ingestion` |
| Caller | Any authenticated caller | `ComplianceOfficer` |
| Unknown or finished run | HTTP 200 with `stage` empty; it cannot tell the two apart | `status` of `unknown`, `running`, `succeeded` or `failed` |
| Carries `result` and `error` | No | Yes |

One shared shape would either expose `result` and `error` to every authenticated caller or add a `status` that the stage registry cannot know. A shared durable status would be a persistence change and is not part of this design.
