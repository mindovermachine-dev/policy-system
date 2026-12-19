"""Tests for ``ps_service.api.error_handlers`` .

Covers the text scrubber directly, and proves that no error body this API
returns — for any ``ApiError`` subclass, a bare ``RuntimeError``, or a
``FalkorDBConnectionError`` — leaks a filesystem path, a repo/home directory, a
``host:port`` token, a URL, or a traceback.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import ps_service.api.error_handlers as error_handlers_module
from ps_service.api.error_handlers import (
    _scrub_text,  # pyright: ignore[reportPrivateUsage]  # test drives this module-internal helper directly
    error_body,
    is_safe_verbatim,
    register_exception_handlers,
)
from ps_service.api.errors import (
    CatalogIdentifierNotFoundError,
    CelexAlreadyIngestedError,
    GraphWriteUnavailableError,
    IngestionConfigIncompleteError,
    InternalSeedValidationError,
    PendingReviewNotFoundError,
    PipelineStageError,
    ReviewKindUnsupportedError,
    ShortNameCollisionError,
)
from ps_service.audit.errors import AuditTrailUnavailableError
from ps_service.ingestion.falkordb_client import FalkorDBConnectionError

_REPO_ROOT = Path(__file__).resolve().parents[3]


def _build_app_that_raises(exc: Exception) -> FastAPI:
    """A minimal app whose one route raises ``exc``, with the real handlers registered."""
    app = FastAPI()
    register_exception_handlers(app)

    async def _boom() -> None:
        raise exc

    app.add_api_route("/boom", _boom, methods=["GET"])
    return app


def test_scrub_text_removes_absolute_paths_repo_root_home() -> None:
    text = (
        f"failed reading {Path(__file__)} under {_REPO_ROOT}/test-data; "
        f"home was {Path.home()}/.config and also ~/.ssh/id_rsa and $HOME/x"
    )

    scrubbed = _scrub_text(text)

    assert str(_REPO_ROOT) not in scrubbed
    assert str(Path.home()) not in scrubbed
    assert "/Users/" not in scrubbed
    assert "/test-data" not in scrubbed
    assert "~/.ssh" not in scrubbed
    assert "$HOME" not in scrubbed
    assert ".py" not in scrubbed


def test_scrub_text_removes_host_port_and_urls() -> None:
    text = (
        "FalkorDB connection failed at 10.0.0.5:6379; also localhost:6379 and "
        "azure endpoint https://my-resource.openai.azure.com/v1/chat?k=secret"
    )

    scrubbed = _scrub_text(text)

    assert "10.0.0.5:6379" not in scrubbed
    assert "localhost:6379" not in scrubbed
    assert ":6379" not in scrubbed
    assert "https://" not in scrubbed
    assert "azure.com" not in scrubbed
    assert "secret" not in scrubbed


def test_error_body_has_the_fixed_shape() -> None:
    body = error_body(code="x", message="y", run_id=None, failing_stage="merge")

    assert body == {
        "error": {"code": "x", "message": "y", "failing_stage": "merge"},
        "run_id": None,
    }


def test_is_safe_verbatim_covers_api_and_whitelisted_domain_errors() -> None:
    fake_domain_error: type[Exception] = type("DomainMapperExtractionError", (Exception,), {})
    # ps_service.restore's content rejection is whitelisted by class
    # name only, so this test never imports ps_service.restore either.
    fake_content_rejected: type[Exception] = type("ArtifactContentRejectedError", (Exception,), {})

    assert is_safe_verbatim(CatalogIdentifierNotFoundError("nope"))
    assert is_safe_verbatim(IngestionConfigIncompleteError("nope"))
    assert is_safe_verbatim(PendingReviewNotFoundError("nope"))
    assert is_safe_verbatim(ReviewKindUnsupportedError("nope"))
    assert is_safe_verbatim(fake_domain_error("boom"))  # matched by class name, no deep import
    assert is_safe_verbatim(
        fake_content_rejected("node label 'PracticeArea' is not in the allow-list")
    )
    assert not is_safe_verbatim(RuntimeError("boom"))
    assert not is_safe_verbatim(FalkorDBConnectionError("at localhost:6379"))
    assert not is_safe_verbatim(PipelineStageError(stage="merge", reason="x"))


def test_restore_owner_required_message_reaches_the_caller_verbatim() -> None:
    """An owner-less internal restore tells the caller why, not just `restore failed`.

    Whitelisted by class name only, like `ArtifactContentRejectedError`, so
    `error_handlers.py` still never imports `ps_service.restore`.
    """
    fake_owner_required: type[Exception] = type("RestoreOwnerRequiredError", (Exception,), {})

    assert is_safe_verbatim(fake_owner_required("requires the restoring caller's identity"))


def test_error_handlers_module_never_imports_ps_service_restore() -> None:
    """Whitelisting `ArtifactContentRejectedError` by class name must
    not add ANY `ps_service.restore` import to `error_handlers.py` -- top-level,
    function-local, or inside `if TYPE_CHECKING:` (a `TYPE_CHECKING` import is still an
    import the module "gains" textually, so `ast.walk` rather than `tree.body` is used,
    mirroring `tests/test_main.py`'s AST-scan precedent).
    """
    source = inspect.getsource(error_handlers_module)
    tree = ast.parse(source)

    imported_names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported_names.append(node.module)
            imported_names.extend(f"{node.module}.{alias.name}" for alias in node.names)

    offenders = [name for name in imported_names if name.startswith("ps_service.restore")]
    assert offenders == [], f"error_handlers.py must not import ps_service.restore: {offenders}"


_LEAKY_EXCEPTIONS: list[tuple[str, Exception]] = [
    (
        "catalog_not_found",
        CatalogIdentifierNotFoundError(
            f"CELEX 32099R9999 absent; searched {_REPO_ROOT}/catalog at localhost:6379",
        ),
    ),
    (
        "internal_seed",
        InternalSeedValidationError(
            "seed at /tmp/x/seed.json unknown label; loaded via http://internal.host:8080/seed",
        ),
    ),
    (
        "config_incomplete",
        IngestionConfigIncompleteError("llm model unset; see /etc/ps/config.yaml"),
    ),
    (
        "pipeline_stage",
        PipelineStageError(stage="merge", reason="FalkorDB connection failed at 10.0.0.5:6379"),
    ),
    (
        "pending_review_not_found",
        PendingReviewNotFoundError("no unresolved PendingReview with id 'review_x'"),
    ),
    (
        "runtime_error",
        RuntimeError(f"boom at {_REPO_ROOT}/ps-service/src/ps_service/x.py, line 42"),
    ),
    (
        "falkordb",
        FalkorDBConnectionError(
            "FalkorDB connection failed at localhost:6379. Is FalkorDB running? Error: nope",
        ),
    ),
]


@pytest.mark.parametrize(
    ("label", "exc"),
    _LEAKY_EXCEPTIONS,
    ids=[label for label, _ in _LEAKY_EXCEPTIONS],
)
def test_no_error_body_contains_a_filesystem_path_or_traceback(label: str, exc: Exception) -> None:
    client = TestClient(_build_app_that_raises(exc), raise_server_exceptions=False)

    response = client.get("/boom")
    raw = response.text

    assert "Traceback" not in raw
    assert 'File "' not in raw
    assert "/Users/" not in raw
    assert str(_REPO_ROOT) not in raw
    assert str(Path.home()) not in raw
    assert ":6379" not in raw
    assert ":8080" not in raw
    assert "10.0.0.5" not in raw
    assert "http://" not in raw
    assert ".py" not in raw

    body = response.json()
    assert set(body) == {"error", "run_id"}
    assert set(body["error"]) == {"code", "message", "failing_stage"}
    assert isinstance(body["error"]["code"], str)
    assert isinstance(body["error"]["message"], str)


def test_unexpected_exception_returns_generic_500_without_detail() -> None:
    exc = RuntimeError(f"super secret detail at {Path.home()}/vault")
    client = TestClient(_build_app_that_raises(exc), raise_server_exceptions=False)

    response = client.get("/boom")

    assert response.status_code == 500
    body = response.json()
    assert body["error"] == {
        "code": "internal_error",
        "message": "An internal error occurred.",
        "failing_stage": None,
    }
    assert "secret" not in response.text
    assert "/Users" not in response.text
    assert "run_id" in body


def test_pipeline_stage_error_names_the_failing_stage() -> None:
    exc = PipelineStageError(stage="extraction", reason="unit 7 unparseable")
    client = TestClient(_build_app_that_raises(exc), raise_server_exceptions=False)

    response = client.get("/boom")

    assert response.status_code == 502
    body = response.json()
    assert body["error"]["failing_stage"] == "extraction"
    assert body["error"]["message"] == "unit 7 unparseable"


def test_api_errors_map_to_their_documented_status_codes() -> None:
    cases: list[tuple[Exception, int]] = [
        (CatalogIdentifierNotFoundError("x"), 404),
        (InternalSeedValidationError("x"), 422),
        (IngestionConfigIncompleteError("x"), 503),
        (PipelineStageError(stage="s", reason="r"), 502),
        (PendingReviewNotFoundError("no unresolved PendingReview with id 'review_x'"), 404),
    ]
    for exc, expected_status in cases:
        client = TestClient(_build_app_that_raises(exc), raise_server_exceptions=False)
        assert client.get("/boom").status_code == expected_status


@pytest.mark.parametrize(
    ("exc", "expected_status", "expected_code"),
    [
        (
            CelexAlreadyIngestedError("CELEX 32024R2847 is already ingested as short_name 'CRA'"),
            409,
            "celex_already_ingested",
        ),
        (
            ShortNameCollisionError("short_name 'CRA' is already claimed by CELEX 32022R2554"),
            409,
            "short_name_collision",
        ),
        (
            ReviewKindUnsupportedError("no reviewable kind is registered for 'Unregistered'"),
            409,
            "review_kind_unsupported",
        ),
    ],
)
def test_ingest_identity_rejections_map_to_409_with_their_own_code_and_verbatim_message(
    exc: Exception, expected_status: int, expected_code: str
) -> None:
    """Both identity rejections are 409s that surface ``str(exc)``."""
    client = TestClient(_build_app_that_raises(exc), raise_server_exceptions=False)

    response = client.get("/boom")

    assert response.status_code == expected_status
    assert response.json()["error"]["code"] == expected_code
    assert response.json()["error"]["message"] == str(exc)


def test_graph_write_unavailable_maps_to_503_with_its_own_code_and_verbatim_message() -> None:
    """No graph write gateway is a fail-closed 503, never a direct-write fallback."""
    exc = GraphWriteUnavailableError("graph writes are unavailable: no gateway")
    client = TestClient(_build_app_that_raises(exc), raise_server_exceptions=False)

    response = client.get("/boom")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "graph_write_unavailable"
    assert response.json()["error"]["message"] == str(exc)


def test_curated_mismatch_error_no_longer_exists() -> None:
    """A caller's short_name is never cross-checked against the catalog."""
    import ps_service.api.errors as api_errors

    assert not hasattr(api_errors, "ShortNameCuratedMismatchError")
    assert not hasattr(error_handlers_module, "ShortNameCuratedMismatchError")


@pytest.mark.parametrize(
    "removed",
    [
        "NearMissMergeRefusedError",
        "MergeApprovalRequiresAuthenticatedCallerError",
        "PendingApprovalNotFoundError",
    ],
)
def test_the_errors_of_the_removed_merge_routes_no_longer_exist(removed: str) -> None:
    import ps_service.api.errors as api_errors

    assert not hasattr(api_errors, removed)
    assert not hasattr(error_handlers_module, removed)


def test_the_graph_cleanup_provider_of_the_removed_status_route_no_longer_exists() -> None:
    import ps_service.api.dependencies as api_dependencies

    assert not hasattr(api_dependencies, "provide_graph_cleanup_dependencies")


def test_audit_trail_unavailable_maps_to_503_with_fixed_message() -> None:
    """A fail-closed opening-row failure is a 503, message verbatim."""
    exc = AuditTrailUnavailableError(
        "The audit trail is temporarily unavailable; the operation was not performed."
    )
    client = TestClient(_build_app_that_raises(exc), raise_server_exceptions=False)

    response = client.get("/boom")

    assert response.status_code == 503
    body = response.json()
    assert body["error"]["code"] == "audit_trail_unavailable"
    assert body["error"]["message"] == (
        "The audit trail is temporarily unavailable; the operation was not performed."
    )


def _build_app_with_one_get_route() -> FastAPI:
    """A minimal app with one GET route and the real handlers registered."""
    app = FastAPI()
    register_exception_handlers(app)

    async def _only_get() -> dict[str, str]:
        return {"ok": "yes"}

    app.add_api_route("/only-get", _only_get, methods=["GET"])
    return app


def test_unknown_route_answers_404_in_the_error_body_shape() -> None:
    client = TestClient(_build_app_with_one_get_route())

    response = client.get("/no-such-route?probe=secret-value")

    assert response.status_code == 404
    assert response.json() == error_body(code="not_found", message="Not Found.", run_id=None)


def test_wrong_method_answers_405_in_the_error_body_shape_and_keeps_the_allow_header() -> None:
    client = TestClient(_build_app_with_one_get_route())

    response = client.delete("/only-get")

    assert response.status_code == 405
    assert response.json() == error_body(
        code="method_not_allowed", message="Method Not Allowed.", run_id=None
    )
    assert response.headers["allow"] == "GET"


def test_http_exception_detail_never_reaches_the_body() -> None:
    exc = HTTPException(status_code=404, detail="no file at /srv/secret/path for host db:5432")
    client = TestClient(_build_app_that_raises(exc))

    response = client.get("/boom")

    assert response.status_code == 404
    assert response.json() == error_body(code="not_found", message="Not Found.", run_id=None)
