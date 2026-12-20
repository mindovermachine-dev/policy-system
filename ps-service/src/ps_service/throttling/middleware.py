"""Pure ASGI middleware that answers 429 to a caller that sends requests too fast.

Two layers use the limiters in `ps_service.throttling.limiter`:

- `AddressThrottleMiddleware` keys on the client address. It runs before authentication, so a
  flood of requests with no token or a bad token is refused before any token check.
- `PrincipalThrottleMiddleware` keys on the verified principal (`iss`, `sub`) and the route group.
  `create_app` installs it twice: just inside REST authentication, reading `scope["ps_principal"]`,
  and inside the MCP sub-app after the MCP SDK's authentication, reading `scope["user"]`. Both
  share the same limiters, so a principal has one budget across REST and MCP.

A refused request gets HTTP 429 with the API's one error body (code `rate_limited`) and a
`Retry-After` header; the wrapped app never runs. Each refusal writes one log entry. The
in-cluster probes and the scrape route (`/livez`, `/readyz`, `/metrics`) are never throttled.

Both are pure ASGI middleware, not `BaseHTTPMiddleware`, for the same reason as the other layers in
`ps_service.main`: they send their own response and never buffer a body.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal

from fastapi import status
from fastapi.responses import JSONResponse
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser

from ps_service.api.error_handlers import error_body
from ps_service.auth.models import Principal
from ps_service.logging.facade import emit_log_entry

if TYPE_CHECKING:
    from collections.abc import Callable

    from starlette.types import ASGIApp, Receive, Scope, Send

    from ps_service.throttling.limiter import TokenBucketLimiter

type RouteGroup = Literal["default", "costly"]
"""The budget a request is counted against: `costly` for work that writes, runs a pipeline or
calls the language model, `default` for everything else."""

type PrincipalKey = tuple[str, str]
"""A verified principal as `(iss, sub)`."""

EXEMPT_PATHS: Final = frozenset({"/livez", "/readyz", "/metrics"})
"""Paths never throttled: the kubelet probes and the metrics scrape, all in-cluster."""

RATE_LIMITED_CODE: Final = "rate_limited"
_READ_METHODS: Final = frozenset({"GET", "HEAD", "OPTIONS"})
_UNKNOWN_ADDRESS: Final = "unknown"
_ANONYMOUS: Final = "anonymous"
_COMPONENT: Final = "throttling"
_ACTION: Final = "throttle_request"


@dataclass(frozen=True)
class PrincipalLimiters:
    """The per-principal limiters, one per route group; `None` turns that group's limit off.

    Attributes:
        default: Limits a principal's `default`-group requests.
        costly: Limits a principal's `costly`-group requests.
    """

    default: TokenBucketLimiter | None
    costly: TokenBucketLimiter | None

    def for_group(self, group: RouteGroup) -> TokenBucketLimiter | None:
        """Return the limiter of `group`, or `None` when its limit is off."""
        return self.default if group == "default" else self.costly


def rest_route_group(scope: Scope) -> RouteGroup:
    """Classify a REST request: a read method is `default`, any other method is `costly`."""
    return "default" if scope.get("method") in _READ_METHODS else "costly"


def mcp_route_group(_scope: Scope) -> RouteGroup:
    """Classify an MCP request: every one is `costly`, since a tool call can run any tool."""
    return "costly"


def rest_principal(scope: Scope) -> PrincipalKey | None:
    """Read the principal `RestAuthMiddleware` bound; `None` for an exempt or bypassed request."""
    principal = scope.get("ps_principal")
    return (principal.iss, principal.sub) if isinstance(principal, Principal) else None


def mcp_principal(scope: Scope) -> PrincipalKey | None:
    """Read the principal the MCP SDK's authentication bound, or `None` when there is none."""
    user = scope.get("user")
    if not isinstance(user, AuthenticatedUser):
        return None
    sub = user.access_token.subject
    iss = (user.access_token.claims or {}).get("iss")
    return (iss, sub) if isinstance(iss, str) and isinstance(sub, str) else None


class AddressThrottleMiddleware:
    """Answer 429 when one client address sends more requests than its limit allows.

    The address is `scope["client"]`, as the proxy-header layer resolved it from trusted proxies
    only. A request with no client address shares one `unknown` bucket.
    """

    def __init__(self, app: ASGIApp, *, limiter: TokenBucketLimiter | None) -> None:
        """Wrap `app`.

        Args:
            app: The downstream ASGI application.
            limiter: The address limiter; `None` turns the address limit off.
        """
        self._app = app
        self._limiter = limiter

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass the request on, or answer 429 when its address is over the limit.

        Args:
            scope: The ASGI connection scope; only `http` scopes are counted.
            receive: The ASGI receive callable, passed through.
            send: The ASGI send callable, passed through or used to send the 429.

        Side Effects:
            Takes one token from the address's bucket. On refusal, writes one log entry and
            sends the 429 response.
        """
        if self._limiter is None or scope["type"] != "http" or scope["path"] in EXEMPT_PATHS:
            await self._app(scope, receive, send)
            return
        client = scope.get("client")
        address = client[0] if client else _UNKNOWN_ADDRESS
        retry_after = self._limiter.try_acquire(address)
        if retry_after is None:
            await self._app(scope, receive, send)
            return
        _log_throttled(limit="address", route_group=None, principal_sub=None)
        await send_rate_limited(scope, receive, send, retry_after_seconds=retry_after)


class PrincipalThrottleMiddleware:
    """Answer 429 when one principal sends more requests to a route group than its limit allows.

    A request with no verified principal (an exempt path, the local-test bypass, or a missing
    token the wrapped app will refuse) passes untouched: the address limit already counted it.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        limiters: PrincipalLimiters,
        principal_of: Callable[[Scope], PrincipalKey | None],
        route_group_of: Callable[[Scope], RouteGroup],
    ) -> None:
        """Wrap `app`.

        Args:
            app: The downstream ASGI application.
            limiters: The per-group limiters, shared by every principal layer of the process.
            principal_of: Reads the verified principal from the scope.
            route_group_of: Classifies the request.
        """
        self._app = app
        self._limiters = limiters
        self._principal_of = principal_of
        self._route_group_of = route_group_of

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass the request on, or answer 429 when its principal is over the group's limit.

        Args:
            scope: The ASGI connection scope; only `http` scopes are counted.
            receive: The ASGI receive callable, passed through.
            send: The ASGI send callable, passed through or used to send the 429.

        Side Effects:
            Takes one token from the principal's bucket for the group. On refusal, writes one log
            entry and sends the 429 response.
        """
        principal = self._principal_of(scope) if scope["type"] == "http" else None
        if principal is None or scope["path"] in EXEMPT_PATHS:
            await self._app(scope, receive, send)
            return
        group = self._route_group_of(scope)
        limiter = self._limiters.for_group(group)
        retry_after = limiter.try_acquire(principal) if limiter is not None else None
        if retry_after is None:
            await self._app(scope, receive, send)
            return
        _log_throttled(limit="principal", route_group=group, principal_sub=principal[1])
        await send_rate_limited(scope, receive, send, retry_after_seconds=retry_after)


async def send_rate_limited(
    scope: Scope, receive: Receive, send: Send, *, retry_after_seconds: int
) -> None:
    """Send the 429 response: the API's error body and a `Retry-After` header.

    The message names only the wait; never the key, the limit or another caller.

    Args:
        scope: The ASGI connection scope.
        receive: The ASGI receive callable.
        send: The ASGI send callable the response is written to.
        retry_after_seconds: Whole seconds until the caller's next request will be allowed.

    Side Effects:
        Writes a complete 429 JSON response to `send`.
    """
    response = JSONResponse(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        content=error_body(
            code=RATE_LIMITED_CODE,
            message=f"Too many requests; retry after {retry_after_seconds} seconds.",
            run_id=None,
        ),
        headers={"Retry-After": str(retry_after_seconds)},
    )
    await response(scope, receive, send)


def _log_throttled(
    *,
    limit: Literal["address", "principal"],
    route_group: RouteGroup | None,
    principal_sub: str | None,
) -> None:
    """Write the one log entry of a refused request; it never holds a token or an address."""
    extra: dict[str, object] = {"limit": limit, "principal_sub": principal_sub or _ANONYMOUS}
    if route_group is not None:
        extra["route_group"] = route_group
    emit_log_entry(component=_COMPONENT, action=_ACTION, outcome="throttled", extra=extra)


__all__ = [
    "EXEMPT_PATHS",
    "RATE_LIMITED_CODE",
    "AddressThrottleMiddleware",
    "PrincipalKey",
    "PrincipalLimiters",
    "PrincipalThrottleMiddleware",
    "RouteGroup",
    "mcp_principal",
    "mcp_route_group",
    "rest_principal",
    "rest_route_group",
    "send_rate_limited",
]
