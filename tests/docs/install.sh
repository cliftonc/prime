#!/bin/sh
# How to get the UltraLang build prime needs. Downloads about 300 MB, so run.sh
# only checks that the site shows the same commands.
set -eu
# [install
commit=19559b0f96921229f348d043393ee83daedf3597
home=~/.local/share/ultralang/latest
gh run download 51456070010 -R leostera/ultralang \
  -n pure-ultra-macos-arm64-$commit -D artifact
git clone https://github.com/leostera/ultralang source
git -C source checkout $commit
mkdir -p $home/bin
cp artifact/proof/current-s3/native-cli/ultra-S3 $home/bin/ultra
cp -R source/lib $home/lib
# install]
# [path
export PATH="$HOME/.local/share/ultralang/latest/bin:$PATH"
export ULTRA_LIB_PATH="$HOME/.local/share/ultralang/latest/lib"
# path]
