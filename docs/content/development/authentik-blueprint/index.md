---
title: Check the Authentik blueprint
description: How CI tests the Authentik blueprint of the chart, and how to run the test yourself.
---

The check applies `charts/policy-system/files/authentik-blueprint.yaml` to the Authentik version that the chart uses. It finds
errors that Authentik would only write to its log. What the blueprint sets up is described in
[Identity provider](../../reference/identity-provider/#the-bundled-authentik).

## When it runs

| Run | Trigger |
| --- | --- |
| Workflow `authentik-blueprint` | Part of the ready flow, beside the other checks. The merge to `main` waits for it. It does not run on issue branches. |
| Workflow `authentik-blueprint-weekly` | Every Monday, and when started by hand. It always runs the check. |

In the ready flow, the check runs only when a path listed in `scripts/authentik-blueprint-triggers.txt` changed since the merge base
with `origin/main`. It also runs when that base cannot be found, or when there is nothing to compare.

Otherwise it logs `authentik-blueprint: skipped` with the reason and exits with 0. In GitHub, a skipped run shows as a passed status,
not as skipped, so read the log to see which it was.

The weekly run finds changes that the list does not cover. If it fails, GitHub shows a red scheduled run and notifies the owner of
the schedule. No issue is created.

## Run it yourself

You need Podman or Docker. The first run downloads an image of 1.4 GB.

```bash
uv run pytest -m authentik_blueprint -q -n0
```

To run the check as CI does, even if nothing changed, set `AUTHENTIK_BLUEPRINT_FORCE=1`:

```bash
AUTHENTIK_BLUEPRINT_FORCE=1 ./scripts/check-authentik-blueprint.sh
```

To apply a blueprint without pytest:

```bash
scripts/verify-authentik-blueprint.sh [--twice] [--upgrade-from REV] [BLUEPRINT]
```

| Option | Effect |
| --- | --- |
| `--twice` | Applies the blueprint a second time, and requires that nothing is added |
| `--upgrade-from REV` | First applies the blueprint of the Git revision `REV`, as an upgraded installation would have it |
| `BLUEPRINT` | The file to apply, by default the blueprint of the chart |

## What it checks

- The blueprint is valid and can be applied.
- The login flow skips the passkey check only when the user already logged in with a passkey.
- The registration and recovery flows end with a redirect to `/enrolled`.
- The custom CSS of the brand hides the cancel links.
- Every expression policy uses only names that this version of Authentik provides.
