---
title: Back up
description: Save the data of Policy System and Authentik.
---

Make two backups, at the same time: one of PS Postgres and one of Authentik. Role grants in PS Postgres are
keyed by the Authentik username, so the two backups describe one state.

| Backup | Contains |
| --- | --- |
| [PS Postgres](#back-up-ps-postgres) | Everything that Policy System keeps, including the graph mutation log |
| [Authentik](#back-up-authentik) | Users, passkeys, the `ps-cli` OIDC application and the login flows |

The graphs in FalkorDB have no backup of their own. When PS Service starts after a restore, it rebuilds and
checks them from the graph mutation log.

## Before the first backup

A restore accepts only the passwords that were in use when the backup was made. Keep copies of the
credentials outside the cluster and outside the backup files.

| Secret | Key | Needed because |
| --- | --- | --- |
| `policy-system-ps-postgres-admin-credentials`, or `psPostgres.admin.existingSecret` | `POSTGRES_PASSWORD` | The password hashes in the PS Postgres backup match this password |
| `policy-system-ps-postgres-state-credentials`, or `psPostgres.state.existingSecret` | `PS_STATE_POSTGRES_PASSWORD` | As above |
| `policy-system-ps-postgres-signing-credentials`, or `psPostgres.signing.existingSecret` | `PS_PASSKEYSIGNING_POSTGRES_PASSWORD` | As above |
| `policy-system-authentik-credentials`, or the name in both `authentik.credentialsExistingSecret` and `authentik.authentik.existingSecret.secretName` | `AUTHENTIK_SECRET_KEY` | Authentik signs and protects stored values with this key |
| `policy-system-authentik-api-token`, or `psService.authentik.existingSecret` | `PS_AUTHENTIK_API_TOKEN` | PS Service uses this token for invitations. Authentik applies it only once, so a new token does not work after a restore. |

To keep the passwords of a running release, see
[Keep the PS Postgres passwords](../restore/#keep-the-ps-postgres-passwords).

In a test on kind, a passkey login still worked when Authentik ran with a different `AUTHENTIK_SECRET_KEY`.
Keep the key anyway, because the test did not use every value that Authentik protects with it. You do not need
the password of the Authentik database to read its backup.

## Back up PS Postgres

PS Service can keep running.

1. If you have a clone of the repository, save the number of rows of every table. You compare them after a restore.

   ```bash
   scripts/verify-backup-restore.sh counts
   ```

   The script refuses a context that is not `kind-*`, unless `--allow-context <ctx>` names it.
2. Make the backup:

   ```bash
   kubectl exec deploy/policy-system-ps-postgres -- pg_basebackup -U postgres_admin -D - -Ft -X fetch -c fast \
     > "ps-postgres-$(date -u +%Y%m%dT%H%M%SZ).tar"
   ```

3. Check that the exit code of `kubectl exec` is `0`.
4. Check that the file is not empty.
5. Check that `tar tf <file> > /dev/null` exits with `0`. This proves that the file is complete and readable.
6. If a check fails, delete the file and make the backup again.
7. [Store the file encrypted](#store-the-files).

The command runs `pg_basebackup` in the PS Postgres pod, as the admin role (`psPostgres.admin.user`, by default
`postgres_admin`). The local socket needs no password.

| Option | Effect |
| --- | --- |
| `-Ft -D -` | Writes one tar file of the data directory to standard output |
| `-X fetch` | Includes the write-ahead log, so the file is complete by itself |
| `-c fast` | Starts at once instead of at the next scheduled checkpoint |

### Use the script

With a clone of the repository, the script makes the backup, does the checks and prints the path of the file:

```bash
scripts/verify-backup-restore.sh backup [--out-dir DIR]
```

The script writes `ps-postgres-<UTC timestamp>.tar`. It refuses a context that is not `kind-*`, unless
`--allow-context <ctx>` names it.

It also logs the number of rows of every table in `ps_state` and `ps_signing`, before and after the backup. Keep
these counts to check a restore. Each `event=counts` entry has the form `<database>.<schema>.<table>`, for
example `ps_state.audit_log.audit_events=7`. `scripts/verify-backup-restore.sh counts` prints the same list.

## Back up Authentik

Authentik has its own Postgres, which the PS Postgres backup does not read. Authentik can keep running.

1. Make the backup:

   ```bash
   kubectl exec deploy/policy-system-authentik-postgres -- pg_dump -U authentik -d authentik -Fc \
     > "authentik-$(date -u +%Y%m%dT%H%M%SZ).dump"
   ```

2. Check that the exit code of `kubectl exec` is `0`.
3. Check that the file is not empty.
4. Check that `pg_restore -l` can read the file. Copy the file into the pod first, as shown. If you pipe it
   straight into `pg_restore -l`, `kubectl exec` hangs after the command has finished.

   ```bash
   kubectl exec -i deploy/policy-system-authentik-postgres -- sh -c \
     'cat > /tmp/check.dump && pg_restore -l /tmp/check.dump > /dev/null; rc=$?; rm -f /tmp/check.dump; exit $rc' \
     < authentik-<UTC timestamp>.dump
   ```

5. If a check fails, delete the file and make the backup again.
6. [Store the file encrypted](#store-the-files).

`pg_dump` takes a consistent snapshot of the database. `-Fc` writes one compressed file that `pg_restore` can
read. The file holds no database role or password.

## Store the files

Neither file is encrypted by Postgres or by the command.

| File | Sensitive content |
| --- | --- |
| PS Postgres | The password hashes of `postgres_admin`, `ps_state` and `ps_signing`, the audit trail, the enrolled signing passkeys and the graph mutation log |
| Authentik | Every user and their enrolled passkey credentials |

- Keep the files out of every repository.
- Store them encrypted, on an encrypted volume or bucket, or with a tool that encrypts archives.
- Give access only to the operators who may restore the instance.

## What PS Postgres holds

One server, `policy-system-ps-postgres`, has two databases. Each has its own role, which can connect only to
that database. The backup is physical, so it contains both databases, all roles and their password hashes.

| Database | Schema or table | Content |
| --- | --- | --- |
| `ps_state` | `access_role_assignments` | Role grants |
| `ps_state` | `runtime_config` | Settings that can change at runtime, including the override of the curated catalog source |
| `ps_state` | `ingestion_runs` | Status and result of each ingestion run that was submitted through MCP |
| `ps_state` | `graph_log` schema | The insert-only graph mutation log: `groups`, `entries`, `payloads`, `checkpoints`, `applied_markers` |
| `ps_state` | `audit_log` schema | `audit_events`, the permanent insert-only audit trail with its hash chain, and `audit_chain_head` |
| `ps_state` | `ps_schema_migrations` | Applied migrations, including those of `graph_gateway` and `audit_integrity` |
| `ps_signing` | `pending_approvals`, `signing_credentials` | Passkey signing data |
| `ps_signing` | `schema_migrations` | Applied migrations |

The provisioning Job creates the public tables of `ps_state`, executing as `ps_state`, so that role owns them. At
startup, PS Service applies only migrations that are newer than the image of the Job. The role
`ps_state_graph_owner`, which cannot log in, owns `graph_log` and `audit_log`. See
[What is protected](../upgrade-notes/#what-is-protected).

PS Service reads its connection settings from `PS_STATE_POSTGRES_*` and `PS_PASSKEYSIGNING_POSTGRES_*`, which
the chart sets.

### When `ps_state` is unreachable

PS Service does not start, and `/readyz` reports `not_ready`.

`GET /catalog`, restores of curated instruments and `get-catalog-source` return an error. They do not fall back
to the default catalog source. `set-catalog-source` and `reset-catalog-source` also need the database, even
under the local-test bypass.

### Change a password

The databases and roles are created only when the volume is empty. If you change a password in its Secret, also
change it in the database with `ALTER ROLE`.

### Volumes from before `ps_state`

A volume from a chart version before this layout has no `ps_state` database. Upgrade with a new, empty volume.
Nothing is migrated.
