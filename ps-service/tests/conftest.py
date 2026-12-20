"""Shared fixtures for all `ps_service` tests.

Isolates every test from the real, gitignored `logs/ps-service.jsonl` sink:
`main.py`'s `lifespan` calls the real `Logging.configure()`, so without this
isolation every test run touching the entrypoint would append to that file.
Mirrors the pattern already established in `tests/logging/conftest.py`.

`make_emitter`/`read_lines` are defined here (not duplicated a third time)
per L2 DRY ("extract a shared function/class... once a pattern repeats a
third time"): `tests/logging/conftest.py` and `tests/llm_interface/
conftest.py` each already carry an identical local copy (the 1st and 2nd
occurrences, the latter's own docstring noting DRY's threshold wasn't yet
met); `tests/ingestion/test_pipeline.py`'s run-id test is the third,
so this shared root-level copy is what it uses instead of adding a fourth
duplicate. The two pre-existing local copies are left as-is (out of scope
for this batch to touch); pytest resolves the nearer conftest.py first, so
they simply shadow this one for tests in their own directories, no
conflict.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from ingestion.live_native import live_baseline_graphs, live_native_graphs
from persistence.provisioned_postgres import (  # pytest discovers these by name
    fresh_provisioned,
    fresh_state_postgres_env,
    provisioned,
    provisioned_graph_log,
    provisioned_state,
    state_postgres_env,
)

from ps_service.dependency_health import (
    reset_for_tests as reset_dependency_health_for_tests,
)
from ps_service.logging import EmitterConfig, LogEmitter
from ps_service.logging.facade import reset_for_tests
from ps_service.metrics.recorder import reset_for_tests as reset_metrics_for_tests
from ps_service.upstream_response import reset_for_tests as reset_upstream_response_for_tests

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from change_monitor._gateway_fakes import SuccessionRig

    from ps_service.company_merge.reviewable_kinds import ReviewableKind
    from ps_service.logging.emitter import TextSink


@pytest.fixture(autouse=True)
def _isolate_logging(  # pyright: ignore[reportUnusedFunction]  # pytest autouse fixture — invoked by name-collection, never referenced in-module
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    """Redirect `PS_LOGGING_DIR` to a per-test `tmp_path` and reset the facade around each test.

    Ensures no test ever reads leftover state from a previous test and no
    test call to `Logging.configure()`/`emit_log_entry` leaks into the real
    `logs/ps-service.jsonl`.

    Also guards against `litellm`'s import-time `dotenv.load_dotenv()`
    (triggered once any test imports `ps_service.llm_interface`) leaking the
    repo's real `.env` values for `PS_LLMINTERFACE_MODEL`/
    `PS_LLMINTERFACE_EMBED_MODEL` into `os.environ` for every subsequent
    test in the same pytest session.

    Also resets `ps_service.dependency_health`'s process-wide registry, the
    same leak-across-tests risk `reset_for_tests()` already guards against
    for Logging's own process-wide default emitter, and the process-wide upstream response
    byte limit of `ps_service.upstream_response`.
    """
    monkeypatch.setenv("PS_LOGGING_DIR", str(tmp_path))
    monkeypatch.delenv("PS_LLMINTERFACE_MODEL", raising=False)
    monkeypatch.delenv("PS_LLMINTERFACE_EMBED_MODEL", raising=False)
    reset_for_tests()
    reset_dependency_health_for_tests()
    reset_metrics_for_tests()
    reset_upstream_response_for_tests()
    yield
    reset_for_tests()
    reset_dependency_health_for_tests()
    reset_metrics_for_tests()
    reset_upstream_response_for_tests()


@pytest.fixture
def make_emitter(tmp_path: Path):
    """Factory: a fresh `LogEmitter` writing to `tmp_path/test.jsonl`, plus its config.

    Returns a `(LogEmitter, Path)` pair so a test can flush the emitter and
    then read the same path.
    """

    def _make(
        *, filename: str = "test.jsonl", fallback: TextSink | None = None
    ) -> tuple[LogEmitter, Path]:
        log_path = tmp_path / filename
        config = EmitterConfig(log_path=log_path, fallback=fallback)
        return LogEmitter(config), log_path

    return _make


@pytest.fixture
def read_lines():
    """Read `log_path` (after a `.flush()`) and parse each line as JSON."""

    def _read(log_path: Path) -> list[dict[str, object]]:
        if not log_path.exists():
            return []
        return [
            json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line
        ]

    return _read


__all__ = [
    "fresh_provisioned",
    "fresh_state_postgres_env",
    "live_baseline_graphs",
    "live_native_graphs",
    "provisioned",
    "provisioned_graph_log",
    "provisioned_state",
    "state_postgres_env",
]


@pytest.fixture
def succession_rig() -> SuccessionRig:
    """The process gateway rig, with the succession's native and `policy_system` graphs.

    For the tests whose package installs a process gateway (`tests/api`, `tests/change_monitor`);
    the imports are lazy because those packages are importable only once pytest collected them.
    """
    from api._gateway_fakes import (
        installed_process_gateway,
    )
    from change_monitor._gateway_fakes import (
        SuccessionRig,
    )

    return SuccessionRig(installed_process_gateway().rig)


@pytest.fixture
def test_only_reviewable_kind(monkeypatch: pytest.MonkeyPatch) -> ReviewableKind:
    """Register a per-instrument, review-only kind for one test and return its spec.

    The registration is undone with the test. The kind is not a Capability, so it stands in for
    "a reviewable kind that is not Capability" wherever a test needs one.
    """
    from ps_service.company_merge.reviewable_kinds import (
        REVIEWABLE_KINDS,
        ReviewableKind,
    )

    spec = ReviewableKind("ProbeItem", "name", "per-instrument", "review-only")
    monkeypatch.setitem(REVIEWABLE_KINDS, spec.label, spec)
    return spec


_POSTGRES_PROVISIONING_FIXTURES = frozenset(
    {
        "provisioned",
        "fresh_provisioned",
        "provisioned_graph_log",
        "provisioned_state",
        "state_postgres_env",
        "fresh_state_postgres_env",
    }
)
"""The fixtures that need `PS_TEST_POSTGRES_SUPERUSER_DSN`; a test using one is `postgres_live`."""


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Abort collection when a test provisions Postgres but is not marked `postgres_live`.

    Runs before the `-m` deselection so a missing marker cannot hide behind the expression: a
    `falkordb_live and not postgres_live` run would otherwise select the test and error on the
    absent superuser DSN. The fixture closure includes indirect use (a fixture that itself
    requests a provisioning fixture). A test that also carries `llm_live` is exempt: it is
    selected only by the conjunction of every service marker it needs (see
    `test_live_marker_selection.py`), never by `postgres_live` alone.

    Raises:
        pytest.UsageError: Listing every offending test id.
    """
    offenders = [
        item.nodeid
        for item in items
        if _POSTGRES_PROVISIONING_FIXTURES.intersection(getattr(item, "fixturenames", ()))
        and item.get_closest_marker("postgres_live") is None
        and item.get_closest_marker("llm_live") is None
    ]
    if offenders:
        listing = "\n  ".join(offenders)
        message = f"tests using a Postgres fixture need @pytest.mark.postgres_live:\n  {listing}"
        raise pytest.UsageError(message)
