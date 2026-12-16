---
title: Company Merge
description: Merges the graph of one source into the company graph.
---

Company Merge copies the baseline graph of one instrument (`{short}_baseline`) into the company's single-tenant graph. On the way it resolves Capabilities that already exist there, so that two regulations asking for the same thing share one Capability. It runs as the `merge` stage of ingestion, and it submits every write to the [Graph Write Gateway](../graph-write-gateway/).

## Domain Concepts

Company Merge converges **Capability** only. The other nodes are treated as follows:

| Node | Treatment |
|---|---|
| Requirement, Obligation | Scoped to their source, so they are passed through as they are. See [Domain Mapper → Obligation](../domain-mapper/#obligation) for the Obligation identity and constraints |
| Role | Passed through and never merged automatically. It is compared with the other Roles of the same instrument, and a close pair is recorded as a near miss for a person to review |
| Policy, Standard, Control | Imported as drafts from internal sources and never converged |
| PracticeArea, RiskPath | Passed through with their classification edges |

The single-tenant graph also holds the `RegulatoryInstrument` nodes and the `DEFINES` and `EXPRESSES` edges that Domain Mapper attaches to Roles and Requirements. They must be there because an Obligation carries no source of its own: its provenance is only recoverable through `SATISFIED_BY` and then `EXPRESSES`. Query Engine and MCP Interface traverse the single-tenant graph, so those edges have to exist in it as well as in the baseline graph of the instrument.

### Capability

#### Constraints

| Constraint | Description |
|---|---|
| Canonical, regulation-independent identity | `cap_{slug}_{hash}` derived from `name` alone. The requiring Obligation is left out, so equivalent capabilities converge across obligations |

#### Attributes

| Attribute | Description | Type | Min | Max | Rules |
|---|---|---|---|---|---|
| `name` | Capability name | string | — | — | Required |
| `description` | Free-text description | string | — | — | Optional |
| `type` | e.g. `technical`, `organizational` | string | — | — | Optional. The merge does not carry it |
| `status` | `active` \| `deprecated` | enum | — | — | Optional; no status means active. The merge does not carry it. An absorbed Capability is deleted, so it has no status of its own |
| `confidence` | The extractor's certainty in reusing or minting the Capability | float | 0.0 | 1.0 | Required, always recorded |
| `embedding` | Cached embedding of `name` | vector | — | — | Optional; filled in by the merge when missing |
| `created_at` | When the node was minted | timestamp | — | — | Set by the merge; decides the survivor of a near-miss merge |

### Policy

The schema has further optional Policy attributes (scope, commitments, review cadence and others); see `ps-service/src/ps_service/domain_schema/definition.py`.

#### Constraints

| Constraint | Description |
|---|---|
| Content-derived identity, never converged | `pol_{slug}_{hash}` derived from the Policy's own `title` alone, so a governed Capability has no effect on it. Two Policies with the same title share one id: the second import finds the node present and leaves it untouched. A near-title Policy becomes a separate draft node. No embedding is compared for a Policy, so no near miss is recorded for one |

#### Attributes

| Attribute | Description | Type | Min | Max | Rules |
|---|---|---|---|---|---|
| `title` | Policy title | string | — | — | Required |
| `description` | Free-text description | string | — | — | Optional |
| `owner_id` | Owning policy manager/team | string | — | — | Optional |
| `owner_subject`, `owner_issuer` | The importing caller's verified identity, set on creation | string | — | — | Set by the draft import; required to import any governance content |
| `status` | `draft` \| `proposed` \| `approved` \| `deprecated` | enum | — | — | Required; the import always writes `draft`, whatever status the source carried |
| `version` | Version identifier | string | — | — | Optional; the import writes `1` when the source has none |
| `created_at` | When the node was imported | timestamp | — | — | Set by the draft import |

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python package) | None (calls LLM Interface) | Python 3.14 | `ps-service/src/ps_service/company_merge/` | `ps_service.company_merge` |

**Implementation Guidance:**

### Graph access

- `company_merge/falkordb_client.py` is a read-only client. Dedup, the baseline reader, the redirects, the pre-flight check and the pending-review reads all go through it.
- `graph_writer.py` and `pending_review.py` build gateway primitives and submit them through `graph_submission.submit_group`. The package contains no Cypher write and holds no other path to write to FalkorDB. `ps-service/tests/company_merge/test_no_graph_write_path.py` fails if one appears.
- `merge_baseline_graph` receives the gateway submitter, the names of the single-tenant and baseline graphs and the run's `audit_event_id` from its caller. The callers are the catalog run, the internal-seed route and the change-check re-ingest, including a resume or repair that starts at merge. The operator tool `tools/company-merge/run_live_merge.py` builds the same wiring itself.

### Groups and their order

- Groups: the merge stage submits one group per write step, in the order below. A `ResolvedCapability {id, resolves_to}` marker shares a group with the edges onto its target, so both are written or neither is.

| Order | Group | Graph |
|---|---|---|
| 1 | RegulatoryInstrument, Roles and Requirements, with the `DEFINES` and `EXPRESSES` edges | Single-tenant |
| 2 | Obligations | Single-tenant |
| 3 | Newly minted Capabilities | Single-tenant |
| 4 | The draft governance tree (internal sources only) | Single-tenant |
| 5 | PracticeArea and RiskPath nodes | Single-tenant |
| 6 | The rewired edges (`HAS`, `SATISFIED_BY`, `REQUIRES`, the classification edges and the like) and a `ResolvedCapability` marker for every Capability resolved onto an existing one by similarity | Single-tenant |
| 7 | Embeddings missing on existing Capabilities | Single-tenant |
| 8 | Embeddings of the incoming Capabilities | `{short}_baseline` |
| 9 | `PendingReview` nodes for Capability near misses, then for Role near misses, up to one group each | Single-tenant |

A group is atomic, so a failed group leaves nothing of its own behind. When a run fails after an earlier group committed, a re-run completes it and ends at the same graph digest as an uninterrupted run.

Every decision that depends on graph state is taken before submission, from one batched read per label. This is necessary because a gateway upsert merges its properties over an existing node. The rules are:

- **create-only:** a node whose id the graph already holds is left out, so its properties are not overwritten and nothing is logged for it. When one input repeats an id, the first occurrence wins.
- **set-if-null:** an embedding is submitted only for a node that exists and has none.
- **Refreshed on every run:** the `RegulatoryInstrument` node is the exception to create-only; its properties are merged over the existing ones. A repeated `DEFINES` or `EXPRESSES` edge takes the latest `source_ref`.
- **Missing endpoints:** an edge whose endpoint exists neither in the group nor in the graph is dropped. A classification edge (`COVERS`, `OWNS`, `MITIGATED_BY`, `VERIFIED_BY`) with a missing endpoint raises `CompanyMergePersistenceError` instead, before any edge of the group is written.
- **Generated values:** `created_at` and embeddings are fixed before submission and carried in the group, so a replay reproduces them.

Adding a regulation adds to the customer's graph. Apart from the instrument refresh above and filling in a missing embedding, it modifies nothing that is already there, and it deletes nothing.

### Convergence

A Capability is matched in two steps:

1. **Canonical identity.** The ids are equal.
2. **Semantic equivalence.** The cosine similarity of the two embeddings, computed through LLM Interface's `RouteEmbedding` action, is at or above the merge threshold.

On a confirmed match the existing node wins every disagreement, such as a different `confidence` or `description`. The incoming duplicate is dropped and its edges are rewired onto the existing node.

Only a Capability that existed before the run can be the target of a semantic match. A near-duplicate minted in the same run is recorded as a near miss, whatever its score.

Which kinds are compared, and how a close pair is decided, is stated once per kind by a `ReviewableKind` spec in `company_merge/reviewable_kinds.py`. Two kinds are registered:

| Kind | Compared with | Rule |
|---|---|---|
| Capability | Every Capability in the single-tenant graph and in the run (scope `global`) | `merge-above`: merged at or above the merge threshold |
| Role | The other Roles the same instrument `DEFINES`, in the single-tenant graph and in the run (scope `per-instrument`) | `review-only`: never merged automatically |

### Near misses

A near miss is a pair close enough for a person to look at, but not merged. An embedding is deterministic for a fixed model and input, but a threshold can still decide wrongly near its boundary. The pair is therefore recorded as a `PendingReview`, and both nodes are kept until someone resolves it. A near miss never blocks or aborts a run. A pair that already has an unresolved review is not recorded again.

| Setting | Meaning | Allowed | Helm chart value |
|---|---|---|---|
| `PS_COMPANYMERGE_CAPABILITY_MERGE_THRESHOLD` | Merge a Capability at or above this score | Above 0, up to 1 | 0.59 |
| `PS_COMPANYMERGE_CAPABILITY_REVIEW_THRESHOLD` | Record a Capability near miss at or above this score | 0 to 1, never above the merge threshold | 0.43 |
| `PS_COMPANYMERGE_ROLE_REVIEW_THRESHOLD` | Record a Role near miss at or above this score | 0 to 1 | 0.80 |

- A best score below the review threshold mints a new Capability and records no review, so the queue holds only pairs worth a look.
- The Capability floor of 0.43 sits below the lowest labelled true duplicate (0.4359) found by `tools/company-merge/company_merge_similarity_sweep.py`, so it hides no known duplicate. The Role floor is provisional until a live calibration run on the CRA.
- The code has no defaults. Ingestion and Restore share these settings, and both fail closed when one is unset.
- A stored review whose kind has no registered spec is refused by list, resolve, merge and export with HTTP 409 `review_kind_unsupported`, naming the kind. It is never skipped.

Restore records its near misses the same way, inside the restore's own graph group, so a refused or rolled-back restore leaves none.

### Resolving a near miss

A person resolves the review with `resolve-near-miss` (keep separate) or `merge-near-misses` (merge); the `ps-near-miss-review` skill guides them.

**Keep separate.** `keep-separate` submits one group that deletes the `PendingReview`. It runs under the audit event of the opening `near_miss.resolve` row (`record_opening_row_with_event_id`).

**Merge.** This component does not write the merge:

1. `read_review_merge_sides` reads the review and both candidate nodes, with their `created_at` and `status`. When either node is missing the review is stale: it raises `StalePendingReviewError`, and the review is refused before an approval exists.
2. `choose_survivor` picks the survivor. The older `created_at` wins, and a missing value wins over a present one. A tie, or both missing, goes to the incoming node. Roles carry no `created_at`, so the incoming Role always survives.
3. The Graph Cleanup `merge-near-misses` approval performs the merges. A Compliance Officer signs once for the batch, and the executor writes each merge. This needs the `ComplianceOfficer` grant.

| Kind | Marker left for the absorbed node | What moves to the survivor |
|---|---|---|
| Capability | `MergedCapability`, naming the survivor | Its `REQUIRES`, `COVERS` and `MITIGATED_BY` edges, and its `GOVERNED_BY` edge when the survivor has no governing Policy |
| Role | `MergedRole` | Its Obligations |

The absorbed node and the `PendingReview` are deleted in the same gateway group as the merge. The executor audits each merge with its own `capability.merge` or `role.merge` row, linked to the review id. See [Graph Cleanup](../graph-cleanup/) for the executor.

### Redirects

A marker in the single-tenant graph records that an id now stands for another node. `redirects.py` reads the markers before any dedup or write and follows each chain to its terminal node. The live merge and Restore's offline replay use the same code, so neither recreates a duplicate that was merged away.

- A Capability id that matches a `MergedCapability` marker (left by a cleanup merge) or a `ResolvedCapability` marker (a semantic resolution recorded by an earlier run) resolves to the terminal Capability. The incoming edges attach to it and no node is minted. The id is not embedded, scored or filed for review again, so a Capability added later cannot pull it elsewhere. A chain may mix both marker kinds. Each redirected id is logged with its terminal and the marker it was found under.
- An Obligation id that matches a `MergedObligation` marker is dropped from the incoming baseline. Its `HAS`, `SATISFIED_BY` and `REQUIRES` edges attach to the surviving Obligation.
- A Role id that matches a `MergedRole` marker is dropped the same way. Its `HAS` and `DEFINES` edges attach to the terminal Role, so the survivor bears the regenerated Obligations.

The re-homed `DEFINES` edge is dropped when the baseline or the live graph already has a `DEFINES` from the instrument to the terminal Role. Otherwise the absorbed Role's `source_ref` would overwrite the survivor's. The live graph is read for this only when a Role was redirected.

A broken redirect aborts the run before any write. A redirect is broken when it forms a cycle, ends at a node that does not exist, has a marker without a target, or when two markers hold the same id. No marker is ever part of a curated artifact.

### Draft governance

`governance_import.import_draft_governance` imports the Policy, Standard and Control nodes of an internal source. Restore calls the same function.

- Every node is written as `draft` with its authored properties. The source `status` is informational and is overridden.
- Each Policy is owned by the ingesting caller's verified `(sub, iss)`.
- The writes are create-only, so a re-ingest never changes a node that already exists, including one approved since.
- Governance content without an owner raises `GovernanceOwnerRequiredError` before any governance write. An external baseline skips the step.
- The merge result and the `succeeded` log entry of the merge carry the number of Policy, Standard and Control nodes imported and of statuses overridden.

### Embedding cache

A freshly computed Capability embedding is stored on both sides of the comparison, set-if-null: on the existing node in the single-tenant graph, and on the incoming node in its `{short}_baseline` graph. When Regulatory Change Monitor re-ingests an amended regulation with a mostly identical baseline, the merge reuses both and pays for no new `RouteEmbedding` call.

Role embeddings are not stored by the merge; [Export](../export/) fills them in. Obligations are not cached because an amended version mints them again with a new id.

### Failures

Write behaviour:

- **Error text.** A gateway refusal or a failed read surfaces as `CompanyMergePersistenceError`, with the text `FalkorDB write failed: <sanitized text>` or `FalkorDB query failed: ...`. The text never carries the host, port or gateway internals.
- **No gateway.** A merge without a gateway is answered 503 before any graph write. The gateway needs the PS state database, so the operator tool does too.
- **Unstorable values.** A node property the gateway cannot store (a reserved key, a non-finite number) raises `CompanyMergePersistenceError` before the group is submitted. This includes a PracticeArea or RiskPath row whose required property, such as `status`, is `None`.
- **Merge-only resume or repair.** A run that starts at merge (`stages_to_run == ("merge",)`) needs the gateway too. Without one it is answered 503 or fails with `GraphWriteUnavailableError`. It records one system-actor `ingestion_run.submit` row besides the sweep's own pair. An audit outage blocks it: the result is `reingest_failed`, the marker is untouched and the next sweep retries.
- **Keep separate without a gateway.** The resolve entrypoint first answers 404 for an unknown review. It then checks the gateway BEFORE the opening audit row is written, so the caller gets 503 `graph_write_unavailable` and no audit row exists.
- **Signing without a gateway.** The passkey sign route has no gateway pre-check. For a cleanup approval, a near-miss merge included, it returns the executor's sanitized error. An `applied` and then a `failed` audit row are written, and the approval is consumed.
- **A node deleted between the merge's reads and its write.** The gateway refuses the group because an endpoint is missing. During a near-miss merge this is a `GraphCleanupPersistenceError` (a `CompanyMergePersistenceError`): the executor returns its fixed write-failed outcome and records a `failed` row, and the loser stays active with the `PendingReview` intact.
- **Health.** The gateway marks FalkorDB unhealthy only when a transient fault outlasts its retries. It does not mark it for a permanent error.
- **Edge identity.** Every edge carries the gateway `identity` property. One full-edge `UNIDENTIFIED_EDGE_SCAN` per graph runs in each merge run and each resolution, and stamps edges that have none. Without it a re-run would add parallel edges; the cost of the scan is accepted.

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/company_merge/__init__.py` | Package front door, re-exports `merge_baseline_graph`, the one public action of this component | — |
| `ps-service/src/ps_service/company_merge/errors.py` | `CompanyMergeConfigurationError`, `CompanyMergePersistenceError`, `CompanyMergeValidationError`, `GovernanceOwnerRequiredError`, `UnknownReviewKindError`, `StalePendingReviewError` | — |
| `ps-service/src/ps_service/company_merge/capability_config.py` | `capability_thresholds`, `role_thresholds`: read the thresholds from config and raise `CompanyMergeConfigurationError` when one is unset or the review threshold is above the merge threshold | MergeBaselineGraph |
| `ps-service/src/ps_service/company_merge/models.py` | `BaselineNode`, `ProvenanceEdge`, `BareEdge`, `BaselineGraph`, `ExistingCanonicalNode`, `NearMissPair`, `CanonicalResolution` (carries the similarity of a semantic match), `SemanticMatchResult`, `DedupResult`, `GovernanceDraftCounts`, `MergeResult` (carries the new, matched and near-miss counts and the four governance counts), `PendingReviewRecord`, `ResolveOutcome`: plain frozen dataclasses | — |
| `ps-service/src/ps_service/company_merge/similarity.py` | `cosine_similarity` — pure function scoring an incoming node's embedding against a candidate's embedding | — |
| `ps-service/src/ps_service/company_merge/falkordb_client.py` | `connect`/`connect_from_config`, `check_connectivity`, `select_graph`, `GraphHandle` Protocol — a read-only client (every write goes through the gateway). Imports no driver: `connect` returns the gateway's `ReadOnlyDatabase`, so every read is `GRAPH.RO_QUERY` and a read of a missing graph key is empty | CheckConnectivity (FalkorDB) |
| `ps-service/src/ps_service/company_merge/graph_reader.py` | `read_baseline_graph` — reads a complete `{short}_baseline` graph (RegulatoryInstrument/Role/Requirement/Obligation/Capability and their edges, plus Policy/Standard/Control nodes of every `status` and their governance edges) back into a `BaselineGraph`, read-only | MergeBaselineGraph |
| `ps-service/src/ps_service/company_merge/graph_writer.py` | `persist_role_and_requirement_passthrough`, `persist_obligation_passthrough`, `persist_practice_area_and_risk_path_passthrough`, `persist_governance_drafts`, `persist_canonical_nodes`, `backfill_canonical_embeddings`, `persist_rewired_edges` — build gateway primitives (`build_*_primitives`, create-only or set-if-null decided from one batched read per label) and submit one group each for the single-tenant graph; `backfill_incoming_capability_embeddings` — submits onto the incoming `{short}_baseline` graph instead. `validate_classification_edge_endpoints`, `count_new_obligations` and `classification_write_counts` check and count what will be written. Issues no Cypher write | MergeBaselineGraph, DedupeCanonicalNodes |
| `ps-service/src/ps_service/company_merge/graph_submission.py` | `GraphWriteTarget` (submitter, graph name, audit event id), `submit_group` (stamps legacy edge identities once per target, then submits and fails closed), `read_rows` (read wrapper that records FalkorDB reachability), `edge_identity` | MergeBaselineGraph |
| `ps-service/src/ps_service/company_merge/generated_values.py` | `ValueSource`, `SYSTEM_VALUES` — the clock and uuid source for values generated at write time (`created_at`); fixed before submission so a replay reproduces them | MergeBaselineGraph |
| `ps-service/src/ps_service/company_merge/reviewable_kinds.py` | `ReviewableKind`, `ReviewThresholds` (merge and optional review floor), `CAPABILITY`, `ROLE`, `register_reviewable_kind`, `registered_reviewable_kinds`, `reviewable_kind`, `require_registered`, `require_thresholds` — the registry of node kinds that can raise a near miss; detection, review persistence and the export gate read it and name no label themselves | MergeBaselineGraph, ResolveNearMiss |
| `ps-service/src/ps_service/company_merge/pending_review.py` | `persist_pending_reviews`, `list_pending_reviews`, `get_pending_review`, `resolve_review`, `read_review_merge_sides`, `choose_survivor`, `read_unresolved_review_pairs`, `drop_already_reviewed` — near-miss `PendingReview` nodes, their `keep-separate` resolution (one delete group) and the read of a review's pair for a merge, which the Graph Cleanup `merge-near-misses` approval uses for its merges | MergeBaselineGraph, ResolveNearMiss |
| `ps-service/src/ps_service/company_merge/live_merge_approval.py` | `load_and_validate_approval`, `LiveMergeApprovalError`: approval gate for a live write into the real compliance graph, used only by `tools/company-merge/run_live_merge.py` | — |
| `ps-service/src/ps_service/company_merge/preconditions.py` | `check_obligation_has_edge_cardinality`, `ObligationHasEdgeViolation`: check that every Obligation in a graph has exactly one `HAS` edge. Only the operator tools `tools/company-merge/run_live_merge.py` and `tools/company-merge/check_baseline_preconditions.py` call it; `merge_baseline_graph` does not | — |
| `ps-service/src/ps_service/company_merge/governance_import.py` | `GovernanceImport`, `import_draft_governance` — the one draft-governance import, called by `merge_baseline_graph` (live internal ingest) and by Restore; writes the Policy/Standard/Control tree as `draft`, owned by the caller, create-only; raises `GovernanceOwnerRequiredError` before any write when the baseline carries governance content and no owner is supplied | MergeBaselineGraph |
| `ps-service/src/ps_service/company_merge/dedup.py` | `read_existing_canonical_index`, `resolve_exact_match`, `find_best_semantic_match`, `dedupe_canonical_nodes`, `resolve_capability_convergence_offline` (used by Restore) — exact-key and semantic-match convergence resolution driven by a `ReviewableKind` spec and a `ReviewThresholds` value (the merge passes the Capability and the Role spec) | DedupeCanonicalNodes |
| `ps-service/src/ps_service/company_merge/resolution_markers.py` | `build_resolution_marker_primitives`, `log_resolution_markers` — the `ResolvedCapability {id, resolves_to}` marker of each semantic Capability resolution, built for the rewired-edges group and logged once that group is applied; `capability_redirects`, `log_capability_redirects` — the Capability ids a marker redirected, each logged with its terminal; shared by the live merge and restore | MergeBaselineGraph |
| `ps-service/src/ps_service/company_merge/redirects.py` | `resolve_redirects` and its read/follow helpers — reads the `Merged<Kind>` markers of each mergeable kind and the `ResolvedCapability` markers, follows them to the terminal, and drops the redirected node from the incoming baseline before any dedup or write | MergeBaselineGraph |
| `ps-service/src/ps_service/company_merge/merge.py` | `merge_baseline_graph` — top-level orchestration wiring `graph_reader`, `redirects`, `dedup` (Capability and Role), `governance_import`, `pending_review` and `graph_writer` together | MergeBaselineGraph |

## Actions

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| MergeBaselineGraph | Read a regulation's baseline graph from its own graph and merge it into the company's single-tenant graph | No (internal call; the entry point that starts the run authenticates the caller) | n/a (checked at the entry point) | For `source_type: external`, `DeriveObligationsAndCapabilities` (Domain Mapper) completed. For `source_type: internal`, the `internal_ingestion` stage (Ingestion's internal-seed adapter) completed; `DeriveObligationsAndCapabilities` and `DeriveGovernanceArtifacts` never run on that path. A gateway and the merge and review thresholds are configured | All baseline nodes and edges exist in the company graph, including `RegulatoryInstrument`, its `DEFINES`/`EXPRESSES` edges, the classification nodes and the draft governance nodes. The properties of existing canonical nodes are untouched, apart from a missing embedding | Reads FalkorDB; writes only by submitting groups to the Graph Write Gateway | FalkorDB, Graph Write Gateway, LLM Interface (through DedupeCanonicalNodes) | Not yet set; bounded by the semantic-match latency of DedupeCanonicalNodes | Yes | A failed embedding call aborts the run with no partial write, because no similarity score exists. A near miss never aborts: both nodes are kept and a `PendingReview` is recorded for `resolve-near-miss` or `merge-near-misses`. A score under the review threshold records nothing. A failure after an earlier group committed is completed by a re-run |
| DedupeCanonicalNodes | Resolve Capability convergence: use an existing canonical node instead of adding a duplicate, matched by canonical identity or by semantic equivalence. Roles are compared per instrument and only raise near misses. Obligation is passed through and Policy is imported as a draft; neither is deduplicated | No (internal call) | n/a (checked at the entry point) | Runs as part of MergeBaselineGraph | No duplicate Capability for a confirmed match; incoming edges rewired to the canonical node; the canonical node's own properties unchanged | Calls LLM Interface's `RouteEmbedding` action for semantic-match candidates; the edge rewiring is submitted to the Graph Write Gateway | LLM Interface, FalkorDB (reads), Graph Write Gateway | Bounded by LLM latency for semantic-match calls; canonical-identity lookups are fast | Yes (an embedding is deterministic for a fixed model and input, so the same candidates against the same canonical set give the same outcome) | As MergeBaselineGraph: a failed embedding call aborts with no partial write, and a near miss is recorded, never silently merged or dropped |
