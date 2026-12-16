---
title: Write a policy
description: Draft a Policy with its Standards and Controls, and get it approved.
---

A Policy governs one or more Capabilities. For how Policies, Standards and Controls belong together, see
[Policies, Standards and Controls](../../concepts/policies/).

## Write a draft

1. Ask Claude, and name the Capabilities:

   ```text
   Use the ps-author-policy skill to draft a policy for the capability "Vulnerability Remediation".
   ```

2. Answer the questions. Claude first looks for an existing Policy:

   | Policy of the Capability | What Claude does |
   | --- | --- |
   | None | Starts a new draft |
   | Your own draft | Continues with the weakest part |
   | Proposed | Stops, because only an approved Policy can get a new version |
   | Approved | Starts a new version that replaces it when approved |

3. Continue until the Policy, each Standard and each Control reach the passing score. Claude asks about one criterion at a time, and
   saves each answer at once. You can stop and continue later.

Everyone who is signed in can write a Policy, and owns the Policies that they create. Only the owner, a `SystemOwner` or a
`SystemAdmin` can change a draft.

## Get a policy approved

Ask Claude to propose, approve, reject or return the Policy, and give its id. The skill is `ps-policy-lifecycle`.

| Action | Who can do it | From | To |
| --- | --- | --- | --- |
| Propose | The owner. The Policy must have at least one Standard. | `draft` | `proposed` |
| Return to draft | The owner | `proposed` | `draft` |
| Approve | A `PolicyManager` who is not the owner | `proposed` | `approved` |
| Reject | A `PolicyManager` who is not the owner | `proposed` | `draft` |

Each action also applies to all Standards and Controls of the Policy. When a new version is approved, the version that it replaces
becomes `deprecated`.
