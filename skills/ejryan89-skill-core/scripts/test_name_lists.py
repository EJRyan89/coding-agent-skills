"""Regression tests for the one quoting of names a printed sentence lists."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from name_lists import listed_name, listed_names, quoted


class ListedNameTests(unittest.TestCase):
    def test_a_name_holding_a_separator_a_quote_or_leading_and_is_quoted_and_any_other_is_as_it_is(self) -> None:
        for name, shown in (
            ("a, b.md", '"a, b.md"'),
            ("a,b.md", '"a,b.md"'),
            ("x; y", '"x; y"'),
            ('say "hi".md', '"say \\"hi\\".md"'),
            ("and 2 more", '"and 2 more"'),
            ("plain/path.md", "plain/path.md"),
            ("android.md", "android.md"),
            ("band and more", "band and more"),
        ):
            with self.subTest(name=name):
                self.assertEqual(shown, listed_name(name))

    def test_a_name_its_line_shows_beginning_with_and_is_quoted(self) -> None:
        # flat_text drops leading whitespace, so the name would read as the count of the rest; as it is, it keeps it.
        self.assertEqual('" and 2 more"', listed_name(" and 2 more"))
        self.assertEqual(" and 2 more", listed_name(" and 2 more", str))

    def test_the_line_given_decides_how_the_name_s_spaces_and_breaks_are_shown(self) -> None:
        self.assertEqual("a b.md", listed_name("a  b.md"))
        self.assertEqual("a  b.md ", listed_name("a  b.md ", str))
        self.assertEqual("a\nb", listed_name("a\nb", str))
        self.assertEqual('"a,\\nb"', listed_name("a,\nb"))
        self.assertEqual("a\\u202eb", listed_name("a\u202eb"))

    def test_a_byte_that_is_not_utf8_is_u_fffd_inside_the_quotes(self) -> None:
        # GitClient decodes a path's bytes with surrogateescape, which JSON cannot hold.
        self.assertEqual('"a, \ufffd.md"', listed_name("a, \udcff.md"))
        self.assertEqual('"\ufffd"', quoted("\udcff"))

    def test_a_lone_surrogate_a_windows_file_name_may_hold_is_u_fffd_inside_the_quotes(self) -> None:
        # A Windows file name is UTF-16 that may hold a lone surrogate, which os.fsdecode keeps and JSON cannot hold.
        for lone in ("\ud800", "\udbff", "\udc00", "\udc7f", "\udfff"):
            with self.subTest(lone=f"U+{ord(lone):04X}"):
                self.assertEqual('"\ufffd"', quoted(lone))
                self.assertEqual('"a, \ufffd.md"', listed_name(f"a, {lone}.md"))


class ListedNamesTests(unittest.TestCase):
    def test_names_are_joined_each_reading_as_one(self) -> None:
        self.assertEqual('"a, b.md", c.md', listed_names(["a, b.md", "c.md"]))
        self.assertEqual("", listed_names([]))

    def test_past_the_limit_the_rest_are_counted(self) -> None:
        self.assertEqual("a, b, and 3 more", listed_names(["a", "b", "c", "d", "e"], limit=2))
        self.assertEqual("a, b", listed_names(["a", "b"], limit=2))
        self.assertEqual("a, b  c", listed_names(iter(["a", "b  c"]), limit=5, line=str))
