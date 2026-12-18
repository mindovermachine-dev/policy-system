#!/usr/bin/env bash
# Renders charts/policy-system with values-non-azure.yaml, the example for a cluster that is not
# Azure, and checks the render:
#   - every HTTPRoute and ExternalSecret validates against the pinned schema in deploy/schemas
#     (override the directory with SCHEMA_DIR);
#   - no object names disk.csi.azure.com, is an Ingress, or is a NodePort Service.
# Extra arguments go to `helm template` after the values file, for example `--set key=value`.
# The render and both kinds of object must be present, so an empty render does not pass.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CHART_DIR="$REPO_ROOT/charts/policy-system"
SCHEMA_DIR="${SCHEMA_DIR:-$REPO_ROOT/deploy/schemas}"

HELM="${HELM_BIN:-helm}"
if ! command -v "$HELM" >/dev/null 2>&1 && [ -x "$HOME/.local/bin/helm" ]; then
  HELM="$HOME/.local/bin/helm"
fi

MANIFEST="$(mktemp)"
trap 'rm -f "$MANIFEST"' EXIT

"$HELM" template ps "$CHART_DIR" --values "$CHART_DIR/values-non-azure.yaml" "$@" >"$MANIFEST"

cd "$REPO_ROOT"
SCHEMA_DIR="$SCHEMA_DIR" MANIFEST="$MANIFEST" uv run python -I - <<'PY'
import json
import os
import sys
from pathlib import Path

import jsonschema
import yaml

AZURE_PROVISIONER = "disk.csi.azure.com"
SCHEMAS = {"HTTPRoute": "httproute_v1.json", "ExternalSecret": "externalsecret_v1.json"}

text = Path(os.environ["MANIFEST"]).read_text(encoding="utf-8")
documents = [d for d in yaml.safe_load_all(text) if isinstance(d, dict)]
schema_dir = Path(os.environ["SCHEMA_DIR"])
problems = []

if AZURE_PROVISIONER in text:
    problems.append(f"the render names {AZURE_PROVISIONER}")

for document in documents:
    kind, name = document["kind"], document["metadata"]["name"]
    if kind == "Ingress":
        problems.append(f"Ingress {name} is rendered")
    if kind == "Service" and document["spec"].get("type") == "NodePort":
        problems.append(f"NodePort Service {name} is rendered")

for kind, schema_file in SCHEMAS.items():
    objects = [d for d in documents if d["kind"] == kind]
    if not objects:
        problems.append(f"no {kind} is rendered")
    schema = json.loads((schema_dir / schema_file).read_text(encoding="utf-8"))
    validator = jsonschema.validators.validator_for(schema)(schema)
    for document in objects:
        for error in validator.iter_errors(document):
            where = "/".join(str(part) for part in error.absolute_path) or "(root)"
            problems.append(f"{kind} {document['metadata']['name']} fails {schema_file} at {where}: {error.message}")

for problem in problems:
    print(f"validate-chart-non-azure: {problem}", file=sys.stderr)
if problems:
    sys.exit(1)
print(f"validate-chart-non-azure: {len(documents)} objects rendered, schemas and exclusions hold")
PY
