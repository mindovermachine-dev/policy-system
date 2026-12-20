---
title: Service limits and timeouts
description: Timeouts, request limits, the graph name and the approval addresses of PS Service.
---

## Dependency timeouts

PS Service limits how long it waits for FalkorDB and its two Postgres databases. A dependency that accepts a
connection but never answers therefore causes an error and not an endless wait.

All of these variables are optional. If a value is invalid, PS Service refuses to start with a
`ServiceConfigurationError` that names the variable. The Helm chart does not expose them, so set them through the
environment of the pod.

| Variable | Default | Applies to | Constraint |
| --- | --- | --- | --- |
| `PS_FALKORDB_CONNECT_TIMEOUT_SECONDS` | 5 | Establishing a FalkorDB connection | Positive number of seconds |
| `PS_FALKORDB_SOCKET_TIMEOUT_SECONDS` | 30 | Waiting for a FalkorDB reply on an open connection | Positive number of seconds, greater than `PS_QUERY_TIMEOUT_MS` (converted to seconds); otherwise refused at start naming both variables |
| `PS_STATE_POSTGRES_CONNECT_TIMEOUT_SECONDS` | 5 | Establishing a connection to the state Postgres (`ps_state`), at startup and per request | Positive number of seconds; libpq enforces a 2 second minimum |
| `PS_STATE_POSTGRES_STATEMENT_TIMEOUT_MS` | 30000 | One statement on a request-path state Postgres connection (not startup migrations) | Positive integer number of milliseconds |
| `PS_PASSKEYSIGNING_POSTGRES_CONNECT_TIMEOUT_SECONDS` | 5 | Establishing a connection to the passkey signing Postgres (`ps_signing`) | Positive number of seconds; libpq enforces a 2 second minimum |
| `PS_PASSKEYSIGNING_POSTGRES_STATEMENT_TIMEOUT_MS` | 30000 | One statement on a request-path passkey signing Postgres connection | Positive integer number of milliseconds |
| `PS_SERVICE_READY_REPROBE_MIN_INTERVAL_SECONDS` | 5 | Shortest time between the starts of two `/readyz` re-probes of the same dependency | Finite number of seconds, 0 or more (0 removes the limit) |
| `PS_SERVICE_READY_REPROBE_DEADLINE_SECONDS` | 3 | How long one `/readyz` poll waits for re-probes, and how long `/status` waits for the caller's token check | Finite number of seconds, above 0 |

The metrics scrape has its own fixed limits: 2 seconds to connect and 2000 ms for each statement.

### When a limit is reached

| Dependency | What happens | Where you see it |
| --- | --- | --- |
| FalkorDB does not answer | PS Service makes 4 attempts. The caller then gets `GraphUnavailableError`, or the change is reported as committed but not yet applied, if it was already logged. | `falkordb` in `unhealthy_dependencies`. `/readyz` answers `503` until FalkorDB answers again. |
| State Postgres does not answer at startup | The state migration fails, and the pod exits and restarts. | Pod log and restarts |
| State Postgres does not answer on a request | The request fails with a fixed "unavailable" error. | `state_postgres` in `unhealthy_dependencies`. `/readyz` answers `503` until the database answers again. |
| A statement in the state Postgres takes too long | The server cancels it, and the request fails with a fixed error that holds no SQL, host or driver text. | `state_postgres` in `unhealthy_dependencies`, until the next successful call to the database |
| Passkey signing Postgres does not answer | Startup logs a warning and continues. Approvals fail. | `passkey_signing_postgres` in `unhealthy_dependencies`, if the database did not answer at startup. It is not checked again until PS Service restarts. |

### Which timeout to change

| Situation | Change |
| --- | --- |
| A Cypher query needs more time | Raise `PS_QUERY_TIMEOUT_MS` (chart value `psService.query.timeoutMs`) and `PS_FALKORDB_SOCKET_TIMEOUT_SECONDS` together. The socket timeout must stay longer. |
| Copying, scanning or rebuilding a very large graph takes more than 30 s | Raise `PS_FALKORDB_SOCKET_TIMEOUT_SECONDS`. For a graph the size of CRA, a copy or a scan takes less than a second, and one page of a rebuild a few seconds. |
| The audit check (`verify_chain`, run by `verify-audit-log`) or another large scan is cancelled | Raise `PS_STATE_POSTGRES_STATEMENT_TIMEOUT_MS`. It applies to all statements of requests. |

## Readiness checks

While FalkorDB or the state Postgres is unhealthy, each `/readyz` call checks it again. The pod therefore becomes ready
on its own when the dependency answers.

| Subject | Behaviour |
| --- | --- |
| How often | At most once per `PS_SERVICE_READY_REPROBE_MIN_INTERVAL_SECONDS` for each dependency. The default is shorter than the `periodSeconds` of the readiness probe in the chart, so every probe checks again. |
| How long a call waits | At most `PS_SERVICE_READY_REPROBE_DEADLINE_SECONDS`. Keep the deadline below the `timeoutSeconds` of the readiness probe (5 s in the chart). Otherwise the probe times out instead of getting a `503`. |
| A healthy dependency | Never checked |
| Log entries | One `ready_reprobe` entry with the outcome `failed` and the exception class when an outage starts, and one with `succeeded` when it ends |

A dependency is unhealthy when its most recent call failed. One statement that is cancelled by its timeout therefore
makes `state_postgres` unhealthy, until the next successful call.

## Graph name

| Setting | Default | Effect |
| --- | --- | --- |
| `PS_FALKORDB_GRAPH` | `policy_system` | The graph that PS Service reads and writes |

PS Service reads the variable at startup, so a change needs a restart. If the value is empty or has only spaces, PS
Service refuses to start with a `ServiceConfigurationError`. The setting does not affect the `{short}_baseline` and
`{short}_native` graphs of each instrument.

## Request rate

PS Service limits how fast one caller can send requests. A request over a limit gets `429` with the
[error code](../error-responses/#rest-error-codes) `rate_limited` and a `Retry-After` header with the seconds to wait.
PS Service does not run the request.

| Limit | Chart value | Default | Counts |
| --- | --- | --- | --- |
| Client address | `psService.rateLimit.addressRequests` | 1200 per window | Every request from one address, before the token is checked |
| User, reads | `psService.rateLimit.principalRequests` | 600 per window | `GET`, `HEAD` and `OPTIONS` requests of one signed-in user |
| User, other work | `psService.rateLimit.principalCostlyRequests` | 120 per window | Other REST requests and all `/mcp` requests of one signed-in user, on both surfaces together |

The window is `psService.rateLimit.windowSeconds`, 60 seconds by default. A caller can use a whole limit at once; after
that the limit refills evenly over the window. `0` turns a limit off, and PS Service logs a warning at startup for each
limit that is off. `/livez`, `/readyz` and `/metrics` are never limited.

- **One replica.** The counts are kept in the memory of the PS Service process, so the limits assume one replica, which
  the chart sets. A restart clears them.
- **Shared addresses.** Clients behind one NAT, or a hosted MCP connector that calls from a few addresses, share the
  limit of the client address. Keep it well above the user limits.
- **Client address behind a proxy.** PS Service takes the client address from `X-Forwarded-For` only when the request
  comes from a peer in `psService.forwardedAllowIps`. The default is loopback and the private ranges, where an
  in-cluster ingress controller or Gateway sits. If another in-cluster caller could forge the header, narrow the list to
  the pod network of your ingress controller.
- **Many callers.** Each limit tracks at most `psService.rateLimit.maxTrackedKeys` addresses or users. When the table is
  full, new callers share one limit until a tracked caller is idle again, so a flood of new addresses cannot grow memory
  or reset the limit of a known caller.

Each refused request writes one log entry with the component `throttling`, the outcome `throttled`, the limit
(`address` or `principal`), the user's `sub` (or `anonymous`) and, for a user limit, `route_group` (`default` or
`costly`). It never holds a token or an address. The request metric counts the refusal under its route with status
`429`.

## Request size

| Setting | Default | Effect |
| --- | --- | --- |
| `psService.maxRequestBodyBytes` | `104857600` (100 MiB) | The largest request body. A request with a larger `Content-Length` gets `413` before its body is read. A request sent without `Content-Length` gets `413` once its body passes the limit. |
| `psService.maxUpstreamResponseBytes` | `104857600` (100 MiB) | The largest response body PS Service reads from Cellar/ELI, the curated-content source, the identity provider or Authentik. A larger body fails that operation with an error that names the limit. |

The limit of the Ingress (`nginx.ingress.kubernetes.io/proxy-body-size`) is 1.5 times this value, so a client reaches the
limit of PS Service first. Change only this value. If you set the annotation in `ingress.annotations`, the chart does
not render. The evaluator has the same limits.

## Identity provider at startup

| Setting | Default | Effect |
| --- | --- | --- |
| `psService.auth.discoveryRetryBudgetSeconds` | `300` | How long PS Service tries to get the OIDC discovery document of the issuer. `0` means one attempt. |

PS Service tries again because the certificate of the issuer may not be ready on a first installation. Each attempt logs
`action=oidc_discovery outcome=retrying` with its number and the error class. PS Service does not listen during this time,
and the startup probe waits long enough that the container is not restarted.

After the time is used, PS Service exits with an error that names the issuer. It does not try again when the document is
malformed.

## Approval addresses

| Setting | Type | Effect |
| --- | --- | --- |
| `psService.passkeySigning.allowedOrigins` (`PS_PASSKEYSIGNING_ALLOWED_ORIGINS`) | Comma-separated `scheme://host[:port]` | The addresses on which the approval page works |

The first entry is the WebAuthn relying party. Its host is the `rp_id`, and the browser must use its origin. The evaluator
script sets it to `https://<hostname>:30443`.

| Situation | Behaviour |
| --- | --- |
| A POST to an approval route with a `Host` that matches no entry | Gets `421`, before the approval is read and without a challenge. The routes are `/approvals/<id>/summary`, `enroll/options`, `enroll/verify`, `sign/options` and `sign/verify`. |
| Comparing the `Host` | Upper and lower case are the same. A missing port is the default port of the scheme. `X-Forwarded-Host` is ignored. |
| No entry is set | The `Host` of each request is the relying party. PS Service logs a warning at startup, unless the local-test bypass is active. Set the value when the instance can be reached under more than one name. |
| The first entry changes | Every passkey that was enrolled under the old entry stops working, until it is enrolled again. |
| A client used a name that is not listed | Its approval link gets `421`, because the link has the `Host` of the request. Open the approval on a listed name. |

For the chart values, see [Helm chart values](../helm-values/).
