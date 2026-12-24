#!/bin/sh
# Run the tracker on this computer only.
#
#   start.sh <tracker binary> [port]      port defaults to 8420, 0 picks a free one
#
# The database, from the environment:
#   PGHOST      127.0.0.1      must be a number address, not a name
#   PGPORT      5432
#   PGUSER      your login name
#   PGDATABASE  tracker
# It has to accept that user without a password, and have the tables in
# schema/schema.sql.
#
# This script does two things UltraLang cannot do for itself:
#   - It opens the socket on 127.0.0.1. UltraLang listens on every address.
#   - It ignores SIGPIPE, which would otherwise kill the tracker whenever a
#     browser or Postgres hangs up mid-write. An ignored signal stays ignored in
#     the program that replaces this one.
set -eu
[ $# -ge 1 ] && [ $# -le 2 ] || { sed -n '2,13p' "$0" >&2; exit 2; }
here=$(cd "$(dirname "$0")" && pwd)
case ${2:-8420} in ''|*[!0-9]*) echo "start.sh: port must be a number" >&2; exit 2;; esac
[ -x "$1" ] || { echo "start.sh: $1 is not a program" >&2; exit 2; }
export PGUSER="${PGUSER:-$(id -un)}"
export TRACKER_FONTS="${TRACKER_FONTS:-$here/../../site/assets/fonts}"
trap '' PIPE
ulimit -n 2048 2>/dev/null || true
exec /usr/bin/perl -MSocket -e '
  my ($program, $port) = @ARGV;
  $^F = 255;    # keep the socket open across exec
  socket(my $s, PF_INET, SOCK_STREAM, 0) or die "start.sh: socket: $!\n";
  setsockopt($s, SOL_SOCKET, SO_REUSEADDR, 1);
  bind($s, sockaddr_in($port, INADDR_LOOPBACK)) or die "start.sh: port $port: $!\n";
  listen($s, SOMAXCONN) or die "start.sh: listen: $!\n";
  $ENV{TRACKER_LISTEN_FD} = fileno $s;
  $ENV{TRACKER_PORT} = (sockaddr_in(getsockname $s))[0];
  exec { $program } $program or die "start.sh: $program: $!\n";
' "$1" "${2:-8420}"
