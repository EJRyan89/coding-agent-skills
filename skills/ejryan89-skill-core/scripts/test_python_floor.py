"""Regression tests for the Python floor every entry point refuses an older interpreter at."""

from __future__ import annotations

import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import python_floor

REFUSAL = (
    "\nERROR: Python 3.14.0 or newer is required; this is Python {}.\n"
    'See "Installing the tools" in docs/installation.md.\n\n'
)


class FloorTests(unittest.TestCase):
    def test_the_floor_is_the_pinned_version(self) -> None:
        # A pinned contract value, which the Python row of docs/dependency-updates.md gives the policy for.
        self.assertEqual((3, 14, 0), python_floor.MINIMUM_PYTHON)

    def test_an_older_python_is_refused_with_the_floor_and_its_version_and_exit_1(self) -> None:
        for version, shown in (((3, 13, 18), "3.13.18"), ((3, 9, 6), "3.9.6"), ((2, 7, 18), "2.7.18")):
            with self.subTest(version=version):
                error = io.StringIO()
                with contextlib.redirect_stderr(error), self.assertRaises(SystemExit) as raised:
                    python_floor.require(version)
                self.assertEqual(1, raised.exception.code)
                self.assertEqual(REFUSAL.format(shown), error.getvalue())

    def test_only_the_first_three_fields_of_a_version_are_compared_and_shown(self) -> None:
        error = io.StringIO()
        with contextlib.redirect_stderr(error), self.assertRaises(SystemExit):
            python_floor.require((3, 13, 9, 7))
        self.assertEqual(REFUSAL.format("3.13.9"), error.getvalue())
        with contextlib.redirect_stderr(error):
            python_floor.require((3, 14, 0, 0))
        self.assertEqual(REFUSAL.format("3.13.9"), error.getvalue())

    def test_the_floor_and_newer_pass_and_write_nothing(self) -> None:
        for version in ((3, 14, 0), (3, 14, 1), (3, 15, 1), (4, 0, 0)):
            with self.subTest(version=version):
                error = io.StringIO()
                with contextlib.redirect_stderr(error):
                    python_floor.require(version)
                self.assertEqual("", error.getvalue())

    def test_with_no_version_it_reads_the_running_interpreter_s(self) -> None:
        error = io.StringIO()
        with contextlib.redirect_stderr(error):
            python_floor.require()
        self.assertEqual("", error.getvalue())
        older = (3, 13, 18, "final", 0)
        with (
            mock.patch.object(sys, "version_info", older),
            contextlib.redirect_stderr(error),
            self.assertRaises(SystemExit),
        ):
            python_floor.require()
        self.assertEqual(REFUSAL.format("3.13.18"), error.getvalue())
