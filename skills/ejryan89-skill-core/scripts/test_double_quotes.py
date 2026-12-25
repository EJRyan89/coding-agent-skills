"""Regression tests for the one set of the characters that end or expand a double-quoted argument."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import double_quotes


class QuoteBreakTests(unittest.TestCase):
    def test_each_character_bash_or_powershell_ends_or_expands_a_double_quoted_argument_at_is_named(self) -> None:
        # Bash expands `$` and a backtick inside double quotes and ends them at `"`; PowerShell does the same and also
        # reads each curly double quote, U+201C, U+201D, and U+201E, as `"`.
        self.assertEqual(
            {
                '"': "a double quote",
                "\u201c": "a curly double quote",
                "\u201d": "a curly double quote",
                "\u201e": "a curly double quote",
                "`": "a backtick",
                "$": "a dollar sign",
            },
            double_quotes.QUOTE_BREAKS,
        )


class UnsafeArgumentTests(unittest.TestCase):
    def test_the_screen_matches_each_quote_break_a_backslash_and_each_control_character_or_line_separator(self) -> None:
        refused = ['"', "\u201c", "\u201d", "\u201e", "`", "$", "\\", "\x00", "\t", "\n", "\r", "\x1f", "\x7f", "\x85"]
        refused += ["\x9f", "\u2028", "\u2029"]
        for character in refused:
            with self.subTest(character=character):
                self.assertIsNotNone(double_quotes.UNSAFE_ARGUMENT.search(f"text {character} text"))
        for character in double_quotes.QUOTE_BREAKS:
            with self.subTest(quote_break=character):
                self.assertIsNotNone(double_quotes.UNSAFE_ARGUMENT.search(character), "built from the one set")
        for kept in ("plain words, a comma; a colon: and 'single quotes'", "caf\u00e9 \u2014 5 dollars", "-x", " "):
            with self.subTest(kept=kept):
                self.assertIsNone(double_quotes.UNSAFE_ARGUMENT.search(kept))

    def test_the_screen_names_what_it_matches(self) -> None:
        self.assertEqual(
            "quotes, backticks, dollar signs, backslashes, the line separators U+2028 and U+2029, or control "
            "characters such as tabs and line breaks",
            double_quotes.UNSAFE_TEXT,
        )
