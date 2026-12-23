"""Names listed in a printed sentence, each reading as one name.

A script that names paths, branches, solutions, or setting names in a sentence, a refusal's or a report's, joins them
with ", ", and may end the list with ", and <n> more". A name holding a comma, a semicolon, or a double quote would
read as two names, as the end of its clause, or as a quoted part of the sentence, and one beginning with "and " as that
count. `listed_name` gives such a name in double quotes with JSON's escapes, as `quoted` writes it, and any other name
as it is. Each surrogate, which JSON cannot hold, is U+FFFD inside the quotes: a byte Git or gh gave that is not UTF-8,
which GitClient and GitHubClient decode with surrogateescape, and a lone surrogate a Windows file name may hold.

Each name is given as `line` shows it: through `flat_text` by default, for a sentence whose names are flattened one by
one, or as it is, with `str`, for a line its printer puts through `single_line` whole, which keeps a name's spaces, so
a path holding two spaces is named whole. Whether a name begins with "and " is judged on the name as `line` shows it,
so one that begins with whitespace `flat_text` drops is quoted too. `listed_names` joins the names so given, naming at
most `limit` and counting the rest.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable

import json_writer
from flat_text import flat_text

# The characters a name may not hold unquoted in a comma-separated list: the separator, the separator a sentence's
# clauses take, and the quote a quoted name is written in.
QUOTED_MARKS = ',;"'
# The start of the count a list may end with, which a name beginning with it would read as.
COUNT_START = "and "
# Every surrogate code point, none of which UTF-8 or JSON can hold alone.
SURROGATE = re.compile("[\ud800-\udfff]")
CONTENT_ERRORS_ALLOWED = {
    "quoted": (
        "json_writer.dumps is given a str with every surrogate replaced, and a str holds no NaN, integer, or nesting, "
        "so nothing it is given can be refused"
    ),
}


def quoted(text: str) -> str:
    """`text` in double quotes with JSON's escapes, each surrogate as U+FFFD."""
    return json_writer.dumps(SURROGATE.sub("\ufffd", text), ensure_ascii=False)


def listed_name(name: str, line: Callable[[str], str] = flat_text) -> str:
    """`name` as a comma-separated list on a line `line` writes gives it: as `line` gives it, or, when it holds one of
    QUOTED_MARKS or `line` gives it beginning with COUNT_START, as `quoted` gives it, then as `line` gives that."""
    shown = line(name)
    if any(mark in name for mark in QUOTED_MARKS) or shown.startswith(COUNT_START):
        return line(quoted(name))
    return shown


def listed_names(names: Iterable[str], *, limit: int | None = None, line: Callable[[str], str] = flat_text) -> str:
    """The names, each as `listed_name` gives it, joined by ", ": all of them, or the first `limit` followed by
    ", and <n> more" for the rest."""
    every = list(names)
    kept = every if limit is None else every[:limit]
    rest = len(every) - len(kept)
    return ", ".join(listed_name(name, line) for name in kept) + (f", and {rest} more" if rest > 0 else "")
