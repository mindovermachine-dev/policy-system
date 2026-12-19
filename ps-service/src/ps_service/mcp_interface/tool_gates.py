"""Declarative role gates for MCP tools.

A tool is registered through `gated_tool`, which records its `ToolGate` declaration in the
registry of its server and, for a `ROLE` gate, wraps the tool so the role check runs once, before
the tool body. The wrapper resolves the caller, applies the declared local-test-bypass policy, runs
the request gate (`ps_service.authz.request_gate.enforce_role_gate`, which writes the `access.gate`
audit row on a denial) and turns a denial into the tool's usual `error[<code>]: ...` return value,
logged through the same started/failed pair as any other handled tool failure.

This module cannot import `ps_service.mcp_interface.tool_core` (`tool_core` imports this module),
so the environment is handed in: a `GateEnvironment` of callables for the configuration loader, the
caller resolver, the store and graph factories and the action runner.

A tool that needs the environment takes it as its first parameter, named `environment`. The
function stays a plain module-level function; `bind_environment` returns the callable the server
registers, with that parameter bound and hidden from the tool's published input schema.

Public names: `GateKind`, `BypassPolicy`, `ToolGate`, `GateEnvironment`, the factory protocols,
`ToolDeclaration`, `ToolGroupRegistrar`, `gated_tool`, `bind_environment`,
`declaration_of`, `attach_declaration`, `register_declared_tools`,
`lifecycle_role_enforcer`, `install_strict_arguments`.
"""

from __future__ import annotations

import dataclasses
import functools
import inspect
from collections.abc import Mapping
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Protocol, cast

from mcp.types import CallToolResult, TextContent

from ps_service.api.errors import AccessDeniedError, AuthorizationStoreUnavailableError
from ps_service.audit.actor import resolve_audit_actor
from ps_service.audit.store import AuditChainVerifier, AuditStore
from ps_service.authz.request_gate import RoleGate, enforce_role_gate
from ps_service.mcp_interface.tool_errors import tool_error, tool_error_from

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from mcp.server import MCPServer
    from mcp.server.context import CallNext, HandlerResult, ServerRequestContext

    from ps_service.authz.models import AccessRole
    from ps_service.authz.store import AccessRoleStore
    from ps_service.config import ServiceConfig
    from ps_service.ingestion_runs import IngestionRunStore
    from ps_service.passkey_signing.store import PendingApprovalStore
    from ps_service.query_engine.falkordb_client import GraphHandle
    from ps_service.runtime_config import RuntimeConfigStore

type ToolResult = dict[str, object] | str
type ToolGroupRegistrar = Callable[[MCPServer, GateEnvironment, dict[str, ToolGate]], None]


class GateKind(StrEnum):
    """How a tool's access is controlled.

    Members: `ROLE` (the wrapper runs the role gate before the tool body), `BODY` (the tool body
    runs the role gate for one branch), `AUTHENTICATED_ONLY` (any authenticated caller; needs a
    `reason`), `SELF_AUDITED` (the tool's service layer enforces access and writes its own denial
    row; needs a `reason`).
    """

    ROLE = "role"
    BODY = "body"
    AUTHENTICATED_ONLY = "authenticated_only"
    SELF_AUDITED = "self_audited"


class BypassPolicy(StrEnum):
    """What a gate does under the local-test authentication bypass.

    Members: `SKIP` (the gate is not run), `REFUSE` (no verified identity exists under the bypass,
    so the call is refused with the unauthenticated message), `LIFECYCLE_IDENTITY` (the role check
    runs for the policy-lifecycle fallback identity), `NOT_APPLICABLE` (no role gate).
    """

    SKIP = "skip"
    REFUSE = "refuse"
    LIFECYCLE_IDENTITY = "lifecycle_identity"
    NOT_APPLICABLE = "not_applicable"


@dataclasses.dataclass(frozen=True, slots=True)
class ToolGate:
    """One tool's access declaration.

    Attributes:
        kind: How access is controlled.
        role: The minimum `AccessRole`; required for `ROLE` and `BODY`, absent otherwise.
        bypass: The local-test-bypass policy; `NOT_APPLICABLE` when there is no role gate.
        unauthenticated_message: The `error[<code>]: ...` string returned when no verified caller is
            bound; required for `ROLE` and `BODY`.
        reason: Why the tool needs no role gate; required for `AUTHENTICATED_ONLY` and
            `SELF_AUDITED`.

    Raises:
        ValueError: at construction when the fields do not fit `kind`.
    """

    kind: GateKind
    role: AccessRole | None = None
    bypass: BypassPolicy = BypassPolicy.NOT_APPLICABLE
    unauthenticated_message: str | None = None
    reason: str | None = None

    def __post_init__(self) -> None:
        """Reject a declaration whose fields do not match its kind."""
        has_role_gate = self.kind in {GateKind.ROLE, GateKind.BODY}
        if has_role_gate != (self.role is not None):
            message = f"a {self.kind} gate {'requires' if has_role_gate else 'forbids'} a role"
            raise ValueError(message)
        if has_role_gate and self.unauthenticated_message is None:
            message = f"a {self.kind} gate requires an unauthenticated_message"
            raise ValueError(message)
        needs_reason = self.kind in {GateKind.AUTHENTICATED_ONLY, GateKind.SELF_AUDITED}
        if needs_reason and not self.reason:
            message = f"a {self.kind} gate requires a reason"
            raise ValueError(message)


@dataclasses.dataclass(frozen=True, slots=True)
class ToolDeclaration:
    """The name and gate a tool function is registered with.

    Attributes:
        name: The registered tool name.
        gate: The tool's access declaration.
    """

    name: str
    gate: ToolGate


_DECLARATION_ATTRIBUTE = "__tool_declaration__"


def attach_declaration[F: Callable[..., Any]](tool: F, declaration: ToolDeclaration) -> F:
    """Record `declaration` on `tool` and return `tool` itself."""
    vars(tool)[_DECLARATION_ATTRIBUTE] = declaration
    return tool


def declaration_of(tool: Callable[..., Any]) -> ToolDeclaration:
    """Return the declaration recorded on `tool`.

    Raises:
        ValueError: `tool` carries no declaration.
    """
    declaration = vars(tool).get(_DECLARATION_ATTRIBUTE)
    if not isinstance(declaration, ToolDeclaration):
        message = f"{getattr(tool, '__name__', tool)!r} is not a declared tool"
        raise ValueError(message)  # noqa: TRY004
    return declaration


class ChainVerifyingAuditStore(AuditStore, AuditChainVerifier, Protocol):
    """An audit store that also verifies its own hash chain, as the production store does."""


class RoleStoreFactory(Protocol):
    """Builds the access-role store for a configuration, over the given audit store."""

    def __call__(self, config: ServiceConfig, /, *, audit_store: AuditStore) -> AccessRoleStore:
        """Return the access-role store that records its changes through `audit_store`."""
        ...


class IngestionRunStoreFactory(Protocol):
    """Builds the ingestion-run store for a configuration, over the given audit store."""

    def __call__(self, config: ServiceConfig, /, *, audit_store: AuditStore) -> IngestionRunStore:
        """Return the ingestion-run store that records its changes through `audit_store`."""
        ...


class RuntimeConfigStoreFactory(Protocol):
    """Builds the runtime-config store for a configuration, over the given audit store."""

    def __call__(self, config: ServiceConfig, /, *, audit_store: AuditStore) -> RuntimeConfigStore:
        """Return the runtime-config store that records its changes through `audit_store`."""
        ...


@dataclasses.dataclass(frozen=True, slots=True)
class GateEnvironment:
    """The server-side collaborators the MCP tools and their gate wrappers need.

    A store that records audit rows is built over an audit store, so use the composition methods
    (`access_role_store`, `ingestion_run_store`, `runtime_config_store`) rather than the bare
    factories: they build the audit store with `audit_store_factory`, so replacing that one
    factory reaches every store built on top of it.

    Attributes:
        load_config: Returns the service configuration.
        resolve_actor: Returns the verified `(sub, iss)` pair, or `None`.
        audit_store_factory: Builds the audit store for a configuration.
        role_store_factory: Builds the access-role store for a configuration and an audit store.
        pending_approval_store_factory: Builds the pending-approval store for a configuration.
        ingestion_run_store_factory: Builds the ingestion-run store for a configuration and an
            audit store.
        runtime_config_store_factory: Builds the runtime-config store for a configuration and an
            audit store.
        graph_factory: Opens a connection to FalkorDB and selects the configured graph.
        run_action: Runs a tool body inside the run-id-correlated started/terminal log pair.
    """

    load_config: Callable[[], ServiceConfig]
    resolve_actor: Callable[[ServiceConfig], tuple[str, str] | None]
    audit_store_factory: Callable[[ServiceConfig], ChainVerifyingAuditStore]
    role_store_factory: RoleStoreFactory
    pending_approval_store_factory: Callable[[ServiceConfig], PendingApprovalStore]
    ingestion_run_store_factory: IngestionRunStoreFactory
    runtime_config_store_factory: RuntimeConfigStoreFactory
    graph_factory: Callable[[ServiceConfig], GraphHandle]
    run_action: Callable[[str, Callable[[], ToolResult]], ToolResult]

    def access_role_store(self, config: ServiceConfig) -> AccessRoleStore:
        """Build the access-role store over the audit store this environment builds."""
        return self.role_store_factory(config, audit_store=self.audit_store_factory(config))

    def ingestion_run_store(self, config: ServiceConfig) -> IngestionRunStore:
        """Build the ingestion-run store over the audit store this environment builds."""
        return self.ingestion_run_store_factory(
            config, audit_store=self.audit_store_factory(config)
        )

    def runtime_config_store(self, config: ServiceConfig) -> RuntimeConfigStore:
        """Build the runtime-config store over the audit store this environment builds."""
        return self.runtime_config_store_factory(
            config, audit_store=self.audit_store_factory(config)
        )


_ENVIRONMENT_PARAMETER = "environment"


@dataclasses.dataclass(frozen=True, slots=True)
class _GateOutcome:
    """The result of running a gate: a refusal `message`, or `None` plus the admitted `actor`."""

    message: str | None
    actor: tuple[str, str] | None


def _check_gate(environment: GateEnvironment, name: str, gate: ToolGate) -> _GateOutcome:
    """Run `gate` for the current caller; a `None` message in the outcome means allowed."""
    config = environment.load_config()
    if gate.bypass is BypassPolicy.SKIP and config.is_local_test_bypass_active:
        return _GateOutcome(None, None)
    actor = environment.resolve_actor(config)
    if actor is None:
        return _GateOutcome(gate.unauthenticated_message, None)
    assert gate.role is not None  # noqa: S101  # guaranteed by ToolGate.__post_init__ for ROLE and BODY
    try:
        enforce_role_gate(
            RoleGate(operation=name, minimum=gate.role),
            principal=actor,
            audit_actor=actor,
            role_store=environment.access_role_store(config),
            audit_store=environment.audit_store_factory(config),
        )
    except (AccessDeniedError, AuthorizationStoreUnavailableError) as exc:
        return _GateOutcome(tool_error_from(exc), actor)
    return _GateOutcome(None, actor)


def lifecycle_role_enforcer(
    environment: GateEnvironment, name: str, gate: ToolGate
) -> Callable[[tuple[str, str]], None]:
    """Return the role enforcer that lifecycle tool `name` hands its service.

    The policy-lifecycle service runs the role check itself, after it has read the Policy, so the
    check order and responses stay as they were. The service receives this callable and calls it
    with the caller identity it resolved; the call runs the request gate for that identity and
    raises on a denial. Under the local-test bypass the role is checked for that fallback
    identity, but the `access.gate` row is attributed to the bypass sentinel, never to the
    fallback identity.

    Args:
        environment: The server-side collaborators.
        name: The registered tool name, used as the operation of the audit row.
        gate: The tool's declaration; it must be a `BODY` gate with the `LIFECYCLE_IDENTITY`
            bypass policy.

    Returns:
        A callable taking the identity whose role is checked.

    Raises:
        ValueError: `gate` is not such a declaration.
    """
    if gate.kind is not GateKind.BODY or gate.role is None:
        message = f"tool {name!r} has no body gate declaration"
        raise ValueError(message)
    if gate.bypass is not BypassPolicy.LIFECYCLE_IDENTITY:
        message = f"tool {name!r} does not use the lifecycle identity"
        raise ValueError(message)
    minimum = gate.role

    def _enforce(principal: tuple[str, str]) -> None:
        config = environment.load_config()
        audit_actor = resolve_audit_actor(
            environment.resolve_actor(config),
            is_local_test_bypass_active=config.is_local_test_bypass_active,
        )
        enforce_role_gate(
            RoleGate(operation=name, minimum=minimum),
            principal=principal,
            audit_actor=audit_actor,
            role_store=environment.access_role_store(config),
            audit_store=environment.audit_store_factory(config),
        )

    return _enforce


def _wrap(
    environment: GateEnvironment, name: str, gate: ToolGate, tool: Callable[..., Any]
) -> Callable[..., Any]:
    """Wrap `tool` so `gate` runs before it; a refusal is returned, not raised."""
    log_action = name.replace("-", "_")

    def _refusal(message: str) -> ToolResult:
        return environment.run_action(log_action, lambda: message)

    if inspect.iscoroutinefunction(tool):

        @functools.wraps(tool)
        async def _async_wrapper(*args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
            outcome = _check_gate(environment, name, gate)
            if outcome.message is not None:
                return _refusal(outcome.message)
            return await tool(*args, **kwargs)

        return _async_wrapper

    @functools.wraps(tool)
    def _wrapper(*args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
        outcome = _check_gate(environment, name, gate)
        if outcome.message is not None:
            return _refusal(outcome.message)
        return tool(*args, **kwargs)

    return _wrapper


def bind_environment(tool: Callable[..., Any], environment: GateEnvironment) -> Callable[..., Any]:
    """Return `tool` with its leading `environment` parameter bound to `environment`.

    A tool whose first parameter is not named `environment` is returned unchanged. Otherwise the
    result is a sync or async wrapper that calls `tool(environment, ...)`, and its signature is
    `tool`'s without that parameter, so the MCP SDK builds the input schema and injects a `Context`
    parameter from the remaining parameters only.

    Args:
        tool: The tool function.
        environment: The server-side collaborators to pass as the first argument.

    Returns:
        The callable to register on the server.
    """
    parameters = list(inspect.signature(tool).parameters.values())
    if not parameters or parameters[0].name != _ENVIRONMENT_PARAMETER:
        return tool
    signature = inspect.signature(tool, eval_str=True)
    remaining = list(signature.parameters.values())[1:]

    if inspect.iscoroutinefunction(tool):

        @functools.wraps(tool)
        async def _async_bound(*args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
            return await tool(environment, *args, **kwargs)

        bound: Callable[..., Any] = _async_bound
    else:

        @functools.wraps(tool)
        def _bound(*args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
            return tool(environment, *args, **kwargs)

        bound = _bound
    cast("Any", bound).__signature__ = signature.replace(parameters=remaining)
    return bound


def register_declared_tools(
    server: MCPServer,
    environment: GateEnvironment,
    gates: dict[str, ToolGate],
    tools: Iterable[Callable[..., Any]],
) -> None:
    """Register each declared tool function on `server`, in the order given.

    Args:
        server: The MCP server the tools are registered on.
        environment: The server-side collaborators the tools and their gate wrappers use.
        gates: The registry that records this server's declarations.
        tools: Functions carrying a declaration (see `declared_tool` in `tool_core`).

    Raises:
        ValueError: A function carries no declaration, or a tool name is already declared in
            `gates`.
    """
    register = gated_tool(server, environment, gates)
    for tool in tools:
        declaration = declaration_of(tool)
        register(declaration.name, declaration.gate)(tool)


def install_strict_arguments(server: MCPServer) -> None:
    """Make every tool of `server` reject an argument its published input schema does not declare.

    The MCP SDK drops unknown arguments silently, so a caller that still sends a parameter a tool
    no longer has would run a different call than it meant. The check is server middleware: it
    runs before the tool, answers with an error result naming the unknown arguments, and leaves
    the published schemas untouched.

    Args:
        server: The server whose `tools/call` requests are checked.

    Side Effects:
        Appends one middleware to the server's middleware chain.
    """

    async def _strict(ctx: ServerRequestContext[Any, Any], call_next: CallNext) -> HandlerResult:
        params = ctx.params
        if ctx.method == "tools/call" and params is not None:
            arguments = params.get("arguments")
            if isinstance(arguments, Mapping):
                tools = {tool.name: tool for tool in await server.list_tools()}
                tool = tools.get(str(params.get("name")))
                if tool is not None:
                    declared = set(tool.input_schema.get("properties", {}))
                    unknown = sorted(
                        str(name) for name in set(cast("Mapping[str, Any]", arguments)) - declared
                    )
                    if unknown:
                        return CallToolResult(
                            is_error=True,
                            content=[
                                TextContent(
                                    type="text",
                                    text=tool_error(
                                        "unknown_argument",
                                        f"unknown argument(s) for {tool.name}: "
                                        f"{', '.join(unknown)}",
                                    ),
                                )
                            ],
                        )
        return await call_next(ctx)

    server.middleware.append(_strict)


def gated_tool(
    server: MCPServer,
    environment: GateEnvironment,
    gates: dict[str, ToolGate],
) -> Callable[[str, ToolGate], Callable[[Callable[..., Any]], Callable[..., Any]]]:
    """Return the registration decorator factory for `server`.

    Usage: `@gated_tool(server, environment)("tool-name", ToolGate(...))`. The declaration is
    recorded in `gates` for every kind; a `ROLE` tool is additionally
    wrapped so the role gate runs before its body. The decorated name stays bound to the wrapped
    callable, so a direct call is gated too.

    Args:
        server: The MCP server the tool is registered on.
        environment: The server-side collaborators the wrapper uses.
        gates: The registry that records this server's declarations.

    Returns:
        A factory taking the registered tool name and its `ToolGate` and returning the decorator.

    Raises:
        ValueError: at registration when the tool name already has a declaration.
    """

    def _factory(name: str, gate: ToolGate) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        def _decorate(tool: Callable[..., Any]) -> Callable[..., Any]:
            if name in gates:
                message = f"tool {name!r} already has a gate declaration"
                raise ValueError(message)
            gates[name] = gate
            bound = bind_environment(tool, environment)
            registered = (
                _wrap(environment, name, gate, bound) if gate.kind is GateKind.ROLE else bound
            )
            return server.tool(name=name)(registered)

        return _decorate

    return _factory


__all__ = [
    "BypassPolicy",
    "GateEnvironment",
    "GateKind",
    "IngestionRunStoreFactory",
    "RoleStoreFactory",
    "RuntimeConfigStoreFactory",
    "ToolDeclaration",
    "ToolGate",
    "ToolGroupRegistrar",
    "attach_declaration",
    "bind_environment",
    "declaration_of",
    "gated_tool",
    "install_strict_arguments",
    "lifecycle_role_enforcer",
    "register_declared_tools",
]
