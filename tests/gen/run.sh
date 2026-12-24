#!/bin/sh
# Builds primegen and checks its output and its errors. No database needed.
# --update rewrites the expected output; read the diff before keeping it.
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
ULTRA=${ULTRA:-$HOME/.local/share/ultralang/latest/bin/ultra}
export ULTRA_LIB_PATH=${ULTRA_LIB_PATH:-$(dirname "$ULTRA")/../lib}
tmp=$(mktemp -d "${TMPDIR:-/tmp}/primegen-test.XXXXXX") || exit 1
trap 'rm -rf "$tmp"' EXIT
passed=0; failed=0
ok() { passed=$((passed + 1)); echo "ok   $1"; }
no() { failed=$((failed + 1)); echo "FAIL $1"; }
is() { if [ "$2" = "$3" ]; then ok "$1"; else no "$1"; echo "  expected: $2"; echo "  actual:   $3"; fi; }

gen="$tmp/primegen"
"$ULTRA" build "$root/tools/primegen" -o "$gen" >"$tmp/build.log" 2>&1 || { cat "$tmp/build.log"; exit 1; }
# Change files have their own script; it runs beside the rest.
python3 -I "$here/changes.py" "$gen" >"$tmp/changes.log" 2>&1 &

# Good declarations: exact output, the same from another folder and on a rerun.
for src in "$here/tables.prime" "$here"/good/*.prime; do
  name=$(basename "$src" .prime)
  want="$here/expected/$name"
  "$gen" "$src" "$tmp/$name" >/dev/null 2>"$tmp/err"
  is "$name: exit code" 0 $?
  if [ "$1" = --update ]; then rm -rf "$want"; mkdir -p "$here/expected"; cp -R "$tmp/$name" "$want"; fi
  if diff -r "$want" "$tmp/$name"; then ok "$name: output matches expected/$name"; else no "$name: output"; fi
  mkdir -p "$tmp/copy"; cp "$src" "$tmp/copy/$name.prime"
  (cd "$tmp/copy" && "$gen" "$name.prime" "$tmp/$name") >/dev/null 2>&1
  if diff -r "$want" "$tmp/$name"; then ok "$name: identical when run again elsewhere"; else no "$name: rerun"; fi
  if grep -iqE 'drop|alter|truncate|delete' "$tmp/$name/schema.sql"; then no "$name: schema.sql only creates"; else ok "$name: schema.sql only creates"; fi
done

# Bad declarations: line 1 of each file says which line and message to expect.
for src in "$here"/bad/*.prime; do
  name=$(basename "$src" .prime)
  want=$(sed -n '1s/^# expect //p' "$src")
  got=$("$gen" "$src" "$tmp/bad-out" 2>&1); code=$?
  is "bad $name: message" "$src:$want" "$got"
  if [ $code -ne 1 ]; then no "bad $name: exit code $code"; fi
  if [ -e "$tmp/bad-out" ]; then no "bad $name: wrote output"; rm -rf "$tmp/bad-out"; fi
done

# A failed run must leave earlier output alone.
cp -R "$tmp/tables" "$tmp/before"
"$gen" "$here/bad/two_keys.prime" "$tmp/tables" >/dev/null 2>&1
if diff -r "$tmp/before" "$tmp/tables"; then ok "failed run changes nothing"; else no "failed run changes nothing"; fi

# Files primegen did not write are never replaced, and nothing else is written.
mkdir "$tmp/mine"; echo "# mine" > "$tmp/mine/issues.ultra"
"$gen" "$here/tables.prime" "$tmp/mine" >/dev/null 2>&1
is "handwritten file: exit code" 1 $?
is "handwritten file: folder unchanged" "issues.ultra # mine" "$(ls "$tmp/mine") $(cat "$tmp/mine/issues.ultra")"

: > "$tmp/zero.prime"
is "zero-byte input" "$tmp/zero.prime: no tables declared" "$("$gen" "$tmp/zero.prime" "$tmp/x" 2>&1)"
printf 'table a\0b\n' > "$tmp/nul.prime"
is "binary input" "$tmp/nul.prime: this file is not text" "$("$gen" "$tmp/nul.prime" "$tmp/x" 2>&1)"

"$gen" >/dev/null 2>&1; is "no arguments: exit code" 2 $?
"$gen" "$tmp/none.prime" "$tmp/x" >/dev/null 2>&1; is "missing input: exit code" 1 $?
mkdir "$tmp/locked"; chmod 555 "$tmp/locked"
"$gen" "$here/tables.prime" "$tmp/locked" >/dev/null 2>&1; is "read-only folder: exit code" 1 $?
is "read-only folder: nothing written" "" "$(ls -A "$tmp/locked")"
chmod 755 "$tmp/locked"

wait $!
code=$?
cat "$tmp/changes.log"
passed=$((passed + $(grep -c '^ok' "$tmp/changes.log"))); failed=$((failed + $(grep -c '^FAIL' "$tmp/changes.log")))
is "changes.py: exit code" 0 $code

echo "passed $passed, failed $failed"
[ $failed -eq 0 ]
