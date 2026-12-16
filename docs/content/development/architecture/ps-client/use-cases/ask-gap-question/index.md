---
title: "CUC-08: Ask a gap question"
description: How a user asks a compliance question in ps-client and gets a report with citations.
---

| | |
| --- | --- |
| Actor | Any logged-in user. The example is a Compliance Officer who asks "do we have a gap for DORA incident reporting?" |
| Goal | An answer from the graph with citations, as a report that the user can act on, also by writing a policy ([CUC-09](../author-policy-tree/)) |

The [mockup](../../mockup/) shows this use case.

## Entry points

- A new conversation: the user opens ps-client and asks.
- The Library, to resume a conversation with its reports ([CUC-11](../return-and-resume/)).

## Preconditions

- The user is logged in. No role is needed, because nothing is changed.
- The graph has the content, ingested or restored (CUC-04, CUC-05). Without it the honest answer is that the graph does not contain this.

## Beats

1. **Ask.** The user asks in the chat. The Artifact Pane does not change until there is an answer to show.
2. **Confirm the intent.** The AI says in plain words what it thinks the user wants to know and what it will include, also its own defaults, such as counting only active requirements. The user confirms or corrects. It asks one question at a time, more for an ambiguous question and fewer for a clear one. Names from the schema and query syntax do not appear in the chat.
3. **Retrieve.** The AI queries the graph through tools, builds the answer and tries to prove it wrong. The chat can show that work is in progress, but no queries or rows.
4. **Report.** A read-only report opens in a new tab. For the example it holds the Capability, its Obligations, the missing governing Policy and the `source_ref` citations. The chat gives a short answer and one line on confidence: that the graph was queried live, and how the attempt to prove the answer wrong ended. Then it asks what the user wants to do. Queries, rows and attempts are shown on request.
5. **Follow up.** More questions refine the answer or extend it. Each structured answer is a new tab, and earlier reports stay.
6. **Act or leave.** The user says "help me close this gap", which starts CUC-09 with the report as its source, or leaves. The conversation is kept with its reports. It belongs to no document unless a draft was started.

## Artifacts

- One report for each structured answer, with its citations.

## Approvals and notifications

None.

## Contracts touched

- **H-1 Tool loop:** the client runs every query against PS Service. The model never reaches the graph directly.
- **H-2 Streaming:** the answer streams, and the report fills as results arrive.
- **H-3 Context management:** the confirmed intent and earlier answers stay available.
- **H-6 Model provider:** this is the main work that tests a local model (SP-2), so it must not assume a hosted one.
- **PSC-6 Conversation persistence:** the conversation and its reports are restored.
- **PSC-10 Artifact type registry:** a report is neither edited nor scored.

## Open points

- The structure of a report can come from a template that PS Service serves, or from the model for each answer. The artifact contract allows both.
- A resumed report can be stored, or built again. If it is built again, it may differ from what the user saw, without notice.
