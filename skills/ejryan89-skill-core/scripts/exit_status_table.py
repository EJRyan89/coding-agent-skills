"""The one reader of an entry point's exit table: the `Exit status:` table its module docstring holds.

"Script results" in docs/adding-a-skill.md settles the form:

    Exit status:
      0  what exit 0 means
      1  what exit 1 means, a row's text continuing on lines
         indented further

A row's code is a whole number; the rows run in ascending order, each code once. Validation's exit tables
(`tests/validation/exit_tables.py`) hold each table to the codes its module can exit with, the malformed-input fault
drivers read the codes a fault may end with here, and review-repository's statement list reads a row a change removes
by ROW, so every reader takes one form.
"""

from __future__ import annotations

import re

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
