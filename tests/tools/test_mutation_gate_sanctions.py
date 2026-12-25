"""The mutation gate's hold on this repository's sanction tables: every module-level `*_ALLOWED` table of a module the
gate mutates, under deployer/ or tools/, in a skill's or a repository skill's scripts/, or a validation program or
policy directly under tests/ or tests/validation/, is one a validation policy reads.

It reads every such module of the tree by a walk, so job_selection's CHANGE_REACHES adds it for a change to one; it
sits apart from tests/tools/test_mutation_gate.py so that reach adds this walk alone, not the gate's whole suite.
"""

from __future__ import annotations

import ast
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests" / "validation"))

import file_presence

from tools.mutation_gate import is_gate_module, policy_tables, sanction_table

REPOSITORY = Path(__file__).resolve().parents[2]

# The folders whose modules is_gate_module can accept, which the walk reads and is_gate_module narrows: under tests/,
# to the validation programs and policies directly under tests/ and tests/validation/.
GATE_FOLDERS = ("deployer", "tools", "skills", ".claude/skills", "tests")

# A module of each kind is_gate_module accepts, which the walk of this repository must meet, so a walk that reads
# none of a kind fails rather than passing on what it never read.
WALKED_MODULES = (
    "deployer/fsops.py",
    "tools/mutation_gate.py",
    "skills/ejryan89-skill-core/scripts/console.py",
    ".claude/skills/implement-change/scripts/local_checks.py",
    "tests/run_validation.py",
    "tests/validation/job_selection.py",
)


def walk_sanction_tables(root: Path) -> tuple[list[str], list[str]]:
    """The modules under root the gate mutates, and each sanction table of theirs no policy under root reads, as
    `<module>: <table>`."""
    policies = policy_tables(root)
    walked: list[str] = []
    unread: list[str] = []
    for folder in GATE_FOLDERS:
        for path in sorted(file_presence.matching(root / folder, "**/*.py")):
            module = path.relative_to(root).as_posix()
            if not is_gate_module(module):
                continue
            walked.append(module)
            for statement in ast.parse(path.read_bytes().decode("utf-8")).body:
                name = sanction_table(statement)
                if name and name not in policies:
                    unread.append(f"{module}: {name}")
    return walked, unread


def write(root: Path, module: str, text: str) -> None:
    path = root / module
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


class SanctionTableFixtures(unittest.TestCase):
    def test_every_sanction_table_of_a_module_the_gate_mutates_has_a_policy_that_reads_it(self) -> None:
        walked, unread = walk_sanction_tables(REPOSITORY)
        self.assertEqual([], [module for module in WALKED_MODULES if module not in walked])
        self.assertEqual([], unread)

    def test_a_table_no_policy_reads_is_named_in_every_folder_the_gate_mutates(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            write(root, "tests/validation/reader.py", 'READ_ALLOWANCE = "READ_ALLOWED"\n')
            write(root, "deployer/held.py", "READ_ALLOWED = {}\n")
            unheld = {
                "deployer/plan.py": "PLAN_ALLOWED",
                "tools/report.py": "REPORT_ALLOWED",
                "skills/some-skill/scripts/step.py": "STEP_ALLOWED",
                ".claude/skills/some-skill/scripts/step.py": "REPOSITORY_ALLOWED",
                "tests/run_checks.py": "PROGRAM_ALLOWED",
                "tests/validation/job_selection.py": "EXAMPLE_ALLOWED",
            }
            for module, table in unheld.items():
                write(root, module, f"{table} = {{}}\n")
            # Modules the gate does not mutate: a suite, a conftest.py, and a suite's own fixture under tests/.
            write(root, "tests/validation/test_reader.py", "SUITE_ALLOWED = {}\n")
            write(root, "tests/conftest.py", "CONFTEST_ALLOWED = {}\n")
            write(root, "tests/fixtures/sample/module.py", "FIXTURE_ALLOWED = {}\n")

            walked, unread = walk_sanction_tables(root)

        self.assertEqual(sorted(f"{module}: {table}" for module, table in unheld.items()), sorted(unread))
        self.assertEqual(sorted([*unheld, "deployer/held.py", "tests/validation/reader.py"]), sorted(walked))
