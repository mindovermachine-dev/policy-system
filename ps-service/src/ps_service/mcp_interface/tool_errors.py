"""The one format an MCP tool reports a failure in: `error[<code>]: <message>`.

A tool never raises to its MCP client; it returns this text instead. The code is stable and
lower snake case, so a client branches on it and never on the wording of the message. A typed
error that the REST API also reports keeps its REST code, read from
`ps_service.api.error_codes`; the errors only MCP tools report have their codes here. A failure
that is no typed error is reported as `internal_error` with a generic message, so driver, host
or path detail never reaches the client.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from ps_service.api.error_codes import INTERNAL_ERROR_CODE, api_error_code_for
from ps_service.curated_source.errors import CuratedSourceFetchError
from ps_service.graph_cleanup.errors import GraphCleanupValidationError
from ps_service.ingestion_runs.errors import (
    IngestionRunAlreadyInProgressError,
    IngestionRunCapacityExceededError,
    IngestionRunStoreError,
)
from ps_service.invitations.errors import AuthentikInvitationError
from ps_service.mcp_interface.errors import McpGraphUnavailableError
from ps_service.policy_lifecycle.errors import (
    PolicyCapabilityAlreadyGovernedError,
    PolicyCapabilityNotFoundError,
    PolicyControlNotFoundError,
    PolicyDraftAccessDeniedError,
    PolicyGovernanceConflictError,
    PolicyIncompleteForProposalError,
    PolicyInvalidStatusTransitionError,
    PolicyLifecycleGraphUnavailableError,
    PolicyNotFoundError,
    PolicySelfApprovalBlockedError,
    PolicyStandardNotFoundError,
    PolicySupersedePriorNotApprovedError,
    PolicyTitleAlreadyExistsError,
)
from ps_service.query_engine.errors import (
    GraphUnseededError,
    QueryEngineExecutionError,
    WriteClauseRejectedError,
)
from ps_service.runtime_config.errors import (
    RuntimeConfigInvalidValueError,
    RuntimeConfigPersistenceError,
    RuntimeConfigUnavailableError,
)

GRAPH_UNAVAILABLE_CODE: Final = "graph_unavailable"
"""The policy graph database cannot be reached, whichever tool tried."""

UNAUTHENTICATED_CODE: Final = "unauthenticated"
"""The tool needs a verified caller and the call carried none; the REST 401 uses the same code."""

UNEXPECTED_ERROR_MESSAGE: Final = f"error[{INTERNAL_ERROR_CODE}]: an unexpected error occurred"
"""The whole result of a failure that is no typed error. Carries no detail of the cause."""


@dataclass(frozen=True, slots=True)
class McpErrorCode:
    """The code an MCP tool reports for one error type the REST API never raises.

    Attributes:
        error_type: The exception class. A subclass reports the same code unless it has its own
            entry.
        code: The stable machine-readable code, lower snake case. Two types share a code only
            when they mean the same failure to the client, such as the graph being unreachable.
    """

    error_type: type[Exception]
    code: str


MCP_ERROR_CODES: tuple[McpErrorCode, ...] = (
    McpErrorCode(McpGraphUnavailableError, GRAPH_UNAVAILABLE_CODE),
    McpErrorCode(PolicyLifecycleGraphUnavailableError, GRAPH_UNAVAILABLE_CODE),
    McpErrorCode(CuratedSourceFetchError, "curated_source_unavailable"),
    McpErrorCode(GraphCleanupValidationError, "graph_cleanup_rejected"),
    McpErrorCode(IngestionRunAlreadyInProgressError, "ingestion_run_in_progress"),
    McpErrorCode(IngestionRunCapacityExceededError, "ingestion_run_capacity_exceeded"),
    McpErrorCode(IngestionRunStoreError, "ingestion_run_store_unavailable"),
    McpErrorCode(AuthentikInvitationError, "invitation_failed"),
    McpErrorCode(PolicyCapabilityAlreadyGovernedError, "policy_capability_already_governed"),
    McpErrorCode(PolicyCapabilityNotFoundError, "policy_capability_not_found"),
    McpErrorCode(PolicyControlNotFoundError, "policy_control_not_found"),
    McpErrorCode(PolicyDraftAccessDeniedError, "policy_draft_access_denied"),
    McpErrorCode(PolicyGovernanceConflictError, "policy_governance_conflict"),
    McpErrorCode(PolicyIncompleteForProposalError, "policy_incomplete_for_proposal"),
    McpErrorCode(PolicyInvalidStatusTransitionError, "policy_invalid_status_transition"),
    McpErrorCode(PolicyNotFoundError, "policy_not_found"),
    McpErrorCode(PolicySelfApprovalBlockedError, "policy_self_approval_blocked"),
    McpErrorCode(PolicyStandardNotFoundError, "policy_standard_not_found"),
    McpErrorCode(PolicySupersedePriorNotApprovedError, "policy_supersede_prior_not_approved"),
    McpErrorCode(PolicyTitleAlreadyExistsError, "policy_title_already_exists"),
    McpErrorCode(GraphUnseededError, "graph_unseeded"),
    McpErrorCode(QueryEngineExecutionError, "query_failed"),
    McpErrorCode(WriteClauseRejectedError, "write_clause_rejected"),
    McpErrorCode(RuntimeConfigInvalidValueError, "runtime_config_invalid_value"),
    McpErrorCode(RuntimeConfigPersistenceError, "runtime_config_write_failed"),
    McpErrorCode(RuntimeConfigUnavailableError, "runtime_config_unavailable"),
)
"""Every error type only MCP tools report, with its code, in no particular order."""

_TOOL_ERROR_START = re.compile(r"error\[[a-z][a-z_]*\]: ")

_CODE_BY_TYPE: dict[type, str] = {entry.error_type: entry.code for entry in MCP_ERROR_CODES}


def tool_error(code: str, message: str) -> str:
    """Format a tool failure as the text an MCP client receives.

    Args:
        code: The stable code, lower snake case: an entry's code here or in
            `ps_service.api.error_codes`, or one of this module's named codes.
        message: A caller-safe message with no host, port, path or credential in it.

    Returns:
        `error[<code>]: <message>`.

    Example:
        >>> tool_error("graph_unavailable", "the policy graph database is not reachable")
        'error[graph_unavailable]: the policy graph database is not reachable'
    """
    return f"error[{code}]: {message}"


def tool_error_from(error: Exception) -> str:
    """Format a caught typed error as the text an MCP client receives.

    The REST code wins when the error's class, or its nearest listed base class, has one, so
    the client sees the same code on both surfaces. Otherwise the code comes from
    `MCP_ERROR_CODES`.

    Args:
        error: The exception the tool caught. Its message must already be caller-safe: tools
            pass only domain errors whose text carries no infrastructure detail.

    Returns:
        `error[<code>]: <str(error)>` for an error with a code, else `UNEXPECTED_ERROR_MESSAGE`,
        which carries none of the error's text.
    """
    rest_entry = api_error_code_for(error)
    if rest_entry is not None:
        return tool_error(rest_entry.code, str(error))
    for error_class in type(error).__mro__:
        code = _CODE_BY_TYPE.get(error_class)
        if code is not None:
            return tool_error(code, str(error))
    return UNEXPECTED_ERROR_MESSAGE


def is_tool_error(text: str) -> bool:
    """Return whether a tool's text result reports a failure.

    Args:
        text: The text a tool returned.

    Returns:
        `True` when `text` starts with `error[<code>]: `, the format `tool_error` produces;
        `False` for any other text, including the word "error" elsewhere in a result.
    """
    return _TOOL_ERROR_START.match(text) is not None
