"""Region layout checks no Roslyn analyzer offers, and the analyzer configuration for the rest of the C# layout rules.

    check  --repo-root R --file-list LIST [--fix]                  check (and fix) #region / #endregion layout
    config --repo-root R --file-list LIST [--apply]                report (and add) the layout analyzer configuration

`check` enforces the rules that StyleCop, Roslynator, and the IDE rules do not:

    region-scope            #endregion must close in the brace scope its #region opened in (report only)
    endregion-description   #endregion takes no trailing text (Roslynator RCS1189 enforces the opposite)
    region-spacing          exactly one blank line between an #endregion and a directly following #region
    endregion-brace-spacing no blank line between an #endregion and a directly following closing brace

It prints `VIOLATION <file> <line> <severity> <rule> <message>` per violation, `FIXED <file> <line> <rule>` per fix with
--fix (preserving line endings, BOM, and encoding), `UNREADABLE <file> <reason>` per listed file it cannot read, such as
one another process holds open without sharing it, or whose byte order mark names an encoding its bytes are not in,
which it neither checks nor fixes before going on to the next file, and `SUMMARY <violations> <files> <rules>`. Every
line of either command is tab separated, and each value it holds, and a FAILED line's reason, is flattened by
ejryan89-skill-core's `fact_line` or `flat_text`, so a tab, a control character, or a line break in a file name prints
as a space and one fact stays one line.

`config` prints one `SETTING <key> <wanted> <state>` per analyzer setting (state: present, missing, or other:<value>),
judged as the listed files see it; whether the solution references the package the rules run from is
msbuild_packages.py's, which starts MSBuild, so neither command here starts a program. A setting is read as the compiler
reads it: from the .editorconfig files above the file, nearest last, up to the repository root or the first whose
preamble, the lines before its first section, sets `root = true`; and below them from the global analyzer configs, the
nearest `.globalconfig` at or above the file's project folder within the repository and any .editorconfig whose preamble
sets `is_global` to any value, each giving its preamble to every file and a section only to the file whose absolute path
it names, the higher `global_level` winning, read as .NET's int.TryParse reads it, an optional sign and ASCII digits
within a 32-bit integer (100 for a `.globalconfig` that sets none or another value, 0 for any other file) and a key two
files at one level both set left unset. Keys, and the values compared, are lowered as the compiler lowers them, one
character for one, never by Unicode case folding. A section applies to the files the compiler applies it to, which
differs from the EditorConfig specification: `**/` needs a folder, `?` and `[!x]` match a `/` too, braces always hold a
choice, one option included, and a name the compiler cannot read, such as one with an unclosed bracket or brace, applies
to no file. Limits: a global config a project names in `GlobalAnalyzerConfigFiles` is not read; and in a section's name,
a letter or digit escaped inside a bracket, as in `[\\d]`, is read as itself, where .NET reads some as a class, a
character beyond 16 bits counts as one, where .NET counts two, and a bracket that opens with a `]` takes the text up to
the next `]` as written, so `[]?]` holds a `?`, where .NET holds the `.` the compiler makes of it.

With --apply it adds only the missing settings, as a `[*.cs]` section placed first in the outermost .editorconfig that
applies, so every existing section, and every value a global config sets, still holds, and prints `ADDED <.editorconfig>
<key> <value>`, or `UNREADABLE <.editorconfig> <reason>` for one whose byte order mark names an encoding its bytes are
not in, to which it adds nothing, so its settings stay missing; it never changes a value the repository already sets.
Where no ordinary .editorconfig applies and the root's is a global config, whose sections each name one file, it adds
nothing there and prints `REFUSED <.editorconfig> <reason>`. A setting still missing, because --apply was not given or
could not write it, is a finding; another value is not, since it is the repository's choice.

Both act only inside the repository. Each reads a FILE_LIST entry only when it lies inside the repository root, judged
from its text before anything touches it and then by its links: an absolute entry, one whose `..` segments leave the
root, one written as a network share or a device, one with a segment Windows reserves as a device, such as `Con.cs`, on
every platform, and one a symbolic link or junction on its way, its own name included, leads out of the root, or whose
`..` climbs above the root once the links before it are followed, as after a link to the root itself, prints `REFUSED
<entry> <reason>` and is never read, checked, or fixed, and `config` fails when no entry is left. A project file in the
folder of a listed file, or the nearest folder above it holding one, that is a link leading out of the root is never
stat or read: `config` fails naming it, as for a project it cannot examine, and so does an `.editorconfig` or
`.globalconfig` it reads for the settings that is such a link, though the compiler reads one through the link. A link is
judged from each name's own metadata and each link's text (ejryan89-skill-core's `folder_walk.followed_inside`), so
nothing outside the root is touched to decide, and a link whose target stays inside the root is read through. Limits: a
FILE_LIST entry holding a `..` is judged both by its text, as Windows opens it, and as written, taking each `..` after
following the link before it, as Linux and macOS open it, on every platform, so one that either reading leads out of the
root through a link is refused wherever it runs; a link whose absolute target names a place inside the root through
another spelling of it, such as macOS's /tmp for /private/tmp, is refused, though it leads inside; and the look at a
path's links and its read are two steps, so a name replaced by a link between them is read through, and a hard link,
being the file itself, is read as a file of the repository wherever its other names lie. Neither writes a file that is
read-only, or one that is a symbolic link or a Windows junction or lies below one inside the repository, since the write
would land wherever the link points. Each judges and reads every file it would write before it writes any, so a refusal
never stops it part way: `check --fix` prints `REFUSED <file> <reason>` for each file with a fix pending that is a link,
lies below one, or is read-only, checks it unfixed, and fixes the rest, and `config --apply` prints `REFUSED
<.editorconfig> <reason>`, adds nothing there, and adds the rest, leaving that setting missing. Each replaces a file it
writes whole, keeping its encoding, byte order mark, and permissions, so a write that fails part way leaves the file as
it was.

Each compares a file with the bytes it read just before replacing it. One another program saved, removed, or made a link
since is left as it then is and is `REFUSED` too, and the run goes on with the rest; `check --fix` prints no `VIOLATION`
for it, since what it read is gone. No lock is taken, so a save between that comparison and the replace is lost.

A failure, such as a listed entry that names no regular file, a FILE_LIST or analyzer configuration it cannot read, or a
write that fails, prints `FAILED <reason>` as the last line; a listed file it cannot read is UNREADABLE instead, and the
run goes on. A write that fails after the checks, such as a full disk, a folder the script may not create a file in, or
a file another process holds, made read-only, or replaced with a folder since, ends the run there: the `FIXED` or
`ADDED` lines before the `FAILED` line name changes already written, and the files after it are unchanged.

Exit status:
  0  check left no VIOLATION, UNREADABLE, or REFUSED line; config left no setting missing and no FILE_LIST entry or
     .editorconfig REFUSED
  1  findings: a VIOLATION remains, a file was UNREADABLE, a setting is still missing, or a FILE_LIST entry or an
     .editorconfig was REFUSED; or a last line FAILED <reason>
  2  a usage error
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import functools
import os
import re
import stat
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

sys.path.insert(0, str(Path(__file__).resolve().parent))

import nesting_depth
import whole_number
from analyzer_config import ANALYZER_CONFIG_BREAKS, analyzer_config_lines, is_section_header, read_line, roslyn_lower
from atomic_file import TRACKED_FILE_MODE, replace_bytes
from dotnet_format_targets import (
    Failed as TargetsFailed,
)
from dotnet_format_targets import (
    given_folder,
    inside_root,
    owning_projects,
    read_file_list,
    write_refusal,
)
from dotnet_solution import FileRefused, decode_text
from flat_text import fact_line, flat_text
from text_lines import text_lines
from tree_reader import TreeReader, TreeRefused

DIRECTIVE = re.compile(r"[ \t]*#[ \t]*([A-Za-z]+)")
GLOBAL_CONFIG = ".globalconfig"
# The global_level the compiler gives a global analyzer config that sets none: 100 for a file named .globalconfig.
NAMED_GLOBAL_LEVEL = 100
# A number as .NET's int.TryParse reads one, which the compiler reads a global_level and a section's numeric range with.
SIGNED_DIGITS = re.compile(r"([+-]?)([0-9]+)")
INT32_LIMIT = 1 << 31
# The layout rules the analyzers enforce; the dotnet-format section of docs/skills.md says which rule each covers.
SETTINGS = (
    ("insert_final_newline", "true"),
    ("dotnet_diagnostic.RCS0041.severity", "warning"),
    ("dotnet_diagnostic.RCS0010.severity", "warning"),
    ("dotnet_diagnostic.RCS0012.severity", "warning"),
    ("dotnet_diagnostic.RCS0063.severity", "warning"),
    ("dotnet_diagnostic.RCS0002.severity", "warning"),
    ("dotnet_diagnostic.RCS0005.severity", "warning"),
)
ACCEPTED = {"true": {"true"}, "warning": {"warning", "error"}}


# --------------------------------------------------------------------------------------------------- lexing


@dataclass
class Event:
    kind: str  # "open", "close", or "directive"
    line: int
    name: str = ""


@dataclass
class Scan:
    events: list[Event] = field(default_factory=list)
    continuation: set[int] = field(default_factory=set)  # lines that begin inside a string or comment


@dataclass
class CodeState:
    """One Lexer.code call's state, which an interpolation hole lexed inside it keeps apart."""

    hole: int  # the hole's closing brace count, or 0 outside a hole
    depth: int = 0  # braces opened inside the hole
    nesting: int = 0  # parentheses and brackets, for the format clause of a hole


class Lexer:
    """Find code braces and preprocessor directives, skipping comments, strings, and character literals.

    Handles regular, verbatim, interpolated, and raw (including multi-dollar interpolated) string literals, so
    braces and '#' inside them are never mistaken for code. It is hand-rolled by decision: skills use only the
    standard library, which has no C# lexer, so its edge cases are pinned by fixtures in test_csharp_layout.py.
    """

    def __init__(self, text: str) -> None:
        self.text = text
        self.i = 0
        self.line = 0
        self.scan = Scan()

    # Low-level helpers -------------------------------------------------------------------------------------

    def peek(self, offset: int = 0) -> str:
        index = self.i + offset
        return self.text[index] if index < len(self.text) else ""

    def newline(self, inside: bool) -> None:
        """Consume one line break; inside a token the next line is a continuation line."""
        self.i += 2 if self.text.startswith("\r\n", self.i) else 1
        self.line += 1
        if inside:
            self.scan.continuation.add(self.line)

    def at_newline(self) -> bool:
        return self.peek() in ("\r", "\n")

    def run_length(self, char: str) -> int:
        length = 0
        while self.peek(length) == char:
            length += 1
        return length

    # Code ------------------------------------------------------------------------------------------------

    def lex(self) -> Scan:
        self.code(hole=0)
        return self.scan

    def code(self, hole: int) -> None:
        """Lex code; inside an interpolation hole (hole = closing brace count) return after the hole closes."""
        state = CodeState(hole)
        line_start = hole == 0 and self.i == 0
        while self.i < len(self.text):
            char = self.peek()
            if self.at_newline():
                self.newline(inside=hole > 0)
                line_start = hole == 0
                continue
            if char in " \t\f\v":
                self.i += 1
                continue
            if char == "#" and line_start:
                self.directive()
                continue
            line_start = False
            if self.token(char, state):
                return

    def token(self, char: str, state: CodeState) -> bool:
        """Lex the token at char, past any line break, blank, or directive; return whether it closed the hole."""
        if char == "/" and self.peek(1) == "/":
            self.line_comment()
        elif char == "/" and self.peek(1) == "*":
            self.block_comment()
        elif char == "'":
            self.character()
        elif self.string_start():
            pass
        elif char in "([":
            state.nesting += 1
            self.i += 1
        elif char in ")]":
            state.nesting = max(0, state.nesting - 1)
            self.i += 1
        elif char in "{}":
            return self.brace(char, state)
        elif char == ":" and state.hole and state.depth == 0 and state.nesting == 0 and self.peek(1) != ":":
            self.format_clause(state.hole)
            return True
        elif char == ":" and self.peek(1) == ":":
            self.i += 2
        else:
            self.i += 1
        return False

    def brace(self, char: str, state: CodeState) -> bool:
        """Lex a brace: an event in code, a level in a hole, or the hole's closing run; return whether it closed it."""
        if char == "{":
            if state.hole:
                state.depth += 1
            else:
                self.scan.events.append(Event("open", self.line))
            self.i += 1
            return False
        if state.hole and state.depth == 0:
            self.i += min(state.hole, self.run_length("}"))
            return True
        if state.hole:
            state.depth -= 1
        else:
            self.scan.events.append(Event("close", self.line))
        self.i += 1
        return False

    def line_comment(self) -> None:
        while self.i < len(self.text) and not self.at_newline():
            self.i += 1

    def directive(self) -> None:
        start = self.i
        while self.i < len(self.text) and not self.at_newline():
            self.i += 1
        match = DIRECTIVE.match(self.text, start, self.i)
        self.scan.events.append(Event("directive", self.line, match.group(1) if match else ""))

    def block_comment(self) -> None:
        self.i += 2
        while self.i < len(self.text):
            if self.text.startswith("*/", self.i):
                self.i += 2
                return
            if self.at_newline():
                self.newline(inside=True)
            else:
                self.i += 1

    def character(self) -> None:
        self.i += 1
        while self.i < len(self.text) and not self.at_newline():
            char = self.peek()
            self.i += 2 if char == "\\" else 1
            if char == "'":
                return

    def format_clause(self, hole: int) -> None:
        """Skip an interpolation format clause, which is literal text up to the hole's closing brace."""
        while self.i < len(self.text) and self.peek() != "}":
            if self.at_newline():
                self.newline(inside=True)
            else:
                self.i += 1
        self.i += min(hole, self.run_length("}"))

    # Strings ---------------------------------------------------------------------------------------------

    def string_start(self) -> bool:
        """Lex a string literal starting here, if one does; return whether it did."""
        index = self.i
        dollars = 0
        verbatim = False
        while index < len(self.text) and self.text[index] in "$@":
            if self.text[index] == "$":
                dollars += 1
            elif verbatim:
                return False
            else:
                verbatim = True
            index += 1
        if index >= len(self.text) or self.text[index] != '"':
            return False
        self.i = index
        quotes = self.run_length('"')
        if not verbatim and quotes >= 3:
            self.i += quotes
            self.raw_string(quotes, dollars)
        elif not verbatim and quotes == 2:
            self.i += 2
        else:
            self.i += 1
            self.quoted_string(verbatim, interpolated=dollars > 0)
        return True

    def quoted_string(self, verbatim: bool, interpolated: bool) -> None:
        while self.i < len(self.text):
            char = self.peek()
            if self.at_newline():
                if not verbatim:
                    return
                self.newline(inside=True)
            elif char == "\\" and not verbatim:
                self.i += 2
            elif char == '"':
                if verbatim and self.peek(1) == '"':
                    self.i += 2
                    continue
                self.i += 1
                return
            elif interpolated and char in "{}" and self.peek(1) == char:
                self.i += 2
            elif interpolated and char == "{":
                self.i += 1
                self.code(hole=1)
            else:
                self.i += 1

    def raw_string(self, quotes: int, dollars: int) -> None:
        while self.i < len(self.text):
            char = self.peek()
            if self.at_newline():
                self.newline(inside=True)
            elif char == '"':
                run = self.run_length('"')
                self.i += run
                if run >= quotes:
                    return
            elif char == "{" and dollars:
                run = self.run_length("{")
                self.i += run
                if run >= dollars:
                    self.code(hole=dollars)
            else:
                self.i += 1


# ------------------------------------------------------------------------------------------------- checks


@dataclass(frozen=True)
class Violation:
    line: int  # zero-based
    severity: str
    rule: str
    message: str
    fixable: bool


def split_lines(text: str) -> list[str]:
    return text_lines(text, keepends=True)


def body(line: str) -> str:
    return line.rstrip("\r\n")


def scope_violations(scan: Scan) -> list[Violation]:
    """#endregion lines whose enclosing brace scope differs from their #region's, following the first #if branch."""
    scopes = [0]
    next_scope = 1
    regions: list[tuple[int, tuple[int, ...]]] = []
    conditionals: list[list[tuple[int, ...] | None]] = []
    found: list[Violation] = []
    for event in scan.events:
        if event.kind == "open":
            scopes.append(next_scope)
            next_scope += 1
        elif event.kind == "close":
            if len(scopes) > 1:
                scopes.pop()
        elif event.name == "region":
            regions.append((event.line, tuple(scopes)))
        elif event.name == "endregion" and regions:
            opened, opened_scopes = regions.pop()
            if opened_scopes != tuple(scopes):
                found.append(
                    Violation(
                        event.line,
                        "error",
                        "region-scope",
                        f"#endregion closes outside the brace scope where its #region (line {opened + 1}) was opened",
                        False,
                    )
                )
        elif event.name == "if":
            conditionals.append([tuple(scopes), None])
        elif event.name in ("elif", "else") and conditionals:
            if conditionals[-1][1] is None:
                conditionals[-1][1] = tuple(scopes)
            scopes = list(conditionals[-1][0] or (0,))
        elif event.name == "endif" and conditionals:
            started, first_branch = conditionals.pop()
            scopes = list(first_branch or started or (0,))
    return found


def following_blank_lines(lines: list[str], index: int, continuation: set[int]) -> tuple[int, int]:
    """The number of blank lines after line index, and the index of the next non-blank line (or len(lines))."""
    cursor = index + 1
    while cursor < len(lines) and cursor not in continuation and not body(lines[cursor]).strip():
        cursor += 1
    return cursor - index - 1, cursor


def check_text(text: str) -> list[Violation]:
    lines = split_lines(text)
    scan = Lexer(text).lex()
    directives = {event.line: event.name for event in scan.events if event.kind == "directive"}
    found = scope_violations(scan)
    for index, name in sorted(directives.items()):
        if name != "endregion":
            continue
        line = body(lines[index])
        keyword_end = line.index("endregion") + len("endregion")
        if line[keyword_end:].strip():
            found.append(
                Violation(
                    index,
                    "warning",
                    "endregion-description",
                    "#endregion must not have a description; remove the trailing text",
                    True,
                )
            )
        blanks, following = following_blank_lines(lines, index, scan.continuation)
        if following >= len(lines) or following in scan.continuation:
            continue
        if directives.get(following) == "region" and blanks != 1:
            found.append(
                Violation(
                    index,
                    "warning",
                    "region-spacing",
                    f"expected exactly 1 blank line between #endregion and the next #region, found {blanks}",
                    True,
                )
            )
        elif following not in directives and body(lines[following]).lstrip().startswith("}") and blanks:
            found.append(
                Violation(
                    index,
                    "warning",
                    "endregion-brace-spacing",
                    f"expected no blank lines between #endregion and the closing brace, found {blanks}",
                    True,
                )
            )
    return sorted(found, key=lambda violation: (violation.line, violation.rule))


def fix_text(text: str) -> tuple[str, list[Violation]]:
    """Apply the safe fixes, which only touch blank lines and #endregion's trailing text."""
    lines = split_lines(text)
    continuation = Lexer(text).lex().continuation
    fixed = [violation for violation in check_text(text) if violation.fixable]
    for violation in sorted(fixed, key=lambda violation: violation.line, reverse=True):
        index = violation.line
        line = lines[index]
        ending = line[len(body(line)) :]
        if violation.rule == "endregion-description":
            keyword_end = line.index("endregion") + len("endregion")
            lines[index] = line[:keyword_end] + ending
            continue
        # Bottom-up, so the lines and continuation set above this edit are still accurate.
        _, following = following_blank_lines(lines, index, continuation)
        lines[index + 1 : following] = [ending] * (1 if violation.rule == "region-spacing" else 0)
    return "".join(lines), fixed


# ------------------------------------------------------------------------------------------- file encoding


@dataclass(frozen=True)
class Source:
    text: str
    bom: bytes
    encoding: str
    data: bytes | None  # the bytes the text was read from, or None for a file that was not there


class ChangedSinceRead(Exception):
    """A file to write no longer holds what the run read, so writing it would drop what another program saved."""

    def __init__(self) -> None:
        super().__init__("it changed after this run read it, so it is left as it now is")


class Unreadable(ValueError):
    """A file that cannot be read, such as a directory in its place, or whose byte order mark names an encoding its
    bytes are not in; the message says why, or where the bytes stop."""


def read_source(reader: TreeReader, path: Path) -> Source:
    """`decode_source` of the file, read through `reader`. A file that cannot be read raises `Unreadable` too, and so
    does one `reader` refuses or does not read, such as one that is no regular file or is larger than its bound."""
    try:
        data = reader.contents(path)
    except (FileRefused, TreeRefused) as error:
        raise Unreadable(f"it cannot be read: {error.reason}") from None
    except OSError as error:
        raise Unreadable(f"it cannot be read: {error.strerror or error}") from None
    return decode_source(data)


def decode_source(data: bytes) -> Source:
    """Decode a file's bytes so that it can be written back byte-for-byte except where it was changed.

    A file with a byte order mark is decoded strictly in the encoding the mark names, and raises `Unreadable` when its
    bytes are not in it: reading it any other way would write it back changed."""
    for bom, encoding in ((b"\xef\xbb\xbf", "utf-8"), (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be")):
        if data.startswith(bom):
            try:
                return Source(data[len(bom) :].decode(encoding, errors="surrogatepass"), bom, encoding, data)
            except UnicodeDecodeError as error:
                raise Unreadable(
                    f"it starts with a {encoding.upper()} byte order mark, but byte {len(bom) + error.start} is not"
                    f" {encoding.upper()} text ({error.reason})"
                ) from None
    try:
        return Source(data.decode("utf-8"), b"", "utf-8", data)
    except UnicodeDecodeError:
        return Source(data.decode("latin-1"), b"", "latin-1", data)


def write_source(reader: TreeReader, path: Path, source: Source, text: str) -> None:
    """Replace `path` with `text` in the encoding and byte order mark it was read in, through ejryan89-skill-core's
    `atomic_file`, so a write that fails part way leaves the file as it was. The file keeps its permissions, and a new
    one, such as an .editorconfig the script adds, takes ejryan89-skill-core's `TRACKED_FILE_MODE`.

    Raises `ChangedSinceRead`, writing nothing, when `path` no longer holds the bytes `source` was read from, or is a
    link now. It is compared just before each try of the replace, since an editor takes no lock."""
    try:
        mode = stat.S_IMODE(reader.status(path).st_mode)
    except FileNotFoundError:
        mode = TRACKED_FILE_MODE
    except TreeRefused:
        raise ChangedSinceRead from None

    def unchanged() -> None:
        if bytes_now(reader, path) != source.data:
            raise ChangedSinceRead

    data = source.bom + text.encode(source.encoding, errors="surrogatepass")
    replace_bytes(path, data, mode=mode, check=unchanged)


def bytes_now(reader: TreeReader, path: Path) -> bytes | None:
    """The bytes of the file at `path`, or None when nothing is there. Raises `ChangedSinceRead` for a link, which the
    script never writes through, and the error that refused any other read, so a PermissionError is waited out."""
    try:
        if reader.is_link(path):
            raise ChangedSinceRead
        return reader.contents(path)
    except FileNotFoundError:
        return None
    except FileRefused as refused:
        raise refused.error or refused from None


class Failed(Exception):
    pass


def check_files(root: Path, listed: list[str], fix: bool, emit: Callable[[str], None]) -> bool:
    """Check (and fix) each file; return whether a violation remains, a file could not be read, or an entry was
    refused. An entry `inside_root` refuses is never opened, and one `read_source` cannot decode is reported and left
    alone while the rest are checked. With `fix`, every file is read and its fix worked out before the first write, and
    a file with a fix pending that `write_refusal` refuses is reported, checked, and left unfixed, so a refusal never
    stops the run part way. One that changed since it was read is reported and left alone, its violations unknown. A
    listed file that is missing, a link to nothing included, is not a file, or cannot be examined fails the run before
    any is read, named as each."""
    names = inside_root(root, listed, emit)
    reader = TreeReader(root)
    for name in names:
        reader.require(root / name, Failed, f"{root / name} does not exist", str(root / name))
    checked: list[tuple[str, str]] = []
    pending: list[tuple[str, Source, str, list[Violation]]] = []
    unreadable = False
    for name in names:
        path = root / name
        try:
            source = read_source(reader, path)
        except Unreadable as error:
            emit(fact_line("UNREADABLE", name, error))
            unreadable = True
            continue
        text, fixed = fix_text(source.text) if fix else (source.text, [])
        refused = write_refusal(root, path) if fixed else None
        if refused:
            emit(fact_line("REFUSED", name, refused))
            text = source.text
        elif fixed:
            pending.append((name, source, text, fixed))
        checked.append((name, text))
    changed: set[str] = set()
    for name, source, text, fixed in pending:
        try:
            write_source(reader, root / name, source, text)
        except ChangedSinceRead as error:
            emit(fact_line("REFUSED", name, error))
            changed.add(name)
            continue
        for violation in fixed:
            emit(fact_line("FIXED", name, violation.line + 1, violation.rule))
    remaining = [(name, violation) for name, text in checked if name not in changed for violation in check_text(text)]
    for name, violation in remaining:
        emit(fact_line("VIOLATION", name, violation.line + 1, violation.severity, violation.rule, violation.message))
    rules = sorted({violation.rule for _, violation in remaining})
    emit(fact_line("SUMMARY", len(remaining), len({name for name, _ in remaining}), ",".join(rules) or "-"))
    return bool(remaining or changed) or unreadable or len(names) < len(listed)


# ------------------------------------------------------------------------------------------ configuration


# The matcher of section names below is hand-rolled by decision. It answers as the compiler does, whose own matcher
# (Roslyn's AnalyzerConfig.SectionNameMatching.cs) departs from the EditorConfig specification, which the standard
# library's fnmatch and glob do not follow either, and a regular expression built from a name takes exponential time on
# one holding many stars. test_csharp_layout.py pins the compiler's answers and says how to ask it for more.
# One item of a section's name. A `{` opens a choice unless a whole numeric range follows it, and a bracket's first
# character is a member even when it is `]`. No item matches at a `[` left unclosed or at a backslash ending the name.
SECTION_ITEM = re.compile(
    r"(?P<stars>\*++)|(?P<any>\?)|\{(?P<low>-?\d++)\.\.(?P<high>-?\d++)\}|(?P<choice>[{},])"
    r"|\[(?P<negated>!?+)(?P<members>\]?+(?:[^\]\\]|\\.)*+)\]|\\(?P<escaped>.)|(?P<plain>[^\[\\])",
    re.DOTALL,
)
BRACKET_MEMBER = re.compile(r"\\?.", re.DOTALL)
ANY_CHARACTER = re.compile(".")
NO_SEPARATOR = re.compile("[^/]")
MINUS = re.compile("-")
DIGIT = re.compile("[0-9]")


@dataclass
class Step:
    """One step of a section's matcher: it takes one character matching `takes`, or none where that is None, and goes
    on to one of the steps in `after`, tried in order. `marks` is whether a numeric range starts or ends here."""

    takes: re.Pattern[str] | None
    after: list[int]
    marks: bool = False


@dataclass(frozen=True)
class Mark:
    """Where a numeric range starts or ends in a path, and the mark before it."""

    position: int
    before: Mark | None


@dataclass(frozen=True)
class SectionGlob:
    """A section name's matcher: its steps, ending one past the last, and its numeric ranges in the name's order."""

    steps: list[Step]
    ranges: list[tuple[int, int]]

    def matches(self, path: str) -> bool:
        """Whether the section applies to `path`, which starts with the `/` after its .editorconfig's folder.

        The first way through the steps decides, as in the compiler, whose numeric ranges then each have to hold the
        number it took, so a range in a choice's option not taken fails. A step is tried once at each position, since
        what follows it there is the same whatever came before."""
        tried: set[tuple[int, int]] = set()
        waiting: list[tuple[int, int, Mark | None]] = [(0, 0, None)]
        while waiting:
            index, position, mark = waiting.pop()
            if (index, position) in tried:
                continue
            tried.add((index, position))
            if index == len(self.steps):
                if position == len(path):
                    return self._ranges_hold(path, mark)
                continue
            step = self.steps[index]
            if step.takes is not None:
                if step.takes.match(path, position) is None:
                    continue
                position += 1
            if step.marks:
                mark = Mark(position, mark)
            waiting.extend((after, position, mark) for after in reversed(step.after))
        return False

    def _ranges_hold(self, path: str, mark: Mark | None) -> bool:
        taken: list[str] = []
        while mark is not None and mark.before is not None:
            taken.append(path[mark.before.position : mark.position])
            mark = mark.before.before
        if len(taken) != len(self.ranges):
            return False
        numbers = [int32(text) for text in reversed(taken)]
        return all(
            number is not None and low <= number <= high
            for number, (low, high) in zip(numbers, self.ranges, strict=True)
        )


class _SectionReader:
    """Builds a section name's steps an item at a time."""

    def __init__(self) -> None:
        self.steps: list[Step] = []
        self.ranges: list[tuple[int, int]] = []
        # Each choice still open: the step that leads to its options, and the steps that end an option before the last.
        self.choices: list[tuple[Step, list[Step]]] = []

    def step(self, takes: re.Pattern[str] | None = None, *, marks: bool = False) -> Step:
        """Add a step that leads to the one after it."""
        step = Step(takes, [len(self.steps) + 1], marks)
        self.steps.append(step)
        return step

    def repeat(self, takes: re.Pattern[str]) -> None:
        """Add steps that take as many characters as match, then fewer, down to none."""
        start = len(self.steps)
        self.step().after = [start + 1, start + 2]
        self.step(takes).after = [start]

    def add(self, item: re.Match[str]) -> bool:
        """Add an item's steps; return False for one that makes the compiler pass over the whole section."""
        kind = item.lastgroup
        if kind == "high":
            return self.number(item["low"], item["high"])
        if kind == "choice":
            return self.choice(item.group())
        if kind == "stars":
            self.repeat(NO_SEPARATOR if item.end() - item.start() == 1 else ANY_CHARACTER)
        elif kind == "any":
            self.step(ANY_CHARACTER)
        elif kind == "members":
            members = _bracket_members(item["members"])
            if members is None:
                return False
            self.step(re.compile(f"[{'^' if item['negated'] else ''}{members}]"))
        else:
            self.step(re.compile(re.escape(item.group()[-1])))
        return True

    def number(self, low: str, high: str) -> bool:
        """Add a numeric range's steps, an optional minus and digits; return False for a bound no 32 bits hold."""
        bounds = int32(low), int32(high)
        if bounds[0] is None or bounds[1] is None:
            return False
        self.ranges.append((min(bounds[0], bounds[1]), max(bounds[0], bounds[1])))
        self.step(marks=True)
        optional = self.step()
        self.step(MINUS)
        optional.after.append(len(self.steps))
        self.step(DIGIT)
        self.repeat(DIGIT)
        self.step(marks=True)
        return True

    def choice(self, character: str) -> bool:
        """Add a brace's or a comma's steps; return False for a closing brace or a comma outside every choice."""
        if character == "{":
            _brace_level(len(self.choices))
            self.choices.append((self.step(), []))
            return True
        if not self.choices:
            return False
        opening, ends = self.choices[-1]
        if character == ",":
            ends.append(self.step())
            opening.after.append(len(self.steps))
        else:
            for end in ends:
                end.after = [len(self.steps)]
            self.choices.pop()
        return True


def _brace_level(depth: int) -> int:
    """The level a brace inside `depth` braces opens, or Failed past nesting_depth's limit."""
    refused = Failed(f"an .editorconfig section's braces nest more than {nesting_depth.DEPTH_LIMIT} deep")
    return nesting_depth.deeper(depth, refused)


def _bracket_members(text: str) -> str | None:
    """A bracket's members as a regular expression's, or None for a range that runs backwards, which .NET refuses."""
    members = BRACKET_MEMBER.findall(text)
    out: list[str] = []
    index = 0
    while index < len(members):
        low = members[index][-1]
        if members[index + 1 : index + 2] == ["-"] and index + 2 < len(members):
            high = members[index + 2][-1]
            if high < low:
                return None
            out.append(f"{re.escape(low)}-{re.escape(high)}")
            index += 3
        else:
            out.append(re.escape(low))
            index += 1
    return "".join(out)


@functools.cache
def section_glob(section: str) -> SectionGlob | None:
    """The matcher of a section name of an .editorconfig, or None for one the compiler applies to no file, whatever
    its path: one holding an unclosed bracket or brace, a closing brace or a comma outside braces, a numeric range with
    a bound no 32 bits hold, or a bracket .NET refuses, or ending in a backslash.

    A name holding a `/`, one inside a bracket or a choice included, is matched from the .editorconfig's folder, and
    any other at every level."""
    reader = _SectionReader()
    if "/" not in section:
        reader.repeat(ANY_CHARACTER)
    if not section.startswith("/"):
        reader.step(re.compile("/"))
    index = 0
    while index < len(section):
        item = SECTION_ITEM.match(section, index)
        if item is None or not reader.add(item):
            return None
        index = item.end()
    return None if reader.choices else SectionGlob(reader.steps, reader.ranges)


def section_matches(section: str, relative_path: str) -> bool:
    """Whether an .editorconfig section applies to a file at relative_path from that .editorconfig's directory."""
    glob = section_glob(section)
    return glob is not None and glob.matches(f"/{relative_path}")


def unescaped_name(section: str) -> str | None:
    """The path a global config's section names, each character a backslash escapes as itself, or None for a name
    holding a glob's own character unescaped, which the compiler passes over."""
    name: list[str] = []
    index = 0
    while index < len(section):
        item = SECTION_ITEM.match(section, index)
        if item is None or item.lastgroup not in ("escaped", "plain"):
            return None
        name.append(item.group()[-1])
        index = item.end()
    return "".join(name)


def int32(text: str) -> int | None:
    """The number .NET's int.TryParse reads in `text`, an optional sign and ASCII digits within a 32-bit integer, or
    None for any other text, such as an underscore, another script's digits, or a value past that range."""
    written = SIGNED_DIGITS.fullmatch(text)
    digits = None if written is None else whole_number.parse(written.group(2))
    if written is None or digits is None:
        return None
    number = -digits if written.group(1) == "-" else digits
    return number if -INT32_LIMIT <= number < INT32_LIMIT else None


@dataclass(frozen=True)
class AnalyzerConfig:
    """One analyzer configuration file as the compiler reads it: the properties of its preamble, the lines before its
    first section, and each section's name and properties in order, keys and values lowered as `roslyn_lower`
    lowers them."""

    path: Path
    preamble: dict[str, str]
    sections: list[tuple[str, dict[str, str]]]
    data: bytes = b""  # the file's bytes, as they were read

    @property
    def named_global(self) -> bool:
        """Whether its name is .globalconfig, compared as the compiler compares it, ordinally ignoring case, which only
        ASCII letters can match."""
        return self.path.name.isascii() and self.path.name.lower() == GLOBAL_CONFIG

    @property
    def is_global(self) -> bool:
        """Whether the compiler reads it as a global config: a file named .globalconfig, or one whose preamble sets
        `is_global` to any value, which an .editorconfig may: the compiler asks only whether the key is there."""
        return self.named_global or "is_global" in self.preamble

    @property
    def is_root(self) -> bool:
        """Whether it ends the .editorconfig chain: `root = true` counts only in the preamble."""
        return not self.is_global and self.preamble.get("root") == "true"

    @property
    def global_level(self) -> int:
        level = int32(self.preamble.get("global_level", ""))
        if level is not None:
            return level
        return NAMED_GLOBAL_LEVEL if self.named_global else 0


def read_analyzer_config(reader: TreeReader, path: Path) -> AnalyzerConfig:
    """The file's preamble and sections as Roslyn's AnalyzerConfig.Parse reads them: a line ends where
    `analyzer_config_lines` ends it; a blank line or one whose first other character is `#` or `;` is a comment; a
    section header and a property line are read by the compiler's patterns, and any other line sets nothing."""
    preamble: dict[str, str] = {}
    sections: list[tuple[str, dict[str, str]]] = []
    current = preamble
    data = reader.contents(path)
    for terminated in analyzer_config_lines(decode_text(data)):
        line = read_line(terminated)
        if line.kind == "section":
            current = {}
            sections.append((line.name, current))
        elif line.kind == "property":
            current[roslyn_lower(line.name)] = roslyn_lower(line.value)
    return AnalyzerConfig(path, preamble, sections, data)


def names_file(reader: TreeReader, section: str, probe: Path) -> bool:
    """Whether a global config's section applies to the file: its name, as `unescaped_name` reads it, is the file's
    absolute path, compared by `TreeReader.key`, so a name outside the repository is compared by its text, listing no
    folder outside it."""
    name = unescaped_name(section)
    if name is None:
        return False
    named = Path(name)
    return named.is_absolute() and reader.key(named) == reader.key(probe)


def global_settings(reader: TreeReader, configs: list[AnalyzerConfig], probe: Path) -> dict[str, str]:
    """The values the global configs give a file: each one's preamble, and after it each section naming the file;
    between files the higher global_level wins, and a key two files at one level both set is unset."""
    chosen: dict[str, tuple[int, str | None]] = {}
    for config in configs:
        values = {key: value for key, value in config.preamble.items() if key not in ("is_global", "global_level")}
        for section, properties in config.sections:
            if names_file(reader, section, probe):
                values.update(properties)
        level = config.global_level
        for key, value in values.items():
            current = chosen.get(key)
            if current is None or current[0] < level:
                chosen[key] = (level, value)
            elif current[0] == level:
                chosen[key] = (level, None)
    return {key: value for key, (_, value) in chosen.items() if value is not None}


class AnalyzerConfigs:
    """The analyzer configuration the compiler reads for files in the repository, each file read once, and none
    above the repository root or through a link leading out of it."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.reader = TreeReader(root)
        self.read: dict[Path, AnalyzerConfig | None] = {}

    def config(self, path: Path) -> AnalyzerConfig | None:
        """The configuration file at `path`, or None when nothing is there; one whose stat fails, a folder in its
        place, or one a link on its way, its own name included, leads outside the repository root, which is never stat
        or read, raises OSError, which ends the run as FAILED before any file is written."""
        if path not in self.read:
            present = self.reader.present(path)
            self.read[path] = read_analyzer_config(self.reader, path) if present else None
        return self.read[path]

    def above(self, directory: Path, name: str) -> list[AnalyzerConfig]:
        """The files named `name` in directory and each folder above it up to the root, nearest first."""
        return [config for folder in self.reader.climb(directory) if (config := self.config(folder / name)) is not None]

    def chain(self, probe: Path) -> list[AnalyzerConfig]:
        """The .editorconfig files that configure the file, nearest first, up to the root or the first root file."""
        chain: list[AnalyzerConfig] = []
        for config in self.above(probe.parent, ".editorconfig"):
            if config.is_global:
                continue
            chain.append(config)
            if config.is_root:
                break
        return chain

    def global_configs(self, probe: Path) -> list[AnalyzerConfig]:
        """The global configs that reach the file: every global .editorconfig above it, and the nearest .globalconfig
        at or above its project's folder, which the .NET SDK adds by itself."""
        projects = owning_projects(self.root, probe)
        start = projects[0].parent if projects else probe.parent
        globals_found = [config for config in self.above(probe.parent, ".editorconfig") if config.is_global]
        return globals_found + self.above(start, GLOBAL_CONFIG)[:1]

    def settings(self, probe: Path) -> dict[str, str]:
        """The file's settings: the global configs' values, which every .editorconfig section that applies overrides,
        a nearer file's over a farther one's and a later section's over an earlier one's."""
        settings = global_settings(self.reader, self.global_configs(probe), probe)
        for config in reversed(self.chain(probe)):
            relative_path = Path(os.path.relpath(probe, config.path.parent)).as_posix()
            for section, properties in config.sections:
                if section_matches(section, relative_path):
                    settings.update(properties)
        return settings

    def apply_target(self, probe: Path) -> Path:
        """Where --apply adds a setting the file lacks: the outermost .editorconfig of its chain, else the root's."""
        chain = self.chain(probe)
        return chain[-1].path if chain else self.root / ".editorconfig"


def insert_settings(source: Source, settings: list[tuple[str, str]]) -> str:
    """`source`'s text with a [*.cs] section added as its first section, so every existing section and nearer file
    still wins.

    Within an .editorconfig, a later section overrides an earlier one, so appending would override a
    path-specific choice such as `[src/**.cs]` setting a rule to none.
    """
    newline = "\r\n" if "\r\n" in source.text else "\n"
    section = newline.join(["[*.cs]", *(f"{key} = {value}" for key, value in settings)]) + newline
    lines = analyzer_config_lines(source.text)
    first = next(
        (index for index, line in enumerate(lines) if is_section_header(line.rstrip(ANALYZER_CONFIG_BREAKS))), None
    )
    if first is None:
        text = source.text
        if text and not text.endswith(("\r", "\n")):
            text += newline
        text += (newline if text.strip() else "") + section
    else:
        text = "".join(lines[:first]) + section + newline + "".join(lines[first:])
    return text


def configure(root: Path, listed: list[str], apply: bool, emit: Callable[[str], None]) -> bool:
    """Report each setting as the changed files see it; with apply, fill only the gaps. Return whether a setting
    is still missing, which an .editorconfig `write_refusal` refuses to write, or `decode_source` cannot decode, leaves
    so, or an entry was refused. An entry `inside_root` refuses is never judged, and a list it refuses whole fails.
    With apply, every .editorconfig is judged and read before the first is written, so a refusal never stops it part
    way, and one that no longer holds the bytes its settings were judged from is reported and left alone."""
    files = inside_root(root, listed, emit)
    if not files:
        raise Failed("no listed file lies inside the repository root")
    configs = AnalyzerConfigs(root)
    effective = [(configs.apply_target(root / name), configs.settings(root / name)) for name in files]
    gaps: dict[Path, list[tuple[str, str]]] = {}
    for key, wanted in SETTINGS:
        values = [settings.get(key.casefold()) for _, settings in effective]
        if any(value is None for value in values):
            state = "missing"
            for target, settings in effective:
                if settings.get(key.casefold()) is None and (key, wanted) not in gaps.setdefault(target, []):
                    gaps[target].append((key, wanted))
        elif all(value in ACCEPTED[wanted] for value in values):
            state = "present"
        else:
            # No value is None here: the first branch took that case.
            state = "other:" + ",".join(
                sorted({value for value in values if value is not None and value not in ACCEPTED[wanted]})
            )
        emit(fact_line("SETTING", key, wanted, state))
    left_out = len(files) < len(listed)
    if not apply:
        return bool(gaps) or left_out
    still_missing = False
    reader = configs.reader
    pending: list[tuple[Path, Source, list[tuple[str, str]]]] = []
    for target, missing in gaps.items():
        config = configs.config(target)
        refused = write_refusal(root, target)
        if refused is None and config is not None and config.is_global:
            refused = "it is a global analyzer config, where a [*.cs] section applies to no file"
        if refused:
            emit(fact_line("REFUSED", target.relative_to(root).as_posix(), refused))
            still_missing = True
            continue
        try:
            source = Source("", b"", "utf-8", None) if config is None else decode_source(config.data)
        except Unreadable as error:
            emit(fact_line("UNREADABLE", target.relative_to(root).as_posix(), error))
            still_missing = True
            continue
        pending.append((target, source, missing))
    for target, source, missing in pending:
        try:
            write_source(reader, target, source, insert_settings(source, missing))
        except ChangedSinceRead as error:
            emit(fact_line("REFUSED", target.relative_to(root).as_posix(), error))
            still_missing = True
            continue
        for key, value in missing:
            emit(fact_line("ADDED", target.relative_to(root).as_posix(), key, value))
    return still_missing or left_out


# -------------------------------------------------------------------------------------------------- main


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    check_parser = commands.add_parser("check", help="check (and fix) #region / #endregion layout")
    check_parser.add_argument("--repo-root", required=True, type=Path)
    check_parser.add_argument("--file-list", required=True, type=Path, help="FILE_LIST from dotnet_format_targets.py")
    check_parser.add_argument("--fix", action="store_true", help="apply the safe fixes")
    config_parser = commands.add_parser("config", help="report (and add) the layout analyzer configuration")
    config_parser.add_argument("--repo-root", required=True, type=Path)
    config_parser.add_argument("--file-list", required=True, type=Path, help="FILE_LIST from dotnet_format_targets.py")
    config_parser.add_argument("--apply", action="store_true", help="add the settings the changed files lack")
    arguments = parser.parse_args(argv)
    root = given_folder(arguments.repo_root)
    try:
        try:
            names = read_file_list(arguments.file_list)
        except ValueError as exc:
            raise Failed(str(exc)) from None
        if arguments.command == "check":
            findings = check_files(root, names, arguments.fix, print)
        else:
            findings = configure(root, names, arguments.apply, print)
    except (Failed, TargetsFailed, OSError) as error:
        print(f"FAILED {flat_text(str(error))}")
        return 1
    return 1 if findings else 0


if __name__ == "__main__":
    run_main(main, errors="replace")
