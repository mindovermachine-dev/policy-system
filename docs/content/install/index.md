---
title: Install Policy System
description: What you install, who does it and which page to follow.
---

A Policy System installation has two parts:

1. **The server.** An operator sets it up once for the organisation, on a Kubernetes cluster.
2. **Your computer.** Everyone who uses Policy System connects Claude to the server.

:::caution[The server installation is experimental]
It has been tested on a local Kubernetes cluster only. Do not rely on it for a real deployment yet.
See [what has been verified](#verification-status).
:::

## Which page do I need?

| You want to | Go to |
| --- | --- |
| Set up a server on your own Kubernetes cluster | [Install the server](./server/) |
| Set up a server from your own Git repository with Argo CD | [Install with Argo CD](./argocd/) |
| Have a script create a cluster and a server on Azure | [Install on Azure with the script](./azure/) |
| Use Ollama, or your own Azure models | [Connect a language model](./language-model/) |
| Let users log in with an existing account | [Use your own identity provider](./identity-provider/) |
| Use a server that someone else has set up | [Set up your computer](./client/) |

## Verify a release

Releases come with signed attestations (older releases have none). They show that our release workflow built the server image and
the `ps-cli` wheel from the release's tagged commit. Each release also has a CycloneDX SBOM (a list of the components and their
versions) for each image platform and for the wheel. The SBOMs are assets of the GitHub Release and are listed in `SHA256SUMS`.

You need the [GitHub CLI](https://cli.github.com/). Replace `<version>` with the release, for example `13.1.0`.

Check that our release workflow built the image:

```bash
gh attestation verify oci://ghcr.io/mindovermachine-dev/ps-service:<version> \
  --owner mindovermachine-dev \
  --signer-workflow mindovermachine-dev/policy-system/.github/workflows/on_semver.yml
```

Check the SBOM of each platform. First list the digests of the platforms (`linux/amd64` and `linux/arm64`):

```bash
docker buildx imagetools inspect ghcr.io/mindovermachine-dev/ps-service:<version>
```

Then run this for each digest:

```bash
gh attestation verify oci://ghcr.io/mindovermachine-dev/ps-service@<digest> \
  --owner mindovermachine-dev \
  --predicate-type https://cyclonedx.org/bom
```

Check the `ps-cli` wheel, its build and then its SBOM:

```bash
gh release download <version> --repo mindovermachine-dev/policy-system --pattern 'ps_cli-*.whl'
gh attestation verify ps_cli-<version>-py3-none-any.whl --owner mindovermachine-dev
gh attestation verify ps_cli-<version>-py3-none-any.whl --owner mindovermachine-dev \
  --predicate-type https://cyclonedx.org/bom
```

## Verification status

| Part | Verified | Not verified |
| --- | --- | --- |
| [Evaluator](../get-started/evaluate/) | See [Supported scenarios](../get-started/evaluate/#supported-scenarios) | See [Verify the evaluator](../development/evaluator-verification/#open-checks) |
| [Azure script](./azure/) | On a local cluster (`kind`) with ingress-nginx and a stand-in for the Azure CLI, without cert-manager and Let's Encrypt. See [below](#azure-script-on-kind). | Anything on AKS. See [below](#azure-script-on-aks). |
| [Helm](./server/) | Not on a production cluster | A production cluster |
| Login from Claude | Claude Code, and parts of Claude Desktop. See [Which Claude surfaces reach your deployment](./client/#which-claude-surfaces-reach-your-deployment). | claude.ai, and the plugin on a live production deployment |
| [Invitations](../operate/access/#invite-a-user) in production | That the link is built from the public address, by unit tests | An invitation through PS Service, from start to end |

### Azure script on kind

The real `scripts/deploy-ps-prod.sh` and its Azure values file were used. The run showed that:

- The Ingress routes exactly the [eight public paths of Authentik](../reference/production-security/#public-paths-of-authentik), and
  blocks the admin UI and the admin APIs.
- The owner can register a passkey through the link on the public address. No request of the flow was blocked.
- A second run leaves the owner as is.

In that run, the script applied the Ingress. The chart creates the Ingresses now. Unit tests and render checks cover that, but it has not
been observed on a cluster.

### Azure script on AKS

None of these has been verified:

- The managed NGINX add-on of AKS.
- The certificate from Let's Encrypt.
- The real Azure resources.
- That an existing certificate and its Secret are kept when the Helm release takes over an Ingress from an older installation.
- That a first installation on an empty cluster is ready within the 10 minutes that Helm waits.
