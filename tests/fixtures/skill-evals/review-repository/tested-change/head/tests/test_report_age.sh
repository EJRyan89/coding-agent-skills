#!/usr/bin/env bash
# Regression suite for tools/report_age.sh: a new report is a day old at most, a missing one is refused, and a folder
# or a dangling link named like a report is listed, not refused.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
source "$here/../tools/report_age.sh"

folder=$(mktemp -d)
trap 'rm -rf "$folder"' EXIT
touch "$folder/today.csv"

[[ "$(days_old "$folder/today.csv")" == 0 ]] || { echo "FAIL a new report is 0 days old"; exit 1; }
status=0
days_old "$folder/absent.csv" 2>/dev/null || status=$?
[[ "$status" == 2 ]] || { echo "FAIL a missing report exits 2, not $status"; exit 1; }

mkdir "$folder/archive.csv"
entries=2
case "$(uname -s)" in
  MINGW* | MSYS* | CYGWIN*) ;; # Git Bash copies a link's target, so it cannot make a link to nothing
  *)
    ln -s "$folder/nowhere.csv" "$folder/gone.csv"
    entries=3
    ;;
esac
listing=$("$BASH" "$here/../tools/report_age.sh" "$folder") || { echo "FAIL the listing ends partway"; exit 1; }
[[ "$(wc -l <<<"$listing")" -eq "$entries" ]] || { echo "FAIL every entry is listed: $listing"; exit 1; }
echo "PASS report_age"
