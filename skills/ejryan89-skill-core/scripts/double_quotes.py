"""The characters a double-quoted argument does not keep in Bash or PowerShell.

A script that puts a value a user or a run chose inside double quotes on a command line, for a person or an agent to
run in either shell, refuses a value holding one of these, since the shell would end the quotes there or expand what
follows. Bash and PowerShell both expand a dollar sign and a backtick inside double quotes and end them at a double
quote; PowerShell also reads each curly double quote, U+201C, U+201D, and U+201E, as one, which Bash keeps.
`QUOTE_BREAKS` maps each to its name, as a refusal names it. Each caller adds its own: a line break, which ends the
command, or a backslash, which Bash reads as an escape before some characters inside double quotes. A character found
later is added here once, and every caller refuses it.

`pass_back_refusal` is the check for a name or a path a script prints and a later command takes back inside double
quotes, as a skill's commands show: it says why the value cannot be passed back, or that it can, so the script refuses
the value rather than print it for a command.

`UNSAFE_ARGUMENT` is the screen for free text passed back that way and printed on one fact line, such as a subject a
decision names or a note a person gave: it matches each of `QUOTE_BREAKS`, a backslash, and each control character or
line separator. `UNSAFE_TEXT` names what it matches, as a refusal or a prompt states the limit.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import PurePath

from flat_text import prints_as_is, single_line

QUOTE_BREAKS = {
    '"': "a double quote",
    "\u201c": "a curly double quote",
    "\u201d": "a curly double quote",
    "\u201e": "a curly double quote",
    "`": "a backtick",
    "$": "a dollar sign",
}

PASSED_BACK_BREAKS = {**QUOTE_BREAKS, "\\": "a backslash"}
UNPRINTED = "holds a character a line shows only as a space or an escape, or ends in whitespace a line drops"

UNSAFE_ARGUMENT = re.compile("[" + "".join(map(re.escape, QUOTE_BREAKS)) + r"\\\x00-\x1f\x7f-\x9f\u2028\u2029" + "]")
UNSAFE_TEXT = (
    "quotes, backticks, dollar signs, backslashes, the line separators U+2028 and U+2029, or control characters such "
    "as tabs and line breaks"
)


def pass_back_refusal(value: str | PurePath, line: Callable[[str], str] = single_line) -> str | None:
    """Why a command cannot take `value` back as a script prints it, in the words that follow the value's name in a
    refusal, or None when it can: a line would not print it as it is through `line` (`prints_as_is`), or it holds what
    a double-quoted argument does not keep. The backslashes that separate a Windows path's names are none when the
    value is given as a path; as text, each backslash is refused."""
    if not prints_as_is(str(value), line):
        return UNPRINTED
    text = value.as_posix() if isinstance(value, PurePath) else value
    held = next((name for character, name in PASSED_BACK_BREAKS.items() if character in text), None)
    return None if held is None else f"holds {held}, which a command cannot pass back in double quotes"
