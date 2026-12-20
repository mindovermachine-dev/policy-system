"""Shared test doubles for the ``ps_service.api`` test package.

``tests/api/`` is an importable package (it has an ``__init__.py``), so its
per-file test modules share these hand-written doubles from here instead of
redeclaring them — mirroring ``tests/company_merge/_fakes.py`` and
``tests/change_monitor/_fakes.py``.

The orchestration under test (`ps_service.api.ingestion_orchestration`) sequences
the four external-pipeline stages behind injected ``PipelineDependencies``. These
doubles let a test drive that sequence without a real graph, adapter, or LLM:

* :class:`FakeGraphHandle` / :class:`FakeQueryResult` satisfy the orchestration's
  local ``GraphHandle`` / ``_QueryResult`` Protocols structurally, recording every
  ``query()`` call.
* :class:`StageRecorder` plus the four ``Fake*Stage`` classes record call order and
  the ``regulatory_instrument_id`` each downstream stage consumed, and can be told
  to raise instead of returning.
* :func:`build_fake_pipeline_dependencies` assembles a ready-to-inject
  ``PipelineDependencies`` around a single shared recorder.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING, NoReturn, Protocol, Self, cast

from starlette.requests import (
    Request,  # noqa: TC002 -- FastAPI resolves the annotation at runtime to inject the request
)

from api._audit_fakes import InMemoryAuditStore
from ps_service.api import dependencies
from ps_service.api.change_check_orchestration import ChangeCheckDependencies
from ps_service.api.dependencies import get_principal as _declared_get_principal
from ps_service.api.graph_write_access import graph_write_access
from ps_service.api.ingestion_orchestration import (
    _CELEX_EXISTS_QUERY,  # pyright: ignore[reportPrivateUsage] -- query-text dispatch key
    _MERGED_INSTRUMENT_EXISTS_QUERY,  # pyright: ignore[reportPrivateUsage] -- query-text dispatch key, mirrors this module's own precedent for cross-module private reuse
    _SHORT_NAME_COLLISION_QUERY,  # pyright: ignore[reportPrivateUsage] -- query-text dispatch key
    GraphOpeners,
    PipelineAdapters,
    PipelineDependencies,
    PipelineStages,
)
from ps_service.auth import Principal
from ps_service.authz.models import AccessRole
from ps_service.change_monitor.models import PollReport, ReingestionOutcome
from ps_service.company_merge.models import MergeResult
from ps_service.curated_source.catalog_client import (
    CuratedCatalogDependencies,
    ResolveEffectiveSourceCall,
    fetch_catalog,
)
from ps_service.curated_source.resolve import EffectiveCatalogSource
from ps_service.domain_mapper.models import DerivationResult, ExtractionResult
from ps_service.ingestion.adapters.internal_seed.persist import InternalIngestResult
from ps_service.ingestion.models import IngestResult

if TYPE_CHECKING:
    import urllib.request
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

    import pytest
    from fastapi import FastAPI

    from ps_service.api.catalog import CatalogEntry, CuratedInstrumentEntry
    from ps_service.api.change_check_orchestration import TriggerReingestionCall
    from ps_service.api.ingestion_orchestration import GraphHandle
    from ps_service.change_monitor.models import PipelineRunner, TrackedInstrumentNode
    from ps_service.change_monitor.trigger import MetadataFetchingAdapter
    from ps_service.company_merge.governance_import import GovernanceImport
    from ps_service.config import ServiceConfig
    from ps_service.curated_source.http_fetch import CuratedSourceTransport
    from ps_service.domain_mapper.models import ExtractionUnit
    from ps_service.ingestion.adapters.base import IngestionAdapter
    from ps_service.ingestion.adapters.internal_seed.models import InternalRegulationSeed
    from ps_service.ingestion.graph_submission import GroupSubmitter
    from ps_service.ingestion.models import (
        FetchedRegulatoryInstrumentStructure,
        RegulatoryInstrumentMetadata,
    )
    from ps_service.llm_interface.client import CompletionCaller, EmbeddingCaller
    from ps_service.logging import LogEmitter
    from ps_service.logging.emitter import TextSink


class MakeEmitter(Protocol):
    """Call shape of the shared ``make_emitter`` fixture (``tests/conftest.py``)."""

    def __call__(
        self, *, filename: str = ..., fallback: TextSink | None = ...
    ) -> tuple[LogEmitter, Path]: ...


class ReadLines(Protocol):
    """Call shape of the shared ``read_lines`` fixture (``tests/conftest.py``)."""

    def __call__(self, log_path: Path) -> list[dict[str, object]]: ...


@dataclass(frozen=True, slots=True)
class RecordedQuery:
    """One ``(query, params)`` pair a :class:`FakeGraphHandle` was called with."""

    query: str
    params: dict[str, object] | None


class FakeQueryResult:
    """Satisfies the orchestration's ``_QueryResult`` Protocol: one scripted row list."""

    def __init__(self, rows: list[object] | None = None) -> None:
        """Script the rows this result yields from ``result_set``."""
        self._rows: list[object] = list(rows) if rows else []

    @property
    def result_set(self) -> list[object]:
        """The scripted rows."""
        return list(self._rows)


class FakeGraphHandle:
    """Satisfies the orchestration's ``GraphHandle`` Protocol, recording every ``query()`` call.

    ``results`` is consumed in order, one :class:`FakeQueryResult` per ``query()``
    call; once exhausted every further call yields an empty result. When
    ``error`` is set, every ``query()`` call raises it instead (the
    pre-flight-check failure fixture -- e.g. a graph-unreachable error raised
    before any stage runs).

    ``responses_by_query``/``errors_by_query`` are an *additional*,
    opt-in dispatch keyed by the query's own literal text, checked before the
    ``results``/``error`` FIFO fallback above: a real FalkorDB graph answers each
    distinct Cypher query independently from its own persisted state, regardless
    of call order or how many other queries preceded it -- unlike a plain FIFO
    queue, which only gives the right answer when a test's callee issues exactly
    the one call sequence the queue was built for. ``single_tenant`` receives
    two structurally different queries in a caller-dependent order/count (the
    collision check, then -- only when the caller reaches it -- the pre-flight
    check), so :func:`build_fake_pipeline_dependencies` uses this dispatch for
    ``single_tenant`` specifically; every other ``FakeGraphHandle`` use in this
    module keeps the simpler FIFO ``results`` queue, unaffected.
    """

    def __init__(
        self,
        results: list[FakeQueryResult] | None = None,
        *,
        error: Exception | None = None,
        responses_by_query: Mapping[str, FakeQueryResult] | None = None,
        errors_by_query: Mapping[str, Exception] | None = None,
    ) -> None:
        """Prime the scripted results (default: always an empty result), or an error to raise."""
        self.calls: list[RecordedQuery] = []
        self._results: deque[FakeQueryResult] = deque(results or [])
        self._error = error
        self._responses_by_query = responses_by_query
        self._errors_by_query = errors_by_query

    def query(self, q: str, params: dict[str, object] | None = None) -> FakeQueryResult:
        """Record ``(q, params)`` and return the scripted result, or raise the scripted error."""
        self.calls.append(RecordedQuery(q, params))
        if self._errors_by_query is not None and q in self._errors_by_query:
            raise self._errors_by_query[q]
        if self._error is not None:
            raise self._error
        if self._responses_by_query is not None and q in self._responses_by_query:
            return self._responses_by_query[q]
        return self._results.popleft() if self._results else FakeQueryResult([])


@dataclass(frozen=True, slots=True)
class StageCall:
    """One recorded pipeline-stage invocation."""

    stage: str
    regulatory_instrument_id: str | None
    kwargs: dict[str, object]


class StageRecorder:
    """Records the ordered sequence of pipeline-stage calls the orchestration made."""

    def __init__(self) -> None:
        """Start with an empty call log."""
        self.calls: list[StageCall] = []

    @property
    def order(self) -> list[str]:
        """The stage names in call order."""
        return [call.stage for call in self.calls]


class _LedgerCalls(list[StageCall]):
    """A call log that also lands each stage call on a shared event timeline."""

    def __init__(self, events: list[str], on_ingest: Callable[[StageCall], None]) -> None:
        super().__init__()
        self._events = events
        self._on_ingest = on_ingest

    def append(self, call: StageCall) -> None:
        """Record the call, put ``stage:<name>`` on the timeline and create the node on ingest."""
        self._events.append(f"stage:{call.stage}")
        if call.stage == "ingestion":
            self._on_ingest(call)
        super().append(call)


class LedgerStageRecorder(StageRecorder):
    """A :class:`StageRecorder` whose calls share an event timeline with a native-graph ledger.

    ``events`` is the ledger's own write log (``LedgerNativeGraph.events``), so one list shows
    stage calls and graph writes in the order they happened. A completed ingest stage also
    runs ``on_ingest`` -- the test's hook that creates the new version's node, as the real
    Ingestion stage's register write does.
    """

    def __init__(self, events: list[str], on_ingest: Callable[[StageCall], None]) -> None:
        """Share ``events`` with the ledger and run ``on_ingest(call)`` when ingestion is called."""
        super().__init__()
        self.calls = _LedgerCalls(events, on_ingest)


class FakeIngestStage:
    """Stand-in for ``ingest_regulatory_instrument`` — records the call, returns a canned result."""

    def __init__(
        self,
        recorder: StageRecorder,
        *,
        rid: str | None = "CRA-1.0",
        error: Exception | None = None,
        error_once: bool = False,
    ) -> None:
        """Prime the recorder, the id to return, and an optional error to raise.

        ``rid=None`` returns ``<short_name>-<version>`` (the id the real stage mints);
        ``error_once`` raises ``error`` on the first call only (a transient failure, so a
        retry succeeds).
        """
        self._recorder = recorder
        self._rid = rid
        self._error = error
        self._error_once = error_once

    def __call__(
        self,
        identifier: str,
        short_name: str,
        *,
        version: str,
        adapter: object,
        graph: GraphHandle,
        submitter: GroupSubmitter,
        audit_event_id: str,
        run_id: str | None = None,
        emitter: LogEmitter | None = None,
    ) -> IngestResult:
        """Record the call and return (or raise) a canned :class:`IngestResult`."""
        _ = (graph, emitter)
        self._recorder.calls.append(
            StageCall(
                "ingestion",
                None,
                {
                    "identifier": identifier,
                    "short_name": short_name,
                    "version": version,
                    "run_id": run_id,
                    "adapter": adapter,
                    "submitter": submitter,
                    "audit_event_id": audit_event_id,
                },
            )
        )
        if self._error is not None:
            error = self._error
            if self._error_once:
                self._error = None
            raise error
        return IngestResult(
            regulatory_instrument_id=self._rid or f"{short_name}-{version}",
            run_id=run_id or "fake-run",
            counts={},
        )


class FakeExtractStage:
    """Stand-in for ``extract_roles_and_requirements``."""

    def __init__(
        self, recorder: StageRecorder, *, error: Exception | None = None, error_once: bool = False
    ) -> None:
        """Prime the recorder and an optional error to raise (``error_once``: first call only)."""
        self._recorder = recorder
        self._error = error
        self._error_once = error_once

    def __call__(
        self,
        regulatory_instrument_id: str,
        *,
        adapter: object,
        native_graph: GraphHandle,
        submitter: GroupSubmitter | None = None,
        baseline_graph_name: str | None = None,
        audit_event_id: str | None = None,
        model: str,
        call_completion: CompletionCaller | None = None,
        emitter: LogEmitter | None = None,
    ) -> ExtractionResult:
        """Record the call and return (or raise) a canned :class:`ExtractionResult`."""
        _ = (adapter, native_graph, call_completion, emitter)
        self._recorder.calls.append(
            StageCall(
                "extraction",
                regulatory_instrument_id,
                {
                    "model": model,
                    "submitter": submitter,
                    "baseline_graph_name": baseline_graph_name,
                    "audit_event_id": audit_event_id,
                },
            )
        )
        if self._error is not None:
            error = self._error
            if self._error_once:
                self._error = None
            raise error
        return ExtractionResult(
            regulatory_instrument_id=regulatory_instrument_id,
            role_node_ids={},
            requirement_ids=(),
            candidate_count=0,
            skipped_unit_count=0,
            requirement_id_collisions=(),
        )


class FakeDeriveStage:
    """Stand-in for ``derive_obligations_and_capabilities``."""

    def __init__(
        self,
        recorder: StageRecorder,
        *,
        error: Exception | None = None,
        unmatched_obligation_ids: tuple[str, ...] = (),
        error_once: bool = False,
    ) -> None:
        """Prime the recorder, an optional error to raise, and the canned
        ``unmatched_obligation_ids`` (lets a test exercise
        the derivation stage's summary with a non-empty count without
        scripting a real capability-derivation failure).
        """
        self._recorder = recorder
        self._error = error
        self._error_once = error_once
        self._unmatched_obligation_ids = unmatched_obligation_ids

    def __call__(
        self,
        regulatory_instrument_id: str,
        *,
        baseline_graph: GraphHandle,
        submitter: GroupSubmitter | None = None,
        baseline_graph_name: str | None = None,
        audit_event_id: str | None = None,
        model: str,
        call_completion: CompletionCaller | None = None,
        emitter: LogEmitter | None = None,
    ) -> DerivationResult:
        """Record the call and return (or raise) a canned :class:`DerivationResult`."""
        _ = (baseline_graph, call_completion, emitter)
        self._recorder.calls.append(
            StageCall(
                "derivation",
                regulatory_instrument_id,
                {
                    "model": model,
                    "submitter": submitter,
                    "baseline_graph_name": baseline_graph_name,
                    "audit_event_id": audit_event_id,
                },
            )
        )
        if self._error is not None:
            error = self._error
            if self._error_once:
                self._error = None
            raise error
        return DerivationResult(
            regulatory_instrument_id=regulatory_instrument_id,
            obligation_node_ids=(),
            capability_node_ids=(),
            unmatched_requirement_ids=(),
            unmatched_obligation_ids=self._unmatched_obligation_ids,
        )


class FakeMergeStage:
    """Stand-in for ``merge_baseline_graph``.

    ``new_obligations`` / ``new_capabilities`` / ``matched_capabilities`` script the net-new and
    matched facts the real merge computes (the sweep's audit row takes them from the
    merge result). With ``writes_nodes`` the stage also issues one ``MERGE`` per net-new
    Obligation / Capability on the single-tenant handle it was given, as the real merge's
    ``ON CREATE`` writes do, so a test can compare the audited counts with the graph delta.
    """

    def __init__(
        self,
        recorder: StageRecorder,
        *,
        error: Exception | None = None,
        error_once: bool = False,
        new_obligations: int = 0,
        new_capabilities: int = 0,
        matched_capabilities: int = 0,
        writes_nodes: bool = False,
        governance_counts: tuple[int, int, int, int] = (0, 0, 0, 0),
    ) -> None:
        """Prime the recorder, an optional error to raise and the scripted merge facts.

        ``governance_counts`` is ``(policies, standards, controls, status_overridden)`` -- what
        the shared draft-governance import reports on the returned ``MergeResult``.
        """
        self._recorder = recorder
        self._error = error
        self._error_once = error_once
        self._new_obligations = new_obligations
        self._new_capabilities = new_capabilities
        self._matched_capabilities = matched_capabilities
        self._writes_nodes = writes_nodes
        self._governance_counts = governance_counts

    def __call__(
        self,
        regulatory_instrument_id: str,
        *,
        baseline_graph: GraphHandle,
        single_tenant_graph: GraphHandle,
        submitter: GroupSubmitter,
        single_tenant_graph_name: str,
        baseline_graph_name: str,
        audit_event_id: str,
        embed_model: str,
        merge_threshold: float | None,
        review_threshold: float | None,
        role_review_threshold: float | None,
        call_embedding: EmbeddingCaller | None = None,
        emitter: LogEmitter | None = None,
        governance: GovernanceImport | None = None,
    ) -> MergeResult:
        """Record the call and return (or raise) a canned :class:`MergeResult`.

        The call records the gateway it was handed (``submitter``, both graph names and the audit
        event id). A call that carries a ``governance`` import (the internal
        pipeline) also records its ``governance_owner`` and the ``emitter`` it was handed.
        """
        _ = (baseline_graph, call_embedding)
        kwargs: dict[str, object] = {
            "embed_model": embed_model,
            "merge_threshold": merge_threshold,
            "review_threshold": review_threshold,
            "role_review_threshold": role_review_threshold,
            "submitter": submitter,
            "single_tenant_graph_name": single_tenant_graph_name,
            "baseline_graph_name": baseline_graph_name,
            "audit_event_id": audit_event_id,
        }
        if governance is not None:
            kwargs["governance_owner"] = governance.owner
            kwargs["emitter"] = emitter
        self._recorder.calls.append(StageCall("merge", regulatory_instrument_id, kwargs))
        if self._error is not None:
            error = self._error
            if self._error_once:
                self._error = None
            raise error
        if self._writes_nodes:
            for label, count in (
                ("Obligation", self._new_obligations),
                ("Capability", self._new_capabilities),
            ):
                for index in range(count):
                    single_tenant_graph.query(
                        f"MERGE (n:{label} {{id: $id}})", {"id": f"{label}-{index}"}
                    )
        return MergeResult(
            regulatory_instrument_id=regulatory_instrument_id,
            obligation_ids=tuple(f"ob-{index}" for index in range(self._new_obligations)),
            capability_canonical_ids=tuple(
                f"cap-{index}"
                for index in range(self._new_capabilities + self._matched_capabilities)
            ),
            near_misses=(),
            new_obligation_count=self._new_obligations,
            new_capability_count=self._new_capabilities,
            matched_capability_count=self._matched_capabilities,
            governance_policies=self._governance_counts[0],
            governance_standards=self._governance_counts[1],
            governance_controls=self._governance_counts[2],
            governance_status_overridden=self._governance_counts[3],
        )


class FakeIngestInternalStage:
    """Stand-in for ``internal_seed.persist.ingest_internal_regulatory_instrument``."""

    def __init__(
        self,
        recorder: StageRecorder,
        *,
        rid: str = "ENGPRAC-3.0",
        error: Exception | None = None,
    ) -> None:
        """Prime the recorder, the id to return, and an optional error to raise."""
        self._recorder = recorder
        self._rid = rid
        self._error = error

    def __call__(
        self,
        seed: InternalRegulationSeed,
        *,
        submitter: GroupSubmitter,
        native_graph_name: str,
        baseline_graph_name: str,
        audit_event_id: str,
        emitter: LogEmitter | None = None,
    ) -> InternalIngestResult:
        """Record the call and return (or raise) a canned :class:`InternalIngestResult`."""
        _ = (
            seed,
            submitter,
            native_graph_name,
            baseline_graph_name,
            audit_event_id,
        )
        _ = emitter
        self._recorder.calls.append(StageCall("internal_ingestion", None, {}))
        if self._error is not None:
            raise self._error
        return InternalIngestResult(
            regulatory_instrument_id=self._rid,
            role_count=0,
            requirement_count=0,
            obligation_count=0,
            capability_count=0,
            policy_count=0,
            standard_count=0,
            control_count=0,
            practice_area_count=0,
            risk_path_count=0,
        )


class FakeInternalSeedAdapter:
    """Stand-in for ``InternalSeedIngestionAdapter`` -- parses a real document dict.

    Unlike :class:`FakeIngestionAdapter` (never invoked, since the faked
    ``ingest`` stage ignores its adapter), the internal pipeline's own
    orchestration genuinely calls ``adapter.parse_seed(...)`` itself (to
    derive the graph ``short_name`` before any graph is opened) -- so this
    fake delegates to the real, already-tested ``InternalSeedIngestionAdapter``
    rather than raising, letting a route-level test exercise real parsing
    against a real document while every downstream stage stays faked.
    """

    def parse_seed(self, document: dict[str, object]) -> InternalRegulationSeed:
        """Delegate to the real adapter -- document parsing is not what these tests fake."""
        from ps_service.ingestion.adapters.internal_seed.adapter import (
            InternalSeedIngestionAdapter,
        )

        return InternalSeedIngestionAdapter().parse_seed(document)


class FakeIngestionAdapter:
    """Satisfies ``ps_service.change_monitor.trigger.MetadataFetchingAdapter`` structurally.

    Never invoked — the faked ingest stage ignores its adapter.
    """

    def fetch_regulatory_instrument_structure(
        self, identifier: str
    ) -> FetchedRegulatoryInstrumentStructure:
        """Fail loudly if the faked pipeline ever actually calls the adapter."""
        message = f"the faked ingest stage must not fetch {identifier!r}"
        raise AssertionError(message)

    def fetch_regulatory_instrument_metadata(self, identifier: str) -> RegulatoryInstrumentMetadata:
        """Fail loudly if the faked sweep ever actually calls the adapter."""
        message = f"the faked sweep must not fetch metadata for {identifier!r}"
        raise AssertionError(message)


class FakeDomainMappingAdapter:
    """Satisfies ``ps_service.domain_mapper.adapters.base.DomainMappingAdapter`` structurally."""

    def read_native_units(
        self, graph: GraphHandle, regulatory_instrument_id: str
    ) -> tuple[ExtractionUnit, ...]:
        """Fail loudly if the faked pipeline ever actually calls the adapter."""
        _ = graph
        message = "the faked extract stage must not read native units"
        raise AssertionError(message)


@dataclass(frozen=True, slots=True)
class FakePipeline:
    """The assembled fake dependencies plus handles a test asserts against."""

    dependencies: PipelineDependencies
    recorder: StageRecorder
    native: FakeGraphHandle
    baseline: FakeGraphHandle
    single_tenant: FakeGraphHandle


def build_fake_pipeline_dependencies(
    *,
    rid: str | None = "CRA-1.0",
    ingest_error: Exception | None = None,
    extract_error: Exception | None = None,
    derive_error: Exception | None = None,
    merge_error: Exception | None = None,
    derive_unmatched_obligation_ids: tuple[str, ...] = (),
    internal_rid: str = "ENGPRAC-3.0",
    ingest_internal_error: Exception | None = None,
    preflight_hit: bool = False,
    preflight_error: Exception | None = None,
    collision_row: tuple[str, str] | None = None,
    collision_error: Exception | None = None,
    celex_row: str | None = None,
    celex_error: Exception | None = None,
    recorder: StageRecorder | None = None,
    merge_new_obligations: int = 0,
    merge_new_capabilities: int = 0,
    merge_matched_capabilities: int = 0,
    merge_writes_nodes: bool = False,
    merge_governance_counts: tuple[int, int, int, int] = (0, 0, 0, 0),
    errors_once: bool = False,
) -> FakePipeline:
    """Assemble a :class:`FakePipeline` around one shared :class:`StageRecorder`.

    Args:
        rid: The ``regulatory_instrument_id`` the fake ingest stage returns.
        ingest_error: If set, the ingest stage raises this instead of returning.
        extract_error: If set, the extract stage raises this.
        derive_error: If set, the derive stage raises this.
        merge_error: If set, the merge stage raises this.
        derive_unmatched_obligation_ids: Canned ``unmatched_obligation_ids`` for
            the fake derive stage's ``DerivationResult``.
        internal_rid: The ``regulatory_instrument_id`` the fake
            ``ingest_internal`` stage returns.
        ingest_internal_error: If set, the ``ingest_internal`` stage raises
            this instead of returning.
        preflight_hit: If ``True``, the single-tenant graph's pre-flight
            existence query returns a matching row, simulating an
            already-fully-merged ``RegulatoryInstrument``.
        preflight_error: If set, the single-tenant graph's pre-flight
            existence query raises this instead of returning (e.g. a graph-unreachable error).
        collision_row: If set, an ``(instrument_id, celex)`` pair the
            single-tenant graph's cross-instrument short_name collision query
            (``check_short_name_collision``) returns as its one
            candidate row -- simulating a different CELEX already recorded
            under this exact ``short_name``.
        collision_error: If set, the single-tenant graph's collision-check
            query raises this instead of returning (mirrors
            ``preflight_error``).
        celex_row: If set, the ``RegulatoryInstrument.id`` the single-tenant
            graph's CELEX-existence query (``_CELEX_EXISTS_QUERY``)
            returns -- simulating a CELEX already ingested under that id.
        celex_error: If set, the CELEX-existence query raises this instead of
            returning (e.g. a graph-unreachable error).
        recorder: The :class:`StageRecorder` every fake stage records into (lets a test share
            a timeline with a native-graph ledger). Defaults to a fresh one.
        merge_new_obligations: Net-new Obligations the fake merge reports.
        merge_new_capabilities: Net-new Capabilities the fake merge reports.
        merge_matched_capabilities: Capabilities the fake merge resolves onto existing nodes.
        merge_governance_counts: ``(policies, standards, controls, status_overridden)`` the fake
            merge reports as its draft-governance import counts.
        errors_once: Make the injected ``*_error`` of each external stage fire on its first call
            only (a transient failure: the next sweep's retry of that stage succeeds).
        merge_writes_nodes: Also write one node per net-new Obligation / Capability to the
            single-tenant graph, so the graph delta can be compared with the reported counts.

    Returns:
        A :class:`FakePipeline` whose ``dependencies`` can be passed straight into
        ``run_catalog_ingestion_pipeline``/``run_internal_ingestion_pipeline``.
    """
    recorder = recorder if recorder is not None else StageRecorder()
    native = FakeGraphHandle()
    baseline = FakeGraphHandle()
    # `single_tenant` is dispatched by query text (`responses_by_query`/
    # `errors_by_query`), not a FIFO queue: `resolve_ingestion_entry`'s
    # graph-side CELEX and collision checks and `run_catalog_ingestion_pipeline`'s own
    # `_is_already_merged` pre-flight check both query this same fake, but a
    # caller that invokes `run_catalog_ingestion_pipeline` directly (most of
    # this module's own unit tests) never reaches those checks at all --
    # so the number and order of calls this fake sees is caller-dependent, and
    # only a by-query-text dispatch (mirroring how a real, stateful FalkorDB
    # graph actually answers each distinct query) serves both shapes correctly.
    responses_by_query: dict[str, FakeQueryResult] = {}
    errors_by_query: dict[str, Exception] = {}
    if collision_row is not None:
        instrument_id, celex = collision_row
        responses_by_query[_SHORT_NAME_COLLISION_QUERY] = FakeQueryResult([[instrument_id, celex]])
    if collision_error is not None:
        errors_by_query[_SHORT_NAME_COLLISION_QUERY] = collision_error
    if celex_row is not None:
        responses_by_query[_CELEX_EXISTS_QUERY] = FakeQueryResult([[celex_row]])
    if celex_error is not None:
        errors_by_query[_CELEX_EXISTS_QUERY] = celex_error
    if preflight_hit:
        responses_by_query[_MERGED_INSTRUMENT_EXISTS_QUERY] = FakeQueryResult([["existing-id"]])
    if preflight_error is not None:
        errors_by_query[_MERGED_INSTRUMENT_EXISTS_QUERY] = preflight_error
    single_tenant = FakeGraphHandle(
        responses_by_query=responses_by_query or None, errors_by_query=errors_by_query or None
    )

    def _open_native(config: ServiceConfig, short_name: str) -> GraphHandle:
        _ = (config, short_name)
        return native

    def _open_baseline(config: ServiceConfig, short_name: str) -> GraphHandle:
        _ = (config, short_name)
        return baseline

    def _open_single_tenant(config: ServiceConfig) -> GraphHandle:
        _ = config
        return single_tenant

    dependencies = PipelineDependencies(
        graphs=GraphOpeners(
            native=_open_native, baseline=_open_baseline, single_tenant=_open_single_tenant
        ),
        stages=PipelineStages(
            ingest=FakeIngestStage(recorder, rid=rid, error=ingest_error, error_once=errors_once),
            extract=FakeExtractStage(recorder, error=extract_error, error_once=errors_once),
            derive=FakeDeriveStage(
                recorder,
                error=derive_error,
                error_once=errors_once,
                unmatched_obligation_ids=derive_unmatched_obligation_ids,
            ),
            merge=FakeMergeStage(
                recorder,
                error=merge_error,
                error_once=errors_once,
                new_obligations=merge_new_obligations,
                new_capabilities=merge_new_capabilities,
                matched_capabilities=merge_matched_capabilities,
                writes_nodes=merge_writes_nodes,
                governance_counts=merge_governance_counts,
            ),
            ingest_internal=FakeIngestInternalStage(
                recorder, rid=internal_rid, error=ingest_internal_error
            ),
        ),
        adapters=PipelineAdapters(
            ingestion=FakeIngestionAdapter,
            mapping=FakeDomainMappingAdapter,
            internal_seed=FakeInternalSeedAdapter,
        ),
    )
    return FakePipeline(
        dependencies=dependencies,
        recorder=recorder,
        native=native,
        baseline=baseline,
        single_tenant=single_tenant,
    )


# --- default Cellar stub ---------------------------------------------------
#
# Every catalog-source ingestion request resolves its CELEX through
# `resolve_via_cellar` -- there is no curated fast path that skips the network.
# A test that POSTs `/ingestions` (or calls the `ingest-regulation` MCP tool)
# with a fake pipeline and no fetch patch of its own would therefore reach the
# real Cellar/ELI service. One shared default stub at the fetch boundary, installed
# by an autouse fixture in each affected conftest, closes that for every file at
# once; an explicit per-test `monkeypatch.setattr` still wins (later call).


def default_cellar_xhtml(celex: str) -> bytes:
    """A minimal Regulation-shaped Cellar XHTML document titled for ``celex``."""
    return f"""
<html xmlns="http://www.w3.org/1999/xhtml">
<body>
<div class="eli-container" id="enc_1">
<div class="eli-main-title">Stub Regulation {celex}</div>
<div class="eli-subdivision" id="cpt_I">
<div class="eli-title" id="cpt_I.tit_1">CHAPTER I General provisions</div>
<div class="eli-subdivision" id="art_1">
<div class="eli-title" id="art_1.tit_1">Article 1 Entry into force and application</div>
<div>This Regulation shall enter into force on the twentieth day following
publication. It shall apply from 1 January 2030.</div>
</div>
</div>
</div>
</body>
</html>
""".encode()


def default_cellar_rdf(celex: str) -> bytes:
    """A minimal Cellar RDF/XML metadata document whose own subject is ``celex``."""
    return f"""<rdf:RDF
    xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
    xmlns:j.0="http://publications.europa.eu/ontology/cdm#">
<rdf:Description rdf:about="http://publications.europa.eu/resource/celex/{celex}">
<j.0:resource_legal_id_celex rdf:datatype="http://www.w3.org/2001/XMLSchema#string">{celex}</j.0:resource_legal_id_celex>
<j.0:date_entry-into-force rdf:datatype="http://www.w3.org/2001/XMLSchema#date">2030-01-01</j.0:date_entry-into-force>
</rdf:Description>
</rdf:RDF>
""".encode()


def install_default_cellar_stub(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stub ``fetch_xhtml``/``fetch_rdf`` as ``ingestion_orchestration`` resolves them.

    The stub serves a well-formed regulation document and RDF for whatever
    CELEX is asked for, so ``resolve_via_cellar`` succeeds with version ``1.0``
    and never touches the network. A test that needs a Cellar outage, a 404, or
    call counting installs its own patch afterwards, which overrides this one.

    Args:
        monkeypatch: The test's ``pytest.MonkeyPatch`` fixture.
    """
    monkeypatch.setattr("ps_service.api.ingestion_orchestration.fetch_xhtml", default_cellar_xhtml)
    monkeypatch.setattr("ps_service.api.ingestion_orchestration.fetch_rdf", default_cellar_rdf)


def install_default_cellar_stub_unless_live(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Install the default Cellar stub unless the test carries an environment-live marker.

    Shared body of the ``_default_cellar_stub`` autouse fixtures in
    ``tests/api/conftest.py`` and ``tests/mcp_interface/conftest.py``.
    """
    live_markers = ("cellar_live", "falkordb_live", "llm_live", "integration")
    node = cast("pytest.Item", request.node)
    if any(node.get_closest_marker(marker) is not None for marker in live_markers):
        return
    install_default_cellar_stub(monkeypatch)


# --- change-check fakes ----------------------------------------------------


def _never_open_native(config: ServiceConfig, short_name: str) -> GraphHandle:
    """Fail loudly if a poll-only test's faked sweep ever opens the native graph."""
    _ = config
    message = f"open_native must not be called in this test (short_name={short_name!r})"
    raise AssertionError(message)


def _never_trigger_reingestion(
    identifier: str,
    short_name: str,
    new_version: str,
    *,
    adapter: IngestionAdapter,
    graph: GraphHandle,
    submitter: GroupSubmitter,
    single_tenant_graph_name: str,
    audit_anchor: Callable[[], str],
    emitter: LogEmitter | None = None,
    run_id: str | None = None,
    run_pipeline: PipelineRunner | None = None,
) -> ReingestionOutcome:
    """Fail loudly if a faked sweep with no scripted ``reingestion_result`` calls this.

    Mirrors :class:`FakeIngestionAdapter`'s own "never invoked" pattern.
    The default wiring (no ``reingestion_result`` passed to
    :func:`build_fake_change_check_dependencies`) -- used by every poll-only
    test (no findings ever reach the `finding_ids` branch) and by the
    "no curated catalog entry" test (the missing-entry short-circuit
    happens before `trigger_reingestion` would ever be called).
    """
    _ = (
        adapter,
        graph,
        submitter,
        single_tenant_graph_name,
        audit_anchor,
        emitter,
        run_id,
        run_pipeline,
    )
    message = (
        "trigger_reingestion must not be called in this test "
        f"(identifier={identifier!r}, short_name={short_name!r}, new_version={new_version!r})"
    )
    raise AssertionError(message)


def _never_default_adapter() -> MetadataFetchingAdapter:
    """Fail loudly if a poll-only test's faked sweep ever builds the default adapter."""
    raise AssertionError("default_adapter must not be called in this test")


def _never_find_catalog_entry(celex: str) -> CatalogEntry | None:
    """Fail loudly if a poll-only test's faked sweep ever looks up a catalog entry."""
    message = f"find_catalog_entry must not be called in this test (celex={celex!r})"
    raise AssertionError(message)


@dataclass(frozen=True, slots=True)
class TriggerReingestionCallRecord:
    """One recorded ``trigger_reingestion`` invocation.

    Captures the bound argument *values* only -- a plain Python function
    call collapses positional/keyword calling convention by the time the
    callee sees it, so identifier/short_name/new_version/adapter/graph are
    recorded uniformly regardless of how the caller passed them; a test
    asserts on these values (the "argument contract").
    """

    identifier: str
    short_name: str
    new_version: str
    adapter: IngestionAdapter
    graph: GraphHandle
    single_tenant_graph_name: str
    run_id: str | None = None
    run_pipeline: PipelineRunner | None = None


@dataclass(frozen=True, slots=True)
class FakeChangeCheckDependencies:
    """The assembled fake dependencies plus handles a test asserts against."""

    dependencies: ChangeCheckDependencies
    single_tenant: FakeGraphHandle
    pipeline: FakePipeline
    read_tracked_instruments_graphs: list[GraphHandle]
    poll_for_amendments_graphs: list[GraphHandle]
    find_catalog_entry_calls: list[str]
    open_native_short_names: list[str]
    trigger_reingestion_calls: list[TriggerReingestionCallRecord]
    will_reingest_calls: list[tuple[str, str]]


def build_fake_change_check_dependencies(
    *,
    tracked: tuple[TrackedInstrumentNode, ...] = (),
    poll_report: PollReport | None = None,
    catalog_entries: Mapping[str, CatalogEntry] | None = None,
    reingestion_result: ReingestionOutcome | None = None,
    reingestion_results: Sequence[ReingestionOutcome | BaseException] | None = None,
    native_graph: FakeGraphHandle | None = None,
    ingestion_adapter: MetadataFetchingAdapter | None = None,
    will_reingest_error: BaseException | None = None,
    pipeline: FakePipeline | None = None,
) -> FakeChangeCheckDependencies:
    """Assemble a :class:`FakeChangeCheckDependencies` around scripted tracked/poll results.

    Mirrors :func:`build_fake_pipeline_dependencies`'s exact shape.

    By default (`catalog_entries=None`, `reingestion_result=None`) every
    amendment-reingest dependency (`find_catalog_entry`/`open_native`/
    `default_adapter`/`trigger_reingestion`) is wired to a stand-in that
    raises `AssertionError` if ever called (`_never_*` above) -- correct for
    poll-only tests (no findings ever reach the `finding_ids`
    branch) and for the "no curated catalog entry" test taken
    alone (see below).

    Args:
        tracked: The `TrackedInstrumentNode` tuple the fake
            `read_tracked_instruments` returns.
        poll_report: The `PollReport` the fake `poll_for_amendments` returns.
            Defaults to an empty report (`polled_count=len(tracked)`, no
            findings, no failures) when omitted.
        catalog_entries: When given, wires a real
            `{celex: CatalogEntry}` lookup for `find_catalog_entry` --
            `.get(celex)` returns `None` for an unmapped celex exactly like
            the real `find_by_celex`, so an empty dict (`{}`) is a
            valid, deliberate way to script "no curated entry for any
            celex" without needing a raising fake. `None` (default) keeps
            the `_never_find_catalog_entry` stand-in.
        reingestion_result: When given, wires
            `trigger_reingestion` to a recording fake that always returns
            this `ReingestionOutcome`, and wires `open_native`/
            `default_adapter` to recording fakes returning `native_graph`/
            `ingestion_adapter` (or a fresh sentinel of each, if omitted).
            `None` (default) keeps all three `_never_*` stand-ins -- the
            "never called" assertions rely on this default. Ignored when
            `reingestion_results` is also given.
        reingestion_results: When given, wires
            `trigger_reingestion` to a recording fake that consumes this
            sequence **in call order** -- one entry per call, mirroring
            `FakeGraphHandle.results`'s own "consumed in order" pattern. A
            `ReingestionOutcome` entry is returned; a `BaseException`
            *instance* is raised instead (scripting a per-instrument
            `trigger_reingestion` failure -- a national-transposition
            case, a generic-failure case, or a mix across multiple
            tracked instruments in one sweep, e.g. an isolation
            proof). Calling `trigger_reingestion` more times than entries
            scripted raises `AssertionError` (a test-authoring bug, not
            production behavior). Takes priority over `reingestion_result`
            when both are given. Also wires `open_native`/`default_adapter`
            exactly like `reingestion_result` does.
        native_graph: The `FakeGraphHandle` `open_native` returns; only
            meaningful when `reingestion_result`/`reingestion_results` is
            given. Defaults to a fresh `FakeGraphHandle()` sentinel.
        ingestion_adapter: The `IngestionAdapter` `default_adapter` returns;
            only meaningful when `reingestion_result`/`reingestion_results`
            is given. Defaults to a fresh `FakeIngestionAdapter()` sentinel.
        will_reingest_error: When given, the fake `will_reingest` probe raises it
            instead of answering. Without it the probe answers like the real one against the
            scripted result: False when the next scripted `ReingestionOutcome` carries
            `run_id=None` (a `resume` / `already_processed` outcome), otherwise True.
        pipeline: The stage / adapter / graph-opener doubles the sweep's pipeline runner uses
            Defaults to a fresh :func:`build_fake_pipeline_dependencies`.

    Returns:
        A :class:`FakeChangeCheckDependencies` whose `dependencies` can be
        passed straight into `run_change_check_sweep`.
    """
    single_tenant = FakeGraphHandle()
    fake_pipeline = pipeline if pipeline is not None else build_fake_pipeline_dependencies()
    report = (
        poll_report
        if poll_report is not None
        else PollReport(findings=(), polled_count=len(tracked), failed_ids=(), unconfigured_ids=())
    )
    read_tracked_instruments_graphs: list[GraphHandle] = []
    poll_for_amendments_graphs: list[GraphHandle] = []
    find_catalog_entry_calls: list[str] = []
    open_native_short_names: list[str] = []
    trigger_reingestion_calls: list[TriggerReingestionCallRecord] = []
    will_reingest_calls: list[tuple[str, str]] = []

    def _open_single_tenant(config: ServiceConfig) -> GraphHandle:
        _ = config
        return single_tenant

    def _read_tracked_instruments(graph: GraphHandle) -> tuple[TrackedInstrumentNode, ...]:
        read_tracked_instruments_graphs.append(graph)
        return tracked

    def _poll_for_amendments(
        graph: GraphHandle, *, emitter: LogEmitter | None = None
    ) -> PollReport:
        _ = emitter
        poll_for_amendments_graphs.append(graph)
        return report

    find_catalog_entry: Callable[[str], CatalogEntry | None]
    if catalog_entries is None:
        find_catalog_entry = _never_find_catalog_entry
    else:
        entries = catalog_entries

        def _find_catalog_entry(celex: str) -> CatalogEntry | None:
            find_catalog_entry_calls.append(celex)
            return entries.get(celex)

        find_catalog_entry = _find_catalog_entry

    open_native: Callable[[ServiceConfig, str], GraphHandle]
    default_adapter: Callable[[], MetadataFetchingAdapter]
    trigger_reingestion: TriggerReingestionCall
    fixed_result = reingestion_result
    scripted: deque[ReingestionOutcome | BaseException] | None = (
        deque(reingestion_results) if reingestion_results is not None else None
    )
    if reingestion_result is None and reingestion_results is None:
        open_native = _never_open_native
        default_adapter = _never_default_adapter
        trigger_reingestion = _never_trigger_reingestion
    else:
        resolved_native_graph = native_graph if native_graph is not None else FakeGraphHandle()
        resolved_ingestion_adapter = (
            ingestion_adapter if ingestion_adapter is not None else FakeIngestionAdapter()
        )

        def _open_native(config: ServiceConfig, short_name: str) -> GraphHandle:
            _ = config
            open_native_short_names.append(short_name)
            return resolved_native_graph

        def _default_adapter() -> MetadataFetchingAdapter:
            return resolved_ingestion_adapter

        def _trigger_reingestion(
            identifier: str,
            short_name: str,
            new_version: str,
            *,
            adapter: IngestionAdapter,
            graph: GraphHandle,
            submitter: GroupSubmitter,
            single_tenant_graph_name: str,
            audit_anchor: Callable[[], str],
            emitter: LogEmitter | None = None,
            run_id: str | None = None,
            run_pipeline: PipelineRunner | None = None,
        ) -> ReingestionOutcome:
            _ = (emitter, submitter, audit_anchor)
            trigger_reingestion_calls.append(
                TriggerReingestionCallRecord(
                    identifier,
                    short_name,
                    new_version,
                    adapter,
                    graph,
                    single_tenant_graph_name,
                    run_id,
                    run_pipeline,
                )
            )
            if scripted is not None:
                if not scripted:
                    message = (
                        "trigger_reingestion called more times than reingestion_results scripted"
                    )
                    raise AssertionError(message)
                next_result = scripted.popleft()
                if isinstance(next_result, BaseException):
                    raise next_result
                return next_result
            assert fixed_result is not None  # narrows for the type checker: this branch's guard
            return fixed_result

        open_native = _open_native
        default_adapter = _default_adapter
        trigger_reingestion = _trigger_reingestion

    def _will_reingest(graph: GraphHandle, short_name: str, new_version: str) -> bool:
        _ = graph
        will_reingest_calls.append((short_name, new_version))
        if will_reingest_error is not None:
            raise will_reingest_error
        upcoming = (scripted[0] if scripted else None) if scripted is not None else fixed_result
        return not (isinstance(upcoming, ReingestionOutcome) and upcoming.run_id is None)

    dependencies = ChangeCheckDependencies(
        pipeline=fake_pipeline.dependencies,
        open_single_tenant=_open_single_tenant,
        open_native=open_native,
        read_tracked_instruments=_read_tracked_instruments,
        poll_for_amendments=_poll_for_amendments,
        trigger_reingestion=trigger_reingestion,
        default_adapter=default_adapter,
        find_catalog_entry=find_catalog_entry,
        will_reingest=_will_reingest,
        graph_write_access=graph_write_access,
    )
    return FakeChangeCheckDependencies(
        dependencies=dependencies,
        single_tenant=single_tenant,
        pipeline=fake_pipeline,
        read_tracked_instruments_graphs=read_tracked_instruments_graphs,
        poll_for_amendments_graphs=poll_for_amendments_graphs,
        find_catalog_entry_calls=find_catalog_entry_calls,
        open_native_short_names=open_native_short_names,
        trigger_reingestion_calls=trigger_reingestion_calls,
        will_reingest_calls=will_reingest_calls,
    )


# --- curated-source fakes --------------------------------------------------


class FakeCuratedSourceResponse:
    """A minimal stand-in for what `urllib.request.urlopen` returns.

    A context manager whose `read()` yields a scripted body -- mirrors
    `tests/ingestion/adapters/cellar_eli/test_fetch.py`'s own `_FakeResponse`.
    """

    def __init__(self, body: bytes) -> None:
        """Script the body `read()` returns."""
        self._body = body

    def __enter__(self) -> Self:
        """Enter the context manager, returning `self`."""
        return self

    def __exit__(self, *exc_info: object) -> None:
        """Exit the context manager -- nothing to clean up."""
        return

    def read(self, amount: int, /) -> bytes:
        """Return the next `amount` bytes of the scripted body; `b""` once it is exhausted."""
        chunk, self._body = self._body[:amount], self._body[amount:]
        return chunk


class FakeCuratedSourceTransport:
    """Records every `Request` it was called with and returns a fixed scripted body.

    Satisfies `ps_service.curated_source.http_fetch.CuratedSourceTransport`
    structurally -- mirrors `tests/ingestion/adapters/cellar_eli/test_fetch.py`'s
    own `_RecordingTransport` (mocking at the transport boundary, L2 Testing
    Patterns), shared here since more than one `tests/api/` file needs it.
    """

    def __init__(self, body: bytes) -> None:
        """Script the response body every call returns."""
        self._body = body
        self.requests: list[urllib.request.Request] = []

    def __call__(
        self, request: urllib.request.Request, /, *, timeout: float
    ) -> FakeCuratedSourceResponse:
        """Record `request` and return the scripted body."""
        _ = timeout
        self.requests.append(request)
        return FakeCuratedSourceResponse(self._body)


class FakeFailingCuratedSourceTransport:
    """Always raises -- mirrors `cellar_eli/test_fetch.py`'s own `_FailingTransport`."""

    def __call__(self, request: urllib.request.Request, /, *, timeout: float) -> NoReturn:
        """Raise unconditionally -- simulates an unreachable curated-content source."""
        _ = (request, timeout)
        message = "connection refused"
        raise ConnectionRefusedError(message)


class FakeCuratedArtifactTransport:
    """Scripts a different response body per requested filename.

    One `fetch_artifact` call makes three requests (`manifest.json`,
    `baseline.json`, `native.json`) under the same instrument subdirectory --
    unlike `FakeCuratedSourceTransport` (a single fixed body for every
    request, correct for `fetch_catalog`'s single `catalog.json` GET), this
    fake dispatches on the request URL's last path segment.
    """

    def __init__(self, bodies_by_filename: dict[str, bytes]) -> None:
        """Script the response body for each of `manifest.json`/`baseline.json`/`native.json`."""
        self._bodies_by_filename = bodies_by_filename
        self.requests: list[urllib.request.Request] = []

    def __call__(
        self, request: urllib.request.Request, /, *, timeout: float
    ) -> FakeCuratedSourceResponse:
        """Record `request` and return the body scripted for its filename."""
        _ = timeout
        self.requests.append(request)
        filename = request.full_url.rsplit("/", 1)[-1]
        body = self._bodies_by_filename.get(filename)
        if body is None:
            message = f"unscripted request for {request.full_url!r}"
            raise AssertionError(message)
        return FakeCuratedSourceResponse(body)


def _default_fake_resolve_effective_source(config: ServiceConfig) -> EffectiveCatalogSource:
    """Config-only resolution: no persisted override.

    Touches no FalkorDB fixture at all -- the safe default for every test
    that isn't specifically exercising the FalkorDB-persisted override, so
    `build_fake_curated_catalog_dependencies` stays a drop-in for every existing caller.
    """
    return EffectiveCatalogSource(url=config.curated_source_base_url, is_override=False)


def build_fake_curated_catalog_dependencies(
    transport: CuratedSourceTransport,
    *,
    resolve_effective_source: ResolveEffectiveSourceCall | None = None,
) -> CuratedCatalogDependencies:
    """Wire the real ``fetch_catalog`` to a fake HTTP transport.

    Deliberately not a canned-entries stand-in: per L2 Testing Patterns
    ("mock at component boundaries... not internals of the component under
    test"), the true external boundary here is the HTTP transport, not
    ``fetch_catalog`` itself -- wiring the fake transport into the *real*
    ``ps_service.curated_source.catalog_client.fetch_catalog`` lets a
    route-level test also exercise that function's own JSON-shape parsing
    and error classification end to end, never reaching real network.

    Args:
        transport: A fake satisfying ``CuratedSourceTransport`` (mirrors
            ``tests/ingestion/adapters/cellar_eli/test_fetch.py``'s own
            ``_RecordingTransport``/``_FailingTransport`` fakes).
        resolve_effective_source: When given, wires a
            real or fake override-resolution call so a test can prove
            `GET /catalog` reflects a persisted override. `None` (default)
            wires a no-FalkorDB-touching stand-in that always resolves to
            `config.curated_source_base_url` -- correct for every test that
            predates the override feature.

    Returns:
        A :class:`CuratedCatalogDependencies` whose ``fetch_catalog`` calls
        the real ``fetch_catalog`` with ``transport`` bound.
    """

    def _fetch_catalog(base_url: str) -> tuple[CuratedInstrumentEntry, ...]:
        return fetch_catalog(base_url, transport=transport)

    return CuratedCatalogDependencies(
        fetch_catalog=_fetch_catalog,
        resolve_effective_source=resolve_effective_source or _default_fake_resolve_effective_source,
    )


# --- compliance-officer access-role fakes -----------------------------------


@dataclass(frozen=True, slots=True)
class _FakeComplianceAccessRoleStore:
    """Minimal ``AccessRoleStore``-shaped fake for ``require_access_role(ComplianceOfficer)`` tests.

    Deliberately self-contained rather than importing `tests/authz/_fakes.py`'s
    own `FakeAccessRoleStore`: under `--import-mode=importlib`, a full-suite
    run collects `tests/api/` before `tests/authz/` (alphabetical), so a
    module-level `from authz._fakes import ...` here breaks full-suite
    collection with `ModuleNotFoundError: No module named 'authz'` (the same
    ordering hazard `tests/authz/test_require_access_role_dependency.py`'s own
    docstring documents, and why *that* file lives under `tests/authz/`
    instead of here). Implements only `active_roles_for` -- the one
    `AccessRoleStore` method the request gate's `resolve_active_roles` reaches
    when the caller's own roster is already non-empty, which every use below
    always is (so `bootstrap_first_owner` is never reached).
    """

    roles: frozenset[AccessRole]

    def active_roles_for(self, principal: tuple[str, str]) -> frozenset[AccessRole]:
        """Return the scripted role set, ignoring which principal was asked for."""
        _ = principal
        return self.roles


def _in_memory_audit_store_factory(config: object) -> InMemoryAuditStore:
    """Stand-in for `PsycopgAuditStore(config)`: a fresh in-memory store, no database."""
    _ = config
    return InMemoryAuditStore()


def compliance_officer_principal() -> Principal:
    """A verified `Principal` for `install_compliance_officer_grant`'s test doubles."""
    return Principal(sub="test-compliance-officer", iss="https://issuer.example.com/")


def install_compliance_officer_grant(
    monkeypatch: pytest.MonkeyPatch,
    *,
    granted: bool,
    roles: frozenset[AccessRole] | None = None,
    real_audit_store: bool = False,
) -> None:
    """Wire a real, verified principal through a route's ``require_access_role`` gate.

    Monkeypatches ``ps_service.api.dependencies.get_principal``/
    ``PsycopgAccessRoleStore`` -- the same module-global-patch idiom
    ``tests/authz/test_require_access_role_dependency.py`` already proves
    works for this exact dependency, extended here so it also flows through a
    real ``TestClient`` HTTP round trip (that file only ever calls the
    dependency callable directly against a bare ``Request``).
    ``POST /restorations``, ``POST /restorations/from-catalog``,
    ``POST /exports``, and ``POST /change-checks`` are gated behind
    ``require_access_role(AccessRole.COMPLIANCE_OFFICER)``, which has no
    local-test-bypass carve-out -- it raises ``AccessDeniedError``
    whenever ``get_principal`` returns ``None``, which is exactly what happens
    under every existing test file's own ``is_local_test_bypass_active=True``
    config absent this helper. So every route-level test exercising a
    happy path (or any body-validation path that must reach the handler)
    needs this to present a principal at all.

    ``get_principal`` is an internal collaborator, so it is not patched
    wherever a seam exists -- ``test_rest_auth_middleware.py``'s own
    ``list_curated_catalog`` sites wrap the *real* ``get_principal`` via
    ``app.dependency_overrides[get_principal]``, since that route (and
    ``resolve_near_miss``/``check_merge_pending_approval``) inject it through
    a declared ``Depends(get_principal)`` route parameter, a seam
    ``app.dependency_overrides`` can intercept. ``require_access_role``'s own
    closure (``dependencies.py``) calls ``get_principal(request)`` as an
    ordinary Python function call in its body, never through ``Depends(...)``
    -- FastAPI's override dict is consulted only while resolving a declared
    dependency, so it has no effect here. The only way to drive a genuinely
    real, verified ``Principal`` through this exact path would be disabling
    ``is_local_test_bypass_active``, which forces ``create_app`` into a real
    OIDC-discovery HTTP fetch (``ps_service.auth.startup.resolve_auth_context``'s
    own docstring: "``create_app`` never overrides ``resolve_auth_context``'s
    default ``transport``") plus real Authentik/bootstrap-owner config --
    machinery disproportionate to what this helper's own callers need (they
    are testing ``require_access_role``'s authorization gating, not the
    authentication/JWKS layer ``test_rest_auth_middleware.py`` already owns).
    Kept as a narrow, honest fake of one thin (2-line, branch-free,
    read-``request.scope`` only) function.

    Args:
        monkeypatch: The test's ``pytest.MonkeyPatch`` fixture.
        granted: ``True`` wires a principal whose resolved roles include
            ``ComplianceOfficer``. ``False`` wires an authenticated-but-denied
            principal instead.
        roles: Overrides the denied principal's own held roles (the
            no-hierarchy-override proof) -- e.g.
            ``frozenset({AccessRole.SYSTEM_ADMIN})`` /
            ``frozenset({AccessRole.SYSTEM_OWNER})``, proving neither
            satisfies a ``ComplianceOfficer`` minimum on its own. Defaults to
            ``frozenset({AccessRole.AUTHENTICATED_USER})`` when
            ``granted=False`` and ``roles`` is omitted. Ignored when
            ``granted=True``.
        real_audit_store: ``False`` swaps ``PsycopgAuditStore`` for a fresh
            in-memory store, so a fast test writes no audit row to Postgres.
            ``True`` keeps the real store, for a live test whose route anchors
            its graph-log groups to the audit row it opens: the graph log's
            audit link is a foreign key into ``audit_events``, so that row must
            reach the same Postgres the gateway writes to.
    """
    principal = compliance_officer_principal()
    resolved_roles = (
        frozenset({AccessRole.COMPLIANCE_OFFICER})
        if granted
        else (roles if roles is not None else frozenset({AccessRole.AUTHENTICATED_USER}))
    )

    def _get_principal(request: Request) -> Principal:
        _ = request
        return principal

    def _store_factory(config: object, **kwargs: object) -> _FakeComplianceAccessRoleStore:
        _ = (config, kwargs)
        return _FakeComplianceAccessRoleStore(resolved_roles)

    # (full reasoning: this function's own docstring paragraph above)
    # detroit-exception: called as a raw function inside require_access_role's own closure
    monkeypatch.setattr(dependencies, "get_principal", _get_principal)
    monkeypatch.setattr(dependencies, "PsycopgAccessRoleStore", _store_factory)
    if not real_audit_store:
        # A denial writes its `access.gate` audit row; keep that write in memory, never Postgres.
        monkeypatch.setattr(dependencies, "PsycopgAuditStore", _in_memory_audit_store_factory)


def install_compliance_officer_caller(
    monkeypatch: pytest.MonkeyPatch,
    app: FastAPI,
    *,
    principal: Principal | None = None,
) -> Principal:
    """Present a verified caller holding ``ComplianceOfficer`` to both principal seams of ``app``.

    ``require_access_role`` calls ``get_principal`` as a plain function, so the grant patches the
    module attribute; a handler's ``Depends(get_principal)`` parameter is resolved by FastAPI and
    only ``app.dependency_overrides`` reaches it. Both are set to the same principal so a route
    that gates on the role and also uses the caller as an owner sees one consistent identity.

    Args:
        monkeypatch: The test's ``pytest.MonkeyPatch`` fixture.
        app: The application whose declared ``get_principal`` dependency is overridden.
        principal: The caller to present; defaults to :func:`compliance_officer_principal`.

    Returns:
        The principal presented to both seams.
    """
    caller = principal if principal is not None else compliance_officer_principal()
    install_compliance_officer_grant(monkeypatch, granted=True)
    app.dependency_overrides[_declared_get_principal] = lambda: caller
    return caller


def _no_principal(request: Request) -> None:
    """Stand-in for `get_principal` returning `None` -- no verified caller at all."""
    _ = request


def install_no_principal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Monkeypatch `ps_service.api.dependencies.get_principal` to always return `None`.

    Mirrors the real local-test-bypass default (`get_principal` already
    returns `None` when no `RestAuthMiddleware` ever ran) -- provided as an
    explicit, self-documenting call so a test can override a file's own
    autouse `install_compliance_officer_grant(monkeypatch, granted=True)`
    fixture and prove `require_access_role`'s "no verified principal at all"
    denial path without relying on an untyped
    inline lambda (which basedpyright cannot resolve the parameter type of
    when passed through `monkeypatch.setattr`'s string-target overload).

    Args:
        monkeypatch: The test's `pytest.MonkeyPatch` fixture.
    """
    # (same rationale as install_compliance_officer_grant's own docstring paragraph above)
    # detroit-exception: called as a raw function inside require_access_role's own closure
    monkeypatch.setattr(dependencies, "get_principal", _no_principal)
