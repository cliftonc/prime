#!/bin/sh
# The commands on the Start page, in order. run.sh runs this in an empty folder
# with PRIME set, schema/tables.prime and main.ultra in place, and PGPORT set to
# a throwaway Postgres.
set -eu
# [copy
mkdir -p lib schema
cp -R "$PRIME/lib/prime" lib/prime
ultra build "$PRIME/tools/primegen" -o primegen
# copy]
# [generate
export PGHOST=127.0.0.1 PGUSER=me PGDATABASE=tracker
./primegen schema/tables.prime schema
createdb tracker
psql -f schema/schema.sql
# generate]
# [build
ultra build main.ultra -o app
./app
# build]
