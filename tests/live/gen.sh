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
base=prime
sql() { psql -h 127.0.0.1 -p $port -U prime -d $base -X -q -A -t -v ON_ERROR_STOP=1 "$@"; }

for app in app mem planner; do
  mkdir -p "$tmp/$app/lib"
  cp -R "$root/lib/prime" "$tmp/$app/lib/prime"
done
cp "$here/gen_main.ultra" "$tmp/app/main.ultra"
cp "$here/gen_memory.ultra" "$tmp/mem/main.ultra"
cp "$here/planner_main.ultra" "$tmp/planner/main.ultra"
cp "$here/gen_util.ultra" "$tmp/app/"; cp "$here/gen_util.ultra" "$tmp/planner/"
"$ULTRA" build "$root/tools/primegen" -o "$tmp/primegen" >"$tmp/log" 2>&1 &&
  "$tmp/primegen" "$root/tests/gen/tables.prime" "$tmp/app/schema" >>"$tmp/log" 2>&1 &&
  cp -R "$tmp/app/schema" "$tmp/mem/schema" &&
  "$tmp/primegen" "$root/tests/gen/good/planner.prime" "$tmp/planner/schema" >>"$tmp/log" 2>&1 || { cat "$tmp/log"; exit 1; }
# Changing tables that exist has its own script and its own server, beside this.
python3 -I "$here/changes.py" "$tmp/primegen" >"$tmp/changes.log" 2>&1 &
changes=$!
for app in mem:memory app:live planner:plan; do
  "$ULTRA" build "$tmp/${app%:*}" -o "$tmp/${app#*:}" >"$tmp/log.${app%:*}" 2>&1 &
  jobs="${jobs:-} $!"
done
wait $jobs
for bin in memory live plan; do [ -x "$tmp/$bin" ] || { cat "$tmp"/log.*; exit 1; }; done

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
  got=$($opener)
  case "$got" in
    "0 "*"$4"*"$5"*) is "$1: $got" x x ;;
    *) is "$1" "0 ... $4 ... $5" "$got" ;;
  esac
  sql -c "$3"
}
opener="$tmp/live open"
drift "missing column" 'alter table issues rename urgent to pressing' 'alter table issues rename pressing to urgent' issues urgent
drift "wrong type" 'alter table issues alter priority type integer' 'alter table issues alter priority type bigint' issues priority
drift "wrong type, text" 'alter table projects alter name type varchar(9)' 'alter table projects alter name type text' projects name
drift "nullable column" 'alter table issues alter title drop not null' 'alter table issues alter title set not null' issues title
drift "missing table" 'alter table issues rename to gone' 'alter table gone rename to issues' issues ''
is "opens again once restored" "1 " "$($opener)"
sql -c 'alter table issues rename urgent to pressing'
case "$($opener)" in *". Run primegen apply if a change file is waiting") got=named ;; *) got=silent ;; esac
is "a mismatch names the command that changes tables" named $got
sql -c 'alter table issues rename pressing to urgent'

# Maybe columns, times and related rows, in a database with awkward settings.
createdb -h 127.0.0.1 -p $port -U prime planner
base=planner
sql -c "alter database planner set timezone = 'Asia/Kathmandu'" -c "alter database planner set datestyle = 'SQL, DMY'"
sql -f "$tmp/planner/schema/schema.sql"; is "planner: schema.sql runs" 0 $?
"$tmp/plan" all planner >"$tmp/out"; code=$?
cat "$tmp/out"
is "planner: exit code" 0 $code
is "planner: ran to the end" done "$(tail -1 "$tmp/out")"
passed=$((passed + $(grep -c '^ok' "$tmp/out"))); failed=$((failed + $(grep -c '^FAIL' "$tmp/out")))
opener="$tmp/plan open planner"
is "planner opens" "1 " "$($opener)"
drift "maybe column that must have a value" 'truncate tasks; alter table tasks alter due set not null' 'alter table tasks alter due drop not null' tasks '"due": declared maybe, but'
drift "a time that may be missing" 'alter table tasks alter made drop not null' 'alter table tasks alter made set not null' tasks '"made": allows NULL, but'
drift "a time without a zone" 'alter table tasks alter due type timestamp' 'alter table tasks alter due type timestamptz' tasks '"due": expected timestamp with time zone, found timestamp without'

# Random tasks under each of these server settings: what prime meant to write,
# what psql finds, and what prime reads back must all be the same text.
seed=1
while read -r zone style; do
  sql -c "alter database planner set timezone = '$zone'" -c "alter database planner set datestyle = '$style'" -c 'truncate tasks'
  "$tmp/plan" write planner $seed >"$tmp/meant" || cat "$tmp/meant"
  sql -f "$here/planner_seen.sql" >"$tmp/seen"
  "$tmp/plan" read planner >"$tmp/read"
  is "$zone, $style: 400 tasks written" 400 "$(grep -c '|' "$tmp/meant")"
  is "$zone, $style: psql finds what was meant" "" "$(diff "$tmp/meant" "$tmp/seen" | head -4)"
  is "$zone, $style: prime reads the same" "" "$(diff "$tmp/meant" "$tmp/read" | head -4)"
  seed=$((seed + 1))
done <<'ZONES'
UTC ISO, MDY
Asia/Kathmandu SQL, DMY
America/St_Johns German
Australia/Lord_Howe Postgres, MDY
ZONES

# Times that psql wrote, some to the microsecond and some whole seconds.
sql -c 'truncate tasks' -c "select setseed(0.5)" -c "insert into tasks (owner, made, due) select 1, m, case when g % 5 > 0 then m + interval '1 day 1 microsecond' * (g % 7) end from (select g, timestamptz '4714-11-24 00:00Z BC' + make_interval(days => (random() * 109000000)::int, secs => case when g % 2 = 0 then random() * 86400 else 0 end) m from generate_series(1, 2000) g) s" >/dev/null
sql -f "$here/planner_seen.sql" >"$tmp/seen"; "$tmp/plan" read planner >"$tmp/read"
is "2,000 times written by psql" 2000 "$(grep -c Z "$tmp/seen")"
is "prime reads them all exactly" "" "$(diff "$tmp/seen" "$tmp/read" | head -4)"
base=prime

sql -c 'delete from issues'
"$tmp/memory" >"$tmp/out"; code=$?
cat "$tmp/out"
is "memory kept per call is within its limits" 0 $code

wait $changes
code=$?
cat "$tmp/changes.log"
passed=$((passed + $(grep -c '^ok' "$tmp/changes.log"))); failed=$((failed + $(grep -c '^FAIL' "$tmp/changes.log")))
is "changes.py: exit code" 0 $code

echo "passed $passed, failed $failed"
[ $failed -eq 0 ]
