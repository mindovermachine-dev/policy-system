---
title: Install Policy System
description: What you install, who does it and which page to follow.
---

A Policy System installation has two parts:

1. **The server.** An operator sets it up once for the organisation, on a Kubernetes cluster.
2. **Your computer.** Everyone who uses Policy System connects Claude to the server.

:::caution[The server installation is experimental]
It has been tested on a local Kubernetes cluster only. Do not rely on it for a real deployment yet.
See [what has been verified](https://github.com/mindovermachine-dev/policy-system/blob/main/docs/artifacts/installation-guide.md#verification-status).
:::

## Which page do I need?

| You want to | Go to |
| --- | --- |
| Set up a server on your own Kubernetes cluster | [Install the server](./server/) |
| Set up a server from your own Git repository with Argo CD | [Install with Argo CD](./argocd/) |
| Have a script create a cluster and a server on Azure | [Install on Azure with the script](./azure/) |
| Use Ollama, or your own Azure models | [Connect a language model](./language-model/) |
| Let users log in with an existing account | [Use your own identity provider](./identity-provider/) |
| Use a server that someone else has set up | [Set up your computer](./client/) |
