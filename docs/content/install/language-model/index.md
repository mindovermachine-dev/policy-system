---
title: Connect a language model
description: Use Azure OpenAI or Ollama for ingestion, and check that the connection works.
---

PS Service needs a chat model and an embedding model to ingest documents. Choose a provider:

| Provider | Choose it when |
| --- | --- |
| Azure OpenAI (default) | You want to use the curated content. Its embeddings were made with `text-embedding-3-large`, and other models are not compatible. |
| Ollama | You want to run everything on your own computer, without an API key |

The settings are in the [values reference](../../reference/helm-values/#language-model).

## Use Azure with new resources

A script creates the models in your Azure subscription, for a kind cluster. It creates a resource group, an `AIServices` account,
the two models and a Key Vault for the credentials.

You need the role `Owner` or `Contributor` on the subscription, and the tools `az`, `jq` and `kubectl`.

1. Sign in with `az login`, and select the subscription with `az account set --subscription <subscription-id>`.
2. Check the region and the capacity of the models in `scripts/llm-defaults.conf`. If you change the name of a model, also set
   `llm.model` or `llm.embedModel` to that name in your values.
3. Run `scripts/deploy-llm.sh`. It shows what it will create and waits for you to confirm. If the region does not work, it lists
   the regions that do. Set `LLM_REGION` to one of them and run it again.
4. Copy the credentials from the Key Vault to your kind cluster:

   ```bash
   scripts/sync-llm-secrets-to-kind.sh
   ```

   This creates the Secret `policy-system-llm-credentials`. It holds only the API key.
   It also creates the ConfigMap `policy-system-llm-settings` with the address of your Azure resource, the `AZURE-API-BASE` secret in the Key Vault.
5. Set `llm.existingSecret` to `policy-system-llm-credentials`. `scripts/deploy-ps-eval.sh` does this for you.
6. Set `llm.azure.apiBase` to the address of your Azure resource. `scripts/deploy-ps-eval.sh` does this for you from the ConfigMap.
   To use another address, set the variable `AZURE_API_BASE` before you run it.

To replace the key later, see [Replace the Azure API key](../../operate/evaluator/#replace-the-azure-api-key). For the design, see
[Language model setup on Azure](../../development/architecture/azure-language-model/).

## Use Azure with your own credentials

Never save a key in a file that you commit.

1. Create a Secret:

   ```bash
   kubectl create secret generic my-llm-credentials --namespace policy-system \
     --from-literal=AZURE_API_KEY="$AZURE_API_KEY"
   ```

2. Add the Secret, the address of your Azure resource and the names of your Azure deployments to your values. If the
   deployments are named `gpt-5.4-mini` and `text-embedding-3-large`, leave out `model` and `embedModel`.

   ```yaml
   llm:
     provider: azure
     existingSecret: my-llm-credentials
     azure:
       apiBase: https://<your-resource>.cognitiveservices.azure.com/
     model: my-chat-deployment
     embedModel: my-embedding-deployment
   ```

3. Run the [install command](../server/#5-install).
4. [Check the connection](#check-the-connection).

You can also let the chart create the Secret. Pass the key on the command line, and leave out `llm.existingSecret`. The address stays in your values:

```bash
--set llm.azure.apiKey="$AZURE_API_KEY"
```

## Use Ollama

These steps are for Ollama on the computer that runs the kind cluster with Podman. The pods cannot find that computer by name, so
you give them its address.

1. Find the address of the Podman network. It is often `10.88.0.1`.

   ```bash
   podman network inspect podman --format '{{(index .Subnets 0).Gateway}}'
   ```

2. Add it to your values:

   ```yaml
   llm:
     provider: ollama
   psService:
     ollamaHostGatewayIP: 10.88.0.1
   ```

3. Run the [install command](../server/#5-install).
4. [Check the connection](#check-the-connection).

Without `psService.ollamaHostGatewayIP`, PS Service cannot reach Ollama.

## Check the connection

A successful installation and the status `ready` do not prove that the models work. When PS Service starts, it calls each model
once and records the result.

1. Check the names of the models. If you [installed with Helm](../server/), add `--namespace policy-system`.

   ```bash
   kubectl exec deploy/policy-system-ps-service -- env | grep '^PS_LLMINTERFACE_'
   ```

2. Ask for the status with an access token. Only a logged-in caller sees the names of unhealthy dependencies.

   ```bash
   curl -s https://<hostname>:30443/status
   # anonymous: {"status":"ready","version":"<version>"}
   curl -s -H "Authorization: Bearer $ACCESS_TOKEN" https://<hostname>:30443/status
   # healthy: {"status":"ready","version":"<version>","unhealthy_dependencies":[],"gated_graphs":[]}
   ```

   `ps-cli get health` shows the same when you are logged in. On an installation that is not the evaluator, leave out `:30443`.
3. If `llm_interface` is in `unhealthy_dependencies`, the key, the address or the name of a model is wrong. Correct the values and
   run `helm upgrade`. PS Service checks the models again when it restarts.

While `llm_interface` is unhealthy, `ps-cli ingest document` and the tools `ingest-regulation`, `start-ingestion` and
`check-regulations` stop with `LLM Interface is unavailable.`
