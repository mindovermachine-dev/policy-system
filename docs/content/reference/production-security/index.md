---
title: Production security
description: What a production installation opens to the internet, and how its keys are protected.
---

This page is about a production installation, where the chart creates the Ingresses. For the evaluator, see
[Evaluator security](../evaluator-security/).

## What is exposed

PS Service and Authentik share one public hostname. With [the Azure script](../../install/azure/), it is
`https://<label>.<region>.cloudapp.azure.com`, with a certificate from Let's Encrypt. Each has an Ingress that routes only
the paths in a list. There is no rule for other paths.

| Surface | Public | Protection |
| --- | --- | --- |
| [Listed paths of PS Service](#public-paths-of-ps-service) | Yes | Every call needs a token from Authentik, except `/status`, `/enrolled`, `/.well-known/` and the approval pages |
| PS Service `/livez`, `/readyz`, `/metrics` and the interactive API documentation | **No** | Not routed. Reachable only inside the cluster. |
| [Listed paths of Authentik](#public-paths-of-authentik) | Yes | Authentik protects each flow itself, with a passkey or with a registration or recovery link |
| Authentik admin UI (`/auth/if/admin/`), admin and core APIs, invitation API and `/auth/if/user/` | **No** | Not routed. An administrator [uses a port-forward](../../operate/access/#open-the-authentik-admin-ui). |
| Link for the owner's passkey | Yes | Works once and expires. The deploy script creates it through a port-forward, not through the public address. |
| Calls from PS Service to the Authentik API | **No** | Use the address inside the cluster. Only the link to an invited user has the public address. |
| FalkorDB, PS Postgres and the Postgres of Authentik | **No** | ClusterIP only, behind NetworkPolicies |
| PS Service port 8000 inside the cluster | **No** | Behind a [NetworkPolicy](#network-policies) that admits only TCP 8000, from the sources in `psService.networkPolicy.ingressFrom` |

The ingress controller answers every other path with `404`. This was
[verified on ingress-nginx, not on AKS](../../install/#verification-status).

### Public paths of PS Service

The list is `charts/policy-system/files/ps-service-public-paths.txt`.

| Path | Serves | Needs a token |
| --- | --- | --- |
| `/status` | The status and version. A valid token adds the dependency detail. | No |
| `/enrolled` | The fixed page that a browser opens after a passkey is registered | No |
| `/.well-known/` | The login metadata for clients | No |
| `/catalog`, `/ingestions`, `/restorations`, `/exports`, `/change-checks`, `/near-misses` | The REST API | Yes |
| `/approvals` | The pages where a user signs an approval with a passkey. Each approval has its own secret code in the link. | No |
| `/mcp` | The MCP endpoint | Yes |

### Public paths of Authentik

The list is `charts/policy-system/files/authentik-public-paths.txt`.

| Path | Serves |
| --- | --- |
| `/auth/application/o/` | OIDC discovery, and the authorize, token, device and JWKS endpoints |
| `/auth/device` | The page for the code of `ps-cli auth login` |
| `/auth/flows/-/default/` | The redirects to the default flows |
| `/auth/if/flow/` | The login, registration and recovery pages |
| `/auth/api/v3/flows/executor/` | The API that runs the steps of those pages |
| `/auth/api/v3/root/config/` | The configuration of those pages |
| `/auth/api/v3/core/brands/current/` | The branding of those pages |
| `/auth/static/` | The JavaScript, CSS and images of those pages |

## Containers

Every container and init container that the chart owns runs with this security context:

| Field | Value |
| --- | --- |
| `allowPrivilegeEscalation` | `false` |
| `capabilities.drop` | `["ALL"]` |
| `readOnlyRootFilesystem` | `true` |
| `runAsNonRoot` | `true` |
| `seccompProfile.type` | `RuntimeDefault` |

Every pod that the chart owns sets `automountServiceAccountToken: false`, because none of them calls the Kubernetes API.

| Workload | User (uid/gid) | Writable paths |
| --- | --- | --- |
| PS Service and its init containers | `10001` | `/var/log/ps-service` and `/tmp` (emptyDir), `/ps-trust` (emptyDir, only with `psService.localCa.secretName`) |
| Provisioning Job | `10001` | `/var/log/ps-service` and `/tmp` (emptyDir) |
| FalkorDB | `999` | The data volume, `/tmp` (emptyDir), `/app/.data` (emptyDir, only with `falkordb.browser.enabled`) |
| PS Postgres, the Postgres of Authentik and their upgrade init containers | `70`, volume group `70` | The data volume, `/var/run/postgresql` and `/tmp` (emptyDir) |

The one exception is the init container `falkordb-data-owner` of FalkorDB. It runs as root with the capabilities
`CHOWN` and `DAC_READ_SEARCH` only, and gives every file on the FalkorDB volume to uid 999 before the server starts. Files
that an older, root-run FalkorDB image wrote are owned by root, and so is the `redis-data-*.rdb` directory that the
[move to Valkey](../../operate/upgrade-notes/#falkordb-data-from-redis) leaves. The image's own entrypoint would keep the
server running as root if it found them.

The Authentik server and worker come from the Authentik chart. They set the same fields except `readOnlyRootFilesystem`,
which the Authentik chart does not support. Their service-account token is set by the Authentik chart.

The guard `ps-service/tests/guardrails/test_chart_workloads.py` fails when a rendered container differs from this baseline
without an exception listed there.

## Network policies

| Pods | Admitted sources | Port |
| --- | --- | --- |
| PS Service | `psService.networkPolicy.ingressFrom`. Empty admits every source. | TCP 8000 |
| FalkorDB | The PS Service pods of the same release | TCP 6379 |
| PS Postgres | The PS Service pods and the provisioning Job of the same release | TCP 5432 |
| The Postgres of Authentik | The Authentik server and worker | TCP 5432 |

The chart cannot know where your ingress controller, Gateway or NodePort clients are, so the PS Service policy admits
every source by default. Set `psService.networkPolicy.ingressFrom` to narrow it, and include any metrics scraper, because
`/metrics` is on port 8000:

```yaml
psService:
  networkPolicy:
    ingressFrom:
      - namespaceSelector:
          matchLabels:
            kubernetes.io/metadata.name: ingress-nginx
```

No policy limits outgoing traffic. A cluster whose network plugin does not enforce NetworkPolicy, such as `kind`, ignores
all of them.

## Keys and tokens

| Item | Where it is | What it can do | Protection |
| --- | --- | --- | --- |
| Authentik API token | The Secret `policy-system-authentik-api-token` | Everything an administrator can do. It is the Authentik bootstrap token. | Anyone with `kubectl` access to the cluster can read it. The scripts never print it. It is never replaced automatically. |
| Link for the owner's passkey | Printed once by the deploy script | Register as the owner | Works once, and expires after 30 minutes by default |

No user has a password, and neither does the built-in user `akadmin`. For how login works and what happens without a passkey, see
[Registration, login and recovery](../identity-provider/#registration-login-and-recovery). For when Authentik refuses a user after
failed attempts, see [Failed logins](../../development/architecture/azure-deployment/#failed-logins).
