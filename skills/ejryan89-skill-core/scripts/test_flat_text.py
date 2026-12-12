"""Regression tests for the one whitespace flattener the skills share."""

from __future__ import annotations

import sys
import unicodedata
import unittest
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from flat_text import (
    REASON_CHARACTERS,
    document_line,
    fact_line,
    flat_text,
    invisible,
    prints_as_is,
    reason_line,
    single_line,
)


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


# The characters of Unicode's Default_Ignorable_Code_Point property outside the format category, as its data files list
# them: the Variation_Selector property's (U+180B to U+180D, U+180F, U+FE00 to U+FE0F, and U+E0100 to U+E01EF) and the
# assigned ones of Other_Default_Ignorable_Code_Point (U+034F, U+115F, U+1160, U+17B4, U+17B5, U+3164, and U+FFA0),
# written as code points independent of the rule under test, which finds them by their names.
IGNORABLE_OUTSIDE_CF = frozenset(
    [
        *(0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x180B, 0x180C, 0x180D, 0x180F, 0x3164, 0xFFA0),
        *range(0xFE00, 0xFE10),
        *range(0xE0100, 0xE01F0),
    ]
)
# The versions of Unicode's character database the list above was checked against, in DerivedCoreProperties.txt: none
# from 15.0.0 to 17.0.0 adds a member outside Cf and Cn. A member a later version adds under another name, or in another
# category, would print raw while the list still matched, so a Python whose database is newer fails until it is checked.
CHECKED_UNICODE_VERSIONS = frozenset({"15.0.0", "15.1.0", "16.0.0", "17.0.0"})


def named(codes: set[int] | frozenset[int]) -> str:
    """The code points, each as U+XXXX and its Unicode name, for a failure message."""
    return ", ".join(f"U+{code:04X} {unicodedata.name(chr(code), '(unnamed)')}" for code in sorted(codes))


def test_the_invisible_characters_outside_cf_and_cn_are_the_default_ignorable_ones() -> None:
    assert unicodedata.unidata_version in CHECKED_UNICODE_VERSIONS, (
        f"Python's Unicode database is {unicodedata.unidata_version}: recheck IGNORABLE_OUTSIDE_CF and flat_text's "
        "IGNORABLE_NAME against Default_Ignorable_Code_Point in its DerivedCoreProperties.txt, then add the version "
        "to CHECKED_UNICODE_VERSIONS"
    )
    found = {
        code for code in range(0x110000) if unicodedata.category(chr(code)) not in {"Cf", "Cn"} and invisible(chr(code))
    }
    assert not IGNORABLE_OUTSIDE_CF - found, f"missed: {named(IGNORABLE_OUTSIDE_CF - found)}"
    assert not found - IGNORABLE_OUTSIDE_CF, f"found beyond the property: {named(found - IGNORABLE_OUTSIDE_CF)}"
    every_cf_and_cn = [chr(code) for code in range(0x110000) if unicodedata.category(chr(code)) in {"Cf", "Cn"}]
    assert all(map(invisible, every_cf_and_cn))
    # Visible characters a name family's words could reach: a gap filler, a blank braille cell, and a combining mark.
    assert not [character for character in "\ua8f9\U00016fe4\u2800\u0301a \u00a0" if invisible(character)]


# An invisible character of another category than Cf, and two code points Unicode reserves as default ignorable and
# has not assigned, each written as a literal escape independent of the code under test.
OTHER_INVISIBLES = {
    "\u034f": "\\u034f",
    "\u115f": "\\u115f",
    "\u1160": "\\u1160",
    "\u17b4": "\\u17b4",
    "\u180b": "\\u180b",
    "\u180f": "\\u180f",
    "\u3164": "\\u3164",
    "\uffa0": "\\uffa0",
    "\ufe00": "\\ufe00",
    "\U000e0100": "\\U000e0100",
    "\U000e01ef": "\\U000e01ef",
    "\u2065": "\\u2065",
    "\U000e0fff": "\\U000e0fff",
}


@pytest.mark.parametrize(
    ("character", "visible"), list(OTHER_INVISIBLES.items()), ids=list(map(code_points, OTHER_INVISIBLES))
)
def test_an_invisible_character_of_another_category_is_shown_as_its_escape(character: str, visible: str) -> None:
    text = f"user{character}admin"
    expected = f"user{visible}admin"
    assert expected == flat_text(text)
    assert expected == single_line(text)
    assert expected == reason_line(text)
    assert f"KEY\t{expected}" == fact_line("KEY", text)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param("I \u2764\ufe0f it", "I \u2764\ufe0f it", id="emoji-presentation-after-a-symbol"),
        pytest.param("x\ufe0e y", "x\ufe0e y", id="text-presentation-after-a-letter"),
        pytest.param("#\ufe0f\u20e3", "#\ufe0f\u20e3", id="keycap"),
        pytest.param("\ufe0fa", "\\ufe0fa", id="at-the-start"),
        pytest.param("a \ufe0fb", "a \\ufe0fb", id="after-a-space"),
        pytest.param("\u2764\ufe0f\ufe0fa", "\u2764\ufe0f\\ufe0fa", id="a-second-selector"),
        pytest.param("\u2764\ufe0f\ufe0e\ufe0fa", "\u2764\ufe0f\\ufe0e\\ufe0fa", id="a-run-of-selectors"),
        pytest.param("\u3164\ufe0fa", "\\u3164\\ufe0fa", id="after-a-filler"),
        pytest.param("\u200d\ufe0fa", "\\u200d\\ufe0fa", id="after-a-format-character"),
        pytest.param("a\x1b\ufe0fb", "a \\ufe0fb", id="after-a-control"),
        pytest.param("\u2764\ufe00a", "\u2764\\ufe00a", id="another-selector-after-a-symbol"),
        pytest.param("a\u0301\ufe0fb", "a\u0301\\ufe0fb", id="after-a-combining-mark"),
        pytest.param(
            "a\ufe0f\u0301\ufe0f\u0301\ufe0fb", "a\ufe0f\u0301\\ufe0f\u0301\\ufe0fb", id="selectors-between-marks"
        ),
        pytest.param("#\u20e3\ufe0f", "#\u20e3\\ufe0f", id="after-an-enclosing-mark"),
    ],
)
def test_one_presentation_selector_after_a_visible_character_is_kept(text: str, expected: str) -> None:
    assert expected == flat_text(text) == single_line(text)


# The code points Unicode reserves as default ignorable and has not assigned, which render as nothing where a renderer
# meets them; the other unassigned code points are left out of the test below only to keep it quick.
RESERVED_IGNORABLE = frozenset(
    [
        0x2065,
        *range(0xFFF0, 0xFFF9),
        0xE0000,
        *range(0xE0002, 0xE0020),
        *range(0xE0080, 0xE0100),
        *range(0xE01F0, 0xE1000),
    ]
)


def test_no_invisible_character_reaches_a_line_raw_but_a_kept_selector() -> None:
    every = [
        chr(code)
        for code in range(0x110000)
        if unicodedata.category(chr(code)) == "Cf" or code in IGNORABLE_OUTSIDE_CF or code in RESERVED_IGNORABLE
    ]
    selectors = {"\N{VARIATION SELECTOR-15}", "\N{VARIATION SELECTOR-16}"}
    for joiner in ("x", ""):
        text = joiner.join(every)
        for shown in (flat_text(text), single_line(text), reason_line(text), fact_line("K", text)):
            raw = [
                (index, character)
                for index, character in enumerate(shown)
                if unicodedata.category(character) in {"Cf", "Cn"} or ord(character) in IGNORABLE_OUTSIDE_CF
            ]
            kept = [
                (index, character) for index, character in raw if character in selectors and shown[index - 1] == "x"
            ]
            assert raw == kept, code_points("".join(character for _, character in raw))


def test_a_shown_line_is_shown_again_unchanged_and_other_characters_are_kept() -> None:
    text = "\u202eabc\u202c caf\u00e9 \u00a1 \ufffd \U0001f600 \u05d0\u05d1"
    once = flat_text(text)
    assert once == "\\u202eabc\\u202c caf\u00e9 \u00a1 \ufffd \U0001f600 \u05d0\u05d1"
    assert once == flat_text(once) == single_line(once)


PRINTS_AS_IS = [
    # (text, as is through single_line, as is through flat_text)
    pytest.param("/runs/run-1/a b", True, True, id="plain-path-with-one-space"),
    pytest.param("/runs/caf\u00e9/\u65e5\u672c", True, True, id="printable-letters"),
    pytest.param("/runs/a  b", True, False, id="two-spaces"),
    pytest.param("/runs/a\tb", False, False, id="tab"),
    pytest.param(" /tmp/a", True, False, id="leading-space"),
    pytest.param("/runs/a ", False, False, id="trailing-space"),
    pytest.param("/runs/a\nb", False, False, id="line-break"),
    pytest.param("/runs/a\x1bb", False, False, id="control"),
    pytest.param("/runs/a\u200db", False, False, id="format-character"),
    pytest.param("/runs/a\u034fb", False, False, id="grapheme-joiner"),
    pytest.param("/runs/a\u3164b", False, False, id="hangul-filler"),
    pytest.param("/runs/a\ufe00b", False, False, id="variation-selector"),
    pytest.param("/runs/a\U000e0001b", False, False, id="tag-character"),
    pytest.param("/runs/a\u0378b", False, False, id="unassigned"),
    pytest.param("/runs/\u2764\ufe0f", True, True, id="kept-presentation-selector"),
    pytest.param("\ufe0f/runs", False, False, id="presentation-selector-first"),
    pytest.param("/runs/a \ufe0f", False, False, id="presentation-selector-after-a-space"),
]


@pytest.mark.parametrize(("text", "through_single_line", "through_flat_text"), PRINTS_AS_IS)
def test_a_text_prints_as_is_only_when_the_line_shows_every_character_of_it_unchanged(
    text: str, through_single_line: bool, through_flat_text: bool
) -> None:
    assert prints_as_is(text) is through_single_line
    assert prints_as_is(text, single_line) is through_single_line
    assert prints_as_is(text, flat_text) is through_flat_text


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
