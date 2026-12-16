---
title: Language model setup on Azure
description: How two scripts create the Azure language models for an evaluator and copy the credentials to the cluster.
---

Policy System has no shared language model service, so every customer uses models in their own Azure subscription. Two scripts replace the manual work in the Azure Portal
for an evaluator:

- `scripts/deploy-llm.sh` creates the models and stores their credentials in a Key Vault.
- `scripts/sync-llm-secrets-to-kind.sh` copies the credentials to the local `kind` cluster.

To run them, see [Connect a language model](../../../install/language-model/#use-azure-with-new-resources). For a production installation, one script does all of this and
more: see [Azure deployment](../azure-deployment/).

```mermaid
graph LR
    Evaluator((Evaluator))

    subgraph Azure["Customer's Azure subscription"]
        AIS["AIServices account<br/>chat and embedding deployment"]
        KV["Key Vault"]
    end

    subgraph Kind["Local kind cluster"]
        Secret["Secret<br/>policy-system-llm-credentials"]
        PSService["PS Service"]
    end

    Evaluator -->|"1. deploy-llm.sh"| AIS
    AIS -->|"address and key"| KV
    Evaluator -->|"2. sync-llm-secrets-to-kind.sh"| Secret
    KV --> Secret
    Secret -->|"environment variables"| PSService
```

Both run on the evaluator's computer with their own Azure login. A pipeline was rejected, because it would need a lasting credential for the
customer's subscription.

## `deploy-llm.sh`

| Step | What happens |
| --- | --- |
| 1. Settings | Reads `scripts/llm-defaults.conf`. An error names the field and the file |
| 2. Confirmation | Shows every name and model and asks to continue. `--yes` skips the question |
| 3. Permissions | Requires `Owner` or `Contributor` on the subscription. It only reads, and prints the command that grants the role |
| 4. Deleted account | If Azure still keeps a deleted account with the same name, offers to purge it. `--yes` accepts this |
| 5. Region | Checks that both models are available in `LLM_REGION`, that the capacity is allowed and that the quota is enough |
| 6. Resources | Creates the resource group, the `AIServices` account (SKU `S0`), both deployments and the Key Vault |
| 7. Credentials | Writes three secrets to the vault, each only if its value changed |

Each resource is created only if it is missing, under a [name computed from the subscription](../azure-deployment/#names). A second run
therefore finds everything and changes nothing, except after a [key rotation](#key-rotation).

If an earlier run was interrupted while Azure was creating the account, the script waits for it, for up to 30 minutes.

A deleted account must be purged because it keeps its quota and its name. Purging is permanent, so without `--yes` the default
answer is no.

### Settings

`scripts/llm-defaults.conf` holds what an evaluator may want to change. It is in Git and has no secrets. It is not named `.env`, because files with that name hold
credentials in this repository.

| Setting | Default |
| --- | --- |
| `LLM_REGION` | `swedencentral` |
| `LLM_REGION_CANDIDATES` | `swedencentral`, `francecentral`, `westeurope`, `germanywestcentral` |
| `LLM_CHAT_MODEL_NAME`, `LLM_CHAT_MODEL_CAPACITY` | `gpt-5.4-mini`, `300` |
| `LLM_EMBED_MODEL_NAME`, `LLM_EMBED_MODEL_CAPACITY` | `text-embedding-3-large`, `350` |

The SKUs are fixed: `GlobalStandard` for chat and `DataZoneStandard` for embeddings. Names of resources are not settings, because a changed
name would make the next run create everything again.

### Region

The script uses `LLM_REGION` and never changes it by itself. If the region does not work, it tests the candidates and lists those that would. Only the four default
candidates are accepted, so that the resources are in the EU.

Quota of `GlobalStandard` is shared by the whole subscription, and quota of `DataZoneStandard` by a data zone such as the EU. Another region therefore rarely
solves a lack of quota. The evaluator must request more, or free what a deleted account still holds.

### Differences from the production script

`deploy-ps-prod.sh` has its own copy of these steps, so the two can differ:

| Subject | `deploy-llm.sh` | `deploy-ps-prod.sh` |
| --- | --- | --- |
| Region | `LLM_REGION` only | The first candidate where the models are available |
| SKU | Fixed | A setting, by default one with quota on a new subscription |
| No quota entry at Azure | Counts as no quota, and stops | Skips the check |
| Deployment exists | Checks the quota again, which can fail although nothing new is needed | Skips the check |
| Deleted account | Offers to purge it | No check. The creation fails |
| Account still being created | Waits | No check |

## `sync-llm-secrets-to-kind.sh`

The script stops unless the current `kubectl` context starts with `kind-`, so that credentials cannot end up in another cluster. It then reads the three
secrets from the vault and writes the Secret `policy-system-llm-credentials` in the current namespace. A new run updates the Secret.

Key Vault allows no underscores in names, and LiteLLM reads fixed environment variables, so the names differ:

| Key Vault | Secret and environment variable | Value |
| --- | --- | --- |
| `AZURE-API-BASE` | `AZURE_API_BASE` | Address of the account |
| `AZURE-API-KEY` | `AZURE_API_KEY` | One of its two keys |
| `AZURE-API-VERSION` | `AZURE_API_VERSION` | Always `preview` |

PS Service gets every key of the Secret as an environment variable, and LiteLLM reads them from there. The version is not secret, but travels with the
others so that PS Service uses the version that is known to work.

The chart does not render for `azure` without credentials. A missing Secret name is therefore found by `helm install`, and not later as a failed login at Azure.

## Key rotation

`deploy-llm.sh --rotate-key` creates a new value for the key that is not in use and stores it in the vault. The key that was in use stays
valid until the next rotation, so PS Service keeps working until the new key is
[copied to the cluster](../../../operate/evaluator/#replace-the-azure-api-key). Nothing rotates a key on a schedule.

A normal run of `deploy-llm.sh` stores `key1` again. After an odd number of rotations, that is the older key, so the operator rotates twice.

## Security

This design is for one evaluator, who trusts their own computer, cluster and subscription. Three choices follow from that, and are accepted only there:

- The models have a public address and a fixed API key.
- The evaluator needs `Owner` or `Contributor` on the whole subscription.
- The credentials are environment variables of the pod, which anyone with access to the cluster can read.

The script never grants a role. Its access to the vault is limited to reading, listing and writing the secrets of that vault.

Azure can also answer exactly which actions a user may perform (`Microsoft.Authorization/checkAccess`). That was tried and rejected, because it is a
preview interface without documentation that can change at any time. The check of the two roles is less exact but uses documented commands.

The production script has made the same choices. Managed identity, a private network and a role with fewer rights are
[not designed](../azure-deployment/#limits).

## Limits and open questions

- There is no script that removes the resources. See [Remove the Azure resources](../../../operate/evaluator/#remove-the-azure-resources).
- The script does not show what the resources cost.
- Regions outside the EU are not supported. If a policy of the subscription blocks all four regions, the script only reports that none works.
- The chart does not know the model names in `llm-defaults.conf`. If you change one, set `llm.model` or `llm.embedModel` to the same name. Otherwise PS Service calls a model that does not exist.
- Ollama is available in the chart, but is hardly tested.
