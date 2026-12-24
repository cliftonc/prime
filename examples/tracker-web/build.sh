#!/bin/sh
# Build the browser version of the tracker as a folder of static files.
#
#   build.sh [output folder]      default examples/tracker-web/dist
#
# The folder is replaced. It works at any address and in any subfolder, needs no
# special headers, and asks nothing of any other server. ULTRA picks the
# compiler; the default is ~/.local/share/ultralang/latest.
#
# The first run downloads PGlite into build/ and checks it against the hash
# below. To move to another version, change both lines.
set -eu
version=0.6.4
sha512=iRuBmkwJ0/vjJ9YQDJC1kk5s1eZI+hiNE9bvLXF7FaO0nvLyYc31l4sek+oDmBkBYz8rJp/XK6gg3SnTdNs0vQ==

here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
out=${1:-$here/dist}
ultra=${ULTRA:-$HOME/.local/share/ultralang/latest/bin/ultra}
export ULTRA_LIB_PATH="${ULTRA_LIB_PATH:-$(dirname "$(dirname "$ultra")")/lib}"
[ -x "$ultra" ] || { echo "build.sh: no UltraLang compiler at $ultra" >&2; exit 2; }
# Only ever replace a folder that this script made.
if [ -e "$out" ] && [ ! -f "$out/files.json" ] && [ -n "$(ls -A "$out")" ]; then
  echo "build.sh: $out has other things in it" >&2; exit 2
fi
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# PGlite
package=$here/build/pglite-$version.tgz
if [ ! -f "$package" ]; then
  mkdir -p "$here/build"
  curl -fsSL -o "$tmp/download" "https://registry.npmjs.org/@electric-sql/pglite/-/pglite-$version.tgz"
  mv "$tmp/download" "$package"
fi
if [ "$(openssl dgst -sha512 -binary "$package" | openssl base64 -A)" != "$sha512" ]; then
  echo "build.sh: $package is not the PGlite $version this was written for; delete it and try again" >&2; exit 1
fi
mkdir "$tmp/npm"
tar -xzf "$package" -C "$tmp/npm"
dist=$tmp/npm/package/dist

# The tracker, with the library beside it: once for the browser and once for this
# computer, to ask it for its own stylesheet and icon.
cp -R "$root/examples/tracker" "$tmp/app"
mkdir -p "$tmp/app/lib"
cp -R "$root/lib/prime" "$tmp/app/lib/prime"
"$ultra" build "$tmp/app" --target wasi -o "$tmp/tracker.wasm" >/dev/null
"$ultra" build "$tmp/app" -o "$tmp/tracker" >/dev/null
asset() {
  printf 'GET /assets/%s HTTP/1.1\r\nHost: build\r\n\r\n' "$1" |
    TRACKER_HOME=http://build PGPORT=5432 "$tmp/tracker" >"$tmp/answer"
  head -1 "$tmp/answer" | grep -q ' 200 ' || { echo "build.sh: the tracker has no $1" >&2; exit 1; }
  LC_ALL=C sed "1,/^$(printf '\r')\$/d" "$tmp/answer"
}

new=$tmp/new
mkdir -p "$new/assets" "$new/pglite"
cp "$here"/*.html "$here"/*.css "$here"/*.js "$here/THIRD-PARTY.txt" "$root/LICENSE" "$new/"
cp "$root/examples/tracker/sample.sql" "$new/"
# Every change file, in order, for worker.js to run on a stored database.
python3 -I - "$root"/examples/tracker/schema/changes/*.sql >"$new/changes.json" <<'E'
import json, os, sys
files = [{"name": os.path.basename(f), "sql": open(f, encoding="utf-8").read()} for f in sys.argv[1:]]
for f in files:
    if f["sql"].startswith("-- outside a transaction"):
        sys.exit(f"build.sh: {f['name']} has to run outside a transaction, which worker.js does not do")
print(json.dumps(files, ensure_ascii=False, indent=1))
E
asset tracker.css >"$new/assets/tracker.css"
asset icon.svg >"$new/assets/icon.svg"
fonts=$root/site/assets/fonts
cp "$fonts/InterVariable.woff2" "$new/assets/inter.woff2"
cp "$fonts/Oswald-Variable.woff2" "$new/assets/oswald.woff2"
cp "$fonts/IBMPlexMono-Medium.woff2" "$new/assets/plex.woff2"
cp "$fonts/Inter-LICENSE.txt" "$fonts/Oswald-OFL.txt" "$fonts/IBMPlexMono-LICENSE.txt" "$new/assets/"

# index.js and every file it imports outright. What it might import later is for
# storage this demo doesn't use.
cp "$tmp/npm/package/LICENSE" "$new/pglite/LICENSE"
todo=index.js
while [ -n "$todo" ]; do
  more=
  for f in $todo; do
    [ -f "$new/pglite/$f" ] && continue
    cp "$dist/$f" "$new/pglite/$f"
    more="$more $(grep -oE '(from|import)"\./[A-Za-z0-9_-]+\.js"' "$dist/$f" | sed 's/.*"\.\///; s/"//')"
  done
  todo=$(echo $more)
done
for f in postgres:pglite.wasm initdb:initdb.wasm data:pglite.data; do
  gzip -9 -n -c "$dist/${f#*:}" >"$new/pglite/${f#*:}.gz"
done
gzip -9 -n -c "$tmp/tracker.wasm" >"$new/tracker.wasm.gz"

# What worker.js downloads, in the order it expects, and how large each is.
{
  sep='{'
  for f in pglite/pglite.wasm.gz pglite/initdb.wasm.gz pglite/pglite.data.gz tracker.wasm.gz; do
    printf '%s\n  "%s": %s' "$sep" "$f" "$(wc -c <"$new/$f" | tr -d ' ')"
    sep=,
  done
  printf '\n}\n'
} >"$new/files.json"

rm -rf "$out"
mkdir -p "$(dirname "$out")"
mv "$new" "$out"

printf '%10s %10s\n' bytes gzipped
( cd "$out" && find . -type f | sort | while read -r f; do
  printf '%10s %10s  %s\n' "$(wc -c <"$f" | tr -d ' ')" "$(gzip -9 -c "$f" | wc -c | tr -d ' ')" "${f#./}"
done ) | awk '{ print; a += $1; b += $2 } END { printf "%10d %10d  total\n", a, b }'
echo "built $out"
