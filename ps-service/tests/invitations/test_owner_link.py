"""The owner link command: it gives a new installation its first account and passkey link.

The command runs against a stand-in Authentik over real HTTP and the in-memory audit store.
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Self

import pytest
import yaml
from audit._fakes import InMemoryAuditStore

from invitations._fake_authentik import GROUP_PK, TOKEN, FakeAuthentik, serve
from ps_service.audit.errors import AuditPersistenceError
from ps_service.config import ServiceConfig, ServiceConfigurationError
from ps_service.invitations.errors import OwnerLinkError
from ps_service.invitations.owner_enrolment import (
    ADMIN_GROUP_NAME,
    BLUEPRINT_NAME,
    AuthentikAdmin,
    SetupWait,
)
from ps_service.invitations.owner_link import (
    OwnerLinkCollaborators,
    collaborators_from_config,
    main,
)
from ps_service.upstream_response import configure_max_response_bytes

if TYPE_CHECKING:
    import urllib.request
    from collections.abc import Callable, Iterator

    from ps_service.logging.emitter import LogEmitter

    type ReadLines = Callable[[Path], list[dict[str, object]]]
    type MakeEmitter = Callable[..., tuple[LogEmitter, Path]]

REPO_ROOT = Path(__file__).resolve().parents[3]
OWNER = "owner@example.com"
PUBLIC_URL = "https://ps.example.com/auth"


@pytest.fixture
def authentik() -> Iterator[FakeAuthentik]:
    """A new Authentik that has finished its setup and has no owner."""
    with serve(FakeAuthentik()) as fake:
        yield fake


def _run(
    fake: FakeAuthentik,
    audit: InMemoryAuditStore | None = None,
    *,
    token: str = TOKEN,
    owner: str = OWNER,
    emitter: LogEmitter | None = None,
) -> int:
    return main(
        [],
        collaborators=OwnerLinkCollaborators(
            admin=AuthentikAdmin(base_url=fake.base_url, token=token, public_url=PUBLIC_URL),
            owner_email=owner,
            audit_store=audit or InMemoryAuditStore(),
            wait=SetupWait(attempts=4, reapplies=1, sleep=lambda _seconds: None),
            emitter=emitter,
        ),
    )


def _existing_owner(fake: FakeAuthentik, *, devices: int = 0) -> None:
    fake.users = {7: {"username": "someone@example.com"}, 8: {"username": OWNER}}
    fake.devices = {7: 1, 8: devices}


def test_a_new_installation_gets_an_administrator_without_a_password_and_a_public_link(
    authentik: FakeAuthentik, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(authentik) == 0

    assert list(authentik.users.values()) == [
        {
            "username": OWNER,
            "name": OWNER,
            "email": OWNER,
            "type": "internal",
            "is_active": True,
            "groups": [GROUP_PK],
        }
    ]
    link = capsys.readouterr().out.splitlines()[-1]
    assert link == f"{PUBLIC_URL}/if/flow/ps-passkey-recovery/?flow_token=SECRET-11"
    assert authentik.link_queries == ["token_duration=minutes=30"]


def test_running_again_before_registration_gives_a_link_for_the_same_account(
    authentik: FakeAuthentik, capsys: pytest.CaptureFixture[str]
) -> None:
    _existing_owner(authentik)

    assert _run(authentik) == 0

    assert capsys.readouterr().out.rstrip().endswith("SECRET-8")
    assert len(authentik.users) == 2


def test_a_registered_owner_gets_no_link_and_nothing_changes(
    authentik: FakeAuthentik, capsys: pytest.CaptureFixture[str]
) -> None:
    _existing_owner(authentik, devices=1)
    audit = InMemoryAuditStore()

    assert _run(authentik, audit) == 0

    assert "already has a passkey" in capsys.readouterr().out
    assert authentik.writes() == []
    assert audit.rows == []


@pytest.mark.parametrize(("existing", "creates_user"), [(False, True), (True, False)])
def test_an_issued_link_is_audited_without_the_link(
    authentik: FakeAuthentik, *, existing: bool, creates_user: bool
) -> None:
    if existing:
        _existing_owner(authentik)
    audit = InMemoryAuditStore()

    assert _run(authentik, audit) == 0

    (row,) = audit.rows
    assert (row.action, row.outcome) == ("owner.enrolment_link", "applied")
    assert (row.actor_subject, row.resource_id) == ("system:owner-enrolment", OWNER)
    assert row.details == {"creates_user": creates_user}


def test_nothing_is_created_when_the_audit_row_cannot_be_written(
    authentik: FakeAuthentik, capsys: pytest.CaptureFixture[str]
) -> None:
    audit = InMemoryAuditStore(fail_on_outcome={"applied": AuditPersistenceError("down")})

    assert _run(authentik, audit) == 1

    assert authentik.writes() == []
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "audit trail is unavailable" in captured.err


def test_a_new_account_is_removed_when_the_link_cannot_be_created(
    authentik: FakeAuthentik, capsys: pytest.CaptureFixture[str]
) -> None:
    authentik.fail = {"POST /recovery/": 500}
    audit = InMemoryAuditStore()

    assert _run(authentik, audit) == 1

    assert authentik.users == {}
    assert [row.outcome for row in audit.rows] == ["applied", "failed"]
    assert audit.rows[-1].details["reason_code"] == "upstream_http_error"
    captured = capsys.readouterr()
    assert "HTTP 500 while creating the passkey link" in captured.err
    assert "secret upstream detail" not in captured.err


def test_the_operator_is_told_when_the_new_account_could_not_be_removed(
    authentik: FakeAuthentik, capsys: pytest.CaptureFixture[str]
) -> None:
    authentik.fail = {"POST /recovery/": 500, "DELETE /": 500}

    assert _run(authentik) == 1

    assert "could not be removed" in capsys.readouterr().err


def test_an_account_that_existed_before_is_kept_when_the_link_cannot_be_created(
    authentik: FakeAuthentik,
) -> None:
    _existing_owner(authentik)
    authentik.fail = {"POST /recovery/": 500}

    assert _run(authentik) == 1

    assert 8 in authentik.users


def test_a_rejected_token_is_named_and_never_printed(
    authentik: FakeAuthentik, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(authentik, token="stale-token") == 1

    captured = capsys.readouterr()
    assert "rejected PS Service's API token (HTTP 403)" in captured.err
    assert "stale-token" not in captured.out + captured.err
    assert authentik.writes() == []


def test_an_unreachable_authentik_is_named(
    authentik: FakeAuthentik, capsys: pytest.CaptureFixture[str]
) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    authentik.base_url = f"http://127.0.0.1:{port}/auth"

    assert _run(authentik) == 1

    assert "could not be reached" in capsys.readouterr().err


def test_it_waits_for_the_setup_and_repeats_a_failed_one(authentik: FakeAuthentik) -> None:
    authentik.blueprint_statuses = ["unknown", "error", "successful"]

    assert _run(authentik) == 0

    assert authentik.requests.count("POST /managed/blueprints/bp-uuid/apply/") == 1


def test_a_setup_that_never_finishes_fails_before_anything_is_created(
    authentik: FakeAuthentik, capsys: pytest.CaptureFixture[str]
) -> None:
    authentik.blueprint_statuses = ["error"]

    assert _run(authentik) == 1

    assert "has not finished its setup" in capsys.readouterr().err
    assert authentik.users == {}


def test_a_missing_administrator_group_creates_no_account(authentik: FakeAuthentik) -> None:
    authentik.has_admin_group = False

    assert _run(authentik) == 1

    assert authentik.users == {}


def test_an_owner_that_is_not_an_email_is_refused_before_any_request(
    authentik: FakeAuthentik,
) -> None:
    assert _run(authentik, owner="3f1c-opaque-subject") == 1

    assert authentik.requests == []


def test_the_log_entry_has_the_result_but_no_link_email_or_token(
    authentik: FakeAuthentik, make_emitter: MakeEmitter, read_lines: ReadLines
) -> None:
    emitter, log_path = make_emitter()

    assert _run(authentik, emitter=emitter) == 0

    emitter.flush()
    (entry,) = [line for line in read_lines(log_path) if line.get("action") == "owner_link"]
    assert (entry["outcome"], entry["result"]) == ("succeeded", "link_issued")
    logged = log_path.read_text()
    assert not [secret for secret in ("SECRET", OWNER, TOKEN) if secret in logged]


def _config(**overrides: str | None) -> ServiceConfig:
    values: dict[str, str | None] = {
        "authentik_api_token": TOKEN,
        "authentik_base_url": "http://authentik/auth",
        "authentik_public_url": PUBLIC_URL,
        "authz_bootstrap_owner_subject": OWNER,
        "state_postgres_host": "postgres",
        **overrides,
    }
    return ServiceConfig(
        host="127.0.0.1",
        port=8000,
        graceful_shutdown_seconds=10,
        logging_dir=None,
        is_local_test_bypass_active=False,
        authentik_api_token=values["authentik_api_token"],
        authentik_base_url=values["authentik_base_url"],
        authentik_public_url=values["authentik_public_url"],
        authz_bootstrap_owner_subject=values["authz_bootstrap_owner_subject"],
        state_postgres_host=values["state_postgres_host"],
    )


def test_the_configuration_supplies_the_owner_and_both_addresses() -> None:
    collaborators = collaborators_from_config(_config())

    assert collaborators.owner_email == OWNER
    assert collaborators.admin.base_url == "http://authentik/auth"
    assert collaborators.admin.public_url == PUBLIC_URL
    assert TOKEN not in repr(collaborators)


def test_missing_configuration_is_named() -> None:
    with pytest.raises(
        ServiceConfigurationError, match="PS_AUTHZ_BOOTSTRAP_OWNER_SUBJECT, PS_STATE_POSTGRES_HOST"
    ):
        collaborators_from_config(
            _config(authz_bootstrap_owner_subject=None, state_postgres_host=None)
        )


def test_the_module_runs_and_reports_missing_configuration_on_stderr(tmp_path: Path) -> None:
    environ = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith(("PS_AUTHENTIK_", "PS_AUTHZ_", "PS_STATE_"))
    }

    completed = subprocess.run(
        [sys.executable, "-m", "ps_service.invitations.owner_link"],
        env=environ | {"PS_LOGGING_DIR": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert completed.returncode == 1
    assert completed.stdout == ""
    assert "PS_AUTHENTIK_BASE_URL" in completed.stderr
    assert "Traceback" not in completed.stderr


def test_names_shared_with_the_chart_and_the_deploy_scripts_are_equal() -> None:
    blueprint = (REPO_ROOT / "charts/policy-system/files/authentik-blueprint.yaml").read_text()
    metadata = re.search(r"^metadata:\n  name: (.+)$", blueprint, re.MULTILINE)
    library = (REPO_ROOT / "scripts/lib/authentik-owner.sh").read_text()

    assert metadata is not None
    assert yaml.safe_load(metadata.group(1)) == BLUEPRINT_NAME
    assert f"AUTHENTIK_BLUEPRINT_NAME={json.dumps(BLUEPRINT_NAME, ensure_ascii=False)}" in library
    assert f'AUTHENTIK_ADMIN_GROUP_NAME="{ADMIN_GROUP_NAME}"' in library


class _OversizedResponse:
    """An Authentik response whose body is larger than any small upstream limit."""

    def __init__(self) -> None:
        self._body = b'{"results": [{"username": "secret@example.com"}]}'

    def read(self, amount: int, /) -> bytes:
        chunk, self._body = self._body[:amount], self._body[amount:]
        return chunk

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        del exc_info


def _oversized_transport(
    request: urllib.request.Request, /, *, timeout: float
) -> _OversizedResponse:
    del request, timeout
    return _OversizedResponse()


def test_an_authentik_body_over_the_upstream_limit_is_named_without_its_content() -> None:
    configure_max_response_bytes(10)
    admin = AuthentikAdmin(
        base_url="https://authentik.example.com",
        token=TOKEN,
        public_url=PUBLIC_URL,
        transport=_oversized_transport,
    )

    with pytest.raises(OwnerLinkError) as raised:
        admin.call("GET", "/core/users/", doing="looking up the owner")

    assert raised.value.reason_code == "upstream_unreachable"
    assert "10-byte limit" in str(raised.value)
    assert "looking up the owner" in str(raised.value)
    assert "secret" not in str(raised.value)
