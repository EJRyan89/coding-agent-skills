"""Review adapter validation, verdict calculation, and paired rendering."""

from __future__ import annotations

import copy
import hashlib
import re
import sys
from collections.abc import Collection, Iterable, Mapping, Sequence, Set
from datetime import UTC, datetime
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple, NotRequired, TypedDict, cast

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import calendar_date
import file_presence
import json_writer
import whole_number
from condition_entries import RecordedAnswer, ReviewerEntries, entry_label, read_reviewer_entries
from flat_text import flat_text
from markdown_literal import markdown_line as _text
from markdown_literal import markdown_literal as _literal
from markdown_literal import navigation_url as _navigation_url
from name_lists import listed_names
from review_config import (
    REVIEWER_EFFORTS,
    ConfigurationError,
    VerdictPolicy,
    is_unreviewed_suffix,
    read_source_root,
    reviewable_path,
    safe_repository_path,
    validate_repository_identity,
    verdict_policy,
)
from review_io import atomic_write_json, atomic_write_text, read_json
from review_vocabularies import (
    COVERAGE_GAPS,
    DISPATCH_MODES,
    DISPOSITIONS,
    LEDGER_STATE_NAMES,
    LEDGER_STATES,
    OPEN_DISPOSITIONS,
    RUNTIMES,
    SET_ASIDE_CATEGORIES,
    SEVERITIES,
    SEVERITY_RANK,
    SEVERITY_SECTIONS,
    VERDICTS,
    CoverageGapReason,
    DispatchMode,
    Disposition,
    LedgerState,
    Runtime,
    Severity,
    Verdict,
    guard_runs,
)
from text_lines import text_lines
from typed_fields import FieldError, FieldReader, describe

RECORD_SCHEMA_VERSION = 5
# The record versions a reader accepts. A version 1 record, written before unreviewed files were recorded, has no
# `review.coverage.unreviewed_files`; a version 2 record may. A version 2 record, written before flags could set a
# finding aside, has no `review.flagged` and no APPROVED_WITH_FLAGGED verdict; a version 3 record may. A version 3
# record, written before a reviewer's reads of its diff were counted, has no reviewer `diff_read`, and is INCOMPLETE
# only for an unavailable source; a version 4 record may have both, and is INCOMPLETE too for a reviewer that did not
# read all of its diff. A version 4 record's verdict counted only open ledger entries; a version 5 record's counts the
# unverified ones too.
READABLE_RECORD_VERSIONS = (1, 2, 3, 4, RECORD_SCHEMA_VERSION)
# The first record version whose reviewers carry `diff_read`.
DIFF_READ_VERSION = 4
# The first record version whose verdict counts unverified ledger entries beside open ones.
UNVERIFIED_COUNTED_VERSION = 5
# The ledger states the verdict counts: every entry no review has closed. `unable_to_verify` closes nothing.
COUNTED_STATES: frozenset[LedgerState] = frozenset({"open", "unverified"})
# Where the reviewer that ran came from, as its record's `review.adapter.source` says, with each one's scope: the
# suite's generic reviewer the repository is configured with; a repository reviewer read at its trusted ref, at the pull
# request's base, or at the default branch's tip because the base predates its review skill; a repository reviewer
# read from another checkout, its `reviewer_root`, at its trusted ref; or the generic reviewer in place of a review
# skill that neither the base nor the tip could supply.
ADAPTER_SOURCES = {
    "generic": "generic",
    "trusted-ref": "repository",
    "reviewer-root": "repository",
    "base": "repository",
    "default-branch": "repository",
    "generic-fallback": "generic",
}
ADAPTER_PROTOCOL_VERSION = 1
# A profile the suite ships, which a specialist names as `suite:<name>` in place of a repository path, is keyed in
# `review.adapter.source_hashes` by that reference beside the repository files the reviewer was built from. Defined
# here, with the records, so the review that writes the key and a reader of records that must tell the two apart
# share one rule without the reader importing the review runtime.
SUITE_PROFILE_PREFIX = "suite:"
FINDING_FIELDS = frozenset({"candidate_key", "severity", "category", "path", "line", "body", "evidence", "source"})
OPTIONAL_FINDING_FIELDS = frozenset({"title", "analyzer", "repeats", "cited"})
# A finding's `cited`: the code it is about, by repository path and line, which may lie outside the diff. The
# run's `check` holds it to a file the review's snapshot holds; a record outlives its snapshot, so a record holds it to
# its shape alone.
CITED_FIELDS = frozenset({"path", "line"})
OPTIONAL_CITED_FIELDS = frozenset({"end_line"})
NOTE_FIELDS = frozenset({"path", "line", "note"})
RECORDED_NOTE_FIELDS = NOTE_FIELDS | {"evidence", "source"}
# How many defects outside its scope a reviewer may note, and how long each may be, so the notes never crowd out the
# findings they stand beside.
NOTES_PER_REVIEWER = 3
NOTE_MAXIMUM_LENGTH = 300
# A record's finding may also say where in a changed document its line is, which the suite adds and no reviewer gives.
RECORD_OPTIONAL_FINDING_FIELDS = OPTIONAL_FINDING_FIELDS | {"location"}
MAX_LOCATION_CHARACTERS = 200
# The finding ledger: one entry per finding raised on a pull request since its latest initial review, except one linked
# as a repeat, which joins the entry it repeats. An entry is identified by the version and finding ID where it first
# appeared. A repeat is never counted twice, so it needs a target at least as severe. A disposition of a prior finding
# judges its entry.
FINDING_ID = re.compile(r"F[0-9]{3,}")
LEDGER_ID = re.compile(r"v([1-9][0-9]*):(F[0-9]{3,})")
LEDGER_FIELDS = frozenset({"version", "id", "severity", "category", "state", "judged_in", "dispositions", "repeats"})
# A ledger entry's key: the version and finding ID where the finding first appeared.
LedgerKey = tuple[int, str]
COMMENT_FIELDS = ("id", "author", "path", "line", "outdated", "body", "url")
# What the reviewers were told of the head's checks, its check runs and what they leave out: one failed; every one
# finished and none failed; none failed but one has not finished or was cancelled; the head has none; or a read failed
# or left some unread.
CI_STATES = ("failing", "passing", "pending", "none", "unread")
# The conclusions a check fails with, each of which a reviewer accounts for. A cancelled run is not one: most are
# superseded by a later push's run, so it counts as not finished, named without a disposition.
FAILING_CONCLUSIONS = ("failure", "timed_out", "action_required", "startup_failure")
# How a reviewer accounts for a failing check.
CI_DISPOSITIONS = ("reported", "unrelated")
REVIEWER_FIELDS = frozenset({"id", "category", "files", "findings", "retries", "dispositions_only"})
# Records written before reviewer timing, model reporting, or read counts existed, or by a reviewer that does not
# report them (a repository entrypoint reviewer has no model field in its protocol), omit them. Only a specialist of a
# review that ran more than one has its own summary, and records written before it was kept omit it. The read counts are
# null together when no guard counted the reviewer's reads: an inline, Copilot CLI host, or unguarded reviewer. Its
# searches of the snapshot are counted apart, come only with the read counts, and are null whenever they are, and when
# a run counted reads before it counted searches; a record written before searches were counted omits them. A
# reviewer's `effort` is the reasoning effort the run started it at, absent where it started at the session's or its
# agent's own, as an inline reviewer does, and in a record written before efforts were recorded.
OPTIONAL_REVIEWER_FIELDS = frozenset({"seconds", "model", "effort", "summary", "files_read", "bytes_read", "searches"})
# What a reviewer's `diff_read` holds: its diff's line count, the lines the reviewer guard counted it reading, each
# range of lines it did not read, and, only as true, whether a Read numbered the diff with another line count, so no
# read of it could be counted.
DIFF_READ_FIELDS = frozenset({"lines", "read", "unread"})
OPTIONAL_DIFF_READ_FIELDS = frozenset({"mismatched"})
# How many of a reviewer's unread ranges a line names before it says how many more there are.
NAMED_UNREAD_RANGES = 3
READ_COUNT_FIELDS = ("files_read", "bytes_read")
# What the Reviewers table's read columns measure, below the table of a record that has them.
READ_COUNTS_LEGEND = (
    "*Files read* counts the distinct files of the source snapshot a reviewer read or fetched, with their size, beyond "
    "its prompt and the diff; *Searches* counts its searches of the snapshot: a Grep of a folder, a Glob, or a "
    "`source-search`. `unknown` is a count no guard measured, never zero, and `-` one the record predates."
)
# Where a review's source snapshot came from, how large it was, and how long each step of prepare around it took:
# fetching the head, materializing the snapshot, and writing the request and every role's prompt.
SNAPSHOT_SOURCES = ("checkout", "checkout-lazy", "tarball")
SNAPSHOT_FIELDS = frozenset({"source", "files", "bytes", "seconds"})
# How many head paths the snapshot left out, by the reason its manifest records, when GitHub's diff endpoint refused
# the change over one of its limits, where the diff came from instead, and, in a repository holding the suite's own
# copies of what a suite condition measured with, which copy measured and which of the snapshot's copies differ; each
# absent from older records.
OPTIONAL_SNAPSHOT_FIELDS = frozenset({"excluded", "diff", "measured_with"})
# The copy of audit-skill and the core modules it imports a suite condition measured with, and the fields that say so.
MEASURED_COPIES = ("deployed",)
MEASURED_WITH_FIELDS = frozenset({"copy", "differs"})
EXCLUSION_REASON = re.compile(r"[a-z][a-z-]{0,39}")
# Where prepare takes a diff GitHub's diff endpoint refuses, in words: git in the configured checkout, else GitHub's
# files API.
DIFF_SOURCES = {"checkout": "git's diff in the checkout", "files-api": "GitHub's files API"}
DIFF_FIELDS = frozenset({"source", "limit"})
# The limit GitHub's diff endpoint names: a count and what it counts, as in `300 files`.
DIFF_LIMIT = re.compile(r"[1-9][0-9]{0,9} [a-z]{1,20}")
SNAPSHOT_PHASES = ("fetch", "materialize", "prompts")
TITLE_MAXIMUM_LENGTH = 120
MODEL_MAXIMUM_LENGTH = 200
# How a diagnostic analyzer could catch a finding instead of a reviewer: a rule in an analyzer the repository already
# has but does not enforce, a rule in an established analyzer it does not use, or a pattern no rule covers yet.
ANALYZER_COVERAGES = ("available", "known", "custom-candidate")
ANALYZER_FIELDS = frozenset({"coverage", "tool", "rule"})
# The longest analyzer tool or rule name a finding may give.
ANALYZER_NAME_LENGTH = 100
ANALYZER_NAME = re.compile(rf"[^\s`|<>]{{1,{ANALYZER_NAME_LENGTH}}}")
CUSTOM_RULE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
# A custom rule's name shares the kebab-case grammar of a skill name, but the Agent Skills specification that owns
# that grammar does not govern it, so it keeps its own copy.
DUPLICATION_ALLOWED = {
    "CUSTOM_RULE": (
        "skills/ejryan89-skill-core/scripts/agent_skills.py holds the same grammar as NAME_PATTERN for skill, bundle, "
        "and agent names, which the Agent Skills specification governs and a custom analyzer rule's name does not"
    ),
    "NAME_PATTERN": (
        "CUSTOM_RULE is a custom analyzer rule's name, a separate decision from the skill name grammar "
        "skills/ejryan89-skill-core/scripts/agent_skills.py holds"
    ),
}
# A table cell whose untrusted text the report writes inside code spans escapes only its pipes, since a character
# entity inside a code span shows raw; markdown_literal writes every other cell.
MARKDOWN_ESCAPE_ALLOWED = {
    "_cell": "escapes the pipes of a table cell whose untrusted text sits in code spans, where a character entity "
    "would show raw: _code_cell's labels, and describe_reviewer_source's path and commit; _code_cell writes a label "
    "holding both a backslash and a pipe as HTML code through markdown_line instead",
}
CUSTOM_RULE_MAXIMUM_LENGTH = 60


# The shapes of a reviewer's result and of a review record, as the validators below return them once every field they
# type has been read. A field a version 1 record, or a record written before the field existed, may lack is NotRequired.


class Analyzer(TypedDict):
    coverage: str
    tool: str
    rule: str


class Cited(TypedDict):
    """The code a finding is about: a repository path, its first line, and its last when it names more than one."""

    path: str
    line: int
    end_line: NotRequired[int]


class FindingReference(TypedDict):
    """A finding named by the review version it appeared in and its ID there."""

    version: int
    id: str


class AdapterFinding(TypedDict):
    """A finding as a reviewer returns it; its `repeats` names a candidate key of the same result or a prior ledger
    ID."""

    candidate_key: str
    severity: Severity
    category: str
    path: str
    line: int
    body: str
    evidence: str
    source: str
    title: NotRequired[str]
    analyzer: NotRequired[Analyzer]
    repeats: NotRequired[str]
    cited: NotRequired[Cited]
    # Where in a changed document the finding's line is, which the suite adds once the result is validated.
    location: NotRequired[str]


class Finding(TypedDict):
    """A record's finding: a reviewer's, numbered, with its `repeats` resolved to the finding it repeats."""

    id: str
    candidate_key: str
    severity: Severity
    category: str
    path: str
    line: int
    body: str
    evidence: str
    source: str
    title: NotRequired[str]
    analyzer: NotRequired[Analyzer]
    cited: NotRequired[Cited]
    location: NotRequired[str]
    repeats: NotRequired[FindingReference]


class PriorDisposition(TypedDict):
    finding_id: str
    disposition: Disposition
    rationale: str


class CommentDisposition(TypedDict):
    comment_id: str
    disposition: Disposition
    rationale: str


class Note(TypedDict):
    """A defect a reviewer noticed that its scope keeps out of its findings: one line of a file the snapshot holds."""

    path: str
    line: int
    note: str


class RecordedNote(Note):
    """A note as the adapter result and the record hold it: with the line it names, quoted, and who noticed it."""

    evidence: str
    source: str


class AdapterResult(TypedDict):
    """A reviewer's result. A repository reviewer that predates comment dispositions gives none."""

    protocol_version: int
    repository: str
    pull_number: int
    head_sha: str
    summary: str
    reviewer: str
    status: str
    findings: list[AdapterFinding]
    prior_dispositions: NotRequired[list[PriorDisposition]]
    comment_dispositions: NotRequired[list[CommentDisposition]]
    ci_dispositions: NotRequired[list[CiDisposition]]
    noted: NotRequired[list[RecordedNote]]
    entries: NotRequired[list[ReviewerEntries]]
    usage: NotRequired[dict[str, object] | None]


class LedgerDisposition(TypedDict):
    """A disposition as the ledger reads it: the ledger ID of the entry it judges, and how."""

    finding_id: str
    disposition: Disposition


class LedgerJudgment(TypedDict):
    version: int
    disposition: Disposition


class LedgerEntry(TypedDict):
    """One finding raised on a pull request, with the repeats linked to it: where it first appeared, how each later
    review judged it, and where it was raised again."""

    version: int
    id: str
    severity: Severity
    category: str
    state: LedgerState
    judged_in: int
    dispositions: list[LedgerJudgment]
    repeats: list[FindingReference]


class PullRequest(TypedDict):
    number: int
    url: str
    title: str
    base_ref: str
    base_sha: str
    head_sha: str
    head_ref: NotRequired[str]
    body_characters: NotRequired[int]
    body_given: NotRequired[int]
    closing_issues: NotRequired[ClosingIssues]
    ci: NotRequired[CiResults]


class ClosingIssue(TypedDict):
    """An issue the pull request closes, as a specialist given them was: whether it is in the reviewed repository, and
    how much of its body the specialist was given, none for another repository's."""

    repository: str
    number: int
    state: str
    same_repository: bool
    body_characters: int
    body_given: int
    unreadable: NotRequired[bool]  # true for one GitHub did not let the reviewer's account read, given no text


class ClosingIssues(TypedDict):
    """The issues GitHub links as closed by the pull request, `total` of them, and those a specialist was given."""

    total: int
    issues: list[ClosingIssue]


class CiRun(TypedDict):
    """A check that failed at the reviewed head: the ID the reviewers' dispositions name it by, as in K1, its
    name, conclusion, and page on GitHub, None when it gives none."""

    id: str
    name: str
    conclusion: str
    url: str | None


class CiResults(TypedDict):
    """The checks of the reviewed head, as the reviewers were given them: `state` (CI_STATES), the `total`
    GitHub counts and how many were `read`, each failing check, the names of the checks not finished and of those
    cancelled, and for an unread state the `reason`."""

    state: str
    total: int
    read: int
    failing: list[CiRun]
    pending: list[str]
    cancelled: list[str]
    reason: NotRequired[str]


class CiDisposition(TypedDict):
    """How one reviewer accounted for one failing check: `reported` as a finding, which `finding` names, or
    `unrelated` to its files, which `rationale` explains."""

    check: str
    reviewer: str
    disposition: str
    finding: NotRequired[str]
    rationale: NotRequired[str]


class Coverage(TypedDict):
    unavailable_sources: list[str]
    unavailable_reasons: NotRequired[dict[str, CoverageGapReason]]
    uncovered_files: NotRequired[list[str]]
    unreviewed_files: NotRequired[dict[str, str]]
    documents_without_reviewer: NotRequired[list[str]]


class DiffRead(TypedDict):
    """What a reviewer read of its diff, its DIFF_FILE, as the reviewer guard's PostToolUse hook counted it: the diff's
    line count, the lines read, each range of lines not read, first and last, and, only as true, whether a Read
    numbered the diff with another line count, so none of its reads could be counted."""

    lines: int
    read: int
    unread: list[list[int]]
    mismatched: NotRequired[bool]


class ReviewerRun(TypedDict):
    """One reviewer that ran. Its read counts are both null when no guard counted its reads, and so is its
    `diff_read`."""

    id: str
    category: str
    files: int
    findings: int
    retries: int
    dispositions_only: bool
    seconds: NotRequired[int]
    model: NotRequired[str]
    effort: NotRequired[str]
    summary: NotRequired[str]
    files_read: NotRequired[int | None]
    bytes_read: NotRequired[int | None]
    searches: NotRequired[int | None]
    diff_read: NotRequired[DiffRead | None]


class DiffFallback(TypedDict):
    """Where a diff came from when GitHub's diff endpoint refused it, and the limit it named, as in `300 files`."""

    source: str  # a key of DIFF_SOURCES
    limit: str


class MeasuredWith(TypedDict):
    """The copy a suite condition measured with, one of MEASURED_COPIES, and the source path of each copy the
    snapshot holds of what it measured with that differs from it, sorted."""

    copy: str
    differs: list[str]


class Snapshot(TypedDict):
    source: str
    files: int
    bytes: int
    seconds: dict[str, float]
    excluded: NotRequired[dict[str, int]]
    diff: NotRequired[DiffFallback]
    measured_with: NotRequired[MeasuredWith]


class Patch(TypedDict):
    sha256: str
    lines: int


class Scope(TypedDict):
    """A re-review's scope; the changed counts are both null when it could not compare with an earlier version."""

    requested: str
    used: str
    reason: str
    since_version: int
    files_changed: int | None
    files_total: int
    lines_changed: int | None
    lines_total: int


class Adapter(TypedDict):
    name: str
    protocol_version: int
    scope: str
    source: NotRequired[str]
    # The checkout a `reviewer-root` reviewer was read from, and present with that source alone.
    source_root: NotRequired[str]
    source_commit: str | None
    source_hashes: dict[str, str]
    reviewer: str
    status: str
    usage: dict[str, object] | None


class Review(TypedDict):
    version: int
    mode: str
    reviewed_at: str
    summary: str
    verdict: Verdict
    counts: dict[Severity, int]
    adapter: Adapter
    coverage: NotRequired[Coverage]
    reviewers: NotRequired[list[ReviewerRun]]
    patches: NotRequired[dict[str, Patch]]
    scope: NotRequired[Scope]
    dispatch: NotRequired[DispatchMode]
    # The runtime that started the reviewers, from which the report tells whether a reviewer guard attested the
    # dispatch; absent from records written before it was recorded.
    runtime: NotRequired[Runtime]
    snapshot: NotRequired[Snapshot]
    # The open or unverified ledger entries the verdict set aside, by ledger ID, each with the IDs of the flags that set
    # it aside, as `set_aside_entries` gives them; absent when it set none aside, and from records written before flags
    # could.
    flagged: NotRequired[dict[str, list[str]]]


class Comment(TypedDict):
    """An open review comment a record answers, as its `C<n>` ID names it."""

    id: str
    author: str
    path: str
    line: int | None
    outdated: bool
    body: str
    url: str


class CarriedFlag(TypedDict):
    """A flag in the flag store naming a carried finding: its ID, its category, and its body as the rationale."""

    id: str
    category: str
    rationale: str


class CarriedFinding(TypedDict):
    """A prior finding a re-review disposes, as `carried_findings` builds it: its ledger ID, where it was last
    reported, and every reviewer that raised it, with the flags that name it, if any."""

    id: str
    severity: Severity
    category: str
    path: str
    line: int
    cited: NotRequired[Cited]
    title: NotRequired[str]
    body: str
    sources: list[str]
    flags: NotRequired[list[CarriedFlag]]


class Artifacts(TypedDict):
    payload_sha256: str
    markdown_sha256: str


class ReviewRecord(TypedDict):
    """A review record. One written before ledgers has no `ledger`, one written before reviewers could note a defect
    outside their scope no `noted`, and one without open review comments neither `github_comments` nor
    `comment_dispositions`."""

    schema_version: int
    repository: str
    pull_request: PullRequest
    review: Review
    findings: list[Finding]
    prior_dispositions: list[PriorDisposition]
    github_comments: NotRequired[list[Comment]]
    comment_dispositions: NotRequired[list[CommentDisposition]]
    ci_dispositions: NotRequired[list[CiDisposition]]
    noted: NotRequired[list[RecordedNote]]
    entries: NotRequired[list[ReviewerEntries]]
    artifacts: NotRequired[Artifacts | None]
    ledger: NotRequired[list[LedgerEntry]]


class ReviewIdentity(NamedTuple):
    """Which review a record holds: its repository, in the one form a repository identity is compared in, its pull
    request number, the head commit it read, the base branch's tip when it ran, and its version. A later version, as a
    re-review is, is another review even at the same head and base, so a reader that groups, compares, or relays
    reviews keys them by this, never by the head alone. `base_sha` is that tip, not the merge base the reviewer diffed
    the head against: two reviews with equal heads and bases read one diff, but two reviews of one head on different
    tips, as after main moved, may have read one diff too, so the base alone never says that two diffs differ."""

    repository: str
    number: int
    head_sha: str
    base_sha: str
    version: int


def review_identity(record: ReviewRecord) -> ReviewIdentity:
    """The identity of a validated record's review: its repository, pull request number, head, base, and version."""
    pull = record["pull_request"]
    return ReviewIdentity(
        validate_repository_identity(record["repository"]),
        pull["number"],
        pull["head_sha"],
        pull["base_sha"],
        record["review"]["version"],
    )


class RecordError(ValueError):
    pass


class RecordFieldError(FieldError, RecordError):
    """A record or adapter-result field of the wrong kind."""


READ = FieldReader(RecordFieldError)
# A reviewer's result: the reviewer chooses its keys, steered by the pull request under review, so a refusal of a field
# it adds counts the fields and quotes none.
RESULT = FieldReader(RecordFieldError, name_unknown=False, quote_strings=False)


ANALYZER_NAME_KIND = (
    f"a name of at most {ANALYZER_NAME_LENGTH} characters without whitespace, backticks, pipes, or angle brackets"
)


CUSTOM_RULE_KIND = f"a lowercase kebab-case pattern name of at most {CUSTOM_RULE_MAXIMUM_LENGTH} characters"


def read_title(reader: FieldReader, value: object, path: str) -> str:
    """A finding headline: one trimmed, non-blank line short enough for a report summary row."""
    return reader.string(value, path, single_line=True, trimmed=True, maximum=TITLE_MAXIMUM_LENGTH)


def read_model(reader: FieldReader, value: object, path: str) -> str:
    """The model a reviewer reports it ran on: one trimmed, non-blank line."""
    return reader.string(value, path, single_line=True, trimmed=True, maximum=MODEL_MAXIMUM_LENGTH)


def read_location(reader: FieldReader, value: object, path: str) -> str:
    """A finding's place in a changed document: one trimmed, non-blank line within the limit."""
    return reader.string(value, path, single_line=True, trimmed=True, maximum=MAX_LOCATION_CHARACTERS)


def read_cited(reader: FieldReader, value: object, path: str) -> Cited:
    """A finding's `cited`, by its shape: exactly a path a diff header may name, as `reviewable_path` judges one, a
    first line, and, when given, a last line no earlier than the first. Whether the review's snapshot holds those
    lines is the run's `check`'s to judge."""
    cited = reader.json_object(value, path, required=CITED_FIELDS, optional=OPTIONAL_CITED_FIELDS)
    read = _read_site(reader, cited, path)
    if "end_line" in cited:
        read["end_line"] = reader.integer(cited["end_line"], f"{path}.end_line", minimum=read["line"])
    return read


def _read_site(reader: FieldReader, value: Mapping[str, Any], path: str) -> Cited:
    """The `path` and first `line` of a `cited` or a note: a path a diff header may name, and a line from 1."""
    relative = reader.repository_path(value["path"], f"{path}.path")
    if reviewable_path(relative) is None:
        # The path whole, as a record names it, or by its length alone for a reader that quotes no string.
        found = json_writer.dumps(relative) if reader.quote_strings else reader.describe(relative)
        raise reader.fail(f"{path}.path", "a path a diff header may name", found)
    return {"path": relative, "line": reader.integer(value["line"], f"{path}.line", minimum=1)}


def read_note(reader: FieldReader, value: object, path: str) -> Note:
    """A note as a reviewer writes it, by its shape: a path and a line as `read_cited` reads them, and one line of
    text. Whether the review's snapshot holds that line is the run's `check`'s to judge."""
    given = reader.json_object(value, path, required=NOTE_FIELDS)
    return _read_note(reader, given, path)


def read_recorded_note(reader: FieldReader, value: object, path: str) -> RecordedNote:
    """A note as the adapter result and the record hold it."""
    given = reader.json_object(value, path, required=RECORDED_NOTE_FIELDS)
    return {
        **_read_note(reader, given, path),
        "evidence": reader.string(given["evidence"], f"{path}.evidence"),
        "source": reader.string(given["source"], f"{path}.source"),
    }


def _read_note(reader: FieldReader, given: Mapping[str, Any], path: str) -> Note:
    site = _read_site(reader, given, path)
    text = reader.string(given["note"], f"{path}.note", single_line=True, trimmed=True, maximum=NOTE_MAXIMUM_LENGTH)
    return {"path": site["path"], "line": site["line"], "note": text}


def cited_place(cited: Cited) -> str:
    """Where a finding's `cited` points, as a report and a posted comment name it: `path:line` or `path:line-end`."""
    end = cited.get("end_line", cited["line"])
    return f"{cited['path']}:{cited['line']}" + (f"-{end}" if end != cited["line"] else "")


def cites_elsewhere(finding: Mapping[str, Any]) -> bool:
    """Whether a finding's `cited` names other code than its own anchor line, which a report and a posted comment then
    name; a `cited` of the anchor's own line, or none, adds nothing to the anchor."""
    cited = finding.get("cited")
    if cited is None:
        return False
    same_line = cited.get("end_line", cited["line"]) == cited["line"]
    return not (cited["path"] == finding["path"] and cited["line"] == finding["line"] and same_line)


def read_analyzer(reader: FieldReader, value: object, path: str) -> Analyzer:
    """A finding's analyzer coverage. Tool and rule are single tokens, so a report line can name them unquoted, and a
    custom candidate's rule is a pattern name."""
    analyzer = reader.json_object(value, path, required=ANALYZER_FIELDS)
    coverage = reader.one_of(analyzer["coverage"], f"{path}.coverage", ANALYZER_COVERAGES)
    for field in ("tool", "rule"):
        name = reader.string(analyzer[field], f"{path}.{field}")
        if not ANALYZER_NAME.fullmatch(name):
            raise reader.fail(f"{path}.{field}", ANALYZER_NAME_KIND, reader.describe(name))
    rule = analyzer["rule"]
    if coverage == "custom-candidate" and not (
        len(rule) <= CUSTOM_RULE_MAXIMUM_LENGTH and CUSTOM_RULE.fullmatch(rule) is not None
    ):
        raise reader.fail(f"{path}.rule", CUSTOM_RULE_KIND, reader.describe(rule))
    return cast(Analyzer, analyzer)


# A re-review asks for one of these scopes and runs as `full` or `incremental`. Its record keeps what was asked,
# what ran, why, and how much changed since the version it compared with (null when it could not compare).
RE_REVIEW_SCOPES = ("auto", "full", "incremental")
SCOPE_FIELDS = frozenset(
    {"requested", "used", "reason", "since_version", "files_changed", "files_total", "lines_changed", "lines_total"}
)
PATCH_FIELDS = frozenset({"sha256", "lines"})


def valid_analyzer(value: object) -> bool:
    """Whether a value is analyzer coverage, for a reader that passes over coverage it cannot use."""
    try:
        read_analyzer(READ, value, "analyzer")
    except FieldError:
        return False
    return True


def canonical_json(value: object) -> str:
    return json_writer.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def validate_dispositions(
    dispositions: object,
    key: str,
    expected: set[str],
    label: str,
    *,
    path: str,
    reader: FieldReader = READ,
) -> None:
    """Exactly one well-formed disposition for each expected ID (a prior finding or a review comment). `reader` reads
    them as the format that holds them, at `path`. A mismatch names the expected IDs left out and counts the unknown
    ones, which the writer of the dispositions chose, so none of its text reaches the refusal."""
    actual: set[str] = set()
    for index, disposition in enumerate(reader.array(dispositions, path)):
        item = f"{path}[{index}]"
        reader.json_object(disposition, item, required={key, "disposition", "rationale"})
        identifier = reader.string(disposition[key], f"{item}.{key}")
        if identifier in actual:
            raise RecordError(f"{label} disposition IDs must be unique strings")
        actual.add(identifier)
        reader.one_of(disposition["disposition"], f"{item}.disposition", DISPOSITIONS)
        reader.string(disposition["rationale"], f"{item}.rationale")
    if actual != expected:
        missing = sorted(expected - actual)
        unknown_ids = sorted(actual - expected)
        raise RecordError(f"{label} dispositions mismatch; missing={missing}, unknown={len(unknown_ids)}")


ADAPTER_RESULT_FIELDS = frozenset(
    {
        "protocol_version",
        "repository",
        "pull_number",
        "head_sha",
        "summary",
        "reviewer",
        "status",
        "findings",
        "prior_dispositions",
        "comment_dispositions",
        "ci_dispositions",
        "noted",
        "entries",
        "usage",
    }
)


def validate_adapter_result(
    value: object,
    *,
    expected_repository: str,
    expected_number: int,
    expected_head_sha: str,
    prior_ids: Iterable[str] = (),
    comment_ids: Iterable[str] = (),
    require_comment_dispositions: bool = True,
    prior_severities: dict[str, str] | None = None,
) -> AdapterResult:
    """Validate a reviewer result against its request.

    Every prior finding needs exactly one disposition. So does every open review comment the request listed,
    except that a repository reviewer that predates comment dispositions (require_comment_dispositions=False)
    may omit them all; when it gives any, they must cover every comment exactly once. A finding's `repeats`
    names another finding's candidate key or a prior finding ID (whose severity `prior_severities` gives).

    Every refusal names a finding by its index and quotes no text the result holds, since the pull request under
    review can steer what its reviewer writes and the refusal reaches the orchestrating session.
    """
    prior_ids = list(prior_ids)
    result = _validate_result_envelope(value)
    _validate_result_request(result, expected_repository, expected_number, expected_head_sha)
    _validate_result_metadata(result)
    findings = _validate_result_findings(result.get("findings"))
    _validate_result_dispositions(result, prior_ids, comment_ids, require_comment_dispositions)
    _validate_result_repeats(findings, result.get("prior_dispositions", []), prior_severities or {}, set(prior_ids))
    if "ci_dispositions" in result:
        keys = {finding["candidate_key"] for finding in findings}
        _validate_ci_dispositions(result["ci_dispositions"], "adapter-result.ci_dispositions", keys, None, RESULT)
    if "noted" in result:
        RESULT.array(result["noted"], "adapter-result.noted", partial(read_recorded_note, RESULT))
    if "entries" in result:
        keys = {finding["candidate_key"] for finding in findings}
        read_reviewer_entries(RESULT, result["entries"], "adapter-result.entries", keys)
    RESULT.optional(RESULT.json_object, result.get("usage"), "adapter-result.usage")
    # Every field the shape gives a type was read above.
    return cast(AdapterResult, result)


def _validate_result_envelope(value: object) -> dict[str, Any]:
    """An object of known fields, in the protocol version this module reads."""
    result = RESULT.json_object(value, "adapter-result", optional=ADAPTER_RESULT_FIELDS)
    if RESULT.integer(result.get("protocol_version"), "adapter-result.protocol_version") != ADAPTER_PROTOCOL_VERSION:
        raise RecordError("Unsupported adapter protocol version")
    return result


def _validate_result_request(
    value: dict[str, Any], expected_repository: str, expected_number: int, expected_head_sha: str
) -> None:
    """The result answers the request: the same repository, pull request, and head."""
    repository = RESULT.string(value.get("repository"), "adapter-result.repository")
    try:
        identity = validate_repository_identity(repository)
    except ConfigurationError as exc:  # whose text quotes the name
        raise RecordError("Adapter result repository is not an owner/name identity") from exc
    if identity != expected_repository.lower():
        raise RecordError("Adapter result repository does not match request")
    if RESULT.integer(value.get("pull_number"), "adapter-result.pull_number", minimum=1) != expected_number:
        raise RecordError("Adapter result pull number does not match request")
    if RESULT.hex_digest(value.get("head_sha"), "adapter-result.head_sha", 40, 64) != expected_head_sha:
        raise RecordError("Adapter result head SHA does not match request")


def _validate_result_metadata(value: dict[str, Any]) -> None:
    RESULT.string(value.get("summary"), "adapter-result.summary")
    RESULT.string(value.get("reviewer"), "adapter-result.reviewer")
    RESULT.one_of(value.get("status"), "adapter-result.status", ("complete", "partial", "failed"))


def _validate_result_findings(value: object) -> list[dict[str, Any]]:
    """The findings, each checked in order; the first fault found is the one raised."""
    findings = RESULT.array(value, "adapter-result.findings")
    seen_keys: set[str] = set()
    for index, finding in enumerate(findings):
        _validate_result_finding(finding, f"adapter-result.findings[{index}]", seen_keys)
    return findings


def _validate_result_finding(finding: object, path: str, seen_keys: set[str]) -> None:
    """One finding, at `path`, whose candidate key must not be in `seen_keys`; the key is added to it."""
    finding = RESULT.json_object(finding, path, required=FINDING_FIELDS, optional=OPTIONAL_FINDING_FIELDS)
    key = RESULT.string(finding["candidate_key"], f"{path}.candidate_key")
    if key in seen_keys:
        raise RecordError("Adapter candidate keys must be unique non-empty strings")
    seen_keys.add(key)
    if "title" in finding:
        read_title(RESULT, finding["title"], f"{path}.title")
    if "analyzer" in finding:
        read_analyzer(RESULT, finding["analyzer"], f"{path}.analyzer")
    if "cited" in finding:
        read_cited(RESULT, finding["cited"], f"{path}.cited")
    RESULT.one_of(finding["severity"], f"{path}.severity", SEVERITIES)
    for field in ("category", "path", "body", "evidence", "source"):
        _read_finding_text(finding, field, path, RESULT)
    if not safe_repository_path(finding["path"]):
        raise RecordError(f"{path}.path must be a safe repository-relative path")
    RESULT.integer(finding["line"], f"{path}.line", minimum=1)


def _validate_result_dispositions(
    value: dict[str, Any], prior_ids: list[str], comment_ids: Iterable[str], require_comment_dispositions: bool
) -> None:
    """One disposition per prior finding, then the comment dispositions when given or required."""
    validate_dispositions(
        value.get("prior_dispositions", []),
        "finding_id",
        set(prior_ids),
        "Prior",
        path="adapter-result.prior_dispositions",
        reader=RESULT,
    )
    expected_comments = set(comment_ids)
    if "comment_dispositions" in value or (expected_comments and require_comment_dispositions):
        validate_dispositions(
            value.get("comment_dispositions", []),
            "comment_id",
            expected_comments,
            "Comment",
            path="adapter-result.comment_dispositions",
            reader=RESULT,
        )


def _validate_result_repeats(
    findings: list[dict[str, Any]],
    dispositions: list[dict[str, Any]],
    prior_severities: dict[str, str],
    prior_ids: set[str],
) -> None:
    """Each `repeats` names one finding by its candidate key or prior finding ID, as validate_repeat requires."""
    keys = {finding["candidate_key"]: finding for finding in findings}
    judged = {disposition["finding_id"]: disposition["disposition"] for disposition in dispositions}
    for index, finding in enumerate(findings):
        if "repeats" not in finding:
            continue
        target = RESULT.string(finding["repeats"], f"adapter-result.findings[{index}].repeats")
        linked = keys.get(target)
        # A finding that names its own key is refused for repeating itself, ahead of the key being ambiguous.
        if linked is not None and linked is not finding and target in prior_ids:
            raise RecordError(
                f"Finding {index}.repeats is ambiguous: it names both a candidate key and a prior finding ID"
            )
        if linked is None and target not in prior_ids:
            raise RecordError(f"Finding {index} repeats an unknown finding")
        validate_repeat(index, finding, linked, judged, prior_severities)


def validate_repeat(
    label: object,
    finding: dict[str, Any],
    linked: dict[str, Any] | None,
    judged: dict[str, str],
    prior_severities: dict[str, str],
) -> None:
    """One reviewer finding's `repeats` link, once its reference is resolved: `linked` is the finding of the same
    result it names, or None for a prior finding ID. A finding of the result must be another one and not itself a
    repeat; a prior finding must have been judged still present, at least in part, and have a known severity; either
    must be at least as severe. `label` names the finding in the message, and the target is named only by its position
    in the result: a prior finding's ID is the writer's text, so none is quoted."""
    target = finding["repeats"]
    if linked is not None:
        if linked is finding:
            raise RecordError(f"Finding {label} cannot repeat itself")
        if "repeats" in linked:
            what = f"finding {target}" if type(target) is int else "that finding"
            raise RecordError(f"Finding {label} repeats a repeat: link it to what {what} repeats instead")
        severity = linked["severity"]
    else:
        if judged.get(target) not in OPEN_DISPOSITIONS:
            raise RecordError(
                f"Finding {label} repeats a prior finding whose disposition must be still_present or "
                "partially_addressed"
            )
        severity = prior_severities.get(target)
        if severity not in SEVERITY_RANK:
            raise RecordError(f"Finding {label} repeats a prior finding whose severity is unknown")
    if SEVERITY_RANK[severity] < SEVERITY_RANK[finding["severity"]]:
        named = f"finding: {target}" if type(target) is int else "finding" if linked is not None else "prior finding"
        raise RecordError(f"Finding {label} repeats a less severe {named}")


def assign_finding_ids(findings: Iterable[AdapterFinding]) -> list[tuple[str, AdapterFinding]]:
    """Copies of a reviewer's findings in report order, each with the ID its record gives it."""
    ordered = sorted(
        (copy.deepcopy(item) for item in findings),
        key=lambda item: (item["path"].casefold(), item["line"], item["candidate_key"]),
    )
    return [(f"F{index:03d}", finding) for index, finding in enumerate(ordered, start=1)]


def _record_finding(identifier: str, finding: AdapterFinding, identifiers: dict[str, str], version: int) -> Finding:
    """A reviewer's finding as its record holds it: numbered `identifier`, with its `repeats` resolved to the finding of
    this review whose candidate key it names (`identifiers` gives each one's ID) or to a prior ledger entry."""
    recorded: Finding = {
        "id": identifier,
        "candidate_key": finding["candidate_key"],
        "severity": finding["severity"],
        "category": finding["category"],
        "path": finding["path"],
        "line": finding["line"],
        "body": finding["body"],
        "evidence": finding["evidence"],
        "source": finding["source"],
    }
    if "title" in finding:
        recorded["title"] = finding["title"]
    if "analyzer" in finding:
        recorded["analyzer"] = finding["analyzer"]
    if "cited" in finding:
        recorded["cited"] = finding["cited"]
    if "location" in finding:
        recorded["location"] = finding["location"]
    if "repeats" in finding:
        target = finding["repeats"]
        prior = LEDGER_ID.fullmatch(target)
        unknown = RecordError(f"Finding {identifier} repeats an unknown finding")
        if target in identifiers:
            recorded["repeats"] = {"version": version, "id": identifiers[target]}
        elif prior is not None:
            recorded["repeats"] = {"version": whole_number.read(prior.group(1), unknown), "id": prior.group(2)}
        else:
            raise unknown
    return recorded


def _unlink_other_categories(findings: list[Finding], prior_ledger: list[LedgerEntry], version: int) -> None:
    """Drop each `repeats` link to a finding of another category, letter case aside, so the finding opens an entry of
    its own. A repeat is the same defect, with the same cause, as the finding it names, which one of another kind is
    not, and a wrong link hides the new defect in the old entry, to close with it. Location is no test: a repeat may be
    the same defect at another place. A link to no known finding is left for the ledger to refuse."""
    categories = {(entry["version"], entry["id"]): entry["category"] for entry in prior_ledger}
    categories.update(((version, finding["id"]), finding["category"]) for finding in findings)
    for finding in findings:
        if "repeats" not in finding:
            continue
        target = categories.get((finding["repeats"]["version"], finding["repeats"]["id"]))
        if target is not None and target.casefold() != finding["category"].casefold():
            del finding["repeats"]


def _without_repeats(finding: Finding) -> Finding:
    """A finding with no `repeats` link."""
    unlinked = copy.copy(finding)
    unlinked.pop("repeats", None)
    return unlinked


def _reference(entry: LedgerEntry) -> FindingReference:
    """The finding that opened a ledger entry."""
    return {"version": entry["version"], "id": entry["id"]}


def ledger_id(version: int, identifier: str) -> str:
    """A ledger entry's ID, `v<version>:<finding ID>`: the prior-finding ID a re-review disposes."""
    return f"v{version}:{identifier}"


def display_id(version: int, identifier: str) -> str:
    """A finding's ID as reports show it, `v1 F001`, since finding IDs restart in every review."""
    return f"v{version} {identifier}"


def ledger_display_id(entry_id: str) -> str:
    """A ledger entry's ID, as `ledger_id` writes it, in the form `display_id` gives."""
    version, identifier = entry_id.removeprefix("v").split(":", 1)
    return display_id(int(version), identifier)


def finding_reference(repository: str, pull: int, version: int, identifier: str) -> str:
    """The one reference to a finding across reviews, `owner/repo#12 v1 F001`, its repository lowercased as GitHub
    compares it."""
    return f"{repository.lower()}#{pull} {display_id(version, identifier)}"


SOURCE_SEPARATOR = " + "


def joined_source(sources: Iterable[str]) -> str:
    """A merged finding's `source`: the reviewers that raised it, in order, as `source_parts` reads them back."""
    return SOURCE_SEPARATOR.join(sources)


def source_parts(source: str) -> list[str]:
    """The reviewers a finding's `source` names, as `joined_source` joins them: each part trimmed and named once, in
    order, with an empty part dropped."""
    return list(dict.fromkeys(part.strip() for part in source.split(SOURCE_SEPARATOR) if part.strip()))


def _entry_key(entry: LedgerEntry) -> tuple[int, int]:
    return entry["version"], int(entry["id"][1:])


def entry_state(entry: LedgerEntry) -> tuple[LedgerState, int]:
    """An entry's state and the version that last judged it. Raising or repeating the finding judges it open;
    otherwise its latest disposition decides."""
    raised = [entry["version"], *(repeat["version"] for repeat in entry["repeats"])]
    latest = max([*raised, *(item["version"] for item in entry["dispositions"])])
    if latest in raised:
        return "open", latest
    return LEDGER_STATES[entry["dispositions"][-1]["disposition"]], latest


def extend_ledger(
    prior_ledger: Iterable[LedgerEntry],
    *,
    version: int,
    findings: Iterable[Finding],
    prior_dispositions: Iterable[LedgerDisposition],
) -> list[LedgerEntry]:
    """The ledger after a review: each disposition judges its entry, each finding without `repeats` opens an
    entry, and each repeat joins the entry of the finding it repeats."""
    ledger = copy.deepcopy(list(prior_ledger))
    entries = {ledger_id(entry["version"], entry["id"]): entry for entry in ledger}
    for disposition in prior_dispositions:
        judged = entries.get(disposition["finding_id"])
        if judged is None:
            raise RecordError(f"Prior disposition {disposition['finding_id']} names no ledger entry")
        judged["dispositions"].append({"version": version, "disposition": disposition["disposition"]})
    findings = list(findings)
    for finding in findings:
        if "repeats" not in finding:
            opened: LedgerEntry = {
                "version": version,
                "id": finding["id"],
                "severity": finding["severity"],
                "category": finding["category"],
                "state": "open",
                "judged_in": version,
                "dispositions": [],
                "repeats": [],
            }
            ledger.append(opened)
            entries[ledger_id(version, finding["id"])] = opened
    for finding in findings:
        if "repeats" in finding:
            holder = entries.get(ledger_id(finding["repeats"]["version"], finding["repeats"]["id"]))
            if holder is None:
                raise RecordError(f"Finding {finding['id']} repeats a finding with no ledger entry")
            holder["repeats"].append({"version": version, "id": finding["id"]})
    for entry in ledger:
        entry["state"], entry["judged_in"] = entry_state(entry)
    return sorted(ledger, key=_entry_key)


def _legacy_ledger(base: list[LedgerEntry], record: ReviewRecord, compared: int) -> list[LedgerEntry]:
    """The ledger of a re-review recorded before ledgers. Its dispositions name bare finding IDs of the version it
    compared with; an ID that names no entry there is skipped. Its findings carry no links."""
    holders: dict[tuple[int, str], str] = {}
    for entry in base:
        for occurrence in (_reference(entry), *entry["repeats"]):
            holders[(occurrence["version"], occurrence["id"])] = ledger_id(entry["version"], entry["id"])
    dispositions: dict[str, LedgerDisposition] = {}
    for disposition in record["prior_dispositions"]:
        holder = holders.get((compared, disposition["finding_id"]))
        if holder is not None:
            dispositions.setdefault(holder, {"finding_id": holder, "disposition": disposition["disposition"]})
    findings = [_without_repeats(finding) for finding in record["findings"]]
    return extend_ledger(
        base, version=record["review"]["version"], findings=findings, prior_dispositions=dispositions.values()
    )


def ledger_history(records: Iterable[ReviewRecord]) -> dict[int, list[LedgerEntry]]:
    """Each version's ledger for one pull request's validated records: the ledger a record stores, or for a record
    written before ledgers, one computed from its findings and dispositions. An initial review starts afresh."""
    history: dict[int, list[LedgerEntry]] = {}
    previous: int | None = None
    for record in sorted(records, key=lambda item: item["review"]["version"]):
        review = record["review"]
        if "ledger" in record:
            ledger = copy.deepcopy(record["ledger"])
        elif review["mode"] == "initial" or previous is None:
            ledger = _legacy_ledger([], record, 0)
        else:
            scope = review.get("scope")
            ledger = _legacy_ledger(history[previous], record, scope["since_version"] if scope else previous)
        history[review["version"]] = ledger
        previous = review["version"]
    return history


def _raised_by(entry: LedgerEntry, by_version: Mapping[int, ReviewRecord]) -> list[str]:
    """The reviewers that raised an entry's finding, at first or in a repeat, in the order they did, as the records
    given hold them."""
    places = [_reference(entry), *entry["repeats"]]
    raised = [
        source_parts(finding["source"])
        for place in places
        if place["version"] in by_version
        for finding in by_version[place["version"]]["findings"]
        if finding["id"] == place["id"]
    ]
    return list(dict.fromkeys(reviewer for reviewers in raised for reviewer in reviewers))


def carried_findings(records: Iterable[ReviewRecord], flags: Iterable[dict[str, Any]] = ()) -> list[CarriedFinding]:
    """The prior findings a re-review disposes: every open or unverified entry of the latest ledger, where it was
    last reported. A finding a review only judged stays here until a review closes it. An entry with flags in the
    flag store (`flags`) carries each one's ID, category, and rationale, so the reviewer can weigh it, when the flag
    names its review by the archived record's hash, as the verdict reads it: one left from an archive that started
    again, whose finding IDs now name other findings, or one that names no review, reaches no reviewer."""
    records = list(records)
    if not records:
        return []
    history = ledger_history(records)
    by_version: dict[int, ReviewRecord] = {record["review"]["version"]: record for record in records}
    latest = by_version[max(history)]
    reviews = review_hashes(records)
    anchored = [flag for flag in flags if flag_anchored(flag, reviews)]
    flagged = flagged_entries(history[max(history)], anchored, latest["repository"], latest["pull_request"]["number"])
    carried: list[CarriedFinding] = []
    for entry in history[max(history)]:
        if entry["state"] == "closed":
            continue
        where = entry["repeats"][-1] if entry["repeats"] else _reference(entry)
        raised = by_version.get(where["version"])
        finding = next(
            (item for item in (raised["findings"] if raised is not None else []) if item["id"] == where["id"]),
            None,
        )
        if finding is None:
            raise RecordError(f"Review v{where['version']} with finding {where['id']} is missing from the archive")
        identifier = ledger_id(entry["version"], entry["id"])
        flags_on: list[CarriedFlag] = [
            {"id": flag["id"], "category": flag["category"], "rationale": flag["body"]}
            for flag in flagged.get(identifier, [])
        ]
        # A title comes before the body, so it is written in its place and dropped when the finding has none.
        item: CarriedFinding = {
            "id": identifier,
            "severity": entry["severity"],
            "category": entry["category"],
            "path": finding["path"],
            "line": finding["line"],
            "title": finding.get("title", ""),
            "body": finding["body"],
            "sources": _raised_by(entry, by_version),
        }
        if "title" not in finding:
            del item["title"]
        # The code it is about, which a re-review judges it at, though it is still routed by its anchor's file.
        if "cited" in finding:
            item["cited"] = finding["cited"]
        if flags_on:
            item["flags"] = flags_on
        carried.append(item)
    return carried


def ledger_summary(ledger: Iterable[LedgerEntry], version: int) -> dict[str, Any]:
    """Open entries by severity, the repeats of them that version reported (each linked to the entry it repeats and
    never counted as one), unverified entries by severity, which the verdict counts beside the open ones, entries
    addressed, the earliest version an open entry dates from, and the version whose ledger this is. A repeat always
    reopens its entry, so an unverified entry has none from that version. For a record written before ledgers, pass
    the ledger `ledger_history` computes: such a re-review's counts cover only the findings it raised, not a prior one
    it judged still present."""
    opened = dict.fromkeys(sorted(SEVERITIES), 0)
    unverified = dict.fromkeys(sorted(SEVERITIES), 0)
    repeats = 0
    addressed = 0
    since: int | None = None
    for entry in ledger:
        if entry["state"] == "open":
            opened[entry["severity"]] += 1
            repeats += sum(repeat["version"] == version for repeat in entry["repeats"])
            since = entry["version"] if since is None else min(since, entry["version"])
        elif entry["state"] == "unverified":
            unverified[entry["severity"]] += 1
        elif entry["dispositions"][-1]["disposition"] == "addressed":  # a closed entry
            addressed += 1
    return {
        "open": opened,
        "repeats": repeats,
        "unverified": unverified,
        "addressed": addressed,
        "since": since,
        "version": version,
    }


def flagged_entries(
    ledger: Iterable[LedgerEntry], flags: Iterable[dict[str, Any]], repository: str, number: int
) -> dict[str, list[dict[str, Any]]]:
    """The flags naming each ledger entry's findings, keyed by ledger ID: a flag names the finding where the entry
    first appeared or one of its repeats, by review version and finding ID. A resolved flag still counts, because
    resolving one records that the improvement was handled, not that the finding stood."""
    holders: dict[tuple[int, str], str] = {}
    for entry in ledger:
        for occurrence in (_reference(entry), *entry["repeats"]):
            holders[(occurrence["version"], occurrence["id"])] = ledger_id(entry["version"], entry["id"])
    flagged: dict[str, list[dict[str, Any]]] = {}
    for flag in flags:
        if (flag["repository"] or "").lower() != repository.lower() or flag["pull_number"] != number:
            continue
        holder = holders.get((flag["review_version"], flag["finding_id"]))
        if holder is not None:
            flagged.setdefault(holder, []).append(flag)
    return flagged


def review_hashes(records: Iterable[ReviewRecord]) -> dict[int, str]:
    """The payload hash of each review record, by its review version: what a flag names its review by."""
    return {record["review"]["version"]: payload_hash(record) for record in records}


def flag_anchored(flag: dict[str, Any], reviews: Mapping[int, str]) -> bool:
    """Whether the flag names its review by the payload hash of the record the archive holds for that version
    (`review_hashes`), so a flag left from an archive that started again, whose finding IDs now name other findings,
    or one written before flags named their review so, sets nothing aside and is tied to no finding. Every reader
    that ties a flag to a finding asks it: the verdict, a re-review's carried findings, the pull request dashboard's
    flagged count, and review-insights' links."""
    named = flag.get("review_sha256")
    return named is not None and reviews.get(flag["review_version"]) == named


def set_aside_entries(
    ledger: Iterable[LedgerEntry],
    flags: Iterable[dict[str, Any]],
    repository: str,
    number: int,
    reviews: Mapping[int, str],
) -> dict[str, list[str]]:
    """The open or unverified ledger entries flags set aside from the verdict, keyed by ledger ID, each with the IDs of
    those flags in order. A flag sets aside the entry `flagged_entries` ties it to, through the lineage of the entry's
    first finding and its repeats, when its category is one of SET_ASIDE_CATEGORIES exactly and its `review_sha256` is
    the payload hash `reviews` gives the review it names; resolved or not, as there. A flag the lineage ties to no
    entry, one of any other category, one whose review is not the archived one, and one on a closed entry set nothing
    aside."""
    ledger = list(ledger)
    flagged = flagged_entries(ledger, flags, repository, number)
    set_aside: dict[str, list[str]] = {}
    for entry in ledger:
        identifier = ledger_id(entry["version"], entry["id"])
        wrong = sorted(
            flag["id"]
            for flag in flagged.get(identifier, [])
            if flag["category"] in SET_ASIDE_CATEGORIES and flag_anchored(flag, reviews)
        )
        if entry["state"] in COUNTED_STATES and wrong:
            set_aside[identifier] = wrong
    return set_aside


def _requests_changes(severities: list[Severity], policy: VerdictPolicy) -> bool:
    """Whether counted entries of these severities request changes under the policy."""
    if any(severity in policy.request_changes_for for severity in severities):
        return True
    return severities.count("SHOULD_FIX") >= policy.should_fix_threshold


def calculate_verdict(
    ledger: Iterable[LedgerEntry],
    policy: VerdictPolicy,
    unavailable_sources: Iterable[str] = (),
    *,
    set_aside: Collection[str] = frozenset(),
    unread_diff: bool = False,
) -> Verdict:
    """CHANGES_REQUESTED when the ledger entries no review has closed, its open and unverified ones (COUNTED_STATES),
    require it, counting none whose ledger ID is in `set_aside`; else INCOMPLETE when changed source could not be
    reviewed in full, or, with `unread_diff`, a reviewer did not read all of its diff; else APPROVED_WITH_FLAGGED when
    the entries set aside would have required changes; else APPROVED. A blocking finding is never hidden by a coverage
    gap, and a flag never makes a plain approval. A finding carried from an earlier review counts until a review
    closes it, one a review could not verify included, and a linked repeat counts once, as its entry."""
    unclosed = [entry for entry in ledger if entry["state"] in COUNTED_STATES]
    counted = [
        entry["severity"]
        for entry in unclosed
        if not set_aside or ledger_id(entry["version"], entry["id"]) not in set_aside
    ]
    if _requests_changes(counted, policy):
        return "CHANGES_REQUESTED"
    if list(unavailable_sources) or unread_diff:
        return "INCOMPLETE"
    if _requests_changes([entry["severity"] for entry in unclosed], policy):
        return "APPROVED_WITH_FLAGGED"
    return "APPROVED"


def build_record(
    request: dict[str, Any],
    adapter_result: AdapterResult,
    *,
    version: int,
    policy: dict[str, Any],
    reviewed_at: str | None = None,
    prior_ledger: Iterable[LedgerEntry] | None = None,
    flags: Iterable[dict[str, Any]] = (),
    reviews: Mapping[int, str] | None = None,
) -> ReviewRecord:
    """A review record. A re-review passes the latest record's ledger as `prior_ledger`, which this review's
    dispositions judge and its findings extend; an initial review starts a fresh ledger. `flags` are the flag store's
    flags, and `reviews` the payload hash of each earlier record of the pull request by version (`review_hashes`): the
    open or unverified entries flags set aside (`set_aside_entries`) are not counted by the verdict, and the record
    lists them as `review.flagged`."""
    numbered = assign_finding_ids(adapter_result["findings"])
    identifiers = {finding["candidate_key"]: identifier for identifier, finding in numbered}
    findings = [_record_finding(identifier, finding, identifiers, version) for identifier, finding in numbered]
    prior_ledger = list(prior_ledger or [])
    _unlink_other_categories(findings, prior_ledger, version)
    ledger = extend_ledger(
        prior_ledger,
        version=version,
        findings=findings,
        prior_dispositions=adapter_result.get("prior_dispositions", []),
    )
    counts = {severity: sum(item["severity"] == severity for item in findings) for severity in sorted(SEVERITIES)}
    unavailable = sorted(request.get("unavailable_sources", []))
    set_aside = set_aside_entries(ledger, flags, request["repository"], request["pull_number"], reviews or {})
    adapter: Adapter = {
        "name": request["adapter"]["name"],
        "protocol_version": ADAPTER_PROTOCOL_VERSION,
        "scope": request["adapter"]["scope"],
        "source_commit": request["adapter"].get("source_commit"),
        "source_hashes": request["adapter"].get("source_hashes", {}),
        "reviewer": adapter_result["reviewer"],
        "status": adapter_result["status"],
        "usage": adapter_result.get("usage"),
    }
    # Absent from runs prepared before the source was recorded.
    if "source" in request["adapter"]:
        adapter["source"] = request["adapter"]["source"]
    if "source_root" in request["adapter"]:
        adapter["source_root"] = request["adapter"]["source_root"]
    record: ReviewRecord = {
        "schema_version": RECORD_SCHEMA_VERSION,
        "repository": request["repository"],
        "pull_request": {
            "number": request["pull_number"],
            "url": request["pull_url"],
            "title": request["title"],
            "base_ref": request["base_ref"],
            "base_sha": request["base_sha"],
            "head_sha": request["head_sha"],
        },
        "review": {
            "version": version,
            "mode": request["mode"],
            "reviewed_at": reviewed_at or datetime.now(UTC).isoformat(),
            "summary": adapter_result["summary"],
            "verdict": calculate_verdict(
                ledger,
                verdict_policy(policy),
                unavailable,
                set_aside=set_aside,
                unread_diff=bool(partial_diff_readers(request.get("reviewers") or [])),
            ),
            "counts": counts,
            "adapter": adapter,
        },
        "findings": findings,
        "prior_dispositions": copy.deepcopy(adapter_result.get("prior_dispositions", [])),
        # Always written, so a record without it is one from before reviewers could note.
        "noted": copy.deepcopy(adapter_result.get("noted", [])),
        "ledger": ledger,
    }
    if request.get("head_ref"):
        record["pull_request"]["head_ref"] = request["head_ref"]
    if request.get("body_characters") is not None:
        record["pull_request"]["body_characters"] = request["body_characters"]
        record["pull_request"]["body_given"] = request["body_given"]
    if request.get("ci") is not None:
        record["pull_request"]["ci"] = copy.deepcopy(request["ci"])
    if adapter_result.get("ci_dispositions"):
        record["ci_dispositions"] = _record_ci_dispositions(adapter_result["ci_dispositions"], identifiers)
    if adapter_result.get("entries"):
        record["entries"] = _record_entries(adapter_result["entries"], identifiers)
    if request.get("closing_issues") is not None:
        closing = request["closing_issues"]
        record["pull_request"]["closing_issues"] = {
            "total": closing["total"],
            "issues": copy.deepcopy(closing["issues"]),
        }
    _add_review_fields(record["review"], request, set_aside)
    if adapter_result.get("comment_dispositions"):
        record["github_comments"] = [_comment(comment) for comment in request.get("github_comments", [])]
        record["comment_dispositions"] = copy.deepcopy(adapter_result["comment_dispositions"])
    return record


def _add_review_fields(review: Review, request: dict[str, Any], set_aside: dict[str, list[str]]) -> None:
    """The review's optional fields, each only when the request, or the entries the verdict set aside, give one."""
    coverage = _record_coverage(request)
    if coverage is not None:
        review["coverage"] = coverage
    if request.get("reviewers"):
        review["reviewers"] = copy.deepcopy(request["reviewers"])
    if request.get("patches"):
        review["patches"] = copy.deepcopy(request["patches"])
    if request.get("scope"):
        review["scope"] = copy.deepcopy(request["scope"])
    if request.get("dispatch"):
        review["dispatch"] = request["dispatch"]
    if request.get("runtime"):
        review["runtime"] = request["runtime"]
    if request.get("snapshot"):
        review["snapshot"] = copy.deepcopy(request["snapshot"])
    if set_aside:
        review["flagged"] = set_aside


def _record_ci_dispositions(accounts: list[CiDisposition], identifiers: dict[str, str]) -> list[CiDisposition]:
    """The reviewers' accounts of failing checks as the record keeps them: each reported one naming the record's
    ID of the finding whose candidate key the result named."""
    kept: list[CiDisposition] = []
    for account in accounts:
        entry: CiDisposition = {
            "check": account["check"],
            "reviewer": account["reviewer"],
            "disposition": account["disposition"],
        }
        if "finding" in account:
            entry["finding"] = identifiers[account["finding"]]
        if "rationale" in account:
            entry["rationale"] = account["rationale"]
        kept.append(entry)
    return kept


def _record_entries(reviewers: list[ReviewerEntries], identifiers: dict[str, str]) -> list[ReviewerEntries]:
    """The reviewers' entries as the record keeps them, each reported answer naming the record's ID of its finding."""
    kept = copy.deepcopy(reviewers)
    for reviewer in kept:
        for answer in reviewer["answers"]:
            if "finding" in answer:
                answer["finding"] = identifiers[answer["finding"]]
    return kept


def _comment(comment: dict[str, Any]) -> Comment:
    """An open review comment as a record holds it: COMMENT_FIELDS, from the comment the request listed."""
    return {
        "id": comment["id"],
        "author": comment["author"],
        "path": comment["path"],
        "line": comment["line"],
        "outdated": comment["outdated"],
        "body": comment["body"],
        "url": comment["url"],
    }


def _record_coverage(request: dict[str, Any]) -> Coverage | None:
    """The record's coverage, or None when none of its lists has a file."""
    unavailable = sorted(request.get("unavailable_sources", []))
    uncovered = sorted(request.get("uncovered_files", []))
    unreviewed = dict(sorted(request.get("unreviewed_files", {}).items()))
    documents = sorted(request.get("documents_without_reviewer", []))
    if not (unavailable or uncovered or unreviewed or documents):
        return None
    coverage: Coverage = {"unavailable_sources": unavailable}
    if reasons := request.get("unavailable_reasons"):
        coverage["unavailable_reasons"] = dict(sorted(reasons.items()))
    if uncovered:
        # Files no specialist covers, which the reviewer manifest left unreviewed. A deliberate opt-out, so they do
        # not make the review INCOMPLETE.
        coverage["uncovered_files"] = uncovered
    if unreviewed:
        # Binary files of a type the review does not read, with the suffix that matched; they do not make the review
        # INCOMPLETE either.
        coverage["unreviewed_files"] = unreviewed
    if documents:
        # Documents a repository's own entrypoint reviewer was given and no document reviewer; they do not make the
        # review INCOMPLETE either.
        coverage["documents_without_reviewer"] = documents
    return coverage


def _unavailable_text(coverage: Coverage) -> str:
    """The unavailable sources as the report names them, those of one reason together before its phrase, or the names
    alone in a record written before the reasons were."""
    reasons = coverage.get("unavailable_reasons")
    if reasons is None:
        return ", ".join(code_span(path) for path in coverage["unavailable_sources"])
    return "; ".join(
        f"{', '.join(code_span(path) for path in named)} ({gap.phrase})"
        for reason, gap in COVERAGE_GAPS.items()
        if (named := [path for path in coverage["unavailable_sources"] if reasons[path] == reason])
    )


def _size(count: int) -> str:
    """A byte count as `512 B`, `3.4 KiB`, or `204.0 MiB`."""
    if count < 1024:
        return f"{count} B"
    if count < 1024 * 1024:
        return f"{count / 1024:.1f} KiB"
    return f"{count / 2**20:.1f} MiB"


def _files_read(reviewer: ReviewerRun) -> str:
    """A reviewer's distinct snapshot files read and their size, `unknown` when no guard counted them, or `-` in a
    record written before reads were counted."""
    if "files_read" not in reviewer:
        return "-"
    files_read, bytes_read = reviewer["files_read"], reviewer.get("bytes_read")
    if files_read is None or bytes_read is None:
        return "unknown"
    return f"{files_read} ({_size(bytes_read)})"


def _searches(reviewer: ReviewerRun) -> str:
    """A reviewer's searches of the snapshot, `unknown` when they were not counted, or `-` in a record written
    before searches were counted."""
    if "searches" not in reviewer:
        return "-"
    return "unknown" if reviewer["searches"] is None else str(reviewer["searches"])


def _unread_source(review: Review, threshold: int | None) -> list[str]:
    """The note naming each reviewer that read no file of the source snapshot, on a change of any size, each with its
    searches of it: a search shows matching lines, not a file read, so a reviewer that only searched is named too, and
    one whose searches were not counted says so. A small change is no reason to skip reading, so `threshold` only
    words the note, calling a change of at most that many lines small; it never withholds it. A change that adds or
    removes no line, as a binary, rename, or mode change does, is noted as such rather than as a 0-line change. A count
    of files read that was not measured is unknown, so it gives no note; nor does a reviewer that only gave
    dispositions, which reviews nothing new; nor a record without patches, whose size is not known."""
    patches = review.get("patches")
    if patches is None:
        return []
    changed = sum(patch["lines"] for patch in patches.values())
    unread = [
        code_span(reviewer["id"]) + _searched(reviewer.get("searches"))
        for reviewer in review.get("reviewers", [])
        if not reviewer["dispositions_only"] and reviewer.get("files_read") == 0
    ]
    if not unread:
        return []
    if changed == 0:
        change = "this change, which adds or removes no line"
    else:
        change = f"this {'small ' if threshold is not None and changed <= threshold else ''}{changed}-line change"
    return [
        f"> **No source read:** {'reviewer' if len(unread) == 1 else 'reviewers'} {', '.join(unread)} read no file of "
        f"the source beyond the diff of {change}.",
        "",
    ]


def _unattested(review: Review) -> bool:
    """Whether nothing in the run attests the record's dispatch: its reviewers were dispatched, not worked inline, on a
    runtime where no reviewer guard held them, so nothing shows that a reviewer, rather than the orchestrating session,
    wrote each result. A record written before its runtime was recorded claims neither."""
    if "runtime" not in review or review.get("dispatch", "inline") == "inline":
        return False
    return not guard_runs(review["runtime"], review["dispatch"])


def _dispatch_notes(review: Review) -> list[str]:
    """The note saying the record's dispatch is not attested, when `_unattested` says so."""
    if not _unattested(review):
        return []
    return [
        f"> **Dispatch not attested:** no reviewer guard ran on {review['runtime']}, so nothing in the run shows "
        "that a reviewer, rather than the orchestrating session, wrote each result.",
        "",
    ]


def _diff_notes(review: Review) -> list[str]:
    """The notes naming each reviewer that did not read all of its diff, with the lines it left, and each whose reads
    of its diff no reviewer guard counted. A reviewer that only gave dispositions reviews nothing new, so it is in
    neither; a record written before diffs were counted gives neither."""
    reviewers = review.get("reviewers", [])
    lines: list[str] = []
    partial = partial_diff_readers(reviewers)
    if partial:
        named = [_partial_diff(reviewer["id"], reviewer["diff_read"]) for reviewer in partial]
        lines += [f"> **Diff not read in full:** {'; '.join(named)}.", ""]
    uncounted = [code_span(reviewer["id"]) for reviewer in uncounted_diff_readers(reviewers)]
    if uncounted:
        one = len(uncounted) == 1
        lines += [
            f"> **Diff read not counted:** no reviewer guard counted what {'reviewer' if one else 'reviewers'} "
            f"{', '.join(uncounted)} read of {'its' if one else 'their'} diff, so whether "
            f"{'it' if one else 'they'} read all of it is not known.",
            "",
        ]
    return lines


def _partial_diff(identity: str, diff: DiffRead) -> str:
    """One reviewer as the Diff not read in full note names it."""
    unread = unread_lines(diff["unread"])
    said = f"{code_span(identity)} read {diff['read']} of its {diff['lines']} diff lines, not {unread}"
    if diff.get("mismatched"):
        said += " (a Read numbered its diff with another line count, so that read could not be counted)"
    return said


def _searched(searches: int | None) -> str:
    """What the No source read note says beside a reviewer of its searches: nothing for none."""
    if searches is None:
        return " (searches not counted)"
    if searches == 0:
        return ""
    return f" ({searches} {'search' if searches == 1 else 'searches'})"


def snapshot_seconds(seconds: dict[str, float]) -> dict[str, float]:
    """Each phase's seconds as a review records them: to a tenth of a second, and never below zero."""
    return {phase: round(max(seconds[phase], 0.0), 1) for phase in SNAPSHOT_PHASES}


def describe_snapshot(snapshot: Snapshot) -> str:
    """A review's source snapshot in one line: its source, size, the paths it left out by reason, and the seconds of
    each phase of prepare."""
    seconds = ", ".join(f"{phase} {snapshot['seconds'][phase]:.1f}s" for phase in SNAPSHOT_PHASES)
    excluded = snapshot.get("excluded") or {}
    left_out = (
        " (excluded: " + ", ".join(f"{reason} {count:,}" for reason, count in excluded.items()) + ")"
        if excluded
        else ""
    )
    return f"{snapshot['source']}: {snapshot['files']:,} files, {_size(snapshot['bytes'])}{left_out}; {seconds}"


def describe_measured_with(measured: MeasuredWith) -> str:
    """Which copy of audit-skill and the core modules it imports a suite condition measured with, and whether the
    snapshot's own copies match it, naming each that differs; a match is said, never left to silence."""
    if not measured["differs"]:
        return f"the {measured['copy']} audit-skill and the core modules it imports, which match the snapshot's copies"
    return (
        f"the {measured['copy']} audit-skill and the core modules it imports; the snapshot's copies differ: "
        + listed_names(measured["differs"])
    )


def describe_reviewer_source(adapter: Adapter) -> str:
    """Where the reviewer that ran came from, in one line, from a record's adapter that names its source."""
    commit = code_span(str(adapter["source_commit"])[:12])
    return {
        "generic": "the suite's generic reviewer",
        "trusted-ref": f"the configured trusted ref, at {commit}",
        "reviewer-root": f"the configured trusted ref of {code_span(adapter.get('source_root', ''))}, at {commit}",
        "base": f"the pull request's base, {commit}",
        "default-branch": f"the default branch's tip, {commit}, because the base predates the review skill",
        "generic-fallback": "the suite's generic reviewer, in place of a review skill the base predates",
    }[adapter["source"]]


def _duration(seconds: int | None) -> str:
    """A reviewer's time as `4m 05s`, or `-` when it was not timed."""
    if seconds is None:
        return "-"
    minutes, remainder = divmod(seconds, 60)
    return f"{minutes}m {remainder:02d}s" if minutes else f"{remainder}s"


def _read_finding_text(finding: dict[str, Any], field: str, path: str, reader: FieldReader = READ) -> None:
    """One text field of a finding, in the order the fields are checked: its `path` a repository path, a blank one
    included, and every other field a non-blank string."""
    if field == "path":
        reader.repository_path(finding[field], f"{path}.{field}")
    else:
        reader.string(finding[field], f"{path}.{field}")


def _read_path_set(value: object, path: str) -> list[str]:
    """A list of distinct non-empty paths."""
    paths = READ.array(value, path, READ.repository_path)
    if len(set(paths)) != len(paths):
        raise RecordError("Review coverage is malformed")
    return paths


def _validate_timestamp(value: object) -> None:
    path = "record.review.reviewed_at"
    text = READ.string(value, path)
    if calendar_date.utc_moment(text) is None:
        raise READ.fail(path, calendar_date.MOMENT, READ.describe(text))


def _validate_reviewers(value: object, version: int) -> None:
    """The reviewers that ran: which files each covered, what it found, how often it was retried, how long it took,
    and, from version 4, what each read of its diff."""
    seen: set[str] = set()
    for index, reviewer in enumerate(READ.array(value, "record.review.reviewers", nonempty=True)):
        path = f"record.review.reviewers[{index}]"
        optional = OPTIONAL_REVIEWER_FIELDS | ({"diff_read"} if version >= DIFF_READ_VERSION else set())
        READ.json_object(reviewer, path, required=REVIEWER_FIELDS, optional=optional)
        identifier = READ.string(reviewer["id"], f"{path}.id")
        if identifier in seen:
            raise RecordError("Review reviewer IDs must be unique non-empty strings")
        seen.add(identifier)
        READ.string(reviewer["category"], f"{path}.category")
        for field in ("files", "findings", "retries"):
            READ.integer(reviewer[field], f"{path}.{field}", minimum=0)
        READ.boolean(reviewer["dispositions_only"], f"{path}.dispositions_only")
        if "seconds" in reviewer:
            READ.integer(reviewer["seconds"], f"{path}.seconds", minimum=0)
        if "model" in reviewer:
            read_model(READ, reviewer["model"], f"{path}.model")
        if "effort" in reviewer:
            READ.one_of(reviewer["effort"], f"{path}.effort", REVIEWER_EFFORTS)
        if "summary" in reviewer:
            READ.string(reviewer["summary"], f"{path}.summary")
        _validate_read_counts(reviewer, path)
        if "diff_read" in reviewer:
            _validate_diff_read(reviewer["diff_read"], f"{path}.diff_read")


def _validate_diff_read(value: object, path: str) -> None:
    """A reviewer's `diff_read`: null, not counted, or its diff's line count, at least 1, since every diff holds a
    file's `diff --git` line, the lines read, and its unread ranges, each a first and last line in order, apart and
    ascending, within the diff, which together leave exactly the lines read; and `mismatched`, only ever true."""
    if value is None:
        return
    diff = READ.json_object(value, path, required=DIFF_READ_FIELDS, optional=OPTIONAL_DIFF_READ_FIELDS)
    lines = READ.integer(diff["lines"], f"{path}.lines", minimum=1)
    read = READ.integer(diff["read"], f"{path}.read", minimum=0)
    if read > lines:
        raise RecordError(f"{path}.read must not exceed its lines")
    previous = 0
    unread = 0
    for index, span in enumerate(READ.array(diff["unread"], f"{path}.unread")):
        where = f"{path}.unread[{index}]"
        pair = READ.array(span, where, lambda item, at: READ.integer(item, at, minimum=1))
        if len(pair) != 2 or not previous < pair[0] <= pair[1] <= lines:
            raise RecordError(f"{where} must be a first and last line, apart from and after the range before it")
        first, last = pair
        previous = last + 1
        unread += last - first + 1
    if read + unread != lines:
        raise RecordError(f"{path} must leave unread exactly the lines it did not read")
    if "mismatched" in diff and diff["mismatched"] is not True:
        raise RecordError(f"{path}.mismatched must be true when given")


def partial_diff_readers(reviewers: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The reviewers that did not read all of their diff, as their `diff_read` counts it: each that reviews files, not
    only gives dispositions, whose count left a line unread. A reviewer whose reads were not counted is not one."""
    return [
        reviewer
        for reviewer in reviewers
        if not reviewer["dispositions_only"] and (reviewer.get("diff_read") or {}).get("unread")
    ]


def uncounted_diff_readers(reviewers: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The reviewers that review files whose reads of their diff were not counted, as no reviewer guard held them:
    those whose `diff_read` is null. A record written before diffs were counted has none."""
    return [
        reviewer
        for reviewer in reviewers
        if not reviewer["dispositions_only"] and "diff_read" in reviewer and reviewer["diff_read"] is None
    ]


def diff_state(review: Mapping[str, Any]) -> str:
    """What `finalize`'s RECORDED line says of the reviewers' reads of their diffs: `partial` when one that reviews
    files did not read all of its diff, else `unknown` when one's reads were not counted, else `full`."""
    reviewers = review.get("reviewers") or []
    if partial_diff_readers(reviewers):
        return "partial"
    if uncounted_diff_readers(reviewers):
        return "unknown"
    return "full"


def unread_lines(unread: Sequence[Sequence[int]]) -> str:
    """Unread ranges of a diff as a line names them: `line 7` or `lines 851-2679`, then the next two, then how many
    more there are."""
    spans = [f"{first}" if first == last else f"{first}-{last}" for first, last in unread]
    named = ", ".join(spans[:NAMED_UNREAD_RANGES])
    more = len(spans) - NAMED_UNREAD_RANGES
    single = len(unread) == 1 and unread[0][0] == unread[0][1]
    return f"{'line' if single else 'lines'} {named}" + (f" and {more} more" if more > 0 else "")


def _validate_read_counts(reviewer: dict[str, Any], path: str) -> None:
    """A reviewer's read counts: both absent, both null (not counted), or both non-negative integers; and its
    searches, which come only with them: a non-negative integer, or null, as they must be when the counts are."""
    present = [field for field in READ_COUNT_FIELDS if field in reviewer]
    if "searches" in reviewer:
        searches = READ.optional(READ.integer, reviewer["searches"], f"{path}.searches", minimum=0)
        if not present or (searches is not None and reviewer[present[0]] is None):
            raise RecordError(
                f"Review reviewer {reviewer['id']} searches must come with files_read and bytes_read, and be null "
                "when they are"
            )
    if not present:
        return
    if len(present) != len(READ_COUNT_FIELDS) or len({reviewer[field] is None for field in READ_COUNT_FIELDS}) > 1:
        raise RecordError(
            f"Review reviewer {reviewer['id']} files_read and bytes_read must both be non-negative integers "
            "or both null"
        )
    for field in READ_COUNT_FIELDS:
        READ.optional(READ.integer, reviewer[field], f"{path}.{field}", minimum=0)


def _validate_snapshot(value: object) -> None:
    """The source snapshot's origin, file count, byte total, exclusions by reason, the seconds of each phase of
    prepare, where the diff came from when GitHub's diff endpoint refused it, and which copy a suite condition
    measured with."""
    path = "record.review.snapshot"
    snapshot = READ.json_object(value, path, required=SNAPSHOT_FIELDS, optional=OPTIONAL_SNAPSHOT_FIELDS)
    excluded = READ.json_object(snapshot.get("excluded", {}), f"{path}.excluded")
    for key, count in excluded.items():
        reason = READ.string(key, f"a key of {path}.excluded")
        if not EXCLUSION_REASON.fullmatch(reason):
            raise RecordError("Review snapshot excluded must give a positive count for each exclusion reason")
        READ.integer(count, f"{path}.excluded.{reason}", minimum=1)
    READ.one_of(snapshot["source"], f"{path}.source", SNAPSHOT_SOURCES)
    if "diff" in snapshot:
        diff = READ.json_object(snapshot["diff"], f"{path}.diff", required=DIFF_FIELDS)
        READ.one_of(diff["source"], f"{path}.diff.source", tuple(DIFF_SOURCES))
        if not DIFF_LIMIT.fullmatch(READ.string(diff["limit"], f"{path}.diff.limit")):
            raise RecordError("Review snapshot diff limit must be a count and what it counts, as in 300 files")
    if "measured_with" in snapshot:
        measured = READ.json_object(snapshot["measured_with"], f"{path}.measured_with", required=MEASURED_WITH_FIELDS)
        READ.one_of(measured["copy"], f"{path}.measured_with.copy", MEASURED_COPIES)
        differs = READ.array(measured["differs"], f"{path}.measured_with.differs", READ.repository_path)
        if differs != sorted(set(differs)):
            raise RecordError(f"{path}.measured_with.differs must name each path once, in order")
    READ.integer(snapshot["files"], f"{path}.files", minimum=0)
    READ.integer(snapshot["bytes"], f"{path}.bytes", minimum=0)
    seconds = READ.json_object(snapshot["seconds"], f"{path}.seconds", required=SNAPSHOT_PHASES)
    for phase in SNAPSHOT_PHASES:
        if READ.number(seconds[phase], f"{path}.seconds.{phase}") < 0:
            raise RecordError(f"Review snapshot seconds must give {', '.join(SNAPSHOT_PHASES)} as non-negative numbers")


def _validate_patches(value: object) -> None:
    """Each changed file's patch fingerprint, so the next re-review can tell which files changed since."""
    patches = READ.json_object(value, "record.review.patches")
    if not patches:
        raise RecordError("Review patches must be a non-empty object")
    for key, patch in patches.items():
        path = READ.repository_path(key, "a key of record.review.patches")
        if not safe_repository_path(path):
            raise RecordError("Review patch path is unsafe")
        item = f"record.review.patches.{path}"
        READ.json_object(patch, item, required=PATCH_FIELDS)
        READ.hex_digest(patch["sha256"], f"{item}.sha256", 64)
        READ.integer(patch["lines"], f"{item}.lines", minimum=0)


def _validate_scope(value: object, review: dict[str, Any]) -> None:
    if review["mode"] != "re-review":
        raise RecordError("Only a re-review has a scope")
    path = "record.review.scope"
    scope = READ.json_object(value, path, required=SCOPE_FIELDS)
    READ.one_of(scope["requested"], f"{path}.requested", RE_REVIEW_SCOPES)
    used = READ.one_of(scope["used"], f"{path}.used", ("full", "incremental"))
    READ.string(scope["reason"], f"{path}.reason")
    since = READ.integer(scope["since_version"], f"{path}.since_version")
    if not 1 <= since < review["version"]:
        raise RecordError("Review scope.since_version must be an earlier version")
    files_total = READ.integer(scope["files_total"], f"{path}.files_total", minimum=0)
    lines_total = READ.integer(scope["lines_total"], f"{path}.lines_total", minimum=0)
    files_changed = READ.optional(READ.integer, scope["files_changed"], f"{path}.files_changed", minimum=0)
    lines_changed = READ.optional(READ.integer, scope["lines_changed"], f"{path}.lines_changed", minimum=0)
    if files_changed is None or lines_changed is None:
        compared = False
        if (files_changed is None) != (lines_changed is None):
            raise RecordError("Review scope changed counts must both be null or both be within their totals")
    else:
        compared = True
        if files_changed > files_total or lines_changed > lines_total:
            raise RecordError("Review scope changed counts must both be null or both be within their totals")
    if used == "incremental" and not compared:
        raise RecordError("An incremental re-review must have compared with an earlier version")


def describe_scope(scope: Scope) -> str:
    """One line on how much of a pull request a re-review covered, and why."""
    if scope["files_changed"] is None:
        compared = f"could not compare with v{scope['since_version']}"
    else:
        compared = (
            f"{scope['files_changed']} of {scope['files_total']} files and {scope['lines_changed']} of "
            f"{scope['lines_total']} changed lines differ from v{scope['since_version']}"
        )
    return f"{scope['used']}, {compared} (requested {scope['requested']}: {scope['reason']})"


def _validate_comments(record: dict[str, Any]) -> None:
    """Open review comments and their dispositions come together: exactly one disposition per comment."""
    comments = record.get("github_comments")
    dispositions = record.get("comment_dispositions")
    if comments is None and dispositions is None:
        return
    if comments is None:
        raise RecordError("Review comment dispositions need the comments they answer")
    ids: set[str] = set()
    for index, comment in enumerate(READ.array(comments, "record.github_comments", nonempty=True)):
        path = f"record.github_comments[{index}]"
        READ.json_object(comment, path, required=COMMENT_FIELDS)
        identifier = READ.string(comment["id"], f"{path}.id")
        if not re.fullmatch(r"C[1-9][0-9]*", identifier) or identifier in ids:
            raise RecordError("Review comment IDs must be unique C<n> values")
        ids.add(identifier)
        for field in ("author", "path", "url"):
            READ.string(comment[field], f"{path}.{field}")
        # GitHub may leave a comment's body empty, as its reader keeps it.
        READ.string(comment["body"], f"{path}.body", empty=True)
        READ.optional(READ.integer, comment["line"], f"{path}.line", minimum=1)
        READ.boolean(comment["outdated"], f"{path}.outdated")
    validate_dispositions(dispositions, "comment_id", ids, "Comment", path="record.comment_dispositions")


def _read_reference(value: object, path: str, latest: int, malformed: str) -> dict[str, Any]:
    """A `{version, id}` reference to a finding in this review or an earlier one; `malformed` is the error for one
    that names no such finding."""
    reference = READ.json_object(value, path, required={"version", "id"})
    version = READ.integer(reference["version"], f"{path}.version")
    identifier = READ.string(reference["id"], f"{path}.id")
    if not 1 <= version <= latest or not FINDING_ID.fullmatch(identifier):
        raise RecordError(malformed)
    return reference


def _validate_ledger_entry(value: object, path: str, version: int) -> LedgerEntry:
    entry = READ.json_object(value, path, required=LEDGER_FIELDS)
    entry_version = READ.integer(entry["version"], f"{path}.version")
    identifier = READ.string(entry["id"], f"{path}.id")
    if entry_version < 1 or not FINDING_ID.fullmatch(identifier):
        raise RecordError("Review ledger entry fields are malformed")
    label = ledger_id(entry_version, identifier)
    if entry_version > version:
        raise RecordError(f"Review ledger entry {label} is after this review")
    READ.one_of(entry["severity"], f"{path}.severity", SEVERITIES)
    READ.string(entry["category"], f"{path}.category")
    dispositions = READ.array(entry["dispositions"], f"{path}.dispositions")
    for index, item in enumerate(dispositions):
        item_path = f"{path}.dispositions[{index}]"
        READ.json_object(item, item_path, required={"version", "disposition"})
        READ.integer(item["version"], f"{item_path}.version", minimum=0)
        READ.one_of(item["disposition"], f"{item_path}.disposition", DISPOSITIONS)
    versions = [item["version"] for item in dispositions]
    if versions != sorted(set(versions)) or any(not entry_version < item <= version for item in versions):
        raise RecordError(f"Review ledger entry {label} dispositions are malformed")
    malformed = f"Review ledger entry {label} repeats are malformed"
    repeats = READ.array(entry["repeats"], f"{path}.repeats")
    for index, item in enumerate(repeats):
        if _read_reference(item, f"{path}.repeats[{index}]", version, malformed)["version"] < entry_version:
            raise RecordError(malformed)
    if len({(item["version"], item["id"]) for item in repeats}) != len(repeats):
        raise RecordError(malformed)
    # Every field the shape gives a type was read above but the state and the version that judged it, which are
    # checked against what the rest gives.
    read = cast(LedgerEntry, entry)
    state, judged_in = entry_state(read)
    if READ.one_of(entry["state"], f"{path}.state", LEDGER_STATE_NAMES) != state:
        raise RecordError(f"Review ledger entry {label} state must be {state}")
    if READ.integer(entry["judged_in"], f"{path}.judged_in") != judged_in:
        raise RecordError(f"Review ledger entry {label} judged_in must be {judged_in}")
    return read


def _validate_ledger(record: dict[str, Any], version: int, mode: str) -> None:
    """The ledger agrees with this review: its unlinked findings opened the entries of this version, its prior
    dispositions are the entries' judgments in this version, and each repeat is in the entry of what it repeats.
    What earlier reviews contributed cannot be checked without them, so it is checked when it is computed."""
    findings = {finding["id"]: finding for finding in record["findings"]}
    ledger = record.get("ledger")
    if ledger is None:
        if any("repeats" in finding for finding in findings.values()):
            raise RecordError("Review finding repeats need a ledger")
        return
    entries = _ledger_entries(ledger, version, mode)
    _validate_opened_entries(entries, findings, version)
    given = _validate_ledger_judgments(ledger, record["prior_dispositions"], version)
    linked = [
        (identifier, _validate_repeat_link(identifier, finding, findings, entries, given, version))
        for identifier, finding in findings.items()
        if "repeats" in finding
    ]
    _validate_listed_repeats(ledger, linked, version)


FLAG_ID = re.compile(r"RF-[0-9]{6}")


def _validate_set_aside(review: dict[str, Any], ledger: list[LedgerEntry] | None, version: int) -> None:
    """The entries the verdict set aside, once the ledger is validated: each an entry of this record's ledger the
    verdict counts, open or, from UNVERIFIED_COUNTED_VERSION on, unverified, named with the IDs of the flags that set it
    aside, distinct and in order. An APPROVED_WITH_FLAGGED review names at least one, and a record without a ledger,
    written before ledgers, can name none."""
    if "flagged" not in review:
        if review["verdict"] == "APPROVED_WITH_FLAGGED":
            raise RecordError("An APPROVED_WITH_FLAGGED review must list the findings flags set aside")
        return
    flagged = READ.json_object(review["flagged"], "record.review.flagged")
    if ledger is None:
        raise RecordError("Review flagged entries need a ledger")
    if not flagged:
        raise RecordError("Review flagged names no entry; a review that sets none aside leaves it out")
    counted = COUNTED_STATES if version >= UNVERIFIED_COUNTED_VERSION else frozenset({"open"})
    named = " or ".join(state for state in ("open", "unverified") if state in counted)
    held = {ledger_id(entry["version"], entry["id"]) for entry in ledger if entry["state"] in counted}
    for identifier, value in flagged.items():
        if identifier not in held:
            raise RecordError(f"Review flagged names {identifier}, which is not an {named} entry of its ledger")
        ids = READ.array(value, f"record.review.flagged.{identifier}")
        if not ids:
            raise RecordError(f"Review flagged names {identifier} with no flag")
        for item in ids:
            if not isinstance(item, str) or not FLAG_ID.fullmatch(item):
                raise RecordError(f"Review flagged names {identifier} with a flag ID that is not one: {item!r}")
        if ids != sorted(set(ids)):
            raise RecordError(f"Review flagged names {identifier} with flag IDs out of order or repeated")


def _ledger_entries(value: object, version: int, mode: str) -> dict[LedgerKey, LedgerEntry]:
    """The ledger's entries by key: each well formed and unique, in order, and all of this version in an initial
    review."""
    ledger: list[LedgerEntry] = []
    entries: dict[LedgerKey, LedgerEntry] = {}
    for index, item in enumerate(READ.array(value, "record.ledger")):
        entry = _validate_ledger_entry(item, f"record.ledger[{index}]", version)
        ledger.append(entry)
        if (entry["version"], entry["id"]) in entries:
            raise RecordError("Review ledger entries must be unique")
        entries[(entry["version"], entry["id"])] = entry
    if [_entry_key(entry) for entry in ledger] != sorted(_entry_key(entry) for entry in ledger):
        raise RecordError("Review ledger entries must be ordered by version and finding ID")
    if mode == "initial" and any(entry["version"] != version for entry in ledger):
        raise RecordError("An initial review starts a fresh ledger")
    return entries


def _validate_opened_entries(
    entries: dict[LedgerKey, LedgerEntry], findings: dict[str, dict[str, Any]], version: int
) -> None:
    """The entries of this version are exactly this review's findings without repeats, each with its severity and
    category."""
    for identifier, finding in findings.items():
        if "repeats" in finding:
            continue
        entry = entries.get((version, identifier))
        if entry is None:
            raise RecordError(f"Review ledger entry for {identifier} is missing")
        if (entry["severity"], entry["category"]) != (finding["severity"], finding["category"]):
            raise RecordError(f"Review ledger entry for {identifier} does not match the finding")
    if {key[1] for key in entries if key[0] == version} != {i for i, f in findings.items() if "repeats" not in f}:
        raise RecordError("Review ledger entries of this version must be its findings without repeats")


def _validate_ledger_judgments(
    ledger: list[LedgerEntry], prior_dispositions: list[dict[str, Any]], version: int
) -> dict[str, str]:
    """The prior dispositions are the ledger's judgments in this version. Returns them by ledger ID."""
    judged = {
        ledger_id(entry["version"], entry["id"]): item["disposition"]
        for entry in ledger
        for item in entry["dispositions"]
        if item["version"] == version
    }
    given = {item["finding_id"]: item["disposition"] for item in prior_dispositions}
    if judged != given:
        raise RecordError("Review prior dispositions do not match the ledger")
    return given


def _validate_repeat_link(
    identifier: str,
    finding: dict[str, Any],
    findings: dict[str, dict[str, Any]],
    entries: dict[LedgerKey, LedgerEntry],
    given: dict[str, str],
    version: int,
) -> LedgerKey:
    """A finding's `repeats` names a finding at least as severe, whose ledger entry lists the repeat. Returns that
    entry's key."""
    target = _read_reference(
        finding["repeats"],
        f"record.findings[{int(identifier[1:]) - 1}].repeats",
        version,
        f"Review finding {identifier}.repeats is malformed",
    )
    key = (target["version"], target["id"])
    if target["version"] == version:
        severity = _same_review_target_severity(identifier, target["id"], findings)
    else:
        severity = _earlier_target_severity(identifier, key, entries, given)
    if SEVERITY_RANK[severity] < SEVERITY_RANK[finding["severity"]]:
        raise RecordError(f"Review finding {identifier} repeats a less severe finding")
    if {"version": version, "id": identifier} not in entries[key]["repeats"]:
        raise RecordError(f"Review finding {identifier} is not in its target's ledger entry")
    return key


def _same_review_target_severity(identifier: str, target_id: str, findings: dict[str, dict[str, Any]]) -> Severity:
    """The severity of the finding of this review that `identifier` repeats: another finding, not itself a repeat."""
    if target_id == identifier:
        raise RecordError(f"Review finding {identifier} cannot repeat itself")
    other = findings.get(target_id)
    if other is None:
        raise RecordError(f"Review finding {identifier} repeats an unknown finding: {target_id}")
    if "repeats" in other:
        raise RecordError(f"Review finding {identifier} repeats a repeat: {target_id}")
    severity: Severity = other["severity"]
    return severity


def _earlier_target_severity(
    identifier: str, key: LedgerKey, entries: dict[LedgerKey, LedgerEntry], given: dict[str, str]
) -> Severity:
    """The severity of the earlier finding that `identifier` repeats: an entry this review judged still open."""
    entry = entries.get(key)
    if entry is None:
        raise RecordError(f"Review finding {identifier} repeats an unknown finding: {ledger_id(*key)}")
    if given.get(ledger_id(*key)) not in OPEN_DISPOSITIONS:
        raise RecordError(
            f"Review finding {identifier} repeats {ledger_id(*key)}, so its disposition must "
            "be still_present or partially_addressed"
        )
    return entry["severity"]


def _validate_listed_repeats(ledger: list[LedgerEntry], linked: list[tuple[str, LedgerKey]], version: int) -> None:
    """The repeats of this version that the entries list are exactly this review's linked findings."""
    listed = [
        (item["id"], (entry["version"], entry["id"]))
        for entry in ledger
        for item in entry["repeats"]
        if item["version"] == version
    ]
    if sorted(listed) != sorted(linked):
        raise RecordError("Review ledger repeats of this version must be its findings with repeats")


RECORD_FIELDS = frozenset(
    {
        "schema_version",
        "repository",
        "pull_request",
        "review",
        "findings",
        "prior_dispositions",
        "github_comments",
        "comment_dispositions",
        "ci_dispositions",
        "noted",
        "entries",
        "artifacts",
        "ledger",
    }
)


def _validate_ci(value: Any) -> set[str]:
    """The record's account of the head's check runs: a state CI_STATES names, a reason only and always when it is
    unread, failing checks only when it is failing, each with a failing conclusion and its own ID, and no more runs read
    than GitHub counts. Returns the failing checks' IDs."""
    path = "record.pull_request.ci"
    ci = READ.json_object(
        value, path, required={"state", "total", "read", "failing", "pending", "cancelled"}, optional={"reason"}
    )
    state = READ.one_of(ci["state"], f"{path}.state", CI_STATES)
    total = READ.integer(ci["total"], f"{path}.total", minimum=0)
    if READ.integer(ci["read"], f"{path}.read", minimum=0) > total:
        raise RecordError(f"Review {path}.read is more than its total")
    ids: set[str] = set()
    for index, run in enumerate(READ.array(ci["failing"], f"{path}.failing")):
        where = f"{path}.failing[{index}]"
        READ.json_object(run, where, required={"id", "name", "conclusion", "url"})
        identity = READ.string(run["id"], f"{where}.id")
        if identity != f"K{index + 1}":
            raise RecordError(f"Review {where}.id must be K{index + 1}, the check's place among the failing checks")
        ids.add(identity)
        READ.string(run["name"], f"{where}.name")
        READ.one_of(run["conclusion"], f"{where}.conclusion", FAILING_CONCLUSIONS)
        READ.optional(READ.string, run["url"], f"{where}.url")
    for field in ("pending", "cancelled"):
        READ.array(ci[field], f"{path}.{field}", lambda item, where: READ.string(item, where))
    if (state == "failing") != bool(ids):
        raise RecordError(f"Review {path} lists failing checks only when its state is failing")
    if (state == "unread") != ("reason" in ci):
        raise RecordError(f"Review {path} gives a reason only when its state is unread")
    if "reason" in ci:
        READ.string(ci["reason"], f"{path}.reason")
    return ids


def _validate_ci_dispositions(
    value: Any, path: str, findings: Set[str], checks: Set[str] | None, reader: FieldReader = READ
) -> None:
    """Each reviewer's account of a failing check: `reported` with the finding that reports it, or `unrelated`
    with a rationale; at most one per reviewer and run, and, with `checks`, only of the runs the record lists
    failing. `reader` reads them as the file that holds them does."""
    seen: set[tuple[str, str]] = set()
    for index, entry in enumerate(reader.array(value, path)):
        where = f"{path}[{index}]"
        item = reader.json_object(
            entry, where, required={"check", "reviewer", "disposition"}, optional={"finding", "rationale"}
        )
        check = reader.string(item["check"], f"{where}.check")
        reviewer = reader.string(item["reviewer"], f"{where}.reviewer")
        if checks is not None and check not in checks:
            raise RecordError(f"Review {where}.check names {check}, which is no failing check the record lists")
        if (check, reviewer) in seen:
            raise RecordError(f"Review {where} accounts for a check its reviewer already accounted for")
        seen.add((check, reviewer))
        disposition = reader.one_of(item["disposition"], f"{where}.disposition", CI_DISPOSITIONS)
        if disposition == "reported":
            if "rationale" in item or reader.string(item.get("finding"), f"{where}.finding") not in findings:
                raise RecordError(f"Review {where} reports its check as a finding it does not name")
        elif "finding" in item:
            raise RecordError(f"Review {where} calls its check unrelated, so it names no finding")
        else:
            reader.string(item.get("rationale"), f"{where}.rationale")


def _validate_closing_issues(value: Any) -> None:
    """The record's account of the closing issues: at most `total` of them, each given no more of its body than it
    has, and none of another repository's."""
    path = "record.pull_request.closing_issues"
    closing = READ.json_object(value, path, required={"total", "issues"})
    total = READ.integer(closing["total"], f"{path}.total", minimum=0)
    issues = READ.array(closing["issues"], f"{path}.issues", READ.json_object)
    if len(issues) > total:
        raise RecordError(f"Review {path} lists more issues than its total")
    fields = {"repository", "number", "state", "same_repository", "body_characters", "body_given"}
    for index, issue in enumerate(issues):
        where = f"{path}.issues[{index}]"
        READ.json_object(issue, where, required=fields, optional={"unreadable"})
        READ.string(issue["repository"], f"{where}.repository")
        READ.integer(issue["number"], f"{where}.number", minimum=1)
        READ.one_of(issue["state"], f"{where}.state", ("OPEN", "CLOSED"))
        same = READ.boolean(issue["same_repository"], f"{where}.same_repository")
        characters = READ.integer(issue["body_characters"], f"{where}.body_characters", minimum=0)
        given = READ.integer(issue["body_given"], f"{where}.body_given", minimum=0)
        if "unreadable" in issue:
            READ.one_of(issue["unreadable"], f"{where}.unreadable", (True,))
        if given > characters or (given and (not same or "unreadable" in issue)):
            raise RecordError(f"Review {where}.body_given is more than the issue's body it could be given")


def _validate_pull_request(pull: dict[str, Any]) -> None:
    pull_fields = {"number", "url", "title", "base_ref", "base_sha", "head_sha"}
    READ.json_object(
        pull,
        "record.pull_request",
        required=pull_fields,
        optional={"head_ref", "body_characters", "body_given", "closing_issues", "ci"},
    )
    if "closing_issues" in pull:
        _validate_closing_issues(pull["closing_issues"])
    if "ci" in pull:
        _validate_ci(pull["ci"])
    if ("body_characters" in pull) != ("body_given" in pull):
        raise RecordError("Review pull-request fields are malformed")
    if "head_ref" in pull:
        READ.string(pull["head_ref"], "record.pull_request.head_ref")
    characters = READ.integer(pull.get("body_characters", 0), "record.pull_request.body_characters", minimum=0)
    given = READ.integer(pull.get("body_given", 0), "record.pull_request.body_given", minimum=0)
    if given > characters:
        raise RecordError("Review pull_request.body_given is more than body_characters")
    READ.integer(pull["number"], "record.pull_request.number", minimum=1)
    for field in ("url", "title", "base_ref"):
        READ.string(pull[field], f"record.pull_request.{field}")
    READ.hex_digest(pull["base_sha"], "record.pull_request.base_sha", 40, 64)
    READ.hex_digest(pull["head_sha"], "record.pull_request.head_sha", 40, 64)


def _validate_coverage(review: dict[str, Any], version: int) -> None:
    """The sources a review could not reach, with the reason for each, the files no reviewer covered, the documents no
    document reviewer read, and, from version 2, the files of a type the review does not read; an INCOMPLETE review
    names a source or, from DIFF_READ_VERSION, a reviewer that did not read all of its diff."""
    # Records written before the reasons, uncovered files, or documents without a reviewer were recorded omit them, and
    # version 1 records have no unreviewed files.
    coverage = READ.json_object(
        review.get("coverage", {"unavailable_sources": []}),
        "record.review.coverage",
        required={"unavailable_sources"},
        optional={
            "unavailable_reasons",
            "uncovered_files",
            "documents_without_reviewer",
            *(["unreviewed_files"] if version >= 2 else []),
        },
    )
    unavailable = _read_path_set(coverage["unavailable_sources"], "record.review.coverage.unavailable_sources")
    if "unavailable_reasons" in coverage:
        _validate_reasons(coverage["unavailable_reasons"], set(unavailable))
    _read_path_set(coverage.get("uncovered_files", []), "record.review.coverage.uncovered_files")
    _read_path_set(coverage.get("documents_without_reviewer", []), "record.review.coverage.documents_without_reviewer")
    _validate_unreviewed(coverage.get("unreviewed_files", {}), set(unavailable))
    partial = version >= DIFF_READ_VERSION and partial_diff_readers(review.get("reviewers") or [])
    if review["verdict"] == "INCOMPLETE" and not unavailable and not partial:
        raise RecordError(
            "An INCOMPLETE review must list its unavailable sources"
            + (", or name a reviewer that did not read all of its diff" if version >= DIFF_READ_VERSION else "")
        )


def _validate_reasons(value: object, unavailable: set[str]) -> None:
    """Why each unavailable source is one, keyed by its path: a reason for each, and for no other file."""
    field = "record.review.coverage.unavailable_reasons"
    reasons = READ.json_object(value, field)
    for path, reason in reasons.items():
        READ.repository_path(path, f"a key of {field}")
        READ.one_of(reason, f"{field}.{path}", tuple(COVERAGE_GAPS))
    if reasons.keys() != unavailable:
        raise RecordError(f"{field} must give a reason for each unavailable source and for no other file")


def _validate_unreviewed(value: object, unavailable: set[str]) -> None:
    """Each unreviewed file keyed by its path, which no unavailable source repeats, with the suffix its name ends in."""
    field = "record.review.coverage.unreviewed_files"
    for path, suffix in READ.json_object(value, field).items():
        READ.repository_path(path, f"a key of {field}")
        READ.string(suffix, f"{field}.{path}")
        name = path.rpartition("/")[2].lower()
        if not is_unreviewed_suffix(suffix) or len(name) <= len(suffix) or not name.endswith(suffix):
            raise READ.fail(f"{field}.{path}", "a lowercase file-name suffix the path's name ends in", describe(suffix))
        if path in unavailable:
            raise RecordError(f"Review coverage names {path} both as unavailable and as unreviewed")


def _validate_review(review: dict[str, Any], version: int) -> None:
    """The review's own metadata, up to its adapter."""
    review_fields = {"version", "mode", "reviewed_at", "summary", "verdict", "counts", "adapter"}
    # Records written before patches, scopes, dispatch modes, runtimes, or snapshots were recorded omit them, and only a
    # record of version 3 or later may name the findings flags set aside.
    optional = {
        "coverage",
        "reviewers",
        "patches",
        "scope",
        "dispatch",
        "runtime",
        "snapshot",
        *(["flagged"] if version >= 3 else []),
    }
    READ.json_object(review, "record.review", required=review_fields, optional=optional)
    if "dispatch" in review:
        READ.one_of(review["dispatch"], "record.review.dispatch", DISPATCH_MODES)
    if "runtime" in review:
        READ.one_of(review["runtime"], "record.review.runtime", RUNTIMES)
    if "snapshot" in review:
        _validate_snapshot(review["snapshot"])
    if "reviewers" in review:
        _validate_reviewers(review["reviewers"], version)
    if "patches" in review:
        _validate_patches(review["patches"])
    READ.one_of(review["verdict"], "record.review.verdict", VERDICTS)
    _validate_coverage(review, version)
    READ.integer(review["version"], "record.review.version", minimum=1)
    READ.one_of(review["mode"], "record.review.mode", ("initial", "re-review"))
    if "scope" in review:
        _validate_scope(review["scope"], review)
    _validate_timestamp(review["reviewed_at"])
    READ.string(review["summary"], "record.review.summary")


def is_suite_profile(profile: str) -> bool:
    """Whether a validated specialist profile, or a `source_hashes` key, names a profile the suite ships rather than a
    repository file."""
    return profile.startswith(SUITE_PROFILE_PREFIX)


def _validate_source_hashes(value: object) -> None:
    """The adapter's source files by safe relative path, each with its SHA-256 hash."""
    source_hashes = READ.json_object(value, "record.review.adapter.source_hashes")
    for key, hash_value in source_hashes.items():
        path = READ.repository_path(key, "a key of record.review.adapter.source_hashes")
        if not safe_repository_path(path):
            raise RecordError("Review adapter source hash path is unsafe")
        READ.hex_digest(hash_value, f"record.review.adapter.source_hashes.{path}", 64)


def _validate_adapter(value: object) -> None:
    """Which adapter produced the review, at which source, and how it ended. Records written before the source was
    recorded have no `source`."""
    path = "record.review.adapter"
    fields = {"name", "protocol_version", "scope", "source_commit", "source_hashes", "reviewer", "status", "usage"}
    adapter = READ.json_object(value, path, required=fields, optional={"source", "source_root"})
    if READ.integer(adapter["protocol_version"], f"{path}.protocol_version") != ADAPTER_PROTOCOL_VERSION:
        raise RecordError("Review adapter protocol is unsupported")
    scope = READ.one_of(adapter["scope"], f"{path}.scope", ("generic", "repository"))
    # A repository reviewer was read at a commit; the generic reviewer at none.
    if "source" in adapter:
        source = READ.one_of(adapter["source"], f"{path}.source", tuple(ADAPTER_SOURCES))
        if ADAPTER_SOURCES[source] != scope or (adapter["source_commit"] is None) != (scope == "generic"):
            raise RecordError(f"Review adapter source is invalid for a {scope} reviewer")
    # The checkout a reviewer was read from, a single line of text, is named exactly when it was another one.
    if "source_root" in adapter:
        read_source_root(READ, adapter["source_root"], f"{path}.source_root")
    if ("source_root" in adapter) != (adapter.get("source") == "reviewer-root"):
        raise RecordError("Review adapter names a source_root exactly when its source is reviewer-root")
    for field in ("name", "reviewer"):
        READ.string(adapter[field], f"{path}.{field}")
    READ.one_of(adapter["status"], f"{path}.status", ("complete", "partial", "failed"))
    READ.optional(READ.hex_digest, adapter["source_commit"], f"{path}.source_commit", 40, 64)
    _validate_source_hashes(adapter["source_hashes"])
    READ.optional(READ.json_object, adapter["usage"], f"{path}.usage")


def _validate_finding(value: object, path: str) -> None:
    # Records written before findings carried titles or analyzer coverage remain valid.
    finding = READ.json_object(value, path, required=FINDING_FIELDS | {"id"}, optional=RECORD_OPTIONAL_FINDING_FIELDS)
    if "location" in finding:
        read_location(READ, finding["location"], f"{path}.location")
    READ.one_of(finding["severity"], f"{path}.severity", SEVERITIES)
    if "title" in finding:
        read_title(READ, finding["title"], f"{path}.title")
    if "analyzer" in finding:
        read_analyzer(READ, finding["analyzer"], f"{path}.analyzer")
    if "cited" in finding:
        read_cited(READ, finding["cited"], f"{path}.cited")
    for field in ("candidate_key", "category", "path", "body", "evidence", "source"):
        _read_finding_text(finding, field, path)
    if not safe_repository_path(finding["path"]):
        raise RecordError(f"Review finding {finding['id']}.path is unsafe")
    READ.integer(finding["line"], f"{path}.line", minimum=1)


def _validate_findings(value: object) -> list[dict[str, Any]]:
    """The findings, numbered F001 on in order, each well formed."""
    findings = READ.array(value, "record.findings", READ.json_object)
    expected_ids = [f"F{index:03d}" for index in range(1, len(findings) + 1)]
    if [item.get("id") for item in findings] != expected_ids:
        raise RecordError("Review finding IDs are not stable and contiguous")
    for index, finding in enumerate(findings):
        _validate_finding(finding, f"record.findings[{index}]")
    return findings


def _validate_counts(value: object, findings: list[dict[str, Any]]) -> None:
    counts = READ.json_object(value, "record.review.counts", required=SEVERITIES)
    for severity in sorted(SEVERITIES):
        READ.integer(counts[severity], f"record.review.counts.{severity}", minimum=0)
    expected_counts = {
        severity: sum(item["severity"] == severity for item in findings) for severity in sorted(SEVERITIES)
    }
    if counts != expected_counts:
        raise RecordError("Review finding counts do not match findings")


def _validate_prior_dispositions(dispositions: object) -> None:
    """At most one well-formed disposition per prior finding; the ledger checks which findings they judge."""
    disposition_ids: set[str] = set()
    for index, disposition in enumerate(READ.array(dispositions, "record.prior_dispositions")):
        path = f"record.prior_dispositions[{index}]"
        READ.json_object(disposition, path, required={"finding_id", "disposition", "rationale"})
        finding_id = READ.string(disposition["finding_id"], f"{path}.finding_id")
        if finding_id in disposition_ids:
            raise RecordError("Review prior disposition IDs must be unique")
        disposition_ids.add(finding_id)
        READ.one_of(disposition["disposition"], f"{path}.disposition", DISPOSITIONS)
        READ.string(disposition["rationale"], f"{path}.rationale")


def _validate_artifacts(value: object) -> None:
    """The hashes of the record's payload and its Markdown report, when the pair has been written."""
    if value is None:
        return
    artifacts = READ.json_object(value, "record.artifacts", required={"payload_sha256", "markdown_sha256"})
    for field in ("payload_sha256", "markdown_sha256"):
        READ.hex_digest(artifacts[field], f"record.artifacts.{field}", 64)


def validate_record(value: object) -> ReviewRecord:
    """A review record, checked part by part in a fixed order; the first fault found is the one raised."""
    record = READ.json_object(value, "record", optional=RECORD_FIELDS)
    version = READ.integer(record.get("schema_version"), "record.schema_version")
    if version not in READABLE_RECORD_VERSIONS:
        raise RecordError("Unsupported or malformed review record")
    _validate_comments(record)
    validate_repository_identity(READ.string(record.get("repository"), "record.repository"))
    pull = READ.json_object(record.get("pull_request"), "record.pull_request")
    review = READ.json_object(record.get("review"), "record.review")
    _validate_pull_request(pull)
    _validate_review(review, version)
    _validate_adapter(review["adapter"])
    findings = _validate_findings(record.get("findings"))
    _validate_counts(review["counts"], findings)
    _validate_prior_dispositions(record.get("prior_dispositions"))
    if "ci_dispositions" in record:
        if "ci" not in pull:
            raise RecordError("Review ci_dispositions need the pull request's ci they account for")
        failing = {run["id"] for run in pull["ci"]["failing"]}
        identifiers = {finding["id"] for finding in findings}
        _validate_ci_dispositions(record["ci_dispositions"], "record.ci_dispositions", identifiers, failing)
    if "noted" in record:
        READ.array(record["noted"], "record.noted", partial(read_recorded_note, READ))
    if "entries" in record:
        read_reviewer_entries(READ, record["entries"], "record.entries", {finding["id"] for finding in findings})
    _validate_ledger(record, review["version"], review["mode"])
    _validate_set_aside(review, record.get("ledger"), version)
    _validate_artifacts(record.get("artifacts"))
    # Every field the shape gives a type was read above.
    return cast(ReviewRecord, record)


def payload_hash(record: ReviewRecord) -> str:
    payload = {key: value for key, value in record.items() if key != "artifacts"}
    return sha256_text(canonical_json(payload))


DISPOSITION_PHRASES: dict[Disposition, str] = {
    "still_present": "Still present",
    "partially_addressed": "Partially addressed",
    "addressed": "Addressed",
    "superseded": "Superseded",
    "unable_to_verify": "Unable to verify",
}


def code_span(text: str) -> str:
    """Inline code span that survives backticks and line breaks in the text."""
    text = flat_text(text)
    fence = "`" * (max((len(run) for run in re.findall(r"`+", text)), default=0) + 1)
    padding = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{padding}{text}{padding}{fence}"


def _cell(text: str) -> str:
    """Single-line Markdown table cell content, its pipes escaped for a cell whose untrusted text sits in code spans."""
    return flat_text(text).replace("|", "\\|")


def _code_cell(text: str) -> str:
    """HTML code avoids Markdown table escape parity when a label contains both backslashes and pipes."""
    if "\\" in text and "|" in text:
        return f"<code>{_text(text)}</code>"
    return _cell(code_span(text))


def _prose(text: str, *, table: bool = False) -> str:
    """Literal prose with paragraphs and explicit line breaks, also inside a single table cell."""
    lines = [_literal(line) if line.strip() else "" for line in text_lines(text)]
    if table:
        return "<br>".join(lines)
    return "\n".join(
        line + ("<br>" if line and index + 1 < len(lines) and lines[index + 1] else "")
        for index, line in enumerate(lines)
    )


def _summary(review: Review) -> str:
    """The summary, one paragraph per reviewer under its bold role when each of several reviewers kept its own, and
    each part literal."""
    reviewers = review.get("reviewers", [])
    if len(reviewers) < 2 or any("summary" not in reviewer for reviewer in reviewers):
        return _prose(review["summary"])
    return "\n\n".join(f"**{_text(reviewer['id'])}:** {_prose(reviewer['summary'])}" for reviewer in reviewers)


def _quote(text: str) -> list[str]:
    return [f"> {line}".rstrip() for line in text_lines(_prose(text))]


def _comment_link(comment: Comment) -> str:
    target = _navigation_url(comment["url"])
    return f"[{comment['id']}]({target})" if target else _text(f"{comment['id']} ({comment['url']})")


def _evidence(text: str) -> str:
    return "<br>".join(code_span(line) if line else "" for line in text_lines(text))


def _label(value: str) -> str:
    return value.replace("_", " ").upper()


def _analyzer_note(analyzer: Analyzer) -> str:
    """One sentence saying how an analyzer could catch a finding."""
    tool, rule = code_span(analyzer["tool"]), code_span(analyzer["rule"])
    if analyzer["coverage"] == "available":
        return f"{rule} in {tool}, which the repository already has, would catch this if enforced."
    if analyzer["coverage"] == "known":
        return f"{rule} in {tool}, which the repository does not use, would catch this."
    return f"No existing rule catches this; it is a candidate for a custom {tool} rule ({rule})."


def _reviewed_at(value: str) -> str:
    return calendar_date.required_moment(value).strftime("%d-%b-%Y %H:%M UTC")


def _description_row(pull: PullRequest) -> list[str]:
    """The report's row saying how much of the pull request's description its reviewers were given; none for a record
    written before reviewers were given it."""
    if "body_characters" not in pull:
        return []
    characters, given = pull["body_characters"], pull["body_given"]
    if characters == 0:
        stated = "none"
    elif given == characters:
        stated = f"{characters:,} characters, given to reviewers whole"
    else:
        stated = f"{characters:,} characters, of which reviewers were given the first {given:,}"
    return [f"| **Description** | {stated} |"]


# How the report's CI row states each state of the head's check runs.
CI_STATE_PHRASES = {
    "failing": "failing",
    "passing": "passing",
    "pending": "not finished",
    "none": "no checks",
    "unread": "not read",
}


def _ci_row(pull: PullRequest) -> list[str]:
    """The report's row stating the head's check runs as the reviewers were given them; none for a review given
    none."""
    ci = pull.get("ci")
    if ci is None:
        return []
    parts = [f"{CI_STATE_PHRASES[ci['state']]}: {ci['read']:,} of {ci['total']:,} checks read"]
    parts.extend(f"{run['id']} {run['name']} ({run['conclusion']})" for run in ci["failing"])
    if ci["pending"]:
        parts.append(f"{len(ci['pending']):,} not finished")
    if ci["cancelled"]:
        parts.append(f"{len(ci['cancelled']):,} cancelled")
    if "reason" in ci:
        parts.append(ci["reason"])
    return [f"| **CI** | {_text('; '.join(parts))} |"]


def _comments_section(record: ReviewRecord) -> list[str]:
    """The report's table of the open review comments and each one's disposition; none for a review given none."""
    comments = {comment["id"]: comment for comment in record.get("github_comments", [])}
    if not comments:
        return []
    lines = [
        "## Review Comments",
        "",
        "| # | Comment | Status | Rationale |",
        "|---|---------|--------|-----------|",
    ]
    for disposition in record["comment_dispositions"]:
        comment = comments[disposition["comment_id"]]
        location = comment["path"] + (f":{comment['line']}" if comment["line"] else "")
        excerpt = flat_text(comment["body"])
        excerpt = excerpt if len(excerpt) <= 120 else excerpt[:117].rstrip() + "..."
        outdated = " (outdated)" if comment["outdated"] else ""
        lines.append(
            f"| {_comment_link(comment)} | {_text('@' + comment['author'])} on "
            f"{_code_cell(location)}{outdated}: {_text(excerpt)} | {_label(disposition['disposition'])} "
            f"| {_prose(disposition['rationale'], table=True)} |"
        )
    return [*lines, "", _addressed(record["comment_dispositions"]), ""]


def _ci_section(record: ReviewRecord) -> list[str]:
    """The report's table of how each reviewer accounted for each failing check: the finding that reports it, or
    why it is unrelated; none for a review whose reviewers gave no account."""
    accounts = record.get("ci_dispositions", [])
    if not accounts:
        return []
    names = {run["id"]: run["name"] for run in record["pull_request"]["ci"]["failing"]}
    lines = ["## CI Failures", "", "| Check | Reviewer | Account |", "|-------|----------|---------|"]
    for account in accounts:
        said = (
            f"Reported as {_code_cell(account['finding'])}"
            if "finding" in account
            else f"Unrelated: {_prose(account['rationale'], table=True)}"
        )
        run = f"{account['check']} {_text(names.get(account['check'], ''))}"
        lines.append(f"| {run} | {_code_cell(account['reviewer'])} | {said} |")
    return [*lines, ""]


def _note_place(note: Note) -> str:
    return code_span(cited_place({"path": note["path"], "line": note["line"]}))


def _unreported_answers(record: ReviewRecord) -> list[tuple[str, RecordedAnswer]]:
    """Each entry a reviewer answered as unreported, with that reviewer."""
    return [
        (reviewer["reviewer"], answer)
        for reviewer in record.get("entries", [])
        for answer in reviewer["answers"]
        if answer["answer"] == "unreported"
    ]


def noted_count(record: ReviewRecord) -> int:
    """How many items the report lists under **Noted**."""
    return len(record.get("noted", [])) + len(_unreported_answers(record))


def _noted_section(record: ReviewRecord) -> list[str]:
    """The report's list of what reviewers noticed outside what they were asked to report, and of each entry a
    reviewer answered as unreported; none when there is neither, or for a record written before they could."""
    notes = record.get("noted", [])
    unreported = [
        f"- {code_span(entry_label(answer))} ({_text(reviewer)}): {_text(answer['reason'])}"
        for reviewer, answer in _unreported_answers(record)
    ]
    lines = ["## Noted", ""] if notes or unreported else []
    if notes:
        lines.extend(
            [
                "Reviewers noticed these outside what they were asked to report. They do not count toward the verdict.",
                "",
                *(f"- {_note_place(note)} ({_text(note['source'])}): {_text(note['note'])}" for note in notes),
                "",
            ]
        )
    if unreported:
        lines.extend(
            [
                "Reviewers were asked about these and could not raise a finding, because no added line can hold it or "
                "they could not judge it. They do not count toward the verdict.",
                "",
                *unreported,
                "",
            ]
        )
    return lines


def _entries_notes(record: ReviewRecord) -> list[str]:
    """The report's note for each reviewer given only some of the entries found for it, naming those it was not."""
    lines: list[str] = []
    for reviewer in record.get("entries", []):
        given, found, named = len(reviewer["answers"]), reviewer["found"], reviewer["not_given"]
        if found == given:
            continue
        unnamed = found - given - len(named)
        lines.extend(
            [
                f"> **Entries not reviewed:** {code_span(reviewer['reviewer'])} was given {given:,} of the {found:,} "
                f"entries found for it. Not reviewed: {', '.join(code_span(name) for name in named)}"
                + (f", and {unnamed:,} more" if unnamed else "")
                + ".",
                "",
            ]
        )
    return lines


def _closing_issues_row(pull: PullRequest) -> list[str]:
    """The report's row naming the issues the pull request closes and how much of each a specialist was given; none
    for a review that gave no specialist them."""
    closing = pull.get("closing_issues")
    if closing is None:
        return []
    named = []
    for issue in closing["issues"]:
        name = f"{issue['repository']}#{issue['number']} ({issue['state'].lower()})"
        if not issue["same_repository"]:
            named.append(f"{name}, another repository's, not given")
        elif issue.get("unreadable"):
            named.append(f"{name}, unreadable to the reviewer's account, not given")
        elif issue["body_given"] == issue["body_characters"]:
            named.append(f"{name}, {issue['body_characters']:,} characters, given whole")
        else:
            named.append(f"{name}, the first {issue['body_given']:,} of {issue['body_characters']:,} characters")
    left = closing["total"] - len(closing["issues"])
    if left:
        named.append(f"{left:,} more not given")
    return [f"| **Closing issues** | {_text('; '.join(named) or 'none')} |"]


def _finding_block(
    finding: Finding, label: str, *, repeats: str | None = None, status: Iterable[str] = ()
) -> list[str]:
    """One finding's collapsible block, headed by its display ID. `repeats` names the finding it repeats, and
    `status` holds the lines saying what this review found about it."""
    headline = (
        _text(finding["title"])
        if "title" in finding
        else f"<code>{_text(PurePosixPath(finding['path']).name)}:{finding['line']}</code>"
    )
    # A specialist's evidence is the added line itself, so it joins the line number instead of
    # repeating the location on a line of its own; other evidence stays after the body.
    added_prefix = f"{finding['path']}:{finding['line']} adds: "
    # A line of a changed document's extracted text also says where in the document it is.
    place = f" ({_text(finding['location'])})" if "location" in finding else ""
    if finding["evidence"].startswith(added_prefix):
        location = [
            f"> **Line {finding['line']}{place}:** {_evidence(finding['evidence'][len(added_prefix) :])} "
            f"| **Source:** {_text(finding['source'])}"
        ]
        evidence = []
    else:
        location = [f"> **Line:** {finding['line']}{place} | **Source:** {_text(finding['source'])}"]
        evidence = [">", f"> **Evidence:** {_evidence(finding['evidence'])}"]
    if "analyzer" in finding:
        evidence.extend([">", f"> **Analyzer:** {_analyzer_note(finding['analyzer'])}"])
    # The code the finding is about when it is not the anchor's own line, which is where to look.
    if cites_elsewhere(finding):
        location[-1] += "  "  # a Markdown hard break, so the two lines don't run together
        location.append(f"> **Cited:** {code_span(cited_place(finding['cited']))}")
    # Each status line but the last ends in a Markdown hard break, so the lines don't run together.
    status = [
        f"> {part}" + ("  " if part and not part.endswith("<br>") else "")
        for line in status
        for part in text_lines(line)
    ]
    if status:
        status[-1] = status[-1].rstrip()
    prefix = f"Repeats {repeats}: " if repeats else ""
    return [
        "<details open>",
        f"<summary>{label}. {prefix}[{_text(finding['category'])}] {headline}</summary>",
        "",
        *status,
        *([">"] if status else []),
        f"> **File:** {code_span(finding['path'])}  ",
        *location,
        ">",
        *_quote(finding["body"]),
        *evidence,
        "",
        "</details>",
        "",
    ]


def _headline_key(finding: Finding) -> tuple[str, str]:
    """A finding's file and headline, its title or else its body's first line, with runs of whitespace as one space
    and letter case folded: two findings with the same key are offered to the user as possibly the same, never
    taken as one."""
    headline = finding.get("title") or finding["body"].strip().split("\n", 1)[0]
    return finding["path"], " ".join(headline.split()).casefold()


class _Ledger:
    """What a report needs from a pull request's records: its ledger at the rendered version, each finding by version
    and ID, each disposition's rationale by version and ledger ID, and the flags on each entry."""

    def __init__(
        self, record: ReviewRecord, prior_records: Iterable[ReviewRecord], flags: Iterable[dict[str, Any]]
    ) -> None:
        self.version = record["review"]["version"]
        records = [*(item for item in prior_records if item["review"]["version"] < self.version), record]
        self.entries = record["ledger"] if "ledger" in record else ledger_history(records)[self.version]
        self.findings = {
            (item["review"]["version"], finding["id"]): finding for item in records for finding in item["findings"]
        }
        self.rationales = {
            (item["review"]["version"], disposition["finding_id"]): disposition["rationale"]
            for item in records
            for disposition in item.get("prior_dispositions", [])
        }
        initial = [item["review"]["version"] for item in records if item["review"]["mode"] == "initial"]
        self.start = max(initial) if initial else records[0]["review"]["version"]
        self.flags = flagged_entries(self.entries, flags, record["repository"], record["pull_request"]["number"])
        # The earlier records' hashes, which a flag must name its review by to say an entry is wrong, as the verdict
        # reads it (`set_aside_entries`).
        self.reviews = review_hashes(records[:-1])
        # Each finding of an entry a flag says is wrong, by its file and headline, with that flag: what a finding
        # matching it only by text is offered as a candidate against.
        self.wrong: dict[tuple[str, str], list[tuple[FindingReference, dict[str, Any]]]] = {}
        for entry in self.entries:
            for flag in self.wrong_flags(entry):
                for occurrence in self.occurrences(entry):
                    key = _headline_key(self.finding(occurrence["version"], occurrence["id"]))
                    self.wrong.setdefault(key, []).append((occurrence, flag))

    def wrong_flags(self, entry: LedgerEntry) -> list[dict[str, Any]]:
        """The flags on an entry that say its finding is wrong, whatever the entry's state: of a category that sets an
        entry aside, naming the review it was added against. A flag that does not, such as one left from an archive
        that started again, still has its **Flagged** line, but says nothing is wrong."""
        flags = self.flags.get(ledger_id(entry["version"], entry["id"]), [])
        return [
            flag for flag in flags if flag["category"] in SET_ASIDE_CATEGORIES and flag_anchored(flag, self.reviews)
        ]

    def occurrences(self, entry: LedgerEntry) -> list[FindingReference]:
        """Where an entry's finding was raised, then each repeat of it, by version and finding ID."""
        return [_reference(entry), *entry["repeats"]]

    def repeats_here(self, entry: LedgerEntry) -> list[FindingReference]:
        """The repeats the entry gained in the review reported."""
        return [repeat for repeat in entry["repeats"] if repeat["version"] == self.version]

    def set_aside(self, flagged: Mapping[str, Iterable[str]]) -> str:
        """Each entry the verdict set aside with its flags and the repeats of it this review raised, which the verdict
        does not count either, such as `v1 F001 (RF-000001; repeated here as v3 F002)`."""
        entries = {ledger_id(entry["version"], entry["id"]): entry for entry in self.entries}
        named = []
        for identifier, flags in flagged.items():
            repeats = ", ".join(
                display_id(item["version"], item["id"]) for item in self.repeats_here(entries[identifier])
            )
            text = ", ".join(_text(flag) for flag in flags) + (f"; repeated here as {repeats}" if repeats else "")
            named.append(f"{ledger_display_id(identifier)} ({text})")
        return ", ".join(named)

    def finding(self, version: int, identifier: str) -> Finding:
        finding = self.findings.get((version, identifier))
        if finding is None:
            raise RecordError(f"Review v{version} with finding {identifier} is missing from the archive")
        return finding

    def raised(self, entry: LedgerEntry) -> Finding:
        return self.finding(entry["version"], entry["id"])

    def order(self, entry: LedgerEntry) -> tuple[int, str, int, tuple[int, int]]:
        finding = self.raised(entry)
        return -SEVERITY_RANK[entry["severity"]], finding["path"].casefold(), finding["line"], _entry_key(entry)

    def judgment(self, entry: LedgerEntry) -> str:
        """The latest disposition's phrase, version, and rationale, such as `Addressed in v2: Fixed.`"""
        latest = entry["dispositions"][-1]
        rationale = self.rationales.get((latest["version"], ledger_id(entry["version"], entry["id"])))
        text = f"{DISPOSITION_PHRASES[latest['disposition']]} in v{latest['version']}"
        return f"{text}: {_prose(rationale)}" if rationale else f"{text}."

    def status(self, entry: LedgerEntry) -> list[str]:
        """An open or unverified entry's status line in a re-review, then a line for each flag on it."""
        if entry["version"] == self.version:
            lines = [f"**New in v{self.version}.**"]
        else:
            head = (
                f"**Unverified, raised in v{entry['version']}.**"
                if entry["state"] == "unverified"
                else f"**Open since v{entry['version']}.**"
            )
            judged = entry["dispositions"] and entry["dispositions"][-1]["version"] == self.version
            lines = [f"{head} {self.judgment(entry)}" if judged else f"{head} Last judged in v{entry['judged_in']}."]
        return lines + self.flag_lines(entry)

    def flag_lines(self, entry: LedgerEntry) -> list[str]:
        """A line for each flag on the entry, then, for an entry no flag says is wrong, a line for each such flag on
        another entry whose finding has the same file and headline: a candidate for the user to confirm with a flag of
        its own, which changes no count and no verdict."""
        flags = self.flags.get(ledger_id(entry["version"], entry["id"]), [])
        lines = [
            f"**Flagged:** {_text(flag['id'])} ({_text(flag['category'])}): {_prose(flag['body'])}" for flag in flags
        ]
        if self.wrong_flags(entry):
            return lines
        # Each flag and flagged finding once, however many of this entry's findings match it.
        offers: dict[tuple[str, int, str], str] = {}
        for occurrence in self.occurrences(entry):
            key = _headline_key(self.finding(occurrence["version"], occurrence["id"]))
            for flagged, flag in self.wrong.get(key, []):
                offers.setdefault((flag["id"], flagged["version"], flagged["id"]), flag["category"])
        return lines + [
            f"**Possibly flagged:** {_text(flag)} marks {display_id(version, finding)}, in the same file with the same "
            f"headline, as {_text(category)}; this finding counts until a flag names it too."
            for (flag, version, finding), category in offers.items()
        ]

    def counts(self) -> str:
        """Open entries, the version the oldest dates from, how many are flagged, and the entries addressed and
        unverified, with how many of those are flagged, such as `2 open since v1 (1 flagged), 1 addressed` or
        `none open, 3 unverified (1 flagged)`."""
        opened = [entry for entry in self.entries if entry["state"] == "open"]
        if opened:
            since = min(entry["version"] for entry in opened)
            text = f"{len(opened)} open" + (f" since v{since}" if since < self.version else "")
            flagged = sum(ledger_id(entry["version"], entry["id"]) in self.flags for entry in opened)
            parts = [text + (f" ({flagged} flagged)" if flagged else "")]
        else:
            parts = ["none open"]
        addressed = sum(
            entry["state"] == "closed" and entry["dispositions"][-1]["disposition"] == "addressed"
            for entry in self.entries
        )
        unchecked = [entry for entry in self.entries if entry["state"] == "unverified"]
        flagged = sum(ledger_id(entry["version"], entry["id"]) in self.flags for entry in unchecked)
        unverified = f"{len(unchecked)} unverified" + (f" ({flagged} flagged)" if flagged else "")
        parts.extend([f"{addressed} addressed"] * bool(addressed) + [unverified] * bool(unchecked))
        return ", ".join(parts)


def render_markdown(
    record: ReviewRecord,
    *,
    record_payload_hash: str,
    prior_records: Iterable[ReviewRecord] = (),
    model_names: dict[str, str] | None = None,
    flags: Iterable[dict[str, Any]] = (),
    unread_source_lines: int | None = None,
) -> str:
    """The Markdown report. Its findings are the ledger's open and unverified entries, each shown from the record
    that raised it, so a re-review needs the pull request's earlier records. `model_names` maps a reviewer's model
    identifier to the name the Reviewers table shows, and `flags` are the flag store's flags. Each reviewer that read no
    file of the source is noted whatever the change's size; with `unread_source_lines`, a change of at most that many
    lines is called small in the note."""
    pull = record["pull_request"]
    review = record["review"]
    adapter = review["adapter"]
    ledger = _Ledger(record, prior_records, flags)
    re_review = review["mode"] == "re-review"
    heading = f"# Code Review — {record['repository']}#{pull['number']}"
    if re_review:
        heading += f" (re-review v{review['version']})"
    lines = [
        heading,
        "",
        "| | |",
        "|---|---|",
        f"| **Title** | {_text(pull['title'])} |",
        (
            f"| **Branch** | {_code_cell(pull['head_ref'])} → {_code_cell(pull['base_ref'])} |"
            if pull.get("head_ref")
            else f"| **Base** | {_code_cell(pull['base_ref'])} |"
        ),
        f"| **URL** | {_navigation_url(pull['url']) or _text(pull['url'])} |",
        *_description_row(pull),
        *_closing_issues_row(pull),
        *_ci_row(pull),
        f"| **Reviewed** | {_reviewed_at(review['reviewed_at'])} |",
        f"| **Verdict** | {_label(review['verdict'])}{', ' + ledger.counts() if re_review else ''} |",
        *([f"| **Scope** | {_prose(describe_scope(review['scope']), table=True)} |"] if "scope" in review else []),
        "",
    ]
    set_aside = review.get("flagged", {})
    if set_aside:
        lines.extend(
            [
                "> **Set aside:** the verdict does not count these open or unverified findings, which a flag says are "
                f"a false positive or an incorrect claim; each is still listed below: {ledger.set_aside(set_aside)}.",
                "",
            ]
        )
    fallback = review.get("snapshot", {}).get("diff")
    if fallback is not None:
        lines.extend(
            [
                f"> **Large change:** GitHub's diff endpoint refuses a diff over {_text(fallback['limit'])}, so this "
                f"review read the diff from {DIFF_SOURCES[fallback['source']]}.",
                "",
            ]
        )
    coverage: Coverage = review.get("coverage") or {"unavailable_sources": []}
    unavailable = coverage["unavailable_sources"]
    if unavailable:
        lines.extend(
            [
                "> **Not reviewed in full:** reviewers were not given these changed files whole: "
                f"{_unavailable_text(coverage)}.",
                "",
            ]
        )
    unreviewed = coverage.get("unreviewed_files", {})
    if unreviewed:
        lines.extend(
            [
                "> **Not read:** these changed files are binary files of a type the review does not read, so reviewers "
                "saw only that they changed, and they do not make the review incomplete: "
                + ", ".join(f"{code_span(path)} ({code_span(suffix)})" for path, suffix in unreviewed.items())
                + ".",
                "",
            ]
        )
    uncovered = coverage.get("uncovered_files", [])
    if uncovered:
        lines.extend(
            [
                "> **Not reviewed:** no specialist covers these changed files, and the reviewer manifest sets "
                "`uncovered` to `ignore`, so no reviewer saw them: "
                + ", ".join(code_span(path) for path in uncovered)
                + ".",
                "",
            ]
        )
    documents = coverage.get("documents_without_reviewer", [])
    if documents:
        lines.extend(
            [
                "> **No document reviewer:** the repository's own reviewer was given these changed documents with the "
                "rest of the change, and no document reviewer read them: "
                + ", ".join(code_span(path) for path in documents)
                + ".",
                "",
            ]
        )
    lines.extend(_entries_notes(record))
    lines.extend(_dispatch_notes(review))
    lines.extend(_diff_notes(review))
    lines.extend(_unread_source(review, unread_source_lines))
    lines.extend(["---", "", "## Summary", "", _summary(review), "", "## Findings", ""])
    lines.extend(_findings_section(ledger, re_review))
    lines.extend([*_noted_section(record), *_comments_section(record), *_ci_section(record)])
    names = model_names or {}
    mapped: list[str] = []
    if review.get("reviewers"):
        lines.extend(
            [
                "## Reviewers",
                "",
                "| Reviewer | Focus | Model | Files | Findings | Retries | Time | Files read | Searches |",
                "|----------|-------|-------|-------|----------|---------|------|------------|----------|",
            ]
        )
        for reviewer in review["reviewers"]:
            focus = reviewer["category"] + (" (dispositions only)" if reviewer["dispositions_only"] else "")
            model = reviewer.get("model", "-")
            if model in names and model not in mapped:
                mapped.append(model)
            # The effort the reviewer started at shares the model's column, so a report of a record without one
            # reads as before.
            effort = f" ({reviewer['effort']} effort)" if "effort" in reviewer else ""
            lines.append(
                f"| {_code_cell(reviewer['id'])} | {_text(focus)} "
                f"| {_text(names.get(model, model)) if 'model' in reviewer else '-'}{effort} "
                f"| {reviewer['files']} "
                f"| {reviewer['findings']} | {reviewer['retries']} | {_duration(reviewer.get('seconds'))} "
                f"| {_files_read(reviewer)} | {_searches(reviewer)} |"
            )
        lines.append("")
        if any("files_read" in reviewer for reviewer in review["reviewers"]):
            lines.extend([READ_COUNTS_LEGEND, ""])
    lines.extend(
        [
            "---",
            "",
            "<details>",
            "<summary><strong>Review Details</strong></summary>",
            "",
            "| | |",
            "|---|---|",
            f"| **Mode** | {review['mode']} v{review['version']} |",
            *(
                [f"| **Dispatch** | {review['dispatch']}{', not attested' * _unattested(review)} |"]
                if "dispatch" in review
                else []
            ),
            *([f"| **Runtime** | {review['runtime']} |"] if "runtime" in review else []),
            *([f"| **Snapshot** | {describe_snapshot(review['snapshot'])} |"] if "snapshot" in review else []),
            *(
                [f"| **Skill audit measured with** | {_cell(describe_measured_with(measured))} |"]
                if "snapshot" in review and (measured := review["snapshot"].get("measured_with")) is not None
                else []
            ),
            f"| **Adapter** | {_code_cell(adapter['name'])} ({adapter['scope']}) |",
            *([f"| **Reviewer source** | {_cell(describe_reviewer_source(adapter))} |"] if "source" in adapter else []),
            f"| **Reviewer** | {_text(adapter['reviewer'])} ({adapter['status']}) |",
            # The Reviewers table shows a configured name in place of each mapped model identifier, kept here.
            *(
                [
                    "| **Reviewer models** | "
                    + "; ".join(f"{_text(names[model])}: {_code_cell(model)}" for model in mapped)
                    + " |"
                ]
                if mapped
                else []
            ),
            f"| **Base SHA** | `{pull['base_sha']}` |",
            f"| **Reviewed HEAD** | `{pull['head_sha']}` |",
            f"| **Record payload SHA-256** | `{record_payload_hash}` |",
            "",
            "</details>",
            "",
            f"<!-- reviewed_head_sha: {pull['head_sha']} -->",
            "",
        ]
    )
    return "\n".join(lines)


def _findings_section(ledger: _Ledger, re_review: bool) -> list[str]:
    """Every open and unverified entry, grouped by severity, each shown from the finding that raised it with this
    review's repeats of it nested inside; then, in a re-review, the entries closed since the latest initial review.
    Only a re-review says what changed on each entry."""
    shown = [entry for entry in ledger.entries if entry["state"] != "closed"]
    # With nothing open the report says so, and a re-review still names what it closed below.
    lines: list[str] = [] if shown else ["No open findings." if re_review else "No findings.", ""]
    for severity, title in SEVERITY_SECTIONS:
        group = sorted((entry for entry in shown if entry["severity"] == severity), key=ledger.order)
        if not group:
            continue
        # The count is of entries, as the ledger counts them; this review's repeats of them are named beside it.
        repeated = sum(len(ledger.repeats_here(entry)) for entry in group)
        count = (
            f"{len(group)} issue{'s' * (len(group) != 1)}, {repeated} repeat{'s' * (repeated != 1)}"
            if repeated
            else str(len(group))
        )
        lines.extend(["<details open>", f"<summary><strong>{title} ({count})</strong></summary>", ""])
        for entry in group:
            label = display_id(entry["version"], entry["id"])
            block = _finding_block(
                ledger.raised(entry), label, status=ledger.status(entry) if re_review else ledger.flag_lines(entry)
            )
            for repeat in ledger.repeats_here(entry):
                block[-2:-2] = _finding_block(
                    ledger.finding(repeat["version"], repeat["id"]),
                    display_id(repeat["version"], repeat["id"]),
                    repeats=label,
                )
            lines.extend(block)
        lines.extend(["</details>", ""])
    closed = sorted((entry for entry in ledger.entries if entry["state"] == "closed"), key=ledger.order)
    if re_review and closed:
        lines.extend(["<details>", f"<summary><strong>Addressed since v{ledger.start}</strong></summary>", ""])
        for entry in closed:
            finding = ledger.raised(entry)
            title = f" {_text(finding['title'])}," if "title" in finding else ""
            location = code_span(f"{finding['path']}:{finding['line']}")
            item = (
                f"- **{display_id(entry['version'], entry['id'])}.** {_label(entry['severity'])} "
                f"[{_text(entry['category'])}]{title} {location}. {ledger.judgment(entry)}"
            )
            lines.extend(part if index == 0 else f"  {part}" for index, part in enumerate(text_lines(item)))
        lines.extend(["", "</details>", ""])
    return lines


def _addressed(dispositions: list[CommentDisposition]) -> str:
    addressed = sum(1 for disposition in dispositions if disposition["disposition"] == "addressed")
    return f"**{addressed}/{len(dispositions)} addressed**"


def _may_be_published(json_path: Path) -> bool:
    """Whether a record may be in place at `json_path`, True too where the disk cannot say."""
    try:
        return file_presence.is_occupied(json_path)
    except OSError:
        return True


def write_record_pair(
    json_path: Path,
    markdown_path: Path,
    record: ReviewRecord,
    *,
    prior_records: Iterable[ReviewRecord] = (),
    model_names: dict[str, str] | None = None,
    flags: Iterable[dict[str, Any]] = (),
    unread_source_lines: int | None = None,
) -> ReviewRecord:
    """Write a record's Markdown report, then its JSON record, so a process that ends between the two leaves a report
    alone, which no reader takes for a review, and never a record without its report. A failed write takes the report
    back, unless the record is in place all the same, as when an interrupt lands once it is."""
    validate_record(record)
    payload_sha = payload_hash(record)
    markdown = render_markdown(
        record,
        record_payload_hash=payload_sha,
        prior_records=prior_records,
        model_names=model_names,
        flags=flags,
        unread_source_lines=unread_source_lines,
    )
    markdown_sha = sha256_text(markdown)
    persisted = copy.deepcopy(record)
    persisted["artifacts"] = {
        "payload_sha256": payload_sha,
        "markdown_sha256": markdown_sha,
    }
    validate_record(persisted)
    atomic_write_text(markdown_path, markdown)
    try:
        atomic_write_json(json_path, persisted, validator=validate_record)
    except BaseException:
        if not _may_be_published(json_path):
            markdown_path.unlink(missing_ok=True)
        raise
    return persisted


def record_artifacts(record: ReviewRecord) -> Artifacts | None:
    """A validated record's artifact hashes, or None when it has none: a null `artifacts` reads as absent."""
    return record.get("artifacts")


def artifact_hashes(record: ReviewRecord) -> Artifacts:
    """A validated record pair's artifact hashes, which a record that has none fails to be."""
    artifacts = record_artifacts(record)
    if artifacts is None:
        raise RecordError("Review record has no artifact hashes")
    return artifacts


# The refusal of a record whose report is not there, with the step to take.
MISSING_REPORT = (
    "Review record {record} has no report {report} beside it: restore the report from a backup, or, if this is the "
    "newest version, move the record out of the folder and run finalize --run on its run folder again, or prepare the "
    "pull request again when that run is gone"
)


def validate_record_pair(json_path: Path, markdown_path: Path) -> ReviewRecord:
    """A record pair's validated record, once its Markdown holds the hashes its JSON records. A Markdown that is not
    there is a RecordError naming both files and the remedy. Anything but a regular file in either one's place, such
    as a FIFO, whose open would wait for a writer, is `file_presence.NotAFile`, an OSError, judged before anything
    opens it, as read_json judges the JSON side."""
    record = validate_record(read_json(json_path))
    artifacts = artifact_hashes(record)
    if not file_presence.is_present(markdown_path):  # NotAFile for a FIFO or a folder, before anything opens it
        raise RecordError(MISSING_REPORT.format(record=json_path, report=markdown_path.name))
    try:
        markdown = markdown_path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        # Bad content, as a JSON side read_json refuses is: a RecordError its callers fail that one record with.
        raise RecordError(f"Review Markdown {markdown_path} is not UTF-8: {exc}") from exc
    if payload_hash(record) != artifacts["payload_sha256"]:
        raise RecordError("Review JSON payload hash mismatch")
    if sha256_text(markdown) != artifacts["markdown_sha256"]:
        raise RecordError("Review Markdown hash mismatch")
    expected_marker = f"Record payload SHA-256** | `{artifacts['payload_sha256']}`"
    if expected_marker not in markdown:
        raise RecordError("Review Markdown does not reference the JSON payload hash")
    return record


def another_review(json_path: Path, record: ReviewRecord, record_sha256: str) -> str | None:
    """Why `record`, read at `json_path`, is not the review recorded there, whose `payload_hash` was `record_sha256`,
    for a refusal that goes on with the step to take, or None when it is."""
    if payload_hash(record) == record_sha256:
        return None
    return f"The archive moved since this review was recorded: {json_path} holds another review"
