---
title: Run the tests
description: Run the tests for your change, the default suite and the live suites.
---

Write the test first, then the code (test-driven development).

## Run the tests for your change

```bash
uv run python scripts/run_changed_tests.py
```

This is enough before `gh tt wrapup`. To see the selection without running it, add `--list`.

The selection goes by directory, so it can miss a test in another package that your change breaks. The whole suite runs before the
merge and finds that.

## Run the default suite

```bash
uv run pytest
```

This runs everything except the slow tests that need other services. It needs `helm` and the packaged Authentik chart, and fails
without them. To fetch the chart, run `helm dependency build charts/policy-system`.

The tests run in parallel, with one worker for each core and at most one for each 800 MiB of available memory. The first line of the
output gives the count and the limit that set it. `-n N` sets the count yourself.

To run in one process, for example to use `pdb` or `-s`, add `-n0`:

```bash
uv run pytest -n0 -s ps-service/tests/path/to/test_file.py
```

## Run the live suites

A live test needs a real service, and has a marker for each one, such as `falkordb_live`, `postgres_live`, `llm_live` or
`cellar_live`.

:::danger
Use throwaway FalkorDB and Postgres containers, never a shared graph or one with data you keep. Some suites delete and rebuild the
graphs of an instrument.
:::

1. Start the containers.
2. Set the variables for the suites that you run:

   | Variable | Needed for |
   | --- | --- |
   | `PS_TEST_FALKORDB_HOST`, `PS_TEST_FALKORDB_PORT` | `falkordb_live` |
   | `PS_FALKORDB_HOST`, `PS_FALKORDB_PORT` | Tests that read the configuration of PS Service |
   | `PS_TEST_POSTGRES_SUPERUSER_DSN` | `postgres_live`. The tests create a scratch cluster with it. |
   | `PS_STATE_POSTGRES_*`, `PS_PASSKEYSIGNING_POSTGRES_*` with `_HOST`, `_PORT`, `_DATABASE`, `_USER`, `_PASSWORD` | Some `postgres_live` tests |
   | `PS_LLMINTERFACE_MODEL`, `PS_LLMINTERFACE_EMBED_MODEL`, `AZURE_API_BASE`, `AZURE_API_VERSION`, `AZURE_API_KEY` | `llm_live` |

   `cellar_live` needs network access to `publications.europa.eu`.

3. For `postgres_live`, create the databases and roles:

   ```bash
   psql "$PS_TEST_POSTGRES_SUPERUSER_DSN" \
     -c "create role ps_state login password '<state-password>'" \
     -c "create role ps_signing login password '<signing-password>'" \
     -c "create database ps_state owner ps_state" \
     -c "create database ps_signing owner ps_signing"
   ```

4. Run the suites:

   ```bash
   uv run pytest -m "falkordb_live or postgres_live"
   ```

Each suite creates and removes its own graphs, so none needs existing data.

Live tests share services, so they run in one process. Do not add `-n` to a live run: parallel live tests are not supported.

A test that needs several services has all of their markers. To run such tests, join the markers with `and`, for example
`-m "integration and falkordb_live"`.

Do not add `-o addopts=""` when you run more than one test file. It removes `--import-mode=importlib`, and test files with the same
name in different packages then collide.
