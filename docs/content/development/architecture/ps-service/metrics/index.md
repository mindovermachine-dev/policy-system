---
title: Metrics
description: Operational metrics in the Prometheus format.
---

Metrics collects the operational metrics of PS Service and serves them at `GET /metrics` in the Prometheus text format. [Process Harness](../process-harness/) builds it, gives it its data sources and mounts the route. The metrics themselves are listed in [Status and metrics](../../../../reference/status-and-metrics/#registered-metrics).

## Domain Concepts

None — shared infrastructure utility.

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python package) | OpenTelemetry Metrics SDK, FastAPI | Python 3.14 | `ps-service/src/ps_service/metrics/` | `ps_service.metrics` |

### Instruments

Instruments are created only through the OpenTelemetry Metrics API, from one catalog (`METRIC_CATALOG`). A second metric reader, for example an OTLP push exporter, can therefore be added without touching a call site.

`exposition.py` is the single module that imports `prometheus_client`, because the OpenTelemetry Prometheus exporter has no text renderer. It only renders the scrape body, from a private registry.

### Access

`/metrics` is anonymous. It is exempt from the startup replay gate and from REST authentication, like `/livez`, `/readyz`, `/status` and the enrolment done page `/enrolled`. The chart ingress has no route for it, so it is reachable in-cluster only.

### Labels

Labels are free of content, and nothing that an anonymous `/status` withholds is exposed:

- The route label is a route template or the fixed `__unmatched__`.
- A method outside the standard set is `_OTHER`.
- The dependency gauge carries only `gating`.
- The ingestion metrics carry only `outcome` (`succeeded` or `failed`).
- The pending-entries gauge is one total without a label.

### Data sources

Data sources are read-only and bounded, and a scrape never changes a dependency's recorded health.

- The dependency gauge reads the Dependency Health registry. It does not probe.
- The pending-entries total comes from PS state Postgres, over its own short-lived connection with a 2 s connect timeout and a 2 s statement timeout.
- That total sits behind a 15 s cache and a 5 s deadline. A failure is cached as well, so scrapes do not load a Postgres that is down.
- A source that fails or exceeds its deadline is left out of that scrape. The others are still served.

### Recording

- The metrics middleware is the outermost HTTP middleware, so replay-gate 503s and authentication 401s are counted. A request that never gets a response is not.
- MCP Interface records the outcome of an asynchronous ingestion run through a process slot. Only the call that wrote the terminal run row records it, so each run counts once. Other ingestions, such as `POST /ingestions`, are not counted.

### Boundaries

The component imports no feature package. The `leaf-foundations` import-linter contract and a test enforce this.

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/metrics/catalog.py` | `MetricSpec` and `METRIC_CATALOG`, the single list of registered metrics | CollectMetrics |
| `ps-service/src/ps_service/metrics/instruments.py` | Creates the catalog's instruments through the OpenTelemetry API | CollectMetrics |
| `ps-service/src/ps_service/metrics/provider.py` | `build_metrics`, `MetricsHandle`: the meter provider, resource (service name and version only) and observable gauges | CollectMetrics |
| `ps-service/src/ps_service/metrics/observers.py` | Gauge callbacks wrapped so a failing source is logged once (class name only) and omitted | CollectMetrics |
| `ps-service/src/ps_service/metrics/sources.py` | `TtlCachedSource` (single-flight, deadline, cached success and failure) and the pending-entries bounds | CollectMetrics |
| `ps-service/src/ps_service/metrics/recorder.py` | Process slot through which ingestion records a run outcome and duration | CollectMetrics |
| `ps-service/src/ps_service/metrics/http_middleware.py` | Pure ASGI middleware recording `http.server.request.duration` per route template | CollectMetrics |
| `ps-service/src/ps_service/metrics/exposition.py` | The only `prometheus_client` importer: renders the Prometheus text body | ExposeMetrics |
| `ps-service/src/ps_service/metrics/router.py` | `build_metrics_router`: `GET /metrics`, hidden from the OpenAPI schema | ExposeMetrics |
| `ps-service/src/ps_service/metrics/errors.py` | `MetricsConfigurationError` for a catalog or observer mismatch; `SourceDeadlineExceededError`, logged when a source misses its deadline | — |
| `ps-service/src/ps_service/metrics/__init__.py` | Package front door — re-exports only | — |

## Actions

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| CollectMetrics | Gather the current value of every registered metric for one scrape | No (internal call) | n/a | The app built its metrics handle | Every metric whose source answered is included | Reads the Dependency Health registry; may read PS state Postgres once per cache window | PS state Postgres (read-only, bounded) | At most 5 s (the source deadline); typically < 50ms | Yes | A failing or slow source is logged once per refresh with its error class and omitted; never raised to the scraper |
| ExposeMetrics | Serve the Prometheus text exposition at `GET /metrics` | No — anonymous by decision; exempt from authentication and the replay gate; in-cluster only (denied at the chart ingress) | n/a | None | `200` with the exposition body, also while the graph replay is running | None | None | At most 5 s (see CollectMetrics) | Yes | Never raises: a failed metric source is omitted and the response stays `200` |
