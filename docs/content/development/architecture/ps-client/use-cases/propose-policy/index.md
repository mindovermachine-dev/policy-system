---
title: "CUC-10: Propose a policy"
description: How the owner of a draft Policy signs and proposes it in ps-client.
---

| | |
| --- | --- |
| Actor | The owner of the draft. No role is needed |
| Goal | A finished Policy tree moves from `draft` to `proposed` through a signed action of its owner, is recorded in the audit trail and waits for another person's decision |

The [mockup](../../mockup/) shows this use case.

## Entry points

- The end of [CUC-09](../author-policy-tree/), in the conversation of the document.
- The documents in the Library, to propose a finished draft days later ([CUC-11](../return-and-resume/)).

## Preconditions

- The user owns the draft. `propose-policy` refuses everyone else.
- The Policy has at least one Standard. PS Service checks this, but not whether a Standard has Controls.
- Every document reaches its `pass_threshold`. The design requires this. PS Service does not check it, see below.

## Beats

1. **Ready.** All documents pass, and the AI says that the tree is ready to propose. The chat never proposes.
2. **Click.** The user selects **Propose** on the document in the Artifact Pane.
3. **Summary.** The client shows exactly what will be signed: the Policy, its Standards and their Controls, the final score of each, and a digest of the content. The user can cancel without consequences.
4. **Sign.** The user signs with the signing passkey of PS Service, which is not the login passkey.
5. **Change.** The Policy and everything in its tree become `proposed` in one write, with an audit record. The pane no longer offers editing, because only drafts can be edited. Content and badges stay visible as the signed record.
6. **Afterwards.** The conversation of the document records the proposal. A `PolicyManager` who is not the owner approves or rejects it ([CUC-12](../act-on-assignment/)). If it is rejected, or the owner takes it back, the tree is a draft again and continues in CUC-09.

## Artifacts

- The Policy tree, now read-only. The summary belongs to the approval and is not a tab.

## Approvals and notifications

- One passkey ceremony, bound to the exact tree, its final scores and the digest. This is the model for all ceremonies at a lifecycle boundary.
- No notifications and no Inbox items today.

## Contracts touched

- **H-1 Tool loop:** the call to PS Service.
- **H-4 Permissions and approvals:** the summary and its acknowledgment.
- **PSC-1 Document read:** the full tree, in the summary and afterwards.
- **PSC-4 Scoring:** the final scores in the summary need a source that can be trusted.
- **PSC-5 Document sync:** the new status reaches every open session.
- **PSC-6 Conversation persistence:** the proposal is in the conversation of the document.
- **PSC-9 Authentication flows:** the ceremony inside the client, which SP-4 tests.

## Open points

- **Checking the scores.** PS Service cannot require `pass_threshold`, because it does not score ([Q-13](../../#open-questions)). The final scores in the summary have no verified source for the same reason.
- **Requiring the signature.** PS Service demands a passkey approval for a merge of duplicates, but not for `propose-policy` or the other lifecycle steps. A ceremony in the client is only half of the contract.
- **The digest.** What it covers, and whether the client, PS Service or both compute it.
- **The conversation after the proposal.** Whether it freezes is Q-11.
- **Telling the approvers.** Whether a proposal creates an Inbox item for them is Q-12.
