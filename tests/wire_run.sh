#!/bin/sh
# usage: wire_run.sh [extra ultra test options]   uses the binary in $ULTRA
# Runs wire_faults.ultra against the misbehaving server, then stops it.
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
"$ultra" test "$here/wire_faults.ultra" "$@"
rc=$?
if [ $# -eq 0 ]; then
  (trap '' PIPE; exec "$ultra" test "$here/wire_reset.ultra") || rc=1
fi
kill $server; wait $server || { echo "the client broke a rule the server watches for"; rc=1; }
exit $rc
