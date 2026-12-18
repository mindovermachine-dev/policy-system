---
title: Install the server
description: Install Policy System on your own Kubernetes cluster with Helm.
---

Install Policy System with its Helm chart, on-premises or in any cloud. The chart includes
everything except the AI models: Policy System, its databases and a login service (Authentik).

:::caution[Experimental]
This installation has not been tested on a production cluster. Do not rely on it for a real
deployment yet.
:::

## Use an agent safely

An agent can help you prepare, check and troubleshoot the installation. It must not handle secrets.
A prompt cannot guarantee that, so give the agent a login that cannot read them.

| The agent | You |
| --- | --- |
| Writes `values.yaml` | Create the certificate and AI key Secrets |
| Checks your answers against this page | Run `helm` |
| Reads pod status, events and logs | Create the owner link |

Never give the agent your administrator login. `helm` needs access to Secrets, so run it yourself.

### Create the agent's login

Run these commands as the cluster administrator, in a terminal the agent cannot use. They create a
login for the `policy-system` namespace with the Kubernetes `view` role, which cannot read Secrets or
run commands in pods.

```bash
kubectl create namespace policy-system
kubectl create serviceaccount install-agent --namespace policy-system
kubectl create rolebinding install-agent-view --namespace policy-system \
  --clusterrole=view --serviceaccount=policy-system:install-agent
```

Write the login to its own file, `agent.kubeconfig`. It expires after eight hours or less.

```bash
kubectl config view --raw --minify --flatten \
  -o jsonpath='{.clusters[0].cluster.certificate-authority-data}' | base64 -d > cluster-ca.crt
kubectl config set-cluster policy-system --kubeconfig=agent.kubeconfig \
  --server="$(kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}')" \
  --certificate-authority=cluster-ca.crt --embed-certs=true
kubectl config set-credentials install-agent --kubeconfig=agent.kubeconfig \
  --token="$(kubectl create token install-agent --namespace policy-system --duration=8h)"
kubectl config set-context agent --kubeconfig=agent.kubeconfig \
  --cluster=policy-system --user=install-agent --namespace=policy-system
kubectl config use-context agent --kubeconfig=agent.kubeconfig
```

If `cluster-ca.crt` is empty, leave out `--certificate-authority` and `--embed-certs`.

Check the login before you hand it over. Both commands must answer `no`:

```bash
kubectl --kubeconfig=agent.kubeconfig auth can-i get secrets
kubectl --kubeconfig=agent.kubeconfig auth can-i create pods --subresource=exec
```

### Start the agent

Run the agent where it cannot read your files: in a container, on another computer or as another
user. An agent that runs as you can read your administrator login in `~/.kube/config`. Give it only
`agent.kubeconfig`, then this prompt:

```text
Help me install Policy System by following this page:
https://raw.githubusercontent.com/mindovermachine-dev/policy-system/main/docs/content/install/server/index.md

Use only the Kubernetes login in agent.kubeconfig. It is read-only.
Ask me for the hostname, the owner's email address, the ingress class and the model names.
Write values.yaml for me, and check it against the page.
Tell me which commands to run, one step at a time. I run every command that changes the cluster.
Never ask me for a key, a password, a certificate key or the owner link. If I paste one by mistake,
tell me to replace it.
When something fails, use the pod status, events and logs to find the cause.
```

### Remove the agent's access

Do this after step 5 and before you create the owner link:

```bash
kubectl delete rolebinding install-agent-view --namespace policy-system
kubectl delete serviceaccount install-agent --namespace policy-system
```

## Before you start

You need:

- **A Kubernetes cluster** with a default storage class (or an existing class named in
  [`durableStorageClass.existingClassName`](../../reference/helm-values/#durable-storage)) and an NGINX or Traefik ingress controller.
  Other ingress controllers have not been tested. On a cluster with a Gateway instead, see
  [Use Gateway API](#use-gateway-api).
  To fill the credentials from a secret store, see [Use External Secrets](#use-external-secrets).
- **[kubectl](https://kubernetes.io/docs/tasks/tools/) and [Helm](https://helm.sh/docs/intro/install/)**,
  connected to the cluster.
- **A hostname**, such as `ps.example.com`, that points to the ingress controller. It must also
  work from inside the cluster.
- **A TLS certificate** for that hostname. If it comes from a private certificate authority, see
  [Use a private certificate authority](#use-a-private-certificate-authority).
- **Two Azure OpenAI model deployments**: a chat model (`gpt-5.4-mini`) and an embedding model
  (`text-embedding-3-large`). The cluster can run anywhere, but it must be able to reach Azure.
- **The email address of the owner.** This person becomes the first administrator.

## 1. Create a namespace

Skip this step if you already created it for an agent.

```bash
kubectl create namespace policy-system
```

:::note[More than one environment]
We recommend a separate cluster for production. If environments share a cluster, give each one its
own namespace, such as `policy-system-test`, and its own hostname, values file and Secrets.

To use another namespace, replace `policy-system` in every `--namespace` option on this page, in
`kubectl create namespace` and in `--serviceaccount`. Keep the Helm release name `policy-system`.
:::

## 2. Add the certificate

```bash
kubectl create secret tls policy-system-tls --namespace policy-system --cert=tls.crt --key=tls.key
```

If a private certificate authority issued the certificate, also
[add the certificate of the authority](#use-a-private-certificate-authority).

## 3. Add the AI model key

Enter the key when the terminal waits for it. It is not shown.

```bash
read -rs AZURE_API_KEY
```

```bash
kubectl create secret generic policy-system-llm --namespace policy-system \
  --from-literal=AZURE_API_KEY="$AZURE_API_KEY"
```

The address of your Azure OpenAI resource is not a secret. You set it in your values file in the next step.

## 4. Write your values file

Save this as `values.yaml`. Replace `ps.example.com` everywhere with your hostname, and
`owner@example.com` with the owner's email address.

```yaml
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
```

If you use a private certificate authority, add its
[`localCa` setting](#use-a-private-certificate-authority).

Change these if they differ on your side:

- `llm.azure.apiBase`: replace `<your-resource>` with the name of your Azure OpenAI resource.
- `ingress.className`: the class of your ingress controller.
- `llm.model` and `llm.embedModel`: the names of your Azure deployments. To use Ollama instead, see
  [Connect a language model](../language-model/).

The [values reference](../../reference/helm-values/)
lists every other setting.

## 5. Install

Keep the release name `policy-system`. Other names do not work.

```bash
helm upgrade --install policy-system oci://ghcr.io/mindovermachine-dev/charts/policy-system \
  --namespace policy-system --values values.yaml \
  --wait --wait-for-jobs --timeout 10m
```

If it fails, see which part is not ready:

```bash
kubectl get pods --namespace policy-system
```

Fix the cause and run the install command again. The passwords that the chart created are kept.

`context deadline exceeded` means that the installation took longer than 10 minutes, for example because
the images download slowly. Wait until the images are downloaded, then run the install command again.

:::danger[Uninstalling deletes your data]
`helm uninstall` also removes the storage claims that hold the databases. Make a
[backup](../../operate/backup/)
first.
:::

## 6. Register the owner's passkey

If you used an agent, [remove its access](#remove-the-agents-access) first.

Nobody can sign in yet. Create a link for the owner:

```bash
kubectl exec --namespace policy-system deploy/policy-system-ps-service -- \
  python -m ps_service.invitations.owner_link
```

The owner opens the link and registers a passkey. There is no password.

Keep the link secret: anyone who has it can register as the owner. It works once and expires after
30 minutes. Run the command again to get a new one.

## 7. Activate the owner account

The owner [sets up their own computer](../client/), then asks Claude:

```text
Use the ps-manage-access-roles skill to list the access roles.
```

This first request gives the owner the `SystemOwner` role. Nobody else can claim it.

## Use a private certificate authority

Policy System must trust the authority that issued your certificate. In step 2, add its
certificate to the cluster:

```bash
kubectl create secret generic policy-system-ca --namespace policy-system --from-file=ca.crt
```

In step 4, add this under `psService` in `values.yaml`:

```yaml
localCa:
  secretName: policy-system-ca
```

Every user's computer must trust the same authority.

## Use Gateway API

Use this when your cluster has a Gateway and no ingress controller. In step 4, replace the `ingress` block in `values.yaml` with:

```yaml
gatewayApi:
  enabled: true
  parentRef:
    name: <your-gateway>
    namespace: <gateway-namespace>
    listener: https
```

Replace `<your-gateway>` with the name of your Gateway and `<gateway-namespace>` with its namespace. Set `listener` to the name of its
HTTPS listener. Omit `namespace` if the Gateway is in `policy-system`.

The chart creates one `HTTPRoute` for PS Service and one for Authentik, both for the host of `psService.publicUrl`. The Gateway must
terminate TLS for that host. The [values reference](../../reference/helm-values/#gateway-api) lists the settings.

The repository installs the chart behind an Envoy Gateway on a kind cluster in CI. `deploy/kind-gateway/` holds the Gateway and the
values that it uses.

## Use External Secrets

Use this when the External Secrets Operator runs in your cluster and the credentials are in a secret store. You create the store and
one remote secret for each credential. In step 4, add this to `values.yaml`, and leave out `llm.azure.apiKey`:

```yaml
externalSecrets:
  enabled: true
  storeKind: ClusterSecretStore
  storeName: <your-store>
  remoteKeys:
    llmApiKey: <remote-key>
    psPostgresAdminPassword: <remote-key>
    psPostgresStatePassword: <remote-key>
    psPostgresSigningPassword: <remote-key>
    authentikApiToken: <remote-key>
    authentikSecretKey: <remote-key>
    authentikPostgresPassword: <remote-key>
```

Replace `<your-store>` with the name of your store, and set `storeKind` to `SecretStore` if it is namespaced. Replace each
`<remote-key>` with the key of that credential in the store.

The chart creates the `ExternalSecret` objects and none of the Secrets that would hold the credentials. Helm does not wait for the
operator, so the pods start once the operator has created the Secrets. If a remote key is empty, the install stops and names it. The
[values reference](../../reference/helm-values/#external-secrets) lists the settings and the Secret each one creates.

## Start from the non-Azure example

Use this on a cluster that is not Azure, with a Gateway and a secret store.

1. Copy `charts/policy-system/values-non-azure.yaml` and replace every `example.com` value and every name in it with your own.
2. Save the copy as `values.yaml`, and skip the rest of step 4.

The file uses an existing storage class, [Gateway API](#use-gateway-api) routes and [External Secrets](#use-external-secrets). It
renders no `Ingress` and no NodePort Service. The [values reference](../../reference/helm-values/#example-for-a-non-azure-cluster)
lists what it sets.

## Next steps

- [Invite your users](../../operate/access/#invite-a-user)
  and send each of them the server address and the [setup page](../client/).
- [Load regulations](../../use/regulations/).
  A new server is empty and cannot answer questions until you do.
- Plan [backups](../../operate/backup/)
  before you add your own content.
