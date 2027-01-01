"""Regression tests for the reader of the files a unified diff changes."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from typing import override

sys.path.insert(0, str(Path(__file__).resolve().parent))

import unified_diff
from diff_paths import DiffPathError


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

    def test_a_rename_names_its_old_path_and_its_new_an_added_or_deleted_file_one_side_and_a_mode_change_both(
        self,
    ) -> None:
        diff = (
            "diff --git a/a/old.py b/a/new.py\nsimilarity index 100%\nrename from a/old.py\nrename to a/new.py\n"
            "diff --git a/b.py b/b.py\nnew file mode 100644\n--- /dev/null\n+++ b/b.py\n@@ -0,0 +1 @@\n+x\n"
            "diff --git a/c.py b/c.py\ndeleted file mode 100644\n--- a/c.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-x\n"
            "diff --git a/d.py b/d.py\nold mode 100644\nnew mode 100755\n"
        )
        files, refused = unified_diff.read_files(diff, self.root)
        self.assertEqual([], refused)
        self.assertEqual(
            [
                ("a/old.py", "a/new.py", "a/new.py"),
                (None, "b.py", "b.py"),
                ("c.py", None, "c.py"),
                ("d.py", "d.py", "d.py"),
            ],
            [(file.old, file.new, file.path) for file in files],
        )
        self.assertIsNone(files[2].head)
        self.assertEqual([None] * 4, [file.copied_from for file in files])

    def test_a_block_only_its_diff_git_line_names_is_read_by_that_line_s_path(self) -> None:
        # An empty or a binary file added or deleted, as git writes it with no `---` or `+++` line, and an added or a
        # removed entry GitHub's files API lists with no patch, as code-review-core's files_diff writes it.
        diff = (
            "diff --git a/tools/empty.py b/tools/empty.py\ndeleted file mode 100644\nindex e69de29..0000000\n"
            "diff --git a/tools/big.py b/tools/big.py\nnew file mode 100644\n"
            "diff --git a/tools/gone.py b/tools/gone.py\ndeleted file mode 100644\n"
            "diff --git a/img/logo.png b/img/logo.png\nnew file mode 100644\nindex 0000000..1234567\n"
            "Binary files /dev/null and b/img/logo.png differ\n"
            'diff --git "a/docs/r\\303\\251sum\\303\\251.md" "b/docs/r\\303\\251sum\\303\\251.md"\n'
            "new file mode 100644\n"
            "diff --git a/a b/c b/a b/c\nnew file mode 100644\n"
        )
        files, refused = unified_diff.read_files(diff, self.root)
        self.assertEqual([], refused)
        self.assertEqual(
            [
                ("tools/empty.py", None, None),
                (None, "tools/big.py", self.root.resolve() / "tools" / "big.py"),
                ("tools/gone.py", None, None),
                (None, "img/logo.png", self.root.resolve() / "img" / "logo.png"),
                (None, "docs/résumé.md", self.root.resolve() / "docs" / "résumé.md"),
                (None, "a b/c", self.root.resolve() / "a b" / "c"),
            ],
            [(file.old, file.new, file.head) for file in files],
        )
        self.assertEqual([()] * 6, [file.lines for file in files])

    def test_a_path_only_a_diff_git_line_names_that_could_land_outside_the_root_is_left_out_and_refused(self) -> None:
        diff = "diff --git a/../outside.py b/../outside.py\nnew file mode 100644\n"
        self.assertEqual(([], ["../outside.py"]), unified_diff.read_files(diff, self.root))

    def test_a_quoted_diff_git_name_that_ends_in_a_backslash_is_placed_and_its_path_judged(self) -> None:
        # Git writes the name's backslash as two before its closing quote, so that quote ends the name; the path is
        # then placed and refused as one no snapshot holds, rather than the block refused as one no line places.
        diff = 'diff --git "a/back\\\\" "b/back\\\\"\nnew file mode 100644\n'
        self.assertEqual(([], ["back\\"]), unified_diff.read_files(diff, self.root))

    def test_a_block_no_line_places_is_refused_rather_than_passed_over(self) -> None:
        for diff in (
            # Names of different lengths, with no header naming either: git writes no such block.
            "diff --git a/tools/a.py b/tools/longer.py\nindex 1111111..2222222 100644\n",
            # A copy whose target no line names.
            "diff --git a/tools/a.py b/tools/a.py\ncopy from tools/a.py\n",
            # A `diff --git` line cut off part way.
            "diff --git a/tools/a.p",
            # A name holding ` b/`, which splits only where both names are one length (`a b/c` is read above).
            "diff --git a/a b/c b/a b/cd\nnew file mode 100644\n",
        ):
            with self.subTest(diff=diff), self.assertRaisesRegex(DiffPathError, "without a resolvable path"):
                unified_diff.read_files(diff, self.root)

    def test_a_copy_is_an_added_file_at_its_target_that_names_its_source(self) -> None:
        # As code-review-core's files_diff writes a copy GitHub's files API lists, with no patch, when only the copy
        # lines name it, whether or not its names are the same length, and with one, where its `---` line names the
        # source too. The source stays, so the copy removes and renames nothing.
        diff = (
            "diff --git a/app/a.py b/app/longer_name.py\ncopy from app/a.py\ncopy to app/longer_name.py\n"
            'diff --git a/x.py "b/r\\303\\251sum\\303\\251.py"\ncopy from x.py\ncopy to "r\\303\\251sum\\303\\251.py"\n'
            "diff --git a/y.py b/z.py\ncopy from y.py\ncopy to z.py\n"
            "diff --git a/s.py b/t.py\ncopy from s.py\ncopy to t.py\n--- a/s.py\n+++ b/t.py\n@@ -1 +1 @@\n-a\n+b\n"
        )
        files, refused = unified_diff.read_files(diff, self.root)
        self.assertEqual([], refused)
        self.assertEqual(
            [
                (None, "app/a.py", "app/longer_name.py", self.root.resolve() / "app" / "longer_name.py"),
                (None, "x.py", "résumé.py", self.root.resolve() / "résumé.py"),
                (None, "y.py", "z.py", self.root.resolve() / "z.py"),
                (None, "s.py", "t.py", self.root.resolve() / "t.py"),
            ],
            [(file.old, file.copied_from, file.new, file.head) for file in files],
        )
        self.assertEqual([(), (), (), ("@@ -1 +1 @@", "-a", "+b", "")], [file.lines for file in files])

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

    def test_only_the_header_line_files_diff_writes_marks_a_file_s_patch_as_left_out(self) -> None:
        note = "GitHub gives no patch for this file's changed lines"
        self.assertEqual(note, unified_diff.PATCH_LEFT_OUT_NOTE)
        for title, block, left_out in (
            ("modified", f"diff --git a/x.py b/x.py\n{note}\n", True),
            ("CRLF", f"diff --git a/x.py b/x.py\r\n{note}\r\n", True),
            ("added", f"diff --git a/x.py b/x.py\nnew file mode 100644\n{note}\n", True),
            ("deleted", f"diff --git a/x.py b/x.py\ndeleted file mode 100644\n{note}\n", True),
            ("renamed", f"diff --git a/o.py b/x.py\nrename from o.py\nrename to x.py\n{note}\n", True),
            ("copied", f"diff --git a/o.py b/x.py\ncopy from o.py\ncopy to x.py\n{note}\n", True),
            # What a header alone says otherwise.
            ("empty", "diff --git a/x.py b/x.py\nnew file mode 100644\n", False),
            ("mode change", "diff --git a/x.py b/x.py\nold mode 100644\nnew mode 100755\n", False),
            ("pure rename", "diff --git a/o.py b/x.py\nrename from o.py\nrename to x.py\n", False),
            ("binary", "diff --git a/x.py b/x.py\nBinary files a/x.py and b/x.py differ\n", False),
            # The author writes a file's lines and its name, which never make a header line of the note's own.
            ("content", f"diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-{note}\n+{note}\n", False),
            ("bare content", f"diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n{note}\n", False),
            ("name", f"diff --git a/{note} b/{note}\nnew file mode 100644\n", False),
            ("new name", f"diff --git a/o b/{note}\nrename from o\nrename to {note}\n", False),
            ("quoted name", f'diff --git "a/x\\n{note}\\n" "b/x\\n{note}\\n"\nnew file mode 100644\n', False),
            ("longer line", f"diff --git a/x.py b/x.py\n{note}, and more\n", False),
        ):
            with self.subTest(title):
                # A file after it is read on its own.
                files, refused = unified_diff.read_files(
                    block + "diff --git a/z.py b/z.py\nnew file mode 100644\n", self.root
                )
                refusable = title == "quoted name"  # no snapshot holds a name with a line break
                self.assertEqual(
                    [*([] if refusable else [left_out]), False], [file.left_out for file in files], refused
                )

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

    def test_a_byte_order_mark_at_the_start_is_left_off_so_the_first_file_is_read(self) -> None:
        for diff, expected in (
            ("\ufeffdiff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n", ("x.py", "x.py")),
            # With no `---` or `+++` line, only the `diff --git` line the mark stood before names the file.
            ("\ufeffdiff --git a/y.py b/y.py\nnew file mode 100644\n", (None, "y.py")),
        ):
            with self.subTest(diff=diff):
                files, refused = unified_diff.read_files(diff, self.root)
                self.assertEqual(([], [expected]), (refused, [(file.old, file.new) for file in files]))

    def test_text_before_the_first_diff_git_line_is_a_file_only_where_a_header_line_names_one(self) -> None:
        files, refused = unified_diff.read_files(
            "--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\ndiff --git a/y.py b/y.py\nnew file mode 100644\n",
            self.root,
        )
        self.assertEqual([], refused)
        self.assertEqual([("x.py", "x.py"), (None, "y.py")], [(file.old, file.new) for file in files])
        self.assertEqual(("@@ -1 +1 @@", "-a", "+b", ""), files[0].lines)
        # A copy there that names no target is refused, as in any block.
        with self.assertRaisesRegex(DiffPathError, "a copy naming no target"):
            unified_diff.read_files("copy from tools/a.py\ndiff --git a/y.py b/y.py\nnew file mode 100644\n", self.root)

    def test_a_rename_naming_no_target_is_refused_as_a_copy_naming_none_is(self) -> None:
        # git writes `rename to` beside every `rename from`; a block holding only the source would otherwise read as
        # the file's deletion, so its new content would be passed over.
        for diff in (
            "diff --git a/a.py b/b.py\nsimilarity index 100%\nrename from a.py\n",
            "diff --git a/a.py b/b.py\nrename from a.py\n--- a/a.py\n@@ -1 +1 @@\n-a\n+b\n",
            "rename from tools/a.py\ndiff --git a/y.py b/y.py\nnew file mode 100644\n",
        ):
            with self.subTest(diff=diff), self.assertRaisesRegex(DiffPathError, "a rename naming no target"):
                unified_diff.read_files(diff, self.root)
        # A rename whose target a `+++` line names is read as that target.
        files, refused = unified_diff.read_files(
            "diff --git a/a.py b/b.py\nrename from a.py\n--- a/a.py\n+++ b/b.py\n@@ -1 +1 @@\n-a\n+b\n", self.root
        )
        self.assertEqual(([], [("a.py", "b.py")]), (refused, [(file.old, file.new) for file in files]))

    def test_a_crlf_diff_reads_as_an_lf_one_and_text_before_any_file_is_no_file(self) -> None:
        diff = "preamble\r\ndiff --git a/k.py b/k.py\r\n--- a/k.py\r\n+++ b/k.py\r\n@@ -1 +1 @@\r\n-a\r\n+b\r\n"
        files, refused = unified_diff.read_files(diff, self.root)
        self.assertEqual(([], ["k.py"]), (refused, [file.path for file in files]))
        self.assertEqual(("@@ -1 +1 @@", "-a", "+b", ""), files[0].lines)


class RefusalLineTests(unittest.TestCase):
    def test_a_refused_path_is_named_on_one_line_by_its_json_form(self) -> None:
        self.assertEqual(
            'REFUSED "tools\\\\..\\\\outside.py": a path that could name a file outside the snapshot, so no line of it '
            "was read; judge it from the diff",
            unified_diff.refusal_line("tools\\..\\outside.py", "no line of it was read"),
        )
        self.assertTrue(unified_diff.refusal_line("a\u2028b", "nothing").startswith('REFUSED "a\\u2028b": '))

    def test_the_lines_naming_what_went_unread_stay_within_their_bound_and_count_the_rest(self) -> None:
        # An author writes the paths a condition refuses, so the lines naming them are bounded, and a reviewer still
        # learns how many more there were, however long one path is.
        line = unified_diff.refusal_line("a" * 100, "nothing")
        fitting = unified_diff.UNREAD_BYTES // (len(line) + 1)
        written = unified_diff.unread_lines([line] * (fitting + 3))
        self.assertEqual(f"{line}\n" * fitting + "OMITTED 3 more files not read\n", written)
        self.assertLessEqual(len(written.encode("utf-8")) - len("OMITTED 3 more files not read\n"), 4096)
        self.assertEqual("OMITTED 1 more files not read\n", unified_diff.unread_lines(["x" * 5000]))
        # A line that fills the bound exactly, with its line break, is kept; one byte more is not.
        exact = "x" * (unified_diff.UNREAD_BYTES - 1)
        self.assertEqual(f"{exact}\n", unified_diff.unread_lines([exact]))
        self.assertEqual("OMITTED 1 more files not read\n", unified_diff.unread_lines([exact + "x"]))
        self.assertEqual(f"{line}\n", unified_diff.unread_lines([line]))
        self.assertEqual("", unified_diff.unread_lines([]))
