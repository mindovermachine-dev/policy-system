---
title: Use cases
description: What Policy System is for, and which components make each use case work.
---

The architecture is derived from these four use cases. Each one is valuable to a customer on its own.

| Use case | Starts with | Components |
| --- | --- | --- |
| [UC-1](#uc-1-select-and-add-a-regulation) | Skill `ps-ingest-regulation` or `ps-restore-instrument`, over MCP | [Ingestion](../ps-service/ingestion/), [Domain Mapper](../ps-service/domain-mapper/), [Company Merge](../ps-service/company-merge/), or [Restore](../ps-service/restore/) |
| [UC-2](#uc-2-govern-internal-regulations) | `ps-cli ingest document`, over REST | [Ingestion](../ps-service/ingestion/), [Company Merge](../ps-service/company-merge/) |
| [UC-3](#uc-3-ask-compliance-questions) | Skill `ps-qna`, over MCP | [MCP Interface](../ps-service/mcp-interface/), [Query Engine](../ps-service/query-engine/) |
| [UC-4](#uc-4-detect-and-absorb-an-amendment) | Skill `ps-check-regulations`, over MCP | [Regulatory Change Monitor](../ps-service/regulatory-change-monitor/), then as UC-1 |

Ingestion only adds and merges. Adding a regulation never changes or deletes what the customer already has.

## UC-1: Select and add a regulation

**A Compliance Officer selects an EU regulation and ingests it, then selects and ingests another. The company graph
then holds both, merged into one.**

An ingestion run has four stages:

1. **Ingestion** fetches the regulation from Cellar/ELI and stores its structure and text.
2. **Extraction**, in Domain Mapper, adds the Roles and Requirements to the baseline graph of the regulation.
3. **Derivation**, also in Domain Mapper, adds the Obligations and Capabilities.
4. **Merge**, in Company Merge, merges the baseline into the company graph. The result is ready for questions.

A curated instrument needs no language model. PS Service fetches its finished artifact from the curated content source, and
Restore loads it with the same result: content is added and merged. [Export](../ps-service/export/) made the artifact earlier.

## UC-2: Govern internal regulations

**A company adds its own Engineering Practices standard to the company graph.**

An internal regulation uses the same [domain model](../../../reference/domain-model/) as an external one, with `source_type: internal`.
A person writes the whole chain in the document, from Role to Control. No part of it is derived by a language model, so Domain Mapper is not used.

Ingestion gives each item its id (`ps_service.ingestion.adapters.internal_seed`). Company Merge then matches the Capabilities with those that
already exist, or creates new ones. It imports the Policies, Standards and Controls as drafts that belong to the person who submitted the document, and never merges
them with existing ones. The edges `GOVERNED_BY`, `SUPPORTED_BY` and `IMPLEMENTED_BY` connect the chain from Capability to Control.

The document can be written by a Policy Manager, but only a user with the `ComplianceOfficer` role can submit it.

## UC-3: Ask compliance questions

**An Engineering Manager asks a question in Claude and gets an answer from the company graph.**

The skill sends read-only Cypher queries to PS Service and explains the result. Questions can be about EU regulations and about the company's own policies.

If the graph has no content yet, the answer is an explicit error that says so. It is not the same as a query that finds nothing. Query Engine
decides this, so every client gets the same answer.

## UC-4: Detect and absorb an amendment

**A regulation in the company graph is amended. Policy System detects it and adds the new version, and keeps the old one.**

A Compliance Officer starts the check. There is no scheduler yet; the goal is that it runs on its own.

1. Regulatory Change Monitor asks Cellar whether a newer consolidated version exists of each `active` regulation and directive.
2. For each one it finds, it runs the full pipeline again: Ingestion → Domain Mapper → Company Merge.
3. It links the old version to the new one with `SUPERSEDED_BY` as the last write, only after Company Merge has returned. So a version is
   never marked as superseded while the Obligations and Capabilities of the new one are missing.

A failed run leaves the prior version `active`, and the next check resumes at the first missing stage. If an older version was
linked without being mapped and merged, the next check finds that and it is repaired once. The history of the old version is never changed or deleted.

To test this, ingest an older consolidated version of a real regulation as the starting point. The check must
find the newer version in Cellar and ingest it.

## Not covered

| Use case | State |
| --- | --- |
| Write and approve policies | Works through the skills `ps-author-policy` and `ps-policy-lifecycle`, and [Policy Lifecycle](../ps-service/policy-lifecycle/). It has no UC number. A Policy Editor client is not designed |
| Add policies from PDF files in bulk | Not designed |
