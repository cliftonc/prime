#!/bin/sh
# A throwaway Postgres for tests. 127.0.0.1 only, and anyone may log in as any
# user, except that prime_scram and prime_clear need a password if created.
#
#   dev-db.sh start <port> <dir>   create a cluster in <dir> and start it
#   dev-db.sh stop <dir>           stop it and delete <dir>
#
# <dir> must not exist yet. stop only acts on a folder that start made.
set -eu
usage() { sed -n '2,9p' "$0" >&2; exit 2; }
[ $# -ge 1 ] || usage
find_tool() {
  if [ -n "${PG_BIN:-}" ]; then echo "$PG_BIN/$1"; else command -v "$1"; fi
}
case "$1" in
start)
  [ $# -eq 3 ] || usage
  port=$2 dir=$3
  case "$port" in *[!0-9]*|'') echo "dev-db: port must be a number" >&2; exit 2;; esac
  if [ "$port" -eq 5432 ]; then echo "dev-db: refusing port 5432" >&2; exit 2; fi
  if [ -e "$dir" ]; then echo "dev-db: $dir already exists" >&2; exit 2; fi
  mkdir -p "$dir"
  touch "$dir/.prime-dev-db"
  LC_ALL=C "$(find_tool initdb)" -D "$dir/data" -U prime --auth=trust \
    --encoding=UTF8 --locale=C >"$dir/initdb.log" 2>&1 || { cat "$dir/initdb.log" >&2; exit 1; }
  cat >>"$dir/data/postgresql.conf" <<CONF
listen_addresses = '127.0.0.1'
unix_socket_directories = ''
port = $port
fsync = off
CONF
  hba=$dir/data/pg_hba.conf
  mv "$hba" "$hba.was"
  { echo "host all prime_scram 127.0.0.1/32 scram-sha-256"
    echo "host all prime_clear 127.0.0.1/32 password"
    cat "$hba.was"; } >"$hba"
  LC_ALL=C "$(find_tool pg_ctl)" -D "$dir/data" -l "$dir/server.log" -w start >/dev/null \
    || { cat "$dir/server.log" >&2; exit 1; }
  "$(find_tool createdb)" -h 127.0.0.1 -p "$port" -U prime prime
  echo "dev-db: running on 127.0.0.1:$port, user prime, database prime"
  ;;
stop)
  [ $# -eq 2 ] || usage
  dir=$2
  if [ ! -f "$dir/.prime-dev-db" ]; then echo "dev-db: $dir was not made by this script" >&2; exit 2; fi
  if [ -f "$dir/data/postmaster.pid" ]; then
    "$(find_tool pg_ctl)" -D "$dir/data" -m immediate -w stop >/dev/null
  fi
  rm -rf "$dir"
  echo "dev-db: stopped"
  ;;
*) usage ;;
esac
