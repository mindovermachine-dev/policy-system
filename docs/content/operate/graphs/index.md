---
title: Keep the graphs correct
description: How PS Service rebuilds its graphs, and how to repair a gated or changed graph.
---

PS Service writes every graph change to the graph mutation log in PS Postgres. It can therefore rebuild a graph from
the log, and can find changes that did not come from it.

| You see | Go to |
| --- | --- |
| `/readyz` answers `503` after a restart | [What happens at startup](#what-happens-at-startup) |
| A graph in `gated_graphs` | [Repair a gated graph](#repair-a-gated-graph) |
| A log entry with `GraphDriftDetected` | [Act on a drift alert](#act-on-a-drift-alert) |

## What happens at startup

Before PS Service takes traffic, it looks at the content of each logged graph. It does not trust the applied marker,
because the marker can still say that everything is applied after FalkorDB lost the graph. It then:

- rebuilds a graph that is empty or half rebuilt
- continues an interrupted rebuild where it stopped
- applies the entries that a graph does not have yet

You do not configure this. Do not restart the pod just because the rebuild takes a minute. A graph ten times the
size of CRA, with about 160,000 log entries, took 45 seconds on a laptop.

| Endpoint | Answer during the rebuild |
| --- | --- |
| `/livez` | `200` |
| `/readyz` | `503` with `not_ready`, so the pod gets no traffic |
| `/status` | `200` with `"status": "not_ready"`. With a valid access token, `unhealthy_dependencies` contains `graph_replay`. |
| `/metrics`, `/enrolled` and `/.well-known/` | As usual |
| Every other path | `503` with `{"status": "not_ready"}` and `Retry-After: 5`, so nobody reads an incomplete graph |

The log entries have the action `startup_replay`. The outcome is `replayed`, `resumed`, `caught_up`, `untouched`,
`gated` or `retry`. Each rebuilt graph also has a `replay_graph` entry. They are in the log file `ps-service.jsonl`, not in
`kubectl logs`:

```bash
kubectl exec deploy/policy-system-ps-service -c ps-service -- grep startup_replay /var/log/ps-service/ps-service.jsonl
```

PS Service keeps the key `ps:graph-log:rebuilt` on the FalkorDB server. When the key is missing, for example after FalkorDB
started on an empty volume, the first entry has the outcome `server_unmarked`. PS Service then deletes and rebuilds every
logged graph, also one that holds nodes, unless a rebuild of it is under way. It sets the key when it has dealt with every
graph.

If Postgres or FalkorDB is down, PS Service tries again until it can finish. The wait between the tries grows up to
`startup_replay_max_backoff_seconds`. The `retry` entries show the attempt and the error class.

## Repair a gated graph

A gated graph refuses writes, with an error that names the graph and the log position. PS Service serves the other
graphs, and its status can be `ready`. It never repairs a gated graph by itself.

`/status` lists the graph in `gated_graphs` for a caller with a valid access token. A graph is gated when:

- the rebuilt graph did not match its recorded digest
- the log has a gap, or an entry that cannot be decoded
- the rebuild went past its checkpoint without a comparison
- FalkorDB refuses one of its logged entries

1. Find the cause. The log entries name the graph, the position and the error class, but never content.
2. Delete the graph and restart PS Service, which rebuilds it from the log:

   ```bash
   POD=$(kubectl get pod -l app.kubernetes.io/component=falkordb -o jsonpath='{.items[0].metadata.name}')
   kubectl exec "$POD" -c falkordb -- redis-cli DEL <graph>      # the name from gated_graphs (authenticated /status)
   kubectl rollout restart deploy/<ps-service deployment>        # the empty graph is rebuilt at start
   ```

3. If the rebuild fails at the same position, the log or a checkpoint is wrong. Leave the pod as it is, and escalate
   with the logged position.

Deleting the key removes the graph and the record of its progress. It does not change the log.

## Act on a drift alert

A drift alert means that something other than PS Service wrote to FalkorDB. PS Service writes one log entry for each
changed graph, every hour, until you repair the graph. The graph is never repaired by PS Service, which keeps
serving it.

`kubectl logs` shows the entry:

```json
{
  "component": "graph_gateway",
  "action": "drift_check",
  "outcome": "failed",
  "error_class": "GraphDriftDetected",
  "graph": "policy_system",
  "last_position": 1204,
  "checkpoint_digest": "sha256:...",
  "live_digest": "sha256:..."
}
```

`last_position` is the position in the log at which the checkpoint was taken. The digests are hashes, so the entry
holds no content.

1. Find who wrote to FalkorDB. Look at the client list of the server, and at `kubectl logs` of the other pods.
2. Stop them.
3. Rebuild the graph from the log. Use the name in the alert:

   ```bash
   POD=$(kubectl get pod -l app.kubernetes.io/component=falkordb -o jsonpath='{.items[0].metadata.name}')
   kubectl exec "$POD" -c falkordb -- redis-cli DEL <graph>
   kubectl rollout restart deploy/<ps-service deployment>
   ```

### How the check works

PS Service records a digest of a graph, which is a short hash of everything in it, after the last write of each
restore, ingestion, merge, re-ingest or cleanup. The check compares each graph with the digest at the head of its
log.

| Setting | Default | Effect |
| --- | --- | --- |
| `psService.graphGateway.driftCheckIntervalSeconds` (`PS_GRAPHGATEWAY_DRIFT_CHECK_INTERVAL_SECONDS`) | `3600` | Seconds between checks. `0` turns the check off. |

The check has no endpoint, tool, `/status` field or metric, and a failed check never changes readiness.

### Other `drift_check` entries

These need no action:

| `outcome` | Meaning |
| --- | --- |
| `ok` | The graph matches its checkpoint. |
| `no_baseline` | There was a write after the last checkpoint, so there is nothing to compare with yet. The next checkpoint of the graph ends this. |
| `skipped` | The check did not run. `reason` is `busy` (a write was being applied), `unapplied` (the log is ahead of the graph), `in_flight` (a write arrived while the graph was read) or `gated` (the graph is closed). |
| `failed` without `GraphDriftDetected` | The check could not run. `error_class` names the exception, for example `ConnectionError` when FalkorDB or Postgres was down. The next check tries again. |

Each check also logs `drift_pass` with `graph_count` and `drift_count`. The monitor logs `drift_monitor` (`started`,
`stopped` or `disabled`) with `interval_seconds`.
