"""Restore neither writes nor counts a near miss whose incoming Capability the run resolved.

The same `RESOLVED_PAIR` as the ingest test: `cap_second` merges onto `cap_ex_below` and is never
minted, so only `cap_first`'s review is written and `near_miss_reviews_created` matches what
`list-near-misses` returns.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from company_merge._gateway_fakes import RigReadHandle
from company_merge._review_floor_fixtures import (
    FLOOR,
    MERGE,
    RESOLVED_PAIR,
    restore_artifact,
    seed_existing,
)

from ps_service.company_merge.pending_review import list_pending_reviews
from restore._near_miss_fixtures import POLICY_SYSTEM, reviews

if TYPE_CHECKING:
    from restore._gateway_fakes import RestoreRig


def test_AC_BI_001_AC_BI_005_restore_writes_and_counts_only_the_listable_review(
    restore_rig: RestoreRig,
) -> None:
    seed_existing(restore_rig.policy_system)

    outcome = restore_rig.restore(
        restore_artifact(RESOLVED_PAIR), threshold=MERGE, review_threshold=FLOOR
    )

    found = reviews(restore_rig)
    assert {(r["incoming_id"], r["nearest_existing_id"]) for r in found.values()} == {
        ("cap_first", "cap_ex_below")
    }
    listed = list_pending_reviews(RigReadHandle(restore_rig.graph(POLICY_SYSTEM)))
    assert outcome.near_miss_reviews_created == len(listed) == 1
