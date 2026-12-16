---
title: Domain model
description: Every node, property and relationship of the compliance graph, with its id pattern.
---

For the ideas behind the model, see [The compliance graph](../../concepts/compliance-graph/).

Cardinality reads `S : T`: `S` source nodes for each target node, and `T` target nodes for each source node. `1..*` means
one or more, `0..*` zero or more. In the tables of a node, the two sides of an inbound relationship are swapped, so the
node itself always comes first.

## Nodes

| Node | Layer | Written by |
| --- | --- | --- |
| [`RegulatoryInstrument`](#regulatory-instrument) | Compliance spine | Regulatory text |
| [`Role`](#role) | Compliance spine | Regulatory text |
| [`Requirement`](#requirement) | Compliance spine | Regulatory text |
| [`Obligation`](#obligation) | Compliance spine | Regulatory text |
| [`Capability`](#capability) | Compliance spine | Regulatory text |
| [`Policy`](#policy) | Compliance spine | Your organization |
| [`Standard`](#standard) | Compliance spine | Your organization |
| [`Control`](#control) | Compliance spine | Your organization |
| [`PracticeArea`](#practicearea) | Classification | Your organization |
| [`RiskPath`](#riskpath) | Classification | Your organization |

For an internal instrument, your organization writes all of them.

## Ids

| Node | Pattern | Hash of | Example |
| --- | --- | --- | --- |
| `RegulatoryInstrument` | `{SHORT}-{VERSION}` | none | `GDPR-1.0` |
| `RegulatoryInstrument`, national law | `{SHORT}-{JURISDICTION}-{VERSION}` | none | `NIS2-DE-1.0` |
| `Role` | `role_{name}_{hash}` | instrument id, name | `role_controller_4ae164` |
| `Requirement`, external | `{INSTRUMENT}_req_art_{ARTICLE}.{PARAGRAPH}[LETTER][#N]` | none | `GDPR-1.0_req_art_35.7d` |
| `Requirement`, internal | `{INSTRUMENT}_req_{source_ref}` | none | `ENGPRAC-1.0_req_4_9` |
| `Obligation` | `obl_{text}_{hash}` | Role id, text | `obl_ensure_data_minimisation_25aabf` |
| `Capability` | `cap_{name}_{hash}` | name | `cap_privacy_by_design_and_default_fbdf54` |
| `Policy`, first version | `pol_{title}_{hash}` | title | `pol_data_protection_and_privacy_engineering_policy_c54cc3` |
| `Policy`, successor | `pol_{title}_{hash}` | id of the replaced Policy, title | none |
| `Standard` | `std_{title}_{hash}` | Policy id, title | `std_privacy_by_design_review_standard_5f7111` |
| `Control` | `ctrl_{title}_{hash}` | Standard id, title | `ctrl_privacy_by_design_review_completion_check_ddb8ba` |
| `PracticeArea` | `pa_{name}_{hash}` | name | `pa_data_protection_and_privacy_engineering_3087a7` |
| `RiskPath` | `rp_{name}_{hash}` | name | `rp_data_protection_and_privacy_e21fcb` |

- Names, texts and titles are written in lower case, with `_` for everything other than `a` to `z` and `0` to `9`.
- The hash is the first 6 characters of a SHA-1 hash and ignores upper and lower case.
- The id of a parent is only in the hash. To find the parent, follow the relationship.

## Regulatory instrument

A source of duties. `external` is EU legislation, an international standard or national law. `internal` is a standard
that your organization wrote. An instrument is never edited: a new version is a new node, and the old one becomes
`superseded`.

| `instrument_type` | Meaning |
| --- | --- |
| `regulation` | Binds directly, from one text: an EU Regulation, or an international standard |
| `directive` | Binds member states, which write their own law. See [Directives and national law](../../concepts/directives/). |
| `national_transposition` | The law of one member state that implements a Directive. PS Service cannot ingest these yet. |

<!-- BEGIN GENERATED properties:RegulatoryInstrument. Generated from ps_service.domain_schema, do not edit by hand. Regenerate with: uv run python -m ps_service.domain_schema write-docs -->

| Property | Type | Required | Notes |
|----------|------|----------|-------|
| `id` | string | Yes | Same value as Identity above |
| `title` | string | Yes | |
| `source_type` | enum: `external` \| `internal` | Yes | `external` = EU legislation, international standard, or national law. `internal` = organizationally-authored Business Regulation (e.g. Engineering Practices standard). |
| `instrument_type` | enum: `regulation` \| `directive` \| `national_transposition` | Conditional | Required for source_type external; absent for internal. Shapes the identity. |
| `jurisdiction` | string | No | Needed for external sources; for national_transposition an ISO 3166-1 alpha-2 code. |
| `celex` | string | No | Base-act CELEX identifier (e.g. 32016R0679); absent for internal instruments or when unknown. The change monitor uses it to poll CELLAR for amendments. |
| `effective_date` | date (ISO 8601) | Yes | |
| `version` | string | Yes | |
| `status` | enum: `active` \| `superseded` \| `vacated` | Yes | |

<!-- END GENERATED properties:RegulatoryInstrument -->

- `jurisdiction`: an internal instrument can leave it out or use it for an organizational unit. In national law it is also
  part of the id.
- `effective_date`: for a Directive, the date by which member states must have implemented it.

<!-- BEGIN GENERATED relationships:RegulatoryInstrument. Generated from ps_service.domain_schema, do not edit by hand. Regenerate with: uv run python -m ps_service.domain_schema write-docs -->

| Edge | Target | Cardinality | Edge Properties | Note |
|------|--------|-------------|------------------|------|
| `SUPERSEDED_BY` (inbound) | RegulatoryInstrument | 0..1 : 0..1 | — | See [RegulatoryInstrument → SUPERSEDED_BY](#regulatory-instrument). |
| `TRANSPOSES` (inbound) | RegulatoryInstrument | 1 : 0..* | — | See [RegulatoryInstrument → TRANSPOSES](#regulatory-instrument). |
| `DEFINES` (outbound) | Role | 1 : 0..* | `source_ref` (string, required) | The article/section where this RegulatoryInstrument defines this Role. Lives on the edge, not on Role, because the defining act is specific to this RegulatoryInstrument–Role pair. |
| `EXPRESSES` (outbound) | Requirement | 1 : 0..* | `source_ref` (string, required) | Article/section where the instrument expresses the Requirement; lives on the edge. |
| `SUPERSEDED_BY` (outbound) | RegulatoryInstrument | 0..1 : 0..1 | — | Self-relationship tracking regulatory version succession; the native-graph edge also carries an operational boolean `absorbed` (see change_monitor.succession), not part of the domain vocabulary. |
| `TRANSPOSES` (outbound) | RegulatoryInstrument | 0..* : 1 | — | A national_transposition node links to the single directive it implements. |

<!-- END GENERATED relationships:RegulatoryInstrument -->

- `SUPERSEDED_BY` in the graph of one instrument also has the property `absorbed`, which is used while a new version is
  processed.
- `TRANSPOSES` starts only at a `national_transposition` and ends only at a `directive`.

## Role

An actor that one instrument gives duties to, for example "controller" in GDPR. Roles with the same name in two
instruments are two nodes. A Role changes only in a [cleanup merge](../../concepts/duplicates/).

<!-- BEGIN GENERATED properties:Role. Generated from ps_service.domain_schema, do not edit by hand. Regenerate with: uv run python -m ps_service.domain_schema write-docs -->

| Property | Type | Required | Notes |
|----------|------|----------|-------|
| `name` | string | Yes | |
| `description` | string | No | |
| `confidence` | float, 0.0–1.0 | Yes | Extractor's certainty that this is a genuine duty-bearing actor category. |

<!-- END GENERATED properties:Role -->

- `confidence`: how certain the model was that this is an actor with duties.

<!-- BEGIN GENERATED relationships:Role. Generated from ps_service.domain_schema, do not edit by hand. Regenerate with: uv run python -m ps_service.domain_schema write-docs -->

| Edge | Target | Cardinality | Edge Properties | Note |
|------|--------|-------------|------------------|------|
| `DEFINES` (inbound) | RegulatoryInstrument | 0..* : 1 | `source_ref` (string, required) | See [RegulatoryInstrument → DEFINES](#regulatory-instrument). |
| `HAS` (outbound) | Obligation | 1 : 0..* | — | A Role has zero or more Obligations assigned to it; each of those Obligations is borne by this Role alone. |

<!-- END GENERATED relationships:Role -->

## Requirement

What one paragraph of an instrument says must, must not or should be true, whoever has to do it. It is not edited after
it is created.

- The letter in the id is used when a paragraph holds several duties. `#2`, `#3` and so on are added when different
  Requirements would otherwise get the same id.
- For an annex, `{ARTICLE}` is the label of the annex, for example `I`.

<!-- BEGIN GENERATED properties:Requirement. Generated from ps_service.domain_schema, do not edit by hand. Regenerate with: uv run python -m ps_service.domain_schema write-docs -->

| Property | Type | Required | Notes |
|----------|------|----------|-------|
| `text` | string | Yes | |
| `type` | enum: `requirement` \| `prohibition` \| `recommendation` | Yes | |
| `status` | enum: `active` \| `deprecated` | No | |
| `confidence` | float, 0.0–1.0 | Yes | Extractor's certainty that this paragraph genuinely states an operative requirement. |

<!-- END GENERATED properties:Requirement -->

- `confidence`: how certain the model was that the paragraph states a requirement, prohibition or recommendation.

<!-- BEGIN GENERATED relationships:Requirement. Generated from ps_service.domain_schema, do not edit by hand. Regenerate with: uv run python -m ps_service.domain_schema write-docs -->

| Edge | Target | Cardinality | Edge Properties | Note |
|------|--------|-------------|------------------|------|
| `EXPRESSES` (inbound) | RegulatoryInstrument | 0..* : 1 | `source_ref` (string, required) | See [RegulatoryInstrument → EXPRESSES](#regulatory-instrument). |
| `SATISFIED_BY` (outbound) | Obligation | 1..\* : 0..* | — | Bridges a Requirement to the Obligations that satisfy it; many-to-many. |

<!-- END GENERATED relationships:Requirement -->

- `SATISFIED_BY`: one Requirement can need several Obligations, and one Obligation often satisfies several Requirements
  of the same Role.

## Obligation

A duty of exactly one Role. Equal duties of one Role are one node. Equal duties in two instruments are two nodes, which
meet at the Capability.

After a merge of two Roles, an Obligation keeps its id, so the hash can come from a Role that no longer exists. `HAS`
says which Role has the duty.

<!-- BEGIN GENERATED properties:Obligation. Generated from ps_service.domain_schema, do not edit by hand. Regenerate with: uv run python -m ps_service.domain_schema write-docs -->

| Property | Type | Required | Notes |
|----------|------|----------|-------|
| `text` | string | Yes | The duty statement, e.g. "Conduct Cybersecurity Risk Assessment" |
| `confidence` | float, 0.0–1.0 | Yes | Extractor's certainty in minting or matching this Obligation; always recorded. |

<!-- END GENERATED properties:Obligation -->

- `confidence`: how certain the model was, both for a new Obligation and for a Requirement added to an existing one.
- There is no `source_ref`. See [Provenance](../../concepts/provenance/#where-it-is-not-stored).

<!-- BEGIN GENERATED relationships:Obligation. Generated from ps_service.domain_schema, do not edit by hand. Regenerate with: uv run python -m ps_service.domain_schema write-docs -->

| Edge | Target | Cardinality | Edge Properties | Note |
|------|--------|-------------|------------------|------|
| `HAS` (inbound) | Role | 0..* : 1 | — | See [Role → HAS](#role). |
| `SATISFIED_BY` (inbound) | Requirement | 0..\* : 1..* | — | See [Requirement → SATISFIED_BY](#requirement). |
| `REQUIRES` (outbound) | Capability | 1..\* : 0..* | — | See [Capability](#capability). |

<!-- END GENERATED relationships:Obligation -->

## Capability

What an organization must have to fulfil Obligations. It is the first node that instruments share. A Capability is
used for another Obligation only if its description covers the whole duty. Otherwise a more specific one is created.

<!-- BEGIN GENERATED properties:Capability. Generated from ps_service.domain_schema, do not edit by hand. Regenerate with: uv run python -m ps_service.domain_schema write-docs -->

| Property | Type | Required | Notes |
|----------|------|----------|-------|
| `name` | string | Yes | |
| `description` | string | No | |
| `type` | string | No | e.g. `technical`, `organizational` |
| `status` | enum: `active` \| `deprecated` | No | No status means active. An absorbed Capability is deleted, not marked. |
| `confidence` | float, 0.0–1.0 | Yes | Extractor's certainty in reusing or minting this Capability; always recorded. |

<!-- END GENERATED properties:Capability -->

- `status`: a Capability without a status is active. A cleanup merge deletes the absorbed Capability, so you need no
  filter for it. See [Duplicates and merges](../../concepts/duplicates/).
- `confidence`: how certain the model was, both for a new Capability and for using an existing one.

<!-- BEGIN GENERATED relationships:Capability. Generated from ps_service.domain_schema, do not edit by hand. Regenerate with: uv run python -m ps_service.domain_schema write-docs -->

| Edge | Target | Cardinality | Edge Properties | Note |
|------|--------|-------------|------------------|------|
| `REQUIRES` (inbound) | Obligation | 0..\* : 1..* | — | See [Obligation → REQUIRES](#obligation). |
| `COVERS` (inbound) | PracticeArea | 0..\* : 1..* | — | See [PracticeArea → COVERS](#practicearea). |
| `MITIGATED_BY` (inbound) | RiskPath | 0..\* : 1..* | — | See [RiskPath → MITIGATED_BY](#riskpath). |
| `GOVERNED_BY` (outbound) | Policy | 0..* : 0..1 | — | See [Policy → GOVERNED_BY](#policy). A Capability has at most one governing Policy at any time, including while its Policy is being superseded. |

<!-- END GENERATED relationships:Capability -->

## Policy

A commitment on how one or more Capabilities are achieved. Its status goes from `draft` to `proposed`, `approved` and
`deprecated`. See [Policies, Standards and Controls](../../concepts/policies/).

<!-- BEGIN GENERATED properties:Policy. Generated from ps_service.domain_schema, do not edit by hand. Regenerate with: uv run python -m ps_service.domain_schema write-docs -->

| Property | Type | Required | Notes |
|----------|------|----------|-------|
| `title` | string | Yes | |
| `description` | string | No | Short human-readable summary — not a catch-all; the structured fields below hold the substantive content. |
| `owner_id` | string | No | Organizational owner; not writable through the content tools. |
| `owner_subject` | string | No | Authz owner (OIDC subject/issuer); set by the system, never model-writable. |
| `owner_issuer` | string | No | Authz owner (OIDC subject/issuer); set by the system, never model-writable. |
| `status` | enum: `draft` \| `proposed` \| `approved` \| `deprecated` | Yes | |
| `version` | string | No | |
| `scope_in` | string | No | What this Policy's commitment covers. |
| `scope_out` | string | No | What this Policy's commitment explicitly does not cover. |
| `normative_commitments` | string | No | The enforceable (`must`/`shall`/`required`) commitments this Policy makes. |
| `review_cadence` | string | No | Review interval or trigger condition. |
| `exception_pathway` | string | No | The exception/risk-acceptance mechanism and who can grant it. |
| `measurable_outcomes` | string | No | At least one quantifiable or objectively verifiable outcome. |
| `capability_grouping_rationale` | string | No | Why the governed Capabilities belong under one Policy — same owner, cadence, and control model. |

<!-- END GENERATED properties:Policy -->

- The fields from `scope_in` to `capability_grouping_rationale` each match one criterion of the
  [Policy rubric](https://github.com/mindovermachine-dev/policy-system/blob/main/ps-skills/ps-plugin/rubrics/policy-rubric.md).

<!-- BEGIN GENERATED relationships:Policy. Generated from ps_service.domain_schema, do not edit by hand. Regenerate with: uv run python -m ps_service.domain_schema write-docs -->

| Edge | Target | Cardinality | Edge Properties | Note |
|------|--------|-------------|------------------|------|
| `SUPERSEDED_BY` (inbound) | Policy | 0..1 : 0..1 | — | See [Policy → SUPERSEDED_BY](#policy). |
| `OWNS` (inbound) | PracticeArea | 0..\* : 1..* | — | See [PracticeArea → OWNS](#practicearea). |
| `GOVERNED_BY` (inbound) | Capability | 0..1 : 0..* | — | See [Capability → GOVERNED_BY](#capability). |
| `SUPERSEDED_BY` (outbound) | Policy | 0..1 : 0..1 | — | A Policy has at most one successor version; written when a fork is created. |
| `SUPPORTED_BY` (outbound) | Standard | 1 : 1..* | — | See [Standard → SUPPORTED_BY](#standard). Every Policy requires at least one Standard defining how its commitment is actually implemented. |

<!-- END GENERATED relationships:Policy -->

- `OWNS`: any number of practice areas can own a Policy.
- `GOVERNED_BY`: a new Policy takes its Capabilities when the draft is created, a successor when it is approved.
- `SUPERSEDED_BY` is written when the successor is created. It links Policies only, not their Standards and Controls.

## Standard

How one Policy is put into practice. It belongs to exactly one Policy.

<!-- BEGIN GENERATED properties:Standard. Generated from ps_service.domain_schema, do not edit by hand. Regenerate with: uv run python -m ps_service.domain_schema write-docs -->

| Property | Type | Required | Notes |
|----------|------|----------|-------|
| `title` | string | Yes | |
| `description` | string | No | Short human-readable summary — not a catch-all; the structured fields below hold the substantive content. |
| `implementation_status` | enum: `draft` \| `implemented` \| `reviewed` \| `deprecated` | Yes | |
| `status` | enum: `draft` \| `proposed` \| `approved` \| `deprecated` | Yes | Governance status, independent of implementation_status; cascades from the parent Policy. |
| `version` | string | No | Not model-writable; set at creation. |
| `procedure` | string | No | Steps explicit enough that two implementers would execute them the same way. |
| `implementer_role` | string | No | Who implements. Standard has no `owner_id`; this is the only place this lives. |
| `reviewer_role` | string | No | Who reviews/verifies. |
| `applicability_boundary` | string | No | Which systems, environments, or data classes this Standard governs — and which it doesn't. |
| `verification_notes` | string | No | Written so a Control could be built directly against it, pass/fail, without interpretation. |
| `change_rationale` | string | No | Why this Standard was introduced, or what changed from its previous version and why. |

<!-- END GENERATED properties:Standard -->

- The fields from `procedure` to `change_rationale` each match one criterion of the
  [Standard rubric](https://github.com/mindovermachine-dev/policy-system/blob/main/ps-skills/ps-plugin/rubrics/standard-rubric.md).

<!-- BEGIN GENERATED relationships:Standard. Generated from ps_service.domain_schema, do not edit by hand. Regenerate with: uv run python -m ps_service.domain_schema write-docs -->

| Edge | Target | Cardinality | Edge Properties | Note |
|------|--------|-------------|------------------|------|
| `SUPPORTED_BY` (inbound) | Policy | 1..* : 1 | — | See [Policy → SUPPORTED_BY](#policy). |
| `IMPLEMENTED_BY` (outbound) | Control | 1 : 0..* | — | See [Control](#control). |

<!-- END GENERATED relationships:Standard -->

## Control

A check that one Standard is followed. It belongs to exactly one Standard.

<!-- BEGIN GENERATED properties:Control. Generated from ps_service.domain_schema, do not edit by hand. Regenerate with: uv run python -m ps_service.domain_schema write-docs -->

| Property | Type | Required | Notes |
|----------|------|----------|-------|
| `type` | enum: `automated` \| `manual` | Yes | |
| `title` | string | Yes | |
| `description` | string | No | Short human-readable summary — not a catch-all; the structured fields below hold the substantive content. |
| `implementation_status` | enum: `planned` \| `implemented` \| `reviewed` \| `deprecated` | Yes | |
| `status` | enum: `draft` \| `proposed` \| `approved` \| `deprecated` | Yes | Governance status, independent of implementation_status; cascades from the parent Policy. |
| `execution_frequency` | string | No | |
| `last_test_date` | date (ISO 8601) | No | |
| `next_review_date` | date (ISO 8601) | No | |
| `evidence_ref` | string | No | Opaque pointer into an external evidence/audit store; that store is out of scope for this document. |
| `pass_fail_criteria` | string | No | Success criteria precise enough that two executors reach the same verdict. |
| `execution_method` | string | No | How this Control runs, and its intended trigger/cadence — independent of whether `execution_frequency` is set yet. |
| `evidence_plan` | string | No | What evidence this Control will produce and where, stated before `evidence_ref` exists. |
| `executor_role` | string | No | Who executes. Control has no `owner_id`; this is the only place this lives. |
| `reviewer_role` | string | No | Who reviews the result. |
| `risk_alignment_rationale` | string | No | How this Control's objective addresses the risk exposure of the RiskPath(s) it verifies. |

<!-- END GENERATED properties:Control -->

- `execution_frequency`, `last_test_date`, `next_review_date` and `evidence_ref` are empty until someone fills them in, or
  until an internal document gives them.
- The fields from `pass_fail_criteria` to `risk_alignment_rationale` each match one criterion of the
  [Control rubric](https://github.com/mindovermachine-dev/policy-system/blob/main/ps-skills/ps-plugin/rubrics/control-rubric.md).

<!-- BEGIN GENERATED relationships:Control. Generated from ps_service.domain_schema, do not edit by hand. Regenerate with: uv run python -m ps_service.domain_schema write-docs -->

| Edge | Target | Cardinality | Edge Properties | Note |
|------|--------|-------------|------------------|------|
| `VERIFIED_BY` (inbound) | RiskPath | 0..\* : 1..* | — | See [RiskPath → VERIFIED_BY](#riskpath). |
| `IMPLEMENTED_BY` (inbound) | Standard | 0..* : 1 | — | See [Standard → IMPLEMENTED_BY](#standard). |

<!-- END GENERATED relationships:Control -->

- `VERIFIED_BY`: shows whether each active risk path has a check behind it.

## PracticeArea

An engineering area that groups Capabilities and owns Policies, for example "Secure Development Lifecycle".

<!-- BEGIN GENERATED properties:PracticeArea. Generated from ps_service.domain_schema, do not edit by hand. Regenerate with: uv run python -m ps_service.domain_schema write-docs -->

| Property | Type | Required | Notes |
|----------|------|----------|-------|
| `name` | string | Yes | |
| `description` | string | No | |
| `status` | enum: `active` \| `deprecated` | Yes | |
| `version` | string | No | |
| `owner_id` | string | No | Optional organizational owner for this taxonomy area. |

<!-- END GENERATED properties:PracticeArea -->

<!-- BEGIN GENERATED relationships:PracticeArea. Generated from ps_service.domain_schema, do not edit by hand. Regenerate with: uv run python -m ps_service.domain_schema write-docs -->

| Edge | Target | Cardinality | Edge Properties | Note |
|------|--------|-------------|------------------|------|
| `COVERS` (outbound) | Capability | 1..\* : 0..* | — | Classifies which reusable Capabilities belong to this practice area. |
| `OWNS` (outbound) | Policy | 1..\* : 0..* | — | Assigns governance ownership of Policies by area. |

<!-- END GENERATED relationships:PracticeArea -->

## RiskPath

A risk seen across the whole graph, used to find gaps, for example "Secure Build and Release".

<!-- BEGIN GENERATED properties:RiskPath. Generated from ps_service.domain_schema, do not edit by hand. Regenerate with: uv run python -m ps_service.domain_schema write-docs -->

| Property | Type | Required | Notes |
|----------|------|----------|-------|
| `name` | string | Yes | |
| `description` | string | No | |
| `status` | enum: `active` \| `deprecated` | Yes | |
| `risk_type` | enum: `security` \| `reliability` \| `privacy` \| `compliance` \| `safety` \| `supply_chain` | No | Optional categorization for reporting slices. |
| `version` | string | No | |

<!-- END GENERATED properties:RiskPath -->

<!-- BEGIN GENERATED relationships:RiskPath. Generated from ps_service.domain_schema, do not edit by hand. Regenerate with: uv run python -m ps_service.domain_schema write-docs -->

| Edge | Target | Cardinality | Edge Properties | Note |
|------|--------|-------------|------------------|------|
| `MITIGATED_BY` (outbound) | Capability | 1..\* : 0..* | — | Connects abstract risk exposure to reusable technical/organizational capacity. |
| `VERIFIED_BY` (outbound) | Control | 1..\* : 0..* | — | Connects risk exposure to concrete verification evidence paths. |

<!-- END GENERATED relationships:RiskPath -->

## Provenance placement rule

Each relationship that has to do with a source falls under one of three cases, which the edge catalog names. The others have
*n/a* there. For the reasons, see
[Provenance](../../concepts/provenance/).

| Case | Meaning |
| --- | --- |
| 1 | The relationship holds the source itself, in `source_ref`. |
| 2 | The relationship has no `source_ref`, because you find the source by walking back to the instrument. |
| 3 | There is no regulatory source: the node was written by your organization, or the relationship only classifies. |

"Human-authored" in the catalog means written in Policy System, and "internal-SoP-derived" means that it arrived with an
internal document.

## Edge catalog

<!-- BEGIN GENERATED edge-catalog. Generated from ps_service.domain_schema, do not edit by hand. Regenerate with: uv run python -m ps_service.domain_schema write-docs -->

| Edge | Source → Target | Cardinality | Properties | Rule case ([above](#provenance-placement-rule)) |
|------|------------------|-------------|------------|------|
| `DEFINES` | RegulatoryInstrument → Role | 1 : 0..* | `source_ref` (required) | 1 — edge-owned |
| `EXPRESSES` | RegulatoryInstrument → Requirement | 1 : 0..* | `source_ref` (required) | 1 — edge-owned; also structurally fixed enough to double as Requirement's own identity, unlike Role's |
| `SUPERSEDED_BY` | RegulatoryInstrument → RegulatoryInstrument | 0..1 : 0..1 | — | n/a — version succession, not a provenance fact |
| `SUPERSEDED_BY` | Policy → Policy | 0..1 : 0..1 | — | n/a — version succession, not a provenance fact |
| `TRANSPOSES` | RegulatoryInstrument → RegulatoryInstrument | 0..* : 1 | — | n/a — structural bibliographic link (a national statute implements an EU directive), not a provenance fact; parallels `SUPERSEDED_BY`. |
| `HAS` | Role → Obligation | 1 : 0..* | — | n/a — structural assignment, no location fact involved. |
| `SATISFIED_BY` | Requirement → Obligation | 1..\* : 0..* | — | 2 — recoverable via this Requirement's own `EXPRESSES` edge |
| `REQUIRES` | Obligation → Capability | 1..\* : 0..* | — | 2 — recoverable transitively, one hop further than `SATISFIED_BY` |
| `COVERS` | PracticeArea → Capability | 1..\* : 0..* | — | 3 — classification layer |
| `OWNS` | PracticeArea → Policy | 1..\* : 0..* | — | 3 — classification layer |
| `MITIGATED_BY` | RiskPath → Capability | 1..\* : 0..* | — | 3 — classification layer |
| `VERIFIED_BY` | RiskPath → Control | 1..\* : 0..* | — | 3 — classification layer |
| `GOVERNED_BY` | Capability → Policy | 0..* : 0..1 | — | 3 if Policy is human-authored; 2 (recoverable via `REQUIRES`→`SATISFIED_BY`→`EXPRESSES`) if Policy is internal-SoP-derived. |
| `SUPPORTED_BY` | Policy → Standard | 1 : 1..* | — | 3 if Standard is human-authored; 2 (recoverable via `GOVERNED_BY` onward) if internal-SoP-derived |
| `IMPLEMENTED_BY` | Standard → Control | 1 : 0..* | — | 3 if Control is human-authored; 2 (recoverable via `SUPPORTED_BY` onward) if internal-SoP-derived |

<!-- END GENERATED edge-catalog -->

Every relationship that PS Service writes also has the property `identity`. See
[The graph mutation log](../../concepts/mutation-log/#relationships-have-an-identity).

## Nodes that are not part of the model

You can meet these labels in a direct query. They are bookkeeping and never count as domain nodes.

| Label | What it is |
| --- | --- |
| `MergedCapability`, `MergedObligation`, `MergedRole` | Marker left by a cleanup merge: `id`, `merged_into` |
| `ResolvedCapability` | Marker left when an incoming Capability was replaced by a similar one: `id`, `resolves_to` |
| `PendingReview` | A near miss that waits for a review |
| `ReingestProgress` | Progress of processing a new version of an instrument, deleted when it is done |
| `GraphReplayState` | Progress of a rebuild, present only while it runs |
