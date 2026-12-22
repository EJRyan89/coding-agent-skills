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
