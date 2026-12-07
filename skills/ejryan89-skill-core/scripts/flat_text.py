"""Text a fact line or a table row prints on one line.

A record's titles, bodies, and rationales are free text a reviewer or a person wrote, and Git's names and messages
are text a repository holds; either may hold newlines, runs of whitespace, and control characters. A script that
prints one on a line, or in a Markdown cell or bullet, flattens it here first, so every script flattens the same
characters: each control character, C0, DEL, and C1, so no terminal escape such as ESC reaches the reader's
terminal, and each line separator `str.splitlines()` breaks on, so the text stays on its line. `flat_text` and
`single_line` also show each format character (Unicode's category Cf: the bidirectional embeddings, overrides,
isolates, and marks, the zero-width characters, the byte order mark, the soft hyphen, and the tag characters) as its
escape, such as `\\u202e`, so no bidirectional control reorders a line a person reads, and may approve, and no
format character hides in it. Two limits stay: an invisible character of another category, such as U+034F, a
variation selector, or a Hangul filler, prints as it is, and right-to-left letters still render right to left under
Unicode's own rules, with no format character needed. The escape is plain ASCII, so a line already shown is shown
again unchanged; a text that holds the six characters `\\u202e` itself prints as the character would.

`flat_text` also makes each run of whitespace one space and trims both ends, for free text. `single_line` keeps the
text's spaces as they are and trims only its end, for a line whose layout is its own, such as an aligned summary row.
`fact_line` builds a tab-separated fact line whose every field goes through `flat_text`, so no field adds a line or a
field of its own. `reason_line` gives what a failed command printed as the reason it failed, on one bounded line.
`document_line` keeps a document's line as it is, its tabs, its spaces, its format characters, and its length, and
makes each other control character and line separator one space, for a script that prints a document's lines as their
file holds them.
"""

from __future__ import annotations

import re
import unicodedata

LINE_UNSAFE = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+")
# One character LINE_UNSAFE matches, but the tab, which a document's line may hold as its own layout.
DOCUMENT_UNSAFE = re.compile(r"[\x00-\x08\x0a-\x1f\x7f-\x9f\u2028\u2029]")
# Every character outside ASCII, among which `visible` looks for a format character by its Unicode category.
NOT_ASCII = re.compile(r"[^\x00-\x7f]")
# The most of a failed command's output a one-line reason keeps; past it, the reason is cut and marked with "...".
REASON_CHARACTERS = 500


def visible(text: str) -> str:
    """`text` with each format character, of Unicode's category Cf, written as its escape: `\\u` and four hex
    digits, or `\\U` and eight for one past U+FFFF, in lower case, as Python writes them."""
    return NOT_ASCII.sub(_escaped, text)


def _escaped(match: re.Match[str]) -> str:
    character = match[0]
    if unicodedata.category(character) != "Cf":
        return character
    code = ord(character)
    return f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}"


def flat_text(text: str) -> str:
    """`text` with each control character and line separator made a space and each format character shown as its
    escape (see `visible`), then each run of whitespace made one space, and none at either end."""
    return " ".join(LINE_UNSAFE.sub(" ", visible(text)).split())


def fact_line(key: str, *fields: object) -> str:
    """`key`, then each field as `flat_text` gives its text, joined by tabs: one fact on one line, whose fields a
    reader splits on tabs."""
    return "\t".join([key, *(flat_text(str(field)) for field in fields)])


def single_line(text: str) -> str:
    """`text` with each run of control characters and line separators made one space, each format character shown as
    its escape (see `visible`), its other whitespace kept, and none at its end."""
    return LINE_UNSAFE.sub(" ", visible(text)).rstrip()


def document_line(text: str) -> str:
    """`text` with each control character and line separator but the tab made one space, one for one, and nothing
    trimmed, so a document's line prints as one line, keeping its tabs, its trailing spaces, and its length. It keeps
    format characters as they are, unlike `flat_text` and `single_line`: its contract is a document's line one for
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
