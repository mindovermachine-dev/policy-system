---
title: Change the FalkorDB image
description: Move Policy System to another FalkorDB version, prove that the data survives, and roll back.
---

`falkordb.image.tag` in `charts/policy-system/values.yaml` sets the version. The chart and the Python tests read it from there.

Always use an exact tag, never `latest`. Tags of the 4.x line start with `v` (`v4.22.3`), and tags of the 6.x line do not (`6.0.3`).

## Move to a new version

Before you upgrade a deployed cluster to the new version, take a [backup](../../operate/backup/).

1. Start a throwaway container of the **old** version on a spare port, and run the FalkorDB tests against it:

   ```bash
   PS_TEST_FALKORDB_PORT=<port> PS_FALKORDB_PORT=<port> uv run pytest ps-service/tests \
     -m "falkordb_live and not postgres_live and not llm_live and not cellar_live and not integration" -rA
   ```

   This gives you a result to compare with.
2. Change `falkordb.image.tag` in `charts/policy-system/values.yaml`.
3. Run `uv run pytest ps-service/tests/test_falkordb_image_pin.py`. It lists every other file that names the old version.
4. Update those files. In `ps-service/tests/query_engine/test_ro_query_rejects_write_live.py`, also update the observation date, which the
   test does not check.
5. Repeat step 1 with a container of the **new** version. The run must end in `N passed`, with no skipped tests. `N` must equal the
   count that `--collect-only` gives.
6. Run the smoke tests:

   ```bash
   uv run pytest ps-service/tests/test_container_image.py -m container_image -rA
   ```

7. Make sure that `redis-cli` is in the new image. The probes of the chart call it.
8. [Prove that the data survives](#prove-that-the-data-survives).
9. Run `helm unittest charts/policy-system`, and repeat step 3. Both must pass.
10. Record the new version and the results of steps 5 to 9 on the GitHub issue, or in the `wrapup` message.

## Prove that the data survives

With a local kind cluster, run:

```bash
scripts/falkordb-upgrade-proof/run_on_kind.sh --from-tag <previous-tag>
```

The script creates a known graph with the old version, opens it with the new version, and opens it again with the old version. It exits
with 1 unless the node counts, edge counts, graph list and index definitions are the same all three times.

Without a cluster, do the same by hand:

1. Start the old version with `podman run -v <dir>:/var/lib/falkordb/data` and create a graph.
2. Record the counts of nodes for each label and edges for each type, the graph list and the index definitions.
3. Run `SAVE`, then stop the container.
4. Start the new version on the same directory and compare the results. Run `SAVE`, then stop it.
5. Start the old version again on the same directory and compare the results.

## Roll back

1. Set `falkordb.image.tag` to the previous version.
2. Run `helm upgrade`. The old version opens the volume that the new version wrote.
3. If the graph is empty or damaged, restart PS Service. It rebuilds the graph from the mutation log
   ([What happens at startup](../../operate/graphs/#what-happens-at-startup)).
4. If PS Postgres is also lost, [restore](../../operate/restore/) the backup.

## File ownership since 6.0.2

Since 6.0.2, the image starts as root, gives the data directory to the user with id 999, and runs the server as that user. It does this
only when the directory holds nothing but `*.rdb`, `nodes*.conf` and the append-only file directory. Otherwise the server keeps running
as root. The chart needs no change, because an existing volume still loads, and the old image runs as root and can read what the new one
wrote.

In the dev container, the first start of a 6.x image can change the owner of `.falkordb-data`. With rootless Podman, you may then need
this command to delete the directory:

```bash
podman unshare rm -rf .falkordb-data
```

The image has a documented switch that keeps the server running as root. If you cannot accept the change of owner, set it on the
`falkordb` service in `.devcontainer/docker-compose.yml`.
