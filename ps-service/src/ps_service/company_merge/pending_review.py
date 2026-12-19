"""`PendingReview` node persistence and the near-miss review workflow.

A `PendingReview` node records a `NearMissPair` surfaced during a Company Merge dedup pass
(of any registered reviewable kind): the incoming and existing ids and text plus the similarity
score that was computed, so listing and resolving a review never re-queries embeddings.

Public functions:
    `persist_pending_reviews`: write one node per near miss as one gateway group.
    `read_unresolved_review_pairs`: which near-miss pairs already have a review.
    `drop_already_reviewed`: the near misses that do not yet have one; ingest and restore share it.
    `drop_resolved_incoming`: the near misses whose incoming node the same run did not resolve
        onto another node; ingest and restore share it.
    `list_pending_reviews`: read the reviews a Compliance Officer can still act on.
    `get_pending_review`: read one review by id, resolvable or not.
    `read_review_contexts`: read the description and linked Obligations of both sides of listed
        reviews, and whether a Capability pair shares an Obligation, in a fixed number of reads.
    `resolve_review`: keep a review's pair separate (deletes the review only).
    `read_review_merge_sides`, `choose_survivor`: read a review's pair and pick the survivor of a
        merge, which the graph-cleanup approval of the review's kind then performs.

Every `PendingReview` node is unresolved by construction: a resolved review is deleted, never
marked with a status, so a missing node means "not found or already resolved". Reads call
`single_tenant_graph.query(...)` directly, like `graph_reader.py`; this module issues no write
Cypher. Its writes are Graph Write Gateway groups submitted with `submit_group`.

`resolve_review` returns `None` for a missing review. That is this module's not-found signal;
the API layer translates it to `PendingReviewNotFoundError`, because `ps_service.company_merge`
never imports `ps_service.api`. A review whose incoming or existing node has disappeared
raises `StalePendingReviewError` from `read_review_merge_sides` instead, which the API layer
translates with a dedicated message. The review's kind is read from the `PendingReview` node itself,
never from user input, and must be the label of a registered `ReviewableKind`.

A merge is not written here. `read_review_merge_sides` reads the pair and `choose_survivor` decides
the survivor in Python (earlier `created_at` wins, a missing one wins, a tie goes to the incoming
node); the graph-cleanup merge approval of the review's kind (`merge-capabilities` for a
Capability, `merge-roles` for a Role) then performs the merge and deletes the review in the same
write group.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, cast

from pydantic import ValidationError

from ps_service.company_merge.errors import (
    CompanyMergePersistenceError,
    CompanyMergeValidationError,
    StalePendingReviewError,
)
from ps_service.company_merge.generated_values import SYSTEM_VALUES
from ps_service.company_merge.graph_submission import read_rows, submit_group
from ps_service.company_merge.models import (
    EMPTY_SIDE_CONTEXT,
    ObligationContext,
    PendingReviewContext,
    PendingReviewRecord,
    ResolveOutcome,
    ReviewSideContext,
)
from ps_service.company_merge.reviewable_kinds import (
    require_registered,
    reviewable_kind,
)
from ps_service.graph_gateway.models import DeleteNode, UpsertNode
from ps_service.logging import emit_log_entry

if TYPE_CHECKING:
    from collections.abc import Sequence

    from ps_service.company_merge.falkordb_client import GraphHandle
    from ps_service.company_merge.generated_values import ValueSource
    from ps_service.company_merge.graph_submission import GraphWriteTarget
    from ps_service.company_merge.models import CanonicalResolution, NearMissPair
    from ps_service.company_merge.reviewable_kinds import ReviewableKind
    from ps_service.logging import LogEmitter

__all__ = [
    "ReviewMergeSides",
    "choose_survivor",
    "drop_already_reviewed",
    "drop_resolved_incoming",
    "get_pending_review",
    "list_pending_reviews",
    "persist_pending_reviews",
    "read_review_contexts",
    "read_review_merge_sides",
    "read_unresolved_review_pairs",
    "resolve_review",
]

# The two plain `MATCH`es apply the predicate `_REVIEW_MERGE_SIDES_QUERY` enforces:
# both referenced nodes still exist under the review's own `kind` (a cleanup merge deletes the
# node it absorbs). Listing a review the merge path would refuse would let it consume a passkey
# approval and fail as stale at sign time. That failure makes no graph change, so the review
# would stay listed and every retry would fail the same way.
#
# A plain (not OPTIONAL) `MATCH` does the filtering: a review whose node is gone yields no row.
# The label cannot be a static `:{kind}` because one query spans both kinds, so it is tested
# with `r.kind IN labels(a)`.
_LIST_PENDING_REVIEWS_QUERY = (
    "MATCH (r:PendingReview) "
    "MATCH (a) WHERE a.id = r.incoming_id AND r.kind IN labels(a) "
    "MATCH (b) WHERE b.id = r.nearest_existing_id AND r.kind IN labels(b) "
    "RETURN r.id, r.kind, r.incoming_id, r.incoming_text, "
    "r.nearest_existing_id, r.nearest_existing_text, r.similarity, r.created_at "
    "ORDER BY r.created_at ASC"
)

# The pairs among `$pairs` that already have a review of `$kind`. No status filter: every
# `PendingReview` node is unresolved, because a resolved review is deleted. Values travel as
# params; the text is fixed.
_UNRESOLVED_PAIRS_QUERY = (
    "UNWIND $pairs AS p "
    "MATCH (r:PendingReview {kind: $kind, incoming_id: p.incoming_id, "
    "nearest_existing_id: p.nearest_existing_id}) "
    "RETURN DISTINCT r.incoming_id, r.nearest_existing_id"
)

# One review by id for audit emission. Unlike `_LIST_PENDING_REVIEWS_QUERY` it has NO
# both-nodes-exist predicate, so a stale review still yields its entity ids and the attempted
# resolution can be audited (and fail as stale) rather than being invisible.
_GET_REVIEW_QUERY = (
    "MATCH (r:PendingReview {id: $review_id}) "
    "RETURN r.id, r.kind, r.incoming_id, r.incoming_text, "
    "r.nearest_existing_id, r.nearest_existing_text, r.similarity, r.created_at"
)

_FIND_REVIEW_QUERY = "MATCH (r:PendingReview {id: $review_id}) RETURN r.kind"

# The near-miss merge request reads a review in two steps. The first read yields the review's
# own kind and ids; the second yields, under that kind's label, whether each side still exists and
# each side's `created_at`. The label cannot be a static `:{kind}` in one statement, so the second
# statement is built per registered kind from the spec's validated label (`_sides_query`), never
# from stored or user input.
_REVIEW_KIND_QUERY = (
    "MATCH (r:PendingReview {id: $review_id}) RETURN r.kind, r.incoming_id, r.nearest_existing_id"
)

# How a node of a kind reaches its Obligations, by `ReviewableKind.obligation_link`. Each fragment
# binds `o`; the context query reads each Obligation's Requirements and their `EXPRESSES` edges.
_OBLIGATION_MATCH = {
    "required-by": "OPTIONAL MATCH (o:Obligation)-[:REQUIRES]->(n) ",
    "held-by": "OPTIONAL MATCH (n)-[:HAS]->(o:Obligation) ",
}

_REVIEW_ID_PREFIX = "review_"

_COMPONENT = "company_merge"
_RESOLVE_ACTION = "resolve_near_miss_review"


def build_pending_review_primitives(
    near_misses: tuple[NearMissPair, ...],
    *,
    kind: ReviewableKind,
    values: ValueSource,
) -> tuple[UpsertNode, ...]:
    """Build one `PendingReview` node primitive per `NearMissPair`, ids and times fixed.

    Pure apart from `values`: nothing is read or submitted. For each pair, in order, the id is
    drawn first (`review_<values.new_id()>`) and then the instant (`values.now()` as ISO-8601
    text). Both are drawn here, while the group is built, so the group carries literals:
    submitting it twice leaves one node per review (an `UpsertNode` merges into the node it
    created) and replaying the mutation log reproduces the same ids and timestamps.

    Args:
        near_misses: Near-miss pairs to record; an empty tuple yields an empty result.
        kind: The registered kind of the entities the pairs refer to; its label is stored on
            each review.
        values: Source of new ids and the current instant.

    Returns:
        One `UpsertNode` per pair, in input order, each with label `PendingReview`.

    Raises:
        UnknownReviewKindError: `kind` is not registered; the message names its label. Nothing is
            built.
        CompanyMergePersistenceError: A review carries a property the gateway cannot store, such
            as a non-finite similarity. Nothing has been submitted by then.
    """
    require_registered(kind)
    primitives: list[UpsertNode] = []
    for pair in near_misses:
        review_id = f"{_REVIEW_ID_PREFIX}{values.new_id()}"
        try:
            primitives.append(
                UpsertNode(
                    label="PendingReview",
                    id=review_id,
                    properties={
                        "kind": kind.label,
                        "status": "pending",
                        "incoming_id": pair.incoming_id,
                        "incoming_text": pair.incoming_text,
                        "nearest_existing_id": pair.nearest_existing_id,
                        "nearest_existing_text": pair.nearest_existing_text,
                        "similarity": pair.similarity,
                        "created_at": values.now().isoformat(),
                    },
                )
            )
        except ValidationError as exc:
            raise CompanyMergePersistenceError(
                f"PendingReview {review_id!r} has a property the graph cannot store "
                "(a reserved key, or a value that is not finite or is out of range)"
            ) from exc
    return tuple(primitives)


def read_unresolved_review_pairs(
    graph: GraphHandle,
    near_misses: tuple[NearMissPair, ...],
    *,
    kind: ReviewableKind,
) -> set[tuple[str, str]]:
    """Return the `(incoming_id, nearest_existing_id)` pairs that already have a review.

    One batched, parameterised read covers every pair. Every `PendingReview` node is unresolved
    (a resolved review is deleted), so no status filter applies. Nothing is read for an empty
    `near_misses`.

    Args:
        graph: Read handle on the single-tenant `policy_system` graph.
        near_misses: The pairs a caller is about to record.
        kind: The registered kind of the entities the pairs refer to; only reviews of its label
            match.

    Returns:
        The subset of the pairs for which a `PendingReview` of `kind` exists.

    Raises:
        UnknownReviewKindError: `kind` is not registered; the message names its label. Nothing is
            read.
        CompanyMergePersistenceError: The read of `graph` failed.
    """
    require_registered(kind)
    if not near_misses:
        return set()
    pairs = list(
        dict.fromkeys((pair.incoming_id, pair.nearest_existing_id) for pair in near_misses)
    )
    rows = read_rows(
        graph,
        _UNRESOLVED_PAIRS_QUERY,
        {
            "kind": kind.label,
            "pairs": [
                {"incoming_id": incoming, "nearest_existing_id": nearest}
                for incoming, nearest in pairs
            ],
        },
    )
    return {(cast("str", row[0]), cast("str", row[1])) for row in rows}


def persist_pending_reviews(
    target: GraphWriteTarget,
    near_misses: tuple[NearMissPair, ...],
    *,
    kind: ReviewableKind,
    values: ValueSource = SYSTEM_VALUES,
) -> None:
    """Persist one `PendingReview` node per `NearMissPair` as one gateway group.

    Always a create: nothing is read first. A caller that can meet a pair twice (a repeat ingest
    or a restore over unchanged input) passes its near misses through `drop_already_reviewed`
    first, so a pair that already has an unresolved review is not recorded again.

    A review `id` is `review_` plus a uuid. A `PendingReview` is an operational record, not a
    canonical regulatory entity, so it has no stable content to hash. The uuid and `created_at`
    come from `values` and are fixed before submission (see `build_pending_review_primitives`).

    Args:
        target: Gateway target (submitter, graph and audit event) the group goes to.
        near_misses: Near-miss pairs to record; an empty tuple submits nothing.
        kind: The registered kind of the entities the pairs refer to.
        values: Source of new ids and the current instant; defaults to the system clock and
            uuid generator.

    Side Effects:
        Submits one mutation group through the Graph Write Gateway, creating the nodes.

    Raises:
        UnknownReviewKindError: `kind` is not registered; the message names its label. Nothing is
            submitted.
        CompanyMergePersistenceError: A review carries a property the gateway cannot store, or
            the gateway did not take the group (`FalkorDB write failed:`).
    """
    submit_group(target, build_pending_review_primitives(near_misses, kind=kind, values=values))


def drop_already_reviewed(
    graph: GraphHandle,
    near_misses: tuple[NearMissPair, ...],
    *,
    kind: ReviewableKind,
) -> tuple[NearMissPair, ...]:
    """Return the near misses that do not yet have an unresolved review, in input order.

    Ingest and restore both record reviews for the near misses a dedup pass surfaced; both call
    this first, so a repeat run over unchanged input does not record a pair a second time. A pair
    matches on the ordered `(incoming_id, nearest_existing_id)` within `kind`: a reversed pair is
    a different candidate and is kept.

    Args:
        graph: Read handle on the single-tenant `policy_system` graph.
        near_misses: The pairs a caller is about to record.
        kind: The registered kind of the entities the pairs refer to.

    Returns:
        The pairs of `near_misses` with no `PendingReview` of `kind`; empty for no near misses
        (and then nothing is read).

    Raises:
        UnknownReviewKindError: `kind` is not registered; the message names its label.
        CompanyMergePersistenceError: The read of `graph` failed.
    """
    reviewed = read_unresolved_review_pairs(graph, near_misses, kind=kind)
    return tuple(
        pair for pair in near_misses if (pair.incoming_id, pair.nearest_existing_id) not in reviewed
    )


def drop_resolved_incoming(
    near_misses: tuple[NearMissPair, ...],
    resolutions: Sequence[CanonicalResolution],
) -> tuple[NearMissPair, ...]:
    """Return the near misses whose incoming node this run did not resolve away, in input order.

    A semantic resolution (or any whose `canonical_id` differs from its `incoming_id`) means the
    incoming id is never minted: it exists only as a `ResolvedCapability` marker. A review naming
    it could never be listed or decided, so it is dropped before reviews are filtered and written.
    A Capability redirected by an earlier marker or cleanup merge never reaches dedup, so it
    cannot appear here.

    Args:
        near_misses: The pairs the run's dedup pass cited.
        resolutions: The same pass's resolutions.

    Returns:
        The pairs of `near_misses` whose incoming id was minted or already held under its own id.
    """
    resolved_away = {r.incoming_id for r in resolutions if r.canonical_id != r.incoming_id}
    return tuple(pair for pair in near_misses if pair.incoming_id not in resolved_away)


def list_pending_reviews(single_tenant_graph: GraphHandle) -> tuple[PendingReviewRecord, ...]:
    """List every resolvable `PendingReview`, oldest first.

    Every `PendingReview` node is unresolved by construction, so no status filter is applied,
    although `status` is still written at persist time for anyone inspecting the graph. Unresolved
    is not the same as resolvable: only reviews whose incoming and existing nodes both still
    exist, under the review's kind, are returned. This matches
    what the merge path enforces, so a Compliance Officer is never offered a review that would
    fail as stale. An excluded review is not deleted; the next similarity sweep recreates the
    candidate if it still applies.

    Args:
        single_tenant_graph: Read handle on the single-tenant `policy_system` graph.

    Returns:
        The resolvable reviews ordered by `created_at` ascending; empty when there are none.

    Raises:
        UnknownReviewKindError: A stored review carries a kind with no registered spec. The whole
            listing is refused, naming the kind, rather than silently omitting the row.
    """
    result = single_tenant_graph.query(_LIST_PENDING_REVIEWS_QUERY)
    rows = cast("list[list[object]]", result.result_set)
    return tuple(_record_from_row(row) for row in rows)


def get_pending_review(
    single_tenant_graph: GraphHandle, review_id: str
) -> PendingReviewRecord | None:
    """Read one `PendingReview` by id, whether or not it is still resolvable.

    Unlike `list_pending_reviews` it applies no resolvable predicate: a review whose referenced
    nodes are gone is still returned, so an attempted resolution can be audited with the entity
    ids the review names.

    Args:
        single_tenant_graph: Read handle on the single-tenant `policy_system` graph.
        review_id: Id of the review, as stored (`review_<uuid>`).

    Returns:
        The review record, or `None` when no review has that id (never existed or already
        resolved).

    Raises:
        UnknownReviewKindError: The review carries a kind with no registered spec.
    """
    result = single_tenant_graph.query(_GET_REVIEW_QUERY, params={"review_id": review_id})
    rows = cast("list[list[object]]", result.result_set)
    return _record_from_row(rows[0]) if rows else None


def _side_context_query(kind: ReviewableKind) -> str:
    """Build the read of the description and Obligations of `kind`'s nodes among `$ids`.

    The label comes from the registered spec, a plain identifier by construction, never from
    stored or user input. One row per (node, Obligation, `EXPRESSES` edge); a node with no
    Obligation yields one row with null Obligation columns.
    """
    nodes = f"MATCH (n:{kind.label}) WHERE n.id IN $ids "
    if kind.obligation_link is None:
        return nodes + "RETURN n.id, n.description, null, null, null"
    return (
        nodes
        + _OBLIGATION_MATCH[kind.obligation_link]
        + "OPTIONAL MATCH (q:Requirement)-[:SATISFIED_BY]->(o) "
        "OPTIONAL MATCH (:RegulatoryInstrument)-[e:EXPRESSES]->(q) "
        "RETURN n.id, n.description, o.id, o.text, e.source_ref"
    )


def _shared_obligation_query(kind: ReviewableKind) -> str:
    """Build the read of the pairs among `$pairs` whose two nodes one Obligation `REQUIRES`."""
    return (
        "UNWIND $pairs AS p "
        f"MATCH (a:{kind.label} {{id: p.incoming_id}})<-[:REQUIRES]-(:Obligation)"
        f"-[:REQUIRES]->(b:{kind.label} {{id: p.nearest_existing_id}}) "
        "RETURN DISTINCT p.incoming_id, p.nearest_existing_id"
    )


def _side_contexts(rows: list[list[object]]) -> dict[str, ReviewSideContext]:
    """Fold the rows of `_side_context_query` into one context per node id."""
    descriptions: dict[str, str | None] = {}
    obligations: dict[str, dict[str, tuple[str, set[str]]]] = {}
    for node_id, description, obligation_id, obligation_text, source_ref in rows:
        node = cast("str", node_id)
        descriptions[node] = cast("str | None", description)
        linked = obligations.setdefault(node, {})
        if obligation_id is None:
            continue
        _, refs = linked.setdefault(
            cast("str", obligation_id), (cast("str", obligation_text), set())
        )
        if source_ref is not None:
            refs.add(cast("str", source_ref))
    return {
        node: ReviewSideContext(
            description=description,
            obligations=tuple(
                sorted(
                    (
                        ObligationContext(text=text, source_refs=tuple(sorted(refs)))
                        for text, refs in obligations[node].values()
                    ),
                    key=lambda obligation: (obligation.text, obligation.source_refs),
                )
            ),
        )
        for node, description in descriptions.items()
    }


def read_review_contexts(
    single_tenant_graph: GraphHandle, records: Sequence[PendingReviewRecord]
) -> dict[str, PendingReviewContext]:
    """Read the context a reviewer needs to decide each of `records`, without exposing node ids.

    For each side: the node's `description` and the Obligations linked to it, each with the
    distinct `source_ref`s of the Requirements it satisfies. For a kind whose Obligations
    `REQUIRES` its nodes (a Capability), also whether one Obligation requires both nodes.

    The number of reads does not depend on how many reviews there are: one context read per kind
    among `records`, plus one shared-Obligation read for each such kind linked by `REQUIRES`.
    Nothing is read for no records.

    Args:
        single_tenant_graph: Read handle on the single-tenant `policy_system` graph.
        records: Reviews as `list_pending_reviews` returned them.

    Returns:
        One context per record, keyed by review id. A side whose node has no description, or that
        a concurrent write removed since the listing, has a None description and no Obligations.

    Raises:
        UnknownReviewKindError: A record has a kind with no registered spec.
        redis.exceptions.RedisError: The graph is unreachable; nothing partial is returned.
    """
    by_kind: dict[str, list[PendingReviewRecord]] = {}
    for record in records:
        by_kind.setdefault(record.kind, []).append(record)
    contexts: dict[str, PendingReviewContext] = {}
    for label, kind_records in by_kind.items():
        kind = reviewable_kind(label)
        node_ids = sorted(
            {r.incoming_id for r in kind_records} | {r.nearest_existing_id for r in kind_records}
        )
        side_rows = cast(
            "list[list[object]]",
            single_tenant_graph.query(
                _side_context_query(kind), params={"ids": node_ids}
            ).result_set,
        )
        sides = _side_contexts(side_rows)
        shared: set[tuple[str, str]] | None = None
        if kind.obligation_link == "required-by":
            shared_rows = cast(
                "list[list[object]]",
                single_tenant_graph.query(
                    _shared_obligation_query(kind),
                    params={
                        "pairs": [
                            {
                                "incoming_id": r.incoming_id,
                                "nearest_existing_id": r.nearest_existing_id,
                            }
                            for r in kind_records
                        ]
                    },
                ).result_set,
            )
            shared = {(cast("str", row[0]), cast("str", row[1])) for row in shared_rows}
        for r in kind_records:
            contexts[r.id] = PendingReviewContext(
                incoming=sides.get(r.incoming_id, EMPTY_SIDE_CONTEXT),
                existing=sides.get(r.nearest_existing_id, EMPTY_SIDE_CONTEXT),
                shares_obligation=(
                    None if shared is None else (r.incoming_id, r.nearest_existing_id) in shared
                ),
            )
    return contexts


def _record_from_row(row: list[object]) -> PendingReviewRecord:
    """Map one result row, in the column order of the list and get queries, to a record.

    Raises:
        UnknownReviewKindError: The row's kind has no registered spec; the message names it.
    """
    (
        review_id,
        kind,
        incoming_id,
        incoming_text,
        nearest_existing_id,
        nearest_existing_text,
        similarity,
        created_at,
    ) = row
    return PendingReviewRecord(
        id=cast("str", review_id),
        kind=reviewable_kind(cast("str", kind)).label,
        incoming_id=cast("str", incoming_id),
        incoming_text=cast("str", incoming_text),
        nearest_existing_id=cast("str", nearest_existing_id),
        nearest_existing_text=cast("str", nearest_existing_text),
        similarity=cast("float", similarity),
        created_at=cast("str", created_at),
    )


def resolve_review(
    single_tenant_graph: GraphHandle,
    review_id: str,
    decision: Literal["keep-separate"],
    target: GraphWriteTarget,
    *,
    emitter: LogEmitter | None = None,
) -> ResolveOutcome | None:
    """Resolve one `PendingReview` by keeping the pair separate.

    Reads the review first. No row means the id never existed or the review was already resolved
    (a resolved review is deleted, so the two cannot be told apart), and the function returns
    `None` before any write.

    Submits one gateway group on `target` whose only primitive deletes the `PendingReview` node;
    no other node or edge changes. The review is read first and deleted after, with no lock
    between: a review that vanished in between makes the delete a no-op because the gateway drops
    it.

    A merge is not decided here. It is requested through the graph-cleanup `merge-capabilities`
    approval, which reads the pair with `read_review_merge_sides` and `choose_survivor`.

    Args:
        single_tenant_graph: Read handle on the single-tenant `policy_system` graph.
        review_id: Id of the review, as returned by `list_pending_reviews`.
        decision: Must be `"keep-separate"`.
        target: Gateway target (submitter, graph and audit event) the write group goes to.
        emitter: Log sink for the resolution entry; None uses the default emitter.

    Returns:
        A `ResolveOutcome` with `winner_id` and `loser_id` None (they stay on the type for wire
        stability). None when the review does not exist or was already resolved.

    Raises:
        CompanyMergeValidationError: `decision` is anything but `"keep-separate"`. Nothing is
            read or written.
        UnknownReviewKindError: The review carries a kind with no registered spec, naming it.
            Nothing is written or logged.
        CompanyMergePersistenceError: The gateway did not take the group.

    Side Effects:
        Submits one mutation group through the Graph Write Gateway, and on success emits one
        structured log entry: `component="company_merge"`, `action="resolve_near_miss_review"`,
        `entity_id=review_id`, `outcome=decision`.
    """
    if decision != "keep-separate":
        raise CompanyMergeValidationError(
            f"resolve_review only keeps a pair separate, not {decision!r}; "
            "a merge goes through the merge-capabilities approval"
        )
    result = single_tenant_graph.query(_FIND_REVIEW_QUERY, params={"review_id": review_id})
    rows = cast("list[list[object]]", result.result_set)
    if not rows:
        return None
    reviewable_kind(cast("str", rows[0][0]))

    submit_group(target, (DeleteNode(label="PendingReview", id=review_id),))
    emit_log_entry(
        component=_COMPONENT,
        action=_RESOLVE_ACTION,
        entity_id=review_id,
        outcome=decision,
        emitter=emitter,
    )
    return ResolveOutcome(review_id=review_id, decision=decision)


def _sides_query(label: str) -> str:
    """Build the read of a review's two sides under one registered kind's node label.

    Args:
        label: The `label` of a registered `ReviewableKind`; a plain identifier by construction
            (`ReviewableKind.__post_init__`), code-owned, never adapter-, LLM- or user-sourced.

    Returns:
        A statement with the review id as the only parameter. Its row holds whether the incoming
        and the existing node exist under `label`, then each node's `created_at`.
    """
    return (
        "MATCH (r:PendingReview {id: $review_id}) "
        f"OPTIONAL MATCH (a:{label} {{id: r.incoming_id}}) "
        f"OPTIONAL MATCH (b:{label} {{id: r.nearest_existing_id}}) "
        "RETURN a IS NOT NULL, b IS NOT NULL, a.created_at, b.created_at"
    )


def _incoming_wins(incoming_created_at: object, existing_created_at: object) -> bool:
    """Decide whether the incoming node wins, as `coalesce(a, '') <= coalesce(b, '')`.

    ISO-8601 text compares as text. A missing `created_at` counts as `''`, which sorts first, so
    it wins over any present one; equal or both missing goes to the incoming node. A stored value
    that is not text cannot be compared with text, so the existing node wins.
    """
    incoming = "" if incoming_created_at is None else incoming_created_at
    existing = "" if existing_created_at is None else existing_created_at
    if not isinstance(incoming, str) or not isinstance(existing, str):
        return False
    return incoming <= existing


@dataclass(frozen=True, slots=True)
class ReviewMergeSides:
    """The two sides of a near-miss review, as `read_review_merge_sides` read them.

    Attributes:
        review_id: Id of the review.
        kind: Label of the review's registered reviewable kind.
        incoming_id: Id of the node whose arrival raised the near miss.
        existing_id: Id of the nearest existing node.
        incoming_created_at: ISO-8601 `created_at` of the incoming node, or None when it has none.
        existing_created_at: ISO-8601 `created_at` of the existing node, or None when it has none.
    """

    review_id: str
    kind: str
    incoming_id: str
    existing_id: str
    incoming_created_at: object
    existing_created_at: object


def read_review_merge_sides(
    single_tenant_graph: GraphHandle, review_id: str
) -> ReviewMergeSides | None:
    """Read one review's kind, both node ids and both `created_at` stamps; write nothing.

    The review's kind is read first, then its two sides under that kind's own label, so every
    registered kind is read the same way and a review whose node was absorbed is caught for every
    kind.

    Args:
        single_tenant_graph: Read handle on the single-tenant graph.
        review_id: Id of the review, as returned by `list_pending_reviews`.

    Returns:
        The review's sides, or None when no unresolved review has that id. `created_at` is None
        for a kind whose nodes carry none (a Role has none).

    Raises:
        UnknownReviewKindError: The review carries a kind with no registered spec, naming it.
        StalePendingReviewError: The review's incoming or existing node no longer exists (a
            cleanup merge deletes the node it absorbs). Nothing is changed.
    """
    kind_rows = cast(
        "list[list[object]]",
        single_tenant_graph.query(_REVIEW_KIND_QUERY, params={"review_id": review_id}).result_set,
    )
    if not kind_rows:
        return None
    kind, incoming_id, existing_id = kind_rows[0]
    spec = reviewable_kind(cast("str", kind))
    side_rows = cast(
        "list[list[object]]",
        single_tenant_graph.query(
            _sides_query(spec.label), params={"review_id": review_id}
        ).result_set,
    )
    if not side_rows:
        return None
    incoming_live, existing_live, incoming_at, existing_at = side_rows[0]
    if not (incoming_live and existing_live):
        raise StalePendingReviewError(review_id)
    return ReviewMergeSides(
        review_id=review_id,
        kind=spec.label,
        incoming_id=cast("str", incoming_id),
        existing_id=cast("str", existing_id),
        incoming_created_at=incoming_at,
        existing_created_at=existing_at,
    )


def choose_survivor(sides: ReviewMergeSides) -> tuple[str, str]:
    """Pick the survivor and the absorbed node of a near-miss merge.

    The node with the earlier `created_at` survives; a missing `created_at` counts as earliest and
    a tie (or both missing) goes to the incoming node. A Role node carries no `created_at`, so for
    a Role review both are missing and the incoming node always survives.

    Args:
        sides: The review's two sides.

    Returns:
        `(survivor_id, absorbed_id)`.
    """
    if _incoming_wins(sides.incoming_created_at, sides.existing_created_at):
        return sides.incoming_id, sides.existing_id
    return sides.existing_id, sides.incoming_id
