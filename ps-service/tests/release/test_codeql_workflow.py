"""Static assertions on `.github/workflows/codeql.yml` and its CodeQL config file.

CodeQL analyses the Python product code and the workflows on every push to a `ready/**` branch
and to `main`, weekly and on demand. It only reports: its results go to code scanning and it
never stops `merge-to-trunk` in `on_ready.yml`. Same `WorkflowFile` discipline as the other
workflow tests: parsed structure, never substring matching on raw YAML. The one exception is the
`# vX.Y.Z` pin comment, which YAML parsing drops, so it is read from the raw lines.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, cast

import yaml

if TYPE_CHECKING:
    from pathlib import Path

    from conftest import WorkflowFile

JOB = "analyze"
CONFIG_FILE = ".github/codeql/codeql-config.yml"
CODEQL_ACTION = "github/codeql-action"
CHECKOUT = "actions/checkout"
LANGUAGES = ["python", "actions"]
JOB_PERMISSIONS = {"contents": "read", "actions": "read", "security-events": "write"}
READ_ONLY_PERMISSIONS: tuple[dict[str, str], ...] = ({}, {"contents": "read"})
PUSH_BRANCHES = ["ready/**", "main"]
READY_CONCURRENCY_GROUP = "ready"
IGNORED_PATHS = {"**/tests/**", "ps-test-support/**"}
ANALYSED_SAMPLES = (
    "ps-service/src/ps_service/main.py",
    "ps-cli/src/ps_cli/main.py",
    "scripts/check_repo_hygiene.py",
    ".github/scripts/example.py",
)
IGNORED_SAMPLES = (
    "ps-service/tests/release/test_codeql_workflow.py",
    "ps-cli/tests/test_main.py",
    "ps-test-support/src/ps_test_support/plugin.py",
)
SECRET_REFERENCE = re.compile(r"secrets\.(?P<name>\w+)")
ALLOWED_SECRETS = {"GITHUB_TOKEN"}
CODEQL_USES_LINE = re.compile(
    rf"uses:\s*{re.escape(CODEQL_ACTION)}/(?P<step>[\w-]+)@(?P<sha>\S+)\s*(?P<comment>#.*)?$"
)
PINNED_SHA = re.compile(r"^[0-9a-f]{40}$")
VERSION_COMMENT = re.compile(r"^#\s*v\d+\.\d+\.\d+$")


def _triggers(workflow: WorkflowFile) -> dict[str, object]:
    """The `on:` mapping; PyYAML parses the bare key `on` as the boolean `True`."""
    document = cast("dict[object, object]", workflow.document)
    triggers = document.get("on", document.get(True))
    assert isinstance(triggers, dict), "workflow has no `on:` mapping"
    return cast("dict[str, object]", triggers)


def _strings(node: object) -> list[str]:
    """Every string scalar in a parsed YAML tree, keys included."""
    if isinstance(node, str):
        return [node]
    if isinstance(node, dict):
        mapping = cast("dict[object, object]", node)
        return [s for key, value in mapping.items() for s in (*_strings(key), *_strings(value))]
    if isinstance(node, list):
        return [s for item in cast("list[object]", node) for s in _strings(item)]
    return []


def _matrix_entries(workflow: WorkflowFile) -> list[dict[str, object]]:
    strategy = workflow.mapping(workflow.job(JOB), "strategy")
    matrix = cast("dict[str, object]", strategy.get("matrix", {}))
    include = matrix.get("include")
    assert isinstance(include, list), "the analysis job has no `strategy.matrix.include` list"
    return cast("list[dict[str, object]]", include)


def _codeql_step(workflow: WorkflowFile, step: str) -> dict[str, object]:
    steps = workflow.steps_using(workflow.job(JOB), f"{CODEQL_ACTION}/{step}")
    assert len(steps) == 1, f"expected exactly one `{CODEQL_ACTION}/{step}` step"
    return steps[0]


def _config(repo_root: Path) -> dict[str, object]:
    document: dict[str, object] = yaml.safe_load(
        (repo_root / CONFIG_FILE).read_text(encoding="utf-8")
    )
    return document


def test_token_is_read_only_except_for_uploading_results(codeql_workflow: WorkflowFile) -> None:
    workflow = codeql_workflow

    assert "permissions" in workflow.document, "workflow-level `permissions` is not set"
    assert workflow.mapping(workflow.document, "permissions") in READ_ONLY_PERMISSIONS, (
        "workflow-level `permissions` is not empty or read-only"
    )
    assert workflow.mapping(workflow.job(JOB), "permissions") == JOB_PERMISSIONS, (
        "the analysis job grants more or other permissions than code scanning needs"
    )


def test_untrusted_triggers_secrets_and_persisted_credentials_are_absent(
    codeql_workflow: WorkflowFile,
) -> None:
    workflow = codeql_workflow
    secrets = {
        match["name"]
        for text in _strings(workflow.document)
        for match in SECRET_REFERENCE.finditer(text)
    }

    assert "pull_request_target" not in _triggers(workflow), "`pull_request_target` is a trigger"
    assert secrets <= ALLOWED_SECRETS, f"secrets other than GITHUB_TOKEN referenced: {secrets}"
    checkouts = workflow.steps_using(workflow.job(JOB), CHECKOUT)
    assert len(checkouts) == 1, "expected exactly one checkout step"
    assert workflow.mapping(checkouts[0], "with").get("persist-credentials") is False, (
        "checkout persists the token in the git config"
    )


def test_runs_on_ready_and_main_pushes_weekly_and_on_demand(
    codeql_workflow: WorkflowFile,
) -> None:
    triggers = _triggers(codeql_workflow)

    assert set(triggers) == {"push", "schedule", "workflow_dispatch"}, "unexpected trigger set"
    push = cast("dict[str, object]", triggers["push"])
    assert push.get("branches") == PUSH_BRANCHES, "push does not cover `ready/**` and `main`"
    schedule = cast("list[dict[str, str]]", triggers["schedule"])
    assert len(schedule) == 1, "expected exactly one weekly schedule"
    minute, hour, day_of_month, month, day_of_week = schedule[0]["cron"].split()
    assert (day_of_month, month) == ("*", "*"), "schedule is not weekly"
    assert day_of_week.isdigit(), "schedule does not name one weekday"
    assert minute.isdigit(), "schedule does not name one minute"
    assert hour.isdigit(), "schedule does not name one hour"


def test_analyses_python_and_actions_without_building(codeql_workflow: WorkflowFile) -> None:
    workflow = codeql_workflow
    entries = _matrix_entries(workflow)

    assert [entry.get("language") for entry in entries] == LANGUAGES, "languages differ"
    assert all(entry.get("build-mode") == "none" for entry in entries), (
        "a language does not use `build-mode: none`"
    )
    init = workflow.mapping(_codeql_step(workflow, "init"), "with")
    assert init.get("languages") == "${{ matrix.language }}", "init ignores the matrix language"
    assert init.get("build-mode") == "${{ matrix.build-mode }}", "init ignores the build mode"


def test_nothing_is_installed_or_built_before_the_analysis(codeql_workflow: WorkflowFile) -> None:
    workflow = codeql_workflow
    steps = workflow.steps(workflow.job(JOB))
    analyze = _codeql_step(workflow, "analyze")
    before = steps[: steps.index(analyze)]

    assert not [step for step in steps if "run" in step], "a `run:` step installs or builds"
    allowed = (f"{CHECKOUT}@", f"{CODEQL_ACTION}/init@")
    extra = [step.get("uses") for step in before if not str(step.get("uses")).startswith(allowed)]
    assert extra == [], f"steps other than checkout and init run before analyze: {extra}"


def test_config_excludes_test_code_and_keeps_product_and_ci_code(
    codeql_workflow: WorkflowFile, repo_root: Path
) -> None:
    init = codeql_workflow.mapping(_codeql_step(codeql_workflow, "init"), "with")
    assert init.get("config-file") == f"./{CONFIG_FILE}", "init does not use the config file"

    ignored = cast("list[str]", _config(repo_root).get("paths-ignore"))
    assert set(ignored) == IGNORED_PATHS, f"paths-ignore differs: {ignored}"

    def excluded(path: str) -> bool:
        return any(PurePosixPath(path).full_match(pattern) for pattern in ignored)

    assert not [path for path in ANALYSED_SAMPLES if excluded(path)], "product code is excluded"
    assert all(excluded(path) for path in IGNORED_SAMPLES), "test code is analysed"


def test_every_codeql_action_step_uses_one_pinned_version(codeql_workflow: WorkflowFile) -> None:
    pins = {
        (match["sha"], (match["comment"] or "").strip())
        for line in codeql_workflow.path.read_text(encoding="utf-8").splitlines()
        if (match := CODEQL_USES_LINE.search(line))
    }

    assert len(pins) == 1, f"codeql-action steps use different pins: {pins}"
    ((sha, comment),) = pins
    assert PINNED_SHA.match(sha), f"codeql-action is not pinned to a full SHA: {sha}"
    assert VERSION_COMMENT.match(comment), f"codeql-action pin lacks a `# vX.Y.Z` comment: {sha}"


def test_findings_never_block_the_merge_to_trunk(
    codeql_workflow: WorkflowFile, on_ready_workflow: WorkflowFile
) -> None:
    workflow = codeql_workflow
    concurrency = workflow.mapping(workflow.document, "concurrency")

    assert concurrency.get("group") != READY_CONCURRENCY_GROUP, "shares the `ready` group"
    assert "workflow_run" not in _triggers(on_ready_workflow), "on_ready waits on a workflow"
    assert not [s for s in _strings(on_ready_workflow.document) if "codeql" in s.lower()], (
        "on_ready.yml references the CodeQL workflow"
    )
    analyze = workflow.mapping(_codeql_step(workflow, "analyze"), "with")
    assert analyze.get("upload", "always") == "always", "analyze does not upload its results"
    assert not [step for step in workflow.steps(workflow.job(JOB)) if "run" in step], (
        "a `run:` step could fail the job on results"
    )
