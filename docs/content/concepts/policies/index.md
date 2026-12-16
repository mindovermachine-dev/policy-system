---
title: Policies, Standards and Controls
description: How your own commitments are written, approved and replaced.
---

A regulation says what must be in place. A Policy says who in your organization takes care of it and how. Accountability
starts at the Policy, because a Capability has no owner.

A Policy can govern several Capabilities. Below it, the structure is strict: a Standard belongs to one Policy, and a
Control belongs to one Standard. Two Policies that need the same procedure each get their own Standard, so a change for
one never changes the other by accident.

## From draft to approved

```mermaid
stateDiagram-v2
    [*] --> draft
    draft --> proposed: propose (owner)
    proposed --> draft: revert (owner)
    proposed --> draft: reject (policy manager)
    proposed --> approved: approve (policy manager)
    approved --> deprecated: a successor is approved
```

The owner, a `SystemOwner` or a `SystemAdmin` can change a draft. Only the owner can propose it, and it needs at least one
Standard first. To approve or reject it, you must be a `PolicyManager`, and you can never decide on a Policy that you own. An
approved Policy is always the result of two people agreeing.

A Policy and everything below it change status together. Nobody has to approve a Standard or a Control on its own.

## Status and implementation

A Standard and a Control have two statuses, because "the rule is approved" and "the rule is in use" are different facts.

| Property | Says | Values |
| --- | --- | --- |
| `status` | Whether the rule is approved. It follows the Policy. | `draft`, `proposed`, `approved`, `deprecated` |
| `implementation_status` of a Standard | Whether it is in use | `draft`, `implemented`, `reviewed`, `deprecated` |
| `implementation_status` of a Control | Whether it is in use | `planned`, `implemented`, `reviewed`, `deprecated` |

A Control also records how often it runs, when it was last tested and where its evidence is. The evidence itself is kept
outside Policy System, and `evidence_ref` only points to it.

## Replace an approved Policy

An approved Policy is never edited. You create a successor, which starts as a draft with its own copy of the Standards
and Controls. The old Policy stays in force while you work on it.

When the successor is approved, the Capabilities move to it and the old Policy becomes `deprecated`. The move and the
approval are one operation, so a Capability is never without its Policy and never has two. The old Policy is kept, so that
an audit can show what was in force and who approved it.

This has a cost: the successor takes over all Capabilities of the old Policy, and you cannot leave one out.

## Which Capabilities a new Policy governs

You name the Capabilities when you create the draft, and the draft holds them from then on. Each must exist and have no
Policy yet. If one does not qualify, nothing is created.

Policies can also arrive with an internal document. See [Imported policies](../imported-policies/).
