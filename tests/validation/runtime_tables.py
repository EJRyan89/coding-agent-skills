"""Every table that holds one value per runtime names every runtime the catalogue holds, or says why it does not.

runtime_support.py's RUNTIMES is the catalogue of runtimes. A table keyed by runtime marks itself by annotating its
module-level assignment with runtime_support's RuntimeTable, and this policy holds each marked table to the catalogue,
so a runtime added there fails every table that has no entry for it. An absence that must stay is stated beside the
code, as a module-level RUNTIME_ALLOWED = {"<table> <runtime>": reason}. A table no one marks is not read here.
"""

from __future__ import annotations

import ast
import unittest
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path

import file_presence
import runtime_support
from duplication import DUPLICATION_ROOTS, SKILL_CORE_SCRIPTS
from python_names import import_aliases, qualified_name
from runtime_support import RUNTIMES
from validation_support import REPOSITORY_ROOT, is_test_script, module_allowance, python_trees

# The marker, by the dotted name an import gives it, and the module that defines it, where it is a bare name.
MARKER = f"{runtime_support.__name__}.RuntimeTable"
MARKER_MODULE = f"{SKILL_CORE_SCRIPTS}/{runtime_support.__name__}.py"
RUNTIME_ALLOWANCE = "RUNTIME_ALLOWED"
# Every table the repository marks, by its module.
MARKED_TABLES = {
    MARKER_MODULE: ("RUNTIME_TITLES", "RUNTIME_NAMES", "CONFIGURATION_HOMES", "RUNTIME_CAPABILITIES"),
    "skills/ejryan89-code-review-core/scripts/review_runtime.py": (
        "RUNTIME_CAPABILITIES",
        "REVIEW_DISPATCHES",
        "SUBAGENT_SETTINGS",
    ),
    "deployer/discovery.py": ("LISTING_ARGUMENTS",),
    "deployer/paths.py": ("CONFIGURATION_READERS",),
    "deployer/verify.py": ("SUPPORT",),
    ".claude/skills/audit-repository/scripts/audit_repository.py": ("RUNTIME_FACTS",),
    "tests/validation/workflows.py": ("RUNTIME_PACKAGES",),
    "tools/runtime_canary.py": ("KEPT", "MENTION", "USER_ONLY_UNSUPPORTED"),
    "tools/runtime_command_lines.py": ("SESSION_STARTED",),
}


def _is_marker(annotation: ast.expr, aliases: dict[str, str], name: str) -> bool:
    """Whether an annotation is the runtime-table marker, alone or subscripted with its value type, as the module's
    imports name it, or by its bare name in the module that defines it."""
    marker = annotation.value if isinstance(annotation, ast.Subscript) else annotation
    if name == MARKER_MODULE and isinstance(marker, ast.Name) and marker.id not in aliases:
        return marker.id == MARKER.rpartition(".")[2]
    return qualified_name(marker, aliases) == MARKER


def _marked_tables(tree: ast.Module, name: str) -> list[tuple[str, int, ast.expr]]:
    """Each module-level assignment the module marks as a runtime table, as its name, its line, and its value."""
    aliases = import_aliases(tree)
    return [
        (node.target.id, node.lineno, node.value)
        for node in tree.body
        if isinstance(node, ast.AnnAssign)
        and isinstance(node.target, ast.Name)
        and node.value is not None
        and _is_marker(node.annotation, aliases, name)
    ]


def _keys(value: ast.expr) -> list[str] | None:
    """A table's keys, when it is a dict display keyed by string literals alone, else None."""
    if not isinstance(value, ast.Dict):
        return None
    keys = [key.value for key in value.keys if isinstance(key, ast.Constant) and isinstance(key.value, str)]
    return keys if len(keys) == len(value.keys) else None


def _table_problems(
    name: str, table: tuple[str, int, ast.expr], runtimes: Sequence[str], allowed: dict[str, str]
) -> list[str]:
    """What is wrong with one marked table: a value that is not a literal keyed by strings, a key the catalogue does
    not hold or that is given twice, and each catalogued runtime it has no entry for and no allowance excuses."""
    title, line, value = table
    where = f"{name}:{line} {title}"
    keys = _keys(value)
    if keys is None:
        return [
            f"{where} is a runtime table but not a dict display keyed by string literals; write it as one, so the "
            "runtimes it holds can be read"
        ]
    problems = [
        f"{where} names {key!r}, which is not a catalogued runtime; key it by a runtime runtime_support.RUNTIMES names"
        for key in keys
        if key not in runtimes
    ]
    problems += [f"{where} names {key!r} twice" for key in sorted({key for key in keys if keys.count(key) > 1})]
    problems += [
        f'{where} has no entry for {runtime}; add one, or state why it has none as {RUNTIME_ALLOWANCE}["{title} '
        f'{runtime}"]'
        for runtime in runtimes
        if runtime not in keys and f"{title} {runtime}" not in allowed
    ]
    return problems


def _allowance_problems(
    name: str, tables: list[tuple[str, int, ast.expr]], runtimes: Sequence[str], allowed: dict[str, str]
) -> list[str]:
    """Each allowance that excuses nothing: one naming no runtime table of the module, no catalogued runtime, or a
    runtime the table has an entry for."""
    held = {title: set(_keys(value) or ()) for title, _, value in tables}
    problems: list[str] = []
    for token in sorted(allowed):
        title, _, runtime = token.partition(" ")
        if title not in held or not runtime:
            problems.append(
                f"{name}: {RUNTIME_ALLOWANCE} allows {token!r}, which names no runtime table of this module"
            )
        elif runtime not in runtimes:
            problems.append(f"{name}: {RUNTIME_ALLOWANCE} allows {token!r}, which names no catalogued runtime")
        elif runtime in held[title]:
            problems.append(
                f"{name}: {RUNTIME_ALLOWANCE} allows {token!r}, but {title} has an entry for {runtime}; remove the "
                "allowance"
            )
    return problems


def _scanned_trees(root: Path, problems: list[str]) -> Iterator[tuple[str, ast.Module]]:
    """Each module the policy reads, by its name relative to root, with its syntax tree: the repository's non-test
    Python, as the duplication policy reads it."""
    files = [
        path
        for top in DUPLICATION_ROOTS
        for path in file_presence.matching(root / top, "**/*.py")
        if not is_test_script(path)
    ]
    ordered = sorted(files, key=lambda path: path.relative_to(root).as_posix())
    for _, name, tree in python_trees(ordered, root, problems):
        yield name, tree


def marked_tables(root: Path) -> list[str]:
    """Each runtime table the policy finds, as "<module> <table>", in the order it reads them, so a check can show
    that the tables it holds to the catalogue are the ones marked, rather than passing on none."""
    return [f"{name} {title}" for name, tree in _scanned_trees(root, []) for title, _, _ in _marked_tables(tree, name)]


def unfound_tables(root: Path, expected: Iterable[str]) -> list[str]:
    """Each table of `expected`, as "<module> <table>", that the policy does not find marked under root: missing,
    unmarked, or in a module that does not parse. The repository check expects every table the repository marks, so a
    regression in how the marker is recognised fails rather than passing on no tables; a new table joins that list."""
    found = set(marked_tables(root))
    return [
        f"the runtime-table policy finds no marked table {table}; mark it with RuntimeTable, or correct how the "
        "policy recognises the marker"
        for table in expected
        if table not in found
    ]


def runtime_table_problems(root: Path, runtimes: Sequence[str]) -> list[str]:
    """Report each marked runtime table that leaves out one of `runtimes` without its module's RUNTIME_ALLOWED saying
    why, names a runtime not among them, names one twice, or is not a literal whose keys can be read, and each
    allowance that excuses nothing; a module that does not parse is reported, never skipped, and an empty catalogue,
    which would pass every table, is a problem of its own.

    Limits: only a module-level annotated assignment is read, so a table built in a function or a class, or assigned
    without the annotation, is not; a table keyed by anything but a runtime, such as a pair of a runtime and a
    capability, is not a runtime table, and neither is a set of runtimes. The marker is read only as an annotation,
    alone or subscripted, under a name an import gives it, so a table whose annotation quotes it, wraps it, as
    `Final[RuntimeTable[str]]`, or names it through an assignment is read as unmarked, forms no repository code
    writes; ruff refuses the quoted one.
    """
    if not runtimes:
        return ["the runtime catalogue names no runtime, so no runtime table can be held to it"]
    problems: list[str] = []
    for name, tree in _scanned_trees(root, problems):
        tables = _marked_tables(tree, name)
        allowed = module_allowance(tree, RUNTIME_ALLOWANCE)
        unread = allowed is None
        if allowed is None:
            allowed = {}
        for table in tables:
            problems += _table_problems(name, table, runtimes, allowed)
        problems += _allowance_problems(name, tables, runtimes, allowed)
        if unread:
            problems.append(
                f'{name}: {RUNTIME_ALLOWANCE} must map each "<table> <runtime>" to the reason the table has no entry'
            )
    return problems


class RuntimeTablePolicies(unittest.TestCase):
    def test_every_runtime_table_names_every_catalogued_runtime(self) -> None:
        # A runtime added to runtime_support.RUNTIMES then fails every table that has no entry for it.
        self.assertEqual([], runtime_table_problems(REPOSITORY_ROOT, RUNTIMES))

    def test_the_policy_finds_the_tables_the_repository_marks(self) -> None:
        # A regression in how the marker is recognised would otherwise pass the check above on no tables at all.
        expected = [f"{module} {table}" for module, tables in MARKED_TABLES.items() for table in tables]
        self.assertEqual([], unfound_tables(REPOSITORY_ROOT, expected))
