"""Static assertions on `.github/workflows/on_semver.yml` — the ps-service release pipeline.

Why this module lives under `ps-service/tests/` rather than a new root-level `tests/`:
the workflow it asserts on is the release pipeline *of ps-service*, the root
`pyproject.toml`'s `testpaths` covers only the two workspace members' test dirs, and
`ps-service/tests` is already inside basedpyright's `include` list — a root-level
`tests/` would be a strict-type-checking blind spot.

`pyyaml`: `yaml` is **not** a declared dev dependency. It arrives
as a `litellm` runtime transitive, pinned in the shared `uv.lock`, and is therefore
present in the workspace venv every test run already uses. Declaring it directly would be a
legitimate hardening follow-on (adding a dependency is a permission-gated action).

Assertion style: every assertion is made against the **parsed structure**
(`yaml.safe_load` for the job graph, `needs:` edges, `permissions:` maps and `with:`
mappings) or against `shlex.split` **token vectors** of `run:` bodies, so argument order
and flag/value pairing are asserted rather than mere text presence. No substring
matching against the raw YAML text is used to prove a structural property.

Gate mechanism: the push must be gated on **both** matrix legs
*structurally*. These tests therefore assert the cross-job dependency graph — `needs:`
edges, `permissions:` maps and the absence of a registry login in the build job — and
never step ordering inside a single job. GitHub's implicit `success()` over `needs:`
requires every matrix leg green, which is the property under test.

GitHub Actions cannot be executed locally, so the workflow properties are covered here
statically only.
"""

from __future__ import annotations

import re
import shlex
import shutil
import subprocess
import tomllib
import zipfile
from pathlib import Path
from typing import cast

import pytest
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[2]
_WORKFLOW_PATH = _REPO_ROOT / ".github" / "workflows" / "on_semver.yml"
_README_PATH = _REPO_ROOT / "README.md"

_GATE_JOB = "verify-tag-on-main"
_BUILD_JOB = "build"
_PUBLISH_JOB = "publish"
_GITHUB_RELEASE_JOB = "github-release"
_PS_CLI_WHEEL_JOB = "ps-cli-wheel"
_RELEASE_JOBS = (_GATE_JOB, _BUILD_JOB, _PUBLISH_JOB)
_GH_TT_EXTENSION = "devx-cafe/gh-tt"
_GH_TT_PIN = "dc445201"
_CREATE_GITHUB_RELEASE_SCRIPT = "scripts/release/create-github-release.sh"

_RESOLVE_TAG_STEP_ID = "resolve-tag"
_IMAGE_REFERENCE = "ghcr.io/mindovermachine-dev/ps-service"
_SMOKE_TAG_EXPRESSION = "ps-service:smoke-${{ matrix.arch }}"
_EXPORTED_TARBALL = "/tmp/ps-service-${{ matrix.arch }}.tar"  # noqa: S108 - workflow text, not a path this test opens
_IMAGE_ARTIFACT_EXPRESSION = "image-${{ matrix.arch }}"
_DOWNLOAD_DIR = "/tmp/images"  # noqa: S108 - workflow text, not a path this test opens
_LOADED_TARBALL = "/tmp/images/ps-service-$arch.tar"  # noqa: S108 - workflow text, not a path this test opens
_SMOKE_TAG_IN_SHELL = "ps-service:smoke-$arch"
_BUILD_TAG_IN_SHELL = f"{_IMAGE_REFERENCE}:build-$arch"
_NO_DOCKERFILE_CLAIM = "the repo has no Dockerfile"

_SECRET_REFERENCE = re.compile(r"secrets\.([A-Za-z_][A-Za-z0-9_]*)")
_GITHUB_EXPRESSION = re.compile(r"\$\{\{")
_SHELL_VARIABLE = re.compile(r"\$(\w+)|\$\{(\w+)\}")
_ROUTE_AROUND_THE_GATE = ("always(", "failure(", "cancelled(")

_BASH_TIMEOUT_SECONDS = 10.0

# The `ps-cli-wheel` job builds and attests the wheel; `github-release` uploads it.
_UV_BUILD_STEP_TOKENS = ["uv", "build", "--package", "ps-cli", "--out-dir", "dist"]
_WHEEL_GLOB_TOKEN = "dist/ps_cli-*.whl"
_SHA256SUMS_FILENAME = "SHA256SUMS"
_RELEASE_TAG_SHELL_VARIABLE = "$RELEASE_TAG"
_WHEEL_NAME_PATTERN = re.compile(r"^ps_cli-\d+\.\d+\.\d+-py3-none-any\.whl$")
_PS_CLI_PYPROJECT_PATH = _REPO_ROOT / "ps-cli" / "pyproject.toml"
_UV_BUILD_TIMEOUT_SECONDS = 120.0


# --------------------------------------------------------------------------------------
# Parsing helpers — every assertion below reads the parsed structure through these.
# --------------------------------------------------------------------------------------


def _load_workflow() -> dict[str, object]:
    """Parse `on_semver.yml` into a mapping.

    Annotating the `yaml.safe_load` result (which is `Any`) at this one boundary keeps
    basedpyright strict clean without a `cast` or a `types-PyYAML` dependency.
    """
    workflow: dict[str, object] = yaml.safe_load(_WORKFLOW_PATH.read_text(encoding="utf-8"))
    return workflow


def _jobs() -> dict[str, dict[str, object]]:
    """Return the workflow's `jobs:` mapping, keyed by job id."""
    jobs = _load_workflow().get("jobs")
    assert isinstance(jobs, dict), "on_semver.yml has no `jobs:` mapping"
    return cast("dict[str, dict[str, object]]", jobs)


def _job(name: str) -> dict[str, object]:
    """Return one job by id, failing with the actual job list when it is absent."""
    jobs = _jobs()
    assert name in jobs, f"job `{name}` is not defined; jobs are {sorted(jobs)}"
    return jobs[name]


def _require_release_graph(jobs: dict[str, dict[str, object]]) -> None:
    """Assert the three-job release graph exists.

    Shared precondition for the invariants that quantify over that graph (referential
    integrity of `needs:`, no gate-routing `if:`, no `${{ }}` inside a `run:` body).
    Without it those tests would quantify over an empty set and pass vacuously.
    """
    missing = [name for name in _RELEASE_JOBS if name not in jobs]
    assert not missing, f"release job(s) {missing} are not defined; jobs are {sorted(jobs)}"


def _steps(job: dict[str, object]) -> list[dict[str, object]]:
    """Return a job's `steps:` list."""
    steps = job.get("steps")
    assert isinstance(steps, list), "job has no `steps:` list"
    return cast("list[dict[str, object]]", steps)


def _mapping(step: dict[str, object], key: str) -> dict[str, object]:
    """Return a step's sub-mapping (`with:`, `env:`) as a mapping, or an empty one."""
    value = step.get(key)
    if value is None:
        return {}
    assert isinstance(value, dict), f"step `{key}:` is not a mapping"
    return cast("dict[str, object]", value)


def _needs(job: dict[str, object]) -> list[str]:
    """Return a job's `needs:` as a list, normalising the scalar shorthand."""
    needs = job.get("needs")
    if needs is None:
        return []
    if isinstance(needs, str):
        return [needs]
    assert isinstance(needs, list), "`needs:` is neither a string nor a list"
    return [str(item) for item in cast("list[object]", needs)]


def _tokens(run_body: str) -> list[str]:
    """Tokenise a `run:` body, dropping the newline tokens shlex emits for continuations."""
    return [token for token in shlex.split(run_body) if token != "\n"]


def _run_bodies(job: dict[str, object]) -> list[str]:
    """Return every `run:` body in a job, in declaration order."""
    return [str(step["run"]) for step in _steps(job) if "run" in step]


def _step_with_id(job: dict[str, object], step_id: str) -> dict[str, object] | None:
    """Return the step declaring `id: <step_id>`, or None."""
    return next((step for step in _steps(job) if step.get("id") == step_id), None)


def _steps_using(job: dict[str, object], action: str) -> list[dict[str, object]]:
    """Return every step whose `uses:` names `action` (any pinned version)."""
    return [step for step in _steps(job) if str(step.get("uses", "")).startswith(f"{action}@")]


def _steps_running(job: dict[str, object], token: str) -> list[dict[str, object]]:
    """Return every step whose `run:` body contains `token` as a whole shell token."""
    return [step for step in _steps(job) if token in _tokens(str(step.get("run", "")))]


def _effective_tokens(job: dict[str, object], step: dict[str, object]) -> list[str]:
    """Tokenise a step's `run:` body with its workflow/job/step `env:` bindings substituted in.

    The workflow deliberately routes values through `env:` instead of interpolating `${{ }}`
    into shell text, so `$ARCH` in a body and `ARCH: ${{ matrix.arch }}` in the
    step's `env:` are one fact split across two places. Resolving the chain here lets an
    identity assertion compare a single fully-expanded token vector -- one reason to fail --
    instead of pairing a raw token against a separate lookup. Names with no binding (shell
    loop variables such as `$arch`) are left verbatim.
    """
    bindings: dict[str, str] = {}
    for scope in (_mapping(_load_workflow(), "env"), _mapping(job, "env"), _mapping(step, "env")):
        bindings.update({name: str(value) for name, value in scope.items()})

    def _expand(match: re.Match[str]) -> str:
        return bindings.get(match.group(1) or match.group(2), match.group(0))

    return [_SHELL_VARIABLE.sub(_expand, token) for token in _tokens(str(step.get("run", "")))]


# --------------------------------------------------------------------------------------
# The file parses, the placeholder is gone, the reused gate is intact
# --------------------------------------------------------------------------------------


def test_workflow_yaml_parses_and_every_needs_target_is_a_defined_job() -> None:
    """`on_semver.yml` parses, and every `needs:` edge points at a job that exists.

    Catches the failure mode substring assertions miss entirely: a typo in a `needs:`
    target, which GitHub rejects at workflow load time.
    """
    jobs = _jobs()
    _require_release_graph(jobs)

    dangling = {
        name: [target for target in _needs(job) if target not in jobs]
        for name, job in jobs.items()
        if any(target not in jobs for target in _needs(job))
    }

    assert not dangling, f"`needs:` targets that are not defined jobs: {dangling}"


def test_placeholder_deploy_to_prod_job_is_gone() -> None:
    """The scaffold's `deploy-to-prod` placeholder job does not exist."""
    jobs = _jobs()

    assert "deploy-to-prod" not in jobs, "the placeholder `deploy-to-prod` job is still present"

    placeholder_runs = [
        body for job in jobs.values() for body in _run_bodies(job) if "Placeholder deploy" in body
    ]
    assert not placeholder_runs, f"placeholder deploy step body still present: {placeholder_runs}"


def _ancestry_check_step() -> dict[str, object]:
    """Return the gate's single ancestry-check step, failing if it is absent or duplicated."""
    gate = _job(_GATE_JOB)
    steps = [step for step in _steps(gate) if "merge-base" in str(step.get("run", ""))]
    assert len(steps) == 1, f"expected exactly one ancestry check, found {len(steps)}"
    return steps[0]


def test_gate_checks_out_the_full_history_its_ancestry_check_needs() -> None:
    """`git merge-base` needs the whole graph, so the gate's checkout is unshallow."""
    checkouts = _steps_using(_job(_GATE_JOB), "actions/checkout")

    assert checkouts, "the gate job no longer checks the repository out"
    assert _mapping(checkouts[0], "with").get("fetch-depth") == 0, (
        "the gate's checkout lost `fetch-depth: 0`; `git merge-base` needs full history"
    )


def test_gate_still_fails_the_run_on_a_tag_that_is_not_an_ancestor_of_main() -> None:
    """The existing off-main gate is reused, not weakened or bypassed."""
    tokens = _tokens(str(_ancestry_check_step()["run"]))

    assert "--is-ancestor" in tokens, "the gate no longer runs `git merge-base --is-ancestor`"
    assert "exit" in tokens, "the gate no longer fails the run on an off-main tag"


def test_gate_verifies_the_raw_git_tag_not_the_normalised_image_tag() -> None:
    """The `v`-strip must not change what the gate verifies."""
    assert _mapping(_ancestry_check_step(), "env").get("TAG_NAME") == (
        f"${{{{ steps.{_RESOLVE_TAG_STEP_ID}.outputs.git-tag }}}}"
    ), "the gate must verify the raw git tag, not the normalised image tag"


# --------------------------------------------------------------------------------------
# The structural push gate — cross-job, never step order
# --------------------------------------------------------------------------------------


def test_publish_is_the_only_job_that_can_write_to_the_registry() -> None:
    """Only `publish` can write to GHCR.

    Structural, not ordinal: the build job declares `contents: read` only and contains no
    registry login, so no build step *can* push regardless of where it sits in the job.

    A job that declares **no** `permissions:` map is counted as write-capable, not as safe.
    It silently inherits the repository's default `GITHUB_TOKEN` scopes, which are configured
    outside this file, can include `packages: write`, and can change without any diff here.
    Merely asking `"packages" in permissions` would pass such a job vacuously, which is
    exactly the hole this test exists to close.
    """
    jobs = _jobs()
    _require_release_graph(jobs)

    assert _job(_PUBLISH_JOB).get("permissions") == {
        "contents": "read",
        "packages": "write",
        "id-token": "write",
        "attestations": "write",
    }
    assert _job(_BUILD_JOB).get("permissions") == {"contents": "read"}

    write_capable = [
        name
        for name, job in jobs.items()
        if name != _PUBLISH_JOB
        and (
            not isinstance(job.get("permissions"), dict)
            or "packages" in _mapping(job, "permissions")
        )
    ]
    assert not write_capable, (
        f"jobs other than `{_PUBLISH_JOB}` hold, or inherit by declaring no `permissions:` "
        f"map at all, a token that may carry `packages: write`: {write_capable}"
    )

    logins = [
        name
        for name, job in jobs.items()
        if name != _PUBLISH_JOB and _steps_using(job, "docker/login-action")
    ]
    assert not logins, f"jobs other than `{_PUBLISH_JOB}` log in to a registry: {logins}"


def test_publish_job_needs_both_the_gate_and_the_build_job() -> None:
    """The push cannot run unless the gate and every build leg succeeded.

    GitHub's implicit `success()` over `needs:` requires **all** legs of the `build` matrix
    green. This is a structural check of the cross-job graph rather than of step ordering.
    """
    _require_release_graph(_jobs())
    needs = _needs(_job(_PUBLISH_JOB))

    assert set(needs) == {_GATE_JOB, _BUILD_JOB}, (
        f"`{_PUBLISH_JOB}` needs {sorted(needs)}, not both `{_GATE_JOB}` and `{_BUILD_JOB}`"
    )


def test_publish_job_declares_no_job_level_if_condition() -> None:
    """A job-level `if:` replaces the implicit `success()` over `needs:`."""
    _require_release_graph(_jobs())

    assert "if" not in _job(_PUBLISH_JOB), (
        f"a job-level `if:` on `{_PUBLISH_JOB}` replaces the implicit `success()` over `needs:`"
    )


def test_build_job_itself_depends_on_the_gate() -> None:
    """Nothing is built for a tag the off-main gate has not cleared."""
    _require_release_graph(_jobs())

    assert _needs(_job(_BUILD_JOB)) == [_GATE_JOB], "`build` must itself depend on the gate"


def test_build_is_the_matrix_job_so_that_needing_it_needs_every_leg() -> None:
    """The smoke tests live in the matrix job `publish` declares in its `needs:`."""
    assert "matrix" in _mapping(_job(_BUILD_JOB), "strategy"), (
        "`build` must be the matrix job, so that needing it needs every leg"
    )


def test_build_matrix_does_not_fail_fast() -> None:
    """Both legs' smoke results are wanted for diagnostics; the gate is `needs:`, not fail-fast."""
    assert _mapping(_job(_BUILD_JOB), "strategy").get("fail-fast") is False, (
        "`fail-fast: false` keeps both legs' smoke results; the gate is `needs:`, not fail-fast"
    )


def test_no_build_step_pushes_to_a_registry() -> None:
    """The build job builds and loads locally; it performs zero registry writes."""
    build = _job(_BUILD_JOB)

    build_steps = _steps_using(build, "docker/build-push-action")
    assert len(build_steps) == 1, f"expected exactly one build step, found {len(build_steps)}"

    options = _mapping(build_steps[0], "with")
    assert options.get("push") is False, "the build step must not push"
    assert options.get("load") is True, "the build step must load the image for the smoke test"
    assert options.get("tags") == _SMOKE_TAG_EXPRESSION

    pushing = [body for body in _run_bodies(build) if "push" in _tokens(body)]
    assert not pushing, f"a `run:` body in the build job pushes: {pushing}"


def test_matrix_covers_exactly_amd64_and_arm64_on_native_runners() -> None:
    """One native runner per architecture, no emulation."""
    matrix = _mapping(_mapping(_job(_BUILD_JOB), "strategy"), "matrix")
    legs = matrix.get("include")

    assert legs == [
        {"runner": "ubuntu-latest", "platform": "linux/amd64", "arch": "amd64"},
        {"runner": "ubuntu-24.04-arm", "platform": "linux/arm64", "arch": "arm64"},
    ], f"matrix legs are {legs!r}"
    assert _job(_BUILD_JOB).get("runs-on") == "${{ matrix.runner }}"


# --------------------------------------------------------------------------------------
# The published tags and the single tag derivation
# --------------------------------------------------------------------------------------


def test_publish_creates_a_manifest_list_tagged_with_the_release_tag_and_latest() -> None:
    """One `imagetools create` merges both legs into two tags.

    Asserted as a token vector, so flag/value pairing and argument order are proven, not
    just the presence of the strings somewhere in the body.
    """
    merge_bodies = [body for body in _run_bodies(_job(_PUBLISH_JOB)) if "imagetools" in body]
    assert len(merge_bodies) >= 1, "no `docker buildx imagetools` step in the publish job"

    create = [body for body in merge_bodies if "create" in _tokens(body)]
    assert len(create) == 1, f"expected exactly one `imagetools create`, found {len(create)}"

    assert _tokens(create[0]) == [
        "docker",
        "buildx",
        "imagetools",
        "create",
        "-t",
        "$IMAGE:$IMAGE_TAG",
        "-t",
        "$IMAGE:latest",
        "$IMAGE:build-amd64",
        "$IMAGE:build-arm64",
    ]
    assert _load_workflow().get("env") == {"IMAGE": _IMAGE_REFERENCE}


def test_image_tag_is_derived_from_the_gated_tag_by_one_expression() -> None:
    """Exactly one place normalises the tag, and publish consumes it.

    Two derivations would let the verified tag and the published tag drift apart.
    """
    assert _job(_GATE_JOB).get("outputs") == {
        "git-tag": f"${{{{ steps.{_RESOLVE_TAG_STEP_ID}.outputs.git-tag }}}}",
        "image-tag": f"${{{{ steps.{_RESOLVE_TAG_STEP_ID}.outputs.image-tag }}}}",
    }
    assert _mapping(_job(_PUBLISH_JOB), "env").get("IMAGE_TAG") == (
        f"${{{{ needs.{_GATE_JOB}.outputs.image-tag }}}}"
    )

    text = _WORKFLOW_PATH.read_text(encoding="utf-8")
    assert text.count("${TAG_NAME#v}") == 1, (
        "the leading-`v` strip must appear exactly once in the whole workflow"
    )


def _build_tagged_repo(tmp_path: Path, git: str, tags: tuple[str, ...]) -> Path:
    """Build a throwaway `git init -b main` repo with one commit and the given tags (X-05)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    environment = {
        "PATH": "/usr/bin:/bin",
        "GIT_AUTHOR_NAME": "Seed Author",
        "GIT_AUTHOR_EMAIL": "seed@example.invalid",
        "GIT_COMMITTER_NAME": "Seed Author",
        "GIT_COMMITTER_EMAIL": "seed@example.invalid",
    }

    def _git(*args: str) -> None:
        subprocess.run(  # noqa: S603 - `git` is a shutil.which-resolved absolute path; args are test literals
            [git, "-C", str(repo), *args],
            check=True,
            capture_output=True,
            text=True,
            timeout=_BASH_TIMEOUT_SECONDS,
            env=environment,
        )

    subprocess.run(  # noqa: S603 - `git` is a shutil.which-resolved absolute path; args are test literals
        [git, "init", "-q", "-b", "main", str(repo)],
        check=True,
        capture_output=True,
        text=True,
        timeout=_BASH_TIMEOUT_SECONDS,
        env=environment,
    )
    _git("commit", "-q", "--allow-empty", "-m", "seed")
    for tag in tags:
        _git("tag", tag)
    return repo


def _run_resolve_tag_snippet(
    bash: str,
    snippet: str,
    *,
    cwd: Path,
    tag_name: str,
    output_file: Path,
    summary_file: Path,
) -> subprocess.CompletedProcess[str]:
    """Execute the `resolve-tag` step's `run:` body in `cwd`, capturing outputs and summary."""
    output_file.touch()
    summary_file.touch()
    return subprocess.run(  # noqa: S603 - bash is a shutil.which-resolved absolute path, the snippet is read from the repo's own workflow (see docstring)
        [bash, "-c", snippet],
        capture_output=True,
        text=True,
        timeout=_BASH_TIMEOUT_SECONDS,
        cwd=cwd,
        env={
            "TAG_NAME": tag_name,
            "GITHUB_OUTPUT": str(output_file),
            "GITHUB_STEP_SUMMARY": str(summary_file),
            "PATH": "/usr/bin:/bin",
        },
        check=False,
    )


def test_resolve_tag_prefers_the_raw_tag_and_falls_back_to_the_bare_tag(tmp_path: Path) -> None:
    """X-05: the raw tag wins when it exists; otherwise the bare (`v`-stripped) tag is used.

    `v1.2.3` and `1.2.3` must resolve to the identical `git-tag`/`image-tag` pair; a
    pre-release prefix such as `rc1.2.3` must survive untouched; and when both the raw and
    bare tags exist (`v2.0.0`), the raw tag is preferred as `git-tag`.
    """
    bash = shutil.which("bash")
    git = shutil.which("git")
    if bash is None or git is None:
        pytest.skip("bash/git are not available on this machine")

    repo = _build_tagged_repo(tmp_path, git, ("1.2.3", "rc1.2.3", "v2.0.0"))

    step = _step_with_id(_job(_GATE_JOB), _RESOLVE_TAG_STEP_ID)
    assert step is not None, f"the gate job has no step with `id: {_RESOLVE_TAG_STEP_ID}`"
    snippet = str(step["run"])

    for tag_name, expected_git_tag, expected_image_tag in (
        ("v1.2.3", "1.2.3", "1.2.3"),
        ("1.2.3", "1.2.3", "1.2.3"),
        ("rc1.2.3", "rc1.2.3", "rc1.2.3"),
        ("v2.0.0", "v2.0.0", "2.0.0"),
    ):
        output_file = tmp_path / f"{tag_name}.env"
        summary_file = tmp_path / f"{tag_name}.summary.md"
        result = _run_resolve_tag_snippet(
            bash,
            snippet,
            cwd=repo,
            tag_name=tag_name,
            output_file=output_file,
            summary_file=summary_file,
        )

        assert result.returncode == 0, f"{tag_name}: {result.stdout}{result.stderr}"
        assert output_file.read_text(encoding="utf-8").splitlines() == [
            f"git-tag={expected_git_tag}",
            f"image-tag={expected_image_tag}",
        ]


def test_resolve_tag_fails_naming_both_candidates_when_neither_tag_exists(
    tmp_path: Path,
) -> None:
    """X-05: neither `v9.9.9` nor `9.9.9` exists, so the step fails naming both."""
    bash = shutil.which("bash")
    git = shutil.which("git")
    if bash is None or git is None:
        pytest.skip("bash/git are not available on this machine")

    repo = _build_tagged_repo(tmp_path, git, ("1.2.3", "rc1.2.3", "v2.0.0"))

    step = _step_with_id(_job(_GATE_JOB), _RESOLVE_TAG_STEP_ID)
    assert step is not None, f"the gate job has no step with `id: {_RESOLVE_TAG_STEP_ID}`"
    snippet = str(step["run"])

    output_file = tmp_path / "v9.9.9.env"
    summary_file = tmp_path / "v9.9.9.summary.md"
    result = _run_resolve_tag_snippet(
        bash,
        snippet,
        cwd=repo,
        tag_name="v9.9.9",
        output_file=output_file,
        summary_file=summary_file,
    )

    assert result.returncode == 1
    summary = summary_file.read_text(encoding="utf-8")
    assert "v9.9.9" in summary
    assert "9.9.9" in summary
    assert output_file.read_text(encoding="utf-8") == ""


# --------------------------------------------------------------------------------------
# `github-release` job (S10, X-02) -- created after `publish`, invokes create-github-release.sh
# --------------------------------------------------------------------------------------


def test_github_release_job_needs_publish_and_declares_contents_write() -> None:
    """X-02: `github-release` needs the gate (for `git-tag`), `publish` and the attested wheel.

    Needing `ps-cli-wheel` means a failed SBOM or attestation step stops the run before any
    GitHub Release exists.
    """
    job = _job(_GITHUB_RELEASE_JOB)

    assert _needs(job) == [_GATE_JOB, _PUBLISH_JOB, _PS_CLI_WHEEL_JOB]
    assert _mapping(job, "permissions") == {"contents": "write"}


def test_github_release_job_checks_out_full_history_for_the_note_baseline() -> None:
    """X-02: the checkout step with `fetch-depth: 0` -- `gh tt semver note` needs history."""
    checkouts = _steps_using(_job(_GITHUB_RELEASE_JOB), "actions/checkout")

    assert len(checkouts) == 1, f"expected exactly one checkout step, found {len(checkouts)}"
    assert _mapping(checkouts[0], "with").get("fetch-depth") == 0


def test_github_release_job_installs_pinned_gh_tt_with_the_workflow_token() -> None:
    """X-02/X-13: `gh extension install devx-cafe/gh-tt --pin dc445201`, workflow token only."""
    steps = _steps_running(_job(_GITHUB_RELEASE_JOB), _GH_TT_EXTENSION)

    assert len(steps) == 1, f"expected exactly one gh-tt install step, found {len(steps)}"
    tokens = _tokens(str(steps[0]["run"]))
    assert _GH_TT_EXTENSION in tokens
    assert "--pin" in tokens
    assert _GH_TT_PIN in tokens
    assert _mapping(steps[0], "env").get("GH_TOKEN") == "${{ secrets.GITHUB_TOKEN }}"


def test_github_release_step_invokes_the_script_with_the_workflow_token() -> None:
    """X-02/X-15: the script runs with the resolved git tag and the workflow token."""
    steps = _steps_running(_job(_GITHUB_RELEASE_JOB), _CREATE_GITHUB_RELEASE_SCRIPT)

    assert len(steps) == 1, f"expected exactly one step running the script, found {len(steps)}"
    tokens = _tokens(str(steps[0]["run"]))
    assert tokens == [_CREATE_GITHUB_RELEASE_SCRIPT, "$RELEASE_TAG"]

    env = _mapping(steps[0], "env")
    assert env.get("GH_TOKEN") == "${{ secrets.GITHUB_TOKEN }}"
    assert env.get("RELEASE_TAG") == f"${{{{ needs.{_GATE_JOB}.outputs.git-tag }}}}"


# --------------------------------------------------------------------------------------
# ps-cli wheel build + upload -- after create-github-release.sh
# --------------------------------------------------------------------------------------


def test_github_release_checkout_is_pinned_to_the_release_tag_commit() -> None:
    """The checkout is pinned to the release commit, like `publish`'s own pin.

    Without a `ref:`, a `workflow_dispatch` re-run could build the wheel from whatever
    `main` HEAD is at re-run time instead of the tagged release commit.
    """
    checkouts = _steps_using(_job(_GITHUB_RELEASE_JOB), "actions/checkout")

    assert len(checkouts) == 1, f"expected exactly one checkout step, found {len(checkouts)}"
    assert _mapping(checkouts[0], "with").get("ref") == (
        f"${{{{ needs.{_GATE_JOB}.outputs.git-tag }}}}"
    ), "the checkout must be pinned to the release tag commit, matching `publish`'s own pin"


def test_wheel_is_built_in_the_attesting_job_not_in_github_release() -> None:
    """`uv build --package ps-cli` runs in `ps-cli-wheel`, never after the release exists.

    Building in `github-release` would leave a half-made release when the SBOM or an
    attestation of the wheel fails. The release job only uploads finished files.
    """

    def _builds(job_name: str) -> list[dict[str, object]]:
        return [
            step
            for step in _steps(_job(job_name))
            if _tokens(str(step.get("run", ""))) == _UV_BUILD_STEP_TOKENS
        ]

    assert len(_builds(_PS_CLI_WHEEL_JOB)) == 1, (
        f"expected exactly one `uv build` step in `{_PS_CLI_WHEEL_JOB}`"
    )
    assert not _builds(_GITHUB_RELEASE_JOB), (
        f"`{_GITHUB_RELEASE_JOB}` must not build the wheel; it uploads the attested one"
    )
    assert _PS_CLI_WHEEL_JOB in _needs(_job(_GITHUB_RELEASE_JOB))


def test_github_release_job_uploads_wheel_and_sha256sums_with_the_release_token() -> None:
    """`gh release upload` ships the wheel + SHA256SUMS.

    Token vector, not substring match: the release tag, the wheel glob, and the checksum
    file must all be arguments of the same `gh release upload` invocation, authenticated
    only by the workflow's own `GITHUB_TOKEN`.
    """
    job = _job(_GITHUB_RELEASE_JOB)
    uploads = [
        step
        for step in _steps(job)
        if _tokens(str(step.get("run", "")))[:3] == ["gh", "release", "upload"]
    ]
    assert len(uploads) == 1, f"expected exactly one `gh release upload` step, found {len(uploads)}"

    tokens = _tokens(str(uploads[0]["run"]))
    assert _RELEASE_TAG_SHELL_VARIABLE in tokens, (
        f"upload step must reference $RELEASE_TAG: {tokens}"
    )
    assert _WHEEL_GLOB_TOKEN in tokens, f"upload step must upload the wheel glob: {tokens}"
    assert _SHA256SUMS_FILENAME in tokens, f"upload step must upload SHA256SUMS: {tokens}"

    env = _mapping(uploads[0], "env") or _mapping(job, "env")
    assert env.get("GH_TOKEN") == "${{ secrets.GITHUB_TOKEN }}", (
        "`gh release upload` must authenticate with the workflow's own GITHUB_TOKEN"
    )
    referenced = set(_SECRET_REFERENCE.findall(yaml.safe_dump(uploads[0])))
    assert referenced == {"GITHUB_TOKEN"}, f"secrets referenced by the upload step: {referenced}"


def test_github_release_job_permissions_stay_contents_write_only() -> None:
    """Adding the build/upload steps must not widen the job's token scope."""
    assert _mapping(_job(_GITHUB_RELEASE_JOB), "permissions") == {"contents": "write"}


def test_uv_build_produces_the_wheel_naming_pattern_and_matching_metadata_version(
    tmp_path: Path,
) -> None:
    """A real local `uv build` rehearsal proves the artifact shape the CI step relies on.

    Not a YAML assertion -- this runs the exact command the new CI step runs and inspects
    the real wheel it produces, so the naming pattern and METADATA `Version` the later
    `install.sh` work depends on are proven against real bytes, not assumed from the issue text.
    """
    uv = shutil.which("uv")
    assert uv is not None, "uv must be on PATH to rehearse the release build"

    result = subprocess.run(  # noqa: S603 - `uv` is a shutil.which-resolved absolute path; args are literals
        [uv, "build", "--package", "ps-cli", "--out-dir", str(tmp_path)],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=_UV_BUILD_TIMEOUT_SECONDS,
        check=False,
    )
    assert result.returncode == 0, f"uv build failed: {result.stdout}{result.stderr}"

    wheels = [path for path in tmp_path.iterdir() if _WHEEL_NAME_PATTERN.match(path.name)]
    assert len(wheels) == 1, (
        f"expected exactly one wheel matching {_WHEEL_NAME_PATTERN.pattern!r}, "
        f"found {[path.name for path in tmp_path.iterdir()]}"
    )

    pyproject = tomllib.loads(_PS_CLI_PYPROJECT_PATH.read_text(encoding="utf-8"))
    expected_version = pyproject["project"]["version"]

    with zipfile.ZipFile(wheels[0]) as archive:
        metadata_name = next(
            name for name in archive.namelist() if name.endswith(".dist-info/METADATA")
        )
        metadata = archive.read(metadata_name).decode("utf-8")

    version_lines = [line for line in metadata.splitlines() if line.startswith("Version:")]
    assert version_lines == [f"Version: {expected_version}"], (
        f"wheel METADATA Version must equal pyproject.toml's version ({expected_version}): "
        f"{version_lines}"
    )


# --------------------------------------------------------------------------------------
# Credentials and the smoke gate's subject
# --------------------------------------------------------------------------------------


def test_only_secret_referenced_by_the_publishing_job_is_github_token() -> None:
    """No long-lived PAT anywhere in the job that writes to GHCR."""
    publish = yaml.safe_dump(_job(_PUBLISH_JOB))
    referenced = set(_SECRET_REFERENCE.findall(publish))

    assert referenced == {"GITHUB_TOKEN"}, f"secrets referenced by `{_PUBLISH_JOB}`: {referenced}"


def test_ghcr_login_uses_the_workflow_token() -> None:
    """The GHCR login is the scoped `GITHUB_TOKEN`, against `ghcr.io`."""
    logins = _steps_using(_job(_PUBLISH_JOB), "docker/login-action")
    assert len(logins) == 1, f"expected exactly one GHCR login step, found {len(logins)}"

    credentials = _mapping(logins[0], "with")
    assert credentials.get("registry") == "ghcr.io"
    assert credentials.get("password") == "${{ secrets.GITHUB_TOKEN }}"
    assert credentials.get("username") == "${{ github.actor }}"


def test_smoke_test_step_runs_the_container_image_module_against_the_built_tag() -> None:
    """The smoke test runs against the tag the build step just produced.

    This is the first link of the identity chain; the remaining links —
    export, upload, download, push — are asserted by the four tests in the section below.
    """
    build = _job(_BUILD_JOB)
    smoke = [
        step for step in _steps(build) if "test_container_image.py" in str(step.get("run", ""))
    ]
    assert len(smoke) == 1, f"expected exactly one smoke-test step, found {len(smoke)}"

    assert _tokens(str(smoke[0]["run"])) == [
        "uv",
        "run",
        "pytest",
        "ps-service/tests/test_container_image.py",
        "ps-service/tests/test_postgres_major_upgrade_image.py",
        "ps-service/tests/test_falkordb_valkey_upgrade_image.py",
        "-m",
        "container_image",
        "-q",
        "-n0",  # addopts enables xdist; the smoke step starts containers, stay serial
    ]
    assert _mapping(smoke[0], "env").get("PS_CONTAINER_IMAGE_REF") == _SMOKE_TAG_EXPRESSION, (
        "the smoke test must target the tag the build step produced"
    )


# --------------------------------------------------------------------------------------
# The image-identity chain: the thing we tested is the thing we ship.
#
# `_SMOKE_TAG_EXPRESSION` is the one image identity. The build step produces it, the smoke
# step tests it, and the four tests below pin every remaining hop by which those exact bytes
# reach GHCR: exported to a tarball, uploaded as the per-arch artifact, downloaded by
# `publish`, loaded and pushed **without a second build**. Each hop is asserted separately so
# a break names the hop that broke. Without them the claim would be a docstring only: a
# publish job that rebuilt the image, or dropped the export entirely, would still ship.
# --------------------------------------------------------------------------------------


def test_build_job_exports_the_smoke_tested_image_to_a_tarball() -> None:
    """The bytes that passed the smoke test are captured, not re-derived later.

    `docker image save` must name the *same* tag the build step produced and the smoke step
    tested, so the fully-expanded vector is compared against `_SMOKE_TAG_EXPRESSION` itself.
    """
    build = _job(_BUILD_JOB)
    exports = _steps_running(build, "save")
    assert len(exports) == 1, f"expected exactly one image export, found {len(exports)}"

    assert _effective_tokens(build, exports[0]) == [
        "docker",
        "image",
        "save",
        _SMOKE_TAG_EXPRESSION,
        "-o",
        _EXPORTED_TARBALL,
    ], "the export must save the smoke-tested tag itself to the tarball `publish` downloads"


def test_build_job_uploads_the_exported_tarball_as_the_per_arch_artifact() -> None:
    """The exported tarball is the artifact `publish` later downloads by name.

    Dropping this step (or renaming the artifact) severs the chain: `publish` would have no
    smoke-tested bytes to load, and only a rebuild could still produce something to push.
    """
    uploads = _steps_using(_job(_BUILD_JOB), "actions/upload-artifact")
    assert len(uploads) == 1, f"expected exactly one artifact upload, found {len(uploads)}"

    options = _mapping(uploads[0], "with")
    assert (options.get("name"), options.get("path")) == (
        _IMAGE_ARTIFACT_EXPRESSION,
        _EXPORTED_TARBALL,
    ), f"the upload must carry {_EXPORTED_TARBALL} as {_IMAGE_ARTIFACT_EXPRESSION}: {options}"


def test_publish_job_downloads_both_uploaded_image_artifacts() -> None:
    """`publish` starts from both legs' smoke-tested tarballs."""
    downloads = _steps_using(_job(_PUBLISH_JOB), "actions/download-artifact")

    assert [
        (_mapping(step, "with").get("name"), _mapping(step, "with").get("path"))
        for step in downloads
    ] == [
        ("image-amd64", _DOWNLOAD_DIR),
        ("image-arm64", _DOWNLOAD_DIR),
    ], "`publish` must download exactly the two per-arch image artifacts the build job uploaded"


def test_publish_job_pushes_the_image_it_loaded_from_the_smoke_tested_tarball() -> None:
    """What is pushed is what was smoke-tested, byte for byte.

    A contiguous token subsequence pins the load-tag-push hop: load the downloaded
    tarball, tag **that loaded image** — `ps-service:smoke-$arch`, the tag the smoke
    test ran against — as the per-arch build tag, and push that. Tagging any other
    local reference (a base image, a freshly built one) or sourcing the tarball from
    anywhere else breaks this subsequence.

    Deliberately a subsequence match, not a full-body equality: the two arches are
    pushed one after another, each under a bounded retry loop, so the
    surrounding control flow (a helper function plus a retry loop) differs from a
    plain serial loop. The provenance chain this test protects is unaffected by
    that — each arch still loads, tags and pushes only its own tarball.
    """
    publish = _job(_PUBLISH_JOB)
    pushes = [
        step
        for step in _steps_running(publish, "push")
        if "docker" in _tokens(str(step.get("run", "")))
    ]
    assert len(pushes) == 1, f"expected exactly one image-push step, found {len(pushes)}"

    expected_hop = [
        "docker",
        "image",
        "load",
        "-i",
        _LOADED_TARBALL,
        "docker",
        "image",
        "tag",
        _SMOKE_TAG_IN_SHELL,
        _BUILD_TAG_IN_SHELL,
        "docker",
        "image",
        "push",
        _BUILD_TAG_IN_SHELL,
    ]
    tokens = _effective_tokens(publish, pushes[0])
    hop_positions = [
        index
        for index in range(len(tokens) - len(expected_hop) + 1)
        if tokens[index : index + len(expected_hop)] == expected_hop
    ]
    assert len(hop_positions) == 1, (
        "expected the load-tag-push hop to appear exactly once (defined once, applied to "
        f"both arches by substitution), found {len(hop_positions)} occurrences in {tokens}"
    )

    assert any(token.startswith("amd64") for token in tokens) and any(
        token.startswith("arm64") for token in tokens
    ), f"both matrix arches must actually drive the load-tag-push hop, got tokens {tokens}"


def test_publish_job_pushes_arches_sequentially_with_bounded_retry() -> None:
    """Per-arch pushes must not race on GHCR (`unknown blob`); push serially, retried.

    No backgrounding (`&`) and no `wait`, so the pushes cannot overlap.
    A bounded retry loop whose exhaustion still fails the step.
    """
    publish = _job(_PUBLISH_JOB)
    push_step = next(
        step
        for step in _steps_running(publish, "push")
        if "docker" in _tokens(str(step.get("run", "")))
    )
    body = str(push_step.get("run", ""))
    tokens = _tokens(body)

    assert "wait" not in tokens, "per-arch pushes must not be awaited as background jobs"
    assert not any(token.endswith("&") for token in tokens), (
        "per-arch pushes must not be backgrounded"
    )
    assert "attempt" in tokens and "3" in tokens, "the push must be retried up to 3 times"
    assert "exit" in tokens, "exhausting the retries must still fail the step"


_CHART_PUSH_STEP = "Push the chart to GHCR as an OCI artifact"
_CHART_PUSH_WAITS = ["30", "60", "120", "180", "240"]

# A `helm` that fails its first `$FAKE_HELM_FAILURES` calls and then succeeds, logging each argv.
_FAKE_HELM = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$FAKE_LOG_DIR/helm.log"
calls=$(wc -l < "$FAKE_LOG_DIR/helm.log")
[ "$calls" -gt "$FAKE_HELM_FAILURES" ]
"""

# A `sleep` that records how long it was asked to wait and returns at once.
_FAKE_SLEEP = """#!/usr/bin/env bash
printf '%s\\n' "$1" >> "$FAKE_LOG_DIR/sleep.log"
"""


def _run_chart_push_step(
    tmp_path: Path, failures: int
) -> tuple[subprocess.CompletedProcess[str], list[str], list[str]]:
    """Run the chart-push step body under bash with fake `helm` and `sleep` first on PATH."""
    (step,) = [step for step in _steps(_job(_PUBLISH_JOB)) if step.get("name") == _CHART_PUSH_STEP]
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("helm", _FAKE_HELM), ("sleep", _FAKE_SLEEP)):
        (bin_dir / name).write_text(body, encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    bash = shutil.which("bash")
    assert bash is not None, "bash is a devcontainer and CI prerequisite"
    result = subprocess.run(  # noqa: S603 - bash is a which-resolved path; the body is the repo's own workflow
        [bash, "-e", "-c", str(step["run"])],
        env={
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "FAKE_LOG_DIR": str(tmp_path),
            "FAKE_HELM_FAILURES": str(failures),
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    helm_log = tmp_path / "helm.log"
    sleep_log = tmp_path / "sleep.log"
    helm_calls = helm_log.read_text(encoding="utf-8").splitlines() if helm_log.exists() else []
    sleeps = sleep_log.read_text(encoding="utf-8").splitlines() if sleep_log.exists() else []
    return result, helm_calls, sleeps


def test_chart_push_succeeds_after_failures_within_the_retry_limit(tmp_path: Path) -> None:
    """Two failed pushes then a good one: the step passes, warning once per failure."""
    result, helm_calls, sleeps = _run_chart_push_step(tmp_path, failures=2)

    assert result.returncode == 0, result.stdout + result.stderr
    assert len(helm_calls) == 3
    assert len(set(helm_calls)) == 1, "every attempt must push the same chart to the same place"
    assert (
        helm_calls[0].startswith("push ")
        and "oci://ghcr.io/mindovermachine-dev/charts" in helm_calls[0]
    )
    assert sleeps == _CHART_PUSH_WAITS[:2]
    assert result.stdout.count("::warning::chart push failed") == 2
    assert "attempt 1 of 6" in result.stdout and "attempt 2 of 6" in result.stdout


def test_chart_push_fails_the_step_when_every_attempt_fails(tmp_path: Path) -> None:
    """Six failed pushes: the step fails with an error, after waiting the full backoff."""
    result, helm_calls, sleeps = _run_chart_push_step(tmp_path, failures=99)

    assert result.returncode == 1
    assert len(helm_calls) == 6
    assert sleeps == _CHART_PUSH_WAITS
    assert "::error::chart push failed after 6 attempts" in result.stdout


def test_chart_push_does_not_retry_a_push_that_succeeds(tmp_path: Path) -> None:
    result, helm_calls, sleeps = _run_chart_push_step(tmp_path, failures=0)

    assert result.returncode == 0
    assert len(helm_calls) == 1
    assert sleeps == []


def _invokes_docker_build(body: str) -> bool:
    """Whether a `run:` body invokes `docker build` or `docker buildx build`.

    Matched as an adjacent token pair -- `build` immediately preceded by `docker` or
    `buildx` -- not a bare substring, so a command that merely takes the *word* "build" as
    an argument (`helm dependency build`, `uv build`) does not false-positive. Those fetch
    or package bytes that were never an image identity in the first place; only
    `docker build`/`docker buildx build` conjures a *second* image the smoke test never ran
    against, which is the one thing this test exists to catch.
    """
    tokens = _tokens(body)
    return any(
        tokens[index] == "build" and tokens[index - 1] in ("docker", "buildx")
        for index in range(1, len(tokens))
    )


def test_publish_job_never_rebuilds_the_image() -> None:
    """No second image identity is created in the job that holds the push token.

    A `docker build` — or a `build-push-action` — inside `publish` would ship bytes no smoke
    test ever ran against, however green both build legs were. `docker buildx imagetools`
    is not a build: it merges manifests that already exist in the registry. Nor is
    `helm dependency build`: it fetches Helm subchart archives from a chart repository
    (`charts/policy-system/Chart.yaml`'s `dependencies:`), never touching the container
    image at all -- it merely happens to share the English word "build" with the thing
    this test guards against.
    """
    publish = _job(_PUBLISH_JOB)

    assert not _steps_using(publish, "docker/build-push-action"), (
        f"`{_PUBLISH_JOB}` builds an image instead of shipping the smoke-tested one"
    )
    rebuilding = [body for body in _run_bodies(publish) if _invokes_docker_build(body)]
    assert not rebuilding, f"a `run:` body in `{_PUBLISH_JOB}` rebuilds the image: {rebuilding}"


# --------------------------------------------------------------------------------------
# Invariants over the whole release graph, and the README claim
# --------------------------------------------------------------------------------------


def test_no_job_runs_under_an_always_or_failure_condition() -> None:
    """Nothing routes around the gate.

    `if: always()` / `failure()` / `!cancelled()` on a job or a step would run it even
    after the gate or a smoke test failed, defeating the `needs:` graph.
    """
    jobs = _jobs()
    _require_release_graph(jobs)

    conditions = [
        (name, str(condition))
        for name, job in jobs.items()
        for condition in [job.get("if"), *[step.get("if") for step in _steps(job)]]
        if condition is not None
        and any(marker in str(condition) for marker in _ROUTE_AROUND_THE_GATE)
    ]

    assert not conditions, f"conditions that route around the gate: {conditions}"


def test_no_run_body_interpolates_a_github_expression() -> None:
    """`${{ }}` never reaches a shell body; values arrive through `env:`.

    Direct interpolation splices an attacker-controllable string into the script text
    before the shell parses it.
    """
    jobs = _jobs()
    _require_release_graph(jobs)

    interpolating = [
        (name, body)
        for name, job in jobs.items()
        for body in _run_bodies(job)
        if _GITHUB_EXPRESSION.search(body)
    ]

    assert not interpolating, f"`run:` bodies interpolating a GitHub expression: {interpolating}"


def test_readme_no_longer_claims_the_repo_has_no_dockerfile() -> None:
    """The README's "no Dockerfile" disclaimer is retired once the image is published."""
    readme = _README_PATH.read_text(encoding="utf-8")

    assert _NO_DOCKERFILE_CLAIM not in readme, f"README.md still claims {_NO_DOCKERFILE_CLAIM!r}"
