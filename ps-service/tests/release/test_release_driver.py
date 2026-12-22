"""End-to-end proof of `release.sh`'s no-release path and its fail-fast boundary .

`release.sh` takes the baseline from the highest bare-semver tag reachable from `HEAD`
(`lib/release-tags.sh`), classifies the commits since that baseline
(`git log -z ... | bump-from-commits.sh`), and on `bump=none` writes a summary and exits 0 --
no commit, no tag, no version files touched. A tag on history `HEAD` does not share never sets
the baseline, and a computed version that already exists as such a tag is skipped. No reachable
tag fails before any file write: `git status --porcelain` stays empty and `HEAD`/tags are
unchanged. On `bump!=none` the driver also syncs and verifies the
version-lockstep fields (`sync-version-files.sh` / `verify-version-files.sh`), then commits,
tags and atomically pushes the release (`publish-release.sh`). A push rejected because `main`
moved upstream exits the driver non-zero with no retry; the next run against the new `main` tip
recomputes and self-heals -- proven here end-to-end alongside `publish-release.sh`'s
own unit tests.
"""

from __future__ import annotations

import json
import tomllib
from typing import TYPE_CHECKING

import yaml

if TYPE_CHECKING:
    from conftest import ReleaseFixture

CHART_RELATIVE_PATH = "charts/policy-system/Chart.yaml"
PLUGIN_RELATIVE_PATH = "ps-skills/ps-plugin/.claude-plugin/plugin.json"


def test_docs_only_commits_produce_no_commit_no_tag_and_exit_zero(
    release_fixture: ReleaseFixture,
) -> None:
    release_fixture.commit("docs(readme): explain the release flow")
    release_fixture.commit("docs(contributing): add a releasing section")
    head_before = release_fixture.work.head()
    tags_before = release_fixture.work.tags()

    release_fixture.run_script("release.sh")

    assert release_fixture.work.head() == head_before, "the driver must not create a commit"
    assert release_fixture.work.tags() == tags_before, "the driver must not create a tag"
    assert release_fixture.read_gh_log() == [], "the baseline comes from git, not gh"
    summary = release_fixture.read_summary().lower()
    assert "no release" in summary


def test_no_reachable_tag_fails_before_any_file_write(
    release_fixture: ReleaseFixture,
) -> None:
    release_fixture.work.run("tag", "-d", "0.11.0")
    release_fixture.commit("fix: something")
    head_before = release_fixture.work.head()

    result = release_fixture.run_script("release.sh", log_git=True, expect=1)

    written = [line for line in release_fixture.read_git_log() if line.split()[0] != "tag"]
    assert written == [], f"only tag lookups may run before the baseline check, got {written}"
    porcelain = release_fixture.work.run("status", "--porcelain").stdout
    assert porcelain == "", f"working tree must stay clean, got:\n{porcelain}"
    assert release_fixture.work.head() == head_before
    assert release_fixture.work.tags() == []
    assert "no bare-semver release tag is reachable" in result.stderr
    assert "no_baseline" in release_fixture.read_summary()


def _tag_unrelated_history(release_fixture: ReleaseFixture, tag: str) -> None:
    """Tag `tag` on an orphan line of history carrying a breaking commit, then return to main."""
    work = release_fixture.work
    work.run("checkout", "-q", "--orphan", "rewritten-away")
    work.commit("chore: unrelated root")
    work.commit("feat(api)!: drop the old endpoint")
    work.run("tag", "-a", "-m", tag, tag)
    work.run("checkout", "-q", "-f", "main")


def test_a_higher_tag_on_unrelated_history_never_sets_the_baseline(
    release_fixture: ReleaseFixture,
) -> None:
    """A stray higher tag with a `!:` commit behind it must not turn a fix into a major."""
    _tag_unrelated_history(release_fixture, "0.20.0")
    release_fixture.commit("fix(api): handle the empty case - resolves #1")

    release_fixture.run_script("release.sh")

    assert "0.11.1" in release_fixture.work.tags()
    assert "refs/tags/0.11.1" in release_fixture.origin_refs()
    assert "Bump `patch` from `0.11.0` to `0.11.1`" in release_fixture.read_summary()


def test_a_computed_version_taken_by_a_stray_tag_is_skipped(
    release_fixture: ReleaseFixture,
) -> None:
    """The stray `0.11.1` is neither reused nor overwritten; the release becomes `0.11.2`."""
    _tag_unrelated_history(release_fixture, "0.11.1")
    stray_target = release_fixture.work.run("rev-list", "-n", "1", "0.11.1").stdout.strip()
    release_fixture.commit("fix(api): handle the empty case - resolves #1")

    release_fixture.run_script("release.sh")

    work = release_fixture.work
    assert work.run("rev-list", "-n", "1", "0.11.1").stdout.strip() == stray_target
    assert work.run("rev-list", "-n", "1", "0.11.2").stdout.strip() == work.head()
    version_file = (work.path / "ps-service" / "pyproject.toml").read_text(encoding="utf-8")
    assert tomllib.loads(version_file)["project"]["version"] == "0.11.2"
    assert "already exists elsewhere; releasing `0.11.2`" in release_fixture.read_summary()


def test_feat_commit_leaves_five_fields_synced_to_next_minor(
    release_fixture: ReleaseFixture,
) -> None:
    work_dir = release_fixture.work.path

    release_fixture.commit("feat(release): automate lockstep versioning - resolves #79")
    expected_release_version = "0.12.0"  # SEED_TAG 0.11.0 + minor bump (feat)

    release_fixture.run_script("release.sh")

    document = tomllib.loads((work_dir / "ps-service" / "pyproject.toml").read_text("utf-8"))
    assert document["project"]["version"] == expected_release_version
    document = tomllib.loads((work_dir / "ps-cli" / "pyproject.toml").read_text("utf-8"))
    assert document["project"]["version"] == expected_release_version

    chart = yaml.safe_load((work_dir / CHART_RELATIVE_PATH).read_text("utf-8"))
    assert chart["version"] == expected_release_version
    assert chart["appVersion"] == expected_release_version

    plugin = json.loads((work_dir / PLUGIN_RELATIVE_PATH).read_text("utf-8"))
    assert plugin["version"] == expected_release_version

    # release.sh now also commits, tags and pushes -- the release lands on origin.
    assert expected_release_version in release_fixture.work.tags()
    refs = release_fixture.origin_refs()
    assert refs["refs/heads/main"] == release_fixture.work.head()
    assert f"refs/tags/{expected_release_version}" in refs


def test_second_run_after_release_commit_creates_nothing(
    release_fixture: ReleaseFixture,
) -> None:
    """Once a release lands, the very next run finds nothing to release."""
    release_fixture.commit("feat(release): automate lockstep versioning - resolves #79")

    release_fixture.run_script("release.sh")

    head_after_release = release_fixture.work.head()
    tags_after_release = release_fixture.work.tags()
    assert "0.12.0" in tags_after_release

    release_fixture.run_script("release.sh")

    assert release_fixture.work.head() == head_after_release, "no new commit on the second run"
    assert release_fixture.work.tags() == tags_after_release, "no new tag on the second run"
    summary = release_fixture.read_summary().lower()
    assert "no release" in summary


def test_next_run_after_rejection_releases_successfully(
    release_fixture: ReleaseFixture,
) -> None:
    """A rejected push self-heals -- the next run, from a fresh checkout of the
    new `main` tip, recomputes and releases successfully.
    """
    release_fixture.commit("feat(release): automate lockstep versioning - resolves #79")

    racer = release_fixture.second_clone()
    racer.commit("fix: racer")
    racer.push()

    release_fixture.run_script("release.sh", expect=1)
    refs_after_rejection = release_fixture.origin_refs()
    assert "refs/tags/0.12.0" not in refs_after_rejection, "the rejected push must not land"

    next_run_checkout = release_fixture.second_clone()  # a fresh checkout of the new `main` tip

    release_fixture.run_script("release.sh", cwd=next_run_checkout.path)

    refs = release_fixture.origin_refs()
    assert "refs/tags/0.11.1" in refs, "self-heal: the next run releases from the new tip"
    assert refs["refs/heads/main"] == next_run_checkout.head()
