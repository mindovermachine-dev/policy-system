---
title: Contracts
description: What ps-client and PS Service must provide, and what PS Service lacks today.
---

These are requirements on interfaces, whatever technology is chosen. The [use cases](../use-cases/) and the
[technology selection](../technology/) refer to them by id.

## Client harness

| ID | Contract | Requirement |
| --- | --- | --- |
| H-1 | Tool loop | The client owns the loop: the model proposes tool calls, the client runs them against PS Service, and the results return to the model |
| H-2 | Streaming | Text streams into the Chat Pane, and artifacts update as results arrive |
| H-3 | Context management | The history, the state of the artifacts and the recaps fit within the context limit of the model |
| H-4 | Permissions and approvals | Previews and acknowledgments work the same way whichever model is used |
| H-5 | Session persistence | A conversation and its artifact tabs are restored from the server |
| H-6 | Model provider | Hosted and local models implement one interface. The harness must not assume a hosted model |

## Policy System

The status is what PS Service provides today. A gap must be closed in PS Service, whichever technology the client uses.

| ID | Contract | Requirement | Status |
| --- | --- | --- | --- |
| PSC-1 | Document read | The full content of a document, every field and the tree, for any type, so that the pane needs no Cypher | [Partial](#psc-1-document-read) |
| PSC-2 | Document write | A change of single fields in a draft, by its owner or an elevated role, only while it is a draft. Edits from the chat and by hand use this one path | [Exists](#psc-2-document-write) |
| PSC-3 | Rubric as data | For each document type: sections, criterion ids, weights, guidance and `pass_threshold`. A new type needs no change in the client | [Missing](#psc-3-rubric-as-data) |
| PSC-4 | Scoring | A result and a reason of one line for each criterion, and the total, scored again after an edit. The scorecards are stored | [Missing](#psc-4-scoring) |
| PSC-5 | Document sync | An edit from any source (chat, pane or another session) reaches the pane and the model without a manual refresh | Missing. There is no channel for events |
| PSC-6 | Conversation persistence | Conversations on the server, one for each document, links between sessions and artifacts, and conversations that belong to no document | Missing. A conversation exists only in the program that runs the skill |
| PSC-7 | Notifications and Inbox | Work items created by people and by the system, and a notification when a watched conversation finishes | [Missing](#psc-7-notifications-and-inbox) |
| PSC-8 | Run progress | The status of each stage of a run, also after the conversation that started it is closed | [Partial](#psc-8-run-progress) |
| PSC-9 | Authentication flows | OIDC login with code and PKCE from desktop and browser. Signing ceremonies against the relying party of PS Service, inside the client | [Partial](#psc-9-authentication-flows) |
| PSC-10 | Artifact type registry | For each type, whether it can be edited and whether it is scored | Missing. It follows easily from PSC-3 |
| PSC-11 | File intake, after v1 | Local documents sent through the client, JSON first and PDF later. PS-Cli cannot be retired without it | Exists only in PS-Cli, as `ps-cli ingest document` |
| PSC-12 | The caller's own grants | Any logged-in user can read their own AccessRoles, so the client can show what they may do instead of showing refusals | [Missing](#psc-12-the-callers-own-grants) |

### PSC-1 Document read

`get-policy` returns the tree with ids, titles and statuses, the type of each Control, and the version and owner of the Policy. It returns no content fields.

### PSC-2 Document write

`update-policy-draft`, `update-standard-draft` and `update-control-draft` change only the fields they are given. The allowed fields come from the domain schema. See [Policy Lifecycle](../../ps-service/policy-lifecycle/).

### PSC-3 Rubric as data

The rubrics are markdown files in the plugin. Their scoring model does not depend on the document type: it has stable criterion ids, weights,
descriptions of the scores 0, 1 and 2, and thresholds. The typed registry of the domain schema does not depend on it either. Both must be served as data.

### PSC-4 Scoring

PS Service does not score. Today the model that runs the authoring skill also scores, which contradicts the idea of an independent check. Where scoring will run is open ([Q-13](../#open-questions)).

### PSC-7 Notifications and Inbox

PS Service has no concept of assigned work. Who may approve a policy depends on a role, not on an assignment. This needs a domain design first ([Q-12](../#open-questions)).

### PSC-8 Run progress

[Ingestion Runs](../../ps-service/ingestion-runs/) stores the status and result of a run, and a client can poll it. A way to subscribe or be notified is missing.

### PSC-9 Authentication flows

PS Service validates OIDC tokens, and [Passkey Signing](../../ps-service/passkey-signing/) has pages that open in a separate browser window. The login in the client and the ceremony inside it are missing. See the tests [SP-4 and SP-5](../technology/#tests).

### PSC-12 The caller's own grants

Only a `SystemAdmin` or `SystemOwner` can call `list-access-roles`. No tool lets other users read their own roles.

## Other requirements

| ID | Subject | Requirement |
| --- | --- | --- |
| NFR-1 | Platforms | Desktop and web, with macOS desktop first. The same design applies to both |
| NFR-2 | Response | Text streams without a visible stall. A new score arrives fast enough to keep the conversation going. No number is set: run a load test before you rely on one |
| NFR-3 | Degraded states | If scoring or a document cannot be reached, its badges and sections turn grey. Old state is never shown as current |
| NFR-4 | Accessibility | Badges and criteria can be read without colour, and the keyboard reaches every pane |
| NFR-5 | Licences | The licence of every embedded dependency is reviewed before it is adopted. NobodyWho, under the copyleft licence EUPL-1.2, is an example |
| NFR-6 | One company | The client assumes a single tenant. It reaches data only through the authenticated interfaces of PS Service, never a database |
