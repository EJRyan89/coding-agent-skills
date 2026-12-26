"""Every function in a shipped skill's scripts that changes a file, and every one in a repository tool that changes a
tracked file, found by reading the code, so test_change_places.py can fail one that no row of its table holds.

A call is read through ast, its name resolved through the module's imports by ejryan89-skill-core's python_names, the
one reader of what a module's names stand for, and through the module's own functions, which stand for
`<module>.<name>`. A call changes a file when its name resolves to one of QUALIFIED_STEPS, such as
`atomic_file.replace_text` imported under any name, `os.replace`, or `shutil.rmtree`; when it calls a path's method of
METHOD_STEPS, such as `unlink` or `write_text`, on anything but a name a module is imported as; when it calls `.replace`
with one argument and no keyword, as a path's rename does, where `str.replace` takes two or more; or when it opens a
file, through `open`, `io.open`, or a path's `open`, in a mode that writes to one already there, or in a mode it gives
as anything but a string literal. A step that makes a file only where nothing is, such as `atomic_file.create_bytes`, a
`mkdir`, or an open in mode `x`, changes none, so it is no step here. A function is named as reader_scan.py names a
reader: a method by `Class.method`, a function nested in another by the outermost function, and the module by its name
alone, as a skill's scripts put one another on `sys.path`. The scripts under skills/ are read, the suites aside, and
atomic_file, the change step itself; and the modules of tools/, the suites aside, for a call of
`atomic_file.replace_tracked` alone, since validation holds a tool to writing a tracked file through it ("tools write
tracked files only through replace_tracked", in tests/validation/fsops_platform.py), and a tool's other changes are to
throwaway files of its own.

Its stated limits, each shown by test_change_places.py's fixture: a step handed on as a value, as `map(os.remove,
paths)`, is not a call and is not read; `list.remove` and a stream's `write` are no steps, so a path's `remove` method,
which no path has, and a file object's `write` are not read; and a call through a name bound otherwise, as `remove =
os.remove`, resolves to the name and is not read. `os.fdopen` and `os.open` are not read: the first takes a file some
other call opened, and the second says in its flags, not a mode, whether it writes. Neither is a call that changes a
file's mode or times and none of its bytes, such as `chmod`, `os.utime`, or `touch`. A change a program the script
starts makes, such as dotnet format, git, or a shell script, is no call it reads, and neither is a Bash or PowerShell
script; test_change_places.py's STARTED names each command that changes files that way.
"""

from __future__ import annotations

import ast
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

from reader_scan import REPOSITORY

sys.path.insert(0, str(REPOSITORY / "skills" / "ejryan89-skill-core" / "scripts"))

import file_presence
from python_names import import_aliases, qualified_name
from suite_names import is_suite_name

# The change step of a file the checkout tracks, the only one read in a tool.
TRACKED_STEP = "atomic_file.replace_tracked"
# Each change step by the dotted name a call resolves to.
QUALIFIED_STEPS = frozenset(
    {
        TRACKED_STEP,
        "atomic_file.replace_bytes",
        "atomic_file.replace_text",
        "json_writer.write",
        "review_io.atomic_write_bytes",
        "review_io.atomic_write_text",
        "review_io.atomic_write_json",
        "os.remove",
        "os.unlink",
        "os.rename",
        "os.replace",
        "os.rmdir",
        "os.truncate",
        "shutil.rmtree",
        "shutil.move",
        "shutil.copy",
        "shutil.copy2",
        "shutil.copyfile",
        "shutil.copytree",
        "tree_removal.remove_tree",
        "tree_removal.retry_writable",
    }
)
# A path's methods that change a file, called on anything but a module.
METHOD_STEPS = frozenset({"unlink", "rename", "rmdir", "write_text", "write_bytes"})
# The calls that open the file their first argument names; a path's `open` method takes the mode first instead.
OPENS = frozenset({"open", "io.open"})
# The change step itself, whose callers are the places.
STEP_MODULES = frozenset({"atomic_file"})
# Whether a call changes a file, its name resolved through a module's names.
Step = Callable[[ast.Call, dict[str, str]], bool]


def skill_modules(root: Path = REPOSITORY) -> Iterator[tuple[str, Path]]:
    """Each module of a shipped skill's scripts the scan reads, by its name: the suites and the change step aside."""
    for path in file_presence.matching(root, "skills/*/scripts/*.py"):
        if is_suite_name(path.name) or path.name == "conftest.py" or path.stem in STEP_MODULES:
            continue
        yield path.stem, path


def tool_modules(root: Path = REPOSITORY) -> Iterator[tuple[str, Path]]:
    """Each module of tools/ the scan reads, by its name, the suites aside."""
    for path in file_presence.matching(root, "tools/*.py"):
        if not is_suite_name(path.name):
            yield path.stem, path


def is_tracked_step(call: ast.Call, names: dict[str, str]) -> bool:
    """Whether a call changes a tracked file, its name resolved as is_step resolves it."""
    return qualified_name(call.func, names) == TRACKED_STEP


def _opens_to_change(call: ast.Call, mode_at: int) -> bool:
    """Whether an open whose mode is the argument at `mode_at`, or `mode=`, may write to a file already there: a mode
    holding `w`, `a`, or `+`, or one no string literal gives, unpacked arguments among them."""
    if any(isinstance(argument, ast.Starred) for argument in call.args[: mode_at + 1]):
        return True
    given = [*call.args[mode_at : mode_at + 1], *(item.value for item in call.keywords if item.arg in ("mode", None))]
    return any(
        not (isinstance(mode, ast.Constant) and isinstance(mode.value, str)) or bool(set(mode.value) & set("wa+"))
        for mode in given
    )


def is_step(call: ast.Call, names: dict[str, str]) -> bool:
    """Whether a call changes a file, its name resolved through `names`: the module's imports and its own functions."""
    name = qualified_name(call.func, names)
    if name in QUALIFIED_STEPS:
        return True
    if name in OPENS:
        return _opens_to_change(call, 1)
    function = call.func
    if not isinstance(function, ast.Attribute):
        return False
    owner = function.value
    if isinstance(owner, ast.Name) and owner.id in names and "." not in names[owner.id]:
        return False  # a module's function, which QUALIFIED_STEPS alone names
    if function.attr in METHOD_STEPS:
        return True
    if function.attr == "open":
        return _opens_to_change(call, 0)
    return function.attr == "replace" and len(call.args) == 1 and not call.keywords


def _changes(node: ast.AST, names: dict[str, str], step: Step) -> bool:
    """Whether anything below node calls a change step."""
    return any(isinstance(call, ast.Call) and step(call, names) for call in ast.walk(node))


def changing_places(module: str, text: str, step: Step = is_step) -> list[str]:
    """The functions of one module's source that make a call `step` answers for, each named as a table row names it."""
    tree = ast.parse(text)
    names = {
        **{
            node.name: f"{module}.{node.name}"
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        },
        **import_aliases(tree),
    }
    found: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and _changes(node, names, step):
            found.append(f"{module}.{node.name}")
        elif isinstance(node, ast.ClassDef):
            found += [
                f"{module}.{node.name}.{method.name}"
                for method in node.body
                if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)) and _changes(method, names, step)
            ]
    return found


def skill_places(root: Path = REPOSITORY) -> list[str]:
    """Every function of a shipped skill's scripts that changes a file."""
    return [name for module, path in skill_modules(root) for name in changing_places(module, path.read_text("utf-8"))]


def tool_places(root: Path = REPOSITORY) -> list[str]:
    """Every function of a repository tool that changes a tracked file."""
    return [
        name
        for module, path in tool_modules(root)
        for name in changing_places(module, path.read_text("utf-8"), is_tracked_step)
    ]
