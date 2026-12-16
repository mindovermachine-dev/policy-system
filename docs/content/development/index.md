---
title: Development
description: Working on Policy System itself.
---

The steps from picking an issue to delivering it are in
[CONTRIBUTING.md](https://github.com/mindovermachine-dev/policy-system/blob/main/CONTRIBUTING.md).

## Make a change

- [Set up a development environment](./setup/): open the dev container and run PS Service from source.
- [Run the tests](./testing/): the tests for your change, the default suite and the live suites.
- [Checks](./checks/): what runs when, and how to fix a failure.
- [Coding principles](./coding-standards/) and the [Python standard](./coding-standards/python/): the rules for code.

## Maintain the project

- [Triage issues](./triage/): how to classify an issue, and which one to work on next.
- [Releases](./releasing/): how a version is chosen.
- [Update dependencies](./dependencies/): Dependabot, uv and pinned actions.
- [Change the FalkorDB image](./falkordb-image/): move to another version, and roll back.

## Verify the system

- [Verify backup and restore](./backup-verification/): prove that a restore brings everything back.
- [Verify the evaluator](./evaluator-verification/): what is verified, what is open and how to record a result.
- [Check the Authentik blueprint](./authentik-blueprint/): how CI tests the blueprint, and how to run the test yourself.
- [Test the security posture](./security-test/): what the security test covers, and how to run it.

The architecture documents are in the [docs folder on GitHub](https://github.com/mindovermachine-dev/policy-system/tree/main/docs/architecture).
