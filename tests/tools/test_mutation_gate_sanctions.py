"""The mutation gate's hold on this repository's sanction tables: every module-level `*_ALLOWED` table of a module the
gate mutates under deployer/, tools/, skills/, or .claude/skills/ is one a validation policy reads.

It reads every such module of the tree by a walk, so job_selection's CHANGE_REACHES adds it for a change to one; it
sits apart from tests/tools/test_mutation_gate.py so that reach adds this walk alone, not the gate's whole suite.
"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests" / "validation"))

import file_presence

from tools.mutation_gate import is_gate_module, policy_tables, sanction_table

REPOSITORY = Path(__file__).resolve().parents[2]


class SanctionTableFixtures(unittest.TestCase):
    def test_every_sanction_table_of_a_module_the_gate_mutates_has_a_policy_that_reads_it(self) -> None:
        policies = policy_tables(REPOSITORY)
        unread = []
        for folder in ("deployer", "tools", "skills", ".claude/skills"):
            for path in sorted(file_presence.matching(REPOSITORY / folder, "**/*.py")):
                module = path.relative_to(REPOSITORY).as_posix()
                if not is_gate_module(module):
                    continue
                for statement in ast.parse(path.read_bytes().decode("utf-8")).body:
                    name = sanction_table(statement)
                    if name and name not in policies:
                        unread.append(f"{module}: {name}")
        self.assertEqual([], unread)
