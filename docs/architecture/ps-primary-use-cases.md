<!-- © 2026 Cartman ApS. All rights reserved. -->
# Policy System — Primary Use Cases

**Status:** Draft

---

## Purpose

This document defines the primary use cases of the Policy System. It is the
foundation for the system architecture: components and interfaces are derived
from these use cases, not the other way around. Each use case is designed to
be independently valuable to a customer.

## Primary Use Cases

### UC-1: Select and add a regulation to the system

**A Compliance Officer lists the available EU Regulations and from the list select and ingest one regulation, followed by selecting and ingesting another regulation resulting in the company graph having two eu regulations in a merged unified knowledge graph.**

Selecting a regulation kicks off the full ingestion pipeline for that
regulation: Regulatory Structural Ingestion (Stage 1) fetches and
structurally tags the regulation's text from Cellar/ELI; Baseline Curation
(Stage 2) maps it into the canonical, PS-domain-shaped baseline graph;
Company Merge (Stage 3) merges it into the company's single-tenant
regulatory graph. The result is a regulatory knowledge graph reflecting the selected
regulation(s), ready to query. Content operations are add/merge-only:
adding a regulation never modifies or deletes existing customer data.


### UC-2: Govern internal regulations

**A Policy Manager ingest a generic template of Engineering Practices into the company knowledge graph**

Internal regulations (e.g. an Engineering Practices standard) use the same
domain model as external ones (`source_type: internal` — see
the [Domain model](https://docs.mindovermachine.dev/policy-system/reference/domain-model/)). Unlike external regulations, Domain
Mapper is not invoked at all for internal sources: the entire compliance spine — Role,
Requirement, Obligation, and Capability, exactly as much as Policy, Standard, and Control — is
**authored directly by the Policy Manager** in that same submission and minted (canonical id
only) by Ingestion's internal-seed adapter (`ps_service.ingestion.adapters.internal_seed`) in a
single step, converging onto existing Capabilities (and Policies, for internal-SoP-derived
instances) where they already exist via Company Merge, or minting new ones otherwise
(`GOVERNED_BY`/`SUPPORTED_BY`/`IMPLEMENTED_BY` edges to existing or newly-authored Policy/
Standard/Control nodes). None of this is derived by an LLM.

### UC-3: Ask compliance questions

**An engineering manager uses the policy question skill in claud desktop to answer questions via ps service and falkordb holding the comany knowledge graph.**

This is the Policy System client layer: Whene an external client (Claude Desktop) interface with the Policy System container to answer questions about EU Regulations and Business policies


### UC-4: Automatically detect and absorb a regulatory amendment

**A tracked EU Regulation is amended at the source; the Policy System detects the change without manual intervention and updates the company knowledge graph to reflect the new version, preserving full version history.**

Regulatory Change Monitor periodically polls Cellar/ELI for amendments to Regulations already tracked in the system (`status: active`). When it detects a new consolidated version of a tracked regulation, it triggers a full re-ingestion cycle for that regulation — Ingestion → Domain Mapper → Company Merge — and links the prior version to the new one via `SUPERSEDED_BY` as the last write, only after Company Merge has returned, so a version is never marked superseded while its Obligations and Capabilities are unmapped. A failed run leaves the prior version `active` and the next sweep resumes at the first missing stage; an amendment that an earlier ingestion-only sweep already linked is repaired (mapped and merged once) by the next sweep. The result is a compliance graph that stays current with the source regulation without a Compliance Officer needing to notice the change and manually re-trigger UC-1. Content operations remain add/merge-only: absorbing an amendment never modifies or deletes the prior version's history.

**Test/acceptance scenario:** ingest an older consolidated version of a real EU regulation as the tracked baseline; confirm Regulatory Change Monitor's poll against Cellar surfaces the newer consolidated version (via Cellar's `cdm:consolidated_by`/`work_related_to` linkage) as a detected amendment, and that it triggers re-ingestion end to end.

---

*End of Document*
