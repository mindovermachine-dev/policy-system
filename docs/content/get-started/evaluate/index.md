---
title: Try Policy System
description: Install Policy System on your own computer or local network to evaluate it.
---

:::caution[For evaluation only]
This installation is for trying Policy System. It is not a production installation. For that, see
[Install Policy System](../../install/).
:::

The installation has two parts:

1. **The server** runs Policy System on a local Kubernetes cluster, with passkey login through the
   included Authentik. You install it once, on one computer.
2. **A client** is any computer that uses Policy System through Claude. Set up every computer that
   uses it, including the server if you also work on that computer.

One laptop can be both.

## What you need

- **A computer for the server** that runs macOS, Linux, or Windows with WSL2. On macOS, the tested
  minimum for the Podman machine is 4 CPUs and 8 GB of memory.
- **An Azure subscription** where you have the `Owner` or `Contributor` role for the whole
  subscription. The AI models run there.
- **The tools** in [step 1 of the server installation](./server/#1-install-the-tools).

## Supported scenarios

| Scenario | Setup | Server | Client | Status |
| --- | --- | --- | --- | --- |
| 1 | One user, one laptop | macOS | macOS | Verified |
| 2 | One user, one laptop | WSL2 | Windows | Verified |
| 3 | Several machines on a LAN | WSL2 | Windows | Failing: a Windows client cannot connect to the server, cause unknown |
| 4 | Several machines on a LAN | Linux | Windows | Verified |
| 5 | Several machines on a LAN | Linux | macOS | Verified |
| 6 | Several machines on a LAN | macOS | macOS | Unverified |

## Start

1. [Install the server](./server/).
2. [Connect each computer](./client/), starting with the owner's.

To see what the installation opens to your network, read
[Evaluator security](../../reference/evaluator-security/).
