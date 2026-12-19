---
title: Duplicates and merges
description: How equal duties become one node, and how a wrong decision is undone.
---

Regulations use different words for the same thing. If "Security Logging" and "Security Event Logging" stay two
Capabilities, your policy for one does not count for the other, and the graph shows a gap that is not there. Policy System
therefore brings equal nodes together, partly by itself and partly when a person decides.

## What happens by itself

The id of a node comes from its content, so the same Capability name always gives the same node.

When an incoming Capability has another name but is very similar to an existing one, Policy System uses the existing one.
Similar pairs that are not close enough are recorded as *near misses* for a person to review. Two similar Roles of one
instrument are also recorded as a near miss, and are never merged by themselves.

This can be wrong, because similar words can mean different duties. You can list every such decision and undo it.

## What a person decides

A Compliance Officer can merge two nodes that mean the same, and approves each merge with a passkey. One node survives and
the other is deleted. Its relationships move to the survivor, and the audit trail keeps a complete copy of it. Every near-miss
review that names the deleted node is deleted with it, so the graph holds only reviews that a person can decide.

| Kind | Which two can be merged | What moves to the survivor |
| --- | --- | --- |
| Capability | Any two. Not when two different Policies govern them. | Its Obligations, practice areas and risk paths, and its Policy if the survivor has none |
| Obligation | Two of the same Role | Its Requirements and Capabilities |
| Role | Two of the same instrument | Its Obligations, which keep their ids |

A survivor keeps what only one node can have. A surviving Role keeps its own definition and `source_ref`, and a surviving
Obligation keeps its Role.

## Why a merge leaves a marker

Ids come from content, so the next ingest or restore of the same text would create the deleted node again. To prevent
this, a small marker node stays in the graph and says where the old id now leads:

| Marker | Left by | Points to the new node with |
| --- | --- | --- |
| `MergedCapability`, `MergedObligation`, `MergedRole` | A merge by a Compliance Officer | `merged_into` |
| `ResolvedCapability` | An incoming Capability that was replaced by a similar one | `resolves_to` |

Markers can form a chain, and an ingest follows it to the end. A `ResolvedCapability` marker also keeps the decision
stable: when an amended regulation arrives, the same Capability is used as before, even if a newer one would now be more
similar.

A marker is not a Capability, Obligation or Role. It never counts as one, is never compared with incoming nodes and is
never part of an export. If you query the graph directly, every `Capability` node is a live one, and you need no filter
for merged nodes.

## Undo a decision

**A merge** can be reversed. The deleted node returns with its old id and properties, gets back exactly what the merge
moved, and its marker is removed. What the survivor gained later stays with the survivor. A Role merge cannot be reversed
while a later merge depends on it, so reverse the later one first.

**An automatic replacement** is undone with a split, because no node was deleted and there is nothing to bring back. The
Capability is created from the ingested regulation, its relationships move to it and the marker is removed. A
relationship that the regulations support for both Capabilities stays on both.

After a split, the new Capability has no Policy. This is on purpose: the old Policy was never written for it, and the
graph must show the gap. If the split was a mistake, merge the two Capabilities.

For the steps, see [Clean up duplicates](../../use/duplicates/) and [Review near misses](../../use/near-misses/).
