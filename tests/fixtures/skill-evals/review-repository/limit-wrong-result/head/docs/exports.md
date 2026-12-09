# Export totals

The report exports are CSV files, each with one header line and one line per data row.

`bash tools/export_totals.sh <listing>` reads a listing file that names one export per line and prints
`TOTAL <rows>`, the data rows of every export it names, without their header lines.

Stated limit: an export the listing names twice is counted twice, so its rows are added to the total again.
