---
name: report-index
description: >-
  List the report exports in a folder with the rows each holds. Use it when asked which reports a folder holds or how
  long they are.
allowed-tools: ["Bash(python -B scripts/index_reports.py *)", "PowerShell(python -B scripts/index_reports.py *)"]
---

# Report index

1. Run `python -B scripts/index_reports.py '<folder>'`. It prints one `REPORT <name> <rows>` line per export, then
   `TOTAL <rows>`. When it cannot count them all, it prints `FAILED <reason>` and exits 1: give the user the reason
   and stop.
2. Answer with each report and its rows, then the total. On a line step 1 does not name, say that the listing failed
   and stop.
