#!/bin/sh
# Upgrades a Postgres data directory to the major version of the server image (issue #453).
# Runs as two init containers of both Postgres Deployments, before the server starts:
#
#   dump     in the OLD image: dumps the old data directory to a work directory on the same volume
#   restore  in the NEW image: restores the dump into a new data directory, compares it with the
#            old one, and only then swaps the two
#
# Both phases do nothing when the volume is empty or already has the new version. Until the swap,
# which is two renames, PGDATA is the old directory with its data, so a failure at any earlier
# point leaves a volume that the old image still opens. After the swap the old directory stays as
# `<PGDATA>-<old version>-<UTC time>`; nothing here ever deletes it.
#
# No password is needed or passed in. Server and client errors are filtered before they are
# printed, because their detail lines can contain statements and row values.
set -eu

: "${PGDATA:?PGDATA is required}"
: "${POSTGRES_USER:?POSTGRES_USER is required}"
: "${PG_MAJOR:?PG_MAJOR is set by the postgres image}"

VOLUME="$(dirname "$PGDATA")"
WORK="${VOLUME}/postgres-major-upgrade"
NEW_DATA="${WORK}/data"
# Longer than the default termination grace period (30 s) of a pod that is still shutting down.
OLD_SERVER_STOP_SECONDS=60
SERVER_START_SECONDS=3600
phase="${1:-}"
running_data=""
socket_dir=""

log() {
  printf 'postgres-major-upgrade: %s: %s\n' "$phase" "$1"
}

fail() {
  log "FAILED: $1" >&2
  exit 1
}

as_postgres() {
  if [ "$(id -u)" != 0 ]; then
    "$@"
  elif command -v gosu >/dev/null 2>&1; then
    gosu postgres "$@"
  else
    su-exec postgres "$@"
  fi
}

own_by_postgres() {
  [ "$(id -u)" != 0 ] || chown postgres "$@"
}

# Prints only the message lines of the logs, never DETAIL, CONTEXT, STATEMENT or "Command was".
print_errors() {
  for file in "${WORK}/client.log" "${WORK}/server.log"; do
    [ -f "$file" ] || continue
    grep -aE '(error|ERROR|FATAL|PANIC):' "$file" | tail -n 5 >&2 || true
  done
}

cleanup() {
  status=$?
  trap - EXIT
  if [ -n "$running_data" ]; then
    as_postgres pg_ctl -D "$running_data" -m fast -w stop >/dev/null 2>&1 || true
  fi
  [ -z "$socket_dir" ] || rm -rf "$socket_dir"
  if [ "$status" != 0 ]; then
    print_errors
    log "stopped with exit code ${status}" >&2
  fi
  exit "$status"
}
trap cleanup EXIT
trap 'exit 143' TERM INT

# quiet <command...>: runs a client as postgres with its errors in a file instead of the pod log.
quiet() {
  as_postgres "$@" 2>>"${WORK}/client.log"
}

data_version() {
  [ -s "${PGDATA}/PG_VERSION" ] || return 0
  cat "${PGDATA}/PG_VERSION"
}

# start_server <data directory> <extra options>: reachable only over a private unix socket, with
# its own pg_hba file, so the result does not depend on the one in the data directory.
start_server() {
  socket_dir="$(mktemp -d)"
  printf 'local all all trust\n' >"${WORK}/pg_hba.conf"
  own_by_postgres "$socket_dir" "${WORK}/pg_hba.conf"
  running_data="$1"
  as_postgres pg_ctl -D "$1" -w -t "$SERVER_START_SECONDS" -l "${WORK}/server.log" \
    -o "-c listen_addresses='' -c unix_socket_directories=${socket_dir}" \
    -o "-c hba_file=${WORK}/pg_hba.conf -c log_min_error_statement=panic -c autovacuum=off $2" \
    start >/dev/null || fail "the Postgres ${PG_MAJOR} server did not start"
  export PGHOST="$socket_dir" PGUSER="$POSTGRES_USER"
}

stop_server() {
  as_postgres pg_ctl -D "$running_data" -m fast -w -t "$SERVER_START_SECONDS" stop >/dev/null
  running_data=""
  rm -rf "$socket_dir"
  socket_dir=""
}

# fingerprint <database list>: roles, databases, the row count of every table and the result of
# the audit chain check. The chain result is compared, not required to be intact, so that a chain
# that was already broken does not block the upgrade.
fingerprint() {
  quiet psql -XqAt -v ON_ERROR_STOP=1 -d postgres <<'SQL'
SELECT 'role', rolname, rolsuper, rolinherit, rolcreaterole, rolcreatedb, rolcanlogin
  FROM pg_roles WHERE rolname !~ '^pg_' ORDER BY rolname COLLATE "C";
SELECT 'member', r.rolname, m.rolname
  FROM pg_auth_members a JOIN pg_roles r ON r.oid = a.roleid JOIN pg_roles m ON m.oid = a.member
  WHERE m.rolname !~ '^pg_' ORDER BY r.rolname COLLATE "C", m.rolname COLLATE "C";
SELECT 'database', datname, pg_get_userbyid(datdba), pg_encoding_to_char(encoding)
  FROM pg_database WHERE NOT datistemplate ORDER BY datname COLLATE "C";
SQL
  while IFS= read -r database; do
    printf 'tables of %s\n' "$database"
    quiet psql -XqAt -v ON_ERROR_STOP=1 -d "$database" <<'SQL'
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT format('SELECT %L, %L, count(*) FROM ONLY %I.%I',
              n.nspname || '.' || c.relname, pg_get_userbyid(c.relowner), n.nspname, c.relname)
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE c.relkind = 'r' AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema'
  ORDER BY n.nspname COLLATE "C", c.relname COLLATE "C"
\gexec
SELECT 'SELECT ''audit chain'', v::text FROM audit_log.verify_chain() v'
  WHERE to_regprocedure('audit_log.verify_chain()') IS NOT NULL
\gexec
COMMIT;
SQL
  done <"$1"
}

# A second server on the same directory would corrupt it. The Deployment stops the old pod first,
# but that pod can still be shutting down, so wait for its lock file. One that stays was left by a
# crash: inside a container the server ignores it for the same reason (its own PID is the same).
wait_for_old_server() {
  waited=0
  while [ -e "${PGDATA}/postmaster.pid" ]; do
    if [ "$waited" -ge "$OLD_SERVER_STOP_SECONDS" ]; then
      log "removing the lock file that an earlier crash left"
      rm -f "${PGDATA}/postmaster.pid"
      return 0
    fi
    [ "$waited" != 0 ] || log "waiting for the old server to stop"
    sleep 2
    waited=$((waited + 2))
  done
}

# The dump and the new directory need room beside the old one.
check_free_space() {
  # shellcheck disable=SC2046 # the output is split into fields on purpose
  set -- $(du -sk "$PGDATA")
  needed_mb=$(($1 * 2 / 1024 + 256))
  # shellcheck disable=SC2046 # the output is split into fields on purpose
  set -- $(df -Pk "$VOLUME" | tail -n 1)
  free_mb=$(($4 / 1024))
  [ "$free_mb" -ge "$needed_mb" ] ||
    fail "the volume has ${free_mb} MB free and the upgrade needs ${needed_mb} MB. The data is unchanged."
}

run_dump() {
  version="$(data_version)"
  if [ "$version" != "$PG_MAJOR" ]; then
    log "no Postgres ${PG_MAJOR} data, nothing to dump"
    return 0
  fi
  log "found Postgres ${version} data"
  wait_for_old_server
  rm -rf "$WORK"
  check_free_space
  mkdir -m 700 "$WORK"
  own_by_postgres "$WORK"

  start_server "$PGDATA" "-c default_transaction_read_only=on"
  quiet psql -XqAt -v ON_ERROR_STOP=1 -d postgres >"${WORK}/databases" -c \
    'SELECT datname FROM pg_database WHERE NOT datistemplate AND datallowconn ORDER BY datname COLLATE "C"'
  fingerprint "${WORK}/databases" >"${WORK}/fingerprint.old"
  quiet pg_dumpall --globals-only >"${WORK}/globals.sql"
  index=0
  while IFS= read -r database; do
    index=$((index + 1))
    log "dumping database ${database}"
    quiet pg_dump -Fc --create -d "$database" >"${WORK}/${index}.dump" </dev/null
  done <"${WORK}/databases"
  stop_server
  sync
  touch "${WORK}/dump.complete"
  log "dump complete"
}

# finish_swap: also completes a swap that was interrupted between its two renames.
finish_swap() {
  mv "$NEW_DATA" "$PGDATA"
  sync
  rm -rf "$WORK"
}

restore_databases() {
  # The bootstrap role exists already. Its attributes and password follow in an ALTER ROLE.
  grep -vxF -e "CREATE ROLE ${POSTGRES_USER};" -e "CREATE ROLE \"${POSTGRES_USER}\";" \
    "${WORK}/globals.sql" |
    quiet psql -Xq -v ON_ERROR_STOP=1 -v VERBOSITY=terse -d postgres >/dev/null
  index=0
  while IFS= read -r database; do
    index=$((index + 1))
    log "restoring database ${database}"
    if [ "$database" = postgres ]; then
      quiet pg_restore --exit-on-error -d postgres <"${WORK}/${index}.dump"
    else
      quiet pg_restore --exit-on-error --create -d postgres <"${WORK}/${index}.dump"
    fi
  done <"${WORK}/databases"
}

keep_access_rules() {
  for file in pg_hba.conf pg_ident.conf; do
    [ ! -f "${PGDATA}/${file}" ] || cp -p "${PGDATA}/${file}" "${NEW_DATA}/${file}"
  done
  if grep -qvE '^[[:space:]]*(#|$)' "${PGDATA}/postgresql.auto.conf" 2>/dev/null; then
    log "NOTE: settings made with ALTER SYSTEM are not carried over; they are in postgresql.auto.conf of the old directory"
  fi
}

run_restore() {
  version="$(data_version)"
  if [ -z "$version" ]; then
    if [ -e "${WORK}/restore.complete" ] && [ ! -e "$PGDATA" ]; then
      finish_swap
      log "finished an interrupted upgrade"
    else
      log "no data, nothing to upgrade"
    fi
    return 0
  fi
  if [ "$version" = "$PG_MAJOR" ]; then
    rm -rf "$WORK"
    log "the data is already Postgres ${version}, nothing to upgrade"
    return 0
  fi
  [ -e "${WORK}/dump.complete" ] ||
    fail "the data is Postgres ${version}, and the majorUpgrade image cannot upgrade that version to ${PG_MAJOR}"

  # A leftover of an earlier attempt that failed in this phase.
  rm -rf "$NEW_DATA" "${WORK}/restore.complete"
  mkdir -m 700 "$NEW_DATA"
  own_by_postgres "$NEW_DATA"
  log "upgrading Postgres ${version} data to ${PG_MAJOR}"
  quiet initdb -D "$NEW_DATA" -U "$POSTGRES_USER" --auth-local=trust --auth-host=scram-sha-256 \
    >/dev/null
  start_server "$NEW_DATA" "-c synchronous_commit=off -c max_wal_size=256MB"
  restore_databases
  fingerprint "${WORK}/databases" >"${WORK}/fingerprint.new"
  cmp -s "${WORK}/fingerprint.old" "${WORK}/fingerprint.new" ||
    fail "roles, databases, row counts or the audit chain differ from the old data; see fingerprint.old and fingerprint.new in ${WORK}"
  log "the new data matches the old data"
  quiet vacuumdb --all --analyze-only --quiet
  stop_server
  keep_access_rules
  sync
  touch "${WORK}/restore.complete"

  kept="${PGDATA}-${version}-$(date -u +%Y%m%dT%H%M%SZ)"
  mv "$PGDATA" "$kept"
  finish_swap
  log "upgrade complete, the old data is kept in ${kept}"
}

case "$phase" in
  dump) run_dump ;;
  restore) run_restore ;;
  *) fail "usage: postgres-major-upgrade.sh dump|restore" ;;
esac
