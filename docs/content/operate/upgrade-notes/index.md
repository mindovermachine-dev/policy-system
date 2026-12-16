---
title: Upgrade notes
description: What an upgrade changes in an existing instance, and what to do before and after it.
---

These notes apply to the evaluator and to production. For the upgrade steps, see
[the evaluator](../evaluator/#update-to-the-latest-version) or
[production](../production/#update-to-the-latest-version).

| Note | Applies to |
| --- | --- |
| [Postgres 16 data](#postgres-16-data) | Instances whose data was created before version 12.1.13 |
| [Pending unmerge approvals](#pending-unmerge-approvals) | Upgrades from a release that registered the unmerge tool under a shorter name |
| [Public address](#public-address) | Instances whose release has no `psService.publicUrl` |
| [Owner links from before the upgrade](#owner-links-from-before-the-upgrade) | Upgrades to a release whose registration ends on `/enrolled` |
| [Authentik API token](#authentik-api-token) | Instances that were installed when the chart still had a fixed API token |
| [Client status endpoint](#client-status-endpoint) | Upgrades from a release whose PS Service served `/health` and `/ready` |
| [Graph mutation log](#graph-mutation-log) | Every upgrade, and new installations |

## Postgres 16 data

Version 12.1.13 changed PS Postgres and the Postgres of Authentik from `postgres:16-alpine` to
`postgres:19-alpine`. Postgres 19 cannot open a data directory that Postgres 16 created, and the chart has no
step that upgrades it. After such an upgrade, Postgres does not start, and PS Service and Authentik stop
working.

Until [issue #453](https://github.com/mindovermachine-dev/policy-system/issues/453) is resolved, keep
existing data on Postgres 16: set `psPostgres.image.tag` and `authentik.postgres.image.tag` to `16-alpine`.

If you already upgraded and Postgres does not start, set both tags to `16-alpine`.

## Pending unmerge approvals

Upgrade when no unmerge approval is pending. If there is one, wait 20 minutes after the last one was created:
15 minutes until it expires (`expires_at`), plus 5 minutes (`RECONCILE_GRACE`).

The tool `unmerge-entities` replaces a tool that earlier releases registered under a shorter name. The new
release does not know the shorter name, so:

- Signing an approval from the earlier release is refused. The approval expires 15 minutes after it was
  created. Nothing is migrated.
- An approval that was signed before the upgrade and has no recorded outcome never gets one.
  `check-cleanup-approval` does not find it.
- Audit rows from before the upgrade keep the earlier tool name, because the audit log is insert-only and
  hash-chained. [`verify-audit-log`](../audit-log/) still passes.

## Public address

PS Service requires its public address, in the Helm value `psService.publicUrl` (`PS_PUBLIC_URL`). Without it, the chart does not render,
unless `psService.localTestBypass.enabled` is `true`. Set it before you upgrade:

| Installed with | What to do |
| --- | --- |
| `scripts/deploy-ps-prod.sh` or `scripts/deploy-ps-eval.sh` | Run that script again before `scripts/ps-upgrade.sh`. It sets the value. In production, `scripts/ps-upgrade.sh` stops and names the value if it is missing. |
| Helm | Add `--set psService.publicUrl=https://<hostname>` to `helm upgrade`, or set it in your values file |

For an evaluator, the address is `https://<hostname>:30443`. For the format, see
[Public address](../../reference/helm-values/#public-address) in the values reference.

## Owner links from before the upgrade

A link for the owner's passkey that was issued before the upgrade still registers the passkey. It can end on an Authentik error page instead
of `/enrolled`.

1. Check the login with `ps-cli auth login`.
2. If it fails, run the deploy script with `--reset-owner-passkey` to get a new link. See
   [Replace the owner's passkeys](../access/#replace-the-owners-passkeys).

## Authentik API token

Earlier charts sent a fixed placeholder to Authentik as the API token (`ps-service-authentik-dev-token`), and no token in Authentik matched
it. The chart now generates a random token of 64 characters, and gives the same one to PS Service and Authentik.

- The value `psService.authentik.apiToken` is gone. If your values file still sets it, it has no effect.
- A Secret that still holds the placeholder gets a generated token at the upgrade.
- If Authentik had no API token from the chart yet, it creates one from the new value at its first start. Run the deploy script again. You do
  not have to do anything else.
- If the deploy script says that Authentik rejected the token, see
  [Authentik rejected the shared API token](../troubleshooting/#authentik-rejected-the-shared-api-token).

<!-- upgrade-note:probe-rename:start -->

## Client status endpoint

| Before | After |
| --- | --- |
| `/health` | `/livez`. The liveness body no longer carries `version`: it is `{"status": "alive"}`. |
| `/ready` | `/readyz`. The readiness body no longer carries the dependency detail: it is `{"status": "ready"}` or `{"status": "not_ready"}` for every caller. The probe ignores any `Authorization` header. |
| none | `GET /status`, the endpoint for clients. It answers `200` with `status` and `version`. A caller with a valid access token also gets `unhealthy_dependencies` and `gated_graphs`. See [Status and metrics](../../reference/status-and-metrics/). |

`/livez` and `/readyz` are no longer reachable through the Ingress. The Ingress of the chart routes `/status`
and none of the probe paths. The kubelet polls the probes on the port of the pod.

1. Upgrade the PS Service image, the chart and `ps-cli` together. Install the chart of this release with its
   own image.
2. Change your external monitors to read the `status` field of `/status`. Do not use the HTTP status, because
   `/status` answers `200` whenever PS Service serves.
3. If you read the dependency detail by hand, use
   `curl -s -H "Authorization: Bearer $ACCESS_TOKEN" https://<hostname>/status`.
4. If you run your own Ingress or proxy in front of PS Service, route `/status`. Do not route `/livez` or
   `/readyz`.

If the parts do not match:

- An older chart probes paths that the new image does not serve, so its pods fail their probes and never
  become ready.
- An older `ps-cli` asks for the old paths, so `get health`, `--version` and the check before
  `ingest document` fail.

<!-- upgrade-note:probe-rename:end -->

## Graph mutation log

Every upgrade and every new installation runs a provisioning Job, `ps-state-provision`. It prepares PS
Postgres for the graph mutation log and the protected audit trail. Existing `ps_state` tables and their rows
are not changed, except that `audit_events` moves to the `audit_log` schema.

Take a [backup](../backup/) before you upgrade, because [going back](#rollback) needs one.

### What the Job does

`helm upgrade` creates the Job `<release>-ps-state-provision-r<revision>`. It runs
`python -m ps_service.graph_gateway.provision` from the PS Service image, with the admin credential. Only the
Job and the Postgres pod use that credential (the Secret of `psPostgres.admin`). The PS Service pod never does.

The Job is needed because the init script of Postgres runs only on an empty `PGDATA`, so it cannot change an
existing cluster. In order, the Job:

1. Applies the pending ordinary `ps_state` migrations (audit, authorization, runtime config and ingestion
   runs), executing as `ps_state` through `SET ROLE`. `ps_state` therefore owns every public table.
2. Creates the owner role, if it does not exist, and the `graph_log` schema with its tables, ownership and
   grants.
3. Applies `0002_group_swap_set.sql`. This adds the nullable column `swap_set_id` and a partial index to
   `graph_log.groups`, which link the groups of a restore that are swapped in together. After a rollback to
   the previous image, the column stays and does no harm.
4. Applies `0001_audit_log_insert_only_hash_chain.sql` (`audit_integrity`). In one transaction, this moves
   `audit_events` into the `audit_log` schema, adds the hash-chain columns, chains the existing rows in the
   order `occurred_at, id`, installs the insert-only triggers and the integrity functions, and sets the
   final privileges. If a statement fails, nothing of it takes effect.

`graph_gateway` runs before `audit_integrity` because it creates a foreign key from `graph_log.groups` to
`audit_events` under its old name. The reference follows the table when it moves.

The Job does not wait for PS Service, and it also works on an empty database. Running it again applies
nothing. The new PS Service pod refuses to start until the Job has recorded its migrations.

:::note[Audit reads and writes wait during step 4]
The migration holds an `ACCESS EXCLUSIVE` lock on `audit_events` until it commits. In a test, 100,000 rows
took about 5 seconds, and a longer history takes proportionally longer. If the migration cannot get the lock
within 30 seconds, it fails with a named error and leaves the table where it was. The Job then retries.
:::

### Limits of the Job

If you run an upgrade by hand, pass `--wait --wait-for-jobs`. `scripts/ps-upgrade.sh` and
`scripts/deploy-ps-prod.sh` do this. The upgrade then fails with a Helm error that names the Job when the Job
has used all its retries.

| Setting | Default | Effect |
| --- | --- | --- |
| `psPostgres.provisioning.backoffLimit` | `3` | Retries of the Job |
| `psPostgres.provisioning.connectTimeoutSeconds` | `120` | How long one attempt waits while Postgres starts |
| `psPostgres.provisioning.activeDeadlineSeconds` | `900` | Limit for the whole Job. The chart does not render when `(backoffLimit + 1) * connectTimeoutSeconds` is larger. |
| `PS_STATE_PROVISION_LOCK_TIMEOUT_SECONDS` | `60` | How long the Job waits for the migration lock |

### Check that the Job ran

```bash
kubectl get job -l app.kubernetes.io/component=ps-state-provision
kubectl logs job/<job-name>     # the name printed above
POD=$(kubectl get pod -l app.kubernetes.io/component=ps-postgres -o jsonpath='{.items[0].metadata.name}')
STATE_PW=$(kubectl get secret policy-system-ps-postgres-state-credentials \
  -o jsonpath='{.data.PS_STATE_POSTGRES_PASSWORD}' | base64 -d)
kubectl exec "$POD" -- env PGPASSWORD="$STATE_PW" psql -h 127.0.0.1 -U ps_state -d ps_state \
  -c "SELECT tablename, tableowner FROM pg_tables WHERE schemaname = 'graph_log';"
```

Every table must be owned by `ps_state_graph_owner`, not by `ps_state`.

### If the Job fails

A failed migration gives a non-zero exit code and names the component and file, but never SQL, a host or a
password. It creates no `graph_log` object. Migrations that were already applied stay, and the next run
continues from there.

| Message or symptom | Cause | What to do |
| --- | --- | --- |
| `admin connection cannot SET ROLE ps_state` | The admin credential is not allowed to use `SET ROLE` to `ps_state`. The bootstrap superuser of the chart is. | Use an admin role that is allowed to. |
| `could not acquire the migration lock` | The Job or a starting PS Service did not get the Postgres advisory lock within 60 s. A migration is still running, or a stuck session holds the lock. | Find the lock in `pg_locks` and its holder in `pg_stat_activity`. End a stuck session, then restart PS Service. The Job retries by itself. |
| PS Service exits at startup, `/readyz` reports `not_ready`, and the log says `privileged migration graph_gateway/0001_graph_mutation_log.sql is not in place (<reason>)` | The Job failed, or `psPostgres.provisioning.enabled` is `false`. PS Service never creates these tables itself. | [Run the step by hand](#run-the-step-by-hand). |

### Run the step by hand

Run this from a checkout, or from any environment that has the PS Service package:

```bash
kubectl port-forward svc/policy-system-ps-postgres 5432:5432 &
ADMIN_PW=$(kubectl get secret policy-system-ps-postgres-admin-credentials \
  -o jsonpath='{.data.POSTGRES_PASSWORD}' | base64 -d)
PS_STATE_POSTGRES_HOST=127.0.0.1 PS_STATE_POSTGRES_PORT=5432 \
  PS_STATE_POSTGRES_DATABASE=ps_state PS_STATE_POSTGRES_USER=ps_state \
  PS_STATE_ADMIN_POSTGRES_USER=postgres_admin PS_STATE_ADMIN_POSTGRES_PASSWORD="$ADMIN_PW" \
  uv run python -m ps_service.graph_gateway.provision
```

If you set `psPostgres.admin.existingSecret`, use the `POSTGRES_PASSWORD` of that Secret. To use another owner
role, set `PS_STATE_GRAPH_OWNER_ROLE`.

The command uses a port-forward, because the NetworkPolicy lets only the pod of the provisioning Job reach
Postgres, and only while `psPostgres.provisioning.enabled` is `true`.

Developers who run `scripts/ps-service.sh start` against their own state Postgres must run this command once
with admin credentials. Until then, PS Service refuses to start.

### What is protected

`graph_log` is a schema in the `ps_state` database. A role that cannot log in owns it: `ps_state_graph_owner`,
or the name in `psPostgres.state.graphOwnerRole`. PS Service connects as `ps_state`, which is not a member of
the owner role.

| Table | Content | What `ps_state` can do |
| --- | --- | --- |
| `graph_log.groups`, `graph_log.entries`, `graph_log.payloads` | The insert-only mutation log | `SELECT`, `INSERT` |
| `graph_log.checkpoints` | Digests of the graphs | `SELECT`, `INSERT` |
| `graph_log.applied_markers` | How far each graph is applied. This is the only table that is updated. | `SELECT`, `INSERT`, `UPDATE` |
| `audit_log.audit_events` | The audit trail | `SELECT`, `INSERT` |

PS Service therefore cannot change, empty or drop the log or the audit trail. An attempt fails with a
permission error.

These limits remain:

- The `ps_state` role still owns the `ps_state` database and the `public` schema. It can `DROP DATABASE` from
  another connection, or drop `public` objects. Do not describe the log as undroppable.
- The audit trail is tamper-evident, not tamper-proof. See
  [what the check proves](../audit-log/#what-the-check-proves).

### Rollback

Do not go back to an image from before the audit log move. That image reads and writes `public.audit_events`.
After the Job has run, every audit read and write from it fails with `relation "audit_events" does not exist`,
and so does every action that records an audit row. This also applies to an old pod during a rolling update.

Install a newer version instead. If you must return to the earlier image, [restore](../restore/) the
backup from before the upgrade.

There is no compatibility view and no `search_path` setting for the old name. Both would let the application
role resolve that name, which would weaken the protection.

### Later audit migrations

An ordinary audit migration that is added later must name the table as `audit_log.audit_events`. The name
without the schema no longer finds it.
