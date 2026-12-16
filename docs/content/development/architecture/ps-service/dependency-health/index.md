---
title: Dependency Health
description: Records whether each dependency worked the last time it was called.
---

Dependency Health is an in-memory registry of whether each external dependency worked the last time it was called. Components that call a dependency write to it; [Process Harness](../process-harness/) reads it to answer `/readyz` and `/status`.

## Domain Concepts

None — shared infrastructure utility.

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python package) | None | Python 3.14 | `ps-service/src/ps_service/dependency_health/` | `ps_service.dependency_health` |

### Tracked dependencies

| Name | Dependency | Recorded by |
|---|---|---|
| `falkordb` | FalkorDB | Components that read or write a graph, and the connectivity check |
| `state_postgres` | PS state Postgres | The connectivity check of Persistence, and the stores of Audit, Graph Write Gateway, Runtime Config and Ingestion Runs |
| `graph_replay` | Startup replay of the graph mutation log | Process Harness and its replay task |
| `llm_interface` | LLM Provider | LLM Interface |
| `cellar_eli` | Cellar/ELI | Ingestion's Cellar/ELI Adapter and Regulatory Change Monitor |
| `passkey_signing_postgres` | Passkey-signing Postgres | The connectivity check of Passkey Signing |

### Rules

- The registry is process-wide and not part of `app.state`. Most callers that record an outcome (Ingestion, the Cellar/ELI Adapter, LLM Interface) run outside any FastAPI request and have no `app.state` to write into.
- The registry never probes a dependency. It only records the outcome of a call that a component makes anyway, such as a FalkorDB write, an LLM Provider call or a Cellar/ELI fetch. The startup probes and the `/readyz` re-probe are calls by Process Harness, and the connectivity check that runs records its own outcome.
- A later successful call marks a dependency healthy again, without a restart.
- A dependency with no recorded outcome counts as healthy. This matters only before the first real call or startup probe.
- `graph_replay` is the exception to "last call": it is unhealthy from before the first request until the startup replay has ended.

Process Harness also reads the registry for the replay gate and for the unhealthy-dependency gauge of [Metrics](../metrics/). It does not own the registry.

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/dependency_health/registry.py` | The registry itself and the dependency names: `mark_healthy`, `mark_unhealthy`, `is_healthy`, `all_healthy` | MarkDependencyHealthy, MarkDependencyUnhealthy, IsDependencyHealthy |
| `ps-service/src/ps_service/dependency_health/__init__.py` | Package front door — re-exports only | — |

## Actions

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| MarkDependencyHealthy | Record that a named dependency's most recent call succeeded | No (internal call) | n/a | None | That dependency reads as healthy | Updates the in-memory registry | None | < 1ms | Yes | n/a |
| MarkDependencyUnhealthy | Record that a named dependency's most recent call failed | No (internal call) | n/a | None | That dependency reads as unhealthy until the next MarkDependencyHealthy | Updates the in-memory registry | None | < 1ms | Yes | n/a |
| IsDependencyHealthy | Report whether one (or every) named dependency's most recent recorded outcome was a success | No (internal call) | n/a | None | None | None | None | < 1ms | Yes | n/a |
