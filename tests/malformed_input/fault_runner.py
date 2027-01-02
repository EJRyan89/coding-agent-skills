"""Run one entry point as its own program under one environment fault, for test_faults.py.

The suite starts this file with Python and a run file: a JSON object naming the entry point's path, its arguments,
the fault, the path the fault is placed at when it is a file's, the folders the run may write in, the folders it may
not write in even where those hold them, and the record file.
It runs the entry point's `__main__` block as `python <entry point>` would, with the entry point's folder first on
sys.path and its arguments in sys.argv, after it has:

- replaced git's runner, for a git fault: every git command exits 128 with a reason git gives for a broken checkout,
  or does not finish in time, as GitClient's runner reports each, and so does every git the deployer starts through
  its own tool runner when the entry point is deploy.py;
- replaced gh's runner, for a gh fault: every gh command fails with an answer GitHub gives for a request it refuses;
- made every stat of the fault's path raise PermissionError and its os.path presence checks answer False, for
  that fault;
- let git run but for the one command the run file names, for a later git fault, and noted each command it starts, and,
  where the run file gives gh's answers, replaced gh's runner with them;
- made the replace or the removal of the fault's path fail as on a full disk, for that fault;
- installed an audit hook that stops the run, past any handler the entry point has, when it starts a program other
  than git or the process probe PROBE_PROGRAMS names, macOS's /bin/ps, forks, opens a network connection, or writes,
  makes, moves, or removes anything outside the folders the run may write in or inside one it may not, so a run never
  reaches the real home, the source checkout, a model, or the network;
- noted each time the run opens, lists, or stats the fault's path, resolves a link to nothing there, or calls the
  replaced runner, so the suite knows the fault was reached.

It writes the record, `{"exit": <code>, "reached": <bool>, "stopped": <reason or null>}`, with the git commands it
started under `git` for a later git fault, and exits with the entry
point's code, or STOPPED when the hook stopped the run. The other faults, a file that cannot be read, a directory in
a file's place, a missing file, and a link to nothing, are the suite's to place before it starts this file.
"""

from __future__ import annotations

import contextlib
import errno
import io
import json
import os
import re
import runpy
import shlex
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any
from unittest import mock

# Why the __main__ block below calls main itself rather than through ejryan89-skill-core's run_main.
MAIN_ALLOWED = {
    "__main__": "it stands in for the interpreter that starts an entry point, so it sets no stream: run_main would set "
    "up the very console the entry point's own start is run to test",
}

# The exit this runner gives a run its hook stopped, which no entry point's exit table names.
STOPPED = 97
GIT_FAILURE = b"fatal: bad config line 1 in file .git/config\n"
GH_FAILURE = b"HTTP 422: Validation Failed (https://api.github.com/graphql)\n"
GIT_EXIT = 128
# The entry points that refuse an interpreter of another minor version than the Python floor's, by name. Each is shown
# the floor, so a run on a newer Python, as the weekly run on the latest release is, reaches the fault and not that
# refusal.
FLOOR_ONLY = frozenset({"local_checks.py"})
# The audit events that start a program, a fork among them, since os.spawn forks and execs outside Windows, where only
# the child would see its exec, and the two calls multiprocessing starts one with, and those that write, make, move, or
# remove a path, by the argument that names it.
STARTS = frozenset(
    {
        "subprocess.Popen",
        "_posixsubprocess.fork_exec",
        "_winapi.CreateProcess",
        "os.system",
        "os.exec",
        "os.posix_spawn",
        "os.spawn",
        "os.startfile",
        "os.fork",
        "os.forkpty",
        "pty.spawn",
    }
)
WRITES = {
    "os.mkdir": (0,),
    "os.rename": (0, 1),
    "os.remove": (0,),
    "os.rmdir": (0,),
    "os.truncate": (0,),
    "os.symlink": (0, 1),
    "os.link": (0, 1),
    "os.chmod": (0,),
    "os.utime": (0,),
    "shutil.rmtree": (0,),
    "shutil.copyfile": (1,),
    "shutil.copytree": (1,),
    "shutil.move": (1,),
}
# The changes the full disk refuses, by the argument that names the file changed.
REFUSED_CHANGES = {"os.rename": 1, "os.remove": 0}
# How many characters tempfile ends a name it makes up with, the end a canary home gives its own, and a Git object's
# name.
MADE_UP = 8
CANARY_HOME = re.compile(r"(?<=-)[0-9a-f]{12}(?![0-9A-Za-z])")
OBJECT = re.compile(r"\b[0-9a-f]{40}(?:[0-9a-f]{24})?\b")
# The listings a run reads a folder through; an open is a read too, which the hook judges in a branch of its own.
LISTINGS = frozenset({"os.listdir", "os.scandir"})
WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
GIT_NAMES = frozenset({"git", "git.exe"})
# The process probe a run may start: macOS's ps, by its own path alone, which ejryan89-skill-core's process_identity
# and job_tree read a process's state from where there is no /proc. It reads the process table and writes nothing.
PROBE_PROGRAMS = frozenset({"/bin/ps"})
# The presence checks of os.path, which answer False where a stat raises.
PRESENCE_CHECKS = ("exists", "lexists", "isfile", "isdir", "islink")


class Stopped(BaseException):
    """A run the hook stopped: a BaseException, so no handler an entry point has for Exception catches it."""


def key(path: Any) -> str | None:
    """A path as the hook compares paths: absolute, its separators normalized and its case folded on every platform, or
    None for no path. The file system is not asked whether it folds case, since the question lists a folder, which the
    hook would take for the run's own read."""
    text = path_text(path)
    return None if text is None else text.casefold()


def path_text(path: Any) -> str | None:
    """A path's absolute, normalized text, in its own case, or None for no path."""
    if isinstance(path, int) or path is None:
        return None
    try:
        text = os.fsdecode(os.fspath(path))
    except TypeError:
        return None
    return os.path.normpath(Path(text).absolute())


def program_of(program: Any, command: Any) -> str:
    """The program a start names: its executable when given, else its command's first word, read from the command
    line string Windows' Popen builds before the audit event as well as from a list."""
    if program:
        return os.fsdecode(program)
    if isinstance(command, (str, bytes)):
        words = shlex.split(os.fsdecode(command), posix=False)
        return words[0].strip('"') if words else ""
    return os.fsdecode(command[0]) if command else ""


def started_program(event: str, arguments: tuple[Any, ...]) -> str:
    """The program one of STARTS names, read from that event's own arguments: Popen's `(executable, args, cwd, env)`
    and CreateProcess's `(executable, command line, cwd)`, os.system's `(command,)`, a command line, pty.spawn's
    `(argv,)`, fork_exec's `(paths, args, env)`, the paths it tries in turn, os.spawn's `(mode, path, args, env)`, the
    path first for os.exec, os.posix_spawn, and os.startfile, and none for os.fork and os.forkpty, which name no
    program."""
    if event in {"subprocess.Popen", "_winapi.CreateProcess"}:
        return program_of(arguments[0], arguments[1])
    if event in {"os.system", "pty.spawn", "_posixsubprocess.fork_exec"}:
        return program_of(None, arguments[0])
    if event == "os.spawn":
        return program_of(arguments[1], None)
    return program_of(arguments[0], None) if arguments else ""


def forms(path: Any) -> list[str]:
    """A path's keys as the hook compares them: as given, and resolved, since a Windows temporary folder may be named
    by its short name, which a script that resolves a path names by its long one."""
    text = path_text(path)
    if text is None:
        return []
    # Resolved from the path as spelled: where the file system keeps case, its folded key names nothing.
    return list(dict.fromkeys([text.casefold(), os.path.realpath(text).casefold()]))


def within(path: str, folders: list[str]) -> bool:
    return any(path == folder or path.startswith(folder.rstrip(os.sep) + os.sep) for folder in folders)


def contents(watched: list[str]) -> dict[Path, bytes | None]:
    """What is at and below each watched path: a file's bytes, or None for a folder or a file that cannot be read."""
    found: dict[Path, bytes | None] = {}
    for top in map(Path, watched):
        below = (Path(folder, name) for folder, names, files in os.walk(top) for name in (*names, *files))
        for path in (top, *below) if top.exists() else ():
            try:
                found[path] = path.read_bytes() if path.is_file() else None
            except OSError:
                found[path] = None
    return found


class Run:
    """One run's fault, the folders it may write in, and what it has seen."""

    def __init__(self, spec: dict[str, Any]) -> None:
        self.fault: str = spec["fault"]
        self.target = key(spec.get("target"))
        self.targets = forms(spec.get("target"))
        # The run's folders, and the null device, which a program it starts takes as its stdin or stdout.
        self.writable = [found for folder in spec["writable"] for found in forms(folder)]
        # The folders no run writes in even where a writable folder holds them: the source checkout, which lies under
        # the temporary folder when the mutation gate runs the suite in a throwaway worktree.
        self.protected = [found for folder in spec["protected"] for found in forms(folder)]
        self.null = key(os.devnull)
        self.allow_git = not self.fault.startswith("git_")
        self.reached = False
        self.stopped: str | None = None
        # For a later git fault: the command to fail, as spelled gives one, None to fail none; each one started, once;
        # the folders whose change a command may follow, what they held at the last one, and how many started with them
        # changed since the one before; and the made-up part of each name in a command, with what stands for it, so two
        # runs spell one command alike.
        self.failing: list[str] | None = spec.get("failing")
        self.commands: list[list[str]] = []
        self.watched: list[str] = spec.get("watched", [])
        self.held: dict[Path, bytes | None] | None = None
        self.changes = 0
        self.made_up = {Path(spec["record"]).parent.name: "<fixture>"} if "record" in spec else {}

    def stop(self, reason: str) -> None:
        if self.stopped is None:
            self.stopped = reason
        raise Stopped(reason)

    def may_write(self, found: str) -> bool:
        """Whether the run may write at a path as the hook compares it: inside its folders and outside every protected
        one."""
        return within(found, self.writable) and not within(found, self.protected)

    def touches(self, path: object) -> None:
        """Note a run that opens, lists, stats, or resolves the fault's path; a stat fault is reached only by a stat,
        which raise_on_stat notes."""
        if self.fault in {"stat_raises", "write_fails"}:
            return
        found = key(path)
        if found is not None and within(found, self.targets):
            self.reached = True

    def spelled(self, command: Any, folder: object) -> list[str]:
        """A git command as each run spells it: which change of the watched folders it follows, by their number, the
        folder it runs in, and its words past git's own, with no made-up name or object's name."""
        words = [os.fsdecode(folder) if isinstance(folder, (str, os.PathLike)) else "", *map(os.fsdecode, command[1:])]
        for name, label in self.made_up.items():
            words = [word.replace(name, label) for word in words]
        return [
            f"after change {self.changes}" if self.changes else "",
            *(CANARY_HOME.sub("<made>", OBJECT.sub("<object>", word)) for word in words),
        ]

    def fails(self, command: Any, folder: object) -> bool:
        """Note a git command and say whether it is the one to fail, which fails the first time alone. What the watched
        folders hold is compared with what they held at the command before, so a change that command made, or any other
        program, counts as the run's own."""
        held = contents(self.watched)
        self.changes += self.held is not None and held != self.held
        self.held = held
        spelled = self.spelled(command, folder)
        if spelled not in self.commands:
            self.commands.append(spelled)
        if self.reached or spelled != self.failing:
            return False
        self.reached = True
        return True

    def hook(self, event: str, arguments: tuple[Any, ...]) -> None:
        # Every event is judged after a stop too: a handler for every exception runs while the stop unwinds, and each
        # start, connection, or write it makes is stopped again, the first stop's reason kept.
        if event in STARTS:
            started = started_program(event, arguments)
            name = Path(started).name.casefold()
            if started not in PROBE_PROGRAMS and not (self.allow_git and name in GIT_NAMES):
                self.stop(f"started a program: {name or event}")
        elif event == "socket.connect":
            self.stop("opened a network connection")
        elif event == "open":
            path, mode, flags = arguments
            self.touches(path)
            writes = (isinstance(mode, str) and any(letter in mode for letter in "wax+")) or (
                mode is None and isinstance(flags, int) and flags & WRITE_FLAGS
            )
            found = key(path)
            if writes and found is not None and found != self.null and not self.may_write(found):
                self.stop(f"wrote outside the run's folders: {found}")
        elif event in LISTINGS:
            self.touches(arguments[0] if arguments else None)
            # A missing file, or a link to nothing, is met by listing the folder that would hold it, as a glob or a walk
            # finds files.
            if self.fault in {"missing", "link_to_nothing"} and self.target is not None:
                listed = key(arguments[0] if arguments and arguments[0] is not None else ".")
                self.reached = self.reached or any(listed == key(Path(each).parent) for each in self.targets)
        elif event in WRITES:
            if self.fault == "write_fails" and event in REFUSED_CHANGES:
                changed = arguments[REFUSED_CHANGES[event]]
                if not set(forms(changed)).isdisjoint(self.targets):
                    self.reached = True
                    raise OSError(errno.ENOSPC, "No space left on device (injected)", os.fsdecode(changed))
            for index in WRITES[event]:
                found = key(arguments[index]) if index < len(arguments) else None
                if found is not None and not self.may_write(found):
                    self.stop(f"changed a path outside the run's folders ({event}): {found}")


class FaultedStream:
    """A git command that answers requests, as bounded_process.streaming runs one, under a git fault: one that exits
    128 at once with git's reason, giving no output, or one whose every read and wait runs past its time limit."""

    def __init__(self, command: object, timeout: float, times_out: bool) -> None:
        self.command = command
        self.timeout = timeout
        self.times_out = times_out
        self.stdin = io.BytesIO()

    def _end(self) -> None:
        if self.times_out:
            raise subprocess.TimeoutExpired(self.command, self.timeout)  # type: ignore[arg-type]  # as Popen's args

    def read(self, size: int) -> bytes:
        self._end()
        return b""

    def readline(self, limit: int | None = None) -> bytes:
        self._end()
        return b""

    def wait(self) -> int:
        self._end()
        return GIT_EXIT

    def errors(self, limit: int, *, end: bool = False) -> bytes:
        return b"" if self.times_out else GIT_FAILURE


def replace_git(run: Run, repository: Path) -> None:
    import bounded_process
    import git_client

    def runner(command: object, timeout: float, **_: object) -> bounded_process.Finished:
        run.reached = True
        if run.fault == "git_timeout":
            raise subprocess.TimeoutExpired(str(command), timeout)
        return bounded_process.Finished(GIT_EXIT, b"", GIT_FAILURE)

    @contextlib.contextmanager
    def streaming(command: object, *_: object, **keywords: Any) -> Iterator[FaultedStream]:
        run.reached = True
        yield FaultedStream(command, float(keywords.get("idle_timeout") or 1), run.fault == "git_timeout")

    git_client.run_bounded = runner  # type: ignore[attr-defined]  # the fault's runner, in the name the client calls
    git_client.streaming = streaming  # type: ignore[attr-defined,assignment]  # the fault's stream, which answers as Streaming does
    replace_deployer_git(run, repository, every_git(run))


def fail_later_git(run: Run, repository: Path) -> None:
    """Let git run but for the command the run fails, and note each one, through the runners replace_git replaces."""
    import bounded_process
    import git_client

    real_runner, real_streaming, real_mkdtemp = bounded_process.run_bounded, bounded_process.streaming, tempfile.mkdtemp

    def runner(command: Any, timeout: float, **keywords: Any) -> Any:
        if run.fails(command, keywords.get("cwd")):
            return bounded_process.Finished(GIT_EXIT, b"", GIT_FAILURE)
        return real_runner(command, timeout, **keywords)

    @contextlib.contextmanager
    def streaming(command: Any, **keywords: Any) -> Iterator[Any]:
        if run.fails(command, keywords.get("cwd")):
            yield FaultedStream(command, 1, times_out=False)
        else:
            with real_streaming(command, **keywords) as stream:
                yield stream

    def mkdtemp(*arguments: Any, **keywords: Any) -> Any:
        made = real_mkdtemp(*arguments, **keywords)
        name = Path(os.fsdecode(made)).name
        run.made_up[name] = f"{name[:-MADE_UP]}<made>"
        return made

    git_client.run_bounded = runner  # type: ignore[attr-defined]  # as replace_git replaces it
    git_client.streaming = streaming  # type: ignore[attr-defined]  # as replace_git replaces it
    tempfile.mkdtemp = mkdtemp
    replace_deployer_git(run, repository, run.fails)


def every_git(run: Run) -> Callable[[Any, object], bool]:
    """What fails every git command, noting the run reached the fault."""

    def fails(command: Any, folder: object) -> bool:
        run.reached = True
        return True

    return fails


def replace_deployer_git(run: Run, repository: Path, fails: Callable[[Any, object], bool]) -> None:
    """Replace the deployer's tool runner for each git command that fails, which deploy.py and a tool that reads a
    source through the deployer, such as plugin_release, start through it rather than GitClient: the deployer of the
    repository the entry point lies in, imported from that repository's root, as the entry point imports it."""
    if not (repository / "deployer" / "platform_support.py").is_file():
        return
    sys.path.insert(1, str(repository))
    from deployer import platform_support

    real = platform_support.run_tool

    def run_tool(arguments: list[str], *positional: Any, **keywords: Any) -> platform_support.ToolResult:
        if Path(arguments[0]).name.casefold() not in GIT_NAMES or not fails(arguments, keywords.get("cwd")):
            return real(arguments, *positional, **keywords)
        if run.fault == "git_timeout":
            raise platform_support.ToolTimedOut(arguments[0], keywords.get("timeout") or 1)
        reason = GIT_FAILURE.decode()
        if keywords.get("separate_errors"):
            return platform_support.ToolResult(GIT_EXIT, "", reason)
        return platform_support.ToolResult(GIT_EXIT, reason)

    platform_support.run_tool = run_tool


def replace_gh(run: Run, answers: Mapping[str, str]) -> None:
    """Replace gh's runner: a command whose last word `answers` holds succeeds with its answer, and any other fails,
    which is the fault's own reach only under gh's."""
    import bounded_process
    import github_client

    def runner(command: Any, timeout: float, **_: object) -> bounded_process.Finished:
        answer = answers.get(os.fsdecode(command[-1]))
        if answer is not None:
            return bounded_process.Finished(0, answer.encode(), b"")
        run.reached = run.reached or run.fault.startswith("gh_")
        return bounded_process.Finished(1, b"", GH_FAILURE)

    github_client.run_bounded = runner  # type: ignore[attr-defined]  # the fault's runner, in the name the client calls


def raise_on_stat(run: Run) -> None:
    real_stat, real_lstat = os.stat, os.lstat

    def faulted(real: Any) -> Any:
        def stat(path: Any, *arguments: Any, **keywords: Any) -> Any:
            if key(path) in run.targets:
                run.reached = True
                raise PermissionError(13, "Permission denied (injected)", os.fsdecode(path))
            return real(path, *arguments, **keywords)

        return stat

    os.stat = faulted(real_stat)
    os.lstat = faulted(real_lstat)
    # Path.exists and the default Path.is_file and Path.is_dir checks use os.path, so they see the fault as absence.
    for name in PRESENCE_CHECKS:
        setattr(os.path, name, absent(run, getattr(os.path, name)))


def absent(run: Run, real: Any) -> Any:
    def check(path: Any) -> bool:
        if key(path) in run.targets:
            run.reached = True
            return False
        return bool(real(path))

    return check


def note_stats(run: Run) -> None:
    """Note a stat of the fault's path, and a resolve of a link to nothing there, neither of which an audit event
    reports, as a reach of the fault."""
    real_stat, real_lstat = os.stat, os.lstat

    def noting(real: Any) -> Any:
        def stat(path: Any, *arguments: Any, **keywords: Any) -> Any:
            run.touches(path)
            return real(path, *arguments, **keywords)

        return stat

    os.stat = noting(real_stat)
    os.lstat = noting(real_lstat)
    # These answer without os.stat on Windows.
    for name in PRESENCE_CHECKS:
        setattr(os.path, name, noting(getattr(os.path, name)))
    if run.fault == "link_to_nothing":
        # A resolve follows the link, by a stat outside Windows and by calls of its own there, and a command may refuse
        # the path it leads to by its name alone.
        os.path.realpath = noting(os.path.realpath)


def main() -> int:
    spec = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    run = Run(spec)
    entry = Path(spec["entry"])
    sys.path[:0] = [str(entry.parent), *spec["path"]]
    from python_floor import MINIMUM_PYTHON

    shown = (*MINIMUM_PYTHON, "final", 0) if entry.name in FLOOR_ONLY else sys.version_info
    if run.fault.startswith("git_"):
        replace_git(run, Path(spec["repository"]))
    elif run.fault.startswith("gh_"):
        replace_gh(run, {})
    elif run.fault.startswith("later_git_"):
        fail_later_git(run, Path(spec["repository"]))
    elif run.fault == "stat_raises":
        raise_on_stat(run)
    else:
        note_stats(run)
    if spec.get("gh_answers") is not None:
        replace_gh(run, spec["gh_answers"])
    # A run waits on nothing: a retry's backoff returns at once.
    time.sleep = lambda seconds: None
    socket.setdefaulttimeout(1)
    sys.argv = [str(entry), *spec["arguments"]]
    sys.addaudithook(run.hook)
    code: object = 0
    try:
        with mock.patch.object(sys, "version_info", shown):
            runpy.run_path(str(entry), run_name="__main__")
    except SystemExit as exit_:
        code = exit_.code
    except Stopped:
        code = STOPPED
    finally:
        sys.stdout.flush()
        sys.stderr.flush()
    number = code if isinstance(code, int) else (0 if code is None else 1)
    record: dict[str, Any] = {"exit": number, "reached": run.reached, "stopped": run.stopped}
    if run.fault.startswith("later_git_"):
        record["git"] = run.commands
    run.writable.append(key(spec["record"]) or "")
    Path(spec["record"]).write_text(json.dumps(record), encoding="utf-8")
    return number


if __name__ == "__main__":
    sys.exit(main())
