#!/usr/bin/env bash
# Trim the report cache to its newest entries, the ones modified last.
set -euo pipefail

keep=50
folder="${1:?usage: cache_trim.sh <folder>}"

shopt -s nullglob
caches=("$folder"/*.cache)
[ "${#caches[@]}" -gt "$keep" ] || exit 0
ls -1t -- "${caches[@]}" | tail -n "+$((keep + 1))" |
  while IFS= read -r path; do
    rm -- "$path"
  done
