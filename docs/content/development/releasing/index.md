---
title: Releases
description: How a version is chosen, what it changes and what to do when a release push is rejected.
---

Every push to `main` releases automatically, so nobody runs a release command. The `release` job in `.github/workflows/on_main.yml`
reads the commits since the last release tag, works out the next version, writes it to the files below, and commits, tags and pushes
the result as `github-actions[bot]`. It skips a push whose head commit starts with `chore(release):`, because that is its own commit.

## How the version is chosen

The header of each commit, `type(scope)!: description`, decides. When several commits landed, the highest change wins.

| Commit | Version change |
| --- | --- |
| Any type with `!`, or a `BREAKING CHANGE:` or `BREAKING-CHANGE:` footer | major |
| `feat` | minor |
| `fix`, `perf`, `refactor` | patch |
| `docs`, `chore`, `ci`, `test`, `style`, `build` | none |
| Any other header | none, with a warning in the job summary |

A `refactor` releases because a release is the only way to deploy and verify an internal change.

## Which files change

| File | Field |
| --- | --- |
| `ps-service/pyproject.toml` | `[project] version` |
| `ps-cli/pyproject.toml` | `[project] version` |
| `charts/policy-system/Chart.yaml` | `version` and `appVersion` |
| `ps-skills/ps-plugin/.claude-plugin/plugin.json` | `version` |
| `uv.lock` | Locked again to match |

The commit, the tag and the push succeed or fail together.

## If a release push is rejected

Do nothing. Another push to `main` came first, and that push runs the job again. It works out the version from the current tags and
releases normally.
