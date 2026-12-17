"""Starts the chart's FalkorDB image on volumes that the earlier, Redis-based images wrote.

For each image that a release since 12.1.5 shipped, the old image creates a graph on a container
volume and saves it. The chart's image then starts on that volume the way the Deployment starts
it: `falkordb-move-redis-data.sh` first, then the image's own entrypoint. It must answer `PONG` as
Valkey, and every file the old image wrote must either load or sit unchanged in the
`redis-data-<UTC time>.rdb` directory. A second start must change nothing. Rebuilding the graphs
from the mutation log is proved by the `falkordb_live` replay tests run against the chart's image.

Carries the `container_image` marker because it needs a container runtime; `on_semver.yml` runs it
before a release is published. Placement: mirrors no source module, like `test_container_image.py`.
"""

from __future__ import annotations

import re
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
_SCRIPT = _CHART / "files/falkordb-move-redis-data.sh"
_DATA = "/var/lib/falkordb/data"
_TIMEOUT_SECONDS = 300.0
_READY_SECONDS = 120.0
_GRAPH = "upgrade_proof"
_BACKUP = re.compile(r"^redis-data-\d{8}T\d{6}Z\.rdb$")

# The FalkorDB tags of the chart before 6.4.0: 12.1.5 shipped v4.22.1, 12.1.11 and 12.2.x 6.0.3.
# Kept apart from the repository name so that the pin guard (`test_falkordb_image_pin.py`), which
# looks for `<repository>:<tag>` written out, does not take them for stale pins.
_PREVIOUS_TAGS = ("v4.22.1", "6.0.3")


def _chart_image() -> tuple[str, str]:
    values = cast(
        "dict[str, dict[str, dict[str, str]]]",
        yaml.safe_load((_CHART / "values.yaml").read_text(encoding="utf-8")),
    )
    image = values["falkordb"]["image"]
    return image["repository"], str(image["tag"])


_REPOSITORY, _NEW_TAG = _chart_image()
_NEW_IMAGE = f"{_REPOSITORY}:{_NEW_TAG}"
_START = "sh /falkordb-move-redis-data.sh && exec /var/lib/falkordb/bin/run.sh"


@dataclass(frozen=True)
class _Volume:
    cli: str
    name: str
    old_image: str = ""

    def run(self, args: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(  # noqa: S603 - which-resolved CLI and module-local arguments
            [self.cli, *args],
            check=False,
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SECONDS,
        )
        if check:
            assert result.returncode == 0, f"{args}\n{result.stdout}\n{result.stderr}"
        return result

    def start(self, image: str, *, chart_start: bool) -> str:
        """Start `image` on the volume, as the chart's Deployment does when `chart_start`."""
        name = f"ps-fdb-upgrade-{uuid.uuid4().hex[:8]}"
        options = "ro,z" if "podman" in Path(self.cli).name else "ro"
        extra = (
            [
                "--volume",
                f"{_SCRIPT}:/falkordb-move-redis-data.sh:{options}",
                "--entrypoint",
                "sh",
            ]
            if chart_start
            else []
        )
        command = ["-c", _START] if chart_start else []
        self.run(
            [
                "run",
                "--detach",
                "--name",
                name,
                "--env",
                "BROWSER=0",
                "--volume",
                f"{self.name}:{_DATA}",
                *extra,
                image,
                *command,
            ]
        )
        deadline = time.monotonic() + _READY_SECONDS
        while self.cli_in(name, "ping") != "PONG":
            if time.monotonic() > deadline:
                logs = self.run(["logs", name], check=False)
                self.run(["rm", "--force", name], check=False)
                pytest.fail(f"{image} did not start:\n{logs.stdout}\n{logs.stderr}")
            time.sleep(0.5)
        return name

    def cli_in(self, name: str, *command: str) -> str:
        return self.run(["exec", name, "redis-cli", *command], check=False).stdout.strip()

    def stop(self, name: str) -> None:
        self.run(["stop", name])
        self.run(["rm", name])

    def files(self) -> dict[str, str]:
        """Return `sha256sum` of every regular file on the volume, by path below the data dir."""
        listing = self.run(
            [
                "run",
                "--rm",
                "--entrypoint",
                "sh",
                "--volume",
                f"{self.name}:{_DATA}",
                _NEW_IMAGE,
                "-c",
                f"cd {_DATA} && find . -type f -exec sha256sum {{}} +",
            ]
        ).stdout
        sums: dict[str, str] = {}
        for line in listing.splitlines():
            digest, path = line.split(maxsplit=1)
            sums[path.removeprefix("./")] = digest
        return sums

    def header(self, path: str) -> str:
        return self.run(
            [
                "run",
                "--rm",
                "--entrypoint",
                "head",
                "--volume",
                f"{self.name}:{_DATA}",
                _NEW_IMAGE,
                "-c",
                "9",
                f"{_DATA}/{path}",
            ]
        ).stdout


def _redis_wrote(header: str) -> bool:
    match = re.fullmatch(r"REDIS0(\d{3})", header)
    return match is not None and int(match.group(1)) >= 12


@pytest.fixture(params=_PREVIOUS_TAGS)
def written_by_old(request: pytest.FixtureRequest) -> Iterator[_Volume]:
    """Yield a volume on which an earlier image created and saved a graph."""
    cli = shutil.which("docker") or shutil.which("podman")
    if cli is None:
        pytest.skip("no container CLI available")
    volume = _Volume(
        cli=cli,
        name=f"ps-fdb-upgrade-{uuid.uuid4().hex[:8]}",
        old_image=f"{_REPOSITORY}:{request.param}",
    )
    volume.run(["volume", "create", volume.name])
    try:
        server = volume.start(volume.old_image, chart_start=False)
        created = volume.cli_in(
            server, "GRAPH.QUERY", _GRAPH, "UNWIND range(1, 20) AS i CREATE (:A {id: i})"
        )
        assert "Nodes created: 20" in created, created
        assert volume.cli_in(server, "SAVE") == "OK"
        volume.stop(server)
        yield volume
    finally:
        names = volume.run(
            ["ps", "--all", "--quiet", "--filter", f"volume={volume.name}"], check=False
        ).stdout.split()
        if names:
            volume.run(["rm", "--force", *names], check=False)
        volume.run(["volume", "rm", "--force", volume.name], check=False)


def test_the_chart_image_starts_as_valkey_and_keeps_every_old_file(
    written_by_old: _Volume,
) -> None:
    volume = written_by_old
    before = volume.files()
    redis_files = {path for path in before if _redis_wrote(volume.header(path))}

    server = volume.start(_NEW_IMAGE, chart_start=True)
    info = volume.cli_in(server, "INFO", "server")
    graphs = volume.cli_in(server, "GRAPH.LIST")
    volume.stop(server)
    after = volume.files()

    assert "server_name:valkey" in info
    backups = {path.split("/", 1)[0] for path in after if _BACKUP.match(path.split("/", 1)[0])}
    if redis_files:
        (backup,) = backups
        kept = {
            path.removeprefix(f"{backup}/"): digest
            for path, digest in after.items()
            if path.startswith(f"{backup}/")
        }
        assert kept == before
        assert _GRAPH not in graphs  # Valkey started empty; PS Service rebuilds from the log
    else:
        assert backups == set()
        assert _GRAPH in graphs  # Valkey loaded what the old image saved


def test_a_second_start_changes_nothing(written_by_old: _Volume) -> None:
    volume = written_by_old
    volume.stop(volume.start(_NEW_IMAGE, chart_start=True))
    first = {path.split("/", 1)[0] for path in volume.files()}

    volume.stop(volume.start(_NEW_IMAGE, chart_start=True))

    assert {path.split("/", 1)[0] for path in volume.files()} == first


def test_an_old_image_started_as_the_chart_starts_it_keeps_its_data(
    written_by_old: _Volume,
) -> None:
    """A release that pins `falkordb.image.tag` to a Redis tag must start on its own data."""
    volume = written_by_old
    before = volume.files()

    server = volume.start(volume.old_image, chart_start=True)
    graphs = volume.cli_in(server, "GRAPH.LIST")
    volume.stop(server)

    assert _GRAPH in graphs
    assert set(volume.files()) == set(before)
