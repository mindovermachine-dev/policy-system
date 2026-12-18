---
title: Azure deployment
description: How the production script builds a complete installation in a customer's Azure subscription, and why.
---

`scripts/deploy-ps-prod.sh` creates a complete Policy System in a customer's own Azure subscription: the language models, a
Kubernetes cluster (AKS), the Helm release with the bundled Authentik, and a public HTTPS address. This page explains its design.
To run it, see [Install on Azure](../../../install/azure/).

It is one Bash script that calls `az`, `kubectl` and `helm` with the operator's own Azure login. There is no pipeline and no state
file: what exists in Azure and in the cluster is the state. Every step first checks what exists, so a run that stopped can be
started again, and a run without changes changes nothing, except after a [key rotation](#--rotate-key).

The path is experimental. It has been [verified on `kind` only](#not-verified-on-azure).

## What it creates

```mermaid
graph TB
    Operator((Operator))

    subgraph Azure["Customer's Azure subscription"]
        AIS["AIServices account<br/>chat and embedding deployment"]
        KV["Key Vault"]
        PublicIP["Public IP<br/>ps-HASH.REGION.cloudapp.azure.com"]

        subgraph Cluster["AKS cluster"]
            CertMgr["cert-manager and<br/>ClusterIssuer letsencrypt-prod"]
            LLMSecret["Secret<br/>policy-system-llm-credentials"]
            IngressPS["Ingress of PS Service<br/>with the certificate"]
            IngressAuth["Ingress of Authentik<br/>same host, login paths only"]
            PSService["PS Service"]
            Authentik["Authentik<br/>with its own Postgres"]
        end
    end

    Operator -->|"1. create models"| AIS
    AIS -->|"2. store address and key"| KV
    KV -->|"3. copy to the cluster"| LLMSecret
    Operator -->|"4. set DNS label"| PublicIP
    Operator -->|"5. install"| CertMgr
    Operator -->|"6. create owner through port-forward"| Authentik
    LLMSecret --> PSService
    PublicIP --> IngressPS --> PSService
    PublicIP --> IngressAuth --> Authentik
    CertMgr --> IngressPS
```

The Helm release, installed between steps 5 and 6, creates everything in the cluster except cert-manager and the language model Secret.

### Order of the steps

| Step | What happens |
| --- | --- |
| 1. Settings | Reads and checks `scripts/ps-defaults.conf`. Asks for the two email addresses if they are not given |
| 2. Confirmation | Shows every name and model and asks to continue. `--yes` skips the question. Until here, the only Azure call reads the subscription |
| 3. Permissions | Accepts the role `Owner` or `Contributor` on the subscription, but [step 7 needs `Owner`](#cluster). It only reads, and prints the command that grants the role |
| 4. Resource providers | Registers the nine providers that the resources need, and waits for them. A new subscription has almost none |
| 5. Region and quota | [Chooses a region](#region-and-quota) and checks capacity and quota |
| 6. Language models | Creates the resource group, the `AIServices` account (SKU `S0`), both deployments and the Key Vault, and stores three secrets |
| 7. Cluster | Checks the [node size](#cluster), creates the cluster and gives the operator access to it |
| 8. Language model Secret | Copies the three secrets from Key Vault to the cluster |
| 9. Hostname | Turns on the ingress controller and sets the [DNS label](#public-address) |
| 10. Certificates | Installs cert-manager and creates the `ClusterIssuer` |
| 11. Release | Installs or upgrades the [Helm release](#helm-release) |
| 12. Owner | Creates the [owner](#owner) and the link to register a passkey |
| 13. Summary | Prints the names of the secrets, the address and, last, the link |

The hostname comes before the release because the issuer of Authentik is a path under it. cert-manager comes before the release
because the Ingress names the `ClusterIssuer`, and because PS Service reads the public issuer address when it starts, which
needs the certificate.

### Names

Every name is fixed or computed from the subscription, so a new run finds what an earlier run created. `<hash>` is the first 8
characters of the SHA-256 of the subscription ID. The account and the vault need it because their names must be unique in all of Azure.

| Resource | Name | Also used by `deploy-llm.sh` |
| --- | --- | --- |
| Resource group | `rg-policy-system` | Yes |
| `AIServices` account | `policy-system-llm-<hash>` | Yes |
| Key Vault | `kv-ps-llm-<hash>` | Yes |
| AKS cluster | `aks-policy-system-<hash>` | No |
| DNS label | `ps-<hash>` | No |
| Secret in the cluster | `policy-system-llm-credentials` | Written by `sync-llm-secrets-to-kind.sh` |

The functions are in `scripts/lib/deploy-llm-common.sh`.

## Region and quota

The script tries the regions in `LLM_REGION_CANDIDATES` in order and takes the first where both models are generally available
in the configured SKU. Only `swedencentral`, `francecentral`, `westeurope` and `germanywestcentral` are accepted, so that the data
stays in the EU. It then compares the configured capacity with the range that Azure reports for that region.

Too little quota stops the run. The script does not try another region, because quota of the SKU `DataZoneStandard` is shared by
all regions of the data zone and another region would not help.

- If Azure reports no quota entry for a model, the check is skipped with a note. Azure reports none until something has been
  deployed in the region, and the creation itself still enforces the limit.
- If a deployment already exists, its check is skipped, because its own capacity already counts as used.

An existing deployment or cluster is never resized.

`deploy-llm.sh` has its own copy of this logic, with
[other rules for regions and defaults](../azure-language-model/#differences-from-the-production-script).

## Cluster

Every installation gets the same cluster: two nodes of the size `Standard_D4as_v7` in the free tier. It is not a setting, so that there is one
shape to test. Before the cluster is created, the script checks that the subscription may use the size in the region and has quota
for its 8 vCPUs. That check comes after the language models are created, and is skipped when the cluster exists.

| Option | Why |
| --- | --- |
| `--enable-aad`, `--enable-azure-rbac` | Access to the cluster follows the Entra ID identity and Azure roles |
| `--disable-local-accounts` | There is no shared administrator certificate |
| `--network-plugin azure`, `--network-policy azure` | Makes the cluster enforce the NetworkPolicies of the chart. The second option needs the first |
| `--node-os-upgrade-channel SecurityPatch` | Installs security patches on the nodes |

With Azure roles on, not even `Owner` of the subscription gives access to the Kubernetes API. The script therefore gives the operator the
role `Azure Kubernetes Service RBAC Cluster Admin`, for this cluster only. Assigning a role needs `Owner`, so an
operator with only `Contributor` passes the permission check in step 3 but fails here.

## Helm release

The script installs the published chart with `charts/policy-system/values-azure.yaml`, read from the chart folder and not from a copy
that could differ. This profile turns on Authentik and
[disks that survive the volume claim](../../../reference/helm-values/#durable-storage). The FalkorDB browser is already off in
`values.yaml`, the production-safe base.

On top of that, the script sets the [values that it manages](../../../operate/production/#values-that-the-script-manages).
All of them are known once the hostname is. On a new run it compares only these values with the release. Comparing
all values would always find a difference, because the release also holds those of `values-azure.yaml`.

A deploy bundle installs the chart of its own release, and refuses to downgrade. A clone installs the newest published chart. See
[when the deploy script upgrades](../../../operate/production/#when-the-deploy-script-upgrades).

## Public address

The AKS application-routing add-on provides a managed NGINX controller with a public IP. The script sets the DNS label of that IP,
which gives the hostname `ps-<hash>.<region>.cloudapp.azure.com`. The customer therefore needs no domain or DNS zone.

The add-on does not include cert-manager, so the script installs it. It waits until cert-manager is available before it creates the
`ClusterIssuer`, because the admission webhook can refuse it earlier. Let's Encrypt checks the hostname over HTTP-01 through the same controller.

### One hostname, two Ingresses

PS Service and Authentik each have an Ingress, for the same hostname. Only the one of PS Service has the certificate, and
NGINX uses it for both. Authentik is served under `/auth/`, which it supports since version 2024.12.

Two hostnames were rejected, because an Azure public IP has only one DNS label. A label for Authentik would replace the one of PS Service.

### Only listed paths are public

The chart creates both Ingresses from two lists, and there is no rule for other paths:

- `charts/policy-system/files/ps-service-public-paths.txt` leaves out `/metrics`, the probes and the API documentation.
- `charts/policy-system/files/authentik-public-paths.txt` has the eight paths that login and registration need. The admin UI, the
  admin API, the invitation API and `/auth/if/user/` are not in it.

The controller answers any other path with `404`, and the request reaches neither PS Service nor Authentik. Two things
follow from this:

- PS Service calls the invitation API on the address inside the cluster (`psService.authentik.baseUrl`), and uses the public address
  (`psService.authentik.publicUrl`) only for the link to the invited user.
- The deploy script reaches the admin API through a temporary `kubectl port-forward`, and then puts the public hostname in the owner's link.

An Ingress that was created without Helm, by an older version of the script, is taken over: the script adds the ownership labels
before the upgrade. An Ingress of another release stops the run.

### The evaluator uses the same Ingresses

`scripts/deploy-ps-eval.sh` installs the same chart, with the same two lists of paths and the same Authentik blueprint. The
differences are the controller, which is ingress-nginx on port `30443` of the host, and the certificate.

The certificate comes from a local CA that the script creates. It must be HTTPS, because browsers offer passkeys only in a secure
context and `ps-cli` sends credentials only to `https` or the same computer. The CA is name-constrained to the evaluator hostname, valid for at most 730 days
and limited to TLS server authentication, so a stolen key cannot imitate other sites. See
[Evaluator security](../../../reference/evaluator-security/).

## Authentik

Authentik is included so that a customer can log in without registering an application in their tenant and without an administrator's consent. Only invited
people can register. A customer can still
[connect their own provider to it](../../../install/identity-provider/#connect-your-provider-to-the-bundled-authentik), which changes only Authentik and no
value of PS Service.

It is a dependency of the chart, turned on by `authentik.enabled`. Its own Postgres is turned off and replaced by one in this chart,
which follows the same storage and network pattern as FalkorDB: only the server and worker pods of Authentik can connect to it.

The settings come from one [blueprint](../../../reference/identity-provider/#the-bundled-authentik), which Authentik applies when it starts and when the file
changes. These choices need an explanation:

- **The default brand comes first.** The blueprint applies Authentik's own `Default - Brand` blueprint before it changes the brand. Blueprints run at the same time on a new
  installation, so otherwise this one could create the brand itself, without default flows, and Authentik would never repair it.
- **An access code is valid for 5 minutes.** The default of 1 minute is too short for the 60-second window of a device login.
- **The brand has a recovery flow.** The owner's link is a recovery link, and Authentik cannot issue one without it.
- **The user name is the `sub`.** The owner's user name is their email address, so the script knows the owner's identity before the first login.

A recovery link stores its steps when it is created. An owner link that was issued before an upgrade to a release whose recovery ends on
`/enrolled` still registers the passkey, but can end on an Authentik error page. The owner then checks the login with `ps-cli auth login`.
If that fails, [`--reset-owner-passkey`](#--reset-owner-passkey) gives a new link.

### Failed logins

After the user name and before the passkey, the login flow has a step that refuses users with a bad reputation
(`ps-login-reputation-deny-stage`, threshold `-5`). On a `kind` cluster, each failed passkey for a typed user name cost 2 points. Three
failures therefore reach the threshold, and the fourth attempt is refused before the passkey is asked for, even if the passkey is valid.

This is not a lockout of one account. The policy also scores the IP address, so failures of one user can block others
who share the address. A failed passkey that the browser offered by itself is not counted, because it carries no user name.

### Audit log of Authentik

Authentik records logins and invitations in its own event log. The blueprint does not set how long events are kept, so the default of Authentik
applies: 365 days. To change it, set `event_retention` in the blueprint.

### Owner

When Authentik is ready, the script creates the owner as an administrator without a password, and issues a link that works once and for 30 minutes
(`PS_OWNER_LINK_TTL`). If a step fails, it deletes the user that it created. If it runs again, an owner without a passkey gets
a new link, and an owner with a passkey is left as is.

The owner is both the Authentik administrator and the first `SystemOwner`. That suits an installation with one owner, and the two can be
separated later by changing roles.

## Secrets

| Secret | Created by | Stored in |
| --- | --- | --- |
| Address, key and version of the language model | The script, from the `AIServices` account | Key Vault, and a Secret in the cluster |
| Secret key and database password of Authentik | The chart | A Secret in the cluster |
| Three passwords of PS Postgres | The chart | One Secret each |
| Authentik API token | The chart | A Secret in the cluster |

Only the language model key goes through Key Vault, because only that has a source in Azure. The chart generates the others at the first
installation and reads them back from the cluster at every upgrade, so they stay the same without a call to another system.
You can [use your own Secrets](../../../reference/helm-values/#credentials-of-authentik) instead.

Authentik reads all its settings from one Secret or from none. That is why the Secret also holds the address and the name of its database.

The script prints the names of secrets and never their values. It never sees the generated ones, except the API token,
which it reads to create the owner.

### `--rotate-key`

Azure gives the account two keys. The script finds out which one is in Key Vault, creates a new value for the other one and stores that.
The previous key stays valid, so PS Service keeps working in the meantime. The mode runs before all other steps, needs no settings file and
fails if nothing has been deployed.

It does not update the cluster, and a later normal run always stores `key1`:

| Rotations since the installation | Key Vault holds | A normal run then |
| --- | --- | --- |
| 1, 3, 5 | `key2` | Puts `key1` back, which is the older key |
| 2, 4, 6 | `key1` | Changes nothing in Key Vault, and copies the key to the cluster |

The operator therefore rotates twice, which replaces both keys, and
[copies the key by hand](../../../operate/production/#replace-the-azure-api-key).

### `--reset-owner-passkey`

This mode makes a lost or stolen device useless for login and for approvals, and gives the owner a new link. For the steps and the
complete list of what is deleted, see [Replace the owner's passkeys](../../../operate/access/#replace-the-owners-passkeys).

- It works on the current `kubectl` context and makes no Azure call, so it needs only access to the cluster.
- The owner and the public address come from the installed release, not from the operator. An email address that does not match stops it.
- It reads and checks everything before the first change: the cluster, the API token, the release's chart version
  against the VERSION file of the bundle in use (published chart only), the owner, the devices and the signing passkeys.
- Every deletion uses an id from the owner's own list, checked against the owner again, so it cannot reach another user.
- PS Service deletes the signing passkeys itself, with `python -m ps_service.passkey_signing.revoke` in its pod. See
  [Passkey Signing](../ps-service/passkey-signing/).
- If a step fails, no link is issued. A new run finishes the reset.

The logic is shared with the evaluator script, in `scripts/lib/authentik-owner.sh`.

### Secrets of Authentik have no option

Changing them needs a Helm upgrade and a change in the live database, which would make the script much more
complex for a rare task. An operator
[does it by hand](../../../operate/production/#replace-the-secrets-of-authentik).

## Security

The script trusts the operator's computer and subscription. The result is different from an evaluator in one way that matters: it is on the internet.

- PS Service is open to everyone who knows the hostname. Every call except `/status`, `/enrolled`, the login metadata and the approval pages needs a token
  from Authentik. An approval page needs the code in its link and a passkey. The script adds no other protection.
- Network policies let only PS Service reach FalkorDB, only Authentik reach its Postgres, and only PS Service and its provisioning Job reach PS Postgres.
- The operator can read, list and write the secrets of this vault only. The vault uses access policies, not Azure roles.
- Nothing is rotated on a schedule.

## Limits

| Not included | What that means |
| --- | --- |
| Login with a service principal | A person must run the script. It cannot run in a pipeline |
| A custom role with fewer rights | The operator needs `Owner` on the subscription |
| Managed identity for the language model | PS Service uses an API key, over a public address |
| Automatic removal | See [Remove the instance](../../../operate/production/#remove-the-instance) |
| High availability | One cluster with two nodes in one region |

## Risks and open questions

### Not verified on Azure

The script and its Azure values file were run on `kind`, with a stand-in for `az` and without cert-manager and Let's Encrypt. That run showed that the eight paths work, that
the admin paths are blocked and that a passkey can be registered through the Ingress. Its Ingresses were applied by the script. Those that the chart creates now
are covered by unit tests only.

Not verified:

- The managed NGINX controller of AKS.
- The certificate from Let's Encrypt in this flow, and whether an existing one is kept when the release takes over an Ingress.
- The check of the node size and its quota, which follows the documentation of `az`.
- Whether a first installation is ready within the 10 minutes that Helm waits.
- Whether two nodes are enough for Authentik, FalkorDB, PS Service and the databases together. Their use has not been measured.

### Both scripts share the language models

In the same subscription, `deploy-llm.sh` and `deploy-ps-prod.sh` use the same resource group, account and Key Vault. An evaluation that becomes a
production installation therefore keeps its models. Because deployments are found by name and never changed, they also keep the SKU and the capacity of the script
that ran first.

**Open.** It is not decided whether the two should be separated.

### Model names are not passed to the chart

The script creates the models that `ps-defaults.conf` names, but does not set `llm.model` and `llm.embedModel`. With other names, PS Service still calls
`gpt-5.4-mini` and `text-embedding-3-large`, which do not exist then.

### The password login of Authentik can still be opened

The flow `default-authentication-flow` is not used, but has an address. It accepts a password, so it works for an account that an
administrator gave one. On an older installation, a refusal step that an earlier blueprint added to it is not removed. It has no effect on `ps-login`.

### A link preview can use up an invitation

The first request that opens an invitation uses it, also when a chat or mail program opens it for a preview. Authentik works this way, and nothing
prevents it. Choose a channel without previews.
