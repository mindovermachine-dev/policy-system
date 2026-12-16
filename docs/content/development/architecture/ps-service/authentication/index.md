---
title: Authentication
description: Verifies bearer tokens for REST and MCP.
---

Authentication verifies the OIDC bearer token of every caller, for the REST API and for the [MCP Interface](../mcp-interface/). It establishes who the caller is. What the caller may do is decided by [Authorization](../authorization/).

## Domain Concepts

None. Authentication is shared infrastructure, like Logging.

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python package) | `pyjwt[crypto]`, `mcp` SDK's auth primitives (`TokenVerifier`, `AuthSettings`) | Python 3.14 | `ps-service/src/ps_service/auth/` | `ps_service.auth` |

### One verifier for both surfaces

`create_app` constructs one `PsTokenVerifier` per process. The REST middleware and `MCPServer(token_verifier=...)` both call that instance, so there are never two independent implementations of token validation.

`RestAuthMiddleware` denies by default: every REST path needs a verified token unless it is on the open-route list.

| Open path | Why |
|---|---|
| `/livez`, `/readyz`, `/metrics` | Anonymous by design |
| `/status` | Anonymous, or with an optional token that its own handler verifies |
| `/enrolled` | The fixed page a browser lands on after passkey enrolment |
| `/.well-known/` (prefix) | Protected-resource metadata, which a client needs before it has a token |
| `/approvals/` (prefix) | [Passkey Signing](../passkey-signing/) checks its own approval code |
| `/mcp` (prefix) | The MCP SDK checks the token with the same verifier |

### Configuration

| Variable | Required | Meaning |
|---|---|---|
| `PS_AUTH_ISSUER` | Yes, unless the local-test bypass is active | The OIDC issuer that tokens must name in `iss` |
| `PS_AUTH_AUDIENCE` | Yes, unless the local-test bypass is active | The audience that tokens must name in `aud` |
| `PS_PUBLIC_URL` | Yes, unless the local-test bypass is active | The service's public origin |
| `PS_AUTH_CLI_CLIENT_ID` | No | Client id advertised in the RFC 9728 metadata |
| `PS_AUTH_SCOPES` | No | Scopes advertised in the metadata; informational only, never enforced as authorization |
| `PS_AUTH_DISCOVERY_RETRY_BUDGET_SECONDS` | No; default 300, `0` for a single attempt | How long startup retries a failed discovery fetch (chart value `psService.auth.discoveryRetryBudgetSeconds`) |
| `PS_SERVICE_LOCAL_TEST_BYPASS` | No; default `false` | Turns authentication off for local tests |

`PS_PUBLIC_URL` has the form `https://host[:port]`, with no path, query, fragment or user info. `http` is accepted only while the local-test bypass is active. A malformed value fails configuration loading, naming `PS_PUBLIC_URL`.

It is the only source of the origin in the metadata `resource` and in the `resource_metadata` URL of the `WWW-Authenticate` challenge, so a request header cannot change what the service publishes. Only with the bypass active and `PS_PUBLIC_URL` unset is the origin derived from the request's scheme and `Host` header.

### Startup fails closed

While the local-test bypass is inactive, the process refuses to start in these cases:

- `PS_AUTH_ISSUER` or `PS_AUTH_AUDIENCE` is unset. The error names the missing variables, and the bypass as the local-only alternative.
- `PS_PUBLIC_URL` is unset. The error names it and the bypass in the same way.
- OIDC discovery against the issuer does not yield a JWKS endpoint and at least one trusted signing algorithm. The error names the issuer.

A failed discovery fetch is retried until the retry budget is spent, so a first start can wait for the issuer to become reachable. The pause between attempts starts at 1 second and doubles up to 30 seconds. A fetch also counts as failed when the issuer answers with an error status or a body that is not a JSON object. A discovery document without a JWKS endpoint or a trusted algorithm is not retried.

### What is checked on every request

- **Algorithm:** only asymmetric algorithms that the issuer itself advertises. A symmetric or untrusted algorithm is rejected before any key is fetched, regardless of the signature.
- **Signature:** verified against the issuer's published JWKS. The key set is cached for 300 seconds, and refetched once on an unrecognized key id before the token is rejected.
- **Claims:** `iss`, `aud`, `exp` and `nbf`. A token without `exp`, `iss`, `aud` or `sub` is rejected.

Authorization is out of scope: the audience is validated, but no role or scope is enforced here.

On success, the caller receives a principal carrying `sub` and `iss`. On failure, the caller is rejected before any protected handler runs. The REST answer is a fixed 401 body with a `WWW-Authenticate` header. No response or log entry ever carries the presented token or library-internal validation detail.

### Identity provider

Any OIDC-compliant provider works through discovery, with no provider-specific code. The production and evaluator deployments both use the bundled Authentik as the fixed default. The evaluator serves it over HTTPS with a locally issued certificate authority, which PS Service trusts through the standard `SSL_CERT_FILE` environment variable. [Identity provider](../../../../reference/identity-provider/) has the configuration values and a worked Authentik walkthrough.

### Local-test bypass

The local-test bypass is the one exception to these rules. While it is active, no token is required and no `AuthContext` is constructed.

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/auth/__init__.py` | Package front door — re-exports `AuthContext`, `Principal`, `PsTokenVerifier`, `RestAuthMiddleware`, the error types, and `resolve_auth_context` | — |
| `ps-service/src/ps_service/auth/errors.py` | `AuthConfigurationError`, `AuthDiscoveryError` | — |
| `ps-service/src/ps_service/auth/models.py` | `AuthContext`, `Principal` — the resolved-configuration and request-principal shapes | — |
| `ps-service/src/ps_service/auth/discovery.py` | OIDC discovery-document fetch and asymmetric-algorithm allow-list computation | — |
| `ps-service/src/ps_service/auth/startup.py` | `resolve_auth_context` — fail-closed presence check and discovery, and `require_public_url_configured` — fail-closed presence check for `PS_PUBLIC_URL`; each called once from `create_app` | ResolveAuthContext, RequirePublicUrlConfigured |
| `ps-service/src/ps_service/auth/verifier.py` | `PsTokenVerifier` — the one shared token-verification implementation, called by both REST middleware and `MCPServer(token_verifier=...)` | VerifyToken |
| `ps-service/src/ps_service/auth/middleware.py` | `RestAuthMiddleware` — pure ASGI middleware gating the REST entry-point layer, default-deny with an explicit open-route allow-list | — |
| `ps-service/src/ps_service/auth/public_origin.py` | `resolve_public_origin` — the origin published in the metadata and the 401 challenge: `PS_PUBLIC_URL`, else the request's own | — |
| `ps-service/src/ps_service/auth/protected_resource.py` | RFC 9728 protected-resource metadata builder and its two route handlers, which `create_app` registers | PublishProtectedResourceMetadata |

## Actions

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| ResolveAuthContext | Resolve auth configuration into a usable `AuthContext` at process startup, or refuse to start | No (startup-only, internal) | n/a | `create_app` is being constructed | Returns an `AuthContext` (issuer, audience, CLI client id, scopes, JWKS URI, allowed algorithms), or `None` when the local-test bypass is active | One or more OIDC discovery fetches against the issuer, within the retry budget | The configured OIDC issuer (discovery endpoint) | Once per process start | Yes (idempotent given the same config) | Missing config (bypass inactive) raises `AuthConfigurationError` naming the missing variable(s); a discovery fetch that keeps failing until the budget is spent, or a discovery document without a JWKS endpoint or a trusted algorithm, raises `AuthDiscoveryError` naming the issuer — both propagate out of `create_app`, refusing process startup |
| RequirePublicUrlConfigured | Fail closed at process startup unless `PS_PUBLIC_URL` is set or the local-test bypass is active | No (startup-only, internal) | n/a | `create_app` is being constructed | Returns `None` when the bypass is active or `PS_PUBLIC_URL` is set | None | None | Once per process start | Yes (idempotent given the same config) | Raises `AuthConfigurationError` naming `PS_PUBLIC_URL` and the bypass as the local-only alternative |
| VerifyToken | Validate a presented bearer token's signature, issuer, audience, expiry, not-before time and algorithm; called by both `RestAuthMiddleware` and `MCPServer(token_verifier=...)` | n/a (this action is the authentication mechanism itself) | Audience validation only — no role/scope enforcement | An `AuthContext` was resolved at startup (bypass inactive) | Valid token: a `Principal`-bearing result (`sub`, `iss`). Invalid/missing token: rejection, no downstream handler invoked | On an unrecognized key id, one JWKS refetch before rejecting | The issuer's JWKS endpoint (cached for 300 seconds, refetched on cache miss) | Dominated by JWKS fetch on cache miss; cached-path verification is CPU-only | Yes | Every outcome is logged (`outcome=success` with no token claim on success; `outcome=unauthenticated` + a fixed reason category — `missing`/`expired`/`wrong_audience`/`wrong_issuer`/`bad_alg`/`invalid_signature` — on failure; a token that is not yet valid is `expired`, and any other failure is `invalid_signature`); the presented token and library-internal error detail never appear in a response body or log entry |
| PublishProtectedResourceMetadata | Serve RFC 9728 protected-resource metadata at `GET /.well-known/oauth-protected-resource`, unauthenticated | No (this endpoint is itself part of the discovery contract) | n/a | REST app is constructed | Returns JSON: `resource` (the `PS_PUBLIC_URL` origin; for `GET /.well-known/oauth-protected-resource/mcp`, that origin plus `/mcp`, and any other suffix is a 404), `authorization_servers: [issuer]`, `scopes_supported` (both lists are empty under the local-test bypass), plus `ps_cli_client_id` when `PS_AUTH_CLI_CLIENT_ID` is set | None | None | < 10ms | Yes | n/a (static, config-derived response) |
