#!/bin/sh
# Run every sample on the documentation site against the real library and a
# throwaway Postgres on 127.0.0.1:54381, then compare the site with the files.
here=$(cd "$(dirname "$0")" && pwd)
PRIME=$(cd "$here/../.." && pwd); export PRIME
ULTRA=${ULTRA:-$HOME/.local/share/ultralang/latest/bin/ultra}; export ULTRA
export ULTRA_LIB_PATH="${ULTRA_LIB_PATH:-$(dirname "$ULTRA")/../lib}"
port=54381
tmp=$(mktemp -d "${TMPDIR:-/tmp}/prime-docs.XXXXXX") || exit 1
tracker=
trap '[ -z "$tracker" ] || { kill "$tracker"; wait "$tracker"; } 2>/dev/null; sh "$PRIME/scripts/dev-db.sh" stop "$tmp/db" >/dev/null 2>&1; rm -rf "$tmp"' EXIT
fail() { echo "FAIL $1"; [ -z "$2" ] || cat "$2"; exit 1; }

if nc -z 127.0.0.1 $port 2>/dev/null; then fail "port $port is already in use"; fi
sh "$PRIME/scripts/dev-db.sh" start $port "$tmp/db" || exit 1
psql -h 127.0.0.1 -p $port -U prime -d prime -qc 'create role me login superuser' || exit 1
export PGPORT=$port
mkdir -p "$tmp/bin" "$tmp/out" "$tmp/app/schema"
ln -s "$ULTRA" "$tmp/bin/ultra"
PATH="$tmp/bin:$PATH"; export PATH

# The Start page, from an empty folder.
cp "$here/tables.prime" "$tmp/app/schema/"
sed "s/ 5432 / $port /" "$here/main.ultra" >"$tmp/app/main.ultra"
(cd "$tmp/app" && sh "$here/start.sh") >"$tmp/log" 2>&1 || fail "Start page commands" "$tmp/log"
tail -1 "$tmp/log" >"$tmp/out/main.txt"
echo "ok   Start page commands: $(cat "$tmp/out/main.txt")"

# The shorter samples.
mkdir "$tmp/parts"; cp -R "$tmp/app/lib" "$tmp/app/schema" "$tmp/parts/"
sed "s/ 5432 / $port /" "$here/parts.ultra" >"$tmp/parts/main.ultra"
ultra build "$tmp/parts" -o "$tmp/parts/parts" >"$tmp/log" 2>&1 || fail "parts.ultra does not build" "$tmp/log"
"$tmp/parts/parts" >"$tmp/parts.txt" || fail "parts.ultra" "$tmp/parts.txt"
grep '^(' "$tmp/parts.txt" >"$tmp/out/render.txt"
[ "$(tail -1 "$tmp/parts.txt")" = "moved 2" ] || fail "transaction sample" "$tmp/parts.txt"
[ "$(head -1 "$tmp/parts.txt")" = "Issue with priority 5" ] || fail "find sample" "$tmp/parts.txt"
echo "ok   parts.ultra"

# Optional columns, times, related rows, and a login with a (fake) password.
mkdir -p "$tmp/more/schema"; cp -R "$tmp/app/lib" "$tmp/more/"
sed "s/ 5432 / $port /" "$here/more.ultra" >"$tmp/more/main.ultra"
(cd "$tmp/more" && "$tmp/app/primegen" "$here/more.prime" schema && ultra build . -o more) >"$tmp/log" 2>&1 || fail "more.ultra does not build" "$tmp/log"
psql -h 127.0.0.1 -p $port -U me -d postgres -qc "create role prime_scram login superuser password 'not-a-secret'" -c 'create database more' || exit 1
psql -h 127.0.0.1 -p $port -U me -d more -qf "$tmp/more/schema/schema.sql" || exit 1
PGPASSWORD=not-a-secret "$tmp/more/more" >"$tmp/more.txt" || fail "more.ultra" "$tmp/more.txt"
printf '%s\n' '1 soon, 3 undated' 'Bread: 2 issues' 'Garden: 2 issues' '2 owners' '4 undated' | cmp -s - "$tmp/more.txt" || fail "more.ultra printed something else" "$tmp/more.txt"
echo "ok   more.ultra"

# A misspelled column must stop the build, as Choices says.
mkdir "$tmp/typo"; cp -R "$tmp/parts/lib" "$tmp/parts/schema" "$tmp/typo/"
sed 's/issues.status_is 1/issues.statsu_is 1/' "$tmp/parts/main.ultra" >"$tmp/typo/main.ultra"
if ultra build "$tmp/typo" -o "$tmp/typo/out" >"$tmp/log" 2>&1; then fail "a misspelled column was accepted"; fi
grep -q statsu_is "$tmp/log" || fail "the misspelling was not named" "$tmp/log"
echo "ok   a misspelled column stops the build"

# Changing the tables of the Start page's app, which has rows in it by now.
primegen() { echo "\$ ./primegen $*"; ./primegen "$@" 2>&1; }
seen() { sed -E "s/:$port/:5432/; s/[0-9-]{10} [0-9:]{5} UTC/2026-12-24 06:30 UTC/" >"$tmp/out/$1.txt"; }
export PGHOST=127.0.0.1 PGUSER=me PGDATABASE=tracker
( cd "$tmp/app" || exit 1
  rows=$(psql -Atc 'select md5(string_agg(title, $$,$$ order by key)) from issues')
  cp schema/tables.prime ../was.prime
  grep -v priority ../was.prime >schema/tables.prime
  primegen schema/tables.prime schema | seen change-refused
  cp "$here/changed.prime" schema/tables.prime
  primegen schema/tables.prime schema | seen change-write
  cat schema/changes/0002_change_issues.sql | seen change-file
  { primegen status schema; echo; primegen apply schema; } | seen change-apply
  [ "$rows" = "$(psql -Atc 'select md5(string_agg(summary, $$,$$ order by key)) from issues')" ]
) || fail "changing tables lost a title"
grep -q 'the tables match' "$tmp/out/change-apply.txt" || fail "changing tables" "$tmp/out/change-apply.txt"
unset PGHOST PGUSER PGDATABASE
echo "ok   changing tables"

# The example app.
dropdb tracker -h 127.0.0.1 -U me
cd "$PRIME" || exit 1
sed "s#/tmp/tracker#$tmp/tracker#; s/ 8420\$/ 0/; s/^examples.*start.sh/exec &/" "$here/tracker.sh" >"$tmp/tracker.sh"
sh "$tmp/tracker.sh" >"$tmp/tracker.txt" 2>&1 &
tracker=$!
n=0
until url=$(grep -o 'http://127.0.0.1:[0-9]*' "$tmp/tracker.txt"); do
  n=$((n + 1)); [ $n -lt 100 ] || fail "the tracker did not start" "$tmp/tracker.txt"; sleep 0.1
done
curl -s "$url/" | grep -q 'Garden irrigation controller' || fail "the tracker shows its projects" "$tmp/tracker.txt"
echo "ok   tracker commands"

ultra check lib/prime >"$tmp/out/check-pool.txt" 2>&1
ultra check examples/tracker >"$tmp/out/check-tracker.txt" 2>&1
[ "$1" != --outputs ] || { cat "$tmp"/out/*.txt; exit 0; }
python3 "$here/check.py" "$tmp/out"
