---
title: ps-client use cases
description: The use cases of the planned ps-client, and how to write a new one.
---

Each use case describes what the user does and sees in [ps-client](../). They are one level below the [use cases of the system](../../use-cases/), UC-1 to UC-4. ps-client is not built, so
the steps in the client are a design. The rules of PS Service that they mention exist today, unless a page says otherwise.

| Use case | Class | Serves |
| --- | --- | --- |
| [CUC-01 First login and session](./first-login/) | none | none |
| [CUC-02 Invite a user](./invite-user/) | Administration | none |
| [CUC-03 Grant or revoke an access role](./manage-access-role/) | Administration | none |
| [CUC-04 Ingest a regulation](./ingest-regulation/) | Long run | UC-1 |
| [CUC-05 Restore a curated instrument](./restore-instrument/) | Long run | UC-1 |
| [CUC-06 Resolve a near miss](./resolve-near-miss/) | Review and resolve | UC-1 |
| [CUC-07 Merge duplicates](./merge-duplicates/) | Review and resolve | none |
| [CUC-08 Ask a gap question](./ask-gap-question/) | Question to report | UC-3 |
| [CUC-09 Author a policy tree](./author-policy-tree/) | Authoring | UC-2 |
| [CUC-10 Propose a policy](./propose-policy/) | Lifecycle | UC-2 |
| [CUC-11 Return and resume](./return-and-resume/) | none | none |
| [CUC-12 Act on an Inbox assignment](./act-on-assignment/) | none | none |

All twelve are specified and belong to v1. CUC-12 is in v1 in a minimal form.

## Add a use case

Give it the next CUC number when it is designed, add it to the table above and to the sidebar, and use the same parts as the others:

| Part | What it says |
| --- | --- |
| Table at the top | The actor, and the goal: what the actor leaves with, in one sentence |
| Entry points | What opens it: a new conversation, the Library (a conversation or a document) or an Inbox item |
| Preconditions | What must be true: roles, the state of the graph, earlier use cases |
| Beats | Numbered steps: what the user does, what the Chat Pane says and what the Artifact Pane shows. No component design and no screen layout |
| Artifacts | What it shows or edits, and of which [kind](../#artifacts) |
| Approvals and notifications | Passkey ceremonies, Inbox items and notifications, or none |
| Contracts touched | The [contract](../contracts/) ids it depends on, and how |
| Open points | What is not decided |
