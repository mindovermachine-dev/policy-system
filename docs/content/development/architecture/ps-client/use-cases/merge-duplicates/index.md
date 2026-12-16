---
title: "CUC-07: Merge duplicates"
description: How a Compliance Officer finds, merges, splits and restores duplicate entities in ps-client.
---

| | |
| --- | --- |
| Actor | Compliance Officer, with an explicit `ComplianceOfficer` grant. `SystemOwner` and `SystemAdmin` do not include it, and if the roles cannot be read, access is denied |
| Goal | Duplicates that the pipeline made are cleaned up by human judgement: Capabilities, Obligations of one Role and Roles of one instrument are merged, released or unmerged, and a wrong automatic match is split. Each change has its own passkey approval |

The comparison artifact is the one of [CUC-06](../resolve-near-miss/). There the system has already found the pair. Here the user starts the search, and chooses the pair and which side survives. The rules are described under
[Graph Cleanup](../../../ps-service/graph-cleanup/).

## Entry points

- A new conversation: "find duplicate capabilities", typically after an ingestion or a restore.
- The Library, to resume a cleanup, also one with an approval that is not signed yet ([CUC-11](../return-and-resume/)).

## Preconditions

- The user holds the grant. Without it there is no way around: the client says to ask a `SystemOwner` or `SystemAdmin` for it.
- For a merge of Roles, the same instrument defines both. The same actor under two instruments is two Roles, and PS Service rejects such a pair before an approval exists.

There may be no duplicates. "No candidate groups" is a valid end.

## Beats

1. **Discover.** Each search is read-only and gives a report with every group and field that PS Service returned.
   - Capabilities: for each one its name, number of Obligations and governing Policy, and for the group its evidence (`basis`) and `merge_case`.
   - Obligations, only within one Role, because the same words under two Roles are two duties. Each shows its `source_ref`s, so the officer can check that the regulation really states the duty twice.
   - Roles have no search. The officer names the two, or finds them with a read-only query.
2. **Judge.** A group is a suggestion. The officer chooses the pair, which side survives and which is absorbed. The client never chooses, and the chat never recommends a merge from the evidence of the group alone. The artifact states plainly that the absorbed entity is deleted. Its state is kept in the audit row, and a `MergedCapability`, `MergedObligation` or `MergedRole` marker makes a later ingestion attach to the survivor instead of creating it again. The Obligations of an absorbed Role move to the survivor and keep their ids.
3. **Preview.** The preview never changes the graph. The artifact shows the edges that move, the duplicates that collapse, the Obligations affected and what changes for the Policy. For two Roles it lists the Obligations that move, and the pairs with equal or nearly equal text that end up under one Role and can be merged next.
4. **Acknowledge a change of governance.** This applies to Capabilities with a governing Policy.
   - *One side is governed.* No approval exists yet. The artifact shows the Policy, how its coverage changes and what it governs before and after. The officer acknowledges this in their own words, and the preview runs again. The acknowledgment becomes part of what is signed and of the audit row.
   - *The sides are governed by different Policies.* The merge is refused. The only way is to release the absorbed Capability from its Policy first, which works only while that Policy is a draft. Otherwise the pair cannot be merged, and the client says so.
5. **Confirm, sign, resolve.** The officer confirms in their own words that the two are one duty and that the right one survives. The passkey signs an approval for this pair in the state of the preview, valid for 15 minutes. The result is `merged`, an `error` (the graph is unchanged and the officer starts again from the preview), or `reconciled: applied` after an interruption. An expired approval needs a new preview.
6. **Reverse.** `unmerge-entities` restores a pair from the audit row, with the same preview, confirmation and passkey. It also reverses a merge from CUC-06, but the review does not come back. A merge of Roles cannot be reversed while a later merge depends on it: a merge of an Obligation that it moved, or of the surviving Role. The refusal names the audit event to reverse first. Obligations that the survivor gained later stay on it, and the preview counts them.
7. **Split an automatic resolution.** Company Merge can match an incoming Capability to an existing one because they are similar. The read-only report of `list-capability-resolutions` shows each match with both Capabilities, the governing Policy, the similarity, the instruments that hold the incoming Capability and the number of Obligations that rely on it. If the officer finds a match wrong, `split-capability` previews what moves to the recreated Capability and what stays, for each type of edge. If the existing Capability has a Policy, the answer has `acknowledgment_required`, and the officer must acknowledge before any approval exists that the moving Obligations leave the coverage of that Policy. Passkey and result are as for a merge. The recreated Capability has no governing Policy, so the gap becomes visible. The audit action is `capability.split`, and a wrong split is undone by absorbing the Capability again with `merge-capabilities`.

## Artifacts

- One report for each search, and one for the automatic matches.
- One comparison artifact for each pair: what happens to each side, the effect, the change of governance if there is one, the buttons and then the result.

## Approvals and notifications

- One passkey approval for each change: merge, release, unmerge and split. It is bound to the pair and the state of the preview. A search never creates one.
- The acknowledgment of a change of governance is separate, and comes before any approval exists.
- No Inbox items and no notifications. The user starts a search.

## Contracts touched

- **H-1 Tool loop:** the searches, previews and status checks. `list-capability-resolutions` is one more report, and `split-capability` one more preview that leads to an approval. A later conversation can pick up an approval.
- **H-4 Permissions and approvals:** this use case demands the most of it: a preview, an acknowledgment in free text and a confirmation in the user's own words, all before the ceremony.
- **PSC-6 Conversation persistence:** a cleanup resumes with its artifacts and its approval.
- **PSC-9 Authentication flows:** the ceremony in a separate browser window, as in CUC-06. The user may also have to register the signing passkey there first.
- **PSC-10 Artifact type registry:** reports and comparisons are neither edited nor scored.

## Open points

- A correction of a pipeline decision could instead follow CUC-06's review/resolve shape or have its own use case; it is kept here because it is undone by a cleanup merge.
- Regular searches could create Inbox items, as near misses do. Q-12 would then apply to them too.
- Words that the user writes and then signs are a kind of input that the design of the Artifact Pane does not cover yet.
- The officer chooses which side survives. The artifact must make it impossible to miss at that moment that the other side is deleted.
