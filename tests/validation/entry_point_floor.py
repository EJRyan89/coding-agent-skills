"""Every entry point refuses a Python older than the floor before it runs anything that needs a newer one.

ejryan89-skill-core's python_floor module declares the floor and refuses an older interpreter when it is imported,
naming the floor and the interpreter's version, and console imports it first, so an entry point refuses it at its
`from console import run_main`. An entry point is what tests/validation/exit_tables.py reads as one, a module whose
`__main__` block calls run_main; skill_scripts.py's console_setup_problems refuses a `__main__` block that does not
start with that call and gives no reason. A stated limit of both: a program with no `__main__` block, whose top-level
statements are the program, is read by neither, since a module that only defines things may run such statements too, as
python_floor does. The policy holds:

- each entry point's module-level statements before its `from console import run_main` to its docstring, `from
  __future__ import ...`, `import sys`, `from pathlib import ...` of pathlib's classes, and one statement that puts
  ejryan89-skill-core's scripts on sys.path, `sys.path.insert(0, ...)` with a path built only from `__file__`, `Path`,
  `str`, `resolve`, `parent`, `parents`, `/`, and string literals that name `ejryan89-skill-core` and `scripts`.
  Anything else there runs on the older Python before the check: a standard-library import, which may name what that
  Python lacks, as `from typing import override` does; an ejryan89-skill-core module, whose body and imports run with
  it, as `from skill_roots import sibling_scripts` does; any other path statement or assignment. Each is named by its
  line, and an entry point with no module-level `from console import run_main` fails. One whose caller answers
  exceptions alone may make the floor's refusal one, with that import alone in a `try` whose one handler is `except
  SystemExit as <name>: raise RuntimeError(...) from <name>`, and says why beside it, as `FLOOR_ALLOWED =
  {"SystemExit": reason}`; a table no such `try` uses fails;
- each entry point, console.py, and python_floor.py to OLDEST_GRAMMAR's grammar, since Python compiles a whole file
  before it runs its first line, so a newer construct anywhere in one fails on an older Python before the check. The
  parse accepts an f-string only Python 3.12 parses, so its tokens are read for one: inside a replacement field, a
  backslash outside a format's literal text, the f-string's own quote, a comment, a line break when the f-string is
  single-quoted, anything between a conversion's letter and the `:` or `}` after it, or a field inside a format's field;
- the repository to at least one entry point, so a scan that finds none is never read as every one passing;
- console.py's first statement after its docstring and `__future__` to `import python_floor`, so none of its other
  imports runs first; console's later imports, flat_text among them, therefore never run on an older Python, and only
  console.py itself must compile there;
- python_floor.py's own body, which does run there, to importing sys alone, so it names no newer standard-library
  module or typing name, to `from __future__ import annotations`, which leaves an annotation unevaluated, and to no `|`
  or `|=` outside an annotation, so it builds no union at run time; every one it holds there is read as one.

The policy reads no further than that closure: a module an entry point or console imports after the check runs
only once the floor has passed, so widening the closure would hold code to a grammar nothing older ever runs.

Stated limits, each failing closed, with a SyntaxError, a TypeError, or an AttributeError before anything runs:
- `ast.parse(feature_version=...)` is best-effort, as Python's documentation says: a construct the parse accepts as
  OLDEST_GRAMMAR's grammar but that version's own parser refuses fails to compile there, before the refusal. The
  suite's stand-in sets sys.version_info on the running interpreter, so it holds the order the check runs in, not the
  grammar.
- An interpreter older than OLDEST_GRAMMAR may fail to compile an entry point before it reaches the check.
- A call in python_floor.py of a standard-library function newer than the interpreter that runs it is not read, nor is
  a built-in type subscripted outside an annotation, as `tuple[int, ...]`, which parses as OLDEST_GRAMMAR's grammar
  but which Python 3.8 cannot evaluate.
"""

from __future__ import annotations

import ast
import io
import tokenize
import unittest
from dataclasses import dataclass, field
from pathlib import Path

import python_reader
from exit_tables import SKILL_CORE_SCRIPTS, entry_points
from skill_roots import SKILL_CORE
from validation_support import REPOSITORY_ROOT, UnreadablePython, module_allowance, parse_python, python_source

CONSOLE = SKILL_CORE_SCRIPTS / "console.py"
FLOOR = SKILL_CORE_SCRIPTS / "python_floor.py"
FLOOR_MODULE = FLOOR.stem
# The oldest grammar an entry point, console, and the floor module parse as: the oldest Python an entry point refuses
# by name rather than failing to compile on it.
OLDEST_GRAMMAR = (3, 8)
# How deep a Python before 3.12 reads replacement fields: a field, and one inside its format.
FIELD_DEPTH = 2
# The one import that checks the floor, and what may run before it.
CHECK_MODULE, CHECK_NAME = "console", "run_main"
CHECK = f"from {CHECK_MODULE} import {CHECK_NAME}"
# The table that sanctions a `try` turning the floor's refusal into an exception, and its one key.
FLOOR_ALLOWANCE = "FLOOR_ALLOWED"
REFUSAL = "SystemExit"
PATH_CALLS = frozenset({"str", "Path"})
PATH_ATTRIBUTES = frozenset({"resolve", "parent", "parents"})
PATH_NAMES = frozenset({"__file__", "Path", "str"})
# The pathlib classes a statement before the check may import, each in every Python 3 the policy names.
PATHLIB_NAMES = frozenset({"Path", "PurePath", "PurePosixPath", "PureWindowsPath", "PosixPath", "WindowsPath"})


@dataclass
class _Field:
    """A replacement field being read: where its text begins, the brackets open in it, where its conversion begins once
    its `!` is read, and where its format begins once its `:` is."""

    start: tuple[int, int]
    brackets: int = 0
    conversion_at: tuple[int, int] | None = None
    format_at: tuple[int, int] | None = None


@dataclass
class _FString:
    """An f-string being read: its quote, and its open replacement fields, each inside the format of the one before."""

    quote: str
    fields: list[_Field] = field(default_factory=list)


def _newer_f_strings(source: str) -> list[tuple[int, str]]:
    """The line of each replacement field no Python before 3.12 parses, and what it holds, for source that parses.

    An older Python reads an f-string as one string token, then each field's text: so the text holds no quote that
    would end the token, no line break in a single-quoted one, no backslash or comment, and no third level of fields.
    """
    lines = io.StringIO(source).readlines()
    found: dict[tuple[int, str], None] = {}
    strings: list[_FString] = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.FSTRING_START:
            strings.append(_FString(token.string.lstrip("fFrR")))
        elif not strings:
            continue
        elif token.type == tokenize.FSTRING_END:
            strings.pop()
        elif token.type == tokenize.COMMENT:
            found[token.start[0], "holds a comment inside a replacement field"] = None
        elif token.type == tokenize.OP:
            found.update(dict.fromkeys(_read_operator(strings[-1], token, lines)))
    return list(found)


def _read_operator(string: _FString, token: tokenize.TokenInfo, lines: list[str]) -> list[tuple[int, str]]:
    """Take one operator inside an f-string: it opens or closes a replacement field, begins its format, or is a
    bracket of its expression. The problems it shows, as _newer_f_strings gives them."""
    current = string.fields[-1] if string.fields else None
    if current is None or (current.format_at is not None and token.string == "{"):
        depth = len(string.fields) + 1
        string.fields.append(_Field(token.end))
        return [(token.start[0], "nests a replacement field three deep")] if depth > FIELD_DEPTH else []
    if token.string == "}" and not current.brackets:
        string.fields.pop()
        return _field_problems(string.quote, current, token.start, lines)
    if token.string == ":" and not current.brackets:
        current.format_at = token.start
    elif token.string == "!":
        current.conversion_at = token.end
    elif token.string in "([{":
        current.brackets += 1
    elif token.string in ")]}":
        current.brackets -= 1
    return []


def _field_problems(quote: str, read: _Field, end: tuple[int, int], lines: list[str]) -> list[tuple[int, str]]:
    """What a replacement field that ends at `end` holds that no Python before 3.12 parses, at the field's line."""
    whole = _text(lines, read.start, end)
    ends = read.format_at or end
    conversion = _text(lines, read.conversion_at, ends) if read.conversion_at else ""
    problems = {
        "reuses its own quote inside a replacement field": quote in whole,
        "breaks its line inside a replacement field though it is single-quoted": len(quote) == 1 and "\n" in whole,
        "holds a backslash inside a replacement field": "\\" in _text(lines, read.start, ends),
        "holds something between a conversion and what ends it": len(conversion) > 1,
    }
    return [(read.start[0], what) for what, holds in problems.items() if holds]


def _text(lines: list[str], start: tuple[int, int], end: tuple[int, int]) -> str:
    """The source between two token positions."""
    (first, left), (last, right) = start, end
    if first == last:
        return lines[first - 1][left:right]
    return "".join([lines[first - 1][left:], *lines[first : last - 1], lines[last - 1][:right]])


def _grammar_problems(name: str, source: str) -> list[tuple[str, int, str]]:
    """What in `name`'s source keeps it from parsing as OLDEST_GRAMMAR's grammar."""
    try:
        python_reader.parse(source, name, feature_version=OLDEST_GRAMMAR)
    except python_reader.PythonRefused as error:
        version = ".".join(map(str, OLDEST_GRAMMAR))
        return [
            (
                name,
                error.line or 0,
                f"does not parse as Python {version} grammar, the oldest whose interpreter an entry point refuses by "
                f"name, so an older Python fails on it before the floor is checked: {error}",
            )
        ]
    return [
        (
            name,
            line,
            f"an f-string {what}, which no Python before 3.12 parses, so an older Python fails on it before the floor "
            "is checked; build the value outside the f-string",
        )
        for line, what in _newer_f_strings(source)
    ]


def _is_path_value(node: ast.expr) -> bool:
    """Whether a path statement's value is built from the file's own place alone, calling nothing else."""
    for part in ast.walk(node):
        match part:
            case ast.Call(func=ast.Name(id=called)) if called in PATH_CALLS:
                pass
            case ast.Call(func=ast.Attribute(attr=attribute)) if attribute in PATH_ATTRIBUTES:
                pass
            case ast.Call():
                return False
            case ast.Name(id=name) if name not in PATH_NAMES:
                return False
            case ast.Attribute(attr=attribute) if attribute not in PATH_ATTRIBUTES:
                return False
            case _:
                pass
    return True


def _is_core_path_statement(node: ast.stmt) -> bool:
    """Whether a statement is `sys.path.insert(0, <a path to ejryan89-skill-core's scripts>)`."""
    match node:
        case ast.Expr(
            value=ast.Call(
                func=ast.Attribute(value=ast.Attribute(value=ast.Name(id="sys"), attr="path"), attr="insert"),
                args=[ast.Constant(value=0), value],
                keywords=[],
            )
        ):
            names = {part.value for part in ast.walk(value) if isinstance(part, ast.Constant)}
            return {SKILL_CORE, "scripts"} <= names and _is_path_value(value)
        case _:
            return False


def _allowed_before_check(node: ast.stmt, index: int) -> bool:
    """Whether a module-level statement may run before the floor is checked, other than the path statement."""
    match node:
        case ast.Expr(value=ast.Constant(value=str())) if index == 0:
            return True
        case ast.ImportFrom(module="__future__"):
            return True
        case ast.Import(names=[ast.alias(name="sys", asname=None)]):
            return True
        case ast.ImportFrom(module="pathlib", names=names, level=0) if all(
            alias.name in PATHLIB_NAMES and alias.asname is None for alias in names
        ):
            return True
        case _:
            return False


def _is_check(node: ast.stmt) -> bool:
    """Whether a statement is the console import that checks the floor."""
    return (
        isinstance(node, ast.ImportFrom)
        and node.module == CHECK_MODULE
        and node.level == 0
        and any(alias.name == CHECK_NAME for alias in node.names)
    )


def _raises_the_refusal(node: ast.stmt) -> bool:
    """Whether a statement is the one `try` that makes the floor's refusal an exception, as the module docstring
    gives it."""
    match node:
        case ast.Try(
            body=[check],
            handlers=[
                ast.ExceptHandler(
                    type=ast.Name(id=caught),
                    name=str(refusal),
                    body=[ast.Raise(exc=ast.Call(func=ast.Name(id="RuntimeError")), cause=ast.Name(id=cause))],
                )
            ],
            orelse=[],
            finalbody=[],
        ):
            return _is_check(check) and caught == REFUSAL and cause == refusal
        case _:
            return False


def _sanction_problems(name: str, tree: ast.Module, line: int | None) -> list[tuple[str, int, str]]:
    """A `try` at `line` that makes the floor's refusal an exception unsanctioned, or a sanction with no such `try`."""
    allowance = module_allowance(tree, FLOOR_ALLOWANCE)
    if line is not None and (allowance is None or set(allowance) != {REFUSAL}):
        return [
            (
                name,
                line,
                f"makes the Python floor's refusal an exception without a reason in {FLOOR_ALLOWANCE} under {REFUSAL}",
            )
        ]
    if line is None and allowance != {}:
        return [
            (name, 0, f"{FLOOR_ALLOWANCE} sanctions nothing: the console import stands in no try, so delete it"),
        ]
    return []


def _order_problems(name: str, tree: ast.Module) -> list[tuple[str, int, str]]:
    """What an entry point runs before its console import, beyond the statements allowed there."""
    problems: list[tuple[str, int, str]] = []
    path_statements = 0
    for index, node in enumerate(tree.body):
        raises = _raises_the_refusal(node)
        if raises or _is_check(node):
            return [*problems, *_sanction_problems(name, tree, node.lineno if raises else None)]
        if _allowed_before_check(node, index):
            continue
        if _is_core_path_statement(node) and path_statements == 0:
            path_statements += 1
            continue
        statement = ast.unparse(node).split("\n")[0]
        problems.append(
            (
                name,
                node.lineno,
                f"`{statement}` runs before `{CHECK}` checks the Python floor; move it below that import",
            )
        )
    return [
        (
            name,
            0,
            f"imports no {CHECK_NAME} from {CHECK_MODULE} at module level, so nothing checks the Python floor "
            'before it runs; start it as docs/adding-a-skill.md\'s "Script results" says',
        )
    ]


def _console_problems(tree: ast.Module) -> list[tuple[str, int, str]]:
    """Whether console's first statement after its docstring and `__future__` is the floor module's import."""
    name = CONSOLE.as_posix()
    for index, node in enumerate(tree.body):
        match node:
            case ast.Expr(value=ast.Constant(value=str())) if index == 0:
                continue
            case ast.ImportFrom(module="__future__"):
                continue
            case _:
                pass
        if isinstance(node, ast.Import) and [alias.name for alias in node.names] == [FLOOR_MODULE]:
            return []
        return [
            (
                name,
                node.lineno,
                f"its first statement after its docstring and __future__ is not `import {FLOOR_MODULE}`, so what it "
                "runs before that runs before the Python floor is checked",
            )
        ]
    return [(name, 0, f"never imports {FLOOR_MODULE}, so nothing it runs checks the Python floor")]


def _annotations(tree: ast.Module) -> set[int]:
    """The ids of every node inside an annotation, which `from __future__ import annotations` leaves unevaluated."""
    roots: list[ast.expr] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.arg) and node.annotation is not None:
            roots.append(node.annotation)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.returns is not None:
            roots.append(node.returns)
        elif isinstance(node, ast.AnnAssign):
            roots.append(node.annotation)
    return {id(part) for root in roots for part in ast.walk(root)}


def _floor_problems(tree: ast.Module) -> list[tuple[str, int, str]]:
    """What the floor module's own body runs that an older Python may lack: an import of anything but sys, an
    annotation evaluated for want of `from __future__ import annotations`, or a `|` evaluated at run time."""
    name = FLOOR.as_posix()
    problems: list[tuple[str, int, str]] = []
    if not any(
        isinstance(node, ast.ImportFrom)
        and node.module == "__future__"
        and any(alias.name == "annotations" for alias in node.names)
        for node in tree.body
    ):
        problems.append(
            (
                name,
                0,
                "has no `from __future__ import annotations`, so an older Python evaluates its annotations, which may "
                "hold a `|` it cannot",
            )
        )
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names if alias.name != "sys"]
        elif isinstance(node, ast.ImportFrom) and node.module != "__future__":
            modules = [node.module or "."]
        else:
            continue
        problems += [
            (
                name,
                node.lineno,
                f"imports {module}; it imports sys alone, so that it runs on the oldest Python it refuses",
            )
            for module in modules
        ]
    annotated = _annotations(tree)
    problems += [
        (
            name,
            node.lineno,
            f"`{ast.unparse(node)}` is a `|` outside an annotation, which an older Python cannot evaluate",
        )
        for node in ast.walk(tree)
        if isinstance(node, ast.BinOp | ast.AugAssign) and isinstance(node.op, ast.BitOr) and id(node) not in annotated
    ]
    return problems


def _read(root: Path, relative: Path) -> tuple[str, ast.Module] | None:
    """A module's source and tree, or None when it cannot be read or parsed."""
    try:
        path = root / relative
        return python_source(path), parse_python(path)
    except (UnreadablePython, OSError):
        return None


def floor_problems(root: Path = REPOSITORY_ROOT, files: list[Path] | None = None) -> list[str]:
    """Every entry point that runs something before the floor is checked or does not parse as the oldest grammar, and
    a console or floor module that does not check it first, each by its path from the root and, where it has one, its
    line; and a scan that found no entry point."""
    found: list[tuple[str, int, str]] = []
    unreadable: list[str] = []
    entries = entry_points(root, unreadable, files)
    for entry in entries:
        found += _order_problems(entry.name, entry.tree)
        found += _grammar_problems(entry.name, python_source(entry.path))
    for relative, check in ((CONSOLE, _console_problems), (FLOOR, _floor_problems)):
        read = _read(root, relative)
        if read is None:
            found.append((relative.as_posix(), 0, "cannot be read, so the Python floor check cannot be held"))
            continue
        source, tree = read
        found += _grammar_problems(relative.as_posix(), source) or check(tree)
    problems = [f"{name}:{line}: {text}" if line else f"{name}: {text}" for name, line, text in sorted(found)]
    none = [] if entries else ["no entry point was found, so nothing shows that one checks the Python floor"]
    return [*none, *unreadable, *problems]


class EntryPointFloorPolicies(unittest.TestCase):
    def test_every_entry_point_checks_the_python_floor_before_it_runs_anything_newer(self) -> None:
        problems = floor_problems()
        self.assertEqual(problems, [], "\n".join(problems))
