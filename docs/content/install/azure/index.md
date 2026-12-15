---
title: Install on Azure with the script
description: Let one script create everything in your own Azure subscription.
---

One script creates everything in your Azure subscription: the AI models, a Kubernetes cluster,
Policy System itself, a login service (Authentik) and a public HTTPS address. You do this once.

If you already have a Kubernetes cluster, [install with Helm](../server/) instead.

:::caution[Experimental]
This installation has not been tested on Azure. Do not rely on it for a real deployment yet. See
[what has been verified](https://github.com/mindovermachine-dev/policy-system/blob/main/docs/artifacts/installation-guide.md#verification-status).
:::

## Before you start

You need:

- **An Azure subscription** where you have the `Owner` role. `Contributor` alone is not enough,
  because the script also grants you access to the cluster it creates. Azure charges you for the
  resources, including a cluster with two virtual machines.
- **The email address of the owner.** This person becomes the first administrator of Policy System.
- **An email address for certificate notices** from Let's Encrypt.
- **A Bash terminal** with these tools:

| Tool | Check that it works |
| --- | --- |
| [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli) | `az version` |
| [kubectl](https://kubernetes.io/docs/tasks/tools/) | `kubectl version --client` |
| [kubelogin](https://azure.github.io/kubelogin/install.html) | `kubelogin --version` |
| [Helm](https://helm.sh/docs/intro/install/) | `helm version` |
| [jq](https://jqlang.org/download/) | `jq --version` |
| [curl](https://curl.se/) | `curl --version` |

## 1. Download the installation files

```bash
curl -fsSL https://github.com/mindovermachine-dev/policy-system/releases/latest/download/ps-deploy-bundle.tgz | tar xz
cd policy-system-deploy
```

Run all the following commands from this folder.

## 2. Sign in to Azure

```bash
az login
az account set --subscription <subscription-id>
```

## 3. Check the settings

Open `scripts/ps-defaults.conf`. It sets the Azure regions to try, in order, and the AI models and
their capacity. The defaults are meant to fit a new subscription, so you can usually leave them.

## 4. Run the script

```bash
scripts/deploy-ps-prod.sh
```

The script asks for the two email addresses, lists what it will create and waits for you to
confirm.

If it stops with an error, fix the cause and run it again. It continues from what already exists.

When it finishes, it prints the address of your server and a link:

```text
PS Service: https://<label>.<region>.cloudapp.azure.com
Open this single-use link in a browser to register your passkey (valid 30 minutes):
https://<label>.<region>.cloudapp.azure.com/auth/if/flow/ps-passkey-recovery/...
```

Save the address. Everyone who uses Policy System needs it.

## 5. Register the owner's passkey

The owner opens the link and registers a passkey. There is no password. Treat the link like a
password: anyone who has it can register as the owner.

If the link has expired, run the script again with the same owner email to get a new one.

## 6. Check that the server is running

Let `kubectl` use your Azure sign-in, then list what is running:

```bash
kubelogin convert-kubeconfig -l azurecli
kubectl get pods
```

The `ps-service` and `falkordb` pods must show `Running` and be ready. If `falkordb` is ready but
`ps-service` is not, restart `ps-service`:

```bash
kubectl rollout restart deployment/policy-system-ps-service
```

## 7. Activate the owner account

The owner [sets up their own computer](../client/), then asks Claude:

```text
Use the ps-manage-access-roles skill to list the access roles.
```

This first request gives the owner the `SystemOwner` role. Nobody else can claim it.

## Next steps

- [Invite your users](https://github.com/mindovermachine-dev/policy-system/blob/main/docs/artifacts/user-guide.md#invite-a-new-user)
  and send each of them the server address and the [setup page](../client/).
- [Load regulations](https://github.com/mindovermachine-dev/policy-system/blob/main/docs/artifacts/user-guide.md#load-curated-content).
  A new server is empty and cannot answer questions until you do.
- [See what is reachable from the internet](https://github.com/mindovermachine-dev/policy-system/blob/main/docs/artifacts/installation-guide.md#what-is-exposed-production).
- [Plan upgrades, backups and recovery](https://github.com/mindovermachine-dev/policy-system/blob/main/docs/artifacts/operations-guide.md#production-operations).
