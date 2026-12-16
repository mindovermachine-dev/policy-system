---
title: The graph mutation log
description: How every change to a graph is recorded, so that the graph can be rebuilt and checked.
---

The graphs in FalkorDB are not the original. The original is a log in PS Postgres that holds every change, in order.
A graph is what you get when you play the log from the start, so a lost graph can be rebuilt and a changed one can be
found.

## How a write happens

Everything that changes a graph goes through one component, the *graph write gateway*: ingestion, merging, policy
changes, cleanup, amendments, exports that add embeddings, and restores.

1. The writer submits a *transaction group*: changes that belong together.
2. The gateway refuses the group if it names a node label or relationship type that is not allowed.
3. The gateway writes the whole group to the log, or nothing. If the log does not accept it, the graph is not changed.
4. The gateway applies the group to FalkorDB.

The log comes first because a change that is in the log but not in the graph can be applied later. A change that is
only in the graph would be lost at the next rebuild, and nobody would know.

The price is that no change is possible while PS Postgres is down, even if FalkorDB works.

## Vocabulary

| Term | Meaning |
| --- | --- |
| Mutation log | The record of every change to the content of the graphs. Entries are added, never changed or removed. |
| Log entry | One change: the graph, the node or relationship, and the content written |
| Transaction group | Entries that are logged together or not at all. A group can span several graphs: a restore changes all its graphs in one group. |
| Per-graph sequence | The numbering of the entries of one graph, without gaps. The numbers of two graphs are unrelated. |
| Applied marker | The number of the last entry that a graph contains. The graph is up to date when this is the last entry in the log. |
| Digest | A fingerprint of the content of a graph. Two graphs have the same digest only if they have the same content. |
| Digest checkpoint | A digest recorded for one graph at one position in its sequence |

None of these are nodes in the graph, so you cannot query them.

## The log and the audit trail

They answer different questions. The audit trail says who did what and when: a person approved a policy. The mutation
log says what that did to the graph: these nodes got this status.

A log entry carries the id of the audit event that caused it, when there is one. Edits of a draft Policy are not audited
and have none. An ingestion that has no signed-in user to name is audited under the fixed actor `system:ingestion`, with
the action `ingestion_run.submit`. If that event cannot be recorded, the ingestion does not start.

## What the digest compares

The digest covers every node with its labels, properties and embedding, and every relationship with its type, direction,
ends and properties. It ignores the internal ids of FalkorDB, the order in which things were added and the bookkeeping
of a rebuild in progress.

The comparison is exact. Numbers are compared bit by bit, so an embedding that differs in the last digit, or `0.0` and
`-0.0`, gives another digest. Duplicates count: two equal nodes are not the same as one.

A digest starts with `sha256:`. It is a SHA-256 hash of the sorted hashes of all nodes and relationships. The method has a
version, `ps-graph-digest-v1`, because a new method makes every recorded checkpoint useless.

## Relationships have an identity

Every relationship that the gateway writes has a property `identity`, for example
`HAS:role_controller_4ae164->obl_ensure_default_privacy_by_design_and_by_default_9809b3`. It is made of the type and the
ids of both ends, so writing the same relationship twice gives one relationship.

Graphs from before the gateway have relationships without this property. The gateway adds it before the first write to such
a graph, so that the next ingest does not create a second relationship next to the old one.

To rebuild a graph or act on a drift alert, see [Keep the graphs correct](../../operate/graphs/).
