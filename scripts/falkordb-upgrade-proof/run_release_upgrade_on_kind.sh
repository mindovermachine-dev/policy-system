#!/usr/bin/env bash
# Proves that an upgrade of a whole release keeps the graphs that PS Service wrote (issue #454).
#
#   scripts/falkordb-upgrade-proof/run_release_upgrade_on_kind.sh --from-chart-version <version>
#       --image <repository>:<tag> [--context kind-policy-system] [--out-dir DIR] [--instrument ID ...]
#
#   --from-chart-version  The published chart (oci://ghcr.io/mindovermachine-dev/charts/policy-system)
#                         that the release starts on, with its own FalkorDB and PS Service images.
#   --image               The PS Service image built from this working tree. The kind node must be able
#                         to pull it: the chart sets `imagePullPolicy: Always`, so push it to a registry
#                         that the node reaches (see docs/content/development/backup-verification/).
#   --instrument          Curated instrument to seed (repeatable; default ENGPRAC-1.0 and CRA-1.0).
#
# Installs the release into a scratch namespace of a kind cluster, with a stub OIDC issuer and no
# Authentik, and walks it through three phases:
#
#   before    the previous chart: PS Service restores the instruments from the curated catalog, through
#             the Graph Write Gateway, so the graphs and the mutation log are both written the way a
#             customer's are
#   after     `helm upgrade` to the chart of this working tree and --image
#   rollback  the steps of the operations guide (Go back to an earlier version): PS Service and FalkorDB
#             stopped, the FalkorDB volume emptied but for `redis-data-*`, `helm rollback` to the first
#             revision
#
# Each phase waits until `/status` reports ready, then records the canonical digest of every logged
# graph (scripts/backup-restore-verify/graph_digests.py) and, per graph, the node counts per label, the
# edge counts per type and the index definitions, plus the graph list, into DIR/<phase>.digests.json
# and DIR/<phase>.counts.txt.
#
# The run exits 1 unless after and rollback both equal before, and, after the upgrade, every
# `startup_replay` entry of PS Service is free of `gated`. When the old image runs Redis and the new
# one Valkey, it also requires that FalkorDB moved the old files into `redis-data-<UTC time>.rdb` and
# that PS Service logged `server_unmarked`.
#
# FALKORDB_PROOF_EXTRA_NODE=1 adds one node to a graph directly on FalkorDB, outside the mutation
# log, before the before snapshot. A rebuild from the log leaves it out, so the run must then exit 1,
# which shows the comparison can fail.
#
# Only a kind-* context is accepted, and the scratch namespace is deleted on exit.

set -euo pipefail

readonly USAGE="Usage: run_release_upgrade_on_kind.sh --from-chart-version <version> --image <repository>:<tag> [--context kind-policy-system] [--out-dir DIR] [--instrument ID ...]"
readonly CHART_DIR="charts/policy-system"
readonly CHART_REF="oci://ghcr.io/mindovermachine-dev/charts/policy-system"
readonly RELEASE="policy-system"
readonly SERVER_MARK_KEY="ps:graph-log:rebuilt"
readonly READY_TIMEOUT_SECONDS=1200

FROM_VERSION=""
IMAGE=""
CONTEXT="kind-policy-system"
OUT_DIR=""
INSTRUMENTS=()

die() {
  printf 'error: %s\n' "$1" >&2
  exit "${2:-1}"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --from-chart-version | --image | --context | --out-dir | --instrument)
      [[ $# -ge 2 ]] || die "$1 needs a value. ${USAGE}" 2
      case "$1" in
        --from-chart-version) FROM_VERSION="$2" ;;
        --image) IMAGE="$2" ;;
        --context) CONTEXT="$2" ;;
        --out-dir) OUT_DIR="$2" ;;
        --instrument) INSTRUMENTS+=("$2") ;;
      esac
      shift 2
      ;;
    -h | --help)
      printf '%s\n' "${USAGE}"
      exit 0
      ;;
    *)
      die "unknown argument: $1. ${USAGE}" 2
      ;;
  esac
done

[[ -n "${FROM_VERSION}" ]] || die "--from-chart-version is required. ${USAGE}" 2
[[ "${IMAGE}" == *:* ]] || die "--image must be <repository>:<tag>. ${USAGE}" 2
[[ "${CONTEXT}" == kind-* ]] || die "refusing context '${CONTEXT}': only kind-* clusters are accepted" 2

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
readonly REPO_ROOT
readonly TOOLS_DIR="${REPO_ROOT}/scripts/backup-restore-verify"
cd "${REPO_ROOT}"

if [[ -z "${OUT_DIR}" ]]; then
  OUT_DIR="$(mktemp -d)"
fi
mkdir -p "${OUT_DIR}"

NAMESPACE="ps-upgrade-proof-$$"
readonly NAMESPACE
readonly ISSUER="http://oidc-stub.${NAMESPACE}.svc:8080"
readonly SERVICE="deploy/${RELEASE}-ps-service"
readonly FALKORDB="deploy/${RELEASE}-falkordb"
readonly POSTGRES="deploy/${RELEASE}-ps-postgres"

kc() {
  kubectl --context "${CONTEXT}" --namespace "${NAMESPACE}" "$@"
}

hc() {
  helm --kube-context "${CONTEXT}" --namespace "${NAMESPACE}" "$@"
}

cleanup() {
  hc uninstall "${RELEASE}" --wait=false >/dev/null 2>&1 || true
  kubectl --context "${CONTEXT}" delete namespace "${NAMESPACE}" --wait=false --ignore-not-found >/dev/null 2>&1 || true
}
trap cleanup EXIT

# The values of the scratch release, on top of values-eval.yaml: a stub issuer instead of Authentik,
# a dummy LLM, and no NodePort, so it can run beside another release on the same cluster. The
# upgrade reuses them and passes no profile file, which would turn the NodePort back on.
values_file() {
  cat >"${OUT_DIR}/values.yaml" <<YAML
psService:
  auth: {issuer: "${ISSUER}", audience: upgrade-proof}
  authzBootstrapOwner: {subject: upgrade-proof, issuer: "${ISSUER}"}
  publicUrl: https://ps.invalid
authentik: {enabled: false}
falkordb: {browser: {enabled: false}}
llm: {azure: {apiKey: dummy-not-a-credential, apiBase: "https://llm.invalid"}}
YAML
  printf '%s' "${OUT_DIR}/values.yaml"
}

start_oidc_stub() {
  kc create configmap oidc-stub-files \
    --from-literal=openid-configuration="{\"issuer\":\"${ISSUER}\",\"jwks_uri\":\"${ISSUER}/jwks\",\"id_token_signing_alg_values_supported\":[\"RS256\"]}" \
    --from-literal=jwks='{"keys":[]}' >/dev/null
  kc apply -f - >/dev/null <<YAML
apiVersion: apps/v1
kind: Deployment
metadata: {name: oidc-stub}
spec:
  replicas: 1
  selector: {matchLabels: {app: oidc-stub}}
  template:
    metadata: {labels: {app: oidc-stub}}
    spec:
      containers:
        - name: stub
          image: "${IMAGE}"
          command: [sh, -c, "mkdir -p /tmp/s/.well-known && cp /files/openid-configuration /tmp/s/.well-known/ && cp /files/jwks /tmp/s/jwks && cd /tmp/s && python -m http.server 8080"]
          volumeMounts: [{name: files, mountPath: /files}]
      volumes: [{name: files, configMap: {name: oidc-stub-files}}]
---
apiVersion: v1
kind: Service
metadata: {name: oidc-stub}
spec:
  selector: {app: oidc-stub}
  ports: [{port: 8080}]
YAML
  kc rollout status deployment/oidc-stub --timeout=600s >/dev/null
}

# Polls `/status` inside the PS Service pod until it reports ready.
wait_ready() {
  local deadline=$((SECONDS + READY_TIMEOUT_SECONDS)) body=""
  while ((SECONDS < deadline)); do
    body="$(kc exec "${SERVICE}" -c ps-service -- python -c \
      'import urllib.request; print(urllib.request.urlopen("http://localhost:8000/status", timeout=5).read().decode())' \
      2>/dev/null || true)"
    if [[ "${body}" == *'"status":"ready"'* || "${body}" == *'"status": "ready"'* ]]; then
      printf 'ready: %s\n' "${body}"
      return 0
    fi
    sleep 5
  done
  die "PS Service did not report ready within ${READY_TIMEOUT_SECONDS}s: ${body:-no answer}"
}

pipe_tool() {
  local tool="$1"
  shift
  kc exec -i "${SERVICE}" -c ps-service -- python - "$@" <"${TOOLS_DIR}/${tool}"
}

logged_graphs() {
  kc exec "${POSTGRES}" -c ps-postgres -- \
    psql -U postgres_admin -d ps_state -tA -c "SELECT DISTINCT graph FROM graph_log.entries ORDER BY 1"
}

ro() {
  kc exec "${FALKORDB}" -- redis-cli GRAPH.RO_QUERY "$1" "$2" |
    grep -v -E '^(Cached execution|Query internal execution time|Graph version)'
}

snapshot() {
  local phase="$1" graph
  local -a graphs args=()
  mapfile -t graphs < <(logged_graphs)
  [[ ${#graphs[@]} -gt 0 ]] || die "${phase}: the mutation log names no graph"
  for graph in "${graphs[@]}"; do
    args+=(--graph "${graph}")
  done
  pipe_tool graph_digests.py snapshot "${args[@]}" --out /dev/stdout --host "${RELEASE}-falkordb" \
    >"${OUT_DIR}/${phase}.digests.json" 2>/dev/null
  {
    for graph in "${graphs[@]}"; do
      printf '== %s labels\n' "${graph}"
      ro "${graph}" 'MATCH (n) RETURN labels(n), count(n) ORDER BY labels(n)'
      printf '== %s edges\n' "${graph}"
      ro "${graph}" 'MATCH ()-[r]->() RETURN type(r), count(r) ORDER BY type(r)'
      printf '== %s indexes\n' "${graph}"
      ro "${graph}" 'CALL db.indexes() YIELD label, properties, types, entitytype RETURN label, properties, types, entitytype ORDER BY label'
    done
    printf '== graph list\n'
    kc exec "${FALKORDB}" -- redis-cli GRAPH.LIST | sort
  } >"${OUT_DIR}/${phase}.counts.txt"
  printf '%s: %d graphs\n' "${phase}" "${#graphs[@]}"
}

falkordb_image() {
  kc get "${FALKORDB}" -o jsonpath='{.spec.template.spec.containers[0].image}'
}

server_name() {
  kc exec "${FALKORDB}" -- redis-cli INFO server | tr -d '\r' | awk -F: '$1 == "server_name" {print $2}'
}

replay_log() {
  kc exec "${SERVICE}" -c ps-service -- sh -c 'grep -h "\"startup_replay\"" "${PS_LOGGING_DIR:-/var/log/ps-service}"/ps-service.jsonl' || true
}

status=0
fail() {
  printf 'FAIL: %s\n' "$1" >&2
  status=1
}

compare() {
  local phase="$1"
  if ! uv run --quiet --project "${REPO_ROOT}" python "${TOOLS_DIR}/graph_digests.py" compare \
    "${OUT_DIR}/before.digests.json" "${OUT_DIR}/${phase}.digests.json"; then
    fail "${phase}: the graph digests differ from before"
  fi
  if ! diff -u "${OUT_DIR}/before.counts.txt" "${OUT_DIR}/${phase}.counts.txt"; then
    fail "${phase}: the counts, indexes or graph list differ from before"
  fi
}

printf 'context: %s  namespace: %s  out: %s\n' "${CONTEXT}" "${NAMESPACE}" "${OUT_DIR}"
kubectl --context "${CONTEXT}" create namespace "${NAMESPACE}" >/dev/null
VALUES="$(values_file)"
readonly VALUES

printf '\n-- phase before (chart %s)\n' "${FROM_VERSION}"
start_oidc_stub
hc install "${RELEASE}" "${CHART_REF}" --version "${FROM_VERSION}" \
  -f "${CHART_DIR}/values-eval.yaml" -f "${VALUES}" \
  --wait --wait-for-jobs --timeout 30m >/dev/null
wait_ready
seed_args=()
for instrument in ${INSTRUMENTS[@]+"${INSTRUMENTS[@]}"}; do
  seed_args+=(--instrument "${instrument}")
done
pipe_tool seed_content.py ${seed_args[@]+"${seed_args[@]}"} >"${OUT_DIR}/seed.log" 2>&1 ||
  die "seeding through PS Service failed; see ${OUT_DIR}/seed.log"
if [[ "${FALKORDB_PROOF_EXTRA_NODE:-0}" == "1" ]]; then
  graph="$(logged_graphs | head -n 1)"
  kc exec "${FALKORDB}" -- redis-cli GRAPH.QUERY "${graph}" 'CREATE (:ProofExtra)' >/dev/null
  kc exec "${FALKORDB}" -- redis-cli SAVE >/dev/null
  printf 'added one node to %s outside the mutation log\n' "${graph}"
fi
kc exec "${FALKORDB}" -- redis-cli SAVE >/dev/null
OLD_IMAGE="$(falkordb_image)"
OLD_SERVER="$(server_name)"
printf 'falkordb: %s (%s)\n' "${OLD_IMAGE}" "${OLD_SERVER:-redis}"
snapshot before

printf '\n-- phase after (chart of this working tree, %s)\n' "${IMAGE}"
hc upgrade "${RELEASE}" "${CHART_DIR}" --reset-then-reuse-values \
  --set psService.image.repository="${IMAGE%:*}" --set psService.image.tag="${IMAGE##*:}" \
  --wait --wait-for-jobs --timeout 30m >/dev/null
wait_ready
NEW_SERVER="$(server_name)"
printf 'falkordb: %s (%s)\n' "$(falkordb_image)" "${NEW_SERVER:-redis}"
kc logs "${FALKORDB}" | grep 'falkordb-move-redis-data' | tee "${OUT_DIR}/after.move.log" || true
replay_log | tee "${OUT_DIR}/after.replay.log"
snapshot after
compare after
if grep -q '"outcome": "gated"' "${OUT_DIR}/after.replay.log"; then
  fail "after: PS Service gated a graph"
fi
if [[ "${OLD_SERVER:-redis}" != "valkey" && "${NEW_SERVER}" == "valkey" ]]; then
  grep -q 'moved every entry of' "${OUT_DIR}/after.move.log" ||
    fail "after: FalkorDB did not move the files that Redis wrote"
  grep -q '"outcome": "server_unmarked"' "${OUT_DIR}/after.replay.log" ||
    fail "after: PS Service did not log server_unmarked"
fi
[[ "$(kc exec "${FALKORDB}" -- redis-cli EXISTS "${SERVER_MARK_KEY}")" == "1" ]] ||
  fail "after: the key ${SERVER_MARK_KEY} is not set"

printf '\n-- phase rollback (the steps of the operations guide)\n'
kc scale "${SERVICE}" "${FALKORDB}" --replicas=0 >/dev/null
for component in ps-service falkordb; do
  kc wait --for=delete pod -l "app.kubernetes.io/component=${component}" --timeout=300s >/dev/null 2>&1 || true
done
kc apply -f - >/dev/null <<YAML
apiVersion: v1
kind: Pod
metadata: {name: falkordb-rollback}
spec:
  restartPolicy: Never
  containers:
    - name: helper
      image: "$(falkordb_image)"
      command: ["sleep", "3600"]
      volumeMounts: [{name: fdb, mountPath: /fdb}]
  volumes: [{name: fdb, persistentVolumeClaim: {claimName: ${RELEASE}-falkordb-data}}]
YAML
kc wait --for=condition=Ready pod/falkordb-rollback --timeout=600s >/dev/null
kc exec falkordb-rollback -- sh -c "find /fdb -mindepth 1 -maxdepth 1 ! -name 'redis-data-*' -exec rm -rf {} +"
kc delete pod falkordb-rollback --wait=true >/dev/null
hc rollback "${RELEASE}" 1 --wait --timeout 30m >/dev/null
kc scale "${SERVICE}" "${FALKORDB}" --replicas=1 >/dev/null
kc rollout status "${FALKORDB}" --timeout=600s >/dev/null
wait_ready
ROLLBACK_SERVER="$(server_name)"
printf 'falkordb: %s (%s)\n' "$(falkordb_image)" "${ROLLBACK_SERVER:-redis}"
snapshot rollback
compare rollback

if [[ "${status}" -ne 0 ]]; then
  printf '\nFAIL: see above\n' >&2
  exit 1
fi
printf '\nOK: the graphs that PS Service wrote survive the upgrade and the rollback\n'
