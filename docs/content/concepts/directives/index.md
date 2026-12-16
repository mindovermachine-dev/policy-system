---
title: Directives and national law
description: Why an EU Directive is modelled differently from a Regulation, and what that means for your questions.
---

An EU Regulation such as GDPR binds companies directly, with one text for the whole EU. A Directive such as NIS2 binds the
member states, and each writes its own law to implement it. A company in Germany owes what the German law says, which can
differ from the French law in scope, sanctions and reporting details.

:::caution
PS Service cannot ingest national law yet. Today you get the text of the Directive itself, which is not the text that
binds a company. The national part of this page describes the model that is ready for it.
:::

## One node for the Directive, one for each country

The Directive is one regulatory instrument, with the Roles and Requirements of its own text. Each national law is a
separate instrument with its own Roles, Requirements and references, and a `TRANSPOSES` relationship to the Directive.

One node for everything would be simpler, but a duty would then have either an invented source or a source that hides the
differences between countries. A national law is also stored in full, not as a list of differences. If a country
repeats a provision word for word, the graph holds that Requirement twice.

The duties meet at the Capability, as they do for any other instrument:

```mermaid
graph LR
    DE["NIS2-DE-1.0<br/>(national law)"] -->|TRANSPOSES| EU["NIS2-1.0<br/>(directive)"]
    FR["NIS2-FR-1.0<br/>(national law)"] -->|TRANSPOSES| EU
    EU -.-> OblEU["Report significant<br/>incidents to the CSIRT"]
    DE -.-> OblDE["Report significant<br/>incidents to the BSI"]
    FR -.-> OblFR["Report significant<br/>incidents to the ANSSI"]
    OblEU -->|REQUIRES| Cap["Incident Notification"]
    OblDE -->|REQUIRES| Cap
    OblFR -->|REQUIRES| Cap
```

The dotted lines stand for the Roles and Requirements in between. The three Obligations stay separate because each names
a different authority.

## Choose what you ask about

The Directive and the national laws lead to the same Capabilities, so a question must say which of them it means. Use
`instrument_type` and `jurisdiction` of the instrument.

| Question | Instruments to use |
| --- | --- |
| What do we owe in Germany? | Every Regulation, and for each Directive the national law of Germany. Its reference is the one that applies. Use the Directive only if the national law is not in the graph. |
| What would we owe if we opened an office in Italy? | The same, with Italy. This works for every country in the graph, also where you have no office. |
| What does NIS2 demand in total? | The Directive and all its national laws. Count Capabilities, because repeated provisions would make you count Requirements and Obligations twice. |
| Where does the German law fall short of the Directive? | What the Directive leads to, without what the German law leads to |

## What the graph does not tell you

If a country has no node, its law is not in the graph. That can mean that nobody has ingested it, or that the country has
not passed it yet. The graph does not know which, and it does not record whether a country is late.
