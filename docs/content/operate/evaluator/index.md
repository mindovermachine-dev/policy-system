---
title: Operate the evaluator
description: Update, reset, recreate and remove an evaluator.
---

This page is for an instance that was installed with the
[evaluator installation](../../get-started/evaluate/).

## Update to the latest version

:::danger[Data created by Postgres 16 does not open in Postgres 19]
From version 12.1.13, the chart uses Postgres 19 and has no step that upgrades existing data. If your
cluster was created with an earlier version, do not update it before you read
[Postgres 16 data](../upgrade-notes/#postgres-16-data).
:::

If an unmerge approval is pending, read
[Pending unmerge approvals](../upgrade-notes/#pending-unmerge-approvals) first.

1. [Take a backup](../backup/). You cannot go back to an image from before the
   [audit log move](../upgrade-notes/#rollback) without one.
2. Go to the folder where you want the new deploy bundle.
3. Download the bundle and go to its folder. The scripts in a bundle install the chart of their own
   release, so an old bundle installs the old version again.

   ```bash
   curl -fsSL https://github.com/mindovermachine-dev/policy-system/releases/latest/download/ps-deploy-bundle.tgz | tar xz
   cd policy-system-deploy
   ```

4. Upgrade the release:

   ```bash
   scripts/ps-upgrade.sh
   ```

5. Check the PS Service pod:

   ```bash
   kubectl get pods -l app.kubernetes.io/component=ps-service \
     -o custom-columns='NAME:.metadata.name,IMAGE:.spec.containers[0].image,STATUS:.status.phase'
   ```

Your graph data is kept. PS Service rebuilds it from the graph mutation log.

The upgrade also runs a provisioning Job. See
[Graph mutation log](../upgrade-notes/#graph-mutation-log).

Re-running `scripts/deploy-ps-eval.sh` from a newer bundle also upgrades the release to the bundle's
chart version, even when its values did not change. From an older bundle, the script refuses and names
both versions. A clone or a local chart path has no bundle version, so the script then upgrades only
when its values changed.

## What an update changes on an older cluster

| Subject | Change |
| --- | --- |
| Port `30443` | The ingress controller holds it. Authentik and PS Service are `ClusterIP` Services. If Helm reports the port as allocated while the Services switch over, run `scripts/deploy-ps-eval.sh` again. |
| Local CA | A second Secret, `policy-system-local-ca`, holds only the CA certificate. `policy-system-local-tls` holds the certificate and key, and only the Ingress uses it. |
| Authentik certificate | Authentik no longer serves the local certificate. If its keypair `ps-local-tls` is still registered, the script prints how to remove it from the admin UI (System > Brands, then System > Certificates). |
| Older reverse proxy | The cluster is kept. Run `kubectl apply -f deploy/kind/ingress-nginx.yaml` once, then the deploy script. The script deletes the old proxy Service, which held port `30443`, and its Helm upgrade removes the proxy workload. |
| Port `8000` | The cluster keeps its `127.0.0.1:8000` host mapping, but nothing listens behind it. The evaluator is no longer reached on `http://127.0.0.1:8000`. Use `https://<hostname>:30443`, also on the evaluator machine. |
| Signing passkeys | Signing credentials that were enrolled on the relying party `localhost` do not work on the new origin. Enrol them again after the upgrade. |
| Status endpoint | The image, the chart and `ps-cli` move together. See [Client status endpoint](../upgrade-notes/#client-status-endpoint). |

## Update the Policy System Plugin

Updating the server does not update the Policy System Plugin (`ps-plugin`). Update it on each computer:

```bash
claude plugin marketplace update ps-marketplace
claude plugin update ps-plugin@ps-marketplace
```

In Claude Desktop, use **Update marketplace** under **Customize** → **Plugins** instead. The wording on
your screen can differ.

To reinstall the plugin, run `/plugin install ps-plugin@ps-marketplace`.

## Run the deploy script again

It is safe to run `scripts/deploy-ps-eval.sh` again with the same owner email. You need `kubectl` access
to the cluster.

| Situation | What the script does |
| --- | --- |
| The owner has no passkey, because the link expired or was never used | Prints a new single-use link |
| The owner has a passkey | Changes nothing and issues no link. If the only device was lost or stolen, run `scripts/deploy-ps-eval.sh --reset-owner-passkey` instead. The signing passkey is re-enrolled at the next approval. See [Replace the owner's passkeys](../access/#replace-the-owners-passkeys). |
| The certificate is within 30 days of expiry, or the hostname changed | Creates a new certificate, which lasts 397 days. Browsers already trust the CA, so nothing changes for users. |
| The local CA has less than 30 days left | Replaces the CA, which lasts 730 days. Every client must then trust the new `ca.pem`. |
| The evaluator has an older hostname | Moves it. Follow [Move an evaluator to ps.test](../evaluator-hostname/). |
| Authentik rejects the shared API token | Stops before it creates anything. See [the fix](../troubleshooting/#authentik-rejected-the-shared-api-token). |

## Reset the data

This starts the evaluator from an empty store.

1. Make sure that you do not need the data. The reset deletes the graph, the graph mutation log,
   ingestion runs, audit events, access-role grants, the catalog source setting and the passkey signing
   data.
2. Run the reset, then the upgrade that creates the deleted resources again. Confirm when the script
   asks. `--yes` skips the question.

   ```bash
   scripts/ps-reset-data.sh && scripts/ps-upgrade.sh
   ```

The reset deletes the deployments of PS Service, FalkorDB and PS Postgres, and the data volumes of
FalkorDB and PS Postgres. The provisioning Job of the upgrade applies the migrations again.

Authentik keeps its users, passkeys and OIDC application, so you do not log in again.

The script runs only when the active `kubectl` context is a `kind-*` context, so it cannot reset a
production cluster.

## Recreate the kind cluster

The port mappings in `deploy/kind/cluster.yaml` are fixed when a cluster is created. You must recreate a
`policy-system` cluster that has no mapping for port `30443`. Such a cluster was created before Authentik
used HTTPS, and has a plain-HTTP mapping for port `30080` instead.

Make sure that you have a [backup](../backup/), or that you do not need the data. Deleting the
cluster destroys the FalkorDB graph, PS Postgres and the Postgres of Authentik.

1. Delete the cluster:

   ```bash
   kind delete cluster --name policy-system
   ```

2. Run `scripts/deploy-ps-eval.sh --check-exposure`. Add `--allow-public-host` only if you accept a public
   address on this machine.
3. Continue the server installation from
   [Create the cluster](../../get-started/evaluate/server/#4-create-the-cluster), with the `kind create cluster`
   command.
4. [Restore a PS Postgres backup](../restore/), or load the curated content again.

The local CA and certificate are outside the cluster, by default in `~/.config/policy-system/eval-tls`. The
next run of `scripts/deploy-ps-eval.sh` uses them again. It also creates the owner again, because a new
cluster has a new Authentik.

## Replace the Azure API key

The Azure account has two keys. Replace both, so that no old key stays valid and a later run of `scripts/deploy-llm.sh` cannot
bring one back. PS Service cannot call the models from the second run in step 1 until you finish step 3.

1. Run this command twice. Each run creates a new value for the key that is not in Key Vault, and writes it to Key Vault.

   ```bash
   scripts/deploy-llm.sh --rotate-key
   ```

2. Copy the new value into the cluster:

   ```bash
   scripts/sync-llm-secrets-to-kind.sh
   ```

3. Restart PS Service, which reads the key only when it starts:

   ```bash
   kubectl rollout restart deployment/policy-system-ps-service
   ```

## Remove the Azure resources

Nothing is removed automatically.

1. Delete the resource group:

   ```bash
   az group delete --name rg-policy-system --yes
   ```

2. Find the name of the deleted vault:

   ```bash
   az keyvault list-deleted --query "[].name" -o tsv
   ```

3. Purge the vault, which ends its soft-delete retention:

   ```bash
   az keyvault purge --name <vault-name>
   ```
