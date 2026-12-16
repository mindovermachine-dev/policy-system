"""Tests that the guardrail documentation matches the `.insitu.yml` definitions.

Every command in the rules table of the checks page must equal the command of the check it names in
`.insitu.yml`, and the guard tests listed must match the guard test files on disk, so the page
cannot drift from the configuration.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, cast

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
CHECKS_PAGE = "docs/content/development/checks/index.md"
CHECKS = (REPO_ROOT / CHECKS_PAGE).read_text(encoding="utf-8")
TABLE_ROW = re.compile(r"^\| `([\w-]+)`[^|]*\|[^|]*\| `([^`]+)` +\|$", re.MULTILINE)
GUARD_DIR = "ps-service/tests/guardrails"
GUARD_TEST_PATH = re.compile(rf"{re.escape(GUARD_DIR)}/test_\w+\.py")


def _text(name: str) -> str:
    return (REPO_ROOT / name).read_text(encoding="utf-8")


def _section(heading: str) -> str:
    match = re.search(
        rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", CHECKS, re.DOTALL | re.MULTILINE
    )
    assert match is not None, f"the checks page must contain the section {heading!r}"
    return match.group(1)


def _insitu_commands() -> dict[str, str]:
    inventory = cast("list[dict[str, Any]]", yaml.safe_load(_text(".insitu.yml"))["inventory"])
    return {check["id"]: check.get("command", "") for check in inventory}


def test_every_table_command_equals_the_insitu_command_of_its_check() -> None:
    rows = TABLE_ROW.findall(_section("Rules of the short checks"))
    commands = _insitu_commands()

    assert rows
    for check_id, command in rows:
        assert commands.get(check_id) == command, check_id


def test_every_pytest_guard_is_listed_with_an_existing_path() -> None:
    listed = set(GUARD_TEST_PATH.findall(_section("Guard tests")))
    on_disk = {
        path.relative_to(REPO_ROOT).as_posix() for path in (REPO_ROOT / GUARD_DIR).glob("test_*.py")
    }

    assert on_disk, f"no guard test files found under {GUARD_DIR}"
    assert on_disk - listed == set(), "guard test files missing from the section"
    assert listed - on_disk == set(), "section names guard test files that do not exist"
