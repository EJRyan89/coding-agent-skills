"""Fixture tests for tests/validation/duplication.py.

Each policy fails on a violating input and passes on a conforming one.
"""

from __future__ import annotations

import ast
import sys
import tempfile
import unittest
from collections import Counter
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, ClassVar
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import duplication
from duplication import (
    containment_problems,
    duplicated_definition_problems,
    shared_fact_owner_problems,
    skill_core_copy_problems,
    skill_core_import_problems,
    skill_script_import_problems,
)
from validation_support import CallableResolver, UnreadablePython, parse_python, parse_source, write_fixture_tree

# What a sanction no copy needs is reported as.
STALE = "which no other file defines identically or restates as a shared fact"


class DuplicatedDefinitionPolicy(unittest.TestCase):
    SHARED = "def shared(value):\n    total = value + 1\n    total *= 2\n    return total\n"

    DOCUMENTED = SHARED.replace(":\n", ':\n    """The same body, documented."""\n', 1)

    FIX = "; import one copy, or sanction it in each copy's module with DUPLICATION_ALLOWED"

    def problems(self, files: Mapping[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as temporary:
            write_fixture_tree(Path(temporary), files)
            return duplicated_definition_problems(Path(temporary))

    def test_a_definition_copied_into_another_file_fails_and_names_both(self) -> None:
        self.assertEqual(
            [f"shared is defined identically in deployer/one.py:1 and tools/two.py:3{self.FIX}"],
            self.problems({"deployer/one.py": self.SHARED, "tools/two.py": '"""Module."""\n\n' + self.DOCUMENTED}),
        )

    def test_two_scripts_of_one_skill_count_because_one_can_import_the_other(self) -> None:
        self.assertEqual(
            [f"shared is defined identically in skills/s/scripts/a.py:1 and skills/s/scripts/b.py:1{self.FIX}"],
            self.problems({"skills/s/scripts/a.py": self.SHARED, "skills/s/scripts/b.py": self.SHARED}),
        )

    def test_a_copy_sanctioned_in_every_module_passes(self) -> None:
        def allowed(other: str) -> str:
            return (
                f'DUPLICATION_ALLOWED = {{"shared": "{other} holds a copy; a skill cannot import the deployer"}}\n\n\n'
            )

        self.assertEqual(
            [],
            self.problems(
                {
                    "deployer/one.py": allowed("skills/s/scripts/two.py") + self.SHARED,
                    "skills/s/scripts/two.py": allowed("deployer/one.py's") + self.SHARED,
                }
            ),
        )

    def test_a_sanction_whose_reason_does_not_name_every_other_copy_fails(self) -> None:
        def allowed(reason: str) -> str:
            return f'DUPLICATION_ALLOWED = {{"shared": "{reason}"}}\n\n\n'

        self.assertEqual(
            [
                "deployer/one.py: DUPLICATION_ALLOWED gives a reason for shared that does not name every other copy: "
                "tools/three.py",
                "skills/s/scripts/two.py: DUPLICATION_ALLOWED gives a reason for shared that does not name every other "
                "copy: deployer/one.py and tools/three.py",
            ],
            self.problems(
                {
                    "deployer/one.py": allowed("skills/s/scripts/two.py cannot import the deployer") + self.SHARED,
                    "skills/s/scripts/two.py": allowed("a deployed skill cannot import the deployer") + self.SHARED,
                    "tools/three.py": allowed("deployer/one.py and skills/s/scripts/two.py hold copies") + self.SHARED,
                }
            ),
        )

    def test_no_allowance_sanctions_a_whole_module(self) -> None:
        # A module shared whole lives in ejryan89-skill-core and is imported from there, so "*" is a name nothing
        # defines.
        everything = 'DUPLICATION_ALLOWED = {"*": "the whole module is a sanctioned copy"}\n\n\n'
        self.assertEqual(
            [
                f"whole is defined identically in deployer/whole.py:4 and skills/s/scripts/whole.py:4{self.FIX}",
                f"deployer/whole.py: DUPLICATION_ALLOWED allows *, {STALE}",
                f"skills/s/scripts/whole.py: DUPLICATION_ALLOWED allows *, {STALE}",
            ],
            self.problems(
                {
                    "deployer/whole.py": everything + self.SHARED.replace("shared", "whole"),
                    "skills/s/scripts/whole.py": everything + self.SHARED.replace("shared", "whole"),
                }
            ),
        )

    def test_a_copy_sanctioned_in_only_some_modules_fails_and_names_every_copy(self) -> None:
        allowed = 'DUPLICATION_ALLOWED = {"shared": "a deployed skill cannot import the deployer"}\n'
        self.assertEqual(
            [
                "shared is defined identically in deployer/one.py:2, skills/s/scripts/two.py:2, and tools/three.py:1"
                + self.FIX
            ],
            self.problems(
                {
                    "deployer/one.py": allowed + self.SHARED,
                    "skills/s/scripts/two.py": allowed + self.SHARED,
                    "tools/three.py": self.SHARED,
                }
            ),
        )

    def test_a_sanction_whose_other_copy_is_in_an_unread_file_is_not_reported_as_stale(self) -> None:
        allowed = 'DUPLICATION_ALLOWED = {"shared": "a deployed skill, tools/two.py, holds a copy"}\n'
        problems = self.problems(
            {"deployer/one.py": allowed + self.SHARED, "tools/two.py": f"{self.SHARED}def broken(:\n"}
        )
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("tools/two.py does not parse: "), problems)

    def test_a_stale_or_unexplained_sanction_fails(self) -> None:
        self.assertEqual(
            [
                f"deployer/one.py: DUPLICATION_ALLOWED allows shared, {STALE}",
                f"deployer/whole.py: DUPLICATION_ALLOWED allows *, {STALE}",
                "tools/vague.py: DUPLICATION_ALLOWED must map each name to the reason it is allowed",
            ],
            self.problems(
                {
                    "deployer/one.py": 'DUPLICATION_ALLOWED = {"shared": "copied into tools/two.py"}\n' + self.SHARED,
                    "tools/two.py": self.SHARED.replace("+ 1", "+ 2"),
                    "deployer/whole.py": 'DUPLICATION_ALLOWED = {"*": "no longer copied"}\n'
                    + self.SHARED.replace("shared", "whole"),
                    "tools/vague.py": 'DUPLICATION_ALLOWED = {"shared": ""}\n',
                }
            ),
        )

    def test_a_definition_in_a_module_level_if_try_or_with_block_is_a_copy(self) -> None:
        nested = "".join(f"    {line}" for line in self.SHARED.splitlines(keepends=True))
        self.assertEqual(
            [
                "shared is defined identically in deployer/branch.py:4, deployer/guarded.py:4, deployer/one.py:1, and "
                f"tools/managed.py:2{self.FIX}"
            ],
            self.problems(
                {
                    "deployer/one.py": self.SHARED,
                    "deployer/branch.py": "if FLAG:\n    pass\nelse:\n" + nested,
                    "deployer/guarded.py": "try:\n    import json\nexcept ImportError:\n" + nested,
                    "tools/managed.py": "with OPENED:\n" + nested,
                }
            ),
        )

    def test_a_copy_in_a_repository_skill_or_a_policy_module_fails(self) -> None:
        self.assertEqual(
            [
                "shared is defined identically in .claude/skills/r/scripts/a.py:1 and tests/validation/policy.py:1"
                f"{self.FIX}"
            ],
            self.problems(
                {
                    ".claude/skills/r/scripts/a.py": self.SHARED,
                    "tests/validation/policy.py": self.SHARED,
                    # A policy's fixture suite is a suite, not one of the policies.
                    "tests/validation/test_policy.py": self.SHARED,
                }
            ),
        )

    def test_short_nested_test_and_other_root_definitions_and_repeats_in_one_file_are_not_copies(self) -> None:
        short = "def short(value):\n    total = value + 1\n    return total\n"
        nested = "".join(f"    {line}" for line in self.SHARED.splitlines(keepends=True))
        self.assertEqual(
            [],
            self.problems(
                {
                    "deployer/one.py": self.SHARED + "\n\n" + short + "\n\n" + self.SHARED,
                    "deployer/nested.py": "def outer():\n" + nested + "    return shared\n",
                    "deployer/test_one.py": self.SHARED,
                    "skills/s/scripts/test_two.py": self.SHARED,
                    "tests/three.py": self.SHARED,
                    "tests/deployer/four.py": self.SHARED,
                    "tools/short.py": short,
                }
            ),
        )

    def test_a_module_level_name_bound_twice_in_one_file_fails(self) -> None:
        again = "again at module level after line {first}, which replaces the first value for every caller; "
        again += "keep one binding"
        self.assertEqual(
            [
                # A binding in a module-level if or try block binds the module's name.
                f"deployer/branch.py:4 binds MODE {again.format(first=2)}",
                # A try's else runs after its body, and its finally after every branch, so neither is an alternative.
                f"deployer/sequence.py:6 binds VALUE {again.format(first=2)}",
                f"deployer/sequence.py:8 binds VALUE {again.format(first=2)}",
                # Two top-level patterns under one name, as audit-skill's inventory once held SENTENCE_END.
                f"skills/s/scripts/inventory.py:2 binds SENTENCE_END {again.format(first=1)}",
                f"tests/validation/caught.py:5 binds FALLBACK {again.format(first=1)}",
                # An annotated binding, and a name unpacked from a tuple, are bindings too.
                f"tools/annotated.py:2 binds LIMIT {again.format(first=1)}",
                f"tools/annotated.py:3 binds OTHER {again.format(first=2)}",
                # Two separate ifs may both run, so their branches are no alternatives to each other.
                f"tools/separate.py:4 binds FLAG {again.format(first=2)}",
                # A with block runs as the module does, so it holds no branch.
                f"tools/within.py:3 binds HELD {again.format(first=1)}",
            ],
            self.problems(
                {
                    "skills/s/scripts/inventory.py": 'SENTENCE_END = r"[.!?]"\nSENTENCE_END = r"[.;!?]"\n',
                    "tools/annotated.py": "LIMIT: int = 1\nLIMIT, OTHER = 2, 3\nOTHER = 4\n",
                    "tools/separate.py": "if first:\n    FLAG = 1\nif second:\n    FLAG = 2\n",
                    "tools/within.py": "HELD = 1\nwith context:\n    HELD = 2\n",
                    "deployer/branch.py": 'import sys\nMODE = "one"\nif sys.platform == "win32":\n    MODE = "two"\n',
                    "deployer/sequence.py": (
                        "try:\n    VALUE = 1\nexcept OSError:\n    VALUE = 2\nelse:\n    VALUE = 3\n"
                        "finally:\n    VALUE = 4\n"
                    ),
                    "tests/validation/caught.py": (
                        'FALLBACK = "a"\ntry:\n    import tomllib\nexcept ImportError:\n    FALLBACK = "b"\n'
                    ),
                }
            ),
        )

    def test_a_type_statement_binds_its_name_again_and_a_type_parameter_binds_no_module_name(self) -> None:
        again = "again at module level after line {first}, which replaces the first value for every caller; "
        again += "keep one binding"
        self.assertEqual(
            [
                f"tools/after.py:2 binds LIMIT {again.format(first=1)}",
                f"tools/before.py:2 binds Alias {again.format(first=1)}",
                f"tools/twice.py:2 binds Alias {again.format(first=1)}",
            ],
            self.problems(
                {
                    "tools/after.py": "LIMIT = 1\ntype LIMIT = int\n",
                    "tools/before.py": "type Alias = int\nAlias = 2\n",
                    "tools/twice.py": "type Alias = int\ntype Alias = str\n",
                    # A type parameter binds in its own annotation scope, never the module's name.
                    "tools/parameters.py": (
                        "T = 1\nP = 2\nTs = 3\n\n\ndef read[T, **P, *Ts](): pass\n\n\nclass Holder[T]: pass\n\n\n"
                        "type Pair[T] = tuple[T, T]\n"
                    ),
                }
            ),
        )

    def test_a_type_statement_copied_into_another_file_fails_like_a_definition(self) -> None:
        alias = "type Shared[T] = (\n    dict[str, T]\n    | list[T]\n)\n"
        self.assertEqual(
            [f"Shared is defined identically in deployer/one.py:1 and tools/two.py:3{self.FIX}"],
            self.problems({"deployer/one.py": alias, "tools/two.py": '"""Module."""\n\n' + alias}),
        )
        # A short alias is held to the same length as a definition, and one of another name is no copy.
        short = "type Shared = dict[str, int]\n"
        renamed = alias.replace("Shared", "Other")
        self.assertEqual([], self.problems({"deployer/one.py": short, "tools/two.py": short}))
        self.assertEqual([], self.problems({"deployer/one.py": alias, "tools/two.py": renamed}))

    def test_a_name_bound_once_at_module_level_passes_whatever_else_shares_it(self) -> None:
        self.assertEqual(
            [],
            self.problems(
                {
                    # An annotation alone binds nothing, a function's own name is its scope's, an augmented
                    # assignment updates rather than repeats a binding, and a test suite is not read.
                    # Bindings in different branches of one if, or in a try's body and its except handlers, are
                    # alternatives one run picks between.
                    "tools/branches.py": (
                        "import sys\n"
                        "if sys.platform == 'win32':\n    MODE = 'a'\nelif sys.platform == 'darwin':\n    MODE = 'b'\n"
                        "else:\n    MODE = 'c'\n"
                        "try:\n    import tomllib\n    READER = tomllib\nexcept ImportError:\n    READER = None\n"
                        "except OSError:\n    READER = False\n"
                    ),
                    "tools/once.py": (
                        "LIMIT: int\nLIMIT = 1\nNAMES = []\nNAMES += ['a']\nholder.VALUE = 1\nholder.VALUE = 2\n"
                        "\n\ndef read():\n    LIMIT = 2\n    LIMIT = 3\n    return LIMIT\n"
                    ),
                    "tools/test_once.py": "LIMIT = 1\nLIMIT = 2\n",
                    "tools/other.py": "LIMIT = 2\n",
                }
            ),
        )


class DuplicatedConstantPolicy(unittest.TestCase):
    FIX = " hold the same value; import one copy, or sanction it in each copy's module with DUPLICATION_ALLOWED"

    def problems(self, files: Mapping[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as temporary:
            write_fixture_tree(Path(temporary), files)
            return duplicated_definition_problems(Path(temporary))

    def test_a_pattern_compiled_in_another_module_under_another_name_fails_and_names_both(self) -> None:
        self.assertEqual(
            [f"VERSION at deployer/one.py:3 and TAG at tools/two.py:4{self.FIX}"],
            self.problems(
                {
                    "deployer/one.py": 'import re\n\nVERSION = re.compile(r"v[0-9]+")\n',
                    # The import alias and an annotation do not hide the copy.
                    "tools/two.py": (
                        'import re as regex\nfrom typing import Final\n\nTAG: Final = regex.compile("v[0-9]+")\n'
                    ),
                }
            ),
        )

    def test_a_pattern_is_compared_with_its_flags_by_value_and_through_a_from_import(self) -> None:
        pattern = '"^v[0-9]+$"'
        self.assertEqual(
            [f"FLAGGED at deployer/one.py:3 and SAME at tools/two.py:4{self.FIX}"],
            self.problems(
                {
                    "deployer/one.py": f"import re\n\nFLAGGED = re.compile({pattern}, re.I | re.M)\n",
                    "tools/two.py": (
                        "import re\nfrom re import compile as build\n\n"
                        f"SAME = build(pattern={pattern}, flags=re.MULTILINE | re.IGNORECASE)\n"
                    ),
                    "tools/plain.py": f"import re\n\nPLAIN = re.compile({pattern})\n",
                    "tools/other.py": f"import re\n\nOTHER = re.compile({pattern}, re.ASCII)\n",
                }
            ),
        )

    def test_a_value_under_a_sanction_name_that_is_not_a_dictionary_is_compared(self) -> None:
        self.assertEqual(
            [f"KINDS_ALLOWED at deployer/one.py:1 and KINDS_ALLOWED at tools/two.py:1{self.FIX}"],
            self.problems(
                {
                    "deployer/one.py": 'KINDS_ALLOWED = ("a sanction written as a tuple",)\n',
                    "tools/two.py": 'KINDS_ALLOWED = ("a sanction written as a tuple",)\n',
                }
            ),
        )

    def test_a_long_literal_or_a_collection_of_literals_copied_fails_wherever_it_is_assigned(self) -> None:
        self.assertEqual(
            [
                f"ROOTS at deployer/one.py:2 and FOLDERS at tools/two.py:3{self.FIX}",
                f"SPAN at deployer/one.py:1, FIRST at tools/two.py:1, and SECOND at tools/two.py:1{self.FIX}",
            ],
            self.problems(
                {
                    "deployer/one.py": (
                        'SPAN = "a long enough literal"\nROOTS = frozenset({"skills", "deployer", "tools"})\n'
                        'OTHER = ("skills", "deployer", "docs")\n'
                    ),
                    # A collection compares by its members in any order, and a conditional assignment is still one.
                    "tools/two.py": (
                        'FIRST = SECOND = "a long enough literal"\n'
                        'if READY:\n    FOLDERS = ["tools", "skills", "deployer"]\n'
                    ),
                }
            ),
        )

    def test_an_integer_written_as_a_bit_pattern_copied_fails_by_value_in_any_base(self) -> None:
        self.assertEqual(
            [
                f"CREATE_NEW_PROCESS_GROUP at deployer/one.py:2 and GROUP at tools/two.py:2{self.FIX}",
                f"CREATE_NO_WINDOW at deployer/one.py:1 and HIDDEN at tools/two.py:1{self.FIX}",
                f"MODE at deployer/one.py:3 and NEW_FILE_MODE at tools/two.py:3{self.FIX}",
            ],
            self.problems(
                {
                    "deployer/one.py": (
                        "CREATE_NO_WINDOW = 0x08000000\nCREATE_NEW_PROCESS_GROUP = 0x200\nMODE = 0o644\n"
                    ),
                    # A wide character before the literal on its line does not shift where the literal is read.
                    "tools/two.py": (
                        'NOTE = "é"; HIDDEN = 0X08000000\nGROUP: int = 0b1000000000  # 0x200\nNEW_FILE_MODE = 0x1A4\n'
                    ),
                }
            ),
        )

    def test_a_decimal_or_built_integer_and_a_bit_pattern_held_once_are_not_copies(self) -> None:
        self.assertEqual(
            [],
            self.problems(
                {
                    # Decimal counts and versions modules share by chance, the same flag in decimal or built from
                    # others, booleans, and two names for one bit pattern in one module are not compared.
                    "deployer/one.py": (
                        "SCHEMA_VERSION = 1\nTIMEOUT = 120\nHIDDEN = 134217728\nLIMIT = 0x7FFF\nREADY = True\n"
                        "CREATE_SUSPENDED = 0x00000004\nTH32CS_SNAPTHREAD = 0x00000004\n"
                    ),
                    "tools/two.py": (
                        "SCHEMA_VERSION = 1\nTIMEOUT = 120\nHIDDEN = 0x08000000\nLIMIT = 32_767\nREADY = 1\n"
                        "FLAGS = 0x08000000 | 0x200\nNEGATIVE = -0x7FFF\n"
                    ),
                    "tools/three.py": "FLAGS = 0x08000200 if READY else 0\nREADY = 0b1 == 1\n",
                }
            ),
        )

    def test_a_copy_sanctioned_in_every_module_under_its_own_name_passes(self) -> None:
        self.assertEqual(
            [],
            self.problems(
                {
                    "deployer/one.py": (
                        'DUPLICATION_ALLOWED = {"SPAN": "skills/s/scripts/two.py holds a copy"}\n'
                        'SPAN = "a long enough literal"\n'
                    ),
                    "skills/s/scripts/two.py": (
                        'DUPLICATION_ALLOWED = {"WIDE": "a copy of deployer/one.py\'s, which a skill cannot '
                        'import"}\nWIDE = "a long enough literal"\n'
                    ),
                }
            ),
        )

    def test_a_stale_sanction_or_one_that_does_not_name_the_other_copy_fails(self) -> None:
        self.assertEqual(
            [
                f"deployer/one.py: DUPLICATION_ALLOWED allows SPAN, {STALE}",
                "skills/s/scripts/two.py: DUPLICATION_ALLOWED gives a reason for WIDE that does not name every other "
                "copy: tools/three.py",
                "tools/three.py: DUPLICATION_ALLOWED gives a reason for NARROW that does not name every other copy: "
                "skills/s/scripts/two.py",
            ],
            self.problems(
                {
                    "deployer/one.py": (
                        'DUPLICATION_ALLOWED = {"SPAN": "copied into tools/four.py"}\nSPAN = "a long enough literal"\n'
                    ),
                    "tools/four.py": 'SPAN = "a long enough literal, changed"\n',
                    "skills/s/scripts/two.py": (
                        'DUPLICATION_ALLOWED = {"WIDE": "a skill cannot import tools"}\nWIDE = "another long literal"\n'
                    ),
                    "tools/three.py": (
                        'DUPLICATION_ALLOWED = {"NARROW": "a skill cannot import it"}\n'
                        'NARROW = "another long literal"\n'
                    ),
                }
            ),
        )

    def test_short_common_literals_exports_sanctions_and_values_below_module_level_are_not_copies(self) -> None:
        common = (
            'UNKNOWN = "unknown"\nRUN_FILE = "run.json"\nSHELLS = ("bash", "sh", "shell")\nTIMEOUT = 120\n'
            '__all__ = ["first_exported_name", "second_exported_name"]\n'
            'KINDS_ALLOWED = {"a sanction": "written as a dictionary"}\n'
            'def outer():\n    INNER = "a long enough literal"\n    return INNER\n'
            'class Holder:\n    INNER = "a long enough literal"\n'
            'BUILT = "a long enough " + "literal"\n'
        )
        self.assertEqual(
            [],
            self.problems(
                {
                    "deployer/one.py": common,
                    "tools/two.py": common,
                    "deployer/test_one.py": 'SPAN = "a long enough literal"\n',
                    "tests/three.py": 'SPAN = "a long enough literal"\n',
                    "tools/four.py": 'SPAN = "a long enough literal"\n',
                }
            ),
        )


class SharedFactPolicy(unittest.TestCase):
    GIT_CLIENT = "skills/ejryan89-skill-core/scripts/git_client.py"
    SUITE_NAMES = "skills/ejryan89-skill-core/scripts/suite_names.py"
    REVIEW_CONFIG = "skills/ejryan89-code-review-core/scripts/review_config.py"
    AGENT_SKILLS = "skills/ejryan89-skill-core/scripts/agent_skills.py"
    FRONTMATTER = "skills/ejryan89-skill-core/scripts/frontmatter.py"
    TYPED_TEXT = "skills/ejryan89-skill-core/scripts/typed_text.py"
    SKILL_LAYOUT = "tests/validation/skill_layout.py"
    VERSIONS = "skills/ejryan89-skill-core/scripts/versions.py"
    PATH_KEYS = "skills/ejryan89-skill-core/scripts/path_keys.py"
    EXIT_CALLS = "skills/ejryan89-skill-core/scripts/exit_calls.py"
    MARKDOWN_SECTIONS = "skills/ejryan89-skill-core/scripts/markdown_sections.py"
    PYTHON_NAMES = "skills/ejryan89-skill-core/scripts/python_names.py"
    FOLDER_WALK = "skills/ejryan89-skill-core/scripts/folder_walk.py"
    OWNERS: ClassVar[dict[str, str]] = {
        GIT_CLIENT: (
            'GLOBAL_VALUE_OPTIONS = frozenset({"-c", "-C", "--attr-source", "--config-env", "--git-dir", '
            '"--work-tree"})\n'
            'OBJECT_NAME = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")\n'
        ),
        FOLDER_WALK: 'CHECKOUT_MARKER = ".git"\n',
        SUITE_NAMES: 'SUITE_NAME_PATTERNS = ("test_*", "test-*", "*_test", "*-test", "*.test.*")\n',
        REVIEW_CONFIG: (
            'DEFAULT_CONFIG_NAME = "config.json"\n\n\ndef default_config_path():\n'
            '    return HOME / "code-review" / DEFAULT_CONFIG_NAME\n'
        ),
        AGENT_SKILLS: 'import re\n\nMAX_NAME = 64\nNAME_PATTERN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")\n',
        FRONTMATTER: (
            'USER_ONLY_KEY = "disable-model-invocation"\n\n\ndef user_only(document):\n'
            '    return (document.string(USER_ONLY_KEY) or "").casefold() == "true"\n'
        ),
        TYPED_TEXT: (
            'TYPED_ENCODING = "utf-8-sig"\n\n\ndef read_typed(path):\n'
            "    return path.read_text(encoding=TYPED_ENCODING)\n"
        ),
        SKILL_LAYOUT: (
            'HOME_SPELLINGS = ("{{HOME}}", "$HOME", "${HOME}", "~")\n'
            "INSTALL_PATH = re.compile('|'.join(map(re.escape, HOME_SPELLINGS)))\n"
        ),
        VERSIONS: (
            'SEPARATOR = "."\n\n\ndef read(text):\n'
            "    return tuple(whole_number.parse(part) for part in text.split(SEPARATOR))\n"
        ),
        PATH_KEYS: (
            "def path_key(path):\n    return os.path.normcase(os.path.abspath(path))\n\n\n"
            "def name_key(name, directory=None):\n    return name.casefold()\n\n\n"
            "def name_matches(name, pattern, directory):\n    return fnmatch.fnmatchcase(name, pattern)\n"
        ),
        EXIT_CALLS: (
            'EXIT_CALLS = frozenset({"sys.exit", "exit", "quit", "builtins.exit", "builtins.quit", "os._exit", '
            '"SystemExit"})\n'
        ),
        MARKDOWN_SECTIONS: (
            'import re\n\nFENCE_OPENER = re.compile(r"(?P<marker>`{3,}|~{3,})(?P<info>.*)")\n\n\n'
            "def find_fences(lines):\n    return [line for line in lines if FENCE_OPENER.match(line)]\n"
        ),
        PYTHON_NAMES: (
            "import ast\n\n\ndef parent_nodes(tree):\n"
            "    return {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}\n\n\n"
            "def string_literal(node):\n"
            "    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None\n"
        ),
    }

    def problems(self, files: Mapping[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as temporary:
            write_fixture_tree(Path(temporary), {**self.OWNERS, **files})
            return duplicated_definition_problems(Path(temporary))

    def restated(self, module: str, line: int, fact: str, owner: str) -> str:
        return (
            f"{module}:{line} restates {fact}, which {owner} holds; import it from there, or sanction it in {module} "
            "with DUPLICATION_ALLOWED"
        )

    def test_a_diverged_copy_of_git_value_options_fails_and_an_imported_one_passes(self) -> None:
        guard = "tools/worktrees.py"
        diverged = 'GIT_OPTIONS_WITH_VALUE = {"-c", "-C", "--git-dir", "--work-tree", "--namespace"}\n'
        self.assertEqual(
            [self.restated(guard, 2, "GLOBAL_VALUE_OPTIONS", self.GIT_CLIENT)],
            self.problems({guard: '"""Worktrees."""\n' + diverged}),
        )
        imported = "from git_client import GLOBAL_VALUE_OPTIONS as GIT_OPTIONS_WITH_VALUE\n"
        # A command that passes two of the options is a call, not a copy of the vocabulary.
        command = 'def run(path, setting):\n    return ["git", "-C", path, "-c", setting, "status"]\n'
        self.assertEqual([], self.problems({guard: imported + command}))

    def test_a_copy_of_the_exit_calls_by_dotted_name_or_last_part_fails_and_an_imported_one_passes(self) -> None:
        # skill_inventory.py kept {"exit", "_exit", "SystemExit"} beside validation's dotted names, and missed quit,
        # which validation's exit tables read.
        inventory = "skills/audit-skill/scripts/skill_inventory.py"
        policy = "tests/validation/skill_scripts.py"
        self.assertEqual(
            [self.restated(inventory, 2, "EXIT_CALLS", self.EXIT_CALLS)],
            self.problems({inventory: '# Inventory.\nEXIT_CALLS = frozenset({"exit", "_exit", "SystemExit"})\n'}),
        )
        self.assertEqual(
            [self.restated(policy, 1, "EXIT_CALLS", self.EXIT_CALLS)],
            self.problems({policy: 'ENDS = ("sys.exit", "os._exit", "SystemExit")\n'}),
        )
        imported = "import exit_calls\n\n\ndef ends(name):\n    return name in exit_calls.EXIT_CALLS\n"
        # Two of the names, as a reader of one call compares them, are not a copy of the calls.
        two = 'def ends(name):\n    return name in ("exit", "quit")\n'
        self.assertEqual([], self.problems({inventory: imported, policy: two}))

    def test_a_re_derived_suite_pattern_fails_and_the_shared_rule_passes(self) -> None:
        discovery = "tests/validation/suite_discovery.py"
        derived = 'def suites(paths):\n    return [p for p in paths if fnmatch.fnmatchcase(p.name, "test_*.py")]\n'
        self.assertEqual(
            [self.restated(discovery, 2, "SUITE_NAME_PATTERNS", self.SUITE_NAMES)],
            self.problems({discovery: derived}),
        )
        shared = (
            "from suite_names import is_suite_name\n\n\ndef suites(paths):\n"
            '    """The suites among paths, each a test_* file or another suite name."""\n'
            "    return [path for path in paths if is_suite_name(path.name)]\n"
        )
        self.assertEqual([], self.problems({discovery: shared}))

    def test_a_restated_config_name_fails_in_an_importer_of_its_owner_only(self) -> None:
        dashboard = "skills/update-pr-dashboard/scripts/dashboard_pipeline.py"
        self.assertEqual(
            [self.restated(dashboard, 2, "DEFAULT_CONFIG_NAME", self.REVIEW_CONFIG)],
            self.problems({dashboard: 'from review_config import load\nDEFAULT_CONFIG_NAME = "config.json"\n'}),
        )
        self.assertEqual(
            [],
            self.problems(
                {
                    dashboard: "from review_config import DEFAULT_CONFIG_NAME, load\n",
                    # A module that does not import the owner names a file of its own.
                    "tools/canary.py": 'CONFIG = "config.json"\n',
                }
            ),
        )

    def test_a_restated_name_limit_fails_as_a_number_in_an_importer_or_a_message_anywhere(self) -> None:
        source = "deployer/source.py"
        restated = (
            "from agent_skills import RESERVED_WORDS\n\n\n"
            "def valid(name):\n    return len(name) <= 64\n\n\n"
            'RULES = "at most 64 characters"\n'
        )
        self.assertEqual(
            [
                *(self.restated(source, line, "MAX_NAME", self.AGENT_SKILLS) for line in (5, 8)),
                self.restated("tools/other.py", 1, "MAX_NAME", self.AGENT_SKILLS),
            ],
            self.problems({source: restated, "tools/other.py": 'MESSAGE = f"{name} is at most 64 letters"\n'}),
        )
        imported = (
            "from agent_skills import MAX_NAME\n\n\n"
            "def valid(name):\n    return len(name) <= MAX_NAME\n\n\n"
            'RULES = f"at most {MAX_NAME} characters"\nHASH = re.compile("[0-9a-f]{64}")\n'
        )
        # A module that does not import the owner may hold the number for another reason, such as a hash's length.
        self.assertEqual([], self.problems({source: imported, "tools/other.py": "SHA256_HEX = 64\n"}))
        # The owner imported by a dotted name is the owner still.
        dotted = "from scripts.agent_skills import RESERVED_WORDS\n\nLONGEST = 64\n"
        self.assertEqual(
            [self.restated(source, 3, "MAX_NAME", self.AGENT_SKILLS)],
            self.problems({source: dotted}),
        )

    def test_a_fact_its_owner_no_longer_holds_is_left_to_the_owner_check(self) -> None:
        # shared_fact_owner_problems reports the owner, so no module is told to import a name that is not there.
        folded = {"tools/other.py": "import os\n\n\ndef key(path):\n    return os.path.normcase(path)\n"}
        self.assertEqual(
            [self.restated("tools/other.py", 5, "path_key", self.PATH_KEYS)],
            self.problems(folded),
        )
        self.assertEqual([], self.problems({**folded, self.PATH_KEYS: "def comparable(path):\n    return path\n"}))

    def test_a_fence_read_by_hand_fails_and_one_read_through_find_fences_passes(self) -> None:
        guidance = "skills/review-insights/scripts/review_guidance.py"
        for reader, line in (
            ('def fenced(line):\n    return line.strip().startswith(("```", "~~~"))\n', 2),
            ('def fenced(line):\n    return line.startswith("````")\n', 2),
            ('def closes(line):\n    return line.rstrip().endswith("~~~")\n', 2),
            ('import re\n\n\ndef block(text):\n    return re.search(r"^```toml\\n(.*?)\\n```$", text, re.M)\n', 5),
            ('import re\n\nFENCE = re.compile(r"^\\s*(`{3,}|~{3,})")\n', 3),
            # A class of both markers repeated, and the pattern functions that do not find.
            ('import re\n\nFENCE = re.compile(r"^[`~]{3,}")\n', 3),
            ('import re\n\n\ndef body(text):\n    return re.sub(r"```[a-z]*\\n", "", text)\n', 5),
            ('import re\n\n\ndef blocks(text):\n    return re.split(r"^~~~$", text)\n', 5),
            # Each other function that takes a pattern first.
            ('import re\n\n\ndef fenced(line):\n    return re.match(r"```", line)\n', 5),
            ('import re\n\n\ndef fenced(line):\n    return re.fullmatch(r"~~~+", line)\n', 5),
            ('import re\n\n\ndef runs(text):\n    return re.findall(r"^`{3,}", text)\n', 5),
            # An re imported under another name, or its function imported alone.
            ('import re as regex\n\n\ndef blocks(text):\n    return regex.finditer(r"```", text)\n', 5),
            ('from re import subn\n\n\ndef strip(text):\n    return subn(r"~{3,}", "", text)\n', 5),
            # A run held in a name, tested at a line's start or given as a pattern.
            ('FENCE = "```"\n\n\ndef fenced(line):\n    return line.strip().startswith(FENCE)\n', 5),
            ('import re\n\nRUN = r"^`{3,}"\nFENCE = re.compile(RUN)\n', 4),
            # A run compared with a line: held in it, or its start.
            ('def fenced(line):\n    return "```" in line\n', 2),
            ('def fenced(line):\n    return line[:3] == "~~~"\n', 2),
            ('MARKERS = ("```", "~~~")\n\n\ndef fenced(line):\n    return line[:3] in MARKERS\n', 5),
            # A run given first to a str method that finds, counts, splits at, or takes it off.
            *(
                (f'def blocks(text):\n    return text.{method}("```")\n', 2)
                for method in (
                    "split",
                    "rsplit",
                    "find",
                    "rfind",
                    "index",
                    "rindex",
                    "partition",
                    "rpartition",
                    "count",
                    "removeprefix",
                    "removesuffix",
                )
            ),
            ('FENCE = "~~~"\n\n\ndef fenced(line):\n    return line.find(FENCE) == 0\n', 5),
            # A marker given to a strip, which takes off a run of any length.
            *(
                (f'def fenced(line):\n    return line.{method}("{marker}") != line\n', 2)
                for method in ("strip", "lstrip", "rstrip")
                for marker in ("`", "~", " `")
            ),
            ('MARKER = "`"\n\n\ndef fenced(line):\n    return line.lstrip(MARKER) != line\n', 5),
            ('def run(line):\n    return len(line) - len(line.lstrip("~"))\n', 2),
            ('def run(line):\n    return len(line.lstrip("`")) - len(line)\n', 2),
            ('def fenced(line):\n    return line.strip() == line.strip().strip("`")\n', 2),
        ):
            with self.subTest(reader=reader):
                self.assertEqual(
                    [self.restated(guidance, line, "find_fences", self.MARKDOWN_SECTIONS)],
                    self.problems({guidance: reader}),
                )
        for passing in (
            "from markdown_sections import find_fences\n\n\ndef fenced(lines):\n"
            "    return {index for fence in find_fences(lines) for index in fence.lines()}\n",
            'def heading(line):\n    return line.startswith(("#", "|"))\n',
            'def render(text):\n    return "\\n".join(["```text", text, "```"])\n',
            'def fenced(line):\n    return line.startswith("``")\n',
            # A run written, or a name holding none, is no reader.
            'FENCE = "```"\n\n\ndef render(text):\n    return f"{FENCE}text\\n{text}\\n{FENCE}"\n',
            'HEADING = "#"\n\n\ndef heading(line):\n    return line.startswith(HEADING) or line == "~~"\n',
            'import re\n\nWORDS = re.compile(r"[a-z~]+")\n',
            'import re\n\nCODES = re.compile(r"[XYZ]{3}")\n',
            # A str method given no run, or a strip of no marker, reads no fence.
            'def cells(line):\n    return line.strip("|").split("|")\n',
            'def tail(text):\n    return text.partition("``")[2].count("#")\n',
            "def word(text):\n    return text.strip()\n",
            # A strip of a cell, a name, or a path reads no line's run.
            'def cell(text):\n    return text.strip().strip("`")\n',
            'def name(text):\n    return text.rstrip("~")\n',
            'def home(path):\n    return path.lstrip("~/")\n',
            'def width(a, b):\n    return len(a) - len(b.lstrip("`"))\n',
            # Stated limits: a run given by keyword, to a method called unbound, or as a case pattern.
            'def blocks(text):\n    return text.split(sep="```")\n',
            'def fenced(line):\n    return str.find(line, "```") == 0\n',
            'def fenced(line):\n    return str.startswith(line, "```")\n',
            'def fenced(line):\n    match line[:3]:\n        case "```":\n            return True\n    return False\n',
            # Stated limits: a strip bound to a name first, its length compared, or its result tested for emptiness.
            'def run(line):\n    stripped = line.lstrip("`")\n    return len(line) - len(stripped)\n',
            'def fenced(line):\n    return (stripped := line.lstrip("~")) != line and bool(stripped)\n',
            'def fenced(line):\n    return len(line.lstrip("`")) < len(line)\n',
            'def fenced(line):\n    return line.strip().strip("`") == ""\n',
            'def fenced(line):\n    return not line.strip().strip("~")\n',
            'MARKER = "`"\n\n\ndef quoted(name):\n    return name.startswith(MARKER)\n',
        ):
            with self.subTest(passing=passing):
                self.assertEqual([], self.problems({guidance: passing}))

    def test_a_re_derived_name_grammar_fails_however_it_treats_consecutive_hyphens_and_an_import_passes(self) -> None:
        # The deployer's pattern accepted pdf--processing while audit-ai-config's inline one refused it: two
        # derivations of one grammar that drifted apart.
        source = "deployer/source.py"
        audit = "skills/audit-ai-config/scripts/audit_ai_config.py"
        drifted = 'import re\n\nSKILL_NAME_PATTERN = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?$")\n'
        inline = 'import re\n\n\ndef valid(name):\n    return re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name)\n'
        self.assertEqual(
            [
                self.restated(source, 3, "NAME_PATTERN", self.AGENT_SKILLS),
                self.restated(audit, 5, "NAME_PATTERN", self.AGENT_SKILLS),
            ],
            self.problems({source: drifted, audit: inline}),
        )
        imported = (
            "from agent_skills import NAME_PATTERN\n\n\ndef valid(name):\n    return NAME_PATTERN.fullmatch(name)\n"
        )
        # Another format that names the range a-z, such as a slug that may end in a hyphen or a case-blind name, is no
        # copy of the grammar.
        others = (
            "import re\n\n"
            'SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")\n'
            'LOGIN = re.compile(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*")\n'
            'WORD = re.compile(r"[a-z]+")\n'
            'BROKEN = "[a-z"\n'
        )
        self.assertEqual([], self.problems({source: imported, audit: imported, "tools/other.py": others}))

    def test_a_name_grammar_built_from_pieces_fails_on_the_line_that_builds_or_compiles_it(self) -> None:
        # A grammar no single literal holds whole: each spelling builds it from pieces, so only the built text,
        # compiled whole, judges the probes as NAME_PATTERN does.
        module = "skills/audit-ai-config/scripts/audit_ai_config.py"
        built: dict[str, tuple[str, int | tuple[int, ...]]] = {
            "concatenation": ('import re\n\nNAME = re.compile("[a-z0-9]+" + "(?:-[a-z0-9]+)*")\n', 3),
            "f-string": ('import re\n\nLOWER = "a-z"\nNAME = re.compile(rf"[{LOWER}0-9]+(?:-[{LOWER}0-9]+)*")\n', 4),
            "f-string with a conversion and a format": (
                'import re\n\nRUN = "[a-z0-9]+"\nNAME = re.compile(f"{RUN!s}(?:-{RUN:s})*")\n',
                4,
            ),
            "format by position": ('import re\n\nNAME = re.compile("[{0}]+(?:-[{0}]+)*".format("a-z0-9"))\n', 3),
            "format by keyword": ('import re\n\nNAME = re.compile("[{c}]+(?:-[{c}]+)*".format(c="a-z0-9"))\n', 3),
            "percent with one value": ('import re\n\nNAME = re.compile("%s(?:-[a-z0-9]+)*" % "[a-z0-9]+")\n', 3),
            "percent with a tuple": (
                'import re\n\nNAME = re.compile("%s(?:-%s)*" % ("[a-z0-9]+", "[a-z0-9]+"))\n',
                3,
            ),
            "percent with a mapping": (
                'import re\n\nNAME = re.compile("%(r)s(?:-%(r)s)*" % {"r": "[a-z0-9]+"})\n',
                3,
            ),
            "join": ('import re\n\nNAME = re.compile("".join(["[a-z0-9]+", "(?:-[a-z0-9]+)*"]))\n', 3),
            "a piece bound to a name": ('import re\n\nRUN = "[a-z0-9]+"\nNAME = re.compile(f"{RUN}(?:-{RUN})*")\n', 4),
            "a piece bound in a function": (
                'import re\n\n\ndef valid(name):\n    run = "[a-z0-9]+"\n'
                '    return re.fullmatch(run + f"(?:-{run})*", name)\n',
                6,
            ),
            "a built pattern bound to a name and compiled later": (
                'import re\n\nRUN = "[a-z0-9]+"\nGRAMMAR = RUN + "(?:-" + RUN + ")*"\n\n\n'
                "def valid(name):\n    return re.search(f'^{GRAMMAR}$', name)\n",
                (4, 8),
            ),
            # The range spelled out names no a-z, so only the call's pattern, read whatever range it spells, holds it.
            "a range spelled out and handed to a call by name": (
                'import re\n\nRUN = "[abcdefghijklmnopqrstuvwxyz0123456789]+"\nPATTERN = RUN + "(?:-" + RUN + ")*"\n'
                "NAME = re.compile(pattern=PATTERN)\n",
                5,
            ),
            # A message quoting the grammar built above restates nothing of its own.
            "a built grammar never compiled here": (
                'RUN = "[a-z0-9]+"\nGRAMMAR = "%s(?:-%s)*" % (RUN, RUN)\nHINT = f"names match {GRAMMAR}"\n',
                2,
            ),
        }
        for spelling, (source, lines) in built.items():
            with self.subTest(spelling=spelling):
                expected = [
                    self.restated(module, line, "NAME_PATTERN", self.AGENT_SKILLS)
                    for line in ([lines] if isinstance(lines, int) else lines)
                ]
                self.assertEqual(expected, self.problems({module: source}))

    def test_a_pattern_built_from_pieces_that_is_no_name_grammar_or_not_static_passes(self) -> None:
        module = "skills/audit-ai-config/scripts/audit_ai_config.py"
        passing = {
            # Another format built the same ways: a slug that may end in a hyphen, and a case-blind name.
            "another format": (
                'import re\n\nRUN = "[a-z0-9]"\nSLUG = re.compile(RUN + "[a-z0-9-]{0,63}")\n'
                'LOGIN = re.compile("[{0}]+(?:-[{0}]+)*".format("A-Za-z0-9"))\n'
            ),
            # A piece the module binds twice, in either branch of an if, has no one static value to compile.
            "a piece bound twice": (
                'import re\nimport sys\n\nif sys.platform == "win32":\n    RUN = "[a-z0-9]+"\nelse:\n'
                '    RUN = "[a-z]+"\nNAME = re.compile(f"{RUN}(?:-{RUN})*")\n'
            ),
            "a piece a parameter gives": (
                'import re\n\n\ndef valid(name, run):\n    return re.fullmatch(f"{run}(?:-{run})*", name)\n'
            ),
            "a pattern built at run time": (
                'import re\n\n\ndef valid(name, runs):\n    return re.fullmatch("-".join(runs), name)\n'
            ),
            # A template the values cannot fill, by a missing position, attribute, item, or key, or a conversion the
            # value cannot take, has no text.
            "an unformattable template": (
                'import re\n\nNAME = re.compile("[{0}]+(?:-[{1}]+)*".format("a-z0-9"))\n'
                'ATTRIBUTE = re.compile("[{0.lower}]+(?:-[a-z0-9]+)*".format("a-z0-9"))\n'
                'ITEM = re.compile("[{0[k]}]+(?:-[a-z0-9]+)*".format("a-z0-9"))\n'
            ),
            "an unfillable percent": (
                'import re\n\nNAME = re.compile("%d(?:-[a-z0-9]+)*" % "[a-z0-9]+")\n'
                'KEY = re.compile("%(k)s(?:-[a-z0-9]+)*" % {"j": "[a-z0-9]+"})\n'
                'CONVERSION = re.compile("%y(?:-[a-z0-9]+)*" % "[a-z0-9]+")\n'
            ),
            "an imported name grammar": (
                "import re\n\nfrom agent_skills import NAME_PATTERN\n\nNAME = re.compile(NAME_PATTERN.pattern)\n"
            ),
            # A placeholder's conversion and format change its text, quoting or padding the run, so the built text is
            # another pattern; a format the text cannot take has no text.
            "a placeholder converted or formatted": (
                'import re\n\nRUN = "[a-z0-9]+"\nQUOTED = re.compile(f"{RUN!r}(?:-{RUN})*")\n'
                'ASCII = re.compile(f"{RUN!a}(?:-{RUN})*")\nPADDED = re.compile(f"{RUN:>12}(?:-{RUN})*")\n'
                'NUMBER = re.compile(f"{RUN:d}(?:-{RUN})*")\n'
            ),
            # Pieces given through an unpacking, or joined from a generator, have no static text.
            "pieces unpacked or generated": (
                'import re\n\nPIECES = ("[a-z0-9]+", "(?:-[a-z0-9]+)*")\nPARTS = {"c": "a-z0-9"}\n'
                'BY_POSITION = re.compile("{0}{1}".format(*PIECES))\n'
                'BY_KEYWORD = re.compile("[{c}]+(?:-[{c}]+)*".format(**PARTS))\n'
                'BY_MAPPING = re.compile("[%(c)s]+(?:-[%(c)s]+)*" % {**PARTS})\n'
                'GENERATED = re.compile("".join(piece for piece in PIECES))\n'
            ),
            # A name its own binding reads ends the reading instead of following itself.
            "a name bound to itself": (
                'import re\n\nGRAMMAR = GRAMMAR + "(?:-[a-z0-9]+)*"\nNAME = re.compile(GRAMMAR)\n'
            ),
        }
        for case, source in passing.items():
            with self.subTest(case=case):
                self.assertEqual([], self.problems({module: source}))

    def test_a_reading_of_the_user_only_key_fails_outside_the_shared_reader(self) -> None:
        reference = "tools/skill_reference.py"
        readings = {
            'user_only = values.get("disable-model-invocation", "").strip() == "true"\n': 1,
            'flag = document.string("disable-model-invocation")\n': 1,
            'user_only = values.get(USER_ONLY_KEY) == "True"\n': 1,
            'user_only = frontmatter.parse(text).value(frontmatter.USER_ONLY_KEY) != "false"\n': 1,
            # A match statement on the key's value judges it as a comparison does.
            'match values.get(USER_ONLY_KEY):\n    case "true":\n        user_only = True\n': 2,
            'match values["disable-model-invocation"]:\n    case " True " | "yes":\n        user_only = True\n': 2,
        }
        for reading, line in readings.items():
            with self.subTest(reading=reading):
                self.assertEqual(
                    [self.restated(reference, line, "USER_ONLY_KEY", self.FRONTMATTER)],
                    self.problems({reference: reading}),
                )
        writes = (
            'user_only = frontmatter.parse(text).user_only()\nLINES = ["disable-model-invocation: true"]\n'
            'lines.append("disable-model-invocation: true")\nvalue = values.get(USER_ONLY_KEY)\n'
            # A match on another value, or on the key's value with no true or false case, judges no user-only key.
            'match mode:\n    case "true":\n        enabled = True\n'
            'match values.get(USER_ONLY_KEY):\n    case "always":\n        always = True\n'
        )
        self.assertEqual([], self.problems({reference: writes}))

    def test_a_title_or_body_read_with_another_codec_fails_and_the_typed_read_passes(self) -> None:
        support = "tests/validation/validation_support.py"
        reads = (
            'title = self.title.read_text(encoding="utf-8")\n',
            'body = Path(body_file).read_text("utf-8")\n',
            'handle = open(title_path, "r", encoding="utf-8")\n',
            'handle = open(self.body, encoding="UTF-8-SIG")\n',
            # Every opener of a plain file by name, however imported, with its encoding where that opener takes it.
            'import codecs; handle = codecs.open(self.body, "r", "latin-1")\n',
            'from io import open as iopen; handle = iopen(title_path, encoding="utf-8")\n',
            'handle = open(self.body, "r", 1, "latin-1")\n',
        )
        for read in reads:
            with self.subTest(read=read):
                self.assertEqual(
                    [self.restated(support, 1, "TYPED_ENCODING", self.TYPED_TEXT)], self.problems({support: read})
                )
        typed = (
            "title = read_typed(self.title)\n"
            'body = self.body.read_text(encoding="utf-8-sig")\n'
            'notes = notes_file.read_text(encoding="utf-8")\n'
            "raw = self.body.read_text()\n"
            # The built-in open's third argument is its buffering, not its encoding.
            'buffered = open(self.body, "r", 1, "utf-8-sig")\n'
            'import codecs\ndecoded = codecs.open(self.body, "r", "utf-8-sig")\n'
        )
        self.assertEqual([], self.problems({support: typed}))

    def test_a_pattern_re_deriving_a_home_spelling_fails_and_prose_passes(self) -> None:
        guard = "tests/validation/agent_paths.py"
        for pattern in (r"\{\{HOME\}\}/\.claude", r"\$HOME/x", r"\$\{HOME\}/x"):
            with self.subTest(pattern=pattern):
                self.assertEqual(
                    [self.restated(guard, 1, "HOME_SPELLINGS", self.SKILL_LAYOUT)],
                    self.problems({guard: f"PATH = re.compile(r'{pattern}')\n"}),
                )
        prose = 'MESSAGE = "finds a file through $HOME or ~/.claude"\n'
        self.assertEqual([], self.problems({guard: prose}))

    def test_a_version_read_by_hand_fails_and_the_shared_reader_passes(self) -> None:
        tools = "deployer/tools.py"
        readings = (
            'version = tuple(int(part) for part in match.group(0).split("."))\n',
            'version = [int(number) for number in text.split(".", 2)]\n',
            'version = tuple(map(int, banner.group(1).split(".")))\n',
            "version = tuple(map(int, text.split(sep='.')))\n",
        )
        for reading in readings:
            with self.subTest(reading=reading):
                self.assertEqual([self.restated(tools, 1, "SEPARATOR", self.VERSIONS)], self.problems({tools: reading}))
        shared = (
            "version = versions.find(text)\n"
            # Numbers split on another separator, and parts split on a dot that are not converted, are no version.
            'ports = [int(port) for port in text.split(",")]\nlabels = [part.strip() for part in name.split(".")]\n'
            'widths = tuple(map(len, name.split(".")))\n'
        )
        self.assertEqual([], self.problems({tools: shared}))

    def test_a_path_case_folded_by_hand_fails_and_the_shared_key_passes(self) -> None:
        canary = "tools/path_tool.py"
        for folding, line in (
            ("key = os.path.normcase(os.path.abspath(path))\n", 1),
            ("key = os.path.normcase(os.path.normpath(path))\n", 1),
            ("same = os.path.normcase(os.path.realpath(first)) == second\n", 1),
            ("from os.path import normcase\n\nkey = normcase(str(path.resolve()))\n", 3),
            ("key = os.path.normcase(os.fspath(Path(candidate).absolute()))\n", 1),
            ("key = str(path.resolve()).casefold()\n", 1),
            ("from path_containment import resolved_path\n\nkey = str(resolved_path(path)).casefold()\n", 3),
            ("import path_containment\n\nkey = str(path_containment.strictly_resolved_path(path)).lower()\n", 3),
            ("key = os.path.abspath(path).lower()\n", 1),
            # A path folded as it was given is a key too, as command_script's pipeline was.
            ("same = path_key(started) != os.path.normcase(str(pipeline))\n", 1),
            # normcase is named through the module's imports, under any alias.
            ("from os.path import normcase as fold\n\nkey = fold(path)\n", 3),
            ("import ntpath\n\nkey = ntpath.normcase(ntpath.abspath(path))\n", 3),
        ):
            with self.subTest(folding=folding):
                self.assertEqual(
                    [self.restated(canary, line, "path_key", self.PATH_KEYS)], self.problems({canary: folding})
                )
        # A name folded by the platform's rule, as the worktrees tool's `.git` check was, which missed a
        # `.GIT` that macOS's default APFS takes as `.git`, is a key built by hand and a name compared with `.git` by
        # hand.
        for folding in (
            'git = os.path.normcase(directory.name) == ".git"\n',
            'marked = any(os.path.normcase(part) == ".git" for part in path.parts)\n',
        ):
            with self.subTest(folding=folding):
                self.assertEqual(
                    [self.restated(canary, 1, fact, self.PATH_KEYS) for fact in ("name_key", "path_key")],
                    self.problems({canary: folding}),
                )
        shared = (
            "key = platform_support.path_key(path)\nsame = path_key(first, resolve=True) == path_key(second)\n"
            # A name compared as its folder's file system compares names builds no key by hand, nor does other text
            # folded by str.casefold.
            'git = platform_support.name_key(directory.name, directory.parent) == ".git"\n'
            # A function or method of the module's own that shares normcase's name folds nothing of a path.
            "def normcase(text):\n    return text\n\n\nown = normcase(path)\nlabel = self.normcase(path)\n"
            "suffix = path.suffix.casefold()\nlowered = name.lower()\n"
        )
        self.assertEqual([], self.problems({canary: shared}))

    def test_a_name_matched_as_the_platform_compares_names_fails_and_one_its_folder_compares_passes(self) -> None:
        canary = "tools/glob_tool.py"
        for matching, line in (
            ('import fnmatch\n\nfound = fnmatch.fnmatch(path.name, "*.md")\n', 3),
            ('import fnmatch\n\nfound = fnmatch.filter(names, "*.md")\n', 3),
            ('from fnmatch import fnmatch as matches\n\nfound = matches(path.name, "*.md")\n', 3),
            ('import fnmatch as globs\n\nfound = [name for name in names if globs.fnmatch(name, "*.md")]\n', 3),
            # Handed on rather than called, it still matches by the platform.
            ('import fnmatch\n\nwanted = functools.partial(fnmatch.fnmatch, pat="*.md")\n', 3),
        ):
            with self.subTest(matching=matching):
                self.assertEqual(
                    [self.restated(canary, line, "name_matches", self.PATH_KEYS)], self.problems({canary: matching})
                )
        shared = (
            "import fnmatch\n\nfrom path_keys import name_matches\n\n"
            'found = name_matches(path.name, "*.md", path.parent)\n'
            'written = fnmatch.fnmatchcase(path.name, "review*.json")\npattern = fnmatch.translate("*.md")\n'
            # A function or method of the module's own that shares the name matches nothing by the platform.
            "def matches(text):\n    return text\n\n\nown = self.fnmatch(name)\nkept = filter(None, names)\n"
        )
        self.assertEqual([], self.problems({canary: shared}))

    def test_an_object_name_s_pattern_spelled_outside_its_owner_fails_and_one_built_from_it_passes(self) -> None:
        module = "tools/reader.py"
        for spelled, line in (
            # The copies that were found: alone, anchored, in a longer pattern, with a range of lengths, which takes a
            # name of 41 digits, in either case, over bytes, and one length alone.
            ('import re\n\nCOMMIT = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")\n', 3),
            ('import re\n\nENTRY = re.compile(r"(?P<mode>[0-7]{6}) (?P<name>[0-9a-f]{40}|[0-9a-f]{64})\\t.+")\n', 3),
            ('import re\n\n\ndef valid(name):\n    return re.fullmatch("[0-9a-fA-F]{40,64}", name)\n', 5),
            ('import re\n\nENTRY = re.compile(rb":[0-7]{6} [0-9a-f]{40,64} [A-Z]")\n', 3),
            ('import re\n\nSHA = re.compile(r"[0-9a-f]{40}")\n', 3),
            # The class in another order, by an escape, or with no upper bound, and a piece of an f-string.
            ('SHA = "[a-f0-9]{40}"\n', 1),
            ('SHA = r"[\\da-fA-F]{40,}"\n', 1),
            ('LINE = rf"{MODE} [0-9a-f]{{40}}"\n', 1),
        ):
            with self.subTest(spelled=spelled):
                self.assertEqual(
                    [self.restated(module, line, "OBJECT_NAME", self.GIT_CLIENT)], self.problems({module: spelled})
                )
        passing = (
            '"""Reads a name of [0-9a-f]{40}."""\n\nimport re\n\nfrom git_client import OBJECT_NAME\n\n'
            'PEELED = re.compile(rf"(?:{OBJECT_NAME.pattern})(?:\\^\\{{commit\\}})?")\n'
            # A SHA-256 digest of a file, an abbreviated name, and another run of forty are other formats.
            'DIGEST = re.compile(r"sha256:[0-9a-f]{64}")\nSHORT = re.compile(r"[0-9a-f]{7,64}")\n'
            'DIGITS = re.compile(r"[0-9]{40}")\nTOKEN = re.compile(r"[0-9a-z]{40}")\n'
        )
        self.assertEqual([], self.problems({module: passing}))
        reason = f"GitHub's names are SHA-1, and {self.GIT_CLIENT} takes a SHA-256 one too"
        sanctioned = (
            f'import re\n\nDUPLICATION_ALLOWED = {{"OBJECT_NAME": "{reason}"}}\nSHA = re.compile("[0-9a-f]{{40}}")\n'
        )
        self.assertEqual([], self.problems({module: sanctioned}))

    def test_a_second_checkout_marker_fails_and_an_imported_one_passes(self) -> None:
        module = "skills/s/scripts/reader.py"
        for binding, line in (
            ('CHECKOUT_MARKER = ".git"\n', 1),
            ('from typing import Final\n\nGIT: Final = ".git"\n', 3),
            ('if True:\n    MARKER = ".git"\n', 2),
        ):
            with self.subTest(binding=binding):
                self.assertEqual(
                    [self.restated(module, line, "CHECKOUT_MARKER", self.FOLDER_WALK)],
                    self.problems({module: binding}),
                )
        passing = (
            "from folder_walk import CHECKOUT_MARKER\n\n\ndef marker(folder):\n    return folder / CHECKOUT_MARKER\n"
            # The stated limit: the literal where it is used, which binds no second constant.
            '\n\ndef entry(folder):\n    name = ".git"\n    return folder / name, folder / ".git"\n'
        )
        self.assertEqual([], self.problems({module: passing}))

    def test_a_name_compared_with_git_by_hand_fails_and_one_keyed_by_its_folder_passes(self) -> None:
        canary = "tools/git_tool.py"
        marker = self.restated(canary, 1, "CHECKOUT_MARKER", self.FOLDER_WALK)
        for comparison, line in (
            # An exact match misses a .GIT that a folding file system takes for .git, as repo-cleanup's and
            # review-document's did; a casefold takes it on a case-sensitive one too, as review-insights' did.
            ('found = child.name == ".git"\n', 1),
            ('inside = relative.parts[0] == ".git"\n', 1),
            ('found = common.name.casefold() == ".git"\n', 1),
            ('other = ".git" != name.lower()\n', 1),
            ('found = "" < name == ".git"\n', 1),
            # A membership test, a prefix or suffix test, and `.git` held in a module-level name are the same exact
            # test written another way.
            ('found = name in (".git", ".hg")\n', 1),
            ('found = child.name not in [".svn", ".git"]\n', 1),
            ('found = name in {".git"}\n', 1),
            ('listed = ".git" in names\n', 1),
            ('found = name.startswith(".git")\n', 1),
            ('found = path.name.endswith((".hg", ".git"))\n', 1),
            # A collection built by a builtin from a display holds what the display holds.
            ('found = name in frozenset({".git", ".hg"})\n', 1),
            ('found = name in set((".git",))\n', 1),
            ('found = name not in tuple([".git"])\n', 1),
            ('found = name.endswith(tuple([".hg", ".git"]))\n', 1),
            ('GIT = ".git"\n\n\ndef check(name):\n    return name == GIT\n', 5),
            ('GIT: str = ".git"\n\n\ndef check(name):\n    return name.startswith(GIT)\n', 5),
            ('GIT = ".git"\n\n\ndef check(name):\n    return name in (GIT, ".hg")\n', 5),
            # So is the marker folder_walk holds, imported by its name or through its module.
            ("from folder_walk import CHECKOUT_MARKER\n\nfound = name == CHECKOUT_MARKER\n", 3),
            ('from folder_walk import CHECKOUT_MARKER as GIT\n\nfound = name in (GIT, ".hg")\n', 3),
            ("import folder_walk\n\nfound = name.startswith(folder_walk.CHECKOUT_MARKER)\n", 3),
            # A match statement's case is the same exact test, as a value, an alternative, an element of a sequence,
            # or a value it captures, and a class's attribute bound once to `.git` is `.git` there and in a comparison.
            ('match name:\n    case ".git":\n        found = True\n', 2),
            ('match name:\n    case ".git" | ".hg":\n        found = True\n', 2),
            ('match path.parts:\n    case [*_, ".git"]:\n        found = True\n', 2),
            ('match name:\n    case (".git" as found):\n        pass\n', 2),
            ('class Names:\n    GIT = ".git"\n\n\nmatch name:\n    case Names.GIT:\n        found = True\n', 6),
            ('class Names:\n    GIT = ".git"\n\n\nfound = name == Names.GIT\n', 5),
            # A case is refused even when its guard asks name_key, as a prefix test is beside a keyed one.
            (
                "from path_keys import name_key\n\n"
                'match name:\n    case ".git" if name_key(name, folder) == ".git":\n        found = True\n',
                4,
            ),
            # An exact test joined by `and` to anything but a keyed one decides by itself, and a prefix test is refused
            # even beside a keyed one.
            ('found = name.casefold() == ".git" and folder.is_dir()\n', 1),
            (
                "from path_keys import name_key\n\n"
                'found = name.startswith(".git") and name_key(name, folder) == ".git"\n',
                3,
            ),
            # A function of the module's own that shares name_key's name asks no file system.
            ('def name_key(name, folder):\n    return name\n\n\nfound = name_key(name, folder) == ".git"\n', 5),
        ):
            # A module-level name bound to `.git` is a second checkout marker too.
            bound = [marker] if comparison.startswith("GIT") else []
            with self.subTest(comparison=comparison):
                self.assertEqual(
                    [*bound, self.restated(canary, line, "name_key", self.PATH_KEYS)],
                    self.problems({canary: comparison}),
                )
        keyed = (
            "import path_keys\nimport platform_support\nfrom folder_walk import CHECKOUT_MARKER as GIT\n"
            "from path_keys import name_key\n\n"
            'found = name_key(child.name, child.parent) == ".git"\n'
            'other = ".git" != platform_support.name_key(common.name, common.parent)\n'
            'also = path_keys.name_key(part, checkout) == ".git"\n'
            'keyed = name_key(name, folder) in (".git", ".hg")\n'
            'built = name_key(name, folder) in frozenset({".git"})\n'
            # A match on name_key's result asks the folder's file system, and a case of another name is no .git test.
            'match name_key(name, folder):\n    case ".git" | ".hg":\n        matched = True\n'
            'match name:\n    case ".github":\n        hosted = True\n'
            # A class's attribute bound twice may not hold `.git` where it is compared, so it is not read as `.git`.
            'class Twice:\n    GIT = ".git"\n    GIT = ".hg"\n\n\ntwice = name == Twice.GIT\n'
            # An exact test that only spares the folder a question before name_key decides, as folder_walk's is.
            "marker = name.casefold() == GIT and name_key(name, folder) == GIT\n"
            # Other operators and other names are not a name compared with .git.
            'ignored = path.suffix == ".gitignore"\nprefixed = name.startswith(".github")\n'
            # The policy's named limit: a collection held under a module-level name, such as a walk's skip list, whose
            # other names are matched exactly by design.
            'SKIPPED = frozenset({".git", "node_modules"})\nskipped = folder.name in SKIPPED\n'
        )
        self.assertEqual([], self.problems({canary: keyed}))
        # A name bound twice at module level may not hold `.git` where it is compared, so it is not read as `.git`;
        # the second binding is refused by itself.
        self.assertEqual(
            [
                marker,
                f"{canary}:2 binds OTHER again at module level after line 1, which replaces the first value for every "
                "caller; keep one binding",
            ],
            self.problems({canary: 'OTHER = ".git"\nOTHER = ".hg"\nfound = name == OTHER\n'}),
        )
        # A name an augmented assignment binds again holds a value no literal shows, so it is not read as `.git`.
        self.assertEqual([marker], self.problems({canary: 'GIT = ".git"\nGIT += "x"\nfound = name == GIT\n'}))
        # Nor is one a type statement binds again, to a type alias; the second binding is refused by itself.
        self.assertEqual(
            [
                marker,
                f"{canary}:2 binds GIT again at module level after line 1, which replaces the first value for every "
                "caller; keep one binding",
            ],
            self.problems({canary: 'GIT = ".git"\ntype GIT = int\nfound = name == GIT\n'}),
        )

    def test_a_parent_map_of_a_whole_tree_built_by_hand_fails_and_one_built_with_another_reading_passes(self) -> None:
        inventory = "skills/audit-skill/scripts/skill_inventory.py"
        for source, line in (
            (
                "import ast\n\nheld = {id(child): node for node in ast.walk(tree) "
                "for child in ast.iter_child_nodes(node)}\n",
                3,
            ),
            # Keyed by the node itself, as refusal_steps' map was, and inline in a method.
            (
                "from ast import iter_child_nodes, walk\n\n\nclass Reader:\n    def __init__(self, tree):\n"
                "        self.parents = {held: node for node in walk(tree) for held in iter_child_nodes(node)}\n",
                6,
            ),
        ):
            with self.subTest(source=source):
                self.assertEqual(
                    [self.restated(inventory, line, "parent_nodes", self.PYTHON_NAMES)],
                    self.problems({inventory: source}),
                )
        passing = (
            "import ast\n\nfrom python_names import parent_nodes\n\nheld = parent_nodes(tree)\n"
            # One node's children, a map of a walk that reads more than parents, and a map to anything but the parent.
            "children = {id(child): node for child in ast.iter_child_nodes(node)}\n"
            "for node in ast.walk(tree):\n    held |= {id(child): node for child in ast.iter_child_nodes(node)}\n"
            "depths = {id(child): depth[node] for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}\n"
            "lines = {id(node): node.lineno for node in ast.walk(tree)}\n"
            "kinds = {type(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}\n"
            "some = {id(child): node for node in statements(tree) for child in ast.iter_child_nodes(node)}\n"
            "named = {id(child): node for node in ast.walk(tree) for child in names(node)}\n"
            "under = {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(owner)}\n"
            "leaves = {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node) if keep}\n"
        )
        self.assertEqual([], self.problems({inventory: passing}))

    def test_a_string_literal_read_by_hand_fails_wherever_it_stands_and_one_with_another_default_passes(self) -> None:
        policy = "tests/validation/one_helper.py"
        for source, line in (
            (
                "import ast\n\n\ndef _string(node):\n"
                "    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None\n",
                5,
            ),
            (
                "import ast\n\nwords = [\n    item.value if isinstance(item, ast.Constant) "
                "and isinstance(item.value, str) else None\n    for item in items\n]\n",
                4,
            ),
            (
                "import ast\n\nfirst = call.args[0].value if isinstance(call.args[0], ast.Constant) "
                "and isinstance(call.args[0].value, str) else None\n",
                3,
            ),
            # The class under each name an import may give it.
            (
                "from ast import Constant\n\n"
                "text = node.value if isinstance(node, Constant) and isinstance(node.value, str) else None\n",
                3,
            ),
            (
                "import ast as syntax\n\n"
                "text = node.value if isinstance(node, syntax.Constant) and isinstance(node.value, str) else None\n",
                3,
            ),
        ):
            with self.subTest(source=source):
                self.assertEqual(
                    [self.restated(policy, line, "string_literal", self.PYTHON_NAMES)], self.problems({policy: source})
                )
        passing = (
            "import ast\n\nfrom python_names import string_literal\n\ntext = string_literal(node)\n"
            "word = node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else 'x'\n"
            "data = node.value if isinstance(node, ast.Constant) and isinstance(node.value, bytes) else None\n"
            "value = node.value if isinstance(node, ast.Constant) else None\n"
            "other = node.value if isinstance(key, ast.Constant) and isinstance(key.value, str) else None\n"
        )
        self.assertEqual([], self.problems({policy: passing}))
        # Another module's class of the same name, and tests of another shape.
        others = (
            "from tokens import Constant\n\n"
            "text = node.value if isinstance(node, Constant) and isinstance(node.value, str) else None\n"
            "import ast\n\n"
            "either = node.value if isinstance(node, ast.Constant) or isinstance(node.value, str) else None\n"
            "more = node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) and keep else None\n"
            "kind = node.kind if isinstance(node, ast.Constant) and isinstance(node.value, str) else None\n"
            "within = node.value if isinstance(node, ast.Constant) and issubclass(node.value, str) else None\n"
            "named = node.value if isinstance(node, ast.Constant) and isinstance(node.kind, str) else None\n"
        )
        self.assertEqual([], self.problems({policy: others}))

    def test_the_owner_and_the_suites_may_hold_the_fact(self) -> None:
        literal = 'PATTERNS = ("test_*", "*_test")\nOPTIONS = ("-c", "-C", "--git-dir", "--work-tree")\n'
        self.assertEqual(
            [],
            self.problems(
                {
                    self.SUITE_NAMES: self.OWNERS[self.SUITE_NAMES] + "GLOB = 'test_*.py'\n",
                    "tests/validation/test_policy.py": literal,
                    "tools/test_tool.py": literal,
                }
            ),
        )

    def test_a_sanctioned_restatement_passes_only_with_a_reason_naming_its_owner(self) -> None:
        module = "tests/validation/python_checks.py"
        glob = 'IGNORED = {"skills/*/scripts/test_*.py": ["S101"]}\n'

        def sanctioned(reason: str) -> str:
            return f'DUPLICATION_ALLOWED = {{"SUITE_NAME_PATTERNS": "{reason}"}}\n' + glob

        self.assertEqual([], self.problems({module: sanctioned(f"pyproject.toml cannot import {self.SUITE_NAMES}")}))
        self.assertEqual(
            [
                f"{module}: DUPLICATION_ALLOWED gives a reason for SUITE_NAME_PATTERNS that does not name "
                f"{self.SUITE_NAMES}"
            ],
            self.problems({module: sanctioned("pyproject.toml cannot import it")}),
        )
        self.assertEqual(
            [f"{module}: DUPLICATION_ALLOWED allows SUITE_NAME_PATTERNS, {STALE}"],
            self.problems({module: sanctioned(f"once restated {self.SUITE_NAMES}").replace(glob, "")}),
        )

    def test_an_owner_that_no_longer_holds_its_fact_fails(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, self.OWNERS)
            self.assertEqual([], shared_fact_owner_problems(root))
            # The literal moved inline, as review_config held it before its constant.
            (root / self.REVIEW_CONFIG).write_text(
                'def default_config_path():\n    return HOME / "code-review" / "config.json"\n', encoding="utf-8"
            )
            (root / self.GIT_CLIENT).unlink()
            # The function renamed, so a re-derived key would go unseen.
            (root / self.PATH_KEYS).write_text("def comparable(path):\n    return path\n", encoding="utf-8")
            self.assertEqual(
                [
                    f"{owner} no longer holds {fact} as a literal or a function; name its new home in the shared "
                    "facts of tests/validation/duplication.py"
                    for owner, fact in (
                        (self.GIT_CLIENT, "GLOBAL_VALUE_OPTIONS"),
                        (self.GIT_CLIENT, "OBJECT_NAME"),
                        (self.REVIEW_CONFIG, "DEFAULT_CONFIG_NAME"),
                        (self.PATH_KEYS, "path_key"),
                        (self.PATH_KEYS, "name_key"),
                        (self.PATH_KEYS, "name_matches"),
                    )
                ],
                shared_fact_owner_problems(root),
            )

    def test_an_owner_that_does_not_parse_is_reported_with_the_fact_it_no_longer_shows(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, {**self.OWNERS, self.GIT_CLIENT: "def broken(:\n"})
            with self.assertRaises(UnreadablePython) as raised:
                parse_python(root / self.GIT_CLIENT)
            self.assertEqual(
                [
                    f"{self.GIT_CLIENT} {raised.exception}",
                    *(
                        f"{self.GIT_CLIENT} no longer holds {fact} as a literal or a function; name its new home in "
                        "the shared facts of tests/validation/duplication.py"
                        for fact in ("GLOBAL_VALUE_OPTIONS", "OBJECT_NAME")
                    ),
                ],
                shared_fact_owner_problems(root),
            )


class SkillCoreHomePolicy(unittest.TestCase):
    STATEMENT = (
        'sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))\n'
    )

    HEADER = "import sys\nfrom pathlib import Path\n\n"

    CORE: ClassVar[dict[str, str]] = {
        "skills/ejryan89-skill-core/scripts/shared.py": "import json\n",
        "skills/ejryan89-skill-core/scripts/test_shared.py": "",
    }

    DOC = '"Validation" in docs/adding-a-skill.md'

    def run_policy(self, policy: Callable[[Path], list[str]], files: Mapping[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as temporary:
            write_fixture_tree(Path(temporary), {**self.CORE, **files})
            return policy(Path(temporary))

    def test_a_module_named_like_a_skill_core_module_outside_it_is_a_copy(self) -> None:
        self.assertEqual(
            [
                ".claude/skills/r/scripts/shared.py has the name of skills/ejryan89-skill-core/scripts/shared.py; "
                "import shared "
                f"from ejryan89-skill-core instead of keeping another copy; see {self.DOC}",
                "deployer/shared.py has the name of skills/ejryan89-skill-core/scripts/shared.py; import shared from "
                f"ejryan89-skill-core instead of keeping another copy; see {self.DOC}",
                "skills/other/scripts/shared.py has the name of skills/ejryan89-skill-core/scripts/shared.py; import "
                "shared "
                f"from ejryan89-skill-core instead of keeping another copy; see {self.DOC}",
                "tests/validation/shared.py has the name of skills/ejryan89-skill-core/scripts/shared.py; import "
                "shared from "
                f"ejryan89-skill-core instead of keeping another copy; see {self.DOC}",
            ],
            self.run_policy(
                skill_core_copy_problems,
                {
                    ".claude/skills/r/scripts/shared.py": "import json\n",
                    "deployer/shared.py": "import json\n",
                    "skills/other/scripts/shared.py": "import json\n",
                    "tests/validation/shared.py": "import json\n",
                    # Suites, and files outside the duplication policy's roots, may carry the name.
                    "skills/other/scripts/test_shared.py": "import shared\n",
                    "tests/shared.py": "import json\n",
                    "tools/sharing.py": "import json\n",
                },
            ),
        )

    def test_deployer_and_tools_import_skill_core_after_the_path_statement(self) -> None:
        self.assertEqual(
            [
                "deployer/extra.py:4 puts ejryan89-skill-core on sys.path; deployer/__init__.py is the deployer's one "
                "place; "
                f"see {self.DOC}",
                "tools/early.py:1 imports shared before putting skills/ejryan89-skill-core/scripts on sys.path; "
                f"see {self.DOC}",
                "tools/missing.py:1 imports shared before putting skills/ejryan89-skill-core/scripts on sys.path; see "
                f"{self.DOC}",
            ],
            self.run_policy(
                skill_core_import_problems,
                {
                    "deployer/__init__.py": '"""Package."""\n\n' + self.HEADER + self.STATEMENT,
                    # A package's __init__.py runs before its modules, so a deployer module imports ejryan89-skill-core
                    # freely.
                    "deployer/user.py": "from __future__ import annotations\n\nimport shared\n\nfrom . import extra\n",
                    "deployer/extra.py": self.HEADER + self.STATEMENT,
                    "tools/good.py": self.HEADER + self.STATEMENT + "\nimport shared\n",
                    "tools/early.py": "import shared\n" + self.HEADER + self.STATEMENT,
                    "tools/missing.py": "from shared import thing\n",
                    "tools/unrelated.py": "import json\n",
                },
            ),
        )

    def test_skill_core_imports_nothing_from_the_deployer_and_the_deployer_only_the_standard_library(self) -> None:
        def reaches(name: str, line: int, module: str) -> str:
            return (
                f"{name}:{line} imports {module}; ejryan89-skill-core imports nothing from the deployer or tools/; see "
                f"{self.DOC}"
            )

        def foreign(name: str, line: int, module: str) -> str:
            return (
                f"{name}:{line} imports {module}, which is neither the standard library, the deployer, nor "
                "ejryan89-skill-core; "
                f"see {self.DOC}"
            )

        self.assertEqual(
            [
                foreign("deployer/plan.py", 1, "yaml"),
                reaches("skills/ejryan89-skill-core/scripts/reach.py", 1, "deployer"),
                reaches("skills/ejryan89-skill-core/scripts/reach.py", 2, "tools.thing"),
                foreign("skills/ejryan89-skill-core/scripts/reach.py", 3, "requests"),
                reaches("skills/ejryan89-skill-core/scripts/test_shared.py", 1, "deployer.paths"),
            ],
            self.run_policy(
                skill_core_import_problems,
                {
                    "deployer/__init__.py": self.HEADER + self.STATEMENT,
                    "deployer/plan.py": "import yaml\nimport tomllib\n\nimport shared\n\nfrom . import paths\n",
                    "skills/ejryan89-skill-core/scripts/reach.py": (
                        "from deployer import paths\nimport tools.thing\nimport requests\n"
                    ),
                    "skills/ejryan89-skill-core/scripts/test_shared.py": "import deployer.paths\nimport shared\n",
                    # A suite may import what it tests with; only the direction rule holds it.
                    "skills/ejryan89-skill-core/scripts/test_other.py": "import unittest\nimport shared\nimport "
                    "harness\n",
                },
            ),
        )

    def test_a_module_imported_by_name_is_held_as_an_import_statement_is(self) -> None:
        unread = (
            "deployer/dynamic.py:5 imports a module by a name it cannot read; import it by a statement or one string "
            f"literal; see {self.DOC}"
        )
        self.assertEqual(
            [
                f"deployer/dynamic.py:2 imports yaml, which is neither the standard library, the deployer, nor "
                f"ejryan89-skill-core; see {self.DOC}",
                f"deployer/dynamic.py:3 imports requests, which is neither the standard library, the deployer, nor "
                f"ejryan89-skill-core; see {self.DOC}",
                unread,
            ],
            self.run_policy(
                skill_core_import_problems,
                {
                    "deployer/__init__.py": self.HEADER + self.STATEMENT,
                    "deployer/dynamic.py": "import importlib\nyaml = importlib.import_module('yaml')\n"
                    "requests = __import__('requests')\njson = importlib.import_module('json')\n"
                    "chosen = importlib.import_module(NAME)\n",
                },
            ),
        )

    def test_a_deployer_package_that_does_not_parse_is_reported_and_states_no_path(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, {**self.CORE, "deployer/__init__.py": "def broken(:\n"})
            with self.assertRaises(UnreadablePython) as raised:
                parse_python(root / "deployer" / "__init__.py")
            self.assertEqual(
                [
                    f"deployer/__init__.py {raised.exception}",
                    "deployer/__init__.py does not put skills/ejryan89-skill-core/scripts first on sys.path, located "
                    f"from its own file; see {self.DOC}",
                ],
                skill_core_import_problems(root),
            )

    def test_a_deployer_without_its_package_file_states_no_path_and_is_not_read(self) -> None:
        self.assertEqual(
            [
                "deployer/__init__.py does not put skills/ejryan89-skill-core/scripts first on sys.path, located from "
                f"its own file; see {self.DOC}"
            ],
            self.run_policy(skill_core_import_problems, {"deployer/plan.py": "import json\n"}),
        )

    def test_a_shipped_skill_script_imports_only_what_a_deployment_holds(self) -> None:
        def foreign(line: int, module: str) -> str:
            return (
                f"skills/demo/scripts/run.py:{line} imports {module}, which is neither the standard library, "
                f"ejryan89-skill-core, the skill's own scripts, nor a skill its skill_deps reach; see {self.DOC}"
            )

        self.assertEqual(
            [
                foreign(1, "requests"),
                foreign(6, "lonely"),
                foreign(8, "yaml"),
            ],
            self.run_policy(
                skill_script_import_problems,
                {
                    "deploy-meta/demo.json": '{"skill_deps": ["ejryan89-skill-core", "middle"]}',
                    "deploy-meta/middle.json": '{"skill_deps": ["deep"]}',
                    "skills/ejryan89-skill-core/SKILL.md": "",
                    "skills/demo/SKILL.md": "",
                    "skills/middle/SKILL.md": "",
                    "skills/deep/SKILL.md": "",
                    "skills/other/SKILL.md": "",
                    "skills/middle/scripts/middling.py": "",
                    "skills/deep/scripts/deepest.py": "",
                    "skills/other/scripts/lonely.py": "",
                    "skills/demo/scripts/helper.py": "",
                    "skills/demo/scripts/run.py": "import requests\nimport json\nimport shared\nimport helper\n"
                    "import middling, deepest\nimport lonely\nimport importlib\nimportlib.import_module('yaml')\n",
                    # A suite may import what it tests with.
                    "skills/demo/scripts/test_run.py": "import harness\n",
                },
            ),
        )


@pytest.mark.parametrize(
    "statement",
    [
        pytest.param("", id="no statement"),
        pytest.param(
            'sys.path.insert(0, str(Path(SOURCE) / "skills" / "ejryan89-skill-core" / "scripts"))\n',
            id="located from the configured source",
        ),
        pytest.param(SkillCoreHomePolicy.STATEMENT.replace("insert(0,", "insert(1,"), id="not first"),
        pytest.param(SkillCoreHomePolicy.STATEMENT.replace("insert(0, ", "append("), id="appended"),
        pytest.param("def later() -> None:\n    " + SkillCoreHomePolicy.STATEMENT, id="inside a function"),
    ],
)
def test_the_deployer_states_the_path_first_and_relative_to_itself(tmp_path: Path, statement: str) -> None:
    expected = [
        "deployer/__init__.py does not put skills/ejryan89-skill-core/scripts first on sys.path, located from its own "
        f"file; see {SkillCoreHomePolicy.DOC}"
    ]
    write_fixture_tree(
        tmp_path, {**SkillCoreHomePolicy.CORE, "deployer/__init__.py": SkillCoreHomePolicy.HEADER + statement}
    )
    assert expected == skill_core_import_problems(tmp_path)


CONTAINMENT_SOURCE = """import ntpath
import os
import os.path as osp
import posixpath
from os.path import commonpath
from pathlib import Path
from posixpath import commonprefix as common

from path_containment import posix_within, within

try:
    import genericpath
except ImportError:
    genericpath = None

SEPARATOR = "/"
join = os.path.join
PROBES = ("".startswith(SEPARATOR + "/ "), "".startswith(SEPARATOR + "/X"))


def hand_written(path: Path, root: Path, name: str, top: str) -> list[bool]:
    return [
        path.is_relative_to(root),
        os.path.commonpath([path, root]) == root,
        osp.commonprefix([str(path), str(root)]) == str(root),
        commonpath([path, root]) == root,
        name.startswith(f"{top}/"),
        name.startswith(top + "/"),
        str(path).startswith(str(root) + os.sep),
        path.parts[: len(root.parts)] == root.parts,
    ]


def widened(name: str, top: str, other: str, path: str, root: str, *rest: str) -> list[bool]:
    prefix = top + "/"
    added = top
    added += os.sep
    prefixes = (top + "/", other + "/")
    relative = os.path.relpath(path, root)
    return [
        ntpath.commonpath([path, root]) == root,
        posixpath.commonpath([path, root]) == root,
        common([path, root]) == root,
        genericpath.commonprefix([path, root]) == root,
        name.startswith(prefix),
        name.startswith((top + "/", other + "/")),
        name.startswith(prefixes),
        name.startswith("{}/".format(top)),
        name.startswith("%s/" % top),
        name.startswith(os.path.join(top, "")),
        name.startswith(added),
        name.startswith(f"{top}{os.sep}"),
        name.startswith(top + SEPARATOR),
        name.startswith("%s%s" % (top, os.sep)),
        name.startswith("{}{}".format(top, os.sep)),
        name.startswith(str.format("{}/", top)),
        name.startswith("".join([top, "/"])),
        name.startswith(os.sep.join([top, ""])),
        str.startswith(name, top + "/"),
        name.startswith(join(top, "sub/")),
        name.startswith(os.path.join(top, *rest, "")),
        name.startswith(top + os.path.altsep),
        name.startswith(top + "\\\\"),
        name.startswith(held := top + "/"),
        name.startswith(top + (tail := "/")),
        name.startswith(prefix),
        relative.startswith(".."),
        relative == os.pardir,
        posixpath.relpath(path, root).startswith(os.pardir + os.sep),
        ".." in Path(relative).parts,
    ]


def further(path: Path, root: Path, name: str, top: str) -> list[object]:
    import fnmatch
    import re

    size = len(root.parts)
    stripped = name.removeprefix(top + "/")
    checker = lambda name, folder=top + "/": name.startswith(folder)  # noqa: E731
    return [
        Path(root) in Path(path).parents,
        root not in [path, *path.parents],
        {root}.isdisjoint(path.parents),
        {root} & set(path.parents),
        name.removeprefix(top + os.sep) != name,
        stripped != name,
        name[: len(top + "/")] == top + "/",
        name.startswith(top) and name[len(top)] in "/\\\\",
        name[len(top) :].startswith("\\\\"),
        path.parts[:size] == root.parts,
        name.find(top + os.sep) == 0,
        name.index(top + "/"),
        re.match(re.escape(top + os.sep), name),
        re.search(pattern=f"^{top}/", string=name),
        fnmatch.fnmatch(name, top + "/*"),
        fnmatch.filter([name], pat=f"{top}/**"),
        name.startswith(prefix_of(top)),
    ]


class Holder:
    def __init__(self, top: str) -> None:
        self.prefix = top + os.sep
        self.grown = top
        self.grown += "/"

    def inside(self, name: str) -> bool:
        return name.startswith(self.prefix)

    def extended(self, name: str) -> bool:
        return name.startswith(self.grown)


def prefix_of(top: str) -> str:
    return top + "/"


def defaulted(name: str, folder: str = os.getcwd() + os.sep) -> bool:
    return name.startswith(folder)


def defaulted_by_keyword(name: str, *, folder: str = f"{os.getcwd()}/") -> bool:
    return name.startswith(folder)


class Annotated:
    def __init__(self, top: str) -> None:
        self.marked: str = top + "/"

    def inside(self, name: str) -> bool:
        return name.startswith(self.marked)

    def suffixed(self, name: str, top: str) -> bool:
        self.suffix = "/"
        return name.startswith(top + self.suffix)


def further_conforms(path: Path, root: Path, name: str, top: str, words: list[str], segment: str) -> list[object]:
    import fnmatch
    import re

    size = 3
    index = 0
    index += len(top)
    kept = name.removeprefix(top + "/")
    unknown = name.removeprefix(top)
    unknown += "/"
    return [
        root in path.parts,
        [folder for folder in path.parents],
        {root}.isdisjoint(path.parts),
        {root} & set(path.parts),
        {root} | set(path.parents),
        name.removeprefix(top) != name,
        kept,
        unknown != name,
        words[: len(top)] == words,
        words[1 : len(top)] == top + "/",
        path.parts[:size] == root.parts,
        segment[index] == "\\\\",
        name[len(top)] == "-",
        name[len(top) :].startswith("-"),
        name[1:].startswith("/"),
        name.find(top) == 0,
        re.match(re.escape(top), name),
        re.match(r"^skills/", name),
        re.sub(top + "/", "", name),
        re.match(),
        fnmatch.fnmatch(name, top + "*"),
        fnmatch.fnmatch(name, "skills/*"),
        name.startswith(outer(top)),
        name.startswith(str(top)),
        name.startswith(path.never_assigned),
        name.startswith(top.upper()),
        name.startswith(plain(name)),
        name.startswith(top + "/*"),
    ]


def outer(top: str) -> str:
    def inner() -> str:
        return top + "/"

    return top


def plain(name: str, folder: str = "skills") -> str:
    return folder


def conforms(path: Path, root: Path, name: str, top: str, other: str, *rest: str) -> list[bool]:
    first = top
    second = first
    first = second
    looped = top + back
    back = looped
    added = top
    label = top
    label += "-"
    fixed = "skills/"
    relative = os.path.relpath(path, root)
    return [
        within(path, root),
        posix_within(name, top),
        name.startswith(top),
        name.startswith("prefix-"),
        name.startswith(("./", "../")),
        name.startswith(fixed),
        name.startswith(top + "-"),
        name.startswith(label),
        name.startswith(added),
        name.startswith((top, other)),
        name.startswith("{}-".format(top)),
        name.startswith("%s-" % top),
        name.startswith(os.path.join(top, "x")),
        name.startswith(os.path.join(top, "sub/", "x")),
        name.startswith(os.path.join()),
        name.startswith(", ".join([top, other])),
        relative == "docs",
        relative.startswith("docs"),
        ".." in name.split("/"),
        name.startswith(*rest),
        name.startswith("%s%s" % (top, other)),
        name.startswith("%s%s%s" % (top, os.sep, other)),
        name.startswith("%s" % ()),
        name.startswith("%s/%s" % (top, *rest)),
        name.startswith(f""),
        name.startswith(f"{top}/{other}"),
        name.startswith("{}{}".format(top, other)),
        name.startswith("{}{}{}".format(top, os.sep, other)),
        name.startswith(str.format("{}")),
        name.startswith(str.format()),
        name.startswith(str.format("{}{}", os.sep, other)),
        name.startswith(top.format(other)),
        name.startswith(make_prefix(top)),
        name.startswith(os.sep.join([top, "x"])),
        name.startswith("".join([top, *rest])),
        name.startswith("".join([top, "/", other])),
        name.startswith("".join([])),
        name.startswith("".join(rest)),
        name.startswith(first),
        name.startswith(looped),
    ]


PREFIXES = ("skills" + "/", ".claude/skills" + "/")


def iterated(name: str, top: str, other: str) -> list[bool]:
    prefixes = (top + "/", other + "/")
    found = []
    for prefix in prefixes:
        found.append(name.startswith(prefix))
    return [
        *found,
        any(name.startswith(item) for item in prefixes),
        any(name.startswith(item) for item in PREFIXES),
        any(name.startswith(item) for item in prefixes_of(top)),
    ]


def prefixes_of(top: str) -> list[str]:
    return [top + "/"]


def limits(path: Path, root: Path, name: str, top: str, words: list[str]) -> list[object]:
    import fnmatch
    import re

    try:
        relative = path.relative_to(root)
    except ValueError:
        relative = None
    lambda_prefix = lambda folder: folder + "/"  # noqa: E731
    words[0] += "/"  # Not read: an item changed in place.
    return [
        relative,  # The caught relative_to's result.
        getattr(os.path, "commonpath")([path, root]) == root,  # Not read: a function named by a string.
        getattr(path, "is_relative_to")(root),  # Not read: a method named by a string.
        os.path.dirname(name) == top,  # Not read: a direct child, not a tree.
        name.rfind(top + "/") == 0,  # Not read: rfind.
        name.partition(top + "/")[0] == "",  # Not read: partition.
        name.split(top + "/")[0] == "",  # Not read: split.
        name.startswith(lambda_prefix(top)),  # Not read: a lambda's prefix.
        fnmatch.fnmatch(name, top + "/*.py"),  # Not read: more than wildcards after the separator.
        any(name.startswith(item) for item in words),  # Not read: the item changed in place above.
        any(name.startswith(item) for item in ("skills", top)),  # Plain prefixes, no separator.
        [name.startswith(folder) for folder in path.parents],  # A parent as a plain prefix.
        name.startswith(top + "/ "),  # Text after the separator.
        name.startswith(top + "/X"),  # Text after the separator.
        re.match(top + "/ ", name),  # Text after the separator.
        re.match(top + "/X", name),  # Text after the separator.
        fnmatch.fnmatch(name, top + "/X"),  # Text, not a wildcard, after the separator.
        name.startswith(str.format("{}{}{}", top, os.sep, top)),  # The last field is top.
        name.startswith("".join(words, [top, "/"])),  # A join reads its first argument alone.
        prefixes_of(pattern=top + "/"),  # No pattern function; a keyword named pattern alone.
    ]


def more(path: Path, root: Path, name: str, top: str, other: str, *rest: str) -> list[object]:
    import fnmatch
    import re

    grown = ""
    grown += "/"
    prefixes = []
    prefixes += [top + "/"]
    return [
        {root}.issubset(path.parents),
        {root}.issuperset(path.parents),
        {root}.intersection(path.parents),
        path.parents.count(root),
        path.parents.index(root),
        path.parents.__contains__(root),
        re.fullmatch(top + "/", name),
        re.compile(top + os.sep),
        re.search(top + "/", name),
        fnmatch.fnmatchcase(name, top + "/*"),
        fnmatch.translate(top + "/*"),
        fnmatch.filter([name], top + "/*"),
        name.startswith(top + grown),
        any(name.startswith(item) for item in prefixes),
        name.startswith(top + os.path.join(other, "")),
        name.startswith(str.format("{}", os.sep)),
        name.startswith(tuple(PREFIXES)),
        name.startswith(tuple(prefixes)),
        name.startswith(frozenset(item for item in PREFIXES)),
        name.startswith(tuple({top + "/"})),
        name.startswith("{0}{1}".format(top, os.sep)),
        name.startswith("{}{sep}".format(top, sep=os.sep)),
        name.startswith(str.format("{1}", top, os.sep)),
        name.startswith(top + "/" if top else other),
        name.startswith(top and top + "/"),
        name.startswith(list(PREFIXES)),
        name.startswith(set(PREFIXES)),
        name.startswith(sorted(PREFIXES)),
        name.startswith(tuple([item for item in PREFIXES])),
        name.startswith(tuple({item for item in PREFIXES})),
        name.startswith("{0}".format(os.sep, *rest)),
        name.startswith(other if top else top + "/"),
        name.startswith("{0}{1}".format(os.sep, top)),  # The last field is top.
        name.startswith("{sep}{}".format(top, sep=os.sep)),  # The last field is top.
        name.startswith("{}/{0.name}".format(top)),  # Not read: a field's attribute.
        name.startswith("{!r}".format(os.sep)),  # A conversion quotes the separator.
        name.startswith("{}{}".format(*rest, os.sep)),  # Not read: a position an unpacking moves.
        name.startswith("{x}".format(**rest)),  # Not read: a keyword an unpacking gives.
        name.startswith("{".format(top)),  # A template that does not parse.
        name.startswith("{}x".format(os.sep)),  # Text after the last field.
        name.startswith(tuple(top)),  # A tuple of a plain name's characters.
        name.startswith(tuple()),  # An empty tuple.
        name.startswith(sorted(item.name for item in path.parents)),  # Plain names, no separator.
        name.startswith(tuple(top, PREFIXES)),  # A collection is made of its first argument alone.
        name.startswith("{1}".format(os.sep)),  # No argument fills the field.
        name.startswith("%(top)s%(sep)s" % {"top": top, "sep": os.sep}),
        any(parent == root for parent in path.parents),
    ]


def caught_forms(path: Path, root: Path, walked: Path) -> list[object]:
    import contextlib

    found: list[object] = []
    try:
        found.append(path.relative_to(root))
    except (OSError, ValueError):
        found.append(None)
    try:
        path.relative_to(root)
    except Exception:
        found.append(None)
    try:
        path.relative_to(root)
    except BaseException:
        found.append(None)
    try:
        path.relative_to(root)
    except:  # noqa: E722
        found.append(None)
    with contextlib.suppress(ValueError):
        found.append(path.relative_to(root))
    with contextlib.suppress(OSError, Exception):
        found.append(path.relative_to(root))
    found.append(path.relative_to(root, walk_up=True).parts[0] == "..")
    found.append(str(path.relative_to(root, walk_up=True)).startswith(".."))
    walked = path.relative_to(root, walk_up=True)
    found.append(".." in walked.parts)
    try:
        found.append(path.relative_to(root))
    except OSError:  # Not read: the ValueError escapes.
        found.append(None)
    with contextlib.suppress(OSError):  # Not read: the ValueError escapes.
        found.append(path.relative_to(root))
    try:
        later = lambda: path.relative_to(root)  # noqa: E731 - Not read: it runs outside the handler.
    except ValueError:
        later = None
    found.append(later)
    found.append(path.relative_to(root, walk_up=False).parts[0] == "..")  # Not read: no walk up.
    found.append(path.relative_to(root, walk_up=True))  # Not read: no parent segment checked.
    return found


def matched_forms(path: Path, root: Path, name: str, top: str, fields: dict[str, str]) -> list[object]:
    import contextlib
    import fnmatch
    import re

    pattern = top + "/" + "**"
    tail = "*"
    named = {"top": top, "sep": os.sep}
    ancestors = path.parents
    caught = (OSError, ValueError)
    kept = (OSError,)
    line = re.compile("x")
    found: list[object] = [
        path.full_match(f"{top}/**"),
        path.match(top + "/*"),
        Path.full_match(path, pattern),
        path.full_match(pattern=f"{top}{os.sep}" + tail),
        path.match(path_pattern="%s/**" % top),
        path.full_match("{}/*".format(top)),
        path.full_match(f"{top}{os.sep}**"),
        name.startswith(("{}" + "{}").format(top, os.sep)),
        name.startswith("%(top)s%(sep)s" % named),
        name.startswith(("%(top)s" + "%(sep)s") % {"top": top, "sep": os.sep}),
        name.startswith("%(top)s%(sep)s" % dict(top=top, sep="/")),
        name.startswith("%(top)s%(sep)s" % fields_of(top)),
        name.startswith("%(top)s%(sep)s" % {**fields, "sep": os.sep}),
        all(parent != root for parent in [path, *path.parents]),
        [root == parent for parent in ancestors],
        [upper == path for upper in (path, *root.parents)],
        path.full_match("%(top)s%(sep)s*" % {"top": top, "sep": os.sep}),
        path.full_match("%s%s*" % (top, os.sep)),
        fnmatch.fnmatch(name, "{}{}*".format(top, os.sep)),
        path.full_match(top + "/*.py"),  # Text after the wildcard.
        path.match(top),  # No separator.
        path.full_match("skills/**"),  # A literal alone.
        name.startswith("%(top)s%(sep)s" % fields),  # A mapping nothing in the module fills.
        name.startswith("%(sep)s%(top)s" % named),  # The last field is top.
        name.startswith("%(top)s%(sep)r" % named),  # A conversion quotes the separator.
        name.startswith("%%(sep)s" % named),  # A doubled % makes the field literal text.
        name.startswith("%(top)s%(sep)s" % {"sep": os.sep, **fields}),  # An unpacking after the key may replace it.
        any(parent.name == top for parent in path.parents),  # A parent's name, not the parent.
        any(part == top for part in path.parts),  # Parts, not parents.
        any(parent < root for parent in path.parents),  # An ordering, not ==.
        [folder == path for folder in (path, *path.parents)],  # The path itself, never among its own parents.
        line.match(name + "/"),  # A compiled regular expression, not a path.
        re.compile("x").match(name + "/"),  # A compiled regular expression, not a path.
        re.match("x", name + "/"),  # The text, not the pattern.
    ]
    for parent in path.parents:
        if parent == root:
            found.append(parent)
    for index, above in enumerate(path.parents):
        if above == root:  # Not read: a target unpacked from what the loop takes.
            found.append(index)
    try:
        found.append(path.relative_to(root))
    except caught:
        found.append(None)
    with contextlib.suppress(*caught):
        found.append(path.relative_to(root))
    try:
        found.append(path.relative_to(root))
    except kept:  # The ValueError escapes.
        found.append(None)
    return found


def wider_forms(path: Path, root: Path, name: str, top: str) -> list[object]:
    import fnmatch

    from path_keys import path_key
    from worktrees import same_path

    current = path
    while current != root:
        if current.parent == current:  # The climbing name compared with its own parent, its anchor.
            break
        current = current.parent
    above = path
    while not same_path(above, root):
        above = above.parent
    found: list[object] = [
        any(same_path(each, root) for each in (path, *path.parents)),
        any(path_key(parent) == path_key(root) for parent in path.parents),
        any(str(parent) == str(root) for parent in path.parents),
        any(parent.resolve() == root for parent in path.parents),
        any(parent.samefile(root) for parent in path.parents),
        any(os.path.samefile(parent, root) for parent in path.parents),
        any(os.fspath(parent.absolute()) != os.fspath(root) for parent in path.parents),
        fnmatch.fnmatch(name, os.path.join(top, "*")),
        fnmatch.fnmatch(name, posixpath.join(top, "**")),
        fnmatch.fnmatch(name, ntpath.join(top, "*")),
        fnmatch.fnmatch(name, "/".join([top, "*"])),
        path.match(os.path.join(top, "**")),
        any(str(parent.name) == top for parent in path.parents),  # A parent's name, not the parent.
        any(len(parent.parts) == 2 for parent in path.parents),  # A count of a parent's parts, not the parent.
        any(same_path(each, path) for each in (path, *path.parents)),  # The path itself, never among its parents.
        any(str(each) == str(path) for each in (path, *path.parents)),  # The path itself, never among its parents.
        same_path(path, root),  # The path, not one of its parents.
        name.startswith(os.path.join(top, "*")),  # A startswith reads `*` as text.
        fnmatch.fnmatch(name, os.path.join(top, "*.py")),  # Text after the wildcard.
        fnmatch.fnmatch(name, os.path.join("*")),  # No folder before the wildcards.
        fnmatch.fnmatch(name, "/".join(["**"])),  # No folder before the wildcards.
    ]
    below = path
    while below.name != top:  # A climb compared by its name, not the path.
        below = below.parent
    return found


async def climbs(path: Path, root: Path, top: str, steps: list[int]) -> None:
    from dotnet_solution import same_path

    cur = path
    while (cur := cur.parent) != root:
        pass
    named = path
    while (named := named.parent).name != top:  # The step's name, not the step.
        pass
    walked = path
    for _ in steps:
        walked = walked.parent
        if walked == root:
            break
    typed = path
    while typed != root:
        typed: Path = typed.parent
    stepped = path
    async for _ in ticks():
        stepped = stepped.parent
        if stepped == root:
            break
    keyed = path
    while same_path(keyed) != same_path(root):
        keyed = keyed.parent
    kept = path
    while kept.name != top:

        def step(node: Path) -> bool:
            node = node.parent
            return node == root  # A function the loop defines runs apart from it.

        lifted = lambda node: (node := node.parent) == root  # noqa: E731 - A lambda runs apart from the loop.
        kept = kept.parent if step(kept) or lifted(kept) else kept
    upper = path
    while not upper.samefile(root):
        upper = upper.parent
    higher = path
    while not same_path(root, higher):
        higher = higher.parent


def walks_up(path: Path, root: Path, top: str) -> list[object]:
    from dotnet_solution import same_path
    from folders_up import folders_up

    walk = folders_up(path, root)
    ups = list(folders_up(path))
    found: list[object] = [
        any(same_path(folder) == same_path(root) for folder in folders_up(path)),
        [folder == root for folder in folders_up(path, root)],
        any(str(each) != str(root) for each in walk),
        any(same_path(each, root) for each in folders_up(start=path)),
        root in folders_up(path),
        {root} & set(folders_up(path)),
        list(folders_up(path)).count(root),
        any(folder == path for folder in folders_up(stop=root)),  # A walk whose start cannot be told.
        any(folder == path for folder in folders_up(path)),  # The walk's start, which it gives first.
        any(same_path(folder) == same_path(path) for folder in folders_up(path, root)),  # The start, in another form.
        any(folder.name == top for folder in folders_up(path)),  # A folder's name, not the folder.
        [folder for folder in folders_up(path, root)],  # A walk compared with nothing.
        root in ups,  # A walk's folders held under a name before `in` searches them, a stated limit.
    ]
    for above in folders_up(path):
        if above == root:
            break
    return found


def fields_of(top: str) -> dict[str, str]:
    return {"top": top, "sep": "/"}


def told_apart(name: str, top: str) -> bool:
    return name.startswith(top + "/")


CONTAINMENT_ALLOWED = {"told_apart": "a reason", "stale": "a reason"}
"""


def test_containment_policy_refuses_a_containment_test_outside_path_containment(tmp_path: Path) -> None:
    write_fixture_tree(
        tmp_path,
        {
            "skills/alpha/scripts/alpha.py": CONTAINMENT_SOURCE,
            # A suite tests the refusals with the forms it refuses, and the module holds the one test.
            "skills/alpha/scripts/test_alpha.py": CONTAINMENT_SOURCE,
            "skills/ejryan89-skill-core/scripts/path_containment.py": CONTAINMENT_SOURCE,
            "tools/broken.py": "CONTAINMENT_ALLOWED = {'scope': ''}\n",
        },
    )
    remedy = (
        "; call ejryan89-skill-core's path_containment, the one containment test, or state why in CONTAINMENT_ALLOWED"
    )
    alpha = "skills/alpha/scripts/alpha.py"
    prefix = "a startswith of a folder and its separator"
    relpath = "a relpath checked for a parent segment"
    folder = "a folder and its separator"
    parents = "a search of a path's parents"
    caught = "a relative_to whose ValueError is caught"
    found = containment_problems(tmp_path, sorted(tmp_path.rglob("*.py")))
    assert found == [
        f"{alpha}:23 tests containment with is_relative_to{remedy}",
        f"{alpha}:24 tests containment with commonpath{remedy}",
        f"{alpha}:25 tests containment with commonprefix{remedy}",
        f"{alpha}:26 tests containment with commonpath{remedy}",
        *(f"{alpha}:{line} tests containment with {prefix}{remedy}" for line in (27, 28, 29)),
        f"{alpha}:30 tests containment with a comparison of a path's leading parts{remedy}",
        f"{alpha}:41 tests containment with commonpath{remedy}",
        f"{alpha}:42 tests containment with commonpath{remedy}",
        f"{alpha}:43 tests containment with commonprefix{remedy}",
        f"{alpha}:44 tests containment with commonprefix{remedy}",
        *(f"{alpha}:{line} tests containment with {prefix}{remedy}" for line in range(45, 67)),
        *(f"{alpha}:{line} tests containment with {relpath}{remedy}" for line in range(67, 71)),
        f"{alpha}:80 tests containment with {prefix}{remedy}",
        *(f"{alpha}:{line} tests containment with {parents}{remedy}" for line in range(82, 86)),
        *(f"{alpha}:{line} tests containment with a removeprefix of {folder}{remedy}" for line in (86, 87)),
        f"{alpha}:88 tests containment with a comparison of a leading slice{remedy}",
        *(f"{alpha}:{line} tests containment with a check for a separator after a prefix{remedy}" for line in (89, 90)),
        f"{alpha}:91 tests containment with a comparison of a path's leading parts{remedy}",
        *(f"{alpha}:{line} tests containment with a search for {folder}{remedy}" for line in (92, 93)),
        *(f"{alpha}:{line} tests containment with a regular expression of {folder}{remedy}" for line in (94, 95)),
        *(f"{alpha}:{line} tests containment with a glob of {folder}{remedy}" for line in (96, 97)),
        *(
            f"{alpha}:{line} tests containment with {prefix}{remedy}"
            for line in (98, 109, 112, 120, 124, 132, 136, 254, 257, 258, 259)
        ),
        f"{alpha}:271 tests containment with {caught}{remedy}",
        *(f"{alpha}:{line} tests containment with {parents}{remedy}" for line in range(310, 316)),
        *(
            f"{alpha}:{line} tests containment with a regular expression of {folder}{remedy}"
            for line in (316, 317, 318)
        ),
        *(f"{alpha}:{line} tests containment with a glob of {folder}{remedy}" for line in (319, 320, 321)),
        *(f"{alpha}:{line} tests containment with {prefix}{remedy}" for line in (*range(322, 342), 355)),
        f"{alpha}:356 tests containment with {parents}{remedy}",
        *(f"{alpha}:{line} tests containment with {caught}{remedy}" for line in (364, 368, 372, 376, 380, 382)),
        *(f"{alpha}:{line} tests containment with {relpath}{remedy}" for line in (384, 385, 387)),
        *(f"{alpha}:{line} tests containment with a glob of {folder}{remedy}" for line in range(417, 424)),
        *(f"{alpha}:{line} tests containment with {prefix}{remedy}" for line in range(424, 430)),
        *(f"{alpha}:{line} tests containment with {parents}{remedy}" for line in (430, 431, 432)),
        *(f"{alpha}:{line} tests containment with a glob of {folder}{remedy}" for line in (433, 434, 435)),
        f"{alpha}:453 tests containment with {parents}{remedy}",
        *(f"{alpha}:{line} tests containment with {caught}{remedy}" for line in (458, 462)),
        *(f"{alpha}:{line} tests containment with {parents}{remedy}" for line in (478, 483, *range(486, 493))),
        *(f"{alpha}:{line} tests containment with a glob of {folder}{remedy}" for line in range(493, 498)),
        *(f"{alpha}:{line} tests containment with {parents}{remedy}" for line in (518, 526, 529, 534, 537, 549, 552)),
        *(f"{alpha}:{line} tests containment with {parents}{remedy}" for line in (*range(563, 571), 578)),
        f"{alpha}: CONTAINMENT_ALLOWED allows stale, which holds nothing it sanctions; remove the entry",
        "tools/broken.py: CONTAINMENT_ALLOWED must map each function, class, or assignment to its reason",
    ]


def test_a_name_bound_twice_to_the_next_at_each_rung_is_followed_once_per_key(tmp_path: Path) -> None:
    # Each rung binds its name twice to the next rung's, so the top name reaches the bottom one by 2**12 paths, and a
    # reader per path follows it on every one.
    rungs = "".join(f"    a{index} = a{index + 1}\n    a{index} = a{index + 1}\n" for index in reversed(range(12)))
    source = f'def check(name, top):\n    a12 = top + "/"\n{rungs}    return name.startswith(a0)\n'
    write_fixture_tree(tmp_path, {"skills/alpha/scripts/alpha.py": source})
    owners: list[str] = []
    original = duplication._ContainmentReader._owner

    def counted(reader: duplication._ContainmentReader, node: ast.Name) -> object:
        owners.append(node.id)
        return original(reader, node)

    with mock.patch.object(duplication._ContainmentReader, "_owner", counted):
        found = containment_problems(tmp_path, sorted(tmp_path.rglob("*.py")))
    assert found == [
        "skills/alpha/scripts/alpha.py:27 tests containment with a startswith of a folder and its separator; call "
        "ejryan89-skill-core's path_containment, the one containment test, or state why in CONTAINMENT_ALLOWED"
    ]
    assert len(owners) <= 4 * 13


def test_a_name_bound_to_a_sum_of_the_next_twice_reads_each_binding_once() -> None:
    # Each rung joins the next rung's text to itself, so the bottom binding is reached by 2**12 paths.
    rungs = "".join(f"a{index} = a{index + 1} + a{index + 1}\n" for index in reversed(range(12)))
    tree = parse_source('a12 = "x"\n' + rungs + "a = a0\n", "rungs.py")
    resolver = CallableResolver(tree)
    read: list[str] = []
    original = duplication._bound_text

    def counted(node: ast.Name, *rest: Any) -> str | None:
        read.append(node.id)
        return original(node, *rest)

    with mock.patch.object(duplication, "_bound_text", counted):
        assert duplication._static_text(tree.body[-1].value, resolver) == "x" * 2**12  # type: ignore[attr-defined]  # an assignment's value
    assert len(read) <= 2 * 12 + 1


def test_a_module_is_prepared_once_for_every_shared_fact(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Reading a module's names, docstrings, imports, and parents costs far more than asking one fact of them, and the
    # facts grow. The `.git` comparison asks for the parents, and the sanctioned copy is a restatement like any other.
    module = (
        'DUPLICATION_ALLOWED = {"GLOBAL_VALUE_OPTIONS": "git_client.py cannot be imported here: '
        'skills/ejryan89-skill-core/scripts/git_client.py"}\n'
        'OPTIONS = ("-c", "-C", "--git-dir")\n'
        'SUITES = "test_*.py"\n\n\n'
        'def is_marker(name):\n    """The checkout marker."""\n    return name == ".git"\n'
    )
    write_fixture_tree(tmp_path, {**SharedFactPolicy.OWNERS, "tools/plain.py": module})
    prepared: Counter[str] = Counter()

    def counting(name: str) -> Callable[[ast.Module], Any]:
        original = getattr(duplication, name)

        def counted(tree: ast.Module) -> Any:
            prepared[name] += "def is_marker(" in ast.unparse(tree)
            return original(tree)

        return counted

    for name in ("CallableResolver", "_docstring_nodes", "module_imports", "parent_nodes"):
        monkeypatch.setattr(duplication, name, counting(name))
    found = duplicated_definition_problems(tmp_path)
    assert [line.partition(", which")[0] for line in found] == [
        "tools/plain.py:3 restates SUITE_NAME_PATTERNS",
        "tools/plain.py:8 restates name_key",
    ]
    # The comparison of definitions and constants builds a resolver of its own.
    assert prepared == {"CallableResolver": 2, "_docstring_nodes": 1, "module_imports": 1, "parent_nodes": 1}


def test_a_shared_fact_is_judged_by_the_root_being_read_alone(tmp_path: Path) -> None:
    # The suites run the policy on one fixture tree after another in one process, so nothing read of a module or an
    # owner in one tree may answer for the file of the same path in the next.
    owner, module = SharedFactPolicy.SUITE_NAMES, "tools/plain.py"
    roots = {
        tmp_path / "first": ('SUITE_NAME_PATTERNS = ("test_*",)\n', 'FOUND = "test_*.py"\n'),
        tmp_path / "other module": ('SUITE_NAME_PATTERNS = ("test_*",)\n', 'FOUND = "check.py"\n'),
        tmp_path / "other owner": ('SUITE_NAME_PATTERNS = ("check*",)\n', 'FOUND = "test_*.py"\n'),
    }
    for root, (owned, read) in roots.items():
        write_fixture_tree(root, {owner: owned, module: read})
    restated = [
        f"{module}:1 restates SUITE_NAME_PATTERNS, which {owner} holds; import it from there, or sanction it in "
        f"{module} with DUPLICATION_ALLOWED"
    ]
    first, other_module, other_owner = roots
    read_in_turn = [first, other_module, other_owner, first]
    assert [duplicated_definition_problems(root) for root in read_in_turn] == [restated, [], [], restated]


def test_two_loops_that_iterate_each_other_s_names_end_and_are_read_as_before(tmp_path: Path) -> None:
    # Each loop's item test nests a new item test at each turn, so only a cut by the key, whatever the test, ends it.
    source = (
        "def check(name, top, ys):\n"
        "    for x in ys:\n"
        "        pass\n"
        "    for ys in x:\n"
        "        pass\n"
        '    folders = [top + "/"]\n'
        "    for folder in folders:\n"
        "        if name.startswith(folder):\n"
        "            return True\n"
        "    for z in ys:\n"
        "        return name.startswith(z)\n"
    )
    write_fixture_tree(tmp_path, {"skills/alpha/scripts/alpha.py": source})
    found = containment_problems(tmp_path, sorted(tmp_path.rglob("*.py")))
    assert found == [
        "skills/alpha/scripts/alpha.py:8 tests containment with a startswith of a folder and its separator; call "
        "ejryan89-skill-core's path_containment, the one containment test, or state why in CONTAINMENT_ALLOWED"
    ]


# A policy whose own filter keeps nothing of its listing says it could judge nothing, rather than passing as a clean
# listing does; the file each row lists is one its policy's filter leaves out, and None lists nothing.
@pytest.mark.parametrize(
    ("policy", "kept_out", "line"),
    [
        pytest.param(
            duplication.containment_problems,
            "tools/test_tool.py",
            "no non-test Python module under the claim roots was read, so the containment policy could not judge "
            "anything",
            id="containment",
        ),
    ],
)
def test_a_policy_whose_filter_keeps_nothing_of_its_listing_says_so(
    policy: Callable[[Path, list[Path]], list[str]], kept_out: str | None, line: str, tmp_path: Path
) -> None:
    if kept_out is not None:
        write_fixture_tree(tmp_path, {kept_out: "x = 1\n"})
    assert policy(tmp_path, [] if kept_out is None else [tmp_path / kept_out]) == [line]


# Each file a row writes is one its policy's own filter leaves out.
@pytest.mark.parametrize(
    ("policy", "left_out", "line"),
    [
        pytest.param(
            duplicated_definition_problems,
            ("tools/test_tool.py", "docs/tool.py"),
            "no module under the duplication roots was read, so the duplicated definition policy could not judge "
            "anything",
            id="duplicated definition",
        ),
        pytest.param(
            skill_core_copy_problems,
            ("skills/ejryan89-skill-core/scripts/flat_text.py", "tools/test_tool.py"),
            "no module outside ejryan89-skill-core was read, so the shared module copy policy could not judge anything",
            id="shared module copy",
        ),
        pytest.param(
            skill_script_import_problems,
            (
                "skills/ejryan89-skill-core/SKILL.md",
                "skills/ejryan89-skill-core/scripts/flat_text.py",
                "skills/alpha/SKILL.md",
                "skills/alpha/scripts/test_run.py",
            ),
            "no shipped skill's script was read, so the skill script import policy could not judge anything",
            id="skill script import",
        ),
    ],
)
def test_a_policy_that_walks_the_repository_and_keeps_none_of_its_files_says_so(
    policy: Callable[[Path], list[str]], left_out: tuple[str, ...], line: str, tmp_path: Path
) -> None:
    write_fixture_tree(tmp_path, dict.fromkeys(left_out, "x = 1\n"))
    assert policy(tmp_path) == [line]
