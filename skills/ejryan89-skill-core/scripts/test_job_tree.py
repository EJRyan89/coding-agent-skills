"""Regression tests for the process trees that end every process a command starts: a Windows job object, and a
process group elsewhere."""

from __future__ import annotations

import contextlib
import ctypes
import os
import subprocess
import sys
import tempfile
import time
import unittest
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, override
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ctypes_bindings
import job_tree
from bounded_process import Finished, run_bounded
from job_tree import GroupTree, JobRefused, JobTree, TreeNotEnded
from process_identity import process_status

# Seconds a started program gets to come up on a loaded machine, and a held file to be let go once its holder ends.
STARTUP_SECONDS = 60.0
RELEASE_SECONDS = 10.0
# A command that never exits is refused at SHORT_LIMIT_SECONDS, a short limit, because SignalledTree starts the clock
# only once the command has signalled that it reached its wait, which it gets up to STARTUP_SECONDS to do. The refusal
# may come up to REFUSAL_MARGIN_SECONDS past the limit, which covers killing the command and ending what it started.
SHORT_LIMIT_SECONDS = 1
REFUSAL_MARGIN_SECONDS = 30
ACCESS_DENIED = 5
# What OpenProcess sets for a PID that names no process, and for a process it lacks the quota to open.
INVALID_PARAMETER = 87
NOT_ENOUGH_QUOTA = 1816
# A PID no process has, which a stubbed listing adds to a job's processes.
PHANTOM_PID = 4294967292
# What a kernel call that does not report failure by returning no result returns when it fails: ResumeThread's
# (DWORD)-1, and the Windows error a Pss call returns in place of leaving it as the last error.
FAILED_RESULTS = {
    "ResumeThread": 0xFFFFFFFF,
    "PssCaptureSnapshot": ACCESS_DENIED,
    "PssWalkMarkerCreate": ACCESS_DENIED,
    "PssWalkSnapshot": ACCESS_DENIED,
}
# The process SnapshotKernel's snapshot is of, another process, the job a stubbed job_holding gives, and the handles
# SnapshotKernel hands out: the process resume opens, its snapshot and walk marker, and this process's pseudo-handle.
# A thread's handle is its ID past THREAD_HANDLES.
CHILD = 4242
OTHER_PROCESS = 4243
HELD_JOB = 11
PROCESS_HANDLE = 0x5100
SNAPSHOT_HANDLE = 0x5200
MARKER_HANDLE = 0x5300
CURRENT_PROCESS = 0x5400
THREAD_HANDLES = 0x6000
# What a Pss call returns: success, the end of a walk, and the errors SnapshotKernel's calls fail with, as winerror.h
# gives them. A failed Pss call leaves UNRELATED_ERROR as the last error, which a message naming it read in place of
# the error the call returned.
ERROR_SUCCESS = 0
ERROR_NO_MORE_ITEMS = 259
INVALID_HANDLE = 6
NOT_ENOUGH_MEMORY = 8
BAD_LENGTH = 24
UNRELATED_ERROR = 1
# PSS_THREAD_ENTRY's size for this process's pointers, which resume gives PssWalkSnapshot as its buffer's length.
ENTRY_SIZE = 120 if ctypes.sizeof(ctypes.c_void_p) == 8 else 92
# Starts a program that holds the file named by its first argument open and then creates "<file>.ready", and waits
# for it to be ready; with a second argument, it then runs on, as a command that hangs does, and otherwise it exits.
# Each launcher here that leaves a program running ends with os._exit, which runs no finalizer, so nothing waits on that
# program or warns that it still runs, as a launcher written in another language would leave it.
LAUNCHER_PROGRAM = (
    "import os, subprocess, sys, time\n"
    "held = sys.argv[1]\n"
    'holder = \'import sys, time\\nhandle = open(sys.argv[1], "w")\\nopen(sys.argv[1] + ".ready", "w").close()\\n'
    "time.sleep(120)\\n'\n"
    "child = subprocess.Popen([sys.executable, '-c', holder, held])\n"
    "for _ in range(1200):\n"
    "    if os.path.exists(held + '.ready'): break\n"
    "    time.sleep(0.05)\n"
    "if len(sys.argv) > 2: time.sleep(120)\n"
    "os._exit(0)\n"
)


# Starts a program that writes its PID to the file named by the first argument, and waits for it; with a second
# argument, it then runs on, as a command that hangs does, and otherwise it exits, leaving that program running.
GROUP_LAUNCHER = (
    "import os, subprocess, sys, time\n"
    "ready = sys.argv[1]\n"
    'holder = \'import os, sys, time\\npartial = sys.argv[1] + ".partial"\\nwritten = open(partial, "w")\\n'
    "written.write(str(os.getpid()))\\nwritten.close()\\nos.replace(partial, sys.argv[1])\\ntime.sleep(120)\\n'\n"
    "child = subprocess.Popen([sys.executable, '-c', holder, ready])\n"
    "for _ in range(1200):\n"
    "    if os.path.exists(ready): break\n"
    "    time.sleep(0.05)\n"
    "if len(sys.argv) > 2: time.sleep(120)\n"
    "os._exit(0)\n"
)
SLEEPER = [sys.executable, "-c", "import time; time.sleep(120)"]
# Starts a program that runs on, writes its PID to the file named by its first argument, and exits at once, leaving
# that program running.
QUICK_LAUNCHER = (
    "import os, subprocess, sys\n"
    "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
    "with open(sys.argv[1], 'w') as written:\n"
    "    written.write(str(child.pid))\n"
    "os._exit(0)\n"
)
# Allocates the bytes its first argument gives and says whether Windows let it.
ALLOCATOR = (
    "import sys\n"
    "try:\n"
    "    held = bytearray(int(sys.argv[1]))\n"
    "except MemoryError:\n"
    "    print('refused')\n"
    "else:\n"
    "    print('allocated')\n"
)
# Run in a console of its own, so no other process shares it: with Ctrl-C processed here and in what it starts,
# whatever it inherited, and ignored by this process's own handler, which nothing inherits, it starts a command that
# says it is ready and then sleeps, under a job tree without and then with a process group of its own, sends Ctrl-C to
# every process of its console once the command is ready, and prints for each how the command ended and what it
# printed last. Its first argument is the folder job_tree is imported from.
CONSOLE_INTERRUPT = (
    "import ctypes, signal, subprocess, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "from job_tree import JobTree\n"
    "kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)\n"
    "kernel32.SetConsoleCtrlHandler(None, False)\n"
    "signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
    "command = \"import time\\nprint('ready', flush=True)\\ntime.sleep(5)\\nprint('finished', flush=True)\\n\"\n"
    "for own_group in (False, True):\n"
    "    tree = JobTree(own_group=own_group)\n"
    "    process = subprocess.Popen(\n"
    "        [sys.executable, '-c', command], stdout=subprocess.PIPE, text=True, encoding='utf-8',\n"
    "        **tree.start_options()\n"
    "    )\n"
    "    with tree.hold(process):\n"
    "        process.stdout.readline()\n"
    "        kernel32.GenerateConsoleCtrlEvent(0, 0)\n"
    "        output, _ = process.communicate(timeout=60)\n"
    "    lines = output.split()\n"
    "    print(own_group, process.returncode, lines[-1] if lines else '-', flush=True)\n"
)
# The longest PausedTree waits before it holds the command: long enough for a command that runs meanwhile to start its
# program and exit.
PAUSE_SECONDS = 2.0


def group_stat(pid: int, command: str, state: str, group: int) -> bytes:
    """A /proc/<pid>/stat line as Linux writes it, up to the fields a group's listing reads."""
    return f"{pid} ({command}) {state} 1 {group} {group} 0 -1 0\n".encode()


def ended(pid: int, seconds: float = 20.0) -> bool:
    """Whether the process `pid` has ended within `seconds`. On Windows that is counted only once Windows has signaled
    its process object, which it does after closing every handle the process held, its working directory's among them,
    so the folder it ran in can then be removed; a probe of its exit code reports it gone before that. Elsewhere a
    process has ended once it is gone or waits only to be reaped."""
    if sys.platform != "win32":
        deadline = time.monotonic() + seconds
        while process_status(pid).alive:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.05)
        return True
    from ctypes import wintypes

    synchronize, wait_object_0, invalid_parameter = 0x00100000, 0, 87
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(synchronize, False, pid)
    if not handle:
        error = ctypes.get_last_error()
        if error == invalid_parameter:
            return True  # no process has this PID any more
        raise ctypes.WinError(error)
    try:
        return bool(kernel32.WaitForSingleObject(handle, int(seconds * 1000)) == wait_object_0)
    finally:
        kernel32.CloseHandle(handle)


# This platform's tree, which SignalledTree holds a command in.
if sys.platform == "win32":
    NativeTree = JobTree
else:
    NativeTree = GroupTree


class SignalledTree(NativeTree):
    """Holds the command as this platform's tree does, and lets its time limit start only once the command has
    created `signal`, so how long start-up takes never decides whether the command ran or whether the limit is what
    refused it. `released` is when the clock started. Every suite that times a command under a process tree uses it.

    While held, each wait on the command is recorded in `waits`, as the limit it was given and whether it ran out, so a
    test shows that a limit refused the command by the wait that ran it out, never by how long the call took."""

    def __init__(self, signal: Path, *, hidden_window: bool = False) -> None:
        super().__init__(hidden_window=hidden_window)
        self.signal = signal
        self.released: float | None = None
        self.waits: list[tuple[float | None, bool]] = []

    @contextmanager
    @override
    def hold(self, process: subprocess.Popen[Any]) -> Iterator[None]:
        with super().hold(process):
            deadline = time.monotonic() + STARTUP_SECONDS
            while not self.signal.exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            self.released = time.monotonic()
            wait = process.wait

            def recorded(timeout: float | None = None) -> Any:
                try:
                    status = wait(timeout)
                except subprocess.TimeoutExpired:
                    self.waits.append((timeout, True))
                    raise
                self.waits.append((timeout, False))
                return status

            with mock.patch.object(process, "wait", side_effect=recorded):
                yield

    def assert_ran_out(self, test: unittest.TestCase, limit: float) -> None:
        """That the first wait on the command was given `limit` and ran it out: the command was refused by that limit,
        started only once the command was running, and by no other wait."""
        if self.released is None:
            test.fail("the command ran outside its process tree")
        test.assertEqual((limit, True), self.waits[0] if self.waits else None, "refused by its limit")

    def assert_refused_at_the_limit(self, test: unittest.TestCase, refused: float) -> None:
        """That `refused`, a monotonic time, came no sooner than SHORT_LIMIT_SECONDS after the signal, and within
        REFUSAL_MARGIN_SECONDS of it."""
        if self.released is None:
            test.fail("the command ran outside its process tree")
        test.assertGreaterEqual(refused - self.released, SHORT_LIMIT_SECONDS, "refused no sooner than its limit")
        test.assertLess(refused - self.released, SHORT_LIMIT_SECONDS + REFUSAL_MARGIN_SECONDS, "refused at its limit")


class PausedTree(NativeTree):
    """Holds the command as this platform's tree does, but only once the command has created `started`, or
    PAUSE_SECONDS on, whichever is sooner: a pause between its start and its joining the tree, in which a command
    already running outside the tree would start a program the tree never holds. `ran_before_held` says whether the
    command created `started` during the pause."""

    def __init__(self, started: Path) -> None:
        super().__init__()
        self.started = started
        self.ran_before_held: bool | None = None

    @contextmanager
    @override
    def hold(self, process: subprocess.Popen[Any]) -> Iterator[None]:
        deadline = time.monotonic() + PAUSE_SECONDS
        while not self.started.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.ran_before_held = self.started.exists()
        with super().hold(process):
            yield


class FailingKernel:
    """kernel32 as job_tree calls it, with each call named in `failing` failing as a kernel call does: it returns no
    result, or the value FAILED_RESULTS gives for a call that reports failure otherwise, and leaves ACCESS_DENIED as the
    thread's last error. The arguments of each failed call are kept in order."""

    def __init__(self, *failing: str) -> None:
        self.real = ctypes_bindings.kernel32()
        self.failing = set(failing)
        self.failed: dict[str, list[tuple[Any, ...]]] = {}

    def __getattr__(self, name: str) -> Callable[..., Any]:
        call: Callable[..., Any] = getattr(self.real, name)
        if name not in self.failing:
            return call

        def fail(*arguments: Any) -> int:
            self.failed.setdefault(name, []).append(arguments)
            job_tree.ctypes.set_last_error(ACCESS_DENIED)  # type: ignore[attr-defined]  # Windows only
            return FAILED_RESULTS.get(name, 0)

        return fail


class UnopenableKernel(FailingKernel):
    """kernel32 as FailingKernel gives it, with OpenProcess for `access`, by default the access a job's processes are
    waited on with, failing with `error` as the thread's last error, as it does for a process this user may not open.
    The PIDs refused are kept in order."""

    def __init__(self, error: int, *failing: str, access: int = job_tree.SYNCHRONIZE) -> None:
        super().__init__(*failing)
        self.error = error
        self.access = access
        self.refused: list[int] = []

    @override
    def __getattr__(self, name: str) -> Callable[..., Any]:
        call = super().__getattr__(name)
        if name != "OpenProcess":
            return call

        def open_process(access: int, inherit: bool, pid: int) -> Any:
            if access != self.access:
                return call(access, inherit, pid)
            self.refused.append(pid)
            job_tree.ctypes.set_last_error(self.error)  # type: ignore[attr-defined]  # Windows only
            return None

        return open_process


if sys.platform == "win32":

    class JobTreeTests(unittest.TestCase):
        @override
        def setUp(self) -> None:
            temporary = tempfile.TemporaryDirectory(prefix="job-tree-test.")
            self.addCleanup(temporary.cleanup)
            self.held = Path(temporary.name) / "held.txt"
            self.ready = Path(f"{self.held}.ready")

        def assert_released(self) -> None:
            """The program that held the file has ended: Windows refuses to remove a file another process holds open."""
            self.assertTrue(self.ready.exists(), "the started program never came up")
            deadline = time.monotonic() + RELEASE_SECONDS
            while True:
                try:
                    self.held.unlink()
                    return
                except PermissionError:
                    if time.monotonic() >= deadline:
                        self.fail("the program the command started still holds its file")
                    time.sleep(0.05)

        def test_a_program_left_running_by_a_finished_command_is_ended_with_the_tree(self) -> None:
            finished = run_bounded(
                [sys.executable, "-c", LAUNCHER_PROGRAM, str(self.held)],
                STARTUP_SECONDS,
                tree=SignalledTree(self.ready),
            )
            self.assertEqual(0, finished.returncode)
            self.assert_released()

        def test_a_command_killed_at_its_time_limit_ends_every_program_it_started(self) -> None:
            command = [sys.executable, "-c", LAUNCHER_PROGRAM, str(self.held), "hang"]
            tree = SignalledTree(self.ready)
            with self.assertRaises(subprocess.TimeoutExpired):
                run_bounded(command, 0.5, tree=tree)
            tree.assert_ran_out(self, 0.5)
            self.assert_released()

        def test_a_running_command_that_cannot_join_is_killed_and_refused(self) -> None:
            process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
            self.addCleanup(process.wait)
            self.addCleanup(process.kill)
            with (
                mock.patch.object(job_tree, "job_holding", side_effect=OSError("AssignProcessToJobObject failed")),
                self.assertRaisesRegex(
                    JobRefused, r"^it could not join a Windows job object: AssignProcessToJobObject"
                ),
                JobTree().hold(process),
            ):
                self.fail("a command that cannot join is never held")
            self.assertIsNotNone(process.poll(), "the refused command was killed")

        def test_a_refused_command_whose_kill_is_not_reported_in_time_is_still_refused(self) -> None:
            process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
            self.addCleanup(process.wait)
            self.addCleanup(process.kill)
            with (
                mock.patch.object(job_tree, "job_holding", side_effect=OSError("AssignProcessToJobObject failed")),
                mock.patch.object(process, "kill"),
                mock.patch.object(job_tree, "KILL_WAIT_SECONDS", 0.2),
                self.assertRaisesRegex(
                    JobRefused, r"^it could not join a Windows job object: AssignProcessToJobObject"
                ),
                JobTree().hold(process),
            ):
                self.fail("a command that cannot join is never held")

        def test_a_command_no_job_can_hold_is_killed_before_it_starts_a_program(self) -> None:
            command = [sys.executable, "-c", LAUNCHER_PROGRAM, str(self.held), "hang"]
            joining = "it could not join a Windows job object"
            resuming = "it could not be resumed in its Windows job object"
            for call, refusal, kernel in (
                ("CreateJobObjectW", joining, FailingKernel("CreateJobObjectW")),
                ("SetInformationJobObject", joining, FailingKernel("SetInformationJobObject")),
                ("OpenProcess", joining, FailingKernel("OpenProcess")),
                ("AssignProcessToJobObject", joining, FailingKernel("AssignProcessToJobObject")),
                # Only the open resume asks for, to capture the process's threads, fails here.
                ("OpenProcess", resuming, UnopenableKernel(ACCESS_DENIED, access=0x0400)),
                ("PssCaptureSnapshot", resuming, FailingKernel("PssCaptureSnapshot")),
                ("PssWalkMarkerCreate", resuming, FailingKernel("PssWalkMarkerCreate")),
                ("PssWalkSnapshot", resuming, FailingKernel("PssWalkSnapshot")),
                ("OpenThread", resuming, FailingKernel("OpenThread")),
                ("GetProcessIdOfThread", resuming, FailingKernel("GetProcessIdOfThread")),
                ("ResumeThread", resuming, FailingKernel("ResumeThread")),
            ):
                with (
                    self.subTest(failing=call, refusal=refusal),
                    mock.patch.object(job_tree, "_kernel32", return_value=kernel),
                    self.assertRaises(JobRefused) as raised,
                ):
                    run_bounded(command, STARTUP_SECONDS, tree=JobTree())
                self.assertRegex(
                    str(raised.exception), rf"^{refusal}: {call} failed: .+ \(Windows error {ACCESS_DENIED}\)$"
                )
                time.sleep(1)
                self.assertFalse(self.ready.exists(), "the command was killed before it started its program")

        def test_a_command_that_cannot_be_resumed_once_it_joined_is_killed_with_its_job(self) -> None:
            process = subprocess.Popen(SLEEPER, **JobTree().start_options())
            self.addCleanup(process.wait)
            self.addCleanup(process.kill)
            with (
                mock.patch.object(job_tree, "resume", side_effect=OSError("no thread of process 1 was listed")),
                mock.patch.object(job_tree, "_end_job", wraps=job_tree._end_job) as end_job,
                self.assertRaisesRegex(
                    JobRefused, "^it could not be resumed in its Windows job object: no thread of process 1 was listed$"
                ),
                JobTree().hold(process),
            ):
                self.fail("a command that cannot be resumed is never held")
            self.assertIsNotNone(process.poll(), "the refused command was killed")
            end_job.assert_called_once()

        def test_a_command_already_gone_when_it_would_be_resumed_is_held_in_its_job(self) -> None:
            process = subprocess.Popen([sys.executable, "-c", "pass"])
            process.wait(timeout=STARTUP_SECONDS)
            with (
                mock.patch.object(job_tree, "job_holding", return_value=7),
                mock.patch.object(job_tree, "resume", side_effect=OSError("no thread of process 1 was listed")),
                mock.patch.object(job_tree, "_end_job") as end_job,
                JobTree().hold(process),
            ):
                end_job.assert_not_called()
            end_job.assert_called_once_with(7)

        def test_a_command_started_by_its_tree_runs_only_once_it_has_joined(self) -> None:
            started = Path(f"{self.held}.started")
            process = subprocess.Popen(
                [sys.executable, "-c", "import sys; open(sys.argv[1], 'w').close()", str(started)],
                **JobTree().start_options(),
            )
            self.addCleanup(process.wait)
            self.addCleanup(process.kill)
            time.sleep(PAUSE_SECONDS)
            self.assertIsNone(process.poll(), "the command waits, suspended, to join its job")
            self.assertFalse(started.exists(), "the command has not run before it joined")
            with JobTree().hold(process):
                self.assertEqual(0, process.wait(timeout=STARTUP_SECONDS))
            self.assertTrue(started.exists(), "the command ran once it joined")

        def test_a_job_that_cannot_end_its_processes_ends_them_as_it_closes(self) -> None:
            command = [sys.executable, "-c", LAUNCHER_PROGRAM, str(self.held)]
            for failing in ("TerminateJobObject", "CloseHandle"):
                with self.subTest(failing=failing):
                    kernel = FailingKernel(failing)
                    with mock.patch.object(job_tree, "_kernel32", return_value=kernel):
                        finished = run_bounded(command, STARTUP_SECONDS, tree=SignalledTree(self.ready))
                    self.assertEqual(0, finished.returncode)
                    self.assertIn(failing, kernel.failed)
                    self.assert_released()
                    self.ready.unlink()

        def test_a_job_that_can_neither_end_its_processes_nor_close_says_they_may_still_run(self) -> None:
            command = [sys.executable, "-c", LAUNCHER_PROGRAM, str(self.held)]
            kernel = FailingKernel("TerminateJobObject", "CloseHandle")
            with (
                mock.patch.object(job_tree, "_kernel32", return_value=kernel),
                self.assertRaisesRegex(
                    TreeNotEnded,
                    r"^The job's processes may still run: TerminateJobObject failed: .+; CloseHandle failed: ",
                ),
            ):
                run_bounded(command, STARTUP_SECONDS, tree=SignalledTree(self.ready))
            with self.assertRaises(PermissionError, msg="the error is true: the program still holds its file"):
                self.held.unlink()
            self.assertTrue(ctypes_bindings.kernel32().CloseHandle(kernel.failed["TerminateJobObject"][0][0]))
            self.assert_released()

        def test_leaving_the_tree_returns_only_once_every_program_has_let_go_of_its_files(self) -> None:
            # Ending a job is asynchronous: without the wait, a folder the programs ran in can still be in use here.
            for how, extra, room in (
                ("finished", [], 64),
                ("killed at its limit", ["hang"], 64),
                ("listed in parts", [], 1),
            ):
                with self.subTest(how=how), mock.patch.object(job_tree, "LISTED_PROCESSES", room):
                    command = [sys.executable, "-c", LAUNCHER_PROGRAM, str(self.held), *extra]
                    with contextlib.suppress(subprocess.TimeoutExpired):  # the hanging command is killed at its limit
                        run_bounded(command, 1 if extra else STARTUP_SECONDS, tree=SignalledTree(self.ready))
                    self.assertTrue(self.ready.exists(), "the started program came up")
                    self.held.unlink()  # no retry: nothing holds it any more
                    self.ready.unlink()

        def test_a_job_it_cannot_list_is_ended_and_says_its_processes_may_still_run(self) -> None:
            command = [sys.executable, "-c", LAUNCHER_PROGRAM, str(self.held)]
            with (
                mock.patch.object(job_tree, "_kernel32", return_value=FailingKernel("QueryInformationJobObject")),
                self.assertRaisesRegex(
                    TreeNotEnded,
                    r"^The job's processes may still run: QueryInformationJobObject failed: .+ \(Windows error 5\)$",
                ),
            ):
                run_bounded(command, STARTUP_SECONDS, tree=SignalledTree(self.ready))
            self.assert_released()

        def test_processes_that_have_not_ended_in_time_are_reported(self) -> None:
            timeout = 258  # WAIT_TIMEOUT
            kernel = FailingKernel()
            command = [sys.executable, "-c", LAUNCHER_PROGRAM, str(self.held)]
            with (
                mock.patch.object(job_tree, "_kernel32", return_value=kernel),
                mock.patch.object(kernel, "WaitForSingleObject", return_value=timeout, create=True),
                self.assertRaisesRegex(
                    TreeNotEnded, r"^The job's processes may still run: process \d+ had not ended 10 seconds on$"
                ),
            ):
                run_bounded(command, STARTUP_SECONDS, tree=SignalledTree(self.ready))
            self.assert_released()

        def test_a_process_it_may_not_open_is_waited_for_until_the_job_no_longer_lists_it(self) -> None:
            command = [sys.executable, "-c", LAUNCHER_PROGRAM, str(self.held)]
            process_ids = job_tree._process_ids
            for error in (ACCESS_DENIED, NOT_ENOUGH_QUOTA):
                with self.subTest(error=error):
                    kernel = UnopenableKernel(error)
                    listed: list[int] = []

                    def listing(job: int, listed: list[int] = listed) -> list[int]:
                        ids = process_ids(job)
                        listed.append(len(ids))
                        return ids

                    with (
                        mock.patch.object(job_tree, "_kernel32", return_value=kernel),
                        mock.patch.object(job_tree, "_process_ids", side_effect=listing),
                    ):
                        finished = run_bounded(command, STARTUP_SECONDS, tree=SignalledTree(self.ready))
                    self.assertEqual(0, finished.returncode)
                    self.assertTrue(kernel.refused, "the job's processes were refused to their watcher")
                    self.assertGreater(len(listed), 2, "the ended job was asked again for what it still holds")
                    self.assert_released()
                    self.ready.unlink()

        def test_a_process_it_may_not_open_that_the_job_still_lists_is_reported(self) -> None:
            command = [sys.executable, "-c", LAUNCHER_PROGRAM, str(self.held)]
            process_ids = job_tree._process_ids

            def with_phantom(job: int) -> list[int]:
                return [*process_ids(job), PHANTOM_PID]

            for error in (ACCESS_DENIED, NOT_ENOUGH_QUOTA):
                with self.subTest(error=error):
                    with (
                        mock.patch.object(job_tree, "_kernel32", return_value=UnopenableKernel(error)),
                        mock.patch.object(job_tree, "_process_ids", side_effect=with_phantom),
                        mock.patch.object(job_tree, "KILL_WAIT_SECONDS", 1),
                        self.assertRaisesRegex(
                            TreeNotEnded,
                            rf"^The job's processes may still run: process \d+, which could not be watched "
                            rf"\(OpenProcess failed: .+ \(Windows error {error}\)\), was still in the job 1 "
                            "seconds on$",
                        ),
                    ):
                        run_bounded(command, STARTUP_SECONDS, tree=SignalledTree(self.ready))
                    self.assert_released()
                    self.ready.unlink()

        def test_a_process_it_may_not_open_is_reported_when_only_closing_the_job_ended_it(self) -> None:
            command = [sys.executable, "-c", LAUNCHER_PROGRAM, str(self.held)]
            with (
                mock.patch.object(
                    job_tree, "_kernel32", return_value=UnopenableKernel(ACCESS_DENIED, "TerminateJobObject")
                ),
                self.assertRaisesRegex(
                    TreeNotEnded,
                    r"^The job's processes may still run: process \d+ could not be watched \(OpenProcess failed: .+"
                    r"\(Windows error 5\)\), and the job that could tell was closed$",
                ),
            ):
                run_bounded(command, STARTUP_SECONDS, tree=SignalledTree(self.ready))
            self.assert_released()

        def test_a_process_windows_says_is_gone_is_not_waited_for(self) -> None:
            command = [sys.executable, "-c", LAUNCHER_PROGRAM, str(self.held)]
            kernel = UnopenableKernel(INVALID_PARAMETER)
            with (
                mock.patch.object(job_tree, "_kernel32", return_value=kernel),
                mock.patch.object(job_tree, "_until_unlisted", wraps=job_tree._until_unlisted) as waited,
            ):
                finished = run_bounded(command, STARTUP_SECONDS, tree=SignalledTree(self.ready))
            self.assertEqual(0, finished.returncode)
            self.assertTrue(kernel.refused, "the job's processes were refused to their watcher")
            self.assertEqual({}, waited.call_args.args[1], "no process was left to wait for")
            self.assert_released()

        def test_a_process_has_ended_only_once_windows_has_let_go_of_it(self) -> None:
            process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
            self.addCleanup(process.wait)
            self.addCleanup(process.kill)
            self.assertFalse(ended(process.pid, 0.2), "a running process has not ended")
            process.kill()
            self.assertTrue(ended(process.pid), "a killed process has ended")
            process.wait(timeout=STARTUP_SECONDS)

        def test_a_command_already_gone_when_it_would_join_is_held_without_a_job(self) -> None:
            process = subprocess.Popen([sys.executable, "-c", "pass"])
            process.wait(timeout=STARTUP_SECONDS)
            entered = False
            with (
                mock.patch.object(job_tree, "job_holding", side_effect=OSError("OpenProcess failed")),
                JobTree().hold(process),
            ):
                entered = True
            self.assertTrue(entered)

        def test_a_job_asked_to_bound_its_processes_memory_refuses_an_allocation_past_it_and_no_other_does(
            self,
        ) -> None:
            allocation = str(256 << 20)
            for tree, said in ((JobTree(memory_limit=128 << 20), "refused"), (JobTree(), "allocated")):
                with self.subTest(memory_limit=tree.memory_limit):
                    finished = run_bounded([sys.executable, "-c", ALLOCATOR, allocation], STARTUP_SECONDS, tree=tree)
                    self.assertEqual((0, said), (finished.returncode, finished.stdout.decode().strip()))

        def test_a_ctrl_c_at_the_console_reaches_a_command_only_when_it_has_no_process_group_of_its_own(self) -> None:
            startup = subprocess.STARTUPINFO()  # type: ignore[attr-defined, unused-ignore]  # Windows only
            startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW  # type: ignore[attr-defined, unused-ignore]  # Windows only
            startup.wShowWindow = 0  # SW_HIDE
            finished = subprocess.run(
                [sys.executable, "-c", CONSOLE_INTERRUPT, str(Path(job_tree.__file__).parent)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=STARTUP_SECONDS,
                check=False,
                creationflags=subprocess.CREATE_NEW_CONSOLE,  # type: ignore[attr-defined, unused-ignore]  # Windows only
                startupinfo=startup,
            )
            self.assertEqual(0, finished.returncode, finished.stderr)
            interrupted, shielded = finished.stdout.splitlines()
            self.assertTrue(interrupted.startswith("False "), interrupted)
            self.assertFalse(
                interrupted.endswith(" finished"), "the command without a group of its own was interrupted"
            )
            self.assertEqual("True 0 finished", shielded)

        def test_a_job_that_cannot_be_made_names_the_call_and_the_windows_error(self) -> None:
            kernel32 = mock.Mock()
            kernel32.CreateJobObjectW.return_value = None
            with (
                mock.patch.object(job_tree, "_kernel32", return_value=kernel32),
                mock.patch.object(ctypes, "get_last_error", return_value=5, create=True),
                mock.patch.object(ctypes, "FormatError", return_value="Access is denied. ", create=True),
                self.assertRaisesRegex(OSError, r"^CreateJobObjectW failed: Access is denied\. \(Windows error 5\)$"),
            ):
                job_tree.job_holding(1)

        def test_a_job_that_cannot_take_the_process_is_closed(self) -> None:
            kernel32 = mock.Mock()
            kernel32.CreateJobObjectW.return_value = 11
            kernel32.OpenProcess.return_value = 22
            kernel32.AssignProcessToJobObject.return_value = 0
            with (
                mock.patch.object(job_tree, "_kernel32", return_value=kernel32),
                self.assertRaisesRegex(OSError, "^AssignProcessToJobObject failed: "),
            ):
                job_tree.job_holding(1)
            self.assertEqual([mock.call(11), mock.call(22)], kernel32.CloseHandle.call_args_list)


class SnapshotKernel:
    """kernel32 as resume calls it, scripted, on every platform. The snapshot's walk gives each step of `walk` in turn,
    an entry `(process ID, thread ID)` or a status the walk returns there, and then ERROR_NO_MORE_ITEMS. Each call
    `failing` names fails with that error: a Pss call returns it and leaves UNRELATED_ERROR as the last error, and any
    other call leaves it as the last error. A thread belongs to the process `owners` gives for its ID, else CHILD.
    Every call is kept in order in `calls`; it offers no other call, so a call it lacks, such as a system-wide
    Toolhelp32 snapshot, fails the test."""

    def __init__(
        self,
        walk: list[tuple[int, int] | int],
        failing: dict[str, int] | None = None,
        owners: dict[int, int] | None = None,
    ) -> None:
        self.walk = list(walk)
        self.failing = failing or {}
        self.owners = owners or {}
        self.calls: list[tuple[Any, ...]] = []
        self.error = 0

    def _fails(self, call: str, *, returned: bool = False) -> int | None:
        error = self.failing.get(call)
        if error is not None:
            self.error = UNRELATED_ERROR if returned else error
        return error

    def OpenProcess(self, access: int, inherit: bool, pid: int) -> int | None:
        self.calls.append(("OpenProcess", access, inherit, pid))
        return None if self._fails("OpenProcess") is not None else PROCESS_HANDLE

    def PssCaptureSnapshot(self, process: int, flags: int, context_flags: int, snapshot: Any) -> int:
        self.calls.append(("PssCaptureSnapshot", process, flags, context_flags))
        if (error := self._fails("PssCaptureSnapshot", returned=True)) is not None:
            return error
        snapshot._obj.value = SNAPSHOT_HANDLE
        return ERROR_SUCCESS

    def PssWalkMarkerCreate(self, allocator: Any, marker: Any) -> int:
        self.calls.append(("PssWalkMarkerCreate", allocator))
        if (error := self._fails("PssWalkMarkerCreate", returned=True)) is not None:
            return error
        marker._obj.value = MARKER_HANDLE
        return ERROR_SUCCESS

    def PssWalkSnapshot(self, snapshot: int, information: int, marker: int, buffer: Any, length: int) -> int:
        self.calls.append(("PssWalkSnapshot", snapshot, information, marker, length))
        if not self.walk:
            return ERROR_NO_MORE_ITEMS
        step = self.walk.pop(0)
        if isinstance(step, int):
            self.error = UNRELATED_ERROR
            return step
        entry = buffer._obj
        entry.ProcessId, entry.ThreadId = step
        return ERROR_SUCCESS

    def PssWalkMarkerFree(self, marker: int) -> int:
        self.calls.append(("PssWalkMarkerFree", marker))
        return ERROR_SUCCESS

    def GetCurrentProcess(self) -> int:
        self.calls.append(("GetCurrentProcess",))
        return CURRENT_PROCESS

    def PssFreeSnapshot(self, process: int, snapshot: int) -> int:
        self.calls.append(("PssFreeSnapshot", process, snapshot))
        return ERROR_SUCCESS

    def CloseHandle(self, handle: int) -> int:
        self.calls.append(("CloseHandle", handle))
        return 1

    def OpenThread(self, access: int, inherit: bool, thread_id: int) -> int | None:
        self.calls.append(("OpenThread", access, inherit, thread_id))
        return None if self._fails("OpenThread") is not None else THREAD_HANDLES + thread_id

    def GetProcessIdOfThread(self, thread: int) -> int:
        self.calls.append(("GetProcessIdOfThread", thread))
        if self._fails("GetProcessIdOfThread") is not None:
            return 0
        return self.owners.get(thread - THREAD_HANDLES, CHILD)

    def ResumeThread(self, thread: int) -> int:
        self.calls.append(("ResumeThread", thread))
        return 0xFFFFFFFF if self._fails("ResumeThread") is not None else 1


@contextmanager
def windows_calls(kernel: SnapshotKernel) -> Iterator[None]:
    """job_tree calling `kernel` as kernel32 and reading its errors as Windows would, on any platform: each Windows
    error reads as "Windows says <error>."."""
    with (
        mock.patch.object(job_tree, "_kernel32", return_value=kernel),
        mock.patch.object(job_tree, "sys", mock.Mock(platform="win32")),
        mock.patch.object(ctypes_bindings, "sys", mock.Mock(platform="win32")),
        mock.patch.object(ctypes, "get_last_error", side_effect=lambda: kernel.error, create=True),
        mock.patch.object(ctypes, "FormatError", side_effect=lambda error: f"Windows says {error}. ", create=True),
    ):
        yield


def opened() -> list[tuple[Any, ...]]:
    """The calls resume makes to open the child for its snapshot."""
    return [("OpenProcess", 0x0400, False, CHILD)]


def captured() -> list[tuple[Any, ...]]:
    """The call that captures the child's threads, the child alone."""
    return [("PssCaptureSnapshot", PROCESS_HANDLE, 0x00000080, 0)]


def walked(steps: int) -> list[tuple[Any, ...]]:
    """The calls of a walk that ends after `steps` calls."""
    return [("PssWalkMarkerCreate", None)] + [
        ("PssWalkSnapshot", SNAPSHOT_HANDLE, 3, MARKER_HANDLE, ENTRY_SIZE)
    ] * steps


def released(*, marker: bool = True) -> list[tuple[Any, ...]]:
    """The calls that let go of the walk marker, if one was made, then the snapshot and the child's handle."""
    freed = [("PssWalkMarkerFree", MARKER_HANDLE)] if marker else []
    return [*freed, ("GetCurrentProcess",), ("PssFreeSnapshot", CURRENT_PROCESS, SNAPSHOT_HANDLE), *closed()]


def closed() -> list[tuple[Any, ...]]:
    return [("CloseHandle", PROCESS_HANDLE)]


def resumed(thread_id: int, *, upto: str = "ResumeThread") -> list[tuple[Any, ...]]:
    """The calls that resume the thread `thread_id` once it is shown to be the child's, up to the call `upto`, then the
    close of its handle, which a failed OpenThread leaves none of."""
    thread = THREAD_HANDLES + thread_id
    calls: list[tuple[Any, ...]] = [
        ("OpenThread", 0x0802, False, thread_id),
        ("GetProcessIdOfThread", thread),
        ("ResumeThread", thread),
    ]
    if upto == "OpenThread":
        return calls[:1]
    return [*calls[: [call[0] for call in calls].index(upto) + 1], ("CloseHandle", thread)]


class SnapshotResumeTests(unittest.TestCase):
    """Resuming a command started suspended from a snapshot of its own threads, on every platform, with kernel32
    scripted: what it captures and resumes, and what each failure lets go of before JobTree.hold refuses the command."""

    def test_only_the_child_s_own_threads_are_listed_and_resumed(self) -> None:
        kernel = SnapshotKernel([(CHILD, 11), (CHILD, 12)])
        with windows_calls(kernel):
            job_tree.resume(CHILD)
        self.assertEqual(
            opened() + captured() + walked(3) + released() + resumed(11) + resumed(12),
            kernel.calls,
        )

    def test_a_snapshot_entry_of_another_process_resumes_nothing(self) -> None:
        kernel = SnapshotKernel([(CHILD, 11), (OTHER_PROCESS, 12)])
        with (
            windows_calls(kernel),
            self.assertRaisesRegex(
                OSError, rf"^PssWalkSnapshot listed thread 12 of process {OTHER_PROCESS}, not of process {CHILD}$"
            ),
        ):
            job_tree.resume(CHILD)
        self.assertEqual(opened() + captured() + walked(2) + released(), kernel.calls)

    def test_each_failure_to_resume_kills_the_command_ends_its_job_and_lets_go_of_what_it_took(self) -> None:
        def failed(call: str, error: int) -> str:
            return f"{call} failed: Windows says {error}. (Windows error {error})"

        whole_walk = opened() + captured() + walked(2) + released()
        for case, kernel, reason, calls in (
            (
                "open",
                SnapshotKernel([], {"OpenProcess": ACCESS_DENIED}),
                failed("OpenProcess", ACCESS_DENIED),
                opened(),
            ),
            (
                "capture",
                SnapshotKernel([], {"PssCaptureSnapshot": ACCESS_DENIED}),
                failed("PssCaptureSnapshot", ACCESS_DENIED),
                opened() + captured() + closed(),
            ),
            (
                "marker creation",
                SnapshotKernel([], {"PssWalkMarkerCreate": NOT_ENOUGH_MEMORY}),
                failed("PssWalkMarkerCreate", NOT_ENOUGH_MEMORY),
                opened() + captured() + walked(0) + released(marker=False),
            ),
            (
                "a walk that fails at once",
                SnapshotKernel([INVALID_HANDLE]),
                failed("PssWalkSnapshot", INVALID_HANDLE),
                opened() + captured() + walked(1) + released(),
            ),
            (
                "a walk that fails part-way",
                SnapshotKernel([(CHILD, 11), BAD_LENGTH]),
                failed("PssWalkSnapshot", BAD_LENGTH),
                whole_walk,
            ),
            (
                "a walk that lists no thread",
                SnapshotKernel([]),
                f"no thread of process {CHILD} was listed to resume",
                opened() + captured() + walked(1) + released(),
            ),
            (
                "a walk that lists another process's thread",
                SnapshotKernel([(OTHER_PROCESS, 11)]),
                f"PssWalkSnapshot listed thread 11 of process {OTHER_PROCESS}, not of process {CHILD}",
                opened() + captured() + walked(1) + released(),
            ),
            (
                "a thread that cannot be opened",
                SnapshotKernel([(CHILD, 11)], {"OpenThread": ACCESS_DENIED}),
                failed("OpenThread", ACCESS_DENIED),
                whole_walk + resumed(11, upto="OpenThread"),
            ),
            (
                "a thread whose process cannot be read",
                SnapshotKernel([(CHILD, 11)], {"GetProcessIdOfThread": ACCESS_DENIED}),
                failed("GetProcessIdOfThread", ACCESS_DENIED),
                whole_walk + resumed(11, upto="GetProcessIdOfThread"),
            ),
            (
                "a thread ID another process's thread has taken",
                SnapshotKernel([(CHILD, 11)], owners={11: OTHER_PROCESS}),
                f"thread 11 belongs to process {OTHER_PROCESS}, not to process {CHILD}",
                whole_walk + resumed(11, upto="GetProcessIdOfThread"),
            ),
            (
                "a thread that cannot be resumed",
                SnapshotKernel([(CHILD, 11)], {"ResumeThread": ACCESS_DENIED}),
                failed("ResumeThread", ACCESS_DENIED),
                whole_walk + resumed(11),
            ),
        ):
            process = mock.Mock(pid=CHILD)
            process.poll.return_value = None
            with (
                self.subTest(case=case),
                windows_calls(kernel),
                mock.patch.object(job_tree, "job_holding", return_value=HELD_JOB),
                mock.patch.object(job_tree, "_end_job") as end_job,
            ):
                with self.assertRaises(JobRefused) as raised, JobTree().hold(process):
                    self.fail("a command that cannot be resumed is never held")
                self.assertEqual(f"it could not be resumed in its Windows job object: {reason}", str(raised.exception))
                process.kill.assert_called_once_with()
                end_job.assert_called_once_with(HELD_JOB)
                self.assertEqual(calls, kernel.calls)


def interruptions() -> list[BaseException]:
    """What may leave a call other than an OSError: a Ctrl-C at the console, which is no Exception, and a foreign
    function refusing an argument its declaration does not take."""
    return [KeyboardInterrupt(), ctypes.ArgumentError("argument 1: wrong type")]


def held_command() -> mock.Mock:
    """A command started for a tree, still running."""
    process = mock.Mock(pid=CHILD)
    process.poll.return_value = None
    return process


class ListingKernel(SnapshotKernel):
    """kernel32 as _process_ids calls it, scripted, on every platform: QueryInformationJobObject answers with each of
    `answers` in turn, a Windows error it fails with, saying the job holds ASSIGNED processes, or None, listing `pids`.
    Each call is kept in `calls` with the size of the listing it was given."""

    ASSIGNED = 200

    def __init__(self, answers: list[int | None], pids: list[int]) -> None:
        super().__init__([])
        self.answers = list(answers)
        self.pids = pids

    def QueryInformationJobObject(self, job: int, kind: int, listing: Any, size: int, returned: None) -> int:
        self.calls.append(("QueryInformationJobObject", job, kind, size, returned))
        answer, held = self.answers.pop(0), listing._obj
        if answer is not None:
            self.error, held.NumberOfAssignedProcesses = answer, self.ASSIGNED
            return 0
        held.NumberOfAssignedProcesses = held.NumberOfProcessIdsInList = len(self.pids)
        held.ProcessIdList[: len(self.pids)] = self.pids
        return 1


class ProcessListingTests(unittest.TestCase):
    """Listing a job's processes, on every platform, with kernel32 scripted: a listing too small for the job is asked
    again with room for every process it holds, and any other failure names the call and its error."""

    JOB = 31

    def sizes(self, kernel: ListingKernel) -> list[int]:
        self.assertEqual({("QueryInformationJobObject", self.JOB, 3, None)}, {c[:3] + c[4:] for c in kernel.calls})
        return [call[3] for call in kernel.calls]

    def test_a_listing_too_small_is_asked_again_with_room_for_the_job(self) -> None:
        kernel = ListingKernel([234, None], [41, 42])
        with windows_calls(kernel):
            self.assertEqual([41, 42], job_tree._process_ids(self.JOB))
        first, second = self.sizes(kernel)
        room = ctypes.sizeof(ctypes.c_size_t)
        self.assertEqual((ListingKernel.ASSIGNED - job_tree.LISTED_PROCESSES) * room, second - first)

    def test_any_other_failure_names_the_call_and_its_error(self) -> None:
        kernel = ListingKernel([ACCESS_DENIED], [])
        with (
            windows_calls(kernel),
            self.assertRaisesRegex(
                OSError, r"^QueryInformationJobObject failed: Windows says 5\. \(Windows error 5\)$"
            ),
        ):
            job_tree._process_ids(self.JOB)
        self.assertEqual(1, len(self.sizes(kernel)))


class InterruptedHoldTests(unittest.TestCase):
    """What a tree lets go of when something other than the failures it refuses leaves it before the command is let
    run, such as a Ctrl-C at the console, on every platform: the command is killed and its job or group ended, and the
    exception leaves as it came."""

    def test_a_command_interrupted_while_it_joins_its_job_is_killed(self) -> None:
        for interruption in interruptions():
            process = held_command()
            with (
                self.subTest(interruption=type(interruption).__name__),
                mock.patch.object(job_tree, "job_holding", side_effect=interruption),
                mock.patch.object(job_tree, "resume") as resume,
                mock.patch.object(job_tree, "_end_job") as end_job,
            ):
                with self.assertRaises(type(interruption)) as raised, JobTree().hold(process):
                    self.fail("an interrupted command is never held")
                self.assertIs(interruption, raised.exception)
                process.kill.assert_called_once_with()
                resume.assert_not_called()
                end_job.assert_not_called()  # no job was made to end

    def test_a_command_interrupted_while_it_is_resumed_is_killed_with_its_job(self) -> None:
        for interruption in interruptions():
            process = held_command()
            with (
                self.subTest(interruption=type(interruption).__name__),
                mock.patch.object(job_tree, "job_holding", return_value=HELD_JOB),
                mock.patch.object(job_tree, "resume", side_effect=interruption),
                mock.patch.object(job_tree, "_end_job") as end_job,
            ):
                with self.assertRaises(type(interruption)) as raised, JobTree().hold(process):
                    self.fail("an interrupted command is never held")
                self.assertIs(interruption, raised.exception)
                process.kill.assert_called_once_with()
                end_job.assert_called_once_with(HELD_JOB)

    def test_a_refused_command_whose_kill_is_interrupted_still_has_its_job_ended(self) -> None:
        # Ending the job kills what the interrupted kill may have left, so the command never runs outside its job.
        for case, resumed in (
            ("a resume that fails", OSError("no thread of process 4242 was listed")),
            ("a resume interrupted", KeyboardInterrupt()),
        ):
            process = held_command()
            process.wait.side_effect = KeyboardInterrupt()
            with (
                self.subTest(case=case),
                mock.patch.object(job_tree, "job_holding", return_value=HELD_JOB),
                mock.patch.object(job_tree, "resume", side_effect=resumed),
                mock.patch.object(job_tree, "_end_job") as end_job,
            ):
                with self.assertRaises(KeyboardInterrupt), JobTree().hold(process):
                    self.fail("an interrupted command is never held")
                process.kill.assert_called_once_with()
                end_job.assert_called_once_with(HELD_JOB)

    def test_a_job_interrupted_while_it_takes_the_process_is_closed(self) -> None:
        for call, interruption, closed_handles in (
            ("SetInformationJobObject", ctypes.ArgumentError("argument 3: wrong type"), [11]),
            ("OpenProcess", KeyboardInterrupt(), [11]),
            ("AssignProcessToJobObject", KeyboardInterrupt(), [11, 22]),
        ):
            kernel32 = mock.Mock()
            kernel32.CreateJobObjectW.return_value = 11
            kernel32.OpenProcess.return_value = 22
            getattr(kernel32, call).side_effect = interruption
            with (
                self.subTest(call=call),
                mock.patch.object(job_tree, "_kernel32", return_value=kernel32),
                self.assertRaises(type(interruption)) as raised,
            ):
                job_tree.job_holding(CHILD)
            self.assertIs(interruption, raised.exception)
            self.assertEqual([mock.call(handle) for handle in closed_handles], kernel32.CloseHandle.call_args_list)

    def test_a_command_interrupted_while_its_group_is_read_is_killed_and_its_group_ended(self) -> None:
        for interruption in (KeyboardInterrupt(), PermissionError(1, "Operation not permitted")):
            process = held_command()
            with (
                self.subTest(interruption=type(interruption).__name__),
                mock.patch.object(os, "getpgid", create=True, side_effect=interruption),
                mock.patch.object(job_tree, "end_group") as end_group,
            ):
                with self.assertRaises(type(interruption)) as raised, GroupTree().hold(process):
                    self.fail("an interrupted command is never held")
                self.assertIs(interruption, raised.exception)
                process.kill.assert_called_once_with()
                end_group.assert_called_once_with(CHILD)

    def test_a_command_whose_kill_is_interrupted_while_its_group_is_read_still_has_its_group_ended(self) -> None:
        process = held_command()
        process.wait.side_effect = KeyboardInterrupt()
        with (
            mock.patch.object(os, "getpgid", create=True, side_effect=KeyboardInterrupt()),
            mock.patch.object(job_tree, "end_group") as end_group,
        ):
            with self.assertRaises(KeyboardInterrupt), GroupTree().hold(process):
                self.fail("an interrupted command is never held")
            process.kill.assert_called_once_with()
            end_group.assert_called_once_with(CHILD)


class ProcessTreeTests(unittest.TestCase):
    """What each tree asks of the command's start, and which one this platform uses, on every platform."""

    def test_a_job_tree_starts_the_command_suspended_and_hides_its_window_when_asked(self) -> None:
        self.assertEqual({"creationflags": 0x00000004}, JobTree().start_options())
        self.assertEqual({"creationflags": 0x08000004}, JobTree(hidden_window=True).start_options())

    def test_a_job_tree_starts_the_command_in_a_process_group_of_its_own_only_when_asked(self) -> None:
        self.assertEqual({"creationflags": 0x00000204}, JobTree(own_group=True).start_options())
        self.assertEqual({"creationflags": 0x08000204}, JobTree(hidden_window=True, own_group=True).start_options())
        self.assertEqual({"creationflags": 0x00000004}, JobTree(memory_limit=1 << 20).start_options())

    def test_a_job_bounds_its_processes_memory_only_when_asked(self) -> None:
        limits: list[tuple[int, int]] = []

        def set_information(job: int, kind: int, information: Any, size: int) -> int:
            asked = information._obj
            self.assertEqual((11, 9, ctypes.sizeof(asked)), (job, kind, size))
            limits.append((asked.BasicLimitInformation.LimitFlags, asked.ProcessMemoryLimit))
            return 1

        kernel32 = mock.Mock()
        kernel32.CreateJobObjectW.return_value = 11
        kernel32.SetInformationJobObject.side_effect = set_information
        kernel32.OpenProcess.return_value = 22
        kernel32.AssignProcessToJobObject.return_value = 1
        with mock.patch.object(job_tree, "_kernel32", return_value=kernel32):
            self.assertEqual(11, job_tree.job_holding(1))
            self.assertEqual(11, job_tree.job_holding(1, 5 << 20))
        self.assertEqual([(0x2000, 0), (0x2100, 5 << 20)], limits)

    def test_a_job_tree_asks_its_job_for_the_memory_limit_it_was_given_and_none_otherwise(self) -> None:
        process = mock.Mock(pid=4242)
        for tree, limit in ((JobTree(), None), (JobTree(hidden_window=True), None), (JobTree(memory_limit=7), 7)):
            with (
                self.subTest(memory_limit=limit),
                mock.patch.object(job_tree, "job_holding", return_value=11) as holding,
                mock.patch.object(job_tree, "resume"),
                mock.patch.object(job_tree, "_end_job") as end_job,
                tree.hold(process),
            ):
                holding.assert_called_once_with(4242, limit)
            end_job.assert_called_once_with(11)

    def test_a_group_tree_starts_the_command_as_the_leader_of_a_session_and_hides_nothing(self) -> None:
        for hidden in (False, True):
            with self.subTest(hidden_window=hidden):
                self.assertEqual({"start_new_session": True}, GroupTree(hidden_window=hidden).start_options())

    def test_a_group_tree_holds_a_command_already_reaped_and_ends_its_group(self) -> None:
        # Once its caller has reaped it, the command's PID names no process for getpgid; what it started and left
        # running is still in the group its PID names, so the tree holds it and ends that group, as for a leader.
        process = mock.Mock(pid=4242)
        process.poll.return_value = 0
        with (
            mock.patch.object(os, "getpgid", create=True, side_effect=ProcessLookupError(3, "No such process")),
            mock.patch.object(job_tree, "end_group") as end_group,
        ):
            with GroupTree().hold(process):
                end_group.assert_not_called()
            end_group.assert_called_once_with(4242)
        process.poll.assert_not_called()  # a leader is never checked for having exited, nor killed
        process.kill.assert_not_called()

    def test_a_group_lists_its_processes_still_running_as_proc_shows_them(self) -> None:
        with tempfile.TemporaryDirectory(prefix="group-tree-test.") as temporary:
            proc = Path(temporary)
            for pid, command, state, group in (
                (100, "python3", "S", 7),
                (101, "python3", "Z", 7),  # ended, waiting to be reaped
                (102, "bash", "R", 8),  # another group
                (103, "odd ) 8 (name", "R", 7),
                (104, "python3", "X", 7),
            ):
                (proc / str(pid)).mkdir()
                (proc / str(pid) / "stat").write_bytes(group_stat(pid, command, state, group))
            (proc / "105").mkdir()  # gone before its stat file could be read
            (proc / "self").mkdir()
            with mock.patch.object(job_tree, "PROC", temporary):
                self.assertEqual([100, 103], sorted(job_tree.group_members(7)))
                self.assertEqual([], job_tree.group_members(9))

    def test_ps_lists_a_group_s_processes_still_running(self) -> None:
        listing = b"    1     1 Ss\n  100     7 S\n  101     7 Z\n  102     8 R\n  103     7 R+\n  104     7 Z+\n\n"
        with mock.patch.object(job_tree, "run_bounded", return_value=Finished(0, listing, b"")) as run:
            self.assertEqual([100, 103], job_tree.listed_members(7))
            self.assertEqual([], job_tree.listed_members(9))
        run.assert_called_with(
            ["/bin/ps", "-A", "-o", "pid=,pgid=,stat="],
            10.0,
            env={"LC_ALL": "C", "TZ": "UTC0", "PATH": "/usr/bin:/bin"},
        )

    def test_a_ps_listing_it_cannot_trust_lists_nothing(self) -> None:
        for answer in (
            OSError(2, "No such file"),
            subprocess.TimeoutExpired("ps", 10),
            Finished(1, b"  100     7 S\n", b"ps: denied"),
            Finished(0, b"  100     7\n", b""),
            Finished(0, b"  100  seven S\n", b""),
            Finished(0, b"  \xd9\xa1     7 S\n", b""),
        ):
            with (
                self.subTest(answer=answer),
                mock.patch.object(
                    job_tree,
                    "run_bounded",
                    side_effect=answer if isinstance(answer, BaseException) else None,
                    return_value=answer,
                ),
            ):
                self.assertIsNone(job_tree.listed_members(7))

    def test_the_windows_job_values(self) -> None:
        # Pinned against the values winnt.h and the job object documentation give, not the module's own names.
        self.assertEqual(
            (
                0x0001,
                0x0100,
                9,
                0x00002000,
                0x00000100,
                0x08000000,
                0x00000004,
                0x00000200,
                0x0002,
                0x0800,
                0x0400,
                0x00000080,
                3,
                0,
                259,
                0xFFFFFFFF,
            ),
            (
                job_tree.PROCESS_TERMINATE,
                job_tree.PROCESS_SET_QUOTA,
                ctypes_bindings.JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                job_tree.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
                job_tree.JOB_OBJECT_LIMIT_PROCESS_MEMORY,
                job_tree.CREATE_NO_WINDOW,
                job_tree.CREATE_SUSPENDED,
                job_tree.CREATE_NEW_PROCESS_GROUP,
                job_tree.THREAD_SUSPEND_RESUME,
                job_tree.THREAD_QUERY_LIMITED_INFORMATION,
                job_tree.PROCESS_QUERY_INFORMATION,
                ctypes_bindings.PSS_CAPTURE_THREADS,
                ctypes_bindings.PSS_WALK_THREADS,
                ctypes_bindings.ERROR_SUCCESS,
                job_tree.ERROR_NO_MORE_ITEMS,
                ctypes_bindings.RESUME_FAILED,
            ),
        )

    def test_a_thread_entry_is_laid_out_as_processsnapshot_h_declares_it(self) -> None:
        # Pinned against the offsets C's natural alignment gives the declaration Microsoft documents, with FILETIME as
        # two 32-bit halves on every platform, so a FILETIME whose halves are a C long, 8 bytes on Linux and macOS,
        # fails here wherever the suite runs.
        self.assertEqual(8, ctypes.sizeof(ctypes_bindings.FileTime))
        pointers = ctypes.sizeof(ctypes.c_void_p)
        entry = ctypes_bindings.PssThreadEntry
        offsets = {field[0]: getattr(entry, field[0]).offset for field in entry._fields_}
        if pointers == 8:
            expected = {
                "ExitStatus": 0,
                "TebBaseAddress": 8,
                "ProcessId": 16,
                "ThreadId": 20,
                "AffinityMask": 24,
                "Priority": 32,
                "BasePriority": 36,
                "LastSyscallFirstArgument": 40,
                "LastSyscallNumber": 48,
                "CreateTime": 52,
                "ExitTime": 60,
                "KernelTime": 68,
                "UserTime": 76,
                "Win32StartAddress": 88,
                "CaptureTime": 96,
                "Flags": 104,
                "SuspendCount": 108,
                "SizeOfContextRecord": 110,
                "ContextRecord": 112,
            }
            size = 120
        else:
            expected = {
                "ExitStatus": 0,
                "TebBaseAddress": 4,
                "ProcessId": 8,
                "ThreadId": 12,
                "AffinityMask": 16,
                "Priority": 20,
                "BasePriority": 24,
                "LastSyscallFirstArgument": 28,
                "LastSyscallNumber": 32,
                "CreateTime": 36,
                "ExitTime": 44,
                "KernelTime": 52,
                "UserTime": 60,
                "Win32StartAddress": 68,
                "CaptureTime": 72,
                "Flags": 80,
                "SuspendCount": 84,
                "SizeOfContextRecord": 86,
                "ContextRecord": 88,
            }
            size = 92
        self.assertEqual(expected, offsets)
        self.assertEqual(size, ctypes.sizeof(entry))


class HeldFromTheStartTests(unittest.TestCase):
    """A command is in its tree before it runs, on every platform, so a program it starts and leaves at once is ended
    with the tree however long the command takes to join it."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="held-from-the-start-test.")
        self.addCleanup(temporary.cleanup)
        self.started = Path(temporary.name) / "child.pid"

    def test_a_program_started_by_a_command_that_exits_before_it_joins_is_ended_with_the_tree(self) -> None:
        tree = PausedTree(self.started)
        finished = run_bounded([sys.executable, "-c", QUICK_LAUNCHER, str(self.started)], STARTUP_SECONDS, tree=tree)
        self.assertEqual(0, finished.returncode)
        if sys.platform == "win32":
            self.assertFalse(tree.ran_before_held, "the command waited, suspended, to join its job")
        child = int(self.started.read_text(encoding="utf-8"))
        self.assertTrue(ended(child, 0), "the program the command started has ended with the tree")


if sys.platform != "win32":

    class GroupTreeTests(unittest.TestCase):
        @override
        def setUp(self) -> None:
            temporary = tempfile.TemporaryDirectory(prefix="group-tree-test.")
            self.addCleanup(temporary.cleanup)
            self.ready = Path(temporary.name) / "holder.pid"

        def holder(self) -> int:
            self.assertTrue(self.ready.exists(), "the started program never came up")
            return int(self.ready.read_text(encoding="utf-8"))

        def test_a_program_left_running_by_a_finished_command_is_ended_with_the_tree(self) -> None:
            command = [sys.executable, "-c", GROUP_LAUNCHER, str(self.ready)]
            finished = run_bounded(command, STARTUP_SECONDS, tree=SignalledTree(self.ready))
            self.assertEqual(0, finished.returncode)
            # Leaving the tree returns only once nothing of the group runs, so the program has ended already.
            self.assertTrue(ended(self.holder(), 0), "the program the command started has ended")

        def test_a_command_killed_at_its_time_limit_ends_every_program_it_started(self) -> None:
            command = [sys.executable, "-c", GROUP_LAUNCHER, str(self.ready), "hang"]
            with self.assertRaises(subprocess.TimeoutExpired):
                run_bounded(command, 0.5, tree=SignalledTree(self.ready))
            self.assertTrue(ended(self.holder(), 0), "the program the command started has ended")

        def test_a_command_that_does_not_lead_a_group_of_its_own_is_killed_and_refused(self) -> None:
            process = subprocess.Popen(SLEEPER)  # started without the tree's options, so in this process's group
            self.addCleanup(process.wait)
            self.addCleanup(process.kill)
            with (
                self.assertRaisesRegex(JobRefused, "^it was not started as the leader of a process group of its own$"),
                GroupTree().hold(process),
            ):
                self.fail("a command outside a group of its own is never held")
            self.assertIsNotNone(process.poll(), "the refused command was killed")

        def test_a_refused_command_whose_kill_is_not_reported_in_time_is_still_refused(self) -> None:
            process = subprocess.Popen(SLEEPER)  # started without the tree's options, so in this process's group
            self.addCleanup(process.wait)
            self.addCleanup(process.kill)
            with (
                mock.patch.object(process, "kill"),
                mock.patch.object(job_tree, "KILL_WAIT_SECONDS", 0.2),
                self.assertRaisesRegex(JobRefused, "^it was not started as the leader of a process group of its own$"),
                GroupTree().hold(process),
            ):
                self.fail("a command outside a group of its own is never held")

        def test_a_group_it_cannot_signal_says_its_processes_may_still_run(self) -> None:
            with (
                mock.patch.object(os, "killpg", side_effect=PermissionError(1, "Operation not permitted")),
                mock.patch.object(job_tree, "group_members", return_value=[4243]),
                self.assertRaisesRegex(TreeNotEnded, r"^The group's processes may still run: killpg failed: "),
            ):
                job_tree.end_group(4242)
            for raised in (OSError(22, "Invalid argument"), PermissionError(1, "Operation not permitted")):
                with (
                    self.subTest(raised=raised),
                    mock.patch.object(os, "killpg", side_effect=raised),
                    mock.patch.object(job_tree, "group_members", return_value=[4242]),
                    self.assertRaisesRegex(TreeNotEnded, r"^The group's processes may still run: killpg failed: "),
                ):
                    job_tree.end_group(4242)

        def test_a_group_it_may_not_signal_whose_every_process_has_ended_has_ended(self) -> None:
            # macOS refuses to signal a group that holds only processes waiting to be reaped.
            with (
                mock.patch.object(os, "killpg", side_effect=PermissionError(1, "Operation not permitted")),
                mock.patch.object(job_tree, "group_members", return_value=[]) as members,
            ):
                job_tree.end_group(4242)
            members.assert_called_once_with(4242)

        def test_a_group_with_no_process_left_has_ended(self) -> None:
            with (
                mock.patch.object(os, "killpg", side_effect=ProcessLookupError(3, "No such process")),
                mock.patch.object(job_tree, "group_members") as members,
            ):
                job_tree.end_group(4242)
            members.assert_not_called()

        def test_processes_that_have_not_ended_in_time_are_reported(self) -> None:
            with (
                mock.patch.object(os, "killpg"),
                mock.patch.object(job_tree, "group_members", return_value=[4243]),
                mock.patch.object(job_tree, "KILL_WAIT_SECONDS", 0.2),
                self.assertRaisesRegex(
                    TreeNotEnded, r"^The group's processes may still run: process 4243 had not ended 0.2 seconds on$"
                ),
            ):
                job_tree.end_group(4242)

        def test_without_proc_or_ps_the_group_itself_is_asked(self) -> None:
            for raised, expected in (
                (None, [4242]),
                (ProcessLookupError(3, "No such process"), []),
                (PermissionError(1, "Operation not permitted"), [4242]),
            ):
                with (
                    self.subTest(raised=raised),
                    mock.patch.object(job_tree, "PROC", str(Path(self.ready.parent) / "not mounted")),
                    mock.patch.object(job_tree, "listed_members", return_value=None),
                    mock.patch.object(os, "killpg", side_effect=raised) as killpg,
                ):
                    self.assertEqual(expected, job_tree.group_members(4242))
                killpg.assert_called_once_with(4242, 0)

        def test_without_proc_ps_lists_the_group(self) -> None:
            with (
                mock.patch.object(job_tree, "PROC", str(Path(self.ready.parent) / "not mounted")),
                mock.patch.object(job_tree, "listed_members", return_value=[4243]) as listed,
                mock.patch.object(os, "killpg") as killpg,
            ):
                self.assertEqual([4243], job_tree.group_members(4242))
            listed.assert_called_once_with(4242)
            killpg.assert_not_called()

        def test_a_real_group_is_listed_by_ps_as_by_proc(self) -> None:
            process = subprocess.Popen(SLEEPER, start_new_session=True)
            self.addCleanup(process.wait)
            self.addCleanup(process.kill)
            self.assertEqual([process.pid], job_tree.listed_members(process.pid))
            self.assertEqual([process.pid], job_tree.group_members(process.pid))


@pytest.mark.parametrize(("platform", "kind"), [("win32", JobTree), ("linux", GroupTree), ("darwin", GroupTree)])
def test_windows_holds_a_command_in_a_job_and_every_other_platform_in_a_process_group(
    platform: str, kind: type
) -> None:
    with mock.patch.object(sys, "platform", platform):
        tree = job_tree.process_tree(hidden_window=True)
        assert kind is type(tree)
        assert tree.hidden_window
        # Every caller's tree bounds no memory and shares its caller's process group, as it did before either was
        # offered.
        if isinstance(tree, JobTree):
            assert (tree.memory_limit, tree.own_group) == (None, False)
