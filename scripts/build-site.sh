#!/bin/sh
# Put the docs and the browser tracker in one folder, ready to publish.
#
#   scripts/build-site.sh <new folder>     docs at /, tracker at /tracker/
set -eu
[ $# = 1 ] && [ ! -e "$1" ] || { echo "usage: build-site.sh <folder that does not exist yet>" >&2; exit 2; }
here=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "$1"
cp -R "$here/site/." "$1/"
"$here/examples/tracker-web/build.sh" "$1/tracker"
