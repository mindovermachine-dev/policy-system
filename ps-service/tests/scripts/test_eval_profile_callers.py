"""The kind callers of the chart that have no test of their own pass `values-eval.yaml`.

`values.yaml` is the production-safe base, so a kind install or render that leaves the evaluator
profile out gets production settings. The FalkorDB upgrade proofs and the backup and restore
workflow install or render the chart on kind; each must name the profile file.
"""

from __future__ import annotations

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
PROFILE_FLAG = "values-eval.yaml"

CALLERS = (
    ("scripts/falkordb-upgrade-proof/run_on_kind.sh", "helm template"),
    ("scripts/falkordb-upgrade-proof/run_release_upgrade_on_kind.sh", "hc install"),
    (".github/workflows/backup-restore-e2e.yml", "helm install policy-system"),
)


def _command(text: str, start: str) -> str:
    """Return the shell command that begins with `start`, joined across continuation lines."""
    lines = text.splitlines()
    index = next(i for i, line in enumerate(lines) if line.strip().startswith(start))
    command = [lines[index]]
    while command[-1].rstrip().endswith("\\"):
        index += 1
        command.append(lines[index])
    return " ".join(command)


@pytest.mark.parametrize(("relative", "start"), CALLERS)
def test_the_kind_caller_passes_the_eval_profile(relative: str, start: str) -> None:
    command = _command((REPO_ROOT / relative).read_text("utf-8"), start)

    assert f"-f charts/policy-system/{PROFILE_FLAG}" in command or (
        f'-f "${{CHART_DIR}}/{PROFILE_FLAG}"' in command
    ), f"{relative}: `{start}` does not pass {PROFILE_FLAG}"
