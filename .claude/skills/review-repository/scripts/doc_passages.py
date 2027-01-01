"""The documentation-drift route's condition: find the passages of this repository's documents that name what a pull
request changes, so the reviewer compares each one with the change.

    python -B doc_passages.py --source-root <snapshot>

A review runs it as a specialists manifest's condition. Its environment names the pull request's unified diff in
CODE_REVIEW_DIFF_FILE and the file to write in CODE_REVIEW_CONDITION_OUTPUT. From the diff it takes the names to look
for: each changed script's file name (`skill_evals.py`) and, for Python, its module name (`skill_evals`), a renamed
script's old ones as well as its new, and each top-level function or class a hunk adds, removes, or changes inside:
a `def`/`class` line a hunk adds or removes, and for each added or removed line the top-level definition it sits in,
the last `def`/`class` line above it in the hunk, a context line included, or, above every such line, the hunk
header's function context. It searches the documents under the snapshot (the
top-level Markdown and `.github/`'s, `docs/`, the agent definitions, and every skill's SKILL.md and references, a
repository skill's included, but no release's notes or evaluation results) for those names, but only where a document
writes code: inside a code span or a code block, fenced or indented. A file name counts as a path's last segment there;
a module, function, or class name counts as the whole span, a call (`name(`), or a dotted part (`module.name`). Prose
never counts, nor `main`, which every entry point defines, nor a name shorter than MIN_NAME_LENGTH, so a name that is
also a common word does not match every sentence that uses the word. A suite's names, by validation's rule, are left
out.

A document the snapshot records leaving out, such as `CLAUDE.md`, `AGENTS.md`, and every repository skill's SKILL.md
and references, which it leaves out as `agent-instruction` so no reviewer reads them, cannot be searched. A changed
script kept in an agent-configuration folder, such as a repository skill's, is read where the snapshot holds it, at the
path its manifest's `held` records, as conditions.read_files places it. When the diff
gives a name, each such document its globs match gets an `EXCLUDED <document>: the snapshot leaves it out (<reason>),
so no passage in it was searched; judge from the diff whether it may name what changed` line, listed first, which
opens the route as a passage does, so a route never closes as "no passage names the change" over a document it never
read.

It writes each matching passage (a paragraph, a list item, a blockquote, a table row, a heading, or a code block) as
`PASSAGE <document>:<line> names <name> (<kind> in <changed file>), hunk <header> at new lines <first>-<last>`, with
`, renamed from <old path>` after the changed file when the name is a renamed script's old one, then the passage, at
most MAX_PASSAGES of them taken in turn from each name, the names fewest passages name first, with an `OMITTED <n>`
line for the rest.

It reads the diff through conditions.read_files, so a changed file whose path could name a file outside the snapshot
gives no name, and gets a `REFUSED <path>: a path that could name a file outside the snapshot, so no name in it was
looked for; judge it from the diff` line instead, listed first, at most unified_diff.UNREAD_BYTES of them with an
`OMITTED <n> more files not read` line for the rest, which opens the route as a passage does, so a route never closes
over a file whose names no one looked for.

A changed or deleted script that is no suite, fixture, or copy, whose changed lines GitHub gives no patch for, gives
only the names its path holds, so it gets a `PATCH_LEFT_OUT <file>: GitHub gives no patch for it, so only its file name
was looked for; <where>` line after the REFUSED ones, within their bound, where `<where>` is as
conditions.left_out_lines says. It opens the route too.

A file the change copies from another, which GitHub's files API lists as copied and a review writes as git's copy block,
holds in its hunks only its changes against its source, or no hunk when GitHub gives no patch, where the checkout's
diff gives every line of it as added. So a Python copy's top-level functions and classes, but a suite's, are read
whole from the snapshot, after those its hunks give, and each name a copy gives adds `, copied from <source>` after
its changed file; a definition no hunk of the copy holds gives `hunk none at new lines <line>-<line>`, its own line,
which is no added line. A copy the snapshot leaves out cannot be read whole, so it gets a `COPY <file> copied from
<source>: the snapshot leaves it out (<reason>), so only the functions and classes its hunks add, remove, or change
were looked for, not those it keeps; judge from the diff whether a document may name one` line, or `..., and the diff
gives no patch for it, so no function or class in it was looked for; ...` when it has none, after the EXCLUDED lines,
which opens the route as a passage does, and the run prints `COPIES <n>` after its other lines when there is one. A
copy the snapshot neither holds nor records leaving out fails the review, as a missing changed script does.

It also gives the reviewer each line of the documents it searches that may still state what the change renames or
removes, as ejryan89-skill-core's `removed_statements.py` takes those statements from the diff: a deleted or renamed
file's old path, a removed identifier, a long option a script declares, a printed word, and an `Exit status:` code, each
as that module says, the statements implement-change's `local_checks.py` sweeps the repository for before a push, of
which this route gives a subset: the hits in the documents it searches, up to MAX_STATEMENTS. A line the pull request
adds is left out, and so is an option or a word of a changed file the snapshot records leaving out, such as one past
its size limit; a changed file it neither holds nor records leaving out fails the review, as a missing snapshot does.
Each is written as `STATEMENT <document>:<line> states <kind> <text> (removed from <changed file>)`, then the line,
after the EXCLUDED and COPY lines and before the passages, at most MAX_STATEMENTS of them in document order, with an
`OMITTED <n> more statements` line for the rest. A STATEMENT opens the route as a passage does, and the run prints
`STATEMENTS <found> given=<n>` when there is one.

A hunk header whose line number or count is not a whole number whole_number reads ends it with `FAILED ValueError:
the hunk header ... gives no line number`, or `... no line count`.

A snapshot it cannot read its evidence from, one that is not a directory or, when the diff gives a name, holds none of
the documents it searches, or whose manifest cannot be read, ends it with `FAILED MissingEvidence: <what is missing>`,
so an absent snapshot never reads as a change no document names.

Prints `PASSAGES <found> given=<n> excluded=<n>`.

Exit status:
  0  it wrote passages, statements, excluded documents, COPY lines, REFUSED lines, or PATCH_LEFT_OUT lines, which
     opens the route
  1  every changed file was read, every document it searches was read and none names what changed or states what
     it removed, and every Python copy was read whole, or the diff names nothing to look for, which closes the route
  2  a usage error or a last line FAILED <reason>, which fails the review
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "skills" / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import os
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass

import file_presence
import json_writer
from conditions import (
    DIFF_VARIABLE,
    FAILURE_STATUS,
    FIXTURES,
    OUTPUT_VARIABLE,
    SCRIPT_SUFFIXES,
    FileDiff,
    MissingEvidence,
    glob_matcher,
    is_suite,
    left_out_lines,
    read_files,
    refusal_line,
    require_snapshot,
    run_condition,
    snapshot_exclusions,
    unread_lines,
    unset_variables_line,
)
from markdown_sections import CODE, HEADING, TABLE_ROW, blocks, code_spans
from removed_statements import Statement, added_lines, stated_at, statements
from text_lines import LINE_BREAK, LINE_FEED, line_index, line_starts
from whole_number import read

# Readers of one line's code spans, each on a unit read alone or a line its own walk read as prose, where
# markdown_sections' prose_code_spans, the one reader of a document's spans, gives no column or masked line.
LANGUAGE_READER_ALLOWED = {
    "Unit.spans": (
        "reads one non-code block of the blocks walk, and needs each span's text_start offset in the unit's text; "
        "a code unit is read whole as code"
    ),
}

DUPLICATION_ALLOWED = {
    "EXIT_CONTRACT_EXEMPT": (
        ".claude/skills/review-repository/scripts/untested_functions.py and "
        ".claude/skills/review-repository/scripts/token_mentions.py speak the same condition protocol and state "
        "the same exemption; validation reads an exemption from the script it excuses, so none imports it"
    ),
}

EXIT_CONTRACT_EXEMPT = (
    "a code-review condition: exit 0 opens its route and 1 closes it, so a failure exits 2, which fails the review "
    "rather than silently closing the route"
)
# The documents searched, as globs under the snapshot; the route's `reads` in specialists.json declares the same.
DOCUMENTS = (
    "*.md",
    ".github/*.md",
    "docs/**/*.md",
    "agents/*.md",
    "skills/*/SKILL.md",
    "skills/*/references/**/*.md",
    ".claude/skills/*/SKILL.md",
    ".claude/skills/*/references/**/*.md",
)
# Records of the past or of results, not descriptions of the code: a release's notes describe what it shipped then,
# and the evaluation results are written by a tool.
RECORDS = frozenset({"docs/upgrade-notes.md", "docs/skill-evaluations.md"})
# Names shorter than this are words a document uses in code for other things (`run`, `id`), so they never count.
MIN_NAME_LENGTH = 4
# Every entry point defines main, and documents write `main` for the branch.
IGNORED_NAMES = frozenset({"main"})
# A reviewer compares each passage with the change in turn; past this many the comparisons cost more than reading the
# area whole, which the release audit does, and the file stays under the CONDITION_FILE_BYTES a review gives it.
MAX_PASSAGES = 20
# The document lines that may still state what the change removed which a reviewer is given, each a line to compare,
# so past this many the area is the release audit's.
MAX_STATEMENTS = 20
# A table row or a long paragraph is cut to this many characters around the name it matched.
MAX_PASSAGE_CHARACTERS = 1200

HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@ ?(.*)$")
DEFINITION = re.compile(r"^(async\s+def|def|class)\s+([A-Za-z_]\w*)")
# A table's delimiter row, which holds no passage. ejryan89-skill-core's markdown_sections' `blocks` splits a document
# into the blocks a passage is.
TABLE_SEPARATOR = re.compile(r"[ \t]*\|[ \t:|-]+\|[ \t]*")


@dataclass(frozen=True)
class Hunk:
    path: str
    header: str
    first: int
    last: int


@dataclass(frozen=True)
class Name:
    """A name to look for, what it names, and the hunk it relates to."""

    text: str
    kind: str  # "script", "module", "function", or "class"
    hunk: Hunk
    renamed_from: str | None = None  # the old path of the renamed file the hunk changes, when the name is that path's
    copied_from: str | None = None  # a copy's source, when the name is the copy's: its hunks hold only its changes

    def pattern(self) -> re.Pattern[str]:
        word = re.escape(self.text)
        if self.kind == "script":
            return re.compile(rf"(?<![\w.-]){word}(?![\w-])")
        return re.compile(rf"^{word}$|(?<![\w-]){word}(?=\()|(?<=\.){word}(?![\w-])|(?<![\w.-]){word}\.(?=\w)")


@dataclass(frozen=True)
class Unit:
    """A block of a document a passage is: its first line and its lines, and whether all of it is code."""

    line: int
    text: str
    code: bool

    def spans(self) -> list[tuple[int, str]]:
        """Each piece of code in the unit and where it starts in the text."""
        if self.code:
            return [(0, self.text)]
        return [(span.text_start, span.text.strip()) for span in code_spans(self.text)]


@dataclass(frozen=True)
class Passage:
    document: str
    unit: Unit
    name: Name
    at: int  # where in the unit's text the name matched


def _hunk(path: str, line: str, match: re.Match[str]) -> Hunk:
    """The hunk a header line opens, its numbers read through whole_number, so a number past its digit limit fails
    naming the header rather than with the interpreter's own error."""
    header = line[:80]
    first = read(match.group(1), ValueError(f"the hunk header {header!r} gives no line number"))
    count = (
        1
        if match.group(2) is None
        else read(match.group(2), ValueError(f"the hunk header {header!r} gives no line count"))
    )
    return Hunk(path, line.split(" @@", 1)[0] + " @@", first, first + max(count, 1) - 1)


def read_diff(files: list[FileDiff]) -> tuple[list[tuple[str, str]], list[Hunk], list[tuple[str, str, Hunk]]]:
    """The paths whose names to look for in diff order, each with the changed file's path, a renamed file's old path
    after its new one; the changed files' hunks; and each top-level definition a hunk adds, removes, or changes
    inside, as its keyword, its name, and that hunk.

    A definition a hunk changes inside is the one each added or removed line sits in: the last `def`/`class` line
    above it in the hunk, whatever its marker, since git names in the header the last top-level line before the
    hunk's first line, which is the function above when the changed one's `def` is a leading context line; or the
    header's when no such line is above it."""
    paths: list[tuple[str, str]] = []
    hunks: list[Hunk] = []
    definitions: list[tuple[str, str, Hunk]] = []
    for file in files:
        for named in (file.path, file.old):
            if named is not None and (named, file.path) not in paths:
                paths.append((named, file.path))
        current: Hunk | None = None
        enclosing: re.Match[str] | None = None
        for line in file.lines:
            if match := HUNK.match(line):
                current = _hunk(file.path, line, match)
                hunks.append(current)
                enclosing = DEFINITION.match(match.group(3))
            elif current is not None and line[:1] in {"+", "-", " "}:
                definition = DEFINITION.match(line[1:])
                if definition:
                    enclosing = definition
                if line[:1] != " " and enclosing is not None:
                    definitions.append((enclosing.group(1), enclosing.group(2), current))
    return paths, hunks, definitions


def _counts(text: str) -> bool:
    return len(text) >= MIN_NAME_LENGTH and text not in IGNORED_NAMES and not text.startswith("__")


def _defines(path: str) -> bool:
    """Whether a changed file's functions and classes are names to look for: a Python file that is no suite."""
    return path.endswith(".py") and not is_suite(path)


def _read_whole(file: FileDiff) -> bool:
    """Whether the file is a copy whose definitions are read whole from its head rather than from its hunks."""
    return file.copied_from is not None and file.new is not None and _defines(file.new)


def git_numbers(text: str) -> list[int]:
    """The number of each of `text`'s lines, as LINE_BREAK splits them, as git numbers it, at LF alone: the number a
    diff's hunks give it and the code-review core's `cited` reads it by, so a finding can cite the line named here. A
    line a lone CR ends shares its number with the line after it."""
    numbered = line_starts(text, LINE_FEED)
    return [line_index(numbered, start) + 1 for start in line_starts(text)]


def copy_definitions(file: FileDiff, text: str, hunks: list[Hunk]) -> list[tuple[str, str, Hunk]]:
    """Each top-level definition a copy holds, read from `text`, its head, line by line as read_diff reads an added
    line, since the checkout route's diff gives every line of a copy as added; each with the first of `hunks`, the
    copy's, whose new lines hold its line, or, as no hunk does, a hunk `none` at that line alone."""
    found: list[tuple[str, str, Hunk]] = []
    for number, line in zip(git_numbers(text), LINE_BREAK.split(text), strict=True):
        if definition := DEFINITION.match(line):
            hunk = next(
                (hunk for hunk in hunks if hunk.path == file.path and hunk.first <= number <= hunk.last),
                Hunk(file.path, "none", number, number),
            )
            found.append((definition.group(1), definition.group(2), hunk))
    return found


def names_to_find(files: list[FileDiff], head_text: Callable[[FileDiff], str | None]) -> list[Name]:
    """Each name a document may use for what the diff changes, once, with the hunk it relates to, in the order a
    passage is matched: the functions and classes, then the script file names, so a path names its file, then the
    modules. A renamed script's old names count as well as its new ones, since a document left naming the old file is
    the drift a rename leaves. A test file's names are left out: a document names a test as what holds a rule, which
    validation checks.

    A copy's hunks hold only its changes against its source, or there are none when GitHub gives no patch, where the
    checkout route's diff gives every line of it as added; so a Python copy's functions and classes are read whole
    from its head, which `head_text` gives as head_texts does, after those its hunks add, remove, or change. A copy
    the snapshot leaves out, for which `head_text` gives None, is read from its hunks alone, as unread_copies says.
    """
    paths, hunks, definitions = read_diff(files)
    for file in files:
        if _read_whole(file):
            text = head_text(file)
            if text is not None:
                definitions.extend(copy_definitions(file, text, hunks))
    copied = {file.path: file.copied_from for file in files if file.copied_from is not None}
    first_hunk: dict[str, Hunk] = {}
    for hunk in hunks:
        first_hunk.setdefault(hunk.path, hunk)
    names: dict[str, Name] = {}
    for keyword, text, hunk in definitions:
        if _defines(hunk.path) and _counts(text):
            kind = "class" if keyword == "class" else "function"
            names.setdefault(text, Name(text, kind, hunk, copied_from=copied.get(hunk.path)))
    scripts = [(named, path) for named, path in paths if named.endswith(SCRIPT_SUFFIXES) and not is_suite(named)]
    for kind in ("script", "module"):
        for named, path in scripts:
            base = named.rsplit("/", 1)[-1]
            text = base if kind == "script" else base[:-3]
            if kind == "script" or (named.endswith(".py") and _counts(text)):
                hunk = first_hunk.get(path, Hunk(path, "(no hunk)", 0, 0))
                names.setdefault(text, Name(text, kind, hunk, None if named == path else named, copied.get(path)))
    return list(names.values())


def unpatched_scripts(files: list[FileDiff]) -> list[FileDiff]:
    """The scripts a diff changes or deletes that could give names or statements beside their path's, had GitHub given
    their patch. A copy is read whole instead, and removes nothing."""
    return [
        file
        for file in files
        if file.copied_from is None
        and file.path.endswith(SCRIPT_SUFFIXES)
        and not is_suite(file.path)
        and not file.path.startswith(FIXTURES)
    ]


def unread_copies(files: list[FileDiff], excluded: dict[str, str]) -> list[str]:
    """A COPY line for each Python copy the snapshot leaves out, `excluded` its recorded exclusions, in diff order:
    its definitions cannot be read whole, so only those its hunks add, remove, or change were looked for, or none when
    it has no patch, and the line says so, so a route never closes over definitions no one looked for."""
    found: list[str] = []
    for file in files:
        if not _read_whole(file) or file.path not in excluded:
            continue
        if file.lines:
            looked = (
                "so only the functions and classes its hunks add, remove, or change were looked for, not those it keeps"
            )
        else:
            looked = "and the diff gives no patch for it, so no function or class in it was looked for"
        found.append(
            f"COPY {file.path} copied from {file.copied_from}: the snapshot leaves it out ({excluded[file.path]}), "
            f"{looked}; judge from the diff whether a document may name one\n"
        )
    return found


def _matching_files(root: Path, pattern: str) -> list[Path]:
    """The files below `root` a DOCUMENTS glob matches, as Path.glob matches it, but through file_presence, so a folder
    it cannot list or an entry it cannot stat raises, where a glob would match nothing there and the route would close
    as though no document named the change."""
    return [
        path for path in file_presence.matching(root, pattern) if file_presence.is_present(path, other_is_absent=True)
    ]


def documents(root: Path) -> list[tuple[str, Path]]:
    """Each document the snapshot holds that the route searches, by its repository path, in path order."""
    found: dict[str, Path] = {}
    for pattern in DOCUMENTS:
        for path in _matching_files(root, pattern):
            relative = path.relative_to(root).as_posix()
            if relative not in RECORDS:
                found[relative] = path
    return sorted(found.items())


def unsearched(root: Path) -> list[tuple[str, str]]:
    """Each document the route searches that the snapshot at `root` records leaving out, with the reason it records,
    in path order: every one under `.claude/` and every agent instruction file among them."""
    matchers = [glob_matcher(pattern) for pattern in DOCUMENTS]
    return sorted(
        (relative, reason)
        for relative, reason in snapshot_exclusions(root).items()
        if relative not in RECORDS and any(matches(relative) for matches in matchers)
    )


def units(text: str) -> Iterator[Unit]:
    """A document's passages: each heading, table row but a delimiter row, list item, paragraph, blockquote, and code
    block, fenced or indented, with its first line, as ejryan89-skill-core's markdown_sections' `blocks` walks them,
    which states its limits. A code block is all code; any other passage keeps its lines as written, and only its
    code spans are code. A fenced block with no body is no passage."""
    numbers = git_numbers(text)
    for block in blocks(LINE_BREAK.split(text)):
        if block.kind == CODE:
            if block.lines:
                yield Unit(numbers[block.start], "\n".join(block.lines), True)
        elif block.kind in {HEADING, TABLE_ROW}:
            if not TABLE_SEPARATOR.fullmatch(block.lines[0]):
                yield Unit(numbers[block.start], block.text(), False)
        else:
            yield Unit(numbers[block.start], "\n".join(block.lines).strip(), False)


def passages(root: Path, names: list[Name]) -> list[Passage]:
    """Each unit of each document that names one of `names` in code, by the first of them it names, taken in turn
    from each name, the names fewest passages name first, so a script every command example names fills no bound
    that a changed function's one passage needs."""
    patterns = [(name, name.pattern()) for name in names]
    by_name: dict[str, list[Passage]] = {name.text: [] for name in names}
    for relative, path in documents(root):
        # Read with its CRs kept, which read_text's newline translation would make LFs, so a lone CR is numbered.
        for unit in units(path.read_bytes().decode("utf-8", errors="replace")):
            match = next(
                (
                    Passage(relative, unit, name, offset + hit.start())
                    for name, pattern in patterns
                    for offset, span in unit.spans()
                    for hit in [pattern.search(span)]
                    if hit
                ),
                None,
            )
            if match:
                by_name[match.name.text].append(match)
    found = sorted((items for items in by_name.values() if items), key=len)
    width = max((len(items) for items in found), default=0)
    return [items[index] for index in range(width) for items in found if index < len(items)]


@dataclass(frozen=True)
class StatedLine:
    """A document line that may still state what the change removed."""

    document: str
    line: int
    text: str
    statement: Statement


def head_texts(excluded: dict[str, str]) -> Callable[[FileDiff], str | None]:
    """A changed file's text after the change, read from where the diff's file lands in the snapshot, as `statements`
    and names_to_find read it: "" for a deleted file, and None for one `excluded`, the snapshot's recorded exclusions,
    names, such as a script past its size limit. A head the snapshot neither holds nor records leaving out raises
    MissingEvidence, as an untested-functions read does, so a missing file never reads as one that no longer states
    anything or defines nothing."""

    def head_text(file: FileDiff) -> str | None:
        if file.new is None or file.head is None:
            return ""
        if file.new in excluded:
            return None
        reason = file_presence.refusal_reason(file.head)
        if reason == file_presence.MISSING:
            raise MissingEvidence(
                f"the snapshot holds no {json_writer.dumps(file.new)}, which the diff leaves at the head"
            )
        if reason is not None:
            raise MissingEvidence(f"the snapshot's {json_writer.dumps(file.new)} {reason}")
        return file.head.read_bytes().decode("utf-8", errors="replace")

    return head_text


def stated_lines(root: Path, files: list[FileDiff], found: list[Statement]) -> list[StatedLine]:
    """Each line of each document the route searches that states one of `found`, but a line the diff adds, in
    document order."""
    if not found:
        return []
    added = {file.new: frozenset(added_lines(file)) for file in files if file.new is not None}
    hits: list[StatedLine] = []
    for relative, path in documents(root):
        text = path.read_bytes().decode("utf-8", errors="replace")
        hits.extend(
            StatedLine(relative, number, line, statement)
            for number, line, statement in stated_at(text, found, added.get(relative, frozenset()))
        )
    return hits


def excerpt(passage: Passage) -> str:
    """The passage's text, or, past MAX_PASSAGE_CHARACTERS, that many characters around where the name matched."""
    text = passage.unit.text
    if len(text) <= MAX_PASSAGE_CHARACTERS:
        return text
    start = max(0, min(passage.at - MAX_PASSAGE_CHARACTERS // 2, len(text) - MAX_PASSAGE_CHARACTERS))
    end = start + MAX_PASSAGE_CHARACTERS
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


def render(
    found: list[Passage],
    excluded: list[tuple[str, str]],
    hits: list[StatedLine] | None = None,
    copies: list[str] | None = None,
    unread: list[str] | None = None,
) -> str:
    """The file the route's reviewer reads: the lines of `unread` naming each changed file it refused or had
    no patch for, within their own bound, then each
    document the snapshot leaves out, first so no bound cuts one, then each copy the snapshot leaves out, unbounded
    for the same reason, then each stated line given and how many past its bound were not, then each passage given
    and how many past its bound were not."""
    hits = hits or []
    blocks = []
    if unread:
        blocks.append(unread_lines(unread))
    if excluded:
        blocks.append(
            "".join(
                f"EXCLUDED {document}: the snapshot leaves it out ({reason}), so no passage in it was searched; judge "
                "from the diff whether it may name what changed\n"
                for document, reason in excluded
            )
        )
    if copies:
        blocks.append("".join(copies))
    for hit in hits[:MAX_STATEMENTS]:
        statement = hit.statement
        blocks.append(
            f"STATEMENT {hit.document}:{hit.line} states {statement.kind} {statement.text} (removed from "
            f"{statement.source})\n{hit.text}\n"
        )
    if len(hits) > MAX_STATEMENTS:
        blocks.append(f"OMITTED {len(hits) - MAX_STATEMENTS} more statements past the first {MAX_STATEMENTS}\n")
    for passage in found[:MAX_PASSAGES]:
        name, hunk = passage.name, passage.name.hunk
        renamed = f", renamed from {name.renamed_from}" if name.renamed_from else ""
        renamed += f", copied from {name.copied_from}" if name.copied_from else ""
        blocks.append(
            f"PASSAGE {passage.document}:{passage.unit.line} names {name.text} ({name.kind} in {hunk.path}{renamed}), "
            f"hunk {hunk.header} at new lines {hunk.first}-{hunk.last}\n{excerpt(passage)}\n"
        )
    if len(found) > MAX_PASSAGES:
        blocks.append(f"OMITTED {len(found) - MAX_PASSAGES} more passages past the first {MAX_PASSAGES}\n")
    return "\n".join(blocks)


def _run() -> int:
    parser = argparse.ArgumentParser(description="Find the document passages that name what a pull request changes.")
    parser.add_argument("--source-root", required=True, type=Path)
    arguments = parser.parse_args()
    unset = unset_variables_line()
    if unset:
        print(unset)
        return FAILURE_STATUS
    require_snapshot(arguments.source_root)
    diff = file_presence.read_regular(Path(os.environ[DIFF_VARIABLE])).decode("utf-8", errors="replace")
    files, refused = read_files(diff, arguments.source_root)
    recorded = snapshot_exclusions(arguments.source_root)
    head_text = head_texts(recorded)
    names = names_to_find(files, head_text)
    removed = statements(
        [file for file in files if not file.path.startswith(FIXTURES) and not (file.old or "").startswith(FIXTURES)],
        head_text,
    )
    if (names or removed) and not documents(arguments.source_root):
        raise MissingEvidence("the snapshot holds none of the documents the route searches")
    excluded = unsearched(arguments.source_root) if names or removed else []
    copies = unread_copies(files, recorded)
    found = passages(arguments.source_root, names)
    hits = stated_lines(arguments.source_root, files, removed)
    print(f"PASSAGES {len(found)} given={min(len(found), MAX_PASSAGES)} excluded={len(excluded)}")
    if hits:
        print(f"STATEMENTS {len(hits)} given={min(len(hits), MAX_STATEMENTS)}")
    if copies:
        print(f"COPIES {len(copies)}")
    unread = [refusal_line(path, "no name in it was looked for") for path in refused]
    unread.extend(left_out_lines(unpatched_scripts(files), arguments.source_root, "only its file name was looked for"))
    if not found and not excluded and not hits and not copies and not unread:
        return 1
    Path(os.environ[OUTPUT_VARIABLE]).write_bytes(render(found, excluded, hits, copies, unread).encode("utf-8"))
    return 0


def main() -> int:
    return run_condition(_run)


if __name__ == "__main__":
    run_main(main, newline="\n")
