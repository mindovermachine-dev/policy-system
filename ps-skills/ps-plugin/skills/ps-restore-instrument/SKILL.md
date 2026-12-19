---
name: ps-restore-instrument
description: Fetch one curated instrument's artifact (manifest, baseline, native) from the Policy System's configured curated-content source and restore it into the compliance graph, given its instrument_id.
---

# ps-restore-instrument

## Purpose

Fetch and restore one curated instrument's artifact straight from the
effective curated-content source — no locally-installed, signed ps-cli
binary or local checkout required. This replaces ps-cli's `restore
instrument` command (issue #127) with an MCP-tool-backed equivalent
reachable by any MCP-capable client.

**Scope:** one call restores exactly one instrument, named by its
`instrument_id` (e.g. `CRA-1.0`) — normally discovered first via
`ps-get-catalog-listing`. There is no bulk/multi-instrument restore.

**Deliverable:** the restored `instrument_id`, one `stage`/`status`
entry per completed restore stage — the same summary ps-cli's own `restore
instrument` used to print — and `near_miss_reviews_created`, the number of
near-miss pending reviews the restore opened for restored Capabilities that
nearly match an existing one — or the specific named error state on failure.

**Audit:** every restore that reaches the restore step is recorded as an
`instrument.restore` opening row and a terminal row (instrument id, outcome,
a `status` of `succeeded`, `failed`, `rejected` or `committed_apply_pending`,
and a `reason_code` on failure or rejection). The `succeeded` row also carries
`near_miss_reviews_created`; the `committed_apply_pending` row omits it,
because that row is classified without a response (the reviews exist in the
graph and show up once the restore is recovered). Use `ps-list-audit-events` with `details`
`{"instrument_id": "<id>"}` to read them. If the audit trail cannot record the
opening row nothing is restored.

## On Load

Exactly one connector name is recognised: `ps-mcp` ("Policy System MCP"),
the connector the Policy System Plugin declares, pointing at a hosted PS
Service. Claude lists it as `plugin:ps-plugin:ps-mcp`. Any other name is not
a PS Service connector. A connector that is present
under the right name but does not expose a `restore-instrument` tool is
**not** a PS Service connector either, whatever it is named — report it as
unreachable (see the error-state table under Process) rather than
proceeding against it. From here on, "the PS Service connector" means the `ps-mcp` connector.

## Core Principles

- Confirm with the user which `instrument_id` they want restored, and that
  they want to proceed, before calling the tool — this is a real, effectful
  action (it writes the instrument's native, baseline, and single-tenant
  graph content), not a plain read. Restoring is documented idempotent
  (re-restoring the same instrument replaces its own prior native and
  baseline content, recorded as one all-or-nothing change to the graph log) — this is not an irreversible action like
  a near-miss merge, so no elicitation/confirmation round trip from the
  tool itself is expected; the confirmation asked for here is this skill's
  own guardrail, not a substitute for naming the right `instrument_id`.
- Never fabricate an `instrument_id`, a stage, or a status — report exactly
  what the tool returned.
- Never guess or default an `instrument_id` the user hasn't named — if it
  isn't already known, call `ps-get-catalog-listing` first (or ask the
  user) rather than inventing one.
- Never silently retry a failed call — report the named failure and stop.

## Process

1. **Confirm the instrument.** Ask the user which `instrument_id` to
   restore, and confirm they want to proceed. If they don't already know
   the exact id, call `ps-get-catalog-listing` first and let them pick from
   the returned listing.
2. **Call the tool.** Invoke `restore-instrument` with `instrument_id` on
   the PS Service connector selected at On Load.
3. **Report the result**, distinguishing every non-success outcome into one
   of the following named states — never collapsed into a generic
   "restore failed":

   | Tool result shape                                                                                              | Named state to report                                                                                                                                                         |
   | -------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
   | Connection/transport failure, or an auth-rejection-shaped error                                                | "PS Service is unreachable or the caller is unauthenticated"                                                                                                                  |
   | A schema-validation rejection (a malformed `instrument_id`)                                                    | "instrument_id is not well-formed" — report the id that was rejected; never retry with a guessed correction                                                                   |
   | `error[curated_source_unavailable]: <message naming the curated-content source>`                               | The configured curated-content source is unreachable, or the fetched artifact is missing/malformed — report the message verbatim                                              |
   | `error[restore_artifact_rejected]: <message about a checksum/schema_version mismatch>`                         | "Fetched artifact rejected (checksum or schema_version mismatch)" — the artifact itself failed integrity verification, distinct from a source outage                          |
   | `error[restore_stage_failed]: <message naming a failing restore stage>`                                        | "Restore stage failed" — report the message verbatim, including a missing Capability merge threshold configuration failure, distinct from an artifact rejection               |
   | `error[graph_write_unavailable]: graph writes are unavailable: ...`                                            | PS Service's graph write gateway is not running, so nothing was restored — report it distinctly from an outage of the graph database or of the audit trail; nothing changed   |
   | `error[graph_unavailable]: the policy graph database is not reachable`                                         | The compliance graph database cannot be reached — report it distinctly from every state above                                                                                 |
   | `error[audit_trail_unavailable]: The audit trail is temporarily unavailable; the operation was not performed.` | The audit trail could not record the operation, so it was NOT run (nothing was restored) — report it distinctly from an outage of the graph or of PS Service; nothing changed |
   | `error[internal_error]: an unexpected error occurred`                                                          | An unrecognised failure — report it as an unexpected error, distinct from every other named state above; never guess at its cause                                             |
   | Successful structured response                                                                                 | Report `instrument_id`, every completed stage's own `stage`/`status`, and `near_miss_reviews_created` plainly                                                                 |

4. **Output**, in this shape on success:

   ```text
   Restored: <instrument_id>

   Stages:
     <stage> — <status>
     ...

   Near-miss reviews created: <near_miss_reviews_created>
   ```

   When `near_miss_reviews_created` is greater than zero, add one line after
   the Output block: that many near-miss reviews are waiting, and they are
   listed and resolved (keep separate or merge) with `ps-near-miss-review`.
   Never merge or resolve them on the user's behalf from this skill.

   On a named error state, report that state plainly instead — do not emit
   an Output block that implies a successful restore when none occurred.

   When the restored instrument is internal (it carries Policy, Standard and
   Control content, e.g. an engineering-practices instrument), add one line
   after the Output block: its Policies were imported as `draft`, owned by
   the caller, and become `approved` only when the owner proposes each one
   and a different `PolicyManager` approves it (`ps-policy-lifecycle`). Say
   nothing about drafts for an external instrument.

## Guardrails

- The skill reaches PS Service exclusively through a recognised MCP
  connector — `ps-mcp` — never
  a direct graph connection, a repo-local script, or a spawned external
  binary. This tool never reads a local curated-content checkout.
- Never call `restore-instrument` without the user having named which
  `instrument_id` to restore and confirmed they want to proceed.
- Never collapse the named error states into each other or into a generic
  message.
- Never fabricate an `instrument_id`, a stage, or a status value that the
  tool did not actually return.
