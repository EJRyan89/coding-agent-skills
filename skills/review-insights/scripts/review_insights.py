"""Create reproducible insights from validated structured review records, and record decisions on them.

    scope       name the configured repository the working directory is in, and the default repository set, each
                with the report arguments that choose it
    report      analyze the configured archive for a date range and repository scope; write insights.json and .md,
                the synthesis input and context beside them, and the run the synthesis agent works in
    synthesize  check or record an analyst agent's synthesis result in its report
    decide      record one recommendation's decision in a report; an accepted one resolves its linked flags
    decide-custom
                record one decision for every custom-candidate analyzer recommendation of a report together

Every command prints machine-readable lines.

Exit status:
  0  the command succeeded
  1  a last line FAILED <reason>
  2  a usage error, such as a malformed date

There are two kinds of recommendation. A category recommendation covers every finding in one finding category. An
analyzer recommendation covers the findings reviewers said one diagnostic analyzer rule could catch: a rule in an
analyzer the repository already has but does not enforce (available), a rule in an established analyzer it does not
use (known), or a pattern no rule covers yet (custom-candidate). Analyzer recommendations are ranked in that order,
because enforcing a rule the repository already has is the cheapest way to stop a recurring finding. A finding with
analyzer coverage belongs to its category recommendation and to its analyzer recommendation. An available or known
rule is one recommendation by its rule ID, whatever coverage and tool its findings named, shown under the cheapest
coverage they gave and the tool most of those named, with its findings counted by coverage and tool; a custom-candidate
is one by its tool and pattern.

A finding is counted once across the reviews that carry it, by its ledger entry: a finding a review linked as a
repeat counts with the finding it repeats, from the earliest review in range that carries either.

A flag is linked to a recommendation when the flag is open, names a repository, pull request, review version,
and finding, and that finding, or the finding it repeats or one that repeats it, is among the recommendation's
findings. Finding IDs restart in every review, so a flag is never matched against another review's finding. A
synthesized recommendation links instead the open flags its synthesis named, whether or not they name a finding. Links
are computed when the report is written, so `decide` resolves exactly the flags it listed. A decision is recorded in
the report before any flag is resolved, so a flag store that fails partway leaves the decision recorded with the flags
it did resolve, and deciding again resolves the rest. A report, its Markdown, or a flag store the decision resolves
flags in that is read-only, and a report or Markdown that is not a file, is refused before anything is written, the
lock's folder beside the report included, by every command that writes a report, and so is any of them whose folder
takes no new file; `report` refuses the synthesis input and context beside the report the same way.

Every command that writes a report holds its directory's lock from reading it to writing it, so two runs at once never
lose each other's decisions.

A report also carries consistency signals computed from the archive alone (`review_signals.py`): severity drift,
verdicts that changed without a code change, and reviewer disagreement, with the guidance overlap and
unsupplied-reference candidates `review_guidance.py` finds in the guidance text read from each repository's configured
checkout. They are evidence for the synthesis and the user, never decided.

Each recommendation also counts its findings by the reviewer that raised them and the model that reviewer ran on,
read from the review record: a finding raised by several reviewers counts for each, and a reviewer whose record
names no model counts under `unknown`. Beside the flags, each count says how many of those findings a later review
judged addressed and how many still present, read from the pull request's finding ledger whatever the range, so
acceptance shows without anyone flagging.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import hashlib
import os
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, NamedTuple

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

import calendar_date
import file_presence
import json_writer
import review_guidance
import review_signals
import review_synthesis as synthesis_stage
import whole_number
from atomic_file import is_read_only, refusal_reason_when_replaced, refuse_uncreatable, replaced_file
from flat_text import flat_text, single_line
from git_client import GitClient, GitError
from markdown_literal import markdown_line
from path_containment import resolved_path, within
from path_keys import name_key, path_order
from review_analyzers import rule_key, tool_key
from review_archive import (
    ArchiveError,
    every_version,
    pull_directory,
    pulls_directory,
    record_files,
    record_paths,
)
from review_config import (
    PI_HOST,
    RUNTIME_HOSTS,
    ConfigurationError,
    load_config,
    refuse_pi,
    resolve_repositories,
    selected_repository_set,
    validate_repository_identity,
)
from review_flags import (
    FlagAlreadyResolved,
    FlagError,
    default_flags_path,
    load_store,
    refuse_in_skills_directory,
    refuse_read_only,
    resolve_flag,
    store_lock,
)
from review_io import PersistenceError, ResourceLock, atomic_write_text, read_json
from review_records import (
    ANALYZER_COVERAGES,
    Analyzer,
    Finding,
    FindingReference,
    RecordError,
    ReviewRecord,
    artifact_hashes,
    finding_reference,
    flag_anchored,
    ledger_history,
    review_hashes,
    source_parts,
    valid_analyzer,
    validate_record_pair,
)
from review_synthesis import FindingKey, Pair, review_key
from skill_roots import skills_directory_holding
from typed_fields import FieldError

# Codex's sandbox refuses this write, so runtime_support derives write-outside-workspace for the skill.
WRITES_OUTSIDE_WORKSPACE = "each report, in the summary folder the code-review configuration names"
# Version 2 adds each recommendation's decision_history and linked_flags. Version 3 links a flag only to the
# finding in the review version it names; earlier reports linked it to whatever finding had its ID in the latest
# review, so their links are dropped when read, and a decision on one resolves no flag until it is regenerated.
# Version 4 adds each recommendation's reviewers breakdown; an earlier report has none until it is regenerated.
# Version 5 adds each recommendation's kind and the analyzer recommendations; every earlier one is a category one.
# Version 6 adds each reviewer row's addressed and still_present counts; an earlier report's rows have null for both
# until it is regenerated.
# Version 7 adds the report's synthesis and its synthesized recommendations; an earlier report has no synthesis until
# it is regenerated.
# Version 8 adds next_recommendation_number, the first REC- number the report has never given, so a subject a
# regeneration drops never has its ID given to another; an earlier report gains the number after every ID it holds.
# Version 9 adds the report's signals; an earlier report has none until it is regenerated.
# Version 10 groups the analyzer recommendations of an `available` or `known` rule by its rule ID alone and adds
# each analyzer recommendation's tools, its findings counted by coverage and tool; an earlier one counts all of its
# findings under its own coverage and tool, and a regeneration folds the earlier recommendations of one rule into one.
# Version 11 adds not_raised, the decided recommendations the report's records no longer raise, and missing_records, the
# records an earlier run of the report analyzed that the archive no longer holds; an earlier report has neither.
SCHEMA_VERSION = 11
READABLE_SCHEMA_VERSIONS = {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11}
UNKNOWN_MODEL = "unknown"
# The reads outside the checkout whose guidance review_guidance reads through a tree reader, each with why: none reads a
# file of a repository the skill examines. The code-review pipeline's own store, never a checkout under review, is read
# through ejryan89-code-review-core's readers: the configuration itself (the --config the user names, else
# CODE_REVIEW_CONFIG, else its file under the home), the record archive under the configuration's archive_root, and the
# flag store (CODE_REVIEW_FLAGS, else its file in the home's code-review folder, whatever the configuration says). The
# tree reader is bound to a checkout's guidance, which none of them lies in.
TREE_READ_ALLOWED = {
    "named_scope": (
        "reads the code-review configuration the user names with --config, else where CODE_REVIEW_CONFIG or the home "
        "places it: the pipeline's own store",
        ("main",),
    ),
    "working_scope": (
        "reads the code-review configuration the user names with --config, else where CODE_REVIEW_CONFIG or the home "
        "places it: the pipeline's own store",
        ("main",),
    ),
    "RecordPairs.read": (
        "reads a review record pair under the configured archive_root: the pipeline's own store. It is reached through "
        "an instance, so its callers are not read; dated_records and _review_history call it with a pair they found"
    ),
    "dated_records": (
        "lists a repository's review records under the configured archive_root: the pipeline's own store",
        ("create_report", "period_lines"),
    ),
    "refuse_absent_archive": (
        "asks whether a repository's folder of reviews is under the configured archive_root: the pipeline's own store",
        ("Coverage.listing", "create_report"),
    ),
    "_review_history": (
        "lists a pull request's review versions under the configured archive_root: the pipeline's own store",
        ("read_ledgers", "anchored_flags"),
    ),
    "load_report": (
        "reads an insights report the skill wrote under the configured summary_root, or one the user names: the "
        "skill's own output",
        ("Coverage.listing", "_run_synthesize", "create_report", "decide", "decide_custom", "synthesize"),
    ),
    "report_from_config": (
        "reads the code-review configuration the user names with --config, else where CODE_REVIEW_CONFIG or the home "
        "places it, and the flag store where CODE_REVIEW_FLAGS or the home places it: the pipeline's own store",
        ("_run_report",),
    ),
    "_open_flags": (
        "reads the flag store where CODE_REVIEW_FLAGS places it, else in the home's code-review folder, for the flags "
        "a recommendation links: the pipeline's own store",
        ("decide", "decide_custom"),
    ),
    "_refuse_store_with_open": (
        "reads the flag store where CODE_REVIEW_FLAGS places it, else in the home's code-review folder, for whether a "
        "flag a decision names is still open: the pipeline's own store",
        ("decide", "decide_custom"),
    ),
    "_refuse_unchangeable_store": (
        "whether the flag store where CODE_REVIEW_FLAGS places it, else in the home's code-review folder, is read-only "
        "or in a folder that takes no new file: the pipeline's own store",
        ("_refuse_store_with_open", "_refuse_unchangeable_decision"),
    ),
    "_resolve_recorded": (
        "resolves a flag in the flag store where CODE_REVIEW_FLAGS places it, else in the home's code-review folder, "
        "reading it first: the pipeline's own store",
        ("decide", "decide_custom"),
    ),
    "current_repository": (
        "compares the working directory and git's common directory with each configured checkout path, resolved, to "
        "choose the repository; it reads no file of a checkout",
        ("working_scope",),
    ),
    "create_report": (
        "whether the insights report the skill wrote earlier is there: the skill's own output",
        ("report_from_config",),
    ),
    "refuse_unchangeable": (
        "whether the insights report, its Markdown, and the synthesis files the skill wrote earlier beside it can be "
        "replaced: the skill's own output",
        ("write_report", "create_report", "_existing_report_lock", "_refuse_unchangeable_decision"),
    ),
    "refuse_uncreatable_target": (
        "whether the folder of the report, its Markdown, or the flag store a decision resolves flags in takes the copy "
        "a replace writes: the skill's own output and the code-review flag store",
        ("refuse_unchangeable", "_refuse_unchangeable_store"),
    ),
    "synthesize": (
        "compares the synthesis result path the agent gives with the one the report named, and reads that result: "
        "the skill's own run",
        ("_run_synthesize",),
    ),
    "_existing_report_lock": (
        "whether the insights report the user names is a file before its lock is made: the skill's own output",
        ("decide", "decide_custom", "synthesize"),
    ),
}
REVIEWER_FIELDS = {"reviewer", "model", "findings", "flagged_findings", "addressed", "still_present"}
OUTCOMES = ("addressed", "still_present")
EVIDENCE_FIELDS = {"repository", "pull_number", "review_version", "finding_id", "path", "line", "title"}
DECISIONS = ("accepted", "rejected", "deferred")
KINDS = ("category", "analyzer", "synthesized")
SET_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
REC_ID = re.compile(r"REC-(\d{3,})")
EXAMPLES_PRINTED = 3
# What a refused report lock tells the user to keep on a local disk: the report sits under `summary_root`.
REPORT_LOCK_PLACE = "the review-insights reports"
# The files a pending synthesis stages beside its report, which a report write replaces before the report.
SYNTHESIS_FILES = (synthesis_stage.CONTEXT_NAME, synthesis_stage.INPUT_NAME)
EVIDENCE_RENDERED = 10
# The options whose values are a subject as a report printed it or a note as the user gave it, each with how many
# values it takes. Such a value may begin with `-`, which argparse would read as an option, so each is bound to its
# option before parsing (see bound_values).
BOUND_OPTIONS = {"--category": 1, "--synthesized": 1, "--note": 1, "--analyzer": 3}
# Joins the analyzer's three bound values; no command-line argument can hold it.
BOUND_SEPARATOR = "\0"


class InsightError(ValueError):
    pass


EXPECTED_ERRORS = (
    InsightError,
    ConfigurationError,
    FlagError,
    PersistenceError,
    review_guidance.GuidanceError,
    OSError,
    # A value the report or its synthesis stage writes that no JSON file can hold.
    json_writer.JsonWriteRefused,
)
SCRIPT = Path(__file__).resolve()


@dataclass
class Ledgers:
    """Each finding's ledger entry, keyed like a finding by the version and ID where the entry first appeared, each
    entry's outcome, and each pull request's review hashes by version, keyed by lowercase repository and number (see
    read_ledgers). A finding with no entry is its own."""

    entries: dict[FindingKey, FindingKey]
    outcomes: dict[FindingKey, str]
    reviews: dict[tuple[str, int], dict[int, str]] = field(default_factory=dict)

    def entry(self, key: FindingKey) -> FindingKey:
        return self.entries.get(key, key)


@dataclass
class Services:
    """External effects, replaceable in tests."""

    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    flags_path: Callable[[], Path] = default_flags_path
    cwd: Callable[[], Path] = Path.cwd
    git_common_dir: Callable[[Path], Path | None] = lambda directory: GitClient().rev_parse_path(
        "--git-common-dir", directory=directory
    )
    guidance_reader: review_guidance.Reader = field(default_factory=review_guidance.Reader)
    report_lock: Callable[[Path], AbstractContextManager[object]] = lambda json_path: ResourceLock(
        json_path.parent / ".locks" / "insights.lock", place=REPORT_LOCK_PLACE, work="step on this insights report"
    )
    # The environment the session runs in, which says whether Pi started it (review_config.refuse_pi).
    environ: Mapping[str, str] = field(default_factory=lambda: os.environ)


def current_repository(config: dict[str, Any], services: Services) -> str | None:
    """The configured repository whose `checkout_path` holds the working directory, or whose main checkout a worktree
    there belongs to; the innermost when checkouts nest. Git names the common directory as it was given, so its `.git`
    is recognized as the folder holding it compares names: `.GIT` is one only where that folder folds case."""
    directory = services.cwd()
    candidates = [directory]
    try:
        common = services.git_common_dir(directory)
    except GitError as exc:
        raise InsightError(f"git could not read the checkout at {directory.as_posix()}: {exc}") from exc
    if common is not None and name_key(common.name, common.parent) == ".git":
        candidates.append(common.parent)
    matches = [
        (len(str(resolved_path(entry["checkout_path"]))), identity)
        for identity, entry in config["repositories"].items()
        if entry.get("checkout_path")
        and any(within(resolved_path(item), resolved_path(entry["checkout_path"])) for item in candidates)
    ]
    return max(matches)[1] if matches else None


def report_set_name(
    config: dict[str, Any], *, repositories: list[str] | None, repository_set: str | None
) -> tuple[str, list[str]]:
    """The name of the folder a report of this scope is written under, and the repositories it covers, resolved and
    refused as `report` resolves and refuses them. An explicit repository list is summarized under a stable digest of
    the list, so it never shares a set's directory and decision history."""
    selected = resolve_repositories(
        config, explicit=repositories, repository_set=repository_set, operation="review-insights"
    )
    name = (
        "repositories-" + hashlib.sha256(",".join(sorted(selected)).encode("utf-8")).hexdigest()[:12]
        if repositories is not None
        else selected_repository_set(config, repository_set=repository_set, operation="review-insights")
    )
    return name, selected


def report_set_root(summary_root: Path, repository_set: str) -> Path:
    """The folder under `summary_root` the set's reports are written in, one per period."""
    if not SET_NAME.fullmatch(repository_set):
        raise InsightError("Repository-set name is invalid")
    return outside_skill_directories(summary_root) / repository_set


def current_day(services: Services) -> date:
    """Today in UTC: the last day of a report given no end, and the last a next start is offered for."""
    return services.now().date()


def period_lines(
    config: dict[str, Any],
    repository_set: str,
    repositories: list[str],
    choice: str,
    *,
    today: date,
    pairs: RecordPairs,
) -> list[str]:
    """`NO_PERIOD <choice>` when the set has no report. Otherwise `LAST_PERIOD <choice> <start> <end>`, the latest
    period it has one for; `NEXT_START <choice> <date>`, the day after the last one its reports cover (see
    Coverage.through), or `NOTHING_NEW <choice>` when that day is after today; and a `LATE_REVIEWS <choice> <start>
    <end> <count>` line for each period to report again (see Coverage.late). What cannot be read gives
    `PERIOD_UNREADABLE <choice> <reason>` in place of all but the first, or, when it is a report only the last lines
    need, `LATE_UNREADABLE <choice> <reason>` in theirs, so it stops no other choice."""
    periods = synthesis_stage.recorded_periods(report_set_root(Path(config["summary_root"]), repository_set))
    found = synthesis_stage.latest(periods)
    if found is None:
        return [f"NO_PERIOD {choice}"]
    line = f"LAST_PERIOD {choice} {found.start.isoformat()} {found.end.isoformat()}"
    try:
        reviews = dated_records(Path(config["archive_root"]), repositories, pairs)
        coverage = Coverage(Path(config["archive_root"]), repositories, reviews)
        covered, _ = synthesis_stage.covers_latest(periods, coverage.through) or (found.end, found)
    except EXPECTED_ERRORS as exc:
        return [line, f"PERIOD_UNREADABLE {choice} {exc}"]
    offered = (
        f"NOTHING_NEW {choice}"
        if covered >= today
        else f"NEXT_START {choice} {(covered + timedelta(days=1)).isoformat()}"
    )
    try:
        late = [
            f"LATE_REVIEWS {choice} {period.start.isoformat()} {period.end.isoformat()} {count}"
            for period, count in coverage.late(periods, covered)
        ]
    except EXPECTED_ERRORS as exc:
        late = [f"LATE_UNREADABLE {choice} {exc}"]
    return [line, offered, *late]


def named_scope(
    config_path: Path | None, services: Services, *, repositories: list[str] | None, repository_set: str | None
) -> list[str]:
    """`scope` given the scope a report will name: only that scope's period lines, as the choice `named`."""
    config = load_config(config_path)
    name, selected = report_set_name(config, repositories=repositories, repository_set=repository_set)
    return period_lines(config, name, selected, "named", today=current_day(services), pairs=RecordPairs())


def working_scope(config_path: Path | None, services: Services) -> list[str]:
    """`scope`: the repository the working directory suggests, and the set a report uses when none is named, each
    followed by a `SCOPE_ARGUMENTS` line with the `report` arguments that choose it and the lines of `period_lines`
    for the folder that report is written under. A repository identity and a set name hold no character a shell
    expands, so each passes as printed."""
    config = load_config(config_path)
    name = selected_repository_set(config, repository_set=None, operation="review-insights")
    members = resolve_repositories(config, explicit=None, repository_set=None, operation="review-insights")
    current = current_repository(config, services)
    today, pairs = current_day(services), RecordPairs()
    default = [
        f"DEFAULT_SET {name} {','.join(members)}",
        f'SCOPE_ARGUMENTS default --repository-set "{name}"',
        *period_lines(config, name, members, "default", today=today, pairs=pairs),
    ]
    if current is None:
        return ["NO_CURRENT_REPOSITORY", *default]
    # A set of just this repository keeps its reports, and their decisions, where that set's reports already are;
    # an explicit repository list is summarized apart from every set.
    alone = sorted(
        (set_name != name, set_name)
        for set_name, repositories in config["repository_sets"].items()
        if [item.lower() for item in repositories] == [current.lower()]
    )
    chosen = f'--repository-set "{alone[0][1]}"' if alone else f'--repository "{current}"'
    folder, selected = (
        report_set_name(config, repositories=None, repository_set=alone[0][1])
        if alone
        else report_set_name(config, repositories=[current], repository_set=None)
    )
    return [
        f"CURRENT_REPOSITORY {current} set={alone[0][1] if alone else 'none'}",
        f"SCOPE_ARGUMENTS current {chosen}",
        *period_lines(config, folder, selected, "current", today=today, pairs=pairs),
        *default,
    ]


def parse_date(value: str) -> date:
    """An argparse type: a malformed date is a usage error, rejected before any work starts."""
    found = calendar_date.parse(value)
    if found is None:
        raise argparse.ArgumentTypeError(f"invalid ISO date: {value!r}; write it as YYYY-MM-DD")
    return found


class RecordPairs:
    """The review record pairs a report reads, each validated once by its JSON path however many stages read it."""

    def __init__(self) -> None:
        self.validated: dict[Path, ReviewRecord] = {}

    def read(self, json_path: Path) -> ReviewRecord:
        if json_path not in self.validated:
            self.validated[json_path] = validate_record_pair(json_path, json_path.with_suffix(".md"))
        return self.validated[json_path]


class DatedRecord(NamedTuple):
    """A review record of the archive, with the day it was reviewed on, in UTC."""

    day: date
    path: Path
    record: ReviewRecord


def dated_records(archive_root: Path, repositories: list[str], pairs: RecordPairs) -> list[DatedRecord]:
    """Every review record of the repositories, each pair validated, so `pairs` holds them all for the stages after
    this one."""
    normalized = [validate_repository_identity(value) for value in repositories]
    if not normalized or len(set(normalized)) != len(normalized):
        raise InsightError("Repositories must be a non-empty unique list")
    records = []
    for repository in normalized:
        for json_path in record_files(archive_root, repository):
            try:
                record = pairs.read(json_path)
                reviewed = calendar_date.required_moment(record["review"]["reviewed_at"]).date()
            except (KeyError, ValueError, OSError, RecordError, PersistenceError) as exc:
                raise InsightError(f"Invalid review pair {json_path}: {exc}") from exc
            records.append(DatedRecord(reviewed, json_path, record))
    return records


def collect_records(reviews: Iterable[DatedRecord], start: date, end: date) -> list[tuple[Path, ReviewRecord]]:
    """The records reviewed in the range."""
    records = [(path, record) for day, path, record in reviews if start <= day <= end]
    return sorted(records, key=lambda item: path_order(item[0]))


class Listing(NamedTuple):
    """What a period's report was made from: its repositories, lowercase, and the reviews it lists, each as
    `_record_key` names it."""

    repositories: set[str]
    reviews: set[tuple[str, int, int, str]]


class Coverage:
    """Which reviews of a scope the reports of its set hold, read from the reports and the archive. Each report is read
    once, when a question needs it, and one made from reviews of a repository of the scope the archive has no folder for
    is refused (see refuse_absent_archive), since no later review of it can be seen."""

    def __init__(self, archive_root: Path, repositories: Iterable[str], reviews: Iterable[DatedRecord]) -> None:
        self.archive_root = archive_root
        self.repositories = {repository.lower() for repository in repositories}
        self.reviews = [(day, _review_identity(record)) for day, _, record in reviews]
        self.listings: dict[synthesis_stage.Period, Listing] = {}

    def listing(self, period: synthesis_stage.Period) -> Listing:
        if period not in self.listings:
            report = load_report(period.report)
            named = [record for record in report["records"] if record["repository"].lower() in self.repositories]
            refuse_absent_archive(period.report, self.archive_root, named)
            self.listings[period] = Listing(
                {repository.lower() for repository in report["repositories"]}, {_record_key(record) for record in named}
            )
        return self.listings[period]

    def through(self, period: synthesis_stage.Period) -> date:
        """The last day the period's report covers: its own last day, or the day before the first review recorded after
        the report was made, which is the day before the period for a review on its first day. Only a review no earlier
        than the day of the last one the report lists ends its cover; `late` counts the others. A review of a repository
        the report was not made of does not count."""
        listing = self.listing(period)
        dated = [
            (day, key in listing.reviews)
            for day, key in self.reviews
            if period.start <= day <= period.end and key[0] in listing.repositories
        ]
        last_listed = max((day for day, is_listed in dated if is_listed), default=period.start)
        later = [day for day, is_listed in dated if not is_listed and day >= last_listed]
        return min(later) - timedelta(days=1) if later else period.end

    def late(self, periods: list[synthesis_stage.Period], covered: date) -> list[tuple[synthesis_stage.Period, int]]:
        """Each period to report again, earliest first, with how many reviews that counts: those on a day through
        `covered`, which a report from the next day does not reach, that a period's report would hold and no report
        lists. A review several periods would hold is counted for the one `latest` takes."""
        listed = set().union(*(self.listing(period).reviews for period in periods))
        counts: Counter[synthesis_stage.Period] = Counter()
        for day, key in self.reviews:
            if day > covered or key in listed:
                continue
            holding = synthesis_stage.latest(
                [
                    period
                    for period in periods
                    if period.start <= day <= period.end and key[0] in self.listing(period).repositories
                ]
            )
            if holding is not None:
                counts[holding] += 1
        return sorted(counts.items())


def _finding_key(record: ReviewRecord, finding: Finding) -> FindingKey:
    return (*review_key(record), finding["id"])


def flags_by_entry(flags: list[dict[str, Any]], ledgers: Ledgers) -> dict[FindingKey, list[str]]:
    """Open flag IDs by the ledger entry of the finding each names, in the review version it names, when the flag
    names that review by the archived record's hash, as the verdict reads it: one left from an archive that started
    again, whose finding IDs now name other findings, or one that names no review so, links no finding."""
    linked: dict[FindingKey, list[str]] = {}
    for flag in flags:
        named = (flag["repository"], flag["pull_number"], flag["review_version"], flag["finding_id"])
        if flag["status"] != "open" or None in named:
            continue
        if not flag_anchored(flag, ledgers.reviews.get((flag["repository"].lower(), flag["pull_number"]), {})):
            continue
        key = (flag["repository"].lower(), flag["pull_number"], flag["review_version"], flag["finding_id"])
        linked.setdefault(ledgers.entry(key), []).append(flag["id"])
    return linked


def raised_by(record: ReviewRecord, finding: Finding) -> list[tuple[str, str]]:
    """The reviewers that raised a finding, each with the model it ran on.

    A record's sole reviewer raised every finding (a repository entrypoint reviewer's source is its own free text);
    otherwise a finding merged from several reviewers names each in its source, as `finalize` counts them. A record
    written before reviewers were recorded has only the source, so its parts are the reviewers.
    """
    reviewers = {item["id"]: item.get("model", UNKNOWN_MODEL) for item in record["review"].get("reviewers", [])}
    if len(reviewers) == 1:
        return list(reviewers.items())
    parts = source_parts(finding["source"])
    named = [(part, reviewers[part]) for part in parts if part in reviewers]
    return named or [(part, UNKNOWN_MODEL) for part in parts]


def _review_history(archive_root: Path, repository: str, number: int, pairs: RecordPairs) -> list[ReviewRecord]:
    """Every review record of a pull request, oldest first, in range or not."""
    try:
        directory = pull_directory(archive_root, repository, number)
        return [pairs.read(record_paths(directory, version)[0]) for version in every_version(directory)]
    except (KeyError, ValueError, OSError, RecordError, PersistenceError, ArchiveError) as exc:
        raise InsightError(f"Invalid review history for {repository}#{number}: {exc}") from exc


def anchored_flags(
    flags: list[dict[str, Any]], repositories: list[str], ledgers: Ledgers, archive_root: Path, pairs: RecordPairs
) -> set[str]:
    """The IDs of the open flags on these repositories that name their finding's review by the archived record's
    hash (`flag_anchored`), so the finding they name is still the one they were added against. A pull request no
    analyzed review is of, as a flag recorded about an earlier period names, has its records read here."""
    scope = {repository.lower() for repository in repositories}
    reviews = dict(ledgers.reviews)
    anchored: set[str] = set()
    for flag in flags:
        named = (flag["repository"], flag["pull_number"], flag["review_version"], flag["finding_id"])
        if flag["status"] != "open" or None in named or flag["repository"].lower() not in scope:
            continue
        pull = (flag["repository"].lower(), flag["pull_number"])
        if pull not in reviews:
            reviews[pull] = review_hashes(_review_history(archive_root, *pull, pairs))
        if flag_anchored(flag, reviews[pull]):
            anchored.add(flag["id"])
    return anchored


def read_ledgers(archive_root: Path, records: list[tuple[Path, ReviewRecord]], pairs: RecordPairs) -> Ledgers:
    """The ledger entry of every finding of each analyzed pull request, and each entry's outcome, read from every
    review of it, in range or not. An entry is read from the ledger that ends its chain: the last review before the
    next initial review, which starts a new ledger. Its outcome is the latest disposition a review made after the
    last review that raised or repeated it; an entry no later review judged has none. Each pull request's review
    hashes are kept too, which a flag must name its review by to link a finding (`flags_by_entry`)."""
    ledgers = Ledgers({}, {})
    pulls = sorted({(record["repository"].lower(), record["pull_request"]["number"]) for _, record in records})
    for repository, number in pulls:
        history = _review_history(archive_root, repository, number, pairs)
        ledgers.reviews[(repository, number)] = review_hashes(history)
        by_version = ledger_history(history)
        versions = sorted(by_version)
        # A record pair beside the version chain, such as one converted from another tool, has no ledger.
        if not versions:
            continue
        initial = {record["review"]["version"] for record in history if record["review"]["mode"] == "initial"}
        ends = [
            version
            for version, after in zip(versions, [*versions[1:], None], strict=True)
            if after is None or after in initial
        ]
        for end in ends:
            for entry in by_version[end]:
                key = (repository, number, entry["version"], entry["id"])
                raised: list[FindingReference] = [{"version": entry["version"], "id": entry["id"]}, *entry["repeats"]]
                for occurrence in raised:
                    ledgers.entries[(repository, number, occurrence["version"], occurrence["id"])] = key
                last_raised = max(occurrence["version"] for occurrence in raised)
                later = [item for item in entry["dispositions"] if item["version"] > last_raised]
                if later:
                    ledgers.outcomes[key] = later[-1]["disposition"]
    return ledgers


def reviewer_breakdown(
    pairs: list[Pair], flagged: set[FindingKey], outcomes: dict[FindingKey, str]
) -> list[dict[str, Any]]:
    """How many of a recommendation's findings each reviewer raised on each model, how many of those an open flag
    names, and how many a later review judged addressed or still present. A finding raised by several reviewers
    counts for each, so the counts can sum past the findings."""
    counts: Counter[tuple[str, str]] = Counter()
    flagged_counts: Counter[tuple[str, str]] = Counter()
    outcome_counts: dict[str, Counter[tuple[str, str]]] = {outcome: Counter() for outcome in OUTCOMES}
    for record, finding, key in pairs:
        outcome = outcomes.get(key)
        for pair in raised_by(record, finding):
            counts[pair] += 1
            flagged_counts[pair] += int(key in flagged)
            if outcome in outcome_counts:
                outcome_counts[outcome][pair] += 1
    return [
        {
            "reviewer": reviewer,
            "model": model,
            "findings": count,
            "flagged_findings": flagged_counts[(reviewer, model)],
            **{outcome: outcome_counts[outcome][(reviewer, model)] for outcome in OUTCOMES},
        }
        for (reviewer, model), count in sorted(
            counts.items(), key=lambda item: (-item[1], item[0][0].casefold(), item[0][1].casefold())
        )
    ]


def subject_key(item: dict[str, Any]) -> tuple[str, ...]:
    """What a recommendation is about, so a regenerated report keeps its ID, decision, and history. An `available` or
    `known` analyzer rule is its rule ID alone, whatever coverage or tool its findings named, so one rule is one
    decision; a custom-candidate is its tool and pattern, since the pattern is a name a reviewer gave it, not a rule
    ID, and the same name under two tools is two proposals. A tool and a rule are matched as
    `review_analyzers` keys them."""
    if item.get("kind", "category") == "category":
        return ("category", item["category"])
    if item["kind"] == "synthesized":
        return ("synthesized", item["title"].casefold())
    if item["coverage"] == "custom-candidate":
        return ("analyzer", "custom-candidate", tool_key(item["tool"]), rule_key(item["rule"]))
    return ("analyzer", "rule", rule_key(item["rule"]))


def printed_subject(item: dict[str, Any]) -> tuple[str, ...]:
    """A recommendation's subject as its lines name it, which a decision must name: an analyzer recommendation's
    coverage, tool, and rule, though its rule alone is what it is about (see subject_key), so a regeneration that moved
    the tool or coverage it is shown under asks for the report again."""
    if item.get("kind") == "analyzer":
        return ("analyzer", item["coverage"], tool_key(item["tool"]), rule_key(item["rule"]))
    return subject_key(item)


def carried(items: Iterable[dict[str, Any]]) -> dict[tuple[str, ...], dict[str, Any]]:
    """An earlier report's recommendations by subject, for a regeneration to carry. Recommendations that are now one
    subject, as a report written before rules were grouped holds one rule under several tools, are folded into one:
    the lowest ID, the decision they all had or else `deferred`, so it is asked again, and every decision either
    recorded, oldest first. An ID folded away is never given again (see next_rec_number)."""
    subjects: dict[tuple[str, ...], list[dict[str, Any]]] = {}
    for item in items:
        subjects.setdefault(subject_key(item), []).append(item)
    folded = {}
    for key, group in subjects.items():
        if len(group) == 1:
            folded[key] = group[0]
            continue
        numbers = [_rec_number(item) for item in group]
        first = group[numbers.index(min(numbers, key=lambda number: (number is None, number or 0)))]
        decisions = {item["decision"] for item in group}
        # Every decision time is the UTC clock's isoformat, so its text sorts as its time does.
        history = sorted(
            (entry for item in group for entry in item["decision_history"]), key=lambda entry: entry["decided_at"]
        )
        folded[key] = {
            **first,
            "decision": decisions.pop() if len(decisions) == 1 else "deferred",
            "decision_history": history,
        }
    return folded


def decided(item: dict[str, Any]) -> bool:
    """Whether the user recorded a decision on a recommendation, an answer to defer it included. A version 1 report has
    no histories, so there a decision other than the `deferred` every recommendation starts with is one too."""
    return bool(item["decision_history"]) or item["decision"] != "deferred"


def not_raised(
    previous: dict[tuple[str, ...], dict[str, Any]], recommendations: Iterable[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The decided category and analyzer recommendations of `previous` whose subject none of `recommendations` is
    about, by number, each as it was when its findings last raised it. A synthesized one stays with its synthesis (see
    _carry_synthesis)."""
    raised = {subject_key(item) for item in recommendations}
    kept = [
        item
        for key, item in previous.items()
        if key[0] in {"category", "analyzer"} and key not in raised and decided(item)
    ]
    return sorted(kept, key=lambda item: (_rec_number(item) or 0, item["id"]))


def _record_key(record: dict[str, Any]) -> tuple[str, int, int, str]:
    """The review a report's record entry names, whatever path the archive was at: its repository, pull request,
    version, and payload hash. A record is written once, so another hash is another review, as one an archive that
    started again gave the same version is."""
    return record["repository"].lower(), record["pull_number"], record["review_version"], record["payload_sha256"]


def _review_identity(record: ReviewRecord) -> tuple[str, int, int, str]:
    """An archived record as `_record_key` names a report's entry for it."""
    return (*review_key(record), artifact_hashes(record)["payload_sha256"])


def refuse_absent_archive(json_path: Path, archive_root: Path, named: Iterable[dict[str, Any]]) -> None:
    """Refuse a report whose earlier run was made from reviews of a repository the archive has no folder for, as an
    archive on a disk that is not mounted has none: it would be written again from nothing. A folder that is there but
    lacks some of the reviews is an archive the user changed (see missing_records)."""
    for repository in sorted({record["repository"].lower() for record in named}):
        if not file_presence.is_directory(pulls_directory(archive_root, repository)):
            raise InsightError(
                f"{json_path} was made from reviews of {repository}, and the archive {archive_root} has no folder for "
                "it; put the archive back, or move that report's folder aside to start a new report"
            )


def missing_records(named: Iterable[dict[str, Any]], held: Iterable[ReviewRecord]) -> list[dict[str, Any]]:
    """The records of `named`, the entries of an earlier run of the report, that name no review of `held`, each once."""
    present = {_review_identity(record) for record in held}
    missing = {_record_key(record): record for record in named if _record_key(record) not in present}
    return [missing[key] for key in sorted(missing)]


def describe(item: dict[str, Any]) -> str:
    if item["kind"] == "category":
        category: str = item["category"]
        return category
    if item["kind"] == "synthesized":
        title: str = item["title"]
        return title
    return f"{item['coverage']} {item['tool']} {item['rule']}"


def _repositories_text(repositories: list[str]) -> str:
    return repositories[0] if len(repositories) == 1 else ", ".join(repositories[:-1]) + " and " + repositories[-1]


def _category_recommendation(category: str) -> str:
    return f"Review recurring {category} findings and decide whether guidance or reviewer rules should change."


def _analyzer_recommendation(coverage: str, tool: str, rule: str, repositories: list[str]) -> str:
    where = _repositories_text(repositories)
    if coverage == "available":
        return (
            f"{tool}, which {where} already has, provides {rule}, but the rule is not enforced. Enable it or raise "
            "its severity in the analyzer's configuration so the build reports it instead of a reviewer."
        )
    if coverage == "known":
        return (
            f"{tool} provides {rule}, and {where} does not use {tool}. Consider adopting it for this rule, after "
            "checking its license, cost, and telemetry."
        )
    return (
        f"No existing analyzer rule catches the {rule} pattern found in {where}. Consider writing a custom {tool} "
        "rule for it."
    )


def _evidence(record: ReviewRecord, finding: Finding) -> dict[str, Any]:
    return {
        "repository": record["repository"].lower(),
        "pull_number": record["pull_request"]["number"],
        "review_version": record["review"]["version"],
        "finding_id": finding["id"],
        "path": finding["path"],
        "line": finding["line"],
        "title": finding.get("title"),
    }


def _rec_number(item: dict[str, Any]) -> int | None:
    """A recommendation's `REC-` number, or None for an ID of another form."""
    refused = InsightError(f"a recommendation ID's number is not at most {whole_number.DIGIT_LIMIT} ASCII digits")
    match = REC_ID.fullmatch(str(item.get("id", "")))
    return whole_number.read(match.group(1), refused) if match else None


def next_rec_number(items: Iterable[dict[str, Any]]) -> int:
    """The first `REC-` number after every one these recommendations use, so no ID is ever given twice."""
    used = [number for number in map(_rec_number, items) if number is not None]
    return max(used, default=0) + 1


@dataclass
class AnalyzerTools:
    """The coverages and tools one analyzer rule's findings named, each by its first spelling in review order with how
    many findings named it, and the rule by its first spelling, so a report reads the same when regenerated."""

    rule: str
    # Each coverage and tool key's spelling, how many findings named it, and its place in review order.
    counts: dict[tuple[str, str], tuple[str, int, int]] = field(default_factory=dict)

    def add(self, analyzer: Analyzer) -> None:
        key = (analyzer["coverage"], tool_key(analyzer["tool"]))
        spelling, count, place = self.counts.get(key, (analyzer["tool"], 0, len(self.counts)))
        self.counts[key] = (spelling, count + 1, place)

    def headline(self) -> tuple[str, str]:
        """The coverage and tool the recommendation is shown under: the cheapest coverage any finding gave, since one
        said the repository already has the rule, and the tool most of those findings named, ties to the first named.
        """
        coverage = min((key[0] for key in self.counts), key=ANALYZER_COVERAGES.index)
        spelling, _, _ = min(
            (value for key, value in self.counts.items() if key[0] == coverage), key=lambda value: (-value[1], value[2])
        )
        return coverage, spelling

    def rows(self) -> list[dict[str, Any]]:
        """Its findings counted by coverage and tool: cheapest coverage first, then most findings, then by tool."""
        ordered = sorted(
            self.counts.items(), key=lambda item: (ANALYZER_COVERAGES.index(item[0][0]), -item[1][1], item[0][1])
        )
        return [
            {"coverage": coverage, "tool": spelling, "findings": count}
            for (coverage, _), (spelling, count, _) in ordered
        ]


def counted_pairs(records: list[tuple[Path, ReviewRecord]], ledgers: Ledgers) -> list[Pair]:
    """Each analyzed finding once with its ledger entry: a finding and its repeats count once, from the earliest
    review in range that carries one."""
    counted: set[FindingKey] = set()
    pairs: list[Pair] = []
    for _, record in sorted(records, key=lambda item: review_key(item[1])):
        for finding in record["findings"]:
            entry = ledgers.entry(_finding_key(record, finding))
            if entry not in counted:
                counted.add(entry)
                pairs.append((record, finding, entry))
    return pairs


def analyze(
    records: list[tuple[Path, ReviewRecord]],
    *,
    flags: list[dict[str, Any]] | None = None,
    previous: dict[tuple[str, ...], dict[str, Any]] | None = None,
    ledgers: Ledgers | None = None,
    first_number: int = 1,
) -> dict[str, Any]:
    """Recommendations by category, then by analyzer rule; a subject already in `previous` keeps its decision and
    history. `ledgers` gives each finding's ledger entry, so a finding and its repeats count once, from the earliest
    review in range that carries one, and each entry's outcome (see read_ledgers). A new subject's number is at least
    `first_number`, the earlier report's next_recommendation_number."""
    ledgers = ledgers or Ledgers({}, {})
    category_counts: Counter[str] = Counter()
    severity_counts: Counter[str] = Counter()
    groups: dict[tuple[str, ...], list[Pair]] = {}
    rules: dict[tuple[str, ...], AnalyzerTools] = {}
    for record, finding, entry in counted_pairs(records, ledgers):
        category_counts[finding["category"]] += 1
        severity_counts[finding["severity"]] += 1
        groups.setdefault(("category", finding["category"]), []).append((record, finding, entry))
        analyzer = finding.get("analyzer")
        if analyzer is not None and valid_analyzer(analyzer):
            key = subject_key({"kind": "analyzer", **analyzer})
            groups.setdefault(key, []).append((record, finding, entry))
            rules.setdefault(key, AnalyzerTools(analyzer["rule"])).add(analyzer)
    linked = flags_by_entry(flags or [], ledgers)
    flagged = set(linked)
    earlier = previous or {}
    # A subject keeps the ID it had when the report was regenerated, so an ID the user was shown never comes to
    # name another subject; a new subject gets a number no earlier recommendation used.
    next_number = max(next_rec_number(earlier.values()), first_number)
    categories = sorted(
        (key for key in groups if key[0] == "category"), key=lambda key: (-len(groups[key]), key[1].casefold())
    )
    analyzers = sorted(
        (key for key in groups if key[0] == "analyzer"),
        key=lambda key: (
            ANALYZER_COVERAGES.index(rules[key].headline()[0]),
            -len(groups[key]),
            rules[key].rule.casefold(),
            rules[key].headline()[1].casefold(),
        ),
    )
    recommendations = []
    for key in [*categories, *analyzers]:
        pairs = groups[key]
        prior = earlier.get(key, {})
        identifier = prior.get("id")
        if not isinstance(identifier, str) or not REC_ID.fullmatch(identifier):
            identifier = f"REC-{next_number:03d}"
            next_number += 1
        links = sorted({flag for _, _, entry in pairs for flag in linked.get(entry, [])})
        common = {
            "finding_count": len(pairs),
            "decision": prior.get("decision", "deferred"),
            "decision_history": list(prior.get("decision_history", [])),
            "linked_flags": links,
            "reviewers": reviewer_breakdown(pairs, flagged, ledgers.outcomes),
        }
        if key[0] == "category":
            category = key[1]
            recommendations.append(
                {
                    "id": identifier,
                    "kind": "category",
                    "category": category,
                    "recommendation": _category_recommendation(category),
                    **common,
                }
            )
            continue
        tools = rules[key]
        coverage, tool = tools.headline()
        repositories = sorted({record["repository"].lower() for record, _, _ in pairs})
        recommendations.append(
            {
                "id": identifier,
                "kind": "analyzer",
                "coverage": coverage,
                "tool": tool,
                "rule": tools.rule,
                "repositories": repositories,
                "recommendation": _analyzer_recommendation(coverage, tool, tools.rule, repositories),
                **common,
                "tools": tools.rows(),
                "evidence": [_evidence(record, finding) for record, finding, _ in pairs],
            }
        )
    return {
        "record_count": len(records),
        "finding_count": sum(category_counts.values()),
        "severity_counts": dict(sorted(severity_counts.items())),
        "category_counts": dict(sorted(category_counts.items())),
        "recommendations": recommendations,
        "next_recommendation_number": next_number,
    }


def _rendered_recommendation(item: dict[str, Any]) -> str:
    """A category or analyzer recommendation's sentence for the Markdown report, built again from its parts with the
    category, tool, and rule a reviewer wrote as literal text."""
    if item["kind"] == "category":
        return _category_recommendation(markdown_line(item["category"]))
    return _analyzer_recommendation(
        item["coverage"], markdown_line(item["tool"]), markdown_line(item["rule"]), item["repositories"]
    )


def _render_recommendation(item: dict[str, Any], heading: str, report: dict[str, Any]) -> list[str]:
    """A recommendation's section; `heading` is already literal Markdown."""
    lines = [f"### {item['id']} — {heading}", "", f"Finding count: {item['finding_count']}"]
    if item["kind"] == "analyzer":
        lines.append(f"Repositories: {', '.join(item['repositories'])}")
        tools = "; ".join(
            f"{markdown_line(row['tool'])} ({row['coverage']}, {row['findings']})" for row in item["tools"]
        )
        lines.append(f"Tools: {tools}")
    lines.extend([f"Decision: {item['decision']}", f"Linked flags: {', '.join(item['linked_flags']) or 'none'}", ""])
    # A recorded synthesis's topics replace the generic sentence of a category recommendation.
    entry = synthesis_stage.category_entry(report, item["category"]) if item["kind"] == "category" else None
    lines.extend(synthesis_stage.category_markdown(report, entry) if entry else [_rendered_recommendation(item), ""])
    if item["reviewers"]:
        lines.extend(
            [
                "| Reviewer | Model | Findings | Flagged | Addressed | Still present |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
        )
        lines.extend(
            f"| {markdown_line(row['reviewer'])} | {markdown_line(row['model'])} | {row['findings']} | "
            f"{row['flagged_findings']} | {_outcome(row['addressed'])} | "
            f"{_outcome(row['still_present'])} |"
            for row in item["reviewers"]
        )
        lines.append("")
    if item["kind"] == "analyzer":
        lines.extend(["Findings:", ""])
        lines.extend(f"- {_example_markdown(entry)}" for entry in item["evidence"][:EVIDENCE_RENDERED])
        if len(item["evidence"]) > EVIDENCE_RENDERED:
            lines.append(f"- and {len(item['evidence']) - EVIDENCE_RENDERED} more")
        lines.append("")
    return lines + _decision_history(item)


def _decision_history(item: dict[str, Any]) -> list[str]:
    if not item["decision_history"]:
        return []
    lines = ["Decision history:", ""]
    for entry in item["decision_history"]:
        note = f" — {markdown_line(entry['note'])}" if entry["note"] else ""
        resolved = f" (resolved {', '.join(entry['resolved_flags'])})" if entry["resolved_flags"] else ""
        lines.append(f"- {entry['decided_at']}: {entry['decision']}{note}{resolved}")
    return [*lines, ""]


def _example_parts(entry: dict[str, Any]) -> tuple[str, str]:
    """One finding an analyzer recommendation covers: where it is, then its headline when the record has one, or else
    its path, which a pull request may give a line break or Markdown."""
    location = finding_reference(
        entry["repository"], entry["pull_number"], entry["review_version"], entry["finding_id"]
    )
    return location, entry["title"] or entry["path"] + ":" + str(entry["line"])


def _example(entry: dict[str, Any]) -> str:
    """The finding as an `EXAMPLE` line shows it, on one line."""
    return flat_text(" ".join(_example_parts(entry)))


def _example_markdown(entry: dict[str, Any]) -> str:
    """The finding as the Markdown report shows it, with its headline or path literal text on one line."""
    location, shown = _example_parts(entry)
    return f"{location} {markdown_line(shown)}"


def _heading(item: dict[str, Any]) -> str:
    """A category or analyzer recommendation's subject as its section's heading names it, literal Markdown."""
    if item["kind"] == "category":
        return markdown_line(item["category"])
    return f"{item['coverage']}: {markdown_line(item['rule'])} ({markdown_line(item['tool'])})"


def _missing_line(missing: list[dict[str, Any]]) -> list[str]:
    """The header's line saying the counts above it leave reviews out, or none when the archive holds every one."""
    return [f"Records no longer in the archive: {len(missing)}, so these counts are not complete"] if missing else []


def _replaced(report: dict[str, Any]) -> list[dict[str, Any]]:
    """The decided recommendations of each synthesis another replaced, oldest synthesis first."""
    synthesis = report["synthesis"]
    superseded = synthesis["superseded"] if synthesis else []
    return [item for run in superseded for item in run["recommendations"] if decided(item)]


def _not_decidable(report: dict[str, Any], identifier: str) -> str:
    """Why a report with no recommendation `identifier` takes no decision on it."""
    if identifier in {item["id"] for item in (*report["not_raised"], *_replaced(report))}:
        return (
            f"{identifier} is an earlier decision this report keeps, not a recommendation it makes now, so it cannot "
            "be decided again here"
        )
    return f"Unknown recommendation: {identifier}"


def _render_earlier_decisions(report: dict[str, Any]) -> list[str]:
    """The decisions recorded on recommendations the report no longer makes, or nothing when there are none."""
    replaced = _replaced(report)
    if not report["not_raised"] and not replaced:
        return []
    lines = [
        "## Earlier decisions",
        "",
        "Decisions recorded on recommendations this report no longer makes, because the records it analyzed do not "
        "raise them or another synthesis replaced theirs. Each is shown as the last report that made it had it.",
        "",
    ]
    for item in report["not_raised"]:
        lines.extend(_render_recommendation(item, _heading(item), report))
    for item in replaced:
        lines.extend(synthesis_stage.render_item(item, _decision_history))
    return lines


def render(report: dict[str, Any]) -> str:
    lines = [
        "# Code-review insights",
        "",
        f"Repository set: {report['repository_set']} ({', '.join(report['repositories'])})",
        f"Range: {report['start_date']} to {report['end_date']}",
        f"Records analyzed: {report['record_count']}",
        f"Findings analyzed: {report['finding_count']}",
        *_missing_line(report["missing_records"]),
        "",
        *review_signals.render(report["signals"]),
        *synthesis_stage.render(report, _decision_history),
        "## Recommendations",
        "",
    ]
    categories = [item for item in report["recommendations"] if item["kind"] == "category"]
    analyzers = [item for item in report["recommendations"] if item["kind"] == "analyzer"]
    if not categories:
        lines.extend(["No findings in the selected range.", ""])
    for item in categories:
        lines.extend(_render_recommendation(item, _heading(item), report))
    if analyzers:
        lines.extend(
            [
                "## Analyzer opportunities",
                "",
                "Findings reviewers said a diagnostic analyzer could catch, cheapest first: rules in analyzers the "
                "repositories already have, then rules in analyzers they do not use, then patterns that would need a "
                "custom rule.",
                "",
            ]
        )
    for item in analyzers:
        lines.extend(_render_recommendation(item, _heading(item), report))
    lines.extend(_render_earlier_decisions(report))
    lines.extend(["## Evidence", ""])
    lines.extend(f"- `{record['path']}` — payload `{record['payload_sha256']}`" for record in report["records"])
    lines.append("")
    return "\n".join(lines)


def _outcome(count: int | None) -> str:
    """An outcome count, or `-` in a report written before outcomes were counted."""
    return "-" if count is None else str(count)


def _validate_reviewers(value: Any, identifier: str) -> None:
    if not isinstance(value, list) or any(
        not isinstance(row, dict)
        or set(row) != REVIEWER_FIELDS
        or not all(isinstance(row[key], str) and row[key] for key in ("reviewer", "model"))
        or not all(type(row[key]) is int and row[key] >= 0 for key in ("findings", "flagged_findings"))
        or not all(row[key] is None or (type(row[key]) is int and row[key] >= 0) for key in OUTCOMES)
        for row in value
    ):
        raise InsightError(f"{identifier}.reviewers must be a list of reviewer counts")


def _validate_history(value: Any, identifier: str) -> None:
    if not isinstance(value, list):
        raise InsightError(f"{identifier}.decision_history must be a list")
    for entry in value:
        if (
            not isinstance(entry, dict)
            or set(entry) != {"decision", "decided_at", "note", "resolved_flags"}
            or entry["decision"] not in DECISIONS
            or not isinstance(entry["decided_at"], str)
            or (entry["note"] is not None and not isinstance(entry["note"], str))
            or not isinstance(entry["resolved_flags"], list)
            or any(not isinstance(flag, str) for flag in entry["resolved_flags"])
        ):
            raise InsightError(f"{identifier}.decision_history has an invalid entry")


def _validate_subject(item: dict[str, Any], path: Path) -> None:
    if item.get("kind") not in KINDS:
        raise InsightError(f"{item['id']} has an invalid kind")
    if item["kind"] == "category":
        if not isinstance(item.get("category"), str):
            raise InsightError(f"{path} has an invalid recommendation")
        return
    if item["kind"] == "synthesized":
        if not synthesis_stage.valid_synthesized(item):
            raise InsightError(f"{item['id']} has an invalid synthesized recommendation")
        return
    analyzer = {field: item.get(field) for field in ("coverage", "tool", "rule")}
    repositories = item.get("repositories")
    if (
        not valid_analyzer(analyzer)
        or not isinstance(repositories, list)
        or not repositories
        or any(not isinstance(repository, str) for repository in repositories)
    ):
        raise InsightError(f"{item['id']} has an invalid analyzer subject")
    evidence = item.get("evidence")
    if not isinstance(evidence, list) or not all(valid_evidence(entry) for entry in evidence):
        raise InsightError(f"{item['id']}.evidence must be a list of findings")


def valid_evidence(entry: Any) -> bool:
    """Whether `entry` is a finding an analyzer recommendation cites, of the kinds `_example` and the `EXAMPLE` lines
    read: its repository, finding ID, and path as text, its pull number, review version, and line as counts from 1,
    and its title as text or null."""
    return (
        isinstance(entry, dict)
        and set(entry) == EVIDENCE_FIELDS
        and all(isinstance(entry[name], str) for name in ("repository", "finding_id", "path"))
        and all(type(entry[name]) is int and entry[name] >= 1 for name in ("pull_number", "review_version", "line"))
        and (entry["title"] is None or isinstance(entry["title"], str))
    )


def _upgrade_recommendation(item: Any, version: int, path: Path) -> None:
    """One recommendation of a report written in schema `version`, upgraded in place and checked."""
    if not isinstance(item, dict) or not isinstance(item.get("id"), str):
        raise InsightError(f"{path} has an invalid recommendation")
    if version < 5:
        item.setdefault("kind", "category")
    _validate_subject(item, path)
    count = item.get("finding_count")
    if type(count) is not int or count < 0:
        raise InsightError(f"{item['id']}.finding_count must be a count of findings")
    if item["kind"] != "synthesized" and not isinstance(item.get("recommendation"), str):
        raise InsightError(f"{item['id']}.recommendation must be its text")
    if item.get("decision") not in DECISIONS:
        raise InsightError(f"{item['id']} has an invalid decision")
    if version == 1:
        item.setdefault("decision_history", [])
        item.setdefault("linked_flags", [])
    _validate_history(item.get("decision_history"), item["id"])
    if not isinstance(item.get("linked_flags"), list) or any(
        not isinstance(flag, str) for flag in item["linked_flags"]
    ):
        raise InsightError(f"{item['id']}.linked_flags must be a list of flag IDs")
    if version < 3:
        item["linked_flags"] = []
    if version < 4:
        item.setdefault("reviewers", [])
    if version < 6 and isinstance(item.get("reviewers"), list):
        for row in item["reviewers"]:
            if isinstance(row, dict):
                row.update({outcome: row.get(outcome) for outcome in OUTCOMES})
    _validate_reviewers(item.get("reviewers"), item["id"])
    if item["kind"] == "analyzer":
        if version < 10:
            item.setdefault("tools", [{"coverage": item["coverage"], "tool": item["tool"], "findings": count}])
        _validate_tools(item)


def _validate_tools(item: dict[str, Any]) -> None:
    """An analyzer recommendation's tools: its findings counted by coverage and tool, each counted once, none empty,
    together all of its findings, and among them the coverage and tool it is shown under."""
    rows: Any = item.get("tools")
    valid = (
        isinstance(rows, list)
        and bool(rows)
        and all(
            isinstance(row, dict)
            and set(row) == {"coverage", "tool", "findings"}
            and valid_analyzer({"coverage": row["coverage"], "tool": row["tool"], "rule": item["rule"]})
            and type(row["findings"]) is int
            and row["findings"] >= 1
            for row in rows
        )
    )
    if valid:
        keys = [(row["coverage"], tool_key(row["tool"])) for row in rows]
        valid = (
            len(set(keys)) == len(keys)
            and sum(row["findings"] for row in rows) == item["finding_count"]
            and (item["coverage"], tool_key(item["tool"])) in keys
        )
    if not valid:
        raise InsightError(f"{item['id']}.tools must be its findings counted by coverage and tool")


def _validate_header(report: dict[str, Any], path: Path) -> None:
    """The fields of a report the commands read beside its recommendations, each of the kind analyze and the report
    writer give it, so a field missing or of another kind fails here, naming it, rather than where it is read."""

    def counts(value: Any) -> bool:
        return isinstance(value, dict) and all(
            isinstance(key, str) and type(count) is int and count >= 0 for key, count in value.items()
        )

    def iso_date(value: Any) -> bool:
        return isinstance(value, str) and calendar_date.parse(value) is not None

    checks = {
        "repository_set": lambda value: isinstance(value, str) and bool(value),
        "repositories": lambda value: isinstance(value, list) and all(isinstance(item, str) for item in value),
        "start_date": iso_date,
        "end_date": iso_date,
        "record_count": lambda value: type(value) is int and value >= 0,
        "finding_count": lambda value: type(value) is int and value >= 0,
        "severity_counts": counts,
        "category_counts": counts,
    }
    for field_name, valid in checks.items():
        if not valid(report.get(field_name)):
            raise InsightError(f"{path}.{field_name} is missing or not of its kind")


def _validate_records(report: dict[str, Any], field_name: str, path: Path) -> None:
    """The entries of `records` or `missing_records`, each naming a review record as the report writer does."""
    if not isinstance(report.get(field_name), list):
        raise InsightError(f"{path}.{field_name} must be a list")
    for index, record in enumerate(report[field_name]):
        if (
            not isinstance(record, dict)
            or not isinstance(record.get("path"), str)
            or not isinstance(record.get("repository"), str)
            or type(record.get("pull_number")) is not int
            or type(record.get("review_version")) is not int
            or not isinstance(record.get("payload_sha256"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", record["payload_sha256"])
        ):
            raise InsightError(
                f"{path}.{field_name}[{index}] must name a record's path, repository, pull_number, review_version, "
                "and payload_sha256"
            )


def _validate_not_raised(report: dict[str, Any], path: Path) -> None:
    if not isinstance(report.get("not_raised"), list):
        raise InsightError(f"{path}.not_raised must be a list")
    for item in report["not_raised"]:
        if isinstance(item, dict) and item.get("kind") == "synthesized":
            raise InsightError(f"{item.get('id')} is a synthesized recommendation, which not_raised never holds")
        _upgrade_recommendation(item, SCHEMA_VERSION, path)


def load_report(path: Path) -> dict[str, Any]:
    """A report in the current schema; a version 1 report gains an empty history, a version 1 or 2 report's links
    are dropped because they may name a finding from another review, a report before version 4 gains an empty
    reviewers breakdown, every recommendation in a report before version 5 is a category one, a report before
    version 7 has no synthesis, a report before version 8 gains the next number after every ID it holds, a report before
    version 9 has no signals, and one before version 11 no earlier decision or missing record. The read is marked
    `replaced`, since a command replaces the report under its lock while `previous_period` reads it without the lock."""
    try:
        report = read_json(path, maximum_bytes=synthesis_stage.MAXIMUM_BYTES, replaced=True)
    except PersistenceError as exc:
        raise InsightError(f"Cannot read insights report {path}: {exc}") from exc
    if (
        not isinstance(report, dict)
        or type(report.get("schema_version")) is not int
        or report["schema_version"] not in READABLE_SCHEMA_VERSIONS
    ):
        raise InsightError(f"{path} is not a supported insights report")
    recommendations = report.get("recommendations")
    if not isinstance(recommendations, list) or not isinstance(report.get("records"), list):
        raise InsightError(f"{path} is not a supported insights report")
    if report["schema_version"] < 11:
        report["not_raised"], report["missing_records"] = [], []
    _validate_header(report, path)
    _validate_records(report, "records", path)
    _validate_records(report, "missing_records", path)
    for item in recommendations:
        _upgrade_recommendation(item, report["schema_version"], path)
    _validate_not_raised(report, path)
    if report["schema_version"] < 7:
        report["synthesis"] = None
    if report["schema_version"] < 9:
        report["signals"] = review_signals.empty()
    try:
        review_signals.read(report.get("signals"))
    except FieldError as exc:
        raise InsightError(f"{path} has invalid signals: {exc}") from exc
    # A synthesis recorded before category commentary was required has none.
    if isinstance(report.get("synthesis"), dict):
        report["synthesis"].setdefault("categories", [])
        report["synthesis"].setdefault("custom_rule_patterns", [])
    if "synthesis" not in report or (
        report["synthesis"] is not None and not synthesis_stage.valid_synthesis(report["synthesis"])
    ):
        raise InsightError(f"{path} has an invalid synthesis")
    used = next_rec_number(_given(report))
    if report["schema_version"] < 8:
        report["next_recommendation_number"] = used
    number = report.get("next_recommendation_number")
    if type(number) is not int or number < used:
        raise InsightError(f"{path}.next_recommendation_number must be a number after every recommendation ID")
    report["schema_version"] = SCHEMA_VERSION
    return report


def _given(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Every recommendation a report holds, those its records no longer raise and its superseded synthesized ones
    included."""
    synthesis = report["synthesis"]
    superseded = synthesis["superseded"] if synthesis else []
    return [
        *report["recommendations"],
        *report["not_raised"],
        *(item for run in superseded for item in run["recommendations"]),
    ]


def refuse_unchangeable(json_path: Path, *beside: Path) -> None:
    """Refuse a report, its Markdown, or a file `beside` it that the write replaces first, such as the synthesis
    input and context, that is read-only, anything but a file, or in a folder that takes no new file, before the first
    is written: each replace would refuse its own file only when its turn came, after the files before it were
    replaced. A report inside a skills directory is refused too, since the deployer would then see that skill as
    modified; that check comes after the stat of each, so a stat that fails is reported as itself, and before the probe
    of each one's folder, which writes there."""
    paths = (json_path, json_path.with_suffix(".md"), *beside)
    for path in paths:
        reason = file_presence.refusal_reason(path)
        if reason not in (None, file_presence.MISSING):
            raise InsightError(f"{path} {reason}, so the report cannot be written")
        if is_read_only(path):
            raise InsightError(f"{path} is read-only; make it writable for the report to be written")
    root = skills_directory_holding(json_path)
    if root is not None:
        raise InsightError(
            f"{json_path} is inside the skills directory {root}; pass the insights.json a report printed"
        )
    for path in paths:
        refuse_uncreatable_target(path)


def refuse_uncreatable_target(path: Path) -> None:
    """Refuse a file whose folder takes no new file, the copy its replace writes, as an InsightError naming it."""
    try:
        refuse_uncreatable(path)
    except OSError as exc:
        raise InsightError(f"Cannot write {path}: {exc}") from exc


def write_report(json_path: Path, report: dict[str, Any], synthesis: synthesis_stage.Staged | None = None) -> Path:
    """Write the report and its Markdown, after the synthesis files `synthesis` stages beside it and the run its agent
    works in, when the report takes that synthesis rather than keeping a recorded one. A report larger than
    `load_report` reads is refused before anything is written beside it and with its run removed, so the script never
    writes a report it would then refuse, nor replaces the synthesis files an earlier report sealed; so is a report or
    Markdown, or a synthesis file it stages, that is read-only or not a file (refuse_unchangeable), before the run is
    staged or any file written."""
    refuse_unchangeable(json_path, *(synthesis.files if synthesis is not None else ()))
    if synthesis is not None and report["synthesis"] is synthesis.synthesis:
        synthesis.stage_run()
    try:
        content = json_writer.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        if len(content.encode("utf-8")) > synthesis_stage.MAXIMUM_BYTES:
            raise InsightError(
                f"The report would exceed {synthesis_stage.MAXIMUM_BYTES} bytes, more than it could be read back "
                "with; report a shorter range"
            )
        markdown = render(report)
    except BaseException:
        if synthesis is not None:
            synthesis.discard_run()
        raise
    json_path.parent.mkdir(parents=True, exist_ok=True)
    if synthesis is not None:
        synthesis.write()
    markdown_path = json_path.with_suffix(".md")
    atomic_write_text(json_path, content)
    atomic_write_text(markdown_path, markdown)
    return markdown_path


def outside_skill_directories(summary_root: Path) -> Path:
    """`summary_root`, refused when it is inside a skills directory: a file left inside a skill directory makes the
    deployer see that skill as modified and stop updating it."""
    root = skills_directory_holding(summary_root)
    if root is not None:
        raise InsightError(f"summary_root {summary_root} is inside the skills directory {root}; configure another")
    return summary_root


def create_report(
    *,
    archive_root: Path,
    summary_root: Path,
    repository_set: str,
    repositories: list[str],
    start: date,
    end: date,
    flags: list[dict[str, Any]] | None = None,
    checkouts: dict[str, Path] | None = None,
    services: Services | None = None,
    notices: list[str] | None = None,
    synthesis_notices: list[str] | None = None,
) -> tuple[Path, Path, dict[str, Any]]:
    """Write insights for the range and the input of its synthesis. Regenerating keeps each subject's decision and
    decision history, those of a subject the records no longer raise included, and a recorded synthesis while its input
    is unchanged; a changed input supersedes it. It is refused while the archive lacks the folder of a repository the
    earlier report was made from (see refuse_absent_archive).
    `checkouts` gives each repository's checkout, lowercase, from which its guidance text is read; `notices` gains the
    `GAP` line of `period_gap`, `RECORDS_MISSING <count>` when the archive no longer holds reviews an earlier run of the
    report analyzed, then a fact line for each guidance file whose working-tree copy could not be read; and
    `synthesis_notices` the `NO_PREVIOUS_PERIOD` line of `no_previous_period` when the synthesis is staged without an
    earlier period to compare."""
    services = services or Services()
    set_root = report_set_root(summary_root, repository_set)
    json_path = set_root / f"{start.isoformat()}--{end.isoformat()}" / "insights.json"
    pairs = RecordPairs()
    if start > end:
        raise InsightError("Start date must not be after end date")
    reviews = dated_records(archive_root, repositories, pairs)
    records = collect_records(reviews, start, end)
    # Refused before the lock makes its folder beside the report: the synthesis files are those a pending synthesis
    # stages there, which write_report checks again, as the report stages them, under the lock.
    refuse_unchangeable(json_path, *(json_path.parent / name for name in SYNTHESIS_FILES))
    with services.report_lock(json_path):
        # A report it cannot stat fails here, never read as no report and its decisions written over.
        earlier = load_report(json_path) if file_presence.is_present(json_path) else None
        previous = carried([*earlier["recommendations"], *earlier["not_raised"]]) if earlier else {}
        scope = {repository.lower() for repository in repositories}
        named = [
            record
            for record in ([*earlier["records"], *earlier["missing_records"]] if earlier else [])
            if record["repository"].lower() in scope
        ]
        refuse_absent_archive(json_path, archive_root, named)
        # A superseded recommendation keeps its ID, so no later subject is given it.
        prior_synthesis = earlier["synthesis"] if earlier else None
        for run in prior_synthesis["superseded"] if prior_synthesis else []:
            previous.update({("superseded", item["id"]): item for item in run["recommendations"]})
        ledgers = read_ledgers(archive_root, records, pairs)
        first_number = earlier["next_recommendation_number"] if earlier else 1
        report = {
            "schema_version": SCHEMA_VERSION,
            "repository_set": repository_set,
            "repositories": sorted(validate_repository_identity(value) for value in repositories),
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            **analyze(records, flags=flags, previous=previous, ledgers=ledgers, first_number=first_number),
            "records": [
                {
                    "path": str(path),
                    "repository": record["repository"],
                    "pull_number": record["pull_request"]["number"],
                    "review_version": record["review"]["version"],
                    "payload_sha256": artifact_hashes(record)["payload_sha256"],
                }
                for path, record in records
            ],
            "missing_records": missing_records(named, pairs.validated.values()),
        }
        report["not_raised"] = not_raised(previous, report["recommendations"])
        periods = synthesis_stage.recorded_periods(set_root)
        coverage = Coverage(archive_root, repositories, reviews)
        guidance = review_guidance.read_guidance(
            report["repositories"], pairs.validated, checkouts or {}, services.guidance_reader
        )
        budget = review_guidance.CANDIDATE_BUDGET
        if notices is not None:
            notices += period_gap(periods, start, coverage.through)
            if report["missing_records"]:
                notices.append(f"RECORDS_MISSING {len(report['missing_records'])}")
            notices += guidance.unreadable
            notices += [f"GUIDANCE_SEARCH_STOPPED {repository} pairs={budget}" for repository in guidance.stopped]
        analyzed = synthesis_stage.Analyzed(
            report=report,
            records=[record for _, record in records],
            pairs=counted_pairs(records, ledgers),
            outcomes=ledgers.outcomes,
            flagged=set(flags_by_entry(flags or [], ledgers)),
        )
        report["signals"] = review_signals.kept(
            {
                "severity_drift": review_signals.severity_drift(analyzed.pairs, analyzed.records, ledgers.entries),
                "verdict_flips": review_signals.verdict_flips(analyzed.records),
                "reviewer_disagreements": review_signals.reviewer_disagreements(analyzed.records),
                "guidance_overlaps": guidance.overlaps,
                "unsupplied_references": guidance.unsupplied,
            }
        )
        analyzed.signal_lines = [
            *review_signals.input_lines(report["signals"]),
            *(
                {"kind": "guidance-search-stopped", "repository": repository, "pairs_compared": budget}
                for repository in guidance.stopped
            ),
        ]
        staged = synthesis_stage.prepare(
            json_path.parent,
            analyzed,
            flags=flags or [],
            anchored=anchored_flags(flags or [], report["repositories"], ledgers, archive_root, pairs),
            guidance=guidance,
            previous=(
                previous_report := synthesis_stage.previous_period(set_root, start, load_report, coverage.through)
            ),
            script=SCRIPT,
        )
        _carry_synthesis(report, staged.synthesis, earlier)
        if synthesis_notices is not None and previous_report is None and report["synthesis"]["status"] == "pending":
            synthesis_notices.append(no_previous_period(periods, start))
        markdown_path = write_report(json_path, report, staged)
        if prior_synthesis is not None and prior_synthesis["status"] == "pending":
            synthesis_stage.remove_run(prior_synthesis)  # the fresh synthesis has a run of its own
        return json_path, markdown_path, report


def period_gap(
    periods: list[synthesis_stage.Period], start: date, covers: Callable[[synthesis_stage.Period], date]
) -> list[str]:
    """`GAP <first> <last>`: the days just before `start` that no recorded period covers, back to the latest day one
    does, where `covers` gives the last day a period covers and any period starting before `start` counts, an
    overlapping one included. A set with no period starting before `start` has covered no day, so it has no gap."""
    found = synthesis_stage.covers_latest([period for period in periods if period.start < start], covers)
    day_before = start - timedelta(days=1)
    if found is None or found[0] >= day_before:
        return []
    return [f"GAP {(found[0] + timedelta(days=1)).isoformat()} {day_before.isoformat()}"]


def no_previous_period(periods: list[synthesis_stage.Period], start: date) -> str:
    """`NO_PREVIOUS_PERIOD <reason>`, why a synthesis is staged with no earlier period to compare: none ends before
    `start`, or the latest that does ends more than `ADJACENT_DAYS` before it."""
    found = synthesis_stage.latest([period for period in periods if period.end < start])
    if found is None:
        return "NO_PREVIOUS_PERIOD no earlier period is recorded"
    return (
        f"NO_PREVIOUS_PERIOD the latest earlier period ends {found.end.isoformat()}, more than "
        f"{synthesis_stage.ADJACENT_DAYS} days before {start.isoformat()}"
    )


def _carry_synthesis(report: dict[str, Any], fresh: dict[str, Any], earlier: dict[str, Any] | None) -> None:
    """Keep a recorded synthesis and its recommendations while the input is unchanged; otherwise start the fresh one,
    keeping a recorded synthesis's recommendations, with their decisions, among its superseded runs."""
    prior = earlier.get("synthesis") if earlier else None
    report["synthesis"] = fresh
    if prior is None or earlier is None:
        return
    recorded = [item for item in earlier["recommendations"] if item["kind"] == "synthesized"]
    if prior["status"] == "complete" and prior["input_sha256"] == fresh["input_sha256"]:
        report["synthesis"] = prior
        report["recommendations"].extend(recorded)
        return
    fresh["superseded"] = list(prior["superseded"])
    if prior["status"] == "complete":
        fresh["superseded"].append(
            {"recorded_at": prior["recorded_at"], "input_sha256": prior["input_sha256"], "recommendations": recorded}
        )


def report_from_config(
    *,
    start: date,
    end: date | None,
    repositories: list[str] | None = None,
    repository_set: str | None = None,
    config_path: Path | None = None,
    services: Services | None = None,
    notices: list[str] | None = None,
    synthesis_notices: list[str] | None = None,
) -> tuple[Path, Path, dict[str, Any]]:
    """The report over the configured scope, through today when `end` is None."""
    services = services or Services()
    config = load_config(config_path)
    name, selected = report_set_name(config, repositories=repositories, repository_set=repository_set)
    return create_report(
        archive_root=Path(config["archive_root"]),
        summary_root=Path(config["summary_root"]),
        repository_set=name,
        repositories=selected,
        start=start,
        end=end or current_day(services),
        flags=load_store(services.flags_path())["flags"],
        checkouts={
            identity.lower(): Path(entry["checkout_path"])
            for identity, entry in config["repositories"].items()
            if entry.get("checkout_path")
        },
        services=services,
        notices=notices,
        synthesis_notices=synthesis_notices,
    )


def synthesize(
    report_path: Path,
    result_path: Path,
    *,
    check: bool = False,
    guarded: bool = False,
    services: Services | None = None,
) -> list[dict[str, Any]]:
    """Record a synthesis result in its report, or with `check` only test that it could be recorded. Returns the
    recommendations it adds. A result is refused, and the report left unchanged, unless the report's synthesis is
    still pending, it is the result file the report named, its input is still what the report sealed, and it passes
    every check. A `guarded` result, one a Claude Code subagent wrote, is recorded only once the reviewer guard claimed
    the synthesis run's current attempt; the self-check, `check`, is the agent's own and leaves that to recording.
    Recording a guarded result spends that attempt before it reads the result, so every refusal from there on, a
    result that is not there, not JSON, past the size bound, or with problems, a read the file system refused, or a
    report it cannot write, leaves the rerun SKILL.md starts of the same prompt to claim the next attempt as a fresh
    agent. A refusal before the spend, such as a wrong result path or a spend it cannot write, keeps the claim for the
    next record."""
    services = services or Services()
    # The self-check writes nothing, so a report it could not replace is left for recording to refuse.
    with _existing_report_lock(report_path, services, writes=not check):
        report = load_report(report_path)
        synthesis = report["synthesis"]
        if synthesis is None or synthesis["status"] == "skipped":
            raise InsightError(f"{report_path} has no synthesis to record; run report again")
        if synthesis["status"] == "complete":
            raise InsightError(f"{report_path} already has a recorded synthesis; it is replaced when its input changes")
        if resolved_path(result_path) != resolved_path(synthesis["result"]):
            raise InsightError(f"The synthesis result must be {synthesis['result']}")
        try:
            context = synthesis_stage.load_context(synthesis)
        except PersistenceError as exc:
            raise InsightError(f"Cannot read the synthesis result: {exc}") from exc
        # The agent read the prompt and input copy in its run, so a result is refused, before any claim is spent, once
        # either differs from what report staged.
        if (changed := synthesis_stage.staged_run_changed(synthesis)) is not None:
            raise InsightError(changed)
        if guarded and not check:
            # The attempt the guard claimed is judged once: spent before the result is read, so a refusal from here on,
            # whatever its cause, leaves a rerun to claim the next attempt as a fresh agent.
            reason = synthesis_stage.unclaimed(synthesis)
            if reason is not None:
                raise InsightError(reason)
            try:
                synthesis_stage.spend_claim(synthesis)
            except synthesis_stage.ClaimError as exc:
                raise InsightError(f"Cannot record the synthesis: {exc}") from exc
        try:
            # The agent writes the result, so a refusal of its JSON quotes none of its text; check_result's may.
            value = read_json(result_path, reviewer_written=True)
            result = synthesis_stage.check_result(value, context, synthesis["input_sha256"])
        except PersistenceError as exc:
            raise InsightError(f"Cannot read the synthesis result: {exc}") from exc
        if check:
            return []
        first = report["next_recommendation_number"]
        added = [
            synthesis_stage.recorded_recommendation(item, f"REC-{number:03d}")
            for number, item in enumerate(result["recommendations"], start=first)
        ]
        report["recommendations"].extend(added)
        report["next_recommendation_number"] = first + len(added)
        synthesis.update(
            {
                "status": "complete",
                "recorded_at": services.now().isoformat(),
                **{key: result[key] for key in ("themes", "mistakes", "persistent_patterns")},
                "reviewer_effectiveness": result["reviewer_effectiveness"],
                "comparison": result["comparison"],
                "categories": result["categories"],
                "custom_rule_patterns": result["custom_rule_patterns"],
            }
        )
        write_report(report_path, report)
        synthesis_stage.remove_run(synthesis)
        return added


def _existing_report_lock(
    report_path: Path, services: Services, *, writes: bool = True
) -> AbstractContextManager[object]:
    """The lock of a report that exists: a lock is a directory beside the report, so a mistyped report path fails
    instead of creating directories there. A report a stat cannot examine, or one that is not a file, is named so,
    never as missing, and, for a command that `writes` the report, a report or Markdown refuse_unchangeable refuses is
    refused before the lock is made. The check is `atomic_file.refusal_reason_when_replaced`'s, since another command
    replaces the report under its lock while this check runs before it, so on Windows a report whose name is hidden for
    a moment is never refused as missing."""
    if reason := refusal_reason_when_replaced(report_path):
        raise InsightError(f"Cannot read insights report {report_path}: it {reason}")
    # A report or Markdown it could not replace is refused before the lock makes its folder beside the report.
    if writes:
        refuse_unchangeable(report_path)
    return services.report_lock(report_path)


def decide(
    report_path: Path,
    recommendation_id: str,
    category: str | None,
    flags: list[str],
    decision: str,
    *,
    analyzer: tuple[str, str, str] | None = None,
    synthesized: str | None = None,
    note: str | None = None,
    services: Services | None = None,
) -> tuple[list[str], list[str]]:
    """Append a decision to one recommendation's history. Returns the flags resolved and those already resolved.

    The subject (a category, an analyzer's coverage, tool, and rule, or a synthesized recommendation's title) and
    linked flags the user was shown must still match, so a decision never lands on a different recommendation or
    resolves a flag linked after the user saw it (a report regenerated in between keeps the ID but can gain flags).
    The subject matches as the report's line printed it, screened, or as recorded, a synthesized title without regard
    to case. Only an accepted recommendation resolves flags, after its decision is recorded (see _resolve_recorded).
    """
    services = services or Services()
    if decision not in DECISIONS:
        raise InsightError(f"Decision must be one of: {', '.join(DECISIONS)}")
    if [category, analyzer, synthesized].count(None) != 2:
        raise InsightError("Name exactly one subject: a category, an analyzer, or a synthesized title")
    _refuse_note(note)
    if decision == "accepted":
        # The store an accepted decision resolves flags in is refused before the lock makes its folder; the flags it
        # resolves are read again under the lock, and the store judged again there (_refuse_unchangeable_decision).
        _refuse_store_with_open(flags, services)
    with _existing_report_lock(report_path, services):
        report = load_report(report_path)
        matching = [item for item in report["recommendations"] if item["id"] == recommendation_id]
        if len(matching) != 1:
            raise InsightError(_not_decidable(report, recommendation_id))
        item = matching[0]
        shown_kind, shown, wanted = _shown_subject(category, analyzer, synthesized)
        if _as_printed(printed_subject(item)) != _as_printed(wanted):
            raise InsightError(
                f"{recommendation_id} is now {item['kind']} {describe(item)!r}, not {shown_kind} {shown!r}; run "
                "report again and confirm the decision with the user"
            )
        if sorted(item["linked_flags"]) != sorted(set(flags)):
            shown_flags = ",".join(sorted(set(flags))) or "none"
            current = ",".join(sorted(item["linked_flags"])) or "none"
            raise InsightError(
                f"{recommendation_id} now links flags {current}, not {shown_flags}; run report again and confirm "
                "the decision with the user"
            )
        resolution = f"Accepted review-insights recommendation {item['id']} ({describe(item)}) in {report_path}"
        pending, skipped = _open_flags(item["linked_flags"], services) if decision == "accepted" else ([], [])
        _refuse_unchangeable_decision(report_path, pending, services)
        entry = _record_decision(item, decision, note, pending, services)
        write_report(report_path, report)
        resolved, already = _resolve_recorded(
            report_path, report, [entry], _resolution_text(resolution, note), services
        )
        return resolved, [*skipped, *already]


def _refuse_unchangeable_decision(report_path: Path, pending: list[str], services: Services) -> None:
    """Refuse, before the decision is recorded, a report or Markdown it could not replace, and, when the decision
    resolves flags, a flag store it could not, read-only or in a folder that takes no new file: a refusal the platform
    reports up front leaves every file as it was,
    where a failure no check can know ahead, such as a store another process holds open, leaves the decision recorded
    with the flags it did resolve (see _resolve_recorded)."""
    refuse_unchangeable(report_path)
    if pending:
        _refuse_unchangeable_store(services)


def _refuse_store_with_open(flags: list[str], services: Services) -> None:
    """Refuse a flag store it could not change when any of `flags` is still open in it, so a decision that would resolve
    one is refused before anything is written; flags all resolved already change no store, which stays unjudged."""
    if not flags:
        return
    status = {flag["id"]: flag["status"] for flag in load_store(services.flags_path())["flags"]}
    if any(status.get(flag) == "open" for flag in flags):
        _refuse_unchangeable_store(services)


def _refuse_unchangeable_store(services: Services) -> None:
    """Refuse a flag store inside a skills directory, read-only, written in a folder that takes no new file, or whose
    lock cannot be taken now: the lock is taken and let go at once, so a lock folder that takes no new file, or a held
    file that does not open for writing, is refused before the decision is written, not only once its flags are
    resolved."""
    refuse_in_skills_directory(services.flags_path())
    refuse_read_only(services.flags_path())
    refuse_uncreatable_target(replaced_file(services.flags_path())[0])
    with store_lock(services.flags_path()):
        pass


def _open_flags(flag_ids: list[str], services: Services) -> tuple[list[str], list[str]]:
    """The flags among `flag_ids` still open, and those already resolved; every one must be in the store."""
    if not flag_ids:
        return [], []
    flags_path = services.flags_path()
    status = {flag["id"]: flag["status"] for flag in load_store(flags_path)["flags"]}
    missing = [flag for flag in flag_ids if flag not in status]
    if missing:
        raise InsightError(f"Linked flags are not in the flag store {flags_path}: {', '.join(missing)}")
    return [flag for flag in flag_ids if status[flag] == "open"], [flag for flag in flag_ids if status[flag] != "open"]


def _refuse_note(note: str | None) -> None:
    """Refuse a blank note, and one holding what review_synthesis's UNSAFE_ARGUMENT matches: SKILL.md passes the
    user's reason back as `--note "<the user's reason>"`, where a shell expands or ends the double quotes at such a
    character, so one that reached this script was escaped or never expanded, and the same note would not reach it
    whole every time."""
    if note is None:
        return
    if not note.strip():
        raise InsightError("A decision note must not be blank")
    if synthesis_stage.UNSAFE_ARGUMENT.search(note):
        raise InsightError(
            f"A decision note must hold no {synthesis_stage.UNSAFE_TEXT}, which the shell expands or ends its double "
            "quotes at or a line cannot carry; restate the reason without them"
        )


def _resolution_text(resolution: str, note: str | None) -> str:
    return f"{resolution}: {note}" if note else resolution


def _resolve_recorded(
    report_path: Path, report: dict[str, Any], entries: list[dict[str, Any]], text: str, services: Services
) -> tuple[list[str], list[str]]:
    """Resolve the flags the written decision entries list. The decision is recorded first, so a resolved flag
    always points at a decision the report holds; when the store fails partway, the entries are rewritten to list
    only the flags resolved, and deciding again resolves the rest. A competing resolution is preserved and omitted
    from these entries. Returns the flags this call resolved and those resolved by another call."""
    wanted = list(dict.fromkeys(flag for entry in entries for flag in entry["resolved_flags"]))
    resolved: list[str] = []
    skipped: list[str] = []
    try:
        for flag_id in wanted:
            try:
                resolve_flag(services.flags_path(), flag_id, text)
            except FlagAlreadyResolved:
                skipped.append(flag_id)
            else:
                resolved.append(flag_id)
    except (FlagError, PersistenceError, OSError, json_writer.JsonWriteRefused) as exc:
        for entry in entries:
            entry["resolved_flags"] = [flag for flag in entry["resolved_flags"] if flag in resolved]
        write_report(report_path, report)
        left = ", ".join(flag for flag in wanted if flag not in resolved and flag not in skipped)
        raise InsightError(
            f"The decision is recorded in {report_path}, but flags {left} could not be resolved: {exc}; decide "
            "again to resolve them"
        ) from exc
    if skipped:
        for entry in entries:
            entry["resolved_flags"] = [flag for flag in entry["resolved_flags"] if flag in resolved]
        write_report(report_path, report)
    return resolved, skipped


def _record_decision(
    item: dict[str, Any], decision: str, note: str | None, resolved: list[str], services: Services
) -> dict[str, Any]:
    entry = {"decision": decision, "decided_at": services.now().isoformat(), "note": note, "resolved_flags": resolved}
    item["decision"] = decision
    item["decision_history"].append(entry)
    return entry


def decide_custom(
    report_path: Path,
    flags: list[str],
    decision: str,
    *,
    rules: list[str],
    note: str | None = None,
    services: Services | None = None,
) -> tuple[list[str], list[str], int]:
    """Record one decision for every custom-candidate analyzer recommendation together, as the user was asked about
    them in one question. Returns the flags resolved, those already resolved, and how many were decided. The rules
    the user was shown, by their IDs, and the flags, the union of theirs, must still match: a rule a regenerated report
    added, even one linked only to flags the user was shown, was never asked about, and an ID stays with its subject,
    so the IDs name exactly the rules the question named."""
    services = services or Services()
    if decision not in DECISIONS:
        raise InsightError(f"Decision must be one of: {', '.join(DECISIONS)}")
    _refuse_note(note)
    if decision == "accepted":
        # The store an accepted decision resolves flags in is refused before the lock makes its folder; the flags it
        # resolves are read again under the lock, and the store judged again there (_refuse_unchangeable_decision).
        _refuse_store_with_open(flags, services)
    with _existing_report_lock(report_path, services):
        report = load_report(report_path)
        items = custom_candidates(report)
        if not items:
            raise InsightError(f"{report_path} has no custom-candidate recommendations")
        current = sorted(item["id"] for item in items)
        if current != sorted(set(rules)):
            raise InsightError(
                f"The custom-candidate recommendations are now {','.join(current)}, not "
                f"{','.join(sorted(set(rules))) or 'none'}; run report again and confirm the decision with the user"
            )
        linked = sorted({flag for item in items for flag in item["linked_flags"]})
        if linked != sorted(set(flags)):
            raise InsightError(
                f"The custom-candidate recommendations now link flags {','.join(linked) or 'none'}, not "
                f"{','.join(sorted(set(flags))) or 'none'}; run report again and confirm the decision with the user"
            )
        resolution = f"Accepted the custom-candidate analyzer recommendations in {report_path}"
        pending, skipped = _open_flags(linked, services) if decision == "accepted" else ([], [])
        _refuse_unchangeable_decision(report_path, pending, services)
        entries = [
            _record_decision(item, decision, note, [flag for flag in item["linked_flags"] if flag in pending], services)
            for item in items
        ]
        write_report(report_path, report)
        resolved, already = _resolve_recorded(
            report_path, report, entries, _resolution_text(resolution, note), services
        )
        return resolved, [*skipped, *already], len(items)


def _as_printed(key: tuple[str, ...]) -> tuple[str, ...]:
    """A subject key as the report's lines print it, so a decision naming the subject as printed matches it. Two
    subjects that print alike never share an ID, which `decide` matches first."""
    return tuple(synthesis_stage.screened(part) for part in key)


def _quoted(value: str) -> str:
    return f'"{synthesis_stage.screened(value)}"'


def decide_arguments(item: dict[str, Any]) -> str:
    """The `decide` arguments, before the decision, that name one recommendation as its lines showed it: its ID, its
    subject (a category, an analyzer's coverage, tool, and rule, or a synthesized title), and its linked flags.

    Each value is double-quoted and screened as every line prints it: on one line, with `?` for each character a shell
    would expand in double quotes or end them at, a curly double quote in PowerShell among them, so the arguments pass
    through Bash and PowerShell unchanged, and `decide` matches a subject named as printed (see _as_printed). A
    subject that begins with `-` is bound to its option (see bound_values), so it is read as the value it is."""
    if item["kind"] == "category":
        subject = f"--category {_quoted(item['category'])}"
    elif item["kind"] == "analyzer":
        subject = "--analyzer " + " ".join(_quoted(item[part]) for part in ("coverage", "tool", "rule"))
    else:
        subject = f"--synthesized {_quoted(item['title'])}"
    return f"{item['id']} {subject} --flags {_quoted(','.join(item['linked_flags']) or 'none')}"


def _shown_subject(
    category: str | None, analyzer: tuple[str, str, str] | None, synthesized: str | None
) -> tuple[str, str, tuple[str, ...]]:
    """The subject the user was shown: its kind, how to name it, and its key as printed_subject gives it."""
    if category is not None:
        return "category", category, ("category", category)
    if analyzer is not None:
        coverage, tool, rule = analyzer
        key = printed_subject({"kind": "analyzer", "coverage": coverage, "tool": tool, "rule": rule})
        return "analyzer", f"{coverage} {tool} {rule}", key
    if synthesized is not None:
        return "synthesized", synthesized, subject_key({"kind": "synthesized", "title": synthesized})
    raise InsightError("Name exactly one subject: a category, an analyzer, or a synthesized title")


def _print_synthesis(report: dict[str, Any], notices: Iterable[str] = ()) -> None:
    """The synthesis state; `notices` are the lines that precede the prompt of a pending synthesis."""
    synthesis = report["synthesis"]
    if synthesis is None or synthesis["status"] == "skipped":
        print("SYNTHESIS skipped")
        return
    if synthesis["status"] == "pending":
        for notice in notices:
            print(single_line(notice))
        print(single_line(f"SYNTHESIS_PROMPT {synthesis['prompt']}"))
        print(single_line(f"SYNTHESIS_RESULT {synthesis['result']}"))
        return
    print(single_line(f"SYNTHESIS recorded {synthesis['recorded_at']}"))
    items = [item for item in report["recommendations"] if item["kind"] == "synthesized"]
    for item in synthesis_stage.presented(items):
        _print_synthesized(item)


def _print_synthesized(item: dict[str, Any]) -> None:
    flags = ",".join(item["linked_flags"]) or "none"
    target = synthesis_stage.describe_target(item["target"])
    print(
        single_line(
            f"SYNTHESIZED {item['id']} type={item['type']} priority={item['priority']} decision={item['decision']} "
            f"flags={flags}"
        )
    )
    print(single_line(f"TITLE {item['id']} {item['title']}"))
    print(single_line(f"TARGET {item['id']} {target}"))
    print(single_line(f"CHANGE {item['id']} {flat_text(item['change'])}"))
    print(single_line(f"RATIONALE {item['id']} {flat_text(item['rationale'])}"))
    for ref in item["evidence"][:EXAMPLES_PRINTED]:
        print(single_line(f"EXAMPLE {item['id']} {flat_text(ref)}"))
    print(single_line(f"DECIDE {decide_arguments(item)}"))


def custom_candidates(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for item in report["recommendations"] if item.get("coverage") == "custom-candidate"]


def _print_custom_candidates(report: dict[str, Any]) -> None:
    """One summary line for every custom-candidate rule, decided together, then the synthesis's patterns of them, and
    last the `decide-custom` arguments, before the decision, that name the rules and the flags the summary line
    showed."""
    items = custom_candidates(report)
    if not items:
        return
    decisions = {item["decision"] for item in items}
    flags = ",".join(sorted({flag for item in items for flag in item["linked_flags"]})) or "none"
    rules = ",".join(sorted(item["id"] for item in items))
    print(
        single_line(
            f"CUSTOM_CANDIDATES rules={len(items)} findings={sum(item['finding_count'] for item in items)} "
            f"decision={decisions.pop() if len(decisions) == 1 else 'mixed'} flags={flags}"
        )
    )
    for fact in synthesis_stage.custom_pattern_facts(report):
        print(single_line(fact))
    print(single_line(f'DECIDE_CUSTOM --rules "{rules}" --flags "{flags}"'))


def _print_report(report: dict[str, Any], synthesis_notices: Iterable[str] = ()) -> None:
    _print_synthesis(report, synthesis_notices)
    for item in report["recommendations"]:
        flags = ",".join(item["linked_flags"]) or "none"
        if item["kind"] == "synthesized" or item.get("coverage") == "custom-candidate":
            continue
        if item["kind"] == "category":
            print(
                single_line(
                    f"RECOMMENDATION {item['id']} {synthesis_stage.screened(item['category'])} "
                    f"findings={item['finding_count']} "
                    f"decision={item['decision']} flags={flags}"
                )
            )
            entry = synthesis_stage.category_entry(report, item["category"])
            for fact in synthesis_stage.category_facts(report, item["id"], entry) if entry else []:
                print(single_line(fact))
        else:
            print(
                single_line(
                    f"ANALYZER {item['id']} coverage={item['coverage']} tool={synthesis_stage.screened(item['tool'])} "
                    f"rule={synthesis_stage.screened(item['rule'])} "
                    f"findings={item['finding_count']} repositories={','.join(item['repositories'])} "
                    f"decision={item['decision']} flags={flags}"
                )
            )
            # A rule its findings named under one coverage and tool is all said by its ANALYZER line.
            for row in item["tools"] if len(item["tools"]) > 1 else []:
                print(
                    single_line(
                        f"ANALYZER_TOOL {item['id']} coverage={row['coverage']} "
                        f"tool={synthesis_stage.screened(row['tool'])} findings={row['findings']}"
                    )
                )
        for row in item["reviewers"]:
            print(
                single_line(
                    f"REVIEWER {item['id']} {flat_text(row['reviewer'])} model={flat_text(row['model'])} "
                    f"findings={row['findings']} flagged={row['flagged_findings']} "
                    f"addressed={_outcome(row['addressed'])} still_present={_outcome(row['still_present'])}"
                )
            )
        for entry in item.get("evidence", [])[:EXAMPLES_PRINTED]:
            print(single_line(f"EXAMPLE {item['id']} {_example(entry)}"))
        print(single_line(f"DECIDE {decide_arguments(item)}"))
    _print_custom_candidates(report)


def _run_decide_custom(args: argparse.Namespace, services: Services | None) -> int:
    shown = [] if args.flags == "none" else [flag for flag in args.flags.split(",") if flag]
    rules = [rule for rule in args.rules.split(",") if rule]
    resolved, skipped, count = decide_custom(
        args.report, shown, args.decision, rules=rules, note=args.note, services=services
    )
    for flag_id in resolved:
        print(single_line(f"FLAG_RESOLVED {flag_id}"))
    for flag_id in skipped:
        print(single_line(f"FLAG_ALREADY_RESOLVED {flag_id}"))
    print(single_line(f"DECIDED custom-candidates rules={count} {args.decision}"))
    return 0


def _run_report(args: argparse.Namespace, services: Services | None) -> int:
    notices: list[str] = []
    synthesis_notices: list[str] = []
    json_path, markdown_path, report = report_from_config(
        start=args.start,
        end=args.end,
        repositories=args.repositories,
        repository_set=args.repository_set,
        config_path=args.config,
        services=services,
        notices=notices,
        synthesis_notices=synthesis_notices,
    )
    print(single_line(f"REPORT {json_path}"))
    print(single_line(f"MARKDOWN {markdown_path}"))
    for fact in [*notices, *review_signals.facts(report["signals"])]:
        print(single_line(fact))
    _print_report(report, synthesis_notices)
    return 0


def _run_synthesize(args: argparse.Namespace, services: Services | None) -> int:
    """`synthesize`: a refused result prints each problem, so the agent can fix them all before checking again.
    Recording names the runtime the session runs in: on Claude Code a result a subagent wrote, not one the session
    worked `--inline`, must come from the guarded agent. A synthesis is reviewer work that records the runtime it ran
    on, so a Pi session can neither check nor record one, and `--host pi` is refused as support still in progress; the
    deterministic commands still run there."""
    refuse_pi(os.environ if services is None else services.environ, args.host)
    if not args.check and args.host is None:
        raise InsightError("synthesize needs --host, the runtime this session runs in, to record a result")
    guarded = args.host == "claude-code" and not args.inline
    try:
        added = synthesize(args.report, args.result, check=args.check, guarded=guarded, services=services)
    except synthesis_stage.SynthesisError as exc:
        for problem in exc.problems[: synthesis_stage.PROBLEMS_SHOWN]:
            print(f"PROBLEM {flat_text(problem)}")
        print(single_line(f"FAILED {exc}"))
        return 1
    if args.check:
        print(single_line(f"VALID {args.result}"))
        return 0
    report = load_report(args.report)
    print(single_line(f"MARKDOWN {args.report.with_suffix('.md')}"))
    _print_synthesis(report)
    print(single_line(f"SYNTHESIZED_COUNT {len(added)}"))
    return 0


def bound_values(arguments: list[str]) -> list[str]:
    """`arguments` with each BOUND_OPTIONS option and the values after it made one `--option=value` argument, so
    argparse reads a value that begins with `-` as the value it is."""
    bound: list[str] = []
    position = 0
    while position < len(arguments):
        count = BOUND_OPTIONS.get(arguments[position], 0)
        values = arguments[position + 1 : position + 1 + count]
        if count and len(values) == count:
            bound.append(f"{arguments[position]}={BOUND_SEPARATOR.join(values)}")
        else:
            bound.append(arguments[position])
            values = []
        position += 1 + len(values)
    return bound


def _analyzer_subject(value: str) -> tuple[str, ...]:
    """An argparse type: the coverage, tool, and rule `--analyzer` was given, bound as one value."""
    parts = tuple(value.split(BOUND_SEPARATOR))
    if len(parts) != 3:
        raise argparse.ArgumentTypeError("expected the coverage, tool, and rule an ANALYZER line named")
    return parts


def _add_synthesize_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--report", required=True, type=Path, help="the insights.json a report printed")
    parser.add_argument("--result", required=True, type=Path, help="the SYNTHESIS_RESULT file")
    parser.add_argument("--check", action="store_true", help="only check the result; record nothing")
    parser.add_argument(
        "--host", choices=sorted((RUNTIME_HOSTS - {"auto"}) | {PI_HOST}), help="the runtime this session runs in"
    )
    parser.add_argument("--inline", action="store_true", help="this session followed the prompt itself")


def main(arguments: list[str] | None = None, services: Services | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, help="defaults to CODE_REVIEW_CONFIG or the standard config path")
    commands = parser.add_subparsers(dest="command", required=True)
    scope_parser = commands.add_parser("scope")
    named = scope_parser.add_mutually_exclusive_group()
    named.add_argument("--repository", action="append", dest="repositories", help="the report's own --repository")
    named.add_argument("--repository-set", help="the report's own --repository-set")
    report_parser = commands.add_parser("report")
    report_parser.add_argument("--start", required=True, type=parse_date, help="inclusive ISO date")
    report_parser.add_argument("--end", type=parse_date, help="inclusive ISO date (default: today, in UTC)")
    scope = report_parser.add_mutually_exclusive_group()
    scope.add_argument("--repository", action="append", dest="repositories")
    scope.add_argument("--repository-set")
    decide_parser = commands.add_parser("decide")
    decide_parser.add_argument("--report", required=True, type=Path, help="the insights.json a report printed")
    decide_parser.add_argument("recommendation")
    subject = decide_parser.add_mutually_exclusive_group(required=True)
    subject.add_argument("--category", help="the category a RECOMMENDATION line named")
    subject.add_argument(
        "--analyzer",
        type=_analyzer_subject,
        metavar="COVERAGE TOOL RULE",
        help="the coverage, tool, and rule an ANALYZER line named",
    )
    subject.add_argument("--synthesized", metavar="TITLE", help="the title a TITLE line named")
    custom_parser = commands.add_parser("decide-custom")
    custom_parser.add_argument("--report", required=True, type=Path, help="the insights.json a report printed")
    custom_parser.add_argument("--rules", required=True, help="the DECIDE_CUSTOM line's rule IDs, comma-separated")
    custom_parser.add_argument("--flags", required=True, help="the CUSTOM_CANDIDATES line's flags= value")
    custom_parser.add_argument("decision", choices=DECISIONS)
    custom_parser.add_argument("--note")
    _add_synthesize_parser(commands.add_parser("synthesize"))
    decide_parser.add_argument(
        "--flags", required=True, help="the flags= value the line printed: comma-separated IDs or none"
    )
    decide_parser.add_argument("decision", choices=DECISIONS)
    decide_parser.add_argument("--note")
    args = parser.parse_args(bound_values(sys.argv[1:] if arguments is None else arguments))
    try:
        if args.command == "report":
            return _run_report(args, services)
        if args.command == "synthesize":
            return _run_synthesize(args, services)
        if args.command == "decide-custom":
            return _run_decide_custom(args, services)
        if args.command == "scope":
            lines = (
                named_scope(
                    args.config,
                    services or Services(),
                    repositories=args.repositories,
                    repository_set=args.repository_set,
                )
                if args.repositories is not None or args.repository_set is not None
                else working_scope(args.config, services or Services())
            )
            print("\n".join(single_line(line) for line in lines))
            return 0
        shown_flags = [] if args.flags == "none" else [flag for flag in args.flags.split(",") if flag]
        resolved, skipped = decide(
            args.report,
            args.recommendation,
            args.category,
            shown_flags,
            args.decision,
            analyzer=tuple(args.analyzer) if args.analyzer else None,
            synthesized=args.synthesized,
            note=args.note,
            services=services,
        )
        for flag_id in resolved:
            print(single_line(f"FLAG_RESOLVED {flag_id}"))
        for flag_id in skipped:
            print(single_line(f"FLAG_ALREADY_RESOLVED {flag_id}"))
        print(single_line(f"DECIDED {args.recommendation} {args.decision}"))
        return 0
    except EXPECTED_ERRORS as exc:
        print(single_line(f"FAILED {exc}"))
        return 1


if __name__ == "__main__":
    run_main(main)
