"""Issue the first owner's passkey link through Authentik's admin API.

A new installation has no account that can sign in, because accounts have no password and a passkey
can be registered only from a link. `issue_owner_link` creates the owner's account when it is
missing and returns a single-use link on which the owner registers a passkey. It uses PS Service's
own service credential, and is meant for an operator with access to the pod: no REST route or MCP
tool exposes it.

`scripts/lib/authentik-owner.sh` performs the same steps for the deploy scripts; the Authentik
paths, the group name and the blueprint name here must stay equal to the ones there.

Error messages name only an HTTP status or an exception type, because the request carries the
credential and some transport exceptions echo request internals.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import TYPE_CHECKING, Final, cast
from urllib.parse import quote, urlsplit

from ps_service.audit import AuditContext, AuditTarget, record_follow_up_row, record_opening_row
from ps_service.invitations.audit_actions import OWNER_ENROLMENT_LINK_ACTION, USER_RESOURCE_TYPE
from ps_service.invitations.errors import OwnerLinkError
from ps_service.upstream_response import UpstreamResponseTooLargeError, read_response_body

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from ps_service.audit import AuditStore
    from ps_service.invitations.client import AuthentikTransport
    from ps_service.logging.emitter import LogEmitter

ADMIN_GROUP_NAME: Final = "authentik Admins"
BLUEPRINT_NAME: Final = "PS Service — bundled Authentik setup (issue #129)"
LINK_VALID_MINUTES: Final = 30
OWNER_ENROLMENT_ACTOR: Final = ("system:owner-enrolment", "system")
"""The `(subject, issuer)` the audit row is attributed to: the operator's command."""

_COMPONENT = "invitations"
_TIMEOUT_SECONDS = 30.0
_EMAIL_PATTERN = re.compile(r"[^\s@]+@[^\s@]+")


@dataclass(frozen=True, slots=True)
class SetupWait:
    """How long to wait for Authentik to apply the bundled blueprint.

    On a new installation Authentik answers about a minute before its worker has applied the
    blueprint, and a blueprint that lands in `error` stays there until it is applied again.

    Attributes:
        attempts: How many times to read the blueprint's status; at least 1.
        interval_seconds: Pause between two reads.
        reapplies: How many times to apply a blueprint again after it reports `error`.
        sleep: Pauses the process; tests inject a fake.
    """

    attempts: int = 90
    interval_seconds: float = 2.0
    reapplies: int = 3
    sleep: Callable[[float], None] = time.sleep


@dataclass(frozen=True, slots=True)
class AuthentikAdmin:
    """Where and how to reach Authentik's admin API.

    Attributes:
        base_url: Address PS Service reaches Authentik at, including its path prefix.
        token: PS Service's service credential; excluded from `repr`.
        public_url: Address the owner's browser reaches Authentik at; the link is built on it.
        transport: Performs the HTTP round-trip; tests inject a fake.
    """

    base_url: str
    token: str = field(repr=False)
    public_url: str
    transport: AuthentikTransport = urllib.request.urlopen

    def call(
        self, method: str, path: str, *, doing: str, body: Mapping[str, object] | None = None
    ) -> object:
        """Call one admin API operation.

        Args:
            method: HTTP method.
            path: Path below `/api/v3`, with any query string already encoded.
            doing: What the call is for, as in "looking up the owner"; used in the error message.
            body: JSON body, or `None` for none.

        Returns:
            The decoded JSON response, or `None` for an empty one.

        Raises:
            OwnerLinkError: Authentik rejected the credential, answered with another error status,
                could not be reached, or sent a body that is not JSON or is larger than the
                upstream response limit.

        Side Effects:
            One outbound HTTP request.
        """
        request = urllib.request.Request(  # noqa: S310 -- the base URL is operator configuration, not caller input
            f"{self.base_url.rstrip('/')}/api/v3{path}",
            data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
            method=method,
        )
        try:
            with self.transport(request, timeout=_TIMEOUT_SECONDS) as response:
                raw = read_response_body(response)
            return cast("object", json.loads(raw)) if raw else None
        except urllib.error.HTTPError as exc:
            if exc.code in {HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN}:
                raise OwnerLinkError(
                    f"Authentik rejected PS Service's API token (HTTP {exc.code}) while {doing}",
                    reason_code="token_rejected",
                ) from exc
            raise OwnerLinkError(
                f"Authentik answered HTTP {exc.code} while {doing}",
                reason_code="upstream_http_error",
            ) from exc
        except UpstreamResponseTooLargeError as exc:
            raise OwnerLinkError(
                f"Authentik's response exceeds the {exc.max_bytes}-byte limit while {doing}",
                reason_code="upstream_unreachable",
            ) from exc
        except Exception as exc:
            raise OwnerLinkError(
                f"Authentik could not be reached while {doing} ({type(exc).__name__})",
                reason_code="upstream_unreachable",
            ) from exc


def issue_owner_link(
    admin: AuthentikAdmin,
    email: str,
    *,
    audit_store: AuditStore,
    wait: SetupWait | None = None,
    emitter: LogEmitter | None = None,
) -> str | None:
    """Return a single-use link on which the owner registers a passkey.

    Business Rules:
        - An owner who already has a registered authenticator gets no link, and nothing changes.
        - The audit row is written before anything is created (fail closed).
        - The account has no password and belongs to Authentik's administrator group.
        - If a step after the account's creation fails, the account is deleted again. An account
          that existed before is never deleted.

    Args:
        admin: Authentik's admin API and the credential for it.
        email: The owner's email; it becomes the Authentik username, and so the token subject.
        audit_store: Where the `owner.enrolment_link` rows are written.
        wait: How long to wait for the bundled blueprint; `None` uses the defaults.
        emitter: Log emitter for an audit-write failure; `None` uses the process default.

    Returns:
        The link, valid for `LINK_VALID_MINUTES`, or `None` when the owner is already registered.

    Raises:
        OwnerLinkError: `email` is not an email address, or an Authentik step failed.
        AuditTrailUnavailableError: The opening row could not be written; nothing was created.

    Side Effects:
        May apply the bundled blueprint again, creates the account and a recovery link in
        Authentik, and writes one or two audit rows.
    """
    if _EMAIL_PATTERN.fullmatch(email) is None:
        raise OwnerLinkError(
            "The configured owner is not an email address", reason_code="unexpected_error"
        )
    admin.call("GET", "/core/users/me/", doing="checking PS Service's API token")
    _wait_for_setup(admin, wait or SetupWait())
    user_pk = _find_by(admin, "/core/users/", "username", email, doing="looking up the owner")
    if user_pk is not None and _has_authenticator(admin, user_pk):
        return None
    audit = AuditContext(actor=OWNER_ENROLMENT_ACTOR, store=audit_store)
    target = AuditTarget(
        action=OWNER_ENROLMENT_LINK_ACTION,
        resource_type=USER_RESOURCE_TYPE,
        resource_id=email,
        log_resource_id=False,  # the owner's email is personal data: audited, never logged
    )
    details = {"creates_user": user_pk is None}
    record_opening_row(audit, target, component=_COMPONENT, details=details, emitter=emitter)
    try:
        if user_pk is not None:
            return _create_link(admin, user_pk)
        return _create_user_and_link(admin, email)
    except OwnerLinkError as exc:
        record_follow_up_row(
            audit,
            target,
            component=_COMPONENT,
            outcome="failed",
            details={**details, "reason_code": exc.reason_code},
            emitter=emitter,
        )
        raise


def _wait_for_setup(admin: AuthentikAdmin, wait: SetupWait) -> None:
    """Block until the bundled blueprint is applied; apply it again while it reports `error`."""
    doing = "reading the status of its setup"
    path = f"/managed/blueprints/?name={quote(BLUEPRINT_NAME, safe='')}"
    reapplies_left = wait.reapplies
    for attempt in range(wait.attempts):
        if attempt:
            wait.sleep(wait.interval_seconds)
        blueprint = _first_match(admin.call("GET", path, doing=doing), "name", BLUEPRINT_NAME)
        status = blueprint.get("status") if blueprint else None
        if status == "successful":
            return
        if blueprint and status == "error" and reapplies_left:
            reapplies_left -= 1
            admin.call(
                "POST",
                f"/managed/blueprints/{_pk(blueprint, doing=doing)}/apply/",
                doing="repeating its setup",
            )
    raise OwnerLinkError(
        "Authentik has not finished its setup; check the log of its worker",
        reason_code="setup_incomplete",
    )


def _create_user_and_link(admin: AuthentikAdmin, email: str) -> str:
    group_pk = _find_by(
        admin, "/core/groups/", "name", ADMIN_GROUP_NAME, doing="looking up the administrator group"
    )
    if group_pk is None:
        raise OwnerLinkError(
            "Authentik has no administrator group yet", reason_code="setup_incomplete"
        )
    doing = "creating the owner"
    created = admin.call(
        "POST",
        "/core/users/",
        doing=doing,
        body={
            "username": email,
            "name": email,
            "email": email,
            "type": "internal",
            "is_active": True,
            "groups": [group_pk],
        },
    )
    user_pk = _pk(created, doing=doing)
    try:
        return _create_link(admin, user_pk)
    except OwnerLinkError as exc:
        try:
            admin.call("DELETE", f"/core/users/{user_pk}/", doing="removing the new owner account")
        except OwnerLinkError:
            exc.add_note("The new owner account could not be removed; running again reuses it.")
        raise


def _create_link(admin: AuthentikAdmin, user_pk: str) -> str:
    doing = "creating the passkey link"
    payload = admin.call(
        "POST",
        f"/core/users/{user_pk}/recovery/?token_duration=minutes={LINK_VALID_MINUTES}",
        doing=doing,
    )
    link = cast("dict[str, object]", payload).get("link") if isinstance(payload, dict) else None
    if not isinstance(link, str) or not link:
        raise _malformed(doing)
    return _on_public_url(link, admin.public_url)


def _on_public_url(link: str, public_url: str) -> str:
    """Move `link` to the public address, without doubling a path prefix both already have."""
    base = public_url.rstrip("/")
    prefix = urlsplit(base).path
    parts = urlsplit(link)
    path = parts.path
    if prefix and path.startswith(f"{prefix}/"):
        path = path.removeprefix(prefix)
    return f"{base}{path}?{parts.query}" if parts.query else f"{base}{path}"


def _has_authenticator(admin: AuthentikAdmin, user_pk: str) -> bool:
    doing = "checking the owner's passkeys"
    # The list across all device types: the passkey-only list ignores the `user` filter.
    devices = admin.call("GET", f"/authenticators/admin/all/?user={user_pk}", doing=doing)
    if not isinstance(devices, list):
        raise _malformed(doing)
    return bool(cast("list[object]", devices))


def _find_by(admin: AuthentikAdmin, path: str, key: str, value: str, *, doing: str) -> str | None:
    payload = admin.call("GET", f"{path}?{key}={quote(value, safe='')}", doing=doing)
    row = _first_match(payload, key, value)
    return None if row is None else _pk(row, doing=doing)


def _first_match(payload: object, key: str, value: str) -> dict[str, object] | None:
    """Return the first result whose `key` equals `value`; a filter alone is not trusted."""
    if not isinstance(payload, dict):
        return None
    results = cast("dict[str, object]", payload).get("results")
    if not isinstance(results, list):
        return None
    for row in cast("list[object]", results):
        if isinstance(row, dict) and cast("dict[str, object]", row).get(key) == value:
            return cast("dict[str, object]", row)
    return None


def _pk(row: object, *, doing: str) -> str:
    pk = cast("dict[str, object]", row).get("pk") if isinstance(row, dict) else None
    if not isinstance(pk, int | str) or pk == "":
        raise _malformed(doing)
    return str(pk)


def _malformed(doing: str) -> OwnerLinkError:
    return OwnerLinkError(
        f"Authentik sent an unexpected response while {doing}", reason_code="unexpected_error"
    )
