"""Operator command that prints the link on which the first owner registers a passkey.

Run it in the PS Service pod after installing the Helm chart:
`kubectl exec deploy/policy-system-ps-service -- python -m ps_service.invitations.owner_link`.
It takes no arguments: the owner is the configured bootstrap owner
(`PS_AUTHZ_BOOTSTRAP_OWNER_SUBJECT`), and Authentik's address and credential are the ones PS
Service already uses. Running it again replaces an expired link; once the owner has a passkey it
changes nothing.

Output: the result goes to stdout, an error to stderr. Exit codes: 0 a link was printed or the
owner is already registered, 1 failure, 2 usage error.

The link is a credential. It is printed once and never logged; the log entry carries only the
result, or the failure's reason code.
"""

from __future__ import annotations

import argparse
import contextlib
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ps_service.audit.errors import AuditTrailUnavailableError
from ps_service.audit.store import PsycopgAuditStore
from ps_service.config import ServiceConfigurationError, load_config
from ps_service.invitations.errors import OwnerLinkError
from ps_service.invitations.owner_enrolment import (
    LINK_VALID_MINUTES,
    AuthentikAdmin,
    SetupWait,
    issue_owner_link,
)
from ps_service.logging.errors import LoggingConfigurationError, LoggingLifecycleError
from ps_service.logging.facade import configure, emit_log_entry
from ps_service.upstream_response import configure_max_response_bytes

if TYPE_CHECKING:
    from collections.abc import Sequence

    from ps_service.audit.store import AuditStore
    from ps_service.config import ServiceConfig
    from ps_service.logging.emitter import LogEmitter

_PROG = "python -m ps_service.invitations.owner_link"
_COMPONENT = "invitations"
_LOG_ACTION = "owner_link"


@dataclass(frozen=True, slots=True)
class OwnerLinkCollaborators:
    """What the command works on, and where it logs.

    Attributes:
        admin: Authentik's admin API.
        owner_email: The configured owner.
        audit_store: Where the `owner.enrolment_link` rows are written.
        wait: How long to wait for Authentik's setup; `None` uses the defaults.
        emitter: Log emitter; `None` uses the process default, and the entry is skipped when no
            default is installed.
    """

    admin: AuthentikAdmin
    owner_email: str
    audit_store: AuditStore
    wait: SetupWait | None = None
    emitter: LogEmitter | None = None


def collaborators_from_config(
    config: ServiceConfig, *, emitter: LogEmitter | None = None
) -> OwnerLinkCollaborators:
    """Build the command's collaborators from the service configuration.

    Args:
        config: The service configuration of the pod.
        emitter: Log emitter handed to the collaborators.

    Returns:
        Collaborators that reach the configured Authentik and state database. The link is built on
        the public Authentik URL when it is set, else on the API's base URL.

    Raises:
        ServiceConfigurationError: A required setting is unset; the message names its variable.
    """
    base_url = config.authentik_base_url
    token = config.authentik_api_token
    owner = config.authz_bootstrap_owner_subject
    if base_url is None or token is None or owner is None or config.state_postgres_host is None:
        missing = [
            name
            for name, value in (
                ("PS_AUTHENTIK_BASE_URL", base_url),
                ("PS_AUTHENTIK_API_TOKEN", token),
                ("PS_AUTHZ_BOOTSTRAP_OWNER_SUBJECT", owner),
                ("PS_STATE_POSTGRES_HOST", config.state_postgres_host),
            )
            if value is None
        ]
        message = f"Missing required configuration: {', '.join(missing)}"
        raise ServiceConfigurationError(message)
    return OwnerLinkCollaborators(
        admin=AuthentikAdmin(
            base_url=base_url, token=token, public_url=config.authentik_public_url or base_url
        ),
        owner_email=owner,
        audit_store=PsycopgAuditStore(config),
        emitter=emitter,
    )


def main(
    argv: Sequence[str] | None = None, *, collaborators: OwnerLinkCollaborators | None = None
) -> int:
    """Issue the owner's passkey link and print it.

    Args:
        argv: Command-line arguments; `None` reads `sys.argv`.
        collaborators: What to work on; `None` installs the service's log emitter and reads the
            process configuration.

    Returns:
        0 when a link was printed or the owner is already registered, 1 on any failure.

    Raises:
        SystemExit: with code 2 on a usage error, or 0 for `--help`.

    Side Effects:
        Those of `issue_owner_link`. Prints to stdout or stderr and emits one log entry. Without
        `collaborators`, replaces the process-wide default log emitter and sets the process-wide
        upstream response limit from the configuration.
    """
    argparse.ArgumentParser(
        prog=_PROG,
        description="Print a single-use link on which the configured owner registers a passkey.",
    ).parse_args(argv)
    if collaborators is None:
        try:
            config = load_config()
            configure_max_response_bytes(config.max_upstream_response_bytes)
            collaborators = collaborators_from_config(config, emitter=configure())
        except ServiceConfigurationError as exc:
            return _fail(None, str(exc), reason_code="configuration_invalid")
        except LoggingConfigurationError as exc:
            return _fail(
                None,
                f"Logging could not be set up ({type(exc).__name__})",
                reason_code="configuration_invalid",
            )
    return _issue(collaborators)


def _issue(collaborators: OwnerLinkCollaborators) -> int:
    emitter = collaborators.emitter
    try:
        link = issue_owner_link(
            collaborators.admin,
            collaborators.owner_email,
            audit_store=collaborators.audit_store,
            wait=collaborators.wait,
            emitter=emitter,
        )
    except OwnerLinkError as exc:
        message = " ".join((f"{exc}.", *getattr(exc, "__notes__", ())))
        return _fail(emitter, message, reason_code=exc.reason_code)
    except AuditTrailUnavailableError:
        return _fail(
            emitter,
            "The audit trail is unavailable, so nothing was created.",
            reason_code="audit_trail_unavailable",
        )
    if link is None:
        _log(emitter, outcome="succeeded", result="already_registered")
        sys.stdout.write("The owner already has a passkey. Nothing was changed.\n")
        return 0
    _log(emitter, outcome="succeeded", result="link_issued")
    sys.stdout.write(
        "Open this single-use link in a browser to register the owner's passkey "
        f"(valid {LINK_VALID_MINUTES} minutes). Keep it secret:\n{link}\n"
    )
    return 0


def _fail(emitter: LogEmitter | None, message: str, *, reason_code: str) -> int:
    _log(emitter, outcome="failed", result=reason_code)
    sys.stderr.write(f"{message}\n")
    return 1


def _log(emitter: LogEmitter | None, *, outcome: str, result: str) -> None:
    """Log one entry; a process with no emitter skips it."""
    with contextlib.suppress(LoggingLifecycleError):
        emit_log_entry(
            component=_COMPONENT,
            action=_LOG_ACTION,
            outcome=outcome,
            extra={"result": result},
            emitter=emitter,
        )


if __name__ == "__main__":
    sys.exit(main())
