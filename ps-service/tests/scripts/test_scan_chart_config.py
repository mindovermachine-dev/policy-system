"""Tests for `scripts/scan_chart_config.py` and its exception list.

The scan renders the chart for the profiles the hardening guard checks, runs the pinned Trivy on
each render and fails on a HIGH or CRITICAL misconfiguration that no exception covers, or on an
exception that no render uses. These tests drive the pure parts with in-memory Trivy reports and
a local archive, so they need neither helm, Trivy nor the network.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import sys
import tarfile
import textwrap
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from guardrails.test_chart_workloads import PROFILES as GUARD_PROFILES

if TYPE_CHECKING:
    import types

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = REPO_ROOT / "scripts" / "scan_chart_config.py"
EXCEPTIONS_PATH = REPO_ROOT / "scripts" / "chart-scan-exceptions.yaml"
SHA256 = 64


def _load_script() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("scan_chart_config", SCRIPT_PATH)
    if spec is None or spec.loader is None:  # pragma: no cover - defensive
        message = f"could not load spec for {SCRIPT_PATH}"
        raise ImportError(message)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


scan = _load_script()

ROLE = "policy-system/charts/authentik/charts/serviceAccount/templates/role.yaml"
CONFIGMAP = "policy-system/templates/ps-postgres-init-configmap.yaml"


def _misconfiguration(check_id: str, message: str, severity: str = "HIGH") -> dict[str, object]:
    return {"ID": check_id, "Severity": severity, "Message": message, "Status": "FAIL"}


def _report(*results: tuple[str, list[dict[str, object]]]) -> dict[str, object]:
    return {
        "Results": [
            {"Target": target, "Misconfigurations": misconfigurations}
            for target, misconfigurations in results
        ]
    }


# --- Profiles and pins ------------------------------------------------------------------------


def test_the_scan_renders_exactly_the_profiles_the_hardening_guard_checks() -> None:
    assert {
        name: (profile.values, profile.values_files) for name, profile in scan.PROFILES.items()
    } == {name: (profile.values, profile.values_files) for name, profile in GUARD_PROFILES.items()}


def test_trivy_is_pinned_to_an_exact_version_with_a_checksum_per_architecture() -> None:
    assert scan.TRIVY_VERSION.count(".") == 2
    assert all(part.isdigit() for part in scan.TRIVY_VERSION.split("."))
    assert set(scan.TRIVY_ARCHIVES) == {"x86_64", "aarch64"}
    for archive, sha256 in scan.TRIVY_ARCHIVES.values():
        assert archive.startswith(f"trivy_{scan.TRIVY_VERSION}_Linux-")
        assert len(sha256) == SHA256
        assert all(c in "0123456789abcdef" for c in sha256)


def test_trivy_runs_with_its_built_in_checks_only_and_reports_high_and_critical() -> None:
    command = scan.trivy_command(Path("/bin/trivy"), Path("/render"), Path("/out.json"))

    assert command[:2] == ["/bin/trivy", "config"]
    assert "--skip-check-update" in command
    assert command[command.index("--severity") + 1] == "HIGH,CRITICAL"
    assert command[-1] == "/render"


# --- Installing the pinned Trivy --------------------------------------------------------------


def _archive(binary: bytes) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        info = tarfile.TarInfo("trivy")
        info.size = len(binary)
        tar.addfile(info, io.BytesIO(binary))
    return buffer.getvalue()


def test_a_verified_archive_is_unpacked_to_an_executable(tmp_path: Path) -> None:
    archive = _archive(b"#!/bin/sh\necho trivy\n")

    binary = scan.install_archive(archive, hashlib.sha256(archive).hexdigest(), tmp_path)

    assert binary == tmp_path / "trivy"
    assert binary.read_bytes() == b"#!/bin/sh\necho trivy\n"
    assert binary.stat().st_mode & 0o111


def test_an_archive_with_another_checksum_is_refused_and_nothing_is_written(tmp_path: Path) -> None:
    archive = _archive(b"tampered")

    with pytest.raises(scan.EnvironmentFailureError, match="checksum"):
        scan.install_archive(archive, "0" * SHA256, tmp_path)

    assert not (tmp_path / "trivy").exists()


# --- Findings and exceptions ------------------------------------------------------------------


def test_each_misconfiguration_is_named_with_its_profile_file_check_id_and_resource() -> None:
    report = _report(
        (ROLE, [_misconfiguration("KSV-0056", "Role 'authentik' should not have access")]),
        (CONFIGMAP, []),
    )

    findings = scan.findings_from_report("azure", report)

    assert [finding.render() for finding in findings] == [
        "scan_chart_config.py: RULE chart-misconfiguration: azure/" + ROLE + ": KSV-0056 (HIGH): "
        "Role 'authentik' should not have access. How to fix: change the chart, or add an entry "
        "with its reason to scripts/chart-scan-exceptions.yaml if the setting is intended. "
        "See https://docs.mindovermachine.dev/policy-system/development/checks/#fix-a-failure."
    ]


def test_passed_checks_and_a_report_without_results_give_no_findings() -> None:
    passed = {**_misconfiguration("KSV-0014", "fine"), "Status": "PASS"}

    assert scan.findings_from_report("default", _report((CONFIGMAP, [passed]))) == []
    assert scan.findings_from_report("default", {}) == []


def test_an_exception_covers_its_check_on_its_files_only() -> None:
    exception = scan.ChartException("KSV-0109", (CONFIGMAP,), "psql variables, no secret")
    findings = [
        scan.Finding("default", CONFIGMAP, "KSV-0109", "HIGH", "stores secrets"),
        scan.Finding("default", ROLE, "KSV-0109", "HIGH", "stores secrets"),
        scan.Finding("default", CONFIGMAP, "KSV-0056", "HIGH", "role"),
    ]

    remaining, unused = scan.apply_exceptions(findings, [exception])

    assert remaining == findings[1:]
    assert unused == []


def test_an_exception_that_no_render_uses_is_reported() -> None:
    exception = scan.ChartException("KSV-0014", ("policy-system/templates/gone.yaml",), "old")

    remaining, unused = scan.apply_exceptions([], [exception])

    assert remaining == []
    assert unused == [exception]
    assert "RULE chart-exception-unused" in unused[0].render()
    assert "KSV-0014" in unused[0].render()


def test_the_exception_list_gives_every_entry_a_check_id_files_and_a_reason() -> None:
    exceptions = scan.load_exceptions(EXCEPTIONS_PATH)

    assert exceptions
    for exception in exceptions:
        assert exception.check_id.startswith("KSV-"), exception
        assert exception.paths, exception
        assert all(not path.startswith("/") and "*" not in path for path in exception.paths)
        assert len(exception.reason.split()) >= 5, exception


@pytest.mark.parametrize(
    "entry",
    [
        "- id: KSV-0014\n  paths: [a.yaml]\n",
        "- id: KSV-0014\n  paths: []\n  reason: because it is so\n",
        "- paths: [a.yaml]\n  reason: because it is so\n",
    ],
    ids=["no-reason", "no-paths", "no-id"],
)
def test_an_incomplete_exception_is_refused(tmp_path: Path, entry: str) -> None:
    path = tmp_path / "exceptions.yaml"
    path.write_text("exceptions:\n" + textwrap.indent(entry, "  "), "utf-8")

    with pytest.raises(scan.EnvironmentFailureError):
        scan.load_exceptions(path)
