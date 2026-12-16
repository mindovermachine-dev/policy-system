---
title: ps-client
description: The design of a native client for Policy System. Nothing of it is built yet.
---

ps-client is the planned native client of Policy System: a chat beside the documents that the chat is about, for desktop and web. It is a design
in draft. No code exists, and no technology is chosen.

| Page | What it describes |
| --- | --- |
| [Use cases](./use-cases/) | The twelve use cases of the first version (v1), step by step |
| [Mockup](./mockup/) | A clickable example, from a question about a gap to a proposed policy |
| [Contracts](./contracts/) | What the client and PS Service must provide, and what PS Service lacks today |
| [Technology selection](./technology/) | How the technologies will be chosen, and the tests that decide |

## What it is for

ps-client is an agent harness: the same kind of program as a general chat or coding agent, made for compliance work. It is meant to be the complete product
for every role, administrators included. The operator commands of [PS-Cli](../ps-cli/) could then be retired, but only once ps-client can
send local files for ingestion.

Two kinds of work dominate, in this order:

1. "Do we have a gap?" PS Service answers questions about the graph, with `source_ref` citations ([CUC-08](./use-cases/ask-gap-question/)).
2. "Help me close the gap." The user writes a Policy, its Standards and its Controls until each reaches the `pass_threshold` of its rubric
   ([CUC-09](./use-cases/author-policy-tree/), [CUC-10](./use-cases/propose-policy/)).

### The assumption about local models

Most of this work may not need an advanced model. It could run on a reasonable local model, if the rubric is scored
independently of the client's model. This is an assumption to test, in [SP-2](./technology/#tests), not a decision.

The model is therefore replaceable, and a local one is an extra option beside a hosted one. The reason is to own the experience, not cost or privacy.

## Surfaces

| Surface | What it holds |
| --- | --- |
| Login Screen | Shown until the user has logged in with a passkey through the OIDC provider, and again after logout |
| User Pane | The Inbox, with work that needs the user's decision. The Library, with the user's conversations, documents and reports. The user's identity, and logout |
| Chat Pane | The dialogue, which scrolls from the bottom up. The AI asks one question at a time |
| Artifact Pane | Tabs with drafts and their scores, reports, runs and comparisons |

## Principles of interaction

**Chat is the instrument, and the document is the state.** Structured content appears in the Artifact Pane, and comments stay in the chat. The document is stored
on the server and the model only makes tool calls, so a weak model cannot corrupt it.

**No blank page.** The full structure of a document appears at once, with a first draft. The user reacts to it and improves it.

**The pane is the user's memory.** People do not remember their earlier answers. Because earlier sections stay visible, the user can also spot a contradiction, not only the model.

**Scoring is visible.** The rubric is scored in the background, and each section shows its score on a badge. A click on the badge shows each criterion with pass, partial or
fail and a reason of one line, so the document explains itself without the chat.

**Edits are implicit, and progress is explicit.** A section changes as the discussion converges, without a confirmation for each edit. When it passes, the AI says so and asks
whether to move on. The user decides the pace.

**The user can type in the document.** A manual edit uses the same draft contract as an edit from the chat, is scored in the same way and is visible to the model. The AI
says that it saw the change, scores it again, comments, follows the user's new focus, and returns to where it was. If both edit at once, the user's text wins.

## Artifacts

| Kind | What it is | Examples |
| --- | --- | --- |
| Report | Read-only, with its citations | The answer to a question, a list of role assignments |
| Draft | Editable, and scored against a rubric | Policy, Standard, Control |
| Run | The progress of each stage while a run is active, then its permanent record | Ingestion, restore |
| Comparison | A pair side by side, with the effect of each decision | Near misses, duplicates |

All kinds share one contract, which says for each type whether it can be edited and whether it is scored. A new document type with a rubric therefore needs no change in the client.

Artifacts collect as tabs. Where an artifact came from, such as the gap report behind a draft, stays one click away.

## Conversations

Every conversation is kept on the server, so it follows the user between desktop and web. Some conversations belong to a document.

- A document has one continuous conversation. It is part of the record of the draft, beside its audit trail.
- A conversation opens from the list of conversations, from the list of documents or from an Inbox item. All three restore the same conversation with its artifacts.
- A user can leave a draft at any point and return days later. The scores are kept, and the chat recaps. See [CUC-11](./use-cases/return-and-resume/).

## Approvals

A passkey is needed only at a lifecycle boundary: propose, approve, delete and similar steps that are irreversible or visible to others. An edit of a draft never
needs one.

The user starts such a step on purpose. The button is on the document in the Artifact Pane. The chat can say that a document is ready, but never clicks. What the user signs is bound to
exactly what is shown: the tree, its final scores and a digest.

A user has two passkeys, with the same gesture. The login passkey belongs to the OIDC provider. The signing passkey belongs to PS Service, which is its own WebAuthn
relying party. See [Passkey Signing](../ps-service/passkey-signing/).

### Notifications and the Inbox

A notification says that something the user was watching has finished, such as a run. The Inbox says that something needs the user's decision, such as a near miss
or an assignment. An assignment comes from a person or from the system.

## What v1 covers

V1 is the journey of an evaluator, who can use a new installation from start to end through the client alone: log in, invite users, assign roles, ingest or restore instruments,
clean up duplicates, find gaps, write policies and propose them. These are the [use cases](./use-cases/) CUC-01 to CUC-12.

Not in v1:

- Following up amendments of regulations
- Assessing whether an instrument applies
- Browsing the audit trail
- Sending local files for ingestion, and retiring the commands of PS-Cli that depend on it

The skills of the plugin fall into five classes: question to report, authoring and lifecycle, long runs, review and resolve, and administration. All five
fit the surfaces above.

## Open questions

| ID | Question |
| --- | --- |
| Q-10 | A colleague opens a draft that has a conversation. Do they join it, read it, or something else? Conversations with several users are not designed |
| Q-11 | Does a document's conversation freeze when the document is no longer a draft? How long is it kept and how is it shortened, when it is part of a governance record and GDPR applies? |
| Q-12 | How does the assignment of work behind the Inbox function: its states, who assigns and to whom, work created by people and by the system, the relation to AccessRoles and to the ban on approving your own policy, and notifications? |
| Q-13 | Where is the rubric scored? A component of PS Service keeps the score objective and weak client models honest. The alternative is that the client's model scores and PS Service stores the result |

Why these choices were made is recorded in the [exploration of a native client](https://github.com/mindovermachine-dev/policy-system/blob/main/docs/research/ps-native-client-exploration.md).
