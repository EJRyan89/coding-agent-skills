"""The one module that binds a foreign library: each structure's layout at both pointer widths, on every platform; each
function's declaration and error convention; and the error readers."""

from __future__ import annotations

import ast
import ctypes
import dataclasses
import struct
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, get_args, override
from unittest import mock

import ctypes_bindings

# Each structure's fields as (offset, size) and its size, for a 64-bit and a 32-bit process. They are Microsoft's
# declarations laid out at C's natural alignment, worked out by hand and never computed from the classes under test:
# each field starts at the next multiple of its own alignment (a FILETIME's is 4, as its halves' are; a 64-bit integer's
# is 8 at both widths, as MSVC aligns it), and the size is rounded up to the structure's largest alignment. On the
# Windows legs Windows checks the 64-bit ones too: SetInformationJobObject refuses an extended limit of the wrong
# length, and PssWalkSnapshot an entry of the wrong length, and every command the suites start goes through both.
FILE_TIME = ({"dwLowDateTime": (0, 4), "dwHighDateTime": (4, 4)}, 8)
BASIC_LIMITS = {
    64: (
        {
            "PerProcessUserTimeLimit": (0, 8),
            "PerJobUserTimeLimit": (8, 8),
            "LimitFlags": (16, 4),
            "MinimumWorkingSetSize": (24, 8),
            "MaximumWorkingSetSize": (32, 8),
            "ActiveProcessLimit": (40, 4),
            "Affinity": (48, 8),
            "PriorityClass": (56, 4),
            "SchedulingClass": (60, 4),
        },
        64,
    ),
    # 40 + 4 = 44, rounded up to the 8 of the two LARGE_INTEGERs.
    32: (
        {
            "PerProcessUserTimeLimit": (0, 8),
            "PerJobUserTimeLimit": (8, 8),
            "LimitFlags": (16, 4),
            "MinimumWorkingSetSize": (20, 4),
            "MaximumWorkingSetSize": (24, 4),
            "ActiveProcessLimit": (28, 4),
            "Affinity": (32, 4),
            "PriorityClass": (36, 4),
            "SchedulingClass": (40, 4),
        },
        48,
    ),
}
# IO_COUNTERS is six ULONGLONGs, 48 bytes at both widths.
EXTENDED_LIMITS = {
    64: (
        {
            "BasicLimitInformation": (0, 64),
            "IoInfo": (64, 48),
            "ProcessMemoryLimit": (112, 8),
            "JobMemoryLimit": (120, 8),
            "PeakProcessMemoryUsed": (128, 8),
            "PeakJobMemoryUsed": (136, 8),
        },
        144,
    ),
    32: (
        {
            "BasicLimitInformation": (0, 48),
            "IoInfo": (48, 48),
            "ProcessMemoryLimit": (96, 4),
            "JobMemoryLimit": (100, 4),
            "PeakProcessMemoryUsed": (104, 4),
            "PeakJobMemoryUsed": (108, 4),
        },
        112,
    ),
}
THREAD_ENTRY = {
    # LastSyscallNumber ends at 50, so CreateTime starts at 52; UserTime ends at 84, so Win32StartAddress starts at 88.
    64: (
        {
            "ExitStatus": (0, 4),
            "TebBaseAddress": (8, 8),
            "ProcessId": (16, 4),
            "ThreadId": (20, 4),
            "AffinityMask": (24, 8),
            "Priority": (32, 4),
            "BasePriority": (36, 4),
            "LastSyscallFirstArgument": (40, 8),
            "LastSyscallNumber": (48, 2),
            "CreateTime": (52, 8),
            "ExitTime": (60, 8),
            "KernelTime": (68, 8),
            "UserTime": (76, 8),
            "Win32StartAddress": (88, 8),
            "CaptureTime": (96, 8),
            "Flags": (104, 4),
            "SuspendCount": (108, 2),
            "SizeOfContextRecord": (110, 2),
            "ContextRecord": (112, 8),
        },
        120,
    ),
    # LastSyscallNumber ends at 34, so CreateTime starts at 36; nothing is wider than 4 bytes, so 92 needs no rounding.
    32: (
        {
            "ExitStatus": (0, 4),
            "TebBaseAddress": (4, 4),
            "ProcessId": (8, 4),
            "ThreadId": (12, 4),
            "AffinityMask": (16, 4),
            "Priority": (20, 4),
            "BasePriority": (24, 4),
            "LastSyscallFirstArgument": (28, 4),
            "LastSyscallNumber": (32, 2),
            "CreateTime": (36, 8),
            "ExitTime": (44, 8),
            "KernelTime": (52, 8),
            "UserTime": (60, 8),
            "Win32StartAddress": (68, 4),
            "CaptureTime": (72, 8),
            "Flags": (80, 4),
            "SuspendCount": (84, 2),
            "SizeOfContextRecord": (86, 2),
            "ContextRecord": (88, 4),
        },
        92,
    ),
}
PROCESS_ID_LISTS = {
    (64, 1): ({"NumberOfAssignedProcesses": (0, 4), "NumberOfProcessIdsInList": (4, 4), "ProcessIdList": (8, 8)}, 16),
    (64, 3): ({"NumberOfAssignedProcesses": (0, 4), "NumberOfProcessIdsInList": (4, 4), "ProcessIdList": (8, 24)}, 32),
    (32, 1): ({"NumberOfAssignedProcesses": (0, 4), "NumberOfProcessIdsInList": (4, 4), "ProcessIdList": (8, 4)}, 12),
    (32, 3): ({"NumberOfAssignedProcesses": (0, 4), "NumberOfProcessIdsInList": (4, 4), "ProcessIdList": (8, 12)}, 20),
}
# The structures the tables above pin, by their name in Layouts.
PINNED = frozenset(
    {"FileTime", "BasicLimitInformation", "ExtendedLimitInformation", "PssThreadEntry", "process_id_list"}
)
# The pointer-sized types each width builds the layouts with.
WIDTHS = {64: ctypes.c_uint64, 32: ctypes.c_uint32}

Layout = tuple[dict[str, tuple[int, int]], int]


def layout(structure: type[ctypes.Structure] | type[ctypes.Union]) -> Layout:
    """Each field's offset and size, and the structure's size, as ctypes lays it out."""
    fields = {name: getattr(structure, name) for name, *_ in structure._fields_}
    return {name: (field.offset, field.size) for name, field in fields.items()}, ctypes.sizeof(structure)


def fake_windows(test: unittest.TestCase, library: object = None) -> None:
    """Run the rest of `test` as Windows, with `library`, when given, as every library ctypes.WinDLL loads, and with
    kernel32's cache cleared now and once the patches are undone, so no record built here outlives the test."""
    _fresh_loaders(test)
    _patch(test, mock.patch.object(sys, "platform", "win32"))
    if library is not None:
        _patch(test, mock.patch("ctypes.WinDLL", create=True, return_value=library))


def fake_platform(test: unittest.TestCase, platform: str) -> None:
    """Run the rest of `test` as `platform`, with each loader's cache cleared now and once the patch is undone."""
    _fresh_loaders(test)
    _patch(test, mock.patch.object(sys, "platform", platform))


def _fresh_loaders(test: unittest.TestCase) -> None:
    for loader in (ctypes_bindings.kernel32, ctypes_bindings.no_replace_rename):
        loader.cache_clear()
        test.addCleanup(loader.cache_clear)


def _patch(test: unittest.TestCase, patcher: Any) -> None:
    patcher.start()
    test.addCleanup(patcher.stop)


def declared_library(*present: str) -> SimpleNamespace:
    """A loaded library holding the named functions, whose declarations a loader assigns; any other name is absent, as
    an export the library lacks is."""
    return SimpleNamespace(**{name: SimpleNamespace(argtypes=None, restype=None) for name in present})


def record_fields(record: type[object]) -> list[str]:
    return [field.name for field in dataclasses.fields(record)]  # type: ignore[arg-type]  # each record is a dataclass


KERNEL32 = record_fields(ctypes_bindings.Kernel32)

# Each declared function's argtypes and restype, written in ctypes' own primitives rather than read from the module
# under test: ctypes.wintypes' HANDLE and LPVOID are c_void_p, BOOL c_long, DWORD c_ulong, UINT c_uint, and LPCWSTR
# c_wchar_p, on every platform. A handle is pointer-sized, so a handle declared as a DWORD or a C int, which truncates
# it on 64-bit Windows, fails here on every leg.
HANDLE = ctypes.c_void_p
BOOL = ctypes.c_long
DWORD = ctypes.c_ulong
HANDLE_OUT = ctypes.POINTER(ctypes.c_void_p)
DWORD_OUT = ctypes.POINTER(ctypes.c_ulong)
FILE_TIMES = ctypes.POINTER(ctypes_bindings.FileTime)
MACHINE_OUT = ctypes.POINTER(ctypes.c_uint16)
DECLARATIONS: dict[str, tuple[list[Any], Any]] = {
    "AssignProcessToJobObject": ([HANDLE, HANDLE], BOOL),
    "CloseHandle": ([HANDLE], BOOL),
    "CreateFileW": ([ctypes.c_wchar_p, DWORD, DWORD, ctypes.c_void_p, DWORD, DWORD, HANDLE], HANDLE),
    "CreateJobObjectW": ([ctypes.c_void_p, ctypes.c_wchar_p], HANDLE),
    "GetCurrentProcess": ([], HANDLE),
    "GetExitCodeProcess": ([HANDLE, DWORD_OUT], BOOL),
    "GetProcessIdOfThread": ([HANDLE], DWORD),
    "GetProcessTimes": ([HANDLE, FILE_TIMES, FILE_TIMES, FILE_TIMES, FILE_TIMES], BOOL),
    "OpenProcess": ([DWORD, BOOL, DWORD], HANDLE),
    "OpenThread": ([DWORD, BOOL, DWORD], HANDLE),
    "PssCaptureSnapshot": ([HANDLE, DWORD, DWORD, HANDLE_OUT], DWORD),
    "PssFreeSnapshot": ([HANDLE, HANDLE], DWORD),
    "PssWalkMarkerCreate": ([ctypes.c_void_p, HANDLE_OUT], DWORD),
    "PssWalkMarkerFree": ([HANDLE], DWORD),
    "PssWalkSnapshot": ([HANDLE, ctypes.c_int, HANDLE, ctypes.c_void_p, DWORD], DWORD),
    "QueryInformationJobObject": ([HANDLE, ctypes.c_int, ctypes.c_void_p, DWORD, DWORD_OUT], BOOL),
    "ResumeThread": ([HANDLE], DWORD),
    "SetInformationJobObject": ([HANDLE, ctypes.c_int, ctypes.c_void_p, DWORD], BOOL),
    "TerminateJobObject": ([HANDLE, ctypes.c_uint], BOOL),
    "WaitForSingleObject": ([HANDLE, DWORD], DWORD),
    "IsWow64Process2": ([HANDLE, MACHINE_OUT, MACHINE_OUT], BOOL),
    "RtlAreLongPathsEnabled": ([], ctypes.c_ubyte),
    "sysctlbyname": (
        [ctypes.c_char_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t), ctypes.c_void_p, ctypes.c_size_t],
        ctypes.c_int,
    ),
    # int renamex_np(const char *, const char *, unsigned int) and
    # int renameat2(int, const char *, int, const char *, unsigned int).
    "renamex_np": ([ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint], ctypes.c_int),
    "renameat2": ([ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint], ctypes.c_int),
}


class LayoutTests(unittest.TestCase):
    """Every structure, built for each pointer width on every platform, against the tables."""

    def assert_layouts(self, layouts: ctypes_bindings.Layouts, width: int) -> None:
        self.assertEqual(FILE_TIME, layout(layouts.FileTime))
        self.assertEqual(BASIC_LIMITS[width], layout(layouts.BasicLimitInformation))
        self.assertEqual(EXTENDED_LIMITS[width], layout(layouts.ExtendedLimitInformation))
        self.assertEqual(THREAD_ENTRY[width], layout(layouts.PssThreadEntry))
        for room in (1, 3):
            self.assertEqual(PROCESS_ID_LISTS[width, room], layout(layouts.process_id_list(room)))

    def test_each_structure_is_laid_out_as_microsoft_declares_it_at_both_pointer_widths(self) -> None:
        for width, pointer in WIDTHS.items():
            with self.subTest(width=width):
                self.assert_layouts(ctypes_bindings._layouts(pointer, pointer), width)

    def test_the_module_s_own_structures_are_this_process_s_width(self) -> None:
        self.assert_layouts(ctypes_bindings.LAYOUTS, ctypes.sizeof(ctypes.c_void_p) * 8)

    def test_a_listing_with_the_same_room_is_one_class(self) -> None:
        self.assertIs(ctypes_bindings.process_id_list(5), ctypes_bindings.process_id_list(5))

    def test_every_structure_is_pinned(self) -> None:
        self.assertEqual(PINNED, set(record_fields(ctypes_bindings.Layouts)))
        built = {getattr(ctypes_bindings.LAYOUTS, name) for name in PINNED - {"process_id_list"}}
        for name, value in vars(ctypes_bindings).items():
            if isinstance(value, type) and issubclass(value, ctypes.Structure | ctypes.Union):
                with self.subTest(name=name):
                    self.assertIn(value, built)

    def test_every_structure_is_declared_inside_the_layouts(self) -> None:
        # A structure built inside any other function, as a listing once was, is reached by no module name, so the
        # source is read: every _fields_ and every class with a ctypes base lies inside _layouts.
        tree = ast.parse(Path(ctypes_bindings.__file__).read_text(encoding="utf-8"))
        factory = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "_layouts")
        inside = {id(node) for node in ast.walk(factory)}
        found = [
            node
            for node in ast.walk(tree)
            if (isinstance(node, ast.Name) and node.id == "_fields_")
            or (isinstance(node, ast.Attribute) and node.attr == "_fields_")
            or (
                isinstance(node, ast.ClassDef)
                and any(ast.unparse(base).endswith(("Structure", "Union")) for base in node.bases)
            )
        ]
        self.assertTrue(found)
        for node in found:
            with self.subTest(line=node.lineno):
                self.assertIn(id(node), inside)


def basic_limits(size: type[Any], affinity: type[Any]) -> type[ctypes.Structure]:
    """JOBOBJECT_BASIC_LIMIT_INFORMATION as the module builds it, with Affinity spelled `affinity`."""

    class Basic(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", ctypes.c_uint32),
            ("MinimumWorkingSetSize", size),
            ("MaximumWorkingSetSize", size),
            ("ActiveProcessLimit", ctypes.c_uint32),
            ("Affinity", affinity),
            ("PriorityClass", ctypes.c_uint32),
            ("SchedulingClass", ctypes.c_uint32),
        ]

    return Basic


def extended_limits(size: type[Any], counter: type[Any]) -> type[ctypes.Structure]:
    """JOBOBJECT_EXTENDED_LIMIT_INFORMATION as the module builds it, with each IO counter spelled `counter`."""

    class Extended(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", basic_limits(size, size)),
            ("IoInfo", counter * 6),
            ("ProcessMemoryLimit", size),
            ("JobMemoryLimit", size),
            ("PeakProcessMemoryUsed", size),
            ("PeakJobMemoryUsed", size),
        ]

    return Extended


class MisspelledLayoutTests(unittest.TestCase):
    """The mistakes the pin exists to catch, each built at 32 bits on every platform: ctypes aliases c_size_t to
    c_uint64 on a 64-bit process, so only building from the source with the width's own types tells them apart."""

    def test_a_pointer_sized_field_spelled_as_64_bits_moves_the_fields_after_it(self) -> None:
        self.assertEqual(BASIC_LIMITS[32], layout(basic_limits(ctypes.c_uint32, ctypes.c_uint32)))
        fields, size = layout(basic_limits(ctypes.c_uint32, ctypes.c_uint64))
        # The size is 48 either way, since the right layout pads 44 to 48: the offsets refuse it.
        self.assertEqual(BASIC_LIMITS[32][1], size)
        self.assertEqual((40, 4), fields["PriorityClass"])
        self.assertNotEqual(BASIC_LIMITS[32], (fields, size))

    def test_a_64_bit_counter_spelled_pointer_sized_shrinks_and_the_right_one_passes(self) -> None:
        self.assertEqual(EXTENDED_LIMITS[32], layout(extended_limits(ctypes.c_uint32, ctypes.c_uint64)))
        self.assertEqual(88, layout(extended_limits(ctypes.c_uint32, ctypes.c_uint32))[1])

    def test_a_trailing_pointer_spelled_as_64_bits_is_refused_by_its_size_alone(self) -> None:
        def tail(pointer: type[Any]) -> type[ctypes.Structure]:
            class Tail(ctypes.Structure):
                _fields_ = [("a", ctypes.c_int64), ("x", ctypes.c_uint32), ("y", ctypes.c_uint32), ("p", pointer)]

            return Tail

        expected = ({"a": (0, 8), "x": (8, 4), "y": (12, 4), "p": (16, 4)}, 24)
        self.assertEqual(expected, layout(tail(ctypes.c_uint32)))
        fields, size = layout(tail(ctypes.c_uint64))
        self.assertEqual((16, 24), (fields["p"][0], size))
        self.assertNotEqual(expected, (fields, size))

    def test_a_pointer_member_spelled_as_64_bits_in_a_union_is_refused_by_its_size_alone(self) -> None:
        def either(pointer: type[Any]) -> type[ctypes.Union]:
            class Either(ctypes.Union):
                _fields_ = [("p", pointer), ("q", ctypes.c_uint64)]

            return Either

        expected = ({"p": (0, 4), "q": (0, 8)}, 8)
        self.assertEqual(expected, layout(either(ctypes.c_uint32)))
        self.assertNotEqual(expected, layout(either(ctypes.c_uint64)))

    if sys.platform != "win32":

        def test_a_file_time_of_c_longs_is_refused_where_a_long_is_8_bytes(self) -> None:
            # wintypes.FILETIME's halves are DWORDs, C longs: 4 bytes on Windows, where c_long is c_uint32's class
            # and nothing can tell them apart, and 8 here, where the host-width pin refuses it.
            class LongFileTime(ctypes.Structure):
                _fields_ = [("dwLowDateTime", ctypes.c_ulong), ("dwHighDateTime", ctypes.c_ulong)]

            self.assertNotEqual(FILE_TIME, layout(LongFileTime))


class SentinelTests(unittest.TestCase):
    """The values a declared function fails or succeeds with, against Microsoft's, written here as literals."""

    def test_each_sentinel_is_windows_own_value(self) -> None:
        # (HANDLE)-1, every bit of a pointer set, at this process's width; a 32-bit 0xFFFFFFFF would miss a 64-bit
        # CreateFileW's failure.
        self.assertEqual((1 << (8 * struct.calcsize("P"))) - 1, ctypes_bindings.INVALID_HANDLE_VALUE)
        self.assertEqual(0xFFFFFFFF, ctypes_bindings.RESUME_FAILED)
        self.assertEqual(0, ctypes_bindings.WAIT_OBJECT_0)
        self.assertEqual(0, ctypes_bindings.ERROR_SUCCESS)
        self.assertEqual(259, ctypes_bindings.STILL_ACTIVE)


class DeclarationTests(unittest.TestCase):
    """Each loader declares every function its record holds, from a scripted library on every platform."""

    def assert_declared(self, record: object, library: SimpleNamespace) -> None:
        for name in record_fields(type(record)):
            function = getattr(record, name)
            if function is None:
                continue
            with self.subTest(function=name):
                self.assertIs(getattr(library, name), function)
                self.assert_declared_as_written(name, function)

    def assert_declared_as_written(self, name: str, function: Any) -> None:
        argtypes, restype = DECLARATIONS[name]
        self.assertEqual(argtypes, function.argtypes)
        self.assertIs(restype, function.restype)

    def test_the_table_holds_every_function_a_record_hands_out(self) -> None:
        records = (
            ctypes_bindings.Kernel32,
            ctypes_bindings.Ntdll,
            ctypes_bindings.Libc,
            ctypes_bindings.NoReplaceRename,
        )
        self.assertEqual(sorted(DECLARATIONS), sorted(name for record in records for name in record_fields(record)))

    def test_kernel32_declares_every_function_it_hands_out_and_is_loaded_once(self) -> None:
        library = declared_library(*KERNEL32)
        fake_windows(self, library)
        with mock.patch("ctypes.WinDLL", create=True, return_value=library) as load:
            record = ctypes_bindings.kernel32()
            self.assertIs(record, ctypes_bindings.kernel32())
        load.assert_called_once_with("kernel32", use_last_error=True)
        self.assertIsNotNone(record.IsWow64Process2)
        self.assert_declared(record, library)

    def test_a_windows_without_is_wow64_process2_leaves_that_function_none_and_the_rest_whole(self) -> None:
        library = declared_library(*(name for name in KERNEL32 if name != "IsWow64Process2"))
        fake_windows(self, library)
        record = ctypes_bindings.kernel32()
        self.assertIsNone(record.IsWow64Process2)
        self.assert_declared(record, library)

    def test_a_kernel32_without_another_function_is_an_os_error(self) -> None:
        fake_windows(self, declared_library(*(name for name in KERNEL32 if name != "PssWalkSnapshot")))
        with self.assertRaisesRegex(OSError, "PssWalkSnapshot"):
            ctypes_bindings.kernel32()

    def test_ntdll_declares_rtl_are_long_paths_enabled_and_one_without_it_is_an_os_error(self) -> None:
        library = declared_library("RtlAreLongPathsEnabled")
        fake_windows(self, library)
        self.assert_declared(ctypes_bindings.ntdll(), library)
        with (
            mock.patch("ctypes.WinDLL", create=True, return_value=declared_library()),
            self.assertRaises(OSError),
        ):
            ctypes_bindings.ntdll()

    def test_the_c_library_is_the_process_s_own_with_errno_kept_and_sysctlbyname_declared(self) -> None:
        library = declared_library("sysctlbyname")
        fake_platform(self, "darwin")
        with mock.patch("ctypes.CDLL", return_value=library) as load:
            self.assert_declared(ctypes_bindings.libc(), library)
        load.assert_called_once_with(None, use_errno=True)

    def test_a_char_buffer_is_zeroed_bytes_of_its_size_whose_value_ends_at_the_first_nul(self) -> None:
        buffer = ctypes_bindings.char_buffer(6)
        self.assertEqual((6, b"\0" * 6, b""), (len(buffer), buffer.raw, buffer.value))
        ctypes.memmove(buffer, b"15.2\0x", 6)
        self.assertEqual(b"15.2", buffer.value)

    def test_the_no_replace_rename_is_the_c_library_s_own_with_errno_kept_and_this_platform_s_function(self) -> None:
        for platform, name in (("darwin", "renamex_np"), ("linux", "renameat2")):
            with self.subTest(platform=platform):
                library = declared_library(name)
                fake_platform(self, platform)
                with mock.patch("ctypes.CDLL", return_value=library) as load:
                    record = ctypes_bindings.no_replace_rename()
                    self.assertIs(record, ctypes_bindings.no_replace_rename())
                load.assert_called_once_with(None, use_errno=True)
                self.assert_declared(record, library)
                self.assertEqual([name], [field for field in record_fields(type(record)) if getattr(record, field)])

    def test_a_c_library_without_this_platform_s_no_replace_rename_is_an_os_error(self) -> None:
        # An older glibc has no renameat2, and a library lacking renamex_np is refused alike.
        for platform, other in (("darwin", "renameat2"), ("linux", "renamex_np")):
            with self.subTest(platform=platform):
                fake_platform(self, platform)
                with (
                    mock.patch("ctypes.CDLL", return_value=declared_library(other)),
                    self.assertRaisesRegex(OSError, "lacks a function declared here"),
                ):
                    ctypes_bindings.no_replace_rename()

    def test_the_no_replace_rename_flags_are_the_c_libraries_values(self) -> None:
        # Pinned as literals from <stdio.h> on macOS, and <linux/fs.h> and <fcntl.h> on Linux.
        self.assertEqual(4, ctypes_bindings.RENAME_EXCL)
        self.assertEqual(1, ctypes_bindings.RENAME_NOREPLACE)
        self.assertEqual(-100, ctypes_bindings.AT_FDCWD)

    def test_each_loader_refuses_another_platform(self) -> None:
        for loader, other in (
            (ctypes_bindings.kernel32, "darwin"),
            (ctypes_bindings.ntdll, "linux"),
            (ctypes_bindings.libc, "win32"),
            (ctypes_bindings.no_replace_rename, "win32"),
        ):
            with self.subTest(loader=loader.__name__):
                fake_platform(self, other)
                with self.assertRaises(OSError):
                    loader()

    def test_every_function_has_one_convention_and_every_convention_a_function(self) -> None:
        conventions = [
            set(get_args(convention))
            for convention in (
                ctypes_bindings.LastErrorCall,
                ctypes_bindings.ReturnedCall,
                ctypes_bindings.ErrnoCall,
                ctypes_bindings.SilentCall,
            )
        ]
        self.assertTrue(all(conventions))
        self.assertEqual(sum(len(names) for names in conventions), len(set().union(*conventions)))
        functions = {
            *KERNEL32,
            *record_fields(ctypes_bindings.Ntdll),
            *record_fields(ctypes_bindings.Libc),
            *record_fields(ctypes_bindings.NoReplaceRename),
        }
        self.assertEqual(functions, set().union(*conventions))
        self.assertEqual(functions, set(ctypes_bindings.CONVENTIONS))

    if sys.platform == "win32":

        def test_the_real_kernel32_declares_every_function_it_hands_out(self) -> None:
            fake_platform(self, "win32")
            record = ctypes_bindings.kernel32()
            for name in KERNEL32:
                function = getattr(record, name)
                if function is not None:
                    with self.subTest(function=name):
                        self.assert_declared_as_written(name, function)

        def test_a_handle_above_the_range_of_a_c_int_passes_whole(self) -> None:
            fake_platform(self, "win32")
            # No such handle exists, so the call fails as Windows fails it rather than in ctypes' conversion.
            self.assertFalse(ctypes_bindings.kernel32().CloseHandle(2**40))
            self.assertNotEqual(0, ctypes_bindings.last_error("CloseHandle"))


class ErrorReaderTests(unittest.TestCase):
    """Each error is read through the reader of its function's own convention, on every platform."""

    @override
    def setUp(self) -> None:
        fake_windows(self)
        _patch(self, mock.patch.object(ctypes, "get_last_error", create=True, return_value=5))
        _patch(self, mock.patch.object(ctypes, "FormatError", create=True, side_effect=lambda code: f"Code {code}. "))

    def test_a_last_error_function_s_failure_names_it_and_the_error(self) -> None:
        self.assertEqual(5, ctypes_bindings.last_error("OpenProcess"))
        self.assertEqual("OpenProcess failed: Code 5. (Windows error 5)", str(ctypes_bindings.failure("OpenProcess")))
        self.assertEqual("Code 7. ", ctypes_bindings.error_text(7))

    def test_a_returned_error_function_s_failure_names_the_code_it_returned(self) -> None:
        self.assertEqual(
            "PssWalkSnapshot failed: Code 18. (Windows error 18)",
            str(ctypes_bindings.returned_failure("PssWalkSnapshot", 18)),
        )

    def test_errno_is_read_after_an_errno_function(self) -> None:
        for platform, call in (("darwin", "sysctlbyname"), ("darwin", "renamex_np"), ("linux", "renameat2")):
            with self.subTest(call=call), mock.patch.object(ctypes, "get_errno", return_value=2):
                fake_platform(self, platform)
                self.assertEqual(2, ctypes_bindings.errno_after(call))  # type: ignore[arg-type]  # each an ErrnoCall

    def test_errno_is_read_only_on_the_platform_of_the_functions_that_set_it(self) -> None:
        # Pinned as literals: sysctlbyname and renamex_np are macOS's, renameat2 Linux's.
        for call, others in (
            ("sysctlbyname", ("win32", "linux")),
            ("renamex_np", ("win32", "linux")),
            ("renameat2", ("win32", "darwin")),
        ):
            for other in others:
                with (
                    self.subTest(call=call, platform=other),
                    mock.patch.object(ctypes, "get_errno", return_value=2) as read,
                ):
                    fake_platform(self, other)
                    with self.assertRaises(OSError):
                        ctypes_bindings.errno_after(call)  # type: ignore[arg-type]  # each an ErrnoCall
                    read.assert_not_called()

    def test_a_reader_of_another_convention_or_an_undeclared_function_is_refused(self) -> None:
        for read in (
            lambda: ctypes_bindings.last_error("PssCaptureSnapshot"),  # type: ignore[arg-type]  # the refused form
            lambda: ctypes_bindings.failure("GetCurrentProcess"),  # type: ignore[arg-type]  # the refused form
            lambda: ctypes_bindings.returned_failure("OpenProcess", 5),  # type: ignore[arg-type]  # the refused form
            lambda: ctypes_bindings.errno_after("OpenProcess"),  # type: ignore[arg-type]  # the refused form
            lambda: ctypes_bindings.last_error("TerminateProcess"),  # type: ignore[arg-type]  # the refused form
        ):
            with self.assertRaises(ValueError):
                read()

    def test_a_windows_error_is_read_only_on_windows(self) -> None:
        fake_platform(self, "linux")
        for read in (
            lambda: ctypes_bindings.last_error("OpenProcess"),
            lambda: ctypes_bindings.error_text(5),
            lambda: ctypes_bindings.returned_failure("PssWalkSnapshot", 18),
        ):
            with self.assertRaises(OSError):
                read()
