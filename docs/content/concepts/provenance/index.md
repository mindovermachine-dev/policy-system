---
title: Provenance
description: How every duty is traced back to the text that states it, and where that source is stored.
---

A duty in the graph is only worth something if you can check it. Every node that comes from a regulation can therefore be
traced to an article, and that reference is stored in exactly one place.

## Where the source is stored

The reference is a property, `source_ref`, on two relationships: `DEFINES`, from an instrument to a Role, and
`EXPRESSES`, from an instrument to a Requirement. For example, the `EXPRESSES` relationship to `GDPR-1.0_req_art_25.1`
has `source_ref` "Art. 25(1)".

It is on the relationship and not on the node because it is a fact about the two together: where *this* instrument
defines *this* Role. The reference can then be corrected without creating a new node.

## Where it is not stored

Obligations and Capabilities have no `source_ref`. You find their source by walking back,
against the direction of the arrows:

```mermaid
graph LR
    RegulatoryInstrument -->|"EXPRESSES (source_ref)"| Requirement
    Requirement -->|SATISFIED_BY| Obligation
    Obligation -->|REQUIRES| Capability
```

A copy on each node would be quicker to read, but the copies could drift apart, and a Capability that ten duties need has
no single source to name. The cost is that a query must walk the path. An Obligation without a `SATISFIED_BY`
relationship has no source.

## Policies, Standards and Controls

These have a different kind of provenance: who owns them and what evidence backs them. It is stored on the node, for
example in `owner_id` and `evidence_ref`.

A Policy that your organization wrote directly in Policy System has no regulatory source to record. One that arrived
with an internal document does have one, and you find it by walking back through the Capability in the same way. No extra
property is stored in either case.

The [edge catalog](../../reference/domain-model/#edge-catalog) shows which case applies to each relationship.
