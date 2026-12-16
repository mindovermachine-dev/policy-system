---
title: Audit trail
description: Read who did what, and check that nobody changed the record.
---

The audit trail records who did what, to what, and when. You need the role `SystemOwner` or `SystemAdmin` to read and to check it.

## Read the audit trail

Ask Claude, for example:

```text
Show me the most recent access-role changes.
```

The answer shows the newest rows first, one page at a time. The skill is `ps-list-audit-events`. You can filter by:

| Filter | Example |
| --- | --- |
| Actor, resource, time range | The changes of one user last week |
| Action | `access.gate`, to see who was denied |
| `celex` | `{"celex": "32024R2847"}`, to see who ingested a regulation |
| `regulatory_instrument_id` | `{"regulatory_instrument_id": "CRA-1.0"}`, for completed ingestions |
| `instrument_id` | `{"instrument_id": "CRA-1.0"}`, for restores and exports |

The last three are keys of `details`. Any other key is refused.

## What is recorded

| Event | Actions | Recorded |
| --- | --- | --- |
| Role changes | `access_role.grant`, `access_role.revoke`, `access_role.bootstrap`, `access_role.bootstrap_rejected` | Applied and denied attempts |
| Access denied | `access.gate` | The user, the refused operation and the role it needs. A denied grant or revoke has only its own `access_role.*` row. |
| Policies | `policy.create_draft`, `policy.propose`, `policy.approve`, `policy.reject`, `policy.revert`, `policy.auto_deprecate` | Applied and denied attempts |
| Duplicates | `capability.merge`, `capability.unmerge`, `capability.split`, `capability.release_governance`, `obligation.merge`, `obligation.unmerge`, `role.merge`, `role.unmerge` | Both ids, the approval and the graph before and after. The actor is the person who signed. |
| Near misses | `near_miss.resolve` for a pair that is kept separate | Both ids and the decision. Each merge of a batch writes its own `capability.merge` or `role.merge` row. A merge that did not happen writes a `failed` row. |
| Ingestion | `ingestion_run.submit`, `ingestion_run.complete` | The CELEX number, the instrument, the `trigger` (`sync_ingest`, `async_ingest`, `amendment_check`), and the number of new Obligations, new Capabilities and matched Capabilities |
| Restore | `instrument.restore` | The instrument, the source (`catalog` or `upload`) and the `status`: `started`, `succeeded`, `failed`, `rejected` or `committed_apply_pending`. A `succeeded` row also has `near_miss_reviews_created`. |
| Export | `export.instrument` | The instrument |
| Invitations | `user.invite`, `owner.enrolment_link` | The email address of an invited user. Never the link or its code. |
| Passkeys | `passkey.enroll`, `passkey.revoke` | That a passkey was registered for an approval, or removed by an owner reset. Never the passkey. |
| Direct queries | `query.cypher` | One row for each `run-cypher` call, with the outcome, the number of rows and whether the result was cut off. Never the query. |
| Catalog source | `runtime_config.set`, `runtime_config.reset` | The change of the setting |

- A check for amendments runs the full pipeline (Ingestion, Domain Mapper, Company Merge) for each amendment, so its rows have the
  real numbers.
- `committed_apply_pending` means that the restore is in the graph log, and is applied when the service recovers.
- A failed operation has a `reason_code` from a fixed list. No row holds a token, link, error text or file path.

Not recorded:

- Logins and failed logins. They are in the event log of the identity provider.
- Requests without a verified identity.
- Passkey rejections. They are in the log of PS Service.
- Other tools that only read, and the status checks of an ingestion.
- An asynchronous ingestion that is refused before it starts, for example because the CELEX number is already ingested. A
  synchronous one has its two rows.

### If the audit trail is unavailable

An operation that must be recorded first does not run:

```text
error: The audit trail is temporarily unavailable; the operation was not performed.
```

Over REST, this is HTTP 503. If you had signed an approval, it is used up, so ask for a new one. If only the closing row cannot be
written, the operation is done and the problem is in the log of PS Service.

## Run the check

You need a real login. The local-test bypass is refused.

Ask Claude to check the audit log with the `ps-verify-audit-log` skill of the Policy System Plugin, or call the MCP
tool `verify-audit-log`. The tool takes no arguments.

The check only reads, and is safe while PS Service is writing. It reads every row, so run a very large audit log
outside busy hours.

Run the check after every [restore](../restore/).

## Read the result

| Result | Meaning |
| --- | --- |
| `intact: true`, `first_break: null`, with `rows_checked` and `head_chain_seq` | Every row matches its stored hash, the sequence has no gap, and the last row matches the recorded head. |
| `intact: false`, `first_break.kind` is `row_hash_mismatch` | The content or time of the row at `chain_seq` was changed. The result gives its `id` and `occurred_at`. `occurred_at` is null when the time was changed to a value that is not a timestamp. |
| `prev_hash_mismatch` | The link from the row at `chain_seq` to the previous row was changed. |
| `sequence_gap` | A row is missing. `chain_seq` is the first row after the gap, or the log does not start at 1. |
| `head_mismatch` | Every row is correct, but the recorded head names a different last row: the newest rows were removed. There is no row id or time. |

The result names only the break with the lowest number. Later rows can also be affected.

If the check itself fails, with `authorization_store_unavailable`, `access_denied` or an unreachable service, it says
nothing about the data.

## If the check finds a break

Treat a break as a security incident.

1. Keep the database and its logs as they are. Do not run anything that writes to the audit table.
2. Compare the number of rows with the counts of the last [backup](../backup/). The audit log is counted as
   `ps_state.audit_log.audit_events`.

   ```bash
   scripts/verify-backup-restore.sh counts
   ```

3. Restore an earlier backup to another cluster, and compare the rows around `chain_seq`.

## What the check proves

The check shows whether a recorded row was changed, deleted, reordered or cut off after it was written. The audit log is
tamper-evident, not tamper-proof.

The database computes the chain when a row is inserted. Each row has a sequence number (`chain_seq`), the hash of the
previous row (`prev_row_hash`) and its own hash (`row_hash`). The newest link is also stored in
`audit_log.audit_chain_head`. This covers every writer, including a raw `INSERT` as `ps_state`. Triggers refuse `UPDATE`,
`DELETE` and `TRUNCATE`, also for the owner role and in replica mode.

The check cannot protect against someone who controls the whole database. A superuser (`postgres_admin`), or anyone who
can use the owner role or owns the database, can change rows. If they rewrite the whole chain and its head consistently,
the check does not find it, because the hash has no secret key and there is no copy outside the database.
