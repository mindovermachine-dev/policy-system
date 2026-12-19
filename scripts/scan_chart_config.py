"""Scan the rendered Helm chart for misconfigurations with the pinned Trivy.

The chart is rendered with `helm template --output-dir` for each profile in `PROFILES`, the same
renders the chart hardening guard checks (`ps-service/tests/guardrails/test_chart_workloads.py`).
Trivy `config` scans each render with the checks built into its pinned release
(`--skip-check-update`), so a new check arrives only with a deliberate version bump.

A HIGH or CRITICAL finding fails the scan unless an entry in `scripts/chart-scan-exceptions.yaml`
names its check id and its file, with a reason. An entry that no render uses fails too, so the
list cannot outlive what it excuses.

Trivy is downloaded once into `~/.cache/policy-system/trivy/<version>/` from its GitHub release,
and its archive is checked against the SHA-256 pinned here before it is unpacked. Rendering needs
`helm` and the chart's packaged dependencies (`gh insitu run post-create-deps`).

Usage: `uv run python scripts/scan_chart_config.py`

Exit codes: 0 clean, 1 at least one finding, 2 usage or environment error.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, cast

import yaml

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

EXIT_CLEAN = 0
EXIT_FINDINGS = 1
EXIT_ERROR = 2

REPO_ROOT = Path(__file__).resolve().parents[1]
CHART_DIR = REPO_ROOT / "charts" / "policy-system"
EXCEPTIONS_PATH = REPO_ROOT / "scripts" / "chart-scan-exceptions.yaml"
RELEASE = "ps"
SEVERITIES = "HIGH,CRITICAL"
SUBPROCESS_TIMEOUT_SECONDS = 300.0
HTTP_TIMEOUT_SECONDS = 120.0
_GUIDE = "See https://docs.mindovermachine.dev/policy-system/development/checks/#fix-a-failure."

TRIVY_VERSION = "0.77.0"
TRIVY_RELEASE_URL = "https://github.com/aquasecurity/trivy/releases/download/v{version}/{archive}"
TRIVY_ARCHIVES: Mapping[str, tuple[str, str]] = {
    "x86_64": (
        f"trivy_{TRIVY_VERSION}_Linux-64bit.tar.gz",
        "c9504e6ff8184b91e8e7266c84ad8538f76347f1e5488e07cb083855883cd9a6",
    ),
    "aarch64": (
        f"trivy_{TRIVY_VERSION}_Linux-ARM64.tar.gz",
        "fd74c0251b136a68532f1cdbe38c3a52c2da1b4f11b0b81f643babfbc36ca595",
    ),
}
"""`platform.machine()` mapped to the release archive and its SHA-256 from the release checksums."""

_MACHINE_ALIASES = {"amd64": "x86_64", "arm64": "aarch64"}

BASE_VALUES = ("llm.provider=ollama", "psService.localTestBypass.enabled=true")
PLACEHOLDER_VALUES = (
    "llm.azure.apiKey=placeholder-api-key",
    "llm.azure.apiBase=https://llm.example.invalid",
    "psService.localTestBypass.enabled=true",
)
"""Settings the profile files need to render: credentials and auth the chart otherwise refuses."""


class Profile(NamedTuple):
    """A render of the chart: `--set` values and the values files under the chart, in order."""

    values: tuple[str, ...]
    values_files: tuple[str, ...] = ()


PROFILES: Mapping[str, Profile] = {
    "default": Profile(BASE_VALUES),
    "authentik": Profile((*BASE_VALUES, "authentik.enabled=true")),
    "eval": Profile(PLACEHOLDER_VALUES, ("values-eval.yaml",)),
    "azure": Profile(PLACEHOLDER_VALUES, ("values-azure.yaml",)),
    "non-azure": Profile(PLACEHOLDER_VALUES, ("values-non-azure.yaml",)),
}


class EnvironmentFailureError(Exception):
    """The scan could not run: helm, Trivy, the download or the exception list failed."""


@dataclass(frozen=True, slots=True)
class Finding:
    """A failed Trivy check on one rendered file.

    Attributes:
        profile: The profile the chart was rendered with.
        target: The rendered file, relative to the render directory.
        check_id: The Trivy check id, such as `KSV-0014`.
        severity: The severity Trivy gives the check.
        message: Trivy's message, which names the resource.
    """

    profile: str
    target: str
    check_id: str
    severity: str
    message: str

    def render(self) -> str:
        """Format the finding as one report line.

        Returns:
            The line printed for this finding.
        """
        return (
            f"scan_chart_config.py: RULE chart-misconfiguration: {self.profile}/{self.target}: "
            f"{self.check_id} ({self.severity}): {self.message}. How to fix: change the chart, or "
            "add an entry with its reason to scripts/chart-scan-exceptions.yaml if the setting "
            f"is intended. {_GUIDE}"
        )


@dataclass(frozen=True, slots=True)
class ChartException:
    """An accepted finding: a check id on the listed rendered files, in any profile.

    Attributes:
        check_id: The Trivy check id.
        paths: Rendered files, relative to the render directory, exactly as Trivy names them.
        reason: Why the setting is intended.
    """

    check_id: str
    paths: tuple[str, ...]
    reason: str

    def render(self) -> str:
        """Format an unused exception as one report line.

        Returns:
            The line printed for this exception.
        """
        return (
            "scan_chart_config.py: RULE chart-exception-unused: "
            f"scripts/chart-scan-exceptions.yaml: {self.check_id} on {', '.join(self.paths)} "
            "matches no finding in any render. How to fix: remove the entry, or correct its "
            f"check id or path. {_GUIDE}"
        )


# --- Installing Trivy -------------------------------------------------------------------------


def install_archive(archive: bytes, sha256: str, destination: Path) -> Path:
    """Check a Trivy release archive against its pinned checksum and unpack the binary.

    Args:
        archive: The `.tar.gz` release archive.
        sha256: The pinned SHA-256 of the archive.
        destination: The directory that receives the `trivy` binary.

    Returns:
        The path of the unpacked binary.

    Raises:
        EnvironmentFailureError: When the checksum differs or the archive holds no `trivy`.
    """
    actual = hashlib.sha256(archive).hexdigest()
    if actual != sha256:
        message = f"the Trivy archive checksum is {actual}, not the pinned {sha256}"
        raise EnvironmentFailureError(message)
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        member = tar.extractfile("trivy")
        if member is None:
            message = "the Trivy archive holds no `trivy` file"
            raise EnvironmentFailureError(message)
        binary_bytes = member.read()
    destination.mkdir(parents=True, exist_ok=True)
    binary = destination / "trivy"
    partial = destination / "trivy.partial"
    partial.write_bytes(binary_bytes)
    partial.chmod(0o755)
    partial.replace(binary)
    return binary


def _require_helm() -> str:
    helm = shutil.which("helm")
    if helm is None:
        message = "helm is not on PATH. How to fix: gh insitu run install-helm"
        raise EnvironmentFailureError(message)
    return helm


def _ensure_trivy() -> Path:
    machine = platform.machine().lower()
    machine = _MACHINE_ALIASES.get(machine, machine)
    if sys.platform != "linux" or machine not in TRIVY_ARCHIVES:
        message = f"no pinned Trivy archive for {sys.platform} {machine}"
        raise EnvironmentFailureError(message)
    destination = Path.home() / ".cache" / "policy-system" / "trivy" / TRIVY_VERSION
    binary = destination / "trivy"
    if binary.is_file():
        return binary
    archive, sha256 = TRIVY_ARCHIVES[machine]
    url = TRIVY_RELEASE_URL.format(version=TRIVY_VERSION, archive=archive)
    request = urllib.request.Request(url, headers={"User-Agent": "policy-system-chart-scan"})  # noqa: S310 - fixed https URL
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_SECONDS) as response:  # noqa: S310 - fixed https URL
            data = cast("bytes", response.read())
    except (OSError, urllib.error.URLError) as error:
        message = f"downloading {url} failed: {error}"
        raise EnvironmentFailureError(message) from error
    return install_archive(data, sha256, destination)


# --- Rendering and scanning -------------------------------------------------------------------


def trivy_command(trivy: Path, render_dir: Path, output: Path) -> list[str]:
    """Build the Trivy command that scans one render.

    Args:
        trivy: The Trivy binary.
        render_dir: The directory `helm template --output-dir` wrote.
        output: Where Trivy writes its JSON report.

    Returns:
        The argument list.
    """
    return [
        str(trivy), "config",
        "--skip-check-update",
        "--severity", SEVERITIES,
        "--format", "json",
        "--output", str(output),
        "--quiet",
        str(render_dir),
    ]  # fmt: skip


def _run(command: Sequence[str]) -> None:
    try:
        subprocess.run(  # noqa: S603 - argument list built here, binaries resolved by path
            command, check=True, capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT_SECONDS
        )
    except subprocess.CalledProcessError as error:
        message = f"{Path(command[0]).name} failed:\n{error.stderr.strip()}"
        raise EnvironmentFailureError(message) from error
    except (OSError, subprocess.SubprocessError) as error:
        message = f"{Path(command[0]).name} failed: {error}"
        raise EnvironmentFailureError(message) from error


def _render(helm: str, profile: Profile, render_dir: Path) -> None:
    command = [helm, "template", RELEASE, str(CHART_DIR), "--output-dir", str(render_dir)]
    for values_file in profile.values_files:
        command += ["--values", str(CHART_DIR / values_file)]
    for value in profile.values:
        command += ["--set", value]
    _run(command)


def findings_from_report(profile: str, report: Mapping[str, object]) -> list[Finding]:
    """Read the failed checks out of one Trivy JSON report.

    Args:
        profile: The profile the scanned render belongs to.
        report: The parsed report.

    Returns:
        One finding per failed check, in report order.
    """
    findings: list[Finding] = []
    for result in cast("list[dict[str, object]]", report.get("Results") or []):
        target = str(result.get("Target", ""))
        for item in cast("list[dict[str, object]]", result.get("Misconfigurations") or []):
            if item.get("Status", "FAIL") != "FAIL":
                continue
            findings.append(
                Finding(
                    profile=profile,
                    target=target,
                    check_id=str(item.get("ID", "")),
                    severity=str(item.get("Severity", "")),
                    message=str(item.get("Message", "")).rstrip("."),
                )
            )
    return findings


def apply_exceptions(
    findings: Sequence[Finding], exceptions: Sequence[ChartException]
) -> tuple[list[Finding], list[ChartException]]:
    """Drop the findings an exception covers.

    Args:
        findings: Every finding of every render.
        exceptions: The exception list.

    Returns:
        The findings no exception covers, and the exceptions that covered nothing.
    """
    used: set[int] = set()
    remaining: list[Finding] = []
    for finding in findings:
        covering = [
            index
            for index, exception in enumerate(exceptions)
            if exception.check_id == finding.check_id and finding.target in exception.paths
        ]
        used.update(covering)
        if not covering:
            remaining.append(finding)
    unused = [exception for index, exception in enumerate(exceptions) if index not in used]
    return remaining, unused


def load_exceptions(path: Path) -> list[ChartException]:
    """Parse the exception list.

    Args:
        path: The YAML file.

    Returns:
        The exceptions, in file order.

    Raises:
        EnvironmentFailureError: When an entry lacks its check id, its paths or its reason.
    """
    document = cast("dict[str, object] | None", yaml.safe_load(path.read_text(encoding="utf-8")))
    entries = cast("list[dict[str, object]]", (document or {}).get("exceptions") or [])
    exceptions: list[ChartException] = []
    for number, entry in enumerate(entries, start=1):
        check_id = str(entry.get("id") or "")
        paths = tuple(str(p) for p in cast("list[object]", entry.get("paths") or []))
        reason = str(entry.get("reason") or "").strip()
        if not check_id or not paths or not reason:
            message = f"{path}: exception {number} needs an `id`, `paths` and a `reason`"
            raise EnvironmentFailureError(message)
        exceptions.append(ChartException(check_id, paths, reason))
    return exceptions


def _scan_all(helm: str, trivy: Path, work_dir: Path) -> list[Finding]:
    findings: list[Finding] = []
    for name, profile in PROFILES.items():
        render_dir = work_dir / name
        output = work_dir / f"{name}.json"
        _render(helm, profile, render_dir)
        _run(trivy_command(trivy, render_dir, output))
        report = cast("dict[str, object]", json.loads(output.read_text(encoding="utf-8")))
        findings += findings_from_report(name, report)
    return findings


def main(argv: Sequence[str] | None = None) -> int:
    """Render, scan and report.

    Args:
        argv: Command-line arguments; none are accepted.

    Returns:
        The exit code.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.parse_args(argv)
    try:
        exceptions = load_exceptions(EXCEPTIONS_PATH)
        helm = _require_helm()
        trivy = _ensure_trivy()
        with tempfile.TemporaryDirectory(prefix="chart-scan-") as work_dir:
            findings = _scan_all(helm, trivy, Path(work_dir))
    except EnvironmentFailureError as error:
        sys.stderr.write(f"scan_chart_config.py: {error}\n")
        return EXIT_ERROR
    remaining, unused = apply_exceptions(findings, exceptions)
    for line in [finding.render() for finding in remaining] + [e.render() for e in unused]:
        sys.stdout.write(line + "\n")
    if remaining or unused:
        return EXIT_FINDINGS
    sys.stdout.write(
        f"scan_chart_config.py: Trivy {TRIVY_VERSION} found no {SEVERITIES} misconfiguration "
        f"outside the exception list in the {', '.join(PROFILES)} renders\n"
    )
    return EXIT_CLEAN


if __name__ == "__main__":
    sys.exit(main())
