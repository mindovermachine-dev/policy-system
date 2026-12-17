---
title: Graph Write Gateway
description: The only path for graph writes, and the mutation log behind it.
---

The Graph Write Gateway is the only component that changes a compliance graph. It records each change in the mutation log in PS Postgres and then applies it to FalkorDB, so that a graph can be rebuilt and checked from its log. Ingestion is its first writer; seven other components also submit their changes to it (see [Writers](#writers)).

## Domain Concepts

The entities below are defined in [The graph mutation log](../../../../concepts/mutation-log/#vocabulary). They are not graph nodes and are not part of `ps_service.domain_schema`.

Audit records who invoked which domain command and when. The mutation log records the resolved graph mutations those commands produced. A log entry leads to the Audit event of the command that caused it, through its group.

### Log entry

#### Constraints

| Constraint | Description |
|---|---|
| Insert-only | An entry, once recorded, is never changed or removed |
| One resolved mutation | An entry names exactly one node or relationship write, already resolved to concrete identity and content |
| Traceable | An entry belongs to one group, which carries the identifier of the domain command that caused it, if an Audit event records that command |
| Allow-listed names | Every label and relationship type an entry names is permitted by the [label allow-list contract](#label-allow-list-contract) |

#### Attributes

| Attribute | Description | Type | Min | Max | Rules |
|---|---|---|---|---|---|
| Graph | The graph the mutation applies to | string | — | — | Required |
| Position | The entry's place in that graph's per-graph sequence | integer | 1 | — | Required; assigned on commit, never reused |
| Name | The node label or relationship type written | string | — | — | Required; on the allow-list |
| Identity | The identity of the node or relationship written | string | — | — | Required |
| Content | The properties written | object | — | — | Required |
| Command | Identifier of the domain command (its Audit event) that caused the entry | string | — | — | Held by the entry's group; absent when no Audit event caused the group |
| Embedding | The embedding of the node written | list of 64-bit floats | 1 | — | Optional; node upserts only |

### Transaction group

#### Constraints

| Constraint | Description |
|---|---|
| All or nothing | Either every entry of the group is recorded or none is |
| Ordered | Entries keep the order the writer submitted them in |
| Unit of submission | A writer submits whole groups, never single entries outside a group |
| Atomic across graphs | A group may name more than one graph, as a restore does; either every entry on every graph is recorded or none is |

#### Attributes

| Attribute | Description | Type | Min | Max | Rules |
|---|---|---|---|---|---|
| Entries | The ordered log entries of the group | list | 1 | — | Required; a group with no effective change is not recorded |
| Graphs | The graphs the group's entries apply to | list | 1 | — | Required; one for an ordinary group, two or more for a group spanning graphs, each graph's entries keeping that graph's own per-graph sequence |
| Command | Identifier of the domain command (its Audit event) that caused the group | string | — | — | Required for a group that spans graphs; otherwise absent when no Audit event caused the group |

### Per-graph sequence

#### Constraints

| Constraint | Description |
|---|---|
| Gap-free | Positions within one graph run 1, 2, 3, … with no gap |
| Independent per graph | A position in one graph's sequence says nothing about another graph's |

#### Attributes

| Attribute | Description | Type | Min | Max | Rules |
|---|---|---|---|---|---|
| Graph | The graph the sequence orders | string | — | — | Required |
| Last position | The highest position recorded for the graph | integer | 0 | — | Required |

### Applied marker

#### Constraints

| Constraint | Description |
|---|---|
| Never ahead of the log | The marker never exceeds the last position recorded for the graph |
| Moves with the graph | The marker advances together with the applied entries, so the graph and its marker never disagree |

#### Attributes

| Attribute | Description | Type | Min | Max | Rules |
|---|---|---|---|---|---|
| Graph | The graph the marker belongs to | string | — | — | Required |
| Applied position | The position up to which the graph reflects the log | integer | 0 | — | Required; the graph is caught up when it equals the last position |

### Digest checkpoint

#### Constraints

| Constraint | Description |
|---|---|
| Insert-only | A checkpoint, once recorded, is never changed or removed |
| Canonical | The digest is a canonical digest, independent of storage order and storage-internal identifiers |

#### Attributes

| Attribute | Description | Type | Min | Max | Rules |
|---|---|---|---|---|---|
| Graph | The graph digested | string | — | — | Required |
| Position | The position in the graph's sequence the digest was taken at | integer | 0 | — | Required |
| Canonical digest | The fingerprint of the graph content at that position | string | — | — | Required |

## Invariants

- **Log-first:** a write is durable in the mutation log before it is applied to the graph, and nothing is applied that is not logged.
- **Insert-only:** log entries and digest checkpoints are only ever added; none is changed or removed.
- **Deterministic replay:** replaying a graph's log from the beginning reproduces the same graph content and the same canonical digest, every time.
- **Fail-closed:** when the log cannot accept a group, or the graph store cannot be reached before the group is logged, nothing is logged and nothing is applied, and the caller receives a fixed sanitized error (`GraphLogUnavailableError` for the log, `GraphUnavailableError` for the graph store) that carries no host, port or driver text.
- **No-op writes are not logged:** a group whose entries change nothing is not recorded.
- **Guards before logging:** where a writer's change depends on a guard or pattern condition, the condition is evaluated before anything is logged.
- **Effect checks only when caught up:** a writer's check on the effect of its own write is made only when the graph's applied marker equals the last recorded position.
- **Replay-progress record is bookkeeping:** while a graph is being rebuilt it holds one `GraphReplayState` sentinel node that records how far the rebuild got. The node is not graph content: it is excluded from the canonical digest and from the test for whether a graph is empty, and no writer can reach it, because its label is not on the allow-list. It is removed when the rebuild completes. It lives inside the graph, so wiping the graph wipes it too. Keeping it in the Postgres state store would need a further privileged migration and the admin Job.
- **Closed until replayed:** from before the first request until the startup replay has dealt with it, a graph refuses writes (`GraphReplayGatedError`). A graph whose replay failed keeps refusing them until a replay of it completes; the others are served.
- **Serialised per graph:** groups for one graph are checked, recorded and applied one at a time, in the order they are committed; groups for different graphs do not wait for each other.
- **Nothing accepted while behind:** a group is checked against, and recorded after, every earlier entry of its graph has been applied; if those entries cannot be applied the group is refused and nothing is logged.
- **Set atomicity:** a group naming several graphs is checked against every graph before anything is recorded, and is recorded on every graph or on none. Groups touching overlapping graphs are serialised in one total order, ascending graph name.
- **Swap none-or-all:** a group applied by swap is, for a reader of any graph it names, either wholly absent or wholly present on every graph: during the apply, while it is interrupted and after recovery. The effect on each graph equals applying that graph's entries in order, so replay reproduces the same canonical digest.
- **Replace exactness:** a leg that replaces its graph leaves the graph holding exactly the leg's content. The replacement is recorded as ordinary logged mutations, so replay from the beginning rebuilds the same graph.
- **Resumable apply:** applying logged entries again leaves the graph as it was after applying them once, so an interrupted apply resumes from the applied marker.
- **Caller-supplied values:** every identifier, timestamp and embedding in an entry is supplied by the writer and recorded exactly as given. The gateway generates only the identity of an edge that has none (see [Edge identity](#edge-identity)).
- **Logging names no content:** the gateway's log entries carry only graph names, positions, counts, durations, retry numbers, identifiers of commands, groups and sets, fixed reasons, error classes and, for a drift alert, the two digests (hashes). They never carry an entry's content, embedding, label or identity, exception text, a host or a credential.
- **Drift is detected, never repaired:** a graph that no longer matches the digest checkpointed at the head of its log is reported in the log and left as it is. The check only reads, never waits for a writer and never raises. It alerts only on a graph that is caught up with its log, not being written to and not closed by a replay, so an unapplied entry or a write in flight is never reported as drift. A graph without a checkpoint at exactly its head is logged `no_baseline`.

## Outcomes

What a writer sees for a submitted group. Positions are the first and last position the group took in the graph's sequence.

| Outcome | Condition | What the caller sees |
|---|---|---|
| Applied | The group was recorded and applied | The first and last position |
| Set outcome | A group naming several graphs was submitted | The per-graph first and last positions and each graph's status. A graph none of whose entries changes anything is reported unchanged and is not recorded. For a group applied by swap, every recorded graph is applied together or committed, apply pending together |
| Unchanged | No entry of the group changes the graph, compared with the graph's current state and with the earlier entries of the same group | Nothing is recorded; the outcome carries no positions |
| Committed, apply pending | The group was recorded, then FalkorDB or the PS state store stayed unreachable through the bounded retries | The first and last position; not an error; the entries stay pending and are applied on recovery |
| Rejected | Before recording: a label or relationship type off the allow-list (`UnlistedNameError`), an edge endpoint or a property target that does not exist (`MissingTargetError`), an expected position that is stale (`StaleGraphStateError`), or a swap asked of a gateway built without a key port (`SwapNotConfiguredError`) | A `GraphWriteRejectedError`; nothing is logged and nothing is applied |
| Invalid | While the writer builds the group: a property key, a property value or another field breaks a rule of the model | A `pydantic.ValidationError`; the group never reaches the gateway |
| Graph unavailable | Before recording: FalkorDB stayed unreachable through the bounded retries while the gateway read the graph or applied entries the graph still owed, or the graph still owes a group applied by swap | `GraphUnavailableError`, a fixed message with no host, port or driver text; nothing is logged |
| Log unavailable | Before recording: the PS state store could not be reached through the bounded retries | `GraphLogUnavailableError`; nothing is logged and nothing is applied |
| Append failed | The PS state store was reached, but recording the group failed | `GraphLogPersistenceError`; nothing is applied, and the gateway does not try again, because the outcome of a failed commit is unknown |
| Apply refused | FalkorDB refuses a recorded entry with an error that retrying cannot cure | `GraphApplyError` naming the graph and the first unapplied position, without driver text; the graph becomes blocked. If FalkorDB refuses a read before recording, the same error names no position, nothing is logged and the graph is not blocked |
| Blocked | A group is submitted for a graph blocked by a refused entry or by a swap that could not complete | `GraphApplyBlockedError`; nothing is logged; other graphs are unaffected; the graph stays blocked until CaughtUp applies the entry or a restart tries it again |
| Closed | A group is submitted for a graph that waits for the startup replay, is being rebuilt, or whose replay failed | `GraphReplayGatedError`; nothing is logged |

## C-0 exceptions

The gateway deliberately differs from a direct write to the graph in the caller-visible cases below. Each states the condition under which it occurs and what the caller sees.

- **Committed, apply pending.**
  - Condition: the group is recorded in the log, and FalkorDB then remains unavailable after the gateway's bounded retries.
  - The caller is told the group is committed and will be applied on recovery; this is not an error. When FalkorDB recovers, a background reconciler (or CaughtUp) applies the pending entries in order.
  - Until then a further group for that graph is refused as graph unavailable with nothing logged, so nothing is accepted while entries are unapplied.
- **Crash-case completion.**
  - Condition: the process stops after the group is recorded and before it is fully applied.
  - On restart, the startup replay applies the unapplied entries of every graph from the log, so an operation interrupted part-way is completed rather than left partial.
  - The start of the process never waits on it. If FalkorDB is unavailable, the service runs but reports not ready, every graph not yet dealt with stays closed, and the replay is tried again until FalkorDB answers.
- **Apply refused after commit.**
  - Condition: the group is recorded, and FalkorDB then refuses an entry with an error that retrying cannot cure.
  - The caller receives `GraphApplyError`, not "committed, apply pending". The graph is blocked: further groups for it fail closed with nothing logged until CaughtUp applies the entry or a restart tries it again. The reconciler does not retry it.
- **Committed, apply pending for a set.**
  - Condition: a group applied by swap is recorded and its apply cannot complete.
  - Every recorded graph of the group is committed, apply pending together, and recovery completes the set as one unit.
  - If FalkorDB or the log is unavailable, a further group for any of the graphs is refused as graph unavailable with nothing logged until the set is complete, and the reconciler retries the set.
  - If another client keeps changing a graph during the swap, or FalkorDB refuses a copy or an entry, the graphs are blocked instead. They stay blocked until CaughtUp or a restart completes the set, or until each graph is rebuilt from its log in ascending graph order. After a refusal the caller receives `GraphApplyError`.
  - A group that is applied in place has one status per graph: one graph can be applied while another is pending.
- **Writers wait during a swap.**
  - Condition: a group is applied by swap.
  - A writer to any graph of the group waits until the swap has finished instead of racing it. The hold scales with the total size of the graphs swapped, and is logged.
- **Re-used Standard or Control id.**
  - Condition: a Standard or Control id is re-used under a different parent.
  - It does not create a second node. This cannot occur in normal operation because computed ids embed the parent id.
- **Pre-commit failure (the contract, not an exception).**
  - Condition: the log cannot accept the group, for example because the PS state store is unavailable before the commit.
  - The group fails closed: nothing is logged, nothing is applied, and the caller receives the fixed sanitized error of the store that failed (see Fail-closed).

## Label allow-list contract

A write is accepted only if every node label and relationship type it names is in the union of:

1. the labels and relationship types of the domain schema (`ps_service.domain_schema`); and
2. three named, closed exception sets, kept as named sets in the domain schema's vocabulary exceptions:
   - **system-minted edges:** `SUPERSEDED_BY`, `TRANSPOSES`;
   - **operational labels:** `MergedCapability`, `MergedObligation`, `MergedRole`, `ResolvedCapability`, `PendingReview`, `ReingestProgress`;
   - **native structural labels:** `TITLE`, `CHAPTER`, `SECTION`, `ARTICLE`, `PARAGRAPH`, `ANNEX`, `RECITAL` (the Cellar/ELI adapter vocabulary).

A write naming anything else is rejected before anything is logged. If the lists above ever disagree with the named sets, the named sets win.

- Native graphs have no exemption: the native structural labels are a closed set, and a write to a native graph is checked like any other.
- No runtime registration: a new regulatory source adds its labels to the native set by a change to the architecture and schema, not at runtime.
- The Restore allow-lists are hand-written and independent of this rule; the gateway does not replace them.

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python package) | None (`psycopg[binary]`, `pydantic`, `falkordb`) | Python 3.14 | `ps-service/src/ps_service/graph_gateway/` | `ps_service.graph_gateway` |

### Writers

Eight components write through the gateway. Each holds a handle for reads only and has no other path to write to FalkorDB.

- Ingestion is its first writer: the external pipeline and the internal-seed ingestion submit the native graph, and the internal seed also its baseline graph.
- The Domain Mapper is its second: extraction and derivation submit the per-regulation baseline graph as one group per `persist_*` function.
- Company Merge is its third: the merge stage and the near-miss resolution submit their single-tenant and baseline-embedding writes.
- Policy Lifecycle is its fourth: Policy, Standard and Control creation and edits, the status transitions and the governance backfills.
- Graph Cleanup is its fifth: each merge, release, unmerge and split that a Compliance Officer signs is one group.
- The Regulatory Change Monitor (re-ingest succession) is its sixth: its groups are anchored to the sweep's audit row.
- Export (embedding backfill) is its seventh: one `{short}_baseline` group, anchored to a system audit row that is recorded first.
- Restore is its eighth: the native, baseline and single-tenant legs of a restore are one group applied by swap, anchored to the restore's opening audit row. A restore with a single leg that has content submits a plain group.

Every group is linked to an audit row, except those of Policy Lifecycle that no audit event causes: draft edits, governance backfills and the edge-identity stamps ahead of them.

A test-side harness (`ps-service/tests/graph_gateway/equivalence_harness.py`) compares the graph a writer builds through a reference path with the one it builds through the gateway, by canonical digest. It ships in no image.

### Access to FalkorDB

- **Gateway-only graph access:** no module outside the gateway package imports the FalkorDB driver or the Redis client (beyond its exception types), builds a client, or imports the gateway's write-capable connection factory. `ps-service/tests/graph_gateway/test_gateway_only_graph_access.py` scans every service module, one test per module, so a failure names the module. There is no allow-list and no per-package exemption, and the per-package write-path guards use the same scan. Test code, the disposable container fixtures, `scripts/` and `spikes/` lie outside the scanned tree.
- **Read-only reads:** every read of a compliance graph outside the gateway is sent by a handle whose only query call is the server's read-only call (`GRAPH.RO_QUERY`). The server therefore refuses a write even if one passes the textual write-clause guard. A missing graph reads as an empty result and is not created.

### Mutation log store

- The log is the `graph_log` schema in the PS state Postgres (`ps_state`), with five tables: `groups`, `entries`, `payloads`, `checkpoints` and `applied_markers`. [Persistence](../persistence/) supplies the connection and the privileged migration runner that creates them.
- Immutability is enforced by the database, not by the application. A non-login owner role (default `ps_state_graph_owner`) owns the tables. The `ps_state` application role holds only `SELECT` and `INSERT`, plus `UPDATE` on `applied_markers`. It is never a member of the owner role and never holds the admin credential.
- Database triggers and checks also reject a position gap, a group whose range disagrees with its entries, and an applied marker that moves backwards or past the last entry.
- Residual: `ps_state` owns the `ps_state` database, so it can still `DROP DATABASE` from another connection or drop objects in `public`. The log tables are protected from that role, but the database that contains them is not.
- The audit link is optional at both the store and the gateway: `audit_event_id` is optional on a `MutationGroup` and is `None` for a group without an audit event. A value that is set must be a valid UUID, and the database accepts it only if that audit row exists.
- An append allocates gap-free positions under a per-graph advisory lock that is held to the caller's commit. It requires an open READ COMMITTED transaction. A caller that appends on its own transaction must make the audit `record` and the append its last writes and keep the transaction short.
- Every embedding, content over 2048 bytes and any content that holds a float is stored once in `payloads`, keyed by a `sha256:` hash. Floats go there because `jsonb` cannot keep `-0.0`, `1.0` or `1e22` as written. Other content stays inline in the entry.

### Entry points

`build_default_graph_write_gateway(config)` builds the gateway and connects to neither store. Every dependency is injected, so tests substitute in-memory fakes for Postgres and FalkorDB only.

| Method | What it does |
|---|---|
| `submit_group(group)` | Appends on its own connection, then applies |
| `submit_multi_graph_group(group)` | Checks every leg, appends one group per graph in one transaction, then applies the legs in ascending graph order or by swap |
| `submit_group_in_transaction(cur, group)` | Appends on the writer's cursor and returns a `StagedSubmission`. The writer commits, then calls `complete()` to apply and receive the outcome, or `abort()` after a rollback. Leaving the `with` block without either releases the graph and applies nothing. No component calls it at present |
| `stamp_legacy_edge_identity(graph, audit_event_id)` | Gives the edges without an identity one, before a writer's first group (see [Edge identity](#edge-identity)) |
| `read_log_position(graph)` | Reads the last position, for a writer that sends an `ExpectedPosition` |
| `read_persisted_elements(graph)` | Reads the keys of every node and edge, with the log position read first |
| `catch_up(graph)`, `is_caught_up(graph)` | CaughtUp and IsCaughtUp |
| `recover()` | Recover; the service start uses the startup replay instead |
| `replay_graph(graph)` | Replay and Verify for one graph |
| `hold_for_startup_replay()`, `run_startup_replay()`, `stop_replay()` | Close every graph, run the startup replay through outages, and ask it to stop |
| `gated_graphs()` | Lists the graphs that refuse writes until someone acts |
| `check_drift(graph)`, `check_all_drift()`, `start_drift_monitor(interval)`, `stop_drift_monitor()` | CheckDrift, once or on an interval |
| `stop_reconciler()` | Stops the background reconciler |

`GatewaySettings` holds the tunables. The service uses the defaults; no environment variable changes them.

| Setting | Default | Effect |
|---|---|---|
| `batch_size` | 500 | Most rows in one write query |
| `max_attempts` | 4 | Tries of one step that can fail transiently, and tries of one swap |
| `initial_backoff_seconds` | 0.2 | Wait before the first retry |
| `backoff_multiplier` | 2 | Factor for each further wait |
| `reconciler_max_backoff_seconds` | 30 | Longest wait between reconciler passes |
| `startup_replay_max_backoff_seconds` | 30 | Longest wait between tries of the startup replay |
| `replay_page_size` | 5000 | Log entries that a replay reads in one query |

### Checks before anything is logged

Property keys and values are validated when a primitive is built, at the trust boundary:

- Keys that are interpolated into a query (`RemoveProperty.keys`) match `^[A-Za-z_][A-Za-z0-9_]{0,63}$`. They are checked again at the point of use, as are labels and types.
- `id` and `embedding` (and `identity` on edges) are reserved and cannot be written as properties. A node's embedding is stored in its `embedding` property.
- Values are scalars or non-empty flat lists of one scalar type.

A submitted group is then checked in this order:

1. The graph is not closed by a replay and not blocked.
2. The graph is caught up. The gateway compares the applied marker with the last position on every write, and first applies what the graph owes.
3. Every label and relationship type is on the allow-list.
4. The writer's `ExpectedPosition` holds. This is the only precondition shape, and the gateway adds none of its own.
5. One read of the named nodes and edges, in chunks, rejects an absent edge endpoint or merge target and drops the primitives that change nothing. Each primitive is compared with the stored state and with the earlier primitives of the same group, embedding included.

### Apply and retry

- An apply reads the log beyond the applied marker and applies the entries in position order, in runs of consecutive entries of one kind. Node upserts in a run are grouped by label, and the run is split at a repeated id. The marker advances after each run.
- Each apply pass lists `CALL db.indexes()` once and first creates the missing `id` index of each label it writes, so a restored or flushed graph heals. The answer "already indexed" counts as success.
- FalkorDB receives set-semantic writes only, so it is safe to redo a run that was partly applied.
- A FalkorDB connection error or timeout, and `GraphLogUnavailableError`, are transient. They are tried 4 times with waits of 0.2, 0.4 and 0.8 s, without jitter. After that they surface as the fixed errors before the commit, and as the status `committed_apply_pending` after it.
- When FalkorDB stays unreachable it is marked unhealthy in Dependency Health, and healthy again on the next successful apply. The store records the health of PS state Postgres in the same way.
- Any other FalkorDB error is permanent: it is not retried, and FalkorDB is not marked unhealthy.
- `GraphLogPersistenceError` is never retried, because the outcome of a failed commit is unknown and a second append could log the group twice.

The reconciler is a daemon thread that applies pending entries in the background. It starts when the first graph is registered as pending, and it ends when none is left. Before each pass it waits 0.2 s, doubling up to 30 s, with no limit on the number of passes. A graph whose entry FalkorDB refuses leaves the pending set.

### Locks and the single replica

- Lock order: (1) the per-graph in-process lock, then (2) the Postgres per-graph advisory lock taken inside the append. A thread never takes (1) while it holds (2), and a transaction holds at most one in-transaction submission.
- The in-process locks are never evicted; their number is bounded by the number of graphs.
- Only the `postgres_live` variant of the concurrency test proves that (2) holds back a second process.
- Residual: the in-process lock serialises one process only, so correctness across processes rests on `replicas: 1`. The advisory lock serialises the appends of two processes, but not the order in which they apply.
- The chart does not set `strategy: Recreate`, so a rolling update briefly runs two pods, which could interleave the groups of any writer on one graph. `strategy: Recreate`, or a session advisory lock held for the whole submission, is a precondition of `replicas` above 1.

### Groups that span graphs

- Multi-graph group mechanics: a set takes the in-process locks of all its graphs in ascending graph name, then the per-graph advisory locks in the same order inside its one transaction. A group applied by swap also records one `swap_set_id`, minted by the store, on each logged group.
- Every holder of more than one lock takes them ascending from none held, so there is no cycle.
- The `swap_set_id` tells recovery which graphs belong together. CaughtUp, Recover, the startup replay and the reconciler resolve it before they take a lock, and then hold the locks of the whole set.
- A write that finds a pending swap set is refused as graph unavailable and leaves the set to the reconciler, because it holds the lock of one graph only.

A swap makes the new content of all graphs visible in one step:

1. Delete the staged keys (`{graph}__swap__{swap_set_id}`) that a stopped process left behind.
2. `WATCH` the live keys.
3. Copy each live graph to its staged key, and apply the graph's logged entries beyond its marker to the copy, with the same applier as every other write.
4. Rename all staged keys over the live keys in one `MULTI`/`EXEC`.
5. Advance the applied markers, then take the requested checkpoints.

If a live key changed since the `WATCH`, nothing is renamed and the swap starts again from a fresh copy, at most `max_attempts` times. After that the graphs of the set are blocked for writers until `catch_up` retries it.

Every leg is expanded under the graph's lock, after the preconditions hold and before the no-op filter:

- Replace expansion: the gateway writes what the leg needs as ordinary logged primitives (`StampEdgeIdentity`, `DeleteEdge`, `DeleteNode`), placed before the caller's own.
- A leg that merges gets a `StampEdgeIdentity` for each identity-less edge that the gateway may name.
- A leg with `replace` set holds upserts only. It is compared with a chunked read-only scan of the graph, by key and property names; no property value is kept.
- A replacing leg gets a `DeleteNode` for every live node that the leg does not upsert, or that holds a property name the leg's node lacks. The node is recreated in the second case, because `RemoveProperty` cannot remove `id` or `embedding`.
- It gets a `DeleteEdge` for every surviving edge that the leg does not upsert or that holds a surplus property name. A surviving identity-less edge is stamped first, since an edge is deleted by identity.
- An edge at a deleted node needs neither: the delete takes it, and the leg's own upsert brings back the ones it keeps.
- The no-op filter then drops what already matches, so replacing a graph by its own content logs nothing.
- A live label outside the allow-list makes the whole set fail validation.
- Data that predates the log and that the leg leaves as it is is not logged, so a replay rebuilds only what the log wrote.

### Edge identity

The gateway merges an edge on its `identity`. A graph written before the gateway holds edges without one, so a write to it would add a parallel edge beside each of them. `StampEdgeIdentity(type, identity, source, target)` gives such an edge its identity in place: the edge keeps its properties, and nothing is created. An edge that already has an identity, or no edge at all, is a no-op, so a second run logs nothing.

- The identity is `{type}:{source id}->{target id}`.
- `stamp_legacy_edge_identity` catches the graph up and scans it once, read-only, in pages. It submits one group of stamps under the submit's own audit event id, and only if an identity-less edge exists. A graph with nothing to stamp costs one read and logs nothing to the graph log.
- Ingestion, the Domain Mapper, Company Merge, Policy Lifecycle and Graph Cleanup call it before their first group. Ingestion calls it after its pre-flight validation, so a rejected request logs nothing. Restore stamps inside its own group.
- An edge whose type or endpoint label is off the allow-list is left alone and counted as `skipped`.
- The entry is logged with `op` `stamp_edge_identity` and replayed by the same applier; the digest format does not change. A stamp replays as a no-op on a graph that never held the legacy edge.
- Limit: identity-less duplicates (same type and endpoints) receive the same identity and stay duplicates.
- Limit: if another edge between the same nodes already has the identity, a stamp leaves two edges with it. This is why the stamp runs before the first write.

### Digest and exact reads

`digest.canonical_digest` reduces a graph to one hash:

1. It scans nodes and relationships in chunks along FalkorDB's internal id, which is only a cursor and never hashed. The `DigestSettings` defaults of 50 node rows and 5000 relationship rows keep each query under FalkorDB's one-second default timeout.
2. It encodes each element as a type-tagged, length-prefixed byte string. A node is its label set and properties, embedding included. A relationship is its type, both endpoints' labels and ids, and its properties.
3. It hashes each string with SHA-256 and keeps only the 32-byte hash.
4. It hashes the sorted hashes under the versioned domain `ps-graph-digest-v1`.

Floats are compared bit for bit, so `-0.0` differs from `0.0`. `element_hashes` returns the same hashes split by kind, so a caller can tell which elements two graphs disagree on without reading content.

FalkorDB prints a double with 15 significant digits, so a plain read cannot tell two stored doubles apart. Every property read that the gateway makes therefore asks for four columns (`pairs`, `scalars`, `float lists`, `mixed lists`):

- Doubles travel as scaled integers. This is exact, because multiplying by a power of two is exact, and `restore_properties` turns them back into the stored value.
- A float list costs two flat integer lists, because indexing a list inside a map copies it per index.
- `hiredis`, the compiled reply parser, is a runtime dependency of ps-service, because parsing a 3,072-double embedding in pure Python took twice as long.

### Checkpoints

Every writer requests a digest checkpoint on its terminal group (the last group it writes to a graph), except Policy Lifecycle, Export and the near-miss reviews of Company Merge, which request none. A group from one of these moves the head of the log past an earlier checkpoint, so the graph reads `no_baseline` until a writer checkpoints it again.

| Writer | Group with `checkpoint_requested` |
|---|---|
| Ingestion | The native group (external), or the one group of each graph (internal seed) |
| Domain Mapper | The derivation group on `{short}_baseline` |
| Company Merge | On `policy_system`, the embedding backfill when it writes one, otherwise the rewired edges; on `{short}_baseline`, the incoming-embedding backfill |
| Graph Cleanup | Each of its single-group operations |
| Regulatory Change Monitor | `supersede_in_single_tenant` on `policy_system` and `clear_marker` on the native graph |
| Restore | Every leg of its one group |

- The digest is taken after the group is applied, at the group's last position, while the graph's lock is held.
- A failure to take or record it never fails a group that is already committed; it is logged as action `checkpoint`.
- A group that changes nothing logs nothing, so the head does not move and the earlier checkpoint stays valid.
- A replay never records a checkpoint: a digest of a rebuilt graph would vouch for nothing.

### Drift check

`drift.DriftChecker.check(graph)` compares a graph with the checkpoint at the head of its log. It skips the graph, with a reason, when a comparison would mean nothing:

| `reason` | Condition |
|---|---|
| `gated` | The graph is closed by a replay or blocked |
| `busy` | Another thread holds the graph's lock; the lock is tried, never waited for |
| `unapplied` | The applied marker is behind the log |
| `in_flight` | The log head or the marker moved while the live digest was read. Every gateway write appends to the log before it touches the graph, so an unchanged head proves that no write overlapped the read |

Otherwise it reads the head checkpoint under the lock, releases the lock, and computes the live digest through a `ReadOnlyGraph`, where a missing graph key is the empty graph. The result is `ok`, `no_baseline`, or the alert: action `drift_check`, outcome `failed`, `error_class` `GraphDriftDetected`, with the graph, the position and both digests.

- An error of any kind (FalkorDB or Postgres unreachable, an unexpected reply) is logged `failed` with the exception class. It does not mark FalkorDB unhealthy. Reading the log records the health of PS state Postgres, like every read of the store.
- `GraphDriftMonitor` is a daemon thread that checks every logged graph once per `PS_GRAPHGATEWAY_DRIFT_CHECK_INTERVAL_SECONDS` (default 3600, `0` disables). The first pass runs one interval after the start. `main.py` starts it when the startup replay has ended.
- One pass logs `drift_pass` with `graph_count` and `drift_count`.
- It is an internal check: no endpoint, no tool and no readiness field shows it.

### Replay

`GraphReplayer` reads the log in pages, in position order, and applies it through the live applier. It cuts a page at the checkpoint position, so that the digest is taken exactly there, and verifies against the highest checkpoint at or below the last position. The entries after that checkpoint are the unverified tail. The applied marker moves once, at the end.

- The progress record `(:GraphReplayState {position, state, kind, verified})` is written before the first page and advanced after each page, so an interrupted replay resumes from it. A failed replay sets its `state` to `failed`.
- At service start a graph is judged by probing FalkorDB, never by its marker, because the marker still reads "applied" after the graph was lost. A graph with a progress record is resumed. A graph that is empty while its log is not is rebuilt, unless a checkpoint at the head says that the log leaves it empty. A missing graph key counts as empty. A graph with content is caught up if it is behind its log.
- `ReplayGate` closes the graph to writes while it is replayed and after a failed replay.
- `gated_graphs()` lists, sorted, the graphs whose replay failed and the blocked graphs.
- The failure is recorded in the graph, so a restart alone does not open it. To repair it, delete the graph's FalkorDB key and restart the service, which rebuilds the empty graph from the log (see [Repair a gated graph](../../../../operate/graphs/#repair-a-gated-graph)).

### Service start and stop

The lifespan calls `_start_graph_replay_at_startup` after the state migrations. It does nothing when the PS state store is not configured. Otherwise, before any request is served:

1. It closes every graph to writes.
2. It marks the gating dependency `graph_replay` unhealthy, so `/readyz` stays `not_ready`.
3. It starts the startup replay as a background task on a worker thread. The server does not wait for it.

The task marks `graph_replay` healthy when the replay has ended. Graphs whose own replay failed stay closed, and the rest are served. An unexpected exception leaves `graph_replay` unhealthy. Failures are logged with the exception class only (component `entrypoint`, action `graph_gateway_startup_replay`).

- **Outages:** `startup_retry.retry_through_outage` tries again after a transient outage of PS state Postgres or FalkorDB, with the shared backoff capped at `startup_replay_max_backoff_seconds`. There is no limit on the number of tries; they end when the replay ends or a stop is requested. Each retry is logged as action `startup_replay` with outcome `retry`, `attempt`, `backoff_seconds` and `error_class`.
- **Read gate:** while `graph_replay` is unhealthy, a pure ASGI middleware in `main.py` answers every HTTP request with `503`, the body `{"status": "not_ready"}` and `Retry-After: 5`. Only `/livez`, `/readyz`, `/status`, `/metrics`, `/enrolled` and the paths under `/.well-known/` are exempt. It answers before authentication, so a caller who is not authenticated learns nothing beyond "not ready". A service that records no replay is never gated. `/status` lists `gated_graphs` to a caller with a verified bearer token only.
- **Shutdown:** the drift monitor stops first, then the replay is asked to stop at its next page, then the reconciler stops. The three share one stop budget (see [Process Harness](../process-harness/)). Each waits only for the time left, and each is still told to stop when none is left. A reconciler thread that does not end in time is abandoned and logged.

### Log entries

- Gateway log entries carry only `graph`, `first_position`, `last_position`, `entry_count`, `attempt`, `backoff_seconds`, `error_class`, `group_id`, `audit_event_id`, `verified_position`, `unverified_entries`, `pages`, `failed_position`, `hold_seconds`, `leg_count`, `swap_set_id`, `checkpoint_digest`, `live_digest`, `reason`, `graph_count`, `drift_count` and `interval_seconds`; `gateway_log.emit_gateway_event` refuses any other key.
- The gateway logs these actions under component `graph_gateway`: `apply_group`, `apply_retry`, `submit_rejected`, `catch_up`, `startup_recovery`, `startup_replay`, `reconciler_pass`, `reconciler_stop`, `checkpoint`, `replay_graph`, `edge_identity_backfill`, `apply_multi_graph_group`, `expand_leg`, `swap_set`, `swap_discard`, `drift_check`, `drift_pass`, `drift_monitor` and `system_audit`.
- A multi-graph group logs one `apply_multi_graph_group` entry with the command id and the total entry count, and each leg logs its own `apply_group`.
- The store logs `append_group`, `advance_applied_position` and `record_digest_checkpoint` under the same component. Its entries can also carry `position`, `payload_count` and `deduplicated_count`.
- The provisioning command logs `provision_graph_log`.

### FalkorDB connection bounds

One factory builds every FalkorDB connection (`connection.connect`, reached through `connect_from_config`), so the gateway, its read-only opener and every component that reads a graph share the same two bounds. The factory also switches the driver's own retry off (`Retry(NoBackoff(), 0)`). One attempt therefore costs at most one socket timeout, and the gateway's own retry is the only retry.

| Variable | Default | Constraint | Failure symptom | What to tune |
|---|---|---|---|---|
| `PS_FALKORDB_CONNECT_TIMEOUT_SECONDS` | 5 | Positive, finite number of seconds | A FalkorDB that accepts no connection within the bound raises a connection error; it is transient, retried by the gateway, and ends as `GraphUnavailableError` (before the commit) or `committed_apply_pending` (after it) with `falkordb` unhealthy in Dependency Health | Raise only for a slow network path |
| `PS_FALKORDB_SOCKET_TIMEOUT_SECONDS` | 30 | Positive, finite, and greater than `PS_QUERY_TIMEOUT_MS` converted to seconds; any other value is refused at load with a `ServiceConfigurationError` naming both variables | A FalkorDB that accepts the connection and does not answer within the bound raises a driver timeout; it is transient and ends as `GraphUnavailableError` or `committed_apply_pending` with `falkordb` unhealthy, as for the connect timeout | Raise for a legitimately long operation (`GRAPH.COPY`, a digest scan or a replay page of a very large graph); keep it above `PS_QUERY_TIMEOUT_MS` |

A timeout on a write is ambiguous: the server may have run the statement and lost the reply. The retry still converges on the same graph, because applying a logged entry is idempotent (nodes and edges are merged by identity, and a repeated delete is a no-op) and the applied marker moves only after a run completes.

A `GRAPH.COPY` whose reply was lost ends as `GraphApplyError` with the live graphs unchanged, because the real command refuses an existing destination; the catch-up then completes the set.

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/graph_gateway/__init__.py` | Package front door: `MIGRATIONS_DIR`, `GRAPH_LOG_TABLES`, `REPLAY_STATE_LABEL`, `build_default_graph_write_gateway`, and the public gateway, store, model and error types | — |
| `ps-service/src/ps_service/graph_gateway/gateway.py` | `GraphWriteGateway`: `submit_group`, `submit_group_in_transaction`, `submit_multi_graph_group`, `catch_up`, `is_caught_up`, `recover`, `stamp_legacy_edge_identity`, `read_log_position`, `read_persisted_elements`, `replay_graph`, `startup_replay` and `run_startup_replay`, `hold_for_startup_replay`, `stop_replay`, `gated_graphs`, `stop_reconciler`, `check_drift`, `check_all_drift`, `start_drift_monitor`, `stop_drift_monitor`; and `GatewaySettings` | SubmitGroup, SubmitGroupInTransaction, SubmitMultiGraphGroup, Replay, Verify, CaughtUp, IsCaughtUp, Recover, StartupReplay, CheckDrift |
| `ps-service/src/ps_service/graph_gateway/connection.py` | The one FalkorDB connection factory and `/readyz` probe, and the only module that imports the FalkorDB driver: `connect`, `connect_from_config`, `select_graph` (the write-capable `WritableGraph`), `check_connectivity`, `check_connectivity_from_config` (the probe itself is in `connectivity.py`); the per-package `falkordb_client` modules delegate to it | — |
| `ps-service/src/ps_service/graph_gateway/connectivity.py` | The driver-free FalkorDB connectivity probe: `GraphConnectivityError`, `ConnectivityProbe`, `check_connectivity`, `check_connectivity_via`. It records the outcome in `dependency_health`. A reader package probes its read-only connection through it without importing the write-capable factory | — |
| `ps-service/src/ps_service/graph_gateway/key_port.py` | The raw FalkorDB key surface that the swap and the server mark use (`RENAME`, `DELETE`, `EXISTS`, `SET`, a watched pipeline, `GRAPH.COPY`): `raw_connection`, `graph_copy_handle`; also `graph_query_handle`, a bare query handle. `DUMP` and `RESTORE` are left out because some FalkorDB builds corrupt a graph across them | SubmitMultiGraphGroup |
| `ps-service/src/ps_service/graph_gateway/read_only.py` | `ReadOnlyGraph` / `ReadOnlyDatabase` and `open_read_only_database[_from_config]`: a graph handle whose `query` is always the server-side `GRAPH.RO_QUERY`; maps the missing-key reply to an empty result | — |
| `ps-service/src/ps_service/graph_gateway/pending_entries.py` | `count_pending_entries`: one read-only total of graph-log entries written but not yet applied, over its own short-lived bounded connection; records nothing in dependency health (feeds the metrics gauge) | — |
| `ps-service/src/ps_service/graph_gateway/default_gateway.py` | `build_default_graph_write_gateway(config)`; `FalkorDBGraphOpener` and `ReadOnlyGraphOpener`, which connect on first use and do not remember a failed connect; `FalkorDBKeyPort`, the production `GraphKeyPort` over the writer's connection; and `FalkorDBServerMark`, the production `ServerMark` | — |
| `ps-service/src/ps_service/graph_gateway/edge_identity_backfill.py` | `backfill_edge_identity`: stamps every edge that carries no `identity` (a graph written before the gateway) through one `StampEdgeIdentity` group; `scan_unidentified_edges` and `legacy_edge_stamp`, which `replace.py` also uses | — |
| `ps-service/src/ps_service/graph_gateway/swap.py` | `SwapApplier`: copies each leg's graph to a staged key named after the swap set, applies the leg's pending entries to the copy with the shared applier, then renames all staged keys over the live ones in one watched step, and reports the hold time. It never moves an applied marker | SubmitMultiGraphGroup, CaughtUp |
| `ps-service/src/ps_service/graph_gateway/swap_port.py` | `GraphKeyPort` and `KeySwapper`: the narrow seam for copying a graph, discarding keys and swapping staged keys over live ones under a watch. `default_gateway.py` supplies the real port and the tests an in-memory one | SubmitMultiGraphGroup |
| `ps-service/src/ps_service/graph_gateway/server_mark.py` | `ServerMark` and `SERVER_MARK_KEY`: the key on the FalkorDB server that says a PS Service rebuilt its graphs from the log. Without it, startup replay drops and rebuilds every logged graph that is not halfway through a replay, then sets it | StartupReplay |
| `ps-service/src/ps_service/graph_gateway/replace.py` | `expand_leg`: puts the logged primitives that make a leg of a multi-graph group exact ahead of its own, computed from a read of the graph's keys and property names under the graph's lock | SubmitMultiGraphGroup |
| `ps-service/src/ps_service/graph_gateway/system_audit.py` | `record_system_audit`: inserts one `audit_log.audit_events` row for the fixed system actor (`system:ingestion`, issuer `system`) on its own connection and returns its id, so a writer with no principal (the internal-seed ingestion route, Export) has an `audit_event_id` for its groups; fail-closed (`AuditTrailUnavailableError`, HTTP 503). `build_system_audit_recorder` binds it to the configuration | SubmitGroup |
| `ps-service/src/ps_service/graph_gateway/staged_submission.py` | `StagedSubmission`: the in-transaction submission (`complete`, `abort`, context manager) | SubmitGroupInTransaction |
| `ps-service/src/ps_service/graph_gateway/validation.py` | Allow-list and expected-position checks before anything is logged | SubmitGroup, SubmitGroupInTransaction, SubmitMultiGraphGroup |
| `ps-service/src/ps_service/graph_gateway/label_allow_list.py` | The label and relationship-type allow-list, derived from the domain schema and the named exception sets | SubmitGroup, SubmitMultiGraphGroup |
| `ps-service/src/ps_service/graph_gateway/noop_filter.py` | Reads the graph state once, rejects absent targets and drops primitives that change nothing | SubmitGroup, SubmitGroupInTransaction, SubmitMultiGraphGroup |
| `ps-service/src/ps_service/graph_gateway/graph_reader.py` | The batched read of node and edge state behind the filter; the read of every node's and edge's key and property names (`read_graph_shape`) behind a replacing leg; `read_persisted_elements`, the keys of a whole graph | SubmitGroup, SubmitMultiGraphGroup |
| `ps-service/src/ps_service/graph_gateway/entry_codec.py` | Encodes a primitive as a log entry and decodes it back, so apply and replay share one path | SubmitGroup, CaughtUp, Replay |
| `ps-service/src/ps_service/graph_gateway/applier.py` | Applies logged entries to FalkorDB in runs and chunks, advancing the marker after each run | SubmitGroup, SubmitMultiGraphGroup, CaughtUp, Replay |
| `ps-service/src/ps_service/graph_gateway/cypher.py` | The fixed query templates and the point-of-use identifier check | — |
| `ps-service/src/ps_service/graph_gateway/drift.py` | `DriftChecker`: compares a graph with the checkpoint at the head of its log through a read-only handle and logs the finding; `GraphDriftMonitor`: the perpetual thread that runs a pass over every logged graph per interval | CheckDrift |
| `ps-service/src/ps_service/graph_gateway/digest.py` | `canonical_digest` and `DigestSettings`: the order- and id-independent digest of one graph, read in internal-id-cursor chunks and recorded as a checkpoint when a group asks for one | SubmitGroup (requested checkpoint), Verify, CheckDrift |
| `ps-service/src/ps_service/graph_gateway/replay.py` | `GraphReplayer`: rebuilds one graph from the log in position order through the applier, verifies it against the highest checkpoint at or below the head and reports the unverified tail; `classify` decides what a graph needs at service start | Replay, Verify, StartupReplay |
| `ps-service/src/ps_service/graph_gateway/replay_gate.py` | `ReplayGate`: closes a graph to writes (`GraphReplayGatedError`) from the start of its replay until a replay of it completes; a failed replay keeps it closed | SubmitGroup, SubmitGroupInTransaction, CaughtUp |
| `ps-service/src/ps_service/graph_gateway/startup_retry.py` | `retry_through_outage`: tries the startup replay again after a Postgres or FalkorDB outage with a capped, growing wait until it ends or a stop is requested; anything that is not an outage is not retried | StartupReplay |
| `ps-service/src/ps_service/graph_gateway/replay_state.py` | The replay-progress record: one `GraphReplayState` sentinel node inside the graph being rebuilt (position, state, failure kind, verified checkpoint), advanced after each page, removed when the replay completes, and skipped by the digest | Replay, Verify |
| `ps-service/src/ps_service/graph_gateway/exact_floats.py` | The fixed Cypher fragments and `restore_properties`, which read the properties of a node or relationship back with every 64-bit float bit-identical | SubmitGroup, Verify, CheckDrift |
| `ps-service/src/ps_service/graph_gateway/index_manager.py` | Creates the missing per-label `id` indexes at the start of an apply pass or a replay | SubmitGroup, CaughtUp, Replay |
| `ps-service/src/ps_service/graph_gateway/graph_locks.py` | The per-graph in-process lock registry (first in the lock order); `lock_all` takes several graphs' locks in ascending graph name | SubmitGroup, SubmitGroupInTransaction, SubmitMultiGraphGroup, CaughtUp, Replay |
| `ps-service/src/ps_service/graph_gateway/retry.py` | Transient-versus-permanent classification, bounded backoff and the sanitized errors | SubmitGroup, CaughtUp |
| `ps-service/src/ps_service/graph_gateway/reconciler.py` | The background reconciler of pending graphs | CaughtUp |
| `ps-service/src/ps_service/graph_gateway/gateway_log.py` | The gateway's structured log entries and their permitted fields | — |
| `ps-service/src/ps_service/graph_gateway/store.py` | `GraphLogStore` and `PsycopgGraphLogStore`: append a group (cursor-scoped or standalone) or one group per graph in a single transaction (`append_groups_standalone`, graphs ascending, optionally as a swap set whose id the store mints and records on every group), read entries and groups, the legs of a swap set and the first unapplied swap group of a graph (`read_swap_set`, `read_pending_swap_group`), graphs with pending entries, applied marker, digest checkpoints; no update or delete of log rows | Store behaviour behind SubmitGroup, CaughtUp, Recover, Replay and Verify (checkpoints are read for verification and recorded on request) |
| `ps-service/src/ps_service/graph_gateway/models.py` | Typed drafts and records for entries, groups, markers and checkpoints; the seven mutation primitives (`UpsertNode`, `UpsertEdge`, `MergeProperty`, `RemoveProperty`, `DeleteNode`, `DeleteEdge`, `StampEdgeIdentity`), `MutationGroup`, `GroupOutcome`, the multi-graph `MultiGraphGroup`, `GraphLeg` and `MultiGraphOutcome`, `CatchUpResult`, `RecoveryResult` | — |
| `ps-service/src/ps_service/graph_gateway/payloads.py` | Canonical payload encoding and hashing | — |
| `ps-service/src/ps_service/graph_gateway/errors.py` | `GraphLogUnavailableError`, `GraphUnavailableError`, `GraphApplyError`, `GraphApplyBlockedError`, `GraphLogPersistenceError`, `GraphLogPayloadError`, `GraphLogEntryDecodeError`, `GraphWriteRejectedError`, `UnlistedNameError`, `MissingTargetError`, `StaleGraphStateError`, `UnexpectedGraphReplyError`, `GraphDigestError`, `GraphReplayError`, `GraphDigestMismatchError`, `GraphLogGapError`, `GraphLogCorruptEntryError`, `GraphReplayGatedError`, `GraphReplayUnverifiableError`, `GraphReplayStoppedError`, `StagedSubmissionClosedError`, `StagedGroupNotCommittedError`, `SwapNotConfiguredError`, `SwapConflictError` | — |
| `ps-service/src/ps_service/graph_gateway/provision.py` | Operator command `python -m ps_service.graph_gateway.provision` (admin credential; run by the Helm Job): applies the pending ordinary, `graph_gateway` and `audit_integrity` migrations | Persistence: ApplyPrivilegedMigrations |
| `ps-service/src/ps_service/graph_gateway/migrations/0001_graph_mutation_log.sql` | The `graph_log` schema, tables, ownership, grants, checks and triggers | — |
| `ps-service/src/ps_service/graph_gateway/migrations/0002_group_swap_set.sql` | A nullable `swap_set_id` on each logged group, with a partial index, so recovery can tell which graphs a swap group belongs with. The column is additive, so a rollback of the image leaves it in place | — |
| `ps-service/src/ps_service/main.py` | `_start_graph_replay_at_startup` builds the gateway in the lifespan and starts its startup replay in the background. It starts the drift monitor when the replay has ended, and stops the drift monitor, the replay and the reconciler at shutdown. The ingestion routes and the MCP tools write through the gateway built here. It also holds the read gate | StartupReplay, CheckDrift |
| `ps-service/tests/graph_gateway/equivalence_harness.py` | Test-side harness: writes one curated artifact by a reference path and the gateway path and compares the two graphs by canonical digest. On a difference it reports digests and per-kind counts of differing elements (hashes, never content). `SyntheticWriter` is a stand-in writer with both paths. The equivalence tests of the real writers are beside their components, for example `ps-service/tests/domain_mapper/test_persist_equivalence.py`, `ps-service/tests/change_monitor/test_succession_equivalence.py` and `ps-service/tests/export/test_embedding_equivalence.py` | — |

## Actions

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| SubmitGroup | Accept one transaction group from a writer, record it in the mutation log, then apply it to the graph | No (internal call — the writer has already authenticated and authorized its own command) | n/a | Every label and relationship type named is on the allow-list; the group carries the identifier of its causing command, if an Audit event records it; the graph is not closed or blocked and every earlier entry of the graph has been applied; every edge endpoint and merge target exists; a writer's expected position still holds | The group is recorded in the log and applied to FalkorDB, with its first and last position reported; or recorded and reported "committed, apply pending" (not an error); or, when no entry changes the graph, nothing is recorded and the group is reported unchanged | Appends entries to the mutation log (`ps_state`); writes to FalkorDB; advances the applied marker; records a digest checkpoint when the group asks for one; records the health of FalkorDB and PS state Postgres in Dependency Health | PS state Postgres, FalkorDB | Not yet set | Not by key: a repeat that changes nothing is not recorded, any other submission is a new group | Rejected before anything is logged (off-allow-list names, absent targets, stale expected position); if the log cannot accept the group, or the graph store cannot be reached before the commit, it fails closed with nothing logged or applied; if FalkorDB is unavailable after the commit the caller is told "committed, apply pending"; if FalkorDB refuses a recorded entry the caller receives the apply-refused error and the graph is blocked (see Outcomes) |
| SubmitMultiGraphGroup | Accept one group spanning two or more graphs from a writer, record every graph's entries in one transaction, then apply them, entry by entry or by swap | No (internal call) | n/a | As SubmitGroup, evaluated for every graph before anything is recorded; each graph named once; the identifier of the causing command is required; a swap needs a gateway built with a key port | Every graph's entries are recorded in one transaction and applied (by swap, none-or-all visible); the outcome reports each graph's positions and status | Records the entries of every graph that changes; applies them in ascending graph order or swaps them in together; otherwise as SubmitGroup | PS state Postgres, FalkorDB | Not yet set | As SubmitGroup | A refusal on any graph rejects the whole group with nothing logged. Applied by swap, a set that cannot complete is committed, apply pending as a whole and is completed as one unit on recovery; a failed swap blocks the set's graphs until CaughtUp or a restart retries it. Applied in place, each graph has its own status, and after a refused entry the graphs not yet applied wait for recovery |
| SubmitGroupInTransaction | Accept one group on the writer's own open database transaction, so the group and the writer's Audit row commit or roll back together; the writer commits, then completes the submission to apply the group | No (internal call) | n/a | As SubmitGroup, and the writer's Audit row is recorded on the same transaction as its last write; at most one such submission per transaction | The group is recorded with the writer's commit; completing the submission afterwards applies it and reports the outcome as SubmitGroup does; if the writer rolls back, or abandons the submission, nothing is recorded and nothing is applied | Holds the graph's submission order until the submission is completed, aborted or abandoned; otherwise as SubmitGroup | PS state Postgres, FalkorDB | Not yet set | No | A refusal (rejected, graph unavailable, blocked, closed) frees the graph before the error is raised; completing a submission whose transaction did not commit is refused with `StagedGroupNotCommittedError` and applies nothing; a second completion raises `StagedSubmissionClosedError` |
| Replay | Rebuild a graph by applying its log from the beginning, or resume an interrupted rebuild from its progress record | No (internal call) | n/a | The graph's log is available | The graph reflects the log up to its last position, its applied marker equals that position, the progress record is removed, and the graph is open for writes again | Rewrites the graph in FalkorDB from the log; keeps a progress record inside the graph until it completes | PS state Postgres, FalkorDB | Not yet set | Yes (the same log always yields the same graph) | Fails closed: if the log has a gap or holds an entry that does not decode, or the rebuilt graph differs from its checkpoint, a typed error names only the graph and the position, the graph stays closed to writes and is listed as gated. If the log or FalkorDB cannot be reached, the error is raised and the graph stays closed as incomplete, not listed as gated; a later replay resumes. A partly rebuilt graph is never reported as caught up. A replay asked to stop (service shutdown) stops between two pages and leaves a record a later replay resumes from |
| CheckDrift | Compare a graph's live canonical digest with the digest checkpointed at the head of its log, and log an alert when they differ | No (internal call, run by the gateway's own monitor) | n/a | The graph is open, no write to it is in progress, it is caught up with its log and has a checkpoint at its head; otherwise the check is skipped or logged `no_baseline` | One log entry (`ok`, `no_baseline`, `skipped` with a reason, `failed`); a difference is the alert `failed` / `GraphDriftDetected` naming the graph, the position and both digests | Reads the whole graph, read-only; writes only log entries; never repairs; reading the log records the health of PS state Postgres, and FalkorDB is not marked | FalkorDB, PS state Postgres | Not yet set | Yes | Never raises: any error is logged `failed` with its class and the next pass tries again; a graph being written to is skipped, never waited for |
| Verify | Compare the canonical digest of a replayed graph with a recorded digest checkpoint | No (internal call, part of Replay) | n/a | A digest checkpoint exists for the graph at or below its last position | A match is reported; the graph content and the log are unchanged. The highest checkpoint at or below the last position is used, and the entries after it are reported as unverified | Notes the verified position in the progress record; never records a digest checkpoint | PS state Postgres, FalkorDB | Not yet set | Yes | A mismatch is reported as a failure of deterministic replay and never repaired silently; a resumed replay that went past its checkpoint without comparing is refused as unverifiable |
| CaughtUp | Apply the log entries beyond a graph's applied marker, for example after FalkorDB recovers or the process restarts; when the next entries belong to a group spanning graphs, complete the whole set on every graph of the group | No (internal call) | n/a | The graph is not closed by a replay | The applied marker equals the last recorded position, and a graph blocked by a refused entry is unblocked | Applies pending entries to FalkorDB in sequence order; advances the applied marker | PS state Postgres, FalkorDB | Not yet set | Yes (nothing pending means nothing applied) | While FalkorDB stays unavailable the entries remain pending, the result says the graph is not caught up, and the writers' groups stay "committed, apply pending"; a refused entry is raised as the apply-refused error and the graph stays blocked; an unreadable log is raised as `GraphLogUnavailableError` |
| IsCaughtUp | Report whether every committed entry of a graph has been applied | No (internal call) | n/a | None | True only when the applied marker equals the last recorded position and the graph is not closed by a replay | None (read-only) | PS state Postgres | Not yet set | Yes | Fails closed: when the log cannot be read it raises `GraphLogUnavailableError` and never reports the graph as caught up |
| Recover | Find every graph whose log is ahead of its applied marker and apply the entries it owes, as a public call; the service start uses StartupReplay instead | No (internal call) | n/a | The PS state store is configured | Every graph that could be applied is caught up; the others are reported as still gated | As CaughtUp for each lagging graph; starts the background reconciler only if a graph is still pending | PS state Postgres, FalkorDB | Not yet set | Yes | One graph never stops the others: a graph whose FalkorDB is down is reported as gated and is retried in the background, and a graph with a refused entry stays blocked. If the log cannot be read to find the lagging graphs, `GraphLogUnavailableError` is raised |
| StartupReplay | At service start, look at every logged graph and rebuild, resume or catch up the ones that need it, while every graph is closed to writes and the service reports not ready. On a FalkorDB server without the rebuilt-from-log key, drop and rebuild every logged graph that is not halfway through a replay, then set the key | No (internal call by the Process Harness) | n/a | The PS state store is configured | Every logged graph is dealt with: rebuilt, resumed, caught up or left alone, and open for writes; a graph whose replay failed stays closed and is listed as gated; the service reports ready | As Replay or CaughtUp for each graph that needs it; none for a graph that is whole; on an unmarked server, deletes each logged graph before its rebuild and sets the key at the end | PS state Postgres, FalkorDB | Not yet set | Yes (a second run finds every healthy graph whole) | Never blocks the service from starting its health check: the work runs in the background, the readiness check reports the dependency `graph_replay` as unhealthy until it ends, and a request that could read a graph is answered `503`. An outage of PS state Postgres or FalkorDB is tried again with a capped, growing wait and no limit on the number of tries, each try resuming from the progress records; the retrying ends when the service stops. Anything that is not an outage is not tried again. A failure of one graph never stops the others |

## Sequence: SubmitGroup

All eight [writers](#writers) follow this sequence; Restore submits a set, shown in the next diagram. A run that executes extraction or derivation logs its groups under the run's audit event, a system-actor `ingestion_run.submit` row recorded once per run before the first graph write (a resume or repair that starts at extraction or derivation records it too). The diagram leaves out log entries and the replay (see [Replay](#replay)).

```mermaid
sequenceDiagram
    participant Writer
    participant GW as Graph Write Gateway
    participant Log as Mutation log (ps_state)
    participant DB as FalkorDB

    Writer->>GW: SubmitGroup(transaction group)

    alt the graph is closed by a replay or blocked by a refused entry
        GW-->>Writer: closed or blocked (nothing logged)
    else a label or relationship type is off the allow-list, a target is missing, or the expected position is stale
        GW-->>Writer: rejected (nothing logged)
    else the mutation log or the graph store cannot be reached before the commit
        GW-->>Writer: sanitized error (fail closed: nothing logged, nothing applied)
    else no entry changes the graph
        GW-->>Writer: unchanged (nothing logged)
    else group accepted
        GW->>Log: commit group
        Log-->>GW: committed
        GW->>DB: apply group
        alt FalkorDB available
            DB-->>GW: applied
            GW-->>Writer: committed and applied
        else FalkorDB unavailable
            GW-->>Writer: committed, apply pending (not an error)
            Note over GW,DB: later, the reconciler or CaughtUp applies the pending entries on recovery
        else FalkorDB refuses an entry
            GW-->>Writer: apply refused (error, the graph is blocked)
        end
    end
```

## Sequence: SubmitMultiGraphGroup

Restore submits its native, baseline and single-tenant legs as one group applied by swap. Nothing is recorded unless every leg passes; a reader sees none or all of the instrument; an interrupted apply is completed as one unit.

```mermaid
sequenceDiagram
    participant Writer
    participant GW as Graph Write Gateway
    participant Log as Mutation log (ps_state)
    participant DB as FalkorDB

    Writer->>GW: SubmitMultiGraphGroup(legs, audit event, apply by swap)

    alt any leg is closed, blocked, off the allow-list, has a missing target or a stale position
        GW-->>Writer: rejected (nothing logged on any graph)
    else the mutation log or the graph store cannot be reached before the commit
        GW-->>Writer: sanitized error (fail closed: nothing logged, nothing applied)
    else no leg changes its graph
        GW-->>Writer: unchanged (nothing logged)
    else every leg accepted
        GW->>Log: commit all legs in one transaction
        Log-->>GW: committed
        GW->>DB: build each graph's staged copy from its logged entries
        GW->>DB: swap all staged copies in together
        alt swap completes
            DB-->>GW: visible on every graph
            GW-->>Writer: committed and applied (per-graph positions)
        else FalkorDB unavailable
            GW-->>Writer: committed, apply pending for every graph (not an error)
            Note over GW,DB: later, the reconciler or CaughtUp completes the whole set as one unit
        else another client keeps changing a live graph
            GW-->>Writer: committed, apply pending for every graph (the graphs are blocked)
            Note over GW,DB: later, CaughtUp or a restart completes the whole set as one unit
        else FalkorDB refuses a copy or an entry
            GW-->>Writer: apply refused (error, the graphs are blocked)
        end
    end
```
