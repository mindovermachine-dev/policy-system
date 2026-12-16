---
title: Import an internal document
description: Turn an internal policy, standard or procedure into a file that Policy System can import.
---

Import your own policies, standards and procedures, so that questions about the compliance graph cover them too. An AI assistant
turns your documents into a JSON file in the [intake format](../../reference/intake-format/). You review the file and import it
with `ps-cli`.

## Before you start

You need:

- `ps-cli`, [installed and signed in](../../install/client/#optional-install-ps-cli)
- The role `ComplianceOfficer`
- Your documents, for example as Word files, wiki pages, PDFs or slides

The assistant can be Claude, ChatGPT, Copilot or similar. Your documents go to that service, so choose one that your organization
allows for confidential content.

## 1. Let an assistant write the file

1. Open a chat with the assistant.
2. Attach your documents and the
   [intake format](https://raw.githubusercontent.com/mindovermachine-dev/policy-system/main/docs/content/reference/intake-format/index.md).
3. Send this prompt:

   ```text
   I'm attaching our internal policy/standard documents. Using the JSON format specification
   attached, extract:
   - every distinct Role (a type of person/team the policy assigns duties to),
   - every distinct Requirement (a specific "shall"/"must"/"should" statement, with its
     section or clause reference),
   - the Obligation each Requirement creates (a duty, attributed to exactly one Role),
   - the technical or organizational Capability each Obligation requires.

   Produce a single JSON file that follows the format's node/edge shape exactly. Use short,
   readable local ids of your own choosing (e.g. "role-1", "obl-least-privilege") — never
   invent ids that look like the internal role_..._<hash> format. Reuse the same Capability id
   whenever two Obligations require conceptually the same capability, even if worded
   differently in the source text.
   ```

4. Save the answer as a `.json` file.

The prompt does not ask for Policies, Standards, Controls, practice areas or risk paths, because those are your own decisions. To
include them, add them to the file yourself.

## 2. Review the file

The answer is a first draft. Check that:

- every Obligation belongs to the right Role, and to only one
- Obligations that need the same Capability use the same one, and not two with slightly different names
- every `source_ref` names a place that exists in your document
- the `id` of the instrument is the one you want to keep, such as `ENGPRAC-3.0`

## 3. Import the file

```bash
ps-cli ingest document <document_path>.json
```

If the file breaks a [rule of the format](../../reference/intake-format/#what-is-refused), the command names the problem and nothing is
written. Correct the file and run the command again. For other errors, see
[Troubleshooting](../../operate/troubleshooting/#ingestion).

Policies, Standards and Controls are imported as drafts that you own. To put them into force, propose them for approval. See
[Policies, Standards and Controls](../../concepts/policies/).

## Import a new version

:::caution[A new file replaces the old one]
Always import the complete document. PS Service removes everything from the graphs of the instrument that the new file does not
contain.
:::

The graphs of an instrument belong to its short name, the part of the `id` before the version. A file with a new version in the `id`
therefore replaces the instrument rather than adding a second one, and the nodes and edges of the previous version are deleted. The previous
version stays only in the mutation log and in files that you exported.

Policies, Standards and Controls that already exist in the company graph are not changed, also when they were approved in the
meantime.
