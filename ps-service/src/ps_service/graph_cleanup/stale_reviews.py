"""Remove the near-miss reviews that name a node which no longer exists.

A merge used to delete only the review it resolved, so a graph can still hold reviews whose
incoming or existing side an earlier merge absorbed. `list-near-misses` hides such a review and
`resolve-near-miss` and `merge-near-misses` refuse it, so no tool can clear it, while a direct
read of `PendingReview` nodes still counts it as open work.

`remove_stale_reviews` finds every review with a side that does not exist as a live node of the
review's own kind (the predicate the listing applies) and deletes each through the graph write
gateway, one group per review, after recording one `near_miss.stale_removed` audit row naming the
review, its kind and the side that is gone. The service runs it once the startup replay has
ended. It is idempotent: a graph with no stale review costs one read, writes no audit row and
submits nothing.

A deleted review is not re-pointed at a survivor: the next ingest or restore raises a fresh
review if the pair still qualifies.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, cast

from pydantic import BaseModel, ConfigDict

from ps_service.graph_cleanup.audit_actions import (
    STALE_NEAR_MISS_REMOVED_ACTION,
    STALE_NEAR_MISS_RESOURCE_TYPE,
    StaleNearMissRemovedDetails,
)
from ps_service.graph_cleanup.graph_reader import query_rows
from ps_service.graph_cleanup.graph_submission import (
    graph_write_target,
    require_caught_up,
    submit_cleanup_group,
)
from ps_service.graph_gateway.models import DeleteNode
from ps_service.logging import emit_log_entry

if TYPE_CHECKING:
    from ps_service.company_merge.falkordb_client import GraphHandle
    from ps_service.config import ServiceConfig
    from ps_service.graph_cleanup.dependencies import GraphCleanupDependencies
    from ps_service.graph_cleanup.graph_submission import GraphWriteTarget
    from ps_service.graph_gateway.system_audit import SystemAuditRecorder

__all__ = [
    "StaleReview",
    "read_stale_reviews",
    "remove_stale_reviews",
    "remove_stale_reviews_in_configured_graph",
]

_COMPONENT = "graph_cleanup"
_STALE_MESSAGE = "the graph changed while stale reviews were removed; nothing more was written"

# The predicate of `company_merge.pending_review`'s listing, inverted: a side is live when a node
# with its id carries the review's own kind as a label. One statement spans every kind, so the
# label is tested with `r.kind IN labels(..)` rather than a static `:{kind}`.
_STALE_REVIEWS_QUERY = (
    "MATCH (r:PendingReview) "
    "OPTIONAL MATCH (a) WHERE a.id = r.incoming_id AND r.kind IN labels(a) "
    "OPTIONAL MATCH (b) WHERE b.id = r.nearest_existing_id AND r.kind IN labels(b) "
    "WITH r, count(a) AS incoming_live, count(b) AS existing_live "
    "WHERE incoming_live = 0 OR existing_live = 0 "
    "RETURN r.id, r.kind, incoming_live > 0, existing_live > 0 ORDER BY r.id"
)


class StaleReview(BaseModel):
    """A review with at least one side that does not exist as a live node of its kind.

    Attributes:
        review_id: Id of the review.
        kind: The review's kind.
        missing_side: Which side is gone.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    review_id: str
    kind: str
    missing_side: Literal["incoming", "existing", "both"]


def _missing_side(
    incoming_live: object, existing_live: object
) -> Literal["incoming", "existing", "both"]:
    if not incoming_live and not existing_live:
        return "both"
    return "existing" if incoming_live else "incoming"


def read_stale_reviews(graph: GraphHandle) -> tuple[StaleReview, ...]:
    """Read every `PendingReview` that names a node no longer live under the review's kind.

    Args:
        graph: Handle for the policy graph.

    Returns:
        The stale reviews, sorted by id; empty when every review names two live nodes.

    Raises:
        GraphCleanupPersistenceError: the graph database could not be read.
    """
    return tuple(
        StaleReview(
            review_id=cast("str", row[0]),
            kind=str(row[1]),
            missing_side=_missing_side(row[2], row[3]),
        )
        for row in query_rows(graph, _STALE_REVIEWS_QUERY, {})
    )


def remove_stale_reviews(
    graph: GraphHandle, target: GraphWriteTarget, record_audit: SystemAuditRecorder
) -> tuple[str, ...]:
    """Delete every stale review through the gateway, each after its own audit row.

    The graph must be caught up with its log before the read, so the read sees every node the log
    holds. For each stale review in id order, one `near_miss.stale_removed` row is recorded, then
    one group deleting the review is submitted under that row's id. A failure stops the run; the
    reviews not yet deleted stay, and the next run finds them again.

    Args:
        graph: Handle used for the read.
        target: Gateway and graph the groups go to.
        record_audit: Records one system audit row and returns its id.

    Returns:
        The ids of the deleted reviews, in order; empty when none was stale.

    Side Effects:
        Records one audit row and submits one gateway group per stale review (and an edge-identity
        stamp group before the first, when the graph has identity-less edges); writes one log
        entry when any review was deleted.

    Raises:
        GraphCleanupPersistenceError: the graph is behind its log, could not be read, or the
            gateway refused or failed a group.
        AuditTrailUnavailableError: an audit row could not be recorded; its review stays.
    """
    require_caught_up(target)
    removed: list[str] = []
    for review in read_stale_reviews(graph):
        audit_event_id = record_audit(
            action=STALE_NEAR_MISS_REMOVED_ACTION,
            resource_type=STALE_NEAR_MISS_RESOURCE_TYPE,
            resource_id=review.review_id,
            details=StaleNearMissRemovedDetails(
                review_id=review.review_id, kind=review.kind, missing_side=review.missing_side
            ).model_dump(),
        )
        submit_cleanup_group(
            target,
            (DeleteNode(label="PendingReview", id=review.review_id),),
            audit_event_id=audit_event_id,
            stale_message=_STALE_MESSAGE,
        )
        removed.append(review.review_id)
    if removed:
        emit_log_entry(
            component=_COMPONENT,
            action="remove_stale_reviews",
            outcome="success",
            extra={"removed": len(removed)},
        )
    return tuple(removed)


def remove_stale_reviews_in_configured_graph(
    config: ServiceConfig,
    dependencies: GraphCleanupDependencies,
    record_audit: SystemAuditRecorder,
) -> tuple[str, ...]:
    """Run `remove_stale_reviews` on the single-tenant graph `config` names.

    The gateway is resolved first: without one, nothing is read, recorded or deleted.

    Args:
        config: Service configuration; names the graph.
        dependencies: The graph opener and the gateway resolver.
        record_audit: Records one system audit row and returns its id.

    Returns:
        The ids of the deleted reviews, in order.

    Side Effects:
        As `remove_stale_reviews`.

    Raises:
        GraphCleanupPersistenceError: no gateway is installed, or as `remove_stale_reviews`.
        AuditTrailUnavailableError: as `remove_stale_reviews`.
    """
    target = graph_write_target(dependencies, config)
    graph = dependencies.open_single_tenant_graph(config)
    return remove_stale_reviews(graph, target, record_audit)
