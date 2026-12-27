"""Regression tests for the one set of the characters that end or expand a double-quoted argument."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path, PurePosixPath, PureWindowsPath

sys.path.insert(0, str(Path(__file__).resolve().parent))

import double_quotes
from flat_text import flat_text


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


class PassBackRefusalTests(unittest.TestCase):
    """What a script asks of a value before it prints one a later command takes back in double quotes."""

    UNPRINTED = "holds a character a line shows only as a space or an escape, or ends in whitespace a line drops"

    def test_each_quote_break_and_a_backslash_is_named(self) -> None:
        for character, name in {**double_quotes.QUOTE_BREAKS, "\\": "a backslash"}.items():
            reason = f"holds {name}, which a command cannot pass back in double quotes"
            with self.subTest(character=character):
                self.assertEqual(reason, double_quotes.pass_back_refusal(f"src/My {character}App.sln"))
                self.assertEqual(reason, double_quotes.pass_back_refusal(PurePosixPath(f"/src/My {character}App.sln")))

    def test_a_value_a_line_does_not_print_as_it_is_is_refused_first(self) -> None:
        for value in ("two\nlines", "zero\u200dwidth", "trailing ", "$zero\u200dwidth"):
            with self.subTest(value=ascii(value)):
                self.assertEqual(self.UNPRINTED, double_quotes.pass_back_refusal(value))
        # Each caller names the flattener its line goes through: fact_line's makes a run of spaces one.
        self.assertIsNone(double_quotes.pass_back_refusal("two  spaces"))
        self.assertEqual(self.UNPRINTED, double_quotes.pass_back_refusal("two  spaces", flat_text))

    def test_a_value_a_line_prints_and_double_quotes_keep_passes_back(self) -> None:
        for value in ("src/My App (dev)/All.sln", "it's 100% ~ #1 & {more}; !", ""):
            with self.subTest(value=value):
                self.assertIsNone(double_quotes.pass_back_refusal(value))

    def test_a_windows_path_s_separators_are_no_backslash_its_name_holds(self) -> None:
        self.assertIsNone(double_quotes.pass_back_refusal(PureWindowsPath("C:\\My Repos\\App")))
        self.assertEqual(
            "holds a dollar sign, which a command cannot pass back in double quotes",
            double_quotes.pass_back_refusal(PureWindowsPath("C:\\My Repos\\$App")),
        )
        # Only a POSIX name can hold one, and a path's text no longer says which it is.
        held = "holds a backslash, which a command cannot pass back in double quotes"
        self.assertEqual(held, double_quotes.pass_back_refusal(PurePosixPath("/repos/a\\b")))
        self.assertEqual(held, double_quotes.pass_back_refusal("C:\\My Repos"))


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
