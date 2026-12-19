"""Typed `details` for the graph-cleanup audit actions.

Registers each model with `ps_service.audit.models.register_audit_action` at import time
(the idiom `ps_service.authz.audit_actions` and `ps_service.policy_lifecycle.audit_actions`
use). The emitting module imports this one, so registration precedes any record.

`capability.merge` records both ids, policy case, acknowledgment, approval id and a
before/after `GraphSnapshot` sufficient to reverse the merge. `obligation.merge` carries the
same audit contract minus the policy case and acknowledgment, which do not apply to an
Obligation; its `before` snapshot holds the deleted node in full with all of its edges.
An `outcome='failed'` row uses the same model with `before`/`after` optional and `reason_code`
set. An `applied` row followed by a `failed` row for the same `approval_id` means no edit
occurred. `capability.split` records the split of an automatically resolved Capability out of its
terminal Capability, with the edges it moved and the before/after snapshots.
"""

from __future__ import annotations

from typing import Literal

from ps_service.audit.models import (
    AuditDetails,
    register_audit_action,
    register_audit_resource_type,
)
from ps_service.graph_cleanup.models import (  # noqa: TC001 -- pydantic resolves the field annotations at runtime
    EdgeRecord,
    GraphSnapshot,
    MergeCase,
)

__all__ = [
    "CAPABILITY_MERGE_ACTION",
    "CAPABILITY_RELEASE_GOVERNANCE_ACTION",
    "CAPABILITY_SPLIT_ACTION",
    "CAPABILITY_UNMERGE_ACTION",
    "OBLIGATION_MERGE_ACTION",
    "OBLIGATION_UNMERGE_ACTION",
    "ROLE_MERGE_ACTION",
    "ROLE_UNMERGE_ACTION",
    "STALE_NEAR_MISS_REMOVED_ACTION",
    "CapabilityMergeDetails",
    "CapabilityMergeFailedReason",
    "CapabilityReleaseGovernanceDetails",
    "CapabilitySplitDetails",
    "CapabilityUnmergeDetails",
    "CleanupFailedReason",
    "ObligationMergeDetails",
    "ObligationUnmergeDetails",
    "RoleMergeDetails",
    "RoleUnmergeDetails",
    "StaleNearMissRemovedDetails",
]

CAPABILITY_MERGE_ACTION = "capability.merge"
OBLIGATION_MERGE_ACTION = "obligation.merge"
CAPABILITY_RELEASE_GOVERNANCE_ACTION = "capability.release_governance"
CAPABILITY_UNMERGE_ACTION = "capability.unmerge"
OBLIGATION_UNMERGE_ACTION = "obligation.unmerge"
ROLE_MERGE_ACTION = "role.merge"
ROLE_UNMERGE_ACTION = "role.unmerge"
CAPABILITY_SPLIT_ACTION = "capability.split"


type CleanupFailedReason = Literal[
    "graph_guard_missed",
    "graph_write_failed",
    "interrupted_no_effect",
    "actor_not_authorised",
    "state_digest_mismatch",
    "revalidation_rejected",
    "acknowledgment_missing",
    "review_missing_or_changed",
    "graph_unavailable",
    "signer_not_bound_actor",
]
"""Why a cleanup edit did not happen, shared by every cleanup action's `failed` rows."""

type CapabilityMergeFailedReason = CleanupFailedReason


class CapabilityMergeDetails(AuditDetails):
    """`capability.merge`: one Compliance Officer capability merge (delete with marker).

    `outcome='applied'`: `reason_code` is absent and `before`/`after` are present.
    `outcome='failed'`: `reason_code` names why the edit did not happen (or, for
    `interrupted_no_effect`, that the reconciler found no effect of an approved merge). A
    refusal before the plan exists (`actor_not_authorised`, `state_digest_mismatch`,
    `revalidation_rejected`, `acknowledgment_missing`, `review_missing_or_changed`) carries no
    snapshots and no governing-Policy fields.
    """

    survivor_id: str
    absorbed_id: str
    policy_case: MergeCase
    acknowledged: bool
    approval_id: str
    before: GraphSnapshot | None = None
    after: GraphSnapshot | None = None
    reason_code: CapabilityMergeFailedReason | None = None
    # Id of the near-miss `PendingReview` this merge resolves; None for a plain cleanup merge.
    review_id: str | None = None
    # Ids of the other `PendingReview`s naming the absorbed Capability, deleted by the same group
    # because the merge leaves them naming a node that no longer exists; empty when none.
    stale_review_ids: tuple[str, ...] = ()
    # Case 2: the governing policy's status at execution and the ids of every Capability
    # it governed before and after the merge. Absent for case 1 and for an orphan `failed` row.
    policy_id: str | None = None
    policy_status: str | None = None
    governed_set_before: tuple[str, ...] | None = None
    governed_set_after: tuple[str, ...] | None = None


register_audit_action(CAPABILITY_MERGE_ACTION, CapabilityMergeDetails)
register_audit_resource_type("capability")


class ObligationMergeDetails(AuditDetails):
    """`obligation.merge`: one Compliance Officer obligation merge (delete with snapshot).

    `outcome='applied'`: `reason_code` is absent and `before`/`after` are present;
    `before` holds the absorbed Obligation in full and every edge it had.
    `outcome='failed'`: `reason_code` names why the edit did not happen.
    """

    survivor_id: str
    absorbed_id: str
    role_id: str
    approval_id: str
    before: GraphSnapshot | None = None
    after: GraphSnapshot | None = None
    reason_code: CleanupFailedReason | None = None


register_audit_action(OBLIGATION_MERGE_ACTION, ObligationMergeDetails)
register_audit_resource_type("obligation")


class CapabilityReleaseGovernanceDetails(AuditDetails):
    """`capability.release_governance`: one Compliance Officer release of a draft policy edge.

    `outcome='applied'`: `before` holds the `GOVERNED_BY` edge, `after` does not, and
    `governed_set_before/after` list every Capability the draft policy governed. `outcome='failed'`:
    `reason_code` names why the edit did not happen and the snapshots are optional.
    """

    capability_id: str
    policy_id: str
    policy_status: str
    approval_id: str
    before: GraphSnapshot | None = None
    after: GraphSnapshot | None = None
    governed_set_before: tuple[str, ...] | None = None
    governed_set_after: tuple[str, ...] | None = None
    reason_code: CleanupFailedReason | None = None


register_audit_action(CAPABILITY_RELEASE_GOVERNANCE_ACTION, CapabilityReleaseGovernanceDetails)


class CapabilityUnmergeDetails(AuditDetails):
    """`capability.unmerge`: one Compliance Officer reversal of a capability merge.

    `outcome='applied'`: `before` is the marker and survivor state, `after` the restored
    state; `restored_edges` are exactly the edges put back on the absorbed node and
    `survivor_added_edges` those the survivor gained since the merge, which stay in place.
    `reverses_approval_id` is the approval of the merge being reversed and `policy_case` that
    merge's case. `outcome='failed'`: `reason_code` names why the edit did not happen.
    """

    survivor_id: str
    absorbed_id: str
    approval_id: str
    reverses_approval_id: str
    policy_case: MergeCase | None = None
    before: GraphSnapshot | None = None
    after: GraphSnapshot | None = None
    restored_edges: tuple[EdgeRecord, ...] | None = None
    survivor_added_edges: tuple[EdgeRecord, ...] | None = None
    reason_code: CleanupFailedReason | None = None


register_audit_action(CAPABILITY_UNMERGE_ACTION, CapabilityUnmergeDetails)


class ObligationUnmergeDetails(AuditDetails):
    """`obligation.unmerge`: one Compliance Officer reversal of an obligation merge.

    `outcome='applied'`: `before` is the marker and survivor state, `after` the recreated
    Obligation with its edges; `restored_edges` are exactly the edges put back on it.
    `survivor_added_edges` are edges the survivor gained since the merge and
    `survivor_edges_possibly_from_merge` those it may have received from the absorbed node:
    both stay on the survivor. `reverses_approval_id` is the approval of the merge being
    reversed. `outcome='failed'`: `reason_code` names why the edit did not happen.
    """

    survivor_id: str
    absorbed_id: str
    role_id: str
    approval_id: str
    reverses_approval_id: str
    before: GraphSnapshot | None = None
    after: GraphSnapshot | None = None
    restored_edges: tuple[EdgeRecord, ...] | None = None
    survivor_added_edges: tuple[EdgeRecord, ...] | None = None
    survivor_edges_possibly_from_merge: tuple[EdgeRecord, ...] | None = None
    reason_code: CleanupFailedReason | None = None


register_audit_action(OBLIGATION_UNMERGE_ACTION, ObligationUnmergeDetails)


class RoleMergeDetails(AuditDetails):
    """`role.merge`: one Compliance Officer role merge (delete with marker).

    `outcome='applied'`: `reason_code` is absent; `before` holds both Roles in full with their
    `DEFINES` edges and the absorbed Role's `HAS` edges, `after` the survivor with the moved
    `HAS` edges and the `MergedRole` marker. `defines_source_ref` is the absorbed Role's `DEFINES`
    `source_ref` (a snapshot edge has no properties), `moved_obligation_ids` the Obligations the
    merge moved and `survivor_has_count_after_merge` how many Obligations the survivor bore once
    merged. `review_id` is the Role `PendingReview` the merge resolved. `outcome='failed'`:
    `reason_code` names why the edit did not happen; a refusal before the plan exists carries
    none of the plan fields.
    """

    survivor_id: str
    absorbed_id: str
    approval_id: str
    instrument_id: str
    defines_source_ref: str | None = None
    moved_obligation_ids: tuple[str, ...] | None = None
    survivor_has_count_after_merge: int | None = None
    before: GraphSnapshot | None = None
    after: GraphSnapshot | None = None
    reason_code: CleanupFailedReason | None = None
    # Id of the near-miss `PendingReview` this merge resolves; None for a plain cleanup merge.
    review_id: str | None = None
    # Ids of the other Role `PendingReview`s naming the absorbed Role, deleted by the same group
    # because the merge leaves them naming a node that no longer exists; empty when none.
    stale_review_ids: tuple[str, ...] = ()


register_audit_action(ROLE_MERGE_ACTION, RoleMergeDetails)
register_audit_resource_type("role")


class RoleUnmergeDetails(AuditDetails):
    """`role.unmerge`: one Compliance Officer reversal of a Role merge.

    `outcome='applied'`: `before` is the survivor and the `MergedRole` marker with the `HAS` edges
    the survivor bears for the moved Obligations, `after` the survivor and the recreated Role with
    its `DEFINES` edge and its `HAS` edges. `restored_obligation_ids` are exactly the Obligations
    that went back to the recreated Role; `survivor_obligations_added_since_merge` is how many
    Obligations the survivor gained after the merge, which stay on it. `reverses_approval_id` is the
    approval of the merge being reversed. `outcome='failed'`: `reason_code` names why the edit did
    not happen; a refusal before the plan exists carries none of the plan fields.
    """

    survivor_id: str
    absorbed_id: str
    approval_id: str
    reverses_approval_id: str
    instrument_id: str | None = None
    before: GraphSnapshot | None = None
    after: GraphSnapshot | None = None
    restored_obligation_ids: tuple[str, ...] | None = None
    survivor_obligations_added_since_merge: int | None = None
    reason_code: CleanupFailedReason | None = None


register_audit_action(ROLE_UNMERGE_ACTION, RoleUnmergeDetails)


class CapabilitySplitDetails(AuditDetails):
    """`capability.split`: one Compliance Officer split of an automatically resolved Capability.

    The resource is X, the `ResolvedCapability` id the split mints as its own Capability; `a_id`
    is the terminal Capability X resolved to. `outcome='applied'`: `before` holds A, the marker
    and every edge into A, `after` holds A and the minted X with their edges; `moved_edges` are
    the edges into A that move to X, `shared_edges` the edges into A that stay and are also
    created on X, and `added_edges` the edges created on X whose source had no edge into A (all
    as `EdgeRecord`s, the first two as they were on A). `policy_id` / `policy_status` name the
    Policy governing A, which keeps it; X starts ungoverned. `acknowledged` is the signed
    governance acknowledgment. `outcome='failed'`: `reason_code` names why the edit did not
    happen; a refusal before the plan exists carries none of the plan fields.
    """

    x_id: str
    a_id: str
    approval_id: str
    acknowledged: bool
    marker_resolves_to: str | None = None
    policy_id: str | None = None
    policy_status: str | None = None
    source_baseline: str | None = None
    moved_edges: tuple[EdgeRecord, ...] | None = None
    shared_edges: tuple[EdgeRecord, ...] | None = None
    added_edges: tuple[EdgeRecord, ...] | None = None
    before: GraphSnapshot | None = None
    after: GraphSnapshot | None = None
    reason_code: CleanupFailedReason | None = None


register_audit_action(CAPABILITY_SPLIT_ACTION, CapabilitySplitDetails)


STALE_NEAR_MISS_REMOVED_ACTION = "near_miss.stale_removed"
STALE_NEAR_MISS_RESOURCE_TYPE = "near_miss_review"
"""The resource type of `near_miss.resolve` rows too: the resource id is the review id."""


class StaleNearMissRemovedDetails(AuditDetails):
    """`near_miss.stale_removed`: one review deleted because a side it names no longer exists.

    Written by the system actor with outcome `applied` before the review is deleted.

    Attributes:
        review_id: Id of the deleted `PendingReview`.
        kind: The review's kind, the label both its sides must carry to be live.
        missing_side: Which side does not exist as a node of that kind.
    """

    review_id: str
    kind: str
    missing_side: Literal["incoming", "existing", "both"]


register_audit_action(STALE_NEAR_MISS_REMOVED_ACTION, StaleNearMissRemovedDetails)
register_audit_resource_type(STALE_NEAR_MISS_RESOURCE_TYPE)
