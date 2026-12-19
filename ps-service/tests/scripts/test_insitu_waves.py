"""Tests that `.insitu.yml` is the single definition of every check and that CI runs all of them.

The inventory, the wave lists, the tool configuration files and the CI workflows are read from
disk, so a drift in any of them fails here without running the tools themselves.
"""

from __future__ import annotations

import json
import re
import shlex
import tomllib
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
INSITU_PATH = REPO_ROOT / ".insitu.yml"
PYPROJECT_PATH = REPO_ROOT / "pyproject.toml"
MARKDOWNLINT_CONFIG_PATH = REPO_ROOT / ".markdownlint-cli2.jsonc"
CSPELL_CONFIG_PATH = REPO_ROOT / ".cspell.jsonc"
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"
PREP_RUNNER_ACTION = REPO_ROOT / ".github" / "actions" / "prep-runner" / "action.yml"

TRUNK_WORTHY_CHECKS = [
    "cspell",
    "markdownlint",
    "prettier",
    "verify-domain-schema-freshness",
    "actionlint",
    "ruff-check",
    "ruff-format",
    "mock-boundary-guardrail",
    "docstring-provenance",
    "unused-symbols",
    "import-layering",
    "config-drift",
    "doc-links",
    "repo-hygiene",
    "helm-lint",
    "helm-unittest",
    "chart-non-azure",
]
TEST_CHECKS = ["pytest", "basedpyright"]
AUDIT_CHECKS = ["pip-audit", "deptry", "licences", "action-refs"]
PYTEST_PARTS = ["pytest-eval-script", "pytest-deploy", "pytest-service", "pytest-rest"]
CHANGED_TESTS_CHECK = "pytest-changed"
SLOW_CHECKS = {
    "pytest",
    *PYTEST_PARTS,
    CHANGED_TESTS_CHECK,
    "basedpyright",
    "pip-audit",
    "deptry",
    "licences",
    "npm-audit",
    "chart-config-scan",
    "action-refs",
}
GUARDRAIL_CHECKS = [
    "unused-symbols",
    "import-layering",
    "config-drift",
    "doc-links",
    "repo-hygiene",
    "docstring-provenance",
    "mock-boundary-guardrail",
    "verify-domain-schema-freshness",
    "chart-non-azure",
]
INSITU_RUN = "gh insitu run "
PREP_RUNNER = "./.github/actions/prep-runner"
PYTEST_COMMAND = "uv run pytest -q"
IGNORE_FLAG = "--ignore="
CI_WAVES_BY_WORKFLOW = {
    "on_dev.yml": [["trunk-worthy"], ["test-changed"]],
    "on_ready.yml": [
        ["trunk-worthy", "types", "audit"],
        ["test-eval-script"],
        ["test-deploy"],
        ["test-service"],
        ["test-rest"],
    ],
}
LEGACY_RUNNER = "pre" + "-commit"
SELECTION_FLAGS = ("--changed" + "-since", "--all-files", "PYTHONPATH")


def _yaml(path: Path) -> dict[str, Any]:
    return cast("dict[str, Any]", yaml.safe_load(path.read_text(encoding="utf-8")))


def _pyproject() -> dict[str, Any]:
    return tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))


def _command(check_id: str) -> str:
    checks = [c for c in _yaml(INSITU_PATH)["inventory"] if c.get("id") == check_id]
    assert len(checks) == 1, f"check {check_id} must be declared exactly once"
    return str(checks[0]["command"]).strip()


def _wave_ids() -> list[str]:
    return [str(w["id"]) for w in _yaml(INSITU_PATH)["waves"]]


def _wave_checks(wave_id: str) -> list[str]:
    waves = [w for w in _yaml(INSITU_PATH)["waves"] if w.get("id") == wave_id]
    assert len(waves) == 1, f"wave {wave_id} must be declared exactly once"
    return cast("list[str]", waves[0]["checks"])


def _jsonc(path: Path) -> dict[str, Any]:
    """Parse a JSONC file: strip whole-line and trailing comments and trailing commas."""
    text = re.sub(r"(?m)^\s*//.*$", "", path.read_text(encoding="utf-8"))
    text = re.sub(r"(?m)(?<=[,\]\[{}\s])//[^\"\n]*$", "", text)
    text = re.sub(r",(\s*[}\]])", r"\1", text)
    return cast("dict[str, Any]", json.loads(text))


def test_waves_trunk_worthy_test_audit_follow_each_other_in_that_order() -> None:
    ids = _wave_ids()
    start = ids.index("trunk-worthy")

    assert ids[start : start + 3] == ["trunk-worthy", "test", "audit"]


@pytest.mark.parametrize(
    ("wave_id", "expected"),
    [
        ("trunk-worthy", TRUNK_WORTHY_CHECKS),
        ("test", TEST_CHECKS),
        ("audit", AUDIT_CHECKS),
        ("types", ["basedpyright"]),
        ("test-eval-script", ["pytest-eval-script"]),
        ("test-deploy", ["pytest-deploy"]),
        ("test-service", ["pytest-service"]),
        ("test-rest", ["pytest-rest"]),
        ("test-changed", [CHANGED_TESTS_CHECK]),
    ],
)
def test_wave_lists_exactly_its_checks(wave_id: str, expected: list[str]) -> None:
    assert sorted(_wave_checks(wave_id)) == sorted(expected)


def test_every_wave_check_is_declared_in_the_inventory() -> None:
    declared = {c["id"] for c in _yaml(INSITU_PATH)["inventory"] if "id" in c}

    for wave_id in _wave_ids():
        assert set(_wave_checks(wave_id)) <= declared


def test_no_check_command_invokes_the_legacy_hook_runner() -> None:
    for check in _yaml(INSITU_PATH)["inventory"]:
        assert LEGACY_RUNNER not in str(check.get("command", "")), check["id"]


def test_unused_symbols_and_import_layering_run_the_pinned_tools_directly() -> None:
    assert _command("unused-symbols") == "uv run vulture"
    assert _command("import-layering") == "uv run lint-imports"


def test_dev_group_pins_vulture_and_import_linter() -> None:
    dev = _pyproject()["dependency-groups"]["dev"]

    assert "vulture==2.16" in dev
    assert "import-linter==2.17" in dev


def test_dev_group_pins_deptry_to_an_exact_version() -> None:
    dev = _pyproject()["dependency-groups"]["dev"]

    assert [pin for pin in dev if pin.startswith("deptry")] == ["deptry==0.25.1"]


def test_deptry_checks_every_workspace_member_against_its_own_pyproject() -> None:
    members = _pyproject()["tool"]["uv"]["workspace"]["members"]
    tokens = shlex.split(_command("deptry"))

    loop = tokens[tokens.index("in") + 1 : tokens.index("do")]
    assert [member.removesuffix(";") for member in loop] == members
    assert tokens[tokens.index("deptry") - 2 : tokens.index("deptry") + 5] == [
        "uv", "run", "deptry", "--config", "$member/pyproject.toml", "$member/src", "||",
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("check_id", "command"),
    [
        ("markdownlint", "npx --no-install markdownlint-cli2"),
        ("cspell", "npx --no-install cspell"),
        ("import-layering", "uv run lint-imports"),
    ],
)
def test_selection_commands_are_bare(check_id: str, command: str) -> None:
    actual = _command(check_id)

    assert actual == command
    assert '"' not in actual
    assert "!" not in actual
    for flag in SELECTION_FLAGS:
        assert flag not in actual


def test_markdownlint_config_carries_the_exclusions_the_command_line_used_to_pass() -> None:
    globs = _jsonc(MARKDOWNLINT_CONFIG_PATH)["globs"]

    for excluded in ("!**/.orchestrator/**", "!CLAUDE.md", "!.github/agents/**"):
        assert excluded in globs


def test_cspell_config_selects_markdown_files_only() -> None:
    files = _jsonc(CSPELL_CONFIG_PATH)["files"]

    assert files
    assert all(pattern.endswith((".md", ".mdx", ".markdown")) for pattern in files)


@pytest.mark.parametrize("check_id", sorted(SLOW_CHECKS))
def test_slow_checks_stay_out_of_trunk_worthy(check_id: str) -> None:
    assert check_id not in _wave_checks("trunk-worthy")


@pytest.mark.parametrize("check_id", GUARDRAIL_CHECKS)
def test_guardrail_checks_run_in_trunk_worthy_and_never_in_fix_all(check_id: str) -> None:
    assert check_id in _wave_checks("trunk-worthy")
    assert check_id not in _wave_checks("fix-all")


def _prep_runner_jobs(workflow: str) -> list[dict[str, Any]]:
    """Every job of `workflow` that prepares the runner with the composite action."""
    return [
        job
        for job in _yaml(WORKFLOWS_DIR / workflow)["jobs"].values()
        if any(step.get("uses") == PREP_RUNNER for step in job.get("steps", []))
    ]


def _verified_waves(job: dict[str, Any]) -> list[list[str]]:
    """The waves the job's `verify` input names, once per value of its `part` matrix."""
    [step] = [step for step in job["steps"] if step.get("uses") == PREP_RUNNER]
    verify = str(step["with"]["verify"])
    assert verify.startswith(INSITU_RUN)
    parts = job.get("strategy", {}).get("matrix", {}).get("part", [""])
    return [
        verify.removeprefix(INSITU_RUN).replace("${{ matrix.part }}", part).split()
        for part in parts
    ]


@pytest.mark.parametrize(("workflow", "expected"), CI_WAVES_BY_WORKFLOW.items())
def test_ci_workflow_runs_exactly_its_waves(workflow: str, expected: list[list[str]]) -> None:
    waves = [waves for job in _prep_runner_jobs(workflow) for waves in _verified_waves(job)]

    assert sorted(waves) == sorted(expected)


def test_ready_runs_every_check_of_the_full_local_gate() -> None:
    """The four parts stand in for `pytest`; every other check runs under its own id."""
    ready = {
        check
        for waves in CI_WAVES_BY_WORKFLOW["on_ready.yml"]
        for wave_id in waves
        for check in _wave_checks(wave_id)
    }
    local = {
        check for wave_id in ("trunk-worthy", "test", "audit") for check in _wave_checks(wave_id)
    }

    assert ready == (local - {"pytest"}) | set(PYTEST_PARTS)


def _part_paths(check_id: str) -> tuple[list[Path], list[Path]]:
    """The paths the check passes to pytest and the paths it ignores; it may pass nothing else."""
    prefix = shlex.split(PYTEST_COMMAND)
    command = shlex.split(_command(check_id))
    assert command[: len(prefix)] == prefix
    args = command[len(prefix) :]
    run = [REPO_ROOT / arg for arg in args if not arg.startswith(IGNORE_FLAG)]
    ignored = [REPO_ROOT / arg.removeprefix(IGNORE_FLAG) for arg in args if IGNORE_FLAG in arg]
    for path in (*run, *ignored):
        assert path.exists(), f"{check_id} names {path}, which does not exist"
    return run, ignored


def test_every_test_file_is_in_exactly_one_pytest_part() -> None:
    testpaths = [
        REPO_ROOT / path for path in _pyproject()["tool"]["pytest"]["ini_options"]["testpaths"]
    ]
    files = [file for root in testpaths for file in root.rglob("test_*.py")]
    parts = {check_id: _part_paths(check_id) for check_id in PYTEST_PARTS}

    assert files
    for file in files:
        owners = [
            check_id
            for check_id, (run, ignored) in parts.items()
            if any(file.is_relative_to(path) for path in run or testpaths)
            and not any(file.is_relative_to(path) for path in ignored)
        ]
        assert len(owners) == 1, f"{file.relative_to(REPO_ROOT)} is in {owners}"


def test_pytest_rest_names_no_path_to_run_so_new_test_directories_are_covered() -> None:
    run, ignored = _part_paths("pytest-rest")

    assert not run
    assert ignored


def test_a_failing_pytest_part_does_not_cancel_the_others() -> None:
    job = _yaml(WORKFLOWS_DIR / "on_ready.yml")["jobs"]["pytest"]

    assert job["strategy"]["fail-fast"] is False


def test_issue_branches_do_not_queue_behind_each_other() -> None:
    concurrency = _yaml(WORKFLOWS_DIR / "on_dev.yml")["concurrency"]

    assert concurrency == {"group": "wrapup-${{ github.ref }}", "cancel-in-progress": True}


@pytest.mark.parametrize("workflow", CI_WAVES_BY_WORKFLOW)
def test_ci_workflow_jobs_can_post_commit_statuses(workflow: str) -> None:
    jobs = _prep_runner_jobs(workflow)

    assert jobs
    for job in jobs:
        assert job["permissions"]["statuses"] == "write"
        assert "GH_TOKEN" in yaml.safe_dump(job)


def test_prep_runner_action_runs_the_verify_input() -> None:
    assert "${{ inputs.verify }}" in PREP_RUNNER_ACTION.read_text(encoding="utf-8")


def test_chart_non_azure_runs_the_validation_script() -> None:
    assert _command("chart-non-azure") == "./scripts/validate-chart-non-azure.sh"
    assert (REPO_ROOT / "scripts" / "validate-chart-non-azure.sh").is_file()
