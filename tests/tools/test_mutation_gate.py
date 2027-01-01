"""The mutation gate: which modules it mutates, how it orders and describes the mutants, which suites a mutant runs
against and what each outcome means, the time cap, the summary, and a whole run over a fixture repository's real
suites with a stub generator and reach, since mutmut and coverage.py are installed only on the gate's runner."""

from __future__ import annotations

import ast
import contextlib
import errno
import functools
import hashlib
import importlib
import importlib.util
import inspect
import io
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, override
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests" / "validation"))

import file_presence
import skill_roots
from bounded_process import Finished, run_bounded
from fixture_template import FixtureTemplate, repository_shape
from fsops_platform import PLATFORM_TOKENS
from git_client import GitClient
from job_selection import recorded_job_seconds, suites_naming
from suite_discovery import (
    RECORDED_TEST_SECONDS,
    pytest_base,
    pytest_command,
    regression_suites,
    shard_label,
    suite_jobs,
)
from test_private_folder import judged_folder_calls, recording_temporary_folders
from workflows import read_workflow

from deployer import platform_support
from tools import mutation_gate
from tools.mutation_gate import (
    ERRORED,
    KILLED,
    LINUX_LEG,
    NOT_REACHED,
    NOT_RUN,
    PASSED,
    REACH_TIMED_OUT,
    SURVIVED,
    TIMED_OUT,
    UNCONFIRMED,
    WINDOWS_LEG,
    Change,
    Gate,
    LegRun,
    ModuleReport,
    Mutant,
    OlderRecordError,
    Outcome,
    Reach,
    ReachRunner,
    ReachTimedOut,
    RecordError,
    RecordFieldError,
    Report,
    Selected,
    SelectedModule,
    SuiteRunner,
    Workers,
    change_of,
    changed_lines,
    changed_modules,
    changed_tables,
    code,
    context_tests,
    counts,
    coverage_settings,
    describe,
    estimated_seconds,
    executed_lines,
    executed_tests,
    generator_problem,
    is_gate_module,
    joined,
    kill_ratio,
    leg_modules,
    leg_record,
    local_record,
    module_mutants,
    modules_to_split,
    named_in,
    needed_legs,
    no_module_line,
    policy_tables,
    queue_order,
    read_leg,
    read_selection,
    run_suite,
    runs_on_windows,
    sanction_table,
    selection_record,
    suite_plan,
    suite_selection,
    summary,
    too_large_line,
    try_mutant,
    try_mutants,
    unfinished_line,
    unjudged,
    verdict,
)


@pytest.mark.parametrize(
    ("path", "mutated"),
    [
        ("deployer/names.py", True),
        ("deployer/__init__.py", True),
        ("tools/worktrees.py", True),
        ("skills/ejryan89-skill-core/scripts/console.py", True),
        ("skills/ejryan89-code-review-core/scripts/hosts/copilot.py", True),
        (".claude/skills/implement-change/scripts/pull_request.py", True),
        ("skills/ejryan89-skill-core/scripts/test_console.py", False),
        ("tools/conftest.py", False),
        ("tests/validation/job_selection.py", True),
        ("tests/validation/test_job_selection.py", False),
        ("tests/validation/conftest.py", False),
        ("tests/validation/fixtures/policy.py", False),
        ("tests/run_validation.py", True),
        ("tests/known_failure_issues.py", True),
        ("tests/test_run_validation.py", False),
        ("tests/conftest.py", False),
        ("tests/deployer/harness.py", False),
        ("tests/malformed_input/corpus.py", False),
        ("tests/fixtures/repo/tools/calc.py", False),
        ("skills/ejryan89-skill-core/SKILL.md", False),
        ("skills/ejryan89-skill-core/helper.py", False),
        ("deploy.py", False),
        ("conftest.py", False),
        ("tools/worktrees-powershell.ps1", False),
    ],
)
def test_the_gate_mutates_modules_under_its_roots_and_never_a_suite(path: str, mutated: bool) -> None:
    assert mutated == is_gate_module(path)


def plumbing(root: Path, *arguments: str, data: bytes = b"") -> str:
    """What a git plumbing command run in `root` prints, given `data` as its stdin, stripped."""
    identity = ["-c", "user.name=Fixture", "-c", "user.email=fixture@example.com"]
    done = subprocess.run(["git", "-C", str(root), *identity, *arguments], input=data, capture_output=True, check=True)
    return done.stdout.decode("utf-8").strip()


def test_the_gate_reads_a_changed_module_whose_path_holds_a_non_ascii_character_or_a_newline() -> None:
    # Built from trees, since Git for Windows refuses a newline in a path in the index; git quotes both names in a
    # listing without -z.
    awkward = ["line\nbreak.py", "modülé.py"]
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        plumbing(root, "init", "--quiet", "--initial-branch=main")
        blob = plumbing(root, "hash-object", "-w", "--stdin", data=b"VALUE = 1\n")
        commits: list[str] = []
        for names in (["calc.py"], ["calc.py", *awkward]):
            tools = plumbing(
                root, "mktree", "-z", data="".join(f"100644 blob {blob}\t{name}\0" for name in names).encode()
            )
            tree = plumbing(root, "mktree", "-z", data=f"040000 tree {tools}\ttools\0".encode())
            parents = [option for commit in commits for option in ("-p", commit)]
            commits.append(plumbing(root, "commit-tree", tree, *parents, "-m", "commit"))
        plumbing(root, "update-ref", "refs/heads/main", commits[0])
        plumbing(root, "update-ref", "refs/heads/feature", commits[1])
        plumbing(root, "symbolic-ref", "HEAD", "refs/heads/feature")
        assert [f"tools/{name}" for name in awkward] == changed_modules(root, "main", GitClient())


def mutant(line: int, module: str = "tools/calc.py") -> Mutant:
    return Mutant(module, line, f"line {line}", f"mutated {line}", Change(0, 0, f"source {line}"))


def line_generator(module: str, source: str, lines: frozenset[int]) -> list[str]:
    """A mutant of each given line that holds a digit, its first digit made 9, as mutmut's line filter would give."""
    made = []
    for number, text in enumerate(source.splitlines(keepends=True), start=1):
        if number in lines and re.search(r"[0-8]", text):
            rest = source.splitlines(keepends=True)
            rest[number - 1] = re.sub(r"[0-8]", "9", text, count=1)
            made.append("".join(rest))
    return made


def every_line_generator(module: str, source: str, lines: frozenset[int]) -> list[str]:
    """A mutant of each given line, a comment added at its end."""
    whole = source.splitlines()
    return [
        "\n".join([*whole[: line - 1], whole[line - 1] + "  # mutated", *whole[line:], ""]) for line in sorted(lines)
    ]


MULTILINE_CALC = (
    "def add(a, b):\n"
    "    return a + b\n"
    "\n"
    "\n"
    "def scaled(a):\n"
    "    return add(\n"
    "        a,\n"
    "        a * 2,\n"
    "    )\n"
    "\n"
    "\n"
    "def unused(a):\n"
    "    return add(\n"
    "        a,\n"
    "        a - 1,\n"
    "    )\n"
)
# What coverage.py 7.16.2's `coverage json` wrote for MULTILINE_CALC after a run that called scaled() alone, its other
# fields left out: each statement by its first line, so the multi-line calls' continuation lines are in no list.
MULTILINE_REPORT = {
    "files": {"tools/calc.py": {"executed_lines": [1, 2, 5, 6, 12], "missing_lines": [13], "excluded_lines": []}}
}


# A module and its suite, as tests/tools/test_calc.py of a fixture repository, whose lines coverage.py records with the
# test functions that ran them: add() runs in a set-up too, Base's test_negate() is inherited, so it runs as both
# Base's and CalcTests' test, and square() runs only in a process a test starts.
CONTEXT_CALC = """import sys


def add(a, b):
    return a + b


def double(a):
    return add(
        a,
        a,
    )


def negate(a):
    return -a


def square(a):
    return a * a


if __name__ == "__main__":
    print(square(int(sys.argv[1])))
"""
# A fake clock's first reading, and the seconds it moves on by its second.
CLOCK_START = 1000.0
CLOCKED_SECONDS = 7.5
CONTEXT_SUITE = """import subprocess
import sys
import unittest
from pathlib import Path

CALC = Path(__file__).resolve().parents[2] / "tools" / "calc.py"
sys.path.insert(0, str(CALC.parent))

import calc


class Base(unittest.TestCase):
    def test_negate(self) -> None:
        self.assertEqual(-2, calc.negate(2))


class CalcTests(Base):
    def setUp(self) -> None:
        self.four = calc.add(2, 2)

    def test_double(self) -> None:
        self.assertEqual(4, calc.double(2))

    def test_square_in_a_process(self) -> None:
        done = subprocess.run([sys.executable, str(CALC), "3"], capture_output=True, text=True, check=True)
        self.assertEqual("9", done.stdout.strip())


def test_add() -> None:
    assert calc.add(1, 2) == 3
"""
CONTEXT_SUITE_PATH = "tests/tools/test_calc.py"
# What coverage.py 7.16.2's `coverage json --show-contexts` wrote for CONTEXT_CALC after pytest ran CONTEXT_SUITE with
# COVERAGE_PROCESS_START naming coverage_settings()'s file, its other fields left out. The empty context is code that
# ran outside every test function: at import and in setUp(). The inherited test_negate() is named by Base, the class
# that defines it, and the process test_square_in_a_process() started by that test's node id and phase.
SQUARE_CALL = "tests/tools/test_calc.py::CalcTests::test_square_in_a_process (call)"
CONTEXT_REPORT = {
    "files": {
        "tools/calc.py": {
            "executed_lines": [1, 4, 5, 8, 9, 15, 16, 19, 20, 23, 24],
            "missing_lines": [],
            "excluded_lines": [],
            "contexts": {
                "1": ["", SQUARE_CALL],
                "4": ["", SQUARE_CALL],
                "5": ["", "test_calc.CalcTests.test_double", "test_calc.test_add"],
                "8": ["", SQUARE_CALL],
                "15": ["", SQUARE_CALL],
                "19": ["", SQUARE_CALL],
                "20": [SQUARE_CALL],
                "23": ["", SQUARE_CALL],
                "24": [SQUARE_CALL],
                "16": ["test_calc.Base.test_negate"],
                "9": ["test_calc.CalcTests.test_double"],
                "10": ["test_calc.CalcTests.test_double"],
                "11": ["test_calc.CalcTests.test_double"],
            },
        }
    }
}
# What `pytest tests/tools/test_calc.py --collect-only -q` listed for CONTEXT_SUITE.
CONTEXT_COLLECTED = [
    "tests/tools/test_calc.py::Base::test_negate",
    "tests/tools/test_calc.py::CalcTests::test_double",
    "tests/tools/test_calc.py::CalcTests::test_negate",
    "tests/tools/test_calc.py::CalcTests::test_square_in_a_process",
    "tests/tools/test_calc.py::test_add",
]
# double()'s statement, lines 9 to 14, only a test function ran, and square()'s, lines 20 to 22, and the call on line
# 24 only the process one test's call started: every other line runs the whole suite.
SQUARE_TEST = SQUARE_CALL.removesuffix(" (call)")
CONTEXT_TESTS = {
    "tools/calc.py": {
        **dict.fromkeys(range(9, 15), frozenset({"tests/tools/test_calc.py::CalcTests::test_double"})),
        **dict.fromkeys([20, 21, 22, 24], frozenset({SQUARE_TEST})),
    }
}


def context_tree(root: Path) -> None:
    """CONTEXT_CALC and CONTEXT_SUITE in a tree, as tools/calc.py and tests/tools/test_calc.py."""
    (root / "tools").mkdir(parents=True, exist_ok=True)
    (root / "tests" / "tools").mkdir(parents=True, exist_ok=True)
    (root / "tools" / "calc.py").write_text(CONTEXT_CALC, encoding="utf-8")
    (root / CONTEXT_SUITE_PATH).write_text(CONTEXT_SUITE, encoding="utf-8")


REMOVED = object()


class FakeNode:
    """A stand-in for a libcst node: its own text, then its children's, in order."""

    def __init__(self, text: str = "", children: Sequence[object] = ()) -> None:
        self.text = text
        self.children = [child for child in children if isinstance(child, FakeNode)]

    def render(self) -> str:
        return self.text + "".join(child.render() for child in self.children)

    def deep_replace(self, old: object, new: object) -> object:
        if self is old:
            return new
        return FakeNode(self.text, [child.deep_replace(old, new) for child in self.children])


class SplicedModule:
    """A stand-in for libcst's Module of a header line, two statements, `a = 1` and `b = 2`, and a footer line, which
    records each node a mutant made of the whole module replaces. With `lone_cr`, it is libcst's Module of
    "a = 1 + 1\nb = 2 + 2\r", whose last statement renders alone with its CR while the whole module, which libcst
    reads as having no trailing newline, renders without it. With `edges`, the header and the footer each hold a second
    line, `#`."""

    def __init__(self, lone_cr: bool = False, edges: bool = False) -> None:
        self.lone_cr = lone_cr
        self.header = [] if lone_cr else [FakeNode("# head\n"), *([FakeNode("#\n")] if edges else [])]
        self.body = (
            [
                FakeNode(children=[FakeNode("a = "), FakeNode("1"), FakeNode(" + 1\n")]),
                FakeNode(children=[FakeNode("b"), FakeNode(" = 2 + 2\r")]),
            ]
            if lone_cr
            else [
                FakeNode(children=[FakeNode("a = "), FakeNode("1"), FakeNode("\n")]),
                FakeNode(children=[FakeNode("b"), FakeNode(" = 2\n")]),
            ]
        )
        self.footer = [] if lone_cr else [FakeNode("# foot\n"), *([FakeNode("#\n")] if edges else [])]
        self.whole: list[object] = []

    def rendered(self, parts: Sequence[object]) -> str:
        text = "".join(part.render() for part in parts if isinstance(part, FakeNode))
        return text.removesuffix("\r") if self.lone_cr else text

    @property
    def source(self) -> str:
        return "".join(part.render() for part in [*self.header, *self.body, *self.footer])

    @property
    def code(self) -> str:
        return self.rendered([*self.header, *self.body, *self.footer])

    def code_for_node(self, node: FakeNode) -> str:
        return node.render()

    def deep_replace(self, old: object, new: object) -> types.SimpleNamespace:
        self.whole.append(old)
        return types.SimpleNamespace(
            code=self.rendered([part.deep_replace(old, new) for part in [*self.header, *self.body, *self.footer]])
        )

    def mutation(self, statement: int, before: str, after: str) -> types.SimpleNamespace:
        node = next(child for child in self.body[statement].children if child.text == before)
        return types.SimpleNamespace(original_node=node, mutated_node=FakeNode(after))


class MutantFixtures(unittest.TestCase):
    def test_a_zero_context_diff_names_each_added_or_changed_line(self) -> None:
        diff = "@@ -3 +3 @@\n-a\n+b\n@@ -10,0 +11,2 @@\n+c\n+d\n@@ -20,2 +23,0 @@\n-e\n-f\n"
        self.assertEqual({3, 11, 12}, changed_lines(diff))

    def test_a_mutant_is_described_by_its_first_changed_line_on_one_line(self) -> None:
        original = "def add(a):\n    return a + 1\n"
        self.assertEqual((2, "return a + 1", "return a - 1"), describe(original, "def add(a):\n    return a - 1\n"))
        with self.assertRaises(ValueError):
            describe(original, original)

    def test_a_mutants_change_is_the_shortest_that_rebuilds_its_text_for_every_pair_of_short_texts(self) -> None:
        texts = ["".join(letters) for size in range(5) for letters in itertools.product("ab", repeat=size)]
        for source, mutated in itertools.product(texts, repeat=2):
            change = change_of(source, mutated)
            # The longest shared start, then the longest shared end of what the shorter text has left after it.
            shorter = min(len(source), len(mutated))
            start = next(size for size in range(shorter, -1, -1) if source[:size] == mutated[:size])
            end = next(
                size
                for size in range(shorter - start, -1, -1)
                if source[len(source) - size :] == mutated[len(mutated) - size :]
            )
            self.assertEqual(
                (mutated, Change(start, len(source) - end, mutated[start : len(mutated) - end])),
                (change.applied(source), change),
                (source, mutated),
            )

    def test_a_mutants_change_over_three_letters_matches_the_shared_start_and_end_found_a_character_at_a_time(
        self,
    ) -> None:
        def shared(first: str, second: str) -> int:
            return sum(
                1 for _ in itertools.takewhile(lambda pair: pair[0] == pair[1], zip(first, second, strict=False))
            )

        texts = ["".join(letters) for size in range(5) for letters in itertools.product("abc", repeat=size)]
        for source, mutated in itertools.product(texts, repeat=2):
            start = shared(source, mutated)
            end = shared(source[start:][::-1], mutated[start:][::-1])
            self.assertEqual(
                Change(start, len(source) - end, mutated[start : len(mutated) - end]),
                change_of(source, mutated),
                (source, mutated),
            )

    def test_a_long_modules_change_is_the_shortest_wherever_it_falls(self) -> None:
        body = "x = 1\n" * 300
        cases = [
            (body, body, Change(1800, 1800, "")),
            (body, "x = 2\n" + body[6:], Change(4, 5, "2")),
            (body, body[:900] + "z" + body[901:], Change(900, 901, "z")),
            (body, body[:-1], Change(1799, 1800, "")),
            (body + "y\n", body, Change(1800, 1802, "")),
            ("a" * 999, "a" * 1000, Change(999, 999, "a")),
            ("a" * 1000, "", Change(0, 1000, "")),
            ("", "b" * 700, Change(0, 0, "b" * 700)),
            # A repeated text grown in its middle shares all of itself as its start, so the change is at the end.
            ("abab" * 250, "abab" * 125 + "ab" + "abab" * 125, Change(1000, 1000, "ab")),
        ]
        for source, mutated, expected in cases:
            self.assertEqual(expected, change_of(source, mutated), (source[:12], mutated[:12]))

    def test_change_of_holds_no_loop_of_its_own_so_no_mutant_of_it_runs_without_end(self) -> None:
        function = ast.parse(inspect.getsource(change_of))
        loops = [node.lineno for node in ast.walk(function) if isinstance(node, ast.While | ast.For | ast.AsyncFor)]
        self.assertEqual([], loops)

    def test_each_kept_mutant_records_the_change_that_rebuilds_the_text_the_generator_made(self) -> None:
        source = "a = 1\nb = 2\nc = 3\n"
        made = ["a = 1\nb = 29\nc = 3\n", "a = 1\nb = 2\nc = 3\nd = 4\n", "a = 1\nc = 3\n"]
        found = module_mutants("tools/calc.py", source, frozenset({2, 3, 4}), lambda module, text, lines: made)
        # In line order: the second line's change and its removal, then the line added after the last.
        self.assertEqual([made[0], made[2], made[1]], [item.change.applied(source) for item in found])
        self.assertEqual(
            [Change(11, 11, "9"), Change(6, 12, ""), Change(18, 18, "d = 4\n")], [item.change for item in found]
        )

    def test_only_mutants_on_changed_lines_are_kept_in_line_order_and_duplicates_and_the_module_are_dropped(
        self,
    ) -> None:
        source = "a = 1\nb = 2\nc = 3\nd = 4\n"
        made = ["a = 1\nb = 2\nc = 3\nd = 5\n", "a = 0\nb = 2\nc = 3\nd = 4\n", source, "a = 1\nb = 9\nc = 3\nd = 4\n"]
        made += [source, "a = 1\nb = 9\nc = 3\nd = 4\n"]
        asked: list[frozenset[int]] = []

        def generate(module: str, text: str, lines: frozenset[int]) -> list[str]:
            asked.append(lines)
            return made

        # A generator that ignores the lines it is given still has its mutants on unchanged lines 1 and 4 dropped.
        found = module_mutants("tools/calc.py", source, frozenset({2, 3}), generate)
        self.assertEqual([frozenset({2, 3})], asked)
        self.assertEqual([(2, "b = 2", "b = 9")], [(item.line, item.before, item.after) for item in found])

    def test_a_crlf_utf_8_modules_changes_index_its_own_text_which_every_step_that_runs_them_checks_and_rebuilds(
        self,
    ) -> None:
        # A line no locale's code page but UTF-8 encodes, so the module is written as UTF-8 on every platform.
        source = "s = '\u00e9\u2192'\r\na = 1\r\nb = 2\r\n"
        made = [source.replace("b = 2", "b = 9"), source + "c = 3\r\n"]
        found = module_mutants("tools/calc.py", source, frozenset({3, 4}), lambda module, text, lines: made)
        # Each offset counts the characters the module's own bytes decode to, the CR of every line before it included.
        self.assertEqual([Change(21, 22, "9"), Change(24, 24, "c = 3\r\n")], [item.change for item in found])
        with tempfile.TemporaryDirectory() as temporary:
            tree = Path(temporary)
            (tree / "tools").mkdir()
            (tree / "tools" / "calc.py").write_bytes(source.encode())
            chosen = SelectedModule(
                "tools/calc.py", 2, tuple(found), (), False, hashlib.sha256(source.encode()).hexdigest()
            )
            # A change that ends at the end of the CRLF text lies within it.
            self.assertIsNone(mutation_gate.module_problem(tree, chosen))
            written: list[bytes] = []

            def run(tree: Path, suite: str, timeout: float, tests: Sequence[str]) -> str:
                written.append((tree / "tools" / "calc.py").read_bytes())
                return PASSED

            reach = {"tests/calc.py": Reach(1.0, {"tools/calc.py": frozenset({3, 4})})}
            for item in found:
                try_mutant(tree, item, reach, 100.0, run, lambda: 0.0)
            self.assertEqual(source.encode(), (tree / "tools" / "calc.py").read_bytes())
        self.assertEqual([text.encode() for text in made], written)

    def test_a_module_with_no_changed_line_makes_no_mutant_and_asks_the_generator_for_none(self) -> None:
        def refuse(module: str, text: str, lines: frozenset[int]) -> list[str]:
            raise AssertionError("no mutant is made of a module with no changed line")

        self.assertEqual([], module_mutants("tools/calc.py", "a = 1\n", frozenset(), refuse))

    def test_mutmut_is_asked_for_the_changed_lines_alone(self) -> None:
        create = mock.Mock(return_value=(None, [], set(), set()))
        fake = types.SimpleNamespace(create_mutations=create)
        with mock.patch.object(importlib, "import_module", return_value=fake) as found:
            self.assertEqual([], mutation_gate.mutmut_mutants("tools/calc.py", "a = 1\n", frozenset({6})))
        found.assert_called_once_with("mutmut.mutation.file_mutation")
        create.assert_called_once_with("tools/calc.py", "a = 1\n", covered_lines={6})

    def test_mutmuts_mutations_are_rendered_by_statement_with_libcsts_node_class(self) -> None:
        module = SplicedModule()
        mutation = module.mutation(1, "b", "c")
        create = mock.Mock(return_value=(module, [mutation], set(), set()))
        imported = {
            "mutmut.mutation.file_mutation": types.SimpleNamespace(create_mutations=create),
            "libcst": types.SimpleNamespace(CSTNode=FakeNode),
        }
        with mock.patch.object(importlib, "import_module", side_effect=imported.__getitem__):
            made = mutation_gate.mutmut_mutants("tools/calc.py", module.source, frozenset({3}))
        self.assertEqual(["# head\na = 1\nc = 2\n# foot\n"], made)
        self.assertEqual([], module.whole)

    def test_each_mutant_renders_only_the_statement_holding_it_between_the_modules_text_around_it(self) -> None:
        module = SplicedModule()
        mutations = [module.mutation(1, "b", "c"), module.mutation(0, "1", "9")]
        self.assertEqual(
            ["# head\na = 1\nc = 2\n# foot\n", "# head\na = 9\nb = 2\n# foot\n"],
            mutation_gate.mutant_texts(module.source, module, mutations, FakeNode),
        )
        # The module is never rebuilt or rendered whole, which a long module's many mutants make quadratic.
        self.assertEqual([], module.whole)

    def test_a_module_whose_header_and_footer_hold_several_lines_still_renders_each_mutant_by_statement(self) -> None:
        module = SplicedModule(edges=True)
        mutations = [module.mutation(1, "b", "c"), module.mutation(0, "1", "9")]
        self.assertEqual(
            ["# head\n#\na = 1\nc = 2\n# foot\n#\n", "# head\n#\na = 9\nb = 2\n# foot\n#\n"],
            mutation_gate.mutant_texts(module.source, module, mutations, FakeNode),
        )
        self.assertEqual([], module.whole)

    def test_a_module_whose_statements_do_not_render_back_to_its_text_makes_every_mutant_whole(self) -> None:
        module = SplicedModule()
        mutations = [module.mutation(1, "b", "c"), module.mutation(0, "1", "9")]
        source = module.source.replace("# foot\n", "# foot")
        self.assertEqual(
            ["# head\na = 1\nc = 2\n# foot\n", "# head\na = 9\nb = 2\n# foot\n"],
            mutation_gate.mutant_texts(source, module, mutations, FakeNode),
        )
        self.assertEqual(2, len(module.whole))

    def test_a_module_whose_whole_render_is_not_its_text_makes_every_mutant_whole_as_mutmut_would(self) -> None:
        # Its statements alone render back to "a = 1 + 1\nb = 2 + 2\r", but the whole module renders without the last
        # CR, which every mutant mutmut makes of it leaves out too.
        module = SplicedModule(lone_cr=True)
        mutations = [module.mutation(1, "b", "c"), module.mutation(0, "1", "9")]
        self.assertEqual("a = 1 + 1\nb = 2 + 2\r", module.source)
        self.assertEqual(
            ["a = 1 + 1\nc = 2 + 2", "a = 9 + 1\nb = 2 + 2"],
            mutation_gate.mutant_texts(module.source, module, mutations, FakeNode),
        )
        self.assertEqual(2, len(module.whole))

    def test_a_mutant_no_statement_holds_or_whose_statement_is_removed_is_made_whole(self) -> None:
        module = SplicedModule()
        outside = types.SimpleNamespace(original_node=module.header[0], mutated_node=FakeNode("# other\n"))
        # libcst gives a sentinel, not a node, for a statement a mutation removes whole.
        removed = types.SimpleNamespace(original_node=module.body[1], mutated_node=REMOVED)
        texts = mutation_gate.mutant_texts(module.source, module, [outside, removed], FakeNode)
        self.assertEqual(["# other\na = 1\nb = 2\n# foot\n", "# head\na = 1\n# foot\n"], texts)
        self.assertEqual([outside.original_node, removed.original_node], module.whole)

    def test_a_generator_that_no_longer_makes_the_canary_mutant_or_ignores_the_lines_is_refused(self) -> None:
        self.assertIsNone(generator_problem(lambda module, text, lines: [text.replace("+", "-")] if 2 in lines else []))
        problem = generator_problem(lambda module, text, lines: [text.replace("1", "2")])
        self.assertIn("no longer turns", problem or "")
        problem = generator_problem(lambda module, text, lines: [text.replace("+", "-")])
        self.assertIn("no longer keeps to the changed lines", problem or "")

    def test_a_code_span_survives_backticks_in_the_source(self) -> None:
        self.assertEqual("`a + 1`", code("a + 1"))
        self.assertEqual("``print(`x`)``", code("print(`x`)"))
        self.assertEqual("`` `x` ``", code("`x`"))
        self.assertEqual("`` `x ``", code("`x"))
        self.assertEqual("`` x` ``", code("x`"))


class ReachFixtures(unittest.TestCase):
    def test_coverage_measures_the_suites_subprocesses_and_only_the_changed_modules(self) -> None:
        settings = coverage_settings(Path("data folder"), [Path("tree/tools/calc.py"), Path("tree/deployer/a.py")])
        # `patch = subprocess` would hand each child the parent's configuration, its context already expanded.
        self.assertNotIn("patch", settings)
        self.assertIn("\ncontext = ${PYTEST_CURRENT_TEST-}\n", settings)
        self.assertIn("\ndynamic_context = test_function\n", settings)
        self.assertIn("parallel = true", settings)
        self.assertIn(f"    {Path('tree/tools/calc.py')}\n    {Path('tree/deployer/a.py')}\n", settings)
        self.assertIn("disable_warnings = no-data-collected,", settings)

    @unittest.skipUnless(sys.platform == "win32", "only Windows spells a path with an extended-length prefix")
    def test_a_coverage_path_with_the_extended_length_prefix_is_read_as_its_module(self) -> None:
        # coverage.py may name a file deep in the worktree in the prefixed form Path.resolve gives a long path.
        with tempfile.TemporaryDirectory() as temporary:
            tree = Path(temporary).resolve() / "tree"
            (tree / "tools").mkdir(parents=True)
            (tree / "tools" / "calc.py").write_text("a\n" * 3, encoding="utf-8")
            prefixed = "\\\\?\\" + str(tree / "tools" / "calc.py")
            report = {"files": {prefixed: {"executed_lines": [2], "missing_lines": [1, 3]}}}
            lines = executed_lines(report, tree, ["tools/calc.py"])
        self.assertEqual({"tools/calc.py": {2}}, {module: set(found) for module, found in lines.items()})

    def test_executed_lines_are_read_by_module_whatever_path_names_the_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            tree = Path(temporary) / "tree with spaces"
            (tree / "tools").mkdir(parents=True)
            (tree / "deployer").mkdir()
            (tree / "tools" / "calc.py").write_text("a\n" * 6, encoding="utf-8")
            (tree / "deployer" / "a.py").write_text("a\n" * 3, encoding="utf-8")
            (tree / "tools" / "unchanged.py").write_text("a\n", encoding="utf-8")
            report = {
                "files": {
                    str(tree / "tools" / "calc.py"): {"executed_lines": [1, 2, 5], "missing_lines": [3, 6]},
                    "deployer/a.py": {"executed_lines": [3], "missing_lines": [1]},
                    "tools/unchanged.py": {"executed_lines": [1]},
                    "tools/unrun.py": ["not", "an", "entry"],
                    str(Path(temporary) / "elsewhere.py"): {"executed_lines": [9]},
                    # A sibling folder whose name starts with the tree's is outside it.
                    str(Path(temporary) / "tree with spaces2" / "tools" / "calc.py"): {"executed_lines": [4]},
                }
            }
            lines = executed_lines(report, tree, ["tools/calc.py", "deployer/a.py", "tools/unrun.py"])
        self.assertEqual(
            {"tools/calc.py": {1, 2, 5}, "deployer/a.py": {3}, "tools/unrun.py": set()},
            {module: set(found) for module, found in lines.items()},
        )

    def test_a_continuation_line_is_reached_when_coverage_recorded_its_statement_by_its_first_line(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            tree = Path(temporary)
            (tree / "tools").mkdir()
            (tree / "tools" / "calc.py").write_text(MULTILINE_CALC, encoding="utf-8")
            lines = executed_lines(MULTILINE_REPORT, tree, ["tools/calc.py"])["tools/calc.py"]
        # scaled()'s call opens on line 6 and runs to line 9; unused()'s opens on line 13 and never ran.
        self.assertEqual({1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12}, set(lines))

    def test_an_excluded_statement_ends_the_one_before_it_and_the_last_statement_runs_to_the_modules_end(self) -> None:
        entry = {"executed_lines": [1, 4], "missing_lines": [], "excluded_lines": [2]}
        self.assertEqual({1, 4, 5, 6}, set(mutation_gate.statement_lines(entry, 6)))
        self.assertEqual(frozenset(), mutation_gate.statement_lines({"executed_lines": []}, 6))


class MeasurementCanaryFixtures(unittest.TestCase):
    """The canary suite every reach pass measures first, with a reach runner standing in for coverage.py."""

    CANARY_TEST = frozenset({"test_canary.py::test_canary"})

    def canary(self, tests: dict[int, frozenset[str]] | str | None) -> str | None:
        """The canary's verdict on a reach runner that runs the canary suite with the real pytest, unmeasured, and
        reports `tests` as the lines' tests, `tests` itself as why it has no reach, or, for None, a reach holding no
        entry for the canary module."""
        asked: list[tuple[str, list[str], float]] = []

        def reach(tree: Path, suite: str, modules: Sequence[str], timeout: float) -> Reach | str:
            asked.append((suite, list(modules), timeout))
            with pytest_base() as basetemp:
                done = subprocess.run(
                    pytest_command(suite, "-q", "-p", "no:cacheprovider", basetemp=basetemp),
                    cwd=tree,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    check=False,
                )
            self.assertEqual(0, done.returncode, done.stdout + done.stderr)
            if isinstance(tests, str):
                return tests
            if tests is None:
                return Reach(1.0, {}, {})
            return Reach(1.0, {"canary.py": frozenset(tests)}, {"canary.py": tests})

        problem = mutation_gate.measurement_problem(reach)
        self.assertEqual([("test_canary.py", ["canary.py"], mutation_gate.MINIMUM_SUITE_SECONDS)], asked)
        return problem

    def test_a_reach_that_names_the_suites_and_its_childs_lines_with_the_test_passes(self) -> None:
        self.assertIsNone(self.canary({5: self.CANARY_TEST, 9: self.CANARY_TEST}))

    def test_a_reach_that_measured_nothing_or_no_process_or_the_wrong_test_fails(self) -> None:
        other = frozenset({"test_canary.py::test_other"})
        own = "the reach run no longer names the line the suite's own process ran with the canary suite's test"
        child = "the reach run no longer names the line a process its test started ran with the canary suite's test"
        cases: list[tuple[dict[int, frozenset[str]] | str | None, str]] = [
            # No .pth file starts measuring, so `coverage combine` has no data.
            (
                "failed in `coverage combine` with exit code 1: `No data to combine`",
                "the reach run's canary suite failed in `coverage combine` with exit code 1: `No data to combine`, so "
                "no suite's reach can be measured",
            ),
            (None, own),
            ({}, own),
            # `patch = subprocess`, or a child started with its context already expanded, names no test.
            ({5: self.CANARY_TEST}, child),
            ({9: self.CANARY_TEST}, own),
            ({5: self.CANARY_TEST, 9: other}, child),
        ]
        for tests, expected in cases:
            with self.subTest(tests=tests):
                self.assertEqual(expected, self.canary(tests))

    def test_the_canary_texts_are_ascii_so_their_bytes_hold_in_every_locale(self) -> None:
        self.assertTrue(mutation_gate.MEASUREMENT_SOURCE.isascii())
        self.assertTrue(mutation_gate.MEASUREMENT_TESTS.isascii())


class ContextFixtures(unittest.TestCase):
    """The tests a mutant's line runs, read from coverage.py's recorded contexts and pytest's listing of the suite."""

    def test_only_a_statement_its_own_test_functions_alone_ran_names_tests_and_every_other_runs_the_whole_suite(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            tree = Path(temporary) / "tree with spaces"
            context_tree(tree)
            tests = executed_tests(CONTEXT_REPORT, tree, ["tools/calc.py"], CONTEXT_SUITE_PATH, CONTEXT_COLLECTED)
            lines = executed_lines(CONTEXT_REPORT, tree, ["tools/calc.py"])["tools/calc.py"]
        self.assertEqual(CONTEXT_TESTS, tests)
        # add() also ran in setUp(), negate() in an inherited test, and the module's import lines in the suite's own
        # process too: each line is reached, and runs the whole suite.
        for line in (1, 5, 16, 19):
            with self.subTest(line=line):
                self.assertIn(line, lines)
                self.assertNotIn(line, tests["tools/calc.py"])

    def test_a_process_a_tests_call_started_names_that_test_and_any_other_phase_runs_the_whole_suite(self) -> None:
        suite = "tests/tools/test_calc.py"
        collected = [f"{suite}::CalcTests::test_double", f"{suite}::test_add[a b]", f"{suite}::test_add[c]"]
        self.assertEqual(frozenset({collected[1]}), context_tests([f"{suite}::test_add[a b] (call)"], suite, collected))
        # A process started by a test's call and the test's own function name it together.
        self.assertEqual(
            frozenset(collected),
            context_tests(
                [f"{suite}::CalcTests::test_double (call)", "test_calc.CalcTests.test_double", "test_calc.test_add"],
                suite,
                collected,
            ),
        )
        for contexts in (
            # A set-up or a tear-down may be a fixture's that other tests share.
            [f"{suite}::CalcTests::test_double (setup)"],
            [f"{suite}::CalcTests::test_double (teardown)"],
            [f"{suite}::CalcTests::test_double (call)", ""],
            # A node id of no collected test, or a call phase with what a nested pytest's test function added.
            [f"{suite}::test_gone (call)"],
            ["tests/tools/test_other.py::test_add[c] (call)"],
            [f"{suite}::test_add[c] (call)|test_inner.test_x"],
            [f"{suite}::test_add[c]"],
        ):
            with self.subTest(contexts=contexts):
                self.assertIsNone(context_tests(contexts, suite, collected))

    def test_a_context_names_a_test_by_its_modules_import_name_and_every_parametrized_case_runs(self) -> None:
        suite = "tests/tools/test_calc.py"
        collected = [f"{suite}::test_add[1]", f"{suite}::test_add[2]", f"{suite}::CalcTests::test_double"]
        self.assertEqual(
            frozenset(collected[:2]), context_tests(["test_calc.test_add"], suite, collected), "the pytest module name"
        )
        self.assertEqual(
            frozenset(collected),
            context_tests(["tests.tools.test_calc.test_add", "test_calc.CalcTests.test_double"], suite, collected),
        )

    def test_a_class_named_as_its_module_and_a_parameter_holding_brackets_still_name_their_tests(self) -> None:
        suite = "tests/tools/test_calc.py"
        nested = f"{suite}::test_calc::test_x"
        bracketed = [f"{suite}::test_add[a[1]]", f"{suite}::test_add[b]"]
        self.assertEqual(frozenset({nested}), context_tests(["test_calc.test_calc.test_x"], suite, [nested]))
        self.assertEqual(frozenset(bracketed), context_tests(["test_calc.test_add"], suite, bracketed))

    def test_a_report_without_contexts_or_with_none_for_a_statement_names_no_test(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            tree = Path(temporary)
            context_tree(tree)
            entry = CONTEXT_REPORT["files"]["tools/calc.py"]
            plain = {key: value for key, value in entry.items() if key != "contexts"}
            for report in (
                {"files": {"tools/calc.py": plain}},
                {"files": {"tools/calc.py": {**plain, "contexts": {}}}},
            ):
                with self.subTest(report=report):
                    tests = executed_tests(report, tree, ["tools/calc.py"], CONTEXT_SUITE_PATH, CONTEXT_COLLECTED)
                    self.assertEqual({"tools/calc.py": {}}, tests)

    def test_a_context_that_names_no_collected_test_of_the_suite_alone_runs_the_whole_suite(self) -> None:
        suite = "tests/tools/test_calc.py"
        collected = [f"{suite}::CalcTests::test_double", f"{suite}::test_add"]
        for contexts in (
            [],
            [""],
            ["test_calc.test_add", ""],
            ["test_other.CalcTests.test_double"],
            ["not_test_calc.test_add"],
            ["test_calc.Helper.test_double"],
            ["test_calc.test_gone"],
        ):
            with self.subTest(contexts=contexts):
                self.assertIsNone(context_tests(contexts, suite, collected))

    def test_a_suite_pytest_cannot_list_names_no_test_and_its_listing_keeps_only_its_node_ids(self) -> None:
        self.assertIsNone(context_tests(["test_calc.test_add"], "tests/tools/test_calc.py", []))
        listing = "tests/a.py::T::test_x\ntests/a.py::test_y[1]\n\n2 tests collected in 0.01s\n"
        self.assertEqual(
            ["tests/a.py::T::test_x", "tests/a.py::test_y[1]"], mutation_gate.collected_tests(listing, "tests/a.py")
        )


class ProcessArgumentFixtures(unittest.TestCase):
    """What each process the gate starts for a suite reaches the bounded runner with."""

    @override
    def setUp(self) -> None:
        self.calls: list[tuple[list[str], float, dict[str, object], list[str]]] = []
        # The base folder each command named for pytest's temporary folders, and whether it was fresh when it ran.
        self.bases: list[tuple[Path, bool]] = []
        # Each tree names what it was asked for, so a test reads what each command's tree holds.
        patcher = mock.patch(
            "deployer.platform_support.process_tree", side_effect=lambda **asked: ("tree", sorted(asked.items()))
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def note_base(self, command: Sequence[str]) -> None:
        """Record the base folder a pytest command names, and whether it was fresh as the command ran: a folder not yet
        made, in an empty folder of its own under the temporary directory."""
        if "--basetemp" not in command:
            self.bases.append((Path(), False))
            return
        base = Path(command[list(command).index("--basetemp") + 1])
        own = base.parent
        fresh = own.is_dir() and not any(own.iterdir()) and own.parent.samefile(tempfile.gettempdir())
        self.bases.append((base, fresh))

    def started(self, call: int, *options: str) -> list[str]:
        """What the pytest command the gate's call `call` started gives after its suite: the base folder it named,
        which was fresh when the command ran and is gone once the call returned, then `options`."""
        base, fresh = self.bases[call]
        self.assertTrue(fresh, base)
        self.assertFalse(base.parent.exists(), base)
        return ["--basetemp", str(base), *options]

    def bounded(self, listing: bytes = b"", returncode: int = 0) -> Any:
        def run(command: Sequence[str], timeout: float, **options: object) -> types.SimpleNamespace:
            listed = [part for part in command if part.startswith("@")]
            read = Path(listed[0][1:]).read_text(encoding="utf-8").splitlines() if listed else []
            self.calls.append((list(command), timeout, options, read))
            self.note_base(command)
            output = options.get("stdout")
            if output is not None:
                output.write(listing)  # type: ignore[attr-defined]  # the gate passes a binary file
            return types.SimpleNamespace(returncode=returncode, stdout=b"", stderr=b"")

        return mock.patch.object(mutation_gate, "run_bounded", side_effect=run)

    def assert_suite_options(self, options: dict[str, object], bounded: bool = True) -> None:
        self.assertEqual(mutation_gate.suite_environment(), options["env"])
        self.assert_own_group(options, bounded)
        self.assertEqual(Path("tree"), options["cwd"])

    def assert_own_group(self, options: dict[str, object], bounded: bool) -> None:
        """The command starts in a process group of its own, which a Ctrl-C at the gate does not reach, and, when
        `bounded`, each of its processes may commit at most MEMORY_BOUND bytes where a tree bounds them, on Windows."""
        memory = [("memory_limit", mutation_gate.MEMORY_BOUND)] if bounded else []
        self.assertEqual(("tree", [*memory, ("own_group", True)]), options["tree"])

    def test_a_suite_run_stops_at_its_first_failure_within_its_time_and_names_every_selected_test(self) -> None:
        tests = ["tests/x.py::A::test_a", "tests/x.py::test_b[1]"]
        with self.bounded():
            self.assertEqual(PASSED, run_suite(Path("tree"), "tests/x.py", 42.0))
            self.assertEqual(PASSED, run_suite(Path("tree"), "tests/x.py", 42.0, tests))
        (whole, timeout, options, read), (selected, _, selected_options, listed) = self.calls
        self.assertEqual(
            bounded([sys.executable, "-B", "-m", "pytest", "tests/x.py", *self.started(0, "-x", "-q")]), whole
        )
        self.assertEqual((42.0, []), (timeout, read))
        self.assert_suite_options(options)
        # Both streams reach one file, whose start and end are read back.
        self.assertIsNotNone(options["stdout"])
        self.assertIs(options["stdout"], options["stderr"])
        [target] = [part for part in selected if part.startswith("@")]
        self.assertEqual(
            bounded([sys.executable, "-B", "-m", "pytest", target, *self.started(1, "-x", "-q")]), selected
        )
        self.assertNotEqual(self.bases[0][0], self.bases[1][0])
        self.assertEqual(tests, listed)
        self.assert_suite_options(selected_options)

    def test_a_suites_listing_is_read_whole_from_its_file_and_a_byte_it_cannot_decode_is_replaced(self) -> None:
        listing = b"tests/x.py::test_a\n\xff\ntests/x.py::test_b\n\n2 tests collected\n"
        with tempfile.TemporaryDirectory() as temporary, self.bounded(listing):
            found = mutation_gate.suite_tests(Path("tree"), "tests/x.py", Path(temporary) / "listing.txt")
        self.assertEqual(["tests/x.py::test_a", "tests/x.py::test_b"], found)
        ((command, timeout, options, _),) = self.calls
        self.assertEqual(
            [sys.executable, "-B", "-m", "pytest", "tests/x.py", *self.started(0, "--collect-only", "-q")], command
        )
        self.assertEqual(mutation_gate.MINIMUM_SUITE_SECONDS, timeout)
        # Listing a suite's tests runs none of them, so its memory is not bounded.
        self.assert_suite_options(options, bounded=False)
        self.assertIn("stdout", options)
        self.assertEqual(mutation_gate.OUTPUT_LIMIT, options["output_limit"])

    def test_a_suite_pytest_fails_to_list_names_no_test(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, self.bounded(b"tests/x.py::test_a\n", returncode=4):
            self.assertEqual([], mutation_gate.suite_tests(Path("tree"), "tests/x.py", Path(temporary) / "listing"))

    def test_a_reach_runs_pytest_measured_from_its_file_and_its_coverage_steps_unmeasured(self) -> None:
        # pytest runs this test with PYTEST_CURRENT_TEST set, which the suite's own process must not inherit.
        self.assertIn("PYTEST_CURRENT_TEST", os.environ)
        settings: list[str] = []
        environments: list[dict[str, str]] = []

        def run(command: Sequence[str], timeout: float, **options: Any) -> types.SimpleNamespace:
            self.calls.append((list(command), timeout, options, []))
            if "pytest" in command:
                self.note_base(command)
            environments.append(options["env"])
            start = options["env"].get("COVERAGE_PROCESS_START")
            if start:
                settings.append(Path(start).read_text(encoding="utf-8"))
            return types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

        with mock.patch.object(mutation_gate, "run_bounded", side_effect=run):
            result = mutation_gate.coverage_reach(Path("tree"), "tests/x.py", ["tools/calc.py"], 42.0)
        self.assertEqual("failed in `coverage json`, which wrote no report", result)
        (suite, timeout, options, _), *steps = self.calls
        self.assertEqual(
            (bounded([sys.executable, "-B", "-m", "pytest", "tests/x.py", *self.started(0, "-q")]), 42.0),
            (suite, timeout),
        )
        environment = environments[0]
        self.assertNotIn("PYTEST_CURRENT_TEST", environment)
        self.assertEqual("1", environment["PYTHONDONTWRITEBYTECODE"])
        self.assertEqual("coveragerc", Path(environment["COVERAGE_PROCESS_START"]).name)
        self.assertEqual(
            [coverage_settings(Path(environment["COVERAGE_PROCESS_START"]).parent, [Path("tree/tools/calc.py")])],
            settings,
        )
        self.assert_own_group(options, bounded=True)
        self.assertEqual(["combine", "json"], [command[4] for command, _, _, _ in steps])
        for _, _, step_options, _ in steps:
            self.assertEqual(mutation_gate.suite_environment(), step_options["env"])
            self.assert_own_group(step_options, bounded=False)


# pytest's exit codes as pytest.ExitCode names them in pytest 9.2.0, its newest release when they were pinned, which
# "Exit codes" in pytest's reference documents. Pinned, so a runner whose pytest is older still holds the gate to each.
PINNED_PYTEST_EXITS = {
    "OK": 0,
    "TESTS_FAILED": 1,
    "INTERRUPTED": 2,
    "INTERNAL_ERROR": 3,
    "USAGE_ERROR": 4,
    "NO_TESTS_COLLECTED": 5,
    "MAX_WARNINGS_ERROR": 6,
}
PINNED_FROM_PYTEST = (9, 2, 0)
# coverage.py's exit codes as coverage/cmdline.py binds them in coverage.py 7.18.0, the release
# requirements/requirements-mutation.in pins: `OK, ERR, FAIL_UNDER = 0, 1, 2`. Only the Mutation workflow installs
# coverage.py, so where it is not installed these alone hold the gate, and the release they were read from must be at
# least as new, in its major and minor version, as the one requirements-mutation.in pins; "Mutation tools" in
# docs/dependency-updates.md says what a minor release's update does here.
PINNED_COVERAGE_EXITS = {"OK": 0, "ERR": 1, "FAIL_UNDER": 2}
PINNED_FROM_COVERAGE = (7, 18, 0)
MUTATION_REQUIREMENTS = Path(__file__).resolve().parents[2] / "requirements" / "requirements-mutation.in"
# Exits neither program documents, which a process's end gives instead: a signal's on POSIX, as a kill or a Ctrl-C
# sends it, which subprocess reads as its negative number; a Windows status, such as an access violation's or a
# Ctrl-C's; and a number neither names.
UNDOCUMENTED_EXITS = (-15, -2, 0xC0000005, 0xC000013A, 9)
# The status each of UNDOCUMENTED_EXITS names, written out rather than read from process_exit: a signal's name, or a
# Windows status in hexadecimal. The exit left out is one a program can give itself, which names none.
TERMINATED_EXITS = {-15: "SIGTERM", -2: "SIGINT", 0xC0000005: "0xC0000005", 0xC000013A: "0xC000013A"}


def exit_read(code: int) -> str:
    """An exit as the gate's log and reasons give it: its number, and the status that ended the process beside it."""
    return f"{code} (status {TERMINATED_EXITS[code]})" if code in TERMINATED_EXITS else f"{code}"


def runner_pytest_exits() -> dict[str, int]:
    """The exit codes the installed pytest names."""
    return {member.name: int(member) for member in pytest.ExitCode}


def runner_coverage_exits() -> dict[str, int] | None:
    """The exit codes the installed coverage.py's command line binds, read from its one assignment of OK, or None where
    coverage.py is not installed."""
    if importlib.util.find_spec("coverage") is None:
        return None
    cmdline = importlib.import_module("coverage.cmdline")
    for statement in ast.parse(inspect.getsource(cmdline)).body:
        if not isinstance(statement, ast.Assign) or len(statement.targets) != 1:
            continue
        [target] = statement.targets
        if not isinstance(target, ast.Tuple) or not isinstance(statement.value, ast.Tuple):
            continue
        names = [name.id for name in target.elts if isinstance(name, ast.Name)]
        if "OK" in names:
            values = [ast.literal_eval(value) for value in statement.value.elts]
            return dict(zip(names, values, strict=True))
    raise AssertionError("coverage/cmdline.py no longer binds OK, ERR, and its other exits in one assignment")


def documented_exits() -> dict[str, set[int]]:
    """Each program's documented exit codes: the pinned ones and those the installed release names."""
    return {
        "pytest": {*PINNED_PYTEST_EXITS.values(), *runner_pytest_exits().values()},
        "coverage": {*PINNED_COVERAGE_EXITS.values(), *(runner_coverage_exits() or {}).values()},
    }


def test_the_pinned_pytest_exits_hold_every_one_the_runners_pytest_names() -> None:
    runner = runner_pytest_exits()
    assert runner.items() <= PINNED_PYTEST_EXITS.items(), (
        "pin each exit the runner's pytest names, as its reference documents it, and decide it in "
        "tools/mutation_gate.py"
    )
    if tuple(int(part) for part in pytest.version_tuple[:3]) >= PINNED_FROM_PYTEST:
        assert runner == PINNED_PYTEST_EXITS


def test_the_pinned_coverage_exits_hold_every_one_the_installed_or_locked_release_names() -> None:
    runner = runner_coverage_exits()
    if runner is not None:
        assert runner.items() <= PINNED_COVERAGE_EXITS.items()
    locked = re.search(r"^coverage==(\d+)\.(\d+)\.", MUTATION_REQUIREMENTS.read_text(encoding="utf-8"), re.MULTILINE)
    assert locked is not None
    assert (int(locked[1]), int(locked[2])) <= PINNED_FROM_COVERAGE[:2], (
        "read the `OK, ERR, FAIL_UNDER` line of coverage/cmdline.py at the release requirements-mutation.in pins, pin "
        "each exit it binds, decide each new one in tools/mutation_gate.py, and raise PINNED_FROM_COVERAGE"
    )


def read_exits() -> dict[str, set[int]]:
    """Each program's exits the gate reads: pytest's where a mutant runs, and coverage.py's in a reach."""
    pytest_read = {0, mutation_gate.TESTS_FAILED_EXIT, mutation_gate.INTERNAL_ERROR_EXIT}
    return {
        "pytest": pytest_read | mutation_gate.COLLECTION_EXITS | mutation_gate.UNJUDGED_EXITS.keys(),
        "coverage": {0, mutation_gate.COVERAGE_ERROR_EXIT},
    }


def test_every_documented_exit_is_read_or_named_not_read_and_never_both() -> None:
    documented, read = documented_exits(), read_exits()
    for program, codes in documented.items():
        for exit_code in codes:
            named = f"{program} {exit_code}" in mutation_gate.NOT_READ
            assert (exit_code in read[program]) != named, (
                f"{program}'s exit {exit_code}: read it in tools/mutation_gate.py or name it in NOT_READ with why"
            )
    for entry in mutation_gate.NOT_READ:
        program, _, number = entry.partition(" ")
        assert program in documented, f"{entry} names no program the gate reads"
        assert int(number) in documented[program], f"{entry} is no exit {program} documents"


def test_each_exit_named_unjudged_says_what_it_means() -> None:
    assert all(why.strip() for why in mutation_gate.UNJUDGED_EXITS.values())


# What each of pytest's exits reads as with neither, with a collection error in its output, with the traceback of
# a SystemExit raised while pytest imported a test module, and with the line pytest opens with when importing a
# conftest.py raised.
EXIT_STATUSES = {
    0: (PASSED, PASSED, PASSED, PASSED),
    1: (KILLED, KILLED, KILLED, KILLED),
    2: (ERRORED, KILLED, ERRORED, KILLED),
    3: (ERRORED, ERRORED, KILLED, ERRORED),
    4: (ERRORED, KILLED, ERRORED, KILLED),
    5: (ERRORED, ERRORED, ERRORED, ERRORED),
    6: (ERRORED, ERRORED, ERRORED, ERRORED),
}
# The end of pytest's internal error when a test module's import raised a SystemExit, as `sibling_scripts` raises
# MissingSibling, which pytest lets end its run.
COLLECTION_EXIT = (
    b'INTERNALERROR>   File "/venv/_pytest/python.py", line 528, in importtestmodule\n'
    b"INTERNALERROR>     mod = import_path(\n"
    b'INTERNALERROR>   File "/tree/tests/test_x.py", line 4, in <module>\n'
    b"INTERNALERROR> skill_roots.MissingSibling: skill x has no scripts under /tree/skills\n"
)
# What pytest prints first, exiting with its usage error, when importing a conftest.py raised, as a mutant that breaks
# a module the root conftest.py imports makes it.
CONFTEST_ERROR = (
    b"ImportError while loading conftest '/tree/conftest.py'.\n"
    b"conftest.py:63: in <module>\n"
    b"    from bounded_process import REPOSITORY_VARIABLES\n"
    b"E   SyntaxError: invalid syntax\n"
)


# The heading pytest's report gives a test module it failed to collect, as its section separator writes it.
COLLECTION_HEADING = b"_____ ERROR collecting tests/x.py _____\n"


@pytest.mark.parametrize(
    ("output", "status"),
    [
        pytest.param(b"x" * (3 * mutation_gate.OUTPUT_LIMIT) + b"\n" + COLLECTION_HEADING, KILLED, id="past the start"),
        pytest.param(COLLECTION_HEADING.replace(b"\n", b"\r\n"), KILLED, id="in CRLF"),
        pytest.param(b"E   " + COLLECTION_HEADING, ERRORED, id="inside a line"),
        pytest.param(
            b"x" * (mutation_gate.OUTPUT_LIMIT - 1) + COLLECTION_HEADING, ERRORED, id="in a long line's later piece"
        ),
        pytest.param(COLLECTION_HEADING.replace(b"_____\n", b"_____"), ERRORED, id="with no end to its line"),
        pytest.param(b"ERROR collecting tests/x.py\n", ERRORED, id="without its separator"),
    ],
)
def test_only_a_line_heading_a_failed_collection_kills_on_a_usage_error(
    output: bytes, status: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with (
        mock.patch.object(mutation_gate, "run_bounded", side_effect=finishing(4, output)),
        mock.patch("deployer.platform_support.process_tree"),
    ):
        assert run_suite(Path("tree"), "tests/x.py", 42.0) == status
    capsys.readouterr()


@pytest.mark.parametrize(
    ("output", "limit", "found"),
    [
        pytest.param(b"x" * 99 + b"\n", 100, False, id="output that ends at the bound"),
        pytest.param(b"x" * 99 + b"\nx", 100, None, id="one byte past it"),
        # A line is read in pieces of at most OUTPUT_LIMIT bytes, so one line past the bound is cut too.
        pytest.param(
            b"x" * (3 * mutation_gate.OUTPUT_LIMIT) + b"\n", mutation_gate.OUTPUT_LIMIT, None, id="one line past it"
        ),
    ],
)
def test_the_headings_search_says_it_was_cut_only_when_output_lies_past_its_bound(
    output: bytes, limit: int, found: bool | None
) -> None:
    with mock.patch.object(mutation_gate, "COLLECTION_SCAN_LIMIT", limit):
        assert mutation_gate.collection_heading(io.BytesIO(output)) is found


def test_every_documented_pytest_exit_has_a_reading() -> None:
    """An exit pytest adds later fails here until its reading is decided."""
    assert set(EXIT_STATUSES) == documented_exits()["pytest"]


def bounded(command: list[str]) -> list[str]:
    """A suite's command as the gate starts it, bounded to MEMORY_BOUND where this platform bounds it."""
    return platform_support.memory_bounded(command, mutation_gate.MEMORY_BOUND)


def finishing(returncode: int, output: bytes) -> Callable[..., types.SimpleNamespace]:
    """A bounded runner that writes `output` to the file the gate hands it for both streams, then exits so."""

    def run(command: Sequence[str], timeout: float, **options: Any) -> types.SimpleNamespace:
        options["stdout"].write(output)
        return types.SimpleNamespace(returncode=returncode, stdout=b"", stderr=b"")

    return run


@pytest.mark.parametrize(
    ("code", "statuses"),
    [*EXIT_STATUSES.items(), *((code, (ERRORED,) * 4) for code in UNDOCUMENTED_EXITS)],
)
def test_only_a_test_failure_or_a_failed_collection_kills_a_mutant(
    code: int, statuses: tuple[str, str, str, str]
) -> None:
    collection = b"==== ERRORS ====\n____ ERROR collecting tests/x.py ____\nImportError\n"
    found = []
    for output in (b"!!! KeyboardInterrupt !!!\n", collection, COLLECTION_EXIT, CONFTEST_ERROR):
        with (
            mock.patch.object(mutation_gate, "run_bounded", side_effect=finishing(int(code), output)),
            mock.patch("deployer.platform_support.process_tree"),
        ):
            found.append(run_suite(Path("tree"), "tests/x.py", 42.0))
    assert tuple(found) == statuses


def test_an_errored_run_logs_pytests_exit_and_the_start_of_its_output(capsys: pytest.CaptureFixture[str]) -> None:
    stderr = b"ERROR: not found: tests/x.py::test_gone\n(no match in any of [<Module x.py>])\n"
    with (
        mock.patch.object(
            mutation_gate, "run_bounded", side_effect=finishing(4, stderr + b"no tests ran\n" + b"x" * 400)
        ),
        mock.patch("deployer.platform_support.process_tree"),
    ):
        assert run_suite(Path("tree"), "tests/x.py", 42.0) == ERRORED
    line = capsys.readouterr().out
    assert line.startswith(
        "errored     tests/x.py: pytest exited 4: ERROR: not found: tests/x.py::test_gone "
        "(no match in any of [<Module x.py>]) no tests ran xxx"
    ), line
    assert len(line) == len("errored     tests/x.py: pytest exited 4: ") + mutation_gate.STEP_OUTPUT_CHARACTERS + 1
    # A pass and a kill log nothing.
    for exit_code in (0, 1):
        with (
            mock.patch.object(mutation_gate, "run_bounded", side_effect=finishing(exit_code, stderr)),
            mock.patch("deployer.platform_support.process_tree"),
        ):
            run_suite(Path("tree"), "tests/x.py", 42.0)
    assert capsys.readouterr().out == ""


def test_an_unjudged_exit_logs_what_it_means_beside_it(capsys: pytest.CaptureFixture[str]) -> None:
    with (
        mock.patch.object(mutation_gate, "run_bounded", side_effect=finishing(5, b"no tests ran in 0.01s\n")),
        mock.patch("deployer.platform_support.process_tree"),
    ):
        assert run_suite(Path("tree"), "tests/x.py", 42.0) == ERRORED
    assert capsys.readouterr().out == (
        "errored     tests/x.py: pytest exited 5 (no test collected): no tests ran in 0.01s\n"
    )


@pytest.mark.parametrize("code", [*UNDOCUMENTED_EXITS, 3])
def test_an_errored_run_names_the_status_that_ended_pytest_beside_its_exit(
    code: int, capsys: pytest.CaptureFixture[str]
) -> None:
    with (
        mock.patch.object(mutation_gate, "run_bounded", side_effect=finishing(code, b"collected 2 items\n")),
        mock.patch("deployer.platform_support.process_tree"),
    ):
        assert run_suite(Path("tree"), "tests/x.py", 42.0) == ERRORED
    assert capsys.readouterr().out == f"errored     tests/x.py: pytest exited {exit_read(code)}: collected 2 items\n"


@pytest.mark.parametrize("code", [*UNDOCUMENTED_EXITS, 1])
def test_a_run_out_of_memory_names_the_status_that_ended_pytest_beside_its_exit(
    code: int, capsys: pytest.CaptureFixture[str]
) -> None:
    with (
        mock.patch.object(mutation_gate, "run_bounded", side_effect=finishing(code, b"E   MemoryError\n")),
        mock.patch("deployer.platform_support.process_tree"),
    ):
        assert run_suite(Path("tree"), "tests/x.py", 42.0) == KILLED
    assert capsys.readouterr().out == (
        f"killed      tests/x.py: pytest exited {exit_read(code)}: {mutation_gate.MEMORY_REASON}\n"
    )


# Every exit a step can end with but 0: each documented one and each a process's end gives instead.
FAILING_PYTEST_EXITS = sorted({*documented_exits()["pytest"], *UNDOCUMENTED_EXITS} - {0})
FAILING_COVERAGE_EXITS = sorted({*documented_exits()["coverage"], *UNDOCUMENTED_EXITS} - {0})


@pytest.mark.parametrize("code", FAILING_PYTEST_EXITS)
def test_a_suite_that_exits_anything_but_0_unmutated_fails_unmutated(code: int) -> None:
    with (
        mock.patch.object(mutation_gate, "run_bounded", side_effect=finishing(code, b"")),
        mock.patch("deployer.platform_support.process_tree"),
    ):
        reach = mutation_gate.coverage_reach(Path("tree"), "tests/x.py", ["tools/calc.py"], 42.0)
    assert reach == f"failed unmutated with exit code {exit_read(code)}"


@pytest.mark.parametrize(
    ("code", "listed"), [(0, ["tests/x.py::test_a"]), *((code, []) for code in FAILING_PYTEST_EXITS)]
)
def test_a_suites_listing_is_read_only_from_pytest_exiting_0(code: int, listed: list[str]) -> None:
    with (
        tempfile.TemporaryDirectory() as temporary,
        mock.patch.object(mutation_gate, "run_bounded", side_effect=finishing(code, b"tests/x.py::test_a\n")),
        mock.patch("deployer.platform_support.process_tree"),
    ):
        assert mutation_gate.suite_tests(Path("tree"), "tests/x.py", Path(temporary) / "listing") == listed


def coverage_steps(step: str, code: int, printed: bytes) -> Callable[..., types.SimpleNamespace]:
    """A bounded runner whose suite passes and whose coverage step `step` exits `code`, printing `printed`."""

    def run(command: Sequence[str], timeout: float, **options: Any) -> types.SimpleNamespace:
        if step in command:
            return types.SimpleNamespace(returncode=code, stdout=b"", stderr=printed)
        return types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    return run


@pytest.mark.parametrize("code", FAILING_COVERAGE_EXITS)
def test_a_coverage_step_that_exits_anything_but_0_fails_but_json_reporting_no_data_with_its_error(code: int) -> None:
    found = {}
    for step in ("combine", "json"):
        with (
            mock.patch.object(
                mutation_gate, "run_bounded", side_effect=coverage_steps(step, code, b"No data to report.")
            ),
            mock.patch("deployer.platform_support.process_tree"),
        ):
            found[step] = mutation_gate.coverage_reach(Path("tree"), "tests/x.py", ["tools/calc.py"], 42.0)
    assert found["combine"] == f"failed in `coverage combine` with exit code {exit_read(code)}: `No data to report.`"
    if code == 1:
        assert isinstance(found["json"], Reach)
        assert dict(found["json"].lines) == {"tools/calc.py": frozenset()}
    else:
        assert found["json"] == f"failed in `coverage json` with exit code {exit_read(code)}: `No data to report.`"


def test_only_a_suites_own_run_past_its_limit_is_the_reach_timing_out() -> None:
    """The suite's pytest run is the one step the limit it is given bounds; a coverage step that times out under its
    own bound failed, and is named with that step."""

    def suite_times_out(command: Sequence[str], timeout: float, **options: Any) -> types.SimpleNamespace:
        raise subprocess.TimeoutExpired(list(command), timeout)

    with (
        mock.patch.object(mutation_gate, "run_bounded", side_effect=suite_times_out),
        mock.patch("deployer.platform_support.process_tree"),
    ):
        assert mutation_gate.coverage_reach(Path("tree"), "tests/x.py", ["tools/calc.py"], 42.0) is REACH_TIMED_OUT
    for step in ("combine", "json"):
        with (
            mock.patch.object(mutation_gate, "run_bounded", side_effect=coverage_step_timing_out(step)),
            mock.patch("deployer.platform_support.process_tree"),
        ):
            found = mutation_gate.coverage_reach(Path("tree"), "tests/x.py", ["tools/calc.py"], 42.0)
        assert found == f"timed out in `coverage {step}`"


def coverage_step_timing_out(step: str) -> Callable[..., types.SimpleNamespace]:
    """A bounded runner whose suite passes and whose coverage step `step` runs past its bound."""

    def run(command: Sequence[str], timeout: float, **options: Any) -> types.SimpleNamespace:
        if step in command:
            raise subprocess.TimeoutExpired(list(command), timeout)
        return types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

    return run


def test_a_canary_suite_that_runs_past_its_limit_is_named_as_timed_out_unmutated() -> None:
    assert mutation_gate.measurement_problem(lambda tree, suite, modules, timeout: REACH_TIMED_OUT) == (
        "the reach run's canary suite timed out unmutated, so no suite's reach can be measured"
    )


def reach_ending_at(ended: float, result: Reach | str | ReachTimedOut) -> tuple[Any, ...]:
    """measure_reach over one suite with a reach deadline of 100 seconds, whose reach starts at 0 and gives `result`
    at `ended`."""
    times = itertools.chain([0.0], itertools.repeat(ended))
    workers = Workers([Path("tree")], lambda: next(times))
    return mutation_gate.measure_reach(
        workers, ["tests/x.py"], ["tools/calc.py"], 100.0, lambda tree, suite, modules, timeout: result
    )


@pytest.mark.parametrize("ended", [50.0, 100.0, 150.0])
@pytest.mark.parametrize(
    "reason",
    [
        "failed unmutated with exit code 1: `1 failed`",
        "failed in `coverage combine` with exit code 1: `No data to combine`",
        "failed in `coverage json` with exit code 2",
        "failed in `coverage json`, which wrote no report",
        "timed out in `coverage json`",
    ],
)
def test_a_reach_that_fails_is_named_with_its_reason_on_either_side_of_the_reach_deadline(
    ended: float, reason: str
) -> None:
    assert reach_ending_at(ended, reason) == ({}, {"tests/x.py": reason}, [])


@pytest.mark.parametrize("ended", [50.0, 100.0, 150.0])
def test_only_a_suite_whose_run_reached_its_limit_is_left_unmeasured_on_either_side_of_the_reach_deadline(
    ended: float,
) -> None:
    assert reach_ending_at(ended, REACH_TIMED_OUT) == ({}, {}, ["tests/x.py"])


@pytest.mark.parametrize("ended", [50.0, 150.0])
def test_a_reach_measured_on_either_side_of_the_reach_deadline_is_kept(ended: float) -> None:
    measured = Reach(1.0, {"tools/calc.py": frozenset({6})})
    assert reach_ending_at(ended, measured) == ({"tests/x.py": measured}, {}, [])


def test_a_suite_the_reach_deadline_leaves_no_time_is_unmeasured_without_running() -> None:
    asked: list[float] = []

    def reach(tree: Path, suite: str, modules: Sequence[str], timeout: float) -> str:
        asked.append(timeout)
        return "failed unmutated with exit code 1"

    workers = Workers([Path("tree")], lambda: 100.0)
    found = mutation_gate.measure_reach(workers, ["tests/x.py"], ["tools/calc.py"], 100.0, reach)
    assert (found, asked) == (({}, {}, ["tests/x.py"]), [])


def test_a_part_of_a_suite_starts_by_its_share_of_the_suites_recorded_seconds() -> None:
    # Looked up by its whole label the part would start last, and by its suite's undivided seconds first.
    started: list[str] = []

    def reach(tree: Path, suite: str, modules: Sequence[str], timeout: float) -> str:
        started.append(suite)
        return "failed unmutated with exit code 1"

    # A suite with no recorded seconds starts after one that took half a second.
    recorded = {"tests/test_split.py": 90.0, "tests/test_longer.py": 50.0, "tests/test_shorter.py": 0.5}
    suites = ["tests/test_new.py", "tests/test_shorter.py", "tests/test_split.py [shard 2/3]", "tests/test_longer.py"]
    with mock.patch.object(mutation_gate, "host_job_seconds", return_value=recorded):
        mutation_gate.measure_reach(Workers([Path("tree")], lambda: 0.0), suites, ["tools/calc.py"], 100.0, reach)
    assert started == [
        "tests/test_longer.py",
        "tests/test_split.py [shard 2/3]",
        "tests/test_shorter.py",
        "tests/test_new.py",
    ]


def test_an_errored_run_whose_output_is_not_utf_8_logs_it_with_the_bytes_replaced(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with (
        mock.patch.object(
            mutation_gate, "run_bounded", side_effect=finishing(3, b"INTERNALERROR \xff\xfe in a hook\n")
        ),
        mock.patch("deployer.platform_support.process_tree"),
    ):
        assert run_suite(Path("tree"), "tests/x.py", 42.0) == ERRORED
    assert capsys.readouterr().out == "errored     tests/x.py: pytest exited 3: INTERNALERROR �� in a hook\n"


@pytest.mark.parametrize(
    ("code", "output", "status", "memory"),
    [
        pytest.param(1, b">       raise MemoryError\nE       MemoryError\n", KILLED, True, id="a test's E line"),
        pytest.param(2, b"E   MemoryError: cannot allocate\r\n", KILLED, True, id="an E line with a message, in CRLF"),
        pytest.param(
            3,
            b"INTERNALERROR> Traceback (most recent call last):\nINTERNALERROR> MemoryError\n",
            KILLED,
            True,
            id="pytest's own process",
        ),
        pytest.param(1, b"FAILED tests/x.py::test_x - MemoryError\n", KILLED, True, id="the short summary"),
        pytest.param(
            5,
            b"-- Captured stderr call --\nTraceback (most recent call last):\nMemoryError\n",
            KILLED,
            True,
            id="a started process's traceback",
        ),
        pytest.param(4, b"ERROR: not found: tests/x.py::test_MemoryError\n", ERRORED, False, id="a test's name"),
        pytest.param(
            2, b">       raise MemoryError\n    if MemoryError: pass\n", ERRORED, False, id="a test's source quoted"
        ),
        pytest.param(5, b"no tests ran\nMemoryErrors are counted elsewhere\n", ERRORED, False, id="a longer word"),
        pytest.param(
            1,
            b"E       assert MemoryError is None\nFAILED tests/x.py::test_x - assert MemoryError is None\n",
            KILLED,
            False,
            id="an assertion that names it",
        ),
    ],
)
def test_only_a_line_showing_a_memory_error_raised_kills_for_memory(
    code: int, output: bytes, status: str, memory: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    with (
        mock.patch.object(mutation_gate, "run_bounded", side_effect=finishing(code, output)),
        mock.patch("deployer.platform_support.process_tree"),
    ):
        assert run_suite(Path("tree"), "tests/x.py", 42.0) == status
    assert (mutation_gate.MEMORY_REASON in capsys.readouterr().out) is memory


@pytest.mark.parametrize(
    ("output", "status"),
    [
        pytest.param(b"x" * (3 * mutation_gate.OUTPUT_LIMIT) + b"\n" + COLLECTION_EXIT, KILLED, id="past the start"),
        pytest.param(COLLECTION_EXIT + b"x" * (3 * mutation_gate.OUTPUT_LIMIT), KILLED, id="before the end"),
        pytest.param(COLLECTION_EXIT.replace(b"\n", b"\r\n"), KILLED, id="in CRLF"),
        pytest.param(
            COLLECTION_EXIT.replace(b"in importtestmodule", b"in pytest_collection_finish"),
            ERRORED,
            id="a hook's frame",
        ),
        pytest.param(
            b"INTERNALERROR> RuntimeError: test_importtestmodule, in importtestmodule\n", ERRORED, id="no frame line"
        ),
        pytest.param(
            b'  File "/venv/_pytest/python.py", line 528, in importtestmodule\n', ERRORED, id="not pytest's error"
        ),
    ],
)
def test_an_internal_error_kills_only_when_it_ended_the_import_of_a_test_module(output: bytes, status: str) -> None:
    with (
        mock.patch.object(mutation_gate, "run_bounded", side_effect=finishing(3, output)),
        mock.patch("deployer.platform_support.process_tree"),
        contextlib.redirect_stdout(io.StringIO()),
    ):
        assert run_suite(Path("tree"), "tests/x.py", 42.0) == status


def test_a_memory_error_line_that_opens_the_end_read_back_kills(capsys: pytest.CaptureFixture[str]) -> None:
    # Past the start read back, the line begins at the end's first byte, so a window one byte short reads it cut.
    tail = b"MemoryError\n" + b"b" * (mutation_gate.OUTPUT_LIMIT - len(b"MemoryError\n"))
    output = b"a" * (2 * mutation_gate.OUTPUT_LIMIT) + b"\n" + tail
    with (
        mock.patch.object(mutation_gate, "run_bounded", side_effect=finishing(3, output)),
        mock.patch("deployer.platform_support.process_tree"),
    ):
        assert run_suite(Path("tree"), "tests/x.py", 42.0) == KILLED
    assert mutation_gate.MEMORY_REASON in capsys.readouterr().out


class RunSuiteFixtures(unittest.TestCase):
    """The real suite runner, over a suite with a test that fails and one that passes."""

    def test_named_tests_run_alone_and_without_names_the_whole_suite_runs(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            tree = Path(temporary) / "tree with spaces"
            (tree / "tests").mkdir(parents=True)
            (tree / "tests" / "test_x.py").write_text(
                "def test_passes():\n    pass\n\n\ndef test_too():\n    pass\n\n\n"
                "def test_fails():\n    raise AssertionError\n",
                encoding="utf-8",
            )
            alone = run_suite(tree, "tests/test_x.py", 60.0, ["tests/test_x.py::test_passes"])
            both = run_suite(
                tree, "tests/test_x.py", 60.0, ["tests/test_x.py::test_passes", "tests/test_x.py::test_too"]
            )
            whole = run_suite(tree, "tests/test_x.py", 60.0)
            failing = run_suite(tree, "tests/test_x.py", 60.0, ["tests/test_x.py::test_fails"])
        self.assertEqual((PASSED, PASSED, KILLED, KILLED), (alone, both, whole, failing))

    def test_a_suite_keeps_its_temporary_folders_in_a_base_folder_of_its_own(self) -> None:
        # pytest makes the base every pytest process shares, pytest-of-<user>, in the folder PYTEST_DEBUG_TEMPROOT
        # names, so a run that used it would leave it in `shared`. Named tests reach pytest in an argument file.
        files = {"tests/test_x.py": "def test_makes_a_folder(tmp_path):\n    (tmp_path / 'made').write_bytes(b'')\n"}
        with tempfile.TemporaryDirectory() as shared, mock.patch.dict(os.environ, {"PYTEST_DEBUG_TEMPROOT": shared}):
            whole = self.run_tree(files)
            named = self.run_tree(files, ["tests/test_x.py::test_makes_a_folder"])
            self.assertEqual([], list(Path(shared).iterdir()))
        self.assertEqual((PASSED, PASSED), (whole, named))

    def test_a_test_the_users_environment_would_leave_out_still_kills_the_mutant(self) -> None:
        # The failing test stands for one a mutant breaks; each leak would leave only it out, and the mutant surviving.
        kept = "import unittest\n\n\ndef test_kept():\n    pass\n\n\n"
        function = {"tests/test_x.py": f"{kept}def test_dropped():\n    raise AssertionError\n"}
        case = "class Case(unittest.TestCase):\n    def test_it(self):\n        raise AssertionError\n"
        unittest_case = {"tests/test_x.py": f"{kept}{case}"}
        keep = "items[:] = [i for i in items if i.name == 'test_kept']"
        hiding = {"hiding.py": f"def pytest_collection_modifyitems(items):\n    {keep}\n"}
        registered = {
            "hiding-1.0.dist-info/METADATA": "Metadata-Version: 2.1\nName: hiding\nVersion: 1.0\n",
            "hiding-1.0.dist-info/entry_points.txt": "[pytest11]\nhiding = hiding\n",
        }
        leaks = {
            "a deselection in PYTEST_ADDOPTS": (
                {"PYTEST_ADDOPTS": "--deselect=tests/test_x.py::test_dropped"},
                function,
            ),
            "a disabled plugin in PYTEST_ADDOPTS": ({"PYTEST_ADDOPTS": "-p no:unittest"}, unittest_case),
            "a plugin in PYTEST_PLUGINS": ({"PYTEST_PLUGINS": "hiding"}, {**function, **hiding}),
            "a plugin an installed package registers": ({}, {**function, **hiding, **registered}),
        }
        for name, (variables, files) in leaks.items():
            with self.subTest(name), mock.patch.dict(os.environ, variables):
                for variable in {"PYTEST_ADDOPTS", "PYTEST_PLUGINS", "PYTEST_DISABLE_PLUGIN_AUTOLOAD"} - set(variables):
                    os.environ.pop(variable, None)
                self.assertEqual(KILLED, self.run_tree(files))

    def test_every_step_starts_without_the_users_pytest_options_or_plugins(self) -> None:
        leaked = {"PYTEST_ADDOPTS": "-p no:unittest", "PYTEST_PLUGINS": "hiding", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": ""}
        with mock.patch.dict(os.environ, leaked):
            environment = mutation_gate.suite_environment()
        self.assertEqual(
            {"PYTEST_ADDOPTS": "", "PYTEST_PLUGINS": "", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
            {name: environment[name] for name in leaked},
        )

    def test_every_step_starts_with_color_off_whatever_the_users_environment_asks(self) -> None:
        asked = {"FORCE_COLOR": "1", "PY_COLORS": "1", "PYTHON_COLORS": "1"}
        with mock.patch.dict(os.environ, asked):
            environment = mutation_gate.suite_environment()
        # FORCE_COLOR passes through: pytest reads PY_COLORS, and Python PYTHON_COLORS, before it.
        self.assertEqual(
            {"FORCE_COLOR": "1", "PY_COLORS": "0", "PYTHON_COLORS": "0"}, {name: environment[name] for name in asked}
        )

    def test_every_step_writes_no_bytecode_whatever_the_users_environment_asks(self) -> None:
        with mock.patch.dict(os.environ, {"PYTHONDONTWRITEBYTECODE": ""}):
            self.assertEqual("1", mutation_gate.suite_environment()["PYTHONDONTWRITEBYTECODE"])

    def run_tree(self, files: dict[str, str], tests: Sequence[str] = ()) -> str:
        with tempfile.TemporaryDirectory() as temporary:
            tree = Path(temporary) / "tree with spaces"
            for name, text in files.items():
                (tree / name).parent.mkdir(parents=True, exist_ok=True)
                (tree / name).write_text(text, encoding="utf-8")
            return run_suite(tree, "tests/test_x.py", 60.0, tests)

    def test_a_test_module_pytest_fails_to_collect_kills_the_mutant(self) -> None:
        # pytest exits 2, interrupted, having failed to collect the module, as a mutant that breaks an import does.
        self.assertEqual(KILLED, self.run_tree({"tests/test_x.py": "import not_a_module_anywhere\n"}))
        self.assertEqual(KILLED, self.run_tree({"tests/test_x.py": "def test_x(:\n    pass\n"}))

    def test_a_failed_collection_or_conftest_or_memory_error_kills_the_mutant_in_an_environment_asking_for_color(
        self,
    ) -> None:
        # pytest and Python color their output when FORCE_COLOR asks, wrapping the lines the gate reads whole in
        # escape codes, unless the suite's own environment turns color off.
        tests, named = self.many_named_tests()
        cases = {
            "a failed collection": ({"tests/test_x.py": "import not_a_module_anywhere\n"}, ()),
            "a failed collection, by node id": ({"tests/test_x.py": f"X = frozenset(None)\n{tests}"}, named),
            "a conftest.py": (
                {
                    "conftest.py": "import broken\n",
                    "broken.py": "x = (\n",
                    "tests/test_x.py": "def test_x():\n    pass\n",
                },
                (),
            ),
            "a MemoryError in a hook": (
                {
                    "conftest.py": "def pytest_collection_finish(session):\n    raise MemoryError\n",
                    "tests/test_x.py": "def test_x():\n    pass\n",
                },
                (),
            ),
        }
        colors = {"PY_COLORS", "PYTHON_COLORS", "NO_COLOR"}
        for name, (files, tests_named) in cases.items():
            with (
                self.subTest(name),
                mock.patch.dict(os.environ, {"FORCE_COLOR": "1"}),
                mock.patch("sys.stdout", io.StringIO()),
            ):
                for variable in colors:
                    os.environ.pop(variable, None)
                self.assertEqual(KILLED, self.run_tree(files, tests_named))

    def test_a_conftest_py_pytest_fails_to_import_kills_the_mutant(self) -> None:
        # pytest exits 4, its usage error, having failed to import conftest.py, as a mutant that breaks a module the
        # root conftest.py imports makes it, whether the run names the suite or its tests.
        files = {
            "conftest.py": "import broken\n",
            "broken.py": "x = (\n",
            "tests/test_x.py": "def test_x():\n    pass\n",
        }
        self.assertEqual(KILLED, self.run_tree(files))
        self.assertEqual(KILLED, self.run_tree(files, ["tests/test_x.py::test_x"]))

    def test_a_test_module_pytest_fails_to_collect_kills_the_mutant_whose_run_named_its_tests(self) -> None:
        # pytest reports the failed collection, then exits 4, a usage error, since it finds none of the named tests, as
        # a mutant of a module-level table the suite imports does.
        broken = {"tests/test_x.py": "X = frozenset(None)\n\n\ndef test_x():\n    pass\n"}
        self.assertEqual(KILLED, self.run_tree(broken, ("tests/test_x.py::test_x",)))
        self.assertEqual(KILLED, self.run_tree(broken, ("tests/test_x.py::test_x", "tests/test_x.py::test_y")))

    def test_a_failed_collection_kills_the_mutant_however_many_tests_its_run_named(self) -> None:
        # pytest writes an `ERROR: found no collectors for <node id>` line for each named test on its error output at
        # once, and its report, which heads the failed module with `ERROR collecting`, on its buffered output after
        # them, so enough names push that heading past the first OUTPUT_LIMIT bytes, as each mutant of a module-level
        # pattern in skill_inventory.py that broke its import did, run against the dozens of tests that read it.
        status, output = self.failed_collection_of_many_named_tests()
        self.assertEqual(4, output.returncode)
        heading = output.written.find(self.HEADING)
        self.assertGreater(heading, mutation_gate.OUTPUT_LIMIT, output.written[: mutation_gate.OUTPUT_LIMIT])
        self.assertEqual(KILLED, status)
        # As many names of tests a collected module does not hold, a usage error with no failed collection, judge
        # nothing.
        with mock.patch("sys.stdout", io.StringIO()) as printed:
            self.assertEqual(
                ERRORED, self.run_tree({"tests/test_x.py": "def test_x():\n    pass\n"}, self.many_named_tests()[1])
            )
        self.assertNotIn(mutation_gate.COLLECTION_SCAN_CUT, printed.getvalue())

    def test_a_failed_collections_heading_past_the_bound_read_errors_the_mutant_and_its_log_says_so(self) -> None:
        # The output pytest wrote, read again with the bound at the heading's first byte and just past it.
        _, output = self.failed_collection_of_many_named_tests()
        heading = output.written.index(b"\n_", output.written.index(self.HEADING) - 200) + 1
        found = {}
        for limit in (heading, heading + 1):
            with (
                mock.patch.object(mutation_gate, "COLLECTION_SCAN_LIMIT", limit),
                mock.patch.object(
                    mutation_gate, "run_bounded", side_effect=finishing(output.returncode, output.written)
                ),
                mock.patch("deployer.platform_support.process_tree"),
                mock.patch("sys.stdout", io.StringIO()) as printed,
            ):
                found[limit] = (run_suite(Path("tree"), "tests/test_x.py", 42.0), printed.getvalue())
        self.assertEqual(
            {heading: ERRORED, heading + 1: KILLED}, {limit: status for limit, (status, _) in found.items()}
        )
        cut = "; no failed collection's heading in the first 4 MiB of its output, the rest of which was not read\n"
        self.assertTrue(found[heading][1].endswith(cut), found[heading][1])
        self.assertEqual("", found[heading + 1][1])

    # What pytest's heading of a test module it failed to collect holds, between its runs of underscores.
    HEADING = b" ERROR collecting tests/test_x.py "

    @staticmethod
    def many_named_tests() -> tuple[str, list[str]]:
        """A test module of enough tests with long names that one line for each passes OUTPUT_LIMIT, and their node
        ids."""
        names = [f"test_{index:03}_{'x' * 100}" for index in range(mutation_gate.OUTPUT_LIMIT // 100 + 1)]
        module = "".join(f"\n\ndef {name}():\n    pass\n" for name in names)
        return module, [f"tests/test_x.py::{name}" for name in names]

    def failed_collection_of_many_named_tests(self) -> tuple[str, types.SimpleNamespace]:
        """run_suite's status for a module whose import a mutant-like table breaks, run by its many tests' node ids,
        and what pytest exited and wrote to the file the gate read."""
        tests, named = self.many_named_tests()
        output = types.SimpleNamespace(returncode=None, written=b"")
        real = run_bounded

        def recording(command: Sequence[str], timeout: float, **options: Any) -> Any:
            finished = real(command, timeout, **options)
            options["stdout"].seek(0)
            output.returncode, output.written = finished.returncode, options["stdout"].read()
            return finished

        with mock.patch.object(mutation_gate, "run_bounded", side_effect=recording):
            status = self.run_tree({"tests/test_x.py": f"X = frozenset(None)\n{tests}"}, named)
        return status, output

    def test_a_test_module_whose_import_raises_a_system_exit_kills_the_mutant(self) -> None:
        # pytest lets a SystemExit raised while it imports a test module end its run with an internal error, exit 3,
        # where it collects any other exception as a failed collection. A mutant that breaks a `sibling_scripts` call,
        # here one naming a sibling no skill holds, raises MissingSibling, a SystemExit, while its module is imported.
        scripts = Path(skill_roots.__file__).resolve().parent
        broken = {
            "tests/test_x.py": (
                f"import sys\n\nsys.path.insert(0, {str(scripts)!r})\nfrom skill_roots import sibling_scripts\n\n"
                "sys.path.insert(0, str(sibling_scripts('not-a-skill-anywhere')))\n\n\ndef test_x():\n    pass\n"
            )
        }
        exiting = {"tests/test_x.py": "raise SystemExit(0)\n\n\ndef test_x():\n    pass\n"}
        for name, files in (("MissingSibling", broken), ("a bare SystemExit", exiting)):
            for tests in ((), ("tests/test_x.py::test_x",)):
                with self.subTest(name, tests=tests), mock.patch("sys.stdout", io.StringIO()):
                    self.assertEqual(KILLED, self.run_tree(files, tests))

    def test_an_exit_that_is_neither_a_pass_nor_a_test_failure_errors_and_judges_nothing(self) -> None:
        cases = {
            # Exit 2 with every module collected: a test interrupted the run.
            "interrupted": ({"tests/test_x.py": "def test_x():\n    raise KeyboardInterrupt\n"}, ()),
            # Exit 3: a hook raised, an internal error.
            "internal error": (
                {
                    "conftest.py": "def pytest_collection_finish(session):\n    raise RuntimeError('hook')\n",
                    "tests/test_x.py": "def test_x():\n    pass\n",
                },
                (),
            ),
            # Exit 3: a hook raised a SystemExit, outside the import of any test module.
            "a hook's SystemExit": (
                {
                    "conftest.py": "def pytest_collection_finish(session):\n    raise SystemExit(1)\n",
                    "tests/test_x.py": "def test_x():\n    pass\n",
                },
                (),
            ),
            # Exit 4: a node id pytest cannot resolve, which only a mutant's subset names.
            "usage error": (
                {"tests/test_x.py": "def test_x():\n    pass\n"},
                ("tests/test_x.py::test_gone",),
            ),
            # Exit 5: no test collected.
            "no tests collected": ({"tests/test_x.py": "X = 1\n"}, ()),
        }
        for name, (files, tests) in cases.items():
            with self.subTest(name):
                self.assertEqual(ERRORED, self.run_tree(files, tests))

    @unittest.skipIf(sys.platform == "win32", "only POSIX ends a process by a signal")
    def test_a_suite_a_signal_ended_errors_and_its_log_names_the_signal(self) -> None:
        killing = "import os, signal\n\n\ndef test_x():\n    os.kill(os.getpid(), signal.SIGKILL)\n"
        with mock.patch("sys.stdout", io.StringIO()) as printed:
            self.assertEqual(ERRORED, self.run_tree({"tests/test_x.py": killing}))
        self.assertTrue(
            printed.getvalue().startswith("errored     tests/test_x.py: pytest exited -9 (status SIGKILL): "),
            printed.getvalue(),
        )

    def test_a_suite_that_ran_out_of_memory_kills_the_mutant_whatever_pytest_exits_and_logs_why(self) -> None:
        cases = {
            # Exit 1: the test failed on the MemoryError, as one past the bound does.
            "a test": ({"tests/test_x.py": "def test_x():\n    raise MemoryError\n"}, 1),
            # Exit 3: pytest itself ran out, outside any test, an internal error that would otherwise judge nothing.
            "a hook": (
                {
                    "conftest.py": "def pytest_collection_finish(session):\n    raise MemoryError\n",
                    "tests/test_x.py": "def test_x():\n    pass\n",
                },
                3,
            ),
        }
        for name, (files, exit_code) in cases.items():
            with self.subTest(name), mock.patch("sys.stdout", io.StringIO()) as printed:
                self.assertEqual(KILLED, self.run_tree(files))
            self.assertEqual(
                f"{KILLED:<11} tests/test_x.py: pytest exited {exit_code}: {mutation_gate.MEMORY_REASON}\n",
                printed.getvalue(),
            )

    @unittest.skipUnless(sys.platform in ("linux", "win32"), "only Linux and Windows bound a process's memory")
    def test_a_mutant_that_allocates_without_end_is_stopped_at_the_bound_and_killed(self) -> None:
        # It stops by itself at four times the bound, so a bound that does not hold fails the test rather than the
        # runner, and it lets go of what it held once refused, so pytest has the memory to report the MemoryError.
        runaway = (
            "def test_x():\n"
            "    held = []\n"
            "    try:\n"
            "        while len(held) < 64:\n"
            "            held.append(bytearray(16 << 20))\n"
            "    finally:\n"
            "        held.clear()\n"
        )
        with (
            mock.patch.object(mutation_gate, "MEMORY_BOUND", 256 << 20),
            mock.patch("sys.stdout", io.StringIO()) as printed,
        ):
            self.assertEqual(KILLED, self.run_tree({"tests/test_x.py": runaway}))
        self.assertIn(mutation_gate.MEMORY_REASON, printed.getvalue())


class MemoryBoundFixtures(unittest.TestCase):
    """The command the gate starts a suite with, bounded on Linux alone."""

    def test_linux_starts_the_command_through_the_launcher_and_every_other_platform_as_given(self) -> None:
        command = ["python with spaces", "-m", "pytest", "tests/test x.py"]
        for name in ("linux", "darwin", "win32"):
            with self.subTest(name), mock.patch.object(sys, "platform", name):
                bounded = platform_support.memory_bounded(command, 5 << 20)
            expected = (
                [sys.executable, "-I", "-B", "-c", platform_support.MEMORY_LAUNCHER, "5242880", *command]
                if name == "linux"
                else command
            )
            self.assertEqual(expected, bounded)

    @unittest.skipUnless(sys.platform == "linux", "only Linux bounds the data a process may hold")
    def test_the_bound_holds_in_the_command_and_every_process_it_starts(self) -> None:
        probe = "import resource; print(resource.getrlimit(resource.RLIMIT_DATA))"
        child = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {probe!r}], check=True)"
        for program in (probe, child):
            with self.subTest(program):
                finished = subprocess.run(
                    platform_support.memory_bounded([sys.executable, "-c", program], 1 << 30),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    check=True,
                )
                self.assertEqual("(1073741824, 1073741824)\n", finished.stdout)


class CoverageReachFixtures(unittest.TestCase):
    """The reach of a suite run by the real pytest, its coverage data combined and reported by a stub coverage.py in
    the tree, which `python -m coverage` finds first there."""

    # A process that inherits COVERAGE_PROCESS_START starts the real coverage.py from its .pth file before
    # `-m coverage` is resolved, which then runs instead of this stub, so the stub refuses to run measured.
    STUB = (
        "import json, os, pathlib, sys, time\n"
        "if any(name.startswith('COVERAGE_PROCESS_') for name in os.environ):\n"
        "    print('started measured', file=sys.stderr)\n"
        "    sys.exit(9)\n"
        "step = sys.argv[1]\n"
        "action = json.loads(pathlib.Path('stub-actions.json').read_text()).get(step, 'ok')\n"
        "if action == 'sleep':\n"
        "    time.sleep(60)\n"
        "if action.startswith('fail '):\n"
        "    _, code, message = action.split(' ', 2)\n"
        "    print(message, file=sys.stderr)\n"
        "    sys.exit(int(code))\n"
        "rest = sys.argv[3:]\n"
        "expected = {'combine': rest == ['-q'],\n"
        "            'json': rest[:3] == ['-q', '--show-contexts', '-o'] and len(rest) == 4}\n"
        "if not sys.argv[2].startswith('--rcfile=') or not expected.get(step):\n"
        "    print('unexpected arguments', sys.argv[1:], file=sys.stderr)\n"
        "    sys.exit(7)\n"
        "if step == 'json' and action == 'ok':\n"
        "    report = pathlib.Path('stub-report.json')\n"
        "    text = report.read_text() if report.is_file() else json.dumps({'files': {}})\n"
        "    pathlib.Path(sys.argv[sys.argv.index('-o') + 1]).write_text(text)\n"
        "if step == 'json' and action == 'write a folder':\n"
        "    pathlib.Path(sys.argv[sys.argv.index('-o') + 1]).mkdir()\n"
    )

    @contextlib.contextmanager
    def clocked(self) -> Iterator[None]:
        """The gate's clock read twice, CLOCKED_SECONDS apart, as the reach pass reads it around a suite's run."""
        readings = iter((CLOCK_START, CLOCK_START + CLOCKED_SECONDS))
        with mock.patch.object(mutation_gate, "time", types.SimpleNamespace(monotonic=lambda: next(readings))):
            yield

    def reach(
        self,
        actions: dict[str, str],
        recorded: bool = False,
        suite: str = "tests/test_calc.py",
        report: object = None,
        passes: bool = True,
        test: str | None = None,
    ) -> Reach | ReachTimedOut | str:
        """The reach of `suite` in a tree whose stub coverage.py reports nothing, or, when `recorded`, CONTEXT_REPORT
        for the CONTEXT_SUITE the tree holds, or else `report` when one is given. Unless `recorded`, the suite is one
        test, which passes or fails as `passes` says, or whose text is `test` when one is given."""
        with tempfile.TemporaryDirectory() as temporary:
            tree = Path(temporary) / "tree with spaces"
            (tree / "tests").mkdir(parents=True)
            text = f"def test_it():\n    assert {passes}\n" if test is None else test
            (tree / "tests" / "test_calc.py").write_text(text, encoding="utf-8")
            (tree / "coverage.py").write_text(self.STUB, encoding="utf-8")
            (tree / "stub-actions.json").write_text(json.dumps(actions), encoding="utf-8")
            if recorded:
                context_tree(tree)
                (tree / "stub-report.json").write_text(json.dumps(CONTEXT_REPORT), encoding="utf-8")
            elif report is not None:
                (tree / "stub-report.json").write_text(json.dumps(report), encoding="utf-8")
            with mock.patch.object(mutation_gate, "MINIMUM_SUITE_SECONDS", 30.0 if recorded else 2.0):
                return mutation_gate.coverage_reach(tree, suite, ["tools/calc.py"], 60.0)

    def test_a_suite_whose_coverage_data_is_combined_and_reported_is_measured(self) -> None:
        with self.clocked():
            result = self.reach({})
        if not isinstance(result, Reach):
            self.fail(f"the reach was not measured: {result}")
        self.assertEqual({"tools/calc.py": frozenset()}, dict(result.lines))
        self.assertEqual(CLOCKED_SECONDS, result.seconds)  # the suite's run, between the clock's two readings

    @unittest.skipUnless(sys.platform in ("linux", "win32"), "only Linux and Windows bound a process's memory")
    def test_a_suite_that_needs_more_than_the_bound_unmutated_fails_unmutated(self) -> None:
        # One allocation past the whole bound, so nothing is held once it is refused and pytest ends as it does after
        # any failed test: short of memory, its own last steps fail and hide the MemoryError.
        heavy = "def test_it():\n    bytearray(512 << 20)\n"
        with mock.patch.object(mutation_gate, "MEMORY_BOUND", 256 << 20):
            result = self.reach({}, test=heavy)
        self.assertIsInstance(result, str)
        self.assertRegex(str(result), r"^failed unmutated with exit code 1: .*MemoryError")

    def test_a_failed_or_timed_out_coverage_step_names_the_step_and_its_output(self) -> None:
        for actions, expected in (
            (
                {"combine": "fail 3 Can't combine: the data file is damaged"},
                "failed in `coverage combine` with exit code 3: `Can't combine: the data file is damaged`",
            ),
            ({"combine": "sleep"}, "timed out in `coverage combine`"),
            ({"json": "sleep"}, "timed out in `coverage json`"),
            ({"json": "write nothing"}, "failed in `coverage json`, which wrote no report"),
            ({"json": "write a folder"}, "failed in `coverage json`, whose report is not a file"),
        ):
            with self.subTest(actions=actions):
                self.assertEqual(expected, self.reach(actions))

    def test_a_suite_that_ran_no_line_of_the_modules_is_measured_and_reached_nothing(self) -> None:
        # coverage.py 7.16.2 prints this on stdout and exits 1 when nothing in the include list ran.
        with self.clocked():
            result = self.reach({"json": "fail 1 No data to report."})
        if not isinstance(result, Reach):
            self.fail(f"the reach was not measured: {result}")
        self.assertEqual({"tools/calc.py": frozenset()}, dict(result.lines))
        self.assertEqual({}, dict(result.tests))
        self.assertEqual(CLOCKED_SECONDS, result.seconds)

    def test_no_data_is_read_as_reaching_nothing_only_from_coverage_json_exiting_1_with_that_message_alone(
        self,
    ) -> None:
        for actions, expected in (
            # No measured process started, so the measurement failed rather than the suite reaching nothing.
            (
                {"combine": "fail 1 No data to combine"},
                "failed in `coverage combine` with exit code 1: `No data to combine`",
            ),
            (
                {"combine": "fail 1 No data to report."},
                "failed in `coverage combine` with exit code 1: `No data to report.`",
            ),
            ({"json": "fail 2 No data to report."}, "failed in `coverage json` with exit code 2: `No data to report.`"),
            (
                {"json": "fail 1 Couldn't read data: No data to report."},
                "failed in `coverage json` with exit code 1: `Couldn't read data: No data to report.`",
            ),
            (
                {"json": "fail 1 No data to report. Traceback follows"},
                "failed in `coverage json` with exit code 1: `No data to report. Traceback follows`",
            ),
            ({"json": "fail 1 No data to report"}, "failed in `coverage json` with exit code 1: `No data to report`"),
        ):
            with self.subTest(actions=actions):
                self.assertEqual(expected, self.reach(actions))

    def test_a_report_with_no_files_object_is_a_failed_step_not_a_suite_that_reached_nothing(self) -> None:
        reports: list[object] = [{}, {"meta": {"version": "7"}}, {"files": []}, []]
        for report in reports:
            with self.subTest(report=report):
                self.assertEqual(
                    "failed in `coverage json`, whose report holds no files object", self.reach({}, report=report)
                )

    def test_the_report_names_each_line_the_tests_that_ran_it_from_pytests_listing_of_the_suite(self) -> None:
        result = self.reach({}, recorded=True, suite=CONTEXT_SUITE_PATH)
        if not isinstance(result, Reach):
            self.fail(f"the reach was not measured: {result}")
        self.assertEqual(CONTEXT_TESTS, {module: dict(lines) for module, lines in result.tests.items()})
        self.assertIn(20, result.lines["tools/calc.py"])

    def test_a_suite_pytest_cannot_list_is_measured_and_runs_whole_against_every_mutant(self) -> None:
        # The stub reports CONTEXT_REPORT, but pytest lists no test of the suite.
        with mock.patch.object(mutation_gate, "suite_tests", return_value=[]):
            result = self.reach({}, recorded=True, suite=CONTEXT_SUITE_PATH)
        if not isinstance(result, Reach):
            self.fail(f"the reach was not measured: {result}")
        self.assertEqual({}, dict(result.tests))
        self.assertIn(9, result.lines["tools/calc.py"])

    def test_a_suite_failed_unmutated_is_named_by_the_end_of_pytest_s_output_or_its_exit_code(self) -> None:
        failed = self.reach({}, passes=False)
        if not isinstance(failed, str):
            self.fail(f"a failing suite was measured: {failed}")
        self.assertRegex(failed, r"\Afailed unmutated with exit code 1: `[^`\n]*FAILED tests/test_calc\.py::test_it")
        self.assertRegex(failed, r"1 failed in [0-9.]+s`\Z")
        gone = self.reach({}, suite="tests/test_gone.py")
        if not isinstance(gone, str):
            self.fail(f"a missing suite was measured: {gone}")
        self.assertRegex(gone, r"\Afailed unmutated with exit code 4: `[^`\n]*file or directory not found")
        # The end of a failure whose output runs past what a run reads back is kept, where pytest gives its summary.
        long = self.reach({}, test='def test_it():\n    print("x" * 20000)\n    assert False\n')
        if not isinstance(long, str):
            self.fail(f"a failing suite was measured: {long}")
        self.assertGreater(20000, mutation_gate.OUTPUT_LIMIT)
        self.assertRegex(long, r"FAILED tests/test_calc\.py::test_it - assert False 1 failed in [0-9.]+s`\Z")
        self.assertNotIn("cut", long)
        cases = (
            (b"", b"", "failed unmutated with exit code 3"),
            (b" \r\n", b"\t\n", "failed unmutated with exit code 3"),
            (
                b"collected 2 items\n\n1 failed in 0.1s\n",
                b"",
                "failed unmutated with exit code 3: `collected 2 items 1 failed in 0.1s`",
            ),
        )
        for stdout, stderr, expected in cases:

            def printing(
                *_: object, stdout_bytes: bytes = stdout, stderr_bytes: bytes = stderr, **options: Any
            ) -> Finished:
                options["stdout"].write(stdout_bytes + stderr_bytes)
                return Finished(3, b"", b"")

            with self.subTest(stdout=stdout, stderr=stderr), mock.patch.object(mutation_gate, "run_bounded", printing):
                self.assertEqual(expected, self.reach({}))

    def test_a_gate_measured_by_coverage_starts_every_coverage_step_unmeasured(self) -> None:
        # The gate's own suite runs under the reach pass, which leaves this variable set, or, from coverage.py's
        # `patch = subprocess`, this one.
        with mock.patch.dict(os.environ, {"COVERAGE_PROCESS_START": "rc", "COVERAGE_PROCESS_CONFIG": "{}"}):
            result = self.reach({})
        self.assertIsInstance(result, Reach, result)


class MutantTreeFixtures(unittest.TestCase):
    """A worktree holding one module, a mutant of it, the suites that reach it, and a runner recording each run."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tree = Path(temporary.name) / "tree with spaces"
        (self.tree / "tools").mkdir(parents=True)
        self.original = b"def add(a, b):\r\n    return a + b\r\n"
        (self.tree / "tools" / "calc.py").write_bytes(self.original)
        # The change of the module's `+` to `-`, which a leg rebuilds the mutant from in the worktree's own text.
        self.mutant = Mutant("tools/calc.py", 2, "return a + b", "return a - b", Change(29, 30, "-"))
        self.reach = {
            "tests/slow.py": Reach(30.0, {"tools/calc.py": frozenset({1, 2})}),
            "tests/fast.py": Reach(2.0, {"tools/calc.py": frozenset({2})}),
            "tests/other.py": Reach(1.0, {"tools/calc.py": frozenset({1})}),
        }
        self.calls: list[tuple[str, float, bytes]] = []
        self.tests: list[tuple[str, ...]] = []

    def runner(self, results: dict[str, str]) -> SuiteRunner:
        def run(tree: Path, suite: str, timeout: float, tests: Sequence[str]) -> str:
            self.calls.append((suite, timeout, (tree / "tools" / "calc.py").read_bytes()))
            self.tests.append(tuple(tests))
            return results.get(suite, PASSED)

        return run


class TryMutantFixtures(MutantTreeFixtures):
    def test_the_first_failing_suite_kills_the_mutant_fastest_first_and_the_module_is_put_back(self) -> None:
        outcome = try_mutant(
            self.tree, self.mutant, self.reach, 100.0, self.runner({"tests/slow.py": KILLED}), lambda: 0.0
        )
        self.assertEqual(Outcome(self.mutant, KILLED, ("tests/fast.py", "tests/slow.py"), (0, 0)), outcome)
        # Each suite ran against the mutant, with three times its unmutated seconds and never under the floor.
        # Each suite ran against the mutant rebuilt from the module's text, its line endings kept.
        mutated = b"def add(a, b):\r\n    return a - b\r\n"
        self.assertEqual([("tests/fast.py", 60.0, mutated), ("tests/slow.py", 90.0, mutated)], self.calls)
        self.assertEqual(self.original, (self.tree / "tools" / "calc.py").read_bytes())

    def test_a_mutant_every_reaching_suite_passes_survived_and_a_timeout_counts_as_killed(self) -> None:
        survived = try_mutant(self.tree, self.mutant, self.reach, 100.0, self.runner({}), lambda: 0.0)
        self.assertEqual((SURVIVED, ("tests/fast.py", "tests/slow.py")), (survived.status, survived.suites))
        timed = try_mutant(
            self.tree, self.mutant, self.reach, 100.0, self.runner({"tests/fast.py": TIMED_OUT}), lambda: 0
        )
        self.assertEqual((TIMED_OUT, ("tests/fast.py",)), (timed.status, timed.suites))
        self.assertEqual(self.original, (self.tree / "tools" / "calc.py").read_bytes())

    def test_a_suite_that_errored_judges_nothing_so_the_next_suite_runs_and_the_mutant_errors_unless_it_kills(
        self,
    ) -> None:
        killed = try_mutant(
            self.tree,
            self.mutant,
            self.reach,
            100.0,
            self.runner({"tests/fast.py": ERRORED, "tests/slow.py": KILLED}),
            lambda: 0.0,
        )
        self.assertEqual(Outcome(self.mutant, KILLED, ("tests/fast.py", "tests/slow.py"), (0, 0)), killed)
        errored = try_mutant(
            self.tree, self.mutant, self.reach, 100.0, self.runner({"tests/fast.py": ERRORED}), lambda: 0.0
        )
        self.assertEqual(Outcome(self.mutant, ERRORED, ("tests/fast.py", "tests/slow.py"), (0, 0)), errored)
        last = try_mutant(
            self.tree, self.mutant, self.reach, 100.0, self.runner({"tests/slow.py": ERRORED}), lambda: 0.0
        )
        self.assertEqual(ERRORED, last.status)
        self.assertEqual(self.original, (self.tree / "tools" / "calc.py").read_bytes())

    def test_a_suite_runs_only_the_tests_that_ran_the_line_when_it_names_them_and_whole_otherwise(self) -> None:
        reach = {
            "tests/fast.py": Reach(
                2.0, {"tools/calc.py": frozenset({2})}, {"tools/calc.py": {2: frozenset({"b", "a"})}}
            ),
            "tests/slow.py": Reach(
                30.0, {"tools/calc.py": frozenset({1, 2})}, {"tools/calc.py": {1: frozenset({"c"})}}
            ),
        }
        outcome = try_mutant(self.tree, self.mutant, reach, 100.0, self.runner({}), lambda: 0.0)
        self.assertEqual(Outcome(self.mutant, SURVIVED, ("tests/fast.py", "tests/slow.py"), (2, 0)), outcome)
        # tests/slow.py names tests only for line 1, so line 2's mutant runs the whole of it.
        self.assertEqual([("a", "b"), ()], self.tests)

    def test_a_table_mutant_runs_only_the_tests_that_read_the_table_and_skips_a_suite_that_only_imported_it(
        self,
    ) -> None:
        table = Mutant("tools/calc.py", 1, "x", "y", Change(0, 0, "TABLE = 9\n"), True, frozenset({2}))
        reach = {
            "tests/imports.py": Reach(1.0, {"tools/calc.py": frozenset({1})}),
            "tests/reads.py": Reach(
                30.0, {"tools/calc.py": frozenset({1, 2})}, {"tools/calc.py": {2: frozenset({"r"})}}
            ),
        }
        outcome = try_mutant(self.tree, table, reach, 100.0, self.runner({}), lambda: 0.0)
        self.assertEqual(Outcome(table, SURVIVED, ("tests/reads.py",), (1,)), outcome)
        self.assertEqual([("r",)], self.tests)

    def test_a_mutant_no_suite_executed_is_not_reached_and_runs_nothing(self) -> None:
        unreached = Mutant("tools/calc.py", 7, "x", "y", Change(0, 0, "z"))
        self.assertEqual(
            Outcome(unreached, NOT_REACHED),
            try_mutant(self.tree, unreached, self.reach, 100.0, self.runner({}), lambda: 0.0),
        )
        self.assertEqual([], self.calls)

    def test_the_log_names_each_mutant_a_suite_ran_against_and_each_no_suite_reached(self) -> None:
        unreached = Mutant("tools/calc.py", 7, "x = 1", "x = 2", Change(0, 0, "z"))
        left = Mutant("tools/calc.py", 9, "y = 1", "y = 2", Change(0, 0, "w"))
        output = FlushRecorder()
        with contextlib.redirect_stdout(output):
            outcomes = try_mutants(
                Workers([self.tree], lambda: 0.0),
                [self.mutant, unreached],
                self.reach,
                100.0,
                self.runner({"tests/fast.py": KILLED}),
            )
            try_mutants(Workers([self.tree], lambda: 200.0), [left], self.reach, 100.0, self.runner({}))
        self.assertEqual([KILLED, NOT_REACHED], [outcome.status for outcome in outcomes])
        # A mutant the deadline left untested ran against nothing and reached nothing to log.
        killed = "killed      tools/calc.py:2 return a + b -> return a - b\n"
        unreached_line = "not reached tools/calc.py:7 x = 1 -> x = 2\n"
        self.assertEqual(killed + unreached_line, output.getvalue())
        # Each line reaches the live log as its mutant finishes, not when the run ends.
        self.assertEqual([killed, killed + unreached_line], output.flushed)

    def test_the_deadline_leaves_a_mutant_not_run_and_the_module_put_back_even_when_a_suite_raises(self) -> None:
        times = iter([0.0, 200.0])
        outcome = try_mutant(self.tree, self.mutant, self.reach, 100.0, self.runner({}), lambda: next(times))
        self.assertEqual(Outcome(self.mutant, NOT_RUN, ("tests/fast.py",), (0,)), outcome)

        def broken(tree: Path, suite: str, timeout: float, tests: Sequence[str]) -> str:
            raise OSError("the suite could not start")

        with self.assertRaises(OSError):
            try_mutant(self.tree, self.mutant, self.reach, 100.0, broken, lambda: 0.0)
        self.assertEqual(self.original, (self.tree / "tools" / "calc.py").read_bytes())


TABLE_MODULE = '''"""A table only a function reads."""

import re

TABLE = {"a": 1, "b": 2}
PATTERN = re.compile(r"x{1,3}")
BOUND = (1, 2)


def lookup(key):
    if key in TABLE:
        return TABLE[key]
    return None


def matches(text):
    return PATTERN.fullmatch(text) is not None


def bounded(value, limits=BOUND):
    return limits[0] <= value


def scale(a):
    return a * 2
'''


NESTED_MODULE = """import functools

TABLE: dict[str, int] = {
    "a": 1,
    "b": 2,
}


def outer():
    def inner():
        return 0

    return TABLE["a"] + inner()


def keyed():
    return sorted([0], key=lambda v: TABLE["b"])


@functools.lru_cache(maxsize=3)
def cached():
    return 4
"""


def table_mutants(source: str, lines: frozenset[int], elsewhere: bool = False) -> list[Mutant]:
    return module_mutants("tools/table.py", source, lines, line_generator, lambda name: elsewhere)


class ImportTimeFixtures(unittest.TestCase):
    """A mutant of a module-level assignment: which lines read what it binds, and when it runs every reaching suite
    whole, as it did before."""

    def test_a_table_only_functions_read_names_its_reading_lines_and_a_function_line_runs_no_reader_analysis(
        self,
    ) -> None:
        mutants = {mutant.line: mutant for mutant in table_mutants(TABLE_MODULE, frozenset({5, 6, 25}))}
        self.assertEqual((True, frozenset({11, 12})), (mutants[5].at_import, mutants[5].readers))
        self.assertEqual((True, frozenset({17})), (mutants[6].at_import, mutants[6].readers))
        self.assertEqual((False, None), (mutants[25].at_import, mutants[25].readers))

    def test_a_name_read_at_import_or_named_in_another_file_or_by_default_runs_the_whole_suite(self) -> None:
        # BOUND is read by a default, which runs at import.
        self.assertIsNone(table_mutants(TABLE_MODULE, frozenset({7}))[0].readers)
        self.assertIsNone(table_mutants(TABLE_MODULE, frozenset({5}), elsewhere=True)[0].readers)
        default = module_mutants("tools/table.py", TABLE_MODULE, frozenset({5}), line_generator)
        self.assertEqual((True, None), (default[0].at_import, default[0].readers))
        read_at_import = TABLE_MODULE + "\nKEYS = sorted(TABLE)\n"
        self.assertIsNone(table_mutants(read_at_import, frozenset({5}))[0].readers)

    def test_a_name_reached_as_an_attribute_a_global_a_parameter_or_a_string_runs_the_whole_suite(self) -> None:
        for extra in (
            "\n\ndef reflect():\n    return globals()['TABLE']\n",
            "\n\ndef attribute(module):\n    return module.TABLE\n",
            "\n\ndef rebind():\n    global TABLE\n    TABLE = {}\n",
            "\n\ndef shadow(TABLE):\n    return 1\n",
        ):
            with self.subTest(extra=extra):
                self.assertIsNone(table_mutants(TABLE_MODULE + extra, frozenset({5}))[0].readers)
        # The module's docstring naming the table is no reader.
        documented = TABLE_MODULE.replace("A table only", "TABLE is a table only")
        self.assertEqual(frozenset({11, 12}), table_mutants(documented, frozenset({5}))[0].readers)

    def test_an_assignment_that_stores_into_an_object_or_a_statement_that_binds_nothing_runs_the_whole_suite(
        self,
    ) -> None:
        source = "import os\n\nos.environ['X'] = '1'\nprint(2)\nA, B = 3, 4\n\n\ndef f():\n    return A + B\n"
        mutants = {mutant.line: mutant for mutant in table_mutants(source, frozenset({3, 4, 5}))}
        self.assertEqual((True, None), (mutants[3].at_import, mutants[3].readers))
        self.assertEqual((True, None), (mutants[4].at_import, mutants[4].readers))
        self.assertEqual(frozenset({9}), mutants[5].readers)

    def test_a_functions_body_runs_from_its_first_statement_to_the_end_of_its_last_however_many_lines_it_takes(
        self,
    ) -> None:
        source = "def f():\n    a = 1\n    b = 2\n    return (\n        a + b\n    )\n\n\nX = 1\n"
        self.assertEqual(frozenset(range(2, 7)), mutation_gate.function_body_lines(ast.parse(source)))

    def test_a_multi_line_annotated_table_read_after_a_nested_function_and_in_a_lambda_names_its_readers(self) -> None:
        mutants = {mutant.line: mutant for mutant in table_mutants(NESTED_MODULE, frozenset({4, 5, 20, 22}))}
        # Lines 4 and 5 continue the annotated assignment on line 3.
        self.assertEqual((True, frozenset({13, 17})), (mutants[4].at_import, mutants[4].readers))
        self.assertEqual(frozenset({13, 17}), mutants[5].readers)
        # A decorator's line lies between the module's statements, and a function's body runs when it is called.
        self.assertEqual((True, None), (mutants[20].at_import, mutants[20].readers))
        self.assertEqual((False, None), (mutants[22].at_import, mutants[22].readers))

    def test_a_name_read_in_a_decorator_or_a_return_annotation_is_read_at_import(self) -> None:
        for reader in ("@functools.lru_cache(maxsize=len(TABLE))\ndef f():\n", "def f() -> type(TABLE):\n"):
            with self.subTest(reader=reader):
                source = f'import functools\n\nTABLE = {{"a": 1}}\n\n\n{reader}    return 2\n'
                self.assertIsNone(table_mutants(source, frozenset({3}))[0].readers)

    def test_any_of_the_names_an_assignment_binds_named_in_a_string_runs_the_whole_suite(self) -> None:
        source = 'A, B = 1, 2\n\n\ndef f():\n    return globals()["A"] + B\n'
        self.assertIsNone(table_mutants(source, frozenset({1}))[0].readers)

    def test_other_sources_are_every_python_file_but_the_module_in_path_order_each_byte_decoded_or_replaced(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            tree = Path(temporary)
            for name, content in (
                ("tools/m.py", b"NAME\n"),
                ("tools/a.py", b"X\n"),
                ("tests/b.py", "Y é\n".encode()),
                ("tools/c.py", b"\xff\n"),
                ("README.md", b"Z\n"),
            ):
                (tree / name).parent.mkdir(parents=True, exist_ok=True)
                (tree / name).write_bytes(content)
            self.assertEqual("Y é\n\nX\n\n�\n", mutation_gate.other_sources(tree, "tools/m.py"))

    def test_selection_reads_the_other_files_of_the_worktree_for_the_names_a_table_binds(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            tree = Path(temporary)
            (tree / "tools").mkdir()
            (tree / "tools" / "table.py").write_text(TABLE_MODULE, encoding="utf-8")
            (tree / "tools" / "other.py").write_text("UNRELATED = 1\n", encoding="utf-8")
            git = mock.create_autospec(GitClient, instance=True)
            git.output.return_value = "@@ -0,0 +5 @@\n"
            gate = Gate(tree, "main", 1, 1, git, line_generator)
            self.assertEqual(frozenset({11, 12}), gate.select(tree, ["tools/table.py"])["tools/table.py"][1][0].readers)
            (tree / "tools" / "other.py").write_text("from table import TABLE\n", encoding="utf-8")
            self.assertIsNone(gate.select(tree, ["tools/table.py"])["tools/table.py"][1][0].readers)

    def test_a_name_is_named_in_a_text_only_as_a_whole_word(self) -> None:
        self.assertTrue(named_in("from table import TABLE\n", "TABLE"))
        self.assertFalse(named_in("TABLES = 1\nMY_TABLE = 2\n", "TABLE"))

    def test_a_mutant_with_readers_runs_the_tests_that_read_the_name_and_leaves_out_a_suite_that_read_none(
        self,
    ) -> None:
        table = Mutant("tools/table.py", 5, "x", "y", Change(0, 0, "z"), True, frozenset({12, 13}))
        reads = Reach(
            30.0,
            {"tools/table.py": frozenset({5, 12, 13})},
            {"tools/table.py": {12: frozenset({"t::a"}), 13: frozenset({"t::b"})}},
        )
        imports = Reach(1.0, {"tools/table.py": frozenset({5})})
        self.assertEqual(["t::a", "t::b"], suite_selection(table, reads))
        self.assertIsNone(suite_selection(table, imports))
        self.assertEqual(
            [("tests/reads.py", ["t::a", "t::b"])],
            suite_plan(table, {"tests/reads.py": reads, "tests/imports.py": imports}),
        )

    def test_a_reader_run_outside_a_test_function_or_no_reader_run_at_all_runs_every_suite_whole(self) -> None:
        table = Mutant("tools/table.py", 5, "x", "y", Change(0, 0, "z"), True, frozenset({12, 13}))
        in_a_process = Reach(
            30.0, {"tools/table.py": frozenset({5, 12, 13})}, {"tools/table.py": {12: frozenset({"t::a"})}}
        )
        self.assertEqual([], suite_selection(table, in_a_process))
        imports = Reach(1.0, {"tools/table.py": frozenset({5})})
        self.assertEqual(
            [("tests/fast.py", []), ("tests/slow.py", [])],
            suite_plan(table, {"tests/slow.py": Reach(9.0, imports.lines), "tests/fast.py": imports}),
        )
        # A mutant without readers keeps the selection by its own line.
        plain = Mutant("tools/table.py", 12, "x", "y", Change(0, 0, "z"))
        self.assertEqual(["t::a"], suite_selection(plain, in_a_process))
        self.assertEqual([], suite_selection(plain, imports))


REPOSITORY = Path(__file__).resolve().parents[2]
SANCTIONED_MODULE = """\"\"\"A module with a sanction table.\"\"\"

FSOPS_ALLOWED = {
    "write_1": "a throwaway file",
}
LIMIT = 3


def scale(a):
    return a * 2
"""
POLICY = """FSOPS_ALLOWANCE = "FSOPS_ALLOWED"
OTHER = "UNREAD_ALLOWED"
"""


def policy_tree(root: Path) -> None:
    """A tree holding SANCTIONED_MODULE, a policy that reads FSOPS_ALLOWED, and a suite and a name that read nothing."""
    (root / "tools").mkdir()
    (root / "tools" / "table.py").write_text(SANCTIONED_MODULE, encoding="utf-8")
    (root / "tests" / "validation").mkdir(parents=True)
    (root / "tests" / "validation" / "policy.py").write_text(POLICY, encoding="utf-8")
    (root / "tests" / "validation" / "a_test.py").write_text('SUITE_ALLOWANCE = "SUITE_ALLOWED"\n', encoding="utf-8")


class SanctionTableFixtures(unittest.TestCase):
    """A sanction table is held by the validation policy that reads it, never by the module's suites, so its lines make
    no mutant, and every other changed line keeps its mutants."""

    def test_a_table_line_makes_no_mutant_and_an_ordinary_line_beside_it_still_does(self) -> None:
        found = module_mutants("tools/table.py", SANCTIONED_MODULE, frozenset({4, 6, 10}), line_generator)
        self.assertEqual([(6, "LIMIT = 9"), (10, "return a * 9")], [(item.line, item.after) for item in found])
        # Under any other name the same table is an ordinary assignment, and is mutated.
        plain = SANCTIONED_MODULE.replace("FSOPS_ALLOWED", "FSOPS_TABLE")
        mutated = module_mutants("tools/table.py", plain, frozenset({4, 6, 10}), line_generator)
        self.assertEqual([4, 6, 10], [item.line for item in mutated])

    def test_a_sanction_table_is_one_name_ending_in_allowed_bound_at_module_level(self) -> None:
        source = "A_ALLOWED = {}\nB_ALLOWED: dict[str, str] = {}\nC_ALLOWED, D = {}, 1\nALLOWED = 1\nimport os\n"
        names = [sanction_table(statement) for statement in ast.parse(source).body]
        self.assertEqual(["A_ALLOWED", "B_ALLOWED", None, None, None], names)
        self.assertIsNone(sanction_table(None))
        tree = ast.parse(SANCTIONED_MODULE)
        self.assertEqual(["FSOPS_ALLOWED"], changed_tables(tree, frozenset({5, 10})))
        # A table's first and last lines are its own.
        self.assertEqual(["FSOPS_ALLOWED"], changed_tables(tree, frozenset({3})))
        self.assertEqual(["FSOPS_ALLOWED"], changed_tables(tree, frozenset({5})))
        self.assertEqual([], changed_tables(tree, frozenset({2, 6, 10})))

    def test_a_policy_reads_the_table_it_names_under_a_name_ending_in_allowance_and_a_suite_reads_none(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            policy_tree(Path(temporary))
            self.assertEqual({"FSOPS_ALLOWED": "tests/validation/policy.py"}, policy_tables(Path(temporary)))

    def test_each_unread_table_is_named_and_a_read_one_is_no_problem(self) -> None:
        policies = {"FSOPS_ALLOWED": "tests/validation/policy.py"}
        self.assertIsNone(mutation_gate.unread_tables("tools/t.py", ["FSOPS_ALLOWED"], policies))
        problem = mutation_gate.unread_tables("tools/t.py", ["A_ALLOWED", "FSOPS_ALLOWED", "B_ALLOWED"], policies)
        self.assertEqual(
            "tools/t.py changes A_ALLOWED, B_ALLOWED, which no validation policy under tests/validation reads, so the "
            "gate would leave it unchecked: add the policy that reads it, or rename the table so its name does not "
            "end in _ALLOWED",
            problem,
        )

    def test_the_repositorys_policies_read_the_tables_their_rules_name(self) -> None:
        found = policy_tables(REPOSITORY)
        self.assertEqual("tests/validation/fsops_platform.py", found["FSOPS_ALLOWED"])
        self.assertEqual("tests/validation/fsops_platform.py", found["PLATFORM_ALLOWED"])
        self.assertEqual("tests/validation/skill_scripts.py", found["COMMANDS_ALLOWED"])
        self.assertEqual("tests/validation/duplication.py", found["DUPLICATION_ALLOWED"])
        self.assertEqual("tests/validation/kinds_table.py", found["KINDS_ALLOWED"])

    def test_selection_names_each_changed_table_with_its_policy_and_refuses_one_no_policy_reads(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            tree = Path(temporary)
            policy_tree(tree)
            git = mock.create_autospec(GitClient, instance=True)
            git.output.return_value = "@@ -0,0 +4 @@\n@@ -0,0 +10 @@\n"
            gate = Gate(tree, "main", 1, 1, git, line_generator)
            lines, found, tables, checks = gate.select(tree, ["tools/table.py"])["tools/table.py"]
            self.assertEqual((2, [10], ()), (lines, [item.line for item in found], checks))
            self.assertEqual((("FSOPS_ALLOWED", "tests/validation/policy.py"),), tables)
            unread = SANCTIONED_MODULE.replace("FSOPS_ALLOWED", "UNREAD_ALLOWED")
            (tree / "tools" / "table.py").write_text(unread, encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "tools/table.py changes UNREAD_ALLOWED, which no validation"):
                gate.select(tree, ["tools/table.py"])


OWN_CHECKS_MODULE = """import unittest
from unittest import TestCase


def rule_problems(tree):
    return [name for name in tree if name == "x"]


class RulePolicies(unittest.TestCase):
    LIMIT = 3

    def test_the_rule_holds(self):
        self.assertEqual([], rule_problems("tree"))

    def helper(self):
        return 4

    @unittest.skip("a reason")
    def test_the_other_rule_holds(self):
        self.assertEqual([], rule_problems("other"))


class BuiltPolicies(TestCase):
    def test_a_suite_builds_this_one(self):
        self.assertEqual([], rule_problems("built"))


class GivenPolicies(PullRequestChecks):
    def test_the_pull_request_is_given(self):
        self.assertEqual([], rule_problems("given"))
"""
# Another file constructs one class and names the other in a string alone, which runs nothing.
BUILDS_A_CHECK = (
    'check = rules.BuiltPolicies("test_a_suite_builds_this_one")\nNAMED = "RulePolicies.test_the_rule_holds"\n'
)


class OwnCheckFixtures(unittest.TestCase):
    """A policy's own check that no suite constructs makes no mutant, since only validation runs it, and every other
    changed line of the policy keeps its mutants."""

    MODULE = "tests/validation/rules.py"

    def test_a_policys_own_checks_are_the_test_methods_of_a_test_case_no_other_file_constructs(self) -> None:
        tree = ast.parse(OWN_CHECKS_MODULE)
        rule = {
            "RulePolicies.test_the_rule_holds": range(13, 14),
            "RulePolicies.test_the_other_rule_holds": range(20, 21),
        }
        self.assertEqual(rule, mutation_gate.own_checks(self.MODULE, tree, BUILDS_A_CHECK))
        built = {"BuiltPolicies.test_a_suite_builds_this_one": range(25, 26)}
        self.assertEqual({**rule, **built}, mutation_gate.own_checks(self.MODULE, tree, ""))
        # Only a policy holds checks validation runs: the same class elsewhere is an ordinary one.
        self.assertEqual({}, mutation_gate.own_checks("tools/rules.py", tree, ""))
        self.assertEqual({}, mutation_gate.own_checks("tests/run_validation.py", tree, ""))

    def test_a_check_line_makes_no_mutant_is_named_and_leaves_every_other_changed_line_its_own(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            tree = Path(temporary)
            (tree / "tests" / "validation").mkdir(parents=True)
            (tree / self.MODULE).write_text(OWN_CHECKS_MODULE, encoding="utf-8")
            (tree / "tests" / "validation" / "test_rules.py").write_text(BUILDS_A_CHECK, encoding="utf-8")
            git = mock.create_autospec(GitClient, instance=True)
            # The rule, the class's attribute, a check's `def` line and its body, the helper, and the checks a suite
            # builds or is given.
            git.output.return_value = "".join(f"@@ -0,0 +{line} @@\n" for line in (6, 10, 12, 13, 16, 25, 30))
            gate = Gate(tree, "main", 1, 1, git, every_line_generator)
            lines, found, tables, checks = gate.select(tree, [self.MODULE])[self.MODULE]
            self.assertEqual((7, [6, 10, 12, 16, 25, 30], ()), (lines, [item.line for item in found], tables))
            self.assertEqual(("RulePolicies.test_the_rule_holds",), checks)

    def test_the_repositorys_own_checks_are_left_out_but_for_one_a_suite_constructs(self) -> None:
        def checks(module: str) -> set[str]:
            tree = ast.parse((REPOSITORY / module).read_text(encoding="utf-8"))
            others = mutation_gate.other_sources(REPOSITORY, module)
            return {name.partition(".")[0] for name in mutation_gate.own_checks(module, tree, others)}

        self.assertEqual({"SkillLayoutPolicies"}, checks("tests/validation/skill_layout.py"))
        self.assertEqual(set(), checks("tests/validation/job_selection.py"))
        self.assertEqual(set(), checks("tests/validation/pull_request_body.py"))


def test_the_cap_gives_the_reach_pass_half_of_the_run() -> None:
    assert mutation_gate.run_deadline(100.0, 40) == 100.0 + 40 * 60
    assert mutation_gate.reach_deadline(100.0, 100.0 + 40 * 60) == 100.0 + 20 * 60


def test_the_queue_takes_one_mutant_from_each_module_in_turn() -> None:
    first = [mutant(1, "tools/a.py"), mutant(2, "tools/a.py"), mutant(3, "tools/a.py")]
    second = [mutant(7, "tools/b.py")]
    assert [first[0], second[0], first[1], first[2]] == queue_order([first, [], second])


def linux_module(module: str, outcomes: list[Outcome], lines: int) -> ModuleReport:
    """A module the Linux leg alone ran, or, with no outcomes, one no leg ran."""
    return ModuleReport(module, lines, (), {LINUX_LEG: outcomes} if outcomes else {})


class SummaryFixtures(unittest.TestCase):
    def report(self, outcomes: list[Outcome], lines: int = 12) -> Report:
        leg = LegRun(
            LINUX_LEG,
            40,
            600.0,
            4,
            {"tools/calc.py": outcomes},
            {"tests/broken.py": "failed unmutated with exit code 1"},
            ["tests/late.py"],
        )
        return Report("origin/main", "3.8.0", [linux_module("tools/calc.py", outcomes, lines)], [leg])

    def test_the_kill_ratio_counts_timeouts_as_killed_and_leaves_out_what_was_not_tested(self) -> None:
        found = {KILLED: 6, TIMED_OUT: 1, SURVIVED: 3, NOT_REACHED: 4, NOT_RUN: 2}
        self.assertEqual("70% (7 of 10)", kill_ratio(found))
        self.assertEqual("none tested", kill_ratio(dict.fromkeys(found, 0) | {NOT_REACHED: 3}))

    def test_the_summary_tables_each_module_and_names_each_survivor_by_line_mutation_and_suites(self) -> None:
        survivor = Outcome(mutant(4), SURVIVED, ("tests/fast.py", "tests/slow.py"))
        outcomes = [Outcome(mutant(1), KILLED, ("tests/fast.py",)), survivor, Outcome(mutant(9), NOT_REACHED)]
        report = self.report(outcomes)
        report.legs[0].unmeasured_suites.append("tests/later.py")
        text = summary(report)
        self.assertIn("| `tools/calc.py` | Linux | 12 | 3 | 1 | 0 | 0 | 1 | 1 | 0 | 0 | 50% (1 of 2) |", text)
        self.assertIn("### `tools/calc.py`: 1 surviving mutant\n", text)
        self.assertIn("- Line 4: `line 4` became `mutated 4`; passed `tests/fast.py`, `tests/slow.py` on Linux\n", text)
        self.assertIn("mutants made by mutmut 3.8.0 on the lines the pull request changed", text)
        self.assertNotIn("mutmut made no mutant", text)
        self.assertIn(
            "\n- On Linux, 4 workers ran for 10 of its 40 minutes; a mutant ran against the suites that executed its "
            "statement unmutated, fastest first, until one failed.\n"
            "- The Linux leg runs every module's mutants, and the Windows leg those of each module that is or imports "
            "`deployer/platform_support.py`, `atomic_file`, `ctypes_bindings`, `device_names`, `executable_locator`, "
            "`file_lock`, `job_tree`, `link_probe`, `path_keys`, `pdf_tool`, `private_folder`, `process_identity`, or "
            "`refusing_rename`, holds a "
            "`PLATFORM_ALLOWED` table, or reads a platform name in any expression, such as `sys.platform`, `msvcrt`, "
            "`creationflags`, or `os.altsep`; a mutant either leg killed counts as killed.\n\n"
            "| Module | Legs | Changed lines | Mutants | Killed | Timed out | Timed out unconfirmed | Survived "
            "| Not reached | Not run | Errored | Kill ratio |\n|---|---|---|---|---|---|---|---|---|---|---|---|\n",
            text,
        )
        self.assertIn(
            "\n\n`tests/broken.py` failed unmutated with exit code 1 on Linux, so no mutant ran against it there.\n",
            text,
        )
        self.assertIn(
            "\n\nThe cap left these suites' reach unmeasured on Linux, so no mutant ran against them there: "
            "`tests/late.py`, `tests/later.py`.\n",
            text,
        )
        self.assertNotIn("killed on one leg alone", text)
        self.assertNotIn("cut", text.split("Kill ratio")[1].split("###")[0].replace("unmutated", ""))

    def test_the_summary_names_each_mutant_not_reached_by_line_and_mutation_under_its_module(self) -> None:
        outcomes = [
            Outcome(mutant(1), KILLED, ("t",)),
            Outcome(mutant(3), SURVIVED, ("t",)),
            Outcome(Mutant("tools/calc.py", 5, "`a`", "b", Change(0, 0, "s")), NOT_REACHED),
            Outcome(mutant(9), NOT_REACHED),
        ]
        report = self.report(outcomes)
        report.modules.append(linux_module("tools/other.py", [Outcome(mutant(2, "tools/other.py"), NOT_REACHED)], 1))
        text = summary(report)
        # The report's leg left one suite's reach unmeasured, and another failed unmutated, so has no reach either.
        unmeasured = "no measured suite executed its statement; not measured: 2 suites on Linux"
        self.assertTrue(
            text.endswith(
                "### `tools/calc.py`: 1 surviving mutant\n\n"
                "- Line 3: `line 3` became `mutated 3`; passed `t` on Linux\n\n"
                "### `tools/calc.py`: 2 mutants not reached\n\n"
                f"- Line 5: `` `a` `` became `b`; {unmeasured}\n"
                f"- Line 9: `line 9` became `mutated 9`; {unmeasured}\n\n"
                "### `tools/other.py`: 1 mutant not reached\n\n"
                f"- Line 2: `line 2` became `mutated 2`; {unmeasured}\n"
            ),
            text,
        )
        self.assertNotIn("not reached\n", summary(self.report([Outcome(mutant(1), KILLED, ("t",))])))

    def test_a_not_reached_mutant_is_said_to_run_in_no_suite_only_where_every_suite_was_measured(self) -> None:
        claim = "- Line 9: `line 9` became `mutated 9`; no suite executed its statement\n"
        partial = "- Line 9: `line 9` became `mutated 9`; no measured suite executed its statement; not measured: "
        for failed, unmeasured, said in (
            ({}, [], claim),
            ({}, ["tests/late.py"], partial + "1 suite on Linux\n"),
            ({"tests/broken.py": "failed"}, [], partial + "1 suite on Linux\n"),
        ):
            with self.subTest(failed=failed, unmeasured=unmeasured):
                report = self.report([Outcome(mutant(9), NOT_REACHED)])
                report.legs[0].failed_suites = failed
                report.legs[0].unmeasured_suites = unmeasured
                self.assertIn(said, summary(report))

    def test_a_not_reached_mutants_line_counts_the_unmeasured_suites_of_each_leg_that_ran_it(self) -> None:
        unreached = Outcome(mutant(9), NOT_REACHED)
        report = self.report([unreached])
        report.modules[0].legs[WINDOWS_LEG] = [unreached]
        windows = LegRun(WINDOWS_LEG, 40, 1.0, 4, {"tools/calc.py": [unreached]}, {}, ["tests/late.py"])
        report.legs.append(windows)
        line = "- Line 9: `line 9` became `mutated 9`; no measured suite executed its statement; not measured: "
        self.assertIn(line + "2 suites on Linux, 1 suite on Windows\n", summary(report))
        # A leg that did not run the module's mutants says nothing of them, whatever it left unmeasured.
        del report.modules[0].legs[WINDOWS_LEG]
        self.assertIn(line + "2 suites on Linux\n", summary(report))

    def test_a_local_run_that_measured_every_suite_lets_a_not_reached_line_say_no_suite_ran_it(self) -> None:
        unreached = Outcome(mutant(9), NOT_REACHED)
        report = self.report([unreached])
        report.legs[0].local = mutation_gate.LocalRun(
            40, 60.0, 4, {"tools/calc.py": [0]}, {}, [], {"tools/calc.py": [unreached]}
        )
        self.assertIn("`mutated 9`; no suite executed its statement\n", summary(report))

    def test_a_survivor_names_how_many_of_a_suites_tests_it_ran_against_when_not_all_of_them(self) -> None:
        survivor = Outcome(mutant(4), SURVIVED, ("tests/fast.py", "tests/slow.py", "tests/one.py"), (3, 0, 1))
        text = summary(self.report([survivor]))
        self.assertIn(
            "- Line 4: `line 4` became `mutated 4`; passed `tests/fast.py` (3 tests that ran the line), "
            "`tests/slow.py`, `tests/one.py` (1 test that ran the line) on Linux",
            text,
        )

    def test_every_outcome_is_counted_and_survivors_are_counted_and_marked_one_by_one(self) -> None:
        outcomes = [
            Outcome(mutant(1), KILLED, ("t",)),
            Outcome(mutant(2), KILLED, ("t",)),
            Outcome(mutant(3), SURVIVED, ("t",)),
            Outcome(mutant(5), SURVIVED, ("t",)),
        ]
        self.assertEqual(
            {KILLED: 2, TIMED_OUT: 0, UNCONFIRMED: 0, SURVIVED: 2, NOT_REACHED: 0, NOT_RUN: 0, ERRORED: 0},
            counts(outcomes),
        )
        text = summary(self.report(outcomes))
        self.assertIn("### `tools/calc.py`: 2 surviving mutants", text)
        self.assertIn("- Line 3: `line 3` became `mutated 3`; passed `t` on Linux", text)
        self.assertIn("- Line 5: `line 5` became `mutated 5`; passed `t` on Linux", text)

    def test_a_changed_module_with_no_mutant_is_named_and_never_left_silent(self) -> None:
        text = summary(self.report([], lines=3))
        self.assertIn("| `tools/calc.py` | none | 3 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | none tested |", text)
        self.assertIn(
            "\n`tools/calc.py`: mutmut made no mutant on the 3 lines this pull request changed, so none ran.\n", text
        )
        one = summary(self.report([], lines=1))
        self.assertIn("mutmut made no mutant on the 1 line this pull request changed, so none ran.", one)
        deleted = summary(self.report([], lines=0))
        self.assertIn(
            "`tools/calc.py` keeps no line this pull request added or changed, so it has nothing to mutate.", deleted
        )

    def test_a_policys_own_check_left_unmutated_is_named_in_place_of_an_empty_selection(self) -> None:
        report = self.report([])
        report.modules[0].checks = ("RulePolicies.test_the_rule_holds", "RulePolicies.test_the_other_rule_holds")
        text = summary(report)
        self.assertIn(
            "|\n\n`tools/calc.py`: the changed lines of its own checks made no mutant, since validation runs each on "
            "the repository and no suite does: `RulePolicies.test_the_rule_holds`, "
            "`RulePolicies.test_the_other_rule_holds`.\n",
            text,
        )
        self.assertNotIn("mutmut made no mutant", text)
        # A module that changed a table and a check names both.
        report.modules[0].tables = (("FSOPS_ALLOWED", "tests/validation/fsops_platform.py"),)
        both = summary(report)
        self.assertIn("its sanction tables made no mutant", both)
        self.assertIn("its own checks made no mutant", both)
        self.assertEqual((), ModuleReport("tools/calc.py", 0).checks)

    def test_a_skipped_sanction_table_is_named_with_its_policy_in_place_of_an_empty_selection(self) -> None:
        report = self.report([])
        report.modules[0].tables = (
            ("FSOPS_ALLOWED", "tests/validation/fsops_platform.py"),
            ("KINDS_ALLOWED", "tests/validation/kinds_table.py"),
        )
        text = summary(report)
        # The table's line is added after the module table, never in place of the summary.
        self.assertTrue(text.startswith("## Mutation gate\n"), text)
        self.assertIn(
            "|\n\n`tools/calc.py`: the changed lines of its sanction tables made no mutant, since the validation "
            "policy that reads each holds it, not the module's suites: `FSOPS_ALLOWED` "
            "(`tests/validation/fsops_platform.py`), `KINDS_ALLOWED` (`tests/validation/kinds_table.py`).\n",
            text,
        )
        self.assertNotIn("mutmut made no mutant", text)
        # A module report built without tables holds an empty tuple of them, never None.
        self.assertEqual((), ModuleReport("tools/calc.py", 0).tables)
        # ...and no leg, so no outcome.
        self.assertEqual([], ModuleReport("tools/calc.py", 0).outcomes)

    def test_the_summary_says_when_the_cap_cut_a_module_short(self) -> None:
        text = summary(self.report([Outcome(mutant(1), KILLED, ("t",)), Outcome(mutant(2), NOT_RUN)]))
        self.assertIn("\n\nThe cap cut `tools/calc.py` short on Linux: 1 mutants did not run.\n", text)

    def test_a_run_the_cap_cut_short_says_so_on_its_first_line_naming_each_module_and_its_counts(self) -> None:
        table = Mutant("tools/calc.py", 3, "a", "b", Change(0, 0, "c"), True)
        outcomes = [Outcome(mutant(1), KILLED, ("t",)), Outcome(mutant(2), NOT_RUN), Outcome(table, NOT_RUN)]
        report = self.report(outcomes)
        report.modules.append(linux_module("tools/other.py", [Outcome(mutant(4, "tools/other.py"), NOT_RUN)], 1))
        first = summary(report).splitlines()[0]
        self.assertEqual(
            "**Unfinished, so not a verdict:** a leg's cap cut the run short: 2 of the 3 mutants of `tools/calc.py` "
            "did not run on Linux (1 on lines that run at import); 1 of the 1 mutants of `tools/other.py` did not run "
            "on Linux. Split the pull request, or move its module-level tables into the functions that use them, "
            "until it finishes.",
            first,
        )
        # The suite whose reach was not measured leaves no verdict open beside a mutant killed or not run.
        self.assertIn("`tests/late.py`. No mutant it ran survived or went unreached", summary(report))
        self.assertEqual(["", "## Mutation gate"], summary(report).splitlines()[1:3])

    def test_a_reach_the_cap_left_unmeasured_leaves_the_run_unfinished_while_a_mutant_it_ran_is_open(self) -> None:
        for status in (SURVIVED, NOT_REACHED):
            with self.subTest(status=status):
                report = self.report([Outcome(mutant(1), KILLED, ("t",)), Outcome(mutant(2), status)])
                report.legs[0].unmeasured_suites.append("tests/later.py")
                report.legs[0].failed_suites.clear()
                self.assertEqual(
                    "**Unfinished, so not a verdict:** the reach of 2 suites was not measured on Linux, which leaves 1 "
                    "mutant that survived or no measured suite reached open there. Run the gate's `unrun` step on "
                    "each such leg's platform, which measures them there.",
                    unfinished_line(report),
                )
                self.assertNotIn("leave no verdict open", summary(report))

    def test_each_legs_open_suites_get_the_advice_of_the_run_that_left_them(self) -> None:
        # The Linux leg's are the CI run's own, and the Windows leg's a local run's, which stopped before its end.
        report = two_legs([Outcome(TEXTUAL, SURVIVED, ("t",))], [Outcome(TEXTUAL, SURVIVED, ("t",))])
        for leg in report.legs:
            leg.unmeasured_suites.append("tests/late.py")
            leg.failed_suites["tests/broken.py"] = "failed unmutated"
        (linux, windows) = sorted(report.legs, key=lambda leg: leg.name)
        windows.local = mutation_gate.LocalRun(
            5, 1.0, 1, {PATH_MODULE: [0]}, {"tests/here.py": "failed unmutated"}, ["tests/slow.py"], ended=False
        )
        line = str(unfinished_line(report))
        self.assertEqual((LINUX_LEG, WINDOWS_LEG), (linux.name, windows.name))
        self.assertIn(
            "was not measured on Linux, which leaves 1 mutant that survived or no measured suite reached open there. "
            "Run the gate's `unrun` step on each such leg's platform, which measures them there.",
            line,
        )
        self.assertIn(
            "was not measured in the local run on Windows, which leaves 1 mutant that survived or no measured suite "
            "reached open there. Run the `unrun` step again to resume the local run with a longer `--minutes`.",
            line,
        )
        self.assertIn("Fix what the log shows each suite failed on, then rerun the gate, or ", line)
        self.assertIn(", or run the gate's `unrun` step on each such leg's platform", line)
        self.assertIn(", or run the `unrun` step again to resume the local run", line)

    def test_two_legs_the_same_run_left_open_share_one_sentence_and_its_advice(self) -> None:
        report = two_legs([Outcome(TEXTUAL, SURVIVED, ("t",))], [Outcome(TEXTUAL, SURVIVED, ("t",))])
        for leg in report.legs:
            leg.unmeasured_suites[:] = ["tests/late.py"]
        left = "the reach of 1 suite was not measured on {}, which leaves 1 mutant that survived or no measured suite "
        self.assertEqual(
            f"**Unfinished, so not a verdict:** {left.format(LINUX_LEG)}reached open there; "
            f"{left.format(WINDOWS_LEG)}reached open there. Run the gate's `unrun` step on each such leg's platform, "
            "which measures them there.",
            unfinished_line(report),
        )

    def test_a_reach_the_cap_left_unmeasured_beside_only_killed_mutants_leaves_the_run_finished(self) -> None:
        report = self.report([Outcome(mutant(1), KILLED, ("t",)), Outcome(mutant(2), TIMED_OUT, ("t",))])
        report.legs[0].unmeasured_suites.append("tests/later.py")
        self.assertIsNone(unfinished_line(report))
        text = summary(report)
        self.assertEqual("## Mutation gate", text.splitlines()[0])
        self.assertIn(
            "\n\nThe cap left these suites' reach unmeasured on Linux, so no mutant ran against them there: "
            "`tests/late.py`, `tests/later.py`. No mutant it ran survived or went unreached, so they leave no verdict "
            "open.\n",
            text,
        )

    def test_a_suite_that_failed_unmutated_leaves_the_run_unfinished_while_a_mutant_it_ran_is_open(self) -> None:
        for status in (SURVIVED, NOT_REACHED):
            with self.subTest(status=status):
                report = self.report([Outcome(mutant(1), KILLED, ("t",)), Outcome(mutant(2), status)])
                report.legs[0].unmeasured_suites.clear()
                self.assertEqual(
                    "**Unfinished, so not a verdict:** A suite that failed unmutated ran against no mutant, so it "
                    "might have killed one that survived or that no measured suite reached: `tests/broken.py` on Linux "
                    "leaves 1 mutant that survived or no measured suite reached open. Fix what the log shows each "
                    "suite failed on, then rerun the gate, or run the gate's `unrun` step on each such leg's platform.",
                    unfinished_line(report),
                )
                self.assertIn(
                    "\n\n`tests/broken.py` failed unmutated with exit code 1 on Linux, so no mutant ran against it "
                    "there.\n",
                    summary(report),
                )

    def test_each_legs_suites_that_failed_unmutated_are_named_with_the_mutants_they_leave_open(self) -> None:
        report = two_legs([Outcome(TEXTUAL, SURVIVED, ("t",))], [Outcome(TEXTUAL, SURVIVED, ("t",))])
        legs = {leg.name: leg for leg in report.legs}
        legs[WINDOWS_LEG].failed_suites.update(dict.fromkeys(["tests/a.py", "tests/b.py"], "failed unmutated"))
        legs[LINUX_LEG].failed_suites["tests/c.py"] = "failed unmutated"
        parts = {
            WINDOWS_LEG: "`tests/a.py`, `tests/b.py` on Windows leave 1 mutant that survived or no measured suite "
            "reached open",
            LINUX_LEG: "`tests/c.py` on Linux leaves 1 mutant that survived or no measured suite reached open",
        }
        self.assertEqual(
            "**Unfinished, so not a verdict:** A suite that failed unmutated ran against no mutant, so it might have "
            "killed one that survived or that no measured suite reached: "
            f"{'; '.join(parts[leg.name] for leg in report.legs)}. "
            "Fix what the log shows each suite failed on, then rerun the gate, or run the gate's `unrun` step on each "
            "such leg's platform.",
            unfinished_line(report),
        )

    def test_a_suite_that_failed_unmutated_beside_only_killed_mutants_leaves_the_run_finished(self) -> None:
        report = self.report([Outcome(mutant(1), KILLED, ("t",)), Outcome(mutant(2), KILLED, ("t",))])
        report.legs[0].unmeasured_suites.clear()
        self.assertIsNone(unfinished_line(report))
        self.assertIn(
            "\n\n`tests/broken.py` failed unmutated with exit code 1 on Linux, so no mutant ran against it there. No "
            "mutant it ran survived or went unreached, so it leaves no verdict open.\n",
            summary(report),
        )

    def test_a_widely_imported_modules_windows_reach_cut_short_after_both_legs_killed_it_is_a_verdict(self) -> None:
        # Every mutant killed on both legs, while the Windows leg's cap left most suites' reach unmeasured.
        report = two_legs([Outcome(TEXTUAL, KILLED, ("t",))], [Outcome(TEXTUAL, KILLED, ("t",))])
        report.legs[1].unmeasured_suites.extend(["tests/a.py", "tests/b.py"])
        self.assertIsNone(unfinished_line(report))
        # A mutant Windows killed, which survived on Linux, is a verdict too; one that survived both legs is open.
        killed = two_legs([Outcome(TEXTUAL, SURVIVED, ("t",))], [Outcome(TEXTUAL, KILLED, ("t",))])
        killed.legs[0].unmeasured_suites.append("tests/a.py")
        self.assertIsNone(unfinished_line(killed))
        survived = two_legs([Outcome(TEXTUAL, SURVIVED, ("t",))], [Outcome(TEXTUAL, SURVIVED, ("t",))])
        survived.legs[1].unmeasured_suites.append("tests/a.py")
        self.assertIn(
            "the reach of 1 suite was not measured on Windows, which leaves 1 mutant that survived or no measured "
            "suite reached open there",
            str(unfinished_line(survived)),
        )
        unreached = Outcome(mutant(5, PATH_MODULE), NOT_REACHED)
        two = two_legs([Outcome(TEXTUAL, SURVIVED, ("t",)), unreached], [Outcome(TEXTUAL, SURVIVED, ("t",)), unreached])
        two.legs[1].unmeasured_suites.append("tests/a.py")
        self.assertIn(
            "on Windows, which leaves 2 mutants that survived or no measured suite reached open there",
            str(unfinished_line(two)),
        )
        # A leg's unmeasured suites leave open only the mutants of modules that leg ran.
        other = two_legs([Outcome(TEXTUAL, KILLED, ("t",))], [Outcome(TEXTUAL, KILLED, ("t",))])
        other.modules.append(linux_module("tools/calc.py", [Outcome(mutant(1), SURVIVED, ("t",))], 1))
        other.legs[1].unmeasured_suites.append("tests/a.py")
        self.assertIsNone(unfinished_line(other))

    def test_an_errored_mutant_leaves_the_run_unfinished_and_is_listed_with_its_suites(self) -> None:
        outcomes = [Outcome(mutant(1), KILLED, ("t",)), Outcome(mutant(4), ERRORED, ("tests/x.py",), (2,))]
        report = self.report(outcomes)
        report.legs[0].unmeasured_suites.clear()
        self.assertEqual(
            "**Unfinished, so not a verdict:** A suite ended with neither a pass nor a test failure, so it judged "
            "nothing: 1 of the 2 mutants of `tools/calc.py` errored on Linux. Rerun the gate, and fix what its log "
            "shows the suite stopped on.",
            unfinished_line(report),
        )
        text = summary(report)
        self.assertIn("| `tools/calc.py` | Linux | 12 | 2 | 1 | 0 | 0 | 0 | 0 | 0 | 1 | 100% (1 of 1) |", text)
        self.assertIn(
            "### `tools/calc.py`: 1 errored mutant, which no suite judged\n\n"
            "- Line 4: `line 4` became `mutated 4`; ran `tests/x.py` (2 tests that ran the line) on Linux\n",
            text,
        )

    def test_errored_mutants_of_two_modules_and_two_legs_beside_a_cut_are_each_named(self) -> None:
        calc = [
            Outcome(mutant(1), ERRORED, ("tests/x.py",)),
            Outcome(mutant(2), ERRORED, ("tests/x.py",)),
            Outcome(mutant(3), NOT_RUN),
        ]
        paths = [Outcome(mutant(5, PATH_MODULE), ERRORED, ("tests/y.py",))]
        windows = [Outcome(mutant(5, PATH_MODULE), ERRORED, ("tests/z.py",))]
        legs = [
            LegRun(LINUX_LEG, 40, 600.0, 4, {"tools/calc.py": calc, PATH_MODULE: paths}, {}, []),
            LegRun(WINDOWS_LEG, 40, 600.0, 4, {PATH_MODULE: windows}, {}, []),
        ]
        modules = [
            linux_module("tools/calc.py", calc, 3),
            ModuleReport(PATH_MODULE, 1, (), {LINUX_LEG: paths, WINDOWS_LEG: windows}),
        ]
        report = Report("origin/main", "3.8.0", modules, legs)
        self.assertEqual(
            "**Unfinished, so not a verdict:** a leg's cap cut the run short: 1 of the 3 mutants of `tools/calc.py` "
            "did not run on Linux. Split the pull request, or move its module-level tables into the functions that "
            "use them, until it finishes. A suite ended with neither a pass nor a test failure, so it judged nothing: "
            "2 of the 3 mutants of `tools/calc.py` errored on Linux; 1 of the 1 mutants of `tools/paths.py` errored "
            "on Linux and Windows. Rerun the gate, and fix what its log shows the suite stopped on.",
            unfinished_line(report),
        )
        text = summary(report)
        self.assertIn(
            "\n\n### `tools/calc.py`: 2 errored mutants, which no suite judged\n\n"
            "- Line 1: `line 1` became `mutated 1`; ran `tests/x.py` on Linux\n"
            "- Line 2: `line 2` became `mutated 2`; ran `tests/x.py` on Linux\n",
            text,
        )
        self.assertIn(
            "\n\n### `tools/paths.py`: 1 errored mutant, which no suite judged\n\n"
            "- Line 5: `line 5` became `mutated 5`; ran `tests/y.py` on Linux; `tests/z.py` on Windows\n",
            text,
        )

    def test_a_finished_run_opens_on_its_heading_with_no_unfinished_line(self) -> None:
        report = self.report([Outcome(mutant(1), KILLED, ("t",)), Outcome(mutant(2), NOT_REACHED)])
        # A suite unmeasured or failed unmutated beside the unreached mutant would hold it open.
        report.legs[0].unmeasured_suites.clear()
        report.legs[0].failed_suites.clear()
        self.assertIsNone(unfinished_line(report))
        self.assertEqual("## Mutation gate", summary(report).splitlines()[0])

    def test_a_survivor_with_readers_names_the_tests_that_ran_its_line_or_read_what_it_binds(self) -> None:
        table = Mutant("tools/calc.py", 4, "line 4", "mutated 4", Change(0, 0, "s"), True, frozenset({9}))
        text = summary(self.report([Outcome(table, SURVIVED, ("tests/fast.py",), (2,))]))
        self.assertIn("passed `tests/fast.py` (2 tests that ran the line or read a name it binds)", text)

    def test_a_change_with_no_module_to_mutate_is_one_line(self) -> None:
        line = no_module_line("origin/main")
        self.assertEqual(1, line.count("\n"))
        self.assertTrue(line.endswith("since `origin/main`, so no mutant ran.\n"))


PATH_MODULE = "tools/paths.py"
# A mutant like those only Windows tells apart: a path compared by its text, where Windows' own parsing drops a name's
# trailing dots and spaces.
TEXTUAL = Mutant(
    PATH_MODULE, 4, "path_key(name, textual=True)", "path_key(name, textual=False)", Change(0, 0, "source")
)


def two_legs(linux: list[Outcome], windows: list[Outcome], lines: int = 5) -> Report:
    """A run of one module both legs ran, the Windows leg handed in first, as the join may read it."""
    selected = Selected(
        "origin/main", "3.8.0", (SelectedModule(PATH_MODULE, lines, tuple(o.mutant for o in linux), (), True),)
    )
    legs = [
        LegRun(WINDOWS_LEG, 40, 2400.0, 4, {PATH_MODULE: windows}, {}, []),
        LegRun(LINUX_LEG, 40, 120.0, 4, {PATH_MODULE: linux}, {}, []),
    ]
    return joined(selected, legs)


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [
        ((SURVIVED, KILLED), KILLED),
        ((NOT_REACHED, TIMED_OUT), TIMED_OUT),
        ((TIMED_OUT, KILLED), KILLED),
        ((SURVIVED, NOT_RUN), NOT_RUN),
        ((SURVIVED, ERRORED), ERRORED),
        ((ERRORED, NOT_REACHED), ERRORED),
        ((ERRORED, KILLED), KILLED),
        ((ERRORED, TIMED_OUT), TIMED_OUT),
        ((NOT_RUN, ERRORED), NOT_RUN),
        ((KILLED, NOT_RUN), KILLED),
        ((NOT_REACHED, SURVIVED), SURVIVED),
        ((NOT_REACHED, NOT_REACHED), NOT_REACHED),
        ((SURVIVED,), SURVIVED),
    ],
)
def test_a_mutant_is_killed_when_any_leg_killed_it_and_not_run_when_a_leg_that_might_have_did_not(
    statuses: tuple[str, ...], expected: str
) -> None:
    assert verdict([Outcome(TEXTUAL, status) for status in statuses]).status == expected


def test_a_mutant_no_leg_ran_has_no_verdict() -> None:
    with pytest.raises(ValueError, match=r"^no leg ran the mutant$"):
        verdict([])


@pytest.mark.parametrize(
    ("module", "source", "windows"),
    [
        ("deployer/platform_support.py", "x = 1\n", True),
        ("skills/ejryan89-skill-core/scripts/path_keys.py", "x = 1\n", True),
        ("tools/runner.py", 'PLATFORM_ALLOWED = {"win32": "why"}\n', True),
        ("deployer/plan.py", "from . import platform_support\n", True),
        ("deployer/fsops.py", "from .platform_support import WINDOWS\n", True),
        ("tools/gate.py", "from deployer import platform_support\n", True),
        ("tools/report.py", "from path_keys import path_key\n", True),
        ("tools/report.py", "def probe():\n    import link_probe\n", True),
        ("tools/report.py", 'import importlib\nimportlib.import_module("device_names")\n', True),
        ("tools/report.py", "import os.path\nFSOPS_ALLOWED = {}\n", False),
        ("tools/report.py", '# path_keys\nNAME = "link_probe"\n', False),
        ("tools/path_keys_report.py", "x = 1\n", False),
        # A module whose own code compares a platform name, with no seam import and no table.
        ("tools/report.py", 'import sys\nif sys.platform == "win32":\n    x = 1\n', True),
        ("skills/x/scripts/x.py", 'import sys as s\nX = "a" if "win32" != s.platform else "b"\n', True),
        (
            "tools/report.py",
            'from sys import platform\nWINDOWS = platform.startswith("win") or platform == "cygwin"\n',
            True,
        ),
        ("tools/report.py", 'import os\ndef nt():\n    return os.name in ("nt",)\n', True),
        ("tools/report.py", 'import platform\nif platform.system() == "Windows":\n    pass\n', True),
        # A platform name read in any expression, not only a comparison.
        ("tools/report.py", 'import sys\nif sys.platform.startswith("win"):\n    pass\n', True),
        ("tools/report.py", 'import sys\nmatch sys.platform:\n    case "win32":\n        pass\n', True),
        ("tools/report.py", 'import platform\nWINDOWS = platform.system().lower() == "windows"\n', True),
        ("tools/report.py", 'import os\nNT = os.name.casefold() == "nt"\n', True),
        ("tools/report.py", 'import sys\ncurrent = sys.platform\nif current == "win32":\n    pass\n', True),
        ("tools/report.py", 'import sys\nSEP = {"win32": ";", "linux": ":"}[sys.platform]\n', True),
        ("tools/report.py", "import pathlib\ndef native(p):\n    return isinstance(p, pathlib.WindowsPath)\n", True),
        (
            "tools/report.py",
            "from pathlib import WindowsPath as W\ndef native(p):\n    return isinstance(p, W)\n",
            True,
        ),
        ("tools/report.py", "import sys\nprint(sys.platform)\n", True),
        ("tools/report.py", "import os\ndef stop(pid):\n    os.killpg(pid, 9)\n", True),
        ("tools/report.py", "import subprocess\nFLAGS = subprocess.CREATE_NO_WINDOW\n", True),
        ("tools/report.py", "import platform\nprint(platform.python_version())\n", False),
        # A test of whether a name exists decides on the platform too.
        ("tools/report.py", 'import os\nif hasattr(os, "fork"):\n    pass\n', True),
        ("tools/report.py", 'import sys\nNAME = getattr(sys, "platform")\n', True),
        ("tools/report.py", 'import os\nprint(getattr(os, "home"))\n', False),
        ("tools/report.py", 'import tool\nif tool.platform == "win32":\n    pass\n', False),
        ("tools/report.py", '# if sys.platform == "win32"\nx = 1\n', False),
    ],
)
def test_the_windows_leg_runs_the_platform_seam_each_module_that_imports_it_or_holds_its_table_and_each_that_branches(
    module: str, source: str, windows: bool
) -> None:
    assert runs_on_windows(module, source) is windows


def claude_md_seam_modules() -> list[str]:
    """The ejryan89-skill-core modules CLAUDE.md names as the platform seam's exceptions, in the paragraph that opens
    by keeping operating-system-specific behavior in deployer/platform_support.py."""
    text = (mutation_gate.REPOSITORY_ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    paragraph = next(block for block in text.split("\n\n") if "Keep every operating-system-specific behavior" in block)
    return sorted(set(re.findall(r"`([a-z_]+\.py)`", paragraph.split("The exceptions are", 1)[1])))


@pytest.mark.parametrize(
    "module",
    [
        *(f"skills/ejryan89-skill-core/scripts/{name}" for name in claude_md_seam_modules()),
        "skills/ejryan89-code-review-core/scripts/review_config.py",
        "skills/ejryan89-code-review-core/scripts/review_io.py",
        "skills/ejryan89-code-review-core/scripts/review_process.py",
    ],
)
def test_the_windows_leg_runs_each_seam_module_claude_md_names_and_each_module_that_branches_on_the_platform(
    module: str,
) -> None:
    source = (mutation_gate.REPOSITORY_ROOT / module).read_text(encoding="utf-8")
    assert runs_on_windows(module, source)


# A module that names one token of each kind the platform catalogue holds, as code that reads it would.
CATALOGUE_SOURCES: dict[str, Callable[[str], str]] = {
    "qualified": lambda token: f"import {token.rsplit('.', 1)[0]}\nVALUE = {token}\n",
    "qualified_prefix": lambda token: f"import {token.split('.')[0]}\nVALUE = {token}NAME\n",
    "attribute": lambda token: f"def change(path):\n    return path.{token}\n",
    "keyword": lambda token: f"import subprocess\nsubprocess.run(['x'], {token}=None)\n",
    "module": lambda token: f"import {token}\n",
    "variable": lambda token: f"import os\nVALUE = os.environ.get({token!r})\n",
    "command": lambda token: f"import subprocess\nsubprocess.run([{token!r}, 'x'])\n",
    "path": lambda token: f"VALUE = open({token + '/1/stat'!r})\n",
    "extension": lambda token: f"def program(name):\n    return name + {token!r}\n",
}


def test_every_kind_of_the_platform_catalogue_has_a_source_that_reads_it() -> None:
    """A kind the catalogue adds later fails here until a row reads it."""
    assert set(CATALOGUE_SOURCES) == set(PLATFORM_TOKENS)


@pytest.mark.parametrize(
    ("kind", "token"), [(kind, token) for kind, tokens in PLATFORM_TOKENS.items() for token in tokens]
)
def test_the_windows_leg_runs_a_module_that_names_any_token_of_the_platform_catalogue(kind: str, token: str) -> None:
    assert runs_on_windows("tools/report.py", CATALOGUE_SOURCES[kind](token))


@pytest.mark.parametrize(
    "value",
    [
        "os.sep",
        "os.altsep",
        "os.pathsep",
        "os.linesep",
        "os.devnull",
        "os.path.sep",
        "os.path.altsep",
        "os.path.pathsep",
        "os.path.devnull",
    ],
)
def test_the_windows_leg_runs_a_module_that_reads_a_separator_or_the_null_device(value: str) -> None:
    owner, name = value.rsplit(".", 1)
    for source in (
        f"import {owner}\nVALUE = {value}\n",
        f"import {owner}\nVALUE = getattr({owner}, {name!r})\n",
        f"from {owner} import {name}\n",
        f"from {owner} import {name} as found\nVALUE = found\n",
    ):
        assert runs_on_windows("tools/report.py", source), source


@pytest.mark.parametrize(
    ("imports", "lookup"),
    [
        pytest.param("import builtins\n", "builtins.getattr(os, 'sep')", id="builtins.getattr"),
        pytest.param("import inspect\n", "inspect.getattr_static(os, 'sep')", id="inspect.getattr_static"),
        pytest.param("", "object.__getattribute__(os, 'sep')", id="object.__getattribute__"),
        pytest.param("", "os.__getattribute__('sep')", id="a bound __getattribute__"),
        pytest.param("import operator\n", "operator.attrgetter('sep')(os)", id="operator.attrgetter"),
        pytest.param("import operator\n", "operator.attrgetter('path.sep')(os)", id="a dotted attrgetter"),
        pytest.param("", "vars(os)['sep']", id="vars"),
        pytest.param("", "os.__dict__['sep']", id="__dict__"),
        pytest.param("import builtins\n", "builtins.hasattr(os, 'sep')", id="builtins.hasattr"),
    ],
)
def test_the_windows_leg_runs_a_module_that_reads_a_platform_value_by_any_lookup_by_name(
    imports: str, lookup: str
) -> None:
    # Every form of the one catalogue attribute_lookups reads, beside getattr, reads the value it names.
    assert runs_on_windows("tools/report.py", f"import os\n{imports}VALUE = {lookup}\n")


def test_a_module_that_reads_no_platform_value_stays_on_linux() -> None:
    source = "import os\nVALUE = os.path.join(os.curdir, os.extsep)\nNAME = getattr(os, 'getcwd')\n"
    assert not runs_on_windows("tools/report.py", source)
    # Nor does a module importing a name that is no platform value, or a sibling module whose name only looks like one.
    assert not runs_on_windows("tools/report.py", "from os import getcwd\n")
    assert not runs_on_windows("tools/report.py", "from .os import sep\n")


@pytest.mark.parametrize("seam", ["platform_support", *(Path(name).stem for name in claude_md_seam_modules())])
def test_the_windows_leg_runs_an_importer_of_each_seam_module_claude_md_names(seam: str) -> None:
    for source in (
        f"import {seam}\n",
        f"from {seam} import name\n",
        f"def late():\n    import {seam}\n",
        f"import importlib\nimportlib.import_module({seam!r})\n",
    ):
        assert runs_on_windows("tools/report.py", source), source


@pytest.mark.parametrize(
    "module",
    ["skills/audit-ai-config/scripts/mcp_handshake.py", "skills/ejryan89-code-review-core/scripts/review_hosts.py"],
)
def test_the_windows_leg_runs_a_module_that_reads_a_separator_or_imports_a_seam_module(module: str) -> None:
    assert runs_on_windows(module, (mutation_gate.REPOSITORY_ROOT / module).read_text(encoding="utf-8"))


def test_the_summary_names_the_windows_rule_as_the_selector_holds_it() -> None:
    line = mutation_gate.windows_rule_line()
    for seam in ["platform_support", *(Path(name).stem for name in claude_md_seam_modules())]:
        assert f"`{seam}`" in line or f"`deployer/{seam}.py`" in line, seam
    assert "reads a platform name in any expression" in line
    assert "compares" not in line
    docstring = " ".join((mutation_gate.__doc__ or "").split())
    assert "reads the platform in any expression" in docstring
    assert "compares a platform name" not in docstring


def test_claude_md_names_the_seam_modules_the_windows_leg_is_held_to() -> None:
    assert {
        "job_tree.py",
        "process_identity.py",
        "pdf_tool.py",
        "path_keys.py",
        "atomic_file.py",
        "private_folder.py",
    } <= set(claude_md_seam_modules())


class LegFixtures(unittest.TestCase):
    def test_a_mutant_that_survives_on_linux_and_is_killed_on_windows_reads_as_killed_with_its_leg_named(self) -> None:
        report = two_legs(
            [Outcome(TEXTUAL, SURVIVED, ("tests/test_paths.py",))],
            [Outcome(TEXTUAL, KILLED, ("tests/test_paths.py",))],
        )
        text = summary(report)
        self.assertIsNone(unfinished_line(report))
        self.assertIn("| `tools/paths.py` | Linux, Windows | 5 | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 100% (1 of 1) |", text)
        self.assertIn(
            "|\n\n### `tools/paths.py`: 1 mutant killed on one leg alone, which counts as killed\n\n"
            "- Line 4: `path_key(name, textual=True)` became `path_key(name, textual=False)`; killed on Windows by "
            "`tests/test_paths.py`, survived on Linux\n",
            text,
        )
        self.assertNotIn("surviving", text)
        self.assertIn("- Modules changed since `origin/main`: 1; mutants made by mutmut 3.8.0 on", text)
        self.assertIn(
            "- On Linux, 4 workers ran for 2 of its 40 minutes; on Windows, 4 workers ran for 40 of its 40 minutes;",
            text,
        )

    def test_each_mutant_one_leg_alone_killed_is_counted_and_listed(self) -> None:
        other = Mutant(PATH_MODULE, 6, "a", "b", Change(0, 0, "source"))
        text = summary(
            two_legs(
                [Outcome(TEXTUAL, SURVIVED, ("t",)), Outcome(other, KILLED, ("t",))],
                [Outcome(TEXTUAL, KILLED, ("w",)), Outcome(other, NOT_REACHED)],
            )
        )
        self.assertIn("### `tools/paths.py`: 2 mutants killed on one leg alone, which counts as killed\n", text)
        self.assertIn("- Line 6: `a` became `b`; killed on Linux by `t`, not reached on Windows\n", text)

    def test_mutants_both_legs_left_not_run_name_both_legs(self) -> None:
        report = two_legs([Outcome(TEXTUAL, NOT_RUN)], [Outcome(TEXTUAL, NOT_RUN)])
        self.assertIn(
            "1 of the 1 mutants of `tools/paths.py` did not run on Linux and Windows.", str(unfinished_line(report))
        )

    def test_a_leg_of_a_platform_the_gate_does_not_name_comes_after_the_named_legs(self) -> None:
        chosen = SelectedModule(PATH_MODULE, 1, (TEXTUAL,), (), True)
        legs = [
            LegRun("Plan 9", 40, 1.0, 1, {PATH_MODULE: [Outcome(TEXTUAL, KILLED, ("p",))]}, {}, []),
            LegRun(LINUX_LEG, 40, 1.0, 1, {PATH_MODULE: [Outcome(TEXTUAL, SURVIVED, ("t",))]}, {}, []),
        ]
        report = joined(Selected("origin/main", "3.8.0", (chosen,)), legs)
        self.assertEqual([LINUX_LEG, "Plan 9"], [leg.name for leg in report.legs])
        self.assertEqual([LINUX_LEG, "Plan 9"], list(report.modules[0].legs))

    def test_a_run_no_leg_ran_says_so_in_place_of_the_legs_times(self) -> None:
        empty = SelectedModule("tools/calc.py", 2, (), (), False)
        text = summary(joined(Selected("origin/main", "3.8.0", (empty,)), []))
        self.assertIn("\n- No leg ran, since no changed line made a mutant.\n", text)
        self.assertNotIn("- On ", text)

    def test_a_mutant_no_linux_suite_reached_that_windows_kills_reads_as_killed(self) -> None:
        folded = Mutant(PATH_MODULE, 7, "name_key(name, folder)", "name_key(name, None)", Change(0, 0, "source"))
        text = summary(
            two_legs([Outcome(folded, NOT_REACHED)], [Outcome(folded, KILLED, ("tests/a.py", "tests/b.py"))])
        )
        self.assertIn("| 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 100% (1 of 1) |", text)
        self.assertIn("killed on Windows by `tests/b.py`, not reached on Linux\n", text)
        self.assertNotIn("mutant not reached", text)

    def test_a_mutant_one_leg_killed_names_the_other_legs_unconfirmed_timeout(self) -> None:
        folded = Mutant(PATH_MODULE, 7, "name_key(name, folder)", "name_key(name, None)", Change(0, 0, "source"))
        text = summary(two_legs([Outcome(folded, KILLED, ("tests/a.py",))], [Outcome(folded, TIMED_OUT, ("t",))]))
        self.assertIn("killed on Linux by `tests/a.py`, timed out unconfirmed on Windows\n", text)

    def test_ci_timeouts_of_two_modules_are_each_named_on_the_first_line(self) -> None:
        modules = ("tools/a.py", "tools/b.py")
        selected = Selected(
            "origin/main", "3.8.0", tuple(SelectedModule(name, 1, (mutant(1, name),), (), False) for name in modules)
        )
        outcomes = {name: [Outcome(mutant(1, name), TIMED_OUT, ("t",))] for name in modules}
        text = summary(joined(selected, [LegRun(LINUX_LEG, 40, 1.0, 1, outcomes, {}, [])]))
        self.assertIn(
            "confirms it: 1 of the 1 mutants of `tools/a.py` timed out on Linux; 1 of the 1 mutants of `tools/b.py` "
            "timed out on Linux. Run",
            text,
        )

    def test_a_ci_timeout_judges_nothing_until_a_local_run_times_out_on_the_mutant_too(self) -> None:
        folded = Mutant(PATH_MODULE, 7, "name_key(name, folder)", "name_key(name, None)", Change(0, 0, "source"))
        timed_out = Outcome(folded, TIMED_OUT, ("tests/a.py",))
        text = summary(two_legs([Outcome(folded, NOT_REACHED)], [timed_out]))
        # A CI timeout alone is neither killed nor timed out: it leaves the run unfinished and is listed as such.
        self.assertTrue(text.startswith("**Unfinished, so not a verdict:**"))
        self.assertIn(
            "A CI timeout may be the runner's load rather than the mutant, so it judged nothing until a local run "
            "confirms it: 1 of the 1 mutants of `tools/paths.py` timed out on Windows. Run the gate's `unrun` step on "
            "each such leg's platform.",
            text,
        )
        self.assertIn("| 1 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | none tested |", text)
        self.assertIn(
            "### `tools/paths.py`: 1 mutant timed out in CI with no local run to confirm it\n\n"
            "- Line 7: `name_key(name, folder)` became `name_key(name, None)`; ran `tests/a.py` on Windows\n",
            text,
        )
        self.assertNotIn("killed on one leg alone", text)
        # A local run on Windows that times out on it too confirms it, which counts it as timed out.
        report = two_legs([Outcome(folded, NOT_REACHED)], [timed_out])
        windows = report.legs[1]
        windows.local = mutation_gate.LocalRun(5, 1.0, 1, {PATH_MODULE: [0]}, {}, [], {PATH_MODULE: [timed_out]})
        selected = Selected("origin/main", "3.8.0", (SelectedModule(PATH_MODULE, 5, (folded,), (), True),))
        confirmed = summary(joined(selected, report.legs))
        self.assertTrue(confirmed.startswith("## Mutation gate"))
        self.assertIn("| 1 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 100% (1 of 1) |", confirmed)
        self.assertIn("timed out on Windows by `tests/a.py`, not reached on Linux\n", confirmed)

    def test_a_survivor_of_both_legs_names_each_legs_suites_and_a_mutant_both_killed_is_not_listed(self) -> None:
        both = Mutant(PATH_MODULE, 2, "a", "b", Change(0, 0, "source"))
        text = summary(
            two_legs(
                [Outcome(both, SURVIVED, ("tests/a.py",), (2,)), Outcome(TEXTUAL, KILLED, ("tests/a.py",))],
                [Outcome(both, SURVIVED, ("tests/w.py",)), Outcome(TEXTUAL, KILLED, ("tests/w.py",))],
            )
        )
        self.assertIn(
            "- Line 2: `a` became `b`; passed `tests/a.py` (2 tests that ran the line) on Linux; `tests/w.py` on "
            "Windows\n",
            text,
        )
        self.assertNotIn("killed on one leg alone", text)

    def test_a_linux_survivor_the_windows_leg_left_not_run_leaves_the_run_unfinished_naming_windows(self) -> None:
        report = two_legs([Outcome(TEXTUAL, SURVIVED, ("t",))], [Outcome(TEXTUAL, NOT_RUN)])
        self.assertEqual(
            "**Unfinished, so not a verdict:** a leg's cap cut the run short: 1 of the 1 mutants of `tools/paths.py` "
            "did not run on Windows. Split the pull request, or move its module-level tables into the functions that "
            "use them, until it finishes.",
            unfinished_line(report),
        )
        self.assertIn("The cap cut `tools/paths.py` short on Windows: 1 mutants did not run.", summary(report))
        # A mutant the Linux leg killed has its verdict, whatever the Windows leg left.
        self.assertIsNone(unfinished_line(two_legs([Outcome(TEXTUAL, KILLED, ("t",))], [Outcome(TEXTUAL, NOT_RUN)])))

    def test_the_windows_leg_runs_only_the_modules_its_rule_selects_and_a_leg_with_none_is_not_needed(self) -> None:
        platform = SelectedModule("tools/paths.py", 1, (TEXTUAL,), (), True)
        plain = SelectedModule("tools/calc.py", 1, (mutant(1),), (), False)
        empty = SelectedModule("tools/empty.py", 1, (), (), True)
        selected = Selected("origin/main", "3.8.0", (platform, plain, empty))
        self.assertEqual([platform, plain], leg_modules(LINUX_LEG, selected))
        self.assertEqual([platform], leg_modules(WINDOWS_LEG, selected))
        self.assertEqual([LINUX_LEG, WINDOWS_LEG], needed_legs(selected))
        self.assertEqual([LINUX_LEG], needed_legs(Selected("origin/main", "3.8.0", (plain, empty))))
        self.assertEqual([], needed_legs(Selected("origin/main", "3.8.0", (empty,))))
        # A module no leg ran is named with no leg.
        report = joined(
            selected, [LegRun(LINUX_LEG, 40, 1.0, 1, {"tools/calc.py": [Outcome(mutant(1), KILLED)]}, {}, [])]
        )
        self.assertEqual(
            [{}, {LINUX_LEG: [Outcome(mutant(1), KILLED)]}, {}], [module.legs for module in report.modules]
        )

    def test_a_selection_and_a_legs_run_read_back_as_they_were_written(self) -> None:
        table = Mutant(PATH_MODULE, 9, "T = 1", "T = 2", Change(0, 0, "T = 2\n"), True, frozenset({12, 14}))
        chosen = SelectedModule(
            PATH_MODULE,
            3,
            (TEXTUAL, table),
            (("X_ALLOWED", "tests/validation/x.py"),),
            True,
            checks=("RulePolicies.test_the_rule_holds",),
        )
        selected = Selected("origin/main", "3.8.0", (chosen, SelectedModule("tools/none.py", 0, (), (), False)))
        leg = LegRun(
            WINDOWS_LEG,
            40,
            12.5,
            4,
            {PATH_MODULE: [Outcome(TEXTUAL, KILLED, ("tests/a.py",), (2,)), Outcome(table, NOT_REACHED)]},
            {"tests/b.py": "failed unmutated with exit code 1"},
            ["tests/c.py"],
        )
        with tempfile.TemporaryDirectory() as temporary:
            mutants, outcomes = Path(temporary) / "mutants.json", Path(temporary) / "outcomes.json"
            mutants.write_text(json.dumps(selection_record(selected)), encoding="utf-8")
            outcomes.write_text(json.dumps(leg_record(leg)), encoding="utf-8")
            self.assertEqual(selected, read_selection(mutants))
            self.assertEqual(leg, read_leg(outcomes, selected, WINDOWS_LEG))
            # A leg's outcomes that do not match the selection's mutants one for one stop the join.
            record = leg_record(leg)
            record["outcomes"][PATH_MODULE].pop()
            outcomes.write_text(json.dumps(record), encoding="utf-8")
            with self.assertRaisesRegex(RecordError, "holds 1 outcomes of tools/paths.py, not one for each"):
                read_leg(outcomes, selected, WINDOWS_LEG)

    def test_a_leg_record_that_names_another_leg_or_leaves_out_or_adds_a_module_stops_the_join(self) -> None:
        platform = SelectedModule(PATH_MODULE, 1, (TEXTUAL,), (), True)
        plain = SelectedModule("tools/calc.py", 1, (mutant(1),), (), False)
        selected = Selected("origin/main", "3.8.0", (platform, plain))
        both = {
            PATH_MODULE: [Outcome(TEXTUAL, SURVIVED, ("t",))],
            "tools/calc.py": [Outcome(mutant(1), KILLED, ("t",))],
        }
        windows = {PATH_MODULE: [Outcome(TEXTUAL, KILLED, ("t",))]}
        records = [
            (LINUX_LEG, LegRun(LINUX_LEG, 40, 1.0, 1, {}, {}, []), "holds no outcomes of tools/paths.py, tools/calc"),
            (WINDOWS_LEG, LegRun(WINDOWS_LEG, 40, 1.0, 1, {}, {}, []), "holds no outcomes of tools/paths.py, so"),
            (WINDOWS_LEG, LegRun(LINUX_LEG, 40, 1.0, 1, windows, {}, []), "holds the Linux leg's run, not the Windows"),
            (WINDOWS_LEG, LegRun(WINDOWS_LEG, 40, 1.0, 1, both, {}, []), "tools/calc.py, whose mutants the Windows"),
        ]
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            (folder / "mutants.json").write_text(json.dumps(selection_record(selected)), encoding="utf-8")
            linux = LegRun(LINUX_LEG, 40, 1.0, 1, both, {}, [])
            good = LegRun(WINDOWS_LEG, 40, 1.0, 1, windows, {}, [])
            for leg, record, message in records:
                with self.subTest(leg=leg, message=message):
                    written = {LINUX_LEG: linux, WINDOWS_LEG: good, leg: record}
                    for name, run in written.items():
                        path = folder / f"outcomes-{name.casefold()}.json"
                        path.write_text(json.dumps(leg_record(run)), encoding="utf-8")
                    with self.assertRaisesRegex(RecordError, message):
                        mutation_gate.join(folder)
            # Both legs' own records join.
            for name, run in ((LINUX_LEG, linux), (WINDOWS_LEG, good)):
                (folder / f"outcomes-{name.casefold()}.json").write_text(json.dumps(leg_record(run)), encoding="utf-8")
            self.assertTrue(mutation_gate.join(folder).finished)

    def test_a_record_field_of_another_kind_stops_the_join_by_name(self) -> None:
        selected = Selected("origin/main", "3.8.0", (SelectedModule(PATH_MODULE, 1, (TEXTUAL,), (), True),))
        leg = LegRun(WINDOWS_LEG, 40, 1.0, 1, {PATH_MODULE: [Outcome(TEXTUAL, KILLED, ("t",), (1,))]}, {}, [])
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "record.json"
            selection_changes: list[tuple[str, Callable[[dict[str, Any]], object]]] = [
                ("record.json must be an object with field modules", lambda record: record.pop("modules")),
                (
                    r"record.json.modules\[0\].tables\[0\] must be an array of a table's name",
                    lambda record: record["modules"][0].update(tables=[["X_ALLOWED"]]),
                ),
                (
                    r"record.json.modules\[0\].mutants\[0\].line must be an integer of at least 1",
                    lambda record: record["modules"][0]["mutants"][0].update(line="4"),
                ),
            ]
            for message, change in selection_changes:
                with self.subTest(message=message):
                    record = selection_record(selected)
                    change(record)
                    path.write_text(json.dumps(record), encoding="utf-8")
                    with self.assertRaisesRegex(RecordFieldError, message):
                        read_selection(path)
            leg_changes: list[tuple[str, Callable[[dict[str, Any]], object]]] = [
                (
                    r"record.json.outcomes.tools/paths.py\[0\].status must be one of",
                    lambda record: record["outcomes"][PATH_MODULE][0].update(status="won"),
                ),
                (
                    "record.json.failed_suites.t must be a non-empty string",
                    lambda record: record["failed_suites"].update(t=1),
                ),
            ]
            for message, change in leg_changes:
                with self.subTest(message=message):
                    record = leg_record(leg)
                    change(record)
                    path.write_text(json.dumps(record), encoding="utf-8")
                    with self.assertRaisesRegex(RecordFieldError, message):
                        read_leg(path, selected, WINDOWS_LEG)
            path.write_text("{", encoding="utf-8")
            with self.assertRaisesRegex(RecordError, "record.json cannot be read"):
                read_selection(path)


# A selection of one module with one mutant that both legs run, and the Windows leg's run of it, as the steps write.
READ_MUTANT = Mutant(PATH_MODULE, 4, "a", "b", Change(2, 3, "b"), False, frozenset({5}))
READ_SELECTED = Selected(
    "origin/main", "3.8.0", (SelectedModule(PATH_MODULE, 1, (READ_MUTANT,), (("X_ALLOWED", "tests/x.py"),), True),)
)
READ_LEG = LegRun(WINDOWS_LEG, 40, 1.5, 2, {PATH_MODULE: [Outcome(READ_MUTANT, KILLED, ("t",), (1,))]}, {"u": "v"}, [])


def set_field(record: dict[str, Any], path: Sequence[str | int], value: object) -> dict[str, Any]:
    """The record with the field at `path`, a key or an index at each step, set to `value`."""
    node: Any = record
    for step in path[:-1]:
        node = node[step]
    node[path[-1]] = value
    return record


MUTANT_AT = ("modules", 0, "mutants", 0)
# How a selection names a mutant recorded as its module's whole text, as an earlier release of the gate wrote it.
WHOLE_TEXT = (
    "{where} records the mutant as its module's whole text, as an earlier release of the gate wrote it, not as its "
    "change: run the Mutation workflow again to make mutants this gate reads"
)


def as_whole_texts(selection: dict[str, Any]) -> dict[str, Any]:
    """A selection's record with each mutant recorded as its module's whole text, as an earlier release of the gate
    wrote it, in place of its change."""
    for chosen in selection["modules"]:
        for found in chosen["mutants"]:
            del found["start"], found["end"], found["replacement"]
            found["source"] = "the module's whole mutated text\n"
    return selection


CARRIED_RECORD = {"run": "r", "head": "ab" * 20, "summary": "s"}
OUTCOME_AT = ("outcomes", PATH_MODULE, 0)


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        (("base",), 1, "record.json.base must be a non-empty string, found integer 1"),
        (("mutmut",), 1, "record.json.mutmut must be a non-empty string, found integer 1"),
        (("suites",), 1, "record.json.suites must be an array, found integer 1"),
        (("suites",), [1], "record.json.suites[0] must be a non-empty string, found integer 1"),
        (("carried",), 1, "record.json.carried must be an object or null, found integer 1"),
        (
            ("carried",),
            {"run": "r", "head": "ab" * 20},
            "record.json.carried must be an object with field summary, found an object without it",
        ),
        (
            ("carried",),
            {**CARRIED_RECORD, "x": 1},
            'record.json.carried must be an object of known fields, found unknown field "x"',
        ),
        (
            ("carried",),
            {**CARRIED_RECORD, "run": 1},
            "record.json.carried.run must be a non-empty string, found integer 1",
        ),
        (
            ("carried",),
            {**CARRIED_RECORD, "head": "x"},
            "record.json.carried.head must be a lowercase hexadecimal digest of 40 or 64 characters, found a string of "
            "1 character",
        ),
        (
            ("carried",),
            {**CARRIED_RECORD, "summary": 1},
            "record.json.carried.summary must be a non-empty string, found integer 1",
        ),
        (("modules", 0), 1, "record.json.modules[0] must be an object, found integer 1"),
        (("modules", 0, "module"), 1, "record.json.modules[0].module must be a non-empty string, found integer 1"),
        (
            ("modules", 0, "lines"),
            -1,
            "record.json.modules[0].lines must be an integer of at least 0, found integer -1",
        ),
        (("modules", 0, "windows"), 1, "record.json.modules[0].windows must be a boolean, found integer 1"),
        (("modules", 0, "tables", 0), 1, "record.json.modules[0].tables[0] must be an array, found integer 1"),
        (
            ("modules", 0, "tables", 0),
            ["X_ALLOWED"],
            "record.json.modules[0].tables[0] must be an array of a table's name and its policy, found an array of 1 "
            "items",
        ),
        (("modules", 0, "checks"), 1, "record.json.modules[0].checks must be an array, found integer 1"),
        (("modules", 0, "checks"), [1], "record.json.modules[0].checks[0] must be a non-empty string, found integer 1"),
        (MUTANT_AT, 1, "record.json.modules[0].mutants[0] must be an object, found integer 1"),
        (
            (*MUTANT_AT, "readers"),
            1,
            "record.json.modules[0].mutants[0].readers must be an array or null, found integer 1",
        ),
        (
            (*MUTANT_AT, "readers"),
            [0],
            "record.json.modules[0].mutants[0].readers[0] must be an integer of at least 1, found integer 0",
        ),
        ((*MUTANT_AT, "before"), 1, "record.json.modules[0].mutants[0].before must be a string, found integer 1"),
        ((*MUTANT_AT, "after"), 1, "record.json.modules[0].mutants[0].after must be a string, found integer 1"),
        (
            (*MUTANT_AT, "start"),
            -1,
            "record.json.modules[0].mutants[0].start must be an integer of at least 0, found integer -1",
        ),
        (
            (*MUTANT_AT, "end"),
            1,
            "record.json.modules[0].mutants[0].end must be an integer of at least 2, found integer 1",
        ),
        (
            (*MUTANT_AT, "replacement"),
            1,
            "record.json.modules[0].mutants[0].replacement must be a string, found integer 1",
        ),
        (
            (*MUTANT_AT, "at_import"),
            1,
            "record.json.modules[0].mutants[0].at_import must be a boolean, found integer 1",
        ),
    ],
)
def test_a_selection_field_of_another_kind_is_refused_by_its_path(
    path: Sequence[str | int], value: object, message: str
) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        record = Path(temporary) / "record.json"
        record.write_text(json.dumps(set_field(selection_record(READ_SELECTED), path, value)), encoding="utf-8")
        with pytest.raises(RecordFieldError) as refused:
            read_selection(record)
    assert str(refused.value) == message


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        (("leg",), "Mac", 'record.json.leg must be one of "Linux", "Windows", found string "Mac"'),
        (("minutes",), 0, "record.json.minutes must be an integer of at least 1, found integer 0"),
        (("seconds",), "1", 'record.json.seconds must be a finite number, found string "1"'),
        (("workers",), -1, "record.json.workers must be an integer of at least 0, found integer -1"),
        (("failed_suites",), 1, "record.json.failed_suites must be an object, found integer 1"),
        (("unmeasured_suites",), 1, "record.json.unmeasured_suites must be an array, found integer 1"),
        (("outcomes",), 1, "record.json.outcomes must be an object, found integer 1"),
        (("outcomes", PATH_MODULE), 1, "record.json.outcomes.tools/paths.py must be an array, found integer 1"),
        (OUTCOME_AT, 1, "record.json.outcomes.tools/paths.py[0] must be an object, found integer 1"),
        ((*OUTCOME_AT, "suites"), 1, "record.json.outcomes.tools/paths.py[0].suites must be an array, found integer 1"),
        (
            (*OUTCOME_AT, "tests"),
            [-1],
            "record.json.outcomes.tools/paths.py[0].tests[0] must be an integer of at least 0, found integer -1",
        ),
    ],
)
def test_a_leg_field_of_another_kind_is_refused_by_its_path(
    path: Sequence[str | int], value: object, message: str
) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        record = Path(temporary) / "record.json"
        record.write_text(json.dumps(set_field(leg_record(READ_LEG), path, value)), encoding="utf-8")
        with pytest.raises(RecordFieldError) as refused:
            read_leg(record, READ_SELECTED, WINDOWS_LEG)
    assert str(refused.value) == message


def test_each_records_least_values_read_back() -> None:
    # An empty mutation text, a module of no changed line, a first reader line, a leg with no worker under a one-minute
    # cap, and a suite of which no test is counted are each a value the steps can write.
    mutant = Mutant(PATH_MODULE, 1, "", "", Change(0, 0, ""), True, frozenset({1}))
    selected = Selected("origin/main", "3.8.0", (SelectedModule(PATH_MODULE, 0, (mutant,), (), True),))
    leg = LegRun(WINDOWS_LEG, 1, 0.0, 0, {PATH_MODULE: [Outcome(mutant, KILLED, ("t",), (0,))]}, {}, [])
    with tempfile.TemporaryDirectory() as temporary:
        mutants, outcomes = Path(temporary) / "mutants.json", Path(temporary) / "outcomes.json"
        mutants.write_text(json.dumps(selection_record(selected)), encoding="utf-8")
        outcomes.write_text(json.dumps(leg_record(leg)), encoding="utf-8")
        assert read_selection(mutants) == selected
        assert read_leg(outcomes, selected, WINDOWS_LEG) == leg


def test_a_selections_record_grows_with_its_mutants_not_with_its_modules_length() -> None:
    def record(source: str) -> str:
        made = [source.replace("b = 2", "b = 3"), source.replace("b = 2", "b = 2 + 1")]
        mutants = module_mutants(PATH_MODULE, source, frozenset({source.count("\n")}), lambda *_: made)
        assert len(mutants) == len(made)
        chosen = SelectedModule(PATH_MODULE, 1, tuple(mutants), (), False, "ab" * 32)
        return json.dumps(selection_record(Selected("origin/main", "3.8.0", (chosen,), "ab" * 20)))

    short = "a = 1\nb = 2\n"
    # Each line differs: difflib finds the changed line, in time that grows with the square of a repeated line's count.
    long = "".join(f"# line {number:05} of a module.\n" for number in range(20000)) + short
    assert len(long) - len(short) == 520000
    # Each of the long module's offsets is a longer number, and nothing else is longer.
    assert len(record(long)) - len(record(short)) <= 4 * len("520000")


def test_a_selection_recording_a_mutant_as_its_modules_whole_text_is_refused_with_the_rerun() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        record = Path(temporary) / "mutants.json"
        record.write_text(json.dumps(as_whole_texts(selection_record(READ_SELECTED))), encoding="utf-8")
        with pytest.raises(RecordError) as refused:
            read_selection(record)
    assert type(refused.value) is OlderRecordError
    assert str(refused.value) == WHOLE_TEXT.format(where="mutants.json.modules[0].mutants[0]")


@pytest.mark.parametrize(
    ("status", "suites", "tests", "message"),
    [
        (KILLED, [], [], "suites must be the suites a killed mutant ran, at least one, found an empty array"),
        (TIMED_OUT, [], [], "suites must be the suites a timed out mutant ran, at least one, found an empty array"),
        (SURVIVED, [], [], "suites must be the suites a survived mutant ran, at least one, found an empty array"),
        (ERRORED, [], [], "suites must be the suites an errored mutant ran, at least one, found an empty array"),
        (NOT_REACHED, ["t"], [1], "suites must be empty for a mutant no suite reached, found an array of 1 items"),
        (KILLED, ["t"], [1, 2], "tests must be an array of at most 1 items, one for each suite, found 2 items"),
        (NOT_RUN, [], [1], "tests must be an array of at most 0 items, one for each suite, found 1 items"),
    ],
)
def test_an_outcome_whose_suites_do_not_fit_its_status_is_refused_by_its_path(
    status: str, suites: list[str], tests: list[int], message: str
) -> None:
    record = leg_record(READ_LEG)
    record["outcomes"][PATH_MODULE][0] = {"status": status, "suites": suites, "tests": tests}
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "record.json"
        path.write_text(json.dumps(record), encoding="utf-8")
        with pytest.raises(RecordFieldError) as refused:
            read_leg(path, READ_SELECTED, WINDOWS_LEG)
    assert str(refused.value) == f"record.json.outcomes.tools/paths.py[0].{message}"


@pytest.mark.parametrize(
    "outcome",
    [
        Outcome(READ_MUTANT, NOT_REACHED),
        Outcome(READ_MUTANT, NOT_RUN),
        Outcome(READ_MUTANT, NOT_RUN, ("t",), (1,)),
        Outcome(READ_MUTANT, TIMED_OUT, ("t",), (1,)),
        Outcome(READ_MUTANT, SURVIVED, ("t", "u"), (1, 0)),
        Outcome(READ_MUTANT, KILLED, ("t", "u")),
        Outcome(READ_MUTANT, ERRORED, ("t",), (1,)),
    ],
)
def test_each_outcome_shape_a_leg_writes_reads_back(outcome: Outcome) -> None:
    leg = LegRun(WINDOWS_LEG, 40, 1.5, 2, {PATH_MODULE: [outcome]}, {}, [])
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "record.json"
        path.write_text(json.dumps(leg_record(leg)), encoding="utf-8")
        assert read_leg(path, READ_SELECTED, WINDOWS_LEG) == leg


def write_join(folder: Path, selection: dict[str, Any], legs: dict[str, dict[str, Any]]) -> None:
    """The selection and each leg's record as the steps hand them to the join."""
    (folder / "mutants.json").write_text(json.dumps(selection), encoding="utf-8")
    for name, record in legs.items():
        (folder / f"outcomes-{name.casefold()}.json").write_text(json.dumps(record), encoding="utf-8")


def test_the_join_refuses_a_kill_no_suite_made_on_both_legs_or_beside_a_survivor() -> None:
    selected = Selected("origin/main", "3.8.0", (SelectedModule(PATH_MODULE, 1, (READ_MUTANT,), (), True),))
    suiteless = {"status": KILLED, "suites": [], "tests": []}
    survivor = LegRun(LINUX_LEG, 40, 1.0, 1, {PATH_MODULE: [Outcome(READ_MUTANT, SURVIVED, ("t",), (1,))]}, {}, [])
    killed = LegRun(WINDOWS_LEG, 40, 1.0, 1, {PATH_MODULE: [Outcome(READ_MUTANT, KILLED, ("t",), (1,))]}, {}, [])
    # Both legs claim a kill no suite made, or Windows does beside a Linux survivor, whose summary names the killer.
    for emptied in ((LINUX_LEG, WINDOWS_LEG), (WINDOWS_LEG,)):
        records = {LINUX_LEG: leg_record(survivor), WINDOWS_LEG: leg_record(killed)}
        for leg in emptied:
            records[leg]["outcomes"][PATH_MODULE][0] = dict(suiteless)
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            write_join(folder, selection_record(selected), records)
            with pytest.raises(RecordError, match=r"^outcomes-\w+\.json\.outcomes\.tools/paths\.py\[0\]\.suites must"):
                mutation_gate.join(folder)
    # The same legs with each kill naming its suite join.
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        write_join(
            folder, selection_record(selected), {LINUX_LEG: leg_record(survivor), WINDOWS_LEG: leg_record(killed)}
        )
        assert mutation_gate.join(folder).finished


@pytest.mark.parametrize("status", [KILLED, TIMED_OUT, SURVIVED, ERRORED, NOT_RUN])
@pytest.mark.parametrize("listed", ["failed_suites", "unmeasured_suites"])
def test_the_join_refuses_an_outcome_naming_a_suite_its_leg_lists_as_failed_or_unmeasured(
    status: str, listed: str
) -> None:
    """A suite that failed unmutated or whose reach the cap left unmeasured ran against no mutant, so an outcome naming
    one, killed above all, is not as try_mutant writes it, and the join stops naming the file and the field."""
    selected = Selected("origin/main", "3.8.0", (SelectedModule(PATH_MODULE, 1, (READ_MUTANT,), (), True),))
    outcome = Outcome(READ_MUTANT, status, ("tests/ran.py", "tests/judged-nothing.py"), (1, 0))
    leg = LegRun(WINDOWS_LEG, 40, 1.0, 1, {PATH_MODULE: [outcome]}, {}, [])
    linux = LegRun(LINUX_LEG, 40, 1.0, 1, {PATH_MODULE: [Outcome(READ_MUTANT, SURVIVED, ("t",), (1,))]}, {}, [])
    record = leg_record(leg)
    record[listed] = (
        {"tests/judged-nothing.py": "failed unmutated"} if listed == "failed_suites" else ["tests/judged-nothing.py"]
    )
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        write_join(folder, selection_record(selected), {LINUX_LEG: leg_record(linux), WINDOWS_LEG: record})
        with pytest.raises(RecordFieldError) as refused:
            mutation_gate.join(folder)
        assert str(refused.value) == (
            f"outcomes-windows.json.outcomes.tools/paths.py[0].suites must be suites the leg ran, none of them in its "
            f"{listed}, found tests/judged-nothing.py, which outcomes-windows.json.{listed} lists"
        )
        # The same record with the suite listed apart from the outcome's joins.
        record[listed] = {"tests/other.py": "failed unmutated"} if listed == "failed_suites" else ["tests/other.py"]
        write_join(folder, selection_record(selected), {LINUX_LEG: leg_record(linux), WINDOWS_LEG: record})
        mutation_gate.join(folder)


def test_the_join_refuses_a_selection_that_lists_a_module_twice() -> None:
    first, second = mutant(1), mutant(2)
    twice = Selected(
        "origin/main",
        "3.8.0",
        (
            SelectedModule("tools/calc.py", 1, (first,), (), False),
            SelectedModule("tools/calc.py", 1, (second,), (), False),
        ),
    )
    linux = LegRun(LINUX_LEG, 40, 1.0, 1, {"tools/calc.py": [Outcome(second, KILLED, ("t",), (1,))]}, {}, [])
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        write_join(folder, selection_record(twice), {LINUX_LEG: leg_record(linux)})
        with pytest.raises(RecordFieldError) as refused:
            mutation_gate.join(folder)
        assert str(refused.value) == (
            "mutants.json.modules[1].module must be a module no earlier entry names, found tools/calc.py"
        )
        # Each module once joins.
        once = Selected("origin/main", "3.8.0", (SelectedModule("tools/calc.py", 1, (second,), (), False),))
        write_join(folder, selection_record(once), {LINUX_LEG: leg_record(linux)})
        assert mutation_gate.join(folder).finished


CALC = "def add(a, b):\n    return a + b\n\n\ndef double(a):\n    return a * 2\n"
# The leg every whole run in one process names: this platform's.
HOST = platform_support.PLATFORM_NAME
SUITE = """import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

import calc


class CalcTests(unittest.TestCase):
    def test_add(self) -> None:
        self.assertEqual(5, calc.add(2, 3))
"""


def git(root: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *arguments], check=True, capture_output=True, text=True, encoding="utf-8"
    ).stdout


def fixture_repository(root: Path) -> None:
    """A repository whose main holds a README, on a branch `feature` that adds tools/calc.py, its suite, and a
    document."""
    (root / "tools").mkdir(parents=True)
    (root / "tests" / "tools").mkdir(parents=True)
    (root / "README.md").write_text("fixture\n", encoding="utf-8")
    git(root, "init", "--quiet", "--initial-branch=main")
    git(root, "add", ".")
    git(root, "commit", "--quiet", "-m", "base")
    git(root, "switch", "--quiet", "-c", "feature")
    (root / "tools" / "calc.py").write_text(CALC, encoding="utf-8")
    (root / "tests" / "tools" / "test_calc.py").write_text(SUITE, encoding="utf-8")
    (root / "docs.md").write_text("not a module\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "--quiet", "-m", "change")


# Building the repository starts six git processes, so each process builds it once and each test gets a copy; the
# repository names no other by path, so a copy needs nothing rewritten.
FIXTURE = FixtureTemplate("repository with spaces", fixture_repository)


class FixtureTemplateTests(unittest.TestCase):
    def test_a_copied_repository_matches_a_freshly_built_one(self) -> None:
        with tempfile.TemporaryDirectory() as fresh, tempfile.TemporaryDirectory() as copied:
            fixture_repository(Path(fresh) / "repository")
            FIXTURE.copy(Path(copied) / "repository")
            self.assertEqual(
                repository_shape(Path(fresh), ["repository"]), repository_shape(Path(copied), ["repository"])
            )


def stub_generator(module: str, source: str, lines: frozenset[int]) -> list[str]:
    """The fixture module's two mutants, and the canary's, which every run checks first, each made only when its line
    is one asked for, as mutmut's line filter makes them."""
    made = []
    for before, after in (("a + b", "a - b"), ("a * 2", "a * 3"), ("a + 1", "a - 1")):
        if before in source and source[: source.index(before)].count("\n") + 1 in lines:
            made.append(source.replace(before, after))
    return made


def measured(reach: object) -> None:
    """A measurement canary that passes, for a run whose reach is stubbed: coverage.py is not a development
    dependency."""


def stub_reach(tree: Path, suite: str, modules: object, timeout: float) -> Reach:
    lines = frozenset(range(1, CALC.count("\n") + 1))
    return Reach(1.0, {"tools/calc.py": lines})


def reach_giving(result: str | mutation_gate.ReachTimedOut) -> mutation_gate.ReachRunner:
    """A reach run that gives `result` for every suite."""

    def reach(tree: Path, suite: str, modules: Sequence[str], timeout: float) -> str | mutation_gate.ReachTimedOut:
        return result

    return reach


def refuse_reach(tree: Path, suite: str, modules: object, timeout: float) -> Reach:
    raise AssertionError("no suite's reach is measured when no changed line yields a mutant")


def change_calc(root: Path, text: str) -> None:
    """Change the fixture's calc.py to `text` in a new commit."""
    (root / "tools" / "calc.py").write_text(text, encoding="utf-8")
    git(root, "commit", "--quiet", "-am", "later change")


class WholeRunFixtures(unittest.TestCase):
    """A run over a fixture repository: real worktrees and the real suite runner, with the generator and the reach
    stubbed, since mutmut and coverage.py are not development dependencies."""

    def test_a_pull_requests_module_is_mutated_in_worktrees_and_the_survivor_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository with spaces"
            FIXTURE.copy(root)
            gate = Gate(root, "main", 5, 2, GitClient(), stub_generator, stub_reach, measure=measured)
            result = gate.report()
            text = result.text
            worktrees = git(root, "worktree", "list", "--porcelain")
            status = git(root, "status", "--porcelain")
        # A finished run is a verdict: its summary opens on its heading and says nothing of a cut.
        self.assertTrue(result.finished)
        self.assertEqual("## Mutation gate", text.splitlines()[0])
        self.assertNotIn("Unfinished", text)
        self.assertNotIn("cap cut", text)
        self.assertIn(f"| `tools/calc.py` | {HOST} | 6 | 2 | 1 | 0 | 0 | 1 | 0 | 0 | 0 | 50% (1 of 2) |", text)
        self.assertIn(f"- On {HOST}, 2 workers ran for 0 of its 5 minutes; a mutant ran", text)
        self.assertIn(
            "- Line 6: `return a * 2` became `return a * 3`; passed `tests/tools/test_calc.py`",
            text,
        )
        # The worktrees are gone and the checkout untouched.
        self.assertEqual(1, worktrees.count("worktree "))
        self.assertEqual("", status)

    def test_a_run_the_cap_cuts_short_is_reported_unfinished(self) -> None:
        times = itertools.chain([0.0], itertools.repeat(10_000.0))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository"
            FIXTURE.copy(root)
            result = Gate(
                root, "main", 5, 2, GitClient(), stub_generator, stub_reach, clock=lambda: next(times), measure=measured
            ).report()
        self.assertFalse(result.finished)
        self.assertTrue(result.text.startswith("**Unfinished, so not a verdict:** a leg's cap cut the run short: 2"))
        # Every mutant was left not run, so the unmeasured suite opens none beyond them, and is named apart.
        self.assertNotIn("was not measured", result.text.splitlines()[0])
        self.assertIn(f"The cap left these suites' reach unmeasured on {HOST}", result.text)

    def test_a_changed_sanction_table_is_named_with_its_policy_and_its_modules_other_lines_still_run(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository"
            FIXTURE.copy(root)
            (root / "tests" / "validation").mkdir()
            (root / "tests" / "validation" / "policy.py").write_text(POLICY, encoding="utf-8")
            git(root, "add", ".")
            git(root, "commit", "--quiet", "-m", "policy")
            git(root, "switch", "--quiet", "-c", "table", "feature")
            change_calc(root, CALC.replace("return a * 2", "return a * 2 + 0") + 'FSOPS_ALLOWED = {"add": "a + b"}\n')

            def generate(module: str, source: str, lines: frozenset[int]) -> list[str]:
                """Each line's mutant, the table's entry among them, as mutmut would make it."""
                if module == "canary.py":
                    return stub_generator(module, source, lines)
                return [source.replace("a * 2 + 0", "a * 3 + 0"), source.replace('"a + b"', '"a - b"')]

            text = Gate(root, "feature", 5, 2, GitClient(), generate, stub_reach, measure=measured).report().text
        self.assertIn(f"| `tools/calc.py` | {HOST} | 2 | 1 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0% (0 of 1) |", text)
        self.assertIn("- Line 6: `return a * 2 + 0` became `return a * 3 + 0`", text)
        self.assertIn("its sanction tables made no mutant", text)
        self.assertIn("`FSOPS_ALLOWED` (`tests/validation/policy.py`)", text)

    def test_a_mutant_on_a_line_the_pull_request_did_not_change_is_not_run(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository"
            FIXTURE.copy(root)
            git(root, "switch", "--quiet", "-c", "only-double", "feature")
            change_calc(root, CALC.replace("return a * 2", "return a * 2 + 0"))
            asked: dict[str, frozenset[int]] = {}

            def generate(module: str, source: str, lines: frozenset[int]) -> list[str]:
                """Both of the module's mutants whatever lines are asked for, and the canary's as mutmut makes it."""
                if module == "canary.py":
                    return stub_generator(module, source, lines)
                asked[module] = lines
                return [source.replace("a + b", "a - b"), source.replace("a * 2", "a * 3")]

            text = Gate(root, "feature", 5, 2, GitClient(), generate, stub_reach, measure=measured).report().text
        self.assertEqual({"tools/calc.py": frozenset({6})}, asked)
        # The suite kills line 2's mutant, so it would count as killed had it run: only line 6's ran, and survived.
        self.assertIn(f"| `tools/calc.py` | {HOST} | 1 | 1 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0% (0 of 1) |", text)
        self.assertIn("- Line 6: `return a * 2 + 0` became `return a * 3 + 0`", text)
        self.assertNotIn("Line 2", text)

    def test_a_mutant_on_a_continuation_line_runs_against_the_suite_that_executed_its_statement(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository"
            FIXTURE.copy(root)
            change_calc(root, MULTILINE_CALC)
            (root / "tests" / "tools" / "test_calc.py").write_text(
                SUITE.replace("calc.add(2, 3)", "calc.scaled(1)").replace("5,", "3,"), encoding="utf-8"
            )
            git(root, "commit", "--quiet", "-am", "test scaled")
            git(root, "switch", "--quiet", "-c", "continuation")
            change_calc(root, MULTILINE_CALC.replace("a * 2,", "a * 2 + 0,"))

            def generate(module: str, source: str, lines: frozenset[int]) -> list[str]:
                if module == "canary.py":
                    return stub_generator(module, source, lines)
                return [source.replace("a * 2 + 0", "a * 3 + 0")] if 8 in lines else []

            def recorded_reach(tree: Path, suite: str, modules: Sequence[str], timeout: float) -> Reach:
                return Reach(1.0, executed_lines(MULTILINE_REPORT, tree, modules))

            text = Gate(root, "feature", 5, 2, GitClient(), generate, recorded_reach, measure=measured).report().text
        # Line 8 is a continuation of the call on line 6, the line coverage.py recorded, so the suite ran and killed it.
        self.assertIn(f"| `tools/calc.py` | {HOST} | 1 | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 100% (1 of 1) |", text)

    def test_a_mutant_runs_the_tests_that_ran_its_line_or_whose_call_started_the_process_that_did(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository"
            FIXTURE.copy(root)
            context_tree(root)
            git(root, "add", ".")
            git(root, "commit", "--quiet", "-m", "contexts")
            git(root, "switch", "--quiet", "-c", "per-test")
            change_calc(
                root, CONTEXT_CALC.replace("        a,\n    )", "        a + 0,\n    )").replace("a * a", "a * a + 0")
            )
            calls: list[tuple[str, tuple[str, ...], str]] = []

            def generate(module: str, source: str, lines: frozenset[int]) -> list[str]:
                if module == "canary.py":
                    return stub_generator(module, source, lines)
                return [source.replace("a + 0,", "a + 1,"), source.replace("a * a + 0", "a * a + 1")]

            def recorded_reach(tree: Path, suite: str, modules: Sequence[str], timeout: float) -> Reach:
                lines = executed_lines(CONTEXT_REPORT, tree, modules)
                return Reach(1.0, lines, executed_tests(CONTEXT_REPORT, tree, modules, suite, CONTEXT_COLLECTED))

            def run(tree: Path, suite: str, timeout: float, tests: Sequence[str]) -> str:
                result = run_suite(tree, suite, timeout, tests)
                calls.append((suite, tuple(tests), result))
                return result

            gate = Gate(root, "feature", 5, 1, GitClient(), generate, recorded_reach, run, measure=measured)
            with mock.patch.object(
                mutation_gate, "reached_suites", return_value=[root / "tests" / "tools" / "test_calc.py"]
            ):
                text = gate.report().text
        # Line 11's mutant ran test_double() alone, which killed it; line 20's ran only in the process
        # test_square_in_a_process() starts, so it ran that test alone, which killed it there.
        self.assertEqual(
            [
                (CONTEXT_SUITE_PATH, ("tests/tools/test_calc.py::CalcTests::test_double",), KILLED),
                (CONTEXT_SUITE_PATH, (SQUARE_TEST,), KILLED),
            ],
            calls,
        )
        self.assertIn(f"| `tools/calc.py` | {HOST} | 2 | 2 | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 100% (2 of 2) |", text)

    def test_a_changed_module_with_no_mutant_is_named_and_no_suite_runs(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository"
            FIXTURE.copy(root)
            git(root, "switch", "--quiet", "-c", "comment", "feature")
            change_calc(root, CALC + "# A comment, which mutmut does not mutate.\n")
            text = Gate(root, "feature", 5, 2, GitClient(), stub_generator, refuse_reach).report().text
        self.assertIn("| `tools/calc.py` | none | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | none tested |", text)
        self.assertIn(
            "`tools/calc.py`: mutmut made no mutant on the 1 line this pull request changed, so none ran.", text
        )

    def test_a_change_with_no_module_writes_one_line_and_makes_no_worktree(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository"
            FIXTURE.copy(root)
            git(root, "switch", "--quiet", "-c", "documentation", "main")
            (root / "docs.md").write_text("only documentation\n", encoding="utf-8")
            git(root, "add", ".")
            git(root, "commit", "--quiet", "-m", "docs")

            def refuse(module: str, source: str, lines: frozenset[int]) -> list[str]:
                raise AssertionError("no mutant is made when no module changed")

            text = Gate(root, "main", 5, 2, GitClient(), refuse, stub_reach).report().text
            worktrees = git(root, "worktree", "list", "--porcelain")
        self.assertEqual(no_module_line("main"), text)
        self.assertEqual(1, worktrees.count("worktree "))

    def test_a_change_with_no_module_passes_the_select_deal_and_join_steps(self) -> None:
        # The steps in the order the workflow runs them: only a merge train's selection skips the deal.
        with tempfile.TemporaryDirectory() as temporary:
            root, folder = Path(temporary) / "repository", Path(temporary) / "mutation"
            FIXTURE.copy(root)
            git(root, "switch", "--quiet", "-c", "documentation", "main")
            (root / "docs.md").write_text("only documentation\n", encoding="utf-8")
            git(root, "add", ".")
            git(root, "commit", "--quiet", "-m", "docs")
            gate = Gate(root, "main", 5, 2, GitClient(), stub_generator, refuse_reach)
            with (
                mock.patch.object(mutation_gate, "Gate", return_value=gate),
                mock.patch("sys.stdout", io.StringIO()) as printed,
            ):
                self.assertEqual(
                    [0, 0, 0], [mutation_gate.main([step, str(folder)], {}) for step in ("select", "deal", "join")]
                )
            self.assertEqual({"head": "", "legs": {}}, json.loads((folder / "deal.json").read_text(encoding="utf-8")))
        self.assertEqual(no_module_line("main"), printed.getvalue())

    def test_a_generator_that_fails_its_canary_stops_the_run_before_any_worktree(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository"
            FIXTURE.copy(root)
            gate = Gate(root, "main", 5, 2, GitClient(), lambda module, source, lines: [], stub_reach)
            with self.assertRaisesRegex(RuntimeError, "no longer turns"):
                gate.report()
            self.assertEqual(1, git(root, "worktree", "list", "--porcelain").count("worktree "))

    @staticmethod
    def canary_aware(failing: bool, asked: list[str]) -> ReachRunner:
        """A reach runner that stubs every suite's reach and answers the measurement canary's suite as coverage.py
        would with no .pth file when `failing`, and as it does with one otherwise."""
        canary = frozenset({"test_canary.py::test_canary"})

        def reach(tree: Path, suite: str, modules: Sequence[str], timeout: float) -> Reach | str:
            asked.append(suite)
            if suite != "test_canary.py":
                return stub_reach(tree, suite, modules, timeout)
            if failing:
                return "failed in `coverage combine` with exit code 1: `No data to combine`"
            return Reach(1.0, {"canary.py": frozenset({5, 9})}, {"canary.py": {5: canary, 9: canary}})

        return reach

    def test_a_default_gate_measures_its_reach_canary_first_and_stops_when_it_fails(self) -> None:
        for failing in (True, False):
            asked: list[str] = []
            with self.subTest(failing=failing), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary) / "repository"
                FIXTURE.copy(root)
                # No `measure` is given: the gate's own canary runs.
                gate = Gate(root, "main", 5, 2, GitClient(), stub_generator, self.canary_aware(failing, asked))
                if failing:
                    with self.assertRaises(RuntimeError) as raised:
                        gate.report()
                    self.assertEqual(
                        "the reach run's canary suite failed in `coverage combine` with exit code 1: `No data to "
                        "combine`, so no suite's reach can be measured",
                        str(raised.exception),
                    )
                    self.assertEqual(["test_canary.py"], asked)
                else:
                    self.assertTrue(gate.report().finished)
                    self.assertEqual(["test_canary.py", "tests/tools/test_calc.py"], asked)

    def test_a_reach_that_fails_its_measurement_canary_stops_the_run_before_any_suite(self) -> None:
        checked: list[object] = []

        def unmeasured(reach: object) -> str:
            checked.append(reach)
            return "the reach run no longer names the line a process its test started ran with the canary suite's test"

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository"
            FIXTURE.copy(root)
            gate = Gate(root, "main", 5, 2, GitClient(), stub_generator, refuse_reach, measure=unmeasured)
            with self.assertRaisesRegex(RuntimeError, "a process its test started"):
                gate.report()
            self.assertEqual(1, git(root, "worktree", "list", "--porcelain").count("worktree "))
        # The canary checks the run's own reach runner, which measures no suite once it fails.
        self.assertEqual([refuse_reach], checked)


class SplitRunFixtures(unittest.TestCase):
    """A run split across jobs as the workflow splits it: the select step, a Linux leg and a Windows leg each in its
    own run of the gate, and the join, over a fixture repository whose module imports a platform module."""

    def legs(self, root: Path, folder: Path, windows: SuiteRunner) -> None:
        """Run each leg as its own job would: the Linux leg with the real suite runner, the Windows leg with
        `windows`."""
        for leg, run in ((LINUX_LEG, run_suite), (WINDOWS_LEG, windows)):
            gate = Gate(root, "main", 5, 2, GitClient(), stub_generator, stub_reach, run, measure=measured)
            with mock.patch.object(platform_support, "PLATFORM_NAME", leg):
                found = gate.leg(read_selection(folder / "mutants.json"))
            (folder / f"outcomes-{leg.casefold()}.json").write_text(json.dumps(leg_record(found)), encoding="utf-8")

    def test_a_mutant_that_survives_the_linux_leg_and_the_windows_leg_kills_reads_as_killed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository"
            FIXTURE.copy(root)
            change_calc(root, CALC + "\n\ndef probe():\n    import device_names\n")
            # A folder whose parent does not exist yet, as the workflow's does not.
            folder = Path(temporary) / "handed" / "on"
            outputs = Path(temporary) / "outputs.txt"
            gate = Gate(root, "main", 5, 2, GitClient(), stub_generator, refuse_reach)
            with mock.patch("sys.stdout", io.StringIO()) as printed:
                mutation_gate.select_step(gate, folder, {"GITHUB_OUTPUT": str(outputs)})
            self.assertEqual(
                "No earlier finished verdict of this pull request was found, so the mutants run\n"
                "tools/calc.py: 2 mutants, run on Linux, Windows\n"
                "The Linux leg's reach runs in 1 shard\nThe Windows leg's reach runs in 1 shard\n",
                printed.getvalue(),
            )
            calc = ("tests/tools/test_calc.py",)
            self.assertEqual({LINUX_LEG: (calc,), WINDOWS_LEG: (calc,)}, read_selection(folder / "mutants.json").reach)
            asked: list[str] = []

            def windows(tree: Path, suite: str, timeout: float, tests: Sequence[str]) -> str:
                asked.append(suite)
                return KILLED

            self.legs(root, folder, windows)
            result = mutation_gate.join(folder)
            step_outputs = outputs.read_text(encoding="utf-8")
        self.assertEqual("linux_reach=[1]\nwindows_reach=[1]\n", step_outputs)
        self.assertTrue(result.finished)
        self.assertIn(
            "| `tools/calc.py` | Linux, Windows | 10 | 2 | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 100% (2 of 2) |", result.text
        )
        self.assertIn("- Modules changed since `main`: 1; mutants made by mutmut (a test's generator) on", result.text)
        self.assertIn(
            "- Line 6: `return a * 2` became `return a * 3`; killed on Windows by `tests/tools/test_calc.py`, "
            "survived on Linux\n",
            result.text,
        )
        self.assertNotIn("surviving", result.text)
        self.assertEqual(["tests/tools/test_calc.py"] * 2, asked)

    def test_a_module_off_the_windows_rule_runs_on_linux_alone_and_needs_no_windows_outcomes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository"
            FIXTURE.copy(root)
            folder = Path(temporary) / "handed on"
            outputs = Path(temporary) / "outputs.txt"
            gate = Gate(root, "main", 5, 2, GitClient(), stub_generator, refuse_reach)
            # A rerun of the step writes into the folder it already made.
            for _ in range(2):
                outputs.unlink(missing_ok=True)
                mutation_gate.select_step(gate, folder, {"GITHUB_OUTPUT": str(outputs)})
            linux = Gate(root, "main", 5, 2, GitClient(), stub_generator, stub_reach, measure=measured)
            with mock.patch.object(platform_support, "PLATFORM_NAME", LINUX_LEG):
                found = linux.leg(read_selection(folder / "mutants.json"))
            with mock.patch.object(platform_support, "PLATFORM_NAME", WINDOWS_LEG):
                nothing = linux.leg(read_selection(folder / "mutants.json"))
            (folder / "outcomes-linux.json").write_text(json.dumps(leg_record(found)), encoding="utf-8")
            text = mutation_gate.join(folder).text
            step_outputs = outputs.read_text(encoding="utf-8")
        self.assertEqual("linux_reach=[1]\nwindows_reach=[]\n", step_outputs)
        self.assertEqual(LegRun(WINDOWS_LEG, 5, 0.0, 0, {}, {}, []), nothing)
        self.assertIn("| `tools/calc.py` | Linux | 6 | 2 | 1 | 0 | 0 | 1 | 0 | 0 | 0 | 50% (1 of 2) |", text)

    def test_a_leg_at_another_commit_than_the_select_steps_or_without_one_stops_before_any_suite(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository"
            FIXTURE.copy(root)
            folder = Path(temporary) / "handed on"
            mutation_gate.select_step(Gate(root, "main", 5, 2, GitClient(), stub_generator, refuse_reach), folder, {})
            selected = read_selection(folder / "mutants.json")
            tested = git(root, "rev-parse", "HEAD").strip()
            self.assertEqual(tested, selected.head)
            change_calc(root, CALC + "\n")
            head = git(root, "rev-parse", "HEAD").strip()
            gate = Gate(root, "main", 5, 2, GitClient(), stub_generator, refuse_reach, measure=measured)
            with (
                mock.patch.object(platform_support, "PLATFORM_NAME", LINUX_LEG),
                self.assertRaisesRegex(
                    RuntimeError,
                    rf"^HEAD is {head}, not {tested}, the commit the select step made the mutants at, so this leg's "
                    r"suites would judge them at another commit$",
                ),
            ):
                gate.leg(selected)
            with (
                mock.patch.object(platform_support, "PLATFORM_NAME", LINUX_LEG),
                self.assertRaisesRegex(
                    RuntimeError, r"^mutants.json records no commit the select step made its mutants at$"
                ),
            ):
                gate.leg(replace(selected, head=""))

    def test_a_leg_whose_module_is_not_the_text_its_mutants_were_made_from_stops_before_any_suite(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository"
            FIXTURE.copy(root)
            folder = Path(temporary) / "handed on"
            mutation_gate.select_step(Gate(root, "main", 5, 2, GitClient(), stub_generator, refuse_reach), folder, {})
            selected = read_selection(folder / "mutants.json")
            (chosen,) = selected.modules
            ran: list[str] = []

            def run(tree: Path, suite: str, timeout: float, tests: Sequence[str]) -> str:
                ran.append(suite)
                return PASSED

            def measure(reach: ReachRunner) -> str | None:
                ran.append("the measurement canary")
                return None

            gate = Gate(root, "main", 5, 2, GitClient(), stub_generator, stub_reach, run, measure=measure)
            length = len((root / chosen.module).read_bytes().decode("utf-8"))
            past = replace(chosen.mutants[0], change=Change(length - 1, length + 1, "x"))
            for changed, message in (
                (
                    replace(chosen, digest="ab" * 32),
                    r"^tools/calc.py at HEAD is not the text the run made its mutants from: check out the commit the "
                    r"run tested$",
                ),
                (
                    replace(chosen, digest=""),
                    r"^mutants.json records no digest of tools/calc.py, so it cannot be checked$",
                ),
                (
                    replace(chosen, mutants=(chosen.mutants[0], past)),
                    r"^mutants.json records a change of tools/calc.py past the end of the text it was made from$",
                ),
            ):
                written: list[LegRun] = []
                with (
                    mock.patch.object(platform_support, "PLATFORM_NAME", LINUX_LEG),
                    self.assertRaisesRegex(RuntimeError, message),
                ):
                    gate.leg(replace(selected, modules=(changed,)), record=written.append)
                self.assertEqual(([], []), (ran, written))
            # A change that ends at the text's end is one the select step can record.
            at_end = replace(chosen.mutants[0], change=Change(length, length, "\n"))
            with (
                mock.patch.object(platform_support, "PLATFORM_NAME", LINUX_LEG),
                mock.patch("sys.stdout", io.StringIO()),
            ):
                gate.leg(replace(selected, modules=(replace(chosen, mutants=(at_end,)),)))
            self.assertIn("the measurement canary", ran)

    def test_the_select_step_selects_nothing_without_a_module_and_stops_on_a_failed_generator_canary(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository"
            FIXTURE.copy(root)
            with self.assertRaisesRegex(RuntimeError, "no longer turns"):
                Gate(root, "main", 5, 2, GitClient(), lambda module, source, lines: [], refuse_reach).selection()
            git(root, "switch", "--quiet", "-c", "documentation", "main")
            (root / "docs.md").write_text("only documentation\n", encoding="utf-8")
            git(root, "add", ".")
            git(root, "commit", "--quiet", "-m", "docs")
            selected = Gate(root, "main", 5, 2, GitClient(), stub_generator, refuse_reach).selection()
        self.assertEqual(Selected("main", "(a test's generator)", ()), selected)

    def test_the_mutmut_release_is_named_only_when_mutmut_makes_the_mutants(self) -> None:
        git_client = mock.create_autospec(GitClient, instance=True)
        with mock.patch("importlib.metadata.version", return_value="9.9.9") as version:
            self.assertEqual("9.9.9", Gate(Path(), "main", 1, 1, git_client).version())
            self.assertEqual("(a test's generator)", Gate(Path(), "main", 1, 1, git_client, line_generator).version())
        version.assert_called_once_with("mutmut")

    def test_a_missing_selection_stops_the_join_and_a_needed_legs_missing_outcomes_leave_its_mutants_not_run(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            with self.assertRaisesRegex(RuntimeError, "the select job wrote no mutants.json"):
                mutation_gate.join(folder)
            platform = SelectedModule(PATH_MODULE, 1, (TEXTUAL,), (), True)
            (folder / "mutants.json").write_text(
                json.dumps(selection_record(Selected("origin/main", "3.8.0", (platform,)))), encoding="utf-8"
            )
            linux = LegRun(LINUX_LEG, 40, 1.0, 1, {PATH_MODULE: [Outcome(TEXTUAL, SURVIVED, ("t",))]}, {}, [])
            (folder / "outcomes-linux.json").write_text(json.dumps(leg_record(linux)), encoding="utf-8")
            result = mutation_gate.join(folder)
            self.assertFalse(result.finished)
            self.assertTrue(
                result.text.startswith(
                    "**Unfinished, so not a verdict:** shard 1 of the Windows leg stopped before its end, so the "
                    "mutants it had not reached did not run: 1 of the 1 mutants "
                    "of `tools/paths.py` did not run on Windows. Read its log, and rerun the gate.\n"
                ),
                result.text,
            )
            self.assertIn(
                "- On Linux, 1 workers ran for 0 of its 40 minutes; on Windows, which left no record", result.text
            )
            (folder / "mutants.json").write_text(
                json.dumps(selection_record(Selected("origin/main", "3.8.0", ()))), encoding="utf-8"
            )
            self.assertEqual(no_module_line("origin/main"), mutation_gate.join(folder).text)

    def test_the_steps_write_their_files_and_the_join_fails_an_unfinished_run(self) -> None:
        platform = SelectedModule(PATH_MODULE, 1, (TEXTUAL,), (), True)
        plain = SelectedModule("tools/calc.py", 1, (mutant(1),), (), False)
        empty = SelectedModule("tools/none.py", 1, (), (), False)
        selected = Selected("origin/main", "3.8.0", (platform, plain, empty))
        unfinished = LegRun(WINDOWS_LEG, 40, 1.0, 1, {PATH_MODULE: [Outcome(TEXTUAL, NOT_RUN)]}, {}, [])
        log = FlushRecorder()
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary) / "folder"
            with mock.patch.object(Gate, "selection", return_value=selected), mock.patch("sys.stdout", log):
                self.assertEqual(0, mutation_gate.main(["select", str(folder)], {}))
            # Each module's line names only the legs that run it, and each reaches the log as it is written.
            lines = [
                "No earlier finished verdict of this pull request was found, so the mutants run\n",
                "tools/paths.py: 1 mutants, run on Linux, Windows\n",
                "tools/calc.py: 1 mutants, run on Linux\n",
                "tools/none.py: 0 mutants, run on no leg\n",
                # A selection made here deals no reach.
                "The Linux leg's reach runs in 0 shards\n",
                "The Windows leg's reach runs in 0 shards\n",
            ]
            self.assertEqual(["".join(lines[: index + 1]) for index in range(len(lines))], log.flushed)
            self.assertEqual(selected, read_selection(folder / "mutants.json"))
            with (
                mock.patch.object(Gate, "leg", return_value=unfinished) as leg,
                mock.patch.object(platform_support, "PLATFORM_NAME", WINDOWS_LEG),
                mock.patch("sys.stdout", io.StringIO()),
            ):
                self.assertEqual(0, mutation_gate.main(["leg", str(folder)], {}))
            # The whole leg, as a local run writes it, measures its own reach.
            leg.assert_called_once_with(selected, 0, mock.ANY, None)
            self.assertEqual(unfinished, read_leg(folder / "outcomes-windows.json", selected, WINDOWS_LEG))
            linux_outcomes = {
                PATH_MODULE: [Outcome(TEXTUAL, SURVIVED, ("t",))],
                "tools/calc.py": [Outcome(mutant(1), KILLED, ("t",))],
            }
            linux = LegRun(LINUX_LEG, 40, 1.0, 1, linux_outcomes, {}, [])
            (folder / "outcomes-linux.json").write_text(json.dumps(leg_record(linux)), encoding="utf-8")
            summary_file = Path(temporary) / "summary.md"
            with mock.patch("sys.stdout", io.StringIO()) as printed:
                code = mutation_gate.main(["join", str(folder)], {"GITHUB_STEP_SUMMARY": str(summary_file)})
            written = summary_file.read_text(encoding="utf-8")
        self.assertEqual(1, code)
        self.assertTrue(written.startswith("**Unfinished, so not a verdict:**"))
        self.assertIn("::error title=Mutation gate unfinished::", printed.getvalue())


class QueueFixtures(unittest.TestCase):
    """Two changed modules sharing one queue, with a suite run that takes the whole cap."""

    def test_a_later_module_is_not_starved_when_an_earlier_modules_mutants_take_the_cap(self) -> None:
        source = "x = 1\ny = 2\nz = 3\n"
        modules = ["tools/a.py", "tools/b.py"]
        now = [0.0]
        both_started = threading.Barrier(2, timeout=30)

        def run(tree: Path, suite: str, timeout: float, tests: Sequence[str]) -> str:
            # Both workers' first mutants start before either finishes, and the first to finish ends the cap.
            both_started.wait()
            now[0] = 10_000.0
            return PASSED

        def reach(tree: Path, suite: str, measured: object, timeout: float) -> Reach:
            return Reach(1.0, dict.fromkeys(modules, frozenset({1, 2, 3})))

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            trees = [root / "tree-1", root / "tree-2"]
            for tree in trees:
                (tree / "tools").mkdir(parents=True)
                for module in modules:
                    (tree / module).write_text(source, encoding="utf-8")
            git = mock.create_autospec(GitClient, instance=True)
            git.output.return_value = "@@ -0,0 +1,3 @@\n+x = 1\n+y = 2\n+z = 3\n"
            gate = Gate(root, "main", 1, 2, git, line_generator, reach, run, lambda: now[0], measured)
            with mock.patch.object(mutation_gate, "reached_suites", return_value=[root / "tests" / "test_x.py"]):
                report = gate.mutate(trees, modules, 0.0)
        tested = {module.module: counts(module.outcomes)[SURVIVED] for module in report.modules}
        self.assertEqual({"tools/a.py": 1, "tools/b.py": 1}, tested)
        self.assertTrue(all(module.cut_short for module in report.modules))
        self.assertTrue(summary(report).startswith("**Unfinished, so not a verdict:**"))


class FlushRecorder(io.StringIO):
    """A standard output that records what was written when each flush came."""

    def __init__(self) -> None:
        super().__init__()
        self.flushed: list[str] = []

    @override
    def flush(self) -> None:
        self.flushed.append(self.getvalue())


@pytest.mark.parametrize(
    ("result", "code", "annotation"),
    [
        (mutation_gate.Result("## Mutation gate\n\nall ran\n"), 0, None),
        (
            mutation_gate.Result("**Unfinished, so not a verdict:** cut\n\n## Mutation gate\n", False),
            1,
            "::error title=Mutation gate unfinished::**Unfinished, so not a verdict:** cut\n",
        ),
    ],
)
def test_an_unfinished_run_fails_the_job_with_an_annotation_after_writing_its_summary(
    result: mutation_gate.Result, code: int, annotation: str | None, tmp_path: Path
) -> None:
    summary_file = tmp_path / "summary.md"
    output = FlushRecorder()
    with mock.patch.object(mutation_gate.Gate, "report", return_value=result), mock.patch("sys.stdout", output):
        assert code == mutation_gate.main([], {"GITHUB_STEP_SUMMARY": str(summary_file), "VALIDATION_JOBS": "1"})
    printed = output.getvalue()
    assert printed.startswith(result.text)
    assert printed.removeprefix(result.text) == (annotation or "")
    # The summary, and then the annotation, each reach the log before anything printed after them.
    assert output.flushed == [result.text, *([printed] if annotation else [])]
    assert result.text in summary_file.read_text(encoding="utf-8")


def test_the_base_defaults_to_the_pull_requests_base_branch() -> None:
    assert mutation_gate.parse_arguments([], {"GITHUB_BASE_REF": "release"}).base == "origin/release"
    assert mutation_gate.parse_arguments([], {}).base == "origin/main"
    assert mutation_gate.parse_arguments([], {}).minutes == 40
    assert mutation_gate.parse_arguments(["--minutes", "7"], {}).minutes == 7


# int() read "1_0" as 10 minutes and an Arabic-Indic three as 3.
@pytest.mark.parametrize("value", ["0", "-1", "1_0", " 7", "7.5", chr(0x0663)])
def test_minutes_are_a_whole_number_of_at_least_one_in_ascii_digits(
    value: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exited:
        mutation_gate.parse_arguments([f"--minutes={value}"], {})
    assert exited.value.code == 2
    assert (
        capsys.readouterr()
        .err.splitlines()[-1]
        .endswith(f"error: argument --minutes: must be a whole number of at least 1 in ASCII digits, not {value!r}")
    )


POLICY_SOURCE = "def problems(a, b):\n    return a + b\n"
POLICY_SUITE = """import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import policy


def test_problems() -> None:
    assert policy.problems(2, 3) == 5
"""


def test_a_changed_validation_policy_is_mutated_and_its_fixture_suite_kills_the_mutant() -> None:
    asked: list[str] = []

    def reach(tree: Path, suite: str, modules: object, timeout: float) -> Reach:
        asked.append(suite)
        return Reach(1.0, {"tests/validation/policy.py": frozenset({1, 2})})

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary) / "repository"
        (root / "tests" / "validation").mkdir(parents=True)
        (root / "README.md").write_text("fixture\n", encoding="utf-8")
        git(root, "init", "--quiet", "--initial-branch=main")
        git(root, "add", ".")
        git(root, "commit", "--quiet", "-m", "base")
        git(root, "switch", "--quiet", "-c", "feature")
        (root / "tests" / "validation" / "policy.py").write_text(POLICY_SOURCE, encoding="utf-8")
        (root / "tests" / "validation" / "test_policy.py").write_text(POLICY_SUITE, encoding="utf-8")
        git(root, "add", ".")
        git(root, "commit", "--quiet", "-m", "policy")
        result = Gate(root, "main", 5, 2, GitClient(), stub_generator, reach, measure=measured).report()
    assert result.finished
    assert asked == ["tests/validation/test_policy.py"]
    assert (
        f"| `tests/validation/policy.py` | {HOST} | 2 | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 100% (1 of 1) |" in result.text
    )


def test_a_change_with_no_module_names_the_policies_among_the_folders_it_mutates() -> None:
    assert no_module_line("origin/main") == (
        "**Mutation gate:** no Python module under `deployer/`, `tools/`, a skill's `scripts/`, or "
        "`tests/validation/`, and no validation program directly under `tests/`, changed since `origin/main`, so no "
        "mutant ran.\n"
    )


def test_a_mutants_estimate_is_its_first_suites_time_shared_by_the_tests_it_runs() -> None:
    lines = {"tools/calc.py": frozenset({3})}
    named = {"tools/calc.py": {3: frozenset({"tests/fast.py::a", "tests/fast.py::b"})}}
    reach = {"tests/fast.py": Reach(4.0, lines, named, 8), "tests/slow.py": Reach(100.0, lines)}
    # The fastest suite runs first, and two of its eight tests run against the mutant.
    assert estimated_seconds(mutant(3), reach) == 1.0
    # A suite that runs whole counts whole, and so does one pytest could not list, which runs whole.
    assert estimated_seconds(mutant(3), {"tests/fast.py": Reach(4.0, lines)}) == 4.0
    assert estimated_seconds(mutant(3), {"tests/fast.py": Reach(4.0, lines, named, 0)}) == 4.0
    # A mutant no suite reached runs nothing.
    assert estimated_seconds(mutant(9), reach) == 0.0


@pytest.mark.parametrize(
    ("needed", "available", "moved"),
    [
        ({"a": 10.0, "b": 20.0}, 30.0, []),
        ({"a": 40.0, "b": 30.0, "c": 5.0}, 50.0, ["a"]),
        ({"a": 40.0, "b": 30.0, "c": 25.0}, 30.0, ["a", "b"]),
        ({"b": 20.0, "a": 20.0}, 25.0, ["a"]),
        # The costliest goes first even when its name sorts last.
        ({"a": 5.0, "b": 40.0}, 10.0, ["b"]),
        ({"a": 100.0}, 50.0, ["a"]),
        ({}, 0.0, []),
    ],
)
def test_the_modules_to_split_are_the_costliest_until_the_rest_fit(
    needed: dict[str, float], available: float, moved: list[str]
) -> None:
    assert modules_to_split(needed, available) == moved


@pytest.mark.parametrize(
    ("needed", "available", "advice"),
    [
        (
            {"tools/a.py": 3000.0, "tools/b.py": 1200.0, "tools/c.py": 600.0},
            2400.0,
            "need 80 worker-minutes once its reach was measured, each at its first suite's unmutated time, and its cap "
            "left 40 worker-minutes, so split the change to `tools/a.py` (50 worker-minutes), whose changed lines "
            "alone need more than that.",
        ),
        (
            {"tools/a.py": 1800.0, "tools/b.py": 1200.0},
            2400.0,
            "need 50 worker-minutes once its reach was measured, each at its first suite's unmutated time, and its cap "
            "left 40 worker-minutes, so move `tools/a.py` (30 worker-minutes) into a pull request of its own.",
        ),
        (
            {"tools/a.py": 3000.0, "tools/b.py": 800.0, "tools/c.py": 700.0},
            1000.0,
            "need 75 worker-minutes once its reach was measured, each at its first suite's unmutated time, and its "
            "cap left 17 worker-minutes, so move `tools/b.py` (13 worker-minutes) into a pull request of its own and "
            "split the change to `tools/a.py` (50 worker-minutes), whose changed lines alone need more than that.",
        ),
        # A module that needs exactly what the leg had fits alone, so it moves rather than splits.
        (
            {"tools/a.py": 2400.0, "tools/b.py": 600.0},
            2400.0,
            "need 50 worker-minutes once its reach was measured, each at its first suite's unmutated time, and its cap "
            "left 40 worker-minutes, so move `tools/a.py` (40 worker-minutes) into a pull request of its own.",
        ),
        (
            {"tools/a.py": 1000.0, "tools/b.py": 900.0, "tools/c.py": 800.0},
            1000.0,
            "need 45 worker-minutes once its reach was measured, each at its first suite's unmutated time, and its cap "
            "left 17 worker-minutes, so move `tools/a.py` (17 worker-minutes), `tools/b.py` (15 worker-minutes) into "
            "pull requests of their own.",
        ),
        (
            {"tools/a.py": 2000.0, "tools/b.py": 1500.0, "tools/c.py": 100.0},
            1000.0,
            "need 60 worker-minutes once its reach was measured, each at its first suite's unmutated time, and its cap "
            "left 17 worker-minutes, so split the change to `tools/a.py` (33 worker-minutes), `tools/b.py` (25 "
            "worker-minutes), whose changed lines alone need more than that.",
        ),
    ],
)
def test_a_leg_too_large_for_its_cap_names_the_modules_to_move_and_those_to_split(
    needed: dict[str, float], available: float, advice: str
) -> None:
    leg = LegRun(WINDOWS_LEG, 40, 0.0, 4, {}, {}, [], needed, available)
    assert too_large_line(leg) == f"Too large for the Windows leg's cap: its mutants were estimated to {advice}"


def test_a_leg_whose_mutants_fit_its_cap_gives_no_advice() -> None:
    assert too_large_line(LegRun(LINUX_LEG, 40, 0.0, 4, {}, {}, [], {"tools/a.py": 2400.0}, 2400.0)) is None
    assert too_large_line(LegRun(LINUX_LEG, 40, 0.0, 0, {}, {}, [])) is None


def test_a_cap_leaves_its_time_left_times_its_workers_and_none_once_it_is_past() -> None:
    assert mutation_gate.left_worker_seconds(120.0, 30.0, 2) == 180.0
    assert mutation_gate.left_worker_seconds(60.0, 90.0, 2) == 0.0
    assert mutation_gate.left_worker_seconds(60.0, 60.0, 4) == 0.0


def test_worker_minutes_are_rounded_and_one_is_singular() -> None:
    assert [mutation_gate.worker_minutes(seconds) for seconds in (60.0, 89.0, 90.0, 0.0)] == [
        "1 worker-minute",
        "1 worker-minute",
        "2 worker-minutes",
        "0 worker-minutes",
    ]


def test_a_leg_warns_before_its_mutants_run_when_they_need_more_than_its_cap_left() -> None:
    source = "x = 1\ny = 2\nz = 3\n"
    started: list[str] = []

    def run(tree: Path, suite: str, timeout: float, tests: Sequence[str]) -> str:
        started.append(printed.getvalue())
        return PASSED

    def reach(tree: Path, suite: str, measured: object, timeout: float) -> Reach:
        return Reach(100.0, {"tools/a.py": frozenset({1, 2, 3})})

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        tree = root / "tree-1"
        (tree / "tools").mkdir(parents=True)
        (tree / "tools" / "a.py").write_text(source, encoding="utf-8")
        git_client = mock.create_autospec(GitClient, instance=True)
        git_client.output.return_value = "@@ -0,0 +1,3 @@\n+x = 1\n+y = 2\n+z = 3\n"
        gate = Gate(root, "main", 1, 1, git_client, line_generator, reach, run, lambda: 0.0, measured)
        with (
            mock.patch.object(mutation_gate, "reached_suites", return_value=[root / "tests" / "test_x.py"]),
            mock.patch("sys.stdout", io.StringIO()) as printed,
        ):
            report = gate.mutate([tree], ["tools/a.py"], 0.0)
    (leg,) = report.legs
    assert leg.needed == {"tools/a.py": 300.0}
    assert leg.available == 60.0
    warning = (
        f"::warning title=Mutation gate too large::Too large for the {HOST} leg's cap: its mutants were estimated to "
        "need 5 worker-minutes"
    )
    # The warning is in the log, after the reach pass's lines, before the first mutant runs.
    assert started
    assert started[0].splitlines()[-1].startswith(warning)


def test_a_leg_whose_mutants_fit_what_its_cap_left_gives_no_warning() -> None:
    def run(tree: Path, suite: str, timeout: float, tests: Sequence[str]) -> str:
        return PASSED

    def reach(tree: Path, suite: str, measured: object, timeout: float) -> Reach:
        return Reach(1.0, {"tools/a.py": frozenset({1})})

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        tree = root / "tree-1"
        (tree / "tools").mkdir(parents=True)
        (tree / "tools" / "a.py").write_text("x = 1\n", encoding="utf-8")
        git_client = mock.create_autospec(GitClient, instance=True)
        git_client.output.return_value = "@@ -0,0 +1 @@\n+x = 1\n"
        gate = Gate(root, "main", 1, 1, git_client, line_generator, reach, run, lambda: 0.0, measured)
        with (
            mock.patch.object(mutation_gate, "reached_suites", return_value=[root / "tests" / "test_x.py"]),
            mock.patch("sys.stdout", io.StringIO()) as printed,
        ):
            report = gate.mutate([tree], ["tools/a.py"], 0.0)
    assert (report.legs[0].needed, report.legs[0].available) == ({"tools/a.py": 1.0}, 60.0)
    assert "::warning" not in printed.getvalue()


def test_a_whole_run_on_this_machine_counts_its_own_timeout_as_timed_out() -> None:
    def run(tree: Path, suite: str, timeout: float, tests: Sequence[str]) -> str:
        return TIMED_OUT

    def reach(tree: Path, suite: str, measured: object, timeout: float) -> Reach:
        return Reach(1.0, {"tools/a.py": frozenset({1})})

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        tree = root / "tree-1"
        (tree / "tools").mkdir(parents=True)
        (tree / "tools" / "a.py").write_text("x = 1\n", encoding="utf-8")
        git_client = mock.create_autospec(GitClient, instance=True)
        git_client.output.return_value = "@@ -0,0 +1 @@\n+x = 1\n"
        gate = Gate(root, "main", 1, 1, git_client, line_generator, reach, run, lambda: 0.0, measured)
        with (
            mock.patch.object(mutation_gate, "reached_suites", return_value=[root / "tests" / "test_x.py"]),
            mock.patch("sys.stdout", io.StringIO()),
        ):
            report = gate.mutate([tree], ["tools/a.py"], 0.0)
    assert unfinished_line(report) is None
    assert [outcome.status for outcome in report.modules[0].outcomes] == [TIMED_OUT]
    assert "| `tools/a.py` | " + f"{HOST} | 1 | 1 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 100% (1 of 1) |" in summary(report)


def too_large_report(status: str) -> Report:
    selected = Selected(
        "origin/main", "3.8.0", (SelectedModule("tools/a.py", 1, (mutant(1, "tools/a.py"),), (), False),)
    )
    outcome = Outcome(mutant(1, "tools/a.py"), status, () if status == NOT_RUN else ("t",))
    leg = LegRun(LINUX_LEG, 40, 2400.0, 4, {"tools/a.py": [outcome]}, {}, [], {"tools/a.py": 6000.0}, 4800.0)
    return joined(selected, [leg])


def test_an_unfinished_runs_summary_gives_the_advice_under_its_first_line_and_a_finished_ones_does_not() -> None:
    lines = summary(too_large_report(NOT_RUN)).splitlines()
    assert lines[0].startswith("**Unfinished, so not a verdict:**")
    assert lines[1:4] == ["", too_large_line(too_large_report(NOT_RUN).legs[0]), ""]
    assert lines[4] == "## Mutation gate"
    assert "Too large" not in summary(too_large_report(KILLED))


LEG_STATUSES = (KILLED, TIMED_OUT, SURVIVED, NOT_REACHED, NOT_RUN, ERRORED)


JUDGED_WITHOUT = (None, "unmeasured_suites", "failed_suites")


def judged_without(listed: str | None) -> tuple[dict[str, str], list[str]]:
    """A leg's failed and unmeasured suites, with one suite in the list `listed` names, the suite a mutant then ran
    against none of: one whose reach went unmeasured, or one that failed unmutated."""
    failed = {"f": "failed unmutated with exit code 1"} if listed == "failed_suites" else {}
    return failed, ["u"] if listed == "unmeasured_suites" else []


def unjudged_report(status: str, other: str | None, listed: str | None) -> tuple[Report, LegRun]:
    """A run whose Linux leg left the one mutant `status`, the Windows leg `other` when it ran the module too, and the
    Linux leg's suite judged nothing with in the list `listed` names, as judged_without lists it."""
    selected = Selected("origin/main", "3.8.0", (SelectedModule(PATH_MODULE, 1, (TEXTUAL,), (), other is not None),))
    linux = LegRun(LINUX_LEG, 40, 1.0, 1, {PATH_MODULE: [Outcome(TEXTUAL, status)]}, *judged_without(listed))
    legs = [linux]
    if other is not None:
        legs.append(LegRun(WINDOWS_LEG, 40, 1.0, 1, {PATH_MODULE: [Outcome(TEXTUAL, other)]}, {}, []))
    return joined(selected, legs), linux


@pytest.mark.parametrize(
    ("status", "other", "listed"),
    list(itertools.product(LEG_STATUSES, (*LEG_STATUSES, None), JUDGED_WITHOUT)),
)
def test_a_local_run_runs_again_only_what_the_leg_left_without_a_verdict(
    status: str, other: str | None, listed: str | None
) -> None:
    report, linux = unjudged_report(status, other, listed)
    # A CI timeout is run again like a mutant not run, and only a kill on the other leg settles the mutant, since that
    # leg's CI timeout is unconfirmed too. A suite that failed unmutated might have killed a survivor or an unreached
    # mutant as surely as one whose reach went unmeasured, as a resumed local run reads it too.
    left = status in (NOT_RUN, ERRORED, TIMED_OUT) or (listed is not None and status in (SURVIVED, NOT_REACHED))
    expected = {PATH_MODULE: [0]} if left and other != KILLED else {}
    assert unjudged(report, linux) == expected


def test_a_local_run_of_one_leg_passes_over_a_module_only_the_other_leg_runs() -> None:
    platform = SelectedModule(PATH_MODULE, 1, (TEXTUAL,), (), True)
    plain = SelectedModule("tools/calc.py", 1, (mutant(1),), (), False)
    selected = Selected("origin/main", "3.8.0", (platform, plain))
    linux = LegRun(
        LINUX_LEG,
        40,
        1.0,
        1,
        {PATH_MODULE: [Outcome(TEXTUAL, SURVIVED, ("t",))], "tools/calc.py": [Outcome(mutant(1), NOT_RUN)]},
        {},
        [],
    )
    windows = LegRun(WINDOWS_LEG, 40, 1.0, 1, {PATH_MODULE: [Outcome(TEXTUAL, NOT_RUN)]}, {}, [])
    report = joined(selected, [linux, windows])
    assert unjudged(report, windows) == {PATH_MODULE: [0]}
    assert unjudged(report, linux) == {"tools/calc.py": [0]}


def ci_run(
    root: Path,
    folder: Path,
    outcomes: Callable[[tuple[Mutant, ...]], list[Outcome]],
    unmeasured: Sequence[str] = (),
    failed: Mapping[str, str] | None = None,
) -> None:
    """The select step of a CI run over the fixture repository, and its Linux leg's record holding `outcomes` of the
    module's mutants, with the reach of `unmeasured` left unmeasured and the suites `failed` names failed unmutated."""
    mutation_gate.select_step(Gate(root, "main", 5, 2, GitClient(), stub_generator, refuse_reach), folder, {})
    (chosen,) = read_selection(folder / "mutants.json").modules
    record = LegRun(
        LINUX_LEG, 40, 2400.0, 4, {"tools/calc.py": outcomes(chosen.mutants)}, dict(failed or {}), list(unmeasured)
    )
    (folder / "outcomes-linux.json").write_text(json.dumps(leg_record(record)), encoding="utf-8")
    # A run's artifacts downloaded afresh hold no local run.
    (folder / "local-linux.json").unlink(missing_ok=True)


class UnrunFixtures(unittest.TestCase):
    """A local run of the mutants a CI run's Linux leg left without a verdict, over the fixture repository, with the
    reach stubbed and the suite runner recording which mutant it ran against."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "repository"
        self.folder = Path(temporary.name) / "run artifacts"
        FIXTURE.copy(self.root)
        self.seen: list[str] = []
        platform = mock.patch.object(platform_support, "PLATFORM_NAME", LINUX_LEG)
        platform.start()
        self.addCleanup(platform.stop)

    def run_suite(self, tree: Path, suite: str, timeout: float, tests: Sequence[str]) -> str:
        """Pass every suite, recording the mutation of the module the suite ran against."""
        text = (tree / "tools" / "calc.py").read_text(encoding="utf-8")
        self.seen.append(next(line.strip() for line in text.splitlines() if " - " in line or " * 3" in line))
        return PASSED

    def gate(self, clock: Callable[[], float] = time.monotonic) -> Gate:
        return Gate(self.root, "main", 5, 2, GitClient(), stub_generator, stub_reach, self.run_suite, clock, measured)

    def unrun(self, gate: Gate | None = None) -> LegRun:
        with mock.patch("sys.stdout", io.StringIO()):
            completed = (gate or self.gate()).unrun(self.folder)
        if completed.local:
            record = local_record(LINUX_LEG, completed.local)
            (self.folder / "local-linux.json").write_text(json.dumps(record), encoding="utf-8")
        return completed

    def test_the_local_runs_worktrees_lie_in_the_temporary_directory_private_folder_judged(self) -> None:
        ci_run(self.root, self.folder, lambda mutants: [Outcome(mutant, NOT_RUN) for mutant in mutants])
        with recording_temporary_folders() as calls:
            self.unrun()
        self.assertEqual([True, True], judged_folder_calls(calls, "mutation-gate-"))

    def test_only_the_mutant_the_leg_left_not_run_runs_and_the_kill_the_leg_made_is_kept(self) -> None:
        ci_run(
            self.root,
            self.folder,
            lambda mutants: [Outcome(mutants[0], KILLED, ("tests/elsewhere.py",), (1,)), Outcome(mutants[1], NOT_RUN)],
        )
        completed = self.unrun()
        result = mutation_gate.join(self.folder)
        self.assertEqual(["return a * 3"], self.seen)
        first, second = mutation_gate.judged_outcomes(completed)["tools/calc.py"]
        # The CI leg's own outcomes stay as it wrote them.
        self.assertEqual(NOT_RUN, completed.outcomes["tools/calc.py"][1].status)
        self.assertEqual((KILLED, ("tests/elsewhere.py",), (1,)), (first.status, first.suites, first.tests))
        self.assertEqual((SURVIVED, ("tests/tools/test_calc.py",)), (second.status, second.suites))
        self.assertEqual({"tools/calc.py": [1]}, completed.local.mutants if completed.local else None)
        # The CI leg's own figures stay its own, and the local run is named beside them.
        self.assertEqual((40, 2400.0, 4), (completed.minutes, completed.seconds, completed.workers))
        self.assertTrue(result.finished)
        self.assertIn(
            "- On Linux, 4 workers ran for 40 of its 40 minutes, and a local run on Linux then ran the 1 mutant it "
            "left without a verdict, 2 workers for 0 of its 5 minutes; a mutant ran",
            result.text,
        )
        self.assertIn("| `tools/calc.py` | Linux | 6 | 2 | 1 | 0 | 0 | 1 | 0 | 0 | 0 | 50% (1 of 2) |", result.text)

    def test_ci_timeouts_leave_the_run_unfinished_until_the_local_run_runs_them_again_under_its_own_limits(
        self,
    ) -> None:
        ci_run(
            self.root,
            self.folder,
            lambda mutants: [Outcome(mutant, TIMED_OUT, ("tests/tools/test_calc.py",)) for mutant in mutants],
        )
        before = mutation_gate.join(self.folder)
        self.assertFalse(before.finished)
        self.assertIn("| `tools/calc.py` | Linux | 6 | 2 | 0 | 0 | 2 | 0 | 0 | 0 | 0 | none tested |", before.text)
        # The local run times out on one mutant too, which confirms it, and passes the other, which a load timeout hid.
        verdicts = iter([TIMED_OUT, PASSED])
        lock = threading.Lock()

        def run(tree: Path, suite: str, timeout: float, tests: Sequence[str]) -> str:
            self.run_suite(tree, suite, timeout, tests)
            with lock:
                return next(verdicts)

        gate = Gate(self.root, "main", 5, 1, GitClient(), stub_generator, stub_reach, run, measure=measured)
        completed = self.unrun(gate)
        after = mutation_gate.join(self.folder)
        self.assertEqual(["return a - b", "return a * 3"], self.seen)
        self.assertEqual([TIMED_OUT, TIMED_OUT], [outcome.status for outcome in completed.outcomes["tools/calc.py"]])
        self.assertTrue(after.finished)
        self.assertIn("| `tools/calc.py` | Linux | 6 | 2 | 0 | 1 | 0 | 1 | 0 | 0 | 0 | 50% (1 of 2) |", after.text)

    def test_a_mutant_the_local_run_leaves_untested_is_still_not_run_and_the_run_unfinished(self) -> None:
        ci_run(self.root, self.folder, lambda mutants: [Outcome(mutant, NOT_RUN) for mutant in mutants])
        times = itertools.chain([0.0], itertools.repeat(10_000.0))
        completed = self.unrun(self.gate(lambda: next(times)))
        result = mutation_gate.join(self.folder)
        self.assertEqual([], self.seen)
        self.assertEqual(
            [NOT_RUN, NOT_RUN],
            [outcome.status for outcome in mutation_gate.judged_outcomes(completed)["tools/calc.py"]],
        )
        self.assertFalse(result.finished)
        self.assertTrue(result.text.startswith("**Unfinished, so not a verdict:**"))
        self.assertIn("The cap left these suites' reach unmeasured on the local run on Linux", result.text)

    def test_suites_the_leg_left_unmeasured_run_its_survivors_again_and_close_once_the_local_run_measured_them(
        self,
    ) -> None:
        ci_run(
            self.root,
            self.folder,
            lambda mutants: [
                Outcome(mutants[0], KILLED, ("tests/tools/test_calc.py",)),
                Outcome(mutants[1], SURVIVED, ("tests/tools/test_calc.py",)),
            ],
            ["tests/tools/test_other.py"],
        )
        self.assertFalse(mutation_gate.join(self.folder).finished)
        completed = self.unrun()
        result = mutation_gate.join(self.folder)
        self.assertEqual(["return a * 3"], self.seen)
        self.assertEqual(["tests/tools/test_other.py"], completed.unmeasured_suites)
        self.assertEqual([], completed.open_suites)
        self.assertTrue(result.finished)
        self.assertNotIn("unmeasured", result.text)

    def test_a_suite_that_failed_unmutated_on_the_leg_runs_its_survivors_again_and_closes_once_it_passes_here(
        self,
    ) -> None:
        ci_run(
            self.root,
            self.folder,
            lambda mutants: [
                Outcome(mutants[0], KILLED, ("tests/tools/test_calc.py",)),
                Outcome(mutants[1], SURVIVED, ("tests/tools/test_calc.py",)),
            ],
            failed={"tests/tools/test_other.py": "failed unmutated with exit code 1"},
        )
        held = mutation_gate.join(self.folder)
        self.assertFalse(held.finished)
        self.assertIn("`tests/tools/test_other.py` on Linux leaves 1 mutant that survived", held.text)
        completed = self.unrun()
        result = mutation_gate.join(self.folder)
        # The kill stands; only the survivor the failed suite might have killed runs again.
        self.assertEqual(["return a * 3"], self.seen)
        self.assertEqual({}, completed.failed_open)
        self.assertTrue(result.finished)
        self.assertIn("`tests/tools/test_other.py` failed unmutated with exit code 1 on Linux", result.text)

    def test_a_suite_that_failed_unmutated_in_the_local_run_leaves_its_survivors_open(self) -> None:
        ci_run(
            self.root,
            self.folder,
            lambda mutants: [Outcome(mutant, SURVIVED, ("tests/tools/test_calc.py",)) for mutant in mutants],
            failed={"tests/tools/test_other.py": "failed unmutated with exit code 1"},
        )

        def reach(tree: Path, suite: str, modules: Sequence[str], timeout: float) -> Reach | str:
            if suite.endswith("test_calc.py"):
                return "failed unmutated with exit code 2"
            return stub_reach(tree, suite, modules, timeout)

        gate = Gate(self.root, "main", 5, 2, GitClient(), stub_generator, reach, self.run_suite, measure=measured)
        completed = self.unrun(gate)
        # The leg's failed suite held both survivors open; here the one reaching suite failed too, so none ran.
        self.assertEqual({"tests/tools/test_calc.py": "failed unmutated with exit code 2"}, completed.failed_open)
        result = mutation_gate.join(self.folder)
        self.assertFalse(result.finished)
        self.assertIn("`tests/tools/test_calc.py` in the local run on Linux leaves 2 mutants", result.text)

    def ending_local_run(self, result: str | mutation_gate.ReachTimedOut) -> str:
        """The advice of the join's first line once a local run whose every reach gave `result` ended, checked by
        following it: the step refuses the ended run's leg, and completes it with its local file removed."""
        ci_run(
            self.root,
            self.folder,
            lambda mutants: [Outcome(mutant, SURVIVED, ("tests/tools/test_calc.py",)) for mutant in mutants],
            ["tests/tools/test_other.py"],
        )
        gate = Gate(
            self.root,
            "main",
            5,
            2,
            GitClient(),
            stub_generator,
            reach_giving(result),
            self.run_suite,
            measure=measured,
        )
        self.unrun(gate)
        first = mutation_gate.join(self.folder).text.splitlines()[0]
        with self.assertRaisesRegex(RuntimeError, r"^local-linux.json already completes the Linux leg: remove it"):
            self.unrun()
        (self.folder / "local-linux.json").unlink()
        self.unrun()
        self.assertTrue(mutation_gate.join(self.folder).finished)
        return first

    def test_a_reach_an_ended_local_run_left_unmeasured_is_advised_to_remove_its_file_and_run_longer(self) -> None:
        self.assertEqual(
            "**Unfinished, so not a verdict:** the reach of 1 suite was not measured in the local run on Linux, which "
            "leaves 2 mutants that survived or no measured suite reached open there. Remove `local-linux.json` from "
            "the run's folder and run the `unrun` step again with a longer `--minutes`.",
            self.ending_local_run(REACH_TIMED_OUT),
        )

    def test_a_suite_that_failed_unmutated_in_an_ended_local_run_is_advised_to_remove_its_file(self) -> None:
        self.assertEqual(
            "**Unfinished, so not a verdict:** A suite that failed unmutated ran against no mutant, so it might have "
            "killed one that survived or that no measured suite reached: `tests/tools/test_calc.py` in the local run "
            "on Linux leaves 2 mutants that survived or no measured suite reached open. Fix what the log shows each "
            "suite failed on, then rerun the gate, or remove `local-linux.json` from the run's folder and run the "
            "`unrun` step again.",
            self.ending_local_run("failed unmutated with exit code 2"),
        )

    def test_a_whole_local_run_is_advised_to_run_again_and_never_to_run_the_unrun_step(self) -> None:
        for result, advice in (
            (
                REACH_TIMED_OUT,
                "the reach of 1 suite was not measured on Linux, which leaves 2 mutants that survived or no measured "
                "suite reached open there. Rerun the gate with a longer `--minutes`.",
            ),
            (
                "failed unmutated with exit code 2",
                "A suite that failed unmutated ran against no mutant, so it might have killed one that survived or "
                "that no measured suite reached: `tests/tools/test_calc.py` on Linux leaves 2 mutants that survived "
                "or no measured suite reached open. Fix what the log shows each suite failed on, then rerun the gate.",
            ),
        ):
            with self.subTest(result=result), mock.patch("sys.stdout", io.StringIO()):
                gate = Gate(
                    self.root,
                    "main",
                    5,
                    2,
                    GitClient(),
                    stub_generator,
                    reach_giving(result),
                    self.run_suite,
                    measure=measured,
                )
                text = gate.report().text
                self.assertEqual(f"**Unfinished, so not a verdict:** {advice}", text.splitlines()[0])

    def test_a_leg_with_nothing_left_runs_nothing_and_is_written_back_as_it_was(self) -> None:
        ci_run(
            self.root, self.folder, lambda mutants: [Outcome(mutant, SURVIVED, ("tests/x.py",)) for mutant in mutants]
        )
        before = read_leg(self.folder / "outcomes-linux.json", read_selection(self.folder / "mutants.json"), LINUX_LEG)
        self.assertEqual(before, self.unrun())
        self.assertEqual([], self.seen)

    def test_a_head_that_is_not_the_commit_the_run_tested_stops_the_run_before_any_suite(self) -> None:
        ci_run(self.root, self.folder, lambda mutants: [Outcome(mutant, NOT_RUN) for mutant in mutants])
        tested = git(self.root, "rev-parse", "HEAD").strip()
        self.assertEqual(tested, read_selection(self.folder / "mutants.json").head)
        # A later commit that changes only a suite still changes what would judge the mutants.
        (self.root / "tests" / "tools" / "test_calc.py").write_text(SUITE + "\n", encoding="utf-8")
        git(self.root, "commit", "--quiet", "-am", "a later suite")
        head = git(self.root, "rev-parse", "HEAD").strip()
        with self.assertRaisesRegex(
            RuntimeError,
            rf"^HEAD is {head}, not {tested}, the commit the run tested, whose suites judged its other mutants: check "
            rf"that commit out, fetching it with `git fetch origin {tested}` if this clone lacks it, and run the step "
            r"there$",
        ):
            self.unrun()
        self.assertEqual([], self.seen)
        record = json.loads((self.folder / "mutants.json").read_text(encoding="utf-8"))
        record["head"] = ""
        (self.folder / "mutants.json").write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaisesRegex(
            RuntimeError, r"^mutants.json records no commit the run tested, so its suites cannot be matched$"
        ):
            self.unrun()

    def test_a_module_that_is_not_the_text_the_mutants_were_made_from_stops_the_run_before_any_suite(self) -> None:
        ci_run(self.root, self.folder, lambda mutants: [Outcome(mutant, NOT_RUN) for mutant in mutants])
        record = json.loads((self.folder / "mutants.json").read_text(encoding="utf-8"))
        record["modules"][0]["digest"] = "ab" * 32
        (self.folder / "mutants.json").write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaisesRegex(
            RuntimeError,
            r"^tools/calc.py at HEAD is not the text the run made its mutants from: check out the commit the run "
            r"tested$",
        ):
            self.unrun()
        self.assertEqual([], self.seen)

    def test_an_older_runs_artifacts_recording_each_mutant_as_its_modules_whole_text_stop_the_run(self) -> None:
        ci_run(self.root, self.folder, lambda mutants: [Outcome(mutant, NOT_RUN) for mutant in mutants])
        record = json.loads((self.folder / "mutants.json").read_text(encoding="utf-8"))
        (self.folder / "mutants.json").write_text(json.dumps(as_whole_texts(record)), encoding="utf-8")
        with self.assertRaises(RecordError) as refused:
            self.unrun()
        self.assertEqual(WHOLE_TEXT.format(where="mutants.json.modules[0].mutants[0]"), str(refused.exception))
        self.assertEqual([], self.seen)
        self.assertFalse((self.folder / "local-linux.json").exists())

    def test_a_completed_leg_another_platforms_leg_or_a_selection_without_digests_stops_the_run(self) -> None:
        ci_run(self.root, self.folder, lambda mutants: [Outcome(mutant, NOT_RUN) for mutant in mutants])
        self.unrun()
        with self.assertRaisesRegex(
            RuntimeError,
            r"^local-linux.json already completes the Linux leg: remove it to run the leg's mutants anew$",
        ):
            self.unrun()
        with (
            mock.patch.object(platform_support, "PLATFORM_NAME", WINDOWS_LEG),
            self.assertRaisesRegex(
                RuntimeError, r"^the Windows leg ran no mutant of this run, so none is left to run here: Linux did$"
            ),
        ):
            self.unrun()
        ci_run(self.root, self.folder, lambda mutants: [Outcome(mutant, NOT_RUN) for mutant in mutants])
        record = json.loads((self.folder / "mutants.json").read_text(encoding="utf-8"))
        record["modules"][0]["digest"] = ""
        (self.folder / "mutants.json").write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, r"^mutants.json records no digest of tools/calc.py"):
            self.unrun()
        self.assertEqual(2, len(self.seen))

    def test_an_unrun_step_stopped_partway_keeps_the_outcomes_it_reached_and_the_join_names_its_stop(self) -> None:
        ci_run(self.root, self.folder, lambda mutants: [Outcome(mutant, NOT_RUN) for mutant in mutants])
        calls = itertools.count()

        def run(tree: Path, suite: str, timeout: float, tests: Sequence[str]) -> str:
            if next(calls):
                raise Stopped
            return self.run_suite(tree, suite, timeout, tests)

        # One worker, so the first mutant's run ends before the second's starts, which stops the step.
        gate = Gate(self.root, "main", 5, 1, GitClient(), stub_generator, stub_reach, run, measure=measured)
        with (
            mock.patch.object(mutation_gate, "Gate", return_value=gate),
            mock.patch("sys.stdout", io.StringIO()),
            self.assertRaises(Stopped),
        ):
            mutation_gate.main(["unrun", str(self.folder)], {})
        self.assertEqual(["return a - b"], self.seen)
        written = json.loads((self.folder / "local-linux.json").read_text(encoding="utf-8"))
        self.assertEqual(False, written["ended"])
        self.assertEqual({"tools/calc.py": [0, 1]}, written["mutants"])
        self.assertEqual([SURVIVED, NOT_RUN], [outcome["status"] for outcome in written["outcomes"]["tools/calc.py"]])
        result = mutation_gate.join(self.folder)
        self.assertFalse(result.finished)
        self.assertTrue(
            result.text.startswith(
                "**Unfinished, so not a verdict:** the local run on Linux stopped before its end, so the mutants it "
                "had not reached did not run: 1 of the 2 mutants of `tools/calc.py` did not run on Linux. Read its "
                "output, then run the `unrun` step again, which resumes it.\n"
            ),
            result.text,
        )
        self.assertIn(
            "a local run on Linux then ran the 2 mutants it left without a verdict, 1 workers for 0 of its 5 minutes, "
            "stopping before its end;",
            result.text,
        )
        self.assertIn(
            "\n\nA local run that stopped before its end cut `tools/calc.py` short on Linux: 1 mutants did not run.\n",
            result.text,
        )
        self.assertIn("| `tools/calc.py` | Linux | 6 | 2 | 0 | 0 | 0 | 1 | 0 | 1 | 0 | 0% (0 of 1) |", result.text)
        # Run again, the step resumes the stopped run: it runs only the mutant that run had not reached, and its record
        # holds both runs' outcomes, the first kept.
        self.seen.clear()
        stopped = json.loads((self.folder / "local-linux.json").read_text(encoding="utf-8"))
        gate = Gate(self.root, "main", 5, 1, GitClient(), stub_generator, stub_reach, self.run_suite, measure=measured)
        with mock.patch.object(mutation_gate, "Gate", return_value=gate), mock.patch("sys.stdout", io.StringIO()):
            code = mutation_gate.main(["unrun", str(self.folder)], {})
        self.assertEqual(["return a * 3"], self.seen)
        written = json.loads((self.folder / "local-linux.json").read_text(encoding="utf-8"))
        self.assertEqual(
            (True, {"tools/calc.py": [0, 1]}, {"tools/calc.py": [0]}, 2, 10),
            (written["ended"], written["mutants"], written["kept"], written["runs"], written["minutes"]),
        )
        self.assertEqual(read_selection(self.folder / "mutants.json").head, written["head"])
        self.assertEqual(stopped["outcomes"]["tools/calc.py"][0], written["outcomes"]["tools/calc.py"][0])
        self.assertEqual([SURVIVED, SURVIVED], [outcome["status"] for outcome in written["outcomes"]["tools/calc.py"]])
        result = mutation_gate.join(self.folder)
        self.assertEqual(0, code)
        self.assertTrue(result.finished, result.text)
        self.assertIn(
            "a local run on Linux then ran the 2 mutants it left without a verdict, in 2 runs of at most 1 workers for "
            "0 of their 10 minutes;",
            result.text,
        )
        self.assertIn("| `tools/calc.py` | Linux | 6 | 2 | 0 | 0 | 0 | 2 | 0 | 0 | 0 | 0% (0 of 2) |", result.text)
        with self.assertRaisesRegex(
            RuntimeError,
            r"^local-linux.json already completes the Linux leg: remove it to run the leg's mutants anew$",
        ):
            self.unrun()

    def stop_after(self, mutants: int) -> Gate:
        """A gate of one worker whose suite runner stops the step once it has run `mutants` mutants, as Ctrl-C does."""
        calls = itertools.count()

        def run(tree: Path, suite: str, timeout: float, tests: Sequence[str]) -> str:
            if next(calls) >= mutants:
                raise Stopped
            return self.run_suite(tree, suite, timeout, tests)

        return Gate(self.root, "main", 5, 1, GitClient(), stub_generator, stub_reach, run, measure=measured)

    def unrun_step(self, gate: Gate) -> None:
        with mock.patch.object(mutation_gate, "Gate", return_value=gate), mock.patch("sys.stdout", io.StringIO()):
            mutation_gate.main(["unrun", str(self.folder)], {})

    def local(self) -> dict[str, Any]:
        return dict(json.loads((self.folder / "local-linux.json").read_text(encoding="utf-8")))

    def test_a_resumed_run_stopped_again_keeps_both_runs_outcomes_and_the_next_resumes_from_there(self) -> None:
        ci_run(self.root, self.folder, lambda mutants: [Outcome(mutant, NOT_RUN) for mutant in mutants])
        with self.assertRaises(Stopped):
            self.unrun_step(self.stop_after(0))
        self.assertEqual(
            ([], [NOT_RUN, NOT_RUN]), (self.seen, [o["status"] for o in self.local()["outcomes"]["tools/calc.py"]])
        )
        with self.assertRaises(Stopped):
            self.unrun_step(self.stop_after(1))
        written = self.local()
        self.assertEqual(
            (False, 2, {}, [SURVIVED, NOT_RUN]),
            (
                written["ended"],
                written["runs"],
                written["kept"],
                [o["status"] for o in written["outcomes"]["tools/calc.py"]],
            ),
        )
        self.unrun_step(self.gate())
        written = self.local()
        self.assertEqual(["return a - b", "return a * 3"], self.seen)
        self.assertEqual(
            (True, 3, {"tools/calc.py": [0]}, [SURVIVED, SURVIVED]),
            (
                written["ended"],
                written["runs"],
                written["kept"],
                [o["status"] for o in written["outcomes"]["tools/calc.py"]],
            ),
        )
        self.assertTrue(mutation_gate.join(self.folder).finished)

    def stopped_record(self, statuses: Sequence[str], head: str | None = None) -> None:
        """A local run of both of calc.py's mutants, stopped before its end with `statuses`, at `head`, the selection's
        unless given."""
        (chosen,) = read_selection(self.folder / "mutants.json").modules
        outcomes = [
            Outcome(mutant, status, () if status == NOT_RUN else ("tests/tools/test_calc.py",))
            for mutant, status in zip(chosen.mutants, statuses, strict=True)
        ]
        tested = read_selection(self.folder / "mutants.json").head
        local = mutation_gate.LocalRun(
            5, 30.0, 2, {"tools/calc.py": [0, 1]}, {}, [], {"tools/calc.py": outcomes}, False, head=head or tested
        )
        (self.folder / "local-linux.json").write_text(json.dumps(local_record(LINUX_LEG, local)), encoding="utf-8")

    def test_a_resumed_run_runs_again_a_survivor_the_stopped_run_judged_beside_a_suite_that_failed_unmutated(
        self,
    ) -> None:
        ci_run(self.root, self.folder, lambda mutants: [Outcome(mutant, NOT_RUN) for mutant in mutants])
        self.stopped_record([SURVIVED, NOT_RUN])
        failed = {"tests/tools/test_other.py": "failed unmutated with exit code 1"}
        record = {**self.local(), "failed_suites": failed}
        (self.folder / "local-linux.json").write_text(json.dumps(record), encoding="utf-8")
        self.unrun_step(self.gate())
        self.assertEqual(["return a * 3", "return a - b"], sorted(self.seen))
        self.assertEqual((True, {}), (self.local()["ended"], self.local()["kept"]))

    def test_a_resumed_run_runs_again_an_errored_mutant_and_finishes(self) -> None:
        ci_run(self.root, self.folder, lambda mutants: [Outcome(mutant, NOT_RUN) for mutant in mutants])
        self.stopped_record([ERRORED, NOT_RUN])
        self.unrun_step(self.gate())
        self.assertEqual(["return a * 3", "return a - b"], sorted(self.seen))
        written = self.local()
        self.assertEqual((True, {}), (written["ended"], written["kept"]))
        self.assertTrue(mutation_gate.join(self.folder).finished)

    def test_a_local_run_of_another_commit_than_the_selections_stops_the_join_and_is_not_resumed(self) -> None:
        ci_run(self.root, self.folder, lambda mutants: [Outcome(mutant, NOT_RUN) for mutant in mutants])
        tested = read_selection(self.folder / "mutants.json").head
        other = "f" * 40
        self.assertNotEqual(tested, other)
        refusal = (
            rf"^local-linux.json holds a local run at {other}, not at {tested}, the commit this run tested: remove it "
            r"to run the leg's mutants anew$"
        )
        for ended in (False, True):
            with self.subTest(ended=ended):
                self.stopped_record([KILLED, NOT_RUN], head=other)
                record = {**self.local(), "ended": ended}
                (self.folder / "local-linux.json").write_text(json.dumps(record), encoding="utf-8")
                with self.assertRaisesRegex(RecordError, refusal):
                    self.unrun()
                with self.assertRaisesRegex(RecordError, refusal):
                    mutation_gate.join(self.folder)
        self.assertEqual([], self.seen)

    def test_a_local_record_that_names_no_commit_is_joined_as_before_and_not_resumed(self) -> None:
        ci_run(self.root, self.folder, lambda mutants: [Outcome(mutant, NOT_RUN) for mutant in mutants])
        self.stopped_record([KILLED, NOT_RUN])
        unnamed = {key: value for key, value in self.local().items() if key not in ("head", "kept", "runs")}
        (self.folder / "local-linux.json").write_text(json.dumps(unnamed), encoding="utf-8")
        self.assertFalse(mutation_gate.join(self.folder).finished)
        with self.assertRaisesRegex(
            RuntimeError,
            r"^local-linux.json holds a local run of the Linux leg that stopped before its end and names no commit it "
            r"ran at, so it cannot be resumed: remove it to run the leg's mutants anew$",
        ):
            self.unrun()
        self.assertEqual([], self.seen)
        (self.folder / "local-linux.json").write_text(json.dumps({**unnamed, "ended": True}), encoding="utf-8")
        self.assertIn("a local run on Linux then ran the 2 mutants", mutation_gate.join(self.folder).text)

    def test_a_stopped_run_that_had_reached_every_mutant_is_written_as_ended_and_runs_nothing(self) -> None:
        ci_run(self.root, self.folder, lambda mutants: [Outcome(mutant, NOT_RUN) for mutant in mutants])
        self.unrun_step(self.gate())
        record = {**self.local(), "ended": False}
        (self.folder / "local-linux.json").write_text(json.dumps(record), encoding="utf-8")
        self.seen.clear()
        with mock.patch("sys.stdout", io.StringIO()) as printed:
            completed = self.gate().unrun(self.folder)
        self.assertEqual([], self.seen)
        self.assertIn(
            "0 mutants of the Linux leg are left without a verdict, by the local run in local-linux.json, which this "
            "run resumes",
            printed.getvalue(),
        )
        self.assertEqual(replace(read_local_file_from(self.folder, completed), ended=True), completed.local)

    def test_an_unrun_step_its_measurement_canary_refuses_leaves_no_record_and_the_next_one_runs(self) -> None:
        ci_run(self.root, self.folder, lambda mutants: [Outcome(mutant, NOT_RUN) for mutant in mutants])

        def refused(reach: object) -> str:
            return "coverage.py measured no process the suite started"

        broken = Gate(self.root, "main", 5, 1, GitClient(), stub_generator, stub_reach, self.run_suite, measure=refused)
        with (
            mock.patch.object(mutation_gate, "Gate", return_value=broken),
            mock.patch("sys.stdout", io.StringIO()),
            self.assertRaisesRegex(RuntimeError, r"^coverage.py measured no process the suite started$"),
        ):
            mutation_gate.main(["unrun", str(self.folder)], {})
        self.assertFalse((self.folder / "local-linux.json").exists())
        self.assertEqual([], self.seen)
        completed = self.unrun()
        self.assertEqual(["return a * 3", "return a - b"], sorted(self.seen))
        self.assertTrue(completed.local is not None and completed.local.ended)

    def test_a_run_whose_selection_holds_no_mutant_names_no_leg(self) -> None:
        self.folder.mkdir()
        (self.folder / "mutants.json").write_text(
            json.dumps(selection_record(Selected("main", "3.8.0", ()))), encoding="utf-8"
        )
        with self.assertRaisesRegex(
            RuntimeError, r"^the Linux leg ran no mutant of this run, so none is left to run here: no leg did$"
        ):
            self.unrun()

    def test_a_module_with_nothing_left_is_passed_over_and_a_later_ones_mutants_still_run(self) -> None:
        # A module that sorts before calc.py, whose one mutant the leg killed, so only calc.py's run again.
        (self.root / "tools" / "able.py").write_text("def inc(a):\n    return a + 1\n", encoding="utf-8")
        git(self.root, "add", ".")
        git(self.root, "commit", "--quiet", "-m", "able")
        mutation_gate.select_step(
            Gate(self.root, "main", 5, 2, GitClient(), stub_generator, refuse_reach), self.folder, {}
        )
        able, calc = read_selection(self.folder / "mutants.json").modules
        self.assertEqual(("tools/able.py", "tools/calc.py"), (able.module, calc.module))
        outcomes = {
            able.module: [Outcome(able.mutants[0], KILLED, ("t",))],
            calc.module: [Outcome(mutant, NOT_RUN) for mutant in calc.mutants],
        }
        record = LegRun(LINUX_LEG, 40, 2400.0, 4, outcomes, {}, [])
        (self.folder / "outcomes-linux.json").write_text(json.dumps(leg_record(record)), encoding="utf-8")
        completed = self.unrun()
        self.assertEqual(["return a * 3", "return a - b"], sorted(self.seen))
        self.assertEqual({"tools/calc.py": [0, 1]}, completed.local.mutants if completed.local else None)
        self.assertEqual(KILLED, completed.outcomes["tools/able.py"][0].status)
        # The report reads the module the local run passed over from the leg's own outcomes.
        judged = mutation_gate.judged_outcomes(completed)
        self.assertEqual([KILLED], [outcome.status for outcome in judged["tools/able.py"]])
        self.assertEqual([SURVIVED, SURVIVED], [outcome.status for outcome in judged["tools/calc.py"]])

    def test_the_unrun_step_writes_the_completed_leg_and_reports_as_the_join_does(self) -> None:
        ci_run(self.root, self.folder, lambda mutants: [Outcome(mutant, NOT_RUN) for mutant in mutants])
        selected = read_selection(self.folder / "mutants.json")
        mutants = selected.modules[0].mutants
        completed = LegRun(
            LINUX_LEG,
            40,
            2400.0,
            4,
            {"tools/calc.py": [Outcome(mutants[0], NOT_RUN), Outcome(mutants[1], NOT_RUN)]},
            {},
            [],
            local=mutation_gate.LocalRun(
                5,
                90.0,
                2,
                {"tools/calc.py": [0, 1]},
                {"tests/tools/test_other.py": "failed unmutated with exit code 2"},
                [],
                {"tools/calc.py": [Outcome(mutants[0], KILLED, ("t",)), Outcome(mutants[1], NOT_RUN)]},
            ),
        )
        summary_file = self.folder / "summary.md"
        with (
            mock.patch.object(Gate, "unrun", return_value=completed) as unrun,
            mock.patch("sys.stdout", io.StringIO()) as printed,
        ):
            code = mutation_gate.main(["unrun", str(self.folder)], {"GITHUB_STEP_SUMMARY": str(summary_file)})
        unrun.assert_called_once()
        self.assertEqual(self.folder, unrun.call_args.args[0])
        self.assertEqual(1, code)
        # The local run is written beside the leg's record, which stays as the leg wrote it.
        self.assertEqual(
            local_record(LINUX_LEG, completed.local) if completed.local else None,
            json.loads((self.folder / "local-linux.json").read_text(encoding="utf-8")),
        )
        self.assertEqual(
            LegRun(LINUX_LEG, 40, 2400.0, 4, completed.outcomes, {}, []),
            read_leg(self.folder / "outcomes-linux.json", selected, LINUX_LEG),
        )
        written = summary_file.read_text(encoding="utf-8")
        joined = mutation_gate.join(self.folder)
        # The summary ends by naming the commit the run tested, as the join's does.
        self.assertTrue(joined.tested)
        self.assertEqual(joined.text + joined.tested, written)
        self.assertIn("::error title=Mutation gate unfinished::", printed.getvalue())
        # The local run is named beside the leg with its own count, time, and the suites that failed in it.
        self.assertIn(
            "- On Linux, 4 workers ran for 40 of its 40 minutes, and a local run on Linux then ran the 2 mutants it "
            "left without a verdict, 2 workers for 2 of its 5 minutes; a mutant ran",
            written,
        )
        self.assertIn(
            "\n\n`tests/tools/test_other.py` failed unmutated with exit code 2 in the local run on Linux, so no mutant "
            "ran against it there. No mutant it ran survived or went unreached, so it leaves no verdict open.\n",
            written,
        )


LOCAL_SUITE_LINES = {
    "failed_suites": "\n\n`tests/g.py` failed unmutated with exit code 1 in the local run on Linux, so no mutant ran "
    "against it there. No mutant it ran survived or went unreached, so it leaves no verdict open.\n",
    "unmeasured_suites": "\n\nThe cap left these suites' reach unmeasured on the local run on Linux, so no mutant ran "
    "against them there: `tests/g.py`. No mutant it ran survived or went unreached, so they leave no verdict open.\n",
}


@pytest.mark.parametrize("listed", ["failed_suites", "unmeasured_suites"])
def test_a_local_runs_unjudged_suite_holds_open_only_the_mutants_it_ran(listed: str) -> None:
    # The CI leg's cap left the first mutant not run, and every suite judged the second, which survived. The local run
    # ran the first alone, and killed it, while tests/g.py failed unmutated or went unmeasured there.
    first, second = mutant(1), mutant(2)
    selected = Selected("origin/main", "3.8.0", (SelectedModule("tools/calc.py", 2, (first, second), (), False),))
    judged = Outcome(second, SURVIVED, ("tests/g.py", "tests/h.py"))
    ci = LegRun(LINUX_LEG, 40, 2400.0, 4, {"tools/calc.py": [Outcome(first, NOT_RUN), judged]}, {}, [])
    assert unjudged(joined(selected, [ci]), ci) == {"tools/calc.py": [0]}
    killed = Outcome(first, KILLED, ("tests/h.py",))
    local = mutation_gate.LocalRun(40, 60.0, 4, {"tools/calc.py": [0]}, {}, [], {"tools/calc.py": [killed]})
    if listed == "failed_suites":
        local.failed_suites["tests/g.py"] = "failed unmutated with exit code 1"
    else:
        local.unmeasured_suites.append("tests/g.py")
    report = joined(selected, [replace(ci, local=local)])
    # The survivor stands as the CI leg judged it: the local run never ran it, so its suite could not have changed it.
    assert unfinished_line(report) is None
    assert LOCAL_SUITE_LINES[listed] in summary(report)
    # A survivor the local run ran beside that suite, which a CI leg's own unjudged suite sent it to run, stays open.
    reran = replace(
        local,
        mutants={"tools/calc.py": [0, 1]},
        outcomes={"tools/calc.py": [killed, Outcome(second, SURVIVED, ("tests/h.py",))]},
    )
    held = joined(selected, [replace(ci, unmeasured_suites=["tests/u.py"], local=reran)])
    assert "1 mutant that survived or no measured suite reached open" in str(unfinished_line(held))


def test_a_local_run_that_ran_none_of_a_modules_mutants_leaves_that_modules_survivors_as_the_ci_leg_judged() -> None:
    # The CI leg's cap left tools/a.py's mutant not run, and every suite judged tools/b.py's, which survived. The local
    # run ran tools/a.py's alone, and killed it, while tests/g.py failed unmutated there; it holds nothing of
    # tools/b.py.
    first, second = mutant(1, "tools/a.py"), mutant(1, "tools/b.py")
    selected = Selected(
        "origin/main",
        "3.8.0",
        (
            SelectedModule("tools/a.py", 1, (first,), (), False),
            SelectedModule("tools/b.py", 1, (second,), (), False),
        ),
    )
    ci = LegRun(
        LINUX_LEG,
        40,
        2400.0,
        4,
        {"tools/a.py": [Outcome(first, NOT_RUN)], "tools/b.py": [Outcome(second, SURVIVED, ("tests/g.py",))]},
        {},
        [],
    )
    local = mutation_gate.LocalRun(
        40,
        60.0,
        4,
        {"tools/a.py": [0]},
        {"tests/g.py": "failed unmutated with exit code 1"},
        [],
        {"tools/a.py": [Outcome(first, KILLED, ("tests/h.py",))]},
    )
    report = joined(selected, [replace(ci, local=local)])
    assert mutation_gate.left_open(report, report.legs[0]) == 0
    assert unfinished_line(report) is None


def test_a_suite_that_failed_on_the_leg_and_one_that_failed_in_its_local_run_are_each_named() -> None:
    selected = Selected(
        "origin/main", "3.8.0", (SelectedModule("tools/a.py", 1, (mutant(1, "tools/a.py"),), (), False),)
    )
    outcome = Outcome(mutant(1, "tools/a.py"), KILLED, ("t",))
    local = mutation_gate.LocalRun(
        5, 1.0, 1, {"tools/a.py": [0]}, {"tests/local.py": "timed out unmutated"}, [], {"tools/a.py": [outcome]}
    )
    leg = LegRun(
        LINUX_LEG, 40, 1.0, 1, {"tools/a.py": [outcome]}, {"tests/ci.py": "timed out unmutated"}, [], local=local
    )
    text = summary(joined(selected, [leg]))
    # The local run ran again what the leg's failed suite held open, so only its own failed suite says it holds none.
    assert "\n\n`tests/ci.py` timed out unmutated on Linux, so no mutant ran against it there.\n" in text
    assert (
        "\n\n`tests/local.py` timed out unmutated in the local run on Linux, so no mutant ran against it there. No "
        "mutant it ran survived or went unreached, so it leaves no verdict open.\n"
    ) in text


def test_a_selection_records_its_head_and_each_modules_digest_and_a_leg_its_estimate_and_local_run() -> None:
    chosen = SelectedModule(PATH_MODULE, 1, (READ_MUTANT,), (), True, "ab" * 32)
    selected = Selected("origin/main", "3.8.0", (chosen,), "cd" * 20)
    local = mutation_gate.LocalRun(
        60,
        12.0,
        2,
        {PATH_MODULE: [0]},
        {"tests/f.py": "failed"},
        ["tests/g.py"],
        {PATH_MODULE: [Outcome(READ_MUTANT, KILLED, ("t",), (1,))]},
    )
    leg = LegRun(
        WINDOWS_LEG,
        40,
        1.5,
        2,
        {PATH_MODULE: [Outcome(READ_MUTANT, TIMED_OUT, ("t",), (1,))]},
        {"u": "v"},
        [],
        {PATH_MODULE: 12.5},
        30.0,
    )
    with tempfile.TemporaryDirectory() as temporary:
        mutants, outcomes = Path(temporary) / "mutants.json", Path(temporary) / "outcomes.json"
        mutants.write_text(json.dumps(selection_record(selected)), encoding="utf-8")
        outcomes.write_text(json.dumps(leg_record(leg)), encoding="utf-8")
        assert read_selection(mutants) == selected
        assert read_leg(outcomes, selected, WINDOWS_LEG) == leg
    assert read_local_file(local_record(WINDOWS_LEG, local), leg).local == local


# A CI leg that left its one mutant not run, which a local run may complete.
LOCAL_LEG = LegRun(WINDOWS_LEG, 40, 1.5, 2, {PATH_MODULE: [Outcome(READ_MUTANT, NOT_RUN)]}, {"u": "v"}, [])
LOCAL_RECORD = {
    "leg": WINDOWS_LEG,
    "minutes": 60,
    "seconds": 1.0,
    "workers": 2,
    "mutants": {PATH_MODULE: [0]},
    "failed_suites": {},
    "unmeasured_suites": [],
    "outcomes": {PATH_MODULE: [{"status": KILLED, "suites": ["t"], "tests": [1]}]},
}


def read_local_file(local: object, ci: LegRun = LOCAL_LEG) -> LegRun:
    """The CI leg `ci` completed by the local run `local`, as read_run reads the file the unrun step writes beside the
    leg's record."""
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "local-windows.json"
        path.write_text(json.dumps(local), encoding="utf-8")
        return replace(ci, local=mutation_gate.read_local(mutation_gate.read_record(path), path.name, ci))


def read_local_file_from(folder: Path, leg: LegRun) -> mutation_gate.LocalRun:
    """The local run of the Linux leg the unrun step wrote in `folder`."""
    return mutation_gate.read_local(mutation_gate.read_record(folder / "local-linux.json"), "local-linux.json", leg)


def read_record_file(record: dict[str, Any]) -> LegRun:
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "record.json"
        path.write_text(json.dumps(record), encoding="utf-8")
        return read_leg(path, READ_SELECTED, WINDOWS_LEG)


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        (("modules", 0, "digest"), "AB" * 32, "record.json.modules[0].digest must be a lowercase hexadecimal digest"),
        (("modules", 0, "digest"), "ab", "record.json.modules[0].digest must be a lowercase hexadecimal digest"),
        (("head",), "AB" * 20, "record.json.head must be a lowercase hexadecimal digest of 40 or 64 characters"),
        (("head",), "ab" * 21, "record.json.head must be a lowercase hexadecimal digest of 40 or 64 characters"),
    ],
)
def test_a_selections_digest_or_head_that_is_not_a_hash_is_refused(
    path: Sequence[str | int], value: str, message: str
) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        record = Path(temporary) / "record.json"
        record.write_text(json.dumps(set_field(selection_record(READ_SELECTED), path, value)), encoding="utf-8")
        with pytest.raises(RecordFieldError) as refused:
            read_selection(record)
    assert str(refused.value).startswith(message)


def test_a_selections_head_of_either_hash_length_reads_back() -> None:
    for head in ("cd" * 20, "cd" * 32, ""):
        selected = replace(READ_SELECTED, head=head)
        with tempfile.TemporaryDirectory() as temporary:
            record = Path(temporary) / "record.json"
            record.write_text(json.dumps(selection_record(selected)), encoding="utf-8")
            assert read_selection(record) == selected


def test_a_selections_pull_request_head_reads_back_and_one_written_before_it_reads_as_none() -> None:
    selected = replace(READ_SELECTED, head="cd" * 20, pull_head="ef" * 20)
    written = selection_record(selected)
    assert written["pull_head"] == "ef" * 20
    earlier = {name: value for name, value in written.items() if name != "pull_head"}
    with tempfile.TemporaryDirectory() as temporary:
        record = Path(temporary) / "record.json"
        record.write_text(json.dumps(written), encoding="utf-8")
        assert read_selection(record) == selected
        record.write_text(json.dumps(earlier), encoding="utf-8")
        assert read_selection(record) == replace(selected, pull_head="")


@pytest.mark.parametrize("value", ["EF" * 20, "ef", 7])
def test_a_selections_pull_request_head_that_is_not_a_hash_is_refused(value: object) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        record = Path(temporary) / "record.json"
        written = {**selection_record(replace(READ_SELECTED, head="cd" * 20)), "pull_head": value}
        record.write_text(json.dumps(written), encoding="utf-8")
        with pytest.raises(RecordFieldError) as refused:
            read_selection(record)
    assert str(refused.value).startswith("record.json.pull_head must be a lowercase hexadecimal digest")


def one_shard(suite: str) -> int:
    """A suite Validation runs whole."""
    return 1


def recorded_for(leg: str, cost: float) -> float:
    """The recorded seconds a suite the reach deal weighs at `cost` on a leg has, by the measured figures: six seconds,
    and a quarter more than recorded on Linux and three fifths more on Windows."""
    return (cost - 6.0) / {LINUX_LEG: 1.25, WINDOWS_LEG: 1.6}[leg]


@pytest.mark.parametrize("leg", [LINUX_LEG, WINDOWS_LEG])
def test_the_reach_deal_puts_the_heaviest_suite_first_onto_the_lightest_shard_by_expected_cost(leg: str) -> None:
    def dealt(costs: dict[str, float]) -> Any:
        seconds = {suite: recorded_for(leg, cost) for suite, cost in costs.items()}
        return mutation_gate.dealt_reach(leg, list(reversed(costs)), seconds, one_shard)

    # A reach shard holds 60 minutes of 4 workers filled to 80%: 11,520 seconds. These cost 11,600, so two.
    assert dealt({"a": 3600.0, "b": 3500.0, "c": 3400.0, "d": 1100.0}) == ((("a", "d"), ("b", "c")), ())
    hour = dict.fromkeys(["a", "b", "c"], 3600.0)
    assert len(dealt({**hour, "e": 719.0})[0]) == 1
    assert len(dealt({**hour, "e": 721.0})[0]) == 2
    # An hour is the most a reach shard gives one suite, so a suite expected past it is never measured there.
    assert dealt({"long": 3601.0, "short": 3599.0}) == ((("short",),), ("long",))
    # A leg with no reaching suite deals none.
    assert dealt({}) == ((), ())


def test_the_reach_deal_counts_a_fixed_cost_for_every_suite_however_short() -> None:
    # 2,000 suites recorded at nothing to speak of cost 12,000 seconds to start and report, past one shard's 11,520.
    suites = [f"s{index:04}" for index in range(2000)]
    assert len(mutation_gate.dealt_reach(LINUX_LEG, suites, dict.fromkeys(suites, 0.001), one_shard)[0]) == 2
    # A suite with no recorded seconds weighs a minute: 142 of them cost 81 seconds each on Linux, and 143 pass a shard.
    assert len(mutation_gate.dealt_reach(LINUX_LEG, suites[:142], {}, one_shard)[0]) == 1
    assert len(mutation_gate.dealt_reach(LINUX_LEG, suites[:143], {}, one_shard)[0]) == 2


def test_the_reach_deal_stops_at_its_most_shards() -> None:
    # 40 suites costing 3,000 seconds would fill eleven shards.
    suites = [f"s{index:02}" for index in range(40)]
    seconds = dict.fromkeys(suites, recorded_for(LINUX_LEG, 3000.0))
    shards, unmeasurable = mutation_gate.dealt_reach(LINUX_LEG, suites, seconds, one_shard)
    assert len(shards) == 5
    assert sorted(suite for shard in shards for suite in shard) == suites
    assert unmeasurable == ()


def test_a_suite_expected_past_a_quarter_of_the_hour_is_dealt_as_the_shards_validation_runs_it_in() -> None:
    asked = []

    def three(suite: str) -> int:
        asked.append(suite)
        return 3

    seconds = {"long": recorded_for(WINDOWS_LEG, 901.0), "short": recorded_for(WINDOWS_LEG, 900.0)}
    shards, unmeasurable = mutation_gate.dealt_reach(WINDOWS_LEG, ["long", "short"], seconds, three)
    assert shards == (("long [shard 1/3]", "long [shard 2/3]", "long [shard 3/3]", "short"),)
    assert (unmeasurable, asked) == ((), ["long"])
    # Its shards share its seconds, so a suite no hour holds whole is measured, unless a shard of it is past one too.
    huge = {"long": 3 * recorded_for(WINDOWS_LEG, 3599.0)}
    assert mutation_gate.dealt_reach(WINDOWS_LEG, ["long"], huge, three)[1] == ()
    assert mutation_gate.dealt_reach(WINDOWS_LEG, ["long"], {"long": huge["long"] + 5.0}, three) == ((), ("long",))


@pytest.mark.parametrize("leg", [LINUX_LEG, WINDOWS_LEG])
def test_the_most_reach_shards_hold_every_suite_and_leave_none_unmeasured(leg: str) -> None:
    suites = [path.relative_to(REPOSITORY).as_posix() for path in regression_suites(REPOSITORY) if path.suffix == ".py"]
    shards_of = functools.partial(mutation_gate.validation_shards, REPOSITORY)
    most = mutation_gate.MAX_REACH_SHARDS
    with mock.patch.object(mutation_gate, "MAX_REACH_SHARDS", len(suites)):
        shards, unmeasurable = mutation_gate.dealt_reach(leg, suites, recorded_job_seconds()[leg], shards_of)
    assert unmeasurable == ()
    assert len(shards) <= most, f"{leg} needs {len(shards)} reach shards: raise MAX_REACH_SHARDS"


def test_validations_own_shard_count_deals_a_suite() -> None:
    suite = REPOSITORY / "tests" / "tools" / "test_mutation_gate.py"
    jobs = suite_jobs([suite], root=REPOSITORY)
    assert mutation_gate.validation_shards(REPOSITORY, "tests/tools/test_mutation_gate.py") == len(jobs)
    count = len(jobs)
    assert [job.label for job in jobs] == [
        f"tests/tools/test_mutation_gate.py [shard {index}/{count}]" for index in range(1, count + 1)
    ]


def test_a_suites_recorded_test_seconds_count_toward_the_shards_it_is_dealt_in(tmp_path: Path) -> None:
    suite = "tests/test_slow.py"
    (tmp_path / "tests").mkdir()
    (tmp_path / suite).write_text("".join(f"def test_{name}():\n    pass\n\n\n" for name in "abcd"), encoding="utf-8")
    assert mutation_gate.validation_shards(tmp_path, suite) == 1
    with mock.patch.dict(RECORDED_TEST_SECONDS, {suite: {"test_a": 1000.0}}):
        assert mutation_gate.validation_shards(tmp_path, suite) == 4


def part(seconds: float, lines: set[int], tests: dict[int, set[str]], collected: int = 4) -> Reach:
    """The reach of one shard of a suite in PATH_MODULE."""
    named = {line: frozenset(names) for line, names in tests.items()}
    return Reach(seconds, {PATH_MODULE: frozenset(lines)}, {PATH_MODULE: named}, collected)


def test_a_suites_shards_join_into_the_reach_its_one_run_would_give() -> None:
    first = part(3.0, {1, 2, 3, 4, 5}, {2: {"t::a"}, 3: {"t::a"}, 4: {"t::a"}})
    second = part(5.0, {1, 3, 4, 6}, {3: {"t::b"}, 6: {"t::b"}})
    joined = mutation_gate.joined_parts([first, second])
    assert joined == Reach(
        8.0,
        {PATH_MODULE: frozenset({1, 2, 3, 4, 5, 6})},
        # Line 1 ran at import in both and line 5 outside a test in the first. Line 4 ran in a test of the first and
        # outside one in the second, so no list of tests stands for the suite there, and the whole suite runs.
        {PATH_MODULE: {2: frozenset({"t::a"}), 3: frozenset({"t::a", "t::b"}), 6: frozenset({"t::b"})}},
        4,
    )
    # A shard whose tests pytest could not list leaves the count unknown, so each line it ran goes to the whole suite.
    unlisted = mutation_gate.joined_parts([first, part(5.0, {2, 3}, {}, 0)])
    assert (unlisted.collected, sorted(unlisted.tests[PATH_MODULE])) == (0, [4])
    # A shard whose record names no line of the module ran none, and one that names no tests of it leaves its line 2 to
    # the whole suite.
    unnamed = mutation_gate.joined_parts(
        [first, Reach(1.0, {}, {}, 4), Reach(1.0, {PATH_MODULE: frozenset({2})}, {}, 4)]
    )
    assert unnamed.lines == first.lines
    assert sorted(unnamed.tests[PATH_MODULE]) == [3, 4]


SPLIT = ("tests/big.py [shard 1/2]", "tests/big.py [shard 2/2]")


def joined_split(run: Any) -> Any:
    return mutation_gate.joined_suites(run, [*SPLIT, "tests/small.py"])


def split_run(**changes: Any) -> Any:
    whole = part(1.0, {9}, {})
    reach = {SPLIT[0]: part(3.0, {1}, {}), SPLIT[1]: part(5.0, {2}, {}), "tests/small.py": whole}
    return replace(mutation_gate.ReachRun(LINUX_LEG, 0, 1, "cd" * 20, reach, {}, []), **changes)


def test_a_suite_measured_in_every_shard_is_measured_by_its_own_name() -> None:
    joined = joined_split(split_run())
    assert joined.reach == {
        "tests/big.py": part(8.0, {1, 2}, {}),
        "tests/small.py": part(1.0, {9}, {}),
    }
    assert (joined.failed_suites, joined.unmeasured_suites) == ({}, [])


@pytest.mark.parametrize("listed", [[SPLIT[1]], []])
def test_a_suite_with_a_shard_left_unmeasured_or_with_no_outcome_is_unmeasured(listed: list[str]) -> None:
    measured = {name: found for name, found in split_run().reach.items() if name != SPLIT[1]}
    joined = joined_split(split_run(reach=measured, unmeasured_suites=listed))
    assert list(joined.reach) == ["tests/small.py"]
    assert (joined.failed_suites, joined.unmeasured_suites) == ({}, ["tests/big.py"])


def test_a_suite_with_a_failed_shard_failed_and_names_it_even_beside_an_unmeasured_one() -> None:
    whole = split_run().reach["tests/small.py"]
    reason = "failed unmutated with exit code 1"
    for unmeasured in ([], [SPLIT[0]]):
        reach = {"tests/small.py": whole} if unmeasured else {SPLIT[0]: whole, "tests/small.py": whole}
        joined = joined_split(split_run(reach=reach, failed_suites={SPLIT[1]: reason}, unmeasured_suites=unmeasured))
        assert list(joined.reach) == ["tests/small.py"]
        assert joined.failed_suites == {"tests/big.py": f"in its shard 2/2 {reason}"}
        assert joined.unmeasured_suites == []
    # A suite dealt whole keeps its reason as it was given.
    failed = joined_split(split_run(reach={}, failed_suites={"tests/small.py": reason}))
    assert failed.failed_suites == {"tests/small.py": reason}


def test_a_legs_reach_joins_a_suites_shards_across_the_reach_shards_they_were_dealt_to() -> None:
    selected = replace(
        deal_selection(range(1, 12)), reach={LINUX_LEG: ((SPLIT[0], "tests/small.py"), (SPLIT[1],)), WINDOWS_LEG: ()}
    )
    whole = split_run().reach
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        for shard, names in enumerate(selected.reach[LINUX_LEG], start=1):
            found = {
                name: replace(whole[name], lines={DEAL_MODULE: whole[name].lines[PATH_MODULE]}, tests={DEAL_MODULE: {}})
                for name in names
            }
            run = mutation_gate.ReachRun(LINUX_LEG, shard, 2, selected.head, found, {}, [])
            (folder / f"reach-linux-{shard}.json").write_text(
                json.dumps(mutation_gate.reach_record(run)), encoding="utf-8"
            )
        joined = mutation_gate.joined_reach(folder, selected, LINUX_LEG)
        assert joined.reach["tests/big.py"].lines == {DEAL_MODULE: frozenset({1, 2})}
        assert joined.unmeasured_suites == []
        # A reach shard with no record leaves the suite unmeasured, whatever its other shard measured.
        (folder / "reach-linux-2.json").unlink()
        joined = mutation_gate.joined_reach(folder, selected, LINUX_LEG)
        assert (list(joined.reach), joined.unmeasured_suites) == (["tests/small.py"], ["tests/big.py"])


# A stand-in for coverage.py, which is installed only on the gate's runner, run as `python -m coverage`: it combines and
# reports what TRACED_CONFTEST recorded, in the shape of coverage.py's JSON report, each line a statement of its own.
TRACED_COVERAGE = """import json, pathlib, sys

data = pathlib.Path(sys.argv[2].removeprefix("--rcfile=")).with_name("traced.json")
if sys.argv[1] == "combine":
    # On the gate's runner coverage.py itself starts in the suite's process too, and its data is not read.
    for written in data.parent.glob(DATA + ".*"):
        if written.suffix == ".traced":
            written.replace(data)
        else:
            written.unlink()
else:
    files = {}
    for name, contexts in json.loads(data.read_text()).items():
        lines = range(1, len(pathlib.Path(name).read_bytes().splitlines()) + 1)
        ran = [line for line in lines if str(line) in contexts]
        missing = [line for line in lines if str(line) not in contexts]
        files[name] = {"executed_lines": ran, "missing_lines": missing, "contexts": contexts}
    pathlib.Path(sys.argv[sys.argv.index("-o") + 1]).write_text(json.dumps({"files": files}))
"""
# What the tree's conftest.py starts with, ahead of the repository's own text: as coverage.py's `test_function` context
# does, it records each line of the included files with the outermost test function running, or "" outside one.
TRACED_CONFTEST = """import atexit, collections, json, os, sys

settings = os.environ.get("COVERAGE_PROCESS_START")
if settings:
    text = open(settings, encoding="utf-8").read()
    data = text.split("data_file = ", 1)[1].splitlines()[0]
    included = {line.strip() for line in text.split("include =", 1)[1].splitlines() if line.startswith("    ")}
    recorded = {name: collections.defaultdict(set) for name in included}
    running = []

    def trace(frame, event, value):
        code = frame.f_code
        named = code.co_name.startswith("test")
        if event == "call" and named and not running:
            running.append((frame, f"{frame.f_globals['__name__']}.{code.co_qualname}"))
        if event == "line" and code.co_filename in recorded:
            recorded[code.co_filename][frame.f_lineno].add(running[0][1] if running else "")
        if event == "return" and running and running[0][0] is frame:
            running.clear()
        return trace if named or code.co_filename in recorded else None

    def write():
        sys.settrace(None)
        found = {name: {line: sorted(each) for line, each in lines.items()} for name, lines in recorded.items()}
        with open(data + ".traced", "w", encoding="utf-8") as written:
            json.dump(found, written)

    atexit.register(write)
    sys.settrace(trace)
"""


@contextlib.contextmanager
def traced_tree() -> Iterator[Path]:
    """A tree holding this repository's validation modules and suites and what they import, whose conftest.py is the
    root one, which deals a suite's shards, started under TRACED_CONFTEST."""
    with tempfile.TemporaryDirectory() as temporary:
        tree = Path(temporary).resolve()
        for folder in ("deployer", "tools", "tests/validation", "skills/ejryan89-skill-core/scripts"):
            shutil.copytree(REPOSITORY / folder, tree / folder, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(REPOSITORY / "pyproject.toml", tree)
        text = (REPOSITORY / "conftest.py").read_text(encoding="utf-8")
        # A __future__ import must open the module, so the repository's own text runs after the tracer as a program.
        (tree / "root_conftest.py").write_text(text, encoding="utf-8")
        (tree / "conftest.py").write_text(
            TRACED_CONFTEST
            + "\nsource = os.path.join(os.path.dirname(__file__), 'root_conftest.py')\n"
            + "exec(compile(open(source, encoding='utf-8').read(), source, 'exec'))\n",
            encoding="utf-8",
        )
        (tree / "coverage.py").write_text(
            TRACED_COVERAGE.replace("DATA", repr(mutation_gate.COVERAGE_DATA)), encoding="utf-8"
        )
        yield tree


def test_a_real_suites_shards_join_into_the_lines_and_tests_its_whole_run_reaches() -> None:
    suite, module = "tests/validation/test_line_numbering.py", "tests/validation/line_numbering.py"
    with traced_tree() as tree:
        measured = [
            mutation_gate.coverage_reach(tree, label, [module], 120.0)
            for label in (suite, *(shard_label(suite, index, 3) for index in range(3)))
        ]
    reaches = [found for found in measured if isinstance(found, Reach)]
    assert len(reaches) == 4, measured
    whole, *parts = reaches
    joined = mutation_gate.joined_parts(parts)
    assert joined.lines == whole.lines
    assert joined.tests == whole.tests
    assert joined.collected == whole.collected
    # Some lines ran at import, which only the whole suite repeats, and some in tests alone, of more than one shard.
    assert whole.tests[module].keys() < whole.lines[module]
    assert whole.tests[module]
    assert all(found.tests != whole.tests for found in parts)


def dealt_selection() -> Selected:
    """READ_SELECTED with three reaching suites, the Linux leg's reach dealt into two shards and one named
    unmeasurable, and the Windows leg's into one."""
    return replace(
        READ_SELECTED,
        suites=("tests/a.py", "tests/b.py", "tests/c.py"),
        reach={LINUX_LEG: (("tests/a.py",), ("tests/b.py",)), WINDOWS_LEG: (("tests/b.py",),)},
        unmeasurable={LINUX_LEG: ("tests/c.py",), WINDOWS_LEG: ()},
    )


def test_each_leg_deals_the_reach_of_its_own_modules_by_its_own_recorded_seconds() -> None:
    plain, platform = "tools/plain.py", "tools/paths.py"
    texts = {plain: "X = 1\n", platform: "import sys\n\nNAME = sys.platform\n"}
    assert [mutation_gate.runs_on_windows(module, text) for module, text in texts.items()] == [False, True]
    # The Linux leg runs both modules, reached by three suites, and the Windows leg only the platform module, which
    # one of them reaches; its suite's Windows time passes the hour, while its Linux time does not.
    reaching = {(plain, platform): ["tests/a.py", "tests/b.py", "tests/w.py"], (platform,): ["tests/w.py"]}
    seconds = {LINUX_LEG: {"tests/a.py": 100.0, "tests/w.py": 600.0}, WINDOWS_LEG: {"tests/w.py": 3601.0}}
    with tempfile.TemporaryDirectory() as temporary:
        tree = Path(temporary)
        for module, text in {**texts, "tests/w.py": "def test_w():\n    pass\n"}.items():
            (tree / module).parent.mkdir(parents=True, exist_ok=True)
            (tree / module).write_text(text, encoding="utf-8")
        gate = Gate(tree, "main", 40, 4, mock.create_autospec(GitClient, instance=True), stub_generator)
        gate = replace(gate, recorded=lambda: seconds)
        made = {module: (1, [mutant(1, module)], (), ()) for module in texts}
        with (
            mock.patch.object(Gate, "select", return_value=made),
            mock.patch.object(
                mutation_gate, "reaching_suites", side_effect=lambda root, modules: reaching[tuple(modules)]
            ) as reached,
        ):
            selected = gate.choose(tree, list(texts))
    assert [call.args[1] for call in reached.call_args_list] == [[plain, platform], [platform]]
    assert selected.suites == ("tests/a.py", "tests/b.py", "tests/w.py")
    assert selected.reach == {LINUX_LEG: (("tests/a.py", "tests/b.py", "tests/w.py"),), WINDOWS_LEG: ()}
    assert selected.unmeasurable == {LINUX_LEG: (), WINDOWS_LEG: ("tests/w.py",)}


def test_the_select_step_names_each_suite_a_leg_never_measures() -> None:
    selected = replace(
        deal_selection([1]),
        suites=("tests/big.py", "tests/small.py", "tests/slow.py"),
        unmeasurable={LINUX_LEG: ("tests/slow.py",)},
    )
    with tempfile.TemporaryDirectory() as temporary:
        outputs = Path(temporary) / "outputs.txt"
        with (
            mock.patch.object(Gate, "selection", return_value=selected),
            mock.patch("sys.stdout", io.StringIO()) as log,
        ):
            mutation_gate.main(["select", str(Path(temporary) / "handed on")], {"GITHUB_OUTPUT": str(outputs)})
        assert outputs.read_text(encoding="utf-8") == "linux_reach=[1, 2]\nwindows_reach=[]\n"
    assert log.getvalue().endswith(
        "The Linux leg's reach runs in 2 shards\nThe Linux leg never measures tests/slow.py, expected past 60 minutes\n"
    )


def test_a_selections_reach_deal_reads_back_and_one_written_before_it_is_refused_with_the_rerun() -> None:
    written = selection_record(dealt_selection())
    assert written["reach"] == {LINUX_LEG: [["tests/a.py"], ["tests/b.py"]], WINDOWS_LEG: [["tests/b.py"]]}
    assert written["unmeasurable"] == {LINUX_LEG: ["tests/c.py"], WINDOWS_LEG: []}
    with tempfile.TemporaryDirectory() as temporary:
        record = Path(temporary) / "record.json"
        record.write_text(json.dumps(written), encoding="utf-8")
        assert read_selection(record) == dealt_selection()
        earlier = {name: value for name, value in written.items() if name not in ("reach", "unmeasurable")}
        record.write_text(json.dumps(earlier), encoding="utf-8")
        with pytest.raises(RecordError) as refused:
            read_selection(record)
    assert str(refused.value) == (
        "record.json records no deal of the suites' reach, as an earlier release of the gate wrote it: run the "
        "Mutation workflow again to make a selection this gate reads"
    )


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("reach", {"Mac": []}, 'record.json.reach.Mac must be a leg, one of "Linux", "Windows", found "Mac"'),
        ("reach", {LINUX_LEG: [[]]}, "record.json.reach.Linux[0] must be a shard of at least one suite, found none"),
        (
            "reach",
            {LINUX_LEG: [["tests/x.py"]]},
            "record.json.reach.Linux[0][0] must be a suite of the selection, found tests/x.py",
        ),
        (
            "reach",
            {LINUX_LEG: [["tests/a.py"], ["tests/a.py"]]},
            "record.json.reach.Linux must be a deal of each suite once, found tests/a.py twice",
        ),
        (
            "reach",
            {LINUX_LEG: [["tests/a.py"]] * 6},
            "record.json.reach.Linux must be at most 5 shards, found 6",
        ),
        (
            "reach",
            {LINUX_LEG: [["tests/a.py [shard 1/2]"], ["tests/a.py [shard 1/2]", "tests/a.py [shard 2/2]"]]},
            "record.json.reach.Linux must be a deal of each suite once, found tests/a.py [shard 1/2] twice",
        ),
        (
            "reach",
            {LINUX_LEG: [["tests/a.py [shard 1/3]"], ["tests/a.py [shard 3/3]"]]},
            "record.json.reach.Linux must be a deal of tests/a.py whole or as every shard of one count, found none of "
            "tests/a.py [shard 2/3]",
        ),
        (
            "reach",
            {LINUX_LEG: [["tests/a.py [shard 1/2]"]]},
            "record.json.reach.Linux must be a deal of tests/a.py whole or as every shard of one count, found none of "
            "tests/a.py [shard 2/2]",
        ),
        ("reach", {LINUX_LEG: [[3]]}, "record.json.reach.Linux[0][0] must be a non-empty string, found integer 3"),
        (
            "reach",
            {LINUX_LEG: [["tests/a.py", "tests/a.py [shard 1/2]", "tests/a.py [shard 2/2]"]]},
            "record.json.reach.Linux must be a deal of tests/a.py whole or as every shard of one count, found more "
            "than one of these",
        ),
        (
            "reach",
            {LINUX_LEG: [["tests/x.py [shard 1/2]"]]},
            "record.json.reach.Linux[0][0] must be a suite of the selection, found tests/x.py [shard 1/2]",
        ),
        (
            "reach",
            {LINUX_LEG: [["tests/a.py [shard 1/1]"]]},
            "record.json.reach.Linux[0][0] must be a suite of the selection, found tests/a.py [shard 1/1]",
        ),
        (
            "reach",
            {LINUX_LEG: [["tests/a.py [shard 3/2]"]]},
            "record.json.reach.Linux[0][0] must be a suite of the selection or a shard of one, found <index>/<count> "
            "with 1 <= index <= count, found '3/2'",
        ),
        (
            "unmeasurable",
            {LINUX_LEG: ["tests/a.py"]},
            "record.json.reach.Linux must be a deal of each suite once, found tests/a.py twice",
        ),
        (
            "unmeasurable",
            {WINDOWS_LEG: ["tests/x.py"]},
            "record.json.unmeasurable.Windows[0] must be a suite of the selection, found tests/x.py",
        ),
    ],
)
def test_a_selections_reach_deal_that_the_select_step_does_not_write_is_refused(
    field: str, value: object, message: str
) -> None:
    written = selection_record(dealt_selection())
    if field == "reach":
        written["unmeasurable"] = {}
    written[field] = value
    with tempfile.TemporaryDirectory() as temporary:
        record = Path(temporary) / "record.json"
        record.write_text(json.dumps(written), encoding="utf-8")
        with pytest.raises(RecordError) as refused:
            read_selection(record)
    assert str(refused.value) == message


def reach_selection() -> Selected:
    """dealt_selection at a commit, as the select step records one."""
    return replace(dealt_selection(), head="cd" * 20)


READ_REACH_OF = Reach(
    2.5,
    {PATH_MODULE: frozenset({4, 5})},
    {PATH_MODULE: {4: frozenset({"tests/a.py::test_one", "tests/a.py::test_two"})}},
    3,
)


def reach_run(**changes: Any) -> Any:
    """The Linux leg's first reach shard of reach_selection, which measured tests/a.py."""
    run = mutation_gate.ReachRun(LINUX_LEG, 1, 2, "cd" * 20, {"tests/a.py": READ_REACH_OF}, {}, [])
    return replace(run, **changes)


def read_reach_record(record: dict[str, Any], leg: str = LINUX_LEG, shard: int = 1) -> Any:
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "record.json"
        path.write_text(json.dumps(record), encoding="utf-8")
        return mutation_gate.read_reach(path, reach_selection(), leg, shard)


def test_a_reach_shards_record_reads_back_as_it_was_written() -> None:
    written = mutation_gate.reach_record(reach_run())
    assert written["reach"]["tests/a.py"] == {
        "seconds": 2.5,
        "collected": 3,
        "lines": {PATH_MODULE: [4, 5]},
        "tests": {PATH_MODULE: {"4": ["tests/a.py::test_one", "tests/a.py::test_two"]}},
    }
    assert read_reach_record(written) == reach_run()
    failed = reach_run(reach={}, failed_suites={"tests/a.py": "failed unmutated with exit code 1"})
    assert read_reach_record(mutation_gate.reach_record(failed)) == failed
    unmeasured = reach_run(reach={}, unmeasured_suites=["tests/a.py"])
    assert read_reach_record(mutation_gate.reach_record(unmeasured)) == unmeasured
    windows = mutation_gate.ReachRun(WINDOWS_LEG, 1, 1, "cd" * 20, {"tests/b.py": READ_REACH_OF}, {}, [])
    assert read_reach_record(mutation_gate.reach_record(windows), WINDOWS_LEG) == windows


def test_a_reach_shard_that_stopped_partway_leaves_the_suites_it_did_not_reach_unmeasured() -> None:
    stopped = reach_run(reach={}, ended=False)
    assert read_reach_record(mutation_gate.reach_record(stopped)) == replace(stopped, unmeasured_suites=["tests/a.py"])
    # A shard whose step left no record measured nothing.
    assert mutation_gate.unwritten_reach(LINUX_LEG, reach_selection(), 2) == mutation_gate.ReachRun(
        LINUX_LEG, 2, 2, "cd" * 20, {}, {}, ["tests/b.py"], ended=False
    )


REACH_AT = ("reach", "tests/a.py")


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        (("leg",), WINDOWS_LEG, "record.json holds the Windows leg's reach, not the Linux leg's"),
        (("shard",), 2, "record.json holds shard 2 of the Linux leg's reach, not shard 1"),
        (("shards",), 3, "record.json deals the Linux leg's reach into 3 shards, not the 2 its selection deals"),
        (("head",), "ef" * 20, f"record.json measured the reach at {'ef' * 20}, not {'cd' * 20}, the selection's"),
        (
            ("reach", "tests/b.py"),
            {"seconds": 1, "collected": 0, "lines": {}, "tests": {}},
            "record.json.reach.tests/b.py must be a suite of the shard, found tests/b.py",
        ),
        (
            ("failed_suites",),
            {"tests/a.py": "x"},
            "record.json.failed_suites.tests/a.py must be a suite the record names once, found it twice",
        ),
        (
            (*REACH_AT, "lines", "tools/other.py"),
            [1],
            "record.json.reach.tests/a.py.lines.tools/other.py must be a module the leg mutates, found tools/other.py",
        ),
        (
            (*REACH_AT, "lines", PATH_MODULE),
            [0],
            "record.json.reach.tests/a.py.lines.tools/paths.py[0] must be an integer of at least 1, found integer 0",
        ),
        (
            (*REACH_AT, "seconds"),
            -1,
            "record.json.reach.tests/a.py.seconds must be a number of at least 0, found -1",
        ),
        (
            (*REACH_AT, "tests", PATH_MODULE, "9"),
            ["t"],
            "record.json.reach.tests/a.py.tests.tools/paths.py.9 must be a line the suite executed, found 9",
        ),
        (
            (*REACH_AT, "tests", PATH_MODULE, "four"),
            ["t"],
            "record.json.reach.tests/a.py.tests.tools/paths.py.four must be a line the suite executed, found four",
        ),
        (
            (*REACH_AT, "tests", PATH_MODULE, "4"),
            [""],
            "record.json.reach.tests/a.py.tests.tools/paths.py.4[0] must be a non-empty string, found an empty string",
        ),
    ],
)
def test_a_reach_record_the_reach_step_does_not_write_is_refused(
    path: Sequence[str | int], value: object, message: str
) -> None:
    with pytest.raises(RecordError) as refused:
        read_reach_record(set_field(mutation_gate.reach_record(reach_run()), path, value))
    assert str(refused.value) == message


def test_a_finished_reach_record_that_names_no_outcome_of_a_suite_or_names_a_shard_never_dealt_is_refused() -> None:
    with pytest.raises(RecordError) as refused:
        read_reach_record(mutation_gate.reach_record(reach_run(reach={})))
    assert str(refused.value) == "record.json ended without measuring tests/a.py, which its shard was dealt"
    with pytest.raises(RecordError) as refused:
        read_reach_record(mutation_gate.reach_record(reach_run(shard=3)), shard=3)
    assert str(refused.value) == "the selection deals the Linux leg's reach into 2 shards, so it has no shard 3"


@pytest.mark.parametrize(
    ("path", "value", "message"),
    [
        (("needed",), 1, "record.json.needed must be an object, found integer 1"),
        (
            ("needed",),
            {PATH_MODULE: "1"},
            'record.json.needed.tools/paths.py must be a finite number, found string "1"',
        ),
        (("available",), None, "record.json.available must be a finite number, found null"),
        (("shard",), -1, "record.json.shard must be an integer of at least 0"),
        (("shards",), 0, "record.json.shards must be an integer of at least 1"),
    ],
)
def test_a_legs_estimate_of_another_kind_is_refused_by_its_path(
    path: Sequence[str | int], value: object, message: str
) -> None:
    with pytest.raises(RecordFieldError) as refused:
        read_record_file(set_field(leg_record(LOCAL_LEG), path, value))
    assert str(refused.value).startswith(message)


@pytest.mark.parametrize(
    ("local", "message"),
    [
        (1, "local-windows.json must be an object, found integer 1"),
        ({**LOCAL_RECORD, "leg": "Mac"}, "local-windows.json.leg must be one of"),
        ({**LOCAL_RECORD, "minutes": 0}, "local-windows.json.minutes must be an integer of at least 1"),
        ({**LOCAL_RECORD, "workers": 0}, "local-windows.json.workers must be an integer of at least 1"),
        ({**LOCAL_RECORD, "x": 1}, 'local-windows.json must be an object of known fields, found unknown field "x"'),
        ({**LOCAL_RECORD, "mutants": []}, "local-windows.json.mutants must be an object, found an array"),
        (
            {**LOCAL_RECORD, "mutants": {PATH_MODULE: [-1]}},
            "local-windows.json.mutants.tools/paths.py[0] must be an integer of at least 0",
        ),
        (
            {**LOCAL_RECORD, "unmeasured_suites": 1},
            "local-windows.json.unmeasured_suites must be an array, found integer 1",
        ),
        ({**LOCAL_RECORD, "seconds": "1"}, 'local-windows.json.seconds must be a finite number, found string "1"'),
        ({**LOCAL_RECORD, "failed_suites": 1}, "local-windows.json.failed_suites must be an object, found integer 1"),
        (
            {**LOCAL_RECORD, "failed_suites": {"t": 1}},
            "local-windows.json.failed_suites.t must be a non-empty string, found integer 1",
        ),
        ({**LOCAL_RECORD, "outcomes": []}, "local-windows.json.outcomes must be an object, found an array"),
        (
            {**LOCAL_RECORD, "outcomes": {PATH_MODULE: 1}},
            "local-windows.json.outcomes.tools/paths.py must be an array, found integer 1",
        ),
        (
            {**LOCAL_RECORD, "outcomes": {PATH_MODULE: [{"status": KILLED, "suites": [], "tests": []}]}},
            "local-windows.json.outcomes.tools/paths.py[0].suites must be the suites a killed mutant ran",
        ),
    ],
)
def test_a_local_run_of_another_kind_is_refused_by_its_path(local: object, message: str) -> None:
    with pytest.raises(RecordFieldError) as refused:
        read_local_file(local)
    assert str(refused.value).startswith(message)


def test_a_local_record_that_names_no_end_was_written_at_its_end_and_one_of_another_kind_is_refused() -> None:
    assert "ended" not in LOCAL_RECORD
    unnamed, ended, stopped = (
        read_local_file(record).local
        for record in (LOCAL_RECORD, {**LOCAL_RECORD, "ended": True}, {**LOCAL_RECORD, "ended": False})
    )
    assert unnamed is not None
    assert stopped is not None
    assert (unnamed == ended, unnamed.ended, stopped.ended) == (True, True, False)
    with pytest.raises(RecordFieldError) as refused:
        read_local_file({**LOCAL_RECORD, "ended": "no"})
    assert str(refused.value).startswith("local-windows.json.ended must be")


def test_a_local_run_of_another_leg_is_refused() -> None:
    with pytest.raises(RecordError) as refused:
        read_local_file({**LOCAL_RECORD, "leg": LINUX_LEG})
    assert str(refused.value) == "local-windows.json holds a local run of the Linux leg, not of the Windows leg"


@pytest.mark.parametrize(
    ("local", "message"),
    [
        (
            {"mutants": {"tools/other.py": [0]}, "outcomes": {"tools/other.py": []}},
            "local-windows.json.mutants names tools/other.py, whose mutants the leg does not run",
        ),
        (
            {"mutants": {PATH_MODULE: [1]}},
            "local-windows.json.mutants.tools/paths.py names [1], not distinct places among its 1",
        ),
        (
            {"mutants": {PATH_MODULE: [0, 0]}},
            "local-windows.json.mutants.tools/paths.py names [0, 0], not distinct places among",
        ),
        (
            {"outcomes": {}},
            "local-windows.json.outcomes holds [], not the modules local-windows.json.mutants names",
        ),
        (
            {"outcomes": {PATH_MODULE: []}},
            "local-windows.json.outcomes.tools/paths.py holds 0 outcomes, not one for each place",
        ),
    ],
)
def test_a_local_run_naming_a_place_that_holds_no_outcome_of_its_own_stops_the_join(
    local: dict[str, Any], message: str
) -> None:
    with pytest.raises(RecordError) as refused:
        read_local_file({**LOCAL_RECORD, **local})
    assert str(refused.value).startswith(message)


def ci_outcome(status: str) -> Outcome:
    """The CI leg's outcome of READ_MUTANT in the shape a leg writes `status`."""
    return Outcome(READ_MUTANT, status, () if status in (NOT_RUN, NOT_REACHED) else ("t",))


def test_a_local_run_naming_two_judged_places_names_each_ci_outcome() -> None:
    selected = Selected("origin/main", "3.8.0", (SelectedModule(PATH_MODULE, 1, (READ_MUTANT, READ_MUTANT), (), True),))
    ci = LegRun(WINDOWS_LEG, 40, 1.5, 2, {PATH_MODULE: [ci_outcome(KILLED), ci_outcome(SURVIVED)]}, {}, [])
    outcome = {"status": KILLED, "suites": ["t"], "tests": []}
    local = {**LOCAL_RECORD, "mutants": {PATH_MODULE: [0, 1]}, "outcomes": {PATH_MODULE: [outcome, outcome]}}
    assert len(selected.modules[0].mutants) == len(ci.outcomes[PATH_MODULE])
    with pytest.raises(RecordError) as refused:
        read_local_file(local, ci)
    assert str(refused.value) == (
        "local-windows.json.mutants.tools/paths.py names [0, 1], whose CI outcomes (killed, survived) left no mutant "
        "without a verdict"
    )


@pytest.mark.parametrize(("status", "listed"), list(itertools.product(LEG_STATUSES, JUDGED_WITHOUT)))
def test_a_local_outcome_stands_only_where_the_ci_leg_left_no_verdict(status: str, listed: str | None) -> None:
    ci = LegRun(WINDOWS_LEG, 40, 1.5, 2, {PATH_MODULE: [ci_outcome(status)]}, *judged_without(listed))
    left = status in (NOT_RUN, ERRORED, TIMED_OUT) or (listed is not None and status in (SURVIVED, NOT_REACHED))
    if left:
        assert read_local_file(LOCAL_RECORD, ci).local is not None
        return
    with pytest.raises(RecordError) as refused:
        read_local_file(LOCAL_RECORD, ci)
    assert str(refused.value) == (
        f"local-windows.json.mutants.tools/paths.py names [0], whose CI outcomes ({status}) left no mutant without a "
        "verdict"
    )


@pytest.mark.parametrize("listed", ["failed_suites", "unmeasured_suites"])
def test_a_local_outcome_naming_a_suite_the_local_run_judged_nothing_with_is_refused(listed: str) -> None:
    suites: dict[str, Any] = {"failed_suites": {}, "unmeasured_suites": []}
    suites[listed] = {"t": "failed unmutated"} if listed == "failed_suites" else ["t"]
    with pytest.raises(RecordFieldError) as error:
        read_local_file({**LOCAL_RECORD, **suites})
    assert str(error.value) == (
        f"local-windows.json.outcomes.tools/paths.py[0].suites must be suites the local run ran, none of them in its "
        f"{listed}, found t, which local-windows.json.{listed} lists"
    )


@pytest.mark.parametrize("listed", ["failed_suites", "unmeasured_suites"])
def test_an_outcome_a_resumed_run_kept_is_not_held_to_its_suites_and_any_other_is(listed: str) -> None:
    # The stopped run killed the mutant at place 0 with `t`, which the run that resumed it lists as judging nothing.
    selected = Selected("origin/main", "3.8.0", (SelectedModule(PATH_MODULE, 1, (READ_MUTANT, READ_MUTANT), (), True),))
    ci = LegRun(WINDOWS_LEG, 40, 1.5, 2, {PATH_MODULE: [ci_outcome(NOT_RUN), ci_outcome(NOT_RUN)]}, {}, [])
    assert len(selected.modules[0].mutants) == len(ci.outcomes[PATH_MODULE])
    suites: dict[str, Any] = {"failed_suites": {}, "unmeasured_suites": []}
    suites[listed] = {"t": "failed unmutated"} if listed == "failed_suites" else ["t"]
    outcome = {"status": KILLED, "suites": ["t"], "tests": []}
    record = {
        **LOCAL_RECORD,
        **suites,
        "mutants": {PATH_MODULE: [1, 0]},
        "outcomes": {PATH_MODULE: [{"status": NOT_RUN, "suites": [], "tests": []}, outcome]},
        "runs": 2,
    }
    local = read_local_file({**record, "kept": {PATH_MODULE: [0]}}, ci).local
    assert local is not None
    assert (local.kept, local.runs) == ({PATH_MODULE: [0]}, 2)
    with pytest.raises(RecordFieldError) as error:
        read_local_file({**record, "kept": {PATH_MODULE: [1]}}, ci)
    assert str(error.value).startswith("local-windows.json.outcomes.tools/paths.py[1].suites must be suites the local")


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("kept", {PATH_MODULE: [1]}, "local-windows.json.kept.tools/paths.py names [1], not distinct places among"),
        ("kept", {PATH_MODULE: [0, 0]}, "local-windows.json.kept.tools/paths.py names [0, 0], not distinct places"),
        ("kept", {"tools/other.py": [0]}, "local-windows.json.kept.tools/other.py names [0], not distinct places"),
        ("kept", [0], "local-windows.json.kept must be"),
        ("kept", {PATH_MODULE: [-1]}, "local-windows.json.kept.tools/paths.py[0] must be an integer of at least 0"),
        ("kept", {PATH_MODULE: ["0"]}, "local-windows.json.kept.tools/paths.py[0] must be an integer of at least 0"),
        ("head", "cd" * 21, "local-windows.json.head must be a lowercase hexadecimal digest of 40 or 64 characters"),
        ("head", "CD" * 20, "local-windows.json.head must be a lowercase hexadecimal digest of 40 or 64 characters"),
        ("runs", 0, "local-windows.json.runs must be"),
        ("runs", "two", "local-windows.json.runs must be"),
    ],
)
def test_kept_places_outside_the_runs_own_or_a_count_of_runs_that_is_no_count_stop_the_join(
    field: str, value: object, message: str
) -> None:
    with pytest.raises(RecordError) as refused:
        read_local_file({**LOCAL_RECORD, field: value})
    assert str(refused.value).startswith(message)


def test_a_local_record_that_names_no_kept_place_or_runs_ran_once_and_keeps_nothing() -> None:
    assert not {"kept", "runs"} & set(LOCAL_RECORD)
    local = read_local_file(LOCAL_RECORD).local
    assert local is not None
    assert (local.kept, local.runs) == ({}, 1)
    assert mutation_gate.local_record(WINDOWS_LEG, local) == {
        **LOCAL_RECORD,
        "ended": True,
        "kept": {},
        "runs": 1,
        "head": "",
    }


def test_a_local_record_that_keeps_every_place_or_names_a_head_of_either_hash_length_reads_back() -> None:
    for head in ("cd" * 20, "cd" * 32):
        local = read_local_file({**LOCAL_RECORD, "kept": {PATH_MODULE: [0]}, "runs": 2, "head": head}).local
        assert local is not None
        assert (local.kept, local.head) == ({PATH_MODULE: [0]}, head)


def test_kept_places_exempt_only_their_own_modules_outcomes_from_the_unjudged_suites() -> None:
    outcome = Outcome(READ_MUTANT, KILLED, ("t",))
    with pytest.raises(RecordFieldError) as error:
        mutation_gate.refuse_unjudged_suites(
            "local-windows.json",
            "local run",
            {PATH_MODULE: [outcome], "tools/other.py": [outcome]},
            {},
            ["t"],
            {"tools/other.py": {0}},
        )
    assert str(error.value).startswith("local-windows.json.outcomes.tools/paths.py[0].suites must be suites the local")


def resume_mutant(line: int) -> Mutant:
    return Mutant(PATH_MODULE, line, "a", "b", Change(0, 0, "b\n"), False)


def test_a_resumed_run_runs_again_what_the_stopped_one_left_without_a_verdict_and_open_beside_an_unjudged_suite() -> (
    None
):
    mutants = [resume_mutant(line) for line in range(6)]
    statuses = (KILLED, SURVIVED, NOT_REACHED, NOT_RUN, ERRORED, TIMED_OUT)
    outcomes = {PATH_MODULE: [Outcome(mutant, status) for mutant, status in zip(mutants, statuses, strict=True)]}
    stopped = mutation_gate.LocalRun(5, 60.0, 2, {PATH_MODULE: [7, 3, 9, 1, 4, 0]}, {}, [], outcomes, False)
    # Not run and errored mutants have no verdict; a survivor and an unreached mutant every reaching suite judged do.
    assert mutation_gate.resumable_places(stopped) == {PATH_MODULE: [1, 4]}
    # A suite the stopped run judged nothing with, unmeasured or failed unmutated, might have killed either.
    for judged_without in (
        replace(stopped, unmeasured_suites=["tests/u.py"]),
        replace(stopped, failed_suites={"tests/f.py": "failed unmutated with exit code 1"}),
    ):
        assert mutation_gate.resumable_places(judged_without) == {PATH_MODULE: [3, 9, 1, 4]}
    assert mutation_gate.resumable_places(replace(stopped, outcomes={PATH_MODULE: outcomes[PATH_MODULE][:1] * 6})) == {}


def test_a_resumed_run_joins_the_stopped_ones_outcomes_kept_with_its_own_its_suites_and_their_time() -> None:
    first, second, third = (resume_mutant(line) for line in (1, 2, 3))
    stopped = mutation_gate.LocalRun(
        5,
        60.0,
        4,
        {PATH_MODULE: [4, 0, 2]},
        {"tests/flaky.py": "failed unmutated", "tests/broken.py": "failed unmutated with exit code 2"},
        ["tests/early.py"],
        {PATH_MODULE: [Outcome(first, KILLED, ("tests/a.py",)), Outcome(second, NOT_RUN), Outcome(third, NOT_RUN)]},
        False,
        {PATH_MODULE: [4]},
        2,
    )
    ran = mutation_gate.LocalRun(
        7,
        30.0,
        2,
        {PATH_MODULE: [0, 2]},
        {"tests/broken.py": "failed unmutated with exit code 1", "tests/late.py": "timed out unmutated"},
        ["tests/later.py"],
        {PATH_MODULE: [Outcome(second, SURVIVED, ("tests/flaky.py",)), Outcome(third, NOT_RUN)]},
        False,
    )
    resumed = mutation_gate.resumed_run(stopped, ran)
    assert resumed == mutation_gate.LocalRun(
        12,
        90.0,
        4,
        {PATH_MODULE: [4, 0, 2]},
        # The flaky suite judged a mutant in the resumed run, so it is no longer named as failed.
        {"tests/broken.py": "failed unmutated with exit code 1", "tests/late.py": "timed out unmutated"},
        ["tests/later.py"],
        {
            PATH_MODULE: [
                Outcome(first, KILLED, ("tests/a.py",)),
                Outcome(second, SURVIVED, ("tests/flaky.py",)),
                Outcome(third, NOT_RUN),
            ]
        },
        False,
        {PATH_MODULE: [4]},
        3,
    )
    assert mutation_gate.resumed_run(stopped, replace(ran, ended=True)).ended


def test_a_mutant_a_resumed_local_run_left_not_run_is_put_down_to_its_stop_and_its_line_names_both_runs() -> None:
    leg = local_leg(LINUX_LEG, ended=False)
    assert leg.local is not None
    leg.local = replace(leg.local, runs=2, minutes=10)
    report = joined(READ_SELECTED, [leg])
    assert (mutation_gate.unfinished_line(report) or "").endswith(
        "Read its output, then run the `unrun` step again, which resumes it."
    )
    assert (
        "a local run on Linux then ran the 1 mutant it left without a verdict, in 2 runs of at most 1 workers for 1 of "
        "their 10 minutes, stopping before its end"
    ) in mutation_gate.summary(report)


@pytest.mark.parametrize("listed", ["failed_suites", "unmeasured_suites"])
def test_a_ci_outcome_is_held_to_the_ci_legs_suites_and_not_the_local_runs(listed: str) -> None:
    # The CI leg timed out on the mutant against `t`, which the local run, running it again, lists as judging nothing.
    ci = LegRun(WINDOWS_LEG, 40, 1.5, 2, {PATH_MODULE: [ci_outcome(TIMED_OUT)]}, {}, [])
    suites: dict[str, Any] = {"failed_suites": {}, "unmeasured_suites": []}
    suites[listed] = {"t": "failed unmutated"} if listed == "failed_suites" else ["t"]
    outcomes = {PATH_MODULE: [{"status": KILLED, "suites": ["u"], "tests": []}]}
    leg = read_local_file({**LOCAL_RECORD, **suites, "outcomes": outcomes}, ci)
    assert leg.outcomes[PATH_MODULE][0].status == TIMED_OUT
    assert mutation_gate.judged_outcomes(leg)[PATH_MODULE][0].status == KILLED


@pytest.mark.parametrize(
    ("entry", "reason"),
    [
        ({"executed_lines": [True]}, "holds a executed_lines that is not a list of line numbers"),
        ({"missing_lines": [False]}, "holds a missing_lines that is not a list of line numbers"),
        ({"excluded_lines": ["1"]}, "holds a excluded_lines that is not a list of line numbers"),
        ({"executed_lines": [1], "contexts": {"1": [True]}}, "holds contexts that do not map a line"),
        ({"executed_lines": [1], "contexts": ["1"]}, "holds contexts that do not map a line"),
        (1, "holds a files entry that is not a module's object"),
    ],
)
def test_a_coverage_report_whose_line_list_holds_a_boolean_or_another_kind_is_refused(
    entry: object, reason: str, tmp_path: Path
) -> None:
    # JSON true and false are Python bools, which isinstance(..., int) alone would take as lines 1 and 0.
    report = tmp_path / "report.json"
    report.write_text(json.dumps({"files": {"module.py": entry}}), encoding="utf-8")
    found = mutation_gate.read_report(report)
    assert isinstance(found, str), found
    assert found.startswith(reason), found
    whole = {"files": {"module.py": {"executed_lines": [1, 2], "contexts": {"1": ["t"]}}}}
    report.write_text(json.dumps(whole), encoding="utf-8")
    assert mutation_gate.read_report(report) == whole


def test_a_coverage_report_measured_without_contexts_is_read(tmp_path: Path) -> None:
    # coverage json writes contexts only with --show-contexts, so an entry without them is a report it wrote.
    report = tmp_path / "report.json"
    plain = {"files": {"module.py": {"executed_lines": [1], "missing_lines": [2], "excluded_lines": []}}}
    report.write_text(json.dumps(plain), encoding="utf-8")
    assert mutation_gate.read_report(report) == plain


def many(count: int, module: str = "tools/calc.py", windows: bool = False) -> SelectedModule:
    """A module with `count` mutants, one on each of its first lines."""
    return SelectedModule(module, count, tuple(mutant(line, module) for line in range(1, count + 1)), (), windows)


def test_a_legs_shards_follow_the_deal_and_a_selection_read_without_one_holds_each_leg_in_one_shard() -> None:
    selected = Selected(
        "origin/main",
        "3.8.0",
        (many(5, "tools/a.py"), many(3, "tools/b.py", windows=True), many(0, "tools/c.py")),
    )
    assert mutation_gate.leg_shards(LINUX_LEG, selected) == 1
    assert mutation_gate.shard_places(LINUX_LEG, selected, 1) == {
        "tools/a.py": [0, 1, 2, 3, 4],
        "tools/b.py": [0, 1, 2],
    }
    assert mutation_gate.leg_shards(WINDOWS_LEG, Selected("origin/main", "3.8.0", (many(5, "tools/a.py"),))) == 0
    dealt = replace(
        selected,
        dealt={
            LINUX_LEG: (2, {"tools/a.py": [1, 2, 1, 2, 1], "tools/b.py": [2, 2, 1]}),
            WINDOWS_LEG: (1, {"tools/b.py": [1, 1, 1]}),
        },
    )
    assert mutation_gate.leg_shards(LINUX_LEG, dealt) == 2
    assert mutation_gate.shard_places(LINUX_LEG, dealt, 1) == {"tools/a.py": [0, 2, 4], "tools/b.py": [2]}
    assert mutation_gate.shard_places(LINUX_LEG, dealt, 2) == {"tools/a.py": [1, 3], "tools/b.py": [0, 1]}
    second = mutation_gate.shard_modules(LINUX_LEG, dealt, 2)
    assert [(chosen.module, [found.line for found in chosen.mutants]) for chosen in second] == [
        ("tools/a.py", [2, 4]),
        ("tools/b.py", [1, 2]),
    ]
    assert mutation_gate.shard_places(WINDOWS_LEG, dealt, 1) == {"tools/b.py": [0, 1, 2]}
    # The deal is the deal step's, read beside the selection, never the selection's own record.
    assert "dealt" not in selection_record(dealt)


class RecordedReachFixtures(unittest.TestCase):
    """A shard of the Linux leg over a fixture repository, run as the workflow runs it: the select step, the reach
    step, and the deal step, then the leg on the reach they recorded, with the real suite runner."""

    def recorded(self, root: Path, folder: Path) -> Selected:
        """The select, reach, and deal steps' records in `folder`, and the selection with its deal."""
        with mock.patch("sys.stdout", io.StringIO()), mock.patch.object(platform_support, "PLATFORM_NAME", LINUX_LEG):
            mutation_gate.select_step(Gate(root, "main", 5, 2, GitClient(), stub_generator, refuse_reach), folder, {})
            selected = read_selection(folder / "mutants.json")
            reaching = Gate(root, "main", 5, 2, GitClient(), stub_generator, stub_reach, measure=measured)
            run = reaching.reach_step(selected, 1)
            (folder / "reach-linux-1.json").write_text(json.dumps(mutation_gate.reach_record(run)), encoding="utf-8")
            mutation_gate.deal_step(reaching, folder, {})
        return replace(selected, dealt=mutation_gate.read_deal(folder / "deal.json", selected))

    def refusing_gate(self, root: Path) -> Gate:
        """A gate whose reach and measurement canary fail a test that runs them, at a clock that never moves."""

        def canary(reach: object) -> str:
            raise AssertionError("a leg on recorded reach runs no measurement canary")

        return Gate(root, "main", 5, 2, GitClient(), stub_generator, refuse_reach, measure=canary, clock=lambda: 100.0)

    def test_a_shard_on_recorded_reach_measures_nothing_and_gives_its_mutants_the_whole_cap(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository"
            FIXTURE.copy(root)
            folder = Path(temporary) / "handed on"
            selected = self.recorded(root, folder)
            reach = mutation_gate.joined_reach(folder, selected, LINUX_LEG)
            with (
                mock.patch.object(platform_support, "PLATFORM_NAME", LINUX_LEG),
                mock.patch("sys.stdout", io.StringIO()),
            ):
                found = self.refusing_gate(root).leg(selected, 1, reach=reach)
        self.assertEqual((1, 1), (found.shard, found.shards))
        self.assertEqual(([], {}), (found.unmeasured_suites, found.failed_suites))
        self.assertNotIn(NOT_RUN, [outcome.status for outcome in found.outcomes["tools/calc.py"]])
        self.assertNotIn(NOT_REACHED, [outcome.status for outcome in found.outcomes["tools/calc.py"]])
        # The cap is 5 minutes of 2 workers, all of it the mutants'.
        self.assertEqual(5 * 60 * 2, found.available)

    def test_a_suite_its_reach_shard_left_unmeasured_leaves_the_legs_survivors_open(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository"
            FIXTURE.copy(root)
            folder = Path(temporary) / "handed on"
            selected = self.recorded(root, folder)
            calc = "tests/tools/test_calc.py"
            stopped = mutation_gate.ReachRun(LINUX_LEG, 1, 1, selected.head, {}, {}, [], ended=False)
            (folder / "reach-linux-1.json").write_text(
                json.dumps(mutation_gate.reach_record(stopped)), encoding="utf-8"
            )
            reach = mutation_gate.joined_reach(folder, selected, LINUX_LEG)
            with (
                mock.patch.object(platform_support, "PLATFORM_NAME", LINUX_LEG),
                mock.patch("sys.stdout", io.StringIO()),
            ):
                found = self.refusing_gate(root).leg(selected, 1, reach=reach)
        self.assertEqual([calc], found.unmeasured_suites)
        self.assertEqual({NOT_REACHED}, {outcome.status for outcome in found.outcomes["tools/calc.py"]})

    def test_the_leg_step_runs_its_shard_on_the_deal_and_the_reach_records_beside_the_selection(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository"
            FIXTURE.copy(root)
            folder = Path(temporary) / "handed on"
            selected = self.recorded(root, folder)
            ran = LegRun(LINUX_LEG, 5, 1.0, 2, {}, {}, [], shard=1)
            with (
                mock.patch.object(Gate, "leg", return_value=ran) as leg,
                mock.patch.object(platform_support, "PLATFORM_NAME", LINUX_LEG),
                mock.patch("sys.stdout", io.StringIO()),
            ):
                self.assertEqual(0, mutation_gate.main(["leg", str(folder), "--shard", "1"], {}))
            leg.assert_called_once_with(selected, 1, mock.ANY, mutation_gate.joined_reach(folder, selected, LINUX_LEG))
            self.assertEqual(selected.dealt, leg.call_args.args[0].dealt)
            # Without the deal, the shard has no mutants of its own to run.
            (folder / "deal.json").unlink()
            with (
                mock.patch.object(platform_support, "PLATFORM_NAME", LINUX_LEG),
                mock.patch("sys.stdout", io.StringIO()),
                self.assertRaisesRegex(RecordError, r"^deal\.json cannot be read"),
            ):
                mutation_gate.main(["leg", str(folder), "--shard", "1"], {})


def test_the_join_refuses_a_legs_shards_without_the_deal_that_dealt_them() -> None:
    # A leg with neither a deal nor a record reads as one shard stopped before its first, as a stopped deal job
    # leaves every leg unrun; SplitRunFixtures shows its line.
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        write_sharded(folder, shard_run(1, lambda found: KILLED), shard_run(2, lambda found: KILLED))
        assert mutation_gate.join(folder).finished
        (folder / "deal.json").unlink()
        with pytest.raises(RecordError) as refused:
            mutation_gate.join(folder)
    assert str(refused.value) == "the deal job wrote no deal.json, so the Linux leg's shards have no deal: read its log"


# 45 mutants of one module, which the deal step dealt into two shards, each holding every other place.
SHARDED = Selected(
    "origin/main", "3.8.0", (many(45),), "cd" * 20, dealt={LINUX_LEG: (2, {"tools/calc.py": [2, 1] * 22 + [2]})}
)


def shard_run(shard: int, statuses: Callable[[Mutant], str], **fields: Any) -> LegRun:
    """Shard `shard` of SHARDED's Linux leg, each of its mutants given the status `statuses` names."""
    (chosen,) = mutation_gate.shard_modules(LINUX_LEG, SHARDED, shard)
    outcomes = [
        Outcome(found, status, () if status == NOT_RUN else ("t",))
        for found in chosen.mutants
        for status in [statuses(found)]
    ]
    return LegRun(LINUX_LEG, 40, 60.0 * shard, 4, {chosen.module: outcomes}, {}, [], shard=shard, shards=2, **fields)


def write_sharded(folder: Path, *runs: LegRun, names: Sequence[str] = ()) -> None:
    """The selection SHARDED, its deal, and each shard's run, each in the file of its shard or of `names` at its
    place."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "mutants.json").write_text(json.dumps(selection_record(SHARDED)), encoding="utf-8")
    deal = mutation_gate.deal_record(SHARDED, SHARDED.dealt)
    (folder / "deal.json").write_text(json.dumps(deal), encoding="utf-8")
    for index, run in enumerate(runs):
        name = names[index] if index < len(names) else f"outcomes-linux-{run.shard}.json"
        (folder / name).write_text(json.dumps(leg_record(run)), encoding="utf-8")


def test_a_legs_shards_join_into_the_leg_each_mutant_at_its_place() -> None:
    first = shard_run(1, lambda found: KILLED, needed={"tools/calc.py": 10.0}, available=100.0)
    second = shard_run(2, lambda found: SURVIVED if found.line == 45 else KILLED, needed={"tools/calc.py": 5.0})
    second = replace(second, unmeasured_suites=["tests/u.py"], failed_suites={"tests/f.py": "failed unmutated"})
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        write_sharded(folder, first, second)
        _, (leg,) = mutation_gate.read_run(folder)
        result = mutation_gate.join(folder)
    assert [found.mutant.line for found in leg.outcomes["tools/calc.py"]] == list(range(1, 46))
    assert [found.status for found in leg.outcomes["tools/calc.py"]] == [KILLED] * 44 + [SURVIVED]
    assert (leg.shard, leg.shards, leg.workers, leg.seconds, leg.minutes) == (0, 2, 8, 120.0, 40)
    assert (leg.needed, leg.available) == ({"tools/calc.py": 15.0}, 100.0)
    assert (leg.unmeasured_suites, leg.failed_suites) == (["tests/u.py"], {"tests/f.py": "failed unmutated"})
    # A suite one shard left unmeasured beside a survivor leaves the run unfinished, as a whole leg's would.
    assert not result.finished
    assert "- On Linux, 2 shards of 8 workers in all ran for at most 2 of each one's 40 minutes;" in result.text
    assert "| `tools/calc.py` | Linux | 45 | 45 | 44 | 0 | 0 | 1 | 0 | 0 | 0 | 98% (44 of 45) |" in result.text


@pytest.mark.parametrize(
    ("runs", "names", "error", "message"),
    [
        (
            [1, 2, 2, 2],
            ["outcomes-linux-1.json", "outcomes-linux-2.json", "outcomes-linux-3.json", "outcomes-linux-4.json"],
            RecordError,
            "outcomes-linux-3.json, outcomes-linux-4.json names a shard of the Linux leg its selection does not deal",
        ),
        (
            [1, 1],
            ["outcomes-linux-1.json", "outcomes-linux-2.json"],
            RecordError,
            "outcomes-linux-2.json holds the Linux leg's run of shard 1 of the leg, not of shard 2 of the leg",
        ),
        (
            [1, 2, 2],
            ["outcomes-linux-1.json", "outcomes-linux-2.json", "outcomes-linux-3.json"],
            RecordError,
            "outcomes-linux-3.json names a shard of the Linux leg its selection does not deal",
        ),
        (
            [1, 2, 2],
            ["outcomes-linux-1.json", "outcomes-linux-2.json", "outcomes-linux.json"],
            RecordError,
            "outcomes-linux.json holds the whole Linux leg's run beside its shards' outcomes-linux-1.json, "
            "outcomes-linux-2.json",
        ),
    ],
)
def test_a_misnamed_stray_or_doubled_shard_stops_the_join(
    runs: Sequence[int], names: Sequence[str], error: type[Exception], message: str
) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        write_sharded(folder, *(shard_run(shard, lambda found: KILLED) for shard in runs), names=names)
        with pytest.raises(error) as stopped:
            mutation_gate.join(folder)
    assert str(stopped.value) == message


@pytest.mark.parametrize("written", [[1], []], ids=["one shard wrote no record", "no shard wrote one"])
def test_a_shard_that_left_no_record_leaves_its_mutants_not_run_beside_the_other_shards_outcomes(
    written: list[int],
) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        write_sharded(folder, *(shard_run(shard, lambda found: KILLED) for shard in written))
        _, (leg,) = mutation_gate.read_run(folder)
        result = mutation_gate.join(folder)
    (module,) = leg.outcomes
    statuses = [found.status for found in leg.outcomes[module]]
    first = mutation_gate.shard_places(LINUX_LEG, SHARDED, 1)[module]
    assert statuses == [KILLED if place in first and written else NOT_RUN for place in range(45)]
    assert leg.stopped == ((2,) if written else (1, 2))
    assert not result.finished
    left = 45 - len(first) if written else 45
    lead = (
        "shard 2 of the Linux leg stopped before its end, so the mutants it had not reached did not run"
        if written
        else "shard 1 of the Linux leg and shard 2 of the Linux leg stopped before their end, so the mutants they "
        "had not reached did not run"
    )
    assert result.text.startswith(
        f"**Unfinished, so not a verdict:** {lead}: {left} of the 45 mutants of `{module}` did not run on Linux. Read "
        f"{'its' if written else 'their'} log, and rerun the gate.\n"
    )
    assert f"A leg step that stopped before its end cut `{module}` short on Linux: {left} mutants did not run." in (
        result.text
    )
    assert (
        "2 shards of 4 workers in all" if written else "On Linux, which left no record of its mutants;"
    ) in result.text


def test_a_shard_record_written_as_it_went_joins_the_outcomes_it_reached_and_names_its_stop() -> None:
    complete = shard_run(1, lambda found: KILLED)
    partial = shard_run(2, lambda found: SURVIVED if found.line < 20 else NOT_RUN, stopped=(2,))
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        write_sharded(folder, complete, partial)
        written = json.loads((folder / "outcomes-linux-2.json").read_text(encoding="utf-8"))
        assert (
            written["ended"],
            json.loads((folder / "outcomes-linux-1.json").read_text(encoding="utf-8"))["ended"],
        ) == (False, True)
        assert read_leg(folder / "outcomes-linux-2.json", SHARDED, LINUX_LEG, 2) == partial
        _, (leg,) = mutation_gate.read_run(folder)
        result = mutation_gate.join(folder)
    (module,) = leg.outcomes
    assert leg.stopped == (2,)
    assert [found.status for found in leg.outcomes[module]] == [
        KILLED if line % 2 == 0 else SURVIVED if line < 20 else NOT_RUN for line in range(1, 46)
    ]
    assert not result.finished
    assert result.text.startswith(
        "**Unfinished, so not a verdict:** shard 2 of the Linux leg stopped before its end, so the mutants it had "
        "not reached did not run: "
        f"13 of the 45 mutants of `{module}` did not run on Linux. Read its log, and rerun the gate.\n"
    )
    assert "of each one's 40 minutes, shard 2 of the Linux leg stopping before its end;" in result.text
    assert f"| `{module}` | Linux | 45 | 45 | 22 | 0 | 0 | 10 | 0 | 13 | 0 | 69% (22 of 32) |" in result.text


def test_a_stopped_shard_and_a_shard_its_cap_cut_short_each_lead_the_summary_with_their_own_sentence() -> None:
    capped = shard_run(1, lambda found: NOT_RUN if found.line > 36 else KILLED)
    stopped = shard_run(2, lambda found: NOT_RUN if found.line > 20 else SURVIVED, stopped=(2,))
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        write_sharded(folder, capped, stopped)
        _, (leg,) = mutation_gate.read_run(folder)
        result = mutation_gate.join(folder)
    (module,) = leg.outcomes
    first = set(mutation_gate.shard_places(LINUX_LEG, SHARDED, 1)[module])
    assert leg.dealt == {module: [1 if place in first else 2 for place in range(45)]}
    assert [found.status for found in leg.outcomes[module]] == [
        (KILLED if line <= 36 else NOT_RUN) if line - 1 in first else (SURVIVED if line <= 20 else NOT_RUN)
        for line in range(1, 46)
    ]
    assert not result.finished
    assert result.text.startswith(
        "**Unfinished, so not a verdict:** shard 2 of the Linux leg stopped before its end, so the mutants it had not "
        f"reached did not run: 13 of the 45 mutants of `{module}` did not run on Linux. Read its log, and rerun the "
        f"gate. A leg's cap cut the run short: 4 of the 45 mutants of `{module}` did not run on Linux. Split the pull "
        "request, or move its module-level tables into the functions that use them, until it finishes.\n"
    ), result.text
    assert (
        f"\n\nA leg step that stopped before its end cut `{module}` short on Linux: 13 mutants did not run.\n\n"
        f"The cap cut `{module}` short on Linux: 4 mutants did not run.\n"
    ) in result.text


def test_a_mutant_two_legs_left_not_run_for_two_causes_is_named_under_each_on_its_own_leg() -> None:
    linux = LegRun(LINUX_LEG, 40, 60.0, 4, {PATH_MODULE: [Outcome(READ_MUTANT, NOT_RUN)]}, {}, [], stopped=(0,))
    windows = LegRun(WINDOWS_LEG, 40, 2400.0, 2, {PATH_MODULE: [Outcome(READ_MUTANT, NOT_RUN)]}, {}, [])
    report = joined(READ_SELECTED, [linux, windows])
    line = mutation_gate.unfinished_line(report)
    assert line == (
        "**Unfinished, so not a verdict:** the Linux leg stopped before its end, so the mutants it had not reached did "
        f"not run: 1 of the 1 mutants of `{PATH_MODULE}` did not run on Linux. Read its log, and rerun the gate. A "
        f"leg's cap cut the run short: 1 of the 1 mutants of `{PATH_MODULE}` did not run on Windows. Split the pull "
        "request, or move its module-level tables into the functions that use them, until it finishes."
    )
    text = mutation_gate.summary(report)
    assert (
        f"\n\nA leg step that stopped before its end cut `{PATH_MODULE}` short on Linux: 1 mutants did not run.\n\n"
        f"The cap cut `{PATH_MODULE}` short on Windows: 1 mutants did not run.\n"
    ) in text


def local_leg(leg: str, ended: bool, stopped: tuple[int, ...] = ()) -> LegRun:
    """A CI leg that left READ_MUTANT not run, completed by a local run that left it not run too, ended or not."""
    local = mutation_gate.LocalRun(
        5, 60.0, 1, {PATH_MODULE: [0]}, {}, [], {PATH_MODULE: [Outcome(READ_MUTANT, NOT_RUN)]}, ended
    )
    return LegRun(
        leg, 40, 60.0, 2, {PATH_MODULE: [Outcome(READ_MUTANT, NOT_RUN)]}, {}, [], local=local, stopped=stopped
    )


def test_a_mutant_a_local_run_that_ended_left_not_run_is_put_down_to_the_cap_whatever_stopped_the_ci_leg() -> None:
    report = joined(READ_SELECTED, [local_leg(LINUX_LEG, ended=True, stopped=(0,))])
    assert mutation_gate.unfinished_line(report) == (
        f"**Unfinished, so not a verdict:** a leg's cap cut the run short: 1 of the 1 mutants of `{PATH_MODULE}` did "
        "not run on Linux. Split the pull request, or move its module-level tables into the functions that use them, "
        "until it finishes."
    )
    text = mutation_gate.summary(report)
    assert f"\n\nThe cap cut `{PATH_MODULE}` short on Linux: 1 mutants did not run.\n" in text
    assert "stopped before" not in text


def test_local_runs_stopped_on_both_legs_are_named_in_one_sentence_with_the_advice_to_resume_each() -> None:
    report = joined(READ_SELECTED, [local_leg(LINUX_LEG, ended=False), local_leg(WINDOWS_LEG, ended=False)])
    assert mutation_gate.unfinished_line(report) == (
        "**Unfinished, so not a verdict:** the local run on Linux and the local run on Windows stopped before their "
        f"end, so the mutants they had not reached did not run: 1 of the 1 mutants of `{PATH_MODULE}` did not run on "
        "Linux and Windows. Read their output, then run the `unrun` step again on each one's platform, which resumes "
        "it."
    )
    assert (
        f"\n\nA local run that stopped before its end cut `{PATH_MODULE}` short on Linux and Windows: 1 mutants did "
        "not run.\n"
    ) in mutation_gate.summary(report)


class LegStopFixtures(unittest.TestCase):
    """The leg step through `main`, stopped partway as a failed or cancelled step stops it, whose record the upload,
    which runs whatever the step did, then hands on, with the worktrees, the reach, and
    the suites replaced, so only what its record holds shows."""

    SELECTED = Selected(
        "origin/main",
        "3.8.0",
        (
            SelectedModule(
                "tools/calc.py",
                5,
                tuple(mutant(line) for line in range(1, 6)),
                (),
                False,
                hashlib.sha256(CALC.encode()).hexdigest(),
            ),
        ),
        "ef" * 20,
    )

    def stopped_leg(self, folder: Path, tree: Path, reach: ReachRunner, run: SuiteRunner, shard: int) -> None:
        git_client = mock.create_autospec(GitClient, instance=True)
        git_client.output.return_value = self.SELECTED.head + "\n"
        with (
            mock.patch.object(platform_support, "PLATFORM_NAME", LINUX_LEG),
            mock.patch.object(mutation_gate, "GitClient", return_value=git_client),
            mock.patch.object(mutation_gate, "Gate", functools.partial(Gate, reach=reach, run=run, measure=measured)),
            mock.patch.object(mutation_gate, "worktrees", return_value=contextlib.nullcontext([tree])),
            mock.patch.object(mutation_gate, "reaching_suites", return_value=["tests/test_calc.py"]),
            mock.patch("sys.stdout", io.StringIO()),
            self.assertRaises(Stopped),
        ):
            mutation_gate.main(["leg", str(folder), *(("--shard", str(shard)) if shard else ())], {})

    def run_stopped(self, reach: ReachRunner, run: SuiteRunner, shard: int = 1) -> tuple[LegRun, mutation_gate.Result]:
        """The record the leg step left, of shard `shard` or, with 0, of the whole leg, and the join of it."""
        with tempfile.TemporaryDirectory() as temporary:
            folder, tree = Path(temporary) / "handed on", Path(temporary) / "tree"
            folder.mkdir()
            (tree / "tools").mkdir(parents=True)
            # The bytes the selection's digest names, never with the platform's line endings.
            (tree / "tools" / "calc.py").write_bytes(CALC.encode())
            selected = self.SELECTED
            if shard:
                # A shard runs its share of the deal on the reach its leg's reach step recorded.
                suite = "tests/test_calc.py"
                selected = replace(
                    selected, suites=(suite,), reach={LINUX_LEG: ((suite,),)}, unmeasurable={LINUX_LEG: ()}
                )
                deal = mutation_gate.deal_record(selected, {LINUX_LEG: (1, {"tools/calc.py": [1] * 5})})
                (folder / "deal.json").write_text(json.dumps(deal), encoding="utf-8")
                recorded = mutation_gate.ReachRun(
                    LINUX_LEG, 1, 1, selected.head, {suite: stub_reach(tree, suite, None, 0.0)}, {}, []
                )
                record = mutation_gate.reach_record(recorded)
                (folder / "reach-linux-1.json").write_text(json.dumps(record), encoding="utf-8")
            (folder / "mutants.json").write_text(json.dumps(selection_record(selected)), encoding="utf-8")
            self.stopped_leg(folder, tree, reach, run, shard)
            name = f"outcomes-linux-{shard}.json" if shard else "outcomes-linux.json"
            return read_leg(folder / name, selected, LINUX_LEG, shard), mutation_gate.join(folder)

    def test_a_leg_stopped_after_two_mutants_leaves_their_outcomes_and_the_rest_not_run(self) -> None:
        verdicts = iter((KILLED, SURVIVED))

        def run(tree: Path, suite: str, timeout: float, tests: Sequence[str]) -> str:
            found = next(verdicts, None)
            if found is None:
                raise Stopped
            return found

        leg, result = self.run_stopped(stub_reach, run)
        self.assertEqual((1, (1,)), (leg.shard, leg.stopped))
        self.assertEqual(
            [KILLED, SURVIVED, NOT_RUN, NOT_RUN, NOT_RUN], [found.status for found in leg.outcomes["tools/calc.py"]]
        )
        self.assertEqual({"tools/calc.py": 5.0}, leg.needed)
        self.assertFalse(result.finished)
        self.assertTrue(
            result.text.startswith(
                "**Unfinished, so not a verdict:** shard 1 of the Linux leg stopped before its end, so the mutants it "
                "had not reached did not run: 3 of the 5 mutants of "
                "`tools/calc.py` did not run on Linux. Read its log, and rerun the gate.\n"
            ),
            result.text,
        )
        self.assertIn("| `tools/calc.py` | Linux | 5 | 5 | 1 | 0 | 0 | 1 | 0 | 3 | 0 | 50% (1 of 2) |", result.text)

    def test_a_whole_leg_stopped_after_a_mutant_is_named_as_the_leg_rather_than_a_shard(self) -> None:
        # The leg step without --shard, as a local run of the whole leg writes it.
        verdicts = iter((KILLED,))

        def run(tree: Path, suite: str, timeout: float, tests: Sequence[str]) -> str:
            found = next(verdicts, None)
            if found is None:
                raise Stopped
            return found

        leg, result = self.run_stopped(stub_reach, run, shard=0)
        self.assertEqual((0, (0,)), (leg.shard, leg.stopped))
        self.assertEqual([KILLED] + [NOT_RUN] * 4, [found.status for found in leg.outcomes["tools/calc.py"]])
        self.assertTrue(
            result.text.startswith(
                "**Unfinished, so not a verdict:** the Linux leg stopped before its end, so the mutants it had not "
                "reached did not run: 4 of the 5 mutants of `tools/calc.py` did not run on Linux. Read its log, and "
                "rerun the gate.\n"
            ),
            result.text,
        )
        self.assertIn(
            "- On Linux, 1 workers ran for 0 of its 40 minutes, the Linux leg stopping before its end;", result.text
        )

    def test_a_leg_stopped_in_its_reach_pass_leaves_every_mutant_not_run(self) -> None:
        # Only the whole leg, as a local run writes it, measures its own reach; a shard reads its leg's recorded one.
        def reach(tree: Path, suite: str, modules: object, timeout: float) -> Reach:
            raise Stopped

        def run(tree: Path, suite: str, timeout: float, tests: Sequence[str]) -> str:
            raise AssertionError("no mutant runs once the reach pass stopped")

        leg, result = self.run_stopped(reach, run, shard=0)
        self.assertEqual((0,), leg.stopped)
        self.assertEqual([NOT_RUN] * 5, [found.status for found in leg.outcomes["tools/calc.py"]])
        self.assertFalse(result.finished)
        self.assertIn("5 of the 5 mutants of `tools/calc.py` did not run on Linux", result.text)


class Stopped(Exception):
    """The leg step's end partway, as a failure, a cancellation, or its job's time limit ends it."""


def test_a_shard_record_of_the_whole_leg_another_deal_or_another_shards_mutants_stops_the_join() -> None:
    whole = replace(shard_run(2, lambda found: KILLED), shard=0, shards=1)
    deal = replace(shard_run(2, lambda found: KILLED), shards=3)
    every = replace(shard_run(2, lambda found: KILLED), outcomes=shard_run(1, lambda found: KILLED).outcomes)
    elsewhere = replace(shard_run(2, lambda found: KILLED), outcomes={"tools/other.py": []})
    for run, message in (
        (whole, "outcomes-linux-2.json holds the Linux leg's run of the whole leg, not of shard 2 of the leg"),
        (deal, "outcomes-linux-2.json deals the Linux leg into 3 shards, not the 2 its selection deals"),
        (every, "outcomes-linux-2.json holds 22 outcomes of tools/calc.py, not one for each of its mutants"),
        (elsewhere, "outcomes-linux-2.json holds no outcomes of tools/calc.py, so its mutants have no verdict"),
    ):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            write_sharded(folder, shard_run(1, lambda found: KILLED))
            (folder / "outcomes-linux-2.json").write_text(json.dumps(leg_record(run)), encoding="utf-8")
            with pytest.raises(RecordError) as stopped:
                mutation_gate.join(folder)
        assert str(stopped.value) == message


def test_a_shard_holding_a_module_only_another_shard_runs_names_the_shard() -> None:
    selected = Selected(
        "origin/main",
        "3.8.0",
        (many(41, "tools/a.py"), many(1, "tools/b.py")),
        "cd" * 20,
        dealt={LINUX_LEG: (2, {"tools/a.py": [1] * 41, "tools/b.py": [2]})},
    )
    (first,) = mutation_gate.shard_modules(LINUX_LEG, selected, 1)
    outcomes = {
        "tools/a.py": [Outcome(found, KILLED, ("t",)) for found in first.mutants],
        "tools/b.py": [Outcome(mutant(1, "tools/b.py"), KILLED, ("t",))],
    }
    run = LegRun(LINUX_LEG, 40, 1.0, 1, outcomes, {}, [], shard=1, shards=2)
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "outcomes-linux-1.json"
        path.write_text(json.dumps(leg_record(run)), encoding="utf-8")
        with pytest.raises(RecordError) as stopped:
            read_leg(path, selected, LINUX_LEG, 1)
    assert str(stopped.value) == (
        "outcomes-linux-1.json holds outcomes of tools/b.py, whose mutants the Linux leg's shard 1 does not run"
    )


def test_artifacts_downloaded_into_folders_of_their_own_are_read_and_a_name_found_twice_stops_the_join() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        write_sharded(folder / "mutation-mutants")
        for shard in (1, 2):
            write_sharded(folder / f"mutation-linux-{shard}", shard_run(shard, lambda found: KILLED))
            (folder / f"mutation-linux-{shard}" / "mutants.json").unlink()
            (folder / f"mutation-linux-{shard}" / "deal.json").unlink()
        assert mutation_gate.join(folder).finished
        (folder / "mutants.json").write_text(json.dumps(selection_record(SHARDED)), encoding="utf-8")
        with pytest.raises(RuntimeError) as stopped:
            mutation_gate.join(folder)
    assert str(stopped.value).startswith(f"{folder} holds mutants.json twice, at ")


def test_a_local_run_of_a_leg_that_ran_no_mutant_stops_the_join() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        write_sharded(folder, shard_run(1, lambda found: KILLED), shard_run(2, lambda found: KILLED))
        (folder / "local-windows.json").write_text("{}", encoding="utf-8")
        with pytest.raises(RecordError) as stopped:
            mutation_gate.join(folder)
    assert str(stopped.value) == "local-windows.json holds a local run of a leg that ran no mutant of this run"


def test_a_local_run_completes_a_sharded_leg_from_its_own_file() -> None:
    first = shard_run(1, lambda found: KILLED)
    second = shard_run(2, lambda found: NOT_RUN if found.line == 45 else KILLED)
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        write_sharded(folder, first, second)
        assert not mutation_gate.join(folder).finished
        local = mutation_gate.LocalRun(
            5, 1.0, 1, {"tools/calc.py": [44]}, {}, [], {"tools/calc.py": [Outcome(mutant(45), KILLED, ("t",))]}
        )
        (folder / "local-linux.json").write_text(json.dumps(local_record(LINUX_LEG, local)), encoding="utf-8")
        _, (leg,) = mutation_gate.read_run(folder)
        result = mutation_gate.join(folder)
    assert leg.local == local
    assert result.finished


DEAL_MODULE = "tools/calc.py"


def deal_mutant(line: int) -> Mutant:
    return Mutant(DEAL_MODULE, line, "a", "b", Change(0, 0, ""), False, None)


def deal_selection(lines: Sequence[int]) -> Selected:
    """A selection of one module the Windows leg does not run, a mutant at each of `lines`, and its two reaching
    suites dealt into a reach shard each."""
    chosen = SelectedModule(DEAL_MODULE, len(lines), tuple(deal_mutant(line) for line in lines), (), False)
    return Selected(
        "origin/main",
        "3.8.0",
        (chosen,),
        "cd" * 20,
        ("tests/big.py", "tests/small.py"),
        reach={LINUX_LEG: (("tests/big.py",), ("tests/small.py",))},
        unmeasurable={LINUX_LEG: ()},
    )


def deal_reach(big: float, small: float, small_lines: Sequence[int]) -> dict[str, Reach]:
    """The big suite executes line 1 alone, and the small one each of `small_lines`, each run whole."""
    return {
        "tests/big.py": Reach(big, {DEAL_MODULE: frozenset({1})}),
        "tests/small.py": Reach(small, {DEAL_MODULE: frozenset(small_lines)}),
    }


def test_a_mutants_planned_seconds_are_every_planned_suites_share_of_its_time() -> None:
    reach = {
        "tests/a.py": Reach(10.0, {DEAL_MODULE: frozenset({3})}, {DEAL_MODULE: {3: frozenset({"t1", "t2"})}}, 4),
        "tests/b.py": Reach(30.0, {DEAL_MODULE: frozenset({3})}),
    }
    # Half of tests/a.py's tests and the whole of tests/b.py: what the mutant costs when it survives both.
    assert mutation_gate.planned_seconds(deal_mutant(3), reach) == 35.0
    assert estimated_seconds(deal_mutant(3), reach) == 5.0
    assert mutation_gate.planned_seconds(deal_mutant(4), reach) == 0.0


def test_the_deal_weighs_each_mutant_by_its_planned_seconds_not_by_count() -> None:
    lines = range(1, 12)
    # A shard holds 40 minutes of 4 workers filled to 80%: 7,680 seconds. The import-time mutant at line 1 costs
    # 7,000 and the ten others 400 each, so two shards: the costly one alone, and the ten together.
    dealt = mutation_gate.dealt_mutants(LINUX_LEG, deal_selection(lines), deal_reach(7000.0, 400.0, range(2, 12)))
    assert dealt == (2, {DEAL_MODULE: [1] + [2] * 10})


def test_the_deal_needs_a_shard_a_mutant_at_most_and_stops_at_eight() -> None:
    def shards(count: int, seconds: float) -> int:
        lines = range(2, 2 + count)
        return mutation_gate.dealt_mutants(LINUX_LEG, deal_selection(lines), deal_reach(1.0, seconds, lines))[0]

    assert shards(3, 7680.0) == 3
    assert shards(20, 7680.0) == 8
    # Three mutants never fill four shards, and mutants no suite reaches cost nothing, so one shard holds them.
    assert shards(3, 100000.0) == 3
    assert shards(5, 0.0) == 1


def test_mutants_no_suite_reaches_still_fill_every_shard_the_count_names() -> None:
    # One mutant costs 30,000 seconds, four shards' worth, and two cost nothing, since no suite reaches their lines;
    # at most one shard a mutant makes three, and each must hold one, or the deal's reader refuses the empty one.
    selected = deal_selection([1, 2, 3])
    dealt = mutation_gate.dealt_mutants(LINUX_LEG, selected, deal_reach(30000.0, 0.0, []))
    assert dealt == (3, {DEAL_MODULE: [1, 2, 3]})
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "deal.json"
        path.write_text(json.dumps(mutation_gate.deal_record(selected, {LINUX_LEG: dealt})), encoding="utf-8")
        assert mutation_gate.read_deal(path, selected) == {LINUX_LEG: dealt}


def joined_deal_reach() -> Any:
    """The Linux leg's reach of deal_selection(range(1, 12)), joined from its two shards."""
    return mutation_gate.ReachRun(
        LINUX_LEG, 0, 2, "cd" * 20, deal_reach(7000.0, 400.0, range(2, 12)), {}, [], ended=True
    )


def write_deal_reach(folder: Path, selected: Selected, second: bool = True) -> None:
    """The Linux leg's reach records of deal_selection, each shard's own share; the second left out when not
    `second`."""
    reach = deal_reach(7000.0, 400.0, range(2, 12))
    for shard, suite in ((1, "tests/big.py"), (2, "tests/small.py")):
        if shard == 2 and not second:
            continue
        run = mutation_gate.ReachRun(LINUX_LEG, shard, 2, selected.head, {suite: reach[suite]}, {}, [])
        (folder / f"reach-linux-{shard}.json").write_text(json.dumps(mutation_gate.reach_record(run)), encoding="utf-8")


def test_a_legs_reach_joins_its_shards_and_a_shard_with_no_record_and_the_unmeasurable_suites_go_unmeasured() -> None:
    selected = replace(
        deal_selection(range(1, 12)),
        suites=("tests/big.py", "tests/small.py", "tests/long.py"),
        unmeasurable={LINUX_LEG: ("tests/long.py",)},
    )
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        write_deal_reach(folder, selected)
        assert mutation_gate.joined_reach(folder, selected, LINUX_LEG) == replace(
            joined_deal_reach(), unmeasured_suites=["tests/long.py"]
        )
        (folder / "reach-linux-2.json").unlink()
        assert mutation_gate.joined_reach(folder, selected, LINUX_LEG) == mutation_gate.ReachRun(
            LINUX_LEG,
            0,
            2,
            "cd" * 20,
            {"tests/big.py": deal_reach(7000.0, 400.0, ())["tests/big.py"]},
            {},
            ["tests/small.py", "tests/long.py"],
            ended=False,
        )


def test_the_deal_record_reads_back_and_one_the_deal_step_does_not_write_is_refused() -> None:
    selected = deal_selection(range(1, 12))
    dealt = {LINUX_LEG: (2, {DEAL_MODULE: [1] + [2] * 10})}
    written = mutation_gate.deal_record(selected, dealt)
    assert written == {"head": "cd" * 20, "legs": {LINUX_LEG: {"shards": 2, "places": {DEAL_MODULE: [1] + [2] * 10}}}}

    def read(record: dict[str, Any]) -> Any:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "deal.json"
            path.write_text(json.dumps(record), encoding="utf-8")
            return mutation_gate.read_deal(path, selected)

    assert read(written) == dealt
    refusals = [
        (
            {**written, "head": "ef" * 20},
            f"deal.json dealt the mutants at {'ef' * 20}, and the selection records {'cd' * 20}",
        ),
        ({**written, "legs": {}}, "deal.json deals no shard of the Linux leg, whose mutants the selection runs"),
        (
            {**written, "legs": {**written["legs"], WINDOWS_LEG: {"shards": 1, "places": {}}}},
            "deal.json deals the Windows leg, which runs none of the selection's mutants",
        ),
        (
            set_field(json.loads(json.dumps(written)), ("legs", LINUX_LEG, "places", DEAL_MODULE), [1] * 10),
            "deal.json deals 10 of tools/calc.py's mutants on the Linux leg, not one for each of its 11",
        ),
        (
            set_field(json.loads(json.dumps(written)), ("legs", LINUX_LEG, "places"), {}),
            "deal.json deals 0 of tools/calc.py's mutants on the Linux leg, not one for each of its 11",
        ),
        (
            set_field(json.loads(json.dumps(written)), ("legs", LINUX_LEG, "places", DEAL_MODULE, 0), 3),
            "deal.json.legs.Linux.places.tools/calc.py[0] must be an integer from 1 to 2, found integer 3",
        ),
        (
            set_field(json.loads(json.dumps(written)), ("legs", LINUX_LEG, "places", DEAL_MODULE, 0), 2),
            "deal.json deals no mutant to shard 1 of the Linux leg",
        ),
        (
            set_field(json.loads(json.dumps(written)), ("legs", LINUX_LEG, "shards"), 9),
            "deal.json.legs.Linux.shards must be an integer from 1 to 8, found integer 9",
        ),
        (
            set_field(json.loads(json.dumps(written)), ("legs", LINUX_LEG, "places", "tools/other.py"), [1]),
            "deal.json deals tools/other.py, whose mutants the Linux leg does not run",
        ),
    ]
    for record, message in refusals:
        with pytest.raises(RecordError) as refused:
            read(record)
        assert str(refused.value) == message


def test_a_deal_names_no_commit_only_beside_a_selection_of_no_module(tmp_path: Path) -> None:
    path = tmp_path / "deal.json"

    def refusal(head: str, selected: Selected) -> str:
        path.write_text(json.dumps({"head": head, "legs": {}}), encoding="utf-8")
        with pytest.raises(RecordError) as refused:
            mutation_gate.read_deal(path, selected)
        return str(refused.value)

    empty = Selected("origin/main", "3.8.0", ())
    path.write_text(json.dumps(mutation_gate.deal_record(empty, {})), encoding="utf-8")
    assert mutation_gate.read_deal(path, empty) == {}
    assert (
        refusal("ef" * 20, empty) == f"deal.json dealt the mutants at {'ef' * 20}, and the selection records no commit"
    )
    unnamed = (
        "deal.json.head must be a lowercase hexadecimal digest of 40 or 64 characters, found a string of 0 characters"
    )
    selected = deal_selection(range(1, 12))
    assert refusal("", selected) == unnamed
    assert refusal("", replace(selected, head="")) == unnamed


def test_the_deal_step_deals_each_legs_mutants_from_its_reach_records_and_names_each_legs_shards() -> None:
    selected = deal_selection(range(1, 12))
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        (folder / "mutants.json").write_text(json.dumps(selection_record(selected)), encoding="utf-8")
        write_deal_reach(folder, selected)
        outputs = folder / "outputs.txt"
        with mock.patch("sys.stdout", io.StringIO()) as printed:
            assert mutation_gate.main(["deal", str(folder)], {"GITHUB_OUTPUT": str(outputs)}) == 0
        assert outputs.read_text(encoding="utf-8") == "linux=[1, 2]\nwindows=[]\n"
        assert printed.getvalue() == "The Linux leg runs in 2 shards\n"
        assert mutation_gate.read_deal(folder / "deal.json", selected) == {
            LINUX_LEG: (2, {DEAL_MODULE: [1] + [2] * 10})
        }
        # Without the second shard's record, the ten mutants only the small suite reaches cost nothing yet.
        (folder / "reach-linux-2.json").unlink()
        outputs.unlink()
        with mock.patch("sys.stdout", io.StringIO()):
            assert mutation_gate.main(["deal", str(folder)], {"GITHUB_OUTPUT": str(outputs)}) == 0
        assert outputs.read_text(encoding="utf-8") == "linux=[1]\nwindows=[]\n"


def test_the_deal_step_warns_when_a_legs_mutants_need_more_than_its_eight_shards_hold() -> None:
    lines = range(2, 30)
    selected = deal_selection(lines)
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        (folder / "mutants.json").write_text(json.dumps(selection_record(selected)), encoding="utf-8")
        for shard, suite in ((1, "tests/big.py"), (2, "tests/small.py")):
            reach = deal_reach(1.0, 3000.0, lines)
            run = mutation_gate.ReachRun(LINUX_LEG, shard, 2, selected.head, {suite: reach[suite]}, {}, [])
            (folder / f"reach-linux-{shard}.json").write_text(
                json.dumps(mutation_gate.reach_record(run)), encoding="utf-8"
            )
        with mock.patch("sys.stdout", io.StringIO()) as printed:
            assert mutation_gate.main(["deal", str(folder)], {}) == 0
    # 28 mutants of 3,000 seconds need 1,400 worker-minutes, and eight shards hold 1,280.
    assert printed.getvalue() == (
        "::warning title=Mutation gate too large::Too large for the Linux leg's cap: its mutants were estimated to "
        "need 1400 worker-minutes once its reach was measured, each at its first suite's unmutated time, and its cap "
        "left 1280 worker-minutes, so split the change to `tools/calc.py` (1400 worker-minutes), whose changed lines "
        "alone need more than that.\nThe Linux leg runs in 8 shards\n"
    )


class ReachStepFixtures(unittest.TestCase):
    """The reach step over a fixture repository: real worktrees, the select step's real deal, and the reach stubbed,
    since coverage.py is not a development dependency."""

    def selected(self, root: Path, folder: Path) -> Selected:
        mutation_gate.select_step(Gate(root, "main", 5, 2, GitClient(), stub_generator, refuse_reach), folder, {})
        return read_selection(folder / "mutants.json")

    def test_a_reach_shard_measures_its_suites_for_an_hour_and_hands_on_its_run_as_it_goes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository"
            FIXTURE.copy(root)
            folder = Path(temporary) / "handed on"
            with mock.patch("sys.stdout", io.StringIO()):
                selected = self.selected(root, folder)
            calc = "tests/tools/test_calc.py"
            self.assertEqual(((calc,),), selected.reach[LINUX_LEG])
            gate = Gate(root, "main", 5, 2, GitClient(), stub_generator, stub_reach, clock=lambda: 100.0)
            gate = replace(gate, measure=measured)
            written: list[Any] = []
            with (
                mock.patch.object(platform_support, "PLATFORM_NAME", LINUX_LEG),
                mock.patch.object(mutation_gate, "measure_reach", wraps=mutation_gate.measure_reach) as measuring,
                mock.patch("sys.stdout", io.StringIO()),
            ):
                run = gate.reach_step(selected, 1, written.append)
            path = folder / "reach-linux-1.json"
            path.write_text(json.dumps(mutation_gate.reach_record(run)), encoding="utf-8")
            read = mutation_gate.read_reach(path, selected, LINUX_LEG, 1)
        reached = stub_reach(root, calc, (), 0.0)
        self.assertEqual(mutation_gate.ReachRun(LINUX_LEG, 1, 1, selected.head, {calc: reached}, {}, []), run)
        self.assertEqual(run, read)
        # The reach gets the shard's whole hour from its start, not a share of a leg's cap.
        self.assertEqual(100.0 + 60 * 60, measuring.call_args.args[3])
        # A record before the first suite, once the measurement canary passes, and one after each suite, each marked
        # as stopped before the step's end.
        self.assertEqual(
            [
                mutation_gate.ReachRun(LINUX_LEG, 1, 1, selected.head, {}, {}, [], ended=False),
                mutation_gate.ReachRun(LINUX_LEG, 1, 1, selected.head, {calc: reached}, {}, [], ended=False),
            ],
            written,
        )

    def test_a_reach_shard_hands_on_each_suite_that_failed_or_its_hour_left_unmeasured(self) -> None:
        calc, failing, slow = "tests/tools/test_calc.py", "tests/tools/test_failing.py", "tests/tools/test_slow.py"

        def reach(tree: Path, suite: str, modules: object, timeout: float) -> Reach | str | ReachTimedOut:
            if suite == failing:
                return "failed unmutated with exit code 1"
            if suite == slow:
                return ReachTimedOut()
            return stub_reach(tree, suite, modules, timeout)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository"
            FIXTURE.copy(root)
            folder = Path(temporary) / "handed on"
            with mock.patch("sys.stdout", io.StringIO()):
                selected = self.selected(root, folder)
            selected = replace(selected, suites=(calc, failing, slow), reach={LINUX_LEG: ((calc, failing, slow),)})
            gate = Gate(root, "main", 5, 2, GitClient(), stub_generator, reach, measure=measured, clock=lambda: 100.0)
            written: list[Any] = []
            with (
                mock.patch.object(platform_support, "PLATFORM_NAME", LINUX_LEG),
                mock.patch("sys.stdout", io.StringIO()),
            ):
                run = gate.reach_step(selected, 1, written.append)
            path = folder / "reach-linux-1.json"
            path.write_text(json.dumps(mutation_gate.reach_record(run)), encoding="utf-8")
            read = mutation_gate.read_reach(path, selected, LINUX_LEG, 1)
        reached = stub_reach(root, calc, (), 0.0)
        failed = {failing: "failed unmutated with exit code 1"}
        self.assertEqual(mutation_gate.ReachRun(LINUX_LEG, 1, 1, selected.head, {calc: reached}, failed, [slow]), run)
        self.assertEqual(run, read)
        # The suites end on two workers in either order, so the records after the first are compared by what the last
        # one holds: every suite's outcome, the step still marked as not ended.
        self.assertEqual(4, len(written))
        self.assertEqual(mutation_gate.ReachRun(LINUX_LEG, 1, 1, selected.head, {}, {}, [], ended=False), written[0])
        self.assertEqual(replace(run, ended=False), written[-1])

    def test_a_reach_shard_the_selection_never_dealt_another_head_or_a_refused_canary_stops_the_step(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository"
            FIXTURE.copy(root)
            with mock.patch("sys.stdout", io.StringIO()):
                selected = self.selected(root, Path(temporary) / "folder")
            gate = Gate(root, "main", 5, 2, GitClient(), stub_generator, refuse_reach, measure=measured)
            written: list[Any] = []
            with mock.patch.object(platform_support, "PLATFORM_NAME", LINUX_LEG):
                with self.assertRaisesRegex(
                    RuntimeError, r"^the selection deals the Linux leg's reach into 1 shards, so it has no shard 2$"
                ):
                    gate.reach_step(selected, 2, written.append)
                with self.assertRaisesRegex(
                    RuntimeError,
                    rf"^HEAD is {selected.head}, not {'ab' * 20}, the commit the select step made the mutants at, "
                    r"so this shard's suites would measure their reach at another commit$",
                ):
                    gate.reach_step(replace(selected, head="ab" * 20), 1, written.append)
                refusing = replace(gate, measure=lambda reach: "the canary refused")
                with self.assertRaisesRegex(RuntimeError, r"^the canary refused$"):
                    refusing.reach_step(selected, 1, written.append)
        self.assertEqual([], written)

    def test_the_reach_step_writes_its_shards_record_and_names_the_shard_it_measures(self) -> None:
        run = mutation_gate.ReachRun(LINUX_LEG, 1, 1, "cd" * 20, {}, {}, ["tests/tools/test_calc.py"])
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            (folder / "mutants.json").write_text(json.dumps(selection_record(reach_selection())), encoding="utf-8")
            with (
                mock.patch.object(Gate, "reach_step", return_value=run) as step,
                mock.patch.object(platform_support, "PLATFORM_NAME", LINUX_LEG),
                mock.patch("sys.stdout", io.StringIO()),
            ):
                self.assertEqual(0, mutation_gate.main(["reach", str(folder), "--shard", "2"], {}))
            step.assert_called_once_with(reach_selection(), 2, mock.ANY)
            written = json.loads((folder / "reach-linux-2.json").read_text(encoding="utf-8"))
            self.assertEqual(mutation_gate.reach_record(run), written)
            for missing in ([], ["--shard", "0"]):
                with mock.patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
                    mutation_gate.main(["reach", str(folder), *missing], {})


class ShardStepFixtures(unittest.TestCase):
    """The leg step of one shard, with the worktrees and the leg's run replaced, so only what it is handed shows."""

    def test_a_shard_runs_only_its_share_and_a_shard_the_selection_does_not_deal_stops_it(self) -> None:
        git_client = mock.create_autospec(GitClient, instance=True)
        git_client.output.return_value = SHARDED.head + "\n"
        gate = Gate(Path(), "main", 40, 4, git_client)
        handed: list[list[SelectedModule]] = []

        def run_leg(
            name: str,
            trees: object,
            modules: list[SelectedModule],
            started: float,
            progress: object = None,
            recorded: object = None,
        ) -> LegRun:
            handed.append(modules)
            return LegRun(name, 40, 1.0, 4, {}, {}, [])

        with (
            mock.patch.object(platform_support, "PLATFORM_NAME", LINUX_LEG),
            mock.patch.object(mutation_gate, "worktrees", return_value=contextlib.nullcontext([Path()])),
            mock.patch.object(Gate, "run_leg", side_effect=run_leg),
        ):
            ran = gate.leg(SHARDED, 2)
            whole = gate.leg(SHARDED)
            with self.assertRaisesRegex(
                RuntimeError, r"^the selection deals the Linux leg into 2 shards, so it has no shard 3$"
            ):
                gate.leg(SHARDED, 3)
        self.assertEqual((2, 2), (ran.shard, ran.shards))
        self.assertEqual((0, 1), (whole.shard, whole.shards))
        self.assertEqual(
            [list(range(1, 46, 2)), list(range(1, 46))],
            [[found.line for found in modules[0].mutants] for modules in handed],
        )

    def test_the_leg_step_writes_its_shards_file_and_the_select_step_names_each_legs_shards(self) -> None:
        shard = shard_run(2, lambda found: KILLED)
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            outputs = folder / "outputs.txt"
            with (
                mock.patch.object(Gate, "selection", return_value=SHARDED),
                mock.patch("sys.stdout", io.StringIO()) as printed,
            ):
                self.assertEqual(0, mutation_gate.main(["select", str(folder)], {"GITHUB_OUTPUT": str(outputs)}))
            # The deal step, not the select step, names each leg's shards.
            self.assertEqual("linux_reach=[]\nwindows_reach=[]\n", outputs.read_text(encoding="utf-8"))
            self.assertNotIn("The Linux leg runs in", printed.getvalue())
            deal = mutation_gate.deal_record(SHARDED, SHARDED.dealt)
            (folder / "deal.json").write_text(json.dumps(deal), encoding="utf-8")
            with (
                mock.patch.object(Gate, "leg", return_value=shard) as leg,
                mock.patch.object(platform_support, "PLATFORM_NAME", LINUX_LEG),
                mock.patch("sys.stdout", io.StringIO()),
            ):
                self.assertEqual(0, mutation_gate.main(["leg", str(folder), "--shard", "2"], {}))
            leg.assert_called_once_with(SHARDED, 2, mock.ANY, mock.ANY)
            self.assertEqual(SHARDED.dealt, leg.call_args.args[0].dealt)
            with (
                mock.patch.object(Gate, "leg", return_value=shard_run(1, lambda found: KILLED)) as first,
                mock.patch.object(platform_support, "PLATFORM_NAME", LINUX_LEG),
                mock.patch("sys.stdout", io.StringIO()),
            ):
                self.assertEqual(0, mutation_gate.main(["leg", str(folder), "--shard", "1"], {}))
            first.assert_called_once_with(SHARDED, 1, mock.ANY, mock.ANY)
            self.assertEqual(shard, read_leg(folder / "outcomes-linux-2.json", SHARDED, LINUX_LEG, 2))
            self.assertFalse((folder / "outcomes-linux.json").exists())
            with mock.patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
                mutation_gate.main(["leg", str(folder), "--shard", "0"], {})


VERDICT_RUN = "https://github.example/owner/repository/actions/runs/7/attempts/1"
VERDICT_SUMMARY = "## Mutation gate\n\nthe earlier run's table\n"
HELPER = "def help():\n    return 1\n"


class CarryFixtures(unittest.TestCase):
    """A run of the fixture repository's pull request after an earlier run of it finished, which left its verdict
    for the select step to carry, with the generator stubbed and no reach measured."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "repository"
        self.folder = Path(temporary.name) / "handed on"
        FIXTURE.copy(self.root)
        self.gate = Gate(self.root, "main", 5, 2, GitClient(), stub_generator, refuse_reach)

    def commit(self, files: dict[str, str], message: str = "later") -> None:
        for name, text in files.items():
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text(text, encoding="utf-8")
        git(self.root, "add", ".")
        git(self.root, "commit", "--quiet", "-m", message)

    def judge(self) -> None:
        """Leave the verdict of a finished run at HEAD where the workflow restores it for the select step."""
        verdict = mutation_gate.Verdict(
            VERDICT_RUN, self.gate.selection(), mutation_gate.tree_files(self.root, GitClient()), VERDICT_SUMMARY
        )
        path = self.folder / "verdict" / "verdict.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(mutation_gate.verdict_record(verdict)), encoding="utf-8")

    def select(self) -> tuple[Selected, str, str]:
        """The select step's selection, its log, and its step outputs."""
        outputs = self.folder / "outputs.txt"
        outputs.unlink(missing_ok=True)
        with mock.patch("sys.stdout", io.StringIO()) as printed:
            mutation_gate.select_step(self.gate, self.folder, {"GITHUB_OUTPUT": str(outputs)})
        return read_selection(self.folder / "mutants.json"), printed.getvalue(), outputs.read_text(encoding="utf-8")

    def assert_runs(self, reason: str) -> None:
        selected, printed, outputs = self.select()
        self.assertIsNone(selected.carried)
        self.assertEqual("linux_reach=[1]\nwindows_reach=[]\n", outputs)
        self.assertIn(f"The mutants run, rather than carry {VERDICT_RUN}'s verdict, since {reason}\n", printed)

    def test_a_run_of_the_tree_the_verdict_tested_carries_it_and_the_join_names_its_run(self) -> None:
        self.judge()
        tested = git(self.root, "rev-parse", "HEAD").strip()
        selected, printed, outputs = self.select()
        result = mutation_gate.join(self.folder)
        self.assertEqual(mutation_gate.Carried(VERDICT_RUN, tested, VERDICT_SUMMARY), selected.carried)
        self.assertEqual(("tests/tools/test_calc.py",), selected.suites)
        self.assertEqual("linux_reach=[]\nwindows_reach=[]\n", outputs)
        self.assertIn(f"Carried forward the verdict of {VERDICT_RUN}, which judged these mutants\n", printed)
        self.assertTrue(result.finished)
        self.assertEqual(
            f"**Carried forward from {VERDICT_RUN}:** no mutant ran, since this run makes the same mutants of the "
            f"same module texts as that run judged at `{tested}`, and nothing changed since reaches a suite that "
            f"reaches them, or the gate. That run's summary follows.\n\n{VERDICT_SUMMARY}",
            result.text,
        )

    def test_a_change_no_suite_reaching_the_mutants_reads_carries_the_verdict(self) -> None:
        self.judge()
        # A document, and a suite that neither imports nor names the mutated module.
        self.commit({"docs.md": "changed\n", "tests/tools/test_other.py": "def test_other() -> None:\n    pass\n"})
        selected, _, _ = self.select()
        self.assertIsNotNone(selected.carried)

    def test_a_merge_of_the_base_that_reaches_no_suite_of_the_mutants_carries_the_verdict(self) -> None:
        self.judge()
        git(self.root, "switch", "--quiet", "main")
        self.commit({"README.md": "the base moved on\n"}, "base")
        git(self.root, "switch", "--quiet", "feature")
        git(self.root, "merge", "--quiet", "--no-edit", "main")
        selected, _, _ = self.select()
        self.assertIsNotNone(selected.carried)

    def test_a_merge_of_the_base_whose_resolution_changes_a_module_line_runs_the_mutants(self) -> None:
        self.judge()
        git(self.root, "switch", "--quiet", "main")
        self.commit({"tools/calc.py": "def add(a, b):\n    return b + a\n"}, "base")
        git(self.root, "switch", "--quiet", "feature")
        merged = subprocess.run(
            ["git", "-C", str(self.root), "merge", "--quiet", "--no-edit", "main"], capture_output=True, check=False
        )
        self.assertNotEqual(0, merged.returncode)
        # The resolution keeps the branch's text but changes a line the pull request changed.
        self.commit({"tools/calc.py": CALC.replace("a * 2", "a * 4")}, "resolve")
        self.assert_runs("the mutants of `tools/calc.py` are not the ones it judged")

    def test_a_change_to_a_suite_that_reaches_the_mutants_runs_them(self) -> None:
        self.judge()
        # A kill commit: a test added to the suite that reached the survivor.
        self.commit({"tests/tools/test_calc.py": SUITE + "\n    def test_double(self) -> None:\n        pass\n"})
        self.assert_runs("a change since reaches `tests/tools/test_calc.py`, which reach the mutants")

    def test_a_change_to_a_helper_a_reaching_suite_imports_runs_the_mutants(self) -> None:
        self.commit({"tests/tools/calc_helper.py": HELPER, "tests/tools/test_calc.py": "import calc_helper\n" + SUITE})
        self.judge()
        self.commit({"tests/tools/calc_helper.py": HELPER.replace("1", "2")})
        self.assert_runs("a change since reaches `tests/tools/test_calc.py`, which reach the mutants")

    def test_a_change_reaching_several_suites_of_the_mutants_names_each(self) -> None:
        self.commit({"tests/tools/test_calc_more.py": SUITE})
        self.judge()
        self.commit(
            dict.fromkeys(("tests/tools/test_calc.py", "tests/tools/test_calc_more.py"), SUITE + "\n# changed\n")
        )
        self.assert_runs(
            "a change since reaches `tests/tools/test_calc.py`, `tests/tools/test_calc_more.py`, "
            "which reach the mutants"
        )

    def test_each_line_saying_whether_the_verdict_carries_is_flushed_as_it_is_written(self) -> None:
        # The select step's own lines follow, and in CI the log interleaves them with what the step's children write.
        def flushed() -> list[str]:
            recorder = FlushRecorder()
            with mock.patch("sys.stdout", recorder):
                mutation_gate.select_step(self.gate, self.folder, {})
            return recorder.flushed

        self.judge()
        carried = f"Carried forward the verdict of {VERDICT_RUN}, which judged these mutants\n"
        self.assertTrue(any(entry.endswith(carried) for entry in flushed()))
        (self.folder / "verdict" / "verdict.json").write_text("not JSON", encoding="utf-8")
        unreadable = "The earlier verdict cannot be read, so the mutants run: verdict.json cannot be read"
        self.assertTrue(any(unreadable in entry.rsplit("\n", 2)[-2] for entry in flushed() if entry.endswith("\n")))
        self.judge()
        change_calc(self.root, CALC.replace("a * 2", "a * 4"))
        runs = "The mutants run, rather than carry"
        self.assertTrue(any(entry.rsplit("\n", 2)[-2].startswith(runs) for entry in flushed() if entry.endswith("\n")))

    def test_a_new_suite_that_reaches_the_mutated_module_runs_the_mutants(self) -> None:
        self.judge()
        self.commit({"tests/tools/test_calc_more.py": SUITE})
        self.assert_runs("the suites that reach the mutated modules are not the ones it ran")

    def test_a_change_to_the_module_runs_the_mutants(self) -> None:
        self.judge()
        change_calc(self.root, CALC.replace("a * 2", "a * 4"))
        self.assert_runs("the mutants of `tools/calc.py` are not the ones it judged")

    def test_a_change_to_the_gates_own_files_or_a_module_the_gate_imports_runs_the_mutants(self) -> None:
        for name in ("pyproject.toml", "requirements/requirements-mutation.txt", ".github/workflows/mutation.yml"):
            with self.subTest(name=name):
                self.judge()
                self.commit({name: f"changed {name}\n"})
                self.assert_runs(f"`{name}` changed, which the gate runs by")
        # A module outside the gate's own folders, which the gate imports.
        self.commit({"tools/mutation_gate.py": "import gate_helper\n", "lib/gate_helper.py": HELPER})
        self.judge()
        self.commit({"lib/gate_helper.py": HELPER.replace("1", "2")})
        self.assert_runs("`tools/mutation_gate.py` or a module it imports changed")

    def test_another_base_runs_the_mutants(self) -> None:
        self.judge()
        self.gate = Gate(self.root, "feature~1", 5, 2, GitClient(), stub_generator, refuse_reach)
        self.assert_runs("its base and mutmut release were `main` and (a test's generator)")

    def test_no_verdict_an_unreadable_one_or_one_that_carried_carries_nothing(self) -> None:
        _, printed, _ = self.select()
        self.assertIn("No earlier finished verdict of this pull request was found, so the mutants run\n", printed)
        self.judge()
        path = self.folder / "verdict" / "verdict.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        for broken in (
            {**record, "run": 1},
            {**record, "files": {"README.md": "not a hash"}},
            set_field(record, ("selection", "head"), ""),
            set_field(record, ("selection", "carried"), {"run": "r", "head": "ab" * 20, "summary": "s"}),
        ):
            path.write_text(json.dumps(broken), encoding="utf-8")
            selected, printed, _ = self.select()
            self.assertIsNone(selected.carried)
            self.assertIn("The earlier verdict cannot be read, so the mutants run: verdict.json", printed)
        path.write_text("not JSON", encoding="utf-8")
        _, printed, _ = self.select()
        self.assertIn("The earlier verdict cannot be read, so the mutants run: verdict.json cannot be read", printed)

    def test_a_verdict_recording_each_mutant_as_its_modules_whole_text_carries_nothing_and_says_why(self) -> None:
        self.judge()
        path = self.folder / "verdict" / "verdict.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        record["selection"] = as_whole_texts(record["selection"])
        path.write_text(json.dumps(record), encoding="utf-8")
        selected, printed, _ = self.select()
        self.assertIsNone(selected.carried)
        # The run that says so makes the selection this gate reads, so it names no run to start.
        self.assertIn(
            "The earlier verdict cannot be read, so the mutants run: verdict.json.selection.modules[0].mutants[0] "
            "records the mutant as its module's whole text, as an earlier release of the gate wrote it, not as its "
            "change\n",
            printed,
        )

    def test_a_verdict_written_before_the_reach_deal_carries_nothing_and_advises_no_rerun(self) -> None:
        self.judge()
        path = self.folder / "verdict" / "verdict.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        del record["selection"]["reach"]
        path.write_text(json.dumps(record), encoding="utf-8")
        selected, printed, _ = self.select()
        self.assertIsNone(selected.carried)
        self.assertIn(
            "The earlier verdict cannot be read, so the mutants run: verdict.json.selection records no deal of the "
            "suites' reach, as an earlier release of the gate wrote it\n",
            printed,
        )

    def test_a_selection_with_no_mutant_looks_for_no_verdict(self) -> None:
        git(self.root, "switch", "--quiet", "-c", "documentation", "main")
        self.commit({"docs.md": "only documentation\n"})
        selected, printed, outputs = self.select()
        self.assertEqual(("", None), (printed, selected.carried))
        self.assertEqual("linux_reach=[]\nwindows_reach=[]\n", outputs)


SAVE_ENVIRONMENT = {
    "GITHUB_SERVER_URL": "https://github.example",
    "GITHUB_REPOSITORY": "owner/repository",
    "GITHUB_RUN_ID": "7",
    "GITHUB_RUN_ATTEMPT": "1",
    "GITHUB_REF": "refs/pull/3/merge",
}


class SaveVerdictFixtures(unittest.TestCase):
    """The join of a run of the fixture repository, which leaves a finished run's verdict for the next run."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "repository"
        self.folder = Path(temporary.name) / "handed on"
        self.outputs = Path(temporary.name) / "outputs.txt"
        FIXTURE.copy(self.root)
        self.gate = Gate(self.root, "main", 5, 2, GitClient(), stub_generator, refuse_reach)
        with mock.patch("sys.stdout", io.StringIO()):
            mutation_gate.select_step(self.gate, self.folder, {})

    def leg(self, status: str) -> None:
        (chosen,) = read_selection(self.folder / "mutants.json").modules
        outcomes = {
            chosen.module: [Outcome(found, status, () if status == NOT_RUN else ("t",)) for found in chosen.mutants]
        }
        record = LegRun(LINUX_LEG, 40, 60.0, 4, outcomes, {}, [])
        (self.folder / "outcomes-linux.json").write_text(json.dumps(leg_record(record)), encoding="utf-8")

    def save(self, environment: dict[str, str] | None = None) -> Path:
        result = mutation_gate.join(self.folder)
        given = {**(SAVE_ENVIRONMENT if environment is None else environment), "GITHUB_OUTPUT": str(self.outputs)}
        mutation_gate.save_verdict(self.gate, self.folder, result, given)
        return self.folder / "verdict" / "verdict.json"

    def test_a_finished_run_leaves_its_verdict_which_the_next_run_of_the_same_tree_carries(self) -> None:
        self.leg(SURVIVED)
        path = self.save()
        verdict = mutation_gate.read_verdict(path)
        self.assertEqual("verdict=mutation-verdict-refs/pull/3/merge-7-1\n", self.outputs.read_text(encoding="utf-8"))
        self.assertEqual("https://github.example/owner/repository/actions/runs/7/attempts/1", verdict.run)
        self.assertEqual(read_selection(self.folder / "mutants.json"), verdict.selected)
        self.assertEqual(mutation_gate.tree_files(self.root, GitClient()), verdict.files)
        self.assertEqual(mutation_gate.join(self.folder).text, verdict.summary)
        self.assertIn("tools/calc.py", verdict.files)
        with mock.patch("sys.stdout", io.StringIO()):
            mutation_gate.select_step(self.gate, self.folder, {})
        tested = git(self.root, "rev-parse", "HEAD").strip()
        self.assertEqual(
            mutation_gate.Carried(verdict.run, tested, verdict.summary),
            read_selection(self.folder / "mutants.json").carried,
        )

    def test_an_unfinished_or_carried_run_one_outside_actions_or_at_another_commit_leaves_none(self) -> None:
        self.leg(NOT_RUN)
        self.assertFalse(self.save().exists())
        self.leg(KILLED)
        for name in SAVE_ENVIRONMENT:
            with self.subTest(without=name):
                self.assertFalse(
                    self.save({key: value for key, value in SAVE_ENVIRONMENT.items() if key != name}).exists()
                )
        change_calc(self.root, CALC + "\n")
        with mock.patch("sys.stdout", io.StringIO()) as printed:
            self.assertFalse(self.save().exists())
        self.assertIn("No verdict is left for the next run: HEAD is ", printed.getvalue())
        self.assertFalse(self.outputs.exists())

    def test_a_run_that_carried_a_verdict_leaves_none_of_its_own(self) -> None:
        record = json.loads((self.folder / "mutants.json").read_text(encoding="utf-8"))
        record["carried"] = {"run": "earlier", "head": "ab" * 20, "summary": "s\n"}
        (self.folder / "mutants.json").write_text(json.dumps(record), encoding="utf-8")
        self.assertFalse(self.save().exists())

    def test_the_join_step_saves_its_verdict_and_no_other_step_does(self) -> None:
        self.leg(KILLED)
        with (
            mock.patch.object(mutation_gate, "save_verdict") as save,
            mock.patch("sys.stdout", io.StringIO()),
        ):
            self.assertEqual(0, mutation_gate.main(["join", str(self.folder)], SAVE_ENVIRONMENT))
        ((gate, folder, result, environment),) = [call.args for call in save.call_args_list]
        self.assertEqual((self.folder, True, SAVE_ENVIRONMENT), (folder, result.finished, environment))
        self.assertIsInstance(gate, Gate)
        self.assertEqual(mutation_gate.REPOSITORY_ROOT, gate.root)

    def test_the_join_names_the_commit_it_tested_and_leaves_that_line_out_of_the_verdict(self) -> None:
        head = git(self.root, "rev-parse", "HEAD").strip()
        self.leg(KILLED)
        result = mutation_gate.join(self.folder)
        self.assertEqual("", read_selection(self.folder / "mutants.json").pull_head)
        self.assertEqual(f"\n**Tested:** `{head}`.\n", result.tested)
        self.assertNotIn(head, result.text)
        self.assertEqual(result.text, mutation_gate.read_verdict(self.save()).summary)

    def test_a_pull_requests_run_names_its_head_merged_into_the_base(self) -> None:
        # A pull request's run checks out the merge of its head into its base, whose second parent is that head.
        pulled = git(self.root, "rev-parse", "HEAD").strip()
        git(self.root, "switch", "--quiet", "--detach", "main")
        git(self.root, "merge", "--quiet", "--no-ff", "--no-edit", pulled)
        merged = git(self.root, "rev-parse", "HEAD").strip()
        with mock.patch("sys.stdout", io.StringIO()):
            mutation_gate.select_step(self.gate, self.folder, {})
        selected = read_selection(self.folder / "mutants.json")
        self.assertEqual((merged, pulled), (selected.head, selected.pull_head))
        self.leg(KILLED)
        tested = (
            f"\n**Tested:** the pull request's head `{pulled}`, merged into `main` as `{merged}`; a later push to "
            "the pull request is not judged here.\n"
        )
        self.assertEqual(tested, mutation_gate.join(self.folder).tested)
        summary = self.folder / "summary.md"
        environment = {**SAVE_ENVIRONMENT, "GITHUB_STEP_SUMMARY": str(summary), "GITHUB_OUTPUT": str(self.outputs)}
        with mock.patch.object(mutation_gate, "save_verdict"), mock.patch("sys.stdout", io.StringIO()) as printed:
            self.assertEqual(0, mutation_gate.main(["--base", "main", "join", str(self.folder)], environment))
        self.assertTrue(printed.getvalue().endswith(tested))
        self.assertTrue(summary.read_text(encoding="utf-8").endswith(tested))

    def test_a_finished_run_with_no_mutant_to_run_leaves_no_verdict(self) -> None:
        path = self.folder / "mutants.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        for module in record["modules"]:
            module["mutants"] = []
        path.write_text(json.dumps(record), encoding="utf-8")
        self.assertTrue(mutation_gate.join(self.folder).finished)
        self.assertFalse(self.save().exists())
        self.assertFalse(self.outputs.exists())


def test_a_sharded_legs_line_gives_its_longest_shards_minutes() -> None:
    leg = LegRun(LINUX_LEG, 40, 3000.0, 8, {}, {}, [], shards=2)
    assert (
        mutation_gate.leg_line(leg) == "Linux, 2 shards of 8 workers in all ran for at most 50 of each one's 40 minutes"
    )


# A Linux-only module and one both legs run, so the Windows leg deals only the second's mutants: 2 shards, not 3.
MIXED = Selected(
    "origin/main",
    "3.8.0",
    (many(41, "tools/a.py"), many(41, "tools/b.py", windows=True)),
    "cd" * 20,
    dealt={
        LINUX_LEG: (3, {"tools/a.py": [1, 2, 3] * 13 + [1, 2], "tools/b.py": [3, 1, 2] * 13 + [3, 1]}),
        WINDOWS_LEG: (2, {"tools/b.py": [2, 1] * 20 + [2]}),
    },
)


def mixed_shard(leg: str, shard: int) -> LegRun:
    """Shard `shard` of MIXED's leg `leg`, every mutant killed."""
    outcomes = {
        chosen.module: [Outcome(found, KILLED, ("t",)) for found in chosen.mutants]
        for chosen in mutation_gate.shard_modules(leg, MIXED, shard)
    }
    shards = mutation_gate.leg_shards(leg, MIXED)
    return LegRun(leg, 40, 1.0, 1, outcomes, {}, [], shard=shard, shards=shards)


def test_the_windows_leg_deals_and_joins_only_the_modules_it_runs() -> None:
    assert (mutation_gate.leg_shards(LINUX_LEG, MIXED), mutation_gate.leg_shards(WINDOWS_LEG, MIXED)) == (3, 2)
    assert [
        [
            (chosen.module, [found.line for found in chosen.mutants])
            for chosen in mutation_gate.shard_modules(WINDOWS_LEG, MIXED, shard)
        ]
        for shard in (1, 2)
    ] == [[("tools/b.py", list(range(2, 41, 2)))], [("tools/b.py", list(range(1, 42, 2)))]]
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        (folder / "mutants.json").write_text(json.dumps(selection_record(MIXED)), encoding="utf-8")
        (folder / "deal.json").write_text(json.dumps(mutation_gate.deal_record(MIXED, MIXED.dealt)), encoding="utf-8")
        for leg, count in ((LINUX_LEG, 3), (WINDOWS_LEG, 2)):
            for shard in range(1, count + 1):
                (folder / mutation_gate.shard_name(leg, shard)).write_text(
                    json.dumps(leg_record(mixed_shard(leg, shard))), encoding="utf-8"
                )
        _, (linux, windows) = mutation_gate.read_run(folder)
        assert mutation_gate.join(folder).finished
    assert {module: len(found) for module, found in linux.outcomes.items()} == {"tools/a.py": 41, "tools/b.py": 41}
    assert {module: len(found) for module, found in windows.outcomes.items()} == {"tools/b.py": 41}
    assert (linux.shards, windows.shards) == (3, 2)


def test_the_windows_legs_step_runs_its_own_shards_of_the_deal_and_the_select_step_names_only_its_reach() -> None:
    git_client = mock.create_autospec(GitClient, instance=True)
    git_client.output.return_value = MIXED.head + "\n"
    gate = Gate(Path(), "main", 40, 4, git_client)
    handed: list[list[SelectedModule]] = []

    def run_leg(
        name: str,
        trees: object,
        modules: list[SelectedModule],
        started: float,
        progress: object = None,
        recorded: object = None,
    ) -> LegRun:
        handed.append(modules)
        return LegRun(name, 40, 1.0, 4, {}, {}, [])

    with (
        mock.patch.object(platform_support, "PLATFORM_NAME", WINDOWS_LEG),
        mock.patch.object(mutation_gate, "worktrees", return_value=contextlib.nullcontext([Path()])),
        mock.patch.object(Gate, "run_leg", side_effect=run_leg),
    ):
        ran = gate.leg(MIXED, 2)
        with pytest.raises(RuntimeError) as refused:
            gate.leg(MIXED, 3)
    assert str(refused.value) == "the selection deals the Windows leg into 2 shards, so it has no shard 3"
    assert (ran.shard, ran.shards) == (2, 2)
    assert [(chosen.module, [found.line for found in chosen.mutants]) for chosen in handed[0]] == [
        ("tools/b.py", list(range(1, 42, 2)))
    ]
    with tempfile.TemporaryDirectory() as temporary:
        outputs = Path(temporary) / "outputs.txt"
        with mock.patch.object(Gate, "selection", return_value=MIXED), mock.patch("sys.stdout", io.StringIO()):
            mutation_gate.main(["select", str(Path(temporary) / "handed on")], {"GITHUB_OUTPUT": str(outputs)})
        assert outputs.read_text(encoding="utf-8") == "linux_reach=[]\nwindows_reach=[]\n"


def test_a_whole_legs_record_of_a_selection_dealt_into_shards_reads_as_one_shard() -> None:
    # The leg step without --shard, as a local run of the whole leg writes it.
    (chosen,) = SHARDED.modules
    whole = LegRun(
        LINUX_LEG, 40, 1.0, 4, {chosen.module: [Outcome(found, KILLED, ("t",)) for found in chosen.mutants]}, {}, []
    )
    elsewhere = replace(whole, outcomes={**whole.outcomes, "tools/other.py": []})
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "outcomes-linux.json"
        path.write_text(json.dumps(leg_record(whole)), encoding="utf-8")
        assert read_leg(path, SHARDED, LINUX_LEG) == whole
        path.write_text(json.dumps(leg_record(elsewhere)), encoding="utf-8")
        with pytest.raises(RecordError) as refused:
            read_leg(path, SHARDED, LINUX_LEG)
    assert str(refused.value) == (
        "outcomes-linux.json holds outcomes of tools/other.py, whose mutants the Linux leg does not run"
    )


def test_the_tested_trees_files_are_read_whole_when_a_path_holds_a_tab() -> None:
    git_client = mock.create_autospec(GitClient, instance=True)
    git_client.output.return_value = f"100644 blob {'ab' * 20}\tdocs/a\tb.md\x00100755 blob {'cd' * 32}\ttools/x.py\x00"
    assert mutation_gate.tree_files(Path(), git_client) == {"docs/a\tb.md": "ab" * 20, "tools/x.py": "cd" * 32}


def test_a_selection_that_adds_drops_or_changes_a_module_names_each_module_that_differs() -> None:
    one = Selected("origin/main", "3.8.0", (many(1, "tools/a.py"),), "cd" * 20)
    two = Selected("origin/main", "3.8.0", (many(1, "tools/a.py"), many(1, "tools/b.py")), "ef" * 20)
    changed = Selected("origin/main", "3.8.0", (many(2, "tools/a.py"), many(1, "tools/b.py")), "ef" * 20)
    judged = "are not the ones it judged"
    assert mutation_gate.selection_difference(one, two) == f"the mutants of `tools/b.py` {judged}"
    assert mutation_gate.selection_difference(two, one) == f"the mutants of `tools/b.py` {judged}"
    assert mutation_gate.selection_difference(one, changed) == f"the mutants of `tools/a.py`, `tools/b.py` {judged}"
    assert mutation_gate.selection_difference(one, replace(one, head="ef" * 20)) is None


def test_a_carry_names_each_gate_file_that_changed() -> None:
    selected = Selected("origin/main", "3.8.0", (many(1),), "cd" * 20)
    tested = {".github/workflows/mutation.yml": "aa" * 20, "pyproject.toml": "bb" * 20, "README.md": "cc" * 20}
    verdict = mutation_gate.Verdict(VERDICT_RUN, selected, tested, VERDICT_SUMMARY)
    now = {**tested, ".github/workflows/mutation.yml": "dd" * 20, "pyproject.toml": "ee" * 20}
    assert mutation_gate.carry_problem(verdict, selected, now, Path()) == (
        "`.github/workflows/mutation.yml`, `pyproject.toml` changed, which the gate runs by"
    )


VERDICT_RECORD = mutation_gate.verdict_record(
    mutation_gate.Verdict(VERDICT_RUN, replace(READ_SELECTED, head="cd" * 20), {"a.py": "ef" * 20}, VERDICT_SUMMARY)
)


@pytest.mark.parametrize(
    ("record", "error", "message"),
    [
        (
            {**VERDICT_RECORD, "x": 1},
            RecordFieldError,
            'verdict.json must be an object of known fields, found unknown field "x"',
        ),
        (
            set_field(json.loads(json.dumps(VERDICT_RECORD)), ("selection", "base"), 1),
            RecordFieldError,
            "verdict.json.selection.base must be a non-empty string, found integer 1",
        ),
        (
            set_field(json.loads(json.dumps(VERDICT_RECORD)), ("selection", "head"), ""),
            RecordError,
            "verdict.json.selection is not one a run tested at a recorded commit",
        ),
        (
            set_field(json.loads(json.dumps(VERDICT_RECORD)), ("selection", "carried"), CARRIED_RECORD),
            RecordError,
            "verdict.json.selection is not one a run tested at a recorded commit",
        ),
        ({**VERDICT_RECORD, "files": 1}, RecordFieldError, "verdict.json.files must be an object, found integer 1"),
        (
            {**VERDICT_RECORD, "files": {"a.py": "x"}},
            RecordFieldError,
            "verdict.json.files.a.py must be a lowercase hexadecimal digest of 40 or 64 characters, "
            "found a string of 1 character",
        ),
        (
            {**VERDICT_RECORD, "run": 1},
            RecordFieldError,
            "verdict.json.run must be a non-empty string, found integer 1",
        ),
        (
            {**VERDICT_RECORD, "summary": 1},
            RecordFieldError,
            "verdict.json.summary must be a non-empty string, found integer 1",
        ),
    ],
)
def test_a_verdict_not_as_the_join_writes_it_is_refused_by_its_path(
    record: dict[str, Any], error: type[Exception], message: str
) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "verdict.json"
        path.write_text(json.dumps(record), encoding="utf-8")
        with pytest.raises(error) as refused:
            mutation_gate.read_verdict(path)
    assert str(refused.value) == message


def test_a_verdict_and_a_carried_run_of_a_sha_256_repository_read_back() -> None:
    selected = replace(READ_SELECTED, head="cd" * 32, carried=mutation_gate.Carried("r", "ab" * 32, "s"))
    record = {**VERDICT_RECORD, "files": {"a.py": "ef" * 32}}
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "verdict.json"
        path.write_text(json.dumps(record), encoding="utf-8")
        assert mutation_gate.read_verdict(path).files == {"a.py": "ef" * 32}
        path.write_text(json.dumps(selection_record(selected)), encoding="utf-8")
        assert read_selection(path) == selected


def test_a_runs_files_are_only_the_records_its_steps_write() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        assert mutation_gate.run_files(folder / "absent") == {}
        for name in ("mutants.json", "outcomes-linux-1.json", "local-linux.json", "notes.json", "outcomes-linux.txt"):
            (folder / name).write_text("{}", encoding="utf-8")
        (folder / "verdict").mkdir()
        (folder / "verdict" / "verdict.json").write_text("{}", encoding="utf-8")
        # A folder whose name is no record's is an artifact's folder: `gh run download` names each after its artifact.
        (folder / "mutation-linux-1").mkdir()
        (folder / "mutation-linux-1" / "outcomes-linux-2.json").write_text("{}", encoding="utf-8")
        assert sorted(mutation_gate.run_files(folder)) == [
            "local-linux.json",
            "mutants.json",
            "outcomes-linux-1.json",
            "outcomes-linux-2.json",
        ]


@pytest.mark.parametrize(
    ("place", "name"),
    [
        pytest.param("", "mutants.json", id="the selection in the run folder"),
        pytest.param("mutation-windows-1", "outcomes-windows-1.json", id="a leg's outcomes in an artifact's folder"),
    ],
)
def test_a_run_file_of_another_kind_is_refused_never_read_as_one_the_job_never_wrote(place: str, name: str) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        if place:
            (folder / "mutants.json").write_text("{}", encoding="utf-8")
        (folder / place / name).mkdir(parents=True)
        with pytest.raises(RuntimeError) as raised:
            mutation_gate.run_files(folder)
    assert str(raised.value) == f"{folder / place / name} is not a file, so it is no record the run wrote"


def test_a_run_file_a_stat_cannot_examine_is_refused_naming_the_reason() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        (folder / "mutants.json").write_text("{}", encoding="utf-8")
        real = Path.stat

        def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
            if path.name == "mutants.json":
                raise PermissionError(errno.EACCES, "Permission denied", str(path))
            return real(path, follow_symlinks=follow_symlinks)

        with mock.patch.object(Path, "stat", stat), pytest.raises(RuntimeError) as raised:
            mutation_gate.run_files(folder)
    assert str(raised.value) == (
        f"{folder / 'mutants.json'} cannot be examined: Permission denied, so it is no record the run wrote"
    )


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="a symbolic link needs a privilege there, and only work on this repository runs this",
)
def test_a_run_file_that_is_a_link_to_nothing_is_one_the_job_never_wrote() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        (folder / "mutants.json").symlink_to(folder / "nowhere.json")
        assert mutation_gate.run_files(folder) == {}
        with pytest.raises(RuntimeError, match=r"the select job wrote no mutants\.json"):
            mutation_gate.read_run(folder)


def test_a_run_file_whose_name_holds_the_separator_reads_as_one_file() -> None:
    stray = "outcomes-linux-3, 4.json"
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        write_sharded(folder, shard_run(1, lambda found: KILLED), shard_run(2, lambda found: KILLED))
        (folder / stray).write_text("{}", encoding="utf-8")
        with pytest.raises(RecordError) as undealt:
            mutation_gate.join(folder)
        (folder / "outcomes-linux.json").write_text("{}", encoding="utf-8")
        with pytest.raises(RecordError) as doubled:
            mutation_gate.join(folder)
        (folder / "outcomes-linux.json").unlink()
        (folder / stray).unlink()
        for name in ("local-a, b.json", "local-mac.json"):
            (folder / name).write_text("{}", encoding="utf-8")
        with pytest.raises(RecordError) as local:
            mutation_gate.join(folder)
    assert str(undealt.value) == f'"{stray}" names a shard of the Linux leg its selection does not deal'
    assert str(doubled.value) == (
        "outcomes-linux.json holds the whole Linux leg's run beside its shards' "
        f'outcomes-linux-1.json, outcomes-linux-2.json, "{stray}"'
    )
    assert str(local.value) == (
        '"local-a, b.json", local-mac.json holds a local run of a leg that ran no mutant of this run'
    )


def test_a_module_without_outcomes_whose_path_holds_the_separator_reads_as_one_module() -> None:
    mutants = {"tools/a, b.py": [mutant(1)], "tools/calc.py": [mutant(1)]}
    with pytest.raises(RecordError) as missing:
        mutation_gate.read_outcomes(Path("outcomes-linux.json"), {}, mutants, "the Linux leg")
    assert str(missing.value) == (
        'outcomes-linux.json holds no outcomes of "tools/a, b.py", tools/calc.py, so its mutants have no verdict'
    )


def test_a_local_run_is_read_by_its_own_files_name() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        write_sharded(folder, shard_run(1, lambda found: KILLED), shard_run(2, lambda found: KILLED))
        local = {**json.loads(json.dumps(LOCAL_RECORD)), "leg": WINDOWS_LEG}
        (folder / "local-linux.json").write_text(json.dumps(local), encoding="utf-8")
        with pytest.raises(RecordError) as other_leg:
            mutation_gate.join(folder)
        (folder / "local-linux.json").unlink()
        for name in ("local-mac.json", "local-windows.json"):
            (folder / name).write_text("{}", encoding="utf-8")
        with pytest.raises(RecordError) as strays:
            mutation_gate.join(folder)
    assert str(other_leg.value) == "local-linux.json holds a local run of the Windows leg, not of the Linux leg"
    assert (
        str(strays.value)
        == "local-mac.json, local-windows.json holds a local run of a leg that ran no mutant of this run"
    )


class JudgedFolderFixtures(unittest.TestCase):
    """Each folder the gate makes lies in the temporary directory private_folder judged: the gate runs suites and
    reads their verdicts and reach from these folders, so another account that could swap one would choose a
    verdict. A TemporaryDirectory makes its folder with tempfile.mkdtemp, which records the folder a second time."""

    def finished(self) -> Any:
        """The bounded runner standing in for pytest and coverage.py, each finishing at once."""
        finished = types.SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        return mock.patch.object(mutation_gate, "run_bounded", return_value=finished)

    def test_the_measurement_canary_is_written_in_the_judged_folder(self) -> None:
        with recording_temporary_folders() as calls:
            mutation_gate.measurement_problem(lambda tree, suite, modules, timeout: "failed")
        self.assertEqual([True, True], judged_folder_calls(calls, "mutation-canary-"))

    def test_a_suites_test_list_is_written_in_the_judged_folder(self) -> None:
        with recording_temporary_folders() as calls, self.finished():
            self.assertEqual(PASSED, run_suite(Path("tree"), "tests/x.py", 42.0, ["tests/x.py::test_a"]))
        self.assertEqual([True, True], judged_folder_calls(calls, "mutation-tests-"))

    def test_a_reach_runs_coverage_from_the_judged_folder(self) -> None:
        with recording_temporary_folders() as calls, self.finished():
            mutation_gate.coverage_reach(Path("tree"), "tests/x.py", ["tools/calc.py"], 42.0)
        self.assertEqual([True, True], judged_folder_calls(calls, "mutation-reach-"))

    def test_a_whole_runs_worktrees_lie_in_the_judged_folder(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository"
            FIXTURE.copy(root)
            with recording_temporary_folders() as calls:
                Gate(root, "main", 5, 2, GitClient(), stub_generator, stub_reach, measure=measured).report()
        self.assertEqual([True, True], judged_folder_calls(calls, "mutation-gate-"))

    def test_a_legs_worktrees_lie_in_the_judged_folder(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "repository"
            FIXTURE.copy(root)
            gate = Gate(root, "main", 5, 2, GitClient(), stub_generator, stub_reach, measure=measured)
            with mock.patch.object(platform_support, "PLATFORM_NAME", LINUX_LEG):
                selected = gate.selection()
                with recording_temporary_folders() as calls:
                    gate.leg(selected)
        self.assertEqual([True, True], judged_folder_calls(calls, "mutation-gate-"))


def test_a_name_in_a_comment_after_a_lone_cr_is_not_reached() -> None:
    # Python ends a line at a lone CR, so the `f` after `#` is a comment's text, as the parser reads it.
    source = "import x\r# f\n"
    assert not mutation_gate.reached_otherwise(ast.parse(source), source, frozenset({"f"}))


def unnamed_document() -> str:
    """A document under docs/ that no regression suite names, by path or by its file name, chosen as the tests run so
    that this suite, which would otherwise name it, does not reach it."""
    suites = regression_suites(REPOSITORY)
    for document in file_presence.matching(REPOSITORY / "docs", "*.md"):
        name = document.relative_to(REPOSITORY).as_posix()
        if not suites_naming([name], suites):
            return name
    raise AssertionError("every document under docs/ is named by a suite")


@pytest.mark.parametrize(
    "mutated", ["skills/dotnet-dependencies/scripts/msbuild_reader.py", "tests/validation/upgrade_notes.py"]
)
def test_a_later_change_no_suite_of_the_mutants_reads_carries_the_verdict_in_this_repository(mutated: str) -> None:
    # The suites that read the whole tree by a walk or a glob, which CHANGE_REACHES adds for --changed whatever
    # changed, read a document as text, as this later one is, so a later change that only they read holds no verdict
    # back; a suite among them that imports or names a mutated module stays in its reach (WHOLE_TREE_SUITES).
    later = unnamed_document()
    selected = Selected(
        "origin/main",
        "3.8.0",
        (many(1, mutated),),
        "cd" * 20,
        suites=tuple(mutation_gate.reaching_suites(REPOSITORY, [mutated])),
    )
    verdict = mutation_gate.Verdict(VERDICT_RUN, selected, {later: "aa" * 20}, VERDICT_SUMMARY)
    assert mutation_gate.carry_problem(verdict, selected, {later: "bb" * 20}, REPOSITORY) is None


# The hard stop every suite's bound is clipped to, and the scratch folders a process outliving its suite writes into.
class StopFixtures(MutantTreeFixtures):
    """try_mutant against the hard stop, eight minutes past a cap of 100 seconds: 580 seconds on the test's clock."""

    LONG = "tests/long.py"

    def long_reach(self, seconds: float = 300.0) -> dict[str, Reach]:
        """The fast suite and a long one whose own bound, three times its seconds, is 900 seconds."""
        return {
            "tests/fast.py": Reach(2.0, {"tools/calc.py": frozenset({2})}),
            self.LONG: Reach(seconds, {"tools/calc.py": frozenset({2})}),
        }

    def test_the_stop_is_eight_minutes_past_the_cap(self) -> None:
        self.assertEqual(8, mutation_gate.STOP_GRACE_MINUTES)
        self.assertEqual(2880.0, mutation_gate.stop_deadline(mutation_gate.run_deadline(0.0, 40)))
        self.assertEqual(580.0, mutation_gate.stop_deadline(100.0))

    def test_a_suite_whose_bound_passes_the_stop_gets_the_room_left_and_its_cut_leaves_the_mutant_not_run(self) -> None:
        outcome = try_mutant(
            self.tree, self.mutant, self.long_reach(), 100.0, self.runner({self.LONG: TIMED_OUT}), lambda: 99.0
        )
        # The fast suite passed within its own bound; the long one was cut at the stop, which judges nothing.
        self.assertEqual(Outcome(self.mutant, NOT_RUN, ("tests/fast.py",), (0,)), outcome)
        self.assertEqual([("tests/fast.py", 60.0), (self.LONG, 481.0)], [call[:2] for call in self.calls])
        self.assertEqual(self.original, (self.tree / "tools" / "calc.py").read_bytes())

    def test_a_clipped_suite_that_ends_within_the_room_keeps_its_result(self) -> None:
        for result, expected in ((KILLED, KILLED), (PASSED, SURVIVED), (ERRORED, ERRORED)):
            with self.subTest(result=result):
                self.calls.clear()
                outcome = try_mutant(
                    self.tree, self.mutant, self.long_reach(), 100.0, self.runner({self.LONG: result}), lambda: 99.0
                )
                self.assertEqual(Outcome(self.mutant, expected, ("tests/fast.py", self.LONG), (0, 0)), outcome)
                self.assertEqual(481.0, self.calls[-1][1])

    def test_a_suite_whose_bound_ends_at_the_stop_is_not_clipped_and_its_timeout_stands(self) -> None:
        # At 580 the stop of a 1000-second cap, 1480, leaves 900 seconds, the long suite's own bound.
        outcome = try_mutant(
            self.tree, self.mutant, self.long_reach(), 1000.0, self.runner({self.LONG: TIMED_OUT}), lambda: 580.0
        )
        self.assertEqual(Outcome(self.mutant, TIMED_OUT, ("tests/fast.py", self.LONG), (0, 0)), outcome)
        self.assertEqual(900.0, self.calls[-1][1])

    def test_a_suite_due_to_start_at_the_cap_itself_does_not_start(self) -> None:
        outcome = try_mutant(self.tree, self.mutant, self.long_reach(), 100.0, self.runner({}), lambda: 100.0)
        self.assertEqual(Outcome(self.mutant, NOT_RUN), outcome)
        self.assertEqual([], self.calls)

    def test_the_clock_is_read_once_for_each_suite(self) -> None:
        times = iter([99.0, 99.5])
        outcome = try_mutant(self.tree, self.mutant, self.long_reach(), 100.0, self.runner({}), lambda: next(times))
        self.assertEqual(SURVIVED, outcome.status)
        self.assertEqual([("tests/fast.py", 60.0), (self.LONG, 480.5)], [call[:2] for call in self.calls])


class ReachCalls:
    """A bounded runner standing in for pytest and coverage.py in coverage_reach, recording each bound it is handed,
    with `late` written into the reach folder as a measured process would after `coverage combine`."""

    def __init__(
        self, late: Sequence[str] = (), failing: Mapping[str, int] | None = None, suite: tuple[int, bytes] = (0, b"")
    ) -> None:
        self.bounds: list[tuple[str, float]] = []
        self.late = late
        self.failing = failing or {}
        self.suite = suite
        self.folder: Path | None = None
        self.settings = b""
        self.limits: dict[str, object] = {}

    def __call__(self, command: Sequence[str], timeout: float, **keywords: Any) -> Finished:
        environment = keywords.get("env") or {}
        if "COVERAGE_PROCESS_START" in environment:
            self.folder = Path(environment["COVERAGE_PROCESS_START"]).parent
            self.settings = Path(environment["COVERAGE_PROCESS_START"]).read_bytes()
            self.bounds.append(("suite", timeout))
            keywords["stdout"].write(self.suite[1])
            if self.suite[0]:
                return Finished(self.suite[0], b"", b"")
        elif "--collect-only" in command:
            self.bounds.append(("collection", timeout))
            keywords["stdout"].write(b"tests/x.py::test_a\n")
            assert self.folder is not None
            for name in self.late:
                (self.folder / name).write_bytes(b"")
        else:
            step = command[command.index("coverage") + 1]
            self.bounds.append((step, timeout))
            self.limits[step] = keywords.get("output_limit")
            if step in self.failing:
                return Finished(self.failing[step], b"", b"")
            if step == "json":
                Path(command[command.index("-o") + 1]).write_text(json.dumps({"files": {}}), encoding="utf-8")
        return Finished(0, b"", b"")


def test_a_suite_the_reach_pass_starts_last_ends_every_bounded_call_before_the_stop() -> None:
    # The cap is 2400 seconds from 0, so the reach pass stops starting suites at 1200 and the stop is at 2880.
    deadline = mutation_gate.run_deadline(0.0, 40)
    started = mutation_gate.reach_deadline(0.0, deadline) - 1.0
    calls = ReachCalls()
    with mock.patch.object(mutation_gate, "run_bounded", calls), contextlib.redirect_stdout(io.StringIO()):
        found = mutation_gate.measure_reach(
            Workers([Path("tree")], lambda: started),
            ["tests/x.py"],
            ["tools/calc.py"],
            mutation_gate.reach_deadline(0.0, deadline),
            mutation_gate.coverage_reach,
        )
    assert list(found[0]) == ["tests/x.py"]
    assert [step for step, _ in calls.bounds] == ["suite", "combine", "json", "collection"]
    assert started + sum(bound for _, bound in calls.bounds) <= mutation_gate.stop_deadline(deadline)


def test_coverage_data_written_after_the_combine_marks_the_reach_late_and_none_leaves_it_whole() -> None:
    with mock.patch.object(mutation_gate, "run_bounded", ReachCalls(["data.host.4242.Xyz", "data.host.4243.Abc"])):
        late = mutation_gate.coverage_reach(Path("tree"), "tests/x.py", ["tools/calc.py"], 42.0)
    assert isinstance(late, Reach)
    assert late.late == (
        "left coverage data a process it started wrote after `coverage combine`, so its reach misses what that "
        "process ran: `data.host.4242.Xyz, data.host.4243.Abc`"
    )
    # A data file is named after its machine, so one whose name holds the separator reads as one file.
    with mock.patch.object(mutation_gate, "run_bounded", ReachCalls(["data.a, b.4242.Xyz", "data.host.4243.Abc"])):
        split = mutation_gate.coverage_reach(Path("tree"), "tests/x.py", ["tools/calc.py"], 42.0)
    assert isinstance(split, Reach)
    assert str(split.late).endswith('that process ran: `"data.a, b.4242.Xyz", data.host.4243.Abc`')
    # The combined data file, the settings, the output, the report, and the listing are the run's own.
    calls = ReachCalls()
    with mock.patch.object(mutation_gate, "run_bounded", calls):
        whole = mutation_gate.coverage_reach(Path("tree"), "tests/x.py", ["tools/calc.py"], 42.0)
    assert isinstance(whole, Reach)
    assert (whole.late, whole.collected) == ("", 1)
    # Each coverage step's output is read back no further than the limit, so a long one ends with the cut's note.
    assert calls.limits == {"combine": mutation_gate.OUTPUT_LIMIT, "json": mutation_gate.OUTPUT_LIMIT}


def test_a_coverage_step_that_fails_with_no_output_is_named_by_its_exit_alone() -> None:
    with mock.patch.object(mutation_gate, "run_bounded", ReachCalls(failing={"combine": 3})):
        result = mutation_gate.coverage_reach(Path("tree"), "tests/x.py", ["tools/calc.py"], 42.0)
    assert result == "failed in `coverage combine` with exit code 3"


def test_a_failed_reach_quotes_the_end_of_the_last_output_limit_of_what_its_suite_wrote() -> None:
    # Of output one byte past the limit, the first byte is not read back, so the reason quotes the second alone.
    written = b"YZ" + b" " * (mutation_gate.OUTPUT_LIMIT - 1)
    with mock.patch.object(mutation_gate, "run_bounded", ReachCalls(suite=(1, written))):
        result = mutation_gate.coverage_reach(Path("tree"), "tests/x.py", ["tools/calc.py"], 42.0)
    assert result == "failed unmutated with exit code 1: `Z`"


def test_the_reach_settings_are_written_in_utf_8_whatever_the_locale() -> None:
    # coverage.py reads its configuration as UTF-8, so a path outside ASCII is written so on every platform.
    calls = ReachCalls()
    with mock.patch.object(mutation_gate, "run_bounded", calls):
        mutation_gate.coverage_reach(Path("tr\u00e9e"), "tests/x.py", ["tools/calc.py"], 42.0)
    assert "tr\u00e9e" in calls.settings.decode("utf-8")


# The error a failing removal raises, whose own text the tests read back rather than the platform's wording.
INJECTED_REMOVAL = OSError(errno.ENOTEMPTY, "Directory not empty (injected)")


def failing_cleanup(prefix: str, removes: bool = True) -> Any:
    """TemporaryDirectory.cleanup failing for a folder whose name starts with `prefix`, as a process writing into it
    makes it fail, having removed the folder first when `removes`; every other folder is removed as before."""
    real = tempfile.TemporaryDirectory.cleanup
    error = INJECTED_REMOVAL

    def cleanup(self: tempfile.TemporaryDirectory[str]) -> None:
        if not Path(self.name).name.startswith(prefix):
            real(self)
            return
        if removes:
            real(self)
        raise error

    return mock.patch.object(tempfile.TemporaryDirectory, "cleanup", cleanup)


def test_a_reach_folder_that_cannot_be_removed_marks_the_reach_late_and_is_logged(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with mock.patch.object(mutation_gate, "run_bounded", ReachCalls()), failing_cleanup("mutation-reach-"):
        late = mutation_gate.coverage_reach(Path("tree"), "tests/x.py", ["tools/calc.py"], 42.0)
    assert isinstance(late, Reach)
    assert (
        late.late
        == f"left its reach folder behind, which a process it started wrote into after its run: {INJECTED_REMOVAL}"
    )
    assert re.fullmatch(
        rf"left .*mutation-reach-\w+ behind: {re.escape(str(INJECTED_REMOVAL))}; its entries cannot be listed: .*\n",
        capsys.readouterr().out,
    )


def test_a_reach_that_already_failed_keeps_its_reason_when_its_folder_cannot_be_removed() -> None:
    with (
        mock.patch.object(mutation_gate, "run_bounded", side_effect=finishing(1, b"1 failed")),
        failing_cleanup("mutation-reach-"),
        contextlib.redirect_stdout(io.StringIO()),
    ):
        result = mutation_gate.coverage_reach(Path("tree"), "tests/x.py", ["tools/calc.py"], 42.0)
    assert result == "failed unmutated with exit code 1: `1 failed`"


def test_a_late_reach_is_named_as_failed_with_its_reason() -> None:
    late = Reach(1.0, {"tools/calc.py": frozenset({6})}, late="left coverage data")
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        found = reach_ending_at(50.0, late)
    assert found == ({}, {"tests/x.py": "left coverage data"}, [])
    assert output.getvalue() == "reach tests/x.py: left coverage data\n"


def test_the_canary_is_judged_by_its_lines_alone_so_a_late_write_in_its_folder_never_stops_the_leg() -> None:
    expected = frozenset({"test_canary.py::test_canary"})
    canary = Reach(1.0, {"canary.py": frozenset({5, 9})}, {"canary.py": {5: expected, 9: expected}}, late="late")
    assert mutation_gate.measurement_problem(lambda tree, suite, modules, timeout: canary) is None
    missing = Reach(1.0, {"canary.py": frozenset({5})}, {"canary.py": {5: expected}}, late="late")
    assert mutation_gate.measurement_problem(lambda tree, suite, modules, timeout: missing) == (
        "the reach run no longer names the line a process its test started ran with the canary suite's test"
    )


def test_a_scratch_folder_that_cannot_be_removed_is_logged_with_its_entries_and_the_run_goes_on() -> None:
    output = FlushRecorder()
    with (
        contextlib.redirect_stdout(output),
        failing_cleanup("mutation-scratch-", removes=False),
        mutation_gate.scratch_folder("mutation-scratch-") as folder,
    ):
        for name, seconds in (("data.host.7.Abc", 1_000_000_000), ("suite-output", 1_700_000_000)):
            (folder / name).write_bytes(b"")
            os.utime(folder / name, (seconds, seconds))
    try:
        expected = (
            f"left {folder} behind: {INJECTED_REMOVAL}; its entries: data.host.7.Abc (modified 2001-09-09T01:46:40Z), "
            "suite-output (modified 2023-11-14T22:13:20Z)\n"
        )
        assert output.getvalue() == expected
        # The line reaches the live log as it is printed, not when the run ends.
        assert output.flushed == [expected]
    finally:
        shutil.rmtree(folder)


def test_a_scratch_folder_is_removed_without_a_line(capsys: pytest.CaptureFixture[str]) -> None:
    with mutation_gate.scratch_folder("mutation-scratch-") as folder:
        (folder / "file").write_bytes(b"")
    assert not folder.exists()
    assert capsys.readouterr().out == ""


def test_a_suites_outcome_stands_when_its_test_list_folder_cannot_be_removed(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with (
        mock.patch.object(mutation_gate, "run_bounded", side_effect=finishing(1, b"1 failed")),
        failing_cleanup("mutation-tests-"),
    ):
        assert run_suite(Path("tree"), "tests/x.py", 42.0, ["tests/x.py::test_a"]) == KILLED
    assert re.fullmatch(r"left .*mutation-tests-\w+ behind: .*\n", capsys.readouterr().out)


def test_the_canary_folder_that_cannot_be_removed_leaves_the_canary_judged(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with failing_cleanup("mutation-canary-"):
        problem = mutation_gate.measurement_problem(lambda tree, suite, modules, timeout: "failed")
    assert problem == "the reach run's canary suite failed, so no suite's reach can be measured"
    assert re.fullmatch(r"left .*mutation-canary-\w+ behind: .*\n", capsys.readouterr().out)


def test_a_leg_whose_worktree_folder_cannot_be_removed_still_returns_its_run() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary) / "repository"
        FIXTURE.copy(root)
        gate = Gate(root, "main", 5, 2, GitClient(), stub_generator, stub_reach, measure=measured)
        output = io.StringIO()
        with mock.patch.object(platform_support, "PLATFORM_NAME", LINUX_LEG):
            selected = gate.selection()
            with failing_cleanup("mutation-gate-"), contextlib.redirect_stdout(output):
                ran = gate.leg(selected)
    assert ran.outcomes
    assert re.search(r"^left .*mutation-gate-\w+ behind: ", output.getvalue(), re.MULTILINE)


def test_each_legs_run_step_ends_after_the_gates_stop_and_before_its_job_so_the_outcomes_are_uploaded() -> None:
    workflow = read_workflow((REPOSITORY / ".github" / "workflows" / "mutation.yml").read_text(encoding="utf-8"))
    assert isinstance(workflow, dict)
    jobs = workflow["jobs"]
    assert isinstance(jobs, dict)
    # The stop is 48 minutes, the cap's 40 and its 8 of grace, past the leg step's start.
    assert mutation_gate.DEFAULT_MINUTES + mutation_gate.STOP_GRACE_MINUTES == 48
    assert mutation_gate.stop_deadline(mutation_gate.run_deadline(0.0, mutation_gate.DEFAULT_MINUTES)) == 2880.0
    for leg in ("linux", "windows"):
        job = jobs[leg]
        assert isinstance(job, dict)
        steps = job["steps"]
        assert isinstance(steps, list)
        run = next(step for step in steps if isinstance(step, dict) and step.get("name") == "Run the mutants")
        upload = next(step for step in steps if isinstance(step, dict) and step.get("name") == "Upload the outcomes")
        assert (run.get("timeout-minutes"), job["timeout-minutes"], upload.get("if")) == ("52", "60", "always()")
        stop = mutation_gate.DEFAULT_MINUTES + mutation_gate.STOP_GRACE_MINUTES
        assert stop < int(str(run["timeout-minutes"])) < int(str(job["timeout-minutes"]))


def test_each_reach_step_ends_after_its_hour_and_before_its_job_so_the_reach_is_uploaded() -> None:
    workflow = read_workflow((REPOSITORY / ".github" / "workflows" / "mutation.yml").read_text(encoding="utf-8"))
    assert isinstance(workflow, dict)
    jobs = workflow["jobs"]
    assert isinstance(jobs, dict)
    # A reach shard measures its suites for at most an hour, each suite bounded by what is left of it.
    assert mutation_gate.REACH_MINUTES == 60
    for leg in ("linux", "windows"):
        job = jobs[f"reach-{leg}"]
        assert isinstance(job, dict)
        steps = job["steps"]
        assert isinstance(steps, list)
        run = next(step for step in steps if isinstance(step, dict) and step.get("name") == "Measure the reach")
        upload = next(step for step in steps if isinstance(step, dict) and step.get("name") == "Upload the reach")
        assert (run.get("timeout-minutes"), job["timeout-minutes"], upload.get("if")) == ("68", "80", "always()")
        assert mutation_gate.REACH_MINUTES < int(str(run["timeout-minutes"])) < int(str(job["timeout-minutes"]))


def test_a_reach_folder_that_cannot_be_listed_cannot_rule_out_late_data() -> None:
    error = PermissionError(errno.EACCES, "Permission denied (injected)")
    with tempfile.TemporaryDirectory() as temporary, mock.patch.object(Path, "iterdir", side_effect=error):
        reason = mutation_gate.late_data(Path(temporary))
    assert reason == (
        "left its reach folder unlisted, so coverage data written after `coverage combine` cannot be ruled out: "
        f"{error}"
    )


def test_a_left_entry_whose_name_holds_the_separator_reads_as_one_entry() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        for name in ("a, b", "c"):
            (Path(temporary) / name).write_bytes(b"")
            os.utime(Path(temporary) / name, (1_000_000_000, 1_000_000_000))
        listed = mutation_gate.left_entries(Path(temporary))
    shown = "(modified 2001-09-09T01:46:40Z)"
    assert listed == f'its entries: "a, b" {shown}, c {shown}'


def test_a_scratch_folder_left_behind_names_its_first_ten_entries_in_order_and_counts_the_rest() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        # Written in reverse, so the listing's own order is what puts them in name order.
        for index in reversed(range(12)):
            (folder / f"e{index:02d}").write_bytes(b"")
            os.utime(folder / f"e{index:02d}", (1_000_000_000, 1_000_000_000))
        listed = mutation_gate.left_entries(folder)
    shown = ", ".join(f"e{index:02d} (modified 2001-09-09T01:46:40Z)" for index in range(10))
    assert listed == f"its entries: {shown}, and 2 more"


def train_event(temporary: Path, branch: object, head_repository: object = "example/project") -> dict[str, str]:
    """The step's environment on GitHub: its outputs file, and an event payload whose pull request's head branch is
    `branch` in `head_repository`, None for a fork GitHub no longer has, and whose base is example/project; the
    payload holds no head when `branch` is None."""
    pull_request: dict[str, object] = {"number": 7, "base": {"repo": {"full_name": "example/project"}}}
    if branch is not None:
        repository = None if head_repository is None else {"full_name": head_repository}
        pull_request["head"] = {"ref": branch, "repo": repository}
    event = temporary / "event.json"
    event.write_text(json.dumps({"action": "ready_for_review", "pull_request": pull_request}), encoding="utf-8")
    return {"GITHUB_OUTPUT": str(temporary / "outputs.txt"), "GITHUB_EVENT_PATH": str(event)}


def test_a_merge_train_selects_nothing_and_names_itself_in_the_step_outputs() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        environment = train_event(Path(temporary), "chore/merge-train-12")
        folder = Path(temporary) / "handed on"
        with (
            mock.patch.object(Gate, "selection", side_effect=AssertionError("a train makes no mutants")),
            mock.patch.object(Gate, "version", return_value="9.9.9"),
            mock.patch("sys.stdout", io.StringIO()) as log,
        ):
            assert mutation_gate.main(["select", str(folder)], environment) == 0
        outputs = Path(environment["GITHUB_OUTPUT"]).read_text(encoding="utf-8")
        selected = read_selection(folder / "mutants.json")
    assert outputs == "linux_reach=[]\nwindows_reach=[]\nmerge_train=true\n"
    assert selected == Selected("origin/main", "9.9.9", ())
    assert log.getvalue() == (
        "chore/merge-train-12 is a merge train, whose members each had their own gate and which adds no lines of its "
        "own, so it makes no mutants\n"
    )


@pytest.mark.parametrize(
    "branch",
    [
        pytest.param("fix/merge-train-guard", id="a branch that names a train only after its kind"),
        pytest.param("chore/merge-trains", id="a branch that starts like a train's prefix"),
        pytest.param("Chore/Merge-Train-3", id="a train's prefix in another case"),
    ],
)
def test_a_pull_request_that_is_no_merge_train_is_selected_as_before(branch: object) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        environment = train_event(Path(temporary), branch)
        with (
            mock.patch.object(Gate, "selection", return_value=deal_selection([1])),
            mock.patch("sys.stdout", io.StringIO()),
        ):
            assert mutation_gate.main(["select", str(Path(temporary) / "handed on")], environment) == 0
        outputs = Path(environment["GITHUB_OUTPUT"]).read_text(encoding="utf-8")
    assert outputs == "linux_reach=[1, 2]\nwindows_reach=[]\n"


@pytest.mark.parametrize(
    "head_repository",
    [
        pytest.param("someone/project", id="a fork"),
        pytest.param("example/project-fork", id="a fork whose name starts like the base's"),
        pytest.param("Example/Project", id="the base's name in another case"),
        pytest.param(None, id="a fork GitHub no longer has"),
    ],
)
def test_a_branch_named_like_a_train_outside_this_repository_is_selected_as_before(head_repository: object) -> None:
    # Anyone can name a fork's branch like a train, and only a branch of the base repository is one.
    with tempfile.TemporaryDirectory() as temporary:
        environment = train_event(Path(temporary), "chore/merge-train-12", head_repository)
        with (
            mock.patch.object(Gate, "selection", return_value=deal_selection([1])),
            mock.patch("sys.stdout", io.StringIO()),
        ):
            assert mutation_gate.main(["select", str(Path(temporary) / "handed on")], environment) == 0
        outputs = Path(environment["GITHUB_OUTPUT"]).read_text(encoding="utf-8")
    assert outputs == "linux_reach=[1, 2]\nwindows_reach=[]\n"


@pytest.mark.parametrize(
    ("payload", "refusal"),
    [
        pytest.param(None, "event.json cannot be read", id="no payload"),
        pytest.param(b"{", "event.json cannot be read", id="a payload that is no JSON"),
        pytest.param(b"[]", "event.json", id="a payload that is no object"),
        pytest.param(b'{"pull_request": {"number": 7}}', "event.json.pull_request.head", id="no head branch"),
        pytest.param(
            b'{"pull_request": {"head": {"ref": ["chore/merge-train-3"]}}}',
            "event.json.pull_request.head.ref",
            id="a head branch that is no text",
        ),
        pytest.param(
            b'{"pull_request": {"head": {"ref": "chore/merge-train-3"}, "base": {"repo": {"full_name": "a/b"}}}}',
            "event.json.pull_request.head.repo",
            id="no head repository",
        ),
        pytest.param(
            b'{"pull_request": {"head": {"ref": "chore/merge-train-3", "repo": {"full_name": 3}},'
            b' "base": {"repo": {"full_name": "a/b"}}}}',
            "event.json.pull_request.head.repo.full_name",
            id="a head repository whose name is no text",
        ),
        pytest.param(
            b'{"pull_request": {"head": {"ref": "fix/x", "repo": {"full_name": "a/b"}}}}',
            "event.json.pull_request.base",
            id="no base",
        ),
        pytest.param(
            b'{"pull_request": {"head": {"ref": "fix/x", "repo": {"full_name": "a/b"}}, "base": {"repo": null}}}',
            "event.json.pull_request.base.repo",
            id="a base with no repository",
        ),
    ],
)
def test_an_event_payload_the_select_step_cannot_read_stops_it_naming_the_payload(
    payload: bytes | None, refusal: str
) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        event = Path(temporary) / "event.json"
        if payload is not None:
            event.write_bytes(payload)
        with (
            mock.patch.object(Gate, "selection", side_effect=AssertionError("a refused payload makes no mutants")),
            pytest.raises(mutation_gate.RecordError, match=re.escape(refusal)),
        ):
            mutation_gate.main(["select", str(Path(temporary) / "handed on")], {"GITHUB_EVENT_PATH": str(event)})
