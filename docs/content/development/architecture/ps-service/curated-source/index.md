---
title: Curated Source
description: Fetches the curated catalog and its artifacts.
---

Curated Source fetches the curated catalog, and the artifact of one instrument on demand, from a configurable HTTP(S) address. It also holds the setting that chooses this address. It sits in front of [Restore](../restore/), which verifies and loads what it fetches.

## Domain Concepts

None. The source override is operational configuration, and the bytes of a fetched artifact are passed on without being interpreted.

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python package) | None (`urllib.request` HTTP GET) | Python 3.14 | `ps-service/src/ps_service/curated_source/` | `ps_service.curated_source` |

**Implementation Guidance:**

### What is fetched

| Content | Address | Used by |
|---|---|---|
| Catalog | `{base_url}/catalog.json` | `GET /catalog`, the `get-catalog-listing` MCP tool, and every restore from the catalog |
| Artifact | `{base_url}/{instrument_id}/{manifest,baseline,native}.json` | `POST /restorations/from-catalog` and the `restore-instrument` MCP tool |

This is the layout that [Export](../export/) writes.

A restore from the catalog first fetches the catalog and looks the requested id up without regard to case. An id that matches several entries is a 409 (`restore_instrument_id_ambiguous`). An unknown id is a 404 (`restore_instrument_id_not_found`) that names up to three close ids. Then the artifact is fetched.

The bytes of an artifact go to Restore unverified. Restore checks the checksum and `schema_version`, so an uploaded and a fetched artifact pass through the same check.

### Which source is used

1. The runtime override, when one is set. It is the key `curated_source.base_url` of [Runtime Config](../runtime-config/#runtime-config-key), stored in the PS state Postgres.
2. Otherwise `PS_CURATEDSOURCE_URL`. Its default is the `curated-content` tree of the public Policy System repository, `https://raw.githubusercontent.com/mindovermachine-dev/policy-system/main/curated-content`.

The MCP tools `set-catalog-source`, `get-catalog-source` and `reset-catalog-source` set, read and clear the override. A change applies to the next fetch without a restart, and the override survives one. After a reset the second rule applies again. Curated Source has no FalkorDB access.

One validator checks the URL at startup and in `set-catalog-source`, so both reject the same input: an empty URL, a scheme other than http or https, and plain `http://` unless `PS_CURATEDSOURCE_ALLOW_INSECURE_HTTP=true`. That variable accepts only `true` or `false`.

### Access

The set, reset and get tools need the bearer token every MCP tool needs, and `SystemAdmin` or above, checked by the shared `ps.service.authz` component. The role check is skipped under the local-test bypass, which has no real actor to check (see [MCP Interface](../mcp-interface/)). A caller refused for its role gets a best-effort `access.gate` audit row.

### Failures

- **The override cannot be read.** `GET /catalog`, an artifact fetch and `get-catalog-source` return a named error (503 `catalog_source_override_unavailable` on REST). They never fall back to the configured source, because a stored override would then be silently ignored. A stored value that no longer passes the validator fails the same way. The error carries no host, port or driver detail.
- **The source cannot be reached, or its answer is malformed.** The fetch fails and names the source and, for an artifact, the instrument id (502 `curated_source_unavailable` on REST). There is no partial result and no fallback to older data. Each HTTP request times out after 30 seconds.

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/curated_source/__init__.py` | Package front door; re-exports `CuratedSourceConfigurationError` and `CuratedSourceFetchError`, and registers the config key | — |
| `ps-service/src/ps_service/curated_source/errors.py` | `CuratedSourceConfigurationError` (bad scheme/TLS), `CuratedSourceFetchError` (network/HTTP/malformed-data failure naming the source), `CuratedSourceAmbiguousInstrumentIdError`, `CuratedSourceUnknownInstrumentIdError` (the requested id has several matches, or none, in the catalog) | — |
| `ps-service/src/ps_service/curated_source/source_url.py` | `validate_source_url` — the one http(s)/TLS guard shared by startup config and `set-catalog-source` | — |
| `ps-service/src/ps_service/curated_source/http_fetch.py` | `fetch_bytes` — injectable-transport HTTP GET mechanics | — |
| `ps-service/src/ps_service/curated_source/catalog_client.py` | `fetch_catalog` — GETs `{base_url}/catalog.json` and parses it; `CuratedCatalogDependencies`/`build_default_curated_catalog_dependencies`, the DI seam `GET /catalog`'s route handler calls through | FetchCatalog |
| `ps-service/src/ps_service/curated_source/artifact_client.py` | `fetch_artifact` — GETs `{base_url}/{instrument_id}/manifest.json`+`baseline.json`+`native.json`, stopping at the first failure | FetchArtifact |
| `ps-service/src/ps_service/curated_source/manifest_parser.py` | `parse_manifest_json` — validates a fetched `manifest.json`'s shape | — |
| `ps-service/src/ps_service/curated_source/config_key.py` | Registers the catalog-source key with Runtime Config, using the shared http(s)/TLS validator as its validator and a credential-free projection of the URL for audit `details` | SetCatalogSource |
| `ps-service/src/ps_service/curated_source/store.py` | `get_override`/`set_override`/`reset_override` — thin adapter over Runtime Config's store for the catalog-source key; backs the `set-catalog-source`/`reset-catalog-source` MCP tools (`mcp_interface/catalog_tools.py`) | SetCatalogSource, ResetCatalogSource |
| `ps-service/src/ps_service/curated_source/resolve.py` | `resolve_effective_source`/`EffectiveCatalogSource` — checks the persisted override and raises when it cannot be read or no longer validates (fail closed, no fallback to the env-var/default); backs `GET /catalog`, the artifact fetch, and the `get-catalog-source` and `get-catalog-listing` MCP tools | GetCatalogSource |
| `ps-service/src/ps_service/curated_source/instrument_lookup.py` | `resolve_canonical_instrument_id` — resolves a requested `instrument_id` against the fetched catalog case-insensitively, returning the canonical cased id; raises `CuratedSourceAmbiguousInstrumentIdError`/`CuratedSourceUnknownInstrumentIdError` | — |

## Actions

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| FetchCatalog | Fetch and parse `catalog.json` from the effective curated-content source's base URL, returning every curated instrument entry | No (internal call; `GET /catalog`, `get-catalog-listing` and the restore from the catalog authenticate the caller) | n/a (checked at the entry point: any authenticated caller for the listing, `ComplianceOfficer` for a restore) | The effective source URL has already been resolved (persisted override, else the env-var/default) | Every entry in `catalog.json` returned as a `CuratedInstrumentEntry` tuple, or the call raises before returning anything | None — read-only HTTP GET | The configured curated-content source (HTTP(S)) | Not yet set — bounded by one HTTP round trip to the configured source (30 s timeout) | Yes | An unreachable source or a missing/malformed `catalog.json` raises `CuratedSourceFetchError` naming the source and the specific failure — no partial result, never a silent fallback to stale data |
| FetchArtifact | Fetch one curated instrument's `manifest.json`, `baseline.json`, and `native.json` from the effective curated-content source, on demand | No (internal call; `POST /restorations/from-catalog` and `restore-instrument` authenticate the caller) | n/a (checked at the entry point: `ComplianceOfficer`) | The effective source URL has already been resolved; a well-formed `instrument_id` | A `FetchedArtifact` carrying the parsed manifest plus both raw, unverified blob bytes — checksum/`schema_version` verification happens downstream, in Restore | None — read-only HTTP GETs; stops at the first failure (manifest fetched and parsed before baseline/native are ever requested) | The configured curated-content source (HTTP(S)) | Not yet set — bounded by up to three sequential HTTP round trips (30 s timeout each) | Yes | An unreachable source or a missing/malformed file raises `CuratedSourceFetchError` naming the source, the instrument id, and the specific failure — no partial artifact ever returned |
| SetCatalogSource | Validate and persist a new curated-content source URL as the effective override, taking precedence over the env-var/default on every subsequent fetch, no restart required | Yes — bearer token validated via the shared `ps.service.auth` verifier; local-test bypass remains the loopback-only exception | Yes — `SystemAdmin`-or-above, via the shared `ps.service.authz` component (skipped entirely under the local-test bypass) | `url` is non-empty | On success, `{"url": <validated url>, "source": "override"}`; the `runtime_config` row for the catalog-source key holds the new URL | Upserts the catalog-source row in `runtime_config` and writes one `runtime_config.set` row in `audit_events` (actor, key, old and new value in typed `details`, credentials, query string and fragment of the URL omitted from `details`) in the same transaction; under the local-test bypass the actor is the sentinel `system:local-test-bypass`, and the PS state Postgres is still required | PS state Postgres | Not yet set — bounded by one database transaction | Yes (re-setting the same URL leaves the same persisted state; each call still records one audit row) | An empty URL, a non-http(s) scheme or a plain `http://` URL without the insecure opt-in returns `error[<code>]: <message>` from the shared validator before any write; a failed write or audit insert applies neither and returns a fixed `error[<code>]:` string naming the failure, with detail logged server-side only |
| ResetCatalogSource | Clear the persisted curated-content source override, reverting the effective source to the env-var/default, no restart required | Yes — same shared verifier | Yes — `SystemAdmin`-or-above, via the shared `ps.service.authz` component (skipped entirely under the local-test bypass) | None — a no-op, not an error, when no override is currently persisted | On success, `{"url": <the env-var/default url>, "source": "default"}`; the catalog-source row in `runtime_config` is absent | Deletes the catalog-source row in `runtime_config`, if present, and writes one `runtime_config.reset` row in `audit_events` in the same transaction (old value omitted when no override existed); requires the PS state Postgres also under the local-test bypass | PS state Postgres | Not yet set — bounded by one database transaction | Yes | A failed delete or audit insert applies neither and returns a fixed `error[<code>]:` string naming the failure |
| GetCatalogSource | Report the currently effective curated-content source URL and whether it is the persisted override or the env-var/default | Yes — same shared verifier | Yes — `SystemAdmin`-or-above, via the shared `ps.service.authz` component (skipped entirely under the local-test bypass) | None — takes zero parameters | `{"url": ..., "source": "override"}` when a persisted override is in effect, else `{"url": ..., "source": "default"}` | None — read-only | PS state Postgres | Not yet set — bounded by one database read | Yes | When the override cannot be read the tool fails closed: it returns a fixed `error[<code>]:` string and never reports the env-var/default source in its place; no host, port or driver detail is exposed |
