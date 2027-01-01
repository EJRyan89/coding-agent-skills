"""Run a command within a time limit and never wait on a prompt: the one layer under the git and gh clients.

The command reads no stdin, or only the input its caller gives in full up front, and its environment turns off every
prompt git, Git Credential Manager, and gh would otherwise show, so an expired credential fails at once instead of
waiting for an answer nobody gives: git's terminal prompt, every askpass helper git or ssh would start (`GIT_ASKPASS`,
`core.askPass`, and `SSH_ASKPASS`), Git Credential Manager's dialog, and gh's prompts, as `NON_INTERACTIVE` sets them.
Its environment, that default or one its caller gives, also leaves out git's
repository-selecting variables, such as `GIT_DIR` and `GIT_INDEX_FILE`, which a git hook exports and a shell may pass
on: a command names its repository by the directory it runs in or names, as `git -C` and gh in its working directory
do, and reads that repository, its index, and its objects, never one a variable points at. A program that is not git,
such as Copilot CLI or an MCP server, may run git or read a repository's files itself, so no command keeps them.
`without_repository_variables` is the one builder of such an environment, which a start outside this module uses too.
Every command this module starts also runs without git's trace variables, each name starting `GIT_TRACE`, and the
`GIT_REDIRECT_STD*` ones with which Git for Windows moves a stream elsewhere, in any case, and with trace2's three
targets set to `0`, which outranks a target the system or global configuration names: a trace on stderr would turn
git's quiet no, an exit 1 with nothing on stderr, into a failure, and a stream moved away would empty an answer or join
stderr to it. `command_environment` holds both rules for every command this module starts.
Each git it starts also reads every object as itself, with `OWN_OBJECTS` set: never the one a replace ref names in its
place, nor a commit with the parents a grafts file gives it. No other command is given them.
The one way a caller sets a repository-selecting variable is `run_bounded`'s `index_file`, which names the index a git
command reads and writes, as `deploy.py --at` does to read a commit's attributes through a throwaway index, and
`working_tree_changes` to compare a checkout's files on a copy of its own; no environment, inherited or given, sets it.
`isolated_git_environment` builds a stricter one, for a git that reads content it did not write, that leaves out every
git variable and switches off the system and global configuration.

Output goes to temporary files, not pipes. A command that times out is killed, but a process it started, such as
`git-remote-https` or a credential helper, can outlive it and hold a pipe open, and reading a pipe to its end would
then wait for that process. A file needs no reader, so the call returns when the time is up. Given input is a file
too: the command reads it to its end and then sees stdin closed, and one that reads none of it cannot block. An output
limit bounds what is read back from each file, and names what it cut. A caller whose command may start programs of its
own gives a `ProcessTree`, which ends every one of them still running once the command is done or killed; ending them
is operating-system-specific, so this module only calls it.

`Streaming` runs a command that answers requests while it runs, such as `git cat-file --batch`, with the same
environment unless its caller gives another, which loses the same variables; its stdin is the caller's pipe of
requests, never the terminal. It takes a `ProcessTree` as `run_bounded` does, ended once the command is closed.
"""

from __future__ import annotations

import os
import queue
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, ExitStack, contextmanager, nullcontext, suppress
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import IO, Any, Protocol

from flat_text import whole_characters

POLICED_CALL_ALLOWED = {
    "run_bounded": "takes its process tree's start options, creationflags on Windows and start_new_session elsewhere, "
    "which job_tree builds for each platform",
    "streaming": "takes its process tree's start options, creationflags on Windows and start_new_session elsewhere, "
    "which job_tree builds for each platform",
}
# Seconds to wait for a killed command to be reported gone; job_tree imports it as its wait for a refused command
# and for an ended tree's processes.
KILL_WAIT_SECONDS = 10.0
# Seconds a stopped streaming command gets to exit by itself before it is killed.
EXIT_WAIT_SECONDS = 60.0
# Seconds a closing streaming session waits, once its command is gone, for the reader to see stdout end.
READER_WAIT_SECONDS = 1.0
CHUNK_BYTES = 64 * 1024
QUEUED_CHUNKS = 16  # how far a streaming command's reader runs ahead of its caller
POLL_SECONDS = 0.1
# What the default and the isolated environment set so that nothing asks a person anything. git asks for a credential
# through GIT_ASKPASS, then core.askPass, then SSH_ASKPASS, and only then at the terminal, which GIT_TERMINAL_PROMPT
# turns off; an empty GIT_ASKPASS stops git at the first step with no helper started, so neither an inherited
# GIT_ASKPASS nor a core.askPass in any configuration runs. An empty SSH_ASKPASS with SSH_ASKPASS_REQUIRE=never starts
# no helper from ssh. GCM_INTERACTIVE stops Git Credential Manager's dialog, and GH_PROMPT_DISABLED gh's prompts.
# A user's GIT_SSH_COMMAND and core.sshCommand stay theirs, so no ssh option such as BatchMode is added; see
# docs/design.md.
NON_INTERACTIVE = {
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_ASKPASS": "",
    "SSH_ASKPASS": "",
    "SSH_ASKPASS_REQUIRE": "never",
    "GCM_INTERACTIVE": "never",
    "GH_PROMPT_DISABLED": "1",
}
# What `isolated_git_environment` sets: no system configuration, the null device as the global one, which also stands
# in for the XDG file, and no system attributes.
ISOLATED_GIT = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_ATTR_NOSYSTEM": "1"}
# git's repository-selecting variables: each points a git command at a repository, work tree, index, object store,
# configuration file, or set of refs other than those of the directory it runs in. They are the list git clears itself
# before it works in another repository (`git rev-parse --local-env-vars`) and GIT_NAMESPACE, but not the command-scope
# settings in that list, GIT_CONFIG_PARAMETERS and GIT_CONFIG_COUNT, which configure git as a user's settings do rather
# than choose a repository.
REPOSITORY_VARIABLES = frozenset(
    {
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_COMMON_DIR",
        "GIT_CONFIG",
        "GIT_DIR",
        "GIT_GRAFT_FILE",
        "GIT_IMPLICIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_NAMESPACE",
        "GIT_NO_REPLACE_OBJECTS",
        "GIT_OBJECT_DIRECTORY",
        "GIT_PREFIX",
        "GIT_REPLACE_REF_BASE",
        "GIT_SHALLOW_FILE",
        "GIT_WORK_TREE",
    }
)
# The prefixes of git's variables that write a trace, as GIT_TRACE, GIT_TRACE_PACKET, and GIT_TRACE2_EVENT do, or move
# a stream elsewhere, as Git for Windows' GIT_REDIRECT_STDIN, GIT_REDIRECT_STDOUT, and GIT_REDIRECT_STDERR do; a command
# this module starts runs with none of them.
STREAM_VARIABLE_PREFIXES = ("GIT_TRACE", "GIT_REDIRECT_STD")
# trace2's targets, each set to 0, which turns it off and outranks a target the system or global configuration names.
TRACE2_OFF = {"GIT_TRACE2": "0", "GIT_TRACE2_PERF": "0", "GIT_TRACE2_EVENT": "0"}
# Two of the repository-selecting variables, set so that git reads each object as itself: no replace ref is followed,
# and the grafts file named is one that cannot exist, under the null device, since git reads the repository's own where
# none is named and prints a hint on stderr for one it can open, the null device included.
OWN_OBJECTS = {"GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": f"{os.devnull}/none"}
# The repository-selecting variable `run_bounded`'s `index_file` sets, and nothing else can.
INDEX_FILE_VARIABLE = "GIT_INDEX_FILE"
# Ends a stream cut at an output limit, so whoever reads it learns that more was written than it holds.
CUT_NOTE = "\n[output cut: {cut} bytes past the first {limit} not kept]\n"


@dataclass(frozen=True)
class Finished:
    returncode: int
    stdout: bytes
    stderr: bytes


class ProcessTree(Protocol):
    """A command and every process it starts, kept together so that ending the tree ends them all."""

    def start_options(self) -> dict[str, Any]:
        """Keyword arguments for subprocess.Popen that start the command as the tree needs."""
        ...

    def hold(self, process: subprocess.Popen[Any]) -> AbstractContextManager[object]:
        """Entered once the command has started; leaving it ends every process of the tree still running."""
        ...


def without_repository_variables(environment: Mapping[str, str]) -> dict[str, str]:
    """`environment` without git's repository-selecting variables, each matched in any case, as Windows reads a name.

    Every command this module starts gets its environment through it, and so does every process a skill's Python, the
    deployer, or a repository tool starts some other way, so none reads a repository a variable points at.
    """
    return {name: value for name, value in environment.items() if name.upper() not in REPOSITORY_VARIABLES}


def command_environment(env: Mapping[str, str] | None) -> dict[str, str]:
    """The whole environment of a command this module starts: `env`, or `non_interactive_environment()` when it is
    None, without git's repository-selecting variables and without any variable named by a STREAM_VARIABLE_PREFIXES
    prefix, each matched in any case, and with TRACE2_OFF, so git's answer is its stdout and its exit status alone."""
    given = non_interactive_environment() if env is None else without_repository_variables(env)
    kept = {name: value for name, value in given.items() if not name.upper().startswith(STREAM_VARIABLE_PREFIXES)}
    return {**kept, **TRACE2_OFF}


def _environment_of(command: Sequence[str], env: Mapping[str, str] | None) -> dict[str, str]:
    """`command_environment(env)`, with OWN_OBJECTS for a command that is git, by its program's name."""
    git = PurePath(command[0]).stem.lower() == "git"
    return {**command_environment(env), **(OWN_OBJECTS if git else {})}


def non_interactive_environment() -> dict[str, str]:
    """This process's environment with every prompt turned off and git's repository-selecting variables removed."""
    return {**without_repository_variables(os.environ), **NON_INTERACTIVE}


def isolated_git_environment() -> dict[str, str]:
    """This process's environment for a git that reads content it did not write: every prompt turned off, every
    variable git reads (each name starting `GIT_`, in any case) removed, so none selects a repository, a configuration,
    a trace, or an attribute source, and the system and global configuration and the system attributes switched off.

    Only the command's arguments and the files it is pointed at then decide what it prints; `git_client`'s isolated
    client also names a repository that cannot exist, so git finds none and reads no repository's configuration.
    """
    kept = {name: value for name, value in os.environ.items() if not name.upper().startswith("GIT_")}
    return {**kept, **NON_INTERACTIVE, **ISOLATED_GIT}


def run_bounded(
    command: Sequence[str],
    timeout: float,
    *,
    stdout: IO[bytes] | None = None,
    stderr: IO[bytes] | None = None,
    cwd: Path | None = None,
    input_bytes: bytes | None = None,
    env: Mapping[str, str] | None = None,
    output_limit: int | None = None,
    tree: ProcessTree | None = None,
    index_file: Path | None = None,
) -> Finished:
    """Run `command` without a shell, and with no stdin but `input_bytes`, and return its exit status and output.

    With `stdout`, the command writes there and the result's stdout is empty, and `stderr` likewise; given the same
    file, the two streams arrive in it in the order the command wrote them. With `cwd`, it runs in that directory.
    With `input_bytes`, its stdin is exactly those bytes and then closed; the time limit covers reading them. Its
    environment is `command_environment(env)`: with `env`, that environment, and no prompt is turned off for it;
    otherwise `non_interactive_environment()`; either way without git's repository-selecting, trace, and stream-moving
    variables, and with trace2's targets off. A command that is git also runs with OWN_OBJECTS. With `output_limit`, at
    most that many bytes of each stream are read back, and a stream that held more ends with CUT_NOTE. With `tree`, the
    command starts as the tree says, and every process it started that stays in the tree is ended once it has finished
    or been killed. With `index_file`, the command's GIT_INDEX_FILE names that file, the one repository-selecting
    variable a caller can set, and only through this keyword: one in `env` or this process's environment is left out as
    every other is.
    Raises OSError when the command cannot start, and subprocess.TimeoutExpired, after killing it, when it does not
    finish within `timeout` seconds; the exception carries the output written by then, read back as a result's would
    be. A FileNotFoundError is no sign that the program is missing: a temporary file this cannot make, with no writable
    temporary directory, and a `cwd` that does not exist raise one too, so only `executable_locator.located_command`
    decides that a program is missing.
    """
    environment = _environment_of(command, env)
    if index_file is not None:
        environment[INDEX_FILE_VARIABLE] = str(index_file)
    with tempfile.TemporaryFile() as errors, tempfile.TemporaryFile() as output, _stdin(input_bytes) as stdin:
        process = subprocess.Popen(
            list(command),
            stdin=stdin,
            stdout=output if stdout is None else stdout,
            stderr=errors if stderr is None else stderr,
            env=environment,
            cwd=cwd,
            **({} if tree is None else tree.start_options()),
        )
        with nullcontext() if tree is None else tree.hold(process):
            try:
                ended: int | subprocess.TimeoutExpired = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                process.kill()
                # A kill not yet reported within its allowance still ends as the caller's time limit, with its output.
                with suppress(subprocess.TimeoutExpired):
                    process.wait(timeout=KILL_WAIT_SECONDS)
                ended = exc
        kept_output, kept_errors = read_back(output, output_limit), read_back(errors, output_limit)
        if isinstance(ended, subprocess.TimeoutExpired):
            raise subprocess.TimeoutExpired(list(command), timeout, kept_output, kept_errors) from ended
        return Finished(ended, kept_output, kept_errors)


def read_back(stream: IO[bytes], limit: int | None) -> bytes:
    """A stream's file from its start, or its first `limit` bytes and CUT_NOTE when it holds more."""
    stream.seek(0)
    if limit is None:
        return stream.read()
    kept = stream.read(limit)
    cut = stream.seek(0, os.SEEK_END) - len(kept)
    return kept + CUT_NOTE.format(cut=cut, limit=limit).encode() if cut > 0 else kept


@contextmanager
def _stdin(input_bytes: bytes | None) -> Iterator[int | IO[bytes]]:
    """No stdin, or a file of `input_bytes` read from its start, which ends where they do."""
    if input_bytes is None:
        yield subprocess.DEVNULL
        return
    with tempfile.TemporaryFile() as given:
        given.write(input_bytes)
        given.seek(0)
        yield given


@contextmanager
def streaming(
    command: Sequence[str],
    *,
    idle_timeout: float,
    timeout: float | None = None,
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
    exit_wait: float = EXIT_WAIT_SECONDS,
    merge_stderr: bool = False,
    tree: ProcessTree | None = None,
) -> Iterator[Streaming]:
    """Start a command that takes requests on stdin and answers on stdout while it runs, and close it on leaving.

    With `timeout`, the whole session, from starting the command to closing it, lasts at most that many seconds, as
    `Streaming` describes. Its environment is the one `run_bounded` describes. Raises OSError when the command cannot
    start, a FileNotFoundError among them for a temporary file or a `cwd` as well as a program, as `run_bounded` says.
    With `merge_stderr`, both output
    streams go through the bounded stdout reader, rather than keeping diagnostics in a file. With `tree`, the command
    starts as the tree says, and every process it started that stays in the tree is ended once it has been closed.
    """
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(
            list(command),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT if merge_stderr else errors,
            env=_environment_of(command, env),
            cwd=cwd,
            **({} if tree is None else tree.start_options()),
        )
        with _held(process, tree):
            running = Streaming(process, errors, idle_timeout=idle_timeout, exit_wait=exit_wait, timeout=timeout)
            try:
                yield running
            finally:
                running.close()


@contextmanager
def _held(process: subprocess.Popen[bytes], tree: ProcessTree | None) -> Iterator[None]:
    """Hold a streaming command in `tree`, closing its pipes when the tree refuses it, since no `Streaming` will."""
    if tree is None:
        yield
        return
    with ExitStack() as stack:
        try:
            stack.enter_context(tree.hold(process))
        except BaseException:
            for pipe in (process.stdin, process.stdout):
                if pipe is not None:
                    with suppress(OSError):
                        pipe.close()
            raise
        yield


class Streaming:
    """A running command that answers requests on stdout, such as `git cat-file --batch`; see `streaming`.

    A thread reads its stdout ahead of the caller into a short queue, so every wait for output is bounded: a read that
    receives no byte for `idle_timeout` seconds raises subprocess.TimeoutExpired, while output that keeps arriving
    never times out, however large. Killing the command instead would not be enough, because a launcher such as Git
    for Windows' git.exe can be killed while the program it started keeps the pipe open.

    The caller ends its requests by closing `stdin`, from whichever thread writes them, or through `end_input`. A
    caller that writes from its own thread writes through `write`, which, like `end_input`, raises
    subprocess.TimeoutExpired when the command has not taken the bytes within `idle_timeout` or the session, so a
    command that stops reading cannot hold a write past the time limit. Closing ends the requests too, for a caller
    that left by an exception before it could, and stops the reader, which closes the command's stdout, so a
    command waiting for requests sees them end and a command still writing fails its next write, and either exits by
    itself; it is killed only if it has not exited `exit_wait` seconds later. A killed launcher's program
    can hold its working directory a moment longer, so ending it this way matters. Closing stdin waits for the command
    to read what is still buffered, and for a write another thread has under way, so it runs on a thread of its own:
    the `exit_wait` and the kill after it hold even when the command never reads again.

    Once the command is gone, its stdout ends at once unless a program it started still holds it, for as long as that
    program runs. Closing therefore waits at most READER_WAIT_SECONDS for the reader, and a reader still waiting then
    closes the pipe itself when that program lets go. Waiting for a killed command to be reported gone is a separate
    allowance, KILL_WAIT_SECONDS, which ends as soon as the kill has taken effect.

    A session `timeout` bounds all of it. Every read and `wait` also raises subprocess.TimeoutExpired once that many
    seconds have passed since the command started, however steadily output arrives. Closing then waits for nothing
    past that moment but a killed command to be reported gone: the command gets `exit_wait` seconds to exit or what is
    left of the session, whichever is less, and the reader is not waited for once the session is over.
    """

    def __init__(
        self,
        process: subprocess.Popen[bytes],
        errors: IO[bytes],
        *,
        idle_timeout: float,
        exit_wait: float,
        timeout: float | None = None,
    ) -> None:
        if process.stdin is None or process.stdout is None:
            process.kill()
            with suppress(subprocess.TimeoutExpired):
                process.wait(timeout=KILL_WAIT_SECONDS)
            raise OSError("the command started without its pipes")
        self.command = process.args
        self.idle_timeout = idle_timeout
        self.exit_wait = exit_wait
        self.timeout = timeout
        self._deadline = None if timeout is None else time.monotonic() + timeout
        self.stdin: IO[bytes] = process.stdin
        self._process = process
        self._stdout: IO[bytes] = process.stdout
        self._errors = errors
        self._chunks: queue.Queue[bytes] = queue.Queue(QUEUED_CHUNKS)
        self._ended = threading.Event()
        self._stopping = threading.Event()
        self._closed = False
        self._buffer = bytearray()
        self._reader = threading.Thread(target=self._pump, daemon=True)
        self._reader.start()

    def _pump(self) -> None:
        """Move stdout into the queue until it ends or the caller stops, then close it."""
        try:
            while not self._stopping.is_set():
                # The descriptor, not the buffered pipe, so a read returns what has arrived instead of a full buffer.
                chunk = os.read(self._stdout.fileno(), CHUNK_BYTES)
                if not chunk:
                    break
                while not self._stopping.is_set():
                    try:
                        self._chunks.put(chunk, timeout=POLL_SECONDS)
                        break
                    except queue.Full:
                        continue
        except (OSError, ValueError):
            pass  # the pipe broke or was closed; the caller learns from the exit status
        finally:
            self._ended.set()
            with suppress(OSError):
                self._stdout.close()

    def _within(self, seconds: float) -> float:
        """`seconds`, or what is left of the session when that is less, and never below zero."""
        if self._deadline is None:
            return seconds
        return max(0.0, min(seconds, self._deadline - time.monotonic()))

    def _fill(self) -> bool:
        """Add the next chunk of output to the buffer, or return False at its end."""
        idle_until = time.monotonic() + self.idle_timeout
        while True:
            if self.timeout is not None and self._within(self.timeout) <= 0:
                raise subprocess.TimeoutExpired(self.command, self.timeout)
            try:
                self._buffer += self._chunks.get(timeout=POLL_SECONDS)
                return True
            except queue.Empty:
                if self._ended.is_set() and self._chunks.empty():
                    return False
                if time.monotonic() >= idle_until:
                    raise subprocess.TimeoutExpired(self.command, self.idle_timeout) from None

    def read(self, size: int) -> bytes:
        """The next `size` bytes of output, fewer only at its end."""
        while len(self._buffer) < size and self._fill():
            pass
        data = bytes(self._buffer[:size])
        del self._buffer[:size]
        return data

    def readline(self, limit: int | None = None) -> bytes:
        """The next line of output with its newline, or what is left at its end.

        With `limit`, at most that many bytes of it, leaving the rest of a longer line to the next read, so a line
        with no end in sight is never held whole. Each byte is searched for the newline once, however many reads a
        long line takes to arrive.
        """
        searched = 0
        while (newline := self._buffer.find(b"\n", searched)) < 0 and (limit is None or len(self._buffer) < limit):
            searched = len(self._buffer)
            if not self._fill():
                break
        end = len(self._buffer) if newline < 0 else newline + 1
        if limit is not None:
            end = min(end, limit)
        data = bytes(self._buffer[:end])
        del self._buffer[:end]
        return data

    def wait(self) -> int:
        """The exit status, raising subprocess.TimeoutExpired when the command has not exited within `idle_timeout`
        or by the end of the session."""
        return self._process.wait(timeout=self._within(self.idle_timeout))

    def write(self, data: bytes) -> None:
        """Write `data` to the command's stdin and flush it, raising subprocess.TimeoutExpired when the command has not
        taken it within `idle_timeout` seconds or by the end of the session, and OSError when the pipe is broken.

        The write runs on a thread of its own, so a command that has stopped reading cannot hold the caller; a write
        that times out is left blocked there until `close` ends the command."""

        def send() -> None:
            self.stdin.write(data)
            self.stdin.flush()

        self._bounded_stdin(send)

    def end_input(self) -> None:
        """Close the command's stdin, flushing what is buffered, within the same limits as `write`; a pipe the command
        has already closed is not an error."""
        self._bounded_stdin(self._close_stdin)

    def _close_stdin(self) -> None:
        with suppress(OSError, ValueError):
            self.stdin.close()  # a command that has stopped reading may fail the flush of what is still buffered

    def _bounded_stdin(self, action: Callable[[], None]) -> None:
        """Run `action` on stdin within `idle_timeout` and the session, raising subprocess.TimeoutExpired otherwise."""
        limit = self.idle_timeout
        if self.timeout is not None and self._within(limit) < limit:
            limit = self.timeout
        if not self._on_stdin(action, self._within(self.idle_timeout)):
            raise subprocess.TimeoutExpired(self.command, limit)

    def _on_stdin(self, action: Callable[[], None], seconds: float) -> bool:
        """Run `action` on a daemon thread for at most `seconds`: True once it has finished, or False while it is still
        waiting on the command. The OSError or ValueError a pipe raises, broken or closed, is raised again here, and
        any other failure, which the thread reports itself, as an OSError."""
        failures: list[OSError | ValueError] = []
        finished = threading.Event()

        def run() -> None:
            try:
                action()
            except (OSError, ValueError) as exc:
                failures.append(exc)
            finished.set()

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        worker.join(seconds)
        if worker.is_alive():
            return False
        if failures:
            raise failures[0]
        if not finished.is_set():
            raise OSError("the command's stdin failed")
        return True

    def errors(self, limit: int, *, end: bool = False) -> bytes:
        """The first `limit` bytes of what the command has written to stderr so far, or, with `end`, the last. Where
        that leaves some out, a UTF-8 character the cut falls inside is left out whole. The limit bounds what is read
        into memory, not what the command writes to the temporary file its stderr goes to."""
        written = self._errors.seek(0, os.SEEK_END)
        self._errors.seek(max(0, written - limit) if end else 0)
        kept = self._errors.read(limit)
        return whole_characters(kept, end=end) if written > limit else kept

    def close(self) -> None:
        """Stop reading, let the command exit, kill it if it has not exited `exit_wait` seconds later or by the end of
        the session, and give the reader READER_WAIT_SECONDS to finish; closing again does nothing."""
        if self._closed:
            return
        self._closed = True
        self._stopping.set()
        until = time.monotonic() + self._within(self.exit_wait)
        # Closing stdin flushes what is buffered and waits for a write another thread has under way, either of which
        # waits for the command to read; it runs on a thread of its own, so the wait and the kill hold regardless.
        self._on_stdin(self._close_stdin, max(0.0, until - time.monotonic()))
        try:
            self._process.wait(timeout=max(0.0, until - time.monotonic()))
        except subprocess.TimeoutExpired:
            self._process.kill()
            with suppress(subprocess.TimeoutExpired):
                self._process.wait(timeout=KILL_WAIT_SECONDS)
        # Short, and not past the session's end: a program the command started may still hold its stdout, and then the
        # reader closes it when that program lets go.
        self._reader.join(self._within(READER_WAIT_SECONDS))
