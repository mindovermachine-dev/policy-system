---
title: PS-Cli
description: The components of the PS-Cli command line client, what each one does and how they work together.
---

PS-Cli is the command line client that operators use to check PS Service, ingest internal documents and export ingested
instruments. It is installed separately from PS Service, like `gh` or `az`. It reaches PS Service only over HTTP, and the
identity provider that PS Service names only through its OIDC endpoints.

PS-Cli has no access to the graph, the state database or the container runtime, and it never starts or stops a PS Service
deployment. It handles a regulatory instrument only as a document or an artifact: it submits the intake document of an
`internal` instrument, and saves the exported artifact of an ingested one. The instrument itself is defined in the
[Domain model](../../../reference/domain-model/).

## Components

| Component | Domain path | What it does |
| --- | --- | --- |
| [Command Interface](#command-interface) | `ps.cli.commandinterface` | Parses the command, runs its handler, prints the result and sets the exit status |
| [Context Configuration](#context-configuration) | `ps.cli.contextconfiguration` | Keeps named PS Service targets (contexts) and decides which service URL a command uses |
| [Operator Authentication](#operator-authentication) | `ps.cli.operatorauthentication` | Logs the operator in with the OIDC device flow and keeps one refresh token per context |
| [Service Client](#service-client) | `ps.cli.serviceclient` | Calls the REST API of PS Service and turns failures into readable errors |
| [Intake Validation](#intake-validation) | `ps.cli.intakevalidation` | Checks an intake document against the packaged schema before anything is sent |

All components are modules of one Python package, `ps_cli`, in `ps-cli/src/ps_cli/`. It needs Python 3.14 or later and
uses these packages:

| Package | Used for |
| --- | --- |
| `httpx` | HTTP calls to PS Service and the identity provider |
| `jsonschema` | Intake Validation |
| `msal-extensions` | The encrypted credential store |
| `rich` | Table output |
| `truststore` | Certificate checks against the trust store of the operating system |

PS-Cli never imports PS Service code, a data store client or a language model library. A test,
`ps-cli/tests/test_architecture_boundary.py`, checks this. Packages, error handling and testing rules are in the
[Python standard](../../coding-standards/python/).

## Component diagram

```mermaid
graph TB
    Operator{{Operator}}

    subgraph PSCli["PS-Cli"]
        CommandInterface[Command Interface]
        ContextConfiguration[Context Configuration]
        OperatorAuthentication[Operator Authentication]
        ServiceClient[Service Client]
        IntakeValidation[Intake Validation]
    end

    subgraph External["External"]
        LocalFiles{{Local files}}
        SecretStore{{Operating system<br/>secret store}}
        PSService{{PS Service<br/>REST API}}
        IdP{{Identity provider<br/>OIDC}}
    end

    Operator -->|"commands"| CommandInterface
    CommandInterface -->|"resolve service URL, manage contexts"| ContextConfiguration
    CommandInterface -->|"log in, check login, delete login"| OperatorAuthentication
    CommandInterface -->|"status, ingest, export"| ServiceClient
    CommandInterface -->|"validate document"| IntakeValidation
    CommandInterface -->|"write exported files"| LocalFiles
    ContextConfiguration -->|"read and write targets.toml"| LocalFiles
    IntakeValidation -->|"read intake document"| LocalFiles
    ServiceClient -->|"get access token"| OperatorAuthentication
    ServiceClient -->|"REST calls"| PSService
    OperatorAuthentication -->|"resource metadata"| PSService
    OperatorAuthentication -->|"discovery, device authorization, token"| IdP
    OperatorAuthentication -->|"refresh token"| SecretStore

    classDef external fill:#FFD54F,stroke:#333,stroke-width:2px,color:#333
    classDef surface fill:#4DB6AC,stroke:#333,stroke-width:2px,color:#333
    classDef config fill:#81C784,stroke:#333,stroke-width:2px,color:#333
    classDef access fill:#64B5F6,stroke:#333,stroke-width:2px,color:#333
    class Operator,LocalFiles,SecretStore,PSService,IdP external
    class CommandInterface surface
    class ContextConfiguration,OperatorAuthentication config
    class ServiceClient,IntakeValidation access
```

Yellow hexagons are outside PS-Cli. Teal is the command surface, green is configuration and credentials, and blue is
service access. An arrow goes from the part that starts the interaction to the part it uses.

## Command Interface

The Command Interface maps each command to one handler, and each failure to an exit status.

### Commands and flags

| Command or flag | What it does |
| --- | --- |
| `get health` | Reports whether PS Service is reachable, alive and ready |
| `ingest document <path>` | Submits an internal intake document |
| `export instrument <id> [destination]` | Saves the artifact of an ingested instrument, by default in the current directory |
| `config set-context`, `use-context`, `get-contexts` | Create or update, select, and list contexts |
| `auth login`, `status`, `logout` | Log in, check the login, and log out |
| `--context <name>` | Uses another context for this command only. It is never saved |
| `--verbose`, `-v` | Adds where the error happened |
| `--version` | Prints the client version and the service version |

`ps-cli` without a command prints the help. The parser checks the format of context names, service URLs, instrument ids and
document paths, so a malformed value stops the command before a handler runs.

### Exit status

| Status | Meaning |
| --- | --- |
| 0 | Success, the help, or `--version` |
| 1 | An error that the operator can act on, with a message and usually a hint. `--verbose` adds the file and line |
| 2 | A usage error found by the parser, or an unexpected exception. `--verbose` adds the full traceback of an exception |
| 130 | The operator cancelled the command, for example with Ctrl-C during a login |

Handlers raise user-facing errors, and `run()` in `cli.py` turns them into an exit status. `--version` has its own catch:
if PS Service cannot be reached or the configuration is wrong, it prints why the service version is unavailable and still
exits 0. If the two versions differ, it prints a warning.

### Output

- A command that succeeds prints only its result. `auth logout`, `config set-context` and `config use-context` print nothing.
- A handler does not print a result before a call that can still fail. `auth login` is the exception: it must show the
  login address before it waits.
- Table cells lose their control characters, so text from a file cannot change the terminal.

### Ingest a document

`ingest document` does three things in order, and sends the document only if the first two succeed:

1. It validates the file locally. This comes first because it is the cheapest check.
2. It asks PS Service for its status, with a login. It stops if `llm_interface` is reported unhealthy, or if the answer does
   not name the unhealthy dependencies. Other unhealthy dependencies do not stop it.
3. It sends the document that it parsed in step 1. The file is not read again.

### Export an instrument

`export instrument` first checks that the destination is an existing, writable directory. It then requests the export and
writes `baseline.json`, `native.json` and `manifest.json` there.

PS Service refuses the export with HTTP 409 while the instrument has unresolved near-miss reviews. The command then prints
the message of the service, with the number of reviews and their ids, writes no files and exits 1. Resolve the reviews with
the near-miss review skill and export again.

For an `internal` instrument, the command also prints a notice that the files may hold confidential policy content of the
organization.

### Command Interface modules

| Path | Purpose | Implements |
| --- | --- | --- |
| `ps-cli/src/ps_cli/__main__.py` | Starts `main()` for `python -m ps_cli` | None |
| `ps-cli/src/ps_cli/cli.py` | Entry point, dispatch, `--version` and exit status | ParseAndDispatch |
| `ps-cli/src/ps_cli/modules/parser.py` | Commands, flags, arguments and their format checks | ParseAndDispatch |
| `ps-cli/src/ps_cli/modules/handlers.py` | Handlers of `get`, `ingest` and `export` | ReportHealth, IngestDocument, ExportInstrument |
| `ps-cli/src/ps_cli/modules/config_handlers.py` | Handlers of `config` | ManageContexts |
| `ps-cli/src/ps_cli/modules/auth_handlers.py` | Handlers of `auth` | Login, ShowLoginStatus, Logout |
| `ps-cli/src/ps_cli/render.py` | Table output | None |
| `ps-cli/src/ps_cli/errors.py` | User-facing error types | None |

### Command Interface actions

| Action | What it does | Needs | Result and side effects | Errors |
| --- | --- | --- | --- | --- |
| ParseAndDispatch | Turns the command line into one handler call | Nothing | An exit status | See [Exit status](#exit-status) |
| ReportHealth | Reads `GET /status` once | A service URL. A login is optional and adds the names of unhealthy dependencies | Prints `reachable`, `health` and `ready` | Exits 1 if PS Service is not ready, and lists the unhealthy dependencies if they are known |
| IngestDocument | Validates and submits an intake document | A `.json` file, a context with a login, and the `ComplianceOfficer` role | Starts an ingestion run. Prints the run id, the instrument id and the status of each stage, with the number of pending reviews on the merge stage if there are any. Not idempotent | Nothing is submitted if the validation or the status check fails. After 30 minutes without an answer, it reports that PS Service did not respond in time |
| ExportInstrument | Saves the three files of an artifact | An existing writable directory, a login when a context is in use, and the `ComplianceOfficer` role | Overwrites the files if they exist, and prints the instrument id, the stages and the paths | The directory is checked before the request. HTTP 409 for unresolved near-miss reviews writes no files. A failed file write exits 2 |
| ManageContexts | Creates, updates, selects or lists contexts | A valid `http` or `https` URL for `set-context` | Writes `targets.toml`, or prints a table that marks the current context. `set-context` also deletes the stored login of that context | `use-context` with an unknown name lists the valid names. Invalid TOML in `targets.toml` is reported with the file path |

## Context Configuration

A context is a named PS Service target, such as `dev` or `prod`. Context Configuration keeps the contexts in `targets.toml`
and finds the service URL for each command.

### Service URL

The first source that gives a value wins:

1. The environment variable `PS_CLI_SERVICE_URL`.
2. The context named by `--context`.
3. The current context in `targets.toml`.
4. `service_url` in `ps-cli.toml` in the working directory.
5. The packaged default, `http://127.0.0.1:8000`.

A wrong value is an error; PS-Cli never falls back to the next source. This covers an empty `PS_CLI_SERVICE_URL`, a URL that
is not `http` or `https`, and a context that does not exist. The name in `--context` is checked even when
`PS_CLI_SERVICE_URL` wins.

Logins belong to contexts. When the URL comes from source 1, 4 or 5 there is no context, so requests carry no token, and
the `auth` commands and `ingest document` fail.

### Contexts file

- `targets.toml` is in the directory `PS_CLI_CONFIG_DIR`, or in `~/.config/ps-cli/` when that variable is unset or empty.
- A context has a URL and optional OIDC overrides: issuer, client id, audience and scopes.
- `set-context` keeps every override whose flag is not passed, and does not change which context is current.
- `set-context` always deletes the stored login of the context, so a token is never sent to a new URL by mistake. The file is
  written first, so it is already changed if the deletion fails.
- A context written as a plain string (`dev = "http://..."`) instead of a table is rejected, with a message that names the
  file and points to `config set-context`. `set-context` itself drops such entries with a warning, so that contexts can be
  repaired one at a time.

### Context Configuration modules

| Path | Purpose | Implements |
| --- | --- | --- |
| `ps-cli/src/ps_cli/config.py` | Order of the URL sources and URL validation | ResolveServiceUrl |
| `ps-cli/src/ps_cli/default_config.toml` | Packaged default URL | ResolveServiceUrl |
| `ps-cli/src/ps_cli/targets.py` | Reads and writes `targets.toml` | ResolveServiceUrl, WriteTargets |
| `ps-cli/src/ps_cli/toml_writer.py` | Writes TOML strings and arrays | WriteTargets |

### Context Configuration actions

| Action | What it does | Needs | Result and side effects | Errors |
| --- | --- | --- | --- | --- |
| ResolveServiceUrl | Finds the service URL and the context that gave it | Nothing | A valid `http` or `https` URL. Writes nothing | Exits 1 for a wrong value and names its source. Invalid TOML in `ps-cli.toml` is an unexpected error and exits 2 |
| WriteTargets | Saves the contexts and the current context | A valid context | Rewrites `targets.toml`, and creates the directory if it is missing | A failed write is an unexpected error and exits 2 |

## Operator Authentication

Operator Authentication logs a person in through a browser and gives the Service Client an access token.

### Discovery

Discovery runs at each login and each token refresh:

1. It reads `/.well-known/oauth-protected-resource` from PS Service. This gives the authorization server, the scopes and the
   client id of PS-Cli.
2. It reads `/.well-known/openid-configuration` from that authorization server. This gives the device authorization endpoint
   and the token endpoint.

An override of the context wins over a discovered value. If the issuer, the client id or one of the endpoints is missing,
the command fails. The audience is never discovered: it is sent, in the device authorization request, only when the context
sets it. PS-Cli always adds the scope `offline_access`, because most providers issue no refresh token without it.

The issuer and both endpoints must use `https` or a loopback address, because device codes and tokens are sent there. PS-Cli
refuses any other address before it contacts it.

### Device flow

The login follows RFC 8628. PS-Cli prints the login address before it starts to poll. If the provider gives an address that
already contains the code, only that address is printed; otherwise the address and the code are printed.

Polling continues on `authorization_pending` and waits 5 seconds longer after each `slow_down`. It stops with a message on
`expired_token`, `access_denied` or any other code. PS-Cli has no timer of its own: the provider ends the wait when the
device code expires.

### Tokens

- The access token stays in memory for one command and is never saved. It is renewed when less than 30 seconds of its
  lifetime remain, so a long command does not start a request with an expired token.
- The refresh token and the issuer are saved per context, in `credentials/<context>.bin` in the configuration directory. The
  file is protected by the operating system: DPAPI on Windows, Keychain on macOS, Secret Service on Linux.
- There is no plaintext fallback. If the store does not work, the command fails. On Linux, a missing system package is
  reported with the install command.
- If the provider returns a new refresh token, it replaces the stored one.
- Each read and write holds a lock across processes. A failed read is tried up to 4 times, 0.05 seconds apart, because
  another command may be writing the entry.
- Errors from the store name the exception type and a numeric status, never stored content. Token values are never printed.

### Certificates

Every `https` connection of PS-Cli, also to PS Service, is checked against the trust store of the operating system. The check
cannot be turned off. On Linux, `SSL_CERT_FILE` and `SSL_CERT_DIR` are also used.

### Operator Authentication modules

| Path | Purpose | Implements |
| --- | --- | --- |
| `ps-cli/src/ps_cli/oidc_discovery.py` | Discovery, overrides and the address check | DiscoverAuthParameters |
| `ps-cli/src/ps_cli/device_flow.py` | Device authorization, polling, token refresh and the in-memory token | Login, ObtainAccessToken |
| `ps-cli/src/ps_cli/credentials.py` | Credential store per context | StoreCredential, ClearCredential |
| `ps-cli/src/ps_cli/tls.py` | Certificate checks | None |

### Operator Authentication actions

Every call to PS Service or the identity provider in this table has a timeout of 5 seconds each for connect, read and write.
All actions can be repeated safely.

| Action | What it does | Needs | Result and side effects | Errors |
| --- | --- | --- | --- | --- |
| DiscoverAuthParameters | Finds the issuer, client id, scopes, audience and endpoints | A service URL | The parameters. Saves nothing | Fails if a required value is neither discovered nor overridden |
| Login | Runs the device flow | A context, and a person at the identity provider | Saves the refresh token and prints `logged in to <context> (<issuer>)`. Blocks until the person finishes or the code expires | An expired or denied login says so, with a hint to run `auth login` again |
| ObtainAccessToken | Exchanges the refresh token for an access token | A stored login | An access token in memory. Saves the refresh token again, with the new value if the provider sent one | A rejected login gives the hint to run `auth login` |
| ShowLoginStatus | Checks the stored login by getting an access token | A context | Prints the context, the issuer and `logged in`. May replace the refresh token | Separates three cases: not logged in, login not usable, and cannot verify (a connection failure or a 5xx answer) |
| StoreCredential | Saves the refresh token and issuer of a context | A working credential store | Overwrites the entry of the context | A failure of the store is reported as such |
| ClearCredential | Empties the entry of a context | A working credential store | Nothing is stored for the context | A failure of the store is reported as such |
| Logout | Runs ClearCredential for the context | A context | No login remains on this computer. It does not contact the identity provider | Same as ClearCredential |

## Service Client

The Service Client is the only component that calls the business routes of PS Service. It sends `GET /status`,
`POST /ingestions` and `POST /exports`.

### Status

`/status` is the only client-facing status surface, and the only status path that PS-Cli calls. `/livez` and `/readyz` are orchestrator-only and in-cluster: the Ingress of PS Service has no route for them.

PS Service answers `GET /status` with 200 whenever it is serving. Everyone gets the version and the readiness. A caller with
a valid token also gets the unhealthy dependencies and the graphs that refuse writes. Each command asks for what it needs:

| Used by | Token |
| --- | --- |
| `--version` | Never sent |
| `get health` | Sent if one can be obtained. Otherwise the command continues without the detail |
| `ingest document` | Required. Without a login the command fails before it contacts `/status` |

Any other HTTP status is an error that names the method, the path and the status, because the URL then probably points to
something else or to an incompatible version.

### Authenticated calls

`POST /ingestions` and `POST /exports` carry a token whenever a context is in use. If that context has no usable login, the
command fails before the request. PS Service requires the `ComplianceOfficer` role for both routes.

### Timeouts

| Call | Connect | Read | Write | Pool |
| --- | --- | --- | --- | --- |
| `GET /status` | 5 s | 30 s | 5 s | 5 s |
| `POST /ingestions`, `POST /exports` | 5 s | 30 min | 5 s | 5 s |

Ingestion and export wait longer because PS Service answers only when the whole pipeline has finished.

### Errors and responses

- A structured error from PS Service is shown with its code and message, and with the failing stage and the run id if given.
- HTTP 401 always gives the hint to run `auth login`, whatever the body says.
- A 200 answer that is not JSON, or does not have the expected shape, is an error.
- A service URL that uses plain `http` and is not a loopback address gives a warning, not an error.
- PS-Cli has its own copy of the response shapes, so a change of these responses in PS Service needs a change here too.

### Service Client modules

| Path | Purpose | Implements |
| --- | --- | --- |
| `ps-cli/src/ps_cli/http_client.py` | REST calls, response parsing and error messages | ReadStatus, SubmitIngestion, RequestExport |
| `ps-cli/src/ps_cli/models.py` | Types of the responses | None |

### Service Client actions

| Action | What it does | Needs | Result and side effects | Errors |
| --- | --- | --- | --- | --- |
| ReadStatus | Sends `GET /status` | A service URL. See [Status](#status) for the token | The readiness and version, and the unhealthy dependencies and gated graphs when the answer has them | Connection, timeout and certificate failures, any status except 200, and an unexpected body |
| SubmitIngestion | Sends the document to `POST /ingestions` | A validated document | The run id, the instrument id and the stages. Starts an ingestion run. Not idempotent | HTTP 401, 403 without the `ComplianceOfficer` role, and any other structured error |
| RequestExport | Sends the instrument id to `POST /exports` | An ingested instrument without unresolved near-miss reviews | The manifest, two base64 files and the stages. PS Service writes an audit row and fills in embeddings in the baseline graph | As for SubmitIngestion, and HTTP 409 for unresolved near-miss reviews |

## Intake Validation

Intake Validation checks an intake document on the computer of the operator, so that an invalid document never reaches PS
Service. The format is described in [Intake format](../../../reference/intake-format/).

The schema is a packaged copy that must be identical to the one in PS Service. A test,
`ps-cli/tests/test_schema_packaging_matches_service_copy.py`, checks this. The parser has already rejected a path that does
not end in `.json`.

### Intake Validation modules

| Path | Purpose | Implements |
| --- | --- | --- |
| `ps-cli/src/ps_cli/intake_validation.py` | Reads and validates the document | ValidateIntakeDocument |
| `ps-cli/src/ps_cli/schemas/internal_regulation_intake_v1.schema.json` | Packaged schema | ValidateIntakeDocument |

### Intake Validation actions

| Action | What it does | Needs | Result and side effects | Errors |
| --- | --- | --- | --- | --- |
| ValidateIntakeDocument | Reads the file and checks it against the schema | A readable file | The parsed document. Changes nothing | A missing file, invalid JSON, a root that is not an object, or the most relevant schema violation with its location. A file that cannot be read, or is not UTF-8, is an unexpected error and exits 2 |

## Use case coverage

The [use cases](../use-cases/) that involve PS-Cli:

| Use case | Components | What PS-Cli does |
| --- | --- | --- |
| [UC-1: Select and add a regulation](../use-cases/#uc-1-select-and-add-a-regulation) | Command Interface, Service Client | Reports health and readiness, and exports an ingested instrument. It has no command to select an EU regulation: the skills of the Policy System plugin do that over MCP |
| [UC-2: Govern internal regulations](../use-cases/#uc-2-govern-internal-regulations) | All | Validates and submits the intake document. Contexts and login make a remote PS Service reachable |
