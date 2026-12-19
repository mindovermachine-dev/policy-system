"""Static assertions on `.github/workflows/scheduled-scans.yml`.

Once a week, and on demand, the workflow runs five scans of `main`, one job each: pip-audit, npm
audit, deptry, the licence allowlist and Trivy on the rendered chart. Each job runs the check of
the same id from `.insitu.yml`, so the command is defined once. When a scan fails, a last job
opens a `needs-triage` issue for it, or comments on the open one. Same `WorkflowFile` discipline
as the other workflow tests: parsed structure and `shlex` token vectors, never substring matching
on raw YAML. The one exception is the secret references, which are read from the raw text so
that none can hide in a place the structure walk does not visit.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, cast

import yaml

if TYPE_CHECKING:
    from pathlib import Path

    from conftest import WorkflowFile

SCANS = ("pip-audit", "npm-audit", "deptry", "licences", "chart-config-scan")
REPORT_JOB = "report"
REPORT_SCRIPT = "scripts/github/report-scan-failures.sh"
PREP_RUNNER = "./.github/actions/prep-runner"
CHECKOUT = "actions/checkout"
READ_ONLY_PERMISSIONS: tuple[dict[str, str], ...] = ({}, {"contents": "read"})
SCAN_PERMISSIONS = {"contents": "read"}
REPORT_PERMISSIONS = {"contents": "read", "issues": "write"}
REPORT_CONDITION = "${{ !cancelled() && contains(needs.*.result, 'failure') }}"
WEEKLY_CRON = re.compile(r"^\d{1,2} \d{1,2} \* \* [0-6]$")
SECRET_REFERENCE = re.compile(r"secrets\.(?P<name>\w+)")
ALLOWED_SECRETS = {"GITHUB_TOKEN"}
RUN_ID = "${{ github.run_id }}"


def _triggers(workflow: WorkflowFile) -> dict[str, object]:
    """The `on:` mapping; PyYAML parses the bare key `on` as the boolean `True`."""
    document = cast("dict[object, object]", workflow.document)
    triggers = document.get("on", document.get(True))
    assert isinstance(triggers, dict), "workflow has no `on:` mapping"
    return cast("dict[str, object]", triggers)


def _result_variable(scan: str) -> str:
    return scan.upper().replace("-", "_") + "_RESULT"


# --- Permissions and secrets ------------------------------------------------------------------


def test_the_workflow_token_is_read_only_and_only_the_report_job_may_write_issues(
    scheduled_scans_workflow: WorkflowFile,
) -> None:
    workflow = scheduled_scans_workflow

    assert workflow.mapping(workflow.document, "permissions") in READ_ONLY_PERMISSIONS, (
        "the workflow-level permissions must be empty or read-only"
    )
    for name, job in workflow.jobs.items():
        expected = REPORT_PERMISSIONS if name == REPORT_JOB else SCAN_PERMISSIONS
        assert workflow.mapping(job, "permissions") == expected, (
            f"job `{name}` must have exactly the permissions {expected}"
        )


def test_no_trigger_runs_untrusted_pull_request_code(
    scheduled_scans_workflow: WorkflowFile,
) -> None:
    assert "pull_request_target" not in _triggers(scheduled_scans_workflow), (
        "the workflow must not have a pull_request_target trigger"
    )


def test_no_secret_other_than_the_github_token_is_referenced(
    scheduled_scans_workflow: WorkflowFile,
) -> None:
    text = scheduled_scans_workflow.path.read_text(encoding="utf-8")

    referenced = {match["name"] for match in SECRET_REFERENCE.finditer(text)}

    assert referenced <= ALLOWED_SECRETS, f"secrets other than GITHUB_TOKEN: {referenced}"


# --- Triggers and scan jobs -------------------------------------------------------------------


def test_it_runs_weekly_and_on_demand_only(scheduled_scans_workflow: WorkflowFile) -> None:
    triggers = _triggers(scheduled_scans_workflow)

    assert set(triggers) == {"schedule", "workflow_dispatch"}, "triggers must be schedule+dispatch"
    schedule = cast("list[dict[str, str]]", triggers["schedule"])
    assert len(schedule) == 1, "exactly one schedule"
    assert WEEKLY_CRON.match(schedule[0]["cron"]), "the schedule must fire once a week"


def test_runs_queue_instead_of_cancelling_each_other(
    scheduled_scans_workflow: WorkflowFile,
) -> None:
    workflow = scheduled_scans_workflow
    concurrency = workflow.mapping(workflow.document, "concurrency")

    assert concurrency.get("group") == "scheduled-scans"
    assert concurrency.get("cancel-in-progress") is False


def test_there_is_one_job_per_scan_and_a_report_job(
    scheduled_scans_workflow: WorkflowFile,
) -> None:
    assert set(scheduled_scans_workflow.jobs) == {*SCANS, REPORT_JOB}


def test_each_scan_job_checks_out_main_and_runs_its_insitu_check(
    scheduled_scans_workflow: WorkflowFile, repo_root: Path
) -> None:
    workflow = scheduled_scans_workflow
    inventory = cast(
        "list[dict[str, object]]",
        yaml.safe_load((repo_root / ".insitu.yml").read_text(encoding="utf-8"))["inventory"],
    )
    declared = {str(check["id"]) for check in inventory}

    for scan in SCANS:
        job = workflow.job(scan)
        assert isinstance(job.get("timeout-minutes"), int), f"job `{scan}` has no timeout"
        checkouts = workflow.steps_using(job, CHECKOUT)
        assert len(checkouts) == 1, f"job `{scan}` must check out once"
        assert workflow.mapping(checkouts[0], "with") == {
            "ref": "main",
            "persist-credentials": False,
        }, f"job `{scan}` must check out main without persisting credentials"
        steps = workflow.steps(job)
        prep = [i for i, step in enumerate(steps) if step.get("uses") == PREP_RUNNER]
        runs = [i for i, step in enumerate(steps) if "run" in step]
        assert len(prep) == 1, f"job `{scan}` must prepare the runner once"
        assert "with" not in steps[prep[0]], f"job `{scan}` must not pass a verify wave"
        assert len(runs) == 1, f"job `{scan}` must run exactly one command"
        assert prep[0] < runs[0], f"job `{scan}` must prepare the runner before the scan"
        assert workflow.tokens(str(steps[runs[0]]["run"])) == ["gh", "insitu", "task", scan], (
            f"job `{scan}` must run `gh insitu task {scan}`"
        )
        assert scan in declared, f"`{scan}` is not a check in .insitu.yml"
        assert workflow.mapping(job, "env") == {"GH_TOKEN": "${{ secrets.GITHUB_TOKEN }}"}


# --- Reporting failures -----------------------------------------------------------------------


def test_the_report_job_runs_after_every_scan_only_when_one_failed(
    scheduled_scans_workflow: WorkflowFile,
) -> None:
    job = scheduled_scans_workflow.job(REPORT_JOB)

    assert sorted(scheduled_scans_workflow.needs(job)) == sorted(SCANS), (
        "the report job must need every scan job"
    )
    assert job.get("if") == REPORT_CONDITION, (
        "the report job must run when a scan failed and the run was not cancelled"
    )


def test_the_report_job_passes_every_scan_result_and_the_run_address_to_the_script(
    scheduled_scans_workflow: WorkflowFile, repo_root: Path
) -> None:
    workflow = scheduled_scans_workflow
    job = workflow.job(REPORT_JOB)
    env = workflow.mapping(job, "env")
    steps = workflow.steps_running(job, REPORT_SCRIPT)

    assert len(steps) == 1, f"the report job must run {REPORT_SCRIPT} once"
    assert (repo_root / REPORT_SCRIPT).is_file()
    assert workflow.tokens(str(steps[0]["run"])) == [
        REPORT_SCRIPT,
        *(f"{scan}=${_result_variable(scan)}" for scan in SCANS),
    ], "the script must get one <scan>=<result> argument per scan"
    for scan in SCANS:
        assert env.get(_result_variable(scan)) == f"${{{{ needs.{scan}.result }}}}", (
            f"{_result_variable(scan)} must carry the result of job `{scan}`"
        )
    assert RUN_ID in str(env.get("RUN_URL")), "RUN_URL must link the run"
    assert env.get("GH_TOKEN") == "${{ secrets.GITHUB_TOKEN }}"
    assert env.get("GH_REPO") == "${{ github.repository }}"
    checkouts = workflow.steps_using(job, CHECKOUT)
    assert len(checkouts) == 1
    assert workflow.mapping(checkouts[0], "with") == {"persist-credentials": False}
