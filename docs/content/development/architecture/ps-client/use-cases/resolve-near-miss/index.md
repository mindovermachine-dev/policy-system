---
title: "CUC-06: Resolve a near miss"
description: How a reviewer keeps two similar entities separate or merges them in ps-client.
---

| | |
| --- | --- |
| Actor | Any logged-in user, to keep a pair separate. A Compliance Officer with an explicit `ComplianceOfficer` grant, to merge |
| Goal | A pair of similar Capabilities or Roles that Company Merge left for review (`PendingReview`) is kept separate, or merged with a preview, a signature and an audit record |

Several merges can be signed together, with one passkey approval for the chosen set.

## Entry points

- An Inbox item. Near misses are the typical work that the system creates, after an ingestion ([CUC-04](../ingest-regulation/)) or a restore. The queue holds only pairs at or above the review threshold. Who gets them is [Q-12](../../#open-questions).
- A new conversation: "any near misses to review?"
- The Library, to resume a review, also one with an approval that is not signed yet ([CUC-11](../return-and-resume/)).

## Preconditions

- The user is logged in. `SystemOwner` and `SystemAdmin` do not include `ComplianceOfficer`, and the local-test bypass does not replace it.
- At least one review is unresolved. If there is none, the client says so.

## Beats

1. **List.** A read-only report shows every unresolved review with all five fields: `id`, `kind`, the incoming text, the nearest existing text and `similarity`. They are not summarized, because a reviewer needs all of them. If a stored review has a kind that PS Service does not support, the list fails and names that kind, so that the review can be found and cleared.
2. **Open one.** A comparison artifact shows the two entities side by side and the effect of each decision:
   - *Keep separate* deletes the review and changes neither entity.
   - *Merge two Capabilities* keeps the one with the earlier `created_at`, or the incoming one if they are equal. The other is deleted, and a `MergedCapability` marker names the survivor. Its `REQUIRES`, `COVERS` and `MITIGATED_BY` edges move to the survivor. The preview shows the survivor, the number of edges and what changes for the governing Policy.
   - *Merge two Roles* of one instrument keeps the incoming Role. The other is deleted, with a `MergedRole` marker, and its Obligations move to the survivor. No Policy governs a Role, so there is nothing more to acknowledge.

   The buttons are on the artifact. The chat advises, and the user clicks.
3. **Keep separate.** `resolve-near-miss` runs at once, without a passkey, and is recorded in the audit trail. The artifact shows that the review is closed and that both entities are unchanged.
4. **Merge a chosen set.** The user chooses the reviews, and the client never does it for them. Capabilities and Roles can be mixed, in any number, but no two reviews may share an entity. `merge-near-misses` returns one preview for each review and creates one approval, which expires. It is bound to this set, the state of each pair and the acknowledgments.
   - If exactly one of two Capabilities has a governing Policy, the merge changes what that Policy governs. The officer must acknowledge this for each such review, in `acknowledged_review_ids`, before an approval exists.
   - If the two are governed by different Policies, the merge is refused. The refusal names the review and `release-capability-governance`. Keeping them separate is still possible.

   The officer signs once, against the relying party of PS Service. Nothing is written before that. PS Service then checks that the signer still holds `ComplianceOfficer` and runs the merges one after another. Each one gets its own audit row, `capability.merge` or `role.merge`, with the state before and after and the id of the review. If the officer declines, or the approval expires, nothing changes and the artifact says so.
5. **Outcome.** `check-near-miss-merges` reports `pending`, `expired` or `signed`. Once signed, each review has its own result:
   - `merged`, with the ids of the survivor and the absorbed entity.
   - `failed`, with the reason. That merge changed nothing, and the others are not affected.
   - `unsettled`: the outcome is not known yet. Check again later. It is never shown as done or as failed.

   Failures are named, and nothing is retried silently: the review does not exist or is already resolved (PS Service cannot tell which), the review is stale because another merge took one of its entities, the graph cannot be reached, or the audit trail is unavailable. In the last case that merge did not run, and the approval is used up, so a new one is needed.
6. **Next.** The number in the Inbox goes down, and the next review is one step away. A merge can make other reviews of the same entity stale, so the list always shows the current state.

## Artifacts

- The list of reviews: a report.
- One comparison artifact for each opened review: the pair, the effects, the buttons and then the result.

## Approvals and notifications

- One passkey approval for each set of merges. The summary lists every merge. Keeping a pair separate never needs one.
- A merge can be reversed with `unmerge-entities` ([CUC-07](../merge-duplicates/)), from the state in the audit row. The deleted review does not come back. The pair is offered again only if a later ingestion or restore finds it.
- Resolving a review clears its Inbox item. There is no notification.

## Contracts touched

- **H-1 Tool loop:** the calls. A later conversation can pick up an approval that is not signed yet.
- **H-4 Permissions and approvals:** the preview and the acknowledgment.
- **PSC-6 Conversation persistence:** the review resumes with its artifacts and its approval.
- **PSC-7 Notifications and Inbox:** near misses are the Inbox items that the system creates.
- **PSC-9 Authentication flows:** the ceremony inside the client. Today `approval_url` opens in a separate browser window, which SP-4 tests.
- **PSC-10 Artifact type registry:** a comparison is neither edited nor scored.

## Decided

Creating and running a merge both need the explicit `ComplianceOfficer` grant, like the merges of CUC-07. Only its creator can check a set with `check-near-miss-merges`. Any logged-in user can keep a pair separate.

## Open points

- **Who sees a review.** An assignment (Q-12) may limit it.
- **A review that turns stale on the screen.** The signature protects the graph. Whether the pane checks again before it offers the ceremony, or relies on the named error, is open (NFR-3).
- **After a decision.** The client can open the next review or return to the list.
