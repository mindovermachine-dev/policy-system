---
title: Access roles
description: What each role allows, and who can grant it.
---

A user can have several roles. To grant and revoke them, see [Manage access](../../operate/access/#grant-or-revoke-a-role).

## What each role allows

| Role | Allows |
| --- | --- |
| `AuthenticatedUser` | Ask questions and run read-only queries, list the catalog, list near misses and keep them separate, write Policies and propose your own |
| `ComplianceOfficer` | Load regulations and internal documents, check for amendments, export, and clean up duplicates |
| `PolicyManager` | Approve and reject Policies that someone else owns |
| `SystemAdmin` | List access roles, invite users, read and check the audit trail, set the catalog source, and change the drafts of other users |
| `SystemOwner` | Everything that `SystemAdmin` allows |

Only `SystemOwner` includes another role. `SystemOwner` and `SystemAdmin` do not include `ComplianceOfficer` or `PolicyManager`.

## Tools and endpoints of each role

| Role | MCP tools | REST endpoints |
| --- | --- | --- |
| `ComplianceOfficer` | `ingest-regulation`, `start-ingestion`, `get-ingestion-status`, `check-regulations`, `restore-instrument`, `merge-near-misses`, `find-capability-merge-candidates`, `find-duplicate-obligations`, `list-capability-resolutions`, `merge-capabilities`, `merge-obligations`, `merge-roles`, `split-capability`, `release-capability-governance`, `unmerge-entities`, `check-cleanup-approval` | `POST /ingestions`, `POST /restorations`, `POST /restorations/from-catalog`, `POST /exports`, `POST /change-checks` |
| `PolicyManager` | `approve-policy`, `reject-policy` | none |
| `SystemAdmin` | `list-access-roles`, `grant-access-role`, `revoke-access-role`, `invite-user`, `list-audit-events`, `verify-audit-log`, `set-catalog-source`, `reset-catalog-source`, `get-catalog-source` | none |
| `SystemOwner` | The same as `SystemAdmin` | none |

## Who can grant and revoke a role

| Role | Who can grant it | Who can revoke it |
| --- | --- | --- |
| `AuthenticatedUser` | Nobody. Every signed-in user has it. | Nobody |
| `ComplianceOfficer` | `SystemOwner`, `SystemAdmin` | `SystemOwner`, `SystemAdmin` |
| `PolicyManager` | `SystemOwner`, `SystemAdmin` | `SystemOwner`, `SystemAdmin` |
| `SystemAdmin` | `SystemOwner` | `SystemOwner` |
| `SystemOwner` | `SystemOwner` | `SystemOwner`, `SystemAdmin` |

Two limits apply:

- You cannot change your own roles. A `SystemOwner` can, but cannot revoke their own `SystemOwner` role.
- The last `SystemOwner` cannot be revoked.

The first `SystemOwner` is the person whose identity is set in `psService.authzBootstrapOwner`. That person gets the role with the
first request that needs a role. Nobody else can claim it. See [SystemOwner bootstrap](../identity-provider/#systemowner-bootstrap).

Each change, and each attempt that was denied, is in the [audit trail](../../operate/audit-log/).
