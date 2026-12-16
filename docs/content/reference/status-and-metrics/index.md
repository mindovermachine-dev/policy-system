---
title: Status and metrics
description: The status endpoint, the probes and the Prometheus metrics of PS Service.
---

## Endpoints

| Endpoint | For | Through the Ingress | Login |
| --- | --- | --- | --- |
| `/status` | Monitors, `ps-cli` and operators | Yes | Optional. A login adds detail. |
| `/livez` | The kubelet | No | Ignored |
| `/readyz` | The kubelet | No | Ignored |
| `/metrics` | Prometheus | No | None |

### What `/status` reveals

`GET /status` answers `200` while PS Service serves, so read the state from the body.

| Field | Given to | Value |
| --- | --- | --- |
| `status` | Everyone | `ready` or `not_ready`, the same as the readiness probe |
| `version` | Everyone | The installed version of PS Service |
| `unhealthy_dependencies` | Callers with a valid access token | The names of unhealthy dependencies |
| `gated_graphs` | Callers with a valid access token | The names of [gated graphs](../../operate/graphs/#repair-a-gated-graph) |

Any verified user gets the detail, and no role is needed. A bad token is not an error: the caller gets the two public
fields, and never a `401`. The same happens when the token cannot be verified within
`PS_SERVICE_READY_REPROBE_DEADLINE_SECONDS`.

Under the local-test bypass, nobody gets the detail. Read the log of the startup instead.

`ps-cli get health` sends your login. To read the detail by hand:

```bash
curl -s -H "Authorization: Bearer $ACCESS_TOKEN" https://ps.test:30443/status
```

`/status` reports what PS Service has recorded. It does not contact a dependency. [Metrics](#metrics) give only the
number of unhealthy dependencies, not their names.

### Probes

| Probe | Answers |
| --- | --- |
| `/livez` | `200` `{"status": "alive"}` |
| `/readyz` | `200` `{"status": "ready"}` or `503` `{"status": "not_ready"}` |

A `/readyz` call can check an unhealthy FalkorDB or state Postgres again. See
[Readiness checks](../service-limits/#readiness-checks).

## Metrics

`GET /metrics` on the service port gives metrics in the Prometheus text format. Prometheus, Grafana Agent and the
`prometheus` receiver of an OpenTelemetry Collector can read it.

:::caution[Keep `/metrics` inside the cluster]
`/metrics` is anonymous and in-cluster only: any pod that can reach the service port can read it. The chart ingress has
no route for it and answers `404`. Deny `/metrics` on any Ingress that you write yourself. Do not expose the service with
NodePort or LoadBalancer.
:::

| Property | Behaviour |
| --- | --- |
| During a graph rebuild at startup | Answers `200` |
| Service type | `ClusterIP` by default. With `ingress.enabled=true`, the chart does not render for any other type. |
| Content | No dependency names, no graph names, no error text, and no user, document or run ids. Labels have fixed values. Route labels are route templates. |
| Effect on dependencies | A scrape does not probe them |
| A metric whose source fails or times out | Left out of that scrape. The others are still served. |

### Registered metrics

| OpenTelemetry name | Prometheus name | Type | Labels | Meaning |
| ------------------ | --------------- | ---- | ------ | ------- |
| `http.server.request.duration` | `http_server_request_duration_seconds` (`_bucket`, `_count`, `_sum`) | Histogram, seconds | `http.request.method` (as `http_request_method`), `http.route` (as `http_route`), `http.response.status_code` (as `http_response_status_code`) | Request count and latency per route. The route is the route template, such as `/ingestions/{run_id}`, or `__unmatched__` when no route matches; a method outside the standard set is `_OTHER`. Requests answered by the replay gate (503) or by authentication (401) are counted too. |
| `ps_service.dependencies.unhealthy` | `ps_service_dependencies_unhealthy` | Gauge, dependencies | `gating` (`true` or `false`) | Aggregate count of unhealthy dependencies, always two series: `gating="true"` for the dependencies that gate `/readyz` (FalkorDB, PS state Postgres, graph replay) and `gating="false"` for the others (LLM Interface, Cellar/ELI, Passkey Signing Postgres). Each is `0` when healthy. It reads the dependency-health registry that `/readyz` and `/status` read, with no probe, and carries no dependency name; the names stay behind authenticated `/status`. |
| `ps_service.ingestion.runs` | `ps_service_ingestion_runs_total` | Counter, runs | `outcome` (`succeeded` or `failed`) | Ingestion runs that reached a terminal state, counted once per run by the call that wrote the terminal row. A run completed by a status poll because its worker was gone (interrupted) counts as `failed`; a run whose terminal write failed or lost the race to another writer counts nothing. The label never carries a run id or instrument id. Counts restart at zero when the service restarts. |
| `ps_service.ingestion.run.duration` | `ps_service_ingestion_run_duration_seconds` (`_bucket`, `_count`, `_sum`) | Histogram, seconds | `outcome` (`succeeded` or `failed`) | Run duration for the same runs as the counter above: from the start of the background worker to its terminal write, or, for an interrupted run, from submission to the status poll that completed it. Buckets run from 1 second to 1 hour. |
| `ps_service.graph_log.pending_entries` | `ps_service_graph_log_pending_entries` | Gauge, entries | none | One total of graph mutation log entries that are written but not yet applied, summed over all graphs; no graph name is exposed (per-graph detail stays behind authenticated `/status`). It is read from PS state Postgres with a read-only query on its own short-lived connection, never through the graph log store, so a scrape does not change the Postgres health `/readyz` and `/status` report. The value is cached for 15 seconds, and a failure is cached too, so a scrape loop does not load a degraded Postgres. The series is omitted while Postgres is unreachable, unconfigured, or slower than the 5 second deadline; the other metrics are still served. |

### Scrape configuration

Replace `<release>` with the name of the Helm release.

Prometheus:

```yaml
scrape_configs:
  - job_name: ps-service
    metrics_path: /metrics
    static_configs:
      - targets: ["<release>-ps-service:8000"]
```

OpenTelemetry Collector:

```yaml
receivers:
  prometheus:
    config:
      scrape_configs:
        - job_name: ps-service
          metrics_path: /metrics
          static_configs:
            - targets: ["<release>-ps-service:8000"]
```
