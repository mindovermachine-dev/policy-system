---
title: Python standard
description: The rules for Python code in Policy System, for PS Service and for ps-cli.
---

These rules add to the [coding principles](../). The code uses Python 3.14 in a uv workspace.

A rule for PS Service or ps-cli replaces a common rule about the same subject.

## Common

### Project Structure

- Repo is a uv workspace (`[tool.uv.workspace]` at root); each deployable/installable unit is a workspace member with its own `pyproject.toml`: `ps-service/`, `ps-cli/`.
- Each member uses `src/` layout: `<member>/src/<package>/`, `<member>/tests/` mirroring the `src/` substructure.
- `ps-service` and `ps-cli` are fully decoupled — no shared internal package between them. Each vendors its own copy of anything it needs (e.g. an LLM client wrapper), even if the code looks similar.

### Naming Conventions

- Standard PEP 8: `snake_case` for modules, functions, variables; `PascalCase` for classes; `UPPER_SNAKE_CASE` for constants.

### Dependency Injection Patterns

- No DI framework. Use plain constructor injection — components take their dependencies (FalkorDB client, LLM client, etc.) as constructor/function arguments, not as module-level globals or singletons.
- Business logic must not construct its own infrastructure clients (e.g. a `FalkorDB(...)` instance) inline — accept it as a parameter so it can be substituted in tests.

### Error Handling

- Never swallow exceptions silently.

### Subprocess & Process Execution

- Never `shell=True`. Pass command arguments as a list, never as a concatenated/interpolated string.
- Always set an explicit timeout on any subprocess or external-process call.

### Testing Patterns

- pytest. `tests/` mirrors `src/<package>/` substructure 1:1 — a module's tests live in the corresponding `tests/<component>/` directory.
- Detroit-style by default: wire up real internal collaborators (domain objects, services, in-process components) and assert on the returned value/state. Mock only at component boundaries — external infrastructure clients (FalkorDB, LLM client, other network/process boundaries) — never the internals of the component under test. `unittest.mock` usage should map to one of those boundary seams, not to an in-repo class. See `scripts/approved-mock-boundaries.yaml` for the enumerated, guardrail-consumable list of approved boundary targets.
- Test names describe scenario and expected outcome (`test_raises_when_graph_missing`, not `test_download_2`).

### Configuration & Secrets

- No secrets committed to the repo (`.env` is gitignored). LLM provider credentials are resolved by LiteLLM per its own provider convention, not hardcoded.
- Never log secrets or credentials (LLM provider keys, FalkorDB credentials).

### Build & Package Management

- `uv` workspace at the repo root; one shared `uv.lock` across all members.
- Each member (`ps-service`, `ps-cli`) has its own `pyproject.toml` with only the dependencies it actually needs — do not add a dependency to a member that doesn't use it.
- Build backend: `hatchling`, with `[tool.hatch.build.targets.wheel] packages = ["src/<package>"]` per member.
- Dependency vulnerability scanning: `pip-audit` (run via `uvx pip-audit` against `uv export` output — `uv` has no `pip audit` subcommand) runs in the `audit` wave against the shared lock and fails it on a known CVE — covers transitive dependencies pulled in via LiteLLM's provider SDKs, not just direct dependencies.

### Linting & Code Quality

- `ruff` with `select = ["ALL"]` minus an enumerated, individually-commented `ignore` list in the root `pyproject.toml` (`line-length = 100`, `target-version = "py314"`, `pydocstyle` convention `google`). The opt-out list is the authoritative record of what is disabled and why.
- Max cyclomatic complexity: 8 (`ruff`'s `mccabe` check), per the [cyclomatic complexity](../#cyclomatic-complexity) principle — enforced via `[tool.ruff.lint.mccabe] max-complexity = 8`; `[tool.ruff.lint.pylint] max-args = 8` matches it.
- Absolute imports only, no relative imports (`[tool.ruff.lint.flake8-tidy-imports] ban-relative-imports = "all"`) — clearer with the `src/` layout's nested packages.
- DRY: don't duplicate logic across modules — extract a shared function/class within the same package once a pattern repeats a third time.
- Docstrings required on public functions/classes and anything crossing a component boundary, written against the [documentation rubric](../#documentation) and its mandatory rows (see Documentation below); the MCP tool-docstring rule under ps-service is a stricter special case of the Documentation rubric, not a separate rule. Presence is enforced by `pydocstyle` (`google` convention); tests are exempted from docstring rules via `per-file-ignores` — but `scripts/` and `docs/**.py` are still type-checked by basedpyright.
- Scope: config is workspace-wide from the root `pyproject.toml`, applied uniformly to `ps-service`, `ps-cli`, `scripts/`, and `docs/**.py`. `spikes/` (nested git repo) contains no `.py` today and is excluded; bring it into scope when it gains Python code.

### Documentation

Google-style docstrings (`pydocstyle` convention `google`) carry the [documentation rubric](../#documentation). The no-provenance rule applies to every docstring, comment and test text. Ruff does not check that `Args`, `Returns` or `Raises` are present, so these sections are reviewed against the rubric rather than lint-enforced.

| Rubric row     | Python form                                                                  |
| -------------- | ---------------------------------------------------------------------------- |
| Purpose        | Opening paragraph after the summary line                                     |
| Summary        | First line of the docstring                                                  |
| Parameters     | `Args` section (one entry per parameter)                                     |
| Return Value   | `Returns` (or `Yields`) section                                              |
| Exceptions     | `Raises` section                                                             |
| Side Effects   | Prose paragraph naming each state change, I/O or external call               |
| Business Rules | Prose paragraph naming the enforced domain rules                             |
| Examples       | `Example` section with a doctest-style snippet                               |
| Accuracy       | Sections match the current signature and behavior                            |
| Readability    | Plain wording; no filler                                                     |

```python
def apply_discount(total: Decimal, rate: Decimal) -> Decimal:
    """Reduce an invoice total by a percentage discount.

    Used when a customer holds an active discount agreement. Discounts never
    take a total below zero. Writes nothing and calls no external service.

    Args:
        total: Invoice total in the invoice currency, zero or greater.
        rate: Discount as a fraction between 0 and 1 inclusive.

    Returns:
        The discounted total, never negative.

    Raises:
        ValueError: If `rate` is outside 0 to 1.
    """
```

### Types Handling

- Code must pass **`basedpyright` strict** mode (`[tool.basedpyright] typeCheckingMode = "strict"`, `pythonVersion = "3.14"`), which is the headless CI enforcement of this section. Pylance strict in the editor (`.vscode/settings.json`) is the interactive mirror of the same bar. Untyped third-party libraries (`falkordb`, `litellm`, `graphrag_sdk`) are handled by commented inline `# pyright: ignore[…]  # <lib>: <reason>` at their single boundary module — never a global rule downgrade.
- No implicit Any.
- No unknown or partially-known types.
- Every function must declare parameter and return types.
- Empty collections must be explicitly typed.
- Generic types must always specify type parameters.
- Use TypedDict for dictionary schemas.
- Use dataclasses for structured data.
- Use Protocol for interfaces.
- Use cast() only when unavoidable and document why.
- `# type: ignore` is prohibited anywhere in the tree; an unavoidable suppression uses `# pyright: ignore[<rule>]  # <reason>` with a specific rule code and a reason.
- Public APIs must be fully typed.

---

## ps-service

### Project Structure

- Component module names under `ps_service/` must match the "Domain path" column of the [component list](../../architecture/components/), via a mechanical transform: take the domain path's last segment and insert underscores at word boundaries (`ps.service.domainmapper` → `ps_service/domain_mapper/`). If a module is renamed, update the domain path in the component list in the same change — they must never drift apart.

### Naming Conventions

- Component package names are nouns matching their architectural component (`query_engine`, `domain_mapper`), not generic terms.

### Data Modeling

- Use **Pydantic** for fixed-shape domain entities that cross component boundaries — the PS Conceptual Model types (Role, Requirement, Obligation, Capability, Policy, Standard, Control; see `ps-service/src/ps_service/domain_schema/definition.py`) — and for any REST/MCP API request/response payloads.
- Pydantic is also the default for LLM-structured-extraction outputs (LLM Interface, Domain Mapper) — pass a Pydantic model as the response schema rather than hand-parsing LLM text.
- Do **not** model raw Cypher query results as per-entity Pydantic models — their shape depends on the query. Use a single generic envelope instead: `QueryResult(columns: list[str], rows: list[list[Any]], row_count: int)`, matching the shape `ps_service.query_engine` returns.
- At a trust boundary (MCP tool args, REST payloads), a Pydantic model is a validation control, not just a modeling convenience — use `Field()` constraints (`min_length`, `pattern`, etc.) on anything that flows into query construction, file paths, or a further LLM call. Static typing (see Types Handling) catches shape mismatches at dev-time; it does not validate values at runtime.

### Query Safety

- Parameterize Cypher queries: pass values via `params={...}`, never interpolate them into the query string — follow the existing precedent in `ps-service/src/ps_service/api/export_orchestration.py`'s `baseline_graph.query(_EXISTENCE_QUERY, params={"id": instrument_id})`.
- The one exception is labels/relationship types, which Cypher cannot parameterize (see `f"MATCH (n:{label}) ..."` in `ps-service/src/ps_service/company_merge/graph_writer.py`) — validate against the allow-list of known schema labels (`ps-service/src/ps_service/domain_schema/definition.py`) before interpolating; never interpolate a raw user- or LLM-supplied string there.
- The write-clause regex guard (`query_engine/cypher_query.py`'s `_WRITE_CLAUSE`) is defense-in-depth. The boundary is the server-side call: the read-only query surface (Query Engine, MCP Interface) must send every query through the gateway's `ReadOnlyGraph`, which calls `GRAPH.RO_QUERY` ([Read-only enforcement](../../architecture/ps-service/query-engine/#read-only-enforcement)).
- Bound query cost: both a query execution timeout and a result-size cap are enforced in the read-only query surface (Query Engine / MCP Interface) — the timeout via `graph.query`'s native `timeout=` kwarg (FalkorDB aborts server-side), the row cap via caller-side Python truncation of the returned rows (never FalkorDB's global `RESULTSET_SIZE`/`GRAPH.CONFIG SET`, which is instance-wide).

### API Patterns

- REST framework: **FastAPI** — chosen for its native Pydantic integration (already mandated above for REST/MCP request/response payloads), async support matching the rest of `ps-service`, and auto-generated OpenAPI docs.
- Routing, middleware, and dependency-injection conventions for `ps_service/api/`:
  - **Routing**: one `APIRouter` per concern, built by a `build_*_router()` factory (no module-level singleton router — mirrors `create_app` being a factory), included via `app.include_router(...)` inside `create_app`. `main.py`'s own probes `/livez` and `/readyz`, and the `/.well-known/` metadata routes, keep `app.add_api_route`: they are Process Harness and auth plumbing, not client API. The client status endpoint `GET /status` is an ordinary route of the `api` router; it reads the harness's recorded readiness through `app.state`, like every other collaborator.
  - **Config injection**: `create_app` sets `app.state.config = config`; routes depend on `get_service_config(request) -> ServiceConfig`, which returns `request.app.state.config`. No closure over `create_app`, no module global.
  - **Collaborator injection**: the pipeline stage/adapter/graph-opener bundle is a provider dependency (`provide_pipeline_dependencies`) overridden in tests via `app.dependency_overrides` — the idiomatic FastAPI seam, never monkeypatching.
  - **Run-id**: `provide_run_id` is an **`async def` generator** dependency (`with bind_run_context() as run_id: request.state.run_id = run_id; yield run_id`). It must be async, not a sync generator (a sync generator dependency is entered on a worker thread via `run_in_threadpool`, so the `contextvars` binding is lost to the endpoint) and not `BaseHTTPMiddleware` (its `dispatch` runs the endpoint in a separate task the binding does not reach).
  - **Blocking work**: endpoints are `async def`; the synchronous pipeline calls are dispatched with `from fastapi.concurrency import run_in_threadpool`.
  - **Errors**: routes raise an `ApiError` subclass, never `fastapi.HTTPException` with free text; `register_exception_handlers(app)` in `create_app` shapes every response body.
  - **Payloads**: every request/response body is a Pydantic model in `api/models.py` with `Field()` constraints on any value reaching query construction, a filesystem path, or an LLM call; request models add `model_config = ConfigDict(extra="forbid")`.

### Entrypoint / Process Lifecycle Patterns

- The `ps-service` entrypoint runs as a FastAPI app served by `uvicorn`, invoked programmatically — no custom `asyncio` signal handling. SIGTERM/SIGINT graceful shutdown is delegated entirely to uvicorn's built-in handling, with `timeout_graceful_shutdown` set explicitly rather than left at its default.
- Startup and shutdown logic lives in FastAPI's `lifespan` context manager, not the deprecated `@app.on_event(...)` decorators.
- Health is split into two probe endpoints, matching the standard liveness/readiness distinction — do not collapse them into one:
  - `/livez` (liveness, also the startup probe) — reports "alive" as soon as the ASGI server is accepting connections, independent of startup progress. Must never check external dependencies: a dependency outage should never cause a liveness failure/restart.
  - `/readyz` (readiness) — reports "ready" only once startup has completed and every dependency in `_GATING_DEPENDENCIES` (`main.py`) is healthy: FalkorDB, the PS state Postgres and the startup replay of the graph mutation log. Add a new dependency that must hold back traffic to that set.
- The probes are in-cluster only and unauthenticated; `/status` is the client-facing status surface.
- Readiness state is process-local (e.g. a module-level flag set inside `lifespan`) — valid under the current single-worker assumption; revisit if `ps_service/api/` ever runs multi-worker (same open item already flagged for Logging's multi-process write safety).

### Logging Conventions

- Service code logs only through `ps_service.logging.emit_log_entry`; there is no level concept. A `print` or a stdlib `logging` call in service code is reserved for startup and command-line entry points that run before the facade is configured, and for the facade's own last-resort fallback.
- Current field set: `component`, `action`, `outcome`, optional `entity_id`, `duration_ms`, `run_id` (bound by `bind_run_context`) and a Unix-epoch timestamp; anything else goes in `extra`. `ps_service/logging/models.py` is the single definition.
- Current outcome labels are not a closed set. `failed` is the only label mirrored to stderr, so it is the ERROR-equivalent: use it for unexpected failures only, never for an expected user condition. Prefer `succeeded` and `failed`.
- Target state, not current behaviour: a closed outcome vocabulary.
- Never log secrets, tokens, prompts, policy text, user identifiers or raw exception text. Log the exception class name, or pass the exception through `stage_failure_detail` when the text is needed.

### MCP Interface Patterns

- **Delegate, don't reimplement**: an MCP tool function is a thin wrapper over existing engine logic — e.g. `cypher_tools.py`'s `run-cypher` tool calls `ps_service.query_engine.execute_cypher_query` in-process rather than reimplementing query execution or the write-clause guard, which live only in `ps_service.query_engine.cypher_query`. Validation and guards live in exactly one place; the MCP layer never duplicates them.
- **Errors are return values, not exceptions**: a tool function catches failures from its delegate and returns an `error[<code>]: ...` string rather than raising, built with `tool_errors.tool_error_from(exc)` for a typed error or `tool_error(code, message)` for a fixed one, never by hand — propagate the delegate's *result-shaped* error verbatim (e.g. a Cypher syntax error), but sanitize anything lower-level (driver internals, connection details, file paths) before it crosses the MCP boundary. Differs from ps-service's domain-specific-exception pattern and ps-cli's `PsCliError` pattern: the MCP protocol conveys failure through the result payload, not a raised exception.
- **Tool docstrings are client-facing**: a `@server.tool()` function's docstring is read by the calling LLM client to decide how and when to invoke the tool — it is tool-usage guidance (expected input shape, return shape, what triggers the error case), not an internal implementation note for other developers.
- **Tool names follow one convention**: lower-kebab-case, at least two words, verb-first, with the verb taken from the documented set in the container architecture's "Tool naming convention" table ([MCP Interface](../../architecture/ps-service/mcp-interface/#tool-naming-convention)). `test_tool_naming_convention.py` enforces it on every registered tool.

### LLM Interface Patterns

- Treat ingested/document-sourced and graph-sourced content as untrusted data, never as instructions — never interpolate it directly into a system/instruction prompt. Delimit it clearly (e.g. a dedicated user-content field or tag) so the model can distinguish data from instructions.
- This applies wherever ingested content reaches an LLM, not only inside `llm_interface`/`domain_mapper` — MCP Interface returns graph content to external LLM clients (e.g. Claude via the PS Question Skill), and regulation/policy text ingested into the graph may itself contain crafted text. Treat that return path with the same untrusted-content handling.

### Error Handling

- Domain-specific exception types per component, not generic `Exception`/`ValueError` — follow the existing precedent already established within `ps-service` itself (e.g. `IngestionPersistenceError`, `DomainMapperExtractionError`, `CompanyMergeValidationError`) rather than returning ambiguous error strings.
- Result types (e.g. `MergeResult`, `IngestResult`) are acceptable for operations with a meaningful success payload alongside possible partial failure — already used this way elsewhere in `ps-service` (`ingestion/models.py`'s `IngestResult`, `company_merge/models.py`'s `MergeResult`).

### Configuration & Secrets

- Environment variable convention: `PS_<COMPONENT>_<SETTING>`, e.g. `PS_FALKORDB_HOST`, `PS_FALKORDB_PORT`, `PS_FALKORDB_GRAPH` — as read in `ps-service/src/ps_service/config.py`.
- LLM Interface routing config: `PS_LLMINTERFACE_MODEL` (chat model for `RouteCompletion`), `PS_LLMINTERFACE_EMBED_MODEL` (embedding model for `RouteEmbedding`) — plain model-name strings passed directly to `litellm.completion(model=...)`/`litellm.embedding(model=...)`, no router/fallback config. Both are new fields on the same `ServiceConfig` (`ps_service/config.py`), resolved by the same `load_config()` call as `PS_SERVICE_*`/`PS_LOGGING_DIR` — no separate config module. Provider credentials are never part of this config; LiteLLM resolves them from its own provider-specific env vars per the Common section's Configuration & Secrets rule above.

---

## ps-cli

These patterns are adapted from the proven shape of the `gh-tt` CLI (a separate, mature repo used as reference).

### Entry Point & Command Dispatch

- **Thin entry point**: `__main__.py` only imports and calls a single `main()` from the package's top-level CLI module — no logic lives in `__main__.py` itself.
- **Dispatch, not branching**: `main()` parses args, then dispatches via a `dict[str, Callable]` mapping command name → handler function, not a long `if`/`elif` chain. Each subcommand's logic lives in its own handler function.

### Argument Parsing

- Use `argparse` with parent parsers for flags shared across subcommands (e.g. `-v`/`--verbose`), one subparser per command, `add_mutually_exclusive_group()` for conflicting options, and `set_defaults()` for values derived at parse time rather than computed ad hoc inside handlers. A shared flag's action should default to `argparse.SUPPRESS`, not a concrete value — a nested subparser is parsed into a fresh namespace and its attributes are then unconditionally copied onto the parent, so an ordinary default would let an unset flag on a leaf subparser silently clobber the same flag already given further up (e.g. before the subcommand name); read it back with `getattr(args, name, <fallback>)`.
- Format-validate a single argument's own value with a `type=` callback that raises `argparse.ArgumentTypeError` (an ordinary argparse usage error, exit 2) — not inside the handler via `assert_contract`. Reserve `assert_contract`/`PsCliError` for checks that need PS Service's response or other post-parse/business-logic context, or for genuinely cross-argument checks (flag combinations), which stay a post-`parse_args()` check in the parser-building function.
- Ship a top-level `--version` flag (prints the installed package version via `importlib.metadata.version`, returns 0) and let a bare invocation with no subcommand print full `--help` and return 0, rather than argparse's terser default required-argument error — both handled in `main()`/`run()` after parsing, not by making every subparser level optional.

### CLI Command Naming Convention

- **Shape**: `ps-cli <verb> <resource> [name] [flags]`, modeled on kubectl (`kubectl get pods`, `kubectl delete deployment web`). Each verb is a top-level `add_subparsers()` group; each resource is a leaf subparser under it — even when a verb currently has only one resource (e.g. `check regulations`) — so a later sibling resource needs no reshuffle of the group structure.
- **Current verb vocabulary**:
  - `get` — read-only lookup/listing (e.g. `get health`).
  - `ingest` — bring new content into PS Service (e.g. `ingest document`).
  - `export` — write an instrument's artifact out of PS Service (e.g. `export instrument`).
  - `auth` — manage the signed-in session (`login`, `status`, `logout`).
  - `config` — manage named contexts. The one exception group: it does not nest `config <verb> <resource>`, instead mirroring kubectl's own `kubectl config` subcommands, whose leaves are verb-noun compounds (`set-context`/`use-context`/`get-contexts`).
- **A new command** takes a `<verb> <resource>` shape consistent with the existing groups rather than a new top-level group or a bespoke spelling.

### Error Handling

- **Single user-facing error type**: user-facing errors (invalid state, missing precondition, bad input) are raised as one `PsCliError` exception via an `assert_contract(*, contract: bool, msg: str, hint: str | None = None)` helper — not the many domain-specific exception types used in `ps-service`. `PsCliError` is caught in one `try/except` around command dispatch in `main()`; format as `❌ {msg}` (plus `💡 {hint}` on its own line, if given) to stderr, then `sys.exit(1)`. Success falls through to an explicit `sys.exit(0)`.
- **Three-way exit-code split at the dispatch boundary** (a deliberate, narrow exception to the general "let bugs crash" principle below — confirmed for `run()`'s single dispatch boundary specifically, not a blanket reversal): the same `try/except` also catches `KeyboardInterrupt` (the operator cancelled — this is not a bug — print a short cancellation line to stderr, `sys.exit(130)`, matching the POSIX SIGINT convention) and, separately, any other `Exception` (an unhandled bug — print `{type(exc).__name__}: {exc}` to stderr, `sys.exit(2)`). `BaseException` subtypes other than `KeyboardInterrupt` (e.g. `SystemExit`, from argparse's own `--help`/a parse error) are not caught here and propagate unaffected.
- **Let bugs crash — everywhere else**: outside that one dispatch boundary, exceptions that are not `PsCliError` are bugs, not user errors — do not catch them into a generic error message. Let them propagate with a full traceback. Standard Python tracebacks don't print local variable values, so this is safe by default — but if enhanced/pretty-traceback tooling (e.g. `rich`, anything that dumps locals) is ever added, it must not be enabled where a local could hold a secret (an API key or token passed as a function argument).
- Under `-v`/`--verbose`: for `PsCliError`, print the failure site (`🔦 @ {file}:{line}`, the innermost frame of the caught error's traceback) after the formatted message — a lightweight diagnostic short of a full traceback. For the unexpected-`Exception` branch above, print the *full* traceback instead — the one-line pointer isn't enough to diagnose a genuine bug, and unlike the general case this path's default output is already summarized, not silent.

### Output

- **Silence on success**: no output unless the command's purpose is to print something (e.g. a query result). Silence signals success, matching standard CLI conventions (`git`, unix tools) — do not add progress/informational prints "just in case."

### Configuration & Secrets

- Ship a default config file inside the package and fail fast (assert it exists) if it's missing; merge a project-root override file over the defaults (deep-merge, override wins) rather than requiring every setting to be redefined per project.

### Testing Patterns

- Mark tests that invoke real external processes (`gh`, `git`, FalkorDB) as `integration`, separate from fast mock-based `unittest` tests, so the default test run stays fast — mirrors the `unittest`/`integration`/`smoke`/`dev` marker split `gh-tt` uses.

---

## Open Decisions

Not yet coding patterns — each needs a decision before the area it touches ships, tracked here instead of as asides inside the topic sections above.

- **API rate limiting**: Authentication is decided and implemented (generic OIDC bearer-token validation via `ps_service/auth/`, shared by both REST middleware and MCP Interface's `MCPServer(token_verifier=...)` hook; the local-test bypass remains the loopback-only exception). Rate limiting for a network-reachable deployment remains genuinely open and is not addressed by authentication.
- **PII handling**: ingested content may contain PII (this system explicitly models GDPR). Needs a product/legal decision on retention/logging limits and third-party LLM data-processing terms before ingesting real business data.
