"""What every policy module shares: the repository's roots, how a regression suite and a skill script are
recognized, the reader of a module's imports, which ejryan89-skill-core's python_names holds, the Markdown fence and
section readers, the fixture-tree writer, and the catalogue of Python's call and import forms the shared readers are
held to, with NOT_READ.

The modules of tests/validation import the deployer, so whatever imports them first puts the repository root on
sys.path: tests/run_validation.py, or a fixture suite beside them.
"""

from __future__ import annotations

import ast
import builtins
import codecs
import functools
import re
import sys
import unittest
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePath
from typing import override

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import catalogue_tests
import file_presence
import json_reader
import python_reader
import type_check_roots
from markdown_sections import Fence as Fence
from markdown_sections import find_fences as find_fences
from markdown_sections import markdown_section as markdown_section
from markdown_sections import prose_code_spans as prose_code_spans
from memoized_walk import MemoizedWalk
from path_containment import posix_within, within
from python_names import ModuleImport as ModuleImport
from python_names import import_aliases as import_aliases
from python_names import module_imports as module_imports
from python_names import qualified_name as qualified_name
from python_names import type_parameter_names
from skill_menu import MenuEntry, MenuError, SourceMenu, declared_names, expand
from suite_names import SUITE_EXTENSIONS as SUITE_EXTENSIONS
from suite_names import SUITE_NAME_PATTERNS as SUITE_NAME_PATTERNS
from suite_names import is_suite_name
from text_lines import LINE_BREAK
from type_check_roots import REPOSITORY_SKILLS as REPOSITORY_SKILLS
from typed_text import read_typed

from deployer import platform_support

# Every git call the policies and the runner make goes through `git`, tools/release_notes.py's run through
# ejryan89-skill-core's GitClient, so each reads the checkout it names whatever GIT_DIR or GIT_INDEX_FILE the shell or a
# git hook exported.
from tools.release_notes import git as git
from tools.release_notes import git_output

# The paths a repository skill's script also names: it runs from the checkout without the deployer, which every module
# here imports, and validation imports no repository skill.
DUPLICATION_ALLOWED = {
    "SKILL_GUIDE": (
        ".claude/skills/change-skill/scripts/change_skill.py prints sections of the skill contract, and cannot import "
        "this module, which needs the deployer"
    ),
}
INDIRECTION_ALLOWED = {
    "BUILTIN_NAMES": "lists the names the builtins module binds, reading no value by any of them",
}
WALK_ALLOWED = {
    "_calls_of": (
        "carries a functools.partial's arguments ahead of the call's down each path, so what a binding gives depends "
        "on the path, and each path is one way the call may run, which the answer lists; a path ends at a partial it "
        "has already passed or at a value that is no partial, so it is no longer than the module's partial calls"
    ),
}

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]

SKILLS_ROOT = REPOSITORY_ROOT / "skills"
# A skill's executable files are Bash, Python, and PowerShell, each run by a standard command in deployer/tools.py.
SCRIPT_INTERPRETERS = {".bash": "bash", ".sh": "bash", ".py": platform_support.PYTHON, ".ps1": "pwsh"}
EXECUTABLE_SCRIPT_EXTENSIONS = set(SCRIPT_INTERPRETERS)
# No runtime JavaScript or TypeScript needs is a deployment prerequisite and the renderer cannot validate them, and no
# analyzer or command policy here reads a PowerShell module or a Windows batch file, so a skill holds none of these.
UNSUPPORTED_SCRIPT_EXTENSIONS = {".bat", ".cjs", ".cmd", ".js", ".mjs", ".psm1", ".ts"}
SKILL_GUIDE = "docs/adding-a-skill.md"
# Where the skill contract states the rules of validation, which a problem cites for its fix.
VALIDATION_DOC = f'"Validation" in {SKILL_GUIDE}'
# The code-review bundle's operations contract, whose threat model and format tables the policies read.
OPERATIONS_CONTRACT = "docs/code-review-operations-contract.md"
# The one catalogue of the ways Python reads an attribute by its name rather than by the dot, which every policy
# reads through attribute_lookups, or literal_lookups for a name spelled as one string literal, and through no
# catalogue of its own. Its forms: a call given the object and the name, as getattr(os, "environ") reads os.environ
# (ATTRIBUTE_READERS), the lookup method every object has (LOOKUP_METHOD), a getter built from the name and applied to
# the object (ATTRIBUTE_GETTERS), a caller built from a method's name and applied to the object (METHOD_CALLERS), and a
# subscript of the object's namespace (NAMESPACE_READERS, NAMESPACE_ATTRIBUTE).
ATTRIBUTE_READERS = frozenset(
    {
        "getattr",
        "builtins.getattr",
        "inspect.getattr_static",
        "object.__getattribute__",
        "builtins.object.__getattribute__",
    }
)
# The calls that test whether an object has an attribute given its name, which name the attribute without reading
# it, as hasattr(os, "fork") names os.fork; literal_lookups reads them for a policy that asks.
ATTRIBUTE_TESTS = frozenset({"hasattr", "builtins.hasattr"})
# The call that builds a reader of the attribute it names, applied to the object after, as
# operator.attrgetter("environ")(os) reads os.environ.
ATTRIBUTE_GETTERS = frozenset({"operator.attrgetter"})
# The call that builds a caller of the method its first argument names, applied to the object after, as
# operator.methodcaller("exists")(p) calls p.exists; its other arguments are the method's, not names.
METHOD_CALLERS = frozenset({"operator.methodcaller"})
# The method every object has that reads one of its attributes given the name, as os.__getattribute__("environ").
LOOKUP_METHOD = "__getattribute__"
# The calls that return an object's namespace, whose subscript by a name reads the attribute, as vars(os)["environ"].
NAMESPACE_READERS = frozenset({"vars", "builtins.vars"})
# Each kind of function attribute_lookups reads a lookup by, which _ReferenceWalk._bases reads a value's shape as in
# turn, one kind at a time, since a function read as one kind is never read as another.
LOOKUP_READER_KINDS = (ATTRIBUTE_READERS, ATTRIBUTE_GETTERS, METHOD_CALLERS, NAMESPACE_READERS)
# The attribute that holds an object's namespace, as os.__dict__["environ"] reads os.environ.
NAMESPACE_ATTRIBUTE = "__dict__"
# The calls that import a module by its name, as the module's imports resolve them.
MODULE_LOADERS = frozenset({"importlib.import_module", "__import__", "builtins.__import__"})
# The one catalogue of dynamic name lookup, which the indirection policy refuses at the source rather than each policy
# modelling it. NAME_LOOKUPS take an attribute's name as a value: a call of one given a string literal reads as the
# attribute it names, and any other reference to one is refused.
NAME_LOOKUPS = frozenset(
    f"{prefix}{name}" for prefix in ("", "builtins.") for name in ("getattr", "setattr", "delattr", "hasattr")
)
# The callables and names that reach an attribute, a namespace, a module, a frame, or code by a value rather than by a
# name the source spells, each refused wherever a module refers to it.
INDIRECTION_CALLABLES = frozenset(
    {
        *(f"{prefix}{name}" for prefix in ("", "builtins.") for name in ("vars", "globals", "locals", "eval", "exec")),
        *MODULE_LOADERS,
        "__builtins__",
        "importlib.__import__",
        "importlib.reload",
        "importlib.util.spec_from_file_location",
        "importlib.util.module_from_spec",
        "importlib.machinery.SourceFileLoader",
        "runpy.run_path",
        "runpy.run_module",
        "pkgutil.resolve_name",
        "operator.attrgetter",
        "operator.methodcaller",
        "inspect.getattr_static",
        "inspect.getmembers",
        "inspect.getmembers_static",
        "inspect.currentframe",
        "sys._getframe",
        "sys.modules",
        # The standard library's resolvers of an object from a dotted name or a string given as a value.
        "pydoc.locate",
        "pydoc.resolve",
        "pkgutil.find_loader",
        "pkgutil.get_loader",
        "pkgutil.get_importer",
        "pkgutil.walk_packages",
        "logging.config.dictConfig",
        "logging.config.fileConfig",
        "logging.config.listen",
        "logging.config.BaseConfigurator",
        "logging.config.DictConfigurator",
        "unittest.mock.patch",
        "unittest.mock._importer",
        "unittest.mock._get_target",
        "typing.ForwardRef",
        "annotationlib.ForwardRef",
        "annotationlib.call_evaluate_function",
        # The import system's own finders and loaders, which load a module by a name or a path given as a value.
        "importlib.find_loader",
        "importlib.util.find_spec",
        "importlib.util.spec_from_loader",
        "importlib.util.LazyLoader",
        "importlib.machinery.SourcelessFileLoader",
        "importlib.machinery.ExtensionFileLoader",
        "importlib.machinery.PathFinder",
        "importlib.machinery.FileFinder",
        "importlib.metadata.entry_points",
        "importlib.metadata.EntryPoint",
        "importlib.metadata.EntryPoints",
        "zipimport.zipimporter",
        "imp.find_module",
        "imp.load_module",
        "imp.load_source",
        "imp.load_compiled",
        "imp.load_dynamic",
        "sys.meta_path",
        "sys.path_hooks",
        "sys.path_importer_cache",
        # The unpicklers, which resolve each global a pickle names by its module and name.
        "pickle.load",
        "pickle.loads",
        "pickle.Unpickler",
        "shelve.open",
        "shelve.Shelf",
        "shelve.DbfilenameShelf",
        "shelve.BsdDbShelf",
        # The runners of code given as a string, as eval and exec run it.
        "timeit.timeit",
        "timeit.repeat",
        "timeit.Timer",
        "profile.run",
        "profile.runctx",
        "profile.Profile",
        "cProfile.run",
        "cProfile.runctx",
        "cProfile.Profile",
        "pdb.run",
        "pdb.runeval",
        "pdb.runctx",
        "pdb.Pdb",
        "code.interact",
        "code.InteractiveInterpreter",
        "code.InteractiveConsole",
        "trace.Trace",
        "doctest.testmod",
        "doctest.testfile",
        "doctest.run_docstring_examples",
        "doctest.DocTestRunner",
        # The walks that hand out every live object, a module's functions among them, or a frame.
        "gc.get_objects",
        "gc.get_referrers",
        "gc.get_referents",
        "sys._current_frames",
        "inspect.stack",
        "inspect.trace",
        "inspect.getouterframes",
        "inspect.getinnerframes",
    }
)
# The attributes that reach a namespace or a lookup hook, refused on any receiver.
INDIRECTION_ATTRIBUTES = frozenset(
    {
        "__dict__",
        "__getattribute__",
        "__getattr__",
        "__setattr__",
        "__delattr__",
        "__globals__",
        "__builtins__",
        "f_globals",
        "f_locals",
        "f_builtins",
        # A class's every subclass, Popen and the loaders among them, handed out by enumeration.
        "__subclasses__",
        # A distribution's entry points, each of which loads an object its metadata names.
        "entry_points",
    }
)
# The methods whose definition makes a class's or a module's attributes answer by a computed name.
LOOKUP_HOOKS = frozenset({"__getattr__", "__getattribute__"})
# The names the builtins module binds, which a name no scope binds stands for.
BUILTIN_NAMES = frozenset(dir(builtins))
# os.path is ntpath or posixpath, and each takes commonprefix from genericpath, so a path module's function is read
# under every name.
PATH_MODULES = ("os.path", "ntpath", "posixpath", "genericpath")
COMMON_PATH_FUNCTIONS = frozenset(
    f"{module}.{name}" for module in PATH_MODULES for name in ("commonpath", "commonprefix")
)
# What stands for a part of a dotted name a module looks up by a name it computes, such as the module in
# importlib.import_module(name).run, which no policy can settle.
COMPUTED_NAME = "?"
# The forms of Python's syntax tree the shared readers are held to, which tests/validation/test_python_forms.py reads
# from the runner's ast module and a pinned copy of the newest Python's: each is read here, refused by a check
# validation runs, or named in NOT_READ with why, so a node or a field a new Python adds fails until it is decided.
# The expressions resolved_calls and resolved_references read as a call's function, by the name of their ast node: a
# name and an attribute through the module's imports, a call of functools.partial or of a lookup attribute_lookups
# reads, and a subscript of a namespace. They read only these direct forms and are not widened, as the decision in
# docs/design.md that Python indirection is restricted rather than modelled holds: a call's function that is any other
# call, or a subscript of anything but a namespace or a literal, names nothing, since what a function returns or a
# container holds at run time is not read: a dispatch table, as `KINDS[kind](spec)`, and a generic class, as
# `frozenset[int]()`, which runs the class, among them. Stated limits, each read as it is written and not refused:
# - a method called on the value an `and`, an `or`, or an if-expression chooses, as `(text or "").strip()`;
# - a name bound by an `and`, an `or`, or an if-expression and then called, read as the name, as the default-parameter
#   idiom `find = find or shutil.which` followed by `find(name)`;
# - an assignment expression used as a value anywhere but a call's function or an attribute's receiver, as
#   `map((rm := shutil.rmtree), paths)` or `H = (h := f) or print`;
# - a subscript of a subscript, or of a comprehension, a `:=`, or an `or`, as `[[f]][0][0](x)`, `[f for _ in x][0](x)`,
#   or `(t := [f])[0](x)`, read as a dispatch table.
CALLEE_FORMS = frozenset({"Name", "Attribute", "Call", "Subscript"})
# The forms that choose a call's function by a value, which the indirection policy refuses, are ejryan89-skill-core's
# python_names.REFUSED_CALLEES and LITERAL_DISPLAYS, read by its chosen_callee, since runtime_support decides the same
# forms.
# The fields of an import statement CallableResolver and module_imports read, as `<node>.<field>`. A star import
# binds names no reader sees, and ruff's F403, which validation runs on every module, refuses every one.
IMPORT_FIELDS = frozenset(
    {"Import.names", "ImportFrom.module", "ImportFrom.names", "ImportFrom.level", "alias.name", "alias.asname"}
)
# The fields of a call call_arguments and resolved_calls read: each positional argument, a `*` unpacking among them,
# each keyword argument, and a `**` unpacking, the keyword whose name is None.
ARGUMENT_FIELDS = frozenset({"Call.func", "Call.args", "Call.keywords", "keyword.arg", "keyword.value"})
# The catalogues this module decides, each with the test that holds every entry of it, which ejryan89-skill-core's
# catalogue_tests.py reads.
CATALOGUE_TESTS = {
    "the expressions Python's ast writes as a call's function": (
        "tests/validation/test_python_forms.py::"
        "test_every_form_the_runners_ast_or_the_newest_python_defines_is_decided_once"
    ),
    "the fields of Python's import statements": (
        "tests/validation/test_python_forms.py::"
        "test_every_form_the_runners_ast_or_the_newest_python_defines_is_decided_once"
    ),
    "the fields of a Python call's arguments": (
        "tests/validation/test_python_forms.py::"
        "test_every_form_the_runners_ast_or_the_newest_python_defines_is_decided_once"
    ),
}
# Each form of the catalogue above that the shared readers neither read nor refuse, with why.
NOT_READ = {
    "callee Await": (
        "names no callee statically: its value is what the awaited object returns at run time, which no import or "
        "binding in the source settles; the calls inside it are read where they are written"
    ),
    "callee Yield": (
        "names no callee statically: its value is what the generator's caller sends in at run time, which no import "
        "or binding in the source settles; the calls inside it are read where they are written"
    ),
    "callee YieldFrom": (
        "names no callee statically: its value is what the inner generator returns at run time, which no import or "
        "binding in the source settles; the calls inside it are read where they are written"
    ),
    "callee Lambda": (
        "names no callee statically: calling a lambda runs its body, whose own calls are read where they are written,"
        " though the arguments the call gives it, which its body may forward to another call, are not followed, and a"
        " call of its result is a call of a call's return value, which is not read"
    ),
    "callee BinOp": (
        "names no callee statically: its value is what the operand's operator method returns at run time, which no "
        "import or binding in the source settles; the calls inside it are read where they are written"
    ),
    "callee UnaryOp": (
        "names no callee statically: its value is what the operand's operator method returns at run time, which no "
        "import or binding in the source settles; the calls inside it are read where they are written"
    ),
    "callee Compare": (
        "names no callee statically: its value is what the operand's comparison method returns at run time, which no "
        "import or binding in the source settles; the calls inside it are read where they are written"
    ),
    "callee Constant": (
        "names no callee statically: it builds a string, a number, bytes, None, a bool, or the Ellipsis, which Python"
        " refuses to call with a TypeError, so the call runs nothing"
    ),
    "callee JoinedStr": (
        "names no callee statically: it builds a string, which Python refuses to call with a TypeError, so the call "
        "runs nothing"
    ),
    "callee TemplateStr": (
        "names no callee statically: it builds a string.templatelib.Template, which Python refuses to call with a "
        "TypeError, so the call runs nothing"
    ),
    "callee Tuple": (
        "names no callee statically: it builds a tuple, which Python refuses to call with a TypeError, so the call "
        "runs nothing"
    ),
    "callee List": (
        "names no callee statically: it builds a list, which Python refuses to call with a TypeError, so the call "
        "runs nothing"
    ),
    "callee Set": (
        "names no callee statically: it builds a set, which Python refuses to call with a TypeError, so the call runs"
        " nothing"
    ),
    "callee Dict": (
        "names no callee statically: it builds a dict, which Python refuses to call with a TypeError, so the call "
        "runs nothing"
    ),
    "callee ListComp": (
        "names no callee statically: it builds a list, which Python refuses to call with a TypeError, so the call "
        "runs nothing"
    ),
    "callee SetComp": (
        "names no callee statically: it builds a set, which Python refuses to call with a TypeError, so the call runs"
        " nothing"
    ),
    "callee DictComp": (
        "names no callee statically: it builds a dict, which Python refuses to call with a TypeError, so the call "
        "runs nothing"
    ),
    "callee GeneratorExp": (
        "names no callee statically: it builds a generator, which Python refuses to call with a TypeError, so the "
        "call runs nothing"
    ),
    "callee Starred": (
        "names no callee statically: the parser writes it only inside a display, an assignment target, or a call's "
        "arguments, never as a call's function"
    ),
    "callee Slice": (
        "names no callee statically: the parser writes it only inside a subscript's brackets, never as a call's "
        "function"
    ),
    "callee FormattedValue": (
        "names no callee statically: the parser writes it only inside an f-string, never as a call's function"
    ),
    "callee Interpolation": (
        "names no callee statically: the parser writes it only inside a t-string, never as a call's function"
    ),
    "import field Import.is_lazy": (
        "a lazy import binds the same name to the same module and only defers loading it until the name is first "
        "used, so reading the binding alone settles the callee"
    ),
    "import field ImportFrom.is_lazy": (
        "a lazy import binds the same name to the same object and only defers loading it until the name is first "
        "used, so reading the binding alone settles the callee"
    ),
}
# The scope a node outside every function, class, and named module-level assignment is in.
MODULE_SCOPE = "<module>"
TEMPLATE_TOKEN = re.compile(r"\{\{([A-Z][A-Z0-9_]*)\}\}")


class UnreadablePython(ValueError):
    """A Python file no policy reads, with why, worded to follow the file's name in a problem."""


def python_source(path: Path) -> str:
    """A Python file's text, decoded the one way every policy decodes one: UTF-8 without a byte-order mark, its line
    endings read as newlines. A file in any other encoding raises UnreadablePython, so every policy that reads it gives
    the same answer instead of one crashing, one substituting, and one stripping a mark the others refuse."""
    data = path.read_bytes()
    if data.startswith(codecs.BOM_UTF8):
        raise UnreadablePython("starts with a UTF-8 byte-order mark; save it as UTF-8 without one")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise UnreadablePython(f"holds a byte that is not UTF-8 at offset {error.start}; save it as UTF-8") from None
    return text.replace("\r\n", "\n").replace("\r", "\n")


def parse_source(source: str, name: str) -> ast.Module:
    """The syntax tree of Python source, or UnreadablePython when it does not parse or nests past the parser's limits,
    as ejryan89-skill-core's python_reader refuses it."""
    try:
        return python_reader.parse(source, name)
    except python_reader.CONTENT_ERRORS as error:
        raise UnreadablePython(f"does not parse: {error}") from None


def parse_python(path: Path) -> ast.Module:
    """The syntax tree of a Python file as python_source decodes it, or UnreadablePython."""
    return parse_source(python_source(path), path.name)


def nothing_read(what: str, policy: str) -> str:
    """The line a policy reports in place of a pass when its listing, after its own filter, held nothing to read, since
    a policy that read nothing found nothing: workarounds' empty_listing_problems holds each policy to it."""
    return f"no {what} was read, so the {policy} policy could not judge anything"


def python_trees(paths: Iterable[Path], root: Path, problems: list[str]) -> Iterator[tuple[Path, str, ast.Module]]:
    """Each Python file's path, its name relative to root, and its syntax tree; a file no policy can read is reported in
    problems by its name, and the policy goes on to the next."""
    for path in paths:
        name = path.relative_to(root).as_posix()
        try:
            tree = parse_python(path)
        except UnreadablePython as error:
            problems.append(f"{name} {error}")
            continue
        yield path, name, tree


def relative_import_aliases(tree: ast.Module, package: str) -> dict[str, str]:
    """What each name a relative import binds stands for, as a dotted name from the repository root, such as
    deployer.kinds.SKILL for `from .kinds import SKILL` in a module of the deployer package. A relative import in a
    module of no package, `package` empty, or one that climbs past the top of its package binds nothing here, since
    Python refuses it with an ImportError."""
    aliases: dict[str, str] = {}
    parts = package.split(".") if package else []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or node.level == 0 or node.level > len(parts):
            continue
        base = ".".join(parts[: len(parts) - (node.level - 1)])
        module = f"{base}.{node.module}" if node.module else base
        for alias in node.names:
            aliases[alias.asname or alias.name] = f"{module}.{alias.name}"
    return aliases


def _unpacked(keyword: ast.keyword) -> ast.Starred:
    """A `**` unpacking as an ast.Starred around the mapping it unpacks, so it reads as a `*` unpacking does."""
    return ast.copy_location(ast.Starred(value=keyword.value, ctx=ast.Load()), keyword.value)


def call_arguments(call: ast.Call, position: int | None, keywords: Iterable[str]) -> list[ast.expr]:
    """Every argument that may give a call the parameter at a position, or one named by any of keywords, in the order
    the call writes them: the positional argument there, each keyword argument by one of those names, and each
    unpacking that may hold one: a `*` at or before the position, or any `**`. An unpacking comes back as an
    ast.Starred around what it unpacks, `**` included, so every policy reads both alike, as a value it cannot read. A
    position of None reads the keywords alone, for a parameter that only a keyword gives.

    Every policy that reads a call's arguments by position or keyword reads them here or through call_argument."""
    names = set(keywords)
    found: list[ast.expr] = []
    if position is not None:
        found += [
            argument
            for index, argument in enumerate(call.args[: position + 1])
            if index == position or isinstance(argument, ast.Starred)
        ]
    for keyword in call.keywords:
        if keyword.arg is None:
            found.append(_unpacked(keyword))
        elif keyword.arg in names:
            found.append(keyword.value)
    return found


def call_argument(call: ast.Call, position: int | None, *keywords: str) -> ast.expr | None:
    """The argument that gives a call one parameter, by its position or any of its keyword names, or None when the
    call gives it none.

    A positional argument at the position with no `*` unpacking at or before it, or a keyword argument by one of the
    names, is the value, since Python refuses a call that gives one parameter twice. Otherwise an unpacking that may
    hold it is returned as call_arguments returns one, an ast.Starred, which no policy takes for a literal."""
    leading = call.args[: position + 1] if position is not None else []
    if position is not None and len(call.args) > position and not any(isinstance(a, ast.Starred) for a in leading):
        return call.args[position]
    named = next((keyword.value for keyword in call.keywords if keyword.arg in keywords), None)
    if named is not None:
        return named
    return next((found for found in call_arguments(call, position, ()) if isinstance(found, ast.Starred)), None)


def _blocks(node: ast.stmt) -> list[list[ast.stmt]]:
    """The blocks of a module-level statement that also run at module level: an if's, a try's, and a with's."""
    if isinstance(node, ast.If):
        return [node.body, node.orelse]
    if isinstance(node, ast.With):
        return [node.body]
    if isinstance(node, (ast.Try, ast.TryStar)):
        return [node.body, *(handler.body for handler in node.handlers), node.orelse, node.finalbody]
    return []


def module_statements(body: list[ast.stmt]) -> Iterator[ast.stmt]:
    """Each statement that runs at module level, including one in a module-level if, try, or with block, which binds
    its names in the module as a top-level statement does."""
    for node in body:
        yield node
        for block in _blocks(node):
            yield from module_statements(block)


def collected_classes(tree: ast.Module) -> set[str]:
    """The classes of a suite pytest, at its defaults, may collect tests from, as ejryan89-skill-core's catalogue_tests
    decides a class, each module-level class read as though at the top of the module, one in a module-level if, try,
    or with block included: the one reading of which classes hold a suite's tests for every policy that counts or names
    them. Each class catalogue_tests finds pytest does not collect is left out. A class whose collection the suite
    alone does not settle, such as a TestCase subclass of a base another module defines or one a `unittest.skipIf`
    decorates, is kept, as the suites write many; a helper class a decorator or an imported base hides is a limit."""
    flat = ast.Module(body=list(module_statements(tree.body)), type_ignores=[])
    return {
        name for name, refusal in catalogue_tests.class_refusals(flat).items() if refusal != catalogue_tests.UNCOLLECTED
    }


def is_main_guard(test: ast.expr) -> bool:
    """Whether an if's test compares __name__ with "__main__", written either way round: the one reading of the guard
    every policy that looks for a script's or a suite's entry point shares."""
    if not (isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], ast.Eq)):
        return False
    sides = [test.left, test.comparators[0]]
    return any(isinstance(side, ast.Name) and side.id == "__name__" for side in sides) and any(
        isinstance(side, ast.Constant) and side.value == "__main__" for side in sides
    )


DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def statement_scope(node: ast.stmt) -> str:
    """The scope a module-level statement other than a definition is: the one name it assigns, a type statement's
    included, or MODULE_SCOPE."""
    if isinstance(node, ast.TypeAlias):
        return node.name.id
    targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
    if len(targets) == 1 and isinstance(targets[0], ast.Name):
        return targets[0].id
    return MODULE_SCOPE


def scoped_nodes(statements: Iterable[ast.stmt]) -> Iterator[tuple[ast.AST, str]]:
    """Each node of module-level statements, in the order a depth-first walk meets it, with the scope that holds it: the
    innermost function or class, by qualified name, or else the module-level assignment, by statement_scope. A function
    or class in a module-level block is named as one at the top is, and a definition's decorators and arguments are in
    its own scope.

    Every policy that keys an allowance by a function's qualified name or an assignment's target reads scopes here."""

    def walk(node: ast.AST, scope: str) -> Iterator[tuple[ast.AST, str]]:
        yield node, scope
        for child in ast.iter_child_nodes(node):
            if isinstance(child, DEFINITIONS):
                yield from walk(child, child.name if scope == MODULE_SCOPE else f"{scope}.{child.name}")
            else:
                yield from walk(child, scope)

    for statement in statements:
        yield from walk(statement, statement.name if isinstance(statement, DEFINITIONS) else statement_scope(statement))


def listed(words: Sequence[str], conjunction: str = "or") -> str:
    """Words as a sentence lists them: one alone, two joined by the conjunction, and more with a comma after each but
    the last, the conjunction before it."""
    if len(words) < 3:
        return f" {conjunction} ".join(words)
    return f"{', '.join(words[:-1])}, {conjunction} {words[-1]}"


@dataclass
class _NameScope:
    parent: _NameScope | None
    is_class: bool = False
    is_comprehension: bool = False
    bindings: dict[str, list[ast.expr | str | None]] = field(default_factory=dict)
    aliases: set[str] = field(default_factory=set)
    imports: set[str] = field(default_factory=set)
    redirects: dict[str, _NameScope] = field(default_factory=dict)

    def bind(self, name: str, value: ast.expr | str | None) -> None:
        redirected = self.redirects.get(name, self)
        if redirected is not self:
            redirected.bind(name, value)
            return
        self.bindings.setdefault(name, []).append(value)
        if (isinstance(value, ast.expr) and qualified_name(value, {})) or (
            isinstance(value, str) and not value.startswith("<local>.")
        ):
            self.aliases.add(name)

    def owner(self, name: str) -> _NameScope | None:
        redirected = self.redirects.get(name, self)
        if redirected is not self:
            return redirected.owner(name)
        if name in self.bindings:
            return self
        return self.parent.owner(name) if self.parent is not None else None


def _literal_items(node: ast.expr) -> list[ast.expr | None] | None:
    """The items of a literal tuple, list, or set that unpacks nothing, or None for any other expression."""
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)) and not any(
        isinstance(item, ast.Starred) for item in node.elts
    ):
        return [*node.elts]
    return None


class _BindingReader(ast.NodeVisitor):
    def __init__(self, tree: ast.Module, in_place_updates: bool) -> None:
        self.scope = _NameScope(None)
        self.scopes: dict[int, _NameScope] = {}
        self.values: dict[int, list[ast.expr | None]] = {}
        for node in ast.walk(tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
                for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    self._pair(target, node.value)
            elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
                for item in _literal_items(node.iter) or [None]:
                    self._pair(node.target, item)
            elif isinstance(node, ast.withitem) and node.optional_vars is not None:
                self._pair(node.optional_vars, node.context_expr)
        self.annotations = {
            id(node.target) for node in ast.walk(tree) if isinstance(node, ast.AnnAssign) and node.value is None
        }
        # The names an augmented assignment updates, which keep their binding when it updates the object in place.
        self.updates = {
            id(node.target)
            for node in ast.walk(tree)
            if in_place_updates and isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name)
        }
        self._declare(tree)
        self.visit(tree)

    def _pair(self, target: ast.expr, value: ast.expr | None) -> None:
        """Record what each name in an assignment or loop target is bound to: the matching item of a literal tuple or
        list unpacked into it, or None for a name whose value is built some other way, such as a starred name."""
        if isinstance(target, ast.Name):
            self.values.setdefault(id(target), []).append(value)
            return
        if isinstance(target, ast.Starred):
            self._pair(target.value, None)
            return
        if not isinstance(target, (ast.Tuple, ast.List)):
            return
        items = _literal_items(value) if isinstance(value, (ast.Tuple, ast.List)) else None
        star = next((index for index, part in enumerate(target.elts) if isinstance(part, ast.Starred)), None)
        if items is not None and star is not None:
            tail = len(target.elts) - star - 1
            items = [*items[:star], None, *items[len(items) - tail :]] if len(items) >= star + tail else None
        if items is None or len(items) != len(target.elts):
            items = [None] * len(target.elts)
        for part, item in zip(target.elts, items, strict=True):
            self._pair(part, item)

    def _declare(self, tree: ast.AST) -> None:
        """Reserve lexical locals before visiting nested functions, including a nonlocal bound later in its parent."""
        nodes: list[ast.AST] = []

        def visit(node: ast.AST) -> None:
            nodes.append(node)
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                    nodes.append(child)
                elif not isinstance(child, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                    visit(child)

        visit(tree)
        declared_elsewhere = {
            name for node in nodes if isinstance(node, (ast.Global, ast.Nonlocal)) for name in node.names
        }
        names = {node.id for node in nodes if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del))}
        names |= {
            node.name
            for node in nodes
            if node is not tree and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        }
        names |= {
            name
            for node in nodes
            if isinstance(node, (ast.Import, ast.ImportFrom))
            for found in module_imports(node)
            for name, _ in found.bindings
        }
        for name in names - declared_elsewhere:
            self.scope.bindings.setdefault(name, [])

    @override
    def visit(self, node: ast.AST) -> None:
        self.scopes[id(node)] = self.scope
        super().visit(node)

    @override
    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, (ast.Store, ast.Del)) and id(node) not in self.annotations | self.updates:
            for value in self.values.get(id(node), [None]):
                self.scope.bind(node.id, value)

    def _argument_defaults(self, arguments: ast.arguments) -> None:
        for expression in [*arguments.defaults, *arguments.kw_defaults]:
            if expression is not None:
                self.visit(expression)

    def _argument_annotations(self, arguments: ast.arguments) -> None:
        for argument in [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]:
            if argument.annotation is not None:
                self.visit(argument.annotation)
        for variadic in [arguments.vararg, arguments.kwarg]:
            if variadic is not None and variadic.annotation is not None:
                self.visit(variadic.annotation)

    def _parameters(self, arguments: ast.arguments) -> None:
        """Bind each parameter as a local value, or to its default, whatever expression the default is, as an
        assignment binds it: what a caller passes is never resolved, so a call through the parameter is read as a call
        of its default, a default that is itself a call, as `lib=ctypes.WinDLL("kernel32")`, included."""
        positional = [*arguments.posonlyargs, *arguments.args]
        defaults: dict[int, ast.expr | None] = {
            id(argument): default
            for argument, default in [
                *zip(positional[len(positional) - len(arguments.defaults) :], arguments.defaults, strict=True),
                *zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True),
            ]
        }
        for argument in [*positional, *arguments.kwonlyargs, arguments.vararg, arguments.kwarg]:
            if argument is None:
                continue
            self.scopes[id(argument)] = self.scope
            default = defaults.get(id(argument))
            self.scope.bind(argument.arg, default if default is not None else f"<local>.{argument.arg}")

    @override
    def visit_Import(self, node: ast.Import) -> None:
        for found in module_imports(node):
            for name, target in found.bindings:
                self.scope.bind(name, target)
                owner = self.scope.owner(name)
                if owner is not None:
                    owner.imports.add(name)

    @override
    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            target = f"{node.module}.{alias.name}" if node.level == 0 and node.module else f"<local>.{alias.name}"
            name = alias.asname or alias.name
            self.scope.bind(name, target)
            owner = self.scope.owner(name)
            if owner is not None:
                owner.imports.add(name)

    def _annotation_scope(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.TypeAlias) -> None:
        """Enter the annotation scope a function's, a class's, or a type statement's type parameters bind their names
        in, each a local value, as a definition's name is: the scope its annotations, a class's bases, a type
        statement's value, and its body see. A node with no type parameters opens none.

        A function's or a class's annotation scope sits under the nearest scope around it that is not a class, as a
        method's body does, so a class around it lends its names to none of it. Stated limit: Python lets the
        annotations, the bases, and the bounds there read the names of a class around it, which this reads as the
        enclosing scope's."""
        names = type_parameter_names(node)
        if not names:
            return
        outer = self.scope
        while not isinstance(node, ast.TypeAlias) and outer.is_class and outer.parent is not None:
            outer = outer.parent
        self.scope = _NameScope(outer)
        for name in names:
            self.scope.bind(name, f"<local>.{name}")

    def _definition(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> None:
        self.scope.bind(node.name, f"<local>.{node.name}")
        parent = self.scope
        arguments = node.args if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) else None
        generic = bool(node.type_params)
        # A generic definition's decorators and defaults run outside its annotation scope, and the rest inside it; one
        # with no type parameters reads them all in its parent, in the order it always has.
        outside = [*node.decorator_list] if generic else []
        for decorator in outside:
            self.visit(decorator)
        if arguments is not None and generic:
            self._argument_defaults(arguments)
        self._annotation_scope(node)
        for child in ast.iter_child_nodes(node):
            held = [*node.body, *outside]
            if not any(child is item for item in held) and not isinstance(child, ast.arguments):
                self.visit(child)
        if arguments is not None and not generic:
            self._argument_defaults(arguments)
        if arguments is not None:
            self._argument_annotations(arguments)
        enclosing = self.scope if generic else parent
        while arguments is not None and not generic and enclosing.is_class and enclosing.parent is not None:
            enclosing = enclosing.parent
        self.scope = _NameScope(enclosing, isinstance(node, ast.ClassDef))
        self._declare(node)
        if arguments is not None:
            self._parameters(arguments)
        for statement in node.body:
            self.visit(statement)
        self.scope = parent

    @override
    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._definition(node)

    @override
    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._definition(node)

    @override
    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._definition(node)

    @override
    def visit_TypeAlias(self, node: ast.TypeAlias) -> None:
        self.visit(node.name)
        parent = self.scope
        self._annotation_scope(node)
        for child in [*node.type_params, node.value]:
            self.visit(child)
        self.scope = parent

    @override
    def visit_Lambda(self, node: ast.Lambda) -> None:
        self._argument_defaults(node.args)
        self._argument_annotations(node.args)
        parent = self.scope
        self.scope = _NameScope(parent)
        self._parameters(node.args)
        self.visit(node.body)
        self.scope = parent

    def _comprehension(self, node: ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp) -> None:
        self.visit(node.generators[0].iter)
        parent = self.scope
        self.scope = _NameScope(parent, is_comprehension=True)
        for index, generator in enumerate(node.generators):
            self.visit(generator.target)
            if index:
                self.visit(generator.iter)
            for condition in generator.ifs:
                self.visit(condition)
        for expression in [node.key, node.value] if isinstance(node, ast.DictComp) else [node.elt]:
            self.visit(expression)
        self.scope = parent

    @override
    def visit_ListComp(self, node: ast.ListComp) -> None:
        self._comprehension(node)

    @override
    def visit_SetComp(self, node: ast.SetComp) -> None:
        self._comprehension(node)

    @override
    def visit_DictComp(self, node: ast.DictComp) -> None:
        self._comprehension(node)

    @override
    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
        self._comprehension(node)

    @override
    def visit_NamedExpr(self, node: ast.NamedExpr) -> None:
        scope = self.scope
        while scope.is_comprehension and scope.parent is not None:
            scope = scope.parent
        if isinstance(node.target, ast.Name):
            scope.bind(node.target.id, node.value)
        self.visit(node.value)

    @override
    def visit_Global(self, node: ast.Global) -> None:
        scope = self.scope
        while scope.parent is not None:
            scope = scope.parent
        self.scope.redirects.update(dict.fromkeys(node.names, scope))

    @override
    def visit_Nonlocal(self, node: ast.Nonlocal) -> None:
        parent = self.scope.parent
        if parent is not None:
            for name in node.names:
                self.scope.redirects[name] = parent.owner(name) or parent

    @override
    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if node.name is not None:
            self.scope.bind(node.name, None)
        self.generic_visit(node)

    @override
    def visit_Match(self, node: ast.Match) -> None:
        self.visit(node.subject)
        for case in node.cases:
            # A case's whole pattern captured by name binds the subject itself; any other capture binds a part of it.
            if isinstance(case.pattern, ast.MatchAs) and case.pattern.name is not None:
                self.scope.bind(case.pattern.name, node.subject)
                if case.pattern.pattern is not None:
                    self.visit(case.pattern.pattern)
            else:
                self.visit(case.pattern)
            if case.guard is not None:
                self.visit(case.guard)
            for statement in case.body:
                self.visit(statement)

    @override
    def visit_MatchAs(self, node: ast.MatchAs) -> None:
        if node.name is not None:
            self.scope.bind(node.name, None)
        self.generic_visit(node)

    @override
    def visit_MatchStar(self, node: ast.MatchStar) -> None:
        if node.name is not None:
            self.scope.bind(node.name, None)

    @override
    def visit_MatchMapping(self, node: ast.MatchMapping) -> None:
        if node.rest is not None:
            self.scope.bind(node.rest, None)
        self.generic_visit(node)


# The dotted name each name or attribute a binding holds stands for, read once for each scope's aliases.
AliasWalk = MemoizedWalk[ast.expr, str]


class CallableResolver:
    """Resolve import and simple-assignment aliases in their lexical scopes, never guessing after a rebinding.

    A simple assignment binds a name to a name or an attribute: an assignment or an assignment expression, an item of
    a literal tuple or list unpacked or looped over, a parameter's default, or the subject a case captures whole.
    Other value construction is not an alias, such as a call's result, an item of anything but a literal, a with
    target, or a caught exception. Once a name is an alias, any other binding makes it unresolvable.

    An augmented assignment to a name binds it again, since `name += ...` may bind a new object, unless the reader is
    given in_place_updates, for a policy whose objects an augmented assignment updates in place, as `environ |= ...`
    updates os.environ and leaves the name bound to it.
    """

    def __init__(self, tree: ast.Module, in_place_updates: bool = False) -> None:
        self.tree = tree
        self.scopes = _BindingReader(tree, in_place_updates).scopes
        self._aliases: dict[int, dict[str, str]] = {}
        self.shape: _ModuleShape | None = None
        self.walk: _ReferenceWalk | None = None

    def _bound_name(self, name: str, scope: _NameScope, walk: AliasWalk) -> str:
        """The dotted name a name stands for in a scope, its one value's read once for the question by its walk; ""
        for a name bound more than once, or whose value leads back to itself."""
        owner = scope.owner(name)
        if owner is None:
            return name if name in BUILTIN_NAMES else ""
        values = owner.bindings[name]
        if len(values) != 1:
            return ""
        value = values[0]
        if isinstance(value, str):
            return value
        if isinstance(value, (ast.Name, ast.Attribute)):
            return walk(value)
        return f"<local>.{name}"

    def _name(self, node: ast.AST, walk: AliasWalk) -> str:
        if isinstance(node, ast.Name):
            return self._bound_name(node.id, self.scopes[id(node)], walk)
        if isinstance(node, ast.Attribute):
            base = self._name(node.value, walk)
            return f"{base}.{node.attr}" if base else ""
        return ""

    def aliases(self, node: ast.AST) -> dict[str, str]:
        scope = self.scopes[id(node)]
        if id(scope) not in self._aliases:
            names: set[str] = set()
            parent: _NameScope | None = scope
            while parent is not None:
                names.update(parent.bindings)
                parent = parent.parent
            walk: AliasWalk = MemoizedWalk(self._name, "")
            read: set[int] = set()
            for name in sorted(names):
                # Each value a name leads through is read deepest first, so each read finds the next one's answer
                # kept, and a run of rebindings, one statement each, never recurses once per binding.
                for value in reversed(self._alias_chain(name, scope, read)):
                    walk(value)
                    read.add(id(value))
            self._aliases[id(scope)] = {name: self._bound_name(name, scope, walk) for name in names}
        return self._aliases[id(scope)]

    def _alias_chain(self, name: str, scope: _NameScope, read: set[int]) -> list[ast.expr]:
        """The values _bound_name reads a name through, in the order it meets them: the name's one value, a name or an
        attribute, then the value of the name that value starts from, and so on, until a value of another kind, a
        name bound more or less than once, a value met before, or one in `read`, which the walk has read already."""
        chain: list[ast.expr] = []
        seen: set[int] = set()
        while (owner := scope.owner(name)) is not None and len(values := owner.bindings[name]) == 1:
            value = values[0]
            if not isinstance(value, ast.Name | ast.Attribute) or id(value) in seen or id(value) in read:
                break
            seen.add(id(value))
            chain.append(value)
            base: ast.expr = value
            while isinstance(base, ast.Attribute):
                base = base.value
            if not isinstance(base, ast.Name):
                break
            name, scope = base.id, self.scopes[id(base)]
        return chain

    def name(self, node: ast.AST) -> str:
        return qualified_name(node, self.aliases(node))

    def function(self, call: ast.Call) -> ast.expr:
        """The original callable expression, so a bound path method keeps its receiver and argument positions."""
        return self.original(call.func)

    def original(self, node: ast.expr) -> ast.expr:
        """The expression a name stands for, followed through each name the module binds once to a name or an
        attribute, or the expression itself."""
        seen: set[int] = set()
        while isinstance(node, ast.Name) and id(node) not in seen:
            seen.add(id(node))
            owner = self.scopes[id(node)].owner(node.id)
            values = owner.bindings[node.id] if owner is not None else []
            if len(values) != 1 or not isinstance(values[0], (ast.Name, ast.Attribute)):
                break
            node = values[0]
        return node

    def unresolved(self, call: ast.Call) -> bool:
        if self.name(call.func):
            return False
        root = call.func
        while isinstance(root, ast.Attribute):
            root = root.value
        if not isinstance(root, ast.Name):
            return False
        owner = self.scopes[id(root)].owner(root.id)
        return (
            owner is not None
            and root.id in owner.aliases
            and (isinstance(call.func, ast.Name) or self._imported(root.id, owner))
        )

    def _imported(self, name: str, scope: _NameScope) -> bool:
        """Whether a name reaches an import through the names its bindings take an attribute of, or are.

        It reads the names from a list of its own, never recursing once per binding, and reads each (scope, name) once
        a question: what a name reaches depends only on the scope that owns it and the name, and the answer is an any,
        so a name read before reached no import, or is waiting to be read; a name that had reached one would have ended
        the question."""
        read: set[tuple[int, str]] = set()
        pending = [(name, scope)]
        while pending:
            name, scope = pending.pop()
            owner = scope.owner(name)
            if owner is None or (key := (id(owner), name)) in read:
                continue
            read.add(key)
            if name in owner.imports:
                return True
            for value in owner.bindings[name]:
                while isinstance(value, ast.Attribute):
                    value = value.value
                if isinstance(value, ast.Name):
                    pending.append((value.id, self.scopes[id(value)]))
        return False

    def problems(self, path: str, skipped: set[int] | None = None) -> list[str]:
        return [
            f"{path}:{node.lineno} cannot resolve callable alias {ast.unparse(node.func)}; "
            "use a single binding to a known callable"
            for node in ast.walk(self.tree)
            if isinstance(node, ast.Call) and (skipped is None or id(node) not in skipped) and self.unresolved(node)
        ]


def module_lookup(node: ast.expr, resolver: CallableResolver) -> str:
    """The module an expression reaches by its name rather than by an import statement, through the module's imports:
    an importlib.import_module or __import__ call, sys.modules indexed, or a name the module binds once to one of
    these, as its dotted name when that name is one string literal and COMPUTED_NAME when it is anything else; "" for
    any other expression. An __import__ of a dotted name without a fromlist returns its top-level package, as Python's
    does."""
    if isinstance(node, ast.Name):
        owner = resolver.scopes[id(node)].owner(node.id)
        values = owner.bindings[node.id] if owner is not None else []
        bound = values[0] if len(values) == 1 else None
        return module_lookup(bound, resolver) if isinstance(bound, ast.Call | ast.Subscript) else ""
    if isinstance(node, ast.Subscript) and resolver.name(node.value) == "sys.modules":
        key = node.slice
        return key.value if isinstance(key, ast.Constant) and isinstance(key.value, str) else COMPUTED_NAME
    if not isinstance(node, ast.Call) or (loader := resolver.name(node.func)) not in MODULE_LOADERS:
        return ""
    name = call_argument(node, 0, "name")
    if not isinstance(name, ast.Constant) or not isinstance(name.value, str):
        return COMPUTED_NAME
    if loader != "importlib.import_module" and call_argument(node, 3, "fromlist") is None:
        return name.value.partition(".")[0]
    return name.value


# The call that binds a function to arguments given ahead, which a later call of its result runs with those first.
PARTIAL_CALLS = frozenset({"functools.partial"})
BUILTINS_PREFIX = "builtins."


@dataclass(frozen=True)
class AttributeLookup:
    """One attribute an expression reads by its name: the object it is read on, the expression that gives the name,
    whether the expression's value is that attribute itself, which an attrgetter given more than one name is not,
    since it returns a tuple of them, and whether the expression calls the attribute, as a methodcaller applied to the
    object does."""

    receiver: ast.expr
    name: ast.expr
    alone: bool
    called: bool = False


def attribute_lookups(node: ast.AST, names: Callable[[ast.expr], Iterable[str]]) -> list[AttributeLookup]:
    """Each attribute a node reads by its name, in every form of the one catalogue: a call of an ATTRIBUTE_READERS
    entry given the object and the name, as getattr(os, "environ") or inspect.getattr_static(os, "environ"); the
    object's own LOOKUP_METHOD, as os.__getattribute__("environ"); an ATTRIBUTE_GETTERS getter applied to the object,
    one lookup for each name it is given; a METHOD_CALLERS caller applied to the object, one lookup of the method its
    first argument names, which it calls; and a subscript of the object's namespace, as vars(os)["environ"] or
    os.__dict__["environ"]. `names` gives every qualified name an expression may stand for, so each policy resolves a
    callable its own way. Empty for any other node; a form given no object or no name reads nothing."""
    if isinstance(node, ast.Subscript):
        holder = node.value
        if isinstance(holder, ast.Attribute) and holder.attr == NAMESPACE_ATTRIBUTE:
            return [AttributeLookup(holder.value, node.slice, alone=True)]
        if (
            isinstance(holder, ast.Call)
            and len(holder.args) == 1
            and not isinstance(holder.args[0], ast.Starred)
            and any(name in NAMESPACE_READERS for name in names(holder.func))
        ):
            return [AttributeLookup(holder.args[0], node.slice, alone=True)]
        return []
    if not isinstance(node, ast.Call):
        return []
    function = node.func
    if any(name in ATTRIBUTE_READERS for name in names(function)):
        attribute = call_argument(node, 1, "name", "attr")
        receiver = node.args[0] if node.args and not isinstance(node.args[0], ast.Starred) else None
        return [] if receiver is None or attribute is None else [AttributeLookup(receiver, attribute, alone=True)]
    if isinstance(function, ast.Attribute) and function.attr == LOOKUP_METHOD:
        attribute = call_argument(node, 0, "name")
        return [] if attribute is None else [AttributeLookup(function.value, attribute, alone=True)]
    if (
        isinstance(function, ast.Call)
        and node.args
        and not isinstance(node.args[0], ast.Starred)
        and any(name in ATTRIBUTE_GETTERS for name in names(function.func))
    ):
        alone = len(function.args) == 1 and not isinstance(function.args[0], ast.Starred)
        return [AttributeLookup(node.args[0], attribute, alone=alone) for attribute in function.args]
    if (
        isinstance(function, ast.Call)
        and node.args
        and not isinstance(node.args[0], ast.Starred)
        and any(name in METHOD_CALLERS for name in names(function.func))
        and (method := call_argument(function, 0)) is not None
    ):
        return [AttributeLookup(node.args[0], method, alone=False, called=True)]
    return []


def literal_lookups(
    node: ast.AST, names: Callable[[ast.expr], Iterable[str]], *, tests: bool = False
) -> list[tuple[AttributeLookup, str]]:
    """Each lookup attribute_lookups reads in a node whose name is one string literal, with that literal, which may be
    dotted, as an attrgetter's names a path through more than one attribute; with `tests`, also an ATTRIBUTE_TESTS
    call given the object and a literal name, as a lookup whose value is not the attribute. A lookup by a name computed
    at run time is left out, for a policy that reads one to read through attribute_lookups."""
    lookups = attribute_lookups(node, names)
    if tests and isinstance(node, ast.Call) and any(name in ATTRIBUTE_TESTS for name in names(node.func)):
        attribute = call_argument(node, 1, "name")
        receiver = node.args[0] if node.args and not isinstance(node.args[0], ast.Starred) else None
        if receiver is not None and attribute is not None:
            lookups.append(AttributeLookup(receiver, attribute, alone=False))
    return [
        (lookup, lookup.name.value)
        for lookup in lookups
        if isinstance(lookup.name, ast.Constant) and isinstance(lookup.name.value, str)
    ]


def constant_attribute(lookup: AttributeLookup) -> str | None:
    """The attribute a lookup reads when a string literal names one attribute, or None for a name computed at run time
    or a dotted path, which an attrgetter follows through more than one attribute."""
    name = lookup.name
    if isinstance(name, ast.Constant) and isinstance(name.value, str) and "." not in name.value:
        return name.value
    return None


@dataclass
class ResolvedCall:
    """One way a call may run once each name, getattr of a constant name, and functools.partial is followed: the
    qualified name of what it calls ("" when it has none), the attribute it calls ("" when it calls none) and the
    receiver that attribute is looked up on, and the positional arguments and keywords it runs with, a partial's ahead
    of the call's own and each `**` of a literal dict or a dict() call of keywords, or of a name bound to one, with
    every key a constant subscript store, an `update`, or a `setdefault` adds to that name, spread into keywords. Each
    keyword holds every value it may take. A `**` it cannot read is kept in unread."""

    name: str
    attribute: str
    receiver: ast.expr | None
    args: list[ast.expr]
    keywords: dict[str, list[ast.expr]]
    unread: list[ast.expr]


@dataclass(frozen=True)
class Reference:
    """What an expression may name: its qualified name ("" when none), and the attribute and receiver for an attribute
    or a getattr of a constant name."""

    name: str
    attribute: str
    receiver: ast.expr | None


class _ModuleShape:
    """A module's statements as the binding reader needs them to tell which bindings reach a use: each node's parent,
    and each statement's list and position in it."""

    def __init__(self, tree: ast.Module) -> None:
        self.parents: dict[int, ast.AST] = {}
        self.places: dict[int, tuple[int, int]] = {}
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                self.parents[id(child)] = node
            for _, value in ast.iter_fields(node):
                if isinstance(value, list):
                    for index, item in enumerate(value):
                        if isinstance(item, ast.stmt):
                            self.places[id(item)] = (id(value), index)

    def statements(self, node: ast.AST) -> list[ast.stmt]:
        """The statements that hold a node, innermost first."""
        found: list[ast.stmt] = []
        current: ast.AST | None = node
        while current is not None:
            if isinstance(current, ast.stmt):
                found.append(current)
            current = self.parents.get(id(current))
        return found


def _shape(resolver: CallableResolver) -> _ModuleShape:
    """The resolver's module shape, read once and kept on the resolver."""
    if resolver.shape is None:
        resolver.shape = _ModuleShape(resolver.tree)
    return resolver.shape


# The statements that run their body again, so a binding late in it reaches a read early in it.
LOOPS = (ast.For, ast.AsyncFor, ast.While)


def _assigned_value(binding: ast.AST, shape: _ModuleShape) -> ast.expr | None:
    """The value an assignment, an annotated one, or an assignment expression evaluates before it binds the name a
    binding's value is for, the whole of a literal tuple or list unpacked; None for any other binding or change."""
    node = binding
    parent = shape.parents.get(id(node))
    while isinstance(parent, ast.Tuple | ast.List):
        node, parent = parent, shape.parents.get(id(parent))
    if isinstance(parent, ast.Assign | ast.AnnAssign | ast.NamedExpr) and parent.value is node:
        return node
    return None


def _within(node: ast.AST, expression: ast.expr, shape: _ModuleShape) -> bool:
    """Whether a node is an expression or lies in it, within the statement that holds them."""
    current: ast.AST | None = node
    while current is not None and not isinstance(current, ast.stmt):
        if current is expression:
            return True
        current = shape.parents.get(id(current))
    return False


def _reaches(binding: ast.AST, others: list[ast.expr], use: ast.AST, shape: _ModuleShape) -> bool:
    """Whether a binding's value may reach a use in the same scope: unless it comes after the use in the statement list
    that holds both, outside any loop, or another binding of the name in the same list comes after it and before the
    use, as a second assignment in straight-line code replaces the first. A binding in a branch, a try, or a handler
    is not replaced by one outside it, and one after the use inside a loop reaches the use's next pass.

    An assignment's value is evaluated before it binds the name, so its own binding does not reach a read in that
    value, as in `options = dict(**options)`, unless a loop holds it and runs it again, as `node = node.parent` in a
    loop reads the binding the last pass made; a while loop's test counts, as it runs again each pass. A stated limit:
    a for loop's iterable and a with item's expression are read as any other statement's part, so the binding they
    make reaches a read in them. The rule is for a binding of the name, one of `others`: a change to what the name
    holds, as `options.update(shell=True)` beside the read in one tuple, is read as before."""
    value = _assigned_value(binding, shape)
    if (
        value is not None
        and any(other is binding for other in others)
        and _within(use, value, shape)
        and not any(isinstance(statement, LOOPS) for statement in shape.statements(value))
    ):
        return False
    # Every binding's value and every read lie in a statement, and every statement in a list of its parent's.
    place = shape.places[id(shape.statements(binding)[0])]
    holder = next(
        (statement for statement in shape.statements(use) if shape.places[id(statement)][0] == place[0]), None
    )
    if holder is None:
        return True
    use_index = shape.places[id(holder)][1]
    if place[1] > use_index:
        # A binding after the read reaches it on a loop's next pass, unless one before the read replaces it.
        looped = any(isinstance(statement, LOOPS) for statement in shape.statements(holder)[1:])
        return looped and not any(
            other is not binding
            and shape.places[id(shape.statements(other)[0])][0] == place[0]
            and shape.places[id(shape.statements(other)[0])][1] < use_index
            for other in others
        )
    for other in others:
        other_place = shape.places[id(shape.statements(other)[0])]
        # A binding in the statement that holds the read, as a loop's target, is not one before it.
        if other is not binding and other_place[0] == place[0] and place[1] < other_place[1] < use_index:
            return False
    return True


def bound_values(node: ast.expr, resolver: CallableResolver) -> list[ast.expr]:
    """Every expression a name may stand for at the place it is read, followed through each name in turn: each value
    the scope that owns it binds, by an assignment, an annotated one, an assignment expression, a literal tuple's item,
    a loop over a literal, or a with item, `global` and `nonlocal` followed to the owner, that may reach the read; a
    name with a binding of another kind, as an import, stands for itself too. Any other expression stands for itself.
    A refusal policy reads a name as risky when any of these is."""
    found: list[ast.expr] = []
    pending: list[ast.expr] = [node]
    seen: set[int] = set()
    shape = _shape(resolver)
    while pending:
        current = pending.pop(0)
        if id(current) in seen:
            continue
        seen.add(id(current))
        if not isinstance(current, ast.Name) or not isinstance(current.ctx, ast.Load):
            found.append(current)
            continue
        scope = resolver.scopes.get(id(current))
        owner = scope.owner(current.id) if scope is not None else None
        values = owner.bindings[current.id] if owner is not None else []
        expressions = [value for value in values if isinstance(value, ast.expr)]
        other_kind = len(expressions) != len(values)
        if owner is scope:
            expressions = [value for value in expressions if _reaches(value, expressions, current, shape)]
        if not expressions or other_kind:
            found.append(current)
        pending += expressions
    return found


def resolved_references(node: ast.expr, resolver: CallableResolver) -> list[Reference]:
    """Each thing an expression may name, once bound_values follows it: its qualified name through the module's
    imports, with `builtins.` dropped so `builtins.float` reads as float ("" when it names nothing the imports reach),
    and, for an attribute, a getattr of a constant name, or an operator.attrgetter of one applied to an object, that
    attribute and the receiver it is looked up on. Each distinct reference is returned once, in the order the bindings
    are read.

    Each binding's value is read once. A binding whose value may lead back to itself, as `x = x.parent` in a loop,
    names nothing through the bindings that lead back to it, whose names would never end: its attribute and receiver
    are kept with no name. So a loop that rebinds a name from itself in several branches reads as one step from each
    binding outside the loop, never as one chain for each order the branches may run in. A stated limit: through a
    group of two or more bindings that lead back to each other, nothing beyond the group is named, so with
    `y = ctypes` and then `x = y.windll` and `y = x.kernel32` in a loop, `y` names `ctypes` and an unnamed
    `kernel32`, never `ctypes.windll.kernel32`, which a walk per path would have formed. What a value names depends
    only on the module, never on the expression asked about, so the walk is kept on the resolver and a later call
    reads each value it has read again from what it kept."""
    # A walk an exception left part way through is dropped, not kept with values it never finished.
    walk = resolver.walk if resolver.walk is not None else _ReferenceWalk(resolver)
    resolver.walk = None
    found = walk.references(node)
    resolver.walk = walk
    return found


# The reference of an expression that names nothing.
_UNNAMED = Reference("", "", None)


class _ReferenceWalk:
    """The walk resolved_references keeps on a resolver: each binding's value is read once, by Tarjan's walk over the
    values a value's receiver may stand for, so a value that a strongly connected group of values leads back to reads
    every member of its group as naming nothing, whatever order the walk enters the group in, and a value outside it as
    what that value names, read once and kept."""

    def __init__(self, resolver: CallableResolver) -> None:
        self.resolver = resolver
        self.order: dict[int, int] = {}
        self.low: dict[int, int] = {}
        # The values entered whose group is not finished, and the values being read, innermost last.
        self.stack: list[int] = []
        self.reading: list[int] = []
        self.found: dict[int, list[Reference]] = {}
        self.finished: set[int] = set()
        # The values an _enter_chain under way has yet to enter, which a read they lead back to enters at once.
        self.chained: set[int] = set()

    def references(self, node: ast.expr) -> list[Reference]:
        values = bound_values(node, self.resolver)
        self._enter_deepest_first(node, values)
        found: list[Reference] = []
        for value in values:
            found += self._value(value)
        return list(dict.fromkeys(found))

    def names(self, node: ast.expr) -> list[str]:
        return list(dict.fromkeys(reference.name for reference in self.references(node)))

    def _enter_deepest_first(self, node: ast.expr, values: list[ast.expr]) -> None:
        """Enter, deepest first, each value not yet entered that a name leads through: each of `values`, which
        bound_values gives for the expression, then each value it gives for each name a read of such a value asks
        the names of, as _bases finds them, and so on; a value entered already ends its branch. Each read then finds
        the value its receiver stands for entered, so a run of rebindings, one statement each, as `x2 = x1.a`,
        `x2 = getattr(x1, "a")`, or `x2 = vars(x1)["a"]`, never recurses once per binding. What a value names does not
        depend on the order the walk enters it in, so entering them so names what reading them from the outside in
        would."""
        met: list[ast.expr] = []
        seen: set[int] = set()
        pending = [(node, values)]
        while pending:
            current, given = pending.pop()
            for value in given:
                if id(value) in seen or id(value) in self.order:
                    continue
                seen.add(id(value))
                met.append(value)
                pending += [
                    (base, bound_values(base, self.resolver)) for base in self._bases(value) if base is not current
                ]
        for value in reversed(met):
            self._value(value)

    def _bases(self, value: ast.expr) -> list[ast.Name]:
        """The names a read of a value may reach through the links _enter_chain enters: each name its function link
        is, or the receiver of any lookup of an attribute by its name its shape may be, and each one theirs lead to,
        through every link that is an attribute, a call, or a subscript. A lookup is read by its shape alone, as if its
        function were each kind of reader attribute_lookups knows in turn, since asking what the function names would
        read the values this enters first; entering a value a read never asks about changes nothing it names."""
        bases: list[ast.Name] = []
        links = [value]
        while links:
            link = links.pop()
            if isinstance(link, ast.Name):
                bases.append(link)
                continue
            receivers = [
                lookup.receiver
                for readers in LOOKUP_READER_KINDS
                for lookup in attribute_lookups(link, functools.partial(_readers_of_kind, readers))
            ]
            links += [inner for inner in (_function_link(link), *receivers) if inner is not None]
        return bases

    def _value(self, value: ast.expr) -> list[Reference]:
        key = id(value)
        if key in self.chained and key not in self.order:
            # A link whose chain is being entered, reached again through a binding that leads back to it, as
            # `obj = obj()` in a loop does: it is entered here, as the walk enters any value it reaches.
            self._enter(value)
        elif key not in self.order:
            self._enter_chain(value)
        if key in self.finished:
            return self.found[key]
        # The value is in the group of the value being read: it leads back to it.
        reader = self.reading[-1]
        self.low[reader] = min(self.low[reader], self.low[key])
        return [_UNNAMED]

    def _enter_chain(self, value: ast.expr) -> None:
        """Enter a value and, innermost first, each link inside it that _read asks the names of: an attribute's object,
        a call's function, and the object a lookup of one constant attribute reads it on, as getattr(x, "a") does,
        each that is itself an attribute, a call, or a subscript. Each link's read then finds the links inside it
        already entered, so the walk recurses a fixed depth for a value, never once per link of a chain such as
        `a.b.c`, `x.f().g()`, or nested getattr calls, which python_reader takes up to nesting_depth's
        TREE_DEPTH_LIMIT. A link stands for itself, as bound_values reads any expression but a name, and what a member
        of a group reads does not depend on the order the walk enters the group in, so entering the links first names
        what reading them from the outside in would. A lookup's object is known once the call's function is read, so
        a link is visited after its function and before its object. Each link waiting to be entered is marked, so a
        read of a function or an object that leads back to it through a binding enters it then, as reading it from the
        outside in would, rather than starting its chain again. A stated limit: a chain entered so, which a binding a
        loop carries leads back to, is read from the outside in and recurses once per link from there, so a file that
        rebinds a name to a chain of a hundred and more links in a loop, as `a = a.b.b...` does, can still overflow
        the walk; no code in this repository writes one."""
        marked: list[int] = []

        def wait(link: ast.expr, function_read: bool) -> None:
            pending.append((link, function_read))
            if id(link) not in self.chained:
                self.chained.add(id(link))
                marked.append(id(link))

        pending: list[tuple[ast.expr, bool]] = []
        wait(value, False)
        while pending:
            node, function_read = pending.pop()
            if id(node) in self.order:
                continue
            if not function_read:
                wait(node, True)
                inner = _chained(_function_link(node))
                if inner is not None:
                    wait(inner, False)
                continue
            receiver = _chained(self._lookup_receiver(node))
            if id(node) in self.order:
                continue
            if receiver is not None and id(receiver) not in self.order:
                wait(node, True)
                wait(receiver, False)
                continue
            self._enter(node)
        self.chained.difference_update(marked)

    def _lookup_receiver(self, value: ast.expr) -> ast.expr | None:
        """The object _read reads one constant attribute of a call or a subscript on, or None for any other value."""
        if not isinstance(value, ast.Call | ast.Subscript):
            return None
        lookups = attribute_lookups(value, self.names)
        if len(lookups) == 1 and lookups[0].alone and constant_attribute(lookups[0]) is not None:
            return lookups[0].receiver
        return None

    def _enter(self, value: ast.expr) -> None:
        key = id(value)
        self.order[key] = self.low[key] = len(self.order)
        # The value's group is the values entered from here on that are still unfinished when it is read.
        place = len(self.stack)
        self.stack.append(key)
        self.reading.append(key)
        self.found[key] = self._read(value)
        self.reading.pop()
        if self.low[key] == self.order[key]:
            self.finished.update(self.stack[place:])
            del self.stack[place:]

    def _read(self, value: ast.expr) -> list[Reference]:
        if isinstance(value, ast.Call | ast.Subscript):
            lookups = attribute_lookups(value, self.names)
            if len(lookups) == 1 and lookups[0].alone and (attribute := constant_attribute(lookups[0])) is not None:
                receiver = lookups[0].receiver
                owners = self.names(receiver) or [""]
                return list(
                    dict.fromkeys(
                        Reference(f"{owner}.{attribute}" if owner else "", attribute, receiver) for owner in owners
                    )
                )
            return [_UNNAMED]
        if isinstance(value, ast.Attribute):
            owners = self.names(value.value) or [""]
            return list(
                dict.fromkeys(
                    Reference(
                        f"{owner}.{value.attr}".removeprefix(BUILTINS_PREFIX) if owner else "", value.attr, value.value
                    )
                    for owner in owners
                )
            )
        if isinstance(value, ast.Name) and id(value) in self.resolver.scopes:
            return [Reference(self.resolver.name(value).removeprefix(BUILTINS_PREFIX), "", None)]
        return [_UNNAMED]


def _readers_of_kind(readers: frozenset[str], _: ast.expr) -> frozenset[str]:
    """The names of one kind of lookup reader, which _ReferenceWalk._bases gives attribute_lookups for any function, so
    a value is read by its shape as that kind."""
    return readers


def _function_link(value: ast.expr) -> ast.expr | None:
    """The link _ReferenceWalk._read asks the names of before any other in a value: an attribute's object, a call's
    function, or the function of the one-argument call a subscript's object is, as attribute_lookups reads vars(x)[...]
    by it; None for any other value."""
    if isinstance(value, ast.Attribute):
        return value.value
    if isinstance(value, ast.Call):
        return value.func
    holder = value.value if isinstance(value, ast.Subscript) else None
    if isinstance(holder, ast.Call) and len(holder.args) == 1 and not isinstance(holder.args[0], ast.Starred):
        return holder.func
    return None


def _chained(link: ast.expr | None) -> ast.expr | None:
    """`link` when it continues a chain _ReferenceWalk reads, an attribute, a call, or a subscript; None for anything
    else, such as a name, whose values are bindings the walk reads one at a time."""
    return link if isinstance(link, ast.Attribute | ast.Call | ast.Subscript) else None


def _dict_additions(name: ast.Name, resolver: CallableResolver) -> tuple[dict[str, list[ast.expr]], bool]:
    """The keys a scope adds to the dict a name holds, by a constant subscript store, an `update` of keywords or of a
    literal dict, or a `setdefault` of a constant key, with each value; and whether any other change, such as an
    `update` of another mapping or `|=`, leaves it unread. In the scope that binds the name, a change counts only where
    it may reach the read, by the rule bound_values keeps: a later binding in the same statement list replaces it."""
    scope = resolver.scopes.get(id(name))
    owner = scope.owner(name.id) if scope is not None else None
    bindings = [value for value in owner.bindings[name.id] if isinstance(value, ast.expr)] if owner is not None else []
    shape = _shape(resolver)
    added: dict[str, list[ast.expr]] = {}
    unread = False

    def same(node: ast.expr, change: ast.AST) -> bool:
        if not isinstance(node, ast.Name) or node.id != name.id:
            return False
        found = resolver.scopes.get(id(node))
        if found is None or found.owner(node.id) is not owner:
            return False
        return owner is not scope or _reaches(change, bindings, name, shape)

    for node in ast.walk(resolver.tree):
        if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store) and same(node.value, node):
            key = node.slice
            parent = _shape(resolver).parents.get(id(node))
            value = parent.value if isinstance(parent, ast.Assign) else None
            if isinstance(key, ast.Constant) and isinstance(key.value, str) and value is not None:
                added.setdefault(key.value, []).append(value)
            else:
                unread = True
        elif isinstance(node, ast.AugAssign) and same(node.target, node):
            unread = True
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and same(node.func.value, node):
            unread = _dict_method_additions(node, node.func.attr, added) or unread
    return added, unread


# The dict methods that read a dict and change nothing in it.
DICT_READERS = frozenset({"get", "keys", "values", "items", "copy"})


def _dict_method_additions(call: ast.Call, method: str, added: dict[str, list[ast.expr]]) -> bool:
    """Add to added the keys a method call on a dict gives it, a `setdefault` of a constant key or an `update` of
    keywords or of a literal dict, and answer whether the call changes the dict some other way, which leaves it
    unread."""
    if method == "setdefault" and call.args and isinstance(call.args[0], ast.Constant):
        if len(call.args) > 1:
            added.setdefault(str(call.args[0].value), []).append(call.args[1])
        return False
    if method != "update":
        return method not in DICT_READERS
    unread = False
    for keyword in call.keywords:
        if keyword.arg is None:
            unread = True
        else:
            added.setdefault(keyword.arg, []).append(keyword.value)
    for argument in call.args:
        literal = _literal_keywords(argument)
        if literal is None:
            unread = True
        else:
            for key, value in literal.items():
                added.setdefault(key, []).append(value)
    return unread


def _literal_keywords(node: ast.expr) -> dict[str, ast.expr] | None:
    """The keys and values of a literal dict whose keys are all constant strings, or None."""
    if not isinstance(node, ast.Dict):
        return None
    keys = [key.value for key in node.keys if isinstance(key, ast.Constant) and isinstance(key.value, str)]
    if len(keys) != len(node.keys):
        return None
    return dict(zip(keys, node.values, strict=True))


def _spread_keywords(
    keywords: list[ast.keyword],
    resolver: CallableResolver,
    found: dict[str, list[ast.expr]],
    unread: list[ast.expr],
    seen: set[int] | None = None,
) -> None:
    """Add each keyword a call gives to found, a `**` of a literal dict or a dict() call of keywords spread, with what
    the scope adds to a name bound to one, and keep any other `**` in unread.

    Each dict() call a `**` may stand for is spread once for the keywords asked about, in `seen`: one that leads back to
    itself, as `options = dict(**options, check=True)` in a loop, adds no keyword its first read has not, since the
    keywords are their union."""
    seen = set() if seen is None else seen
    for keyword in keywords:
        if keyword.arg is not None:
            found.setdefault(keyword.arg, []).append(keyword.value)
            continue
        for value in bound_values(keyword.value, resolver):
            literal = _literal_keywords(value)
            if literal is not None:
                for key, item in literal.items():
                    found.setdefault(key, []).append(item)
            elif (
                isinstance(value, ast.Call)
                and not value.args
                and any(reference.name == "dict" for reference in resolved_references(value.func, resolver))
            ):
                if id(value) not in seen:
                    seen.add(id(value))
                    _spread_keywords(value.keywords, resolver, found, unread, seen)
            else:
                unread.append(keyword.value)
        if isinstance(keyword.value, ast.Name):
            added, changed = _dict_additions(keyword.value, resolver)
            for key, items in added.items():
                found.setdefault(key, []).extend(items)
            if changed and not any(item is keyword.value for item in unread):
                unread.append(keyword.value)


def resolved_calls(call: ast.Call, resolver: CallableResolver) -> list[ResolvedCall]:
    """Each way a call may run: see ResolvedCall. Every policy that reads which function a call runs, and with what
    keywords, through a name, a getattr of a constant name, a functools.partial, or a `**` literal, reads it here, and
    a refusal policy refuses the call when any of these is risky."""
    keywords: dict[str, list[ast.expr]] = {}
    unread: list[ast.expr] = []
    _spread_keywords(call.keywords, resolver, keywords, unread)
    return _calls_of(call.func, list(call.args), keywords, unread, resolver, set())


def _calls_of(
    function: ast.expr,
    args: list[ast.expr],
    keywords: dict[str, list[ast.expr]],
    unread: list[ast.expr],
    resolver: CallableResolver,
    seen: set[int],
) -> list[ResolvedCall]:
    found: list[ResolvedCall] = []
    for value in bound_values(function, resolver):
        if (
            isinstance(value, ast.Call)
            and id(value) not in seen
            and value.args
            and any(reference.name in PARTIAL_CALLS for reference in resolved_references(value.func, resolver))
        ):
            ahead: dict[str, list[ast.expr]] = {}
            more = list(unread)
            _spread_keywords(value.keywords, resolver, ahead, more)
            merged = {key: [*ahead.get(key, []), *keywords.get(key, [])] for key in {*ahead, *keywords}}
            found += _calls_of(value.args[0], [*value.args[1:], *args], merged, more, resolver, seen | {id(value)})
            continue
        for reference in resolved_references(value, resolver):
            found.append(ResolvedCall(reference.name, reference.attribute, reference.receiver, args, keywords, unread))
    return found


def class_of(scope: str, classes: set[str]) -> str:
    """The innermost class a scope's qualified name lies in, or "" outside every class."""
    parts = scope.split(".")
    for end in range(len(parts), 0, -1):
        if (candidate := ".".join(parts[:end])) in classes:
            return candidate
    return ""


def place_key(node: ast.expr, scope: str, classes: set[str]) -> str:
    """The key a place an assignment binds, or an expression reads, is held by: `self.x` or `cls.x` in a method, and a
    name a class body binds, by the class and the attribute, as `Store.x`, which `Store.x` itself reads too; any other
    attribute or subscript by its text, and a name by itself."""
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        if node.value.id in ("self", "cls") and (owner := class_of(scope, classes)):
            return f"{owner}.{node.attr}"
        if node.value.id in classes:
            return f"{node.value.id}.{node.attr}"
    if isinstance(node, ast.Name) and scope in classes:
        return f"{scope}.{node.id}"
    return ast.unparse(node)


def fence_holders(lines: list[str]) -> list[Fence | None]:
    """For each line, the fence holding it as its opener, body, or closer, or None outside every fence.

    Every Markdown policy here reads fences through ejryan89-skill-core's find_fences, the reader the deployer renders
    with.
    """
    holders: list[Fence | None] = [None] * len(lines)
    for fence in find_fences(lines):
        for index in fence.lines():
            holders[index] = fence
    return holders


def fence_body_line(holder: Fence | None, index: int) -> bool:
    """Whether the line at index is inside the fence that holds it, rather than its opener or closer."""
    return holder is not None and index not in (holder.opener, holder.closer)


# The marks that, ending a line, continue a shell command on the next: Bash's backslash and PowerShell's backtick.
BASH_CONTINUATION = "\\"
POWERSHELL_CONTINUATION = "`"
SHELL_CONTINUATIONS = BASH_CONTINUATION + POWERSHELL_CONTINUATION


def continued_lines(text: str, marks: str = SHELL_CONTINUATIONS) -> list[tuple[int, str]]:
    """Each line of a script as its shell reads a command, by the number of its first line: a line that one of `marks`
    ends joins the next, the mark read as a space. A mark doubled, as `\\\\` writes a backslash, ends no command, so a
    line ends a continuation only when an odd run of its mark ends it. Given Bash's mark alone, the script is Bash's,
    which ends a line at LF alone and reads a CR as part of it, so a backslash before a CRLF continues nothing;
    otherwise its lines end where PowerShell and YAML end one, at CR, LF, or CRLF."""
    joined: list[tuple[int, str]] = []
    start, held = 0, ""
    physicals = text.split("\n") if marks == BASH_CONTINUATION else LINE_BREAK.split(text)
    if physicals[-1] == "":
        physicals.pop()
    for number, physical in enumerate(physicals, start=1):
        if not held:
            start = number
        line = held + physical
        mark = line[-1:]
        if mark and mark in marks and (len(line) - len(line.rstrip(mark))) % 2:
            held = line[:-1] + " "
            continue
        joined.append((start, line))
        held = ""
    if held:
        joined.append((start, held))
    return joined


def repository_files(root: Path) -> list[Path]:
    """The regular files among `repository_paths`, a link followed to one included: tracked files plus untracked ones
    Git does not ignore, which is what a commit could include, but the untracked AppleDouble sidecars macOS writes
    beside each file on a FAT, exFAT, or SMB volume. A tracked file is always listed, a sidecar committed by mistake
    included, so every policy still reads what the commit holds.

    Raises ReleaseNotesError naming the command when git cannot run or cannot list them.
    """
    return [path for path in repository_paths(root) if file_presence.is_present(path, other_is_absent=True)]


def code_files(root: Path, files: Iterable[Path] | None, suffixes: Collection[str]) -> list[Path]:
    """The files with one of the suffixes, among the repository's files or the files given, that hold the repository's
    own code: every one outside the suites, the root conftest.py, and tests/fixtures/, in order of their path from the
    root."""
    listed = repository_files(root) if files is None else files
    return [
        path
        for path in sorted(listed, key=lambda each: each.relative_to(root).as_posix())
        if path.suffix in suffixes
        and not is_test_script(path)
        and not within(path, root / "tests" / "fixtures")
        and path != root / "conftest.py"
    ]


def deployer_files(root: Path) -> list[Path]:
    """The deployer's code, deploy.py and every module of the deployer package, in order of their path from the root."""
    files = [root / "deploy.py", *file_presence.matching(root / "deployer", "**/*.py")]
    present = [path for path in files if file_presence.is_present(path, other_is_absent=True)]
    return sorted(present, key=lambda path: path.relative_to(root).as_posix())


def repository_paths(root: Path) -> list[Path]:
    """Every path Git lists, tracked or untracked and not ignored, whatever is there: a file, a symbolic link, one to
    nothing or to a folder included, a submodule's folder, or nothing at all, as for a tracked file missing from the
    working tree; but the untracked AppleDouble sidecars macOS writes beside each file on a FAT, exFAT, or SMB volume,
    and the `.DS_Store` Finder writes into each folder it opens, which no ignore rule names, as `_untracked_sidecars`
    finds them. In Git's order.

    Raises ReleaseNotesError naming the command when git cannot run or cannot list them.
    """
    listed = git_output(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
    names = [name for name in listed.split("\0") if name]
    sidecars = _untracked_sidecars(root, names)
    return [root / name for name in names if name not in sidecars]


def untracked_paths(root: Path) -> list[str]:
    """Each untracked file Git does not ignore, as `ls-files --others` names it, but the untracked AppleDouble sidecars
    macOS writes beside each file on a FAT, exFAT, or SMB volume, and the `.DS_Store` Finder writes into each folder it
    opens, as ejryan89-skill-core's `file_presence.untracked_sidecars` finds them: validation's one reading of a
    checkout's untracked files. In Git's order.

    Raises ReleaseNotesError naming the command when git cannot run or cannot list them.
    """
    names = [name for name in git_output(root, "ls-files", "-z", "--others", "--exclude-standard").split("\0") if name]
    sidecars = file_presence.untracked_sidecars(root, names)
    return [name for name in names if name not in sidecars]


def _untracked_sidecars(root: Path, names: list[str]) -> frozenset[str]:
    """The names among `names`, each a path git lists, that are untracked and that ejryan89-skill-core's
    `file_presence.untracked_sidecars` takes for the system's files. Git is asked for the untracked names only when a
    name is one `file_presence.may_be_system_file` takes, so a checkout holding none runs no second listing."""
    candidates = [name for name in names if file_presence.may_be_system_file(name)]
    if not candidates:
        return frozenset()
    untracked = frozenset(git_output(root, "ls-files", "--others", "--exclude-standard", "-z").split("\0"))
    return file_presence.untracked_sidecars(root, [name for name in candidates if name in untracked])


# ejryan89-skill-core's lookup of a sibling skill's scripts directory, which a script puts on sys.path after the line
# that puts ejryan89-skill-core there.
SIBLING_LOOKUP = "sibling_scripts"


@dataclass(frozen=True)
class ScriptsEntry:
    """A skill's scripts directory a module reaches: by name, or None when a lookup's argument is not one literal."""

    line: int
    name: str | None
    # Whether the module names the directory by a hand-written path rather than through SIBLING_LOOKUP.
    hand_written: bool


# The calls that build a path from parts, by their last name: os.path's join and pathlib's constructors, and a path's
# joinpath, whose receiver is the first part; and the conversions whose one argument is the path they stand for.
PATH_JOINS = frozenset({"join", "Path", "PurePath", "PurePosixPath", "PureWindowsPath"})
PATH_CONVERSIONS = frozenset({"str", "fspath", "Path", "PurePath", "PurePosixPath", "PureWindowsPath"})


# The components each name a module assigns once gives, read once a question.
PartsWalk = MemoizedWalk[str, tuple[str | None, ...]]


def path_parts(
    node: ast.AST | None, names: Mapping[str, list[ast.expr]] | None = None, walk: PartsWalk | None = None
) -> list[str | None]:
    """The components a path expression is built from, in order, each literal one by its text and anything else as
    None: a `/` chain, a join of parts, a conversion of one, or a string, split at each separator, so "x/scripts" is
    two components. Given the values a module assigns each name, a name assigned once is followed to its value, once
    for the question through the walk the first call starts, and one whose value leads back to it is None."""
    if walk is None:
        walk = MemoizedWalk(
            lambda name, walk: tuple(path_parts(names[name][0] if names else None, names, walk)), (None,)
        )
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        return path_parts(node.left, names, walk) + path_parts(node.right, names, walk)
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [part for part in re.split(r"[/\\]", node.value) if part] or [None]
    if isinstance(node, ast.Name) and names is not None and len(names.get(node.id, [])) == 1:
        return list(walk(node.id))
    if isinstance(node, ast.Call) and not node.keywords:
        function = ast.unparse(node.func).rsplit(".", 1)[-1]
        arguments = [part for argument in node.args for part in path_parts(argument, names, walk)]
        if function == "joinpath" and isinstance(node.func, ast.Attribute):
            return path_parts(node.func.value, names, walk) + arguments
        if (function in PATH_JOINS and len(node.args) > 1) or (function in PATH_CONVERSIONS and len(node.args) == 1):
            return arguments
    return [None]


def _hand_written_skill(node: ast.AST) -> str | None:
    """The skill whose scripts directory a path expression names by its last two components, "<skill>/scripts"."""
    parts = path_parts(node)
    if len(parts) > 1 and parts[-1] == "scripts" and parts[-2] not in {None, ".", ".."}:
        return parts[-2]
    return None


def _path_values(tree: ast.AST, aliases: dict[str, str]) -> list[tuple[int, ast.expr]]:
    """Each value a statement in the tree puts on sys.path, with the statement's line: what an insert, append, or
    extend call passes, what a slice assignment assigns, and what an augmented assignment adds."""
    values: list[tuple[int, ast.expr]] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"insert", "append", "extend"}
            and qualified_name(node.func.value, aliases) == "sys.path"
        ):
            values += [(node.lineno, argument) for argument in [*node.args, *(item.value for item in node.keywords)]]
        elif isinstance(node, (ast.Assign, ast.AugAssign)) and any(
            qualified_name(target.value if isinstance(target, ast.Subscript) else target, aliases) == "sys.path"
            for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
        ):
            values.append((node.lineno, node.value))
    return values


def name_values(tree: ast.AST) -> dict[str, list[ast.expr]]:
    """Every value the tree assigns each name, in any scope, so a path held in a name first is followed to it."""
    found: dict[str, list[ast.expr]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    found.setdefault(target.id, []).append(node.value)
        elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and isinstance(node.target, ast.Name) and node.value:
            found.setdefault(node.target.id, []).append(node.value)
    return found


def scripts_entries(tree: ast.AST) -> list[ScriptsEntry]:
    """Each skill scripts directory a statement of the tree puts on sys.path, by an insert, append, or extend call, a
    slice assignment, or an augmented assignment: through a `sibling_scripts("<skill>")` call, or by a hand-written
    path whose last two components are "<skill>" and "scripts", built with `/`, a join, or one string. A value held in
    a name is followed to every value the module assigns it."""
    names = name_values(tree)
    entries: set[ScriptsEntry] = set()
    for line, value in _path_values(tree, import_aliases(tree)):
        pending, seen = [value], set()
        while pending:
            expression = pending.pop()
            for part in ast.walk(expression):
                if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Load) and part.id not in seen:
                    seen.add(part.id)
                    pending += names.get(part.id, [])
                elif isinstance(part, ast.Call) and ast.unparse(part.func).split(".")[-1] == SIBLING_LOOKUP:
                    argument = part.args[0] if len(part.args) == 1 and not part.keywords else None
                    name = argument.value if isinstance(argument, ast.Constant) else None
                    entries.add(ScriptsEntry(line, name if isinstance(name, str) else None, False))
                elif skill := _hand_written_skill(part):
                    entries.add(ScriptsEntry(line, skill, True))
    return sorted(entries, key=lambda entry: (entry.line, entry.name or "", entry.hand_written))


def scripts_put_on_path(tree: ast.AST) -> list[str]:
    """The skill names whose scripts directory the tree reaches, as `scripts_entries` reads them."""
    return [entry.name for entry in scripts_entries(tree) if entry.name is not None]


def is_executable_script(path: Path) -> bool:
    return path.suffix.casefold() in EXECUTABLE_SCRIPT_EXTENSIONS


def is_shell_script(path: Path) -> bool:
    return path.suffix.casefold() in {".sh", ".bash"}


def listed_names(metadata: Path, document: Mapping[str, object], key: str, problems: list[str] | None) -> list[str]:
    """The names a deploy-meta file's key lists, read by skill_menu's declared_names: none for an absent or null key,
    as the deployer's loader reads it. A key holding another kind reads as none too, and is reported into problems by
    the file's name, so one malformed file never ends a policy; a reader with no problems to report into leaves it to
    the policy that reads the key for its own check: deploy_variable_problems for required_vars,
    script_dependency_problems for skill_deps, and skill_command_problems for tools and optional_tools."""
    try:
        return declared_names(document, key, f"deploy-meta/{metadata.name}")
    except MenuError as exc:
        if problems is not None:
            problems.append(f"{exc}, which the deployer refuses")
        return []


def skill_dependency_closure(root: Path, skill: str) -> list[str]:
    """The skills a skill's skill_deps reach, directly or through each other, as ejryan89-skill-core's skill_menu
    expands them for the deployer's selection; none for a skill with no metadata.

    The menu is read from deploy-meta alone, since a policy's fixture tree may hold no source.json, and a dependency
    with no metadata of its own is reached and depends on nothing; the metadata policies report both."""
    menu = SourceMenu("")
    for metadata in file_presence.matching(root / "deploy-meta", "*.json"):
        document = json_reader.loads(metadata.read_text(encoding="utf-8"))
        declared = listed_names(metadata, document, "skill_deps", None)
        menu.skills[metadata.stem] = MenuEntry(skill_deps=tuple(declared))
    for entry in list(menu.skills.values()):
        menu.skills.update({name: MenuEntry() for name in entry.skill_deps if name not in menu.skills})
    return [name for name in expand(menu, [], [skill]) if name != skill] if skill in menu.skills else []


def is_test_script(path: PurePath) -> bool:
    """Whether a file is a regression suite, by ejryan89-skill-core's rule for one, which the review conditions also
    read."""
    return is_suite_name(path.name)


def under(name: str, roots: Iterable[str]) -> bool:
    """Whether the repository path is one of roots, each a folder or a file, or lies inside one."""
    return any(posix_within(name, top) for top in roots)


def scope_problems(policy: str, modules: Iterable[str], roots: Sequence[str], omitted: Mapping[str, str]) -> list[str]:
    """Each module, by repository path, that a policy whose rule speaks of the repository's Python does not read: one
    neither under its roots nor under a part it leaves out with a stated reason. A part left out with no reason, or
    that no unread module lies under, is reported too, so an omission cannot outlive what it excused."""
    names = sorted(modules)
    unread = [name for name in names if not under(name, roots)]
    problems = [
        f"{policy} does not read {name}; add its root to the policy's scope, or state why it is left out"
        for name in unread
        if not under(name, omitted)
    ]
    problems += [
        f"{policy} leaves out {part} without a reason"
        if not reason.strip()
        else f"{policy} leaves out {part}, which holds no module the policy does not already read"
        for part, reason in sorted(omitted.items())
        if not reason.strip() or not any(under(name, [part]) for name in unread)
    ]
    return problems


def path_order(path: PurePath) -> tuple[str, ...]:
    """A path's place in a listing that is the same on every platform: its parts compared without regard to case, as
    Windows compares paths, so a policy reports in one order wherever it runs."""
    return tuple(part.casefold() for part in path.parts)


def relative(path: Path) -> str:
    return path.relative_to(REPOSITORY_ROOT).as_posix()


def is_skill_file(relative_path: PurePath) -> bool:
    """Whether a path relative to the repository is a shipped skill's SKILL.md, found as deployer/source.py finds it:
    skills/<name>/SKILL.md."""
    parts = relative_path.parts
    return len(parts) == 3 and parts[0] == "skills" and parts[-1] == "SKILL.md"


def skill_directories(root: Path = REPOSITORY_ROOT) -> list[Path]:
    """Each shipped skill's directory: skills/<name>, holding SKILL.md.
    skill_tree_problems reports any other directory under skills/."""
    return type_check_roots.skill_directories(root)


def skills_by_name(root: Path = REPOSITORY_ROOT) -> dict[str, Path]:
    """Each shipped skill's directory by its name: the one lookup every policy that starts from a skill's name, in
    deploy-meta or skill_deps, uses to find its files."""
    return {path.name: path for path in skill_directories(root)}


def repository_skill_directories(root: Path = REPOSITORY_ROOT) -> list[Path]:
    """Each repository skill's directory under .claude/skills, which validation holds as it holds a shipped skill."""
    return type_check_roots.repository_skill_directories(root)


def all_skill_directories(root: Path = REPOSITORY_ROOT) -> list[Path]:
    """Every shipped and repository skill's directory: validation finds, lays out, lints, and types their scripts/."""
    return type_check_roots.all_skill_directories(root)


def skill_script_directories(root: Path = REPOSITORY_ROOT) -> list[Path]:
    """The scripts/ directory of every shipped and repository skill that has one."""
    return type_check_roots.skill_script_directories(root)


def write_fixture_tree(root: Path, files: Mapping[str, str], newline: str | None = None) -> None:
    """Write each relative path's literal text under root, creating its folders. Each "\\n" is written as the
    platform ends a line unless `newline` names the end, as "\\n" keeps a fixture LF-ended, as a checkout holds every
    file .gitattributes ends at LF, for a reader of its bytes."""
    for relative_path, text in files.items():
        (root / relative_path).parent.mkdir(parents=True, exist_ok=True)
        (root / relative_path).write_text(text, encoding="utf-8", newline=newline)


def module_allowance(tree: ast.Module, name: str) -> dict[str, str] | None:
    """A module's allowance, such as PLATFORM_ALLOWED, or None when it does not map each token to its reason.

    Every policy that lets a module sanction an exception beside the code it excuses reads the allowance here, so
    they agree on its shape: a module-level literal dictionary of non-empty reasons, assigned with or without an
    annotation, empty when the module has none.
    """
    for node in tree.body:
        if not isinstance(node, (ast.Assign, ast.AnnAssign)) or node.value is None:
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if any(isinstance(target, ast.Name) and target.id == name for target in targets):
            try:
                allowance = python_reader.literal(node.value)
            except python_reader.CONTENT_ERRORS:
                return None
            valid = isinstance(allowance, dict) and all(
                isinstance(token, str) and isinstance(reason, str) and reason.strip()
                for token, reason in allowance.items()
            )
            return allowance if valid else None
    return {}


def docstring_ids(tree: ast.Module) -> set[int]:
    """The id of each docstring's node: the module's, and each class's and function's."""
    return {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and node.body
        and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant)
        and isinstance(node.body[0].value.value, str)
    }


@dataclass(frozen=True)
class PullRequest:
    """The pull request a run judges: the files tests/run_validation.py was given with --pr-body and --pr-title, each
    None when it was not, as in a local run."""

    body: Path | None = None
    title: Path | None = None

    def body_text(self) -> str | None:
        return None if self.body is None else read_typed(self.body)

    def title_text(self) -> str | None:
        return None if self.title is None else read_typed(self.title)


class PullRequestChecks(unittest.TestCase):
    """Policy checks that judge the pull request. The runner constructs each with the one it was given; one constructed
    with none judges no body and no title, as a local run without --pr-body and --pr-title does."""

    def __init__(self, methodName: str = "runTest", pull_request: PullRequest | None = None) -> None:
        super().__init__(methodName)
        self.pull_request = PullRequest() if pull_request is None else pull_request
