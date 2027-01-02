from __future__ import annotations

import ast
import contextlib
import dataclasses
import errno
import functools
import io
import os
import re
import stat
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast, override
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import analyzer_config
import atomic_file
import csharp_layout as layout
import dotnet_format_targets as targets
import dotnet_solution
import tree_reader
from flat_text import flat_text
from test_dotnet_format_targets import link_folder, recording_reaches, remove_link
from test_folder_walk import reached
from test_permission_denial import makes_file_links
from tree_reader import TreeReader

# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = unittest.skipUnless(makes_file_links(), "Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "LINKABLE leaves out a test that makes a symbolic link where "
    "test_permission_denial.makes_file_links finds that Windows withholds the privilege it needs",
}

LINKED_FILE = "the file is a symbolic link or junction, which the script does not write through"
READ_ONLY_FILE = "the file is read-only; make it writable to fix it"
OUTSIDE_THROUGH_LINK = "its links cannot be followed inside the repository root: "


def linked_folder(name: str) -> str:
    return f"its folder {name} is a symbolic link or junction, which the script does not write through"


def link_directory(target: Path, link: Path) -> None:
    """A real link to a directory: a junction on Windows, which needs no privilege, else a symbolic link."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def outside_directory(test: unittest.TestCase) -> Path:
    """A throwaway directory beside the test's repository root, outside it."""
    directory = tempfile.TemporaryDirectory()
    test.addCleanup(directory.cleanup)
    return Path(directory.name).resolve()


@contextlib.contextmanager
def recording_paths(*methods: str) -> Iterator[list[str]]:
    """Record each path the named `Path` methods are called on, while they still do what they do."""
    touched: list[str] = []

    def recording(original: Callable[..., object]) -> Callable[..., object]:
        def record(path: Path, *arguments: object) -> object:
            touched.append(str(path))
            return original(path, *arguments)

        return record

    with contextlib.ExitStack() as stack:
        for method in methods:
            stack.enter_context(mock.patch.object(Path, method, recording(getattr(Path, method))))
        yield touched


GLOBAL_CONFIG_FILE = "it is a global analyzer config, where a [*.cs] section applies to no file"
CHANGED_SINCE_READ = "it changed after this run read it, so it is left as it now is"


@contextlib.contextmanager
def during_the_first_write(change: Callable[[], object]) -> Iterator[None]:
    """Make `change` once, as another program would, while the run writes its first file's copy to disk."""
    synced = os.fsync
    pending = [change]

    def sync(descriptor: int) -> None:
        while pending:
            pending.pop()()
        synced(descriptor)

    with mock.patch.object(os, "fsync", side_effect=sync):
        yield
    assert not pending, "the run wrote no file, so the change was never made"


def source(*lines: str) -> str:
    return "\n".join(lines) + "\n"


def rules(text: str) -> list[tuple[int, str]]:
    """(one-based line, rule) for each violation."""
    return [(violation.line + 1, violation.rule) for violation in layout.check_text(text)]


# Every kind of literal and comment, each containing braces, quotes, and directive-like lines that are not code.
TRICKY = source(
    "class C",  # 1
    "{",  # 2
    "    #region Literals",  # 3
    "",  # 4
    "    void M()",  # 5
    "    {",  # 6
    '        var a = "{ \\" }";',  # 7
    '        var b = @"{ "" }',  # 8
    "#endregion",  # 9  inside a verbatim string
    '";',  # 10
    '        var c = $"{{ {d["k"]:N2} }} {(x ? "}" : "{")}";',
    '        var e = $@"{{ {f} ',  # 12
    '#endregion }}";',  # 13 inside an interpolated verbatim string
    '        var g = """',  # 14
    "            { #endregion",  # 15
    '            "" }',  # 16
    '            """;',  # 17
    '        var h = $$"""{{{i}}} { }""";',  # 18
    "        char j = '{', k = '\\'', l = '\"';",  # 19
    "        /* {",  # 20
    "#endregion",  # 21 inside a block comment
    "        */ // }",  # 22
    "        var m = global::System.Math.PI;",  # 23
    '        var n = $"{global::System.Math.PI}";',  # 24
    "    }",  # 25
    "",  # 26
    "    #endregion",  # 27
    "}",  # 28
)


class LexerTests(unittest.TestCase):
    def test_literals_and_comments_hide_braces_and_directives(self) -> None:
        scan = layout.Lexer(TRICKY).lex()
        directives = [(event.line + 1, event.name) for event in scan.events if event.kind == "directive"]
        braces = [(event.line + 1, event.kind) for event in scan.events if event.kind != "directive"]
        self.assertEqual([(3, "region"), (27, "endregion")], directives)
        self.assertEqual([(2, "open"), (6, "open"), (25, "close"), (28, "close")], braces)
        self.assertEqual({9, 10, 13, 15, 16, 17, 21, 22}, {line + 1 for line in scan.continuation})
        self.assertEqual([], rules(TRICKY))

    def test_multi_dollar_raw_strings_open_holes_only_at_their_brace_count(self) -> None:
        text = source('var s = $$$"""{{ {{{x}}} }}""";', "{")
        self.assertEqual([(1, "open")], [(event.line, event.kind) for event in layout.Lexer(text).lex().events])


# Where Lexer.code stopped, its line, its events as (kind, line, name), and its continuation lines.
Lexed = tuple[int, int, list[tuple[str, int, str]], list[int]]


def lexed(text: str, hole: int = 0) -> Lexed:
    """Lexer.code run directly from the start of text: where it stopped, its line, its events, its continuations."""
    lexer = layout.Lexer(text)
    lexer.code(hole=hole)
    events = [(event.kind, event.line, event.name) for event in lexer.scan.events]
    return lexer.i, lexer.line, events, sorted(lexer.scan.continuation)


class CodeTests(unittest.TestCase):
    """Lexer.code called directly, for each arm, with where it stops and every event and continuation it records."""

    def test_a_directive_counts_only_at_the_start_of_a_line(self) -> None:
        lexer = layout.Lexer("x\n#region")
        lexer.i = 1
        lexer.code(hole=0)
        self.assertEqual([("directive", 1, "region")], [(e.kind, e.line, e.name) for e in lexer.scan.events])
        lexer = layout.Lexer("x#region")
        lexer.i = 1
        lexer.code(hole=0)
        self.assertEqual([], lexer.scan.events)


class RuleTests(unittest.TestCase):
    def test_endregion_must_close_in_the_scope_its_region_opened(self) -> None:
        text = source(
            "class C",  # 1
            "{",  # 2
            "    #region Outer",  # 3
            "",  # 4
            "    void A()",  # 5
            "    {",  # 6
            "    #endregion",  # 7  deeper than its #region
            "",  # 8
            "        #region Inner",  # 9
            "    }",  # 10
            "",  # 11
            "    void B()",  # 12
            "    {",  # 13
            "        #endregion",  # 14 same depth as #region Inner, but another method
            "    }",  # 15
            "    #region Last",  # 16
            "",  # 17
            "    int f;",  # 18
            "}",  # 19
            "#endregion",  # 20 shallower than its #region
        )
        found = [(violation.line + 1, violation.rule, violation.severity) for violation in layout.check_text(text)]
        self.assertEqual(
            [(7, "region-scope", "error"), (14, "region-scope", "error"), (20, "region-scope", "error")], found
        )
        self.assertIn("(line 9)", layout.check_text(text)[1].message)

    def test_conditional_branches_do_not_double_count_braces(self) -> None:
        text = source(
            "#region All",
            "#if NET48",
            "class C : Base {",
            "#else",
            "class C {",
            "#endif",
            "    int f;",
            "}",
            "",
            "#endregion",
        )
        self.assertEqual([], rules(text))

    def test_endregion_description_and_spacing_rules(self) -> None:
        text = source(
            "class C",  # 1
            "{",  # 2
            "    #region A",  # 3
            "",  # 4
            "    int a;",  # 5
            "",  # 6
            "    #endregion A",  # 7  description, and no blank line before #region B
            "    #region B",  # 8
            "",  # 9
            "    int b;",  # 10
            "",  # 11
            "    #endregion",  # 12 two blank lines before #region C
            "",  # 13
            "",  # 14
            "    #region C",  # 15
            "",  # 16
            "    #region Nested",  # 17
            "",  # 18
            "    int c;",  # 19
            "",  # 20
            "    #endregion",  # 21 directly before another #endregion: allowed
            "    #endregion // done",  # 22 description, and a blank line before the closing brace
            "",  # 23
            "}",  # 24
        )
        self.assertEqual(
            [
                (7, "endregion-description"),
                (7, "region-spacing"),
                (12, "region-spacing"),
                (22, "endregion-brace-spacing"),
                (22, "endregion-description"),
            ],
            rules(text),
        )
        fixed, applied = layout.fix_text(text)
        self.assertEqual(5, len(applied))
        self.assertEqual([], rules(fixed))
        self.assertEqual(
            source(
                "class C",
                "{",
                "    #region A",
                "",
                "    int a;",
                "",
                "    #endregion",
                "",
                "    #region B",
                "",
                "    int b;",
                "",
                "    #endregion",
                "",
                "    #region C",
                "",
                "    #region Nested",
                "",
                "    int c;",
                "",
                "    #endregion",
                "    #endregion",
                "}",
            ),
            fixed,
        )
        self.assertEqual((fixed, []), layout.fix_text(fixed))

    def test_endregion_at_end_of_file_without_newline(self) -> None:
        text = "#region A\nclass C { }\n\n#endregion trailing"
        fixed, applied = layout.fix_text(text)
        self.assertEqual("#region A\nclass C { }\n\n#endregion", fixed)
        self.assertEqual(["endregion-description"], [violation.rule for violation in applied])


class FileTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()

    def main(self, *arguments: str) -> tuple[int, list[list[str]]]:
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            status = layout.main(list(arguments))
        self.assertEqual("", errors.getvalue())
        return status, [line.split("\t") for line in output.getvalue().splitlines()]

    def file_list(self, *names: str) -> Path:
        path = self.root / "files.txt"
        path.write_text("".join(f"{name}\0" for name in names), encoding="utf-8")
        return path

    def test_a_repo_root_given_through_a_link_is_resolved_and_the_reader_bound_to_its_target(self) -> None:
        # The --repo-root the user names is resolved before any tree is bound, so a link to the repository (a junction
        # on Windows) is followed once, and every reader is bound to the repository the link leads to.
        (self.root / "Good.cs").write_bytes(b"class A\n{\n}\n")
        file_list = self.file_list("Good.cs")
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        link = Path(holder.name).resolve() / "Repo"
        link_folder(self.root, link)
        self.addCleanup(remove_link, link)
        trees: list[Path] = []

        class Recording(TreeReader):
            def __init__(self, tree: Path) -> None:
                super().__init__(tree)
                trees.append(self.tree)

        with mock.patch.object(layout, "TreeReader", Recording), mock.patch.object(targets, "TreeReader", Recording):
            status, lines = self.main("check", "--repo-root", str(link), "--file-list", str(file_list))
        self.assertEqual((0, [["SUMMARY", "0", "0", "-"]]), (status, lines))
        self.assertTrue(trees)
        self.assertEqual({self.root}, set(trees))

    def test_check_and_fix_preserve_bom_crlf_and_legacy_encoding(self) -> None:
        crlf = self.root / "Src" / "With Space.cs"
        crlf.parent.mkdir()
        crlf_text = "class C\r\n{\r\n    #region A\r\n\r\n    int a;\r\n\r\n    #endregion A\r\n\r\n}\r\n"
        crlf.write_bytes(b"\xef\xbb\xbf" + crlf_text.encode("utf-8"))
        legacy = self.root / "Legacy.cs"
        legacy.write_bytes("// caf\xe9\n#region A\n\n#endregion\n#region B\n\n#endregion\n".encode("cp1252"))
        clean = self.root / "Clean.cs"
        clean.write_bytes(b"class D { }\n")
        file_list = self.root / "files.txt"
        file_list.write_text("Src/With Space.cs\0Legacy.cs\0Clean.cs\0", encoding="utf-8")

        status, lines = self.main("check", "--repo-root", str(self.root), "--file-list", str(file_list))
        self.assertEqual(1, status, "violations are findings")
        self.assertEqual(
            [
                [
                    "VIOLATION",
                    "Src/With Space.cs",
                    "7",
                    "warning",
                    "endregion-brace-spacing",
                    "expected no blank lines between #endregion and the closing brace, found 1",
                ],
                [
                    "VIOLATION",
                    "Src/With Space.cs",
                    "7",
                    "warning",
                    "endregion-description",
                    "#endregion must not have a description; remove the trailing text",
                ],
                [
                    "VIOLATION",
                    "Legacy.cs",
                    "4",
                    "warning",
                    "region-spacing",
                    "expected exactly 1 blank line between #endregion and the next #region, found 0",
                ],
                ["SUMMARY", "3", "2", "endregion-brace-spacing,endregion-description,region-spacing"],
            ],
            lines,
        )

        status, lines = self.main("check", "--repo-root", str(self.root), "--file-list", str(file_list), "--fix")
        self.assertEqual(0, status, "every violation was fixed")
        self.assertEqual(
            [
                ["FIXED", "Src/With Space.cs", "7", "endregion-brace-spacing"],
                ["FIXED", "Src/With Space.cs", "7", "endregion-description"],
                ["FIXED", "Legacy.cs", "4", "region-spacing"],
                ["SUMMARY", "0", "0", "-"],
            ],
            lines,
        )
        self.assertEqual(
            b"\xef\xbb\xbf" + b"class C\r\n{\r\n    #region A\r\n\r\n    int a;\r\n\r\n    #endregion\r\n}\r\n",
            crlf.read_bytes(),
        )
        self.assertEqual(
            "// caf\xe9\n#region A\n\n#endregion\n\n#region B\n\n#endregion\n".encode("cp1252"), legacy.read_bytes()
        )
        self.assertEqual(b"class D { }\n", clean.read_bytes())

    def test_scope_violations_are_reported_but_not_fixed(self) -> None:
        path = self.root / "Scope.cs"
        original = b"class C\n{\n    #region A\n\n    void M()\n    {\n    #endregion\n    }\n}\n"
        path.write_bytes(original)
        file_list = self.root / "files.txt"
        file_list.write_text("Scope.cs\0", encoding="utf-8")
        status, lines = self.main("check", "--repo-root", str(self.root), "--file-list", str(file_list), "--fix")
        self.assertEqual(1, status, "a violation --fix cannot fix remains")
        self.assertEqual(["VIOLATION", "Scope.cs", "7", "error", "region-scope"], lines[0][:5])
        self.assertEqual(["SUMMARY", "1", "1", "region-scope"], lines[1])
        self.assertEqual(original, path.read_bytes())

    def test_a_clean_check_exits_0(self) -> None:
        (self.root / "Clean.cs").write_bytes(b"class C\n{\n    #region A\n\n    int a;\n\n    #endregion\n}\n")
        for extra in ((), ("--fix",)):
            with self.subTest(extra=extra):
                status, lines = self.main(
                    "check", "--repo-root", str(self.root), "--file-list", str(self.file_list("Clean.cs")), *extra
                )
                self.assertEqual((0, [["SUMMARY", "0", "0", "-"]]), (status, lines))

    def test_a_file_whose_byte_order_mark_does_not_fit_its_bytes_is_unreadable_and_the_rest_are_checked(self) -> None:
        # An editor saving one Windows-1252 character into a UTF-8 file with a byte order mark leaves this behind.
        bad = b'\xef\xbb\xbfclass A { string s = "\xff"; }\n'
        odd = b"\xff\xfe" + "class B { }\n".encode("utf-16-le") + b"\x00"
        (self.root / "Bad.cs").write_bytes(bad)
        (self.root / "Odd.cs").write_bytes(odd)
        (self.root / "Good.cs").write_bytes(b"#region R\n\n#endregion R\n")
        file_list = self.file_list("Good.cs", "Bad.cs", "Odd.cs")
        status, lines = self.main("check", "--repo-root", str(self.root), "--file-list", str(file_list))
        self.assertEqual(1, status)
        self.assertEqual(
            [
                [
                    "UNREADABLE",
                    "Bad.cs",
                    "it starts with a UTF-8 byte order mark, but byte 25 is not UTF-8 text (invalid start byte)",
                ],
                [
                    "UNREADABLE",
                    "Odd.cs",
                    "it starts with a UTF-16-LE byte order mark, but byte 26 is not UTF-16-LE text (truncated data)",
                ],
                ["VIOLATION", "Good.cs", "3", "warning", "endregion-description"],
                ["SUMMARY", "1", "1", "endregion-description"],
            ],
            [fields[:5] for fields in lines],
        )
        status, lines = self.main("check", "--repo-root", str(self.root), "--file-list", str(file_list), "--fix")
        self.assertEqual(1, status, "an unreadable file is never clean")
        self.assertEqual(["UNREADABLE", "UNREADABLE", "FIXED", "SUMMARY"], [fields[0] for fields in lines])
        self.assertEqual(["SUMMARY", "0", "0", "-"], lines[-1])
        self.assertEqual((bad, odd), ((self.root / "Bad.cs").read_bytes(), (self.root / "Odd.cs").read_bytes()))
        self.assertEqual(b"#region R\n\n#endregion\n", (self.root / "Good.cs").read_bytes())

    def test_a_file_that_cannot_be_read_is_unreadable_with_the_reason(self) -> None:
        path = self.root / "With Space.cs"
        path.write_bytes(b"class A {}\n")
        with (
            mock.patch.object(Path, "open", side_effect=PermissionError(13, "Permission denied")),
            self.assertRaises(layout.Unreadable) as raised,
        ):
            layout.read_source(TreeReader(self.root), path)
        self.assertEqual("it cannot be read: Permission denied", str(raised.exception))

    def test_a_listed_file_that_cannot_be_read_is_unreadable_and_the_rest_are_checked_as_the_docstring_says(
        self,
    ) -> None:
        # The module docstring names a file the script cannot read among the UNREADABLE ones, and the run goes on.
        doc = " ".join((layout.__doc__ or "").split())
        self.assertIn("`UNREADABLE <file> <reason>` per listed file it cannot read", doc)
        self.assertIn("a listed file it cannot read is UNREADABLE instead, and the run goes on", doc)
        held = self.root / "Held.cs"
        held.write_bytes(b"class A {}\n")
        (self.root / "Good.cs").write_bytes(b"#region R\n\n#endregion R\n")
        file_list = self.file_list("Held.cs", "Good.cs")
        path_open = Path.open

        def locked(path: Path, *arguments: Any, **options: Any) -> Any:
            if path == held:
                raise PermissionError(errno.EACCES, "The process cannot access the file")
            return path_open(path, *arguments, **options)

        with mock.patch.object(Path, "open", autospec=True, side_effect=locked):
            status, lines = self.main("check", "--repo-root", str(self.root), "--file-list", str(file_list))
        self.assertEqual(1, status)
        self.assertEqual(
            [
                ["UNREADABLE", "Held.cs", "it cannot be read: The process cannot access the file"],
                ["VIOLATION", "Good.cs", "3", "warning", "endregion-description"],
                ["SUMMARY", "1", "1", "endregion-description"],
            ],
            [fields[:5] for fields in lines],
        )

    def test_a_listed_file_that_does_not_exist_fails_before_any_check_or_fix(self) -> None:
        fixable = self.root / "Fixable.cs"
        original = b"#region A\n\n#endregion A\n"
        fixable.write_bytes(original)
        file_list = self.file_list("Fixable.cs", "Gone/Missing.cs")
        for extra in ((), ("--fix",)):
            with self.subTest(extra=extra):
                status, lines = self.main("check", "--repo-root", str(self.root), "--file-list", str(file_list), *extra)
                self.assertEqual((1, [[f"FAILED {self.root / 'Gone' / 'Missing.cs'} does not exist"]]), (status, lines))
                self.assertEqual(original, fixable.read_bytes())

    @unittest.skipIf(sys.platform == "win32", "a link loop, which test_path_containment reads there for every caller")
    def test_a_repository_root_that_is_a_symbolic_link_loop_refuses_each_entry_with_the_reason(self) -> None:
        # Each entry's first name cannot be examined below the loop, so the entry is refused with the system's reason,
        # never read.
        loop = self.root / "loop"
        loop.symlink_to(loop)
        file_list = self.file_list("File.cs")
        reason = f"its links cannot be followed inside the repository root: {os.strerror(errno.ELOOP)}"
        status, lines = self.main("check", "--repo-root", str(loop), "--file-list", str(file_list))
        self.assertEqual((1, [["REFUSED", "File.cs", reason], ["SUMMARY", "0", "0", "-"]]), (status, lines))

    def test_an_unreadable_file_list_fails(self) -> None:
        missing = self.root / "absent.txt"
        status, lines = self.main("check", "--repo-root", str(self.root), "--file-list", str(missing))
        self.assertEqual(1, status)
        self.assertEqual(1, len(lines))
        self.assertTrue(lines[0][0].startswith("FAILED [Errno 2] "), lines)
        self.assertIn("absent.txt", lines[0][0])

        undecodable = self.root / "files.txt"
        undecodable.write_bytes(b"caf\xe9.cs\0")
        for command in (("check",), ("config",)):
            with self.subTest(command=command[0]):
                status, lines = self.main(*command, "--repo-root", str(self.root), "--file-list", str(undecodable))
                self.assertEqual((1, [[f"FAILED {undecodable} is not UTF-8 text"]]), (status, lines))

    def test_an_empty_file_list_fails_as_the_formatter_does(self) -> None:
        empty = self.root / "files.txt"
        empty.write_text("", encoding="utf-8")
        for command in (("check",), ("config",)):
            with self.subTest(command=command[0]):
                status, lines = self.main(*command, "--repo-root", str(self.root), "--file-list", str(empty))
                self.assertEqual((1, [[f"FAILED {empty} lists no files"]]), (status, lines))

    def test_a_fix_whose_write_fails_part_way_leaves_the_file_as_it_was(self) -> None:
        fixable = self.root / "Fixable.cs"
        original = b"\xef\xbb\xbf#region A\n\n#endregion A\n"
        fixable.write_bytes(original)
        file_list = self.file_list("Fixable.cs")
        write = os.write
        full = OSError(28, "No space left on device")

        def part_way(descriptor: int, data: bytes | memoryview) -> int:
            write(descriptor, bytes(data[:4]))
            raise full

        with mock.patch.object(os, "write", side_effect=part_way):
            status, lines = self.main("check", "--repo-root", str(self.root), "--file-list", str(file_list), "--fix")
        self.assertEqual((1, [["FAILED [Errno 28] No space left on device"]]), (status, lines))
        self.assertEqual(original, fixable.read_bytes())
        self.assertEqual(["Fixable.cs", "files.txt"], sorted(path.name for path in self.root.iterdir()))

    def read_only(self, path: Path) -> None:
        path.chmod(stat.S_IREAD)
        self.addCleanup(path.chmod, stat.S_IREAD | stat.S_IWRITE)

    def test_fix_refuses_each_read_only_file_wherever_it_is_listed_and_fixes_the_rest(self) -> None:
        names = ("A.cs", "B.cs", "C.cs")
        original, fixed = b"#region A\n\n#endregion A\n", b"#region A\n\n#endregion\n"
        for read_only in ({"A.cs"}, {"B.cs"}, {"C.cs"}, {"A.cs", "C.cs"}, set(names)):
            with self.subTest(read_only=sorted(read_only)):
                for name in names:
                    path = self.root / name
                    if path.exists():
                        path.chmod(stat.S_IREAD | stat.S_IWRITE)
                    path.write_bytes(original)
                    if name in read_only:
                        self.read_only(path)
                file_list = self.file_list(*names)
                status, lines = self.main(
                    "check", "--repo-root", str(self.root), "--file-list", str(file_list), "--fix"
                )
                self.assertEqual(1, status, "the violations a refused file keeps remain")
                self.assertEqual(
                    [
                        *(["REFUSED", name, READ_ONLY_FILE] for name in names if name in read_only),
                        *(["FIXED", name, "3", "endregion-description"] for name in names if name not in read_only),
                        *(["VIOLATION", name, "3", "warning", "endregion-description"] for name in sorted(read_only)),
                        ["SUMMARY", str(len(read_only)), str(len(read_only)), "endregion-description"],
                    ],
                    [line[:5] if line[0] == "VIOLATION" else line for line in lines],
                )
                for name in names:
                    expected = original if name in read_only else fixed
                    self.assertEqual(expected, (self.root / name).read_bytes(), name)
                self.assertEqual(["A.cs", "B.cs", "C.cs", "files.txt"], sorted(p.name for p in self.root.iterdir()))

    def test_a_read_only_file_with_nothing_to_fix_is_checked_and_not_refused(self) -> None:
        clean = self.root / "Clean.cs"
        clean.write_bytes(b"#region A\n#endregion\n")
        self.read_only(clean)
        status, lines = self.main(
            "check", "--repo-root", str(self.root), "--file-list", str(self.file_list("Clean.cs")), "--fix"
        )
        self.assertEqual((0, [["SUMMARY", "0", "0", "-"]]), (status, lines))

    def test_a_write_that_fails_after_the_checks_ends_the_fix_with_the_earlier_fixes_written(self) -> None:
        names = ("A.cs", "B.cs", "C.cs")
        original = b"#region A\n\n#endregion A\n"
        for name in names:
            (self.root / name).write_bytes(original)
        replace = atomic_file.replace_bytes
        full = OSError(28, "No space left on device")

        def failing_on_b(path: Path, data: bytes, *, mode: int, check: Callable[[], object]) -> None:
            if path.name == "B.cs":
                raise full
            replace(path, data, mode=mode, check=check)

        with mock.patch.object(layout, "replace_bytes", side_effect=failing_on_b):
            status, lines = self.main(
                "check", "--repo-root", str(self.root), "--file-list", str(self.file_list(*names)), "--fix"
            )
        self.assertEqual(
            (1, [["FIXED", "A.cs", "3", "endregion-description"], ["FAILED [Errno 28] No space left on device"]]),
            (status, lines),
        )
        self.assertEqual(b"#region A\n\n#endregion\n", (self.root / "A.cs").read_bytes())
        self.assertEqual(original, (self.root / "B.cs").read_bytes())
        self.assertEqual(original, (self.root / "C.cs").read_bytes())

    def test_a_fix_keeps_what_another_program_saved_after_the_file_was_read(self) -> None:
        original, fixed = b"#region A\n\n#endregion A\n", b"#region A\n\n#endregion\n"
        saved = original + b"// saved by the IDE\n"
        names = ("A.cs", "B.cs", "C.cs")
        # The first file changes while its own copy is ready, and the second while the one before it is written.
        for victim, fixes in (("A.cs", ("B.cs", "C.cs")), ("B.cs", ("A.cs", "C.cs"))):
            with self.subTest(victim=victim):
                for name in names:
                    (self.root / name).write_bytes(original)
                changed = self.root / victim
                with during_the_first_write(functools.partial(changed.write_bytes, saved)):
                    status, lines = self.main(
                        "check", "--repo-root", str(self.root), "--file-list", str(self.file_list(*names)), "--fix"
                    )
                self.assertEqual(1, status, "a file left unfixed is a finding")
                expected = [
                    ["REFUSED", name, CHANGED_SINCE_READ]
                    if name == victim
                    else ["FIXED", name, "3", "endregion-description"]
                    for name in names
                ]
                self.assertEqual([*expected, ["SUMMARY", "0", "0", "-"]], lines)
                self.assertEqual(saved, changed.read_bytes())
                self.assertEqual([fixed, fixed], [(self.root / name).read_bytes() for name in fixes])
                self.assertEqual([*names, "files.txt"], sorted(path.name for path in self.root.iterdir()))

    def test_a_changed_file_is_given_no_violation_read_before_the_change(self) -> None:
        # The region closes outside the class, which no fix moves, so what was read still holds a violation.
        for name in ("A.cs", "B.cs"):
            (self.root / name).write_bytes(b"class A\n{\n#region A\n}\n#endregion A\n")
        with during_the_first_write(functools.partial((self.root / "B.cs").write_bytes, b"class B;\n")):
            status, lines = self.main(
                "check", "--repo-root", str(self.root), "--file-list", str(self.file_list("A.cs", "B.cs")), "--fix"
            )
        self.assertEqual(1, status)
        self.assertIn(["REFUSED", "B.cs", CHANGED_SINCE_READ], lines)
        self.assertEqual([["VIOLATION", "A.cs"]], [line[:2] for line in lines if line[0] == "VIOLATION"])
        self.assertEqual(["SUMMARY", "1", "1", "region-scope"], lines[-1])

    def test_a_fix_never_brings_back_a_file_removed_after_it_was_read(self) -> None:
        for name in ("A.cs", "B.cs"):
            (self.root / name).write_bytes(b"#region A\n\n#endregion A\n")
        with during_the_first_write((self.root / "B.cs").unlink):
            status, lines = self.main(
                "check", "--repo-root", str(self.root), "--file-list", str(self.file_list("A.cs", "B.cs")), "--fix"
            )
        self.assertEqual((1, ["REFUSED", "B.cs", CHANGED_SINCE_READ]), (status, lines[1]))
        self.assertEqual(["A.cs", "files.txt"], sorted(path.name for path in self.root.iterdir()))

    def test_a_fix_over_the_same_bytes_saved_again_is_written(self) -> None:
        original = b"#region A\n\n#endregion A\n"
        for name in ("A.cs", "B.cs"):
            (self.root / name).write_bytes(original)

        def save_again() -> None:
            (self.root / "B.cs").write_bytes(original)
            os.utime(self.root / "B.cs", (1, 1))

        with during_the_first_write(save_again):
            status, lines = self.main(
                "check", "--repo-root", str(self.root), "--file-list", str(self.file_list("A.cs", "B.cs")), "--fix"
            )
        self.assertEqual((0, ["FIXED", "FIXED", "SUMMARY"]), (status, [line[0] for line in lines]))
        self.assertEqual(b"#region A\n\n#endregion\n", (self.root / "B.cs").read_bytes())

    def test_a_folder_in_the_place_of_a_file_read_before_ends_the_fix_and_is_kept(self) -> None:
        for name in ("A.cs", "B.cs", "C.cs"):
            (self.root / name).write_bytes(b"#region A\n\n#endregion A\n")
        folder = self.root / "B.cs"

        def replace_with_a_folder() -> None:
            folder.unlink()
            folder.mkdir()
            (folder / "kept.txt").write_bytes(b"kept")

        with during_the_first_write(replace_with_a_folder):
            status, lines = self.main(
                "check",
                "--repo-root",
                str(self.root),
                "--file-list",
                str(self.file_list("A.cs", "B.cs", "C.cs")),
                "--fix",
            )
        self.assertEqual((1, ["FIXED", "A.cs"]), (status, lines[0][:2]))
        self.assertEqual(2, len(lines))
        self.assertTrue(lines[1][0].startswith(f"FAILED {folder} "), lines[1])
        self.assertEqual(b"kept", (folder / "kept.txt").read_bytes())
        self.assertEqual(b"#region A\n\n#endregion A\n", (self.root / "C.cs").read_bytes())

    @LINKABLE
    def test_a_link_in_the_place_of_a_file_read_before_is_kept_and_never_written_through(self) -> None:
        original = b"#region A\n\n#endregion A\n"
        outside = outside_directory(self)
        for place in (self.root, outside):
            for holds in (original, b"// another file\n"):
                with self.subTest(outside=place == outside, same_bytes=holds == original):
                    target = place / "Target.cs"
                    target.write_bytes(holds)
                    link = self.root / "B.cs"
                    link.unlink(missing_ok=True)
                    for name in ("A.cs", "B.cs"):
                        (self.root / name).write_bytes(original)

                    def replace_with_a_link(link: Path = link, target: Path = target) -> None:
                        link.unlink()
                        link.symlink_to(target)

                    with during_the_first_write(replace_with_a_link):
                        status, lines = self.main(
                            "check",
                            "--repo-root",
                            str(self.root),
                            "--file-list",
                            str(self.file_list("A.cs", "B.cs")),
                            "--fix",
                        )
                    self.assertEqual((1, ["REFUSED", "B.cs", CHANGED_SINCE_READ]), (status, lines[1]))
                    self.assertTrue(link.is_symlink())
                    self.assertEqual(holds, target.read_bytes())

    def test_a_file_another_process_holds_as_it_is_compared_is_waited_for(self) -> None:
        # Windows refuses an open of a file another process holds without sharing it, for a moment.
        fixable = self.root / "Fixable.cs"
        fixable.write_bytes(b"#region A\n\n#endregion A\n")
        contents = tree_reader.TreeReader.contents
        denied = PermissionError(13, "Permission denied")
        reads: list[Path] = []

        def held_at_the_second_read(reader: tree_reader.TreeReader, path: Path) -> bytes:
            reads.append(path)
            if len(reads) == 2:
                raise dotnet_solution.FileRefused(path, "Permission denied", denied)
            return contents(reader, path)

        with (
            mock.patch.object(tree_reader.TreeReader, "contents", held_at_the_second_read),
            mock.patch.object(atomic_file, "REFUSAL_WAITS", (0.0,)),
        ):
            status, lines = self.main(
                "check", "--repo-root", str(self.root), "--file-list", str(self.file_list("Fixable.cs")), "--fix"
            )
        self.assertEqual((0, "FIXED", 3), (status, lines[0][0], len(reads)))

    def test_a_fix_keeps_a_lone_surrogate_a_file_with_a_byte_order_mark_holds(self) -> None:
        # The bytes ED A0 80 encode U+D800, which only surrogatepass reads and writes back.
        fixable = self.root / "Fixable.cs"
        fixable.write_bytes(b"\xef\xbb\xbf// \xed\xa0\x80\n#region A\n\n#endregion A\n")
        status, lines = self.main(
            "check", "--repo-root", str(self.root), "--file-list", str(self.file_list("Fixable.cs")), "--fix"
        )
        self.assertEqual((0, "FIXED"), (status, lines[0][0]))
        self.assertEqual(b"\xef\xbb\xbf// \xed\xa0\x80\n#region A\n\n#endregion\n", fixable.read_bytes())

    def test_a_fix_keeps_the_file_permissions(self) -> None:
        fixable = self.root / "Fixable.cs"
        fixable.write_bytes(b"#region A\n\n#endregion A\n")
        fixable.chmod(0o640)
        before = stat.S_IMODE(fixable.stat().st_mode)
        status, lines = self.main(
            "check", "--repo-root", str(self.root), "--file-list", str(self.file_list("Fixable.cs")), "--fix"
        )
        self.assertEqual((0, "FIXED"), (status, lines[0][0]))
        self.assertEqual(b"#region A\n\n#endregion\n", fixable.read_bytes())
        self.assertEqual(before, stat.S_IMODE(fixable.stat().st_mode))

    def test_fix_never_writes_a_file_that_is_or_lies_below_a_link(self) -> None:
        original = b"#region A\n\n#endregion A\n"
        for name in ("Linked.cs", "Linked/Inner.cs", "Fixable.cs"):
            (self.root / name).parent.mkdir(exist_ok=True)
            (self.root / name).write_bytes(original)
        file_list = self.file_list("Linked.cs", "Linked/Inner.cs", "Fixable.cs")
        # Links stand in through the stubbed test on every platform; the real-link test below makes one.
        with mock.patch.object(
            tree_reader, "is_link_or_junction", side_effect=lambda path: path.name in {"Linked.cs", "Linked"}
        ):
            status, lines = self.main("check", "--repo-root", str(self.root), "--file-list", str(file_list), "--fix")
        self.assertEqual(1, status, "the violations a refused file keeps remain")
        self.assertEqual(
            [
                ["REFUSED", "Linked.cs", LINKED_FILE],
                ["REFUSED", "Linked/Inner.cs", linked_folder("Linked")],
                ["FIXED", "Fixable.cs", "3", "endregion-description"],
                ["VIOLATION", "Linked.cs", "3", "warning", "endregion-description"],
                ["VIOLATION", "Linked/Inner.cs", "3", "warning", "endregion-description"],
                ["SUMMARY", "2", "2", "endregion-description"],
            ],
            [line[:5] if line[0] == "VIOLATION" else line for line in lines],
        )
        self.assertEqual(original, (self.root / "Linked.cs").read_bytes())
        self.assertEqual(original, (self.root / "Linked" / "Inner.cs").read_bytes())
        self.assertEqual(b"#region A\n\n#endregion\n", (self.root / "Fixable.cs").read_bytes())

    def test_check_without_fix_reads_through_a_link_and_never_asks(self) -> None:
        (self.root / "Linked.cs").write_bytes(b"#region A\n\n#endregion A\n")
        with mock.patch.object(tree_reader, "is_link_or_junction", side_effect=AssertionError("asked without --fix")):
            status, lines = self.main(
                "check", "--repo-root", str(self.root), "--file-list", str(self.file_list("Linked.cs"))
            )
        self.assertEqual((1, ["VIOLATION", "SUMMARY"]), (status, [line[0] for line in lines]))

    def test_fix_never_writes_through_a_real_link(self) -> None:
        real = self.root / "Real"
        real.mkdir()
        original = b"#region A\n\n#endregion A\n"
        (real / "Target.cs").write_bytes(original)
        link_directory(real, self.root / "Linked")
        self.refuses_to_fix("Linked/Target.cs", linked_folder("Linked"))
        self.assertEqual(original, (real / "Target.cs").read_bytes())

    @LINKABLE
    def test_fix_never_writes_through_a_link_to_a_file(self) -> None:
        original = b"#region A\n\n#endregion A\n"
        target = self.root / "Target.cs"
        target.write_bytes(original)
        (self.root / "File.cs").symlink_to(target)
        self.refuses_to_fix("File.cs", LINKED_FILE)
        self.assertEqual(original, target.read_bytes())

    def refuses_to_fix(self, name: str, reason: str) -> None:
        """`check --fix` of `name` alone refuses it for `reason` and fixes nothing."""
        status, lines = self.main(
            "check", "--repo-root", str(self.root), "--file-list", str(self.file_list(name)), "--fix"
        )
        self.assertEqual(1, status)
        self.assertEqual([["REFUSED", name, reason]], [line for line in lines if line[0] == "REFUSED"])
        self.assertNotIn("FIXED", [line[0] for line in lines])

    def check_never_leaving_the_root(self, entry: str, outside: Path, reason: str) -> None:
        """Check, then fix, a list holding `entry`, which names a fixable file in `outside`, and an in-root fixable
        file: the entry is refused before anything opens a path outside the root, and the in-root file is fixed."""
        original = b"#region A\n\n#endregion A\n"
        (outside / "Outside.cs").write_bytes(original)
        inside = self.root / "Inside.cs"
        file_list = self.file_list(entry, "Inside.cs")
        root = dotnet_solution.same_path(self.root)
        for extra, verdict in (((), "VIOLATION"), (("--fix",), "FIXED")):
            with self.subTest(entry=entry, extra=extra):
                inside.write_bytes(original)
                with recording_paths("is_file", "read_bytes", "write_bytes") as touched:
                    status, lines = self.main(
                        "check", "--repo-root", str(self.root), "--file-list", str(file_list), *extra
                    )
                self.assertEqual(1, status, "a refused entry is a finding, since its file went unchecked")
                self.assertEqual(["REFUSED", entry], lines[0][:2])
                self.assertTrue(lines[0][2].startswith(reason), lines[0])
                self.assertEqual([verdict, "Inside.cs"], lines[1][:2])
                self.assertNotIn(entry, [line[1] for line in lines[1:] if len(line) > 1])
                self.assertEqual(
                    [],
                    [path for path in touched if not Path(dotnet_solution.same_path(Path(path))).is_relative_to(root)],
                )
                self.assertEqual(original, (outside / "Outside.cs").read_bytes())
        self.assertEqual(b"#region A\n\n#endregion\n", inside.read_bytes())

    def test_an_entry_whose_dot_dot_segments_leave_the_root_is_refused_unread(self) -> None:
        outside = outside_directory(self)
        entry = f"../{outside.name}/Outside.cs"
        self.check_never_leaving_the_root(entry, outside, "the path is outside the examined tree")

    def test_an_absolute_entry_outside_the_root_is_refused_unread(self) -> None:
        outside = outside_directory(self)
        self.check_never_leaving_the_root(
            (outside / "Outside.cs").as_posix(), outside, "the path is outside the examined tree"
        )

    def test_an_entry_a_link_leads_outside_the_root_is_refused_unread(self) -> None:
        outside = outside_directory(self)
        link_directory(outside, self.root / "Linked")
        self.check_never_leaving_the_root("Linked/Outside.cs", outside, OUTSIDE_THROUGH_LINK)

    def test_a_path_whose_link_state_cannot_be_read_is_not_written(self) -> None:
        (self.root / "Fixable.cs").write_bytes(b"#region A\n\n#endregion A\n")
        denied = PermissionError(13, "Permission denied")
        with mock.patch.object(tree_reader, "is_link_or_junction", side_effect=denied):
            status, lines = self.main(
                "check", "--repo-root", str(self.root), "--file-list", str(self.file_list("Fixable.cs")), "--fix"
            )
        self.assertEqual(1, status)
        self.assertEqual(["REFUSED", "Fixable.cs", "Fixable.cs cannot be examined: Permission denied"], lines[0])
        self.assertEqual(b"#region A\n\n#endregion A\n", (self.root / "Fixable.cs").read_bytes())


SDK_PROJECT = '<Project Sdk="Microsoft.NET.Sdk"></Project>\n'


def stat_failing_at(target: Path) -> contextlib.ExitStack:
    """A stat of `target` alone fails, as on a path the script may not examine, and every presence predicate answers
    False for it, as Python 3.14 and later do there, so a predicate left on the path reads it as absent."""
    real_stat, real_os_stat = Path.stat, os.stat

    def stat(path: Path, *args: Any, **kwargs: Any) -> os.stat_result:
        if path == target:
            raise PermissionError(errno.EACCES, "Access is denied", str(path))
        return real_stat(path, *args, **kwargs)

    def os_stat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if Path(path) == target:
            raise PermissionError(errno.EACCES, "Access is denied", str(path))
        return real_os_stat(path, *args, **kwargs)

    stack = contextlib.ExitStack()
    stack.enter_context(mock.patch.object(Path, "stat", stat))
    stack.enter_context(mock.patch.object(os, "stat", os_stat))
    for name in ("exists", "is_file", "is_dir"):
        real = getattr(Path, name)
        stack.enter_context(
            mock.patch.object(
                Path, name, lambda path, *a, real=real, **k: False if path == target else real(path, *a, **k)
            )
        )
    for name in ("exists", "lexists", "isfile", "isdir"):
        real = getattr(os.path, name)
        stack.enter_context(
            mock.patch.object(os.path, name, lambda path, real=real: False if Path(path) == target else real(path))
        )
    return stack


class ConfigTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        (self.root / "src" / "App").mkdir(parents=True)
        (self.root / "src" / "App" / "App.csproj").write_text(SDK_PROJECT, encoding="utf-8")
        self.file_list = self.root / "files.txt"
        self.changed("src/App/Program.cs")

    def changed(self, *names: str) -> None:
        self.file_list.write_text("".join(f"{name}\0" for name in names), encoding="utf-8")

    def run_config(self, *extra: str) -> tuple[int, dict[str, list[list[str]]]]:
        output, errors = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            status = layout.main(["config", "--repo-root", str(self.root), "--file-list", str(self.file_list), *extra])
        self.assertEqual("", errors.getvalue())
        grouped: dict[str, list[list[str]]] = {}
        for line in output.getvalue().splitlines():
            kind, *fields = line.split("\t")
            grouped.setdefault(kind, []).append(fields)
        return status, grouped

    def config(self, *extra: str) -> dict[str, list[list[str]]]:
        """The output grouped by kind, after checking that only a missing setting left unapplied exits 1."""
        status, grouped = self.run_config(*extra)
        unapplied = "--apply" not in extra and any(state == "missing" for _, _, state in grouped["SETTING"])
        self.assertEqual(1 if unapplied else 0, status)
        return grouped

    def states(self, grouped: dict[str, list[list[str]]]) -> dict[str, str]:
        return {key: state for key, _, state in grouped["SETTING"]}

    def test_a_missing_setting_is_a_finding_until_applied_and_the_rest_are_not(self) -> None:
        status, grouped = self.run_config()
        self.assertEqual(1, status)
        self.assertEqual(7, len(grouped["SETTING"]))
        status, grouped = self.run_config("--apply")
        self.assertEqual((0, 7), (status, len(grouped["ADDED"])))
        status, grouped = self.run_config()
        self.assertEqual((0, ["SETTING"]), (status, list(grouped)), "the package is msbuild_packages.py's to report")
        editorconfig = self.root / ".editorconfig"
        editorconfig.write_text(editorconfig.read_text(encoding="utf-8").replace("= true", "= false"), encoding="utf-8")
        status, grouped = self.run_config()
        self.assertEqual(0, status, "another value is the repository's choice")
        self.assertIn(["insert_final_newline", "true", "other:false"], grouped["SETTING"])

    def test_an_editorconfig_the_apply_adds_is_readable_by_everyone_and_writable_by_its_owner(self) -> None:
        with mock.patch("csharp_layout.replace_bytes", wraps=atomic_file.replace_bytes) as replace:
            status, grouped = self.run_config("--apply")
        self.assertEqual(0, status, grouped)
        self.assertEqual([0o644], [call.kwargs["mode"] for call in replace.call_args_list])
        self.assertTrue((self.root / ".editorconfig").is_file())

    def test_an_unwritable_editorconfig_fails_after_reporting(self) -> None:
        denied = PermissionError(13, "Permission denied", ".editorconfig")
        with mock.patch.object(tempfile, "mkstemp", side_effect=denied):
            status, grouped = self.run_config("--apply")
        self.assertEqual(1, status)
        self.assertEqual("FAILED [Errno 13] Permission denied: '.editorconfig'", list(grouped)[-1])
        self.assertFalse((self.root / ".editorconfig").exists())
        self.assertEqual(7, len(grouped["SETTING"]))
        self.assertNotIn("ADDED", grouped)

    def test_reports_missing_configuration_and_adds_only_editorconfig_settings(self) -> None:
        grouped = self.config()
        self.assertEqual({key: "missing" for key, _ in layout.SETTINGS}, self.states(grouped))
        self.assertNotIn("ADDED", grouped)
        self.assertFalse((self.root / ".editorconfig").exists())

        grouped = self.config("--apply")
        self.assertEqual([[".editorconfig", key, value] for key, value in layout.SETTINGS], grouped["ADDED"])
        self.assertEqual(
            "[*.cs]\n" + "".join(f"{key} = {value}\n" for key, value in layout.SETTINGS),
            (self.root / ".editorconfig").read_text(encoding="utf-8"),
        )
        grouped = self.config("--apply")
        self.assertEqual({key: "present" for key, _ in layout.SETTINGS}, self.states(grouped))
        self.assertNotIn("ADDED", grouped)

    def test_respects_existing_values_sections_and_root_files(self) -> None:
        (self.root / ".editorconfig").write_text(
            "[*.cs]\ndotnet_diagnostic.RCS0002.severity = warning\n", encoding="utf-8"
        )
        nested = self.root / "src" / ".editorconfig"
        nested.write_bytes(
            b"\xef\xbb\xbf# comment\r\nroot = true\r\n\r\n[*]\r\ninsert_final_newline = false\r\n\r\n"
            b"[*.{cs,vb}]\r\ndotnet_diagnostic.RCS0041.severity = error\r\n\r\n"
            b"[*.vb]\r\ndotnet_diagnostic.RCS0010.severity = warning\r\n\r\n"
            b"[tests/**.cs]\r\ndotnet_diagnostic.RCS0012.severity = warning"
        )
        states = self.states(self.config())
        self.assertEqual("other:false", states["insert_final_newline"])
        self.assertEqual("present", states["dotnet_diagnostic.RCS0041.severity"])
        self.assertEqual("missing", states["dotnet_diagnostic.RCS0010.severity"])
        self.assertEqual("missing", states["dotnet_diagnostic.RCS0012.severity"])
        self.assertEqual("missing", states["dotnet_diagnostic.RCS0002.severity"])  # above root = true

        added = self.config("--apply")["ADDED"]
        self.assertEqual({"src/.editorconfig"}, {target for target, _, _ in added})
        self.assertNotIn("insert_final_newline", {key for _, key, _ in added})
        content = nested.read_bytes()
        self.assertTrue(content.startswith(b"\xef\xbb\xbf# comment\r\n"))
        self.assertTrue(
            content.startswith(
                b"\xef\xbb\xbf# comment\r\nroot = "
                b"true\r\n\r\n[*.cs]\r\ndotnet_diagnostic.RCS0010.severity = warning\r\n"
            ),
            "the added section comes first, so the existing sections still override it",
        )
        self.assertTrue(content.endswith(b"[tests/**.cs]\r\ndotnet_diagnostic.RCS0012.severity = warning"))
        self.assertNotIn(b"\n", content.replace(b"\r\n", b""))
        states = self.states(self.config())
        self.assertEqual("other:false", states["insert_final_newline"])
        self.assertEqual({"present"}, {state for key, state in states.items() if key != "insert_final_newline"})

    def test_path_specific_choices_are_judged_per_changed_file_and_never_overridden(self) -> None:
        editorconfig = self.root / ".editorconfig"
        editorconfig.write_text(
            "root = true\n\n[src/**.cs]\ndotnet_diagnostic.RCS0041.severity = none\n", encoding="utf-8"
        )
        key = "dotnet_diagnostic.RCS0041.severity"
        self.assertEqual("other:none", self.states(self.config())[key])
        self.assertNotIn(key, {added for _, added, _ in self.config("--apply").get("ADDED", [])})

        editorconfig.write_text(
            "root = true\n\n[src/**.cs]\ndotnet_diagnostic.RCS0041.severity = none\n", encoding="utf-8"
        )
        self.changed("src/App/Program.cs", "tools/Build.cs")
        self.assertEqual("missing", self.states(self.config())[key])
        self.config("--apply")
        configs = layout.AnalyzerConfigs(self.root)
        self.assertEqual("none", configs.settings(self.root / "src/App/Program.cs")[key.casefold()])
        self.assertEqual("warning", configs.settings(self.root / "tools/Build.cs")[key.casefold()])
        self.assertTrue(editorconfig.read_text(encoding="utf-8").startswith("root = true\n\n[*.cs]\n"))

    def severity(self, rule: str, *extra: str) -> str:
        return self.states(self.config(*extra))[f"dotnet_diagnostic.{rule}.severity"]

    def added(self, *extra: str) -> list[list[str]]:
        return self.config("--apply", *extra).get("ADDED", [])

    def test_a_globalconfig_severity_is_read_and_apply_never_overrides_it(self) -> None:
        for text in ("is_global = true\n", "# no is_global: the name makes it global\n"):
            with self.subTest(text=text):
                (self.root / ".globalconfig").write_text(
                    f"{text}dotnet_diagnostic.RCS0063.severity = none\n", encoding="utf-8"
                )
                self.assertEqual("other:none", self.severity("RCS0063"))
                added = self.added()
                self.assertEqual(6, len(added))
                self.assertNotIn("dotnet_diagnostic.RCS0063.severity", {key for _, key, _ in added})
                self.assertEqual("other:none", self.severity("RCS0063"))
                (self.root / ".editorconfig").unlink()

    def test_an_editorconfig_value_wins_over_a_global_configs(self) -> None:
        (self.root / ".globalconfig").write_text("dotnet_diagnostic.RCS0063.severity = none\n", encoding="utf-8")
        (self.root / ".editorconfig").write_text(
            "[*.cs]\ndotnet_diagnostic.RCS0063.severity = warning\n", encoding="utf-8"
        )
        self.assertEqual("present", self.severity("RCS0063"))

    def test_only_the_nearest_globalconfig_at_or_above_the_project_folder_is_read(self) -> None:
        (self.root / ".globalconfig").write_text("dotnet_diagnostic.RCS0063.severity = none\n", encoding="utf-8")
        (self.root / "src" / ".globalconfig").write_text(
            "dotnet_diagnostic.RCS0063.severity = error\n", encoding="utf-8"
        )
        self.assertEqual("present", self.severity("RCS0063"), "the nearer file is the one the SDK adds")
        (self.root / "src" / ".globalconfig").unlink()
        (self.root / "src" / "App" / "Sub").mkdir()
        (self.root / "src" / "App" / "Sub" / ".globalconfig").write_text(
            "dotnet_diagnostic.RCS0041.severity = none\n", encoding="utf-8"
        )
        self.changed("src/App/Sub/Code.cs")
        self.assertEqual("other:none", self.severity("RCS0063"))
        self.assertEqual("missing", self.severity("RCS0041"), "the SDK looks from the project's folder up")

        repository = self.root / "repository"
        (repository / "src").mkdir(parents=True)
        (repository / "src" / "App.csproj").write_text(SDK_PROJECT, encoding="utf-8")
        self.assertEqual({}, layout.AnalyzerConfigs(repository).settings(repository / "src" / "Program.cs"))

    def test_the_higher_global_level_wins_and_one_level_set_twice_is_unset(self) -> None:
        (self.root / ".globalconfig").write_text("dotnet_diagnostic.RCS0063.severity = warning\n", encoding="utf-8")
        inner = self.root / "src" / "App" / ".editorconfig"
        cases = (
            ("global_level = 200\n", "other:none"),
            ("global_level = 100\n", "missing"),
            ("", "present"),
            ("global_level = 99\n", "present"),
            ("global_level = high\n", "present"),
            # The compiler reads the level with .NET's int.TryParse, which takes a sign and ASCII digits alone, within
            # a 32-bit integer; any other spelling sets no level, so the file keeps its default of 0.
            ("global_level = +200\n", "other:none"),
            ("global_level = 0200\n", "other:none"),
            ("global_level = -5\n", "present"),
            ("global_level = 2_00\n", "present"),
            ("global_level = ٢٠٠\n", "present"),
            ("global_level = 2147483647\n", "other:none"),
            ("global_level = 2147483648\n", "present"),
            ("global_level = 2e2\n", "present"),
            ("global_level = 2 00\n", "present"),
        )
        for level, state in cases:
            with self.subTest(level=level):
                inner.write_text(
                    f"is_global = true\n{level}dotnet_diagnostic.RCS0063.severity = none\n", encoding="utf-8"
                )
                self.assertEqual(state, self.severity("RCS0063"))
        added = self.added()
        self.assertEqual({".editorconfig"}, {target for target, _, _ in added}, "a global file is no chain member")
        self.assertTrue(inner.read_text(encoding="utf-8").startswith("is_global = true\n"))

    def test_a_negative_global_level_is_read_with_its_sign_down_to_the_32_bit_floor(self) -> None:
        # The inner global file sets no level, so it is at 0, and wins only over a .globalconfig whose level is read as
        # below 0: a reader that drops the sign reads -200 as 200, and one past the floor keeps the default 100.
        inner = self.root / "src" / "App" / ".editorconfig"
        inner.write_text("is_global = true\ndotnet_diagnostic.RCS0063.severity = none\n", encoding="utf-8")
        cases = (
            ("global_level = -200\n", "other:none"),
            ("global_level = -2147483648\n", "other:none"),
            ("global_level = -2147483649\n", "present"),
            ("global_level = 1\n", "present"),
        )
        for level, state in cases:
            with self.subTest(level=level):
                (self.root / ".globalconfig").write_text(
                    f"{level}dotnet_diagnostic.RCS0063.severity = warning\n", encoding="utf-8"
                )
                self.assertEqual(state, self.severity("RCS0063"))

    def test_keys_and_values_are_lowered_as_the_compiler_lowers_them_never_case_folded(self) -> None:
        # The compiler lowers a key one character for one, so a key spelled with a long s, which Unicode case folding
        # reads as s, names another setting; ASCII case alone is ignored, in keys and in the values compared.
        editorconfig = self.root / ".editorconfig"
        cases = (
            ("DOTNET_DIAGNOSTIC.RCS0063.SEVERITY = WARNING\n", "present"),
            ("dotnet_diagno\u017ftic.RCS0063.severity = warning\n", "missing"),
            ("dotnet_diagnostic.RCS0063.severity = \u017fuggestion\n", "other:\u017fuggestion"),
            # A dotted capital I lowers to i, as the compiler special-cases it, so this key names the setting.
            ("dotnet_d\u0130agnostic.RCS0063.severity = warning\n", "present"),
            # Another capital beyond ASCII lowers one for one, so the value is read as its lowercase.
            ("dotnet_diagnostic.RCS0063.severity = \u00c9rror\n", "other:\u00e9rror"),
            # A character beyond the 16-bit range is two surrogates to .NET, which it does not lower.
            ("dotnet_diagnostic.RCS0063.severity = \U00010400x\n", "other:\U00010400x"),
        )
        for line, state in cases:
            with self.subTest(line=line):
                editorconfig.write_text(f"root = true\n\n[*.cs]\n{line}", encoding="utf-8")
                self.assertEqual(state, self.severity("RCS0063"))

    def test_a_character_is_lowered_one_for_one_as_the_compiler_lowers_it(self) -> None:
        # Python's lowercase of a dotted capital I is two characters; the compiler's is i. A character whose Python
        # lowercase is several characters otherwise stays itself, and so does one beyond the 16-bit range.
        cases = (
            ("\u0130", "i"),
            ("A\u00c9", "a\u00e9"),
            ("\U00010400", "\U00010400"),
            ("\u017f\u00df", "\u017f\u00df"),
            ("I", "i"),
        )
        for text, lowered in cases:
            with self.subTest(text=text):
                self.assertEqual(lowered, analyzer_config.roslyn_lower(text))

    def test_a_property_line_is_read_by_the_compilers_pattern(self) -> None:
        # Roslyn's s_propertyMatcher: ^\s*([\w\.\-_]+)\s*[=:]\s*(.*?)\s*([#;].*)?$, with .NET's \w (letters, nonspacing
        # marks, decimal digits, connector punctuation) and \s, on lines ended as SourceText ends them.
        cases: tuple[tuple[str, dict[str, str]], ...] = (
            ("a : b", {"a": "b"}),
            ("a = b # c", {"a": "b"}),
            ("a = b ; c", {"a": "b"}),
            ("a=b#c", {"a": "b"}),
            ("a:b = c", {"a": "b = c"}),
            ("a =", {"a": ""}),
            ("a = # c", {"a": ""}),
            ("A.b-c_D = V", {"a.b-c_d": "v"}),
            ("a! = b", {}),
            ("a b = c", {}),
            ("= b", {}),
            ("a", {}),
            ("ke\u0301y = v", {"ke\u0301y": "v"}),
            ("key\u00b2 = v", {}),
            ("a\u00a0=\u00a0b\u00a0", {"a": "b"}),
            # The compiler ends a line at a next line, a line separator, or a paragraph separator too.
            ("a = b\u2028c = d", {"a": "b", "c": "d"}),
            ("\x85a = b\x85", {"a": "b"}),
            ("\u2028a = b\u2029", {"a": "b"}),
            ("a = b\x85c = d\u2029e : f", {"a": "b", "c": "d", "e": "f"}),
            ("a = b\x1cc", {"a": "b\x1cc"}),
            ("a = b\x0bc", {"a": "b\x0bc"}),
            ("a = b\rc = d", {"a": "b", "c": "d"}),
            ("  # a = b", {}),
            (" ; a = b", {}),
            ("\u00a0# a = b", {}),
        )
        path = self.root / ".editorconfig"
        for text, preamble in cases:
            with self.subTest(text=text):
                path.write_bytes(text.encode("utf-8"))
                config = layout.read_analyzer_config(TreeReader(self.root), path)
                self.assertEqual((preamble, []), (config.preamble, config.sections))

    def test_a_section_header_is_read_by_the_compilers_pattern(self) -> None:
        # Roslyn's s_sectionMatcher: ^\s*\[(([^#;]|\\#|\\;)+)\]\s*([#;].*)?$; a line it does not match starts no
        # section, so the property after it stays in the section before.
        cases: tuple[tuple[str, dict[str, str], list[tuple[str, dict[str, str]]]], ...] = (
            ("[*.cs]", {}, [("*.cs", {"x": "y"})]),
            ("  [*.cs]  # layout", {}, [("*.cs", {"x": "y"})]),
            ("[*.cs] ; layout", {}, [("*.cs", {"x": "y"})]),
            ("[a\\#b]", {}, [("a\\#b", {"x": "y"})]),
            ("[a]b]", {}, [("a]b", {"x": "y"})]),
            ("[a#b]", {"x": "y"}, []),
            ("[*.cs] x", {"x": "y"}, []),
            ("[]", {"x": "y"}, []),
        )
        path = self.root / ".editorconfig"
        for header, preamble, sections in cases:
            with self.subTest(header=header):
                path.write_bytes(f"{header}\nx = y\n".encode())
                config = layout.read_analyzer_config(TreeReader(self.root), path)
                self.assertEqual((preamble, sections), (config.preamble, config.sections))

    def test_a_colon_separator_and_an_inline_comment_are_read_as_the_compiler_reads_them(self) -> None:
        editorconfig = self.root / ".editorconfig"
        editorconfig.write_text(
            "root = true\n\n[*.cs] # layout\n"
            "dotnet_diagnostic.RCS0063.severity : none\n"
            "dotnet_diagnostic.RCS0041.severity = none # kept off for now\n",
            encoding="utf-8",
        )
        states = self.states(self.config())
        self.assertEqual(
            ("other:none", "other:none"),
            (states["dotnet_diagnostic.RCS0063.severity"], states["dotnet_diagnostic.RCS0041.severity"]),
        )
        added = {key for _, key, _ in self.added()}
        self.assertFalse({"dotnet_diagnostic.RCS0063.severity", "dotnet_diagnostic.RCS0041.severity"} & added)
        # The header with a comment is the first section, so the added one goes before it.
        self.assertTrue(editorconfig.read_text(encoding="utf-8").startswith("root = true\n\n[*.cs]\ninsert_final"))

    def test_added_settings_go_before_the_first_line_the_compiler_reads_as_a_section_header(self) -> None:
        # `[*.cs] x` starts with a bracket but is no header to the compiler, so it stays in the preamble above the
        # section the apply adds, which goes before the first real header.
        editorconfig = self.root / ".editorconfig"
        tail = "[src/**.cs]\ndotnet_diagnostic.RCS0041.severity = none\n"
        editorconfig.write_bytes(f"root = true\n[*.cs] x\n{tail}".encode())
        self.config("--apply")
        added = "".join(
            f"{key} = {value}\n" for key, value in layout.SETTINGS if key != "dotnet_diagnostic.RCS0041.severity"
        )
        self.assertEqual(f"root = true\n[*.cs] x\n[*.cs]\n{added}\n{tail}", editorconfig.read_bytes().decode())

    def test_an_editorconfig_that_sets_is_global_to_any_value_is_a_global_config(self) -> None:
        # The compiler asks only whether the preamble holds the key, so `is_global = false` makes the file global too:
        # its preamble then reaches every file, as a global config's does, and it ends no .editorconfig chain.
        (self.root / ".globalconfig").write_text("dotnet_diagnostic.RCS0063.severity = warning\n", encoding="utf-8")
        inner = self.root / "src" / "App" / ".editorconfig"
        for value in ("true", "false", "no"):
            with self.subTest(value=value):
                inner.write_text(
                    f"is_global = {value}\nglobal_level = 200\ndotnet_diagnostic.RCS0063.severity = none\n",
                    encoding="utf-8",
                )
                self.assertEqual("other:none", self.severity("RCS0063"))
        self.assertFalse(
            layout.AnalyzerConfig(Path("src/.globalconf\ufb01g"), {}, []).named_global,
            "a name the compiler compares ordinally is no .globalconfig through a ligature",
        )
        self.assertTrue(layout.AnalyzerConfig(Path("src/.GlobalConfig"), {}, []).named_global)

    def test_apply_adds_nothing_to_a_global_config_and_a_second_run_says_the_same(self) -> None:
        config = self.root / ".editorconfig"
        original = b"is_global = true\ndotnet_diagnostic.CA1822.severity = warning\n"
        config.write_bytes(original)
        for run in ("first", "second"):
            with self.subTest(run=run):
                status, grouped = self.run_config("--apply")
                self.assertEqual(1, status, "the settings are still missing")
                self.assertEqual([[".editorconfig", GLOBAL_CONFIG_FILE]], grouped["REFUSED"])
                self.assertNotIn("ADDED", grouped)
                self.assertEqual(original, config.read_bytes())

    def test_apply_adds_to_an_ordinary_editorconfig_beside_a_global_one(self) -> None:
        (self.root / ".editorconfig").write_bytes(b"is_global = true\n")
        nested = self.root / "src" / ".editorconfig"
        nested.write_bytes(b"[*.cs]\nindent_size = 4\n")
        for names, refused in (
            (("src/App/Program.cs",), None),
            (("src/App/Program.cs", "tools/Tool.cs"), [[".editorconfig", GLOBAL_CONFIG_FILE]]),
        ):
            with self.subTest(names=names):
                nested.write_bytes(b"[*.cs]\nindent_size = 4\n")
                self.changed(*names)
                status, grouped = self.run_config("--apply")
                self.assertEqual(0 if refused is None else 1, status)
                self.assertEqual(refused, grouped.get("REFUSED"))
                self.assertEqual({"src/.editorconfig"}, {target for target, _, _ in grouped["ADDED"]})
                self.assertEqual(len(layout.SETTINGS), len(grouped["ADDED"]))
                self.assertEqual(b"is_global = true\n", (self.root / ".editorconfig").read_bytes())
                self.changed("src/App/Program.cs")
                self.assertEqual({"present"}, set(self.states(self.config()).values()))

    def test_apply_adds_to_an_editorconfig_that_sets_is_global_only_in_a_section(self) -> None:
        # The compiler reads is_global in the preamble alone, so this is an ordinary .editorconfig.
        config = self.root / ".editorconfig"
        config.write_bytes(b"[*.md]\nis_global = true\n")
        self.assertEqual({".editorconfig"}, {target for target, _, _ in self.added()})
        self.assertEqual({"present"}, set(self.states(self.config()).values()))
        written = config.read_bytes()
        self.assertEqual([], self.config("--apply").get("ADDED", []))
        self.assertEqual(written, config.read_bytes())

    def test_a_global_configs_section_applies_only_to_the_file_whose_absolute_path_it_names(self) -> None:
        program = (self.root / "src" / "App" / "Program.cs").as_posix()
        (self.root / ".globalconfig").write_text(
            f"is_global = true\n[{program}]\ndotnet_diagnostic.RCS0063.severity = none\n"
            f"[{program}.bak]\ndotnet_diagnostic.RCS0010.severity = none\n"
            "[*.cs]\ndotnet_diagnostic.RCS0041.severity = none\n",
            encoding="utf-8",
        )
        states = self.states(self.config())
        self.assertEqual("other:none", states["dotnet_diagnostic.RCS0063.severity"])
        self.assertEqual("missing", states["dotnet_diagnostic.RCS0010.severity"])
        self.assertEqual("missing", states["dotnet_diagnostic.RCS0041.severity"], "a glob is not a global section")

    def test_root_true_ends_the_chain_only_in_a_files_preamble(self) -> None:
        (self.root / ".editorconfig").write_text(
            "[*.cs]\ndotnet_diagnostic.CA1822.severity = warning\ndotnet_diagnostic.RCS0063.severity = none\n",
            encoding="utf-8",
        )
        nested = self.root / "src" / ".editorconfig"
        nested.write_text("[*.cs]\nroot = true\nindent_size = 4\n", encoding="utf-8")
        self.assertEqual("other:none", self.severity("RCS0063"), "the compiler ignores root inside a section")
        added = self.added()
        self.assertEqual({".editorconfig"}, {target for target, _, _ in added})
        self.assertNotIn("dotnet_diagnostic.RCS0063.severity", {key for _, key, _ in added})
        self.assertEqual("[*.cs]\nroot = true\nindent_size = 4\n", nested.read_text(encoding="utf-8"))

        nested.write_text("root = true\n\n[*.cs]\nindent_size = 4\n", encoding="utf-8")
        self.assertEqual("missing", self.severity("RCS0063"))
        self.assertEqual({"src/.editorconfig"}, {target for target, _, _ in self.added()})

    def test_apply_keeps_what_another_program_saved_in_an_editorconfig_after_it_was_read(self) -> None:
        for name in ("a", "b"):
            (self.root / name).mkdir()
            (self.root / name / ".editorconfig").write_bytes(b"root = true\n")
        self.changed("a/C.cs", "b/C.cs")
        config = self.root / "b" / ".editorconfig"
        saved = b"root = true\n\n[*.cs]\nindent_size = 2\n"
        with during_the_first_write(functools.partial(config.write_bytes, saved)):
            status, grouped = self.run_config("--apply")
        self.assertEqual(1, status, "the settings are still missing there")
        self.assertEqual([["b/.editorconfig", CHANGED_SINCE_READ]], grouped["REFUSED"])
        self.assertEqual({"a/.editorconfig"}, {target for target, _, _ in grouped["ADDED"]})
        self.assertEqual(saved, config.read_bytes())

    def test_apply_keeps_an_editorconfig_another_program_makes_where_none_was_read(self) -> None:
        config = self.root / ".editorconfig"
        with during_the_first_write(functools.partial(config.write_bytes, b"root = true\n")):
            status, grouped = self.run_config("--apply")
        self.assertEqual((1, [[".editorconfig", CHANGED_SINCE_READ]]), (status, grouped["REFUSED"]))
        self.assertNotIn("ADDED", grouped)
        self.assertEqual(b"root = true\n", config.read_bytes())

    def test_apply_compares_an_editorconfig_with_the_bytes_its_settings_were_judged_from(self) -> None:
        # Saved between the judging of the settings and the first write, so a second read would agree with itself.
        config = self.root / ".editorconfig"
        config.write_bytes(b"root = true\n")
        saved = b"root = true\n\n[*.cs]\ninsert_final_newline = false\n"
        judged = targets.write_refusal

        def saved_as_it_is_judged(root: Path, path: Path) -> str | None:
            config.write_bytes(saved)
            return judged(root, path)

        with mock.patch.object(layout, "write_refusal", side_effect=saved_as_it_is_judged):
            status, grouped = self.run_config("--apply")
        self.assertEqual((1, [[".editorconfig", CHANGED_SINCE_READ]]), (status, grouped["REFUSED"]))
        self.assertEqual(saved, config.read_bytes())

    def test_apply_reports_an_editorconfig_it_cannot_decode_and_writes_nothing_there(self) -> None:
        editorconfig = self.root / ".editorconfig"
        undecodable = b"\xef\xbb\xbf# caf\xe9\n"
        editorconfig.write_bytes(undecodable)
        status, grouped = self.run_config("--apply")
        self.assertEqual(1, status, "the settings it could not add are still missing")
        ((target, reason),) = grouped["UNREADABLE"]
        self.assertEqual(".editorconfig", target)
        self.assertTrue(reason.startswith("it starts with a UTF-8 byte order mark, but byte 8 "), reason)
        self.assertNotIn("ADDED", grouped)
        self.assertEqual(undecodable, editorconfig.read_bytes())

    def test_an_editorconfig_misplaced_or_unexamined_fails_before_any_file_is_written(self) -> None:
        # src/.editorconfig ends Program.cs's chain and is written first; the root's is Tool.cs's apply target, and
        # src/App's is read for Program.cs's settings alone, never written.
        nested = self.root / "src" / ".editorconfig"
        self.changed("src/App/Program.cs", "Tool.cs")
        not_a_file, denied = f"[Errno {errno.EISDIR}] not a file", f"[Errno {errno.EACCES}] Access is denied"
        for relative in (".editorconfig", "src/App/.editorconfig"):
            for place, error in (("folder", not_a_file), ("denied", denied)):
                with self.subTest(path=relative, place=place):
                    editorconfig = self.root / relative
                    nested.write_text("root = true\n", encoding="utf-8")
                    if place == "folder":
                        editorconfig.mkdir()
                    else:
                        editorconfig.write_text("# shared\n", encoding="utf-8")
                    with stat_failing_at(editorconfig) if place == "denied" else contextlib.nullcontext():
                        status, grouped = self.run_config("--apply")
                    self.assertEqual(1, status)
                    self.assertEqual(f"FAILED {error}: {str(editorconfig)!r}", list(grouped)[-1])
                    self.assertNotIn("ADDED", grouped)
                    self.assertEqual("root = true\n", nested.read_text(encoding="utf-8"))
                    if place == "folder":
                        editorconfig.rmdir()
                    else:
                        self.assertEqual("# shared\n", editorconfig.read_text(encoding="utf-8"))
                        editorconfig.unlink()

    @LINKABLE
    def test_an_analyzer_configuration_that_is_a_link_leading_outside_fails_unread(self) -> None:
        # src/.editorconfig and src/App/.globalconfig are each a link to a file outside the repository. Read
        # through the link, either would set the file's settings from outside it; neither is stat or read, and the run
        # fails naming it, as for a configuration it cannot examine, before anything is written.
        outside = outside_directory(self)
        for name, target in ((".editorconfig", "shared.editorconfig"), (".globalconfig", "shared.globalconfig")):
            (outside / target).write_text("is_global = true\n", encoding="utf-8")
            link = self.root / "src" / ("App" if name == ".globalconfig" else "") / name
            link.symlink_to(outside / target)
            touched: list[tuple[str, bool]] = []
            with self.subTest(name=name), recording_reaches(touched):
                status, grouped = self.run_config("--apply")
            self.assertEqual(1, status)
            reason = (
                f"{link.as_posix()} is a link to {(outside / target).as_posix()}, outside the examined tree "
                f"{self.root.as_posix()}, which the reader does not follow"
            )
            self.assertEqual(f"FAILED {link} cannot be examined: {reason}", list(grouped)[-1])
            self.assertNotIn("ADDED", grouped)
            self.assertEqual([], reached(touched, [link], outside))
            link.unlink()

    @LINKABLE
    def test_a_project_file_that_is_a_link_leading_outside_fails_unread_before_anything_is_written(self) -> None:
        # Shared/Owner.csproj owns the changed Shared/Code.cs, so the configuration search would look for a
        # .globalconfig beside it; it is a link out of the repository, so the run fails naming it, unread.
        outside = outside_directory(self)
        (outside / "E.csproj").write_text(SDK_PROJECT, encoding="utf-8")
        (self.root / "Shared").mkdir()
        owner = self.root / "Shared" / "Owner.csproj"
        owner.symlink_to(f"../../{outside.name}/E.csproj")
        self.changed("Shared/Code.cs")
        (self.root / "Shared" / "Code.cs").write_text("class C { }\n", encoding="utf-8")
        touched: list[tuple[str, bool]] = []
        with recording_reaches(touched):
            status, grouped = self.run_config("--apply")
        self.assertEqual(1, status)
        reason = (
            f"its links cannot be followed inside the repository root: {owner.as_posix()} is a link to"
            f" ../../{outside.name}/E.csproj, outside the examined tree {self.root.as_posix()}, which the reader does"
            " not follow"
        )
        self.assertEqual(f"FAILED {owner} cannot be examined: {reason}", list(grouped)[-1])
        self.assertNotIn("ADDED", grouped)
        self.assertFalse((self.root / ".editorconfig").exists())
        self.assertEqual([], reached(touched, [owner], outside))

    def test_apply_never_writes_an_editorconfig_that_is_or_lies_below_a_link(self) -> None:
        editorconfig = self.root / ".editorconfig"
        editorconfig.write_text("# shared\n", encoding="utf-8")
        with mock.patch.object(
            tree_reader, "is_link_or_junction", side_effect=lambda path: path.name == ".editorconfig"
        ):
            status, grouped = self.run_config("--apply")
        self.assertEqual(1, status, "the settings it did not add are still missing")
        self.assertEqual([[".editorconfig", LINKED_FILE]], grouped["REFUSED"])
        self.assertNotIn("ADDED", grouped)
        self.assertEqual("# shared\n", editorconfig.read_text(encoding="utf-8"))

    def test_apply_refuses_each_read_only_editorconfig_and_adds_the_rest(self) -> None:
        folders = ("a", "b", "c")
        for folder in folders:
            (self.root / folder).mkdir()
            (self.root / folder / ".editorconfig").write_text("root = true\n", encoding="utf-8")
        read_only = self.root / "b" / ".editorconfig"
        read_only.chmod(stat.S_IREAD)
        self.addCleanup(read_only.chmod, stat.S_IREAD | stat.S_IWRITE)
        self.changed(*(f"{folder}/Program.cs" for folder in folders))
        status, grouped = self.run_config("--apply")
        self.assertEqual(1, status, "the settings it did not add are still missing")
        self.assertEqual([["b/.editorconfig", READ_ONLY_FILE]], grouped["REFUSED"])
        self.assertEqual(
            [[f"{folder}/.editorconfig", key, value] for folder in ("a", "c") for key, value in layout.SETTINGS],
            grouped["ADDED"],
        )
        self.assertEqual("root = true\n", read_only.read_text(encoding="utf-8"))
        for folder in ("a", "c"):
            self.assertIn("[*.cs]", (self.root / folder / ".editorconfig").read_text(encoding="utf-8"))

    def test_apply_never_writes_through_a_real_link(self) -> None:
        real = self.root / "real"
        real.mkdir()
        shared = real / ".editorconfig"
        shared.write_text("root = true\n", encoding="utf-8")
        link_directory(real, self.root / "linked")
        self.changed("linked/Program.cs")
        status, grouped = self.run_config("--apply")
        self.assertEqual(1, status)
        self.assertEqual([["linked/.editorconfig", linked_folder("linked")]], grouped["REFUSED"])
        self.assertNotIn("ADDED", grouped)
        self.assertEqual("root = true\n", shared.read_text(encoding="utf-8"))
        self.assertFalse(list(self.root.glob(".editorconfig")))

    def test_an_entry_outside_the_root_is_refused_and_never_judged_or_written(self) -> None:
        outside = outside_directory(self)
        (outside / "Shared").mkdir()
        shared = outside / "Shared" / ".editorconfig"
        shared.write_text("root = true\n", encoding="utf-8")
        link_directory(outside / "Shared", self.root / "linked")
        entries = {
            f"../{outside.name}/Shared/Program.cs": "the path is outside the examined tree",
            (outside / "Shared" / "Program.cs").as_posix(): "the path is outside the examined tree",
            "linked/Program.cs": OUTSIDE_THROUGH_LINK,
        }
        for entry, reason in entries.items():
            with self.subTest(entry=entry):
                self.changed(entry, "src/App/Program.cs")
                status, grouped = self.run_config("--apply")
                self.assertEqual(1, status, "a refused entry is a finding, since its file went unjudged")
                self.assertEqual([entry], [refused for refused, _ in grouped["REFUSED"]])
                self.assertTrue(grouped["REFUSED"][0][1].startswith(reason), grouped["REFUSED"])
                self.assertEqual({".editorconfig"}, {added[0] for added in grouped["ADDED"]})
                self.assertEqual("root = true\n", shared.read_text(encoding="utf-8"))
                (self.root / ".editorconfig").unlink()

    def test_a_list_every_entry_of_which_is_refused_fails(self) -> None:
        outside = outside_directory(self)
        self.changed(f"../{outside.name}/Program.cs")
        status, grouped = self.run_config("--apply")
        self.assertEqual(1, status)
        self.assertEqual([f"../{outside.name}/Program.cs"], [entry for entry, _ in grouped["REFUSED"]])
        self.assertEqual(["REFUSED", "FAILED no listed file lies inside the repository root"], list(grouped))
        self.assertFalse(list(self.root.glob(".editorconfig")))

    def test_a_single_star_section_does_not_configure_deeper_files(self) -> None:
        settings = "".join(f"{key} = {value}\n" for key, value in layout.SETTINGS)
        (self.root / ".editorconfig").write_text(f"root = true\n\n[src/*.cs]\n{settings}", encoding="utf-8")
        self.assertEqual({"missing"}, set(self.states(self.config()).values()), "src/App/Program.cs is not in src/")
        self.changed("src/Top.cs")
        self.assertEqual({"present"}, set(self.states(self.config()).values()))


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"], ids=["lf", "crlf", "cr"])
def test_line_endings_are_counted_alike(newline: str) -> None:
    text = newline.join(("class C", "{", "    #region A", "", "    #endregion", "", "}", ""))
    assert rules(text) == [(5, "endregion-brace-spacing")]


# Each literal holds braces or directive-like lines that would add events if lexed as code, and the brace after it is
# recorded only if the literal ended in the right place: (text, that brace's line, continuation lines).
EDGE_CASE_LITERALS: list[tuple[str, int, list[int]]] = [
    # Verbatim strings: a backslash is literal, and a doubled quote is one quote.
    (r'var a = @"C:\"; {', 0, []),
    ('var a = @"a ""{"" }"; {', 0, []),
    ('var a = @"""#region"""; {', 0, []),
    ('var a = $@"{{ {b} }}"; {', 0, []),
    ('var a = @$"{{ {b} }}"; {', 0, []),
    ('var a = @"\n}\n#endregion\n"; {', 3, [1, 2, 3]),
    ('var a = $@"{new { B = @"}""}" }.B}"; {', 0, []),
    # Raw strings: closed only by a run of at least the opening quotes.
    ('var a = """b "" { c"""; {', 0, []),
    ('var a = """"b """ } c""""; {', 0, []),
    ('var a = """\n    }\n#endregion\n    """; {', 3, [1, 2, 3]),
    ('var a = $$"""{b} {{c}}"""; {', 0, []),
    ('var a = $$"""{{new { B = "}" }.B}}"""; {', 0, []),
    # Nested braces in interpolation holes: only the brace that closes the hole ends it.
    ('var a = $"{new { B = 1 }.B}"; {', 0, []),
    ('var a = $"{b switch { 1 => "}", _ => "{" }}"; {', 0, []),
    ('var a = $"{F(() => { return "}"; })}"; {', 0, []),
    ('var a = $"{$"{new { B = $"{c}" }}"}"; {', 0, []),
    ('var a = $"{\n    new[] { 1 }[0]\n}"; {', 2, [1, 2]),
]


@pytest.mark.parametrize(
    ("text", "line", "continuation"), EDGE_CASE_LITERALS, ids=[case[0] for case in EDGE_CASE_LITERALS]
)
def test_edge_case_literals_end_where_csharp_ends_them(text: str, line: int, continuation: list[int]) -> None:
    scan = layout.Lexer(text).lex()
    assert [(line, "open")] == [(event.line, event.kind) for event in scan.events]
    assert continuation == sorted(scan.continuation)


OUTSIDE_A_HOLE: list[tuple[str, Lexed]] = [
    ("{}", (2, 0, [("open", 0, ""), ("close", 0, "")], [])),
    ("#region A", (9, 0, [("directive", 0, "region")], [])),
    ("#", (1, 0, [("directive", 0, "")], [])),
    (" \t\f\v#if X\n}", (11, 1, [("directive", 0, "if"), ("close", 1, "")], [])),
    ("x #region A", (11, 0, [], [])),
    ("{ #endregion", (12, 0, [("open", 0, "")], [])),
    ("x\n  #endregion", (14, 1, [("directive", 1, "endregion")], [])),
    ("x\r\n#region\r#endregion\n", (22, 3, [("directive", 1, "region"), ("directive", 2, "endregion")], [])),
    ("// { #region\n{", (14, 1, [("open", 1, "")], [])),
    ("/* {\n#region */ }", (17, 1, [("close", 1, "")], [1])),
    ("/* {", (4, 0, [], [])),
    ("'{' '}' '\\'' { ", (15, 0, [("open", 0, "")], [])),
    ('"{" @"}" { ', (11, 0, [("open", 0, "")], [])),
    ("([{)]}", (6, 0, [("open", 0, ""), ("close", 0, "")], [])),
    (")) :: : {", (9, 0, [("open", 0, "")], [])),
    ("a::b }", (6, 0, [("close", 0, "")], [])),
]


@pytest.mark.parametrize(("text", "expected"), OUTSIDE_A_HOLE, ids=[text for text, _ in OUTSIDE_A_HOLE])
def test_code_outside_a_hole_records_braces_and_directives_to_the_end(text: str, expected: Lexed) -> None:
    assert expected == lexed(text)


HOLE_ENDS: list[tuple[str, int, Lexed]] = [
    ("} rest {", 1, (1, 0, [], [])),
    ("x}}}", 2, (3, 0, [], [])),
    ("x}", 3, (2, 0, [], [])),
    ("{a}}{", 1, (4, 0, [], [])),
    ("{{a}}}", 1, (6, 0, [], [])),
    ("abc", 1, (3, 0, [], [])),
    ("a\n#region\nb}", 1, (12, 2, [], [1, 2])),
    ("#region }", 1, (9, 0, [], [])),
    ("/* } */ '}' \"}\" } x", 1, (17, 0, [], [])),
]


@pytest.mark.parametrize(("text", "hole", "expected"), HOLE_ENDS, ids=[text for text, _, _ in HOLE_ENDS])
def test_a_hole_returns_after_its_closing_braces(text: str, hole: int, expected: Lexed) -> None:
    assert expected == lexed(text, hole)


FORMAT_CLAUSES: list[tuple[str, int, Lexed]] = [
    ("x:N2} rest", 1, (5, 0, [], [])),
    ("x:{a}} rest", 1, (5, 0, [], [])),
    ("x:a\nb}}} rest", 2, (7, 1, [], [1])),
    # Inside parentheses or brackets a colon is code, so a brace in a string after it does not end the hole.
    ('(b ? x : "}")} rest', 1, (14, 0, [], [])),
    ('[b ? x : "}"]} rest', 1, (14, 0, [], [])),
    # Once they close, a colon starts the format clause again.
    ('(a):"}"} rest', 1, (6, 0, [], [])),
    ('[a]:"}"} rest', 1, (6, 0, [], [])),
    # A closing parenthesis or bracket with none open leaves the count at zero.
    ('):"}"} rest', 1, (4, 0, [], [])),
    (']]:"}"} rest', 1, (5, 0, [], [])),
    ("{a:b}} rest", 1, (6, 0, [], [])),
    ("a::b{c}} rest", 1, (8, 0, [], [])),
    ("a ? b : c} rest", 1, (10, 0, [], [])),
]


@pytest.mark.parametrize(("text", "hole", "expected"), FORMAT_CLAUSES, ids=[text for text, _, _ in FORMAT_CLAUSES])
def test_a_colon_at_a_holes_top_level_starts_its_format_clause(text: str, hole: int, expected: Lexed) -> None:
    assert expected == lexed(text, hole)


@pytest.mark.parametrize(
    "arguments",
    [
        pytest.param([], id="no-command"),
        pytest.param(["check", "--file-list", "f"], id="check-without-repo-root"),
        pytest.param(["config", "--repo-root", ".", "--file-list"], id="config-without-file-list"),
        # The package check, which takes the solution, is msbuild_packages.py's.
        pytest.param(
            ["config", "--repo-root", ".", "--solution", "A.sln", "--file-list", "f"], id="config-with-solution"
        ),
        pytest.param(["config", "--repo-root", ".", "--file-list", "f", "--fix"], id="config-with-fix"),
    ],
)
def test_usage_errors_exit_2_with_usage_on_stderr(arguments: list[str]) -> None:
    output, errors = io.StringIO(), io.StringIO()
    with (
        contextlib.redirect_stdout(output),
        contextlib.redirect_stderr(errors),
        pytest.raises(SystemExit) as raised,
    ):
        layout.main(arguments)
    assert raised.value.code == 2
    assert output.getvalue() == ""
    assert "usage:" in errors.getvalue()


# What the C# compiler answers for each section name: the files the section applies to, then those asked about that it
# does not. Each answer is the compiler's own, never one typed from a specification. To make the table again, reference
# the installed SDK's Roslyn/bincore/Microsoft.CodeAnalysis.dll from a console project and, for each name and path, ask
#
#     var config = AnalyzerConfig.Parse("[" + name + "]\nprobe_key = hit\n", "/r/.editorconfig");
#     var options = AnalyzerConfigSet.Create(ImmutableArray.Create(config)).GetOptionsForSourcePath("/r/" + path);
#     options.AnalyzerOptions.ContainsKey("probe_key")
#
# A real build agrees: give the section `dotnet_diagnostic.CS0219.severity = error` over files that each hold an unused
# variable, and see which `dotnet build` names.
COMPILER_ANSWERS: list[tuple[str, tuple[str, ...], tuple[str, ...]]] = [
    ("src/**/*.cs", ("src/sub/B.cs", "src/a/b/C.cs"), ("src/A.cs",)),
    ("**/*.cs", ("src/A.cs", "src/sub/B.cs"), ("C.cs",)),
    ("/**/A.cs", ("x/A.cs", "x/y/A.cs"), ("A.cs",)),
    ("**/A.cs", ("x/A.cs",), ("A.cs",)),
    ("src/**.cs", ("src/A.cs", "src/d/A.cs"), ("x/src/A.cs",)),
    ("a/**/b/**/c.cs", ("a/x/b/y/c.cs",), ("a/b/c.cs",)),
    ("**", ("A.cs", "x/A.cs"), ()),
    ("**.cs", ("A.cs", "x/A.cs"), ()),
    ("***.cs", ("A.cs", "x/A.cs"), ()),
    ("src/***/A.cs", ("src/x/A.cs", "src/x/y/A.cs"), ("src/A.cs",)),
    ("src/**", ("src/A.cs", "src/a/b.cs"), ()),
    ("a**b.cs", ("a/x/b.cs", "ab.cs"), ()),
    ("*.{cs}", ("C.cs", "src/A.cs"), ()),
    ("{single}.cs", ("single.cs",), ("{single}.cs",)),
    ("{a,b}.cs", ("a.cs", "b.cs"), ("c.cs",)),
    ("{a,{b,c}}.cs", ("c.cs",), ("d.cs",)),
    ("{,a}.cs", (".cs", "a.cs"), ()),
    ("*.{cs,}", ("A.cs", "A."), ()),
    ("{}.cs", (".cs",), ("{}.cs",)),
    ("{{a}}.cs", ("a.cs",), ("{a}.cs", "{{a}}.cs")),
    ("{src/A,B}.cs", ("src/A.cs", "B.cs"), ("deep/B.cs",)),
    ("{**/A,B}.cs", ("x/A.cs", "B.cs"), ("x/B.cs", "A.cs")),
    ("a,b.cs", (), ("a,b.cs", "a.cs", "b.cs")),
    ("a}.cs", (), ("a}.cs", "a.cs")),
    ("{.cs", (), ("{.cs",)),
    ("{a.cs", (), ("{a.cs", "a.cs")),
    ("{a,b.cs", (), ("a", "b.cs", "{a,b.cs")),
    ("a\\,b.cs", ("a,b.cs",), ()),
    ("\\{a\\}.cs", ("{a}.cs",), ()),
    ("{a\\,b,c}.cs", ("a,b.cs", "c.cs"), ("a.cs",)),
    ("{a\\}b}.cs", ("a}b.cs",), ()),
    ("?.cs", ("A.cs", "src/A.cs"), ("AB.cs",)),
    ("src?A.cs", ("src/A.cs", "srcxA.cs"), ()),
    ("a?b/c.cs", ("a/b/c.cs", "axb/c.cs"), ()),
    ("??.cs", ("AB.cs",), ("A.cs", "src/A.cs")),
    ("[AB].cs", ("A.cs",), ("C.cs",)),
    ("[!AB].cs", ("C.cs",), ("A.cs",)),
    ("x[!a]y", ("xby", "x/y"), ("xay",)),
    ("x/a[!b]c", ("x/a/c", "x/adc"), ()),
    ("[a-c].cs", ("b.cs",), ("d.cs",)),
    ("[b-b].cs", ("b.cs",), ("a.cs", "-.cs")),
    ("[*].cs", ("*.cs",), ("A.cs",)),
    ("[.cs", (), ("[.cs",)),
    ("[a.cs", (), ("[a.cs", "a.cs")),
    ("[]a].cs", ("].cs", "a.cs"), ("[]a].cs",)),
    ("[!]a].cs", ("b.cs",), ("a.cs", "].cs")),
    ("[a/b].cs", ("a.cs", "b.cs"), ("x/[a/b].cs", "x/b.cs")),
    ("[!/]x", ("ax",), ("y/[!/]x",)),
    ("x[/]y", ("x/y",), ("x[/]y",)),
    ("[!!].cs", ("a.cs",), ("!.cs",)),
    ("[\\!a].cs", ("!.cs", "a.cs"), ("b.cs",)),
    ("[!\\]].cs", ("a.cs",), ("].cs",)),
    ("[\\]].cs", ("].cs",), ()),
    ("[a-].cs", ("a.cs", "-.cs"), ("b.cs",)),
    ("[-a].cs", ("a.cs", "-.cs"), ("b.cs",)),
    ("[a^].cs", ("^.cs", "a.cs"), ("b.cs",)),
    ("[^a].cs", ("^.cs", "a.cs"), ("b.cs",)),
    ("[a!].cs", ("!.cs", "a.cs"), ()),
    ("[{a,b}].cs", ("a.cs", "{.cs", ",.cs", "}.cs"), ("c.cs",)),
    ("{[a,b],c}.cs", ("a.cs", ",.cs", "c.cs"), ("b].cs",)),
    ("[a[b].cs", ("[.cs", "a.cs", "b.cs"), ()),
    ("[a-z-9].cs", ("b.cs", "-.cs", "9.cs"), ()),
    ("[&&].cs", ("&.cs",), ()),
    ("[~~].cs", ("~.cs",), ()),
    ("File{1..3}.cs", ("File1.cs", "File2.cs", "File02.cs"), ("File4.cs", "File+2.cs", "File-2.cs")),
    # A range takes ASCII digits alone, so another script's digit is left to what follows it.
    ("File{1..3}*.cs", ("File1\u0661.cs", "File1x.cs"), ("File\u0661.cs", "File12.cs")),
    ("File{1..30}.cs", (), ("File1\u0661.cs",)),
    ("File{3..1}.cs", ("File1.cs",), ("File4.cs",)),
    ("File{-3..-1}.cs", ("File-2.cs",), ("File-4.cs",)),
    ("File{+1..3}.cs", ("File+1..3.cs",), ("File2.cs", "File{+1..3}.cs")),
    ("File{1..+3}.cs", ("File1..+3.cs",), ("File2.cs",)),
    ("{a{1..2},b}.cs", ("a1.cs",), ("b.cs", "a3.cs")),
    ("{{1..3}}.cs", ("2.cs",), ("{2}.cs", "5.cs")),
    ("{a{1..3}}.cs", ("a2.cs",), ("{a2}.cs",)),
    ("File{1..99999999999}.cs", (), ("File2.cs",)),
    ("File{1..2147483647}.cs", ("File2.cs", "File2147483647.cs"), ("File2147483648.cs", "File99999999999.cs")),
    ("File{1..}.cs", (), ("File1..cs", "File{1..}.cs")),
    ("File{..3}.cs", ("File..3.cs",), ("File2.cs",)),
    ("File{a..c}.cs", ("Filea..c.cs",), ("Fileb.cs",)),
    ("File{1...3}.cs", ("File1...3.cs",), ("File2.cs",)),
    ("File{ 1..3}.cs", (), ("File2.cs",)),
    ("File{\u0661..\u0663}.cs", (), ("File2.cs", "File\u0662.cs", "File\u0661..\u0663.cs")),
    ("File{1..3}{1..3}.cs", ("File22.cs",), ("File29.cs", "File222.cs")),
    ("File{0..0}.cs", ("File-0.cs", "File0.cs", "File00.cs"), ()),
    ("\\*.cs", ("*.cs",), ("A.cs",)),
    ("src\\/A.cs", ("src/A.cs",), ("x/src/A.cs",)),
    ("/A.cs", ("A.cs",), ("src/A.cs",)),
    ("src/A.cs", ("src/A.cs",), ("other/src/A.cs",)),
    ("./A.cs", (), ("A.cs",)),
    ("//A.cs", (), ("A.cs",)),
    ("src/", (), ("src/A.cs",)),
    ("src/*", ("src/A.cs",), ("src/x/A.cs",)),
    ("*", ("A.cs", "src/A.cs"), ()),
    ("*.CS", (), ("A.cs",)),
    ("*.cs", ("A.cs",), ("A.CS",)),
    ("A B.cs", ("A B.cs",), ()),
    (" *.cs", (), ("A.cs",)),
    ("*.cs ", (), ("A.cs",)),
    ("a.b", ("a.b",), ("axb",)),
    ("a+b.cs", ("a+b.cs",), ("aab.cs",)),
    ("(a|b).cs", ("(a|b).cs",), ("a.cs",)),
    ("$.cs", ("$.cs",), ()),
    ("{src,test}/**/*.cs", ("src/x/A.cs",), ("src/A.cs", "test/A.cs")),
    ("{src,test}/**.cs", ("src/A.cs", "test/x/A.cs"), ()),
    ("a\\", (), ("a",)),
    ("src\\A.cs", ("srcA.cs",), ("src/A.cs",)),
    ("{{a,b},{c,d}}.cs", ("a.cs", "d.cs"), ("e.cs",)),
    ("{a*b,c?d}/*.cs", ("axb/A.cs", "c/d/A.cs"), ("cd/A.cs",)),
    ("File{1..3}{1..30}.cs", ("File12.cs",), ("File123.cs",)),
    ("File{1..30}{1..3}.cs", ("File123.cs",), ("File45.cs",)),
    ("{1..3,x}.cs", ("x.cs", "1..3.cs"), ("2.cs",)),
    ("{File{1..3},File*}.cs", ("File2.cs",), ("File7.cs", "FileX.cs")),
    ("{File*,File{1..3}}.cs", (), ("File2.cs", "FileX.cs")),
    ("{**/,}A.cs", ("A.cs", "x/A.cs"), ()),
    ("{,**/}A.cs", ("A.cs", "x/A.cs"), ()),
    ("{src,test}/{*,**/*}.cs", ("src/A.cs", "test/x/A.cs"), ("x/A.cs",)),
    ("[!/]*.cs", ("A.cs",), ("x/A.cs",)),
    ("a]b.cs", ("a]b.cs",), ()),
    ("*{.cs,.vb}", ("A.cs", "x/A.vb"), ("A.fs",)),
    ("-*.cs", ("-a.cs",), ("a.cs",)),
    ("[a\\-z].cs", ("-.cs", "z.cs"), ("b.cs",)),
]
# The names the compiler throws RegexParseException on, which ends its build, so the section applies to no file.
COMPILER_THROWS: list[tuple[str, tuple[str, ...]]] = [
    ("[c-a].cs", ("b.cs", "c-a.cs")),
    ("[].cs", ("[].cs", "].cs", ".cs", "c.cs")),
    ("[!].cs", ("[!].cs", "a.cs")),
    ("[a-[b]].cs", ("a].cs", "b].cs", "c].cs")),
]


@pytest.mark.parametrize(
    ("section", "applies", "passes_over"), COMPILER_ANSWERS, ids=[ascii(row[0]) for row in COMPILER_ANSWERS]
)
def test_a_section_applies_to_the_files_the_compiler_applies_it_to(
    section: str, applies: tuple[str, ...], passes_over: tuple[str, ...]
) -> None:
    assert applies == tuple(path for path in (*applies, *passes_over) if layout.section_matches(section, path))


@pytest.mark.parametrize(("section", "paths"), COMPILER_THROWS, ids=[row[0] for row in COMPILER_THROWS])
def test_a_section_the_compiler_cannot_read_applies_to_no_file(section: str, paths: tuple[str, ...]) -> None:
    assert not any(layout.section_matches(section, path) for path in paths)


@pytest.mark.parametrize("digits", ["2147483648", "-2147483649", "9" * 5000])
def test_a_numeric_range_bound_past_32_bits_applies_to_no_file(digits: str) -> None:
    for section in (f"File{{1..{digits}}}.cs", f"File{{{digits}..1}}.cs"):
        assert not layout.section_matches(section, "File1.cs")


def test_a_numeric_range_reads_each_32_bit_bound() -> None:
    section = "{-2147483648..2147483647}"
    for number in ("-2147483648", "0", "2147483647"):
        assert layout.section_matches(section, number)
    for number in ("-2147483649", "2147483648", "9" * 5000):
        assert not layout.section_matches(section, number)


def test_braces_nested_past_the_shared_depth_limit_fail_by_name() -> None:
    # The limit is pinned as a literal: a name of 100 nested braces reads, and one of 101 fails.
    assert layout.section_matches("{a," * 100 + "b" + "}" * 100, "b")
    assert layout.section_matches("{" * 100 + "x" + "}" * 100, "x")
    for section in ("{a," * 101 + "b" + "}" * 101, "{" * 101 + "x" + "}" * 101, "{a," * 2000 + "b" + "}" * 2000):
        with pytest.raises(layout.Failed) as raised:
            layout.section_glob(section)
        assert str(raised.value) == "an .editorconfig section's braces nest more than 100 deep"
    # Braces side by side nest no deeper than one.
    assert layout.section_matches("{a}" * 101, "a" * 101)


class CountedPattern:
    """A step's pattern that counts the characters it is asked about."""

    def __init__(self, pattern: re.Pattern[str], asked: list[int]) -> None:
        self.pattern = pattern
        self.asked = asked

    def match(self, path: str, position: int) -> re.Match[str] | None:
        self.asked.append(position)
        return self.pattern.match(path, position)


@pytest.mark.parametrize(
    ("section", "path", "expected"),
    [
        ("**/" * 200 + "x.cs", "a/" * 400 + "y.cs", False),
        ("**/" * 200 + "y.cs", "a/" * 400 + "y.cs", True),
        ("*" * 400 + "x", "a" * 800, False),
        ("*a" * 200 + "x", "a" * 800, False),
        ("*?" * 200 + "x", "a" * 800, False),
        ("{*a,**a}" * 200 + "x", "a" * 800, False),
        ("{a,{*a," * 50 + "b" + "}}" * 50 + "x", "a" * 800, False),
        ("{*,{1..9}}" * 100 + "x", "1" * 400, False),
    ],
    ids=["folders", "folders-match", "stars", "star-letter", "star-any", "choices", "nested-braces", "ranges"],
)
def test_a_long_section_name_asks_about_each_character_once_a_step(section: str, path: str, expected: bool) -> None:
    # Backtracking over these asks about more characters than a run could finish; each step asks once at a position.
    glob = layout.section_glob(section)
    assert glob is not None
    asked: list[int] = []
    steps = [
        dataclasses.replace(
            step, takes=None if step.takes is None else cast("re.Pattern[str]", CountedPattern(step.takes, asked))
        )
        for step in glob.steps
    ]
    assert expected == layout.SectionGlob(steps, glob.ranges).matches(f"/{path}")
    assert asked
    assert len(asked) <= len(steps) * (len(path) + 2)
    assert len(steps) <= 8 * len(section)


# What the compiler answers for a section of a global config, asked as COMPILER_ANSWERS says with `is_global = true`
# before the section: the one file it applies to, or None for a name it reports as no absolute path and passes over.
GLOBAL_SECTIONS: list[tuple[str, str | None]] = [
    ("A.cs", "A.cs"),
    (r"\{a\}.cs", "{a}.cs"),
    (r"\[x\].cs", "[x].cs"),
    (r"a\,b.cs", "a,b.cs"),
    (r"\A.cs", "A.cs"),
    ("*.cs", None),
    ("{a}.cs", None),
    ("[x].cs", None),
    ("a,b.cs", None),
    ("a?.cs", None),
    ("a\\", None),
]


@pytest.mark.parametrize(("name", "file"), GLOBAL_SECTIONS, ids=[row[0] for row in GLOBAL_SECTIONS])
def test_a_global_configs_section_names_the_file_the_compiler_reads_in_it(
    name: str, file: str | None, tmp_path: Path
) -> None:
    reader = TreeReader(tmp_path)
    section = f"{tmp_path.as_posix()}/{name}"
    named = [
        candidate
        for candidate in ("A.cs", "{a}.cs", "a.cs", "[x].cs", "x.cs", "a,b.cs", "ab.cs")
        if layout.names_file(reader, section, tmp_path / candidate)
    ]
    # A file system that ignores case compares A.cs and a.cs alike, as the reader's key does.
    assert ([] if file is None else [file]) == [name for name in named if name != "a.cs"]


def test_a_global_configs_section_written_with_backslashes_names_no_file(tmp_path: Path) -> None:
    # The compiler reads each backslash as an escape, never as a separator.
    section = (tmp_path / "A.cs").as_posix().replace("/", "\\")
    assert not layout.names_file(TreeReader(tmp_path), section, tmp_path / "A.cs")


# Every character `str.splitlines()` breaks a line at, read from Python rather than typed, and the tab a fact line
# splits its fields at.
LINE_BREAKS = [chr(code) for code in range(0x3000) if len(f"a{chr(code)}b".splitlines()) == 2]
FIELD_BREAKS = [*LINE_BREAKS, "\t"]


class OneLineFactTests(unittest.TestCase):
    """A name or a path holding a line break or a tab stays one fact on one line, through `fact_line`."""

    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()

    def check(self, *names: str, fix: bool = False) -> tuple[int, list[str]]:
        file_list = self.root / "files.txt"
        file_list.write_text("".join(f"{name}\0" for name in names), encoding="utf-8")
        output, errors = io.StringIO(), io.StringIO()
        arguments = ["check", "--repo-root", str(self.root), "--file-list", str(file_list), *(["--fix"] if fix else [])]
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
            status = layout.main(arguments)
        self.assertEqual("", errors.getvalue())
        return status, output.getvalue().splitlines()

    def holdable(self) -> list[str]:
        """Names, one for each FIELD_BREAKS character this file system lets a name hold, each with a fixable
        violation; Windows refuses control characters in a name."""
        names: list[str] = []
        for character in FIELD_BREAKS:
            name = f"x{character}STOP thing.cs"
            try:
                (self.root / name).write_bytes(b"#region A\n\n#endregion A\n")
            except OSError:
                continue
            names.append(name)
        self.assertIn("x\u2028STOP thing.cs", names, "every supported file system holds a line separator in a name")
        return names

    def test_line_breaks_are_read_from_python(self) -> None:
        self.assertTrue({"\n", "\r", "\x85", "\u2028", "\u2029"} <= set(LINE_BREAKS), LINE_BREAKS)

    def test_violations_and_fixes_in_a_name_holding_a_line_break_print_one_line_each(self) -> None:
        names = self.holdable()
        status, lines = self.check(*names)
        self.assertEqual(1, status)
        violations = [line.split("\t") for line in lines[:-1]]
        self.assertEqual({"VIOLATION"}, {fields[0] for fields in violations})
        self.assertEqual({6}, {len(fields) for fields in violations})
        per_file, left = divmod(len(violations), len(names))
        self.assertEqual(0, left)
        self.assertEqual(
            sorted(flat_text(name) for name in names for _ in range(per_file)), sorted(f[1] for f in violations)
        )
        self.assertEqual(["SUMMARY", str(len(violations)), str(len(names))], lines[-1].split("\t")[:3])
        status, lines = self.check(*names, fix=True)
        fixed = [line.split("\t") for line in lines if line.startswith("FIXED\t")]
        self.assertEqual({4}, {len(fields) for fields in fixed})
        self.assertEqual(sorted({flat_text(name) for name in names}), sorted({fields[1] for fields in fixed}))
        self.assertEqual(0, len(fixed) % len(names))

    def test_a_refused_entry_holding_a_line_or_field_break_prints_one_refused_line(self) -> None:
        entries = [str(self.root / f"x{character}STOP\tthing.cs") for character in FIELD_BREAKS]
        status, lines = self.check(*entries)
        self.assertEqual(1, status)
        self.assertEqual([*("REFUSED" for _ in entries), "SUMMARY"], [line.split("\t")[0] for line in lines])
        self.assertEqual([flat_text(entry) for entry in entries], [line.split("\t")[1] for line in lines[:-1]])
        self.assertEqual({3}, {len(line.split("\t")) for line in lines[:-1]})

    def test_a_missing_file_holding_a_line_separator_fails_on_one_line(self) -> None:
        missing = self.root / "gone\u2028STOP.cs"
        status, lines = self.check(missing.name)
        self.assertEqual((1, [f"FAILED {flat_text(str(missing))} does not exist"]), (status, lines))


class CheckFilesPresenceTests(unittest.TestCase):
    """A listed file that is not there, or is a folder, is refused as missing; one whose stat fails raises."""

    @override
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        (self.root / "A.cs").write_text("class A\n{\n}\n", encoding="utf-8")
        self.lines: list[str] = []

    def check(self, *names: str) -> bool:
        return layout.check_files(self.root, list(names), False, self.lines.append)

    def test_a_present_file_is_checked(self) -> None:
        self.assertFalse(self.check("A.cs"))

    def test_a_file_that_is_not_there_is_refused_as_missing_and_a_folder_as_not_a_file(self) -> None:
        (self.root / "Folder.cs").mkdir()
        cases = [("Gone.cs", "does not exist"), ("Folder.cs", "is not a file")]
        for name, wording in cases:
            with self.subTest(name=name), self.assertRaises(layout.Failed) as raised:
                self.check("A.cs", name)
            self.assertEqual(f"{self.root / name} {wording}", str(raised.exception))
        self.assertEqual([], self.lines)

    @LINKABLE
    def test_a_file_that_is_a_link_to_nothing_is_refused_as_missing(self) -> None:
        (self.root / "Linked.cs").symlink_to(self.root / "Nowhere.cs")
        with self.assertRaises(layout.Failed) as raised:
            self.check("A.cs", "Linked.cs")
        self.assertEqual(f"{self.root / 'Linked.cs'} does not exist", str(raised.exception))
        self.assertEqual([], self.lines)

    def test_a_file_whose_stat_fails_is_refused_as_one_that_cannot_be_examined_never_as_missing(self) -> None:
        with stat_failing_at(self.root / "A.cs"), self.assertRaises(layout.Failed) as raised:
            self.check("A.cs")
        self.assertEqual(f"{self.root / 'A.cs'} cannot be examined: Access is denied", str(raised.exception))


SCRIPTS = Path(__file__).resolve().parent
# A status word as a docstring names one: opening a backquoted line, as in `FAILED <reason>`, or heading a row of a
# table of lines indented by four spaces.
DOCUMENTED_WORD = re.compile(r"`([A-Z][A-Z_]{2,})\b|^ {4}([A-Z][A-Z_]{2,})\s", re.MULTILINE)
PRINTED_WORD = re.compile(r"([A-Z][A-Z_]{2,})(?: |$)")


def documented_words(source: str) -> set[str]:
    """The status words a module's docstring names."""
    doc = ast.get_docstring(ast.parse(source), clean=False) or ""
    return {backquoted or tabled for backquoted, tabled in DOCUMENTED_WORD.findall(doc)}


def printed_words(source: str) -> set[str]:
    """The status words a module prints: the first argument of each `fact_line` call, and the word a text passed to
    `print` or `emit` opens with."""
    words: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name) or not node.args:
            continue
        first = node.args[0]
        if node.func.id == "fact_line" and isinstance(first, ast.Constant) and isinstance(first.value, str):
            words.add(first.value)
        elif node.func.id in ("print", "emit"):
            opening = first.values[0] if isinstance(first, ast.JoinedStr) and first.values else first
            if isinstance(opening, ast.Constant) and isinstance(opening.value, str):
                words.update(PRINTED_WORD.findall(opening.value)[:1])
    return words


def printed_by(module: str) -> set[str]:
    """The status words a script prints, itself or through a sibling script whose functions it calls."""
    source = (SCRIPTS / f"{module}.py").read_text(encoding="utf-8")
    siblings = {
        node.module
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.ImportFrom) and node.module and (SCRIPTS / f"{node.module}.py").is_file()
    }
    words = printed_words(source)
    for sibling in siblings:
        words |= printed_words((SCRIPTS / f"{sibling}.py").read_text(encoding="utf-8"))
    return words


@pytest.mark.parametrize("module", ["csharp_layout", "dotnet_format_targets", "msbuild_packages", "run_dotnet_format"])
def test_each_status_word_a_scripts_docstring_names_is_one_it_prints(module: str) -> None:
    named = documented_words((SCRIPTS / f"{module}.py").read_text(encoding="utf-8"))
    assert "FAILED" in named, "the docstring names its failure line"
    assert named - printed_by(module) == set()


def test_a_docstring_naming_a_status_word_nothing_prints_is_told_apart() -> None:
    source = (
        '"""It prints `DONE <file>`, `GHOST <file>`, and:\n\n    TABLED <x>\n"""\n'
        'print(fact_line("DONE", name))\nprint(f"TABLED {x}")\n'
    )
    assert documented_words(source) - printed_words(source) == {"GHOST"}
