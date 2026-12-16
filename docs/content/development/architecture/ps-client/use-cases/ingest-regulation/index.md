---
title: "CUC-04: Ingest a regulation"
description: How a Compliance Officer ingests an EU regulation in ps-client and follows the run.
---

| | |
| --- | --- |
| Actor | Compliance Officer, with the `ComplianceOfficer` role |
| Goal | One EU regulation, named by its CELEX number, ingested and merged into the company graph. The run can be followed, left and found again |

## Entry points

- A new conversation: "ingest the CRA".
- The Library, to see how far a run has come ([CUC-11](../return-and-resume/)).
- The notification that a run has finished, which opens the same conversation.

## Preconditions

- The user holds `ComplianceOfficer`.
- The CELEX number exists in Cellar/ELI. If it is already ingested, nothing runs. The answer is a rejection, or an explicit "already ingested" for an older instrument that has no stored CELEX number.
- The user gives the `short_name` of the instrument. It is never guessed.

## Beats

1. **Ask.** The user names the regulation. The AI asks for the CELEX number or the `short_name` if one is missing.
2. **Confirm.** The AI repeats both, and the user confirms. This is enough, because ingestion only adds and merges.
3. **Submit.** PS Service records the request in the audit trail, returns a `run_id` at once and works on. If the request cannot be recorded, the run does not start. A run artifact opens in a new tab with the four stages: ingestion, extraction, derivation and merge.
4. **Watch, or leave.** The artifact follows the stages. The chat says something when the stage changes, not at each status check. A run takes minutes, and it continues in PS Service when the user leaves. A slow run has not failed. Nothing is submitted again or retried silently.
5. **Return.** Every entry point leads to the same conversation and the current state of the run. When the run finishes, the user gets a notification, not an Inbox item.
6. **End.** On success the artifact becomes the permanent record: the id of the instrument and a summary of each stage, with the numbers of new Obligations, new Capabilities and matched Capabilities. The chat gives the short version. On failure both show the named error.
7. **What follows.** The regulation can be queried at once ([CUC-08](../ask-gap-question/)). Near misses that the merge found are decisions, not news, so they become Inbox items ([CUC-06](../resolve-near-miss/)). A near miss is a pair of Capabilities or of Roles that scores at or above the review threshold of its kind. A pair that is already under review is not added again.

## Artifacts

- One run artifact: the progress, then the permanent record.

## Approvals and notifications

- No passkey.
- One notification to the user who started the run, on success and on failure.
- The near misses become Inbox items created by the system. How they are assigned is [Q-12](../../#open-questions).

## Contracts touched

- **PSC-8 Run progress:** this use case is the reason for it.
- **PSC-7 Notifications and Inbox:** the notification, and the near misses.
- **PSC-6 Conversation persistence:** the conversation and the artifact survive when the client is closed.
- **H-1 Tool loop, H-2 Streaming, H-4 Permissions and approvals:** the calls, the live artifact and the confirmation.
- **PSC-10 Artifact type registry:** a run is neither edited nor scored.

## Open points

- **Who polls.** Today the skill polls within the tool loop of the model. In ps-client the program itself could subscribe or poll, so that a long run uses no model context. The server half is PSC-8, the client half depends on TD-1 and TD-5.
- **Where runs are listed.** In the Library beside reports and drafts, or only in their conversations.
- **Notifications when no client is open.** PSC-7 does not cover this yet.
