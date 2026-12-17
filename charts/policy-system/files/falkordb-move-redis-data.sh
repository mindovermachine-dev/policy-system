#!/bin/sh
# Moves save files that Redis 7.4 or later wrote out of the way of Valkey (issue #454).
#
# The FalkorDB image from 6.2 on runs Valkey, which refuses to load such files, so the server
# would never start on a volume that a Redis-based image wrote (v4.22.1 up to 6.0.3). Runs in the
# FalkorDB container before the image's own entrypoint, on every start, so a file that the old
# server saves while it shuts down is also caught when the container restarts.
#
# The check is the one the image's run.sh makes before it starts Valkey: a regular file at the top
# of the data directory, or a `*.base.rdb` one level down (the base of an append-only file), whose
# header is `REDIS0` and a version of 12 or higher. When it finds one, every top-level entry of the
# data directory moves into `redis-data-<UTC time>.rdb/` on the same volume. Valkey then starts
# empty, and PS Service rebuilds the graphs from the mutation log in PS Postgres.
#
# Nothing is ever deleted. The `.rdb` suffix of the directory keeps run.sh handing the data
# directory to its unprivileged user, which it does only when every entry matches `*.rdb`,
# `nodes*.conf` or `appendonlydir`. Valkey's check does not look inside the directory.
set -eu

DATA="${FALKORDB_DATA_PATH:-/var/lib/falkordb/data}"

log() {
  printf 'falkordb-move-redis-data: %s\n' "$1"
}

# Prints each argument that is a save file of Redis 7.4 or later. `1NNN - 1000` keeps a leading
# zero from being read as octal.
# shellcheck disable=SC2016
CHECK='
for f; do
    m=$(head -c 9 "$f" 2>/dev/null) || continue
    case "$m" in
        REDIS0[0-9][0-9][0-9])
            v=$(( 1${m#REDIS0} - 1000 ))
            [ "$v" -ge 12 ] && printf "%s (Redis RDB version %s)\n" "$f" "$v"
            ;;
    esac
done
exit 0'

# Only a Valkey image needs the move. `FALKORDB_SERVER` is the variable the image sets and run.sh
# reads, with the same default: an image that does not set it (v4.22.1 to 6.0.3) runs Redis, which
# loads these files, so a release pinned to such a tag keeps its data in place.
if [ "${FALKORDB_SERVER:-redis}" != "valkey" ]; then
  log "nothing to move: this image runs ${FALKORDB_SERVER:-redis}, which loads these files"
  exit 0
fi

if [ ! -d "$DATA" ]; then
  log "nothing to move: ${DATA} does not exist"
  exit 0
fi

found=$(
  find -L "$DATA" -mindepth 1 -maxdepth 1 -type f -exec sh -c "$CHECK" sh {} + 2>/dev/null
  find -L "$DATA" -mindepth 2 -maxdepth 2 -type f -name '*.base.rdb' \
    ! -path "${DATA}/redis-data-*.rdb/*" -exec sh -c "$CHECK" sh {} + 2>/dev/null
)

if [ -z "$found" ]; then
  log "nothing to move"
  exit 0
fi

backup="${DATA}/redis-data-$(date -u +%Y%m%dT%H%M%SZ).rdb"
while [ -e "$backup" ]; do
  sleep 1
  backup="${DATA}/redis-data-$(date -u +%Y%m%dT%H%M%SZ).rdb"
done

log "Valkey cannot load these files, which Redis wrote:"
printf '%s\n' "$found" | sed 's/^/  /'
mkdir "$backup"
find "$DATA" -mindepth 1 -maxdepth 1 ! -path "$backup" ! -name 'redis-data-*.rdb' \
  -exec mv {} "$backup"/ \;
log "moved every entry of ${DATA} to ${backup}"
log "FalkorDB starts empty; PS Service rebuilds the graphs from the mutation log"
