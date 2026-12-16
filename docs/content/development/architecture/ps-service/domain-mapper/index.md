---
title: Domain Mapper
description: Turns the native graph of a source into Roles, Requirements, Obligations and Capabilities.
---

The Domain Mapper turns the native graph that [Ingestion](../ingestion/) stored into the first half of the compliance model.
With the help of a language model, it extracts Roles and Requirements and derives Obligations and Capabilities. It writes
them to the baseline graph of that one regulation, which [Company Merge](../company-merge/) then merges into the company
graph. It runs for external regulations only: for an internal document, Ingestion writes the baseline graph itself.

## Domain Concepts

The id formula of every node is in [Domain model](../../../../reference/domain-model/#ids).

### Role

#### Constraints

| Constraint | Description |
|---|---|
| Immutable once created, except by a cleanup merge | Stable reference data that Obligations attach to. A Compliance Officer can merge two Roles defined by the same RegulatoryInstrument, see [Duplicate Roles](#duplicate-roles) |
| RegulatoryInstrument-scoped identity | Distinct nodes per defining regulation, even for semantically similar roles across regulations |

#### Attributes

| Attribute | Description | Type | Min | Max | Rules |
|---|---|---|---|---|---|
| `name` | Role name, normalised (see [Extraction](#extraction)) | string | — | — | Required |
| `description` | Free-text description | string | — | — | Optional |
| `confidence` | Extraction confidence | float | 0.0 | 1.0 | Required, always recorded |

### Requirement

#### Constraints

| Constraint | Description |
|---|---|
| Read-only once created | `deprecated` is reserved for a Requirement that a new regulation version supersedes. No component sets it today |
| Paragraph-level granularity | One Requirement per independently-bundled duty, not per article. If two different duties get the same id, the later ones get the suffix `#2`, `#3` and so on |

#### Attributes

| Attribute | Description | Type | Min | Max | Rules |
|---|---|---|---|---|---|
| `text` | Requirement text | string | — | — | Required |
| `type` | `requirement` \| `prohibition` \| `recommendation` | enum | — | — | Required |
| `status` | `active` \| `deprecated` | enum | — | — | Optional in the model; the Domain Mapper always sets `active` |
| `confidence` | Extraction confidence | float | 0.0 | 1.0 | Required, always recorded |

### Obligation

The Domain Mapper matches or mints an Obligation per Role, within one source. There is no cross-source convergence for
Obligations, because an Obligation is a weak entity of exactly one Role. [Company Merge](../company-merge/) persists it per
source, like Role and Requirement.

#### Constraints

| Constraint | Description |
|---|---|
| Role-scoped weak-entity identity | `obl_{slug}_{hash}`, where the hash is derived from the duty statement **and its defining Role**. An Obligation is therefore never shared across regulations, and `Role → Obligation` `1 : 0..*` is structural, not a rule that extraction must honour |
| No `source_ref` | Provenance is recoverable transitively via `SATISFIED_BY` → `EXPRESSES`; never duplicated onto this node |

#### Attributes

| Attribute | Description | Type | Min | Max | Rules |
|---|---|---|---|---|---|
| `text` | Duty statement | string | — | — | Required |
| `confidence` | Match/mint confidence | float | 0.0 | 1.0 | Required, always recorded |

### Capability / Policy

For an external source, the Domain Mapper performs the per-source match/mint step for Capability. For an internal source,
Ingestion's internal-seed adapter mints both Capability and Policy. The Domain Mapper never writes a Policy.

The attribute tables are under [Company Merge](../company-merge/), which owns cross-source convergence of Capability and the
import of Policy. See also [Domain Concepts to Component Mapping](../#domain-concepts-and-their-components).

### Standard

The Domain Mapper does not write Standards. For `source_type: internal`, Ingestion's internal-seed adapter mints them from
the intake document. Other Standards are written by people through [Policy Lifecycle](../policy-lifecycle/). The table holds
the main properties; [Domain model](../../../../reference/domain-model/#standard) has all of them.

#### Constraints

| Constraint | Description |
|---|---|
| Weak-entity identity | `std_{slug}_{hash}`: the slug is the Standard's own `title`, the hash is derived from its Policy's id and the title. Scoped to exactly one Policy, so no cross-source dedup is needed. `version` is not part of the id |

#### Attributes

| Attribute | Description | Type | Min | Max | Rules |
|---|---|---|---|---|---|
| `title` | Standard title | string | — | — | Required |
| `description` | Free-text description | string | — | — | Optional |
| `implementation_status` | `draft` \| `implemented` \| `reviewed` \| `deprecated` | enum | — | — | Required |
| `status` | Governance status | enum | — | — | Required; the internal-seed adapter copies it from the Policy |
| `version` | Version identifier | string | — | — | Optional |

### Control

The Domain Mapper does not write Controls. For `source_type: internal`, Ingestion's internal-seed adapter mints them from the
intake document. Other Controls are written by people through [Policy Lifecycle](../policy-lifecycle/). The table holds the
main properties; [Domain model](../../../../reference/domain-model/#control) has all of them.

The operational fields (`execution_frequency`, `last_test_date`, `next_review_date`, `evidence_ref`) are stored only if the
intake document gives them. Otherwise they stay absent until engineering teams fill them in during implementation and
testing.

#### Constraints

| Constraint | Description |
|---|---|
| Weak-entity identity | `ctrl_{slug}_{hash}`: the slug is the Control's own `title`, the hash is derived from its Standard's id and the title. Scoped to exactly one Standard, so no cross-source dedup is needed. `type` is not part of the id |

#### Attributes

| Attribute | Description | Type | Min | Max | Rules |
|---|---|---|---|---|---|
| `type` | `automated` \| `manual` | enum | — | — | Required |
| `title` | Control title | string | — | — | Required |
| `description` | Free-text description | string | — | — | Optional |
| `implementation_status` | `planned` \| `implemented` \| `reviewed` \| `deprecated` | enum | — | — | Required |
| `status` | Governance status | enum | — | — | Required; the internal-seed adapter copies it from the Policy at the root of the tree |
| `execution_frequency` | Re-verification cadence | string | — | — | Optional; operational |
| `last_test_date` | Last verification date | date (ISO 8601) | — | — | Optional; operational |
| `next_review_date` | Next scheduled verification | date (ISO 8601) | — | — | Optional; operational |
| `evidence_ref` | Opaque pointer into an external evidence/audit store (out of scope here) | string | — | — | Optional; operational |

## Kind

| Kind | Framework | Language | Project Pattern | Namespace Pattern |
|---|---|---|---|---|
| Internal component (Python package) | None (calls LLM Interface) | Python 3.14 | `ps-service/src/ps_service/domain_mapper/`, adapters under `ps-service/src/ps_service/domain_mapper/adapters/` | `ps_service.domain_mapper`, `ps_service.domain_mapper.adapters` |

### Adapters

- The Domain Mapper reads the native structural graph through a Domain Mapping Adapter
  (`ps_service.domain_mapper.adapters.base`). There is one per regulatory source, paired 1:1 with that source's
  [Ingestion Adapter](../ingestion/#adapters). The Cellar/ELI adapter is the only one.
- The input shape that an adapter expects must match the output shape of its paired Ingestion Adapter exactly. Review and
  change the two together, never independently.
- The Cellar/ELI adapter reads Articles, Paragraphs and Annexes of one instrument version. Recitals, Chapters and Sections
  give no extraction unit.

### Scope

- The Domain Mapper stops at Capability.
- It is not invoked at all for `source_type: internal`. Ingestion's internal-seed adapter
  (`ps_service.ingestion.adapters.internal_seed`) mints Role through Control directly from the customer's intake document in
  one step, before Company Merge runs. This is permanent design, not a partial state.
- Everything that it writes lands in a **per-regulation baseline graph**, `{short}_baseline`, never directly in the company's
  merged graph. The internal-seed adapter writes its Policy, Standard and Control to the same kind of graph.
  [Company Merge](../company-merge/) is the component that merges this graph into the company graph.

### Extraction

1. The model is called once per extraction unit: a Paragraph, a whole Article without Paragraphs, or an Annex. If the answer
   for a unit cannot be parsed, the unit is logged and skipped, and the others continue.
2. Only actors become Roles. A candidate that the model does not flag as an actor (`role_is_actor`) is dropped.
3. A second pass reads the units whose heading contains the word "definitions", to find where each term is defined. The
   `source_ref` of a `DEFINES` edge is that place, or the first duty of the Role if the term is not defined.
4. The Role name is normalised before `role_id` is derived: repeated whitespace and one leading article are removed, and the
   last word is made singular. "Manufacturer" and "The manufacturers" are one Role.

### Derivation

- **Obligations.** One model call per Requirement matches an Obligation of the same Role or mints a new one. The code, not
  the model, makes equal texts of one Role one node.
- **Capabilities.** One model call per Obligation names one or more Capabilities. A Capability that already exists in this run
  is reused only after a separate verification call for that pair. If the verification rejects it, a more specific Capability
  is minted.
- An Obligation gets all of its `REQUIRES` edges or none.

### Confidence

LLM results always carry a `confidence` score. Low-confidence results are never dropped: confidence review is a downstream
governance concern, not a gate in this component.

### Graph writes

Every graph write is submitted to the [Graph Write Gateway](../graph-write-gateway/). The component holds no other path to
write to FalkorDB, and `ps-service/tests/domain_mapper/test_no_graph_write_path.py` is the guard.
`domain_mapper/falkordb_client.py` is a read-only client, which extraction, derivation, the adapters, the export orchestration
and Graph Cleanup read through. All LLM-derived values and ids are computed before a submit; the gateway never calls an LLM.

Each stage submits one group:

| Stage | Function | Content of the group, in order |
|---|---|---|
| Extraction | `persist_role_and_requirement_graph` | Instrument node, Roles, `DEFINES` edges, Requirements, `EXPRESSES` edges |
| Derivation | `persist_obligation_and_capability_graph` | Obligations, Capabilities, `HAS` edges, `SATISFIED_BY` edges, `REQUIRES` edges |

- **Atomic.** A failed group leaves no partial content. A run that fails after an earlier group was committed is completed by a
  re-run. If the model gives the same answers, the re-run ends at the digest of an uninterrupted run.
- **Repeats.** Nodes that occur more than once in a group are folded by label and id, later properties winning. Edges are
  folded by identity, the last one winning.
- **Missing endpoints.** Derivation's edges start at Roles and Requirements that are not in its group. One batched read per
  label, before the submit, finds which of them exist. An edge whose endpoint exists nowhere is dropped. Extraction needs no
  such read, because every endpoint is in its group.
- **Edge identity.** Every edge carries `{type}:{source id}->{target id}`, the scheme of the internal-seed path too, so one
  instrument yields the same edges whichever path ingested it. Before its group, each stage calls `stamp_legacy_edge_identity`,
  so that edges written before the gateway are stamped in place and a re-run adds no parallel edge.
- **Instrument node.** It is a copy of the native node's properties without `id`, which must not overwrite the node's key.
- **Audit anchor.** Both stages receive `submitter`, `baseline_graph_name` and the run's `audit_event_id` from the
  orchestrator: the same gateway and [audit event](../ingestion/#audit-anchor) as Ingestion. Extraction takes no
  `baseline_graph` handle; derivation takes one for its reads.

### Failures

- A failed read or write, including a refusal by the gateway, is a `DomainMapperPersistenceError` with the message
  `FalkorDB write failed: <sanitized text>`.
- A property that the gateway cannot store (a reserved key, a non-finite number) raises `DomainMapperPersistenceError` before
  anything is submitted.
- A stage also fails if the baseline graph lags its log, that is, if an earlier run committed a group that is not applied yet.
  Derivation checks this before its first read, before the existing-node read and after its submit. Extraction checks it
  after its submit.
- A failure of the LLM provider aborts the whole run.
- Without a gateway, a run that executes extraction or derivation is answered 503 before the baseline graph is opened, or
  fails in a sweep with `GraphWriteUnavailableError`. This includes a resume or repair run.
- A resume or repair run records one system-actor `ingestion_run.submit` row besides the sweep's own pair. An audit outage
  blocks such a resume.

### Known limits

**Adversarial source text.** The text of the regulation is sent in the user message, between `<regulation_text>` tags, and is
never put in the system prompt. There is no other mitigation: the extraction prompt does not tell the model to treat the text
as data, and misleading output is not detected. See
[Risks and open questions](../../risks/#regulation-text-can-influence-the-language-model).

**Extraction is not deterministic.** A retried run can word the same source text differently. The id of an Obligation, a Role
or a Capability is a hash of its text, so the same meaning can get a second id and is not caught as a duplicate. A
Requirement's id comes from its location, so a reworded one replaces the text of the node with that id, unless the model
splits the paragraph in another way. This is not mitigated for Requirements and Obligations.

### Duplicate Roles

Duplicate Roles within one instrument split its Obligations. Three measures limit them: only actors become Roles, names are
normalised, and Company Merge raises a Role near miss for a close pair within one instrument. The threshold for that near miss,
0.80 in the Helm chart, is provisional until it is calibrated on a live CRA run.

A Compliance Officer repairs the duplicates that remain with `merge-roles` ([Graph Cleanup](../graph-cleanup/)):

- The absorbed Role's Obligations move to the surviving Role.
- The absorbed Role and its `DEFINES` edge are deleted.
- A `MergedRole` marker stays, and Company Merge follows it.
- `unmerge-entities` reverses the merge.

Roles are not converged across instruments. A Role stays scoped to the instrument that defines it, even if another regulation
has a similar Role.

## Implementation Registration

| Path | Purpose | Implements |
|---|---|---|
| `ps-service/src/ps_service/domain_mapper/__init__.py` | Package front door, re-exports `extract_roles_and_requirements`, `derive_obligations_and_capabilities`; `DOMAIN_SCHEMA_VERSION`, the version of the model's shape that Export writes into an artifact | — |
| `ps-service/src/ps_service/domain_mapper/errors.py` | `DomainMapperExtractionError`, `DomainMapperDerivationError`, `DomainMapperPersistenceError`, `DomainMapperConfigurationError` | — |
| `ps-service/src/ps_service/domain_mapper/models.py` | `ExtractionUnit`, `RequirementCandidate`, `DefinedTermCandidate`, `ExtractionResult`, `RoleRequirements`, `ObligationAssignment`, `CapabilityDecision`, `CapabilityReuseVerdict`, `DerivationResult`, plus the internal node/edge shapes `graph_writer.py` persists | — |
| `ps-service/src/ps_service/domain_mapper/identity.py` | `role_id`, `requirement_id`, `obligation_id`, `capability_id`, `policy_id`, `standard_id`, `control_id`, `practice_area_id`, `risk_path_id` — pure functions implementing the [id formulas](../../../../reference/domain-model/#ids). `obligation_id()` is Role-scoped (hash of defining Role + duty statement). Ingestion's internal-seed adapter imports them too | — |
| `ps-service/src/ps_service/domain_mapper/role_names.py` | `normalise_role_name`, applied before `role_id`, and `role_name_key`, its case-insensitive comparison key. Small explicit rules, no inflection library: names that differ in more than whitespace, article or plural are not collapsed | ExtractRolesAndRequirements |
| `ps-service/src/ps_service/domain_mapper/prompts.py` | System prompts and response-parsing helpers for all five LLM calls (extraction, defined-term extraction, obligation derivation, capability derivation, capability reuse verification) | ExtractRolesAndRequirements, DeriveObligationsAndCapabilities |
| `ps-service/src/ps_service/domain_mapper/extraction.py` | `extract_roles_and_requirements()` — reads native units via the Domain Mapping Adapter, calls the LLM per unit, drops non-actors, runs the definitions pass, canonicalizes Roles, builds the Requirement graph with collision disambiguation, submits via `graph_writer.py` | ExtractRolesAndRequirements |
| `ps-service/src/ps_service/domain_mapper/derivation.py` | `derive_obligations_and_capabilities()` — reads Requirements back from the baseline graph by Role, runs the whole-run Obligation mint/match, then whole-run Capability mint/match with one verification LLM call per reuse proposal (a matched existing Capability, or a mint whose id is already registered), submits via `graph_writer.py` | DeriveObligationsAndCapabilities |
| `ps-service/src/ps_service/domain_mapper/graph_writer.py` | Builds and submits the gateway groups: `persist_role_and_requirement_graph` (validates every `role_id` first) and `persist_obligation_and_capability_graph` (reads the existing endpoints first). Issues no write query | ExtractRolesAndRequirements, DeriveObligationsAndCapabilities |
| `ps-service/src/ps_service/domain_mapper/falkordb_client.py` | `connect`/`connect_from_config`, `check_connectivity`, `select_graph`, `native_graph_name`, `baseline_graph_name`, `is_baseline_graph_name`, `GraphHandle` Protocol (read-only). Imports no driver: `connect` returns the gateway's `ReadOnlyDatabase`, so every read is `GRAPH.RO_QUERY` | CheckConnectivity (FalkorDB) |
| `ps-service/src/ps_service/domain_mapper/adapters/base.py` | `DomainMappingAdapter` Protocol | — |
| `ps-service/src/ps_service/domain_mapper/adapters/cellar_eli.py` | `CellarEliDomainMappingAdapter` — reads one version from a regulation's native structural graph (`{short}_native`), returns ordered `ExtractionUnit`s: one per `PARAGRAPH`, or per whole `ARTICLE` when it has none, then one per `ANNEX` | ExtractRolesAndRequirements |

## Actions

| Action | Purpose | Authentication Required | Authorization Scope | Pre-conditions | Post-conditions | Side Effects | External Dependencies | Processing Time (SLA) | Idempotent | Error Handling Strategy |
|---|---|---|---|---|---|---|---|---|---|---|
| ExtractRolesAndRequirements | Read the native structural graph via the paired Domain Mapping Adapter; LLM-driven extraction of Role/Requirement, with `DEFINES`/`EXPRESSES` edges carrying `source_ref` (the native graph's `citation_ref`) | No (internal call — the entry points enforce the `ComplianceOfficer` gate) | n/a | `PersistNativeStructuralGraph` completed for this regulation | Role/Requirement nodes exist with confidence scores and provenance edges. A non-actor candidate has no Role, Requirement or Obligation. The run summary reports `roles_minted` and `non_actor_roles_dropped` | Reads FalkorDB; writes it through the Graph Write Gateway; calls LLM Interface; logs each dropped non-actor as `non_actor_role_dropped` | LLM Interface, Graph Write Gateway, FalkorDB | Not yet set — bounded by LLM latency | No (LLM extraction is not guaranteed deterministic) | Low-confidence extractions are recorded, not dropped. A candidate without a strict boolean `role_is_actor` is malformed. A malformed unit is logged, counted as `skipped_units` and skipped. A missing instrument node is a `DomainMapperExtractionError`; a failed write is a `DomainMapperPersistenceError` |
| DeriveObligationsAndCapabilities | Match/mint Obligation per Requirement (`SATISFIED_BY`), with `HAS` set from its Role; match/mint Capability per Obligation (`REQUIRES`) | No (internal call — the entry points enforce the `ComplianceOfficer` gate) | n/a | ExtractRolesAndRequirements completed | Every Requirement that resolves has ≥1 `SATISFIED_BY`. Every Obligation has ≥1 `REQUIRES` or is surfaced as unmatched, with one exception: a well-formed answer with an empty `capabilities` list leaves the Obligation without `REQUIRES` edges and does not surface it. A reused Capability (matched, or re-minted under an already-registered id) is attached only after a verification verdict | Reads FalkorDB; writes it through the Graph Write Gateway; calls LLM Interface; logs each verdict as `verify_capability_reuse` | LLM Interface, Graph Write Gateway, FalkorDB | Not yet set | No | A Requirement that can't be matched, and an Obligation whose Capability answer is malformed or unresolvable, are surfaced in the result and logged as `unmatched`; derivation continues for the others. The same holds for a malformed verification answer, and for a verifier-minted name that collides with an existing Capability: the Obligation gets no `REQUIRES` edge. A Requirement whose `role_id` names no Role fails the stage before any LLM call (`DomainMapperDerivationError`). An LLM Interface failure aborts the whole run |
