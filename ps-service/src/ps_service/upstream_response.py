"""Bounded reading of the response bodies PS Service fetches from upstream services.

PS Service fetches from Cellar/ELI, the curated-content source, the OIDC issuer and Authentik.
Each body is read only up to a byte limit, so a faulty or hostile upstream cannot exhaust the
process's memory with an oversized or endless response.

The limit is process-wide: the Process Harness calls `configure_max_response_bytes` once at
startup with `ServiceConfig.max_upstream_response_bytes`, and every fetch reads its body through
`read_response_body`. One process-wide default is acceptable for this single infrastructure
setting, as it is for the logging facade's default emitter, and a test can set its own value.
"""

from __future__ import annotations

from typing import Final, Protocol

DEFAULT_MAX_RESPONSE_BYTES: Final = 104_857_600  # 100 MiB
_READ_CHUNK_BYTES: Final = 65_536

_max_response_bytes = DEFAULT_MAX_RESPONSE_BYTES


class UpstreamResponseTooLargeError(Exception):
    """An upstream response body is larger than the configured byte limit.

    Raised by `read_response_body` after it has read one byte past the limit, so no more than
    `max_bytes + 1` bytes of the body are ever held. The message names the limit and never
    contains any of the body. Each fetch maps this error to its own component's error type.

    Attributes:
        max_bytes: The byte limit the body exceeded.
    """

    def __init__(self, max_bytes: int) -> None:
        """Build the error for a body larger than `max_bytes`.

        Args:
            max_bytes: The byte limit the body exceeded; positive.
        """
        super().__init__(f"upstream response body exceeds the {max_bytes}-byte limit")
        self.max_bytes = max_bytes


class ResponseBody(Protocol):
    """The response shape `read_response_body` reads from.

    `http.client.HTTPResponse`, which `urllib.request.urlopen` returns, satisfies it.
    """

    def read(self, amount: int, /) -> bytes:  # noqa: V107 - protocol parameter names the call contract
        """Read up to `amount` bytes of the body.

        Args:
            amount: The most bytes to return; positive.

        Returns:
            Up to `amount` bytes; `b""` once the body is exhausted.
        """
        ...


def configure_max_response_bytes(max_bytes: int) -> None:
    """Set the process-wide byte limit for every upstream response body.

    Args:
        max_bytes: The largest accepted body, in bytes; positive.

    Raises:
        ValueError: If `max_bytes` is zero or less.

    Side Effects:
        Replaces the limit that every later `read_response_body` call enforces.
    """
    global _max_response_bytes  # noqa: PLW0603 -- the one process-wide limit (see module docstring)
    if max_bytes <= 0:
        message = f"the upstream response byte limit must be positive, got {max_bytes}"
        raise ValueError(message)
    _max_response_bytes = max_bytes


def max_response_bytes() -> int:
    """Return the process-wide byte limit for upstream response bodies.

    Returns:
        The limit in bytes: the last value given to `configure_max_response_bytes`, or
        `DEFAULT_MAX_RESPONSE_BYTES` if it was never called.
    """
    return _max_response_bytes


def reset_for_tests() -> None:
    """Restore the process-wide limit to `DEFAULT_MAX_RESPONSE_BYTES`.

    Lets the test suite undo a test's `configure_max_response_bytes` call, so no limit leaks
    into the next test.

    Side Effects:
        Replaces the process-wide limit.
    """
    global _max_response_bytes  # noqa: PLW0603 -- the one process-wide limit (see module docstring)
    _max_response_bytes = DEFAULT_MAX_RESPONSE_BYTES


def read_response_body(response: ResponseBody) -> bytes:
    """Read a whole upstream response body, refusing one larger than the process-wide limit.

    Reads in chunks and stops one byte past the limit, so an oversized or endless body never
    fills memory.

    Args:
        response: The open response to read; read to its end unless it is too large.

    Returns:
        The complete body; `b""` for an empty one.

    Raises:
        UpstreamResponseTooLargeError: The body has more bytes than the limit.

    Side Effects:
        Consumes bytes from `response`. Writes no log entry: the calling fetch maps the error to
        its own component's error type, whose handling logs it.
    """
    limit = _max_response_bytes
    chunks: list[bytes] = []
    total = 0
    while chunk := response.read(min(_READ_CHUNK_BYTES, limit + 1 - total)):
        chunks.append(chunk)
        total += len(chunk)
        if total > limit:
            raise UpstreamResponseTooLargeError(limit)
    return b"".join(chunks)
