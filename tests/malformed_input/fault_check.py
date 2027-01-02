"""The run machinery of the fault corpus: one command of an entry point, run as its own program under one environment
fault in a throwaway fixture, and judged.

fault_runner.py runs the command under the fault and stops it, past any handler, if it starts a program other than
git or the process probe fault_runner's PROBE_PROGRAMS names, macOS's /bin/ps, forks, opens a network connection, or
writes outside the temporary folder and the runtime folder private_folder keeps a script's state in,
`private_folder.base()`, or inside this checkout, even where the temporary folder holds it. A run
must reach its fault and end with a nonzero exit its docstring's exit table names, a line that names what failed and
is its refusal, FAILED, led by a word its docstring names, or argparse's usage error at exit 2, which a remedy line may
follow, no traceback, and the home, the work folder, and the outputs and changed files the driver names as it found
them, a read-only file it could not change among them, but for the empty file a lock it took leaves on Windows
(less_lock_files). A change fault the driver's refused_alone names is held to the
faulted file alone as it found it, a refusal naming it, and no FAILED line. changed runs a command with no fault and
names each file the driver lists as changed that the run left as it found it. The suites
test_faults_<group>.py run every driver's runs of their group of faults, so the runner deals each group to a leg of
its own; test_faults.py holds the coverage and the harness's own tests.
"""

from __future__ import annotations

import ast
import atexit
import functools
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "validation"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import corpus
import exit_status_table
import exit_tables
import faults
import file_lock
import file_presence
import private_folder
from fault_table import (
    DIRECTORY,
    FAULTS,
    FIFO,
    FILE_FOR_FOLDER,
    GH_FAILURE,
    GIT_EXIT,
    GIT_TIMEOUT,
    LATER_GIT,
    LINK_TO_NOTHING,
    MISSING,
    READ_ONLY,
    READ_ONLY_FOLDER,
    STAT_RAISES,
    UNREADABLE,
    Driver,
    Fixture,
    git_environment,
)
from skill_roots import sibling_scripts
from validation_support import parse_python, repository_files

from deployer.paths import Paths
from tools import audit_areas

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

import review_io

REPOSITORY = Path(__file__).resolve().parents[2]
RUNNER = Path(__file__).with_name("fault_runner.py")
SKILL_CORE = Path("skills") / "ejryan89-skill-core" / "scripts"
# How long one run may take before the suite stops it, far past any refusal.
TIMEOUT = 120
# The same for a run at a FIFO, where a command that opens it waits for as long as it is let.
FIFO_TIMEOUT = 30
TRACEBACK = "Traceback (most recent call last)"
# How many changed paths a problem names before it says there are more.
CHANGES_SHOWN = 10
# The variables a run never inherits, since each names a real session, configuration, or account.
NOT_INHERITED = re.compile(
    r"^(?:CLAUDE|CODEX|COPILOT|CODE_REVIEW|GITHUB|GH|GIT|ANTHROPIC|OPENAI)_|^HOME$|^USERPROFILE$"
)
Run = tuple[Driver, str, str | None]
# argparse's usage error, as ArgumentParser.error prints it: the program's name, then `error:` and the message.
USAGE_ERROR = re.compile(r"^\S+: error: \S")


def runs_of(*kinds: str) -> list[Run]:
    """Every driver's runs of the given faults, each with the input it is placed at, or None for git's and gh's. A
    fault that refuses this platform or user nothing is listed all the same: its suite skips its runs."""
    return [(driver, fault, path) for driver in faults.DRIVERS for fault, path in driver.runs() if fault in kinds]


def run_ids(runs: list[Run]) -> list[str]:
    """Each run's test ID: the driver, the fault, and the input's file name. Where drivers sharing a name would give
    one ID, as two forms of one command do, each follows its name with the first of its arguments the others do not
    all share, or with its place among them, numbered from one, where that argument leaves two alike or it has none; a
    run no other driver's run shares an ID with keeps the plain one."""

    def identifier(driver: Driver, label: str, fault: str, path: str | None) -> str:
        name = f"{driver.name} {label}" if label else driver.name
        return f"{name}-{fault}-{Path(path).name if path else ''}".rstrip("-")

    def telling(driver: Driver, group: list[Driver]) -> str:
        width = max(len(each.arguments) for each in group)
        cells = [[*each.arguments, *[""] * (width - len(each.arguments))] for each in group]
        index = next((column for column in range(width) if len({cell[column] for cell in cells}) > 1), None)
        place = next(position for position, each in enumerate(group) if each is driver)
        labels = [cell[index] for cell in cells] if index is not None else []
        if not labels or not labels[place] or labels.count(labels[place]) > 1:
            return f"#{place + 1}"
        return labels[place]

    plain = [identifier(driver, "", fault, path) for driver, fault, path in runs]
    sharing: dict[str, list[Driver]] = {}
    for (driver, _, _), each in zip(runs, plain, strict=True):
        group = sharing.setdefault(each, [])
        if not any(member is driver for member in group):
            group.append(driver)
    return [
        each if len(sharing[each]) == 1 else identifier(driver, telling(driver, sharing[each]), fault, path)
        for (driver, fault, path), each in zip(runs, plain, strict=True)
    ]


@functools.cache
def shared_checkout() -> Path:
    """A copy of this checkout, every file a commit could hold, committed once in a repository of its own, made once
    for the suite process and removed when it ends. Every file copied is committed, one an ignore rule names included,
    so restored, which removes every file the commit does not hold, never removes one. Resolved, so the copy is named
    by the path a script resolves, not a Windows short name of the temporary folder. The folder's own cleanup removes
    it, which clears the read-only flag Windows git sets on a repository's objects, where a bare rmtree is refused."""
    folder = tempfile.TemporaryDirectory(prefix="fault-checkout ")
    atexit.register(folder.cleanup)
    temporary = Path(folder.name).resolve()
    root = temporary / "checkout"
    for path in repository_files(REPOSITORY):
        target = root / path.relative_to(REPOSITORY)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    home = temporary / "home"
    home.mkdir()
    fixture = Fixture(temporary, home, root, root)
    fixture.git("init", "-q", "-b", "main")
    fixture.git("add", "-A", "--force")
    fixture.git("commit", "-q", "-m", "checkout")
    return root


def tree(path: Path) -> dict[str, bytes | None]:
    """Every entry at and below path by its path: a file's bytes, or None for a folder or one this process cannot
    read; an empty mapping for a path that is not there, one below a file included. A path it cannot stat, and a folder
    it cannot list, raise, never read as absent or empty, since a change made there would then pass unseen."""
    try:
        os.lstat(path)
    except file_presence.ABSENT:
        return {}
    if path.is_file():
        return {path.as_posix(): path.read_bytes()}
    found: dict[str, bytes | None] = {path.as_posix(): None}
    for entry in corpus.entries(path):
        try:
            found[entry.as_posix()] = entry.read_bytes() if entry.is_file() else None
        except OSError:
            found[entry.as_posix()] = None
    return found


def nowhere(path: Path) -> Path:
    """Where the link-to-nothing fault's link at path leads: a file beside it that is not there, which a run that
    writes through the link would create."""
    return path.with_name(f"{path.name}.nowhere")


# What the file in a folder's place holds, which a run must leave as it was, and how long ago it was written, past the
# time after which a command judges a lock or a record it finds left behind.
KEPT_TEXT = "text of the user's\n"
KEPT_AGE_SECONDS = 7 * 24 * 60 * 60


@contextmanager
def file_for_folder(path: Path) -> Iterator[None]:
    """A regular file in the place of the folder at path while the context lasts, the folder set aside meanwhile, and
    put back afterwards. For a folder that is not there yet, such as a lock's, which a run makes, the folders above it
    are made and stay, and the file is removed afterwards."""
    there = os.path.lexists(path)
    assert not there or is_folder(path), f"{path} is a file already once the fixture is built, or a link"
    with tempfile.TemporaryDirectory(prefix="fault aside ") as aside:
        kept = Path(aside) / path.name
        if there:
            path.rename(kept)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(KEPT_TEXT, encoding="utf-8")
        written = time.time() - KEPT_AGE_SECONDS
        os.utime(path, (written, written))
        try:
            yield
        finally:
            if is_folder(path):
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
            if there:
                path.parent.mkdir(parents=True, exist_ok=True)
                kept.rename(path)


@contextmanager
def placed(fault: str, path: Path | None) -> Iterator[None]:
    """The fault at path while the context lasts, and the file as it was afterwards, with nothing left where a link to
    nothing led."""
    if path is None or fault == STAT_RAISES:
        yield
        return
    if fault == FILE_FOR_FOLDER:
        with file_for_folder(path):
            yield
        return
    assert path.is_file(), f"the input {path} is no file once the fixture is built"
    original = path.read_bytes()
    if fault == READ_ONLY:
        with read_only(path):
            yield
        return
    if fault == READ_ONLY_FOLDER:
        with read_only(path.parent):
            yield
        return
    try:
        if fault == UNREADABLE:
            with corpus.denied(path):
                yield
            return
        path.unlink()
        if fault == DIRECTORY:
            path.mkdir()
        elif fault == FIFO:
            os.mkfifo(path)  # type: ignore[attr-defined, unused-ignore]  # POSIX only: Windows has no os.mkfifo
        elif fault == LINK_TO_NOTHING:
            path.symlink_to(nowhere(path))
        yield
    finally:
        if fault in {DIRECTORY, FIFO, MISSING, LINK_TO_NOTHING}:
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            elif os.path.lexists(path):
                path.unlink()
            if fault == LINK_TO_NOTHING and os.path.lexists(nowhere(path)):
                nowhere(path).unlink()
            path.write_bytes(original)


@contextmanager
def read_only(path: Path) -> Iterator[None]:
    """The file or folder at path read-only while the context lasts, every write permission cleared, which Windows reads
    as a file's read-only attribute, and its mode as it was afterwards."""
    mode = stat.S_IMODE(path.stat().st_mode)
    path.chmod(mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))
    try:
        yield
    finally:
        path.chmod(mode)


@contextmanager
def restored(fixture: Fixture, used: bool) -> Iterator[None]:
    """The fixture's checkout copy put back at its commit after the context, when the driver runs from it, whatever
    its prepare or its run changed in it, so the next run of the suite process reads it as it was. A driver that does
    not run from the copy reads and writes only its own fixture, so the copy needs no putting back.

    Its git folder but its objects is put back byte for byte, so a ref, a tag, HEAD, the index, the configuration, a
    hook, and a reflog a run made or changed are as they were. Then the work tree is checked out from the index, and
    every file the index does not hold is removed, an ignored one included, since the copy commits every file it
    holds. Checking out a changed file refreshes the index's record of the file's stat, and nothing else. A run's new
    objects are left, since no ref the copy holds names one.

    A git folder that is a link, or that cannot be listed, read, or written, raises, which fails the run: before the
    context, so the run never starts; after it, once the work tree has still been checked out and cleaned, so only
    what the git folder holds may stay as the run left it, and the failure names it."""
    state = git_state(fixture.checkout) if used else {}
    try:
        yield
    finally:
        if used:
            try:
                put_back(fixture.checkout, state)
            finally:
                fixture.git("checkout", "-q", "--", ".", folder=fixture.checkout)
                fixture.git("clean", "-ffdxq", folder=fixture.checkout)


def git_entries(checkout: Path) -> list[Path]:
    """Every entry of a repository's git folder but its objects, sorted, links listed and never followed. A git folder
    that is a link, or no folder, raises, since putting it back would write through it."""
    folder = checkout / ".git"
    if not is_folder(folder):
        raise OSError(f"{folder} is a link or no folder, where the copy's git folder is a folder of its own")
    return [entry for entry in corpus.entries(folder) if entry.relative_to(folder).parts[0] != "objects"]


def is_folder(path: Path) -> bool:
    return path.is_dir() and not path.is_symlink()


def git_state(checkout: Path) -> dict[str, bytes | None]:
    """Every entry of a repository's git folder but its objects, by its path: a file's bytes, or None for a folder.
    A file it cannot read, a link among them, raises, never read as absent."""
    return {entry.as_posix(): None if is_folder(entry) else _file_bytes(entry) for entry in git_entries(checkout)}


def _file_bytes(path: Path) -> bytes:
    if path.is_symlink():
        raise OSError(f"{path} is a link, where the copy's git folder holds none")
    return path.read_bytes()


def put_back(checkout: Path, state: dict[str, bytes | None]) -> None:
    """A repository's git folder but its objects as git_state found it: each entry it did not hold removed, each folder
    it held made, and each file it held written where it is not that file with those bytes, a link or a folder in its
    place removed first, never written through."""
    for path in reversed(git_entries(checkout)):
        name = path.as_posix()
        if name in state and not path.is_symlink() and is_folder(path) == (state[name] is None):
            continue
        if is_folder(path):
            shutil.rmtree(path)
        else:
            path.unlink()
    for name, content in sorted(state.items()):
        path = Path(name)
        if content is None:
            path.mkdir(exist_ok=True)
        elif not path.is_file() or path.read_bytes() != content:
            path.write_bytes(content)


def environment(fixture: Fixture, driver: Driver) -> dict[str, str]:
    """What a run's command sees: the fixture's git environment, without a variable that names a real session or
    account, and the driver's own."""
    values = fixture.values()
    inherited = {key: value for key, value in git_environment(fixture).items() if not NOT_INHERITED.match(key)}
    git = {key: value for key, value in git_environment(fixture).items() if key.startswith("GIT_")}
    return {
        **inherited,
        **git,
        "HOME": str(fixture.home),
        "USERPROFILE": str(fixture.home),
        "PYTHONDONTWRITEBYTECODE": "1",
        **{key: value.format(**values) for key, value in driver.environment.items()},
    }


def evidence(fault: str, target: Path | None) -> tuple[str, ...]:
    """The words a refusal of the fault holds, any one of them, so it names what failed rather than reading the fault
    as something that is not there: git's reason, its time limit, gh's answer, or the file's name."""
    if fault == GIT_EXIT:
        return ("bad config",)
    if fault == GIT_TIMEOUT:
        # GitClient's words for a command past its limit, and for a stream that gave no output or did not exit in time.
        return ("did not finish", "timed out", "timeout", "gave no output for", "had not exited after")
    if fault == GH_FAILURE:
        return ("Validation Failed", "422")
    assert target is not None
    if fault == READ_ONLY_FOLDER:
        # The folder refuses a change to anything in it, so the run may meet it at any of its entries first.
        return (target.parent.name, *sorted(entry.name for entry in target.parent.iterdir()))
    return (target.name,)


def judged(
    docstring: str,
    fault: str,
    target: Path | None,
    finished: subprocess.CompletedProcess[str],
    record: dict[str, Any],
    gap: str = "",
) -> list[str]:
    """What is wrong with a run's end, judged against its entry point's docstring: a stop, a fault never reached, an
    exit 0 or one the table does not name, a traceback, output that never names what failed, or no line naming it
    that is a refusal, as refuses reads one. A run its driver's refusal_gaps names, with the open issue that gives it a
    refusal line, is held to every check but the last, and fails once that check passes, so the gaps only shrink;
    tests/validation/known_failures.py holds each gap's issue open, as it holds a known failure's."""
    problems: list[str] = []
    if record["stopped"]:
        problems.append(f"the harness stopped it: {record['stopped']}")
    if not record["reached"]:
        problems.append("it never reached the fault: the driver's arguments or inputs do not reach it")
    try:
        table = exit_status_table.exit_table(docstring)
    except exit_status_table.TableUnreadable as error:
        table = {}
        problems.append(f"its docstring {error}")
    if record["exit"] == 0:
        problems.append("it exited 0, as if nothing were wrong")
    elif record["exit"] not in table and not record["stopped"]:
        problems.append(f"it exited {record['exit']}, which its exit table does not name")
    output = finished.stdout + finished.stderr
    if TRACEBACK in output:
        problems.append("it printed a traceback")
    words = evidence(fault, target)
    lines = [line for line in output.splitlines() if line.strip()]
    naming = [line for line in lines if named(line, words)]
    if not lines:
        problems.append("it printed nothing")
    elif not naming:
        problems.append(f"its output never names what failed ({' or '.join(map(repr, words))})")
    else:
        refused = any(refuses(line, docstring, record["exit"]) for line in naming)
        if not refused and not gap:
            problems.append(
                "no line naming what failed is its refusal: none is FAILED, starts with a word its docstring names, "
                "or is argparse's usage error at exit 2"
            )
        elif refused and gap:
            problems.append(f"its refusal gap is closed, so the driver's refusal_gaps entry goes: {gap}")
    return problems


def answers(driver: Driver, fault: str, path: str) -> bool:
    """Whether the driver's command reads what the fault puts at the input as an answer, so the run is held to
    read_as_absent rather than to a refusal: a link to nothing where a missing file is one, or a FIFO where a directory
    is."""
    return (fault == LINK_TO_NOTHING and driver.absent_is_an_answer(path)) or (
        fault == FIFO and driver.another_kind_is_an_answer(path)
    )


def read_as_absent(docstring: str, finished: subprocess.CompletedProcess[str], record: dict[str, Any]) -> list[str]:
    """What is wrong with a run that may read what the fault put at its input as an answer: a stop, a fault never
    reached, an exit its exit table does not name, or a traceback. It may succeed and write, as it does with the file
    missing, so only written_through judges what it wrote."""
    problems: list[str] = []
    if record["stopped"]:
        problems.append(f"the harness stopped it: {record['stopped']}")
    if not record["reached"]:
        problems.append("it never reached the fault: the driver's arguments or inputs do not reach it")
    try:
        table = exit_status_table.exit_table(docstring)
    except exit_status_table.TableUnreadable as error:
        table = {}
        problems.append(f"its docstring {error}")
    if record["exit"] not in table and not record["stopped"]:
        problems.append(f"it exited {record['exit']}, which its exit table does not name")
    if TRACEBACK in finished.stdout + finished.stderr:
        problems.append("it printed a traceback")
    return problems


# The words a refusal of something of another kind in a file's place uses, which a link to nothing, read as the file
# missing, never draws.
OTHER_KIND = ("not a file", "not a folder", "not a directory")


def named_another_kind(fault: str, finished: subprocess.CompletedProcess[str]) -> list[str]:
    """A problem when a run under the link-to-nothing fault names what it met as something of another kind, where the
    link reads as the file missing."""
    if fault != LINK_TO_NOTHING:
        return []
    output = (finished.stdout + finished.stderr).casefold()
    words = [word for word in OTHER_KIND if word in output]
    return [f"it named the link to nothing {words[0]!r}, never reading it as the file missing"] if words else []


def written_through(fault: str, target: Path | None) -> list[str]:
    """A problem when a run under the link-to-nothing fault wrote through the link, creating the file it leads to."""
    if fault != LINK_TO_NOTHING or target is None or not os.path.lexists(nowhere(target)):
        return []
    return [f"it wrote through the link to nothing at {target.name}, creating {nowhere(target).name}"]


def refuses(line: str, docstring: str, code: int) -> bool:
    """Whether a line is a refusal's form: a FAILED line, one led by an upper-case word of two letters or more its
    docstring names, such as ERROR or a finding's, never a capital alone, such as the "A" or "I" that opens a prose
    line and that nearly every docstring holds, or, for a run that exits 2, argparse's usage error,
    `<program>: error: <message>`, which run_main passes through and every exit table names as a usage error. A remedy
    line may follow it, as the deployer's does, so it need not be the last."""
    first = line.split()[0].rstrip(":")
    return (
        first == "FAILED"
        or (
            sum(map(str.isalpha, first)) > 1
            and first.isupper()
            and re.search(rf"(?<![\w-]){re.escape(first)}(?![\w-])", docstring) is not None
        )
        or (code == exit_tables.USAGE and USAGE_ERROR.match(line) is not None)
    )


def named(line: str, words: tuple[str, ...]) -> bool:
    """Whether a line names what failed: any one of the fault's evidence words."""
    return any(word.casefold() in line.casefold() for word in words)


def shown(name: str, root: Path) -> str:
    """A changed path as a problem names it: below the fixture root when it lies there, else whole."""
    path = Path(name)
    return path.relative_to(root).as_posix() if path.is_relative_to(root) else path.as_posix()


def run_entry(
    entry: Path,
    arguments: list[str],
    fault: str,
    target: Path | None,
    fixture: Fixture,
    variables: dict[str, str],
    repository: Path = REPOSITORY,
    writable: Path | None = None,
    more: Mapping[str, Any] | None = None,
) -> tuple[subprocess.CompletedProcess[str], dict[str, Any]]:
    """Run an entry point through fault_runner.py under the fault, in the fixture's work folder, and return how it
    ended and the runner's record. The run may write in `writable`, unless a caller names another the temporary folder
    and the folder private_folder keeps a script's state across runs in, the runtime directory where one is set, and
    never in this checkout, which lies under the temporary folder when the mutation gate runs the suite in a throwaway
    worktree. `more` is what a fault adds to the runner's run file."""
    record_file = fixture.root / "record.json"
    spec = {
        "entry": str(entry),
        "arguments": arguments,
        "fault": fault,
        "target": str(target) if target else None,
        "writable": [str(writable)] if writable else [tempfile.gettempdir(), str(private_folder.base())],
        "protected": [str(REPOSITORY)],
        "path": [str(repository / SKILL_CORE)],
        "repository": str(repository),
        "record": str(record_file),
        **(more or {}),
    }
    spec_file = fixture.root / "run.json"
    spec_file.write_text(json.dumps(spec), encoding="utf-8")
    allowed = FIFO_TIMEOUT if fault == FIFO else TIMEOUT
    try:
        finished = subprocess.run(
            [sys.executable, "-B", str(RUNNER), str(spec_file)],
            cwd=fixture.work,
            env=variables,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=allowed,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise AssertionError(f"{entry.name} under {fault} was still running after {allowed} seconds") from None
    assert record_file.is_file(), f"the runner wrote no record:\n{finished.stdout}\n{finished.stderr}"
    return finished, json.loads(record_file.read_text(encoding="utf-8"))


def changed_names(
    before: dict[str, dict[str, bytes | None]], after: dict[str, dict[str, bytes | None]], target: Path | None
) -> list[str]:
    """Each entry a run added, removed, or changed in the folders watched, in order, the fault's own aside."""
    return sorted(
        {
            name
            for folder in before
            for name in before[folder].keys() | after[folder].keys()
            if target is None or not Path(name).is_relative_to(target)
            if before[folder].get(name, b"\0absent") != after[folder].get(name, b"\0absent")
        }
    )


def changes(
    before: dict[str, dict[str, bytes | None]],
    after: dict[str, dict[str, bytes | None]],
    target: Path | None,
    root: Path,
) -> list[str]:
    """A problem naming each entry changed_names gives."""
    changed = changed_names(before, after, target)
    more = " and more" if len(changed) > CHANGES_SHOWN else ""
    shown_names = [shown(name, root) for name in changed[:CHANGES_SHOWN]]
    return [f"it changed {shown_names}{more} before it refused"] if changed else []


# What a review lock adds to the name of its folder to name the file it locks.
HELD_SUFFIX = review_io.ResourceLock(Path("lock"), place="").file_lock_path.name.removeprefix("lock")

# The file github_activity_report locks beside `history.csv`, the history its driver names in the work folder.
HISTORY_LOCK = ".history.csv.lock"

# The file outside_review.py's record locks, in the Git directory of the linked worktree its driver makes in the work
# folder.
RECORDS_LOCK = Path("hub", ".git", "worktrees", "linked", audit_areas.load().RECORD_LOCK)


def less_lock_files(
    before: dict[str, dict[str, bytes | None]], after: dict[str, dict[str, bytes | None]], home: Path, work: Path
) -> dict[str, dict[str, bytes | None]]:
    """`after` less each empty file a lock the run took left, where a release deletes none, as on Windows
    (`file_lock.DELETES_AT_RELEASE`): one that was not there before, where the deployment lock under `home`, a review
    lock, the lock of the activity report's history in `work`, or the lock of the records the linked worktree in `work`
    tracks, in that worktree's own Git directory, names the file it locks."""
    if file_lock.DELETES_AT_RELEASE:
        return after
    exact = {Paths(REPOSITORY, home).lock_file, work / HISTORY_LOCK, work / RECORDS_LOCK}

    def left(folder: str, name: str, content: bytes | None) -> bool:
        path = Path(name)
        named = path in exact or path.name.endswith(HELD_SUFFIX)
        return named and content == b"" and name not in before[folder]

    return {
        folder: {name: content for name, content in entries.items() if not left(folder, name, content)}
        for folder, entries in after.items()
    }


def reached_at(fault: str, target: Path | None) -> Path | None:
    """Where the runner notes a run reaching the fault: the folder for the read-only folder fault, which a run meets at
    whichever of the folder's entries it reaches first, and otherwise the fault's own path."""
    return target.parent if fault == READ_ONLY_FOLDER and target is not None else target


def stopped_part_way(finished: subprocess.CompletedProcess[str]) -> list[str]:
    """A problem when a run that refuses a file alone, changing the rest, printed a FAILED line, its stop part way."""
    failed = [line for line in (finished.stdout + finished.stderr).splitlines() if line.startswith("FAILED")]
    return [f"it stopped part way, though it refuses that file alone: {failed[0]!r}"] if failed else []


def fixture_for(root: Path, checkout: Path) -> Fixture:
    """A fixture below root, with its home and work folder made."""
    fixture = Fixture(root, root / "home", root / "work", checkout)
    fixture.home.mkdir()
    fixture.work.mkdir()
    return fixture


def gh_answers(driver: Driver, fault: str) -> dict[str, dict[str, str]]:
    """What the runner's run file adds for gh: the driver's answers under a git fault, and, for a later git fault, gh's
    failure of any other request, since git must have run before it; else nothing, so a run that starts gh is
    stopped."""
    given = fault == LATER_GIT or (bool(driver.gh_answers) and fault in {GIT_EXIT, GIT_TIMEOUT})
    return {"gh_answers": dict(driver.gh_answers)} if driver.gh and given else {}


@contextmanager
def prepared(driver: Driver) -> Iterator[tuple[Fixture, Path]]:
    """A throwaway fixture the driver's prepare built, and the repository its entry point runs from, put back after."""
    checkout = shared_checkout()
    with tempfile.TemporaryDirectory(prefix="fault run ") as temporary:
        fixture = fixture_for(Path(temporary).resolve(), checkout)
        with restored(fixture, driver.from_checkout):
            if driver.prepare is not None:
                driver.prepare(fixture)
            yield fixture, checkout if driver.from_checkout else REPOSITORY


def changed(driver: Driver) -> None:
    """Run a command that lists the files it changes with no fault, and fail naming each listed file the run left as it
    found it, or a stop or a traceback: a file it never reaches would let its change faults pass unmet."""
    with prepared(driver) as (fixture, repository):
        values = fixture.values()
        listed = [Path(each.format(**values)) for each in driver.changes]
        before = [tree(each) for each in listed]
        finished, record = run_entry(
            repository / driver.entry,
            [argument.format(**values) for argument in driver.arguments],
            "none",
            None,
            fixture,
            environment(fixture, driver),
            repository,
        )
        after = [tree(each) for each in listed]
    problems = [
        f"it left {shown(each.as_posix(), fixture.root)} as it found it"
        for each, old, new in zip(listed, before, after, strict=True)
        if old == new
    ]
    if record["stopped"]:
        problems.append(f"the harness stopped it: {record['stopped']}")
    if TRACEBACK in finished.stdout + finished.stderr:
        problems.append("it printed a traceback")
    assert problems == [], (
        f"{driver.name} with no fault: {'; '.join(problems)}\n"
        f"exit {record['exit']}\nstdout:\n{finished.stdout[-2000:]}\nstderr:\n{finished.stderr[-2000:]}"
    )


def check(driver: Driver, fault: str, path: str | None) -> None:
    """Run one command of an entry point under one fault and fail with what is wrong with how it ended."""
    with prepared(driver) as (fixture, repository):
        root, values = fixture.root, fixture.values()
        target = Path(path.format(**values)) if path else None
        assert target is None or target.is_relative_to(root) or target.is_relative_to(fixture.checkout), (
            f"{path} lies outside the fixture and its checkout copy, where no fault may be placed"
        )
        alone = fault in driver.refused_alone
        named = (*driver.outputs, *driver.changes, *driver.asked)
        watched = [fixture.home, fixture.work, *(Path(each.format(**values)) for each in named)]
        if alone:
            assert target is not None, f"{driver.name} refuses {fault} alone, which is no file's fault"
            watched = [target]
        if fault == FILE_FOR_FOLDER and target is not None:
            watched.append(target)
        # A read-only file, or one in a read-only folder, stays where it was, and a file in a folder's place is the
        # user's, so each is compared with the rest; any other fault's own path is left aside, since the fault
        # itself changed it.
        aside = None if fault in {READ_ONLY, READ_ONLY_FOLDER, FILE_FOR_FOLDER} else target
        with placed(fault, target):
            before = {str(each): tree(each) for each in watched if each != aside}
            finished, record = run_entry(
                repository / driver.entry,
                [argument.format(**values) for argument in driver.arguments],
                fault,
                reached_at(fault, target),
                fixture,
                environment(fixture, driver),
                repository,
                more=gh_answers(driver, fault),
            )
            after = {str(each): tree(each) for each in watched if each != aside}
            written = written_through(fault, target)
        docstring = ast.get_docstring(parse_python(REPOSITORY / driver.entry)) or ""
        if path is not None and answers(driver, fault, path):
            problems = read_as_absent(docstring, finished, record)
        else:
            problems = judged(docstring, fault, target, finished, record, driver.refusal_gap(fault, path))
            problems += changes(before, less_lock_files(before, after, fixture.home, fixture.work), aside, root)
            problems += stopped_part_way(finished) if alone else []
        problems += written + named_another_kind(fault, finished)
    assert problems == [], (
        f"{driver.name} under {fault} ({FAULTS[fault]}){f' at {path}' if path else ''}: {'; '.join(problems)}\n"
        f"exit {record['exit']}\nstdout:\n{finished.stdout[-2000:]}\nstderr:\n{finished.stderr[-2000:]}"
    )
