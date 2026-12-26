"""The rule against working around a failing check: no test marked skipped or an expected failure, and no comment
that leaves work for later, in the Python under the format roots outside the fixture trees.

A skipped test and an expected failure both let a suite exit 0, which is all the pool judges a suite by, so either
hides a failing check. A test that cannot run on a platform is not a workaround: a unittest skipIf or skipUnless, or
a pytest.mark.skipif decorator, whose condition reads only the platform is left alone, as is a test a class body or a
module defines under an `if` on the platform.
Any other skip that must stay states its reason beside the code, in a module-level SKIP_ALLOWED keyed by the qualified
name of the function or class that holds it, `<module>` for module level; an entry that sanctions nothing fails.

A suite's verdict reads the code under test, never the runner it runs on. The rule reads every suite, wherever it
is, and each other Python module under tests/, where the suites' helper modules live, but the runner, the policies
under tests/validation, and the fixture trees, through `ast`, resolving each call through the module's imports and
aliases (CallableResolver). A module beside a skill's suites that is no suite is the skill's own code, not a helper,
and is not read; a helper a skill's suites share is named as a suite, as test_steps_in_proportion.py is, and read as
one. In what it reads:
- An assertion that holds a clock duration fails, whatever it does with the duration: an assert statement whose
  test holds one anywhere, as a comparison's operand, a method's object such as `.total_seconds()`, or an argument
  such as `pytest.approx` or `math.isclose` takes, or a call whose function's last name starts with `assert` given
  one or an argument that holds one. Neither form's message is read: the statement's, a `msg` keyword, or the
  argument a unittest assertion takes as its message by position, since a message reports what it holds. A loaded
  runner stretches a long timing more than a short one, so a ratio of two wall-clock timings fails there on code
  that is linear, and a duration held to a fixed bound, upper or lower, is a verdict on the runner's speed. A
  duration is the difference of two clock readings (CLOCK_CALLS), what timeit's timed runs return (DURATION_CALLS),
  a value scaled or moved from one, a least, most, or sum of them, a name, an attribute, or a display item that holds
  one, and what a function the module defines returns as one. A reading less or plus anything not known to be a
  reading, a constant or a name whose value the function does not compute from a clock, is taken for a reading
  still, a deadline. Count the reading's steps (test_steps_in_proportion.py) or the characters it reads
  (test_text_reading.py), move a test clock through the code's own seam, or assert the condition the limit stands
  for. Left alone: a clock time recorded in a document and compared as the document, a polling loop's deadline,
  which fails a wait that never ends, and a duration given to a call outside an assertion. Refused as well, failing
  closed, though no suite writes them: an assertion that only counts durations, checks their type, or hands one to a
  helper, as `len(durations) == 3`, `isinstance(d, float)`, or `is_quick(clock() - a)`. Stated limits, forms no
  suite writes: an assertion that compares two readings, as the clock against a deadline, holds no duration and is
  left alone, as two clock times moved back by constants and compared as times are; a duration an `if` tests before
  a body that fails or raises is no assertion; a start the reading function takes from a parameter, a closure, or a
  global is a name it does not read from a clock, so its difference with a reading is taken for a deadline or for no
  kind; a helper the module defines as a method, called through `self`, or as a lambda gives no kind to its call; a
  duration stored through `list.append` or a subscript, as `times['a'] = d`, leaves the container without one;
  readings scaled before their difference, as nanoseconds floor-divided to milliseconds, give no duration; and a
  `timeit.Timer`'s own `timeit` or `repeat` method gives no kind to its call; and an assertion at module level, in a
  class body, or in a lambda is not read, since the rule reads each function's own statements.
- A read of the user a module runs as fails (USER_CALLS, and an environment read of USER_VARIABLES): patch the user
  instead, or leave the case out by test_permission_denial.can_deny_access, the one probe, whose own module is not
  read. Patching or setting the user is no read.
- In a suite, a mode that refuses root nothing on Linux and macOS (refuses_only_another_user: a read cleared, or a
  change in a folder whose owner keeps its execute bit) fails outside a function or class decorated with a skip on
  the probe: a unittest skipIf or skipUnless, written there or bound to a name at module level, or a pytest.mark.skipif
  on a test, whose condition reads the platform and the probe alone and skips a Linux and a macOS run where the probe
  says no permission refuses the process, as it says for root. A unittest skip on a helper skips the test that calls
  it. A mode is read through int literals, stat's permission bits, the bitwise operators, an if-expression, and the
  names the setting function or the module binds to them, or a loop of theirs over a literal; any other mode fails as
  unread.
  Such a skip is itself a skip SKIP_ALLOWED sanctions, once a module when it is bound to a name. Stated limits: a
  read-only mark on a file, its write bit cleared without the execute bit, is left alone, since the repository's
  readers judge it by its bits and Windows binds every user to it; a suite that expects the system itself to refuse
  root a write into such a file is not seen. A helper module's mode is not read: it sets one for a case its suite
  leaves out by the probe at run time, as tests/malformed_input does, which no decorator states.

A reader or a policy that leaves an entry of a language's published catalogue unread names it in a module-level
NOT_READ = {entry: reason} beside the code, which its catalogue test reads, as bash_syntax.py's reserved words; each
such table maps every entry to its reason, as SKIP_ALLOWED does, in that one literal: a later write to it, by another
assignment at module level, an augmented one, a subscript, a `del`, or a call of a method that changes a dictionary,
fails, since its entries would escape the reading. What it does not see: a write through another name bound to the
table, through globals(), vars(), or setattr, or through a call that takes the table as an argument, as
`dict.update(NOT_READ, ...)` or `operator.setitem(NOT_READ, ...)`; and a rebinding of the name by an import, a `def`,
a `class`, an `except ... as`, or a `match` capture. It takes a write to a class's own NOT_READ through an attribute,
as `self.NOT_READ[key] = reason`, for one to a module's table.

Such a module names each catalogue it decides, with the test that holds every entry of it, in a module-level
CATALOGUE_TESTS = {catalogue: "<suite path>::<test>"}, which ejryan89-skill-core's catalogue_tests.py reads: a module
that binds NOT_READ names at least one, each value names a test its tracked suite defines that pytest collects, a
top-level function or a method of a top-level class pytest collects, and the table is held to its one literal as
NOT_READ is. A module that decides a catalogue under another table's name declares it
too, and is held once it does. Which entries a named test holds is review's judgment: the policy reads no test's body,
so a test of another module passes. catalogue_tests.refusal says which tests pytest collects, and why it refuses any
other, and this module's suite holds it to what pytest itself collects. Stated limits: a suite under tests/fixtures/,
which no run collects, is still a tracked suite a reference may name; a test defined under a platform `if` is no
top-level function or method, so it cannot be named; neither can a test bound by assignment, a method a class
inherits, a method of a `Test` class or a TestCase that binds __test__ to a true value other than True, a method
included, or a method of a class whose lineage the suite alone does not settle, though pytest may collect each; a class
Python refuses to define only for where `object` or a TestCase stands among its bases is read as ordered; and a
test the suite defines and then rebinds or deletes (`test_x = None`, `del TestA`), decorates into something other
than a function (`@property`, `@pytest.fixture`), or switches off by `__test__` bound at module level or on the
function, or by `__init__` or `__new__` bound at module level, on the function, under an `if`, or by unpacking, is read
as collected though pytest skips it; and a `__test__` set on a class after its definition (`TestA.__test__ = False`,
`setattr`), and a base whose name the suite rebinds after defining it, are read from the class's own definition.
"""

from __future__ import annotations

import ast
import functools
import importlib
import inspect
import re
import shutil
import stat
import tempfile
import unittest
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from types import ModuleType

import catalogue_tests
import file_presence
import python_reader
from duplication import DUPLICATION_ROOTS
from memoized_walk import MemoizedWalk
from path_containment import posix_within
from python_checks import FORMAT_ROOTS, ISSUE_REFERENCE_EXCLUDED, file_comments
from python_names import type_parameter_names
from suite_discovery import policy_module_files
from suite_names import is_suite_name
from validation_support import (
    MODULE_SCOPE,
    REPOSITORY_ROOT,
    CallableResolver,
    import_aliases,
    is_test_script,
    module_allowance,
    nothing_read,
    python_trees,
    qualified_name,
    repository_files,
)

from tools.release_notes import git_output

ALLOWANCE = "SKIP_ALLOWED"
# The table of the entries of a published catalogue a reader leaves unread, each with why. It stands beside the reader
# or the policy it excuses, in the repository's own Python but its suites and fixtures, DUPLICATION_ROOTS; a suite and
# a fault driver under tests/ name their own rows, which may share the name, as a fault driver's NOT_READ reason does.
NOT_READ_TABLE = "NOT_READ"
# The table in which such a module names each catalogue it decides with the test that holds it.
CATALOGUE_TESTS_TABLE = catalogue_tests.TABLE
# The methods of a dictionary that change nothing; a call of any other on the table is a write to it.
READING_METHODS = frozenset({"get", "keys", "values", "items", "copy", "__contains__", "__getitem__", "__len__"})
# What skips a test or expects it to fail, by the dotted name the module's imports resolve it to.
UNITTEST_MARKERS = frozenset({"skip", "skipIf", "skipUnless", "expectedFailure", "SkipTest"})
UNITTEST_MODULES = ("unittest", "unittest.case")
PYTEST_MARKERS = frozenset(
    {
        "pytest.skip",
        "pytest.xfail",
        "pytest.importorskip",
        "pytest.mark.skip",
        "pytest.mark.skipif",
        "pytest.mark.xfail",
    }
)
# A TestCase's own skip, on whatever names the case.
SKIP_METHOD = "skipTest"
# The skips whose condition may read the platform alone, as a decorator.
CONDITIONAL_SKIPS = frozenset(
    {
        *(f"{module}.{name}" for module in UNITTEST_MODULES for name in ("skipIf", "skipUnless")),
        "pytest.mark.skipif",
    }
)
# What reads the platform: these names, and a call of platform.system.
PLATFORM_NAMES = frozenset({"sys.platform", "os.name"})
PLATFORM_CALLS = frozenset({"platform.system"})
# A comment that leaves work for later. Upper case only, as a word, so a template such as tmpXXXXXX is not one.
LATER_COMMENT = re.compile(r"\b(?:TODO|FIXME|XXX)\b")


def marker_name(node: ast.AST, aliases: dict[str, str]) -> str | None:
    """The skip or expected-failure marker a name or attribute stands for, or None."""
    if isinstance(node, ast.Attribute) and node.attr == SKIP_METHOD:
        return SKIP_METHOD
    if not isinstance(node, ast.Name | ast.Attribute):
        return None
    name = qualified_name(node, aliases)
    module, _, last = name.rpartition(".")
    if (module in UNITTEST_MODULES and last in UNITTEST_MARKERS) or name in PYTEST_MARKERS:
        return name
    return None


def reads_platform(node: ast.expr, aliases: dict[str, str]) -> bool:
    if isinstance(node, ast.Call):
        return not node.args and not node.keywords and qualified_name(node.func, aliases) in PLATFORM_CALLS
    return qualified_name(node, aliases) in PLATFORM_NAMES


def is_text(node: ast.expr) -> bool:
    """A string literal, or a literal tuple, list, or set of them."""
    if isinstance(node, ast.Tuple | ast.List | ast.Set):
        return all(is_text(element) for element in node.elts)
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def platform_condition(node: ast.expr, aliases: dict[str, str]) -> bool:
    """Whether a condition reads the platform alone: a comparison of what reads it with text, its startswith or
    endswith, and and, or, and not of those."""
    if isinstance(node, ast.BoolOp):
        return all(platform_condition(value, aliases) for value in node.values)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return platform_condition(node.operand, aliases)
    if isinstance(node, ast.Compare):
        return (
            reads_platform(node.left, aliases)
            and all(isinstance(op, ast.Eq | ast.NotEq | ast.In | ast.NotIn) for op in node.ops)
            and all(is_text(comparator) for comparator in node.comparators)
        )
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        return (
            node.func.attr in ("startswith", "endswith")
            and reads_platform(node.func.value, aliases)
            and len(node.args) == 1
            and not node.keywords
            and is_text(node.args[0])
        )
    return False


def platform_skip(decorator: ast.expr, aliases: dict[str, str]) -> bool:
    """Whether a decorator skips a test on a platform it cannot run on, and nowhere else."""
    return (
        isinstance(decorator, ast.Call)
        and qualified_name(decorator.func, aliases) in CONDITIONAL_SKIPS
        and bool(decorator.args)
        and platform_condition(decorator.args[0], aliases)
    )


def markers(tree: ast.Module) -> list[tuple[int, str, str]]:
    """Each skip or expected-failure marker in a module, as its line, the qualified name of the function or class
    that holds it (a decorator belongs to what it decorates), and the marker."""
    aliases = import_aliases(tree)
    found: list[tuple[int, str, str]] = []

    def visit(node: ast.AST, scope: tuple[str, ...]) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            inner = (*scope, node.name)
            for decorator in node.decorator_list:
                if not platform_skip(decorator, aliases):
                    visit(decorator, inner)
            for statement in node.body:
                visit(statement, inner)
            for child in ast.iter_child_nodes(node):
                if not any(child is held for held in (*node.decorator_list, *node.body)):
                    visit(child, scope)
            return
        marker = marker_name(node, aliases)
        if marker:
            found.append((getattr(node, "lineno", 0), ".".join(scope) or MODULE_SCOPE, marker))
        for child in ast.iter_child_nodes(node):
            visit(child, scope)

    visit(tree, ())
    return found


def checked(root: Path, path: Path) -> bool:
    """Whether the rule holds a file: Python under the format roots, outside the fixture trees."""
    name = path.relative_to(root).as_posix()
    return (
        path.suffix == ".py"
        and any(posix_within(name, prefix) for prefix in FORMAT_ROOTS)
        and not any(posix_within(name, prefix, strict=True) for prefix in ISSUE_REFERENCE_EXCLUDED)
    )


def skip_problems(root: Path, files: list[Path]) -> list[str]:
    """Each skip or expected-failure marker no SKIP_ALLOWED entry sanctions, each entry that sanctions nothing, each
    SKIP_ALLOWED that is not a dictionary of reasons, and that no Python file was read when none was, since a policy
    that read nothing found nothing."""
    paths = sorted((path for path in files if checked(root, path)), key=lambda path: path.relative_to(root).as_posix())
    if not paths:
        return [nothing_read("Python file", ALLOWANCE)]
    problems: list[str] = []
    for _, name, tree in python_trees(paths, root, problems):
        allowance = module_allowance(tree, ALLOWANCE)
        if allowance is None:
            problems.append(f"{name} {ALLOWANCE} must map each function or class to its reason")
            allowance = {}
        found = markers(tree)
        problems += [
            f"{name}:{line} marks {scope} with {marker}, so its suite passes without it; make it pass, or state "
            f"why beside the code in {ALLOWANCE}"
            for line, scope, marker in found
            if scope not in allowance
        ]
        held = {scope for _, scope, _ in found}
        problems += [
            f"{name} {ALLOWANCE} names {scope}, which holds no skip or expected failure; remove the entry"
            for scope in sorted(set(allowance) - held)
        ]
    return problems


def table_modules(root: Path, files: list[Path]) -> list[Path]:
    """The modules whose NOT_READ and CATALOGUE_TESTS validation reads: the repository's own Python under
    DUPLICATION_ROOTS but its suites and fixtures."""
    return sorted(
        (
            path
            for path in files
            if checked(root, path)
            and not is_test_script(path)
            and any(posix_within(path.relative_to(root).as_posix(), prefix) for prefix in DUPLICATION_ROOTS)
        ),
        key=lambda path: path.relative_to(root).as_posix(),
    )


def not_read_problems(root: Path, files: list[Path]) -> list[str]:
    """Each module-level NOT_READ of a reader or a policy that does not map each catalogue entry to its reason, and
    that no module was read when none was, since a policy that read nothing found nothing."""
    modules = table_modules(root, files)
    if not modules:
        return [nothing_read("module", NOT_READ_TABLE)]
    problems: list[str] = []
    for _, name, tree in python_trees(modules, root, problems):
        if module_allowance(tree, NOT_READ_TABLE) is None:
            problems.append(
                f"{name} {NOT_READ_TABLE} must map each catalogue entry the module leaves unread to its reason, as a "
                "literal dictionary of non-empty texts"
            )
        problems += [
            f"{name}:{line} writes {NOT_READ_TABLE} after the assignment validation reads its reasons from; add each "
            "entry to that literal instead"
            for line in table_writes(tree)
        ]
    return problems


def suite_defines(root: Path, suites: set[str], path: str, test: str) -> str | None:
    """Why a reference's suite does not define its test: the suite is no tracked suite, cannot be read, does not parse,
    or does not define the test as pytest collects one, each named with its reason; None when it does."""
    if path not in suites:
        return "which is no tracked suite"
    try:
        text = (root / path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        return f"whose suite cannot be read ({error})"
    try:
        tree = python_reader.parse(text, filename=path)
    except python_reader.PythonRefused as error:
        return f"whose suite does not parse ({error})"
    refused = catalogue_tests.refusal(tree, test)
    return None if refused is None else f"whose suite {refused}"


def catalogue_test_problems(root: Path, files: list[Path]) -> list[str]:
    """Each module-level CATALOGUE_TESTS that is no literal dictionary of texts, names a test its tracked suite does not
    define, or is written after its assignment, each module that binds NOT_READ but names no catalogue test, and that
    no module was read when none was, since a policy that read nothing found nothing."""
    modules = table_modules(root, files)
    if not modules:
        return [nothing_read("module", CATALOGUE_TESTS_TABLE)]
    problems: list[str] = []
    suites = {path.relative_to(root).as_posix() for path in files if path.suffix == ".py" and is_suite_name(path.name)}
    for _, name, tree in python_trees(modules, root, problems):
        declared = catalogue_tests.declared(tree)
        if declared is None:
            problems.append(
                f"{name} {CATALOGUE_TESTS_TABLE} must map each catalogue the module decides to the test that holds "
                f"it, as a literal dictionary of non-empty texts, each <suite path>{catalogue_tests.SEPARATOR}<test>"
            )
            declared = {}
        elif not declared and table_assignment(tree) is not None:
            problems.append(
                f"{name} binds {NOT_READ_TABLE} but names no catalogue test; map each catalogue it decides to the "
                f"test that holds it in {CATALOGUE_TESTS_TABLE}"
            )
        for catalogue, value in declared.items():
            found = catalogue_tests.reference(value)
            fault = (
                f"which is not <suite path>{catalogue_tests.SEPARATOR}<test>"
                if found is None
                else suite_defines(root, suites, *found)
            )
            if fault is not None:
                problems.append(
                    f"{name} {CATALOGUE_TESTS_TABLE} names {value} for {catalogue}, {fault}; name the test that "
                    "decides every entry of that catalogue"
                )
        problems += [
            f"{name}:{line} writes {CATALOGUE_TESTS_TABLE} after the assignment validation reads it from; add each "
            "entry to that literal instead"
            for line in table_writes(tree, CATALOGUE_TESTS_TABLE)
        ]
    return problems


def names_table(node: ast.expr, table: str = NOT_READ_TABLE) -> bool:
    """Whether an expression names a module's table, NOT_READ unless `table` names another: the name, or an attribute
    of that name on a module."""
    return (isinstance(node, ast.Name) and node.id == table) or (isinstance(node, ast.Attribute) and node.attr == table)


def table_assignment(tree: ast.Module, table: str = NOT_READ_TABLE) -> ast.stmt | None:
    """The module-level assignment module_allowance reads the table from: the first that binds the name."""
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(target, ast.Name) and target.id == table for target in targets):
                return node
    return None


def binds_table_name(scope: ast.AST, table: str = NOT_READ_TABLE) -> bool:
    """Whether a function's or a class's own body binds the name, making it a local one there rather than the table: a
    parameter of any kind, a type parameter, or a name stored or deleted.

    Limit: a name the body binds in any other way, by an except clause's `as`, an import, a nested function or class
    of that name, or a match pattern, is not read as binding it, so a write to that local reads as one to the table
    and is refused. No repository code binds NOT_READ so in a function or a class."""
    if table in type_parameter_names(scope):
        return True
    pending = list(ast.iter_child_nodes(scope))
    while pending:
        node = pending.pop()
        if isinstance(node, ast.arg) and node.arg == table:
            return True
        if isinstance(node, ast.Name) and node.id == table and isinstance(node.ctx, ast.Store | ast.Del):
            return True
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | ast.ClassDef):
            pending.extend(ast.iter_child_nodes(node))
    return False


def declares_table_global(scope: ast.AST, table: str = NOT_READ_TABLE) -> bool:
    return any(isinstance(node, ast.Global) and table in node.names for node in ast.walk(scope))


def written_expression(node: ast.AST) -> ast.expr | None:
    """What a node writes, where it may be the table: a name or attribute it binds or deletes, the container a
    subscript it stores or deletes indexes, or the dictionary a call of a method that changes one calls it on."""
    stored = isinstance(getattr(node, "ctx", None), ast.Store | ast.Del)
    if stored and isinstance(node, ast.Name | ast.Attribute):
        return node
    if stored and isinstance(node, ast.Subscript):
        return node.value
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr not in READING_METHODS:
        return node.func.value
    return None


def table_writes(tree: ast.Module, name: str = NOT_READ_TABLE) -> list[int]:
    """The line of each write to a module's table, NOT_READ unless `name` names another, after the assignment its
    entries are read from: a binding of the name at module level, or in a function that declares it global; a
    subscript stored or deleted; and a call of a method that changes a dictionary. The bare name is the table wherever
    Python resolves it to the module's: not in a function or a class whose own body binds it without declaring it
    global."""
    first = table_assignment(tree, name)
    held = set() if first is None else {id(target) for target in ast.walk(first)}
    lines: list[int] = []

    def table(node: ast.expr, table_here: bool) -> bool:
        return names_table(node, name) and (table_here or isinstance(node, ast.Attribute))

    def visit(node: ast.AST, table_here: bool, functions_inherit: bool) -> None:
        # A class's own names are not seen from the functions it defines, so a method resolves the bare name as the
        # scope around the class does: functions_inherit carries that past a class body.
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            inner = declares_table_global(node, name) or (functions_inherit and not binds_table_name(node, name))
            for child in ast.iter_child_nodes(node):
                visit(child, inner, inner)
            return
        if isinstance(node, ast.ClassDef):
            inner = declares_table_global(node, name) or (table_here and not binds_table_name(node, name))
            # A class's type parameter is seen from the functions it defines, as its other names are not.
            inherit = functions_inherit and name not in type_parameter_names(node)
            for child in ast.iter_child_nodes(node):
                visit(child, inner, inherit)
            return
        written = written_expression(node)
        if id(node) not in held and written is not None and table(written, table_here):
            lines.append(written.lineno)
        for child in ast.iter_child_nodes(node):
            visit(child, table_here, functions_inherit)

    visit(tree, True, True)
    return sorted(set(lines))


def later_comment_problems(root: Path, files: list[Path]) -> list[str]:
    """Each comment that leaves work for later, as path:line and the word, and that no file was read when none was,
    since a policy that read nothing found nothing."""
    paths = sorted((path for path in files if checked(root, path)), key=lambda path: path.relative_to(root).as_posix())
    if not paths:
        return [nothing_read("Python file", "later-comment")]
    problems: list[str] = []
    for path in paths:
        name = path.relative_to(root).as_posix()
        problems += [
            f"{name}:{token.start[0]} leaves {match.group(0)} in a comment; finish the work in this change, or file "
            "it as an issue and leave no comment"
            for token in file_comments(root, path, problems)
            if (match := LATER_COMMENT.search(token.string))
        ]
    return problems


# --- A suite's outcome that reads the runner: a clock duration in an assertion, or the user it runs as ------------

# The one probe of whether a permission can refuse the process, which alone may read the user it runs as, and the
# dotted name a suite's imports resolve a call of it to.
PROBE_HOME = "skills/ejryan89-skill-core/scripts/test_permission_denial.py"
PROBE = "test_permission_denial.can_deny_access"
# Helper modules a suite imports from beside it, read with the suites; the runner and the policies are not suites'
# helpers, and nothing under the fixture trees runs.
HELPER_ROOT = "tests"
UNREAD_HELPERS = ("tests/fixtures", "tests/validation", "tests/run_validation.py")
# The calls that read a clock, by the dotted name a module's imports resolve them to.
CLOCK_CALLS = frozenset(
    {
        *(
            f"time.{clock}{unit}"
            for clock in ("time", "monotonic", "perf_counter", "process_time", "thread_time")
            for unit in ("", "_ns")
        ),
        "datetime.datetime.now",
        "datetime.datetime.utcnow",
        "datetime.datetime.today",
        "datetime.date.today",
        "timeit.default_timer",
    }
)
# The calls whose value is itself a duration, or durations: timeit's runs of a statement, timed.
DURATION_CALLS = frozenset({"timeit.timeit", "timeit.repeat"})
# The calls whose value is a duration when any value they are given is one: a least, a most, a sum, or a rounding.
DURATION_FOLDS = frozenset(
    {"min", "max", "sum", "abs", "round", "float", "int", "sorted", "statistics.mean", "statistics.median"}
)
READING = "reading"
DURATION = "duration"
# The calls that read the user a process runs as, and the environment variables that name it.
USER_CALLS = frozenset(
    {
        "os.getuid",
        "os.geteuid",
        "os.getgid",
        "os.getegid",
        "os.getgroups",
        "os.getlogin",
        "getpass.getuser",
        "pwd.getpwuid",
    }
)
USER_VARIABLES = frozenset({"USER", "LOGNAME", "USERNAME"})
ENVIRONMENT_READS = frozenset({"os.environ.get", "os.getenv"})
# The calls that set a mode: os's take it second, a path's method first.
OS_MODE_CALLS = frozenset({"os.chmod", "os.lchmod", "os.fchmod"})
PATH_MODE_METHODS = frozenset({"chmod", "lchmod"})
# stat's permission bits a mode is read through, each spelled; a mode through any other name of stat is unread.
STAT_MODES = {
    "stat.S_ISUID": stat.S_ISUID,
    "stat.S_ISGID": stat.S_ISGID,
    "stat.S_ISVTX": stat.S_ISVTX,
    "stat.S_IRWXU": stat.S_IRWXU,
    "stat.S_IRUSR": stat.S_IRUSR,
    "stat.S_IWUSR": stat.S_IWUSR,
    "stat.S_IXUSR": stat.S_IXUSR,
    "stat.S_IRWXG": stat.S_IRWXG,
    "stat.S_IRGRP": stat.S_IRGRP,
    "stat.S_IWGRP": stat.S_IWGRP,
    "stat.S_IXGRP": stat.S_IXGRP,
    "stat.S_IRWXO": stat.S_IRWXO,
    "stat.S_IROTH": stat.S_IROTH,
    "stat.S_IWOTH": stat.S_IWOTH,
    "stat.S_IXOTH": stat.S_IXOTH,
    "stat.S_IREAD": stat.S_IREAD,
    "stat.S_IWRITE": stat.S_IWRITE,
    "stat.S_IEXEC": stat.S_IEXEC,
}
# The most modes a mode's reading follows through its choices before it reads the mode as unknown.
MODE_CHOICES = 64
# The runs a guard must skip: a Linux and a macOS run, as root, where the probe says no permission refuses it.
POSIX_RUNS = (
    {"sys.platform": "linux", "os.name": "posix", "platform.system": "Linux"},
    {"sys.platform": "darwin", "os.name": "posix", "platform.system": "Darwin"},
)


def runner_files(root: Path, files: Iterable[Path]) -> Iterator[tuple[Path, bool]]:
    """Each file the rule reads, with whether it is a suite: every suite under the checked Python, and each other
    Python module under tests/ but the runner, the policies, and the fixture trees."""
    for path in sorted(files, key=lambda path: path.relative_to(root).as_posix()):
        if not checked(root, path):
            continue
        name = path.relative_to(root).as_posix()
        if is_test_script(path):
            yield path, True
        elif posix_within(name, HELPER_ROOT) and not any(posix_within(name, unread) for unread in UNREAD_HELPERS):
            yield path, False


def _own_nodes(function: ast.AST) -> Iterator[ast.AST]:
    """Each node of a function's own body, leaving out the functions, lambdas, and classes it defines."""
    pending = list(ast.iter_child_nodes(function))
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | ast.ClassDef):
            pending.extend(ast.iter_child_nodes(node))


def _stronger(kind: str | None, other: str | None) -> str | None:
    """The stronger of two kinds: a duration over a reading over nothing."""
    return DURATION if DURATION in (kind, other) else (READING if READING in (kind, other) else None)


def _combined(operator: ast.operator, left: str | None, right: str | None) -> str | None:
    """The kind of a binary operation on two values: a reading less a reading is a duration, a reading moved by any
    other value is a reading still, as a deadline is, and a duration scaled or moved is a duration still."""
    if isinstance(operator, ast.Sub) and left == READING:
        return DURATION if right == READING else READING
    if isinstance(operator, ast.Add) and READING in (left, right):
        return READING
    if isinstance(operator, ast.Add | ast.Sub | ast.Mult | ast.Div | ast.FloorDiv | ast.Mod) and DURATION in (
        left,
        right,
    ):
        return DURATION
    return None


class _ClockReading:
    """The kind of each value a module's functions compute from a clock, each function read on its own and a call of
    a function the module defines taking the kind of what that function returns.

    Each round reads every function with the return kinds the round before settled, and the reading ends when a round
    returns what the one before did. No round joins its kinds with an earlier one's: a reading less a reading is a
    duration but a reading less a duration is a reading, so a kind one round gives a call on its way to settling
    would otherwise stay. A chain of calls settles in as many rounds as it is deep. A function is known by its bare
    name, so functions that share a name, nested in different tests or methods of different classes, take the
    strongest kind any of them returns. Recursion, or functions that share a name, can bring back an earlier round
    without settling; the rounds of that cycle are then joined, so each function takes the strongest kind any of them
    gave it. Stated limit, a form no suite writes, since no function a suite or helper defines returns a clock kind: a
    name bound to a reading less a call of such a function, one sharing a name or in such a cycle, takes the merged or
    joined kind's difference, which may be a reading where the function called returns a reading, so an assertion on
    that name passes; the call itself in an assertion is refused, since its kind is the duration."""

    def __init__(self, tree: ast.Module, resolver: CallableResolver) -> None:
        self.resolver = resolver
        self.functions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)]
        self.returns: dict[str, str] = {}
        self.kinds: dict[int, dict[str, str]] = {}
        rounds: list[dict[str, str]] = [self.returns]
        while (returned := self._round()) != self.returns:
            if returned in rounds:
                joined: dict[str, str] = {}
                for earlier in rounds[rounds.index(returned) :]:
                    for name, kind in earlier.items():
                        joined[name] = _stronger(joined.get(name), kind) or kind
                self.returns = joined
                self._round()
                return
            rounds.append(returned)
            self.returns = returned

    def _round(self) -> dict[str, str]:
        """The kind each function returns, every function read with the return kinds the round before settled, and
        the kinds of the names each one assigns, kept for the assertions it holds."""
        returns: dict[str, str] = {}
        for function in self.functions:
            kinds = self._kinds(function)
            self.kinds[id(function)] = kinds
            returned: str | None = None
            for node in _own_nodes(function):
                if isinstance(node, ast.Return) and node.value is not None:
                    returned = _stronger(returned, self.kind(node.value, kinds))
            if returned:
                returns[function.name] = _stronger(returned, returns.get(function.name)) or returned
        return returns

    def _kinds(self, function: ast.AST) -> dict[str, str]:
        """The kind of each name and attribute a function assigns, read until no assignment changes one."""
        kinds: dict[str, str] = {}
        changed = True
        while changed:
            changed = False
            for target, value in self._assignments(function, kinds):
                for name in _target_names(target):
                    kind = _stronger(kinds.get(name), value)
                    if kind and kind != kinds.get(name):
                        kinds[name] = kind
                        changed = True
        return kinds

    def _assignments(self, function: ast.AST, kinds: dict[str, str]) -> Iterator[tuple[ast.expr, str | None]]:
        """Each target a function's own body assigns, with the kind of the value it takes, in the order the source
        writes them: an augmented assignment reads its target's kind as the statements before it leave it, so a
        reading less a name not yet read is never taken for a deadline the target then keeps."""
        for node in sorted(_own_nodes(function), key=_source_order):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    yield target, self.kind(node.value, kinds)
            elif isinstance(node, ast.AnnAssign | ast.NamedExpr) and node.value is not None:
                yield node.target, self.kind(node.value, kinds)
            elif isinstance(node, ast.AugAssign):
                yield node.target, _combined(node.op, self.kind(node.target, kinds), self.kind(node.value, kinds))
            elif isinstance(node, ast.For | ast.AsyncFor | ast.comprehension):
                yield node.target, self.kind(node.iter, kinds)

    def kind(self, node: ast.AST, kinds: dict[str, str]) -> str | None:
        """Whether a value is a clock reading, a duration between two, or neither."""
        if isinstance(node, ast.Call):
            return self._call_kind(node, kinds)
        if isinstance(node, ast.Name | ast.Attribute):
            return kinds.get(ast.unparse(node))
        if isinstance(node, ast.BinOp):
            return _combined(node.op, self.kind(node.left, kinds), self.kind(node.right, kinds))
        if isinstance(node, ast.UnaryOp):
            return self.kind(node.operand, kinds)
        if isinstance(node, ast.IfExp):
            return _stronger(self.kind(node.body, kinds), self.kind(node.orelse, kinds))
        if isinstance(node, ast.NamedExpr | ast.Starred):
            return self.kind(node.value, kinds)
        if isinstance(node, ast.GeneratorExp | ast.ListComp | ast.SetComp):
            return self.kind(node.elt, kinds)
        if isinstance(node, ast.Subscript):
            return self.kind(node.value, kinds)
        return self._held_kind(node, kinds)

    def _held_kind(self, node: ast.AST, kinds: dict[str, str]) -> str | None:
        """A display's kind: a duration when one of its items is one, so an item taken from it is still one; a
        reading it holds stays a value of its own, as a clock time recorded in a document is, which a comparison of
        the document never compares as a duration."""
        if isinstance(node, ast.Tuple | ast.List | ast.Set):
            items: list[ast.expr] = list(node.elts)
        elif isinstance(node, ast.Dict):
            items = list(node.values)
        else:
            return None
        return DURATION if any(self.kind(item, kinds) == DURATION for item in items) else None

    def _call_kind(self, call: ast.Call, kinds: dict[str, str]) -> str | None:
        name = self.resolver.name(call.func)
        if name in CLOCK_CALLS:
            return READING
        if name in DURATION_CALLS:
            return DURATION
        if name in DURATION_FOLDS:
            folded: str | None = None
            for argument in call.args:
                folded = _stronger(folded, self.kind(argument, kinds))
            return folded
        if isinstance(call.func, ast.Name):
            return self.returns.get(call.func.id)
        return None


def _source_order(node: ast.AST) -> tuple[int, int]:
    """Where a node starts in its source, a comprehension's clause at its iterable."""
    placed = node.iter if isinstance(node, ast.comprehension) else node
    return getattr(placed, "lineno", 0), getattr(placed, "col_offset", 0)


def _target_names(target: ast.expr) -> list[str]:
    """The names and attributes an assignment's target binds, each item of a tuple or list target taking the whole
    value's kind."""
    if isinstance(target, ast.Tuple | ast.List):
        return [name for item in target.elts for name in _target_names(item)]
    if isinstance(target, ast.Starred):
        return _target_names(target.value)
    return [ast.unparse(target)] if isinstance(target, ast.Name | ast.Attribute) else []


def _assertion_name(call: ast.Call) -> str:
    """The last name of a call's function, which starts with `assert` for an assertion."""
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return call.func.id if isinstance(call.func, ast.Name) else ""


def _holds_a_duration(node: ast.AST, reading: _ClockReading, kinds: dict[str, str]) -> bool:
    """Whether a node or any expression under it is a clock duration."""
    return any(isinstance(held, ast.expr) and reading.kind(held, kinds) == DURATION for held in ast.walk(node))


INDIRECTION_ALLOWED = {
    "_message_position": "reads the signature of the unittest.TestCase assertion a call names, to find where it "
    "takes its message, and runs no code by its name",
    "policy_modules": "imports each policy module by the name POLICY_MODULES gives it in the runner, the module the "
    "runner itself imports, so the empty-listing policy calls the policies the runner runs",
    "_verdicts": "reads the functions a policy module defines, which the empty-listing policy exists to call",
    "_module_table": "reads a policy module's own EMPTY_LISTING_ALLOWED or EMPTY_LISTING_SEEDS table by its name",
}


@functools.cache
def _message_position(name: str) -> int | None:
    """Where a unittest assertion of this name takes its message among the arguments a call passes by position, or
    None for a name unittest's TestCase does not define with a message."""
    method = getattr(unittest.TestCase, name, None)
    if not callable(method):
        return None
    parameters = [
        parameter.name
        for parameter in inspect.signature(method).parameters.values()
        if parameter.kind in (parameter.POSITIONAL_ONLY, parameter.POSITIONAL_OR_KEYWORD)
    ][1:]
    return parameters.index("msg") if "msg" in parameters else None


def _judged(node: ast.AST) -> list[ast.expr]:
    """What an assertion judges, its message aside: an assert statement's test, or an assertion call's arguments but
    the `msg` keyword and the argument a unittest assertion takes as its message by position; nothing for any other
    node. A message reports what it holds."""
    if isinstance(node, ast.Assert):
        return [node.test]
    if not isinstance(node, ast.Call) or not _assertion_name(node).startswith("assert"):
        return []
    position = _message_position(_assertion_name(node))
    positional = [argument for index, argument in enumerate(node.args) if index != position]
    return [*positional, *(keyword.value for keyword in node.keywords if keyword.arg != "msg")]


def duration_assertions(tree: ast.Module) -> list[int]:
    """The line of each assertion in a module that holds a clock duration: an assert statement whose test holds one
    anywhere, or an assertion call given an argument, by position or by keyword, that holds one, its message
    aside."""
    reading = _ClockReading(tree, CallableResolver(tree))
    return sorted(
        {
            node.lineno
            for function in reading.functions
            for node in _own_nodes(function)
            if isinstance(node, ast.stmt | ast.expr)
            and any(_holds_a_duration(judged, reading, reading.kinds[id(function)]) for judged in _judged(node))
        }
    )


def clock_problems(root: Path, files: list[Path]) -> list[str]:
    """Each assertion in a suite, or a helper module under tests/, that holds a clock duration, and that no such file
    was read when none was."""
    paths = [path for path, _ in runner_files(root, files)]
    if not paths:
        return [nothing_read("suite or helper module", "clock")]
    problems: list[str] = []
    for _, name, tree in python_trees(paths, root, problems):
        problems += [
            f"{name}:{line} holds a clock duration in an assertion, a verdict a loaded runner skews; count the "
            "reading's steps or the characters it reads, move a test clock through the code's own seam, or assert "
            "the condition the limit stands for"
            for line in duration_assertions(tree)
        ]
    return problems


def _literal_text(node: ast.AST | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def user_reads(tree: ast.Module, resolver: CallableResolver) -> list[tuple[int, str]]:
    """Each read of the user a module runs as: a call that reads it, and a read of an environment variable naming
    it, each with its line and what it reads."""
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = resolver.name(node.func)
            if name in USER_CALLS:
                found.append((node.lineno, name))
            elif name in ENVIRONMENT_READS and node.args and _literal_text(node.args[0]) in USER_VARIABLES:
                found.append((node.lineno, f"{name}({_literal_text(node.args[0])})"))
        elif (
            isinstance(node, ast.Subscript)
            and isinstance(node.ctx, ast.Load)
            and resolver.name(node.value) == "os.environ"
            and _literal_text(node.slice) in USER_VARIABLES
        ):
            found.append((node.lineno, f"os.environ[{_literal_text(node.slice)}]"))
    return found


def mode_set(call: ast.Call, resolver: CallableResolver) -> tuple[bool, ast.expr | None]:
    """Whether a call sets a mode, os's taking it second and a path's method first, and the mode it sets, None when
    this reading cannot find it."""
    name = resolver.name(call.func)
    if name in OS_MODE_CALLS:
        position = 1
    elif isinstance(call.func, ast.Attribute) and call.func.attr in PATH_MODE_METHODS and not name.startswith("os."):
        position = 0
    else:
        return False, None
    keyword = next((keyword.value for keyword in call.keywords if keyword.arg == "mode"), None)
    return True, call.args[position] if len(call.args) > position else keyword


class _ModeReading:
    """The values a mode may take, read through int literals, stat's permission bits, the bitwise operators, an
    if-expression, and the names a module or the function setting it binds to such a value, or a loop of theirs over a
    literal tuple or list of them; None for a mode read through anything else, a name bound in terms of itself, alone
    or through another, included."""

    def __init__(self, tree: ast.Module, resolver: CallableResolver) -> None:
        self.resolver = resolver
        self.module = tree
        # Each name's values in the scope it is read in, read once; a name met again under its own reading, a cycle,
        # reads as unread.
        self.bound: MemoizedWalk[tuple[ast.AST, str], frozenset[int] | None] = MemoizedWalk(self._bound, None)

    def values(self, node: ast.AST, scope: ast.AST) -> frozenset[int] | None:
        if isinstance(node, ast.Constant) and type(node.value) is int:
            return frozenset({node.value})
        name = self.resolver.name(node) if isinstance(node, ast.Name | ast.Attribute) else ""
        if name in STAT_MODES:
            return frozenset({STAT_MODES[name]})
        if isinstance(node, ast.Name):
            return self.bound((scope, node.id))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Invert):
            operand = self.values(node.operand, scope)
            return None if operand is None else frozenset(~value for value in operand)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr | ast.BitAnd | ast.BitXor):
            return self._combined(node, scope)
        if isinstance(node, ast.IfExp):
            body, orelse = self.values(node.body, scope), self.values(node.orelse, scope)
            return None if body is None or orelse is None else body | orelse
        return None

    def _combined(self, node: ast.BinOp, scope: ast.AST) -> frozenset[int] | None:
        left, right = self.values(node.left, scope), self.values(node.right, scope)
        if left is None or right is None or len(left) * len(right) > MODE_CHOICES:
            return None
        operations = {ast.BitOr: int.__or__, ast.BitAnd: int.__and__, ast.BitXor: int.__xor__}
        operation = operations[type(node.op)]
        return frozenset(operation(one, other) for one in left for other in right)

    def _bound(
        self, key: tuple[ast.AST, str], _walk: MemoizedWalk[tuple[ast.AST, str], frozenset[int] | None]
    ) -> frozenset[int] | None:
        """The values a name takes from what the setting function and the module bind it to, or None when one of its
        bindings is not a value this reading follows, or it has none, or it is bound in terms of itself, which
        self.bound answers as None."""
        scope, name = key
        found: set[int] = set()
        bound = False
        for owner, nodes in ((scope, _own_nodes(scope)), (self.module, iter(self.module.body))):
            for node in nodes:
                for value in self._bindings(node, name):
                    bound = True
                    values = self.values(value, owner)
                    if values is None:
                        return None
                    found |= values
        return frozenset(found) if bound else None

    @staticmethod
    def _bindings(node: ast.AST, name: str) -> list[ast.expr]:
        """The values one statement binds a name to: an assignment's value, or each item of a literal a loop goes
        over; a binding of any other shape is a value no reading follows, the loop's iterable itself."""
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return [node.value]
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == name:
            return [node.value] if node.value is not None else []
        if isinstance(node, ast.For) and isinstance(node.target, ast.Name) and node.target.id == name:
            return list(node.iter.elts) if isinstance(node.iter, ast.Tuple | ast.List) else [node.iter]
        return []


def refuses_only_another_user(mode: int) -> bool:
    """Whether a mode refuses its owner something root is never refused on Linux and macOS: a read, or, with the
    owner's execute bit that a folder is entered by, a change in it. A mode that only clears the write bit of a file,
    a read-only mark, is left alone: the repository's readers judge it by its bits, and Windows reads it as the file's
    read-only attribute, which binds every user."""
    return not mode & stat.S_IRUSR or (not mode & stat.S_IWUSR and bool(mode & stat.S_IXUSR))


class _Guard:
    """Whether a function or class skips a Linux and a macOS run as root: a conditional skip decorating it, written
    there or bound to a name at module level, whose condition reads the platform and the probe alone and is decided
    toward a skip on each such run."""

    def __init__(self, tree: ast.Module, resolver: CallableResolver) -> None:
        self.resolver = resolver
        self.bound = {
            target.id: node.value
            for node in tree.body
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)
            for target in node.targets
            if isinstance(target, ast.Name)
        }

    def skips_root(self, owner: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> bool:
        return any(self._skips(decorator, owner) for decorator in owner.decorator_list)

    def _skips(self, decorator: ast.expr, owner: ast.AST) -> bool:
        call = self.bound.get(decorator.id) if isinstance(decorator, ast.Name) else decorator
        if not isinstance(call, ast.Call) or not call.args:
            return False
        skip = self.resolver.name(call.func)
        if skip not in CONDITIONAL_SKIPS:
            return False
        if skip == "pytest.mark.skipif" and not (
            isinstance(owner, ast.ClassDef) or getattr(owner, "name", "").startswith("test")
        ):
            return False
        skipped_when = not skip.endswith("skipUnless")
        return all(self.decided(call.args[0], run) is skipped_when for run in POSIX_RUNS)

    def decided(self, node: ast.expr, run: dict[str, str]) -> bool | None:
        """A condition's value on a run, or None for a condition that reads anything but the platform and the
        probe."""
        if isinstance(node, ast.Constant) and isinstance(node.value, bool):
            return node.value
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            operand = self.decided(node.operand, run)
            return None if operand is None else not operand
        if isinstance(node, ast.BoolOp):
            values = [self.decided(value, run) for value in node.values]
            if None in values:
                return None
            return any(values) if isinstance(node.op, ast.Or) else all(values)
        if isinstance(node, ast.Call) and not node.args and self.resolver.name(node.func) == PROBE:
            return False
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            return self._compared(node.left, node.ops[0], node.comparators[0], run)
        return None

    def _platform(self, node: ast.expr, run: dict[str, str]) -> str | None:
        if isinstance(node, ast.Call):
            name = self.resolver.name(node.func) if not node.args else ""
        else:
            name = self.resolver.name(node)
        return run.get(name)

    def _compared(self, left: ast.expr, operator: ast.cmpop, right: ast.expr, run: dict[str, str]) -> bool | None:
        platform = self._platform(left, run)
        if platform is None or not is_text(right):
            return None
        texts = python_reader.literal(right)
        if isinstance(operator, ast.Eq | ast.NotEq):
            return (platform == texts) is isinstance(operator, ast.Eq)
        if isinstance(operator, ast.In | ast.NotIn):
            return (platform in texts) is isinstance(operator, ast.In)
        return None


def _parents(tree: ast.Module) -> dict[int, ast.AST]:
    return {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}


def _owners(
    node: ast.AST, parents: dict[int, ast.AST]
) -> Iterator[ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef]:
    """Each function and class that holds a node, the innermost first."""
    while id(node) in parents:
        node = parents[id(node)]
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            yield node


def mode_denials(tree: ast.Module, resolver: CallableResolver) -> list[tuple[int, str]]:
    """Each mode a module sets that refuses only a user other than root, or that this reading cannot follow, outside a
    function or class that skips a run as root, with its line and the mode as the source spells it."""
    parents = _parents(tree)
    modes = _ModeReading(tree, resolver)
    guard = _Guard(tree, resolver)
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        sets, mode = mode_set(node, resolver)
        if not sets:
            continue
        owners = list(_owners(node, parents))
        values = None if mode is None else modes.values(mode, owners[0] if owners else tree)
        if values is not None and not any(refuses_only_another_user(value) for value in values):
            continue
        if not any(guard.skips_root(owner) for owner in owners):
            found.append((node.lineno, "an unread mode" if mode is None else ast.unparse(mode)))
    return found


def user_problems(root: Path, files: list[Path]) -> list[str]:
    """Each read of the user in a suite or a helper module under tests/, and each mode a suite sets that refuses only
    a user other than root outside a skip on the probe, but in the probe's own home, and that no such file was read
    when none was."""
    read = [
        (path, suite) for path, suite in runner_files(root, files) if path.relative_to(root).as_posix() != PROBE_HOME
    ]
    if not read:
        return [nothing_read("suite or helper module", "user")]
    problems: list[str] = []
    suites = {path for path, suite in read if suite}
    for path, name, tree in python_trees([path for path, _ in read], root, problems):
        resolver = CallableResolver(tree)
        problems += [
            f"{name}:{line} reads the user it runs as with {what}, so its outcome depends on who runs it; patch the "
            f"user, or leave the case out by {PROBE} in {PROBE_HOME}"
            for line, what in user_reads(tree, resolver)
        ]
        if path in suites:
            problems += [
                f"{name}:{line} sets the mode {mode}, which refuses root nothing on Linux and macOS, so the test's "
                f"outcome depends on who runs it; decorate the test, or the helper that sets it, with a skip on "
                f"{PROBE}, or set a mode every user is refused or granted alike"
                for line, mode in mode_denials(tree, resolver)
            ]
    return problems


# A policy over a listing of files reads what its own filter keeps of it, and one whose filter kept nothing found
# nothing, so it says so in place of the pass a clean listing gets. Each function a policy module defines whose first
# parameter is root, whose second is a list, Sequence, or Iterable of Path, whose every later parameter has a default,
# and which returns list[str], the lines a verdict gives, is called with an empty listing in a throwaway root, whatever
# its name. One that takes no listing walks the repository itself, so each such function whose name ends in `_problems`
# is called on an empty repository in its place, and one that stops there at a file it reads by a fixed name refuses it,
# since a run that lacks the file never passes. A function whose listing names no Path in its annotation is not called,
# nor a selector that returns the paths it keeps, or, taking only root, the names it finds.
# A module states an empty answer that is right beside the code, as EMPTY_LISTING_ALLOWED = {function: reason}, and
# each repository file a policy reads by its fixed name before its listing as EMPTY_LISTING_SEEDS =
# {function: (path, ...)}, which the probe copies from the checkout into the throwaway root. A table that is not a
# dictionary, a reason that is not text, and a seed that is not a path or a tuple of paths are refused, never read as
# empty.
# Stated limit: the probe gives each policy the empty listing only, so a policy that refuses an empty listing before
# its filter and passes one its filter empties is not seen here; that case is held by each policy's own filter row,
# a row in its suite listing a file its filter leaves out, and a new policy over a listing adds one.
# Stated limit: a policy that raises on the empty listing, or raises anything but a missing file on the empty
# repository, leaves this with a note naming it rather than giving a line of its own, so the check fails at the first
# such policy and reads the ones after it once that is fixed.
# Stated limits: a policy that walks the repository itself and refuses an empty one for a fixed file it lacks is not
# seen to pass a listing it walks later, and one that needs another argument, as script_language_problems does, is not
# called.
EMPTY_LISTING_ALLOWANCE = "EMPTY_LISTING_ALLOWED"
EMPTY_LISTING_SEEDS_TABLE = "EMPTY_LISTING_SEEDS"
VERDICT = "list[str]"
ROOT_POLICY_SUFFIX = "_problems"
PATH_LISTING = re.compile(
    r"(?:list|(?:collections\.abc\.|typing\.)?(?:Sequence|Iterable))\[(?:pathlib\.)?Path\](?: \| None)?"
)


def policy_modules(root: Path) -> list[ModuleType]:
    """The policy modules the runner runs in its own process, from POLICY_MODULES in the runner, each imported by its
    name, as the runner imports it."""
    return [importlib.import_module(path.stem) for path in policy_module_files(root)[1:]]


def _annotation(annotation: object) -> str:
    return annotation if isinstance(annotation, str) else repr(annotation)


def _verdicts(module: ModuleType) -> Iterator[tuple[str, Callable[..., object], list[inspect.Parameter]]]:
    """Each function a module defines that takes root first and returns a verdict's lines, by its name, in the module's
    order, with the parameters after root."""
    for name, value in vars(module).items():
        if not (inspect.isfunction(value) and value.__module__ == module.__name__):
            continue
        signature = inspect.signature(value)
        parameters = list(signature.parameters.values())
        if _annotation(signature.return_annotation) == VERDICT and parameters and parameters[0].name == "root":
            yield name, value, parameters[1:]


def _defaulted(parameters: Iterable[inspect.Parameter]) -> bool:
    return all(parameter.default is not inspect.Parameter.empty for parameter in parameters)


def listing_policies(module: ModuleType) -> list[tuple[str, Callable[..., object]]]:
    """Each policy over a listing of files that a module defines, by its name, in the module's order."""
    return [
        (name, policy)
        for name, policy, rest in _verdicts(module)
        if rest and PATH_LISTING.fullmatch(_annotation(rest[0].annotation)) and _defaulted(rest[1:])
    ]


def root_policies(module: ModuleType) -> list[tuple[str, Callable[..., object]]]:
    """Each policy a module defines that walks the repository itself, by its name, in the module's order."""
    listing = dict(listing_policies(module))
    return [
        (name, policy)
        for name, policy, rest in _verdicts(module)
        if name not in listing and name.endswith(ROOT_POLICY_SUFFIX) and _defaulted(rest)
    ]


def _empty_repository_answer(policy: Callable[..., object]) -> object:
    """What a policy that walks the repository itself answers an empty one with, or None when it stops at a file it
    reads by a fixed name, which an empty repository lacks."""
    with tempfile.TemporaryDirectory(prefix="empty-repository-") as temporary:
        probe = Path(temporary).resolve()
        git_output(probe, "init", "--quiet")
        try:
            return policy(probe)
        except FileNotFoundError:
            return None


def _empty_listing_answer(root: Path, policy: Callable[..., object], seeds: Iterable[str]) -> object:
    """What a policy answers an empty listing with, in a throwaway root that holds only its seeds."""
    with tempfile.TemporaryDirectory(prefix="empty-listing-") as temporary:
        probe = Path(temporary)
        for seed in seeds:
            (probe / seed).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / seed, probe / seed)
        return policy(probe, [])


def _module_table(module: ModuleType, table: str, problems: list[str]) -> dict[str, object]:
    """A module's table by its name, empty when the module has none; one that is not a dictionary keyed by text is
    refused in problems and read as empty."""
    value = vars(module).get(table, {})
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        return value
    problems.append(f"{module.__name__}: {table} is not a dictionary keyed by function name, so none of it is read")
    return {}


def empty_listing_problems(root: Path, modules: Iterable[ModuleType] | None = None) -> list[str]:
    """Each policy, in the runner's policy modules or the modules given, that answers an empty listing of files, or an
    empty repository it walks itself, with no problem, the answer files it read in full and found clean get, unless its
    module's EMPTY_LISTING_ALLOWED states why, and each entry of either table that sanctions nothing. A policy over a
    listing that raises there raises out of this, with a note naming it, so the check fails rather than passes."""
    problems: list[str] = []
    for module in policy_modules(root) if modules is None else modules:
        allowed = _module_table(module, EMPTY_LISTING_ALLOWANCE, problems)
        seeds = _module_table(module, EMPTY_LISTING_SEEDS_TABLE, problems)
        policies = dict(listing_policies(module))
        walkers = dict(root_policies(module))
        where = module.__name__
        problems += [
            f"{where}: {EMPTY_LISTING_ALLOWANCE} gives {name} no reason, so it sanctions nothing"
            for name, reason in allowed.items()
            if not isinstance(reason, str) or not reason.strip()
        ]
        for name, policy in policies.items():
            named = seeds.get(name, ())
            if not isinstance(named, tuple):
                problems.append(
                    f"{where}: {EMPTY_LISTING_SEEDS_TABLE} gives {name} {named!r}, which is no tuple of paths"
                )
                continue
            files = list(named)
            refusals = [
                (
                    seed,
                    "is no repository path" if not isinstance(seed, str) else file_presence.refusal_reason(root / seed),
                )
                for seed in files
            ]
            refused = next(((seed, reason) for seed, reason in refusals if reason is not None), None)
            if refused is not None:
                problems.append(
                    f"{where}: {EMPTY_LISTING_SEEDS_TABLE} names {refused[0]!r} for {name}, which {refused[1]}"
                )
                continue
            try:
                answer = _empty_listing_answer(root, policy, files)
            except Exception as error:
                # A raise is no answer; it fails the check, naming the policy, rather than passing for one.
                error.add_note(
                    f"{where}.{name} raised on an empty listing in a throwaway root; name each repository file it "
                    f"reads by a fixed name in {EMPTY_LISTING_SEEDS_TABLE}"
                )
                raise
            problems += _answer_problems(where, name, answer, "listing", name in allowed)
        for name, policy in walkers.items():
            try:
                answer = _empty_repository_answer(policy)
            except Exception as error:
                error.add_note(f"{where}.{name} raised on an empty repository in a throwaway root")
                raise
            problems += _answer_problems(where, name, answer, "repository", name in allowed)
        problems += [
            f"{where}: {EMPTY_LISTING_ALLOWANCE} names {name}, which is no policy this check calls"
            for name in allowed
            if name not in policies and name not in walkers
        ]
        problems += [
            f"{where}: {EMPTY_LISTING_SEEDS_TABLE} names {name}, which is no policy over a listing of files"
            for name in seeds
            if name not in policies
        ]
    return problems


def _answer_problems(where: str, name: str, answer: object, given: str, allowed: bool) -> list[str]:
    """The problem with a policy's answer to an empty listing or repository, `given`: no problem with no allowance, or a
    refusal with one."""
    if answer == [] and not allowed:
        return [
            f"{where}.{name} answers an empty {given} with no problem, as it answers a {given} it read and found "
            "clean; return validation_support.nothing_read once its filter keeps nothing, or state why in "
            f"{EMPTY_LISTING_ALLOWANCE}"
        ]
    if answer != [] and allowed:
        return [
            f"{where}: {EMPTY_LISTING_ALLOWANCE} names {name}, which refuses an empty {given}, so the entry "
            "sanctions nothing"
        ]
    return []


class WorkaroundPolicies(unittest.TestCase):
    def test_repository_skips_no_test_and_expects_no_failure(self) -> None:
        self.assertEqual([], skip_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_repository_gives_every_catalogue_entry_left_unread_its_reason(self) -> None:
        self.assertEqual([], not_read_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_repository_names_a_test_its_suite_defines_for_every_catalogue_a_module_decides(self) -> None:
        self.assertEqual([], catalogue_test_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_repository_leaves_no_work_for_later_in_a_comment(self) -> None:
        self.assertEqual([], later_comment_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_repository_holds_no_clock_duration_in_a_suite_s_assertion(self) -> None:
        self.assertEqual([], clock_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_repository_suites_read_no_user_and_set_no_mode_only_another_user_is_refused_unguarded(self) -> None:
        self.assertEqual([], user_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_repository_policies_refuse_an_empty_listing_rather_than_pass_it(self) -> None:
        self.assertEqual([], empty_listing_problems(REPOSITORY_ROOT))
