"""Fixture tests for tests/validation/upgrade_notes.py.

Each policy fails on a violating input and passes on a conforming one.
"""

from __future__ import annotations

import contextlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import ClassVar, override
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import executable_locator
import git_client
import upgrade_notes
from release_levels import versioning_levels
from upgrade_notes import (
    Snapshot,
    changed_contract_items,
    contract_list_problems,
    contract_value_problems,
    upgrade_notes_problems,
)
from validation_support import write_fixture_tree

from tests import run_validation
from tools import release_notes


@contextlib.contextmanager
def git_not_on_path() -> Iterator[None]:
    """PATH names a folder that does not exist and no link folder is searched, so the real locator finds no git and
    the real client raises its own failure."""
    nowhere = str(Path(__file__).resolve().parent / "no git here")
    with mock.patch.dict(os.environ, {"PATH": nowhere}), mock.patch.object(executable_locator, "link_folders", list):
        yield


def timed_out(command: list[str], timeout: float) -> git_client.GitResult:
    """The real runner's failure when git does not finish within the client's time limit."""
    raise git_client.GitError(f"{' '.join(command)} did not finish within {timeout:g} seconds", kind="timeout")


def snapshot(files: Mapping[str, str]) -> Snapshot:
    return Snapshot(frozenset(files), lambda name: files[name])


def changed(module: str, before: str, after: str) -> list[str]:
    return [item for item, _ in changed_contract_items(snapshot({module: before}), snapshot({module: after}))]


class ContractValueReaders(unittest.TestCase):
    """Each contract value is read however it is written, so a raised floor or a new manifest version is named."""

    def test_required_variables_of_any_shape_compare_and_a_change_is_named(self) -> None:
        metadata = "deploy-meta/alpha.json"
        for before, after in (
            ('{"required_vars": ["ALPHA", 1]}', '{"required_vars": ["ALPHA", 2]}'),
            ('{"required_vars": ["ALPHA", {"a": 1}]}', '{"required_vars": ["ALPHA"]}'),
            ('{"required_vars": ["ALPHA"]}', "[" * 100_000 + "]" * 100_000),
            ('{"required_vars": ["ALPHA"]}', '["ALPHA"]'),
        ):
            with self.subTest(before=before, after=after[:20]):
                self.assertEqual([metadata], changed(metadata, before, after))
        # A list of names compares in any order, a mixed one as it is.
        self.assertEqual([], changed(metadata, '{"required_vars": ["B", "A"]}', '{"required_vars": ["A", "B"]}'))
        self.assertEqual([], changed(metadata, '{"required_vars": ["A", 1]}', '{"required_vars": ["A", 1]}'))
        # A null list is none, as the deployer's loader reads it, and as an absent or empty one is.
        self.assertEqual([], changed(metadata, '{"required_vars": null}', "{}"))
        self.assertEqual([], changed(metadata, '{"required_vars": null}', '{"required_vars": []}'))
        self.assertEqual([metadata], changed(metadata, '{"required_vars": null}', '{"required_vars": ["A"]}'))

    def test_a_floor_written_another_way_with_the_same_value_is_no_change(self) -> None:
        self.assertEqual(
            [],
            changed(
                "deployer/tools.py",
                'T = Tool("gh", "gh", locate, minimum=(2, 48, 0))\n',
                '# The tools.\nGH = (2, 48, 0)\nT = Tool(name="gh", label="gh", locate=locate, minimum=GH)\n',
            ),
        )
        # A provider's name or floor moved into a constant inside the dict is the same floor.
        self.assertEqual(
            [],
            changed(
                "deployer/tools.py",
                'T = Tool("pdftotext", "pdftotext", locate, provider_minimum={"xpdf": (4, 6)})\n',
                'X = "xpdf"\nXPDF = (4, 6)\nT = Tool("pdftotext", "pdftotext", locate, provider_minimum={X: XPDF})\n',
            ),
        )


TOOL = "@dataclass\nclass Tool:\n    name: str\n    label: str\n    locate: object\n    version_arguments: tuple\n"


@pytest.mark.parametrize(
    ("module", "before", "after"),
    [
        pytest.param(
            "deployer/tools.py",
            f'{TOOL}    minimum: tuple = ()\nT = Tool("gh", "gh", locate, ("--version",), (2, 48, 0))\n',
            f'{TOOL}    minimum: tuple = ()\nT = Tool("gh", "gh", locate, ("--version",), (2, 49, 0))\n',
            id="a floor by position",
        ),
        pytest.param(
            "deployer/tools.py",
            'T = Tool(name="gh", label="gh", locate=locate, minimum=(2, 48, 0))\n',
            'T = Tool(name="gh", label="gh", locate=locate, minimum=(2, 49, 0))\n',
            id="every argument by keyword",
        ),
        pytest.param(
            "deployer/tools.py",
            'GH = (2, 48, 0)\nT = Tool("gh", "gh", locate, minimum=GH)\n',
            'GH = (2, 49, 0)\nT = Tool("gh", "gh", locate, minimum=GH)\n',
            id="a floor in a constant",
        ),
        pytest.param(
            "deployer/tools.py",
            "MINIMUM_PYTHON: tuple[int, ...] = (3, 11, 4)\n",
            "MINIMUM_PYTHON: tuple[int, ...] = (3, 12, 0)\n",
            id="an annotated floor",
        ),
        pytest.param(
            "deployer/tools.py",
            'XPDF = (4, 6)\nT = Tool("pdftotext", "pdftotext", locate, provider_minimum={"xpdf": XPDF})\n',
            'XPDF = (4, 7)\nT = Tool("pdftotext", "pdftotext", locate, provider_minimum={"xpdf": XPDF})\n',
            id="a provider's floor raised in a constant inside the dict",
        ),
        # The control: a floor by keyword, as the check always read one.
        pytest.param(
            "deployer/tools.py",
            'T = Tool("gh", "gh", locate, minimum=(2, 48, 0))\n',
            'T = Tool("gh", "gh", locate, minimum=(2, 49, 0))\n',
            id="a floor by keyword",
        ),
        pytest.param(
            "deployer/manifest.py",
            "MANIFEST_VERSION: int = 8\n",
            "MANIFEST_VERSION: int = 9\n",
            id="an annotated manifest version",
        ),
        pytest.param(
            "deployer/manifest.py",
            "if True:\n    MANIFEST_VERSION = 8\n",
            "if True:\n    MANIFEST_VERSION = 9\n",
            id="a nested manifest version",
        ),
        pytest.param(
            "deployer/manifest.py", "MANIFEST_VERSION = 8\n", "MANIFEST_VERSION = 9\n", id="a manifest version"
        ),
    ],
)
def test_a_floor_by_position_by_keyword_or_in_a_constant_and_an_annotated_or_nested_version_are_read(
    module: str, before: str, after: str
) -> None:
    assert [module] == changed(module, before, after)


SKILL_CORE = "skills/ejryan89-skill-core/scripts"
GH_TOOL = 'T = Tool("gh", "gh", find, minimum={floor})\n'
SCHEMA = "skills/ejryan89-code-review-core/references/record.schema.json"


def changed_trees(before: Mapping[str, str], after: Mapping[str, str]) -> list[str]:
    return [item for item, _ in changed_contract_items(snapshot(before), snapshot(after))]


@pytest.mark.parametrize(
    ("before", "after", "item"),
    [
        pytest.param(
            {"deployer/tools.py": "import versions\n" + GH_TOOL.format(floor="versions.GH_MIN")},
            {f"{SKILL_CORE}/versions.py": "GH_MIN = (2, 49, 0)\n"},
            "deployer/tools.py",
            id="a floor held as an imported module's attribute",
        ),
        pytest.param(
            {"deployer/tools.py": "from versions import GH_MIN as FLOOR\n" + GH_TOOL.format(floor="FLOOR")},
            {f"{SKILL_CORE}/versions.py": "GH_MIN = (2, 49, 0)\n"},
            "deployer/tools.py",
            id="a floor held as an imported name",
        ),
        pytest.param(
            {
                "deployer/tools.py": "import versions\n" + GH_TOOL.format(floor="versions.GH_MIN"),
                f"{SKILL_CORE}/versions.py": "from floors import GH as GH_MIN\n",
            },
            {f"{SKILL_CORE}/floors.py": "GH = (2, 49, 0)\n"},
            "deployer/tools.py",
            id="a floor an imported module imports in turn",
        ),
        pytest.param(
            {"deployer/manifest.py": "from versions import MANIFEST_VERSION\nOLDEST_READABLE_VERSION = 6\n"},
            {f"{SKILL_CORE}/versions.py": "MANIFEST_VERSION = 9\n"},
            "deployer/manifest.py",
            id="a manifest version held as an imported name",
        ),
        pytest.param(
            {f"{SKILL_CORE}/pdf_tool.py": "import floors\nMINIMUMS = floors.PDF\n"},
            {f"{SKILL_CORE}/floors.py": 'PDF = {"Xpdf": (4, 7)}\n'},
            f"{SKILL_CORE}/pdf_tool.py",
            id="PDF provider floors held in a module beside it",
        ),
        pytest.param(
            {"deployer/tools.py": "GH = (2, 48, 0)\n\ndef tools():\n    return " + GH_TOOL.format(floor="GH")[4:]},
            {
                "deployer/tools.py": "GH = (2, 48, 0)\n\ndef tools():\n    GH = (2, 49, 0)\n    return "
                + GH_TOOL.format(floor="GH")[4:]
            },
            "deployer/tools.py",
            id="a floor set inside a function body",
        ),
        pytest.param(
            {
                "deployer/tools.py": "GH = (2, 48, 0)\n\nclass Tools:\n    GH = (2, 48, 0)\n    "
                + GH_TOOL.format(floor="GH")
            },
            {
                "deployer/tools.py": "GH = (2, 48, 0)\n\nclass Tools:\n    GH = (2, 49, 0)\n    "
                + GH_TOOL.format(floor="GH")
            },
            "deployer/tools.py",
            id="a floor set inside a class body",
        ),
        pytest.param(
            {"deployer/tools.py": "X = 48\n" + GH_TOOL.format(floor="[2, X, 0]")},
            {"deployer/tools.py": "X = 49\n" + GH_TOOL.format(floor="[2, X, 0]")},
            "deployer/tools.py",
            id="a name in a list",
        ),
        pytest.param(
            {"deployer/tools.py": "X = 48\n" + GH_TOOL.format(floor="{X}")},
            {"deployer/tools.py": "X = 49\n" + GH_TOOL.format(floor="{X}")},
            "deployer/tools.py",
            id="a name in a set",
        ),
        pytest.param(
            {"deployer/tools.py": "X = 48\n" + GH_TOOL.format(floor="(2, -X)")},
            {"deployer/tools.py": "X = 49\n" + GH_TOOL.format(floor="(2, -X)")},
            "deployer/tools.py",
            id="a name under a unary operator",
        ),
        pytest.param(
            {"deployer/tools.py": "X = 48\n" + GH_TOOL.format(floor="(2, X + 1j)")},
            {"deployer/tools.py": "X = 49\n" + GH_TOOL.format(floor="(2, X + 1j)")},
            "deployer/tools.py",
            id="a name in a complex number a literal holds",
        ),
        pytest.param(
            {"deployer/tools.py": "for GH in ((2, 48, 0),):\n    " + GH_TOOL.format(floor="GH")},
            {"deployer/tools.py": "for GH in ((2, 49, 0),):\n    " + GH_TOOL.format(floor="GH")},
            "deployer/tools.py",
            id="a floor a loop over a one-item literal binds",
        ),
    ],
)
def test_a_contract_value_held_in_another_module_or_scope_compares_by_its_value(
    before: Mapping[str, str], after: Mapping[str, str], item: str
) -> None:
    released = {
        f"{SKILL_CORE}/versions.py": "GH_MIN = (2, 48, 0)\nMANIFEST_VERSION = 8\n",
        f"{SKILL_CORE}/floors.py": 'GH = (2, 48, 0)\nPDF = {"Xpdf": (4, 6)}\n',
        **before,
    }
    current = {**released, **after}
    assert [item] == changed_trees(released, current)
    assert contract_value_problems(snapshot(current)) == []


@pytest.mark.parametrize(
    ("files", "refused"),
    [
        pytest.param(
            {"deployer/tools.py": "import versions\n" + GH_TOOL.format(floor="versions.GH_MIN")},
            "deployer/tools.py: the upgrade-notes check cannot follow the minimum of Tool 'gh', `versions.GH_MIN`, "
            "to a literal past `versions.GH_MIN`; write it as a literal, or as a name this file, or a module it "
            "imports by name, binds once to one, so a change to it is compared by its value",
            id="a module the tree does not hold",
        ),
        pytest.param(
            {
                "deployer/tools.py": "from versions import FLOORS\n" + GH_TOOL.format(floor='FLOORS["gh"]'),
                f"{SKILL_CORE}/versions.py": 'FLOORS = {"gh": (2, 48, 0)}\n',
            },
            "deployer/tools.py: the upgrade-notes check cannot follow the minimum of Tool 'gh', `FLOORS['gh']`, to a "
            "literal past `FLOORS['gh']`; ",
            id="a subscript",
        ),
        pytest.param(
            {"deployer/tools.py": "GH = (2, 48, 0)\nGH = (2, 49, 0)\n" + GH_TOOL.format(floor="GH")},
            "deployer/tools.py: the upgrade-notes check cannot follow the minimum of Tool 'gh', `GH`, to a literal "
            "past `GH`; ",
            id="a name bound twice",
        ),
        pytest.param(
            {"deployer/tools.py": "GH = (2, 48)\nGH += (0,)\n" + GH_TOOL.format(floor="GH")},
            "deployer/tools.py: the upgrade-notes check cannot follow the minimum of Tool 'gh', `GH`, ",
            id="a name updated by an augmented assignment",
        ),
        pytest.param(
            {
                "deployer/tools.py": "GH = (2, 48, 0)\n\ndef bump():\n    global GH\n    GH = (2, 49, 0)\n\n"
                + GH_TOOL.format(floor="GH")
            },
            "deployer/tools.py: the upgrade-notes check cannot follow the minimum of Tool 'gh', `GH`, ",
            id="a name a function rebinds through global",
        ),
        pytest.param(
            {"deployer/tools.py": "def make(floor=(2, 48, 0)):\n    return " + GH_TOOL.format(floor="floor")[4:]},
            "deployer/tools.py: the upgrade-notes check cannot follow the minimum of Tool 'gh', `floor`, to a literal "
            "past `floor`; ",
            id="a parameter, whatever its default",
        ),
        pytest.param(
            {
                "deployer/tools.py": "from .versions import GH\n" + GH_TOOL.format(floor="GH"),
                "deployer/versions.py": "GH = (2, 48, 0)\n",
            },
            "deployer/tools.py: the upgrade-notes check cannot follow the minimum of Tool 'gh', `GH`, ",
            id="a relative import",
        ),
        pytest.param(
            {"deployer/tools.py": GH_TOOL.format(floor="tuple([2, 48, 0])")},
            "deployer/tools.py: the upgrade-notes check cannot follow the minimum of Tool 'gh', `tuple([2, 48, 0])`, "
            "to a literal past `tuple([2, 48, 0])`; ",
            id="a call",
        ),
        pytest.param(
            {"deployer/manifest.py": "from versions import MANIFEST_VERSION\n"},
            "deployer/manifest.py: the upgrade-notes check cannot follow `MANIFEST_VERSION` to a literal past "
            "`versions.MANIFEST_VERSION`; ",
            id="a manifest version imported from a module the tree does not hold",
        ),
        pytest.param(
            {f"{SKILL_CORE}/pdf_tool.py": "MINIMUMS = dict(Xpdf=(4, 6))\n"},
            f"{SKILL_CORE}/pdf_tool.py: the upgrade-notes check cannot follow `MINIMUMS` to a literal past "
            "`dict(Xpdf=(4, 6))`; ",
            id="PDF provider floors built by a call",
        ),
        pytest.param(
            {"deployer/tools.py": 'T = Tool("gh", "gh", find, **{"minimum": (2, 48, 0)})\n'},
            "deployer/tools.py: the Tool at line 1 unpacks its arguments, so the upgrade-notes check cannot tell "
            "which is a floor; pass each by position or by keyword",
            id="unpacked arguments",
        ),
        pytest.param(
            {"deployer/tools.py": "A = B\nB = A\n" + GH_TOOL.format(floor="A")},
            "deployer/tools.py: the upgrade-notes check cannot follow the minimum of Tool 'gh', `A`, to a literal "
            "past `A`; ",
            id="names bound to each other",
        ),
        pytest.param(
            {"deployer/tools.py": "for GH in ((2, 48, 0), (2, 49, 0)):\n    " + GH_TOOL.format(floor="GH")},
            "deployer/tools.py: the upgrade-notes check cannot follow the minimum of Tool 'gh', `GH`, to a literal "
            "past `GH`; ",
            id="a floor a loop over several items binds",
        ),
        pytest.param(
            {"deployer/tools.py": "X = 48\n" + GH_TOOL.format(floor="(2, X + 1)")},
            "deployer/tools.py: the upgrade-notes check cannot follow the minimum of Tool 'gh', `(2, X + 1)`, to a "
            "literal past `(2, X + 1)`; ",
            id="an operator a literal does not hold",
        ),
        pytest.param(
            {
                "deployer/tools.py": 'X = {"Xpdf": (4, 6)}\nT = Tool("pdftotext", "pdftotext", find, '
                "provider_minimum={**X})\n"
            },
            "deployer/tools.py: the upgrade-notes check cannot follow the provider_minimum of Tool 'pdftotext', "
            "`{**X}`, to a literal past `{**X}`; ",
            id="a dict that unpacks a name",
        ),
        pytest.param(
            {f"{SKILL_CORE}/pdf_tool.py": 'MINIMUMS = {"Xpdf": (4, 6)}\nMINIMUMS["Xpdf"] = (4, 7)\n'},
            f"{SKILL_CORE}/pdf_tool.py: the upgrade-notes check cannot follow `MINIMUMS` to a literal past "
            "`MINIMUMS['Xpdf'] = (4, 7)`; ",
            id="an item assigned in place",
        ),
        pytest.param(
            {f"{SKILL_CORE}/pdf_tool.py": 'MINIMUMS = {"Xpdf": (4, 6)}\nMINIMUMS["Xpdf"] += (1,)\n'},
            f"{SKILL_CORE}/pdf_tool.py: the upgrade-notes check cannot follow `MINIMUMS` to a literal past "
            "`MINIMUMS['Xpdf'] += (1,)`; ",
            id="an item augmented in place",
        ),
        pytest.param(
            {f"{SKILL_CORE}/pdf_tool.py": 'MINIMUMS = {"Xpdf": (4, 6), "Poppler": (26,)}\ndel MINIMUMS["Poppler"]\n'},
            f"{SKILL_CORE}/pdf_tool.py: the upgrade-notes check cannot follow `MINIMUMS` to a literal past "
            "`del MINIMUMS['Poppler']`; ",
            id="an item deleted",
        ),
        pytest.param(
            {
                f"{SKILL_CORE}/pdf_tool.py": 'MINIMUMS = {"Xpdf": (4, 6)}\n\ndef raise_floors():\n    '
                'MINIMUMS.update({"Xpdf": (4, 7)})\n'
            },
            f"{SKILL_CORE}/pdf_tool.py: the upgrade-notes check cannot follow `MINIMUMS` to a literal past "
            "`MINIMUMS.update({'Xpdf': (4, 7)})`; ",
            id="a mutating method called in a function",
        ),
        pytest.param(
            {f"{SKILL_CORE}/pdf_tool.py": "MINIMUMS = [(4, 6), (26,)]\nMINIMUMS.sort()\n"},
            f"{SKILL_CORE}/pdf_tool.py: the upgrade-notes check cannot follow `MINIMUMS` to a literal past "
            "`MINIMUMS.sort()`; ",
            id="a list sorted in place",
        ),
        pytest.param(
            {f"{SKILL_CORE}/pdf_tool.py": 'MINIMUMS = {"Xpdf": (4, 6)}\nMINIMUMS.__ior__({"Xpdf": (4, 7)})\n'},
            f"{SKILL_CORE}/pdf_tool.py: the upgrade-notes check cannot follow `MINIMUMS` to a literal past "
            "`MINIMUMS.__ior__({'Xpdf': (4, 7)})`; ",
            id="an in-place operator method called",
        ),
        pytest.param(
            {
                "deployer/tools.py": "import versions\n" + GH_TOOL.format(floor="versions.GH_MIN"),
                f"{SKILL_CORE}/versions.py": "GH_MIN = [2, 48, 0]\nGH_MIN.append(1)\n",
            },
            "deployer/tools.py: the upgrade-notes check cannot follow the minimum of Tool 'gh', `versions.GH_MIN`, "
            "to a literal past `GH_MIN.append(1)`; ",
            id="a followed name its own module updates",
        ),
        pytest.param(
            {"deployer/manifest.py": "MANIFEST_VERSION = (\n"},
            "deployer/manifest.py does not parse, so the upgrade-notes check cannot read its contract values: ",
            id="a contract file that does not parse",
        ),
    ],
)
def test_a_contract_value_the_check_cannot_follow_to_a_literal_is_refused_by_file_and_expression(
    files: Mapping[str, str], refused: str
) -> None:
    problems = contract_value_problems(snapshot(files))
    assert len(problems) == 1, problems
    assert problems[0].startswith(refused), problems[0]


def test_a_module_is_found_on_the_contract_files_sys_path_never_beside_the_importer() -> None:
    # Python never searches deployer/ for `import versions` in deployer/tools.py: deployer/__init__.py puts
    # ejryan89-skill-core's scripts first, so a deployer/versions.py is not the module the floor comes from.
    tools = {
        "deployer/tools.py": "import versions\n" + GH_TOOL.format(floor="versions.GH_MIN"),
        "deployer/versions.py": "GH_MIN = (9, 9, 9)\n",
        f"{SKILL_CORE}/versions.py": "GH_MIN = (2, 48, 0)\n",
    }
    assert changed_trees(tools, {**tools, f"{SKILL_CORE}/versions.py": "GH_MIN = (2, 49, 0)\n"}) == [
        "deployer/tools.py"
    ]
    assert changed_trees(tools, {**tools, "deployer/versions.py": "GH_MIN = (9, 9, 10)\n"}) == []
    # Below ejryan89-skill-core's scripts, the repository root.
    rooted = {name: text for name, text in tools.items() if name != f"{SKILL_CORE}/versions.py"}
    rooted["versions.py"] = "GH_MIN = (2, 48, 0)\n"
    assert changed_trees(rooted, {**rooted, "versions.py": "GH_MIN = (2, 49, 0)\n"}) == ["deployer/tools.py"]


def test_an_update_of_a_local_that_shadows_a_followed_name_is_not_its_update() -> None:
    files = {
        f"{SKILL_CORE}/pdf_tool.py": 'MINIMUMS = {"Xpdf": (4, 6)}\n\ndef local():\n    MINIMUMS = {}\n'
        '    MINIMUMS["Xpdf"] = (4, 7)\n'
    }
    assert contract_value_problems(snapshot(files)) == []


class UpgradeNotesPolicy(unittest.TestCase):
    RELEASING = (
        "# Releasing\n\n## Versioning\n\n**Contracts**:\n\n1. **Durable user data.** Records.\n\n"
        "**Levels**, from `1.0.0` on:\n\n- **Patch.** Nothing to do.\n- **Minor.** Something optional.\n"
        "- **Major.** The user must act.\n\n**Before `1.0.0`**, the minor level carries more.\n\n## Before tagging\n"
    )
    NOTES = "# Upgrade notes\n\nWhat each release asks of a user.\n\n## v0.1.0\n"

    RELEASED: ClassVar[dict[str, str]] = {
        "deployer/manifest.py": "MANIFEST_VERSION = 7\nOLDEST_READABLE_VERSION = 6\n",
        "deployer/tools.py": 'MINIMUM_PYTHON = (3, 11)\nGH = Tool("gh", "gh", find, minimum=(2, 48, 0))\n',
        "skills/ejryan89-skill-core/scripts/pdf_tool.py": 'MINIMUMS = {"Xpdf": (4, 6), "Poppler": (26, 10, 0)}\n',
        "deploy-meta/alpha.json": '{"required_vars": ["ALPHA"], "tools": []}\n',
        "skills/alpha/SKILL.md": "alpha\n",
        "skills/ejryan89-code-review-core/references/record.schema.json": '{"type": "object"}\n',
        "docs/code-review-operations-contract.md": "# Contract\n\n## Behavior\n\n| Skill | Output |\n| --- | --- |\n"
        "| a | b |\n\n## Formats\n\n### Record\n\n| Field | Type |\n| --- | --- |\n| `id` | string |\n",
        "docs/releasing.md": RELEASING,
        "docs/upgrade-notes.md": NOTES,
    }

    CONTRACT_CHANGES: ClassVar[dict[str, dict[str, str]]] = {
        "deployer/manifest.py": {"deployer/manifest.py": "MANIFEST_VERSION = 8\nOLDEST_READABLE_VERSION = 6\n"},
        "deploy-meta/alpha.json": {"deploy-meta/alpha.json": '{"required_vars": ["ALPHA", "BETA"], "tools": []}\n'},
        "skills/ejryan89-code-review-core/references/record.schema.json": {
            "skills/ejryan89-code-review-core/references/record.schema.json": '{"type": "array"}\n'
        },
        "docs/code-review-operations-contract.md": {
            "docs/code-review-operations-contract.md": RELEASED["docs/code-review-operations-contract.md"]
            + "| `name` | string |\n"
        },
        "skills/beta": {"skills/beta/SKILL.md": "beta\n"},
        "deployer/tools.py": {
            "deployer/tools.py": 'MINIMUM_PYTHON = (3, 12)\nGH = Tool("gh", "gh", find, minimum=(2, 48, 0))\n'
        },
        "skills/ejryan89-skill-core/scripts/pdf_tool.py": {
            "skills/ejryan89-skill-core/scripts/pdf_tool.py": 'MINIMUMS = {"Xpdf": (4, 7), "Poppler": (26, 10, 0)}\n'
        },
    }
    MANIFEST_CHANGE = CONTRACT_CHANGES["deployer/manifest.py"]
    # The problem for an item the pull request itself changes that its own entries do not name.
    OWN_CHANGE = (
        r"changed in this pull request, against [0-9a-f]{7} where HEAD meets origin/main, and the pull request's own "
        r"upgrade note does not name it, whatever an entry since v0\.1\.0 names; "
    )

    def test_each_shared_pdf_provider_floor_needs_its_own_upgrade_note(self) -> None:
        self.release()
        item = "skills/ejryan89-skill-core/scripts/pdf_tool.py"
        changed = {item: 'MINIMUMS = {"Xpdf": (4, 6), "Poppler": (26, 11, 0)}\n'}
        self.assertEqual([item], [problem.split(":", 1)[0] for problem in self.problems(changed)])
        self.assertEqual([], self.problems(changed, self.body(self.entry(f"`{item}`"))))

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.root = self.home / "repository with spaces"
        self.root.mkdir()
        # The base's global configuration stays in force, so the fixture's commits start no automatic maintenance.
        environment = {
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.invalid",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.invalid",
        }
        patcher = mock.patch.dict(os.environ, environment)
        patcher.start()
        self.addCleanup(patcher.stop)

    def git(self, *arguments: str, cwd: Path | None = None) -> None:
        subprocess.run(["git", "-C", str(cwd or self.root), *arguments], check=True, capture_output=True)

    def commit(self, message: str, files: Mapping[str, str] | None = None) -> None:
        write_fixture_tree(self.root, files or {})
        self.git("add", ".")
        message_file = self.home / "message.txt"
        message_file.write_bytes(message.encode())
        self.git("commit", "-q", "--allow-empty", "-F", str(message_file))

    def release(
        self, files: Mapping[str, str] | None = None, tag: str | None = "v0.1.0", message: str = "release"
    ) -> None:
        """Commit the released tree, tag it, and point origin/main at it, as a fetched clone has it."""
        self.git("init", "-q", "-b", "main")
        self.commit(message, files if files is not None else self.RELEASED)
        if tag:
            self.git("tag", tag)
        self.merged()

    def merged(self) -> None:
        """Point origin/main at HEAD, as a squash merge of the branch so far would."""
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")

    def restore(self) -> None:
        self.git("checkout", "--", ".")
        self.git("clean", "-q", "-f", "-d")

    def entry(
        self,
        contract: str,
        level: str = "minor",
        action: str = "none",
        pull_request: str = "",
        heading: str = "A contract changed",
    ) -> str:
        return f"\n### {heading}\n\n- Level: {level}.\n- Contract: {contract}\n- User action: {action}\n" + (
            f"- Pull request: {pull_request}\n" if pull_request else ""
        )

    def body(self, *entries: str) -> str:
        """A body from the template: the entries under ## Upgrade note, or None, and the sections around it."""
        note = "".join(entries) or "\nNone\n"
        return (
            "Closes #7\r\n\r\nWhy.\r\n\r\n## Implications\r\n\r\nNone\r\n\r\n## Upgrade note\r\n\r\n"
            "<!-- ### An example in a comment\r\n- Level: minor.\r\n- Contract: `deployer/manifest.py` -->\r\n"
            + note.replace("\n", "\r\n")
            + "\r\n## Validation\r\n\r\n- [x] Validation passes\r\n"
        )

    def problems(self, files: Mapping[str, str], body: str | None = None) -> list[str]:
        write_fixture_tree(self.root, files)
        return upgrade_notes_problems(self.root, body)

    def test_a_contract_change_without_an_upgrade_note_fails_and_names_the_item(self) -> None:
        self.release()
        for body in (None, self.body()):
            for item, change in self.CONTRACT_CHANGES.items():
                with self.subTest(item=item, body=body is not None):
                    problems = self.problems(change, body)
                    self.assertEqual(1, len(problems), problems)
                    self.assertTrue(problems[0].startswith(f"{item}: "), problems[0])
                    self.assertRegex(problems[0], self.OWN_CHANGE)
                    self.assertIn(f"under ## Upgrade note in the pull request body naming `{item}`", problems[0])
                    self.assertIn("patch, minor, or major", problems[0])
                    self.assertIn("--pr-body <file>, and otherwise the branch's commit messages", problems[0])
                    self.restore()

    def test_a_contract_change_with_an_entry_in_the_pull_request_body_passes(self) -> None:
        self.release()
        for item, change in self.CONTRACT_CHANGES.items():
            with self.subTest(item=item):
                self.assertEqual([], self.problems(change, self.body(self.entry(f"`{item}`"))))
                self.restore()

    def test_without_a_body_an_entry_in_the_branchs_commit_message_passes(self) -> None:
        self.release()
        self.commit(f"Change the manifest\n\n{self.body(self.entry('`deployer/manifest.py`'))}", self.MANIFEST_CHANGE)
        self.assertEqual([], upgrade_notes_problems(self.root))

    def test_with_a_body_the_branchs_own_commit_messages_do_not_count(self) -> None:
        # The body, not the branch's commits, becomes the squash commit's message, so the entry must be there.
        self.release()
        self.commit(f"Change the manifest\n\n{self.body(self.entry('`deployer/manifest.py`'))}", self.MANIFEST_CHANGE)
        problems = upgrade_notes_problems(self.root, self.body())
        self.assertEqual(["deployer/manifest.py"], [problem.split(":", 1)[0] for problem in problems])

    def run_with_body(self, body: str | None) -> tuple[int, str]:
        body_file = self.home / "pull request body.md"
        if body is not None:
            body_file.write_text(body, encoding="utf-8")
        output = io.StringIO()
        with (
            mock.patch.object(upgrade_notes, "REPOSITORY_ROOT", self.root),
            mock.patch.object(run_validation, "tool_versions", return_value={}),
            mock.patch.object(run_validation, "report_prerequisite_problems", return_value=[]),
            mock.patch.object(run_validation, "all_jobs", return_value=[]),
            mock.patch.object(run_validation, "append_step_summary"),
            contextlib.redirect_stdout(output),
        ):
            arguments = ["-k", "*UpgradeNotesPolicies.test_the_repository_names_every_contract_change*"]
            if body is not None:
                arguments += ["--pr-body", str(body_file)]
            status = run_validation.main(arguments)
        return status, output.getvalue()

    def test_runner_reads_the_body_file_instead_of_the_branch_commit_note(self) -> None:
        self.release()
        self.commit(f"Change the manifest\n\n{self.body(self.entry('`deployer/manifest.py`'))}", self.MANIFEST_CHANGE)
        status, output = self.run_with_body(None)
        self.assertEqual(0, status, output)
        self.assertIn("1 policy checks and 0 suite jobs", output)

        status, output = self.run_with_body(self.body())
        self.assertEqual(1, status, output)
        self.assertIn("deployer/manifest.py: MANIFEST_VERSION or OLDEST_READABLE_VERSION changed", output)
        self.assertRegex(output, self.OWN_CHANGE)

        status, output = self.run_with_body(self.body(self.entry("`deployer/manifest.py`")))
        self.assertEqual(0, status, output)
        self.assertIn("1 policy checks and 0 suite jobs", output)

    def test_runner_reads_a_note_found_only_in_the_supplied_body_file(self) -> None:
        self.release()
        self.commit("Change the manifest without a commit note", self.MANIFEST_CHANGE)
        status, output = self.run_with_body(None)
        self.assertEqual(1, status, output)
        self.assertRegex(output, self.OWN_CHANGE)

        status, output = self.run_with_body(self.body(self.entry("`deployer/manifest.py`")))
        self.assertEqual(0, status, output)
        self.assertIn("1 policy checks and 0 suite jobs", output)

    def test_an_entry_merged_into_origin_main_since_the_tag_counts_for_a_later_pull_request(self) -> None:
        self.release()
        self.commit(
            f"Change the manifest (#8)\n\n{self.body(self.entry('`deployer/manifest.py`'))}", self.MANIFEST_CHANGE
        )
        self.merged()
        self.assertEqual([], upgrade_notes_problems(self.root, self.body()))

    def test_an_entry_written_by_hand_under_unreleased_before_the_move_still_counts(self) -> None:
        self.release()
        hand = self.entry("`deployer/manifest.py`", pull_request="#8")
        unreleased = self.NOTES.replace("## v0.1.0", f"## Unreleased\n{hand}\n## v0.1.0")
        self.commit("Change the manifest (#8)", {**self.MANIFEST_CHANGE, "docs/upgrade-notes.md": unreleased})
        self.commit("Move the notes into pull request bodies (#9)", {"docs/upgrade-notes.md": self.NOTES})
        self.merged()
        self.assertEqual([], upgrade_notes_problems(self.root, self.body()))

    def test_a_hard_wrapped_entry_in_a_merged_commit_message_is_read_whole(self) -> None:
        # A squash commit's message may be wrapped, which moves a field's contract item off its label's line; a
        # wrapped entry that truly names no item still fails.
        wrapped = (
            "\n### A contract changed in a commit whose message is\nwrapped\n\n- Level: minor: an additive\nchange.\n"
            "- Contract: the manifest in\n{contract}\nand nothing else.\n- User action: none.\n"
        )
        self.release()
        named = self.body(wrapped.format(contract="`deployer/manifest.py`,"))
        self.commit(f"Change the manifest (#8)\n\n{named}", self.MANIFEST_CHANGE)
        self.merged()
        self.assertEqual([], upgrade_notes_problems(self.root, self.body()))
        self.commit(f"Change it again (#9)\n\n{self.body(wrapped.format(contract='the module,'))}")
        self.merged()
        self.assertRegex(
            "\n".join(upgrade_notes_problems(self.root, self.body())),
            r"commit [0-9a-f]{7}'s ## Upgrade note entry 'A contract changed in a commit whose message is wrapped' "
            r"names no contract item in backticks, nor none, in '- Contract:'",
        )

    def test_one_entry_may_name_several_items(self) -> None:
        self.release()
        changes = {**self.CONTRACT_CHANGES["skills/beta"], **self.CONTRACT_CHANGES["deployer/tools.py"]}
        self.assertEqual([], self.problems(changes, self.body(self.entry("`skills/beta`, `deployer/tools.py`"))))

    def test_removing_a_skill_names_its_directory_and_its_required_variables(self) -> None:
        self.release()
        shutil.rmtree(self.root / "skills" / "alpha")
        (self.root / "deploy-meta" / "alpha.json").unlink()
        self.assertEqual(
            ["deploy-meta/alpha.json", "skills/alpha"],
            sorted(problem.split(":", 1)[0] for problem in upgrade_notes_problems(self.root)),
        )

    def test_a_change_outside_the_contract_values_needs_no_entry(self) -> None:
        self.release()
        contract = self.RELEASED["docs/code-review-operations-contract.md"]
        self.assertEqual(
            [],
            self.problems(
                {
                    "deployer/manifest.py": self.RELEASED["deployer/manifest.py"]
                    + "\n\ndef read() -> None:\n    pass\n",
                    "deployer/tools.py": "# The tools.\n" + self.RELEASED["deployer/tools.py"],
                    "deploy-meta/alpha.json": '{"required_vars": ["ALPHA"], "tools": ["gh"]}\n',
                    "deploy-meta/gamma.json": '{"required_vars": [], "tools": []}\n',
                    "skills/alpha/scripts/run.py": "pass\n",
                    "skills/ejryan89-code-review-core/references/record.schema.json": '{\n  "type": "object"\n}\n',
                    "skills/ejryan89-code-review-core/references/template.md": "a template\n",
                    "docs/code-review-operations-contract.md": contract.replace("| a | b |", "| a | c |").replace(
                        "| `id` | string |", "| `id`   |   string |"
                    ),
                    "docs/guide.md": "a guide\n",
                }
            ),
        )

    def test_an_entry_released_with_the_tag_does_not_count(self) -> None:
        self.release(message=f"release\n\n{self.body(self.entry('`deployer/manifest.py`'))}")
        problems = self.problems(self.MANIFEST_CHANGE, self.body())
        self.assertEqual(["deployer/manifest.py"], [problem.split(":", 1)[0] for problem in problems])

    def test_a_malformed_entry_fails_by_field(self) -> None:
        self.release()
        where = "the pull request body's ## Upgrade note entry 'A contract changed'"
        cases = {
            "breaking": (
                self.entry("`deployer/manifest.py`", level="breaking"),
                "starts its Level with 'breaking', not one of the levels in the Versioning section of "
                "docs/releasing.md: patch, minor, or major",
            ),
            # A Level that starts with no word at all is held to the same rule, not skipped.
            "numeric": (
                self.entry("`deployer/manifest.py`", level="0.5.0"),
                "starts its Level with '0.5.0.', not one of the levels in the Versioning section of "
                "docs/releasing.md: patch, minor, or major",
            ),
            "punctuation first": (
                self.entry("`deployer/manifest.py`", level="`minor`"),
                "starts its Level with '`minor`.', not one of the levels in the Versioning section of "
                "docs/releasing.md: patch, minor, or major",
            ),
            "word run into a digit": (
                self.entry("`deployer/manifest.py`", level="minor2"),
                "starts its Level with 'minor2.', not one of the levels in the Versioning section of "
                "docs/releasing.md: patch, minor, or major",
            ),
            "action": (
                self.entry("`deployer/manifest.py`", action=""),
                "is missing '- User action:' or leaves it empty",
            ),
            "pull request": (
                self.entry("`deployer/manifest.py`", pull_request="soon"),
                "names no pull request as #N in '- Pull request:'",
            ),
            "contract": (self.entry("the manifest"), "names no contract item in backticks, nor none, in '- Contract:'"),
            "none with prose": (
                self.entry("none, because nothing changed"),
                "names no contract item in backticks, nor none, in '- Contract:'",
            ),
            "none with repeated periods": (
                self.entry("none.."),
                "names no contract item in backticks, nor none, in '- Contract:'",
            ),
        }
        for name, (entry, expected) in cases.items():
            with self.subTest(case=name):
                self.assertIn(f"{where} {expected}", self.problems(self.MANIFEST_CHANGE, self.body(entry)))

    def test_a_level_that_is_a_sentence_starting_with_a_level_word_passes(self) -> None:
        self.release()
        for level in (
            "minor",
            "Patch. A fix",
            "minor: an addition; before `1.0.0` the minor level carries what would be major",
            "minor, because before 1.0.0 the minor level carries it",
        ):
            with self.subTest(level=level):
                entry = self.entry("`deployer/manifest.py`", level=level)
                self.assertEqual([], self.problems(self.MANIFEST_CHANGE, self.body(entry)))
                self.restore()

    def test_an_entry_written_by_hand_must_name_its_pull_request(self) -> None:
        self.release()
        unreleased = self.NOTES.replace("## v0.1.0", f"## Unreleased\n{self.entry('none')}\n## v0.1.0")
        self.commit("Fix a thing", {"docs/upgrade-notes.md": unreleased})
        self.commit("Move the notes", {"docs/upgrade-notes.md": self.NOTES})
        problems = upgrade_notes_problems(self.root)
        self.assertEqual(1, len(problems), problems)
        self.assertRegex(
            problems[0],
            r"^docs/upgrade-notes\.md as commit [0-9a-f]{7} left it entry 'A contract changed' is missing "
            r"'- Pull request:' or leaves it empty$",
        )

    def test_an_entry_tied_to_no_file_names_none(self) -> None:
        self.release()
        for contract in ("none", "none.", "None", "None.", "NONE", "NONE.", " none. "):
            with self.subTest(contract=contract):
                self.assertEqual(
                    [], self.problems({}, self.body(self.entry(contract, action="pass --cross-major once")))
                )

    def test_a_merged_entry_tied_to_no_file_may_name_none_with_a_period(self) -> None:
        self.release()
        self.commit(f"Clarify guidance (#8)\n\n{self.body(self.entry('none.'))}")
        self.merged()
        for body in (None, self.body()):
            with self.subTest(body=body is not None):
                self.assertEqual([], upgrade_notes_problems(self.root, body))

    def test_a_none_contract_does_not_cover_a_changed_contract_item(self) -> None:
        self.release()
        for contract in ("none", "none."):
            with self.subTest(contract=contract):
                problems = self.problems(self.MANIFEST_CHANGE, self.body(self.entry(contract)))
                self.assertEqual(1, len(problems), problems)
                self.assertTrue(problems[0].startswith("deployer/manifest.py: "), problems[0])
                self.assertRegex(problems[0], self.OWN_CHANGE)

    def schema_changed_and_named_since_the_tag(self) -> str:
        """origin/main after a merged pull request that changed the review schema and named it, and the schema changed
        again in the working tree by a later pull request, whose own entry must name it too; returns the item."""
        item = "skills/ejryan89-code-review-core/references/record.schema.json"
        self.release()
        self.commit(f"Change the schema (#8)\n\n{self.body(self.entry(f'`{item}`'))}", self.CONTRACT_CHANGES[item])
        self.merged()
        write_fixture_tree(self.root, {item: '{"type": "array", "items": {"type": "string"}}\n'})
        return item

    def test_an_item_named_since_the_tag_still_needs_the_pull_requests_own_entry_when_it_changes_it(self) -> None:
        item = self.schema_changed_and_named_since_the_tag()
        # The one accepted form is the item in backticks in '- Contract:' of the body's own entry; no entry, `none`,
        # and an entry naming another item each leave it unnamed, whatever the merged entry since the tag names.
        heading = "The schema changed again"
        for own in ("", self.entry("none", heading=heading), self.entry("`deployer/manifest.py`", heading=heading)):
            with self.subTest(own=own):
                problems = upgrade_notes_problems(self.root, self.body(own))
                self.assertEqual(1, len(problems), problems)
                self.assertTrue(problems[0].startswith(f"{item}: the schema "), problems[0])
                self.assertRegex(problems[0], self.OWN_CHANGE)
                self.assertIn(f"naming `{item}`", problems[0])
        self.assertEqual([], upgrade_notes_problems(self.root, self.body(self.entry(f"`{item}`", heading=heading))))

    def test_without_a_body_the_branchs_own_commits_since_the_merge_base_must_name_its_change(self) -> None:
        item = self.schema_changed_and_named_since_the_tag()
        self.commit(f"Change the schema again\n\n{self.body(self.entry('none'))}")
        problems = upgrade_notes_problems(self.root)
        self.assertEqual([item], [problem.split(":", 1)[0] for problem in problems])
        self.assertRegex(problems[0], self.OWN_CHANGE)
        self.commit(f"Name the schema\n\n{self.body(self.entry(f'`{item}`'))}")
        self.assertEqual([], upgrade_notes_problems(self.root))

    def test_a_branch_behind_origin_main_is_not_charged_with_mains_later_contract_change(self) -> None:
        # The pull request's own change is the working tree's against the merge base, never against origin/main's tip,
        # so a contract item main changed after the branch left it is not this pull request's to name.
        self.release()
        self.git("checkout", "-q", "-b", "topic")
        self.git("checkout", "-q", "main")
        self.commit(
            f"Change the manifest (#8)\n\n{self.body(self.entry('`deployer/manifest.py`'))}", self.MANIFEST_CHANGE
        )
        self.merged()
        self.git("checkout", "-q", "topic")
        self.assertEqual([], upgrade_notes_problems(self.root, self.body()))
        self.assertEqual([], upgrade_notes_problems(self.root))

    def main_changed_and_named_the_manifest(self) -> None:
        """origin/main after another pull request, merged once this one's branch left main, changed the manifest and
        named it in its own entry."""
        self.commit(
            f"Change the manifest (#8)\n\n{self.body(self.entry('`deployer/manifest.py`'))}", self.MANIFEST_CHANGE
        )
        self.merged()

    def assert_charged_with_the_schema_alone(self, body: str | None) -> None:
        problems = upgrade_notes_problems(self.root, body)
        self.assertEqual([SCHEMA], [problem.split(":", 1)[0] for problem in problems])
        self.assertRegex(problems[0], self.OWN_CHANGE)

    def test_a_merge_commit_of_the_pull_request_into_main_is_charged_only_with_its_own_changes(self) -> None:
        # Continuous integration checks a pull request out as a merge commit of its head into main's tip, which here
        # holds another pull request's manifest change and that pull request's named entry.
        self.release()
        self.git("checkout", "-q", "-b", "topic")
        self.commit("Change the schema", self.CONTRACT_CHANGES[SCHEMA])
        self.git("checkout", "-q", "main")
        self.main_changed_and_named_the_manifest()
        self.git("checkout", "-q", "--detach", "main")
        self.git("merge", "-q", "--no-ff", "-m", "Merge topic into main", "topic")
        self.assert_charged_with_the_schema_alone(self.body())
        own = self.entry(f"`{SCHEMA}`", heading="The schema changed")
        self.assertEqual([], upgrade_notes_problems(self.root, self.body(own)))

    def test_a_branch_that_merged_origin_main_in_is_charged_only_with_its_own_changes(self) -> None:
        # The branch merged origin/main in after another pull request changed the manifest and named it, so the
        # manifest change and its entry reach the branch through the merge, and neither is the branch's own.
        self.release()
        self.git("checkout", "-q", "-b", "topic")
        self.commit("Change the schema", self.CONTRACT_CHANGES[SCHEMA])
        self.git("checkout", "-q", "main")
        self.main_changed_and_named_the_manifest()
        self.git("checkout", "-q", "topic")
        self.git("merge", "-q", "--no-ff", "-m", "Merge origin/main into topic", "origin/main")
        for body in (None, self.body()):
            with self.subTest(body=body is not None):
                self.assert_charged_with_the_schema_alone(body)
        own = self.entry(f"`{SCHEMA}`", heading="The schema changed")
        self.assertEqual([], upgrade_notes_problems(self.root, self.body(own)))
        self.commit(f"Name the schema\n\n{self.body(own)}")
        self.assertEqual([], upgrade_notes_problems(self.root))

    def test_a_contract_file_that_is_not_utf8_in_the_working_tree_is_refused_as_content_never_a_traceback(self) -> None:
        # A strict read of the working tree raised UnicodeDecodeError out of the readers, and _review_schemas' handler
        # read the file again, so the policy ended in a traceback. The working tree's text keeps a byte that is not
        # UTF-8 as a surrogate escape instead, which each reader refuses as it refuses any other content: a schema or
        # the formats table compares as its text, deploy metadata as unreadable, each named as changed, and a Python
        # contract file is refused by file. The notes file and the Versioning section hold no contract item, so their
        # byte changes nothing.
        undecodable = {
            "skills/ejryan89-code-review-core/references/record.schema.json": b'{"type": "object"}\xff\n',
            "deploy-meta/alpha.json": b'{"required_vars": ["ALPHA"], "tools": []}\xff\n',
            "docs/code-review-operations-contract.md": self.RELEASED["docs/code-review-operations-contract.md"].encode()
            + b"| `\xff` | string |\n",
            "docs/upgrade-notes.md": self.NOTES.encode() + b"\xff\n",
            "docs/releasing.md": self.RELEASING.encode() + b"\xff\n",
        }
        self.release()
        for name, data in undecodable.items():
            with self.subTest(name=name):
                (self.root / name).write_bytes(data)
                problems = upgrade_notes_problems(self.root, self.body())
                expected = [] if name in ("docs/upgrade-notes.md", "docs/releasing.md") else [name]
                self.assertEqual(expected, [problem.split(": ", 1)[0] for problem in problems], problems)
                self.restore()
        (self.root / "deployer/manifest.py").write_bytes(b"MANIFEST_VERSION = 7\nOLDEST_READABLE_VERSION = 6\n# \xff\n")
        problems = upgrade_notes_problems(self.root, self.body())
        self.assertTrue(
            problems[0].startswith(
                "deployer/manifest.py does not parse, so the upgrade-notes check cannot read its contract values: "
            ),
            problems,
        )
        self.assertTrue(all(problem.startswith("deployer/manifest.py") for problem in problems), problems)

    def test_a_contract_value_the_check_cannot_follow_to_a_literal_fails_it(self) -> None:
        self.release()
        tools = 'import versions\nMINIMUM_PYTHON = (3, 11)\nGH = Tool("gh", "gh", find, minimum=versions.GH_MIN)\n'
        problems = self.problems({"deployer/tools.py": tools}, self.body(self.entry("`deployer/tools.py`")))
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(
            problems[0].startswith(
                "deployer/tools.py: the upgrade-notes check cannot follow the minimum of Tool 'gh', "
                "`versions.GH_MIN`, to a literal past `versions.GH_MIN`; "
            ),
            problems[0],
        )

    def test_an_item_main_changed_without_an_entry_is_named_as_changed_since_the_tag(self) -> None:
        self.release()
        self.commit("Change the manifest (#8)", self.MANIFEST_CHANGE)
        self.merged()
        problems = upgrade_notes_problems(self.root, self.body())
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("deployer/manifest.py: "), problems[0])
        self.assertIn("changed since v0.1.0, and no upgrade note since then names it; ", problems[0])

    def test_a_notes_section_that_is_not_a_version_fails(self) -> None:
        self.release()
        # A version in other Unicode digits is no release tag, so its heading is no release's section either.
        for heading in ("Unreleased", "Pending", "v\u0663.0.0"):
            with self.subTest(heading=heading):
                notes = self.NOTES.replace(
                    "## v0.1.0", f"## {heading}\n{self.entry('none', pull_request='#7')}\n## v0.1.0"
                )
                self.assertEqual(
                    [
                        f"docs/upgrade-notes.md has a '## {heading}' section; an entry goes under ## Upgrade note in "
                        "the pull request body, and tools/release_notes.py writes each version's section from the "
                        "merged commits when it is released"
                    ],
                    self.problems({"docs/upgrade-notes.md": notes}, self.body()),
                )

    def test_a_second_level_line_in_a_fence_of_a_released_entry_is_no_section(self) -> None:
        self.release()
        for opener, closer in (("```markdown", "```"), ("~~~", "~~~"), ("````text\n```", "```\n````")):
            with self.subTest(opener=opener):
                notes = (
                    f"{self.NOTES}\n### Moved a heading\n\n- Level: patch.\n- Contract: none\n- User action: write "
                    f"it as:\n\n{opener}\n## Unreleased\n{closer}\n"
                )
                self.assertEqual([], self.problems({"docs/upgrade-notes.md": notes}, self.body()))

    def test_a_body_entry_whose_heading_an_entry_since_the_tag_has_fails_naming_both(self) -> None:
        self.release()
        self.commit(f"Change the manifest (#8)\n\n{self.body(self.entry('none'))}")
        self.merged()
        problems = self.problems({}, self.body(self.entry("none")))
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(
            problems[0].startswith(
                "the pull request body's ## Upgrade note entry 'A contract changed' shares its heading with the "
                "entry in commit "
            ),
            problems[0],
        )
        self.assertTrue(
            problems[0].endswith(
                "give this change's entry a heading of its own, since the release section keeps one entry per heading"
            ),
            problems[0],
        )
        renamed = self.entry("none").replace("A contract changed", "Another contract changed")
        self.assertEqual([], self.problems({}, self.body(renamed)))
        twice = self.problems({}, self.body(renamed, renamed))
        self.assertEqual(1, len(twice), twice)
        self.assertIn("shares its heading with the entry in the pull request body's ## Upgrade note;", twice[0])

    def test_generated_summaries_do_not_become_entries_and_the_policy_accepts_them(self) -> None:
        self.release()
        for value in ("patch", "minor", "major", None):
            with self.subTest(value=value):
                entries = (
                    [] if value is None else release_notes.body_entries(self.body(self.entry("none", level=value)))
                )
                sourced = [release_notes.SourcedEntry(entry, "fixture", "#7", from_notes=False) for entry in entries]
                section = release_notes.version_section("v0.2.0", sourced, versioning_levels(self.RELEASING))
                self.assertEqual(
                    release_notes.notes_entries("\n\n".join(item.rendered() for item in sourced)),
                    release_notes.notes_entries(section),
                )
                self.assertEqual(
                    [],
                    self.problems({"docs/upgrade-notes.md": f"# Upgrade notes\n\n{section}\n{self.NOTES}"}),
                )

    def test_the_policy_and_generator_import_one_version_and_level_reader(self) -> None:
        # Both modules import these from release_levels and export none, so each module's own binding is read.
        self.assertIs(vars(upgrade_notes)["VERSION"], vars(release_notes)["VERSION"])
        self.assertIs(vars(upgrade_notes)["versioning_levels"], vars(release_notes)["versioning_levels"])

    def test_contract_and_level_sections_accept_trailing_whitespace_and_crlf(self) -> None:
        self.release()
        changed = self.RELEASING.replace("## Versioning\n", "## Versioning \t\n").replace("\n", "\r\n")
        self.assertEqual(["patch", "minor", "major"], versioning_levels(changed))
        self.assertEqual(
            [],
            self.problems({"docs/releasing.md": changed}, self.body(self.entry("none"))),
        )

    def test_the_tag_and_its_tree_are_the_checkouts_whatever_repository_git_dir_names(self) -> None:
        # The commits since the tag are read through tools/release_notes.py, so the tag must be read through the same
        # git, or the two halves of one check read different repositories.
        # upgrade_notes reads through tools/release_notes.py's client and exports none, so its own binding is read.
        self.assertIs(release_notes.CLIENT, vars(upgrade_notes)["CLIENT"])
        self.release()
        other = self.home / "another repository"
        self.git("init", "-q", "-b", "main", str(other))
        self.git("commit", "-q", "--allow-empty", "-m", "another", cwd=other)
        self.git("tag", "v9.9.9", cwd=other)
        self.git("update-ref", "refs/remotes/origin/main", "HEAD", cwd=other)
        with mock.patch.dict(os.environ, {"GIT_DIR": str(other / ".git")}):
            tag, problem = upgrade_notes.last_release_tag(self.root)
            names = upgrade_notes.revision_snapshot(self.root, "v0.1.0").names
        self.assertEqual(("v0.1.0", None), (tag, problem))
        self.assertEqual(frozenset(self.RELEASED), names)

    def test_with_no_tag_reachable_the_pull_requests_own_change_still_needs_its_entry(self) -> None:
        # Nothing is released, so a change main merged without an entry is free, while the pull request's own change,
        # compared with the commit where HEAD meets origin/main, which needs no tag, still needs its entry.
        self.release(tag=None)
        self.commit("Change the schema (#8)", self.CONTRACT_CHANGES[SCHEMA])
        self.merged()
        self.assertEqual([], upgrade_notes_problems(self.root, self.body()))
        own_change = (
            r"^deployer/manifest\.py: MANIFEST_VERSION or OLDEST_READABLE_VERSION changed in this pull request, "
            r"against [0-9a-f]{7} where HEAD meets origin/main, and the pull request's own upgrade note does not name "
            r"it; add an entry"
        )
        for body in (None, self.body()):
            with self.subTest(body=body is not None):
                problems = self.problems(self.MANIFEST_CHANGE, body)
                self.assertEqual(1, len(problems), problems)
                self.assertRegex(problems[0], own_change)
        self.assertEqual([], self.problems(self.MANIFEST_CHANGE, self.body(self.entry("`deployer/manifest.py`"))))

    def test_with_no_tag_reachable_and_no_body_the_branchs_own_entries_are_held_to_the_levels(self) -> None:
        self.release(tag=None)
        entry = self.entry("`deployer/manifest.py`", level="huge")
        self.commit(f"Change the manifest\n\n{self.body(entry)}", self.MANIFEST_CHANGE)
        problems = upgrade_notes_problems(self.root)
        self.assertEqual(1, len(problems), problems)
        self.assertRegex(
            problems[0],
            r"^commit [0-9a-f]{7}'s ## Upgrade note entry 'A contract changed' starts its Level with 'huge', not one "
            r"of the levels in the Versioning section of docs/releasing\.md: patch, minor, or major$",
        )

    def test_with_no_tag_reachable_a_head_that_never_meets_origin_main_is_a_problem_line(self) -> None:
        self.release(tag=None)
        self.git("checkout", "-q", "--orphan", "unrelated")
        self.commit("An unrelated root", self.MANIFEST_CHANGE)
        [problem] = upgrade_notes_problems(self.root, self.body())
        self.assertTrue(
            problem.startswith(
                "the upgrade-notes check cannot read the commits and the tree where HEAD meets origin/main: "
                "git merge-base HEAD origin/main failed"
            ),
            problem,
        )

    def test_the_last_tag_is_the_highest_release_not_a_nearer_tag_of_another_name(self) -> None:
        # A pre-release or any other tag is not a release, so the contract files compare with the release before it.
        self.release()
        self.commit("change the manifest", self.MANIFEST_CHANGE)
        self.git("tag", "v0.2.0-rc.1")
        self.commit("later")
        self.git("tag", "nightly")
        self.merged()
        self.assertEqual(("v0.1.0", None), upgrade_notes.last_release_tag(self.root))
        problems = upgrade_notes_problems(self.root)
        self.assertEqual(["deployer/manifest.py"], [problem.split(":", 1)[0] for problem in problems])

    def test_a_tag_that_is_not_a_release_is_no_release(self) -> None:
        self.release(tag="v0.1.0-rc.1")
        self.assertEqual((None, None), upgrade_notes.last_release_tag(self.root))
        # A change merged since the pre-release is no change since a release, so it needs no entry.
        self.commit("Change the manifest (#8)", self.MANIFEST_CHANGE)
        self.merged()
        self.assertEqual([], upgrade_notes_problems(self.root, self.body()))

    def test_a_message_holding_the_old_separators_is_read_and_its_entry_counts(self) -> None:
        self.release()
        for index, separator in enumerate(("\x1f", "\x1e")):
            with self.subTest(separator=repr(separator)):
                body = self.body(self.entry("`deployer/manifest.py`")).replace("Why.", f"Why{separator}.")
                self.commit(f"Change the manifest {separator} (#{index + 8})\n\n{body}", self.MANIFEST_CHANGE)
                self.assertEqual([], upgrade_notes_problems(self.root))
                self.merged()
                self.assertEqual([], upgrade_notes_problems(self.root, self.body()))

    def test_a_git_that_cannot_run_or_finish_is_a_problem_line(self) -> None:
        # The real helper's git missing, or out of time, at each place the check reads git: the checkout's files,
        # the last tag, and the tag's tree.
        self.release()
        self.commit("Change the manifest", self.MANIFEST_CHANGE)
        for failing, reason in (
            (git_not_on_path(), git_client.MISSING_GIT),
            (mock.patch.object(release_notes.CLIENT, "runner", timed_out), " ls-files "),
        ):
            with self.subTest(reason=reason), failing:
                [problem] = upgrade_notes_problems(self.root)
                self.assertTrue(
                    problem.startswith("the upgrade-notes check cannot list the checkout's files: "), problem
                )
                self.assertIn(reason, problem)
        with mock.patch.object(upgrade_notes, "working_snapshot", return_value=snapshot({})), git_not_on_path():
            [problem] = upgrade_notes_problems(self.root)
        self.assertEqual(f"the upgrade-notes check cannot find the last tag: {git_client.MISSING_GIT}", problem)
        # A tag git cannot list the tree of, after the commits are read.
        with (
            mock.patch.object(upgrade_notes, "last_release_tag", return_value=("v9.9.9", None)),
            mock.patch.object(upgrade_notes, "range_entries", return_value=[]),
        ):
            [problem] = upgrade_notes_problems(self.root)
        self.assertTrue(
            problem.startswith(
                "the upgrade-notes check cannot read the commits and the tree since v9.9.9: "
                "git ls-tree -r --name-only -z v9.9.9 failed: "
            ),
            problem,
        )

    def commits_read_as(self, entries: list[release_notes.SourcedEntry]) -> contextlib.AbstractContextManager[object]:
        return mock.patch.object(upgrade_notes, "range_entries", return_value=entries)

    def test_a_head_that_never_meets_origin_main_is_a_problem_line(self) -> None:
        # The tag, its tree, and the commits read, and only the merge base git cannot find: a branch whose history
        # shares no commit with origin/main.
        self.release()
        self.git("checkout", "-q", "--orphan", "unrelated")
        self.commit("An unrelated root", self.MANIFEST_CHANGE)
        # Without a body the branch's own commits are read first, and an unrelated root has no parent to read the
        # notes file at, so that read stands aside for the merge base to be the one git cannot answer.
        for body, reading in ((self.body(), contextlib.nullcontext()), (None, self.commits_read_as([]))):
            with self.subTest(body=body is not None), reading:
                [problem] = upgrade_notes_problems(self.root, body)
                self.assertTrue(
                    problem.startswith(
                        "the upgrade-notes check cannot read the commits and the tree since v0.1.0: "
                        "git merge-base HEAD origin/main failed"
                    ),
                    problem,
                )

    def test_a_missing_origin_main_fails_with_the_fetch_command(self) -> None:
        self.release()
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        self.assertEqual(
            [
                "origin/main is missing, so the upgrade-notes check cannot find the last tag; "
                "fetch it with `git fetch origin refs/heads/main:refs/remotes/origin/main --tags`"
            ],
            upgrade_notes_problems(self.root),
        )

    def test_the_fetch_it_prints_brings_back_origin_main_in_a_clone_of_one_other_branch(self) -> None:
        self.release()
        self.git("branch", "feature")
        # git looks a short source name up among origin's tags before its branches.
        self.git("tag", "main")
        self.git("commit", "--quiet", "--allow-empty", "-m", "chore: next (#2)")
        clone = self.home / "one branch"
        self.git("clone", "-q", "--no-tags", "--single-branch", "--branch", "feature", self.root.as_uri(), str(clone))
        [problem] = upgrade_notes_problems(clone)
        [command] = re.findall(r"`git ([^`]+)`", problem)
        self.git(*command.split(), cwd=clone)
        main = release_notes.CLIENT.commit_of("refs/heads/main", directory=self.root)
        self.assertIsNotNone(main)
        self.assertEqual(main, release_notes.CLIENT.commit_of("refs/remotes/origin/main", directory=clone))
        self.assertEqual([], upgrade_notes_problems(clone))

    def test_a_shallowness_git_cannot_tell_is_named_not_taken_for_a_full_clone(self) -> None:
        self.release()
        run = release_notes.CLIENT.run

        def answering(arguments: list[str], **options: object) -> git_client.GitResult:
            if "--is-shallow-repository" in arguments:
                return git_client.GitResult(128, "", "fatal: bad config line 1 in file .git/config\n")
            return run(arguments, **options)  # type: ignore[arg-type]  # the client's own keywords, passed on

        with mock.patch.object(release_notes.CLIENT, "run", side_effect=answering):
            problems = upgrade_notes_problems(self.root)
        self.assertEqual(
            ["the upgrade-notes check cannot find the last tag: fatal: bad config line 1 in file .git/config"],
            problems,
        )

    def test_an_origin_main_git_cannot_read_is_named_not_taken_for_missing(self) -> None:
        self.release()
        self.git("update-ref", "-d", "refs/remotes/origin/main")
        broken = self.root / ".git" / "refs" / "remotes" / "origin" / "main"
        broken.parent.mkdir(parents=True, exist_ok=True)
        broken.write_text("nonsense\n", encoding="ascii")
        problems = upgrade_notes_problems(self.root)
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith("the upgrade-notes check cannot find the last tag: "), problems)
        self.assertIn("ignoring broken ref refs/remotes/origin/main", problems[0])

    def test_a_shallow_clone_fails_with_the_fetch_command(self) -> None:
        self.release()
        self.git("commit", "-q", "--allow-empty", "-m", "after")
        clone = self.home / "shallow clone"
        subprocess.run(
            ["git", "clone", "-q", "--depth", "1", self.root.as_uri(), str(clone)], check=True, capture_output=True
        )
        self.assertEqual(
            [
                "this clone is shallow, so the upgrade-notes check cannot see the last tag; "
                "fetch the history with `git fetch --unshallow --tags`"
            ],
            upgrade_notes_problems(clone),
        )


class ContractListPolicy(unittest.TestCase):
    """Each file the upgrade-notes check reads is named in a contract list, so the list and the check agree."""

    NAMED = (
        "`deployer/manifest.py`",
        "`deploy-meta/`",
        "`skills/ejryan89-code-review-core/references/`",
        "`docs/code-review-operations-contract.md`",
        "`skills/`",
        "`skills/ejryan89-skill-core/scripts/pdf_tool.py`",
        "`deployer/tools.py`",
    )

    def profile(self, names: tuple[str, ...]) -> str:
        items = "".join(f"- {name};\r\n" for name in names)
        return f"# Profile\r\n\r\n## Contract files\r\n\r\n{items}\r\n## Documentation\r\n\r\n- `deployer/tools.py`\r\n"

    def test_a_list_naming_every_file_the_check_reads_passes(self) -> None:
        self.assertEqual([], contract_list_problems("profile.md", self.profile(self.NAMED), "## Contract files"))

    def test_a_file_the_check_reads_but_the_list_leaves_out_fails_by_name(self) -> None:
        # The tool floors are named in the next section only, which does not count.
        problems = contract_list_problems("profile.md", self.profile(self.NAMED[:-1]), "## Contract files")
        self.assertEqual(
            [
                "profile.md does not name `deployer/tools.py` under ## Contract files, though the upgrade-notes "
                "check reads a tool floor from it"
            ],
            problems,
        )

    def test_a_document_without_the_section_fails(self) -> None:
        self.assertEqual(
            ["profile.md has no ## Contract files section naming the contract files the upgrade-notes check reads"],
            contract_list_problems("profile.md", "# Profile\n", "## Contract files"),
        )


def test_the_notes_sections_are_the_file_s_own_second_level_headings() -> None:
    # changed: a version's heading indented, or with a tab or closing marks, was no section; one a list item or a
    # blockquote holds still is none.
    notes = "##\tv0.2.0\n ## v0.1.0 ##\n- item\n  ## Held\n> ## Quoted\n"
    assert upgrade_notes.notes_sections(notes) == ["v0.2.0", "v0.1.0"]
