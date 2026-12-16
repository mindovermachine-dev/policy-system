---
title: Evaluator security
description: What the evaluator exposes, the risks that remain and how its keys are protected.
---

This page is about the [evaluator](../../get-started/evaluate/), not a production installation.

## What is exposed

One ingress controller (ingress-nginx) is open to the network on purpose, so that other machines can
log in. It serves PS Service and the allowlisted Authentik login paths on one port.

| Listener | Address | Reachable by | What it serves |
| --- | --- | --- | --- |
| Ingress controller over HTTPS | Host port `30443` on **all interfaces** (`0.0.0.0`) | Anyone who can reach port `30443` of the server. On a shared LAN, everyone on the LAN. | PS Service (REST and MCP) and the allowlisted Authentik login paths |
| Authentik | ClusterIP only | Pods in the cluster only | The login service. The deploy script reaches its API through a loopback `kubectl port-forward`. |
| PS Service | ClusterIP only | Pods in the cluster, and clients through the ingress controller | The REST API and the MCP endpoint |
| FalkorDB Browser | `127.0.0.1:3001` | The server only | The graph explorer UI. Authentik does not protect it. |
| FalkorDB (Redis) | ClusterIP only | Pods in the cluster only | The graph database |

To limit access to your own machine, block port `30443` from the LAN with the host firewall.

The controller answers any path or host that the Ingress does not list with `404`. That includes
`/metrics` of PS Service and the Authentik admin UI, which is
[reached by port-forward only](https://github.com/mindovermachine-dev/policy-system/blob/main/docs/artifacts/operations-guide.md#reaching-the-authentik-admin-ui-evaluator).

## Transport

| Subject | Behaviour |
| --- | --- |
| Certificate | Issued by the local CA and stored in the Secret `policy-system-local-tls` |
| Cookies | Passed through as Authentik sets them. The controller adds no cookie flags. |
| HSTS | No header is sent, because the certificate comes from a local CA |
| Encoded paths | A path that normalises into an allowlisted path, for example through a percent-encoded dot or slash, is forwarded as the normalised path. A path that leaves the allowlist gets `404`. |

## Accepted risks

These risks remain on a shared LAN:

- **A rogue host on the LAN.** Anyone who can reach port `30443` can attempt logins and probe the
  allowlisted paths (`charts/policy-system/files/authentik-public-paths.txt`). Every PS Service call
  still needs a bearer token that Authentik issued.
- **Device-code phishing.** A user can be tricked into approving a device code that an attacker
  started. Approve a code only when you started the login yourself.
- **One shared origin.** PS Service and the Authentik login pages have the same origin, so a script
  injected into one can read what the other sets for that origin.
- **MCP and DNS rebinding.** The MCP endpoint is protected by its bearer token alone.
- **Cluster access.** Anyone with `kubectl` access to the cluster can read the certificate's private
  key and the [Authentik API token](#keys-and-tokens).

The Authentik admin UI and API are not in the allowlist, so the Ingress has no rule for them.

## Approval-page names

Approval pages only work on `https://<hostname>:30443`, where `<hostname>` is the name given to
`--hostname` (`ps.test` by default). The machine must map that name and trust the CA.

| Subject | Value |
| --- | --- |
| Setting | `psService.passkeySigning.allowedOrigins`, set by the deploy script to `https://<hostname>:30443` |
| WebAuthn relying party | That origin. The `rp_id` is the hostname. |
| A POST to `/approvals/<id>/...` on any other `Host` | Answered `421` |
| Approval links | Built from the `Host` of the request that created them |

A client that reached PS Service under another name gets a link that answers `421`. Open it on
`https://<hostname>:30443` instead.

## The exposure check

`scripts/deploy-ps-eval.sh` stops before any cluster call when an interface of the machine has a public
address. `scripts/deploy-ps-eval.sh --check-exposure` runs only that check.

| Address | Result |
| --- | --- |
| Loopback | Passes |
| Private: `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `fc00::/7` | Passes |
| Link-local: `169.254.0.0/16`, `fe80::/10` | Passes |
| Everything else, including a VPN address in `100.64.0.0/10` | Fails |
| Unknown, because `ip` and `ifconfig` are both missing | Fails |

`--allow-public-host` accepts the exposure. A machine with a public address needs the option on both
calls: `--check-exposure --allow-public-host` in the check, and `--allow-public-host` on the deploy
script.

## Keys and tokens

| Item | Where it is | What it can do | Protection |
| --- | --- | --- | --- |
| `ca.key`, the CA's private key | The state directory on the server, by default `~/.config/policy-system/eval-tls` | Create a certificate only for the evaluator hostname and its subdomains, and only for TLS server authentication. The CA has a critical name constraint. | Keep it on the server with owner-only permissions. Never copy it. Share `ca.pem` only. |
| Certificate's private key | The Secret `policy-system-local-tls`, and the state directory on the server | Serve HTTPS for the evaluator hostname | Anyone with `kubectl` access to the cluster can read it. |
| Authentik API token | The Secret `policy-system-authentik-api-token` | Everything an administrator can do. It is the Authentik bootstrap token. | Anyone with `kubectl` access to the cluster can read it. The scripts never print it. |
