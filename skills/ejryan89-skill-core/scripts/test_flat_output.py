from __future__ import annotations

import contextlib
import io
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

import flat_output


def run(form: str, given: bytes) -> tuple[int, str]:
    """main's exit status and what it printed, given these bytes on stdin."""
    output = io.StringIO()
    stdin = SimpleNamespace(buffer=io.BytesIO(given))
    with mock.patch.object(sys, "stdin", stdin), contextlib.redirect_stdout(output):
        code = flat_output.main([form])
    return code, output.getvalue()


class LineTests(unittest.TestCase):
    def test_a_terminal_escape_and_a_bidirectional_override_are_shown_not_passed_through(self) -> None:
        code, printed = run("line", "error: \x1b[31mred\x1b[0m\r\n\u202eright to left\n".encode())
        self.assertEqual(0, code)
        self.assertEqual("error: [31mred [0m \\u202eright to left\n", printed)

    def test_lines_and_runs_of_whitespace_are_one_line_with_single_spaces(self) -> None:
        self.assertEqual((0, "one two three\n"), run("line", b"\n  one\n\n two \t three  \n"))

    def test_nothing_or_whitespace_alone_is_an_empty_line(self) -> None:
        self.assertEqual((0, "\n"), run("line", b""))
        self.assertEqual((0, "\n"), run("line", b" \n\t\n"))

    def test_a_byte_that_is_not_utf_8_is_the_replacement_character(self) -> None:
        self.assertEqual((0, "a \ufffd b\n"), run("line", b"a \xff b"))


class LinesTests(unittest.TestCase):
    def test_each_line_keeps_its_layout_and_shows_what_a_line_would_not(self) -> None:
        given = "error: \x1b[31mred\x1b[0m\r\n  \u202eright to left  \n\nlast".encode()
        code, printed = run("lines", given)
        self.assertEqual(0, code)
        self.assertEqual("error:  [31mred [0m\n  \\u202eright to left\n\nlast\n", printed)

    def test_one_final_line_feed_ends_the_last_line_and_adds_none(self) -> None:
        self.assertEqual((0, "a\nb\n"), run("lines", b"a\nb\n"))

    def test_a_line_separator_inside_a_line_is_a_space_and_never_a_line_of_its_own(self) -> None:
        self.assertEqual((0, "a b\n"), run("lines", "a\u2028b".encode()))

    def test_nothing_is_one_empty_line(self) -> None:
        self.assertEqual((0, "\n"), run("lines", b""))


class UsageTests(unittest.TestCase):
    def test_a_form_it_does_not_know_is_a_usage_error(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            flat_output.main(["words"])
        self.assertEqual(2, raised.exception.code)
