---
title: Domain Schema
description: The code definition of the compliance graph, and what is generated from it.
---

Domain Schema is the code definition of the compliance graph: its node labels, properties, edge types and cardinalities. Documents, the intake JSON Schema and the text of the `get-domain-concepts` tool are generated from it, and other components read labels and enum values from it.

## Domain Concepts

None — the component holds the schema of the domain concepts defined in the [Domain model](../../../../reference/domain-model/); it adds no concept of its own. The operational and graph-log entities that are not graph nodes are outside it.

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python package) | None | Python 3.14 | `ps-service/src/ps_service/domain_schema/` | `ps_service.domain_schema` |

### No side effects

Importing the package does no I/O. The model, the derivation helpers, the profile application and the slim renderer are functions of their arguments. Only the freshness check and the command line read or write files.

### One definition

Documents, the intake JSON Schema and the slim schema are rendered from `DOMAIN_SCHEMA`. Tests pin hand-written vocabularies elsewhere to it, apart from a short list of named, justified exceptions in `vocabulary_exceptions.py`. The Graph Write Gateway builds its label allow-list from the schema and those exceptions, and Export reads the exceptions too. The allow-lists of Restore stay independent of this package.

### Intake schema

The intake JSON Schema is the base schema narrowed by a profile (`INTAKE_PROFILE`). System-minted properties and edges are absent, `source_type` is fixed to `internal` and `confidence` is optional on every node. PS Service and `ps-cli` each package a copy of the file.

### Command line

Run it as `uv run python -m ps_service.domain_schema <command>`.

| Command | Effect |
|---|---|
| `check` | Compares the generated artifacts with the committed ones. Exits 1 on drift and 2 when an artifact is missing. |
| `write-docs` | Rewrites the generated regions of the two documents. It does not write the intake schema files. |
| `print-intake` | Prints the generated intake JSON Schema to stdout. |
| `measure` | Prints the character counts of the packaged domain-concepts document and of the slim schema. |

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/domain_schema/__init__.py` | Package front door — re-exports only | — |
| `ps-service/src/ps_service/domain_schema/definition.py` | `DOMAIN_SCHEMA` | — |
| `ps-service/src/ps_service/domain_schema/model.py` | Frozen schema dataclasses | — |
| `ps-service/src/ps_service/domain_schema/derivation.py` | Property, patchable-field and enum lookups | LookUpSchemaFacts |
| `ps-service/src/ps_service/domain_schema/profile.py` | Derive a narrower schema view | — |
| `ps-service/src/ps_service/domain_schema/intake.py` | `INTAKE_PROFILE` and the intake JSON Schema generation | GenerateIntakeSchema |
| `ps-service/src/ps_service/domain_schema/render_slim.py` | Slim schema text for the `get-domain-concepts` tool | RenderSlimSchema |
| `ps-service/src/ps_service/domain_schema/render_doc.py` | Generated regions of the domain-concepts document and the domain model page | CheckArtifactFreshness |
| `ps-service/src/ps_service/domain_schema/freshness.py` | Drift check and regeneration of generated artifacts | CheckArtifactFreshness |
| `ps-service/src/ps_service/domain_schema/json_layout.py` | JSON serializer that reproduces the committed layout of the intake schema | — |
| `ps-service/src/ps_service/domain_schema/errors.py` | Domain-specific exception types | — |
| `ps-service/src/ps_service/domain_schema/vocabulary_exceptions.py` | Named exceptions to "every graph name is in the schema" | — |
| `ps-service/src/ps_service/domain_schema/__main__.py` | Command line | CheckArtifactFreshness |

## Actions

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| LookUpSchemaFacts | Return a property, its patchable fields or its enum values by node label and property name | No (internal call) | n/a | None | None | None | None | < 1ms | Yes | A name not in the schema raises `DomainSchemaError` |
| RenderSlimSchema | Render labels, properties and edges as the plain text the `get-domain-concepts` tool serves | No (internal call) | n/a | None | None | None | None | < 10ms | Yes | n/a |
| GenerateIntakeSchema | Derive the internal intake JSON Schema from the base schema and the intake profile | No (internal call) | n/a | None | None | None | None | < 10ms | Yes | An invalid profile raises `SchemaProfileError` |
| CheckArtifactFreshness | Regenerate every artifact (the two documents and both copies of the intake schema) in memory and report each that differs from the committed text | No (command line and pre-commit) | n/a | None | None | `check` writes nothing; `write-docs` rewrites the marked regions of the packaged domain-concepts document and of the domain model page of the site | Local filesystem | < 5s | Yes | Drift exits 1; a missing artifact exits 2 |
