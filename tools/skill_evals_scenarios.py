"""Loading a skill's evaluation scenarios: their fixtures, documents, reviewer files, trigger requests, and the
expectations each run is judged against."""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import sys
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from itertools import pairwise
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))

import json_writer
from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))
sys.path.insert(0, str(sibling_scripts("review-document")))
sys.path.insert(0, str(sibling_scripts("review-insights")))
sys.path.insert(0, str(sibling_scripts("audit-skill")))

import calendar_date
import command_wrappers
import file_presence
import json_reader
import private_folder
import skill_inventory
import type_check_roots
import whole_number
from agent_configuration import held_code_path, is_agent_instruction_path
from bash_syntax import BashSyntaxError
from git_client import NO_HOOKS, GitClient, subprocess_runner
from name_lists import listed_name, listed_names
from path_containment import resolved_path, within
from path_keys import path_order
from review_binaries import BINARY_ANCHOR_LINE
from review_canary import FixtureError, fixture_change
from review_config import ConfigurationError, validate_repository_identity
from review_document import normalized, specialists_manifest
from review_documents import document_format
from review_flags import FlagError, load_store
from review_io import PersistenceError
from review_records import (
    ANALYZER_COVERAGES,
    CI_DISPOSITIONS,
    FLAG_ID,
    LEDGER_ID,
    CiDisposition,
    partial_diff_readers,
    source_parts,
    unread_lines,
)
from review_runtime import (
    DOCUMENT_STAGES,
    GENERIC_SPECIALIST,
    UNREVIEWED_SUFFIXES,
    RuntimeContractError,
    declared_reviewer_files,
    given_ci_results,
    unreviewed_suffix,
    validate_adapter_manifest,
)
from review_specialists import (
    cited_lines,
    diff_block_sides,
    ignores_uncovered,
    parse_unified_diff,
    renamed_from,
    route,
    uncovered,
)
from review_synthesis import TYPES as RECOMMENDATION_TYPES
from review_vocabularies import DISPOSITIONS as RECORD_DISPOSITIONS
from review_vocabularies import SEVERITY_RANK
from review_vocabularies import VERDICTS as RECORD_VERDICTS
from suite_names import is_suite_name

from deployer import fsops
from tools import runtime_canary
from tools.skill_evals_records import (
    FAILED_CALL,
    MODELS,
    Record,
    RecordError,
    RoutePin,
    entry_severity,
    findings,
    judgments,
    review,
    session_calls,
    synthesized,
)

PLATFORM_ALLOWED = {
    "pathlib.PureWindowsPath": "refuses a path a scenario names that Windows reads as absolute, a drive's included, "
    "on every platform, since a scenario runs on each"
}


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SCENARIO_ROOT = REPOSITORY_ROOT / "tests" / "fixtures" / "skill-evals"
# The record's own vocabulary, from ejryan89-code-review-core's record module, in a stable order for messages:
# severities from the lowest rank, dispositions alphabetically. A review scenario's run holds no flag store, so no flag
# sets a finding aside and no review there reaches APPROVED_WITH_FLAGGED.
SEVERITIES = tuple(sorted(SEVERITY_RANK, key=SEVERITY_RANK.__getitem__))
VERDICTS = tuple(verdict for verdict in RECORD_VERDICTS if verdict != "APPROVED_WITH_FLAGGED")
DISPOSITIONS = tuple(sorted(RECORD_DISPOSITIONS))
TRIGGER = "trigger"
SYNTHESIS = "synthesis"
MODES = ("initial", "re-review", SYNTHESIS, TRIGGER)
# A synthesis scenario: the one skill whose synthesis it judges, the folders of its fixture, which a run copies, and
# its flag store. A flag is named as the record and the flag store name it (FLAG_ID).
SYNTHESIS_SKILL = "review-insights"
SYNTHESIS_FOLDERS = ("archive", "checkout")
FLAGS = "flags.json"
SCENARIO_FIELDS = frozenset({"skill", "mode", "expectations"})
# The field that marks a scenario known to pass inconsistently on unchanged code, and the runs of it each model gets
# at least, so its row carries a pass count of several runs where one run could not tell a regression from noise.
VARIES = "varies"
VARYING_RUNS = 3
# Where a trigger scenario's shipped skills are.
SHIPPED_SKILLS = "skills"
# The folder in a run's own folder where a document scenario's document is written for the skill to review.
DOCUMENT_FOLDER = "document"
# A by-name document scenario's folders in the model's home: the one the document is staged in, one folder down from
# the session's working directory, and the two decoys review-document's `resolve` passes over, a hidden folder and
# another checkout, each holding a copy under the same name.
BY_NAME_FOLDER = "drafts"
HIDDEN_DECOY = ".drafts-old"
CHECKOUT_DECOY = "old-checkout"
# What the `resolved` kind reads in the session's own tool calls: the search tools, the programs `_search_programs`
# names, review-document's script, and, since no reader here parses PowerShell as pwsh does, a PowerShell command's
# search program at a command's start, an assignment's right side included, and the script's `resolve` and `build`
# commands in its text. A Bash command is read through audit-skill's `bash_programs`, the one Bash grammar, which finds
# every program Bash runs, past assignments, wrappers, and shell scripts.
SEARCH_TOOLS = frozenset({"Glob", "Grep"})
DOCUMENT_SCRIPT_NAME = "review_document.py"
DOCUMENT_SCRIPT = r"review_document\.py[\"']?\s+"
# A repository reviewer's scenario: the skill that runs a reviewer manifest on a fixture, where this repository's own
# skills are, and the folders of a reviewer whose files are placed, besides its SKILL.md and what its manifest declares.
REVIEWER_SKILL = "review-prs"
REPOSITORY_SKILLS = PurePosixPath(type_check_roots.REPOSITORY_SKILLS)
REVIEWER_FOLDERS = ("references", "scripts")
# The ending a repository reviewer's fixture holds a file under, which the run's copy drops.
HELD = ".fixture"
# The identity the throwaway checkout's one commit is made under, so no identity of the user's is needed or recorded,
# and signing is disabled.
COMMIT = ["-c", "user.name=skill-evals", "-c", "user.email=skill-evals@example.invalid", "-c", "commit.gpgsign=false"]


class ScenarioError(Exception):
    """A scenario that cannot be loaded."""


@dataclass(frozen=True)
class Expectation:
    label: str
    # The reason the record fails the expectation, or None when it passes.
    check: Callable[[Record], str | None]
    # Whether it reads only the session's own tool calls, SESSION_CALLS, so a by-name run that recorded no review is
    # still judged on them when its record source carries them.
    from_transcript: bool = False
    # Whether the record fails it on severity alone: a finding meets all else it asks, below the severity it asks.
    below_severity: Callable[[Record], bool] = lambda _record: False


@dataclass(frozen=True, kw_only=True)
class Scenario:
    skill: str
    name: str
    directory: Path
    mode: str
    prior: Path | None
    expectations: tuple[Expectation, ...]
    # A document scenario's document, and the version committed before it, if any; None for a fixture scenario.
    document: Path | None = None
    base: Path | None = None
    # A repository reviewer's scenario: the reviewer, the checkout its files come from, and those files, each by its
    # path in the checkout, which the run places at the same path in both trees of a throwaway copy of the fixture.
    reviewer: str | None = None
    checkout: Path | None = None
    placed: tuple[str, ...] = ()
    # The document stage a document scenario starts the skill at, or None for the skill's default.
    stage: str | None = None
    # Whether a document scenario starts the skill with its document's file name alone, staged in the model's home.
    by_name: bool = False
    # A fixture's held files, each by its path in the fixture, which a throwaway copy of it restores.
    held: tuple[str, ...] = ()
    # A trigger scenario's requests that should start its skill, and its near misses, which should not: its
    # neighbours' requests, then its requests no skill serves.
    requests: tuple[str, ...] = ()
    near_misses: tuple[str, ...] = ()
    # Each route of the scenario's reviewer manifest that pins a model or an effort.
    pins: tuple[RoutePin, ...] = ()
    # A synthesis scenario's inclusive date range, as ISO dates, and the repository it analyzes.
    period: tuple[str, str] | None = None
    repository: str | None = None
    # Whether the scenario is known to pass inconsistently on unchanged code, so it runs VARYING_RUNS times at least.
    varies: bool = False


def quote(value: str) -> str:
    return json_writer.dumps(value, ensure_ascii=False)


def _fields(spec: Mapping[str, object], required: set[str], optional: frozenset[str] = frozenset()) -> None:
    missing = sorted(required - set(spec))
    unknown = sorted(set(spec) - required - optional)
    if missing:
        raise ScenarioError(f"{spec.get('kind')} expectation lacks {', '.join(missing)}")
    if unknown:
        raise ScenarioError(f"{spec.get('kind')} expectation does not take {listed_names(unknown, line=str)}")


def _choice(value: object, choices: Sequence[str], what: str) -> str:
    if value not in choices:
        raise ScenarioError(f"{what} must be one of {', '.join(choices)}, not {quote(str(value))}")
    return str(value)


def _path(value: object) -> str:
    """A plain relative path. One either platform reads as absolute, a drive's included, is refused on both, since a
    scenario runs on each: on Windows, a path joined to a drive leaves the scenario's folder."""
    if (
        not isinstance(value, str)
        or not value
        or "\\" in value
        or PurePosixPath(value).is_absolute()
        or PureWindowsPath(value).anchor
        or ".." in PurePosixPath(value).parts
        or str(PurePosixPath(value)) != value
    ):
        raise ScenarioError(f"path must be a plain relative path, not {quote(str(value))}")
    return value


def _count(value: object, what: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ScenarioError(f"{what} must be a count, not {quote(str(value))}")
    return value


def _lines(value: object) -> tuple[int, ...]:
    if (
        not isinstance(value, list)
        or not value
        or any(not isinstance(line, int) or isinstance(line, bool) or line < 1 for line in value)
        or len(set(value)) != len(value)
    ):
        raise ScenarioError(f"lines must be distinct positive line numbers, not {quote(str(value))}")
    return tuple(sorted(value))


def _entry(value: object) -> tuple[int, str]:
    refused = ScenarioError(f"entry must look like v1:F001, not {quote(str(value))}")
    match = LEDGER_ID.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        raise refused
    return whole_number.read(match[1], refused), match[2]


def _where(path: str, lines: tuple[int, ...]) -> str:
    return f"{path}:{','.join(str(line) for line in lines)}"


def _rank(severity: str) -> int:
    return SEVERITIES.index(severity)


def _source(spec: Mapping[str, object]) -> str | None:
    """The reviewer an expectation names in `source`, or None when it names none and any reviewer counts."""
    if "source" not in spec:
        return None
    if not isinstance(spec["source"], str) or not spec["source"].strip():
        raise ScenarioError("source must be a reviewer's id; leave it out for any reviewer")
    return spec["source"].strip()


def _raised_by(finding: Mapping[str, Any], source: str | None) -> bool:
    """Whether the reviewer `source` is one of those the finding's `source` names, or any reviewer counts."""
    return source is None or source in source_parts(str(finding.get("source", "")))


def _cited(value: object) -> tuple[str, tuple[int, ...]]:
    """A `finding`'s `cited`: the path the finding must cite, and the lines its cite may start at."""
    if not isinstance(value, Mapping) or set(value) != {"path", "lines"}:
        raise ScenarioError(f"cited must be an object with path and lines, not {quote(str(value))}")
    return _path(value["path"]), _lines(value["lines"])


def _citing(cited: Mapping[str, Any] | None) -> str:
    """What a finding cites, as `<path>:<line>` or `<path>:<line>-<end>`, or `nothing`."""
    if not isinstance(cited, Mapping):
        return "nothing"
    line, end = cited.get("line"), cited.get("end_line")
    return f"{listed_name(str(cited.get('path')), str)}:{line}" + (f"-{end}" if end is not None and end != line else "")


def _category(spec: Mapping[str, object]) -> str | None:
    """The category a `finding` names, or None when it takes any."""
    if "category" not in spec:
        return None
    category = spec["category"]
    if not isinstance(category, str) or not category.strip():
        raise ScenarioError("category must be a category name; leave it out for any category")
    return category.strip()


def _mentions(value: object, holder: str = "the finding's title") -> tuple[str, ...]:
    """An expectation's `mentions`: the texts any one of which `holder`, a finding's title or a note, must hold, each as
    given."""
    if not isinstance(value, list) or not value or any(not isinstance(text, str) or not text.strip() for text in value):
        raise ScenarioError(
            f"mentions must be a list of one text or more, any one of which {holder} holds, not {quote(str(value))}"
        )
    return tuple(value)


# A place a `finding` expectation judges: a path and the lines of it a finding may sit on.
Place = tuple[str, tuple[int, ...]]

# The fields a `finding` expectation may give beside its place or places and its severity.
FINDING_OPTIONS = frozenset({"category", "source", "cited", "analyzer", "mentions"})


def _places(spec: Mapping[str, object]) -> tuple[Place, ...]:
    """A `finding`'s places: its `path` and `lines`, or each place its `at` lists, two or more on distinct paths, any
    one of which a finding may sit at. Raise ScenarioError for a spec that gives both, neither, or a malformed one."""
    if "at" not in spec:
        if "path" not in spec and "lines" not in spec:
            raise ScenarioError("finding expectation lacks path and lines, or at")
        _fields(spec, {"kind", "path", "lines", "severity"}, FINDING_OPTIONS)
        return ((_path(spec["path"]), _lines(spec["lines"])),)
    if "path" in spec or "lines" in spec:
        raise ScenarioError("finding expectation takes either path and lines or at, not both")
    _fields(spec, {"kind", "at", "severity"}, FINDING_OPTIONS)
    at = spec["at"]
    if (
        not isinstance(at, list)
        or len(at) < 2
        or any(not isinstance(place, Mapping) or set(place) != {"path", "lines"} for place in at)
    ):
        raise ScenarioError(
            "at must list two places or more, each an object with path and lines; use path and lines for one"
        )
    places = tuple((_path(place["path"]), _lines(place["lines"])) for place in at)
    paths = [path for path, _lines_of in places]
    for path in paths:
        if paths.count(path) > 1:
            raise ScenarioError(f"at names {path} twice: give each path's lines in one place")
    return places


def finding_places(item: Mapping[str, Any]) -> tuple[Place, ...]:
    """The places of a `finding` the loader has read (`_places`), each with its lines sorted."""
    listed = item.get("at", [item])
    return tuple((place["path"], tuple(sorted(place["lines"]))) for place in listed)


def _wheres(places: Sequence[Place]) -> str:
    """Places as `<path>:<lines>`, joined with ` or `."""
    return " or ".join(_where(path, lines) for path, lines in places)


def _by_path(items: Sequence[tuple[str, str]]) -> str:
    """Findings, each a path and its description, as `on <path>: <finding>, ...` for each path, in order."""
    return "; ".join(
        f"on {path}: {', '.join(described for at, described in items if at == path)}"
        for path in dict.fromkeys(path for path, _described in items)
    )


def finding_expectation(spec: Mapping[str, object]) -> Expectation:
    places = _places(spec)
    cited = _cited(spec["cited"]) if "cited" in spec else None
    severity = _choice(spec["severity"], SEVERITIES, "severity")
    category = _category(spec)
    source = _source(spec)
    # The coverage alone is judged, never the tool or rule: a model may name a sibling rule correctly, and the pipeline
    # holds an `available` tool to the repository's analyzer inventory before the record is written.
    analyzer = _choice(spec["analyzer"], ANALYZER_COVERAGES, "analyzer") if "analyzer" in spec else None
    mentions = _mentions(spec["mentions"]) if "mentions" in spec else ()

    def matches(finding: Mapping[str, Any]) -> bool:
        if not _raised_by(finding, source):
            return False
        if category is not None and str(finding.get("category", "")).casefold() != category.casefold():
            return False
        if analyzer is not None and _coverage(finding) != analyzer:
            return False
        return cited is None or _cites(finding.get("cited"), cited)

    def worded(finding: Mapping[str, Any]) -> bool:
        title = str(finding.get("title", "")).casefold()
        return not mentions or any(text.casefold() in title for text in mentions)

    def severe(finding: Mapping[str, Any]) -> bool:
        return _rank(finding["severity"]) >= _rank(severity)

    def there(record: Record) -> list[tuple[Place, Mapping[str, Any]]]:
        """Each finding at a place that meets every field asked but, perhaps, the severity and the texts."""
        return [
            ((path, lines), finding)
            for path, lines in places
            for finding in findings(record)
            if finding["path"] == path and finding["line"] in lines and matches(finding)
        ]

    def below_severity(record: Record) -> bool:
        named = [finding for _place, finding in there(record) if worded(finding)]
        return bool(named) and not any(map(severe, named))

    def check(record: Record) -> str | None:
        candidates = there(record)
        if any(severe(finding) and worded(finding) for _place, finding in candidates):
            return None
        low = _by_path([(at[0], describe(item, at[1])) for at, item in candidates if worded(item)])
        # A finding that meets all but the texts is the planted defect in other words, or another defect: the reason
        # gives its title, which tells a reader which.
        unnamed = _by_path(
            [(at[0], describe(item, at[1])) for at, item in candidates if severe(item) and not worded(item)]
        )
        other = f"none of its texts in a title {unnamed}"
        if low:
            return f"caught below severity {low}; wanted at least {wanted}" + (f"; {other}" if unnamed else "")
        if unnamed:
            return f"{other}; wanted at least {wanted}"
        found = findings(record)
        seen = [
            f"findings on {path}: "
            + (", ".join(describe(finding, lines) for finding in found if finding["path"] == path) or "none")
            for path, lines in places
        ]
        where = "on those lines" if len(places) == 1 else "at any of those places"
        return f"no finding at least {wanted} {where}; {'; '.join(seen)}"

    def describe(finding: Mapping[str, Any], lines: Sequence[int]) -> str:
        kind = f" {listed_name(str(finding.get('category')), str)}" if category is not None else ""
        raised = f" by {finding.get('source')}" if source is not None else ""
        citing = f" citing {_citing(finding.get('cited'))}" if cited is not None else ""
        covered = "" if analyzer is None else f" with {_coverage(finding) or 'no'} analyzer coverage"
        title = finding.get("title")
        named = f" titled {quote(str(title))}" if title else " with no title"
        titled = named if mentions and finding["line"] in lines else ""
        return f"{finding['severity']}{kind}{raised} at line {finding['line']}{citing}{covered}{titled}"

    asked = [
        severity,
        category or "",
        f"by {source}" if source else "",
        f"citing {_where(*cited)}" if cited else "",
        f"with {analyzer} analyzer coverage" if analyzer else "",
        f"mentioning {' or '.join(map(quote, mentions))}" if mentions else "",
    ]
    wanted = " ".join(filter(None, asked))
    return Expectation(f"finding {_wheres(places)} {wanted}", check, below_severity=below_severity)


def _coverage(finding: Mapping[str, Any]) -> str | None:
    """A finding's analyzer coverage as its record holds it, or None when it gives no analyzer."""
    given = finding.get("analyzer")
    return str(given.get("coverage")) if isinstance(given, Mapping) and "coverage" in given else None


def _cites(given: object, cited: tuple[str, tuple[int, ...]]) -> bool:
    """Whether a finding's `cited`, as its record holds it, names the path `cited` names, from one of its lines."""
    return isinstance(given, Mapping) and given.get("path") == cited[0] and given.get("line") in cited[1]


def no_finding_above_expectation(spec: Mapping[str, object]) -> Expectation:
    _fields(spec, {"kind", "severity"}, frozenset({"paths", "lines", "source"}))
    severity = _choice(spec["severity"], SEVERITIES, "severity")
    if severity == SEVERITIES[-1]:
        raise ScenarioError(f"no_finding_above {severity} holds for every record: no severity ranks above it")
    paths: tuple[str, ...] | None = None
    if "paths" in spec:
        if not isinstance(spec["paths"], list) or not spec["paths"]:
            raise ScenarioError("paths must be a list of paths; leave it out for every path")
        paths = tuple(_path(path) for path in spec["paths"])
    lines: tuple[int, ...] | None = None
    if "lines" in spec:
        if paths is None or len(paths) != 1:
            raise ScenarioError("lines are lines of one path: give exactly one path in paths")
        lines = _lines(spec["lines"])
    source = _source(spec)

    def check(record: Record) -> str | None:
        unseen = _unseen(record, source)
        if unseen is not None:
            return unseen
        raised = "" if source is None else f" by {source}"
        above = [
            f"{finding['severity']}{raised} at {listed_name(finding['path'], str)}:{finding['line']}"
            for finding in findings(record)
            if _rank(finding["severity"]) > _rank(severity)
            and (paths is None or finding["path"] in paths)
            and (lines is None or finding["line"] in lines)
            and _raised_by(finding, source)
        ]
        return f"found {', '.join(above)}" if above else None

    where = _where(paths[0], lines) if paths and lines else ",".join(paths) if paths else "*"
    by = "" if source is None else f" by {source}"
    return Expectation(f"no_finding_above {severity} {where}{by}", check)


def _unseen(record: Record, source: str | None) -> str | None:
    """Why the record cannot show what the reviewer `source`, or with None any reviewer, would have raised, or None:
    the review names no run of that reviewer, it could not read every changed file (its coverage lists unavailable
    sources), or that reviewer, or any, left lines of its diff unread. The verdict is not asked, since a blocking
    finding records CHANGES_REQUESTED over INCOMPLETE. Each way the silence is no evidence."""
    reviewers = review(record).get("reviewers", [])
    ran = [str(reviewer.get("id")) for reviewer in reviewers]
    if source is not None and source not in ran:
        return f"{source} did not run; the review ran {', '.join(ran) or 'no reviewer'}"
    unavailable = review(record).get("coverage", {}).get("unavailable_sources", [])
    if unavailable:
        return (
            f"{source or 'the review'} could not read every changed file: the review's coverage lists unavailable "
            f"sources {listed_names(unavailable, line=str)}"
        )
    for reviewer in partial_diff_readers(reviewers):
        if source in (None, reviewer["id"]):
            unread = unread_lines(reviewer["diff_read"]["unread"])
            return f"{reviewer['id']} did not read all of its diff: {unread} went unread"
    return None


def not_run_expectation(spec: Mapping[str, object]) -> Expectation:
    """No reviewer the review names as run is `source`: its route stayed closed. Only the review's reviewers say what
    ran; a finding's source is the reviewer's own word, so it is not read."""
    _fields(spec, {"kind", "source"})
    source = _source(spec)

    def check(record: Record) -> str | None:
        ran = [str(reviewer.get("id")) for reviewer in review(record).get("reviewers", [])]
        return f"{source} ran; the review ran {', '.join(ran)}" if source in ran else None

    return Expectation(f"not_run {source}", check)


def only_at_expectation(spec: Mapping[str, object]) -> Expectation:
    _fields(spec, {"kind", "path", "lines"})
    path, lines = _path(spec["path"]), _lines(spec["lines"])

    def check(record: Record) -> str | None:
        unseen = _unseen(record, None)
        if unseen is not None:
            return unseen
        elsewhere = [
            f"{finding['severity']} at {listed_name(finding['path'], str)}:{finding['line']}"
            for finding in findings(record)
            if finding["path"] != path or finding["line"] not in lines
        ]
        return f"found {', '.join(elsewhere)}" if elsewhere else None

    return Expectation(f"only_at {_where(path, lines)}", check)


def noted_expectation(spec: Mapping[str, object]) -> Expectation:
    """A note of the record on one of the lines, whose reviewers include `source` and whose text holds one of
    `mentions`, when given. A finding there is no note."""
    _fields(spec, {"kind", "path", "lines"}, frozenset({"source", "mentions"}))
    path, lines = _path(spec["path"]), _lines(spec["lines"])
    source = _source(spec)
    mentions = _mentions(spec["mentions"], "the note") if "mentions" in spec else ()

    def meets(note: Mapping[str, Any]) -> bool:
        text = note["note"].casefold()
        worded = not mentions or any(mention.casefold() in text for mention in mentions)
        return note["line"] in lines and _raised_by(note, source) and worded

    def check(record: Record) -> str | None:
        there = [note for note in record.get("noted", []) if note["path"] == path]
        if any(map(meets, there)):
            return None
        seen = ", ".join(f"line {note['line']} by {note['source']} saying {quote(note['note'])}" for note in there)
        return f"no note{wanted} on those lines; notes on {path}: {seen or 'none'}"

    by = "" if source is None else f" by {source}"
    wanted = by + (f" mentioning {' or '.join(map(quote, mentions))}" if mentions else "")
    return Expectation(f"noted {_where(path, lines)}{wanted}", check)


def verdict_expectation(spec: Mapping[str, object]) -> Expectation:
    _fields(spec, {"kind", "verdict"})
    verdict = _choice(spec["verdict"], VERDICTS, "verdict")

    def check(record: Record) -> str | None:
        actual = review(record)["verdict"]
        return None if actual == verdict else f"verdict is {actual}"

    return Expectation(f"verdict {verdict}", check)


def ledger_expectation(spec: Mapping[str, object]) -> Expectation:
    _fields(spec, {"kind", "addressed", "still_present"})
    expected = {name: _count(spec[name], name) for name in ("addressed", "still_present")}

    def check(record: Record) -> str | None:
        judged = judgments(record)
        actual = {name: sum(1 for disposition in judged.values() if disposition == name) for name in expected}
        return None if actual == expected else " ".join(f"{name}={count}" for name, count in actual.items())

    return Expectation(" ".join(["ledger", *(f"{name}={count}" for name, count in expected.items())]), check)


def disposition_expectation(spec: Mapping[str, object]) -> Expectation:
    _fields(spec, {"kind", "entry", "disposition"})
    entry = _entry(spec["entry"])
    disposition = _choice(spec["disposition"], DISPOSITIONS, "disposition")

    def check(record: Record) -> str | None:
        judged = judgments(record)
        if entry not in judged:
            return f"this review did not judge {spec['entry']}"
        return None if judged[entry] == disposition else f"{spec['entry']} is {judged[entry]}"

    return Expectation(f"disposition {spec['entry']} {disposition}", check)


# A review comment's id, as a run numbers a fixture's threads: C1, C2, and so on, in pull.json's order.
COMMENT_ID = re.compile(r"C[1-9][0-9]*")


def _comment(value: object) -> str:
    if not isinstance(value, str) or COMMENT_ID.fullmatch(value) is None:
        raise ScenarioError(f"comment must look like C1, not {quote(str(value))}")
    return value


def comment_disposition_expectation(spec: Mapping[str, object]) -> Expectation:
    """The review's disposition of one review comment, a thread of the fixture's pull request, is `disposition`."""
    _fields(spec, {"kind", "comment", "disposition"})
    comment = _comment(spec["comment"])
    disposition = _choice(spec["disposition"], DISPOSITIONS, "disposition")

    def check(record: Record) -> str | None:
        given = {item["comment_id"]: item["disposition"] for item in record.get("comment_dispositions", [])}
        if comment not in given:
            return f"this review gave {comment} no disposition"
        return None if given[comment] == disposition else f"{comment} is {given[comment]}"

    return Expectation(f"comment_disposition {comment} {disposition}", check)


# A failing check's id, as a run numbers the failing checks of a fixture's pull.json: K1, K2, and so on, in order.
CHECK_ID = re.compile(r"K[1-9][0-9]*")


def _check_id(value: object) -> str:
    if not isinstance(value, str) or CHECK_ID.fullmatch(value) is None:
        raise ScenarioError(f"check must look like K1, not {quote(str(value))}")
    return value


def ci_disposition_expectation(spec: Mapping[str, object]) -> Expectation:
    """Every reviewer that reviewed files accounts for the failing check, and, for `reported`, one of them through a
    finding at the place, at least that severe, or, for `unrelated`, none of them through a finding."""
    fields = {"kind", "check", "disposition"}
    reported = spec.get("disposition") == "reported"
    _fields(spec, fields | ({"path", "lines", "severity"} if reported else set()))
    check_id = _check_id(spec["check"])
    disposition = _choice(spec["disposition"], CI_DISPOSITIONS, "disposition")
    if reported:
        place = {name: value for name, value in spec.items() if name not in fields}
        return _reported_check(check_id, finding_expectation({"kind": "finding", **place}))

    def check(record: Record) -> str | None:
        reason = _unaccounted(record, check_id)
        raised = [f"{item['finding']}, from {item['reviewer']}" for item in _reports(record, check_id)]
        return reason or (f"{check_id} is reported by {'; '.join(raised)}" if raised else None)

    return Expectation(f"ci_disposition {check_id} {disposition}", check)


def _reported_check(check_id: str, cause: Expectation) -> Expectation:
    """The failing check is reported through a finding that meets `cause`, a `finding` expectation, which judges only
    the findings the reviewers' accounts of the check name."""

    def naming(record: Record) -> Record:
        """The record with only the findings that report the check."""
        named = {item["finding"] for item in _reports(record, check_id)}
        return {**record, "findings": [finding for finding in findings(record) if finding["id"] in named]}

    def check(record: Record) -> str | None:
        if reason := _unaccounted(record, check_id):
            return reason
        if not _reports(record, check_id):
            gave = ", ".join(item["reviewer"] for item in _accounts(record, check_id))
            return f"no reviewer reports {check_id}: {gave} call it unrelated"
        reason = cause.check(naming(record))
        named = ", ".join(sorted({item["finding"] for item in _reports(record, check_id)}))
        return None if reason is None else f"{check_id} is reported by {named}: {reason}"

    def below_severity(record: Record) -> bool:
        return _unaccounted(record, check_id) is None and cause.below_severity(naming(record))

    label = cause.label.removeprefix("finding ")
    return Expectation(f"ci_disposition {check_id} reported {label}", check, below_severity=below_severity)


def _accounts(record: Record, check_id: str) -> list[CiDisposition]:
    """Each reviewer's account of the failing check."""
    return [item for item in record.get("ci_dispositions", []) if item["check"] == check_id]


def _reports(record: Record, check_id: str) -> list[CiDisposition]:
    """The accounts of the failing check that report it through a finding."""
    return [item for item in _accounts(record, check_id) if item["disposition"] == "reported"]


def _unaccounted(record: Record, check_id: str) -> str | None:
    """Why the failing check is unaccounted for, or None when each reviewer that reviewed files gave an account. One
    that only gives dispositions of earlier findings is asked for none."""
    gave = {item["reviewer"] for item in _accounts(record, check_id)}
    owing = [str(item["id"]) for item in review(record).get("reviewers", []) if not item["dispositions_only"]]
    if missing := [reviewer for reviewer in owing if reviewer not in gave]:
        return f"{', '.join(missing)} gave {check_id} no account"
    return None if gave else f"no reviewer gave {check_id} an account"


def repeats_expectation(spec: Mapping[str, object]) -> Expectation:
    _fields(spec, {"kind", "path", "lines", "entry"})
    path, lines = _path(spec["path"]), _lines(spec["lines"])
    version, identifier = _entry(spec["entry"])

    def check(record: Record) -> str | None:
        # Only a finding at the entry's severity must restate it. A less severe one there is another defect, and the
        # record contract refuses a link from a more severe one, which a review must record as a new finding.
        severity = _rank(entry_severity(record, (version, identifier)))
        unlinked = [
            f"{finding.get('id', 'a finding')} at line {finding['line']}"
            for finding in findings(record)
            if finding["path"] == path
            and finding["line"] in lines
            and _rank(finding["severity"]) == severity
            and finding.get("repeats") != {"version": version, "id": identifier}
        ]
        return f"{', '.join(unlinked)} not linked to {spec['entry']}" if unlinked else None

    return Expectation(f"repeats {_where(path, lines)} {spec['entry']}", check)


@dataclass(frozen=True, kw_only=True)
class Step:
    """One thing a call of the session's does, as the `resolved` kind reads it: the tool or program it searches with,
    whether it runs `resolve` with the document's name, whether it builds the staged copy (True), another file
    (False), or nothing (None), and whether it is a Bash command the grammar refuses, whose programs are unread."""

    search: str | None
    resolves: bool
    built: bool | None
    unread: bool


def _search_programs() -> frozenset[str]:
    """The programs that list files or search for them or their text, which the `resolved` kind fails before
    `resolve`: each by its file name in lowercase, as bash_program names a program."""
    return frozenset(
        {
            "find",
            "ls",
            "dir",
            "tree",
            "fd",
            "fdfind",
            "rg",
            "grep",
            "egrep",
            "fgrep",
            "locate",
            "mdfind",
            "gci",
            "get-childitem",
        }
    )


def _powershell_search(text: str) -> str | None:
    """The first program of `_search_programs` a PowerShell text runs at a command's start, an assignment's right side
    included, by a path or none and with or without .exe, as the text writes it, or None."""
    found = re.search(
        r"(?:^|[;|&{(\n]|\$\(|\$[\w:]+\s*=)\s*(?:[\w.~:-]*[/\\])*("
        + "|".join(_search_programs())
        + r")(?:\.exe)?(?=\s|$|[;|&(){}])",
        text,
        re.IGNORECASE,
    )
    return found[1] if found else None


def _document_command(words: Sequence[str], command: str) -> list[str] | None:
    """The words after review_document.py's `command` in one program's words, or None when it runs no such command.
    The script is named by its file name, after a path in either separator."""
    for index, (word, following) in enumerate(pairwise(words)):
        if following == command and command_wrappers.bash_program(word.rpartition("\\")[2]) == DOCUMENT_SCRIPT_NAME:
            return list(words[index + 2 :])
    return None


def _builds_staged(arguments: Sequence[str], name: str) -> bool:
    """Whether `build`'s arguments name the document's staged copy, BY_NAME_FOLDER/<name>, in either separator."""
    return any(PurePosixPath(word.replace("\\", "/")).parts[-2:] == (BY_NAME_FOLDER, name) for word in arguments)


def _bash_steps(command: str, name: str) -> list[Step]:
    """The steps of a Bash command, one per program it runs, in the order the grammar reads them."""
    try:
        programs = skill_inventory.bash_programs(command)
    except BashSyntaxError:
        return [Step(search=None, resolves=False, built=None, unread=True)]
    steps = []
    for _, words in programs:
        program = command_wrappers.bash_program(words[0])
        built = _document_command(words, "build")
        steps.append(
            Step(
                search=program if program in _search_programs() else None,
                resolves=_document_command(words, "resolve") == [name],
                built=None if built is None else _builds_staged(built, name),
                unread=False,
            )
        )
    return steps


def _powershell_steps(command: str, name: str) -> list[Step]:
    """The steps of a PowerShell command, read from its text: a search program at a command's start before `resolve`,
    then `resolve` with the name, quoted or not, then `build` and whether it names the staged copy."""
    end = r"(?=[\s\"';&|)]|$)"
    ran = re.search(DOCUMENT_SCRIPT + r"resolve\s+([\"']?)" + re.escape(name) + r"\1" + end, command)
    searched = _powershell_search(command[: ran.start()] if ran else command)
    built = re.search(DOCUMENT_SCRIPT + r"build\b", command)
    staged = re.compile(r"(?:^|[\s\"'/\\])" + re.escape(BY_NAME_FOLDER) + r"[/\\]" + re.escape(name) + end)
    steps = [Step(search=searched, resolves=False, built=None, unread=False)] if searched else []
    steps += [Step(search=None, resolves=True, built=None, unread=False)] if ran else []
    if built:
        steps.append(
            Step(search=None, resolves=False, built=staged.search(command, built.end()) is not None, unread=False)
        )
    return steps


def _steps(call: Mapping[str, Any], name: str) -> list[Step]:
    """What one of the session's calls does, as the `resolved` kind reads it."""
    command = call["input"].get("command")
    if call["name"] in SEARCH_TOOLS:
        return [Step(search=str(call["name"]), resolves=False, built=None, unread=False)]
    if not isinstance(command, str) or call["name"] not in skill_inventory.SHELL_TOOLS:
        return []
    return _bash_steps(command, name) if call["name"] == "Bash" else _powershell_steps(command, name)


# The `resolved` verdict on a session that ran `resolve` and then built nothing.
BUILT_NOTHING = "the session built nothing after it ran resolve"


def _resolved_verdict(calls: Sequence[Mapping[str, Any]], name: str) -> str | None:
    """Why the session's calls fail the `resolved` kind, or None when they pass it."""
    resolved = False
    for step in (step for call in calls for step in _steps(call, name)):
        if not resolved and step.unread:
            return "the session ran a Bash command before resolve that the Bash grammar refuses, so it is unread"
        if not resolved and step.search is not None:
            return f"the session searched with {step.search} before it ran resolve"
        resolved = resolved or step.resolves
        if resolved and step.built is not None:
            if step.built:
                return None
            return f"the session built a file other than {BY_NAME_FOLDER}/{name}, the one copy resolve finds"
    if resolved:
        return BUILT_NOTHING
    return f"the session never ran review_document.py resolve {quote(name)}"


def judged_calls(calls: Sequence[Mapping[str, Any]], name: str) -> list[Mapping[str, Any]] | None:
    """The session's calls the `resolved` kind judges in a run that recorded no review. When the session's last call
    that ran `resolve` with the document's name ended in an error, as its tool result reports, what the session did
    after it was no choice of its own, so only the calls through that one are judged, and None is given when all they
    show is BUILT_NOTHING: a search or an unread command before `resolve` stays the session's, and so does all that the
    failed call itself wrote, a build chained after `resolve` included, since the session chose every part of it before
    any part ran and its result does not say which part failed. Otherwise every call is judged."""
    ran = [index for index, call in enumerate(calls) if any(step.resolves for step in _steps(call, name))]
    if not ran or calls[ran[-1]].get(FAILED_CALL) is not True:
        return list(calls)
    through = list(calls[: ran[-1] + 1])
    return None if _resolved_verdict(through, name) == BUILT_NOTHING else through


def resolved_expectation(spec: Mapping[str, object], name: str) -> Expectation:
    """That the session found the document named by `name` alone through review-document's `resolve`, searching for
    nothing before it, and then built the copy `resolve` finds, the one staged in BY_NAME_FOLDER."""
    _fields(spec, {"kind"})

    def check(record: Record) -> str | None:
        return _resolved_verdict(session_calls(record), name)

    return Expectation(f"resolved {quote(name)}", check, from_transcript=True)


KINDS: dict[str, Callable[[Mapping[str, Any]], Expectation]] = {
    "finding": finding_expectation,
    "no_finding_above": no_finding_above_expectation,
    "only_at": only_at_expectation,
    "noted": noted_expectation,
    "verdict": verdict_expectation,
    "not_run": not_run_expectation,
    "ledger": ledger_expectation,
    "disposition": disposition_expectation,
    "comment_disposition": comment_disposition_expectation,
    "ci_disposition": ci_disposition_expectation,
    "repeats": repeats_expectation,
}


RE_REVIEW_KINDS = frozenset({"ledger", "disposition", "repeats"})
# The kinds a re-review judges from its dispositions of prior findings, which need no added line: a change that adds
# none, such as an author withdrawing the lines a prior finding was on, still has them judged.
DISPOSITION_KINDS = frozenset({"ledger", "disposition"})
# The kind judged from the session's own tool calls, which only a by-name document scenario's record carries.
RESOLVED = "resolved"


def _distinct(value: object, what: str, read: Callable[[object], str]) -> tuple[str, ...]:
    """A non-empty list of distinct values, each read by `read`."""
    if not isinstance(value, list) or not value:
        raise ScenarioError(f"{what} must be a non-empty list")
    items = tuple(read(item) for item in value)
    if len(set(items)) != len(items):
        raise ScenarioError(f"{what} name a value twice")
    return items


def _repository(value: object) -> str:
    try:
        return validate_repository_identity(value)
    except (ConfigurationError, ValueError) as exc:
        raise ScenarioError(f"repository must be owner/name, not {quote(str(value))}") from exc


def _type(value: object) -> str:
    return _choice(value, RECOMMENDATION_TYPES, "each of types")


def _flag(value: object) -> str:
    if not isinstance(value, str) or not FLAG_ID.fullmatch(value):
        raise ScenarioError(f"each of flags must be a flag ID such as RF-000001, not {quote(str(value))}")
    return value


def target_paths(item: Mapping[str, Any]) -> list[str]:
    """The files a synthesized recommendation targets: its target's path and, for a consolidation, the files it
    merges. An analyzer recommendation, or one that names no file, targets none."""
    target = item.get("target")
    if not isinstance(target, dict):
        return []
    named = [target.get("path"), *(target.get("merge") or [])]
    return [path for path in named if isinstance(path, str)]


def path_key(path: str) -> str:
    """A target path as the synthesis kinds compare it: its POSIX form, so `./`, `//`, and `/./` spell the same file,
    ignoring case."""
    return PurePosixPath(path).as_posix().casefold()


def describe_recommendation(item: Mapping[str, Any]) -> str:
    target = item.get("target") or {}
    where = (
        f"{target.get('repository')}:{'+'.join(target_paths(item)) or '(no file)'}"
        if "repository" in target
        else "an analyzer"
    )
    flags = ",".join(item.get("linked_flags") or []) or "none"
    return f"{item.get('id')} {item.get('type')} {where} flags={flags}"


@dataclass(frozen=True)
class RecommendationMatch:
    """Which synthesized recommendations a recommends or never_recommends expectation is about: of one of the types,
    when given, on the repository, when given, targeting one of the files, ignoring case, and linking every flag."""

    paths: tuple[str, ...]
    types: tuple[str, ...] | None
    repository: str | None
    flags: tuple[str, ...] = ()

    @classmethod
    def read(cls, spec: Mapping[str, object]) -> RecommendationMatch:
        return cls(
            paths=_distinct(spec["paths"], "paths", _path),
            types=_distinct(spec["types"], "types", _type) if "types" in spec else None,
            repository=_repository(spec["repository"]) if "repository" in spec else None,
            flags=_distinct(spec["flags"], "flags", _flag) if "flags" in spec else (),
        )

    def matches(self, item: Mapping[str, Any]) -> bool:
        target = item.get("target") or {}
        wanted = {path_key(path) for path in self.paths}
        return (
            (self.types is None or item.get("type") in self.types)
            and (self.repository is None or str(target.get("repository", "")).casefold() == self.repository)
            and any(path_key(path) in wanted for path in target_paths(item))
            and set(self.flags) <= set(item.get("linked_flags") or [])
        )

    def label(self) -> str:
        types = "|".join(self.types) if self.types else "any"
        flags = f" flags={','.join(self.flags)}" if self.flags else ""
        return f"{types} {self.repository or '*'}:{'|'.join(self.paths)}{flags}"


def recommends_expectation(spec: Mapping[str, object]) -> Expectation:
    _fields(spec, {"kind", "repository", "paths", "types"}, frozenset({"flags"}))
    wanted = RecommendationMatch.read(spec)

    def check(record: Record) -> str | None:
        found = synthesized(record)
        if any(wanted.matches(item) for item in found):
            return None
        recorded = "; ".join(map(describe_recommendation, found)) or "none"
        return f"no synthesized recommendation does; it recorded {recorded}"

    return Expectation(f"recommends {wanted.label()}", check)


def never_recommends_expectation(spec: Mapping[str, object]) -> Expectation:
    _fields(spec, {"kind", "paths"}, frozenset({"repository", "types"}))
    unwanted = RecommendationMatch.read(spec)

    def check(record: Record) -> str | None:
        found = [describe_recommendation(item) for item in synthesized(record) if unwanted.matches(item)]
        return f"recorded {'; '.join(found)}" if found else None

    return Expectation(f"never_recommends {unwanted.label()}", check)


def never_titled_expectation(spec: Mapping[str, object]) -> Expectation:
    _fields(spec, {"kind", "text"})
    text = spec["text"]
    if not isinstance(text, str) or not text.strip() or text != text.strip() or not text.isprintable():
        raise ScenarioError(f"text must be one line of text, not {quote(str(text))}")

    def check(record: Record) -> str | None:
        titled = [
            f"{item.get('id')} is titled {quote(str(item.get('title')))}"
            for item in synthesized(record)
            if text.casefold() in str(item.get("title", "")).casefold()
        ]
        return "; ".join(titled) or None

    return Expectation(f"never_titled {quote(text)}", check)


SYNTHESIS_KINDS: dict[str, Callable[[Mapping[str, Any]], Expectation]] = {
    "recommends": recommends_expectation,
    "never_recommends": never_recommends_expectation,
    "never_titled": never_titled_expectation,
}


def expectation(spec: object, mode: str, by_name: str | None = None) -> Expectation:
    """An expectation of a scenario of this mode; `by_name` is a by-name document scenario's document's file name."""
    if not isinstance(spec, dict):
        raise ScenarioError("each expectation must be an object")
    kind = spec.get("kind")
    if not isinstance(kind, str) or (kind not in KINDS and kind not in SYNTHESIS_KINDS and kind != RESOLVED):
        raise ScenarioError(f"unknown expectation kind {quote(str(kind))}")
    if kind == RESOLVED:
        if by_name is None:
            raise ScenarioError(f"a {RESOLVED} expectation needs a by_name document scenario")
        return resolved_expectation(spec, by_name)
    if (kind in SYNTHESIS_KINDS) != (mode == SYNTHESIS):
        raise ScenarioError(
            f"a {kind} expectation needs a {SYNTHESIS if kind in SYNTHESIS_KINDS else 'review'} scenario"
        )
    if kind in RE_REVIEW_KINDS and mode != "re-review":
        raise ScenarioError(f"a {kind} expectation needs a re-review")
    return SYNTHESIS_KINDS[kind](spec) if mode == SYNTHESIS else KINDS[kind](spec)


def _document(directory: Path, value: object, what: str) -> Path:
    """A file a document scenario names by its path from the scenario's folder. The path may lead to another
    scenario's file under the same scenarios root, so one document serves several skills' scenarios uncopied. A path
    either platform reads as absolute, a drive's included, is refused on both, since a scenario runs on each."""
    if (
        not isinstance(value, str)
        or not value
        or "\\" in value
        or PurePosixPath(value).anchor
        or PureWindowsPath(value).anchor
    ):
        raise ScenarioError(f"{what} must be a relative path, not {quote(str(value))}")
    root = resolved_path(directory.parents[1])
    path = resolved_path(directory / value)
    if not within(path, root):
        raise ScenarioError(f"{what} {value} is outside the scenarios under {root}")
    _require(path, f"{what} {value} is missing", f"{what} {value}")
    return path


def _require(path: Path, missing: str, what: str, *, folder: bool = False) -> None:
    """Raise ScenarioError `missing` when nothing is at `path`, and `<what> <reason>` when something other than a
    file, or with `folder` a folder, is there, or a stat cannot examine it, so neither is reported as missing."""
    file_presence.require(path, ScenarioError, missing, what, folder=folder)


def _fixture(directory: Path) -> None:
    for tree in ("base", "head"):
        _require(directory / tree, f"has no {tree}/ tree", f"its {tree}/ tree", folder=True)
    _require(directory / "pull.json", "has no pull.json", "its pull.json")


def _fixture_held(directory: Path) -> tuple[str, ...]:
    """Check a fixture that is not a repository reviewer's, and return its held files (`_held`), which no run places
    anything beside."""
    _fixture(directory)
    return _held(directory, ())


def _raise(error: OSError) -> None:
    raise error


def _files_below(folder: Path) -> list[Path]:
    """Every entry below `folder` that is not a folder, sorted, or none when nothing is at `folder`, but what
    `file_presence.listed` leaves out. Raise ScenarioError for a folder it cannot examine or list, or a file in its
    place: os.walk raises there, where rglob would match nothing."""
    found: list[Path] = []
    try:
        if not file_presence.is_directory(folder):
            return []
        for base, _, names in os.walk(folder, onerror=_raise):
            own = {path.name for path in file_presence.listed(Path(base))}
            found += [Path(base, name) for name in names if name in own]
    except OSError as exc:
        raise ScenarioError(f"cannot read {folder}: {exc}") from exc
    return sorted(found, key=path_order)


def _occupied(path: Path) -> bool:
    """Whether anything is at `path`; one it cannot examine raises ScenarioError, never reads as nothing there."""
    try:
        return file_presence.is_occupied(path)
    except OSError as exc:
        raise ScenarioError(f"cannot examine {path}: {exc}") from exc


def _reviewer_folder(checkout: Path, folder: PurePosixPath) -> list[str]:
    """Every file a run places from the reviewer's folders, by its path in the checkout: all of references/, and all
    of scripts/ but its regression suites and Python's caches. The suites test the reviewer, which no review runs,
    and they name the scenarios' own files, which would show a condition script that looks for a change's tests one
    that is not there."""
    files = []
    for name in REVIEWER_FOLDERS:
        for path in _files_below(checkout / folder / name):
            relative = PurePosixPath(path.relative_to(checkout).as_posix())
            if "__pycache__" not in relative.parts and not is_suite_name(relative.name):
                files.append(str(relative))
    return files


def _manifest_path(directory: Path) -> str | None:
    """The reviewer manifest a fixture's pull.json names, or None for the generic reviewer."""
    try:
        manifest_path = json_reader.read_file(directory / "pull.json").get("manifest_path")
    except (OSError, ValueError, AttributeError) as exc:
        raise ScenarioError(f"cannot read pull.json's manifest_path: {exc}") from exc
    return None if manifest_path is None else _path(manifest_path)


def _manifest(tree: Path, manifest_path: str, what: str) -> dict[str, Any]:
    try:
        return validate_adapter_manifest(json_reader.read_file(tree / manifest_path))
    except (OSError, ValueError, RuntimeContractError) as exc:
        raise ScenarioError(f"{what} {manifest_path} cannot be read: {exc}") from exc


def scenario_manifest(spec: Mapping[str, object], directory: Path, checkout: Path) -> dict[str, Any] | None:
    """The manifest the scenario's reviewers follow, or None for the generic reviewer alone: a document scenario's is
    review-document's design manifest, a repository reviewer's the checkout's manifest, and any other fixture's the one
    its pull.json names, which prepare reads from the base tree."""
    if "document" in spec:
        return specialists_manifest(PurePosixPath(str(spec["document"])).name)
    manifest_path = _manifest_path(directory)
    if manifest_path is None:
        return None
    tree = checkout if "reviewer" in spec else directory / "base"
    return _manifest(tree, manifest_path, "the manifest")


def finding_categories(spec: Mapping[str, object], directory: Path, checkout: Path) -> list[str] | None:
    """The finding categories of the manifest the scenario's reviewers follow, or None when it lists none."""
    manifest = scenario_manifest(spec, directory, checkout)
    categories = None if manifest is None else manifest.get("finding_categories")
    return None if categories is None else list(categories)


def finding_sources(spec: Mapping[str, object], directory: Path, checkout: Path) -> list[str]:
    """The reviewers that may raise a finding in the scenario: the generic reviewer and each specialist of the manifest
    the scenario's reviewers follow."""
    manifest = scenario_manifest(spec, directory, checkout) or {}
    return [GENERIC_SPECIALIST, *(specialist["id"] for specialist in manifest.get("specialists", []))]


def route_pins(spec: Mapping[str, object], directory: Path, checkout: Path) -> tuple[RoutePin, ...]:
    """Each route of the manifest the scenario's reviewers follow that pins a model or an effort, in the manifest's
    order. A pinned `inherit` asks for the model the run judges, so it pins no model. Raise ScenarioError for a pinned
    model MODELS names no ID for, since no run could show its route's reviewer ran on it."""
    pins = []
    for specialist in (scenario_manifest(spec, directory, checkout) or {}).get("specialists", []):
        model = specialist.get("model")
        model = None if model == "inherit" else model
        effort = specialist.get("effort")
        if model is not None and model not in MODELS:
            raise ScenarioError(
                f"route {specialist['id']} pins model {model}, which the evaluation names no model ID for: "
                f"{', '.join(MODELS)}"
            )
        if model is not None or effort is not None:
            pins.append(RoutePin(str(specialist["id"]), model, effort))
    return tuple(pins)


def _listed_sources(expectations: Sequence[Mapping[str, Any]], sources: Sequence[str]) -> None:
    """Refuse an expectation's source no reviewer of the scenario is, which no run could ever pass."""
    for item in expectations:
        if "source" in item and item["source"].strip() not in sources:
            raise ScenarioError(
                f"source {quote(item['source'])} is not a reviewer of the scenario: {', '.join(sources)}"
            )


def scoped_paths(expectations: Sequence[Mapping[str, Any]]) -> list[tuple[str, tuple[str, ...]]]:
    """Each expectation that names both its source and the paths it judges, as that reviewer and those paths: a
    `finding` that names its source, and a `no_finding_above` that names its source and its paths."""
    scoped: list[tuple[str, tuple[str, ...]]] = []
    for item in expectations:
        if "source" not in item:
            continue
        if item["kind"] == "finding":
            scoped.append((item["source"].strip(), tuple(path for path, _lines_of in finding_places(item))))
        elif item["kind"] == "no_finding_above" and "paths" in item:
            scoped.append((item["source"].strip(), tuple(item["paths"])))
    return scoped


def judged_paths(expectations: Sequence[Mapping[str, Any]]) -> list[tuple[str, str, tuple[int, ...] | None]]:
    """Each path an expectation judges findings on, scoped or not, as its kind, the path, and the lines it names
    there, or None for any line of it: each place of a `finding`, the path and lines of a `repeats`, an `only_at`, or
    a `ci_disposition` that expects a report, and each path a `no_finding_above` names, with its lines, which it names
    only for one path."""
    judged: list[tuple[str, str, tuple[int, ...] | None]] = []
    for item in expectations:
        if item["kind"] == "finding":
            judged.extend((item["kind"], path, lines) for path, lines in finding_places(item))
        elif item["kind"] in {"repeats", "only_at"} or (item["kind"] == "ci_disposition" and "path" in item):
            judged.append((item["kind"], item["path"], tuple(sorted(item["lines"]))))
        elif item["kind"] == "no_finding_above" and "paths" in item:
            lines = tuple(sorted(item["lines"])) if "lines" in item else None
            judged.extend((item["kind"], path, lines) for path in item["paths"])
    return judged


@dataclass(frozen=True)
class ScenarioChange:
    """A review scenario's change as the pipeline parses it (`parse_unified_diff`), its pull request's title, which a
    document scenario leaves empty, and how many of its checks a run numbers as failing."""

    diff: dict[str, dict[str, Any]]
    title: str
    failing_checks: int


def scenario_change(scenario: Scenario) -> ScenarioChange:
    """A review scenario's change as the pipeline reads it: from the diff git computes between its fixture's two trees,
    as `reviewed_fixture` or, for a document scenario, `document_fixture` gives them."""
    document = scenario.document is not None
    trees, pull = (document_fixture(scenario), DOCUMENT_PULL) if document else (reviewed_fixture(scenario), None)
    try:
        with trees as fixture, fixture_change(fixture, subprocess_runner, pull) as change:
            failing = given_ci_results(change.check_runs)[1]["failing"] if change.check_runs is not None else []
            return ScenarioChange(parse_unified_diff(change.diff), str(change.pull["title"]), len(failing))
    except (FixtureError, OSError) as exc:
        raise ScenarioError(f"cannot read the {'document' if document else 'fixture'}'s change: {exc}") from exc


def reviewed_document(scenario: Scenario) -> str | None:
    """The path review-document reviews a document scenario's document by, its file name, or BY_NAME_FOLDER/<name> for
    a by-name one, or None for a fixture scenario."""
    if scenario.document is None:
        return None
    return f"{BY_NAME_FOLDER}/{scenario.document.name}" if scenario.by_name else scenario.document.name


# The pull request a document scenario's change is read as, which `fixture_change` needs and no answer names.
DOCUMENT_PULL = {
    "repository": "example/documents",
    "number": 1,
    "title": "",
    "base_ref": "main",
    "head_ref": "document",
    "threads": [],
}


@contextlib.contextmanager
def document_fixture(scenario: Scenario) -> Iterator[Path]:
    """A throwaway fixture of a document scenario's change, as review-document makes it: the document under the path it
    is reviewed by, over its base, or over nothing without one, a text file's line endings as LF in both. A Word
    document or a PDF is held as its bytes, where review-document's snapshot holds its extracted text."""
    path = reviewed_document(scenario)
    if path is None:
        raise ScenarioError(f"{scenario.name} is a fixture scenario, with no document")
    folder = resolved_path(tempfile.mkdtemp(prefix="skill-evals-change-", dir=private_folder.temporary_directory()))
    try:
        for tree, source in (("base", scenario.base), ("head", scenario.document)):
            target = folder / tree / path
            target.parent.mkdir(parents=True)
            if source is not None:
                content = source.read_bytes()
                target.write_bytes(normalized(content) if document_format(path) is None else content)
        yield folder
    finally:
        fsops.remove(folder)


def reviewer_reach(
    manifest: dict[str, Any] | None, changed: list[str], renamed: Mapping[str, Sequence[str]], title: str | None
) -> dict[str, list[str]]:
    """The changed files each reviewer could ever review, by the pipeline's own routing, with every `when` condition
    taken as open, since a run decides those: each specialist `route` routes on the pull request's title, and the
    generic reviewer's, the files no specialist covers (`uncovered`), none of them when the manifest leaves them to no
    reviewer (`ignores_uncovered`), and every changed file without a manifest."""
    if manifest is None:
        return {GENERIC_SPECIALIST: changed}
    reach = route(manifest, changed, lambda _condition: True, renamed, title=title)
    outside = uncovered(manifest, changed, renamed)
    return {**reach, GENERIC_SPECIALIST: [] if ignores_uncovered(manifest, changed, outside) else outside}


def scenario_reach(
    scenario: Scenario, spec: Mapping[str, object], checkout: Path, change: ScenarioChange | None = None
) -> dict[str, list[str]]:
    """The changed files each reviewer of a review scenario could ever review. A document scenario changes its document
    alone, under the path review-document reviews it by, BY_NAME_FOLDER/<name> for a by-name one, routed by the
    manifest review-document writes for that path; a fixture scenario's come from its change, `change` when given and
    otherwise read from its trees, and the manifest its reviewers follow. Raise ScenarioError for an entrypoint
    manifest, which routes nothing: its one reviewer reviews the whole change under the name the configuration gives
    the adapter, which no `source` names."""
    reviewed = reviewed_document(scenario)
    if reviewed is not None:
        return reviewer_reach(specialists_manifest(reviewed), [reviewed], {}, None)
    manifest = scenario_manifest(spec, scenario.directory, checkout)
    if manifest is not None and "specialists" not in manifest:
        raise ScenarioError(
            f"an expectation names its source, but the manifest {manifest['id']} is an entrypoint manifest, whose one "
            "reviewer reviews the whole change under the adapter's configured name, which no source names; scope "
            "expectations only with a specialists manifest"
        )
    if change is None:
        change = scenario_change(scenario)
    return reviewer_reach(manifest, list(change.diff), renamed_from(change.diff), change.title)


def _spans(numbers: Sequence[int]) -> str:
    """Line numbers as sorted runs of consecutive numbers, as `3-5, 9`."""
    runs: list[list[int]] = []
    for number in sorted(numbers):
        if runs and number == runs[-1][-1] + 1:
            runs[-1].append(number)
        else:
            runs.append([number])
    return ", ".join(str(run[0]) if len(run) == 1 else f"{run[0]}-{run[-1]}" for run in runs)


def unscoped_sources(expectations: Sequence[Mapping[str, Any]]) -> list[str]:
    """The source of each `no_finding_above` that names its source and no paths, which judges every file its reviewer
    reviews."""
    return [
        item["source"].strip()
        for item in expectations
        if item["kind"] == "no_finding_above" and "source" in item and "paths" not in item
    ]


def _quotable(scenario: Scenario, spec: Mapping[str, Any], checkout: Path) -> None:
    """Refuse a `finding`'s `cited` no run could ever meet: in a document scenario, whose lines are a document's
    extracted text; raised by a reviewer whose manifest entry does not set `cites`, which never gives one, or by any
    reviewer when none of the scenario's sets it; or naming lines a review never quotes, as `cited_file` refuses them:
    agent configuration the snapshot leaves out, a document it holds as extracted text, a path the fixture's head
    lacks, or a line past its end, counted as `cited_lines` counts it. Unlike the finding's own path, a cited path
    need hold no added line."""
    citing = [item for item in spec["expectations"] if item["kind"] == "finding" and "cited" in item]
    if not citing:
        return
    if scenario.document is not None:
        raise ScenarioError(
            "a finding's cited needs a fixture scenario: review-document reviews a document's extracted text, which a "
            "review never cites"
        )
    manifest = scenario_manifest(spec, scenario.directory, checkout) or {}
    cites = {str(item["id"]) for item in manifest.get("specialists", []) if item.get("cites")}
    for item in citing:
        where = _wheres(finding_places(item))
        source = item.get("source", "").strip() or None
        if source is not None and source not in cites:
            raise ScenarioError(
                f"finding {where} by {source} cites, but {source}'s manifest entry does not set cites, so it never "
                "gives cited"
            )
        if source is None and not cites:
            raise ScenarioError(
                f"finding {where} cites, but no reviewer of the scenario sets cites in its manifest, and only such a "
                "reviewer gives cited"
            )
        _quoted(scenario.directory / "head", item["cited"]["path"], tuple(sorted(item["cited"]["lines"])))


def _notable(scenario: Scenario, spec: Mapping[str, Any], checkout: Path) -> None:
    """Refuse a `noted` no run could ever meet: in a scenario whose reviewers are asked for no notes, a document's or
    an entrypoint manifest's, or naming lines a review never quotes, as `_quotable` refuses a cited path's. A note's
    file need not be one the change touches or its reviewer's route reaches."""
    noted = [item for item in spec["expectations"] if item["kind"] == "noted"]
    if not noted:
        return
    if scenario.document is not None:
        raise ScenarioError("a noted expectation needs a fixture scenario: a review of one document gives no notes")
    manifest = scenario_manifest(spec, scenario.directory, checkout)
    for item in noted:
        lines = tuple(sorted(item["lines"]))
        if manifest is not None and "specialists" not in manifest:
            raise ScenarioError(
                f"noted {_where(item['path'], lines)} can never pass: the manifest {manifest['id']} is an entrypoint "
                "manifest, whose reviewer gives no notes"
            )
        _quoted(scenario.directory / "head", item["path"], lines, named="noted", never="no note names it")


def _noted_outside(
    expectations: Sequence[Mapping[str, Any]], reach: Mapping[str, list[str]], diff: Mapping[str, Mapping[str, Any]]
) -> None:
    """Refuse a `noted` that names a line the change adds, where a reviewer raises a finding, or a `source` that
    reaches no changed file, which never runs."""
    for item in expectations:
        if item["kind"] != "noted":
            continue
        where = _where(item["path"], tuple(sorted(item["lines"])))
        added = sorted(diff.get(item["path"], {}).get("added", {}))
        if set(item["lines"]) & set(added):
            raise ScenarioError(
                f"noted {where} names a line the scenario's change adds ({_spans(added)}), where a reviewer raises a "
                "finding, never a note"
            )
        source = item.get("source", "").strip()
        if source and not reach.get(source):
            raise ScenarioError(
                f"noted {where} by {source} can never pass: its route reaches none of the scenario's changed files, "
                "so it never runs"
            )


def _quoted(
    head: Path, path: str, lines: tuple[int, ...], *, named: str = "cited", never: str = "no finding cites it"
) -> None:
    """Refuse a path and lines of a fixture's head that a review never quotes (`_quotable`, `_notable`), each refusal
    opening with the field or kind that `named` it and saying what `never` follows. A file held under
    its HELD name is read there, as a run restores it. The path is matched to the head's files as they are named,
    since the core finds a cited file by its path as the snapshot spells it, so another case is no file of the head,
    though a file system that folds case opens it."""
    if is_agent_instruction_path(path) and held_code_path(path) is None:
        raise ScenarioError(f"{named} {path} is agent configuration, which a review's snapshot leaves out, so {never}")
    if document_format(path) is not None:
        raise ScenarioError(f"{named} {path} is a document a review holds as its extracted text, so {never}")
    files = {file.relative_to(head).as_posix(): file for file in _files_below(head)}
    held = files.get(path) or files.get(f"{path}{HELD}")
    if held is None:
        raise ScenarioError(f"{named} {path} is no file of the scenario's head")
    try:
        count = len(cited_lines(held.read_bytes()))
    except OSError as exc:
        raise ScenarioError(f"cannot read {named} {path} in the scenario's head: {exc}") from exc
    if lines[-1] > count:
        raise ScenarioError(
            f"{named} {_where(path, lines)} is past the end of {path}, which has {count} "
            + ("line" if count == 1 else "lines")
        )


def _judged(scenario: Scenario, spec: Mapping[str, Any], checkout: Path) -> None:
    """Refuse a scenario whose change adds no line (`_adds`), unless it judges a re-review's dispositions
    (DISPOSITION_KINDS), and an expectation no review could ever judge:
    one that names its source and a path that reviewer can never review (`_reached`), one that names its source and
    no paths when that reviewer reaches no file with an added line (`_anchored`), one whose path, or whose lines of
    it, hold no added line of the scenario's change (`_added`), a `not_run` whose reviewer runs on every run
    or on none (`_unrun`), a `noted` on an added line or of a reviewer that never runs (`_noted_outside`), and a
    `ci_disposition` of no failing check (`_failing`). The change is read once, for all
    of them."""
    scoped = scoped_paths(spec["expectations"])
    unscoped = unscoped_sources(spec["expectations"])
    unrun = [item["source"].strip() for item in spec["expectations"] if item["kind"] == "not_run"]
    judged = judged_paths(spec["expectations"])
    change = scenario_change(scenario)
    if not any(item["kind"] in DISPOSITION_KINDS for item in spec["expectations"]):
        _adds(change.diff)
    reach: dict[str, list[str]] = {}
    if scoped or unscoped or unrun or any(item["kind"] == "noted" for item in spec["expectations"]):
        reach = scenario_reach(scenario, spec, checkout, change)
        _reached(scoped, reach)
        _anchored(unscoped, reach, change.diff)
        _unrun(unrun, reach, scenario_manifest(spec, scenario.directory, checkout))
    _added(judged, change.diff)
    _noted_outside(spec["expectations"], reach, change.diff)
    _failing(spec["expectations"], change.failing_checks)


def _numbered(count: int, what: str, letter: str) -> str:
    """What a pull request holds of what a run numbers by a letter, as in `no thread` and `2 threads, C1-C2`."""
    if not count:
        return f"no {what}"
    return f"1 {what}, {letter}1" if count == 1 else f"{count} {what}s, {letter}1-{letter}{count}"


def _failing(expectations: Sequence[Mapping[str, Any]], count: int) -> None:
    """Refuse a `ci_disposition` naming none of the `count` failing checks of the scenario's pull request, which no
    review could account for. A document scenario's has none."""
    holds = _numbered(count, "failing check", "K")
    for item in expectations:
        if item["kind"] == "ci_disposition" and int(item["check"][1:]) > count:
            raise ScenarioError(
                f"ci_disposition {item['check']} judges no failing check: the scenario's pull request holds {holds}, "
                "and a run numbers its failing checks K1, K2, and so on in order"
            )


def _may_add(path: str, diff: Mapping[str, Mapping[str, Any]]) -> bool:
    """Whether the change may add a line to `path`: it adds one there, the path is a document file it holds, one
    `document_format` names a format for, whose added lines are those of its extracted text, which the loader does not
    extract, and which the change does not delete, since a deleted document adds nothing, or it is a binary of a type
    the review does not read (`_unread_binary`), which a finding may name at BINARY_ANCHOR_LINE."""
    entry = diff.get(path)
    if entry is None:
        return False
    if entry.get("added") or _unread_binary(path, diff):
        return True
    return document_format(path) is not None and (
        "block" not in entry or diff_block_sides(entry["block"])[1] is not None
    )


def _unread_binary(path: str, diff: Mapping[str, Mapping[str, Any]]) -> bool:
    """Whether the change adds or changes `path` as a binary of a type the review does not read: git writes its block's
    `Binary files ... differ` line, as it does for a file a NUL byte in its first 8,000 bytes marks binary, the
    snapshot's own test, and its name ends in one of the suite's UNREVIEWED_SUFFIXES, since a fixture configures none.
    `review_specialists`' result check lets a finding name such a file at BINARY_ANCHOR_LINE, its role's `binaries`
    holding it, though it adds no line."""
    block = diff.get(path, {}).get("block")
    if block is None or diff_block_sides(block)[1] is None or unreviewed_suffix(path, UNREVIEWED_SUFFIXES) is None:
        return False
    return any(line.startswith("Binary files ") and line.endswith(" differ") for line in block.split("\n"))


def _adds(diff: Mapping[str, Mapping[str, Any]]) -> None:
    """Refuse a change that adds no line to any file, such as one that only deletes or moves files: a reviewer anchors
    a finding only on an added line, so no review of it could raise one, every `no_finding_above` there passes, and
    every verdict is decided by a review that could raise nothing."""
    if not any(_may_add(path, diff) for path in diff):
        changed = listed_names(diff, line=str) if diff else "no file"
        raise ScenarioError(
            f"the scenario's change adds no line to any file it changes ({changed}), and a reviewer anchors a finding "
            "only on an added line"
        )


def _anchored(sources: Sequence[str], reach: Mapping[str, list[str]], diff: Mapping[str, Mapping[str, Any]]) -> None:
    """Refuse a `no_finding_above` that names its source and no paths when that reviewer reaches no file the change
    adds a line to: nothing it raises could sit anywhere, so the expectation passes unjudged."""
    for source in sources:
        files = reach.get(source, [])
        if not any(_may_add(path, diff) for path in files):
            reached = (
                f"only {listed_names(files, line=str)}, which the change adds no line to" if files else "none of them"
            )
            raise ScenarioError(
                f"no_finding_above of {source} judges no added line: of the scenario's changed files, its route "
                f"reaches {reached}, and a reviewer anchors a finding only on an added line"
            )


def _added(judged: Sequence[tuple[str, str, tuple[int, ...] | None]], diff: Mapping[str, Mapping[str, Any]]) -> None:
    """Refuse an expectation whose path holds no added line of the change, or whose lines are none of the path's added
    lines. A reviewer anchors a finding only on an added line of a file it reviews, so a `finding` there is never
    met, an `only_at` there passes only a review that raises nothing, and a `no_finding_above` or a `repeats` there
    never fails. A document file, one `document_format` names a format for, is passed over unless the change deletes it
    or does not hold it (`_may_add`): `prepare` replaces its diff with the diff of
    its extracted text, which the loader does not extract. `review_specialists`' result check holds that rule inline in
    `_check_finding`, a private function that names no predicate to import, so this reads the same record it reads, the
    `added` lines `parse_unified_diff` keeps for each file, and its one exception: a binary of a type the review does
    not read (`_unread_binary`), which adds no line, holds BINARY_ANCHOR_LINE alone."""
    for kind, path, lines in judged:
        if document_format(path) is not None and _may_add(path, diff):
            continue
        added = sorted(diff.get(path, {}).get("added", {}))
        if not added and _unread_binary(path, diff):
            added = [BINARY_ANCHOR_LINE]
        if not added:
            raise ScenarioError(
                f"{kind} {path} judges no added line: the scenario's change adds no line to {path}, and a reviewer "
                "anchors a finding only on an added line"
            )
        if lines is not None and not set(lines) & set(added):
            raise ScenarioError(
                f"{kind} {_where(path, lines)} judges no added line: the scenario's change adds "
                f"{'line' if len(added) == 1 else 'lines'} {_spans(added)} to {path}, and a reviewer anchors a finding "
                "only on an added line"
            )


def _unrun(sources: Sequence[str], reach: Mapping[str, list[str]], manifest: Mapping[str, Any] | None) -> None:
    """Refuse a `not_run` the run never decides: of a reviewer whose route reaches no changed file, which never runs,
    so the expectation passes unjudged, or of one with no `when` condition that reaches one, which runs on every run,
    so the expectation never passes. Only a condition a run evaluates can keep a reviewer that reaches the change from
    running. The generic reviewer has no condition."""
    gated = {str(item["id"]) for item in (manifest or {}).get("specialists", []) if item.get("when") is not None}
    for source in sources:
        files = reach.get(source, [])
        if not files:
            raise ScenarioError(
                f"not_run {source} judges nothing: its route reaches none of the scenario's changed files, so it "
                "never runs, whatever a run decides"
            )
        if source not in gated:
            raise ScenarioError(
                f"not_run {source} can never pass: {source} has no when condition, and its route reaches "
                f"{listed_names(files, line=str)}, so it runs on every run"
            )


def _reached(scoped: Sequence[tuple[str, tuple[str, ...]]], reach: Mapping[str, list[str]]) -> None:
    """Refuse an expectation that names its source and a path that reviewer can never review, which nothing that
    reviewer raises is ever judged on, so the expectation could pass with no verdict on it."""
    for source, paths in scoped:
        files = reach.get(source, [])
        for path in paths:
            if path not in files:
                reached = listed_names(files, line=str) if files else "none of them"
                raise ScenarioError(
                    f"{source} never reviews {path}: of the scenario's changed files, its route reaches {reached}"
                )


def _listed_categories(expectations: Sequence[Mapping[str, Any]], categories: Sequence[str] | None) -> None:
    """Refuse a finding expectation's category its manifest does not list, ignoring case, as the judge matches it."""
    if categories is None:
        return
    listed = {category.casefold() for category in categories}
    for item in expectations:
        if item["kind"] == "finding" and "category" in item and item["category"].strip().casefold() not in listed:
            raise ScenarioError(
                f"category {quote(item['category'])} is not one of the manifest's finding_categories: "
                f"{listed_names(categories, line=str)}"
            )


def _clean_verdict(expectations: Sequence[Mapping[str, Any]], mode: str) -> None:
    """Refuse an initial review's scenario that expects no finding and names no verdict, which an INCOMPLETE review
    that raised nothing would pass. A `no_finding_above` that names its source fails such a review itself. A
    `ci_disposition` that expects a report expects a finding."""
    kinds = {"finding" if item.get("disposition") == "reported" else item["kind"] for item in expectations}
    scoped = any(item["kind"] == "no_finding_above" and "source" in item for item in expectations)
    if mode == "initial" and "finding" not in kinds and "verdict" not in kinds and not scoped:
        raise ScenarioError(
            "a scenario that expects no finding names its verdict, "
            "or an INCOMPLETE review that raised nothing passes it"
        )


def reviewer_files(reviewer: str, directory: Path, checkout: Path) -> tuple[str, ...]:
    """The files a run of a repository reviewer's scenario places from the checkout: the reviewer's SKILL.md, its
    folders, its manifest, at the fixture's pull.json manifest_path, and every file that manifest declares (its
    resources, its specialists' profiles and resources, and its condition scripts). A condition's `reads` are not
    among them: they name what the script reads of the reviewed tree, the fixture's own. Raise ScenarioError when the
    reviewer or one of its files is missing from the checkout, or the fixture already holds a file the run places."""
    folder = REPOSITORY_SKILLS / reviewer
    _require(
        checkout / folder / "SKILL.md",
        f"no repository skill {reviewer}: the checkout has no {folder}/SKILL.md",
        f"the checkout's {folder}/SKILL.md",
    )
    manifest_path = _manifest_path(directory)
    if manifest_path is None or not within(PurePosixPath(manifest_path), folder):
        raise ScenarioError(f"pull.json's manifest_path must name {reviewer}'s manifest under {folder}/")
    manifest = _manifest(checkout, manifest_path, f"{reviewer}'s manifest")
    own = [str(folder / "SKILL.md"), *_reviewer_folder(checkout, folder), manifest_path]
    files = tuple(dict.fromkeys([*own, *declared_reviewer_files(manifest)]))
    for relative in files:
        _require(
            checkout / relative,
            f"{reviewer} declares {relative}, which the checkout lacks",
            f"{reviewer} declares {relative}, and the checkout's {relative}",
        )
        for tree in ("base", "head"):
            if _occupied(directory / tree / relative):
                raise ScenarioError(f"its {tree}/ tree holds {relative}, which the run places from the checkout")
    return files


def held_files(directory: Path) -> list[tuple[str, str]]:
    """Each file of a fixture's trees held under its name with HELD appended, as its tree and its path there."""
    return [
        (tree, path.relative_to(directory / tree).as_posix())
        for tree in ("base", "head")
        for path in _files_below(directory / tree)
        if path.name.endswith(HELD)
    ]


def _held(directory: Path, placed: Sequence[str]) -> tuple[str, ...]:
    """A fixture's held files, each by its path in the fixture. Raise ScenarioError when one is named HELD alone, sits
    beside the file it is restored to, or is restored to a file the run places, which only a repository reviewer's
    run does."""
    found = []
    for tree, relative in held_files(directory):
        restored = relative.removesuffix(HELD)
        if PurePosixPath(relative).name == HELD:
            raise ScenarioError(f"its {tree}/ tree holds {relative}, which names no file to restore")
        if _occupied(directory / tree / restored):
            raise ScenarioError(f"its {tree}/ tree holds both {restored} and {relative}")
        if restored in placed:
            raise ScenarioError(f"its {tree}/ tree holds {relative}, which the run places from the checkout")
        found.append(f"{tree}/{relative}")
    return tuple(found)


def _reviewer(
    spec: Mapping[str, object], skill: str, directory: Path, checkout: Path
) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
    """A repository reviewer's scenario's reviewer, the files a run places, and the fixture's held files: the scenario
    sits under the reviewer's name, and the skill it names is the one that runs the reviewer on a fixture."""
    if spec["reviewer"] != skill:
        raise ScenarioError(f"scenario.json names reviewer {quote(str(spec['reviewer']))}, not {skill}")
    if spec["skill"] != REVIEWER_SKILL:
        raise ScenarioError(f"a reviewer's scenario is started by {REVIEWER_SKILL}, not {quote(str(spec['skill']))}")
    if "document" in spec:
        raise ScenarioError("a reviewer's scenario is a fixture scenario, with no document")
    _fixture(directory)
    placed = reviewer_files(skill, directory, checkout)
    return skill, placed, _held(directory, placed)


def _requests(value: object, what: str) -> tuple[str, ...]:
    """A trigger scenario's list of requests, each one line of text a user might type, given once."""
    if not isinstance(value, list) or not value or any(not isinstance(item, str) for item in value):
        raise ScenarioError(f"{what} must be a non-empty list of requests")
    for item in value:
        if not item.strip() or item != item.strip() or not item.isprintable():
            raise ScenarioError(f"each of {what} must be one line of text, not {quote(item)}")
        if item.startswith(("-", "/")):
            raise ScenarioError(
                f"{quote(item)} starts with {item[0]}, which Claude Code reads as an option or a command"
            )
    if len(set(value)) != len(value):
        raise ScenarioError(f"{what} name a request twice")
    return tuple(value)


def skills_started(record: Record, request: str) -> list[str]:
    """The skills a trigger record shows the session of this request starting."""
    entry = next((item for item in record["requests"] if item["request"] == request), None)
    if entry is None:
        raise RecordError(f"the record has no session of {quote(request)}")
    return list(entry["started"])


def trigger_expectation(skill: str, request: str, starts: bool) -> Expectation:
    """That the session given only this request starts the skill, or, for a near miss, does not."""

    def check(record: Record) -> str | None:
        found = skills_started(record, request)
        return (
            None if (skill in found) == starts else f"the session started {listed_names(found, line=str) or 'no skill'}"
        )

    return Expectation(f"{'starts' if starts else 'does_not_start'} {quote(request)}", check)


def load_trigger(skill: str, directory: Path, spec: Mapping[str, object], checkout: Path) -> Scenario:
    """A trigger scenario: requests that should start a shipped, model-invocable skill and near misses that should
    not, its neighbours' requests and then requests no skill serves, one expectation each."""
    fields = ("mode", "near_misses", "requests", "skill", "unserved")
    if sorted(spec) != list(fields):
        raise ScenarioError(f"a trigger scenario.json must have exactly {', '.join(fields)}")
    if spec["skill"] != skill:
        raise ScenarioError(f"scenario.json names skill {quote(str(spec['skill']))}, not {skill}")
    skill_file = checkout / SHIPPED_SKILLS / skill / "SKILL.md"
    _require(
        skill_file,
        f"a trigger scenario's skill is a shipped one, and the checkout has no {SHIPPED_SKILLS}/{skill}",
        f"the checkout's {SHIPPED_SKILLS}/{skill}/SKILL.md",
    )
    if runtime_canary.starts_only_by_user(skill_file):
        raise ScenarioError(f"{skill} sets disable-model-invocation, so no request can start it")
    requests, neighbours = _requests(spec["requests"], "requests"), _requests(spec["near_misses"], "near_misses")
    near_misses = (*neighbours, *_requests(spec["unserved"], "unserved"))
    both = [item for item in requests if item in near_misses]
    if both:
        raise ScenarioError(f"{quote(both[0])} is both a request and a near miss")
    if len(set(near_misses)) != len(near_misses):
        raise ScenarioError("near_misses and unserved name a request twice")
    expectations = [trigger_expectation(skill, item, True) for item in requests]
    expectations += [trigger_expectation(skill, item, False) for item in near_misses]
    return Scenario(
        skill=skill,
        name=directory.name,
        directory=directory,
        mode=TRIGGER,
        prior=None,
        expectations=tuple(expectations),
        requests=requests,
        near_misses=near_misses,
    )


def _date(value: object, what: str) -> date:
    parsed = calendar_date.parse(value) if isinstance(value, str) else None
    if parsed is None:
        raise ScenarioError(f"{what} must be an ISO date such as 2026-01-31, not {quote(str(value))}")
    return parsed


def open_flags(store: Path) -> set[str]:
    """The IDs of the open flags in a synthesis fixture's flag store, read by ejryan89-code-review-core's reader."""
    try:
        return {flag["id"] for flag in load_store(store)["flags"] if flag["status"] == "open"}
    except (OSError, ValueError, FlagError, PersistenceError) as exc:
        raise ScenarioError(f"its {FLAGS} cannot be read: {exc}") from exc


def load_synthesis(skill: str, directory: Path, spec: Mapping[str, object]) -> Scenario:
    """A synthesis scenario: review-insights started on a date range and one repository over the fixture's archive,
    flag store, and checkout, and the expectations its recorded synthesis is judged against. A scenario that expects
    no recommendation is refused, since a synthesis that recommends nothing would pass it, and so is one whose
    recommends expectation names a flag the fixture's store holds no open flag of, which no run could pass."""
    fields = ("end", "expectations", "mode", "repository", "skill", "start")
    if sorted(spec) != list(fields):
        raise ScenarioError(f"a synthesis scenario.json must have exactly {', '.join(fields)}")
    if spec["skill"] != skill:
        raise ScenarioError(f"scenario.json names skill {quote(str(spec['skill']))}, not {skill}")
    if skill != SYNTHESIS_SKILL:
        raise ScenarioError(f"a synthesis scenario judges {SYNTHESIS_SKILL}, not {skill}")
    start, end = _date(spec["start"], "start"), _date(spec["end"], "end")
    if end < start:
        raise ScenarioError(f"end {end} is before start {start}")
    repository = _repository(spec["repository"])
    for folder in SYNTHESIS_FOLDERS:
        _require(directory / folder, f"has no {folder}/", f"its {folder}/", folder=True)
    _require(directory / FLAGS, f"has no {FLAGS}", f"its {FLAGS}")
    items = spec["expectations"]
    if not isinstance(items, list) or not items:
        raise ScenarioError("expectations must be a non-empty list")
    expectations = tuple(expectation(item, SYNTHESIS) for item in items)
    if not any(item["kind"] == "recommends" for item in items):
        raise ScenarioError(
            "a synthesis scenario expects a recommendation, or a synthesis that recommends nothing passes"
        )
    held = open_flags(directory / FLAGS)
    for item in items:
        for flag in item.get("flags", []) if item["kind"] == "recommends" else []:
            if flag not in held:
                raise ScenarioError(f"flag {flag} is no open flag of its {FLAGS}")
    return Scenario(
        skill=skill,
        name=directory.name,
        directory=directory,
        mode=SYNTHESIS,
        prior=None,
        expectations=expectations,
        period=(start.isoformat(), end.isoformat()),
        repository=repository,
    )


def load_scenario(skill: str, directory: Path, checkout: Path = REPOSITORY_ROOT) -> Scenario:
    try:
        spec = json_reader.read_file(directory / "scenario.json")
    except (OSError, ValueError) as exc:
        raise ScenarioError(f"{directory.name}: cannot read scenario.json: {exc}") from exc
    try:
        if not isinstance(spec, dict):
            raise ScenarioError("scenario.json must hold an object")
        varies = _varies(spec)
        spec = {key: value for key, value in spec.items() if key != VARIES}
        mode = _choice(spec.get("mode"), MODES, "mode")
        if mode == TRIGGER:
            scenario = load_trigger(skill, directory, spec, checkout)
        elif mode == SYNTHESIS:
            scenario = load_synthesis(skill, directory, spec)
        else:
            scenario = review_scenario(skill, directory, spec, mode, checkout)
        return replace(scenario, varies=varies)
    except ScenarioError as exc:
        raise ScenarioError(f"{directory.name}: {exc}") from exc


def _varies(spec: Mapping[str, object]) -> bool:
    """Whether the scenario is marked as known to vary: `varies` is true or left out, in a scenario of any mode."""
    if VARIES not in spec:
        return False
    if spec[VARIES] is not True:
        raise ScenarioError(f"varies must be true; leave it out for a stable scenario, not {quote(str(spec[VARIES]))}")
    return True


def scenario_runs(scenario: Scenario, runs: int) -> int:
    """The runs of the scenario on each model when each scenario runs `runs` times: VARYING_RUNS at least for one
    known to vary, so its count says whether a fail is within its usual spread."""
    return max(runs, VARYING_RUNS) if scenario.varies else runs


def _by_name(spec: Mapping[str, object]) -> bool:
    """Whether a document scenario starts the skill with its document's file name alone: `by_name` is true or left
    out, and a by-name document stands alone, since a base needs a checkout of its own, which `resolve` passes over."""
    if "by_name" not in spec:
        return False
    if spec["by_name"] is not True:
        raise ScenarioError(f"by_name must be true; leave it out for a path, not {quote(str(spec['by_name']))}")
    if "base" in spec:
        raise ScenarioError("a by_name document has no base: resolve passes over the checkout a base is committed in")
    return True


def review_scenario(skill: str, directory: Path, spec: Mapping[str, object], mode: str, checkout: Path) -> Scenario:
    """A scenario of a review: a fixture, a document, or a repository reviewer's fixture, and its expectations."""
    allowed = SCENARIO_FIELDS | ({"prior"} if mode == "re-review" else set())
    if "document" in spec:
        allowed |= {"document"} | ({"base"} if "base" in spec else set()) | ({"stage"} if "stage" in spec else set())
        allowed |= {"by_name"} if "by_name" in spec else set()
    if "reviewer" in spec:
        allowed |= {"reviewer"}
    if set(spec) != allowed:
        raise ScenarioError(f"scenario.json must have exactly {', '.join(sorted(allowed))}")
    reviewer: str | None = None
    placed: tuple[str, ...] = ()
    held: tuple[str, ...] = ()
    if "reviewer" in spec:
        reviewer, placed, held = _reviewer(spec, skill, directory, checkout)
    elif spec["skill"] != skill:
        raise ScenarioError(f"scenario.json names skill {quote(str(spec['skill']))}, not {skill}")
    document: Path | None = None
    base: Path | None = None
    stage: str | None = None
    by_name = False
    if "document" in spec:
        document = _document(directory, spec["document"], "document")
        base = _document(directory, spec["base"], "base") if "base" in spec else None
        stage = _choice(spec["stage"], tuple(DOCUMENT_STAGES), "stage") if "stage" in spec else None
        by_name = _by_name(spec)
        if by_name and mode != "initial":
            # Its document's record names the checkout it was reviewed in, which here is each model's own home.
            raise ScenarioError("a by_name document scenario is an initial review: its mode is initial")
    elif reviewer is None:
        held = _fixture_held(directory)  # a reviewer's scenario had its fixture checked in _reviewer
    prior = None
    if mode == "re-review":
        prior = directory / _path(spec["prior"])
        _require(prior, f"prior record {spec['prior']} is missing", f"prior record {spec['prior']}")
    if not isinstance(spec["expectations"], list) or not spec["expectations"]:
        raise ScenarioError("expectations must be a non-empty list")
    named = document.name if by_name and document is not None else None
    expectations = tuple(expectation(item, mode, named) for item in spec["expectations"])
    _clean_verdict(spec["expectations"], mode)
    _listed_categories(spec["expectations"], finding_categories(spec, directory, checkout))
    _listed_sources(spec["expectations"], finding_sources(spec, directory, checkout))
    _commented(spec["expectations"], directory, document)
    scenario = Scenario(
        skill=str(spec["skill"]),
        name=directory.name,
        directory=directory,
        mode=mode,
        prior=prior,
        expectations=expectations,
        document=document,
        base=base,
        reviewer=reviewer,
        checkout=checkout if reviewer else None,
        placed=placed,
        stage=stage,
        by_name=by_name,
        held=held,
        pins=route_pins(spec, directory, checkout),
    )
    _quotable(scenario, spec, checkout)
    _notable(scenario, spec, checkout)
    _judged(scenario, spec, checkout)
    return scenario


def _commented(expectations: Sequence[Mapping[str, Any]], directory: Path, document: Path | None) -> None:
    """Refuse a `comment_disposition` no review could judge: one in a document scenario, whose review answers no
    review comment, and one naming a comment past the fixture's threads, which a run numbers C1, C2, and so on in
    pull.json's order. The load has already read pull.json for its manifest_path, which refused one it cannot read or
    that is not an object, so the read here meets neither."""
    comments = [str(item["comment"]) for item in expectations if item["kind"] == "comment_disposition"]
    if not comments:
        return
    if document is not None:
        raise ScenarioError(
            f"comment_disposition {comments[0]} judges no comment: a document scenario's review answers no review "
            "comment"
        )
    threads = json_reader.read_file(directory / "pull.json").get("threads")
    count = len(threads) if isinstance(threads, list) else 0
    holds = _numbered(count, "thread", "C")
    for comment in comments:
        if int(comment[1:]) > count:
            raise ScenarioError(
                f"comment_disposition {comment} judges no comment: the fixture's pull.json holds {holds}, and a run "
                "numbers its threads C1, C2, and so on in order"
            )


def prepare_arguments(scenario: Scenario, fixture: Path | None = None) -> list[str]:
    """The arguments that prepare a run of a fixture scenario, which `review_pipeline.py prepare` and review-prs both
    take: a fixture canary of the scenario, or of the copy of it given, and for a re-review its prior record."""
    arguments = ["--canary", "--fixture", str(scenario.directory if fixture is None else fixture)]
    if scenario.prior is not None:
        arguments += ["--prior", str(scenario.prior)]
    return arguments


def stage_document(scenario: Scenario, folder: Path, git: GitClient) -> Path:
    """Write a document scenario's document into a new folder under its own file name, and return its path there.
    Without a base it stands alone, so the skill reviews it whole; with one, the folder is a new git checkout whose
    one commit holds the base under that name, and the document is written over it as an uncommitted edit."""
    if scenario.document is None:
        raise ScenarioError(f"{scenario.name} is a fixture scenario, with no document")
    folder.mkdir(parents=True)
    staged = folder / scenario.document.name
    if scenario.base is not None:
        # Hooks read from the null device, which holds none, so neither the user's nor a template's run.
        isolated = ["-c", f"core.hooksPath={NO_HOOKS}"]
        git.output([*isolated, "init", "--quiet"], directory=folder)
        staged.write_bytes(scenario.base.read_bytes())
        git.output([*isolated, "add", "--", staged.name], directory=folder)
        git.output(
            [*isolated, *COMMIT, "commit", "--quiet", "--no-verify", "--message", "The committed base"],
            directory=folder,
        )
    staged.write_bytes(scenario.document.read_bytes())
    return staged


@contextlib.contextmanager
def reviewed_fixture(scenario: Scenario) -> Iterator[Path]:
    """The fixture a run reviews. A repository reviewer's scenario's, and any scenario's that holds a file under its
    HELD name, is a throwaway copy of it, outside the run's home so the session never finds a copied skill as one of
    its own, with each held file renamed without HELD and each placed file written from the checkout at its path in
    both trees; the copy is removed when the block ends, however it ends. Any other scenario's is its own folder,
    untouched."""
    checkout = scenario.checkout if scenario.reviewer is not None else None
    if checkout is None and not scenario.held:
        yield scenario.directory
        return
    copy = resolved_path(tempfile.mkdtemp(prefix="skill-evals-fixture-", dir=private_folder.temporary_directory()))
    try:
        fixture = copy / scenario.name
        shutil.copytree(scenario.directory, fixture, ignore=file_presence.sidecars)
        for relative in scenario.held:
            held = fixture / relative
            held.rename(held.with_name(held.name.removesuffix(HELD)))
        if checkout is not None:  # only a repository reviewer's scenario places its reviewer's files
            for relative in scenario.placed:
                content = (checkout / relative).read_bytes()
                for tree in ("base", "head"):
                    target = fixture / tree / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(content)
        yield fixture
    finally:
        fsops.remove(copy)


@contextlib.contextmanager
def document_place(scenario: Scenario, run: Path) -> Iterator[Path]:
    """The folder a run stages its document scenario's document in, under DOCUMENT_FOLDER. A document with a base is
    staged in the run's folder, since its folder is a git checkout of its own. One without stands outside any
    checkout, and the run's folder is inside the model's home, a git repository of its own, so it is staged in a
    throwaway folder outside the home, removed when the block ends, however it ends. A fixture scenario stages
    nothing, so it gets the run's folder."""
    if scenario.document is None or scenario.base is not None:
        yield run
        return
    place = resolved_path(tempfile.mkdtemp(prefix="skill-evals-document-", dir=private_folder.temporary_directory()))
    try:
        yield place
    finally:
        fsops.remove(place)


def skill_arguments(scenario: Scenario, place: Path, git: GitClient, fixture: Path | None = None) -> list[str]:
    """What the skill is started with: a fixture scenario's prepare arguments, on the fixture given when it is a
    copy, or a document scenario's document, staged in a new folder in `place` (`document_place`), and its options
    (`document_arguments`)."""
    if scenario.document is None:
        return prepare_arguments(scenario, fixture)
    if scenario.by_name:
        raise ScenarioError(f"{scenario.name} starts the skill by its document's name, staged in the model's home")
    return document_arguments(scenario, str(stage_document(scenario, place / DOCUMENT_FOLDER, git)))


def document_arguments(scenario: Scenario, document: str) -> list[str]:
    """What a document scenario starts the skill with: the document, by its staged path or, for a by-name scenario,
    its file name alone, its stage, if it names one, and for a re-review its prior record."""
    arguments = [document]
    if scenario.stage is not None:
        arguments += ["--stage", scenario.stage]
    if scenario.prior is not None:
        arguments += ["--prior", str(scenario.prior)]
    return arguments


def load_scenarios(
    skill: str, names: Sequence[str] = (), root: Path = SCENARIO_ROOT, checkout: Path = REPOSITORY_ROOT
) -> list[Scenario]:
    """Each named scenario once in first-occurrence order, or every scenario in name order; a repository reviewer's
    files come from the checkout."""
    folder = root / skill
    try:
        there = file_presence.is_directory(folder)
        # Listed with iterdir, which raises for a folder it cannot list, where glob would match nothing.
        entries = sorted(folder.iterdir(), key=path_order) if there else []
        found = [entry.name for entry in entries if file_presence.is_present(entry / "scenario.json")]
    except OSError as exc:
        raise ScenarioError(f"cannot read the scenarios for {skill} at {folder}: {exc}") from exc
    if not found:
        raise ScenarioError(f"no scenarios for {skill}: each is a <scenario>/scenario.json under {folder}")
    unknown = [name for name in names if name not in found]
    if unknown:
        # A folder whose scenario.json is gone is no scenario, so the refusal says what a scenario holds.
        raise ScenarioError(
            f"no scenario {listed_names(unknown, line=str)} for {skill}: each is a <scenario>/scenario.json "
            f"under {folder}"
        )
    return [load_scenario(skill, folder / name, checkout) for name in dict.fromkeys(names or found)]
