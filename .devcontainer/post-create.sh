#!/usr/bin/env bash
# Devcontainer postCreateCommand.
# Prepares the Claude Code config volume, logs the GitHub CLI in, installs the
# gh-insitu extension and runs the project's post-create setup. Any failure
# stops the script with a non-zero exit.
set -euo pipefail

# Optional per-developer setup, kept outside the repo on the host home mount
# (/localhome). No-op for anyone who doesn't have the file.
if [ -x /localhome/.devcontainer-local/post-create.sh ]; then
  bash /localhome/.devcontainer-local/post-create.sh
fi

# Claude Code keeps its login and settings in CLAUDE_CONFIG_DIR, a named volume
# that survives rebuilds. A new volume is created root-owned; hand it to the user.
sudo chown "$(id -u):$(id -g)" "$CLAUDE_CONFIG_DIR"

# GitHub auth comes from one source: the github.com credential that the Dev
# Containers extension forwards from the host's git credential helper. gh stores
# it in its own config, so every session in the container sees it.
token="$(printf 'protocol=https\nhost=github.com\n\n' \
  | GIT_TERMINAL_PROMPT=0 git credential fill \
  | sed -n 's/^password=//p')" || true
if [ -z "$token" ]; then
  cat >&2 <<'MSG'

==============================================================================
 post-create: FAILED. No github.com credential was forwarded from the host.

 The devcontainer gets GitHub auth from your host's git credential helper.
 On the host, make git able to authenticate to GitHub, for example:
   gh auth login
   gh auth setup-git
 Then rebuild the container.
==============================================================================

MSG
  exit 1
fi
printf '%s\n' "$token" | gh auth login --hostname github.com --with-token
unset token
gh auth status

gh extension install --force devx-cafe/gh-insitu
gh insitu run post-create post-create-deps

# podman-remote, kind, kubectl and helm for the kind-based tests (podman machine socket).
bash .devcontainer/install-cluster-tools.sh
