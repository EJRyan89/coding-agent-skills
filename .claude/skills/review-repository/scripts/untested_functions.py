"""The untested-changes route's condition: list the functions, methods, and classes a pull request adds or changes
that no test names, so the reviewer asks for the test each one needs.

    python -B untested_functions.py --source-root <snapshot>

A review runs it as a specialists manifest's condition. Its environment names the pull request's unified diff in
CODE_REVIEW_DIFF_FILE and the file to write in CODE_REVIEW_CONDITION_OUTPUT. It reads each changed Python, PowerShell,
or Bash file at the head, except a suite and anything under tests/fixtures/, which holds review inputs rather than
this repository's code. Its definitions are Python's module-level functions and classes (those in a module-level
`if`, `try`, or `with` block included) and each class's methods, read through `ast`, leaving out a class that only
declares fields or constants, as a dataclass, an enumeration, or an exception does, each PowerShell `function`
pwsh reads, outside its comments and strings, at a line's start or after a blank or the end of another statement,
its name on that line or the next, spanning to the brace that closes it, its braces counted outside comments and
strings, and each
Bash function, read through ejryan89-skill-core's Bash grammar as Bash
reads it, from the line Bash defines it on to the last line its body reads, so a brace in a string or a comment ends
nothing and a header-shaped line in a here-document's body defines nothing. A definition changed when a line the diff
adds sits inside it, or lines it removes sat inside it and held no definition of their own, so a change inside a
method is the method's, not its class's; a removed definition is gone and needs no test, and a renamed one is the
new name, changed. A PowerShell file's removed lines are read where they stood, in its base rebuilt from the head and
the diff, so a header inside a comment or a string the lines around them open removes no definition.

A test is a suite by validation's rule, at the head: a file under tests/ (outside tests/fixtures/) or a skill's
scripts/ whose name or stem matches SUITE_NAME_PATTERNS in ejryan89-skill-core's suite_names.py, with a
conditions.SCRIPT_SUFFIXES extension, so a test the pull request deletes names nothing. A test names a Python
definition only through the module it imports:
`module.name`, or `from module import name`; a method as an attribute in a test that names its class, and a dunder
method by naming its class.
A string or a comment never counts, so neither a patch target nor a note does, and neither does `run` in
`subprocess.run`, nor a common name in a test of another module. A Python test `ast` or `tokenize` cannot read names
nothing, its comments included, and gets an `UNREADABLE <test>: <reason>` line, as does a Bash test whose words the
Bash grammar cannot read. A test that names nothing can only leave a definition listed, never close the route over
one, so the lines go first in the file the reviewer reads whenever it is written, with the REFUSED lines below, at
most unified_diff.UNREAD_BYTES of them with an `OMITTED <n> more files not read` line for the rest. A script's `main`
also counts as named when a test names the script's file name outside a comment, since that test runs it. A test names a
PowerShell or Bash function when it names the script's file name and, outside a comment, the function as a whole word
(a PowerShell one ignoring case), since a test calls a shell function from a string. A PowerShell comment is read as
pwsh reads it: a `#` or `<#` that starts a token, outside a string, so a `<#` in a line comment or a string opens
none, a comment after a command names nothing, and a `#` after a file, group, record, or unit separator is code.
Stated limits, which no code here writes: in an expression, a `#` right after an operator or a variable's name, as
`$a+#x`, opens a comment pwsh reads that is read as code; a subexpression `$(...)` inside a double-quoted string is
read as the string's text; a NUL between `function` and the name is read as a blank, though pwsh reads it as the
name's first character (`function\\0Foo` defines `\\0Foo`); and in a
Python file with a lone CR, which Python ends a line at and git does not, a definition's lines are misread: Python
numbers a line one higher than git for each lone CR before it, so the definition is matched to the wrong added lines
and its `UNTESTED` line names a line git does not.

Where the environment names a file in CODE_REVIEW_CONDITION_ENTRIES, as a review that has its reviewer answer each
entry does, it writes every entry there as JSON instead of in that text: its file, the line of its definition or null
for a whole file's, a name, and, for the first MAX_TEXTS, the text below, with those no test names first. Without it,
the text holds the first MAX_ENTRIES in the order of the files.

It writes each unnamed definition as `UNTESTED <file>:<line> <kind> <name>, added lines <lines>, hunk <header>, tests
of its file <tests>`, the tests that import its module or name its file, where a reviewer looks for one that reaches
it through a caller, at most MAX_RELATED_TESTS of them and then `and <n> more`, followed by that hunk, cut at
MAX_HUNK_CHARACTERS, with an `OMITTED <n>` line for those past the text's bound; and `UNPARSED <file>:
<reason>` for a changed Python file `ast` cannot read or a changed Bash file the Bash grammar refuses, as Bash would,
or reads only up to a command that turns on an option the grammar does not read.

A changed Python definition a test names is still written when its change converts a call site: an added line that
directly replaces removed lines and calls, through a name the module's imports bind, a callee the replacing lines call
more often than those lines did, as a write routed through `json_writer` does, or one whose count held while the
replacing lines drop a call to another callee and add a site of it whose text no removed line holds, where which site
is the conversion is ambiguous. The callee may be one the removed lines also called. It gets a `CONVERTED
<file>:<line> <kind> <name>, a test names it, converted calls <call> at line <n>, ..., hunk <header>, tests of its file
<tests>` entry followed by the hunk of its first converted call, which opens the route for the reviewer to check that
a test pins the site's output. A call is found by its text, so a call inside a string counts too; the reviewer judges
each one.

It reads the diff through conditions.read_files, so a changed file whose path could name a file outside the snapshot
is neither read nor listed, and gets a `REFUSED <path>: a path that could name a file outside the snapshot, so no
definition in it was read; judge it from the diff` line instead, which opens the route, so a route never closes over
a file whose definitions no one read.

A hunk header whose line number is not a whole number whole_number reads ends it with `FAILED ValueError: the hunk
header ... gives no line number`.

A file the change copies from another, which GitHub's files API lists as copied and a review writes as git's copy block,
holds in its hunks only its changes against its source, or no hunk when GitHub gives no patch; the checkout's diff gives
the same file as an added one. So a copy is read whole from the snapshot, every definition in it changed, and each entry
for it adds `, copied from <source> and read whole, so a line outside its hunks is no added line` after its tests; a
definition no hunk changes gives `added lines none in its hunks, hunk none` and its own lines in place of a hunk, and
one a hunk only removes lines from gives `added lines none in its hunks` and that hunk. A copy the snapshot leaves out
is never read, so its `EXCLUDED` entry adds `, copied from <source>, so they hold only its changes against it and no
line it keeps`, or, with no hunk, `hunks none, copied from <source> with no patch, so no line of it is in the diff`, and
no hunk after it.

A script or a suite kept in an agent-configuration folder, such as a repository skill's under `.claude/skills/`, is
read where the snapshot holds it, at the path its manifest's `held` records (see conditions.snapshot_held), and is
judged as any other by its repository path.

A changed script the snapshot leaves out by an exclusion its manifest records, as it leaves out one past its size
limit, is never read, even where a file answers at its path, as the kept spelling of a `name-collision` does on a
case-insensitive file system, so it gets an `EXCLUDED <file>: the snapshot leaves it out (<reason>), so no definition
in it was read; review its hunks from the diff, hunks <headers>` entry followed by its first hunk, cut at
MAX_HUNK_CHARACTERS, which opens the route for the reviewer to judge it from the diff.

A suite the snapshot leaves out the same way names nothing, since its text cannot be read, so a definition only it
tests is listed too. Each `UNTESTED` entry then adds
`, suites the snapshot leaves out <n> (<reasons>), such as <suites>`, at most MAX_RELATED_TESTS of them, those named
after the definition's file first, then those beside it, so the reviewer judges from the diff whether one covers it.

A snapshot it cannot read its evidence from, one that is not a directory, whose manifest cannot be read, or that lacks
a changed script the diff leaves at the head with no exclusion recorded for it, ends it with `FAILED MissingEvidence:
<what is missing>`, so an absent snapshot never reads as every changed definition tested.

Prints `UNTESTED <found> given=<n>`, counting every entry and those given with their text.

Exit status:
  0  it wrote entries or REFUSED lines, which opens the route
  1  every changed file was read, and every changed definition is named by a test and converts no call site, or
     none changed, which closes the route
  2  a usage error or a last line FAILED <reason>, which fails the review
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "skills" / "ejryan89-skill-core" / "scripts"))
from console import failed_line, run_main

import argparse
import ast
import io
import os
import re
import tokenize
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field

import file_presence
import json_writer
import python_reader
from bash_syntax import FunctionDefinition, every_command, uncommented_text
from conditions import (
    DIFF_VARIABLE,
    ENTRIES_VARIABLE,
    FAILURE_STATUS,
    FIXTURES,
    OUTPUT_VARIABLE,
    SCRIPT_SUFFIXES,
    MissingEvidence,
    glob_matcher,
    is_suite,
    read_files,
    refusal_line,
    require_snapshot,
    run_condition,
    snapshot_exclusions,
    snapshot_held,
    unread_lines,
    unset_variables_line,
)
from diff_paths import HUNK_HEADER
from name_lists import listed_names
from suite_names import SUITE_NAME_PATTERNS
from text_lines import LINE_BREAK, LINE_FEED, line_index, line_starts, program_lines
from whole_number import read

DUPLICATION_ALLOWED = {
    "EXIT_CONTRACT_EXEMPT": (
        ".claude/skills/review-repository/scripts/doc_passages.py and "
        ".claude/skills/review-repository/scripts/token_mentions.py speak the same condition protocol and state "
        "the same exemption; validation reads an exemption from the script it excuses, so none imports it"
    ),
}

EXIT_CONTRACT_EXEMPT = (
    "a code-review condition: exit 0 opens its route and 1 closes it, so a failure exits 2, which fails the review "
    "rather than silently closing the route"
)
# Where validation looks for suites: tests/, and each shipped skill's and each repository skill's scripts/.
SUITE_ROOTS = ("tests", "skills/**/scripts", ".claude/skills/*/scripts")
# The route's `reads` in specialists.json: each file under a suite root whose name a suite's may be, with any
# extension, since a glob cannot test a stem, so a suite-name pattern that ends in its stem takes any extension; the
# suite rule then picks the suites from what the snapshot holds.
SUITE_READ_NAMES = tuple(pattern if pattern.endswith("*") else f"{pattern}.*" for pattern in SUITE_NAME_PATTERNS)
# The most entries its text holds for a review that reads no entries as data.
MAX_ENTRIES = 20
# The entries given as data past this many have no text: a review names them without giving them to its reviewer.
MAX_TEXTS = 200
# The longest name a review takes for an entry.
MAX_NAME_CHARACTERS = 200
# Each entry's hunk is cut to this many characters, so the file stays under the CONDITION_FILE_BYTES a review gives.
MAX_HUNK_CHARACTERS = 900
# An entry names at most this many runs of the lines it adds; any one of them is where its finding sits.
MAX_LINE_RANGES = 10
# The tests of an entry's file it names, where the reviewer looks for one that reaches the entry through a caller.
MAX_RELATED_TESTS = 3

# The reader of PowerShell's function headers, which no module owns: ejryan89-skill-core holds no PowerShell grammar,
# so this module reads PowerShell's headers, comments, strings, and braces itself, held to pwsh's parser by its suite,
# while every Bash file's functions are read through bash_syntax.
LANGUAGE_READER_ALLOWED = {
    "POWERSHELL_HEADER": "reads a PowerShell `function` header; bash_syntax owns Bash, and no module owns PowerShell",
}
PYTHON_HEADER = re.compile(r"^\s*(?:async\s+def|def|class)\s+[A-Za-z_]")
# The PowerShell readers below take as blanks the characters pwsh's parser skips: a tab, a vertical tab, a form feed, a
# space, U+0085, U+00A0, and Unicode's space, line, and paragraph separators. Python's `\s` also takes the file, group,
# record, and unit separators U+001C-U+001F, after which pwsh reads a `#` or a `function` as part of a word, so the
# line runs. test_untested_functions.py holds each to pwsh.
POWERSHELL_BLANKS = (
    "\t\v\f \x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004"
    "\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
)
# The characters after which a command's `#` or `<#` opens a comment, beside a blank and a line break, as pwsh reads
# `Invoke-A;#x`. In an expression pwsh opens one after more of them, as after an operator in `$a+#x`, and after a
# variable's name in `$a#x`; there this reads the comment as code, a stated limit no code here writes.
POWERSHELL_COMMENT_AFTER = frozenset("&(),;{|}")
# The quotes pwsh reads as a string's single and double quote, the typographic ones included.
POWERSHELL_SINGLE_QUOTES = frozenset("'\u2018\u2019\u201a\u201b")
POWERSHELL_DOUBLE_QUOTES = frozenset('"\u201c\u201d\u201e')
# A `function` header, read in a text whose comments and strings are blanked: the keyword as a word that starts the
# text, a line, or follows a blank or the end of another statement, as pwsh reads `Set-StrictMode; function Foo`; then
# blanks or line breaks, so the name may be on the next line; then the name. A NUL between `function` and the name is
# read as a blank, though pwsh reads it as the name's first character (`function\0Foo` defines `\0Foo`), a stated
# limit, so the function is still named, without the NUL, rather than left unread.
POWERSHELL_HEADER = re.compile(
    r"(?<![^\r\n\t\v\f \x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000)+,;{}])function"
    r"[\x00\r\n\t\v\f \x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+"
    r"(?:(?:global|script|local|private):)?([^\W\d][\w-]*)",
    re.IGNORECASE,
)
# A call: a dotted name, not itself an attribute of something else, followed by its opening parenthesis.
CALL = re.compile(r"(?<![\w.])([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*\(")


@dataclass(frozen=True)
class Found:
    """One entry: its changed file, the line its definition is at, None for one about the whole file, a name for it,
    its text, and whether a test names its definition, which is listed for a call it converts."""

    path: str
    line: int | None
    name: str
    text: str
    tested: bool = False


@dataclass(frozen=True)
class Hunk:
    header: str
    text: str


@dataclass(frozen=True)
class Removal:
    """Lines a hunk removes: `before` is the head line they preceded, so they sat between it and the one above."""

    before: int
    lines: tuple[str, ...]
    hunk: Hunk


@dataclass
class FileChange:
    path: str
    head: Path  # where the snapshot holds it
    hunks: list[Hunk] = field(default_factory=list)  # in diff order
    added: dict[int, Hunk] = field(default_factory=dict)  # each non-blank added head line, and its hunk
    inserted: set[int] = field(default_factory=set)  # every added head line, a blank one included
    removals: list[Removal] = field(default_factory=list)
    # each added head line in the run that directly follows a removed block, and the lines that block removed
    replaced: dict[int, tuple[str, ...]] = field(default_factory=dict)
    # a copy's source: its hunks, if it has any, are its changes against that source, not the lines it holds
    copied_from: str | None = None


@dataclass(frozen=True)
class Definition:
    path: str
    name: str
    kind: str  # "function", "method", or "class"
    line: int  # its `def`, `class`, or `function` line
    start: int  # its first line, a decorator's included
    end: int  # its last line
    tail: int  # its last line and the blank lines after it
    column: int
    owner: str | None = None  # a method's class


def _hunks(lines: list[str]) -> Iterator[tuple[int, list[str]]]:
    """Each hunk of one file's part of a diff: its first head line and its lines, the header first."""
    start: int | None = None
    first = 0
    for index, line in enumerate(lines):
        if match := HUNK_HEADER.match(line):
            if start is not None:
                yield first, lines[start:index]
            number = ValueError(f"the hunk header {line[:80]!r} gives no line number")
            start, first = index, read(match.group(1), number)
    if start is not None:
        yield first, lines[start:]


def read_diff(text: str, root: Path) -> tuple[list[FileChange], list[str]]:
    """Each file the diff changes and leaves at the head, in diff order, with the lines it adds and the lines it
    removes, read through conditions.read_files, and each path that refused."""
    changes: list[FileChange] = []
    files, refused = read_files(text, root)
    for file in files:
        # A copy GitHub gives no patch for has no lines, but is still a file the change adds, read whole below.
        if file.new is None or file.head is None or not (file.lines or file.copied_from):
            continue
        change = FileChange(file.new, file.head, copied_from=file.copied_from)
        for first, hunk_lines in _hunks(list(file.lines)):
            _read_hunk(change, first, hunk_lines)
        changes.append(change)
    return changes, refused


def _read_hunk(change: FileChange, line_number: int, lines: list[str]) -> None:
    """Record a hunk's added lines and removed blocks; `line_number` is its first head line."""
    hunk = Hunk(lines[0].split(" @@", 1)[0] + " @@", "\n".join(lines).rstrip("\n"))
    change.hunks.append(hunk)
    removed: list[str] = []
    replacing: tuple[str, ...] = ()
    for line in lines[1:]:
        marker, body = line[:1], line[1:]
        if marker == "-":
            removed.append(body)
            continue
        if marker not in {"+", " "}:
            continue  # "\ No newline at end of file", or the blank line that ends the diff
        if removed:
            change.removals.append(Removal(line_number, tuple(removed), hunk))
            replacing, removed = tuple(removed), []
        if marker == " ":
            replacing = ()
        else:
            change.inserted.add(line_number)
        if marker == "+" and body.strip():
            change.added[line_number] = hunk
            if replacing:
                change.replaced[line_number] = replacing
        line_number += 1
    if removed:
        change.removals.append(Removal(line_number, tuple(removed), hunk))


def _blank_after(lines: list[str], end: int) -> int:
    while end < len(lines) and not lines[end].strip():
        end += 1
    return end


def _python_blocks(node: ast.stmt) -> list[list[ast.stmt]]:
    """The statement lists a module-level `if`, `try`, or `with` holds, whose definitions are module-level too."""
    if isinstance(node, ast.If):
        return [node.body, node.orelse]
    if isinstance(node, ast.Try | ast.TryStar):
        return [node.body, *(handler.body for handler in node.handlers), node.orelse, node.finalbody]
    if isinstance(node, ast.With | ast.AsyncWith):
        return [node.body]
    return []


def _declares_only(node: ast.ClassDef) -> bool:
    """Whether a class only declares, holding fields, constants, and a docstring but no behavior of its own to test,
    as a dataclass, an enumeration, or an exception does."""
    return all(isinstance(item, ast.AnnAssign | ast.Assign | ast.Expr | ast.Pass) for item in node.body)


def parse_python(text: str) -> ast.Module:
    """The module `text` holds, or ejryan89-skill-core's python_reader.PythonRefused, a ValueError, for source that
    does not parse or nests past the parser's own stack."""
    return python_reader.parse(text)


def python_definitions(path: str, text: str) -> list[Definition]:
    """A Python file's module-level functions and classes and each such class's methods. Raises SyntaxError."""
    lines = text.split("\n")
    found: list[Definition] = []

    def visit(body: list[ast.stmt], owner: str | None) -> None:
        for node in body:
            if isinstance(node, ast.ClassDef) and _declares_only(node):
                continue
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                kind = "class" if isinstance(node, ast.ClassDef) else "method" if owner else "function"
                start = min([node.lineno, *(decorator.lineno for decorator in node.decorator_list)])
                end = node.end_lineno or node.lineno
                tail = _blank_after(lines, end)
                found.append(Definition(path, node.name, kind, node.lineno, start, end, tail, node.col_offset, owner))
                if isinstance(node, ast.ClassDef) and owner is None:
                    visit(node.body, node.name)
            elif owner is None:
                for block in _python_blocks(node):
                    visit(block, None)

    visit(parse_python(text).body, None)
    return found


def _powershell_string_end(text: str, start: int) -> int:
    """Where the quoted string or here-string that opens at `start` ends, past its closing quote, or the text's end.
    A here-string's `@'` or `@"` followed by more than blanks on its line is read, as pwsh reads it, as a here-string
    that ends there, an error pwsh reports."""
    if text[start] == "@":
        closing = POWERSHELL_SINGLE_QUOTES if text[start + 1] in POWERSHELL_SINGLE_QUOTES else POWERSHELL_DOUBLE_QUOTES
        line_end = re.compile(r"[\r\n]").search(text, start + 2)
        if line_end is None:
            return len(text)
        if text[start + 2 : line_end.start()].strip(POWERSHELL_BLANKS):
            return line_end.start()
        for match in re.finditer(r"[\r\n](.)@", text[line_end.start() :]):
            if match.group(1) in closing:
                return line_end.start() + match.end()
        return len(text)
    single = text[start] in POWERSHELL_SINGLE_QUOTES
    closing = POWERSHELL_SINGLE_QUOTES if single else POWERSHELL_DOUBLE_QUOTES
    index = start + 1
    while index < len(text):
        char = text[index]
        if char == "`" and not single:
            index += 2
            continue
        if char in closing:
            if index + 1 < len(text) and text[index + 1] in closing:
                index += 2  # a doubled quote is the quote itself
                continue
            return index + 1
        index += 1
    return len(text)


def _powershell_spans(text: str) -> list[tuple[int, int, bool]]:
    """The spans pwsh reads as comments and as strings, each `(start, end, is_comment)`, in order. A comment opens with
    `#` or `<#` where a token starts: at the text's start, after a line break or a blank, right after a string or
    another comment, or after one of POWERSHELL_COMMENT_AFTER. A line comment ends at the line's end, CR or LF, and
    a block comment past its `#>`. A string is single-quoted, with a doubled quote for the quote, double-quoted, with
    a backtick escaping the next character, or a here-string, `@'` or `@"` at its line's end to a line that starts
    with the quote and `@`. A backtick outside a string escapes the next character. A stated limit, which no code
    here writes: a subexpression `$(...)` inside a double-quoted string is read as the string's text, not as code."""
    spans: list[tuple[int, int, bool]] = []
    index = 0
    while index < len(text):
        char = text[index]
        before = text[index - 1] if index else "\n"
        starts = (
            before in "\r\n"
            or before in POWERSHELL_BLANKS
            or before in POWERSHELL_COMMENT_AFTER
            or bool(spans and spans[-1][1] == index)
        )
        if char == "`":
            index += 2
        elif starts and (char == "#" or text.startswith("<#", index)):
            if char == "#":
                line_end = re.compile(r"[\r\n]").search(text, index)
                end = len(text) if line_end is None else line_end.start()
            else:
                closing = text.find("#>", index + 2)
                end = len(text) if closing < 0 else closing + 2
            spans.append((index, end, True))
            index = end
        elif (
            char in POWERSHELL_SINGLE_QUOTES
            or char in POWERSHELL_DOUBLE_QUOTES
            or (char == "@" and text[index + 1 : index + 2] in {*POWERSHELL_SINGLE_QUOTES, *POWERSHELL_DOUBLE_QUOTES})
        ):
            end = _powershell_string_end(text, index)
            spans.append((index, end, False))
            index = end
        else:
            index += 1
    return spans


def _powershell_blanked(text: str, strings: bool) -> str:
    """`text` with each comment, and each string when `strings` is true, replaced by spaces, its line breaks kept, so
    every other character keeps its line and column."""
    parts: list[str] = []
    last = 0
    for start, end, is_comment in _powershell_spans(text):
        if is_comment or strings:
            parts += [text[last:start], re.sub(r"[^\r\n]", " ", text[start:end])]
            last = end
    return "".join([*parts, text[last:]])


def _powershell_extent(code: str, start: int) -> int:
    """The offset of the brace that closes the first block opened at or after `start` in blanked code, or -1."""
    depth, opened = 0, False
    for index in range(start, len(code)):
        if code[index] == "{":
            depth, opened = depth + 1, True
        elif code[index] == "}":
            depth -= 1
            if opened and depth <= 0:
                return index
    return -1


def powershell_headers(text: str) -> list[tuple[int, str]]:
    """Each `function` header pwsh reads in a PowerShell text: the offset of its keyword and the function's name."""
    code = _powershell_blanked(text, strings=True)
    return [(match.start(), match.group(1)) for match in POWERSHELL_HEADER.finditer(code)]


def shell_definitions(path: str, text: str) -> list[Definition]:
    """A PowerShell or Bash file's functions: a Bash file's as bash_definitions reads them, and a PowerShell file's
    each from its `function` keyword's line to the brace that closes it, or to the end of the file, its braces counted
    outside its comments and strings. Lines are counted at LF, as git numbers them."""
    if not path.endswith(".ps1"):
        return bash_definitions(path, text)
    code = _powershell_blanked(text, strings=True)
    lines = text.split("\n")
    starts = line_starts(code, LINE_FEED)
    found: list[Definition] = []
    for match in POWERSHELL_HEADER.finditer(code):
        line = line_index(starts, match.start()) + 1
        closing = _powershell_extent(code, match.end())
        end = len(lines) if closing < 0 else line_index(starts, closing) + 1
        header = lines[line - 1]
        column = len(header) - len(header.lstrip())
        found.append(Definition(path, match.group(1), "function", line, line, end, end, column))
    return found


def base_text(change: FileChange, head: str) -> tuple[str, list[range]]:
    """The file before the change, rebuilt from its head text and the diff: each head line the diff adds left out, and
    each removed block put back before the head line it preceded; and the base lines, counted from 0, each removal
    holds, in the change's order."""
    head_lines = head.split("\n")
    blocks: dict[int, list[int]] = {}
    for index, removal in enumerate(change.removals):
        blocks.setdefault(removal.before, []).append(index)
    base: list[str] = []
    held: dict[int, range] = {}

    def put_back(before: int) -> None:
        for index in blocks.pop(before, []):
            held[index] = range(len(base), len(base) + len(change.removals[index].lines))
            base.extend(change.removals[index].lines)

    for number, line in enumerate(head_lines, 1):
        put_back(number)
        if number not in change.inserted:
            base.append(line)
    for before in sorted(blocks):
        put_back(before)
    return "\n".join(base), [held[index] for index in range(len(change.removals))]


def powershell_removed_definitions(change: FileChange, head: str) -> set[int]:
    """The indexes of the change's removals that held a PowerShell `function` keyword of their own, read where the
    removed lines stood in the base, so a header inside a comment or string the lines around them open is none, and
    one after a string they open and close is one."""
    base, held = base_text(change, head)
    starts = line_starts(base, LINE_FEED)
    keywords = [line_index(starts, offset) for offset, _ in powershell_headers(base)]
    return {index for index, lines in enumerate(held) if any(line in lines for line in keywords)}


def bash_definitions(path: str, text: str) -> list[Definition]:
    """A Bash file's functions, as ejryan89-skill-core's Bash grammar reads them, each from the line Bash defines it on
    to the last line its body reads; a function whose name Bash refuses to define is none. Raises BashSyntaxError, a
    ValueError, for text the grammar refuses or reads only up to an option it does not read."""
    lines = text.split("\n")
    found: list[Definition] = []
    for command in every_command(text):
        if isinstance(command, FunctionDefinition) and command.name is not None:
            header = lines[command.line - 1]
            column = len(header) - len(header.lstrip())
            found.append(
                Definition(path, command.name, "function", command.line, command.line, command.end, command.end, column)
            )
    return found


def _removes_definition(path: str, lines: Sequence[str]) -> bool:
    """Whether removed Python or Bash lines held a definition of their own: a Python header on any of them, or a Bash
    function the grammar reads in them whole. Removed Bash lines the grammar cannot read, as a header without its body,
    hold none, so the removal is a change to the definition around it, which is listed rather than passed over. A
    PowerShell file's removals are read in the base, by powershell_removed_definitions."""
    if path.endswith(".py"):
        return any(PYTHON_HEADER.match(line) for line in lines)
    try:
        return any(isinstance(command, FunctionDefinition) for command in every_command("\n".join(lines)))
    except ValueError:
        return False


def _indent(lines: Iterable[str]) -> int:
    first = next((line for line in lines if line.strip()), "")
    return len(first) - len(first.lstrip())


def _innermost(candidates: Iterable[Definition]) -> Definition | None:
    return max(candidates, key=lambda definition: definition.start, default=None)


@dataclass
class Changed:
    """A changed definition's added head lines, and the hunk that first changes it, or None for a copy's definition
    no hunk changes, which is listed because the copy is read whole."""

    added: list[int]
    hunk: Hunk | None


def changed_definitions(change: FileChange, definitions: list[Definition], head: str) -> dict[Definition, Changed]:
    """Each definition the change adds a line to or removes lines from inside, with the head lines it adds there.
    `head` is the file's text at the head, from which a PowerShell file's base is rebuilt."""
    changed: dict[Definition, Changed] = {}
    defining = powershell_removed_definitions(change, head) if change.path.endswith(".ps1") else set()
    for line in sorted(change.added):
        inside = _innermost(item for item in definitions if item.start <= line <= item.end)
        if inside is not None:
            changed.setdefault(inside, Changed([], change.added[line])).added.append(line)
    for index, removal in enumerate(change.removals):
        if not any(text.strip() for text in removal.lines):
            continue
        if index in defining or (not change.path.endswith(".ps1") and _removes_definition(change.path, removal.lines)):
            continue  # a definition removed, which needs no test, or one moved, whose new place is an added line
        above, below, indent = removal.before - 1, removal.before, _indent(removal.lines)
        # Inside means between two of its lines, or after its last one and indented as its body is.
        inside = _innermost(
            item
            for item in definitions
            if item.start <= above and (below <= item.end or (above <= item.tail and indent > item.column))
        )
        if inside is not None:
            changed.setdefault(inside, Changed([], removal.hunk))
    return changed


@dataclass
class PythonTest:
    """What one Python test names in code: modules by the names it binds them to, names it imports from each, the
    attribute it reads through each dotted name, and every attribute it reads."""

    aliases: dict[str, set[str]] = field(default_factory=dict)  # a dotted name -> the modules it may be
    imported: dict[str, set[str]] = field(default_factory=dict)  # a module -> the names imported from it
    reads: set[tuple[str, str]] = field(default_factory=set)  # (dotted name, attribute)
    attributes: set[str] = field(default_factory=set)

    def modules(self) -> set[str]:
        return {module for modules in self.aliases.values() for module in modules} | set(self.imported)

    def names(self, module: str, name: str) -> bool:
        """Whether it names `module.name`, through an alias of the module or an import of the name."""
        if name in self.imported.get(module, set()):
            return True
        return any(module in self.aliases.get(dotted, set()) for dotted, attribute in self.reads if attribute == name)


def _dotted(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        inner = _dotted(node.value)
        return f"{inner}.{node.attr}" if inner else None
    return None


def read_python_test(text: str) -> PythonTest:
    """The names a Python test uses in code. Raises SyntaxError or ValueError when `ast` cannot read it."""
    test = PythonTest()
    tree = parse_python(text)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                bound = alias.asname or alias.name
                test.aliases.setdefault(bound, set()).add(alias.name.rsplit(".", 1)[-1])
        elif isinstance(node, ast.ImportFrom) and node.module:
            module = node.module.rsplit(".", 1)[-1]
            for alias in node.names:
                test.imported.setdefault(module, set()).add(alias.name)
                # `from package import module` binds a module, which the test then reads attributes through.
                test.aliases.setdefault(alias.asname or alias.name, set()).add(alias.name)
        elif isinstance(node, ast.Attribute):
            test.attributes.add(node.attr)
            dotted = _dotted(node.value)
            if dotted:
                test.reads.add((dotted, node.attr))
    return test


def _code_text(path: str, text: str) -> str:
    """A test's text without its comments: a Python test's strings stay, since a test calls a shell function from
    one. Raises tokenize.TokenError or SyntaxError when `tokenize` cannot read a Python test, and BashSyntaxError, a
    ValueError, when the Bash grammar cannot read a Bash test's words."""
    if path.endswith(".py"):
        # A lone CR ends a line of Python, so tokenize reads it as the parser does only through universal newlines.
        tokens = tokenize.generate_tokens(io.StringIO(text, newline=None).readline)
        return " ".join(token.string for token in tokens if token.type != tokenize.COMMENT)
    if path.endswith(".ps1"):
        # PowerShell ends a line comment at CR as at LF, so a call after a lone CR that ends a comment is code.
        return "\n".join(LINE_BREAK.split(_powershell_blanked(text, strings=False)))
    # Bash ends a comment at LF alone, so it runs on through a lone CR, and a `#` inside a word starts none.
    return uncommented_text(text)


def file_name(script: str) -> re.Pattern[str]:
    """A script's file name as a path's last segment, ignoring case: `tool.py` names neither `mytool.py` nor
    `tool.pyc`."""
    return re.compile(rf"(?<![\w.-]){re.escape(script)}(?![\w-])", re.IGNORECASE)


@dataclass
class Tests:
    """The suites the snapshot holds, read when a definition first needs them. A Python test `ast` or `tokenize`
    cannot read names nothing, and `unreadable` holds why, by its path."""

    files: dict[str, str]  # path -> text
    unreadable: dict[str, str] = field(default_factory=dict)  # path -> the reason it could not be read
    _python: dict[str, PythonTest] = field(default_factory=dict)
    _code: dict[str, str] = field(default_factory=dict)

    def python(self, path: str) -> PythonTest:
        if path not in self._python:
            try:
                self._python[path] = read_python_test(self.files[path])
            except (SyntaxError, ValueError) as error:
                self._unreadable(path, error)
                self._python[path] = PythonTest()
        return self._python[path]

    def code(self, path: str) -> str:
        if path not in self._code:
            try:
                self._code[path] = _code_text(path, self.files[path])
            except (tokenize.TokenError, SyntaxError, ValueError) as error:
                self._unreadable(path, error)
                self._code[path] = ""
        return self._code[path]

    def _unreadable(self, path: str, error: Exception) -> None:
        self.unreadable.setdefault(path, failed_line(error).removeprefix("FAILED "))

    def names(self, definition: Definition) -> bool:
        if definition.path.endswith(".py"):
            return self._names_python(definition)
        return self._names_shell(definition)

    def imports(self, path: str, module: str) -> bool:
        return path.endswith(".py") and module in self.files[path] and module in self.python(path).modules()

    def runs(self, script: str) -> bool:
        """Whether a test names a script's file name outside a comment, which is how a test runs it."""
        name = file_name(script)
        return any(name.search(self.files[path]) and name.search(self.code(path)) for path in self.files)

    def of_file(self, definition: Definition) -> str:
        """The tests that import the definition's module or name its file, those named after the file first, then
        those beside it, at most MAX_RELATED_TESTS and then `and <n> more` for the rest, or `none`: where a reviewer
        looks for one that reaches it through a caller."""
        script = definition.path.rpartition("/")[2]
        module = script.removesuffix(".py") if script.endswith(".py") else ""
        name = file_name(script)
        found = [
            path for path in self.files if name.search(self.files[path]) or (module and self.imports(path, module))
        ]
        nearest = _nearest_first(definition, found)
        return listed_names(nearest, limit=MAX_RELATED_TESTS, line=str) or "none"

    def _names_python(self, definition: Definition) -> bool:
        script = definition.path.rpartition("/")[2]
        module = script.removesuffix(".py")
        if definition.kind == "function" and definition.name == "main" and self.runs(script):
            return True
        for path in self.files:
            if not self.imports(path, module):
                continue
            test = self.python(path)
            if definition.owner is None:
                if test.names(module, definition.name):
                    return True
            elif test.names(module, definition.owner) and (
                definition.name.startswith("__") or definition.name in test.attributes
            ):
                return True
        return False

    def _names_shell(self, definition: Definition) -> bool:
        script = definition.path.rsplit("/", 1)[-1]
        flags = re.IGNORECASE if definition.path.endswith(".ps1") else 0
        word = re.compile(rf"(?<![\w-]){re.escape(definition.name)}(?![\w-])", flags)
        name = file_name(script)
        return any(name.search(text) and word.search(self.code(path)) for path, text in self.files.items())


def _nearest_first(definition: Definition, paths: Iterable[str]) -> list[str]:
    """`paths` with the suites named after the definition's file first, then those beside it."""
    folder, _, script = definition.path.rpartition("/")
    stem = script.rpartition(".")[0].casefold()
    return sorted(
        paths, key=lambda path: (stem not in path.rpartition("/")[2].casefold(), path.rpartition("/")[0] != folder)
    )


def unread_suites(excluded: dict[str, str]) -> dict[str, str]:
    """Each suite under a suite root the snapshot leaves out, by its repository path, and the reason it records:
    no test in one is read, so a definition only it tests is listed as untested."""
    roots = [glob_matcher(f"{suite_root}/**/*") for suite_root in SUITE_ROOTS]
    return {
        path: reason
        for path, reason in sorted(excluded.items())
        if not path.startswith(FIXTURES) and is_suite(path) and any(root(path) for root in roots)
    }


def unread_part(definition: Definition, unread: dict[str, str]) -> str:
    """What an `UNTESTED` entry adds when the snapshot leaves suites out, which may test the definition."""
    if not unread:
        return ""
    reasons = ", ".join(sorted(set(unread.values())))
    shown = listed_names(_nearest_first(definition, unread)[:MAX_RELATED_TESTS], line=str)
    return f", suites the snapshot leaves out {len(unread)} ({reasons}), such as {shown}"


def suites(root: Path) -> dict[str, str]:
    """Each suite the snapshot holds, by its repository path, and its text: those at their own path, and those kept in
    an agent-configuration folder at the path the snapshot holds them at. The suite roots do not overlap, and the
    fixtures are never listed, so a folder it cannot list inside them is never met and no fixture suite is kept."""
    found: dict[str, str] = {}
    for suite_root in SUITE_ROOTS:
        for path in file_presence.matching(
            root, f"{suite_root}/**/*", skip=lambda folder: f"{folder.relative_to(root).as_posix()}/" == FIXTURES
        ):
            relative = path.relative_to(root).as_posix()
            if not is_suite(relative) or not file_presence.is_present(path, other_is_absent=True):
                continue
            found[relative] = path.read_bytes().decode("utf-8", errors="replace")
    roots = [glob_matcher(f"{suite_root}/**/*") for suite_root in SUITE_ROOTS]
    for relative, path in snapshot_held(root).items():
        if relative.startswith(FIXTURES) or not is_suite(relative) or not any(within(relative) for within in roots):
            continue
        if file_presence.is_present(path, other_is_absent=True):  # a lazy snapshot holds only what it fetched
            found[relative] = path.read_bytes().decode("utf-8", errors="replace")
    return dict(sorted(found.items()))


def imported_names(module: ast.Module) -> set[str]:
    """The names a Python module's imports bind, anywhere in it: `import a.b` binds `a`, and `from a import b`
    binds `b`."""
    names: set[str] = set()
    for node in ast.walk(module):
        if isinstance(node, ast.Import):
            names.update(alias.asname or alias.name.split(".", 1)[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.update(alias.asname or alias.name for alias in node.names)
    return names


def converted_calls(
    change: FileChange, lines: list[str], added: list[int], imported: set[str]
) -> list[tuple[int, str]]:
    """Each call one of `added` makes, by its line, through a name an import binds, to a callee the lines replacing a
    removed block call more often than that block did: a call site routed through a shared helper, such as a write
    through `json_writer`. Calls are counted as call sites, so converting one site beside another that already
    called the helper still counts. The diff does not pair an added line with the line it replaced, so every site of
    such a callee among the replacing lines is named, the unchanged one with the converted one.

    A callee whose count did not rise may still have been converted to, when the replacing lines drop a call to
    another callee and add a site of this one whose text no removed line holds: one helper site removed and another
    converted leaves the count where it was. Which added site is the conversion is ambiguous then, so each such site
    is named. Sites the replacing lines only reorder or rewrite, with no other call gone, convert nothing."""
    wanted = set(added)
    found: set[tuple[int, str]] = set()
    for run in replacing_runs(change):
        if wanted.isdisjoint(run):
            continue
        removed = change.replaced[run[0]]
        sites = {line: CALL.findall(lines[line - 1]) for line in run}
        before = Counter(CALL.findall("\n".join(removed)))
        after = Counter(callee for calls in sites.values() for callee in calls)
        grown = {callee for callee, count in after.items() if count > before[callee]}
        dropped = {callee for callee, count in before.items() if count > after[callee]}
        removed_sites = Counter(text.strip() for text in removed)
        found.update(
            (line, callee)
            for line, calls in sites.items()
            if line in wanted
            for callee in calls
            if callee.split(".", 1)[0] in imported
            and (callee in grown or (dropped - {callee} and not removed_sites[lines[line - 1].strip()]))
        )
    return sorted(found)


def replacing_runs(change: FileChange) -> list[list[int]]:
    """Each run of added lines that directly follows one removed block, in line order. Every line of a run holds the
    one tuple `_read_hunk` made for its block, so a run ends where the tuple does, even beside a block of equal text."""
    runs: list[list[int]] = []
    for line in sorted(change.replaced):
        previous = runs[-1][-1] if runs else None
        if previous == line - 1 and change.replaced[previous] is change.replaced[line]:
            runs[-1].append(line)
        else:
            runs.append([line])
    return runs


def converted_entry(change: FileChange, definition: Definition, calls: list[tuple[int, str]], related: str) -> str:
    """The block for a changed definition a test names whose change converts a call site, which the reviewer checks
    a test pins."""
    sites = ", ".join(f"{callee} at line {line}" for line, callee in calls)
    hunk = change.added[calls[0][0]]
    return (
        f"CONVERTED {change.path}:{definition.line} {definition.kind} "
        f"{f'{definition.owner}.' if definition.owner else ''}{definition.name}, a test names it, converted calls "
        f"{sites}, hunk {hunk.header}, tests of its file {related}\n{_excerpt(hunk.text)}\n"
    )


def _found(change: FileChange, definition: Definition, text: str, *, tested: bool = False) -> Found:
    """A definition's entry, named as its text names it."""
    owner = f"{definition.owner}." if definition.owner else ""
    name = f"{definition.kind} {owner}{definition.name}"
    if len(name) > MAX_NAME_CHARACTERS:
        name = f"{name[: MAX_NAME_CHARACTERS - 1]}…"
    return Found(change.path, definition.line, name, text, tested)


def _whole_file(change: FileChange, text: str) -> Found:
    return Found(change.path, None, "the whole file", text)


def _definitions(path: str, text: str) -> list[Definition]:
    return python_definitions(path, text) if path.endswith(".py") else shell_definitions(path, text)


def _line_ranges(lines: list[int]) -> str:
    if not lines:
        return "none (it only removes lines)"
    ranges: list[list[int]] = []
    for line in lines:
        if ranges and line == ranges[-1][1] + 1:
            ranges[-1][1] = line
        else:
            ranges.append([line, line])
    shown = ",".join(str(first) if first == last else f"{first}-{last}" for first, last in ranges[:MAX_LINE_RANGES])
    return shown + (",…" if len(ranges) > MAX_LINE_RANGES else "")


def _excerpt(text: str) -> str:
    return text if len(text) <= MAX_HUNK_CHARACTERS else text[:MAX_HUNK_CHARACTERS] + "…"


def excluded_entry(change: FileChange, reason: str) -> str:
    """The block for a changed script the snapshot leaves out for `reason`, which the reviewer judges from the diff.
    A copy's says its hunks hold only its changes against its source, or that it has none, so no line of it is read."""
    headers = ", ".join(hunk.header for hunk in change.hunks) or "none"
    copy = ""
    if change.copied_from is not None and change.hunks:
        copy = f", copied from {change.copied_from}, so they hold only its changes against it and no line it keeps"
    elif change.copied_from is not None:
        copy = f", copied from {change.copied_from} with no patch, so no line of it is in the diff"
    first = f"\n{_excerpt(change.hunks[0].text)}" if change.hunks else ""
    return (
        f"EXCLUDED {change.path}: the snapshot leaves it out ({reason}), so no definition in it was read; review its "
        f"hunks from the diff, hunks {headers}{copy}{first}\n"
    )


def untested_entry(
    change: FileChange, definition: Definition, found: Changed, related: str, unread: str, text: str
) -> str:
    """The block for a changed definition no test names, `related` its file's tests and `unread` what unread_part
    adds. A copy's says it was read whole, so a line of it outside the copy's hunks, which hold only its changes
    against its source, is no added line a finding could sit on; one no hunk changes gives the definition's own lines
    from `text`, the head, in place of a hunk."""
    copy = ""
    if change.copied_from is not None:
        copy = f", copied from {change.copied_from} and read whole, so a line outside its hunks is no added line"
    added = "none in its hunks" if change.copied_from is not None and not found.added else _line_ranges(found.added)
    if found.hunk is None:
        header, shown = "none", "\n".join(text.split("\n")[definition.start - 1 : definition.end])
    else:
        header, shown = found.hunk.header, found.hunk.text
    return (
        f"UNTESTED {change.path}:{definition.line} {definition.kind} "
        f"{f'{definition.owner}.' if definition.owner else ''}{definition.name}, added lines {added}, hunk {header}, "
        f"tests of its file {related}{copy}{unread}\n{_excerpt(shown)}\n"
    )


def entries(root: Path, files: list[FileChange], unreadable: dict[str, str] | None = None) -> list[Found]:
    """One entry for each changed script the snapshot leaves out by a recorded exclusion, then for each changed
    definition no test names, and for each changed Python file `ast` cannot read or changed Bash file the Bash grammar
    refuses; `unreadable` gains each test it
    consulted and could not read, with the reason. A changed script the snapshot lacks without a recorded exclusion,
    a link to nothing included, raises MissingEvidence naming it as not held, and one of another kind, or that a stat
    cannot examine, raises it naming that."""
    changes = [
        change
        for change in files
        if change.path.endswith(SCRIPT_SUFFIXES) and not change.path.startswith(FIXTURES) and not is_suite(change.path)
    ]
    if not changes:
        return []
    excluded = snapshot_exclusions(root)
    # A path the manifest leaves out is never written, so a file that answers at it is another path's, as the kept
    # spelling of a name-collision is on a case-insensitive file system: it is withheld, never read.
    withheld = [change for change in changes if change.path in excluded]
    for change in changes:
        reason = None if change.path in excluded else file_presence.refusal_reason(change.head)
        if reason == file_presence.MISSING:
            raise MissingEvidence(
                f"the snapshot holds no {json_writer.dumps(change.path)}, which the diff leaves at the head"
            )
        if reason is not None:
            raise MissingEvidence(f"the snapshot's {json_writer.dumps(change.path)} {reason}")
    found = [_whole_file(change, excluded_entry(change, excluded[change.path])) for change in withheld]
    unread = unread_suites(excluded)
    changes = [change for change in changes if change not in withheld]
    tests = Tests(suites(root), {} if unreadable is None else unreadable)
    for change in changes:
        # The diff's hunks number a line as git does, ending it at LF alone, so a CRLF is one line end and a lone CR
        # part of its line; each reader below splits the text at LF to number its lines the same way. Python's parser
        # ends a line at a lone CR too, so a Python file holding one is numbered past git's hunks after it; no file
        # here holds one. A PowerShell header after a lone CR is read, and numbered at LF as git numbers it.
        text = change.head.read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n")
        try:
            definitions = _definitions(change.path, text)
        except (SyntaxError, ValueError) as error:
            reason = failed_line(error).removeprefix("FAILED ")
            found.append(_whole_file(change, f"UNPARSED {change.path}: {reason}\n"))
            continue
        changed = changed_definitions(change, definitions, text)
        if change.copied_from is not None:
            # The checkout route's diff gives a copy as an added file, every line added, so every definition it
            # holds is changed; its hunks here hold only its changes against its source, so read it whole.
            for definition in definitions:
                changed.setdefault(definition, Changed([], None))
        lines = program_lines(text)
        imported = imported_names(parse_python(text)) if change.path.endswith(".py") else set()
        for definition in sorted(changed, key=lambda item: item.line):
            if tests.names(definition):
                calls = converted_calls(change, lines, changed[definition].added, imported)
                if calls:
                    block = converted_entry(change, definition, calls, tests.of_file(definition))
                    found.append(_found(change, definition, block, tested=True))
                continue
            related, left_out = tests.of_file(definition), unread_part(definition, unread)
            block = untested_entry(change, definition, changed[definition], related, left_out, text)
            found.append(_found(change, definition, block))
    return found


def render(blocks: list[str], unread: list[str] | None = None) -> str:
    """The file the route's reviewer reads: the lines of `unread` naming the files it refused or could not read,
    within their own bound, then each entry given, then how many past the bound were not."""
    given = [unread_lines(unread)] if unread else []
    given.extend(blocks[:MAX_ENTRIES])
    if len(blocks) > MAX_ENTRIES:
        given.append(f"OMITTED {len(blocks) - MAX_ENTRIES} more entries past the first {MAX_ENTRIES}\n")
    return "\n".join(given)


def as_data(found: Sequence[Found]) -> list[dict[str, str | int | None]]:
    """The entries as a review reads them, each past the first MAX_TEXTS without its text."""
    return [
        {
            "path": entry.path,
            "line": entry.line,
            "name": entry.name,
            **({"text": entry.text.removesuffix("\n")} if index < MAX_TEXTS else {}),
        }
        for index, entry in enumerate(found)
    ]


def _run() -> int:
    parser = argparse.ArgumentParser(description="List the changed functions no test names.")
    parser.add_argument("--source-root", required=True, type=Path)
    arguments = parser.parse_args()
    unset = unset_variables_line()
    if unset:
        print(unset)
        return FAILURE_STATUS
    require_snapshot(arguments.source_root)
    diff = file_presence.read_regular(Path(os.environ[DIFF_VARIABLE])).decode("utf-8", errors="replace")
    changes, refused = read_diff(diff, arguments.source_root)
    unreadable: dict[str, str] = {}
    found = entries(arguments.source_root, changes, unreadable)
    data = os.environ.get(ENTRIES_VARIABLE)
    bound = MAX_TEXTS if data else MAX_ENTRIES
    unread = [f"UNREADABLE {json_writer.dumps(path)}: {reason}" for path, reason in sorted(unreadable.items())]
    unread.extend(refusal_line(path, "no definition in it was read") for path in refused)
    print(f"UNTESTED {len(found)} given={min(len(found), bound)}")
    if not found and not refused:
        return 1
    if data:
        # A review numbers these and has each answered, so those no test names come before those a test does.
        ordered = sorted(found, key=lambda entry: entry.tested)
        Path(data).write_bytes(json_writer.dumps(as_data(ordered)).encode("utf-8"))
    text = render([] if data else [entry.text for entry in found], unread)
    if text:
        Path(os.environ[OUTPUT_VARIABLE]).write_bytes(text.encode("utf-8"))
    return 0


def main() -> int:
    return run_condition(_run)


if __name__ == "__main__":
    run_main(main, newline="\n")
