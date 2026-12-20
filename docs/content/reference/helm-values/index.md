---
title: Helm chart values
description: Every setting of the Policy System Helm chart, with its default and effect.
---

The defaults are those of `charts/policy-system/values.yaml`. Where a profile file sets another value, the tables give it as
*evaluator* for `values-eval.yaml` and *Azure* for `values-azure.yaml`. For the installation steps, see
[Install the server](../../install/server/).

The release name must be `policy-system`, because some defaults contain the names of Secrets and ConfigMaps as fixed text.

## Values files

Pass a profile file with `-f`, before your own values files. All files are in `charts/policy-system`.

| File | Purpose |
| --- | --- |
| `values.yaml` | The defaults of the chart, safe for production and for any cloud. An install with no `-f` file uses only this file. |
| `values-eval.yaml` | The evaluator on kind: the FalkorDB browser, the trusted proxy network of kind, and `isProductionProfile: false`. `scripts/deploy-ps-eval.sh` passes it. |
| `values-azure.yaml` | Production on Azure: Premium SSD storage classes and Authentik. `scripts/deploy-ps-prod.sh` passes it. |
| `values-non-azure.yaml` | An [example](#example-for-a-non-azure-cluster) for production on a cluster that is not Azure. Replace its example names with your own. |

## Values that the scripts set

`scripts/deploy-ps-eval.sh` and `scripts/deploy-ps-prod.sh` set these values. Without a script, you set them yourself.

| Key | Evaluator | Production |
| --- | --- | --- |
| `psService.publicUrl` | `https://<hostname>:30443` | `https://<hostname>` |
| `psService.auth.issuer` | `https://<hostname>:30443/auth/application/o/ps-cli/` | `https://<hostname>/auth/application/o/ps-cli/` |
| `psService.auth.audience` | `ps-cli` | `ps-cli` |
| `psService.auth.cliClientId` | `ps-cli` | `ps-cli` |
| `psService.auth.scopes` | `openid profile email offline_access` | `openid profile email offline_access` |
| `psService.authzBootstrapOwner.subject` | The email of the owner | The email of the owner |
| `psService.authzBootstrapOwner.issuer` | The same as `psService.auth.issuer` | The same as `psService.auth.issuer` |
| `psService.authentik.baseUrl` | `http://policy-system-authentik-server/auth` | `http://policy-system-authentik-server/auth` |
| `psService.authentik.publicUrl` | `https://<hostname>:30443/auth` | `https://<hostname>/auth` |
| `psService.authentikHostname` | The `--hostname`, by default `ps.test`. A name that ends in `.local` is rejected. | Not set |
| `psService.authentikHostAliasIP` | The cluster IP of the Service `policy-system-ingress-alias` | Not set |
| `psService.localCa.secretName` | `policy-system-local-ca` | Not set |
| `psService.localTestBypass.enabled` | `false` | Not set |
| `psService.passkeySigning.allowedOrigins` | `["https://<hostname>:30443"]` | Not set |
| `ingress.enabled` | `true` | `true` |
| `ingress.className` | `nginx` | `webapprouting.kubernetes.azure.com` |
| `ingress.annotations` | Not set | `cert-manager.io/cluster-issuer: letsencrypt-prod` |
| `ingress.tls.secretName` | `policy-system-local-tls` | `policy-system-ps-service-tls` |
| `llm.existingSecret` | `policy-system-llm-credentials` | `policy-system-llm-credentials` |
| `authentik.enabled` | `true` | `true`, from `values-azure.yaml` |

## General

| Key | Default | Effect |
| --- | --- | --- |
| `nameOverride` | `""` | Replaces the chart name in the names of resources. Cut to 63 characters. |
| `fullnameOverride` | `""` | Replaces the whole prefix of the names of resources. Cut to 63 characters. |
| `isProductionProfile` | `true`, evaluator `false` | Turns on the checks that apply to production only, such as refusing `psService.curatedSource.allowInsecureHttp`. Any value other than `true` or `false` stops the render. |

Do not set `isProductionProfile` to `false` on a production installation. That turns the checks off.

## PS Service

### Image, network and shutdown

| Key | Default | Effect |
| --- | --- | --- |
| `psService.image.repository` | `ghcr.io/mindovermachine-dev/ps-service` | Image of PS Service |
| `psService.image.tag` | `""` | Tag of the image. Empty uses the `appVersion` of the chart. |
| `psService.service.type` | `ClusterIP` | Type of the Service. With `ingress.enabled=true`, any other type stops the render. |
| `psService.service.nodePort` | `null` | Node port, used only when the type is `NodePort` |
| `psService.publicUrl` | `""` | `PS_PUBLIC_URL`: the [public address](#public-address) |
| `psService.maxRequestBodyBytes` | `104857600` | `PS_SERVICE_MAX_REQUEST_BODY_BYTES`: the [largest request body](../service-limits/#request-size), in bytes. Must be positive. |
| `psService.maxUpstreamResponseBytes` | `104857600` | `PS_SERVICE_MAX_UPSTREAM_RESPONSE_BYTES`: the [largest upstream response body](../service-limits/#request-size), in bytes. Must be a whole number, 1 or more. |
| `psService.gracefulShutdownSeconds` | `10` | `PS_SERVICE_GRACEFUL_SHUTDOWN_SECONDS`: how long PS Service waits for running requests after `SIGTERM`. `0` stops at once. |
| `psService.waitForPostgres.timeoutSeconds` | `300` | How long the `wait-for-postgres` init container waits for PS Postgres to accept connections before it fails |
| `psService.waitForFalkordb.timeoutSeconds` | `900` | How long the `wait-for-falkordb` init container waits for FalkorDB to answer as Valkey before it fails |
| `psService.networkPolicy.ingressFrom` | `[]` | Sources that the [NetworkPolicy of PS Service](../production-security/#network-policies) admits on TCP 8000, as NetworkPolicy `from` peers. Empty admits every source on that port. |
| `psService.forwardedAllowIps` | loopback and the private ranges | `PS_SERVICE_FORWARDED_ALLOW_IPS`: the peers whose `X-Forwarded-For` and `X-Forwarded-Proto` headers PS Service trusts, as a list of IP addresses and CIDR networks, or `["*"]`. See [Request rate](../service-limits/#request-rate). |
| `psService.rateLimit.windowSeconds` | `60` | `PS_SERVICE_RATE_LIMIT_WINDOW_SECONDS`: the time in which a rate limit refills completely. At least 1. |
| `psService.rateLimit.addressRequests` | `1200` | `PS_SERVICE_RATE_LIMIT_ADDRESS_REQUESTS`: the most requests from one client address per window. `0` turns it off. |
| `psService.rateLimit.principalRequests` | `600` | `PS_SERVICE_RATE_LIMIT_PRINCIPAL_REQUESTS`: the most read requests from one user per window. `0` turns it off. |
| `psService.rateLimit.principalCostlyRequests` | `120` | `PS_SERVICE_RATE_LIMIT_PRINCIPAL_COSTLY_REQUESTS`: the most other REST requests and `/mcp` requests from one user per window. `0` turns it off. |
| `psService.rateLimit.maxTrackedKeys` | `10000` | `PS_SERVICE_RATE_LIMIT_MAX_TRACKED_KEYS`: the most client addresses, or users per limit, tracked at once. At least 1. |

`/metrics` is anonymous and on the same port as the service. The chart Ingress never routes it, but a `NodePort` Service or
your own Ingress publishes it.

The `terminationGracePeriodSeconds` of the pod is `gracefulShutdownSeconds + 15 + 5`, so 30 by default. The 15 is the default
of `PS_SERVICE_SHUTDOWN_STOP_BUDGET_SECONDS`, the time for stopping the graph gateway, which is not a chart value. The 5 is a
margin for the process to exit.

### Public address

`psService.publicUrl` has the form `https://host[:port]`, without a path, query or fragment. PS Service publishes it in
`/.well-known/oauth-protected-resource` and in the `WWW-Authenticate` header of every `401`. No request header can change it.

| Situation | Result |
| --- | --- |
| Not set, and `psService.localTestBypass.enabled` is `false` | The chart does not render |
| `http://` | Accepted only with the local-test bypass |

### Login

The [identity provider page](../identity-provider/) explains these values.

| Key | Default | Effect |
| --- | --- | --- |
| `psService.auth.issuer` | `""` | `PS_AUTH_ISSUER`: the address of the OIDC issuer |
| `psService.auth.audience` | `""` | `PS_AUTH_AUDIENCE`: the audience that a token must have |
| `psService.auth.cliClientId` | `""` | `PS_AUTH_CLI_CLIENT_ID`: the client ID that PS Service advertises to clients |
| `psService.auth.scopes` | `""` | `PS_AUTH_SCOPES`: the scopes that a client requests, separated by spaces or commas |
| `psService.auth.discoveryRetryBudgetSeconds` | `300` | `PS_AUTH_DISCOVERY_RETRY_BUDGET_SECONDS`: how long PS Service [tries to reach the issuer](../service-limits/#identity-provider-at-startup) at startup. `0` means one attempt. |
| `psService.authzBootstrapOwner.subject` | `""` | `PS_AUTHZ_BOOTSTRAP_OWNER_SUBJECT`: the `sub` that can claim the `SystemOwner` role |
| `psService.authzBootstrapOwner.issuer` | `""` | `PS_AUTHZ_BOOTSTRAP_OWNER_ISSUER`: the `iss` that can claim the `SystemOwner` role |
| `psService.localTestBypass.enabled` | `false` | `PS_SERVICE_LOCAL_TEST_BYPASS`: turns login off. It does not work in a container, because the bypass refuses any host other than loopback and the image binds `0.0.0.0`. |
| `psService.passkeySigning.allowedOrigins` | `[]` | `PS_PASSKEYSIGNING_ALLOWED_ORIGINS`: the [addresses of the approval page](../service-limits/#approval-addresses), as `scheme://host[:port]`. Set it when the instance can be reached under more than one name. |

While the bypass is off, the chart does not render without the issuer, the audience, and the subject and issuer of the
bootstrap owner. The message names the missing values.

### Connection to Authentik

| Key | Default | Effect |
| --- | --- | --- |
| `psService.authentik.baseUrl` | `https://authentik.example.com` | `PS_AUTHENTIK_BASE_URL`: the address at which PS Service calls the Authentik API to invite users |
| `psService.authentik.publicUrl` | `""` | `PS_AUTHENTIK_PUBLIC_URL`: the address in the link that an invited user gets. Empty uses `baseUrl`. |
| `psService.authentik.existingSecret` | `""` | Your own Secret with the Authentik API token, in the key `PS_AUTHENTIK_API_TOKEN`. Empty uses a generated token of 64 characters, in the Secret `policy-system-authentik-api-token`. |
| `psService.authentikHostname` | `""` | A hostname that the PS Service pod resolves to `authentikHostAliasIP`. Both must be set. |
| `psService.authentikHostAliasIP` | `""` | The address for `authentikHostname` |
| `psService.localCa.secretName` | `""` | A Secret with a CA certificate in the key `ca.crt`. PS Service then trusts it as well as the CAs of the system. |

If you set `psService.authentik.existingSecret` while `authentik.enabled` is `true`, also use that Secret for
`AUTHENTIK_BOOTSTRAP_TOKEN` in `authentik.server.env` and `authentik.worker.env`. Otherwise the chart does not render.

The host alias lets the evaluator's PS Service reach Authentik at the same address as a browser.

### Queries, ingestion and merging

| Key | Default | Effect |
| --- | --- | --- |
| `psService.query.timeoutMs` | `5000` | `PS_QUERY_TIMEOUT_MS`: time limit for one Cypher query, in milliseconds. At least 1. |
| `psService.query.rowCap` | `1000` | `PS_QUERY_ROW_CAP`: the most rows that one Cypher query returns. The result is then marked as truncated. At least 1. |
| `psService.ingestionRuns.maxInFlight` | `1` | `PS_INGESTIONRUNS_MAX_IN_FLIGHT`: the most ingestions at the same time. Another one is refused until a run finishes. At least 1. |
| `psService.curatedSource.url` | `""` | `PS_CURATEDSOURCE_URL`: the base address of the curated content. Empty uses the public content. |
| `psService.curatedSource.allowInsecureHttp` | `false` | `PS_CURATEDSOURCE_ALLOW_INSECURE_HTTP`: accepts `http://` in `curatedSource.url`. Refused in production. |
| `psService.companyMerge.capabilityMergeThreshold` | `0.59` | `PS_COMPANYMERGE_CAPABILITY_MERGE_THRESHOLD`: the similarity from which two Capabilities are merged |
| `psService.companyMerge.capabilityReviewThreshold` | `0.43` | `PS_COMPANYMERGE_CAPABILITY_REVIEW_THRESHOLD`: the similarity from which two Capabilities become a near miss. Not higher than the merge threshold. `0.0` reports every pair. |
| `psService.companyMerge.roleReviewThreshold` | `0.80` | `PS_COMPANYMERGE_ROLE_REVIEW_THRESHOLD`: the similarity from which two Roles of one instrument become a near miss. `0.0` reports every pair. Provisional. |
| `psService.graphGateway.driftCheckIntervalSeconds` | `3600` | `PS_GRAPHGATEWAY_DRIFT_CHECK_INTERVAL_SECONDS`: the time between two checks for [changes made outside PS Service](../../operate/graphs/). `0` turns the check off. |

- `psService.query.timeoutMs` must be shorter than `PS_FALKORDB_SOCKET_TIMEOUT_SECONDS`, which is 30 s by default. A value of
  30000 or more renders, but PS Service does not start. See [Service limits](../service-limits/#which-timeout-to-change).
- `psService.query.timeoutMs`, `psService.query.rowCap`, `psService.ingestionRuns.maxInFlight` and
  `psService.gracefulShutdownSeconds` must be whole numbers without quotes. Anything else stops the render.
- `psService.ingestionRuns.maxInFlight` counts per process. It assumes one replica, which the chart sets.
- The `psService.rateLimit.*` values must be whole numbers without quotes, and they count per process too.
- Never put credentials in `psService.curatedSource.url`. It is stored as plain text in the Deployment.
- To choose the thresholds, see
  [The near-miss list is too long, or a duplicate is missing](../../operate/troubleshooting/#the-near-miss-list-is-too-long-or-a-duplicate-is-missing).

### Resources and probes

| Key | Default |
| --- | --- |
| `psService.resources.requests.cpu` | `500m` |
| `psService.resources.requests.memory` | `512Mi` |
| `psService.resources.limits.cpu` | `2` |
| `psService.resources.limits.memory` | `2Gi` |
| `psService.probes.startup.timeoutSeconds` / `psService.probes.startup.periodSeconds` | `5` / `10` |
| `psService.probes.readiness.timeoutSeconds` / `psService.probes.readiness.periodSeconds` / `psService.probes.readiness.failureThreshold` | `5` / `15` / `5` |
| `psService.probes.liveness.timeoutSeconds` / `psService.probes.liveness.periodSeconds` / `psService.probes.liveness.failureThreshold` | `5` / `15` / `5` |

- The resources are a starting point and not measured. Change them one key at a time, because `psService.resources` cannot be
  `null`.
- The readiness probe calls `/readyz`. The startup and liveness probes call `/livez`.
- `PS_SERVICE_READY_REPROBE_DEADLINE_SECONDS` (3 s) must stay below the `timeoutSeconds` of the readiness probe.
- The failure threshold of the startup probe is calculated: `psService.auth.discoveryRetryBudgetSeconds` plus 90, divided by
  `periodSeconds` and rounded up. With the defaults, PS Service has 390 s to start.

## Ingress

| Key | Default | Effect |
| --- | --- | --- |
| `ingress.enabled` | `false` | Creates an Ingress for PS Service and, with `authentik.enabled`, one for Authentik. Both use the host of `psService.publicUrl`, which must be set. |
| `ingress.className` | `""` | Class of both Ingresses. Empty uses the default class of the cluster. |
| `ingress.annotations` | `{}` | Annotations of the PS Service Ingress only |
| `ingress.tls.secretName` | `""` | Secret with the certificate of the host. Empty creates no `tls` block. The Authentik Ingress never has one, because it shares the host. |

- If you set `nginx.ingress.kubernetes.io/proxy-body-size` in `ingress.annotations`, the chart does not render. Set
  `psService.maxRequestBodyBytes` instead.
- The Ingresses route only the paths in `files/ps-service-public-paths.txt` and `files/authentik-public-paths.txt` of the chart.

## Gateway API

Use this instead of [Ingress](#ingress) on a cluster with a Gateway. You create the Gateway, its listener and its certificate.

| Key | Default | Effect |
| --- | --- | --- |
| `gatewayApi.enabled` | `false` | Creates an `HTTPRoute` for PS Service and, with `authentik.enabled`, one for Authentik. Both match the host of `psService.publicUrl`, which must be set. |
| `gatewayApi.parentRef.name` | `""` | Name of the Gateway. Required when `gatewayApi.enabled=true`. |
| `gatewayApi.parentRef.namespace` | `""` | Namespace of the Gateway. Empty sets no namespace, so the Gateway is in the release namespace. |
| `gatewayApi.parentRef.listener` | `""` | Listener of the Gateway, set as `sectionName`. Empty attaches to every listener that accepts the route. |

- The routes use `PathPrefix` matches for only the paths in `files/ps-service-public-paths.txt` and `files/authentik-public-paths.txt` of the
  chart. No route matches `/metrics`.
- With `gatewayApi.enabled=true`, any `psService.service.type` other than `ClusterIP` stops the render.
- A missing `gatewayApi.parentRef.name` or `psService.publicUrl` stops the render with a message that names the value.

## External Secrets

Use this to fill the credential Secrets from a secret store through the External Secrets Operator. You install the operator and create
the store and the remote secrets.

| Key | Default | Effect |
| --- | --- | --- |
| `externalSecrets.enabled` | `false` | Creates the `ExternalSecret` objects below and no chart-generated Secret for any credential. |
| `externalSecrets.storeKind` | `""` | `SecretStore` or `ClusterSecretStore`. Required when enabled. |
| `externalSecrets.storeName` | `""` | Name of the store. Required when enabled. |
| `externalSecrets.refreshInterval` | `1h` | How often the operator reads the remote keys again. |
| `externalSecrets.remoteProperty` | `""` | Property read in every remote key. Empty reads the whole value. Set it for a Vault or OpenBao (KV v2) store, for example to `value`, or each Secret gets the whole entry as JSON. |
| `externalSecrets.remoteKeys.llmApiKey` | `""` | Remote key of `AZURE_API_KEY`. Required with `llm.provider` `azure`. |
| `externalSecrets.remoteKeys.psPostgresAdminPassword` | `""` | Remote key of `POSTGRES_PASSWORD`. |
| `externalSecrets.remoteKeys.psPostgresStatePassword` | `""` | Remote key of `PS_STATE_POSTGRES_PASSWORD`. |
| `externalSecrets.remoteKeys.psPostgresSigningPassword` | `""` | Remote key of `PS_PASSKEYSIGNING_POSTGRES_PASSWORD`. |
| `externalSecrets.remoteKeys.authentikApiToken` | `""` | Remote key of `PS_AUTHENTIK_API_TOKEN`. |
| `externalSecrets.remoteKeys.authentikSecretKey` | `""` | Remote key of `AUTHENTIK_SECRET_KEY`. Required with `authentik.enabled`. |
| `externalSecrets.remoteKeys.authentikPostgresPassword` | `""` | Remote key of `AUTHENTIK_POSTGRESQL__PASSWORD`. Required with `authentik.enabled`. |

- Each `ExternalSecret` creates the Secret that the matching `existingSecret` value names: `llm.existingSecret`,
  `psPostgres.admin.existingSecret`, `psPostgres.state.existingSecret`, `psPostgres.signing.existingSecret`,
  `psService.authentik.existingSecret` and `authentik.credentialsExistingSecret`. An empty value uses the chart's default name.
- Credentials that share a Secret share one `ExternalSecret`. The two Authentik credentials always do.
- A credential in use with an empty remote key stops the render with a message that names the `externalSecrets.remoteKeys` value.
  An invalid `externalSecrets.storeKind` or an empty `externalSecrets.storeName` also stops it.

## Example for a non-Azure cluster

`charts/policy-system/values-non-azure.yaml` is an example file for a cluster that is not Azure. Use it as the base of your values file, and replace
the example names with your own.

| Key | Value in the example | Effect |
| --- | --- | --- |
| `durableStorageClass.existingClassName` | `standard` | The three volumes use an existing storage class, so no storage class is rendered. |
| `gatewayApi.enabled` | `true` | Routes through a Gateway, so no `Ingress` is rendered. |
| `externalSecrets.enabled` | `true` | Every credential comes from a secret store. |
| `falkordb.browser.enabled` | `false` | No NodePort Service is rendered. |

The `trunk-worthy` check `chart-non-azure` renders the file and validates the routes and the `ExternalSecret` objects against the
schemas in `deploy/schemas`.

## Language model

For the steps, see [Connect a language model](../../install/language-model/).

| Key | Default | Effect |
| --- | --- | --- |
| `llm.provider` | `azure` | The provider: `azure` or `ollama` |
| `llm.model` | `""` | Name of the chat model. Empty uses `gpt-5.4-mini` for `azure` and `phi3:mini` for `ollama`. |
| `llm.embedModel` | `""` | Name of the embedding model. Empty uses `text-embedding-3-large` for `azure` and `nomic-embed-text` for `ollama`. |
| `llm.existingSecret` | `""` | Your own Secret with the Azure API key, in the key `AZURE_API_KEY`. It replaces `llm.azure.apiKey`. |
| `llm.azure.apiKey` | `""` | Azure API key. The chart stores it in a Secret with the key `AZURE_API_KEY`. |
| `llm.azure.apiBase` | `""` | `AZURE_API_BASE`: address of the Azure resource. Set on the PS Service pod from the value. |
| `llm.azure.apiVersion` | `preview` | `AZURE_API_VERSION`: version of the Azure API. Set on the PS Service pod from the value. |
| `llm.ollama.apiBase` | `http://host.containers.internal:11434` | `OLLAMA_API_BASE`: address of Ollama. Used only with `ollama`. |
| `psService.ollamaHostGatewayIP` | `""` | The address that the pod uses for `host.containers.internal`. Used only with `ollama`. |

- With `azure`, the chart does not render without `llm.existingSecret` or `llm.azure.apiKey`. It also does not render with an empty `llm.azure.apiBase`, and the message names that value.
- The Secret holds only the key. The address and the version are settings, so they never go in the Secret.
- Give `llm.model` and `llm.embedModel` without the provider. The chart adds it, so `PS_LLMINTERFACE_MODEL` is
  `azure/gpt-5.4-mini` and `PS_LLMINTERFACE_EMBED_MODEL` is `azure/text-embedding-3-large`.
- Put quotes around a name that YAML reads as a number or boolean, or use `--set-string`. Otherwise the chart treats it as
  empty.
- Never save a key in a file that you commit. The chart stores `llm.azure.apiKey` in a Kubernetes Secret.

## FalkorDB

| Key | Default | Effect |
| --- | --- | --- |
| `falkordb.image.repository` / `falkordb.image.tag` | `falkordb/falkordb` / `6.4.0` | Image of FalkorDB |
| `falkordb.persistence.enabled` | `true` | Keeps the graph on a volume. With `false`, the graph is in the pod only. |
| `falkordb.persistence.storageClassName` | `""` | Storage class of the volume. Empty uses the default of the cluster. |
| `falkordb.persistence.durableStorageClass.enabled` | `false`, Azure `true` | Uses a [durable storage class](#durable-storage) instead |
| `falkordb.browser.enabled` | `false`, evaluator `true` | Starts the FalkorDB Browser in the FalkorDB container and creates a NodePort Service for it |
| `falkordb.browser.nodePort` | `30300` | Node port of the FalkorDB Browser. The evaluator cluster maps it to port `3001` of the host. |
| `falkordb.resources` | Requests `cpu: 100m`, `memory: 256Mi`. Limits `memory: 1Gi`. | [Resources](#resources-of-the-other-containers) of the container |
| `falkordb.probes.startup.timeoutSeconds` / `falkordb.probes.startup.periodSeconds` / `falkordb.probes.startup.failureThreshold` | `5` / `10` / `90` | Startup probe. FalkorDB has 15 minutes to load its data. |
| `falkordb.probes.readiness.timeoutSeconds` / `falkordb.probes.readiness.periodSeconds` / `falkordb.probes.readiness.failureThreshold` | `5` / `10` / `3` | Readiness probe |
| `falkordb.probes.liveness.timeoutSeconds` / `falkordb.probes.liveness.periodSeconds` / `falkordb.probes.liveness.failureThreshold` | `5` / `15` / `5` | Liveness probe. It restarts FalkorDB after about 75 s without an answer. |

- PS Service rebuilds the graph from the mutation log in PS Postgres, so no data is lost without the volume. The volume only
  avoids a replay at startup.
- All three probes run `redis-cli ping` and need the answer `PONG`. While FalkorDB loads its data, it answers `LOADING`.
- For a large graph, raise `falkordb.resources` and the `failureThreshold` of the startup probe.

## PS Postgres

One server holds the databases `ps_state` and `ps_signing`. It is separate from the Postgres of Authentik and always installed.
See [What PS Postgres holds](../../operate/backup/#what-ps-postgres-holds).

### Server, databases and volume

| Key | Default | Effect |
| --- | --- | --- |
| `psPostgres.image.repository` / `psPostgres.image.tag` | `postgres` / `19-alpine` | Image of Postgres. See [Postgres 16 data](../../operate/upgrade-notes/#postgres-16-data) before you change the tag. |
| `psPostgres.majorUpgrade.enabled` | `true` | Converts data of an older major version before the server starts |
| `psPostgres.majorUpgrade.fromImage.repository` / `psPostgres.majorUpgrade.fromImage.tag` | `postgres` / `16-alpine` | Image that reads the old data. Data of any other older version is refused. |
| `psPostgres.admin.user` | `postgres_admin` | Superuser, used by the Postgres container and the provisioning Job. PS Service never gets its password. |
| `psPostgres.state.database` / `psPostgres.state.user` | `ps_state` / `ps_state` | `PS_STATE_POSTGRES_DATABASE` and `PS_STATE_POSTGRES_USER`: the state database and its role |
| `psPostgres.state.graphOwnerRole` | `ps_state_graph_owner` | Role that owns the `graph_log` tables and the `audit_log` schema. It cannot log in, and `ps_state` is not a member. Never use the name of the state role. |
| `psPostgres.signing.database` / `psPostgres.signing.user` | `ps_signing` / `ps_signing` | `PS_PASSKEYSIGNING_POSTGRES_DATABASE` and `PS_PASSKEYSIGNING_POSTGRES_USER`: the signing database and its role |
| `psPostgres.persistence.size` | `10Gi` | Size of the volume |
| `psPostgres.persistence.storageClassName` | `""` | Storage class of the volume. Empty uses the default of the cluster. |
| `psPostgres.persistence.durableStorageClass.enabled` | `false`, Azure `true` | Uses a [durable storage class](#durable-storage) instead |
| `psPostgres.resources` | Requests `cpu: 100m`, `memory: 256Mi`. Limits `memory: 512Mi`. | [Resources](#resources-of-the-other-containers) of the container |
| `psPostgres.probes.readiness.timeoutSeconds` / `psPostgres.probes.readiness.periodSeconds` / `psPostgres.probes.readiness.failureThreshold` | `5` / `5` / `6` | [Readiness probe](#postgres-probes) |

The roles and databases are created only when the volume is empty. Each role can connect to its own database only.

### Passwords

| Key | Default | Effect |
| --- | --- | --- |
| `psPostgres.admin.existingSecret` / `psPostgres.state.existingSecret` / `psPostgres.signing.existingSecret` | `""` | Your own Secrets. Empty uses a generated password that is kept on upgrade. To [restore](../../operate/restore/) a backup, you need the three passwords that belong to it, in Secrets with a different name from the generated ones. |

| Secret for | Required key | Generated Secret |
| --- | --- | --- |
| `psPostgres.admin` | `POSTGRES_PASSWORD` | `policy-system-ps-postgres-admin-credentials` |
| `psPostgres.state` | `PS_STATE_POSTGRES_PASSWORD` | `policy-system-ps-postgres-state-credentials` |
| `psPostgres.signing` | `PS_PASSKEYSIGNING_POSTGRES_PASSWORD` | `policy-system-ps-postgres-signing-credentials` |

- When a value is set, Helm removes the generated Secret. That is why your Secret needs another name.
- Keep a copy of all three passwords outside the cluster, and not in the backup file.
- A change to a Secret does not change the password of an existing role. Run `ALTER ROLE` for that.

### Provisioning Job

The Job `ps-state-provision` prepares the state database on every installation and upgrade.

| Key | Default | Effect |
| --- | --- | --- |
| `psPostgres.provisioning.enabled` | `true` | Creates the Job. With `false`, run `python -m ps_service.graph_gateway.provision` yourself. PS Service does not start until the tables exist. |
| `psPostgres.provisioning.backoffLimit` / `psPostgres.provisioning.connectTimeoutSeconds` / `psPostgres.provisioning.activeDeadlineSeconds` | `3` / `120` / `900` | Number of retries, how long one attempt waits for Postgres, and the time limit of the Job, in seconds |
| `psPostgres.provisioning.resources` | Requests `cpu: 100m`, `memory: 128Mi`. Limits `memory: 256Mi`. | [Resources](#resources-of-the-other-containers) of the Job |

- If `(backoffLimit + 1) * connectTimeoutSeconds` is more than `activeDeadlineSeconds`, the chart does not render.
- Pass `--wait --wait-for-jobs` to every upgrade, so that a failed Job makes the upgrade fail.

The command reads these variables. PS Service ignores all but the `PS_STATE_POSTGRES_*` ones.

| Variable | Set by the chart from |
| --- | --- |
| `PS_STATE_POSTGRES_HOST`, `PS_STATE_POSTGRES_PORT` | The Service of PS Postgres |
| `PS_STATE_POSTGRES_DATABASE`, `PS_STATE_POSTGRES_USER` | `psPostgres.state` |
| `PS_STATE_GRAPH_OWNER_ROLE` | `psPostgres.state.graphOwnerRole` |
| `PS_STATE_ADMIN_POSTGRES_USER` | `psPostgres.admin.user` |
| `PS_STATE_ADMIN_POSTGRES_PASSWORD` | The admin Secret |
| `PS_STATE_PROVISION_CONNECT_TIMEOUT_SECONDS` | `psPostgres.provisioning.connectTimeoutSeconds` |
| `PS_STATE_PROVISION_LOCK_TIMEOUT_SECONDS` | Not set. How long the command waits for another migration to finish, by default `60` seconds. |

## Authentik

Keys under `authentik` that are not listed here go to the
[Authentik chart](https://github.com/goauthentik/helm).

### Authentik server and worker

| Key | Default | Effect |
| --- | --- | --- |
| `authentik.enabled` | `false`, Azure `true` | Installs Authentik |
| `authentik.blueprints.configMaps` | `["policy-system-authentik-blueprint"]` | Loads the [configuration that Policy System needs](../identity-provider/#the-bundled-authentik) |
| `authentik.global.env` | `AUTHENTIK_WEB__PATH=/auth/`, evaluator also `AUTHENTIK_LISTEN__TRUSTED_PROXY_CIDRS=10.244.0.0/16` | Serves Authentik under `/auth/`, and names the network whose forwarding headers Authentik trusts. `10.244.0.0/16` is the pod network of kind. Without it, Authentik uses its own default. |
| `authentik.global.envFrom` | The ConfigMap `policy-system-authentik-settings` | Gives the Authentik pods the [settings of their database](#credentials-of-authentik) |
| `authentik.server.env` / `authentik.worker.env` | `AUTHENTIK_BOOTSTRAP_TOKEN`, from the Secret `policy-system-authentik-api-token` | Gives Authentik the API token that PS Service uses. Authentik reads it only on the first start. |
| `authentik.server.service.type` | `ClusterIP` | Type of the Authentik Service |
| `authentik.server.resources` | Requests `cpu: 100m`, `memory: 768Mi`. Limits `memory: 1Gi`. | [Resources](#resources-of-the-other-containers) of the server |
| `authentik.worker.resources` | Requests `cpu: 100m`, `memory: 512Mi`. Limits `memory: 512Mi`. | [Resources](#resources-of-the-other-containers) of the worker |
| `authentik.server.securityContext` / `authentik.worker.securityContext` | `runAsNonRoot: true`, `seccompProfile.type: RuntimeDefault` | Pod security context of the server and the worker |
| `authentik.server.containerSecurityContext` / `authentik.worker.containerSecurityContext` | No privilege escalation, all capabilities dropped, `runAsNonRoot: true`, `seccompProfile.type: RuntimeDefault` | [Container security context](../production-security/#containers) of the server and the worker |

Helm replaces a list and does not merge it. If you set `authentik.global.env`, include `AUTHENTIK_WEB__PATH`. If you set `authentik.global.envFrom`, include the ConfigMap `policy-system-authentik-settings`.

### Credentials of Authentik

| Key | Default | Effect |
| --- | --- | --- |
| `authentik.credentialsExistingSecret` | `""` | Your own Secret with the secret key and database password of Authentik. Empty uses generated values that are kept on upgrade. |
| `authentik.authentik.existingSecret.secretName` | `policy-system-authentik-credentials` | The Secret that the Authentik pods read. Never leave it empty. |

To use your own Secret, set both values to its name. If they differ, the chart does not render. The Secret needs these keys only:

| Key in the Secret | Value |
| --- | --- |
| `AUTHENTIK_SECRET_KEY` | The secret key |
| `AUTHENTIK_POSTGRESQL__PASSWORD` | The database password |

The settings of the database are not in the Secret. The chart renders them into the ConfigMap `policy-system-authentik-settings`, from the release name and `authentik.postgres.user` and `authentik.postgres.database`. The Authentik pods read it through `authentik.global.envFrom`. For the release `policy-system` and the default values:

| Variable | Value |
| --- | --- |
| `AUTHENTIK_POSTGRESQL__HOST` | `policy-system-authentik-postgres` |
| `AUTHENTIK_POSTGRESQL__PORT` | `5432` |
| `AUTHENTIK_POSTGRESQL__USER` | `authentik` |
| `AUTHENTIK_POSTGRESQL__NAME` | `authentik` |

### Postgres of Authentik

| Key | Default | Effect |
| --- | --- | --- |
| `authentik.postgres.image.repository` / `authentik.postgres.image.tag` | `postgres` / `19-alpine` | Image of Postgres. See [Postgres 16 data](../../operate/upgrade-notes/#postgres-16-data) before you change the tag. |
| `authentik.postgres.majorUpgrade.enabled` | `true` | Converts data of an older major version before the server starts |
| `authentik.postgres.majorUpgrade.fromImage.repository` / `authentik.postgres.majorUpgrade.fromImage.tag` | `postgres` / `16-alpine` | Image that reads the old data. Data of any other older version is refused. |
| `authentik.postgres.database` / `authentik.postgres.user` | `authentik` / `authentik` | Database and role |
| `authentik.postgres.persistence.size` | `10Gi` | Size of the volume |
| `authentik.postgres.persistence.storageClassName` | `""` | Storage class of the volume. Empty uses the default of the cluster. |
| `authentik.postgres.persistence.durableStorageClass.enabled` | `false`, Azure `true` | Uses a [durable storage class](#durable-storage) instead |
| `authentik.postgres.resources` | Requests `cpu: 50m`, `memory: 256Mi`. Limits `memory: 512Mi`. | [Resources](#resources-of-the-other-containers) of the container |
| `authentik.postgres.probes.readiness.timeoutSeconds` / `authentik.postgres.probes.readiness.periodSeconds` / `authentik.postgres.probes.readiness.failureThreshold` | `5` / `5` / `6` | [Readiness probe](#postgres-probes) |
| `authentik.postgresql.enabled` | `false` | Installs the Postgres of the Authentik chart. Keep it off, because Policy System brings its own. |
| `authentik.authentik.postgresql.host` / `authentik.authentik.postgresql.port` / `authentik.authentik.postgresql.name` / `authentik.authentik.postgresql.user` | `""` / `5432` / `""` / `""`, Azure `policy-system-authentik-postgres` / `5432` / `authentik` / `authentik` | No effect. Authentik gets its connection from the credentials Secret. |

## Durable storage

The `durableStorageClass.enabled` value of PS Postgres, FalkorDB and Authentik Postgres creates a storage class that keeps the
disk when the volume claim is deleted (`Retain`). While it is enabled, the `storageClassName` beside it has no effect. The
top-level `durableStorageClass` values below apply to all three.

| Value | Default | Effect |
| --- | --- | --- |
| `durableStorageClass.existingClassName` | `""` | Name of an existing storage class. When set, no storage class is rendered and the three volume claims name it. |
| `durableStorageClass.provisioner` | `""`, Azure `disk.csi.azure.com` | Provisioner of the rendered storage classes. Required when a `durableStorageClass` is enabled and `existingClassName` is empty. |
| `durableStorageClass.parameters` | `{}`, Azure `skuName: Premium_LRS` | Parameters of the rendered storage classes |

## Resources of the other containers

This applies to every container except PS Service.

- Only memory has a limit. A container that uses more is stopped with `OOMKilled` and starts again.
- The values of `authentik.server` and `authentik.postgres` are based on a measurement. The others are a starting point.
- To run without requests and limits, set the key to `null`. An empty map (`{}`) has no effect, because Helm merges it with the
  default.

## Postgres probes

Both Postgres servers have only a readiness probe, which runs `pg_isready` over TCP. There is no startup or liveness probe,
because stopping Postgres during its first start or a recovery can damage the data or repeat the recovery without end. If
Postgres does not start, its pod stays unready and `helm upgrade --wait` fails.
