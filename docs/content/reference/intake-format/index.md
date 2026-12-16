---
title: Intake format
description: The JSON format for importing an internal policy or standard, with every node, property and rule.
---

`ps-cli ingest document` imports a JSON file in this format. To create one from your own documents, see
[Import an internal document](../../use/internal-documents/).

The format has a [JSON Schema](https://github.com/mindovermachine-dev/policy-system/blob/main/ps-service/src/ps_service/api/schemas/internal_regulation_intake_v1.schema.json).
This page describes version 1. A breaking change gets a new version number.

## Structure

The file is one JSON object with two arrays. No other fields are allowed.

```json
{
  "nodes": [
    { "label": "...", "id": "...", "properties": {} }
  ],
  "edges": [
    { "type": "...", "from": { "label": "...", "id": "..." }, "to": { "label": "...", "id": "..." }, "properties": {} }
  ]
}
```

`properties` is required for a node and optional for an edge. A file describes one document, and is always complete: see
[Import a new version](../../use/internal-documents/#import-a-new-version).

| Nodes | Who decides the content |
| --- | --- |
| `RegulatoryInstrument`, `Role`, `Requirement`, `Obligation`, `Capability` | Taken from your document |
| `Policy`, `Standard`, `Control` | Written by you: how your organization meets its duties. Always imported as a `draft` that belongs to you. See [Imported policies](../../concepts/imported-policies/). |
| `PracticeArea`, `RiskPath` | Written by you: how Capabilities, Policies and Controls are grouped |

For what each node means, see the [domain model](../domain-model/).

## Ids

Each node needs an `id`, which the edges in the file refer to. Use any text, such as `role-1`, that is unique for its label. PS
Service replaces it with a permanent id and updates the edges.

| Label | What the permanent id is made from |
| --- | --- |
| `RegulatoryInstrument` | Your `id`, unchanged. Use `{SHORT}-{VERSION}`, such as `ENGPRAC-3.0`. |
| `Role` | The `name` and the instrument |
| `Requirement` | The instrument and the `source_ref` of its `EXPRESSES` edge |
| `Obligation` | The `text` and the Role |
| `Capability` | The `name` |
| `Policy` | The `title` |
| `Standard` | The `title` and the Policy |
| `Control` | The `title` and the Standard |
| `PracticeArea` | The `name` |
| `RiskPath` | The `name` |

Two documents that use the same Capability `name` therefore share one Capability.

## Nodes

A property that is not listed is refused. All values are text, except `confidence`. Dates have the form `2026-08-01`.

### `RegulatoryInstrument`

Exactly one in each file.

| Property | Required | Value |
| --- | --- | --- |
| `title` | Yes | Text |
| `source_type` | Yes | `internal` |
| `effective_date` | Yes | Date |
| `version` | Yes | Text, such as `"3.0"` |
| `status` | Yes | `active`, `superseded` or `vacated`. Use `active` for a new document. |
| `jurisdiction` | No | Text, for example an organizational unit |
| `confidence` | No | Accepted, but not stored |

### `Role`

| Property | Required | Value |
| --- | --- | --- |
| `name` | Yes | Text, such as `"Engineering Manager"` |
| `description` | No | Text |
| `confidence` | No | [Confidence](#confidence) |

### `Requirement`

| Property | Required | Value |
| --- | --- | --- |
| `text` | Yes | The exact statement of the document |
| `type` | Yes | `requirement`, `prohibition` or `recommendation` |
| `status` | No | `active` or `deprecated` |
| `confidence` | No | [Confidence](#confidence) |

### `Obligation`

| Property | Required | Value |
| --- | --- | --- |
| `text` | Yes | The duty in your own words, such as `"Enforce least-privilege access"` |
| `confidence` | No | [Confidence](#confidence) |

### `Capability`

| Property | Required | Value |
| --- | --- | --- |
| `name` | Yes | Text, such as `"Access Control & Authentication"` |
| `description` | No | Text |
| `type` | No | Text, such as `technical` or `organizational` |
| `confidence` | No | [Confidence](#confidence) |

### `Policy`

| Property | Required | Value |
| --- | --- | --- |
| `title` | Yes | Text, such as `"Access Control Policy"` |
| `status` | Yes | `draft`, `approved` or `deprecated`. Information only: the Policy is imported as `draft`. |
| `description` | No | Text |
| `owner_id` | No | The person or team that is accountable |
| `version` | No | Text |
| `scope_in` | No | What the Policy covers |
| `scope_out` | No | What the Policy does not cover |
| `normative_commitments` | No | What the Policy commits to, with `must`, `shall` or `required` |
| `review_cadence` | No | How often or when the Policy is reviewed |
| `exception_pathway` | No | How an exception is granted, and by whom |
| `measurable_outcomes` | No | At least one result that can be measured or verified |
| `capability_grouping_rationale` | No | Why one Policy governs these Capabilities |

### `Standard`

| Property | Required | Value |
| --- | --- | --- |
| `title` | Yes | Text, such as `"Access Control Standard"` |
| `implementation_status` | Yes | `draft`, `implemented`, `reviewed` or `deprecated`. Use `draft` for a new Standard. Stored as you write it. |
| `description` | No | Text |
| `version` | No | Text |
| `procedure` | No | The steps, clear enough that two people do the same |
| `implementer_role` | No | Who implements the Standard |
| `reviewer_role` | No | Who reviews it |
| `applicability_boundary` | No | Which systems, environments or data the Standard applies to |
| `verification_notes` | No | What a Control can test |
| `change_rationale` | No | Why the Standard was introduced or changed |

### `Control`

| Property | Required | Value |
| --- | --- | --- |
| `type` | Yes | `automated` or `manual` |
| `title` | Yes | Text, such as `"Automated Log Retention Integrity Check"` |
| `implementation_status` | Yes | `planned`, `implemented`, `reviewed` or `deprecated`. Use `planned` for a new Control. Stored as you write it. |
| `description` | No | Text |
| `execution_frequency` | No | Text, such as `"daily"` |
| `last_test_date` | No | Date |
| `next_review_date` | No | Date |
| `evidence_ref` | No | Where the evidence is stored |
| `pass_fail_criteria` | No | When the Control passes, clear enough that two people reach the same result |
| `execution_method` | No | How the Control runs, and what starts it |
| `evidence_plan` | No | What evidence the Control will produce, and where |
| `executor_role` | No | Who runs the Control |
| `reviewer_role` | No | Who reviews the result |
| `risk_alignment_rationale` | No | How the Control addresses the risk of its `RiskPath` |

### `PracticeArea`

| Property | Required | Value |
| --- | --- | --- |
| `name` | Yes | Text, such as `"Secure SDLC"` |
| `status` | Yes | `active` or `deprecated` |
| `description` | No | Text |
| `version` | No | Text |
| `owner_id` | No | The person or team that is accountable |

### `RiskPath`

| Property | Required | Value |
| --- | --- | --- |
| `name` | Yes | Text, such as `"Secure Build and Release"` |
| `status` | Yes | `active` or `deprecated` |
| `description` | No | Text |
| `risk_type` | No | `security`, `reliability`, `privacy`, `compliance`, `safety` or `supply_chain` |
| `version` | No | Text |

### Confidence

`confidence` is a number from `0.0` to `1.0`: how certain a language model was when it extracted the node. If you leave it out, it is
`1.0`. `Policy`, `Standard`, `Control`, `PracticeArea` and `RiskPath` have no `confidence`, and a file that gives them one is refused.

## Edges

| Edge | From | To | Rule |
| --- | --- | --- | --- |
| `DEFINES` | `RegulatoryInstrument` | `Role` | Needs [`source_ref`](#source_ref) |
| `EXPRESSES` | `RegulatoryInstrument` | `Requirement` | Needs [`source_ref`](#source_ref). Exactly one for each Requirement. |
| `HAS` | `Role` | `Obligation` | Exactly one Role for each Obligation |
| `SATISFIED_BY` | `Requirement` | `Obligation` | Any number on both sides |
| `REQUIRES` | `Obligation` | `Capability` | Any number on both sides |
| `GOVERNED_BY` | `Capability` | `Policy` | At most one Policy for each Capability |
| `SUPPORTED_BY` | `Policy` | `Standard` | Exactly one Policy for each Standard |
| `IMPLEMENTED_BY` | `Standard` | `Control` | Exactly one Standard for each Control |
| `OWNS` | `PracticeArea` | `Policy` | Any number on both sides |
| `COVERS` | `PracticeArea` | `Capability` | Any number on both sides |
| `MITIGATED_BY` | `RiskPath` | `Capability` | Any number on both sides |
| `VERIFIED_BY` | `RiskPath` | `Control` | Any number on both sides |

### `source_ref`

The place in your document, such as `"4.1"` or `"Sec. 1"`. It is the only property that an edge can have.

## What is refused

If one rule is broken, the whole file is refused and nothing is written.

- A label, edge type, property or other field that is not on this page
- A missing required property, or a value that is not allowed
- No `RegulatoryInstrument`, or more than one
- Two nodes with the same label and `id`
- An edge to or from a node that is not in the file
- An edge between the wrong labels, or in the wrong direction
- A broken rule in the [edge table](#edges)

`ps-cli` checks the structure and the properties before it sends the file. PS Service checks everything.

## Example

One instrument with two Roles, two Requirements, two Obligations and two Capabilities. One Capability has a Policy, a Standard and a
Control, and belongs to a practice area and a risk path.

```json
{
  "nodes": [
    {
      "label": "RegulatoryInstrument",
      "id": "ENGPRAC-3.0",
      "properties": {
        "title": "Engineering Practices Policy",
        "source_type": "internal",
        "effective_date": "2026-08-01",
        "version": "3.0",
        "status": "active"
      }
    },
    { "label": "Role", "id": "role-eng-manager", "properties": { "name": "Engineering Manager", "description": "Owns team execution and adherence to engineering policy." } },
    { "label": "Role", "id": "role-security-engineer", "properties": { "name": "Security Engineer", "description": "Implements and verifies security controls across the SDLC." } },

    { "label": "Requirement", "id": "req-1", "properties": { "text": "Engineering managers shall maintain approved policy governance and controlled exception handling for all production services.", "type": "requirement", "status": "active" } },
    { "label": "Requirement", "id": "req-2", "properties": { "text": "Engineering systems shall enforce strong authentication, least privilege, and periodic access review.", "type": "requirement", "status": "active" } },

    { "label": "Obligation", "id": "obl-policy-governance", "properties": { "text": "Maintain approved policy governance and controlled exception handling" } },
    { "label": "Obligation", "id": "obl-access-control", "properties": { "text": "Enforce strong authentication, least privilege, and periodic access review" } },

    { "label": "Capability", "id": "cap-policy-exception-governance", "properties": { "name": "Policy Exception Governance" } },
    { "label": "Capability", "id": "cap-access-control", "properties": { "name": "Access Control & Authentication" } },

    { "label": "Policy", "id": "pol-access-control", "properties": { "title": "Access Control Policy", "status": "approved" } },
    { "label": "Standard", "id": "std-access-control", "properties": { "title": "Access Control Standard", "implementation_status": "implemented" } },
    { "label": "Control", "id": "ctrl-access-review", "properties": { "type": "automated", "title": "Automated Access Review Check", "implementation_status": "implemented", "execution_frequency": "daily" } },

    { "label": "PracticeArea", "id": "pa-access-control", "properties": { "name": "Access Control", "status": "active" } },
    { "label": "RiskPath", "id": "rp-unauthorized-access", "properties": { "name": "Unauthorized Access", "status": "active", "risk_type": "security" } }
  ],
  "edges": [
    { "type": "DEFINES", "from": { "label": "RegulatoryInstrument", "id": "ENGPRAC-3.0" }, "to": { "label": "Role", "id": "role-eng-manager" }, "properties": { "source_ref": "Sec. 1" } },
    { "type": "DEFINES", "from": { "label": "RegulatoryInstrument", "id": "ENGPRAC-3.0" }, "to": { "label": "Role", "id": "role-security-engineer" }, "properties": { "source_ref": "Sec. 1" } },

    { "type": "EXPRESSES", "from": { "label": "RegulatoryInstrument", "id": "ENGPRAC-3.0" }, "to": { "label": "Requirement", "id": "req-1" }, "properties": { "source_ref": "4.1" } },
    { "type": "EXPRESSES", "from": { "label": "RegulatoryInstrument", "id": "ENGPRAC-3.0" }, "to": { "label": "Requirement", "id": "req-2" }, "properties": { "source_ref": "4.3" } },

    { "type": "HAS", "from": { "label": "Role", "id": "role-eng-manager" }, "to": { "label": "Obligation", "id": "obl-policy-governance" } },
    { "type": "HAS", "from": { "label": "Role", "id": "role-security-engineer" }, "to": { "label": "Obligation", "id": "obl-access-control" } },

    { "type": "SATISFIED_BY", "from": { "label": "Requirement", "id": "req-1" }, "to": { "label": "Obligation", "id": "obl-policy-governance" } },
    { "type": "SATISFIED_BY", "from": { "label": "Requirement", "id": "req-2" }, "to": { "label": "Obligation", "id": "obl-access-control" } },

    { "type": "REQUIRES", "from": { "label": "Obligation", "id": "obl-policy-governance" }, "to": { "label": "Capability", "id": "cap-policy-exception-governance" } },
    { "type": "REQUIRES", "from": { "label": "Obligation", "id": "obl-access-control" }, "to": { "label": "Capability", "id": "cap-access-control" } },

    { "type": "GOVERNED_BY", "from": { "label": "Capability", "id": "cap-access-control" }, "to": { "label": "Policy", "id": "pol-access-control" } },
    { "type": "SUPPORTED_BY", "from": { "label": "Policy", "id": "pol-access-control" }, "to": { "label": "Standard", "id": "std-access-control" } },
    { "type": "IMPLEMENTED_BY", "from": { "label": "Standard", "id": "std-access-control" }, "to": { "label": "Control", "id": "ctrl-access-review" } },

    { "type": "COVERS", "from": { "label": "PracticeArea", "id": "pa-access-control" }, "to": { "label": "Capability", "id": "cap-access-control" } },
    { "type": "OWNS", "from": { "label": "PracticeArea", "id": "pa-access-control" }, "to": { "label": "Policy", "id": "pol-access-control" } },
    { "type": "MITIGATED_BY", "from": { "label": "RiskPath", "id": "rp-unauthorized-access" }, "to": { "label": "Capability", "id": "cap-access-control" } },
    { "type": "VERIFIED_BY", "from": { "label": "RiskPath", "id": "rp-unauthorized-access" }, "to": { "label": "Control", "id": "ctrl-access-review" } }
  ]
}
```
