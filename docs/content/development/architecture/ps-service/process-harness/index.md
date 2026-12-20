---
title: Process Harness
description: Startup, shutdown and the health endpoints.
---

Process Harness starts and stops PS Service. It resolves the configuration once, builds the one FastAPI application that serves the REST API, the MCP endpoint and the signing pages, and answers the orchestrator's health probes.

## Domain Concepts

None — shared infrastructure utility; the process composition root.

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python module) | FastAPI, uvicorn | Python 3.14 | `ps-service/src/ps_service/main.py`, `ps-service/src/ps_service/__main__.py`, `ps-service/src/ps_service/gating_reprobe.py` | `ps_service.main` |

### Application assembly

`create_app` is a factory and builds one application for one port. It mounts:

- the `ps_service.api` REST router, which includes `GET /status`
- the signing-ceremony router of Passkey Signing
- the [Metrics](../metrics/) router
- the MCP Interface transport at `/mcp`
- its own routes `/livez`, `/readyz` and the `/.well-known/` metadata

The harness has no readiness relationship with Domain Mapper, Company Merge, Query Engine, MCP Interface or Regulatory Change Monitor. `main.py` itself imports only MCP Interface of these. The pipeline stage entry points are imported function-locally, in `build_default_pipeline_dependencies`.

### Startup

`create_app` fails closed, before anything is bound, when a required setting is missing:

| Required | Exempt under the local-test bypass |
|---|---|
| Authentication issuer and audience | Yes |
| Bootstrap owner subject and issuer | Yes |
| `PS_PUBLIC_URL` | Yes |
| Authentik API token and base URL | No |

The lifespan then runs these steps in order, before the first request:

1. It refuses a non-loopback bind under the local-test bypass.
2. It configures Logging and logs the startup warnings.
3. It checks that every `INGESTION_REQUIRED_CONFIG_FIELDS` value is set. A missing one is logged and keeps the pod not ready, but does not stop the process.
4. It applies the passkey-signing migrations. A failure is a logged warning.
5. It applies the PS state Postgres migrations and verifies the privileged ones. A failure is fatal.
6. It starts the replay of the graph mutation log in the background.
7. It probes every tracked dependency once. A failure is a logged warning.

Step 5 is fatal because a service that cannot bring its own schema up to date must not look healthy. An unreachable or silent PS state Postgres fails it within `PS_STATE_POSTGRES_CONNECT_TIMEOUT_SECONDS`. Without a configured state Postgres host, steps 5 and 6 are skipped and the pod stays not ready.

### Status surfaces

- `/status` is the only client-facing status surface: ps-cli, external monitors and operators read the version, the readiness and, with a verified bearer token, the dependency and graph detail there, through the Ingress.
- `/livez` and `/readyz` are orchestrator-only and in-cluster: the kubelet polls them on the pod port, the chart Ingress has no route for them, and neither reads an `Authorization` header.

### Liveness

`CheckLiveness` (`/livez`) must never depend on startup progress or on an external dependency. If it did, a dependency outage would make the orchestrator restart a healthy process, and the restart could not fix the outage.

### Readiness

- `CheckReadiness` (`/readyz`) answers ready only when the configuration is complete and every gating dependency reads healthy. When a gating dependency fails mid-run, `/readyz` answers `503`, and it recovers on its own once the dependency answers again, with no restart. `PS_SERVICE_READY_REPROBE_MIN_INTERVAL_SECONDS` and `PS_SERVICE_READY_REPROBE_DEADLINE_SECONDS` bound the re-probe that finds the recovery.
- The status code is the probe answer, and the `/readyz` body is `{"status": "ready" | "not_ready"}` for every caller.
- An incomplete configuration cannot change mid-run. A deployment with a missing ingestion-required field stays `not_ready` until it is restarted with a complete configuration.

| Dependency | Gates readiness | Probed at startup | Re-probed by `/readyz` |
|---|---|---|---|
| FalkorDB | Yes | Yes | When unhealthy |
| PS state Postgres | Yes | Yes | When unhealthy |
| Graph replay (`graph_replay`) | Yes | No, the replay task owns its state | No |
| LLM Interface | No | Yes | No, a probe uses provider quota |
| Cellar/ELI | No | Yes | No |
| Passkey-signing Postgres | No | When configured | No |

A dependency that does not gate is named in the `unhealthy_dependencies` of `/status` and never changes the status. To make another dependency gate readiness, add it to `_GATING_DEPENDENCIES` in `main.py`.

### Re-probe

A pod that is not ready gets no traffic, so no real call would mark a failed dependency healthy again. `/readyz` therefore probes it (`GatingReprobe`):

- While the configuration is complete, a poll probes each gating dependency that reads unhealthy and has a connectivity check. It never probes a healthy dependency and never re-reads Configuration.
- Each probe runs off the event loop, one at a time per dependency. Concurrent polls share it.
- A poll waits for the probes until the deadline and then answers from [Dependency Health](../dependency-health/). A probe that is still running goes on.
- Each outage logs one `failed` entry with the exception class name only, and one `succeeded` entry on recovery.
- A poll never makes a ready pod not ready by itself. Only a gating dependency that is recorded unhealthy does that.

### Startup replay gate

`graph_replay` is marked unhealthy before the first request, and a background task marks it healthy when the startup replay has ended. A replay that ends with some graphs still closed counts as ended. If the replay fails with an unexpected exception, `graph_replay` stays unhealthy and the pod stays out of rotation.

While `graph_replay` is unhealthy:

- `/readyz` answers `503` `not_ready`, and `/status` lists `graph_replay` in `unhealthy_dependencies` to a verified caller. Liveness is unaffected.
- Every other path is answered `503` with the status-only body and a `Retry-After` header, before authentication, because a graph may be empty or half rebuilt.
- `/livez`, `/readyz`, `/status`, `/metrics`, `/enrolled` and the paths under `/.well-known/` are exempt.

The gate does not cover a graph that stays closed after the replay. `/status` names those graphs in `gated_graphs` to a verified caller: the graphs that refuse writes until an operator acts, empty when there are none. They never change the status, because the other graphs are served.

### Status endpoint

The REST entry layer (`ps-service/src/ps_service/api/`) serves `ReportStatus` (`GET /status`). It reads the recorded readiness and the token verifier that this component publishes on `app.state`.

- It always answers `200`, with `version` and the status that `/readyz` would report for the same recorded state.
- `unhealthy_dependencies` and `gated_graphs` go only to a caller whose `Authorization: Bearer` token the verifier accepts. Any verified user gets them; no role is needed.
- A missing, malformed or rejected token is treated as anonymous and never answered `401`. So is a token that is not verified within `PS_SERVICE_READY_REPROBE_DEADLINE_SECONDS`.
- Under the local-test bypass there is no verifier, so the body is always status and version only.
- It never probes a dependency and never changes Dependency Health or the recorded readiness.

### Middleware order

From the outermost layer inwards:

1. Proxy headers. It sets the client address and scheme from `X-Forwarded-For` and `X-Forwarded-Proto`, but only for a peer in `PS_SERVICE_FORWARDED_ALLOW_IPS`. uvicorn's own proxy-header handling is off.
2. Metrics. It counts throttle 429s, replay-gate 503s, request-size 413s and authentication 401s, always under the route template.
3. Address throttle. It comes before the gate and before authentication, so a flood costs one bucket lookup and no token check.
4. Startup replay gate.
5. Request size limit. It comes before authentication, so an oversized request costs no token check.
6. REST authentication.
7. Principal throttle. It reads the principal that REST authentication bound.

`/mcp` requests skip REST authentication. The MCP sub-app carries its own principal throttle, as its innermost layer after the MCP SDK's authentication, and it shares the limiters with the REST one. So a user has one budget per route group across REST and MCP.

`/metrics` (Metrics component, `ExposeMetrics`) is exempt from the replay gate and from REST authentication. It is anonymous and in-cluster only, because the chart Ingress has no route for it.

### Settings

An invalid value for any of these settings stops the process at startup.

| Variable | Value | Default | Effect |
|---|---|---|---|
| `PS_SERVICE_MAX_REQUEST_BODY_BYTES` | Integer `> 0`, bytes | `104857600` (100 MiB) | Largest accepted HTTP request body |
| `PS_SERVICE_MAX_UPSTREAM_RESPONSE_BYTES` | Integer `> 0`, bytes | `104857600` (100 MiB) | Largest response body read from an upstream service |
| `PS_SERVICE_READY_REPROBE_MIN_INTERVAL_SECONDS` | Finite number `>= 0`, seconds | `5` | Shortest time between the starts of two re-probes of one dependency; `0` removes the limit |
| `PS_SERVICE_READY_REPROBE_DEADLINE_SECONDS` | Finite number `> 0`, seconds | `3` | How long one `/readyz` poll waits for re-probes, and `/status` for the token check |
| `PS_SERVICE_GRACEFUL_SHUTDOWN_SECONDS` | Integer `>= 0`, seconds | `10` | How long the server waits for in-flight requests at shutdown |
| `PS_SERVICE_SHUTDOWN_STOP_BUDGET_SECONDS` | Integer `>= 0`, seconds | `15` | Total time for stopping the Graph Write Gateway's background work |
| `PS_SERVICE_LOCAL_TEST_BYPASS` | `true` or `false` | `false` | Serves every request without authentication |
| `PS_SERVICE_RATE_LIMIT_WINDOW_SECONDS` | Integer `> 0`, seconds | `60` | Time in which a rate limit refills completely |
| `PS_SERVICE_RATE_LIMIT_ADDRESS_REQUESTS` | Integer `>= 0` | `1200` | Requests one client address may send per window; `0` turns it off |
| `PS_SERVICE_RATE_LIMIT_PRINCIPAL_REQUESTS` | Integer `>= 0` | `600` | Read requests (`GET`, `HEAD`, `OPTIONS`) one principal may send per window; `0` turns it off |
| `PS_SERVICE_RATE_LIMIT_PRINCIPAL_COSTLY_REQUESTS` | Integer `>= 0` | `120` | Other REST requests and all `/mcp` requests one principal may send per window; `0` turns it off |
| `PS_SERVICE_RATE_LIMIT_MAX_TRACKED_KEYS` | Integer `> 0` | `10000` | Most addresses, or principals per route group, one limiter tracks |
| `PS_SERVICE_FORWARDED_ALLOW_IPS` | `*`, or comma-separated IP addresses and CIDR networks | Loopback and the private ranges | Peers whose forwarding headers are trusted |

The Helm chart does not expose the two re-probe settings or the stop budget.

**Request size limit.** A request whose `Content-Length` is larger is answered 413 before any body is read. A request that streams its body without a `Content-Length` header is counted as it is read, and is answered 413 once it passes the limit. The Helm chart exposes the variable as `psService.maxRequestBodyBytes` and derives the PS Service Ingress body limit from it.

**Upstream response limit.** Every response body that PS Service fetches from Cellar/ELI, the curated-content source, the OIDC issuer (discovery document and signing keys) or Authentik is read only up to this limit. A larger body fails that fetch with the component's own error, whose message names the limit and never the body. `create_app` sets the limit process-wide before the first fetch. The Helm chart exposes the variable as `psService.maxUpstreamResponseBytes`.

**Request throttling.** Each limit is a token bucket per key: a key may use the whole limit at once, then it refills evenly over the window. The address limit keys on the client address; the principal limits key on `(iss, sub)` and the route group. A request over a limit gets `429` with the `rate_limited` error body and a `Retry-After` header, and one `throttling` log entry with outcome `throttled`; the route or tool never runs. `/livez`, `/readyz` and `/metrics` are never throttled. The buckets live in process memory and assume one replica. When a limiter tracks `PS_SERVICE_RATE_LIMIT_MAX_TRACKED_KEYS` keys, a new key replaces the least recently used one only if that one has refilled; otherwise it shares one overflow bucket. So a flood of new keys neither grows memory nor resets a known caller's bucket. A limit set to `0` is off and logs a startup warning. The Helm chart exposes the settings as `psService.rateLimit.*` and `psService.forwardedAllowIps`.

**Re-probe interval.** A larger value delays the detection of a recovery. The default is below the chart's readiness `periodSeconds`, so every kubelet poll can probe.

**Re-probe deadline.** Keep it below the readiness probe `timeoutSeconds` (5 in the chart), so that a hung dependency gives a `503` and not a client-side probe timeout.

### Shutdown

After the graceful-shutdown window, the lifespan stops the Graph Write Gateway's drift monitor, startup replay and reconciler, in that order. The three share one deadline, the stop budget:

- A stop that finds the budget spent is still told to stop and is not waited for.
- A stop that does not end in its time is logged as a warning with the time it was given. It never delays the process exit.
- A stop that fails is logged with its exception class only, and the later stops still run.

The Helm chart sets the pod's termination grace period to the graceful-shutdown window plus the default budget plus a 5 s margin (see the [Helm chart values reference](../../../../reference/helm-values/)).

### Local-test auth bypass

`PS_SERVICE_LOCAL_TEST_BYPASS` sets `ServiceConfig.is_local_test_bypass_active`. While it is active, `main()` and `lifespan()` refuse a host other than `127.0.0.1`, `localhost` or `::1`, and raise before anything is bound. Every start also logs a warning that the bypass is active and that the bind is loopback-only.

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/main.py` | `create_app`, `lifespan`, `/livez`, `/readyz`, `main()`; the replay gate and request-size middleware; builds the rate limiters and installs the proxy-header and throttle layers, including the one inside the MCP sub-app; the startup and shutdown steps; publishes the recorded readiness and the token verifier on `app.state`; includes the Metrics router and installs the metrics middleware | CheckLiveness, CheckReadiness, ExposeMetrics |
| `ps-service/src/ps_service/throttling/` | `TokenBucketLimiter`, `AddressThrottleMiddleware`, `PrincipalThrottleMiddleware`: the request throttle and its `429` | — |
| `ps-service/src/ps_service/gating_reprobe.py` | `GatingReprobe`: one shared, rate-limited probe per unhealthy gating dependency, on its own thread | CheckReadiness |
| `ps-service/src/ps_service/state_migrations.py` | The one list of PS state Postgres migration sources, shared with the provisioning command | — |
| `ps-service/src/ps_service/config.py` | `ServiceConfig`, `load_config`, `INGESTION_REQUIRED_CONFIG_FIELDS`, `missing_ingestion_config_fields` | — |
| `ps-service/src/ps_service/api/service_status.py` | The `GET /status` handler of the REST entry layer: reads Process Harness's recorded readiness, checks an optional bearer token within the re-probe deadline, never probes | ReportStatus |
| `ps-service/src/ps_service/api/enrolment_done.py` | The `GET /enrolled` handler of the REST entry layer: a fixed HTML page a browser lands on after passkey enrolment; reads no request input, needs no token, not gated by the startup replay | — |
| `ps-service/src/ps_service/__main__.py` | Thin `uv run python -m ps_service` entrypoint — dispatches to `main.main()`, no logic of its own | — |

### REST entry layer

The REST entry layer is wiring, not a component of its own. The table lists its shared modules, and the orchestration modules that no component page registers.

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/api/routes.py` | `build_api_router` and the route handlers | — |
| `ps-service/src/ps_service/api/dependencies.py` | FastAPI dependency providers, such as `provide_run_id` and `get_service_config` | — |
| `ps-service/src/ps_service/api/models.py` | Request and response models | — |
| `ps-service/src/ps_service/api/errors.py` | Exception types of the HTTP boundary | — |
| `ps-service/src/ps_service/api/error_handlers.py` | Maps exceptions to status codes and to the one error body; scrubs messages | — |
| `ps-service/src/ps_service/api/stage_failure_log.py` | `stage_failure_detail`: exception text made safe for the operator log | — |
| `ps-service/src/ps_service/api/graph_write_access.py` | Holds the process's one Graph Write Gateway for writers that run outside a request; fails closed without one | — |
| `ps-service/src/ps_service/api/catalog.py` | The curated catalog packaged with the service, and its CELEX lookup | — |
| `ps-service/src/ps_service/api/catalog_entry.py` | `CatalogEntry`, the value type of the catalog | — |
| `ps-service/src/ps_service/api/run_status.py` | Process-wide registry of the stage each in-flight ingestion run is in | — |
| `ps-service/src/ps_service/api/ingestion_orchestration.py` | Runs the pipeline Ingestion → Domain Mapper → Company Merge; `build_default_pipeline_dependencies` | — |
| `ps-service/src/ps_service/api/change_check_orchestration.py` | The amendment sweep behind `POST /change-checks` | — |
| `ps-service/src/ps_service/api/near_miss_review_orchestration.py` | Lists near-miss reviews and resolves one as `keep-separate` | — |
| `ps-service/src/ps_service/api/near_miss_audit_actions.py` | Registers the `near_miss.resolve` audit action | — |

## Actions

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| CheckLiveness | Report whether the process itself is alive and accepting connections | No | n/a | None | None | None | None | < 10ms | Yes | n/a — cannot itself fail short of the process being unresponsive |
| CheckReadiness | Report whether this instance should receive traffic: every ingestion-required Configuration field resolved, and every gating dependency (FalkorDB, PS state Postgres, graph replay) currently reads healthy | No | n/a | None | Each re-probed dependency has its new outcome in Dependency Health | May start one probe per unhealthy gating dependency; one log entry per outage and per recovery | FalkorDB, PS state Postgres (re-probe only) | < 10ms when every gating dependency is healthy, otherwise bounded by the re-probe deadline | Yes | Never raises; an unreachable dependency or an incomplete config is reported via `not_ready`, not an error response; the body carries the status only |
| ReportStatus | Report the service version, the recorded readiness and, for a caller with a verified bearer token, the unhealthy dependencies and gated graphs to clients at `GET /status` (implemented by the REST entry layer, reading the readiness published here) | Optional (a verified bearer token adds the detail) | n/a (any verified user) | None | None | None | Token verifier (only when a bearer token is presented) | < 10ms; the token check is bounded by the re-probe deadline | Yes | Never raises and never answers `401`; a token not verified within the deadline is treated as anonymous |
| ExposeMetrics | Serve the Prometheus text exposition at `GET /metrics` (implemented by the Metrics component, mounted here) | No | n/a | None | `200` with the exposition body, also while the graph replay runs | None | None | At most 5 s | Yes | Never raises; a failed metric source is omitted |
