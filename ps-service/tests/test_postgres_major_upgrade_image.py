"""Rehearses `postgres-major-upgrade.sh` on real Postgres 16 data.

Runs the chart's script in the two images that `values.yaml` names, on a container volume laid out
like the chart's: the real init script and the real audit and graph log migrations create the
data in the old image, and the new image must then serve it. Carries the `container_image` marker
because it needs a container runtime; `on_semver.yml` runs it before a release is published.

Placement: mirrors no source module, like `test_container_image.py`.
"""

from __future__ import annotations

import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest
import yaml

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = pytest.mark.container_image

_REPO_ROOT = Path(__file__).resolve().parents[2]
_CHART = _REPO_ROOT / "charts/policy-system"
_SOURCE = _REPO_ROOT / "ps-service/src/ps_service"
_ROOT = "/var/lib/postgresql/data"
_ADMIN = "postgres_admin"
_SECRET = "upgrade-rehearsal-password"
_TIMEOUT_SECONDS = 600.0
_READY_SECONDS = 90.0
_AUDIT_ROWS = 25  # as in _SEED


def _images() -> tuple[str, str]:
    values = cast(
        "dict[str, dict[str, dict[str, object]]]",
        yaml.safe_load((_CHART / "values.yaml").read_text(encoding="utf-8")),
    )
    old = cast("dict[str, str]", values["psPostgres"]["majorUpgrade"]["fromImage"])
    new = cast("dict[str, str]", values["psPostgres"]["image"])
    return f"{old['repository']}:{old['tag']}", f"{new['repository']}:{new['tag']}"


_OLD_IMAGE, _NEW_IMAGE = _images()


@dataclass(frozen=True)
class _Rehearsal:
    cli: str
    volume: str

    def run(
        self, args: list[str], *, stdin: str | None = None, check: bool = True
    ) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(  # noqa: S603 - which-resolved CLI and module-local arguments
            [self.cli, *args],
            input=stdin,
            check=False,
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SECONDS,
        )
        if check:
            assert result.returncode == 0, f"{args}\n{result.stdout}\n{result.stderr}"
        return result

    def mount(self, source: Path, target: str) -> list[str]:
        options = "ro,z" if "podman" in Path(self.cli).name else "ro"
        return ["--volume", f"{source}:{target}:{options}"]

    def phase(
        self, image: str, phase: str, *, check: bool = True
    ) -> subprocess.CompletedProcess[str]:
        """Run one init container of the Deployment."""
        return self.run(
            [
                "run",
                "--rm",
                "--volume",
                f"{self.volume}:{_ROOT}",
                *self.mount(_CHART / "files/postgres-major-upgrade.sh", "/upgrade.sh"),
                "--env",
                f"PGDATA={_ROOT}/pgdata",
                "--env",
                f"POSTGRES_USER={_ADMIN}",
                image,
                "sh",
                "/upgrade.sh",
                phase,
            ],
            check=check,
        )

    def shell(self, command: str) -> str:
        """Run a shell command on the volume while no server uses it."""
        return self.run(
            ["run", "--rm", "--volume", f"{self.volume}:{_ROOT}", _NEW_IMAGE, "sh", "-c", command]
        ).stdout

    def start(self, image: str) -> str:
        name = f"ps-pg-upgrade-{uuid.uuid4().hex[:8]}"
        self.run(
            [
                "run",
                "--detach",
                "--name",
                name,
                "--volume",
                f"{self.volume}:{_ROOT}",
                *self.mount(
                    _CHART / "files/ps-postgres-init.sh",
                    "/docker-entrypoint-initdb.d/10-ps-init.sh",
                ),
                "--env",
                f"PGDATA={_ROOT}/pgdata",
                "--env",
                f"POSTGRES_USER={_ADMIN}",
                "--env",
                f"POSTGRES_PASSWORD={_SECRET}",
                "--env",
                f"PS_STATE_POSTGRES_PASSWORD={_SECRET}",
                "--env",
                f"PS_PASSKEYSIGNING_POSTGRES_PASSWORD={_SECRET}",
                image,
            ]
        )
        deadline = time.monotonic() + _READY_SECONDS
        ready = ["exec", name, "pg_isready", "-h", "127.0.0.1", "-U", _ADMIN, "-d", "ps_state"]
        while self.run(ready, check=False).returncode != 0:
            if time.monotonic() > deadline:
                logs = self.run(["logs", name], check=False)
                self.run(["rm", "--force", name], check=False)
                pytest.fail(f"{image} did not start:\n{logs.stdout}\n{logs.stderr}")
            time.sleep(0.5)
        return name

    def stop(self, name: str) -> None:
        self.run(["stop", name])
        self.run(["rm", name])

    def sql(self, name: str, statements: str, *, user: str = _ADMIN) -> str:
        """Run SQL over TCP, so that the password and `pg_hba.conf` are exercised too."""
        command = ["psql", "-XqAt", "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1"]
        return self.run(
            [
                "exec",
                "-i",
                "--env",
                f"PGPASSWORD={_SECRET}",
                name,
                *command,
                "-U",
                user,
                "-d",
                "ps_state",
            ],
            stdin=statements,
        ).stdout.strip()


def _migrations() -> str:
    """Return the audit and graph log schema in the order of the provisioning Job."""
    ordinary = sorted((_SOURCE / "audit/migrations").glob("*.sql"))
    privileged = [
        *sorted((_SOURCE / "graph_gateway/migrations").glob("*.sql")),
        *sorted((_SOURCE / "audit/privileged_migrations").glob("*.sql")),
    ]
    parts = ["SET ROLE ps_state;", *(path.read_text(encoding="utf-8") for path in ordinary)]
    parts.append("RESET ROLE;")
    for path in privileged:
        text = path.read_text(encoding="utf-8")
        text = text.replace("@@OWNER_ROLE@@", "ps_state_graph_owner")
        parts.append(f"BEGIN;\n{text.replace('@@APP_ROLE@@', 'ps_state')}\nCOMMIT;")
    return "\n".join(parts)


_SEED = """
INSERT INTO audit_log.audit_events
    (actor_subject, actor_issuer, action, resource_type, resource_id, outcome, details)
SELECT 'user-' || n, 'issuer', 'act', 'type', n::text, 'applied', jsonb_build_object('n', n)
FROM generate_series(1, 25) n;
"""
_CHAIN = """
BEGIN ISOLATION LEVEL REPEATABLE READ;
SELECT intact, rows_checked FROM audit_log.verify_chain();
COMMIT;
"""


@pytest.fixture
def rehearsal() -> Iterator[_Rehearsal]:
    """Yield a volume that holds PS Postgres data created by the old image."""
    cli = shutil.which("docker") or shutil.which("podman")
    if cli is None:
        pytest.skip("no container CLI available")
    subject = _Rehearsal(cli=cli, volume=f"ps-pg-upgrade-{uuid.uuid4().hex[:8]}")
    subject.run(["volume", "create", subject.volume])
    try:
        server = subject.start(_OLD_IMAGE)
        subject.sql(server, _migrations())
        subject.sql(server, _SEED, user="ps_state")
        subject.stop(server)
        yield subject
    finally:
        names = subject.run(
            ["ps", "--all", "--quiet", "--filter", f"volume={subject.volume}"], check=False
        ).stdout.split()
        if names:
            subject.run(["rm", "--force", *names], check=False)
        subject.run(["volume", "rm", "--force", subject.volume], check=False)


def test_upgrade_keeps_the_data_passwords_and_protection(rehearsal: _Rehearsal) -> None:
    output = [rehearsal.phase(_OLD_IMAGE, "dump"), rehearsal.phase(_NEW_IMAGE, "restore")]

    server = rehearsal.start(_NEW_IMAGE)
    major = _NEW_IMAGE.split(":")[1].split("-")[0]
    assert rehearsal.sql(server, "SHOW server_version").startswith(major)
    assert rehearsal.sql(server, _CHAIN, user="ps_state") == f"t|{_AUDIT_ROWS}"
    # The chain trigger and its head still work for new rows.
    rehearsal.sql(server, _SEED, user="ps_state")
    assert rehearsal.sql(server, _CHAIN, user="ps_state") == f"t|{2 * _AUDIT_ROWS}"
    owner = "SELECT tableowner FROM pg_tables WHERE schemaname = 'audit_log' GROUP BY 1"
    assert rehearsal.sql(server, owner) == "ps_state_graph_owner"
    can_update = "SELECT has_table_privilege('ps_state', 'audit_log.audit_events', 'UPDATE')"
    assert rehearsal.sql(server, can_update) == "f"
    can_connect = "SELECT has_database_privilege('ps_signing', 'ps_state', 'CONNECT')"
    assert rehearsal.sql(server, can_connect) == "f"
    rehearsal.stop(server)

    printed = "".join(result.stdout + result.stderr for result in output)
    assert _SECRET not in printed
    assert "SCRAM-SHA-256" not in printed
    assert rehearsal.shell(f"cat {_ROOT}/pgdata-16-*/PG_VERSION").strip() == "16"


def test_second_run_changes_nothing(rehearsal: _Rehearsal) -> None:
    for _ in range(2):
        rehearsal.phase(_OLD_IMAGE, "dump")
        rehearsal.phase(_NEW_IMAGE, "restore")

    assert len(rehearsal.shell(f"ls -d {_ROOT}/pgdata-16-*").split()) == 1


def test_failed_restore_leaves_data_that_the_old_image_opens(rehearsal: _Rehearsal) -> None:
    rehearsal.phase(_OLD_IMAGE, "dump")
    rehearsal.shell(f"for f in {_ROOT}/postgres-major-upgrade/*.dump; do echo broken >$f; done")

    assert rehearsal.phase(_NEW_IMAGE, "restore", check=False).returncode != 0

    server = rehearsal.start(_OLD_IMAGE)
    assert rehearsal.sql(server, _CHAIN, user="ps_state") == f"t|{_AUDIT_ROWS}"
    rehearsal.stop(server)


def test_interrupted_swap_is_finished(rehearsal: _Rehearsal) -> None:
    rehearsal.phase(_OLD_IMAGE, "dump")
    rehearsal.phase(_NEW_IMAGE, "restore")
    work = f"{_ROOT}/postgres-major-upgrade"
    rehearsal.shell(
        f"mkdir {work} && touch {work}/restore.complete && mv {_ROOT}/pgdata {work}/data"
    )

    rehearsal.phase(_OLD_IMAGE, "dump")
    rehearsal.phase(_NEW_IMAGE, "restore")

    server = rehearsal.start(_NEW_IMAGE)
    assert rehearsal.sql(server, _CHAIN, user="ps_state") == f"t|{_AUDIT_ROWS}"
    rehearsal.stop(server)


def test_empty_volume_is_left_for_the_first_start(rehearsal: _Rehearsal) -> None:
    rehearsal.shell(f"rm -rf {_ROOT}/pgdata")

    rehearsal.phase(_OLD_IMAGE, "dump")
    rehearsal.phase(_NEW_IMAGE, "restore")

    assert not rehearsal.shell(f"ls {_ROOT}").strip()
