"""Tests for the registered `restore-instrument` MCP tool.

The happy path: `restore-instrument(instrument_id=...)`
(`instrument_id` validated at the MCP schema
layer against `_RESTORE_INSTRUMENT_ID_PATTERN`, at least as strict as
ps-cli's own `_instrument_id_type` callback) delegates in-process to
`run_restoration_from_catalog_source` (the exact same
function `POST /restorations/from-catalog`'s own route calls), via the
shared `_run_mcp_action` audit wrapper, returning the
returned `RestorationAcceptedResponse.model_dump()` as is -- the same
`instrument_id`/`stages` shape.

Further tests wire the remaining
Error-taxonomy rows and the residual unexpected-exception
safety net.

Principal resolution is also proven
(both the `mcp_interface` audit log and the delegate's own `actor` kwarg)
under a real verified bearer token.

`build_default_restore_from_catalog_dependencies`'s DI
seam is narrowed so only its `fetch_artifact`/`resolve_effective_source`/
`open_db` boundary bundle (`CatalogRestoreInfra`) is substitutable
(`restore_orchestration.py`'s own module docstring) -- `restore` is always
the real, shipped `ps_service.restore.restore_instrument.restore_instrument`.
This file therefore does not fake `restore`: every scenario
that can be reached without a real GRAPH.COPY/WATCH-guarded FalkorDB round
trip (checksum/schema_version/content-validation rejection, every
pre-restore failure mode, and the never-reached-the-delegate cases) drives
the REAL `restore_instrument` against a real, correctly-checksummed
artifact via `_manifest`/`_transport_with`. The handful of scenarios that
need the whole staged-write sequence to *succeed* (GRAPH.COPY/WATCH-guarded
RENAME finalize) get there by substituting only the `open_db` boundary
(`_use_fake_restore_infra`'s own default, `_default_open_db_stub`) with a
real, stateful, in-memory FalkorDB-shaped test-data builder
(`_FakeStagingFalkorDB`, below) -- duplicated from `tests/restore/
test_restore_instrument_audit_log.py`'s own identically-named fixture,
not imported (see that fixture's own leading
comment for why), so `stage_graph`/`stage_and_finalize_policy_system_leg`/
`raw_connection` all run FOR REAL against it, exactly as that file's own
tests already prove. No `# detroit-exception:` escape hatch is needed here
any more: those two functions run for real, with no raw no-op stubs.

Hand-written structural fakes throughout -- no `unittest.mock` -- mirroring
`test_get_catalog_listing_tool.py`'s/`test_restorations_from_catalog.py`'s
own convention. `FakeCuratedArtifactTransport`/`FakeFailingCuratedSourceTransport`
(`tests/api/_fakes.py`) are the existing fixtures the REST-side
`POST /restorations/from-catalog` test suite already uses -- reused here
unchanged, not reinvented. `_fetch_artifact_through`
mirrors `test_restorations_from_catalog.py`'s own identically-shaped helper
(that file's fixture is local to it, not exported, so it is mirrored here
rather than imported).

`pytest-asyncio` is not installed; this file drives the tool with a bare
`asyncio.run(server.call_tool(...))`, exactly like
`test_get_catalog_listing_tool.py`.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
from typing import TYPE_CHECKING, NoReturn, cast

import pytest
from api._fakes import FakeCuratedArtifactTransport, FakeFailingCuratedSourceTransport
from api._gateway_fakes import installed_process_gateway
from audit._fakes import InMemoryAuditStore, audit_store_factory
from authz._fakes import (  # pyright: ignore[reportPrivateUsage]  -- same cross-package import `test_catalog_source_authz_gate.py` already establishes, reused here so this file's own real-token success test can grant the caller `ComplianceOfficer` on the new gate
    FakeAccessRoleStore,
)
from company_merge._gateway_fakes import POLICY_SYSTEM
from company_merge._thresholds import REVIEW_THRESHOLD, ROLE_REVIEW_THRESHOLD
from fastapi.testclient import TestClient
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent
from starlette.applications import Starlette

from mcp_interface.test_access_role_tools import (
    _override,  # pyright: ignore[reportPrivateUsage]  # reuse the access-role tool tests' override helpers
    _server,  # pyright: ignore[reportPrivateUsage]  # reuse the access-role tool tests' override helpers
)
from ps_service.api.graph_write_access import install_graph_write_gateway
from ps_service.api.restore_orchestration import CatalogRestoreInfra
from ps_service.audit import AuditPostgresUnavailableError
from ps_service.auth.models import AuthContext
from ps_service.auth.verifier import PsTokenVerifier
from ps_service.authz.models import AccessRole
from ps_service.company_merge.graph_writer import ANY_LABEL_EXISTENCE_READ
from ps_service.config import LOCAL_TEST_PRINCIPAL_ID
from ps_service.curated_source.artifact_client import fetch_artifact
from ps_service.curated_source.catalog_client import fetch_catalog
from ps_service.curated_source.resolve import EffectiveCatalogSource
from ps_service.domain_mapper import DOMAIN_SCHEMA_VERSION
from ps_service.export.models import SerializedGraph, SerializedNode
from ps_service.export.serialize import checksum_bytes, to_json_bytes
from ps_service.logging import configure
from ps_service.logging.facade import resolve_default_log_path
from ps_service.mcp_interface.http_transport import (
    MCP_HTTP_MOUNT_PATH,
    build_streamable_http_app,
)
from ps_service.runtime_config import RuntimeConfigUnavailableError
from ps_test_support.mock_oidc_provider import (
    mock_oidc_provider_fixture,  # noqa: F401  # pyright: ignore[reportUnusedImport]
)

if TYPE_CHECKING:
    import urllib.request
    from collections.abc import AsyncGenerator, Callable, Generator
    from pathlib import Path

    from falkordb import FalkorDB  # pyright: ignore[reportMissingTypeStubs]

    from ps_service.api.catalog import CuratedInstrumentEntry
    from ps_service.config import ServiceConfig
    from ps_service.curated_source.artifact_client import FetchArtifactCall, FetchedArtifact
    from ps_service.curated_source.catalog_client import FetchCatalogCall
    from ps_service.curated_source.http_fetch import CuratedSourceTransport
    from ps_test_support.mock_oidc_provider import MockOidcProvider

    type ReadLines = Callable[[Path], list[dict[str, object]]]

_BASE_URL = "http://127.0.0.1:8000"
_JSON_RPC_ACCEPT = "application/json, text/event-stream"
_ALLOWED_ALGORITHMS = frozenset({"RS256"})

_INSTRUMENT_ID = "CRA-1.0"
_EMPTY_GRAPH_BYTES = to_json_bytes(SerializedGraph(nodes=(), edges=()))


def _manifest(**overrides: object) -> dict[str, object]:
    """A valid `InstrumentManifest` payload, real checksums included.

    Every field is real/self-consistent by default (`baseline_sha256`/
    `native_sha256` computed from `_EMPTY_GRAPH_BYTES`, `schema_version` the
    real `DOMAIN_SCHEMA_VERSION`) so the real `restore_instrument`'s checksum and schema_version
    verification passes unless a caller deliberately overrides a field to
    break it.
    """
    manifest: dict[str, object] = {
        "instrument_id": _INSTRUMENT_ID,
        "celex": "32024R2847",
        "title": "Cyber Resilience Act",
        "short_name": "CRA",
        "version": "1.0",
        "source_type": "external",
        "jurisdiction": "EU",
        "schema_version": DOMAIN_SCHEMA_VERSION,
        "exported_at": "2026-01-01T00:00:00Z",
        "baseline_sha256": checksum_bytes(_EMPTY_GRAPH_BYTES),
        "native_sha256": checksum_bytes(_EMPTY_GRAPH_BYTES),
    }
    manifest.update(overrides)
    return manifest


_VALID_CATALOG_ENTRY: dict[str, object] = {
    "instrument_id": _INSTRUMENT_ID,
    "celex": "32024R2847",
    "title": "Cyber Resilience Act",
    "source_type": "external",
    "jurisdiction": "EU",
    "short_name": "CRA",
    "version": "1.0",
}


def _transport_with(
    *, native_blob: bytes = _EMPTY_GRAPH_BYTES, **manifest_overrides: object
) -> FakeCuratedArtifactTransport:
    return FakeCuratedArtifactTransport(
        {
            "catalog.json": json.dumps([_VALID_CATALOG_ENTRY]).encode("utf-8"),
            "manifest.json": json.dumps(_manifest(**manifest_overrides)).encode("utf-8"),
            "baseline.json": _EMPTY_GRAPH_BYTES,
            "native.json": native_blob,
        }
    )


def _valid_transport() -> FakeCuratedArtifactTransport:
    return _transport_with()


def _content_violating_transport() -> FakeCuratedArtifactTransport:
    """A transport whose native leg carries a label outside `NATIVE_ALLOWED_LABELS`.

    Its checksum is computed from the actual (violating) bytes, so the checksum check passes
    and the real `_validate_content` is the thing that rejects it
    -- zero FalkorDB calls either way, exactly like a checksum/schema_version
    rejection.
    """
    bad_native_bytes = to_json_bytes(
        SerializedGraph(
            nodes=(SerializedNode(label="EvilLabel", properties={"id": "x"}),), edges=()
        )
    )
    return _transport_with(
        native_blob=bad_native_bytes, native_sha256=checksum_bytes(bad_native_bytes)
    )


def _fetch_artifact_through(transport: CuratedSourceTransport) -> FetchArtifactCall:
    def _call(base_url: str, instrument_id: str) -> FetchedArtifact:
        return fetch_artifact(base_url, instrument_id, transport=transport)

    return _call


def _fetch_catalog_through(transport: CuratedSourceTransport) -> FetchCatalogCall:
    def _call(base_url: str) -> tuple[CuratedInstrumentEntry, ...]:
        return fetch_catalog(base_url, transport=transport)

    return _call


def _resolve_effective_source_stub(config: ServiceConfig) -> EffectiveCatalogSource:
    return EffectiveCatalogSource(url=config.curated_source_base_url, is_override=False)


# --------------------------------------------------------------------------
# A real, stateful in-memory FalkorDB-shaped test-data builder.
#
# Duplicated from `tests/restore/test_restore_instrument_audit_log.py`'s own
# `_FakeStagingFalkorDB`/`_FakeStagedGraph`/`_FakeSingleTenantGraph`/
# `_FakeWatchablePipeline`/`_FakeRawConnection`,
# verbatim -- NOT imported, per this test suite's own established
# per-file-duplication convention (that file's own `_FakeSingleTenantGraph`
# docstring: "duplicated per this test suite's existing per-component
# convention" from `test_restore_instrument_classification_passthrough.py`).
# A cross-package import (`mcp_interface` -> `restore`) was tried first and
# rejected: pytest's importlib import mode registers each package in
# `sys.modules` lazily, the first time IT collects a file belonging to that
# package; since `mcp_interface` sorts alphabetically before `restore`,
# `sys.modules["restore"]` is not yet populated when this file is collected
# in a fresh worker process (confirmed empirically: reproduces under the
# exact `uv run pytest -q -n auto --dist=loadscope` invocation this repo's
# own CI/exit-criteria command uses, not just a narrow-subset artifact) --
# duplication sidesteps that hazard entirely.
#
# Stubbing `stage_graph`/`stage_and_finalize_policy_system_leg` into raw
# no-op functions would hide the staging path from these tests. This fixture lets
# `stage_graph`/`stage_and_finalize_policy_system_leg`/`raw_connection` all
# run FOR REAL: a real `GRAPH.COPY` snapshot and a real WATCH-guarded
# `RENAME` finalize against this in-memory graph-key registry, not a
# scripted no-op.
# --------------------------------------------------------------------------


class _FakeQueryResult:
    """Satisfies `GraphQueryResult`/the bare `.result_set` shape structurally."""

    def __init__(self, result_set: list[object]) -> None:
        self._result_set = result_set

    @property
    def result_set(self) -> list[object]:
        return self._result_set


class _FakeRegulatoryInstrumentNode:
    """Satisfies `graph_reader._RegulatoryInstrumentNode` structurally -- only
    `.properties` is ever read.
    """

    def __init__(self, properties: dict[str, object]) -> None:
        self.properties = properties


_CREATE_NODE_RE = re.compile(r"CREATE \(n:(?P<label>\w+)\) SET n = row")
_MERGE_EDGE_RE = re.compile(
    r"MATCH \(s:(?P<source_label>\w+) \{id: row\.source_id\}\), "
    r"\(t:(?P<target_label>\w+) \{id: row\.target_id\}\) "
    r"MERGE \(s\)-\[r:(?P<rel>\w+)\]->\(t\)"
)
_COUNT_RE = re.compile(r"^MATCH \(n:(?P<label>\w+)\) RETURN count\(n\) AS c$")
_WHOLE_NODE_READ_RE = re.compile(r"^MATCH \(n:(?P<label>\w+) \{id: \$(?P<param>\w+)\}\) RETURN n$")
_PROVENANCE_READ_RE = re.compile(
    r"^MATCH \(r:RegulatoryInstrument \{id: \$regulatory_instrument_id\}\)-\[e:(?P<rel>\w+)\]->"
    r"\(n:(?P<label>\w+)\) RETURN n\.id, e\.(?P<prop>\w+)$"
)
_EDGE_READ_RE = re.compile(
    r"^MATCH \(s:(?P<source_label>\w+)\)-\[:(?P<rel>\w+)\]->\(t:(?P<target_label>\w+)\) "
    r"RETURN s\.id, t\.id$"
)
_NODE_READ_RE = re.compile(
    r"^MATCH \(n:(?P<label>\w+)\)(?P<filter> WHERE n\.status = 'approved')? "
    r"RETURN (?P<cols>n\.\w+(?:, n\.\w+)*)$"
)
# Restore's unfiltered, whole-node governance read (`MATCH (n:Policy) RETURN n`).
_ALL_NODES_READ_RE = re.compile(r"^MATCH \(n:(?P<label>\w+)\) RETURN n$")
_VIVIFY_QUERY = "MATCH (n) WHERE false RETURN n"


class _FakeStagedGraph:
    """A generic, mutable in-memory graph store standing in for one
    FalkorDB-selected staged key (`stage_graph`'s `{short}_native`/
    `{short}_baseline` legs).

    Populated FOR REAL by `ps_service.restore.populate.populate_graph`'s two
    generic write templates (`UNWIND $rows AS row CREATE (n:{label}) SET n =
    row` / the matching edge `MERGE`), and read back FOR REAL by
    `ps_service.company_merge.graph_reader.read_baseline_graph`'s twenty-two
    fixed-literal read queries -- every one of which follows one of four
    regular shapes (a node-column projection, the whole-node RegulatoryInstrument
    read, a bare two-column edge read, or a RegulatoryInstrument-anchored
    provenance-edge read), so one regex-driven dispatcher answers all of
    them generically instead of hand-listing per-label branches. Not a
    general Cypher engine -- recognizes exactly the query shapes these two
    real modules issue, the same "structural fake, not a mock" precedent
    `_FakeBaselineGraph` (`test_restore_instrument_classification_
    passthrough.py`) already established, just backed by generically-
    populated tables instead of constructor-supplied rows.
    """

    def __init__(self) -> None:
        self._nodes: dict[str, dict[str, dict[str, object]]] = {}
        self._edges: dict[tuple[str, str, str], list[tuple[str, str, dict[str, object]]]] = {}

    def query(self, q: str, params: dict[str, object] | None = None) -> _FakeQueryResult:
        params = params or {}
        if q == _VIVIFY_QUERY:
            return _FakeQueryResult([])
        if match := _CREATE_NODE_RE.search(q):
            label = match.group("label")
            table = self._nodes.setdefault(label, {})
            for row in cast("list[dict[str, object]]", params["rows"]):
                table[cast("str", row["id"])] = dict(row)
            return _FakeQueryResult([])
        if match := _MERGE_EDGE_RE.search(q):
            key = (match.group("rel"), match.group("source_label"), match.group("target_label"))
            bucket = self._edges.setdefault(key, [])
            for row in cast("list[dict[str, object]]", params["rows"]):
                bucket.append(
                    (
                        cast("str", row["source_id"]),
                        cast("str", row["target_id"]),
                        dict(cast("dict[str, object]", row["properties"])),
                    )
                )
            return _FakeQueryResult([])
        if match := _COUNT_RE.match(q):
            return _FakeQueryResult([[len(self._nodes.get(match.group("label"), {}))]])
        if match := _WHOLE_NODE_READ_RE.match(q):
            row = self._nodes.get(match.group("label"), {}).get(
                cast("str", params[match.group("param")])
            )
            if row is None:
                return _FakeQueryResult([])
            return _FakeQueryResult([[_FakeRegulatoryInstrumentNode(dict(row))]])
        if match := _PROVENANCE_READ_RE.match(q):
            # `_edges` is keyed (rel, source_label, target_label); provenance
            # edges are always sourced from RegulatoryInstrument.
            key = (match.group("rel"), "RegulatoryInstrument", match.group("label"))
            wanted_source = cast("str", params["regulatory_instrument_id"])
            prop = match.group("prop")
            return _FakeQueryResult(
                [
                    [target_id, edge_properties.get(prop)]
                    for source_id, target_id, edge_properties in self._edges.get(key, [])
                    if source_id == wanted_source
                ]
            )
        if match := _EDGE_READ_RE.match(q):
            key = (match.group("rel"), match.group("source_label"), match.group("target_label"))
            return _FakeQueryResult(
                [
                    [source_id, target_id]
                    for source_id, target_id, _props in self._edges.get(key, [])
                ]
            )
        if match := _ALL_NODES_READ_RE.match(q):
            return _FakeQueryResult(
                [
                    [_FakeRegulatoryInstrumentNode(dict(row))]
                    for row in self._nodes.get(match.group("label"), {}).values()
                ]
            )
        if match := _NODE_READ_RE.match(q):
            label = match.group("label")
            approved_only = bool(match.group("filter"))
            columns = [c.split(".", 1)[1] for c in match.group("cols").split(", ")]
            rows: list[object] = []
            for row in self._nodes.get(label, {}).values():
                if approved_only and row.get("status") != "approved":
                    continue
                rows.append([row.get(column) for column in columns])
            return _FakeQueryResult(rows)
        raise AssertionError(f"unexpected query issued: {q!r}")


class _FakeSingleTenantGraph:
    """Answers Capability/Policy existing-canonical-index reads and every
    `graph_writer` write query `_run_baseline_merge` issues against the
    single-tenant/snapshot graph -- mirrors `test_restore_instrument_
    classification_passthrough.py`'s own `_FakeSingleTenantGraph` exactly
    (duplicated per this test suite's per-component fake convention), plus
    a `.copy()` (`GRAPH.COPY`) method that file never needed: its tests call
    `_run_baseline_merge` directly, bypassing `staging.
    stage_and_finalize_policy_system_leg`'s own `snapshot_single_tenant`
    step, which this file's tests -- running the REAL staging orchestration
    -- do not.
    """

    def __init__(
        self,
        *,
        registry: dict[str, object] | None = None,
        capability_rows: list[object] | None = None,
        policy_rows: list[object] | None = None,
        practice_area_rows: list[object] | None = None,
        risk_path_rows: list[object] | None = None,
    ) -> None:
        self._registry = registry
        self._capabilities: dict[str, list[object]] = {}
        for row in capability_rows or []:
            row_list = list(cast("list[object]", row))
            self._capabilities[cast("str", row_list[0])] = row_list
        self._policies: dict[str, list[object]] = {}
        for row in policy_rows or []:
            row_list = list(cast("list[object]", row))
            self._policies[cast("str", row_list[0])] = row_list
        self._standards: dict[str, list[object]] = {}
        self._controls: dict[str, list[object]] = {}
        self._practice_areas: dict[str, dict[str, object]] = {}
        for row in practice_area_rows or []:
            row_list = list(cast("list[object]", row))
            self._practice_areas[cast("str", row_list[0])] = dict(
                cast("dict[str, object]", row_list[1])
            )
        self._risk_paths: dict[str, dict[str, object]] = {}
        for row in risk_path_rows or []:
            row_list = list(cast("list[object]", row))
            self._risk_paths[cast("str", row_list[0])] = dict(
                cast("dict[str, object]", row_list[1])
            )
        self.calls: list[object] = []

    def query(self, q: str, params: dict[str, object] | None = None) -> _FakeQueryResult:
        self.calls.append((q, params))
        if "MERGED_INTO" in q or "(m:Merged" in q:  # no tombstones/markers
            return _FakeQueryResult([])
        if "(n:Capability) RETURN n.id, n.name, n.embedding" in q:
            return _FakeQueryResult([list(row) for row in self._capabilities.values()])
        if "-[:DEFINES]->(n:Role) RETURN n.id, n.name, n.embedding" in q:
            return _FakeQueryResult([])  # the instrument defines no Role yet
        if "(n:Policy) RETURN n.id, n.title, n.embedding" in q:
            return _FakeQueryResult([list(row) for row in self._policies.values()])
        if "MERGE (n:Standard {id: $id}) ON CREATE SET n += $properties" in q:
            self._set(self._standards, params, "title")
            return _FakeQueryResult([])
        if "MERGE (n:Control {id: $id}) ON CREATE SET n += $properties" in q:
            self._set(self._controls, params, "title")
            return _FakeQueryResult([])
        if "MERGE (n:Capability {id: $id}) ON CREATE SET" in q:
            self._mint(self._capabilities, params, "name")
            return _FakeQueryResult([])
        if "MERGE (n:Policy {id: $id}) ON CREATE SET" in q:
            self._mint(self._policies, params, "title")
            return _FakeQueryResult([])
        if "MERGE (n:PracticeArea {id: $id}) ON CREATE SET" in q:
            self._mint_properties(self._practice_areas, params)
            return _FakeQueryResult([])
        if "MERGE (n:RiskPath {id: $id}) ON CREATE SET" in q:
            self._mint_properties(self._risk_paths, params)
            return _FakeQueryResult([])
        if "MATCH (n:Capability {id: $id}) WHERE n.embedding IS NULL" in q:
            self._backfill(self._capabilities, params)
            return _FakeQueryResult([])
        if "MATCH (n:Policy {id: $id}) WHERE n.embedding IS NULL" in q:
            self._backfill(self._policies, params)
            return _FakeQueryResult([])
        if q == ANY_LABEL_EXISTENCE_READ:
            assert params is not None
            requested_ids = cast("list[str]", params["ids"])
            known_ids = (
                set(self._capabilities)
                | set(self._policies)
                | set(self._standards)
                | set(self._controls)
                | set(self._practice_areas)
                | set(self._risk_paths)
            )
            return _FakeQueryResult([[rid] for rid in requested_ids if rid in known_ids])
        return _FakeQueryResult([[0]])  # any other write (RegulatoryInstrument, edges, ...)

    def copy(self, clone: str) -> object:
        """`GRAPH.COPY` stand-in: snapshot this graph's full state under `clone`.

        Registers the clone into the shared registry `_FakeStagingFalkorDB`
        passed at construction, so a later `db.select_graph(clone)` returns
        this same snapshot object -- `stage_and_finalize_policy_system_leg`'s
        own `snapshot_single_tenant` -> `run_offline_merge(snapshot_name)` ->
        `select_company_merge_graph(db, snapshot_name)` call chain.
        """
        snapshot = _FakeSingleTenantGraph(
            registry=self._registry,
            capability_rows=[list(row) for row in self._capabilities.values()],
            policy_rows=[list(row) for row in self._policies.values()],
            practice_area_rows=[[pid, dict(props)] for pid, props in self._practice_areas.items()],
            risk_path_rows=[[rid, dict(props)] for rid, props in self._risk_paths.items()],
        )
        snapshot._standards = dict(self._standards)  # same-class internal copy
        snapshot._controls = dict(self._controls)  # same-class internal copy
        if self._registry is not None:
            self._registry[clone] = snapshot
        return snapshot

    def _set(
        self, table: dict[str, list[object]], params: dict[str, object] | None, text_key: str
    ) -> None:
        assert params is not None
        node_id = cast("str", params["id"])
        properties = cast("dict[str, object]", params["properties"])
        table[node_id] = [node_id, properties.get(text_key), properties.get("embedding")]

    def _mint(
        self, table: dict[str, list[object]], params: dict[str, object] | None, text_key: str
    ) -> None:
        assert params is not None
        node_id = cast("str", params["id"])
        if node_id in table:
            return
        properties = cast("dict[str, object]", params["properties"])
        table[node_id] = [node_id, properties.get(text_key), properties.get("embedding")]

    def _mint_properties(
        self, table: dict[str, dict[str, object]], params: dict[str, object] | None
    ) -> None:
        assert params is not None
        node_id = cast("str", params["id"])
        if node_id in table:
            return
        properties = cast("dict[str, object]", params["properties"])
        table[node_id] = dict(properties)

    def _backfill(self, table: dict[str, list[object]], params: dict[str, object] | None) -> None:
        assert params is not None
        node_id = cast("str", params["id"])
        row = table.get(node_id)
        if row is None or row[2] is not None:
            return
        row[2] = params["embedding"]


class _FakeWatchablePipeline:
    """Satisfies `_WatchablePipeline` structurally: a single-writer fake, so
    `watch()` never observes a conflicting change and `execute()` always
    succeeds -- these tests exercise the SUCCESS paths only (concurrency-
    retry itself is already proven live by `test_restore_instrument_
    concurrency_live.py`).
    """

    def __init__(self, registry: dict[str, object]) -> None:
        self._registry = registry
        self._queued: list[tuple[str, str]] = []

    def watch(self, *names: str) -> None:
        del names

    def multi(self) -> None:
        pass

    def rename(self, src: str, dst: str) -> object:
        self._queued.append((src, dst))
        return None

    def execute(self) -> list[object]:
        for src, dst in self._queued:
            self._registry[dst] = self._registry.pop(src)
        self._queued = []
        return []

    def reset(self) -> None:
        self._queued = []


class _FakeRawConnection:
    """Satisfies `_RawGraphConnection` structurally, backed by the same
    registry `_FakeStagingFalkorDB.select_graph` reads/writes -- so a
    `RENAME` (finalize) or `DELETE` (discard-on-failure) is a real mutation
    of the same in-memory graph-key store every `select_graph` call sees.
    """

    def __init__(self, registry: dict[str, object]) -> None:
        self._registry = registry

    def rename(self, src: str, dst: str) -> bool:
        self._registry[dst] = self._registry.pop(src)
        return True

    def delete(self, *names: str) -> int:
        deleted = 0
        for name in names:
            if name in self._registry:
                del self._registry[name]
                deleted += 1
        return deleted

    def pipeline(self, *, transaction: bool = True) -> _FakeWatchablePipeline:
        del transaction
        return _FakeWatchablePipeline(self._registry)


class _FakeStagingFalkorDB:
    """The `db: FalkorDB` stand-in for these tests: a real (in-memory) graph-
    key registry, so `stage_graph`/`stage_and_finalize_policy_system_leg`/
    `_run_baseline_merge`/`raw_connection` all run unmocked against it.
    """

    def __init__(self, single_tenant_graph_name: str) -> None:
        self._graphs: dict[str, object] = {}
        self._graphs[single_tenant_graph_name] = _FakeSingleTenantGraph(registry=self._graphs)
        self.connection = _FakeRawConnection(self._graphs)

    def select_graph(self, name: str) -> object:
        if name not in self._graphs:
            self._graphs[name] = _FakeStagedGraph()
        return self._graphs[name]


def _default_open_db_stub(config: ServiceConfig) -> FalkorDB:
    """The `open_db` boundary's own default: a real, in-memory FalkorDB stand-in.

    A bare placeholder object would only be viable if the staging/merge/finalize
    collaborators underneath it (`stage_graph`/`stage_and_finalize_policy_system_leg`/
    `raw_connection`) were monkeypatched into raw no-op stubs; instead this is a real,
    stateful in-memory FalkorDB-shaped test-data builder (`_FakeStagingFalkorDB` above),
    as in `tests/restore/test_restore_instrument_audit_log.py`. This default means every
    scenario that reaches this far now drives the REAL `stage_graph`/`stage_and_finalize_
    policy_system_leg`/`raw_connection` -- a real `GRAPH.COPY` snapshot and a real
    WATCH-guarded `RENAME` finalize against this in-memory graph-key registry, not a scripted
    no-op. The fake is seeded under `POLICY_SYSTEM`, the key name the
    default configuration makes the real orchestration look it up by. A fresh instance is
    built per call, matching the once-per-tool-call cardinality `dependencies.open_db(config)`
    is actually invoked at.
    """
    del config
    return cast("FalkorDB", _FakeStagingFalkorDB(POLICY_SYSTEM))


def _use_fake_restore_infra(
    monkeypatch: pytest.MonkeyPatch,
    transport: CuratedSourceTransport,
    *,
    open_db: Callable[[ServiceConfig], FalkorDB] | None = None,
    fetch_artifact_override: FetchArtifactCall | None = None,
    fetch_catalog_override: FetchCatalogCall | None = None,
    resolve_effective_source: Callable[[ServiceConfig], EffectiveCatalogSource] | None = None,
) -> None:
    """Patch only the narrowed fetch/resolve/open_db boundary; the real factory wires the
    real `restore_instrument` business logic.

    Targets `ps_service.api.restore_orchestration.build_default_restore_from_catalog_infra`
    -- the approved-boundary entry in
    `scripts/approved-mock-boundaries.yaml` -- so
    `build_default_restore_from_catalog_dependencies()`'s own, unpatched call (`mcp_server.py`'s
    one call site makes it with zero arguments) still wires the real, shipped
    `restore_instrument`; only the curated-content fetch/effective-source-resolution/FalkorDB
    boundary beneath it is substituted. `open_db` defaults to `_default_open_db_stub` -- a real,
    stateful FalkorDB stand-in, not an inert placeholder -- so every
    caller of this function gets a working staging/merge/finalize path for free unless it
    supplies its own `open_db` (e.g. to prove the boundary is never opened, or to force a
    connection failure).
    """
    infra = CatalogRestoreInfra(
        fetch_artifact=fetch_artifact_override or _fetch_artifact_through(transport),
        fetch_catalog=fetch_catalog_override or _fetch_catalog_through(transport),
        resolve_effective_source=resolve_effective_source or _resolve_effective_source_stub,
        open_db=open_db or _default_open_db_stub,
    )
    monkeypatch.setattr(
        "ps_service.api.restore_orchestration.build_default_restore_from_catalog_infra",
        lambda: infra,
    )


def _text(result: CallToolResult) -> str:
    block = result.content[0]
    assert isinstance(block, TextContent)
    return block.text


def _call_restore_instrument(instrument_id: str = _INSTRUMENT_ID) -> CallToolResult:
    result = asyncio.run(
        _server().call_tool("restore-instrument", {"instrument_id": instrument_id})
    )
    assert isinstance(result, CallToolResult)
    return result


def _set_merge_threshold(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PS_COMPANYMERGE_CAPABILITY_MERGE_THRESHOLD", "0.83")
    monkeypatch.setenv("PS_COMPANYMERGE_CAPABILITY_REVIEW_THRESHOLD", str(REVIEW_THRESHOLD))
    monkeypatch.setenv("PS_COMPANYMERGE_ROLE_REVIEW_THRESHOLD", str(ROLE_REVIEW_THRESHOLD))


@pytest.fixture(name="audit_store", autouse=True)
def _audit_store_fixture(monkeypatch: pytest.MonkeyPatch) -> InMemoryAuditStore:  # pyright: ignore[reportUnusedFunction]  # autouse + injected by name
    """Every restore writes `instrument.restore` rows: keep them off Postgres."""
    store = InMemoryAuditStore()
    _override(monkeypatch, audit_store_factory=audit_store_factory(store))
    return store


@contextlib.contextmanager
def _verified_actor(*, sub: str, iss: str) -> Generator[None]:
    """Bind a verified `AccessToken` onto the MCP SDK's auth contextvar (near-miss idiom)."""
    access_token = AccessToken(
        token="test-token", client_id="test-client", scopes=[], subject=sub, claims={"iss": iss}
    )
    token = auth_context_var.set(AuthenticatedUser(access_token))
    try:
        yield
    finally:
        auth_context_var.reset(token)


def _restore_log_lines(all_lines: list[dict[str, object]]) -> list[dict[str, object]]:
    return [
        line
        for line in all_lines
        if line.get("component") == "restore" and line.get("action") == "restore_instrument"
    ]


def _mcp_log_lines(all_lines: list[dict[str, object]]) -> list[dict[str, object]]:
    return [
        line
        for line in all_lines
        if line.get("component") == "mcp_interface" and line.get("action") == "restore-instrument"
    ]


# --- happy path ----------------------------------------------------


def test_happy_path_returns_accepted_response_shape_and_logs_no_principal(
    monkeypatch: pytest.MonkeyPatch, read_lines: ReadLines
) -> None:
    """The returned `instrument_id`/`stages` match
    `RestorationAcceptedResponse`'s own field-for-field shape. Also asserts the
    `mcp_interface` started/succeeded log pair shares one run id and carries no
    caller identity (restore half only; other tests prove the
    failed-call case and the real-bearer-token case).
    """
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    emitter = configure()
    _use_fake_restore_infra(monkeypatch, _valid_transport())

    result = _call_restore_instrument()

    assert result.is_error is False
    body = json.loads(_text(result))
    assert body["instrument_id"] == _INSTRUMENT_ID
    assert [s["stage"] for s in body["stages"]] == [
        "verified",
        "staged",
        "merged_and_finalized",
    ]

    emitter.flush()
    all_lines = read_lines(resolve_default_log_path())
    mcp_lines = _mcp_log_lines(all_lines)
    assert [line["outcome"] for line in mcp_lines] == ["started", "succeeded"]
    assert all(line["run_id"] for line in mcp_lines)
    assert len({line["run_id"] for line in mcp_lines}) == 1
    for line in mcp_lines:
        assert "principal" not in line


def test_happy_path_fetches_the_artifact_from_the_curated_source_not_a_local_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The fake `fetch_artifact` HTTP transport was hit for exactly
    `manifest.json`/`baseline.json`/`native.json` under the instrument's own
    path -- proving the fetch, not a local `catalog_repo` read, supplied the
    artifact (no local-machine dependency).
    """
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    configure()
    transport = _valid_transport()
    _use_fake_restore_infra(monkeypatch, transport)

    result = _call_restore_instrument()

    assert result.is_error is False
    requested_filenames = {req.full_url.rsplit("/", 1)[-1] for req in transport.requests}
    assert requested_filenames == {"catalog.json", "manifest.json", "baseline.json", "native.json"}
    for req in transport.requests:
        if req.full_url.endswith("catalog.json"):
            continue
        assert f"/{_INSTRUMENT_ID}/" in req.full_url


# --- case-insensitive instrument_id resolution against the catalog -------


def test_lowercase_instrument_id_resolves_and_fetches_the_canonical_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`cra-1.0` resolves against the catalog's `CRA-1.0` and fetches under it."""
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    configure()
    transport = _valid_transport()
    _use_fake_restore_infra(monkeypatch, transport)

    result = _call_restore_instrument("cra-1.0")

    assert result.is_error is False
    body = json.loads(_text(result))
    assert body["instrument_id"] == _INSTRUMENT_ID
    requested_urls = [req.full_url for req in transport.requests]
    assert any(f"/{_INSTRUMENT_ID}/manifest.json" in url for url in requested_urls)
    assert not any("/cra-1.0/" in url for url in requested_urls)


def test_catalog_fetch_failure_surfaces_as_the_existing_curated_source_unavailable_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A `catalog.json` fetch failure is the same error, not a masked case error."""
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    configure()
    _use_fake_restore_infra(monkeypatch, FakeFailingCuratedSourceTransport())

    result = _call_restore_instrument()

    assert result.is_error is False
    assert _text(result).startswith("error[")
    assert "connection refused" in _text(result)


def test_audit_delegate_receives_the_canonical_id_not_the_callers_spelling(
    monkeypatch: pytest.MonkeyPatch, read_lines: ReadLines
) -> None:
    """The real restore delegate's own audit log entries carry the canonical id."""
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    emitter = configure()
    _use_fake_restore_infra(monkeypatch, _valid_transport())

    result = _call_restore_instrument("cra-1.0")

    assert result.is_error is False
    emitter.flush()
    restore_lines = _restore_log_lines(read_lines(resolve_default_log_path()))
    assert all(line.get("entity_id") == _INSTRUMENT_ID for line in restore_lines)


_AMBIGUOUS_CATALOG_ENTRIES: list[dict[str, object]] = [
    _VALID_CATALOG_ENTRY,
    {**_VALID_CATALOG_ENTRY, "instrument_id": _INSTRUMENT_ID.lower()},
]


def _ambiguous_transport() -> FakeCuratedArtifactTransport:
    return FakeCuratedArtifactTransport(
        {
            "catalog.json": json.dumps(_AMBIGUOUS_CATALOG_ENTRIES).encode("utf-8"),
            "manifest.json": json.dumps(_manifest()).encode("utf-8"),
            "baseline.json": _EMPTY_GRAPH_BYTES,
            "native.json": _EMPTY_GRAPH_BYTES,
        }
    )


def test_ambiguous_case_collision_is_rejected_naming_both_colliding_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two catalog entries differing only by case -> an `error: ` string naming both."""
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    configure()
    transport = _ambiguous_transport()
    _use_fake_restore_infra(monkeypatch, transport)

    result = _call_restore_instrument("cra-1.0")

    assert result.is_error is False
    text = _text(result)
    assert text.startswith("error[")
    assert _INSTRUMENT_ID in text
    assert _INSTRUMENT_ID.lower() in text
    requested_filenames = {req.full_url.rsplit("/", 1)[-1] for req in transport.requests}
    assert requested_filenames == {"catalog.json"}


_NO_MATCH_CATALOG_ENTRIES: list[dict[str, object]] = [
    _VALID_CATALOG_ENTRY,
    {
        **_VALID_CATALOG_ENTRY,
        "instrument_id": "GDPR-1.0",
        "celex": "32016R0679",
        "title": "General Data Protection Regulation",
        "short_name": "GDPR",
    },
]


def _no_match_transport() -> FakeCuratedArtifactTransport:
    return FakeCuratedArtifactTransport(
        {
            "catalog.json": json.dumps(_NO_MATCH_CATALOG_ENTRIES).encode("utf-8"),
            "manifest.json": json.dumps(_manifest()).encode("utf-8"),
            "baseline.json": _EMPTY_GRAPH_BYTES,
            "native.json": _EMPTY_GRAPH_BYTES,
        }
    )


def test_no_catalog_match_in_any_case_is_rejected_naming_the_closest_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No catalog entry matches any case -> an `error: ` string naming the closest id."""
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    configure()
    transport = _no_match_transport()
    _use_fake_restore_infra(monkeypatch, transport)

    result = _call_restore_instrument("cra-9.9")

    assert result.is_error is False
    text = _text(result)
    assert text.startswith("error[")
    assert _INSTRUMENT_ID in text
    requested_filenames = {req.full_url.rsplit("/", 1)[-1] for req in transport.requests}
    assert requested_filenames == {"catalog.json"}


def test_happy_path_calls_the_restore_delegate_with_the_mcp_caller_label_as_actor(
    monkeypatch: pytest.MonkeyPatch, read_lines: ReadLines
) -> None:
    """The REAL `restore_instrument`'s own log entries carry `caller` equal to the fixed MCP
    caller label `mcp`, never a caller identity -- a stronger proof than a fake delegate's
    own recorded kwarg, since it proves the label genuinely reached the real function's own
    logging, not just a spy.
    """
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    emitter = configure()
    _use_fake_restore_infra(monkeypatch, _valid_transport())

    result = _call_restore_instrument()

    assert result.is_error is False
    emitter.flush()
    restore_lines = _restore_log_lines(read_lines(resolve_default_log_path()))
    assert [line["outcome"] for line in restore_lines] == ["started", "succeeded"]
    assert all(line.get("caller") == "mcp" for line in restore_lines)
    assert all(LOCAL_TEST_PRINCIPAL_ID not in json.dumps(line) for line in restore_lines)


# --- validation  ------------------------


def test_malformed_instrument_id_is_rejected_at_the_schema_layer_before_the_body_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The combined `Field(pattern=...)` +
    `AfterValidator(_reject_path_traversal_segment)` schema (see
    `mcp_server.py`'s own comment on why this is two validators, not one
    regex: pydantic-core's regex backend has no look-around support) rejects
    a leading hyphen, a forward slash, and two `".."`-containing values --
    the same cases `test_parser.py`'s own `_instrument_id_type` tests cover
    -- before `restore-instrument`'s body ever runs (the fetch transport
    below is never called). A bare in-process `server.call_tool` (this
    module's own convention throughout) propagates that schema rejection as
    a raised `ToolError`, not a returned `CallToolResult(is_error=True)` --
    confirmed by reading `MCPServer.call_tool`'s own body, which skips the
    `_handle_call_tool` wire-level handler's `except Exception ->
    CallToolResult` translation that a real transport call goes through.
    """
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    configure()

    class _NeverCalledTransport:
        def __call__(self, request: urllib.request.Request, /, *, timeout: float) -> NoReturn:
            _ = (request, timeout)
            message = "must not be called for a schema-rejected call"
            raise AssertionError(message)

    _use_fake_restore_infra(monkeypatch, _NeverCalledTransport())

    for bad_instrument_id in ("-leading-hyphen", "has/slash", "../etc/passwd", "a/../b"):
        with pytest.raises(ToolError):
            _call_restore_instrument(bad_instrument_id)


# --- Auth infra: mirrors test_get_catalog_listing_tool.py's/
# test_ingest_regulation_tool.py's own pattern exactly ------------------------


def _auth_context(provider: MockOidcProvider) -> AuthContext:
    return AuthContext(
        issuer=provider.issuer,
        audience="ps-service",
        cli_client_id=None,
        scopes=(),
        jwks_uri=provider.jwks_uri,
        allowed_algorithms=_ALLOWED_ALGORITHMS,
    )


def _authenticated_test_client(*, auth_context: AuthContext, host: str = "127.0.0.1") -> TestClient:
    """A `TestClient` over the real, auth-armed `build_streamable_http_app`.

    Mirrors `test_get_catalog_listing_tool.py`'s/`test_ingest_regulation_tool
    .py`'s own `_authenticated_test_client` exactly -- this module's
    real-token tests drive `restore-instrument` (not `run-cypher`) through the same
    genuinely auth-enforcing mounted app, never the bypass-shaped one every
    other test in this module builds via a bare `server.call_tool`.
    """
    verifier = PsTokenVerifier(auth_context)
    mcp_asgi_app = build_streamable_http_app(
        server=_server(), host=host, verifier=verifier, auth_context=auth_context
    )

    @contextlib.asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncGenerator[None]:
        async with mcp_asgi_app.router.lifespan_context(mcp_asgi_app):
            yield

    wrapper_app = Starlette(lifespan=lifespan)
    wrapper_app.mount(MCP_HTTP_MOUNT_PATH, mcp_asgi_app)
    return TestClient(wrapper_app, base_url=_BASE_URL)


def _sse_result_text(response_text: str) -> str:
    """Extract the tool call's text content out of an SSE-formatted response body."""
    for line in response_text.splitlines():
        if line.startswith("data:"):
            payload = json.loads(line.removeprefix("data:").strip())
            result = cast("dict[str, object]", payload["result"])
            content = cast("list[object]", result["content"])
            block = cast("dict[str, object]", content[0])
            text = block["text"]
            assert isinstance(text, str)
            return text
    msg = f"no 'data:' line found in SSE body: {response_text!r}"
    raise AssertionError(msg)


def _call_restore_instrument_over_http(client: TestClient, *, token: str) -> str:
    """Drive `restore-instrument` through the real mounted transport with a
    bearer token: `initialize` -> `notifications/initialized` -> `tools/call`,
    the same JSON-RPC sequence `test_mcp_auth.py` already establishes.
    """
    init_response = client.post(
        f"{MCP_HTTP_MOUNT_PATH}/",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {
                    "name": "test-restore-instrument-auth-client",
                    "version": "0.0.1",
                },
            },
        },
        headers={"Accept": _JSON_RPC_ACCEPT, "Authorization": f"Bearer {token}"},
    )
    assert init_response.status_code == 200
    session_id = init_response.headers["mcp-session-id"]

    notified = client.post(
        f"{MCP_HTTP_MOUNT_PATH}/",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        headers={
            "Accept": _JSON_RPC_ACCEPT,
            "Authorization": f"Bearer {token}",
            "mcp-session-id": session_id,
        },
    )
    assert notified.status_code == 202

    call_response = client.post(
        f"{MCP_HTTP_MOUNT_PATH}/",
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "restore-instrument",
                "arguments": {"instrument_id": _INSTRUMENT_ID},
            },
        },
        headers={
            "Accept": _JSON_RPC_ACCEPT,
            "Authorization": f"Bearer {token}",
            "mcp-session-id": session_id,
        },
    )
    assert call_response.status_code == 200
    return _sse_result_text(call_response.text)


def _grant_compliance_officer(
    monkeypatch: pytest.MonkeyPatch, *, subject: str, issuer: str
) -> None:
    """Seed a `ComplianceOfficer` grant for `(subject, issuer)` on a fake store,
    installed as the test server's `role_store_factory`.

    The real-verified-token test below proves principal/actor threading, not
    authorization -- without this, the authz gate denies it, since the token's own
    subject holds no grant on the real store, which itself is unreachable in
    this test environment (`PS_STATE_POSTGRES_HOST` unset) and would
    otherwise fail closed. Mirrors `test_catalog_source_authz_gate.py`'s own
    `_fake_store_factory` pattern.
    """
    store = FakeAccessRoleStore()
    store.grant(
        actor=(subject, issuer), target=(subject, issuer), access_role=AccessRole.COMPLIANCE_OFFICER
    )

    def _factory(_config: object, **_kwargs: object) -> object:
        return store

    _override(monkeypatch, role_store_factory=_factory)


def test_real_verified_token_call_logs_no_principal_and_the_delegate_gets_the_mcp_caller_label(
    monkeypatch: pytest.MonkeyPatch, mock_oidc_provider: MockOidcProvider, read_lines: ReadLines
) -> None:
    """Under a real, verified bearer token -- driven through
    the actual mounted Streamable HTTP transport, mirroring
    `test_get_catalog_listing_tool.py`'s own pattern, never a bare in-process
    `server.call_tool` -- the `mcp_interface` log entries carry no `principal`
    and not the token's `sub`, while the real `restore_instrument`'s own
    entries carry the fixed MCP caller label `mcp` as `caller` and the `sub`
    in none of them.

    The caller must also hold `ComplianceOfficer` because this
    tool is gated, so `_grant_compliance_officer` seeds that grant for this
    token's own `(sub, iss)` -- orthogonal to what this test itself proves.
    """
    _set_merge_threshold(monkeypatch)
    emitter = configure()
    auth_context = _auth_context(mock_oidc_provider)
    token_sub = "user-restore-42"
    token = mock_oidc_provider.mint_token(sub=token_sub)
    _grant_compliance_officer(monkeypatch, subject=token_sub, issuer=auth_context.issuer)
    _use_fake_restore_infra(monkeypatch, _valid_transport())

    with _authenticated_test_client(auth_context=auth_context) as client:
        result_text = _call_restore_instrument_over_http(client, token=token)

    body = json.loads(result_text)
    assert body["instrument_id"] == _INSTRUMENT_ID

    emitter.flush()
    all_lines = read_lines(resolve_default_log_path())
    mcp_lines = _mcp_log_lines(all_lines)
    assert [line["outcome"] for line in mcp_lines] == ["started", "succeeded"]
    assert all("principal" not in line for line in mcp_lines)
    assert all(token_sub not in json.dumps(line) for line in mcp_lines)

    restore_lines = _restore_log_lines(all_lines)
    assert [line["outcome"] for line in restore_lines] == ["started", "succeeded"]
    assert all(line.get("caller") == "mcp" for line in restore_lines)
    assert all(token_sub not in json.dumps(line) for line in restore_lines)


def _internal_policy_transport() -> FakeCuratedArtifactTransport:
    """An internal-source artifact whose baseline and native legs each carry one Policy."""
    graph_bytes = to_json_bytes(
        SerializedGraph(
            nodes=(
                SerializedNode(
                    label="RegulatoryInstrument",
                    properties={"id": _INSTRUMENT_ID, "title": "Engineering Practices"},
                ),
                SerializedNode(
                    label="Policy",
                    properties={"id": "pol_a", "title": "Access Policy", "status": "draft"},
                ),
            ),
            edges=(),
        )
    )
    manifest = _manifest(
        source_type="internal",
        celex=None,
        jurisdiction=None,
        baseline_sha256=checksum_bytes(graph_bytes),
        native_sha256=checksum_bytes(graph_bytes),
    )
    return FakeCuratedArtifactTransport(
        {
            "catalog.json": json.dumps([_VALID_CATALOG_ENTRY]).encode("utf-8"),
            "manifest.json": json.dumps(manifest).encode("utf-8"),
            "baseline.json": graph_bytes,
            "native.json": graph_bytes,
        }
    )


def _restored_policy_owner() -> tuple[object, object]:
    """The `(owner_subject, owner_issuer)` the restore wrote onto the Policy in `policy_system`.

    Read from the process gateway's `policy_system` graph (what the restore's group applied), not
    from any statement text.
    """
    graph = installed_process_gateway().rig.graphs.open(POLICY_SYSTEM)
    policies = [props for (label, _node_id), props in graph.nodes.items() if label == "Policy"]
    assert len(policies) == 1
    return policies[0]["owner_subject"], policies[0]["owner_issuer"]


def test_verified_token_caller_becomes_the_owner_of_restored_drafts(
    monkeypatch: pytest.MonkeyPatch, mock_oidc_provider: MockOidcProvider
) -> None:
    """The token's `(sub, iss)` ends up as the Policy's owner."""
    _set_merge_threshold(monkeypatch)
    configure()
    auth_context = _auth_context(mock_oidc_provider)
    token_sub = "user-restore-owner"
    token = mock_oidc_provider.mint_token(sub=token_sub)
    _grant_compliance_officer(monkeypatch, subject=token_sub, issuer=auth_context.issuer)
    _use_fake_restore_infra(monkeypatch, _internal_policy_transport())

    with _authenticated_test_client(auth_context=auth_context) as client:
        _call_restore_instrument_over_http(client, token=token)

    assert _restored_policy_owner() == (token_sub, auth_context.issuer)


def test_local_test_bypass_caller_owns_restored_drafts_as_the_bypass_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With the bypass active and no token, the bypass identity owns the drafts."""
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    configure()
    _use_fake_restore_infra(monkeypatch, _internal_policy_transport())

    result = _call_restore_instrument()

    assert result.is_error is False
    assert _restored_policy_owner() == (LOCAL_TEST_PRINCIPAL_ID, LOCAL_TEST_PRINCIPAL_ID)


def test_local_test_bypass_call_logs_no_principal_when_no_token_is_presented(
    monkeypatch: pytest.MonkeyPatch, read_lines: ReadLines
) -> None:
    """With no bearer token presented at all (a bare in-process
    `server.call_tool`) and the local-test bypass active, the `mcp_interface`
    log entries carry no `principal` and not `LOCAL_TEST_PRINCIPAL_ID`,
    mirroring `test_get_catalog_listing_tool.py`'s identically-purposed test.
    """
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    emitter = configure()
    _use_fake_restore_infra(monkeypatch, _valid_transport())

    result = _call_restore_instrument()

    assert result.is_error is False
    emitter.flush()
    mcp_lines = _mcp_log_lines(read_lines(resolve_default_log_path()))
    assert mcp_lines
    assert all("principal" not in line for line in mcp_lines)
    assert all(LOCAL_TEST_PRINCIPAL_ID not in json.dumps(line) for line in mcp_lines)


def test_failed_call_under_a_real_verified_token_logs_no_principal(
    monkeypatch: pytest.MonkeyPatch, mock_oidc_provider: MockOidcProvider, read_lines: ReadLines
) -> None:
    """A FAILED call -- a real checksum-mismatched artifact -- carries no `principal` and not
    the token's `sub` on its `outcome="failed"` `mcp_interface` log entry, as the
    succeeded-call case proven above does.
    """
    _set_merge_threshold(monkeypatch)
    emitter = configure()
    auth_context = _auth_context(mock_oidc_provider)
    token_sub = "user-restore-failed-7"
    token = mock_oidc_provider.mint_token(sub=token_sub)
    _grant_compliance_officer(monkeypatch, subject=token_sub, issuer=auth_context.issuer)
    _use_fake_restore_infra(monkeypatch, _transport_with(baseline_sha256="0" * 64))

    with _authenticated_test_client(auth_context=auth_context) as client:
        result_text = _call_restore_instrument_over_http(client, token=token)

    assert result_text.startswith("error[")

    emitter.flush()
    all_lines = read_lines(resolve_default_log_path())
    mcp_lines = _mcp_log_lines(all_lines)
    assert [line["outcome"] for line in mcp_lines] == ["started", "failed"]
    assert all("principal" not in line for line in mcp_lines)
    assert all(token_sub not in json.dumps(line) for line in mcp_lines)


# --- failure-state completeness -------------------------------------


def test_curated_source_unreachable_returns_named_error_and_never_calls_the_delegate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unreachable curated-content source
    (`CuratedSourceUnavailableError`, raised by `run_restoration_from_catalog_source`
    when `fetch_artifact` raises `CuratedSourceFetchError`) is caught and
    returned as `error: <str(exc)>` verbatim -- the FalkorDB boundary is
    never opened (the restore delegate is never reached).
    """
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    configure()
    open_db_calls: list[object] = []

    def _counting_open_db(config: ServiceConfig) -> FalkorDB:
        open_db_calls.append(config)
        return cast("FalkorDB", object())

    _use_fake_restore_infra(
        monkeypatch, FakeFailingCuratedSourceTransport(), open_db=_counting_open_db
    )

    result = _call_restore_instrument()

    assert result.is_error is False
    text = _text(result)
    assert text.startswith("error[")
    assert text != "error[internal_error]: an unexpected error occurred"
    assert open_db_calls == []


def test_override_read_failure_returns_named_error_and_never_fetches_or_opens_the_graph(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`CatalogSourceOverrideUnavailableError` (the fail-closed override read) is
    returned as its fixed `error:` string -- neither the default source nor FalkorDB is used.
    """
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    configure()
    open_db_calls: list[object] = []
    transport = _transport_with()

    def _counting_open_db(config: ServiceConfig) -> FalkorDB:
        open_db_calls.append(config)
        return cast("FalkorDB", object())

    def _failing_resolve(config: ServiceConfig) -> EffectiveCatalogSource:
        del config
        raise RuntimeConfigUnavailableError("driver said: 10.0.0.5:5432 refused")

    _use_fake_restore_infra(
        monkeypatch,
        transport,
        open_db=_counting_open_db,
        resolve_effective_source=_failing_resolve,
    )

    result = _call_restore_instrument()

    assert result.is_error is False
    assert _text(result).startswith("error[")
    assert "5432" not in _text(result)
    assert _text(result) != "error[internal_error]: an unexpected error occurred"
    assert transport.requests == []
    assert open_db_calls == []


def test_checksum_mismatch_returns_named_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fetched artifact's checksum doesn't match its
    own manifest (real `ArtifactIntegrityError` from the real `restore_instrument`,
    zero FalkorDB calls -- the checksum check runs before any) -> `RestoreArtifactRejectedError`,
    returned as `error: <str(exc)>`.
    """
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    configure()
    _use_fake_restore_infra(monkeypatch, _transport_with(baseline_sha256="0" * 64))

    result = _call_restore_instrument()

    assert result.is_error is False
    text = _text(result)
    assert text.startswith("error[")
    assert "checksum mismatch" in text


def test_schema_version_mismatch_returns_named_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Real `ArtifactSchemaVersionMismatchError` from the real
    `restore_instrument` (zero FalkorDB calls) -> `RestoreArtifactRejectedError`,
    returned verbatim.
    """
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    configure()
    bad_schema_version = "not-" + DOMAIN_SCHEMA_VERSION
    _use_fake_restore_infra(monkeypatch, _transport_with(schema_version=bad_schema_version))

    result = _call_restore_instrument()

    assert result.is_error is False
    text = _text(result)
    assert text.startswith("error[")
    assert "schema_version" in text


def test_restore_stage_failure_returns_named_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Any other restore-stage failure -- here, a real
    `ArtifactContentRejectedError` from the real `restore_instrument`'s own
    content-validation step (a native leg carrying a label outside
    the allow-list) -> `RestoreStageFailedError`, returned as `error:
    <str(exc)>` naming the failing stage.
    """
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    configure()
    _use_fake_restore_infra(monkeypatch, _content_violating_transport())

    result = _call_restore_instrument()

    assert result.is_error is False
    text = _text(result)
    assert text.startswith("error[")
    assert text != "error[internal_error]: an unexpected error occurred"


def test_missing_merge_threshold_returns_named_configuration_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`_require_merge_review_thresholds` raises
    `RestoreStageFailedError(stage="configuration", ...)` directly, outside
    any try/except inside `run_restoration_from_catalog_source`, when
    `PS_COMPANYMERGE_CAPABILITY_MERGE_THRESHOLD` is unset -- reaches the tool the
    same uncaught way, and is still caught by this tool's own
    `RestoreStageFailedError` handler. The FalkorDB boundary is never
    opened -- this check runs before `dependencies.open_db` is ever called.
    """
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    monkeypatch.delenv("PS_COMPANYMERGE_CAPABILITY_MERGE_THRESHOLD", raising=False)
    configure()
    open_db_calls: list[object] = []

    def _counting_open_db(config: ServiceConfig) -> FalkorDB:
        open_db_calls.append(config)
        return cast("FalkorDB", object())

    _use_fake_restore_infra(monkeypatch, _valid_transport(), open_db=_counting_open_db)

    result = _call_restore_instrument()

    assert result.is_error is False
    text = _text(result)
    assert text.startswith("error[")
    assert "PS_COMPANYMERGE_CAPABILITY_MERGE_THRESHOLD" in text
    assert open_db_calls == []


def test_missing_review_threshold_returns_named_configuration_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unset `PS_COMPANYMERGE_CAPABILITY_REVIEW_THRESHOLD` fails closed like the merge
    threshold: a named `error:` string, with the FalkorDB boundary never opened.
    """
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    monkeypatch.setenv("PS_COMPANYMERGE_CAPABILITY_MERGE_THRESHOLD", "0.83")
    monkeypatch.delenv("PS_COMPANYMERGE_CAPABILITY_REVIEW_THRESHOLD", raising=False)
    configure()
    open_db_calls: list[object] = []

    def _counting_open_db(config: ServiceConfig) -> FalkorDB:
        open_db_calls.append(config)
        return cast("FalkorDB", object())

    _use_fake_restore_infra(monkeypatch, _valid_transport(), open_db=_counting_open_db)

    result = _call_restore_instrument()

    assert result.is_error is False
    text = _text(result)
    assert text.startswith("error[")
    assert "PS_COMPANYMERGE_CAPABILITY_REVIEW_THRESHOLD" in text
    assert open_db_calls == []


def test_missing_role_review_threshold_returns_named_configuration_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unset `PS_COMPANYMERGE_ROLE_REVIEW_THRESHOLD` fails the restore closed: a named
    `error:` string, with the FalkorDB boundary never opened.
    """
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    monkeypatch.delenv("PS_COMPANYMERGE_ROLE_REVIEW_THRESHOLD", raising=False)
    configure()
    open_db_calls: list[object] = []

    def _counting_open_db(config: ServiceConfig) -> FalkorDB:
        open_db_calls.append(config)
        return cast("FalkorDB", object())

    _use_fake_restore_infra(monkeypatch, _valid_transport(), open_db=_counting_open_db)

    result = _call_restore_instrument()

    text = _text(result)
    assert text.startswith("error[")
    assert "PS_COMPANYMERGE_ROLE_REVIEW_THRESHOLD" in text
    assert open_db_calls == []


def test_graph_unavailable_returns_generic_graph_message(monkeypatch: pytest.MonkeyPatch) -> None:
    """`dependencies.open_db` raising any exception is
    wrapped by `_sanitize_restore_graph_opens` into `McpGraphUnavailableError`,
    surfaced as the shared, fixed `_GRAPH_UNAVAILABLE_MESSAGE` -- never the
    raw driver exception.
    """
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    configure()

    def _raising_open_db(config: ServiceConfig) -> FalkorDB:
        _ = config
        message = "connection refused -- must never reach the caller"
        raise ConnectionRefusedError(message)

    _use_fake_restore_infra(monkeypatch, _valid_transport(), open_db=_raising_open_db)

    result = _call_restore_instrument()

    assert result.is_error is False
    assert _text(result) == "error[graph_unavailable]: the policy graph database is not reachable"


def test_residual_unexpected_exception_returns_generic_error_and_logs_detail(
    monkeypatch: pytest.MonkeyPatch, read_lines: ReadLines
) -> None:
    """An exception the tool body does not itself
    sanitise (here, `dependencies.fetch_artifact` raising something
    unclassified, not `CuratedSourceFetchError`) is caught by
    `_run_mcp_action`'s residual safety net -- returned as the fixed,
    generic message (never the raw exception text), with the scrubbed message and exception type
    logged server-side only.
    """
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    emitter = configure()

    def _raising_fetch_artifact(base_url: str, instrument_id: str) -> FetchedArtifact:
        _ = (base_url, instrument_id)
        message = "boom -- must never reach the caller"
        raise ValueError(message)

    _use_fake_restore_infra(
        monkeypatch, _valid_transport(), fetch_artifact_override=_raising_fetch_artifact
    )

    result = _call_restore_instrument()

    assert result.is_error is False
    assert _text(result) == "error[internal_error]: an unexpected error occurred"
    emitter.flush()
    lines = _mcp_log_lines(read_lines(resolve_default_log_path()))
    assert [line["outcome"] for line in lines] == ["started", "failed"]
    failed_line = lines[-1]
    assert "principal" not in failed_line
    assert "boom -- must never reach the caller" in str(failed_line.get("detail"))
    assert failed_line.get("exception_type") == "ValueError"


# --- instrument.restore audit rows ---------------------------------------


def test_restore_instrument_audits_verified_actor(
    monkeypatch: pytest.MonkeyPatch, audit_store: InMemoryAuditStore
) -> None:
    """The rows carry the verified caller and the canonical instrument id."""
    _set_merge_threshold(monkeypatch)
    configure()
    _grant_compliance_officer(monkeypatch, subject="user-42", issuer="https://issuer.example.com/")
    _use_fake_restore_infra(monkeypatch, _valid_transport())

    with _verified_actor(sub="user-42", iss="https://issuer.example.com/"):
        result = _call_restore_instrument("cra-1.0")

    assert result.is_error is False
    assert [(r.actor_subject, r.actor_issuer) for r in audit_store.rows] == [
        ("user-42", "https://issuer.example.com/")
    ] * 2
    assert [
        (r.action, r.resource_id, r.outcome, r.details["status"]) for r in audit_store.rows
    ] == [
        ("instrument.restore", _INSTRUMENT_ID, "applied", "started"),
        ("instrument.restore", _INSTRUMENT_ID, "applied", "succeeded"),
    ]
    assert all(r.details["source"] == "catalog" for r in audit_store.rows)


def test_restore_instrument_audits_sentinel_under_bypass(
    monkeypatch: pytest.MonkeyPatch, audit_store: InMemoryAuditStore
) -> None:
    """Under the local-test bypass the actor is `system:local-test-bypass`."""
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    configure()
    _use_fake_restore_infra(monkeypatch, _valid_transport())

    _call_restore_instrument()

    assert {(r.actor_subject, r.actor_issuer) for r in audit_store.rows} == {
        ("system:local-test-bypass", "system:local-test-bypass")
    }


def test_restore_instrument_returns_error_prefix_when_audit_unavailable_and_restores_nothing(
    monkeypatch: pytest.MonkeyPatch, audit_store: InMemoryAuditStore
) -> None:
    """The opening row cannot be written -> `error: ...`, the graph is never opened."""
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    configure()
    audit_store.fail_on_outcome["applied"] = AuditPostgresUnavailableError("db.internal down")
    open_db_calls: list[object] = []

    def _counting_open_db(config: ServiceConfig) -> FalkorDB:
        open_db_calls.append(config)
        return cast("FalkorDB", object())

    _use_fake_restore_infra(monkeypatch, _valid_transport(), open_db=_counting_open_db)

    result = _call_restore_instrument()

    text = _text(result)
    assert text.startswith("error[")
    assert "temporarily unavailable" in text
    assert "db.internal" not in text
    assert open_db_calls == []
    assert audit_store.rows == []


def test_restore_instrument_failure_writes_a_failed_row_with_a_reason_code(
    monkeypatch: pytest.MonkeyPatch, audit_store: InMemoryAuditStore
) -> None:
    """A rejected artifact leaves started + failed(artifact_rejected), no detail."""
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    configure()
    _use_fake_restore_infra(monkeypatch, _transport_with(baseline_sha256="0" * 64))

    result = _call_restore_instrument()

    assert _text(result).startswith("error[")
    assert [
        (r.outcome, r.details["status"], r.details.get("reason_code")) for r in audit_store.rows
    ] == [
        ("applied", "started", None),
        ("failed", "failed", "artifact_rejected"),
    ]


def test_restore_instrument_rows_are_returned_by_list_audit_events_by_instrument_id(
    monkeypatch: pytest.MonkeyPatch, audit_store: InMemoryAuditStore
) -> None:
    """The rows are retrievable by `details={"instrument_id": ...}`."""
    from ps_service.audit import AuditQueryFilters

    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    configure()
    _use_fake_restore_infra(monkeypatch, _valid_transport())

    _call_restore_instrument()

    page = audit_store.query(
        filters=AuditQueryFilters(
            action="instrument.restore", details={"instrument_id": _INSTRUMENT_ID}
        ),
        cursor=None,
        page_size=10,
    )
    assert [e.details["status"] for e in page.events] == ["succeeded", "started"]  # newest first


# --- a restore is one multi-graph group, anchored to its opening audit row ---------


def test_restore_instrument_logs_one_group_per_graph_under_the_opening_rows_event_id(
    monkeypatch: pytest.MonkeyPatch, audit_store: InMemoryAuditStore
) -> None:
    """The groups carry the id of the `started` audit row."""
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    configure()
    _use_fake_restore_infra(monkeypatch, _internal_policy_transport())

    result = _call_restore_instrument()

    assert result.is_error is False
    rig = installed_process_gateway().rig
    assert len(audit_store.event_ids) == 2  # the opening row and the terminal row
    assert {g.audit_event_id for g in rig.store.groups} == {audit_store.event_ids[0]}
    assert len(rig.store.groups) == 3  # native, baseline, policy_system
    assert len(rig.store.multi_appends) == 1  # in ONE log transaction


def test_restore_instrument_without_a_gateway_fails_closed_and_audits_graph_unavailable(
    monkeypatch: pytest.MonkeyPatch, audit_store: InMemoryAuditStore
) -> None:
    """No gateway installed: the restore stops after the artifact verifies, nothing is written."""
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    configure()
    _use_fake_restore_infra(monkeypatch, _valid_transport())
    rig = installed_process_gateway().rig
    install_graph_write_gateway(None)

    result = _call_restore_instrument()

    assert _text(result).startswith("error[graph_write_unavailable]: graph writes are unavailable")
    assert rig.store.groups == []
    assert [
        (r.outcome, r.details["status"], r.details.get("reason_code")) for r in audit_store.rows
    ] == [
        ("applied", "started", None),
        ("failed", "failed", "graph_unavailable"),
    ]


def test_a_corrupt_artifact_is_still_rejected_when_no_gateway_is_installed(
    monkeypatch: pytest.MonkeyPatch, audit_store: InMemoryAuditStore
) -> None:
    """Verification comes before the gateway is looked for."""
    monkeypatch.setenv("PS_SERVICE_LOCAL_TEST_BYPASS", "true")
    _set_merge_threshold(monkeypatch)
    configure()
    _use_fake_restore_infra(monkeypatch, _transport_with(baseline_sha256="0" * 64))
    install_graph_write_gateway(None)

    result = _call_restore_instrument()

    assert "checksum" in _text(result)
    assert audit_store.rows[-1].details["reason_code"] == "artifact_rejected"
