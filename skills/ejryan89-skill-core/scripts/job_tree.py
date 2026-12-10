"""A command and every process it starts, held together so that ending the tree ends them all: a `ProcessTree` for
`run_bounded`. `process_tree` gives this platform's: a Windows job object, `JobTree`, or elsewhere a process group of a
session of its own, `GroupTree`.

Leaving `JobTree.hold` ends every process of the job still running, and the job ends them too if this process dies
first, since it kills its processes when its last handle closes. A command starts suspended, joins the job, and only
then runs, so every process it starts joins with it from the first: none can start outside the job before it joins.

A job may bound the memory each of its processes may commit, `memory_limit` bytes, when its caller asks: Windows then
refuses an allocation past it, which Python raises as MemoryError, and kills nothing. A command may also start in a
process group of its own, `own_group`, which Windows starts with Ctrl-C ignored, as every process it starts inherits,
so a Ctrl-C at the console reaches its caller alone. Neither is set unless asked for.

A command still running that cannot join, or that cannot be let run once it has, is killed and refused with
`JobRefused`, never run without the job: its caller relies on ending everything it starts. One already gone when it
would join has nothing left to hold. Anything else that leaves before the command is let run, such as a Ctrl-C at the
console, kills the command and ends its job too, and leaves as it came, so nothing is left suspended or held.

A command is let run from a snapshot of its own threads, never of the machine's, so its start costs no more on a busy
machine. The suites run on the platforms "Tested platforms" in docs/installation.md lists; under a Python whose thread
capture Windows refuses, such as a 32-bit or an emulated one may be, every command is refused with `JobRefused`, never
run outside its job.

Leaving `hold` returns only once every process of the job has ended and Windows has let go of what it held, its
working directory and open files among them, so a caller may remove the folder the command ran in at once. Ending a
job is asynchronous, so `hold` waits for each process, up to KILL_WAIT_SECONDS; a job whose processes it cannot list,
end, or see end in that time leaves `hold` with `TreeNotEnded`, an OSError saying they may still run. A process the job
lists that Windows will not open to wait on is gone only when Windows says no process has its ID; one it refuses for
another reason, such as access denied, is waited for until the job no longer lists it.

A `GroupTree` starts the command as the leader of a new session, so the command and every process it starts that does
not leave the group share one process group, which the command cannot fail to join: it leads the group before it
runs; anything that leaves `hold` before the command is held, such as a Ctrl-C, kills it and its group first. Leaving
`hold` kills the group and returns once no process of it is running but the ones that have ended and wait only to be
reaped, up to KILL_WAIT_SECONDS, or with `TreeNotEnded` saying they may still run. Unlike a job, the group does not
outlive this process: a process killed outright leaves its group running.
"""

from __future__ import annotations

import ctypes
import functools
import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

from bounded_process import KILL_WAIT_SECONDS, run_bounded
from process_identity import ENDED_STATES, PROC, PS_ENVIRONMENT, PS_SECONDS, open_failure_status, stat_fields
from text_lines import program_lines

PROCESS_TERMINATE = 0x0001
PROCESS_SET_QUOTA = 0x0100
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
JOB_OBJECT_BASIC_PROCESS_ID_LIST = 3
SYNCHRONIZE = 0x00100000
WAIT_OBJECT_0 = 0
ERROR_SUCCESS = 0
ERROR_MORE_DATA = 234
ERROR_NO_MORE_ITEMS = 259
# The process-creation flags this tree starts a command with, and the ones every other start of a Windows process
# here imports: the deployer's hidden window and the review host's detached start.
CREATE_NO_WINDOW = 0x08000000
CREATE_SUSPENDED = 0x00000004
CREATE_NEW_PROCESS_GROUP = 0x00000200
THREAD_SUSPEND_RESUME = 0x0002
THREAD_QUERY_LIMITED_INFORMATION = 0x0800
# The access a process's own threads are captured with, which Microsoft's pages leave unstated: the Windows suites,
# which start every command through the real capture, are what hold it.
PROCESS_QUERY_INFORMATION = 0x0400
# What PssCaptureSnapshot is asked to capture, the IDs of the process's threads, and the information class that walks
# them.
PSS_CAPTURE_THREADS = 0x00000080
PSS_WALK_THREADS = 3
# What ResumeThread returns when it fails, (DWORD)-1, in place of the thread's previous suspend count.
RESUME_FAILED = 0xFFFFFFFF
# Processes a job's first listing has room for; a longer listing is asked for again with room for all.
LISTED_PROCESSES = 64
# Seconds between two looks at whether a killed process group still has a process running, and at whether an ended
# job still lists a process it could not open to wait on.
GROUP_POLL_SECONDS = 0.05


PRESENCE_ALLOWED = {
    "group_members": (
        "a process folder under /proc whose stat file cannot be read is a process that ended between the listing "
        "and the read"
    ),
}


class JobRefused(OSError):
    """A command could not be held in its job: it could not join it, or, on Windows, it joined and could not be
    resumed in it, so it was killed; the message says which."""


class TreeNotEnded(OSError):
    """A tree's processes could not be ended, or had not ended within KILL_WAIT_SECONDS, so they may still run: the
    command was started, unlike one refused with `JobRefused`, and the message says what failed."""


class _BasicLimitInformation(ctypes.Structure):
    """JOBOBJECT_BASIC_LIMIT_INFORMATION."""

    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", ctypes.c_uint32),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", ctypes.c_uint32),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", ctypes.c_uint32),
        ("SchedulingClass", ctypes.c_uint32),
    ]


class _ExtendedLimitInformation(ctypes.Structure):
    """JOBOBJECT_EXTENDED_LIMIT_INFORMATION."""

    _fields_ = [
        ("BasicLimitInformation", _BasicLimitInformation),
        ("IoInfo", ctypes.c_uint64 * 6),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class _FileTime(ctypes.Structure):
    """FILETIME, as two 32-bit halves on every platform: ctypes.wintypes gives it two C longs, which are 8 bytes on
    Linux and macOS, where the suites pin this layout too."""

    _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]


class _PssThreadEntry(ctypes.Structure):
    """PSS_THREAD_ENTRY, as processsnapshot.h declares it, at its natural alignment."""

    _fields_ = [
        ("ExitStatus", ctypes.c_uint32),
        ("TebBaseAddress", ctypes.c_void_p),
        ("ProcessId", ctypes.c_uint32),
        ("ThreadId", ctypes.c_uint32),
        ("AffinityMask", ctypes.c_size_t),
        ("Priority", ctypes.c_int),
        ("BasePriority", ctypes.c_int),
        ("LastSyscallFirstArgument", ctypes.c_void_p),
        ("LastSyscallNumber", ctypes.c_uint16),
        ("CreateTime", _FileTime),
        ("ExitTime", _FileTime),
        ("KernelTime", _FileTime),
        ("UserTime", _FileTime),
        ("Win32StartAddress", ctypes.c_void_p),
        ("CaptureTime", _FileTime),
        ("Flags", ctypes.c_int),
        ("SuspendCount", ctypes.c_uint16),
        ("SizeOfContextRecord", ctypes.c_uint16),
        ("ContextRecord", ctypes.c_void_p),
    ]


class JobTree:
    """The process tree of one command: see the module's description. With `hidden_window`, a console command starts
    without a window of its own; with `memory_limit`, each process of the job may commit at most that many bytes; and
    with `own_group`, the command starts in a process group of its own, which a Ctrl-C at the console does not reach."""

    hidden_window = False
    memory_limit: int | None = None
    own_group = False

    def __init__(
        self, *, hidden_window: bool = False, memory_limit: int | None = None, own_group: bool = False
    ) -> None:
        self.hidden_window = hidden_window
        self.memory_limit = memory_limit
        self.own_group = own_group

    def start_options(self) -> dict[str, Any]:
        return {
            "creationflags": CREATE_SUSPENDED
            | (CREATE_NO_WINDOW if self.hidden_window else 0)
            | (CREATE_NEW_PROCESS_GROUP if self.own_group else 0)
        }

    @contextmanager
    def hold(self, process: subprocess.Popen[Any]) -> Iterator[None]:
        job = self._joined(process)
        try:
            yield
        finally:
            if job is not None:
                _end_job(job)

    def _joined(self, process: subprocess.Popen[Any]) -> int | None:
        """Join the command, started suspended, to a new job and let it run: the job, or None for a command gone before
        it could join. A failure while the command still runs kills it, ends its job if one was made, and raises
        `JobRefused`; anything else raised meanwhile, such as a Ctrl-C, kills it and ends its job too, and leaves as it
        came."""
        try:
            job = job_holding(process.pid, self.memory_limit)
        except OSError as exc:
            if process.poll() is not None:
                return None
            _kill(process)
            raise JobRefused(f"it could not join a Windows job object: {exc}") from exc
        except BaseException:
            _kill(process)
            raise
        try:
            resume(process.pid)
        except OSError as exc:
            if process.poll() is not None:
                return job
            _kill_in_job(process, job)
            raise JobRefused(f"it could not be resumed in its Windows job object: {exc}") from exc
        except BaseException:
            _kill_in_job(process, job)
            raise
        return job


def _kill(process: subprocess.Popen[Any]) -> None:
    """Kill a command that may not run, and wait for it to be reported gone, at most KILL_WAIT_SECONDS: a kill not
    reported by then leaves the refusal its caller raises next to say why."""
    process.kill()
    with suppress(subprocess.TimeoutExpired):
        process.wait(timeout=KILL_WAIT_SECONDS)


def _kill_in_job(process: subprocess.Popen[Any], job: int) -> None:
    """Kill a command that may not run and end the job it joined, even when the kill is interrupted, since ending the
    job ends the command too."""
    try:
        _kill(process)
    finally:
        _end_job(job)


@functools.cache
def _kernel32() -> Any:
    if sys.platform != "win32":
        raise OSError("kernel32 is loaded only on Windows")
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.TerminateJobObject.restype = wintypes.BOOL
    kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.QueryInformationJobObject.restype = wintypes.BOOL
    kernel32.QueryInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.LPDWORD,
    ]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    # The process snapshot calls return a Windows error, ERROR_SUCCESS on success, rather than setting the last one;
    # a snapshot and a walk marker are handles.
    kernel32.PssCaptureSnapshot.restype = wintypes.DWORD
    kernel32.PssCaptureSnapshot.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    kernel32.PssWalkMarkerCreate.restype = wintypes.DWORD
    kernel32.PssWalkMarkerCreate.argtypes = [wintypes.LPVOID, ctypes.POINTER(wintypes.HANDLE)]
    kernel32.PssWalkSnapshot.restype = wintypes.DWORD
    kernel32.PssWalkSnapshot.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.HANDLE,
        wintypes.LPVOID,
        wintypes.DWORD,
    ]
    kernel32.PssWalkMarkerFree.restype = wintypes.DWORD
    kernel32.PssWalkMarkerFree.argtypes = [wintypes.HANDLE]
    kernel32.PssFreeSnapshot.restype = wintypes.DWORD
    kernel32.PssFreeSnapshot.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.GetCurrentProcess.argtypes = []
    kernel32.OpenThread.restype = wintypes.HANDLE
    kernel32.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.GetProcessIdOfThread.restype = wintypes.DWORD
    kernel32.GetProcessIdOfThread.argtypes = [wintypes.HANDLE]
    kernel32.ResumeThread.restype = wintypes.DWORD
    kernel32.ResumeThread.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    return kernel32


def _last_error() -> int:
    """The Windows error the calling thread's last kernel32 call set."""
    if sys.platform != "win32":
        raise OSError("a Windows error is read only on Windows")
    return ctypes.get_last_error()


def _failed(call: str, error: int | None = None) -> OSError:
    """The failure of `call`, with the Windows error it returned, `error`, or else the one it left as the last error."""
    if sys.platform != "win32":
        raise OSError("a Windows error is read only on Windows")
    if error is None:
        error = _last_error()
    reason = ctypes.FormatError(error).strip()
    return OSError(f"{call} failed: {reason} (Windows error {error})")


def _process_ids(job: int) -> list[int]:
    """The IDs of the processes the job holds now."""
    kernel32 = _kernel32()
    room = LISTED_PROCESSES
    while True:

        class Listing(ctypes.Structure):
            """JOBOBJECT_BASIC_PROCESS_ID_LIST with room for `room` IDs."""

            _fields_ = [
                ("NumberOfAssignedProcesses", ctypes.c_uint32),
                ("NumberOfProcessIdsInList", ctypes.c_uint32),
                ("ProcessIdList", ctypes.c_size_t * room),
            ]

        listing = Listing()
        if kernel32.QueryInformationJobObject(
            job, JOB_OBJECT_BASIC_PROCESS_ID_LIST, ctypes.byref(listing), ctypes.sizeof(listing), None
        ):
            return [int(pid) for pid in listing.ProcessIdList[: listing.NumberOfProcessIdsInList]]
        if _last_error() != ERROR_MORE_DATA:
            raise _failed("QueryInformationJobObject")
        room = max(room * 2, listing.NumberOfAssignedProcesses)


def _watch(job: int, watched: dict[int, int], unopened: dict[int, OSError]) -> OSError | None:
    """Open a handle to wait on each process the job lists that is not yet in `watched` or `unopened`, or return the
    listing's error. A process Windows says is gone needs none; one Windows would not open for another reason goes in
    `unopened` with the error, to be waited for by the job's listing."""
    kernel32 = _kernel32()
    try:
        pids = _process_ids(job)
    except OSError as error:
        return error
    for pid in pids:
        if pid in watched or pid in unopened:
            continue
        handle = kernel32.OpenProcess(SYNCHRONIZE, False, pid)
        if handle:
            watched[pid] = handle
        elif open_failure_status(_last_error()).alive:
            unopened[pid] = _failed("OpenProcess")
    return None


def _until_ended(watched: dict[int, int], deadline: float) -> None:
    """Wait, up to `deadline`, for each watched process to end."""
    kernel32 = _kernel32()
    for pid, handle in watched.items():
        remaining = max(0, int((deadline - time.monotonic()) * 1000))
        if kernel32.WaitForSingleObject(handle, remaining) != WAIT_OBJECT_0:
            raise TreeNotEnded(
                f"The job's processes may still run: process {pid} had not ended {KILL_WAIT_SECONDS:g} seconds on"
            )


def _until_unlisted(job: int | None, unopened: dict[int, OSError], deadline: float) -> None:
    """Wait, up to `deadline`, until the ended job lists none of the processes it could not open to wait on, since a
    job drops a process once it has ended. A job already closed, `None`, can no longer be asked."""
    while unopened:
        pid, error = next(iter(unopened.items()))
        if job is None:
            raise TreeNotEnded(
                f"The job's processes may still run: process {pid} could not be watched ({error}), and the job "
                "that could tell was closed"
            )
        try:
            listed = set(_process_ids(job))
        except OSError as listing:
            raise TreeNotEnded(f"The job's processes may still run: {listing}") from listing
        for gone in [pid for pid in unopened if pid not in listed]:
            del unopened[gone]
        if not unopened:
            return
        if time.monotonic() >= deadline:
            pid, error = next(iter(unopened.items()))
            raise TreeNotEnded(
                f"The job's processes may still run: process {pid}, which could not be watched ({error}), was still "
                f"in the job {KILL_WAIT_SECONDS:g} seconds on"
            )
        time.sleep(GROUP_POLL_SECONDS)


def _end_job(job: int) -> None:
    """End every process of the job, wait until each has ended, and close the job. Ending them through the job or
    closing it either ends them, since the job kills its processes when its last handle closes, so this raises only
    when both fail, or when the job cannot be listed or its processes have not ended within KILL_WAIT_SECONDS.

    Each process is watched from before the job ends it, while its ID still names it, and so is any the job still
    lists once ended, which one started meanwhile would be. Windows signals a process once it has let go of everything.
    A process that cannot be opened to wait on is waited for until the job, kept open meanwhile, no longer lists it.
    """
    kernel32 = _kernel32()
    watched: dict[int, int] = {}
    unopened: dict[int, OSError] = {}
    held: int | None = job
    try:
        problem = _watch(job, watched, unopened)
        deadline = time.monotonic() + KILL_WAIT_SECONDS
        if kernel32.TerminateJobObject(job, 1):
            problem = problem or _watch(job, watched, unopened)
        else:
            error = _failed("TerminateJobObject")
            held = None
            if not kernel32.CloseHandle(job):
                raise TreeNotEnded(f"The job's processes may still run: {error}; {_failed('CloseHandle')}") from error
        if problem is not None:
            raise TreeNotEnded(f"The job's processes may still run: {problem}") from problem
        _until_ended(watched, deadline)
        _until_unlisted(held, unopened, deadline)
    finally:
        for handle in watched.values():
            kernel32.CloseHandle(handle)
        if held is not None:
            kernel32.CloseHandle(held)  # its processes are ended, so a failure leaks only the handle


def job_holding(pid: int, memory_limit: int | None = None) -> int:
    """A new job that kills its processes when closed, holding the process `pid`, and, with `memory_limit`, refusing
    each of its processes an allocation that would commit more than that many bytes; raises OSError when it cannot.

    The caller's Popen still holds the process's handle, so its PID names no other process here.
    """
    kernel32 = _kernel32()
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise _failed("CreateJobObjectW")
    process = None
    try:
        limits = _ExtendedLimitInformation()
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if memory_limit is not None:
            limits.BasicLimitInformation.LimitFlags |= JOB_OBJECT_LIMIT_PROCESS_MEMORY
            limits.ProcessMemoryLimit = memory_limit
        if not kernel32.SetInformationJobObject(
            job, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(limits), ctypes.sizeof(limits)
        ):
            raise _failed("SetInformationJobObject")
        process = kernel32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid)
        if not process:
            raise _failed("OpenProcess")
        if not kernel32.AssignProcessToJobObject(job, process):
            raise _failed("AssignProcessToJobObject")
    except BaseException:
        # Whatever leaves before the job is returned, a Ctrl-C included, closes it, which ends the process if it joined.
        kernel32.CloseHandle(job)
        raise
    finally:
        if process:
            kernel32.CloseHandle(process)
    return int(job)


def resume(pid: int) -> None:
    """Let the process `pid`, started suspended, run: resume each of its threads, of which a process started suspended
    has only its first. They are listed from a snapshot of that process alone, so the cost does not grow with the
    threads the machine runs, and resumed only once the whole snapshot has been read and let go of, so a listing that
    fails resumes none. Raises OSError when the threads cannot be listed or one resumed, when the process has none, or
    when one listed or opened is another process's."""
    thread_ids = _own_thread_ids(pid)
    if not thread_ids:
        raise OSError(f"no thread of process {pid} was listed to resume")
    for thread_id in thread_ids:
        _resume_thread(thread_id, pid)


def _own_thread_ids(pid: int) -> list[int]:
    """The IDs of the threads of the process `pid`, from a snapshot of that process alone; raises OSError when it
    cannot be opened, captured, or walked, or the walk lists another process's thread. The caller's Popen still holds
    the process's handle, so its PID names no other process here."""
    kernel32 = _kernel32()
    process = kernel32.OpenProcess(PROCESS_QUERY_INFORMATION, False, pid)
    if not process:
        raise _failed("OpenProcess")
    try:
        snapshot = ctypes.c_void_p()
        status = kernel32.PssCaptureSnapshot(process, PSS_CAPTURE_THREADS, 0, ctypes.byref(snapshot))
        if status != ERROR_SUCCESS:
            raise _failed("PssCaptureSnapshot", status)
        try:
            return _walked_thread_ids(snapshot.value, pid)
        finally:
            # A snapshot captured by this process is freed through this process's own handle.
            kernel32.PssFreeSnapshot(kernel32.GetCurrentProcess(), snapshot.value)
    finally:
        kernel32.CloseHandle(process)


def _walked_thread_ids(snapshot: int | None, pid: int) -> list[int]:
    """The IDs of the threads the process snapshot `snapshot` of the process `pid` lists, the snapshot's handle as
    ctypes reads one, None for a null one; raises OSError when it cannot be walked to its end, or lists a thread of
    another process."""
    kernel32 = _kernel32()
    marker = ctypes.c_void_p()
    status = kernel32.PssWalkMarkerCreate(None, ctypes.byref(marker))
    if status != ERROR_SUCCESS:
        raise _failed("PssWalkMarkerCreate", status)
    thread_ids: list[int] = []
    try:
        entry = _PssThreadEntry()
        while True:
            status = kernel32.PssWalkSnapshot(
                snapshot, PSS_WALK_THREADS, marker.value, ctypes.byref(entry), ctypes.sizeof(entry)
            )
            if status != ERROR_SUCCESS:
                break
            if entry.ProcessId != pid:
                raise OSError(
                    f"PssWalkSnapshot listed thread {entry.ThreadId} of process {entry.ProcessId}, not of process {pid}"
                )
            thread_ids.append(int(entry.ThreadId))
        if status != ERROR_NO_MORE_ITEMS:
            raise _failed("PssWalkSnapshot", status)
    finally:
        kernel32.PssWalkMarkerFree(marker.value)
    return thread_ids


def _resume_thread(thread_id: int, pid: int) -> None:
    """Resume the thread `thread_id` of the process `pid`. A thread's ID names it only while it runs, and another
    process's thread may take it once it has ended, so the thread opened is resumed only once Windows says it is that
    process's; raises OSError otherwise, or when it cannot be opened, asked, or resumed."""
    kernel32 = _kernel32()
    thread = kernel32.OpenThread(THREAD_SUSPEND_RESUME | THREAD_QUERY_LIMITED_INFORMATION, False, thread_id)
    if not thread:
        raise _failed("OpenThread")
    try:
        owner = kernel32.GetProcessIdOfThread(thread)
        if not owner:
            raise _failed("GetProcessIdOfThread")
        if owner != pid:
            raise OSError(f"thread {thread_id} belongs to process {owner}, not to process {pid}")
        if kernel32.ResumeThread(thread) == RESUME_FAILED:
            raise _failed("ResumeThread")
    finally:
        kernel32.CloseHandle(thread)


# The group tree calls os.getpgid and os.killpg, which Windows lacks. The suites run it on Windows too, with those calls
# stubbed, so it takes no platform guard as the job tree's helpers do; each call's type: ignore, which only a check on
# Windows uses, also names unused-ignore, so a strict check elsewhere does not report it.
class GroupTree:
    """The process tree of one command where there are no job objects: see the module's description. `hidden_window`
    is taken for the surface `JobTree` has and changes nothing, since a program here opens no window by starting."""

    hidden_window = False

    def __init__(self, *, hidden_window: bool = False) -> None:
        self.hidden_window = hidden_window

    def start_options(self) -> dict[str, Any]:
        return {"start_new_session": True}

    @contextmanager
    def hold(self, process: subprocess.Popen[Any]) -> Iterator[None]:
        # The command leads its own session, so its process group's ID is its PID, which names no other process while
        # its caller's Popen has not reaped it, nor any other group while one of the group's processes runs.
        try:
            leads = os.getpgid(process.pid) == process.pid  # type: ignore[attr-defined, unused-ignore]  # Unix only
        except ProcessLookupError:
            leads = True  # already reaped, so nothing of it is left to hold but what end_group finds
        except BaseException:
            # Anything else, a Ctrl-C included, leaves a command that already runs: it is killed, with what its group
            # holds, before the exception leaves.
            try:
                _kill(process)
            finally:
                end_group(process.pid)
            raise
        if not leads and process.poll() is None:
            _kill(process)
            raise JobRefused("it was not started as the leader of a process group of its own")
        try:
            yield
        finally:
            end_group(process.pid)


def end_group(group: int) -> None:
    """Kill every process of the process group `group`, and return once none is running; raises TreeNotEnded when they
    cannot be killed or have not ended within KILL_WAIT_SECONDS."""
    try:
        os.killpg(group, signal.SIGKILL)  # type: ignore[attr-defined, unused-ignore]  # Unix only
    except ProcessLookupError:
        return  # no process of the group is left
    except PermissionError as error:
        # macOS refuses to signal a group whose every process has ended and waits to be reaped, so a group it refuses
        # is ended when no process of it is running.
        if group_members(group):
            raise TreeNotEnded(f"The group's processes may still run: killpg failed: {error}") from error
        return
    except OSError as error:
        raise TreeNotEnded(f"The group's processes may still run: killpg failed: {error}") from error
    deadline = time.monotonic() + KILL_WAIT_SECONDS
    while running := group_members(group):
        if time.monotonic() >= deadline:
            raise TreeNotEnded(
                f"The group's processes may still run: process {running[0]} had not ended {KILL_WAIT_SECONDS:g} "
                "seconds on"
            )
        time.sleep(GROUP_POLL_SECONDS)


INT_PARSE_ALLOWED = {
    "group_members": "the kernel names each process's /proc entry by its ID",
}


def group_members(group: int) -> list[int]:
    """The IDs of the processes of `group` still running, as /proc lists them: a process that has ended and waits only
    to be reaped holds nothing and runs nothing, so it is not one. Without /proc, as on macOS, ps lists them; and
    where ps cannot, the group itself is asked with a signal of none, which counts such a process as running, and a
    group it may not signal as running too, so a group is ended only on the kernel's word that it has no process."""
    try:
        entries = [entry.name for entry in Path(PROC).iterdir()]
    except OSError:
        listed = listed_members(group)
        if listed is not None:
            return listed
        try:
            os.killpg(group, 0)  # type: ignore[attr-defined, unused-ignore]  # Unix only
        except ProcessLookupError:
            return []
        except PermissionError:
            pass  # a group the kernel will not signal, which may still hold a running process
        return [group]
    running: list[int] = []
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            text = (Path(PROC) / entry / "stat").read_bytes()
        except OSError:
            continue  # it ended meanwhile
        fields = stat_fields(text)  # the state, the parent's ID, and the process group's ID
        if len(fields) > 2 and fields[0] not in ENDED_STATES and fields[2] == str(group).encode():
            running.append(int(entry))
    return running


def listed_members(group: int) -> list[int] | None:
    """The IDs of the processes of `group` still running, as ps lists every process with its group and state, or None
    when ps cannot be run, does not finish, fails, or prints a line this cannot read."""
    try:
        finished = run_bounded(["/bin/ps", "-A", "-o", "pid=,pgid=,stat="], PS_SECONDS, env=PS_ENVIRONMENT)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if finished.returncode != 0:
        return None
    running: list[int] = []
    for line in program_lines(finished.stdout.decode("ascii", "replace")):
        fields = line.split()
        if not fields:
            continue
        if len(fields) != 3 or not all(field.isascii() and field.isdigit() for field in fields[:2]):
            return None
        if int(fields[1]) == group and not fields[2].startswith("Z"):
            running.append(int(fields[0]))
    return running


def process_tree(*, hidden_window: bool = False) -> JobTree | GroupTree:
    """A tree for one command and every process it starts, as this platform holds one: a job object on Windows, and a
    process group elsewhere."""
    if sys.platform == "win32":
        return JobTree(hidden_window=hidden_window)
    return GroupTree(hidden_window=hidden_window)
