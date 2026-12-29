"""Read the YAML frontmatter of a SKILL.md or agent definition, strictly.

Python's standard library has no YAML parser, and the deployer uses only the standard library, so this reads the
subset of YAML that skill and agent frontmatter uses. Values come back as text, without YAML type resolution, so
`true` is the string "true", and `null` the string "null" but to `value_unless_null` and `string_unless_null`. A key's
value may be:

- a plain, double-quoted, or single-quoted scalar, including one continued on indented lines;
- a literal (`|`) or folded (`>`) block scalar, with clip, strip (`-`), or keep (`+`) chomping, each of its lines
  keeping its trailing spaces and tabs, which YAML reads as its content, and each empty line before its first text
  a newline, a folded one's too; or
- a block sequence (`- item`) or flow sequence (`[a, "b"]`) of one-line scalars.

Reading a key whose value has any other form, such as a nested mapping, a flow mapping, an anchor, an alias, a tag, or
an explicit indentation indicator, raises FrontmatterError rather than guessing. So does a value YAML itself reads
otherwise or not at all, which a runtime's parser would refuse to load: a plain value holding `: ` or ending in `:`,
which YAML reads as a mapping, or starting with an indicator such as `- ` or `? `, any character str.isspace takes
counting as the space after an indicator, so U+00A0 there is refused too, a scalar that goes on after a comment
has ended it, as a comment line at column 0 ends a block scalar, and a line whose `#` follows a blank other than YAML's
space and tab, such as U+00A0, which YAML reads as a value's text rather than a comment. YAML's blanks alone are its
indentation and separation, so the reader takes a line's indentation, a folded line's blanks, and a blank line by them
alone, a U+00A0 inside a value staying its text, and refuses a plain value starting with any other blank, which
str.strip would take for indentation before an indicator such as `- `. A key that is never read is
never parsed, so a skill or agent may carry hooks or other structured settings this reader does not interpret; a line
indented with a tab, which YAML forbids anywhere, is refused when the frontmatter is parsed. Lines break only where YAML
1.2 breaks them, at CR, LF, and CRLF, as `text_lines` splits them, so a line separator in a value is text, and a
frontmatter line holding a character YAML does not allow in a stream at all, such as a form feed, is refused when the
frontmatter is parsed. A frontmatter line a carriage return alone ends, either delimiter included, is refused as the
document's lines are split: YAML and Claude Code break the line there, but Codex splits a SKILL.md's lines at LF and
CRLF alone and finds no frontmatter in such a file, so a reader that read it would answer for one runtime only. A
document's lines are split by `document_lines`, the one producer of the DocumentLines `split` takes, which raises a
LoneCarriageReturnError naming the line. So every reader of a document's frontmatter refuses such a file given its text
as written, which `document_text` reads and `read` reads through: the bytes decoded as they are, where Path.read_text's
universal newlines would turn the carriage return into a line feed first. Validation refuses a module that hands
`document_lines` or `parse` a read_text(), or a name its scope binds to one. A delimiter is `---` followed by nothing
but spaces and tabs, as YAML reads a document marker, and one holding a character YAML forbids is refused as it is
found.

This is the one reader. ejryan89-skill-core is the home of the repository's shared modules, so skill scripts, the
deployer, the repository tools, and the tests all import it from here as `frontmatter`. It is also the one reader of
the grants an allowed-tools value, or an agent's tools, lists (allowed_entries and allowed_grants), in every form
Claude Code reads one: a list, or a scalar whose entries commas, spaces, or lines separate.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import NewType

import json_reader
from text_lines import lines_and_breaks

Value = str | list[str] | None
# A document's lines as `document_lines` splits them, having refused a frontmatter line a lone carriage return ends:
# the only lines `split` reads.
DocumentLines = NewType("DocumentLines", list[str])

DELIMITER = "---"
# The key whose value true, in any case, lets only the user start a skill; user_only is its one reading.
USER_ONLY_KEY = "disable-model-invocation"
# The key that names the tools a skill grants, and the name of one of its entries, before the pattern its parentheses
# may hold: all the text up to the next separator or parenthesis, whatever it holds, less punctuation at either end. So
# `mcp__github__*` and GitHub Copilot's `github/*`, one server's tools, are never cut at a character this left out.
ALLOWED_TOOLS_KEY = "allowed-tools"
EVERY_TOOL = "*"
ENTRY_NAME = re.compile(r"""[\w*](?:[^\s,"'()]*[\w*-])?""")
ENTRY_SEPARATOR = re.compile(r"""[\s,"']""")
# The names the strict reader takes: a tool's, an MCP server's, or Copilot's server/tool, with any wildcard.
WRITTEN_NAME = re.compile(r"[\w*][\w*./-]*")
# Every parenthesis of a pattern, and each that no quote holds and no backslash escapes, as a shell reads the command: a
# quoted text, one between two escaped quotes included, and an escaped character are each one part.
PARENTHESIS = re.compile(r"[()]")
BARE_PARENTHESIS = re.compile(r"""[()]|"(?:[^"\\]|\\.)*"|'[^']*'|\\(["']).*?\\\1|\\.""", re.DOTALL)
# A line's patterns below read each run of blanks once, whatever follows it: a repeat keeps the blanks it read, and a
# value is read to its last character that is no blank.
KEY = re.compile(r"^([A-Za-z0-9_][A-Za-z0-9_.-]*+)[ \t]*+:(?:[ \t]++((?:.*[^ \t\n])?))?[ \t]*$")
NESTED_KEY = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*[ \t]*:(?:[ \t]|$)")
BLOCK_HEADER = re.compile(r"^([|>])([+-]?)$")
SEQUENCE_ITEM = re.compile(r"^-(?:[ \t]++(.*))?$")
DOUBLE_QUOTED = re.compile(r'^"((?:[^"\\]|\\.)*)"(?:[ \t]+#.*)?$', re.DOTALL)
SINGLE_QUOTED = re.compile(r"^'((?:[^']|'')*)'(?:[ \t]+#.*)?$", re.DOTALL)
# A plain item after a blank may start with any character but a comma or a bracket, and may be empty, for its caller to
# refuse as YAML does.
FLOW_ITEM = re.compile(
    r"""[ \t]*+(?:"((?:[^"\\]|\\.)*)"|'((?:[^']|'')*)'"""
    r"""|((?:[^,\[\]{}"'# \t]|(?<=[ \t]))(?:[^,\[\]{}]*[^,\[\]{} \t])?))[ \t]*+(,|$)"""
)
COMMENT = re.compile(r"(?<![ \t])[ \t]++#.*$")
# YAML's blanks, a space and a tab: the only characters it takes for indentation, for separation, or around a folded
# line. Every other character str.strip takes off, such as U+00A0 or U+3000, is text to YAML.
BLANKS = " \t"
# YAML's spellings of no value where nothing quotes them, which `value` gives as the text they are written as.
YAML_NULLS = ("~", "null", "Null", "NULL")
# A quoted scalar from its opening quote to its closing one, by quote: a backslash escapes the next character in a
# double-quoted scalar, and `''` is a quote in a single-quoted one.
QUOTED_SPAN = {'"': re.compile(r'"(?:[^"\\]|\\.)*"', re.DOTALL), "'": re.compile(r"'(?:[^']|'')*'")}
# The code points YAML 1.2 allows in a stream (its c-printable production) beside the tab, LF, and CR, as inclusive
# ranges: every other is a C0 control, DEL, a C1 control but the next line (U+0085), a surrogate, or U+FFFE or U+FFFF.
PRINTABLE_RANGES = ((0x20, 0x7E), (0x85, 0x85), (0xA0, 0xD7FF), (0xE000, 0xFFFD), (0x10000, 0x10FFFF))
# Where a comment starts on a line of a plain value stripped of its indentation.
COMMENT_START = re.compile(r"(?:^|[ \t])#")
# A colon YAML reads as a mapping indicator: one followed by whitespace, or ending the value. Any character
# str.isspace takes counts as whitespace here, U+0085 and U+2028 among them, which YAML reads as a line break: one
# YAML reads as text, such as U+00A0, is refused too rather than read more loosely than before.
MAPPING_INDICATOR = re.compile(r":(?:\s|$)")
# The indicators a plain value may not start with when whitespace or its end follows: a block sequence entry, an
# explicit mapping key, and a mapping value. Whitespace is any character str.isspace takes, as above.
PLAIN_INDICATORS = re.compile(r"^[-?:](?:\s|$)")
# What else a plain value may not start with, beside UNSUPPORTED's indicators, and why.
PLAIN_FIRST = {
    ",": "a flow indicator",
    "]": "a flow indicator",
    "}": "a flow indicator",
    "[": "a flow sequence that does not start on its key's line",
    "|": "a block scalar that does not start on its key's line",
    ">": "a block scalar that does not start on its key's line",
}
UNSUPPORTED = {
    "{": "a flow mapping",
    "&": "an anchor",
    "*": "an alias",
    "!": "a tag",
    "%": "a directive",
    "@": "a reserved indicator",
    "`": "a reserved indicator",
}


class FrontmatterError(ValueError):
    """The frontmatter, or the value of a key that was read, is not in a form this reader supports."""


class LoneCarriageReturnError(FrontmatterError):
    """A frontmatter line, either delimiter included, a carriage return alone ends: `line` is its number, from 1."""

    def __init__(self, line: int) -> None:
        super().__init__(
            f"frontmatter line {line} ends with a carriage return alone, which Codex does not read as a line break; "
            "end the line with LF or CRLF"
        )
        self.line = line


# What the functions CONTENT_READERS names, and a `Frontmatter`'s readers, raise on bad content.
CONTENT_ERRORS: tuple[type[Exception], ...] = (FrontmatterError,)
# The functions that raise CONTENT_ERRORS on content.
CONTENT_READERS = (
    "document_lines",
    "split",
    "parse",
    "read",
    "split_entries",
    "written_grants",
    "allowed_entries",
    "allowed_grants",
)


def document_text(path: Path) -> str:
    """A Markdown file's text as written, decoded as UTF-8 with an optional byte-order mark, as `read` decodes it:
    never through `Path.read_text`, whose universal newlines turn a lone carriage return into a line feed before
    `document_lines` could refuse it. A file that cannot be read raises its OSError, and one that is not UTF-8 its
    UnicodeDecodeError, as `Path.read_text` raises them."""
    return path.read_bytes().decode("utf-8-sig")


def document_lines(text: str) -> DocumentLines:
    """A document's lines, each without its break, split where YAML 1.2 and CommonMark break a line, at CR, LF, and
    CRLF, as `text_lines` splits them; FrontmatterError when a line of its frontmatter, either delimiter included, ends
    with a carriage return alone, which YAML and Claude Code read as a break and Codex does not. A document whose
    frontmatter is never closed, or has none, has none for any runtime, and a lone carriage return in its body is
    CommonMark's break, so neither is refused here. The refusal is a LoneCarriageReturnError, naming the line."""
    lines, breaks = lines_and_breaks(text)
    try:
        found = _delimited(lines)
    except FrontmatterError:
        found = None  # split refuses it, as it refuses a frontmatter never closed.
    if found is not None:
        for number, end in enumerate(breaks[: found[1]], start=1):
            if end == "\r":
                raise LoneCarriageReturnError(number)
    return DocumentLines(lines)


def split(lines: DocumentLines) -> tuple[list[str], int] | None:
    """The frontmatter lines and the index of the first body line, or None when there is no frontmatter."""
    return _delimited(lines)


def _delimited(lines: list[str]) -> tuple[list[str], int] | None:
    """The frontmatter lines and the index of the first body line of `lines`, or None when there is no frontmatter."""
    if not lines or not is_delimiter(lines[0], 1):
        return None
    for index in range(1, len(lines)):
        if is_delimiter(lines[index], index + 1):
            return lines[1:index], index + 1
    raise FrontmatterError("frontmatter is not closed")


def is_delimiter(line: str, number: int) -> bool:
    """Whether line `number` is the `---` that opens or closes frontmatter: as YAML reads a document marker, `---`
    followed by nothing but YAML's whitespace, a space or a tab, before the line's end, a CR included. Any other
    character makes the line no delimiter, such as U+2028, which YAML reads as text, but a character YAML forbids in
    a stream, on a line that would otherwise be one, is refused as on any other frontmatter line."""
    if not line.startswith(DELIMITER):
        return False
    rest = line[len(DELIMITER) :].rstrip("\r")
    if not rest.strip(" \t"):
        return True
    forbidden = non_printable(rest)
    if forbidden is not None and all(character in " \t" or non_printable(character) for character in rest):
        raise FrontmatterError(
            f"frontmatter delimiter on line {number} holds U+{ord(forbidden):04X}, which YAML forbids"
        )
    return False


class Frontmatter:
    """The top-level keys of one frontmatter block; each value is parsed only when it is read."""

    def __init__(self, lines: list[str]) -> None:
        self._raw: dict[str, tuple[str, list[str]]] = {}
        self._duplicates: set[str] = set()
        current: list[str] | None = None
        for number, line in enumerate(lines, start=1):
            line = line.rstrip("\r")
            if found := non_printable(line):
                raise FrontmatterError(f"frontmatter line {number} holds U+{ord(found):04X}, which YAML forbids")
            if line.startswith("\t") and line.strip(BLANKS):
                raise FrontmatterError(f"frontmatter line {number} is indented with a tab, which YAML forbids")
            if not line.strip(BLANKS) or line[0] in BLANKS or line.startswith("-"):
                if current is None:
                    if line.strip(BLANKS):
                        raise FrontmatterError(f"frontmatter line {number} belongs to no key")
                    continue
                current.append(line)
                continue
            if line.startswith("#"):
                if current is not None:
                    current.append(line)  # it may end a scalar, which the value's reader checks
                continue
            match = KEY.match(line)
            if match is None:
                raise FrontmatterError(f"frontmatter line {number} is not a 'key: value' line")
            key = match.group(1)
            if key in self._raw:
                self._duplicates.add(key)
            current = []
            self._raw[key] = (match.group(2) or "", current)

    def __contains__(self, key: object) -> bool:
        return key in self._raw

    def keys(self) -> list[str]:
        return list(self._raw)

    def repeats(self, key: str) -> bool:
        """Whether the block writes `key` on more than one key line, the refusal `value` and `lines` raise for it, told
        apart from every other refusal without reading a value."""
        return key in self._duplicates

    def value(self, key: str) -> Value:
        """The key's value, or None when the key is absent or empty."""
        if key in self._duplicates:
            raise FrontmatterError(f"{key} appears more than once")
        if key not in self._raw:
            return None
        inline, following = self._raw[key]
        try:
            return _value(inline, following)
        except FrontmatterError as exc:
            raise FrontmatterError(f"{key}: {exc}") from None

    def value_unless_null(self, key: str) -> Value:
        """The key's value as `value` gives it, but None for YAML's null too, which a runtime reads as it reads a key
        left out: an agent whose `tools` is null inherits every tool. A quoted null is text, as is a block scalar's."""
        value = self.value(key)
        if not isinstance(value, str):
            return value
        inline, following = self._raw[key]
        written = [
            line for line in (inline, *following) if line.strip(BLANKS) and not line.lstrip(BLANKS).startswith("#")
        ]
        return None if len(written) == 1 and is_null(written[0]) else value

    def lines(self, key: str) -> list[str] | None:
        """The lines below the key's own, as written, or None when the key is absent: the text of a structured value
        this reader does not interpret, such as an agent's hooks, for a caller that reads only what it needs of it."""
        if key in self._duplicates:
            raise FrontmatterError(f"{key} appears more than once")
        return list(self._raw[key][1]) if key in self._raw else None

    def string(self, key: str) -> str | None:
        """The key's value, which must not be a sequence, or None when the key is absent or empty."""
        value = self.value(key)
        if isinstance(value, list):
            raise FrontmatterError(f"{key} must be a single value, not a list")
        return value

    def string_unless_null(self, key: str) -> str | None:
        """The key's value as `string` gives it, but None for YAML's null too, as `value_unless_null` reads one."""
        value = self.string(key)
        return None if self.value_unless_null(key) is None else value

    def user_only(self) -> bool:
        """Whether a SKILL.md's frontmatter lets only the user start the skill: its disable-model-invocation is true,
        ignoring case, as the deployer writes it into each runtime adapter."""
        return user_only_value(self.string(USER_ONLY_KEY))


def is_null(written: str) -> bool:
    """Whether a value written on one line, given as written with any comment after it, is YAML's null, which a quoted
    one is not."""
    return COMMENT.sub("", written).strip(BLANKS) in YAML_NULLS


def non_printable(line: str) -> str | None:
    """The first character of a frontmatter line that YAML 1.2 allows nowhere in a stream, or None: any but the tab,
    LF, CR, and the code points PRINTABLE_RANGES holds."""
    return next(
        (
            character
            for character in line
            if character not in "\t\n\r" and not any(low <= ord(character) <= high for low, high in PRINTABLE_RANGES)
        ),
        None,
    )


def user_only_value(value: object) -> bool:
    """Whether a value of USER_ONLY_KEY lets only the user start the skill: true, ignoring case and the space around it,
    as the deployer writes it into each runtime adapter. A reader of another frontmatter reader's values reads the key
    through this, so the two never disagree."""
    return isinstance(value, str) and value.strip().casefold() == "true"


def parse(text: str) -> Frontmatter:
    """The frontmatter of a Markdown document; an empty one when the document has none."""
    found = split(document_lines(text))
    return Frontmatter(found[0] if found else [])


def read(path: Path) -> Frontmatter:
    """The frontmatter of a UTF-8 Markdown file, which must have one; a file that cannot be read or decoded, such as
    a directory in its place, raises FrontmatterError too."""
    try:
        text = document_text(path)
    except OSError as error:
        raise FrontmatterError(f"{path} cannot be read: {error.strerror or error}") from error
    except UnicodeError as error:
        raise FrontmatterError(f"{path} is not UTF-8: {error}") from error
    found = split(document_lines(text))
    if found is None:
        raise FrontmatterError("no frontmatter")
    return Frontmatter(found[0])


@dataclass(frozen=True)
class _ScannedEntry:
    """One entry of an allowed-tools text, with where it starts and ends."""

    name: str
    pattern: str | None
    start: int
    end: int


def _scanned_entries(text: str) -> list[_ScannedEntry]:
    """The entries of one allowed-tools text, in order, each with its span: the one scan split_entries and
    written_grants share, so the lenient and the strict reader split a text at the same places."""
    entries: list[_ScannedEntry] = []
    position = 0
    while (name := ENTRY_NAME.search(text, position)) is not None:
        position = name.end()
        if not text.startswith("(", position):
            if name.group(0) == EVERY_TOOL and not _stands_alone(text, name.start(), position):
                continue
            entries.append(_ScannedEntry(name.group(0), None, name.start(), position))
            continue
        end = _pattern_end(name.group(0), text, position)
        entries.append(_ScannedEntry(name.group(0), text[position + 1 : end - 1], name.start(), end))
        position = end
    return entries


def _pattern_end(name: str, text: str, start: int) -> int:
    """Where the pattern that the parenthesis at `start` opens ends, past the one that closes it."""
    end = _closed_at(text, start, PARENTHESIS)
    if end != _closed_at(text, start, BARE_PARENTHESIS):
        # No runtime's page says how it reads one, and either reading may take the entries after the pattern into it.
        raise FrontmatterError(
            f"a quoted or escaped parenthesis changes where the pattern of {name} ends; take it, or the quote, out of "
            "the pattern"
        )
    if end is None:
        raise FrontmatterError(f"leaves the pattern of {name} open; close its parenthesis")
    return end


def _closed_at(text: str, start: int, parts: re.Pattern[str]) -> int | None:
    """Where the parenthesis at `start` is closed, counting each one `parts` finds alone; None when it never is."""
    depth = 0
    for part in parts.finditer(text, start):
        depth += {"(": 1, ")": -1}.get(part.group(0), 0)
        if depth == 0:
            return part.end()
    return None


def _stands_alone(text: str, start: int, end: int) -> bool:
    """Whether nothing but a separator, or the text's own end, touches either end of a span."""
    return all(
        not beside or ENTRY_SEPARATOR.match(beside) for beside in (text[max(start - 1, 0) : start], text[end : end + 1])
    )


def split_entries(text: str) -> list[tuple[str, str | None]]:
    """The entries of one allowed-tools text: each tool name, and the pattern its parentheses hold.

    A pattern ends at the parenthesis that closes its opening one, so `Bash(a), PowerShell(a)` is two entries and
    `Bash(echo $(date))` one. A `*` is an entry, which names every tool, only when it is all that stands between two
    separators; one that touches other text is part of that name, as in `github/*`. Between entries, separators,
    quotes, and stray text are skipped. Raises FrontmatterError, naming the entry, for a pattern left open, and for one
    that ends elsewhere when the parentheses its quotes hold or a backslash escapes are not counted, so no grant
    written after it goes unread. A quote nothing closes quotes nothing.
    """
    return [(entry.name, entry.pattern) for entry in _scanned_entries(text)]


def written_grants(value: str | list[str]) -> list[str]:
    """The grants of a tool list read strictly, once each, in the order written: a text a person typed, as for a
    command-line option, or a value whose every entry a reader must account for, as an agent definition's tools.
    Each text, or each item of a list, splits where split_entries splits a skill's allowed-tools, so a comma inside
    a pattern stays in it, as in `Agent(worker, researcher)`. Unlike split_entries, which reads what a runtime reads,
    it raises FrontmatterError, naming what it found, for any text between entries other than commas and whitespace,
    two entries with no comma or space between them, and a pattern left open, so no text it cannot read is skipped or
    taken for a grant. A value that names no tool gives no grant."""
    texts = value if isinstance(value, list) else [value]
    return list(dict.fromkeys(grant for text in texts for grant in _strict_grants(text)))


def _strict_grants(text: str) -> list[str]:
    """The grants of one text, as written_grants reads it."""
    entries = _scanned_entries(text)
    if not entries:
        if stray := text.strip(", \t\n"):
            raise FrontmatterError(f"holds text that is no entry: {stray!r}")
        return []
    ends = [0, *(entry.end for entry in entries)]
    for previous, entry, gap_start in zip([None, *entries], entries, ends, strict=False):
        gap = text[gap_start : entry.start]
        stray = gap.strip(", \t\n")
        if stray:
            raise FrontmatterError(f"holds text that is no entry: {stray!r}")
        if previous is not None and not gap:
            first, second = entry_text(previous.name, previous.pattern), entry_text(entry.name, entry.pattern)
            raise FrontmatterError(f"puts no comma or space between {first} and {second}")
        if not WRITTEN_NAME.fullmatch(entry.name):
            raise FrontmatterError(f"holds text that is no entry: {entry.name!r}")
    stray = text[entries[-1].end :].strip(", \t\n")
    if stray:
        raise FrontmatterError(f"holds text that is no entry: {stray!r}")
    return [entry_text(entry.name, entry.pattern) for entry in entries]


def allowed_entries(value: Value) -> list[tuple[str, str | None]]:
    """Each entry of an allowed-tools value, as its tool name and its pattern, or None for a bare tool name, once
    each, in the order written: each item of a list, and each entry of a scalar, whether commas, spaces, or the lines
    of a block scalar separate them, since Claude Code reads each of those forms as the same grants. This is the one
    reader of a grant list, so no reader splits a scalar its own way or takes it for one grant."""
    if value is None:
        return []
    texts = value if isinstance(value, list) else [value]
    return list(dict.fromkeys(entry for text in texts for entry in split_entries(text)))


def entry_text(name: str, pattern: str | None) -> str:
    """An entry as allowed-tools writes it: the tool name, and its pattern in parentheses."""
    return name if pattern is None else f"{name}({pattern})"


def allowed_grants(value: Value) -> list[str]:
    """Each entry of an allowed-tools value as allowed-tools writes it, read by allowed_entries."""
    return [entry_text(name, pattern) for name, pattern in allowed_entries(value)]


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _trim(lines: list[str]) -> list[str]:
    end = len(lines)
    while end and not lines[end - 1].strip(BLANKS):
        end -= 1
    return lines[:end]


def _fold(lines: list[str], *, block: bool = False) -> str:
    """Join lines as YAML folds them: a line break between two lines of text becomes a space, and each empty line a
    newline. A line is empty, and loses the blanks around its text, by YAML's blanks alone. With `block`, as a folded
    block scalar's lines, a line keeps its trailing spaces and tabs, which are its content, and each empty line before
    the first text is a newline too; a plain or quoted scalar's lines start at its text."""
    text, blanks, started = "", 0, False
    for line in lines:
        if not line.strip(BLANKS):
            blanks += 1
            continue
        if started:
            text += "\n" * blanks if blanks else " "
        elif block:
            text += "\n" * blanks
        text += line.lstrip(BLANKS) if block else line.strip(BLANKS)
        blanks, started = 0, True
    return text


def _value(inline: str, following: list[str]) -> Value:
    if inline.startswith("#"):
        inline = ""
    header = COMMENT.sub("", inline)
    block = BLOCK_HEADER.match(header)
    if block:
        return _block_scalar(block.group(1), block.group(2), _before_column_comment(following))
    if inline.startswith(("|", ">")):
        raise FrontmatterError("a block scalar with an indentation indicator is not supported")
    if not inline:
        # A comment line between a sequence's items, or a nested mapping's lines, is no part of either.
        lines = [line for line in following if line.strip(BLANKS) and not _comment_line(line)]
        if not lines:
            return None
        if all(SEQUENCE_ITEM.match(line.strip(BLANKS)) for line in lines):
            return _block_sequence(lines)
        if NESTED_KEY.match(lines[0].strip(BLANKS)) or any(SEQUENCE_ITEM.match(line.strip(BLANKS)) for line in lines):
            raise FrontmatterError("a nested mapping is not supported")
    content = _scalar_lines(inline, following)
    if inline.startswith("["):
        if len(content) > 1:
            raise FrontmatterError("a flow sequence must be on one line")
        return _flow_sequence(inline)
    if content[0].strip(BLANKS).startswith(('"', "'")):
        # A line after the closing quote is a comment's only where its `#` follows YAML's blanks.
        for line in content[_closing_line(content) + 1 :]:
            _comment_line(line)
        return _scalar(_fold(content))
    return _plain_lines(content)


def _before_column_comment(following: list[str]) -> list[str]:
    """A block scalar's lines before a comment line at column 0, which ends it; refused when lines follow that
    comment, since they then belong to no key."""
    for index, line in enumerate(following):
        if line.startswith("#"):
            if any(rest.strip(BLANKS) for rest in following[index + 1 :]):
                raise FrontmatterError(
                    "a comment at column 0 ends a block scalar, so the lines after it belong to no key"
                )
            return following[:index]
    return following


def _scalar_lines(inline: str, following: list[str]) -> list[str]:
    """A scalar's lines, from the first that holds it to the last before a comment line at column 0, which ends it.
    A comment line before the scalar starts is no part of it; lines after the one that ends it are refused, since
    they then belong to no key."""
    lines = [inline] if inline else []
    for index, line in enumerate(following):
        if not lines:
            if line.strip(BLANKS) and not _comment_line(line):
                lines.append(line)
        elif line.startswith("#"):
            if any(rest.strip(BLANKS) for rest in following[index + 1 :]):
                raise FrontmatterError("a comment at column 0 ends the value, so the lines after it belong to no key")
            break
        else:
            lines.append(line)
    return _trim(lines)


def _closing_line(content: list[str]) -> int:
    """The index of the line a quoted scalar's closing quote stands on, read as YAML reads the quotes: a backslash
    escapes the next character in a double-quoted scalar, and `''` is a quote in a single-quoted one; the last line
    when no quote closes it."""
    text = "\n".join(content)
    start = text.index(content[0].strip(BLANKS)[0])
    closed = QUOTED_SPAN[text[start]].match(text, start)
    return len(content) - 1 if closed is None else text.count("\n", 0, closed.end())


def _comment_line(line: str) -> bool:
    """Whether a line is a comment line: its `#` follows nothing but YAML's blanks, spaces and tabs. A line whose `#`
    follows any other blank, such as U+00A0 or U+2003, which YAML reads as the start of a value rather than a comment,
    is refused, since the reader does not read such a value."""
    if line.lstrip(" \t").startswith("#"):
        return True
    if line.strip().startswith("#"):
        raise FrontmatterError("a `#` after a blank YAML reads as text, not a comment, is not supported")
    return False


def _plain_lines(lines: list[str]) -> str:
    """A plain scalar on one line or continued on indented ones, folded, without the comment that ends it; refused
    when it goes on after that comment."""
    kept = []
    for index, line in enumerate(lines):
        if line.strip().startswith("#"):
            _comment_line(line)  # refuses a `#` after a blank YAML reads as text
        text = line.strip(BLANKS)
        comment = COMMENT_START.search(text)
        if comment is None:
            kept.append(text)
            continue
        if any(rest.strip(BLANKS) for rest in lines[index + 1 :]):
            raise FrontmatterError("a comment ends a plain value, so the lines after it belong to no key")
        kept.append(text[: comment.start()])
        break
    return _plain(_fold(kept))


def _plain(text: str) -> str:
    """A plain scalar, refused when YAML would read it as something other than a scalar or not at all, or when it
    starts with a blank YAML reads as text, such as U+00A0, which str.strip would take for indentation or separation
    before an indicator."""
    if text[:1].isspace():
        raise FrontmatterError(
            f"a plain value starting with U+{ord(text[0]):04X}, a blank YAML reads as text, is not supported"
        )
    if text[:1] in UNSUPPORTED:
        raise FrontmatterError(f"{UNSUPPORTED[text[0]]} is not supported")
    if text[:1] in PLAIN_FIRST:
        raise FrontmatterError(f"a plain value starting with {text[0]!r}, {PLAIN_FIRST[text[0]]}, is not supported")
    if PLAIN_INDICATORS.match(text):
        raise FrontmatterError(f"a plain value starting with {text[0]!r} and a space is not a scalar; quote it")
    if MAPPING_INDICATOR.search(text):
        raise FrontmatterError("a plain value holding ': ' or ending in ':' is a mapping; quote it")
    return text


def _scalar(text: str) -> str:
    """A one-line plain, double-quoted, or single-quoted scalar."""
    if text[:1] in UNSUPPORTED:
        raise FrontmatterError(f"{UNSUPPORTED[text[0]]} is not supported")
    if text.startswith('"'):
        match = DOUBLE_QUOTED.match(text)
        if match is None:
            raise FrontmatterError("a double-quoted value is not closed")
        try:
            # The match holds no unescaped quote, so the text decoded is one JSON string, which decodes to a str.
            decoded: str = json_reader.loads('"' + match.group(1).replace("\t", "\\t") + '"')
        except json_reader.CONTENT_ERRORS:
            raise FrontmatterError("a double-quoted value uses an escape this reader does not support") from None
        return decoded
    if text.startswith("'"):
        match = SINGLE_QUOTED.match(text)
        if match is None:
            raise FrontmatterError("a single-quoted value is not closed")
        return match.group(1).replace("''", "'")
    return _plain(COMMENT.sub("", text).strip(BLANKS))


def _block_scalar(style: str, chomping: str, following: list[str]) -> str:
    content = _trim(following)
    trailing = len(following) - len(content)
    first = next((line for line in content if line.strip(BLANKS)), None)
    if first is None:
        return "\n" * trailing if chomping == "+" else ""
    indent = _indent(first)
    if indent == 0:
        raise FrontmatterError("a block scalar must be indented")
    body = []
    for line in content:
        if not line.strip(BLANKS):
            body.append("")
        elif _indent(line) < indent:
            raise FrontmatterError("a block scalar line is less indented than its first line")
        else:
            body.append(line[indent:])
    if style == ">":
        if any(line[:1] in (" ", "\t") for line in body):
            raise FrontmatterError("a folded block scalar with more-indented lines is not supported")
        text = _fold(body, block=True)
    else:
        text = "\n".join(body)
    if chomping == "-":
        return text
    if chomping == "+":
        return text + "\n" + "\n" * trailing
    return text + "\n"


def _block_sequence(lines: list[str]) -> list[str]:
    indents = {_indent(line) for line in lines}
    if len(indents) != 1:
        raise FrontmatterError("a block sequence's items must be indented alike")
    items = []
    for line in lines:
        if line[_indent(line)] == "\t":
            raise FrontmatterError("a block sequence item is indented with a tab, which YAML forbids")
        match = SEQUENCE_ITEM.match(line.strip(BLANKS))
        if match is None:
            raise FrontmatterError("a block sequence item must start with '-'")
        item = (match.group(1) or "").strip(BLANKS)
        if not item or NESTED_KEY.match(item) or item.startswith(("[", "-")):
            raise FrontmatterError("a block sequence item must be a one-line scalar")
        items.append(_scalar(item))
    return items


def _flow_sequence(text: str) -> list[str]:
    body = COMMENT.sub("", text)
    if not body.endswith("]"):
        raise FrontmatterError("a flow sequence is not closed")
    inner, position, items = body[1:-1], 0, []
    while inner[position:].strip(BLANKS):
        match = FLOW_ITEM.match(inner, position)
        if match is None:
            raise FrontmatterError("a flow sequence item is not a scalar")
        double, single, plain, separator = match.groups()
        if double is not None:
            items.append(_scalar(f'"{double}"'))
        elif single is not None:
            items.append(single.replace("''", "'"))
        else:
            items.append(_plain(plain.strip(BLANKS)))
        position = match.end()
        if not separator:
            break
    if inner[position:].strip(BLANKS):
        raise FrontmatterError("a flow sequence item is not a scalar")
    return items
