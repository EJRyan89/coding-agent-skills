#!/usr/bin/env python3
"""The code-review formats in docs/code-review-operations-contract.md agree with the validators that enforce them.

Each table in its "Formats" section describes one object of one format. This suite builds fixtures of every format
through the code-review core, finds each table's objects in them, and checks the table against the validator:

- every field an object has is a row, and every row's field occurs in some fixture;
- a `yes` field is in every object and removing it is rejected; a `no` field can be absent or removed; `with X`
  is optional together with X but not alone; `when ...` is optional but required in some fixture;
- every value has a documented type, every documented type occurs or is accepted, and a value of each undocumented
  type (null included) is rejected;
- every listed value ("One of ...") occurs or is accepted, every value occurs in the list, and an unlisted value of
  each documented type other than null is rejected;
- an unlisted field is rejected.

The adapter request has no validator, so its tables are checked against what `build_adapter_request` writes, and the
review-insights report, synthesis input, and synthesis context against what `create_report`, `synthesize`, `decide`,
and `decide-custom` write; the report's shape is also pinned per schema version, so a change to it needs a new
version. The synthesis result is judged by `check_result` against the context it was written for. A specialist result
is judged by `load_role_result` against the role each fixture names. The adapter result is described
by `review-adapter.schema.json`, which an entrypoint reviewer's author reads, and its objects get the same checks from
the schema's `properties`, `required`, `type`, and `enum`. Its string and integer fields are also probed with values
their `pattern`, `minLength`, `maxLength`, and `minimum` decide: the validator accepts a probe exactly when the schema
does, except that a field the validator also checks against the request or the other findings, which its
`description` says, may be refused where the schema accepts it.
"""

from __future__ import annotations

import ast
import copy
import hashlib
import inspect
import json
import re
import sys
import tempfile
import unittest
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, ClassVar, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from markdown_sections import code_spans, document_headings, markdown_section
from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))
sys.path.insert(0, str(sibling_scripts("review-insights")))
sys.path.insert(0, str(sibling_scripts("update-pr-dashboard")))

import review_analyzers
import review_binaries
import review_guidance
import review_insights
import review_languages
import review_runtime
import review_shared_paths
import review_signals
import review_specialists
import review_synthesis
from condition_entries import read_entries
from dashboard_items import validate_items_file
from review_archive import commit_record, current_ledger, pull_directory, pull_records
from review_canary import validate_fixture_pull
from review_config import validate_config
from review_flags import add_flag, load_store, validate_store
from review_operation import legacy_index
from review_records import (
    READ,
    CarriedFinding,
    CiResults,
    ClosingIssues,
    Comment,
    ReviewRecord,
    build_record,
    carried_findings,
    review_hashes,
    validate_adapter_result,
    validate_record,
)
from review_runtime import AdapterRequest, build_adapter_request, validate_adapter_manifest
from review_specialists import CitedSource, load_role_result
from review_state import validate_state
from update_pr_dashboard import validate_tracker_record

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
CONTRACT = REPOSITORY_ROOT / "docs" / "code-review-operations-contract.md"
SCRIPTS = REPOSITORY_ROOT / "skills" / "ejryan89-code-review-core" / "scripts"
REFERENCES = SCRIPTS.parent / "references"

JSON_TYPES = ("null", "boolean", "integer", "number", "string", "array", "object")
# Values of each JSON type to probe a field with, in the order they are tried.
PROBES: tuple[tuple[str, Any], ...] = (
    ("null", None),
    ("string", "probe"),
    ("integer", 7),
    ("array", []),
    ("object", {}),
    ("boolean", True),
    ("number", 0.5),
)


def native(path: str) -> str:
    """A drive-letter fixture path as this platform writes an absolute one: itself on Windows, and elsewhere the same
    path under a folder named for the drive, with forward slashes, so `C:\\Reviews` is `/C/Reviews`."""
    if sys.platform == "win32":
        return path
    return "/" + path[0] + path[2:].replace("\\", "/")


# A value of each type, for a documented type no fixture has: the validator must accept it somewhere.
EXAMPLES = dict(PROBES)
UNDOCUMENTED_VALUE = "not-a-documented-value"
UNDOCUMENTED_FIELD = "undocumented_field"
HEADER = ["Field", "Type", "Required", "Meaning"]
SHA = "b" * 40
URL = "https://github.com/example/one/pull/12"


def json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    raise TypeError(f"not a JSON value: {value!r}")


def has_type(types: frozenset[str], value: Any) -> bool:
    kind = json_type(value)
    return kind in types or (kind == "integer" and "number" in types)


@dataclass(frozen=True)
class Row:
    name: str
    types: frozenset[str] | None  # None: any value
    required: str  # yes, no, with, or when
    partner: str | None
    values: tuple[Any, ...] | None
    meaning: str


@dataclass
class Table:
    heading: str
    paths: tuple[str, ...]
    rows: dict[str, Row] = field(default_factory=dict)


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def _value(token: str) -> Any:
    try:
        return json.loads(token)
    except ValueError:
        return token


def parse_row(cells: list[str]) -> Row:
    if len(cells) != 4:
        raise ValueError(f"a row needs four cells: {cells}")
    name_cell, type_cell, required_cell, meaning = cells
    name = re.fullmatch(r"`([^`]+)`", name_cell)
    if name is None:
        raise ValueError(f"a field is one name in backticks: {name_cell!r}")
    if type_cell == "any":
        types = None
    else:
        types = frozenset(type_cell.split(" or "))
        if not types <= set(JSON_TYPES):
            raise ValueError(f"{name.group(1)} has an unknown type: {type_cell!r}")
    partner = None
    if required_cell in ("yes", "no"):
        required = required_cell
    elif match := re.fullmatch(r"with `([^`]+)`", required_cell):
        required, partner = "with", match.group(1)
    elif required_cell.startswith("when "):
        required = "when"
    else:
        raise ValueError(f"{name.group(1)} has an unknown Required value: {required_cell!r}")
    values = None
    if listed := re.search(r"One of ((?:`[^`]+`(?:, or |, | or )?)+)", meaning):
        values = tuple(_value(token) for token in re.findall(r"`([^`]+)`", listed.group(1)))
    return Row(name.group(1), types, required, partner, values, meaning)


def parse_tables(text: str) -> list[Table]:
    """Each `####` heading of the Formats section, the backticked paths it names, and the table under it."""
    section = markdown_section(text, "## Formats")
    if section is None:
        raise ValueError("the contract has no '## Formats' section")
    lines = section.split("\n")
    headings = {index: heading["text"] for index, heading in document_headings(lines) if heading["marks"] == "####"}
    tables: list[Table] = []
    for index, line in enumerate(lines):
        if index in headings:
            paths = tuple(re.findall(r"`([^`]+)`", line))
            if not paths:
                raise ValueError(f"a table heading names its paths in backticks: {line!r}")
            tables.append(Table(headings[index].strip(), paths))
        elif line.startswith("|") and tables:
            cells = _cells(line)
            if cells == HEADER or all(re.fullmatch(r":?-+:?", cell) for cell in cells):
                continue
            row = parse_row(cells)
            if row.name in tables[-1].rows:
                raise ValueError(f"{tables[-1].heading} lists {row.name} twice")
            tables[-1].rows[row.name] = row
    return tables


# A fixture is one valid value of a format and how its validator judges a changed copy: True when accepted, False
# when rejected, None when the format has no validator (its tables are only compared with what the code writes).
Accepts = Callable[[Any], bool] | None


@dataclass(frozen=True)
class Fixture:
    name: str
    value: Any
    accepts: Accepts


def _judge(validate: Callable[[Any], Any]) -> Callable[[Any], bool]:
    """Every validator rejects with a ValueError subclass. Any other exception is a crash, and fails the test."""

    def accepts(value: Any) -> bool:
        try:
            validate(value)
        except ValueError:
            return False
        return True

    return accepts


def _locations(value: Any, steps: list[str], prefix: tuple[str | int, ...] = ()) -> list[tuple[str | int, ...]]:
    """Key paths of the objects a path's steps lead to: `name[]` is each item, `<name>` each value of an object."""
    if not steps:
        return [prefix] if isinstance(value, dict) else []
    step, rest = steps[0], steps[1:]
    if step.startswith("<"):
        items = value.items() if isinstance(value, dict) else ()
        return [found for key, item in items for found in _locations(item, rest, (*prefix, key))]
    many = step.endswith("[]")
    name = step[:-2] if many else step
    if not isinstance(value, dict) or name not in value:
        return []
    if not many:
        return _locations(value[name], rest, (*prefix, name))
    entries = value[name] if isinstance(value[name], list) else []
    return [found for index, item in enumerate(entries) for found in _locations(item, rest, (*prefix, name, index))]


def _at(value: Any, location: tuple[str | int, ...]) -> Any:
    for key in location:
        value = value[key]
    return value


@dataclass(frozen=True)
class Instance:
    fixture: Fixture
    location: tuple[str | int, ...]

    @property
    def object(self) -> dict[str, Any]:
        found: dict[str, Any] = _at(self.fixture.value, self.location)
        return found

    def accepts(self, change: Callable[[dict[str, Any]], None]) -> bool:
        judge = self.fixture.accepts
        if judge is None:
            raise AssertionError(f"{self.fixture.name} has no validator to judge a change by")
        changed = copy.deepcopy(self.fixture.value)
        change(_at(changed, self.location))
        return judge(changed)


def _without(*names: str) -> Callable[[dict[str, Any]], None]:
    def change(target: dict[str, Any]) -> None:
        for name in names:
            target.pop(name)

    return change


def _set(name: str, value: Any) -> Callable[[dict[str, Any]], None]:
    return lambda target: target.__setitem__(name, copy.deepcopy(value))


def instances(paths: tuple[str, ...], fixtures: dict[str, list[Fixture]]) -> list[Instance]:
    found: list[Instance] = []
    for path in paths:
        root, *steps = path.split(".")
        for fixture in fixtures[root]:
            found.extend(Instance(fixture, location) for location in _locations(fixture.value, steps))
    return found


def check_table(heading: str, rows: dict[str, Row], found: list[Instance]) -> list[str]:
    """Where a table and its fixtures disagree, as one message each; empty when they agree."""
    if not found:
        return [f"{heading}: no fixture has this object"]
    judged = [item for item in found if item.fixture.accepts is not None]
    problems = _field_problems(heading, rows, found, judged)
    for name, row in rows.items():
        present = [item for item in found if name in item.object]
        if not present:
            continue
        problems += _row_problems(f"{heading}: {name}", name, row, found, judged, present)
    return problems


def _field_problems(heading: str, rows: dict[str, Row], found: list[Instance], judged: list[Instance]) -> list[str]:
    """Fields with no row, rows with no field, and fixtures that accept a field no row names."""
    problems: list[str] = []
    seen = set().union(*(item.object for item in found))
    problems += [f"{heading}: {name} occurs in a fixture but has no row" for name in sorted(seen - set(rows))]
    problems += [f"{heading}: {name} occurs in no fixture" for name in sorted(set(rows) - seen)]
    for item in judged:
        if item.accepts(_set(UNDOCUMENTED_FIELD, "x")):
            problems.append(f"{heading}: an unlisted field is accepted in {item.fixture.name}")
    return problems


def _row_problems(
    label: str, name: str, row: Row, found: list[Instance], judged: list[Instance], present: list[Instance]
) -> list[str]:
    """Where one row disagrees with the values fixtures have and the changes their validators accept."""
    values = [item.object[name] for item in present]
    problems = _value_problems(label, row, values)
    problems += _required(label, name, row, found, judged)
    removable = [item for item in judged if name in item.object]
    if row.types is not None:
        problems += _type_probe_problems(label, name, row.types, values, removable)
    if row.values is not None:
        problems += _listed_probe_problems(label, name, row.types, row.values, values, removable)
    return problems


def _value_problems(label: str, row: Row, values: list[Any]) -> list[str]:
    """Each fixture value of an undocumented type, then each value the row does not list."""
    problems: list[str] = []
    if row.types is not None:
        problems += [
            f"{label} has the undocumented type {json_type(value)}"
            for value in values
            if not has_type(row.types, value)
        ]
    if row.values is not None:
        problems += [
            f"{label} has the unlisted value {value!r}"
            for value in values
            if value not in row.values and not (value is None and "null" in (row.types or ()))
        ]
    return problems


def _type_probe_problems(
    label: str, name: str, types: frozenset[str], values: list[Any], removable: list[Instance]
) -> list[str]:
    """Undocumented types a validator accepts, then documented types no fixture has and no validator accepts."""
    problems: list[str] = []
    for kind, probe in _wrong_probes(types):
        accepted = [item.fixture.name for item in removable if item.accepts(_set(name, probe))]
        problems += [f"{label} accepts {kind}, which is not documented, in {fixture}" for fixture in accepted]
    for kind in sorted(types):
        if any(json_type(value) == kind or (kind, json_type(value)) == ("number", "integer") for value in values):
            continue
        if not any(item.accepts(_set(name, EXAMPLES[kind])) for item in removable):
            problems.append(f"{label} documents {kind}, which no fixture has or accepts")
    return problems


def _listed_probe_problems(
    label: str,
    name: str,
    types: frozenset[str] | None,
    listed: tuple[Any, ...],
    values: list[Any],
    removable: list[Instance],
) -> list[str]:
    """Listed values no fixture has and no validator accepts, then validators that accept an unlisted value."""
    problems: list[str] = [
        f"{label} lists {value!r}, which no fixture has or accepts"
        for value in listed
        if value not in values and not any(item.accepts(_set(name, value)) for item in removable)
    ]
    for probe in _unlisted_probes(types, listed):
        accepted = [item.fixture.name for item in removable if item.accepts(_set(name, probe))]
        problems += [f"{label} accepts the unlisted value {probe!r} in {fixture}" for fixture in accepted]
    return problems


def _wrong_probes(types: frozenset[str]) -> list[tuple[str, Any]]:
    """A probe of each type the row does not document, null first."""
    return [(kind, probe) for kind, probe in PROBES if not has_type(types, probe)]


def _is_listed(value: Any, listed: tuple[Any, ...]) -> bool:
    """Whether the list holds the value as JSON compares them, so `true` is not `1` and `1` is not `1.5`."""
    return any(json_type(item) == json_type(value) and item == value for item in listed)


def _unlisted_probes(types: frozenset[str] | None, listed: tuple[Any, ...]) -> list[Any]:
    """A value of each allowed type that the list does not hold, in type order; null is never an unlisted value."""
    kinds = types if types is not None else frozenset(json_type(value) for value in listed)
    top = max((value for value in listed if json_type(value) in ("integer", "number")), default=0)
    candidates: dict[str, tuple[Any, ...]] = {
        "string": (UNDOCUMENTED_VALUE,),
        "integer": (int(top) + 1,),
        "number": (top + 0.5,),
        "boolean": (True, False),
        "array": (EXAMPLES["array"],),
        "object": (EXAMPLES["object"],),
    }
    probes: list[Any] = []
    for kind in sorted(kinds - {"null"}):
        probes += [value for value in candidates[kind] if not _is_listed(value, listed)][:1]
    return probes


def _required(label: str, name: str, row: Row, found: list[Instance], judged: list[Instance]) -> list[str]:
    absent = any(name not in item.object for item in found)
    if row.required == "yes":
        if absent:
            return [f"{label} is required but absent from a fixture"]
        return [
            f"{label} is required but removing it is accepted in {item.fixture.name}"
            for item in judged
            if item.accepts(_without(name))
        ]
    removed = [name] if row.partner is None else [name, row.partner]
    together = [item for item in judged if all(each in item.object for each in removed)]
    optional = absent or any(item.accepts(_without(*removed)) for item in together)
    problems = [] if optional else [f"{label} is documented as optional but no fixture lacks it or accepts that"]
    if row.required == "with":
        problems += [
            f"{label} needs {row.partner} but removing it alone is accepted in {item.fixture.name}"
            for item in together
            if item.accepts(_without(name))
        ]
    if row.required == "when" and not any(not item.accepts(_without(name)) for item in judged if name in item.object):
        problems.append(f"{label} is documented as sometimes required but every fixture accepts its removal")
    return problems


def nested_tables_missing(tables: list[Table], fixtures: dict[str, list[Fixture]]) -> list[str]:
    """An object field, or an array of objects, needs its own table unless its row says what it is keyed by."""
    paths = {path for table in tables for path in table.paths}
    missing = []
    for table in tables:
        for path in table.paths:
            for name, row in table.rows.items():
                if "keyed by" in row.meaning.casefold():
                    continue
                for item in instances((path,), fixtures):
                    value = item.object.get(name)
                    nested = (
                        f"{path}.{name}"
                        if isinstance(value, dict)
                        else (
                            f"{path}.{name}[]"
                            if isinstance(value, list) and any(isinstance(x, dict) for x in value)
                            else None
                        )
                    )
                    if nested and nested not in paths and nested not in missing:
                        missing.append(nested)
    return missing


# Fixtures. Between them they hold every documented field, so a table can be checked row by row.


def _finding(key: str, severity: str, line: int, **extra: Any) -> dict[str, Any]:
    return {
        "candidate_key": key,
        "severity": severity,
        "category": "Correctness",
        "path": "src/file.cs",
        "line": line,
        "body": f"Problem {key} breaks the rule.",
        "evidence": "The added line shows it.",
        "source": "generic",
        **extra,
    }


def _disposition(identifier: str, value: str, key: str = "finding_id") -> Any:
    return {key: identifier, "disposition": value, "rationale": "Checked against the current code."}


COMMENTS: list[Comment] = [
    {
        "id": "C1",
        "author": "octocat",
        "path": "src/file.cs",
        "line": 7,
        "outdated": False,
        "body": "Please handle zero.",
        "url": f"{URL}#discussion_r1",
    },
    {
        "id": "C2",
        "author": "hubot",
        "path": "src/other.cs",
        "line": None,
        "outdated": True,
        "body": "Is this still needed?",
        "url": f"{URL}#discussion_r2",
    },
]


# The account of the closing issues a specialist was given, as given_closing_issues writes it: this repository's issue
# with its body cut, another repository's without its text, and one GitHub counts but no longer resolves.
CLOSING_ISSUES: ClosingIssues = review_runtime.given_closing_issues(
    [
        {"repository": "example/one", "number": 4, "state": "OPEN", "title": "Totals", "body": "B" * 30_000},
        {"repository": "example/two", "number": 9, "state": "CLOSED", "title": "Other", "body": "Elsewhere."},
        {"repository": "example/one", "number": 5, "state": "OPEN", "title": "", "body": "", "unreadable": True},
    ],
    4,
    "example/one",
)[1]


def _ci_run(identity: int, conclusion: str | None, name: str) -> dict[str, Any]:
    """A check run as GitHubClient.list_check_runs gives it."""
    status = "completed" if conclusion else "in_progress"
    url = f"{URL}/checks?check_run_id={identity}"
    output = {"title": "", "summary": "", "annotations": 0}
    return {"id": identity, "name": name, "status": status, "conclusion": conclusion, "url": url, **output}


# The head's check runs as given_ci_results accounts for them: two failing, one passing, one running, one cancelled;
# a read GitHub refused; and heads whose runs are all finished, still running, or none.
CI_FAILING: CiResults = review_runtime.given_ci_results(
    {
        "runs": [
            _ci_run(1, "failure", "Validation"),
            _ci_run(2, "timed_out", "Integration"),
            _ci_run(3, "success", "Lint"),
            _ci_run(4, None, "Docs"),
            _ci_run(5, "cancelled", "Superseded"),
        ],
        "total": 5,
        "annotations": {},
    }
)[1]
CI_UNREAD: CiResults = review_runtime.given_ci_results({"error": "HTTP 403: Resource not accessible"})[1]
CI_PASSING: CiResults = review_runtime.given_ci_results(
    {"runs": [_ci_run(3, "success", "Lint")], "total": 1, "annotations": {}}
)[1]
CI_PENDING: CiResults = review_runtime.given_ci_results(
    {"runs": [_ci_run(4, None, "Docs")], "total": 1, "annotations": {}}
)[1]
CI_NONE: CiResults = review_runtime.given_ci_results({"runs": [], "total": 0, "annotations": {}})[1]


def _record_request(mode: str, **extra: Any) -> dict[str, Any]:
    return {
        "repository": "example/one",
        "pull_number": 12,
        "pull_url": URL,
        "title": "Improve behavior",
        "base_ref": "main",
        "base_sha": "a" * 40,
        "head_sha": SHA,
        "mode": mode,
        "adapter": {"name": "generic", "scope": "generic", "source_commit": None, "source_hashes": {}},
        **extra,
    }


def _result(findings: list[dict[str, Any]], dispositions: Sequence[dict[str, Any]] = (), **extra: Any) -> Any:
    return {
        "protocol_version": 1,
        "repository": "example/one",
        "pull_number": 12,
        "head_sha": SHA,
        "summary": "Reviewed.",
        "reviewer": "fixture-reviewer",
        "status": "complete",
        "findings": findings,
        "prior_dispositions": list(dispositions),
        "usage": None,
        **extra,
    }


def record_fixtures() -> list[ReviewRecord]:
    """An initial review with every optional field; a re-review by a repository reviewer that judges each of its
    entries with a different disposition, the same re-review by a reviewer read from another checkout, and the same
    re-review when it could not compare with v1; a re-review recorded before ledgers; and the same re-review when
    false-positive flags set aside the findings that would otherwise block it."""
    initial = build_record(
        _record_request(
            "initial",
            adapter={
                "name": "generic",
                "scope": "generic",
                "source": "generic-fallback",
                "source_commit": None,
                "source_hashes": {},
            },
            head_ref="feature/boundary",
            body_characters=30_000,
            body_given=24_000,
            closing_issues=CLOSING_ISSUES,
            ci=CI_FAILING,
            unavailable_sources=["assets/large.txt"],
            unavailable_reasons={"assets/large.txt": "patch-left-out"},
            uncovered_files=["build/settings.props"],
            documents_without_reviewer=["docs/plan.md"],
            unreviewed_files={"assets/setup.msi": ".msi"},
            github_comments=COMMENTS,
            reviewers=[
                {
                    "id": "generic-review",
                    "category": "General",
                    "files": 3,
                    "findings": 6,
                    "retries": 0,
                    "dispositions_only": False,
                    "model": "claude-opus-5-5",
                    "effort": "high",
                    "summary": "Reviewed the changed code.",
                    "seconds": 95,
                    "files_read": 4,
                    "bytes_read": 2048,
                    "searches": 3,
                    "diff_read": {"lines": 40, "read": 40, "unread": []},
                },
                {
                    "id": "database-review",
                    "category": "Database",
                    "files": 1,
                    "findings": 0,
                    "retries": 1,
                    "dispositions_only": True,
                    "summary": "Judged the prior finding.",
                    "files_read": None,
                    "bytes_read": None,
                    "diff_read": {"lines": 12, "read": 0, "unread": [[1, 12]], "mismatched": True},
                },
            ],
            patches={"src/file.cs": {"sha256": "c" * 64, "lines": 12}},
            dispatch="inline",
            runtime="claude-code",
            snapshot={
                "source": "checkout",
                "files": 120,
                "bytes": 409_600,
                "excluded": {"agent-instruction": 2, "configured": 31},
                "seconds": {"fetch": 0.5, "materialize": 2, "prompts": 0.1},
                "measured_with": {"copy": "deployed", "differs": ["skills/ejryan89-skill-core/scripts/flat_text.py"]},
            },
        ),
        _result(
            [
                _finding(
                    "a",
                    "MUST_FIX",
                    10,
                    title="Zero is not handled",
                    analyzer={"coverage": "custom-candidate", "tool": "Roslyn", "rule": "unchecked-zero"},
                ),
                _finding("b", "SHOULD_FIX", 20, title="Retry never stops", cited={"path": "src/retry.cs", "line": 7}),
                _finding(
                    "c",
                    "SHOULD_FIX",
                    30,
                    location='paragraph 9, under the heading "Retry"',
                    cited={"path": "src/file.cs", "line": 30, "end_line": 33},
                ),
                _finding("d", "SUGGESTION", 40),
                _finding("e", "SUGGESTION", 50),
                _finding("f", "SHOULD_FIX", 60, repeats="a"),
            ],
            comment_dispositions=[
                _disposition("C1", "still_present", "comment_id"),
                _disposition("C2", "superseded", "comment_id"),
            ],
            ci_dispositions=[
                {"check": "K1", "reviewer": "generic-review", "disposition": "reported", "finding": "a"},
                {"check": "K2", "reviewer": "generic-review", "disposition": "unrelated", "rationale": "A timeout."},
            ],
            noted=[
                {
                    "path": "src/retry.cs",
                    "line": 9,
                    "note": "The timeout is never read.",
                    "evidence": "src/retry.cs:9 holds: var timeout = 5;",
                    "source": "generic-review",
                }
            ],
            entries=reviewer_entries("a"),
        ),
        version=1,
        policy={"request_changes_for": ["MUST_FIX"], "should_fix_threshold": 3},
        reviewed_at="2026-10-01T09:00:00+00:00",
    )
    initial["artifacts"] = {"payload_sha256": "d" * 64, "markdown_sha256": "e" * 64}
    rereview_request = _record_request(
        "re-review",
        adapter={
            "name": "one-review",
            "scope": "repository",
            "source": "default-branch",
            "source_commit": "c" * 40,
            "source_hashes": {".claude/skills/review/SKILL.md": "e" * 64},
        },
        scope={
            "requested": "auto",
            "used": "incremental",
            "reason": "4 of 40 changed lines differ",
            "since_version": 1,
            "files_changed": 1,
            "files_total": 3,
            "lines_changed": 4,
            "lines_total": 40,
        },
        dispatch="copilot-host",
        runtime="copilot-cli",
        ci=CI_UNREAD,
        snapshot={
            "source": "tarball",
            "files": 3,
            "bytes": 96,
            "seconds": {"fetch": 1, "materialize": 0, "prompts": 0},
            "diff": {"source": "files-api", "limit": "300 files"},
        },
    )
    rereview_result = _result(
        [_finding("g", "SUGGESTION", 70), _finding("h", "MUST_FIX", 80, repeats="v1:F001")],
        [
            _disposition("v1:F001", "still_present"),
            _disposition("v1:F002", "partially_addressed"),
            _disposition("v1:F003", "addressed"),
            _disposition("v1:F004", "superseded"),
            _disposition("v1:F005", "unable_to_verify"),
        ],
    )
    rereview = build_record(
        rereview_request,
        rereview_result,
        version=2,
        policy={},
        reviewed_at="2026-10-02T09:00:00+00:00",
        prior_ledger=initial["ledger"],
    )
    # The same review when flags say its blocking findings are wrong: the first names the finding that opened its
    # entry in the archived review it was added against, and the second the finding of this review that repeats it,
    # which no archived record holds yet, so it sets nothing aside.
    reviews = review_hashes([initial])
    wrong = [
        {
            **flag_fixtures()[0]["flags"][0],
            "id": identifier,
            "review_version": version,
            "review_sha256": reviews.get(version),
            "finding_id": finding,
        }
        for identifier, version, finding in (("RF-000003", 1, "F001"), ("RF-000004", 2, "F002"))
    ]
    flagged = build_record(
        copy.deepcopy(rereview_request),
        copy.deepcopy(rereview_result),
        version=2,
        policy={},
        reviewed_at="2026-10-02T09:00:00+00:00",
        prior_ledger=initial["ledger"],
        flags=wrong,
        reviews=reviews,
    )
    # The same review by a reviewer read from another checkout, which the record names beside the commit.
    rooted = copy.deepcopy(rereview)
    rooted["review"]["adapter"].update(
        {"source": "reviewer-root", "source_root": native("C:\\Repos\\Conventions"), "source_commit": "f" * 40}
    )
    rooted["pull_request"]["ci"] = copy.deepcopy(CI_PENDING)
    uncompared = copy.deepcopy(rereview)
    uncompared["review"]["scope"].update(
        {"used": "full", "reason": "v1 has no patch fingerprints", "files_changed": None, "lines_changed": None}
    )
    uncompared["pull_request"]["ci"] = copy.deepcopy(CI_PASSING)
    older = build_record(
        _record_request("initial", ci=CI_NONE),
        _result([_finding("a", "SHOULD_FIX", 10)]),
        version=1,
        policy={},
        reviewed_at="2026-09-01T09:00:00+00:00",
    )
    del older["ledger"]
    older["schema_version"] = 1  # written before unreviewed files were recorded
    older["review"].update({"version": 2, "mode": "re-review"})
    older["prior_dispositions"] = [_disposition("F001", "addressed")]
    return [initial, rereview, rooted, uncompared, older, flagged]


def config_fixtures() -> list[dict[str, Any]]:
    """Every field: a repository reviewer named by skill and a local manifest, one named by a committed manifest,
    one read from another checkout, and generic reviewers with and without their optional fields. And a
    configuration with only what it needs."""
    full = {
        "schema_version": 1,
        "default_repository_set": "primary",
        "repository_sets": {
            "primary": ["example/one", "example/two", "example/five", "example/six"],
            "tracked": ["example/three", "example/four"],
        },
        "repositories": {
            "example/one": {
                "reviewer": {
                    "id": "one-review",
                    "protocol_version": 1,
                    "trusted_ref": "refs/heads/main",
                    "scope": "repository",
                    "manifest_path": None,
                    "skill": ".claude/skills/review/SKILL.md",
                    "manifest": native("C:\\Reviews\\reviewers\\one.json"),
                },
                "checkout_path": native("C:\\Repos\\One"),
            },
            "example/five": {
                "reviewer": {
                    "id": "five-review",
                    "protocol_version": 1,
                    "scope": "repository",
                    "skill": ".claude/agents/review.md",
                    "manifest": True,
                },
                "checkout_path": native("C:\\Repos\\Five"),
                "snapshot_exclude": ["**/*.resx", "Reports/Generated/**"],
                "unreviewed_suffixes": [".nupkg", ".tar.lz"],
                "binary_reference_globs": ["*.nuspec", "Directory.*.props"],
                "batch_size": 25,
            },
            "example/two": {
                "reviewer": {
                    "id": "two-review",
                    "protocol_version": 1,
                    "scope": "repository",
                    "manifest_path": ".github/review/manifest.json",
                    "skill": None,
                    "manifest": None,
                },
                "checkout_path": native("C:\\Repos\\Two"),
            },
            "example/six": {
                "reviewer": {
                    "id": "six-review",
                    "protocol_version": 1,
                    "scope": "repository",
                    "skill": "review/SKILL.md",
                    "manifest": True,
                    "trusted_ref": "refs/heads/main",
                    "reviewer_root": native("C:\\Repos\\Conventions"),
                },
                "checkout_path": native("C:\\Repos\\Six"),
            },
            "example/three": {"reviewer": {"id": "generic", "protocol_version": 1, "scope": "generic"}},
            "example/four": {
                "reviewer": {
                    "id": "generic",
                    "protocol_version": 1,
                    "trusted_ref": None,
                    "scope": "generic",
                    "manifest_path": None,
                    "skill": None,
                    "manifest": None,
                },
                "checkout_path": None,
            },
        },
        "archive_root": native("C:\\Reviews\\Archive"),
        "local_mirror_root": native("C:\\Reviews\\Mirror"),
        "language_guidance_root": native("C:\\Reviews\\Languages"),
        "summary_root": native("C:\\Reviews\\Summaries"),
        "dashboard_file": native("C:\\Reviews\\Dashboard.md"),
        "github_login": "octocat",
        "runtime": "auto",
        "verdict_policy": {"request_changes_for": ["MUST_FIX", "SHOULD_FIX"], "should_fix_threshold": 3},
        "operation_repository_sets": {"update-pr-dashboard": "tracked"},
        "reviewer_effort": "high",
        "reviewer_model": "sonnet",
        "re_review_scope": {"full_share": 0.5, "full_lines": 1000},
        "unread_source_lines": 200,
        "model_names": {"arn:aws:bedrock:us-east-1:111122223333:application-inference-profile/abc": "Opus 5.5"},
        "dashboard": {
            "start_marker": "<!-- tracker:start -->",
            "end_marker": "<!-- tracker:end -->",
            "status_overrides": {"example/one#12": "blocked on design"},
            "author_names": {"octocat": "Mona Lisa"},
            "ignored_repositories": ["octocat/sandbox", "octocat/test-*"],
        },
    }
    minimal = {
        "schema_version": 1,
        "default_repository_set": "primary",
        "repository_sets": {"primary": ["example/one"]},
        "repositories": {"example/one": {"reviewer": {"id": "generic", "protocol_version": 1, "scope": "generic"}}},
        "archive_root": native("C:\\Reviews\\Archive"),
        "summary_root": native("C:\\Reviews\\Summaries"),
        "dashboard_file": native("C:\\Reviews\\Dashboard.md"),
    }
    return [full, minimal]


def manifest_fixtures() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    entrypoint = {
        "schema_version": 1,
        "id": "repository-review",
        "protocol_version": 1,
        "supports": ["initial", "re-review"],
        "required_capabilities": ["agent-delegation", "read-diff", "write-result"],
        "entrypoint": ".claude/skills/repository-review/SKILL.md",
        "resources": [".claude/skills/repository-review/references/rules.md"],
        "agent_profiles": [".claude/agents/repository-review.md"],
    }
    specialists: dict[str, Any] = {
        "schema_version": 2,
        "id": "repository-specialists",
        "protocol_version": 1,
        "kind": "specialists",
        "supports": ["initial"],
        "required_capabilities": ["agent-delegation", "read-diff", "write-result"],
        "resources": ["docs/review/conventions.md"],
        "specialists": [
            {
                "id": "database-review",
                "category": "Database",
                "profile": ".claude/agents/database-review.md",
                "include": ["^db/.*\\.sql$"],
                "exclude": ["^db/generated/"],
                "resources": ["docs/review/database.md"],
                "when": "compatibility-window-open",
                "model": "sonnet",
                "effort": "high",
                "reads_source": "files",
            },
            {
                "id": "api-review",
                "category": "API",
                "profile": ".claude/agents/api-review.md",
                "include": ["^api/"],
                "exclude": [],
                "resources": [],
                "when": None,
                "shares_files": True,
                "title_types": ["fix"],
                "inputs": ["description", "closing-issues"],
                "size_effort": {"added_lines": 400, "new_file_lines": 150, "effort": "xhigh"},
                "reads_source": True,
                "cites": True,
            },
        ],
        "conditions": {
            "compatibility-window-open": {
                "script": "tools/review/compatibility_window.py",
                "reads": ["db/migrations/**", "global.json"],
            }
        },
        "uncovered": "ignore",
        "finding_categories": ["Correctness", "Security", "Style", "Other"],
        "fallback_finding_category": "Other",
        "design_pass": {"include": ["\\.cs$"], "exclude": ["(^|/)tests?/"]},
        "language_guidance": ["suite:csharp", "suite:python"],
    }
    plain = copy.deepcopy(specialists)
    del plain["uncovered"]
    del plain["design_pass"]
    del plain["language_guidance"]
    del plain["finding_categories"]
    del plain["fallback_finding_category"]
    # Without agent-delegation, its specialists may also run inline.
    plain["required_capabilities"] = ["read-diff", "write-result"]
    # A sharing specialist with no title route and every default text, whose shares_files may then be null.
    del plain["specialists"][1]["title_types"], plain["specialists"][1]["inputs"]
    # A specialist that reviews every change at one effort.
    del plain["specialists"][1]["size_effort"]
    # Specialists that may conclude from the diff alone, one of them stating so.
    plain["specialists"][0]["reads_source"] = False
    del plain["specialists"][1]["reads_source"]
    # Specialists whose findings name no code but their anchors, one of them stating so.
    plain["specialists"][0]["cites"] = False
    del plain["specialists"][1]["cites"]
    return entrypoint, [specialists, plain]


def flag_fixtures() -> list[dict[str, Any]]:
    return [
        {
            "schema_version": 3,
            "next_id": 3,
            "flags": [
                {
                    "id": "RF-000001",
                    "status": "open",
                    "created_at": "2026-10-01T09:00:00+00:00",
                    "resolved_at": None,
                    "repository": "example/one",
                    "pull_number": 12,
                    "review_version": 2,
                    "review_sha256": "c" * 64,
                    "finding_id": "F001",
                    "category": "false-positive",
                    "body": "The zero case is handled by the caller.",
                    "resolution": None,
                },
                {
                    "id": "RF-000002",
                    "status": "resolved",
                    "created_at": "2026-10-01T09:00:00+00:00",
                    "resolved_at": "2026-10-03T09:00:00+00:00",
                    "repository": None,
                    "pull_number": None,
                    "review_version": None,
                    "review_sha256": None,
                    "finding_id": None,
                    "category": "missed",
                    "body": "Reviews miss retries.",
                    "resolution": "Accepted in a review-insights decision.",
                },
            ],
        },
        {"schema_version": 3, "next_id": 1, "flags": []},
    ]


def anchored_flags(records: list[ReviewRecord]) -> list[dict[str, Any]]:
    """The store fixture's flags, each naming its review by the hash of the record `records` holds for that
    version, as flag-review-finding writes it, so a re-review's reviewer is given them."""
    hashes = review_hashes(records)
    return [
        {**flag, "review_sha256": hashes[flag["review_version"]]} if flag["review_version"] in hashes else flag
        for flag in flag_fixtures()[0]["flags"]
    ]


LEGACY_INDEX = {
    "schema_version": 1,
    "kind": "legacy-review-index",
    "repository": "example/one",
    "pull_number": 12,
    "reviewed_at": "2025-06-01T09:00:00+00:00",
    "reviewed_head_sha": SHA,
    "verdict": "APPROVED",
    "source_sha256": "f" * 64,
    "source_path": "legacy-review.md",
    "source_file_sha256": "f" * 64,
}


def fixture_pull_fixtures() -> list[dict[str, Any]]:
    thread = {
        "author": "reviewer",
        "path": "app/service.py",
        "line": 2,
        "outdated": False,
        "body": "Is this safe?",
        "url": "https://example.invalid/c/1",
    }
    pull = {
        "schema_version": 1,
        "repository": "example/one",
        "number": 12,
        "title": "Total the items",
        "base_ref": "main",
        "head_ref": "totals",
        "threads": [thread, {**thread, "line": None, "outdated": True}],
    }
    return [
        pull,
        {**pull, "threads": []},
        {**pull, "manifest_path": "review/specialists.json", "body": "## Upgrade note\n\nNone\n"},
        {**pull, "threads": [], "manifest_path": "review/specialists.json", "document_stage": "draft"},
        {**pull, "prior_record": "prior/review-v2.json"},
        {
            **pull,
            "closing_issues": [
                {"number": 4, "state": "OPEN", "title": "Totals", "body": "Totals fail on text."},
                {"number": 9, "state": "CLOSED", "title": "", "body": "", "repository": "example/two"},
                {"number": 5, "state": "OPEN", "title": "", "body": "", "unreadable": True},
            ],
        },
        {
            **pull,
            "check_runs": {
                "total_count": 1,
                "check_runs": [
                    {
                        "id": 7,
                        "name": "Validation",
                        "status": "completed",
                        "conclusion": "failure",
                        "html_url": None,
                        "output": {"title": "1 failed", "summary": "test_total", "annotations_count": 1},
                    }
                ],
                "annotations": {
                    "7": [
                        {
                            "path": "app/service.py",
                            "start_line": 2,
                            "annotation_level": "failure",
                            "title": "test_total",
                            "message": "0 != 6",
                        }
                    ]
                },
            },
        },
    ]


def state_fixtures() -> list[dict[str, Any]]:
    """A state with one repository's advanced watermark and one not yet advanced, and an empty state."""
    advanced = {"merged_since": "2026-03-10", "updated_at": "2026-03-11"}
    return [
        {"schema_version": 1, "repositories": {"example/one": advanced, "example/two": {}}},
        {"schema_version": 1, "repositories": {}},
    ]


def tracker_fixtures() -> list[dict[str, Any]]:
    """A tracker record holding pull requests in two repositories, the reviews of the rows it showed, each with the
    review version that identifies it or none, and the bases of the user's own reviews, each with GitHub's ID for the
    review or none, one holding none, and ones written before records identified reviews beside their commits, held
    the user's reviews, or held any review."""
    return [
        {
            "schema_version": 4,
            "pulls": ["example/one#2", "example/one#3", "Example/Two#5", "example/two#6", "example/two#7"],
            "reviews": {
                "example/one#2": {"state": "stale", "reviewed_head_sha": "a" * 40, "reviewed_version": 2},
                "example/one#3": {"state": "current", "reviewed_head_sha": "b" * 40, "reviewed_version": None},
                "example/two#5": {"state": "missing", "reviewed_head_sha": None, "reviewed_version": None},
            },
            "user_reviews": {
                "example/two#6": {"user_review_sha": "c" * 40, "base_sha": "d" * 40, "user_review_id": "PRR_fixture"},
                "example/two#7": {"user_review_sha": "c" * 40, "base_sha": "d" * 40, "user_review_id": None},
            },
        },
        {"schema_version": 4, "pulls": [], "reviews": {}, "user_reviews": {}},
        {
            "schema_version": 3,
            "pulls": ["example/one#2", "Example/Two#5", "example/two#6"],
            "reviews": {
                "example/one#2": {"state": "stale", "reviewed_head_sha": "a" * 40},
                "example/two#5": {"state": "missing", "reviewed_head_sha": None},
            },
            "user_reviews": {"example/two#6": {"user_review_sha": "c" * 40, "base_sha": "d" * 40}},
        },
        {"schema_version": 3, "pulls": [], "reviews": {}, "user_reviews": {}},
        {
            "schema_version": 2,
            "pulls": ["example/one#2", "Example/Two#5", "example/two#6"],
            "reviews": {
                "example/one#2": {"state": "stale", "reviewed_head_sha": "a" * 40},
                "example/two#5": {"state": "missing", "reviewed_head_sha": None},
            },
        },
        {"schema_version": 2, "pulls": [], "reviews": {}},
        {"schema_version": 1, "pulls": ["example/one#2"]},
    ]


def items_fixtures() -> list[dict[str, Any]]:
    """Tracked items with and without a link, in a built-in status and one of the user's own, after an item that was
    removed, and a file whose every item was."""
    item = {
        "id": "T2",
        "text": "Write the release notes",
        "link": "https://example.com/notes",
        "status": "in progress",
        "added": "2026-12-30T09:30:00Z",
        "changed": "2026-12-31T09:30:00Z",
    }
    blocked = {**item, "id": "T3", "text": "Move the server", "link": None, "status": "blocked"}
    return [
        {"schema_version": 1, "next_id": 4, "items": [item, blocked]},
        {"schema_version": 1, "next_id": 4, "items": []},
    ]


# The guidance the insights fixtures' reviewer was built from, written to a checkout so each file's line takes each
# status: the checklist fits the input, the guide is past its budget, the long file past the file limit, the missing
# file has no copy, and the script is listed by path. The checklist and guide plant a conflict, a duplicate, and a
# reference to a file the reviewer is not given.
INSIGHTS_GUIDANCE = {
    "docs/checklist.md": "- Flag a blocking call inside an async method as MUST_FIX.\n"
    "- Each public API change needs a changelog entry under the Unreleased heading.\n",
    "docs/guide.md": "Flag a blocking call inside an async method as a SUGGESTION.\n\n"
    "Each public API change needs a changelog entry under the Unreleased heading.\n\n"
    "The severity model is in [the severity guide](severity.md).\n",
    "docs/long.md": "Long guidance. " * 80,
    "docs/missing.md": "Never written to the checkout.\n",
    "tools/check.py": "print('check')\n",
}
INSIGHTS_ADAPTER = {
    "name": "repository-reviewer",
    "scope": "repository",
    "source_commit": None,
    "source_hashes": {
        path: hashlib.sha256(text.encode("utf-8")).hexdigest() for path, text in INSIGHTS_GUIDANCE.items()
    },
}
INSIGHTS_REPOSITORY = "example/one"
POLICY = {"request_changes_for": ["MUST_FIX"], "should_fix_threshold": 3}


def _insights_record(
    number: int, version: int, reviewed_at: str, findings: list[dict[str, Any]], archive: Path, **request: Any
) -> None:
    """Commit one review of example/one to `archive`; a re-review carries its prior ledger and dispositions, as
    `finalize` assembles it, so only an initial review's result is validated as an adapter's. The head commit is the
    version's digit unless `head` names one."""
    head = request.pop("head", f"{version:x}" * 40)
    mode = request.pop("mode", "initial")
    result: Any = {**_result(findings, request.pop("dispositions", [])), "pull_number": number, "head_sha": head}
    if mode == "initial":
        result = validate_adapter_result(
            result, expected_repository=INSIGHTS_REPOSITORY, expected_number=number, expected_head_sha=head
        )
    built = build_record(
        {
            "repository": INSIGHTS_REPOSITORY,
            "pull_number": number,
            "pull_url": f"https://github.com/{INSIGHTS_REPOSITORY}/pull/{number}",
            "title": "Fixture",
            "base_ref": "main",
            "base_sha": "a" * 40,
            "head_sha": head,
            "mode": mode,
            "adapter": INSIGHTS_ADAPTER,
            **request,
        },
        result,
        version=version,
        policy=POLICY,
        reviewed_at=reviewed_at,
        prior_ledger=current_ledger(archive, INSIGHTS_REPOSITORY, number) if version > 1 else None,
    )
    commit_record(archive, INSIGHTS_REPOSITORY, number, built, expected_latest_version=version - 1 or None)


def _insights_finding(
    index: int, category: str, *, analyzer: dict[str, str] | None = None, **extra: Any
) -> dict[str, Any]:
    """A finding with its own headline, so each groups apart; one with analyzer coverage has a title."""
    finding = _finding(f"k{index}", "SHOULD_FIX", index + 1, category=category, body=f"Problem {chr(65 + index)} here.")
    if analyzer is not None:
        finding.update(analyzer=analyzer, title=f"Headline {index}")
    return {**finding, **extra}


def _insights_result(
    context: dict[str, Any], sha: str, recommendations: list[dict[str, Any]], **extra: Any
) -> dict[str, Any]:
    """A result `check_result` accepts against `context`: every category, each small one's findings, and every
    custom-candidate rule in one pattern."""
    example = context["refs"][0]
    titles = [item["title"] for item in recommendations]
    return {
        "schema_version": 1,
        "input_sha256": sha,
        "themes": [{"theme": "Time handling", "count": 2, "examples": [example], "areas": ["scheduling"]}],
        "mistakes": [
            {
                "mistake": "Local time where UTC is needed",
                "count": 1,
                "severity": {"SHOULD_FIX": 1},
                "examples": [example],
            }
        ],
        "persistent_patterns": [
            {"pattern": "Unchecked input", "count": 1, "likely_reason": "Owners disagree.", "examples": [example]}
        ],
        "reviewer_effectiveness": {"most_useful": "security", "least_useful": "style", "false_positive_candidates": []},
        "comparison": None,
        "recommendations": recommendations,
        "categories": [
            {
                "category": category,
                "topics": [{"topic": f"{category} topic", "count": 1, "examples": [(refs or [example])[0]]}],
                "assessment": f"What the {category} findings show.",
                "addressed_by": titles[:1],
                "findings": [{"ref": ref, "assessment": "Valid."} for ref in refs or []],
            }
            for category, refs in sorted(context["categories"].items())
        ],
        "custom_rule_patterns": [
            {"pattern": "Retries", "rules": context["custom_rules"], "assessment": "Worth a rule.", "addressed_by": []}
        ]
        if context["custom_rules"]
        else [],
        **extra,
    }


def _synthesized(kind: str, priority: str, title: str, evidence: list[str], **extra: Any) -> dict[str, Any]:
    return {
        "type": kind,
        "priority": priority,
        "target": {"repository": INSIGHTS_REPOSITORY, "path": "docs/guide.md"},
        "title": title,
        "change": "Add the rule.",
        "rationale": "The findings show it.",
        "evidence": evidence,
        "flags": [],
        **extra,
    }


@dataclass
class InsightsRun:
    """A throwaway archive, flag store, and summary root, and the review-insights steps over them."""

    root: Path
    services: Any = None

    def __post_init__(self) -> None:
        self.archive, self.summary = self.root / "archive", self.root / "summary"
        self.flags_path = self.root / "flags" / "flags.json"
        moment = datetime(2026, 2, 3, 9, 30, tzinfo=UTC)
        self.services = review_insights.Services(now=lambda: moment, flags_path=lambda: self.flags_path)

    def report(
        self, start: str, end: str, *, repositories: tuple[str, ...] = (INSIGHTS_REPOSITORY,), **extra: Any
    ) -> Path:
        flags = extra.pop("flags", load_store(self.flags_path)["flags"])
        checkout = self.root / "checkout"
        for path, text in INSIGHTS_GUIDANCE.items():
            if path != "docs/missing.md":
                (checkout / path).parent.mkdir(parents=True, exist_ok=True)
                (checkout / path).write_text(text, encoding="utf-8", newline="\n")
        json_path, _, _ = review_insights.create_report(
            archive_root=self.archive,
            summary_root=self.summary,
            repository_set=extra.pop("repository_set", "primary"),
            repositories=list(repositories),
            start=date.fromisoformat(start),
            end=date.fromisoformat(end),
            flags=flags,
            checkouts={INSIGHTS_REPOSITORY: checkout},
            services=self.services,
        )
        return json_path

    def synthesize(self, json_path: Path, build: Callable[[dict[str, Any], str], dict[str, Any]]) -> Fixture:
        """Record a result `build` makes from the report's context; the fixture judges a copy against that context."""
        synthesis = json.loads(json_path.read_text(encoding="utf-8"))["synthesis"]
        context = json.loads((json_path.parent / review_synthesis.CONTEXT_NAME).read_text(encoding="utf-8"))
        result = build(context, synthesis["input_sha256"])
        Path(synthesis["result"]).write_text(json.dumps(result), encoding="utf-8")
        review_insights.synthesize(json_path, Path(synthesis["result"]), services=self.services)
        sha = synthesis["input_sha256"]
        return Fixture(
            f"synthesis result {json_path.parent.name}",
            result,
            _judge(lambda value: review_synthesis.check_result(value, context, sha)),
        )

    def decide(self, json_path: Path, kind: str, decision: str, note: str | None = None, **match: str) -> None:
        """Decide the first recommendation of `kind` whose fields have the values `match` gives."""
        report = json.loads(json_path.read_text(encoding="utf-8"))
        item = next(
            item
            for item in report["recommendations"]
            if item["kind"] == kind and all(item.get(key) == value for key, value in match.items())
        )
        subject = {
            "category": {"category": item.get("category")},
            "analyzer": {"category": None, "analyzer": (item.get("coverage"), item.get("tool"), item.get("rule"))},
            "synthesized": {"category": None, "synthesized": item.get("title")},
        }[kind]
        review_insights.decide(
            json_path,
            item["id"],
            flags=item["linked_flags"],
            decision=decision,
            note=note,
            services=self.services,
            **subject,
        )


def _keeping_report(run: InsightsRun) -> dict[str, Any]:
    """January's report of a set whose decided review was moved out of the archive, and back after the report."""
    path = run.report("2026-01-01", "2026-01-31", flags=[], repository_set="kept")
    run.decide(path, "category", "accepted", "Add a rule", category="Style")
    run.decide(path, "analyzer", "rejected", coverage="available")
    pull, moved = pull_directory(run.archive, INSIGHTS_REPOSITORY, 7), run.root / "moved"
    pull.rename(moved)
    run.report("2026-01-01", "2026-01-31", flags=[], repository_set="kept")
    moved.rename(pull)
    report: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return report


def insights_fixtures(scratch: Path) -> dict[str, list[Fixture]]:
    """The review-insights report in each synthesis state, upgraded from an older version too, with each synthesis
    input line, context, and result the runs wrote. Written by `create_report`, `synthesize`, and `decide`; only the
    result has a validator."""
    run = InsightsRun(scratch / "insights")
    available = {"coverage": "available", "tool": "StyleCop.Analyzers", "rule": "SA1515"}
    known = {"coverage": "known", "tool": "Roslynator.Analyzers", "rule": "RCS1001"}
    custom = {"coverage": "custom-candidate", "tool": "Roslyn", "rule": "unbounded-retry-loop"}
    _insights_record(5, 1, "2025-12-20T12:00:00+00:00", [_insights_finding(0, "Correctness")], run.archive)
    _insights_record(
        7,
        1,
        "2026-01-15T12:00:00+00:00",
        [
            *(_insights_finding(index, "Correctness") for index in range(6)),
            _insights_finding(6, "Style", analyzer=available),
            _insights_finding(7, "Security", analyzer=known),
            # An analyzer finding without a headline: its evidence has a null title.
            {**_insights_finding(9, "Security"), "analyzer": known},
            _insights_finding(8, "Reliability", analyzer=custom),
        ],
        run.archive,
    )
    _insights_record(
        7,
        2,
        "2026-01-20T12:00:00+00:00",
        [],
        run.archive,
        mode="re-review",
        dispositions=[_disposition("v1:F001", "addressed"), _disposition("v1:F002", "still_present")],
    )
    # A pull request whose two reviews of one head disagree: a headline at two severities from two reviewers at
    # nearly one line, a finding repeated at a lower severity, and a verdict the re-review changes.
    _insights_record(
        8,
        1,
        "2026-01-21T12:00:00+00:00",
        [
            _finding("s1", "MUST_FIX", 20, category="Concurrency", title="Unguarded state", source="security"),
            _finding("s2", "SUGGESTION", 21, category="Concurrency", title="Unguarded state", source="style"),
            _finding("s3", "SHOULD_FIX", 40, category="Concurrency", title="Retry without backoff", source="security"),
        ],
        run.archive,
        head="8" * 40,
    )
    _insights_record(
        8,
        2,
        "2026-01-22T12:00:00+00:00",
        [_finding("s4", "SUGGESTION", 40, category="Concurrency", title="Retry", source="security", repeats="v1:F003")],
        run.archive,
        mode="re-review",
        head="8" * 40,
        dispositions=[_disposition("v1:F001", "addressed"), _disposition("v1:F003", "still_present")],
    )
    linked = add_flag(
        run.flags_path,
        category="noise",
        body="Asked for a check the caller makes.",
        repository=INSIGHTS_REPOSITORY,
        pull_number=7,
        review_version=1,
        finding_id="F007",
        review_sha256=review_hashes(pull_records(run.archive, INSIGHTS_REPOSITORY, 7))[1],
    )["id"]
    pull_only = add_flag(
        run.flags_path, category="missed", body="Missed a retry.", repository=INSIGHTS_REPOSITORY, pull_number=7
    )["id"]
    add_flag(run.flags_path, category="heuristic", body="Prefer analyzers.")
    with (
        mock.patch.object(review_synthesis, "GROUPS_IN_FULL", 3),
        mock.patch.object(review_guidance, "FILE_CHARS", 1000),
        mock.patch.object(review_guidance, "TOTAL_CHARS", len(INSIGHTS_GUIDANCE["docs/checklist.md"]) + 1),
    ):
        # A budget of one pair stops December's overlap search, so its input holds the line that says so.
        with mock.patch.object(review_guidance, "CANDIDATE_BUDGET", 1):
            december = run.report("2025-12-01", "2025-12-31")
        december_result = run.synthesize(
            december,
            lambda context, sha: _insights_result(
                context, sha, [_synthesized("strengthen-rule", "high", "Name the timezone", context["refs"][:1])]
            ),
        )
        run.decide(december, "synthesized", "rejected", "Covered elsewhere")
        january = run.report("2026-01-01", "2026-01-31")
        pending_input = (january.parent / review_synthesis.INPUT_NAME).read_text(encoding="utf-8")

        def january_result(context: dict[str, Any], sha: str) -> dict[str, Any]:
            refs = context["refs"]
            analyzer_target = {"analyzer": {**custom, "rule": "retry-without-backoff"}}
            recommendations = [
                _synthesized("strengthen-rule", "high", "Strengthen the rule", refs[:1]),
                _synthesized("new-rule", "medium", "Add a rule", [], flags=[pull_only]),
                _synthesized("remove-rule", "low", "Remove a rule", refs[:1]),
                _synthesized("stop-flagging", "low", "Stop flagging", refs[:1]),
                _synthesized(
                    "start-flagging",
                    "medium",
                    "Start flagging",
                    refs[:1],
                    target={"repository": INSIGHTS_REPOSITORY, "path": None},
                ),
                _synthesized("new-analyzer", "high", "Adopt a rule", refs[:1], target=analyzer_target),
                _synthesized("flagged", "low", "Answer the flag", [], flags=[linked]),
                _synthesized(
                    "consolidate",
                    "high",
                    "Merge the blocking-call rules",
                    refs[:1],
                    target={"repository": INSIGHTS_REPOSITORY, "path": "docs/guide.md", "merge": ["docs/checklist.md"]},
                ),
                _synthesized(
                    "move-to-script",
                    "medium",
                    "Scan for blocking calls",
                    refs[:1],
                    target={"repository": INSIGHTS_REPOSITORY, "path": "tools/check.py"},
                ),
            ]
            comparison = {
                "persistent": ["Time handling"],
                "new": [],
                "resolved": [],
                "previous_recommendations": [
                    {"id": context["previous_recommendations"][0], "assessment": "Findings continued."}
                ],
            }
            return _insights_result(context, sha, recommendations, comparison=comparison)

        january_fixture = run.synthesize(january, january_result)
        run.decide(january, "category", "accepted", "Add a rule", category="Style")
        run.decide(january, "analyzer", "deferred")
        candidates = review_insights.custom_candidates(json.loads(january.read_text(encoding="utf-8")))
        review_insights.decide_custom(
            january, [], "rejected", rules=[item["id"] for item in candidates], services=run.services
        )
        complete = json.loads(january.read_text(encoding="utf-8"))
        add_flag(run.flags_path, category="later", body="A new observation.", repository=INSIGHTS_REPOSITORY)
        run.report("2026-01-01", "2026-01-31")
    superseded = json.loads(january.read_text(encoding="utf-8"))
    skipped = run.report("2025-06-01", "2025-06-30", flags=[], repository_set="quiet")
    # A version 5 report, read and written back by a decision: its outcome counts are null and it has no synthesis.
    older = json.loads(december.read_text(encoding="utf-8"))
    older["schema_version"] = 5
    del older["synthesis"], older["next_recommendation_number"], older["not_raised"], older["missing_records"]
    older["recommendations"] = [item for item in older["recommendations"] if item["kind"] != "synthesized"]
    for item in older["recommendations"]:
        for row in item["reviewers"]:
            del row["addressed"], row["still_present"]
    upgraded_path = run.summary / "upgraded" / "insights.json"
    upgraded_path.parent.mkdir(parents=True)
    upgraded_path.write_text(json.dumps(older), encoding="utf-8")
    run.decide(upgraded_path, "category", "deferred")
    reports = {
        "december report": json.loads(december.read_text(encoding="utf-8")),
        "complete report": complete,
        "superseding report": superseded,
        "keeping report": _keeping_report(run),
        "skipped report": json.loads(skipped.read_text(encoding="utf-8")),
        "upgraded report": json.loads(upgraded_path.read_text(encoding="utf-8")),
    }
    lines: dict[str, list[Fixture]] = {}
    for name, text in (
        ("december input", (december.parent / review_synthesis.INPUT_NAME).read_text(encoding="utf-8")),
        ("january input", pending_input),
    ):
        for index, line in enumerate(text.splitlines()):
            value = json.loads(line)
            lines.setdefault(f"synthesis-input:{value['kind']}", []).append(
                Fixture(f"{name} line {index}", value, None)
            )
    contexts = [
        Fixture(
            f"{name} context",
            json.loads((path.parent / review_synthesis.CONTEXT_NAME).read_text(encoding="utf-8")),
            None,
        )
        for name, path in (("december", december), ("january", january))
    ]
    return {
        "insights": [Fixture(name, value, None) for name, value in reports.items()],
        **lines,
        "synthesis-context": contexts,
        "synthesis-result": [december_result, january_fixture],
    }


def specialist_fixtures(scratch: Path) -> list[Fixture]:
    """A re-review role's result under declared finding categories, with review comments, every severity spelling,
    each analyzer coverage, and a repeat of each kind; and an initial review role's result with neither categories
    nor comments. Each is judged by writing it to its role's result file and loading it as `check` does."""
    added = {"src/app.py": {str(line): f"line {line}" for line in range(1, 7)}}
    common = {"files": ["src/app.py"], "dispositions_only": False, "category": "App"}
    rereview = {
        **common,
        "id": "app-review",
        "result_file": str(scratch / "app-review.json"),
        "prior_ids": ["v1:F001"],
        "prior_severities": {"v1:F001": "MUST_FIX"},
        "comment_ids": ["C1"],
        "finding_categories": ["Correctness", "Style"],
        "ci_ids": ["K1", "K2"],
        "cites": True,
    }
    initial = {
        **common,
        "id": "generic-review",
        "result_file": str(scratch / "generic-review.json"),
        "prior_ids": [],
        "comment_ids": [],
        "entries": {
            "found": 3,
            "given": [{"id": f"E{n}", "path": "src/app.py", "line": n, "name": f"function f{n}"} for n in (1, 2, 3)],
            "not_given": [],
        },
    }

    source = CitedSource(root=scratch, checkout=None, repository="example/one", commit=SHA, staging=scratch)

    def judge(role: dict[str, Any]) -> Accepts:
        def accepts(value: Any) -> bool:
            Path(role["result_file"]).write_text(json.dumps(value), encoding="utf-8")
            # The snapshot holds the one file a note names, without a run to hold it.
            with mock.patch.object(review_specialists, "cited_file", return_value=b"one\ntwo\n"):
                try:
                    load_role_result(role, added, ["ruff"], cited_source=source)
                except ValueError:
                    return False
            return True

        return accepts

    def finding(line: int, severity: str, **extra: Any) -> dict[str, Any]:
        return {"path": "src/app.py", "line": line, "severity": severity, "title": f"Defect {line}", **extra}

    def citing(line: int, severity: str, **extra: Any) -> dict[str, Any]:
        """A finding of the re-review role, whose manifest sets cites: it cites its own added line, which check quotes
        from the diff, so no snapshot is read."""
        return finding(line, severity, cited={"path": "src/app.py", "line": line}, **extra)

    rereview_result = {
        "model": "claude-opus-5-5",
        "summary": "Two defects, one carried from v1.",
        "findings": [
            citing(
                1,
                "MUST_FIX",
                category="Correctness",
                body="Divides by zero.",
                analyzer={"coverage": "available", "tool": "Ruff", "rule": "B008"},
            ),
            citing(
                2,
                "SHOULD FIX",
                category="style",
                body="The same division.",
                repeats=0,
                analyzer={"coverage": "known", "tool": "pylint", "rule": "W0102"},
            ),
            citing(
                3,
                "SUGGESTION",
                category="Style",
                body="Still the v1 problem.",
                repeats="v1:F001",
                analyzer={"coverage": "custom-candidate", "tool": "ruff", "rule": "unchecked-divisor"},
            ),
            citing(4, "MUST FIX", category="Correctness", body="Leaks a handle."),
            citing(5, "SHOULD_FIX", category="Correctness", body="Ignores the result."),
        ],
        "prior_dispositions": [
            {"finding_id": "v1:F001", "disposition": "still_present", "rationale": "Line 3 still divides."}
        ],
        "comment_dispositions": [{"comment_id": "C1", "disposition": "addressed", "rationale": "Now guarded."}],
        "ci_dispositions": [
            {"check_id": "K1", "disposition": "reported", "finding": 0},
            {"check_id": "K2", "disposition": "unrelated", "rationale": "A timeout in a job these files do not touch."},
        ],
    }
    initial_result = {
        "model": "unknown",
        "summary": "One defect.",
        "findings": [finding(6, "SUGGESTION", body="Unused import.")],
        "noted": [{"path": "src/other.py", "line": 2, "note": "The sibling divides by zero too."}],
        "answers": [
            {"entry": "E1", "answer": "reported", "finding": 0},
            {"entry": "E2", "answer": "clear", "reason": "test_app.py covers it."},
            {"entry": "E3", "answer": "unreported", "reason": "No added line."},
        ],
        "prior_dispositions": [],
    }
    return [
        Fixture("re-review specialist result", rereview_result, judge(rereview)),
        Fixture("initial specialist result", initial_result, judge(initial)),
    ]


def language_map_fixtures() -> list[dict[str, Any]]:
    """The suite's own language map, and a configured folder's whose language leaves out `exclude`."""
    shipped = json.loads((review_languages.SUITE_LANGUAGES / review_languages.LANGUAGE_MAP).read_text(encoding="utf-8"))
    added = {"schema_version": 1, "languages": {"sql": {"guidance": "sql.md", "include": ["\\.sql$"]}}}
    return [shipped, added]


def language_map_accepts(scratch: Path) -> Callable[[Any], bool]:
    """Whether `read_languages` takes a map, written into a folder of its own beside a guidance file for each name
    it gives in the form a guidance file's name takes, so only the map's shape decides."""

    def accepts(value: Any) -> bool:
        with tempfile.TemporaryDirectory(dir=scratch) as temporary:
            folder = Path(temporary)
            (folder / review_languages.LANGUAGE_MAP).write_text(json.dumps(value), encoding="utf-8")
            entries = value.get("languages") if isinstance(value, dict) else None
            for entry in entries.values() if isinstance(entries, dict) else ():
                name = entry.get("guidance") if isinstance(entry, dict) else None
                if isinstance(name, str) and review_languages.GUIDANCE_NAME.fullmatch(name):
                    (folder / name).write_text("Guidance\n", encoding="utf-8")
            try:
                review_languages.read_languages(folder, review_languages.PRIVATE_PREFIX)
            except ValueError:
                return False
            return True

    return accepts


def legacy_accepts(scratch: Path) -> Callable[[Any], bool]:
    def accepts(value: Any) -> bool:
        with tempfile.TemporaryDirectory(dir=scratch) as temporary:
            folder = Path(temporary) / "example" / "one" / "pulls" / "12"
            folder.mkdir(parents=True)
            (folder / "legacy-review.json").write_text(json.dumps(value), encoding="utf-8")
            return legacy_index(Path(temporary), "example/one", 12) is not None

    return accepts


def request_fixtures(scratch: Path, prior: list[CarriedFinding]) -> list[AdapterRequest]:
    """Requests as `build_adapter_request` writes them: one with a head branch, prior findings, review comments, a
    changed file the snapshot could not hold, and a changed binary of a type the review does not read, with the facts
    `prepare` gathers about it, and one with none of them; and one whose binary was renamed and whose search could not
    finish, beside two it added, one no commit deleted earlier and one whose earlier deletion went unanswered."""
    diff = scratch / "diff.patch"
    diff.write_text(
        "diff --git a/src/file.cs b/src/file.cs\ndiff --git a/assets/large.txt b/assets/large.txt\n"
        "diff --git a/assets/setup.msi b/assets/setup.msi\n",
        encoding="utf-8",
    )
    snapshot = {"excluded_paths": {"assets/large.txt": "file-size-limit", "assets/setup.msi": "binary"}}
    common: dict[str, Any] = {
        "repository": "example/one",
        "pull_number": 12,
        "base_ref": "main",
        "base_sha": "a" * 40,
        "head_sha": SHA,
        "title": "Improve behavior",
        "url": URL,
        "diff_path": diff,
        "source_snapshot_root": scratch / "snapshot",
    }
    body = scratch / "pull-request-body.md"
    body.write_text("## Upgrade note\n\nNone\n", encoding="utf-8")
    closing = scratch / "closing-issues.json"
    closing.write_text("{}", encoding="utf-8")
    with mock.patch.object(review_runtime, "verify_source_snapshot", return_value=snapshot):
        full = build_adapter_request(
            mode="re-review",
            prior_findings=prior,
            github_comments=COMMENTS,
            head_ref="feature/boundary",
            body=(body, 22),
            closing_issues=(closing, CLOSING_ISSUES),
            **common,
        )
    full["pull_request"]["ci"] = {"file": str(scratch / "ci-results.json"), **CI_FAILING}
    # The leads as prepare's _write_request adds them, gathered by the pipeline's own code.
    gate = (
        "diff --git a/src/file.cs b/src/file.cs\n--- a/src/file.cs\n+++ b/src/file.cs\n"
        "@@ -4,2 +4,3 @@ public bool CanCancel(Order order)\n     var open = order.IsOpen;\n"
        "+    if (late) return false;\n"
        "     return open;\n"
    )
    full["shared_path_leads"] = review_shared_paths.gather(
        {"src/file.cs": gate, "src/other.cs": gate.replace("src/file.cs", "src/other.cs")},
        new_files=(),
        reviewed=None,
        search=lambda _pattern: ([("src/api.cs", "88", "gate.CanCancel(order)")], False),
    )
    full["shared_path_leads"]["unchecked"] = ["src/late.cs"]
    # The facts as prepare's _write_request adds them beside unreviewed_files, gathered by the pipeline's own code.
    added = "diff --git a/assets/setup.msi b/assets/setup.msi\nnew file mode 100644\nBinary files differ\n"
    full["coverage"]["binary_facts"] = review_binaries.gather(
        full["coverage"]["unreviewed_files"],
        {"assets/setup.msi": added},
        search=lambda _pattern: ([("installer/Product.wxs", "4", "<File Source='setup.msi' />")], False),
        deletions=lambda paths: {path: review_binaries.Deletion("yes", "c" * 40) for path in paths},
    )
    renamed = copy.deepcopy(full)
    renamed["coverage"]["unreviewed_files"] = {
        "assets/tool.msi": ".msi",
        "assets/new.msi": ".msi",
        "assets/x.msi": ".msi",
    }

    def unfinished(_pattern: str) -> tuple[list[tuple[str, str, str]], bool]:
        raise review_binaries.SearchError("the search timed out")

    renamed["coverage"]["binary_facts"] = review_binaries.gather(
        renamed["coverage"]["unreviewed_files"],
        {
            "assets/tool.msi": "diff --git a/assets/setup.msi b/assets/tool.msi\nrename from assets/setup.msi\n",
            "assets/new.msi": added.replace("setup", "new"),
            "assets/x.msi": added.replace("setup", "x"),
        },
        search=unfinished,
        deletions=lambda _paths: {"assets/new.msi": review_binaries.Deletion("no", "")},
    )
    with mock.patch.object(review_runtime, "verify_source_snapshot", return_value={"excluded_paths": {}}):
        plain = build_adapter_request(mode="initial", **common)
    # The same request under each other state of the head's check runs, which prepare names beside the file.
    stated = []
    for ci in (CI_UNREAD, CI_PASSING, CI_PENDING, CI_NONE):
        request = copy.deepcopy(plain)
        request["pull_request"]["ci"] = {"file": str(scratch / "ci-results.json"), **ci}
        stated.append(request)
    return [full, plain, renamed, *stated]


def condition_entry_fixtures(scratch: Path) -> list[Fixture]:
    """Two items of the list a condition's script writes, each judged by reading a list of it alone as `prepare`
    does."""
    file = scratch / "condition.entries.json"

    def read(value: Any) -> None:
        file.write_text(json.dumps([value]), encoding="utf-8")
        read_entries(file, {"src/app.py"}, READ, "condition-entries")

    return [
        Fixture(
            "a definition's entry",
            {"path": "src/app.py", "line": 4, "name": "function total", "text": "UNTESTED src/app.py:4 total"},
            _judge(read),
        ),
        Fixture("a whole file's entry", {"path": "src/app.py", "line": None, "name": "the whole file"}, _judge(read)),
    ]


def reviewer_entries(finding: str) -> list[dict[str, Any]]:
    """What a result and a record hold of one reviewer's entries, one of each answer, `finding` the one reported."""
    answer = {"path": "src/app.py", "line": 4, "name": "function total"}
    return [
        {
            "reviewer": "app-review",
            "found": 4,
            "not_given": ["src/app.py:90 function last"],
            "answers": [
                {**answer, "entry": "E1", "answer": "reported", "finding": finding},
                {**answer, "entry": "E2", "answer": "clear", "reason": "test_app.py covers it."},
                {**answer, "entry": "E3", "line": None, "answer": "unreported", "reason": "No added line."},
            ],
        }
    ]


def adapter_fixtures() -> list[Fixture]:
    published = json.loads((REFERENCES / "fixtures" / "adapter-result.json").read_text(encoding="utf-8"))
    prior = [{"id": "v1:F001", "severity": "MUST_FIX"}, {"id": "v1:F002", "severity": "SHOULD_FIX"}]
    full = _result(
        [
            _finding(
                "a",
                "MUST_FIX",
                10,
                title="Zero is not handled",
                analyzer={"coverage": "custom-candidate", "tool": "Roslyn", "rule": "unchecked-zero"},
            ),
            _finding(
                "b",
                "SHOULD_FIX",
                20,
                repeats="a",
                analyzer={"coverage": "known", "tool": "Roslynator.Analyzers", "rule": "RCS1001"},
                cited={"path": "src/other.cs", "line": 40, "end_line": 42},
            ),
            _finding(
                "c",
                "SUGGESTION",
                30,
                repeats="v1:F001",
                analyzer={"coverage": "available", "tool": "StyleCop.Analyzers", "rule": "SA1515"},
            ),
        ],
        [_disposition("v1:F001", "still_present"), _disposition("v1:F002", "addressed")],
        comment_dispositions=[_disposition("C1", "partially_addressed", "comment_id")],
        ci_dispositions=[
            {"check": "K1", "reviewer": "app-review", "disposition": "reported", "finding": "a"},
            {"check": "K1", "reviewer": "generic-review", "disposition": "unrelated", "rationale": "Not these files."},
        ],
        noted=[
            {
                "path": "src/retry.cs",
                "line": 9,
                "note": "The timeout is never read.",
                "evidence": "src/retry.cs:9 holds: var timeout = 5;",
                "source": "generic-review",
            }
        ],
        entries=reviewer_entries("a"),
        usage={"input_tokens": 1200, "output_tokens": 300},
    )

    def judge(repository: str, number: int, prior_findings: list[dict[str, Any]], comments: list[str]) -> Accepts:
        # A result is judged against the request it answers: one for its own repository, pull request, and head, when
        # each is of the kind a request holds, so a probe of those fields meets the validator's reading of them.
        def validate(value: Any) -> Any:
            echoed = value if isinstance(value, dict) else {}
            given = (echoed.get("repository"), echoed.get("pull_number"), echoed.get("head_sha"))
            return validate_adapter_result(
                value,
                expected_repository=given[0] if isinstance(given[0], str) else repository,
                expected_number=given[1] if type(given[1]) is int else number,
                expected_head_sha=given[2] if isinstance(given[2], str) else SHA,
                prior_ids=[item["id"] for item in prior_findings],
                comment_ids=comments,
                prior_severities={item["id"]: item["severity"] for item in prior_findings},
            )

        return _judge(validate)

    return [
        Fixture("published adapter-result.json", published, judge("example/example-repository", 17, [], [])),
        Fixture("re-review result", full, judge("example/one", 12, prior, ["C1"])),
    ]


def report_shape(tables: list[Table]) -> str:
    """A digest of what the tables say of the insights report's fields: each path under `insights` with its rows'
    names, types, Required values, and listed values. Wording is left out, so only a change of shape changes it."""
    shape = {
        path: sorted(
            [row.name, sorted(row.types) if row.types is not None else "any", row.required, row.partner, row.values]
            for row in table.rows.values()
        )
        for table in tables
        for path in table.paths
        if path.split(".")[0] == "insights"
    }
    return hashlib.sha256(json.dumps(shape, sort_keys=True).encode("utf-8")).hexdigest()


# The report's shape at each schema version since its tables were written. A change to the tables' fields changes the
# digest: raise review_insights.SCHEMA_VERSION, add the upgrade step from the version before, and add the new
# version's digest here, keeping the earlier ones.
REPORT_SHAPES = {
    8: "3a9bce3e9fde46c775a13037c77f33d0c52f9c244dfd33fc9b5cdba9496a9458",
    9: "bc23f98e2fa475533c57e0293cd126bbd8c14f9e0999936e95b01cbd2f0156d7",
    10: "5096e773690ad35a23ff39d7a85e074f6491ac6f5164d891baf78637b34b3898",
    11: "020dd7537a6ee5b0f84923941ad8d4b6d9547f6a52339ef6ca07f5f5bb5425f7",
}


def schema_tables(schema: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Each object the adapter result schema describes, with its path."""
    findings = schema["properties"]["findings"]["items"]
    return [
        ("adapter-result", schema),
        ("adapter-result.findings[]", findings),
        ("adapter-result.findings[].analyzer", findings["properties"]["analyzer"]),
        ("adapter-result.findings[].cited", findings["properties"]["cited"]),
        ("adapter-result.prior_dispositions[]", schema["properties"]["prior_dispositions"]["items"]),
        ("adapter-result.comment_dispositions[]", schema["properties"]["comment_dispositions"]["items"]),
        ("adapter-result.ci_dispositions[]", schema["properties"]["ci_dispositions"]["items"]),
        ("adapter-result.noted[]", schema["properties"]["noted"]["items"]),
        ("adapter-result.entries[]", schema["properties"]["entries"]["items"]),
        (
            "adapter-result.entries[].answers[]",
            schema["properties"]["entries"]["items"]["properties"]["answers"]["items"],
        ),
    ]


def schema_rows(described: dict[str, Any]) -> dict[str, Row]:
    """The schema's properties as rows: its required list, and each property's type, const, or enum."""
    rows = {}
    for name, prop in described["properties"].items():
        values = tuple(prop["enum"]) if "enum" in prop else ((prop["const"],) if "const" in prop else None)
        declared = prop.get("type")
        if declared is not None:
            types = frozenset([declared] if isinstance(declared, str) else declared)
        elif values is not None:
            types = frozenset(json_type(value) for value in values)
        else:
            types = None
        rows[name] = Row(name, types, "yes" if name in described.get("required", ()) else "no", None, values, "")
    return rows


# String and integer values to probe each adapter-result field with: blank, padded, multi-line, and long strings,
# digests of each length, repository identities, paths that leave or stay in the repository, comment IDs, analyzer
# names and rules, and integers around a minimum.
STRING_PROBES = (
    "",
    " ",
    "\t\n",
    "x",
    " x",
    "x ",
    "a\nb",
    "a" * 60,
    "a" * 61,
    "a" * 100,
    "a" * 101,
    "a" * 120,
    "a" * 121,
    "a" * 200,
    "a" * 201,
    "a" * 300,
    "a" * 301,
    "b" * 40,
    "b" * 50,
    "b" * 64,
    "B" * 40,
    "owner/name",
    "Owner/Name.js",
    "-owner/name",
    "owner/name/more",
    # GitHub's name rule, which review_config.REPOSITORY holds: a name may start with any of its characters, as an
    # organization's `.github` does, but is never made only of dots.
    "owner/.github",
    "owner/_name",
    "owner/-name",
    "owner/...",
    "owner/.",
    "owner/..",
    "owner/....",
    "owner/a..",
    # The owner is a GitHub login, which github_logins reads, or review_config.LOCAL_OWNER.
    "a.b/name",
    "a_b_c/name",
    "a--b/name",
    "a-/name",
    "a_b/name",
    "o" * 39 + "/name",
    "o" * 40 + "/name",
    "review-document.local/name",
    "review-document.locals/name",
    "src/a.cs",
    "src/..x/a.cs",
    "../a.cs",
    "src/../a.cs",
    "src/..",
    "/a.cs",
    "src\\a.cs",
    "C:a.cs",
    # What a diff header may not name, which a cited path may not either: an empty or `.` segment, and a character
    # that breaks the line a report, a prompt, or a comment gives it.
    "src//a.cs",
    "src/",
    "src/./a.cs",
    "./a.cs",
    "a\x00b",
    "a\x7fb",
    "a\u2028b",
    "C1",
    "C0",
    "C12",
    "kebab-rule",
    "Kebab-Rule",
    "a b",
    "a`b",
    "a|b",
    "<a>",
    # Where ECMA-262 and Python part: U+FEFF is ECMA whitespace but not Python's, U+001C to U+001F and U+0085 are
    # Python's but not ECMA's, and U+001C to U+001E and U+0085 end a line for Python but not for ECMA's `.`.
    "﻿",
    "\x1c",
    "\x1f",
    "\x85",
    "a\x1cb",
    "a\x1fb",
    "a\x85b",
    "﻿x",
    "x﻿",
)


def engine_dependent_constructs(pattern: str) -> list[str]:
    """The constructs in a schema pattern whose meaning ECMA-262 and Python's `re` do not share, so the suite's
    evaluation in Python would not show how a JSON Schema validator reads them: the class escapes `\\s`, `\\S`, `\\w`,
    `\\W`, `\\d`, `\\D`, `\\b`, and `\\B`, and `.` outside a class. `[\\s\\S]`, any character in both, is the one
    exception."""
    found: list[str] = []
    text, index, in_class = pattern.replace(r"[\s\S]", ""), 0, False
    while index < len(text):
        character = text[index]
        if character == "\\":
            escaped = text[index + 1 : index + 2]
            if escaped and escaped in "sSwWdDbB":
                found.append(f"\\{escaped}")
            index += 2
            continue
        if character == "[" and not in_class:
            in_class = True
        elif character == "]" and in_class:
            in_class = False
        elif character == "." and not in_class:
            found.append(".")
        index += 1
    return found


INTEGER_PROBES = (-1, 0, 1, 2)
# The adapter-result fields the validator checks against the request. The judge answers each probe with a request of
# the probe's own value, so the schema and the validator still meet on every other reading of these fields.
REQUEST_CHECKED = frozenset({"repository", "pull_number", "head_sha"})
# The adapter-result fields the validator also checks against the request or the other findings, each of which says
# so in its description: those above must be the request's, a candidate key must be unique, a repeats must name a
# finding, a disposition must answer one of the request's prior findings or comments, the finding of a CI
# disposition or an answer must name one of the result, a cited range's last line must be no earlier than its first, and
# a reviewer's entries found must be no fewer than those its answers and names account for.
CROSS_CHECKED = REQUEST_CHECKED | {
    "candidate_key",
    "repeats",
    "finding_id",
    "comment_id",
    "finding",
    "end_line",
    "found",
}


def schema_accepts(described: dict[str, Any], name: str, target: dict[str, Any], value: Any) -> bool:
    """Whether the schema of the object `described` accepts `value` as its field `name` in `target`, by the property's
    type, listed values, and string and number constraints, and its `then` when the object meets its `if`."""
    constraints = [described["properties"][name]]
    condition = described.get("if", {}).get("properties", {})
    changed = {**target, name: value}
    if "then" in described and all(
        "const" not in each or changed.get(key, each["const"]) == each["const"] for key, each in condition.items()
    ):
        constraints.append(described["then"]["properties"].get(name, {}))
    return all(_meets(constraint, value) for constraint in constraints)


def _meets(constraint: dict[str, Any], value: Any) -> bool:
    declared = constraint.get("type")
    if declared is not None and json_type(value) not in ([declared] if isinstance(declared, str) else declared):
        return False
    if "const" in constraint and value != constraint["const"]:
        return False
    if "enum" in constraint and value not in constraint["enum"]:
        return False
    if isinstance(value, str):
        if len(value) < constraint.get("minLength", 0) or len(value) > constraint.get("maxLength", len(value)):
            return False
        # The schema's patterns are ECMA-262, where `$` without the multiline flag is only the end of the string. They
        # hold no construct whose meaning Python's `re` reads otherwise (engine_dependent_constructs), so `re` reads
        # them as ECMA-262 does.
        if "pattern" in constraint and re.search(re.sub(r"(?<!\\)\$", r"\\Z", constraint["pattern"]), value) is None:
            return False
    return json_type(value) != "integer" or value >= constraint.get("minimum", value)


def schema_constraint_problems(path: str, described: dict[str, Any], found: list[Instance]) -> list[str]:
    """Where the schema of the object at `path` and the validator disagree on a probe of a string or integer field."""
    problems: list[str] = []
    for name, prop in described["properties"].items():
        kind = prop.get("type")
        probes = {"string": STRING_PROBES, "integer": INTEGER_PROBES}.get(kind, ()) if isinstance(kind, str) else ()
        if not probes or "enum" in prop or "const" in prop:
            continue
        if name in CROSS_CHECKED and "description" not in prop:
            problems.append(f"{path}: {name} is checked further by the validator, but its description does not say so")
        for item in found:
            if item.fixture.accepts is None or name not in item.object:
                continue
            for probe in probes:
                by_schema = schema_accepts(described, name, item.object, probe)
                by_validator = item.accepts(_set(name, probe))
                where = f"{path}: {name} {probe!r} in {item.fixture.name}"
                if by_validator and not by_schema:
                    problems.append(f"{where} is accepted by the validator but refused by the schema")
                elif by_schema and not by_validator and name not in CROSS_CHECKED - REQUEST_CHECKED:
                    problems.append(f"{where} is accepted by the schema but refused by the validator")
    return problems


class FormatContractTest(unittest.TestCase):
    scratch: tempfile.TemporaryDirectory[str]
    fixtures: ClassVar[dict[str, list[Fixture]]]

    @classmethod
    @override
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.scratch = tempfile.TemporaryDirectory()
        scratch = Path(cls.scratch.name)
        # The synthesis runs the fixtures stage are made in the temporary directory, so they go with the scratch folder.
        cls.enterClassContext(mock.patch.object(tempfile, "tempdir", cls.scratch.name))
        records = record_fixtures()
        entrypoint, specialists = manifest_fixtures()
        record = _judge(validate_record)
        manifest = _judge(validate_adapter_manifest)
        config = _judge(validate_config)
        flags = _judge(validate_store)
        cls.fixtures = {
            "config": [Fixture(f"config {index}", value, config) for index, value in enumerate(config_fixtures())],
            "entrypoint-manifest": [Fixture("entrypoint manifest", entrypoint, manifest)],
            "specialists-manifest": [
                Fixture(f"specialists manifest {index}", value, manifest) for index, value in enumerate(specialists)
            ],
            "request": [
                Fixture(f"request {index}", value, None)
                for index, value in enumerate(
                    request_fixtures(scratch, carried_findings(records[:2], anchored_flags(records[:2])))
                )
            ],
            "record": [
                Fixture(name, value, record)
                for name, value in zip(
                    (
                        "initial record",
                        "re-review record",
                        "re-review record from a reviewer root",
                        "uncompared re-review record",
                        "older record",
                        "re-review record a flag set findings aside for",
                    ),
                    records,
                    strict=True,
                )
            ],
            "flag-store": [Fixture(f"flag store {index}", value, flags) for index, value in enumerate(flag_fixtures())],
            "state": [
                Fixture(f"state {index}", value, _judge(validate_state)) for index, value in enumerate(state_fixtures())
            ],
            "tracker": [
                Fixture(f"tracker {index}", value, _judge(validate_tracker_record))
                for index, value in enumerate(tracker_fixtures())
            ],
            "items": [
                Fixture(f"items {index}", value, _judge(validate_items_file))
                for index, value in enumerate(items_fixtures())
            ],
            "condition-entry": condition_entry_fixtures(scratch),
            "specialist-result": specialist_fixtures(scratch),
            "legacy-index": [Fixture("legacy index", LEGACY_INDEX, legacy_accepts(scratch))],
            "language-map": [
                Fixture(f"language map {index}", value, language_map_accepts(scratch))
                for index, value in enumerate(language_map_fixtures())
            ],
            "fixture-pull": [
                Fixture(f"fixture pull {index}", value, _judge(validate_fixture_pull))
                for index, value in enumerate(fixture_pull_fixtures())
            ],
            "adapter-result": adapter_fixtures(),
            **insights_fixtures(scratch),
        }

    @classmethod
    @override
    def tearDownClass(cls) -> None:
        cls.scratch.cleanup()

    @property
    def tables(self) -> list[Table]:
        return parse_tables(CONTRACT.read_text(encoding="utf-8"))

    def test_the_synthesis_runs_the_fixtures_stage_go_with_the_scratch_folder(self) -> None:
        self.assertEqual(2, len(list(Path(self.scratch.name).glob("code-review-run-*"))))

    def test_fixtures_are_valid(self) -> None:
        for fixtures in self.fixtures.values():
            for fixture in fixtures:
                with self.subTest(fixture=fixture.name):
                    self.assertTrue(fixture.accepts is None or fixture.accepts(copy.deepcopy(fixture.value)))

    def test_every_table_agrees_with_its_validator(self) -> None:
        self.assertTrue(self.tables, "docs/code-review-operations-contract.md has no format tables")
        for table in self.tables:
            with self.subTest(table=table.heading):
                unknown = [path for path in table.paths if path.split(".")[0] not in self.fixtures]
                self.assertEqual([], unknown, "a table heading names a format this suite does not know")
                self.assertEqual([], check_table(table.heading, table.rows, instances(table.paths, self.fixtures)))

    def test_the_contract_lists_the_shipped_unreviewed_suffixes(self) -> None:
        text = CONTRACT.read_text(encoding="utf-8")
        listing = re.search(r"The suite ships these suffixes(.*?)The suffix decides", text, re.DOTALL)
        self.assertIsNotNone(listing, "the contract no longer lists the shipped suffixes")
        listed = re.findall(r"`(\.[^`]+)`", listing.group(1) if listing else "")
        self.assertEqual(len(listed), len(set(listed)), "a suffix is listed twice")
        self.assertEqual(review_runtime.UNREVIEWED_SUFFIXES, set(listed))

    def test_the_threat_model_rows_name_each_file_the_analyzer_inventory_parses(self) -> None:
        section = markdown_section(CONTRACT.read_text(encoding="utf-8"), "## Threat model") or ""
        rows = [
            [span.text for span in code_spans(_cells(line)[0])]
            for line in section.split("\n")
            if line.startswith("| ") and "which the analyzer inventory" in _cells(line)[0]
        ]
        listed = [name for row in rows for name in row]
        self.assertEqual(len(listed), len(set(listed)), "a file is named in two rows")
        parsed = {*review_analyzers.PARSED_BY_NAME, *review_analyzers.MSBUILD_SUFFIXES}
        self.assertEqual(sorted({*parsed, "*.globalconfig", "*.ruleset"}), sorted(listed))
        # Each row states one parser's guarantee, so the files it names are read by the same one; a suffix or a
        # pattern is probed with a file it names.
        for row in rows:
            with self.subTest(row=row):
                probes = [
                    "a" + name.lstrip("*")
                    if name.startswith("*") or name in review_analyzers.MSBUILD_SUFFIXES
                    else name
                    for name in row
                ]
                readers = {review_analyzers._settings_handler(name) for name in probes}
                self.assertEqual(1, len(readers))
                self.assertNotIn(None, readers)

    def test_every_format_and_nested_object_has_a_table(self) -> None:
        documented = {path.split(".")[0] for table in self.tables for path in table.paths}
        self.assertEqual(set(self.fixtures) - {"adapter-result"}, documented)
        self.assertEqual([], nested_tables_missing(self.tables, self.fixtures))

    def test_every_kind_of_input_line_the_code_writes_has_a_table(self) -> None:
        # Read from the code, so a kind no fixture produces is not passed over: every literal `kind` of the modules that
        # write the input, and each signal's, but a kind of recommendation no fixture's input holds, which the report's
        # own tables state. A table of an object inside a line is not the line's.
        written = {kind for _, kind in review_signals.SIGNALS.values()}
        for module in (review_insights, review_synthesis, review_guidance):
            for node in ast.walk(ast.parse(inspect.getsource(module))):
                if isinstance(node, ast.Dict):
                    written |= {
                        value.value
                        for key, value in zip(node.keys, node.values, strict=True)
                        if isinstance(key, ast.Constant)
                        and key.value == "kind"
                        and isinstance(value, ast.Constant)
                        and isinstance(value.value, str)
                    }
        self.assertIn("seal", written)
        prefix = "synthesis-input:"
        recommendations = {kind for kind in review_insights.KINDS if prefix + kind not in self.fixtures}
        documented = {path.removeprefix(prefix) for table in self.tables for path in table.paths}
        self.assertEqual(set(), written - recommendations - documented)

    def test_adapter_schema_agrees_with_the_adapter_validator(self) -> None:
        schema = json.loads((REFERENCES / "review-adapter.schema.json").read_text(encoding="utf-8"))
        for path, described in schema_tables(schema):
            with self.subTest(path=path):
                self.assertIs(False, described["additionalProperties"])
                self.assertEqual([], check_table(path, schema_rows(described), instances((path,), self.fixtures)))

    def test_adapter_schema_string_and_integer_constraints_agree_with_the_adapter_validator(self) -> None:
        schema = json.loads((REFERENCES / "review-adapter.schema.json").read_text(encoding="utf-8"))
        for path, described in schema_tables(schema):
            with self.subTest(path=path):
                found = instances((path,), self.fixtures)
                self.assertEqual([], schema_constraint_problems(path, described, found))

    def test_adapter_schema_patterns_mean_the_same_in_ecma_262_and_python(self) -> None:
        schema = json.loads((REFERENCES / "review-adapter.schema.json").read_text(encoding="utf-8"))
        patterns: list[str] = []
        pending: list[Any] = [schema]
        while pending:
            item = pending.pop()
            if isinstance(item, dict):
                patterns += [item["pattern"]] if isinstance(item.get("pattern"), str) else []
                pending += item.values()
            elif isinstance(item, list):
                pending += item
        self.assertTrue(patterns)
        found = {pattern: constructs for pattern in patterns if (constructs := engine_dependent_constructs(pattern))}
        self.assertEqual({}, found)

    def test_a_pattern_whose_meaning_depends_on_the_engine_is_named(self) -> None:
        for pattern, expected in (
            ("\\S", ["\\S"]),
            ("^\\S(?:.*\\S)?$", ["\\S", ".", "\\S"]),
            ("^[^\\s`|<>]{1,100}$", ["\\s"]),
            ("\\w\\d\\b", ["\\w", "\\d", "\\b"]),
            ("^(?=[\\s\\S]*x)[.]\\.\\\\S$", []),
        ):
            with self.subTest(pattern=pattern):
                self.assertEqual(expected, engine_dependent_constructs(pattern))

    def test_a_loosened_or_narrowed_adapter_schema_disagrees_with_the_adapter_validator(self) -> None:
        schema = json.loads((REFERENCES / "review-adapter.schema.json").read_text(encoding="utf-8"))
        top, findings = schema, schema["properties"]["findings"]["items"]
        for name, described, named, change, expected in (
            (
                "head",
                top,
                "head_sha",
                {"pattern": "^[0-9a-f]{40,64}$"},
                "head_sha 'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            ),
            (
                "blank summary",
                top,
                "summary",
                {"pattern": "."},
                "summary ' ' in published adapter-result.json is accepted",
            ),
            ("unsafe path", findings, "path", {"pattern": "."}, "path '../a.cs' in published adapter-result.json is"),
            ("pull floor", top, "pull_number", {"minimum": 2}, "pull_number 1 in published adapter-result.json is acc"),
            ("title length", findings, "title", {"maxLength": 100}, "title 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"),
            ("unsaid check", findings, "candidate_key", {"description": None}, "candidate_key is checked further"),
            ("unsaid request check", top, "head_sha", {"description": None}, "head_sha is checked further"),
        ):
            with self.subTest(changed=name):
                doctored = copy.deepcopy(described)
                prop = doctored["properties"][named]
                for key, value in change.items():
                    if value is None:
                        prop.pop(key)
                    else:
                        prop[key] = value
                path = "adapter-result" if described is top else "adapter-result.findings[]"
                problems = schema_constraint_problems(path, doctored, instances((path,), self.fixtures))
                self.assertTrue(any(expected in problem for problem in problems), problems)

    def test_a_doctored_table_disagrees(self) -> None:
        text = CONTRACT.read_text(encoding="utf-8")
        row = re.search(r"^\| `number` \| integer \| yes \|.*$", text, flags=re.MULTILINE)
        if row is None:
            self.fail("the record's pull request table lists number as a required integer")
        for name, doctored, expected in (
            (
                "optional",
                text.replace(row.group(0), row.group(0).replace("| yes |", "| no |")),
                "documented as optional",
            ),
            ("missing row", text.replace(row.group(0) + "\n", ""), "number occurs in a fixture but has no row"),
            (
                "wrong type",
                text.replace(row.group(0), row.group(0).replace("| integer |", "| string |")),
                "number has the undocumented type integer",
            ),
            (
                "unlisted value",
                text.replace("One of `APPROVED`,", "One of `PENDING`, `APPROVED`,"),
                "lists 'PENDING', which no fixture has or accepts",
            ),
        ):
            with self.subTest(doctored=name):
                problems = [
                    problem
                    for table in parse_tables(doctored)
                    for problem in check_table(table.heading, table.rows, instances(table.paths, self.fixtures))
                ]
                self.assertTrue(any(expected in problem for problem in problems), problems)

    def test_a_nullable_or_loosely_typed_row_is_checked(self) -> None:
        rows = {"line": parse_row(["`line`", "integer", "yes", "A line."])}
        comments = instances(("record.github_comments[]",), self.fixtures)
        self.assertIn(
            "record.github_comments[]: line has the undocumented type null",
            check_table("record.github_comments[]", rows, comments),
        )
        loose = {"line": parse_row(["`line`", "integer or null or string", "yes", "A line."])}
        self.assertIn(
            "record.github_comments[]: line documents string, which no fixture has or accepts",
            check_table("record.github_comments[]", loose, comments),
        )
        narrow = {"line": parse_row(["`line`", "integer or null or array", "yes", "A line."])}
        self.assertIn(
            "record.github_comments[]: line documents array, which no fixture has or accepts",
            check_table("record.github_comments[]", narrow, comments),
        )

    def test_the_report_shape_is_the_one_recorded_for_its_schema_version(self) -> None:
        self.assertEqual(11, max(REPORT_SHAPES), "a new report version records its shape here")
        self.assertEqual(max(REPORT_SHAPES), review_insights.SCHEMA_VERSION)
        self.assertEqual(set(range(1, review_insights.SCHEMA_VERSION + 1)), review_insights.READABLE_SCHEMA_VERSIONS)
        self.assertEqual(
            REPORT_SHAPES[review_insights.SCHEMA_VERSION],
            report_shape(self.tables),
            "the insights report's tables changed: raise SCHEMA_VERSION in review_insights.py, add an upgrade step "
            "in load_report, and record the new shape in REPORT_SHAPES",
        )
        text = CONTRACT.read_text(encoding="utf-8")
        row = "| `next_recommendation_number` | integer | yes |"
        self.assertIn(row, text)
        changed = parse_tables(text.replace(row, "| `next_recommendation_number` | integer | no |"))
        self.assertNotEqual(report_shape(self.tables), report_shape(changed), "a Required value is part of the shape")
        reworded = parse_tables(text.replace("The first `REC-` number the report has never given", "The next number"))
        self.assertEqual(report_shape(self.tables), report_shape(reworded), "wording is not")

    def test_a_doctored_report_table_disagrees_with_what_the_report_writer_wrote(self) -> None:
        text = CONTRACT.read_text(encoding="utf-8")
        row = re.search(r"^\| `next_recommendation_number` \|.*\n", text, flags=re.MULTILINE)
        if row is None:
            self.fail("the report table lists next_recommendation_number")
        unwritten = row.group(0) + "| `retired` | array | no | Not written. |\n"
        for name, doctored, expected in (
            (
                "missing row",
                text.replace(row.group(0), ""),
                "next_recommendation_number occurs in a fixture but has no row",
            ),
            (
                "unlisted value",
                text.replace("| One of `11`. |", "| One of `10`. |"),
                "schema_version has the unlisted value 11",
            ),
            ("unwritten row", text.replace(row.group(0), unwritten), "retired occurs in no fixture"),
        ):
            with self.subTest(doctored=name):
                problems = [
                    problem
                    for table in parse_tables(doctored)
                    if table.paths[0] == "insights"
                    for problem in check_table(table.heading, table.rows, instances(table.paths, self.fixtures))
                ]
                self.assertTrue(any(expected in problem for problem in problems), problems)

    def test_rows_parse_their_required_value_and_listed_values(self) -> None:
        row = parse_row(
            [
                "`scope`",
                "string",
                "when the reviewer is a repository reviewer",
                "One of `generic` or `repository`. Defaults to `repository`.",
            ]
        )
        self.assertEqual(("when", ("generic", "repository")), (row.required, row.values))
        row = parse_row(["`github_comments`", "array", "with `comment_dispositions`", "One of `1`, `2`, or `3`."])
        self.assertEqual(("with", "comment_dispositions", (1, 2, 3)), (row.required, row.partner, row.values))
        self.assertIsNone(parse_row(["`usage`", "any", "no", "Whatever the reviewer returned."]).types)
        for cells in (["usage", "any", "no", "x"], ["`usage`", "map", "no", "x"], ["`usage`", "any", "maybe", "x"]):
            with self.subTest(cells=cells), self.assertRaises(ValueError):
                parse_row(cells)


def toy_validator(
    kinds: tuple[str, ...] = ("x", "y"),
    note_types: tuple[type, ...] = (str,),
    notes: tuple[str, ...] | None = None,
    counts: tuple[int, ...] | None = None,
) -> Callable[[Any], Any]:
    """A validator for {"item": {...}}: kind is required and listed, count an optional integer, listed when counts is
    given, note optional and nullable but only beside count, and listed when notes is given, and no other field."""

    def validate(value: Any) -> None:
        item = value["item"]
        if not isinstance(item, dict) or not set(item) <= {"kind", "count", "note"}:
            raise ValueError("fields")
        if "kind" not in item or item["kind"] not in kinds:
            raise ValueError("kind")
        if "count" in item and (not isinstance(item["count"], int) or isinstance(item["count"], bool)):
            raise ValueError("count")
        if counts is not None and "count" in item and item["count"] not in counts:
            raise ValueError("unlisted count")
        if "note" in item and item["note"] is not None and not isinstance(item["note"], note_types):
            raise ValueError("note")
        if notes is not None and isinstance(item.get("note"), str) and item["note"] not in notes:
            raise ValueError("unlisted note")
        if "note" in item and "count" not in item:
            raise ValueError("note needs count")

    return validate


def toy_instances(accepts: Accepts, *extra: dict[str, Any]) -> list[Instance]:
    values = [{"kind": "x", "count": 1, "note": "n"}, {"kind": "y"}, *extra]
    names = ["full", "bare", *(f"extra {index}" for index in range(len(extra)))]
    fixtures = [Fixture(name, {"item": value}, accepts) for name, value in zip(names, values, strict=True)]
    return instances(("toy.item",), {"toy": fixtures})


def toy_rows(**changed: list[str] | None) -> dict[str, Row]:
    """The rows that agree with toy_validator, with any named row replaced by its cells or removed by None."""
    cells = {
        "kind": ["`kind`", "string", "yes", "One of `x` or `y`."],
        "count": ["`count`", "integer", "with `note`", "A count."],
        "note": ["`note`", "string or null", "no", "A note."],
        **changed,
    }
    return {name: parse_row(row) for name, row in cells.items() if row is not None}


class ParseTablesTests(unittest.TestCase):
    def test_a_heading_shaped_line_a_code_block_holds_is_neither_a_table_nor_the_section_s_end(self) -> None:
        row = "| `kept` | string | yes | Kept. |"
        text = (
            "## Formats\n\n#### `a.json`\n\n| Field | Type | Required | Meaning |\n|---|---|---|---|\n"
            f"{row}\n\n```markdown\n## Not the end\n#### `fenced.json`\n```\n\n"
            "- #### `listed.json`\n\n#### `b.json`\n\n| Field | Type | Required | Meaning |\n|---|---|---|---|\n"
            f"{row}\n\n## Later\n\n#### `later.json`\n"
        )
        self.assertEqual(
            [("`a.json`", ("a.json",)), ("`b.json`", ("b.json",))],
            [(table.heading, table.paths) for table in parse_tables(text)],
        )


class CheckTableTests(unittest.TestCase):
    """check_table called directly on literal rows and fixtures, with every message it gives, in its order."""

    def check(self, rows: dict[str, Row], found: list[Instance]) -> list[str]:
        return check_table("toy.item", rows, found)

    def test_a_table_that_agrees_with_its_validator_has_no_problems(self) -> None:
        self.assertEqual([], self.check(toy_rows(), toy_instances(_judge(toy_validator()))))

    def test_a_table_no_fixture_has_says_only_that(self) -> None:
        self.assertEqual(["toy.item: no fixture has this object"], self.check(toy_rows(), []))

    def test_fields_without_rows_and_rows_without_fields_are_named_in_sorted_order(self) -> None:
        rows = toy_rows(count=None, note=None, gone=["`gone`", "string", "yes", "One of `a`."])
        rows["absent"] = parse_row(["`absent`", "integer", "no", "Never present."])
        self.assertEqual(
            [
                "toy.item: count occurs in a fixture but has no row",
                "toy.item: note occurs in a fixture but has no row",
                "toy.item: absent occurs in no fixture",
                "toy.item: gone occurs in no fixture",
            ],
            self.check(rows, toy_instances(_judge(toy_validator()))),
        )

    def test_fixtures_without_a_validator_are_compared_but_never_judged(self) -> None:
        rows = toy_rows(kind=["`kind`", "any", "yes", "Anything."], note=["`note`", "string", "no", "A note."])
        self.assertEqual([], self.check(rows, toy_instances(None)))
        wide = {"kind": "x", "f": 1, "b": 2, "e": 3, "a": 4, "d": 5, "c": 6}
        self.assertEqual(
            [f"toy.item: {name} occurs in a fixture but has no row" for name in "abcdef"],
            self.check(rows, toy_instances(None, wide)),
        )
        # With nothing to judge a probe by, a documented type no fixture has is never shown to be accepted.
        self.assertEqual(
            [
                "toy.item: kind has the undocumented type string",
                "toy.item: kind has the undocumented type string",
                "toy.item: kind documents integer, which no fixture has or accepts",
                "toy.item: note documents null, which no fixture has or accepts",
            ],
            self.check(toy_rows(kind=["`kind`", "integer", "yes", "A kind."]), toy_instances(None)),
        )

    def test_a_validator_that_accepts_everything_is_reported_row_by_row(self) -> None:
        self.assertEqual(
            [
                "toy.item: an unlisted field is accepted in full",
                "toy.item: an unlisted field is accepted in bare",
                "toy.item: kind is required but removing it is accepted in full",
                "toy.item: kind is required but removing it is accepted in bare",
                *(
                    f"toy.item: kind accepts {kind}, which is not documented, in {fixture}"
                    for kind in ("null", "integer", "array", "object", "boolean", "number")
                    for fixture in ("full", "bare")
                ),
                "toy.item: kind accepts the unlisted value 'not-a-documented-value' in full",
                "toy.item: kind accepts the unlisted value 'not-a-documented-value' in bare",
                "toy.item: count needs note but removing it alone is accepted in full",
                *(
                    f"toy.item: count accepts {kind}, which is not documented, in full"
                    for kind in ("null", "string", "array", "object", "boolean", "number")
                ),
                *(
                    f"toy.item: note accepts {kind}, which is not documented, in full"
                    for kind in ("integer", "array", "object", "boolean", "number")
                ),
            ],
            self.check(toy_rows(), toy_instances(_judge(lambda value: None))),
        )

    def test_a_validator_that_accepts_what_only_some_probes_try_is_reported(self) -> None:
        """A listed count checked with isinstance(int) alone takes a boolean and an unlisted integer, which neither
        null, the first wrong type, nor an unlisted string shows."""
        rows = toy_rows(count=["`count`", "integer", "with `note`", "One of `1`."])

        def lenient(value: Any) -> None:
            item = dict(value["item"])
            if isinstance(item.get("count"), int):
                item["count"] = 1
            toy_validator()({"item": item})

        self.assertEqual(
            [
                "toy.item: count accepts boolean, which is not documented, in full",
                "toy.item: count accepts the unlisted value 2 in full",
            ],
            self.check(rows, toy_instances(_judge(lenient))),
        )
        self.assertEqual([], self.check(rows, toy_instances(_judge(toy_validator(counts=(1,))))))

    def test_an_unlisted_probe_of_each_type_is_one_the_list_does_not_hold(self) -> None:
        cases: list[tuple[frozenset[str] | None, tuple[Any, ...], list[Any]]] = [
            (frozenset({"integer"}), (1, 2, 5), [6]),
            (frozenset({"integer"}), (), [1]),
            (frozenset({"number"}), (1.5,), [2.0]),
            (frozenset({"boolean"}), (True,), [False]),
            (frozenset({"boolean"}), (False,), [True]),
            (frozenset({"boolean"}), (True, False), []),
            (frozenset({"boolean", "integer"}), (1, 0), [True, 2]),
            (frozenset({"string", "null"}), ("a",), ["not-a-documented-value"]),
            (frozenset({"string"}), ("not-a-documented-value",), []),
            (frozenset({"array", "object"}), ("a",), [[], {}]),
            (None, ("a", 3), [4, "not-a-documented-value"]),
        ]
        for types, listed, expected in cases:
            with self.subTest(types=types, listed=listed):
                typed = [(json_type(value), value) for value in _unlisted_probes(types, listed)]
                self.assertEqual([(json_type(value), value) for value in expected], typed)

    def test_values_of_an_undocumented_type_or_unlisted_value_are_reported_each_time(self) -> None:
        rows = toy_rows(kind=["`kind`", "integer", "yes", "One of `1`."])
        self.assertEqual(
            [
                "toy.item: kind has the undocumented type string",
                "toy.item: kind has the undocumented type string",
                "toy.item: kind has the unlisted value 'x'",
                "toy.item: kind has the unlisted value 'y'",
                "toy.item: kind documents integer, which no fixture has or accepts",
                "toy.item: kind lists 1, which no fixture has or accepts",
            ],
            self.check(rows, toy_instances(_judge(toy_validator()))),
        )

    def test_a_null_value_of_a_nullable_row_is_not_an_unlisted_value(self) -> None:
        nullable = toy_rows(note=["`note`", "string or null", "no", "One of `n`."])
        extra = {"kind": "x", "count": 2, "note": None}
        listed = _judge(toy_validator(notes=("n",)))
        self.assertEqual([], self.check(nullable, toy_instances(listed, extra)))
        not_nullable = toy_rows(note=["`note`", "string", "no", "One of `n`."])
        self.assertEqual(
            [
                "toy.item: note has the undocumented type null",
                "toy.item: note has the unlisted value None",
                "toy.item: note accepts null, which is not documented, in full",
                "toy.item: note accepts null, which is not documented, in extra 0",
            ],
            self.check(not_nullable, toy_instances(listed, extra)),
        )

    def test_a_documented_type_or_listed_value_no_fixture_has_must_be_accepted_somewhere(self) -> None:
        rows = toy_rows(
            kind=["`kind`", "string", "yes", "One of `x`, `y`, or `z`."],
            note=["`note`", "string or integer or array or object or boolean or null", "no", "A note."],
        )
        self.assertEqual(
            [
                "toy.item: kind lists 'z', which no fixture has or accepts",
                "toy.item: note documents array, which no fixture has or accepts",
                "toy.item: note documents boolean, which no fixture has or accepts",
                "toy.item: note documents integer, which no fixture has or accepts",
                "toy.item: note documents object, which no fixture has or accepts",
            ],
            self.check(rows, toy_instances(_judge(toy_validator()))),
        )
        wider = _judge(toy_validator(kinds=("x", "y", "z"), note_types=(str, int, list, dict)))
        self.assertEqual([], self.check(rows, toy_instances(wider)))

    def test_an_integer_value_stands_for_a_documented_number(self) -> None:
        rows = toy_rows(count=["`count`", "number", "with `note`", "A count."])
        self.assertEqual([], self.check(rows, toy_instances(_judge(toy_validator()))))
        rows = toy_rows(count=["`count`", "number or string", "with `note`", "A count."])
        self.assertEqual(
            ["toy.item: count documents string, which no fixture has or accepts"],
            self.check(rows, toy_instances(_judge(toy_validator()))),
        )

    def test_a_row_of_any_type_or_without_listed_values_skips_those_checks(self) -> None:
        rows = toy_rows(kind=["`kind`", "any", "yes", "A kind."], count=["`count`", "any", "with `note`", "A count."])
        self.assertEqual([], self.check(rows, toy_instances(_judge(toy_validator()))))
        self.assertEqual(
            [
                "toy.item: an unlisted field is accepted in full",
                "toy.item: an unlisted field is accepted in bare",
                "toy.item: kind is required but removing it is accepted in full",
                "toy.item: kind is required but removing it is accepted in bare",
                "toy.item: count needs note but removing it alone is accepted in full",
                *(
                    f"toy.item: note accepts {kind}, which is not documented, in full"
                    for kind in ("integer", "array", "object", "boolean", "number")
                ),
            ],
            self.check(rows, toy_instances(_judge(lambda value: None))),
        )
