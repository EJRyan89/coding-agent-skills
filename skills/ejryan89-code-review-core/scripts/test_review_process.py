from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))


import file_presence
from process_identity import ProcessStatus, process_status
from review_process import same_process, start_detached
from test_review_guard import readers_opened

# Prints a line, then sleeps until it is terminated, so its liveness can be probed from outside.
SLEEPER = (
    "import sys, time; print('host started', flush=True); "
    "print('to stderr', file=sys.stderr, flush=True); time.sleep(120)"
)

# Prints, as one JSON line, which of its own descriptors refer to the file argv[1] names, compared by device and
# inode, and whether its input is the null device, then sleeps like SLEEPER. Reading /dev/fd from inside the host
# serves Linux and macOS alike, where /proc/<pid>/fd is Linux's alone.
DESCRIBER = (
    "import json, os, stat, sys, time; log = os.stat(sys.argv[1]); found = []\n"
    "for name in os.listdir('/dev/fd'):\n"
    "    try:\n"
    "        opened = os.fstat(int(name))\n"
    "    except OSError:\n"
    "        continue\n"
    "    if (opened.st_dev, opened.st_ino) == (log.st_dev, log.st_ino):\n"
    "        found.append(int(name))\n"
    "null, given = os.stat(os.devnull), os.fstat(0)\n"
    "quiet = stat.S_ISCHR(given.st_mode) and given.st_rdev == null.st_rdev\n"
    "print(json.dumps({'log': sorted(found), 'null_input': quiet}), flush=True)\n"
    "print('to stderr', file=sys.stderr, flush=True); time.sleep(120)\n"
)

# git's repository-selecting variables, written out here rather than read from ejryan89-skill-core.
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
# Prints, as one JSON line, the names of the GIT_ variables it sees in upper case, and exits.
GIT_VARIABLES_PROGRAM = (
    "import json, os; "
    "print(json.dumps(sorted(name.upper() for name in os.environ if name.upper().startswith('GIT_'))), flush=True)"
)


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    def terminate(pid: int) -> None:
        """End the host and every process it started."""
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)

    def kernel32() -> ctypes.WinDLL:
        library = ctypes.WinDLL("kernel32", use_last_error=True)
        library.CreateFileW.restype = wintypes.HANDLE
        library.CreateFileW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        library.OpenProcess.restype = wintypes.HANDLE
        library.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        return library

    def opens_exclusively(path: Path) -> bool:
        """Whether the file opens for writing with no sharing, which Windows refuses while any handle to it is open."""
        generic_write, open_existing, normal, sharing_violation = 0x40000000, 3, 0x80, 32
        library = kernel32()
        handle = library.CreateFileW(str(path), generic_write, 0, None, open_existing, normal, None)
        if handle == wintypes.HANDLE(-1).value:
            error = ctypes.get_last_error()
            if error == sharing_violation:
                return False
            raise ctypes.WinError(error)
        library.CloseHandle(handle)
        return True

    def terminate_and_wait(pid: int) -> bool:
        """End this one process, not its tree, and report whether its process object was signaled within 20 seconds.

        Windows closes every handle a process holds before it signals the process object, but sets the exit code that
        process_status reads before either, so only this wait proves the process's own handles are gone.
        """
        terminate_access, synchronize, wait_object_0 = 0x0001, 0x00100000, 0
        library = kernel32()
        handle = library.OpenProcess(terminate_access | synchronize, False, pid)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not library.TerminateProcess(handle, 1):
                raise ctypes.WinError(ctypes.get_last_error())
            signaled: bool = library.WaitForSingleObject(handle, 20_000) == wait_object_0
            return signaled
        finally:
            library.CloseHandle(handle)


else:
    from job_tree import end_group

    def terminate(pid: int) -> None:
        """End the host and every process it started: the host leads a session of its own, so its process group's ID
        is its PID. end_group returns at once for a group already gone, or one holding only processes waiting to be
        reaped, which macOS refuses to signal."""
        end_group(pid)

    def descriptors_to(path: Path) -> set[int]:
        """This process's open file descriptors that refer to `path`, read from /dev/fd, which Linux and macOS both
        list, and compared by device and inode."""
        target = path.stat()
        found: set[int] = set()
        for entry in Path("/dev/fd").iterdir():
            with contextlib.suppress(OSError):
                opened = os.fstat(int(entry.name))
                if (opened.st_dev, opened.st_ino) == (target.st_dev, target.st_ino):
                    found.add(int(entry.name))
        return found


def wait_until(condition: Callable[[], bool], seconds: float = 20.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.1)
    return condition()


class SameProcessTests(unittest.TestCase):
    """The rule the review lock's staleness check (review_io.ResourceLock) and the Copilot CLI host's claim
    (review_hosts.host_state) both keep: a live PID is the recorded process only when its start time matches."""

    def test_identity_follows_pid_and_start_time(self) -> None:
        self.assertIs(False, same_process(ProcessStatus(False, None), 100))
        self.assertIs(True, same_process(ProcessStatus(True, 100), 100))
        self.assertIs(False, same_process(ProcessStatus(True, 200), 100), "a reused PID is another process")
        self.assertIsNone(same_process(ProcessStatus(True, None), 100), "an unreadable start time proves nothing")
        self.assertIsNone(same_process(ProcessStatus(True, 100), None), "nothing was recorded to compare")


class StartDetachedTests(unittest.TestCase):
    @unittest.skipIf(sys.platform == "win32", "Windows has no FIFO a folder can hold")
    def test_a_fifo_in_the_log_s_place_is_refused_before_anything_opens_it_or_starts(self) -> None:
        # An open to append waits for a reader as a read waits for a writer; the kind is judged before either platform's
        # open, and no process starts.
        for platform in ("posix", "win32"):
            with (
                self.subTest(platform=platform),
                tempfile.TemporaryDirectory() as temporary,
                mock.patch("review_process.sys", platform=platform),
                mock.patch("review_process.subprocess.Popen") as popen,
            ):
                log = Path(temporary) / "host.log"
                os.mkfifo(log)  # type: ignore[attr-defined, unused-ignore]  # POSIX only: Windows has no os.mkfifo
                with readers_opened(log), self.assertRaises(file_presence.NotAFile):
                    start_detached([sys.executable, "-c", "pass"], Path(temporary), log)
                self.assertEqual([], popen.call_args_list)

    def test_on_windows_the_host_starts_hidden_in_its_own_group_and_leaves_the_job_when_allowed(self) -> None:
        # CREATE_NO_WINDOW, CREATE_NEW_PROCESS_GROUP, and CREATE_BREAKAWAY_FROM_JOB, as Windows defines them, pinned
        # here against the values job_tree and review_process hold.
        hidden_in_own_group = 0x08000000 | 0x00000200
        breakaway = 0x01000000
        started = mock.Mock(pid=4242)
        with (
            tempfile.TemporaryDirectory() as temporary,
            mock.patch("review_process.sys", platform="win32"),
            mock.patch("review_process.subprocess.Popen", side_effect=[PermissionError(), started]) as popen,
        ):
            pid = start_detached([sys.executable, "-c", "pass"], Path(temporary), Path(temporary) / "host.log")
        self.assertEqual(4242, pid)
        self.assertEqual(
            [hidden_in_own_group | breakaway, hidden_in_own_group],
            [call.kwargs["creationflags"] for call in popen.call_args_list],
            "a job that refuses breakaway keeps the host in it, still hidden and in its own group",
        )

    def test_a_detached_host_outlives_its_start_and_logs_its_output(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "run with spaces"
            root.mkdir()
            log = root / "host.log"
            pid = start_detached([sys.executable, "-c", SLEEPER], root, log)
            self.addCleanup(terminate, pid)
            status = process_status(pid)
            self.assertTrue(status.alive)
            if not isinstance(status.start_time, int):
                self.fail("a live process reports its start time")
            self.assertTrue(wait_until(lambda: "to stderr" in log.read_text(encoding="utf-8", errors="replace")))
            text = log.read_text(encoding="utf-8", errors="replace")
            self.assertIn("host started", text)
            self.assertTrue(same_process(process_status(pid), status.start_time))
            self.assertFalse(same_process(process_status(pid), status.start_time + 1), "PID reuse reads as gone")
            if sys.platform != "win32":
                self.assertEqual(pid, os.getsid(pid), "the host leads a session of its own, with no terminal")
            terminate(pid)
            self.assertTrue(wait_until(lambda: not process_status(pid).alive))
            if sys.platform == "win32":
                # process_status reads the exit code, which Windows sets moments before it closes the host's
                # handles, so the log is released shortly after, not at once; the directory's removal needs it.
                self.assertTrue(wait_until(lambda: opens_exclusively(log)), "the log is released within 20 seconds")

    def test_a_detached_host_sees_no_repository_selecting_variable_the_shell_exported(self) -> None:
        exported = dict.fromkeys(REPOSITORY_SELECTING, "C:/elsewhere/.git")
        exported.update({"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "fixture.scope", "GIT_CONFIG_VALUE_0": "on"})
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "run with spaces"
            root.mkdir()
            log = root / "host.log"
            with mock.patch.dict(os.environ, exported):
                pid = start_detached([sys.executable, "-c", GIT_VARIABLES_PROGRAM], root, log)
            self.addCleanup(terminate, pid)
            self.assertTrue(wait_until(lambda: log.read_text(encoding="utf-8", errors="replace").endswith("\n")))
            seen = set(json.loads(log.read_text(encoding="utf-8")))
            self.assertEqual(set(), set(REPOSITORY_SELECTING) & seen)
            self.assertLessEqual({"GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0"}, seen)
            self.assertTrue(wait_until(lambda: not process_status(pid).alive))
            if sys.platform == "win32":
                self.assertTrue(wait_until(lambda: opens_exclusively(log)), "the log is released within 20 seconds")

    if sys.platform == "win32":

        def test_once_the_host_has_exited_nothing_else_holds_its_log(self) -> None:
            # A handle to the log inherited by another process, or left open in this one, would outlive the host.
            with tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary) / "run with spaces"
                root.mkdir()
                log = root / "host.log"
                pid = start_detached([sys.executable, "-c", SLEEPER], root, log)
                self.addCleanup(terminate, pid)
                self.assertTrue(wait_until(lambda: "to stderr" in log.read_text(encoding="utf-8", errors="replace")))
                self.assertFalse(opens_exclusively(log), "the running host holds its log")
                self.assertTrue(terminate_and_wait(pid), "the host exits")
                self.assertFalse(process_status(pid).alive)
                self.assertTrue(opens_exclusively(log), "nothing holds the log once the host has exited")

    else:

        def test_the_host_holds_its_log_as_its_output_alone_and_nothing_else_holds_it(self) -> None:
            # A descriptor of the log inherited as anything but the host's output, or left open in this process,
            # would hold the log past the host.
            with tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary) / "run with spaces"
                root.mkdir()
                log = root / "host.log"
                log.touch()
                pid = start_detached([sys.executable, "-c", DESCRIBER, str(log)], root, log)
                self.addCleanup(terminate, pid)
                self.assertTrue(wait_until(lambda: "to stderr" in log.read_text(encoding="utf-8", errors="replace")))
                seen = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
                self.assertEqual([1, 2], seen["log"], "the host's output and errors, and nothing else")
                self.assertEqual(set(), descriptors_to(log), "this process keeps no descriptor of the log")
                self.assertIs(True, seen["null_input"], "no input")
