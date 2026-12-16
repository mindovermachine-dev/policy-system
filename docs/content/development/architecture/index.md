---
title: Architecture
description: The parts of Policy System, who uses them and how they work together.
---

Policy System stores EU regulations and a company's own regulations and policies in one compliance graph, and answers
questions about it. It can also detect when an EU regulation is amended.

| Page | What it describes |
| --- | --- |
| [Use cases](./use-cases/) | What the system is for |
| [Components](./components/) | Every component of PS Service and PS-Cli, with its domain path |
| [PS Service](./ps-service/) | The backend, one page for each component |
| [PS-Cli](./ps-cli/) | The command line client |
| [ps-client](./ps-client/) | The design of a native client, which is not built |
| [Azure deployment](./azure-deployment/) | How the production script builds an installation in Azure |
| [Language model setup on Azure](./azure-language-model/) | How an evaluator gets language models in Azure |
| [Risks and open questions](./risks/) | What is accepted, undecided or not designed |

## The system and its surroundings

```mermaid
graph TB
    subgraph Clients["Clients"]
        PSCli{{PS-Cli}}
        Plugin{{Policy System Plugin<br/>in Claude}}
        Browser{{Browser}}
        PolicyEditor{{Policy Editor}}
    end

    subgraph Platform["External services"]
        Cellar{{Cellar/ELI<br/>EU regulations}}
        LLMProvider{{LLM Provider}}
        CuratedContentSource{{Curated Content Source<br/>catalog and artifacts}}
    end

    subgraph PolicySystem["Policy System"]
        PSService[PS Service]
        FalkorDB[(FalkorDB<br/>compliance graphs)]
        PSPostgres[(PS Postgres<br/>ps_state, ps_signing)]
        Authentik[Authentik<br/>identity provider<br/>with its own Postgres]
    end

    PSCli -->|"REST: status, ingest an internal document, export an instrument"| PSService
    PSCli -->|"OIDC device login"| Authentik
    Plugin -->|"MCP: questions, ingestion, policies, administration"| PSService
    Plugin -->|"OIDC login"| Authentik
    Browser -->|"sign an approval with a passkey"| PSService
    Browser -->|"log in, enrol a passkey"| Authentik
    PolicyEditor -.->|"REST: write policies (not designed)"| PSService

    PSService -->|"Cypher: read knowledge graph, and write through the Graph Write Gateway (Ingestion, Domain Mapper, Company Merge, Policy Lifecycle, Graph Cleanup, Regulatory Change Monitor, Export and Restore)"| FalkorDB
    PSService -->|"state, audit trail, mutation log, passkey approvals"| PSPostgres
    PSService -->|"keys to verify tokens, invitations"| Authentik

    Cellar -->|"text, structure, citations, amendments"| PSService
    PSService -->|"chat and embedding requests through LiteLLM"| LLMProvider
    CuratedContentSource -->|"catalog, and the artifact of one instrument"| PSService

    style PSCli fill:#90CAF9,stroke:#333,stroke-width:2px,color:#333
    style Plugin fill:#90CAF9,stroke:#333,stroke-width:2px,color:#333
    style Browser fill:#90CAF9,stroke:#333,stroke-width:2px,color:#333
    style PolicyEditor fill:#90CAF9,stroke:#333,stroke-width:2px,color:#333,stroke-dasharray: 5 5
    style Cellar fill:#FFD54F,stroke:#333,stroke-width:2px,color:#333
    style LLMProvider fill:#FFD54F,stroke:#333,stroke-width:2px,color:#333
    style CuratedContentSource fill:#FFD54F,stroke:#333,stroke-width:2px,color:#333
    style PSService fill:#4DB6AC,stroke:#333,stroke-width:2px,color:#FFFFFF
    style FalkorDB fill:#81C784,stroke:#333,stroke-width:2px,color:#333
    style PSPostgres fill:#81C784,stroke:#333,stroke-width:2px,color:#333
    style Authentik fill:#4DB6AC,stroke:#333,stroke-width:2px,color:#FFFFFF,stroke-dasharray: 5 5
```

Blue is a client, yellow an external service, teal a container and green a data store. A dashed border means optional
(Authentik) or not designed (Policy Editor).

Clients reach the data only through PS Service. They have no access to FalkorDB or PS Postgres.

## Clients

- PS-Cli is a command line client (`ps-cli`) that is installed separately from PS Service, like `gh` or `az`. It shows the status of
  PS Service, sends an internal document for ingestion, exports an instrument and keeps a list of PS Service targets. It uses
  only the HTTP endpoints of PS Service. Operators log in through the OIDC device flow. See [PS-Cli](./ps-cli/).
- PS Question Skill is the skill `ps-qna` of the Policy System Plugin, which logs in as the OIDC client `ps-cli`. The skill turns a
  question into read-only Cypher queries, sends them over MCP and explains the result. The whole plugin uses one MCP connector,
  with the authorization-code grant and PKCE.
  Your provider must know that client, because Dynamic Client Registration is not used and PS Service refuses a token whose `aud` is not `PS_AUTH_AUDIENCE`. See
  [which Claude surfaces reach a deployment](https://github.com/mindovermachine-dev/policy-system/blob/main/docs/artifacts/installation-guide.md#which-claude-surfaces-reach-your-deployment)
  and [other identity providers](../../install/identity-provider/#check-that-claude-can-use-your-provider).
- The other skills of the plugin ingest, restore and check regulations, clean up duplicates, write and approve policies, and manage
  users, roles and the audit trail.
- A browser is needed to log in and to sign an approval with a passkey.
- Policy Editor is an idea for a client to write a Policy, Standard or Control from scratch. It is not designed. Today the skills
  `ps-author-policy` and `ps-policy-lifecycle` do this.

## External services

| Service | What PS Service gets from it | Why |
| --- | --- | --- |
| Cellar/ELI, from the EU Publications Office | The structure of a regulation, the text of each element, its ELI citation and its amendments | It is the authoritative source, and each element has an address. Extracting the same from a PDF is not deterministic |
| LLM Provider, through LiteLLM | Chat and embedding results. LiteLLM supports Ollama, Azure Foundry, AWS Bedrock, Anthropic, OpenAI and others | It derives the graph from the text, without tying the system to one vendor |
| Curated Content Source, an HTTP(S) address | `catalog.json` and the artifact of one instrument: manifest, baseline and native graph. The default is the folder `curated-content` in the public repository | An instrument can be restored without a checkout of the repository and without a language model |

## Containers

This table is the source for the diagram above and for the [component list](./components/).

| Container | What it does | Domain path |
| --- | --- | --- |
| PS Service | The backend, for one company (single-tenant). It has a REST API and an MCP interface, ingests and merges regulations, runs read-only Cypher queries and restores curated instruments | `ps.service` |
| PS-Cli | The command line client. It never reaches the graph, the state database or the container runtime | `ps.cli` |
| FalkorDB | Stores the compliance graphs and runs the Cypher queries of PS Service. Its content is rebuilt from the mutation log in PS Postgres | `ps.falkordb` |
| PS Postgres | Stores the state of PS Service in two databases. `ps_state` has the audit trail, role assignments, runtime settings, ingestion runs and the mutation log, which is the authoritative record of the graphs. `ps_signing` has passkeys and pending approvals | `ps.postgres` |
| Authentik | The bundled third-party identity provider, with its own Postgres. It issues the OIDC tokens that PS Service verifies, and has an invitation API that PS Service calls. It can pass the login on to the company's own provider | none |

### Why they are separate

FalkorDB runs in its own container so that it can be patched without a new build or deployment of PS Service. PS Postgres is separate for its
own reason: a role without login owns the insert-only tables of the mutation log, so the role of PS Service
cannot change or drop them.

FalkorDB and PS Postgres are always deployed. Authentik is off by default in the chart, but both deploy scripts turn it on.

### Units without an architecture page

These have no components of their own.

| Unit | What it is | Described in |
| --- | --- | --- |
| FalkorDB | Third-party database, reached with Cypher over the Redis protocol | [Helm values](../../reference/helm-values/) |
| PS Postgres | Third-party database with a start script from the chart. The schema belongs to Persistence | [Persistence](./ps-service/persistence/) |
| Authentik and its Postgres | Third-party identity provider, configured by a blueprint in the chart | [Identity provider](../../reference/identity-provider/) |
| Policy System Plugin, in `ps-skills/ps-plugin/`, and its marketplace file `.claude-plugin/marketplace.json` | Skills, rubrics and one MCP connector, with no program code. Each `SKILL.md` describes its own skill | [MCP Interface](./ps-service/mcp-interface/) and `ps-skills/readme.md` |
| `curated-content/` | Versioned data that PS Service fetches while it runs | [Curated Source](./ps-service/curated-source/) and `curated-content/README.md` |
| Helm chart `policy-system` | Packages the containers, except PS-Cli | [Helm values](../../reference/helm-values/) |
| `scripts/`, `.github/`, `.claude/skills/`, `.agents/skills/` | Tools for maintainers, operators and CI. They are not deployed | [Install](../../install/) and [Operate](../../operate/), for the scripts that operators run |
| `ps-test-support`, `ps-test-plugin` | Packages for tests only | none |
| The ps-client mockup | A static design | [Mockup](./ps-client/mockup/) |

## Deployment

PS Service runs as a container, on Kubernetes or for example Podman. Two scripts deploy the same Helm chart. Both
include the bundled Authentik and create the first user, who becomes `SystemOwner` and enrols a passkey through a link. There is no password.

| | Evaluator | Production |
| --- | --- | --- |
| Script | `scripts/deploy-ps-eval.sh` | `scripts/deploy-ps-prod.sh` |
| Cluster | Local `kind` on Podman | Azure AKS in the customer's own subscription, with Entra ID and Azure RBAC |
| Language model | Set up first with `scripts/deploy-llm.sh` and `scripts/sync-llm-secrets-to-kind.sh` | Set up by the same script |
| HTTPS | Port `30443`, with a certificate of a local CA | Public, with a Let's Encrypt certificate |
| Open to the network | PS Service and the login paths of Authentik | The same |
| Authentik admin UI | Through `kubectl port-forward` only | The same |

The evaluator also needs HTTPS: a passkey works only in a secure browser context, and `ps-cli` accepts only an issuer that uses `https`
or is on the same computer. Browsers and the operating system must therefore trust the local CA.

See [Try Policy System](../../get-started/evaluate/), [Evaluator security](../../reference/evaluator-security/) and [Azure deployment](./azure-deployment/).

## Who uses what

| User | Uses | For |
| --- | --- | --- |
| Compliance Officer | Plugin, `ps-cli` | Ingest, restore and check regulations, ingest internal documents, clean up duplicates, ask questions |
| Policy Manager | Plugin | Write, approve and reject policies, ask questions |
| Legal Counsel, Security Architect, Risk Manager, DevOps and Engineering, Auditor, Software Engineer, Security Engineer, Engineering Manager | Plugin | Ask questions |
| System Admin | `ps-cli`, plugin | Check the status, invite users, manage roles, read the audit trail, set the curated content source |

These are kinds of people. The [access roles](./ps-service/authorization/) that PS Service checks are fewer. Every logged-in user
can ask questions and write a policy draft. Ingestion needs `ComplianceOfficer`, and approval needs `PolicyManager`.

EU GDPR and EU NIS2 apply to the system itself.
