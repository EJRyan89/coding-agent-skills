"""Fixture tests for tests/validation/workarounds.py.

Each policy fails on a violating input and passes on a conforming one. The fixtures are text in string literals, so
the policies, which read comments and names, find nothing in this file itself.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from types import ModuleType

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import catalogue_tests
import python_reader
import test_catalogue_tests
from suite_discovery import PYTEST_ENVIRONMENT, PYTEST_INI, pytest_base, pytest_command
from validation_support import nothing_read, repository_files, write_fixture_tree
from workarounds import (
    catalogue_test_problems,
    clock_problems,
    empty_listing_problems,
    later_comment_problems,
    listing_policies,
    not_read_problems,
    policy_modules,
    skip_problems,
    user_problems,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
# How long pytest may take to collect one small fixture suite.
COLLECT_SECONDS = 120

SUITE = "tests/test_fixture.py"


def fixture_problems(files: dict[str, str]) -> tuple[list[str], list[str]]:
    """The skip and the comment problems of a fixture tree."""
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary) / "repository with spaces"
        write_fixture_tree(root, files)
        paths = [root / name for name in files]
        return skip_problems(root, paths), later_comment_problems(root, paths)


def fixture_skips(source: str) -> list[str]:
    return fixture_problems({SUITE: source})[0]


@pytest.mark.parametrize(
    ("source", "marker"),
    [
        pytest.param(
            "import unittest\nclass C:\n    @unittest.skip('later')\n    def test_a(self): ...\n",
            "unittest.skip",
            id="unittest.skip",
        ),
        pytest.param(
            "import unittest as u\nclass C(u.TestCase):\n    @u.expectedFailure\n    def test_a(self): ...\n",
            "unittest.expectedFailure",
            id="unittest.expectedFailure",
        ),
        pytest.param(
            "from unittest import skipIf\nclass C:\n    @skipIf(True, 'slow')\n    def test_a(self): ...\n",
            "unittest.skipIf",
            id="unittest.skipIf",
        ),
        pytest.param(
            "import unittest\nclass C:\n    @unittest.skipUnless(FAST, 'slow')\n    def test_a(self): ...\n",
            "unittest.skipUnless",
            id="unittest.skipUnless",
        ),
        pytest.param("class C:\n    def test_a(self):\n        self.skipTest('flaky')\n", "skipTest", id="skipTest"),
        pytest.param(
            "import unittest\nclass C:\n    def test_a(self):\n        raise unittest.SkipTest('flaky')\n",
            "unittest.SkipTest",
            id="unittest.SkipTest",
        ),
        pytest.param(
            "from unittest.case import skip\nclass C:\n    @skip('later')\n    def test_a(self): ...\n",
            "unittest.case.skip",
            id="unittest.case.skip",
        ),
        pytest.param(
            "import pytest\n@pytest.mark.xfail\ndef test_a(): ...\n", "pytest.mark.xfail", id="pytest.mark.xfail"
        ),
    ],
)
def test_each_skip_and_expected_failure_fails_through_the_module_imports(source: str, marker: str) -> None:
    problems = fixture_skips(source)
    assert len(problems) == 1, problems
    assert f"with {marker}, so its suite passes without it" in problems[0]
    assert problems[0].startswith(f"{SUITE}:"), problems[0]


@pytest.mark.parametrize(
    "condition",
    [
        "sys.platform == 'win32'",
        "sys.platform != 'win32'",
        "os.name == 'nt' and sys.platform in ('linux', 'darwin')",
        "not sys.platform.startswith('linux')",
        "platform.system() == 'Windows'",
    ],
)
def test_a_skip_on_a_platform_alone_passes(condition: str) -> None:
    source = (
        "import os, platform, sys, unittest\nclass C(unittest.TestCase):\n"
        f"    @unittest.skipIf({condition}, 'not on this platform')\n    def test_a(self): ...\n"
    )
    assert fixture_skips(source) == []
    pytest_source = (
        "import os, platform, sys\nimport pytest\n"
        f"@pytest.mark.skipif({condition}, reason='not on this platform')\ndef test_a(): ...\n"
    )
    assert fixture_skips(pytest_source) == []


@pytest.mark.parametrize(
    "condition", ["sys.platform == 'win32' or SLOW", "sys.platform == PLATFORM", "os.environ.get('CI')"]
)
def test_a_skip_on_any_other_condition_fails(condition: str) -> None:
    source = (
        "import os, sys, unittest\nclass C(unittest.TestCase):\n"
        f"    @unittest.skipUnless({condition}, 'not here')\n    def test_a(self): ...\n"
    )
    assert len(fixture_skips(source)) == 1
    pytest_source = (
        f"import os, sys\nfrom pytest import mark\n@mark.skipif({condition}, reason='not here')\ndef test_a(): ...\n"
    )
    assert len(fixture_skips(pytest_source)) == 1


class WorkaroundFixtures(unittest.TestCase):
    def test_a_test_a_class_body_defines_on_one_platform_passes(self) -> None:
        source = (
            "import sys, unittest\nclass C(unittest.TestCase):\n"
            "    if sys.platform == 'win32':\n        def test_a(self): ...\n"
        )
        self.assertEqual(([], []), fixture_problems({SUITE: source}))

    def test_an_allowance_sanctions_its_skip_and_fails_when_it_sanctions_nothing(self) -> None:
        skipped = "import unittest\nclass C(unittest.TestCase):\n    @unittest.skip('x')\n    def test_a(self): ...\n"
        allowed = "SKIP_ALLOWED = {'C.test_a': 'the service it calls is gone'}\n"
        self.assertEqual([], fixture_skips(allowed + skipped))
        stale = fixture_skips("SKIP_ALLOWED = {'C.test_b': 'no longer skipped'}\n")
        self.assertEqual(
            [f"{SUITE} SKIP_ALLOWED names C.test_b, which holds no skip or expected failure; remove the entry"], stale
        )
        unreadable = fixture_skips("SKIP_ALLOWED = {'C.test_a': ''}\n" + skipped)
        self.assertIn(f"{SUITE} SKIP_ALLOWED must map each function or class to its reason", unreadable)
        self.assertEqual(2, len(unreadable))

    def test_a_module_level_skip_is_named_by_the_module(self) -> None:
        problems = fixture_skips("import pytest\npytest.importorskip('numpy')\n")
        self.assertEqual(1, len(problems))
        self.assertIn("marks <module> with pytest.importorskip", problems[0])

    def test_a_comment_that_leaves_work_for_later_fails_and_text_in_a_string_passes(self) -> None:
        tag = "TO" + "DO"
        source = (
            f"x = 1  # {tag}: finish\n"
            "# FIXME the parser\n"
            "# XXX\n"
            f"TEXT = '# {tag} in a string is no comment'\n"
            "# a template such as tmpXXXXXX, a todo in lower case, and FIXMES are not markers\n"
        )
        comments = fixture_problems({SUITE: source})[1]
        self.assertEqual(
            [f"{SUITE}:1 leaves {tag}", f"{SUITE}:2 leaves FIXME", f"{SUITE}:3 leaves XXX"],
            [problem.split(" in a comment")[0] for problem in comments],
        )

    def test_files_outside_the_checked_python_pass(self) -> None:
        later = "# FIXME the parser\n"
        skipped = "import unittest\n@unittest.skip('x')\nclass C: ...\n"
        self.assertEqual(
            ([], []),
            fixture_problems(
                {
                    "tests/fixtures/repo/test_x.py": later + skipped,
                    "docs/notes.py": later + skipped,
                    "skills/a/scripts/run.sh": later,
                    # A file the policies read, with no marker, so an empty answer means the others were left out.
                    "tools/plain.py": "VALUE = 1\n",
                }
            ),
        )
        self.assertEqual(1, len(fixture_problems({"skills/a/scripts/test_x.py": later})[1]))
        self.assertEqual(1, len(fixture_problems({"deploy.py": later})[1]))


def fixture_not_read(files: dict[str, str]) -> list[str]:
    """The NOT_READ problems of a fixture tree."""
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary) / "repository with spaces"
        write_fixture_tree(root, files)
        return not_read_problems(root, [root / name for name in files])


READER = "skills/a/scripts/reader.py"


@pytest.mark.parametrize(
    "table",
    [
        "NOT_READ = {'coproc': ''}\n",
        "NOT_READ = {'coproc': '   '}\n",
        "NOT_READ = {'coproc': 1}\n",
        "NOT_READ = {1: 'a reason'}\n",
        "NOT_READ = ['coproc']\n",
        "NOT_READ = 'coproc'\n",
        "NOT_READ = {'coproc': REASON}\n",
        "NOT_READ: dict[str, str] = {'coproc': ''}\n",
    ],
)
def test_a_not_read_table_that_does_not_give_each_entry_its_reason_fails(table: str) -> None:
    for name in (READER, "tools/reader.py", "deployer/reader.py", ".claude/skills/a/scripts/reader.py"):
        assert [problem.split(" NOT_READ")[0] for problem in fixture_not_read({name: table})] == [name], (name, table)
    assert [problem.split(" NOT_READ")[0] for problem in fixture_not_read({"tests/validation/policy.py": table})] == [
        "tests/validation/policy.py"
    ]


@pytest.mark.parametrize(
    "table",
    [
        "NOT_READ = {'coproc': 'runs its command in the background'}\n",
        "NOT_READ: dict[str, str] = {}\n",
        "NOT_READ = {}\n",
        "CATALOGUE = ['coproc']\n",
        "def f() -> None:\n    NOT_READ = 'a local name is no table'\n",
    ],
)
def test_a_not_read_table_giving_each_entry_its_reason_or_none_passes(table: str) -> None:
    assert fixture_not_read({READER: table}) == []


def test_a_suite_a_fault_driver_and_a_fixture_name_their_own_not_read() -> None:
    text = "NOT_READ = 'a reason a fault driver shares'\n"
    files = {
        "skills/a/scripts/test_reader.py": text,
        "tests/malformed_input/faults_x.py": text,
        "tests/tools/agreement.py": text,
        "tests/fixtures/repo/skills/a/scripts/reader.py": text,
        "skills/a/scripts/reader.sh": text,
        # A module the policy reads, with no table, so an empty answer means the others were left out.
        "tools/plain.py": "VALUE = 1\n",
    }
    assert fixture_not_read(files) == []


TABLE = "NOT_READ: dict[str, str] = {'coproc': 'a reason'}\n"


@pytest.mark.parametrize(
    "write",
    [
        "NOT_READ['fi'] = ''\n",
        "NOT_READ['fi'] = 'a reason'\n",
        "NOT_READ.update({'fi': ''})\n",
        "NOT_READ.setdefault('fi', '')\n",
        "NOT_READ |= {'fi': ''}\n",
        "NOT_READ = {'fi': ''}\n",
        "NOT_READ: dict[str, str] = {}\n",
        "del NOT_READ['coproc']\n",
        "NOT_READ.pop('coproc')\n",
        "if True:\n    NOT_READ = {}\n",
        "def add() -> None:\n    NOT_READ['fi'] = ''\n",
        "def add() -> None:\n    NOT_READ.update(fi='')\n",
        "def rebind() -> None:\n    global NOT_READ\n    NOT_READ = {}\n",
        "import reader\nreader.NOT_READ['fi'] = ''\n",
        "import reader\nreader.NOT_READ = {}\n",
        "(NOT_READ := {})\n",
        "def outer() -> None:\n    def inner() -> None:\n        NOT_READ['fi'] = ''\n",
        "class Reader:\n    NOT_READ['fi'] = ''\n",
        "class Reader:\n    NOT_READ.update(fi='')\n",
        "class Reader:\n    NOT_READ = {}\n\n    def add(self) -> None:\n        NOT_READ['fi'] = ''\n",
        "class Reader:\n    NOT_READ = {}\n    add = lambda self: NOT_READ.update(fi='')\n",
    ],
)
def test_a_write_to_a_not_read_table_after_its_own_assignment_fails(write: str) -> None:
    problems = fixture_not_read({READER: TABLE + write})
    assert len(problems) == 1, problems
    assert problems[0].startswith(f"{READER}:"), problems
    assert "writes NOT_READ after the assignment" in problems[0], problems


@pytest.mark.parametrize(
    "use",
    [
        "REASON = NOT_READ['coproc']\n",
        "REASON = NOT_READ.get('coproc')\n",
        "WORDS = sorted(NOT_READ.keys()) + [word for word, _ in NOT_READ.items()]\n",
        "def known(word: str) -> bool:\n    return word in NOT_READ\n",
        "def local() -> dict[str, str]:\n    NOT_READ = {}\n    NOT_READ['x'] = ''\n    return NOT_READ\n",
        "class Reader:\n    NOT_READ = {'x': ''}\n",
        "class Reader:\n    def add(self) -> None:\n        NOT_READ = {}\n        NOT_READ['x'] = ''\n",
        "def add(NOT_READ: dict[str, str]) -> None:\n    NOT_READ['x'] = ''\n",
        "def add(NOT_READ: dict[str, str], /) -> None:\n    NOT_READ.update(x='')\n",
        "def add(*, NOT_READ: dict[str, str]) -> None:\n    NOT_READ['x'] = ''\n",
        "def add(*NOT_READ: dict[str, str]) -> None:\n    del NOT_READ[0]\n",
        "def add(**NOT_READ: str) -> None:\n    NOT_READ['x'] = ''\n",
        "ADD = lambda NOT_READ: NOT_READ.update(x='')\n",
        "class Reader:\n    def add(self, NOT_READ: dict[str, str]) -> None:\n        NOT_READ['x'] = ''\n",
        # A type parameter binds the name in its function or class, and a class's in the methods it defines too.
        "def add[NOT_READ]() -> None:\n    NOT_READ['x'] = ''\n",
        "def add[*NOT_READ]() -> None:\n    NOT_READ.update(x='')\n",
        "class Reader[**NOT_READ]:\n    NOT_READ['x'] = ''\n",
        "class Reader[NOT_READ]:\n    def add(self) -> None:\n        NOT_READ['x'] = ''\n",
        "REASONS = list(NOT_READ.values()) + [NOT_READ.copy()]\n",
        "KNOWN = NOT_READ.__contains__('coproc') and NOT_READ.__getitem__('coproc') and NOT_READ.__len__()\n",
        "COPY = dict(NOT_READ)\n",
    ],
)
def test_a_not_read_table_read_but_never_written_after_its_assignment_passes(use: str) -> None:
    assert fixture_not_read({READER: TABLE + use}) == []


def test_a_module_whose_table_cannot_be_read_names_the_module_never_passes_empty() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary) / "repository with spaces"
        write_fixture_tree(root, {"tools/broken.py": "NOT_READ = {'x':\n"})
        (root / "skills" / "a" / "scripts").mkdir(parents=True)
        (root / READER).write_bytes(b"NOT_READ = {'x': '\xff'}\n")
        problems = not_read_problems(root, [root / "tools" / "broken.py", root / READER])
    assert [problem.split(" ")[0] for problem in problems] == [READER, "tools/broken.py"], problems


@pytest.mark.parametrize("before", ["WORDS = ['coproc']\n", "class Words:\n    pass\n\n\nWords.first = 'coproc'\n"])
def test_a_not_read_table_after_another_module_level_assignment_is_read_from_its_own(before: str) -> None:
    assert fixture_not_read({READER: before + TABLE}) == []


def test_each_not_read_problem_names_its_module_its_line_and_what_to_do() -> None:
    assert fixture_not_read(
        {READER: TABLE + "\nNOT_READ['fi'] = ''\n", "tools/reader.py": "NOT_READ = {'x': ''}\n"}
    ) == [
        f"{READER}:3 writes NOT_READ after the assignment validation reads its reasons from; add each entry to that "
        "literal instead",
        "tools/reader.py NOT_READ must map each catalogue entry the module leaves unread to its reason, as a literal "
        "dictionary of non-empty texts",
    ]


def fixture_catalogue_tests(files: dict[str, str]) -> list[str]:
    """The CATALOGUE_TESTS problems of a fixture tree."""
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary) / "repository with spaces"
        write_fixture_tree(root, files)
        return catalogue_test_problems(root, [root / name for name in files])


# A suite the fixtures' CATALOGUE_TESTS name: a top-level test, a test method, and a function nested in a test; and a
# file of the same text whose name is no suite's.
CATALOGUE_SUITE = (
    "import unittest\n\n\ndef test_words():\n    def test_nested():\n        pass\n\n\n"
    "class Catalogue(unittest.TestCase):\n    def test_options(self):\n        pass\n\n"
    "    def setUp(self):\n        pass\n\n\n"
    "class TestPlain:\n    def test_plain(self):\n        pass\n\n\n"
    "class Helper:\n    def test_guard(self):\n        pass\n\n\n"
    "from harness import HarnessCase\n\n\nclass Elsewhere(HarnessCase):\n    def test_guard(self):\n        pass\n"
)
SUITES = {"tests/tools/test_reader.py": CATALOGUE_SUITE, "skills/a/scripts/helper.py": CATALOGUE_SUITE}
# The refusal of a reference to a name its suite defines no test by: none, one nested, a class, or a method no runner
# collects.
NO_TEST = "whose suite defines no test of that name"
# The refusal of a reference to a test method of a class pytest does not collect.
UNCOLLECTED = "whose suite defines it in a class pytest does not collect"
# The refusal of a reference to a test method of a class whose base another module defines.
UNSETTLED = "whose suite defines it in a class whose collection the suite alone does not settle"


@pytest.mark.parametrize(
    "source",
    [
        "CATALOGUE_TESTS = {'words': 'tests/tools/test_reader.py::test_words'}\n",
        "CATALOGUE_TESTS: dict[str, str] = {'options': 'tests/tools/test_reader.py::Catalogue.test_options'}\n",
        "CATALOGUE_TESTS = {'words': 'tests/tools/test_reader.py::TestPlain.test_plain'}\n",
        "NOT_READ = {'coproc': 'why'}\nCATALOGUE_TESTS = {'words': 'tests/tools/test_reader.py::test_words'}\n",
        "NOT_READ: dict[str, str] = {}\nCATALOGUE_TESTS = {'words': 'tests/tools/test_reader.py::test_words'}\n",
        # A module that decides no catalogue declares none.
        "WORDS = ['coproc']\n",
        "CATALOGUE_TESTS = {}\n",
    ],
)
def test_a_catalogue_test_table_naming_a_test_its_suite_defines_passes(source: str) -> None:
    for name in (READER, "tools/reader.py", "deployer/reader.py", ".claude/skills/a/scripts/reader.py"):
        assert fixture_catalogue_tests({name: source, **SUITES}) == [], (name, source)


@pytest.mark.parametrize(
    ("source", "fault"),
    [
        ("CATALOGUE_TESTS = {'words': ''}\n", "must map each catalogue"),
        ("CATALOGUE_TESTS = {'words': 1}\n", "must map each catalogue"),
        ("CATALOGUE_TESTS = ['tests/tools/test_reader.py::test_words']\n", "must map each catalogue"),
        ("CATALOGUE_TESTS = {'words': TEST}\n", "must map each catalogue"),
        ("NOT_READ = {'coproc': 'why'}\n", "binds NOT_READ but names no catalogue test"),
        ("NOT_READ: dict[str, str] = {}\nCATALOGUE_TESTS = {}\n", "binds NOT_READ but names no catalogue test"),
        ("CATALOGUE_TESTS = {'words': 'tests/tools/test_reader.py'}\n", "which is not <suite path>::<test>"),
        ("CATALOGUE_TESTS = {'words': 'test_words'}\n", "which is not <suite path>::<test>"),
        (
            "CATALOGUE_TESTS = {'words': 'tests/tools/test_reader.py::A.B.test_x'}\n",
            "which is not <suite path>::<test>",
        ),
        ("CATALOGUE_TESTS = {'words': 'tests/tools/test_gone.py::test_words'}\n", "which is no tracked suite"),
        ("CATALOGUE_TESTS = {'words': 'skills/a/scripts/helper.py::test_words'}\n", "which is no tracked suite"),
        ("CATALOGUE_TESTS = {'words': 'tests/tools/test_reader.py::test_gone'}\n", NO_TEST),
        ("CATALOGUE_TESTS = {'words': 'tests/tools/test_reader.py::test_nested'}\n", NO_TEST),
        ("CATALOGUE_TESTS = {'words': 'tests/tools/test_reader.py::Catalogue'}\n", NO_TEST),
        # A method the suite defines but no runner collects as a test, as unittest's setUp.
        ("CATALOGUE_TESTS = {'words': 'tests/tools/test_reader.py::Catalogue.setUp'}\n", NO_TEST),
        # A test method of a class pytest never collects, a plain class whose name does not start with `Test`.
        ("CATALOGUE_TESTS = {'words': 'tests/tools/test_reader.py::Helper.test_guard'}\n", UNCOLLECTED),
        # A test method of a class whose base another module defines, which the suite alone does not settle.
        ("CATALOGUE_TESTS = {'words': 'tests/tools/test_reader.py::Elsewhere.test_guard'}\n", UNSETTLED),
        (
            "CATALOGUE_TESTS = {'words': 'tests/tools/test_reader.py::Catalogue.test_gone'}\n",
            NO_TEST,
        ),
        (
            "CATALOGUE_TESTS = {'words': 'tests/tools/test_reader.py::test_words'}\nCATALOGUE_TESTS['x'] = 'y'\n",
            "writes CATALOGUE_TESTS after the assignment",
        ),
        (
            "CATALOGUE_TESTS = {'words': 'tests/tools/test_reader.py::test_words'}\n"
            "def add() -> None:\n    CATALOGUE_TESTS.update(x='y')\n",
            "writes CATALOGUE_TESTS after the assignment",
        ),
    ],
)
def test_a_catalogue_test_table_that_names_no_test_its_suite_defines_fails(source: str, fault: str) -> None:
    for name in (READER, "tools/reader.py", "tests/validation/policy.py"):
        problems = fixture_catalogue_tests({name: source, **SUITES})
        assert len(problems) == 1, (name, problems)
        assert problems[0].startswith(name), (name, problems)
        assert fault in problems[0], (name, problems)


CATALOGUE_TABLE = "CATALOGUE_TESTS = {'words': 'tests/tools/test_reader.py::test_words'}\n"


@pytest.mark.parametrize(
    "write",
    [
        "CATALOGUE_TESTS = {}\n",
        "def rebind() -> None:\n    global CATALOGUE_TESTS\n    CATALOGUE_TESTS = {}\n",
        "def add() -> None:\n    global CATALOGUE_TESTS\n    CATALOGUE_TESTS['x'] = 'y'\n",
        "class Reader:\n    CATALOGUE_TESTS['x'] = 'y'\n",
        "import reader\nreader.CATALOGUE_TESTS = {}\n",
    ],
)
def test_a_rebinding_of_catalogue_tests_after_its_assignment_fails_as_one_of_not_read_does(write: str) -> None:
    for table, text in (
        ("CATALOGUE_TESTS", CATALOGUE_TABLE + write),
        ("NOT_READ", TABLE + write.replace("CATALOGUE_TESTS", "NOT_READ")),
    ):
        problems = (
            fixture_catalogue_tests({READER: text, **SUITES})
            if table == "CATALOGUE_TESTS"
            else fixture_not_read({READER: text})
        )
        assert [problem for problem in problems if f"writes {table} after the assignment" in problem] == problems
        assert len(problems) == 1, (table, problems)


@pytest.mark.parametrize(
    "use",
    [
        "def local() -> None:\n    CATALOGUE_TESTS = {}\n    CATALOGUE_TESTS['x'] = 'y'\n",
        "def add(CATALOGUE_TESTS: dict[str, str]) -> None:\n    CATALOGUE_TESTS['x'] = 'y'\n",
        "class Reader:\n    def add(self) -> None:\n        CATALOGUE_TESTS = {}\n        CATALOGUE_TESTS['x'] = 'y'\n",
    ],
)
def test_a_local_name_spelled_catalogue_tests_is_no_write_to_the_table(use: str) -> None:
    assert fixture_catalogue_tests({READER: CATALOGUE_TABLE + use, **SUITES}) == []


def test_a_suite_a_fault_driver_and_a_fixture_declare_no_catalogue_tests() -> None:
    text = "NOT_READ = 'a reason a fault driver shares'\nCATALOGUE_TESTS = {'words': 'gone.py::test_x'}\n"
    files = {
        "skills/a/scripts/test_reader.py": text,
        "tests/malformed_input/faults_x.py": text,
        "tests/tools/agreement.py": text,
        "tests/fixtures/repo/skills/a/scripts/reader.py": text,
        # A module the policy reads, with no table, so an empty answer means the others were left out.
        "tools/plain.py": "VALUE = 1\n",
    }
    assert fixture_catalogue_tests(files) == []


def test_each_problem_names_the_module_the_reference_why_and_what_to_do() -> None:
    files = {
        "tools/reader.py": "NOT_READ = {'x': 'why'}\nCATALOGUE_TESTS = {'words': 'tests/test_reader.py::test_x'}\n",
        "tests/test_reader.py": "def test_y():\n    pass\n",
    }
    assert fixture_catalogue_tests(files) == [
        "tools/reader.py CATALOGUE_TESTS names tests/test_reader.py::test_x for words, whose suite defines no test of "
        "that name; name the test that decides every entry of that catalogue",
    ]


def test_a_suite_that_does_not_parse_or_cannot_be_read_is_named_with_the_reason() -> None:
    reader = "CATALOGUE_TESTS = {'words': 'tests/test_broken.py::test_x'}\n"
    [problem] = fixture_catalogue_tests({"tools/reader.py": reader, "tests/test_broken.py": "def test_x(:\n"})
    assert problem.startswith("tools/reader.py CATALOGUE_TESTS names tests/test_broken.py::test_x for words, whose ")
    assert "whose suite does not parse (" in problem
    assert "line 1" in problem
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary) / "repository with spaces"
        write_fixture_tree(root, {"tools/reader.py": reader})
        (root / "tests").mkdir()
        (root / "tests" / "test_broken.py").write_bytes(b"def test_x():\n    return '\xff'\n")
        [problem] = catalogue_test_problems(root, [root / "tools" / "reader.py", root / "tests" / "test_broken.py"])
    assert "whose suite cannot be read (" in problem
    assert "utf-8" in problem


def pytest_collected(source: str) -> set[str]:
    """The tests pytest itself, at its defaults, collects from a suite of source, each as a reference names it: a
    function's name, or a class's and its method's joined by a dot. The suite sits in a folder of its own beside a
    pytest.ini, so pytest roots there and reads no configuration of the repository's."""
    with tempfile.TemporaryDirectory(prefix="catalogue-collect-") as temporary:
        (Path(temporary) / PYTEST_INI).write_text("[pytest]\n", encoding="utf-8")
        suite = Path(temporary) / "test_collected.py"
        suite.write_text(source, encoding="utf-8")
        with pytest_base() as basetemp:
            completed = subprocess.run(
                [
                    *pytest_command(str(suite), basetemp=basetemp),
                    "--collect-only",
                    "-q",
                    "-W",
                    "ignore::pytest.PytestCollectionWarning",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env={**os.environ, **PYTEST_ENVIRONMENT},
                cwd=REPOSITORY_ROOT,
                timeout=COLLECT_SECONDS,
                check=False,
            )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    prefix = f"{suite.name}::"
    lines = completed.stdout.splitlines()
    return {line.removeprefix(prefix).replace("::", ".") for line in lines if line.startswith(prefix)}


def test_a_suite_defines_exactly_the_tests_pytest_itself_collects_but_those_it_states() -> None:
    decided, stricter = test_catalogue_tests.DECIDED, test_catalogue_tests.STRICTER
    collected = pytest_collected(test_catalogue_tests.SUITE)
    tree = python_reader.parse(test_catalogue_tests.SUITE)
    # Every test pytest collects from the fixture is a row of it, so no form pytest collects goes undecided.
    assert collected == {name for name, refused in decided if refused is None} | set(stricter)
    assert {name: catalogue_tests.refusal(tree, name) is None for name, _ in decided} == {
        name: name in collected for name, _ in decided
    }
    assert all(catalogue_tests.refusal(tree, name) is not None for name in stricter)


# --- A suite's outcome that reads the runner ----------------------------------------------------------------------

HELPER = "tests/helpers/support.py"
PROBE_IMPORT = "from test_permission_denial import can_deny_access\n"


def fixture_runner(files: dict[str, str]) -> tuple[list[str], list[str]]:
    """The clock and the user problems of a fixture tree, each named by its file and line alone."""
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary) / "repository with spaces"
        write_fixture_tree(root, files)
        paths = [root / name for name in files]
        clocks, users = clock_problems(root, paths), user_problems(root, paths)
    return [problem.split(" ")[0] for problem in clocks], [problem.split(" ")[0] for problem in users]


def clock_lines(source: str, path: str = SUITE) -> list[str]:
    return fixture_runner({path: source})[0]


def user_lines(source: str, path: str = SUITE) -> list[str]:
    return fixture_runner({path: source})[1]


RATIO_TIMED_BY_ITSELF = (
    "import time\n"
    "import unittest\n"
    "class C(unittest.TestCase):\n"
    "    def test_a(self) -> None:\n"
    "        def took(text: str) -> float:\n"
    "            started = time.perf_counter()\n"
    "            read(text)\n"
    "            return time.perf_counter() - started\n"
    "        runs = [(took('a'), took('aaaa')) for _ in range(5)]\n"
    "        self.assertLess(min(run[1] for run in runs), 8 * min(run[0] for run in runs))\n"
)


@pytest.mark.parametrize(
    ("source", "line"),
    [
        pytest.param(RATIO_TIMED_BY_ITSELF, 10, id="a ratio a test times by itself"),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    a = clock()\n"
            "    read('a')\n"
            "    small = clock() - a\n"
            "    b = clock()\n"
            "    read('aaaa')\n"
            "    assert clock() - b < 8 * small\n",
            8,
            id="an assert statement, the clock imported under another name",
        ),
        pytest.param(
            "import time as t\n"
            "class C:\n"
            "    def test_a(self) -> None:\n"
            "        self.started = t.process_time()\n"
            "        small = t.process_time() - self.started\n"
            "        large = (t.process_time_ns() - 1) - t.process_time_ns()\n"
            "        self.assertGreater(small, large)\n",
            7,
            id="two durations given to an assertion, one from an attribute",
        ),
        pytest.param(
            "import datetime\n"
            "def test_a() -> None:\n"
            "    one = datetime.datetime.now() - datetime.datetime.now()\n"
            "    times = {'one': one}\n"
            "    other = datetime.datetime.now() - datetime.datetime.now()\n"
            "    assert_bounded(times['one'] <= 2 * other)\n",
            6,
            id="a comparison inside an assertion call, a duration taken from a dictionary",
        ),
        pytest.param(
            "import time\n"
            "def test_a() -> None:\n"
            "    total = 0.0\n"
            "    for text in ('a', 'b'):\n"
            "        start = time.perf_counter()\n"
            "        read(text)\n"
            "        total += time.perf_counter() - start\n"
            "    small = time.perf_counter() - time.perf_counter()\n"
            "    assert total < 8 * small\n",
            9,
            id="a duration summed by an augmented assignment",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    a = clock()\n"
            "    assert -(clock() - a) > -(clock() - a)\n",
            4,
            id="a negated duration",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a(flag: bool) -> None:\n"
            "    a = clock()\n"
            "    longer = (clock() - a) if flag else 5\n"
            "    assert longer < 2 * (clock() - a)\n",
            5,
            id="a duration chosen by an if-expression",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    a = clock()\n"
            "    assert (small := clock() - a) < 2 * small\n",
            4,
            id="a duration bound by an assignment expression",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    a = clock()\n"
            "    assert max(*[clock() - a]) < min(*[clock() - a])\n",
            4,
            id="durations unpacked into a fold",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    a = clock()\n"
            "    small, large = clock() - a, clock() - a\n"
            "    assert small < large\n",
            5,
            id="durations a tuple target unpacks",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    a = clock()\n"
            "    first, *rest = [clock() - a, clock() - a]\n"
            "    assert first < rest[0]\n",
            5,
            id="durations a starred target gathers",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    a = clock()\n"
            "    assert (clock() - a) + (clock() - a) < 2 * (clock() - a)\n",
            4,
            id="a sum of two durations",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    a = clock()\n"
            "    assert max(clock() - a, 0.0) < 2 * (clock() - a)\n",
            4,
            id="a fold given a duration and then a constant",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def took(flag: bool) -> float:\n"
            "    a = clock()\n"
            "    if not flag:\n"
            "        return 0.0\n"
            "    return clock() - a\n"
            "def test_a() -> None:\n"
            "    assert took(True) < took(False)\n",
            8,
            id="a helper returning a constant on one path and a duration on its last",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    a = clock()\n"
            "    t = clock()\n"
            "    read('a')\n"
            "    t = clock() - t\n"
            "    assert t < 2 * (clock() - a)\n",
            7,
            id="a name bound to a reading and then to a duration",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    a = clock()\n"
            "    elapsed = clock()\n"
            "    read('a')\n"
            "    elapsed -= clock()\n"
            "    assert abs(elapsed) < 2 * (clock() - a)\n",
            7,
            id="a reading less a reading by an augmented subtraction",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a(flag: bool) -> None:\n"
            "    a = clock()\n"
            "    longer = 5 if flag else (clock() - a)\n"
            "    assert longer < 2 * (clock() - a)\n",
            5,
            id="a duration an if-expression chooses otherwise",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    total = 0.0\n"
            "    start = clock(); read('a'); total += clock() - start\n"
            "    assert total < 8 * (clock() - clock())\n",
            5,
            id="a reading and the duration from it on one line",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    a = clock()\n"
            "    total = 0.0\n"
            "    total += clock() - a\n"
            "    seen = [total for total in (clock() for _ in range(3))]\n"
            "    assert total < 2 * (clock() - a)\n",
            7,
            id="a comprehension rebinding a summed duration after its sum",
        ),
        pytest.param(
            "import unittest\n"
            "from time import monotonic as clock\n"
            "class C(unittest.TestCase):\n"
            "    def test_a(self) -> None:\n"
            "        a = clock()\n"
            "        self.assertLess(clock() - a, 2 * (clock() - a), 'slower than expected')\n",
            6,
            id="two durations given to an assertion with a message",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    a = clock()\n"
            "    assert (clock() - a) - (clock() - a) < 2 * (clock() - a)\n",
            4,
            id="a difference of two durations",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a(texts: list) -> None:\n"
            "    took = 0.0\n"
            "    for text in texts:\n"
            "        previous = took\n"
            "        a = clock()\n"
            "        read(text)\n"
            "        took = clock() - a\n"
            "        assert took < 8 * previous\n",
            9,
            id="a duration carried to the next iteration",
        ),
        pytest.param(
            "import time\n"
            "def test_a() -> None:\n"
            "    started = time.monotonic()\n"
            "    run_killed()\n"
            "    assert time.monotonic() - started < 30\n",
            5,
            id="a watchdog bound",
        ),
        pytest.param(
            "import time\n"
            "class C:\n"
            "    def test_a(self) -> None:\n"
            "        began = time.monotonic()\n"
            "        wait()\n"
            "        self.assertGreaterEqual(time.monotonic() - began, 0.2)\n",
            6,
            id="a lower bound",
        ),
        pytest.param(
            "import time\n"
            "def test_a() -> None:\n"
            "    total = 0.0\n"
            "    for text in ('a', 'b'):\n"
            "        start = time.perf_counter()\n"
            "        read(text)\n"
            "        total += time.perf_counter() - start\n"
            "    runs = 0\n"
            "    runs += 2\n"
            "    assert total < 30 * runs\n",
            10,
            id="a summed duration held to a bound an augmented count scales",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    a = clock()\n"
            "    assert -(clock() - a) > -30\n",
            4,
            id="a negated duration against a negated bound",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a(flag: bool) -> None:\n"
            "    a = clock()\n"
            "    limit = 5 if flag else 10\n"
            "    assert clock() - a < limit\n",
            5,
            id="a bound chosen by an if-expression",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    a = clock()\n"
            "    assert (took := clock() - a) < 30\n"
            "    print(took)\n",
            4,
            id="a duration bound by an assignment expression against a bound",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    a = clock()\n"
            "    assert max(*[clock() - a]) < min(*[30, 60])\n",
            4,
            id="a duration unpacked into a fold against bounds unpacked into one",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "class C:\n"
            "    def test_a(self) -> None:\n"
            "        a = clock()\n"
            "        self.assertLess(clock() - a, self.limit())\n",
            5,
            id="a duration against a bound a method returns",
        ),
        pytest.param(
            "import unittest\n"
            "from time import monotonic as clock\n"
            "class C(unittest.TestCase):\n"
            "    def test_a(self) -> None:\n"
            "        a = clock()\n"
            "        self.assertLess(first=clock() - a, second=30)\n",
            6,
            id="a duration given to an assertion by keyword",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def first() -> float:\n"
            "    return clock() - second()\n"
            "def second() -> float:\n"
            "    return clock() - third()\n"
            "def third() -> float:\n"
            "    return clock()\n"
            "def test_a() -> None:\n"
            "    assert second() < 30\n",
            9,
            id="the duration a chain of helpers settles on, held to a bound",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def first() -> float:\n"
            "    return clock() - second()\n"
            "def second() -> float:\n"
            "    return clock() - first()\n"
            "def test_a() -> None:\n"
            "    assert first() < 30\n",
            7,
            id="helpers whose recursion keeps their kinds alternating, refused",
        ),
        pytest.param(
            "from datetime import datetime as dt\n"
            "def test_a() -> None:\n"
            "    s = dt.now()\n"
            "    assert (dt.now() - s).total_seconds() < 5\n",
            4,
            id="a duration whose seconds a method gives",
        ),
        pytest.param(
            "from datetime import datetime as dt\n"
            "def test_a() -> None:\n"
            "    s = dt.now()\n"
            "    took = dt.now() - s\n"
            "    assert took.total_seconds() < 5\n",
            5,
            id="a duration whose seconds a method gives, through a name",
        ),
        pytest.param(
            "import pytest\n"
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    a = clock()\n"
            "    assert pytest.approx(clock() - a, abs=1) == 1\n",
            5,
            id="a duration approx takes, on the left",
        ),
        pytest.param(
            "import math\n"
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    a = clock()\n"
            "    assert math.isclose(clock() - a, 1)\n",
            5,
            id="a duration isclose takes",
        ),
        pytest.param(
            "import math\n"
            "import unittest\n"
            "from time import monotonic as clock\n"
            "class C(unittest.TestCase):\n"
            "    def test_a(self) -> None:\n"
            "        a = clock()\n"
            "        self.assertTrue(math.isclose(clock() - a, 1))\n",
            7,
            id="a duration isclose takes, given to an assertion",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    a = clock()\n"
            "    assert 30 > clock() - a\n",
            4,
            id="a duration on the right of its bound",
        ),
        pytest.param(
            "import unittest\n"
            "from time import monotonic as clock\n"
            "class C(unittest.TestCase):\n"
            "    def test_a(self) -> None:\n"
            "        a = clock()\n"
            "        self.assertAlmostEqual(1.0, 1.0, None, None, clock() - a)\n",
            6,
            id="a duration given to an assertion after its first two arguments",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    def took() -> float:\n"
            "        a = clock()\n"
            "        return clock() - a\n"
            "    assert took() < 30\n"
            "def test_b() -> None:\n"
            "    def took() -> float:\n"
            "        return clock()\n"
            "    report(took())\n",
            6,
            id="a duration a helper returns, where a helper of the same name returns a reading",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    def took() -> float:\n"
            "        return clock()\n"
            "    report(took())\n"
            "def test_b() -> None:\n"
            "    def took() -> float:\n"
            "        a = clock()\n"
            "        return clock() - a\n"
            "    assert took() < 30\n",
            10,
            id="a duration a helper returns, where a helper of the same name defined before it returns a reading",
        ),
        pytest.param(
            "import timeit\ndef test_a() -> None:\n    assert timeit.timeit('pass', number=10) < 0.5\n",
            3,
            id="the duration timeit's timed runs return, held to a bound",
        ),
        pytest.param(
            "import timeit\ndef test_a() -> None:\n    assert min(timeit.repeat('pass', number=10)) < 0.5\n",
            3,
            id="the least of the durations timeit's repeated runs return, held to a bound",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    a = clock()\n"
            "    durations = [clock() - a, clock() - a]\n"
            "    assert len(durations) == 2\n",
            5,
            id="durations only counted, refused",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    a = clock()\n"
            "    assert isinstance(clock() - a, float)\n",
            4,
            id="a duration's type only checked, refused",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    a = clock()\n"
            "    assert is_quick(clock() - a)\n",
            4,
            id="a duration handed to a helper inside an assertion, refused",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    a = clock()\n"
            "    assert_quick(clock() - a, 30)\n",
            4,
            id="a duration first among the arguments of an assertion unittest does not define",
        ),
        pytest.param(
            "import unittest\n"
            "from time import monotonic as clock\n"
            "class C(unittest.TestCase):\n"
            "    def test_a(self) -> None:\n"
            "        a = clock()\n"
            "        self.assertQuick(30, clock() - a)\n",
            6,
            id="a duration second among the arguments of a TestCase assertion unittest does not define",
        ),
    ],
)
def test_an_assertion_that_holds_a_clock_duration_fails(source: str, line: int) -> None:
    assert clock_lines(source) == [f"{SUITE}:{line}"]
    assert clock_lines(source, HELPER) == [f"{HELPER}:{line}"]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "import time\n"
            "def test_a() -> None:\n"
            "    deadline = time.monotonic() + 5\n"
            "    while not done() and time.monotonic() < deadline:\n"
            "        time.sleep(0.1)\n"
            "    assert time.monotonic() < deadline + 1\n",
            id="a polling deadline, a reading moved by a constant",
        ),
        pytest.param(
            "import time\n"
            "class C:\n"
            "    def test_a(self) -> None:\n"
            "        owner = {'created': time.time(), 'pid': 1}\n"
            "        written = [time.time() - 600]\n"
            "        self.assertEqual(owner, read_back())\n"
            "        self.assertEqual(written, read_times())\n",
            id="a clock time recorded in a document and compared as the document",
        ),
        pytest.param(
            "import time\n"
            "def test_a() -> None:\n"
            "    older = time.time() - 600\n"
            "    newer = time.time() - 60\n"
            "    assert older < newer\n",
            id="two clock times moved back by constants, compared as times",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a(checks: list) -> None:\n"
            "    a = clock()\n"
            "    checks[0](clock() - a)\n",
            id="a call through a subscript",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def first() -> float:\n"
            "    return clock() - second()\n"
            "def second() -> float:\n"
            "    return clock() - third()\n"
            "def third() -> float:\n"
            "    return clock()\n"
            "def test_a() -> None:\n"
            "    assert first() < 30\n",
            id="a chain of helpers whose kinds settle only after several readings",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    a = clock()\n"
            "    assert run(), f'took {clock() - a:.1f}s'\n",
            id="a duration an assert statement's message reports",
        ),
        pytest.param(
            "import unittest\n"
            "from time import monotonic as clock\n"
            "class C(unittest.TestCase):\n"
            "    def test_a(self) -> None:\n"
            "        a = clock()\n"
            "        self.assertTrue(run(), f'took {clock() - a:.1f}s')\n"
            "        self.assertAlmostEqual(1.0, run(), 3, f'took {clock() - a:.1f}s')\n",
            id="a duration an assertion call's message reports, given by position",
        ),
        pytest.param(
            "import unittest\n"
            "from time import monotonic as clock\n"
            "class C(unittest.TestCase):\n"
            "    def test_a(self) -> None:\n"
            "        a = clock()\n"
            "        self.assertTrue(run(), msg=f'took {clock() - a:.1f}s')\n",
            id="a duration an assertion call's message reports, given by keyword",
        ),
        pytest.param(
            "from time import monotonic as clock\n"
            "def test_a() -> None:\n"
            "    def took() -> float:\n"
            "        a = clock()\n"
            "        return clock() - a\n"
            "    report(took())\n"
            "def test_b() -> None:\n"
            "    def took() -> float:\n"
            "        return clock()\n"
            "    held = clock() - took()\n"
            "    assert held < 5\n",
            id="a name bound to a reading less a helper sharing its name with one returning a duration, a stated limit",
        ),
    ],
)
def test_a_clock_reading_no_assertion_holds_as_a_duration_passes(source: str) -> None:
    assert clock_lines(source) == []


@pytest.mark.parametrize(
    "clock",
    [
        "time.time",
        "time.time_ns",
        "time.monotonic",
        "time.monotonic_ns",
        "time.perf_counter",
        "time.perf_counter_ns",
        "time.process_time",
        "time.process_time_ns",
        "time.thread_time",
        "time.thread_time_ns",
        "datetime.datetime.now",
        "datetime.datetime.utcnow",
        "datetime.datetime.today",
        "datetime.date.today",
        "timeit.default_timer",
    ],
)
def test_each_clock_s_duration_fails_against_another_and_against_a_bound(clock: str) -> None:
    timed = f"import {clock.split('.')[0]}\ndef test_a() -> None:\n    a = {clock}()\n    small = {clock}() - a\n"
    assert clock_lines(timed + f"    assert {clock}() - a < 2 * small\n") == [f"{SUITE}:5"]
    assert clock_lines(timed + "    assert small < 30\n") == [f"{SUITE}:5"]
    assert clock_lines(timed + "    assert small\n") == [f"{SUITE}:5"]
    assert clock_lines(timed + "    report(small)\n") == []


@pytest.mark.parametrize(
    "folded",
    [
        "min([clock() - a])",
        "max([clock() - a])",
        "sum([clock() - a])",
        "abs(clock() - a)",
        "round(clock() - a, 3)",
        "float(clock() - a)",
        "int(clock() - a)",
        "sorted([clock() - a])[0]",
        "statistics.mean([clock() - a])",
        "statistics.median([clock() - a])",
    ],
)
def test_a_duration_through_each_fold_fails_against_another_and_against_a_bound(folded: str) -> None:
    timed = "import statistics\nfrom time import monotonic as clock\ndef test_a() -> None:\n    a = clock()\n"
    assert clock_lines(timed + f"    assert {folded} < 2 * (clock() - a)\n") == [f"{SUITE}:5"]
    assert clock_lines(timed + f"    assert {folded} < 30\n") == [f"{SUITE}:5"]


def test_helpers_whose_recursion_brings_back_an_earlier_round_take_the_strongest_kind_of_its_cycle() -> None:
    # The kinds of first and second settle out of phase: first is a duration in one round of the cycle and second in
    # the other, so neither the cycle's last round nor any one round holds both, and only the join refuses each use.
    source = (
        "from time import monotonic as clock\n"
        "def first() -> float:\n"
        "    return clock() - first()\n"
        "def second() -> float:\n"
        "    return first()\n"
        "def test_a() -> None:\n"
        "    assert second() < 30\n"
        "    held = first()\n"
        "    assert held < 30\n"
    )
    assert clock_lines(source) == [f"{SUITE}:7", f"{SUITE}:9"]


def test_a_chain_of_helpers_settles_however_many_rounds_its_depth_takes() -> None:
    # Each helper subtracts the next from a reading, so the kinds alternate down the chain, and the callers come
    # first, so each round settles one more helper: a chain this deep takes more rounds than the old join ran.
    depth = 12
    helpers = "".join(
        f"def helper_{level}() -> float:\n    return clock() - helper_{level - 1}()\n" for level in range(depth, 0, -1)
    )
    source = f"from time import monotonic as clock\n{helpers}def helper_0() -> float:\n    return clock()\n"
    tested = source.count("\n") + 2
    assert clock_lines(f"{source}def test_a() -> None:\n    assert helper_{depth}() < 30\n") == []
    deepest_duration = f"{source}def test_a() -> None:\n    assert helper_{depth - 1}() < 30\n"
    assert clock_lines(deepest_duration) == [f"{SUITE}:{tested}"]


def test_the_suite_that_was_the_one_timer_is_read_as_any_suite() -> None:
    path = "skills/ejryan89-skill-core/scripts/test_time_in_proportion.py"
    assert clock_lines(RATIO_TIMED_BY_ITSELF, path) == [f"{path}:10"]


@pytest.mark.parametrize(
    "path",
    [
        "tests/validation/policy.py",
        "tests/run_validation.py",
        "tests/fixtures/sample/test_fixture.py",
        "tools/timer.py",
        "skills/a/scripts/reader.py",
    ],
)
def test_a_file_that_is_no_suite_and_no_helper_of_one_is_not_read(path: str) -> None:
    # A suite with neither form is read beside it, so each policy reads a file and its answer is a judgment.
    files = {path: RATIO_TIMED_BY_ITSELF + "import os\nUSER = os.getuid()\n", "tests/test_plain.py": "VALUE = 1\n"}
    assert fixture_runner(files) == ([], [])


def test_a_file_left_unread_does_not_stop_the_reading_of_the_suites_after_it() -> None:
    violating = RATIO_TIMED_BY_ITSELF + "import os\nUSER = os.getuid()\n"
    files = {"tests/fixtures/sample/test_fixture.py": violating, SUITE: violating}
    assert fixture_runner(files) == ([f"{SUITE}:10"], [f"{SUITE}:12"])


def test_each_suite_s_problems_are_named_and_not_only_the_last_suite_s() -> None:
    violating = RATIO_TIMED_BY_ITSELF + "import os\nUSER = os.getuid()\n"
    other = "tests/test_other.py"
    assert fixture_runner({SUITE: violating, other: violating}) == (
        [f"{SUITE}:10", f"{other}:10"],
        [f"{SUITE}:12", f"{other}:12"],
    )


def test_an_assertion_that_holds_a_clock_duration_is_refused_with_what_to_assert_instead() -> None:
    source = "import time\ndef test_a() -> None:\n    a = time.monotonic()\n    assert time.monotonic() - a < 30\n"
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary) / "repository with spaces"
        write_fixture_tree(root, {SUITE: source})
        problems = clock_problems(root, [root / SUITE])
    assert problems == [
        f"{SUITE}:4 holds a clock duration in an assertion, a verdict a loaded runner skews; count the reading's steps "
        "or the characters it reads, move a test clock through the code's own seam, or assert the condition the limit "
        "stands for"
    ]


def test_a_suite_or_helper_that_does_not_parse_is_named_by_each_runner_rule() -> None:
    for path in (SUITE, HELPER):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository with spaces"
            write_fixture_tree(root, {path: "def test_a(:\n"})
            clocks, users = clock_problems(root, [root / path]), user_problems(root, [root / path])
        assert clocks == users == [f"{path} does not parse: invalid syntax at line 1"]


@pytest.mark.parametrize(
    ("read", "spelled"),
    [
        pytest.param("import os\nEXPECTED = f'seals-{os.geteuid()}'\n", "os.geteuid", id="os.geteuid"),
        pytest.param("from os import getuid as uid\nEXPECTED = uid()\n", "os.getuid", id="os.getuid imported"),
        pytest.param("import getpass\nEXPECTED = getpass.getuser()\n", "getpass.getuser", id="getpass.getuser"),
        pytest.param("import os\nEXPECTED = os.environ['USER']\n", "os.environ[USER]", id="the USER variable"),
        pytest.param("import os\nEXPECTED = os.getenv('LOGNAME')\n", "os.getenv(LOGNAME)", id="os.getenv"),
        pytest.param(
            "import os\nEXPECTED = os.environ.get('USERNAME', '')\n",
            "os.environ.get(USERNAME)",
            id="os.environ.get",
        ),
        pytest.param("import os\nEXPECTED = os.getgid()\n", "os.getgid", id="os.getgid"),
        pytest.param("import os\nEXPECTED = os.getegid()\n", "os.getegid", id="os.getegid"),
        pytest.param("import os\nEXPECTED = os.getgroups()\n", "os.getgroups", id="os.getgroups"),
        pytest.param("import os\nEXPECTED = os.getlogin()\n", "os.getlogin", id="os.getlogin"),
        pytest.param("import pwd\nEXPECTED = pwd.getpwuid(0).pw_name\n", "pwd.getpwuid", id="pwd.getpwuid"),
    ],
)
def test_a_read_of_the_user_fails_in_a_suite_and_in_its_helper(read: str, spelled: str) -> None:
    for path in (SUITE, HELPER):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository with spaces"
            write_fixture_tree(root, {path: read})
            assert user_problems(root, [root / path]) == [
                f"{path}:2 reads the user it runs as with {spelled}, so its outcome depends on who runs it; patch the "
                "user, or leave the case out by test_permission_denial.can_deny_access in "
                "skills/ejryan89-skill-core/scripts/test_permission_denial.py"
            ]


@pytest.mark.parametrize(
    "source",
    [
        "import os\ndef test_a(monkeypatch):\n    monkeypatch.setattr(os, 'geteuid', lambda: 0)\n",
        "import os\nfrom unittest import mock\nPATCH = mock.patch('os.getuid', return_value=1000)\n",
        "import os\ndef test_a() -> None:\n    os.environ['USER'] = 'someone'\n    os.environ['HOME'] = '/elsewhere'\n",
        "import os\nENVIRONMENT = {**os.environ, 'USER': 'someone'}\n",
        "import os\ndef test_a(name: str) -> None:\n    assert os.getenv(name) is None\n"
        "    assert os.environ[name] == ''\n",
    ],
)
def test_a_patch_or_a_setting_of_the_user_passes(source: str) -> None:
    assert user_lines(source) == []


def test_the_probe_s_own_home_reads_the_user_and_sets_its_mode() -> None:
    home = "skills/ejryan89-skill-core/scripts/test_permission_denial.py"
    source = "import os\nfrom pathlib import Path\ndef can_deny_access():\n    return os.geteuid() != 0\n"
    # A suite with neither form is read beside it, so the policy reads a file and its answer is a judgment.
    files = {home: source + "def test_a(p: Path):\n    p.chmod(0)\n", "tests/test_plain.py": "VALUE = 1\n"}
    assert fixture_runner(files)[1] == []


@pytest.mark.parametrize(
    ("setting", "spelled"),
    [
        pytest.param("path.chmod(0)", "0", id="no permission"),
        pytest.param("os.chmod(path, stat.S_IRUSR | stat.S_IXUSR)", "stat.S_IRUSR | stat.S_IXUSR", id="os.chmod"),
        pytest.param("path.parent.chmod(0o555)", "365", id="a folder no one may change"),
        pytest.param("path.chmod(stat.S_IWRITE)", "stat.S_IWRITE", id="write alone"),
        pytest.param("path.lchmod(mode=0o300)", "192", id="by keyword, unreadable"),
        pytest.param("path.chmod(MODE)", "MODE", id="a module constant"),
        pytest.param("path.chmod(given)", "given", id="a parameter"),
        pytest.param("path.chmod(stat.S_IMODE(path.stat().st_mode) & ~0o222)", "stat.S_IMODE", id="a mode read back"),
        pytest.param("path.chmod()", "an unread mode", id="a mode it cannot find"),
        pytest.param(
            "path.chmod(stat.S_IFREG | stat.S_IRWXU)", "stat.S_IFREG | stat.S_IRWXU", id="a stat name no permission bit"
        ),
        pytest.param("path.chmod(0o700 ^ 0o400)", "448 ^ 256", id="an exclusive or that clears the read"),
        pytest.param("mode: int = 0o500; path.chmod(mode)", "mode", id="an annotated binding"),
        pytest.param("mode: int; path.chmod(mode)", "mode", id="an annotation with no value"),
        pytest.param("mode = 0o700; mode = mode & ~0o222; path.chmod(mode)", "mode", id="a name bound from itself"),
        pytest.param("a = b | 0o100; b = a & 0o700; path.chmod(a)", "a", id="two names bound from each other"),
        pytest.param("os.lchmod(path, 0)", "0", id="os.lchmod"),
        pytest.param("os.fchmod(path.open().fileno(), 0o300)", "192", id="os.fchmod"),
        pytest.param("path.chmod(0o700); path.chmod(0)", "0", id="a refusing mode after a granting one"),
        pytest.param(
            "path.chmod(0o700 if given else 0)", "448 if given else 0", id="an if-expression refusing otherwise"
        ),
        pytest.param("path.chmod(~given)", "~given", id="the complement of a mode it cannot find"),
        pytest.param(
            "path.chmod(given if given else 0o700)",
            "given if given else 448",
            id="an if-expression with an unread choice",
        ),
        pytest.param("for mode in given_modes(): path.chmod(mode)", "mode", id="a loop over a call"),
    ],
)
def test_a_mode_only_another_user_is_refused_fails_outside_a_skip_on_the_probe(setting: str, spelled: str) -> None:
    source = (
        "import os\nimport stat\nimport sys\nimport unittest\nfrom pathlib import Path\nMODE = 0o500\n"
        "class C(unittest.TestCase):\n"
        "    @unittest.skipIf(sys.platform == 'win32', 'Windows keeps no permission bits but read-only')\n"
        f"    def test_a(self, path: Path = Path('a'), given: int = 0o700) -> None:\n        {setting}\n"
    )
    problems = fixture_runner({SUITE: source})[1]
    assert problems == [f"{SUITE}:10"], problems
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary) / "repository with spaces"
        write_fixture_tree(root, {SUITE: source})
        (message,) = user_problems(root, [root / SUITE])
    assert message.startswith(f"{SUITE}:10 sets the mode {spelled}"), message


@pytest.mark.parametrize(
    "setting",
    [
        pytest.param("path.chmod(stat.S_IREAD)", id="a read-only mark"),
        pytest.param("path.chmod(0o444)", id="read-only for everyone"),
        pytest.param("path.chmod(stat.S_IREAD | stat.S_IWRITE)", id="read and write"),
        pytest.param("os.chmod(path, 0o755 if path.is_dir() else 0o644)", id="either of two granting modes"),
        pytest.param("for mode in (0o770, 0o707, 0o777):\n            path.chmod(mode)", id="a loop of granting modes"),
        pytest.param("path.chmod(OWNER_ONLY)", id="a module constant"),
        pytest.param("mode = OWNER_ONLY | stat.S_ISVTX\n        path.chmod(mode)", id="a local name"),
        pytest.param("os.chmod(path, stat.S_IRWXU)", id="every permission for the owner"),
        pytest.param("path.chmod(0o700 ^ 0o070)", id="an exclusive or that keeps the owner's bits"),
        pytest.param("mode: int = 0o700; path.chmod(mode)", id="an annotated binding"),
        pytest.param("path.chmod(0o777 & ~0o022)", id="a complement that clears others' write"),
        pytest.param("os.chmod(path, 0o755 if path.is_dir() else OWNER_ONLY)", id="an if-expression choosing a name"),
        pytest.param(
            "os.chmod(path, OWNER_ONLY if path.is_dir() else 0o644)", id="an if-expression choosing a name first"
        ),
        pytest.param("mode: int; mode = 0o700; path.chmod(mode)", id="an annotation and then a binding"),
    ],
)
def test_a_mode_every_user_is_refused_or_granted_alike_passes(setting: str) -> None:
    source = (
        "import os\nimport stat\nfrom pathlib import Path\nOWNER_ONLY = 0o700\n"
        f"def test_a(path: Path) -> None:\n        {setting}\n"
    )
    assert user_lines(source) == []


def choices(owners: int) -> str:
    """A suite that sets, in one operation, every mode a loop over this many modes and eight modes granting the owner
    everything combine."""
    owner = ", ".join(oct(0o10 * (index % 8) + 0o1000 * (index // 8)) for index in range(owners))
    return (
        "from pathlib import Path\n"
        "def test_a(path: Path) -> None:\n"
        f"    for owner in ({owner},):\n"
        "        for other in (0o700, 0o701, 0o702, 0o703, 0o704, 0o705, 0o706, 0o707):\n"
        "            path.chmod(owner | other)\n"
    )


def looped(count: int) -> str:
    """A suite that sets each of this many modes a loop goes over, each granting the owner everything, in one
    operation with a single mode."""
    modes = ", ".join(oct(0o700 + (index % 64) + 0o1000 * (index // 64)) for index in range(count))
    return (
        "from pathlib import Path\n"
        "def test_a(path: Path) -> None:\n"
        f"    for mode in ({modes},):\n"
        "        path.chmod(mode | 0o700)\n"
    )


def test_a_mode_of_as_many_choices_as_the_reading_follows_is_read() -> None:
    assert user_lines(choices(8)) == []
    assert user_lines(looped(64)) == []


def test_a_mode_of_more_choices_than_the_reading_follows_fails_as_unread() -> None:
    assert user_lines(choices(9)) == [f"{SUITE}:5"]
    assert user_lines(looped(65)) == [f"{SUITE}:4"]


@pytest.mark.parametrize(
    "name",
    [
        "S_ISUID",
        "S_ISGID",
        "S_ISVTX",
        "S_IRWXU",
        "S_IRUSR",
        "S_IWUSR",
        "S_IXUSR",
        "S_IRWXG",
        "S_IRGRP",
        "S_IWGRP",
        "S_IXGRP",
        "S_IRWXO",
        "S_IROTH",
        "S_IWOTH",
        "S_IXOTH",
        "S_IREAD",
        "S_IWRITE",
        "S_IEXEC",
    ],
)
def test_a_mode_through_each_stat_permission_bit_is_read(name: str) -> None:
    source = "import stat\nfrom pathlib import Path\ndef test_a(path: Path) -> None:\n"
    assert user_lines(source + f"    path.chmod(stat.S_IRWXU | stat.{name})\n") == []
    assert user_lines(source + f"    path.chmod(stat.{name} & ~stat.S_IRUSR)\n") == [f"{SUITE}:4"]


@pytest.mark.parametrize(
    "bindings",
    [
        pytest.param("MODE = MODE & ~0o222\n", id="a module constant bound from itself"),
        pytest.param("MODE = OTHER | 0o100\nOTHER = MODE & 0o700\n", id="two module constants bound from each other"),
    ],
)
def test_a_module_constant_bound_in_terms_of_itself_is_unread_and_fails_naming_its_line(bindings: str) -> None:
    source = "from pathlib import Path\n" + bindings + "def test_a(path: Path) -> None:\n    path.chmod(MODE)\n"
    assert user_lines(source) == [f"{SUITE}:{source.count(chr(10))}"]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            f"import unittest\n{PROBE_IMPORT}DENIABLE = unittest.skipUnless(can_deny_access(), 'root')\n"
            "class C(unittest.TestCase):\n    @DENIABLE\n    def test_a(self) -> None:\n        PATH.chmod(0)\n",
            id="a guard bound at module level",
        ),
        pytest.param(
            f"import contextlib\nimport unittest\n{PROBE_IMPORT}"
            "DENIABLE = unittest.skipUnless(can_deny_access(), 'root')\n"
            "@contextlib.contextmanager\n@DENIABLE\ndef held(path):\n    path.parent.chmod(0o555)\n    yield\n",
            id="a helper that sets it",
        ),
        pytest.param(
            f"import sys\nimport unittest\n{PROBE_IMPORT}"
            "@unittest.skipIf(sys.platform == 'win32' or not can_deny_access(), 'root')\n"
            "class C(unittest.TestCase):\n    def test_a(self) -> None:\n        PATH.chmod(0)\n",
            id="a class, its condition reading the platform too",
        ),
        pytest.param(
            "import pytest\nimport test_permission_denial as probe\n"
            "@pytest.mark.skipif(not probe.can_deny_access(), reason='root')\n"
            "def test_a(tmp_path) -> None:\n    tmp_path.chmod(0)\n",
            id="a pytest mark on a test",
        ),
        pytest.param(
            "import sys\nimport unittest\n"
            "@unittest.skipUnless(sys.platform in ('win32', 'cygwin'), 'Windows only')\n"
            "def test_a() -> None:\n    PATH.chmod(0)\n",
            id="a test that runs on Windows alone",
        ),
        pytest.param(
            f"import unittest\n{PROBE_IMPORT}"
            "class C(unittest.TestCase):\n"
            "    @unittest.skipUnless(can_deny_access(), 'root')\n"
            "    def test_a(self) -> None:\n"
            "        def deny() -> None:\n            PATH.chmod(0)\n        deny()\n",
            id="a function defined in a guarded test",
        ),
        pytest.param(
            f"import platform\nimport unittest\n{PROBE_IMPORT}"
            "@unittest.skipIf(platform.system() != 'Windows' and not can_deny_access(), 'root')\n"
            "def test_a() -> None:\n    PATH.chmod(0)\n",
            id="a condition that reads the platform through a call",
        ),
        pytest.param(
            "import sys\nimport unittest\n"
            "@unittest.skipIf(sys.platform in ('linux', 'darwin'), 'POSIX keeps permission bits')\n"
            "def test_a() -> None:\n    PATH.chmod(0)\n",
            id="a skip on Linux and macOS by sys.platform",
        ),
        pytest.param(
            "import os\nimport unittest\n"
            "@unittest.skipIf(os.name == 'posix', 'POSIX keeps permission bits')\n"
            "def test_a() -> None:\n    PATH.chmod(0)\n",
            id="a skip on Linux and macOS by os.name",
        ),
        pytest.param(
            "import platform\nimport unittest\n"
            "@unittest.skipIf(platform.system() in ('Linux', 'Darwin'), 'POSIX keeps permission bits')\n"
            "def test_a() -> None:\n    PATH.chmod(0)\n",
            id="a skip on Linux and macOS by platform.system",
        ),
        pytest.param(
            f"import os\nimport unittest\n{PROBE_IMPORT}"
            "@unittest.skipIf(not (os.name == 'nt') and not can_deny_access(), 'root')\n"
            "def test_a() -> None:\n    PATH.chmod(0)\n",
            id="a negated platform comparison",
        ),
        pytest.param(
            f"import sys\nimport unittest\n{PROBE_IMPORT}"
            "@unittest.skipUnless(can_deny_access() and sys.platform != 'win32', 'root')\n"
            "def test_a() -> None:\n    PATH.chmod(0)\n",
            id="a skip unless the probe and the platform both allow",
        ),
    ],
)
def test_a_mode_only_another_user_is_refused_passes_under_a_skip_on_the_probe(source: str) -> None:
    assert user_lines(source) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            f"import unittest\n{PROBE_IMPORT}"
            "@unittest.skipIf(can_deny_access(), 'backwards')\ndef test_a() -> None:\n    PATH.chmod(0)\n",
            id="a skip whose condition runs root",
        ),
        pytest.param(
            f"import pytest\n{PROBE_IMPORT}"
            "@pytest.mark.skipif(not can_deny_access(), reason='root')\ndef held(path):\n    path.chmod(0)\n",
            id="a pytest mark on a helper, which does nothing",
        ),
        pytest.param(
            f"import os\nimport unittest\n{PROBE_IMPORT}"
            "@unittest.skipUnless(can_deny_access() and FAST, 'root')\ndef test_a() -> None:\n    PATH.chmod(0)\n",
            id="a condition that reads more than the platform and the probe",
        ),
        pytest.param(
            "import unittest\nDENIABLE = unittest.skipUnless(True, 'never')\n"
            "@DENIABLE\ndef test_a() -> None:\n    PATH.chmod(0)\n",
            id="a guard that skips nothing",
        ),
        pytest.param(
            f"import unittest\n{PROBE_IMPORT}"
            "@unittest.skipUnless(can_deny_access(), 'root')\ndef test_a() -> None:\n    pass\n"
            "def test_b() -> None:\n    PATH.chmod(0)\n",
            id="a guard on another test",
        ),
        pytest.param(
            f"import os\nimport unittest\n{PROBE_IMPORT}"
            "@unittest.skipIf(os.getenv('CI') == 'true' or not can_deny_access(), 'root')\n"
            "def test_a() -> None:\n    PATH.chmod(0)\n",
            id="a condition that compares a call given arguments",
        ),
        pytest.param(
            f"import sys\nimport unittest\n{PROBE_IMPORT}"
            "@unittest.skipUnless(sys.platform < 'win' and can_deny_access(), 'root')\n"
            "def test_a() -> None:\n    PATH.chmod(0)\n",
            id="a condition that orders the platform",
        ),
        pytest.param(
            "import os\nfrom unittest import mock\n"
            "@mock.patch('os.getcwd')\ndef test_a(getcwd) -> None:\n    PATH.chmod(0)\n",
            id="a decorator that is no skip",
        ),
        pytest.param(
            "import pytest\n@pytest.mark.slow\ndef test_a() -> None:\n    PATH.chmod(0)\n",
            id="a mark that is no call",
        ),
        pytest.param(
            "import unittest\nDENIABLE = unittest.skip\n@DENIABLE\ndef test_a() -> None:\n    PATH.chmod(0)\n",
            id="a name bound to no call",
        ),
        pytest.param(
            "import sys\nimport unittest\n"
            "@unittest.skipIf(sys.platform == 'linux', 'Linux')\ndef test_a() -> None:\n    PATH.chmod(0)\n",
            id="a skip on Linux alone",
        ),
        pytest.param(
            "import sys\nimport unittest\n"
            "@unittest.skipIf(sys.platform == 'darwin', 'macOS')\ndef test_a() -> None:\n    PATH.chmod(0)\n",
            id="a skip on macOS alone",
        ),
        pytest.param(
            f"import sys\nimport unittest\n{PROBE_IMPORT}"
            "@unittest.skipIf(sys.platform == 'win32' and not can_deny_access(), 'root')\n"
            "def test_a() -> None:\n    PATH.chmod(0)\n",
            id="a skip on Windows as root alone",
        ),
        pytest.param(
            "import platform\nimport unittest\n"
            "@unittest.skipIf(platform.system(*NAMES) in ('Linux', 'Darwin'), 'POSIX')\n"
            "def test_a() -> None:\n    PATH.chmod(0)\n",
            id="a platform call given arguments",
        ),
        pytest.param(
            "import unittest\n@unittest.skipIf(not FAST, 'slow')\ndef test_a() -> None:\n    PATH.chmod(0)\n",
            id="a negated condition it cannot read",
        ),
        pytest.param("from pathlib import Path\nPath('a').chmod(0)\n", id="a mode set at module level"),
    ],
)
def test_a_mode_only_another_user_is_refused_fails_under_any_other_skip(source: str) -> None:
    assert len(user_lines(source)) == 1


def test_a_helper_module_is_read_for_the_user_and_not_for_the_mode_it_sets() -> None:
    # A helper sets a mode for a case its suite selects, by the probe, at run time, which no decorator states.
    source = "def unreadable(path):\n    path.chmod(0)\n"
    assert user_lines(source, HELPER) == []
    assert user_lines(source) == [f"{SUITE}:2"]


NOT_READ_MESSAGE = "no module was read, so the NOT_READ policy could not judge anything"
CATALOGUE_MESSAGE = "no module was read, so the CATALOGUE_TESTS policy could not judge anything"
SKIP_MESSAGE = "no Python file was read, so the SKIP_ALLOWED policy could not judge anything"
LATER_MESSAGE = "no Python file was read, so the later-comment policy could not judge anything"
CLOCK_MESSAGE = "no suite or helper module was read, so the clock policy could not judge anything"
USER_MESSAGE = "no suite or helper module was read, so the user policy could not judge anything"


@pytest.mark.parametrize(
    ("policy", "message", "files"),
    [
        (not_read_problems, NOT_READ_MESSAGE, []),
        (not_read_problems, NOT_READ_MESSAGE, ["tests/test_only.py", "notes.md"]),
        (catalogue_test_problems, CATALOGUE_MESSAGE, []),
        (catalogue_test_problems, CATALOGUE_MESSAGE, ["tests/test_only.py", "notes.md"]),
        (skip_problems, SKIP_MESSAGE, []),
        (skip_problems, SKIP_MESSAGE, ["tests/fixtures/case/test_only.py", "notes.md"]),
        (later_comment_problems, LATER_MESSAGE, []),
        (later_comment_problems, LATER_MESSAGE, ["tests/fixtures/case/test_only.py", "notes.md"]),
        (clock_problems, CLOCK_MESSAGE, []),
        (clock_problems, CLOCK_MESSAGE, ["tests/fixtures/case/test_only.py", "tools/plain.py", "notes.md"]),
        (user_problems, USER_MESSAGE, []),
        (user_problems, USER_MESSAGE, ["tests/fixtures/case/test_only.py", "tools/plain.py", "notes.md"]),
        # The probe's own home is the one suite the user policy leaves out.
        (user_problems, USER_MESSAGE, ["skills/ejryan89-skill-core/scripts/test_permission_denial.py"]),
    ],
)
def test_a_table_policy_that_read_no_module_says_so(
    policy: Callable[[Path, list[Path]], list[str]], message: str, files: list[str]
) -> None:
    """Given no module it reads, or only files it does not, each table policy, and each policy over the checked
    Python or the suites and their helpers, says it judged nothing, never a pass."""
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary) / "repository with spaces"
        write_fixture_tree(root, dict.fromkeys(files, "def test_a():\n    pass\n"))
        assert policy(root, [root / name for name in files]) == [message]


# The empty-listing policy calls each policy over a listing of files with an empty listing in a throwaway root.
def _module(name: str, **members: object) -> ModuleType:
    """A policy module named name holding members, each function one the module defines."""
    module = ModuleType(name)
    for key, value in members.items():
        if callable(value):
            value.__module__ = name
        setattr(module, key, value)
    return module


def _passes(root: Path, files: list[Path]) -> list[str]:
    return []


def _refuses(root: Path, files: list[Path]) -> list[str]:
    return [] if files else [nothing_read("file", "fixture")]


def _raises(root: Path, files: list[Path]) -> list[str]:
    raise ValueError("no listing")


def _reads_configuration(root: Path, files: Sequence[Path] | None = None) -> list[str]:
    return [f"{(root / 'pyproject.toml').read_text(encoding='utf-8').strip()} explains nothing"]


def _three(root: Path, files: list[Path], strict: bool) -> list[str]:
    return []


def _named(path: Path, files: list[Path]) -> list[str]:
    return []


def _root_only(root: Path) -> list[str]:
    return []


def _root_lists(root: Path, tree: str = "skills") -> list[str]:
    return [] if repository_files(root) else [nothing_read("file", "fixture")]


def _root_lists_and_passes(root: Path) -> list[str]:
    return [f"{path} is wrong" for path in repository_files(root)]


def _root_reads(root: Path) -> list[str]:
    return [(root / "pyproject.toml").read_text(encoding="utf-8")]


def _root_and_more(root: Path, words: list[str]) -> list[str]:
    return []


def _root_selector(root: Path) -> list[Path]:
    return []


def _place_only(place: Path) -> list[str]:
    return []


def _nothing_given() -> list[str]:
    return []


def _words(root: Path, words: list[str]) -> list[str]:
    return []


def _selector(root: Path, files: list[Path]) -> list[Path]:
    return []


def _iterable(root: Path, files: Iterable[Path] | None = None, *, limit: int = 1) -> list[str]:
    return []


@pytest.mark.parametrize(
    ("members", "expected"),
    [
        pytest.param(
            {"a_problems": _passes},
            ["fixture.a_problems answers an empty listing with no problem"],
            id="an empty success",
        ),
        pytest.param(
            {"a_problems": _iterable},
            ["fixture.a_problems answers an empty listing with no problem"],
            id="an iterable listing with defaults",
        ),
        pytest.param({"a_problems": _refuses}, [], id="a refusal"),
        pytest.param(
            {"a_problems": _reads_configuration, "EMPTY_LISTING_SEEDS": {"a_problems": ("pyproject.toml",)}},
            [],
            id="a fixed file it reads, seeded",
        ),
        pytest.param(
            {"a_problems": _passes, "EMPTY_LISTING_ALLOWED": {"a_problems": "an empty listing is right"}},
            [],
            id="an empty success sanctioned",
        ),
        pytest.param(
            {"a_problems": _refuses, "EMPTY_LISTING_ALLOWED": {"a_problems": "stale"}},
            ["fixture: EMPTY_LISTING_ALLOWED names a_problems, which refuses an empty listing"],
            id="a stale allowance",
        ),
        pytest.param(
            {"a_problems": _refuses, "EMPTY_LISTING_ALLOWED": {"b_problems": "stale"}},
            ["fixture: EMPTY_LISTING_ALLOWED names b_problems, which is no policy this check calls"],
            id="an allowance of no policy",
        ),
        pytest.param(
            {"a_problems": _refuses, "EMPTY_LISTING_SEEDS": {"a_problems": ("missing.toml",)}},
            ["fixture: EMPTY_LISTING_SEEDS names 'missing.toml' for a_problems, which is missing"],
            id="a seed that is no file",
        ),
        pytest.param(
            {"a_problems": _refuses, "EMPTY_LISTING_SEEDS": {"a_problems": ("tools",)}},
            ["fixture: EMPTY_LISTING_SEEDS names 'tools' for a_problems, which is not a file"],
            id="a seed that is a folder",
        ),
        pytest.param(
            {"a_problems": _refuses, "EMPTY_LISTING_SEEDS": {"b_problems": ("pyproject.toml",)}},
            ["fixture: EMPTY_LISTING_SEEDS names b_problems, which is no policy over a listing of files"],
            id="a seed of no policy",
        ),
        pytest.param(
            {
                "a_problems": _three,
                "b_problems": _named,
                "c_problems": _root_and_more,
                "d_problems": _words,
                "e_problems": _root_selector,
                "f_problems": _place_only,
                "g_problems": _nothing_given,
                "kept": _selector,
                "names": _root_only,
            },
            [],
            id="functions that are no policy this check calls",
        ),
        pytest.param(
            {"a_problems": _root_only},
            ["fixture.a_problems answers an empty repository with no problem"],
            id="an empty success of a policy that walks the repository",
        ),
        pytest.param(
            {"a_problems": _root_lists_and_passes},
            ["fixture.a_problems answers an empty repository with no problem"],
            id="an empty success of a policy that lists the repository through git",
        ),
        pytest.param(
            {"a_problems": _root_and_more, "EMPTY_LISTING_ALLOWED": {"a_problems": "stale"}},
            ["fixture: EMPTY_LISTING_ALLOWED names a_problems, which is no policy this check calls"],
            id="an allowance of a policy that needs another argument",
        ),
        pytest.param({"a_problems": _root_lists}, [], id="a refusal of an empty repository"),
        pytest.param({"a_problems": _root_reads}, [], id="a fixed file an empty repository lacks"),
        pytest.param(
            {"a_problems": _root_only, "EMPTY_LISTING_ALLOWED": {"a_problems": "an empty repository is right"}},
            [],
            id="an empty success of an empty repository sanctioned",
        ),
        pytest.param(
            {"a_problems": _root_reads, "EMPTY_LISTING_ALLOWED": {"a_problems": "stale"}},
            ["fixture: EMPTY_LISTING_ALLOWED names a_problems, which refuses an empty repository"],
            id="a stale allowance of a policy that walks the repository",
        ),
        pytest.param(
            {"a_problems": _root_lists, "EMPTY_LISTING_SEEDS": {"a_problems": ("pyproject.toml",)}},
            ["fixture: EMPTY_LISTING_SEEDS names a_problems, which is no policy over a listing of files"],
            id="a seed of a policy that walks the repository",
        ),
        pytest.param(
            {"listing": _passes},
            ["fixture.listing answers an empty listing with no problem"],
            id="a policy by its signature whatever its name",
        ),
        pytest.param(
            {"a_problems": _refuses, "EMPTY_LISTING_SEEDS": {"a_problems": (1,)}},
            ["fixture: EMPTY_LISTING_SEEDS names 1 for a_problems, which is no repository path"],
            id="a seed that is not a path",
        ),
        pytest.param(
            {"a_problems": _refuses, "EMPTY_LISTING_SEEDS": {"a_problems": "pyproject.toml"}},
            ["fixture: EMPTY_LISTING_SEEDS gives a_problems 'pyproject.toml', which is no tuple of paths"],
            id="a seed entry that is no tuple",
        ),
        pytest.param(
            {"a_problems": _passes, "EMPTY_LISTING_ALLOWED": ["a_problems"]},
            [
                "fixture: EMPTY_LISTING_ALLOWED is not a dictionary keyed by function name, so none of it is read",
                "fixture.a_problems answers an empty listing with no problem",
            ],
            id="an allowance that is no dictionary",
        ),
        pytest.param(
            {"a_problems": _refuses, "EMPTY_LISTING_SEEDS": [("pyproject.toml",)]},
            ["fixture: EMPTY_LISTING_SEEDS is not a dictionary keyed by function name, so none of it is read"],
            id="seeds that are no dictionary",
        ),
        pytest.param(
            {"a_problems": _passes, "EMPTY_LISTING_ALLOWED": {"a_problems": " "}},
            ["fixture: EMPTY_LISTING_ALLOWED gives a_problems no reason, so it sanctions nothing"],
            id="an allowance with no reason",
        ),
    ],
)
def test_a_policy_that_passes_an_empty_listing_is_refused(
    members: dict[str, object], expected: list[str], tmp_path: Path
) -> None:
    write_fixture_tree(tmp_path, {"pyproject.toml": "mypy_path", "tools/x.py": ""})
    problems = empty_listing_problems(tmp_path, [_module("fixture", **members)])
    assert len(problems) == len(expected), problems
    assert all(problem.startswith(start) for problem, start in zip(problems, expected, strict=True)), problems


@pytest.mark.parametrize(
    ("policy", "error"),
    [
        pytest.param(_raises, ValueError, id="a raise"),
        pytest.param(_reads_configuration, FileNotFoundError, id="a fixed file it reads, not seeded"),
    ],
)
def test_a_policy_that_raises_on_an_empty_listing_fails_the_check_by_its_name(
    policy: Callable[..., list[str]], error: type[Exception], tmp_path: Path
) -> None:
    write_fixture_tree(tmp_path, {"pyproject.toml": "mypy_path"})
    with pytest.raises(error) as raised:
        empty_listing_problems(tmp_path, [_module("fixture", a_problems=policy)])
    assert raised.value.__notes__ == [
        "fixture.a_problems raised on an empty listing in a throwaway root; name each repository file it reads by a "
        "fixed name in EMPTY_LISTING_SEEDS"
    ]


def _root_raises(root: Path) -> list[str]:
    raise ValueError("no repository")


def test_a_policy_that_raises_anything_but_a_missing_file_on_an_empty_repository_fails_the_check_by_its_name(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValueError, match="no repository") as raised:
        empty_listing_problems(tmp_path, [_module("fixture", a_problems=_root_raises)])
    assert raised.value.__notes__ == ["fixture.a_problems raised on an empty repository in a throwaway root"]


def test_a_policy_another_module_defines_is_not_called_as_this_one_s() -> None:
    borrowed = _module("other", a_problems=_passes)
    fixture = ModuleType("fixture")
    fixture.a_problems = borrowed.a_problems  # type: ignore[attr-defined]  # a module imports another's policy
    assert listing_policies(fixture) == []


def test_the_policies_called_are_the_runner_s_policy_modules() -> None:
    names = {module.__name__ for module in policy_modules(REPOSITORY_ROOT)}
    assert {"python_checks", "workarounds", "skill_grants", "shell_targets"} <= names
    assert "run_validation" not in names
