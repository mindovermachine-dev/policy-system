---
title: Export
description: Writes an ingested instrument to a curated artifact.
---

Export turns an instrument that is already ingested into a curated artifact: a manifest, two checksummed graph files and an entry in `catalog.json`. [Restore](../restore/) loads that artifact into another deployment without an LLM provider.

## Domain Concepts

None. Export reads the baseline and native graphs that Domain Mapper defines. The `embedding` property it fills in on the source `{short}_baseline` graph is the one Company Merge caches during convergence (see [Company Merge](../company-merge/)).

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python package) | None (calls LLM Interface) | Python 3.14 | `ps-service/src/ps_service/export/` | `ps_service.export` |

**Implementation Guidance:**

### Entry points

- `POST /exports` requires the `ComplianceOfficer` access role. `ps-cli export instrument` calls it. The route works in a scratch directory of its own per request and returns the manifest and the base64-encoded baseline and native blobs.
- `tools/curated-export/export_instrument.py` is a thin shim for maintainers who run locally. It builds its own gateway and system audit recorder for the `--host` and `--port` it reads, so its reads and writes reach the same server.

Both need FalkorDB, the LLM Interface and the PS state database, which holds the graph mutation log and the audit trail.

### Order of a run

The route checks everything that can refuse the run before it computes or writes anything:

1. Derive the short name from the instrument id. A malformed id is a 404 (`ExportInstrumentNotFoundError`).
2. Require the embedding model, `PS_LLMINTERFACE_EMBED_MODEL`. Without it the answer is 503 (`ExportConfigIncompleteError`).
3. Resolve the gateway through `graph_write_access`. Without one the run fails with `GraphWriteUnavailableError` (503); there is no direct-write fallback.
4. Check that the baseline graph exists by listing the graphs, then find the instrument in it. Either one missing is a 404. The graph list is used because a query against a missing key would create an empty graph.
5. Run the near-miss gate (below).
6. Record one system audit row (`export.instrument`) through `SystemAuditRecorder`. When it cannot be written the run stops with `AuditTrailUnavailableError`.
7. Run `export_instrument`.

`export_instrument` then does the work in a fixed order:

1. Fill in missing embeddings on the live `{short}_baseline` graph.
2. Serialize the baseline graph and check that its `RegulatoryInstrument.id` equals the requested id (`ExportInstrumentIdMismatchError` otherwise). Serialize the native graph.
3. Write `baseline.json` and `native.json`, then `manifest.json`.
4. Regenerate `catalog.json` from every manifest on disk, so a re-export never drops the entry of another instrument.

The shim runs the near-miss gate first, then builds the gateway and the audit recorder. It exits 1 on a refusal.

### Near-miss gate

Near misses must be resolved (`list-near-misses`, then `resolve-near-miss` or `merge-near-misses`) before an instrument is exported. Review decisions live in the single-tenant graph, outside the exported graphs, so the artifact would lose them.

- The gate reads the unresolved reviews through Company Merge's `list_pending_reviews`, the same rule as `list-near-misses`: both referenced nodes still exist.
- It blocks when an `incoming_id` or `nearest_existing_id` equals the id of a node of the review's own kind (Capability or Role) in the instrument's `{short}_baseline` graph.
- A blocked run raises `ExportUnresolvedNearMissesError` with the count and the review ids (HTTP 409, `export_unresolved_near_misses`). It emits one log entry with `outcome="refused"`, records no audit row, submits no group and writes no file.
- A review of a kind without a registered spec is refused the same way, with 409 `review_kind_unsupported`.
- An unreadable single-tenant graph fails the run closed, before any audit row.

The single-tenant graph is `ServiceConfig.falkordb_graph` (`PS_FALKORDB_GRAPH`, default `policy_system`), resolved once by `load_config()`. Export reads it for this gate only.

### Embedding backfill

The backfill is the only graph write Export makes. It is a deliberate side effect on the source graph, made so that Restore never needs a live LLM provider.

It covers Capability and Role nodes, and Policy nodes for internal sources. Role embeddings let Restore score Role near misses offline.

- It is submitted to the [Graph Write Gateway](../graph-write-gateway/) as one gateway group of embedding-only `UpsertNode` primitives, anchored to the event id of the audit row.
- One `RouteEmbedding` call is made per node that has no embedding. Every embedding is computed before any is submitted, so a call that fails mid-run persists none.
- The baseline graph must hold everything committed to its log, both before the nodes are read and after the group is submitted.
- When every node already has an embedding, no group is submitted and the mutation log gains no entry.
- `ExportGraphWriteError` is raised when the gateway refuses the group, the store is unreachable, the group is committed but not yet applied, or the graph cannot store an embedding value.

Export holds no other path to write to FalkorDB; its own handle only reads. `ps-service/tests/export/test_no_graph_write_path.py` fails if a write clause, a FalkorDB write connection or the gateway's apply machinery reaches the package or the REST orchestration. It scans the CLI shim for write clauses only, because the shim opens its own FalkorDB connection.

### Serialization

- The serializer asks the graph for its own labels and relationship types (`CALL db.labels()`, `CALL db.relationshipTypes()`). One function therefore serves the baseline and the native graph, for `external` and `internal` sources alike.
- A node with no label or with more than one raises `ExportSourceGraphError`. So does a graph that still carries a replay progress record, because its content is incomplete.
- Serializes per-instrument `{short}_baseline`/`{short}_native` graphs only, so a `MergedCapability`, `MergedObligation`, `MergedRole` or `ResolvedCapability` marker, which exists only in the single-tenant graph, is never serialized. The serializer also leaves these labels out of whatever graph it reads. A cleanup merge or a semantic resolution therefore needs no re-export.
- `baseline.json`, `native.json`, `baseline_sha256` and `native_sha256` are deterministic for the same input. The manifest's `exported_at` is not.

### Failures after the audit row

A failure inside `export_instrument` is answered 502 (`ExportStageFailedError`) with the stage it happened in:

| Stage | Raised by |
|---|---|
| `embedding` | `ExportGraphWriteError` |
| `serialization` | `ExportSourceGraphError`, `ExportInstrumentIdMismatchError` |
| `export` | Anything else, such as a failed embedding call |

### Licensing

The licensing of curated content is confirmed once for the whole project, before the first artifact is committed. See `curated-content/LICENSING.md`.

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/export/__init__.py` | Package front door, re-exports `InstrumentManifest` | — |
| `ps-service/src/ps_service/export/models.py` | `InstrumentManifest`, `SerializedNode`, `SerializedEdge`, `SerializedGraph` — plain frozen dataclasses | — |
| `ps-service/src/ps_service/export/errors.py` | `ExportSourceGraphError`, `ExportInstrumentIdMismatchError`, `ExportGraphWriteError` (the backfill group did not take effect) | — |
| `ps-service/src/ps_service/export/falkordb_connection.py` | `_GraphQueryHandle` Protocol and `graph_query_handle(db, name)`: the read handle over the gateway's `ReadOnlyDatabase` (every query is `GRAPH.RO_QUERY`; no driver import). Raw key operations live in `graph_gateway/key_port.py`, outside Export | — |
| `ps-service/src/ps_service/export/embeddings.py` | `backfill_capability_embeddings` — computes every missing embedding for the source `{short}_baseline` graph's Capability and Role (and, for internal sources, Policy) nodes, then submits them as one gateway group of embedding-only `UpsertNode` primitives before serialization | — |
| `ps-service/src/ps_service/export/serialize.py` | `serialize_graph`, `to_json_bytes`, `parse_serialized_graph_json`, `checksum_bytes` — the generic graph/JSON codec and SHA-256 checksum | — |
| `ps-service/src/ps_service/export/catalog_writer.py` | `write_manifest`, `read_manifest`, `write_catalog_json` — `manifest.json`/`catalog.json` I/O, including the packaged copy under `ps_service.api.curated_content` | — |
| `ps-service/src/ps_service/export/near_miss_gate.py` | `unresolved_near_miss_review_ids` — the ids of the unresolved `PendingReview` nodes that touch the instrument's `{short}_baseline` nodes of any registered reviewable kind (matched within the review's own kind); shared by `run_export` and the maintainer shim | ExportInstrument |
| `ps-service/src/ps_service/export/export_instrument.py` | `export_instrument`, `InstrumentDescriptor` — the top-level orchestration (embed through the gateway → serialize → checksum → manifest → catalog.json); takes the gateway submitter, the audit event id and the baseline graph name | ExportInstrument |
| `ps-service/src/ps_service/api/export_audit_actions.py` | The `export.instrument` audit action and its typed details (instrument id and `status`), registered with Audit | — |
| `ps-service/src/ps_service/api/export_orchestration.py` | `run_export` — resolves the gateway, runs the near-miss gate, records the system audit row, runs `export_instrument` and maps its failures to stages | ExportInstrument |
| `tools/curated-export/export_instrument.py` | Thin maintainer CLI shim over `ps_service.export.export_instrument`; runs the same near-miss gate first (exit 1, nothing written) and builds its own gateway and system audit recorder | — |

## Actions

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| ExportInstrument | Serialize one already-ingested instrument's `{short}_baseline`/`{short}_native` graphs into a checksummed, schema-versioned curated artifact under `curated-content/{instrument_id}/`, and regenerate `catalog.json` | Yes for `POST /exports`; none for the maintainer shim, which runs locally | `ComplianceOfficer` access role for the route; n/a for the shim | Instrument already ingested (MergeBaselineGraph and, for external sources, DeriveObligationsAndCapabilities have run); no unresolved near-miss `PendingReview` of any registered kind (Capability, Role) touches the instrument's `{short}_baseline` nodes (resolve them first); LLM Interface configured for the embedding backfill; a Graph Write Gateway installed (PS state database configured) and the system audit row writable | `manifest.json`/`baseline.json`/`native.json` written for the instrument; `catalog.json` regenerated from every manifest on disk; source `{short}_baseline` graph gains `embedding` on its Capability, Role and (internal sources) Policy nodes through one gateway group | Records one `export.instrument` system audit row; submits the embeddings to the source `{short}_baseline` graph as one gateway group (nothing when no node lacks one); writes files under `curated-content/` and the packaged `ps_service.api.curated_content` copy | Graph Write Gateway, Audit, FalkorDB (read), LLM Interface (`RouteEmbedding`), local filesystem | Bounded by one `RouteEmbedding` call per Capability, Role or Policy node lacking an embedding; paid once, at curation time | No (a re-run computes embeddings only for nodes still lacking one, and rewrites the artifact) | Before the audit row, the backfill and any file: unresolved near misses raise `ExportUnresolvedNearMissesError` (HTTP 409; the shim exits 1), an unreadable single-tenant graph fails closed, and a missing gateway raises `GraphWriteUnavailableError` (503). An unwritable audit row raises `AuditTrailUnavailableError` before any embedding is computed. A failed embedding call writes nothing. A failed or pending backfill group raises `ExportGraphWriteError`. A node with zero or more than one label raises `ExportSourceGraphError` before any file is written |
