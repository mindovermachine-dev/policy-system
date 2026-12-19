"""A merge deletes every other `PendingReview` that names the node it absorbs.

Once a Capability or Role is absorbed, any review naming it on either side names a node that no
longer exists: no listing shows it and no tool can resolve it. The merge group therefore deletes
those reviews too, in the same all-or-nothing group, and the merge's audit row lists their ids.
A review naming neither the absorbed node nor the merged pair is left alone.

Over a `CleanupRig` (real reader, planner, executors and gateway rig; only the stores and the audit
trail are doubles).
"""

from __future__ import annotations

import copy
from dataclasses import replace
from typing import TYPE_CHECKING, cast

import pytest

from graph_cleanup._fakes import ABSORBED, ROLE_ABSORBED, ROLE_SURVIVOR, SURVIVOR, FakeApprovalStore
from graph_cleanup._merge_runs import (
    CONFIG,
    OFFICER,
    capability_row,
    role_row,
    roles,
    run_capability_merge,
    run_role_merge,
)
from graph_cleanup._near_miss_batch_worlds import (
    seed_capability_pair_with_review,
    seed_role_pair_with_review,
)
from ps_service.graph_cleanup.audit_actions import CapabilityMergeDetails, RoleMergeDetails
from ps_service.graph_cleanup.near_miss_batch import create_near_miss_merge_batch
from ps_service.graph_cleanup.near_miss_batch_execution import execute_near_miss_batch
from ps_service.graph_gateway.errors import GraphWriteRejectedError
from ps_service.graph_gateway.models import DeleteNode
from ps_service.logging import configure

if TYPE_CHECKING:
    from graph_cleanup._gateway_fakes import CleanupRig
    from ps_service.passkey_signing.models import PendingApprovalRow

_RESOLVED = "review_resolved"
_ABSORBED_AS_INCOMING = "review_absorbed_incoming"
_ABSORBED_AS_EXISTING = "review_absorbed_existing"
_UNRELATED = "review_unrelated"
_SURVIVOR_ONLY = "review_survivor_only"


@pytest.fixture(autouse=True)
def logging_configured() -> None:
    configure()


def _with_review(row: PendingApprovalRow, review_id: str) -> PendingApprovalRow:
    return replace(row, normalized_args={**row.normalized_args, "review_id": review_id})


def _reviews(rig: CleanupRig) -> dict[str, dict[str, object]]:
    return {
        node_id: dict(props)
        for (label, node_id), props in rig.graph.nodes.items()
        if label == "PendingReview"
    }


def _capability_world(rig: CleanupRig) -> None:
    """The merge pair, its review, two more reviews naming the absorbed side, two that do not."""
    rig.seed_capability_merge_world()
    for other in ("cap_x", "cap_y", "cap_z"):
        rig.seed_capability(other, name=other, status="active")
    rig.seed_near_miss_review(_RESOLVED, incoming_id=ABSORBED, existing_id=SURVIVOR)
    rig.seed_near_miss_review(_ABSORBED_AS_INCOMING, incoming_id=ABSORBED, existing_id="cap_x")
    rig.seed_near_miss_review(_ABSORBED_AS_EXISTING, incoming_id="cap_y", existing_id=ABSORBED)
    rig.seed_near_miss_review(_UNRELATED, incoming_id="cap_y", existing_id="cap_z")
    rig.seed_near_miss_review(_SURVIVOR_ONLY, incoming_id="cap_z", existing_id=SURVIVOR)


def _role_world(rig: CleanupRig) -> None:
    rig.seed_role_merge_world()
    for other in ("role_x", "role_y"):
        rig.seed_role(other, name=other)
    rig.seed_near_miss_review(
        _RESOLVED, incoming_id=ROLE_ABSORBED, existing_id=ROLE_SURVIVOR, kind="Role"
    )
    rig.seed_near_miss_review(
        _ABSORBED_AS_INCOMING, incoming_id=ROLE_ABSORBED, existing_id="role_x", kind="Role"
    )
    rig.seed_near_miss_review(
        _ABSORBED_AS_EXISTING, incoming_id="role_y", existing_id=ROLE_ABSORBED, kind="Role"
    )
    rig.seed_near_miss_review(_UNRELATED, incoming_id="role_x", existing_id="role_y", kind="Role")
    rig.seed_near_miss_review(
        _SURVIVOR_ONLY, incoming_id="role_x", existing_id=ROLE_SURVIVOR, kind="Role"
    )


# -- a Capability merge ----------------------------------------------------


def test_a_capability_merge_leaves_no_review_naming_the_absorbed_capability(
    cleanup_rig: CleanupRig,
) -> None:
    rig = cleanup_rig
    _capability_world(rig)

    outcome = run_capability_merge(rig, row=_with_review(capability_row(rig), _RESOLVED))

    assert outcome["merged"] is True
    assert not [
        review_id
        for review_id, review in _reviews(rig).items()
        if ABSORBED in (review["incoming_id"], review["nearest_existing_id"])
    ]


def test_a_capability_merge_leaves_reviews_naming_neither_the_absorbed_side_nor_the_pair_unchanged(
    cleanup_rig: CleanupRig,
) -> None:
    rig = cleanup_rig
    _capability_world(rig)
    kept = {rid: _reviews(rig)[rid] for rid in (_UNRELATED, _SURVIVOR_ONLY)}

    run_capability_merge(rig, row=_with_review(capability_row(rig), _RESOLVED))

    assert _reviews(rig) == kept


def test_the_capability_merge_deletes_every_review_in_its_one_group(
    cleanup_rig: CleanupRig,
) -> None:
    rig = cleanup_rig
    _capability_world(rig)

    run_capability_merge(rig, row=_with_review(capability_row(rig), _RESOLVED))

    assert len(rig.cleanup_groups()) == 1
    [group] = rig.hooked.groups
    deleted = [
        p.id for p in group.primitives if isinstance(p, DeleteNode) and p.label == "PendingReview"
    ]
    assert deleted == [_RESOLVED, _ABSORBED_AS_EXISTING, _ABSORBED_AS_INCOMING]


# -- the audit row lists the deleted reviews ------------------------------------------


def test_the_capability_merge_audit_row_lists_every_review_it_deleted_besides_the_resolved_one(
    cleanup_rig: CleanupRig,
) -> None:
    rig = cleanup_rig
    _capability_world(rig)

    run_capability_merge(rig, row=_with_review(capability_row(rig), _RESOLVED))

    [applied] = rig.audit.rows
    details = CapabilityMergeDetails.model_validate(applied.details)
    assert details.review_id == _RESOLVED
    assert details.stale_review_ids == (_ABSORBED_AS_EXISTING, _ABSORBED_AS_INCOMING)


def test_a_merge_with_no_other_review_lists_none(cleanup_rig: CleanupRig) -> None:
    rig = cleanup_rig
    rig.seed_capability_merge_world()
    rig.seed_near_miss_review(_RESOLVED, incoming_id=ABSORBED, existing_id=SURVIVOR)

    run_capability_merge(rig, row=_with_review(capability_row(rig), _RESOLVED))

    assert rig.audit.rows[0].details["stale_review_ids"] == []


# -- a Role merge -----------------------------------------------


def test_a_role_merge_leaves_no_role_review_naming_the_absorbed_role_and_keeps_the_others(
    cleanup_rig: CleanupRig,
) -> None:
    rig = cleanup_rig
    _role_world(rig)
    kept = {rid: _reviews(rig)[rid] for rid in (_UNRELATED, _SURVIVOR_ONLY)}

    outcome = run_role_merge(rig, row=role_row(rig, review_id=_RESOLVED))

    assert outcome["merged"] is True
    assert _reviews(rig) == kept


def test_the_role_merge_audit_row_lists_every_review_it_deleted_besides_the_resolved_one(
    cleanup_rig: CleanupRig,
) -> None:
    rig = cleanup_rig
    _role_world(rig)

    run_role_merge(rig, row=role_row(rig, review_id=_RESOLVED))

    [applied] = rig.audit.rows
    details = RoleMergeDetails.model_validate(applied.details)
    assert details.review_id == _RESOLVED
    assert details.stale_review_ids == (_ABSORBED_AS_EXISTING, _ABSORBED_AS_INCOMING)


# -- all or nothing -------------------------------------------------------------------


def test_a_refused_merge_group_leaves_the_absorbed_node_its_edges_and_every_review_unchanged(
    cleanup_rig: CleanupRig,
) -> None:
    rig = cleanup_rig
    _capability_world(rig)
    row = _with_review(capability_row(rig), _RESOLVED)
    before = copy.deepcopy(dict(rig.graph.nodes)), set(rig.graph.edges)

    def _refuse() -> None:
        message = "the group was refused"
        raise GraphWriteRejectedError(message)

    rig.hooked.before_submit(_refuse)

    outcome = run_capability_merge(rig, row=row)

    assert "error" in outcome
    assert (copy.deepcopy(dict(rig.graph.nodes)), set(rig.graph.edges)) == before


def test_a_review_naming_the_absorbed_side_that_appears_after_the_plan_makes_the_write_stale(
    cleanup_rig: CleanupRig,
) -> None:
    rig = cleanup_rig
    _capability_world(rig)
    row = _with_review(capability_row(rig), _RESOLVED)
    rig.read.flip_before(
        "MATCH (r:PendingReview {kind: $kind})",
        2,
        lambda: rig.seed_near_miss_review("review_late", incoming_id=ABSORBED, existing_id="cap_z"),
    )

    outcome = run_capability_merge(rig, row=row)

    assert "error" in outcome
    assert ("Capability", ABSORBED) in rig.graph.nodes
    assert set(_reviews(rig)) == {
        _RESOLVED,
        _ABSORBED_AS_INCOMING,
        _ABSORBED_AS_EXISTING,
        _UNRELATED,
        _SURVIVOR_ONLY,
        "review_late",
    }
    assert rig.audit.rows[-1].details["reason_code"] == "graph_guard_missed"


# -- after a batch merge the graph holds only reviews a reviewer can act on -----------


def _live_reviews(rig: CleanupRig) -> set[str]:
    """The reviews `list-near-misses` returns: both sides exist as a node of the review's kind."""
    return {
        review_id
        for review_id, review in _reviews(rig).items()
        if all(
            (cast("str", review["kind"]), cast("str", review[side])) in rig.graph.nodes
            for side in ("incoming_id", "nearest_existing_id")
        )
    }


def _signed_batch(rig: CleanupRig, review_ids: list[str]) -> PendingApprovalRow:
    store = FakeApprovalStore()
    approval = create_near_miss_merge_batch(
        rig.read,
        review_ids=review_ids,
        acknowledged_review_ids=[],
        actor=OFFICER,
        base_url="https://ps.example.com",
        store=store,
    )
    assert store.mark_signed(approval.pending_approval_id)
    row = store.get_by_id(approval.pending_approval_id)
    assert row is not None
    return row


def test_after_a_batch_merge_every_pending_review_in_the_graph_is_one_the_listing_shows(
    cleanup_rig: CleanupRig,
) -> None:
    rig = cleanup_rig
    capability = seed_capability_pair_with_review(rig, 1)
    role = seed_role_pair_with_review(rig, 2)
    rig.seed_capability("cap_other", name="Other", status="active")
    rig.seed_near_miss_review(
        "review_cap_extra", incoming_id=capability.absorbed_id, existing_id="cap_other"
    )
    rig.seed_role("role_other", name="Other")
    rig.seed_near_miss_review(
        "review_role_extra", incoming_id="role_other", existing_id=role.absorbed_id, kind="Role"
    )
    rig.seed_near_miss_review(
        "review_live", incoming_id="cap_other", existing_id=capability.survivor_id
    )

    execute_near_miss_batch(
        _signed_batch(rig, [capability.review_id, role.review_id]),
        CONFIG,
        rig.dependencies(roles()),
    )

    assert set(_reviews(rig)) == _live_reviews(rig) == {"review_live"}
