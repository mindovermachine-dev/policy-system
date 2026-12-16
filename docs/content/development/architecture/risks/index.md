---
title: Risks and open questions
description: The known risks of the architecture, what limits them and what is undecided.
---

## Security

### Drafts can be read by every user

`run-cypher` and `get-policy` show a Policy, with its Standards and Controls, in every status. A draft is therefore visible to every logged-in user.

**Accepted.** Hiding drafts would need rules per user inside the graph. See [Policy Lifecycle](../ps-service/policy-lifecycle/).

### Regulation text can influence the language model

Domain Mapper sends the text of an external regulation to a language model. Text that is written to mislead the model could
produce false Requirements, Obligations or Capabilities. Ingestion never removes content, so they would stay until a person finds them.

The text is marked off from the instructions and is never part of the system prompt. There is no other protection, and false content is not
detected. See [Domain Mapper](../ps-service/domain-mapper/).

**Open.** Needs a design.

### Internal documents are trusted

An internal document is checked against a schema, but not for whether its content is true. It is stored largely as submitted, so a misleading
document puts false content directly into the graph, from Role to Control.

Only a `ComplianceOfficer` can submit a document, and its Policies, Standards and Controls arrive as drafts.

**Open.** Needs a design.

### FalkorDB is not encrypted

FalkorDB holds the whole compliance graph, which shows a company's gaps and controls in one place. Neither its storage nor its connection has
encryption specified, and the chart sets no password.

A NetworkPolicy lets only PS Service connect to it. A cluster without support for network policies, such as `kind`, ignores that.

**Open.** Needs a decision.

### Secrets are not rotated automatically

PS Service reads its secrets from Kubernetes Secrets. The production script also stores the language model key in Azure Key Vault, and
replaces it there when an operator runs `--rotate-key`. The cluster does not get the new key by itself. See
[Azure deployment](../azure-deployment/#--rotate-key).

**Open.** Automatic rotation is not designed.

### No rate limit

PS Service does not limit how many requests a client sends. Only the number of ingestion runs at the same time has a limit.

**Open.** Needs a decision before PS Service is open to many clients.

## Quality of the graph

### A repeated extraction can create duplicates

A language model can word the same text differently each time. The id of a Role, Obligation or Capability is a hash of
its text, so a run that is repeated after a failure can create a second node with the same meaning.

Company Merge finds Capabilities and Roles that are close, and a Compliance Officer can merge duplicates with [Graph Cleanup](../ps-service/graph-cleanup/). Nothing prevents
the duplicates.

**Open.** Needs a design for extraction that can be repeated safely, or for matching by meaning within one regulation.

### Near misses wait for a person

When two Capabilities or Roles are close but not close enough, Company Merge keeps both and records a near miss. The run continues. A Compliance Officer
[decides](../ps-service/company-merge/) whether to merge them, and the instrument cannot be exported until then.

**Open.** Nobody is notified of a new near miss. This matters more when the check for amendments gets a scheduler.

### The graph cannot follow a changed model

There is no way to migrate existing nodes when the [domain model](../../../reference/domain-model/) changes, for example when a property gets a new name.

Policy Lifecycle fills in a missing `version` and `status` when it reads an older Policy. Restore refuses an artifact with another `schema_version`.

**Open.** Deferred until a change needs existing nodes to get new ids or names.

## Performance

### No measured limits

No action has been load-tested. The times on the component pages, such as the 2 seconds for a query, are drafts.

**Open.** Run a load test before a timeout or a capacity decision depends on one of them.

## Not designed

| Subject | State |
| --- | --- |
| Policy Editor, a client to write policies from scratch | Not specified. The workflow behind it exists: drafts, proposal, approval and rejection work through MCP tools |
| Ingesting policies from PDF files | Not specified |
| A report of what an amendment changed | Neither its form nor how it is made is decided |
| A scheduler for the amendment check | A person starts every check |
| Amendments of national laws that implement a directive | There is no common EU source to ask. See [Directives and national law](../../../concepts/directives/) |
