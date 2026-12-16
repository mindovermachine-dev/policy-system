---
title: "CUC-05: Restore a curated instrument"
description: How a Compliance Officer restores an instrument from the curated catalog in ps-client.
---

| | |
| --- | --- |
| Actor | Compliance Officer, with the `ComplianceOfficer` role |
| Goal | One curated instrument, an external regulation or an internal one such as engineering practices, restored into the compliance graph, with a record of the result |

The run artifact is the one of [CUC-04](../ingest-regulation/). This page describes the differences.

## Entry points

- A new conversation: "restore DORA from the catalog", or "what is in the catalog?".
- The Library, to open the conversation or its artifacts later ([CUC-11](../return-and-resume/)).

## Preconditions

- The user holds `ComplianceOfficer` for the restore. Any logged-in user can see the catalog.
- The curated content source can be reached, and the instrument is in it.
- The instrument may already be in the graph. A restore replaces what it wrote before, so it can be repeated.

## Beats

1. **Discover.** If the user does not know the `instrument_id`, a read-only report lists every curated instrument with its id. The user picks one. The AI never guesses an id.
2. **Confirm.** The AI repeats the `instrument_id` and says that the restore writes the native graph, the baseline and the company graph. If the instrument is already there, it says that repeating is safe. The user confirms.
3. **Run.** PS Service writes the audit row first. If that fails, nothing is restored. A run artifact opens. A restore is one call that answers at the end, so the artifact can show the stages only then.
4. **End.** On success the artifact is the record, with the `instrument_id` and the status of each stage. Each failure is named: the source cannot be reached, the checksum or the schema version is wrong, a stage failed, the graph cannot be reached, or the audit trail is unavailable and nothing ran. Nothing is retried silently.
5. **What follows.** The instrument can be queried at once ([CUC-08](../ask-gap-question/)).
   - The Policies, Standards and Controls of an internal instrument arrive as drafts that belong to the user who restored them. The chat says so. Each Policy must be proposed ([CUC-10](../propose-policy/)) and approved by someone else before it applies. A Policy that was already there is not changed.
   - Near misses are recorded as for an ingestion, with the same thresholds ([CUC-06](../resolve-near-miss/)).

## Artifacts

- The catalog: a report, if the user asked for it.
- One run artifact for each restore.

## Approvals and notifications

- No passkey. The confirmation in the chat is the gate, because a restore can be repeated and replaces only its own content.
- A notification only if the run outlives the conversation, which cannot happen while the restore is one call.
- No Inbox item for the restore itself.

## Contracts touched

- **PSC-8 Run progress:** the record. Live progress applies only if a restore starts to report its stages.
- **PSC-6 Conversation persistence:** the conversation, the report and the record are restored together.
- **H-1 Tool loop, H-4 Permissions and approvals:** the calls and the confirmation.
- **PSC-10 Artifact type registry:** the report and the run are neither edited nor scored.

## Open points

- **Progress of a restore.** It could get a `run_id` and visible stages like an ingestion, or stay one call. A call of several minutes fits badly in a chat. The question in CUC-04 about who polls applies only in the first case.
- **An outdated catalog.** The source can change between the list and the restore. Either the list must be refreshed, or the named errors are enough.
