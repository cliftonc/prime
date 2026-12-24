#!/bin/sh
# The commands that run the example, from the prime folder. run.sh swaps port
# 8420 for a free one and the output folder for a temporary one.
set -eu
# [database
export PGHOST=127.0.0.1 PGUSER=me PGDATABASE=tracker
createdb tracker
psql -f examples/tracker/schema/schema.sql
psql -f examples/tracker/sample.sql
# database]
# [tracker
ultra build examples/tracker -o /tmp/tracker
examples/tracker/start.sh /tmp/tracker 8420
# tracker]
