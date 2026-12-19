"""Offline structural guards for the release SBOMs and attestations of `on_semver.yml`.

A release ships a CycloneDX SBOM per image platform, read from that platform's pushed GHCR
digest, and one for the `ps-cli` wheel, read from `uv.lock`. Each is attested (signed) on its
artifact, with build provenance next to it, and uploaded to the GitHub Release with its hash in
`SHA256SUMS`. GitHub Actions cannot run here, so these tests read the parsed workflow and run
only the two shell snippets that can run offline: the digest lookup (against a fake `docker`)
and the wheel SBOM export (against the real `uv.lock`). Whether the attestations verify is
checked on a real release.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from typing import TYPE_CHECKING, cast

import pytest

if TYPE_CHECKING:
    from pathlib import Path

    from conftest import WorkflowFile

GATE_JOB = "verify-tag-on-main"
BUILD_JOB = "build"
PUBLISH_JOB = "publish"
WHEEL_JOB = "ps-cli-wheel"
RELEASE_JOB = "github-release"

SBOM_ACTION = "anchore/sbom-action"
ATTEST_ACTION = "actions/attest"
ARCHES = ("amd64", "arm64")
SYFT_VERSION_FORMAT = "v"
DIGESTS_STEP_ID = "digests"
WHEEL_SBOM_STEP_ID = "wheel-sbom"
IMAGE_SBOM_ARTIFACT = "image-sboms"
WHEEL_ARTIFACT = "ps-cli-release"
WHEEL_GLOB = "dist/ps_cli-*.whl"
SBOM_GLOB = "dist/*.cdx.json"
SHA256SUMS = "SHA256SUMS"
DEV_GROUP_PACKAGES = ("pytest", "ruff", "basedpyright", "ps-test-support")

# The permissions each job held before SBOMs were added, plus the two attestation scopes on the
# jobs that attest. Any other change, to any job, fails the comparison.
EXPECTED_PERMISSIONS = {
    GATE_JOB: {"contents": "read"},
    BUILD_JOB: {"contents": "read"},
    PUBLISH_JOB: {
        "contents": "read",
        "packages": "write",
        "id-token": "write",
        "attestations": "write",
    },
    WHEEL_JOB: {"contents": "read", "id-token": "write", "attestations": "write"},
    RELEASE_JOB: {"contents": "write"},
}
ATTESTATION_SCOPES = ("id-token", "attestations")

SUBPROCESS_TIMEOUT_SECONDS = 120.0
FAKE_INDEX_DIGEST = "sha256:" + "c" * 64
FAKE_DIGESTS = {"amd64": "sha256:" + "a" * 64, "arm64": "sha256:" + "b" * 64}


def _with(step: dict[str, object]) -> dict[str, object]:
    value = step.get("with")
    assert isinstance(value, dict), f"step {step.get('name')!r} has no `with:` mapping"
    return cast("dict[str, object]", value)


def _step_with_id(workflow: WorkflowFile, job: str, step_id: str) -> dict[str, object]:
    steps = [step for step in workflow.steps(workflow.job(job)) if step.get("id") == step_id]
    assert len(steps) == 1, f"expected one step `id: {step_id}` in `{job}`, found {len(steps)}"
    return steps[0]


def _image_sbom_file(arch: str) -> str:
    return f"${{{{ env.SBOM_DIR }}}}/ps-service-${{{{ env.IMAGE_TAG }}}}-linux-{arch}.cdx.json"


# --------------------------------------------------------------------------------------
# Attestation scopes only where attestations are made, no new write scopes
# --------------------------------------------------------------------------------------


def test_every_job_holds_exactly_its_expected_permissions(on_semver_workflow: WorkflowFile) -> None:
    """No job gains `packages: write` or `contents: write`; attest scopes are scoped."""
    actual = {
        name: on_semver_workflow.mapping(job, "permissions")
        for name, job in on_semver_workflow.jobs.items()
    }

    assert actual == EXPECTED_PERMISSIONS, (
        f"job permissions changed; expected {EXPECTED_PERMISSIONS}, got {actual}"
    )


def test_attestation_scopes_are_held_only_by_jobs_that_attest(
    on_semver_workflow: WorkflowFile,
) -> None:
    """`id-token`/`attestations: write` exactly on the jobs that use `actions/attest`."""
    jobs = on_semver_workflow.jobs
    attesting = {
        name for name, job in jobs.items() if on_semver_workflow.steps_using(job, ATTEST_ACTION)
    }
    scoped = {
        name
        for name, job in jobs.items()
        if any(
            scope in on_semver_workflow.mapping(job, "permissions") for scope in ATTESTATION_SCOPES
        )
    }

    assert attesting == {PUBLISH_JOB, WHEEL_JOB}, f"jobs that attest: {sorted(attesting)}"
    assert scoped == attesting, (
        f"attestation scopes are held by {sorted(scoped)} but only {sorted(attesting)} attest"
    )


# --------------------------------------------------------------------------------------
# Image SBOMs from the pushed digests, Syft version explicit
# --------------------------------------------------------------------------------------


def test_each_platform_sbom_is_read_from_its_pushed_digest(
    on_semver_workflow: WorkflowFile,
) -> None:
    """One SBOM per platform, from `<image>@<digest>` in GHCR, never a local tag."""
    publish = on_semver_workflow.job(PUBLISH_JOB)
    sbom_steps = on_semver_workflow.steps_using(publish, SBOM_ACTION)

    images = sorted(str(_with(step).get("image")) for step in sbom_steps)
    assert images == [
        f"${{{{ env.IMAGE }}}}@${{{{ steps.{DIGESTS_STEP_ID}.outputs.{arch} }}}}" for arch in ARCHES
    ], f"image SBOMs must be read from the pushed per-platform digests, got {images}"

    for step in sbom_steps:
        inputs = _with(step)
        # A registry username makes the action pass `registry:<ref>` to Syft, so the image is
        # read from GHCR and not from a local Docker daemon.
        assert inputs.get("registry-username") == "${{ github.actor }}", step.get("name")
        assert inputs.get("registry-password") == "${{ secrets.GITHUB_TOKEN }}", step.get("name")
        assert inputs.get("format") == "cyclonedx-json", step.get("name")
        assert inputs.get("upload-release-assets") is False, step.get("name")
    assert sorted(str(_with(step).get("output-file")) for step in sbom_steps) == [
        _image_sbom_file(arch) for arch in ARCHES
    ]


def test_sbom_output_folder_exists_before_any_sbom_step(on_semver_workflow: WorkflowFile) -> None:
    """`$SBOM_DIR` is created before the first SBOM step: the action does not create it."""
    steps = on_semver_workflow.steps(on_semver_workflow.job(PUBLISH_JOB))
    first_sbom = next(
        index
        for index, step in enumerate(steps)
        if str(step.get("uses", "")).startswith(f"{SBOM_ACTION}@")
    )
    creates = [
        index
        for index, step in enumerate(steps[:first_sbom])
        if on_semver_workflow.tokens(str(step.get("run", ""))) == ["mkdir", "-p", "$SBOM_DIR"]
    ]

    assert creates, 'no step before the first SBOM step runs `mkdir -p "$SBOM_DIR"`'


def test_syft_version_is_set_explicitly_on_every_sbom_step(
    on_semver_workflow: WorkflowFile,
) -> None:
    """The Syft version is pinned in the workflow, not left to the action's default."""
    sbom_steps = on_semver_workflow.steps_using(on_semver_workflow.job(PUBLISH_JOB), SBOM_ACTION)

    versions = {str(_with(step).get("syft-version", "")) for step in sbom_steps}
    assert len(sbom_steps) == len(ARCHES)
    assert len(versions) == 1, f"every SBOM step must use the same Syft version, got {versions}"
    (version,) = versions
    assert version.startswith(SYFT_VERSION_FORMAT) and version.count(".") == 2, (
        f"syft-version must be an exact vX.Y.Z, got {version!r}"
    )


def test_sbom_component_is_named_after_the_released_image_and_version(
    on_semver_workflow: WorkflowFile,
) -> None:
    """Syft labels the SBOM with the released image and tag, not `build-<arch>`."""
    env = on_semver_workflow.mapping(on_semver_workflow.job(PUBLISH_JOB), "env")

    assert env.get("SYFT_SOURCE_NAME") == "ghcr.io/mindovermachine-dev/ps-service"
    assert env.get("SYFT_SOURCE_VERSION") == f"${{{{ needs.{GATE_JOB}.outputs.image-tag }}}}"


def _run_digest_step(
    on_semver_workflow: WorkflowFile, tmp_path: Path, manifest: dict[str, object]
) -> tuple[subprocess.CompletedProcess[str], str]:
    bash = shutil.which("bash")
    jq = shutil.which("jq")
    if jq is None:
        pytest.skip("jq is not installed")
    assert bash is not None
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    docker = fake_bin / "docker"
    docker.write_text(f"#!/bin/sh\ncat <<'EOF'\n{json.dumps(manifest)}\nEOF\n", encoding="utf-8")
    docker.chmod(0o755)
    output = tmp_path / "github_output"
    output.touch()
    body = str(_step_with_id(on_semver_workflow, PUBLISH_JOB, DIGESTS_STEP_ID)["run"])
    result = subprocess.run(  # noqa: S603 - bash is shutil.which-resolved; the body is the repo's own workflow step
        [bash, "-e", "-c", body],
        capture_output=True,
        text=True,
        timeout=SUBPROCESS_TIMEOUT_SECONDS,
        env={
            "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
            "GITHUB_OUTPUT": str(output),
            "IMAGE": "ghcr.io/example/ps-service",
            "IMAGE_TAG": "1.2.3",
        },
        check=False,
    )
    return result, output.read_text(encoding="utf-8")


def _manifest(platforms: dict[str, str]) -> dict[str, object]:
    return {
        "schemaVersion": 2,
        "mediaType": "application/vnd.oci.image.index.v1+json",
        "digest": FAKE_INDEX_DIGEST,
        "manifests": [
            {"digest": digest, "platform": {"os": "linux", "architecture": arch}}
            for arch, digest in platforms.items()
        ],
    }


def test_digest_step_outputs_the_manifest_list_and_each_platform_digest(
    on_semver_workflow: WorkflowFile, tmp_path: Path
) -> None:
    """The digests come from the published manifest list, one per platform."""
    result, output = _run_digest_step(on_semver_workflow, tmp_path, _manifest(FAKE_DIGESTS))

    assert result.returncode == 0, result.stdout + result.stderr
    assert output.splitlines() == [
        f"index={FAKE_INDEX_DIGEST}",
        *(f"{arch}={FAKE_DIGESTS[arch]}" for arch in ARCHES),
    ]


def test_digest_step_fails_when_a_platform_is_missing(
    on_semver_workflow: WorkflowFile, tmp_path: Path
) -> None:
    """A manifest list without arm64 fails the step instead of skipping its SBOM."""
    result, _ = _run_digest_step(
        on_semver_workflow, tmp_path, _manifest({"amd64": FAKE_DIGESTS["amd64"]})
    )

    assert result.returncode != 0
    assert "linux/arm64" in result.stdout


# --------------------------------------------------------------------------------------
# Attestations on the digests and the wheel
# --------------------------------------------------------------------------------------


def test_each_platform_sbom_is_attested_on_its_own_digest(on_semver_workflow: WorkflowFile) -> None:
    """The amd64 SBOM is attested on the amd64 digest, and so on, pushed to GHCR."""
    attests = on_semver_workflow.steps_using(on_semver_workflow.job(PUBLISH_JOB), ATTEST_ACTION)
    sbom_attests = {
        str(_with(step).get("subject-digest")): str(_with(step).get("sbom-path"))
        for step in attests
        if "sbom-path" in _with(step)
    }

    assert sbom_attests == {
        f"${{{{ steps.{DIGESTS_STEP_ID}.outputs.{arch} }}}}": _image_sbom_file(arch)
        for arch in ARCHES
    }
    for step in attests:
        assert _with(step).get("subject-name") == "${{ env.IMAGE }}", step.get("name")
        assert _with(step).get("push-to-registry") is True, step.get("name")


def test_manifest_list_carries_a_build_provenance_attestation(
    on_semver_workflow: WorkflowFile,
) -> None:
    """Provenance (no predicate, no SBOM) on the manifest list's digest."""
    attests = on_semver_workflow.steps_using(on_semver_workflow.job(PUBLISH_JOB), ATTEST_ACTION)
    provenance = [
        step
        for step in attests
        if not {"sbom-path", "predicate", "predicate-path", "predicate-type"} & set(_with(step))
    ]

    assert [_with(step).get("subject-digest") for step in provenance] == [
        f"${{{{ steps.{DIGESTS_STEP_ID}.outputs.index }}}}"
    ]


def test_wheel_carries_provenance_and_sbom_attestations(on_semver_workflow: WorkflowFile) -> None:
    """The wheel is attested twice, provenance and its uv.lock SBOM."""
    attests = on_semver_workflow.steps_using(on_semver_workflow.job(WHEEL_JOB), ATTEST_ACTION)

    assert [
        (_with(step).get("subject-path"), _with(step).get("sbom-path")) for step in attests
    ] == [
        (WHEEL_GLOB, None),
        (WHEEL_GLOB, f"${{{{ steps.{WHEEL_SBOM_STEP_ID}.outputs.path }}}}"),
    ]


def test_wheel_sbom_export_lists_runtime_dependencies_only(
    on_semver_workflow: WorkflowFile, tmp_path: Path, repo_root: Path
) -> None:
    """The exact CI step yields a CycloneDX SBOM of ps-cli's runtime deps."""
    bash = shutil.which("bash")
    assert bash is not None
    assert shutil.which("uv") is not None, "uv must be on PATH to run the SBOM export"
    output = tmp_path / "github_output"
    output.touch()
    body = str(_step_with_id(on_semver_workflow, WHEEL_JOB, WHEEL_SBOM_STEP_ID)["run"])
    # The step writes under `dist/`; run it from a scratch dir holding the lockfile and members.
    for name in ("pyproject.toml", "uv.lock", "ps-cli", "ps-service", "ps-test-support"):
        source = repo_root / name
        if source.exists():
            (tmp_path / name).symlink_to(source)

    result = subprocess.run(  # noqa: S603 - bash is shutil.which-resolved; the body is the repo's own workflow step
        [bash, "-e", "-c", f"mkdir -p dist\n{body}"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=SUBPROCESS_TIMEOUT_SECONDS,
        env={**os.environ, "GITHUB_OUTPUT": str(output)},
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr

    (line,) = output.read_text(encoding="utf-8").splitlines()
    sbom_path = tmp_path / line.removeprefix("path=")
    sbom = json.loads(sbom_path.read_text(encoding="utf-8"))
    component = sbom["metadata"]["component"]
    names = {item["name"] for item in sbom["components"]}

    assert sbom["bomFormat"] == "CycloneDX"
    assert component["name"] == "ps-cli"
    assert sbom_path.name == f"ps-cli-{component['version']}.cdx.json"
    assert {"httpx", "rich"} <= names, f"runtime dependencies missing from the SBOM: {names}"
    assert not names & set(DEV_GROUP_PACKAGES), f"dev-group packages in the SBOM: {names}"


# --------------------------------------------------------------------------------------
# SBOMs reach the release and SHA256SUMS
# --------------------------------------------------------------------------------------


def test_release_job_downloads_both_sbom_artifacts(on_semver_workflow: WorkflowFile) -> None:
    """The release job receives the image SBOMs and the wheel with its SBOM."""
    downloads = on_semver_workflow.steps_using(
        on_semver_workflow.job(RELEASE_JOB), "actions/download-artifact"
    )

    assert sorted(str(_with(step).get("name")) for step in downloads) == sorted(
        [IMAGE_SBOM_ARTIFACT, WHEEL_ARTIFACT]
    )
    assert {_with(step).get("path") for step in downloads} == {"dist"}


def test_sboms_are_hashed_into_sha256sums_and_uploaded(on_semver_workflow: WorkflowFile) -> None:
    """Every SBOM is listed in SHA256SUMS and uploaded as a release asset."""
    release = on_semver_workflow.job(RELEASE_JOB)
    (sums,) = on_semver_workflow.steps_running(release, "sha256sum")
    uploads = [
        step
        for step in on_semver_workflow.steps(release)
        if on_semver_workflow.tokens(str(step.get("run", "")))[:3] == ["gh", "release", "upload"]
    ]

    sums_tokens = on_semver_workflow.tokens(str(sums["run"]))
    assert sums_tokens == ["sha256sum", WHEEL_GLOB, SBOM_GLOB, ">", SHA256SUMS]
    assert len(uploads) == 1
    upload_tokens = on_semver_workflow.tokens(str(uploads[0]["run"]))
    for asset in (WHEEL_GLOB, SBOM_GLOB, SHA256SUMS):
        assert asset in upload_tokens, f"`gh release upload` must upload {asset}: {upload_tokens}"


# --------------------------------------------------------------------------------------
# A failed SBOM or attestation step stops the release
# --------------------------------------------------------------------------------------


def test_sbom_and_attestation_steps_cannot_be_skipped_on_failure(
    on_semver_workflow: WorkflowFile,
) -> None:
    """No `continue-on-error` or `if:` on the steps or jobs that make SBOMs."""
    soft = [
        (name, step.get("name"))
        for name in (PUBLISH_JOB, WHEEL_JOB)
        for step in on_semver_workflow.steps(on_semver_workflow.job(name))
        if "continue-on-error" in step or "if" in step
    ]
    soft_jobs = [
        name
        for name in (PUBLISH_JOB, WHEEL_JOB, RELEASE_JOB)
        if {"continue-on-error", "if"} & set(on_semver_workflow.job(name))
    ]

    assert not soft, f"steps that a failure could skip past: {soft}"
    assert not soft_jobs, f"jobs that a failure could skip past: {soft_jobs}"


def test_release_is_created_only_after_both_attesting_jobs(
    on_semver_workflow: WorkflowFile,
) -> None:
    """`github-release` needs `publish` and `ps-cli-wheel`, which needs `publish`."""
    release_needs = on_semver_workflow.needs(on_semver_workflow.job(RELEASE_JOB))
    wheel_needs = on_semver_workflow.needs(on_semver_workflow.job(WHEEL_JOB))

    assert {PUBLISH_JOB, WHEEL_JOB} <= set(release_needs), f"github-release needs: {release_needs}"
    assert PUBLISH_JOB in wheel_needs, f"ps-cli-wheel needs: {wheel_needs}"
