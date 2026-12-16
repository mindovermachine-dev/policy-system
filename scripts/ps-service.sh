#!/usr/bin/env bash
# Starts and stops PS Service (uv run python -m ps_service) as a background
# process. Requires FalkorDB already running (the dev container starts it) and, for
# real ingestion runs, .env configured (LLM Interface + Company Merge) —
# this script only manages the PS Service process itself.
#
# Usage:
#   scripts/ps-service.sh start   # start in the background, wait for /livez
#   scripts/ps-service.sh stop    # SIGTERM, wait for graceful shutdown
#   scripts/ps-service.sh status  # report running/not-running + /livez, /readyz
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

HOST="${PS_SERVICE_HOST:-127.0.0.1}"
PORT="${PS_SERVICE_PORT:-8000}"
PID_FILE="${REPO_ROOT}/logs/ps-service.pid"
STDOUT_LOG="${REPO_ROOT}/logs/ps-service-stdout.log"
STARTUP_TIMEOUT_SECONDS="${PS_SERVICE_STARTUP_TIMEOUT_SECONDS:-30}"
SHUTDOWN_TIMEOUT_SECONDS="${PS_SERVICE_SHUTDOWN_TIMEOUT_SECONDS:-15}"

pid_is_alive() {
  # True if $1 names a process that is running and not a zombie. A zombie
  # (state Z, e.g. an exited `uv run` wrapper its parent never reaped) still
  # answers `kill -0` successfully even though it is doing no work and holds
  # no port -- treating that as "alive" made `stop` report a false "did not
  # exit" and the next `start` refuse with a false "already running".
  local pid="${1:-}"
  [[ -n "${pid}" ]] || return 1
  kill -0 "${pid}" 2>/dev/null || return 1
  local state
  state="$(ps -o stat= -p "${pid}" 2>/dev/null | tr -d ' ')"
  [[ -n "${state}" && "${state}" != Z* ]]
}

running_pid() {
  # Prints the PID if $PID_FILE names a live process, otherwise nothing.
  if [[ -f "${PID_FILE}" ]]; then
    local pid
    pid="$(cat "${PID_FILE}")"
    if pid_is_alive "${pid}"; then
      echo "${pid}"
      return
    fi
  fi
}

cmd_start() {
  local existing_pid
  existing_pid="$(running_pid)"
  if [[ -n "${existing_pid}" ]]; then
    echo "PS Service already running (pid ${existing_pid})."
    exit 0
  fi

  mkdir -p "${REPO_ROOT}/logs"

  if [[ -f "${REPO_ROOT}/.env" ]]; then
    set -a
    # shellcheck disable=SC1091
    source "${REPO_ROOT}/.env"
    set +a
  fi

  echo "Starting PS Service (uv run python -m ps_service) on ${HOST}:${PORT}..."
  (
    cd "${REPO_ROOT}"
    nohup uv run python -m ps_service >"${STDOUT_LOG}" 2>&1 &
    echo $! >"${PID_FILE}"
  )

  local waited=0
  until curl -sf -m 2 "http://${HOST}:${PORT}/livez" >/dev/null 2>&1; do
    if ! pid_is_alive "$(cat "${PID_FILE}")"; then
      echo "PS Service exited during startup — see ${STDOUT_LOG}" >&2
      rm -f "${PID_FILE}"
      exit 1
    fi
    if (( waited >= STARTUP_TIMEOUT_SECONDS )); then
      echo "PS Service did not become healthy within ${STARTUP_TIMEOUT_SECONDS}s — see ${STDOUT_LOG}" >&2
      exit 1
    fi
    sleep 1
    waited=$((waited + 1))
  done

  echo "PS Service is alive (pid $(cat "${PID_FILE}"))."
  local ready_status
  ready_status="$(curl -sf -m 2 "http://${HOST}:${PORT}/readyz" 2>/dev/null | grep -o '"status":"[^"]*"' || echo 'unreachable')"
  echo "Readiness: ${ready_status} (check ${STDOUT_LOG} or logs/ps-service.jsonl if not ready)"
}

cmd_stop() {
  local pid
  pid="$(running_pid)"
  if [[ -z "${pid}" ]]; then
    echo "PS Service is not running."
    rm -f "${PID_FILE}"
    exit 0
  fi

  echo "Stopping PS Service (pid ${pid})..."
  kill -TERM "${pid}"

  local waited=0
  while pid_is_alive "${pid}"; do
    if (( waited >= SHUTDOWN_TIMEOUT_SECONDS )); then
      echo "PS Service did not exit within ${SHUTDOWN_TIMEOUT_SECONDS}s after SIGTERM — leaving it running. Investigate before sending SIGKILL yourself." >&2
      exit 1
    fi
    sleep 1
    waited=$((waited + 1))
  done

  rm -f "${PID_FILE}"
  echo "PS Service stopped."
}

cmd_status() {
  local pid
  pid="$(running_pid)"
  if [[ -z "${pid}" ]]; then
    echo "PS Service is not running."
    exit 1
  fi
  echo "PS Service is running (pid ${pid})."
  curl -sf -m 2 "http://${HOST}:${PORT}/livez" >/dev/null 2>&1 \
    && echo "/livez: alive" \
    || echo "/livez: unreachable"
  local ready_status
  ready_status="$(curl -sf -m 2 "http://${HOST}:${PORT}/readyz" 2>/dev/null | grep -o '"status":"[^"]*"' || echo 'unreachable')"
  echo "/readyz: ${ready_status}"
}

case "${1:-}" in
  start) cmd_start ;;
  stop) cmd_stop ;;
  status) cmd_status ;;
  *)
    echo "Usage: $(basename "${BASH_SOURCE[0]}") {start|stop|status}" >&2
    exit 2
    ;;
esac
