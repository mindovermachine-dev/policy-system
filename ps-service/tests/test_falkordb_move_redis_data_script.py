"""Runs the chart's `falkordb-move-redis-data.sh` on scratch data directories.

The FalkorDB 6.4.0 image runs Valkey, which refuses save files that Redis 7.4 or later wrote.
The script runs before the server on every start and moves such files into a
`redis-data-<UTC>.rdb` directory on the same volume. These tests run it with the host `sh` on a
temporary directory, through `FALKORDB_DATA_PATH`, the variable the image sets.

Placement: mirrors no source module; it tests a chart file, like `test_falkordb_image_pin.py`.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

_SCRIPT = (
    Path(__file__).resolve().parents[2] / "charts/policy-system/files/falkordb-move-redis-data.sh"
)
_BACKUP = re.compile(r"^redis-data-\d{8}T\d{6}Z\.rdb$")


def _redis(version: int) -> bytes:
    return f"REDIS{version:04d}".encode() + b"\xfa\x09redis-ver payload"


_VALKEY = b"VALKEY080" + b"\xfa payload"


def _run(data: Path, server: str | None = "valkey") -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "FALKORDB_DATA_PATH": str(data)}
    env.pop("FALKORDB_SERVER", None)
    if server is not None:
        env["FALKORDB_SERVER"] = server
    return subprocess.run(  # noqa: S603 - fixed argv, module-local script
        ["sh", str(_SCRIPT)],  # noqa: S607
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )


def _backups(data: Path) -> list[Path]:
    return [entry for entry in data.iterdir() if _BACKUP.match(entry.name)]


def _tree(root: Path) -> dict[str, bytes | None]:
    return {
        str(path.relative_to(root)): None if path.is_dir() else path.read_bytes()
        for path in sorted(root.rglob("*"))
    }


@pytest.mark.parametrize("version", [12, 15])
def test_a_redis_dump_is_moved_whole_with_everything_beside_it(
    tmp_path: Path, version: int
) -> None:
    (tmp_path / "dump.rdb").write_bytes(_redis(version))
    (tmp_path / ".hidden").write_text("x")
    (tmp_path / "lost+found").mkdir()
    before = _tree(tmp_path)

    result = _run(tmp_path)

    (backup,) = _backups(tmp_path)
    assert sorted(entry.name for entry in tmp_path.iterdir()) == [backup.name]
    assert _tree(backup) == before
    assert "dump.rdb" in result.stdout


@pytest.mark.parametrize("server", [None, "redis"])
def test_a_redis_image_keeps_its_own_files_in_place(tmp_path: Path, server: str | None) -> None:
    """A release pinned to a Redis tag (v4.22.1 to 6.0.3) must start on its data."""
    (tmp_path / "dump.rdb").write_bytes(_redis(15))
    before = _tree(tmp_path)

    result = _run(tmp_path, server)

    assert _tree(tmp_path) == before
    assert "nothing to move" in result.stdout


def test_an_aof_directory_whose_base_redis_wrote_is_moved_whole(tmp_path: Path) -> None:
    aof = tmp_path / "appendonlydir"
    aof.mkdir()
    (aof / "appendonly.aof.1.base.rdb").write_bytes(_redis(12))
    (aof / "appendonly.aof.1.incr.aof").write_text("*1\r\n$4\r\nPING\r\n")
    before = _tree(tmp_path)

    _run(tmp_path)

    (backup,) = _backups(tmp_path)
    assert _tree(backup) == before


@pytest.mark.parametrize(
    "content",
    [_VALKEY, _redis(11), b"", b"not a save file"],
    ids=["valkey", "redis-rdb-11", "empty-file", "other"],
)
def test_files_valkey_loads_are_left_in_place(tmp_path: Path, content: bytes) -> None:
    (tmp_path / "dump.rdb").write_bytes(content)
    before = _tree(tmp_path)

    result = _run(tmp_path)

    assert _tree(tmp_path) == before
    assert "nothing to move" in result.stdout


def test_an_empty_directory_is_left_alone(tmp_path: Path) -> None:
    _run(tmp_path)

    assert list(tmp_path.iterdir()) == []


def test_a_second_run_moves_nothing_and_keeps_the_first_backup(tmp_path: Path) -> None:
    (tmp_path / "dump.rdb").write_bytes(_redis(15))
    _run(tmp_path)
    (tmp_path / "dump.rdb").write_bytes(_VALKEY)
    before = _tree(tmp_path)

    _run(tmp_path)

    assert _tree(tmp_path) == before


def test_a_later_redis_file_goes_to_a_new_backup_beside_the_first(tmp_path: Path) -> None:
    (tmp_path / "dump.rdb").write_bytes(_redis(12))
    _run(tmp_path)
    (first,) = _backups(tmp_path)
    first_tree = _tree(first)
    (tmp_path / "dump.rdb").write_bytes(_redis(15))

    # The backup name carries the time to the second; a second run in the same second must not
    # merge into the first.
    _run(tmp_path)

    backups = _backups(tmp_path)
    assert len(backups) == 2
    assert _tree(first) == first_tree
    (second,) = [entry for entry in backups if entry != first]
    assert (second / "dump.rdb").read_bytes() == _redis(15)


def test_a_redis_file_reached_through_a_symlink_is_found(tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    target = tmp_path / "elsewhere.rdb"
    target.write_bytes(_redis(12))
    (data / "dump.rdb").symlink_to(target)

    _run(data)

    (backup,) = _backups(data)
    assert (backup / "dump.rdb").is_symlink()
    assert target.read_bytes() == _redis(12)


def test_a_missing_data_directory_is_not_an_error(tmp_path: Path) -> None:
    result = _run(tmp_path / "absent")

    assert "nothing to move" in result.stdout
