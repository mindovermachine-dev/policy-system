"""Redaction for text written to operator logs or shown to a caller.

`scrub_text` strips filesystem paths, the repo and home directories, ``host:port`` tokens and
URLs from a string. `failure_detail` turns a caught exception into the text an operator may read
in a shared log: secret-shaped spans redacted, then scrubbed, then capped at
`FAILURE_DETAIL_MAX_LEN` characters. No traceback and no ``repr`` (which can embed arguments) is
ever read.

This module lives in the logging foundation, so every layer (entrypoint, components, API, MCP)
can use the same redaction rules without importing the API entry layer.
"""

from __future__ import annotations

import re
from pathlib import Path

FAILURE_DETAIL_MAX_LEN = 300
"""Longest ``detail`` string written to the operator log."""

_REPO_ROOT: str = str(Path(__file__).resolve().parents[4])
_HOME_DIR: str = str(Path.home())

_TRAILING_PATH = r"[\w./\-]*"
_REPO_ROOT_RE = re.compile(re.escape(_REPO_ROOT) + _TRAILING_PATH)
_HOME_DIR_RE = re.compile(re.escape(_HOME_DIR) + _TRAILING_PATH)
_URL_RE = re.compile(r"https?://[^\s\"'<>]+")
_HOST_PORT_RE = re.compile(r"\b[\w.\-]+:\d{2,5}\b")
_ABS_PATH_RE = re.compile(r"(?:/[\w.\-]+){2,}/?")
_HOME_TILDE_RE = re.compile(r"~(?:/[\w.\-]+)*")
_ENV_HOME_RE = re.compile(r"\$HOME(?:/[\w.\-]+)*")

_PATH_PLACEHOLDER = "[redacted-path]"
_URL_PLACEHOLDER = "[redacted-url]"
_ADDR_PLACEHOLDER = "[redacted-addr]"

_SECRET_PLACEHOLDER = "[redacted-secret]"  # noqa: S105 - a redaction marker, not a credential
_BEARER_RE = re.compile(r"(?i)\b(bearer|basic)\s+[\w.~+/=\-]+")
_ASSIGNMENT_RE = re.compile(
    r"(?i)\b(?:[\w\-]*(?:api[_-]?key|token|secret|password|passwd|authorization))\s*[=:]\s*\S+"
)


def scrub_text(text: str) -> str:
    """Strip filesystem paths, the repo/home dirs, ``host:port`` tokens, and URLs.

    Applied to every message surfaced to a caller or written to the operator log, so a detail
    string cannot reveal where the service runs. Regexes are bounded (a single character-class
    quantifier each, no nested quantifiers) so no input causes catastrophic backtracking.

    Args:
        text: The raw message; any string, including empty.

    Returns:
        The message with each repo-root, home-directory, URL, ``host:port``, absolute-path,
        ``~`` and ``$HOME`` span replaced by a fixed ``[redacted-...]`` placeholder. Text with
        no such span is returned unchanged.
    """
    scrubbed = _REPO_ROOT_RE.sub(_PATH_PLACEHOLDER, text)
    scrubbed = _HOME_DIR_RE.sub(_PATH_PLACEHOLDER, scrubbed)
    scrubbed = _URL_RE.sub(_URL_PLACEHOLDER, scrubbed)
    scrubbed = _HOST_PORT_RE.sub(_ADDR_PLACEHOLDER, scrubbed)
    scrubbed = _ABS_PATH_RE.sub(_PATH_PLACEHOLDER, scrubbed)
    scrubbed = _HOME_TILDE_RE.sub(_PATH_PLACEHOLDER, scrubbed)
    return _ENV_HOME_RE.sub(_PATH_PLACEHOLDER, scrubbed)


def failure_detail(exc: BaseException) -> str:
    """Return a caught exception's message, made safe for the operator log.

    The text an operator reads server-side to find the real cause of a failure must not leak
    credentials, addresses or local paths. Never raises, so it can sit inside an ``except``
    block without masking the failure being handled.

    Args:
        exc: The caught exception. Only ``str(exc)`` is used; the traceback and ``repr``
            (which can embed arguments) are never read.

    Returns:
        ``str(exc)`` with bearer/basic tokens and ``key=value`` secrets replaced by
        ``[redacted-secret]``, then URLs, host:port tokens and filesystem paths scrubbed, cut to
        at most ``FAILURE_DETAIL_MAX_LEN`` characters. An exception with an empty message
        yields an empty string. When the exception's own ``__str__`` raises, the exception's
        class name is returned instead.
    """
    try:
        raw = str(exc)
    except Exception:  # noqa: BLE001 - a broken __str__ must not mask the failure being logged
        return type(exc).__name__[:FAILURE_DETAIL_MAX_LEN]
    text = _BEARER_RE.sub(_SECRET_PLACEHOLDER, raw)
    text = _ASSIGNMENT_RE.sub(_SECRET_PLACEHOLDER, text)
    return scrub_text(text)[:FAILURE_DETAIL_MAX_LEN]
