---
title: Query Engine
description: Runs read-only Cypher queries.
---

Query Engine runs read-only Cypher queries against the compliance graph and returns the rows as a plain table. [MCP Interface](../mcp-interface/) is its only caller: the `run-cypher` and `check-instrument-ingestion-status` tools call it in-process.

## Domain Concepts

None — reads across all concepts, owns none.

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python package) | None | Python 3.14 | `ps-service/src/ps_service/query_engine/` | `ps_service.query_engine` |

**Implementation Guidance:**
- A query passes three steps in order: the write-clause guard, the seed check, then the query itself. The first one that fails ends the call with an exception, and the later steps do not run.
- The guard and the execution logic live only here. MCP Interface calls `execute_cypher_query` in-process (no `subprocess`) and never repeats the guard.
- Both a query timeout and a result-size cap are enforced here. `PS_FALKORDB_SOCKET_TIMEOUT_SECONDS` must exceed the query timeout (refused at load otherwise), so the server's abort always arrives before the client gives up on the socket.
- Values supplied by a client go through the `params` argument, never into the query text.

### Read-only enforcement

Two layers keep a query from writing:

- **Textual guard.** `is_write_clause` rejects a query that contains `CREATE`, `MERGE`, `DELETE`, `SET`, `REMOVE`, `DROP` or `FOREACH` as a whole word, in any letter case. It is a cheap first layer. It also rejects a read query that only mentions such a word, for example in a string literal.
- **Server-side call.** Every query is sent through the gateway's `ReadOnlyGraph`, which calls the FalkorDB server's `GRAPH.RO_QUERY`. The server refuses a write that slips past the textual guard. This is the boundary available today; FalkorDB ACL users with separate read and write credentials are a separate decision.

### Unseeded graph

Before the caller's query, the engine counts the nodes of the graph. A graph with no nodes raises `GraphUnseededError`, so that a caller can tell an empty graph from a query that matches nothing.

`GRAPH.RO_QUERY` on a graph key that does not exist answers with an error, where `GRAPH.QUERY` answers an aggregate with zero. `ReadOnlyGraph` maps exactly that reply to an empty result, so a graph that does not exist raises `GraphUnseededError` too.

### Limits

| Setting | Default | Enforced by | Effect |
|---|---|---|---|
| `PS_QUERY_TIMEOUT_MS` | 5000 | FalkorDB, through the native `timeout` parameter of `graph.query()` | The server aborts a slow query. Nothing is cancelled on the client side |
| `PS_QUERY_ROW_CAP` | 1000 | `execute_cypher_query`, after the query completes | Only the first N rows are returned |

- The caller passes both limits to `execute_cypher_query`. They have no default there, so no caller can run an unbounded query by omission.
- The timeout covers the caller's query, not the seed check. The seed check passes no timeout, so on the client side only the socket timeout bounds it.
- The row cap never uses FalkorDB's `RESULTSET_SIZE` (`GRAPH.CONFIG SET`). That setting covers the whole instance and would silently affect the reads of `company_merge` and `domain_mapper` during ingestion.
- `QueryResult.truncated` tells a caller whether more rows existed. `row_count` counts the rows returned, not the rows the database produced.

### Results and logging

- A whole node or relationship in the result (`RETURN r, rel`) is converted to a JSON-serializable object with its id, labels or relation, and properties.
- Each call emits one log entry with the outcome `succeeded`, `rejected`, `unseeded`, `failed` or `timeout`, the duration and, on success, the row count. The query text is never logged, because it can hold personal data.

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/query_engine/__init__.py` | Package front door, re-exports `execute_cypher_query`, `QueryResult`, `WriteClauseRejectedError`, `GraphUnseededError`, `QueryEngineExecutionError` | — |
| `ps-service/src/ps_service/query_engine/errors.py` | `WriteClauseRejectedError`, `GraphUnseededError`, `QueryEngineExecutionError` | — |
| `ps-service/src/ps_service/query_engine/models.py` | `QueryResult(columns, rows, row_count, truncated)` — the generic tabular-result envelope | — |
| `ps-service/src/ps_service/query_engine/falkordb_client.py` | `connect`/`connect_from_config`/`select_graph` over the gateway's `ReadOnlyGraph` (it imports no driver), `GraphHandle`/`GraphQueryResult` aliases | — |
| `ps-service/src/ps_service/query_engine/cypher_query.py` | `_WRITE_CLAUSE` guard, `is_write_clause`, `execute_cypher_query` — the guard/execution core | `ExecuteCypherQuery` |

## Actions

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| ExecuteCypherQuery | Execute a read-only Cypher query against the graph and return raw tabular results. Whether they carry provenance (`source_ref`, node ids) depends on what the caller's `RETURN` clause selects; this action adds none | No (internal call, not directly network-reachable; see [MCP Interface](../mcp-interface/) for the network-facing check) | None of its own; read-only for every caller (see [Read-only enforcement](#read-only-enforcement)) | The query is syntactically valid Cypher with no write clause, and the graph has at least one node | Returns `QueryResult`: `columns`, `rows`, `row_count` and `truncated` | None on the graph; one log entry. The engine writes no audit row; the MCP `run-cypher` tool writes the `query.cypher` row | FalkorDB | Goal: < 2s, not load-tested. Enforced bound on the caller's query: `PS_QUERY_TIMEOUT_MS` | Yes | Raises `WriteClauseRejectedError` before anything is sent to FalkorDB, `GraphUnseededError` before the caller's query runs, or `QueryEngineExecutionError` with FalkorDB's own message (a timeout included). MCP Interface returns each to its client as `error[<code>]: <message>`, never as a stack trace |

## Sequence: answer a query

*Every action below may also emit a log entry to Logging; only the run-ID binding is diagrammed, to keep the flow focused on business data.*

```mermaid
sequenceDiagram
    participant Skill as PS Question Skill
    participant MCP as MCP Interface
    participant QE as Query Engine
    participant DB as FalkorDB
    participant Logging

    Skill->>MCP: HandleMcpToolCall(cypher query)
    MCP->>Logging: BindRunContext(run_id)
    MCP->>QE: ExecuteCypherQuery

    alt write-clause query (CREATE/MERGE/DELETE/SET/REMOVE/DROP/FOREACH)
        QE-->>MCP: WriteClauseRejectedError (nothing sent to FalkorDB)
        MCP-->>Skill: error: <message>
    else read-only query
        QE->>DB: count nodes
        DB-->>QE: node count
        alt graph has no nodes
            QE-->>MCP: GraphUnseededError
            MCP-->>Skill: error: <message>
        else graph has content
            QE->>DB: execute MATCH/RETURN
            DB-->>QE: columns, rows
            QE-->>MCP: {columns, rows, row_count, truncated}
            MCP-->>Skill: {columns, rows, row_count, truncated}
        end
    end
```
