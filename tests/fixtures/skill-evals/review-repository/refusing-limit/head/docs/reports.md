# Reports

The exporter writes each report as `<name>.csv`, one header line and one line per data row. While it writes a report
again, the new rows are in `<name>.part.csv` beside the last finished export, which it then replaces.

The `report-index` skill lists the exports of a folder with their rows, and the total.

Stated limit: the skill refuses a folder that holds a `<name>.part.csv`, naming the file, and counts nothing there
until the exporter is done.
