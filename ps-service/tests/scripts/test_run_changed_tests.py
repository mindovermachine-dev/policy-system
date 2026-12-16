"""Tests for `scripts/run_changed_tests.py`.

The selection is checked against this repository's own tree, and the changed files are read from
real git repositories built in `tmp_path`. No test starts pytest.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    import types

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = REPO_ROOT / "scripts" / "run_changed_tests.py"
GIT_TIMEOUT_SECONDS = 30
SCRIPTS = "ps-service/tests/scripts"


def _load_script() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("run_changed_tests", SCRIPT_PATH)
    if spec is None or spec.loader is None:  # pragma: no cover - defensive
        message = f"could not load spec for {SCRIPT_PATH}"
        raise ImportError(message)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


runner = _load_script()


@pytest.mark.parametrize(
    ("changed", "expected"),
    [
        ("ps-service/src/ps_service/api/app.py", ["ps-service/tests/api"]),
        ("ps-service/src/ps_service/config.py", ["ps-service/tests/test_config.py"]),
        ("ps-service/tests/api/conftest.py", ["ps-service/tests/api"]),
        ("ps-service/tests/test_main.py", ["ps-service/tests/test_main.py"]),
        ("ps-cli/src/ps_cli/cli.py", ["ps-cli/tests"]),
        ("ps-cli/tests/test_cli.py", ["ps-cli/tests/test_cli.py"]),
        ("scripts/deploy-ps-eval.sh", ["ps-service/tests/deploy_eval"]),
        ("scripts/release/release.sh", ["ps-service/tests/release"]),
        ("charts/policy-system/values.yaml", ["ps-service/tests/guardrails"]),
        ("ps-service/tests/conftest.py", []),
        ("ps-service/tests/fixtures/api-surface/any.json", []),
        ("ps-service/tests/api/test_deleted_long_ago.py", []),
        ("README.md", []),
    ],
)
def test_a_changed_file_selects_the_tests_of_its_area(changed: str, expected: list[str]) -> None:
    assert runner.select(REPO_ROOT, [changed]) == sorted([SCRIPTS, *expected])


def test_a_path_inside_another_selected_path_is_dropped() -> None:
    changed = ["ps-service/src/ps_service/scripts.py", f"{SCRIPTS}/test_insitu_waves.py"]

    assert runner.select(REPO_ROOT, changed) == [SCRIPTS]


def test_every_area_names_paths_that_exist() -> None:
    for prefix, tests in runner.AREAS.items():
        assert (REPO_ROOT / prefix).exists(), prefix
        for test in tests:
            assert (REPO_ROOT / test).is_dir(), test


def _git(root: Path, *args: str) -> None:
    git = shutil.which("git")
    assert git is not None
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }
    subprocess.run(  # noqa: S603 - fixed argv built from literals and a resolved executable
        [git, *args], cwd=root, env=env, check=True, timeout=GIT_TIMEOUT_SECONDS
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A repository with one commit and no `origin/main`."""
    _git(tmp_path, "init", "-q")
    (tmp_path / "kept.txt").write_text("a\n", encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "base")
    return tmp_path


def test_changed_files_holds_committed_uncommitted_and_untracked_files(repo: Path) -> None:
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    (repo / "committed.txt").write_text("b\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "change")
    (repo / "kept.txt").write_text("changed\n", encoding="utf-8")
    (repo / "untracked.txt").write_text("c\n", encoding="utf-8")

    assert runner.changed_files(repo) == ["committed.txt", "kept.txt", "untracked.txt"]


def test_changed_files_is_none_without_a_merge_base(repo: Path) -> None:
    assert runner.changed_files(repo) is None


def test_list_prints_the_selection_and_runs_nothing(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / SCRIPTS).mkdir(parents=True)

    assert runner.main(["--root", str(repo), "--list"]) == 0
    assert f"  {SCRIPTS}\n" in capsys.readouterr().out
