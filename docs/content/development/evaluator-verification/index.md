---
title: Verify the evaluator
description: What has been verified for the evaluator, what is still open and how to record a new result.
---

For the current status of each installation, see
[Supported scenarios](../../get-started/evaluate/#supported-scenarios). This page holds the evidence, the open checks and the measured
size.

## Open checks

Do not write in any page that one of these works until its evidence is recorded.

| Check | Status |
| --- | --- |
| A call that only the owner can make, after the move to `ps.test` | Not done |
| Client on macOS, on the same machine as the server | Verified: `ps-cli`, Claude Code CLI and the Code tab of Claude Desktop |
| Client on macOS, on a separate machine | Pending |
| Client on Linux, on the same machine as the server | Pending |
| Client on Linux, on a separate machine | Pending |

For Linux, test the [prerequisites of `ps-cli`](https://github.com/mindovermachine-dev/policy-system/blob/main/docs/artifacts/installation-guide.md#linux-prerequisites). A user had the failures
on a headless Ubuntu machine, and the commands have not been run again from start to end. The parts most likely to need a correction are
the package names for a recent Ubuntu release (`libgirepository-2.0-dev`) and the step `gnome-keyring-daemon --unlock`.

## Record evidence

A person must do these checks on a machine with Claude Code, Claude Desktop and `ps-cli`.

1. Deploy a new evaluator with the default options (`scripts/deploy-ps-eval.sh`).
2. In the Claude Code CLI, add the plugin, run `/mcp` and complete the login for `ps-mcp`.
3. Read the `mcp-logs` output for `plugin:ps-plugin:ps-mcp`, and copy the "Successfully connected" line. Run `claude --version`.
4. In the Code tab of Claude Desktop, do the same login. Record the version of Claude Desktop and of its bundled Claude Code.
5. Run `ps-cli auth login` and record the result.
6. Take an evaluator that was installed under the former name and issuer, and [move it to `ps.test`](../../operate/evaluator-hostname/). Record
   whether the owner got an enrolment link, registered a new passkey and still holds `SystemOwner`. Prove the role with a call that only the
   owner can make, and record the command and the result.
7. Follow only [Connect a computer to the evaluator](../../get-started/evaluate/client/) on each of the four machines in the template. Use a
   clean machine each time.
8. Fill in the template, and keep it with your deployment records:

   ```text
   Evaluator verification evidence
   Date / operator:
   Evaluator hostname:               ps.test
   1. Claude Code CLI version (claude --version):
   2. mcp-logs line "Successfully connected" for plugin:ps-plugin:ps-mcp:
   3. Claude Desktop version / bundled Claude Code version:
   4. Desktop Code tab: ps-mcp OAuth result:
   5. ps-cli auth login result:
   6. Migration rehearsal: owner enrolment link issued (yes/no), new passkey registered (yes/no),
      SystemOwner confirmed by an owner-only call (command and result):
   7. Client install matrix. For each cell, record the OS and version. Then record one
      result per check: `ps-cli get health` after login; Claude Code (CLI) connected to the plugin
      server; Desktop Code tab connected to the plugin server:
      macOS, same machine as the server:
      macOS, separate machine:
      Linux, same machine as the server:
      Linux, separate machine (headless: dbus session and keyring steps used, yes/no):
   ```

9. Update the table in
   [Which Claude surfaces reach your deployment](https://github.com/mindovermachine-dev/policy-system/blob/main/docs/artifacts/installation-guide.md#which-claude-surfaces-reach-your-deployment). In
   the CLI row and the Desktop row, replace the pending sentence with the result and the versions. The CLI row needs the version of Claude
   Code. The Desktop row needs the versions of Claude Desktop and of its bundled Claude Code. Change the non-public status of Desktop from
   "Expected" to "Verified" only with recorded evidence.

## Verification history

This is a record of earlier tests, not the current status.

### Clean kind cluster

Verified live on a clean `kind` cluster (Podman) with the real script, under an earlier hostname:

- One deployment.
- Owner passkey enrolment in a browser.
- `ps-cli auth login` with `SSL_CERT_FILE`.
- `SystemOwner` granted on the first role-gated call.
- A second user invited and enrolled.
- Owner recovery by running the script again.
- Certificate refresh without a manual restart.

### Move to `ps.test` on macOS, 2026-10-20

Partly verified, on the same machine as the server:

- An existing evaluator on the former name (chart 5.2.4) was moved to `ps.test` with
  `scripts/deploy-ps-eval.sh` and the checkout chart. The script detected the former name, built
  the name-constrained CA and printed the hosts and trust commands, which were run by hand.
- Through `https://ps.test:30443` with the CA trusted: the liveness probe returned 200, an
  unauthenticated readiness call returned only the status, `/mcp/` and a REST path returned 401 without a token,
  `/auth/application/o/ps-cli/.well-known/openid-configuration` returned 200, and
  `/auth/if/admin/` and `/auth/api/v3/core/users/` returned 403. TLS 1.1 failed to connect.
  Plain HTTP to port 8000 on the LAN address returned nothing.
- The owner registered a new passkey on `ps.test`. `ps-cli auth login` then logged in and
  `ps-cli get health` returned `alive` and `ready` (ps-cli 7.0.1, installed with `install.sh`).
- A `ps-cli` older than the service (5.2.5 against 7.0.1) logged in but `ps-cli get health`
  failed with "unexpected response shape". Run `install.sh` again to upgrade the client.
- Claude Code CLI 2.1.285 with `PS_MCP_URL` set to `https://ps.test:30443/mcp/` in
  `~/.claude/settings.json`: the OAuth login for `ps-mcp` completed (reported by the operator)
  and `claude mcp list` then showed `plugin:ps-plugin:ps-mcp ... Connected`. The `mcp-logs` line
  was not captured.
- After the owner's first role-gated call, `access_role_assignments` held `AuthenticatedUser`
  and `SystemOwner` for the owner under the new issuer. The old rows had been deleted first, as
  the script instructs. An owner-only call was not made: `ps-cli export instrument` answered
  `access_denied`, and the role it requires was not checked.
- Claude Desktop 2.42304.2, Code tab, same `PS_MCP_URL` setting: `ps-mcp` worked (reported by
  the operator). The bundled Claude Code version and the log line were not captured; the
  Desktop install holds Claude Code 2.1.295 and 2.1.299.

Two problems were found in this move and are open:

- The deploy script drops `psPostgres.*.existingSecret` values from the release. An installation with retained database credentials loses PS
  Service until they are set again.
- A move that stopped before it issued the owner link cannot issue it on a second run, because the script then reports the owner as already
  enrolled.

### A second machine on the LAN

Simulated, not tried on physical hardware:

- A separate container with the CA in its trust store reached the ingress controller over HTTPS through
  the `0.0.0.0:30443` mapping of the host.
- A second browser profile completed a passkey device login. The hostname was mapped to the
  LAN address.
- Browser trust in that run used a test flag. It did not use an imported CA. The macOS
  keychain was untouched.

## Measure the ingress controller

The evaluator needs 4 CPUs and 8 GB, because kind under Podman must run a control plane and both Policy System containers. This is the
tested minimum.

| Subject | Measured value |
| --- | --- |
| Measured | On 2026-10-24, with ingress-nginx controller v1.15.1 |
| Host | A Podman machine with 4 CPUs and 8 GiB (macOS, arm64) |
| Idle, for 120 seconds | 60 MiB of memory and 4m CPU |
| While 8 clients requested the liveness probe over HTTPS for 60 seconds | 77 MiB of memory and 760m CPU |
| Source of the figures | The cgroup of the controller |
| Declared request in `deploy/kind/ingress-nginx.yaml` | 100m CPU and 90Mi memory, with no limits |

The controller was measured alone, with a stub backend and without the rest of Policy System. The minimum for the full stack has therefore
not been validated again, and the controller is heavier than the reverse proxy that it replaced.

Do this on a running evaluator to repeat or update the measurement. It only reads the cluster.

1. If `kubectl top pod` fails with "Metrics API not available", install metrics-server with the argument `--kubelet-insecure-tls`, or use
   step 3 instead of step 2. kind does not include metrics-server.
2. Wait 120 seconds, then read the controller pod:

   ```bash
   kubectl -n ingress-nginx top pod --selector=app.kubernetes.io/component=controller
   ```

3. Without metrics-server, read the cgroup of the controller. Memory is `memory.current`. CPU is the difference of `usage_usec` between two
   reads, divided by the seconds between them.

   ```bash
   pod=$(kubectl -n ingress-nginx get pod --selector=app.kubernetes.io/component=controller -o name)
   kubectl -n ingress-nginx exec "$pod" -- sh -c 'cat /sys/fs/cgroup/memory.current; grep usage_usec /sys/fs/cgroup/cpu.stat'
   ```

4. Read it again while 8 clients request `https://<hostname>:30443/status` in a loop for 60 seconds. Use `curl --cacert <ca.pem>`.
5. Record the figures here, with the date, the size of the host and the tag of the controller image. Do this again when the controller image or
   its load changes.
