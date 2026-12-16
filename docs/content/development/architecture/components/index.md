---
title: Components
description: Every component of PS Service and PS-Cli, what it is responsible for and its domain path.
---

This is the list of all components in Policy System. A component must be listed here before it gets a page of its own, and the page uses the same name and
domain path. Package names in `ps-service/src/ps_service/` follow from the domain path, as described in the
[Python standard](../../coding-standards/python/#project-structure).

## PS Service

| Component | Key responsibilities | Domain path |
| --- | --- | --- |
| [Ingestion](../ps-service/ingestion/) | Fetch the structure and text of a regulation or directive from Cellar/ELI through an adapter for that source, and store it unchanged as a native graph. Take an internal document, give its content ids and store it as a baseline graph | ps.service.ingestion |
| [Domain Mapper](../ps-service/domain-mapper/) | Derive Roles, Requirements, Obligations and Capabilities from a native graph with a language model, into one baseline graph per regulation. Not used for internal documents | ps.service.domainmapper |
| [Company Merge](../ps-service/company-merge/) | Merge baseline graphs into the one company graph. Match Capabilities across sources, and keep Roles, Requirements and Obligations per source. Record each match by meaning as a `ResolvedCapability` marker, which later ingestions and restores follow. Save computed embeddings on the baseline, so that a later merge does not compute them again | ps.service.companymerge |
| [Export](../ps-service/export/) | Write the baseline and native graph of an ingested instrument to a curated artifact with checksums and a schema version. Add missing embeddings first, so that a restore needs no language model. Reached through `POST /exports` | ps.service.export |
| [Restore](../ps-service/restore/) | Verify an artifact before any write, then load it with all its graphs or none, without a language model. Import its Policies, Standards and Controls as drafts of the person who restores it | ps.service.restore |
| [Curated Source](../ps-service/curated-source/) | Fetch the catalog and the artifacts from an HTTP(S) address while the service runs. Let an administrator change that address without a restart. Fail, and never use old data, when the address or the setting cannot be read | ps.service.curatedsource |
| [Invitations](../ps-service/invitations/) | Create invitations and the first owner's passkey link in Authentik, with the service's own credential and never a token of the caller | ps.service.invitations |
| [Query Engine](../ps-service/query-engine/) | Run read-only Cypher queries. Report a graph without content as an error, not as an empty result | ps.service.queryengine |
| [Domain Schema](../ps-service/domain-schema/) | Define the labels, properties, edges and cardinality of the graph in code. Generate the tables of the domain model, the schema for internal documents and the answer of `get-domain-concepts` from it, and fail a check when a copy differs | ps.service.domainschema |
| [MCP Interface](../ps-service/mcp-interface/) | Offer all MCP tools, check who may call each one and pass the call to the component behind it | ps.service.mcpinterface |
| [Authentication](../ps-service/authentication/) | Verify OIDC bearer tokens for REST and MCP with one shared verifier. Refuse to start without an identity provider or the bypass for local tests | ps.service.auth |
| [Authorization](../ps-service/authorization/) | Check access roles (`AccessRole`) and access rules (`AccessRule`) for REST and MCP. Store the role assignments and record every change through Audit. Refuse when the store is unavailable | ps.service.authz |
| [Policy Lifecycle](../ps-service/policy-lifecycle/) | Move a Policy, with its Standards and Controls, from draft to proposed, approved and deprecated. Prevent owners from approving their own Policy. Link a new version to the old one on approval | ps.service.policylifecycle |
| [Graph Cleanup](../ps-service/graph-cleanup/) | Let a Compliance Officer find duplicate Capabilities, Obligations and Roles and merge them, reverse a merge, split a Capability or release it from a draft Policy. Each edit needs a passkey approval and is recorded before it is applied | ps.service.graphcleanup |
| [Regulatory Change Monitor](../ps-service/regulatory-change-monitor/) | Ask Cellar/ELI for newer versions of regulations and directives, run the whole pipeline for each, and mark the old version as superseded last. A person starts the check | ps.service.changemonitor |
| [LLM Interface](../ps-service/llm-interface/) | Send the chat requests of Domain Mapper and the embedding requests of Company Merge and Export to the provider through LiteLLM. Keep provider details out of those components | ps.service.llminterface |
| [Logging](../ps-service/logging/) | Write structured JSON log entries, and give each run an id so that it can be followed from start to end | ps.service.logging |
| [Dependency Health](../ps-service/dependency-health/) | Remember whether FalkorDB, the state Postgres, the graph replay, the passkey-signing Postgres, the language model and Cellar/ELI worked the last time. The first three decide readiness. The names of failing dependencies are shown only by `/status` to a caller with a valid bearer token | ps.service.dependencyhealth |
| [Metrics](../ps-service/metrics/) | Offer operational metrics at `GET /metrics` in the Prometheus format: requests, unhealthy dependencies, ingestion runs and waiting log entries. Anonymous, in-cluster only and never through the chart ingress | ps.service.metrics |
| [Passkey Signing](../ps-service/passkey-signing/) | Bind an action to an approval that a person signs with a passkey. Store passkeys and pending approvals in `ps_signing`, and serve the browser pages. Independent of the login | ps.service.passkeysigning |
| [Audit](../ps-service/audit/) | Keep an insert-only, hash-chained record of who did what to what, and when. Check the details of each action against its type, return rows newest first, and verify the chain on request. It does not detect a superuser who rewrites the whole chain consistently | ps.service.audit |
| [Graph Write Gateway](../ps-service/graph-write-gateway/) | The only way to write to a graph. Record each group of writes in the mutation log, then apply it to FalkorDB. Rebuild a graph from the log and verify it. Refuse labels that are not allowed, and refuse a write that cannot be logged | ps.service.graphgateway |
| [Persistence](../ps-service/persistence/) | Connect to the state Postgres and apply the migrations of every component at startup, under a lock. Run the admin-credential provisioning step, which creates the tables that belong to the owner role, and verify at startup that it ran | ps.service.persistence |
| [Runtime Config](../ps-service/runtime-config/) | Store the settings that can change while the service runs, each with a type and a validator. Record every change in the same transaction through Audit | ps.service.runtimeconfig |
| [Ingestion Runs](../ps-service/ingestion-runs/) | Run ingestions that were started over MCP in the background, up to a limit, and store their status and result so that the caller can ask for them | ps.service.ingestionruns |
| [Process Harness](../ps-service/process-harness/) | Read the configuration, probe the dependencies once and start the service. `/status` is the only client-facing status surface. `/livez` and `/readyz` are orchestrator-only and in-cluster, with no Ingress route | ps.service.main |

Eight components write to the graphs, all through the gateway: Ingestion, Domain Mapper, Company Merge, Restore, Policy Lifecycle, Graph Cleanup,
Regulatory Change Monitor (the link from an old version to the new one) and Export (embeddings).

## PS-Cli

| Component | Key responsibilities | Domain path |
| --- | --- | --- |
| [Command Interface](../ps-cli/#command-interface) | Define the commands, call the handler of each one, and turn every failure into an exit status | ps.cli.commandinterface |
| [Context Configuration](../ps-cli/#context-configuration) | Find the address of PS Service from the environment, a flag or files. Create, select and list contexts | ps.cli.contextconfiguration |
| [Operator Authentication](../ps-cli/#operator-authentication) | Log in with the OIDC device flow, and keep one refresh token per context in protected storage. Access tokens stay in memory | ps.cli.operatorauthentication |
| [Service Client](../ps-cli/#service-client) | Call `/status`, `/ingestions` and `/exports` with a timeout, a token and the certificates that the operating system trusts. Turn failures into readable errors | ps.cli.serviceclient |
| [Intake Validation](../ps-cli/#intake-validation) | Check an internal document against the packaged schema before anything is sent | ps.cli.intakevalidation |
