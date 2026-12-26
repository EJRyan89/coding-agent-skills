"""Regression tests for the one probe of whether a process runs and when it started."""

from __future__ import annotations

import calendar
import errno
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bounded_process
import ctypes_bindings
import job_tree
import process_identity
from process_identity import ProcessStatus, proc_status, process_status, ps_status, read_pid, stat_fields
from test_ctypes_bindings import KERNEL32, fake_platform, fake_windows
from typed_fields import FieldError, FieldReader

# Seconds a started child gets to come up, and an ended one to be reported as ended, on a loaded machine.
SETTLE_SECONDS = 20.0
SLEEPER = [sys.executable, "-c", "import time; time.sleep(120)"]


def stat_line(pid: int, command: str, state: str, start_time: int) -> bytes:
    """A /proc/<pid>/stat line as Linux writes it, with every field this probe does not read as zero."""
    before_start = " ".join(["0"] * 18)  # the parent's ID through the item before the start time, fields 4 to 21
    return f"{pid} ({command}) {state} {before_start} {start_time} 0 0\n".encode()


class ProcessStatusTests(unittest.TestCase):
    """The probe on the platform the suite runs on, against real processes."""

    def test_this_process_is_alive_with_a_stable_start_time(self) -> None:
        status = process_status(os.getpid())
        self.assertTrue(status.alive)
        self.assertIsInstance(status.start_time, int)
        self.assertEqual(status, process_status(os.getpid()), "the start time is stable")

    def test_a_running_child_is_alive_and_started_after_this_process(self) -> None:
        child = subprocess.Popen(SLEEPER)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        status = process_status(child.pid)
        own = process_status(os.getpid())
        if status.start_time is None or own.start_time is None:
            self.fail("a running process reports its start time")
        self.assertTrue(status.alive)
        self.assertGreaterEqual(status.start_time, own.start_time)

    def test_an_exited_child_is_not_alive(self) -> None:
        child = subprocess.Popen([sys.executable, "-c", "pass"])
        child.wait(timeout=SETTLE_SECONDS)
        self.assertEqual(ProcessStatus(False, None), process_status(child.pid))

    def test_no_process_has_a_pid_of_zero_or_below(self) -> None:
        for pid in (0, -1):
            with self.subTest(pid=pid):
                self.assertFalse(process_status(pid).alive)

    def test_a_pid_past_the_platforms_range_names_no_process_though_its_low_bits_name_this_one(self) -> None:
        # Truncated to the 32 bits OpenProcess takes, 2**32 + this PID would name this process.
        for pid in (2**32 + os.getpid(), process_identity.PID_MAXIMUM + 1):
            with self.subTest(pid=pid):
                self.assertEqual(ProcessStatus(False, None), process_status(pid))

    if sys.platform != "win32":

        def test_a_child_that_has_ended_but_is_not_yet_reaped_is_not_alive(self) -> None:
            child = subprocess.Popen([sys.executable, "-c", "pass"])
            self.addCleanup(child.wait)
            deadline = time.monotonic() + SETTLE_SECONDS
            while not zombie(child.pid):
                if time.monotonic() >= deadline:
                    self.fail("the child never became a zombie")
                time.sleep(0.05)
            self.assertEqual(ProcessStatus(False, None), process_status(child.pid))

    if sys.platform == "darwin":

        def test_this_process_s_start_is_the_one_ps_prints_in_utc(self) -> None:
            # Read independently of the probe: ps's start in a zone five hours behind UTC with no summer time, moved
            # forward those five hours, is the same second the probe reads, whatever the runner's own zone or speed.
            printed = subprocess.run(
                ["/bin/ps", "-o", "lstart=", "-p", str(os.getpid())],
                capture_output=True,
                encoding="ascii",
                env={"LC_ALL": "C", "TZ": "EST5", "PATH": "/usr/bin:/bin"},
                check=True,
            ).stdout
            behind = calendar.timegm(time.strptime(" ".join(printed.split()), "%a %b %d %H:%M:%S %Y"))
            self.assertEqual(behind + 5 * 3600, process_status(os.getpid()).start_time)


def zombie(pid: int) -> bool:
    """Whether the process has ended and waits to be reaped, read as this platform reports it."""
    if sys.platform == "darwin":
        state = subprocess.run(["/bin/ps", "-o", "stat=", "-p", str(pid)], capture_output=True, encoding="ascii").stdout
        return state.strip().startswith("Z")
    return b") Z " in Path(f"/proc/{pid}/stat").read_bytes()


class PidRangeTests(unittest.TestCase):
    def test_each_platforms_pid_range_is_the_one_its_kernel_allots(self) -> None:
        # Pinned contract values: a Windows PID is a DWORD, Linux's PID_MAX_LIMIT on a 64-bit kernel is 2**22, and
        # macOS's PID_MAX is 99999.
        self.assertEqual(4294967295, process_identity.WINDOWS_PID_MAXIMUM)
        self.assertEqual(4194303, process_identity.LINUX_PID_MAXIMUM)
        self.assertEqual(99999, process_identity.MACOS_PID_MAXIMUM)
        expected = {"win32": 4294967295, "darwin": 99999}.get(sys.platform, 4194303)
        self.assertEqual(expected, process_identity.PID_MAXIMUM)

    def test_a_pid_is_read_within_the_platforms_range_and_anything_else_is_refused_by_its_path(self) -> None:
        self.assertEqual(1, read_pid(1, "info.pid"))
        self.assertEqual(process_identity.PID_MAXIMUM, read_pid(process_identity.PID_MAXIMUM, "info.pid"))
        for value in (0, -1, process_identity.PID_MAXIMUM + 1, 2**32 + os.getpid(), True, 1.0, "1", None):
            with self.subTest(value=value), self.assertRaises(FieldError) as raised:
                read_pid(value, "info.pid")
            self.assertEqual("info.pid", raised.exception.path)

    def test_a_pid_is_refused_with_the_readers_own_error(self) -> None:
        class Refused(FieldError):
            pass

        with self.assertRaises(Refused):
            read_pid(2**32, "owner.pid", FieldReader(Refused))


class ProcStatusTests(unittest.TestCase):
    """How /proc is read, from stat files written as Linux writes them, on every platform."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="process-identity-test.")
        self.addCleanup(temporary.cleanup)
        self.proc = Path(temporary.name)
        patcher = mock.patch.object(process_identity, "PROC", self.proc)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write_stat(self, pid: int, content: bytes) -> None:
        (self.proc / str(pid)).mkdir()
        (self.proc / str(pid) / "stat").write_bytes(content)

    def test_the_start_time_is_the_twenty_second_field(self) -> None:
        self.write_stat(4242, stat_line(4242, "python3", "S", 987654))
        self.assertEqual(ProcessStatus(True, 987654), proc_status(4242))

    def test_a_command_name_with_spaces_and_parentheses_is_passed_over(self) -> None:
        self.write_stat(4242, stat_line(4242, "deploy (x) S 1 2", "R", 31337))
        self.assertEqual(ProcessStatus(True, 31337), proc_status(4242))

    def test_a_zombie_or_a_dead_process_has_ended(self) -> None:
        for pid, state in ((4243, "Z"), (4244, "X"), (4245, "x")):
            with self.subTest(state=state):
                self.write_stat(pid, stat_line(pid, "python3", state, 5))
                self.assertEqual(ProcessStatus(False, None), proc_status(pid))

    def test_a_stat_file_it_cannot_read_reports_the_process_alive_with_no_start_time(self) -> None:
        # A directory where the stat file should be fails to read as an unreadable file does.
        (self.proc / "4246" / "stat").mkdir(parents=True)
        self.assertEqual(ProcessStatus(True, None), proc_status(4246))

    def test_a_stat_file_it_cannot_parse_reports_the_process_alive_with_no_start_time(self) -> None:
        for pid, content in (
            (4247, b""),
            (4248, b"4248 no parentheses S 0 0\n"),
            (4249, b"4249 (python3) S 1 2 3\n"),
            (4250, stat_line(4250, "python3", "S", 0).replace(b" 0 0 0\n", b" soon 0 0\n")),
        ):
            with self.subTest(content=content):
                self.write_stat(pid, content)
                self.assertEqual(ProcessStatus(True, None), proc_status(pid))

    def test_a_pid_proc_does_not_list_is_asked_of_the_kernel(self) -> None:
        for raised, expected in (
            (ProcessLookupError(3, "No such process"), ProcessStatus(False, None)),
            (PermissionError(1, "Operation not permitted"), ProcessStatus(True, None)),
            (None, ProcessStatus(True, None)),
        ):
            with (
                self.subTest(raised=raised),
                mock.patch.object(os, "kill", side_effect=raised) as kill,
            ):
                self.assertEqual(expected, proc_status(4251))
            kill.assert_called_once_with(4251, 0)

    if sys.platform != "win32":
        # Windows' os.kill ends the process whatever the signal, so the kernel is asked only where a signal of none
        # asks without sending anything.

        def test_without_proc_a_running_process_is_never_reported_gone(self) -> None:
            with mock.patch.object(process_identity, "PROC", self.proc / "not mounted"):
                self.assertEqual(ProcessStatus(True, None), proc_status(os.getpid()))

    def test_no_signal_is_sent_for_a_pid_of_zero_or_below_or_past_linuxs_range(self) -> None:
        for pid in (0, process_identity.LINUX_PID_MAXIMUM + 1, 2**31):
            with self.subTest(pid=pid), mock.patch.object(os, "kill") as kill:
                self.assertEqual(ProcessStatus(False, None), proc_status(pid))
            kill.assert_not_called()


class PsStatusTests(unittest.TestCase):
    """How macOS's ps is asked and read, with ps replaced by the lines it prints, on every platform."""

    def answer(self, stdout: bytes = b"", returncode: int = 0, raised: BaseException | None = None) -> mock.MagicMock:
        patcher = mock.patch.object(
            process_identity,
            "run_bounded",
            side_effect=raised,
            return_value=bounded_process.Finished(returncode, stdout, b""),
        )
        run = patcher.start()
        self.addCleanup(patcher.stop)
        return run

    def test_ps_is_asked_by_its_path_in_the_c_locale_and_utc_for_the_state_and_start(self) -> None:
        run = self.answer(b"Ss   Tue Nov 10 20:00:01 2026\n")
        self.assertEqual(ProcessStatus(True, 1794340801), ps_status(4242))
        run.assert_called_once_with(
            ["/bin/ps", "-o", "stat=", "-o", "lstart=", "-p", "4242"],
            10.0,
            env={"LC_ALL": "C", "TZ": "UTC0", "PATH": "/usr/bin:/bin"},
            output_limit=4096,
        )

    def test_a_day_ps_pads_with_a_space_is_read(self) -> None:
        self.answer(b"R+   Sun Mar  1 00:00:00 2026\n")
        self.assertEqual(ProcessStatus(True, 1772323200), ps_status(4242))

    def test_a_process_that_has_ended_but_is_not_yet_reaped_is_gone(self) -> None:
        for state in (b"Z", b"Z+", b"Zs"):
            with self.subTest(state=state):
                self.answer(state + b"   Tue Nov 10 20:00:01 2026\n")
                self.assertEqual(ProcessStatus(False, None), ps_status(4242))

    def test_a_start_it_cannot_read_reports_the_process_running_with_no_start_time(self) -> None:
        for line in (
            b"S",
            b"S   Tue Nov 10 20:00:01",
            b"S   Tue Bru 10 20:00:01 2026",
            b"S   Tue Nov 31 20:00:01 2026",
            b"S   Tue Nov 10 20:00 2026",
            b"S   Tue Nov 10 25:00:01 2026",
            b"S   Tue Nov \xd9\xa1\xd9\xa0 20:00:01 2026",
            b"S   mar. 10 nov. 20:00:01 2026",
        ):
            with self.subTest(line=line):
                self.answer(line)
                self.assertEqual(ProcessStatus(True, None), ps_status(4242))

    def test_a_ps_that_cannot_run_or_does_not_finish_reports_the_process_running_with_no_start_time(self) -> None:
        for raised in (
            FileNotFoundError(2, "No such file"),
            OSError(13, "denied"),
            subprocess.TimeoutExpired("ps", 10),
        ):
            with self.subTest(raised=raised), mock.patch.object(os, "kill") as kill:
                self.answer(raised=raised)
                self.assertEqual(ProcessStatus(True, None), ps_status(4242))
            kill.assert_not_called()

    def test_a_pid_ps_does_not_list_is_gone_only_on_the_kernel_s_word(self) -> None:
        for raised, expected in (
            (ProcessLookupError(3, "No such process"), ProcessStatus(False, None)),
            (PermissionError(1, "Operation not permitted"), ProcessStatus(True, None)),
            (None, ProcessStatus(True, None)),
        ):
            with self.subTest(raised=raised), mock.patch.object(os, "kill", side_effect=raised) as kill:
                self.answer(b"", returncode=1)
                self.assertEqual(expected, ps_status(4251))
            kill.assert_called_once_with(4251, 0)

    def test_ps_is_never_asked_for_a_pid_of_zero_or_below_or_past_macos_s_range(self) -> None:
        run = self.answer(b"S   Tue Nov 10 20:00:01 2026")
        for pid in (0, -1, 100_000, 2**31):
            with self.subTest(pid=pid):
                self.assertEqual(ProcessStatus(False, None), ps_status(pid))
        run.assert_not_called()

    def test_macos_is_asked_through_ps(self) -> None:
        with (
            mock.patch.object(sys, "platform", "darwin"),
            mock.patch.object(process_identity, "PID_MAXIMUM", 99999),
            mock.patch.object(process_identity, "ps_status", return_value=ProcessStatus(True, 7)) as asked,
            mock.patch.object(process_identity, "proc_status") as proc,
        ):
            self.assertEqual(ProcessStatus(True, 7), process_status(4242))
        asked.assert_called_once_with(4242)
        proc.assert_not_called()


class OpenFailureTests(unittest.TestCase):
    """A process Windows will not open a handle to is reported gone only when its PID names no process."""

    # Windows' error codes, from winerror.h.
    NAMES_NO_PROCESS = 87  # ERROR_INVALID_PARAMETER
    UNREADABLE = (
        5,  # ERROR_ACCESS_DENIED
        8,  # ERROR_NOT_ENOUGH_MEMORY
        1450,  # ERROR_NO_SYSTEM_RESOURCES
        1816,  # ERROR_NOT_ENOUGH_QUOTA
        0,  # no error set
    )

    def test_only_an_invalid_parameter_reports_the_process_gone(self) -> None:
        self.assertEqual(ProcessStatus(False, None), process_identity.open_failure_status(self.NAMES_NO_PROCESS))
        for error in self.UNREADABLE:
            with self.subTest(error=error):
                self.assertEqual(ProcessStatus(True, None), process_identity.open_failure_status(error))

    def test_a_failed_open_process_is_judged_by_its_error(self) -> None:
        # On every platform: kernel32 is scripted, and the error OpenProcess leaves is read as Windows would give it.
        fake_platform(self, "win32")
        for error, expected in (
            (self.NAMES_NO_PROCESS, ProcessStatus(False, None)),
            *((error, ProcessStatus(True, None)) for error in self.UNREADABLE),
        ):
            kernel32 = mock.MagicMock()
            kernel32.OpenProcess.return_value = None
            with (
                self.subTest(error=error),
                mock.patch.object(process_identity, "_kernel32", return_value=kernel32),
                mock.patch("ctypes.get_last_error", return_value=error, create=True),
            ):
                self.assertEqual(expected, process_status(4252))
            kernel32.OpenProcess.assert_called_once_with(0x1000, False, 4252)
            kernel32.GetExitCodeProcess.assert_not_called()
            kernel32.CloseHandle.assert_not_called()


class ExitCodeTests(unittest.TestCase):
    """A process Windows opens is judged by its exit code, on every platform, through a scripted kernel32."""

    HANDLE = 7
    # The creation time GetProcessTimes gives below, high half 1 and low half 5, as one FILETIME count.
    CREATED = 4294967301

    @override
    def setUp(self) -> None:
        fake_platform(self, "win32")

    def scripted(self, exit_code: int | None) -> mock.MagicMock:
        """kernel32 answering GetExitCodeProcess with `exit_code`, or, when None, failing it with the code unwritten."""
        kernel32 = mock.MagicMock()
        kernel32.OpenProcess.return_value = self.HANDLE

        def get_exit_code_process(handle: int, code: Any) -> int:
            if exit_code is None:
                return 0
            code._obj.value = exit_code
            return 1

        def get_process_times(handle: int, creation: Any, *_: Any) -> int:
            creation._obj.dwHighDateTime, creation._obj.dwLowDateTime = 1, 5
            return 1

        kernel32.GetExitCodeProcess.side_effect = get_exit_code_process
        kernel32.GetProcessTimes.side_effect = get_process_times
        return kernel32

    def status(self, kernel32: mock.MagicMock) -> ProcessStatus:
        with mock.patch.object(process_identity, "_kernel32", return_value=kernel32):
            status = process_status(4262)
        kernel32.OpenProcess.assert_called_once_with(0x1000, False, 4262)
        kernel32.CloseHandle.assert_called_once_with(self.HANDLE)
        return status

    def test_259_is_still_active_and_reads_the_creation_time(self) -> None:
        kernel32 = self.scripted(259)
        self.assertEqual(ProcessStatus(True, self.CREATED), self.status(kernel32))
        kernel32.GetProcessTimes.assert_called_once()

    def test_any_other_exit_code_is_a_process_that_exited(self) -> None:
        for code in (0, 1, 258, 260, 0xFFFFFFFF):
            with self.subTest(code=code):
                kernel32 = self.scripted(code)
                self.assertEqual(ProcessStatus(False, None), self.status(kernel32))
                kernel32.GetProcessTimes.assert_not_called()

    def test_a_failed_get_exit_code_process_is_alive_and_unread(self) -> None:
        # The code is left 0, which read as an exit code would report the process gone.
        kernel32 = self.scripted(None)
        self.assertEqual(ProcessStatus(True, None), self.status(kernel32))
        kernel32.GetProcessTimes.assert_not_called()


class Kernel32Tests(unittest.TestCase):
    """Every kernel32 function the probe calls is declared, so a pointer-sized handle passes whole."""

    if sys.platform == "win32":

        def test_every_function_the_probe_calls_is_declared(self) -> None:
            import ctypes

            handle = ctypes.c_void_p
            dword = ctypes.c_ulong
            boolean = ctypes.c_long
            filetime = ctypes.POINTER(ctypes_bindings.FileTime)
            kernel32 = ctypes_bindings.kernel32()
            for name, argtypes, restype in (
                ("OpenProcess", [dword, boolean, dword], handle),
                ("GetExitCodeProcess", [handle, ctypes.POINTER(dword)], boolean),
                ("GetProcessTimes", [handle, filetime, filetime, filetime, filetime], boolean),
                ("CloseHandle", [handle], boolean),
            ):
                with self.subTest(function=name):
                    self.assertEqual(argtypes, getattr(kernel32, name).argtypes)
                    self.assertIs(restype, getattr(kernel32, name).restype)

        def test_a_handle_above_the_range_of_a_c_int_passes_as_a_handle(self) -> None:
            import ctypes
            from ctypes import wintypes

            exit_code = wintypes.DWORD()
            # No such handle exists, so the call fails as Windows fails it rather than in ctypes' conversion.
            self.assertFalse(ctypes_bindings.kernel32().GetExitCodeProcess(2**40, ctypes.byref(exit_code)))

        def test_kernel32_is_loaded_once_for_every_probe(self) -> None:
            import ctypes

            fake_platform(self, "win32")
            with mock.patch("ctypes.WinDLL", wraps=ctypes.WinDLL) as load:
                process_status(os.getpid())
                process_status(os.getpid())
            load.assert_called_once_with("kernel32", use_last_error=True)


# The machine codes IsWow64Process2 answers with, as Windows' IMAGE_FILE_MACHINE_* constants define them.
AMD64 = 0x8664
ARM64 = 0xAA64
I386 = 0x014C
# The pseudo-handle GetCurrentProcess returns for the calling process.
CURRENT_PROCESS = 2**64 - 1


def stored(argument: Any) -> Any:
    """The ctypes value a ctypes.byref argument points at, which a scripted call writes its answer into."""
    return argument._obj


class WindowsMachineScript:
    """kernel32 as native_machine_code calls it: GetCurrentProcess, then IsWow64Process2, which writes the process's
    and the native machine's codes, or fails. Each call is kept in order."""

    def __init__(self, process: int, native: int, *, succeeds: bool = True) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.IsWow64Process2 = self._is_wow64_process2
        self.GetCurrentProcess = self._get_current_process
        self.process, self.native, self.succeeds = process, native, succeeds

    def _get_current_process(self) -> int:
        self.calls.append(("GetCurrentProcess",))
        return CURRENT_PROCESS

    def _is_wow64_process2(self, handle: int, process: Any, native: Any) -> int:
        self.calls.append(("IsWow64Process2", handle))
        if not self.succeeds:
            return 0
        stored(process).value = self.process
        stored(native).value = self.native
        return 1


class SysctlScript:
    """libc as the macOS probes call it: sysctlbyname answers each name from `answers`, as an int or as text, and
    fails with ENOENT for a name it lacks, or with `error` for every name when it is given. Asked for the value, it
    reads the room the size it is given names, and fails with ENOMEM when the answer needs more, as the kernel does.
    Each name asked is kept."""

    def __init__(self, answers: dict[bytes, int | bytes], error: int | None = None) -> None:
        self.answers, self.error = answers, error
        self.asked: list[bytes] = []
        self.sysctlbyname = self._sysctlbyname

    def _sysctlbyname(self, name: bytes, value: Any, size: Any, new: Any, new_size: int) -> int:
        import ctypes

        self.asked.append(name)
        self.assert_read_only(new, new_size)
        failed = self.error if self.error is not None else (None if name in self.answers else errno.ENOENT)
        if failed is not None:
            ctypes.set_errno(failed)
            return -1
        answer = self.answers[name]
        needed = ctypes.sizeof(ctypes.c_int) if isinstance(answer, int) else len(answer) + 1
        if value is None:
            stored(size).value = needed
            return 0
        if stored(size).value < needed:
            ctypes.set_errno(errno.ENOMEM)
            return -1
        if isinstance(answer, int):
            stored(value).value = answer
        else:
            value.value = answer
        return 0

    @staticmethod
    def assert_read_only(new: Any, new_size: int) -> None:
        if new is not None or new_size != 0:
            raise AssertionError("a probe only reads: it gives sysctlbyname no new value")


def declared_library(*present: str) -> SimpleNamespace:
    """A loaded library holding the named functions, each of whose declarations an accessor assigns; any other name
    is absent, as an export the library lacks is."""
    return SimpleNamespace(**{name: SimpleNamespace(argtypes=None, restype=None) for name in present})


class MachineProbeTests(unittest.TestCase):
    """The machine probes: Windows' native machine and macOS's Rosetta and version, from scripted libraries on every
    platform, and from the real ones on their own."""

    def test_the_native_machine_is_the_one_is_wow64_process2_names_for_this_process(self) -> None:
        for process, native in ((0, AMD64), (I386, AMD64), (0, ARM64), (I386, ARM64)):
            kernel = WindowsMachineScript(process, native)
            with self.subTest(process=hex(process), native=hex(native)):
                with mock.patch.object(process_identity, "_machine_kernel32", return_value=kernel):
                    self.assertEqual(native, process_identity.native_machine_code())
                self.assertEqual([("GetCurrentProcess",), ("IsWow64Process2", CURRENT_PROCESS)], kernel.calls)

    def test_no_native_machine_without_is_wow64_process2_or_when_it_fails(self) -> None:
        with mock.patch.object(process_identity, "_machine_kernel32", return_value=None):
            self.assertIsNone(process_identity.native_machine_code())
        kernel = WindowsMachineScript(0, AMD64, succeeds=False)
        with mock.patch.object(process_identity, "_machine_kernel32", return_value=kernel):
            self.assertIsNone(process_identity.native_machine_code())

    def test_the_machine_accessor_is_the_process_probe_s_kernel32_with_is_wow64_process2_declared(self) -> None:
        import ctypes

        library = declared_library(*KERNEL32)
        fake_windows(self, library)
        machine = process_identity._machine_kernel32()
        self.assertIs(ctypes_bindings.kernel32(), machine)
        assert machine is not None
        self.assertIs(library.IsWow64Process2, machine.IsWow64Process2)
        self.assertIs(library.GetCurrentProcess, machine.GetCurrentProcess)
        pointer = ctypes.POINTER(ctypes.c_uint16)
        self.assertEqual([ctypes.c_void_p, pointer, pointer], library.IsWow64Process2.argtypes)
        self.assertIs(ctypes.c_long, library.IsWow64Process2.restype)
        self.assertEqual([], library.GetCurrentProcess.argtypes)
        self.assertIs(ctypes.c_void_p, library.GetCurrentProcess.restype)

    def test_a_windows_without_is_wow64_process2_gives_no_machine_and_leaves_the_process_probe_whole(self) -> None:
        fake_windows(self, declared_library(*(name for name in KERNEL32 if name != "IsWow64Process2")))
        self.assertIsNone(process_identity._machine_kernel32())
        self.assertIsNone(process_identity.native_machine_code())
        self.assertIsNotNone(ctypes_bindings.kernel32().OpenProcess)

    def test_the_c_library_is_the_process_s_own_with_errno_kept_and_sysctlbyname_declared(self) -> None:
        import ctypes

        library = declared_library("sysctlbyname")
        fake_platform(self, "darwin")
        with mock.patch("ctypes.CDLL", return_value=library) as load:
            self.assertIs(library.sysctlbyname, ctypes_bindings.libc().sysctlbyname)
        load.assert_called_once_with(None, use_errno=True)
        self.assertEqual(
            [ctypes.c_char_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t), ctypes.c_void_p, ctypes.c_size_t],
            library.sysctlbyname.argtypes,
        )
        self.assertIs(ctypes.c_int, library.sysctlbyname.restype)

    def test_each_accessor_refuses_another_platform(self) -> None:
        for accessor, other in ((process_identity._machine_kernel32, "darwin"), (ctypes_bindings.libc, "win32")):
            with self.subTest(accessor=accessor.__name__):
                fake_platform(self, other)
                with self.assertRaises(OSError):
                    accessor()

    def test_rosetta_is_read_from_proc_translated_and_a_mac_without_it_runs_natively(self) -> None:
        # Run as macOS on every leg: the C library is injected, and its errno is read only on macOS.
        fake_platform(self, "darwin")
        name = b"sysctl.proc_translated"
        for libc, expected in (
            (SysctlScript({name: 1}), True),
            (SysctlScript({name: 0}), False),
            # An Intel Mac has no Rosetta, so no such name: its processes run natively.
            (SysctlScript({}), False),
            (SysctlScript({name: 2}), None),
            (SysctlScript({name: 1}, error=errno.EPERM), None),
        ):
            with self.subTest(answers=libc.answers, error=libc.error):
                with mock.patch.object(process_identity, "_libc", return_value=libc):
                    self.assertIs(expected, process_identity.translated())
                self.assertEqual([name], libc.asked)

    def test_the_macos_version_is_kern_osproductversion_read_at_the_size_it_gives(self) -> None:
        name = b"kern.osproductversion"
        libc = SysctlScript({name: b"15.2"})
        with mock.patch.object(process_identity, "_libc", return_value=libc):
            self.assertEqual("15.2", process_identity.os_product_version())
        self.assertEqual([name, name], libc.asked)
        for libc in (
            SysctlScript({}),
            SysctlScript({name: b"15.2"}, error=errno.EPERM),
            SysctlScript({name: b""}),
            SysctlScript({name: b"9" * process_identity.SYSCTL_TEXT_LIMIT}),
        ):
            with (
                self.subTest(answers=libc.answers, error=libc.error),
                mock.patch.object(process_identity, "_libc", return_value=libc),
            ):
                self.assertIsNone(process_identity.os_product_version())

    def test_a_version_the_second_read_cannot_give_is_none(self) -> None:
        libc = SysctlScript({b"kern.osproductversion": b"15.2"})
        first = libc.sysctlbyname

        def size_then_fail(name: bytes, value: Any, size: Any, new: Any, new_size: int) -> int:
            if value is None:
                return first(name, value, size, new, new_size)
            libc.asked.append(name)
            return -1

        libc.sysctlbyname = size_then_fail
        with mock.patch.object(process_identity, "_libc", return_value=libc):
            self.assertIsNone(process_identity.os_product_version())

    def test_an_answer_of_the_limit_s_size_is_read_whole_and_an_undecodable_byte_is_replaced(self) -> None:
        name = b"kern.osproductversion"
        longest = "9" * (process_identity.SYSCTL_TEXT_LIMIT - 1)
        # With its terminating NUL, the longest answer read takes the limit's bytes exactly.
        self.assertEqual(process_identity.SYSCTL_TEXT_LIMIT, len(longest) + 1)
        for answer, version in ((longest.encode("ascii"), longest), (b"15.2\xff", "15.2�")):
            libc = SysctlScript({name: answer})
            with (
                self.subTest(answer=answer[:8]),
                mock.patch.object(process_identity, "_libc", return_value=libc),
            ):
                self.assertEqual(version, process_identity.os_product_version())

    def test_an_answer_of_no_bytes_is_none_and_never_read(self) -> None:
        libc = SysctlScript({})

        def no_bytes(name: bytes, value: Any, size: Any, new: Any, new_size: int) -> int:
            libc.asked.append(name)
            stored(size).value = 0
            return 0

        libc.sysctlbyname = no_bytes
        with mock.patch.object(process_identity, "_libc", return_value=libc):
            self.assertIsNone(process_identity.os_product_version())
        self.assertEqual([b"kern.osproductversion"], libc.asked)

    def test_the_scripted_library_refuses_a_size_too_small_for_its_answer(self) -> None:
        import ctypes

        libc = SysctlScript({b"sysctl.proc_translated": 1, b"kern.osproductversion": b"15.2"})
        value, room = ctypes.c_int(0), ctypes.c_size_t(ctypes.sizeof(ctypes.c_int) - 1)
        self.assertEqual(
            -1, libc.sysctlbyname(b"sysctl.proc_translated", ctypes.byref(value), ctypes.byref(room), None, 0)
        )
        self.assertEqual(errno.ENOMEM, ctypes.get_errno())
        answer, room = ctypes.create_string_buffer(4), ctypes.c_size_t(4)
        self.assertEqual(-1, libc.sysctlbyname(b"kern.osproductversion", answer, ctypes.byref(room), None, 0))
        with self.assertRaises(AssertionError):
            libc.sysctlbyname(b"kern.osproductversion", None, ctypes.byref(room), None, None)  # type: ignore[arg-type]  # a probe passing no new size

    def test_the_sysctl_text_limit_is_256_bytes(self) -> None:
        self.assertEqual(256, process_identity.SYSCTL_TEXT_LIMIT)

    if sys.platform == "win32":

        def test_this_windows_names_a_machine_the_deployer_knows(self) -> None:
            self.assertIn(process_identity.native_machine_code(), {AMD64, ARM64, I386})

    if sys.platform == "darwin":

        def test_this_mac_answers_both_probes(self) -> None:
            self.assertIn(process_identity.translated(), {True, False})
            version = process_identity.os_product_version()
            if version is None:
                self.fail("this Mac gives its version")
            self.assertRegex(version, r"^\d+\.\d+(\.\d+)?$")


class StatFieldsTests(unittest.TestCase):
    """The one parse of a stat line, which job_tree reads a process group's members with too."""

    def test_the_fields_start_after_the_last_closing_parenthesis(self) -> None:
        self.assertEqual([b"R", b"1", b"7"], stat_fields(b"4242 (deploy (x) S 1 2) R 1 7\n"))

    def test_a_line_with_no_closing_parenthesis_has_no_fields(self) -> None:
        for text in (b"", b"4242 no parentheses S 0 0\n"):
            with self.subTest(text=text):
                self.assertEqual([], stat_fields(text))

    def test_job_tree_reads_proc_with_this_module_s_definitions(self) -> None:
        # job_tree imports these and exports none of them, so its namespace is read for each.
        self.assertIs(process_identity.PROC, vars(job_tree)["PROC"])
        self.assertIs(process_identity.ENDED_STATES, vars(job_tree)["ENDED_STATES"])
        self.assertIs(stat_fields, vars(job_tree)["stat_fields"])
        self.assertEqual(Path("/proc"), process_identity.PROC)
        self.assertEqual(frozenset({b"Z", b"X", b"x"}), process_identity.ENDED_STATES)


class LongPathTests(unittest.TestCase):
    def test_long_paths_are_enabled_only_where_windows_answers_for_them(self) -> None:
        # Off Windows no ntdll is asked.
        with mock.patch.object(sys, "platform", "linux"), mock.patch("ctypes.WinDLL", create=True) as load:
            self.assertIs(False, process_identity.long_paths_enabled())
            load.assert_not_called()
        # On Windows, the real ntdll binding under a loaded library injected in ctypes.WinDLL's place: any nonzero byte
        # is yes, and a library that will not load, or lacks the function as a Windows before 10 1607 does, is no.
        cases: list[tuple[str, Any, bool]] = [
            ("answers 1", SimpleNamespace(RtlAreLongPathsEnabled=mock.Mock(return_value=1)), True),
            ("answers 2", SimpleNamespace(RtlAreLongPathsEnabled=mock.Mock(return_value=2)), True),
            ("answers 0", SimpleNamespace(RtlAreLongPathsEnabled=mock.Mock(return_value=0)), False),
            ("lacks the function", SimpleNamespace(), False),
            ("will not load", OSError("ntdll.dll not found"), False),
        ]
        for name, library, enabled in cases:
            loader = {"side_effect": library} if isinstance(library, OSError) else {"return_value": library}
            with (
                self.subTest(name),
                mock.patch.object(sys, "platform", "win32"),
                mock.patch("ctypes.WinDLL", create=True, **loader) as load,
            ):
                self.assertIs(enabled, process_identity.long_paths_enabled())
                load.assert_called_once_with("ntdll")
