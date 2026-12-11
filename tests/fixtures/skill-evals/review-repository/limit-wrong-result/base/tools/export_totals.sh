#!/usr/bin/env bash
# Print the data rows of the report exports a listing file names, one path per line.
set -euo pipefail

listing="${1:?usage: export_totals.sh <listing>}"
total=0
while IFS= read -r path; do
  [ -n "$path" ] || continue
  rows=$(($(wc -l < "$path") - 1))
  total=$((total + rows))
done < "$listing"
echo "TOTAL $total"
