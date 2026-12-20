"""Public API for `ps_service.throttling`.

Purpose: request throttling for PS Service. A bounded, in-memory token-bucket limiter per client
address and per verified principal and route group; a caller over its limit gets HTTP 429 with
the API's error body and a `Retry-After` header. The process harness builds the limiters from
`ServiceConfig` and installs the middleware.

Exports: `TokenBucketLimiter`, `AddressThrottleMiddleware`, `PrincipalThrottleMiddleware`,
`PrincipalLimiters`, the principal readers and route-group classifiers for REST and MCP, and
`RATE_LIMITED_CODE`.
"""

from ps_service.throttling.limiter import TokenBucketLimiter
from ps_service.throttling.middleware import (
    EXEMPT_PATHS,
    RATE_LIMITED_CODE,
    AddressThrottleMiddleware,
    PrincipalKey,
    PrincipalLimiters,
    PrincipalThrottleMiddleware,
    RouteGroup,
    mcp_principal,
    mcp_route_group,
    rest_principal,
    rest_route_group,
)

__all__ = [
    "EXEMPT_PATHS",
    "RATE_LIMITED_CODE",
    "AddressThrottleMiddleware",
    "PrincipalKey",
    "PrincipalLimiters",
    "PrincipalThrottleMiddleware",
    "RouteGroup",
    "TokenBucketLimiter",
    "mcp_principal",
    "mcp_route_group",
    "rest_principal",
    "rest_route_group",
]
