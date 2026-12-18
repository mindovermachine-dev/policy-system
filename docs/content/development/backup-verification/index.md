---
title: Verify backup and restore
description: How the backup verifier proves that a restore brings everything back, and how to run it.
---

`scripts/verify-backup-restore.sh e2e` fills a kind cluster with data, makes a
[backup](../../operate/backup/), deletes both volumes, [restores](../../operate/restore/) the backup, and compares the result with the
cluster before the backup.

:::danger[The verifier destroys data]
`e2e` destroys the volumes of the cluster it targets: PS Postgres and FalkorDB. Run it only on a cluster that you created for
it. The script accepts only `kind-*` contexts. Never pass `--allow-context` here, and give the cluster its own kubeconfig, so
that no other context can be reached.
:::

## What the verifier seeds

`scripts/verify-backup-restore.sh seed`, which is also the first step of `e2e`, gives every counted table at least one row. It
restores curated instruments through the restore path, grants roles through the access-role store, and writes one synthetic row
to each of these tables through the stores of the service:

| Table | Seeded row |
| --- | --- |
| `ps_state.public.runtime_config` | the `curated_source.base_url` override, set to the service's configured catalog URL (kept if an override already exists) |
| `ps_state.public.ingestion_runs` | one finished run with a fixed identifier |
| `ps_signing.public.pending_approvals` | one pending approval, added on every `seed` run |
| `ps_signing.public.signing_credentials` | one credential with fixed synthetic bytes |

Use a throwaway `kind-*` cluster. The values are synthetic, and the override of the curated source names a placeholder host, not
a real catalog.

After seeding, the script logs the counts (`event=counts phase=seeded`). If a table has no row, it names the table and exits with
1. `e2e` does the same check before the backup. The list `SEED_EMPTY_EXCEPTIONS` at the top of the script can name a table that
may be empty, with a reason. It has no entries.

## What the verifier compares

| Compared | Scope |
| --- | --- |
| The canonical graph digest | Every graph that has entries in `graph_log` |
| The number of rows | Every table that the Postgres catalog lists in `ps_state` and `ps_signing`, including `ps_state.public.ps_schema_migrations` and `ps_signing.public.schema_migrations`. A table that a migration adds is counted without a change to the script. |

| Result | Exit code | Log |
| --- | --- | --- |
| Every digest and count is equal | `0` | `event=e2e_verified` |
| Something differs | `1` | `event=e2e_failed`, and every difference |

A table that differs is logged as `Count differs for <database>.<schema>.<table>: before <n>, after <n>`. A table that exists on one
side only shows `absent` for the other. A graph that differs is named.

The list `VOLATILE_COUNT_TABLES` at the top of the script can name a table that is not compared, with a reason. Such a table is logged
as `event=counts_volatile_skipped table=<database>.<schema>.<table>`. The list has no entries.

The counts cover PS Postgres only. The database of Authentik is not covered by the script.

## The scheduled run

The workflow `.github/workflows/backup-restore-e2e.yml` runs `e2e` on a kind cluster that it creates and deletes.

| Subject | Value |
| --- | --- |
| Triggers | Every Monday at 03:17 UTC, and `workflow_dispatch` |
| Duration | A healthy run takes about 7 minutes. The job times out at 15 minutes. |
| Passes when | The log has an `event=e2e_verified` line with at least one graph |
| Effect of a failure | None. It is not a release gate, but you must investigate it. |
| After a failure | The artifact `e2e-diagnostics`, kept for 14 days, with `digests-before.json`, `digests-after.json`, the log of the verifier, one log for each pod, the pods and events, and the output of `helm status` and `helm get values` |
| Backup file | Never uploaded, because it holds password hashes. It stays on the runner. |

GitHub runs scheduled workflows only from the default branch, and disables them after 60 days without activity in the repository.

The job builds the `ps-service` image, pushes it to a registry in the runner, installs the chart from the checkout, waits until every
pod is Ready, keeps the generated Secrets and runs `e2e --yes`.

The release uses real authentication against a stub OIDC issuer, which is a static discovery document served from the built image. The
local-test bypass cannot be used, because PS Service refuses to start with it when it listens on an address other than loopback. The
stub validates no token. The verifier works in the pod and calls no endpoint that needs a login.

### Start the workflow by hand

Run the verification:

```bash
gh workflow run backup-restore-e2e.yml --ref main
```

To prove that the verification can find a failure, run the negative control. It does not restore the deleted volumes, so the run must
fail with `event=e2e_failed`. If it passes, the check cannot find a failure.

```bash
gh workflow run backup-restore-e2e.yml --ref main -f skip_restore=true
```

## Run it on your own computer

You need Docker, `kind`, `kubectl`, `helm` and `uv`.

1. Create the cluster with its own kubeconfig. Create a registry that the nodes and your computer both reach as
   `kind-registry:5000`. It must use port 5000, because the registry image uses 5001 for its debug endpoint.

   ```bash
   export KUBECONFIG="$(mktemp -d)/kubeconfig"
   kind create cluster --name backup-restore-e2e --wait 180s
   docker run -d --restart=always --name kind-registry --network kind \
     -p 127.0.0.1:5000:5000 registry:3.1.2
   for node in $(kind get nodes --name backup-restore-e2e); do
     docker exec "$node" mkdir -p /etc/containerd/certs.d/kind-registry:5000
     printf '[host."http://kind-registry:5000"]\n' |
       docker exec -i "$node" tee /etc/containerd/certs.d/kind-registry:5000/hosts.toml >/dev/null
   done
   echo "127.0.0.1 kind-registry" | sudo tee -a /etc/hosts
   ```

2. Build the image and push it. `kind load` is not sufficient, because the chart sets `imagePullPolicy: Always`. Docker accepts the push
   over plain HTTP, because `kind-registry` is a loopback address.

   ```bash
   docker build -t kind-registry:5000/ps-service:local .
   docker push kind-registry:5000/ps-service:local
   ```

3. Start the stub OIDC issuer. Create the ConfigMap `oidc-stub-files`, and the Deployment and Service `oidc-stub`, exactly as the step
   "Start a stub OIDC issuer" of the workflow does. Use the image `kind-registry:5000/ps-service:local`, and wait for the rollout.
4. Install the chart. The verifier expects the release `policy-system` in the namespace `default`.

   ```bash
   helm repo add authentik https://charts.goauthentik.io
   helm dependency build charts/policy-system
   helm install policy-system charts/policy-system \
     -f charts/policy-system/values-eval.yaml \
     --set psService.image.repository=kind-registry:5000/ps-service \
     --set psService.image.tag=local \
     --set psService.auth.issuer=http://oidc-stub.default.svc:8080 \
     --set psService.auth.audience=backup-restore-e2e \
     --set psService.authzBootstrapOwner.subject=backup-restore-e2e \
     --set psService.authzBootstrapOwner.issuer=http://oidc-stub.default.svc:8080 \
     --set psService.publicUrl=https://ps.invalid \
     --set authentik.enabled=false \
     --set llm.azure.apiKey=dummy-not-a-credential \
     --set llm.azure.apiBase=https://llm.invalid \
     --wait --wait-for-jobs --timeout 15m
   ```

5. Wait until the release is ready, keep the generated Secrets, and run the verifier. For the negative control, add `--skip-restore` to
   the last command.

   ```bash
   scripts/verify-backup-restore.sh wait-ready
   scripts/verify-backup-restore.sh retain-secrets --chart charts/policy-system
   scripts/verify-backup-restore.sh e2e --yes --chart charts/policy-system --out-dir ./e2e-out
   ```

6. Delete everything. `./e2e-out` holds the backup and the two digest files.

   ```bash
   kind delete cluster --name backup-restore-e2e
   docker rm -f kind-registry
   rm -rf ./e2e-out
   ```

7. Remove the `kind-registry` line from `/etc/hosts`, and unset `KUBECONFIG`.
