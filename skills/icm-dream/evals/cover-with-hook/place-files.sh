#!/usr/bin/env bash
set -eu
cp -R "$(dirname "$0")/files/." .
ICM_DB="$PWD/icm.db" icm import --from-export seed.jsonl
