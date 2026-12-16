---
title: Imported policies
description: What happens to Policies, Standards and Controls that arrive with an internal document.
---

An internal instrument can contain a tree of Policies, Standards and Controls. The tree is imported in the same way
whether you restore a curated internal instrument or ingest an internal document, with `ps-cli ingest document` or with
`POST /ingestions` and `source: "internal"`.

Importing is not approval. Every Policy, Standard and Control arrives as `draft`, whatever `status` the document gives,
and only the Policy Lifecycle (propose, then approve) can change that. The `status` in the document is information only.

The person who imports the document owns its Policies, so they must have a verified identity and the role
`ComplianceOfficer`. Without these, `POST /ingestions` answers `403` and nothing is written. A document without a Policy,
or an external regulation, has no owner, but the role is still needed.

An imported Policy is never merged into an existing one. The id of a node comes from its content, and a node is created
only if that id does not exist. If you import the same content again, existing nodes stay as they are, including those that
were approved in the meantime. A Policy with a similar but different title becomes a separate draft, because titles are not
compared by meaning. A Policy therefore never appears as a near miss.

## Counts in the result

The merge stage of the ingestion response, the `succeeded` entry in the run log, and the `succeeded` log entry of a restore
give these numbers:

| Field | Meaning |
| --- | --- |
| `governance_policies` | Imported Policies |
| `governance_standards` | Imported Standards |
| `governance_controls` | Imported Controls |
| `governance_status_overridden` | Statuses in the document that were replaced by `draft` |

## What a restore costs

A restore is recorded in the graph mutation log, so the log grows by about the size of the instrument. The largest, CRA,
adds about 35,000 entries.

While the restore is swapped in, other writers to `policy_system` and to the graphs of the instrument wait. The wait
depends on the total size of `policy_system`, not on the instrument. Each swap logs it as `hold_seconds`, with the action
`swap_set`.

The target is less than 60 seconds for CRA, with all ten curated instruments in `policy_system`. This has been checked on
test stores only and not on a live instance, so look at `hold_seconds` after the first large restore.
