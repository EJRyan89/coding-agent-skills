"""Regression tests for the one reader of a .NET solution's project list."""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dotnet_solution
from dotnet_solution import (
    SEARCH_SKIPPED_FOLDERS,
    FileRefused,
    FileTooLarge,
    decode_text,
    entry_key,
    is_solution,
    listed_projects,
    project_keys,
    project_path,
    read_bounded,
    read_listed_projects,
    read_text,
    refusal,
    same_path,
)
from test_folder_walk import link_folder, reached, recording, remove_link
from xml_reader import XmlRefused


def read_project_keys(solution: Path, tree: Path) -> set[str]:
    """The `project_keys` of the solution's own text, read as dotnet-format reads it, so a .slnx that cannot be read
    raises `XmlRefused` and a file `read_bounded` refuses `FileRefused`, never a solution that lists no project."""
    return project_keys(read_text(solution), solution, tree)


SLN = (
    "Microsoft Visual Studio Solution File, Format Version 12.00\r\n"
    'Project("{FAE04EC0-301F-11D3-BF4B-00C04F79EFBC}") = "Harbor.Web", "src\\Harbor.Web\\Harbor.Web.csproj", "{1}"\r\n'
    "EndProject\r\n"
    'Project("{2150E333-8FDC-42A3-9474-1A3956D46DE8}") = "Solution Items", "Solution Items", "{2}"\r\n'
    "EndProject\r\n"
    'Project("{FAE04EC0-301F-11D3-BF4B-00C04F79EFBC}") = "Harbor.Core", "src\\Harbor.Core\\Harbor.Core.csproj", '
    '"{3}"\r\n'
    "EndProject\r\n"
)
SLNX = (
    "<Solution>\n"
    '  <Folder Name="/src/">\n'
    '    <Project Path="src\\Harbor.Web\\Harbor.Web.csproj" />\n'
    '    <Project Path="src/Harbor.Core/Harbor.Core.csproj" />\n'
    "  </Folder>\n"
    "</Solution>\n"
)


class SearchSkippedFolderTests(unittest.TestCase):
    def test_a_dotnet_search_also_skips_the_packages_folder_a_restore_fills(self) -> None:
        self.assertEqual(
            {
                *(".git", ".hg", ".svn", "node_modules", ".venv", "venv", ".tox", ".nox", "__pycache__"),
                *("bin", "obj", ".vs", "packages"),
            },
            SEARCH_SKIPPED_FOLDERS,
        )


class SolutionReaderTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="dotnet-solution-"))
        self.addCleanup(self.remove_root)

    def remove_root(self) -> None:
        for path in sorted(self.root.rglob("*"), reverse=True):
            path.rmdir() if path.is_dir() else path.unlink()
        self.root.rmdir()

    def test_module_is_the_one_reader(self) -> None:
        self.assertEqual((".sln", ".slnx"), dotnet_solution.SOLUTION_SUFFIXES)

    def test_sln_lists_every_project_entry_as_written_solution_folders_included(self) -> None:
        solution = self.root / "Harbor.sln"
        solution.write_bytes(SLN.encode("utf-8-sig"))
        self.assertEqual(
            ["src\\Harbor.Web\\Harbor.Web.csproj", "Solution Items", "src\\Harbor.Core\\Harbor.Core.csproj"],
            read_listed_projects(solution),
        )
        # A caller that wants project files alone filters them: a solution folder has no path that exists.
        self.assertEqual(
            {
                same_path(self.root / "src/Harbor.Web/Harbor.Web.csproj"),
                same_path(self.root / "Solution Items"),
                same_path(self.root / "src/Harbor.Core/Harbor.Core.csproj"),
            },
            read_project_keys(solution, self.root),
        )

    def test_an_entry_outside_the_tree_is_keyed_by_its_text_listing_no_folder_outside(self) -> None:
        # A solution in the tree lists a project inside it, one outside it by `..`, and one through a folder link
        # that leads outside (a junction on Windows). Only the first is keyed as the file system compares it; the
        # others are keyed by their text, so the key's case probe lists nothing outside the tree.
        tree = self.root / "repo"
        (tree / "App").mkdir(parents=True)
        outside = self.root / "outside"
        (outside / "Other").mkdir(parents=True)
        link_folder(outside, tree / "Out")
        self.addCleanup(remove_link, tree / "Out")
        text = (
            'Project("{F}") = "App", "App\\App.csproj", "{1}"\r\nEndProject\r\n'
            'Project("{F}") = "Other", "..\\outside\\Other\\Other.csproj", "{2}"\r\nEndProject\r\n'
            'Project("{F}") = "Linked", "Out\\Other\\Other.csproj", "{3}"\r\nEndProject\r\n'
        )
        solution = tree / "App.sln"
        solution.write_text(text, encoding="utf-8")
        touched: list[tuple[str, bool]] = []
        with recording(touched):
            keys = read_project_keys(solution, tree)
        expected = {
            same_path(tree / "App" / "App.csproj"),
            str(outside / "Other" / "Other.csproj"),
            str(tree / "Out" / "Other" / "Other.csproj"),
        }
        self.assertEqual(expected, keys)
        self.assertEqual(keys, project_keys(text, solution, tree))
        self.assertEqual([], reached(touched, [tree / "Out"], outside))
        self.assertEqual(
            same_path(tree / "App" / "App.csproj"), entry_key(tree / "App" / ".." / "App" / "App.csproj", tree)
        )

    def test_utf16_sln_is_read(self) -> None:
        solution = self.root / "Harbor.sln"
        solution.write_bytes(b"\xff\xfe" + SLN.encode("utf-16-le"))
        self.assertEqual(3, len(read_listed_projects(solution)))
        self.assertTrue(read_text(solution).startswith("Microsoft Visual Studio"))

    def test_text_a_caller_read_itself_is_decoded_and_listed_as_the_file_is(self) -> None:
        self.assertEqual(SLN, decode_text(b"\xff\xfe" + SLN.encode("utf-16-le")))
        self.assertEqual(SLN, decode_text(SLN.encode("utf-8-sig")))
        self.assertEqual(SLN, decode_text(SLN.encode("utf-8")))
        solution = self.root / "Harbor.sln"
        solution.write_bytes(SLN.encode("utf-8"))
        self.assertEqual(read_listed_projects(solution), listed_projects(SLN, solution))
        self.assertEqual(
            ["src\\Harbor.Web\\Harbor.Web.csproj", "src/Harbor.Core/Harbor.Core.csproj"],
            listed_projects(SLNX, self.root / "Harbor.SLNX"),
        )
        with self.assertRaises(XmlRefused):
            listed_projects("<!DOCTYPE x>" + SLNX, self.root / "Harbor.slnx")

    def test_a_sln_line_breaks_only_where_dotnet_reads_one(self) -> None:
        # Text after a separator str.splitlines breaks at stays on its line for .NET's TextReader.ReadLine, so a project
        # line written after one on a line of another kind is no project line.
        for separator in ("\x0c", "\x85", "\u2028", "\u2029"):
            with self.subTest(separator=f"U+{ord(separator):04X}"):
                text = (
                    f"# note{separator}"
                    'Project("{F}") = "Fake", "fake\\Fake.csproj", "{9}"\r\n'
                    'Project("{F}") = "Real", "real\\Real.csproj", "{1}"\r\nEndProject\r\n'
                )
                self.assertEqual(["real\\Real.csproj"], listed_projects(text, self.root / "Harbor.sln"))

    def test_slnx_lists_each_project_element_path_in_any_folder(self) -> None:
        solution = self.root / "Harbor.slnx"
        solution.write_text(SLNX, encoding="utf-8")
        self.assertEqual(
            ["src\\Harbor.Web\\Harbor.Web.csproj", "src/Harbor.Core/Harbor.Core.csproj"],
            read_listed_projects(solution),
        )
        self.assertEqual(2, len(read_project_keys(solution, self.root)))

    def test_a_slnx_it_cannot_read_is_refused_and_an_empty_one_lists_nothing(self) -> None:
        solution = self.root / "Harbor.slnx"
        for text, reason in (
            ("<!DOCTYPE x>" + SLNX, "DOCTYPE"),
            (f'<Solution xmlns="{"u" * 201}" />', "declares an XML namespace longer than 200 characters"),
            ('<Solution><Project Path="a.csproj"></Solution>', ""),
        ):
            with self.subTest(reason=reason or "malformed"):
                solution.write_text(text, encoding="utf-8")
                for reader in (read_listed_projects, lambda path: read_project_keys(path, self.root)):
                    with self.assertRaises(XmlRefused) as refused:
                        reader(solution)
                    self.assertIn(reason, str(refused.exception))
        solution.write_text("<Solution />", encoding="utf-8")
        self.assertEqual(([], set()), (read_listed_projects(solution), read_project_keys(solution, self.root)))

    def test_is_solution_matches_either_suffix_in_any_case(self) -> None:
        self.assertTrue(is_solution(Path("Harbor.SLN")))
        self.assertTrue(is_solution(Path("Harbor.slnx")))
        self.assertFalse(is_solution(Path("Harbor.csproj")))

    def test_a_suffix_is_matched_as_dotnet_compares_it_never_folded_onto_ascii(self) -> None:
        # The long s is no s to .NET's ordinal comparison ignoring case, so neither name is a solution, and a .sln
        # whose suffix is spelled with it is read as a .sln, never parsed as a .slnx's XML.
        for name in ("Harbor.LONG_Sln", "Harbor.LONG_Slnx"):
            with self.subTest(name=name):
                self.assertFalse(is_solution(Path(name.replace("LONG_S", "\u017f"))))
        sln = 'Project("{FAE04EC0-301F-11D3-BF4B-00C04F79EFBC}") = "Harbor", "src\\Harbor.csproj", "{1}"\n'
        self.assertEqual(["src\\Harbor.csproj"], listed_projects(sln, self.root / "Harbor.\u017flnx"))

    def test_same_path_normalizes_separators_and_case_as_the_platform_does(self) -> None:
        self.assertEqual(same_path(Path("a/./b")), same_path(Path("a") / "b"))
        if os.name == "nt":
            self.assertEqual(same_path(Path("A/B")), same_path(Path("a\\b")))


class BoundedReadTests(unittest.TestCase):
    """Every read opens only a regular file and refuses one above the one bound, with the file and the reason."""

    @override
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="dotnet-solution-bound-"))
        self.addCleanup(self.remove_root)

    def remove_root(self) -> None:
        for path in sorted(self.root.rglob("*"), reverse=True):
            path.rmdir() if path.is_dir() and not path.is_symlink() else path.unlink()
        self.root.rmdir()

    def test_the_bound_is_the_documented_one(self) -> None:
        self.assertEqual(67108864, dotnet_solution.READ_LIMIT_BYTES)

    def test_a_regular_file_within_the_bound_is_read_and_one_above_it_is_refused(self) -> None:
        path = self.root / "Lib.csproj"
        path.write_bytes(b"x" * 16)
        too_large = "the file is larger than the reader's bound of 16 bytes, so it is not read"
        with mock.patch.object(dotnet_solution, "READ_LIMIT_BYTES", 16):
            self.assertEqual(b"x" * 16, read_bounded(path))
            self.assertEqual("x" * 16, read_text(path))
            path.write_bytes(b"x" * 17)
            for reader in (read_bounded, read_text):
                with self.subTest(reader=reader.__name__), self.assertRaises(FileRefused) as refused:
                    reader(path)
                self.assertEqual((path, too_large), (refused.exception.path, refused.exception.reason))
                self.assertEqual(f"{path} cannot be read: {too_large}", str(refused.exception))
            # A file whose size the system understates, as a growing file's or a special file's, is cut at the bound.
            small = os.stat_result((stat.S_IFREG | 0o644, 0, 0, 1, 0, 0, 1, 0, 0, 0))
            with mock.patch.object(Path, "stat", return_value=small), self.assertRaises(FileRefused) as refused:
                read_bounded(path)
            self.assertEqual(too_large, refused.exception.reason)

    def test_a_caller_s_own_bound_is_read_to_one_byte_past_it_and_refused_as_too_large(self) -> None:
        path = self.root / "Lib.csproj"
        path.write_bytes(b"x" * 64)
        too_large = "the file is larger than the reader's bound of 16 bytes, so it is not read"
        self.assertEqual(b"x" * 64, read_bounded(path))
        with self.assertRaises(FileTooLarge) as refused:
            read_bounded(path, maximum_bytes=16)
        too_large_refusal = refused.exception
        self.assertEqual(
            (path, too_large, None), (too_large_refusal.path, too_large_refusal.reason, too_large_refusal.error)
        )
        path.write_bytes(b"x" * 16)
        self.assertEqual(b"x" * 16, read_bounded(path, maximum_bytes=16))
        # A file whose status understates it, as one that grew after it, is read to one byte past the caller's bound.
        path.write_bytes(b"x" * 64)
        small = os.stat_result((stat.S_IFREG | 0o644, 0, 0, 1, 0, 0, 1, 0, 0, 0))
        real_open = Path.open
        sizes: list[int] = []

        def opened(self: Path, *arguments: Any, **options: Any) -> Any:
            stream = real_open(self, *arguments, **options)
            real_read = stream.read

            def read(size: int = -1) -> bytes:
                data: bytes = real_read(size)
                sizes.append(len(data))
                return data

            stream.read = read
            return stream

        with (
            mock.patch.object(Path, "stat", return_value=small),
            mock.patch.object(Path, "open", opened),
            self.assertRaises(FileTooLarge),
        ):
            read_bounded(path, maximum_bytes=16)
        self.assertEqual([17], sizes)

    def test_the_size_refusal_is_a_file_refused_every_existing_catch_takes_and_the_others_are_not(self) -> None:
        path = self.root / "Lib.csproj"
        path.write_bytes(b"x" * 17)
        caught: FileRefused | None = None
        try:
            read_bounded(path, maximum_bytes=16)
        except FileRefused as refused:
            caught = refused
        assert caught is not None
        self.assertIsInstance(caught, FileTooLarge)
        self.assertEqual(f"{path} cannot be read: {caught.reason}", str(caught))
        # A refusal for any other reason is not one, so a caller that maps the size refusal maps nothing else.
        for other in (self.root, self.root / "Missing.sln"):
            with self.subTest(path=other.name), self.assertRaises(FileRefused) as refused_other:
                read_bounded(other, maximum_bytes=16)
            self.assertNotIsInstance(refused_other.exception, FileTooLarge)

    def test_a_folder_a_missing_file_and_a_device_are_refused_as_an_os_error(self) -> None:
        refusals = [
            (self.root, "not a regular file, so the reader does not open it"),
            (self.root / "Missing.sln", None),
        ]
        # A device is made where the platform makes one; the refusal never opens it, so /dev/zero cannot hold the run.
        if Path("/dev/zero").exists():
            (self.root / "Zero.sln").symlink_to("/dev/zero")
            refusals.append((self.root / "Zero.sln", "not a regular file, so the reader does not open it"))
        # A caller that reports a file it cannot read, as an OSError, reports a refused one the same way.
        self.assertTrue(issubclass(FileRefused, OSError))
        for path, reason in refusals:
            with self.subTest(path=path.name), self.assertRaises(FileRefused) as refused:
                read_text(path)
            self.assertEqual(path, refused.exception.path)
            if reason is not None:
                self.assertEqual(reason, refused.exception.reason)

    def test_a_refusal_the_system_gave_keeps_its_error_and_prints_as_before(self) -> None:
        # The error lets a caller that reads a file another process replaces tell a name hidden for a moment from
        # any other refusal; the message and the suppressed context are as they were, so no printed line moves.
        missing = self.root / "Missing.sln"
        with self.assertRaises(FileRefused) as refused:
            read_bounded(missing)
        error = refused.exception.error
        self.assertIsInstance(error, FileNotFoundError)
        assert error is not None
        self.assertEqual(f"{missing} cannot be read: {error.strerror}", str(refused.exception))
        self.assertEqual(error.strerror, refused.exception.reason)
        self.assertIsNone(refused.exception.__cause__)
        self.assertTrue(refused.exception.__suppress_context__)
        # A refusal of the reader's own, such as of a folder, holds no error of the system's.
        with self.assertRaises(FileRefused) as folder:
            read_bounded(self.root)
        self.assertIsNone(folder.exception.error)

    def test_a_system_refusal_with_no_strerror_is_named_by_its_message(self) -> None:
        held = self.root / "Held.sln"
        held.write_text("", encoding="utf-8")
        error = OSError("the reason the open gave")
        with mock.patch.object(Path, "open", side_effect=error), self.assertRaises(FileRefused) as refused:
            read_bounded(held)
        self.assertEqual("the reason the open gave", refused.exception.reason)
        self.assertIs(error, refused.exception.error)

    def test_a_solution_above_the_bound_is_refused_never_read_as_one_that_lists_no_project(self) -> None:
        for name, text in (("Harbor.sln", SLN), ("Harbor.slnx", SLNX)):
            solution = self.root / name
            solution.write_text(text, encoding="utf-8")
            with mock.patch.object(dotnet_solution, "READ_LIMIT_BYTES", 8):
                for reader in (read_listed_projects, lambda path: read_project_keys(path, self.root)):
                    with self.subTest(solution=name, reader=reader.__name__), self.assertRaises(FileRefused) as refused:
                        reader(solution)
                    self.assertIn("larger than the reader's bound of 8 bytes", refused.exception.reason)


class NamedPathTests(unittest.TestCase):
    """The lexical rule for a path a solution or project names, which both .NET skills apply."""

    @override
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="dotnet-solution-paths-")).resolve()
        self.addCleanup(self.root.rmdir)

    def test_a_named_path_is_made_absolute_and_judged_without_reaching_the_file_system(self) -> None:
        tree = self.root / "repo"
        project_dir = tree / "App"
        written = {
            "..\\Lib\\Lib.csproj": None,
            "Inner/../Inner.csproj": None,
            "..\\..\\outside\\Outside.csproj": "outside the examined tree",
            "..\\..\\repo-sibling\\Sibling.csproj": "outside the examined tree",
            "\\\\example.invalid\\share\\x.csproj": "network share",
            "//example.invalid/share/x.csproj": "network share",
            "\\\\?\\C:\\x\\x.csproj": "device",
            "CON": "reserved device as a segment",
            # Windows makes this one `\\.\NUL` as it makes the path absolute, refused as a device form; elsewhere the
            # segment is refused.
            "sub\\NUL": "device",
            "nul.csproj": "reserved device as a segment",
            "aux .txt\\x.csproj": "reserved device as a segment",
            "..\\Lpt1\\x.csproj": "reserved device as a segment",
            # A device name before a colon opens the device too; Windows may make a last `CON:` segment `\\.\CON`.
            "CON:": "device",
            "sub\\NUL:stream\\x.csproj": "reserved device as a segment",
            "COM1:.csproj": "reserved device as a segment",
            "console\\Console.csproj": None,
            "Com10.csproj": None,
        }
        with mock.patch.object(Path, "stat", side_effect=AssertionError("reached the file system")):
            for text, reason in written.items():
                with self.subTest(written=text):
                    refused = refusal(project_path(project_dir, text), tree)
                    if reason is None:
                        self.assertIsNone(refused)
                    else:
                        self.assertIn(reason, refused or "")
            for text in ("CON", "nul.csproj", "..\\Lpt1\\x.csproj"):
                with self.subTest(exact=text):
                    self.assertEqual(
                        "the path names a reserved device as a segment, which the reader does not open",
                        refusal(project_path(project_dir, text), tree),
                    )
            for text in ("sub\\NUL:stream\\x.csproj", "COM1:.csproj"):
                with self.subTest(exact=text):
                    self.assertEqual(
                        "the path names a reserved device as a segment, which the reader does not open",
                        refusal(project_path(project_dir, text), tree),
                    )
            # A local device form is refused on every platform: as a device where it names one, else as a share.
            self.assertIsNotNone(refusal(project_path(project_dir, "\\\\.\\pipe\\x.csproj"), tree))
        self.assertEqual(tree / "Lib" / "Lib.csproj", project_path(project_dir, "..\\Lib\\Lib.csproj"))

    def test_a_reserved_name_above_the_tree_is_not_judged_and_one_below_it_is(self) -> None:
        # Built lexically, so Windows, which cannot make a folder named `con`, judges the same path Linux would.
        for above in ("con", "NUL:"):
            tree = self.root / above / "repo"
            project_dir = tree / "App"
            with (
                self.subTest(above=above),
                mock.patch.object(Path, "stat", side_effect=AssertionError("reached the file system")),
            ):
                self.assertIsNone(refusal(project_path(project_dir, "..\\Lib\\Lib.csproj"), tree))
                self.assertIsNone(refusal(project_path(project_dir, "App.csproj"), tree))
                self.assertEqual(
                    "the path names a reserved device as a segment, which the reader does not open",
                    refusal(project_path(project_dir, "..\\Aux\\Aux.csproj"), tree),
                )
