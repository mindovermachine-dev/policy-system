---
title: Clean up duplicates
description: Find duplicate Capabilities, Obligations and Roles, merge them, and undo a merge.
---

Use these steps when the graph has the same duty twice. You decide whether two nodes mean the same, and nothing changes
until you sign with a passkey. The exception is a Capability that an ingestion
[replaced automatically](#check-automatic-replacements). For what a merge does to the graph, see [Duplicates and merges](../../concepts/duplicates/).

You need the role `ComplianceOfficer`. `SystemOwner` and `SystemAdmin` do not include it. The skill is `ps-graph-cleanup`.

## Find duplicates

```text
Find duplicate capabilities in the graph.
```

| You can list | Tool | Read it like this |
| --- | --- | --- |
| Groups of similar Capabilities, with their Obligations and Policies | `find-capability-merge-candidates` | Each group matched by `name` or by `embedding`. `embedding` is less certain, so compare the names. A Capability without a stored embedding is only compared by name. |
| Obligations of one Role with the same or nearly the same text | `find-duplicate-obligations` | Use the `source_ref` of each Requirement to check whether the regulation states the duty twice. The same text under two Roles is two duties, and is not listed. |
| Capabilities that were replaced automatically by a similar one | `list-capability-resolutions` | See [Check automatic replacements](#check-automatic-replacements) |

There is no list of duplicate Roles. Similar Roles of one instrument appear as [near misses](../near-misses/), or you can name two
Roles yourself.

## Merge two nodes

1. Tell Claude which two nodes to merge, and which one survives. You can merge two Capabilities, two Obligations of the same Role,
   or two Roles of the same instrument.
2. Check the preview: what moves to the survivor, and for Capabilities, what happens to the Policy.
3. For Capabilities, follow this table:

   | Policies | What you do |
   | --- | --- |
   | None of the two has a Policy | Continue |
   | One has a Policy | Accept that this Policy will govern the survivor. An approved Policy keeps its content and version, but governs another Capability than before. |
   | Both have the same Policy | Continue |
   | They have different Policies, and at least one is a draft | The merge is refused. First [release a Capability from the draft](#release-a-capability-from-a-policy). |
   | They have different Policies, and none is a draft | You cannot merge them. If one is `proposed`, its owner can first [return it to draft](../policies/#get-a-policy-approved). |

4. Confirm, and [sign the approval](#sign-an-approval).
5. For Roles, look for duplicate Obligations afterwards. The preview lists the pairs that are now under one Role.

:::note[Two approved Policies]
Only a draft can release a Capability, and a new
version of an approved Policy takes over all its Capabilities.
:::

## Sign an approval

Sign the approval yourself. If another person signs with their own passkey, nothing changes and the approval cannot be used again.

1. Open the approval link, and sign with your passkey within 15 minutes.
2. Ask Claude to check the approval.

If another person signed, ask for a new approval. The audit trail gets a `failed` row with the reason `signer_not_bound_actor`. A
signature that does not verify leaves no row.

If the signing was interrupted, check again more than five minutes after the approval expired. The check then looks for the change
in the graph, and records it as applied or as failed with the reason `interrupted_no_effect`.

Each change is written to the [audit trail](../../operate/audit-log/) before the graph changes. If the audit trail cannot be
written, the graph does not change. An `applied` row followed by a `failed` row for the same approval means that nothing changed.

## Release a Capability from a Policy

Ask Claude to release the Capability from its Policy, and sign the approval. The tool is `release-capability-governance`. It changes
no Policy, Standard or Control.

| Status of the Policy | What happens |
| --- | --- |
| `draft` | The Capability is released |
| `proposed` | Refused. The owner of the Policy can first [return it to draft](../policies/#get-a-policy-approved). |
| `approved` or `deprecated` | Refused |

## Undo a merge

1. Tell Claude the id of the node that was deleted. The tool is `unmerge-entities`.
2. Check the preview. It shows what moves back. What the survivor got after the merge stays there, and the preview lists it. For a
   Role, it gives the number of such Obligations.
3. Confirm, and [sign the approval](#sign-an-approval).

The node returns with its old id. The undo is refused if the survivor has changed in a way that conflicts: it was merged itself, its
Policy changed, or a linked node is gone. A merge of Roles also cannot be undone while a later merge depends on it. The message names
the audit event of that merge, so undo that one first.

## Check automatic replacements

When an ingestion finds a Capability that is very similar to an existing one, it uses the existing one without asking. Ask Claude for
these decisions:

```text
List the capabilities that were resolved automatically.
```

Each entry shows the replaced Capability, the existing one that is used instead and its Policy, their similarity, the instruments
where the replaced one occurs, and how many Obligations rely on it. Those Obligations count as covered by the Policy of the existing
Capability, so check that the two really mean the same.

If they do not, split them:

1. Ask Claude to split the Capability. The tool is `split-capability`.
2. Check the preview. It lists what moves to the split Capability and what stays.
3. If the existing Capability has a Policy, accept that the split Capability starts without one. Its Obligations then show as a gap.
4. Confirm, and [sign the approval](#sign-an-approval).

Later ingestions keep the split. If the split was a mistake, [merge the two](#merge-two-nodes).

## Query the graph directly

A deleted node never appears in a `run-cypher` query. The marker that replaces it does:

| Marker | Properties |
| --- | --- |
| `MergedCapability`, `MergedObligation`, `MergedRole` | `id` of the deleted node, `merged_into` |
| `ResolvedCapability` | `id` of the replaced Capability, `resolves_to` |
