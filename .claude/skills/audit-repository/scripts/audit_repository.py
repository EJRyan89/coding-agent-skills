"""The deterministic parts of this repository's audits after each release and before it, so the agent only starts
the readers, confirms what they find, and files it.

    release        group the files changed since the last release HEAD holds, the highest release tag reachable
                   from it as ejryan89-skill-core's release_tags.py defines one (or --since REF), into the four areas
                   and write the briefs for each area that changed, for the release audit before tagging
    rotation       name the area the rotation record shows read whole least recently and write its whole-area briefs,
                   and first those of the files the last audit left unread, naming in each the open issues the next
                   milestone carries, for the rotation audit after tagging;
                   with --record TAG --briefs DIR, append that area to the record for TAG instead, once the coverage
                   reported in DIR, the directory its BRIEFS line named, shows every file of the area read whole, or
                   with --unread, with each file left recorded as unread; this is refused when DIR's briefs are not
                   those of the area, whole, at their commit, and in the main
                   checkout, so it lands through a worktree's pull request: it writes a copy beside the record and
                   replaces the record with it, so a write that fails leaves the record as it was, and it is refused
                   while another run writes a record of the same checkout, as guidance --record is. The entry names the
                   questions the briefs asked. With --ask AREA, write instead the briefs of a question sweep, which
                   search AREA for the questions neither its last whole read nor a sweep asked, and nothing else, and
                   which --record TAG --briefs DIR records as asked, never as a whole read. Nothing checks that a
                   sweep's readers answered
    coverage       save the last line a reader read of each file of its rotation BRIEF, as <number>=<last line>,
                   <number>=skimmed, or <number>=unread, or from standard input when the one item is -, in a new file
                   beside the brief, and print what is not read whole yet; with no item, or with the briefs directory
                   in place of a brief, only print it. It takes a reader's word for the line, so it cannot tell a file
                   searched from one read, nor a line the reader's tool cut short
    guidance       write one brief per runtime the deployer supports and for Python, naming the pages of its published
                   guidance the guidance record lists, the files of this repository that state facts about it, and
                   the questions a reader answers for each page, and for a runtime the changelog the
                   runtime-changelogs.yml workflow watches and the release it was read through, for the guidance audit
                   after tagging; refused while the record names no page for a runtime
                   skills/ejryan89-skill-core/scripts/runtime_support.py lists, or none for Python. With --record TAG,
                   append TAG to every page's reads instead, from a worktree as rotation --record does, keeping the
                   record's changelogs, whose read_through the maintainer moves forward by hand in the same pull request
    twins          list each fix merged since the last release HEAD holds (or --since REF): each commit of HEAD's
                   first-parent history whose title is typed fix, and each pull request typed fix a merge train there
                   landed, read from the train's message and at its reviewed head, which is fetched when the checkout
                   lacks it, with the lines it removed from files that are not regression suites, which name the
                   construct it corrected, and the lines HEAD still holds that contain one of them, then write the
                   briefs a reader judges twins and their patterns from, for the twin sweep before tagging; a release
                   with no fix prints FIXES 0 and writes no brief, and a train this cannot read ends the run
    duplicates     search the open issues for each QUERY, so a finding already filed is not filed twice
    remove-briefs  delete a briefs directory a release, rotation, guidance, or twins run printed as BRIEFS, and nothing
                   else:
                   one holding the BRIEFS_MARKER file the run wrote before its first brief, naming the directory, and
                   beside it only briefs and coverage reports

Both records hold release tags only, as release_tags.py defines them, and a read's recency is its tag's place among
releases, whatever order a record lists its reads in: an area's last read and a page's are those of the latest
release, and NEXT and SUBJECT name the earliest of them.

An area holding more than MAX_FILES_PER_READER files, or more than MAX_BYTES_PER_READER bytes, is split between readers
by directory: one brief per part, no part above either limit, and a directory split only when it alone is above one. A
file above the byte limit by itself is a part of its own, whose brief asks for it in consecutive parts. A twin sweep
gives each reader FIXES_PER_READER fixes, in the order they merged, and more each when that would need more than
MAX_TWIN_READERS readers, so the readers stay bounded and every fix is still read. A removed line is searched for when
it is at least MIN_CONSTRUCT_CHARS long once stripped, holds a letter or digit, is no Python import, and is not added
back elsewhere in the fix, a line longer than GREP_PATTERN_BYTES bytes of UTF-8 searched by its first part that long and
matched whole; a brief lists at most MAX_CONSTRUCT_LINES of them and MAX_HITS places. A release, rotation, guidance, or
twins run reads the open milestones and, for rotation, the next milestone's open issues through gh, from the checkout
audited.

Every line is one fact:

    BASE <ref> <commit>                release and twins: where the diff or the fixes start
    HEAD <commit>                      the commit the briefs describe
    CHANGED <count>                    release: the files changed since the base
    AREA <area> <count>                release: the files changed in each area, every area listed
    RECORD "<file>"                    rotation: the rotation record read, from the top of the repository
    READ <area> <tag> <date>           rotation: the last audit that read each area whole
    UNREAD <area>                      rotation: an area no recorded audit has read whole
    NEXT <area>                        rotation: the area to read whole now
    UNASKED <area> <question>          rotation: a question neither the last whole read of an area nor a sweep asked,
                                       for each area but the next, which is read with every question
    FILES <count>                      rotation: the files in that area at HEAD, or with --ask in the area given
    LEFT "<path>"                      rotation: a file the last audit left unread, which its own brief asks for
    LEFT_GONE "<path>"                 rotation: one HEAD no longer holds, which no brief asks for
    COVERED <brief> <read> <count>     coverage: how many of a brief's files are read whole
    UNCOVERED <brief> <number> "<path>" <why>
                                       coverage and rotation --record: a file that is not: short or past-end of its
                                       last line, skimmed, unread, or not-reported
    RECORDED <tag> <area> <date>       rotation --record: the entry appended to the record
    RECORDED_QUESTIONS <tag> <area> <count>
                                       rotation --record: the questions of a sweep appended to the record
    GUIDANCE_RECORD "<file>"           guidance: the guidance record read, from the top of the repository
    SUBJECT <subject> <pages> <tag>    guidance: a runtime, or python, with its pages and the oldest of their last
                                       reads, or never when a page has none
    RECORDED_PAGES <tag> <count>       guidance --record: the pages the tag was appended to
    MILESTONE <severity> "<title>"     the milestone a finding of each severity is filed into, or none when no open
                                       milestone is that one
    CARRIED <number> "<title>"         rotation: an open issue of the next milestone, also named in every brief
    PROVENANCE "<sentence>"            the sentence that opens each filed issue's body: the audit, its scope, its date
    DRIFT <kind> <what it is>          each kind of drift the briefs ask the readers to look for, which for guidance
                                       are the guidance kinds
    QUESTION <name> <what it asks>     release and rotation: each question the briefs ask of every file, which a
                                       finding names in its question field when it found the finding
    TEMPLATE <field> <what it holds>   each field of a finding the briefs ask for
    SECTION <name> <what it holds>     each section of the report, in order
    READERS <area> <count>             the briefs, one per reader, an area's files, or twins' fixes, are split into;
                                       <area>-unread for the files of it the last rotation audit left, and
                                       <area>-questions for a question sweep's
    BRIEFS "<directory>"               the new directory holding the briefs
    BRIEF <name> "<file>"              one brief, the whole prompt for one read-only reader: <area> for a whole
                                       area, <area>-<part> for one part of it, <area>-unread, split the same way,
                                       for the files of it left unread, <area>-questions, split the same way, for a
                                       question sweep, <subject> for a guidance brief,
                                       twins or twins-<part> for the twin sweep
    FIXES <count>                      twins: the fixes merged since the base
    FIX <commit> <pull> "<title>"      twins: one fix, oldest first, with its pull request's number, or none; a merge
                                       train's is its pull request's reviewed head
    CONSTRUCT <commit> <count>         twins: the removed lines of the fix searched for
    CONSTRUCT_CUT <commit> <limit>     twins: the brief lists only the first <limit> of them
    HITS <commit> <count>              twins: the lines HEAD holds that contain one, up to MAX_HITS
    HITS_CUT <commit> <limit>          twins: HEAD holds more than the <limit> listed
    MECHANISM <name> <what it is>      twins: each mechanism a pattern may propose to stop it recurring
    MATCHES <query> <count>            duplicates: how many open issues the query numbered <query>, from 1, found
    MATCH <query> <number> "<title>"   duplicates: one of them
    MATCHES_CUT <query> <limit>        duplicates: the query found more open issues than the <limit> listed
    REMOVED "<directory>"              remove-briefs: the briefs directory deleted

A title is printed as a JSON string, flattened to one line. A git or gh command that fails is reported with its own
reason, a git command's cut to its first REASON_CHARACTERS characters (flat_text.py), since git may quote what it was
given, such as a whole construct line; a ref is reported as naming no commit only when git finds none, and a
repository with no release reachable from HEAD only when git lists no release tag reaching it.

Exit status:
  0  the briefs were written, the entry or the reads recorded, the coverage saved or printed, whatever is left to
     read, the search run, or the directory deleted
  1  a last line FAILED <reason>, among them rotation --record over a file not read whole, after its UNCOVERED lines
  2  a usage error
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "skills" / "ejryan89-skill-core" / "scripts"))
from console import read_utf8_input, run_main

import argparse
import ast
import contextlib
import re
import secrets
import tempfile
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import date
from functools import partial
from typing import TYPE_CHECKING, Any, TypeGuard

import atomic_file
import calendar_date
import file_lock
import file_presence
import guidance_record
import json_reader
import json_writer
import private_folder
import python_reader
import versions
import whole_number
from atomic_file import UnfinishedCopyError
from flat_text import flat_text, reason_line, single_line
from forms_considered import title_fault
from git_client import OBJECT_NAME, GitClient, GitError, command_name, output_line, output_lines
from github_client import GitHubClient, GitHubError, Listing, subprocess_runner
from github_remote import OWNER_AND_NAME, github_repository
from guidance_record import GUIDANCE_PATH, PYTHON_SUBJECT, Changelog, GuidanceRecord, GuidanceRecordError, Page
from link_probe import is_plain_directory, is_plain_file
from markdown_sections import markdown_section
from module_assignments import sole_assignment
from path_containment import resolved_path
from path_keys import path_key
from release_tags import is_release_tag, last_release, release_order
from suite_names import is_suite_name

if TYPE_CHECKING:
    # For the annotation alone: this script reads runtime_support.py as text, so one it cannot read is a FAILED line.
    from runtime_support import RuntimeTable

# Each write the tracked-write policy of tests/validation/fsops_platform.py finds here that is no write of a tracked
# file, with why.
TRACKED_WRITES_ALLOWED = {
    "tempfile.mkdtemp": "makes the briefs directory under the temporary directory",
    "json_writer.write": "writes the briefs marker in the briefs directory tempfile.mkdtemp made, and a coverage "
    "report in one holding the marker a run wrote",
    "write_text": "writes a brief in the briefs directory tempfile.mkdtemp made",
    "unlink": "remove-briefs deletes a brief, a coverage report, and the marker from a briefs directory holding the "
    "marker a run wrote",
    "rmdir": "remove-briefs deletes a briefs directory once it holds nothing a run did not write",
}

# The rotation record, relative to the top of the repository it describes.
RECORD_PATH = ".claude/skills/audit-repository/references/rotation.json"
# The lock file record_lock takes in a checkout's own Git directory, where no status or commit sees it.
RECORD_LOCK = "records.lock"
# What each command records with --record, as its refusal of the main checkout names it.
RECORDED = {"rotation": "the rotation area", "guidance": "the guidance audit"}
# The most files one reader is given, and the most bytes of them, about 150,000 tokens, so that what a brief asks to be
# read whole fits what its reader can hold beside its searches and its report; a larger area is split between readers by
# directory.
MAX_FILES_PER_READER = 60
MAX_BYTES_PER_READER = 600_000
# Every briefs directory starts with this, directly in the temporary directory; remove-briefs deletes no other.
BRIEFS_PREFIX = "audit-repository-"
# The file a run writes in its briefs directory before any brief, naming the directory; remove-briefs deletes only a
# directory holding it, so a directory another program named with the prefix is left alone.
BRIEFS_MARKER = ".audit-repository-briefs.json"
# Where the deployer catalogues the runtimes it supports, read as literals so the audit runs no deployer code.
RUNTIME_CATALOGUE = "skills/ejryan89-skill-core/scripts/runtime_support.py"
PYTHON_TITLE = "Python"
# The end of the name of each coverage report the coverage command writes beside a rotation run's briefs.
COVERAGE_SUFFIX = ".coverage.json"
# What a reader gives in place of the last line it read of a file, and why a file is not read whole: a line short of the
# file's end or past it, what the reader gave, or nothing. The first that holds of any report is the one named.
UNREAD_WORDS = ("skimmed", "unread")
UNCOVERED_REASONS = ("short", "past-end", *UNREAD_WORDS, "not-reported")
# What `coverage` takes items from standard input by, for a list a command line cannot hold.
FROM_INPUT = "-"
# The most open issues one duplicate search lists, and one milestone's open issues the rotation brief names.
SEARCH_LIMIT = 30
CARRIED_LIMIT = 1000


@dataclass(frozen=True)
class Area:
    """One audit area: the files it owns and what a reader consults beside them.

    A path ending in "/" owns everything below it; any other path owns that one file. An area with no paths owns
    every file no other area does.
    """

    name: str
    title: str
    paths: tuple[str, ...]
    consult: tuple[str, ...]


DEPLOYER = Area(
    "deployer",
    "the deployer",
    ("deploy.py", "deployer/", "deploy-meta/", "agents/", "source.json"),
    (
        "CLAUDE.md",
        ".github/SECURITY.md",
        "docs/installation.md",
        "docs/recovery.md",
        "docs/releasing.md",
        "docs/upgrade-notes.md",
        "tests/deployer/",
    ),
)
CODE_REVIEW = Area(
    "code-review",
    "the code review skills",
    (
        "skills/ejryan89-code-review-core/",
        "skills/review-prs/",
        "skills/flag-review-finding/",
        "tools/skill_evals.py",
        "docs/code-review-operations.md",
        "docs/code-review-operations-contract.md",
    ),
    (
        "CLAUDE.md",
        ".github/SECURITY.md",
        "docs/adding-a-skill.md",
        "docs/upgrade-notes.md",
        "agents/code-review-reviewer.md",
        "tests/tools/test_skill_evals.py",
    ),
)
OTHER_SKILLS = Area(
    "other-skills",
    "the other skills",
    ("skills/", "docs/skills.md"),
    (
        "CLAUDE.md",
        ".github/SECURITY.md",
        "docs/adding-a-skill.md",
        "docs/upgrade-notes.md",
        "deploy-meta/",
        "deployer/tools.py",
    ),
)
INFRASTRUCTURE = Area(
    "infrastructure",
    "the repository's infrastructure and documents",
    (),
    ("CLAUDE.md", ".github/SECURITY.md", ".github/CONTRIBUTING.md", "docs/implementing-changes.md"),
)
# The rotation order, which also breaks a tie between areas read equally long ago.
AREAS = (DEPLOYER, CODE_REVIEW, OTHER_SKILLS, INFRASTRUCTURE)
# The order a file is matched in: the code review area owns files inside other areas' directories (tools/, docs/,
# skills/), and the infrastructure area takes whatever is left.
CLASSIFY_ORDER = (CODE_REVIEW, DEPLOYER, OTHER_SKILLS, INFRASTRUCTURE)
AREA_NAMES = tuple(area.name for area in AREAS)

DRIFT_KINDS = (
    ("contract", "a statement a contract or document makes that the code does not keep"),
    ("documents", "two documents that disagree"),
    ("untested-claim", "a claim no test holds"),
    ("grant", "a grant a skill declares and never uses, or a command it runs without one"),
    ("dead-code", "dead or duplicated code"),
    ("untested-change", "a changed behavior with no regression test"),
    ("error-path", "an error path that swallows a failure or misreports it"),
    ("trust-boundary", "anything an author controls that the threat model in .github/SECURITY.md does not cover"),
)
# The severities a finding may have; milestone_lines names the milestone each is filed into.
SEVERITIES = ("defect", "drift", "polish")
# When a finding's line was written, which a bug's `## Introduced` section records: the bug template's comment asks
# for the same, so a release's counts tell a regression a change made from a latent defect found later.
INTRODUCED = (
    "for a bug, the commit and pull request that wrote the line, from git log -S or -G or git blame, the first "
    "release tag holding it, and whether that pull request was a fix; for drift against an outside page, the upstream "
    "change that made it stale; or predates <tag> or unknown, naming what was searched; then a bug's origin label: "
    "hardening when only a crafted input or an injected fault triggers it, otherwise regression when that change is "
    "in the release under way or the last release tagged and latent when older, predates <tag> included, and no "
    "label for unknown; none for another template"
)
FINDING_FIELDS = (
    ("location", "path:line of each side, with forward slashes"),
    ("kind", "one kind of drift"),
    ("evidence", "both sides quoted: what one says and what the other does"),
    ("introduced", INTRODUCED),
    ("severity", "defect (a user can hit it), drift (a statement and the code part ways), or polish"),
    ("title", "a one-line issue title"),
    (
        "template",
        "bug, documentation, or enhancement; a trust-boundary finding is a bug before 1.0.0 and an advisory from it",
    ),
)
# The questions every release and rotation brief asks beside the kinds of drift, each drawn from defects that kept
# shipping past the briefs' own question; a finding names the one that found it, so later audits can count them.
# The rotation record names the questions an area was asked, so one that gains a form takes a new name: under the old
# one, an area asked before would read as asked about that form too.
AUDIT_QUESTIONS = (
    (
        "absence",
        "what each guard, gate, count, or measurement reports when its evidence was never produced, and whether its "
        'output tells "nothing found" from "nothing looked at"',
    ),
    (
        "universal-claim",
        'for each "every", "each", "the one", "never", or "always" a docstring, contract, or design row makes, the '
        "instance that breaks it; and for each claim that names a value by its source, as the report finalize recorded "
        "or the milestone's issues, which check of that source its reader makes, and an input that passes the reader's "
        "checks without coming from it",
    ),
    (
        "malformed-input",
        "for each reader of a file or record it did not just write: a wrong type at the top level and at field level, "
        "a key indexed but never validated, nesting past the recursion limit, an integer past the digit limit, "
        "invalid UTF-8, a directory, FIFO, socket, or device in the file's place, and a regular file in the place of a "
        "folder it reads, locks, or removes",
    ),
    ("sibling", "for each fix that touched these files since their last audit, the fixed construct's twin elsewhere"),
    (
        "successive-runs",
        "for each record a run writes that a later run reads (the deployment manifest's pin, owned items, and each "
        "skill's skill_deps; the journal; code-review records and run files; repo-cleanup's plans, seals, and sweep "
        "record; a reporting skill's history file), follow it through two runs: after run N, who owns each field, the "
        "user or the tool, and does run N+1 read it as the documents promise, including when run N was given the value "
        "in another form (a short name, another case, an equivalent path)? A test that asserts the state after one run "
        "without the next run's behavior is a finding, as the pin recorded as refs/tags/<tag> after one update, which "
        "the next release's update moved without --unpin, was (#1689)",
    ),
    (
        "interrupted-run",
        "for each record a run writes more than once, what is left when the run is killed between two of those writes, "
        "and what the next run or another reader of the record makes of it, as a run list saved without the group "
        "about to be prepared read as all finalized; and for each decision one process reads and another acts on, what "
        "another session can change between them, and whether the one that acts decides again under its own lock, as "
        "an update that read its own pin and then deployed over whatever pin stood there did not",
    ),
    (
        "pinned-contradiction",
        "for each test that pins a refusal's message, a fallback, or an unknown, None, or default outcome, the "
        "document line that promises that outcome: a test that pins what a document forbids is a finding, and so is a "
        "test comment that concedes its output is wrong, as one saying the message names the head even when only the "
        "base moved did",
    ),
    (
        "lesson-reach",
        "search docs/lessons.md for the names of these modules and suites, and for each pattern whose Use or Guard "
        "names one, an instance of its Rule here that its Guard does not exercise, as recovery's own refusals were for "
        "a preview guard that covered only those before recovery; the finding names the pattern",
    ),
    (
        "installed-copy",
        "for each deployer refusal, flag, status line, or path the installed update-coding-agent-skills reads: how "
        "does the previous release's installed copy, which runs this deployer from the fast-forwarded clone, behave "
        "with it, and does each way out the documents name work for that first update? A route only the new copy can "
        "take is a finding, and the upgrade note must name the way past it, as the installed copy whose advice to "
        "rerun with --unpin repeated its stop over a user's pin showed; tests/deployer/test_installed_update.py, "
        "which runs the latest release's installed update against a clone of the current tree, holds the answer",
    ),
    (
        "finished-write",
        "for each handler that cleans up after a failure or an interrupt, what it undoes when the write it guards had "
        "already taken place; for each pair of files that must agree, what holds them together when the second write "
        "fails or another run lands between; and for each check made before a write that is tried again, whether the "
        "check is made again too",
    ),
    (
        "overlapping-runs",
        "for each record a command loads, changes, and saves, and each key two runs may write: started twice at once, "
        "or with a long step between the load and the save, which value wins, and is it the right one? A lock that "
        "orders two writes does not choose between them",
    ),
    (
        "stale-target",
        "for each path, branch, commit, or name that is checked, offered, or confirmed and then acted on or read by, "
        "whether it can stand for something else by then, and whether the step that acts compares its content or "
        "commit, not only its name",
    ),
    (
        "reach-past-check",
        "for each command that changes files, what it overwrites or deletes by default that the check before it leaves "
        "out; for each checked path, which other paths are built from it and written, a lock among them; and for each "
        "rule that leaves out the thing at hand, which others of its kind it should leave out",
    ),
    (
        "two-answers",
        "where a document, a docstring, or a printed line says one command shows what another does, whether one "
        "function gives both answers or a test runs both on each kind of input either treats specially; and where two "
        "parts of one tool decide the same thing, such as which files are read or which values are accepted, whether "
        "they decide it in one place",
    ),
    (
        "short-answer",
        "for each answer built from evidence that can be cut short (a shallow history, a page of a longer list, a file "
        "cut at a limit, an entry dropped earlier, a read that failed), what it says when part is missing",
    ),
)
# A release or rotation finding's fields: the shared ones, and the question that found it.
AUDIT_FINDING_FIELDS = (*FINDING_FIELDS, ("question", "the question that found it, by its name, or none"))
# The report's sections, in order; Findings holds one entry of the fields above per finding.
REPORT_SECTIONS = (
    ("findings", "each finding confirmed against both sides, as the TEMPLATE fields"),
    ("unconfirmed", "each suspicion not confirmed against both sides, and why"),
    ("coverage", "each file: read whole, skimmed, or not read"),
)

# A rotation reader reports each file's coverage to the script as it reads, so its report names only what is left.
ROTATION_SECTIONS = (
    *REPORT_SECTIONS[:2],
    ("coverage", "the lines the coverage command last printed, and for each UNCOVERED file why it was not read whole"),
)

# A question sweep's reader searches rather than reads, so its report says what it did for each question.
SWEEP_SECTIONS = (
    *REPORT_SECTIONS[:2],
    (
        "answers",
        "each question by its name: what you searched for, each place it applies to and what that place does, or that "
        "it applies to none",
    ),
)

# The status letters `git diff --name-status --no-renames` prints between two commits: added, deleted, modified, and
# type changed. Renames and copies are never detected, and unmerged and unknown entries only a working tree holds.
CHANGE_STATUSES = frozenset({"A", "D", "M", "T"})
# A squash commit's title that names a fix, as "Pull requests" in docs/implementing-changes.md types one, and the pull
# request number GitHub appends to it.
FIX_TITLE = re.compile(r"fix(\([^()]*\))?: ")
PULL_NUMBER = re.compile(r"\(#(\d+)\)$")
# A merge train's squash commit, which lands several pull requests at once: its title, how that title starts, and its
# body's list of what it landed, one entry per pull request with its reviewed head and its title. GitHub wraps the body,
# so an entry's title may start on the line after its opening, and any line of it may start with `- `.
TRAIN_OPENING = "chore: merge train "
TRAIN_TITLE = re.compile(
    re.escape(TRAIN_OPENING) + r"[0-9]+: land (?P<landed>#[0-9]+(?:, #[0-9]+)*(?: and #[0-9]+)?) \(#[0-9]+\)"
)
TRAIN_LIST = "## Changes"
TRAIN_ENTRY_OPENING = re.compile(rf"- {OWNER_AND_NAME}#[0-9]+ at `")
TRAIN_ENTRY = re.compile(
    rf"- (?P<repository>{OWNER_AND_NAME})#(?P<pull>[0-9]+) at `(?P<head>[0-9a-f]{{7,64}})`: (?P<title>\S.*)"
)
REMOTE_URL_READ_ALLOWED = {
    "remote_naming": "names the remote member_commit fetches from, by the URL git fetches from alone, so a github.com "
    "URL that git rewrites to a mirror or a path never names one",
}
# Readers of one form this repository writes, not of Markdown, where markdown_sections owns reading a document's spans.
LANGUAGE_READER_ALLOWED = {
    "TRAIN_ENTRY": "reads the head in the one place a train's entry writes it, and refuses an entry of any other form",
}
# The fetch member_commit makes, which adds objects to the checkout's store and writes nothing else, whatever the
# configuration sets: no FETCH_HEAD, no tag, no ref by the remote's own refspec, no commit graph, no submodule's fetch,
# and no maintenance.
OBJECTS_FETCH = (
    "fetch",
    "--quiet",
    "--no-write-fetch-head",
    "--no-tags",
    "--refmap=",
    "--no-write-commit-graph",
    "--no-recurse-submodules",
    "--no-auto-maintenance",
)
# A hunk header of `git diff -U0`: the old side's count, then the new side's, each 1 when omitted.
HUNK_HEADER = re.compile(r"@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@")
# A removed line shorter than this, once stripped, is too common to search for, such as `return None` or `)`.
MIN_CONSTRUCT_CHARS = 16
IMPORT_LINE = re.compile(r"(import \S|from \S+ import )")
# The most removed lines of one fix a brief lists, though every one is searched for, and the most places at HEAD a
# brief lists for one fix.
MAX_CONSTRUCT_LINES = 12
MAX_HITS = 30
# The most characters of pathspecs one git diff is given, well inside the Windows command line's limit.
PATHSPEC_CHARS = 8000
# The most UTF-8 bytes of one construct line git grep is given. git built with PCRE refuses a fixed pattern past the
# size PCRE compiles, 32,764 bytes on git 2.56.1 on macOS and possibly less on another build, so a longer line is
# searched by a part well inside that and matched whole afterwards.
GREP_PATTERN_BYTES = 8000
# The fixes one reader is given, and the most readers a sweep starts: past FIXES_PER_READER * MAX_TWIN_READERS fixes,
# each reader is given more, so no fix goes unread.
FIXES_PER_READER = 10
MAX_TWIN_READERS = 8
# A twin's fields, the mechanisms a pattern may propose, and the sweep's report sections, in order.
TWIN_FIELDS = (
    ("fix", "the fix's commit and pull request"),
    ("location", "path:line of the twin, with forward slashes"),
    ("evidence", "the line the fix corrected and the twin's line, both quoted"),
    ("introduced", INTRODUCED),
    ("pattern", "the pattern it is an instance of, by the name the Patterns section gives it"),
    ("severity", "defect (a user can hit it), drift (a statement and the code part ways), or polish"),
    ("title", "a one-line issue title"),
    (
        "template",
        "bug, documentation, or enhancement; a trust-boundary twin is a bug before 1.0.0 and an advisory from it",
    ),
)
MECHANISMS = (
    ("helper", "a shared helper every site calls, so the construct has one home"),
    ("policy", "a validation policy under tests/validation/ that refuses the construct"),
    ("corpus", "a corpus case, a fixture every reader or writer of its kind is run against"),
)
TWIN_SECTIONS = (
    ("twins", "each twin confirmed against the fix's diff and the twin's line, as the TEMPLATE fields"),
    (
        "patterns",
        "each pattern the twins share: its name, its twins, the docs/lessons.md pattern it is an instance of or new, "
        "and the MECHANISM that would stop it recurring, with where it would live",
    ),
    ("dismissed", "each hit that is not a twin, and why: sanctioned, held by a policy, already fixed, or unrelated"),
    ("coverage", "each fix: the construct named and searched, or why not"),
)


# What a reader compares a runtime's pages with: each file of this repository that states facts about the runtime,
# and where in it, under the runtime's name in skills/ejryan89-skill-core/scripts/runtime_support.py; a file the
# checkout does not hold is left out of the brief. Codex and Copilot CLI read the adapters the deployer renders, while
# Claude Code is the runtime the skills are written for, so its facts are in its subagent, hook, evaluation, prompt,
# skill, and plugin files instead.
SHARED_RUNTIME_FACTS = (
    (
        "skills/ejryan89-skill-core/scripts/runtime_support.py",
        "the runtime's capabilities and the comment that gives their reasons",
    ),
    ("deploy-meta/", "each skill's runtime_support declaration for the runtime"),
    ("docs/code-review-operations-contract.md", "the Threat model rows that name the runtime"),
    ("README.md", "the supported-runtimes table"),
    ("skills/audit-skill/references/provenance.json", "each check whose source is one of these pages"),
    ("skills/audit-ai-config/references/provenance.json", "each check whose source is one of these pages"),
)
ADAPTED_RUNTIME_FACTS = (
    ("deployer/render.py", "how the runtime adapter is rendered for the runtime"),
    ("tools/runtime_canary.py", "the command line that starts the runtime"),
    (
        "skills/ejryan89-code-review-core/scripts/review_hosts.py",
        "the command line the review host starts the runtime with",
    ),
    (
        "CLAUDE.md",
        "Parallel sessions, on how a session keeps to its worktree, and Maintaining AI Agent Config, on which files it"
        " reads",
    ),
    (
        "docs/design.md",
        "the reviewer guard's row of the Trust model, and Generated instruction projections under Considered and"
        " declined",
    ),
    ("docs/installation.md", "Codex CLI settings, and the PowerShell rows of Requirements and Installing the tools"),
    ("docs/code-review-operations.md", "Inline reviews, on the capabilities the runtime offers a review"),
    ("deployer/tools.py", "the runtime's `Tool` and version floor, and `CODEX_SANDBOX_PROBE` and `codex_sandbox_mode`"),
    ("deployer/check.py", "the runtime lines, and the codex sandbox and pwsh command lines it reports"),
    ("deployer/discovery.py", "`parse_copilot`, and `codex_requests` and `parse_codex` for the app-server skills/list"),
    ("deployer/verify.py", "how each runtime's listing is judged: `adapter_line` and `catalogued`"),
    (".github/workflows/deployable.yml", "the runtime version it installs and the Codex sandbox it writes"),
    (
        "tools/skill_shims.py",
        "the `SANDBOX_NEEDS` constant and the shim text on how Codex resolves paths and what its sandbox refuses",
    ),
)
RUNTIME_FACTS: RuntimeTable[tuple[tuple[str, str], ...]] = {
    "claude-code": (
        *SHARED_RUNTIME_FACTS,
        ("agents/code-review-reviewer.md", "the subagent's frontmatter: its description, tools, model, and hooks"),
        ("skills/review-insights/SKILL.md", "Synthesize, on how the synthesis subagent is started"),
        (".claude/settings.json", "the attribution it declares"),
        ("tools/skill_evals.py", "how a scenario's runs are started, repeated, and judged by script"),
        ("docs/skill-evaluations.md", "Skill evaluations: the scenarios, the runs, and what is recorded"),
        (".claude/skills/evaluate-skill/SKILL.md", "when a run is owed and how it is cited"),
        ("skills/ejryan89-code-review-core/scripts/review_specialists.py", "the reviewer prompt it writes"),
        ("docs/runtime-prompts/", "each prompt a skill's script writes for a subagent"),
        ("docs/adding-a-skill.md", "Description and Granting tools"),
        ("deployer/render.py", "`MAX_DESCRIPTION`, the description limit"),
        (".claude-plugin/marketplace.json", "each plugin's entry and the archives it pins"),
        ("tools/plugin_build.py", "how a plugin's manifest, skills, agents, and hooks file are assembled"),
        ("docs/design.md", "the reviewer guard's row of the Trust model and the Decisions row on the plugin route"),
    ),
    "codex": (("docs/codex-support.md", "the whole document"), *SHARED_RUNTIME_FACTS, *ADAPTED_RUNTIME_FACTS),
    "copilot-cli": (("docs/copilot-support.md", "the whole document"), *SHARED_RUNTIME_FACTS, *ADAPTED_RUNTIME_FACTS),
}
PYTHON_FACTS = (
    ("pyproject.toml", "the Python version and the ruff, mypy, and pytest settings"),
    ("requirements/requirements-dev.txt", "the development dependencies and how they are pinned"),
    ("skills/ejryan89-skill-core/scripts/python_floor.py", "the Python floor, `MINIMUM_PYTHON`, and its reason"),
    (".github/CONTRIBUTING.md", "Python checks"),
    ("docs/dependency-updates.md", "how the pins are kept current"),
    ("conftest.py", "how the suites isolate git and their homes"),
)
# What a reader answers for each page of a guidance brief.
GUIDANCE_QUESTIONS = (
    "What does the page say now about what it governs? Fetch the live page and quote it; never answer from memory.",
    "What do the files of this repository listed above state about the same thing? Quote each statement with its line.",
    "Do they agree? A disagreement is a finding that names the file and line to change.",
    "Does each provenance entry that cites the page still hold? A passage the page no longer supports is a finding "
    "that names the check to change.",
    "Does the page give guidance this repository could follow and does not, for what the page governs?",
    "Has the page moved or gone? Give the address it moved to, which the guidance record takes when the audit is "
    "recorded.",
)
GUIDANCE_KINDS = (
    ("stale-fact", "a fact a file of this repository states about the runtime that the page no longer supports"),
    ("stale-check", "a provenance passage the page no longer supports, naming the check it governs"),
    ("unused-guidance", "guidance the page gives that this repository could follow and does not"),
    ("moved-page", "a page that redirects or is gone, with the address it moved to"),
)


class AuditError(Exception):
    """An expected failure: printed as FAILED with its reason, after the lines it gives, which name what it is about."""

    def __init__(self, reason: str, lines: Sequence[str] = ()) -> None:
        super().__init__(reason)
        self.lines = tuple(lines)


@dataclass(frozen=True)
class Change:
    status: str
    path: str


@dataclass(frozen=True)
class Entry:
    """One rotation audit. `unread` holds the files of any area it left unread, and `questions` the names of those it
    asked; each is None for an audit recorded before the record held it, which says nothing of it."""

    date: str
    tag: str
    area: str
    unread: tuple[str, ...] | None = None
    questions: tuple[str, ...] | None = None


@dataclass(frozen=True)
class Asked:
    """One sweep that asked an area the questions alone, by name, which is no whole read of it."""

    date: str
    tag: str
    area: str
    questions: tuple[str, ...]


@dataclass(frozen=True)
class Record:
    """The rotation record: the audits that read an area whole, and the sweeps that asked one newer questions."""

    audits: list[Entry]
    asked: list[Asked]


def area_of(path: str) -> Area:
    """The area that owns a repository path, written with forward slashes."""
    for area in CLASSIFY_ORDER:
        if not area.paths or any(
            path == owned or (owned.endswith("/") and path.startswith(owned)) for owned in area.paths
        ):
            return area
    raise AssertionError("the infrastructure area owns every path")


# --- git ------------------------------------------------------------------------------------------


def git_failure(repository: Path, command: str, exc: GitError) -> AuditError:
    if exc.kind == "not_repository":
        return AuditError(f"{repository.as_posix()} is not a Git repository")
    # git may quote what it was given, such as a whole construct line, so its reason is cut to a bounded line.
    return AuditError(f"{command}: {reason_line(str(exc))}")


def git_output(git: GitClient, repository: Path, arguments: Sequence[str]) -> str:
    try:
        return git.output(arguments, directory=repository)
    except GitError as exc:
        raise git_failure(repository, command_name(arguments), exc) from exc


def commit_of(git: GitClient, repository: Path, ref: str) -> str:
    """The commit a ref names, or AuditError naming why there is none: the ref names no commit only when
    `rev-parse --verify --quiet` exits 1 and says nothing, which is how it reports one; any other failure is git's."""
    if ref.startswith("-"):
        raise AuditError(f"{ref} is not a ref")
    try:
        commit = git.commit_of(ref, directory=repository)
    except GitError as exc:
        raise git_failure(repository, "git rev-parse", exc) from exc
    if commit is None:
        raise AuditError(f"{ref} names no commit in {repository.as_posix()}")
    return commit


def released_tag(git: GitClient, repository: Path, head: str) -> str | None:
    """The last release `head` holds, as ejryan89-skill-core's release_tags defines it, or None only when no release tag
    reaches it: a nearer tag of another name, such as a pre-release, is not the last release."""
    try:
        return last_release(git, repository, head)
    except GitError as exc:
        raise git_failure(repository, "git for-each-ref", exc) from exc


def checkout_top(git: GitClient, repository: Path) -> tuple[Path, bool]:
    """The top of the checkout, and whether it is the main checkout: the one whose `.git` is the common directory
    every worktree of the repository shares, rather than a linked worktree."""
    output = output_lines(
        git_output(git, repository, ["rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir"])
    )
    if len(output) != 2:
        raise AuditError(f"git rev-parse printed {len(output)} lines where it prints the top and the common directory")
    top, common = Path(output[0]), Path(output[1])
    return top, path_key(common, resolve=True) == path_key(top / ".git", resolve=True)


@contextlib.contextmanager
def record_lock(git: GitClient, top: Path) -> Iterator[None]:
    """Hold the one lock of the records the checkout at `top` tracks for the block, which reads a record and replaces
    it, or raise AuditError at once while another run holds it, so no run replaces a record another is changing."""
    path = Path(output_line(git_output(git, top, ["rev-parse", "--absolute-git-dir"]))) / RECORD_LOCK
    try:
        descriptor = file_lock.take(path)
    except file_lock.FileLockError as exc:
        step = file_lock.refusal_step(exc, "a record", "the checkout")
        raise AuditError(f"cannot lock {path.as_posix()}: {exc.strerror or exc}; {step}") from exc
    except OSError as exc:
        raise AuditError(f"cannot lock {path.as_posix()}: {exc.strerror or exc}") from exc
    if descriptor is None:
        raise AuditError(f"another run is writing a record of {top.as_posix()}; run this again once it has ended")
    try:
        yield
    finally:
        file_lock.release(descriptor, path)


@contextlib.contextmanager
def recording(git: GitClient, repository: Path, command: str, record: str | None) -> Iterator[None]:
    """Hold record_lock while `command` runs with --record, once the checkout is found to be no main checkout, whose
    record is never written; without --record, hold nothing."""
    if record is None:
        yield
        return
    top, main_checkout = checkout_top(git, repository)
    if main_checkout:
        raise AuditError(
            f"{top.as_posix()} is the main checkout; record {RECORDED[command]} from a worktree, such as one "
            "`python tools/worktrees.py new chore <name>` creates, and merge it through a pull request"
        )
    with record_lock(git, top):
        yield


def nul_fields(listing: str, command: str, width: int = 2) -> list[str]:
    """The fields of a git listing whose every field ends with NUL, or an AuditError naming the listing when its last
    field has no NUL after it or its fields make no whole number of entries of `width` fields each."""
    fields = listing.split("\0")
    if fields.pop() or len(fields) % width:
        raise AuditError(f"{command} printed a listing this cannot read: {reason_line(listing)}")
    return fields


def changes(git: GitClient, repository: Path, base: str, head: str) -> list[Change]:
    """Each file the diff from base to head adds (A), modifies (M), deletes (D), or changes the type of (T), or an
    AuditError for a listing of another shape, a status the diff never prints without renames among it."""
    listing = git_output(git, repository, ["diff", "--name-status", "--no-renames", "-z", base, head])
    fields = nul_fields(listing, "git diff")
    if any(status not in CHANGE_STATUSES for status in fields[::2]):
        raise AuditError(f"git diff printed a listing this cannot read: {reason_line(listing)}")
    return [Change(status, path) for status, path in zip(fields[::2], fields[1::2], strict=True)]


def tracked_files(git: GitClient, repository: Path, head: str) -> list[str]:
    return [
        path for path in git_output(git, repository, ["ls-tree", "-r", "-z", "--name-only", head]).split("\0") if path
    ]


def file_sizes(git: GitClient, repository: Path, commit: str) -> dict[str, int]:
    """Each path of a commit's tree with its size in bytes, in the tree's order; a submodule, which holds no file here,
    has none. AuditError names a listing of another shape."""
    listing = git_output(git, repository, ["ls-tree", "-r", "-z", "--long", commit])
    refused = AuditError(f"git ls-tree printed a listing this cannot read: {reason_line(listing)}")
    sizes = {}
    for record in nul_fields(listing, "git ls-tree", 1):
        described, tab, path = record.partition("\t")
        fields = described.split()
        if not tab or len(fields) != 4:
            raise refused
        sizes[path] = 0 if fields[1] == "commit" else whole_number.read(fields[3], refused)
    return sizes


def line_counts(git: GitClient, repository: Path, commit: str) -> dict[str, int]:
    """Each path of a commit's tree that holds a line of text, with how many: what ends with a newline, and what follows
    the last one. An empty file and one git reads as binary hold none and are left out."""
    # -I passes a binary file over, and the empty pattern is on every line; the two last options keep a setting from
    # colouring the listing or reading a submodule.
    arguments = ["grep", "-z", "-c", "-I", "-F", "--no-color", "--no-recurse-submodules", "-e", "", commit, "--"]
    try:
        listing = git.quiet_output(arguments, directory=repository)
    except GitError as exc:
        raise git_failure(repository, "git grep", exc) from exc
    if listing is None:
        return {}
    refused = AuditError(f"git grep printed a listing this cannot read: {reason_line(listing)}")
    # Each record is a path, a NUL, a count, and a newline, and a path may hold a newline of its own, so what follows a
    # NUL is a count up to the first newline, and then the next record's path.
    prefix = f"{commit}:"
    path, *rest = listing.split("\0")
    counts = {}
    for field in rest:
        count, newline, following = field.partition("\n")
        if not newline or not path.startswith(prefix):
            raise refused
        counts[path[len(prefix) :]] = whole_number.read(count, refused)
        path = following
    if path:
        raise refused
    return counts


# --- GitHub ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Issue:
    number: int
    title: str


def gh_json(github: GitHubClient, arguments: Sequence[str]) -> Any:
    try:
        return github.json(arguments)
    except GitHubError as exc:
        raise AuditError(f"gh {arguments[0]} {arguments[1]}: {exc}") from exc


def gh_listing(github: GitHubClient, arguments: Sequence[str], limit: int) -> Listing:
    """At most `limit` items of a gh listing, and whether GitHub held more; see `GitHubClient.capped_list`."""
    try:
        return github.capped_list(arguments, limit)
    except GitHubError as exc:
        raise AuditError(f"gh {arguments[0]} {arguments[1]}: {exc}") from exc


def issues_of(payload: Any, what: str) -> list[Issue]:
    """The issues a `gh issue list --json number,title` printed, or AuditError when it printed something else."""
    if not isinstance(payload, list) or not all(
        isinstance(item, dict) and type(item.get("number")) is int and isinstance(item.get("title"), str)
        for item in payload
    ):
        raise AuditError(f"gh issue list printed {what} that is not a list of issues with a number and a title")
    return [Issue(item["number"], item["title"]) for item in payload]


def version_of(name: str | None) -> tuple[int, int, int] | None:
    """The version a milestone or tag name gives, or None when it names none, a part past the digit limit
    included."""
    version = versions.read((name or "").removeprefix("v"), least=3, most=3)
    return None if version is None else (version[0], version[1], version[2])


def open_milestones_after(github: GitHubClient, released: str | None) -> list[str]:
    """The titles of the open milestones named for a version above the released tag's, lowest first; every one named
    for a version when no released tag is a version."""
    # Every page, each a list of milestones: one page alone would leave out a milestone past it.
    pages = gh_json(github, ["api", "repos/{owner}/{repo}/milestones?state=open&per_page=100", "--paginate", "--slurp"])
    if not isinstance(pages, list) or not all(isinstance(page, list) for page in pages):
        raise AuditError("gh api printed milestones that are not a list of objects with a title")
    payload = [item for page in pages for item in page]
    if not all(isinstance(item, dict) and isinstance(item.get("title"), str) for item in payload):
        raise AuditError("gh api printed milestones that are not a list of objects with a title")
    floor = version_of(released)
    named = []
    for item in payload:
        version = version_of(item["title"])
        if version is not None and (floor is None or version > floor):
            named.append((version, item["title"]))
    return [title for _, title in sorted(named)]


def carried_issues(github: GitHubClient, milestone: str) -> list[Issue]:
    """The next milestone's open issues, or AuditError when it holds more than CARRIED_LIMIT, which every brief could
    not then name."""
    arguments = ["issue", "list", "--state", "open", f"--milestone={milestone}", "--json", "number,title"]
    listing = gh_listing(github, arguments, CARRIED_LIMIT)
    found = issues_of(listing.items, f"the open issues of {milestone}")
    if listing.cut:
        raise AuditError(f"{milestone} holds more than {CARRIED_LIMIT} open issues, more than a brief names")
    return found


def json_text(text: str) -> str:
    """Text from GitHub on one line of output, flattened and written as a JSON string."""
    return json_writer.dumps(flat_text(text), ensure_ascii=False)


def milestone_lines(release_milestone: str | None, next_milestone: str | None) -> list[str]:
    """Where each severity is filed: a defect into the release's milestone, and drift and polish into the next."""
    lines = []
    for severity in SEVERITIES:
        title = release_milestone if severity == "defect" else next_milestone
        lines.append(f"MILESTONE {severity} {json_text(title) if title is not None else 'none'}")
    return lines


# --- the rotation record --------------------------------------------------------------------------


def read_record(path: Path) -> Record:
    """The record, each list in the order the file gives it, or AuditError naming what is wrong with it."""
    name = path.as_posix()
    try:
        document = json_reader.read_file(path)
    except FileNotFoundError as exc:
        raise AuditError(f"no rotation record at {name}") from exc
    # ValueError covers the decode errors, a repeated key, nesting too deep, and an over-long integer.
    except (OSError, ValueError) as exc:
        raise AuditError(f"cannot read the rotation record {name}: {exc}") from exc
    # A write gives back these two lists alone, so a third would be lost.
    if (
        not isinstance(document, dict)
        or document.keys() - {"asked"} != {"audits"}
        or not all(isinstance(held, list) for held in document.values())
    ):
        raise AuditError(f"{name} must be an object of audits and, optionally, asked, each a list")
    entries = [record_entry(f"{name} audit {number}", item) for number, item in enumerate(document["audits"], start=1)]
    tags = [entry.tag for entry in entries]
    repeated = sorted({tag for tag in tags if tags.count(tag) > 1})
    if repeated:
        raise AuditError(f"{name} records {', '.join(repeated)} more than once")
    sweeps = [
        sweep_entry(f"{name} sweep {number}", item) for number, item in enumerate(document.get("asked", []), start=1)
    ]
    return Record(entries, sweeps)


def record_entry(name: str, item: object) -> Entry:
    if not isinstance(item, dict) or set(item) - {"unread", "questions"} != {"date", "tag", "area"}:
        raise AuditError(
            f"{name} must have exactly a date, a tag, and an area, and may have its unread files and its questions"
        )
    unread = item.get("unread", [])
    if not is_name_list(unread):
        raise AuditError(f"{name} has unread files that are not a list of paths, each once")
    return Entry(
        *read_of(name, item),
        tuple(unread) if "unread" in item else None,
        question_names(name, item["questions"]) if "questions" in item else None,
    )


def sweep_entry(name: str, item: object) -> Asked:
    if not isinstance(item, dict) or set(item) != {"date", "tag", "area", "questions"}:
        raise AuditError(f"{name} must have exactly a date, a tag, an area, and questions")
    questions = question_names(name, item["questions"])
    if not questions:
        raise AuditError(f"{name} asks no question")
    return Asked(*read_of(name, item), questions)


def read_of(name: str, item: Mapping[str, object]) -> tuple[str, str, str]:
    """The date, release tag, and area an audit or a sweep gives."""
    when, tag, area = item["date"], item["tag"], item["area"]
    if not isinstance(when, str) or calendar_date.parse(when) is None:
        raise AuditError(f"{name} has a date that is not YYYY-MM-DD")
    if not isinstance(tag, str) or not is_release_tag(tag):
        raise AuditError(f"{name} has a tag that is not a release tag vX.Y.Z")
    if not isinstance(area, str) or area not in AREA_NAMES:
        raise AuditError(f"{name} names area {area!r}, not one of {', '.join(AREA_NAMES)}")
    return when, tag, area


def question_names(name: str, questions: object) -> tuple[str, ...]:
    """The questions an entry names, each of which the script may have renamed or dropped since."""
    if not is_name_list(questions):
        raise AuditError(f"{name} has questions that are not a list of names, each once")
    return tuple(questions)


def is_name_list(value: object) -> TypeGuard[list[str]]:
    """Whether a value read from JSON is a list of paths or other names, each there once."""
    return (
        isinstance(value, list)
        and all(isinstance(name, str) and name for name in value)
        and len(set(value)) == len(value)
    )


def release_key(tag: str) -> tuple[int, ...]:
    """A recorded tag's place among releases, as ejryan89-skill-core's release_tags orders them, so a read's recency
    never depends on where a record lists it. Both readers refuse any other tag, so AuditError means one got past."""
    order = release_order(tag)
    if order is None:
        raise AuditError(f"{tag} is not a release tag vX.Y.Z")
    return order


def last_reads(entries: list[Entry]) -> dict[str, Entry]:
    """Each area's most recent whole read: the one of the latest release, wherever the record lists it."""
    reads: dict[str, Entry] = {}
    for entry in entries:
        if entry.area not in reads or release_key(entry.tag) > release_key(reads[entry.area].tag):
            reads[entry.area] = entry
    return reads


def left_unread(entries: list[Entry]) -> tuple[str, ...]:
    """Every file still unread after the audit of the latest release whose entry says, which carries what the ones
    before it left."""
    unread = {entry.tag: entry.unread for entry in entries if entry.unread is not None}
    return unread[max(unread, key=release_key)] if unread else ()


def next_area(entries: list[Entry]) -> Area:
    """The area read whole least recently: never read first, then the oldest release, ties in the rotation order."""
    reads = last_reads(entries)
    unread: tuple[int, ...] = ()
    return min(
        AREAS,
        key=lambda area: (release_key(reads[area.name].tag) if area.name in reads else unread, AREAS.index(area)),
    )


def unasked(record: Record, area: Area) -> list[str]:
    """The questions briefs ask now that neither the area's last whole read nor any sweep of it asked, by name. A read
    that names none of its questions is taken to have asked none."""
    last = last_reads(record.audits).get(area.name)
    asked = set(last.questions or ()) if last is not None else set()
    asked.update(name for sweep in record.asked if sweep.area == area.name for name in sweep.questions)
    return [name for name, _ in AUDIT_QUESTIONS if name not in asked]


def write_record(top: Path, record: Record) -> None:
    """Replace the rotation record under the checkout's top folder with `record` through a copy written beside it, so
    a write that fails leaves the record as it was and removes the copy. Raises OSError, naming the copy too when it
    cannot be removed."""
    document = {"audits": [entry_document(entry) for entry in record.audits]}
    if record.asked:
        document["asked"] = [entry_document(sweep) for sweep in record.asked]
    write_json(top, RECORD_PATH, document)


def entry_document(entry: Entry | Asked) -> dict[str, object]:
    """An audit or a sweep as the record holds it: an audit keeps saying nothing of what it does not say."""
    return {field: value for field, value in asdict(entry).items() if value is not None}


def write_json(top: Path, relative: str, document: object) -> None:
    """Replace the record at `relative` under the checkout's top folder with `document` through a copy written beside
    it, as write_record describes, with atomic_file.replace_tracked: in the place of a link at the record, and never
    through a link at a folder on the way, which raises OSError before anything is written. A document the JSON
    writer refuses is an OSError too, raised before a copy exists, so its caller says the record is unchanged."""
    try:
        atomic_file.replace_tracked(
            top, Path(relative), json_writer.dumps(document, indent=2, ensure_ascii=False) + "\n"
        )
    except json_writer.JsonWriteRefused as exc:
        raise OSError(str(exc)) from exc
    except UnfinishedCopyError as exc:
        raise OSError(f"{exc.failure}; the unfinished copy {exc.copy.as_posix()} remains: {exc.removal}") from exc


# --- the guidance record --------------------------------------------------------------------------


# The names the runtime catalogue holds the runtimes and their titles under, and the methods of a tuple or a dict that
# read it without changing it, the only attributes the catalogue may take of either.
CATALOGUE_NAMES = ("RUNTIMES", "RUNTIME_TITLES")
READING_METHODS = frozenset({"copy", "count", "get", "index", "items", "keys", "values"})


def _binds(node: ast.AST, name: str) -> bool:
    """Whether a node binds or rebinds `name` in a form Python spells outside a Name node: a parameter, an import, a
    definition, an exception or match capture, a match mapping's rest, a type parameter, a global or nonlocal
    declaration, or a keyword, as `globals().update(RUNTIMES=...)` writes one."""
    if isinstance(node, ast.alias):
        return (node.asname or node.name.partition(".")[0]) == name
    if isinstance(node, (ast.Global, ast.Nonlocal)):
        return name in node.names
    if isinstance(node, ast.arg):
        return node.arg == name
    if isinstance(node, ast.keyword):
        return node.arg == name
    if isinstance(node, ast.MatchMapping):
        return node.rest == name
    return getattr(node, "name", None) == name


def _changes(node: ast.AST, name: str, exported: set[int]) -> bool:
    """Whether a node may give `name` another value than its one assignment: a binding, a store or a delete of the
    name, of an attribute named for it, or of an item or attribute of its value, a method of its value that is not one
    that reads it, or the name as a string, which `globals()` and `setattr` take, outside `__all__`."""
    if isinstance(node, ast.Name):
        return node.id == name and not isinstance(node.ctx, ast.Load)
    if isinstance(node, (ast.Attribute, ast.Subscript)) and not isinstance(node.ctx, ast.Load):
        return (isinstance(node, ast.Attribute) and node.attr == name) or (
            isinstance(node.value, ast.Name) and node.value.id == name
        )
    if isinstance(node, ast.Attribute):
        return isinstance(node.value, ast.Name) and node.value.id == name and node.attr not in READING_METHODS
    if isinstance(node, ast.Constant):
        return node.value == name and id(node) not in exported
    return _binds(node, name)


def _exported(tree: ast.Module) -> set[int]:
    """The string constants a module's `__all__` lists, which name a value without changing it."""
    return {
        id(node)
        for statement in tree.body
        if (assignment := sole_assignment(statement)) is not None and assignment[0].id == "__all__"
        for node in ast.walk(assignment[1])
        if isinstance(node, ast.Constant)
    }


def _hands_on(tree: ast.Module, name: str) -> list[int]:
    """The line of each read of `name` that may hand its value to code that changes it: any read but an item's, a
    reading method's, a membership test's, or an iteration's, since a dict handed to a call or bound to another name
    can be changed there."""
    kept: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Subscript, ast.Attribute)):
            kept.add(id(node.value))
        elif isinstance(node, ast.Compare) and all(isinstance(op, (ast.In, ast.NotIn)) for op in node.ops):
            kept.update(id(part) for part in node.comparators)
        elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
            kept.add(id(node.iter))
    return [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Load) and id(node) not in kept
    ]


def catalogue_value(tree: ast.Module, name: str, path: str) -> object:
    """The value of the catalogue's one module-level literal assignment to `name`, read without running the module;
    AuditError when the module assigns it other than once there, when anything else may change it, a rebinding or
    a store anywhere, a mutating method, or, for a value that can be changed in place, a read that hands it on, so
    the value read is the one the deployer runs with, or when the value is not a literal. A change through a string
    the module builds, or from another module, is not seen."""
    assignments = [
        assignment
        for node in tree.body
        if (assignment := sole_assignment(node)) is not None and assignment[0].id == name
    ]
    if len(assignments) != 1:
        raise AuditError(f"{path} must assign {name} once at module level")
    [(target, value)] = assignments
    exported = _exported(tree)
    lines = {
        getattr(node, "lineno", 0) for node in ast.walk(tree) if node is not target and _changes(node, name, exported)
    }
    try:
        literal = python_reader.literal(value)
    except python_reader.CONTENT_ERRORS as exc:
        raise AuditError(f"{path} must assign {name} a literal") from exc
    if isinstance(literal, (dict, list, set)):
        lines.update(_hands_on(tree, name))
    if lines:
        raise AuditError(
            f"{path} must change {name} nowhere but its one literal assignment, but may change it on line "
            f"{', '.join(str(line) for line in sorted(lines))}"
        )
    return literal


def supported_runtimes(top: Path) -> dict[str, str]:
    """The runtimes the deployer supports, with their titles, read as the literal RUNTIMES and RUNTIME_TITLES of its
    catalogue in the checkout, each assigned once and changed nowhere else, as catalogue_value reads them; any other
    assignment is passed over."""
    path = top / RUNTIME_CATALOGUE
    try:
        tree = python_reader.parse(file_presence.read_regular_text(path))
    except (OSError, UnicodeDecodeError, python_reader.PythonRefused) as exc:
        raise AuditError(f"cannot read the runtime catalogue {path.as_posix()}: {exc}") from exc
    runtimes, titles = (catalogue_value(tree, name, path.as_posix()) for name in CATALOGUE_NAMES)
    if (
        not isinstance(runtimes, tuple)
        or not runtimes
        or not isinstance(titles, dict)
        or not all(isinstance(runtime, str) and isinstance(titles.get(runtime), str) for runtime in runtimes)
    ):
        raise AuditError(f"{path.as_posix()} holds no literal RUNTIMES and RUNTIME_TITLES that title each runtime")
    return {runtime: titles[runtime] for runtime in runtimes}


def read_guidance_record(path: Path, subjects: Sequence[str]) -> GuidanceRecord:
    """The guidance record's pages and changelogs, each about one of `subjects`, as ejryan89-skill-core's
    guidance_record reads them, or AuditError naming what is wrong with it."""
    try:
        return guidance_record.read(path, subjects)
    except GuidanceRecordError as exc:
        raise AuditError(str(exc)) from exc


def write_guidance(top: Path, record: GuidanceRecord) -> None:
    write_json(top, GUIDANCE_PATH, guidance_record.document(record))


def unread_runtimes(pages: Sequence[Page], runtimes: Sequence[str]) -> list[str]:
    """The supported runtimes the record names no page for."""
    return [runtime for runtime in runtimes if not any(page.subject == runtime for page in pages)]


def oldest_read(pages: Sequence[Page]) -> str:
    """The least recent last read among pages, each page's last read its latest release and the least recent the
    earliest release among them, whatever order the record lists them in, or never when a page has none."""
    if not pages or any(not page.read for page in pages):
        return "never"
    return min((max(page.read, key=release_key) for page in pages), key=release_key)


# --- coverage -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Plan:
    """What a rotation run briefed: the commit, the area, each brief's files in the order it numbers them, the questions
    they ask, and whether they ask for the files to be read whole or, in a question sweep, for the questions alone."""

    head: str
    area: str
    briefs: dict[str, list[str]]
    questions: tuple[str, ...]
    whole: bool


def briefs_directory(directory: Path) -> Path:
    """The resolved path of a briefs directory this script made: a BRIEFS_PREFIX directory directly in the temporary
    directory, reached through no link, holding the BRIEFS_MARKER that names it. Anything else is an AuditError."""
    temporary = resolved_path(tempfile.gettempdir())
    # A folder a stat cannot examine is named so, never as one this script did not make. A plain directory, no link
    # or junction, resolves to a directory.
    try:
        file_presence.is_occupied(directory)
    except OSError as exc:
        raise AuditError(f"{directory.as_posix()} cannot be examined: {exc.strerror or exc}") from exc
    resolved = resolved_path(directory)
    if not is_plain_directory(directory) or resolved.parent != temporary or not resolved.name.startswith(BRIEFS_PREFIX):
        raise AuditError(f"{directory.as_posix()} is not a briefs directory this script made in {temporary.as_posix()}")
    if not names_directory(resolved / BRIEFS_MARKER, resolved):
        raise AuditError(f"{resolved.as_posix()} holds no {BRIEFS_MARKER} naming it, so this script did not make it")
    return resolved


def read_plan(marker: Path) -> Plan:
    """The plan a briefs directory's marker holds, or AuditError when it holds none or one this cannot read."""
    try:
        record = json_reader.read_file(marker)
    except (OSError, ValueError) as exc:
        raise AuditError(f"cannot read {marker.as_posix()}: {exc}") from exc
    if not isinstance(record, dict) or not record.keys() & {"head", "area", "briefs"}:
        raise AuditError(f"{marker.parent.as_posix()} holds no rotation audit's briefs, which alone are covered")
    head, area, briefs = record.get("head"), record.get("area"), record.get("briefs")
    questions, whole = record.get("questions"), record.get("whole")
    if (
        not isinstance(head, str)
        or not OBJECT_NAME.fullmatch(head)
        or area not in AREA_NAMES
        or not isinstance(briefs, dict)
        or not briefs
        or not all(files and is_name_list(files) for files in briefs.values())
        or not questions
        or not is_name_list(questions)
        or not isinstance(whole, bool)
    ):
        raise AuditError(f"{marker.as_posix()} does not describe a rotation audit's briefs")
    return Plan(head, area, briefs, tuple(questions), whole)


def read_items(items: Sequence[str], brief: str, count: int) -> dict[str, int | str]:
    """What each item says was read of the file it numbers, by that number: a last line, or one of UNREAD_WORDS."""
    read: dict[str, int | str] = {}
    for item in items:
        number, _, value = item.partition("=")
        file, last = whole_number.parse(number), whole_number.parse(value)
        if file is None or (last is None and value not in UNREAD_WORDS):
            forms = ", ".join(("<number>=<last line>", *(f"<number>={word}" for word in UNREAD_WORDS[:-1])))
            raise AuditError(f"{item} is not {forms}, or <number>={UNREAD_WORDS[-1]}")
        if not 1 <= file <= count:
            raise AuditError(f"{item} names no file of {brief}, which holds {count}")
        if str(file) in read:
            raise AuditError(f"file {file} is given twice")
        read[str(file)] = value if last is None else last
    return read


def read_report(report: Path, plan: Plan) -> tuple[str, dict[int, int | str]]:
    """The brief a coverage report is for and what it says was read of each file, or AuditError naming the report."""
    refusal = f"{report.as_posix()} is not a coverage report of these briefs"
    try:
        record = json_reader.read_file(report)
    except (OSError, ValueError) as exc:
        raise AuditError(f"{refusal}: {exc}") from exc
    if not isinstance(record, dict) or set(record) != {"brief", "read"}:
        raise AuditError(refusal)
    brief, read = record["brief"], record["read"]
    if not isinstance(brief, str) or brief not in plan.briefs or not isinstance(read, dict):
        raise AuditError(refusal)
    found: dict[int, int | str] = {}
    for number, value in read.items():
        file = whole_number.parse(number)
        if file is None or not 1 <= file <= len(plan.briefs[brief]):
            raise AuditError(refusal)
        if value not in UNREAD_WORDS and not (type(value) is int and value >= 0):
            raise AuditError(refusal)
        found[file] = value
    return brief, found


def judged(value: int | str, lines: int) -> str | None:
    """Why a file of `lines` lines is not read whole by a report's value for it, or None when it is. A reader may
    number the empty line after the last newline, as Claude Code's Read does."""
    if isinstance(value, str):
        return value
    if value < lines:
        return "short"
    return None if value == lines or (lines and value == lines + 1) else "past-end"


def uncovered_files(git: GitClient, repository: Path, directory: Path, plan: Plan) -> dict[str, dict[int, str]]:
    """Each brief's files not read whole, by number, with why. A file is read whole once any report's last line is its
    own at the audited commit, so reports written at once, or in any order, say the same together."""
    lines = line_counts(git, repository, commit_of(git, repository, plan.head))
    reasons: dict[str, dict[int, set[str]]] = {brief: {} for brief in plan.briefs}
    covered: dict[str, set[int]] = {brief: set() for brief in plan.briefs}
    try:
        reports = file_presence.matching(directory, f"*{COVERAGE_SUFFIX}")
    except OSError as exc:
        raise AuditError(f"cannot list the coverage reports in {directory.as_posix()}: {exc.strerror or exc}") from exc
    for report in reports:
        brief, read = read_report(report, plan)
        for number, value in read.items():
            reason = judged(value, lines.get(plan.briefs[brief][number - 1], 0))
            if reason is None:
                covered[brief].add(number)
            else:
                reasons[brief].setdefault(number, set()).add(reason)
    return {
        brief: {
            number: min(reasons[brief].get(number, {"not-reported"}), key=UNCOVERED_REASONS.index)
            for number in range(1, len(files) + 1)
            if number not in covered[brief]
        }
        for brief, files in plan.briefs.items()
    }


def uncovered_lines(plan: Plan, brief: str, left: Mapping[int, str]) -> list[str]:
    files = plan.briefs[brief]
    return [f"UNCOVERED {brief} {number} {json_writer.dumps(files[number - 1])} {why}" for number, why in left.items()]


def coverage(git: GitClient, repository: Path, path: Path, items: Sequence[str]) -> list[str]:
    """Save what a reader read of a brief's files, when it gives any, and say what of the brief, or of each brief when
    `path` is the directory, is not read whole yet."""
    named = path.suffix == ".md"
    directory = briefs_directory(path.parent if named else path)
    plan = read_plan(directory / BRIEFS_MARKER)
    if not plan.whole:
        raise AuditError(f"{directory.as_posix()} holds a question sweep's briefs, whose files are not counted")
    briefs = [path.stem] if named else list(plan.briefs)
    if named and path.stem not in plan.briefs:
        raise AuditError(f"{directory.as_posix()} holds no brief named {path.stem}")
    if items and not named:
        raise AuditError("a report names one brief's files: give the brief's path, not its directory")
    if items:
        brief = path.stem
        read = read_items(items, brief, len(plan.briefs[brief]))
        # A name of its own, so a report written at the same moment is never replaced.
        report = directory / f"{brief}.{secrets.token_hex(8)}{COVERAGE_SUFFIX}"
        try:
            json_writer.write(report, {"brief": brief, "read": read})
        except (OSError, json_writer.JsonWriteRefused) as exc:
            raise AuditError(f"cannot write a coverage report in {directory.as_posix()}: {exc}") from exc
    left = uncovered_files(git, repository, directory, plan)
    lines = []
    for brief in briefs:
        count = len(plan.briefs[brief])
        lines += [f"COVERED {brief} {count - len(left[brief])} {count}", *uncovered_lines(plan, brief, left[brief])]
    return lines


def briefed_files(
    git: GitClient, repository: Path, directory: Path, plan: Plan, left: Collection[str] = ()
) -> set[str]:
    """The files a plan's briefs hold, or AuditError when they are not its area's at its commit, with those of `left`,
    the files an earlier audit left unread, that the commit still holds."""
    commit = commit_of(git, repository, plan.head)
    paths = file_sizes(git, repository, commit).keys()
    owed = {path for path in paths if area_of(path).name == plan.area} | (paths & set(left))
    briefed = {path for files in plan.briefs.values() for path in files}
    for stray, says in (
        (owed - briefed, "leave out {}, which the {} area holds at {}"),
        (briefed - owed, "name {}, which the {} area does not hold at {}"),
    ):
        if stray:
            what = says.format(json_writer.dumps(min(stray)), plan.area, short(commit))
            raise AuditError(f"{directory.as_posix()}: its briefs {what}; run rotation again and have its briefs read")
    return briefed


# --- briefs ---------------------------------------------------------------------------------------

# What a brief tells its reader about the paths and refs it names, each written by code_literal.
QUOTING_NOTE = (
    "Each path and ref in this brief is a JSON string in code formatting: unquote it before you use it, and quote it "
    "again for the shell."
)


def code_literal(value: str) -> str:
    """A path or ref a brief names, as a JSON string in a code span.

    The value comes from the repository, so every character that is not printable, the line breaks U+0085, U+2028,
    and U+2029 among them, and the backtick are written as JSON escapes: the value stays on its line, cannot open or
    close the code span or start a heading, and a JSON parser reads it back exactly.
    """
    quoted = json_writer.dumps(value, ensure_ascii=False)
    return "`" + "".join(char if char.isprintable() and char != "`" else json_escape(char) for char in quoted) + "`"


def json_escape(char: str) -> str:
    """`char` as JSON's `\\uXXXX` escape, a surrogate pair for a character beyond the Basic Multilingual Plane."""
    units = char.encode("utf-16-be", "surrogatepass")
    return "".join(f"\\u{units[index] << 8 | units[index + 1]:04x}" for index in range(0, len(units), 2))


def common_sections(
    area: Area,
    sections: Sequence[tuple[str, str]] = REPORT_SECTIONS,
    questions: Sequence[tuple[str, str]] = AUDIT_QUESTIONS,
) -> list[str]:
    lines = ["", "## Read beside them", "", *(f"- {code_literal(path)}" for path in area.consult)]
    lines += ["", "## Kinds of drift", ""]
    lines += [f"- **{kind}**: {what}." for kind, what in DRIFT_KINDS]
    lines += ["", "## Questions to ask of every file", ""]
    lines += [f"- **{name}**: {what}." for name, what in questions]
    lines += [
        "",
        "## Before you report a finding",
        "",
        "Confirm it against both sides: open the line that makes the statement and the line that breaks it, and quote "
        "both. Run the code or its test when reading cannot settle it. A suspicion you cannot confirm goes under "
        "Unconfirmed, never under Findings.",
        "",
        "## After each confirmed finding",
        "",
        "Do not stop at the first instance: read on for the next one in the rest of the same function, in the command "
        "it is paired with, and in every other reader and writer of the same record. Report each as a finding of its "
        "own, and say in the first one's evidence which of these you read.",
        "",
        "## Report",
        "",
        "Report these sections in this order:",
        "",
        *(f"- **{section.capitalize()}**: {what}." for section, what in sections),
        "",
        "Give each finding these fields:",
        "",
        *(f"- **{field}**: {what}." for field, what in AUDIT_FINDING_FIELDS),
    ]
    return lines


@dataclass(frozen=True)
class Part:
    """Which of an area's `of` briefs one is, and the bytes of its one file when that file alone is over the limit."""

    number: int = 1
    of: int = 1
    oversized: int | None = None


WHOLE_AREA = Part()


def part_note(part: Part) -> list[str]:
    """What a reader of one part of a split area, or of a file over the limit, is told; nothing for an area one reader
    reads."""
    lines = []
    if part.of > 1:
        lines += [
            "",
            f"This brief is part {part.number} of {part.of} of the area, split by directory: other readers read the "
            "other parts, so read the files listed here.",
        ]
    if part.oversized is not None:
        lines += [
            "",
            f"Its one file is larger than one reader is given, {part.oversized} bytes: read it in consecutive parts, "
            "to its last line, and note what you find in each before you read the next.",
        ]
    return lines


def release_brief(
    area: Area, files: list[Change], base: str, base_commit: str, head: str, part: Part = WHOLE_AREA
) -> str:
    lines = [
        f"# Release audit: {area.title}",
        "",
        "Audit one area of this repository read-only: do not edit, commit, deploy, or open issues. Report what you "
        "find.",
        "",
        f"The release under audit is every commit from {code_literal(base)} ({base_commit}) to {head}. The files below "
        "are this area's changes in it. Read each one whole with its diff "
        f"(`git diff {base_commit} {head} -- <file>`), beside the contracts, documents, tests, and upgrade notes that "
        "describe it; "
        f"`git log --oneline {base_commit}..{head} -- <file>` names the pull requests that changed it. A deleted file "
        "(D) is read through its diff and whatever still refers to it.",
        *part_note(part),
        "",
        "Ask whether the release keeps what it says: each change does what its issue and its upgrade note say, no "
        "contract or document contradicts the code it describes, every changed behavior has its test, and every grant "
        "a changed skill declares is used.",
        "",
        "## Changed files",
        "",
        QUOTING_NOTE,
        "",
        *(f"- {change.status} {code_literal(change.path)}" for change in files),
        *common_sections(area),
    ]
    return "\n".join(lines) + "\n"


def coverage_section() -> list[str]:
    """How a rotation brief's reader reports what it read, which the script holds against each file's length."""
    return [
        "",
        "## Coverage",
        "",
        "As you finish files, tell the script the last line you read of each, by the file's number under Files:",
        "",
        "```bash",
        "python -B .claude/skills/audit-repository/scripts/audit_repository.py coverage '<path of this brief>' "
        "1=412 2=88 3=skimmed 4=unread",
        "```",
        "",
        "This is the one thing you may write, and it writes only beside this brief. Give `skimmed` for a file you only "
        "searched or read in part, `unread` for one you did not open, and 0 for one marked `no lines` once you know "
        "what it holds. Run it as often as you like, each time with any of the files.",
        "",
        "It prints an UNCOVERED line for each file not yet read whole. `short` means the file goes on after the line "
        "you gave, most often because your tool cut the read: read on from there. `past-end` means it has no such "
        "line. Never give a line you did not reach, and read a line your tool cut short another way. If you cannot run "
        "the command, give the same list in your report's Coverage section.",
    ]


def rotation_brief(
    area: Area,
    files: list[str],
    head: str,
    carried: Sequence[Issue] = (),
    part: Part = WHOLE_AREA,
    *,
    empty: Collection[str] = (),
    left: bool = False,
) -> str:
    """The brief for one reader of an area read whole, or, with `left`, of the files of it the last audit left unread.
    `empty` holds the files with no line to read."""
    asked = (
        "This area is read whole: every file below as it is"
        if not left
        else "The area's last whole read is done, but the last rotation audit left these files unread: read every file "
        "below whole, as it is"
    )
    lines = [
        f"# Rotation audit: {area.title}",
        "",
        "Audit one area of this repository read-only: do not edit, commit, deploy, or open issues. Report what you "
        "find.",
        "",
        f"{asked} at {head}, not only what changed lately. Read each one "
        "beside the contracts, documents, and tests that describe it, and any carried issues named after this brief.",
        *part_note(part),
        "",
        "Ask whether the area keeps what it says: no contract or document contradicts the code it describes, every "
        "behavior a document promises has its test, and nothing is left that no caller reaches.",
        "",
        "## Files",
        "",
        QUOTING_NOTE,
        "",
        *(
            f"- {number}{' (no lines)' if path in empty else ''}: {code_literal(path)}"
            for number, path in enumerate(files, start=1)
        ),
        *coverage_section(),
        *common_sections(area, ROTATION_SECTIONS),
    ]
    if carried:
        lines += ["", "## Carried issues", "", *(f"- #{issue.number} {code_literal(issue.title)}" for issue in carried)]
    return "\n".join(lines) + "\n"


def sweep_brief(
    area: Area, files: list[str], head: str, questions: Sequence[tuple[str, str]], part: Part = WHOLE_AREA
) -> str:
    """The brief for one reader of a question sweep, which asks an area the questions its last whole read did not."""
    lines = [
        f"# Question sweep: {area.title}",
        "",
        "Audit one area of this repository read-only: do not edit, commit, deploy, or open issues. Report what you "
        "find.",
        "",
        f"The area's last whole read did not ask the questions below. Take them one at a time: search the files below "
        f"at {head} for every place the question applies to, and read there as much as answering it needs. Leave the "
        "rest unread.",
        # A search needs no file in consecutive parts to its last line.
        *part_note(replace(part, oversized=None)),
        "",
        "## Files",
        "",
        QUOTING_NOTE,
        "",
        *(f"- {code_literal(path)}" for path in files),
        *common_sections(area, SWEEP_SECTIONS, questions),
    ]
    return "\n".join(lines) + "\n"


def parent_of(path: str) -> str:
    return path.rpartition("/")[0]


def split_for_readers(sizes: Mapping[str, int]) -> list[list[str]]:
    """An area's files, each with its size in bytes, in parts of at most MAX_FILES_PER_READER files and
    MAX_BYTES_PER_READER bytes, but for a file over that many alone, which is a part by itself. Files of one directory
    stay in one part unless the directory alone is over a limit. One part when they fit."""
    if len(sizes) <= MAX_FILES_PER_READER and sum(sizes.values()) <= MAX_BYTES_PER_READER:
        return [list(sizes)]
    # Grouped by directory before packing, since a subdirectory's files can sort between its parent's.
    by_directory: dict[str, list[str]] = {}
    for path in sorted(sizes):
        by_directory.setdefault(parent_of(path), []).append(path)
    parts: list[list[str]] = []
    for _, files in sorted(by_directory.items()):
        for group in packed([[path] for path in files], sizes):
            pack(parts, group, sizes)
    return parts


def packed(groups: Sequence[list[str]], sizes: Mapping[str, int]) -> list[list[str]]:
    """The groups joined in order, each to the one before it while both limits hold."""
    joined: list[list[str]] = []
    for group in groups:
        if joined and fits_one_reader([*joined[-1], *group], sizes):
            joined[-1].extend(group)
        else:
            joined.append(list(group))
    return joined


def pack(parts: list[list[str]], group: list[str], sizes: Mapping[str, int]) -> None:
    """Add a group to the first part with room for it, or as a part of its own."""
    for part in parts:
        if fits_one_reader([*part, *group], sizes):
            part.extend(group)
            return
    parts.append(group)


def fits_one_reader(paths: Sequence[str], sizes: Mapping[str, int]) -> bool:
    return len(paths) <= MAX_FILES_PER_READER and sum(sizes[path] for path in paths) <= MAX_BYTES_PER_READER


def numbered_parts(name: str, sizes: Mapping[str, int]) -> list[tuple[str, Part, list[str]]]:
    """Each brief of the files a name, such as an area's, stands for: its own name, which part it is, and its files."""
    parts = split_for_readers(sizes)
    numbered = []
    for number, (brief, paths) in enumerate(zip(brief_names(name, len(parts)), parts, strict=True), start=1):
        size = sum(sizes[path] for path in paths)
        numbered.append((brief, Part(number, len(parts), size if size > MAX_BYTES_PER_READER else None), paths))
    return numbered


def brief_names(name: str, parts: int) -> list[str]:
    return [name] if parts == 1 else [f"{name}-{part}" for part in range(1, parts + 1)]


def write_briefs(briefs: list[tuple[str, str]], plan: Plan | None = None) -> list[str]:
    """Write each named brief to a new temporary directory and return the lines that name them. A rotation run's `plan`
    goes in the directory's marker, for what its readers report."""
    try:
        directory = Path(tempfile.mkdtemp(prefix=BRIEFS_PREFIX, dir=private_folder.temporary_directory()))
    except OSError as exc:
        raise AuditError(f"cannot create the briefs directory: {exc}") from exc
    marker = directory / BRIEFS_MARKER
    try:
        mark(resolved_path(directory), plan)
    except (OSError, json_writer.JsonWriteRefused) as exc:
        raise AuditError(f"cannot write the briefs marker {marker.as_posix()}: {exc}") from exc
    lines = [f'BRIEFS "{directory.as_posix()}"']
    for name, text in briefs:
        path = directory / f"{name}.md"
        try:
            path.write_text(text, encoding="utf-8", errors="replace", newline="\n")
        except OSError as exc:
            raise AuditError(f"cannot write the brief {path.as_posix()}: {exc}") from exc
        lines.append(f'BRIEF {name} "{path.as_posix()}"')
    return lines


def mark(directory: Path, plan: Plan | None = None) -> None:
    """Write the BRIEFS_MARKER that names `directory`, a resolved path, as one this script made, with the plan of the
    rotation run that made it."""
    described: dict[str, object] = {"directory": directory.as_posix()}
    if plan is not None:
        described |= asdict(plan)
    json_writer.write(directory / BRIEFS_MARKER, described)


def changelog_section(changelog: Changelog | None) -> list[str]:
    """What a guidance brief tells its reader about the subject's changelog, which the runtime-changelogs.yml workflow
    watches: nothing for a subject with none."""
    if changelog is None:
        return []
    return [
        "",
        "## Changelog",
        "",
        "Start from the latest run of the `runtime-changelogs.yml` workflow. Its step summary lists the entries of "
        f"{changelog.url} for each release after {changelog.read_through}, the release this changelog was last read "
        "through, that mention a flag, environment variable, path, or frontmatter key this repository's code uses; "
        "each such release it could not read, as UNREAD, for you to read in the changelog yourself; and each page of "
        "the record that moved or is gone. Answer questions 2 to 5 for each entry it lists, as for a page.",
        "",
        "When the audit is recorded, the maintainer moves this changelog's read_through to the latest release whose "
        "entries you read, so name that release under Coverage, with each listed entry you did not judge.",
    ]


def guidance_brief(
    title: str,
    pages: Sequence[Page],
    facts: Sequence[tuple[str, str]],
    head: str,
    changelog: Changelog | None = None,
) -> str:
    """The brief for one reader of a runtime's, or Python's, published guidance, each page with its latest read."""
    lines = [
        f"# Guidance audit: {title}",
        "",
        "Audit this repository read-only against the published guidance below: do not edit, commit, deploy, or open "
        "issues. Report what you find.",
        "",
        f"Read each page below live, as it is today, and never from memory, and cite its address in each finding. Then "
        f"read the files of this repository listed after the pages as they are at {head}, and answer the questions "
        f"for each page. A page that cannot be fetched goes under Coverage, never under Findings.",
        "",
        "## Pages",
        "",
        *(
            f"- {page.url}: {page.governs}. "
            f"Last read at {max(page.read, key=release_key) if page.read else 'no release yet'}."
            for page in pages
        ),
        *changelog_section(changelog),
        "",
        f"## What this repository states about {title}",
        "",
        QUOTING_NOTE,
        "",
        *(f"- {code_literal(path)}: {where}." for path, where in facts),
        "",
        "## Questions for each page",
        "",
        *(f"{number}. {question}" for number, question in enumerate(GUIDANCE_QUESTIONS, start=1)),
        "",
        "## Kinds of finding",
        "",
        *(f"- **{kind}**: {what}." for kind, what in GUIDANCE_KINDS),
        "",
        "## Report",
        "",
        "Report these sections in this order, where Coverage lists each page: read, or why it could not be:",
        "",
        *(f"- **{section.capitalize()}**: {what}." for section, what in REPORT_SECTIONS),
        "",
        "Give each finding these fields, its location being the page's address and the repository's path:line:",
        "",
        *(f"- **{field}**: {what}." for field, what in FINDING_FIELDS),
    ]
    return "\n".join(lines) + "\n"


def subject_facts(subject: str, tracked: set[str]) -> list[tuple[str, str]]:
    """The files of the checkout that state facts about a subject, each with where to look, as the checkout holds
    them: a file it tracks, or a folder holding one."""
    facts = PYTHON_FACTS if subject == PYTHON_SUBJECT else RUNTIME_FACTS.get(subject, ())
    return [
        (path, where)
        for path, where in facts
        if path in tracked or (path.endswith("/") and any(file.startswith(path) for file in tracked))
    ]


def guidance_lines(
    kinds: Sequence[tuple[str, str]] = DRIFT_KINDS,
    sections: Sequence[tuple[str, str]] = REPORT_SECTIONS,
    questions: Sequence[tuple[str, str]] = AUDIT_QUESTIONS,
    *,
    guidance_audit: bool = False,
) -> list[str]:
    """What the briefs ask for: a release or rotation brief's kinds of drift, questions, and fields, or with
    `guidance_audit` the guidance kinds and the shared fields, then the report's sections."""
    lines = [f"DRIFT {kind} {what}" for kind, what in kinds]
    if not guidance_audit:
        lines += [f"QUESTION {name} {what}" for name, what in questions]
    fields = FINDING_FIELDS if guidance_audit else AUDIT_FINDING_FIELDS
    lines += [f"TEMPLATE {field} {what}" for field, what in fields]
    return lines + [f"SECTION {section} {what}" for section, what in sections]


def short(commit: str) -> str:
    return commit[:7]


# --- the twin sweep -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Hit:
    path: str
    line: int
    text: str


@dataclass(frozen=True)
class Fix:
    commit: str
    title: str
    pull: int | None
    construct: tuple[str, ...]
    hits: tuple[Hit, ...]
    hits_cut: bool
    # Whether it removed any line outside its regression suites, which tells why an empty construct is empty.
    removed: bool
    # For a fix a merge train landed, the commit its diff starts from.
    base: str | None = None


@dataclass(frozen=True)
class Member:
    """One pull request a merge train landed, as the train's body lists it: `head` is an abbreviated commit."""

    repository: str
    pull: int
    head: str
    title: str


@dataclass(frozen=True)
class Merged:
    """One fix main holds: its commit and title, and, for one a merge train landed, whose commit is its pull request's
    reviewed head, the commit its diff starts from."""

    commit: str
    title: str
    base: str | None


def train_members(title: str, body: str) -> list[Member]:
    """The pull requests a merge train's message says it landed, in its list's order, or an AuditError saying what of
    the message this cannot read or where its title and its list disagree."""
    named = TRAIN_TITLE.fullmatch(title)
    if named is None:
        form = f"{TRAIN_OPENING}<n>: land #<a>, #<b> and #<c> (#<m>)"
        raise AuditError(f"its title is not {form}: {reason_line(title)}")
    section = markdown_section(body, TRAIN_LIST)
    if section is None:
        raise AuditError(f"its body has no {TRAIN_LIST} section")
    entries: list[str] = []
    wrapping = False
    for line in section.split("\n"):
        text = line.strip()
        if TRAIN_ENTRY_OPENING.match(line):
            entries.append(text)
            wrapping = True
        elif not text:
            wrapping = False
        elif wrapping:
            entries[-1] = f"{entries[-1]} {text}"
        else:
            raise AuditError(f"its {TRAIN_LIST} hold a line of no entry: {reason_line(text)}")
    members = [train_member(entry) for entry in entries]
    refused = AuditError(f"its title names a pull request number this cannot read: {reason_line(title)}")
    landed = [whole_number.read(number, refused) for number in re.findall(r"#([0-9]+)", named["landed"])]
    listed = [member.pull for member in members]
    if sorted(landed) != sorted(listed):
        raise AuditError(f"its title lands {pull_list(landed)}, and its {TRAIN_LIST} list {pull_list(listed)}")
    return members


def train_member(entry: str) -> Member:
    """The pull request one entry of a train's list names, its lines joined."""
    unreadable = AuditError(f"its {TRAIN_LIST} hold an entry this cannot read: {reason_line(entry)}")
    found = TRAIN_ENTRY.fullmatch(entry)
    if found is None:
        raise unreadable
    pull = whole_number.read(found["pull"], unreadable)
    if title_fault(found["title"]) is not None:
        raise AuditError(
            f"#{pull}'s title is not a type, an optional scope, a colon, and a space, with no !: "
            f"{reason_line(found['title'])}"
        )
    return Member(found["repository"], pull, found["head"], found["title"])


def pull_list(numbers: Sequence[int]) -> str:
    return ", ".join(f"#{number}" for number in numbers) or "none"


def remote_naming(git: GitClient, repository: Path, member: Member) -> str:
    """The checkout's remote whose URL names the member's GitHub repository."""
    for remote in output_lines(git_output(git, repository, ["remote"])):
        named = github_repository(git_output(git, repository, ["remote", "get-url", remote]))
        if named is not None and named.casefold() == member.repository.casefold():
            return remote
    raise AuditError(f"no remote here names {member.repository}, which its #{member.pull} is from")


def member_commit(git: GitClient, repository: Path, remote: str, member: Member) -> str:
    """The commit a train's member names by its abbreviated head. Where the checkout holds no commit or several by that
    name, it is the one in the history of the pull request's head, which is fetched from `remote`; the fetch adds
    objects and writes nothing else."""
    named = output_lines(git_output(git, repository, ["rev-parse", f"--disambiguate={member.head}"]))
    commits = [name for name in named if output_line(git_output(git, repository, ["cat-file", "-t", name])) == "commit"]
    if len(commits) == 1:
        return commits[0]
    who, ref = f"#{member.pull}'s head {member.head}", f"refs/pull/{member.pull}/head"
    listed = output_lines(git_output(git, repository, ["ls-remote", remote, ref]))
    tips = [commit for commit, _, name in (line.partition("\t") for line in listed) if name == ref]
    if not tips:
        raise AuditError(f"{who} names {len(commits)} commits here, and {remote} holds no {ref}")
    git_output(git, repository, [*OBJECTS_FETCH, remote, ref])
    history = output_lines(git_output(git, repository, ["rev-list", "--end-of-options", tips[0]]))
    commits = [commit for commit in history if commit.startswith(member.head)]
    if len(commits) != 1:
        raise AuditError(f"{who} names {len(commits)} commits in the history of {ref}")
    return commits[0]


def train_fixes(git: GitClient, repository: Path, train: str, title: str, body: str) -> list[Merged]:
    """Each fix a merge train landed, in its list's order, from the last commit of main its pull request held to its
    reviewed head."""
    members = train_members(title, body)
    remotes = {member.repository: remote_naming(git, repository, member) for member in members}
    fixes = []
    for member in members:
        if not FIX_TITLE.match(member.title):
            continue
        commit = member_commit(git, repository, remotes[member.repository], member)
        arguments = ["merge-base", commit, f"{train}^1"]
        try:
            base = git.quiet_output(arguments, directory=repository)
        except GitError as exc:
            raise git_failure(repository, "git merge-base", exc) from exc
        if base is None:
            raise AuditError(f"#{member.pull}'s head {member.head} shares no commit with main")
        fixes.append(Merged(commit, f"{member.title} (#{member.pull})", output_line(base)))
    return fixes


def merged_fixes(git: GitClient, repository: Path, base: str, head: str) -> list[Merged]:
    """Each fix `main`'s first-parent history merged after base, oldest first: each commit whose title names one, and
    each a merge train landed, at the train's place."""
    log = git_output(
        git,
        repository,
        # log.showSignature would add a signature check's lines to each commit.
        [
            *("log", "--first-parent", "--reverse", "-z", "--no-show-signature"),
            *("--format=%H%x00%s%x00%b", f"{base}..{head}"),
        ],
    )
    fields = nul_fields(log, "git log", 3)
    if not all(OBJECT_NAME.fullmatch(commit) for commit in fields[::3]):
        raise AuditError(f"git log printed a listing this cannot read: {reason_line(log)}")
    fixes: list[Merged] = []
    for commit, title, body in zip(fields[::3], fields[1::3], fields[2::3], strict=True):
        if title.startswith(TRAIN_OPENING):
            try:
                fixes += train_fixes(git, repository, commit, title, body)
            except AuditError as exc:
                raise AuditError(f"merge train {short(commit)}: {exc}") from exc
        elif FIX_TITLE.match(title):
            fixes.append(Merged(commit, title, None))
    return fixes


# The diff construct_of reads a fix's removed lines from, whatever the configuration sets: hunks with no context, which
# diff.interHunkContext would join with the lines between them, git's own diff rather than diff.external's program,
# each file's own lines rather than a textconv driver's, and a file's lines even where an attribute marks it binary,
# which removed_lines then judges by its content.
REMOVED_LINES_DIFF = (
    "diff",
    "-U0",
    "--text",
    "--inter-hunk-context=0",
    "--no-ext-diff",
    "--no-textconv",
    "--no-renames",
    "--no-color",
)


def removed_lines(diff: str) -> tuple[list[str], set[str]]:
    """The lines a `git diff -U0 --text` removes, in order, and the lines it adds, each stripped, read by each hunk's
    counts so a removed line that starts with `---` is never taken for a header. A line of neither side ends its hunk
    early and is read as any line outside one, so a hunk cut short loses no header after it. A file whose changed lines
    hold a NUL, which git reads as binary, gives neither side any line: its byte runs are no source line, and git grep
    refuses a pattern that holds a NUL."""
    removed: list[str] = []
    added: set[str] = set()
    # The current file's lines of each side, and whether any of them holds a NUL.
    file_removed: list[str] = []
    file_added: set[str] = set()
    binary = False
    # The lines of each side the current hunk has still to give.
    old = new = 0
    for line in diff.split("\n"):
        if line.startswith("-") and old:
            file_removed.append(line[1:].strip())
            binary = binary or "\0" in line
            old -= 1
            continue
        if line.startswith("+") and new:
            file_added.add(line[1:].strip())
            binary = binary or "\0" in line
            new -= 1
            continue
        if line.startswith("\\") and (old or new):
            continue
        if line.startswith("diff --git "):
            if not binary:
                removed += file_removed
                added |= file_added
            file_removed, file_added, binary = [], set(), False
        header = HUNK_HEADER.match(line)
        old, new = (0, 0) if header is None else hunk_counts(header)
    if not binary:
        removed += file_removed
        added |= file_added
    return removed, added


def hunk_counts(header: re.Match[str]) -> tuple[int, int]:
    """The lines a hunk header says each side gives, 1 where it names no count."""
    refused = AuditError(f"git diff printed the hunk header {header.string}")
    return whole_number.read(header.group(1) or "1", refused), whole_number.read(header.group(2) or "1", refused)


def searchable(line: str) -> bool:
    """Whether a removed line is distinctive enough to search for: long enough, more than punctuation, and not a
    Python import, which a fix rewrites as its callers change and every module repeats."""
    if IMPORT_LINE.match(line):
        return False
    return len(line) >= MIN_CONSTRUCT_CHARS and any(char.isalnum() for char in line)


def construct_of(git: GitClient, repository: Path, base: str, commit: str) -> tuple[list[str], bool]:
    """The lines a fix removed from files that are not regression suites, long enough to search for and not added back
    anywhere in it, a file it added included, in the order its diff gives them, and whether it removed any line from
    those files at all. The pathspecs go to git in batches, so a fix that touched many files stays inside the command
    line's limit."""
    paths = [
        change.path
        for change in changes(git, repository, base, commit)
        if not is_suite_name(change.path.rpartition("/")[2])
    ]
    removed: list[str] = []
    added: set[str] = set()
    for batch in pathspec_batches(paths):
        diff = git_output(git, repository, [*REMOVED_LINES_DIFF, "--end-of-options", base, commit, "--", *batch])
        batch_removed, batch_added = removed_lines(diff)
        removed += batch_removed
        added |= batch_added
    construct: list[str] = []
    for line in removed:
        if searchable(line) and line not in added and line not in construct:
            construct.append(line)
    return construct, bool(removed)


def pathspec_batches(paths: Sequence[str]) -> list[list[str]]:
    """Each path as a literal pathspec, in batches of at most PATHSPEC_CHARS characters, or one path alone when it is
    longer."""
    batches: list[list[str]] = []
    # Each batch's characters so far, a separator counted after each pathspec.
    sizes: list[int] = []
    for path in paths:
        pathspec = f":(literal){path}"
        if batches and sizes[-1] + len(pathspec) <= PATHSPEC_CHARS:
            batches[-1].append(pathspec)
            sizes[-1] += len(pathspec) + 1
        else:
            batches.append([pathspec])
            sizes.append(len(pathspec) + 1)
    return batches


def grep_pattern(line: str) -> str:
    """The fixed text git grep is given for a construct line: the line itself, or, when it holds a backslash-E, its
    longest part between them, either cut to its first GREP_PATTERN_BYTES bytes of UTF-8 at a character's end. git
    built with PCRE searches a fixed pattern as a PCRE pattern quoted between \\Q and \\E, so a backslash-E inside the
    line would end that quote early, and git would fail on the rest or read it as a regular expression, and PCRE
    refuses a pattern longer than it compiles; search_construct keeps only the hits that hold the whole line."""
    part = line
    if "\\E" in line:
        # A line of nothing but backslash-Es has no part between them: every such line holds a backslash, which git
        # reads as one inside its quote, and the whole line is matched afterwards.
        part = max(line.split("\\E"), key=len) or "\\"
    # The bytes past the limit may end inside a character, which decoding leaves out.
    return part.encode("utf-8")[:GREP_PATTERN_BYTES].decode("utf-8", "ignore")


def search_construct(git: GitClient, repository: Path, head: str, construct: Sequence[str]) -> tuple[list[Hit], bool]:
    """Each line HEAD's tree holds that contains a line of the construct, as fixed text, at most MAX_HITS, and whether
    there were more. The patterns reach git grep on its stdin, so no command line limits them, and it exits 1 when
    nothing matches, which is no hit, not a failure. A line git is given only a part of, by grep_pattern, is matched
    whole here. An empty line, which every line holds and construct_of never gives, is refused rather than searched or
    passed over."""
    if not construct:
        return [], False
    if "" in construct:
        raise AuditError("git grep: an empty construct line names nothing to search for")
    # Every option that shapes a record is given, so no setting git reads colours it, adds a column, or recurses into
    # a submodule.
    arguments = [
        *("grep", "-n", "-I", "-F", "-z", "--full-name", "--no-color", "--no-column", "--no-recurse-submodules"),
        *("-f", "-", head, "--"),
    ]
    patterns = "".join(f"{grep_pattern(line)}\n" for line in construct).encode("utf-8")
    try:
        found = git.quiet_output(arguments, directory=repository, input_bytes=patterns)
    except GitError as exc:
        raise git_failure(repository, "git grep", exc) from exc
    if found is None:
        return [], False
    hits = []
    prefix = f"{head}:"
    # Each record ends with a newline, which leaves nothing to read after the last; any other record is a hit's.
    for record in found.removesuffix("\n").split("\n"):
        fields = record.split("\0", 2)
        number = whole_number.parse(fields[1]) if len(fields) == 3 else None
        if number is None or not fields[0].startswith(prefix):
            raise AuditError(f"git grep printed a record this cannot read: {reason_line(record)}")
        if not any(line in fields[2] for line in construct):
            continue
        hits.append(Hit(fields[0][len(prefix) :], number, fields[2].strip()))
    return hits[:MAX_HITS], len(hits) > MAX_HITS


def sweep_fix(git: GitClient, repository: Path, head: str, merged: Merged) -> Fix:
    commit, title = merged.commit, merged.title
    construct, removed = construct_of(git, repository, merged.base or f"{commit}^", commit)
    hits, hits_cut = search_construct(git, repository, head, construct)
    number = PULL_NUMBER.search(title)
    pull = whole_number.parse(number.group(1)) if number else None
    return Fix(commit, title, pull, tuple(construct), tuple(hits), hits_cut, removed, merged.base)


def fix_section(fix: Fix) -> list[str]:
    pull = f"#{fix.pull}" if fix.pull is not None else "no pull request"
    lines = ["", f"### {short(fix.commit)} ({pull})", "", f"Title: {code_literal(fix.title)}", ""]
    whole = f"git show {fix.commit}" if fix.base is None else f"git diff {fix.base} {fix.commit}"
    lines.append(f"Read it whole with `{whole}`.")
    if not fix.construct:
        why = (
            "Every line it removed outside its regression suites was too short to search for, punctuation, a Python "
            "import, or one it added back elsewhere"
            if fix.removed
            else "It removed no line outside its regression suites"
        )
        lines += ["", f"{why}: name the construct from its diff and search."]
        return lines
    lines += ["", "Lines it removed, the construct as it stood:", ""]
    lines += [f"- {code_literal(line)}" for line in fix.construct[:MAX_CONSTRUCT_LINES]]
    if len(fix.construct) > MAX_CONSTRUCT_LINES:
        lines.append(f"- and {len(fix.construct) - MAX_CONSTRUCT_LINES} more, searched too: read them in its diff")
    lines += ["", "Lines HEAD still holds that contain one of them:", ""]
    lines += [f"- {code_literal(f'{hit.path}:{hit.line}')}: {code_literal(hit.text)}" for hit in fix.hits] or ["- none"]
    if fix.hits_cut:
        lines.append(f"- and more past these {MAX_HITS}: run the search yourself")
    return lines


def twin_part_note(part: int, parts: int) -> list[str]:
    """What a reader of one part of a sweep is told; nothing for a sweep one reader reads."""
    if parts == 1:
        return []
    return ["", f"This brief is part {part} of {parts} of the sweep: other readers read the other fixes."]


def train_note(fixes: Sequence[Fix]) -> list[str]:
    """What a reader is told of the fixes merge trains landed; nothing where none did."""
    if all(fix.base is None for fix in fixes):
        return []
    return [
        "",
        "A fix read with `git diff` landed in a merge train: its commit is its pull request's reviewed head, which is "
        "no commit of main's, and the train's own commit holds the other pull requests it landed too.",
    ]


def twin_brief(fixes: Sequence[Fix], base: str, base_commit: str, head: str, part: int, parts: int) -> str:
    lines = [
        "# Twin sweep",
        "",
        "Sweep this repository read-only: do not edit, commit, deploy, or open issues. Report what you find.",
        "",
        f"Each fix below merged between {code_literal(base)} ({base_commit}) and {head}. For each, read its diff and "
        "name the construct it corrected, then find the same construct still uncorrected at HEAD: the lines listed "
        "are where its removed lines still stand, a start and not the whole search. Search also for its other forms: "
        "the other callers of the same reader or writer, the same call with other names, and its twin in the other "
        "shell or runtime, as the Search for of its pattern in `docs/lessons.md` says.",
        *twin_part_note(part, parts),
        *train_note(fixes),
        "",
        "A twin is a site that does what the fix stopped doing. A site is not a twin when a `*_ALLOWED` table "
        "sanctions it beside the code, when a validation policy under `tests/validation/` already holds it, when a "
        "regression suite holds it as the case the fix refuses, or when the fix itself, or a later one, keeps it.",
        "",
        QUOTING_NOTE,
        "",
        "## Fixes",
        *(line for fix in fixes for line in fix_section(fix)),
        "",
        "## Mechanisms",
        "",
        "Group the twins by pattern, and for each pattern propose the one mechanism that would stop it recurring:",
        "",
        *(f"- **{name}**: {what}." for name, what in MECHANISMS),
        "",
        "## Report",
        "",
        "Report these sections in this order:",
        "",
        *(f"- **{section.capitalize()}**: {what}." for section, what in TWIN_SECTIONS),
        "",
        "Give each twin these fields:",
        "",
        *(f"- **{field}**: {what}." for field, what in TWIN_FIELDS),
    ]
    return "\n".join(lines) + "\n"


# --- commands -------------------------------------------------------------------------------------


def release_base(git: GitClient, repository: Path, head: str, since: str | None) -> tuple[str | None, str, str]:
    """The last release HEAD holds, or None, and the base a run reads from, `since` or that release, with its
    commit."""
    released = released_tag(git, repository, head)
    if since is not None:
        base = since
    elif released is not None:
        base = released
    else:
        raise AuditError("no release tag is reachable from HEAD; pass --since <ref>")
    return released, base, commit_of(git, repository, base)


def release(
    git: GitClient, github: GitHubClient, repository: Path, since: str | None, today: Callable[[], date]
) -> list[str]:
    head = commit_of(git, repository, "HEAD")
    released, base, base_commit = release_base(git, repository, head, since)
    found = changes(git, repository, base_commit, head)
    if not found:
        raise AuditError(f"no file changed since {base}, so a release audit would read nothing; pass --since <ref>")
    by_area = {area.name: [change for change in found if area_of(change.path) is area] for area in AREAS}
    milestones = open_milestones_after(github, released)
    lines = [f"BASE {base} {base_commit}", f"HEAD {head}", f"CHANGED {len(found)}"]
    lines += [f"AREA {area.name} {len(by_area[area.name])}" for area in AREAS]
    lines += milestone_lines(milestones[0] if milestones else None, milestones[1] if len(milestones) > 1 else None)
    sentence = f"Found by the release audit of the changes since {base}, at commit {short(head)}, on {today()}."
    lines += [f"PROVENANCE {json_text(sentence)}", *guidance_lines()]
    # A deleted file is read through its diff, which holds it as the base does.
    sizes = file_sizes(git, repository, base_commit) | file_sizes(git, repository, head)
    briefs: list[tuple[str, str]] = []
    for area in AREAS:
        if not by_area[area.name]:
            continue
        status = {change.path: change.status for change in by_area[area.name]}
        parts = numbered_parts(area.name, {path: sizes[path] for path in status})
        lines.append(f"READERS {area.name} {len(parts)}")
        for name, part, paths in parts:
            files = [Change(status[path], path) for path in paths]
            briefs.append((name, release_brief(area, files, base, base_commit, head, part)))
    return lines + (write_briefs(briefs) if briefs else [])


def rotation_state(git: GitClient, repository: Path) -> tuple[Record, Area, list[str]]:
    """The rotation record, the area to read whole next, and the lines that say so."""
    head = commit_of(git, repository, "HEAD")
    record = read_record(repository / RECORD_PATH)
    reads = last_reads(record.audits)
    lines = [f'RECORD "{RECORD_PATH}"', f"HEAD {head}"]
    for area in AREAS:
        if area.name in reads:
            entry = reads[area.name]
            lines.append(f"READ {area.name} {entry.tag} {entry.date}")
        else:
            lines.append(f"UNREAD {area.name}")
    following = next_area(record.audits)
    return record, following, [*lines, f"NEXT {following.name}"]


def record_rotation(
    git: GitClient, repository: Path, tag: str, briefs: Path, unread: bool, today: Callable[[], date]
) -> list[str]:
    """Record what the briefs of a rotation run asked for, for a tag: a whole read, or a sweep's questions."""
    directory = briefs_directory(briefs)
    plan = read_plan(directory / BRIEFS_MARKER)
    if plan.whole:
        return record_read(git, repository, tag, directory, plan, unread, today)
    if unread:
        raise AuditError(f"{directory.as_posix()}: its briefs ask questions alone, so no file of theirs is left unread")
    return record_sweep(git, repository, tag, directory, plan, today)


def record_read(
    git: GitClient,
    repository: Path,
    tag: str,
    directory: Path,
    plan: Plan,
    unread: bool,
    today: Callable[[], date],
) -> list[str]:
    """Record the next area for a tag once its briefs' readers read every file of it, or, with `unread`, with each file
    they did not."""
    record, area, lines = rotation_state(git, repository)
    if plan.area != area.name:
        raise AuditError(
            f"{directory.as_posix()}: its briefs are for the {plan.area} area, and the next area is {area.name}"
        )
    count = len(briefed_files(git, repository, directory, plan, left_unread(record.audits)))
    missing = uncovered_files(git, repository, directory, plan)
    lines += [line for brief in plan.briefs for line in uncovered_lines(plan, brief, missing[brief])]
    left = sorted(plan.briefs[brief][number - 1] for brief in missing for number in missing[brief])
    if left and not unread:
        raise AuditError(
            f"{len(left)} of {count} files were not read whole: start a reader on the files named above, or record "
            "them as unread with --unread; the rotation record is unchanged",
            lines,
        )
    entry = Entry(today().isoformat(), tag, area.name, tuple(left), plan.questions)
    return [*lines, append_entry(git, repository, repository, record, entry)]


def record_sweep(
    git: GitClient, repository: Path, tag: str, directory: Path, plan: Plan, today: Callable[[], date]
) -> list[str]:
    """Record that an area was asked a sweep's questions, which leaves its last whole read as it was. That each was
    answered is the word of whoever records it."""
    briefed_files(git, repository, directory, plan)
    record = read_record(repository / RECORD_PATH)
    area = next(area for area in AREAS if area.name == plan.area)
    if not set(plan.questions) & set(unasked(record, area)):
        raise AuditError(f"{directory.as_posix()}: the record already holds its questions for the {area.name} area")
    refuse_unreleased(git, repository, tag)
    sweep = Asked(today().isoformat(), tag, area.name, plan.questions)
    save_record(repository, replace(record, asked=[*record.asked, sweep]))
    return [f"RECORDED_QUESTIONS {tag} {area.name} {len(plan.questions)}"]


def next_milestone(github: GitHubClient, released: str | None) -> str | None:
    """The title of the open milestone a rotation audit's findings are filed into, or None when none is open."""
    return next(iter(open_milestones_after(github, released)), None)


def rotation_provenance(audit: str, released: str | None, area: Area, how: str, head: str, today: date) -> str:
    """The line holding the sentence that opens each issue a rotation audit or a question sweep files."""
    after = f" after {released}" if released is not None else ""
    what = f"the {area.name} area {how} at commit {short(head)}"
    return f"PROVENANCE {json_text(f'Found by the {audit}{after}, {what}, on {today}.')}"


def rotation(git: GitClient, github: GitHubClient, repository: Path, today: Callable[[], date]) -> list[str]:
    record, area, lines = rotation_state(git, repository)
    # The next area is read whole with every question, so only the others are behind on any.
    lines += [f"UNASKED {other.name} {name}" for other in AREAS if other is not area for name in unasked(record, other)]
    head = commit_of(git, repository, "HEAD")
    sizes = file_sizes(git, repository, head)
    files = area_files(sizes, area)
    released = released_tag(git, repository, head)
    following = next_milestone(github, released)
    carried = carried_issues(github, following) if following is not None else []
    lines += [f"FILES {len(files)}", *milestone_lines(following, following)]
    lines += [f"CARRIED {issue.number} {json_text(issue.title)}" for issue in carried]
    lines.append(rotation_provenance("rotation audit", released, area, "read whole", head, today()))
    lines += guidance_lines(sections=ROTATION_SECTIONS)
    outstanding = [path for path in left_unread(record.audits) if path not in files]
    lines += [f"{'LEFT' if path in sizes else 'LEFT_GONE'} {json_writer.dumps(path)}" for path in outstanding]
    empty = sizes.keys() - line_counts(git, repository, head).keys()
    # What the last audit left unread comes first, each file with the area that owns it.
    groups = [
        (
            owner,
            f"{owner.name}-unread",
            {path: sizes[path] for path in outstanding if path in sizes and area_of(path) is owner},
        )
        for owner in AREAS
    ]
    briefs, planned = [], {}
    for owner, name, given in [*groups, (area, area.name, files)]:
        if not given:
            continue
        parts = numbered_parts(name, given)
        lines.append(f"READERS {name} {len(parts)}")
        for brief, part, paths in parts:
            planned[brief] = paths
            text = rotation_brief(owner, paths, head, carried, part, empty=empty, left=given is not files)
            briefs.append((brief, text))
    questions = tuple(name for name, _ in AUDIT_QUESTIONS)
    return lines + write_briefs(briefs, Plan(head, area.name, planned, questions, whole=True))


def area_files(sizes: Mapping[str, int], area: Area) -> dict[str, int]:
    """Each file of an area with its size, or AuditError when HEAD holds none."""
    files = {file: size for file, size in sizes.items() if area_of(file) is area}
    if not files:
        raise AuditError(f"HEAD tracks no file of the {area.name} area, so its reader would read nothing")
    return files


def question_sweep(
    git: GitClient, github: GitHubClient, repository: Path, name: str, today: Callable[[], date]
) -> list[str]:
    """Brief the area `name` with the questions it was not asked, and nothing else."""
    area = next(area for area in AREAS if area.name == name)
    names = unasked(read_record(repository / RECORD_PATH), area)
    if not names:
        raise AuditError(f"the {name} area was asked every question, at its last whole read or since")
    questions = [(question, what) for question, what in AUDIT_QUESTIONS if question in names]
    head = commit_of(git, repository, "HEAD")
    files = area_files(file_sizes(git, repository, head), area)
    released = released_tag(git, repository, head)
    following = next_milestone(github, released)
    parts = numbered_parts(f"{name}-questions", files)
    lines = [
        f'RECORD "{RECORD_PATH}"',
        f"HEAD {head}",
        f"FILES {len(files)}",
        *milestone_lines(following, following),
        rotation_provenance("question sweep", released, area, "searched", head, today()),
        *guidance_lines(sections=SWEEP_SECTIONS, questions=questions),
        f"READERS {name}-questions {len(parts)}",
    ]
    briefs = [(brief, sweep_brief(area, paths, head, questions, part)) for brief, part, paths in parts]
    plan = Plan(head, name, {brief: paths for brief, _, paths in parts}, tuple(names), whole=False)
    return lines + write_briefs(briefs, plan)


def guidance(
    git: GitClient, github: GitHubClient, repository: Path, record: str | None, today: Callable[[], date]
) -> list[str]:
    head = commit_of(git, repository, "HEAD")
    runtimes = supported_runtimes(repository)
    titles = {**runtimes, PYTHON_SUBJECT: PYTHON_TITLE}
    path = repository / GUIDANCE_PATH
    record_read = read_guidance_record(path, list(titles))
    pages = record_read.pages
    unread = unread_runtimes(pages, list(runtimes))
    if unread:
        raise AuditError(
            f"{GUIDANCE_PATH} names no page for {', '.join(unread)}, which {RUNTIME_CATALOGUE} supports; add the "
            "runtime's pages before the audit"
        )
    if not any(page.subject == PYTHON_SUBJECT for page in pages):
        raise AuditError(f"{GUIDANCE_PATH} names no page for {PYTHON_SUBJECT}; add Python's pages before the audit")
    unlisted = [runtime for runtime in runtimes if runtime not in RUNTIME_FACTS]
    if unlisted:
        raise AuditError(
            f"{Path(__file__).name}'s RUNTIME_FACTS names no file for {', '.join(unlisted)}, which "
            f"{RUNTIME_CATALOGUE} supports; add the files that state the runtime's facts before the audit"
        )
    lines = [f'GUIDANCE_RECORD "{GUIDANCE_PATH}"', f"HEAD {head}"]
    by_subject = {subject: [page for page in pages if page.subject == subject] for subject in titles}
    lines += [f"SUBJECT {subject} {len(found)} {oldest_read(found)}" for subject, found in by_subject.items()]
    if record is not None:
        return [*lines, record_reads(git, repository, repository, record_read, record)]
    released = released_tag(git, repository, head)
    milestones = open_milestones_after(github, released)
    following = milestones[0] if milestones else None
    after = f" after {released}" if released is not None else ""
    sentence = f"Found by the guidance audit{after}, read against commit {short(head)}, on {today()}."
    lines += [*milestone_lines(following, following), f"PROVENANCE {json_text(sentence)}"]
    lines += guidance_lines(GUIDANCE_KINDS, guidance_audit=True)
    tracked = set(tracked_files(git, repository, head))
    changelogs = {changelog.subject: changelog for changelog in record_read.changelogs}
    briefs = [
        (
            subject,
            guidance_brief(titles[subject], found, subject_facts(subject, tracked), head, changelogs.get(subject)),
        )
        for subject, found in by_subject.items()
    ]
    return lines + write_briefs(briefs)


def twins(
    git: GitClient, github: GitHubClient, repository: Path, since: str | None, today: Callable[[], date]
) -> list[str]:
    head = commit_of(git, repository, "HEAD")
    released, base, base_commit = release_base(git, repository, head, since)
    fixes = [sweep_fix(git, repository, head, merged) for merged in merged_fixes(git, repository, base_commit, head)]
    lines = [f"BASE {base} {base_commit}", f"HEAD {head}", f"FIXES {len(fixes)}"]
    for fix in fixes:
        lines += [
            f"FIX {fix.commit} {fix.pull if fix.pull is not None else 'none'} {json_text(fix.title)}",
            f"CONSTRUCT {fix.commit} {len(fix.construct)}",
            *(
                [f"CONSTRUCT_CUT {fix.commit} {MAX_CONSTRUCT_LINES}"]
                if len(fix.construct) > MAX_CONSTRUCT_LINES
                else []
            ),
            f"HITS {fix.commit} {len(fix.hits)}",
            *([f"HITS_CUT {fix.commit} {MAX_HITS}"] if fix.hits_cut else []),
        ]
    if not fixes:
        return lines
    milestones = open_milestones_after(github, released)
    lines += milestone_lines(milestones[0] if milestones else None, milestones[1] if len(milestones) > 1 else None)
    sentence = f"Found by the twin sweep of the fixes since {base}, at commit {short(head)}, on {today()}."
    lines.append(f"PROVENANCE {json_text(sentence)}")
    lines += [f"MECHANISM {name} {what}" for name, what in MECHANISMS]
    lines += [f"TEMPLATE {field} {what}" for field, what in TWIN_FIELDS]
    lines += [f"SECTION {section} {what}" for section, what in TWIN_SECTIONS]
    size = max(FIXES_PER_READER, -(-len(fixes) // MAX_TWIN_READERS))
    parts = [fixes[start : start + size] for start in range(0, len(fixes), size)]
    lines.append(f"READERS twins {len(parts)}")
    names = ["twins"] if len(parts) == 1 else [f"twins-{number}" for number in range(1, len(parts) + 1)]
    briefs = [
        (name, twin_brief(part, base, base_commit, head, number, len(parts)))
        for number, (name, part) in enumerate(zip(names, parts, strict=True), start=1)
    ]
    return lines + write_briefs(briefs)


def record_reads(git: GitClient, repository: Path, top: Path, record: GuidanceRecord, tag: str) -> str:
    """Append `tag` to every page's reads, refusing a tag a page already holds or that names no tag, and keep the
    record's changelogs as they are."""
    pages = record.pages
    if not is_release_tag(tag):
        raise AuditError(f"{tag} is not a release tag vX.Y.Z")
    if any(tag in page.read for page in pages):
        raise AuditError(f"{tag} is already in the guidance record")
    commit_of(git, repository, f"refs/tags/{tag}")
    try:
        read = [Page(page.url, page.subject, page.governs, (*page.read, tag)) for page in pages]
        write_guidance(top, GuidanceRecord(read, record.changelogs))
    except OSError as exc:
        raise AuditError(f"cannot write the guidance record {GUIDANCE_PATH}, which is unchanged: {exc}") from exc
    return f"RECORDED_PAGES {tag} {len(pages)}"


def append_entry(git: GitClient, repository: Path, top: Path, record: Record, entry: Entry) -> str:
    if any(existing.tag == entry.tag for existing in record.audits):
        raise AuditError(f"{entry.tag} is already in the rotation record")
    refuse_unreleased(git, repository, entry.tag)
    save_record(top, replace(record, audits=[*record.audits, entry]))
    return f"RECORDED {entry.tag} {entry.area} {entry.date}"


def refuse_unreleased(git: GitClient, repository: Path, tag: str) -> None:
    """Raise AuditError unless `tag` is a release tag the repository holds."""
    if not is_release_tag(tag):
        raise AuditError(f"{tag} is not a release tag vX.Y.Z")
    commit_of(git, repository, f"refs/tags/{tag}")


def save_record(top: Path, record: Record) -> None:
    try:
        write_record(top, record)
    except OSError as exc:
        raise AuditError(f"cannot write the rotation record {RECORD_PATH}, which is unchanged: {exc}") from exc


def duplicates(github: GitHubClient, queries: Sequence[str]) -> list[str]:
    """Each query's open issues, as GitHub's issue search finds them."""
    lines = []
    for number, query in enumerate(queries, start=1):
        arguments = ["issue", "list", "--state", "open", f"--search={query}", "--json", "number,title"]
        listing = gh_listing(github, arguments, SEARCH_LIMIT)
        found = issues_of(listing.items, f"for query {number}")
        lines.append(f"MATCHES {number} {len(found)}")
        lines += [f"MATCH {number} {issue.number} {json_text(issue.title)}" for issue in found]
        if listing.cut:
            lines.append(f"MATCHES_CUT {number} {SEARCH_LIMIT}")
    return lines


def remove_briefs(directory: Path) -> list[str]:
    """Delete a briefs directory this script made: a BRIEFS_PREFIX directory directly in the temporary directory,
    reached through no link, holding the BRIEFS_MARKER that names it and otherwise only Markdown files and coverage
    reports. Anything else
    is refused and left as it is. The marker goes last, and only once the folder holds nothing else, and it is put back
    when the folder itself cannot go, so a removal that fails part way can be run again; when it cannot be put back, the
    AuditError says so and that the folder is the user's to delete."""
    resolved = briefs_directory(directory)
    marker = resolved / BRIEFS_MARKER
    try:
        briefs = [entry for entry in resolved.iterdir() if entry != marker]
        strays = [
            entry.name
            for entry in briefs
            if not is_plain_file(entry) or not entry.name.endswith((".md", COVERAGE_SUFFIX))
        ]
        if strays:
            raise AuditError(
                f"{resolved.as_posix()} holds more than briefs, such as {strays[0]}, so it is left as it is"
            )
        for entry in briefs:
            entry.unlink()
        # A file written after the listing would stop the folder's removal with the marker already gone.
        late = [entry.name for entry in resolved.iterdir() if entry != marker]
        if late:
            raise AuditError(f"{resolved.as_posix()} holds more than briefs, such as {late[0]}, so it is left as it is")
        marker.unlink()
        try:
            resolved.rmdir()
        except OSError as exc:
            # Put back, so a rerun still knows the folder as this script's.
            try:
                mark(resolved)
            except (OSError, json_writer.JsonWriteRefused) as unmarked:
                raise AuditError(
                    f"cannot remove {resolved.as_posix()}: {exc}; its marker {BRIEFS_MARKER} cannot be put back "
                    f"({unmarked}), so remove-briefs no longer knows the folder: delete it yourself"
                ) from exc
            raise
    except OSError as exc:
        raise AuditError(f"cannot remove {resolved.as_posix()}: {exc}") from exc
    return [f'REMOVED "{resolved.as_posix()}"']


def names_directory(marker: Path, directory: Path) -> bool:
    """Whether the marker is a file, reached through no link, whose record names the directory."""
    if not is_plain_file(marker):
        return False
    try:
        record = json_reader.read_file(marker)
    except (OSError, ValueError):
        return False
    return isinstance(record, dict) and record.get("directory") == directory.as_posix()


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--repository", type=Path, default=Path(), help="the checkout to audit (default: here)")
    parser = argparse.ArgumentParser(
        description="Print the briefs for this repository's release, rotation, and guidance audits."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    release_parser = commands.add_parser("release", parents=[common], help="brief each area changed since a tag")
    release_parser.add_argument("--since", metavar="REF", help="the base (default: the last release HEAD holds)")
    rotation_parser = commands.add_parser("rotation", parents=[common], help="brief the next area to read whole")
    rotation_parser.add_argument("--record", metavar="TAG", help="append the next area to the record for TAG")
    rotation_parser.add_argument(
        "--briefs", type=Path, metavar="DIR", help="with --record: the directory whose BRIEFS line the readers followed"
    )
    rotation_parser.add_argument(
        "--unread", action="store_true", help="with --record: record each file not read whole as unread"
    )
    rotation_parser.add_argument(
        "--ask", choices=AREA_NAMES, metavar="AREA", help="brief AREA with the questions it was not asked, and no more"
    )
    coverage_parser = commands.add_parser("coverage", parents=[common], help="report what a reader read of its files")
    coverage_parser.add_argument("path", type=Path, metavar="BRIEF", help="a rotation brief, or the directory of them")
    coverage_parser.add_argument(
        "items",
        nargs="*",
        metavar="NUMBER=LAST",
        help="a file's number and the last line read of it, skimmed, or unread; - reads them from standard input",
    )
    guidance_parser = commands.add_parser("guidance", parents=[common], help="brief each runtime's published guidance")
    guidance_parser.add_argument("--record", metavar="TAG", help="append TAG to every page's reads")
    twins_parser = commands.add_parser("twins", parents=[common], help="brief each fix since a tag for its twins")
    twins_parser.add_argument("--since", metavar="REF", help="the base (default: the last release HEAD holds)")
    duplicates_parser = commands.add_parser("duplicates", parents=[common], help="search the open issues")
    duplicates_parser.add_argument("queries", nargs="+", metavar="QUERY", help="a GitHub issue search")
    remove_parser = commands.add_parser("remove-briefs", help="delete a briefs directory a run printed")
    remove_parser.add_argument("directory", type=Path, metavar="DIR", help="the directory a BRIEFS line named")
    return parser


def audit_lines(
    options: argparse.Namespace, git: GitClient, github: GitHubClient, today: Callable[[], date]
) -> list[str]:
    """What a command that reads the checkout or GitHub prints."""
    if options.command == "duplicates":
        return duplicates(github, options.queries)
    # git lists a tree, searches it, and reads a pathspec from the folder it runs in, so each command runs at the top.
    repository, _ = checkout_top(git, options.repository)
    if options.command == "release":
        return release(git, github, repository, options.since, today)
    if options.command == "twins":
        return twins(git, github, repository, options.since, today)
    if options.command == "coverage":
        items = read_utf8_input().split() if options.items == [FROM_INPUT] else options.items
        return coverage(git, repository, options.path, items)
    with recording(git, repository, options.command, options.record):
        if options.command == "guidance":
            return guidance(git, github, repository, options.record, today)
        if options.ask is not None:
            return question_sweep(git, github, repository, options.ask, today)
        if options.record is None:
            return rotation(git, github, repository, today)
        return record_rotation(git, repository, options.record, options.briefs, options.unread, today)


def main(
    arguments: Sequence[str] | None = None,
    *,
    git: GitClient | None = None,
    github: GitHubClient | None = None,
    today: Callable[[], date] = date.today,
) -> int:
    parser = build_parser()
    options = parser.parse_args(arguments)
    if options.command == "rotation" and (
        (options.record is None) != (options.briefs is None) or (options.unread and options.record is None)
    ):
        parser.error("--record and --briefs go together, and --unread with them")
    if options.command == "rotation" and options.ask is not None and options.record is not None:
        parser.error("--ask takes no --record: record a sweep by its briefs, with --record and --briefs")
    client = git or GitClient()
    try:
        if options.command == "remove-briefs":
            lines = remove_briefs(options.directory)
        else:
            gh = github or GitHubClient(partial(subprocess_runner, cwd=options.repository))
            lines = audit_lines(options, client, gh, today)
    except AuditError as exc:
        for line in exc.lines:
            print(single_line(line))
        print(f"FAILED {flat_text(str(exc))}")
        return 1
    # A ref --since names, such as v0.1.0^{/<pattern>}, is printed as typed and may hold a line break.
    print("\n".join(single_line(line) for line in lines))
    return 0


if __name__ == "__main__":
    run_main(main, errors="replace", newline="\n")
