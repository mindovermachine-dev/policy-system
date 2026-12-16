---
title: Operate Policy System
description: Run, update, back up and repair an installed instance.
---

These pages are for administrators of an instance that is already installed. To install one, see
[Try Policy System](../get-started/evaluate/) or [Install Policy System](../install/).

| You want to | Go to |
| --- | --- |
| Update, reset or recreate an evaluator | [Operate the evaluator](./evaluator/) |
| Give an older evaluator the name `ps.test` | [Move an evaluator to ps.test](./evaluator-hostname/) |
| Update, stop or remove a production instance | [Operate production](./production/) |
| Check what an update changes before you install it | [Upgrade notes](./upgrade-notes/) |
| Invite a user, grant a role, replace the owner's passkeys or open the Authentik admin UI | [Manage access](./access/) |
| Save the data | [Back up](./backup/) |
| Put saved data back | [Restore](./restore/) |
| Repair a graph, or act on a drift alert | [Keep the graphs correct](./graphs/) |
| See who did what, and check that nobody changed the record | [Audit trail](./audit-log/) |
| Find the cause of an error | [Troubleshooting](./troubleshooting/) |

For endpoints, metrics and limits, see [Status and metrics](../reference/status-and-metrics/) and
[Service limits and timeouts](../reference/service-limits/).

## Where to run the commands

Run the `scripts/` commands from the folder of the
[deploy bundle](../get-started/evaluate/server/#2-download-the-deploy-bundle), or from the root of a
clone of the repository.

These two scripts are not in the bundle and need a clone:

| Script | Why |
| --- | --- |
| `scripts/verify-backup-restore.sh` | Its `counts` and `compare` steps import PS Service code |
| `scripts/ps-service.sh` | It is for developers only |

The `kubectl` and `helm` commands use the namespace of your current context. If you followed
[Install the server](../install/server/), the namespace is `policy-system`. Select it first:

```bash
kubectl config set-context --current --namespace policy-system
```
