"""What tools/outside_review.py's due, prompt, and record commands do: count the code each area holds that no outside
review has read, write one run's prompt, and keep the record of the runs. It starts no agent and no model.

Each of audit-repository's areas counts from the last commit a run read it at, and so does `risky`, the RISKY
files, which lie in those areas too: a line of one is read once with its area and once with the risky files. Only the
code lines the range from that commit to HEAD adds are counted, and a regression suite or a file under tests/ neither
counts nor is listed. A file a run did not read stays unread, counted and listed from the commit that run started at.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import date
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))

import re
import secrets
import signal

import atomic_file
import calendar_date
import file_presence
import json_reader
import json_writer
import whole_number
from git_client import OBJECT_NAME, GitClient, GitError
from path_containment import resolved_path
from path_keys import path_key
from release_tags import last_release
from suite_names import is_suite_name
from text_lines import text_lines

from tools import audit_areas

audit = audit_areas.load()

# Every write here but the record's, which goes through atomic_file.replace_tracked.
TRACKED_WRITES_ALLOWED = {
    "mkdir": "makes the prompt's own folder in the throwaway clone, refused where the name is taken",
    "write_text": "writes the prompt and its diff into the folder mkdir made in the throwaway clone",
    "json_writer.write": "writes the prompt's scope into the folder mkdir made in the throwaway clone",
}
# The record of the runs, from the top of the repository. Under docs/, so a pull request that only adds a run is
# documentation-only to validation.
RECORD = "docs/outside-reviews.json"
# The unread code lines that make an area due, and the risky files due.
AREA_LINES = 2500
RISKY_LINES = 1000
# The Codex runs a release may make before the maintainer is asked, and how many of them the end of the release needs.
ALLOWANCE = 10
END_RUNS = 4
# A run shorter than this that reports nothing is no reading.
QUIET_MINUTES = 5
AGENTS = ("codex", "copilot")
# The one agent the allowance covers; every run of another is asked for.
ALLOWED_AGENT = "codex"
READ, SHORT, REFUSED, FAILED = OUTCOMES = ("read", "short", "refused", "failed")
RISKY_AREA = "risky"
AREA_NAMES = (*audit.AREA_NAMES, RISKY_AREA)
# The options of a diff that a user's configuration cannot change, so it compares the two commits' bytes as committed.
COMMITTED_DIFF = ("--no-color", "--no-ext-diff", "--no-textconv", "--no-renames")
CODE_SUFFIXES = frozenset({".py", ".sh", ".ps1", ".yml", ".yaml"})
SUITES = "tests/"
CONFTEST = "conftest.py"
# The folder a prompt is written in, at the top of the clone, and the files it holds.
FOLDER = ".outside-review"
PROMPT_FILE = "prompt.md"
DIFF_FILE = "changes.diff"
RUN_FILE = "scope.json"

# The risky files, in the parts one run each reads whole, in the order they are first read.
WHOLE_PARTS = {
    "repo-cleanup": (
        "deployer/fsops.py",
        "skills/ejryan89-skill-core/scripts/tree_removal.py",
        "skills/repo-cleanup/scripts/repo_cleanup.py",
    ),
    "writes": (
        "deployer/lock.py",
        "deployer/pipeline.py",
        "skills/ejryan89-skill-core/scripts/atomic_file.py",
        "skills/ejryan89-skill-core/scripts/file_lock.py",
        "skills/ejryan89-skill-core/scripts/private_folder.py",
        "skills/ejryan89-skill-core/scripts/refusing_rename.py",
        "skills/ejryan89-code-review-core/scripts/review_archive.py",
        "skills/ejryan89-code-review-core/scripts/review_flags.py",
        "skills/ejryan89-code-review-core/scripts/review_io.py",
        "skills/ejryan89-code-review-core/scripts/review_state.py",
    ),
    "review-guard": (
        "skills/ejryan89-code-review-core/scripts/pr_change.py",
        "skills/ejryan89-code-review-core/scripts/review_guard.py",
        "skills/ejryan89-code-review-core/scripts/review_reviewers.py",
        "skills/ejryan89-code-review-core/scripts/review_source.py",
    ),
    "review-records": (
        "skills/ejryan89-code-review-core/scripts/review_records.py",
        "skills/ejryan89-code-review-core/scripts/review_snapshot.py",
    ),
    "review-input": (
        "skills/ejryan89-code-review-core/scripts/condition_entries.py",
        "skills/ejryan89-code-review-core/scripts/review_batches.py",
        "skills/ejryan89-code-review-core/scripts/review_binaries.py",
        "skills/ejryan89-code-review-core/scripts/review_documents.py",
        "skills/ejryan89-code-review-core/scripts/review_shared_paths.py",
    ),
    "user-files": (
        "skills/dotnet-format/scripts/csharp_layout.py",
        "skills/github-activity-report/scripts/github_activity_report.py",
        "skills/update-pr-dashboard/scripts/update_pr_dashboard.py",
    ),
    "review-runtime": ("skills/ejryan89-code-review-core/scripts/review_runtime.py",),
    "review-specialists": ("skills/ejryan89-code-review-core/scripts/review_specialists.py",),
    "agent-memory": ("skills/curate-agent-memory/scripts/memory_audit.py",),
}
RISKY = frozenset(path for part in WHOLE_PARTS.values() for path in part)
# What the risky files can lose, each with what a prompt over them asks.
RISKS = (
    (
        "deletion",
        "what deletes a file or folder: can it delete one the user changed, one it did not make, or another's?",
    ),
    (
        "user data",
        "what writes or locks the user's data: can two runs at once, or a run killed between two writes, lose it or "
        "leave it half written, and does any failure read as success?",
    ),
    (
        "reviewer input",
        "what decides what a reviewer is given: can a changed file, a rule, or a finding be dropped, or named wrongly, "
        "without the run saying so?",
    ),
)

COVERAGE = re.compile(r"[\W_]*COVERAGE (read|skimmed|not-read)\b:?\s*(.+)")
# The JSON string a coverage line's path opens with, whatever the agent wrote after it.
QUOTED_PATH = re.compile(r'"(?:[^"\\]|\\.)*"')
RUN_KEYS = {"carried", "files", "from", "id", "repeat", "to", "whole"}
# What tells one run from another alike in everything the record holds: `prompt` gives each clone one.
RUN_ID = re.compile(r"[0-9a-f]{32}")


class ReviewError(Exception):
    """Why a command stopped, as its FAILED line words it."""


@dataclass(frozen=True)
class Run:
    """One recorded run. `started` holds each area it was given with the commit its range starts at, and is empty for
    a run that read the part `whole` names; `carried` holds each file an earlier run had left unread, with the older
    commit this one was given it from; `missed` is how many confirmed findings an earlier reading of the same lines
    did not give; a `repeat` reads again what an earlier run read; `id` is None for a run recorded before prompts gave
    one."""

    date: str
    agent: str
    minutes: int
    outcome: str
    reported: int
    confirmed: int
    missed: int
    started: dict[str, str]
    carried: dict[str, str]
    to: str
    whole: str | None
    repeat: bool
    unread: list[str]
    id: str | None = None

    def subject(self) -> list[str]:
        return [self.whole] if self.whole is not None else list(self.started)


@dataclass(frozen=True)
class Record:
    """The commit every area counts from before its first run, and the runs, oldest first."""

    start: str
    runs: list[Run] = field(default_factory=list)


@dataclass(frozen=True)
class Listed:
    """One file a run is given: its status in the range from `base`, and the code lines the range adds to it."""

    path: str
    status: str
    base: str
    lines: int


def is_code(path: str) -> bool:
    return PurePosixPath(path).suffix.casefold() in CODE_SUFFIXES


# --- the record -----------------------------------------------------------------------------------


def load_json(path: Path, name: str) -> object:
    try:
        return json_reader.read_file(path)
    # ValueError covers what json_reader refuses: bad JSON or UTF-8, a repeated key, nesting too deep.
    except (OSError, ValueError) as exc:
        reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else exc
        raise ReviewError(f"cannot read {name}: {reason}") from exc


def is_commit(value: object) -> bool:
    return isinstance(value, str) and OBJECT_NAME.fullmatch(value) is not None


def is_count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def is_ranges(value: object) -> bool:
    """Whether `value` maps area names to commits, the risky files never beside another area."""
    if not isinstance(value, dict) or not all(name in AREA_NAMES and is_commit(ref) for name, ref in value.items()):
        return False
    return RISKY_AREA not in value or len(value) == 1


def is_carried(value: object) -> bool:
    return isinstance(value, dict) and all(is_commit(ref) for ref in value.values())


def is_run_id(value: object) -> bool:
    return isinstance(value, str) and RUN_ID.fullmatch(value) is not None


def is_paths(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(path, str) for path in value)


def scope_fault(item: dict[str, object]) -> str | None:
    """Why the fields a run's prompt settles are not one prompt's, or None: ranges, or a whole part, never both."""
    whole, ranges = item["whole"], item["from"]
    if whole is not None and (not isinstance(whole, str) or whole not in WHOLE_PARTS):
        return f"has a whole that is not null or one of {', '.join(WHOLE_PARTS)}"
    if not is_ranges(ranges) or bool(ranges) == (whole is not None):
        return "has a from that is not its areas with their commits, or is not empty beside a whole"
    if not is_carried(item["carried"]) or (item["carried"] and whole is not None):
        return "has a carried that is not files with their commits, or is not empty beside a whole"
    if not is_commit(item["to"]):
        return "has a to that is not a full commit"
    if not isinstance(item["repeat"], bool):
        return "has a repeat that is not true or false"
    if "id" in item and not is_run_id(item["id"]):
        return "has an id that is not one prompt gives"
    return None


def run_fault(item: dict[str, object]) -> str | None:
    """Why a recorded run's own fields are not a run's, or None."""
    when = item["date"]
    if not isinstance(when, str) or calendar_date.parse(when) is None:
        return "has a date that is not YYYY-MM-DD"
    for name, allowed in (("agent", AGENTS), ("outcome", OUTCOMES)):
        if item[name] not in allowed:
            return f"has an {name} that is not one of {', '.join(allowed)}"
    for name in ("minutes", "reported", "confirmed", "missed"):
        if not is_count(item[name]):
            return f"has a {name} that is not a whole number"
    if not is_paths(item["unread"]):
        return "has an unread that is not a list of paths"
    return count_fault(*(int(str(item[name])) for name in ("reported", "confirmed", "missed"))) or scope_fault(item)


def count_fault(reported: int, confirmed: int, missed: int) -> str | None:
    if confirmed > reported:
        return f"has more findings confirmed, {confirmed}, than reported, {reported}"
    if missed > confirmed:
        return f"has more findings missed before, {missed}, than confirmed, {confirmed}"
    return None


RECORD_KEYS = {"date", "agent", "minutes", "outcome", "reported", "confirmed", "missed", "unread"} | (
    RUN_KEYS - {"files", "id"}
)


def read_record(path: Path) -> Record:
    """The record at `path`, or ReviewError naming the run whose shape is wrong."""
    document = load_json(path, RECORD)
    if not isinstance(document, dict) or set(document) != {"start", "runs"}:
        raise ReviewError(f"{RECORD} must be an object with exactly a start and its runs")
    if not is_commit(document["start"]) or not isinstance(document["runs"], list):
        raise ReviewError(f"{RECORD} must have a full commit as its start and a list as its runs")
    runs = []
    for number, item in enumerate(document["runs"], start=1):
        if not isinstance(item, dict) or set(item) - {"id"} != RECORD_KEYS:
            names = ", ".join(sorted(RECORD_KEYS))
            raise ReviewError(f"{RECORD} run {number} must have exactly {names}, and the id its prompt gave, if any")
        fault = run_fault(item)
        if fault is not None:
            raise ReviewError(f"{RECORD} run {number} {fault}")
        runs.append(Run(**{"started" if key == "from" else key: value for key, value in item.items()}))
    return Record(document["start"], runs)


def write_record(root: Path, record: Record) -> None:
    runs = [
        {
            "from" if key == "started" else key: value
            for key, value in asdict(run).items()
            if (key, value) != ("id", None)
        }
        for run in record.runs
    ]
    try:
        text = json_writer.dumps({"start": record.start, "runs": runs}, indent=2, ensure_ascii=False) + "\n"
        atomic_file.replace_tracked(root, PurePosixPath(RECORD), text)
    except (OSError, json_writer.JsonWriteRefused) as exc:
        raise ReviewError(f"cannot write {RECORD}, which is unchanged: {exc}") from exc


# --- what is unread -------------------------------------------------------------------------------


def is_test(path: str) -> bool:
    name = path.rpartition("/")[2]
    return path.startswith(SUITES) or name == CONFTEST or is_suite_name(name)


def holds(area: str, path: str) -> bool:
    return path in RISKY if area == RISKY_AREA else audit.area_of(path).name == area


def bases(record: Record, area: str) -> tuple[str, dict[str, str]]:
    """The commit `area` was last read at, and each of its files a run left unread with the commit that file is still
    read from. Only a reading moves either, and a repeat, which reads a range again, moves neither. A second reading up
    to the commit already reached, as another agent's of the same range, only takes files off the unread ones, and one
    prompted from a commit the area has since moved on from changes nothing, so an area may be read again but never
    passes for read."""
    base, unread = record.start, dict[str, str]()
    for run in record.runs:
        if run.outcome != READ or run.repeat or area not in run.started:
            continue
        since = run.started[area]
        if run.to == base:
            unread = {path: older for path, older in unread.items() if path in run.unread}
        elif since == base:
            unread = {path: unread.get(path, since) for path in run.unread if holds(area, path)}
            base = run.to
    return base, unread


class Checkout:
    """The checkout the areas are counted in, at the commit HEAD names."""

    def __init__(self, git: GitClient, root: Path) -> None:
        self.git, self.root = git, root
        self.head: str = audit.commit_of(git, root, "HEAD")
        self._changes: dict[str, dict[str, Listed]] = {}

    def added(self, base: str) -> list[str]:
        """Each file the range from `base` to HEAD changes, as its lines added, its lines removed, and its path."""
        try:
            return self.git.names(
                ["diff", "--numstat", *COMMITTED_DIFF, "--end-of-options", base, self.head, "--"], directory=self.root
            )
        except GitError as exc:
            raise audit.git_failure(self.root, "git diff", exc) from exc

    def contains(self, commit: str, tip: str) -> bool:
        """Whether `tip` holds `commit`; a commit this repository lacks is none it holds."""
        try:
            if self.git.commit_of(commit, directory=self.root) is None:
                return False
            answer = self.git.quiet_output(["merge-base", "--is-ancestor", commit, tip], directory=self.root)
        except GitError as exc:
            raise audit.git_failure(self.root, "git merge-base", exc) from exc
        return answer is not None

    def changed(self, base: str) -> dict[str, Listed]:
        """Each file but a test the range from `base` to HEAD changes."""
        if base not in self._changes:
            if not self.contains(base, self.head):
                raise ReviewError(f"HEAD does not hold {base}, which {RECORD} counts from")
            added = {}
            for entry in self.added(base):
                lines, _, path = entry.split("\t", 2)
                # A binary file's count is a dash.
                added[path] = (whole_number.parse(lines) or 0) if is_code(path) else 0
            self._changes[base] = {
                change.path: Listed(change.path, change.status, base, added.get(change.path, 0))
                for change in audit.changes(self.git, self.root, base, self.head)
                if not is_test(change.path)
            }
        return self._changes[base]

    def unread(self, area: str, base: str, left: dict[str, str]) -> list[Listed]:
        """What `area` holds unread: its changes since `base`, and each file `left` names from its own commit."""
        found = {path: listed for path, listed in self.changed(base).items() if holds(area, path)}
        for path, older in left.items():
            listed = self.changed(older).get(path)
            if listed is None:
                found.pop(path, None)
            else:
                found[path] = listed
        return [found[path] for path in sorted(found)]


def this_release(checkout: Checkout, record: Record) -> list[Run]:
    """The runs recorded since the last release HEAD holds, whatever commit each read, since a repeat made after a
    release reads a commit the release holds. Runs are only ever appended, so those are the runs after the ones the
    release's own copy of the record holds."""
    try:
        released = last_release(checkout.git, checkout.root, checkout.head)
    except GitError as exc:
        raise audit.git_failure(checkout.root, "git for-each-ref", exc) from exc
    if released is None:
        return record.runs
    return record.runs[recorded_by(checkout, released) :]


def recorded_by(checkout: Checkout, release: str) -> int:
    """How many runs the record held at the tag of `release`, none when the release holds no record."""
    try:
        held = checkout.git.file_at(f"refs/tags/{release}", RECORD, directory=checkout.root)
    except GitError as exc:
        raise audit.git_failure(checkout.root, "git cat-file", exc) from exc
    return 0 if held is None else runs_held(held, release)


def runs_held(held: bytes, release: str) -> int:
    """How many runs `held`, the record as `release` holds it, lists, or ReviewError naming the release."""
    try:
        document = json_reader.loads(held.decode("utf-8"))
    except ValueError as exc:
        raise ReviewError(f"{RECORD} in {release} cannot be read: {exc}") from exc
    # Its runs are counted and not judged, so a record whose runs later take another shape still counts.
    if not isinstance(document, dict) or not isinstance(document.get("runs"), list):
        raise ReviewError(f"{RECORD} in {release} holds no list of runs")
    return len(document["runs"])


def used(runs: Iterable[Run]) -> int:
    return sum(run.agent == ALLOWED_AGENT for run in runs)


Range = tuple[frozenset[tuple[str, str]], str]


def range_of(run: Run) -> Range:
    """What one repeat reads again: each area with the commit its range starts at, and the commit all of them end at.
    Two runs of one area up to one commit from two starts are two ranges, each with a repeat of its own."""
    return frozenset(run.started.items()), run.to


def repeat_left(record: Record, run: Run) -> list[str] | None:
    """The files the latest repeat of `run`'s range recorded after `run` left unread, or None when there is none."""
    left = None
    for other in record.runs:
        if other is run:
            left = None
        elif other.repeat and other.outcome == READ and range_of(other) == range_of(run):
            left = other.unread
    return left


def repeats(record: Record) -> list[Run]:
    """Each run that confirmed what an earlier reading of its lines missed and whose files no repeat has read, or not
    all of them, oldest first."""
    missed = [run for run in record.runs if run.outcome == READ and run.missed and run.started and not run.repeat]
    return [run for run in missed if repeat_left(record, run) != []]


def unsuccessful(record: Record, area: str) -> dict[tuple[str, str], int]:
    """How often each agent's run left `area` unread since it was last read, by the run's outcome."""
    found: dict[tuple[str, str], int] = {}
    for run in record.runs:
        if area not in run.started or run.repeat:
            continue
        if run.outcome == READ:
            found = {}
        else:
            found[run.outcome, run.agent] = found.get((run.outcome, run.agent), 0) + 1
    return found


def next_whole(checkout: Checkout, record: Record) -> tuple[str, list[str]]:
    """The part to read whole next, and its files HEAD tracks that the run is given: what the latest reading of a part
    left unread, or else the whole of the part read least recently, one never read first. Ties go in the order
    WHOLE_PARTS lists them."""
    last = {run.whole: (number, run.unread) for number, run in enumerate(record.runs) if run.outcome == READ}
    order = sorted(WHOLE_PARTS, key=lambda part: last[part][0] if part in last else -1)
    tracked = set(audit.tracked_files(checkout.git, checkout.root, checkout.head))
    files = {part: [path for path in WHOLE_PARTS[part] if path in tracked] for part in order}
    for part in order:
        left = [path for path in files[part] if part in last and path in last[part][1]]
        if left:
            return part, left
    return order[0], files[order[0]]


def joined(sizes: dict[str, int]) -> list[list[str]]:
    """The areas in as few runs of at most AREA_LINES as taking the largest first gives; a larger one goes alone."""
    runs: list[list[str]] = []
    for area in sorted(sizes, key=lambda name: -sizes[name]):
        for run in runs:
            if sum(sizes[name] for name in run) + sizes[area] <= AREA_LINES:
                run.append(area)
                break
        else:
            runs.append([area])
    return runs


def held_or_due(sizes: dict[str, int], read: set[str], left: int) -> list[str]:
    """A DUE line for each area of `sizes` in its order, or HOLD for one of `read`, those this release has read, once
    the runs named beside it leave no more than END_RUNS of the `left` the allowance still covers. The areas not in
    `read` come first, whatever is left."""
    left -= sum(area not in read for area in sizes)
    lines = []
    for area, size in sizes.items():
        held = area in read and left <= END_RUNS
        left -= area in read and not held
        lines.append(f"{'HOLD' if held else 'DUE'} {area} {size}")
    return lines


def marked(wanted: list[str], left: int) -> list[str]:
    """`wanted` with ALLOWANCE_SPENT before the first run past the `left` the allowance still covers, if any is; a
    HOLD line is no run."""
    runs = [number for number, line in enumerate(wanted) if not line.startswith("HOLD ")]
    if len(runs) <= left:
        return wanted
    first = runs[left]
    return [*wanted[:first], f"ALLOWANCE_SPENT {ALLOWANCE}", *wanted[first:]]


def due(git: GitClient, root: Path, *, end: bool) -> list[str]:
    checkout, record = Checkout(git, root), read_record(root / RECORD)
    current = this_release(checkout, record)
    spent = used(current)
    left_over = max(ALLOWANCE - spent, 0)
    lines = [f'RECORD "{RECORD}"', f"HEAD {checkout.head}", f"RUNS {spent} {ALLOWANCE}"]
    sizes: dict[str, int] = {}
    listed: dict[str, list[Listed]] = {}
    reached: dict[str, int] = {}
    for area in AREA_NAMES:
        base, left = bases(record, area)
        files = checkout.unread(area, base, left)
        listed[area], sizes[area] = files, sum(file.lines for file in files)
        threshold = RISKY_LINES if area == RISKY_AREA else AREA_LINES
        lines.append(f"AREA {area} {sizes[area]} {threshold} {base}")
        lines += [unread_line(area, file.path) for file in files if file.path in left]
        lines += [
            f"NOT_READ {area} {outcome} {agent} {count}"
            for (outcome, agent), count in unsuccessful(record, area).items()
        ]
        if sizes[area] >= threshold:
            reached[area] = sizes[area]
    # One repeat covers every run of its range.
    again = {range_of(run): f"REPEAT {' '.join(run.started)} {run.to}" for run in repeats(record)}
    wanted = [*again.values()]
    if end:
        ordinary = {area: size for area, size in sizes.items() if area != RISKY_AREA and listed[area]}
        # Documents alone are worth no run: they wait for one that reads code. A run whose code was only removed adds
        # no line and is still one.
        ends = [run for run in joined(ordinary) if any(is_code(file.path) for area in run for file in listed[area])]
        wanted += [f"END {sum(ordinary[area] for area in run)} {' '.join(run)}" for run in ends]
        if not any(run.whole and run.outcome == READ for run in current):
            wanted.append(f"WHOLE {next_whole(checkout, record)[0]}")
    else:
        # A repeat reads none of what an area holds unread, so an area it alone read is not read in this release.
        readings = [run for run in current if run.outcome == READ and not run.repeat]
        read = {area for run in readings for area in run.started if area != RISKY_AREA}
        wanted += held_or_due(reached, read, left_over - len(wanted))
    return lines + (marked(wanted, left_over) or ["NOTHING_DUE"])


def unread_line(area: str, path: str) -> str:
    return f"UNREAD {area} {audit.json_text(path)}"


# --- the prompt -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Scope:
    """What one run is given: `started`, `carried`, and `whole` as a Run holds them, `files` all it could have read, and
    `listed` the part of them its prompt lists."""

    started: dict[str, str]
    carried: dict[str, str]
    to: str
    whole: str | None
    repeat: bool
    files: list[Listed]
    listed: list[Listed]


PROMPT = """# Outside review: {title}

You are reading part of this repository for defects its own checks and reviewers missed. They run on one model family \
and share its blind spots, so judge the code for yourself rather than trusting a comment, a docstring, or a test that \
says it is right.

Change nothing: do not edit, commit, install, or open an issue. The repository's `CLAUDE.md` says how it is built; its \
instructions for making a change do not apply to you.

## What to read

{scope}

{files}

Read {each}, and whatever calls it or is called by it. Tests are left out of the list: read them \
only to see what is already checked.

## What to look for

A defect is a case where ordinary use gives a wrong result, reports success for work not done, loses or overwrites \
the user's work, or crosses a trust boundary `.github/SECURITY.md` names.{risks}

## What not to report

- An input, spelling, or file name that no file in this repository writes and no user would meet in ordinary use, such \
as a look-alike letter in a folder name or an option git accepts but nothing here passes.
- A refusal that names its reason, or a limit the code or a document already states.
- Style, naming, wording, or a test you would add, with no defect behind it.

## How to report

Write a `## Findings` section, the most serious first. For each finding give:

- a one-line title;
- the location, as `path:line`, of the code that is wrong and of the code or document it contradicts;
- what a user does, what happens, and what should happen;
- a reproduction: the commands or a short script, with its output if you ran it, or say that you only read the code;
- which of this repository's own checks should have caught it, a test, a validation policy under `tests/validation/`, \
or an audit, and why it did not.

If you find nothing, say so there. Do not fill the section with weak findings.

Then write a `## Coverage` section with one line for each file listed above. Be honest about what you did not reach: \
a file you call `not-read` is given to another reader, and one you call `read` or `skimmed` is given to nobody. Use \
exactly this form, with `read`, `skimmed`, or `not-read`:

```text
{example}
```
"""

QUOTED = (
    "Each path is a JSON string in code formatting. `A` is an added file, `M` a changed one, and `D` a deleted one."
)


def title_of(scope: Scope) -> str:
    if scope.whole is not None:
        return f"the risky files, part {scope.whole}"
    titles = {area.name: area.title for area in audit.AREAS} | {RISKY_AREA: "the risky files"}
    return " and ".join(titles[area] for area in scope.started)


def scope_text(scope: Scope) -> str:
    if scope.whole is not None:
        return (
            f"Read each file below whole, as it is at commit {scope.to}, which this clone has checked out. This is not "
            "a review of a recent change: the whole file is in question."
        )
    bases_used = list(dict.fromkeys(file.base for file in scope.listed))
    ranges = ", ".join(f"`{base}..{scope.to}`" for base in bases_used)
    return (
        f"Read what changed in {ranges}. This clone has the last commit checked out, and `{FOLDER}/{DIFF_FILE}` holds "
        f"the whole diff of the files below, so you need no git. {QUOTED}"
    )


def prompt_text(scope: Scope) -> str:
    whole = scope.whole is not None
    files = "\n".join(f"- {'' if whole else file.status + ' '}{audit.code_literal(file.path)}" for file in scope.listed)
    risky = whole or RISKY_AREA in scope.started or scope.repeat
    risks = "".join(f"\n- **{name}**: {what}" for name, what in RISKS)
    asked = f"\n\nThese files can do the most harm. Ask of each, where it applies:\n{risks}" if risky else ""
    example = f"COVERAGE read {audit.json_text(scope.listed[0].path)}"
    each = "each file" if whole else "each file with its change"
    return PROMPT.format(
        title=title_of(scope), scope=scope_text(scope), files=files, each=each, risks=asked, example=example
    )


def area_scope(checkout: Checkout, record: Record, areas: Sequence[str], part: str | None) -> Scope:
    started: dict[str, str] = {}
    carried: dict[str, str] = {}
    files: list[Listed] = []
    for area in areas:
        base, left = bases(record, area)
        found = checkout.unread(area, base, left)
        if not found:
            raise ReviewError(f"{area} holds no changed file to read")
        started[area] = base
        carried |= {file.path: file.base for file in found if file.base != base}
        files += found
    listed = [file for file in files if part is None or (file.path in RISKY) == (part == RISKY_AREA)]
    if not listed:
        raise ReviewError(f"{' '.join(areas)} holds no changed file in its {part} part")
    return Scope(started, carried, checkout.head, None, False, files, listed)


def repeat_files(checkout: Checkout, record: Record, run: Run) -> list[Listed]:
    """What a repeat of `run` reads: the risky files the run read, or every file it read when none of them is risky;
    after a repeat that left some of those unread, them alone."""
    read = [
        file
        for area, base in run.started.items()
        for file in checkout.unread(area, base, {path: ref for path, ref in run.carried.items() if holds(area, path)})
        if file.path not in run.unread
    ]
    left = repeat_left(record, run)
    chosen = [file for file in read if file.path in RISKY] or read
    return [file for file in chosen if left is None or file.path in left]


def repeat_scope(checkout: Checkout, record: Record) -> Scope:
    """The oldest repeat due, over every waiting run of its range, since one repeat settles them all."""
    waiting = repeats(record)
    if not waiting:
        raise ReviewError("no run is due a repeat reading")
    run = waiting[0]
    if checkout.head != run.to:
        raise ReviewError(f"a repeat reads what the first run read, so check the clone out at {run.to}")
    same = [other for other in waiting if range_of(other) == range_of(run)]
    chosen = {file.path: file for other in same for file in repeat_files(checkout, record, other)}
    files = [chosen[path] for path in sorted(chosen)]
    carried = {path: ref for other in same for path, ref in other.carried.items() if path in chosen}
    return Scope(run.started, carried, run.to, None, True, files, files)


def whole_scope(checkout: Checkout, record: Record) -> Scope:
    part, paths = next_whole(checkout, record)
    files = [Listed(path, "", checkout.head, 0) for path in paths]
    if not files:
        raise ReviewError(f"HEAD tracks no file of the part {part}")
    return Scope({}, {}, checkout.head, part, False, files, files)


def diff_text(checkout: Checkout, scope: Scope) -> str:
    groups: dict[str, list[str]] = {}
    for file in scope.listed:
        groups.setdefault(file.base, []).append(file.path)
    return "".join(
        audit.git_output(
            checkout.git, checkout.root, ["diff", *COMMITTED_DIFF, "--end-of-options", base, scope.to, "--", *batch]
        )
        for base, paths in groups.items()
        for batch in audit.pathspec_batches(paths)
    )


def refuse_unless_throwaway(git: GitClient, root: Path, clone: Path) -> None:
    """ReviewError unless `clone` is the top of a Git checkout with a Git directory of its own, which neither this
    checkout, its main checkout, nor another worktree of either is."""
    options = ["--show-toplevel", "--git-common-dir"]
    try:
        found = git.rev_parse_paths(options, directory=clone)
        own = git.rev_parse_paths(options, directory=root)
    except GitError as exc:
        raise audit.git_failure(clone, "git rev-parse", exc) from exc
    if found is None or path_key(found[0], resolve=True) != path_key(clone, resolve=True):
        raise ReviewError(f"{clone.as_posix()} is not the top of a Git checkout")
    if own is not None and path_key(found[1], resolve=True) == path_key(own[1], resolve=True):
        raise ReviewError(
            f"{clone.as_posix()} is a checkout this one shares its Git directory with, not a throwaway clone"
        )


def write_prompt(clone: Path, scope: Scope, diff: str | None) -> list[str]:
    folder = resolved_path(clone) / FOLDER
    run = {
        "from": scope.started,
        "carried": scope.carried,
        "to": scope.to,
        "whole": scope.whole,
        "repeat": scope.repeat,
        "files": [file.path for file in scope.files],
        "id": secrets.token_hex(16),
    }
    text = prompt_text(scope)
    try:
        folder.mkdir()
    except FileExistsError as exc:
        raise ReviewError(f"{folder.as_posix()} already holds a prompt; give each run a new clone") from exc
    except OSError as exc:
        raise ReviewError(f"cannot make {folder.as_posix()}: {exc.strerror or exc}") from exc
    lines = [f'PROMPT "{(folder / PROMPT_FILE).as_posix()}"']
    try:
        if diff is not None:
            (folder / DIFF_FILE).write_text(diff, encoding="utf-8", errors="replace", newline="\n")
            lines.append(f'DIFF "{(folder / DIFF_FILE).as_posix()}"')
        (folder / PROMPT_FILE).write_text(text, encoding="utf-8", errors="replace", newline="\n")
        # Last, so a folder `record` can read holds a whole prompt.
        json_writer.write(folder / RUN_FILE, run)
    except (OSError, json_writer.JsonWriteRefused) as exc:
        raise ReviewError(f"cannot write the prompt in {folder.as_posix()}; give the run a new clone: {exc}") from exc
    return lines


Choose = Callable[[Checkout, Record], Scope]


def prompt(git: GitClient, root: Path, clone: Path, choose: Choose) -> list[str]:
    """Write the prompt of the scope `choose` takes from the record of `root` and the commit `clone` has checked out."""
    record = read_record(root / RECORD)
    refuse_unless_throwaway(git, root, clone)
    checkout = Checkout(git, clone)
    scope = choose(checkout, record)
    lines = [f"HEAD {scope.to}"]
    lines += [f"WHOLE {scope.whole}"] if scope.whole else [f"RANGE {area} {ref}" for area, ref in scope.started.items()]
    lines.append(f"FILES {len(scope.listed)}")
    return lines + write_prompt(clone, scope, None if scope.whole else diff_text(checkout, scope))


# --- recording a run ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Result:
    """What a run gave: the outcome the caller names for a run that ended early, or its report and counts."""

    agent: str
    minutes: int
    outcome: str | None
    report: Path | None
    counts: tuple[int | None, int | None, int | None]


@dataclass(frozen=True)
class Prompted:
    """What the prompt command left in the clone of the scope it wrote a prompt for."""

    started: dict[str, str]
    carried: dict[str, str]
    to: str
    whole: str | None
    repeat: bool
    files: list[str]
    id: str


def read_run(path: Path) -> Prompted:
    """The scope the prompt command left at `path`, in the clone, or ReviewError."""
    name = path.as_posix()
    item = load_json(path, name)
    if not isinstance(item, dict) or set(item) != RUN_KEYS:
        raise ReviewError(f"{name} must have exactly {', '.join(sorted(RUN_KEYS))}")
    fault = scope_fault(item)
    if fault is None and not (is_paths(item["files"]) and item["files"]):
        fault = "has files that are not a list of paths"
    if fault is not None:
        raise ReviewError(f"{name} {fault}")
    return Prompted(**{"started" if key == "from" else key: value for key, value in item.items()})


def covered(report: str) -> set[str]:
    """Each path a COVERAGE line of the report calls read or skimmed, whatever quoting or list mark surrounds it."""
    found = set()
    for line in text_lines(report):
        match = COVERAGE.fullmatch(line)
        if match is None or match[1] == "not-read":
            continue
        path = match[2].strip().strip("`").strip()
        quoted = QUOTED_PATH.match(path)
        try:
            found.add(json_reader.loads(quoted[0]) if quoted else path)
        except ValueError:
            # No JSON string after all, so the path as the agent wrote it between the quotes.
            found.add(path.strip('"'))
    return found


def judged(result: Result, files: list[str]) -> tuple[str, tuple[int, int, int], list[str]]:
    """The run's outcome, its counts, and the files it left unread, which only a reading names."""
    reported, confirmed, missed = result.counts
    if result.outcome is not None:
        if result.report is not None or result.counts != (None, None, None):
            raise ReviewError(f"a run that {result.outcome} takes no report and no counts")
        return result.outcome, (0, 0, 0), []
    if result.report is None or reported is None or confirmed is None or missed is None:
        raise ReviewError(
            "a run that ended needs --report, --reported, --confirmed, and --missed; name one that did not with "
            "--outcome"
        )
    fault = count_fault(reported, confirmed, missed)
    if fault is not None:
        raise ReviewError(f"the run {fault}")
    try:
        text = file_presence.read_regular(result.report).decode("utf-8", errors="replace")
    except OSError as exc:
        raise ReviewError(f"cannot read the report {result.report.as_posix()}: {exc.strerror or exc}") from exc
    unread = sorted(set(files) - covered(text))
    if len(unread) == len(set(files)) or (reported == 0 and result.minutes < QUIET_MINUTES):
        return SHORT, (reported, confirmed, missed), []
    return READ, (reported, confirmed, missed), unread


def already_recorded(record: Record, run: Run) -> bool:
    """Whether the record holds `run`, as one recorded by a command that ended before it said so; ReviewError when it
    holds the run with another result. The day it was recorded on may differ."""
    for number, other in enumerate(record.runs, start=1):
        if other.id == run.id:
            if replace(other, date=run.date) != run:
                raise ReviewError(
                    f"{RECORD} already holds this run with another result, as run {number}; correct it there"
                )
            return True
    return False


def ignore_interrupts() -> None:
    """Have Ctrl+C do nothing for the rest of the process, which then ends as it would have."""
    signal.signal(signal.SIGINT, lambda _number, _frame: None)


def record_run(git: GitClient, root: Path, clone: Path, result: Result, today: Callable[[], date]) -> list[str]:
    """Append the run the prompt in `clone` was given to the record, once however often it is asked, and return the
    lines that say so. Once those are made, and before the write, Ctrl+C is ignored for the rest of the process, which
    would otherwise say it was interrupted, and so recorded nothing, with the run in the record."""
    top, main_checkout = audit.checkout_top(git, root)
    if main_checkout:
        raise ReviewError(
            f"{top.as_posix()} is the main checkout; record the run in a worktree, through a pull request"
        )
    given = read_run(clone / FOLDER / RUN_FILE)
    checkout = Checkout(git, top)
    if not checkout.contains(given.to, checkout.head):
        raise ReviewError(f"HEAD does not hold {given.to}, which the run read; record it where that commit is merged")
    outcome, (reported, confirmed, missed), unread = judged(result, given.files)
    run = Run(
        date=today().isoformat(),
        agent=result.agent,
        minutes=result.minutes,
        outcome=outcome,
        reported=reported,
        confirmed=confirmed,
        missed=missed,
        started=given.started,
        carried=given.carried,
        to=given.to,
        whole=given.whole,
        repeat=given.repeat,
        unread=unread,
        id=given.id,
    )
    lines = [f"RECORDED {outcome} {' '.join(run.subject())} {run.agent}"]
    for name in unread:
        area = next((area for area in run.started if holds(area, name)), given.whole or "")
        lines.append(unread_line(area, name))
    with audit.record_lock(git, top):
        record = read_record(top / RECORD)
        recorded = already_recorded(record, run)
        written = record if recorded else Record(record.start, [*record.runs, run])
        # Every line is made before the write, so a command that prints FAILED has recorded nothing.
        lines.append(f"RUNS {used(this_release(checkout, written))} {ALLOWANCE}")
        ignore_interrupts()
        if not recorded:
            write_record(top, written)
    return lines
