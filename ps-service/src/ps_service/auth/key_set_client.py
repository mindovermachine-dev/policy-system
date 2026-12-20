"""A `jwt.PyJWKClient` that reads the issuer's signing-key set under the upstream response limit.

`PyJWKClient` reads the key set with an unbounded `urllib` read. `BoundedPyJWKClient` replaces
only that fetch, through the `fetch_data` override `PyJWKClient` supports, and reads the body with
`ps_service.upstream_response.read_response_body`. Like the base fetch, it follows no redirect.
Caching, key matching and the refetch-once on an unknown `kid` stay `PyJWKClient`'s own.
"""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from typing import TYPE_CHECKING, override

import jwt

from ps_service.upstream_response import UpstreamResponseTooLargeError, read_response_body

if TYPE_CHECKING:
    from email.message import Message
    from typing import IO


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    """Turn every redirect into an error, so the key set is read only from the configured URL."""

    @override
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],  # noqa: V107 - parameter fixed by HTTPRedirectHandler
        code: int,
        msg: str,
        headers: Message,
        newurl: str,  # noqa: V107 - parameter fixed by HTTPRedirectHandler
    ) -> urllib.request.Request | None:
        """Refuse the redirect; `urllib` then raises `HTTPError` for the 3xx status.

        Args:
            req: The request that was redirected.
            fp: The redirect response body.
            code: The 3xx status.
            msg: The status reason.
            headers: The redirect response headers.
            newurl: Where the server redirects to; never followed.

        Returns:
            Always `None`.
        """
        return None


class BoundedPyJWKClient(jwt.PyJWKClient):
    """A `jwt.PyJWKClient` whose key-set fetch is bounded by the upstream response limit."""

    @override
    def fetch_data(self) -> object:
        """Fetch and parse the signing-key set from `self.uri`.

        `PyJWKClient.get_jwk_set` checks the returned value and caches it; a raised error leaves
        any cached key set untouched.

        Returns:
            The parsed JSON body.

        Raises:
            jwt.PyJWKClientConnectionError: The request failed, was redirected, timed out, or the
                body is larger than the upstream response limit. The message names the URL and
                never contains the body.
            jwt.PyJWKClientError: The body is not valid JSON.

        Side Effects:
            One outbound HTTP GET to `self.uri`.
        """
        request = urllib.request.Request(url=self.uri, headers=self.headers)  # noqa: S310 -- the jwks_uri comes from the operator-configured issuer's discovery document
        opener = urllib.request.build_opener(_RefuseRedirects())
        try:
            with opener.open(request, timeout=self.timeout) as response:
                body = read_response_body(response)
        except (
            urllib.error.URLError,
            TimeoutError,
            http.client.HTTPException,
            UpstreamResponseTooLargeError,
        ) as exc:
            if isinstance(exc, urllib.error.HTTPError):
                exc.close()
            message = f"fetching the signing-key set from {self.uri} failed: {exc}"
            raise jwt.PyJWKClientConnectionError(message) from exc
        try:
            parsed: object = json.loads(body)
        except json.JSONDecodeError as exc:
            message = f"the signing-key set from {self.uri} is not valid JSON"
            raise jwt.PyJWKClientError(message) from exc
        return parsed
