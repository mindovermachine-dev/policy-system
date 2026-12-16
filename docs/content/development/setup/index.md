---
title: Set up a development environment
description: Open Policy System in the dev container and run PS Service from source.
---

## Open the dev container

You need VS Code with the Dev Containers extension, and Docker or Podman.

1. On your computer, make Git able to log in to GitHub:

   ```bash
   gh auth login
   gh auth setup-git
   ```

2. If you use Podman, [set the compose provider](#set-the-compose-provider-for-podman).
3. Open the repository in VS Code.
4. Run **Dev Containers: Reopen in Container**.

VS Code starts three containers:

| Service | What it is |
| --- | --- |
| `app` | The container that VS Code attaches to |
| `falkordb` | The graph database. Its browser is at `http://localhost:3000`. |
| `postgres` | The database server with the `ps_state` and `ps_signing` databases |

The setup script uses the GitHub login of your computer to log in the GitHub CLI. It then installs the tools, which include the
`gh-insitu` and `gh-tt` extensions. If no login was forwarded, the script stops with a message that says so. Do step 1, then rebuild
the container.

## Set the compose provider for Podman

Podman uses `docker-compose` first if it is installed. `docker-compose` then looks for a local image on docker.io, and the build fails
with `requested access to the resource is denied`.

1. Install `podman-compose`.
2. Add this to `~/.config/containers/containers.conf`:

   ```toml
   [engine]
   compose_providers = ["/absolute/path/to/podman-compose"]
   ```

3. Run `podman compose version`. The first line names the provider in use.

## Run PS Service from source

1. Copy `.env.example` to `.env` and fill in the values. [Connect a language model](../../install/language-model/) describes the model
   settings.
2. Create the tables of the graph mutation log. PS Service does not start without them.

   ```bash
   PS_STATE_ADMIN_POSTGRES_USER=<admin> \
   PS_STATE_ADMIN_POSTGRES_PASSWORD=<password> \
   uv run python -m ps_service.graph_gateway.provision
   ```

   The command also needs the usual `PS_STATE_POSTGRES_*` variables, which the dev container sets. You do this once for each database.
   It also works on an empty database, because it first applies the ordinary `ps_state` migrations as the application role. The admin
   role must be able to `SET ROLE` to the application role.

3. Start PS Service in the background:

   ```bash
   scripts/ps-service.sh start
   ```

`scripts/ps-service.sh status` shows whether it runs, and `scripts/ps-service.sh stop` stops it. To run it in the foreground instead,
use `uv run python -m ps_service`.

[Graph mutation log](../../operate/upgrade-notes/#graph-mutation-log) describes the tables and who creates them.
