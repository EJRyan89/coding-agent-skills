"""The statements a change renames or removes, read from its diff, and the lines of a text that still state one.

implement-change's `local_checks.py` sweeps the repository's text for them before a push, and review-repository's
`doc_passages.py`, the documentation-drift route's condition, gives its reviewer each document line that states one, so
the author and the reviewer read hits of the same statements, the reviewer's only in the documents its condition reads
and with no option or word of a changed script the snapshot leaves out, such as one past its size limit. A line that
states one is for its reader to judge: the old statement may be history, or another thing's of the same name.

The extraction is conservative: a statement it misses is left to review and the audits, but one it gives wrongly would
make a sweep nobody reads. It reads only the removed lines of a changed file that is not a suite, by suite_names'
rule, or a copy, whose removed lines its source keeps, and gives the following; a caller leaves out the files whose
statements are no one's to keep, such as another repository's tree a test reads:

    path        a deleted or renamed file's old path, whole, as unified_diff reads it: from a `---` or
                `rename from` line, or, for a file neither names, such as a deleted binary or empty file, its
                `diff --git` line; a copy's source, which the change keeps, is none
    identifier  a top-level `def` or `class` a removed Python line opens, of a public name in more than one part (an
                inner `_` or an inner capital, as `run_check` or `FileDiff`), so a removed `render` does not match
                every sentence that says render, and only when no added line of the diff defines the name again at
                the top of a module, so a moved definition is no statement removed
    option      a long option a removed Python line declares with argparse's `add_argument`, such as
                `"--title-file"`, that the changed file's new text no longer quotes; an option a script passes to
                another program, such as git's, is that program's
    word        an upper-case word of four or more characters, such as `NOT_READY`, opening a string a removed script
                line holds, that the changed file's new text no longer holds at all
    exit        a code of a row a Python file's hunks remove from an `Exit status:` table (`  <code>  <meaning>`
                under that heading, as exit_status_table's `row_codes` reads one), when no such table of the file's
                new text gives the same code; the file's text before the change is built from its new text and its
                hunks, so a heading above a hunk counts, and a numbered row under any other heading is none; where
                the new text cannot be read, or is not the one the hunks were taken against, the tables are read from
                the hunks alone, so a row whose heading no hunk shows is none

A text states an identifier only where it is not an attribute (`path.read_text` is another thing's), a path only
where no folder precedes it (`.github/SECURITY.md` is another file than `SECURITY.md`, a link's `../` is none). An
option, a word, and an exit code are a script's, so a text states one only when it also names that script's file
name anywhere, and an exit code only where it says `exit <code>`, `exits <code>`, `exit status <code>`, or
`exit code <code>`. A text names a script by its whole file name, never as the end of a longer one
(`review_config.py` does not name `config.py`). A changed file whose new text cannot be read gives no option
and no word.

Stated limits, each a form the sweep does not see: a path unified_diff refuses, which its caller names instead, and
a file name that is not UTF-8, which no text's line matches.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass

import whole_number
from diff_paths import HUNK_HEADER
from exit_status_table import ROW as EXIT_ROW
from exit_status_table import row_codes
from suite_names import SUITE_EXTENSIONS, is_suite_name
from text_lines import LINE_BREAK, LINE_FEED, line_index, line_starts
from unified_diff import FileDiff

PATH, IDENTIFIER, OPTION, WORD, EXIT = "path", "identifier", "option", "word", "exit"
# The kinds a text states only where it also names the changed script.
SCRIPT_KINDS = frozenset({OPTION, WORD, EXIT})
TOP_DEFINITION = re.compile(r"^(?:async\s+def|def|class)\s+([A-Za-z_]\w*)")
# A name in more than one part: an inner underscore, or a capital after a lower-case letter or a digit.
MULTI_PART = re.compile(r"[a-z0-9]_[A-Za-z0-9]|[a-z0-9][A-Z]")
QUOTED_OPTION = re.compile(r"""["'](--[a-z][a-z0-9]*(?:-[a-z0-9]+)*)["']""")
# An argparse declaration, the one place a script names an option it takes rather than one it passes on.
DECLARES_OPTION = re.compile(r"\badd_argument\(")
# A string literal that opens with an upper-case word, its prefix f, r, or b in either case aside.
OPENING_WORD = re.compile(r"""(?<![\w])[fFrRbB]{0,2}["']([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*)(?=[\s"'{:]|$)""")
MIN_WORD_LENGTH = 4
# The most digits a hunk header's line number has: git numbers no file past a billion lines.
LINE_NUMBER_DIGITS = 10
# A line that is no table's, which opens each hunk when the hunks are read alone, since the lines between are unknown.
HUNK_GAP = "@@"
# A hunk header's new side: the line it starts at, and how many lines it holds, one when it gives no count.
NEW_RANGE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


@dataclass(frozen=True)
class Statement:
    """One thing the change renames or removes: its kind, its text, and the changed file it was removed from."""

    kind: str
    text: str
    source: str

    @property
    def script(self) -> str:
        """The changed file's name, which a text names for an option, a word, or an exit code to be the script's."""
        return self.source.rsplit("/", 1)[-1]

    def pattern(self) -> re.Pattern[str]:
        """Where a line states it: as a whole word or path, or, for an exit code, after an exit word."""
        text = re.escape(self.text)
        if self.kind == EXIT:
            return re.compile(rf"(?i)\bexit(?:s|ed)?(?:\s+(?:with|status|code))*\s+`?{text}\b")
        if self.kind == PATH:
            # Not inside a longer path, so a file moved into a folder does not match its new path; a relative link's
            # `./` or `../` is no folder.
            return re.compile(rf"(?:(?<![\w./-])|(?<=\./)){text}(?![\w/-])")
        if self.kind == IDENTIFIER:
            # Not an attribute, so a removed function `read_text` does not match every `path.read_text`.
            return re.compile(rf"(?<![\w.-]){text}(?![\w-])")
        return re.compile(rf"(?<![\w-]){text}(?![\w-])")


def removed_lines(file: FileDiff) -> Iterator[str]:
    """The text of each line the file's hunks remove."""
    for line in file.lines:
        if line.startswith("-") and not HUNK_HEADER.match(line):
            yield line[1:]


def added_lines(file: FileDiff) -> dict[int, str]:
    """Each line the file's hunks add, by its line number in the new text. A hunk header numbering a line past
    LINE_NUMBER_DIGITS digits raises ValueError, so no line is numbered wrongly."""
    added: dict[int, str] = {}
    number = 0
    for line in file.lines:
        if match := HUNK_HEADER.match(line):
            number = whole_number.read(
                match.group(1),
                ValueError(f"a hunk header numbers its lines past any file's: {match.group(0)}"),
                limit=LINE_NUMBER_DIGITS,
            )
        elif line.startswith("+"):
            added[number] = line[1:]
            number += 1
        elif not line.startswith(("-", "\\")):
            number += 1
    return added


def _defined_again(files: Sequence[FileDiff]) -> set[str]:
    """Each name an added line of the diff defines at the top of a module."""
    return {
        match.group(1) for file in files for line in added_lines(file).values() if (match := TOP_DEFINITION.match(line))
    }


def _identifiers(file: FileDiff, again: set[str]) -> Iterator[str]:
    for line in removed_lines(file):
        if (match := TOP_DEFINITION.match(line)) is not None:
            name = match.group(1)
            if not name.startswith("_") and MULTI_PART.search(name) and name not in again:
                yield name


def _option_candidates(file: FileDiff) -> list[str]:
    """Each long option a removed line declares with argparse, once, in order."""
    found: dict[str, None] = {}
    for line in removed_lines(file):
        if DECLARES_OPTION.search(line):
            found.update(dict.fromkeys(QUOTED_OPTION.findall(line)))
    return list(found)


def _word_candidates(file: FileDiff) -> list[str]:
    """Each upper-case word of MIN_WORD_LENGTH or more that opens a string a removed line holds, once, in order."""
    found: dict[str, None] = {}
    for line in removed_lines(file):
        found.update(dict.fromkeys(word for word in OPENING_WORD.findall(line) if len(word) >= MIN_WORD_LENGTH))
    return list(found)


def _still_quoted(option: str, new_text: str) -> bool:
    return f'"{option}"' in new_text or f"'{option}'" in new_text


def _still_held(word: str, new_text: str) -> bool:
    return re.search(rf"(?<![\w-]){word}(?![\w-])", new_text) is not None


def _sides(file: FileDiff, text: str) -> tuple[list[str], set[int], list[str]] | None:
    """The file's lines before the change, built from `text`, its text after it, and its hunks, with the index of each
    line there the hunks remove, and its lines after it, each read at LF alone and without the CR before it, as the
    diff holds them; None where a hunk's context or added lines are not `text`'s at the lines its header numbers, so
    the text is not the one the diff was taken against. A hunk header numbering a line past LINE_NUMBER_DIGITS
    digits raises ValueError, as `added_lines` does."""
    after = [line.removesuffix("\r") for line in text.split("\n")]
    before: list[str] = []
    removed: set[int] = set()
    copied = 0
    for line in file.lines:
        if match := NEW_RANGE.match(line):
            start = whole_number.read(
                match.group(1),
                ValueError(f"a hunk header numbers its lines past any file's: {match.group(0)}"),
                limit=LINE_NUMBER_DIGITS,
            )
            # A hunk that adds or keeps no line starts after the line its header numbers, any other one at it.
            first = start if match.group(2) == "0" else start - 1
            if first < copied:
                return None
            before.extend(after[copied:first])
            copied = first
        elif line.startswith("-"):
            removed.add(len(before))
            before.append(line[1:])
        elif line and not line.startswith("\\"):
            # An empty line is the end the diff's last newline leaves: git writes a blank line of a hunk as " ".
            if copied >= len(after) or after[copied] != line[1:]:
                return None
            if not line.startswith("+"):
                before.append(line[1:])
            copied += 1
    before.extend(after[copied:])
    return before, removed, after


def _hunk_sides(file: FileDiff) -> tuple[list[str], set[int], list[str]]:
    """The lines the file's hunks show before and after the change, as `_sides` gives them, each hunk opened by a line
    that is no table's, so a table is read only as far as a hunk shows it."""
    before: list[str] = []
    removed: set[int] = set()
    after: list[str] = []
    for line in file.lines:
        if HUNK_HEADER.match(line):
            before.append(HUNK_GAP)
            after.append(HUNK_GAP)
        elif line.startswith("-"):
            removed.add(len(before))
            before.append(line[1:])
        elif line and not line.startswith("\\"):
            if not line.startswith("+"):
                before.append(line[1:])
            after.append(line[1:])
    return before, removed, after


def _exit_codes(file: FileDiff, text: str | None) -> Iterator[str]:
    """Each code of a row of an `Exit status:` table the file held before the change that its hunks remove, when no
    such table of its text after the change gives the same code. Where `text` is None or not the one the diff was taken
    against (`_sides`), the tables are read from the hunks alone (`_hunk_sides`), so a row whose heading no hunk
    shows above it is none."""
    sides = None if text is None else _sides(file, text)
    before, removed, after = _hunk_sides(file) if sides is None else sides
    kept = set(row_codes(after).values())
    for index, code in row_codes(before).items():
        if index in removed and code not in kept:
            yield code


def statements(files: Sequence[FileDiff], new_text: Callable[[FileDiff], str | None]) -> list[Statement]:
    """Each statement the diff's files rename or remove, once for each changed file it was removed from, in diff
    order, so a document naming only the second of two scripts that drop the same word still states it. `new_text`
    gives a changed file's text after the change, asked only for a file a removed line of which holds an option, a
    word, or, in a Python file, a line in an exit row's form: "" for a deleted file, None for one it cannot read,
    which then gives no option and no word, and its exit codes from its hunks alone."""
    again = _defined_again(files)
    found: dict[tuple[str, str, str], Statement] = {}

    def add(kind: str, text: str, source: str) -> None:
        found.setdefault((kind, text, source), Statement(kind, text, source))

    for file in files:
        if file.old is not None and file.old != file.new:
            add(PATH, file.old, file.path)
        name = file.path.rsplit("/", 1)[-1]
        # A copy's removed lines are its source's, which the change keeps.
        if file.copied_from is not None or is_suite_name(name) or not name.endswith(tuple(SUITE_EXTENSIONS)):
            continue
        python = file.path.endswith(".py")
        if python:
            for name in _identifiers(file, again):
                add(IDENTIFIER, name, file.path)
        options = _option_candidates(file) if python else []
        words = _word_candidates(file)
        rows = python and any(EXIT_ROW.match(line) for line in removed_lines(file))
        # The new text is read only when a removed line holds an option, a word, or an exit row to look for in it.
        text = new_text(file) if options or words or rows else None
        if rows:
            for code in _exit_codes(file, text):
                add(EXIT, code, file.path)
        if text is None:
            continue
        for option in options:
            if not _still_quoted(option, text):
                add(OPTION, option, file.path)
        for word in words:
            if not _still_held(word, text):
                add(WORD, word, file.path)
    return list(found.values())


def search_terms(found: Sequence[Statement]) -> list[str]:
    """A fixed string each text stating one of `found` holds, for a search that narrows the files to read: a path's
    or an identifier's own text, and for an option, a word, or an exit code the script's file name, which `stated_at`
    requires of a text that states one, so a short code such as `3` does not select every file."""
    return sorted({statement.script if statement.kind in SCRIPT_KINDS else statement.text for statement in found})


def stated_at(
    text: str,
    found: Sequence[Statement],
    skipped: frozenset[int] = frozenset(),
    within: frozenset[int] | None = None,
) -> list[tuple[int, str, Statement]]:
    """Each line of `text` that states one of `found`, once for each statement it states, in the order of `found`, with
    the line itself and its number as git gives it, at LF alone, as a diff's added lines and the code-review core's
    cited lines number it: a line ends where `text_lines` ends one, at a CR, an LF, or the pair, so a statement after a
    lone CR is found on its own line, but shares its number with the line the CR ends. A line in `skipped`, such as one
    the change itself adds, read in git's numbering, is left out, and with `within`, so is a line whose number as
    `text_lines` and Python count it, from 1, is not in it, such as one outside a Python file's docstrings. An option,
    a word, or an exit code counts only in a text that names its script's file name."""
    named = {
        statement.script: re.search(rf"(?<![\w.-]){re.escape(statement.script)}(?![\w-])", text) is not None
        for statement in found
        if statement.kind in SCRIPT_KINDS
    }
    patterns = [
        (statement, statement.pattern())
        for statement in found
        if statement.kind not in SCRIPT_KINDS or named[statement.script]
    ]
    hits: list[tuple[int, str, Statement]] = []
    if not patterns:
        return hits
    numbered = line_starts(text, LINE_FEED)
    for index, (start, line) in enumerate(zip(line_starts(text), LINE_BREAK.split(text), strict=True), start=1):
        number = line_index(numbered, start) + 1
        if number in skipped or (within is not None and index not in within):
            continue
        hits.extend((number, line, statement) for statement, pattern in patterns if pattern.search(line))
    return hits
