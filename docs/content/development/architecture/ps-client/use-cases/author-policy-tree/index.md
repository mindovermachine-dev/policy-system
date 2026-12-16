---
title: "CUC-09: Author a policy tree"
description: How a user writes a Policy with its Standards and Controls in ps-client until each passes its rubric.
---

| | |
| --- | --- |
| Actor | Compliance Officer or Policy Manager |
| Goal | A Policy with its Standards and Controls, each at or above the `pass_threshold` of its rubric, still a draft and ready to propose ([CUC-10](../propose-policy/)) |

This is the reference use case of the design. The [mockup](../../mockup/) shows it.

## Entry points

- A conversation about a gap ([CUC-08](../ask-gap-question/)): "help me close this gap".
- An Inbox item that assigns the work for an ingested instrument. This needs assignments, which [CUC-12](../act-on-assignment/) leaves out of v1.
- The Library, to resume the conversation of the document, from the conversation or from the document ([CUC-11](../return-and-resume/)).

## Preconditions

- The user is logged in. Anyone who is can create a Policy and then owns it. Only the owner, a `SystemOwner` or a `SystemAdmin` can edit its draft.
- The graph has the Capability that the user names. If a Policy already governs it, a second one is never started:
  - The user's own draft is resumed.
  - An approved Policy is replaced through a new draft that supersedes it.
  - A proposed Policy must be approved, or returned to draft, first.

## Beats

1. **Scaffold.** The client creates the draft on the server. A new tab shows the whole document, with a marker where content is missing. It is linked to the Capability, and the Obligations that are not covered are its scope. The gap report stays one tab away.
2. **Work through the sections, from top to bottom.** The AI asks one question about the weakest criterion. The user answers, and the section and its badge change. When the section passes, the AI says so and asks whether to move on. After two or three rounds without a pass it shows an example that passes.
3. **Edit by hand.** The user can type in any section at any time. The client saves the edit in the same way as one from the chat. The AI says that it saw the change, scores it again and comments, also on contradictions with earlier sections. It follows the user, then returns to where it was. If both edit at once, the user's text wins.
4. **Look behind a score.** A click on a badge shows each criterion with pass, partial or fail and a reason of one line.
5. **Go down the tree.** Standards and Controls are written in the same way. Each document has its own rubric, badges and threshold.
6. **End.** When every document passes, the AI confirms the score of the whole and says that the tree is ready to propose. It never proposes by itself. The user can leave at any beat and return.

## Artifacts

- The drafts of the Policy, its Standards and its Controls.
- The gap report, if the user came from CUC-08.

## Approvals and notifications

None. Editing a draft never needs a passkey.

## Contracts touched

- **PSC-1 Document read:** the content of every section and the tree.
- **PSC-2 Document write:** each changed field, from the chat and by hand.
- **PSC-3 Rubric as data:** the sections, criteria and threshold of each document type.
- **PSC-4 Scoring:** the result and reason of each criterion after every edit.
- **PSC-5 Document sync:** an edit by hand reaches the model, and one from the chat reaches the pane.
- **PSC-6 Conversation persistence:** the one conversation of this document.
- **H-1 to H-3, H-6:** tool loop, streaming, context and model provider.

## Open points

- Standards and Controls can be separate tabs, or one document with a tree to navigate.
- Where the score is made is [Q-13](../../#open-questions). This use case needs only the result that PSC-4 describes.
