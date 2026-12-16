---
title: "CUC-12: Act on an Inbox assignment"
description: How a user of ps-client finds and makes the decisions that wait for them.
---

| | |
| --- | --- |
| Actor | Any logged-in user with decisions to make. The example is a `PolicyManager` who approves or rejects a proposed Policy tree |
| Goal | Decisions that wait for the user are in one place, open where they can be made, and disappear once made, by this user or someone else |

V1 has a minimal form. PS Service stores no assignments, states or assignees ([Q-12](../../#open-questions)), so the Inbox computes its items from what PS Service already knows.
An item is a view, not a record.

## Entry points

- The Inbox in the User Pane.
- A notification can point to an Inbox item. It still says that something finished, while the Inbox says that something needs the user.

## Preconditions

- The user is logged in. They see what they could act on: unresolved near misses, and for a `PolicyManager` the proposed Policies of others.

## Beats

1. **The list.** Each item says what it is and which decision it needs: a near miss to judge ([CUC-06](../resolve-near-miss/)) or a proposed Policy to approve. An item exists as long as its cause does. It cannot be marked as done, postponed or assigned.
2. **Open an item.** It opens as [CUC-11](../return-and-resume/) describes. A near miss opens its comparison artifact. A proposed Policy opens read-only, with its content, final scores and badges and the conversation that produced it, so the approver can read how it came about. This is the first case of a second person in the conversation of a document (Q-10).
3. **Decide.** **Approve** and **Reject** are on the artifact. The chat can go through the tree and the scores but never clicks. The effect is shown first:
   - *Approve* makes the whole tree `approved`. If this Policy supersedes an approved one, it takes over the Capabilities of the earlier Policy, and the tree of the earlier one becomes `deprecated` directly afterwards.
   - *Reject* returns the tree to its owner as a draft.

   Nobody can approve or reject their own Policy. The client says so before the ceremony, not through a failure in it.
4. **Sign.** Approval is a lifecycle boundary. The summary is bound to the tree, its scores and the digest, as in [CUC-10](../propose-policy/). The audit trail names the approver.
5. **The item disappears.** This happens whoever made the decision. A user who opens an item that is already resolved sees the current state, for example "approved 5 minutes ago", with the name of the approver.

Work assigned by a person, its states, delegation and notifications about it are not in v1. They need the design of Q-12, and will use the same Inbox.

## Artifacts

- The proposed Policy tree, read-only with its scores. Other items show what their own use case shows. The Inbox is part of the User Pane, not an artifact.

## Approvals and notifications

- One passkey ceremony to approve. As for CUC-10, PS Service does not require it yet.
- A decision removes the item for everyone. There is no notification.

## Contracts touched

- **PSC-7 Notifications and Inbox:** the client half. Computed items could be a first answer, so the store of work items can come later.
- **PSC-1 Document read** and **PSC-4 Scoring:** the content and the stored scores that the approver signs.
- **PSC-6 Conversation persistence:** the conversation that the approver reads.
- **PSC-9 Authentication flows** and **H-4 Permissions and approvals:** the ceremony and its summary.
- **H-1 Tool loop:** finding the items, reading the tree and making the change.

## Open points

- **Q-12 is the real gap.** The minimal Inbox is made so that it can be built without it. Whether to ship it first and change the items to records later is still to be confirmed.
- **A passkey to reject.** Approval is signed. A rejection only returns a draft and is undone by proposing again, so a confirmation may be enough.
- **The owner is not told** that their Policy was approved or rejected. This is the most noticeable gap in notifications on the evaluator's journey.
- **Questions of the approver**, such as why section 3 scores 2, can be part of the document's conversation or have their own (Q-10).
