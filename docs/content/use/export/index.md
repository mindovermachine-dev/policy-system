---
title: Export an instrument
description: Save an instrument from the graph to files with ps-cli.
---

You need the role `ComplianceOfficer` and [`ps-cli`](../../install/client/#optional-install-ps-cli).

:::caution[Existing files are overwritten]
The command replaces `baseline.json`, `native.json` and `manifest.json` in the destination folder.
:::

1. [Decide the near misses](../near-misses/) of the instrument. The export is refused until then. The message gives the ids of the
   reviews, and no file is written.
2. Export the instrument to an existing folder. Without a folder, the files go to the current one.

   ```bash
   ps-cli export instrument CRA-1.0 ./export
   ```

If the instrument is internal, the files can hold confidential content of your organization, and the command prints a notice.

For other errors, see [Troubleshooting](../../operate/troubleshooting/#an-export-is-refused).
