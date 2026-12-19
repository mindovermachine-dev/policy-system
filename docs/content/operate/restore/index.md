---
title: Restore
description: Put a backup of PS Postgres or Authentik back into a running release.
---

A restore of PS Postgres overwrites all its data and empties FalkorDB. PS Service is stopped during the restore. When
it starts, it rebuilds and checks every graph from the restored
[graph mutation log](../graphs/#what-happens-at-startup). A graph that was never written to the log does not
come back.

Everything recorded after the backup is lost, including audit events, role grants, signing passkeys and graph
changes.

If you restore both PS Postgres and Authentik, use [this order](#restore-both).

## Before you start

1. Make sure that the current `kubectl` context is the right cluster.
2. Make sure that the release uses the [passwords of the backup](#keep-the-ps-postgres-passwords).
3. Use the chart version of the backup or a newer one. The provisioning Job applies the migrations that the newer
   version adds.
4. If the backup is from Postgres 16 and the release uses Postgres 19, the restored data is converted when PS Postgres starts. Check the
   free space in [Postgres 16 data](../upgrade-notes/#postgres-16-data). A backup from a newer major version than the release does not open.
5. If the file is encrypted, decrypt it. Delete the decrypted copy after the restore.

### Keep the PS Postgres passwords

The password hashes in the backup match the passwords at the time of the backup, so the restored server accepts
only those. Give the release three Secrets that you manage:

| Value | Key in the Secret |
| --- | --- |
| `psPostgres.admin.existingSecret` | `POSTGRES_PASSWORD` |
| `psPostgres.state.existingSecret` | `PS_STATE_POSTGRES_PASSWORD` |
| `psPostgres.signing.existingSecret` | `PS_PASSKEYSIGNING_POSTGRES_PASSWORD` |

Do not use the names `<release>-ps-postgres-{admin,state,signing}-credentials`. When `existingSecret` is set, the
chart does not create those Secrets and Helm removes them.

**On a new cluster**, create the Secrets first, and install with the three values.

**On a running release**, copy the current passwords under new names. Then stop PS Postgres and upgrade:

```bash
for role in admin state signing; do
  kubectl get secret "policy-system-ps-postgres-${role}-credentials" -o json \
    | jq --arg name "ps-${role}-retained" '{apiVersion, kind, type, metadata: {name: $name}, data}' \
    | kubectl apply -f -
done
kubectl scale deploy/policy-system-ps-service deploy/policy-system-ps-postgres --replicas=0
kubectl wait --for=delete pod -l app.kubernetes.io/component=ps-postgres --timeout=180s
helm upgrade policy-system <chart> --reset-then-reuse-values \
  --set psPostgres.admin.existingSecret=ps-admin-retained \
  --set psPostgres.state.existingSecret=ps-state-retained \
  --set psPostgres.signing.existingSecret=ps-signing-retained \
  --wait --wait-for-jobs
```

You must stop PS Postgres first. On a cluster whose volumes attach to one node, such as AKS, the new pod cannot
attach the disk while the old pod holds it (`Multi-Attach error`), and the rollout never finishes. The upgrade
starts PS Postgres again.

On a `kind-*` cluster, `scripts/verify-backup-restore.sh retain-secrets [--chart <reference>] [--chart-version
<version>]` does all of this. It does nothing if the release already uses three such Secrets.

These copies are in the cluster. Keep another copy outside it.

## Restore PS Postgres with the script

This needs a clone of the repository.

```bash
scripts/verify-backup-restore.sh restore --artifact ps-postgres-<UTC timestamp>.tar \
  [--chart <chart reference or path>] [--chart-version <version>]
```

Type `yes` when the script asks, or pass `--yes`.

The script refuses to start unless all of these are true:

- The context is `kind-*`, or `--allow-context <ctx>` names it.
- The three `existingSecret` values are set on the release, and the Secrets exist.
- The file is a readable tar file.

It then does the steps of [the restore by hand](#restore-ps-postgres-by-hand). It stops at the first failure and
leaves PS Service stopped.

`--chart` is the published chart by default, `oci://ghcr.io/mindovermachine-dev/charts/policy-system`. Use
`--chart-version` to keep the version that the release has.

The last line logs the number of rows of every table in `ps_state` and `ps_signing`
(`event=counts phase=restored`), in the form `<database>.<schema>.<table>`. Compare it with the counts of
[the backup](../backup/#use-the-script).

## Restore PS Postgres by hand

Steps 5, 6 and 8 use `scripts/verify-backup-restore.sh`, which needs a clone of the repository.

1. Stop PS Service, FalkorDB and PS Postgres, and wait until their pods are gone:

   ```bash
   kubectl scale deploy/policy-system-ps-service deploy/policy-system-falkordb \
     deploy/policy-system-ps-postgres --replicas=0
   for component in ps-service falkordb ps-postgres; do
     kubectl wait --for=delete pod -l app.kubernetes.io/component=$component --timeout=180s
   done
   ```

2. Replace the data directory and empty the volume of FalkorDB, with a helper pod that mounts both volumes. Use the
   image of the `ps-postgres` Deployment.

   ```bash
   kubectl apply -f - <<'EOF'
   apiVersion: v1
   kind: Pod
   metadata:
     name: policy-system-restore-helper
   spec:
     restartPolicy: Never
     containers:
       - name: helper
         image: postgres:19-alpine   # must be the image of the ps-postgres Deployment
         command: ["sleep", "3600"]
         securityContext:
           runAsUser: 0
         volumeMounts:
           - {name: pg, mountPath: /pg}
           - {name: fdb, mountPath: /fdb}
     volumes:
       - name: pg
         persistentVolumeClaim: {claimName: policy-system-ps-postgres-data}
       - name: fdb
         persistentVolumeClaim: {claimName: policy-system-falkordb-data}
   EOF
   kubectl wait --for=condition=Ready pod/policy-system-restore-helper --timeout=180s
   kubectl exec -i policy-system-restore-helper -- \
     sh -c 'set -e; rm -rf /pg/pgdata; mkdir -p /pg/pgdata; chmod 700 /pg/pgdata; tar -xf - -C /pg/pgdata; chown -R 70:70 /pg/pgdata' \
     < ps-postgres-<UTC timestamp>.tar
   kubectl exec policy-system-restore-helper -- sh -c "find /fdb -mindepth 1 -maxdepth 1 ! -name 'redis-data-*' -exec rm -rf {} +"
   kubectl delete pod policy-system-restore-helper --wait=true
   ```

   The helper runs as root. PS Postgres runs as the image's `postgres` user (uid 70) and does not take over
   files it does not own, so `chown` hands it the restored data directory.

   FalkorDB is emptied because PS Service does not repair a graph that is newer than the restored log. It would
   start, `/readyz` would answer `200`, and the extra data would stay in the graph. The `redis-data-*` directories stay
   (see [FalkorDB data from Redis](../upgrade-notes/#falkordb-data-from-redis)).
3. Start PS Postgres, then FalkorDB:

   ```bash
   kubectl scale deploy/policy-system-ps-postgres --replicas=1
   kubectl rollout status deploy/policy-system-ps-postgres --timeout=300s
   kubectl scale deploy/policy-system-falkordb --replicas=1
   kubectl rollout status deploy/policy-system-falkordb --timeout=300s
   ```

   The log of PS Postgres shows
   `PostgreSQL Database directory appears to contain a database; Skipping initialization`, then
   `completed backup recovery` and `database system is ready to accept connections`.
4. Run the provisioning Job with a Helm upgrade. Keep `--wait-for-jobs`, so that a failed Job makes the upgrade
   fail.

   ```bash
   helm upgrade policy-system <chart> --reset-then-reuse-values --wait --wait-for-jobs
   ```

   Every `helm upgrade` runs the Job, because its name contains the revision. PS Service stays stopped, because
   Helm does not change the replica count of a Deployment whose manifest did not change.
5. Check that the Job of the new revision is `Complete`, and that the last command prints `0`:

   ```bash
   REVISION=$(helm status policy-system -o json | jq -r .version)
   kubectl get job "policy-system-ps-state-provision-r${REVISION}"
   kubectl logs deploy/policy-system-ps-postgres | grep -c 'ps-postgres-init: created roles'   # 0
   ```

   Any other number means that the init script ran on an empty data directory, so the server does not use the
   restored data. `scripts/verify-backup-restore.sh verify-provision` does both checks.
6. Start PS Service and wait until it is ready:

   ```bash
   kubectl scale deploy/policy-system-ps-service --replicas=1
   scripts/verify-backup-restore.sh wait-ready
   ```

   While PS Service rebuilds the graphs, `/readyz` answers `503` and `/status` reports `"status": "not_ready"`. An
   authenticated call also shows `graph_replay` in `unhealthy_dependencies`.
7. Check that `/status` reports `"status": "ready"`, and that an authenticated call shows an empty `gated_graphs`.
   If a graph is listed there, [repair it](../graphs/#repair-a-gated-graph).
8. Compare the number of rows with the [counts from the backup](../backup/#back-up-ps-postgres). Every entry must be equal.

   ```bash
   scripts/verify-backup-restore.sh counts
   ```

9. [Check the audit log](../audit-log/#run-the-check).

### What `wait-ready` checks

`scripts/verify-backup-restore.sh wait-ready` reads `/status` in the pod, without a login. It waits for `200` and
`"status": "ready"`, and logs `gated_graphs=unchecked`.

To make it also require an empty `gated_graphs`, set `PS_READY_TOKEN` to a valid access token. This also applies to
the `restore` and `e2e` commands.

## If a credentials Secret is lost

Without the passwords of the backup, the provisioning Job cannot log in. It retries, and the Helm upgrade fails when
its timeout runs out. PS Service restarts repeatedly.

1. Create three Secrets with new passwords.
2. Give the roles the new passwords, and run the upgrade again:

   ```bash
   ADMIN_PW=$(kubectl get secret <admin secret> -o jsonpath='{.data.POSTGRES_PASSWORD}' | base64 -d)
   STATE_PW=$(kubectl get secret <state secret> -o jsonpath='{.data.PS_STATE_POSTGRES_PASSWORD}' | base64 -d)
   SIGNING_PW=$(kubectl get secret <signing secret> -o jsonpath='{.data.PS_PASSKEYSIGNING_POSTGRES_PASSWORD}' | base64 -d)
   kubectl exec -i deploy/policy-system-ps-postgres -- psql -U postgres_admin -d postgres \
     -v ON_ERROR_STOP=1 -v admin_pw="$ADMIN_PW" -v state_pw="$STATE_PW" -v signing_pw="$SIGNING_PW" <<'SQL'
   ALTER ROLE postgres_admin PASSWORD :'admin_pw';
   ALTER ROLE ps_state PASSWORD :'state_pw';
   ALTER ROLE ps_signing PASSWORD :'signing_pw';
   SQL
   helm upgrade policy-system <chart> --reset-then-reuse-values \
     --set psPostgres.admin.existingSecret=<admin secret> \
     --set psPostgres.state.existingSecret=<state secret> \
     --set psPostgres.signing.existingSecret=<signing secret> \
     --wait --wait-for-jobs
   ```

3. Delete the provisioning Job of the failed revision:

   ```bash
   kubectl delete job policy-system-ps-state-provision-r<N>
   ```

The admin role needs no password on the local socket. If you changed the role names, use the names in
`psPostgres.admin.user`, `psPostgres.state.user` and `psPostgres.signing.user`.

Pass the `--set` options again each time you retry. A failed upgrade leaves the release on its last deployed
revision, and `--reset-then-reuse-values` uses the values of that revision.

## Restore Authentik

This overwrites every user, passkey and login flow in Authentik. Users and passkeys that were added after the backup
are lost. Users that were deleted after the backup come back with working passkeys.

1. Stop the Authentik server and worker:

   ```bash
   kubectl scale deploy/policy-system-authentik-server deploy/policy-system-authentik-worker --replicas=0
   for component in server worker; do
     kubectl wait --for=delete pod -l app.kubernetes.io/name=authentik,app.kubernetes.io/component=$component --timeout=180s
   done
   ```

2. Replace the database. Check that `pg_restore` exits with `0`.

   ```bash
   kubectl exec deploy/policy-system-authentik-postgres -- psql -U authentik -d postgres \
     -v ON_ERROR_STOP=1 -c 'DROP DATABASE authentik WITH (FORCE)' -c 'CREATE DATABASE authentik OWNER authentik'
   kubectl exec -i deploy/policy-system-authentik-postgres -- \
     pg_restore -U authentik -d authentik --exit-on-error --no-owner < authentik-<UTC timestamp>.dump
   ```

3. Start Authentik and wait for it:

   ```bash
   kubectl scale deploy/policy-system-authentik-server deploy/policy-system-authentik-worker --replicas=1
   kubectl rollout status deploy/policy-system-authentik-server --timeout=300s
   kubectl rollout status deploy/policy-system-authentik-worker --timeout=300s
   ```

4. Delete again every user that was deleted after the backup, in the
   [Authentik admin UI](../access/#open-the-authentik-admin-ui).
5. Check that a user who was created after the backup is gone.
6. Log in with a passkey that was enrolled before the backup.

Role grants still apply to the restored users. PS Service identifies a user by the `sub` of the ID token, which for
the `ps-cli` application is the Authentik username (`sub_mode: user_username`). The `principal_subject` is therefore
the same as before.

## Restore both

1. Restore PS Postgres first. Do steps 1 to 5 of [the restore by hand](#restore-ps-postgres-by-hand), and leave PS
   Service stopped.
2. [Restore Authentik](#restore-authentik), and wait until its server is ready.
3. Start PS Service last, and continue from step 6 of the restore by hand. If it starts before Authentik is ready, it
   exits with `OIDC discovery failed` and restarts repeatedly.

### If the backups are from different points in time

| Difference | Consequence | What to do |
| --- | --- | --- |
| Authentik is older than PS Postgres | A username that was created after the Authentik backup is gone from Authentik but keeps its grants. A different person who is later invited under that username gets those grants. | Before you invite anyone, compare `list-access-roles` with the users in Authentik. Revoke the grants of usernames that do not exist. |
| Authentik is newer than PS Postgres | Some users have no grants, and a grant that was revoked after the PS Postgres backup comes back. | Check the grants. |

This risk exists because a grant is tied to the username and the issuer, and a username can be used again.
