---
title: ps-cli
description: The commands, contexts and settings of ps-cli.
---

To install `ps-cli`, see [Set up your computer](../../install/client/#optional-install-ps-cli).

## Commands

| Command | Effect | Role |
| --- | --- | --- |
| `ps-cli get health` | Shows whether PS Service is reachable, alive and ready. When you are logged in, it also names unhealthy dependencies. | none |
| `ps-cli ingest document <document_path>` | Sends a local `.json` file to PS Service and [imports it](../../use/internal-documents/) | `ComplianceOfficer` |
| `ps-cli export instrument <instrument_id> [destination]` | [Exports](../../use/export/) an instrument to a folder. Default: the current folder. | `ComplianceOfficer` |
| `ps-cli auth login` | Logs in to the current context. Prints an address and a code to open in a browser. | none |
| `ps-cli auth status` | Checks with the identity provider that the stored login works. Exits non-zero if it does not. | none |
| `ps-cli auth logout` | Removes the stored login of the current context | none |
| `ps-cli config set-context <name> --url <url>` | Creates or updates a context, and removes its stored login | none |
| `ps-cli config use-context <name>` | Selects the context for later commands | none |
| `ps-cli config get-contexts` | Lists the contexts and marks the current one | none |

Both deployments require a login for `ingest` and `export`.

### Global options

You can write them before or after the command.

| Option | Effect |
| --- | --- |
| `-v`, `--verbose` | Prints the file and line where an error occurred |
| `--context <name>` | Uses this context for one command. The current context does not change. |
| `--version` | Prints the versions of `ps-cli` and PS Service |
| `--help` | Prints the help of `ps-cli` or of a command |

### Options of `config set-context`

The login settings normally come from PS Service. These options replace them for one context. An option that you leave out keeps its
earlier value.

| Option | Replaces |
| --- | --- |
| `--auth-issuer` | The issuer |
| `--auth-client-id` | The client ID |
| `--auth-audience` | The audience. PS Service supplies no value. |
| `--auth-scopes` | The scopes, separated by commas |

### Output of `get health`

| Output | Meaning |
| --- | --- |
| `ready: ready` | The service is ready. The language model or EUR-Lex can still be unavailable. |
| `PS Service is reachable but not ready` | A required dependency is down. See [Troubleshooting](../../operate/troubleshooting/). |
| `Could not reach PS Service` | Nothing answered at the address |
| `log in to see dependency detail` | You are not logged in, so no dependency is named |

## Contexts

A context is a name for the address of a PS Service, such as `dev` or `prod`.

```bash
ps-cli config set-context dev --url https://dev.example.com
ps-cli config set-context prod --url https://prod.example.com
ps-cli config use-context prod
ps-cli --context dev get health
```

The last command asks `dev`, and `prod` stays the current context.

`ps-cli` uses the first address that it finds, in this order:

1. The environment variable `PS_CLI_SERVICE_URL`
2. The option `--context`
3. The current context
4. `service_url` in the file `ps-cli.toml` in the current folder
5. `http://127.0.0.1:8000`

A login belongs to a context. With an address from 1, 4 or 5, `ps-cli` sends no login and `ps-cli auth login` is refused.

## Settings and files

| Setting | Default | Holds |
| --- | --- | --- |
| `PS_CLI_SERVICE_URL` (environment variable) | none | The address of PS Service |
| `PS_CLI_CONFIG_DIR` (environment variable) | `~/.config/ps-cli/` | The folder for the two items below |
| `targets.toml` | none. `config set-context` creates it. | The contexts. Never a login. |
| `credentials/<context>.bin` | none. `auth login` creates it. | The encrypted login, or on some systems only a marker for it |
| `ps-cli.toml` (in the current folder) | none | `service_url` for one project |

## Stored login

`ps-cli` stores a refresh token and its issuer for each context. They are protected by the operating system: DPAPI on Windows, the
Keychain on macOS and the Secret Service on Linux. If that is not available, the command fails. It never stores a login unencrypted.

The access token is kept in memory and is gone when the command ends.
