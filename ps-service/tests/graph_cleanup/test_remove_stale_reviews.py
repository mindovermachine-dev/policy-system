"""The one-off removal of near-miss reviews that name a node no longer in the graph.

Over a `CleanupRig` (real reader and gateway rig; the system audit recorder is a recording double
whose ids the rig's log accepts). A review is stale when its incoming or existing side does not
exist as a node of the review's own kind; each stale review is deleted through the gateway after
its own audit row, and a second run does nothing.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

import pytest

from graph_cleanup._merge_runs import CONFIG, roles
from ps_service.api.errors import GraphWriteUnavailableError
from ps_service.api.graph_write_access import GRAPH_WRITE_UNAVAILABLE_MESSAGE
from ps_service.graph_cleanup.audit_actions import StaleNearMissRemovedDetails
from ps_service.graph_cleanup.dependencies import GraphCleanupDependencies
from ps_service.graph_cleanup.errors import GraphCleanupPersistenceError
from ps_service.graph_cleanup.graph_submission import graph_write_target
from ps_service.graph_cleanup.stale_reviews import (
    read_stale_reviews,
    remove_stale_reviews,
    remove_stale_reviews_in_configured_graph,
)
from ps_service.graph_gateway.errors import GraphWriteRejectedError
from ps_service.logging import configure

if TYPE_CHECKING:
    from collections.abc import Mapping

    from graph_cleanup._gateway_fakes import CleanupRig
    from ps_service.config import ServiceConfig
    from ps_service.graph_cleanup.graph_submission import CleanupSubmitter


@pytest.fixture(autouse=True)
def logging_configured() -> None:
    configure()


class _Recorder:
    """A system audit recorder: keeps each row and registers its id with the rig's log."""

    def __init__(self, rig: CleanupRig) -> None:
        self._rig = rig
        self.rows: list[dict[str, object]] = []

    def __call__(
        self, *, action: str, resource_type: str, resource_id: str, details: Mapping[str, object]
    ) -> str:
        event_id = str(uuid.uuid4())
        self._rig.store.audit_rows.add(event_id)
        self.rows.append(
            {
                "id": event_id,
                "action": action,
                "resource_type": resource_type,
                "resource_id": resource_id,
                "details": dict(details),
            }
        )
        return event_id


def _world(rig: CleanupRig) -> None:
    """Two live reviews and three stale ones, one for each missing side."""
    for capability_id in ("cap_a", "cap_b", "cap_c"):
        rig.seed_capability(capability_id, name=capability_id, status="active")
    rig.seed_role("role_a", name="role a")
    rig.seed_role("role_b", name="role b")
    rig.seed_endpoint("MergedCapability", "cap_gone", merged_into="cap_a")
    rig.seed_near_miss_review("review_live_cap", incoming_id="cap_a", existing_id="cap_b")
    rig.seed_near_miss_review(
        "review_live_role", incoming_id="role_a", existing_id="role_b", kind="Role"
    )
    rig.seed_near_miss_review("review_no_incoming", incoming_id="cap_gone", existing_id="cap_c")
    rig.seed_near_miss_review("review_no_existing", incoming_id="cap_b", existing_id="cap_gone")
    # A Role review naming Capabilities: neither side is a live node of the review's kind.
    rig.seed_near_miss_review(
        "review_no_side", incoming_id="cap_a", existing_id="cap_b", kind="Role"
    )


def _reviews(rig: CleanupRig) -> set[str]:
    return {node_id for (label, node_id) in rig.graph.nodes if label == "PendingReview"}


def _remove(rig: CleanupRig, recorder: _Recorder) -> tuple[str, ...]:
    return remove_stale_reviews(
        rig.read, graph_write_target(rig.dependencies(roles()), CONFIG), recorder
    )


def test_every_stale_review_is_deleted_and_every_live_review_is_kept(
    cleanup_rig: CleanupRig,
) -> None:
    rig = cleanup_rig
    _world(rig)

    removed = _remove(rig, _Recorder(rig))

    assert removed == ("review_no_existing", "review_no_incoming", "review_no_side")
    assert _reviews(rig) == {"review_live_cap", "review_live_role"}


def test_the_read_names_the_side_that_is_gone(cleanup_rig: CleanupRig) -> None:
    rig = cleanup_rig
    _world(rig)

    sides = {r.review_id: (r.kind, r.missing_side) for r in read_stale_reviews(rig.read)}

    assert sides == {
        "review_no_existing": ("Capability", "existing"),
        "review_no_incoming": ("Capability", "incoming"),
        "review_no_side": ("Role", "both"),
    }


def test_each_deletion_is_its_own_gateway_group_linked_to_its_own_audit_row(
    cleanup_rig: CleanupRig,
) -> None:
    rig = cleanup_rig
    _world(rig)
    recorder = _Recorder(rig)

    _remove(rig, recorder)

    assert [row["resource_id"] for row in recorder.rows] == [
        "review_no_existing",
        "review_no_incoming",
        "review_no_side",
    ]
    for row in recorder.rows:
        assert row["action"] == "near_miss.stale_removed"
        assert row["resource_type"] == "near_miss_review"
        StaleNearMissRemovedDetails.model_validate(row["details"])
    assert recorder.rows[0]["details"] == {
        "review_id": "review_no_existing",
        "kind": "Capability",
        "missing_side": "existing",
    }
    groups = rig.cleanup_groups()
    assert len(groups) == 3
    assert [rig.store.links[g.group_id] for g in groups] == [row["id"] for row in recorder.rows]


def test_a_second_run_deletes_nothing_and_writes_no_audit_row(cleanup_rig: CleanupRig) -> None:
    rig = cleanup_rig
    _world(rig)
    _remove(rig, _Recorder(rig))
    groups_after_first = len(rig.logged_groups)
    second = _Recorder(rig)

    removed = _remove(rig, second)

    assert removed == ()
    assert second.rows == []
    assert len(rig.logged_groups) == groups_after_first


def test_without_a_graph_write_gateway_the_removal_is_rejected_and_nothing_is_deleted(
    cleanup_rig: CleanupRig,
) -> None:
    rig = cleanup_rig
    _world(rig)
    before = _reviews(rig)
    recorder = _Recorder(rig)

    def _no_gateway(_config: ServiceConfig) -> CleanupSubmitter:
        raise GraphWriteUnavailableError(GRAPH_WRITE_UNAVAILABLE_MESSAGE)

    dependencies = GraphCleanupDependencies(
        open_single_tenant_graph=lambda _config: rig.read, graph_write_gateway=_no_gateway
    )

    with pytest.raises(GraphCleanupPersistenceError):
        remove_stale_reviews_in_configured_graph(CONFIG, dependencies, recorder)

    assert _reviews(rig) == before
    assert recorder.rows == []
    assert rig.logged_groups == []


def test_a_refused_group_stops_the_run_and_keeps_the_reviews_not_yet_deleted(
    cleanup_rig: CleanupRig,
) -> None:
    rig = cleanup_rig
    _world(rig)

    def _refuse() -> None:
        message = "refused"
        raise GraphWriteRejectedError(message)

    rig.hooked.before_submit(_refuse)
    dependencies = rig.dependencies(roles())
    hooked = GraphCleanupDependencies(
        open_single_tenant_graph=dependencies.open_single_tenant_graph,
        graph_write_gateway=lambda _config: rig.hooked,  # pyright: ignore[reportArgumentType]
    )

    with pytest.raises(GraphCleanupPersistenceError):
        remove_stale_reviews_in_configured_graph(CONFIG, hooked, _Recorder(rig))

    assert {"review_no_existing", "review_no_incoming", "review_no_side"} <= _reviews(rig)
