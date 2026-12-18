#!/usr/bin/env bash
# Installs the chart behind a Gateway on a kind cluster and checks the result. The cluster comes
# from deploy/kind-gateway/cluster.yaml, created by the workflow.
#
#   scripts/ci/kind-gateway-install.sh gateway          install Envoy Gateway, the CA and the Gateway
#   scripts/ci/kind-gateway-install.sh chart            install the chart and wait for PS Service
#   scripts/ci/kind-gateway-install.sh verify           fetch OIDC discovery through the Gateway
#   scripts/ci/kind-gateway-install.sh diagnose         resolve and fetch the issuer's discovery URL from inside the cluster
#   scripts/ci/kind-gateway-install.sh assert-manifest FILE
#                                                       fail if the manifest has hostAliases or a NodePort Service
#
# `chart` runs the same assertion on the manifest of the installed release.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
KIND_DIR="$REPO_ROOT/deploy/kind-gateway"
CHART_DIR="$REPO_ROOT/charts/policy-system"
# shellcheck source=../lib/local-tls.sh
source "$REPO_ROOT/scripts/lib/local-tls.sh"

readonly ENVOY_GATEWAY_VERSION="v1.5.0"
readonly HOST="ps.gateway.test"
readonly RELEASE="policy-system"
readonly NAMESPACE="policy-system"
readonly DISCOVERY_URL="https://${HOST}/auth/application/o/ps-cli/.well-known/openid-configuration"
# Credential placeholders for the render and the install: no real service is called.
readonly LLM_PLACEHOLDER_KEY="dummy-not-a-credential"

# chart_args: the helm arguments shared by the render and the install.
chart_args() {
  printf '%s\n' "$CHART_DIR" \
    --namespace "$NAMESPACE" \
    --values "$CHART_DIR/values-eval.yaml" \
    --values "$KIND_DIR/values.yaml" \
    --set "llm.azure.apiKey=$LLM_PLACEHOLDER_KEY"
}

# make_gateway_tls DIR: the CA and the certificate of the host in DIR (ca.pem, leaf.pem, leaf.key),
# made by the library the evaluator uses. Both carry the extensions strict verification requires.
make_gateway_tls() {
  PS_EVAL_STATE_DIR="$1"
  PS_EVAL_LEAF_VALID_DAYS=1
  ensure_local_leaf "$HOST"
}

# assert_manifest FILE: no hostAliases and no NodePort Service anywhere in the manifest.
assert_manifest() {
  local file="$1" status=0
  if grep -q 'hostAliases:' "$file"; then
    echo "kind-gateway-install: the release has hostAliases" >&2
    status=1
  fi
  if grep -Eq '^[[:space:]]*type:[[:space:]]*"?NodePort"?[[:space:]]*$' "$file"; then
    echo "kind-gateway-install: the release has a NodePort Service" >&2
    status=1
  fi
  return "$status"
}

# coredns_hosts IP: the Corefile block that answers the host with the proxy Service address. A
# hosts entry answers with the queried name as the owner of the record, which every resolver accepts.
coredns_hosts() {
  printf 'hosts {\n        %s %s\n        fallthrough\n    }' "$1" "$HOST"
}

# diagnose_ps_service: the same lookup and fetch from inside the PS Service container, with its own
# resolver, trust bundle and environment.
diagnose_ps_service() {
  kubectl -n "$NAMESPACE" exec "deploy/${RELEASE}-ps-service" -c ps-service -i -- python - "$HOST" "$DISCOVERY_URL" <<'PY' || true
import os, socket, sys, urllib.request

host, url = sys.argv[1], sys.argv[2]
bundle = os.environ.get("SSL_CERT_FILE", "")
print("SSL_CERT_FILE =", bundle)
try:
    print("getaddrinfo:", sorted({a[4][0] for a in socket.getaddrinfo(host, 443)}))
except Exception as error:
    print("getaddrinfo failed:", repr(error))
try:
    with open(bundle, encoding="utf-8") as handle:
        print("bundle certificates:", handle.read().count("BEGIN CERTIFICATE"))
except Exception as error:
    print("bundle unreadable:", repr(error))
try:
    with urllib.request.urlopen(url, timeout=20) as response:
        print("urlopen:", response.status)
except Exception as error:
    print("urlopen failed:", repr(error), "reason:", repr(getattr(error, "reason", None)))
PY
  kubectl -n "$NAMESPACE" exec "deploy/${RELEASE}-ps-service" -c ps-service -- \
    grep -c "Policy System local CA" /ps-trust/bundle.crt || true
}

# diagnose: from a pod in the release namespace, resolve the host and fetch the discovery URL with
# the run's CA, so a failure shows whether DNS, TCP or TLS broke.
diagnose() {
  diagnose_ps_service
  kubectl -n "$NAMESPACE" delete pod gateway-diagnose --ignore-not-found
  kubectl -n "$NAMESPACE" apply -f - <<YAML
apiVersion: v1
kind: Pod
metadata:
  name: gateway-diagnose
spec:
  restartPolicy: Never
  containers:
    - name: curl
      image: curlimages/curl:8.11.1
      command: ["sh", "-c", "getent hosts $HOST; curl -sS -v --cacert /ca/ca.crt $DISCOVERY_URL"]
      volumeMounts:
        - name: ca
          mountPath: /ca
  volumes:
    - name: ca
      secret:
        secretName: gateway-ca
YAML
  kubectl -n "$NAMESPACE" wait --for=jsonpath='{.status.phase}'=Succeeded pod/gateway-diagnose --timeout=120s || true
  kubectl -n "$NAMESPACE" logs gateway-diagnose || true
  kubectl -n "$NAMESPACE" delete pod gateway-diagnose --ignore-not-found || true
}

install_gateway() {
  helm upgrade --install eg oci://docker.io/envoyproxy/gateway-helm \
    --version "$ENVOY_GATEWAY_VERSION" --namespace envoy-gateway-system --create-namespace --wait
  kubectl wait --namespace envoy-gateway-system --for=condition=Available deployment/envoy-gateway --timeout=300s

  local work
  work="$(mktemp -d)"
  make_gateway_tls "$work"

  kubectl create namespace gateway-system --dry-run=client -o yaml | kubectl apply -f -
  kubectl create namespace "$NAMESPACE" --dry-run=client -o yaml | kubectl apply -f -
  kubectl -n gateway-system create secret tls gateway-tls --cert="$work/leaf.pem" --key="$work/leaf.key" \
    --dry-run=client -o yaml | kubectl apply -f -
  kubectl -n "$NAMESPACE" create secret generic gateway-ca --from-file=ca.crt="$work/ca.pem" \
    --dry-run=client -o yaml | kubectl apply -f -
  rm -rf "$work"

  kubectl apply -f "$KIND_DIR/gateway.yaml"
  kubectl -n gateway-system wait --for=condition=Programmed gateway/public-gateway --timeout=300s

  # Pods reach the host through the Gateway too: CoreDNS answers the host with the proxy Service.
  local proxy_ip
  proxy_ip="$(kubectl -n envoy-gateway-system get service \
    -l gateway.envoyproxy.io/owning-gateway-name=public-gateway,gateway.envoyproxy.io/owning-gateway-namespace=gateway-system \
    -o jsonpath='{.items[0].spec.clusterIP}')"
  local corefile
  corefile="$(kubectl -n kube-system get configmap coredns -o jsonpath='{.data.Corefile}')"
  if [[ "$corefile" != *"$HOST"* ]]; then
    local opening=".:53 {"
    local hosts
    hosts="$(coredns_hosts "$proxy_ip")"
    corefile="${corefile/"$opening"/"$opening"$'\n'"    $hosts"}"
    kubectl -n kube-system create configmap coredns --from-literal=Corefile="$corefile" \
      --dry-run=client -o yaml | kubectl apply -f -
    kubectl -n kube-system rollout restart deployment/coredns
    kubectl -n kube-system rollout status deployment/coredns --timeout=120s
  fi
}

install_chart() {
  local manifest
  manifest="$(mktemp)"
  mapfile -t args < <(chart_args)
  helm dependency build "$CHART_DIR"
  helm upgrade --install "$RELEASE" "${args[@]}" --wait --wait-for-jobs --timeout 20m
  kubectl -n "$NAMESPACE" rollout status "deployment/${RELEASE}-ps-service" --timeout=600s
  helm get manifest "$RELEASE" --namespace "$NAMESPACE" >"$manifest"
  assert_manifest "$manifest"
  rm -f "$manifest"
}

verify() {
  local body
  body="$(curl --fail --silent --show-error --retry 30 --retry-delay 10 --retry-all-errors \
    --cacert <(kubectl -n "$NAMESPACE" get secret gateway-ca -o jsonpath='{.data.ca\.crt}' | base64 -d) \
    --resolve "${HOST}:443:127.0.0.1" "$DISCOVERY_URL")"
  if ! jq -e --arg issuer "https://${HOST}/auth/application/o/ps-cli/" '.issuer == $issuer' <<<"$body" >/dev/null; then
    echo "kind-gateway-install: the discovery document names another issuer" >&2
    return 1
  fi
  echo "kind-gateway-install: OIDC discovery answered through the Gateway"
}

main() {
  case "${1:-}" in
    gateway) install_gateway ;;
    chart) install_chart ;;
    verify) verify ;;
    diagnose) diagnose ;;
    gateway-tls) make_gateway_tls "${2:?usage: gateway-tls DIR}" ;;
    coredns-hosts) coredns_hosts "${2:?usage: coredns-hosts IP}" ;;
    assert-manifest) assert_manifest "${2:?usage: assert-manifest FILE}" ;;
    chart-args) chart_args ;;
    *)
      echo "usage: $0 gateway|chart|verify|diagnose|assert-manifest FILE" >&2
      return 2
      ;;
  esac
}

main "$@"
