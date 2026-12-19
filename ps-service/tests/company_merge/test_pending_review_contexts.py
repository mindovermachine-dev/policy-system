"""`read_review_contexts`: the context a reviewer needs to decide a near-miss review.

A scripted handle answers the two reads by their leading clause, so these tests pin the folding of
rows into contexts and the number of reads. `test_pending_review_contexts_live.py` runs the same
function on a real FalkorDB, which is what proves the Cypher.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import cast

import pytest
import redis.exceptions

from ps_service.company_merge.models import (
    EMPTY_SIDE_CONTEXT,
    ObligationContext,
    PendingReviewRecord,
    ReviewSideContext,
)
from ps_service.company_merge.pending_review import read_review_contexts


@dataclass
class _Result:
    result_set: list[list[object]]


@dataclass
class _Graph:
    """Answers the side-context read with `side_rows` and the shared read with `shared_rows`."""

    side_rows: list[list[object]] = field(default_factory=list)
    shared_rows: list[list[object]] = field(default_factory=list)
    calls: list[tuple[str, dict[str, object]]] = field(default_factory=list)
    error: Exception | None = None

    def query(self, q: str, params: dict[str, object] | None = None) -> _Result:
        self.calls.append((q, dict(params or {})))
        if self.error is not None:
            raise self.error
        if q.startswith("UNWIND $pairs"):
            return _Result(self.shared_rows)
        ids = cast("list[str]", (params or {})["ids"])
        return _Result([row for row in self.side_rows if row[0] in ids])


def _record(
    review_id: str, incoming: str, existing: str, kind: str = "Capability"
) -> PendingReviewRecord:
    return PendingReviewRecord(
        id=review_id,
        kind=kind,
        incoming_id=incoming,
        incoming_text=f"text {incoming}",
        nearest_existing_id=existing,
        nearest_existing_text=f"text {existing}",
        similarity=0.84,
        created_at="2026-01-01T00:00:00+00:00",
    )


def test_no_records_read_nothing() -> None:
    graph = _Graph()

    assert read_review_contexts(graph, ()) == {}  # pyright: ignore[reportArgumentType]
    assert graph.calls == []


def test_each_obligation_lists_its_distinct_source_refs_sorted() -> None:
    """One Obligation reached through several Requirements, one ref repeated."""
    graph = _Graph(
        side_rows=[
            ["cap_a", "Notify the authority", "obl_1", "Notify within 24h", "Art. 14(2)"],
            ["cap_a", "Notify the authority", "obl_1", "Notify within 24h", "Art. 14(1)"],
            ["cap_a", "Notify the authority", "obl_1", "Notify within 24h", "Art. 14(2)"],
            ["cap_a", "Notify the authority", "obl_2", "Keep a register", None],
            ["cap_b", None, None, None, None],
        ]
    )

    contexts = read_review_contexts(graph, (_record("review_1", "cap_a", "cap_b"),))  # pyright: ignore[reportArgumentType]

    context = contexts["review_1"]
    assert context.incoming == ReviewSideContext(
        description="Notify the authority",
        obligations=(
            ObligationContext(text="Keep a register", source_refs=()),
            ObligationContext(text="Notify within 24h", source_refs=("Art. 14(1)", "Art. 14(2)")),
        ),
    )
    # No description and no Obligations.
    assert context.existing == EMPTY_SIDE_CONTEXT


def test_a_side_missing_from_the_graph_has_an_empty_context() -> None:
    """A node gone since the listing still lists, with no description or Obligations."""
    graph = _Graph(side_rows=[["cap_a", "desc", None, None, None]])

    contexts = read_review_contexts(graph, (_record("review_1", "cap_a", "cap_gone"),))  # pyright: ignore[reportArgumentType]

    assert contexts["review_1"].existing == EMPTY_SIDE_CONTEXT


def test_shares_obligation_is_true_only_for_pairs_one_obligation_requires() -> None:
    graph = _Graph(shared_rows=[["cap_a", "cap_b"]])
    records = (_record("review_1", "cap_a", "cap_b"), _record("review_2", "cap_c", "cap_d"))

    contexts = read_review_contexts(graph, records)  # pyright: ignore[reportArgumentType]

    assert contexts["review_1"].shares_obligation is True
    assert contexts["review_2"].shares_obligation is False


def test_a_role_review_has_no_shared_flag_and_issues_no_shared_read() -> None:
    """A Role's Obligations are the ones it HAS; an Obligation has one Role."""
    graph = _Graph(
        side_rows=[["role_a", "Puts products on the market", "obl_1", "Register", "Art. 3"]]
    )

    contexts = read_review_contexts(graph, (_record("review_1", "role_a", "role_b", kind="Role"),))  # pyright: ignore[reportArgumentType]

    context = contexts["review_1"]
    assert context.shares_obligation is None
    assert context.incoming.obligations == (
        ObligationContext(text="Register", source_refs=("Art. 3",)),
    )
    ((query, _),) = graph.calls
    assert "(n:Role)" in query
    assert "[:HAS]" in query


@pytest.mark.parametrize("count", [1, 137])
def test_the_number_of_reads_does_not_depend_on_the_number_of_reviews(count: int) -> None:
    """One context read and one shared read per kind, for 1 or 137 reviews."""
    graph = _Graph()
    records = [_record(f"review_{i}", f"cap_in_{i}", f"cap_ex_{i}") for i in range(count)]
    records += [
        _record(f"review_role_{i}", f"role_in_{i}", f"role_ex_{i}", kind="Role")
        for i in range(count)
    ]

    contexts = read_review_contexts(graph, records)  # pyright: ignore[reportArgumentType]

    assert len(contexts) == 2 * count
    assert len(graph.calls) == 3


def test_an_unreachable_graph_raises_and_returns_nothing_partial() -> None:
    """The Redis error reaches the caller unchanged."""
    graph = _Graph(error=redis.exceptions.ConnectionError("down"))

    with pytest.raises(redis.exceptions.ConnectionError):
        read_review_contexts(graph, (_record("review_1", "cap_a", "cap_b"),))  # pyright: ignore[reportArgumentType]
