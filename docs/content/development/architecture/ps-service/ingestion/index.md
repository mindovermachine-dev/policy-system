---
title: Ingestion
description: Fetches a regulation or an internal document and stores its structure in a native graph.
---

Ingestion is the first stage of the pipeline. It fetches an EU regulation from Cellar/ELI, or takes an internal document
that a customer wrote, and stores its structure in a FalkorDB graph of its own, `{short}_native`. The
[Domain Mapper](../domain-mapper/) then reads that graph. For an internal document, Ingestion also writes the finished
baseline graph, so the Domain Mapper is not used.

## Domain Concepts

### Regulatory instrument

#### Constraints

| Constraint | Description |
|---|---|
| Read-only once created | A new version is a new node. The [Regulatory Change Monitor](../regulatory-change-monitor/) links the old node to it with `SUPERSEDED_BY` and sets the old node's `status` to `superseded` |
| Natural-key identity | `{SHORT}-{VERSION}` (e.g. `CRA-1.0`). The model reserves `{SHORT}-{JURISDICTION}-{VERSION}` (e.g. `NIS2-DE-1.0`) for a `national_transposition` node. There is no separate surrogate key |
| Directive/transposition split | A `directive` source produces one EU-level framework node. In the model, each national text is a `national_transposition` node of its own that `TRANSPOSES` the framework node. No adapter ingests national texts yet: the Cellar/ELI Adapter produces only `regulation` and `directive` |

#### Attributes

| Attribute | Description | Type | Min | Max | Rules |
|---|---|---|---|---|---|
| `id` | Same as Identity | string | — | — | Required |
| `title` | RegulatoryInstrument title | string | — | — | Required |
| `source_type` | `external` or `internal` | enum | — | — | Required |
| `instrument_type` | `regulation` \| `directive` \| `national_transposition` | enum | — | — | Required for `source_type: external`; absent for `internal` |
| `jurisdiction` | Jurisdiction or org-unit scope | string | — | — | Required for `external` (the Cellar/ELI Adapter always sets `EU`); optional for `internal`; a single ISO 3166-1 alpha-2 code for `national_transposition` |
| `celex` | CELEX identifier of the base act (e.g. `32024R2847`) | string | — | — | Optional; set by the Cellar/ELI Adapter, so that the change monitor can poll for amendments |
| `effective_date` | ISO 8601 date | date | — | — | Required; for a `directive`, the date by which member states must have transposed it |
| `version` | Version string | string | — | — | Required; the Cellar/ELI Adapter always sets `1.0`, and the change monitor sets later versions |
| `status` | `active` \| `superseded` \| `vacated` | enum | — | — | Required |

### Native Structural Graph (adapter-defined)

The per-regulation graph in the shape its source defines. It is not a concept of the PS Conceptual Model; the model begins at the baseline graph that Domain Mapper (external sources) or the internal-seed adapter (internal sources) produces.

#### Constraints

| Constraint | Description |
|---|---|
| Source-native shape, not a fixed schema | Each Ingestion Adapter persists whatever hierarchy its source actually has (e.g. Cellar/ELI: TITLE/CHAPTER/SECTION/ARTICLE/PARAGRAPH/ANNEX/RECITAL) — no generic/common node schema is imposed across sources |
| One FalkorDB graph per regulation | Each instrument has its own graph, named `{short_name}_native` in lower case (e.g. `cra_native`), so that a re-ingest or reset of one does not affect the data of another. Both the Cellar/ELI Adapter and the internal-seed adapter do this; another adapter may choose differently |
| Implicit contract with Domain Mapper | The shape an Ingestion Adapter writes is only ever read by its paired Domain Mapping Adapter (see [Domain Mapper](../domain-mapper/)) — adapter pairs are added and changed together |
| Contract is unenforced | No shared schema or contract test catches drift between an Ingestion Adapter's output shape and the input shape that its paired Domain Mapping Adapter expects. The pair must be reviewed and changed together |
| Anchored to RegulatoryInstrument | Every native structural node is reachable from a RegulatoryInstrument node through `HAS`, so the source text stays traceable after Domain Mapper's extraction pass. Ingestion checks this after each external run |
| Versions coexist | After a [Regulatory Change Monitor](../regulatory-change-monitor/) re-ingest, `{short_name}_native` holds more than one version of the instrument. See [Several versions in one native graph](#several-versions-in-one-native-graph) |

#### Several versions in one native graph

Each version's structural subtree is anchored to its own `{SHORT}-{VERSION}` RegulatoryInstrument node. Structural node ids
start with the source identifier (base act or consolidated expression), so the subtrees never collide.

The Domain Mapper reads one version at a time. Extraction reads the `RegulatoryInstrument` node by id and reaches its
Articles and Annexes through `HAS`. Derivation reads the Requirements that the node `EXPRESSES`.

The reachability check therefore guarantees that every structural node is reachable from *some* RegulatoryInstrument node.
It does not guarantee that the graph holds a single version.

#### Attributes (Cellar/ELI Adapter)

| Attribute | Description | Type | Min | Max | Rules |
|---|---|---|---|---|---|
| `element_type` | `TITLE` \| `CHAPTER` \| `SECTION` \| `ARTICLE` \| `PARAGRAPH` \| `ANNEX` \| `RECITAL` | enum | — | — | Required; stored as the node label. Specific to Cellar/ELI: other adapters define their own vocabulary. `TITLE` is accepted but never created, see below |
| `text` | Verbatim text of this structural element, with whitespace collapsed | string | — | — | On `ARTICLE`, `PARAGRAPH`, `ANNEX` and `RECITAL`. Empty on an `ARTICLE` that has paragraphs. `CHAPTER` and `SECTION` have no `text` |
| `heading` | Heading of the element | string | — | — | On `CHAPTER`, `SECTION` and `ARTICLE`; may be empty |
| `citation_ref` | Citation label of this element, e.g. `Art. 9`, `Art. 9(1)`, `Annex I`, `Recital 12` | string | — | — | Required; used as `source_ref` by Domain Mapper's extraction edges |
| `order` | Position among siblings, from 1 | integer | 1 | — | Required |

A `TITLE` element is a transparent container: the adapter walks it, creates no node for it and attaches its children to the
current parent. No CRA, GDPR or NIS2 document has `TITLE` markup, so this is untested, not a deliberate choice for a source
that uses it.

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python package) | None | Python 3.14 | `ps-service/src/ps_service/ingestion/`, adapters under `ps-service/src/ps_service/ingestion/adapters/` | `ps_service.ingestion`, `ps_service.ingestion.adapters` |

Ingestion is stateless. What it writes to FalkorDB, through the [Graph Write Gateway](../graph-write-gateway/), is its only
persistent state.

### Adapters

- Source-specific fetch and parse logic lives behind an Ingestion Adapter interface (`ps_service.ingestion.adapters.base`),
  with one concrete adapter per regulatory source.
- The Cellar/ELI Adapter is the only external-source implementation. Adding SOX, HIPAA or FDA means adding an adapter, not
  changing Ingestion's core.
- Internal documents go through a separate adapter, `internal_seed`, with its own entry point. It does not implement the
  `IngestionAdapter` interface, because the caller sends the document and there is nothing to fetch.

### Fetching from Cellar/ELI

- **No retry.** A fetch fails clearly, and the caller decides whether to try again: a person for a manual UC-1 run, the next
  sweep for the Regulatory Change Monitor. Each request has a timeout of 30 seconds.
- **No authenticity check** (e.g. signing) beyond TLS. Ingestion trusts Cellar/ELI's own content integrity.
- **No pagination or chunking.** The whole document is parsed in memory and submitted as one group, whatever its size.

### Graph writes

Every graph write of this component is submitted to the [Graph Write Gateway](../graph-write-gateway/). It holds no other
path to write to FalkorDB. `ps-service/tests/ingestion/test_no_graph_write_path.py` is the guard: it fails if a module of the
package passes write Cypher to a graph handle, opens a FalkorDB connection, or imports the gateway's applier or Cypher.

| Run | Groups, in order | Content of a group, in order |
|---|---|---|
| External | ONE native group | RegulatoryInstrument node, structural nodes, `HAS` edges |
| Internal seed | Native group | The submitted nodes, the submitted edges, retirements |
| Internal seed | Baseline group | RegulatoryInstrument, reference nodes (Role, Capability, Policy, Standard, Control), dependent nodes (Obligation, Requirement), classification nodes (PracticeArea, RiskPath), edges, retirements |

A group follows these rules:

- Every edge carries an `identity` property, `{type}:{source id}->{target id}`.
- An edge whose endpoint exists neither in the group nor in the graph is dropped silently. Nothing is logged for it, because
  the gateway would refuse the whole group. An internal seed cannot reach this case: an undeclared endpoint fails validation.
- A property that the gateway cannot store is refused before anything is submitted, with `IngestionPersistenceError` or
  `InternalSeedError`. That is a reserved key (`id` or `embedding`, and `identity` on an edge) or a non-finite number.
- Re-ingesting a smaller property map keeps the properties that are already on the node. A node ingested without an embedding
  stays without one.
- A re-run after an interrupted run completes it and ends at the digest of an uninterrupted run. A group that already took
  effect is `unchanged` and logs nothing.
- A request that is rejected in pre-flight writes and logs nothing to a graph.

The other pipeline stages have their own rules: see [Domain Mapper](../domain-mapper/#kind) and
[Company Merge](../company-merge/#kind).

### Graph reads

- The external pipeline reads which edge endpoints outside the group already exist, once, before the submit. After the
  submit it runs the reachability counts. A read of a graph that does not exist yet counts as zero.
- The internal seed reads the contents of its two graphs through the gateway, for [retirement](#retirement-on-resubmission).
- The check for an already merged instrument is not part of this package. It is in
  `ps-service/src/ps_service/api/ingestion_orchestration.py`, which reads the merged graph before any stage runs.

### Audit anchor

Every group is logged under an `audit_event_id`. Each run that writes a graph records one `audit_events` row through the
gateway's system-audit helper, and passes its id to every stage:

| Field | Value |
|---|---|
| Actor | `system:ingestion`, issuer `system` |
| Action | `ingestion_run.submit` |
| `resource_id` | The run id |

- This covers synchronous and asynchronous catalog runs, the internal-seed route, and the change-check re-ingest, including
  a resume or repair run that starts at extraction, derivation or merge.
- The row is separate from the rows that the entry points write for the caller. A sweep's resume, even one that runs merge
  alone, therefore has this row beside the sweep's own caller-actor pair, with the same `resource_id`.
- The same id anchors the groups of the Domain Mapper's extract and derive stages and of Company Merge's merge stage.
- An audit outage is fail-closed. The run stops before any graph is written and the request is answered 503. In a sweep, if
  only this row cannot be written, an audit outage blocks such a resume (`reingest_failed`, marker untouched, retried by the
  next sweep). If the sweep's own opening row cannot be written, the whole sweep stops.

The internal-seed route requires the `ComplianceOfficer` access role. Another caller is refused with 403 before any group is
submitted.

### Fail closed without a gateway

The service has no gateway when the PS state database is not configured, or when the gateway could not be built at startup.
Then every run that would write a graph (ingestion, extraction, derivation and merge, including a resume or repair run) is
answered 503 (`graph_unavailable`), or fails in a sweep with `GraphWriteUnavailableError`. It never falls back to a direct FalkorDB write.

An internal-seed run and a sweep stop before any graph is opened. A catalog run first reads the merged graph to check the
instrument's identity, so a request for an instrument that is already there gets its normal answer without a gateway.

The rule also covers Company Merge: a merge-only resume or repair needs the gateway, although no earlier stage runs.

### Identity backfill

A graph written before the gateway existed holds edges without `identity`. The gateway merges edges on that property, so a
re-ingest would add a parallel edge beside each of them. Before its first group on a target graph, the submit path therefore
calls the gateway's `stamp_legacy_edge_identity`. It gives those edges their identity through one logged
`StampEdgeIdentity` group (see [Graph Write Gateway](../graph-write-gateway/)). The call is idempotent. On a fresh graph it
costs one read and logs nothing.

### Retirement on resubmission

An internal-seed submission is always the complete document. Anything else in the instrument's `{short}_native` and
`{short}_baseline` graphs was left by an earlier submission, for example by a rename, so the adapter deletes it:

1. It checks that each graph has caught up with its log, and reads the node ids and edge identities that the graph holds. It
   does this through the gateway, for both graphs, before the first write. A lagging graph or a failed read is refused with
   `InternalSeedError`, and nothing is written.
2. It adds the deletes to the same group, after the upserts: first a `DeleteEdge` for each edge that the document no longer
   contains, then a `DeleteNode` for each such node. An edge without `identity` is stamped before it is deleted. The upserts
   and deletes of one graph commit or fail as one unit.
3. The group carries an `ExpectedPosition` precondition at the log position of the read. If another writer logs to the graph
   in between, the group is refused.

What is deleted, and what is not:

- Ownership is graph membership. Nothing is added to the submission, and the deletes follow only from the graph contents and
  the submitted nodes and edges. No other instrument's graph is read or written.
- Nodes and edges of a label or type that the seed cannot carry belong to other writers and are never retired. The exception
  is an edge from a retired node to such a node: it is removed with the node.
- An unchanged document deletes and logs nothing.
- The graphs are per short name. Resubmitting under a new `{SHORT}-{VERSION}` id therefore replaces the previous version in
  these graphs. The previous version survives only in the log and in exports.
- A surviving node keeps properties that an earlier submission set and that the document no longer names.
- The merged `policy_system` graph is out of scope.

### Progress of a run

The stage that a run is executing can be read while the run is in progress, in addition to the per-stage report at the end.
The orchestration records it in `ps-service/src/ps_service/api/run_status.py`. It is a best-effort observation, not an
authoritative record: if two in-flight runs ever share a run id, it can be wrong. See
[Two ingestion progress models](../mcp-interface/#two-ingestion-progress-models).

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/ingestion/__init__.py` | Package front door, re-exports `ingest_regulatory_instrument` | — |
| `ps-service/src/ps_service/ingestion/pipeline.py` | `ingest_regulatory_instrument()` — the primary-use-case entry point (fetch → register → persist → verify, one `bind_run_context()` run per call) | FetchRegulatoryInstrumentStructure, RegisterRegulatoryInstrumentVersion, PersistNativeStructuralGraph |
| `ps-service/src/ps_service/ingestion/models.py` | `RegulatoryInstrumentMetadata`, `StructuralNode`, `StructuralEdge`, `FetchedRegulatoryInstrumentStructure`, `ReachabilityCount`, `IngestResult` | — |
| `ps-service/src/ps_service/ingestion/errors.py` | `IngestionPersistenceError`, `IngestionConfigurationError` | — |
| `ps-service/src/ps_service/ingestion/graph_writer.py` | `build_native_writes` (pure: validates every element, then builds the RegulatoryInstrument, structural-node and `HAS`-edge primitives), `read_existing_nodes`, `build_native_group` (one group; drops an edge with a missing endpoint), `verify_structural_graph_reachable` (read only) | RegisterRegulatoryInstrumentVersion, PersistNativeStructuralGraph |
| `ps-service/src/ps_service/ingestion/graph_submission.py` | `GroupSubmitter` Protocol (the narrow gateway surface ingestion depends on), `submit_or_raise`, `require_caught_up`, `read_persisted_or_raise`, `stamp_legacy_edges_before_first_write`: map gateway failures to the caller's error type (`FalkorDB write failed: ...`). The Domain Mapper and the internal-seed adapter use them too | RegisterRegulatoryInstrumentVersion, PersistNativeStructuralGraph, IngestInternalRegulatoryInstrument |
| `ps-service/src/ps_service/ingestion/adapters/internal_seed/__init__.py` | Front door of the internal-seed adapter, re-exports its public entry points | — |
| `ps-service/src/ps_service/ingestion/adapters/internal_seed/persist.py` | `ingest_internal_regulatory_instrument`: validates references and cardinalities, mints canonical ids, reads both graphs for reconciliation, then submits the native group and the baseline group (upserts followed by retirements) through the gateway | IngestInternalRegulatoryInstrument |
| `ps-service/src/ps_service/ingestion/adapters/internal_seed/adapter.py` | `InternalSeedIngestionAdapter` — parses a customer-authored local-id JSON document | — |
| `ps-service/src/ps_service/ingestion/adapters/internal_seed/schema.py` | `validate_seed_document`: structural JSON Schema validation of the intake format, against `ps-service/src/ps_service/api/schemas/internal_regulation_intake_v1.schema.json` | — |
| `ps-service/src/ps_service/ingestion/adapters/internal_seed/models.py` | `InternalRegulationSeed`, `SeedNode`, `SeedEdge`, `SeedRef`: the internal-regulation intake format | — |
| `ps-service/src/ps_service/ingestion/adapters/internal_seed/errors.py` | `InternalSeedError` | — |
| `ps-service/src/ps_service/ingestion/adapters/internal_seed/reconcile.py` | `prepare_group` (caught-up check and read, writing nothing) and `retirement_primitives` (pure: the `DeleteEdge`/`DeleteNode` set for what the graph holds and the document no longer names) | IngestInternalRegulatoryInstrument |
| `ps-service/src/ps_service/ingestion/falkordb_client.py` | `connect`/`connect_from_config`, `check_connectivity`/`check_connectivity_from_config`, `select_graph`, `native_graph_name`, `GraphHandle` Protocol (read use only; ingestion writes through the gateway). Imports no driver: `connect` returns the gateway's `ReadOnlyDatabase`, so every read through it is `GRAPH.RO_QUERY`; the probe is `graph_gateway.connectivity` | CheckConnectivity (FalkorDB) |
| `ps-service/src/ps_service/ingestion/adapters/base.py` | `IngestionAdapter` Protocol | — |
| `ps-service/src/ps_service/ingestion/adapters/errors.py` | `CellarFetchError`, its subclass `CellarNotFoundError` (a 404), `CellarParseError` | — |
| `ps-service/src/ps_service/ingestion/adapters/cellar_eli/__init__.py` | Front door of the Cellar/ELI Adapter, re-exports `CellarEliAdapter` | — |
| `ps-service/src/ps_service/ingestion/adapters/cellar_eli/adapter.py` | `CellarEliAdapter` — the Cellar/ELI `IngestionAdapter` implementation. The identifier is a CELEX number. An ELI URI is not supported: no verified live HTTP path resolves one to Cellar content without a SPARQL-based resolution step, which is not built | FetchRegulatoryInstrumentStructure, FetchRegulatoryInstrumentMetadata |
| `ps-service/src/ps_service/ingestion/adapters/cellar_eli/fetch.py` | `fetch_xhtml` and `fetch_rdf` — live Cellar/ELI HTTP fetch by CELEX, injectable transport; `check_connectivity` — bare-domain reachability probe, independent of any CELEX identifier | FetchRegulatoryInstrumentStructure, FetchRegulatoryInstrumentMetadata, CheckConnectivity (Cellar/ELI) |
| `ps-service/src/ps_service/ingestion/adapters/cellar_eli/metadata.py` | `extract_metadata` — title from the XHTML, `instrument_type` from the CELEX type code (`R` or `L`; any other is refused), `effective_date` from the RDF metadata (entry into force or application for a regulation, transposition deadline for a directive) | — |
| `ps-service/src/ps_service/ingestion/adapters/cellar_eli/structure.py` | `parse_structure` — native ELI structural graph parsing | — |

## Actions

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| FetchRegulatoryInstrumentStructure | Fetch a regulation's document structure, verbatim text and metadata from Cellar/ELI by CELEX, via the Cellar/ELI Ingestion Adapter | No (internal call — the entry points enforce the `ComplianceOfficer` gate) | n/a | The CELEX identifier is known/selected | Structure held in memory, ready for `PersistNativeStructuralGraph`; no graph writes yet | None (two reads of Cellar/ELI, XHTML and RDF); records Cellar/ELI health | Cellar/ELI | Best-effort; no target set | Yes | `CellarFetchError` if Cellar/ELI is unreachable or answers with an error. `CellarNotFoundError` for a 404, which does not mark Cellar/ELI as unhealthy. `CellarParseError` if the document cannot be parsed. No partial state in any case |
| FetchRegulatoryInstrumentMetadata | Fetch a regulation's metadata by CELEX, without its structure; used by the [Regulatory Change Monitor](../regulatory-change-monitor/) before a re-ingest | No (internal call — the entry points enforce the `ComplianceOfficer` gate) | n/a | The CELEX identifier is known | Metadata held in memory | None (two reads of Cellar/ELI); records Cellar/ELI health | Cellar/ELI | Best-effort; no target set | Yes | As FetchRegulatoryInstrumentStructure |
| RegisterRegulatoryInstrumentVersion | Build the RegulatoryInstrument node from Cellar/ELI's metadata | No (internal call — the entry points enforce the `ComplianceOfficer` gate) | n/a | FetchRegulatoryInstrumentStructure succeeded | The node is the first entry of the native group, with `status: active`. It exists in the graph once PersistNativeStructuralGraph succeeds. `SUPERSEDED_BY` is not set here: the [Regulatory Change Monitor](../regulatory-change-monitor/) writes it | None until the group is submitted | None | < 2s | Yes (same id → no duplicate) | The run stops before anything is submitted if required metadata is missing or invalid (`CellarParseError`, or a validation error) or cannot be stored (`IngestionPersistenceError`); no partial node |
| PersistNativeStructuralGraph | Persist the fetched structure as native structural nodes (shape defined by the Cellar/ELI Adapter), linked to the RegulatoryInstrument node, then verify that every structural node is reachable | No (internal call — the entry points enforce the `ComplianceOfficer` gate) | n/a | RegisterRegulatoryInstrumentVersion succeeded; the gateway is running | Native structural graph exists in FalkorDB, anchored to the RegulatoryInstrument node; the elements keep their text and `citation_ref` | One native group is appended to the mutation log, then applied to FalkorDB by the Graph Write Gateway; each `HAS` edge carries an `identity` | Graph Write Gateway, FalkorDB | Not yet set — bounded by document size | Yes (structural nodes are keyed by source identifier + element id; re-persisting an unchanged document logs nothing) | `IngestionPersistenceError`. An invalid element is refused before anything is submitted. A gateway failure has the message `FalkorDB write failed: ...`. A node that cannot be reached fails the run after the group was applied |
| IngestInternalRegulatoryInstrument | Validate an internal document, mint the canonical ids of Role through Control, PracticeArea and RiskPath, and persist the submission to `{short}_native` and the minted content to `{short}_baseline` | No (internal call — the entry points enforce the `ComplianceOfficer` gate) | n/a | The document passed the intake schema; the gateway is running | Both graphs hold exactly the seed content of the document (see [Retirement on resubmission](#retirement-on-resubmission)) | Two groups are appended to the mutation log and applied, native first | Graph Write Gateway, FalkorDB | Not yet set — bounded by document size | Yes (an unchanged document logs nothing) | `InternalSeedError`. An invalid reference, cardinality or property is refused before any read or write. If the baseline group fails, the native group stays; a resubmission completes it |
| CheckConnectivity (FalkorDB) | Confirm FalkorDB is reachable — Process Harness's startup probe and its `/readyz` re-probe while FalkorDB reads unhealthy | No (internal call) | n/a | None | Records the outcome in Dependency Health | `list_graphs()` round-trip — no write | FalkorDB | Cheapest real round-trip available; no target set | Yes | Raises `FalkorDBConnectionError` on failure, wrapping the underlying cause |
| CheckConnectivity (Cellar/ELI) | Confirm the Cellar/ELI host is reachable — Process Harness's startup probe | No (internal call) | n/a | None | Records the outcome in Dependency Health | One HTTPS GET of the bare domain | Cellar/ELI | Bounded by the 30 s timeout; no target set | Yes | Raises `CellarFetchError` if the host does not answer. Any HTTP status, even a 404, counts as reachable |

Not only this probe feeds Dependency Health. The Graph Write Gateway records the outcome of every real call, and so do
Ingestion's own reads (`graph_writer.py`). A failure in the middle of a run therefore marks FalkorDB unhealthy at once, and a
later success marks it healthy again. While FalkorDB reads unhealthy, each `/readyz` poll also runs this probe, so FalkorDB
recovers without waiting for real traffic.

## Sequence: ingest a regulation (UC-1)

*Every action below may also emit a log entry to Logging; only the run-ID binding is diagrammed, to keep the flow focused on business data.*

```mermaid
sequenceDiagram
    participant Monitor as Regulatory Change Monitor
    participant Cellar as Cellar/ELI
    participant Ingestion
    participant Mapper as Domain Mapper
    participant LLM as LLM Interface
    participant Merge as Company Merge
    participant Gateway as Graph Write Gateway
    participant DB as FalkorDB
    participant Logging

    Monitor->>Ingestion: TriggerReingestion (or manual UC-1 selection)
    Ingestion->>Logging: BindRunContext(run_id)
    Ingestion->>Cellar: FetchRegulatoryInstrumentStructure (via Cellar/ELI Adapter)
    Cellar-->>Ingestion: structure + text + ELI citation
    Ingestion->>Gateway: SubmitGroup (RegulatoryInstrument + native structural graph, one group)
    Gateway->>DB: apply the logged group

    Mapper->>DB: read native structural graph (via Cellar/ELI Domain Mapping Adapter)
    DB-->>Mapper: native structural elements
    Mapper->>LLM: RouteCompletion (extract Role/Requirement)
    LLM-->>Mapper: extraction result + confidence
    Mapper->>Gateway: SubmitGroup (Roles and Requirements, per-regulation baseline graph)
    Gateway->>DB: apply the logged group
    Mapper->>DB: read Requirements by Role (baseline graph)
    DB-->>Mapper: Requirements
    Mapper->>LLM: RouteCompletion (derive Obligation/Capability)
    LLM-->>Mapper: match/mint result + confidence
    Mapper->>Gateway: SubmitGroup (Obligations and Capabilities, per-regulation baseline graph)
    Gateway->>DB: apply the logged group

    Merge->>DB: read per-regulation baseline graph
    DB-->>Merge: baseline graph
    Merge->>LLM: RouteEmbedding (semantic-match candidates)
    LLM-->>Merge: embedding vectors (similarity scored by Merge)
    Merge->>Gateway: SubmitGroup (MergeBaselineGraph + DedupeCanonicalNodes, one group per write step)
    Gateway->>DB: apply the logged groups
    Gateway-->>Merge: merge complete
```

*For the UC-4 (Regulatory Change Monitor) entry point, `TriggerReingestion` drives all four legs of this flow for the amended version and writes its `SUPERSEDED_BY` succession last, after Company Merge returns — see [Regulatory Change Monitor](../regulatory-change-monitor/).*

*A second ingestion of the same identifier converges on the nodes with the same canonical identity: the
`RegulatoryInstrument` version node, and any Capability whose name is reproduced verbatim. Full convergence is not
guaranteed. LLM extraction is not deterministic, so a Capability or Requirement can be reworded between runs. A Capability
that falls outside Company Merge's semantic-equivalence threshold is then minted as a new canonical node.*
