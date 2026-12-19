"""The error codes PS Service gives its typed errors, shared by the REST API and MCP tools.

A REST error body carries the code in `error.code`; an MCP tool result carries it as
`error[<code>]: <message>`. Both surfaces read it from the one table here, so a typed error has
the same code wherever it is reported. Codes are stable: a client may branch on them, so a code
is never renamed or reused for another failure.

The table names only API-boundary errors (`ps_service.api.errors`) and the audit trail's
error, so importing it pulls in no pipeline package.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import status

from ps_service.api.errors import (
    AccessDeniedError,
    AuthorizationStoreUnavailableError,
    CatalogIdentifierNotFoundError,
    CatalogSourceOverrideUnavailableError,
    CelexAlreadyIngestedError,
    CuratedSourceUnavailableError,
    ExportConfigIncompleteError,
    ExportInstrumentNotFoundError,
    ExportStageFailedError,
    ExportUnresolvedNearMissesError,
    GraphWriteUnavailableError,
    IngestionConfigIncompleteError,
    InternalIngestOwnerRequiredError,
    InternalSeedValidationError,
    InvalidAccessRoleError,
    InvalidAuditQueryFilterError,
    PendingApprovalInvalidOrExpiredError,
    PendingReviewNotFoundError,
    PipelineStageError,
    RequestBodyTooLargeError,
    RestoreArtifactRejectedError,
    RestoreInstrumentIdAmbiguousError,
    RestoreInstrumentIdNotFoundError,
    RestoreStageFailedError,
    ReviewKindUnsupportedError,
    SelfGrantOrRevokeBlockedError,
    ShortNameCollisionError,
    SigningHostNotAllowedError,
    SystemOwnerFloorViolationError,
)
from ps_service.audit.errors import AuditTrailUnavailableError

INTERNAL_ERROR_CODE = "internal_error"
"""The code of any failure that is not a typed error; its message is always generic."""


@dataclass(frozen=True, slots=True)
class ApiErrorCode:
    """The code and HTTP status PS Service reports for one typed error.

    Attributes:
        error_type: The exception class. A subclass reports the same code unless it has its own
            entry.
        code: The stable machine-readable code, lower snake case.
        http_status: The HTTP status a REST route answers with when it raises `error_type`.
        is_stage_failure: Whether the error names a failing pipeline stage. Its REST body then
            sets `failing_stage` and its message is the stage's reason.
    """

    error_type: type[Exception]
    code: str
    http_status: int
    is_stage_failure: bool = False


API_ERROR_CODES: tuple[ApiErrorCode, ...] = (
    ApiErrorCode(
        AuditTrailUnavailableError, "audit_trail_unavailable", status.HTTP_503_SERVICE_UNAVAILABLE
    ),
    ApiErrorCode(AccessDeniedError, "access_denied", status.HTTP_403_FORBIDDEN),
    ApiErrorCode(
        AuthorizationStoreUnavailableError,
        "authorization_store_unavailable",
        status.HTTP_503_SERVICE_UNAVAILABLE,
    ),
    ApiErrorCode(
        CatalogIdentifierNotFoundError, "catalog_identifier_not_found", status.HTTP_404_NOT_FOUND
    ),
    ApiErrorCode(
        CatalogSourceOverrideUnavailableError,
        "catalog_source_override_unavailable",
        status.HTTP_503_SERVICE_UNAVAILABLE,
    ),
    ApiErrorCode(
        InternalSeedValidationError, "internal_seed_invalid", status.HTTP_422_UNPROCESSABLE_CONTENT
    ),
    ApiErrorCode(
        IngestionConfigIncompleteError,
        "ingestion_config_incomplete",
        status.HTTP_503_SERVICE_UNAVAILABLE,
    ),
    ApiErrorCode(
        GraphWriteUnavailableError, "graph_write_unavailable", status.HTTP_503_SERVICE_UNAVAILABLE
    ),
    ApiErrorCode(
        RestoreArtifactRejectedError,
        "restore_artifact_rejected",
        status.HTTP_422_UNPROCESSABLE_CONTENT,
    ),
    ApiErrorCode(
        RequestBodyTooLargeError, "request_body_too_large", status.HTTP_413_CONTENT_TOO_LARGE
    ),
    ApiErrorCode(PendingReviewNotFoundError, "pending_review_not_found", status.HTTP_404_NOT_FOUND),
    ApiErrorCode(ReviewKindUnsupportedError, "review_kind_unsupported", status.HTTP_409_CONFLICT),
    ApiErrorCode(
        ExportInstrumentNotFoundError, "export_instrument_not_found", status.HTTP_404_NOT_FOUND
    ),
    ApiErrorCode(
        ExportConfigIncompleteError, "export_config_incomplete", status.HTTP_503_SERVICE_UNAVAILABLE
    ),
    ApiErrorCode(
        CuratedSourceUnavailableError, "curated_source_unavailable", status.HTTP_502_BAD_GATEWAY
    ),
    ApiErrorCode(InternalIngestOwnerRequiredError, "owner_required", status.HTTP_401_UNAUTHORIZED),
    ApiErrorCode(
        PendingApprovalInvalidOrExpiredError,
        "pending_approval_invalid_or_expired",
        status.HTTP_404_NOT_FOUND,
    ),
    ApiErrorCode(
        SigningHostNotAllowedError, "signing_host_not_allowed", status.HTTP_421_MISDIRECTED_REQUEST
    ),
    ApiErrorCode(InvalidAccessRoleError, "invalid_access_role", status.HTTP_400_BAD_REQUEST),
    ApiErrorCode(
        SelfGrantOrRevokeBlockedError, "self_grant_revoke_blocked", status.HTTP_403_FORBIDDEN
    ),
    ApiErrorCode(
        SystemOwnerFloorViolationError, "system_owner_floor_violation", status.HTTP_403_FORBIDDEN
    ),
    ApiErrorCode(
        InvalidAuditQueryFilterError, "invalid_audit_query_filter", status.HTTP_400_BAD_REQUEST
    ),
    ApiErrorCode(ShortNameCollisionError, "short_name_collision", status.HTTP_409_CONFLICT),
    ApiErrorCode(CelexAlreadyIngestedError, "celex_already_ingested", status.HTTP_409_CONFLICT),
    ApiErrorCode(
        RestoreInstrumentIdAmbiguousError,
        "restore_instrument_id_ambiguous",
        status.HTTP_409_CONFLICT,
    ),
    ApiErrorCode(
        ExportUnresolvedNearMissesError, "export_unresolved_near_misses", status.HTTP_409_CONFLICT
    ),
    ApiErrorCode(
        RestoreInstrumentIdNotFoundError,
        "restore_instrument_id_not_found",
        status.HTTP_404_NOT_FOUND,
    ),
    ApiErrorCode(
        PipelineStageError,
        "pipeline_stage_failed",
        status.HTTP_502_BAD_GATEWAY,
        is_stage_failure=True,
    ),
    ApiErrorCode(
        RestoreStageFailedError,
        "restore_stage_failed",
        status.HTTP_502_BAD_GATEWAY,
        is_stage_failure=True,
    ),
    ApiErrorCode(
        ExportStageFailedError,
        "export_stage_failed",
        status.HTTP_502_BAD_GATEWAY,
        is_stage_failure=True,
    ),
)
"""Every typed error PS Service reports with its own code, in no particular order."""


def api_error_code_for(error: BaseException) -> ApiErrorCode | None:
    """Return the table entry for `error`, matching its class or the nearest listed base class.

    Args:
        error: The exception a REST route raised or an MCP tool caught.

    Returns:
        The entry of the first class in `error`'s method resolution order that the table lists,
        or `None` when no class is listed. `None` means the error is reported as
        `INTERNAL_ERROR_CODE` with a generic message.

    Example:
        >>> api_error_code_for(AccessDeniedError("denied")).code
        'access_denied'
    """
    for error_class in type(error).__mro__:
        entry = _ENTRY_BY_TYPE.get(error_class)
        if entry is not None:
            return entry
    return None


_ENTRY_BY_TYPE: dict[type, ApiErrorCode] = {entry.error_type: entry for entry in API_ERROR_CODES}
