<!-- © 2026 Cartman ApS. All rights reserved. -->
# Policy System - Customer-Managed Azure Production Deployment - Architecture

**Status:** Shipped
**Container:** Deployment Tooling (`scripts/`, `charts/policy-system`)

---

## Table of Contents

1. [Overview](#overview)
2. [Threat Model & Scope](#threat-model--scope)
3. [Flow](#flow)
4. [Components](#components)
   - [deploy-ps-prod.sh](#deploy-ps-prodsh)
     - [Configuration](#configuration)
     - [Authentik](#authentik)
     - [AKS cluster](#aks-cluster)
     - [Helm release and chart hardening profile](#helm-release-and-chart-hardening-profile)
     - [Public exposure and TLS](#public-exposure-and-tls)
     - [`--rotate-key`](#--rotate-key)
     - [`--reset-owner-passkey`](#--reset-owner-passkey)
     - [Rotating Authentik's secrets manually](#rotating-authentiks-secrets-manually)
5. [Naming & Idempotency](#naming--idempotency)
6. [Region Selection & Quota](#region-selection--quota)
7. [Security & Permission Model](#security--permission-model)
8. [Out of Scope](#out-of-scope)
9. [Open Risks & Follow-ups](#open-risks--follow-ups)

---

## Overview

`docs/architecture/customer-azure-llm-bootstrap.md` describes the Local Test path's LLM backend:
a single evaluator standing up just that backend (`scripts/deploy-llm.sh`) for a local `kind`
cluster, after which `scripts/deploy-ps-eval.sh` deploys the same Helm chart onto that cluster
with the bundled Authentik over locally trusted HTTPS and creates the first user (the two
profiles differ only in the script and its values — see [Authentik](#authentik)). This document
describes the separate, production/customer-tenant path: `scripts/deploy-ps-prod.sh`,
which provisions a **complete**, internet-reachable Policy System deployment in a customer's own
Azure subscription — the LLM backend, a bundled Authentik instance PS-Cli and PS Service
authenticate through (invite-only, passkey-only local-account signup by default —
see [Authentik](#authentik)), an AKS cluster, the Helm release itself, and public HTTPS
exposure with a Let's Encrypt certificate. It is a new sibling script, not a wrapper around
`deploy-llm.sh` — it
carries its own copy of the LLM-provisioning logic (region/capacity/quota/account/deployment/
vault/secrets), with six numeric-correctness bugfixes baked in that are deliberately not ported
back into `deploy-llm.sh` (see [Region Selection & Quota](#region-selection--quota)). Both
scripts remain real, independently useful, and continue to serve their own distinct paths — see
`customer-azure-llm-bootstrap.md`'s own "See also" note.

Like `deploy-llm.sh`, `deploy-ps-prod.sh` is a single idempotent Bash script run locally under the
evaluator/operator's own `az` CLI session, against their own subscription — no CI/CD pipeline,
no template repo, no persisted state beyond what already exists in Azure and the target AKS
cluster.

---

## Threat Model & Scope

The trust boundary is still the deploying operator's own machine and Azure subscription — the
same single-identity, no-service-principal model `customer-azure-llm-bootstrap.md` establishes
(no non-interactive/service-principal auth branch; explicitly out of scope for this script too).
What's different from the Local Test path is the blast radius and the audience of what gets
created:

- The result is a real, internet-facing HTTPS endpoint (public DNS label, Let's Encrypt
  certificate, an Ingress), not a `kind` cluster on the operator's own laptop. Once provisioned,
  PS Service is reachable by anyone who can resolve the hostname, gated by the OIDC bearer-token
  validation PS Service itself already enforces — this script's job is standing the
  endpoint up correctly (real audience/scopes wiring, a real TLS certificate), not adding a new
  authorization layer of its own.
- The AKS cluster is hardened relative to a bare cluster: Entra ID (AAD) integrated
  authentication, Azure RBAC authorization, local (certificate-based) Kubernetes accounts
  disabled, and Azure CNI network policy enabled — see [Security & Permission
  Model](#security--permission-model).
- The subscription-scope preflight (Owner/Contributor) and the user-only identity model are
  unchanged accepted tradeoffs, same as `deploy-llm.sh` — a genuinely least-privilege custom RBAC
  role and managed-identity auth remain open follow-ons, not resolved here (see [Open
  Risks](#open-risks--follow-ups)).

---

## Flow

```mermaid
graph TB
    Operator((Operator))

    subgraph Azure["Customer's Azure Subscription"]
        RG["Resource Group\nrg-policy-system"]
        AIS["AIServices Account\npolicy-system-llm-&lt;hash8&gt;"]
        Dep1["Deployment: LLM_CHAT_MODEL_NAME"]
        Dep2["Deployment: LLM_EMBED_MODEL_NAME"]
        KV["Key Vault\nkv-ps-llm-&lt;hash8&gt;"]
        AKS["AKS cluster\naks-policy-system-&lt;hash8&gt;\n(AAD + Azure RBAC)"]
        PublicIP["Public IP\nps-&lt;hash8&gt;.&lt;region&gt;.cloudapp.azure.com\n(one hostname, shared)"]
    end

    subgraph Cluster["AKS cluster"]
        Secret["Secret: policy-system-llm-credentials"]
        AuthSecret["Secret: policy-system-authentik-credentials"]
        Authentik["Authentik subchart\n(server + worker + own Postgres)\nblueprint: passkey-only enrollment\nand recovery, Reputation DenyStage"]
        Release["Helm release: policy-system"]
        CertMgr["cert-manager +\nClusterIssuer letsencrypt-prod"]
        IngressPS["Ingress: policy-system-ps-service\n(TLS via cert-manager, allowlisted paths)"]
        IngressAuth["Ingress: policy-system-authentik-server\n(same host, 8 allowlisted /auth paths)"]
    end

    Operator -- "1. deploy-ps-prod.sh\n(az CLI, idempotent)" --> RG
    RG --> AIS --> Dep1
    AIS --> Dep2
    AIS -- "keys/endpoint" --> KV
    Operator -- "2. AKS create + RBAC grant" --> AKS
    KV -- "synced as k8s Secret" --> Secret
    Operator -- "3. app-routing add-on + DNS label\n(hostname resolved BEFORE the release,\nso the Authentik issuer can be computed)" --> PublicIP
    Operator -- "5. helm upgrade --install\n(issuer=https://&lt;host&gt;/auth/application/o/ps-cli/,\ningress.* values)" --> Release
    Secret --> Release
    Release -- "generated once via lookup+randAlphaNum,\npersists across upgrades" --> AuthSecret
    AuthSecret --> Authentik
    Release --> Authentik
    Operator -- "4. cert-manager + ClusterIssuer" --> CertMgr
    Release -- "chart-rendered" --> IngressPS
    Release -- "chart-rendered\n(user-facing /auth paths only, same host)" --> IngressAuth
    Operator -- "6. create owner + passkey link\n(kubectl port-forward, admin API\nnever on the Ingress)" --> Authentik
    PublicIP --> IngressPS
    PublicIP --> IngressAuth
    CertMgr --> IngressPS
    IngressAuth --> Authentik
```

---

## Components

### deploy-ps-prod.sh

Bash script (`scripts/deploy-ps-prod.sh`) wrapping `az`, `kubectl`, and `helm`. `main()`'s
provisioning order, each step create-if-absent unless noted:

1. **Load and validate configuration** (`load_config`, `prompt_for_tls_contact_email`,
   `validate_config`) from `scripts/ps-defaults.conf` (see [Configuration](#configuration)).
2. **Compute deterministic resource names** (see [Naming & Idempotency](#naming--idempotency))
   and **show a confirmation table** (`print_confirmation_table`) listing every resource type
   before anything is created; `Proceed with these values? [Y/n]` (`confirm_or_exit`) — `N` exits
   0 with no Azure calls beyond `az account show`, `--yes` skips the prompt.
3. **RBAC preflight** (`rbac_preflight`) — read-only `az role assignment list` for the signed-in
   user at subscription scope, requiring `Owner` or `Contributor`; fails with an actionable fix
   command before touching anything else. User-only, no service-principal branch (reuses
   `deploy-llm.sh`'s own identity pattern).
4. **Resource-provider registration** (`ensure_providers_registered`) — registers and polls all
   nine namespaces in `REQUIRED_PROVIDERS` (`Microsoft.CognitiveServices`,
   `Microsoft.ContainerService`, `Microsoft.KeyVault`, `Microsoft.Network`, `Microsoft.Compute`,
   `Microsoft.ManagedIdentity`, `Microsoft.OperationsManagement`, `Microsoft.OperationalInsights`,
   `Microsoft.Insights`) to `Registered` before any dependent resource is created — a fresh
   subscription has only `Microsoft.Authorization` registered by default.
5. **Region selection, capacity, and quota** (`select_region`, `validate_capacity_range`,
   `check_quota`) — see [Region Selection & Quota](#region-selection--quota).
6. **Core LLM resources** (`ensure_resource_group`, `ensure_account`, `ensure_deployment` ×2,
   `ensure_keyvault`, `grant_keyvault_access`, `write_secret_if_changed` ×3) — resource group,
   `AIServices` account (kind `AIServices`, SKU `S0`), the two model deployments, an
   access-policy-based Key Vault, and the three `AZURE-API-BASE`/`AZURE-API-KEY`/
   `AZURE-API-VERSION` secrets. Own copy of this chain, not shared with/sourced from
   `deploy-llm.sh` — see [Overview](#overview).
7. **AKS node VM-size and quota preflight** (`check_aks_vm_size`) — see [AKS
   cluster](#aks-cluster).
8. **AKS cluster** — see [below](#aks-cluster).
9. **LLM secret sync into the cluster** (`ensure_llm_secret`) — the same three LLM credentials,
   already in Key Vault, written into the cluster as the `policy-system-llm-credentials`
   Kubernetes Secret (underscore-keyed), same idiom as `sync-llm-secrets-to-kind.sh`.
10. **Public hostname resolution** (`ensure_approuting`, `fetch_ingress_public_ip`,
    `ensure_dns_label`) — runs before the Helm release (see [Public exposure and TLS](#public-exposure-and-tls)) because Authentik's OIDC issuer URL
    is a path under this same, single hostname and must exist before `ensure_release` computes it.
11. **cert-manager and `ClusterIssuer`** — see [Public exposure and
    TLS](#public-exposure-and-tls); these are cluster-level and run before the Helm release, which
    renders both Ingresses. Ingresses that exist without Helm ownership are adopted just before it.
12. **Helm release** — see [below](#helm-release-and-chart-hardening-profile). Authentik's own
    credentials (Django `secret_key`, its own Postgres password) and the PS Postgres (admin, state and
    signing role) passwords are not a `deploy-ps-prod.sh` provisioning step — they exist
    as soon as this release is installed, generated by the chart itself; see [Authentik](#authentik).
13. **Owner creation** (`provision_authentik_owner`, shared with `deploy-ps-eval.sh` through
    `scripts/lib/authentik-owner.sh`) — once Authentik is Ready, creates the owner given
    by `--owner-email`/`AUTHZ_OWNER_EMAIL` (or prompted for) as an Authentik administrator whose
    username and email are that address, with no password, and issues a single-use, time-limited
    passkey-enrolment link on the public `https://<hostname>/auth` address. The admin API is not on
    the public Ingress, so the calls go through a temporary `kubectl port-forward`. Nothing is
    created on any failure. Re-running is the owner-recovery path: an owner with no registered
    passkey gets a fresh link, one with a passkey is left unchanged. A lost or stolen owner device
    is recovered with [`--reset-owner-passkey`](#--reset-owner-passkey).
14. **Provisioning summary** (`print_provisioning_summary`) — names which secrets exist (never
    their values), prints the resulting `https://<hostname>` URL, and prints the enrolment link
    last.

### Configuration

`scripts/ps-defaults.conf` is a checked-in, no-secrets, evaluator-tunable defaults file — the
production-path counterpart to `scripts/llm-defaults.conf`, but a separate file, not a shared
one, because the two scripts' default SKUs genuinely differ (see [Region Selection &
Quota](#region-selection--quota)):

- `LLM_REGION_CANDIDATES` — ordered EU region candidate list
- `LLM_CHAT_MODEL_NAME` / `LLM_CHAT_MODEL_SKU` / `LLM_CHAT_MODEL_CAPACITY`
- `LLM_EMBED_MODEL_NAME` / `LLM_EMBED_MODEL_SKU` / `LLM_EMBED_MODEL_CAPACITY`
- `TLS_CONTACT_EMAIL` — Let's Encrypt registration contact; if left blank, `deploy-ps-prod.sh` prompts
  for it interactively before validating the rest of the config (`prompt_for_tls_contact_email`)
- `AUTHZ_OWNER_EMAIL` — the first `SystemOwner` and Authentik administrator; if left
  blank and no `--owner-email` is given, the script prompts for it (never under `--yes`). The
  address is the owner's Authentik username and OIDC `sub`, so the bootstrap identity is set in the
  same deploy as the release

Unlike `llm-defaults.conf`, both model SKUs are evaluator-tunable fields here (validated
non-empty by `validate_config`), not hardcoded literals — the spike this script is built from
found that different SKUs have non-zero default quota on a fresh subscription than
`deploy-llm.sh`'s hardcoded choice.

### Authentik

Production auth needs no tenant-level app registration. `deploy-ps-prod.sh` bundles
[Authentik](https://goauthentik.io) (MIT-licensed) as PS Service's fixed, self-hosted identity
broker (`authentik.enabled: false` in `values.yaml`, `true` in `values-prod.yaml` and in the
release `deploy-ps-eval.sh` installs — the same leaf-value gating mechanism every other
profile-specific chart feature uses; there is no `.Values.profile` conditional anywhere in this
chart). The evaluator script bundles the same Authentik and blueprint (the blueprint mount is in
`values.yaml`, so every profile has it), differing in transport and exposure: locally trusted HTTPS
on a host-mapped NodePort, reachable from the LAN by design, rather than a public Ingress. Default
signup is invite-only local Authentik accounts — zero open self-registration, zero admin-consent
step, zero external-IdP dependency. A documented, low-key path to federate the bundled Authentik
to an upstream IdP still exists — see [Connect your provider to the bundled
Authentik](https://docs.mindovermachine.dev/policy-system/install/identity-provider/#connect-your-provider-to-the-bundled-authentik) — and requires no `psService.auth.*` value change at all,
since federation is configured entirely on Authentik's own side (a Source object).

**Bundled as a real Helm chart dependency**, not flat vendored templates — `Chart.yaml` declares
`authentik` (chart `authentik`, `https://charts.goauthentik.io`, pinned `2026.8.5`, `condition:
authentik.enabled`), fetched via `helm dependency build` (wired into `.insitu.yml` and
`on_semver.yml` ahead of every lint/unittest/package step). Authentik's own bundled Bitnami
Postgres dependency is left off (`authentik.postgresql.enabled: false`, in `values.yaml`); this chart hand-rolls
Authentik's Postgres instead — `authentik-postgres-{storageclass,pvc,networkpolicy,deployment,
service}.yaml` — mirroring FalkorDB's own durable-storage pattern exactly: `Premium_LRS`,
`reclaimPolicy: Retain`, and a `NetworkPolicy` restricting ingress on port 5432 to Authentik's own
server/worker pods only (`app.kubernetes.io/name: authentik`, `component: server|worker`), never
opened to `ps-service` or any other pod. The chart generates Authentik's credentials Secret itself
(`templates/authentik-credentials-secret.yaml` — see [Secret provisioning and
rotation](#authentik) below) and points the upstream sub-chart's own
`authentik.existingSecret.secretName` switch at it by default; an operator may instead set
`authentik.credentialsExistingSecret` to consume an externally-managed Secret unchanged.

**Setup-time fixes are one declarative Authentik blueprint** (`charts/policy-system/files/
authentik-blueprint.yaml`, mounted via a ConfigMap Authentik auto-discovers and auto-applies at
startup/on change — a native Authentik feature, no custom code), covering:

- A **Brand patch** pointing `flow_authentication` and `flow_device_code` at the blueprint-owned
  `ps-login` flow — without `flow_device_code`, PS-Cli's device-code `verification_uri` 404s.
- **One fixed OAuth2 Provider** (`client_id: ps-cli`) and Application (`slug: ps-cli`) — not a
  separate API-app/CLI-app pair; Authentik's `aud` claim is always the bare Provider client ID, so
  `psService.auth.audience` and `psService.auth.cliClientId` are both the same fixed literal.
  `access_code_validity` is set to `minutes=5` (widening the `minutes=1` default to cover the 60-second device-code window). Scope mappings include `offline_access` explicitly — a
  blueprint-created Provider gets no scope mappings by default, and PS-Cli's device flow always
  requests `offline_access` for its refresh token.
- An **invite-gated, passkey-only Enrollment flow**: Invitation stage
  (`continue_flow_without_invitation: false` — no invite code, registration is rejected identically
  whether the code is missing, garbage, expired, or already redeemed) → Prompt (username/name/email,
  no password field) → User Write → WebAuthn (passkey) → User Login → redirect to PS Service's
  public `/enrolled` page naming `ps-cli auth login`. An invitee's account therefore has no password set.
- A **passkey-only login flow** (`ps-login`, the brand's `flow_authentication`): Identification →
  Reputation Deny (order 25) → passkey validation (order 30) → User Login. It has no password
  stage. Its identification stage accepts a WebAuthn assertion directly (autofill), and the
  validation stage is skipped after such a sign-in so there is no second prompt; a typed username
  followed by **Log in** triggers the passkey prompt. The validation stage requires user
  verification and denies a user who has no passkey.
- A **passkey recovery flow** (WebAuthn setup → User Login → redirect to PS Service's public
  `/enrolled` page naming `ps-cli auth login`, no password stage), set as the brand's
  `flow_recovery`. It is what the owner's enrolment link is issued from — Authentik cannot issue a
  recovery link while the brand has none. A link stores its flow plan when it is issued, so an
  owner link issued before upgrading to a release whose recovery ends on `/enrolled` still
  registers the passkey but can end on an Authentik error page instead of `/enrolled`; the owner
  checks with `ps-cli auth login` and, if that fails, gets a fresh link from
  [`--reset-owner-passkey`](#--reset-owner-passkey).
- The ps-cli Provider's **`sub_mode: user_username`**, so the ID token's `sub` is the username;
  with the owner's username equal to their email, the owner's `sub` is known before they log in.
- The bundled blueprints first apply Authentik's own shipped `Default - Brand` blueprint. Without
  that, on a fresh install these blueprints can win a race and create the brand themselves with no
  default flows, after which Authentik's own blueprint never repairs it.
- Login is **passkey-only**. An account without a registered passkey, including the bundled
  `akadmin`, is denied; it regains access through an admin recovery link. A password set by an
  administrator is not usable in `ps-login`. Authentik's shipped `default-authentication-flow`
  is not part of the brand and is not modified, but it remains reachable by its direct URL and is
  password-capable there for an account that has a password (none has one by policy). On an
  install upgraded from an earlier revision, a reputation Deny binding left on that flow is not
  removed and has no effect on login through `ps-login`.
- A **Reputation-Policy Deny stage** — see the failed-login write-up below.

**Dual-purpose, single-hostname Ingress, not a second hostname — and an allowlist, not the whole
`/auth` prefix.** Authentik gets its own Ingress object, rendered by the chart (`policy-system-authentik-server`,
backed by the Service of the same name), which routes Authentik traffic on the *same*
hostname/Ingress/certificate PS Service's own Ingress already resolves and provisions — it carries
no `tls:` block or cert-manager annotation of its own, since nginx-ingress applies whichever
Ingress object's certificate to every Ingress for the same host. A design that instead gave
Authentik its **own** hostname is rejected: a single Azure Public IP has exactly one `dnsSettings.domainNameLabel`, so a second
`ensure_dns_label` call for a second hostname would have stolen PS Service's own label rather than
adding a genuine second one. Authentik has supported non-root subpath serving
(`AUTHENTIK_WEB__PATH=/auth/`) since v2024.12, which is what makes the shared-hostname design
possible — a future change should not reintroduce a dual-hostname design believing subpath serving
is unsupported. Because Authentik's issuer is now a path under PS Service's own hostname, the
hostname/DNS-label resolution step had to move earlier in `main()` — see [above](#deploy-ps-prodsh).

The Ingress routes **only the eight path prefixes an end user's login and
enrolment need**, listed once in the chart (`charts/policy-system/files/authentik-public-paths.txt`),
which renders the Ingress from that file:
`/auth/application/o/`, `/auth/device`,
`/auth/flows/-/default/`, `/auth/if/flow/`, `/auth/api/v3/flows/executor/`,
`/auth/api/v3/root/config/`, `/auth/api/v3/core/brands/current/` and `/auth/static/`. Everything
else — notably the admin UI (`/auth/if/admin/`), the admin and core APIs, and the invitation API —
is not routed, so PS Service answers those requests on the public host and never Authentik. The admin UI is cluster-internal and reached with `kubectl port-forward`. The
in-cluster consequences: PS Service calls Authentik on its in-cluster Service address
(`psService.authentik.baseUrl`) for the invitation API and builds only the invitee's link on the
public address (`psService.authentik.publicUrl` → `PS_AUTHENTIK_PUBLIC_URL`); and the deploy
script creates the owner through a `kubectl port-forward` to the Service, rewriting the link's
authority to the public host. The user-facing `/auth/if/user/` page is deliberately not
allowlisted (an enrolment ends on PS Service's public `/enrolled` page through a redirect stage;
`/auth/` and `/auth/if/user/` stay unrouted). Verified on ingress-nginx
under `kind`, **not** on AKS's managed NGINX add-on (see [Open Risks](#open-risks--follow-ups)).

**The evaluator counterpart.** `deploy-ps-eval.sh` serves PS Service and Authentik through the
same chart Ingresses, behind an ingress-nginx controller published on `0.0.0.0:30443` over HTTPS, with a certificate from a name-constrained local CA the
script creates (a critical name constraint for the one evaluator hostname, at most 730 days of
validity, limited to TLS server authentication), because browsers only offer passkeys in a secure
context and `ps-cli` refuses credentials over a non-`https`, non-loopback issuer. The Ingress
routes `/auth/` to Authentik only for the paths in the same chart file the production Ingress
renders from. The path list is defined once and both profiles render the same Ingresses from it. The Authentik
Ingress keeps Kubernetes `Prefix` matching, and PS Service's own Ingress lists only its public paths
(`charts/policy-system/files/ps-service-public-paths.txt`) with no catch-all, so a request outside
both lists matches no rule at the Ingress controller and gets 404, never reaching Authentik. PS Service's pod trusts the local CA through `SSL_CERT_FILE`; `ps-cli` instead
verifies against the operating-system trust store (via `truststore`), which the host setup adds
the CA to. The exposure of each profile is stated in
[What is exposed](https://docs.mindovermachine.dev/policy-system/reference/evaluator-security/#what-is-exposed) (evaluator) and in the installation guide's
"What is exposed (production)" section.

**Secret provisioning and rotation (Helm-native, no Key Vault).** Authentik's Django
`secret_key` and its own Postgres password have no external (Azure) source of truth to re-derive
from `--set` the way the LLM API key does, so — unlike the LLM credentials — they are never staged
through Key Vault at all. Instead, the chart's own `templates/authentik-credentials-secret.yaml`
generates both values once, at `helm upgrade` time, via a `lookup`+`randAlphaNum` idiom
(`policy-system.generateOrReuseSecretValue`, `templates/_helpers.tpl`): the template first
`lookup`s the already-installed Secret in the live cluster and reuses whatever value is already
there; only when no such Secret/key exists yet (first install) does it fall back to a freshly
generated `randAlphaNum` value. Because a value already present is always reused rather than
regenerated, the same Secret's contents persist byte-identical across every subsequent `helm
upgrade` with no external call and no drift risk. The three PS Postgres passwords (admin `POSTGRES_PASSWORD`, state
`PS_STATE_POSTGRES_PASSWORD`, signing `PS_PASSKEYSIGNING_POSTGRES_PASSWORD`;
`templates/ps-postgres-secret.yaml`, one Secret each) use the exact same idiom and helper.

Both templates carry every key their respective Deployments need in one Secret each — Authentik's
own `existingSecret` wiring is all-or-nothing (setting it makes the chart's separate non-secret
`postgresql.host/port/...` values fields fully inert), so `AUTHENTIK_SECRET_KEY`/
`AUTHENTIK_POSTGRESQL__{HOST,PORT,NAME,USER,PASSWORD}` all live in the one
`policy-system-authentik-credentials` Secret, never a plain env var. Never logged — Helm does not
echo Secret content to console by default, and this chart defines no `NOTES.txt`.

An operator who wants to manage either Secret externally instead sets the matching escape hatch —
`authentik.credentialsExistingSecret` (which must also be mirrored into
`authentik.authentik.existingSecret.secretName`, the upstream sub-chart's own independent routing
switch, or the render fails with a `fail()` guard naming both values) or
`psPostgres.{admin,state,signing}.existingSecret` — and the chart renders no Secret of its own for that
credential. See [Helm chart values](https://docs.mindovermachine.dev/policy-system/reference/helm-values/) for both values' full reference
entries.

**Rotation is not a script flag.** See [Rotating Authentik's secrets manually](#rotating-authentiks-secrets-manually)
below for the procedure.

**Audit log retention.** Authentik's
built-in Events system captures logins, invite-code generation, and invite-code redemption
automatically — no new code. This blueprint does not set an explicit `event_retention`, so the
deployment runs on Authentik's own shipped default (`days=365`, configured under System Settings)
— a default, not a value independently tuned for this deployment. A shorter or longer retention is set by adding an explicit `event_retention` setting to this same blueprint.

**Repeated failed logins.** A dedicated
`authentik_stages_deny.denystage` (`ps-login-reputation-deny-stage`) is bound into
`ps-login` at order 25 — between identification (order 10) and passkey validation
(order 30) — with a Reputation Policy PolicyBinding (`threshold: -5`, `check_ip: true`,
`check_username: true`) gating its inclusion. This is **not a per-account lockout**: `check_ip:
true` means traffic sharing an IP with a failing account also degrades that IP's own reputation
score, regardless of username, so the effect can be shared-IP-wide, not scoped to one account
alone. Measured on a `kind` cluster against the `ps-login` flow: each failed passkey assertion for a
typed username records one `login_failed` event and lowers that account's score by 2 points (the
failed-login signal and the invalid challenge), and the score clamps at the threshold (`-5`).
Three failed assertions therefore reach the threshold, and the fourth attempt is met at the Deny
stage with its message ("Too many failed sign-in attempts for this account. Please wait a few
minutes and try again.") before any passkey prompt is issued, so a valid passkey cannot pass
either.

### AKS cluster

Before creating the cluster, `check_aks_vm_size` runs a preflight against the fixed node shape
this script always requests — `AKS_NODE_VM_SIZE="Standard_D4as_v7"`, `AKS_NODE_COUNT=2` (not
evaluator-tunable):

- **Allowlist** (`vm_size_allowed`/`vm_size_restricted`) — `az vm list-skus --size
  Standard_D4as_v7 --all` for the target region; fails if any entry's `restrictions[]` marks the
  size `NotAvailableForSubscription`, or restricts the region specifically.
- **vCPU quota** (`vm_family_quota_sufficient`) — `az vm list-usage`; fails unless
  `standardDASv7Family`'s remaining quota covers `AKS_NODE_COUNT × AKS_NODE_VM_SIZE_VCPUS` (2 × 4
  = 8 vCPUs).

Both checks fail with the actual restriction reason / quota numbers shown, before `az aks create`
is ever called. **This mechanism has no precedent in the exploratory spike this script is built
from** — it is new design against documented `az` CLI surfaces, not yet empirically verified
against a live subscription the way the rest of this script's Azure interactions are (see [Open
Risks](#open-risks--follow-ups)).

`ensure_aks_cluster` then creates the cluster (if absent) with `--enable-aad
--enable-azure-rbac --disable-local-accounts --network-plugin azure --network-policy azure
--tier free --node-os-upgrade-channel SecurityPatch`. `--network-plugin azure` must accompany
`--network-policy azure` — omitting it fails `az aks create` outright. `grant_aks_rbac_access`
then grants the deploying identity the built-in "Azure Kubernetes Service RBAC Cluster Admin"
role, scoped to this cluster's own resource ID only (never the subscription root) — without it,
the `--enable-azure-rbac` cluster rejects every subsequent `kubectl`/`helm` call regardless of
the operator's subscription-level Owner/Contributor role. `ensure_aks_credentials` then points
the local `kubectl`/`helm` at the cluster.

### Helm release and chart hardening profile

`ensure_release` runs `helm upgrade --install policy-system oci://ghcr.io/mindovermachine-dev/
charts/policy-system -f charts/policy-system/values-prod.yaml`, resolving the chart's own
production values file directly (`VALUES_PROD_FILE`, no locally-copied duplicate that could
drift), plus explicit `--set` overrides: the Ingress values (`ingress.enabled`, `ingress.className`,
the cert-manager issuer annotation and `ingress.tls.secretName`, all derived from the resolved
hostname and script constants), `llm.existingSecret`, `psService.auth.issuer`
(`https://<hostname>/auth/application/o/ps-cli/` — the [Authentik](#authentik) blueprint's fixed
Application slug under PS Service's own resolved hostname, never an external IdP's URL),
`psService.auth.audience` and `psService.auth.cliClientId` (both the same fixed literal, `ps-cli`
— Authentik's `aud` claim is always the bare OAuth2 Provider client ID, so there is no
separate API-app/CLI-app split to compute here), and `psService.auth.scopes` (the fixed
literal `openid profile email offline_access`, matching the blueprint's own scope mappings — not
derived from any live API call). None of these four values are
fetched from an external API at deploy time; they are fixed script constants, computed once the
hostname resolves. A rerun compares these same fields, extracted from `helm get values -o
json`, against the desired values — not the whole values object, which would also echo back
`values-prod.yaml`'s own `falkordb.*`/`llm.provider` fields this script never sets and would
permanently defeat no-op detection. An unchanged rerun makes no `helm upgrade` call at all.

Because the release is always installed with `-f values-prod.yaml`, it always carries that
values file's own hardening profile: the durable, `Premium_LRS`/`Retain` FalkorDB `StorageClass`
(`falkordb.persistence.durableStorageClass.enabled: true`) and the unconditional FalkorDB
`NetworkPolicy` restricting ingress to `ps-service` pods only — chart features that exist
independently of this script (rendered by the chart itself) but are only active in the profile
`deploy-ps-prod.sh` deploys, not the Local Test path's default `values.yaml`.

### Public exposure and TLS

`ensure_approuting` enables the AKS application-routing add-on (a managed NGINX ingress
controller) if not already on. `fetch_ingress_public_ip` polls the add-on's own `nginx` Service
in the `app-routing-system` namespace for its LoadBalancer IP, `fetch_public_ip_resource_id`
resolves that IP's Azure resource ID (it lives in the AKS-managed node resource group, not
`rg-policy-system`), and `ensure_dns_label` sets Azure's own public-IP DNS label (`dns_label`,
see [Naming](#naming--idempotency)) — giving a `<label>.<region>.cloudapp.azure.com` hostname
with no customer-owned domain or DNS zone required. This hostname-resolution
block runs *before* the Helm release — see [Authentik](#authentik) for why:
Authentik's issuer is a path under this same hostname, so it must exist first.

`ensure_cert_manager` then installs cert-manager itself via its own published OCI chart
(`oci://quay.io/jetstack/charts/cert-manager`, namespace `cert-manager`) if absent, and — only on
a fresh install — waits (`kubectl wait --for=condition=Available`) for its controller, webhook,
and cainjector deployments to report `Available` before returning. The AKS application-routing
add-on does **not** bundle cert-manager; without this step there is nothing to issue a
certificate. `ensure_cluster_issuer` creates the `letsencrypt-prod` `ClusterIssuer` — solving
ACME HTTP-01 through the app-routing add-on's own ingress class
(`webapprouting.kubernetes.azure.com`) — strictly after cert-manager is confirmed `Available`;
applying it immediately after a fresh cert-manager install can otherwise fail webhook admission.

The chart renders the TLS-terminated `Ingress` for PS Service
(`policy-system-ps-service`, matching the chart's own rendered Service name) from
`psService.publicUrl`, annotated with the `ClusterIssuer` above and a `tls:` block naming the
resolved hostname; it routes only the paths in `files/ps-service-public-paths.txt`, never
`/metrics`. A *second* Ingress object for the exact same hostname (`policy-system-authentik-
server`, `/auth` path prefix, no `tls:`/cert-manager annotation of its own — see
[Authentik](#authentik) for why a second Ingress object does not mean a second hostname or a
second certificate) is rendered by the same release. The request body limit of the PS Service
Ingress is derived from `psService.maxRequestBodyBytes` as 1.5 times that value, so the application
limit is met first.

Before `helm upgrade`, the script gives an Ingress that already exists without Helm ownership the
release ownership annotations and label (`adopt_legacy_ingresses`), so the release manages it in
place; Ingresses already owned by this release are skipped and Ingresses owned by another release
stop the run. cert-manager and the `ClusterIssuer` are installed before the release because the
Ingress annotation names the issuer.

### `--rotate-key`

`scripts/deploy-ps-prod.sh --rotate-key` branches immediately after flag parsing (`rotate_key_main`),
before config validation, the confirmation table, RBAC preflight, or any region/quota/AKS/Helm
step — none of those matter for rotating an already-provisioned account's key. It requires a
prior successful deploy (`require_account_exists`/`require_keyvault_exists` fail clearly
otherwise), compares the currently-stored `AZURE-API-KEY` secret against the account's live
`key2` to determine the active slot (`active_key_slot`), regenerates the other, inactive slot
(`az cognitiveservices account keys regenerate`), and writes the new value back to Key Vault —
carried over near-verbatim from `deploy-llm.sh`'s own proven `--rotate-key` implementation. Never
prints a key value, old or new.

### `--reset-owner-passkey`

`scripts/deploy-ps-prod.sh --reset-owner-passkey [--owner-email <address>] [--yes]` makes a lost or
stolen owner device stop being a valid owner credential, for sign-in and for approvals, and issues
the owner a new enrolment link. It branches immediately after flag parsing
(`reset_owner_passkey_main`), before the Azure tool check, config validation and every Azure, AKS
or Helm step: it works against the current kube context and makes no Azure call. It takes no other
deploy flag (combined with `--rotate-key` it is a usage error), and `--yes` needs `--owner-email`.
The logic is shared with `deploy-ps-eval.sh` through `scripts/lib/authentik-owner.sh`.

- **Inputs come from the installed release.** The owner's `(subject, issuer)` is the release's
  `psService.authzBootstrapOwner`, and the link host is its `psService.authentik.publicUrl`. A
  missing release or value, or an `--owner-email` that differs from the recorded subject, stops the
  mode with no change.
- **Everything is read and checked before any change**: cluster reachability, the shared Authentik
  token, the release's chart version against the VERSION file of the bundle in use (published
  chart only), the owner user, the owner's devices, and the owner's signing state in the PS
  Service pod. Without `--yes` the operator confirms by typing the owner email.
- **Authentik side**, through the same temporary `kubectl port-forward` as owner creation: deletes
  every owner device of every type, every owner session, the owner's OAuth refresh then access
  tokens, and the owner's other tokens (app passwords, API tokens, old recovery links). Every
  request targets an id from the owner's own listing, re-checked against the owner. When the
  shared API token belongs to the owner, the owner's API tokens are kept and a warning says so.
- **PS Service side**: runs `python -m ps_service.passkey_signing.revoke` in the PS Service pod
  through `kubectl exec`, which deletes the owner's signing credentials, voids the owner's pending
  approvals and writes one `passkey.revoke` audit row (actor `system:owner-passkey-reset`); see
  [PS Service Container Architecture: Passkey
  Signing](../content/development/architecture/ps-service/passkey-signing/index.md). The signing passkey is
  re-enrolled at the next approval.
- **Output**: one UTC-timestamped record line with the owner, the kube context and every count,
  then one single-use link on the public hostname, last. Authentik's own event log does not record
  every deletion, so the record line is the only complete record. On any failure no link is
  issued, the remaining counts are printed and a re-run finishes the reset.
- **No other change**: no Helm upgrade, no `kubectl apply`, no TLS or role change; the owner keeps
  the same Authentik user. An access token already issued to the lost device stays valid until it
  expires, because PS Service verifies access tokens locally.

### Rotating Authentik's secrets manually

`scripts/deploy-ps-prod.sh` has no flag to rotate Authentik's secrets. Because
Authentik's `secret_key`/Postgres password and the PS Postgres passwords are generated
and persisted by the chart itself (a `lookup`+`randAlphaNum` idiom — see [Secret provisioning and
rotation](#authentik) above), the same `deploy-ps-prod.sh` process has no Key-Vault-staged value to
rotate, and no comparable rotation flag exists for any other Helm-generated,
`existingSecret`-gated credential in this repo (`llm.existingSecret`,
`psPostgres.*.existingSecret`). An automated rotation would require
`deploy-ps-prod.sh` to also know `CHART_REF`/`VALUES_PROD_FILE` and drive `helm upgrade` itself — a
materially more complex script surface. Rotation is
a **fully manual, multi-step procedure** an operator must perform correctly by hand:

Both of Authentik's secrets live in the one `policy-system-authentik-credentials` Secret, so they
rotate together:

1. **Delete the Secret** so the chart's own `lookup` finds nothing to reuse:
   ```bash
   kubectl delete secret policy-system-authentik-credentials
   ```
2. **Re-run the Helm release** — this regenerates both `AUTHENTIK_SECRET_KEY` and
   `AUTHENTIK_POSTGRESQL__PASSWORD` fresh, via the chart's own `lookup`+`randAlphaNum` idiom (the
   template cannot predict the new values in advance):
   ```bash
   helm upgrade --install policy-system oci://ghcr.io/mindovermachine-dev/charts/policy-system \
     -f charts/policy-system/values-prod.yaml <same --set overrides as the original deploy>
   ```
3. **Read the freshly-generated Postgres password back out of the Secret** (never print it to a
   shared terminal/log):
   ```bash
   NEW_PW=$(kubectl get secret policy-system-authentik-credentials \
     -o jsonpath='{.data.AUTHENTIK_POSTGRESQL__PASSWORD}' | base64 -d)
   ```
4. **`ALTER USER` the live Authentik Postgres role to match** — a plain `postgres` image only ever
   reads `POSTGRES_PASSWORD` on a genuinely empty data directory (first-ever init), so step 2 alone
   leaves the *database's* real password unchanged; skipping this step silently desyncs the new
   Secret value from the live role and locks Authentik out of its own DB on its next restart:
   ```bash
   kubectl exec deploy/policy-system-authentik-postgres -- \
     psql -U authentik -c "ALTER USER authentik WITH PASSWORD '$NEW_PW';"
   ```
5. **Roll-restart both Authentik Deployments** so the new `secret_key` takes effect — the
   server/worker pods cache their whole config at process start (`envFrom: secretRef`, never
   re-read), and rotating `secret_key` also invalidates every existing Authentik session:
   ```bash
   kubectl rollout restart deployment/policy-system-authentik-server \
     deployment/policy-system-authentik-worker
   ```

Never print a secret value, old or new, to a shared terminal or log — `$NEW_PW` in step 3 should
be handled the same way any other credential is (a local shell variable, not echoed).

`--rotate-key` (the Azure LLM API key) is unaffected by this change — see [above](#--rotate-key).

---

## Naming & Idempotency

Every name is deterministic — computed from the subscription ID via `subscription_hash8`
(`scripts/lib/deploy-llm-common.sh`, first 8 hex characters of `sha256(subscription-id)`) — so a
rerun against the same subscription always computes the same names and finds what a prior run
already created.

| Resource | Name pattern | Function | Shared with `deploy-llm.sh`? |
| --- | --- | --- | --- |
| Resource group | `rg-policy-system` | `RESOURCE_GROUP_NAME` constant | Yes — both scripts target the same group |
| `AIServices` account | `policy-system-llm-<hash8>` | `llm_account_name` | Yes — same function, same computed name for a given subscription |
| Key Vault | `kv-ps-llm-<hash8>` | `llm_keyvault_name` | Yes — same function, same computed name |
| AKS cluster | `aks-policy-system-<hash8>` | `aks_cluster_name` | No — specific to this script |
| Public DNS label | `ps-<hash8>` | `dns_label` | No — specific to this script |

`aks_cluster_name`/`dns_label` were added to the existing, shared
`scripts/lib/deploy-llm-common.sh` rather than a new lib — one naming lib, one
`RESOURCE_GROUP_NAME`, sourced by both scripts. Because the resource-group, account, and Key
Vault naming functions are shared, running both scripts against the *same* subscription resolves
to the *same* resource group, `AIServices` account, and Key Vault (see [Open
Risks](#open-risks--follow-ups)).

---

## Region Selection & Quota

Same four EU-only candidate regions as `deploy-llm.sh` (`swedencentral`, `francecentral`,
`westeurope`, `germanywestcentral`), validated by `validate_region_candidates` against that fixed
allowlist. `select_region` probes each in configured order via `az cognitiveservices model list`
and picks the first where both configured models are `GenerallyAvailable` at the configured SKU;
`validate_capacity_range` then checks the configured capacities against that region's live
reported min/max.

`deploy-ps-prod.sh` carries its own copy of this logic with six numeric-correctness fixes found
during the exploratory spike that are not present in `deploy-llm.sh`:

1. **Null capacity minimum** — `model_capacity_range` coalesces a `null` `capacity.minimum` (SKUs
   with no enforced floor, e.g. `DataZoneStandard`) to `0` instead of crashing bash arithmetic on
   the literal string `"null"`.
2. **Real quota-usage key** — `quota_usage_key` builds the actual `az cognitiveservices usage
   list` entry key (`OpenAI.<Sku>.<ModelName>`, e.g. `OpenAI.DataZoneStandard.gpt-5.4-mini`)
   instead of `deploy-llm.sh`'s uncorrected literal `"chat"`/`"embed"` keys, which never match any
   real entry.
3. **Empty usage list is not a hard fail** — `model_usage_entry_exists` skips (with a printed
   note) the quota check for a model/SKU Azure reports no usage entry for at all, rather than
   reading that as zero remaining quota.
4. **Float-safe quota arithmetic** — `model_remaining_quota` computes `limit - currentValue` in
   `jq` (with `floor`), since Azure reports these as floats bash's `$(( ))` cannot parse.
5. **No false quota failure on rerun** — `check_quota` skips a model's quota check entirely once
   its deployment already exists (`deployment_exists`), since an existing deployment's own
   capacity already counts against `currentValue`, which would otherwise make an unchanged rerun
   read as "0 remaining."
6. **`--model-version` is resolved and passed** — `model_version` reads `.model.version` from the
   already-fetched `model list` response and feeds it into `ensure_deployment`'s
   `--model-version` flag, which Azure's `account deployment create` now hard-requires.

**Quota is pooled per subscription/data-zone, not per region** — switching candidate regions
cannot work around exhausted quota; a quota failure is a hard stop with a message to request an
increase, and no other region is tried in response to it (region fallback happens only on a
model-*availability* failure).

---

## Security & Permission Model

- **RBAC preflight is read-only**, same posture as `deploy-llm.sh` — the script never grants
  subscription-scope roles itself; it stops and tells the operator what's missing.
- **No CI/CD identity, no stored long-lived credentials.** Everything runs under the operator's
  own interactive `az login` session. No service-principal branch exists (§0.5 of this issue's
  implementation plan) — deferred as a follow-on, same as `deploy-llm.sh`.
- **AKS is AAD- and Azure-RBAC-integrated**, with local (certificate-based) Kubernetes accounts
  disabled (`--disable-local-accounts`) — cluster access is gated through Entra identities, not a
  shared cluster-admin certificate.
- **The AKS RBAC grant is cluster-scoped, not subscription-scoped** — the deploying identity gets
  "Azure Kubernetes Service RBAC Cluster Admin" only at this specific cluster's resource ID.
- **Azure CNI network policy is enabled at the cluster level** (`--network-policy azure`), and
  the chart's own `NetworkPolicy` restricts both FalkorDB ingress (to `ps-service` pods only) and
  Authentik's Postgres ingress (to Authentik's own server/worker pods only, port 5432 —
  `psPostgres`/Authentik network policy) — the cluster flag alone creates no restriction by itself; the chart resources
  are the actual enforcement.
- **Key Vault uses access-policy authorization** (matching `deploy-llm.sh`'s reference vault),
  granting the deploying identity `get/list/set` on secrets, scoped to that vault only — its one
  remaining job is staging the Azure LLM API key; Authentik's
  `secret_key`/Postgres password and the PS Postgres passwords are generated by the Helm chart
  itself and never touch Key Vault.
- **Invite-code generation is admin-only, not any-authenticated-user** —
  enforced entirely by Authentik's own built-in RBAC on the Invitation-object API/UI, with no
  custom authorization code in this chart or script; the owner the script creates is
  the only account with admin rights immediately after install. That person is both the Authentik
  administrator and PS's `SystemOwner` — acceptable for a single-owner deployment; splitting the
  two later is a role change. Re-running the script is the owner-recovery path for an owner with
  no passkey, and `--reset-owner-passkey` for a lost or stolen device, both gated by cluster
  access.
- **Public exposure is real** — unlike the Local Test path, this script's endpoint is reachable
  over the public internet once DNS propagates, secured by a genuine Let's Encrypt certificate
  and PS Service's own existing OIDC bearer-token validation, not by network
  isolation. Of Authentik, only the eight allowlisted end-user path prefixes are public (see
  [Authentik](#authentik)); the admin UI and admin API are not.
- **Key rotation is manual, not automatic.** `--rotate-key` remains an on-demand script command
  (same hygiene-tool posture as `deploy-llm.sh`). Rotating Authentik's secrets is
  a fully manual `kubectl`/`helm` procedure with no dedicated script flag — see [Rotating
  Authentik's secrets manually](#rotating-authentiks-secrets-manually). Nothing rotates on a
  schedule either way.
- **Secrets are never logged.** The raw LLM API key/token is only ever compared or forwarded to
  `az`/`kubectl` by `deploy-ps-prod.sh`, never printed — the closing summary names secret *identifiers*
  only, and the HTTPS URL, never a value. Authentik's `secret_key` and both Postgres passwords are
  generated and consumed entirely by Helm/Kubernetes — `deploy-ps-prod.sh` never sees
  their values at all, and neither `helm install`/`helm upgrade`'s own stdout/stderr nor `helm
  history`'s revision diff ever echoes a Secret's contents (verified live; this chart also defines
  no `NOTES.txt`).

---

## Out of Scope

- **No service-principal/non-interactive auth branch** — user-only identity resolution, same as
  `deploy-llm.sh`; tracked as a follow-on, not implemented here.
- **No least-privilege custom RBAC role** — the subscription-scope Owner/Contributor preflight is
  an accepted tradeoff, not a production-grade least-privilege design.
- **No automated teardown.** Cleanup remains a documented, not scripted, set of commands.
- **No multi-region/multi-cluster/HA topology** — one fixed 2-node AKS cluster shape
  (`Standard_D4as_v7`) per subscription, not evaluator-tunable.
- **No chart version pinning by this script** — `CHART_REF` tracks no explicit `--version`; a
  chart release landing between runs is picked up on the next `helm upgrade --install`.

---

## Open Risks & Follow-ups

- **The AKS VM-size/quota preflight mechanism (`check_aks_vm_size`) is new design, not
  empirically verified against a live subscription** — unlike every other Azure interaction in
  this script, the exploratory spike this script is built from left this specific check
  undischarged (documented there as a manual step). Re-verification against a real subscription
  is recommended before relying on it at the same confidence level as the rest of this script.
- **Running `deploy-llm.sh` and `deploy-ps-prod.sh` against the same subscription targets the same
  resource group, `AIServices` account, and Key Vault** — both scripts share `RESOURCE_GROUP_NAME`
  and the `llm_account_name`/`llm_keyvault_name` naming functions in
  `scripts/lib/deploy-llm-common.sh`. This is not a defect in either script individually, but an
  operator moving from evaluating locally (Local Test path) to a production deployment in the
  *same* subscription should be aware the LLM backend resources are reused, not duplicated.
  Whether that reuse is desirable or should be forced apart (e.g. a distinguishing name segment)
  has not been decided.
- **No live-Azure re-verification of the full TLS chain by this script's own test
  suite** — the unauthenticated-401 half is proven by PS Service's existing OIDC test suite
, and the Ingress/TLS manifest shape is proven locally, but the live "a real
  certificate is issued and the liveness probe answered 200 through it" claim is evidenced only by a one-time
  empirical run during this script's development, not re-exercised automatically on every change.
- **The production Ingress allowlist and owner flow were verified on `kind`, not on AKS**: the real script and `values-prod.yaml` ran against `ingress-nginx` with a stand-in `az` and
  the cert-manager/Let's Encrypt steps skipped, proving the eight-path allowlist, the blocked admin
  paths, and a passkey enrolment through the Ingress. That run used Ingresses applied by the
  script; the chart-rendered Ingresses are covered by chart unit tests and the script by fake-based
  tests of call order. AKS's managed NGINX add-on, real Let's Encrypt issuance through this flow,
  reuse of an existing certificate when the release takes over an Ingress, first-install
  convergence within the helm wait, and real Azure resources were not exercised.
- **`invite_user` on production needs a PS Service release that supports
  `PS_AUTHENTIK_PUBLIC_URL`.** The invitation API is only reachable in-cluster, so PS Service
  builds the invitee's link on a separate public URL; the repository has that support but no
  published release does yet (3.11.0 lacks it), so until one ships the link carries the in-cluster
  address and must be rewritten by hand. It was not exercised end to end through PS Service on
  production.
- **Failed passkey autofill sign-ins are not scored.** Autofill identifies the user from the
  assertion itself, so a failure there carries no username and does not count toward the
  lockout (see [Authentik](#authentik)); only failures for a typed username do.
- **Authentik's shipped `default-authentication-flow` remains reachable by its direct URL.** The
  brand does not use it and it is not modified, so it still offers a password stage to an account
  that has a password (none has one by policy). On an install upgraded from an earlier revision,
  a reputation Deny binding left on that flow is not removed and has no effect on `ps-login`.
- **`scripts/ps-upgrade.sh` reuse is unit-tested, not live-verified**: it upgrades with
  `--reset-then-reuse-values` so the values this flow adds (bootstrap owner, Authentik URLs,
  local-TLS values) survive, checked against a fake `helm` only.
- **Depends on the same open items `customer-azure-llm-bootstrap.md` already tracks** for the
  shared LLM-provisioning half: quota-exhaustion has no automated remedy beyond detection, and a
  subscription lacking access to all four candidate regions is not yet handled with a specific
  remedy.
- **Real AKS production resource-footprint numbers for the bundled Authentik (server + worker +
  Postgres) alongside FalkorDB/PS Service/LLM workloads on the existing 2-node `Standard_D4as_v7`
  shape are still not measured.** This remains unmeasured: the deployment footprint was explicitly left
  "not covered" by the exploratory spike as "the one number still needed before
  final sign-off." A live dev AKS cluster
  (`aks-policy-system-4cda1ab1`/`rg-policy-system`) already exists and could be used directly for
  a follow-up measurement session.
- **Single-use invite links are consumed by the first request that resolves them, not only by the
  intended user's own completed enrollment** — confirmed live during this issue's own end-to-end
  verification, where an exploratory `curl` probe (no persisted session) silently burned a
  single-use invite without ever completing the enrollment flow. This is Authentik's own designed
  `Invitation` semantics, not a defect, but it means distributing an invite link through a channel
  that auto-previews/prefetches URLs (some chat clients' link-unfurling bots, some email security
  scanners) risks invalidating the invite before the real recipient ever clicks it. No mitigation
  is implemented; operators choosing a distribution channel for invite links should be aware of
  this.
