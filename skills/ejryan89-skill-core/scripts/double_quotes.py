"""The characters a double-quoted argument does not keep in Bash or PowerShell.

A script that puts a value a user or a run chose inside double quotes on a command line, for a person or an agent to
run in either shell, refuses a value holding one of these, since the shell would end the quotes there or expand what
follows. Bash and PowerShell both expand a dollar sign and a backtick inside double quotes and end them at a double
quote; PowerShell also reads each curly double quote, U+201C, U+201D, and U+201E, as one, which Bash keeps.
`QUOTE_BREAKS` maps each to its name, as a refusal names it. Each caller adds its own: a line break, which ends the
command, or a backslash, which Bash reads as an escape before some characters inside double quotes. A character found
later is added here once, and every caller refuses it.
"""

from __future__ import annotations

QUOTE_BREAKS = {
    '"': "a double quote",
    "\u201c": "a curly double quote",
    "\u201d": "a curly double quote",
    "\u201e": "a curly double quote",
    "`": "a backtick",
    "$": "a dollar sign",
}
