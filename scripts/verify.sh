#!/bin/bash
# Run every check in this project. Exits 0 only if all of them pass.
#
#   scripts/verify.sh          about half a minute
#   scripts/verify.sh --names  also retests every reserved name (about 4 minutes)
#
# ULTRA picks the compiler; the default is ~/.local/share/ultralang/latest.
# Uses its own temporary Postgres and stops only that one.
set -u
cd "$(dirname "$0")/.." || exit 2
export ULTRA="${ULTRA:-$HOME/.local/share/ultralang/latest/bin/ultra}"
export ULTRA_LIB_PATH="${ULTRA_LIB_PATH:-$(dirname "$(dirname "$ULTRA")")/lib}"
[ -x "$ULTRA" ] || { echo "no UltraLang compiler at $ULTRA" >&2; exit 2; }
out=$(mktemp -d /tmp/prime-verify.XXXXXX)
port=${VERIFY_PORT:-54371}
trap 'scripts/dev-db.sh stop "$out/db" >/dev/null 2>&1' EXIT

names=()
start() { # name, command...
  local n=$1; shift; names+=("$n")
  ( "$@" >"$out/$n.txt" 2>&1; echo $? >"$out/$n.exit" ) &
}

# A model counts as proven only if the checker says it saw every state.
proven() {
  local text
  text=$("$ULTRA" check "$1" 2>&1) || { echo "$text"; return 1; }
  echo "$text"
  grep -q 'exhaustive:true' <<<"$text" || { echo "not a complete proof"; return 1; }
}

# Every test in the files must have run and passed.
all_tests() { # target, files...
  local target=$1 text want got; shift
  text=$("$ULTRA" test "$target" 2>&1) || { echo "$text"; return 1; }
  echo "$text"
  want=$(cat "$@" | grep -c '^test ')
  got=$(grep -c '^PASS ' <<<"$text")
  [ "$want" -gt 0 ] && [ "$want" = "$got" ] || { echo "$want tests declared, $got passed"; return 1; }
}

# The proof assumes only wire.ultra can reach a socket.
one_socket_file() {
  local hits
  hits=$(grep -nE '\b(tcp_[a-z]+|net_[a-z]+|io_(read|write|close|poll)[a-z_]*|fd_open|proc_exec|file_[a-z]+)\b' lib/prime/*.ultra |
    grep -v '^lib/prime/wire.ultra:' | grep -vE '^[^:]+:[0-9]+: *#')
  [ -z "$hits" ] || { echo "$hits"; return 1; }
  echo "only wire.ultra touches sockets"
}

began=$(date +%s)
scripts/dev-db.sh start "$port" "$out/db" >"$out/db.txt" 2>&1 || { cat "$out/db.txt"; exit 1; }

start proof-pool       proven lib/prime
start proof-tracker    proven examples/tracker
start pool-template    python3 -I tests/pool_gen.py --check
start broken-pool      python3 -I scripts/check_broken.py "$out/broken"
start one-socket-file  one_socket_file
start test-library     all_tests lib/prime lib/prime/*.ultra
start test-pool        all_tests tests/pool.ultra tests/pool.ultra
start test-sql         all_tests tests/sql.ultra tests/sql.ultra
start test-wire        bash tests/wire_run.sh
start live-library     bash tests/live/core_run.sh "$port"
start generator        sh tests/gen/run.sh
start live-generator   sh tests/live/gen.sh
start tracker          python3 tests/tracker/run.py
start tracker-web      node tests/web/run.mjs
[ -f tests/docs/run.sh ] && start doc-samples sh tests/docs/run.sh
[ "${1:-}" = --names ] && start reserved-names python3 tests/gen/names.py
wait

failed=0
for n in "${names[@]}"; do
  code=$(cat "$out/$n.exit" 2>/dev/null || echo "did not finish")
  line=$(grep -E 'exhaustive:|passed|caught$|matches|only wire|rejected' "$out/$n.txt" | tail -1)
  if [ "$code" = 0 ]; then printf 'ok    %-16s %s\n' "$n" "$line"
  else failed=$((failed + 1)); printf 'FAIL  %-16s exit %s\n' "$n" "$code"; tail -15 "$out/$n.txt" | sed 's/^/        /'; fi
done
echo
echo "$((${#names[@]} - failed)) of ${#names[@]} checks passed in $(($(date +%s) - began))s. Logs: $out"
[ "$failed" = 0 ]
