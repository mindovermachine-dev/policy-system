---
title: Check the audit log
description: Find out whether a recorded audit row was changed, deleted or reordered.
---

## Run the check

You must be a `SystemOwner` or `SystemAdmin` with a real login. The local-test bypass is refused.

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
