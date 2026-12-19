---
title: Upgrade notes
description: What an upgrade changes in an existing instance, and what to do before and after it.
---

These notes apply to the evaluator and to production. For the upgrade steps, see
[the evaluator](../evaluator/#update-to-the-latest-version) or
[production](../production/#update-to-the-latest-version).

| Note | Applies to |
| --- | --- |
| [Postgres 16 data](#postgres-16-data) | Instances whose data was created before version 12.1.13. Needs free disk space. |
| [FalkorDB data from Redis](#falkordb-data-from-redis) | Upgrades from version 12.2.5 or earlier. Needs free disk space. |
| [Pending unmerge approvals](#pending-unmerge-approvals) | Upgrades from a release that registered the unmerge tool under a shorter name |
| [Public address](#public-address) | Instances whose release has no `psService.publicUrl` |
| [Owner links from before the upgrade](#owner-links-from-before-the-upgrade) | Upgrades to a release whose registration ends on `/enrolled` |
| [Authentik API token](#authentik-api-token) | Instances that were installed when the chart still had a fixed API token |
| [Client status endpoint](#client-status-endpoint) | Upgrades from a release whose PS Service served `/health` and `/ready` |
| [Settings moved out of Secrets](#settings-moved-out-of-secrets) | Instances whose `existingSecret`s hold the Azure address, the Authentik database address, or that use per-component durable classes without `values-azure.yaml` |
| [Values profiles](#values-profiles) | Upgrades from 12.x that run `helm` by hand, with no `-f` file or with `-f values-prod.yaml` |
| [Graph mutation log](#graph-mutation-log) | Every upgrade, and new installations |
| [Containers without root](#containers-without-root) | Upgrades from 13.1.1 or earlier, and restores by hand |
| [Authentik without cluster rights](#authentik-without-cluster-rights) | Upgrades from 14.0.0 or earlier with Authentik on, and instances that use managed outposts |

## Postgres 16 data

The chart uses Postgres 19 for PS Postgres and for the Postgres of Authentik. Postgres 19 cannot open data that Postgres 16 created, so
the upgrade converts the data. You do not start this yourself: it runs before each Postgres server starts.

Versions 12.1.13 to 12.2.3 use Postgres 19 but do not convert the data. With Postgres 16 data, do not upgrade to one of them.
If you already did, see [Postgres does not start](#postgres-does-not-start-after-12113).

### What to do

1. Make a [backup](../backup/) of PS Postgres and of Authentik.
2. Check the free space. Each volume needs about twice the size of its data.

   ```bash
   for name in ps-postgres authentik-postgres; do
     kubectl exec deploy/policy-system-$name -- sh -c \
       'du -sh /var/lib/postgresql/data/pgdata; df -h /var/lib/postgresql/data'
   done
   ```

   An evaluator can be without `authentik-postgres`. Leave it out of the loop if it is not there.
3. If you set the image tags to `16-alpine`, set `psPostgres.image.tag` and `authentik.postgres.image.tag` to `19-alpine`. While they are
   `16-alpine`, the data stays on Postgres 16 and nothing is converted.
4. Upgrade as usual. PS Service and Authentik are unavailable while the data is converted.
5. Check that the last line of each log says `upgrade complete`:

   ```bash
   kubectl logs deploy/policy-system-ps-postgres -c postgres-upgrade-restore
   kubectl logs deploy/policy-system-authentik-postgres -c postgres-upgrade-restore
   ```

6. [Check the audit log](../audit-log/), and log in.

If `helm` stops waiting while the data is still being converted, the conversion continues. Wait until the Postgres pods are ready, then run the
upgrade again, so that the provisioning Job runs.

### What happens to the data

Two init containers do the work. `postgres-upgrade-dump` makes a dump with Postgres 16. `postgres-upgrade-restore` restores it into a new
directory with Postgres 19, and compares roles, databases, the number of rows in every table and the result of the audit log check.
Only if they are the same, the new directory replaces the old one.

The old data stays on the volume as `pgdata-16-<UTC time>`. Settings that you made with `ALTER SYSTEM` are not carried over.

When you no longer need the old data, delete it:

```bash
kubectl exec deploy/policy-system-ps-postgres -- sh -c 'rm -rf /var/lib/postgresql/data/pgdata-16-*'
kubectl exec deploy/policy-system-authentik-postgres -- sh -c 'rm -rf /var/lib/postgresql/data/pgdata-16-*'
```

### If the conversion fails

The Postgres pod does not become ready, and the old data is still in place. Read the reason in the logs of both init containers:

```bash
kubectl logs deploy/policy-system-ps-postgres -c postgres-upgrade-dump
kubectl logs deploy/policy-system-ps-postgres -c postgres-upgrade-restore
```

To get the instance running again, set both image tags to `16-alpine` and upgrade to the same chart version. If the volume is too small, make it
larger before you try again. The storage class must allow this (`allowVolumeExpansion`).

### Postgres does not start after 12.1.13

The data is unchanged. Upgrade to a version later than 12.2.3, which converts it. If you cannot upgrade yet, set both image tags to
`16-alpine`.

### Go back to Postgres 16

Everything that was written after the conversion is lost. Do these steps for PS Postgres, and again for Authentik with
`authentik-postgres` in place of `ps-postgres`.

1. Stop PS Service, FalkorDB and the server, and wait until their pods are gone:

   ```bash
   kubectl scale deploy/policy-system-ps-service deploy/policy-system-falkordb \
     deploy/policy-system-ps-postgres --replicas=0
   for component in ps-service falkordb ps-postgres; do
     kubectl wait --for=delete pod -l app.kubernetes.io/component=$component --timeout=180s
   done
   ```

   For Authentik, stop `policy-system-authentik-server`, `policy-system-authentik-worker` and `policy-system-authentik-postgres`, and
   wait for the component `authentik-postgres`.
2. Put the old directory back and empty the volume of FalkorDB, with a helper pod:

   ```bash
   kubectl apply -f - <<'YAML'
   apiVersion: v1
   kind: Pod
   metadata:
     name: policy-system-postgres-rollback
   spec:
     restartPolicy: Never
     containers:
       - name: helper
         image: postgres:16-alpine
         command: ["sleep", "3600"]
         volumeMounts:
           - {name: pg, mountPath: /pg}
           - {name: fdb, mountPath: /fdb}
     volumes:
       - name: pg
         persistentVolumeClaim: {claimName: policy-system-ps-postgres-data}
       - name: fdb
         persistentVolumeClaim: {claimName: policy-system-falkordb-data}
   YAML
   kubectl wait --for=condition=Ready pod/policy-system-postgres-rollback --timeout=180s
   kubectl exec policy-system-postgres-rollback -- sh -c \
     'set -e; cd /pg; old=$(ls -d pgdata-16-* | tail -n 1); test -s "$old/PG_VERSION"
      mv pgdata "pgdata-19-unused-$(date -u +%Y%m%dT%H%M%SZ)"; mv "$old" pgdata'
   kubectl exec policy-system-postgres-rollback -- sh -c "find /fdb -mindepth 1 -maxdepth 1 ! -name 'redis-data-*' -exec rm -rf {} +"
   kubectl delete pod policy-system-postgres-rollback --wait=true
   ```

   FalkorDB is emptied because its graphs can be newer than the old data. PS Service rebuilds them from the data when it starts.
   The `redis-data-*` directories stay (see [FalkorDB data from Redis](#falkordb-data-from-redis)).

   For Authentik, use the claim `policy-system-authentik-postgres-data`, leave out the `fdb` volume and its mount, and skip the
   command that empties FalkorDB.
3. Set the image tag of that server to `16-alpine` with a Helm upgrade. Helm can start the Deployments from step 1 again. This is
   safe now, because the old data is in place.
4. Start what you stopped in step 1 and is not running yet, with `--replicas=1`. Then
   [check the audit log](../audit-log/), and log in.

Each rollback keeps the Postgres 19 data as `pgdata-19-unused-<UTC time>`. Delete it when you no longer need it. To go back to an
earlier chart version as well, read [Rollback](#rollback) first.

## FalkorDB data from Redis

The chart uses FalkorDB 6.4.0, which runs Valkey in place of Redis. Valkey cannot load the save files of the FalkorDB images that
versions up to 12.2.5 use (`v4.22.1` and `6.0.3`). The upgrade does not convert them. PS Service rebuilds the graphs from the graph
mutation log in PS Postgres, which holds every graph change. You do not start this yourself.

Versions 12.1.12 to 12.1.14 use FalkorDB 6.2.1, which also runs Valkey, but they do not move the old files out of its way. If you
upgraded to one of them, see [FalkorDB does not start after 12.1.12](#falkordb-does-not-start-after-12112).

### Before you upgrade

1. Make a [backup](../backup/) of PS Postgres. The graphs are rebuilt from it.
2. Check the free space of the FalkorDB volume. It needs about three times the size of the data.

   ```bash
   kubectl exec deploy/policy-system-falkordb -- sh -c 'du -sh /var/lib/falkordb/data; df -h /var/lib/falkordb/data'
   ```

3. If you set `falkordb.image.tag`, remove the setting. With `6.0.3` or an earlier tag, FalkorDB keeps its data on Redis, but
   PS Service does not start: its init container `wait-for-falkordb` waits until FalkorDB runs Valkey.

### Upgrade

1. Upgrade as usual. PS Service is unavailable until it has rebuilt the graphs.
2. Check that FalkorDB moved the old files:

   ```bash
   kubectl logs deploy/policy-system-falkordb | grep falkordb-move-redis-data
   ```

   The output names the files and ends with `PS Service rebuilds the graphs from the mutation log`.
3. Check the PS Service log for the action `startup_replay`. The entries are in the log file of PS Service, not in `kubectl logs`:

   ```bash
   kubectl exec deploy/policy-system-ps-service -c ps-service -- grep startup_replay /var/log/ps-service/ps-service.jsonl
   ```

   The first entry has the outcome `server_unmarked`. Each graph then has the outcome `replayed`, and none has `gated`. See
   [What happens at startup](../graphs/#what-happens-at-startup).

If `helm` stops waiting while PS Service is still rebuilding the graphs, the rebuild continues. A graph ten times the size of CRA
took 45 seconds on a laptop.

### What happens to the data

Before the server starts, the FalkorDB container runs a script that looks for save files written by Redis 7.4 or later. If it finds
one, it moves everything in the data directory into a directory `redis-data-<UTC time>.rdb` on the same volume, and Valkey starts
empty. The script runs every time the container starts, so it also moves a file that the old server saves while it shuts down.
Nothing is deleted. On an image that runs Redis (`6.0.3` or earlier), the script moves nothing.

PS Service waits until FalkorDB answers as Valkey. It then finds that the server has no key `ps:graph-log:rebuilt`, so it deletes
every graph that is in the log, rebuilds it from the log and sets the key. It also rebuilds a graph that already holds nodes,
because an older PS Service pod can write into the new server before it stops. To keep that short, Kubernetes now stops the old
PS Service pod and the old FalkorDB pod when it creates their new pods, not after the new pods are ready. On every upgrade, PS
Service is therefore unavailable while its new pod starts.

The mutation log came with version 3.22.0. Graph content that was written before then and not changed since is not in the log, so
it is not rebuilt. It stays in the `redis-data-*.rdb` directory.

When you no longer need the old files, delete them:

```bash
kubectl exec deploy/policy-system-falkordb -- sh -c 'rm -rf /var/lib/falkordb/data/redis-data-*.rdb'
```

### FalkorDB does not start after 12.1.12

The FalkorDB log says `this image runs Valkey`, and names the file `dump.rdb`. The data is unchanged. Upgrade to a version later
than 12.2.5, as in [Upgrade](#upgrade). Until you can, set `falkordb.image.tag` to `6.0.3`.

### Go back to an earlier version

Go back to a version up to 12.2.5 on an empty FalkorDB volume. The old save files are older than the log, and PS Service does not
repair a graph that holds nodes. It rebuilds the empty graphs from the log when it starts.

If the earlier version uses Postgres 16, do [Go back to Postgres 16](#go-back-to-postgres-16) first. It also empties FalkorDB.

1. Stop PS Service and FalkorDB, and wait until their pods are gone:

   ```bash
   kubectl scale deploy/policy-system-ps-service deploy/policy-system-falkordb --replicas=0
   for component in ps-service falkordb; do
     kubectl wait --for=delete pod -l app.kubernetes.io/component=$component --timeout=180s
   done
   ```

2. Empty the FalkorDB volume with a helper pod. The `redis-data-*` directories stay.

   ```bash
   kubectl apply -f - <<'YAML'
   apiVersion: v1
   kind: Pod
   metadata:
     name: policy-system-falkordb-rollback
   spec:
     restartPolicy: Never
     containers:
       - name: helper
         image: falkordb/falkordb:6.4.0
         command: ["sleep", "3600"]
         volumeMounts:
           - {name: fdb, mountPath: /fdb}
     volumes:
       - name: fdb
         persistentVolumeClaim: {claimName: policy-system-falkordb-data}
   YAML
   kubectl wait --for=condition=Ready pod/policy-system-falkordb-rollback --timeout=180s
   kubectl exec policy-system-falkordb-rollback -- sh -c "find /fdb -mindepth 1 -maxdepth 1 ! -name 'redis-data-*' -exec rm -rf {} +"
   kubectl delete pod policy-system-falkordb-rollback --wait=true
   ```

3. Go back to the earlier version with `helm rollback`, or with `helm upgrade` and its chart version.
4. If PS Service or FalkorDB is not running yet, start it with `--replicas=1`.
5. Check the PS Service log for the action `startup_replay`. Each graph has the outcome `replayed`, and none has `gated`.

   ```bash
   kubectl exec deploy/policy-system-ps-service -c ps-service -- grep startup_replay /var/log/ps-service/ps-service.jsonl
   ```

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

## Settings moved out of Secrets

The chart's Secrets now hold credentials only. The settings that were in them are values or ConfigMaps.

### Azure OpenAI address

`AZURE_API_BASE` and `AZURE_API_VERSION` moved from the LLM Secret to `llm.azure.apiBase` and `llm.azure.apiVersion`. With
`llm.provider: azure`, the render fails and names `llm.azure.apiBase` when it is empty.

1. If your `llm.existingSecret` holds the address, set `llm.azure.apiBase` in your values file, and `llm.azure.apiVersion` if you
   use a version other than the default.
2. Run `helm upgrade`.
3. Remove the keys `AZURE_API_BASE` and `AZURE_API_VERSION` from that Secret.

### Authentik database settings

`AUTHENTIK_POSTGRESQL__HOST`, `AUTHENTIK_POSTGRESQL__PORT`, `AUTHENTIK_POSTGRESQL__USER` and `AUTHENTIK_POSTGRESQL__NAME` moved to
the ConfigMap `policy-system-authentik-settings`, which the chart renders. The Secret keeps only `AUTHENTIK_SECRET_KEY` and
`AUTHENTIK_POSTGRESQL__PASSWORD`.

- If your `authentik.credentialsExistingSecret` holds the four moved keys, you can remove them.
- If you override `authentik.global.envFrom`, keep its `configMapRef` entry for `policy-system-authentik-settings`. Helm replaces
  lists, so your list drops the entry otherwise.

### Evaluator: sync the LLM settings once

Run `scripts/sync-llm-secrets-to-kind.sh` once before you upgrade. It creates the ConfigMap `policy-system-llm-settings`.
`scripts/deploy-ps-eval.sh` stops and names that ConfigMap and the script when the ConfigMap is missing.

### Durable storage class

The Azure provisioner and parameters of the durable storage classes moved from `values.yaml` to `values-azure.yaml`. A custom value
set that enables a per-component durable class without `values-azure.yaml` now fails the render and names
`durableStorageClass.provisioner`. Add `values-azure.yaml` to your values, or set a provisioner or an existing class name.

For the values, see [Language model](../../reference/helm-values/#language-model) and [Durable storage](../../reference/helm-values/#durable-storage) in the values reference.

## Values profiles

`values.yaml` is now safe for production, and each profile has its own file:

| File | Profile |
| --- | --- |
| `values.yaml` | The production-safe base. An install with no `-f` file renders it. |
| `values-eval.yaml` | The evaluator on kind. It holds the settings that were the defaults of `values.yaml`. |
| `values-azure.yaml` | Production on Azure. It was named `values-prod.yaml`. |
| `values-non-azure.yaml` | Production on a cluster that is not Azure. It is unchanged. |

The base now sets `isProductionProfile: true`, renders no FalkorDB browser, and sets no `AUTHENTIK_LISTEN__TRUSTED_PROXY_CIDRS` for
Authentik. `values-eval.yaml` sets all three as the defaults did before.

`scripts/deploy-ps-eval.sh`, `scripts/deploy-ps-prod.sh` and `scripts/ps-upgrade.sh` pass the right file. If you use only these
scripts, you have nothing to do.

### What to do

If you run `helm install` or `helm upgrade` yourself, change the command before the upgrade:

1. If the release is an evaluator on kind, add `-f charts/policy-system/values-eval.yaml` before your own values files.
2. If the command has `-f values-prod.yaml`, replace it with `-f charts/policy-system/values-azure.yaml`.

An evaluator release that is upgraded without `values-eval.yaml` loses the FalkorDB browser and the trusted proxy addresses of
Authentik. It also refuses `psService.curatedSource.allowInsecureHttp=true`.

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

## Containers without root

From the release after 13.1.1, the chart runs every container it owns without root and with a read-only root
filesystem. See [Containers](../../reference/production-security/#containers) for the full list. You do not need to do
anything before or after the upgrade.

PS Postgres and the Postgres of Authentik run as uid 70. Before, their image started as root and switched to uid 70, which
already owns the data, so existing data is not changed. A new volume gets group 70, so uid 70 can create the data
directory on it.

FalkorDB runs as uid 999. Before, its image started as root and switched to uid 999, unless the volume held a file it did
not know, such as a `redis-data-*.rdb` directory. Then the server stayed root. The new init container `falkordb-data-owner`
gives every file on the volume to uid 999 at each start.

The FalkorDB image started its browser in every installation. Now it starts only with `falkordb.browser.enabled`, which
only the evaluator profile sets.

Going back to an earlier chart works without a change to the data. Its images start as root again and can read the files.

If you restore a backup of PS Postgres by hand, run the `chown -R 70:70 /pg/pgdata` of the
[restore steps](../restore/). Without it, the restored data directory belongs to root and PS Postgres cannot open it.

## Authentik without cluster rights

From the release after 14.0.0, the chart no longer gives Authentik a service account with rights in the cluster. Before, the
Authentik subchart created a service account, a Role and a ClusterRole that let Authentik create and delete Deployments,
Services, Ingresses and Secrets. Authentik needs these rights only for managed outposts, extra proxy pods that it deploys
itself. This chart uses only the outpost built into the Authentik server, so nothing needs them. The upgrade deletes the
service account and its roles. You do not need to do anything.

If you added managed outposts in Authentik yourself, set `authentik.serviceAccount.create: true` in your values before the
upgrade, or those outposts stop being updated.
