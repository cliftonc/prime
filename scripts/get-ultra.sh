#!/bin/sh
# Get the UltraLang build prime was tested with. It is newer than the current
# release, so it comes from the UltraLang project's own automated builds.
#
#   scripts/get-ultra.sh [folder]     default: ~/.local/share/ultralang/latest
#
# Needs an Apple-silicon Mac, git, and the GitHub CLI signed in. Leaves an
# existing folder alone. GitHub deletes this build on 6 January 2027.
set -eu
run=51456070010
commit=19559b0f96921229f348d043393ee83daedf3597
sum=f4e2f6c591f186c3173ff8eecb6fb4140ec4c56f7fa23e8e1144fec9b4672004
dest=${1:-$HOME/.local/share/ultralang/latest}
stop() { echo "get-ultra: $1" >&2; exit 1; }

[ "$(uname -sm)" = "Darwin arm64" ] || stop "this build only runs on a Mac with an Apple chip"
if [ -e "$dest" ]; then
  [ "$(shasum -a 256 "$dest/bin/ultra" 2>/dev/null | cut -d' ' -f1)" = $sum ] && [ -d "$dest/lib" ] ||
    stop "$dest already holds something else. Move it, or name another folder."
  echo "already installed in $dest"
  exit 0
fi
command -v gh >/dev/null || stop "install the GitHub CLI first: https://cli.github.com"
gh auth status -h github.com >/dev/null 2>&1 || stop "sign in to GitHub first: gh auth login"

work=$(mktemp -d "${TMPDIR:-/tmp}/get-ultra.XXXXXX")
trap 'rm -rf "$work"' EXIT
echo "downloading UltraLang $commit"
gh run download $run -R leostera/ultralang -n pure-ultra-macos-arm64-$commit -D "$work/build" ||
  stop "the download failed. GitHub deletes this build on 6 January 2027; after that prime needs a newer one."
ultra=$work/build/proof/current-s3/native-cli/ultra-S3
[ "$(shasum -a 256 "$ultra" | cut -d' ' -f1)" = $sum ] || stop "the compiler is not the one prime was tested with"

# The library folder has to come from the same commit.
git init -q "$work/src"
git -C "$work/src" fetch -q --depth 1 https://github.com/leostera/ultralang $commit
mkdir -p "$work/new/bin" "$(dirname "$dest")"
git -C "$work/src" archive $commit lib | tar -x -C "$work/new"
cp "$ultra" "$work/new/bin/ultra"
chmod +x "$work/new/bin/ultra"
mv "$work/new" "$dest"
echo "installed in $dest"
