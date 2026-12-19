"""Tests for `scripts/github/report-scan-failures.sh`.

The weekly scan workflow's last job calls the script with one `<scan>=<result>` argument per scan
job. For each failed scan it opens a `needs-triage` issue that links the run, or comments on the
open issue of that scan. The tests run the real script under bash with a fake `gh` first on
`PATH`, which logs its arguments and answers `gh issue list` from a file.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "github" / "report-scan-failures.sh"
RUN_URL = "https://github.com/example/repo/actions/runs/42"
TIMEOUT_SECONDS = 30
TITLE = "Weekly scan failed: npm-audit"

FAKE_GH = """#!/usr/bin/env bash
printf '%s\\0' "$@" >> "$GH_LOG"
printf '\\n' >> "$GH_LOG"
if [ "$1 $2" = "issue list" ]; then
  cat "$GH_LIST_OUTPUT"
fi
"""


@dataclass(frozen=True)
class Run:
    returncode: int
    calls: list[list[str]]
    stderr: str


class RunScript(Protocol):
    def __call__(self, *args: str, open_issues: str = "", run_url: str | None = RUN_URL) -> Run: ...


@pytest.fixture
def run_script(tmp_path: Path) -> RunScript:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "gh"
    fake.write_text(FAKE_GH, encoding="utf-8")
    fake.chmod(0o755)
    log = tmp_path / "gh.log"
    listing = tmp_path / "list.txt"

    def run(*args: str, open_issues: str = "", run_url: str | None = RUN_URL) -> Run:
        log.write_text("", encoding="utf-8")
        listing.write_text(open_issues, encoding="utf-8")
        bash = shutil.which("bash")
        assert bash is not None
        env = {
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "GH_LOG": str(log),
            "GH_LIST_OUTPUT": str(listing),
            "HOME": str(tmp_path),
        }
        if run_url is not None:
            env["RUN_URL"] = run_url
        completed = subprocess.run(  # noqa: S603 - fixed script path
            [bash, str(SCRIPT), *args],
            env=env,
            capture_output=True,
            text=True,
            timeout=TIMEOUT_SECONDS,
            check=False,
        )
        calls = [
            [part for part in line.split("\0") if part]
            for line in log.read_text(encoding="utf-8").splitlines()
            if line
        ]
        return Run(completed.returncode, calls, completed.stderr)

    return run


def _option(call: list[str], flag: str) -> str:
    return call[call.index(flag) + 1]


def test_a_failed_scan_without_an_open_issue_opens_one_labelled_for_triage(
    run_script: RunScript,
) -> None:
    result = run_script("pip-audit=success", "npm-audit=failure")

    assert result.returncode == 0, result.stderr
    creates = [call for call in result.calls if call[:2] == ["issue", "create"]]
    assert len(creates) == 1
    assert _option(creates[0], "--title") == TITLE
    assert _option(creates[0], "--label") == "needs-triage"
    body = _option(creates[0], "--body")
    assert RUN_URL in body
    assert "`npm-audit`" in body
    assert not [call for call in result.calls if call[:2] == ["issue", "comment"]]


def test_a_second_failure_of_the_same_scan_comments_on_the_open_issue(
    run_script: RunScript,
) -> None:
    result = run_script("npm-audit=failure", open_issues="17\n")

    assert result.returncode == 0, result.stderr
    comments = [call for call in result.calls if call[:2] == ["issue", "comment"]]
    assert len(comments) == 1
    assert comments[0][2] == "17"
    assert RUN_URL in _option(comments[0], "--body")
    assert not [call for call in result.calls if call[:2] == ["issue", "create"]]


def test_the_open_issue_is_looked_up_by_its_exact_title_among_open_issues(
    run_script: RunScript,
) -> None:
    result = run_script("npm-audit=failure")

    lists = [call for call in result.calls if call[:2] == ["issue", "list"]]
    assert len(lists) == 1
    assert _option(lists[0], "--state") == "open"
    assert TITLE in _option(lists[0], "--search")
    assert f'select(.title == "{TITLE}")' in _option(lists[0], "--jq")


def test_each_failed_scan_gets_its_own_issue(run_script: RunScript) -> None:
    result = run_script("deptry=failure", "licences=failure", "chart-config-scan=cancelled")

    titles = [_option(call, "--title") for call in result.calls if call[:2] == ["issue", "create"]]
    assert titles == ["Weekly scan failed: deptry", "Weekly scan failed: licences"]


def test_no_failed_scan_calls_nothing(run_script: RunScript) -> None:
    result = run_script("pip-audit=success", "deptry=skipped")

    assert result.returncode == 0
    assert result.calls == []


@pytest.mark.parametrize("argument", ["npm audit=failure", 'x"y=failure', "=failure", "pip-audit"])
def test_a_malformed_argument_is_refused_before_any_call(
    run_script: RunScript, argument: str
) -> None:
    result = run_script(argument)

    assert result.returncode == 2
    assert result.calls == []


def test_the_run_address_is_required(run_script: RunScript) -> None:
    result = run_script("npm-audit=failure", run_url=None)

    assert result.returncode != 0
    assert result.calls == []
