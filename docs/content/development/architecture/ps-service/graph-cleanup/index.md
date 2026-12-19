---
title: Graph Cleanup
description: Finds, merges, releases and unmerges duplicate nodes.
---

Graph Cleanup lets a Compliance Officer find duplicate Capabilities, Obligations and Roles in the `policy_system` graph, merge them, reverse a merge, split a Capability that was resolved automatically, and release a Capability from a draft Policy. Its functions sit behind MCP tools. No edit happens until the officer has signed a passkey approval for it.

## Domain Concepts

### Merge markers, merge case and merge snapshot

Graph Cleanup introduces no new regulatory concept. It edits existing Capability, Obligation and Role nodes and owns the behaviour that produces and reverses merges. The attributes are documented elsewhere:

- Capability, with its `status` enum and the `Merged*` markers: [Company Merge](../company-merge/) and [Domain model](../../../../reference/domain-model/#capability).
- Obligation and Role: [Domain Mapper](../domain-mapper/).

The table gives the rules. The longer ones are explained under [Merge rules](#merge-rules), [Split rules](#split-rules) and [Unmerge rules](#unmerge-rules).

#### Constraints

| Constraint | Description |
|---|---|
| Human decision, explicit grant | Every tool needs a real authenticated session; the local-test bypass never satisfies it. Every tool also needs an explicit `ComplianceOfficer` grant, with no hierarchy override (`SystemOwner`/`SystemAdmin` are denied). The one exception is `check-near-miss-merges`, which only the creator of the approval can use and which checks no grant |
| Edit only on a signed approval | Discovery and every preview are read-only. A merge, release, unmerge or split happens only after the Compliance Officer signs a passkey approval bound to the exact node pair (or node) and to the previewed graph state; a replayed, expired or mismatched approval changes nothing |
| Capability merge markers | The absorbed Capability is deleted and a `MergedCapability {id, merged_into}` marker names the survivor. Its `REQUIRES`, `COVERS` and `MITIGATED_BY` edges move to the survivor with no duplicate edges. Its `GOVERNED_BY` edge moves or is dropped according to the merge case, so a deleted Capability never holds a governing Policy. A `ResolvedCapability {id, resolves_to}` marker is not a merge marker: no merge or unmerge reads, writes or reverses it, and only a split deletes it. It therefore survives a merge or unmerge of its `resolves_to` target, and Company Merge follows the chain to wherever that target now ends |
| Split of an automatic resolution | `split-capability` makes a `ResolvedCapability` id X a Capability of its own again and deletes the marker. X gets every edge that some baseline holds with endpoint X; the terminal Capability A keeps its properties and its `GOVERNED_BY` edge, and X starts with no governing Policy. When A is governed, the split needs an explicit acknowledgment in addition to the passkey approval. The edit is audited as `capability.split`. A wrong split is reversed with `merge-capabilities` (X absorbed into A), not by an unmerge. See [Split rules](#split-rules) |
| Near-miss entry point | `merge-near-misses` creates one approval that binds every chosen merge, and each merge then runs through the executor of its kind. `unmerge-entities` recreates the Capability and its edges but does not recreate the review. See [Near-miss batches](#near-miss-batches) |
| Obligation merge deletes, within one Role | Both Obligations must be borne by the same single Role. The absorbed Obligation's `SATISFIED_BY` and `REQUIRES` edges union onto the survivor, which keeps its one `HAS` Role edge, and the absorbed Obligation is deleted. A `MergedObligation` marker holds the absorbed id and the survivor id, so a later ingest or restore attaches to the survivor. The marker is never counted as an Obligation |
| Role merge, within one instrument | Both Roles must be defined by the same RegulatoryInstrument, each by exactly one `DEFINES` edge. The absorbed Role may carry no edge other than `DEFINES` and `HAS`, and it alone must bear each of its Obligations; an Obligation that any other Role also bears (the survivor included) refuses the merge. The survivor then bears those Obligations, which keep their ids. The absorbed Role is deleted and a `MergedRole {id, merged_into}` marker names the survivor. See [Merge rules](#merge-rules) |
| Role merge and `review_id` | `merge-roles` takes an optional `review_id`. The review must be a Role review naming exactly the pair, in either order. It is signed into the approval, checked again when the approval is signed, and deleted in the same group as the merge. A Role review chosen in `merge-near-misses` is merged the same way, with the incoming Role as survivor and no acknowledgment |
| Role unmerge, with dependency refusal | `unmerge-entities` of a `role.merge` event recreates the absorbed Role and gives back exactly the Obligations that merge moved. It is refused while a later merge depends on the Role merge. See [Unmerge rules](#unmerge-rules) |
| Merge case | Case 1: neither Capability has a governing Policy. Case 2: exactly one does; the merge needs an explicit acknowledgment of the governance change in addition to the passkey approval, and without it no approval is created. Case 3: both are governed. With the same Policy no acknowledgment is needed; with different Policies the merge is rejected before any approval exists, naming both Policies and the release-governance step |
| Release only from a draft | Releasing a Capability removes its `GOVERNED_BY` edge only while the governing Policy is `draft`. A `proposed` Policy is rejected with a pointer to the owner's revert. An `approved` or `deprecated` Policy is rejected with a pointer to the Policy Lifecycle, where a fork carries the whole governed set and cannot drop one Capability. Two Capabilities governed by two different `approved` Policies therefore cannot be merged |
| Audit before edit, fail closed | The audit row is written first; if it cannot be written, the graph is not edited. It holds the actor, the action, both ids, the policy case, the acknowledgment, the approval id and a before/after snapshot sufficient to reverse the edit. The graph edit is one gateway group guarded by the graph's log position and the previewed state. A failed edit leaves the graph unchanged and adds a `failed` audit row under the same approval id, so an `applied` row followed by a `failed` row for one approval id means no edit occurred |
| Reversal from the snapshot | Unmerge recreates a deleted Capability or Obligation under its original id (its marker removed), restoring exactly the snapshot's edges. Edges added to the survivor since the merge stay and are listed. It is rejected, with an explanation and no approval, when restoring would conflict with the survivor's or a linked node's current state |
| Interrupted approvals reconcile | A signed approval with no recorded outcome is settled the next time its creator checks it, if it is more than five minutes past its expiry. This happens only once the graph has caught up to its log; until then the check defers and leaves the row untouched. An edit that is present in the graph is recorded as applied. An absent edit gets a `failed` audit row (`interrupted_no_effect`) and the outcome is set to an error with code `approval_interrupted` |
| Similarity is advisory | Candidate groups are suggestions. Capabilities are grouped when their names are equal ignoring case and punctuation, or when the cosine similarity of their cached embeddings reaches the threshold: the `min_similarity` parameter, else the configured `company_merge_capability_merge_threshold`, else 0.90. A Capability with no cached embedding is matched by name only. Obligations are grouped only within one Role, on equal normalised text or a word overlap (Jaccard) of at least 0.8, and each lists its Requirements' `source_ref`s |

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python package) | None (`redis.exceptions` for FalkorDB error translation) | Python 3.14 | `ps-service/src/ps_service/graph_cleanup/` | `ps_service.graph_cleanup` |

### Graphs it reads and writes

- Every action reads and writes the single-tenant `policy_system` FalkorDB graph that Company Merge merges into, through the component's own narrowed graph opener.
- The list of automatic Capability resolutions and the split also read the `{short}_baseline` graphs, read only, through a second narrowed opener. It opens only graph names the server lists, so a read never creates a graph. A baseline's instrument id is read from the baseline's own `RegulatoryInstrument` node, not derived from the graph name.
- Both openers are approved mock boundaries for tests.

### Access, audit and approvals

The component reuses shared machinery and has no gating, audit or approval mechanism of its own:

- `ps_service.authz` gates on `ComplianceOfficer`. The tools use the request gate. The check at signing time uses `check_role`, which writes no `access.gate` row.
- The shared Audit component records every `capability.*`, `obligation.*` and `role.*` event.
- Passkey Signing holds the approvals and runs the signed edit. Graph Cleanup registers its executors and effect verifiers there at import.

There are no REST routes. The tools are reached only over MCP, and the passkey ceremony pages are Passkey Signing's routes.

- Registered audit actions: `capability.merge`, `obligation.merge`, `role.merge`, `capability.release_governance`, `capability.unmerge`, `obligation.unmerge`, `role.unmerge`, `capability.split`, with resource types `capability`, `obligation` and `role`.
- `resource_id` is the absorbed or affected node id, and every `details` payload carries the `approval_id`. The `list-audit-events` tool returns these rows like any other registered action.

### Merge rules

A Role merge leaves the survivor's own `DEFINES` edge and its `source_ref` untouched and removes the absorbed Role's `DEFINES` edge. A `MergedRole` marker is never counted as a Role. The preview lists the pairs of a moving and a surviving Obligation whose text is identical or near-identical (`duplicate_obligation_pairs`, the same rule as `find-duplicate-obligations`), because the merge puts them under one Role.

- Company Merge keeps its add/merge-only contract: the only thing it does for cleanup is follow the `Merged<Kind>` markers, in the same way as the `ResolvedCapability` markers it writes itself (see [Company Merge](../company-merge/)). After a split has deleted such a marker, Company Merge finds the minted Capability by identical id.
- A chain of markers is followed to its terminal survivor, so a merge never rewrites an earlier marker.
- The near-miss merge treats a review naming an absorbed node as stale.

### Near-miss batches

The approval of `merge-near-misses` has `tool_name` `merge-near-misses`. Per review it holds the review id, the survivor, the absorbed node, the state digest and the acknowledgment.

When it is signed, `near_miss_batch_execution.py` turns each item into the argument set of the `merge-capabilities` or `merge-roles` approval it stands for and runs it through that kind's executor. The executor also checks that the review still exists and still names the pair, deletes it in the merge group, and links the `capability.merge` or `role.merge` row and the status check to it (`review_id`, `winner_id`, `loser_id`).

The merges run one after another. An unexpected failure of one is recorded as a `failed` entry and a best-effort `failed` audit row for its absorbed node, and the others still run. The batch outcome (`merged` or `failed` per review) is stored on the approval.

### Split rules

X is the id held by the `ResolvedCapability` marker. A is the Capability its marker chain ends at.

- X takes its name, confidence, description and cached embedding from the first `{short}_baseline` graph, by graph name, whose X carries an embedding, else from the first that holds X.
- The edges are decided per edge type (`REQUIRES`, `COVERS`, `MITIGATED_BY`). Every existing source that some baseline holds with endpoint X gets an edge on X. A baseline Obligation follows its `MergedObligation` chain first.
- The edge of such a source on A is deleted, unless some baseline holds it with endpoint A or with another id whose marker chain ends at A. Every other edge of A stays as it is.
- The marker is deleted in the same group.
- A split is executed only while the marker, its chain, A, A's Policy, the edge sets and the source baseline still match the state digest of the preview.

### Unmerge rules

An unmerge recreates a deleted Capability or Obligation under its original id, removes its marker and restores exactly the snapshot's edges. Edges the survivor gained after the merge stay and are listed.

For a Role, the absorbed Role returns with its original properties and `DEFINES` `source_ref`, and the Obligations that merge moved leave the survivor. Obligations the survivor gained after the merge stay on it and are counted in the preview (`survivor_obligations_added_since_merge`).

A Role unmerge is refused while a later applied merge depends on the Role merge: an `obligation.merge` of a moved Obligation (as survivor or absorbed), or a `role.merge` that absorbed the survivor. The refusal names the audit event id and approval id of the newest standing dependent. A dependent that failed or was itself reversed does not block.

The audit trail is the only source for a dependent. A change made outside it is caught by the live checks, which refuse with a stale-state error: the survivor and the instrument must exist, and every moved Obligation must exist and be borne by the survivor alone.

### Order of a signed edit

Every graph write is submitted to the [Graph Write Gateway](../graph-write-gateway/) as one gateway group. The component holds no other path to write to FalkorDB, and its FalkorDB handle is used for reads only. `ps-service/tests/graph_cleanup/test_no_graph_write_path.py` fails if a write clause reaches a query, or if the removed direct-write module or one of its statements reappears.

1. Check that the actor still holds `ComplianceOfficer`. An unavailable role store denies.
2. Read the graph again, validate the edit again and compare the state digest with the signed one. With a `review_id`, also check that the review still names the pair.
3. Record the `applied` audit row with `record_standalone_with_event_id`, so that its event id is the audit link of the group.
4. Require that the graph has caught up to its log (`is_caught_up`), then read the log position P0.
5. Evaluate the guard (the previewed counts, statuses and policy ids) in Python on a fresh read.
6. Stamp legacy edges with an `identity`.
7. Submit the group with `ExpectedPosition(P0 + stamp groups)`.

The group is a list of primitives. The group builders are pure functions, and unit tests check their exact primitive sequence.

| Edit | What its one group does |
|---|---|
| Capability merge | Upserts the moved edges onto the survivor and deletes them from the absorbed node, moves or drops `GOVERNED_BY` per merge case, deletes the absorbed node with its edges and creates the `MergedCapability` marker |
| Obligation merge | Unions the edges onto the survivor and deletes the absorbed node, which creates the `MergedObligation` marker |
| Role merge | Upserts each moved `HAS` edge onto the survivor by edge identity, so a re-ingest collapses onto it; creates the `MergedRole` marker; deletes the absorbed Role with its `DEFINES` and old `HAS` edges; deletes the `PendingReview` last when it resolves a review |
| Release | Deletes one `GOVERNED_BY` edge |
| Unmerge | Reverses the snapshot: recreates the Capability, Obligation or Role by id (an upsert, so a replay is idempotent) and deletes its marker last. A Role also gets back its `DEFINES` edge with its `source_ref` and its moved `HAS` edges, which leave the survivor |
| Split | Mints X, gives it its edges, deletes the moved edges from A and deletes the `ResolvedCapability` marker |

### Failures

- A refusal in steps 1 and 2 changes nothing. It records a `failed` audit row for a Capability merge, a Role merge, a split and a Role unmerge. For an Obligation merge, a release and an unmerge of a Capability or Obligation it is only logged.
- A group that is committed but not yet applied (`committed_apply_pending`) counts as success. The audit row stays `applied`, no `failed` row is written, and the graph catches up from its log.
- A gateway refusal, or an unreachable log or state database, records the `failed` row with the same approval id and returns the generic write-failed error.
- A guard miss or a position refusal also records the `failed` row and returns the stale-state error.
- Error messages returned to a caller never carry internal detail about the graph, gateway, driver or store. The real cause is logged on the server only.

### Edge cases of the writes

Write behaviour:

1. The edges the cleanup writes carry the gateway `identity` property.
2. The position precondition is coarse: the guard also fails when an unrelated write lands in the graph between the guard read and the submit. The edit is then reported as stale and can be previewed again.
3. A group committed but not yet applied is success.
4. While the graph is behind its log, the reconciler of interrupted approvals defers: the check returns the row with no outcome and logs `reconcile_cleanup_approval` with `outcome="deferred"`. It therefore never records `interrupted_no_effect` for an edit that is committed but not applied.
5. A cleanup edit needs the gateway. A signed approval that is executed without a gateway makes no edit: the audit row is `applied` followed by a `failed` row, and the caller gets the write-failed message. The preview, discovery and read-only tools still work.
6. A guard miss or a read failure adds nothing to the mutation log, not even a stamp. A refused position comes after the legacy-edge stamp, so a stamp group may already be logged under the `applied` row's audit id. It changes no data, and the cleanup group itself is never logged.
7. Two parallel identity-less duplicate edges collapse to one identified edge in the group. On unmerge, a survivor edge that was unioned from an absorbed one cannot be attributed.
8. A value the gateway cannot store (a reserved key, an empty list, a non-finite number) is refused with the persistence error before anything is written.

### Design decisions

- **Curated content and restore:** restore allow-lists exclude every `Merged*` label and the `ResolvedCapability` label, and reject a Capability with a `status` outside the schema enum. The export serializer leaves any merge marker and any `ResolvedCapability` marker out of the artifact. The CRA, DORA and AI Act curated artifacts are not re-curated after cleanup, because durability comes from the redirect applied at restore and ingest time.
- **Releasing from an approved Policy:** not offered here; the error points at the Policy Lifecycle. Dropping a single Capability from a fork draft is not built.
- **Candidate similarity:** name matching and cached-embedding cosine for Capabilities, normalised text and word overlap for Obligations. Only Company Merge's pure cosine function is shared. Its semantic matcher compares incoming with existing nodes, calls the LLM and carries near-miss semantics, which do not fit a read-only pairwise sweep.
- **Two stores, no shared transaction:** FalkorDB (graph) and Postgres (audit) cannot commit together. Hence the audit row before the edit, the compensating `failed` row, and the later reconciliation of an orphaned `applied` row.
- **Readers need no merge filter:** an absorbed Capability is deleted, so Company Merge dedup (live and offline), the near-miss merge, Policy Lifecycle claims and every raw `run-cypher` query see only live Capabilities. Query Engine does not rewrite caller Cypher. The `Merged*` markers and the `ResolvedCapability` marker are described in the domain concepts and on [Clean up duplicates](../../../../use/duplicates/#query-the-graph-directly).

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/graph_cleanup/__init__.py` | Package front door | — |
| `ps-service/src/ps_service/graph_cleanup/models.py` | Result, preview, plan and snapshot models (`extra="forbid"`) | — |
| `ps-service/src/ps_service/graph_cleanup/errors.py` | `GraphCleanupValidationError`, `GraphCleanupPersistenceError`, `GraphCleanupStaleStateError`, `GraphCleanupAcknowledgmentRequiredError`, `GraphCleanupSplitAcknowledgmentRequiredError` | — |
| `ps-service/src/ps_service/graph_cleanup/capability_status.py` | `active_capability_status`: the active value of the Capability `status` enum, read from the domain schema | — |
| `ps-service/src/ps_service/graph_cleanup/discovery.py` | Pure grouping of similar Capabilities and duplicate Obligations; merge-case classification | — |
| `ps-service/src/ps_service/graph_cleanup/merge_planner.py`, `obligation_planner.py`, `role_planner.py`, `release_planner.py`, `unmerge_planner.py`, `role_unmerge_planner.py`, `split_planner.py` | Pure validation, preview, guard counts, before/after snapshot and state digest for each kind of edit | — |
| `ps-service/src/ps_service/graph_cleanup/state_digest.py` | The canonical sha256 digest of a previewed state that a split approval is bound to | — |
| `ps-service/src/ps_service/graph_cleanup/unmerge_locator.py`, `unmerge.py`, `role_dependency_locator.py` | Locate the newest effective merge of an id from the audit trail and plan its reversal; find a later merge that depends on a Role merge | — |
| `ps-service/src/ps_service/graph_cleanup/graph_reader.py` | Read-only FalkorDB reads for discovery, previews, redirect state and effect verification, including the `ResolvedCapability` markers followed to their terminal Capability | — |
| `ps-service/src/ps_service/graph_cleanup/baseline_reader.py` | Read-only reads of one `{short}_baseline` graph: the Capability nodes it holds by id, the incoming `REQUIRES`, `COVERS` and `MITIGATED_BY` edges into those ids, and its `RegulatoryInstrument` ids | ListCapabilityResolutions, SplitCapability |
| `ps-service/src/ps_service/graph_cleanup/signing_refusals.py` | `record_signer_refusal`, registered as the signing-refusal recorder of every cleanup tool and `merge-near-misses`: records the `failed` row of the approval's own action (one per merge of a batch) with the verified signer as actor and `reason_code` `signer_not_bound_actor` | — |
| `ps-service/src/ps_service/graph_cleanup/split_reader.py` | Reads the state a split is planned from: the marker and its chain, the terminal Capability with its Policy and incoming edges, and what every `{short}_baseline` graph holds for X and for A's ids; shared by the preview, the executor's re-plan and the write step's guard | SplitCapability |
| `ps-service/src/ps_service/graph_cleanup/group_builders.py` | Per edit kind: the guard evaluated in Python, the pure `build_*_group` primitive builder and the `write_*` function that reads P0, checks the guard and submits; no Cypher write text | (write half of the edit actions) |
| `ps-service/src/ps_service/graph_cleanup/graph_submission.py` | `CleanupSubmitter` (the gateway narrowed to what this component needs), `GraphWriteTarget`, `submit_cleanup_group` (stamps legacy edge identities once per target, submits, maps every gateway failure to `GraphCleanupPersistenceError` or `GraphCleanupStaleStateError`), `read_log_position`, `ensure_stamped`, `require_caught_up`, `edge_identity` | (all write actions) |
| `ps-service/src/ps_service/graph_cleanup/service.py` | Discovery, previews, approval creation and `check_cleanup_approval` (with reconciliation) — every public action this component exposes | FindCapabilityMergeCandidates, FindDuplicateObligations, ListCapabilityResolutions, MergeCapabilities, MergeObligations, MergeRoles, ReleaseCapabilityGovernance, SplitCapability, Unmerge, CheckCleanupApproval |
| `ps-service/src/ps_service/graph_cleanup/near_miss_batch.py`, `near_miss_batch_models.py`, `near_miss_batch_execution.py` | `create_near_miss_merge_batch` (resolves each chosen review to its sides, picks the survivor, builds the per-kind preview and creates the one approval), the batch models and refusals, and the approval executor that runs each signed item through its kind's cleanup executor; no merge logic and no Cypher of their own | MergeNearMisses (create and execution halves) |
| `ps-service/src/ps_service/graph_cleanup/near_miss_batch_status.py` | `check_near_miss_merge_batch`: the creator's status read of a batch, with the `unsettled` state and the settlement of an interrupted signing against the graph and the audit trail | CheckNearMissMerges |
| `ps-service/src/ps_service/graph_cleanup/executors.py` | The approval executors (role re-check, state re-validation, audit, write) and effect verifiers registered with Passkey Signing | (execution half of the edit actions above) |
| `ps-service/src/ps_service/graph_cleanup/audit_actions.py` | Typed `details` models for the eight audit actions, registered with the shared Audit component | — |
| `ps-service/src/ps_service/graph_cleanup/dependencies.py` | Narrowed dependency bundle: single-tenant graph opener and baseline-graph opener (reads only), audit store, access-role store and Graph Write Gateway factories | — |
| `ps-skills/ps-plugin/skills/ps-graph-cleanup/SKILL.md` | The client skill that walks a Compliance Officer through discovery, preview, confirmation, passkey and result | — |

## Actions

`MergeNearMisses` and `CheckNearMissMerges` are described with the other tools under [MCP Interface](../mcp-interface/#actions).

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| FindCapabilityMergeCandidates | Accept an MCP `find-capability-merge-candidates` tool call; return groups of similar active Capabilities | Yes — verified `(sub, iss)` on a real session; the local-test bypass is refused, not skipped | Yes — explicit `ComplianceOfficer` (no hierarchy override); a store outage denies | Optional `min_similarity`, greater than 0.5 and at most 1.0 | Groups of at least two active Capabilities, each member with id, name, obligation count and governing Policy (id, title, status) or none, plus the group's matching basis and merge case 1/2/3 and whether its Policies differ; `deprecated` Capabilities are excluded | None — read-only | FalkorDB, Authorization | Bounded by one graph read and an in-memory pairwise comparison | Yes | Named `error[<code>]:` strings for a missing session, missing grant, unavailable authorization store, unreachable graph |
| FindDuplicateObligations | Accept an MCP `find-duplicate-obligations` tool call; return groups of Obligations under one Role with identical or near-identical text | Same as FindCapabilityMergeCandidates | Same | Optional `role_id` limits the sweep to one Role | Groups of at least two Obligations that share a Role, each member listing its Requirements' `source_ref`s; Obligations of different Roles are never grouped | None — read-only | FalkorDB, Authorization | Bounded by one graph read | Yes | Same as FindCapabilityMergeCandidates |
| ListCapabilityResolutions | Accept an MCP `list-capability-resolutions` tool call; return every automatic Capability resolution Company Merge recorded | Same as FindCapabilityMergeCandidates | Same | None | One entry per `ResolvedCapability` X, sorted by X's id: X's id and name (from a `{short}_baseline` graph that holds X: the first by graph name whose X carries an embedding, else the first; none when no baseline holds X), the terminal Capability A of X's marker chain with its id, name and governing Policy (id, title, status) or none, the id the marker itself names, the cosine similarity of X's cached embedding in that baseline and A's cached embedding (none when either is missing or the pair cannot be scored), the instrument ids of every baseline holding X, and the number of Obligations relying on X: the distinct existing Obligations some baseline links to X by `REQUIRES`, after following `MergedObligation` markers | None — read-only; no embedding is fetched or computed | FalkorDB, Authorization | Bounded by one marker read per marker label, two graph reads for the terminals, three reads per baseline graph and two graph reads for the relying Obligations | Yes | Same as FindCapabilityMergeCandidates, plus a named `error[<code>]:` that refuses the whole list when a marker chain is corrupt (a cycle, an id held by two markers, a marker without a target, a terminal that is not a Capability) |
| MergeCapabilities | Accept an MCP `merge-capabilities` tool call (survivor, absorbed, optional governance acknowledgment); preview the merge and create a signed-approval request bound to the pair and state | Same as FindCapabilityMergeCandidates | Same | Both ids name distinct, existing, active Capabilities; a Capability pair governed by two different Policies is blocked; case 2 needs the acknowledgment flag for an approval to be created | Returns the preview (edges to move per class, duplicate edges collapsed, obligations affected, policy case, governance change with the Policy's id/title/status and the governed set before and after) plus the approval id, link and expiry; on a signed approval the executor applies the merge as one gateway group: edges moved, absorbed Capability deleted behind a `MergedCapability` marker, one `capability.merge` audit row | The preview writes one `pending_approvals` row (`ps_signing`); the signed execution writes one audit row, then submits one gateway group (the mutation log and, once applied, FalkorDB) | FalkorDB, Graph Write Gateway, Authorization, Passkey Signing, Audit | Preview bounded by a fixed number of graph queries (four for a Capability merge); approval valid 15 minutes | No (each preview mints a new approval; a signed approval executes at most once) | Same, plus named validation errors that create no approval; a stale state, a revoked grant, an unwritable audit row, or a failed write is stored as a generic safe outcome error and changes nothing; which refusals also record a `failed` audit row is listed under [Failures](#failures) |
| MergeObligations | Accept an MCP `merge-obligations` tool call (survivor, absorbed); preview and create a signed-approval request | Same | Same | Both ids name distinct, existing Obligations borne by the same single Role | Preview (Role, requirement and capability edges that union onto the survivor, duplicate edges collapsed, the absorbed side's `source_ref`s) plus approval details; on a signed approval: edges unioned, absorbed Obligation deleted, `MergedObligation` marker created by the same gateway group, one `obligation.merge` audit row holding the full snapshot | As MergeCapabilities | FalkorDB, Graph Write Gateway, Authorization, Passkey Signing, Audit | As MergeCapabilities | No | As MergeCapabilities; a pair across two Roles is rejected and creates no approval |
| MergeRoles | Accept an MCP `merge-roles` tool call (survivor, absorbed, optional `review_id`); preview and create a signed-approval request | Same | Same | Both ids name distinct, existing Roles defined by the same RegulatoryInstrument; a `MergedRole` marker id is not a Role; when `review_id` is given it names a Role review of exactly this pair | Preview (survivor and absorbed id and name, defining instrument id, the Obligation ids that move, `duplicate_obligation_pairs`, state digest) plus approval details; on a signed approval, after the actor still holds `ComplianceOfficer` and the state digest still matches, one `role.merge` audit row is written first and then one gateway group moves the Obligations, creates the `MergedRole` marker and deletes the absorbed Role | As MergeCapabilities | FalkorDB, Graph Write Gateway, Authorization, Passkey Signing, Audit | As MergeCapabilities | No | A pair that cannot merge (same id, not a Role, a marker, different instruments, an unexpected edge, a third bearer) or a review that does not fit is rejected before any approval exists; a stale state, a revoked grant, a guard miss, an unwritable audit row or a failed write records a `failed` `role.merge` row where the audit row can be written, stores a generic safe outcome error and leaves the graph unchanged |
| ReleaseCapabilityGovernance | Accept an MCP `release-capability-governance` tool call (capability id); preview and create a signed-approval request | Same | Same | The Capability exists, is active, and is governed by a `draft` Policy | Preview (Capability, Policy id/title/status, the Policy's governed set before and after) plus approval details; on a signed approval one gateway group removes the `GOVERNED_BY` edge and one `capability.release_governance` audit row is written | As MergeCapabilities | FalkorDB, Graph Write Gateway, Authorization, Passkey Signing, Audit | As MergeCapabilities | No | A Policy that is not a draft is rejected before any approval exists, with the pointer described in the constraints; otherwise as MergeCapabilities |
| Unmerge | Accept an MCP `unmerge-entities` tool call (the absorbed id); preview the reversal from the merge's audit snapshot and create a signed-approval request | Same | Same | An effective merge of that id exists in the audit trail (an `applied` row not followed by a `failed` row for the same approval) and no conflict applies to the survivor or linked nodes | Preview (kind, survivor, edges to restore, edges added to the survivor since, for an Obligation the survivor edges that may originate from the merge, for a Role the Obligations to restore and `survivor_obligations_added_since_merge`); on a signed approval one gateway group restores: the Capability, Obligation or Role recreated under its original id with its marker removed, exactly the snapshot's edges restored, one `capability.unmerge`, `obligation.unmerge` or `role.unmerge` audit row | As MergeCapabilities | FalkorDB, Graph Write Gateway, Authorization, Passkey Signing, Audit | As MergeCapabilities | No | Named conflict, dependent-merge and not-found errors that create no approval and force nothing (a Role merge that a later merge depends on is refused naming that merge's audit event); a refusal at signing of a Role unmerge records a `failed` `role.unmerge` row; otherwise as MergeCapabilities |
| SplitCapability | Accept an MCP `split-capability` tool call (X's id, optional governance acknowledgment); preview splitting an automatically resolved Capability X back out of its terminal Capability A and create a signed-approval request bound to X, A and the previewed state | Same as FindCapabilityMergeCandidates | Same | X is held by a `ResolvedCapability` marker, is neither a `Capability` nor a `MergedCapability`, its marker chain is intact and ends on an existing Capability A, and some `{short}_baseline` graph holds X; when A has a governing Policy the acknowledgment flag is needed for an approval to be created | Returns the preview: X's id and name from the source baseline (the first holding baseline by graph name whose X carries an embedding, else the first), A's id and name, the id the marker names, the source baseline and its instrument ids, and per edge type (`REQUIRES`, `COVERS`, `MITIGATED_BY`), by source id, the edges that move from A to X (`moves`: some baseline holds them with X and none with A), are kept on A and added on X (`shared`: baselines hold them with both), are added on X only (`added`: no edge on A) and stay on A only (`stays`: no baseline holds them with X); A's governing Policy (id, title, status) with the acknowledgment text, or none; the number of Obligations moving; the number of baseline sources skipped because the policy graph has no such node; and the state digest. The approval binds X, A, the acknowledgment flag and that state digest. When A is governed and no acknowledgment is given it returns the preview with `acknowledgment_required` and a message and creates no approval. On a signed approval one `capability.split` audit row (actor, X, A, the moved, shared and added edges, the Policy, the acknowledgment, the approval id and a before/after snapshot) is written, then one gateway group mints X, gives it its edges, deletes the moved edges from A and deletes the marker; the outcome is `{x_id, a_id, split: true}` | The preview writes one `pending_approvals` row (`ps_signing`) and nothing to the graph; the signed approval writes the audit row, then the gateway group | FalkorDB, Graph Write Gateway, Authorization, Passkey Signing, Audit | Preview bounded by the marker reads, three graph reads for A, two reads per baseline graph plus one per edge type, and at most two graph reads per edge type for the baseline sources; approval valid 15 minutes | No (each preview creates a new approval) | Named `error[<code>]:` strings that create no approval for an id with no `ResolvedCapability`, an id that already exists as a Capability, an id merged by a cleanup merge, a corrupt marker chain or a chain ending on no Capability, a Capability with more than one governing Policy, and an id no baseline holds; otherwise as MergeCapabilities |
| CheckCleanupApproval | Accept an MCP `check-cleanup-approval` tool call; report the live status and outcome of the caller's own cleanup approval, reconciling an interrupted one | Same | Same; the caller must be the approval's own actor | None | Returns `pending`/`expired`/`signed` plus, once signed, the outcome (`merged`, `released`, `unmerged`, `split`, `reconciled`, or an `error` object `{"code", "message"}`); returns nothing distinguishable from "not found" for another actor's or a non-cleanup approval (a `merge-near-misses` approval is checked with `check-near-miss-merges`) | May append one `failed` audit row (`interrupted_no_effect`) and set the outcome while settling an interrupted approval; defers (no write, outcome left empty) while the graph is behind its log | Passkey Signing, FalkorDB, Graph Write Gateway, Audit | Bounded by one approval read, plus one graph read and one audit write when reconciling | Yes (reconciliation is itself idempotent) | A store failure during reconciliation leaves the approval unsettled and returns a retry message |
