---
title: LLM Interface
description: Sends chat and embedding requests to the language model provider.
---

LLM Interface is the one place where PS Service calls a language model provider. It sends chat, schema-constrained chat and embedding requests through LiteLLM, and it records in [Dependency Health](../dependency-health/) whether the provider answered.

## Domain Concepts

None — shared infrastructure utility.

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python package) | LiteLLM | Python 3.14 | `ps-service/src/ps_service/llm_interface/` | `ps_service.llm_interface` |

### Consumers

Consuming components pass a model name and never see a provider's credentials or configuration.

| Request | Used by |
|---|---|
| Chat completion | Domain Mapper, for extraction and derivation |
| Embedding | Company Merge, to match Capabilities by meaning; Export, to backfill embeddings |
| Structured completion | No component yet |

Query Engine and Regulatory Change Monitor may use it later, per the Solution Architecture.

### Models and credentials

- `PS_LLMINTERFACE_MODEL` and `PS_LLMINTERFACE_EMBED_MODEL` name the chat and the embedding model, each as `<provider>/<model>`.
- LiteLLM reads the provider credentials from its own environment variables, for example `AZURE_API_KEY`, `AZURE_API_BASE` and `AZURE_API_VERSION` for `azure/*` models. This component never passes them.
- The component has no storage or rotation of credentials.

### Timeouts and retries

A call has a timeout of 60 seconds unless the caller gives another one. An embedding timeout is cut to whole seconds, because LiteLLM takes an integer there. The component makes one LiteLLM call per request and sets no retry count, so any retry is LiteLLM's own.

### Health and logging

- A provider error marks LLM Interface unhealthy. Any response marks it healthy, also one that is empty or does not match the schema, because the provider was reachable.
- A log entry carries the model name and the duration, never prompt, completion or embedding content.
- `route_completion` and `route_embedding` write no log entry for an empty or malformed response. `route_structured_completion` logs every outcome.
- Log only `str(exc)` of an `LlmResponseSchemaError`. Its traceback prints the provider text.

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/llm_interface/__init__.py` | Package front door — re-exports only | — |
| `ps-service/src/ps_service/llm_interface/client.py` | `CompletionCaller`/`EmbeddingCaller`/`StructuredCompletionCaller` DI seams; `default_completion_caller`/`default_embedding_caller`/`default_structured_completion_caller`, the real `litellm.completion`/`litellm.embedding` callers | — |
| `ps-service/src/ps_service/llm_interface/completion.py` | `route_completion` | RouteCompletion |
| `ps-service/src/ps_service/llm_interface/structured_completion.py` | `route_structured_completion` | RouteStructuredCompletion |
| `ps-service/src/ps_service/llm_interface/embedding.py` | `route_embedding` | RouteEmbedding |
| `ps-service/src/ps_service/llm_interface/connectivity.py` | `check_connectivity` | CheckConnectivity |
| `ps-service/src/ps_service/llm_interface/models.py` | `ChatMessage`, `CompletionResult`, `EmbeddingResult`, `StructuredCompletionResult` | — |
| `ps-service/src/ps_service/llm_interface/errors.py` | `LlmProviderError`, `LlmResponseSchemaError` | — |
| `ps-service/src/ps_service/llm_interface/_logging_support.py` | Shared `log` helper for `route_completion`/`route_embedding`/`route_structured_completion` | — |

## Actions

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| RouteCompletion | Route a chat completion request from a consuming component to the configured LLM Provider via LiteLLM | No (internal call) | n/a | LLM Provider is configured (model name and LiteLLM's provider environment variables) | None beyond returning the completion | Network call to LLM Provider; potential cost/quota consumption | LLM Provider (via LiteLLM) | Bounded by the call timeout (60 s by default); no target set | No (chat completions are not guaranteed deterministic) | Provider errors (rate limit, timeout, auth failure) surface as `LlmProviderError` and mark LLM Interface unhealthy; an empty or malformed response also raises `LlmProviderError`, but leaves it healthy; the component sets no retry policy |
| RouteStructuredCompletion | Route a chat completion whose response the provider must shape to a caller-supplied Pydantic model | No (internal call) | n/a | LLM Provider is configured (model name and LiteLLM's provider environment variables) and the model supports provider-enforced response schemas (`litellm.utils.supports_response_schema`) — otherwise the call fails fast without contacting the provider | None beyond returning the validated instance | Network call to LLM Provider; potential cost/quota consumption | LLM Provider (via LiteLLM) | Bounded by the call timeout (60 s by default); no target set | No (chat completions are not guaranteed deterministic) | Provider errors surface as `LlmProviderError` (and mark LLM Interface unhealthy); a non-conforming or unparseable response surfaces as `LlmResponseSchemaError` with the provider text reachable only via `__cause__`, and leaves LLM Interface healthy; an unsupported model raises `LlmProviderError` before any call is made |
| RouteEmbedding | Route an embedding request from a consuming component to the configured LLM Provider via LiteLLM | No (internal call) | n/a | LLM Provider is configured (model name and LiteLLM's provider environment variables) | None beyond returning the embedding vector | Network call to LLM Provider; potential cost/quota consumption | LLM Provider (via LiteLLM) | Bounded by the call timeout (60 s by default); no target set | Yes (embeddings are deterministic for a fixed model/input, unlike chat completions) | Provider errors (rate limit, timeout, auth failure) surface as `LlmProviderError` and mark LLM Interface unhealthy; an empty or malformed response also raises `LlmProviderError`, but leaves it healthy; the component sets no retry policy |
| CheckConnectivity | Confirm the configured LLM Provider is reachable for both completion and embedding — Process Harness's startup probe | No (internal call) | n/a | `PS_LLMINTERFACE_MODEL` and `PS_LLMINTERFACE_EMBED_MODEL` are both set. Configuration leaves them optional, but this probe fails when either is unset | Records the outcome in Dependency Health | One real (minimal) completion call, then one real (minimal) embedding call; none when a model is unset; potential cost/quota consumption | LLM Provider (via LiteLLM) | Bounded by the call timeout (60 s by default); no target set | No | Raises `LlmProviderError` for an unconfigured model or a failed call; runs once at startup and never from a `/readyz` poll, because each probe costs quota (see [Process Harness](../process-harness/)) |
