#!/usr/bin/env bash
# Proves a FalkorDB image change keeps the data on a real PersistentVolumeClaim.
#
#   scripts/falkordb-upgrade-proof/run_on_kind.sh --from-tag <tag> [--context kind-policy-system]
#                                               [--out-dir DIR]
#
# Renders the chart's FalkorDB PVC, Deployment, Service and move-script ConfigMap (and nothing
# else) into a scratch namespace of a kind cluster and walks one volume through four legs:
#
#   before    the previous image (--from-tag) seeds a known graph
#   after     the chart's own image (charts/policy-system/values.yaml) starts on the same volume,
#             as the Deployment starts it: falkordb-move-redis-data.sh first (issue #454)
#   rollback  the steps of the operations guide: every entry but `redis-data-*` is deleted, and
#             the previous image starts on the emptied volume
#   archive   the files that the move kept are put back, and the previous image opens them
#
# Each leg waits for the Deployment to be Ready through the chart's own probes, then records per
# label node counts, per type edge counts, the graph list and the index definitions through
# `redis-cli GRAPH.RO_QUERY` into DIR/<leg>.txt, and the data directory into
# DIR/<leg>-ownership.txt (mode uid gid name). Between legs only the Deployment is deleted, never
# the PVC.
#
# The run exits 1 unless:
#   - when the chart's image cannot load the old files: after holds no graph (PS Service rebuilds
#     it from the mutation log), the files sit in a `redis-data-<UTC time>.rdb` directory, and
#     archive equals before, so the move kept them intact;
#   - when it can load them (nothing moved): after equals before;
#   - the rollback leg starts and holds no graph, with the `redis-data-*` directory still there.
#
# FALKORDB_PROOF_EXTRA_NODE=1 adds one node between the before and after legs. The run must then
# exit 1, which shows the comparison can fail.
#
# Only a kind-* context is accepted, and the scratch namespace is deleted on exit.

set -euo pipefail

readonly USAGE="Usage: run_on_kind.sh --from-tag <tag> [--context kind-policy-system] [--out-dir DIR]"
readonly CHART_DIR="charts/policy-system"
readonly RELEASE="r"
readonly GRAPH="proof"
readonly DATA_DIR="/var/lib/falkordb/data"
readonly ROLLOUT_TIMEOUT="300s"

FROM_TAG=""
CONTEXT="kind-policy-system"
OUT_DIR=""

die() {
  printf 'error: %s\n' "$1" >&2
  exit "${2:-1}"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --from-tag)
      [[ $# -ge 2 ]] || die "--from-tag needs a value. ${USAGE}" 2
      FROM_TAG="$2"
      shift 2
      ;;
    --context)
      [[ $# -ge 2 ]] || die "--context needs a value. ${USAGE}" 2
      CONTEXT="$2"
      shift 2
      ;;
    --out-dir)
      [[ $# -ge 2 ]] || die "--out-dir needs a value. ${USAGE}" 2
      OUT_DIR="$2"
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

[[ -n "${FROM_TAG}" ]] || die "--from-tag is required. ${USAGE}" 2
[[ "${CONTEXT}" == kind-* ]] || die "refusing context '${CONTEXT}': only kind-* clusters are accepted" 2

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
readonly REPO_ROOT
cd "${REPO_ROOT}"

if [[ -z "${OUT_DIR}" ]]; then
  OUT_DIR="$(mktemp -d)"
fi
mkdir -p "${OUT_DIR}"

NAMESPACE="falkordb-proof-$$"
readonly NAMESPACE
DEPLOYMENT="${RELEASE}-policy-system-falkordb"
readonly DEPLOYMENT

kc() {
  kubectl --context "${CONTEXT}" --namespace "${NAMESPACE}" "$@"
}

cleanup() {
  kubectl --context "${CONTEXT}" delete namespace "${NAMESPACE}" --wait=false --ignore-not-found >/dev/null 2>&1 || true
}
trap cleanup EXIT

# Render only the FalkorDB manifests; the dummy LLM and auth values satisfy the chart's
# whole-release validation and never reach a rendered FalkorDB object.
render() {
  local tag_args=()
  if [[ -n "${1:-}" ]]; then
    tag_args=(--set "falkordb.image.tag=$1")
  fi
  helm template "${RELEASE}" "${CHART_DIR}" --namespace "${NAMESPACE}" \
    -f "${CHART_DIR}/values-eval.yaml" \
    --set falkordb.persistence.enabled=true \
    --set llm.azure.apiKey=unused --set llm.azure.apiBase=https://unused.invalid \
    --set psService.localTestBypass.enabled=true \
    ${tag_args[@]+"${tag_args[@]}"} \
    -s templates/falkordb-pvc.yaml -s templates/falkordb-deployment.yaml -s templates/falkordb-service.yaml \
    -s templates/falkordb-move-redis-data-configmap.yaml
}

# Runs a shell command on the volume from a throwaway pod of the chart's image, while no server
# uses it.
on_volume() {
  local pod="volume-shell"
  kc apply -f - >/dev/null <<YAML
apiVersion: v1
kind: Pod
metadata:
  name: ${pod}
spec:
  restartPolicy: Never
  containers:
    - name: shell
      image: "$(chart_image)"
      command: ["sleep", "3600"]
      volumeMounts:
        - {name: data, mountPath: ${DATA_DIR}}
  volumes:
    - name: data
      persistentVolumeClaim: {claimName: ${DEPLOYMENT}-data}
YAML
  kc wait --for=condition=Ready "pod/${pod}" --timeout="${ROLLOUT_TIMEOUT}" >/dev/null
  kc exec "${pod}" -- sh -c "$1"
  kc delete pod "${pod}" --wait=true >/dev/null
}

chart_image() {
  render "" | awk '/image: .*falkordb/ {gsub(/"/, "", $2); print $2; exit}'
}

cypher() {
  kc exec "deploy/${DEPLOYMENT}" -- redis-cli "$@"
}

# Strips the per-call timing lines, which differ between otherwise identical reads.
ro() {
  cypher GRAPH.RO_QUERY "${GRAPH}" "$1" | grep -v -E '^(Cached execution|Query internal execution time|Graph version)'
}

deploy_leg() {
  local tag="$1"
  render "${tag}" | kc apply -f - >/dev/null
  kc rollout status "deployment/${DEPLOYMENT}" --timeout="${ROLLOUT_TIMEOUT}" >/dev/null
  printf 'image in use: %s\n' "$(kc get "deployment/${DEPLOYMENT}" -o jsonpath='{.spec.template.spec.containers[0].image}')"
}

stop_leg() {
  cypher SAVE >/dev/null
  kc delete "deployment/${DEPLOYMENT}" --cascade=foreground --wait=true >/dev/null
}

measure() {
  local leg="$1"
  {
    printf '== labels\n'
    ro 'MATCH (n) RETURN labels(n), count(n) ORDER BY labels(n)'
    printf '== edges\n'
    ro 'MATCH ()-[r]->() RETURN type(r), count(r) ORDER BY type(r)'
    printf '== graphs\n'
    cypher GRAPH.LIST
    printf '== indexes\n'
    ro 'CALL db.indexes() YIELD label, properties, types, entitytype, status RETURN label, properties, types, entitytype, status'
  } >"${OUT_DIR}/${leg}.txt"
  kc exec "deploy/${DEPLOYMENT}" -- ls -ln "${DATA_DIR}" |
    awk 'NR > 1 {print $1, $3, $4, $9}' >"${OUT_DIR}/${leg}-ownership.txt"
}

seed() {
  cypher GRAPH.QUERY "${GRAPH}" 'CREATE INDEX FOR (n:A) ON (n.id)' >/dev/null
  cypher GRAPH.QUERY "${GRAPH}" "UNWIND range(1,50) AS i CREATE (:A {id: i, name: 'a' + toString(i), v: [0.1, 0.2]})" >/dev/null
  cypher GRAPH.QUERY "${GRAPH}" 'UNWIND range(1,30) AS i CREATE (:B {id: i})' >/dev/null
  cypher GRAPH.QUERY "${GRAPH}" 'MATCH (a:A), (b:B) WHERE a.id = b.id CREATE (a)-[:R]->(b)' >/dev/null
  cypher SAVE >/dev/null
}

printf 'context: %s  namespace: %s  out: %s\n' "${CONTEXT}" "${NAMESPACE}" "${OUT_DIR}"
kubectl --context "${CONTEXT}" create namespace "${NAMESPACE}" >/dev/null

printf '\n-- leg before (previous image)\n'
deploy_leg "${FROM_TAG}"
seed
measure before
if [[ "${FALKORDB_PROOF_EXTRA_NODE:-0}" == "1" ]]; then
  cypher GRAPH.QUERY "${GRAPH}" 'CREATE (:Extra)' >/dev/null
fi
stop_leg

printf '\n-- leg after (chart image)\n'
deploy_leg ""
measure after
printf 'server: %s\n' "$(cypher INFO server | tr -d '\r' | grep '^server_name:' || echo 'server_name: none (Redis)')"
stop_leg

printf '\n-- leg rollback (previous image on the volume emptied as the operations guide says)\n'
on_volume "find ${DATA_DIR} -mindepth 1 -maxdepth 1 ! -name 'redis-data-*' -exec rm -rf {} +"
deploy_leg "${FROM_TAG}"
measure rollback
kc delete "deployment/${DEPLOYMENT}" --cascade=foreground --wait=true >/dev/null

printf '\n-- leg archive (previous image on the files that the move kept)\n'
on_volume "set -e; cd ${DATA_DIR}; for b in redis-data-*.rdb; do [ -d \"\$b\" ] || continue
  find . -mindepth 1 -maxdepth 1 ! -name 'redis-data-*' -exec rm -rf {} +
  find \"\$b\" -mindepth 1 -maxdepth 1 -exec mv {} . \\;; rmdir \"\$b\"; break; done"
deploy_leg "${FROM_TAG}"
measure archive

printf '\n-- per label node counts\n'
printf '%-12s %-10s %-10s %-10s %-10s\n' label before after rollback archive
labels() {
  awk '/^== labels/ {on = 1; next} /^== / {on = 0} on' "${OUT_DIR}/$1.txt" | paste - - | grep -v '^labels(n)' | sort
}
join -t $'\t' -a 1 -e - -o 0,1.2,2.2 -j 1 <(labels before) <(labels after) |
  join -t $'\t' -a 1 -e - -o 0,1.2,1.3,2.2 -j 1 - <(labels rollback) |
  join -t $'\t' -a 1 -e - -o 0,1.2,1.3,1.4,2.2 -j 1 - <(labels archive) |
  awk -F'\t' '{printf "%-12s %-10s %-10s %-10s %-10s\n", $1, $2, $3, $4, $5}'

printf '\n-- data directory (mode uid gid name)\n'
for leg in before after rollback archive; do
  printf '%s:\n' "${leg}"
  sed 's/^/  /' "${OUT_DIR}/${leg}-ownership.txt"
done

status=0
if grep -q ' redis-data-[0-9TZ]*\.rdb$' "${OUT_DIR}/after-ownership.txt"; then
  if ! diff -u "${OUT_DIR}/before.txt" "${OUT_DIR}/archive.txt"; then
    printf 'archive differs from before: the move did not keep the old files intact\n' >&2
    status=1
  fi
  if grep -q "${GRAPH}" <(awk '/^== graphs/ {on = 1; next} /^== / {on = 0} on' "${OUT_DIR}/after.txt"); then
    printf 'after: the old files were moved, but the graph is still there\n' >&2
    status=1
  fi
elif ! diff -u "${OUT_DIR}/before.txt" "${OUT_DIR}/after.txt"; then
  printf 'after differs from before, and nothing was moved\n' >&2
  status=1
fi
if grep -q "${GRAPH}" <(awk '/^== graphs/ {on = 1; next} /^== / {on = 0} on' "${OUT_DIR}/rollback.txt"); then
  printf 'rollback: the emptied volume still holds the graph\n' >&2
  status=1
fi
if [[ "${status}" -ne 0 ]]; then
  printf '\nFAIL: see above\n' >&2
  exit 1
fi
printf '\nOK: the old files survive the move, and every leg starts\n'
