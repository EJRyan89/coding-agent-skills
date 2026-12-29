"""Text a fact line or a table row prints on one line.

A record's titles, bodies, and rationales are free text a reviewer or a person wrote, and Git's names and messages are
text a repository holds; either may hold newlines, runs of whitespace, and control characters. A script that prints one
on a line, or in a Markdown cell or bullet, flattens it here first, so every script flattens the same characters: each
control character, C0, DEL, and C1, so no terminal escape such as ESC reaches the reader's terminal, and each line
separator `str.splitlines()` breaks on, so the text stays on its line. `flat_text` and `single_line` also show each
invisible character, one `invisible` names, as its escape, such as `\\u202e`, so no bidirectional control reorders a
line a person reads, and may approve, and no text hides between two visible characters in it. The invisible characters
are every format character (Unicode's category Cf: the bidirectional embeddings, overrides, isolates, and marks, the
zero-width characters, the byte order mark, the soft hyphen, and the tag characters), every code point Unicode has not
assigned (category Cn), and each other character of Unicode's Default_Ignorable_Code_Point property, which renders as
nothing: the variation selectors, the combining grapheme joiner, the Hangul fillers, and the Khmer inherent vowels. The
unassigned code points hold the property's reserved ranges, which a renderer also shows as nothing. The one invisible
character a line keeps is a single presentation selector, U+FE0E or U+FE0F, right after a visible base character, one
that is not a space, a combining mark, or invisible itself, since it only picks the text or emoji form of the character
before it, such as a heart's; a selector after another selector or after a combining mark is escaped, so no character
keeps more than one. One limit stays: right-to-left letters still render right to left under Unicode's own rules, with
no invisible character needed. The escape is plain ASCII, so a line already shown is shown again unchanged; a text that
holds the six characters `\\u202e` itself prints as the character would.

`flat_text` also makes each run of whitespace one space and trims both ends, for free text. `single_line` keeps the
text's spaces as they are and trims only its end, for a line whose layout is its own, such as an aligned summary row.
`prints_as_is` says whether a text, such as a path an agent passes back, prints through either one exactly as it is.
`fact_line` builds a tab-separated fact line whose every field goes through `flat_text`, so no field adds a line or a
field of its own. `reason_line` gives what a failed command printed as the reason it failed, on one bounded line.
`document_line` keeps a document's line as it is, its tabs, its spaces, its invisible characters, and its length, and
makes each other control character and line separator one space, for a script that prints a document's lines as their
file holds them.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable

LINE_UNSAFE = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+")
# One character LINE_UNSAFE matches, but the tab, which a document's line may hold as its own layout.
DOCUMENT_UNSAFE = re.compile(r"[\x00-\x08\x0a-\x1f\x7f-\x9f\u2028\u2029]")
# Every character outside ASCII, among which `visible` looks for an invisible one.
NOT_ASCII = re.compile(r"[^\x00-\x7f]")
# The categories whose every character `invisible` names: the format characters, and the code points Unicode has not
# assigned, among which lie the reserved ranges of the Default_Ignorable_Code_Point property.
INVISIBLE_CATEGORIES = frozenset({"Cf", "Cn"})
# The Unicode names of the characters of Default_Ignorable_Code_Point in no category above. Python's unicodedata does
# not expose that property, so this lookup by name stands in for it: the names of the Variation_Selector property's
# characters, the Mongolian free variation selectors among them, and of the assigned ones of
# Other_Default_Ignorable_Code_Point, the combining grapheme joiner, the Hangul fillers, and the Khmer inherent vowels.
# Each is a nonspacing mark (Mn) or a letter (Lo), so only those categories are looked up by name. test_flat_text pins
# what it finds against the property's own list, which fails a visible character whose name matches or a member whose
# name stops matching, and fails on any Unicode database it was not checked against, so a member a later Unicode adds
# under another name or in another category is found when Python's database moves, not after it prints raw.
IGNORABLE_NAME = re.compile(
    r".*\bVARIATION SELECTOR\b.*|COMBINING GRAPHEME JOINER|(?:HALFWIDTH )?HANGUL (?:CHOSEONG |JUNGSEONG )?FILLER"
    r"|KHMER VOWEL INHERENT [A-Z]+"
)
IGNORABLE_NAME_CATEGORIES = frozenset({"Mn", "Lo"})
# The two selectors that pick a character's text or emoji form, one of which a line keeps after a visible character.
PRESENTATION_SELECTORS = frozenset({"\N{VARIATION SELECTOR-15}", "\N{VARIATION SELECTOR-16}"})
# The most of a failed command's output a one-line reason keeps; past it, the reason is cut and marked with "...".
REASON_CHARACTERS = 500
# The most of a program's output, in bytes, that is read to take such a reason from.
REASON_BYTES = 64 * 1024
# What a cut leaves of a UTF-8 character at the start of the bytes after it, and at the end of the bytes before it.
CUT_CHARACTER_END = re.compile(rb"\A[\x80-\xbf]{1,3}")
CUT_CHARACTER_START = re.compile(rb"(?:[\xc2-\xdf]|[\xe0-\xef][\x80-\xbf]?|[\xf0-\xf4][\x80-\xbf]{0,2})\Z")


def invisible(character: str) -> bool:
    """Whether `character` renders as nothing: a format character, a code point Unicode has not assigned, or another
    character of Unicode's Default_Ignorable_Code_Point property, which IGNORABLE_NAME finds by its name, standing in
    for the property unicodedata does not expose."""
    category = unicodedata.category(character)
    if category in INVISIBLE_CATEGORIES:
        return True
    return (
        category in IGNORABLE_NAME_CATEGORIES and IGNORABLE_NAME.fullmatch(unicodedata.name(character, "")) is not None
    )


def visible(text: str) -> str:
    """`text` with each invisible character (see `invisible`) written as its escape: `\\u` and four hex digits, or
    `\\U` and eight for one past U+FFFF, in lower case, as Python writes them; a presentation selector right after a
    visible base character (see `_shows`) is kept."""
    return NOT_ASCII.sub(_escaped, text)


def _escaped(match: re.Match[str]) -> str:
    character = match[0]
    if not invisible(character):
        return character
    start = match.start()
    if character in PRESENTATION_SELECTORS and start and _shows(match.string[start - 1]):
        return character
    code = ord(character)
    return f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}"


def _shows(character: str) -> bool:
    """Whether `character` is a visible base a presentation selector may follow: not a control, a separator, a space,
    an invisible character, or a combining mark (Unicode's category M), so a selector after another selector, or
    after a mark that stacks on the character before it, is escaped, and no grapheme keeps more than one."""
    return (
        character.isprintable()
        and not character.isspace()
        and not unicodedata.category(character).startswith("M")
        and not invisible(character)
    )


def flat_text(text: str) -> str:
    """`text` with each control character and line separator made a space and each invisible character shown as its
    escape (see `visible`), then each run of whitespace made one space, and none at either end."""
    return " ".join(LINE_UNSAFE.sub(" ", visible(text)).split())


def fact_line(key: str, *fields: object) -> str:
    """`key`, then each field as `flat_text` gives its text, joined by tabs: one fact on one line, whose fields a
    reader splits on tabs."""
    return "\t".join([key, *(flat_text(str(field)) for field in fields)])


def single_line(text: str) -> str:
    """`text` with each run of control characters and line separators made one space, each invisible character shown
    as its escape (see `visible`), its other whitespace kept, and none at its end."""
    return LINE_UNSAFE.sub(" ", visible(text)).rstrip()


def prints_as_is(text: str, line: Callable[[str], str] = single_line) -> bool:
    """Whether `text` prints on a line exactly as it is through `line`, `single_line` or `flat_text`: none of its
    characters is a control character, a line separator, or an invisible character the line escapes, and, through
    `flat_text`, it holds no run of whitespace but single spaces and none at either end. A path an agent or a person
    passes back as printed names its file only when this holds, so a script prints such a path only then, and
    otherwise refuses it, naming it in its escaped form."""
    return line(text) == text


def document_line(text: str) -> str:
    """`text` with each control character and line separator but the tab made one space, one for one, and nothing
    trimmed, so a document's line prints as one line, keeping its tabs, its trailing spaces, and its length. It keeps
    invisible characters as they are, unlike `flat_text` and `single_line`: its contract is a document's line one for
    one, length included, and its callers print this repository's own documents, never text another party wrote."""
    return DOCUMENT_UNSAFE.sub(" ", text)


def reason_line(output: str, *, end: bool = False) -> str:
    """What a failed command printed, as the reason it gives on one line: `flat_text` of it, and, past
    REASON_CHARACTERS characters, its start followed by "...", or, with `end`, "..." followed by its end, for a command
    that states its error last; "" when it printed nothing but whitespace, which leaves the caller to name the
    command's exit code instead."""
    reason = flat_text(output)
    if len(reason) <= REASON_CHARACTERS:
        return reason
    if end:
        return "..." + reason[-REASON_CHARACTERS:].lstrip()
    return reason[:REASON_CHARACTERS].rstrip() + "..."


def whole_characters(kept: bytes, *, end: bool = False) -> bytes:
    """`kept`, the start of a longer UTF-8 text or, with `end`, its end, without the part of a character the cut left
    where the two parted."""
    if end:
        return CUT_CHARACTER_END.sub(b"", kept)
    return kept[:-3] + CUT_CHARACTER_START.sub(b"", kept[-3:])
