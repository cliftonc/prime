#!/bin/sh
# usage: core_run.sh <port>   uses the binary in $ULTRA
# Runs the live core tests side by side, then the memory check, against the
# server scripts/dev-db.sh started on that port.
set -u
ultra=${ULTRA:-$HOME/.local/share/ultralang/latest/bin/ultra}
export ULTRA_LIB_PATH=${ULTRA_LIB_PATH:-$(dirname "$ultra")/../lib}
export PRIME_TEST_PORT=$1
here=$(cd "$(dirname "$0")" && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
for name in values tx filters descriptor limits password; do
  ( "$ultra" test "$here/core_$name.ultra" >"$tmp/$name" 2>&1; echo $? >"$tmp/$name.rc" ) &
done
wait
rc=0
for name in values tx filters descriptor limits password; do
  echo "== core_$name"
  cat "$tmp/$name"
  [ "$(cat "$tmp/$name.rc")" = 0 ] || rc=1
done
echo "== core_memory"
"$ultra" build "$here/core_memory.ultra" -o "$tmp/memory" >/dev/null && "$tmp/memory" || rc=1
exit $rc
