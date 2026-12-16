---
title: Install on Azure with the script
description: Let one script create everything in your own Azure subscription.
---

One script creates everything in your Azure subscription: the AI models, a Kubernetes cluster,
Policy System itself, a login service (Authentik) and a public HTTPS address. You do this once.

If you already have a Kubernetes cluster, [install with Helm](../server/) instead.

:::caution[Experimental]
This installation is not verified on AKS, the Kubernetes service of Azure. It was verified on a local `kind` cluster only. Do not rely on
it for a real deployment yet. See [what has been verified](../#verification-status).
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

Run all the following commands from this folder. The script and the chart in it belong to the same release.

You can also use a clone of the repository. A clone installs the newest published chart. To install the chart in the clone instead, set
`PS_CHART_REF=./charts/policy-system`.

## 2. Sign in to Azure

```bash
az login
az account set --subscription <subscription-id>
```

## 3. Check the settings

Open `scripts/ps-defaults.conf`. The defaults are meant to fit a new subscription, so you can usually leave them.

| Setting | Default | What it sets |
| --- | --- | --- |
| `LLM_REGION_CANDIDATES` | `swedencentral`, `francecentral`, `westeurope`, `germanywestcentral` | The regions to try, in this order. Other regions are refused. |
| `LLM_CHAT_MODEL_SKU` and `LLM_EMBED_MODEL_SKU` | `DataZoneStandard` and `Standard` | How Azure provides the two models. See [Find an Azure model SKU](../../operate/production/#find-an-azure-model-sku). |
| `LLM_CHAT_MODEL_CAPACITY` and `LLM_EMBED_MODEL_CAPACITY` | `200` and `350` | The capacity of the two models |
| `TLS_CONTACT_EMAIL` | Empty | Where Let's Encrypt sends notices. The script asks if it is empty. |
| `AUTHZ_OWNER_EMAIL` | Empty | The owner. The script asks if it is empty and you do not use `--owner-email`. |

Do not change `LLM_CHAT_MODEL_NAME` and `LLM_EMBED_MODEL_NAME`. The script does not pass them on to PS Service, which would
still call the default models.

## 4. Run the script

```bash
scripts/deploy-ps-prod.sh
```

The script asks for the two email addresses, lists what it will create and waits for you to
confirm.

If it stops with an error, fix the cause and run it again. It continues from what already exists.

To run it without questions, fill in `TLS_CONTACT_EMAIL` and use `scripts/deploy-ps-prod.sh --yes --owner-email <address>`.

When it finishes, it prints the address of your server and a link:

```text
PS Service: https://<label>.<region>.cloudapp.azure.com
Open this single-use link in a browser to register your passkey (valid 30 minutes):
https://<label>.<region>.cloudapp.azure.com/auth/if/flow/ps-passkey-recovery/...
```

Save the address. Everyone who uses Policy System needs it. If you lose it, run the script again: it prints the address and changes
nothing that is already correct.

## 5. Register the owner's passkey

The owner opens the link and registers a passkey. There is no password. Treat the link like a
password: anyone who has it can register as the owner.

The last page is `https://<label>.<region>.cloudapp.azure.com/enrolled`. It says that the passkey is registered and that the owner is
signed in.

The link works once and expires after 30 minutes. To change that, set `PS_OWNER_LINK_TTL` to a number of minutes before you run the
script. If the link has expired, run the script again with the same owner email to get a new one.

## 6. Check that the server is running

Let `kubectl` use your Azure sign-in, then list what is running:

```bash
kubelogin convert-kubeconfig -l azurecli
kubectl get pods
```

Every operator does this on their own computer. See [Access the cluster](../../operate/access/#access-the-cluster).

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

- [Invite your users](../../operate/access/#invite-a-user)
  and send each of them the server address and the [setup page](../client/).
- [Load regulations](../../use/regulations/).
  A new server is empty and cannot answer questions until you do.
- [See what is reachable from the internet](../../reference/production-security/#what-is-exposed).
- [Plan upgrades, backups and recovery](../../operate/production/).
- [Read how the installation is built](../../development/architecture/azure-deployment/).
