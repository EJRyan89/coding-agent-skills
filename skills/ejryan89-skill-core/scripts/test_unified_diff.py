"""Regression tests for the one reader of the files a unified diff changes."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from typing import override

sys.path.insert(0, str(Path(__file__).resolve().parent))

import unified_diff


class ReadFilesTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "snapshot"
        self.root.mkdir()

    def test_headers_are_read_only_before_a_file_s_first_hunk(self) -> None:
        diff = (
            'diff --git "a/tools/r\\303\\251sum\\303\\251.py" "b/tools/r\\303\\251sum\\303\\251.py"\n'
            'index 1111111..2222222 100644\n--- "a/tools/r\\303\\251sum\\303\\251.py"\n'
            '+++ "b/tools/r\\303\\251sum\\303\\251.py"\n'
            '@@ -1,2 +1,3 @@\n x = 1\n--- "gone\n+++ "oops\n+++ b/tools/elsewhere.py\n'
        )
        files, refused = unified_diff.read_files(diff, self.root)
        self.assertEqual([], refused)
        self.assertEqual(
            [("tools/résumé.py", "tools/résumé.py", self.root.resolve() / "tools" / "résumé.py")],
            [(file.old, file.new, file.head) for file in files],
        )
        self.assertEqual(
            ("@@ -1,2 +1,3 @@", " x = 1", '--- "gone', '+++ "oops', "+++ b/tools/elsewhere.py", ""), files[0].lines
        )

    def test_a_rename_names_its_old_path_and_its_new_and_an_added_or_deleted_file_one_side(self) -> None:
        diff = (
            "diff --git a/a/old.py b/a/new.py\nsimilarity index 100%\nrename from a/old.py\nrename to a/new.py\n"
            "diff --git a/b.py b/b.py\nnew file mode 100644\n--- /dev/null\n+++ b/b.py\n@@ -0,0 +1 @@\n+x\n"
            "diff --git a/c.py b/c.py\ndeleted file mode 100644\n--- a/c.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-x\n"
            "diff --git a/d.py b/d.py\nold mode 100644\nnew mode 100755\n"
        )
        files, refused = unified_diff.read_files(diff, self.root)
        self.assertEqual([], refused)
        self.assertEqual(
            [("a/old.py", "a/new.py", "a/new.py"), (None, "b.py", "b.py"), ("c.py", None, "c.py")],
            [(file.old, file.new, file.path) for file in files],
        )
        self.assertIsNone(files[2].head)

    def test_a_copy_with_no_patch_names_its_source_and_its_target(self) -> None:
        # As code-review-core's files_diff writes a copy GitHub's files API gives no patch for: only the copy lines name
        # it, whether or not its names are the same length.
        diff = (
            "diff --git a/app/a.py b/app/longer_name.py\ncopy from app/a.py\ncopy to app/longer_name.py\n"
            'diff --git a/x.py "b/r\\303\\251sum\\303\\251.py"\ncopy from x.py\ncopy to "r\\303\\251sum\\303\\251.py"\n'
            "diff --git a/y.py b/z.py\ncopy from y.py\ncopy to z.py\n"
        )
        files, refused = unified_diff.read_files(diff, self.root)
        self.assertEqual([], refused)
        self.assertEqual(
            [
                ("app/a.py", "app/longer_name.py", self.root.resolve() / "app" / "longer_name.py"),
                ("x.py", "résumé.py", self.root.resolve() / "résumé.py"),
                ("y.py", "z.py", self.root.resolve() / "z.py"),
            ],
            [(file.old, file.new, file.head) for file in files],
        )
        self.assertEqual([(), (), ()], [file.lines for file in files])

    def test_a_copy_whose_source_could_land_outside_the_root_is_left_out_and_refused(self) -> None:
        diff = (
            "diff --git a/x b/x\ncopy from ../outside.py\ncopy to tools/inside.py\n"
            "diff --git a/x b/x\ncopy from tools/inside.py\ncopy to ../outside.py\n"
        )
        files, refused = unified_diff.read_files(diff, self.root)
        self.assertEqual(([], ["../outside.py"]), (files, refused))

    def test_a_file_with_no_hunk_has_no_lines_and_one_with_a_hunk_its_lines_from_the_header_on(self) -> None:
        diff = (
            "diff --git a/a/old.py b/a/new.py\nsimilarity index 100%\nrename from a/old.py\nrename to a/new.py\n"
            "diff --git a/b.py b/b.py\nindex 1..2 100644\n--- a/b.py\n+++ b/b.py\n@@ -1 +1 @@\n-x\n+y\n"
        )
        files, _ = unified_diff.read_files(diff, self.root)
        self.assertEqual([(), ("@@ -1 +1 @@", "-x", "+y", "")], [file.lines for file in files])

    def test_a_file_any_of_whose_paths_could_land_outside_the_root_is_left_out_and_refused_once(self) -> None:
        sections = [
            "diff --git a/x b/x\nrename from ../outside.py\nrename to tools/inside.py\n",
            "diff --git a/x b/x\nrename from ../outside.py\nrename to tools/inside.py\n",
            "diff --git a/x b/x\n--- a/kept.py\n+++ b/kept.py\n@@ -1 +1 @@\n-a\n+b\n",
        ]
        files, refused = unified_diff.read_files("".join(sections), self.root)
        self.assertEqual(["../outside.py"], refused)
        self.assertEqual(["kept.py"], [file.path for file in files])
        self.assertEqual(("@@ -1 +1 @@", "-a", "+b", ""), files[0].lines)

    def test_a_crlf_diff_reads_as_an_lf_one_and_text_before_any_file_is_no_file(self) -> None:
        diff = "preamble\r\ndiff --git a/k.py b/k.py\r\n--- a/k.py\r\n+++ b/k.py\r\n@@ -1 +1 @@\r\n-a\r\n+b\r\n"
        files, refused = unified_diff.read_files(diff, self.root)
        self.assertEqual(([], ["k.py"]), (refused, [file.path for file in files]))
        self.assertEqual(("@@ -1 +1 @@", "-a", "+b", ""), files[0].lines)
