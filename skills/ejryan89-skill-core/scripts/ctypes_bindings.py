"""Every foreign library the repository loads through ctypes: each load, each function's declaration, each structure,
and how each function reports a failure. It is the one module validation lets load a library, declare a function or a
structure, build a ctypes array, a character buffer included, or a prototype, or read an error ctypes keeps
(CTYPES_OWNERS in tests/validation/python_checks.py), so a function is declared once and every caller passes it the same
types.

Each library is handed out as a record holding exactly the functions declared here, never as the library itself: a
caller that reads a function the record lacks is a type error where mypy checks it, and an AttributeError where it
runs. `kernel32()` is loaded once and shared by the process tree, the process probe, the machine probe, and the review
pipeline's shared open; every kernel32 function it declares but IsWow64Process2 exists on Windows 8.1, which added the
process snapshot functions, and later, as every Windows the floor's Python runs on is, so a missing one is an OSError,
while a Windows without IsWow64Process2, which Windows 10 1511 added, leaves that field None and the rest whole.

Every structure is declared inside `_layouts`, built from fixed-width types and the two pointer-sized types it is
given, never a `ctypes.wintypes` alias, whose DWORD is a C long, 8 bytes on Linux and macOS. The module binds it with
`c_void_p` and `c_size_t`; its suite builds it with 32-bit and 64-bit integers on every platform and pins each field's
offset and size against Microsoft's declarations, so both pointer widths are pinned wherever the suite runs. A future
packed structure sets `_layout_ = "ms"` beside `_pack_`, which Python 3.14 warns of off Windows without it; a bitfield
lays out as GCC does on Linux and macOS, so a structure with one would fail its pin there.

A function reports a failure in one of four ways, each a Literal type below: by the thread's last Windows error, by
the error code it returns, by errno, or not at all. The error readers take only a function of their own kind, so a
caller that reads a Pss function's failure from the last error is a type error, and a run-time ValueError besides.
"""

from __future__ import annotations

import ctypes
import functools
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, get_args

# The information class each structure is asked for or set with, beside the structure it names.
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
JOB_OBJECT_BASIC_PROCESS_ID_LIST = 3
# What PssCaptureSnapshot is asked to capture, the IDs of the process's threads, and the information class that walks
# them into a PssThreadEntry.
PSS_CAPTURE_THREADS = 0x00000080
PSS_WALK_THREADS = 3

# The values a function returns when it fails, or that say it succeeded, where the failure is not a null handle or a
# false BOOL: CreateFileW's invalid handle, ResumeThread's (DWORD)-1 in place of a suspend count, the one answer of
# WaitForSingleObject that says the object was signalled, the code a Pss function returns on success, and the exit code
# GetExitCodeProcess gives a process still running. OpenProcess, OpenThread, and CreateJobObjectW fail with a null
# handle, GetProcessIdOfThread with 0, and every BOOL function with FALSE.
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
RESUME_FAILED = 0xFFFFFFFF
WAIT_OBJECT_0 = 0
ERROR_SUCCESS = 0
STILL_ACTIVE = 259

# How each declared function reports a failure. Plain assignments, never a `type` statement, whose get_args is empty.
LastErrorCall = Literal[
    "AssignProcessToJobObject",
    "CloseHandle",
    "CreateFileW",
    "CreateJobObjectW",
    "GetExitCodeProcess",
    "GetProcessIdOfThread",
    "GetProcessTimes",
    "IsWow64Process2",
    "OpenProcess",
    "OpenThread",
    "QueryInformationJobObject",
    "ResumeThread",
    "SetInformationJobObject",
    "TerminateJobObject",
    "WaitForSingleObject",
]
ReturnedCall = Literal[
    "PssCaptureSnapshot",
    "PssFreeSnapshot",
    "PssWalkMarkerCreate",
    "PssWalkMarkerFree",
    "PssWalkSnapshot",
]
ErrnoCall = Literal["renameat2", "renamex_np", "sysctlbyname"]
SilentCall = Literal["GetCurrentProcess", "RtlAreLongPathsEnabled"]
LAST_ERROR = "the thread's last Windows error"
RETURNED = "the error code it returns"
ERRNO = "errno"
SILENT = "nothing"
CONVENTIONS: dict[str, str] = {
    **dict.fromkeys(get_args(LastErrorCall), LAST_ERROR),
    **dict.fromkeys(get_args(ReturnedCall), RETURNED),
    **dict.fromkeys(get_args(ErrnoCall), ERRNO),
    **dict.fromkeys(get_args(SilentCall), SILENT),
}
# The platform, by sys.platform, whose C library declares each function that reports a failure by errno, which
# `errno_after` reads it on.
ERRNO_PLATFORMS: dict[str, str] = {"renameat2": "linux", "renamex_np": "darwin", "sysctlbyname": "darwin"}

DUPLICATION_ALLOWED = {
    "RENAME_EXCL": (
        "skills/ejryan89-skill-core/scripts/job_tree.py's CREATE_SUSPENDED holds the same value by chance: one is "
        "macOS's rename flag, the other a Windows process-creation flag, and neither stands for the other"
    ),
}

# The flags of the renames that refuse an existing destination, as the C libraries define them: macOS's renamex_np
# takes RENAME_EXCL (<stdio.h>), and Linux's renameat2 takes RENAME_NOREPLACE (<linux/fs.h>) with AT_FDCWD
# (<fcntl.h>) as each directory, so a path is read as rename reads it, from the working directory.
RENAME_EXCL = 0x00000004
RENAME_NOREPLACE = 1
AT_FDCWD = -100


@dataclass(frozen=True, slots=True)
class Layouts:
    """Every structure, built for one pair of pointer-sized types."""

    FileTime: type[ctypes.Structure]
    BasicLimitInformation: type[ctypes.Structure]
    ExtendedLimitInformation: type[ctypes.Structure]
    PssThreadEntry: type[ctypes.Structure]
    process_id_list: Callable[[int], type[ctypes.Structure]]


def _layouts(pointer: type[ctypes._SimpleCData[Any]], size: type[ctypes._SimpleCData[Any]]) -> Layouts:
    """Every structure, with `pointer` for a pointer or a handle and `size` for a ULONG_PTR or a SIZE_T, as each of
    Microsoft's headers declares it, at C's natural alignment."""

    class FileTime(ctypes.Structure):
        """FILETIME, as two 32-bit halves."""

        _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]

    class BasicLimitInformation(ctypes.Structure):
        """JOBOBJECT_BASIC_LIMIT_INFORMATION."""

        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", ctypes.c_uint32),
            ("MinimumWorkingSetSize", size),
            ("MaximumWorkingSetSize", size),
            ("ActiveProcessLimit", ctypes.c_uint32),
            ("Affinity", size),
            ("PriorityClass", ctypes.c_uint32),
            ("SchedulingClass", ctypes.c_uint32),
        ]

    class ExtendedLimitInformation(ctypes.Structure):
        """JOBOBJECT_EXTENDED_LIMIT_INFORMATION, whose IO_COUNTERS are six ULONGLONGs, 8 bytes at either width."""

        _fields_ = [
            ("BasicLimitInformation", BasicLimitInformation),
            ("IoInfo", ctypes.c_uint64 * 6),
            ("ProcessMemoryLimit", size),
            ("JobMemoryLimit", size),
            ("PeakProcessMemoryUsed", size),
            ("PeakJobMemoryUsed", size),
        ]

    class PssThreadEntry(ctypes.Structure):
        """PSS_THREAD_ENTRY, as processsnapshot.h declares it."""

        _fields_ = [
            ("ExitStatus", ctypes.c_uint32),
            ("TebBaseAddress", pointer),
            ("ProcessId", ctypes.c_uint32),
            ("ThreadId", ctypes.c_uint32),
            ("AffinityMask", size),
            ("Priority", ctypes.c_int32),
            ("BasePriority", ctypes.c_int32),
            ("LastSyscallFirstArgument", pointer),
            ("LastSyscallNumber", ctypes.c_uint16),
            ("CreateTime", FileTime),
            ("ExitTime", FileTime),
            ("KernelTime", FileTime),
            ("UserTime", FileTime),
            ("Win32StartAddress", pointer),
            ("CaptureTime", FileTime),
            ("Flags", ctypes.c_int32),
            ("SuspendCount", ctypes.c_uint16),
            ("SizeOfContextRecord", ctypes.c_uint16),
            ("ContextRecord", pointer),
        ]

    @functools.cache
    def process_id_list(room: int) -> type[ctypes.Structure]:
        """JOBOBJECT_BASIC_PROCESS_ID_LIST with room for `room` process IDs, each a ULONG_PTR."""

        class ProcessIdList(ctypes.Structure):
            _fields_ = [
                ("NumberOfAssignedProcesses", ctypes.c_uint32),
                ("NumberOfProcessIdsInList", ctypes.c_uint32),
                ("ProcessIdList", size * room),
            ]

        return ProcessIdList

    return Layouts(FileTime, BasicLimitInformation, ExtendedLimitInformation, PssThreadEntry, process_id_list)


LAYOUTS = _layouts(ctypes.c_void_p, ctypes.c_size_t)
FileTime = LAYOUTS.FileTime
BasicLimitInformation = LAYOUTS.BasicLimitInformation
ExtendedLimitInformation = LAYOUTS.ExtendedLimitInformation
PssThreadEntry = LAYOUTS.PssThreadEntry
process_id_list = LAYOUTS.process_id_list


@dataclass(frozen=True, slots=True)
class Kernel32:
    """The kernel32 functions declared here; IsWow64Process2 is None on a Windows without it."""

    AssignProcessToJobObject: Callable[..., Any]
    CloseHandle: Callable[..., Any]
    CreateFileW: Callable[..., Any]
    CreateJobObjectW: Callable[..., Any]
    GetCurrentProcess: Callable[..., Any]
    GetExitCodeProcess: Callable[..., Any]
    GetProcessIdOfThread: Callable[..., Any]
    GetProcessTimes: Callable[..., Any]
    OpenProcess: Callable[..., Any]
    OpenThread: Callable[..., Any]
    PssCaptureSnapshot: Callable[..., Any]
    PssFreeSnapshot: Callable[..., Any]
    PssWalkMarkerCreate: Callable[..., Any]
    PssWalkMarkerFree: Callable[..., Any]
    PssWalkSnapshot: Callable[..., Any]
    QueryInformationJobObject: Callable[..., Any]
    ResumeThread: Callable[..., Any]
    SetInformationJobObject: Callable[..., Any]
    TerminateJobObject: Callable[..., Any]
    WaitForSingleObject: Callable[..., Any]
    IsWow64Process2: Callable[..., Any] | None


@dataclass(frozen=True, slots=True)
class Ntdll:
    """The ntdll function declared here."""

    RtlAreLongPathsEnabled: Callable[..., Any]


@dataclass(frozen=True, slots=True)
class Libc:
    """The C library function declared here."""

    sysctlbyname: Callable[..., Any]


@dataclass(frozen=True, slots=True)
class NoReplaceRename:
    """The C library's rename that refuses an existing destination itself, atomically: renamex_np on macOS, and
    renameat2 on Linux; the other platform's is None."""

    renamex_np: Callable[..., Any] | None
    renameat2: Callable[..., Any] | None


@functools.cache
def kernel32() -> Kernel32:
    """kernel32, loaded once, keeping each call's last error, with every function declared: a handle is pointer-sized,
    so it passes as a HANDLE, never as the C int ctypes would convert an undeclared argument to. Raises OSError off
    Windows, when kernel32 cannot be loaded, or when it lacks a function declared here but IsWow64Process2."""
    if sys.platform != "win32":
        raise OSError("kernel32 is loaded only on Windows")
    from ctypes import wintypes

    library = ctypes.WinDLL("kernel32", use_last_error=True)
    handle_out = ctypes.POINTER(wintypes.HANDLE)
    file_times = ctypes.POINTER(FileTime)
    try:
        library.AssignProcessToJobObject.restype, library.AssignProcessToJobObject.argtypes = (
            wintypes.BOOL,
            [wintypes.HANDLE, wintypes.HANDLE],
        )
        library.CloseHandle.restype, library.CloseHandle.argtypes = wintypes.BOOL, [wintypes.HANDLE]
        library.CreateFileW.restype, library.CreateFileW.argtypes = (
            wintypes.HANDLE,
            [
                wintypes.LPCWSTR,
                wintypes.DWORD,
                wintypes.DWORD,
                wintypes.LPVOID,
                wintypes.DWORD,
                wintypes.DWORD,
                wintypes.HANDLE,
            ],
        )
        library.CreateJobObjectW.restype, library.CreateJobObjectW.argtypes = (
            wintypes.HANDLE,
            [wintypes.LPVOID, wintypes.LPCWSTR],
        )
        library.GetCurrentProcess.restype, library.GetCurrentProcess.argtypes = wintypes.HANDLE, []
        library.GetExitCodeProcess.restype, library.GetExitCodeProcess.argtypes = (
            wintypes.BOOL,
            [wintypes.HANDLE, wintypes.LPDWORD],
        )
        library.GetProcessIdOfThread.restype, library.GetProcessIdOfThread.argtypes = wintypes.DWORD, [wintypes.HANDLE]
        library.GetProcessTimes.restype, library.GetProcessTimes.argtypes = (
            wintypes.BOOL,
            [wintypes.HANDLE, file_times, file_times, file_times, file_times],
        )
        library.OpenProcess.restype, library.OpenProcess.argtypes = (
            wintypes.HANDLE,
            [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD],
        )
        library.OpenThread.restype, library.OpenThread.argtypes = (
            wintypes.HANDLE,
            [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD],
        )
        # The process snapshot calls return a Windows error, ERROR_SUCCESS on success, rather than setting the last
        # one; a snapshot and a walk marker are handles.
        library.PssCaptureSnapshot.restype, library.PssCaptureSnapshot.argtypes = (
            wintypes.DWORD,
            [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, handle_out],
        )
        library.PssFreeSnapshot.restype, library.PssFreeSnapshot.argtypes = (
            wintypes.DWORD,
            [wintypes.HANDLE, wintypes.HANDLE],
        )
        library.PssWalkMarkerCreate.restype, library.PssWalkMarkerCreate.argtypes = (
            wintypes.DWORD,
            [wintypes.LPVOID, handle_out],
        )
        library.PssWalkMarkerFree.restype, library.PssWalkMarkerFree.argtypes = wintypes.DWORD, [wintypes.HANDLE]
        library.PssWalkSnapshot.restype, library.PssWalkSnapshot.argtypes = (
            wintypes.DWORD,
            [wintypes.HANDLE, ctypes.c_int, wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD],
        )
        library.QueryInformationJobObject.restype, library.QueryInformationJobObject.argtypes = (
            wintypes.BOOL,
            [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD, wintypes.LPDWORD],
        )
        library.ResumeThread.restype, library.ResumeThread.argtypes = wintypes.DWORD, [wintypes.HANDLE]
        library.SetInformationJobObject.restype, library.SetInformationJobObject.argtypes = (
            wintypes.BOOL,
            [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD],
        )
        library.TerminateJobObject.restype, library.TerminateJobObject.argtypes = (
            wintypes.BOOL,
            [wintypes.HANDLE, wintypes.UINT],
        )
        library.WaitForSingleObject.restype, library.WaitForSingleObject.argtypes = (
            wintypes.DWORD,
            [wintypes.HANDLE, wintypes.DWORD],
        )
    except AttributeError as missing:
        raise OSError(f"kernel32 lacks a function declared here: {missing}") from missing
    machine = None
    if hasattr(library, "IsWow64Process2"):
        # Each machine is an IMAGE_FILE_MACHINE_* code, a USHORT, declared by its width so the layout is Windows' own.
        library.IsWow64Process2.restype = wintypes.BOOL
        library.IsWow64Process2.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_uint16),
            ctypes.POINTER(ctypes.c_uint16),
        ]
        machine = library.IsWow64Process2
    return Kernel32(
        AssignProcessToJobObject=library.AssignProcessToJobObject,
        CloseHandle=library.CloseHandle,
        CreateFileW=library.CreateFileW,
        CreateJobObjectW=library.CreateJobObjectW,
        GetCurrentProcess=library.GetCurrentProcess,
        GetExitCodeProcess=library.GetExitCodeProcess,
        GetProcessIdOfThread=library.GetProcessIdOfThread,
        GetProcessTimes=library.GetProcessTimes,
        OpenProcess=library.OpenProcess,
        OpenThread=library.OpenThread,
        PssCaptureSnapshot=library.PssCaptureSnapshot,
        PssFreeSnapshot=library.PssFreeSnapshot,
        PssWalkMarkerCreate=library.PssWalkMarkerCreate,
        PssWalkMarkerFree=library.PssWalkMarkerFree,
        PssWalkSnapshot=library.PssWalkSnapshot,
        QueryInformationJobObject=library.QueryInformationJobObject,
        ResumeThread=library.ResumeThread,
        SetInformationJobObject=library.SetInformationJobObject,
        TerminateJobObject=library.TerminateJobObject,
        WaitForSingleObject=library.WaitForSingleObject,
        IsWow64Process2=machine,
    )


def ntdll() -> Ntdll:
    """ntdll, with RtlAreLongPathsEnabled declared; raises OSError off Windows, when ntdll cannot be loaded, or when
    it lacks the function, as a Windows before 10 1607 does."""
    if sys.platform != "win32":
        raise OSError("ntdll is loaded only on Windows")
    library = ctypes.WinDLL("ntdll")
    try:
        library.RtlAreLongPathsEnabled.restype = ctypes.c_ubyte
        library.RtlAreLongPathsEnabled.argtypes = []
    except AttributeError as missing:
        raise OSError(f"ntdll lacks a function declared here: {missing}") from missing
    return Ntdll(RtlAreLongPathsEnabled=library.RtlAreLongPathsEnabled)


def libc() -> Libc:
    """The C library macOS links every process to, with sysctlbyname declared, keeping the errno each call sets;
    raises OSError on any other platform."""
    if sys.platform != "darwin":
        raise OSError("sysctlbyname is read only on macOS")
    library = ctypes.CDLL(None, use_errno=True)
    library.sysctlbyname.restype = ctypes.c_int
    library.sysctlbyname.argtypes = [
        ctypes.c_char_p,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_size_t),
        ctypes.c_void_p,
        ctypes.c_size_t,
    ]
    return Libc(sysctlbyname=library.sysctlbyname)


def char_buffer(size: int) -> ctypes.Array[ctypes.c_char]:
    """A zeroed buffer of `size` bytes a foreign function writes text into, such as sysctlbyname's answer, whose
    `value` reads it up to its first NUL."""
    return ctypes.create_string_buffer(size)


@functools.cache
def no_replace_rename() -> NoReplaceRename:
    """The C library this process is linked to, keeping the errno each call sets, with this platform's rename that
    refuses an existing destination declared: renamex_np on macOS, which macOS 10.12 added, and renameat2 on Linux,
    which glibc 2.28 added. Raises OSError on any other platform, Windows included, whose own rename refuses an
    existing destination, and when the C library lacks the function, as an older glibc or another C library may.
    Loaded once, since each move asks for it; a refusal is not kept, so it is asked again."""
    if sys.platform not in ("darwin", "linux"):
        raise OSError("a rename that refuses an existing destination is declared only on macOS and Linux")
    library = ctypes.CDLL(None, use_errno=True)
    try:
        if sys.platform == "darwin":
            library.renamex_np.restype = ctypes.c_int
            library.renamex_np.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
            return NoReplaceRename(renamex_np=library.renamex_np, renameat2=None)
        library.renameat2.restype = ctypes.c_int
        library.renameat2.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        return NoReplaceRename(renamex_np=None, renameat2=library.renameat2)
    except AttributeError as missing:
        raise OSError(f"the C library lacks a function declared here: {missing}") from missing


def _convention(call: str, kind: str) -> None:
    """Raise ValueError unless `call` is a function declared here that reports a failure by `kind`."""
    declared = CONVENTIONS.get(call)
    if declared != kind:
        raise ValueError(
            f"{call} reports a failure by {declared or 'no convention declared here'}, not by {kind}; read it "
            "through the reader of its own convention"
        )


def last_error(call: LastErrorCall) -> int:
    """The Windows error the calling thread's last call, `call`, left as its last error."""
    _convention(call, LAST_ERROR)
    if sys.platform != "win32":
        raise OSError("a Windows error is read only on Windows")
    return ctypes.get_last_error()


def error_text(code: int) -> str:
    """Windows' own wording of the error `code`."""
    if sys.platform != "win32":
        raise OSError("a Windows error is read only on Windows")
    return ctypes.FormatError(code)


def failure(call: LastErrorCall) -> OSError:
    """The failure of `call`, with the Windows error it left as the last error."""
    return _failure(call, last_error(call))


def returned_failure(call: ReturnedCall, code: int) -> OSError:
    """The failure of `call`, with the Windows error `code` it returned."""
    _convention(call, RETURNED)
    return _failure(call, code)


def _failure(call: str, error: int) -> OSError:
    reason = error_text(error).strip()
    return OSError(f"{call} failed: {reason} (Windows error {error})")


def errno_after(call: ErrnoCall) -> int:
    """The errno the calling thread's last call, `call`, set; raises OSError off the platform whose C library declares
    it here (ERRNO_PLATFORMS)."""
    _convention(call, ERRNO)
    if sys.platform != ERRNO_PLATFORMS[call]:
        raise OSError(f"errno is read after {call} only where the C library declares it here")
    return ctypes.get_errno()
