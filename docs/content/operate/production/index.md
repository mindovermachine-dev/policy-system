---
title: Operate production
description: Update, stop, start and remove a production instance.
---

This page is for an instance that was installed with [the Azure script](../../install/azure/). If you installed with
Argo CD, see [Install with Argo CD](../../install/argocd/) for upgrades. The pages about access, backup, restore, graphs
and the audit log apply to every instance.

## Update to the latest version

:::danger[Data created by Postgres 16 does not open in Postgres 19]
From version 12.1.13, the chart uses Postgres 19 and has no step that upgrades existing data. If your
instance was installed with an earlier version, do not update it before you read
[Postgres 16 data](../upgrade-notes/#postgres-16-data).
:::

If an unmerge approval is pending, read
[Pending unmerge approvals](../upgrade-notes/#pending-unmerge-approvals) first. If the release has no `psService.publicUrl`, read
[Public address](../upgrade-notes/#public-address) first.

1. [Take a backup](../backup/). You cannot go back to an image from before the
   [audit log move](../upgrade-notes/#rollback) without one.
2. Go to the folder where you want the new deploy bundle.
3. Download the bundle and go to its folder. The scripts in a bundle install the chart of their own
   release, so an old bundle installs the old version again.

   ```bash
   curl -fsSL https://github.com/mindovermachine-dev/policy-system/releases/latest/download/ps-deploy-bundle.tgz | tar xz
   cd policy-system-deploy
   ```

4. Upgrade the release. The script also updates `ps-cli` on this computer.

   ```bash
   scripts/ps-upgrade.sh
   ```

5. Check the PS Service pod:

   ```bash
   kubectl get pods -l app.kubernetes.io/component=ps-service \
     -o custom-columns='NAME:.metadata.name,IMAGE:.spec.containers[0].image,STATUS:.status.phase'
   ```

`scripts/ps-upgrade.sh` upgrades with `--reset-then-reuse-values`. It keeps the values that the release
already has, such as `psService.auth.*`, the first owner and `psService.authentik.{baseUrl,publicUrl}`, and
applies `values-prod.yaml` and the defaults of the new chart. It refuses to run if the release has no stored
`psService.auth.issuer` or `psService.publicUrl`. This was tested against a fake `helm`, not in an upgrade of a live AKS cluster.

The upgrade also runs a provisioning Job. See
[Graph mutation log](../upgrade-notes/#graph-mutation-log).

### When the deploy script upgrades

Re-running `scripts/deploy-ps-prod.sh` from a newer bundle also upgrades the release, because the
script compares chart versions as well as values.

| Difference | What `scripts/deploy-ps-prod.sh` does |
| --- | --- |
| Only the chart version of the bundle (its `VERSION` file) is newer | Upgrades with `--reset-then-reuse-values`. Other values on the release are kept. |
| A [value that the script manages](#values-that-the-script-manages) differs | Upgrades without `--reset-then-reuse-values`. Values that the script does not set can be dropped. |
| The bundle is older than the deployed chart | Refuses, and names both versions |
| `VERSION` is not `X.Y.Z` | Refuses |
| `helm list -f ^policy-system$ -o json` does not give the deployed chart version | Refuses. Reinstall the matching release with `scripts/ps-upgrade.sh`. |
| There is no bundle version, because you use a clone or a local chart path | Compares the values only |

The values that the script sets and the values in `values-prod.yaml` are always applied again. A value on the
release that `values-prod.yaml` also defines is reset to the value in the file.

The version checks run after the script gets the Azure credentials and before it changes the cluster.

### Values that the script manages

- `llm.existingSecret`
- `psService.auth.issuer`, `psService.auth.audience`, `psService.auth.cliClientId` and
  `psService.auth.scopes`
- `psService.authzBootstrapOwner.subject` and `psService.authzBootstrapOwner.issuer`
- `psService.authentik.baseUrl` and `psService.authentik.publicUrl`
- `psService.publicUrl`
- `ingress.enabled`, `ingress.className`, `ingress.tls.secretName` and the annotation
  `cert-manager.io/cluster-issuer` in `ingress.annotations`

## Give the owner a new link

Run `scripts/deploy-ps-prod.sh` again with the same owner email, in `--owner-email` or `AUTHZ_OWNER_EMAIL`.
You need access to the cluster.

- If the owner has no passkey, the script prints a new single-use link on `https://<host>/auth/if/flow/...`.
- If the owner has a passkey, the script changes nothing and issues no link.

If the owner's only device was lost or stolen, run `scripts/deploy-ps-prod.sh --reset-owner-passkey` instead.
The signing passkey is re-enrolled at the next approval. See
[Replace the owner's passkeys](../access/#replace-the-owners-passkeys).

## Replace the Azure API key

The Azure account has two keys, and Policy System uses one of them. Replace both, so that no old key stays valid and a later run
of the deploy script cannot bring one back.

PS Service cannot call the models from the second run in step 1 until you finish step 4.

1. Run this command twice. Each run creates a new value for the key that is not in Key Vault, and writes it to Key Vault.

   ```bash
   scripts/deploy-ps-prod.sh --rotate-key
   ```

   It fails if there has been no successful deployment.
2. Find the name of the vault:

   ```bash
   az keyvault list --resource-group rg-policy-system --query "[].name" -o tsv
   ```

3. Copy the new key from Key Vault to the cluster. The command does not print the key.

   ```bash
   kubectl patch secret policy-system-llm-credentials --patch-file <(
     az keyvault secret show --vault-name <vault-name> --name AZURE-API-KEY -o json |
       jq '{stringData: {AZURE_API_KEY: .value}}'
   )
   ```

4. Restart PS Service, which reads the key only when it starts:

   ```bash
   kubectl rollout restart deployment/policy-system-ps-service
   ```

5. [Check the connection](../../install/language-model/#check-the-connection).

## Replace the secrets of Authentik

The secret key and the database password of Authentik are in one Secret, so you replace both. Everyone is logged out of
Authentik. Run all steps in the same terminal.

:::caution[Finish all steps]
After step 3, the password in the Secret is not the password of the database. If Authentik restarts before step 5, it cannot
reach its database.
:::

1. Find the version of the installed chart. It is the number at the end of the column `CHART`.

   ```bash
   helm list --filter '^policy-system$'
   ```

2. Delete the Secret:

   ```bash
   kubectl delete secret policy-system-authentik-credentials
   ```

3. Upgrade the release to the same version. The chart then generates new values.

   ```bash
   helm upgrade policy-system oci://ghcr.io/mindovermachine-dev/charts/policy-system \
     --version <version> --reset-then-reuse-values -f charts/policy-system/values-prod.yaml \
     --wait --wait-for-jobs
   ```

4. Read the new password into a variable. Do not print it.

   ```bash
   NEW_PW=$(kubectl get secret policy-system-authentik-credentials \
     -o jsonpath='{.data.AUTHENTIK_POSTGRESQL__PASSWORD}' | base64 -d)
   ```

5. Set the same password in the database. Postgres reads the Secret only when its data folder is empty.

   ```bash
   kubectl exec deploy/policy-system-authentik-postgres -- \
     psql -U authentik -c "ALTER USER authentik WITH PASSWORD '$NEW_PW';"
   ```

6. Restart Authentik, which reads the Secret only when it starts:

   ```bash
   kubectl rollout restart deployment/policy-system-authentik-server \
     deployment/policy-system-authentik-worker
   ```

## Stop and start the AKS cluster

Stopping the cluster pauses the billing of its nodes. It deletes nothing: the FalkorDB volume and Key Vault
are unchanged.

Make sure that no ingestion is running before you stop the cluster. PS Service and `ps-cli` are unreachable
while it is stopped.

```bash
scripts/ps-aks.sh stop
```

```bash
scripts/ps-aks.sh start
```

After a start, wait a minute or two. Then check the PS Service pod as in
[the update](#update-to-the-latest-version).

`scripts/ps-aks.sh` finds the cluster name in the same way as `scripts/deploy-ps-prod.sh`: it derives the
name from the subscription.

## Known manual steps

### Find an Azure model SKU

Do this before you fill in `scripts/ps-defaults.conf`. The script checks the SKU and capacity that you
configure against the range and quota of the region. If they are not sufficient, it fails with the exact
numbers. It does not find a SKU for you.

1. List the SKUs of the model:

   ```bash
   az cognitiveservices model list --location <region> \
     --query "[?model.name=='gpt-5.4-mini'].model.skus[].name"
   ```

2. List the quota of your subscription:

   ```bash
   az cognitiveservices usage list --location <region>
   ```

The script also checks the subscription allowlist and the vCPU quota for the node size, `Standard_D4as_v7`,
before it creates the cluster. You do not need to check these.

### Restart PS Service after the first installation

If the PS Service pod is not `Ready` shortly after the first installation, wait until FalkorDB is `Running`.
Then restart PS Service:

```bash
kubectl rollout restart deployment/policy-system-ps-service
```

This works around a race at the start of FalkorDB, which the script does not fix.

## Remove the instance

Make sure that you have every [backup](../backup/) that you need, outside the resource group. This
procedure deletes the AKS cluster, the AIServices account, Key Vault and the network. Nothing is removed
automatically.

1. Delete the resource group:

   ```bash
   az group delete --name rg-policy-system --yes
   ```

2. If you want to install again in the same subscription, find the deleted account and vault. Azure keeps both for a time, and
   a new installation needs their names.

   ```bash
   az cognitiveservices account list-deleted --query "[].{name:name, location:location}" -o table
   az keyvault list-deleted --query "[].name" -o tsv
   ```

3. Purge both. This is permanent.

   ```bash
   az cognitiveservices account purge --resource-group rg-policy-system \
     --name <account-name> --location <region>
   az keyvault purge --name <vault-name>
   ```
