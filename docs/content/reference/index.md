---
title: Reference
description: Settings, formats, limits and the domain model.
---

- [Helm chart values](./helm-values/): every setting of the chart, with its default and effect.
- [Identity provider](./identity-provider/): the login settings, and how the bundled Authentik is configured.
- [ps-cli](./ps-cli/): commands, contexts and settings.
- [Access roles](./roles/): what each role allows, and who can grant it.
- [Intake format](./intake-format/): the JSON format for importing an internal document.
- [Domain model](./domain-model/): every node, property and relationship of the compliance graph.
- [Status and metrics](./status-and-metrics/): the status endpoint, the probes and the Prometheus metrics.
- [Error responses](./error-responses/): the error body, every error code, MCP tool errors and approval outcome errors.
- [Service limits and timeouts](./service-limits/): timeouts, request limits and approval addresses.
- [Production security](./production-security/): what a production installation exposes, and how its keys are protected.
- [Evaluator security](./evaluator-security/): what the evaluator exposes and the risks that remain.
- [Evaluator deploy script](./evaluator-script/): what `scripts/deploy-ps-eval.sh` does, in order.
