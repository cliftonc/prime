#!/bin/sh
# primegen's output against a real Postgres: a throwaway server in a temp
# folder on 127.0.0.1:54341, stopped and deleted at the end. Takes a few seconds.
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
ULTRA=${ULTRA:-$HOME/.local/share/ultralang/latest/bin/ultra}
export ULTRA_LIB_PATH=${ULTRA_LIB_PATH:-$(dirname "$ULTRA")/../lib}
port=54341
tmp=$(mktemp -d "${TMPDIR:-/tmp}/primegen-live.XXXXXX") || exit 1
trap 'sh "$root/scripts/dev-db.sh" stop "$tmp/db" >/dev/null 2>&1; rm -rf "$tmp"' EXIT
passed=0; failed=0
is() {
  if [ "$2" = "$3" ]; then passed=$((passed + 1)); echo "ok   $1"
  else failed=$((failed + 1)); echo "FAIL $1"; echo "  expected: $2"; echo "  actual:   $3"; fi
}

if nc -z 127.0.0.1 $port 2>/dev/null; then echo "port $port is already in use"; exit 1; fi
sh "$root/scripts/dev-db.sh" start $port "$tmp/db" || exit 1
sql() { psql -h 127.0.0.1 -p $port -U prime -d prime -X -q -A -t -v ON_ERROR_STOP=1 "$@"; }

for app in app mem; do
  mkdir -p "$tmp/$app/lib"
  cp -R "$root/lib/prime" "$tmp/$app/lib/prime"
done
cp "$here/gen_main.ultra" "$tmp/app/main.ultra"
cp "$here/gen_memory.ultra" "$tmp/mem/main.ultra"
"$ULTRA" build "$root/tools/primegen" -o "$tmp/primegen" >"$tmp/log" 2>&1 &&
  "$tmp/primegen" "$root/tests/gen/tables.prime" "$tmp/app/schema" >>"$tmp/log" 2>&1 &&
  cp -R "$tmp/app/schema" "$tmp/mem/schema" &&
  "$ULTRA" build "$tmp/mem" -o "$tmp/memory" >>"$tmp/log" 2>&1 &&
  "$ULTRA" build "$tmp/app" -o "$tmp/live" >>"$tmp/log" 2>&1 || { cat "$tmp/log"; exit 1; }

is "missing table" '0 ' "$("$tmp/live" open | cut -c1-2)"
sql -f "$tmp/app/schema/schema.sql"; is "schema.sql runs" 0 $?
is "matching schema opens" "1 " "$("$tmp/live" open)"

"$tmp/live" all >"$tmp/out"; code=$?
cat "$tmp/out"
is "every generated function: exit code" 0 $code
is "every generated function: ran to the end" done "$(tail -1 "$tmp/out")"
passed=$((passed + $(grep -c '^ok' "$tmp/out"))); failed=$((failed + $(grep -c '^FAIL' "$tmp/out")))

before=$(sql -c 'select count(*), sum(key) from issues')
if sql -f "$tmp/app/schema/schema.sql" >/dev/null 2>&1; then again=ran; else again=refused; fi
is "schema.sql on existing tables is refused" refused $again
is "and leaves the rows alone" "$before" "$(sql -c 'select count(*), sum(key) from issues')"

# What open_store says after one change to the database, which is then undone.
drift() {
  sql -c "$2"
  got=$("$tmp/live" open)
  case "$got" in
    "0 "*"$4"*"$5"*) is "$1: $got" x x ;;
    *) is "$1" "0 ... $4 ... $5" "$got" ;;
  esac
  sql -c "$3"
}
drift "missing column" 'alter table issues rename urgent to pressing' 'alter table issues rename pressing to urgent' issues urgent
drift "wrong type" 'alter table issues alter priority type integer' 'alter table issues alter priority type bigint' issues priority
drift "wrong type, text" 'alter table projects alter name type varchar(9)' 'alter table projects alter name type text' projects name
drift "nullable column" 'alter table issues alter title drop not null' 'alter table issues alter title set not null' issues title
drift "missing table" 'alter table issues rename to gone' 'alter table gone rename to issues' issues ''
is "opens again once restored" "1 " "$("$tmp/live" open)"

sql -c 'delete from issues'
"$tmp/memory" >"$tmp/out"; code=$?
cat "$tmp/out"
is "memory kept per call is within its limits" 0 $code

echo "passed $passed, failed $failed"
[ $failed -eq 0 ]
