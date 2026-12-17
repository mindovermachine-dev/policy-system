#!/usr/bin/env bash
# Installs the clients the kind-based tests need inside the devcontainer: podman-remote (talks to
# the podman machine through the mounted socket, see docker-compose.yml), kind, kubectl and helm.
# Versions match CI (.github/workflows/backup-restore-e2e.yml); podman-remote should not be newer
# than the podman machine, so override PODMAN_VERSION when the machine is older.
# Every download is checked against its published SHA-256. Re-running replaces the binaries.
set -euo pipefail

PODMAN_VERSION="${PODMAN_VERSION:-v6.2.1}"
KIND_VERSION="v0.33.0"
KUBECTL_VERSION="v1.37.2"
HELM_VERSION="v4.3.1"
BIN_DIR="/usr/local/bin"

case "$(uname -m)" in
  x86_64) arch=amd64 ;;
  aarch64 | arm64) arch=arm64 ;;
  *)
    echo "install-cluster-tools: unsupported architecture $(uname -m)" >&2
    exit 1
    ;;
esac

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

# verify <file> <expected-sha256>
verify() {
  printf '%s  %s\n' "$2" "$1" | sha256sum --check --quiet
}

# podman-remote, installed as `podman` so kind's podman provider finds it.
podman_tgz="podman-remote-static-linux_${arch}.tar.gz"
podman_url="https://github.com/containers/podman/releases/download/${PODMAN_VERSION}"
curl -fsSL -o "$work/$podman_tgz" "$podman_url/$podman_tgz"
curl -fsSL -o "$work/podman.shasums" "$podman_url/shasums"
verify "$work/$podman_tgz" "$(awk -v f="$podman_tgz" '$2 == f { print $1 }' "$work/podman.shasums")"
tar -xzf "$work/$podman_tgz" -C "$work"
sudo install -m 0755 "$work/bin/podman-remote-static-linux_${arch}" "$BIN_DIR/podman"

kind_url="https://kind.sigs.k8s.io/dl/${KIND_VERSION}/kind-linux-${arch}"
curl -fsSL -o "$work/kind" "$kind_url"
verify "$work/kind" "$(curl -fsSL "$kind_url.sha256sum" | awk '{ print $1 }')"
sudo install -m 0755 "$work/kind" "$BIN_DIR/kind"

kubectl_url="https://dl.k8s.io/release/${KUBECTL_VERSION}/bin/linux/${arch}/kubectl"
curl -fsSL -o "$work/kubectl" "$kubectl_url"
verify "$work/kubectl" "$(curl -fsSL "$kubectl_url.sha256")"
sudo install -m 0755 "$work/kubectl" "$BIN_DIR/kubectl"

helm_tgz="helm-${HELM_VERSION}-linux-${arch}.tar.gz"
curl -fsSL -o "$work/$helm_tgz" "https://get.helm.sh/$helm_tgz"
verify "$work/$helm_tgz" "$(curl -fsSL "https://get.helm.sh/$helm_tgz.sha256sum" | awk '{ print $1 }')"
tar -xzf "$work/$helm_tgz" -C "$work"
sudo install -m 0755 "$work/linux-${arch}/helm" "$BIN_DIR/helm"

if ! podman info >/dev/null 2>&1; then
  cat >&2 <<'MSG'
install-cluster-tools: podman cannot reach the podman machine through /run/podman/podman.sock.
The devcontainer expects a rootful podman machine (podman machine set --rootful on the Mac,
then rebuild the container). kind, kubectl and helm are installed regardless.
MSG
fi
