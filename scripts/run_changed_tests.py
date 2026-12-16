"""Run the tests of the areas a branch changed, for early feedback on an issue branch.

The changed files are those that differ between the working tree and the merge base of HEAD and
`origin/main`, plus untracked files. Each one selects tests:

- a test file selects itself; any other file in a test directory selects that directory.
- a file in `ps_service/<package>/` selects `ps-service/tests/<package>`, and a top-level module
  `ps_service/<module>.py` selects `ps-service/tests/test_<module>.py`.
- a file in the source of `ps-cli` or `ps-test-support` selects all tests of that member.
- a file that matches a prefix in `AREAS` selects the paths listed there.

`ALWAYS` runs on every branch. When the merge base is unknown only `ALWAYS` runs.

The selection is deliberately simple and can miss a test: a change that breaks another package is
found by `on_ready.yml`, which runs the whole suite before the merge. Do not use this as a gate.

Usage: `uv run python scripts/run_changed_tests.py [--root PATH] [--list]`

Exit codes: the exit code of pytest, 0 with `--list`, 2 when git is missing or fails.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

EXIT_OK = 0
EXIT_ERROR = 2
GIT_TIMEOUT_SECONDS = 60.0
BASE_REF = "origin/main"

SERVICE_TESTS = "ps-service/tests"
SERVICE_SOURCE = ("ps-service", "src", "ps_service")
MEMBERS = ("ps-service", "ps-cli", "ps-test-support")
# Data that tests in many directories share, so it names no area of its own.
SHARED_TEST_DIRS = (f"{SERVICE_TESTS}/fixtures",)

# Quick tests that fail when a check, a pin or its documentation is out of step.
ALWAYS = (f"{SERVICE_TESTS}/scripts",)

# Path prefix of a changed file -> the tests that cover it.
AREAS: dict[str, tuple[str, ...]] = {
    ".github/": (f"{SERVICE_TESTS}/release",),
    "charts/": (f"{SERVICE_TESTS}/guardrails",),
    "docs/": (f"{SERVICE_TESTS}/release", f"{SERVICE_TESTS}/guardrails"),
    "scripts/deploy-llm.sh": (f"{SERVICE_TESTS}/deploy_llm",),
    "scripts/deploy-ps-eval.sh": (f"{SERVICE_TESTS}/deploy_eval",),
    "scripts/deploy-ps-prod.sh": (f"{SERVICE_TESTS}/deploy_ps",),
    "scripts/lib/": (f"{SERVICE_TESTS}/deploy_lib",),
    "scripts/lib/deploy-llm-common.sh": (f"{SERVICE_TESTS}/deploy_llm",),
    "scripts/release/": (f"{SERVICE_TESTS}/release",),
    "scripts/sync-llm-secrets-to-kind.sh": (f"{SERVICE_TESTS}/deploy_llm",),
    "scripts/backup-restore-verify/": (f"{SERVICE_TESTS}/tools",),
}


class GitError(Exception):
    """Git is missing, timed out or failed."""


def _git(root: Path, *args: str) -> str:
    """Run a git command in the root.

    Args:
        root: Repository root.
        *args: Arguments after `git`.

    Returns:
        The standard output of the command.

    Raises:
        GitError: git is missing, times out or fails.
    """
    git = shutil.which("git")
    if git is None:
        message = "git executable not found on PATH"
        raise GitError(message)
    try:
        result = subprocess.run(  # noqa: S603 - absolute git path from shutil.which, list argv, no shell
            [git, *args],
            cwd=root,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=GIT_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as error:
        message = f"git {args[0]} timed out after {GIT_TIMEOUT_SECONDS}s"
        raise GitError(message) from error
    if result.returncode != 0:
        message = f"git {args[0]} failed: {result.stderr.strip()}"
        raise GitError(message)
    return result.stdout


def changed_files(root: Path) -> list[str] | None:
    """List the files the branch changed, committed or not.

    Args:
        root: Repository root.

    Returns:
        Repository-relative POSIX paths, or None when there is no merge base to compare with.
    """
    try:
        base = _git(root, "merge-base", "HEAD", BASE_REF).strip()
    except GitError:
        return None
    changed = _git(root, "diff", "--name-only", "--no-renames", "-z", base)
    untracked = _git(root, "ls-files", "--others", "--exclude-standard", "-z")
    return sorted({name for name in (changed + untracked).split("\0") if name})


def _tests_in_test_tree(path: PurePosixPath) -> list[str]:
    """The tests a changed file below `<member>/tests/` selects."""
    if path.name.startswith("test_") and path.suffix == ".py":
        return [str(path)]
    top_level_parts = 3
    if len(path.parts) <= top_level_parts:
        return []
    directory = "/".join(path.parts[:top_level_parts])
    return [] if directory in SHARED_TEST_DIRS else [directory]


def _tests_for(name: str) -> list[str]:
    """The tests one changed file selects; the paths need not exist."""
    path = PurePosixPath(name)
    parts = path.parts
    if parts[0] in MEMBERS and parts[1:2] == ("tests",):
        return _tests_in_test_tree(path)
    if parts[: len(SERVICE_SOURCE)] == SERVICE_SOURCE:
        area = PurePosixPath(*parts[len(SERVICE_SOURCE) :])
        if len(area.parts) > 1:
            return [f"{SERVICE_TESTS}/{area.parts[0]}"]
        return [f"{SERVICE_TESTS}/test_{area.stem}.py"]
    if parts[0] in MEMBERS and parts[1:2] == ("src",):
        return [f"{parts[0]}/tests"]
    return [test for prefix, tests in AREAS.items() if name.startswith(prefix) for test in tests]


def select(root: Path, changed: Iterable[str]) -> list[str]:
    """Choose the test paths for a set of changed files.

    Args:
        root: Repository root.
        changed: Repository-relative POSIX paths of the changed files.

    Returns:
        Existing test paths, sorted, without a path that lies inside another one.
    """
    wanted = {*ALWAYS, *(test for name in changed for test in _tests_for(name))}
    existing = {test for test in wanted if (root / test).exists()}
    return sorted(
        test
        for test in existing
        if not any(str(parent) in existing for parent in PurePosixPath(test).parents)
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Select the tests and run them.

    Args:
        argv: Command-line arguments, defaulting to `sys.argv[1:]`.

    Returns:
        The process exit code.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="repository root")
    parser.add_argument("--list", action="store_true", help="print the selection, run nothing")
    args = parser.parse_args(argv)
    root = cast("Path", args.root).resolve()
    try:
        changed = changed_files(root)
    except GitError as error:
        sys.stderr.write(f"run_changed_tests.py: {error}\n")
        return EXIT_ERROR
    if changed is None:
        sys.stdout.write(f"run_changed_tests.py: no merge base with {BASE_REF}\n")
    tests = select(root, changed or [])
    sys.stdout.write("run_changed_tests.py: selected\n")
    sys.stdout.writelines(f"  {test}\n" for test in tests)
    sys.stdout.flush()
    if cast("bool", args.list):
        return EXIT_OK
    command = [sys.executable, "-m", "pytest", "-q", *tests]
    return subprocess.run(command, cwd=root, check=False).returncode  # noqa: S603 - own interpreter, list argv, no shell


if __name__ == "__main__":
    sys.exit(main())
