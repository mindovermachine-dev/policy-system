---
title: Review near misses
description: Decide whether two similar Capabilities or Roles are the same.
---

When an ingestion or a restore finds two nodes that are similar but not equal, it keeps both and records a *near miss* for you to
decide. This happens for Capabilities, and an ingestion also records it for two Roles of one instrument. For the background, see
[Duplicates and merges](../../concepts/duplicates/).

Only pairs at or above a threshold are recorded. The operator sets it for each kind, with
`PS_COMPANYMERGE_CAPABILITY_REVIEW_THRESHOLD` and `PS_COMPANYMERGE_ROLE_REVIEW_THRESHOLD`.

The run summary's `near_miss_reviews_created` counts only the reviews you can list and decide. A pair already waiting for review
is not recorded again. If the same run merged a Capability onto an existing one, no review is recorded for that Capability.

Decide all near misses of an instrument before you [export](../export/) it. The export is refused until then.

## List the near misses

```text
Use the ps-near-miss-review skill to show the pending near-miss reviews.
```

Each review has an id, the two texts and their similarity. To help you tell a duplicate from two related but different
nodes, each review also shows both sides next to each other:

| Field | What it shows |
| --- | --- |
| `incoming`, `existing` | The new node and the existing node it resembles. Each has a `description`, which is empty when the node has none, and its `obligations`. |
| `obligations` | For a Capability, the Obligations that require it. For a Role, the Obligations it has. Each Obligation has its `text` and `source_refs`, the places in the regulation it comes from. |
| `shares_obligation` | For a Capability review, `true` when at least one Obligation requires both Capabilities, and `false` when none does. For a Role review it is empty, because an Obligation belongs to exactly one Role. |

For example, "Conformity Assessment Notification" and "Conformity Assessment" have a similarity of 0.84, yet they are
different Capabilities. Their names and score alone do not show that, but their Obligations do. A shared Obligation is a signal, not a decision. Claude shows these
facts and does not recommend whether to merge. You decide.

The review does not show the ids of the two nodes.

## Keep two nodes separate

Tell Claude the id of the review, and that the two are different. You decide one review at a time. This only removes the review,
and needs no role.

## Merge near misses

You need the role `ComplianceOfficer` and a passkey. One approval can cover any number of reviews.

1. Tell Claude the ids of the reviews to merge. Claude does not choose them for you.
2. If a Policy governs only one of two Capabilities, decide whether it can govern the merged Capability. Claude asks this for each
   such review, one at a time. No approval is created until you have accepted them all.
3. Check the preview. It shows which node survives and which is deleted.
4. Open the approval link, and sign with your passkey within 15 minutes. The signature covers exactly the reviews in the preview.
5. Ask Claude to check the result. Only the person who asked for the approval can do this.

| Result | Meaning |
| --- | --- |
| `pending` | The approval is not signed yet |
| `expired` | The approval was not signed in time. Ask for a new one. |
| `merged` | This merge is done. The result names the survivor (`winner_id`) and the deleted node (`loser_id`). |
| `failed` | This merge changed nothing. The result gives the reason. Other merges of the same approval can still succeed. |
| `unsettled` | The outcome is not yet known, for example because the signing was interrupted. Check again five minutes after the approval expires. The check then finds out what happened, and never runs a merge again. |

| Kind | Which node survives |
| --- | --- |
| Capability | The one that was created first |
| Role | The incoming one |

A merge also deletes every other review that names the deleted node, because no tool could decide such a review any more. The
audit row of the merge lists their ids. Reviews left behind by merges made before this rule are removed when Policy System starts,
each with its own audit row.

If two different Policies govern the two Capabilities, the merge is refused. First
[release one of them from its Policy](../duplicates/#release-a-capability-from-a-policy).

You can [undo a merge](../duplicates/#undo-a-merge). The reviews that the merge deleted do not come back. The next ingest or
restore records a new review if the pair still qualifies.

The tools are `list-near-misses`, `resolve-near-miss`, `merge-near-misses` and `check-near-miss-merges`.
