"""The characters a double-quoted argument does not keep in Bash or PowerShell.

A script that puts a value a user or a run chose inside double quotes on a command line, for a person or an agent to
run in either shell, refuses a value holding one of these, since the shell would end the quotes there or expand what
follows. Bash and PowerShell both expand a dollar sign and a backtick inside double quotes and end them at a double
quote; PowerShell also reads each curly double quote, U+201C, U+201D, and U+201E, as one, which Bash keeps.
`QUOTE_BREAKS` maps each to its name, as a refusal names it. Each caller adds its own: a line break, which ends the
command, or a backslash, which Bash reads as an escape before some characters inside double quotes. A character found
later is added here once, and every caller refuses it.

`quote_break` is the check for a name or a path a script prints and a later command takes back inside double quotes, as
a skill's commands show: it names what the value holds of `QUOTE_BREAKS` and a backslash, so the script refuses the
value rather than print it.

`UNSAFE_ARGUMENT` is the screen for free text passed back that way and printed on one fact line, such as a subject a
decision names or a note a person gave: it matches each of `QUOTE_BREAKS`, a backslash, and each control character or
line separator. `UNSAFE_TEXT` names what it matches, as a refusal or a prompt states the limit.
"""

from __future__ import annotations

import re
from pathlib import PurePath

QUOTE_BREAKS = {
    '"': "a double quote",
    "\u201c": "a curly double quote",
    "\u201d": "a curly double quote",
    "\u201e": "a curly double quote",
    "`": "a backtick",
    "$": "a dollar sign",
}

PASSED_BACK_BREAKS = {**QUOTE_BREAKS, "\\": "a backslash"}

UNSAFE_ARGUMENT = re.compile("[" + "".join(map(re.escape, QUOTE_BREAKS)) + r"\\\x00-\x1f\x7f-\x9f\u2028\u2029" + "]")
UNSAFE_TEXT = (
    "quotes, backticks, dollar signs, backslashes, the line separators U+2028 and U+2029, or control characters such "
    "as tabs and line breaks"
)


def quote_break(value: str | PurePath) -> str | None:
    """What `value` holds that a double-quoted argument does not keep, named as a refusal names it, or None. A path is
    read by its parts, so the backslashes that separate a Windows path's names are none."""
    text = value.as_posix() if isinstance(value, PurePath) else value
    return next((name for character, name in PASSED_BACK_BREAKS.items() if character in text), None)
