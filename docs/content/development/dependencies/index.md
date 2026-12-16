---
title: Update dependencies
description: Land a Dependabot pull request, update what Dependabot cannot see and pin a GitHub action.
---

Every week, Dependabot opens pull requests for uv, npm, Docker, Helm and GitHub Actions. Nothing merges without an approval.

## Land a Dependabot pull request

1. Review the pull request.
2. If it updates the Authentik chart, also update these files in the same pull request:
   - `charts/policy-system/values-prod.yaml`
   - `charts/policy-system/templates/_helpers.tpl`
   - `docs/architecture/customer-azure-deployment.md`
3. Approve the pull request.

The approval starts `pr-to-ready.yml`, which checks the title and squashes the pull request onto a `ready/*` branch. All checks then
run, and the change merges to `main`.

`pr-to-ready.yml` needs the `READY_PUSHER` secret. For runs that Dependabot starts, it must be set as a Dependabot secret.

| Title prefix | Used for | Release |
| --- | --- | --- |
| `fix(deps)` | Runtime Python dependencies, the Docker image, the Authentik chart | patch |
| `build(deps)` | Development Python dependencies, npm | none |
| `ci(deps)` | GitHub Actions | none |

Minor and patch updates are grouped. A major update always gets its own pull request.

## Update what Dependabot cannot see

| Dependency | Where to change it |
| --- | --- |
| uv | [All the places below](#update-uv) |
| katex and re2js | The `overrides` block in `package.json` |
| kubectl | `.github/workflows/backup-restore-e2e.yml` |
| Node version of the dev container | `.devcontainer/devcontainer.json` |
| FalkorDB | [Change the FalkorDB image](../falkordb-image/) |
| Minor version of Python | The tag of the base image in `Dockerfile` |

Do not edit the digest of the Python base image by hand. Dependabot updates it in a `fix(deps)` pull request.

### Update uv

Set the same version in all of these places:

- `Dockerfile`: the `COPY --from=ghcr.io/astral-sh/uv:` line and the comment above it
- `.github/actions/prep-runner/action.yml`
- `.github/workflows/backup-restore-e2e.yml`
- `.github/workflows/on_semver.yml`, in two steps
- `.devcontainer/devcontainer.json`
- `.insitu.yml`, in the check `verify-uv`

`test_dependabot_config.py` fails when they disagree, except for the one in `.insitu.yml`, which it does not read.

## Add a GitHub action

Every action from another repository is pinned to a full commit SHA, so that a moved tag cannot change what the release pipeline runs.

1. Find the commit of the version:

   ```bash
   gh api repos/<owner>/<repo>/commits/<tag> --jq .sha
   ```

2. Write the SHA, with the version in a comment after it:

   ```yaml
   - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
   ```

Keep the comment in the form `# vX.Y.Z`, because Dependabot reads it. Do not edit a pin by hand to upgrade: Dependabot proposes the SHA
and the comment together.

`test_workflow_action_pins.py` fails on a tag, a branch or a short SHA, and gives the file and line.

The installers in `.insitu.yml` read their scripts from a version tag, and install helm-unittest with an explicit `--version`.
