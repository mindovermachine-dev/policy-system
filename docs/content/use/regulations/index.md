---
title: Load regulations
description: Restore a curated regulation, ingest one from EUR-Lex, list what is loaded and check for amendments.
---

A new server has an empty graph and cannot answer questions until you load something. There are two ways:

| | Restore | Ingest |
| --- | --- | --- |
| What you can load | The instruments in the curated catalog, external and internal | Any regulation with a CELEX number, also one that is in the catalog |
| How long it takes | Less than an ingestion, because the content is already extracted | Minutes. One measured run of the Cyber Resilience Act took about 10. |
| What it needs | The catalog source | The language model |

Restoring, ingesting and checking for amendments need the role [`ComplianceOfficer`](../../reference/roles/).

## See what is loaded

```text
Use the ps-list-ingested skill to show what is in the graph.
```

The list comes from the live graph, not from the catalog.

## Restore from the catalog

1. List the catalog:

   ```text
   Use the ps-get-catalog-listing skill to list the curated catalog.
   ```

2. Restore an instrument by its id:

   ```text
   Use the ps-restore-instrument skill to restore CRA-1.0.
   ```

3. If the result shows `near_miss_reviews_created` above 0, [review the near misses](../near-misses/). They are Capabilities that
   are similar to one in the graph, but not similar enough to be used as the same.

## Ingest from EUR-Lex

1. Find the CELEX number:
   1. Search for the title on [eur-lex.europa.eu](https://eur-lex.europa.eu), and open the regulation.
   2. Open the **Document information** tab.
   3. Copy the **CELEX number**. It has 10 characters, such as `32016R0679`.
2. Choose a short name. It becomes part of the id of the instrument, and is stored in upper case: `cra` becomes `CRA`.
3. Ask Claude to ingest the regulation:

   ```text
   Use the ps-ingest-regulation skill to ingest 32016R0679 as gdpr.
   ```

4. Confirm the number and the short name. Claude then reports each stage as it starts: ingestion, extraction, derivation and
   merge.
5. If Claude stops checking before the run ends, it gives you a run id. The run continues on the server. Do not submit it
   again. Ask later:

   ```text
   check run <run_id>
   ```

The ingestion is refused if the CELEX number is already ingested, under any short name, or if another CELEX number uses the short
name. For other errors, see [Troubleshooting](../../operate/troubleshooting/#ingestion).

## Check for amendments

```text
Use the ps-check-regulations skill to check every regulation for amendments.
```

Claude asks you to confirm, because an amendment that is found is ingested at once, with the full pipeline. One check covers every
external instrument in the graph, and you cannot select one. The result names the outcome for each instrument.
