"""Fixture tests for tests/validation/runtime_tables.py.

The policy fails on a table marked as holding one value per runtime that leaves a catalogued runtime out without
saying why, names a runtime the catalogue does not hold, or cannot be read, and on an allowance that excuses nothing;
it passes on a complete table, a stated absence, and a dictionary no one marked.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from runtime_tables import marked_tables, runtime_table_problems, unfound_tables
from validation_support import write_fixture_tree

# The catalogue every fixture is judged against, written out here rather than read from runtime_support.py.
CATALOGUE = ("alpha", "beta", "gamma")
MARKER_MODULE = "skills/ejryan89-skill-core/scripts/runtime_support.py"
CONSUMER = "tools/consumer.py"


class RuntimeTableFixtures(unittest.TestCase):
    def problems(self, files: dict[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, files)
            return runtime_table_problems(root, CATALOGUE)

    def tables(self, files: dict[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, files)
            return marked_tables(root)

    def consumer(self, text: str) -> list[str]:
        return self.problems({CONSUMER: "from runtime_support import RuntimeTable\n\n" + text})

    def test_a_complete_marked_table_passes(self) -> None:
        self.assertEqual([], self.consumer('PAGES: RuntimeTable[str] = {"alpha": "a", "beta": "b", "gamma": "c"}\n'))

    def test_a_marked_table_missing_a_runtime_fails(self) -> None:
        self.assertEqual(
            [
                f"{CONSUMER}:3 PAGES has no entry for gamma; add one, or state why it has none as "
                'RUNTIME_ALLOWED["PAGES gamma"]'
            ],
            self.consumer('PAGES: RuntimeTable[str] = {"alpha": "a", "beta": "b"}\n'),
        )

    def test_a_stated_absence_passes(self) -> None:
        self.assertEqual(
            [],
            self.consumer(
                'RUNTIME_ALLOWED = {"PAGES gamma": "gamma has no support page"}\n'
                'PAGES: RuntimeTable[str] = {"alpha": "a", "beta": "b"}\n'
            ),
        )

    def test_a_key_the_catalogue_does_not_hold_fails(self) -> None:
        self.assertEqual(
            [
                f"{CONSUMER}:3 PAGES names 'delta', which is not a catalogued runtime; key it by a runtime "
                "runtime_support.RUNTIMES names"
            ],
            self.consumer('PAGES: RuntimeTable[str] = {"alpha": "a", "beta": "b", "gamma": "c", "delta": "d"}\n'),
        )

    def test_a_key_given_twice_fails(self) -> None:
        self.assertEqual(
            [f"{CONSUMER}:3 PAGES names 'beta' twice"],
            self.consumer('PAGES: RuntimeTable[str] = {"alpha": "a", "beta": "b", "gamma": "c", "beta": "e"}\n'),
        )

    def test_a_marked_table_that_is_not_a_literal_with_string_keys_fails(self) -> None:
        for value in ('{runtime: "a" for runtime in ("alpha", "beta", "gamma")}', '{ALPHA: "a", "beta": "b"}'):
            with self.subTest(value=value):
                self.assertEqual(
                    [
                        f"{CONSUMER}:3 PAGES is a runtime table but not a dict display keyed by string literals; "
                        "write it as one, so the runtimes it holds can be read"
                    ],
                    self.consumer(f"PAGES: RuntimeTable[str] = {value}\n"),
                )

    def test_an_allowance_for_a_runtime_the_table_holds_fails(self) -> None:
        self.assertEqual(
            [f"{CONSUMER}: RUNTIME_ALLOWED allows 'PAGES beta', but PAGES has an entry for beta; remove the allowance"],
            self.consumer(
                'RUNTIME_ALLOWED = {"PAGES beta": "stale", "PAGES gamma": "gamma has no page"}\n'
                'PAGES: RuntimeTable[str] = {"alpha": "a", "beta": "b"}\n'
            ),
        )

    def test_an_allowance_naming_no_marked_table_or_no_runtime_fails(self) -> None:
        self.assertEqual(
            [
                f"{CONSUMER}: RUNTIME_ALLOWED allows 'OTHER gamma', which names no runtime table of this module",
                f"{CONSUMER}: RUNTIME_ALLOWED allows 'PAGES', which names no runtime table of this module",
                f"{CONSUMER}: RUNTIME_ALLOWED allows 'PAGES delta', which names no catalogued runtime",
            ],
            self.consumer(
                'RUNTIME_ALLOWED = {"OTHER gamma": "r", "PAGES delta": "r", "PAGES": "r"}\n'
                'PAGES: RuntimeTable[str] = {"alpha": "a", "beta": "b", "gamma": "c"}\n'
                'OTHER = {"alpha": "a"}\n'
            ),
        )

    def test_an_allowance_that_is_not_a_map_of_reasons_fails(self) -> None:
        # An allowance that cannot be read excuses nothing, so the absence it meant to state is reported too.
        self.assertEqual(
            [
                f"{CONSUMER}:4 PAGES has no entry for gamma; add one, or state why it has none as "
                'RUNTIME_ALLOWED["PAGES gamma"]',
                f'{CONSUMER}: RUNTIME_ALLOWED must map each "<table> <runtime>" to the reason the table has no entry',
            ],
            self.consumer(
                'RUNTIME_ALLOWED = {"PAGES gamma": ""}\nPAGES: RuntimeTable[str] = {"alpha": "a", "beta": "b"}\n'
            ),
        )

    def test_the_marker_is_read_through_the_module_s_imports(self) -> None:
        files = {
            "tools/aliased.py": (
                "from runtime_support import RuntimeTable as Table\n"  # 1
                "\n"  # 2
                'PAGES: Table[str] = {"alpha": "a"}\n'  # 3
            ),
            "tools/module.py": (
                "import runtime_support as support\n"  # 1
                "\n"  # 2
                'PAGES: support.RuntimeTable[str] = {"alpha": "a", "beta": "b", "gamma": "c"}\n'  # 3
            ),
        }
        self.assertEqual(
            [
                "tools/aliased.py:3 PAGES has no entry for beta; add one, or state why it has none as "
                'RUNTIME_ALLOWED["PAGES beta"]',
                "tools/aliased.py:3 PAGES has no entry for gamma; add one, or state why it has none as "
                'RUNTIME_ALLOWED["PAGES gamma"]',
            ],
            self.problems(files),
        )

    def test_a_table_marked_in_the_module_that_defines_the_marker_is_checked(self) -> None:
        # runtime_support.py defines RuntimeTable rather than importing it, so its bare name is the marker there.
        files = {
            MARKER_MODULE: (
                "RuntimeTable = dict\n"  # 1
                'TITLES: RuntimeTable[str] = {"alpha": "A", "beta": "B"}\n'  # 2
            ),
        }
        self.assertEqual(
            [
                f"{MARKER_MODULE}:2 TITLES has no entry for gamma; add one, or state why it has none as "
                'RUNTIME_ALLOWED["TITLES gamma"]'
            ],
            self.problems(files),
        )
        self.assertEqual([f"{MARKER_MODULE} TITLES"], self.tables(files))

    def test_a_name_an_import_binds_in_the_defining_module_is_not_the_marker(self) -> None:
        files = {
            MARKER_MODULE: (
                "from other_module import RuntimeTable\n"  # 1
                'TITLES: RuntimeTable[str] = {"alpha": "A"}\n'  # 2
            ),
        }
        self.assertEqual([], self.problems(files))
        self.assertEqual([], self.tables(files))

    def test_the_marked_tables_are_listed_by_module_and_name(self) -> None:
        files = {
            CONSUMER: (
                "from runtime_support import RuntimeTable\n"
                "\n"
                'PAGES: RuntimeTable[str] = {"alpha": "a"}\n'
                'LABELS: RuntimeTable[str] = {"alpha": "a"}\n'
                'OTHER = {"alpha": "a"}\n'
            ),
            "deployer/table.py": 'from runtime_support import RuntimeTable\n\nX: RuntimeTable[int] = {"beta": 1}\n',
        }
        self.assertEqual(["deployer/table.py X", f"{CONSUMER} PAGES", f"{CONSUMER} LABELS"], self.tables(files))

    def test_an_unmarked_table_and_another_module_s_runtime_table_are_not_read(self) -> None:
        files = {
            "tools/unmarked.py": 'PAGES = {"alpha": "a"}\nLABELS: dict[str, str] = {"delta": "d"}\n',
            "tools/local.py": 'class RuntimeTable(dict): ...\n\n\nPAGES: RuntimeTable = {"alpha": "a"}\n',
            "tools/other.py": 'from other_module import RuntimeTable\n\nPAGES: RuntimeTable[str] = {"alpha": "a"}\n',
        }
        self.assertEqual([], self.problems(files))

    def test_an_empty_catalogue_is_a_problem_rather_than_a_pass(self) -> None:
        # With no runtime to hold a table to, every check would pass on any table at all.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root, {CONSUMER: "from runtime_support import RuntimeTable\n\nX: RuntimeTable[str] = {}\n"}
            )
            self.assertEqual(
                ["the runtime catalogue names no runtime, so no runtime table can be held to it"],
                runtime_table_problems(root, ()),
            )

    def test_a_module_that_does_not_parse_is_a_problem_never_skipped(self) -> None:
        problems = self.problems(
            {CONSUMER: 'from runtime_support import RuntimeTable\n\nPAGES: RuntimeTable[str] = {"alpha": \n'}
        )
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith(f"{CONSUMER} "), problems)

    def test_a_table_the_check_expects_to_find_and_does_not_is_a_problem(self) -> None:
        # The repository check expects the tables runtime_support.py marks; a root where they are missing, unmarked,
        # or unreadable fails it rather than passing on no tables at all.
        expected = [f"{MARKER_MODULE} TITLES"]
        for files in (
            {},
            {MARKER_MODULE: 'TITLES = {"alpha": "A", "beta": "B", "gamma": "C"}\n'},
            {MARKER_MODULE: 'RuntimeTable = dict\nTITLES: RuntimeTable[str] = {"alpha": \n'},
        ):
            with self.subTest(files=files), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                write_fixture_tree(root, files)
                self.assertEqual(
                    [
                        f"the runtime-table policy finds no marked table {MARKER_MODULE} TITLES; mark it with "
                        "RuntimeTable, or correct how the policy recognises the marker"
                    ],
                    unfound_tables(root, expected),
                )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root, {MARKER_MODULE: 'RuntimeTable = dict\nTITLES: RuntimeTable[str] = {"alpha": "A"}\n'}
            )
            self.assertEqual([], unfound_tables(root, expected))

    def test_a_test_module_is_not_read(self) -> None:
        self.assertEqual(
            [],
            self.problems(
                {"tools/test_consumer.py": "from runtime_support import RuntimeTable\n\nX: RuntimeTable[str] = {}\n"}
            ),
        )
