"""The workflow-token route's condition: find the lines a pull request adds that speak of the workflow run's token, so
the reviewer judges each against the token's row in docs/design.md, in whatever words it is written.

    python -B token_mentions.py --source-root <snapshot>

A review runs it as a specialists manifest's condition. Its environment names the pull request's unified diff in
CODE_REVIEW_DIFF_FILE and the file to write in CODE_REVIEW_CONDITION_OUTPUT. It reads the diff, in any file, and of
the snapshot `--source-root` names only the paths its manifest records leaving out, and whether it holds a file GitHub
gave no patch for, and those only when the diff holds a copy or such a file, below.

Each run of a file's consecutive added lines is read as one text, so a sentence wrapped across comment lines is read
whole, each character in Unicode's compatibility form, NFKC, and each invisible character flat_text's `invisible` names,
such as a soft hyphen, a zero-width space, a variation selector, or the combining grapheme joiner, dropped, so an
invisible character inside a word does not hide it. A line mentions the token when
it names a credential by one of NAMED_CREDENTIALS, in any ASCII case, or the word "token" stands within MENTION_REACH
characters of a word in WORKFLOW_WORDS, such as "job", "step", "workflow", or this repository's "gate" and "check", in
that text. A line a removal or the context holds never counts: the reviewer anchors a finding on an added line. Limits:
a confusable letter, such as a Cyrillic o (U+043E) in "token", or a hyphen inside the word hides a mention; and a
diff line of many megabytes is read through a map of each character's origin, so it may take memory many times its
size and end at the review's condition timeout, which fails the review rather than closing the route.

The diff is the pull request author's, so everything it writes from the diff is quoted data. It writes each mentioning
line as `MENTION <file>:<line> <what> (added lines <first>-<last>)`, the file a JSON string and `<what>` either
`names <credential>`, a spelling of one of NAMED_CREDENTIALS, or `token near <word>`, one of WORKFLOW_WORDS, then
`TEXT <line>`, the added line as the author wrote it, cut to MAX_LINE_CHARACTERS around where it mentions the token,
and written as one JSON string with every character outside ASCII escaped, so no line of the author's starts a line of
its own or forges a `MENTION` line, and a control, format, or bidirectional character the author wrote, such as a
right-to-left override, shows escaped for the reviewer to see. It writes at most MAX_MENTIONS of them, in diff
order, while the file stays within MAX_FILE_BYTES, with an `OMITTED <n>` line for the rest.

A file the change copies from another, which GitHub's files API lists as copied and a review writes as git's copy
block, holds in its hunks only its changes against its source, or no hunk when GitHub gives no patch, where the
checkout's diff gives every line of it as added. Reading the diff alone, it reads only those hunks, so it writes, before
the mentions, `COPY <file> copied from <source>: its hunks hold only its changes against the source, so the lines it
keeps were not read`, or `...: the diff gives no patch for it, so no line of it was read`, both paths JSON strings.
The reviewer reads such a copy under the snapshot, a code file kept in an agent-configuration folder where the
manifest's `held` puts it. The snapshot holds no path its manifest records leaving out, such as an instruction or
settings file under `.claude/` as `agent-instruction` or a file past its size limit, so a copy at such a path gets
`...: <how much the diff gives>, and the snapshot leaves it out (<reason>), so no line it keeps can be read`, or `no
line of it` for a copy with no patch. A manifest that cannot be read, while the diff holds a copy, ends it with `FAILED
MissingEvidence: ...`: an exclusion is never assumed. A COPY line opens the route as a mention does, counts toward
MAX_FILE_BYTES and the OMITTED line, and the run prints `COPIES <found> given=<n>` before its MENTIONS line when there
is one.

A hunk header whose line number is not a whole number whole_number reads ends it with `FAILED ValueError: ...`.

It reads the diff through ejryan89-skill-core's unified_diff, as conditions.read_files does, without the place the
snapshot holds each head at, since it reads no head: a diff with no copy reads nothing of the snapshot. A changed file
whose path could name a file outside the snapshot, which the author writes, such as one holding `?` or `:`, is left
out, and gets a `REFUSED <path>: a path that could name a file outside the snapshot, so no line it adds was read;
judge it from the diff` line, first in the file, at most unified_diff.UNREAD_BYTES of them with an `OMITTED <n> more
files not read` line for the rest, counted toward MAX_FILE_BYTES; it opens the route as a mention does, so no file
name keeps a line about the token from the reviewer.

A changed file at the head that is no copy, whose changed lines GitHub gives no patch for, gets a `PATCH_LEFT_OUT
<file>: GitHub gives no patch for it, so no line it adds was read; <where>` line after the REFUSED ones, within their
bound, where `<where>` is as conditions.left_out_lines says. It opens the route too.

Prints `MENTIONS <found> given=<n>`.

Exit status:
  0  it wrote at least one mention, COPY line, REFUSED line, or PATCH_LEFT_OUT line, which opens the route
  1  every changed file was read, no added line mentions the token, and the diff copies no file, which closes the
     route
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
import unicodedata
from dataclasses import dataclass

import file_presence
from conditions import (
    DIFF_VARIABLE,
    FAILURE_STATUS,
    OUTPUT_VARIABLE,
    FileDiff,
    left_out_lines,
    refusal_line,
    run_condition,
    snapshot_exclusions,
    unread_lines,
    unset_variables_line,
)
from diff_paths import HUNK_HEADER
from flat_text import invisible
from json_writer import dumps
from unified_diff import read_files
from whole_number import read

DUPLICATION_ALLOWED = {
    "EXIT_CONTRACT_EXEMPT": (
        ".claude/skills/review-repository/scripts/doc_passages.py and "
        ".claude/skills/review-repository/scripts/untested_functions.py speak the same condition protocol and state "
        "the same exemption; validation reads an exemption from the script it excuses, so none imports it"
    ),
}

EXIT_CONTRACT_EXEMPT = (
    "a code-review condition: exit 0 opens its route and 1 closes it, so a failure exits 2, which fails the review "
    "rather than silently closing the route"
)
# The names a credential is written by that mention the run's token wherever they stand: the variable gh reads, the
# secret's name, and the expression that reads the run's own token.
NAMED_CREDENTIALS = re.compile(r"(?<!\w)(?:gh_token|github_token|github\.token)(?!\w)", re.IGNORECASE | re.ASCII)
# The word "token", singular or plural, alone: not the end of a longer name such as `EXPRESSION_TOKEN`.
TOKEN_WORD = re.compile(r"(?<![\w-])tokens?(?![\w-])", re.IGNORECASE | re.ASCII)
# The words that place a token in a workflow run: what holds it, what runs it, and what grants it, this repository's
# own names for its CI jobs among them, such as "the mutation gate", "the deployable check", "validation", "a shard",
# and "a suite". ASCII
# alone, so a dotless or dotted i matches no word and every word the condition file names is ASCII.
WORKFLOW_WORDS = re.compile(
    r"(?<![\w-])(?:workflows?|jobs?|steps?|legs?|runs?|runners?|actions?|ci|permissions?|checkouts?|checks?|gates?"
    r"|validation|matrix|shards?|suites?)(?![\w-])",
    re.IGNORECASE | re.ASCII,
)
# How far from "token" a workflow word may stand, in characters of the joined text: about a sentence's length.
MENTION_REACH = 120
MAX_MENTIONS = 60
MAX_LINE_CHARACTERS = 300
# The condition file's bound, under the CONDITION_FILE_BYTES a review gives a reviewer, so the OMITTED line survives.
MAX_FILE_BYTES = 30 * 1024
# What a REFUSED or PATCH_LEFT_OUT line says of its file.
NO_LINE_READ = "no line it adds was read"


@dataclass(frozen=True)
class Mention:
    """One added line that mentions the token, the run of added lines it stands in, and what it names."""

    path: str
    line: int
    first: int
    last: int
    what: str
    text: str  # the line as the author wrote it, stripped of surrounding whitespace
    at: int  # where in `text` it mentions the token


def added_runs(file: FileDiff) -> list[list[tuple[int, str]]]:
    """Each run of consecutive added lines in a file's hunks, as (head line number, text) pairs."""
    runs: list[list[tuple[int, str]]] = []
    current: list[tuple[int, str]] = []
    number = 0
    for line in file.lines:
        if match := HUNK_HEADER.match(line):
            number = read(match.group(1), ValueError(f"the hunk header {line[:80]!r} gives no line number"))
            current = []
            runs.append(current)
        elif line.startswith("+"):
            current.append((number, line[1:]))
            number += 1
        elif line.startswith("\\"):
            continue
        else:
            if current:
                current = []
                runs.append(current)
            if not line.startswith("-"):
                number += 1
    return [run for run in runs if run]


def folded(text: str) -> tuple[str, list[int]]:
    """A line as the condition reads it, each character in NFKC and every invisible character, as flat_text's
    `invisible` names one, dropped, and for each character of it the index in `text` of the character it came from."""
    read: list[str] = []
    origins: list[int] = []
    for index, character in enumerate(text):
        if invisible(character):
            continue
        normal = unicodedata.normalize("NFKC", character)
        read.append(normal)
        origins.extend([index] * len(normal))
    return "".join(read), origins


def _what(text: str, start: int, end: int) -> tuple[str, int] | None:
    """What the joined text names at or near [start, end), "names <credential>" or "token near <word>", and where it
    mentions the token, or None."""
    if named := NAMED_CREDENTIALS.search(text, start, end):
        return f"names {named.group(0)}", named.start()
    for token in TOKEN_WORD.finditer(text, start, end):
        window = text[max(0, token.start() - MENTION_REACH) : token.end() + MENTION_REACH]
        if word := WORKFLOW_WORDS.search(window):
            return f"token near {word.group(0).casefold()}", token.start()
    return None


def mentions(files: list[FileDiff]) -> list[Mention]:
    """Each added line of `files` that mentions the token, in diff order."""
    found: list[Mention] = []
    for file in files:
        for run in added_runs(file):
            joined = ""
            spans: list[tuple[int, int, list[int]]] = []
            for _, text in run:
                seen, origins = folded(text)
                spans.append((len(joined), len(joined) + len(seen), origins))
                joined += seen + " "
            for (number, raw), (start, end, origins) in zip(run, spans, strict=True):
                if (named := _what(joined, start, end)) is not None:
                    what, at = named
                    lead = len(raw) - len(raw.lstrip())
                    position = origins[at - start] - lead
                    mention = Mention(file.path, number, run[0][0], run[-1][0], what, raw.strip(), position)
                    found.append(mention)
    return found


def excerpt(mention: Mention) -> str:
    """The mention's line, or, past MAX_LINE_CHARACTERS, that many characters around where it mentions the token."""
    text = mention.text
    if len(text) <= MAX_LINE_CHARACTERS:
        return text
    start = max(0, min(mention.at - MAX_LINE_CHARACTERS // 2, len(text) - MAX_LINE_CHARACTERS))
    end = start + MAX_LINE_CHARACTERS
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


def copies(files: list[FileDiff], excluded: dict[str, str]) -> list[str]:
    """A COPY line for each file the diff copies, in diff order. A copy's hunks hold only its changes against its
    source, where the checkout route gives every line of it as added, so the lines it keeps are not read here, and a
    copy with no patch is not read at all; each says which, so a route never closes over lines no one read. A copy
    `excluded` names, a path the snapshot leaves out with its reason, cannot be read under SOURCE_ROOT either, so
    its line says so."""
    found: list[str] = []
    for file in files:
        if file.copied_from is None:
            continue
        read = "its hunks hold only its changes against the source" if file.lines else "the diff gives no patch for it"
        if file.path in excluded:
            unread = "no line it keeps" if file.lines else "no line of it"
            kept = f"{read}, and the snapshot leaves it out ({excluded[file.path]}), so {unread} can be read"
        else:
            kept = f"{read}, so {'the lines it keeps were not read' if file.lines else 'no line of it was read'}"
        found.append(f"COPY {dumps(file.path)} copied from {dumps(file.copied_from)}: {kept}\n")
    return found


def render(found: list[Mention], copied: list[str] | None = None, refused: str = "") -> tuple[str, int, int]:
    """The condition file, how many mentions it gives, and how many COPY lines: `refused`, the bounded lines naming
    each changed file it refused or had no patch for, first, then each COPY line of `copied`, then each mention's line
    and its quoted text, in turn, while MAX_MENTIONS and MAX_FILE_BYTES, which `refused` counts toward, allow, then an
    OMITTED line counting the copies and mentions left out."""
    entries = list(copied or [])
    for mention in found[:MAX_MENTIONS]:
        run = f"(added lines {mention.first}-{mention.last})"
        entries.append(
            f"MENTION {dumps(mention.path)}:{mention.line} {mention.what} {run}\nTEXT {dumps(excerpt(mention))}\n"
        )
    blocks: list[str] = [refused] if refused else []
    size = len(refused.encode("utf-8"))
    for block in entries:
        if size + len(block.encode("utf-8")) > MAX_FILE_BYTES:
            break
        blocks.append(block)
        size += len(block.encode("utf-8"))
    left_out = len(found) + len(copied or []) - len(blocks) + bool(refused)
    if left_out:
        blocks.append(f"OMITTED {left_out}\n")
    given = sum(block.startswith("MENTION ") for block in blocks)
    return "".join(blocks), given, sum(block.startswith("COPY ") for block in blocks)


def _run() -> int:
    parser = argparse.ArgumentParser(description="Find the added lines that speak of the workflow run's token.")
    parser.add_argument("--source-root", required=True, type=Path)
    arguments = parser.parse_args()
    unset = unset_variables_line()
    if unset:
        print(unset)
        return FAILURE_STATUS
    diff = file_presence.read_regular(Path(os.environ[DIFF_VARIABLE])).decode("utf-8", errors="replace")
    files, refused = read_files(diff, arguments.source_root)
    # The snapshot's recorded exclusions are read only when the diff holds a copy, the one entry they change.
    held = any(file.copied_from is not None for file in files)
    found, copied = mentions(files), copies(files, snapshot_exclusions(arguments.source_root) if held else {})
    # A copy has its COPY line, and a deleted file adds no line.
    added_to = [file for file in files if file.new is not None and file.copied_from is None]
    unread = [refusal_line(path, NO_LINE_READ) for path in refused]
    unread.extend(left_out_lines(added_to, arguments.source_root, NO_LINE_READ))
    if not found and not copied and not unread:
        print("MENTIONS 0 given=0")
        return 1
    written, given, copies_given = render(found, copied, unread_lines(unread))
    if copied:
        print(f"COPIES {len(copied)} given={copies_given}")
    print(f"MENTIONS {len(found)} given={given}")
    Path(os.environ[OUTPUT_VARIABLE]).write_bytes(written.encode("utf-8"))
    return 0


def main() -> int:
    return run_condition(_run)


if __name__ == "__main__":
    run_main(main, newline="\n")
