#!/bin/sh
# usage: wire_run.sh [extra ultra test options]   uses the binary in $ULTRA
# Needs Python 3, and Node for the WebAssembly part.
# Runs the wire_*.ultra tests side by side against the misbehaving server, then
# stops it.
set -u
ultra=${ULTRA:-$HOME/.local/share/ultralang/latest/bin/ultra}
export ULTRA_LIB_PATH=${ULTRA_LIB_PATH:-$(dirname "$ultra")/../lib}
here=$(cd "$(dirname "$0")" && pwd)
tmp=$(mktemp -d)
python3 "$here/wire_server.py" "$tmp/port" &
server=$!
trap 'kill $server 2>/dev/null; rm -rf "$tmp"' EXIT
for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
  [ -s "$tmp/port" ] && break
  sleep 0.1
done
PRIME_FAKE_PORT=$(cat "$tmp/port") 
export PRIME_FAKE_PORT
for name in faults login limits silence; do
  ( "$ultra" test "$here/wire_$name.ultra" "$@" >"$tmp/$name" 2>&1; echo $? >"$tmp/$name.rc" ) &
  jobs="${jobs:-} $!"
done
names="faults login limits silence"
if [ $# -eq 0 ]; then
  names="$names wasi reset"
  ( "$ultra" build "$here/wire_wasi.ultra" --target wasi -o "$tmp/wasi.wasm" >/dev/null &&
    node "$here/wire_wasi.mjs" "$tmp/wasi.wasm"; echo $? >"$tmp/wasi.rc" ) >"$tmp/wasi" 2>&1 &
  jobs="$jobs $!"
  ( trap '' PIPE; "$ultra" test "$here/wire_reset.ultra"; echo $? >"$tmp/reset.rc" ) >"$tmp/reset" 2>&1 &
  jobs="$jobs $!"
fi
wait $jobs
rc=0
for name in $names; do
  echo "== wire_$name"
  cat "$tmp/$name"
  [ "$(cat "$tmp/$name.rc")" = 0 ] || rc=1
done
kill $server; wait $server || { echo "the client broke a rule the server watches for"; rc=1; }
exit $rc
