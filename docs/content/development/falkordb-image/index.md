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
8. [Prove that the data survives](#prove-that-the-data-survives), with both scripts.
9. Run `helm unittest charts/policy-system`, and repeat step 3. Both must pass.
10. Record the new version and the results of steps 5 to 9 on the GitHub issue, or in the `wrapup` message.

## Prove that the data survives

With a local kind cluster, run:

```bash
scripts/falkordb-upgrade-proof/run_on_kind.sh --from-tag <previous-tag>
```

The script creates a known graph with the old version. It then starts the new version on the same volume, the way the chart starts
it, with `falkordb-move-redis-data.sh` first. It exits with 1 unless one of these is true:

- The new version opens the volume, and the node counts, edge counts, graph list and index definitions are the same.
- The new version cannot open the old files, the script moved them into `redis-data-<UTC time>.rdb`, and the graph is empty. The
  script then empties the volume as in [the upgrade notes](../../operate/upgrade-notes/#go-back-to-an-earlier-version), starts the
  old version, puts the moved files back and checks that the old version opens them with the same counts.

From Redis to Valkey the second case applies: PS Service rebuilds the graphs from the mutation log. `falkordb_live` tests such as
`test_replay_live.py` prove that rebuild on the new version (step 5).

Then prove the same for a whole release, with data that PS Service wrote. Build the PS Service image of your branch and push it to a
registry that the kind node reaches, as in [Run it on your own computer](../backup-verification/#run-it-on-your-own-computer), steps 1
and 2. Then run:

```bash
scripts/falkordb-upgrade-proof/run_release_upgrade_on_kind.sh --from-chart-version <previous-release> \
  --image kind-registry:5000/ps-service:<tag>
```

The script installs the previous release into a scratch namespace, and PS Service restores ENGPRAC-1.0 and CRA-1.0 through the Graph
Write Gateway. It then upgrades to the chart of your working tree, and goes back with the steps of
[the upgrade notes](../../operate/upgrade-notes/#go-back-to-an-earlier-version). It exits with 1 unless the digest of every logged
graph, the node and edge counts, the index definitions and the graph list are the same after the upgrade and after the rollback, and
no graph is gated. From Redis to Valkey, it also checks that FalkorDB moved the old files and that PS Service rebuilt every graph.
With `FALKORDB_PROOF_EXTRA_NODE=1`, it adds a node outside the mutation log before the upgrade, and must exit with 1.

`ps-service/tests/test_falkordb_valkey_upgrade_image.py` checks the same move with a container runtime, for each earlier tag that a
release shipped. `on_semver.yml` runs it before a release is published. When you change the version, add the previous tag to
`_PREVIOUS_TAGS`.

Without a cluster, do the same by hand:

1. Start the old version with `podman run -v <dir>:/var/lib/falkordb/data` and create a graph.
2. Record the counts of nodes for each label and edges for each type, the graph list and the index definitions.
3. Run `SAVE`, then stop the container.
4. Start the new version on the same directory with
   `--entrypoint sh -v ./charts/policy-system/files/falkordb-move-redis-data.sh:/m.sh:ro <image> -c 'sh /m.sh && exec /var/lib/falkordb/bin/run.sh'`.
5. If the log shows that the script moved the files, check that the graph list is empty. Otherwise, compare the results.

## Roll back

1. Set `falkordb.image.tag` to the previous version.
2. If the previous version cannot open the files that the new version wrote, as Redis cannot open those of Valkey, empty the volume
   first. The [upgrade notes](../../operate/upgrade-notes/#go-back-to-an-earlier-version) give the steps.
3. Run `helm upgrade`.
4. If the graph is empty or damaged, restart PS Service. It rebuilds the graph from the mutation log
   ([What happens at startup](../../operate/graphs/#what-happens-at-startup)).
5. If PS Postgres is also lost, [restore](../../operate/restore/) the backup.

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
