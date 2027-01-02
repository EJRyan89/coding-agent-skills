"""Regression tests for the bounded, non-interactive layer under the git and gh clients."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bounded_process
import job_tree
from bounded_process import Finished, run_bounded
from process_identity import process_status
from test_job_tree import ended

# The prompt switches, written out here rather than read from bounded_process, so the pins below fail when the
# module's set changes: git's terminal prompt and every askpass helper git or ssh would start, Git Credential Manager's
# dialog, and gh's prompts.
NO_PROMPT = {
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_ASKPASS": "",
    "SSH_ASKPASS": "",
    "SSH_ASKPASS_REQUIRE": "never",
    "GCM_INTERACTIVE": "never",
    "GH_PROMPT_DISABLED": "1",
}
# Prints, as JSON, its stdin and the prompt switches and KEPT as its environment holds them.
ENVIRONMENT_PROGRAM = (
    "import json, os, sys; "
    "print(json.dumps({'stdin': sys.stdin.read(), "
    "'variables': {name: os.environ.get(name) for name in ('GIT_TERMINAL_PROMPT', 'GIT_ASKPASS', 'SSH_ASKPASS', "
    "'SSH_ASKPASS_REQUIRE', 'GCM_INTERACTIVE', 'GH_PROMPT_DISABLED', 'KEPT')}}))"
)
# An askpass helper that records each call in the file ASKPASS_LOG names and answers with a secret, as a helper an IDE
# terminal sets would answer for the person.
ASKPASS_SCRIPT = '#!/bin/sh\necho "called: $1" >> "$ASKPASS_LOG"\necho a-secret\n'
# What `git credential fill` reads: a request no configured helper answers, so git would ask a person.
CREDENTIAL_REQUEST = b"protocol=https\nhost=example.invalid\n\n"

# git's repository-selecting variables, written out here rather than read from bounded_process, so the pin below fails
# when the module's set changes; each is set in the case a shell exports it and in lower case, as Windows matches it.
REPOSITORY_SELECTING = (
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
)
# Variables that configure git rather than choose a repository, which every command still sees.
CONFIGURING = {
    "GIT_CONFIG_COUNT": "1",
    "GIT_CONFIG_KEY_0": "fixture.scope",
    "GIT_CONFIG_VALUE_0": "a value with spaces",
    "GIT_CONFIG_PARAMETERS": "'fixture.parameter=on'",
    "GIT_CONFIG_GLOBAL": "a global file",
    "GIT_SSH_COMMAND": "ssh -o BatchMode=yes",
    "GIT_AUTHOR_NAME": "A Fixture Author",
}
# Prints, as JSON, every variable of the command's environment whose name starts with GIT_, by its name in upper case.
GIT_VARIABLES_PROGRAM = (
    "import json, os; "
    "print(json.dumps({name.upper(): value for name, value in os.environ.items() if name.upper().startswith('GIT_')}))"
)


def selecting_environment() -> dict[str, str]:
    """This process's environment with every repository-selecting variable set, in two cases, and CONFIGURING."""
    selecting = dict.fromkeys(REPOSITORY_SELECTING, "C:/elsewhere/.git")
    if sys.platform != "win32":  # Windows holds one variable per name whatever its case
        selecting.update({name.lower(): "another repository" for name in REPOSITORY_SELECTING})
    return {**os.environ, **selecting, **CONFIGURING}


# A limit a test needs not to fire is STARTUP_SECONDS, which covers starting interpreters on a loaded machine. The
# idle limit under test, IDLE_SECONDS, is read on MovedClock, which only the test moves, so no runner's speed decides
# whether it fires; no test hands it to a real wait. No verdict reads how long anything took: a test shows a limit fired
# by what it raised, and that a call did not wait for something by that thing still running when the call returned.
STARTUP_SECONDS = 60.0
IDLE_SECONDS = 0.5
# A session timeout starts with the command and is real time, so each of its tests needs it to fire, never not to: the
# command outlives it, and a slow start-up only uses it up sooner.
SESSION_SECONDS = 2.0
# How long a program that waits for its release file waits at most, so one a failing test never releases still ends.
RELEASE_CAP_SECONDS = 120

# Starts a program that inherits stdout and waits until the file named by its first argument exists, then says ready
# and exits, as a launcher does: the program holds stdout open after the command is gone.
LAUNCHER_PROGRAM = (
    "import subprocess, sys\n"
    "waiter = 'import os, sys, time\\nfor _ in range(1200):\\n    if os.path.exists(sys.argv[1]): break\\n"
    "    time.sleep(0.1)\\n'\n"
    "child = subprocess.Popen([sys.executable, '-c', waiter, sys.argv[1]])\n"
    "print('ready'); sys.stdout.flush()\n"
)
# Appended to LAUNCHER_PROGRAM, ends the launcher at once and with no finalizer, so nothing waits on the program it
# leaves running or warns that it still runs, as a launcher written in another language would leave it.
LAUNCHER_EXIT = "import os\nos._exit(0)\n"
SLEEPING = [sys.executable, "-c", "import time; time.sleep(120)"]
# Waits until the file its first argument names exists, at most RELEASE_CAP_SECONDS, then creates the file its second
# names: that file absent when a call returns shows the call did not wait for this program, however slow the runner.
HELD_PROGRAM = (
    "import os, sys, time\n"
    f"for _ in range({RELEASE_CAP_SECONDS * 10}):\n"
    "    if os.path.exists(sys.argv[1]): break\n"
    "    time.sleep(0.1)\n"
    "open(sys.argv[2], 'w').close()\n"
)
# Appended to LAUNCHER_PROGRAM, keeps the launcher running after it says ready, as a command that stalls does.
STALL_PROGRAM = "import time\ntime.sleep(60)\n"
# The grace a stalled command gets to exit by itself before it is killed.
EXIT_SECONDS = 0.5
# The status a command that exits by itself on a broken pipe gives, which no kill gives on any platform.
EXITED_ITSELF = 7
# Bytes more than any pipe buffers, so a write of them to a command that never reads blocks.
UNREAD_BYTES = 1024 * 1024
# Run as its own process, with this folder as its first argument and its case as the second, so a close or a write
# that waits on stdin with no limit hangs that process, which the test's outer limit ends, never the suite. It starts a
# command that never reads stdin, keeps a write to it blocked as the case says, and closes the session, then prints, as
# JSON, the limit each wait on a thread of bounded_process's was given, in order, the error the write raised, and the
# command's exit status once closed. A wait given more than five seconds waits five, so a wait given too long a limit
# is reported rather than hanging the process. The `session` case gives the session half a second and the idle limit
# an hour, so the session ends first; the others give the idle limit half a second and the session none. Each limit
# is one the command must run out, since it never reads.
STDIN_HOLD_PROGRAM = """
import json, subprocess, sys, threading, time
sys.path.insert(0, sys.argv[1])
import bounded_process
waits = []
class Recorded(threading.Thread):
    def join(self, timeout=None):
        waits.append(timeout)
        super().join(None if timeout is None else min(timeout, 5))
bounded_process.threading = type("threading", (), {"Thread": Recorded, "Event": threading.Event})
never_reads = [sys.executable, "-c", "import time; time.sleep(30)"]
limits = {"idle_timeout": 3600, "timeout": 0.5} if sys.argv[2] == "session" else {"idle_timeout": 0.5}
raised = None
with bounded_process.streaming(never_reads, exit_wait=0.5, **limits) as running:
    if sys.argv[2] == "thread":
        def fill():
            try:
                running.stdin.write(b"x" * (1024 * 1024))
                running.stdin.flush()
            except (OSError, ValueError):
                pass
        threading.Thread(target=fill, daemon=True).start()
        time.sleep(1.0)
    else:
        try:
            running.write(b"x" * (1024 * 1024))
        except subprocess.TimeoutExpired as error:
            raised = f"TimeoutExpired {error.timeout:g}"
print(json.dumps({"waits": waits, "raised": raised, "status": running._process.poll()}))
"""
# How long the process running STDIN_HOLD_PROGRAM may take before the test ends it as hung: a hang guard, which ends a
# close or a write that waits on stdin with no limit, never a verdict on how long one took.
STDIN_HOLD_LIMIT_SECONDS = 60.0


class MovedClock:
    """The clock `bounded_process` reads in place of the wall clock while `installed`: it moves only when the test
    moves it, so no runner's load moves it, and it counts its readings, so a test can wait for the code to look at it
    after a move. Each wait is a condition with STARTUP_SECONDS as the bound of a hang, never a verdict: a wait that
    runs it out moves the clock past every limit, so a read waiting on it ends rather than hanging the suite."""

    def __init__(self) -> None:
        self.now = 0.0
        self.readings = 0
        self.looked = threading.Condition()

    def monotonic(self) -> float:
        with self.looked:
            self.readings += 1
            self.looked.notify_all()
            return self.now

    def advance(self, seconds: float) -> int:
        """Move the clock on, returning how many readings it had before the move."""
        with self.looked:
            self.now += seconds
            return self.readings

    def read_since(self, readings: int) -> bool:
        """Wait until the clock is read again after `readings`; False, with the clock moved past every limit, when it
        is not read within the hang bound."""
        with self.looked:
            if self.looked.wait_for(lambda: self.readings > readings, STARTUP_SECONDS):
                return True
            self.now += 1e9
            return False

    def advance_once_read(self, seconds: float) -> threading.Thread:
        """Move the clock on by `seconds` once the code reads it after now, from a thread of its own, so a read the
        test is about to make sets its limit first and then sees it run out."""
        readings = self.readings
        mover = threading.Thread(target=lambda: self.read_since(readings) and self.advance(seconds), daemon=True)
        mover.start()
        return mover

    @contextmanager
    def installed(self) -> Iterator[MovedClock]:
        with mock.patch.object(bounded_process, "time", SimpleNamespace(monotonic=self.monotonic)):
            yield self


class RecordingTree:
    """A process tree that records being held and left, and gives the command the start options it is made with."""

    def __init__(self, options: dict[str, Any]) -> None:
        self.options = options
        self.events: list[str] = []

    def start_options(self) -> dict[str, Any]:
        return self.options

    @contextmanager
    def hold(self, process: subprocess.Popen[bytes]) -> Iterator[None]:
        self.events.append("held")
        try:
            yield
        finally:
            self.events.append("left with the command gone" if process.poll() is not None else "left running")


class OnceWritten(RecordingTree):
    """Holds the command only once it has created `written`, so its time limit starts after its output is out and how
    long start-up takes never decides what a timeout carries."""

    def __init__(self, written: Path) -> None:
        super().__init__({})
        self.written = written

    @contextmanager
    @override
    def hold(self, process: subprocess.Popen[bytes]) -> Iterator[None]:
        deadline = time.monotonic() + STARTUP_SECONDS
        while not self.written.exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        yield


@contextmanager
def started_processes() -> Iterator[list[subprocess.Popen[bytes]]]:
    """Each process started while inside, recorded so a test can ask whether it is still running once a call has
    returned, and killed on leaving."""
    started: list[subprocess.Popen[bytes]] = []
    popen = subprocess.Popen

    def recorded(*args: Any, **kwargs: Any) -> subprocess.Popen[bytes]:
        started.append(popen(*args, **kwargs))
        return started[-1]

    try:
        with mock.patch.object(subprocess, "Popen", side_effect=recorded):
            yield started
    finally:
        for process in started:
            process.kill()
            process.wait()


class BoundedProcessTests(unittest.TestCase):
    def test_streaming_can_bound_stdout_and_stderr_together(self) -> None:
        program = (
            "import sys; assert sys.stdin.buffer.read() == b''; "
            "sys.stdout.write('out'); sys.stdout.flush(); sys.stderr.write('err')"
        )
        with bounded_process.streaming(
            [sys.executable, "-c", program], idle_timeout=60, timeout=60, merge_stderr=True
        ) as running:
            running.stdin.close()
            self.assertEqual(b"outerr", running.read(100))
            self.assertEqual(0, running.wait())
            self.assertEqual(b"", running.errors(100))

    def test_the_command_reads_no_stdin_and_sees_every_prompt_turned_off(self) -> None:
        inherited = {
            "KEPT": "a value",
            "GIT_TERMINAL_PROMPT": "1",
            "GIT_ASKPASS": "an askpass helper",
            "SSH_ASKPASS": "another helper",
            "SSH_ASKPASS_REQUIRE": "force",
            "GCM_INTERACTIVE": "auto",
        }
        with mock.patch.dict("os.environ", inherited):
            finished = run_bounded([sys.executable, "-c", ENVIRONMENT_PROGRAM], 60)
        self.assertEqual(0, finished.returncode)
        self.assertEqual(
            {"stdin": "", "variables": {**NO_PROMPT, "KEPT": "a value"}},
            json.loads(finished.stdout),
        )

    def test_given_input_is_the_whole_stdin_with_every_prompt_still_off(self) -> None:
        with mock.patch.dict("os.environ", {"KEPT": "kept", "GIT_TERMINAL_PROMPT": "1", "GCM_INTERACTIVE": "auto"}):
            finished = run_bounded([sys.executable, "-c", ENVIRONMENT_PROGRAM], 60, input_bytes=b"given\n")
        self.assertEqual(0, finished.returncode)
        self.assertEqual(
            {"stdin": "given\n", "variables": {**NO_PROMPT, "KEPT": "kept"}},
            json.loads(finished.stdout),
        )

    def test_input_larger_than_a_pipe_arrives_byte_for_byte_and_then_ends(self) -> None:
        given = bytes(range(256)) * 8192 + b"\r\n\0 last"  # 2 MiB, far past any pipe's buffer
        program = (
            "import hashlib, sys; data = sys.stdin.buffer.read(); after = sys.stdin.buffer.read(); "
            "print(len(data), hashlib.sha256(data).hexdigest(), len(after))"
        )
        finished = run_bounded([sys.executable, "-c", program], 60, input_bytes=given)
        self.assertEqual((0, b""), (finished.returncode, finished.stderr))
        self.assertEqual(f"{len(given)} {hashlib.sha256(given).hexdigest()} 0", finished.stdout.decode().strip())

    def test_a_command_that_reads_none_of_its_input_still_finishes(self) -> None:
        # Input written to a pipe the command never reads would block past the limit, which then raises.
        finished = run_bounded([sys.executable, "-c", "pass"], 60, input_bytes=b"x" * (4 * 1024 * 1024))
        self.assertEqual(Finished(0, b"", b""), finished)

    def test_the_time_limit_covers_a_command_given_input(self) -> None:
        program = "import sys, time; sys.stdin.buffer.read(); time.sleep(600)"
        with started_processes() as started:
            with self.assertRaises(subprocess.TimeoutExpired):
                run_bounded([sys.executable, "-c", program], 0.5, input_bytes=b"request\n")
            self.assertIsNotNone(started[0].poll(), "the command was killed, not waited out")

    def test_exit_status_and_both_streams_are_returned_as_bytes(self) -> None:
        program = "import sys; sys.stdout.buffer.write(b'out \\xff'); sys.stderr.buffer.write(b'err'); sys.exit(4)"
        self.assertEqual(Finished(4, b"out \xff", b"err"), run_bounded([sys.executable, "-c", program], 60))

    def test_stdout_may_go_to_a_file_of_the_callers(self) -> None:
        program = "import sys; sys.stdout.buffer.write(bytes(range(256)))"
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "out"
            with target.open("wb") as handle:
                finished = run_bounded([sys.executable, "-c", program], 60, stdout=handle)
            self.assertEqual(bytes(range(256)), target.read_bytes())
        self.assertEqual(Finished(0, b"", b""), finished)

    def test_stderr_may_go_to_a_file_of_the_callers_and_share_it_with_stdout(self) -> None:
        program = (
            "import sys; sys.stdout.write('one '); sys.stdout.flush(); sys.stderr.write('two '); sys.stderr.flush(); "
            "sys.stdout.write('three')"
        )
        with tempfile.TemporaryDirectory() as temporary:
            alone, shared = Path(temporary) / "alone", Path(temporary) / "shared"
            with alone.open("wb") as handle:
                separate = run_bounded([sys.executable, "-c", program], 60, stderr=handle)
            with shared.open("wb") as handle:
                together = run_bounded([sys.executable, "-c", program], 60, stdout=handle, stderr=handle)
            self.assertEqual((b"two ", b"one two three"), (alone.read_bytes(), shared.read_bytes()))
        self.assertEqual((Finished(0, b"one three", b""), Finished(0, b"", b"")), (separate, together))

    def test_the_command_may_run_in_another_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "a folder"
            directory.mkdir()
            finished = run_bounded([sys.executable, "-c", "import os; print(os.getcwd())"], 60, cwd=directory)
            self.assertEqual(directory.resolve(), Path(finished.stdout.decode().strip()).resolve())

    def test_a_command_that_runs_too_long_is_killed_and_raises(self) -> None:
        with started_processes() as started:
            with self.assertRaises(subprocess.TimeoutExpired):
                run_bounded([sys.executable, "-c", "import time; time.sleep(600)"], 0.5)
            self.assertIsNotNone(started[0].poll(), "the command was killed, not waited out")

    def test_a_process_left_holding_the_output_does_not_hold_the_timeout(self) -> None:
        # The command starts a child that inherits its output and outlives it, as git-remote-https can. The child holds
        # it until the test releases it, so a call that read the output to its end would return only once the child
        # had gone and created its marker. The folder goes only once the child has ended: a marker created while the
        # folder is removed fails the removal, and a child whose release file went first would run on to its cap.
        with tempfile.TemporaryDirectory() as temporary:
            release, marker, started = (Path(temporary) / name for name in ("release", "marker", "started"))
            program = (
                "import subprocess, sys, time\n"
                f"held = subprocess.Popen([sys.executable, '-c', {HELD_PROGRAM!r}, *{[str(release), str(marker)]!r}])\n"
                f"print(held.pid, flush=True); open({str(started)!r}, 'w').close()\n"
                "time.sleep(600)\n"
            )
            try:
                with self.assertRaises(subprocess.TimeoutExpired) as raised:
                    run_bounded([sys.executable, "-c", program], 1, tree=OnceWritten(started))
                self.assertFalse(marker.exists(), "the call returned while the child still held the output")
            finally:
                release.touch()
            child = int(raised.exception.output)
            self.assertTrue(ended(child, STARTUP_SECONDS), f"process {child} still ran after its release")

    def test_a_missing_command_raises_file_not_found(self) -> None:
        with self.assertRaises(FileNotFoundError):
            run_bounded(["coding-agent-skills-no-such-command"], 60)

    def test_output_past_the_limit_is_cut_from_each_stream_and_the_cut_named(self) -> None:
        program = "import sys; sys.stdout.buffer.write(b'o' * 100); sys.stderr.buffer.write(b'e' * 7); sys.exit(3)"
        finished = run_bounded([sys.executable, "-c", program], 60, output_limit=10)
        self.assertEqual(
            Finished(3, b"o" * 10 + b"\n[output cut: 90 bytes past the first 10 not kept]\n", b"e" * 7), finished
        )

    def test_output_within_the_limit_is_returned_whole_with_no_note(self) -> None:
        program = "import sys; sys.stdout.buffer.write(b'x' * 10)"
        self.assertEqual(Finished(0, b"x" * 10, b""), run_bounded([sys.executable, "-c", program], 60, output_limit=10))

    def test_a_timeout_carries_the_output_written_so_far_cut_to_the_limit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            written = Path(temporary) / "written"
            program = (
                "import sys, time; sys.stdout.buffer.write(b'begun' * 4); sys.stdout.flush(); "
                "sys.stderr.buffer.write(b'note'); sys.stderr.flush(); "
                f"open({str(written)!r}, 'w').close(); time.sleep(60)"
            )
            command = [sys.executable, "-c", program]
            with self.assertRaises(subprocess.TimeoutExpired) as raised:
                run_bounded(command, 0.5, output_limit=8, tree=OnceWritten(written))
        self.assertEqual(command, raised.exception.cmd)
        self.assertEqual(0.5, raised.exception.timeout)
        self.assertEqual(b"begunbeg\n[output cut: 12 bytes past the first 8 not kept]\n", raised.exception.output)
        self.assertEqual(b"note", raised.exception.stderr)

    def test_a_kill_not_reported_in_time_still_raises_the_callers_limit_with_the_output(self) -> None:
        popen = subprocess.Popen
        with tempfile.TemporaryDirectory() as temporary:
            written = Path(temporary) / "written"
            program = f"import time; print('begun', flush=True); open({str(written)!r}, 'w').close(); time.sleep(600)"
            command = [sys.executable, "-c", program]
            with started_processes() as started:
                # The kill does nothing, so the command is still running when its allowance ends.
                with (
                    mock.patch.object(popen, "kill"),
                    mock.patch.object(bounded_process, "KILL_WAIT_SECONDS", 0.2),
                    self.assertRaises(subprocess.TimeoutExpired) as raised,
                ):
                    run_bounded(command, 0.5, tree=OnceWritten(written))
                # The limit and the allowance, not the command's ten minutes of sleep, bound the call.
                self.assertIsNone(started[0].poll(), "the call returned while the command still ran")
        self.assertEqual(command, raised.exception.cmd)
        self.assertEqual(0.5, raised.exception.timeout)
        self.assertEqual(b"begun", raised.exception.output.strip())

    def test_a_given_environment_is_the_whole_environment_with_no_prompt_turned_off(self) -> None:
        given = {**os.environ, "KEPT": "given"}
        given.pop("GIT_TERMINAL_PROMPT", None)
        finished = run_bounded([sys.executable, "-c", ENVIRONMENT_PROGRAM], 60, env=given)
        variables = json.loads(finished.stdout)["variables"]
        self.assertEqual(
            {"GIT_TERMINAL_PROMPT": None, "GCM_INTERACTIVE": given.get("GCM_INTERACTIVE"), "KEPT": "given"},
            {name: variables[name] for name in ("GIT_TERMINAL_PROMPT", "GCM_INTERACTIVE", "KEPT")},
        )

    def test_a_tree_starts_the_command_and_is_left_once_it_has_finished(self) -> None:
        tree = RecordingTree({"close_fds": True})
        popen = subprocess.Popen
        with mock.patch.object(subprocess, "Popen", side_effect=popen) as started:
            finished = run_bounded([sys.executable, "-c", "print('done')"], 60, tree=tree)
        self.assertEqual(0, finished.returncode)
        self.assertIs(True, started.call_args.kwargs["close_fds"])
        self.assertEqual(["held", "left with the command gone"], tree.events)

    def test_a_tree_is_left_after_a_timeout_kills_the_command(self) -> None:
        tree = RecordingTree({})
        with self.assertRaises(subprocess.TimeoutExpired):
            run_bounded([sys.executable, "-c", "import time; time.sleep(60)"], 0.5, tree=tree)
        self.assertEqual(["held", "left with the command gone"], tree.events)

    def test_the_prompt_switches(self) -> None:
        self.assertEqual(NO_PROMPT, bounded_process.NON_INTERACTIVE)

    def test_git_starts_no_askpass_helper_however_one_is_set(self) -> None:
        # git asks GIT_ASKPASS, then core.askPass, then SSH_ASKPASS before the terminal, so each set alone would run a
        # helper that may wait for a person until the time limit; the default and the isolated environment stop all
        # three, and git fails at once. The conftest removes every GIT_* variable, so the test sets its own. Each row
        # first runs the same command in the same environment less the askpass switches, which must call the helper,
        # so the row shows git can start it and its silence under the switches is theirs.
        with tempfile.TemporaryDirectory() as folder:
            helper = Path(folder, "askpass.sh")
            helper.write_text(ASKPASS_SCRIPT, encoding="utf-8", newline="\n")
            helper.chmod(0o755)
            log = Path(folder, "calls.log")
            # Forward slashes, which git's own shell reads on Windows too.
            helper_path = helper.as_posix()
            askpass_switches = {"GIT_ASKPASS", "SSH_ASKPASS", "SSH_ASKPASS_REQUIRE"}
            rows: dict[str, tuple[dict[str, str], list[str], bool]] = {
                "GIT_ASKPASS": ({"GIT_ASKPASS": helper_path}, [], False),
                "SSH_ASKPASS": ({"SSH_ASKPASS": helper_path}, [], False),
                "core.askPass": ({}, ["-c", f"core.askPass={helper_path}"], False),
                "SSH_ASKPASS, isolated": ({"SSH_ASKPASS": helper_path}, [], True),
            }
            for row, (variables, settings, isolated) in rows.items():
                with self.subTest(row=row), mock.patch.dict(os.environ, {**variables, "ASKPASS_LOG": str(log)}):
                    command = ["git", "-c", "credential.helper=", *settings, "credential", "fill"]
                    guarded = (
                        bounded_process.isolated_git_environment()
                        if isolated
                        else bounded_process.non_interactive_environment()
                    )
                    control = {
                        **{name: value for name, value in guarded.items() if name not in askpass_switches},
                        **variables,
                    }
                    log.unlink(missing_ok=True)
                    called = run_bounded(command, 60, input_bytes=CREDENTIAL_REQUEST, env=control, cwd=Path(folder))
                    self.assertTrue(log.exists(), called.stderr)
                    self.assertEqual(0, called.returncode, called.stderr)
                    log.unlink()
                    environment = guarded if isolated else None
                    finished = run_bounded(
                        command, 60, input_bytes=CREDENTIAL_REQUEST, env=environment, cwd=Path(folder)
                    )
                    self.assertFalse(log.exists(), log.read_text(encoding="utf-8") if log.exists() else "")
                    self.assertEqual(128, finished.returncode, finished.stderr)

    def test_the_default_environment_leaves_out_every_repository_selecting_variable_in_any_case(self) -> None:
        kept = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "a.b", "GIT_CONFIG_VALUE_0": "c", "GIT_SSH_COMMAND": "ssh"}
        selecting = dict.fromkeys(bounded_process.REPOSITORY_VARIABLES, "elsewhere")
        with mock.patch.dict(os.environ, {**selecting, **kept}):
            environment = bounded_process.non_interactive_environment()
        self.assertEqual(set(), set(selecting) & set(environment))
        self.assertEqual(kept, {name: environment[name] for name in kept})
        self.assertEqual(
            {"PATH": "a path"}, bounded_process.without_repository_variables({"git_dir": "x", "PATH": "a path"})
        )

    def test_the_isolated_git_environment_keeps_no_git_variable_and_switches_the_configuration_off(self) -> None:
        null = "nul" if os.name == "nt" else "/dev/null"
        given = {**selecting_environment(), "git_trace": "1", "GIT_EXEC_PATH": "elsewhere", "PATH_KEPT": "kept"}
        with mock.patch.dict(os.environ, given, clear=True):
            environment = bounded_process.isolated_git_environment()
        self.assertEqual(
            {
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_ASKPASS": "",
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": null,
                "GIT_ATTR_NOSYSTEM": "1",
            },
            {name: value for name, value in environment.items() if name.upper().startswith("GIT_")},
        )
        self.assertEqual(
            ("", "never", "never", "1", "kept"),
            tuple(
                environment[name]
                for name in ("SSH_ASKPASS", "SSH_ASKPASS_REQUIRE", "GCM_INTERACTIVE", "GH_PROMPT_DISABLED", "PATH_KEPT")
            ),
        )

    def test_the_one_builder_leaves_out_exactly_the_repository_selecting_variables_in_any_case(self) -> None:
        given = {
            **dict.fromkeys(REPOSITORY_SELECTING, "elsewhere"),
            **{name.lower(): "elsewhere" for name in REPOSITORY_SELECTING},
            **{name.title(): "elsewhere" for name in REPOSITORY_SELECTING},
            **CONFIGURING,
            "PATH": "a path",
        }
        self.assertEqual({**CONFIGURING, "PATH": "a path"}, bounded_process.without_repository_variables(given))

    def test_a_command_given_an_environment_sees_no_repository_selecting_variable(self) -> None:
        finished = run_bounded([sys.executable, "-c", GIT_VARIABLES_PROGRAM], 60, env=selecting_environment())
        self.assertEqual(0, finished.returncode, finished.stderr)
        seen = json.loads(finished.stdout)
        self.assertEqual(set(), set(REPOSITORY_SELECTING) & set(seen))
        self.assertEqual(CONFIGURING, {name: seen.get(name) for name in CONFIGURING})

    def test_each_repository_selecting_variable_in_a_given_environment_is_left_out_whatever_its_value(self) -> None:
        # A given environment may be built from another process's, such as a hook's, so a variable in it is never one
        # the caller chose: each is left out, GIT_INDEX_FILE too, at a value this process did not inherit.
        base = bounded_process.without_repository_variables(os.environ)
        for name in REPOSITORY_SELECTING:
            with self.subTest(variable=name):
                given = {**base, name: "a value another process set"}
                seen = json.loads(run_bounded([sys.executable, "-c", GIT_VARIABLES_PROGRAM], 60, env=given).stdout)
                self.assertNotIn(name, seen)

    def test_a_command_sees_no_trace_or_stream_redirection_and_trace2_s_targets_off(self) -> None:
        # A trace on stderr would turn git's quiet no, exit 1 with nothing on stderr, into a failure, and Git for
        # Windows would move a stream elsewhere; trace2's three targets set to 0 outrank one a configuration names.
        traced = {
            "GIT_TRACE": "1",
            "GIT_TRACE_PACKET": "1",
            "GIT_TRACE_SETUP": "1",
            "GIT_TRACE2": "1",
            "GIT_TRACE2_PERF": "/a trace",
            "GIT_TRACE2_EVENT": "2",
            "GIT_TRACE2_BRIEF": "1",
            "GIT_REDIRECT_STDIN": "a file",
            "GIT_REDIRECT_STDOUT": "a file",
            "GIT_REDIRECT_STDERR": "2>&1",
        }
        if sys.platform != "win32":  # Windows holds one variable per name whatever its case
            traced.update({"git_trace": "1", "Git_Redirect_Stderr": "2>&1"})
        expected = {"GIT_TRACE2": "0", "GIT_TRACE2_PERF": "0", "GIT_TRACE2_EVENT": "0"}
        program = [sys.executable, "-c", GIT_VARIABLES_PROGRAM]

        def tracing(seen: dict[str, str]) -> dict[str, str]:
            return {name: value for name, value in seen.items() if name.startswith(("GIT_TRACE", "GIT_REDIRECT"))}

        with mock.patch.dict(os.environ, traced):
            for given in (None, dict(os.environ)):
                with self.subTest(environment="given" if given else "inherited"):
                    finished = run_bounded(program, 60, env=given)
                    self.assertEqual(0, finished.returncode, finished.stderr)
                    self.assertEqual(expected, tracing(json.loads(finished.stdout)))
                    with bounded_process.streaming(program, idle_timeout=60, env=given) as running:
                        running.end_input()
                        self.assertEqual(expected, tracing(json.loads(running.read(1 << 20))))
                        self.assertEqual(0, running.wait())

    def test_a_git_reads_each_object_as_itself_whatever_stands_in_for_it(self) -> None:
        # A replace ref gives an object another's content, and a grafts file gives a commit other parents. git prints a
        # hint on stderr where it reads a grafts file, even an empty one, which would end its quiet no.
        with tempfile.TemporaryDirectory() as temporary:
            repository = Path(temporary) / "a repository"

            def plain(*arguments: str, data: bytes | None = None) -> str:
                command = ["git", "-C", str(repository), "-c", "user.name=A", "-c", "user.email=a@example.invalid"]
                done = subprocess.run([*command, *arguments], input=data, capture_output=True, check=True)
                return done.stdout.decode("utf-8").strip()

            repository.mkdir()
            plain("init", "--quiet")
            tree = plain("mktree", data=b"")
            mine, other = (plain("hash-object", "-w", "--stdin", data=data) for data in (b"mine", b"another"))
            commits: list[str] = []
            for message in ("first", "second", "third"):
                parents = [word for parent in commits[-1:] for word in ("-p", parent)]
                commits.append(plain("commit-tree", tree, *parents, "-m", message))
            plain("replace", mine, other)
            reading = ["git", "-C", str(repository), "cat-file", "blob", mine]
            listing = ["git", "-C", str(repository), "rev-list", commits[2]]
            self.assertEqual("another", plain(*reading[3:]), "git reads the replacement")
            grafts = repository / ".git" / "info" / "grafts"
            grafts.parent.mkdir(exist_ok=True)
            grafts.write_text(f"{commits[2]}\n", encoding="ascii")
            self.assertEqual(commits[2], plain(*listing[3:]), "git reads the graft")
            history = "".join(f"{commit}\n" for commit in reversed(commits)).encode("ascii")
            chosen = {"GIT_REPLACE_REF_BASE": "refs/replace/", "GIT_GRAFT_FILE": str(grafts)}
            for given in (None, {**os.environ, **chosen}, bounded_process.isolated_git_environment()):
                for command, own in ((reading, b"mine"), (listing, history)):
                    with self.subTest(command=command[3], given=given is not None):
                        self.assertEqual(Finished(0, own, b""), run_bounded(command, 60, env=given))
                        with bounded_process.streaming(command, idle_timeout=60, env=given) as running:
                            running.end_input()
                            self.assertEqual(own, running.read(1 << 20))
                            self.assertEqual((0, b""), (running.wait(), running.errors(1 << 20)))

    def test_the_index_file_keyword_alone_names_the_commands_index(self) -> None:
        # index_file is the one way to set GIT_INDEX_FILE: it names the index whatever an environment, given or
        # inherited, holds, and without it none reaches the command.
        program = [sys.executable, "-c", GIT_VARIABLES_PROGRAM]
        index = Path(tempfile.gettempdir()) / "a throwaway index"
        with mock.patch.dict(os.environ, {"GIT_INDEX_FILE": "an inherited index"}):
            rows = {
                "no environment given": (None, index, str(index)),
                "an environment holding another": ({**os.environ, "GIT_INDEX_FILE": "another"}, index, str(index)),
                "no keyword, an inherited one": (None, None, None),
                "no keyword, a given one": ({**os.environ, "GIT_INDEX_FILE": "another"}, None, None),
            }
            for row, (given, index_file, expected) in rows.items():
                with self.subTest(row=row):
                    finished = run_bounded(program, 60, env=given, index_file=index_file)
                    self.assertEqual(expected, json.loads(finished.stdout).get("GIT_INDEX_FILE"))

    def test_the_variable_the_keyword_sets_is_the_index_file(self) -> None:
        self.assertEqual("GIT_INDEX_FILE", bounded_process.INDEX_FILE_VARIABLE)
        self.assertIn(bounded_process.INDEX_FILE_VARIABLE, bounded_process.REPOSITORY_VARIABLES)

    def test_a_command_started_with_the_default_environment_sees_no_repository_selecting_variable(self) -> None:
        program = "import os; print(sorted(name for name in os.environ if name.upper().startswith('GIT_')))"
        with mock.patch.dict(os.environ, {"GIT_DIR": "elsewhere", "GIT_INDEX_FILE": "another index"}):
            finished = run_bounded([sys.executable, "-c", program], 60)
        self.assertNotIn(b"GIT_DIR", finished.stdout)
        self.assertNotIn(b"GIT_INDEX_FILE", finished.stdout)
        self.assertIn(b"GIT_TERMINAL_PROMPT", finished.stdout)


# Answers each request line on stdin with "<line> answered" and the environment's prompt switches, then exits.
ANSWERING_PROGRAM = (
    "import os, sys\n"
    "switches = f\"{os.environ.get('GIT_TERMINAL_PROMPT')} {os.environ.get('GCM_INTERACTIVE')}\"\n"
    "for line in sys.stdin.buffer:\n"
    "    sys.stdout.buffer.write(line.strip() + b' answered ' + switches.encode() + bytes([10]))\n"
    "    sys.stdout.flush()\n"
    "sys.stderr.write('done')\n"
    "sys.exit(3)\n"
)


class StreamingTests(unittest.TestCase):
    def test_requests_go_in_and_answers_come_out_with_prompts_off(self) -> None:
        with bounded_process.streaming([sys.executable, "-c", ANSWERING_PROGRAM], idle_timeout=60) as running:
            running.stdin.write(b"first\nsecond\n")
            running.stdin.flush()
            self.assertEqual(b"first answered 0 never\n", running.readline())
            self.assertEqual(b"second", running.read(6))
            self.assertEqual(b" answered 0 never\n", running.readline())
            running.stdin.close()
            self.assertEqual(b"", running.readline())
            self.assertEqual(b"", running.read(1))
            self.assertEqual(3, running.wait())
            self.assertEqual(b"done", running.errors(4))

    def test_errors_gives_at_most_its_limit_from_either_end_and_no_part_of_a_character(self) -> None:
        # A one-byte character, then characters of two, three, and four bytes, each cut at every byte.
        for character in ("\u00e9", "\u20ac", "\U0001f600"):
            written = "a" + character * 3 + "z"
            encoded = written.encode()
            program = f"import sys; sys.stdin.read(); sys.stderr.buffer.write({encoded!r})"
            with bounded_process.streaming([sys.executable, "-c", program], idle_timeout=60) as running:
                running.stdin.close()
                self.assertEqual(0, running.wait())
                for limit in range(1, len(encoded) + 2):
                    with self.subTest(character=character, limit=limit):
                        start, end = running.errors(limit), running.errors(limit, end=True)
                        self.assertLessEqual(max(len(start), len(end)), limit)
                        self.assertGreater(
                            min(len(start), len(end)) + len(character.encode()), min(limit, len(encoded))
                        )
                        self.assertTrue(written.startswith(start.decode()))
                        self.assertTrue(written.endswith(end.decode()))
                self.assertEqual((encoded, encoded), (running.errors(100), running.errors(100, end=True)))

    def test_errors_leaves_a_byte_that_is_not_utf_8_where_nothing_is_cut(self) -> None:
        program = "import sys; sys.stdin.read(); sys.stderr.buffer.write(bytes([0x80, 97, 0xc3]))"
        with bounded_process.streaming([sys.executable, "-c", program], idle_timeout=60) as running:
            running.stdin.close()
            self.assertEqual(0, running.wait())
            self.assertEqual(b"\x80a\xc3", running.errors(3))
            self.assertEqual(b"\x80a\xc3", running.errors(3, end=True))

    def test_a_line_read_with_a_limit_is_cut_and_its_rest_left_to_the_next_read(self) -> None:
        # Sixteen megabytes in one line, written in pieces, then two short lines.
        program = (
            "import sys\n"
            "for _ in range(256):\n"
            "    sys.stdout.buffer.write(b'z' * 65536); sys.stdout.flush()\n"
            "sys.stdout.buffer.write(bytes([10]) + b'short' + bytes([10]) + b'end')\n"
        )
        with bounded_process.streaming([sys.executable, "-c", program], idle_timeout=60) as running:
            self.assertEqual(b"z" * 100, running.readline(100))
            rest = 0
            while not (piece := running.readline(4096)).endswith(b"\n"):
                self.assertLessEqual(len(piece), 4096)
                rest += len(piece)
            self.assertEqual(256 * 65536 - 100, rest + len(piece) - 1)
            self.assertEqual(b"sho", running.readline(3))
            self.assertEqual(b"rt\n", running.readline(100))
            self.assertEqual(b"end", running.readline(100))
            self.assertEqual(b"", running.readline(100))
            self.assertEqual(0, running.wait())

    def test_output_that_keeps_arriving_never_times_out(self) -> None:
        # One read asks for every chunk, as a large tree or blob is read. The command answers each request with a
        # chunk, and before each request, once the last chunk has reached the read, the test's clock moves on by part
        # of the idle limit and the read looks at it while it waits. So the one read takes several idle limits in all
        # but never one without a byte, whatever the runner's load. A read that kept one idle limit for the whole
        # call, or across chunks, rather than one from each chunk, raises.
        program = (
            "import sys\nfor line in sys.stdin.buffer:\n    sys.stdout.buffer.write(b'x' * 4096); sys.stdout.flush()\n"
        )
        chunks, step = 8, IDLE_SECONDS * 0.4
        stopped = threading.Event()
        unseen: list[int] = []

        def arrived(running: bounded_process.Streaming, size: int) -> bool:
            # A condition, never a verdict: STARTUP_SECONDS only bounds a hang, and the read's end stops the wait.
            deadline = time.monotonic() + STARTUP_SECONDS
            while len(running._buffer) < size and not stopped.is_set() and time.monotonic() < deadline:
                time.sleep(0.01)
            return len(running._buffer) >= size

        def request(running: bounded_process.Streaming, clock: MovedClock) -> None:
            try:
                for turn in range(chunks):
                    if not arrived(running, 4096 * turn):
                        return
                    if not clock.read_since(clock.advance(step)):
                        unseen.append(turn)
                        return
                    if stopped.is_set():
                        return
                    running.stdin.write(b"next\n")
                    running.stdin.flush()
            except OSError:
                clock.advance(1e9)  # the read raises rather than waiting for a request that never comes
                raise

        with (
            MovedClock().installed() as clock,
            bounded_process.streaming([sys.executable, "-c", program], idle_timeout=IDLE_SECONDS) as running,
        ):
            requester = threading.Thread(target=request, args=(running, clock), daemon=True)
            requester.start()
            try:
                read = running.read(4096 * chunks)
            finally:
                stopped.set()
                clock.monotonic()  # a reading, so a requester waiting for one goes on to see the read has ended
                requester.join(STARTUP_SECONDS)
            self.assertEqual([], unseen, "the read looked at the clock after each move")
            self.assertEqual(b"x" * 4096 * chunks, read)
            self.assertGreater(clock.now, IDLE_SECONDS * 3, "the one read outlasted several idle limits")
            # Ending the requests and the wait each hand the idle limit to a real wait, which is not under test.
            running.idle_timeout = STARTUP_SECONDS
            running.end_input()
            self.assertEqual(0, running.wait())

    def test_a_read_that_waits_too_long_raises_even_while_a_child_holds_the_pipe(self) -> None:
        # The command answers once, then stalls, and a program it started holds its stdout open until the test
        # releases it, as the program Git for Windows' git.exe launches does. Killing the command would not end the
        # read; the idle bound does, run out on the test's clock while the program still holds the pipe. Closing then
        # kills the command, which is reported gone at once, and gives the reader only READER_WAIT_SECONDS: a close
        # that waited on it for the kill allowance, here made far longer, would return only once the program let go.
        with tempfile.TemporaryDirectory() as temporary:
            release = Path(temporary) / "release"
            command = [sys.executable, "-c", LAUNCHER_PROGRAM + STALL_PROGRAM, str(release)]
            try:
                with (
                    mock.patch.object(bounded_process, "KILL_WAIT_SECONDS", 600.0),
                    MovedClock().installed() as clock,
                    bounded_process.streaming(command, idle_timeout=IDLE_SECONDS, exit_wait=EXIT_SECONDS) as running,
                ):
                    self.assertEqual(b"ready\n", running.readline().replace(b"\r", b""))
                    clock.advance_once_read(IDLE_SECONDS * 2)
                    with self.assertRaises(subprocess.TimeoutExpired) as raised:
                        running.readline()
                    self.assertEqual(IDLE_SECONDS, raised.exception.timeout)
                self.assertTrue(running._reader.is_alive(), "closing waited for the program holding the pipe")
                with mock.patch.object(running._process, "wait") as waited:
                    running.close()
                waited.assert_not_called()  # closing again waits for nothing
                self.assertNotEqual(0, running._process.returncode, "the stalled command was killed")
            finally:
                release.touch()
            self.assert_nothing_left_behind(running)

    def test_leaving_early_lets_a_command_still_writing_exit_by_itself(self) -> None:
        # Closing stops the reader, which closes the command's stdout, so its next write fails and it exits with a
        # status of its own; only a kill, which the long exit_wait leaves to a close that does not let it exit, gives
        # another.
        program = (
            "import os, sys\ntry:\n    for _ in range(64):\n        sys.stdout.buffer.write(b'y' * (1024 * 1024))\n"
            "except OSError:\n    os._exit(EXITED)\n"
        ).replace("EXITED", str(EXITED_ITSELF))
        command = [sys.executable, "-c", program]
        with bounded_process.streaming(command, idle_timeout=STARTUP_SECONDS, exit_wait=600) as running:
            self.assertEqual(b"y" * 1024, running.read(1024))
        self.assertEqual(EXITED_ITSELF, running._process.returncode, "it ended without being killed")

    def test_an_exception_with_stdin_left_open_ends_its_requests_and_lets_the_command_exit(self) -> None:
        # Answers each request until its requests end, as `git cat-file --batch` does. Leaving the block by an
        # exception before the caller closed stdin must end the requests, or closing waits out the whole exit_wait and
        # kills the command, which the status it ends with shows.
        program = "import sys\nfor line in sys.stdin.buffer:\n    sys.stdout.buffer.write(line); sys.stdout.flush()\n"
        command = [sys.executable, "-c", program]
        with (
            self.assertRaisesRegex(RuntimeError, "the caller failed"),
            bounded_process.streaming(command, idle_timeout=STARTUP_SECONDS, exit_wait=600) as running,
        ):
            running.stdin.write(b"request\n")
            running.stdin.flush()
            self.assertEqual(b"request\n", running.readline().replace(b"\r", b""))
            raise RuntimeError("the caller failed")
        self.assertEqual(0, running._process.returncode)  # it exited by itself rather than being killed

    def stdin_hold(self, case: str) -> dict[str, Any]:
        """STDIN_HOLD_PROGRAM's report for `case`, failing the test when it hangs past its outer limit."""
        command = [sys.executable, "-c", STDIN_HOLD_PROGRAM, str(Path(__file__).resolve().parent), case]
        try:
            finished = subprocess.run(command, capture_output=True, timeout=STDIN_HOLD_LIMIT_SECONDS, check=False)
        except subprocess.TimeoutExpired:
            self.fail(f"the session was still blocked on stdin after {STDIN_HOLD_LIMIT_SECONDS:g} seconds")
        self.assertEqual(0, finished.returncode, finished.stderr.decode("utf-8", "replace"))
        report: dict[str, Any] = json.loads(finished.stdout)
        return report

    def test_closing_kills_a_command_that_never_reads_while_another_thread_is_blocked_writing(self) -> None:
        # The writer thread holds stdin's buffer lock while its write waits for a reader that never comes, so a close
        # that closed stdin first, before its timed wait and kill, waited on the lock for ever, past the outer limit.
        report = self.stdin_hold("thread")
        self.assertLessEqual(report["waits"][0], 0.5, "closing stdin waited no longer than exit_wait")
        self.assertIsNotNone(report["status"], "the command was killed, not left running")
        self.assertNotEqual(0, report["status"])

    def test_a_write_the_command_never_reads_raises_within_the_idle_limit_and_closing_kills_it(self) -> None:
        report = self.stdin_hold("write")
        self.assertEqual("TimeoutExpired 0.5", report["raised"])
        self.assertEqual(0.5, report["waits"][0], "the write waited the idle limit")
        self.assertIsNotNone(report["status"], "the command was killed, not left running")

    def test_a_write_the_session_ends_before_the_idle_limit_raises_the_sessions_limit(self) -> None:
        report = self.stdin_hold("session")
        self.assertEqual("TimeoutExpired 0.5", report["raised"])  # the session's half second, not the idle hour
        self.assertLessEqual(report["waits"][0], 0.5, "the write waited no longer than the session")
        self.assertIsNotNone(report["status"], "the command was killed, not left running")

    def test_a_write_the_command_reads_arrives_and_end_input_ends_its_requests(self) -> None:
        program = "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read()); sys.stdout.flush()"
        with bounded_process.streaming([sys.executable, "-c", program], idle_timeout=STARTUP_SECONDS) as running:
            running.write(b"z" * UNREAD_BYTES)
            running.end_input()
            running.end_input()  # a closed stdin is closed again without error
            self.assertEqual(b"z" * UNREAD_BYTES, running.read(UNREAD_BYTES + 1))
            self.assertEqual(0, running.wait())

    def test_a_write_that_fails_otherwise_on_its_thread_raises_os_error_rather_than_reading_as_done(self) -> None:
        with bounded_process.streaming([sys.executable, "-c", "pass"], idle_timeout=STARTUP_SECONDS) as running:
            with (
                mock.patch("threading.excepthook"),  # the thread's own report of its TypeError
                self.assertRaisesRegex(OSError, r"^the command's stdin failed$"),
            ):
                running.write("text, not bytes")  # type: ignore[arg-type]  # the write's thread raises TypeError
            self.assertEqual(0, running.wait())

    def test_a_write_to_a_command_that_has_exited_raises_os_error(self) -> None:
        with bounded_process.streaming([sys.executable, "-c", "pass"], idle_timeout=STARTUP_SECONDS) as running:
            self.assertEqual(0, running.wait())
            with self.assertRaises(OSError):
                running.write(b"w" * UNREAD_BYTES)

    def test_a_tree_starts_the_command_and_is_left_once_it_has_been_closed(self) -> None:
        tree = RecordingTree({"close_fds": True})
        popen = subprocess.Popen
        with (
            mock.patch.object(subprocess, "Popen", side_effect=popen) as started,
            bounded_process.streaming(
                [sys.executable, "-c", "pass"], idle_timeout=STARTUP_SECONDS, tree=tree
            ) as running,
        ):
            self.assertEqual(["held"], tree.events)
            running.stdin.close()
        self.assertEqual(0, running.wait())
        self.assertIs(True, started.call_args.kwargs["close_fds"])
        self.assertEqual(["held", "left with the command gone"], tree.events)

    def test_a_program_left_running_is_ended_with_the_tree_once_closed(self) -> None:
        program = (
            "import subprocess, sys\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
            "sys.stdout.write(str(child.pid) + chr(10))\n"
            "sys.stdout.flush()\n"
        )
        command = [sys.executable, "-c", program + LAUNCHER_EXIT]
        with bounded_process.streaming(command, idle_timeout=STARTUP_SECONDS, tree=job_tree.process_tree()) as running:
            child = int(running.readline())
            running.stdin.close()
        self.assertFalse(process_status(child).alive, "the program the command left was ended with its tree")

    def test_a_command_its_tree_refuses_is_never_streamed_and_its_pipes_are_closed(self) -> None:
        started: list[subprocess.Popen[bytes]] = []
        popen = subprocess.Popen

        def recorded(*arguments: Any, **options: Any) -> subprocess.Popen[bytes]:
            started.append(popen(*arguments, **options))
            return started[-1]

        class Refusing(RecordingTree):
            @contextmanager
            @override
            def hold(self, process: subprocess.Popen[bytes]) -> Iterator[None]:
                process.kill()
                process.wait(timeout=STARTUP_SECONDS)
                raise job_tree.JobRefused("it could not join a Windows job object")
                yield

        with (
            mock.patch.object(subprocess, "Popen", side_effect=recorded),
            self.assertRaisesRegex(job_tree.JobRefused, "could not join"),
            bounded_process.streaming(SLEEPING, idle_timeout=STARTUP_SECONDS, tree=Refusing({})),
        ):
            self.fail("a refused command is never streamed")
        process = started[0]
        self.assertTrue(process.stdin is not None and process.stdin.closed)
        self.assertTrue(process.stdout is not None and process.stdout.closed)

    def test_closing_after_the_caller_closed_stdin_is_harmless(self) -> None:
        with bounded_process.streaming([sys.executable, "-c", "pass"], idle_timeout=STARTUP_SECONDS) as running:
            running.stdin.close()
        self.assertEqual(0, running.wait())
        running.close()

    def test_a_missing_command_raises_file_not_found(self) -> None:
        with (
            self.assertRaises(FileNotFoundError),
            bounded_process.streaming(["coding-agent-skills-no-such"], idle_timeout=1),
        ):
            pass

    def test_a_given_environment_is_the_whole_environment_with_no_prompt_turned_off(self) -> None:
        given = {name: value for name, value in os.environ.items() if name not in bounded_process.NON_INTERACTIVE}
        given["GIT_TERMINAL_PROMPT"] = "a value with spaces"
        command = [sys.executable, "-c", ANSWERING_PROGRAM]
        with bounded_process.streaming(command, idle_timeout=STARTUP_SECONDS, env=given) as running:
            running.stdin.write(b"first\n")
            running.stdin.close()
            self.assertEqual(b"first answered a value with spaces None\n", running.readline())
            self.assertEqual(3, running.wait())

    def test_a_command_given_an_environment_sees_no_repository_selecting_variable(self) -> None:
        command = [sys.executable, "-c", GIT_VARIABLES_PROGRAM]
        with bounded_process.streaming(command, idle_timeout=STARTUP_SECONDS, env=selecting_environment()) as running:
            running.stdin.close()
            seen = json.loads(running.readline())
            self.assertEqual(0, running.wait())
        self.assertEqual(set(), set(REPOSITORY_SELECTING) & set(seen))
        self.assertEqual(CONFIGURING, {name: seen.get(name) for name in CONFIGURING})

    def test_the_session_timeout_ends_reads_while_output_keeps_arriving(self) -> None:
        # A byte every twentieth of a second for two minutes: the idle limit never fires, the session limit must.
        program = "import sys, time\nfor _ in range(2400):\n    sys.stdout.buffer.write(b'x'); sys.stdout.flush()\n"
        program += "    time.sleep(0.05)\n"
        command = [sys.executable, "-c", program]
        with bounded_process.streaming(command, idle_timeout=STARTUP_SECONDS, timeout=SESSION_SECONDS) as running:
            with self.assertRaises(subprocess.TimeoutExpired) as raised:
                while running.read(1):
                    pass
            self.assertEqual(SESSION_SECONDS, raised.exception.timeout)

    def test_the_session_timeout_bounds_the_wait_and_kills_a_command_still_running_on_leaving(self) -> None:
        # Each wait on the command is given what is left of the session: the caller's wait at most the session, and
        # closing, once the session is over, none of exit_wait's default minute before the kill. Closing's wait is
        # held to the session rather than to zero, since a platform's wait may return a moment before its deadline.
        command = [sys.executable, "-c", "import time; time.sleep(600)"]
        with bounded_process.streaming(command, idle_timeout=STARTUP_SECONDS, timeout=SESSION_SECONDS) as running:
            wait = running._process.wait
            with mock.patch.object(running._process, "wait", side_effect=wait) as waited:
                with self.assertRaises(subprocess.TimeoutExpired):
                    running.wait()
                running.close()
        given = [call.kwargs["timeout"] for call in waited.call_args_list]
        self.assertLessEqual(given[0], SESSION_SECONDS, "the caller's wait took no more than the session")
        self.assertEqual(3, len(given), "the caller's wait, closing's wait, and the wait after the kill")
        self.assertLessEqual(given[1], SESSION_SECONDS, "closing waited no more than the session before the kill")
        self.assertEqual(bounded_process.KILL_WAIT_SECONDS, given[2], "the kill was waited on")
        self.assertNotEqual(0, running._process.returncode, "the command was killed")

    def test_closing_after_the_session_never_waits_on_a_program_holding_stdout(self) -> None:
        # The launcher exits at once while the program it started holds stdout until the test releases it. A close
        # that waited on the reader would wait the whole reader allowance, here made far longer than the bound, as is
        # the kill allowance.
        with tempfile.TemporaryDirectory() as temporary:
            release = Path(temporary) / "release"
            command = [sys.executable, "-c", LAUNCHER_PROGRAM + LAUNCHER_EXIT, str(release)]
            try:
                with (
                    mock.patch.object(bounded_process, "KILL_WAIT_SECONDS", 600.0),
                    mock.patch.object(bounded_process, "READER_WAIT_SECONDS", 600.0),
                    bounded_process.streaming(
                        command, idle_timeout=STARTUP_SECONDS, timeout=SESSION_SECONDS
                    ) as running,
                    self.assertRaises(subprocess.TimeoutExpired),
                ):
                    while running.readline():
                        pass
                self.assertTrue(running._reader.is_alive(), "closing waited for the program holding stdout")
                with mock.patch.object(running._process, "wait") as waited:
                    running.close()
                waited.assert_not_called()  # closing again waits for nothing
            finally:
                release.touch()
            self.assert_nothing_left_behind(running)

    def test_a_session_that_ends_by_itself_drains_its_output_and_leaves_nothing_behind(self) -> None:
        # Four megabytes, far more than the reader's queue holds, so the reader waits on the caller as it reads.
        program = "import sys\nfor _ in range(64):\n    sys.stdout.buffer.write(b'w' * 65536); sys.stdout.flush()\n"
        with bounded_process.streaming([sys.executable, "-c", program], idle_timeout=STARTUP_SECONDS) as running:
            self.assertEqual(b"w" * 65536 * 64, running.read(65536 * 64))
            self.assertEqual(b"", running.read(1))
            self.assertEqual(0, running.wait())
        self.assertFalse(running._reader.is_alive(), "the reader ended with the output")
        self.assertTrue(running._stdout.closed, "the reader closed the command's stdout")
        running.close()

    def test_each_wait_on_closing_has_its_own_allowance(self) -> None:
        # The grace a command gets to exit by itself, the wait for a killed command to be reported gone, and the wait
        # for the reader once the command is gone.
        self.assertEqual(
            (60.0, 10.0, 1.0),
            (bounded_process.EXIT_WAIT_SECONDS, bounded_process.KILL_WAIT_SECONDS, bounded_process.READER_WAIT_SECONDS),
        )

    def test_job_tree_waits_for_a_killed_process_as_long_as_this_module(self) -> None:
        # job_tree imports the wait and does not export it, so its namespace is read for it.
        self.assertIs(bounded_process.KILL_WAIT_SECONDS, vars(job_tree)["KILL_WAIT_SECONDS"])

    def assert_nothing_left_behind(self, running: bounded_process.Streaming) -> None:
        """Once the released program exits, the reader sees stdout end, closes it, and ends."""
        running._reader.join(STARTUP_SECONDS)
        self.assertFalse(running._reader.is_alive(), "the reader ended once the program let go of stdout")
        self.assertTrue(running._stdout.closed, "the reader closed the command's stdout")

    def test_a_command_started_without_its_pipes_is_stopped_and_raises(self) -> None:
        # A kill not reported within its allowance still raises the missing pipes.
        for missing, reported in (("stdin", 0), ("stdout", 0), ("stdin", subprocess.TimeoutExpired("any", 10))):
            with self.subTest(missing=missing, reported=reported):
                process = mock.MagicMock(spec=subprocess.Popen)
                process.wait.side_effect = [reported]
                process.stdin = None if missing == "stdin" else mock.MagicMock()
                process.stdout = None if missing == "stdout" else mock.MagicMock()
                with (
                    mock.patch.object(subprocess, "Popen", return_value=process),
                    self.assertRaisesRegex(OSError, r"^the command started without its pipes$"),
                    bounded_process.streaming(["any"], idle_timeout=1),
                ):
                    pass
                process.kill.assert_called_once_with()
                process.wait.assert_called_once_with(timeout=bounded_process.KILL_WAIT_SECONDS)
