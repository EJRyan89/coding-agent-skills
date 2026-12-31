"""Write a release's section of docs/upgrade-notes.md from the upgrade notes its merged commits carry.

Usage:
  python tools/release_notes.py VERSION [--from REF] [--to REF] [--write | --check --notes FILE [--attached FILE]]
  python tools/release_notes.py VERSION --counts

Each pull request states what it asks of a user who updates under a `## Upgrade note` heading in its body, and the
repository squash-merges with the body as the commit message, so every merged change carries its entry into the
history. This script reads the entries of the commits between two refs (merge commits left out), newest first: the
`###` entries of each message's `## Upgrade note` section, and, for a commit made while entries were still written
by hand, the entries it added under `## Unreleased` in docs/upgrade-notes.md. An entry a commit added to that file
whose heading a newer commit added there too is the older text of that entry, reworded in the file, and is left out.
Every entry a pull request body carries is kept, even one whose heading another entry shares: for each heading two kept
entries share, a `SHARED "<heading>": <where>; <where>` line on stderr names where each was read, so the release
preparer merges them into one entry or gives each a heading of its own. An entry is read with each hard-wrapped
heading, list item, or paragraph joined into one line, since a squash commit's message may be wrapped. Its fields are
its field list items outside every code fence, so a fenced `- Level:` line is an example's text, as GitHub renders it.
Each entry keeps that text and gains `- Pull request: #N` from the commit's squash title when it names none.

A squash merge rewraps the body into the commit's message and may drop a nested list item's indent, so the section,
printed or written, and each entry --check lists as missing take an entry a commit's message carries in the layout
its pull request's body gives it. The body is read through ejryan89-skill-core's GitHubClient, once for each pull
request a squash title names, and its entry is taken only when its text, each run of whitespace read as one space,
is the commit entry's, so a body edited after the merge changes no word and adds no entry. Each such entry that keeps
the commit's layout, since its commit's title names no pull request or the body holds no entry with its words, gets an
`AS_COMMITTED "<heading>": <where>; <reason>; restore by hand any nesting its lists lost` line on stderr. An entry a
commit added to the notes file is the file's text and is not looked up.

--from defaults to the last release before --to, the highest release tag reachable from --to's parent as
ejryan89-skill-core's release_tags.py defines a release tag (vMAJOR.MINOR.PATCH and nothing after it), and --to to HEAD,
or to origin/main with --check. A version must be a release tag too. It prints the `## VERSION` section, or with --write
inserts it into docs/upgrade-notes.md above the newest version's section, refusing a version the file already has. The
section opens with the largest leading Level word of its entries, ordered by docs/releasing.md, or states that there are
no upgrade-note entries.

--check compares the `## VERSION` section of docs/upgrade-notes.md as --to holds it with the entries the commits in
the range carry, by heading, and fetches no ref, so the one entry a release preparer merges from the entries a
SHARED line names holds each of them. The release pull request is squash-merged, so the commit the
section was written at never reaches main, and a pull request merged into main or into the release branch after the
section was written is in the tag and in no section. When the section lacks an entry, it prints `BEHIND <n> entries`
and each entry the section lacks, ready to carry into it, and reads nothing more than those entries' pull
request bodies. An entry the section holds beyond the
range's, such as an obligation the release's preparation issue records, is the releaser's own. It then reads the
release notes the tag will publish, the file --notes names, which --check requires and refuses as `not a file` when
anything but a regular file is there, such as a folder or a FIFO, before it opens it, as UTF-8 text with or without a
byte order mark: they must open with the `## VERSION` heading, and their `## VERSION` section must hold the committed
section's `Level:` line as it is written, each entry the committed section holds, by heading, and the line --counts
prints at that moment, whatever its numbers, each line read without the blanks around it. It prints a
`NOTES_INCOMPLETE <what>` line for each that fails, and `CURRENT` only when the section holds every entry and the notes
hold all four, and, since GitHub refuses a release body past RELEASE_BODY_LIMIT characters, only when the notes hold
no more, counting each character of the file as gh sends it, a carriage return among them, never its bytes. Notes
past the limit are published as an asset, the file --attached names, which --check reads as it reads --notes and holds
to all four and to no length; the --notes file is then the release's body, which must open with the heading, hold the
Level and counts lines, hold a line linking the section at the tag (`/blob/VERSION/docs/upgrade-notes.md#`), and stay
within the limit, and is not held to the entries. Each line is read as a line of the section's text, so a Level or
counts line inside an HTML comment, which GitHub hides, is read as present; and the section runs, as markdown_section
reads it, to the next heading of level 1 or 2, indented by up to three spaces or not, so a `# ` heading ends it too. A
held Level line indented by a blank is not read as the section's level, so the notes are not held to it.

--counts reads, through ejryan89-skill-core's GitHubClient and the gh that serves this checkout's repository, the
milestone titled VERSION and every issue on it, through GitHub's REST API, since `gh issue list` searches and answers an
unknown milestone, or one past the search's limit, as fewer issues. It prints the line the release notes carry: the
bugs the milestone fixed, each issue labeled `bug` and closed as completed, counted by its origin label, `regression`,
`latent`, or `hardening`, or as having none; and the auditor gaps on the milestone when the count runs, each issue
labeled `auditor-gap` and not closed as not planned. An outside review's gaps land on the next milestone, so a release
counts those its previous release's pass filed. An issue closed as not planned, a duplicate among them, is in neither
count, and a pull request on the milestone is no issue. It prints an `ERROR:` line, never a count, for a title no
milestone has; for an issue that moved on or off the milestone while gh read its pages, which shifts a page either
way and keeps the milestone's totals, so the listing is read twice and refused when a read gives one number more than
once or the two reads give different numbers; for an item with no whole number; and for a listing that holds fewer or
more items than the milestone's own open and closed counts, an answer
that is not the milestones or issues asked for, a fixed issue, one closed as completed, with no kind label (`bug`,
`enhancement`, `documentation`, or `question`), since a defect filed without `bug` would be counted nowhere, a fixed
issue with an origin label and no `bug`, or a fixed bug with two origin labels. An issue closed as not planned or a
duplicate is not read for labels. A refusal of an answer names each field that is wrong by its kind, never the object
or a value, since a milestone's description and an issue's title and body are anyone's text. Two reads that moves
skew the same way agree and are counted, which takes an issue leaving and rejoining the milestone in step with both
reads' pages. It takes no range and writes nothing.

--write is refused when the file already has the version. An `ERROR:` line names what it could not read or write:
the range, when git cannot read it or, without --from, no release reaches --to's parent; docs/releasing.md, its
documented levels, or an entry's Level; a pull request's body gh cannot read, or an answer that is not that
pull request and its body; with --write, docs/upgrade-notes.md, when it cannot be read as UTF-8 text or
written; or with --check, a `## VERSION` section --to does not hold, release notes that cannot be read as UTF-8
text, attached release notes that cannot be read so either, or anything --counts cannot read or count. Git runs
through ejryan89-skill-core's GitClient, which starts it without the repository-selecting variables that would read
another repository. The release procedure in docs/releasing.md runs it before tagging and again at the tag, and the
upgrade-notes check in tests/validation reads the same entries through the same git.

Exit status:
  0  the section was printed or written, --check found it CURRENT, or --counts printed its line
  1  --write refused a version the file already has, --check found the section BEHIND or the release notes
     NOTES_INCOMPLETE, or a last line FAILED <reason>
  2  a usage error, or an ERROR: line naming what it could not read or write
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import collections
import dataclasses
import errno
import functools
import os
import re
from dataclasses import dataclass

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import atomic_file
import file_presence
from flat_text import flat_text, reason_line
from git_client import GitClient, GitError, GitResult, nul_records, output_lines
from github_client import GitHubClient, GitHubError, subprocess_runner
from hidden_comments import without_hidden_comments
from markdown_sections import (
    ATX_HEADING,
    HEADING,
    LIST_ITEM_BLOCK,
    MARKDOWN_SPACE,
    PARAGRAPH,
    blocks,
    code_spans,
    document_headings,
    find_fences,
    markdown_section,
)
from process_exit import stated_exit
from release_levels import RELEASING_DOC, VERSION, largest_level, versioning_levels
from release_tags import is_release_tag, last_release
from text_lines import LINE_BREAK, lines_and_breaks
from whole_number import read as read_whole_number

# Each write the tracked-write policy of tests/validation/fsops_platform.py finds here that is no write of a tracked
# file, with why.
TRACKED_WRITES_ALLOWED = {
    "open": "reads an issue's open attribute, its state, which write_nodes takes for the open method passed as a value",
}
# Readers of one line's code spans, each on a unit read alone or a line its own walk read as prose, where
# markdown_sections' prose_code_spans, the one reader of a document's spans, gives no column or masked line.
LANGUAGE_READER_ALLOWED = {
    "NotesEntry.contract_items": "reads one upgrade-note entry's Contract field",
}

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
UPGRADE_NOTES = "docs/upgrade-notes.md"
BODY_HEADING = "## Upgrade note"
UNRELEASED_HEADING = "## Unreleased"
RELEASE_BRANCH = "origin/main"
# A field's value runs to its last character that is no blank, so a run of blanks is read once.
NOTES_FIELD = re.compile(r"- (Level|Contract|User action|Pull request):[ \t]*+((?:.*[^ \t\n])?)[ \t]*")
# The deepest heading that starts an entry, or that, above one, ends the entry before it, and an entry's own marks.
ENTRY_LEVEL = 3
ENTRY_MARKS = "#" * ENTRY_LEVEL
# What a section's summary line opens with, just below its version heading, before the entries.
LEVEL_LINE = "Level: "
# GitHub refuses a release whose body holds more characters than this, as its refusal says: "body is too long
# (maximum is 125000 characters)". Notes past it are attached to the release beside a short body.
RELEASE_BODY_LIMIT = 125000
RELEASE_NOTES = "the release notes"
ATTACHED_NOTES = "the attached release notes"
ATTACH_STEP = "publish the full notes as an asset and check a short body with --attached"
SHORT_BODY_STEP = (
    "keep the heading, the Level and counts lines, and the link in them, and leave the entries to the attached notes"
)
# The blocks whose lines a hard wrap may split, which unwrapped joins back into one line.
JOINED_BLOCKS = frozenset({PARAGRAPH, LIST_ITEM_BLOCK})
SQUASH_TITLE_NUMBER = re.compile(r"\(#([0-9]+)\)[ \t]*$")
# The fields git log -z writes for each commit, its name, subject, and message, each ended by NUL, which git refuses in
# a commit message and cuts a message at, so no message text can end a field early.
COMMIT_FIELDS = 3
# The labels --counts reads. Each issue template applies its kind label; a bug's origin label is the one the bug
# template's `## Introduced` comment asks the filer to apply, and an auditor gap is the issue an outside review's
# auditor-gap step files ("Outside review" in docs/releasing.md).
DEFECT_LABEL = "bug"
KIND_LABELS = (DEFECT_LABEL, "enhancement", "documentation", "question")
ORIGIN_LABELS = ("regression", "latent", "hardening")
AUDITOR_GAP_LABEL = "auditor-gap"
# The REST API's issue states and close reasons. An issue closed before GitHub recorded reasons answers null, which
# GitHub shows as completed, its default; a pull request also answers null and is dropped before reasons are read.
OPEN, CLOSED = "open", "closed"
CLOSE_REASONS = ("completed", "not_planned", "duplicate", "reopened", None)
COMPLETED_REASONS = ("completed", None)
MILESTONES = "repos/{owner}/{repo}/milestones?state=all&per_page=100"
MILESTONE_ISSUES = "repos/{owner}/{repo}/issues?milestone={number}&state=all&per_page=100"
PULL_REQUEST = "repos/{{owner}}/{{repo}}/pulls/{number}"
AS_COMMITTED_STEP = "restore by hand any nesting its lists lost"


GIT_STATUS_ALLOWED = {
    "git": "passes git's result on unread, decoded, to callers that judge it",
    "git_output": "fails closed: any failure raises a ReleaseNotesError naming git's stderr",
}


@dataclass(frozen=True)
class NotesEntry:
    heading: str
    fields: dict[str, str]
    text: str

    @property
    def contract_items(self) -> set[str]:
        """The text of each code span in the entry's contract field, a trailing `/` dropped, read through
        markdown_sections' code_spans, which pairs whole backtick runs as CommonMark does."""
        return {span.text.rstrip("/") for span in code_spans(self.fields.get("Contract", ""))}


@dataclass(frozen=True)
class SourcedEntry:
    """An entry with where it was read: a commit's message, the notes a commit left, or a pull request body."""

    entry: NotesEntry
    where: str
    pull_request: str | None
    from_notes: bool

    def rendered(self) -> str:
        if self.entry.fields.get("Pull request") or self.pull_request is None:
            return self.entry.text
        return f"{self.entry.text}\n- Pull request: {self.pull_request}"


@dataclass(frozen=True)
class Commit:
    sha: str
    subject: str
    message: str

    @property
    def pull_request(self) -> str | None:
        match = SQUASH_TITLE_NUMBER.search(self.subject)
        return f"#{match.group(1)}" if match else None


def _runs_on_heading(kind: str, first: str) -> bool:
    """Whether a block of this kind, whose first line is first, holds a heading's wrapped words when it starts on the
    line right below the heading: a paragraph does, and a list item does unless it is an entry's field."""
    return kind == PARAGRAPH or (kind == LIST_ITEM_BLOCK and NOTES_FIELD.fullmatch(first) is None)


def unwrapped(block: str) -> list[str]:
    """The block's lines with each hard-wrapped heading, list item, or paragraph joined back into one line.

    A squash merge may carry a body wrapped as git and GitHub wrap commit messages, so the lines are read as
    markdown_sections' `blocks` reads them, and the lines of one paragraph or one list item are joined, while every
    other line, a blank one, a code block's, a table row, a quote's, or a thematic break, stays its own. A paragraph
    or a list item that starts on the line right below a heading joins the heading, since a wrapped heading's words run
    on there, and the wrap may fall just before a word, such as `-` or `1.`, that opens a list item; an entry's field
    there is the entry's first field, as an entry with no blank line below its heading writes it, not the heading's
    words. What starts a block, and which list item holds a line, is `blocks`' reading; its limits are this reading's,
    such as a setext heading's `=` underline joining the line above it, as no upgrade note writes one.
    """
    raw = [line.rstrip(MARKDOWN_SPACE) for line in LINE_BREAK.split(block.strip(MARKDOWN_SPACE + "\r\n"))]
    lines: list[str | None] = list(raw)
    heading: int | None = None
    for read in blocks(raw):
        start, stop = read.start, read.start + len(read.lines)
        if heading == start - 1 and _runs_on_heading(read.kind, raw[start]):
            start = heading
        if read.kind in JOINED_BLOCKS or start != read.start:
            lines[start] = " ".join([raw[start], *(line.strip(MARKDOWN_SPACE) for line in raw[start + 1 : stop])])
            lines[start + 1 : stop] = [None] * (stop - start - 1)
        heading = read.start if read.kind == HEADING else None
    return [line for line in lines if line is not None]


def notes_blocks(text: str) -> list[str]:
    """The text cut before each heading of the first ENTRY_LEVEL levels, as an entry or a heading above one starts,
    as markdown_sections' document_headings reads the text's own headings: a heading-shaped line a code block, a list
    item, or a blockquote holds is its text, as GitHub renders it."""
    lines = LINE_BREAK.split(text)
    starts = {index for index, heading in document_headings(lines) if len(heading.group("marks")) <= ENTRY_LEVEL}
    blocks: list[list[str]] = [[]]
    for index, line in enumerate(lines):
        if index in starts:
            blocks.append([])
        blocks[-1].append(line)
    return ["\n".join(block) for block in blocks]


def entry_fields(body: list[str]) -> dict[str, str]:
    """An entry's fields: each field line outside every code fence, the last of a name holding. A field-shaped line
    inside a fence is the fence's text, as GitHub renders it, such as an example of another entry."""
    fenced = {index for fence in find_fences(body) for index in fence.lines()}
    matches = (NOTES_FIELD.fullmatch(line) for index, line in enumerate(body) if index not in fenced)
    return {match.group(1): match.group(2) for match in matches if match is not None}


def notes_entries(text: str | None) -> list[NotesEntry]:
    """The upgrade-notes entries: each third-level heading with its field lines, read with wrapped lines joined, the
    heading's text as markdown_sections' ATX_HEADING reads it past its marks, its blanks, and any closing marks. Each
    block notes_blocks cuts but the first starts at a heading of the text's own."""
    entries: list[NotesEntry] = []
    for block in notes_blocks(text or ""):
        heading, *body = unwrapped(block)
        match = ATX_HEADING.fullmatch(heading)
        if match is not None and match.group("marks") == ENTRY_MARKS:
            fields = entry_fields(body)
            entries.append(NotesEntry(match.group("text"), fields, "\n".join([heading, *body])))
    return entries


def body_entries(body: str) -> list[NotesEntry]:
    """The entries under a pull request body's `## Upgrade note` heading; the HTML comments GitHub hides are not read,
    while a `<!--` that code shows is text, as hidden_comments reads them."""
    text = without_hidden_comments(body.replace("\r\n", "\n"))
    return notes_entries(markdown_section(text, BODY_HEADING))


def unreleased_entries(notes: str | None) -> list[NotesEntry]:
    return notes_entries(markdown_section((notes or "").replace("\r\n", "\n"), UNRELEASED_HEADING))


class ReleaseNotesError(Exception):
    """A failure these notes expect and report on an `ERROR:` line: git that cannot read the range, a file that cannot
    be read or written, or an entry or section that is malformed or missing. Anything else, such as a ValueError from
    a defect in this module, reaches run_main and ends as its `FAILED` line."""


# The one git these notes and the validation runner in tests/validation run.
CLIENT = GitClient()


def git(root: Path, *arguments: str) -> GitResult:
    """git run on the checkout at root through ejryan89-skill-core's GitClient, so without the repository-selecting
    variables that would read another one and at the path the locator finds, with its output read as UTF-8.

    Raises ReleaseNotesError when git cannot run or finish, or prints output that is not UTF-8.
    """
    try:
        result = CLIENT.run(arguments, directory=root)
        return GitResult(result.returncode, result.output_bytes().decode("utf-8"), result.stderr)
    except GitError as error:
        raise ReleaseNotesError(str(error)) from error
    except UnicodeDecodeError as error:
        raise ReleaseNotesError(f"git {' '.join(arguments)} printed output that is not UTF-8: {error}") from error


def git_output(root: Path, *arguments: str) -> str:
    """git's output on the checkout at root, as `git` reads it; ReleaseNotesError naming the command when git cannot
    run or exits nonzero."""
    completed = git(root, *arguments)
    if completed.returncode != 0:
        reason = reason_line(completed.stderr) or f"exit code {stated_exit(completed.returncode)}"
        raise ReleaseNotesError(f"git {' '.join(arguments)} failed: {reason}")
    return completed.stdout


def commits(root: Path, start: str, end: str) -> list[Commit]:
    """The commits reachable from end and not from start, newest first, merge commits left out.

    Raises ReleaseNotesError when git's listing is not whole commits of a name, a subject, and a message.
    """
    # log.showSignature would print a signature check's lines before each commit, inside its name's field.
    listed = git_output(
        root, "log", "-z", "--no-show-signature", "--no-merges", "--format=%H%x00%s%x00%B", f"{start}..{end}"
    )
    try:
        records = nul_records(listed, COMMIT_FIELDS, "git log")
    except GitError as error:
        raise ReleaseNotesError(f"git log {start}..{end} printed a listing that is not whole commits") from error
    return [Commit(*record) for record in records]


def _notes_at(root: Path, revision: str) -> str | None:
    """The notes file as the revision holds it, or None when the revision holds no such file. ReleaseNotesError, with
    git's reason, when git cannot read the revision, so a failure never reads as a missing file."""
    listed = git_output(root, "ls-tree", "-z", "--name-only", revision, "--", UPGRADE_NOTES)
    if not listed:
        return None
    return git_output(root, "show", f"{revision}:{UPGRADE_NOTES}")


def added_unreleased_entries(root: Path, sha: str) -> list[NotesEntry]:
    """The entries a commit added under `## Unreleased` in the notes file: ones whose text its parent does not have."""
    before = {entry.text for entry in notes_entries((_notes_at(root, f"{sha}^") or "").replace("\r\n", "\n"))}
    return [entry for entry in unreleased_entries(_notes_at(root, sha)) if entry.text not in before]


def notes_commits(root: Path, start: str, end: str) -> set[str]:
    """The commits reachable from end and not from start that change the notes file, merge commits left out."""
    return set(
        output_lines(
            git_output(
                root, "log", "--no-show-signature", "--no-merges", "--format=%H", f"{start}..{end}", "--", UPGRADE_NOTES
            )
        )
    )


def range_entries(root: Path, start: str, end: str) -> list[SourcedEntry]:
    """Every entry the commits between two refs carry, newest first.

    An entry a commit added to the notes file is left out when a newer commit added one with its heading there: the
    file held one entry per heading, so the newer is the same entry reworded. An entry from a pull request body is that
    pull request's own and is always kept, so two entries may share a heading; shared_headings names them.
    """
    touched = notes_commits(root, start, end)
    found: list[SourcedEntry] = []
    reworded: set[str] = set()
    for commit in commits(root, start, end):
        short = commit.sha[:7]
        sourced = [
            SourcedEntry(entry, f"commit {short}'s {BODY_HEADING}", commit.pull_request, from_notes=False)
            for entry in body_entries(commit.message)
        ]
        if commit.sha in touched:
            sourced += [
                SourcedEntry(entry, f"{UPGRADE_NOTES} as commit {short} left it", commit.pull_request, from_notes=True)
                for entry in added_unreleased_entries(root, commit.sha)
            ]
        for item in sourced:
            if not item.from_notes:
                found.append(item)
            elif item.entry.heading not in reworded:
                reworded.add(item.entry.heading)
                found.append(item)
    return found


def shared_headings(entries: list[SourcedEntry]) -> list[str]:
    """A `SHARED` line for each heading two or more of the entries share, naming where each was read, in their order."""
    places: dict[str, list[str]] = {}
    for item in entries:
        places.setdefault(item.entry.heading, []).append(item.where)
    return [f'SHARED "{heading}": {"; ".join(where)}' for heading, where in places.items() if len(where) > 1]


def _collapsed(text: str) -> str:
    """The text with each run of whitespace read as one space, so texts that differ only in how they are wrapped and
    indented read alike."""
    return " ".join(text.split())


def pull_request_body(client: GitHubClient, number: str) -> str:
    """The body of the pull request `#<number>` names, an empty one when it has none.

    Raises ReleaseNotesError when gh cannot read it, or answers with something that is not that pull request and its
    body; the refusal names no value from the answer, since a body is anyone's text.
    """
    whole = read_whole_number(number, ReleaseNotesError(f"#{number} names no pull request"))
    try:
        answer = client.json(["api", PULL_REQUEST.format(number=whole)])
    except GitHubError as error:
        raise ReleaseNotesError(f"cannot read pull request #{whole}: {error}") from error
    if (
        not isinstance(answer, dict)
        or type(answer.get("number")) is not int
        or answer["number"] != whole
        or "body" not in answer
        or not isinstance(answer["body"], str | None)
    ):
        raise ReleaseNotesError(
            f"gh answered pull request #{whole} with something that is not that pull request and its body"
        )
    return answer["body"] or ""


def _authored(item: SourcedEntry, body: list[NotesEntry]) -> NotesEntry | str:
    """The entry of a pull request's body whose words are the commit entry's, whitespace aside, or why none is."""
    words = _collapsed(item.entry.text)
    for entry in body:
        if _collapsed(entry.text) == words:
            return entry
    heading = _collapsed(item.entry.heading)
    if any(_collapsed(entry.heading) == heading for entry in body):
        return f"pull request {item.pull_request}'s body words this entry otherwise than its commit, beyond whitespace"
    return f"pull request {item.pull_request}'s body holds no entry with this heading"


def authored_layout(entries: list[SourcedEntry], client: GitHubClient) -> tuple[list[SourcedEntry], list[str]]:
    """The entries, each one a squash commit's message carries laid out as its pull request's body lays it out, and an
    `AS_COMMITTED "<heading>": <where>; <reason>` line for each such entry that keeps the commit's layout.

    A squash merge rewraps the body into the commit's message and may drop a nested list item's indent. The body's
    entry replaces the commit's only when its text, each run of whitespace read as one space, is the commit entry's,
    so only the layout can change, never a word, and an entry added to the body after the merge, or text around the
    entry, is never read into the section. An entry a commit added to the notes file is the file's text and is not
    looked up. Each pull request's body is read once, through the client.

    Raises ReleaseNotesError when gh cannot read a body, as pull_request_body does.
    """
    bodies: dict[str, list[NotesEntry]] = {}
    laid_out: list[SourcedEntry] = []
    kept: list[str] = []
    for item in entries:
        if item.from_notes:
            laid_out.append(item)
            continue
        if item.pull_request is None:
            authored: NotesEntry | str = "its commit's title names no pull request"
        else:
            if item.pull_request not in bodies:
                bodies[item.pull_request] = body_entries(pull_request_body(client, item.pull_request[1:]))
            authored = _authored(item, bodies[item.pull_request])
        if isinstance(authored, str):
            kept.append(f'AS_COMMITTED "{item.entry.heading}": {item.where}; {authored}; {AS_COMMITTED_STEP}')
            laid_out.append(item)
        else:
            laid_out.append(dataclasses.replace(item, entry=authored))
    return laid_out, kept


def version_section(version: str, entries: list[SourcedEntry], levels: list[str]) -> str:
    try:
        level = largest_level((item.entry.fields.get("Level", "") for item in entries), levels)
    except ValueError as error:
        raise ReleaseNotesError(str(error)) from error
    summary = f"{LEVEL_LINE}{level}." if level is not None else f"{LEVEL_LINE}none (no upgrade-note entries)."
    return "\n\n".join([f"## {version}", summary, *(item.rendered() for item in entries)]) + "\n"


def release_reaching(root: Path, ref: str) -> str | None:
    """The last release ref holds, as ejryan89-skill-core's release_tags reads it, or None when no release tag reaches
    it.

    Raises ReleaseNotesError when git cannot read the tags reaching it.
    """
    try:
        return last_release(CLIENT, root, ref)
    except GitError as error:
        raise ReleaseNotesError(f"cannot read the release tags reaching {ref}: {error}") from error


def last_release_before(root: Path, ref: str) -> str:
    """The last release before ref: the one its parent holds, so a ref that is itself a release starts after the one
    before it. Raises ReleaseNotesError when there is none or git cannot read the tags."""
    found = release_reaching(root, f"{ref}^")
    if found is None:
        raise ReleaseNotesError(f"no release tag reaches {ref}^; name the previous release with --from")
    return found


def insert_section(notes: str, version: str, section: str) -> str:
    """The notes with the section above the newest version's section, or at the end when there is none. A heading-shaped
    line a code block, a list item, or a blockquote holds is its text, as GitHub renders it and markdown_sections'
    document_headings reads it, so it is neither a version's section nor the place the new one goes."""
    lines, breaks = lines_and_breaks(notes)
    versions = [
        (index, heading.group("text"))
        for index, heading in document_headings(lines)
        if heading.group("marks") == "##" and VERSION.fullmatch(heading.group("text"))
    ]
    headings = [index for index, _ in versions]
    if any(text == version for _, text in versions):
        raise ReleaseNotesError(f"{UPGRADE_NOTES} already has a ## {version} section")
    if not headings:
        return notes.rstrip("\n") + "\n\n" + section
    start = sum(map(len, lines[: headings[0]])) + sum(map(len, breaks[: headings[0]]))
    return notes[:start] + section + "\n" + notes[start:]


def held_section(root: Path, version: str, end: str) -> str:
    """The version's section of the notes file at end; ReleaseNotesError when end holds none."""
    section = markdown_section(_notes_at(root, end) or "", f"## {version}")
    if section is None:
        raise ReleaseNotesError(f"{UPGRADE_NOTES} at {end} has no ## {version} section; write it with --write first")
    return section


def missing_entries(root: Path, version: str, start: str, end: str) -> list[SourcedEntry]:
    """The entries the commits between two refs carry that the version's section of the notes file at end lacks, by
    heading, newest first."""
    held = {entry.heading for entry in notes_entries(held_section(root, version, end))}
    return [item for item in range_entries(root, start, end) if item.entry.heading not in held]


def notes_problems(
    notes: str, version: str, held: str, counts: str, end: str, *, what: str = RELEASE_NOTES, entries: bool = True
) -> list[str]:
    """What the release notes, or the notes `what` names, lack: the version's heading as their first line that is
    not blank, and, in their own section of the version, the held section's Level line, each entry it holds, by
    heading, unless entries is false, and the counts line, each line read without the blanks around it."""
    heading = f"## {version}"
    opening = next((line for line in LINE_BREAK.split(notes) if line.strip(" \t")), "")
    problems = [] if opening.rstrip(" \t") == heading else [f"{what} do not open with {heading}"]
    section = markdown_section(notes, heading) or ""
    lines = {line.strip(" \t") for line in section.split("\n")}
    level = next((line.strip(" \t") for line in held.split("\n") if line.startswith(LEVEL_LINE)), None)
    if level is not None and level not in lines:
        problems.append(
            f"{what}' {heading} section lacks the line {flat_text(level)} that {heading} in "
            f"{UPGRADE_NOTES} at {end} holds"
        )
    published = {entry.heading for entry in notes_entries(section)}
    problems.extend(
        f"{what}' {heading} section lacks the entry {ENTRY_MARKS} {flat_text(entry.heading)} that "
        f"{heading} in {UPGRADE_NOTES} at {end} holds"
        for entry in (notes_entries(held) if entries else [])
        if entry.heading not in published
    )
    if counts not in lines:
        problems.append(f"{what}' {heading} section lacks the line --counts prints: {counts}")
    return problems


def length_problems(notes: ReleaseNotes, step: str) -> list[str]:
    """The release body's one problem when it holds more characters than GitHub takes, with the step to take."""
    if notes.characters <= RELEASE_BODY_LIMIT:
        return []
    return [
        f"{RELEASE_NOTES} hold {notes.characters} characters, past the {RELEASE_BODY_LIMIT} GitHub takes as a release "
        f"body; {step}"
    ]


def body_problems(body: ReleaseNotes, version: str, held: str, counts: str, end: str) -> list[str]:
    """What a release body published beside attached notes lacks: the heading, the Level and counts lines, a line
    linking the section at the tag, and a length GitHub takes; the attached notes carry the entries."""
    problems = notes_problems(body.text, version, held, counts, end, entries=False)
    link = f"/blob/{version}/{UPGRADE_NOTES}#"
    if not any(link in line for line in LINE_BREAK.split(body.text)):
        problems.append(f"{RELEASE_NOTES} do not link the ## {version} section at the tag: no line holds {link}")
    return problems + length_problems(body, SHORT_BODY_STEP)


@dataclass(frozen=True)
class ReleaseNotes:
    """A release notes file: its text with each line end read as a newline, and how many characters the file holds as
    gh sends it, each carriage return counted."""

    text: str
    characters: int


def _read_notes(path: Path, what: str = RELEASE_NOTES) -> ReleaseNotes:
    """The release notes at `path`, or the notes `what` names. Anything but a regular file there, such as a folder or a
    FIFO, whose read would block until a writer came, is refused by its kind before anything opens it."""
    try:
        if not file_presence.is_present(path):
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(path))
        # utf-8-sig: a notes file Windows PowerShell 5's Set-Content -Encoding UTF8 writes opens with a byte order mark.
        sent = path.read_bytes().decode("utf-8-sig")
    except file_presence.NotAFile:
        raise ReleaseNotesError(f'cannot read {what} "{flat_text(str(path))}": not a file') from None
    except (OSError, UnicodeError) as error:
        raise ReleaseNotesError(f'cannot read {what} "{flat_text(str(path))}": {flat_text(str(error))}') from error
    # Every line end read as a newline, as reading the file as text does.
    return ReleaseNotes(sent.replace("\r\n", "\n").replace("\r", "\n"), len(sent))


def _check(
    root: Path, version: str, start: str, end: str, notes: Path, attached: Path | None, client: GitHubClient
) -> int:
    problems: list[str] = []
    kept: list[str] = []
    try:
        missing, kept = authored_layout(missing_entries(root, version, start, end), client)
        if not missing:
            body = _read_notes(notes)
            full = None if attached is None else _read_notes(attached, ATTACHED_NOTES)
            held = held_section(root, version, end)
            counts = milestone_counts(client, version)
            if full is None:
                problems = notes_problems(body.text, version, held, counts, end) + length_problems(body, ATTACH_STEP)
            else:
                problems = notes_problems(full.text, version, held, counts, end, what=ATTACHED_NOTES)
                problems += body_problems(body, version, held, counts, end)
    except ReleaseNotesError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    for line in kept:
        print(line, file=sys.stderr)
    if missing:
        print(
            f"BEHIND {len(missing)} {'entry' if len(missing) == 1 else 'entries'}: the commits from {start} to {end} "
            f"carry upgrade-note entries the ## {version} section of {UPGRADE_NOTES} at {end} lacks; carry them into "
            "it through a pull request before tagging."
        )
        for item in missing:
            print(f"\n{item.rendered()}")
        return 1
    for problem in problems:
        print(f"NOTES_INCOMPLETE {problem}")
    if problems:
        return 1
    carried = (
        "and the release notes open with it and carry the line --counts prints."
        if attached is None
        else (
            "the attached release notes open with it and carry the line --counts prints, and the release notes link it."
        )
    )
    print(
        f"CURRENT ## {version} in {UPGRADE_NOTES} at {end} holds every upgrade-note entry from {start} to {end}, "
        + carried
    )
    return 0


@dataclass(frozen=True)
class MilestoneIssue:
    number: int
    labels: frozenset[str]
    open: bool
    completed: bool


def _pages(client: GitHubClient, endpoint: str) -> list[object]:
    """Every item of a paginated REST listing, read with `--paginate --slurp`, which wraps each page's array in one;
    ReleaseNotesError when gh fails or answers with something that is not pages of items."""
    try:
        pages = client.json(["api", endpoint, "--paginate", "--slurp"])
    except GitHubError as error:
        raise ReleaseNotesError(f"cannot read {endpoint}: {error}") from error
    if not isinstance(pages, list) or not all(isinstance(page, list) for page in pages):
        raise ReleaseNotesError(f"gh api {endpoint} answered with something that is not pages of items")
    return [item for page in pages for item in page]


def _kind(item: dict[str, object], key: str) -> str:
    """What a field of a GitHub object holds, named by its kind alone: a refusal never prints the object or a value,
    since a milestone's description and an issue's title and body are anyone's text, of any length."""
    if key not in item:
        return "missing"
    return "null" if item[key] is None else type(item[key]).__name__


def _whole(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _milestone(client: GitHubClient, version: str) -> tuple[int, int]:
    """The milestone titled version, as its number and the count of items on it, open and closed, pull requests
    included, as GitHub keeps them; ReleaseNotesError when no milestone, or more than one, has the title, or a field
    of it is not a whole number."""
    found = [item for item in _pages(client, MILESTONES) if isinstance(item, dict) and item.get("title") == version]
    if len(found) != 1:
        raise ReleaseNotesError(f"{len(found)} milestones are titled {version}; --counts reads exactly one")
    keys = ("number", "open_issues", "closed_issues")
    counts = [value for value in (found[0].get(key) for key in keys) if isinstance(value, int) and _whole(value)]
    if len(counts) != len(keys):
        wrong = [f"{key} is {_kind(found[0], key)}" for key in keys if not _whole(found[0].get(key))]
        raise ReleaseNotesError(f"gh answered with milestone {version} whose {', '.join(wrong)}")
    number, opened, closed = counts
    return number, opened + closed


def _milestone_issue(version: str, number: int, item: dict[str, object]) -> MilestoneIssue:
    """Issue number of the REST listing; ReleaseNotesError, naming each field that is wrong by its kind, when the item
    is not one."""
    labels, state, reason = (item.get(key) for key in ("labels", "state", "state_reason"))
    wrong = []
    if not isinstance(labels, list):
        wrong.append(f"labels is {_kind(item, 'labels')}")
    elif not all(isinstance(label, dict) and isinstance(label.get("name"), str) for label in labels):
        wrong.append("labels hold a label with no name")
    if state not in (OPEN, CLOSED):
        wrong.append("state is not open or closed" if isinstance(state, str) else f"state is {_kind(item, 'state')}")
    if reason not in CLOSE_REASONS:
        wrong.append(
            "state_reason is not a reason GitHub closes an issue for"
            if isinstance(reason, str)
            else f"state_reason is {_kind(item, 'state_reason')}"
        )
    if wrong or not isinstance(labels, list):
        raise ReleaseNotesError(f"gh answered with issue #{number} of milestone {version} whose {', '.join(wrong)}")
    found = frozenset(label["name"] for label in labels)
    return MilestoneIssue(number, found, state == OPEN, state == CLOSED and reason in COMPLETED_REASONS)


def _refused(version: str, issues: list[MilestoneIssue]) -> list[str]:
    """Why the milestone's fixed issues cannot be counted: each one with no kind label, an origin label and no `bug`, or
    two origin labels, named by number."""
    fixed = [issue for issue in issues if issue.completed]
    problems = (
        ("carry no kind label", [issue.number for issue in fixed if not issue.labels & set(KIND_LABELS)]),
        (
            f"carry an origin label without `{DEFECT_LABEL}`",
            [issue.number for issue in fixed if issue.labels & set(ORIGIN_LABELS) and DEFECT_LABEL not in issue.labels],
        ),
        (
            "carry more than one origin label",
            [issue.number for issue in fixed if len(issue.labels & set(ORIGIN_LABELS)) > 1],
        ),
    )
    return [
        f"closed issues on milestone {version} {what}: {', '.join(f'#{number}' for number in sorted(numbers))}"
        for what, numbers in problems
        if numbers
    ]


RUN_AGAIN = "run it again once none is moving"


def _numbers(numbers: list[int]) -> str:
    return ", ".join(f"#{number}" for number in numbers)


def _milestone_rows(client: GitHubClient, version: str, endpoint: str) -> dict[int, dict[str, object]]:
    """One read of the milestone's listing, each row an object keyed by its whole number, in the listing's order;
    ReleaseNotesError for a row that is not one, or a number given twice: issues and pull requests share one sequence
    of numbers, so a number given twice is one row read twice."""
    rows: list[tuple[int, dict[str, object]]] = []
    for item in _pages(client, endpoint):
        if not isinstance(item, dict):
            raise ReleaseNotesError(f"gh answered with an item of milestone {version} that is not an object")
        number = item.get("number")
        if not isinstance(number, int) or not _whole(number):
            raise ReleaseNotesError(
                f"gh answered with an item of milestone {version} whose number is {_kind(item, 'number')}"
            )
        rows.append((number, item))
    seen = collections.Counter(number for number, _ in rows)
    repeated = sorted(number for number, times in seen.items() if times > 1)
    if repeated:
        raise ReleaseNotesError(
            f"the listing of milestone {version} gives {_numbers(repeated)} more than once, so an issue moved on or "
            f"off the milestone while gh read it; {RUN_AGAIN}"
        )
    return dict(rows)


def milestone_counts(client: GitHubClient, version: str) -> str:
    """The release notes' line counting the milestone's fixed bugs by origin label and the auditor gaps on it.

    Raises ReleaseNotesError when gh cannot read the milestone or its issues, no milestone has the title, the listing
    gives a number more than once, a second listing gives other numbers, or the listing disagrees with the milestone's
    own counts, an item is not an issue, or a fixed issue's labels cannot be counted.
    """
    number, held = _milestone(client, version)
    endpoint = MILESTONE_ISSUES.replace("{number}", str(number))
    # An issue joining or leaving the milestone while gh reads the pages shifts a page boundary either way: one row
    # comes twice and another not at all, or a row is skipped while one that joined takes its place. Either keeps the
    # milestone's totals, so the listing is read twice and each read must give each number once, and the same numbers.
    rows = _milestone_rows(client, version, endpoint)
    differ = sorted(rows.keys() ^ _milestone_rows(client, version, endpoint).keys())
    if differ:
        raise ReleaseNotesError(
            f"two listings of milestone {version} differ in {_numbers(differ)}, so an issue moved on or off the "
            f"milestone while gh read it; {RUN_AGAIN}"
        )
    if len(rows) != held:
        raise ReleaseNotesError(
            f"milestone {version} holds {held} issues and pull requests, but its listing gave {len(rows)}; "
            "count them by hand"
        )
    issues = [_milestone_issue(version, key, row) for key, row in rows.items() if "pull_request" not in row]
    refused = _refused(version, issues)
    if refused:
        raise ReleaseNotesError("; ".join(refused))
    bugs = [issue.labels & set(ORIGIN_LABELS) for issue in issues if issue.completed and DEFECT_LABEL in issue.labels]
    by_origin = [f"{origin} {sum(origin in origins for origins in bugs)}" for origin in ORIGIN_LABELS]
    gaps = sum(AUDITOR_GAP_LABEL in issue.labels and (issue.open or issue.completed) for issue in issues)
    return (
        f"Defects fixed: {len(bugs)} ({', '.join(by_origin)}, no origin label {sum(not origins for origins in bugs)}). "
        f"Auditor gaps: {gaps}."
    )


def _client(root: Path, client: GitHubClient | None) -> GitHubClient:
    """The client given, or one whose gh runs in the checkout, since gh reads the repository from its directory."""
    return client or GitHubClient(runner=functools.partial(subprocess_runner, cwd=root))


def _counts(version: str, client: GitHubClient) -> int:
    try:
        print(milestone_counts(client, version))
    except ReleaseNotesError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    return 0


def _read_releasing(root: Path) -> str:
    try:
        return file_presence.read_regular_text(root / RELEASING_DOC)
    except (OSError, UnicodeError) as error:
        raise ReleaseNotesError(f"cannot read {RELEASING_DOC}: {error}") from error


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Write a release's upgrade-notes section from its merged commits.")
    parser.add_argument("version", help="the version being released, such as v0.5.0")
    parser.add_argument("--from", dest="start", help="the previous release's ref; defaults to the last tag before --to")
    parser.add_argument(
        "--to", dest="end", help=f"the release's ref; defaults to HEAD, or to {RELEASE_BRANCH} with --check"
    )
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--write", action="store_true", help=f"insert the section into {UPGRADE_NOTES}")
    action.add_argument(
        "--check",
        action="store_true",
        help=f"compare the section {UPGRADE_NOTES} holds at --to with the entries the range carries",
    )
    action.add_argument(
        "--counts",
        action="store_true",
        help="print the release notes' counts of the milestone's fixed bugs by origin and the auditor gaps on it",
    )
    parser.add_argument(
        "--notes",
        type=Path,
        metavar="FILE",
        help="with --check, the release notes to publish, which must hold the section and the line --counts prints",
    )
    parser.add_argument(
        "--attached",
        type=Path,
        metavar="FILE",
        help="with --check and --notes, the full release notes the release attaches when they pass GitHub's limit",
    )
    return parser


def main(argv: list[str] | None = None, root: Path = REPOSITORY_ROOT, client: GitHubClient | None = None) -> int:
    parser = _parser()
    options = parser.parse_args(argv)
    if not is_release_tag(options.version):
        parser.error(f"the version must be a release tag such as v1.2.3, not {options.version!r}")
    if options.check and options.notes is None:
        parser.error("--check reads the release notes too: give --notes FILE")
    if options.notes is not None and not options.check:
        parser.error("--notes is read only with --check")
    if options.attached is not None and not options.check:
        parser.error("--attached is read only with --check and --notes")
    if options.counts:
        if options.start is not None or options.end is not None:
            parser.error("--counts reads the milestone, not a range: drop --from and --to")
        return _counts(options.version, _client(root, client))
    options.end = options.end or (RELEASE_BRANCH if options.check else "HEAD")
    try:
        start = options.start or last_release_before(root, options.end)
    except ReleaseNotesError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    if options.check:
        return _check(root, options.version, start, options.end, options.notes, options.attached, _client(root, client))
    try:
        levels = versioning_levels(_read_releasing(root))
        entries, kept = authored_layout(range_entries(root, start, options.end), _client(root, client))
        section = version_section(options.version, entries, levels)
    except (OSError, ReleaseNotesError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    for line in [*shared_headings(entries), *kept]:
        print(line, file=sys.stderr)
    if not options.write:
        print(section, end="")
        return 0
    path = root / UPGRADE_NOTES
    try:
        notes = file_presence.read_regular_text(path).replace("\r\n", "\n")
    except (OSError, UnicodeError) as error:
        print(f"ERROR: cannot read {UPGRADE_NOTES}: {error}", file=sys.stderr)
        return 2
    try:
        updated = insert_section(notes, options.version, section)
    except ReleaseNotesError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    try:
        # In the place of a link at the notes, never through it; a link at a folder on the way raises OSError.
        atomic_file.replace_tracked(root, Path(UPGRADE_NOTES), updated)
    except OSError as error:
        print(f"ERROR: cannot write {UPGRADE_NOTES}: {error}", file=sys.stderr)
        return 2
    print(f"Wrote ## {options.version} from {start}..{options.end} into {UPGRADE_NOTES}.")
    return 0


if __name__ == "__main__":
    # The section is Markdown the repository keeps with LF endings, so a redirected run writes LF too.
    run_main(lambda: main(sys.argv[1:]), errors="backslashreplace", newline="\n")
