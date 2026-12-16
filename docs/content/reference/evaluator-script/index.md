---
title: Evaluator deploy script
description: What scripts/deploy-ps-eval.sh does, in order, and how it chooses the hostname and address.
---

`scripts/deploy-ps-eval.sh` installs the [evaluator server](../../get-started/evaluate/server/).

## What the script does

1. It checks that no interface of the machine has a public address. It stops before any cluster call,
   unless you passed `--allow-public-host`. See
   [The exposure check](../evaluator-security/#the-exposure-check).
2. It checks that `kubectl`, `helm`, `openssl`, `jq` and `curl` are on `PATH`. It stops and names every
   missing tool.
3. It finds the [LAN address](#lan-address), and checks that the kubectl context is a kind cluster, the
   ingress controller is ready and the Secret with the AI credentials exists.
4. It creates a local certificate authority (CA) that can only vouch for the evaluator hostname, and a
   certificate for exactly that hostname. It stores both in the state directory with owner-only
   permissions. See [Local certificates](#local-certificates).
5. It runs **one** `helm upgrade --install`. This sets the issuer
   (`https://<hostname>:30443/auth/application/o/ps-cli/`) and the first owner together. The owner is the
   owner's email as `sub`, with that issuer. The script runs the upgrade again only when its values
   change or the bundle has a newer chart.
6. It waits until Authentik and PS Service are ready, and runs [its checks](#checks-after-the-installation).
7. It creates the owner as an Authentik administrator. The username and email are the address you gave.
   **No password is set, prompted for, or logged.** It creates a single-use link that expires, for
   registering a passkey.
8. It adds the hosts line and, on macOS, trusts the CA, if you passed
   `--apply-host-setup` or agreed when it asked. If `ps-cli` is installed, it points the `eval` context at
   this server. It prints the hosts line, the path of `ca.pem` and, last, the link.

## Local certificates

| Subject | Behaviour |
| --- | --- |
| CA | Has a critical name constraint for the evaluator hostname, is valid for at most 730 days and is limited to TLS server authentication |
| Certificate renewal | When its names differ or it is close to expiry |
| CA replacement | When the CA lacks the constraint, permits another name, is valid for longer than 730 days, or is close to expiry. The certificate is replaced with it. |
| Replaced CA | Kept next to the new one as `ca.replaced-<fingerprint prefix>.pem` |

## Checks after the installation

| Checked from | Expected result |
| --- | --- |
| The PS Service pod | The issuer's OIDC discovery document can be fetched through the ingress |
| This machine, through port `30443`, verifying the CA | `/status` answers |
| This machine, as above | The discovery document reports exactly the issuer that the release was given |
| This machine, as above | A request to `/mcp/` without a bearer token is refused with `401` |
| This machine, as above | The in-cluster probes are not routed: `/livez` answers `404` |
| This machine, as above | A redirect from Authentik keeps port `30443` |
| This machine, as above | `/metrics` and the Authentik admin paths are not routed |

## Hostname

The hostname is `ps.test` by default. The script rejects any `--hostname` that ends in `.local`, because
Claude Code cannot resolve `.local` names.

The hostname is also the issuer and the WebAuthn relying-party ID. It cannot change later without
losing every signing passkey.

## LAN address

The script prints this address in the hosts line. It uses the first that applies:

1. The address you gave with `--lan-address <ip>`.
2. The address of the interface with the default route.
3. The only private IPv4 address of the machine.

If none gives one address, the script stops before it changes anything and asks for
`--lan-address <ip>`. This happens, for example, when container bridges add several private addresses
and there is no default route.

A hosts line that maps the name to another address is reported and never edited.
