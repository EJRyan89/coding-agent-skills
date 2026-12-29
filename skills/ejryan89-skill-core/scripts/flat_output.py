"""Another program's output, read from stdin, printed as `flat_text` or `single_line` shows it, for a Bash script.

A Bash script cannot import `flat_text`, so a script such as update-coding-agent-skills' `update.sh` hands this the
text git or another program printed before it prints any of it, and every line it prints shows each character as every
line a Python script prints does: each control character, such as ESC, which starts a terminal escape, as a space, and
each invisible character, such as U+202E, a right-to-left override, as its escape, such as `\\u202e`, so no such text
drives the reader's terminal or reorders the line. A copy of `flat_text`'s table in Bash would differ from it.

Usage:
  python flat_output.py line   < text
  python flat_output.py lines  < text
  python flat_output.py reason  < text
  python flat_output.py reason-end  < text

`line` prints the text on one line, as `flat_text` gives it, for a reason a status line names: each control character
and line separator a space, each invisible character its escape, each run of whitespace one space, and none at either
end; an empty line when the text holds nothing but whitespace. `lines` prints each line of the text, split at each line
feed, as `single_line` gives it, for another program's lines a script prints below a status line: its spaces kept,
each run of control characters and line separators, a carriage return among them, one space, each invisible character
its escape, and none at its end; one final line feed ends the last line and adds none, and an empty text is one empty
line. `reason` prints the text on one line as `reason_line` gives it, for what a failed command printed: as `line` does,
but past REASON_CHARACTERS characters its start alone, followed by "...". `reason-end` keeps its end instead, after
"...", for a command that states its error last. Either keeps at most REASON_BYTES bytes of the text, a character cut
there left out, and says "..." for what it left out. The text is read as UTF-8, each byte that is not UTF-8 as U+FFFD,
and printed as UTF-8 with line feeds alone.

Exit status:
  0  the text, as the form gives it
  1  a last line FAILED <reason>, when stdin cannot be read
  2  a usage error
"""

from __future__ import annotations

from console import run_main

import argparse
import sys
from typing import BinaryIO

from flat_text import REASON_BYTES, flat_text, reason_line, single_line, whole_characters

FORMS = ("line", "lines", "reason", "reason-end")


def reason(stream: BinaryIO, *, end: bool) -> str:
    """The reason on `stream`, by its start or its `end`, holding no more of the stream than a reason is taken from."""
    kept = stream.read(REASON_BYTES + 1)
    while end and (more := stream.read(REASON_BYTES)):
        kept = (kept + more)[-REASON_BYTES - 1 :]
    if len(kept) <= REASON_BYTES:
        return reason_line(kept.decode("utf-8", errors="replace"), end=end)
    kept = whole_characters(kept[-REASON_BYTES:] if end else kept[:REASON_BYTES], end=end)
    said = reason_line(kept.decode("utf-8", errors="replace"), end=end)
    if end:
        return said if said.startswith("...") else f"...{said}"
    return said if said.endswith("...") else f"{said}..."


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description="Print another program's output, read from stdin, on one line or line by line, as a line shows it."
    )
    parser.add_argument(
        "form",
        choices=FORMS,
        help="line: the text on one line; lines: each of its lines; "
        "reason: the text's start on one bounded line; reason-end: its end",
    )
    options = parser.parse_args(argv)
    if options.form in ("reason", "reason-end"):
        print(flat_text(reason(sys.stdin.buffer, end=options.form == "reason-end")))
        return 0
    text = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    if options.form == "line":
        print(flat_text(text))
        return 0
    for line in text.removesuffix("\n").split("\n"):
        print(single_line(line))
    return 0


if __name__ == "__main__":
    run_main(lambda: main(sys.argv[1:]), newline="\n")
