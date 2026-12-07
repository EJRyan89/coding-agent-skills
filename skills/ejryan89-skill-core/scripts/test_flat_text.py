"""Regression tests for the one whitespace flattener the skills share."""

from __future__ import annotations

import sys
import unicodedata
import unittest
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from flat_text import REASON_CHARACTERS, document_line, fact_line, flat_text, reason_line, single_line


def code_points(text: str) -> str:
    """A test ID naming each character of `text` by its code point, since most are invisible."""
    return "+".join(f"U+{ord(character):04X}" for character in text)


class FlatTextTests(unittest.TestCase):
    def test_each_run_of_whitespace_becomes_one_space_and_the_ends_are_trimmed(self) -> None:
        self.assertEqual("a b c", flat_text(" \ta\r\n\n b\u2028\u00a0c \x0c"))

    def test_other_characters_are_kept(self) -> None:
        self.assertEqual('$x "q" `b` \u00e9 \u00a1 \ufffd', flat_text('$x "q" `b` \u00e9 \u00a1 \ufffd'))
        self.assertEqual("", flat_text(" \n\t\x1b "))


class ReasonLineTests(unittest.TestCase):
    def test_a_command_s_lines_are_one_line_and_nothing_printed_is_no_reason(self) -> None:
        self.assertEqual("error: one two", reason_line("error: one\r\n\x1b  two\n"))
        self.assertEqual("", reason_line(" \r\n\t\n"))

    def test_a_long_reason_keeps_its_start_or_with_end_its_end_and_marks_the_cut(self) -> None:
        text = "first " + "x" * 2000 + " last"
        start, finish = reason_line(text), reason_line(text, end=True)
        self.assertEqual(("first xxx", "..."), (start[:9], start[-3:]))
        self.assertEqual(("...", "x last"), (finish[:3], finish[-6:]))
        self.assertEqual(REASON_CHARACTERS + 3, len(start))
        self.assertEqual(REASON_CHARACTERS + 3, len(finish))
        exact = "y" * REASON_CHARACTERS
        self.assertEqual((exact, exact), (reason_line(exact), reason_line(exact, end=True)))


class SingleLineTests(unittest.TestCase):
    def test_spaces_and_other_whitespace_are_kept_and_only_the_end_is_trimmed(self) -> None:
        self.assertEqual("  Name:    value \u00a0x", single_line("  Name:    value \u00a0x  \t"))

    def test_it_flattens_the_characters_flat_text_does(self) -> None:
        text = " a\x1b\u2028 b  \u0085c\x7f "
        self.assertEqual(flat_text(text), " ".join(single_line(text).split()))


class FactLineTests(unittest.TestCase):
    def test_each_field_is_flattened_and_the_key_and_fields_are_joined_by_tabs(self) -> None:
        self.assertEqual("FILE\tsrc/a b.cs\t3\tNone", fact_line("FILE", " src/a\tb.cs\u2028", 3, None))
        self.assertEqual("SUMMARY", fact_line("SUMMARY"))

    def test_a_field_holding_any_line_or_field_break_stays_one_field_on_one_line(self) -> None:
        breaks = [chr(code) for code in range(0x3000) if len(f"a{chr(code)}b".splitlines()) == 2]
        for character in [*breaks, "\t"]:
            with self.subTest(character=code_points(character)):
                line = fact_line("FILE", f"x{character}STOP", f"y{character}z")
                self.assertEqual([line], line.splitlines())
                self.assertEqual(["FILE", "x STOP", "y z"], line.split("\t"))


@pytest.mark.parametrize(
    "separator", ["\n", "\r", "\v", "\f", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"], ids=code_points
)
def test_every_line_separator_splitlines_breaks_on_is_flattened(separator: str) -> None:
    assert f"a{separator}b".splitlines() == ["a", "b"]
    assert flat_text(f"a{separator}b") == "a b"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        *(
            pytest.param(f"a{control}b", "a b", id=code_points(control))
            for control in ("\x00", "\x07", "\x08", "\x1b", "\x7f", "\x80", "\x9b", "\x9f")
        ),
        pytest.param("x \x1b[31mred\x1b[0m", "x [31mred [0m", id="a-colour-sequence"),
    ],
)
def test_a_control_character_never_reaches_the_terminal(text: str, expected: str) -> None:
    assert expected == flat_text(text)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        *(
            pytest.param(f"a{unsafe}b", "a b", id=code_points(unsafe))
            for unsafe in ("\n", "\r\n", "\x1b", "\x7f", "\x85", "\x9b", "\u2028", "\u2029", "\t\x00")
        ),
        pytest.param("caf\ufffd  x\n", "caf\ufffd  x", id="inner-spaces-and-a-final-newline"),
    ],
)
def test_each_run_of_line_breaks_and_controls_becomes_one_space(text: str, expected: str) -> None:
    assert expected == single_line(text)


# The bidirectional embeddings, overrides, isolates, and marks, and the zero-width and invisible characters, each
# written as a literal escape independent of the code under test: Unicode's category Cf, which can reorder a line as a
# terminal or a chat renders it, or hide text between two visible characters.
FORMAT_CHARACTERS = {
    "\u202a": "\\u202a",
    "\u202b": "\\u202b",
    "\u202c": "\\u202c",
    "\u202d": "\\u202d",
    "\u202e": "\\u202e",
    "\u2066": "\\u2066",
    "\u2067": "\\u2067",
    "\u2068": "\\u2068",
    "\u2069": "\\u2069",
    "\u200e": "\\u200e",
    "\u200f": "\\u200f",
    "\u061c": "\\u061c",
    "\u200b": "\\u200b",
    "\u200c": "\\u200c",
    "\u200d": "\\u200d",
    "\u2060": "\\u2060",
    "\ufeff": "\\ufeff",
    "\u00ad": "\\u00ad",
    "\U000e0001": "\\U000e0001",
    "\U000e0041": "\\U000e0041",
}


@pytest.mark.parametrize(
    ("character", "visible"), list(FORMAT_CHARACTERS.items()), ids=list(map(code_points, FORMAT_CHARACTERS))
)
def test_a_format_character_is_shown_as_its_escape_by_every_line_function(character: str, visible: str) -> None:
    assert unicodedata.category(character) == "Cf"
    text = f"user{character}admin"
    expected = f"user{visible}admin"
    assert expected == flat_text(text)
    assert expected == single_line(text)
    assert expected == reason_line(text)
    assert f"KEY\t{expected}" == fact_line("KEY", text)


def test_no_format_character_reaches_a_line_raw() -> None:
    every = [chr(code) for code in range(0x110000) if unicodedata.category(chr(code)) == "Cf"]
    text = "x".join(every)
    for shown in (flat_text(text), single_line(text), reason_line(text), fact_line("K", text)):
        assert not [character for character in shown if unicodedata.category(character) == "Cf"], code_points(shown)


def test_a_shown_line_is_shown_again_unchanged_and_other_characters_are_kept() -> None:
    text = "\u202eabc\u202c caf\u00e9 \u00a1 \ufffd \U0001f600 \u05d0\u05d1"
    once = flat_text(text)
    assert once == "\\u202eabc\\u202c caf\u00e9 \u00a1 \ufffd \U0001f600 \u05d0\u05d1"
    assert once == flat_text(once) == single_line(once)


class DocumentLineTests(unittest.TestCase):
    def test_tabs_spaces_and_trailing_spaces_are_kept(self) -> None:
        # Two trailing spaces are a Markdown hard break, and a tab may indent a code block.
        self.assertEqual("\tcode  x\t  ", document_line("\tcode  x\t  "))
        self.assertEqual("", document_line(""))

    def test_each_line_break_and_other_control_but_the_tab_is_one_space_and_the_length_is_kept(self) -> None:
        # Every character str.splitlines breaks at, and every C0 and C1 control but the tab, named by Unicode's own
        # tables rather than by the pattern under test.
        unsafe = [
            chr(code)
            for code in range(0x3000)
            if code != 0x09 and (unicodedata.category(chr(code)) == "Cc" or len(f"a{chr(code)}b".splitlines()) == 2)
        ]
        self.assertIn("\u2028", unsafe)
        self.assertIn("\x1b", unsafe)
        for character in unsafe:
            with self.subTest(character=code_points(character)):
                self.assertEqual("a b", document_line(f"a{character}b"))
        self.assertEqual("a    b ", document_line("a\r\n\u2028\x1bb\x85"))
