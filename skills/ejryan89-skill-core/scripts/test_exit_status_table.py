"""Regression tests for the one reader of an entry point's `Exit status:` table."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import exit_status_table
from exit_status_table import TableUnreadable, exit_table


class ExitTableTests(unittest.TestCase):
    def test_a_row_continues_on_lines_indented_further(self) -> None:
        table = (
            "Tool.\n\nExit status:\n  0    done, every\n       part of it\n  1    failed\n  130  cancelled\n\nMore.\n"
        )
        self.assertEqual({0: "done, every part of it", 1: "failed", 130: "cancelled"}, exit_table(table))

    def test_each_table_out_of_form_is_refused_with_why(self) -> None:
        for docstring, reason in (
            (None, "has no `Exit status:` table in its module docstring"),
            ("Tool.\n", "has no `Exit status:` table in its module docstring"),
            ("Exit status:\n  0  a\n\nExit status:\n  0  a\n", "has 2 `Exit status:` tables in its module docstring"),
            ("Exit status:\n  1  a\n  0  b\n", "names exit 0 after exit 1; list each code once, in ascending order"),
            ("Exit status:\n  1  a\n  1  b\n", "names exit 1 after exit 1"),
            ("Exit status:\n 0  a\n", "holds the line '0  a' in its exit table, which is no row"),
            ("Exit status:\n    a continuation first\n", "holds the line 'a continuation first'"),
            ("Exit status:\n\n", "has a `Exit status:` heading with no row below it"),
            (f"Exit status:\n  {'9' * 5000}  a\n", "names exit 9999"),
        ):
            with self.subTest(docstring=docstring), self.assertRaises(TableUnreadable) as raised:
                exit_table(docstring)
            self.assertTrue(str(raised.exception).startswith(reason), raised.exception)

    def test_the_form_is_pinned(self) -> None:
        # Independent literals for the form "Script results" in docs/adding-a-skill.md settles.
        self.assertEqual("Exit status:", exit_status_table.TABLE_HEADING)
        self.assertIsNotNone(exit_status_table.ROW.match("  2  a usage error"))
        self.assertIsNone(exit_status_table.ROW.match("   2  three spaces"))
        self.assertIsNone(exit_status_table.ROW.match("  2"))
        self.assertIsNotNone(exit_status_table.CONTINUATION.match("     more"))
        self.assertIsNone(exit_status_table.CONTINUATION.match("   three"))


class RowCodesTests(unittest.TestCase):
    def test_only_the_rows_under_an_exit_status_heading_are_read_each_by_its_index(self) -> None:
        lines = [
            "Steps:",
            "  1  read the tree",
            "  2  write it",
            "",
            "Exit status:",
            "  0  done",
            "  1  a row whose text",
            "     continues",
            "  3  a timeout",
            "",
            "  4  past the blank line that ends the table",
        ]
        self.assertEqual({5: "0", 6: "1", 8: "3"}, exit_status_table.row_codes(lines))

    def test_a_table_out_of_form_gives_the_rows_before_the_line_that_breaks_it(self) -> None:
        lines = [
            "    Exit status:",
            "      0  indented as a nested block",
            "Exit status:",
            "  2  usage",
            "prose",
            "  3  x",
        ]
        self.assertEqual({3: "2"}, exit_status_table.row_codes(lines))
        self.assertEqual({}, exit_status_table.row_codes(["Exit status:", "     continues with no row", "  0  done"]))
