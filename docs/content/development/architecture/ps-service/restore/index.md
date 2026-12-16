---
title: Restore
description: Loads a curated artifact into a deployment.
---

Restore loads a curated artifact, written by [Export](../export/), into a deployment. It replaces the native and baseline graphs of the instrument and merges the baseline into the single-tenant graph. All of it becomes visible at once or not at all, and no LLM provider is needed.

## Domain Concepts

None. Restore writes into the baseline, native and single-tenant graphs that Domain Mapper and Company Merge define.

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python package) | None (no LLM Interface call) | Python 3.14 | `ps-service/src/ps_service/restore/` | `ps_service.restore` |

**Implementation Guidance:**

This page calls the three graphs of a restore `{short}_native`, `{short}_baseline` and `policy_system`. The last is the single-tenant graph; its name is `PS_FALKORDB_GRAPH` (default `policy_system`). Each graph is one leg of the restore.

### Entry points

| Entry point | Where the artifact comes from |
|---|---|
| `POST /restorations` | The caller uploads it |
| `POST /restorations/from-catalog` | PS Service fetches it from the curated-content source, given an `instrument_id` (see [Curated Source](../curated-source/)) |
| MCP tool `restore-instrument` | The same fetch, run in-process. The `ps-restore-instrument` skill uses this tool |

All three require the `ComplianceOfficer` access role; the MCP tool skips the check under the local-test bypass. `ps-cli` has no restore command. PS Service does all the FalkorDB work, so no caller needs a FalkorDB or Redis client.

### Order of a run

1. Write the opening `instrument.restore` audit row. When it cannot be written, the restore stops. For a catalog restore the artifact is fetched before this step.
2. Check that the near-miss thresholds are configured.
3. Verify the SHA-256 checksum of each blob, then check that `schema_version` equals `ps_service.domain_mapper.DOMAIN_SCHEMA_VERSION`. A mismatch on either refuses the artifact with 422. There is no migration and no warn-only mode.
4. Parse the artifact and check its content (below).
5. Check that a verified caller is known when the artifact carries Policy content.
6. Build the native and baseline legs.
7. Resolve the gateway. Without one the answer is 503. An invalid artifact is therefore a 422 even when the gateway is down.
8. Build the `policy_system` leg and submit all legs as one group, with up to 3 attempts.

No graph is read or written before step 7.

### Artifact checks

An artifact is untrusted content once it has left this project's own export tooling, for example when it is read from a git repository or uploaded.

- Its labels and relationship types must be on the allow-lists in `schema_allowlist.py`. They would otherwise reach a Cypher text.
- A `Capability` whose `status` is outside the schema enum (`active`, `deprecated` or absent) is rejected.
- The manifest's `instrument_id` must match a `RegulatoryInstrument` in the baseline.
- A repeated node id keeps its last occurrence, repeated edges fold into one, and an edge with an absent endpoint is dropped.
- The identity of each edge is computed from its type and endpoints. An edge that carries a different identity is rejected.

A rejection raises `ArtifactContentRejectedError`.

### The three legs

Every graph write this component makes is submitted to the [Graph Write Gateway](../graph-write-gateway/); its graph handles are used for reads only. The legs are built as primitives and submitted together under the opening audit event.

| Leg | Content |
|---|---|
| Native | The artifact's nodes and edges. No dedup, because a native graph belongs to one instrument |
| Baseline | The artifact as given |
| `policy_system` | The result of replaying Company Merge's Capability convergence (exact identity, then semantic match) with the embeddings stored in the artifact in place of `RouteEmbedding` calls |

- The native and baseline legs replace their graphs, so nothing from a previous copy survives.
- A restore with two or more legs is applied by swap. A single non-empty leg is applied in place, because a swap needs two.
- An empty leg is left out of the group: a graph that already exists for it stays as it is.
- Nothing is written before the submit, so an interruption before it leaves the targets untouched. An interruption after the commit is completed as one unit on recovery.

A live ingestion can write to `policy_system` at the same time. That leg is therefore built from a read at one log position and submitted guarded by that position, so neither side's update is silently lost (see [Guarantees](#guarantees)).

### Near misses

The `policy_system` leg also adds a pending review for each Capability or Role near miss at or above the review threshold. The thresholds are the ones ingestion uses (see [Company Merge](../company-merge/)). A pair that already has an unresolved review is skipped. An existing node without a cached embedding cannot be scored; such nodes are left out and one warning log entry covers them. The count is `near_miss_reviews_created`.

### Governance content

The Policy, Standard and Control nodes of an internal instrument are never converged onto existing ones.

- They are imported as `draft` with every authored property. An authored `approved` status is never imported; only the Policy Lifecycle's propose and approve flow changes the status.
- Each Policy is owned by the restoring caller's verified identity. An artifact with governance content but no verified caller is refused before any write.
- A node that already exists, including one approved since, is left unchanged.

### Markers

- A restored baseline never carries a cleanup marker or a resolution marker: neither a `Merged*` label nor `ResolvedCapability` is on any allow-list.

A cleanup merge or a semantic resolution therefore needs no change to a curated artifact. Its effect lasts because the replay follows the `MergedCapability`, `MergedObligation`, `MergedRole` and `ResolvedCapability` markers already in the target graph, through Company Merge's `redirects.py`. A re-restore never recreates a duplicate that a Compliance Officer merged. A Capability that an earlier run resolved by similarity lands on the same target again.

A semantic resolution made by the replay is recorded as a `ResolvedCapability` marker in the same leg as the edges onto its target. The marker write and each redirected Capability are logged once, after the leg is applied.

### Logging and audit

- Every restore that passes verification is logged at `started` and then `succeeded` or `failed`, with the caller, the instrument id and the artifact's `schema_version`. A catalog restore also logs the source URL.
- An artifact refused for its checksum or `schema_version` has an audit row but no log entry.
- The `succeeded` entry adds the number of Policy, Standard and Control nodes imported as draft, the number of authored statuses overridden, the classification counts and `near_miss_reviews_created`.
- The audit row of a `committed_apply_pending` restore has no near-miss count, because it is derived from the exception and there is no response to read it from.
- An unexpected failure is logged with its real cause. The caller sees only the scrubbed stage message.

## Guarantees

Restore makes its checks before any write: checksum and `schema_version` verification, the content allow-list, and the owner requirement for governance content.

**Baseline merge as primitives.** Restore reads the single-tenant graph at one log position and builds the complete effect of the baseline merge in memory, near-miss pending reviews included. It submits that effect as one group guarded by the position. When the graph has moved since, the submit is refused with nothing logged and the merge is recomputed, up to 3 attempts; then `RestoreConcurrencyConflictError` is raised. Restore holds no write path to the graph store.

**A group may span graphs.** One command submits one group with one leg per graph.

- The group is recorded in one transaction, and the outcome reports the positions and status of each graph.
- A refusal on any leg (stale position, off the allow-list, missing target, blocked or closed graph) rejects the whole group with nothing logged.
- Groups that touch overlapping graphs are serialised in ascending graph name, so two restores, or a restore and another writer, cannot deadlock.

The mechanics are described in [Graph Write Gateway](../graph-write-gateway/).

**Swap apply.** A group may ask to be applied by swap instead of entry by entry.

- A reader of any graph of the group sees every graph either before the group or after it. This holds at all times, including while the apply is interrupted and after recovery.
- The effect on each graph equals applying its logged entries in order, so a replay reproduces the same canonical digest. A requested digest checkpoint is taken after the group is visible.
- A group recorded but not yet visible is "committed, apply pending" for all its graphs together. No further group is accepted for any of them until it is complete. Recovery completes it as one unit, however the process or the graph store failed.
- A swap that cannot complete leaves the graphs blocked until it is retried, or until each graph is rebuilt from its log in ascending graph order. The rebuild is a last resort for a graph store that cannot swap, because a reader can see the graphs at different states while it runs.

**Replace.** A leg may be marked as replacing its graph.

- The graph then holds exactly the leg's content and nothing from the previous copy.
- The replacement is recorded as ordinary logged mutations: explicit deletions, computed at the group's position, placed before the leg's writes. A replay from the beginning of the log rebuilds the same graph, and no special kind of log entry is needed.
- Edges that carry no identity are given one inside the same group, so a failed restore logs nothing.
- Restoring identical content again adds nothing to the mutation log. The audit rows are still written.

**Audit linkage.** Every logged leg carries the event id of the restore's opening row. That row stays separate from the group and fails closed, because it must exist before any work and survive a rollback of the group. The closing audit row is best-effort and follows this mapping:

| Outcome | Restore raises | Terminal audit row |
|---|---|---|
| Applied, or nothing to change | Nothing; returns `RestoreOutcome` with the stages `verified`, `staged`, `merged_and_finalized` | `applied`, status `succeeded` |
| Single-tenant graph stale after 3 attempts | `RestoreConcurrencyConflictError` (stage `concurrency`) | `failed`, reason `concurrent_restore` |
| Any other refusal of the group | `RestoreGroupRejectedError` (stage `graph_write`) | `rejected`, reason `group_rejected` |
| Committed, apply pending | `RestoreApplyPendingError` (stage `graph_write`) | `applied`, status `committed_apply_pending` |
| Graph store or log unavailable, or the apply refused | `RestoreGraphWriteFailedError` (stage `graph_write`) | `failed`, reason `graph_unavailable` |
| No gateway | `GraphWriteUnavailableError` (503) | `failed`, reason `graph_unavailable` |
| Checksum or `schema_version` mismatch | `ArtifactIntegrityError`, `ArtifactSchemaVersionMismatchError` | `failed`, reason `artifact_rejected` |
| Artifact content refused | `ArtifactContentRejectedError` (stage `content_validation`) | `failed`, reason `content_rejected` |
| A near-miss threshold unset or invalid | Stage failure `configuration` | `failed`, reason `config_incomplete` |
| Any other failure | Stage failure `restore` | `failed`, reason `restore_failed`, or `unexpected_error` when the failure was not translated |

## Observable behaviour

1. **Committed, apply pending.** A restore can end committed, apply pending (recorded but not yet visible), raised as `RestoreApplyPendingError`. Recovery completes it.
2. **Writers wait for the swap.** Writers to the single-tenant graph and to the instrument's native and baseline graphs wait for the swap instead of racing it. The hold scales with the total size of the single-tenant graph, not with the size of the instrument, and is logged as `hold_seconds`.
3. **Restore adds to the mutation log.** Log growth is proportional to the instrument.
4. **Restored edges carry an identity.** Edges Restore writes carry the gateway's identity, so an export of a restored graph carries it; restore tolerates it.
5. **Empty legs.** Restoring an empty leg creates no graph, and leaves a graph that already exists as it is.
6. **Unstorable values are refused.** A property value the gateway cannot store (an empty list, a non-finite number) is refused as `ArtifactContentRejectedError`.
7. **Gateway not running.** Restore answers 503 when the gateway is not running.

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/restore/__init__.py` | Package front door, re-exports `RestoreArtifact`, `RestoreOutcome` | — |
| `ps-service/src/ps_service/restore/models.py` | `RestoreArtifact`, `RestoreOutcome` — plain frozen dataclasses | — |
| `ps-service/src/ps_service/restore/errors.py` | `ArtifactIntegrityError`, `ArtifactSchemaVersionMismatchError`, `ArtifactContentRejectedError`, `RestoreOwnerRequiredError`, `RestoreConcurrencyConflictError`, and `RestoreGraphWriteError` with its subclasses `RestoreGroupRejectedError`, `RestoreApplyPendingError` and `RestoreGraphWriteFailedError` | — |
| `ps-service/src/ps_service/restore/schema_allowlist.py` | `BASELINE_ALLOWED_LABELS`/`_RELATIONSHIP_TYPES`, `NATIVE_ALLOWED_LABELS`/`_RELATIONSHIP_TYPES`, `validate_serialized_graph` | — |
| `ps-service/src/ps_service/restore/audit_actions.py` | Typed `details` and failure reasons for the `instrument.restore` audit action, registered with Audit | — |
| `ps-service/src/ps_service/restore/baseline_reader.py` | `SerializedGraphReader` — answers the baseline reader's fixed queries from a parsed artifact, so the baseline is read without writing it to a graph first | — |
| `ps-service/src/ps_service/restore/leg_primitives.py` | `leg_primitives`, `fold_serialized_graph`, `embeddings_by_label` — an artifact's native or baseline leg as `UpsertNode`/`UpsertEdge` primitives for a replacing leg | — |
| `ps-service/src/ps_service/restore/merge_primitives.py` | `build_policy_system_leg` — the `policy_system` leg as primitives, built from reads of the live graph at one log position and an overlay of the primitives built so far; writes nothing | — |
| `ps-service/src/ps_service/restore/graph_submission.py` | `RestoreGateway`, `ensure_caught_up`, `read_log_position`, `submit_restore` — the one place a gateway failure becomes a Restore error: a stale `policy_system` position is left to the caller's retry (at most 3 attempts), a refusal is `RestoreGroupRejectedError`, an unreachable store is `RestoreGraphWriteFailedError`, a commit not yet applied is `RestoreApplyPendingError` | — |
| `ps-service/src/ps_service/restore/restore_instrument.py` | `restore_instrument` — the top-level orchestration (verify → parse and validate → build the three legs → submit one multi-graph group, retrying the `policy_system` leg on a stale position) | RestoreInstrument |
| `ps-service/src/ps_service/api/restore_orchestration.py` | Runs a restore for both REST routes and for the MCP tool `restore-instrument`: the audit rows, the logs, the gateway and the mapping of failures to stages | RestoreInstrument |

## Actions

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| RestoreInstrument | Load one curated instrument's artifact into the target deployment: the native and baseline graphs replaced by the artifact, the baseline merged into the single-tenant graph via an offline dedup replay, all three submitted as one gateway group applied by swap | Yes, on both REST routes and the MCP tool | `ComplianceOfficer` access role; the MCP tool skips it under the local-test bypass | Artifact's checksum and `schema_version` both verified; owner supplied when the artifact carries governance content; a Graph Write Gateway installed; the near-miss thresholds configured; the restore's opening audit row written | `{short}_native`, `{short}_baseline`, and `policy_system` all reflect the instrument, or (on any failure) none of them do; a reader sees none or all of the instrument | Reads `policy_system` (read-only handle); records one mutation-log group per changed graph in one transaction under the opening audit event; the gateway swaps the legs in | Graph Write Gateway, PS state Postgres, FalkorDB (read) | Not yet set — bounded by the offline dedup step's candidate-scoring cost, no LLM latency; writers wait for the duration of the swap (see [Observable behaviour](#observable-behaviour)) | Yes (re-restoring an instrument replaces its own `{short}_native`/`{short}_baseline` with the artifact's content; restoring identical content again adds nothing to the mutation log) | A checksum or `schema_version` mismatch refuses before any gateway call; unacceptable content raises `ArtifactContentRejectedError` before any write; a refused group (`RestoreGroupRejectedError`), an unreachable gateway or store (`RestoreGraphWriteFailedError`, or 503 when no gateway is running) and an unfinished swap (`RestoreApplyPendingError`) are raised with nothing visible from the instrument; exhausting the `policy_system` leg's concurrency retries raises `RestoreConcurrencyConflictError` with nothing logged |
