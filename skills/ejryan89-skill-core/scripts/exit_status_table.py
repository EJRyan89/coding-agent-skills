"""The one reader of an entry point's exit table: the `Exit status:` table its module docstring holds.

"Script results" in docs/adding-a-skill.md settles the form:

    Exit status:
      0  what exit 0 means
      1  what exit 1 means, a row's text continuing on lines
         indented further

A row's code is a whole number; the rows run in ascending order, each code once. Validation's exit tables
(`tests/validation/exit_tables.py`) hold each table to the codes its module can exit with, the malformed-input fault
drivers read the codes a fault may end with here, and ejryan89-skill-core's removed_statements reads the rows a change
removes through `row_codes`, so every reader takes one form.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import whole_number
from text_lines import text_lines

TABLE_HEADING = "Exit status:"
ROW = re.compile(r"^  (\d+) +(\S.*)$")
CONTINUATION = re.compile(r"^ {4,}\S")


class TableUnreadable(ValueError):
    """A docstring's exit table that is not in the settled form; the message says what is wrong."""


def exit_table(docstring: str | None) -> dict[int, str]:
    """The exit table a module docstring holds, each code with what it means; TableUnreadable when it holds none, more
    than one, or one out of form."""
    lines = text_lines(docstring or "")
    starts = [index for index, line in enumerate(lines) if line.strip() == TABLE_HEADING]
    if not starts:
        raise TableUnreadable(f"has no `{TABLE_HEADING}` table in its module docstring")
    if len(starts) > 1:
        raise TableUnreadable(f"has {len(starts)} `{TABLE_HEADING}` tables in its module docstring, not one")
    table: dict[int, str] = {}
    last: int | None = None
    for line in lines[starts[0] + 1 :]:
        if not line.strip():
            break
        row = ROW.match(line)
        if row is not None:
            code = whole_number.read(row.group(1), TableUnreadable(f"names exit {row.group(1)}, which is no exit code"))
            if last is not None and code <= last:
                raise TableUnreadable(f"names exit {code} after exit {last}; list each code once, in ascending order")
            table[code] = row.group(2)
            last = code
        elif last is not None and CONTINUATION.match(line):
            table[last] += " " + line.strip()
        else:
            raise TableUnreadable(
                f"holds the line {line.strip()!r} in its exit table, which is no row: `  <code>  ...`"
            )
    if not table:
        raise TableUnreadable(f"has a `{TABLE_HEADING}` heading with no row below it")
    return table


def row_codes(lines: Sequence[str]) -> dict[int, str]:
    """Each row of every `Exit status:` table among `lines`, by its index there, with its code as written: the lines
    after a heading line that ROW matches, each continued by the lines CONTINUATION matches, up to the first other
    line, a blank one included. Unlike `exit_table` it refuses nothing, so a table out of form gives the rows it holds
    before the line that breaks the form, and a numbered row under any other heading is none."""
    rows: dict[int, str] = {}
    for index, line in enumerate(lines):
        if line.strip() != TABLE_HEADING:
            continue
        seen = False
        for at in range(index + 1, len(lines)):
            if (row := ROW.match(lines[at])) is not None:
                rows[at] = row.group(1)
                seen = True
            elif not (seen and CONTINUATION.match(lines[at])):
                break
    return rows
