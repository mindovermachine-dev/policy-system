---
title: Test the security posture
description: What the repeatable security test covers, how to run it and how to read the result.
---

The security test is run by an AI agent that tries to find weaknesses in a throwaway installation. It gives a score with a trend, a
list of findings, and a signal that says whether someone must look at them.

## Run the test

You need a dedicated installation with synthetic data only. The test must never reach production, real secrets or personal data.

1. Make sure that `psService.localTestBypass.enabled` is `false`. Otherwise the run is void.
2. Ask the agent to "run the pen test", "scenario A" or "scenario B". This starts the `ps-pentest` skill.
3. Confirm or refuse each step that the agent pauses on. It asks before anything that cannot be undone or is close to production.
4. Read the report, and decide what to fix.
5. Review and commit the changes to the files below. The agent does not commit them.

There is no fixed schedule. Run the test before a release, or when you need it.

| Scenario | The agent has | It shows |
| --- | --- | --- |
| A | No login | What an outside attacker can do. It sets the score. |
| B | A login with a given role | Whether a user with few rights stays within them |

## What it covers

| Covered | Not covered |
| --- | --- |
| The REST and MCP interfaces of PS Service | The Claude Desktop plugin |
| The installed infrastructure, FalkorDB and how its browser is exposed | The internal security of the FalkorDB browser |
| What is sent to the language model | Real production installations |
| The GitHub Actions pipelines | Real personal data |
| TLS | |
| Known vulnerabilities and version pins of other software that is installed | |

`ps-cli` is used as the attacking client.

## Why it has no pass or fail

The test looks for weaknesses instead of checking a list of requirements. A list written beforehand would steer the agent towards
confirming what we already believe, and a pass would give false confidence. So the agent reports what it finds, and a person judges the
report afterwards. What *should* be true is written into a finding as the way to fix it, after the discovery.

For the same reason, the coverage map is a minimum. Findings outside it are expected.

## Files

The files are beside the skill, in `.agents/skills/ps-pentest/`.

| File | Contents |
| --- | --- |
| `SKILL.md` | The procedure, the scoring and the limits that the agent follows |
| `threat-coverage-map.md` | What is probed on each surface, and what is not covered |
| `baseline.yaml` | Known findings and the scoring settings. Each run is compared with it. |
| `posture-history.md` | The score of every run |
| `run-report-template.md` | The form of a report |
