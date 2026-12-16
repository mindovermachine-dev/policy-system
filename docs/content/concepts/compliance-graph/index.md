---
title: The compliance graph
description: How Policy System connects a regulation to your policies and controls.
---

Policy System stores regulations and your own policies in one graph, so that you can follow a duty from the article that
states it to the control that proves it is met.

```mermaid
graph LR
    RegulatoryInstrument -->|DEFINES| Role
    RegulatoryInstrument -->|EXPRESSES| Requirement
    Role -->|HAS| Obligation
    Requirement -->|SATISFIED_BY| Obligation
    Obligation -->|REQUIRES| Capability
    Capability -->|GOVERNED_BY| Policy
    Policy -->|SUPPORTED_BY| Standard
    Standard -->|IMPLEMENTED_BY| Control
    PracticeArea -->|COVERS| Capability
    PracticeArea -->|OWNS| Policy
    RiskPath -->|MITIGATED_BY| Capability
    RiskPath -->|VERIFIED_BY| Control

    classDef regulatory fill:#E3F2FD,stroke:#1565C0,color:#0D47A1
    classDef governance fill:#FFF3E0,stroke:#EF6C00,color:#E65100
    class RegulatoryInstrument,Role,Requirement,Obligation,Capability regulatory
    class Policy,Standard,Control,PracticeArea,RiskPath governance
```

Blue nodes come from regulatory text. Orange nodes are written by your organization.

## The nodes

| Node | What it is | Example |
| --- | --- | --- |
| Regulatory instrument | A source of duties: a law, an international standard, or your own internal standard | GDPR |
| Role | An actor that the instrument gives duties to | Controller |
| Requirement | What must, must not or should be true, as one paragraph of the instrument states it | GDPR Art. 25(1) |
| Obligation | A duty of one Role | Conduct a risk assessment |
| Capability | What an organization must have to fulfil Obligations, technical or organizational | Security logging |
| Policy | Your commitment on how one or more Capabilities are achieved, with an owner and a review cycle | Data protection policy |
| Standard | How one Policy is put into practice: procedures, specifications and tests | Log retention standard |
| Control | A check, automated or manual, that one Standard is followed | Daily log retention check |
| Practice area | An engineering area that groups Capabilities and owns Policies | Secure development lifecycle |
| Risk path | A risk seen across the whole graph, used to find gaps | Secure build and release |

## Two layers

The chain from regulatory instrument to Control is the *compliance spine*. It carries the evidence: which text demands
what, and what you do about it.

Practice areas and risk paths are a *classification layer* on top. They help you assign, scope and report, and they can
change when your organization changes, because no duty depends on them.

## Regulations meet at the Capability

Roles, Requirements and Obligations belong to one instrument and are never shared with another. GDPR gives a controller
72 hours to report a personal data breach, and NIS2 asks for an early warning within 24 hours. These are different duties,
with different triggers, deadlines and authorities, so one shared Obligation would be wrong for both.

Both duties do need the same thing: a way to notify about incidents. The Capability is therefore the first node that
instruments share. Its id comes from its name alone, so every instrument that needs "Incident Notification" leads to
the same node. You write one Policy for it instead of one for each regulation.

A Capability has at most one Policy, but one Policy can govern several Capabilities. If two parts of the business need
different rules, they need two Capabilities, not two Policies for the same one. A Capability without a Policy is a gap.

## Example

The curated content of GDPR and of the internal Engineering Practices Policy (`ENGPRAC-1.0`) meet at one Capability:

```mermaid
graph LR
    GDPR["GDPR-1.0<br/>(external)"] -->|DEFINES| Controller["controller"]
    GDPR -->|EXPRESSES| ReqG["GDPR-1.0_req_art_25.1"]
    Controller -->|HAS| OblG["Ensure Default Privacy by<br/>Design and by Default"]
    ReqG -->|SATISFIED_BY| OblG
    OblG -->|REQUIRES| Cap["Privacy by Design<br/>and Default"]

    ENG["ENGPRAC-1.0<br/>(internal)"] -->|DEFINES| DPO["Data Protection Officer"]
    ENG -->|EXPRESSES| ReqE["ENGPRAC-1.0_req_4_9"]
    DPO -->|HAS| OblE["Implement Data Protection<br/>and Privacy Engineering"]
    ReqE -->|SATISFIED_BY| OblE
    OblE -->|REQUIRES| Cap

    Cap -->|GOVERNED_BY| Pol["Data Protection and Privacy<br/>Engineering Policy"]
    Pol -->|SUPPORTED_BY| Std1["Default Data<br/>Minimization Standard"]
    Pol -->|SUPPORTED_BY| Std2["Privacy-by-Design<br/>Review Standard"]
    Std1 -->|IMPLEMENTED_BY| Ctrl1["Automated Default Data<br/>Minimization Scan"]
    Std2 -->|IMPLEMENTED_BY| Ctrl2["Privacy-by-Design Review<br/>Completion Check"]
```

GDPR itself brings no Policy. The Policy comes from the internal document, and because GDPR leads to the same Capability,
it also covers the GDPR duty. The diagram leaves out the other Requirements and Controls of this chain.

## External and internal instruments

| | External | Internal |
| --- | --- | --- |
| What it is | EU legislation, an international standard or national law | A standard that your organization wrote |
| How it arrives | Its text is fetched, and a language model extracts the nodes | You write the nodes in an [intake document](../../reference/intake-format/) |
| How far it reaches | To the Capability, always | To the Control, if you include Policies |

Both kinds use the same nodes and relationships. A question about the graph does not have to know which kind it is
looking at.

Every node that a language model extracts has a `confidence`: how certain the model was. It is always recorded, because
it cannot be recovered later. Policies, Standards, Controls, practice areas and risk paths are written by people and have
none.

## New versions

An external instrument is not edited when the law changes. The new version is ingested as a new instrument, and the old one
is marked `superseded` and linked to it with `SUPERSEDED_BY`. The history stays in the graph.

A new version of an internal document replaces the old one, and the nodes and relationships of the old version are deleted.
See [Import a new version](../../use/internal-documents/#import-a-new-version).
