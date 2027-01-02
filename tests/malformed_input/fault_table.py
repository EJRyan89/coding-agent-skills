"""The shape of the fault table test_faults.py runs: the environment faults, and one driver per command of an entry
point that the harness runs under them.

An entry point is what tests/validation/exit_tables.py finds: a module whose `__main__` block calls run_main. A driver
names one of its commands, the arguments that run it in a throwaway fixture, the files of that fixture the command
reads, which the file faults are placed at one at a time, the files it changes, each of which but the first, or the one
file of a command that changes one, the change faults are placed at, and whether it runs git or gh, which the git and gh
faults replace. faults.py gathers the drivers, grouped by area in the faults_*.py modules beside it, and names each
entry point or command the harness cannot drive, with the reason, in FAULTS_NOT_RUN.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[2]

# Every environment fault the harness places or injects, with what it is. A fault placed at a file is run once for each
# file a driver names; git's and gh's are run once for a driver that runs that program.
UNREADABLE = "unreadable"
DIRECTORY = "directory"
FIFO = "fifo"
MISSING = "missing"
LINK_TO_NOTHING = "link_to_nothing"
STAT_RAISES = "stat_raises"
FILE_FOR_FOLDER = "file_for_folder"
GIT_EXIT = "git_exit_128"
GIT_TIMEOUT = "git_timeout"
GH_FAILURE = "gh_failure"
LATER_GIT = "later_git_exit_128"
WRITE_FAILS = "write_fails"
READ_ONLY = "read_only"
READ_ONLY_FOLDER = "read_only_folder"
FILE_FAULTS = (UNREADABLE, DIRECTORY, FIFO, MISSING, LINK_TO_NOTHING, STAT_RAISES)
# A FIFO is placed only at a file a command reads: dependency_graph.py graph and review_config.py write replace one at
# the output path the user named, as they replace a file there, opening nothing and losing nothing.
# The faults placed at each file a command changes but the first, or at its one file, each one the platform reports
# before anything is written, so a command that checks every file before its first change refuses with all of them as it
# found them.
# The read-only folder fault holds on Linux and macOS alone: Windows gives a folder no permission that refuses a change
# inside it, and its read-only attribute on a folder refuses nothing, so test_faults_unchangeable.py skips it there.
# It and the unreadable fault are a mode, which stops any user but root, so fault_check.holds leaves their runs out for
# root.
CHANGE_FAULTS = (READ_ONLY, READ_ONLY_FOLDER, DIRECTORY)
# The fault placed at each folder a driver names.
FOLDER_FAULTS = (FILE_FOR_FOLDER,)
# The fault placed at each file a command changes but the first, once the earlier ones are changed: no check before the
# first change can tell it, so the command says what it had already changed.
WRITE_FAULTS = (WRITE_FAILS,)
GIT_FAULTS = (GIT_EXIT, GIT_TIMEOUT, LATER_GIT)
GH_FAULTS = (GH_FAILURE,)
FAULTS = {
    UNREADABLE: "a file the command reads, there but not readable: held by a handle that shares nothing on Windows, "
    "given no permissions elsewhere",
    DIRECTORY: "a directory in the place of a file the command reads",
    FIFO: "a FIFO with no writer in the place of a file the command reads, whose open waits until one comes, on Linux "
    "and macOS; it stands for a socket and a device too, which a check of the file's kind refuses with it",
    MISSING: "a file the command reads, removed",
    LINK_TO_NOTHING: "a symbolic link to nothing in the place of a file the command reads, which reads as the file "
    "missing: refused as a missing one is, or, where the command reads a missing one as absent, read so, and never "
    "written through to create the file it leads to",
    STAT_RAISES: "a file the command reads whose every stat raises PermissionError",
    FILE_FOR_FOLDER: "a regular file, holding text of the user's, in the place of a folder the command reads, locks, "
    "or removes, or of one above it: refused, and never read as a folder that is not there, changed, or removed",
    GIT_EXIT: "every git command exits 128 with the reason git gives for a broken checkout",
    GIT_TIMEOUT: "every git command runs past its time limit",
    GH_FAILURE: "every gh command fails with an answer GitHub gives for a request it refuses",
    LATER_GIT: "one git command after the first exits 128 with the reason git gives for a broken checkout, each in a "
    "run of its own, while every other runs",
    WRITE_FAILS: "the disk is full when the command replaces or removes a file it changes, after the earlier ones it "
    "changes, whose changes stand",
    READ_ONLY: "a file the command changes, made read-only: its owner's write permission cleared, which Windows "
    "reads as the read-only attribute; every platform refuses a replace of it through atomic_file, and Windows a "
    "delete, where Linux and macOS delete it unless the command refuses it first",
    READ_ONLY_FOLDER: "the folder holding a file the command changes, its write permission cleared, on Linux and "
    "macOS: there a folder's permission, not the file's, refuses a delete, a rename, and a new file in it, the copy "
    "an atomic replace writes beside its target included",
}


@dataclass(frozen=True)
class Fixture:
    """A throwaway fixture: its root, the home the command runs with, the folder it runs in, and the copy of this
    checkout a command run from it reads as its repository, one git commit, shared by the runs of one suite process
    and put back as it was after each."""

    root: Path
    home: Path
    work: Path
    checkout: Path

    def values(self) -> dict[str, str]:
        return {"root": str(self.root), "home": str(self.home), "work": str(self.work), "checkout": str(self.checkout)}

    def git(self, *arguments: str, folder: Path | None = None) -> None:
        """Run git in the fixture, as a suite builds a repository: not through the fault's runner."""
        subprocess.run(
            ["git", *arguments], cwd=folder or self.work, check=True, capture_output=True, env=git_environment(self)
        )

    def repository(self, files: Mapping[str, str] | None = None, folder: Path | None = None) -> Path:
        """A git repository at folder, the work folder by default, with files committed on main."""
        where = folder or self.work
        where.mkdir(parents=True, exist_ok=True)
        self.git("init", "-q", "-b", "main", folder=where)
        for name, text in (files or {"README.md": "# Fixture\n"}).items():
            path = where / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.git("add", "-A", folder=where)
        self.git("commit", "-q", "-m", "fixture", folder=where)
        return where


def git_environment(fixture: Fixture) -> dict[str, str]:
    """The environment git runs with in a fixture: its home, no system or global configuration, and an identity."""
    import os

    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("GIT_") and key not in {"HOME", "USERPROFILE", "XDG_CONFIG_HOME"}
    }
    return {
        **environment,
        "HOME": str(fixture.home),
        "USERPROFILE": str(fixture.home),
        "APPDATA": str(fixture.home / "AppData" / "Roaming"),
        "LOCALAPPDATA": str(fixture.home / "AppData" / "Local"),
        "XDG_CONFIG_HOME": str(fixture.home / ".config"),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": str(fixture.home / ".gitconfig"),
        # No automatic maintenance, which a commit can start in the background and which writes in .git while a run
        # is compared with how it found its folders.
        "GIT_CONFIG_PARAMETERS": "'maintenance.auto'='false' 'gc.auto'='0'",
        "GIT_AUTHOR_NAME": "Fixture",
        "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
        "GIT_COMMITTER_NAME": "Fixture",
        "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
        "GIT_TERMINAL_PROMPT": "0",
    }


@dataclass(frozen=True)
class Driver:
    """One command of an entry point, run under faults.

    `entry` is the entry point's path from the repository root, and `command` its subcommand, or "" for one that has
    none. `arguments` are its command line, each formatted with the fixture's `{root}`, `{home}`, `{work}`, and
    `{checkout}`, the copy of this checkout a `from_checkout` driver runs from. `prepare` builds the fixture before each
    run; `inputs` are the files below the fixture root the command reads, each run under every file fault; `changes` are
    the files it deletes, renames, or rewrites in place, in the order it changes them, each but the first, or the one
    file of a command that changes one, run under every change fault, and watched with the rest, and each but the first
    under the fault of a full disk; `folders` are the
    folders it reads, locks, or removes, each run with a regular file in its place; `git` and `gh` say it
    runs that program, so it is run under its faults. `not_run` names each fault of its kinds it is not run under, or
    `<fault> <input>` for one input or changed file alone, with the reason. A driver `from_checkout` runs the entry
    point's copy in the fixture's checkout, for a command that reads the repository it lies in; `outputs` are the files
    and folders it would write, beside the home and the work folder, which a refused run leaves as it found them.
    `inputs`, `changes`, `asked`, `folders`, and `outputs` are formatted as the arguments are.
    """

    entry: str
    command: str
    arguments: tuple[str, ...]
    prepare: Callable[[Fixture], None] | None = None
    inputs: tuple[str, ...] = ()
    git: bool = False
    gh: bool = False
    not_run: Mapping[str, str] = field(default_factory=dict)
    # Variables the command runs with beside the fixture's home, each formatted as the arguments are.
    environment: Mapping[str, str] = field(default_factory=dict)
    from_checkout: bool = False
    outputs: tuple[str, ...] = ()
    # Each input the command reads missing as an answer and then writes, or hands to a writer: a link to nothing there
    # is refused, as a missing file is elsewhere. A role's result file next-role hands to the reviewer that writes it is
    # one, since the reviewer's write would follow the link and create the file it leads to; and so is a file the user
    # keeps, such as the flag store, since a write in the link's place would leave the file it led to with nothing
    # leading to it. Each is formatted as the arguments are.
    handed_to_writer: tuple[str, ...] = ()
    # The files the command changes, in the order it changes them, each formatted as the arguments are. Each change
    # fault is placed at each but the first, or at the one file of a command that changes one, one at a time, so a
    # command that changes a file before it checks a later one is caught, whichever later one it is; an unfaulted run
    # must change every one (test_faults_unchangeable.py).
    changes: tuple[str, ...] = ()
    # The files the command, or the one that ends its work, writes only once GitHub answers, which no run here lets it
    # do, so no unfaulted run changes them. Each change fault is placed at every one: the harness stops a run that
    # starts gh, so a run that ends in a refusal asked about the file before GitHub.
    asked: tuple[str, ...] = ()
    # The folders the command reads, locks, or removes, such as a store it reads through or a lock's, each with the
    # folders above it that a user may lose with it. A folder no driver names is not faulted, a stated limit.
    folders: tuple[str, ...] = ()
    # Each change fault the command's docstring refuses for the faulted file alone, changing the rest of `changes`,
    # as a fixer that checks each file it may write does: that file must stay as it was, a refusal line name it, and
    # no FAILED line show the run stopping part way.
    refused_alone: tuple[str, ...] = ()
    # Each run whose refusal is a line led by a word its docstring does not name, by its fault, or `<fault> <input>`
    # for one input alone, with the open issue that gives it a FAILED or documented line, as `#<number> <what it
    # lacks>`, in a literal dict that tests/validation/known_failures.py reads from the source to hold the issue
    # open, so it is given by keyword alone.
    refusal_gaps: Mapping[str, str] = field(default_factory=dict, kw_only=True)
    # What gh answers under a git fault, by the last word of its command, for a command that asks GitHub before git:
    # any other gh command fails as GH_FAILURE's does.
    gh_answers: Mapping[str, str] = field(default_factory=dict, kw_only=True)
    # Each git subcommand whose failure after the first command the output does not name the reason of, and each whose
    # failure leaves a change the output does not say, with why. A run that needs neither fails as long as its entry
    # stays.
    unnamed_git: Mapping[str, str] = field(default_factory=dict, kw_only=True)
    unsaid_git: Mapping[str, str] = field(default_factory=dict, kw_only=True)

    @property
    def name(self) -> str:
        return f"{self.entry} {self.command}".strip()

    def refusal_gap(self, fault: str, path: str | None) -> str:
        """The refusal gap refusal_gaps names for one run, by its input or its fault, or "" for none. A link to nothing
        reads as the file missing, so its run has the missing file's gap."""
        if fault == LINK_TO_NOTHING:
            fault = MISSING
        return self.refusal_gaps.get(f"{fault} {path}", "") or self.refusal_gaps.get(fault, "")

    def absent_is_an_answer(self, path: str) -> bool:
        """Whether the command reads the input missing as an answer rather than a fault: `not_run` names the missing
        fault for it, with the reason, and it hands no writer the path. A link to nothing at such an input is held only
        to never being written through."""
        return (MISSING in self.not_run or f"{MISSING} {path}" in self.not_run) and path not in self.handed_to_writer

    def another_kind_is_an_answer(self, path: str) -> bool:
        """Whether the command reads something other than a file at the input as an answer rather than a fault:
        `not_run` names the directory fault for it, with the reason. A FIFO at such an input is held only to never being
        opened and waited on."""
        return DIRECTORY in self.not_run or f"{DIRECTORY} {path}" in self.not_run

    def runs(self) -> list[tuple[str, str | None]]:
        """Each fault the driver runs, with the input or the changed file it is placed at, or None for git's and gh's.
        A change fault already run at a changed file as an input's is run there once."""
        found: list[tuple[str, str | None]] = [
            (fault, path)
            for path in self.inputs
            for fault in FILE_FAULTS
            if fault not in self.not_run and f"{fault} {path}" not in self.not_run
        ]
        # Each changed file but the first, which a command that checks one file at a time as it goes changes before
        # it meets the fault at any later one; a command that changes one file is faulted at that one.
        for place in (*(self.changes[1:] or self.changes), *self.asked):
            found += [
                (fault, place)
                for fault in CHANGE_FAULTS
                if (fault, place) not in found and fault not in self.not_run and f"{fault} {place}" not in self.not_run
            ]
        found += [
            (fault, folder)
            for folder in self.folders
            for fault in FOLDER_FAULTS
            if fault not in self.not_run and f"{fault} {folder}" not in self.not_run
        ]
        found += [
            (fault, place)
            for place in self.changes[1:]
            for fault in WRITE_FAULTS
            if fault not in self.not_run and f"{fault} {place}" not in self.not_run
        ]
        found += [(fault, None) for fault in GIT_FAULTS if self.git and fault not in self.not_run]
        found += [(fault, None) for fault in GH_FAULTS if self.gh and fault not in self.not_run]
        return found
