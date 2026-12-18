---
title: Install with Argo CD
description: Install and upgrade Policy System from your own Git repository with Argo CD.
---

Argo CD installs the Policy System Helm chart from a file in your Git repository. You create the
passwords and keys in the cluster yourself, so they never enter Git.

If you do not use Argo CD, [install with Helm](../server/) instead.

:::caution[Experimental]
This installation has been tested on a temporary local cluster only, with Traefik and a private
certificate authority. The test covered installing, upgrading and creating the owner link. It did not
cover registering the passkey, signing in or AI answers. Do not rely on it for a real deployment yet.
:::

## Before you start

You need:

- **Everything in [Before you start](../server/#before-you-start)** on the Helm page. You do not need
  Helm itself.
- **Argo CD** in the cluster, with access to a Git repository of yours. The test used Argo CD's Helm
  chart 10.20.0.
- **An Argo CD project** that can create a `ClusterRole` and a `ClusterRoleBinding`. The `default`
  project can, unless you have restricted it.
- **An administrator login** for `kubectl`, to create the Secrets.

If an agent helps you, let it write the files for Git. Do not give it your administrator login. Run
every `kubectl` command on this page yourself, in a terminal that the agent cannot read. To let the
agent read pod status and logs, [give it a login that cannot read Secrets](../server/#use-an-agent-safely).

## 1. Create the namespace

```bash
kubectl create namespace policy-system
```

## 2. Create the passwords

Do not delete or replace these Secrets later. The databases keep their first passwords, so Policy
System could no longer connect to them.

Run these commands once. The passwords are random and are not shown.

```bash
kubectl create secret generic policy-system-ps-postgres-admin-credentials \
  --namespace policy-system \
  --from-literal=POSTGRES_PASSWORD="$(openssl rand -hex 32)"
kubectl create secret generic policy-system-ps-postgres-state-credentials \
  --namespace policy-system \
  --from-literal=PS_STATE_POSTGRES_PASSWORD="$(openssl rand -hex 32)"
kubectl create secret generic policy-system-ps-postgres-signing-credentials \
  --namespace policy-system \
  --from-literal=PS_PASSKEYSIGNING_POSTGRES_PASSWORD="$(openssl rand -hex 32)"
kubectl create secret generic policy-system-authentik-api-token \
  --namespace policy-system \
  --from-literal=PS_AUTHENTIK_API_TOKEN="$(openssl rand -hex 32)"
kubectl create secret generic policy-system-authentik-credentials \
  --namespace policy-system \
  --from-literal=AUTHENTIK_SECRET_KEY="$(openssl rand -hex 32)" \
  --from-literal=AUTHENTIK_POSTGRESQL__PASSWORD="$(openssl rand -hex 32)"
```

:::note[Why you create these yourself]
With Helm, the chart creates these passwords once and reads them back at each upgrade. Argo CD only
renders the chart and cannot read them back, so every render would contain new passwords.
:::

## 3. Add the certificate and the AI model key

1. [Add the certificate](../server/#2-add-the-certificate).
2. [Add the AI model key](../server/#3-add-the-ai-model-key).
3. If a private certificate authority issued the certificate, add the authority's certificate too:

   ```bash
   kubectl create secret generic policy-system-ca --namespace policy-system --from-file=ca.crt
   ```

## 4. Write the Argo CD files

Save this as `repository.yaml` in your Git repository. It tells Argo CD where the chart is. It holds
no password, because the chart is public.

```yaml
apiVersion: v1
kind: Secret
metadata:
  name: policy-system-charts
  namespace: argocd
  labels:
    argocd.argoproj.io/secret-type: repository
stringData:
  name: policy-system-charts
  type: helm
  url: ghcr.io/mindovermachine-dev/charts
  enableOCI: "true"
```

Save this as `application.yaml` next to it:

```yaml
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: policy-system
  namespace: argocd
spec:
  project: default
  source:
    repoURL: ghcr.io/mindovermachine-dev/charts
    chart: policy-system
    targetRevision: <chart-version>
    helm:
      releaseName: policy-system
      valuesObject:
        isProductionProfile: true

        psService:
          publicUrl: https://ps.example.com
          auth:
            issuer: https://ps.example.com/auth/application/o/ps-cli/
            audience: ps-cli
            cliClientId: ps-cli
            scopes: openid profile email offline_access
          authzBootstrapOwner:
            subject: owner@example.com
            issuer: https://ps.example.com/auth/application/o/ps-cli/
          authentik:
            publicUrl: https://ps.example.com/auth
            baseUrl: http://policy-system-authentik-server/auth
            existingSecret: policy-system-authentik-api-token

        psPostgres:
          admin:
            existingSecret: policy-system-ps-postgres-admin-credentials
          state:
            existingSecret: policy-system-ps-postgres-state-credentials
          signing:
            existingSecret: policy-system-ps-postgres-signing-credentials

        ingress:
          enabled: true
          className: nginx
          tls:
            secretName: policy-system-tls

        llm:
          provider: azure
          model: gpt-5.4-mini
          embedModel: text-embedding-3-large
          existingSecret: policy-system-llm
          azure:
            apiBase: https://<your-resource>.cognitiveservices.azure.com/

        falkordb:
          browser:
            enabled: false

        authentik:
          enabled: true
          credentialsExistingSecret: policy-system-authentik-credentials
          global:
            env:
              - name: AUTHENTIK_WEB__PATH
                value: /auth/
              - name: AUTHENTIK_POSTGRESQL__HOST
                value: policy-system-authentik-postgres
              - name: AUTHENTIK_POSTGRESQL__PORT
                value: "5432"
              - name: AUTHENTIK_POSTGRESQL__USER
                value: authentik
              - name: AUTHENTIK_POSTGRESQL__NAME
                value: authentik
  destination:
    server: https://kubernetes.default.svc
    namespace: policy-system
  syncPolicy:
    automated:
      prune: true
      selfHeal: true
```

Change these in `application.yaml`:

- `<chart-version>`: the number of the latest [release](https://github.com/mindovermachine-dev/policy-system/releases).
  It must be later than 12.1.14: earlier versions cannot create the owner link, and their upgrades fail
  with Argo CD. Always name one version, so that an upgrade is a change in Git.
- `ps.example.com`, everywhere: your hostname.
- `owner@example.com`: the owner's email address.
- `ingress.className`: the class of your ingress controller. This installation was tested with
  `traefik`.
- `llm.azure.apiBase`: replace `<your-resource>` with the name of your Azure OpenAI resource.
- `llm.model` and `llm.embedModel`: the names of your Azure deployments.

Keep the release name `policy-system`. Other names do not work.

If you use a private certificate authority, add this under `psService`:

```yaml
localCa:
  secretName: policy-system-ca
```

## 5. Install

1. Commit both files and merge them into the branch that Argo CD reads.
2. If no Argo CD application reads that folder yet, apply the files once:

   ```bash
   kubectl apply -f repository.yaml -f application.yaml
   ```

3. Check the status until it shows `Synced` and `Healthy`:

   ```bash
   kubectl get application policy-system --namespace argocd
   ```

The first install can take several minutes, because the cluster downloads the images. If the status
stays `Progressing` or becomes `Degraded`, see which part is not ready:

```bash
kubectl get pods,jobs,ingress --namespace policy-system
```

- **The Job `policy-system-ps-state-provision-r1` has failed:** it stops after 15 minutes, for example
  when images download slowly. When the database pods are running, delete it with
  `kubectl delete job policy-system-ps-state-provision-r1 --namespace policy-system`. Argo CD creates
  it again.
- **`policy-system-ps-service` is not ready:** the hostname probably does not work from inside the
  cluster, or Policy System does not trust its certificate. Read the log with
  `kubectl logs --namespace policy-system deploy/policy-system-ps-service`.
- **All pods are ready, but an ingress has no address:** set your ingress controller to publish its
  address. Argo CD waits for it.

## 6. Register the owner

1. [Register the owner's passkey](../server/#6-register-the-owners-passkey).
2. [Activate the owner account](../server/#7-activate-the-owner-account).

## Upgrade

Make a [backup](../../operate/backup/)
first.

If the instance was installed with a version before 12.1.13, read [Postgres 16 data](../../operate/upgrade-notes/#postgres-16-data).

1. Change `targetRevision` in `application.yaml` to the new version, and merge the change.
2. Check that the status is `Synced` and `Healthy`, and that the revision is the new version:

   ```bash
   kubectl get application policy-system --namespace argocd \
     --output jsonpath='{.status.sync.status} {.status.health.status} {.status.sync.revision}{"\n"}'
   ```

## Remove the Argo CD application

:::danger[A cascading delete removes your data]
Make a backup first. If you delete the application in the Argo CD interface or with `argocd app delete`,
Argo CD also deletes the databases' storage claims by default.
:::

To stop managing Policy System with Argo CD and keep it running, remove `application.yaml` from Git.
Then run:

```bash
kubectl delete application policy-system --namespace argocd --ignore-not-found
```

This works because `application.yaml` has no `finalizers`. Do not add
`resources-finalizer.argocd.argoproj.io`, because every delete would then remove the data.
