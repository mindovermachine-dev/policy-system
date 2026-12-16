---
title: PS Service
description: The components of PS Service, what each one does and how they work together.
---

PS Service is the backend of Policy System. It turns regulations and internal documents into a compliance graph, merges
them into one graph for the company, and answers questions about it.

It does five things:

- Ingest the structure and text of EU regulations from Cellar/ELI, and internal documents from the customer.
- Derive Roles, Requirements, Obligations and Capabilities from them. An internal document also brings its own Policies,
  Standards and Controls.
- Merge the result into the company graph, where sources converge only at Capability.
- Answer read-only Cypher queries over MCP. There is no REST route for queries.
- Detect amendments and ingest the new version.

## Architectural pattern

PS Service is a pipeline with a separate query surface, not a layered web application:

- **Ingestion pipeline**, one step after the other for each instrument: [Ingestion](./ingestion/), [Domain Mapper](./domain-mapper/),
  [Company Merge](./company-merge/).
- **Query surface**, read-only and without state: [Query Engine](./query-engine/), reached through [MCP Interface](./mcp-interface/).
- **Support**: the other components. [Regulatory Change Monitor](./regulatory-change-monitor/) starts the pipeline, and every graph write goes
  through the [Graph Write Gateway](./graph-write-gateway/).

A thin REST layer (`ps-service/src/ps_service/api/`) sends requests to these components. It is wiring, not a component;
[Process Harness](./process-harness/) lists its modules. REST and MCP run in the same process and use the same token
verifier. Every REST route needs a token, except those listed under [Authentication](./authentication/).

## Components

| Component | Domain path | What it does |
| --- | --- | --- |
| [Ingestion](./ingestion/) | `ps.service.ingestion` | Fetches a regulation from Cellar/ELI, or takes an internal document, and stores its structure in the native graph of that instrument |
| [Domain Mapper](./domain-mapper/) | `ps.service.domainmapper` | Reads a native graph and, with a language model, derives Roles, Requirements, Obligations and Capabilities from it |
| [Company Merge](./company-merge/) | `ps.service.companymerge` | Merges the graph of one instrument into the company graph `policy_system`, where Capabilities of different sources converge |
| [Export](./export/) | `ps.service.export` | Writes an ingested instrument to a curated artifact with checksums and a schema version |
| [Restore](./restore/) | `ps.service.restore` | Verifies a curated artifact and loads it into a deployment, with no language model call |
| [Curated Source](./curated-source/) | `ps.service.curatedsource` | Fetches the curated catalog and its artifacts from a configurable HTTP(S) source |
| [Invitations](./invitations/) | `ps.service.invitations` | Creates single-use enrollment invitations, and the passkey link of the first owner, in Authentik |
| [Query Engine](./query-engine/) | `ps.service.queryengine` | Runs read-only Cypher queries against the company graph |
| [MCP Interface](./mcp-interface/) | `ps.service.mcpinterface` | Offers the tools of PS Service over MCP and checks who may call each of them |
| [Authentication](./authentication/) | `ps.service.auth` | Verifies OIDC bearer tokens for REST and MCP with one shared verifier |
| [Authorization](./authorization/) | `ps.service.authz` | Checks access roles and access rules, and stores the role assignments |
| [Policy Lifecycle](./policy-lifecycle/) | `ps.service.policylifecycle` | Moves Policies, with their Standards and Controls, from draft to proposed, approved and deprecated |
| [Graph Cleanup](./graph-cleanup/) | `ps.service.graphcleanup` | Lets a Compliance Officer find duplicates and merge, split, release or unmerge them with a signed approval |
| [Regulatory Change Monitor](./regulatory-change-monitor/) | `ps.service.changemonitor` | Polls Cellar/ELI for amendments and starts the ingestion of the new version |
| [LLM Interface](./llm-interface/) | `ps.service.llminterface` | Sends chat and embedding requests to the configured language model provider through LiteLLM |
| [Logging](./logging/) | `ps.service.logging` | Writes structured JSON log entries and gives each run an id |
| [Dependency Health](./dependency-health/) | `ps.service.dependencyhealth` | Keeps the last known state of each dependency |
| [Metrics](./metrics/) | `ps.service.metrics` | Offers operational metrics at `GET /metrics` in the Prometheus format, in-cluster only |
| [Passkey Signing](./passkey-signing/) | `ps.service.passkeysigning` | Binds a privileged action to an approval that a person signs with a passkey |
| [Audit](./audit/) | `ps.service.audit` | Keeps the insert-only, hash-chained record of who did what to what |
| [Graph Write Gateway](./graph-write-gateway/) | `ps.service.graphgateway` | The only path for graph writes: records each write in the mutation log, then applies it to FalkorDB |
| [Persistence](./persistence/) | `ps.service.persistence` | Connects to the state Postgres and applies the migrations of every component |
| [Runtime Config](./runtime-config/) | `ps.service.runtimeconfig` | Stores the settings that can change while the service runs |
| [Ingestion Runs](./ingestion-runs/) | `ps.service.ingestionruns` | Tracks the ingestions that were started over MCP and run in the background |
| [Process Harness](./process-harness/) | `ps.service.main` | Starts and stops the service, and answers `/livez` and `/readyz` |
| [Domain Schema](./domain-schema/) | `ps.service.domainschema` | Defines the labels, properties and relationships of the compliance graph in code, and generates the documents that list them |

## Component diagram

```mermaid
graph TB
    subgraph External["External"]
        Cellar{{Cellar/ELI}}
        LLMProvider{{LLM Provider}}
        PSSkill{{PS Question Skill}}
        CuratedContentSource{{Curated Content Source}}
        Authentik{{Authentik}}
    end

    subgraph PSService["PS Service"]
        subgraph Pipeline["Ingestion Pipeline"]
            Ingestion[Ingestion]
            DomainMapper[Domain Mapper]
            CompanyMerge[Company Merge]
        end

        subgraph Curation["Curation"]
            Export[Export]
            Restore[Restore]
            CuratedSource[Curated Source]
        end

        subgraph QuerySurface["Query Surface"]
            QueryEngine[Query Engine]
            MCPInterface[MCP Interface]
        end

        subgraph AccessControl["Access Control"]
            Authentication[Authentication]
            Authorization[Authorization]
            PasskeySigning[Passkey Signing]
            Invitations[Invitations]
        end

        subgraph Governance["Governance"]
            PolicyLifecycle[Policy Lifecycle]
            GraphCleanup[Graph Cleanup]
            Audit[Audit]
            GraphWriteGateway[Graph Write Gateway]
            Persistence[Persistence]
            RuntimeConfig[Runtime Config]
            IngestionRuns[Ingestion Runs]
        end

        ChangeMonitor[Regulatory Change Monitor]
        LLMInterface[LLM Interface]
        Logging[Logging]
        LogFiles[(logs/)]
        DependencyHealth[Dependency Health]
        Metrics[Metrics]
        ProcessHarness[Process Harness]
    end

    FalkorDB[(FalkorDB)]
    PSPostgres[(PS Postgres: ps_state, ps_signing)]

    Cellar -->|"regulation text, structure, ELI citations"| Ingestion
    ChangeMonitor -->|"poll for amendments"| Cellar
    ChangeMonitor -->|"trigger re-ingestion"| Ingestion
    ChangeMonitor -->|"submit succession and re-ingest marker groups (native graph, policy_system)"| GraphWriteGateway

    %% Graph Write Gateway and its edges (a module outside the gateway package reaches FalkorDB only through the read-only handle or the gateway itself): the edges of Ingestion, the Domain Mapper, Company Merge, Policy Lifecycle, Graph Cleanup, the Regulatory Change Monitor, Export and Restore all go through the gateway. No module outside the gateway package reaches FalkorDB except through the gateway's read-only handle and the gateway itself
    Ingestion -->|"submit native graph writes"| GraphWriteGateway
    DomainMapper -->|"read native graph"| FalkorDB
    DomainMapper -->|"submit per-regulation baseline graph writes"| GraphWriteGateway
    CompanyMerge -->|"read per-regulation baseline graph"| FalkorDB
    CompanyMerge -->|"submit company graph writes"| GraphWriteGateway
    CompanyMerge -->|"submit Capability embedding backfills ({short}_baseline)"| GraphWriteGateway

    Export -->|"read {short}_baseline / {short}_native"| FalkorDB
    Export -->|"read unresolved PendingReview ids of every reviewable kind (policy_system, via list_pending_reviews)"| FalkorDB
    Export -->|"submit the Capability, Policy and Role embedding backfill group ({short}_baseline)"| GraphWriteGateway
    Restore -->|"submit one group across {short}_native / {short}_baseline / policy_system, applied by swap"| GraphWriteGateway

    CuratedContentSource -->|"catalog.json; manifest/baseline/native.json"| CuratedSource
    CuratedSource -->|"get/set/reset override"| RuntimeConfig
    CuratedSource -->|"fetched, unverified artifact"| Restore
    MCPInterface -->|"delegates to"| CuratedSource

    DomainMapper -->|"extraction calls"| LLMInterface
    CompanyMerge -->|"semantic convergence calls (embeddings)"| LLMInterface
    Export -->|"RouteEmbedding calls"| LLMInterface
    LLMInterface -->|"chat/embedding"| LLMProvider

    QueryEngine -->|"read"| FalkorDB
    MCPInterface -->|"delegates to"| QueryEngine
    PSSkill -->|"MCP: submit query"| MCPInterface

    MCPInterface -->|"verify bearer token"| Authentication
    Authentication -->|"OIDC discovery, JWKS"| Authentik
    Authentication -->|"log entries"| Logging

    MCPInterface -->|"grant/revoke/list access roles; enforce_role_gate (declared tool gates), check_role"| Authorization
    CuratedSource -->|"SystemAdmin check"| Authorization
    Authorization -->|"read/write access_role_assignments (ps_state)"| PSPostgres
    Authorization -->|"record/query audit_events"| Audit
    Authorization -->|"log entries"| Logging

    MCPInterface -->|"create/propose/approve/reject/revert/edit policy drafts"| PolicyLifecycle
    PolicyLifecycle -->|"read Policy/Standard/Control tree (policy_system)"| FalkorDB
    PolicyLifecycle -->|"submit Policy/Standard/Control tree writes"| GraphWriteGateway
    PolicyLifecycle -->|"record policy.* audit events"| Audit
    PolicyLifecycle -->|"check_role / resolve_active_roles"| Authorization

    MCPInterface -->|"discover/preview/approve/check duplicate-node cleanup (ComplianceOfficer)"| GraphCleanup
    GraphCleanup -->|"read (policy_system)"| FalkorDB
    GraphCleanup -->|"submit merge/release/unmerge writes"| GraphWriteGateway
    GraphCleanup -->|"check_role(ComplianceOfficer), re-checked at execution (a refused Role merge or unmerge records a failed row)"| Authorization
    GraphCleanup -->|"create/check pending approvals"| PasskeySigning
    GraphCleanup -->|"record capability.*/obligation.* audit events; read merge history"| Audit
    PasskeySigning -->|"execute registered action on signed assertion"| GraphCleanup
    GraphCleanup -->|"log entries"| Logging

    MCPInterface -->|"merge-near-misses: read review sides, create one batch approval"| GraphCleanup
    PasskeySigning -->|"read/write pending_approvals, signing_credentials (ps_signing)"| PSPostgres
    PasskeySigning -->|"log entries"| Logging

    MCPInterface -->|"invite-user: create Authentik invitation"| Invitations
    Invitations -->|"POST invitation (service credential)"| Authentik

    MCPInterface -->|"start-ingestion / get-ingestion-status"| IngestionRuns
    IngestionRuns -->|"read/write ingestion_runs (ps_state)"| PSPostgres
    IngestionRuns -->|"record ingestion_run.* audit events"| Audit
    Ingestion -->|"record sync ingestion_run.* audit events (REST + MCP orchestration)"| Audit
    ChangeMonitor -->|"record amendment_check ingestion_run.* audit events"| Audit
    Export -->|"record export.instrument system audit event"| Audit
    Restore -->|"record instrument.restore audit events"| Audit
    MCPInterface -->|"record near_miss.resolve audit events (REST + MCP orchestration)"| Audit
    Invitations -->|"record user.invite audit events"| Audit
    RuntimeConfig -->|"record runtime_config.* audit events"| Audit
    RuntimeConfig -->|"read/write runtime_config (ps_state)"| PSPostgres
    Audit -->|"read/write audit_events (ps_state)"| PSPostgres

    ProcessHarness -->|"apply_pending_migrations (audit, authz, runtime_config, ingestion_runs)"| Persistence
    ProcessHarness -->|"verify_privileged_migrations (graph_gateway, read-only)"| Persistence
    ProcessHarness -->|"start the startup replay in the background; stop the drift check, the replay and the reconciler at shutdown"| GraphWriteGateway
    Persistence -->|"connect / migrate (ps_state)"| PSPostgres
    Persistence -->|"privileged provisioning (admin)"| PSPostgres
    Persistence -->|"log entries"| Logging
    GraphWriteGateway -->|"apply writes; replay"| FalkorDB
    GraphWriteGateway -->|"append/read mutation log (ps_state)"| PSPostgres
    GraphWriteGateway -->|"log entries"| Logging

    Ingestion -->|"record health"| DependencyHealth
    LLMInterface -->|"record health"| DependencyHealth
    Persistence -->|"record health (ps_state)"| DependencyHealth
    GraphWriteGateway -->|"record health"| DependencyHealth
    Audit -->|"record health (ps_state)"| DependencyHealth
    RuntimeConfig -->|"record health (ps_state)"| DependencyHealth
    IngestionRuns -->|"record health (ps_state)"| DependencyHealth
    PasskeySigning -->|"record health (ps_signing)"| DependencyHealth
    DependencyHealth -->|"read for /readyz and /status"| ProcessHarness

    ProcessHarness -->|"startup and /readyz re-probe CheckConnectivity"| FalkorDB
    ProcessHarness -->|"startup CheckConnectivity"| LLMInterface
    ProcessHarness -->|"startup CheckConnectivity"| Cellar
    ProcessHarness -->|"resolve_auth_context (startup)"| Authentication
    ProcessHarness -->|"require_bootstrap_owner_configured (startup)"| Authorization
    ProcessHarness -->|"require_authentik_credential_configured (startup)"| Invitations
    ProcessHarness -->|"log entries"| Logging

    Ingestion -->|"log entries"| Logging
    DomainMapper -->|"log entries"| Logging
    CompanyMerge -->|"log entries"| Logging
    Export -->|"log entries"| Logging
    Restore -->|"log entries"| Logging
    CuratedSource -->|"log entries"| Logging
    QueryEngine -->|"log entries"| Logging
    MCPInterface -->|"log entries"| Logging
    ChangeMonitor -->|"log entries"| Logging
    LLMInterface -->|"log entries"| Logging
    Logging -->|"write JSON lines"| LogFiles

    style Cellar fill:#FFD54F,stroke:#333,stroke-width:2px,color:#333
    style LLMProvider fill:#FFD54F,stroke:#333,stroke-width:2px,color:#333
    style PSSkill fill:#90CAF9,stroke:#333,stroke-width:2px,color:#333
    style CuratedContentSource fill:#FFD54F,stroke:#333,stroke-width:2px,color:#333
    style Authentik fill:#FFD54F,stroke:#333,stroke-width:2px,color:#333
    style FalkorDB fill:#81C784,stroke:#333,stroke-width:2px,color:#333
    style PSPostgres fill:#81C784,stroke:#333,stroke-width:2px,color:#333
    style LogFiles fill:#CFD8DC,stroke:#333,stroke-width:2px,color:#333

    style Ingestion fill:#4DB6AC,stroke:#333,stroke-width:2px,color:#FFFFFF
    style DomainMapper fill:#4DB6AC,stroke:#333,stroke-width:2px,color:#FFFFFF
    style CompanyMerge fill:#4DB6AC,stroke:#333,stroke-width:2px,color:#FFFFFF
    style Export fill:#4DB6AC,stroke:#333,stroke-width:2px,color:#FFFFFF
    style Restore fill:#4DB6AC,stroke:#333,stroke-width:2px,color:#FFFFFF
    style CuratedSource fill:#4DB6AC,stroke:#333,stroke-width:2px,color:#FFFFFF
    style PolicyLifecycle fill:#4DB6AC,stroke:#333,stroke-width:2px,color:#FFFFFF
    style GraphCleanup fill:#4DB6AC,stroke:#333,stroke-width:2px,color:#FFFFFF
    style QueryEngine fill:#64B5F6,stroke:#333,stroke-width:2px,color:#FFFFFF
    style MCPInterface fill:#64B5F6,stroke:#333,stroke-width:2px,color:#FFFFFF
    style ChangeMonitor fill:#B39DDB,stroke:#333,stroke-width:2px,color:#FFFFFF
    style LLMInterface fill:#B39DDB,stroke:#333,stroke-width:2px,color:#FFFFFF
    style Authentication fill:#B39DDB,stroke:#333,stroke-width:2px,color:#FFFFFF
    style Authorization fill:#B39DDB,stroke:#333,stroke-width:2px,color:#FFFFFF
    style PasskeySigning fill:#B39DDB,stroke:#333,stroke-width:2px,color:#FFFFFF
    style Invitations fill:#B39DDB,stroke:#333,stroke-width:2px,color:#FFFFFF
    style Audit fill:#B39DDB,stroke:#333,stroke-width:2px,color:#FFFFFF
    style Persistence fill:#B39DDB,stroke:#333,stroke-width:2px,color:#FFFFFF
    style GraphWriteGateway fill:#B39DDB,stroke:#333,stroke-width:2px,color:#FFFFFF
    style RuntimeConfig fill:#B39DDB,stroke:#333,stroke-width:2px,color:#FFFFFF
    style IngestionRuns fill:#B39DDB,stroke:#333,stroke-width:2px,color:#FFFFFF
    style DependencyHealth fill:#B39DDB,stroke:#333,stroke-width:2px,color:#FFFFFF
    style ProcessHarness fill:#B39DDB,stroke:#333,stroke-width:2px,color:#FFFFFF
    style Logging fill:#B39DDB,stroke:#333,stroke-width:2px,color:#FFFFFF
```

**Diagram legend:**

- **Hexagon shapes (yellow/blue):** External systems and clients
- **Cylinder (green):** Data store
- **Teal:** Ingestion pipeline and policy-lifecycle components (core internal domain writes)
- **Blue:** Query surface components
- **Purple:** Support components (access control, audit/persistence/config, dependency health, process harness)

## Domain concepts and their components

The concepts are defined in the [Domain model](../../../reference/domain-model/).

| Domain concept | Components | How it is handled |
| --- | --- | --- |
| RegulatoryInstrument | [Ingestion](./ingestion/) | Its metadata comes from the source, not from a language model. Ingestion accepts regulations and directives from Cellar/ELI. The graph model also has `national_transposition`, but nothing ingests it yet. For a directive, `effective_date` is the deadline for transposition, because that is when its obligations start to bind |
| Native structural elements | [Ingestion](./ingestion/), [Domain Mapper](./domain-mapper/) | Each source has its own structure, for example chapters and articles. An Ingestion Adapter writes it and the paired Domain Mapping Adapter reads it. A new source needs a new pair of adapters, not a change to a shared schema |
| Role | [Domain Mapper](./domain-mapper/), [Company Merge](./company-merge/), [Graph Cleanup](./graph-cleanup/) | Belongs to one instrument. Roles are never merged automatically: close pairs become near misses for a person to review |
| Requirement | [Domain Mapper](./domain-mapper/) | Belongs to one instrument and is never converged |
| Obligation | [Domain Mapper](./domain-mapper/), [Graph Cleanup](./graph-cleanup/) | Belongs to one Role, so it never converges across regulations. Duties of different sources meet one step later, at Capability |
| Capability | [Domain Mapper](./domain-mapper/), [Company Merge](./company-merge/), [Graph Cleanup](./graph-cleanup/) | The only concept that converges across sources, by equal identity or by similar meaning. A `ResolvedCapability` marker records a match by meaning, so later ingestions and restores repeat it |
| Policy | [Ingestion](./ingestion/), [Company Merge](./company-merge/), [Policy Lifecycle](./policy-lifecycle/) | Written by a person through the Policy Lifecycle tools, or imported from an internal document as a draft that belongs to the importing caller |
| Standard | [Ingestion](./ingestion/), [Company Merge](./company-merge/), [Policy Lifecycle](./policy-lifecycle/) | Belongs to one Policy. Its id is derived from the Policy and its own title |
| Control | [Ingestion](./ingestion/), [Company Merge](./company-merge/), [Policy Lifecycle](./policy-lifecycle/) | Belongs to one Standard. Its id is derived from the Standard and its own title |
| PracticeArea | [Ingestion](./ingestion/), [Company Merge](./company-merge/) | Only from internal documents. Two documents that name the same one share a node, because the id is derived from the name |
| RiskPath | [Ingestion](./ingestion/), [Company Merge](./company-merge/) | As PracticeArea |

The [graph mutation log](../../../concepts/mutation-log/#vocabulary) has its own terms. None of them is a node in the graph.

| Domain concept | Component | How it is handled |
| --- | --- | --- |
| Mutation log | [Graph Write Gateway](./graph-write-gateway/) | The record of all graph content. FalkorDB is built from it |
| Log entry | [Graph Write Gateway](./graph-write-gateway/) | One change in the log |
| Transaction group | [Graph Write Gateway](./graph-write-gateway/) | The unit that a writer submits |
| Per-graph sequence | [Graph Write Gateway](./graph-write-gateway/) | The order of the entries of one graph |
| Applied marker | [Graph Write Gateway](./graph-write-gateway/) | How far a graph has followed the log |
| Digest checkpoint | [Graph Write Gateway](./graph-write-gateway/) | A recorded digest of a graph at one position |
| Canonical digest | [Graph Write Gateway](./graph-write-gateway/) | The fingerprint used to compare a live graph with a rebuilt one |

## Use case coverage

| Use case | Components | Notes |
| --- | --- | --- |
| UC-1: Select and add a regulation | [Ingestion](./ingestion/), [Domain Mapper](./domain-mapper/), [Company Merge](./company-merge/), [Ingestion Runs](./ingestion-runs/), [MCP Interface](./mcp-interface/), [Graph Write Gateway](./graph-write-gateway/) | Started with `start-ingestion` and followed with `get-ingestion-status` |
| UC-2: Govern internal regulations | [Ingestion](./ingestion/), [Company Merge](./company-merge/), [Graph Write Gateway](./graph-write-gateway/) | Domain Mapper is not used, because the document itself holds the whole chain from Role to Control. A Compliance Officer submits it with `ps-cli`. `POST /ingestions` requires the `ComplianceOfficer` role and answers 403 before any write otherwise |
| UC-3: Ask compliance questions | [MCP Interface](./mcp-interface/), [Query Engine](./query-engine/) | Over Streamable HTTP at `/mcp/`, from the `ps-mcp` connector of the Policy System Plugin (`ps-plugin`) |
| UC-4: Detect and absorb an amendment | [Regulatory Change Monitor](./regulatory-change-monitor/), [Ingestion](./ingestion/), [Domain Mapper](./domain-mapper/), [Company Merge](./company-merge/), [Graph Write Gateway](./graph-write-gateway/) | **Covered.** A check is started by a person, there is no scheduler. The new version goes through the whole pipeline, and the old version is marked as superseded last |
| Write and approve policies | [MCP Interface](./mcp-interface/), [Policy Lifecycle](./policy-lifecycle/) | Through the MCP tools. A Policy Editor client does not exist yet |

How to build a component is described in the [Python standard](../../coding-standards/python/). These pages say which
components exist and how they work together.
