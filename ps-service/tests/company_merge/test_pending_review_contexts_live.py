"""`falkordb_live` proof of the near-miss listing's review context.

Only a real FalkorDB runs the context and shared-Obligation Cypher, so this lists reviews through
`run_list_near_misses` with the production review functions over a disposable, uniquely tokened
graph (never the real `policy_system`), deleted in a `finally` block.
"""

from __future__ import annotations

import uuid

import pytest

from ps_service.api.near_miss_review_orchestration import (
    build_default_near_miss_review_dependencies,
    run_list_near_misses,
)
from ps_service.config import load_config
from ps_service.graph_gateway.connection import connect_from_config, select_graph

_SEED = [
    # Two Capabilities one Obligation requires, so they share it.
    (
        "CREATE (:Capability {id: 'cap_notif', name: 'Conformity Assessment Notification', "
        "description: 'Tell the notified body'})"
    ),
    "CREATE (:Capability {id: 'cap_assess', name: 'Conformity Assessment'})",
    # A Capability with no description and no Obligation.
    "CREATE (:Capability {id: 'cap_alone', name: 'Conformity Assessments'})",
    "CREATE (:RegulatoryInstrument {id: 'cra'})",
    "CREATE (:Requirement {id: 'req_1'})",
    "CREATE (:Requirement {id: 'req_2'})",
    "CREATE (:Requirement {id: 'req_3'})",
    "CREATE (:Obligation {id: 'obl_notify', text: 'Notify the notified body'})",
    "CREATE (:Obligation {id: 'obl_assess', text: 'Assess conformity'})",
    "CREATE (:Role {id: 'role_mfr', name: 'Manufacturer', description: 'Makes the product'})",
    "CREATE (:Role {id: 'role_maker', name: 'Maker'})",
    (
        "MATCH (i:RegulatoryInstrument {id: 'cra'}), (q:Requirement {id: 'req_1'}) "
        "CREATE (i)-[:EXPRESSES {source_ref: 'Art. 32(1)'}]->(q)"
    ),
    (
        "MATCH (i:RegulatoryInstrument {id: 'cra'}), (q:Requirement {id: 'req_2'}) "
        "CREATE (i)-[:EXPRESSES {source_ref: 'Art. 32(1)'}]->(q)"
    ),
    (
        "MATCH (i:RegulatoryInstrument {id: 'cra'}), (q:Requirement {id: 'req_3'}) "
        "CREATE (i)-[:EXPRESSES {source_ref: 'Annex VIII'}]->(q)"
    ),
    (
        "MATCH (q:Requirement {id: 'req_1'}), (o:Obligation {id: 'obl_notify'}) "
        "CREATE (q)-[:SATISFIED_BY]->(o)"
    ),
    (
        "MATCH (q:Requirement {id: 'req_2'}), (o:Obligation {id: 'obl_notify'}) "
        "CREATE (q)-[:SATISFIED_BY]->(o)"
    ),
    (
        "MATCH (q:Requirement {id: 'req_3'}), (o:Obligation {id: 'obl_notify'}) "
        "CREATE (q)-[:SATISFIED_BY]->(o)"
    ),
    (
        "MATCH (o:Obligation {id: 'obl_notify'}), (c:Capability {id: 'cap_notif'}) "
        "CREATE (o)-[:REQUIRES]->(c)"
    ),
    (
        "MATCH (o:Obligation {id: 'obl_notify'}), (c:Capability {id: 'cap_assess'}) "
        "CREATE (o)-[:REQUIRES]->(c)"
    ),
    (
        "MATCH (o:Obligation {id: 'obl_assess'}), (c:Capability {id: 'cap_assess'}) "
        "CREATE (o)-[:REQUIRES]->(c)"
    ),
    "MATCH (r:Role {id: 'role_mfr'}), (o:Obligation {id: 'obl_assess'}) CREATE (r)-[:HAS]->(o)",
]

_REVIEWS = (
    ("review_1_shared", "Capability", "cap_notif", "cap_assess", 0.84, "2026-01-01"),
    ("review_2_alone", "Capability", "cap_alone", "cap_notif", 0.81, "2026-01-02"),
    ("review_3_role", "Role", "role_maker", "role_mfr", 0.77, "2026-01-03"),
)

_NOTIFY: dict[str, object] = {
    "text": "Notify the notified body",
    "source_refs": ["Annex VIII", "Art. 32(1)"],
}
_ASSESS: dict[str, object] = {"text": "Assess conformity", "source_refs": []}


@pytest.mark.falkordb_live
def test_the_listing_carries_each_sides_context_live() -> None:
    config = load_config()
    db = connect_from_config(config)
    name = f"s493_{uuid.uuid4().hex[:12]}_policy"
    try:
        graph = select_graph(db, name)
        for statement in _SEED:
            graph.query(statement)
        for review_id, kind, incoming, existing, similarity, created_at in _REVIEWS:
            graph.query(
                "CREATE (:PendingReview {id: $id, kind: $kind, incoming_id: $incoming, "
                "incoming_text: $incoming_text, nearest_existing_id: $existing, "
                "nearest_existing_text: $existing_text, similarity: $similarity, "
                "created_at: $created_at})",
                params={
                    "id": review_id,
                    "kind": kind,
                    "incoming": incoming,
                    "existing": existing,
                    "incoming_text": f"name of {review_id} incoming",
                    "existing_text": f"name of {review_id} existing",
                    "similarity": similarity,
                    "created_at": created_at,
                },
            )
        dependencies = build_default_near_miss_review_dependencies(
            open_single_tenant_graph=lambda _config: select_graph(db, name)
        )

        body = run_list_near_misses(config=config, dependencies=dependencies).model_dump()
    finally:
        if name in set(db.list_graphs()):
            db.select_graph(name).delete()

    shared, alone, role = body["reviews"]
    assert shared["id"] == "review_1_shared"
    assert shared["incoming"] == {"description": "Tell the notified body", "obligations": [_NOTIFY]}
    assert shared["existing"] == {"description": None, "obligations": [_ASSESS, _NOTIFY]}
    assert shared["shares_obligation"] is True

    assert alone["incoming"] == {"description": None, "obligations": []}
    assert alone["shares_obligation"] is False

    assert role["incoming"] == {"description": None, "obligations": []}
    assert role["existing"] == {"description": "Makes the product", "obligations": [_ASSESS]}
    assert role["shares_obligation"] is None

    # No graph node id anywhere in the listing.
    text = repr(body)
    for node_id in ("cap_notif", "cap_assess", "obl_notify", "obl_assess", "req_1", "role_mfr"):
        assert node_id not in text
