"""The mutation gate's hold on this repository's validation programs and policies: each program directly under
tests/ and each module beside the policies in tests/validation/ is one the gate mutates, and its own suite reaches it.

It lists both folders by a glob, so job_selection's CHANGE_REACHES adds it for a change to one; it sits apart from
tests/tools/test_mutation_gate.py so that reach adds these listings alone, not the gate's whole suite.
"""

from __future__ import annotations

import functools
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests" / "validation"))

import file_presence
import job_selection
from job_selection import importers, python_imports, reached_suites
from suite_names import is_suite_name
from validation_support import repository_files

from tools.mutation_gate import is_gate_module

REPOSITORY = Path(__file__).resolve().parents[2]


# A policy whose suites reached_suites is asked for itself.
POLICY_PROBE = "tests/validation/upgrade_notes.py"


def validation_modules(folder: Path) -> list[str]:
    """The names of a folder's Python modules that are not suites or a conftest.py."""
    return sorted(
        path.name
        for path in file_presence.matching(folder, "*.py")
        if not is_suite_name(path.name) and path.name != "conftest.py"
    )


@functools.cache
def checkout_imports() -> dict[str, set[str]]:
    """What each Python file of this checkout imports, read once per process: parsing every file is most of what a
    suite selection costs."""
    files = [path.relative_to(REPOSITORY).as_posix() for path in repository_files(REPOSITORY)]
    return python_imports(REPOSITORY, files)


def checkout_reached_suites(paths: list[str]) -> set[str]:
    """The suites of this checkout reached_suites selects for `paths`, over the import graph read once."""

    def imports(root: Path, names: object) -> dict[str, set[str]]:
        assert root == REPOSITORY, root
        return checkout_imports()

    with mock.patch.object(job_selection, "python_imports", imports):
        return {suite.relative_to(REPOSITORY).as_posix() for suite in reached_suites(REPOSITORY, paths)}


def test_the_checkouts_suite_selection_over_the_graph_read_once_is_the_selection_read_afresh() -> None:
    expected = {suite.relative_to(REPOSITORY).as_posix() for suite in reached_suites(REPOSITORY, [POLICY_PROBE])}
    assert checkout_reached_suites([POLICY_PROBE]) == expected


def test_every_validation_program_is_mutated_and_its_own_suite_reaches_it() -> None:
    # The catalogue is the programs directly under tests/, read from the folder, so a program added later is held too.
    programs = validation_modules(REPOSITORY / "tests")
    assert {"run_validation.py", "known_failure_issues.py"} <= set(programs)
    for program in programs:
        module = f"tests/{program}"
        assert is_gate_module(module), module
        assert f"tests/test_{program}" in checkout_reached_suites([module]), module


def test_every_validation_policy_is_mutated_and_its_fixture_suite_reaches_it() -> None:
    # The catalogue is the repository's own policies, read from the folder, so a policy added later is held too.
    policies = validation_modules(REPOSITORY / "tests" / "validation")
    assert "job_selection.py" in policies
    # reached_suites selects every suite that imports a changed module, directly or through others, from the import
    # graph of the checkout, which is read once for the suite rather than once for each policy.
    graph = checkout_imports()
    for policy in policies:
        module = f"tests/validation/{policy}"
        assert is_gate_module(module), module
        assert f"tests/validation/test_{policy}" in importers([module], graph), module
    # One policy goes through reached_suites itself, so the shortcut above stays the selection the gate makes.
    assert "tests/validation/test_upgrade_notes.py" in checkout_reached_suites([POLICY_PROBE])
