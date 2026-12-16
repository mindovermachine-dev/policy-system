---
title: Regulatory Change Monitor
description: Detects amendments and ingests the new version.
---

Regulatory Change Monitor finds tracked EU instruments that have a newer consolidated version in Cellar and runs the full ingestion pipeline again for that version. When the new version is merged, it marks the old one as superseded. It works between the API layer, which runs the sweep, and the pipeline components ([Ingestion](../ingestion/), [Domain Mapper](../domain-mapper/), [Company Merge](../company-merge/)) that do the re-ingest.

## Domain Concepts

None new. The component maintains `RegulatoryInstrument.SUPERSEDED_BY`, documented under [Ingestion](../ingestion/).

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python package) | None | Python 3.14 | `ps-service/src/ps_service/change_monitor/` | `ps_service.change_monitor` |

### Who starts a sweep

There is no scheduler. A sweep runs when a person starts it through `POST /change-checks` or the MCP tool `check-regulations`. Both authenticate the caller and require an explicit `ComplianceOfficer` grant. The two actions on this page are internal calls and check no identity themselves.

The sweep itself is `run_change_check_sweep` in `ps-service/src/ps_service/api/change_check_orchestration.py`. It polls, then re-ingests each amended instrument in turn. It lives in the API layer because it needs the pipeline stages, and Regulatory Change Monitor must not import the API layer; the stages reach this component as an injected `PipelineRunner`.

### Which instruments are tracked

`regulation` and `directive` framework nodes are polled on the same code path. Each resolves to one base-act CELEX with its own consolidation lineage, and nothing in `PollForAmendments` branches on `instrument_type`.

`national_transposition` nodes are not tracked. Their obligations live in the national statutes of the member states. Each statute can be amended on its own in a national legal database, and there is no common EU-level access point, so polling a Directive's Cellar lineage says nothing about a member state amending its transposition. `TriggerReingestion` also guards against these nodes explicitly. Not built: monitoring per `national_transposition`, a work queue for ingesting transpositions, and tracking which transpositions must be redone when a directive is superseded. [Directives and national law](../../../../concepts/directives/) explains the two kinds of node.

### How an amendment is detected

Detection uses the link Cellar keeps between a base act and its consolidated versions:

- The endpoint is `https://publications.europa.eu/webapi/rdf/sparql`, called with GET and `format=application/sparql-results+json`, without authentication and with a 30-second timeout.
- The predicate is `cdm:act_consolidated_consolidates_resource_legal`, filtered to the CELEX of the base act. A consolidated CELEX ends in its consolidation date, so sorting by CELEX sorts by date. The client returns the newest last.
- `ps-service/tests/change_monitor/test_cellar_consolidated.py` checks the query against the live endpoint, and the capstone test `ps-service/tests/change_monitor/test_live_capstone.py` checks a consolidated re-ingest.

The newest consolidation is compared with a baseline: a CELEX the caller passes as an override, else the node's `effective_date`. With neither, the instrument is reported as amended with the reason `baseline_unknown`. The sweep passes no overrides.

Polling reports only which instruments have a newer version. It produces no delta report of the affected content; the shape of such a report is undecided.

### Graph writes

Every graph write this component makes is submitted to the [Graph Write Gateway](../graph-write-gateway/) as a gateway group, and the component holds no other path to write to FalkorDB. Its FalkorDB handles are used for reads only. `ps-service/tests/change_monitor/test_no_graph_write_path.py` fails if a write clause, a FalkorDB write connection, the gateway's apply machinery or one of the removed direct-write statements appears in the package.

The gateway comes from `graph_write_access`. The sweep resolves it first, before it opens any graph, because even a `finalize` or link-only re-ingest, which runs no stage, writes the succession. Without a gateway the sweep fails with `GraphWriteUnavailableError` before anything is read or written. There is no direct-write fallback.

A group covers one graph, so recording a succession takes several groups, in this order:

1. Native graph: the new version's `version` property, once Ingestion has run.
2. Native graph: the `ReingestProgress` marker, one group per completed stage.
3. Native graph: the link. One group stamps any legacy `SUPERSEDED_BY` edge with its identity, upserts the edge (identity `SUPERSEDED_BY:<prior_id>-><new_id>`, `absorbed=true`), sets the prior's `status` to `superseded` and upserts the marker with stage `linked`.
4. `policy_system`: the mirrored edge and the prior's `status`.
5. Native graph: delete the `ReingestProgress` marker.

After each group the writer requires the graph to hold everything committed to its log. If it does not, the writer raises `SuccessionPersistenceError` and the next sweep resumes from the stage markers or the `linked` marker. Before the sweep classifies an instrument, it applies any pending entries of the native graph (`ensure_caught_up`).

### Audit rows

Every group carries the `audit_event_id` of the sweep's `ingestion_run.submit` opening row.

- A re-ingest that runs stages records the opening row up front.
- A link-only or `finalize` re-ingest that will write the succession records the opening row, and the matching `ingestion_run.complete` row, just before its first group.
- `already_processed` writes no group and no row.

If the opening row cannot be written, the whole sweep stops; instruments it already finished stay finished. The `ingestion_run.complete` row is best effort.

### Edge cases of the writes

Write behaviour:

1. The `SUPERSEDED_BY` edge carries the gateway `identity` property, `SUPERSEDED_BY:<prior>-><new>`. This is the repo-wide edge identity formula, with the edge type in front.
2. A succession step whose node is missing from the graph is refused by the gateway and raises `ChangeMonitorStateError` with nothing written.
3. A group that is committed but not yet applied raises `SuccessionPersistenceError` (`committed_apply_pending`).
4. [Export](../export/) records one system audit row per run, and no embedding persists after a mid-run LLM failure.
5. A link-only or `finalize` re-ingest that writes the succession records an `ingestion_run.submit` / `ingestion_run.complete` audit pair with stages `[]`, because every group carries an audit link.
6. The sweep resolves the gateway first, so a service without one fails the whole sweep, including a link-only or `finalize` re-ingest.
7. The message of a failed write starts with `FalkorDB write failed:`.
8. The `policy_system` group starts with a defensive `StampEdgeIdentity` for a legacy edge. When there is no such edge, the stamp is dropped from the log.

### Known limits

- Stage inputs are scoped to the version: Domain Mapper reads only the new version's `RegulatoryInstrument` subtree and its `EXPRESSES` Requirements. But Company Merge still reads the whole baseline, so `matched_capabilities` includes Capabilities of prior versions.
- A legacy link written by an ingestion-only sweep is not mapped if its successor is itself superseded by a newer version before the repair runs.

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/change_monitor/__init__.py` | Package front door — re-exports `poll_for_amendments` and `trigger_reingestion` | — |
| `ps-service/src/ps_service/change_monitor/poll.py` | `poll_for_amendments` — enumerate the tracked set and detect newer consolidated versions, read-only | PollForAmendments |
| `ps-service/src/ps_service/change_monitor/trigger.py` | `trigger_reingestion` — run the full re-ingest for an amended instrument (through an injected `PipelineRunner`) and record its succession last, as gateway groups anchored to the sweep's audit row; `classify_reingestion` classifies fresh / resume / repair / finalize / already-processed from durable graph facts; `will_reingest` tells the sweep whether a re-ingest will run stages; `national_transposition` guard | TriggerReingestion |
| `ps-service/src/ps_service/change_monitor/cellar_consolidated.py` | Cellar SPARQL client — the consolidated expressions of a base act, newest last (injected HTTP transport) | PollForAmendments |
| `ps-service/src/ps_service/change_monitor/graph_reader.py` | Fixed Cypher read of the tracked instrument set from `policy_system` (`status: active`, `source_type: external`, `instrument_type ∈ {regulation, directive}`) | PollForAmendments |
| `ps-service/src/ps_service/change_monitor/succession.py` | `SUPERSEDED_BY` + `status` bookkeeping as gateway groups — against `{short_name}_native` the version property, each stage marker, and the link (the edge, its `absorbed` flag, `status: superseded` and the `linked` stage marker together in one gateway group), then the same edge and status mirrored into `policy_system` as one gateway group, then the `ReingestProgress` marker (stage bookkeeping, not UC-4 content) deleted; each step is idempotent; plus the fixed reads that classify a re-ingest | TriggerReingestion |
| `ps-service/src/ps_service/change_monitor/graph_submission.py` | The gateway seam — `SuccessionTarget` (submitter, graph names, memoised audit anchor), `submit_succession_group` (one group, then `require_caught_up`; a missing target becomes `ChangeMonitorStateError`, any other failure `SuccessionPersistenceError`), `ensure_caught_up`, `edge_identity` | TriggerReingestion |
| `ps-service/src/ps_service/change_monitor/falkordb_client.py` | FalkorDB connection surface + graph-naming helpers (near-duplicate of the Company Merge client, by design); imports no driver (`connect` returns the gateway's `ReadOnlyDatabase`) | PollForAmendments, TriggerReingestion |
| `ps-service/src/ps_service/change_monitor/models.py` | Core types shared by `poll` / `trigger` / `graph_reader` (frozen dataclasses), the stage names `PIPELINE_STAGES` and the `PipelineRunner` protocol | — |
| `ps-service/src/ps_service/change_monitor/errors.py` | Component-specific exception types under a shared `ChangeMonitorError` base | — |

## Actions

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| PollForAmendments | Poll Cellar/ELI for newer consolidated versions of tracked instruments (`instrument_type: regulation` and `directive` framework nodes, identical code path; `national_transposition` nodes are excluded, see [Kind](#kind)) | No (internal call; the endpoint or MCP tool that starts the sweep authenticates the caller) | None here; the caller of the sweep needs an explicit `ComplianceOfficer` grant | None. Only RegulatoryInstrument nodes with `status: active` and `source_type: external` are polled; with none, the report is empty | Returns a `PollReport` with one finding per tracked instrument (`current`, `amendment_detected`, `poll_failed` or `not_configured` when the node has no CELEX). `amendment_detected` means Cellar holds a consolidation newer than the baseline, or no baseline is known; it gates `TriggerReingestion` | None (read-only against Cellar/ELI) | Cellar/ELI, FalkorDB (read) | Not yet set; one Cellar query per instrument, each with a 30-second timeout. No scheduler, so no polling interval | Yes | A failed Cellar query is isolated to its instrument (`outcome="poll_failed"`) and the poll continues. Any other error, such as a failed graph read, aborts the poll |
| TriggerReingestion | For an amended instrument, run the full re-ingestion cycle for the new version — Ingestion, Domain Mapper (extract, derive), Company Merge — through the same stage sequence the catalog pipeline uses (handed in as an injected `PipelineRunner`, because Regulatory Change Monitor must not import the API layer), then record the `SUPERSEDED_BY` succession as the last write | No (internal call; the endpoint or MCP tool that starts the sweep authenticates the caller) | None here; the caller of the sweep needs an explicit `ComplianceOfficer` grant | PollForAmendments detected a real new consolidated version; instrument is not a `national_transposition` (guarded before any stage runs); when stages will run, the chat model, the embed model, the Capability merge and review thresholds and the Role review threshold are configured (checked before any stage or graph write) | The new version is ingested, mapped and merged into `policy_system`; only then are `SUPERSEDED_BY` (`absorbed: true`) and the prior's `status: superseded` written, in `{short_name}_native` and in `policy_system` | Runs the four stages for the new version; submits the `ReingestProgress` stage markers and the succession to the Graph Write Gateway as gateway groups in `{short_name}_native`, then the succession as one gateway group in `policy_system`; a link-only or `finalize` re-ingest records its `ingestion_run.submit` / `ingestion_run.complete` audit pair before its first group | Ingestion, Domain Mapper, Company Merge (via the injected runner), Cellar/ELI, the configured LLM provider, FalkorDB, Graph Write Gateway, Audit | Bounded by the full pipeline for the consolidated document | Yes — durable markers make a retry re-run only the missing stages; re-triggering a processed version is a no-op; a crash between the three succession writes resumes at the first outstanding one; an edge written by the earlier ingestion-only sweep (no `absorbed` flag) is repaired once by the next sweep | A failed stage leaves the prior `active`, writes no `SUPERSEDED_BY` and reports an enumerated reason code (no raw exception text); without a gateway the sweep fails with `GraphWriteUnavailableError` before any graph is opened; a succession group committed but not yet applied raises `SuccessionPersistenceError` and the next sweep resumes from the `linked` marker; the sweep continues with the next instrument; a `national_transposition` target aborts before any write. See [Known limits](#known-limits) |
