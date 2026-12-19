---
title: Checks
description: The automatic checks, when they run, how to run them yourself and how to fix a failure.
---

Every check is defined once, in `.insitu.yml`. Checks are grouped in waves.

## When the checks run

| When | What runs |
| --- | --- |
| Every commit | `trunk-worthy`, in the Git hook `.githooks/pre-commit` |
| Every push to an issue branch (`on_dev.yml`) | `trunk-worthy` and `test-changed`, side by side. A new push cancels the older run. |
| `gh tt deliver` (`on_ready.yml`) | All checks, on several machines. The change merges only if all pass. |
| Every push to a `ready/**` branch or `main`, weekly, and on request (`codeql.yml`) | [Code scanning](#code-scanning) with CodeQL. It only reports and never stops a merge. |
| Weekly, and on request (`scheduled-scans.yml`) | The [weekly scans](#weekly-scans) of `main`. A failure opens a triage issue and never stops a merge. |

| Wave | Contents |
| --- | --- |
| `trunk-worthy` | The short checks: formatting, linting, documentation, the chart and the [rules below](#rules-of-the-short-checks) |
| `test` | The default pytest suite and basedpyright |
| `audit` | pip-audit, deptry, the licence check and the check that action references exist |
| `test-changed` | The tests of the changed areas, and always `ps-service/tests/scripts` |

`on_ready.yml` splits the work into `trunk-worthy types audit`, `test-eval-script`, `test-deploy`, `test-service` and `test-rest`. The
last four are the default pytest suite in four parts. `test-rest` runs everything that the other three leave out, so a new test
directory needs no change. It also [checks the Authentik blueprint](../authentik-blueprint/) when a related file changed, which takes
about four minutes.

## Run the checks yourself

The short checks, as the commit hook runs them:

```bash
gh insitu run trunk-worthy
```

All checks, for example to reproduce a failure in `on_ready.yml`:

```bash
uv sync --group dev
gh insitu run trunk-worthy test audit
```

You do not need this before `gh tt deliver`, because `on_ready.yml` runs the same checks. The waves run in order, and a failing wave
stops the later ones.

To correct formatting and simple lint errors, run `gh insitu run fix-all`.

The hook checks the working tree, not only what is staged. A commit can therefore fail on a change that you left out with
`git add -p`.

## Rules of the short checks

A failing script prints `RULE <rule-id>: <file>:<line>: <what>. How to fix: <one line>`. Other tools print their own message.

| Check in `.insitu.yml` | What it enforces | Command |
| --- | --- | --- |
| `unused-symbols` | No unused functions, variables, arguments or imports in production code (vulture, confidence 80) | `uv run vulture` |
| `import-layering` | The layers between packages, set in `[tool.importlinter]` | `uv run lint-imports` |
| `config-drift` | `env-var-unlisted`, `helm-value-unused`, `helm-profile-orphan`, `helm-value-undocumented` | `uv run python scripts/check_config_drift.py` |
| `doc-links` | `doc-link-missing`, `doc-link-anchor`, `doc-path-missing` | `uv run python scripts/check_doc_links.py --tracked` |
| `repo-hygiene` | `tracked-backup-file`, `exec-without-shebang`, `tracked-but-ignored`, `duplicate-gitignore-rule`, `readme-layout-missing-row` | `uv run python scripts/check_repo_hygiene.py` |
| `docstring-provenance` | No issue, acceptance criterion or plan references in Python docstrings and comments | `uv run python scripts/check_docstring_provenance.py --tracked` |
| `mock-boundary-guardrail` | Mocks only at the boundaries listed in `scripts/approved-mock-boundaries.yaml` | `uv run python scripts/check_mock_boundaries.py ps-service/tests ps-cli/tests` |
| `chart-non-azure` | The example `values-non-azure.yaml` renders, its `HTTPRoute` and `ExternalSecret` objects match the schemas in `deploy/schemas`, and no `disk.csi.azure.com`, `Ingress` or NodePort Service is rendered | `./scripts/validate-chart-non-azure.sh` |
| `ruff-check` | The lint rules, including no `print` in service code (`T201`) | `uv run ruff check .` |

## Guard tests

These tests are part of the default pytest suite. They need no live service. They fail, and never skip, when `helm` or the Authentik
chart is missing. Each exemption is given with its reason at the top of the test file.

### Chart workloads

- **Enforces:** The main containers of a `Deployment`, `StatefulSet` or `DaemonSet` declare a `readinessProbe`. They declare a
  `startupProbe` if, and only if, they declare a `livenessProbe`. These containers, and those of a `Job` or `CronJob`, set
  `requests.cpu`, `requests.memory` and `limits.memory`.
  Every pod the chart owns sets `automountServiceAccountToken: false`. Every container and init container of it sets
  `allowPrivilegeEscalation: false`, `capabilities.drop: [ALL]` with no `capabilities.add`, `seccompProfile.type: RuntimeDefault`,
  `runAsNonRoot: true` and `readOnlyRootFilesystem: true`. The Authentik server and worker set the same fields except
  `readOnlyRootFilesystem`.
- **Exempt:** Jobs from the probe rule, and plain init containers from the probe and resource rules. An init container with
  `restartPolicy: Always` counts as a main container. The fields that `SECURITY_EXCEPTIONS` lists, with their reasons, for the
  container named there. An entry that no render uses, or that has no reason, fails the test.
- **Rendered with:** The default values, `authentik.enabled=true`, and the profile files `values-eval.yaml`, `values-azure.yaml`
  and `values-non-azure.yaml`.
- **Run:** `uv run pytest ps-service/tests/guardrails/test_chart_workloads.py`
- **Fix in:** The chart templates and values, `_helpers.tpl` for the security context

### PS Service network policy

- **Enforces:** One NetworkPolicy selects the PS Service pods and admits ingress on TCP 8000 only. With
  `psService.networkPolicy.ingressFrom` empty it admits every source, and with peers set it admits only them.
- **Run:** `uv run pytest ps-service/tests/guardrails/test_ps_service_network_policy.py`
- **Fix in:** `charts/policy-system/templates/ps-service-networkpolicy.yaml`

### Chart render

- **Enforces:** The chart renders to the manifests in the `.snap` snapshots under `ps-service/tests/fixtures/chart-render`. A change
  to what the chart renders fails until the snapshot is re-recorded, so the change shows as a diff in review.
- **Rendered with:** The default values (`base.snap`), and each profile file: `values-eval.yaml`, `values-azure.yaml` and
  `values-non-azure.yaml`. Each render has fixed placeholder credentials. Values that the chart
  generates at random and the chart version are normalised before the comparison.
- **Run:** `uv run pytest ps-service/tests/guardrails/test_chart_render_unchanged.py`
- **Fix in:** The chart templates and values. If the change is intended, re-record with
  `UPDATE_CHART_RENDER_SNAPSHOTS=1 uv run pytest ps-service/tests/guardrails/test_chart_render_unchanged.py` and review the diff.

### Production profiles

- **Enforces:** The renders of `values.yaml`, `values-azure.yaml` and `values-non-azure.yaml` have no NodePort Service, no `ollama`
  language model and no FalkorDB browser. A failure names the values file and the resource. The test also renders a copy of the
  chart with a NodePort default, which must fail. `isProductionProfile` is `false` only in `values-eval.yaml`, and
  `values-azure.yaml` repeats no value of `values.yaml`.
- **Run:** `uv run pytest ps-service/tests/guardrails/test_production_profiles.py`
- **Fix in:** `charts/policy-system/values.yaml`. Move an evaluator setting to `values-eval.yaml`.

### Migration coverage

- **Enforces:** Every directory of `NNNN_*.sql` files under `ps-service/src/ps_service` has an entry. The entry names its database, its
  newest migration, and the `postgres_live` tests that apply the migrations to an empty database and upgrade from the previous version.
- **Run:** `uv run pytest ps-service/tests/guardrails/test_migration_coverage.py`
- **Fix in:** `ps-service/tests/guardrails/migration_registry.py`

### Verifier tables

- **Enforces:** The backup and restore verifier fills every table that a `ps_state` or `ps_signing` migration creates, or the table is
  on `SEED_EMPTY_EXCEPTIONS`. No list names a table that no migration creates.
- **Run:** `uv run pytest ps-service/tests/guardrails/test_verifier_tables.py`
- **Fix in:** `ps-service/tests/guardrails/verifier_seeding.py` and `scripts/verify-backup-restore.sh`

### Script comments

- **Enforces:** No comment in `scripts/deploy-ps-eval.sh`, `scripts/deploy-ps-prod.sh` or `scripts/lib/authentik-owner.sh` has an
  acceptance criterion id or an issue number. Strings that the code needs are not comments.
- **Run:** `uv run pytest ps-service/tests/guardrails/test_script_comment_provenance.py`
- **Fix in:** The comments of those scripts

### Install page values

- **Enforces:** The example `values.yaml` on [Install with Helm](../../install/server/) renders with the release name of the page. It
  uses the default storage class, no Azure disks, the example host and the Secrets that the page creates.
- **Run:** `uv run pytest ps-service/tests/guardrails/test_install_page_values.py`
- **Fix in:** `docs/content/install/server/index.md`

### Non-Azure values

- **Enforces:** The example `values-non-azure.yaml` renders with `helm template`. The check script validates its `HTTPRoute` and
  `ExternalSecret` objects against the schemas in `deploy/schemas`. The render names no `disk.csi.azure.com`, no `Ingress` and no
  NodePort Service. The tests also run the script against a render and a schema that it must reject.
- **Run:** `uv run pytest ps-service/tests/guardrails/test_non_azure_values.py`
- **Fix in:** `charts/policy-system/values-non-azure.yaml`, or the chart template that renders the object. To update a schema, replace
  the file in `deploy/schemas` with the one of the new release of the Gateway API or the External Secrets Operator.

### Gateway on kind

- **Enforces:** The chart installs on a kind cluster with Envoy Gateway and a Gateway with a 443 listener, with Authentik on `/auth`
  through the Gateway API option. PS Service becomes Ready, OIDC discovery answers through the Gateway, and the release has no
  `hostAliases` and no NodePort Service. The workflow `chart-gateway-kind.yml` runs on a push to an issue branch that changes the chart or
  `deploy/kind-gateway`, and on request. It is not part of `gh tt deliver`.
- **Run:** `uv run pytest ps-service/tests/scripts/test_kind_gateway_install.py` checks the values, the Gateway files and the
  assertions of the script without a cluster.
- **Fix in:** `deploy/kind-gateway/`, or `scripts/ci/kind-gateway-install.sh`

### Site links

- **Enforces:** Every address of this site in a tracked file names a page and heading that exist. So does every link on a page of this
  site to another page, or to a document on GitHub.
- **Run:** `uv run pytest ps-service/tests/guardrails/test_site_links.py`
- **Fix in:** `docs/content/`

## Code scanning

CodeQL analyses the Python code and the GitHub Actions workflows for security problems, such as untrusted input that reaches a query,
a command or a file across several modules. The workflow `codeql.yml` runs on every push to a `ready/**` branch and to `main`, once a
week, and on request. The weekly run applies new CodeQL queries to code that has not changed. Test code (`**/tests/**` and
`ps-test-support/`) is excluded in `.github/codeql/codeql-config.yml`.

- **Where the alerts appear:** in the repository under **Security → Code scanning**. Filter by branch to see the alerts of a
  `ready/**` branch.
- **It only reports:** a finding never fails the workflow and never stops `merge-to-trunk`. Whether findings should block a merge has
  not been decided.
- **Handle an alert:** fix it, or dismiss it with a reason (*False positive*, *Used in tests* or *Won't fix*) and a comment that says
  why. If the fix is not trivial, create an issue and link it in the comment. Leave no alert open without one of these. A dismissal
  applies to every branch.

## Weekly scans

Some problems appear without a commit, for example a vulnerability published against a dependency that has not changed. The workflow
`scheduled-scans.yml` therefore scans `main` once a week, and on request, with one job per scan. Each job runs the check of the same
name from `.insitu.yml`, so you can run it yourself with `gh insitu task <check>`.

| Check | What it finds |
| --- | --- |
| `pip-audit` | A known vulnerability in a locked Python dependency, with the package, the version and the advisory ID |
| `npm-audit` | A known vulnerability in a dependency in `package-lock.json` |
| `deptry` | A package that a workspace member imports but does not declare in its `pyproject.toml`, or declares but never imports |
| `licences` | A runtime dependency of `ps-service` or `ps-cli` whose licence is not in `scripts/licence-allowlist.yaml` |
| `chart-config-scan` | A HIGH or CRITICAL misconfiguration that Trivy finds in the chart, rendered with the same profiles as the [chart workloads](#chart-workloads) guard |

- **Where failures appear:** a failed scan opens an issue titled `Weekly scan failed: <check>` with the label `needs-triage` and a link
  to the run. While that issue is open, a later failure of the same scan adds a comment to it. The job log names what was found.
- **It never stops a merge:** the weekly scans are not part of `on_ready.yml`. `deptry` and `licences` also run in the `audit` wave, so
  a delivery cannot add the problems they find.
- **Licences:** the allowlist follows from the project licence, EUPL-1.2. It admits permissive licences and the weak-copyleft licences
  in the EUPL appendix of compatible licences (MPL-2.0 and the LGPL), and leaves out the GPL and AGPL. Adding a licence is a licensing
  decision.
- **Pinned tools:** pip-audit and deptry are pinned in `.insitu.yml` and the dev group, and Trivy, with its SHA-256, in
  `scripts/scan_chart_config.py`. Trivy uses only the checks built into the pinned release, so new checks arrive with a version bump.

## Fix a failure

Fix the cause first. Add an exception only when the code is correct as it is.

| Check | Exception or fix |
| --- | --- |
| Unused symbol that a fixed signature needs | `# noqa: V107` for an argument or `# noqa: V104` for an import, on the line, with the reason after it. There is no global list of names. |
| Import layering | An entry in `ignore_imports` of the `entry-layer` contract, with a comment that names the open issue that removes it. Do not add one for new code. |
| Config drift | Document the value or variable where the rule points. The only exceptions are in `PROFILE_ORPHAN_BASELINE` in `scripts/check_config_drift.py`, each with a reason. |
| Broken link after a file was moved or deleted | Change the files that link to it. |
| deptry finds a declared package that is never imported, but is needed | An entry in `[tool.deptry.per_rule_ignores]` of the member's `pyproject.toml`, with a comment that gives the reason. Declare a package that you import. |
| Licence not on the allowlist | Replace the dependency. If the licence is compatible with EUPL-1.2, add it to `allowed` in `scripts/licence-allowlist.yaml` and say why in the commit. For metadata that is wrong or missing, add an entry to `overrides` with its source. |
| Chart misconfiguration found by Trivy | Change the chart. If the setting is intended, add an entry to `scripts/chart-scan-exceptions.yaml` with the check ID, the rendered file and the reason. An entry that no longer matches fails the scan. |

### Update the API snapshot

`ps-service/tests/api/test_no_drift_surface.py` fails when the REST or MCP interface differs from the snapshot in
`ps-service/tests/fixtures/api-surface/`. If you changed the interface on purpose, create the snapshot again and format it:

```bash
UV_NO_SYNC=1 uv run python -c "import json, sys; sys.path.insert(0, 'ps-service/tests/api'); import test_no_drift_surface as t; t._SNAPSHOT.write_text(json.dumps(t._current_surface(), indent=2, sort_keys=True) + chr(10), encoding='utf-8')"
npx --no-install prettier --write ps-service/tests/fixtures/api-surface/service-surface-before-drift-detector.json
```

## What reviewers check

No tool checks these rules:

- **Design:** the size of components, new dependencies between packages, names, changes to public contracts, and whether a new test adds
  value.
- **Security:** authorization of new routes and tools, limits on input, and how secrets are handled.
- **Logging:** no secrets or personal data in log entries, and one set of outcome labels.
- **Database:** the registered migration tests pass against a live Postgres (`uv run pytest -m postgres_live`). CI does not run them.
- **Deployment:** probe timings and resource sizes fit the workload, images are pinned, and shell scripts pass shellcheck.
- **Dependencies:** a new dependency is needed and maintained.
- **Documentation:** component pages match the [component list](../architecture/components/), and removed symbols appear nowhere. To prove a removal, search the
  whole repository: `git grep -n <symbol>`.
- **Provenance:** no issue or plan references in the comments of YAML and TOML files.
- **Tests:** no duplicated test bodies.
