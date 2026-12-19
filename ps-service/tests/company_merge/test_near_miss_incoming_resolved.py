"""Ingest neither writes nor counts a near miss whose incoming Capability the run resolved.

Runs the real `merge_baseline_graph` over `RESOLVED_PAIR`: `cap_first` is minted new and
`cap_second` merges onto `cap_ex_below` while scoring higher against `cap_first`. `cap_second` is
never minted, so a review naming it could never be listed or decided.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from company_merge._gateway_fakes import FamilyABaseline, RigReadHandle, family_a_baseline_graph
from company_merge._review_floor_fixtures import (
    EMBED_MODEL,
    FLOOR,
    INSTRUMENT_ID,
    MERGE,
    RESOLVED_PAIR,
    ByNameEmbedding,
    seed_existing,
)
from company_merge._seed_merge_graphs import BaselineGraphReader
from company_merge._thresholds import ROLE_REVIEW_THRESHOLD
from ps_service.company_merge.merge import MergeResult, merge_baseline_graph
from ps_service.company_merge.models import CanonicalResolution, NearMissPair
from ps_service.company_merge.pending_review import drop_resolved_incoming, list_pending_reviews

if TYPE_CHECKING:
    from company_merge._fakes import MakeEmitter, ReadLines
    from company_merge._gateway_fakes import MergeRig


def _ingest(rig: MergeRig, emitter: object) -> MergeResult:
    seed_existing(rig.policy_system)
    baseline = FamilyABaseline(
        instrument_id=INSTRUMENT_ID,
        instrument_properties={"id": INSTRUMENT_ID, "title": "NM349"},
        capabilities={cap_id: (name, 0.8) for cap_id, (name, _) in RESOLVED_PAIR.items()},
    )
    return merge_baseline_graph(
        INSTRUMENT_ID,
        baseline_graph=BaselineGraphReader(family_a_baseline_graph(baseline)),
        single_tenant_graph=rig.legacy,
        embed_model=EMBED_MODEL,
        merge_threshold=MERGE,
        review_threshold=FLOOR,
        role_review_threshold=ROLE_REVIEW_THRESHOLD,
        call_embedding=ByNameEmbedding(dict(RESOLVED_PAIR.values())),
        emitter=emitter,  # pyright: ignore[reportArgumentType]
        **rig.merge_keywords(),
    )


def _review_pairs(rig: MergeRig) -> set[tuple[object, object]]:
    return {
        (props["incoming_id"], props["nearest_existing_id"])
        for (label, _), props in rig.policy_system.nodes.items()
        if label == "PendingReview"
    }


def test_AC_BI_001_AC_BI_003_ingest_writes_only_the_review_of_the_minted_capability(
    merge_rig: MergeRig, make_emitter: MakeEmitter
) -> None:
    emitter, _ = make_emitter()

    result = _ingest(merge_rig, emitter)

    # dedup still cites both pairs; only the minted Capability's pair becomes a review
    assert {n.incoming_id for n in result.near_misses} == {"cap_first", "cap_second"}
    assert _review_pairs(merge_rig) == {("cap_first", "cap_ex_below")}
    assert ("Capability", "cap_second") not in merge_rig.policy_system.nodes


def test_AC_BI_002_AC_BI_005_ingest_counts_only_reviews_that_can_be_listed(
    merge_rig: MergeRig, make_emitter: MakeEmitter
) -> None:
    emitter, _ = make_emitter()

    result = _ingest(merge_rig, emitter)

    listed = list_pending_reviews(RigReadHandle(merge_rig.policy_system))
    assert result.pending_review_count == len(listed) == 1


def test_AC_BI_006_the_persist_reviews_log_carries_the_incoming_resolved_count(
    merge_rig: MergeRig, make_emitter: MakeEmitter, read_lines: ReadLines
) -> None:
    emitter, log_path = make_emitter()

    _ingest(merge_rig, emitter)

    emitter.flush()
    (entry,) = [
        e
        for e in read_lines(log_path)
        if e.get("action") == "persist_near_miss_reviews" and "kind" not in e
    ]
    assert (entry["created"], entry["already_reviewed"], entry["incoming_resolved"]) == (1, 0, 1)


def _pair(incoming: str) -> NearMissPair:
    return NearMissPair(
        incoming_id=incoming,
        incoming_text=incoming,
        nearest_existing_id="cap_x",
        nearest_existing_text="x",
        similarity=0.8,
    )


def test_drop_resolved_incoming_keeps_new_and_exact_and_drops_semantic() -> None:
    resolutions = (
        CanonicalResolution("cap_new", "cap_new", "new", None),
        CanonicalResolution("cap_ex", "cap_ex", "exact", None),
        CanonicalResolution("cap_sem", "cap_x", "semantic", None, similarity=0.95),
    )

    near_misses = (_pair("cap_new"), _pair("cap_sem"), _pair("cap_ex"))
    kept = drop_resolved_incoming(near_misses, resolutions)

    assert [p.incoming_id for p in kept] == ["cap_new", "cap_ex"]
