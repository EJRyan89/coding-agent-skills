"""Fixture tests for the helpers in tests/validation/validation_support.py that several policies share: the import
reader, the call-argument and scope readers, the main-guard test, the Markdown section and fence readers, the allowance
reader, the docstring finder, and the repository's file list.
"""

from __future__ import annotations

import ast
import codecs
import errno
import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import duplication
import nesting_depth
import python_checks
import python_reader
import skill_scripts
import validation_support
from validation_support import (
    BASH_CONTINUATION,
    COMPUTED_NAME,
    MODULE_SCOPE,
    POWERSHELL_CONTINUATION,
    CallableResolver,
    ModuleImport,
    ScriptsEntry,
    UnreadablePython,
    attribute_lookups,
    bound_values,
    call_argument,
    call_arguments,
    code_files,
    constant_attribute,
    continued_lines,
    deployer_files,
    docstring_ids,
    fence_body_line,
    fence_holders,
    import_aliases,
    is_main_guard,
    listed,
    literal_lookups,
    markdown_section,
    module_allowance,
    module_imports,
    module_lookup,
    parse_python,
    place_key,
    python_trees,
    qualified_name,
    relative_import_aliases,
    repository_files,
    repository_paths,
    resolved_calls,
    resolved_references,
    scoped_nodes,
    scripts_entries,
    skill_dependency_closure,
    statement_scope,
    untracked_paths,
    write_fixture_tree,
)

from tools.release_notes import ReleaseNotesError

# The AppleDouble header macOS opens each `._<name>` sidecar with on a FAT, exFAT, or SMB volume, written out
# independently of apple_double.HEADER, and a sidecar's first bytes, planted so a test holds on every platform.
APPLE_DOUBLE_HEADER = b"\x00\x05\x16\x07\x00\x02\x00\x00"
SIDECAR_BYTES = APPLE_DOUBLE_HEADER + b"Mac OS X        \x00\x02"

SOURCE = (
    "import os.path\n"
    "import subprocess as sp, json\n"
    "from github_client import GitHubClient as Client, GitHubError\n"
    "from . import sibling\n"
    'TEXT = "import hidden"\n'
    "def load():\n"
    "    import bounded_process\n"
)


def last_expression(tree: ast.Module) -> ast.expr:
    """The expression a fixture module's last statement is."""
    statement = tree.body[-1]
    if not isinstance(statement, ast.Expr):
        raise AssertionError(f"the fixture ends with {ast.unparse(statement)}, not an expression")
    return statement.value


class ImportReaderFixtures(unittest.TestCase):
    def test_module_imports_reads_every_absolute_import_and_no_text(self) -> None:
        self.assertEqual(
            [
                ModuleImport(1, "os.path", (("os", "os"),)),
                ModuleImport(2, "subprocess", (("sp", "subprocess"),)),
                ModuleImport(2, "json", (("json", "json"),)),
                ModuleImport(
                    3,
                    "github_client",
                    (("Client", "github_client.GitHubClient"), ("GitHubError", "github_client.GitHubError")),
                ),
                ModuleImport(7, "bounded_process", (("bounded_process", "bounded_process"),)),
            ],
            module_imports(ast.parse(SOURCE)),
        )

    def test_names_resolve_through_the_imports_that_bind_them(self) -> None:
        tree = ast.parse(SOURCE)
        aliases = import_aliases(tree)
        self.assertEqual("os", aliases["os"])
        calls = {"sp.run": "subprocess.run", "Client": "github_client.GitHubClient", "os.path.join": "os.path.join"}
        for written, resolved in calls.items():
            self.assertEqual(resolved, qualified_name(ast.parse(written, mode="eval").body, aliases))
        # A name no import binds stands for itself, and an expression that is no dotted name stands for nothing.
        self.assertEqual("run", qualified_name(ast.parse("run", mode="eval").body, aliases))
        self.assertEqual("", qualified_name(ast.parse("make().run", mode="eval").body, aliases))


class CallableResolverFixtures(unittest.TestCase):
    def test_assigned_aliases_follow_imports_builtins_and_other_aliases(self) -> None:
        tree = ast.parse(
            "import shutil as sh\nfrom io import open as read\n"
            "writer = open\ncopy = sh.copyfile\nalias: object = copy\n"
            'writer("x", "w")\nalias("x", "y")\nread("x", "r")\n'
        )
        resolver = CallableResolver(tree)
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
        self.assertEqual(["open", "shutil.copyfile", "io.open"], [resolver.name(call.func) for call in calls])
        self.assertEqual([], resolver.problems("fixture.py"))

    def test_function_bindings_and_imports_do_not_leak_into_other_scopes(self) -> None:
        tree = ast.parse(
            "writer = open\n"
            "def one():\n"
            "    import io\n"
            "    writer = io.open\n"
            '    writer("x", "r")\n'
            "def two():\n"
            "    writer = io.open\n"
            '    writer("x", "w")\n'
            'writer("x", "w")\n'
        )
        resolver = CallableResolver(tree)
        self.assertEqual(
            ["fixture.py:8 cannot resolve callable alias writer; use a single binding to a known callable"],
            resolver.problems("fixture.py"),
        )
        names = {node.lineno: resolver.name(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)}
        self.assertEqual({5: "io.open", 8: "", 9: "open"}, names)

    def test_parameters_and_local_definitions_shadow_builtins_without_hiding_alias_rebindings(self) -> None:
        tree = ast.parse(
            "def one(open):\n"
            "    writer = open\n"
            '    writer("x", "w")\n'
            "def two():\n"
            "    def open():\n"
            "        pass\n"
            "    writer = open\n"
            "    writer()\n"
        )
        resolver = CallableResolver(tree)
        self.assertEqual([], resolver.problems("fixture.py"))
        self.assertEqual(
            ["<local>.open", "<local>.open"],
            [resolver.name(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)],
        )

    def test_a_function_alias_can_name_its_own_enclosing_definition(self) -> None:
        resolver = CallableResolver(ast.parse("def example():\n    alias = example\n    alias()\n"))
        call = next(node for node in ast.walk(resolver.tree) if isinstance(node, ast.Call))
        self.assertEqual("<local>.example", resolver.name(call.func))
        self.assertEqual([], resolver.problems("fixture.py"))

    def test_rebound_data_receivers_are_not_callable_aliases(self) -> None:
        resolver = CallableResolver(ast.parse('text = header\ntext = "value"\ntext.replace("a", "b")\n'))
        self.assertEqual([], resolver.problems("fixture.py"))

    def test_comprehensions_and_class_bodies_do_not_shadow_an_enclosing_alias(self) -> None:
        tree = ast.parse(
            "writer = open\n"
            "items = [writer() for writer in callbacks]\n"
            "class Example:\n"
            "    writer = unknown\n"
            "    def write(self):\n"
            '        writer("x", "w")\n'
            'writer("x", "w")\n'
        )
        resolver = CallableResolver(tree)
        names = {node.lineno: resolver.name(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)}
        self.assertEqual({2: "<local>.writer", 6: "open", 7: "open"}, names)
        self.assertEqual([], resolver.problems("fixture.py"))

    def test_a_default_argument_uses_the_enclosing_scope_not_its_parameter(self) -> None:
        tree = ast.parse('writer = open\ndef example(writer=writer("x", "w")):\n    writer()\n')
        resolver = CallableResolver(tree)
        names = {node.lineno: resolver.name(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)}
        self.assertEqual({2: "open", 3: "<local>.writer"}, names)
        self.assertEqual([], resolver.problems("fixture.py"))

    def test_an_annotation_without_a_value_does_not_rebind_an_alias(self) -> None:
        resolver = CallableResolver(ast.parse('writer = open\nwriter: object\nwriter("x", "w")\n'))
        call = next(node for node in ast.walk(resolver.tree) if isinstance(node, ast.Call))
        self.assertEqual("open", resolver.name(call.func))
        self.assertEqual([], resolver.problems("fixture.py"))

    def test_an_augmented_assignment_rebinds_a_name_unless_it_updates_in_place(self) -> None:
        source = "import os\nenv = os.environ\nenv |= {}\nenv\n"
        for in_place, expected in ((False, ""), (True, "os.environ")):
            with self.subTest(in_place_updates=in_place):
                tree = ast.parse(source)
                self.assertEqual(expected, CallableResolver(tree, in_place).name(last_expression(tree)))
        # A name bound twice stays unresolved however an augmented assignment is read.
        rebound = ast.parse("import os\nenv = os.environ\nenv = {}\nenv |= {}\nenv\n")
        self.assertEqual("", CallableResolver(rebound, in_place_updates=True).name(last_expression(rebound)))

    def test_a_type_parameter_shadows_an_import_in_its_body_annotations_and_value_but_not_its_decorator_or_default(
        self,
    ) -> None:
        tree = ast.parse(
            "import shutil\n"
            "@shutil.decorate\n"
            "def one[shutil](x: shutil.Path = shutil.default) -> shutil.Out:\n"
            "    shutil.rmtree(x)\n"
            "class Two[*shutil](shutil.Base):\n"
            "    def method(self):\n"
            "        shutil.rmtree(1)\n"
            "class Three:\n"
            "    def method[**shutil](self):\n"
            "        shutil.rmtree(1)\n"
            "type Four[shutil] = shutil.rmtree\n"
            "type shutil = int\n"
        )
        resolver = CallableResolver(tree)
        names = {
            (node.lineno, ast.unparse(node)): resolver.name(node)
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute)
        }
        self.assertEqual(
            {
                (2, "shutil.decorate"): "",
                (3, "shutil.default"): "",
                (3, "shutil.Path"): "<local>.shutil.Path",
                (3, "shutil.Out"): "<local>.shutil.Out",
                (4, "shutil.rmtree"): "<local>.shutil.rmtree",
                (5, "shutil.Base"): "<local>.shutil.Base",
                (7, "shutil.rmtree"): "<local>.shutil.rmtree",
                (10, "shutil.rmtree"): "<local>.shutil.rmtree",
                (11, "shutil.rmtree"): "<local>.shutil.rmtree",
            },
            names,
        )
        # A class around a generic definition lends its names to none of it, as it lends none to a method's body.
        tree = ast.parse(
            "import shutil\n"
            "class Outer:\n"
            "    shutil = 3\n"
            "    class Inner[T]:\n"
            "        def method(self):\n"
            "            shutil.rmtree(1)\n"
            "    def generic[T](self):\n"
            "        shutil.rmtree(2)\n"
        )
        resolver = CallableResolver(tree)
        calls = [resolver.name(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)]
        self.assertEqual(["shutil.rmtree", "shutil.rmtree"], calls)

    def test_dynamic_callable_construction_is_not_a_simple_assignment_alias(self) -> None:
        resolver = CallableResolver(ast.parse("callback = library().callback\ncallback()\n"))
        self.assertEqual([], resolver.problems("fixture.py"))


@pytest.mark.parametrize(
    "change",
    [
        pytest.param("writer = open", id="bound again"),
        pytest.param("writer = None", id="rebound to a value"),
        pytest.param("writer += other", id="augmented"),
        pytest.param("writer, other = callbacks", id="unpacked"),
        pytest.param("for writer in callbacks:\n    pass", id="a loop target"),
        pytest.param("with callback as writer:\n    pass", id="a with target"),
        pytest.param("try:\n    pass\nexcept Exception as writer:\n    pass", id="a caught exception"),
        pytest.param("(writer := other)", id="an assignment expression"),
        pytest.param("del writer", id="deleted"),
        pytest.param("def writer():\n    pass", id="a definition"),
        pytest.param("match value:\n    case writer:\n        pass", id="a case capture"),
    ],
)
def test_any_other_binding_invalidates_an_alias_and_its_dependents(change: str) -> None:
    source = f'writer = open\nalias = writer\n{change}\nalias("x", "w")\n'
    tree = ast.parse(source)
    resolver = CallableResolver(tree)
    assert [
        f"fixture.py:{len(source.splitlines())} cannot resolve callable alias alias; "
        "use a single binding to a known callable"
    ] == resolver.problems("fixture.py")


@pytest.mark.parametrize(
    "prefix",
    [
        pytest.param("writer = unknown\n", id="unknown"),
        pytest.param("writer = other\nother = writer\n", id="cyclic"),
        pytest.param("import builtins as module\nwriter = module.open\nmodule = None\n", id="rebound import"),
    ],
)
def test_unknown_cyclic_and_rebound_import_aliases_are_reported_at_the_call(prefix: str) -> None:
    source = prefix + 'writer("x", "w")\n'
    resolver = CallableResolver(ast.parse(source))
    assert [
        f"fixture.py:{len(source.splitlines())} cannot resolve callable alias writer; "
        "use a single binding to a known callable"
    ] == resolver.problems("fixture.py")


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("writer = open\ndef change():\n    global writer\n    writer = None\nwriter()\n", id="global"),
        pytest.param(
            "def outer():\n    writer = open\n    def change():\n        nonlocal writer\n"
            "        writer = None\n    writer()\n",
            id="nonlocal",
        ),
        pytest.param(
            "writer = open\ndef outer():\n    def change():\n        nonlocal writer\n"
            "        writer = None\n    writer = open\n    writer()\n",
            id="nonlocal in a nested function",
        ),
        pytest.param(
            "writer = open\nitems = [(writer := other) for other in callbacks]\nwriter()\n",
            id="an assignment expression in a comprehension",
        ),
    ],
)
def test_global_and_nonlocal_rebindings_invalidate_the_original_alias(source: str) -> None:
    resolver = CallableResolver(ast.parse(source))
    assert [
        f"fixture.py:{len(source.splitlines())} cannot resolve callable alias writer; "
        "use a single binding to a known callable"
    ] == resolver.problems("fixture.py")


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param("import importlib\nimportlib.import_module('a.b')", "a.b", id="import_module"),
        pytest.param("from importlib import import_module as load\nload(name='a.b')", "a.b", id="renamed by keyword"),
        pytest.param("__import__('a.b')", "a", id="__import__"),
        pytest.param("__import__('a.b', fromlist=['c'])", "a.b", id="__import__ with a fromlist"),
        pytest.param("import sys\nsys.modules['a.b']", "a.b", id="sys.modules"),
        pytest.param("import importlib\nmodule = importlib.import_module('a')\nmodule", "a", id="bound"),
        pytest.param("import importlib\nimportlib.import_module(name)", COMPUTED_NAME, id="import_module computed"),
        pytest.param("import sys\nsys.modules[name]", COMPUTED_NAME, id="sys.modules computed"),
        pytest.param(
            "import importlib\nmodule = importlib.import_module('a')\nmodule = None\nmodule", "", id="rebound"
        ),
        pytest.param("modules = {}\nmodules['a']", "", id="another dictionary"),
        pytest.param("load('a')", "", id="an unknown call"),
    ],
)
def test_a_module_looked_up_by_its_name_is_read_through_the_imports(source: str, expected: str) -> None:
    tree = ast.parse(source)
    assert expected == module_lookup(last_expression(tree), CallableResolver(tree))


# What a lookup by a constant name stands for, as (name, attribute) for each reference: the attribute on each owner
# its receiver may name, every binding of the looked-up name kept, and the attribute with no name where the receiver
# names nothing.
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(
            'if flag:\n    owner = os\nelse:\n    owner = sys\nvars(owner)["path"]',
            [("os.path", "path"), ("sys.path", "path")],
            id="a receiver with several owners",
        ),
        pytest.param(
            'if flag:\n    found = getattr(os, "sep")\nelse:\n    found = vars(sys)["path"]\nfound',
            [("os.sep", "sep"), ("sys.path", "path")],
            id="a name bound to several lookups",
        ),
        pytest.param('getattr(make(), "path")', [("", "path")], id="a receiver that names nothing"),
        pytest.param("vars(os)['a']", [("os.a", "a")], id="a vars lookup"),
        pytest.param("vars(*args)['a']", [("", "")], id="a vars lookup of a starred object reads nothing"),
        pytest.param(
            "vars(vars(vars(os)['a'])['b'])['c']", [("os.a.b.c", "c")], id="vars lookups nested in each other"
        ),
        pytest.param("vars(os.path.sep)['a']", [("os.path.sep.a", "a")], id="a vars lookup of an attribute chain"),
        pytest.param(
            "getattr(getattr(os.path, 'a'), 'b')", [("os.path.a.b", "b")], id="getattr lookups of an attribute chain"
        ),
    ],
)
def test_a_lookup_by_a_constant_name_reads_as_the_attribute_on_each_owner(
    source: str, expected: list[tuple[str, str]]
) -> None:
    tree = ast.parse("import os\nimport sys\n" + source)
    references = resolved_references(last_expression(tree), CallableResolver(tree))
    assert expected == [(reference.name, reference.attribute) for reference in references]


# Each form of the catalogue of lookups by name, as (receiver, name, alone, literal attribute) for each lookup it reads,
# and whether the lookup calls what it reads, which only a methodcaller's application does.
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param('getattr(os, "path")', [("os", "'path'", True, "path")], id="getattr"),
        pytest.param('builtins.getattr(os, "path")', [("os", "'path'", True, "path")], id="builtins.getattr"),
        pytest.param('inspect.getattr_static(os, "path")', [("os", "'path'", True, "path")], id="getattr_static"),
        pytest.param('inspect.getattr_static(os, attr="path")', [("os", "'path'", True, "path")], id="attr keyword"),
        pytest.param('object.__getattribute__(os, "path")', [("os", "'path'", True, "path")], id="object's lookup"),
        pytest.param('os.__getattribute__("path")', [("os", "'path'", True, "path")], id="a bound lookup"),
        pytest.param('operator.attrgetter("path")(os)', [("os", "'path'", True, "path")], id="attrgetter"),
        # A methodcaller's value is the method's answer, and its arguments after the first are the method's.
        pytest.param('operator.methodcaller("exists")(p)', [("p", "'exists'", False, "exists")], id="methodcaller"),
        pytest.param(
            'operator.methodcaller("replace", "a", "b")(p)',
            [("p", "'replace'", False, "replace")],
            id="methodcaller given the method's arguments",
        ),
        pytest.param("operator.methodcaller(*names)(p)", [("p", "*names", False, None)], id="a starred method"),
        pytest.param('operator.methodcaller("exists")(*paths)', [], id="a methodcaller of a starred object"),
        pytest.param("operator.methodcaller()(p)", [], id="a methodcaller of no method"),
        pytest.param('vars(os)["path"]', [("os", "'path'", True, "path")], id="vars"),
        pytest.param('os.__dict__["path"]', [("os", "'path'", True, "path")], id="__dict__"),
        pytest.param("getattr(os, name)", [("os", "name", True, None)], id="a computed name"),
        # An attrgetter given several names returns a tuple, and one given a starred name may too.
        pytest.param(
            'operator.attrgetter("sep", "path")(os)',
            [("os", "'sep'", False, "sep"), ("os", "'path'", False, "path")],
            id="attrgetter of several names",
        ),
        pytest.param("operator.attrgetter(*names)(os)", [("os", "*names", False, None)], id="a starred name"),
        # A dotted path follows more than one attribute, so it names no one attribute.
        pytest.param('operator.attrgetter("path.sep")(os)', [("os", "'path.sep'", True, None)], id="a dotted path"),
        # A starred or missing receiver, a missing name, and another call or subscript read nothing.
        pytest.param('getattr(*pair, "path")', [], id="a starred receiver"),
        pytest.param('operator.attrgetter("path")(*objects)', [], id="a starred object"),
        pytest.param("vars(*objects)['path']", [], id="vars of a starred object"),
        pytest.param("vars()['path']", [], id="vars of no object"),
        pytest.param("getattr(os)", [], id="no name"),
        pytest.param("os.__getattribute__()", [], id="a bound lookup of no name"),
        pytest.param('print(os, "path")', [], id="another call"),
        pytest.param('table["path"]', [], id="another subscript"),
    ],
)
def test_attribute_lookups_read_every_form_of_the_catalogue(
    source: str, expected: list[tuple[str, str, bool, str | None]]
) -> None:
    imports = "import builtins\nimport inspect\nimport operator\nimport os\n"
    tree = ast.parse(imports + source)
    resolver = CallableResolver(tree)
    lookups = attribute_lookups(last_expression(tree), lambda function: [resolver.name(function)])
    assert expected == [
        (ast.unparse(lookup.receiver), ast.unparse(lookup.name), lookup.alone, constant_attribute(lookup))
        for lookup in lookups
    ]
    assert [lookup.called for lookup in lookups] == [source.startswith("operator.methodcaller")] * len(lookups)


# What literal_lookups reads, as (receiver, literal, alone) for each lookup, with and without a hasattr test.
@pytest.mark.parametrize(
    ("source", "tests", "expected"),
    [
        pytest.param('vars(os)["path"]', False, [("os", "path", True)], id="a form of the catalogue"),
        pytest.param('operator.attrgetter("path.sep")(os)', False, [("os", "path.sep", True)], id="a dotted path"),
        pytest.param(
            'operator.attrgetter("sep", name)(os)', False, [("os", "sep", False)], id="a computed name left out"
        ),
        pytest.param("getattr(os, name)", False, [], id="a computed name"),
        pytest.param('hasattr(os, "path")', False, [], id="a hasattr not asked for"),
        pytest.param('hasattr(os, "path")', True, [("os", "path", False)], id="a hasattr"),
        pytest.param('builtins.hasattr(os, name="path")', True, [("os", "path", False)], id="builtins.hasattr"),
        pytest.param("hasattr(os, name)", True, [], id="a hasattr of a computed name"),
        pytest.param('hasattr(*pair, "path")', True, [], id="a hasattr of a starred object"),
    ],
)
def test_literal_lookups_read_each_lookup_by_a_literal_name(
    source: str, tests: bool, expected: list[tuple[str, str, bool]]
) -> None:
    tree = ast.parse("import builtins\nimport operator\nimport os\n" + source)
    resolver = CallableResolver(tree)
    lookups = literal_lookups(last_expression(tree), lambda function: [resolver.name(function)], tests=tests)
    assert expected == [(ast.unparse(lookup.receiver), literal, lookup.alone) for lookup, literal in lookups]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param('(writer := open)\nwriter("x", "w")\n', id="an assignment expression"),
        pytest.param('if (writer := open):\n    writer("x", "w")\n', id="an assignment expression in a test"),
        pytest.param('writer, other = open, print\nwriter("x", "w")\n', id="a tuple"),
        pytest.param('[other, (writer, _)] = [print, (open, 0)]\nwriter("x", "w")\n', id="a nested list"),
        pytest.param('first, *rest, writer = print, 0, 1, open\nwriter("x", "w")\n', id="after a starred target"),
        pytest.param('for writer in (open,):\n    writer("x", "w")\n', id="a loop over one callable"),
        pytest.param('for name, writer in [("x", open)]:\n    writer(name, "w")\n', id="a loop unpacking"),
        pytest.param('items = [writer("x", "w") for writer in [open]]\n', id="a comprehension"),
        pytest.param('def example(writer=open):\n    writer("x", "w")\n', id="a default"),
        pytest.param('def example(*, writer=open):\n    writer("x", "w")\n', id="a keyword-only default"),
        pytest.param('example = lambda writer=open: writer("x", "w")\n', id="a lambda default"),
        pytest.param('match open:\n    case writer:\n        writer("x", "w")\n', id="a case capture"),
        pytest.param('match open:\n    case object() as writer:\n        writer("x", "w")\n', id="a case as pattern"),
    ],
)
def test_every_binding_to_a_name_or_attribute_is_followed_as_an_assignment_is(source: str) -> None:
    tree = ast.parse(source)
    resolver = CallableResolver(tree)
    call = next(node for node in ast.walk(tree) if isinstance(node, ast.Call) and "writer" in ast.dump(node))
    assert resolver.name(call.func) == "open"
    assert resolver.problems("fixture.py") == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param('(writer := missing)\nwriter("x", "w")\n', id="an unknown name"),
        pytest.param('for writer in (open, print):\n    writer("x", "w")\n', id="a loop over two callables"),
        pytest.param('items = [writer("x", "w") for writer in {open, print}]\n', id="a comprehension over a set"),
        pytest.param('def example(writer=missing):\n    writer("x", "w")\n', id="an unknown default"),
        pytest.param('def example(writer=open):\n    writer = print\n    writer("x", "w")\n', id="a rebound parameter"),
        pytest.param(
            'example = lambda writer=open: [(writer := print), writer("x", "w")]\n', id="a rebound lambda parameter"
        ),
        pytest.param('import os, shutil\nfor writer in (os, shutil):\n    writer.remove("x")\n', id="two modules"),
    ],
)
def test_a_name_bound_to_several_callables_or_to_an_unknown_one_is_reported_at_the_call(source: str) -> None:
    function = "writer.remove" if "remove" in source else "writer"
    assert [
        f"fixture.py:{len(source.splitlines())} cannot resolve callable alias {function}; "
        "use a single binding to a known callable"
    ] == CallableResolver(ast.parse(source)).problems("fixture.py")


# A call's result, an item of anything but a literal, a starred list, a with target, a caught exception, a part of a
# case's subject, and a parameter whose default is no name all hold values the module built.
@pytest.mark.parametrize(
    "source",
    [
        pytest.param("writer, other = callbacks\nwriter()\n", id="an item of a value"),
        pytest.param("writer, other = open, print, input\nwriter()\n", id="an item of a mismatched tuple"),
        pytest.param("first, *writer = open, print\nwriter()\n", id="a starred list"),
        pytest.param("for writer in callbacks:\n    writer()\n", id="a loop over a value"),
        pytest.param("with factory() as writer:\n    writer()\n", id="a with target"),
        pytest.param("try:\n    pass\nexcept Exception as writer:\n    writer()\n", id="a caught exception"),
        pytest.param("match open:\n    case [writer]:\n        writer()\n", id="a part of a case subject"),
        pytest.param("def example(writer=None):\n    writer()\n", id="a default that is no name"),
        pytest.param("def example(writer=factory()):\n    writer()\n", id="a default call"),
    ],
)
def test_a_value_built_any_other_way_stays_a_local_value(source: str) -> None:
    tree = ast.parse(source)
    resolver = CallableResolver(tree)
    call = next(node for node in ast.walk(tree) if isinstance(node, ast.Call) and "writer" in ast.dump(node))
    assert resolver.name(call.func) == "<local>.writer"
    assert resolver.problems("fixture.py") == []


class SharedReaderFixtures(unittest.TestCase):
    def test_a_section_runs_from_its_heading_to_the_next_second_level_heading(self) -> None:
        text = "# Title\n## One\nfirst\n### Inner\nkept\n## Two\nsecond"
        self.assertEqual("first\n### Inner\nkept", markdown_section(text, "## One"))
        self.assertEqual("second", markdown_section(text, "## Two"))
        self.assertIsNone(markdown_section(text, "## Three"))

    def test_section_readers_share_trailing_whitespace_and_crlf_semantics(self) -> None:
        from tools import release_notes

        # tools/release_notes.py imports markdown_section and exports none, so its own binding is read.
        self.assertIs(markdown_section, vars(release_notes)["markdown_section"])
        text = "# Title\r\n## One \t\r\nfirst  \r\n### Inner\r\nkept\t\r\n## Two \t\r\nsecond"
        self.assertEqual("first  \n### Inner\nkept\t", markdown_section(text, "## One"))
        self.assertEqual("second", markdown_section(text, "## Two"))
        self.assertIsNone(markdown_section(text, "## On"))

    def test_the_code_span_reader_is_skill_core_s(self) -> None:
        import markdown_links
        import markdown_sections
        import skill_layout

        # skill_layout and markdown_links import code_spans and export none, so each module's own binding is read.
        self.assertIs(markdown_sections.code_spans, vars(skill_layout)["code_spans"])
        self.assertIs(markdown_sections.code_spans, vars(markdown_links)["code_spans"])

    def test_a_fence_body_line_excludes_the_opener_and_the_closer(self) -> None:
        lines = ["text", "```bash", "echo hi", "```", "after"]
        holders = fence_holders(lines)
        self.assertEqual(
            [False, False, True, False, False], [fence_body_line(holder, index) for index, holder in enumerate(holders)]
        )
        # An unclosed fence holds every line after its opener.
        unclosed = ["```bash", "echo hi"]
        self.assertEqual(
            [False, True], [fence_body_line(holder, index) for index, holder in enumerate(fence_holders(unclosed))]
        )

    def test_the_dependency_closure_follows_skill_deps_through_each_other_once(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deploy-meta/alpha.json": '{"skill_deps": ["beta", "gamma"]}',
                    "deploy-meta/beta.json": '{"skill_deps": ["delta", "alpha"]}',
                    "deploy-meta/gamma.json": '{"skill_deps": ["delta"]}',
                    "deploy-meta/delta.json": "{}",
                    # A dependency with no metadata of its own is reached and depends on nothing.
                    "deploy-meta/epsilon.json": '{"skill_deps": ["unlisted"]}',
                    # A null list is none, and one of another kind, which script_dependency_problems names, too.
                    "deploy-meta/zeta.json": '{"skill_deps": null}',
                    "deploy-meta/eta.json": '{"skill_deps": "alpha"}',
                },
            )
            self.assertEqual(["beta", "delta", "gamma"], skill_dependency_closure(root, "alpha"))
            self.assertEqual(["delta", "alpha", "gamma"], skill_dependency_closure(root, "beta"))
            self.assertEqual([], skill_dependency_closure(root, "delta"))
            self.assertEqual(["unlisted"], skill_dependency_closure(root, "epsilon"))
            self.assertEqual([], skill_dependency_closure(root, "missing"))
            self.assertEqual([], skill_dependency_closure(root, "zeta"))
            self.assertEqual([], skill_dependency_closure(root, "eta"))

    def test_an_allowance_maps_each_name_to_a_reason(self) -> None:
        def allowance(source: str) -> dict[str, str] | None:
            return module_allowance(ast.parse(source), "ALLOWED")

        self.assertEqual({}, allowance("OTHER = {'a': 'reason'}\n"))
        self.assertEqual({"a": "reason"}, allowance("ALLOWED = {'a': 'reason'}\n"))
        # An annotated allowance is read as a plain one is, and held to the same shape.
        self.assertEqual({"a": "reason"}, allowance("ALLOWED: dict[str, str] = {'a': 'reason'}\n"))
        self.assertIsNone(allowance("ALLOWED: dict[str, str] = {'a': ''}\n"))
        # Only a module-level assignment counts, so this one reads as no allowance.
        self.assertEqual({}, allowance("def f():\n    ALLOWED = {'a': 'reason'}\n"))

    def test_docstring_ids_name_each_docstring_and_no_other_string(self) -> None:
        tree = ast.parse('"""Module."""\nclass C:\n    """Class."""\ndef f():\n    """Function."""\n    x = "text"\n')
        strings = {node.value: id(node) for node in ast.walk(tree) if isinstance(node, ast.Constant)}
        self.assertEqual({strings["Module."], strings["Class."], strings["Function."]}, docstring_ids(tree))


@pytest.mark.parametrize(
    "invalid",
    [
        "ALLOWED = {'a': ''}",
        "ALLOWED = {'a': 1}",
        "ALLOWED = ['a']",
        "ALLOWED = make()",
        # A dictionary or a set with an unhashable key, which literal_eval cannot build.
        "ALLOWED = {['a']: 'reason'}",
        "ALLOWED = {('a', ['b']): 'reason'}",
        "ALLOWED = {{'a': 1}}",
    ],
)
def test_an_allowance_of_any_other_shape_is_unreadable(invalid: str) -> None:
    assert module_allowance(ast.parse(invalid), "ALLOWED") is None


def _call(source: str) -> ast.Call:
    expression = ast.parse(source, mode="eval").body
    if not isinstance(expression, ast.Call):
        raise TypeError(f"{source!r} is not a call")
    return expression


class CallArgumentFixtures(unittest.TestCase):
    def read(self, source: str, position: int | None, *keywords: str) -> str | None:
        found = call_argument(_call(source), position, *keywords)
        return None if found is None else ast.unparse(found)

    def test_a_plain_positional_or_keyword_argument_is_the_value(self) -> None:
        self.assertEqual("'w'", self.read("open(path, 'w')", 1, "mode"))
        self.assertEqual("'w'", self.read("open(path, mode='w')", 1, "mode"))
        self.assertEqual("'git'", self.read("which(name='git')", 0, "cmd", "name"))
        self.assertIsNone(self.read("open(path)", 1, "mode"))

    def test_an_unpacking_that_may_hold_the_parameter_is_returned_as_one_either_way(self) -> None:
        self.assertEqual("*rest", self.read("open(*rest, 'w')", 1, "mode"))
        self.assertEqual("*rest", self.read("open(path, *rest)", 1, "mode"))
        unpacked = call_argument(_call("open(path, **options)"), 1, "mode")
        self.assertIsInstance(unpacked, ast.Starred)
        self.assertEqual("*options", ast.unparse(unpacked) if unpacked else None)

    def test_a_keyword_wins_over_an_unpacking_since_python_refuses_one_given_twice(self) -> None:
        self.assertEqual("'r'", self.read("open(*rest, mode='r')", 1, "mode"))
        self.assertEqual("'r'", self.read("open(path, **options, mode='r')", 1, "mode"))

    def test_a_position_of_none_reads_keywords_alone(self) -> None:
        self.assertEqual("'log'", self.read("basicConfig(level, filename='log')", None, "filename"))
        self.assertIsNone(self.read("basicConfig('log')", None, "filename"))

    def test_every_argument_that_may_give_a_parameter_is_listed_in_the_call_s_order(self) -> None:
        found = call_arguments(_call("os.open(*rest, path, flags, dir_fd=fd, **more)"), 1, {"path", "dir_fd"})
        self.assertEqual(["*rest", "path", "fd", "*more"], [ast.unparse(argument) for argument in found])
        self.assertEqual([], call_arguments(_call("extractall()"), 0, {"path"}))


class ScopeAndGuardFixtures(unittest.TestCase):
    def test_each_node_is_in_its_innermost_definition_or_its_named_assignment(self) -> None:
        tree = ast.parse(
            "TABLE = {'a': f()}\n"
            "x, y = g(), h()\n"
            "@decorate(1)\n"
            "class Outer:\n"
            "    def method(self, value=k()):\n"
            "        return m()\n"
            "if READY:\n"
            "    def guarded():\n"
            "        return n()\n"
        )
        calls = {ast.unparse(node.func): scope for node, scope in scoped_nodes(tree.body) if isinstance(node, ast.Call)}
        self.assertEqual(
            {
                "f": "TABLE",
                "g": MODULE_SCOPE,
                "h": MODULE_SCOPE,
                "decorate": "Outer",
                "k": "Outer.method",
                "m": "Outer.method",
                "n": "guarded",
            },
            calls,
        )
        self.assertEqual(["TABLE", MODULE_SCOPE], [statement_scope(statement) for statement in tree.body[:2]])

    def test_a_type_statement_is_the_scope_of_the_name_it_binds_and_a_generic_definition_holds_its_parameters(
        self,
    ) -> None:
        tree = ast.parse("type Alias[T: bound()] = make()\ndef generic[T: limit()](): pass\n")
        calls = {ast.unparse(node.func): scope for node, scope in scoped_nodes(tree.body) if isinstance(node, ast.Call)}
        self.assertEqual({"bound": "Alias", "make": "Alias", "limit": "generic"}, calls)

    def test_words_are_listed_with_a_comma_before_the_conjunction_only_past_two(self) -> None:
        self.assertEqual("a", listed(["a"]))
        self.assertEqual("a or b", listed(["a", "b"]))
        self.assertEqual("a, b, and c", listed(["a", "b", "c"], "and"))
        self.assertEqual("", listed([]))


@pytest.mark.parametrize(
    ("test", "expected"),
    [
        ("__name__ == '__main__'", True),
        ("'__main__' == __name__", True),
        ("__name__ != '__main__'", False),
        ("__name__ == 'main'", False),
        ("name == '__main__'", False),
        ("__name__ == '__main__' == x", False),
    ],
)
def test_the_main_guard_is_read_either_way_round_and_nothing_else_is_one(test: str, expected: bool) -> None:
    assert expected == is_main_guard(ast.parse(test, mode="eval").body)


class PythonFileReaderFixtures(unittest.TestCase):
    """Every policy reads a Python file one way: UTF-8 without a byte-order mark, so a file in another encoding is
    named by every policy that reads it, and the policy goes on to the next file."""

    def write(self, root: Path, files: dict[str, bytes]) -> None:
        for name, data in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(data)

    def test_a_byte_order_mark_a_bad_byte_and_a_syntax_error_are_named_by_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.write(
                root,
                {
                    "a_mark.py": codecs.BOM_UTF8 + b"x = 1\n",
                    "b_byte.py": b"x = '\xe9'\n",
                    "c_syntax.py": b"def (\n",
                    "d_good.py": b"x = 1\r\ny = 2\r\n",
                },
            )
            problems: list[str] = []
            read = [name for _, name, _ in python_trees(sorted(root.glob("*.py")), root, problems)]
            self.assertEqual(["d_good.py"], read)
            self.assertEqual(
                [
                    "a_mark.py starts with a UTF-8 byte-order mark; save it as UTF-8 without one",
                    "b_byte.py holds a byte that is not UTF-8 at offset 5; save it as UTF-8",
                    "c_syntax.py does not parse: invalid syntax at line 1",
                ],
                problems,
            )
            # Line endings read as newlines, as a text read gives them.
            self.assertEqual(2, len(parse_python(root / "d_good.py").body))
            with self.assertRaisesRegex(UnreadablePython, "byte-order mark"):
                parse_python(root / "a_mark.py")

    def test_source_nested_past_the_parser_is_named_by_file_not_raised(self) -> None:
        # A long run of unary operators overflows the parser's stack as a MemoryError, or a RecursionError on another
        # release, rather than a SyntaxError.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.write(root, {"a_deep.py": b"x = " + b"-" * 100_000 + b"1\n", "b_good.py": b"x = 1\n"})
            problems: list[str] = []
            read = [name for _, name, _ in python_trees(sorted(root.glob("*.py")), root, problems)]
            self.assertEqual(["b_good.py"], read)
            self.assertEqual(["a_deep.py does not parse: nests deeper than the Python parser can read"], problems)

    def test_every_policy_that_reads_a_skill_script_names_an_unreadable_one_and_reads_the_next(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/demo/SKILL.md": "---\nname: demo\n---\n",
                    "skills/demo/scripts/later.py": "import sys\n\n\ndef main():\n    sys.exit(7)\n",
                    "skills/ejryan89-skill-core/scripts/console.py": "",
                    "deployer/__init__.py": "",
                },
            )
            self.write(root, {"skills/demo/scripts/early.py": codecs.BOM_UTF8 + b"x = 1\n"})
            unreadable = (
                "skills/demo/scripts/early.py starts with a UTF-8 byte-order mark; save it as UTF-8 without one"
            )
            for policy in (
                skill_scripts.console_setup_problems,
                skill_scripts.script_contract_problems,
                skill_scripts.client_command_problems,
                skill_scripts.secret_named_function_problems,
                skill_scripts.gh_filter_problems,
                duplication.duplicated_definition_problems,
            ):
                with self.subTest(policy=policy.__name__):
                    self.assertIn(unreadable, policy(root))
            # The policy goes on past the unreadable file to the next one.
            self.assertIn(
                "skills/demo/scripts/later.py:5 exits 7; scripts exit only 0, 1, or 2; see "
                '"Script results" in docs/adding-a-skill.md',
                skill_scripts.script_contract_problems(root),
            )


def sys_path_entries(source: str) -> list[ScriptsEntry]:
    return scripts_entries(ast.parse(source))


class ScriptsEntryFixtures(unittest.TestCase):
    """Every way a module puts a sibling's scripts directory on sys.path is read, so the skill_deps, sibling-path, and
    mypy_path policies see it."""

    def test_a_lookup_whose_name_is_not_one_literal_is_an_entry_without_a_name(self) -> None:
        self.assertEqual(
            [ScriptsEntry(3, None, False)],
            sys_path_entries('import sys\nNAME = "dep"\nsys.path.insert(0, str(sibling_scripts(NAME)))\n'),
        )


@pytest.mark.parametrize(
    "source",
    [
        pytest.param('import sys\nsys.path.insert(0, str(sibling_scripts("dep")))\n', id="insert"),
        pytest.param('import sys\np = sibling_scripts("dep")\nsys.path.insert(0, str(p))\n', id="insert a name"),
        pytest.param('import sys\nsys.path.extend([str(sibling_scripts("dep"))])\n', id="extend"),
        pytest.param('import sys\nsys.path[:0] = [str(sibling_scripts("dep"))]\n', id="a slice"),
        pytest.param('import sys\nsys.path += [str(sibling_scripts("dep"))]\n', id="augmented"),
        pytest.param('import sys as system\nsystem.path.append(str(sibling_scripts("dep")))\n', id="append renamed"),
    ],
)
def test_each_way_a_lookup_reaches_sys_path_is_read(source: str) -> None:
    assert [entry.name for entry in sys_path_entries(source)] == ["dep"]
    assert not sys_path_entries(source)[0].hand_written


@pytest.mark.parametrize(
    "source",
    [
        pytest.param('sys.path.insert(0, str(Path(__file__).parents[2] / "repo-cleanup" / "scripts"))\n', id="joined"),
        pytest.param(
            'SIBLING = Path(__file__).resolve().parents[2] / "repo-cleanup" / "scripts"\n'
            "sys.path.insert(0, str(SIBLING))\n",
            id="a constant",
        ),
        pytest.param(
            'sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "repo-cleanup", "scripts"))\n',
            id="os.path.join",
        ),
        pytest.param(
            'sys.path.insert(0, str(Path(__file__).parents[2] / "repo-cleanup/scripts"))\n', id="one joined segment"
        ),
        pytest.param(
            'sys.path.insert(0, str(Path(__file__).parents[2].joinpath("repo-cleanup", "scripts")))\n', id="joinpath"
        ),
    ],
)
def test_each_hand_written_path_to_a_sibling_is_read(source: str) -> None:
    entries = sys_path_entries(f"import sys\nimport os\nfrom pathlib import Path\n{source}")
    assert [ScriptsEntry(3 + len(source.splitlines()), "repo-cleanup", True)] == entries


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("import sys\nsys.path.insert(0, str(Path(__file__).parent))\n", id="the own folder"),
        pytest.param(
            'import sys\nsys.path.insert(0, str(Path(__file__).parent / "scripts"))\n', id="the own scripts folder"
        ),
        pytest.param('other = []\nother.insert(0, str(sibling_scripts("dep")))\n', id="another list"),
        pytest.param('p = sibling_scripts("dep")\nprint(p)\n', id="a lookup never added"),
    ],
)
def test_a_path_that_names_no_sibling_and_a_lookup_off_sys_path_are_not_entries(source: str) -> None:
    assert sys_path_entries(source) == []


class RepositoryFilesFixtures(unittest.TestCase):
    @staticmethod
    def repository(path: Path, files: dict[str, str]) -> None:
        write_fixture_tree(path, files)
        for arguments in (["init", "-q", "-b", "main"], ["add", "."], ["commit", "-q", "-m", "base"]):
            subprocess.run(["git", "-C", str(path), *arguments], check=True, capture_output=True)

    def test_the_files_are_the_checkouts_whatever_repository_git_dir_names(self) -> None:
        # The other repository tracks a file the checkout ignores, so its index would add that file to the list.
        with tempfile.TemporaryDirectory() as temporary:
            checkout, other = Path(temporary) / "checkout", Path(temporary) / "another repository"
            self.repository(checkout, {".gitignore": "ignored.txt\n", "tracked.txt": "tracked\n"})
            self.repository(other, {"ignored.txt": "theirs\n"})
            (checkout / "ignored.txt").write_text("ignored\n", encoding="utf-8")
            (checkout / "untracked.txt").write_text("untracked\n", encoding="utf-8")
            expected = [checkout / ".gitignore", checkout / "tracked.txt", checkout / "untracked.txt"]
            self.assertEqual(expected, sorted(repository_files(checkout)))
            with mock.patch.dict(os.environ, {"GIT_DIR": str(other / ".git")}):
                self.assertEqual(expected, sorted(repository_files(checkout)))
            # Outside any repository git cannot list them, and the failure says so rather than reading as no files.
            with self.assertRaisesRegex(
                ReleaseNotesError, "git ls-files --cached --others --exclude-standard -z failed"
            ):
                repository_files(Path(temporary))

    def test_a_tracked_name_that_is_now_a_folder_is_passed_over_and_the_files_in_it_listed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            checkout = Path(temporary)
            self.repository(checkout, {"kept.txt": "kept\n", "moved.txt": "moved\n"})
            # The index still lists moved.txt, which is now a folder holding an untracked file.
            (checkout / "moved.txt").unlink()
            write_fixture_tree(checkout, {"moved.txt/inner.txt": "inner\n"})
            self.assertEqual(
                [checkout / "kept.txt", checkout / "moved.txt" / "inner.txt"], sorted(repository_files(checkout))
            )

    def test_a_sidecar_macos_writes_beside_a_file_is_no_repository_file_and_any_other_dot_underscore_file_is(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            checkout = Path(temporary)
            self.repository(checkout, {"tool.py": "VALUE = 1\n", "tools/inner.py": "VALUE = 2\n"})
            # Untracked, and named by no ignore rule, as macOS writes them beside each file it sets an attribute on.
            (checkout / "._tool.py").write_bytes(SIDECAR_BYTES)
            (checkout / "tools" / "._inner.py").write_bytes(SIDECAR_BYTES)
            (checkout / "._tools").write_bytes(SIDECAR_BYTES)
            # No `alone.py` beside it, and one beside its file that does not open with the header.
            (checkout / "._alone.py").write_bytes(SIDECAR_BYTES)
            (checkout / "tools" / "._other.py").write_bytes(b"VALUE = 3\n")
            (checkout / "tools" / "other.py").write_bytes(b"VALUE = 4\n")
            self.assertEqual(
                [
                    checkout / "._alone.py",
                    checkout / "tool.py",
                    checkout / "tools" / "._other.py",
                    checkout / "tools" / "inner.py",
                    checkout / "tools" / "other.py",
                ],
                sorted(repository_files(checkout)),
            )

    @unittest.skipIf(
        sys.platform == "win32", "a symbolic link needs a privilege there, and only work on this repository runs this"
    )
    def test_every_listed_path_is_a_repository_path_and_the_files_among_them_the_repository_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            checkout = Path(temporary)
            self.repository(checkout, {"kept.txt": "kept\n", "gone.txt": "gone\n", "folder/inner.txt": "inner\n"})
            (checkout / "gone.txt").unlink()
            (checkout / "dangling").symlink_to(checkout / "nowhere")
            (checkout / "to-folder").symlink_to(checkout / "folder", target_is_directory=True)
            (checkout / "to-file").symlink_to(checkout / "kept.txt")
            (checkout / "._kept.txt").write_bytes(SIDECAR_BYTES)
            paths = sorted(repository_paths(checkout))
            self.assertEqual(
                [
                    checkout / name
                    for name in ("dangling", "folder/inner.txt", "gone.txt", "kept.txt", "to-file", "to-folder")
                ],
                paths,
            )
            self.assertEqual(
                [checkout / name for name in ("folder/inner.txt", "kept.txt", "to-file")],
                sorted(repository_files(checkout)),
            )

    def test_an_untracked_ds_store_finder_wrote_is_no_repository_path_and_any_other_is(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            checkout = Path(temporary)
            self.repository(checkout, {"tool.py": "VALUE = 1\n", "tools/inner.py": "VALUE = 2\n"})
            # Untracked, and named by no ignore rule, as Finder writes one into each folder it opens; Finder's header
            # is written out rather than taken from ds_store.
            finders = b"\x00\x00\x00\x01Bud1" + b"\x00" * 16
            (checkout / ".DS_Store").write_bytes(finders)
            (checkout / "tools" / ".DS_Store").write_bytes(finders)
            write_fixture_tree(checkout, {"own/.DS_Store": "my own notes\n"})
            listed = sorted(path.relative_to(checkout).as_posix() for path in repository_paths(checkout))
            self.assertEqual(["own/.DS_Store", "tool.py", "tools/inner.py"], listed)
            self.assertEqual(["own/.DS_Store"], untracked_paths(checkout))

    def test_a_tracked_sidecar_is_listed_so_every_policy_reads_what_the_commit_holds(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            checkout = Path(temporary)
            write_fixture_tree(checkout, {"tools/tool.py": "VALUE = 1\n"})
            (checkout / "tools" / "._tool.py").write_bytes(SIDECAR_BYTES)
            # Committed by mistake, as `git add -A` on such a volume does.
            self.repository(checkout, {})
            files = repository_files(checkout)
            self.assertEqual([checkout / "tools" / "._tool.py", checkout / "tools" / "tool.py"], sorted(files))
            problems = python_checks.encoding_problems(checkout, files)
            self.assertEqual(1, len(problems), problems)
            self.assertTrue(problems[0].startswith("tools/._tool.py "), problems)

    def test_a_dot_underscore_file_in_a_folder_it_cannot_list_is_kept_and_the_folder_listed_once(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            checkout = Path(temporary)
            self.repository(checkout, {"tools/one.py": "VALUE = 1\n", "tools/two.py": "VALUE = 2\n"})
            for name in ("._one.py", "._two.py"):
                (checkout / "tools" / name).write_bytes(SIDECAR_BYTES)
            refused = OSError(errno.EACCES, "Access is denied")
            real_scandir = os.scandir

            def refusing(folder: str | os.PathLike[str]) -> object:
                if Path(folder) == checkout / "tools":
                    raise refused
                return real_scandir(folder)

            with mock.patch.object(os, "scandir", side_effect=refusing) as listing:
                files = repository_files(checkout)
            self.assertEqual(1, [Path(call.args[0]) for call in listing.call_args_list].count(checkout / "tools"))
            self.assertEqual(
                [checkout / "tools" / name for name in ("._one.py", "._two.py", "one.py", "two.py")], sorted(files)
            )

    def test_untracked_paths_names_the_listing_git_cannot_run_rather_than_reading_as_no_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            checkout = Path(temporary) / "checkout"
            self.repository(checkout, {"tracked.txt": "tracked\n"})
            (checkout / "untracked.txt").write_text("untracked\n", encoding="utf-8")
            self.assertEqual(["untracked.txt"], untracked_paths(checkout))
            # Outside any repository git cannot list them.
            with self.assertRaisesRegex(ReleaseNotesError, "git ls-files -z --others --exclude-standard failed"):
                untracked_paths(Path(temporary))


def test_the_deployer_s_files_are_its_entry_point_and_every_module_of_its_package_in_path_order(tmp_path: Path) -> None:
    assert deployer_files(tmp_path) == []
    names = ("deploy.py", "deployer/__init__.py", "deployer/plan.py", "deployer/sub/kinds.py")
    write_fixture_tree(tmp_path, dict.fromkeys((*names, "deployer/notes.md", "tools/worktrees.py", "conftest.py"), ""))
    assert [path.relative_to(tmp_path).as_posix() for path in deployer_files(tmp_path)] == list(names)


def test_code_files_leaves_out_the_suites_the_fixtures_and_the_root_conftest(tmp_path: Path) -> None:
    read = ["deploy.py", "tools/lint.sh", "tools/nested/conftest.py", "tools/worktrees.py"]
    left_out = ["conftest.py", "tests/fixtures/tool.py", "tests/fixtures/tool.sh", "tools/notes.md", "tools/test_x.py"]
    files = [tmp_path / name for name in sorted([*read, *left_out], reverse=True)]

    def names(suffixes: Collection[str]) -> list[str]:
        return [path.relative_to(tmp_path).as_posix() for path in code_files(tmp_path, files, suffixes)]

    assert names({".py", ".sh"}) == read
    assert names({".py"}) == [name for name in read if name.endswith(".py")]


def test_each_shell_continues_a_command_by_its_one_mark() -> None:
    assert (BASH_CONTINUATION, POWERSHELL_CONTINUATION) == ("\\", "`")
    assert continued_lines("a \\\nb `\nc\n") == [(1, "a  b  c")]


@pytest.mark.parametrize(
    ("text", "marks", "expected"),
    [
        pytest.param("a \\\n  b\nc\n", "\\`", [(1, "a    b"), (3, "c")], id="a backslash joins the next line"),
        pytest.param("a `\nb `\nc\nd", "\\`", [(1, "a  b  c"), (4, "d")], id="backticks join a run of lines"),
        pytest.param("a \\\\\nb\n", "\\`", [(1, "a \\\\"), (2, "b")], id="a doubled backslash ends no command"),
        pytest.param("a \\\\\\\nb\n", "\\`", [(1, "a \\\\ b")], id="an odd run of backslashes continues"),
        pytest.param("a `\nb\n", "\\", [(1, "a `"), (2, "b")], id="a mark not given ends no command"),
        pytest.param("a \\ \nb\n", "\\`", [(1, "a \\ "), (2, "b")], id="a space after the mark ends the command"),
        pytest.param("a \\", "\\`", [(1, "a  ")], id="a mark at the end of the text"),
        pytest.param("a \\\r\nb\n", "\\", [(1, "a \\\r"), (2, "b")], id="Bash reads a CR as part of its line"),
        pytest.param("a `\rb\n", "`", [(1, "a  b")], id="PowerShell ends a line at a lone CR"),
        pytest.param("a\u2028b \\\nc\n", "\\", [(1, "a\u2028b  c")], id="Bash ends no line at a line separator"),
        pytest.param("a\x0cb `\nc\n", "\\`", [(1, "a\x0cb  c")], id="PowerShell and YAML end no line at a form feed"),
    ],
)
def test_a_shell_line_continued_by_its_mark_is_read_with_the_next(
    text: str, marks: str, expected: list[tuple[int, str]]
) -> None:
    assert continued_lines(text, marks) == expected


RESOLVED_SOURCE = """import builtins
import functools
import json as j


def f(parser, stream, data, options):
    add = functools.partial(getattr(parser, "add_argument"), "--timeout", type=float)
    add(metavar="SECONDS")
    keywords = {"dest": "limit"}
    parser.add_argument("--wait", **keywords, **dict(type=builtins.int), **options)
    dumps = getattr(j, "dumps")
    dumps(data)
    with open(stream) as handle:
        handle.write(data)
    if (writer := stream.write):
        writer(data)
    extra = {}
    extra["type"] = float
    extra.update(dest="d")
    parser.add_argument("--x", **extra)
"""


@dataclass
class ResolvedCallView:
    name: str
    attribute: str
    receiver: str | None
    args: list[str]
    keywords: dict[str, list[str]]
    unread: list[str]


def _resolved_calls(source: str = RESOLVED_SOURCE) -> dict[int, list[ResolvedCallView]]:
    tree = ast.parse(source)
    resolver = CallableResolver(tree)
    views: dict[int, list[ResolvedCallView]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            views[node.lineno] = [
                ResolvedCallView(
                    read.name,
                    read.attribute,
                    ast.unparse(read.receiver) if read.receiver is not None else None,
                    [ast.unparse(argument) for argument in read.args],
                    {key: [ast.unparse(value) for value in values] for key, values in read.keywords.items()},
                    [ast.unparse(value) for value in read.unread],
                )
                for read in resolved_calls(node.value, resolver)
            ]
    return views


def test_resolved_calls_follow_a_partial_of_a_getattr_with_its_arguments_ahead() -> None:
    assert _resolved_calls()[8] == [
        ResolvedCallView(
            "<local>.parser.add_argument",
            "add_argument",
            "parser",
            ["'--timeout'"],
            {"type": ["float"], "metavar": ["'SECONDS'"]},
            [],
        )
    ]


def test_resolved_calls_spread_a_literal_and_a_dict_call_and_keep_an_unread_unpacking() -> None:
    assert _resolved_calls()[10] == [
        ResolvedCallView(
            "<local>.parser.add_argument",
            "add_argument",
            "parser",
            ["'--wait'"],
            {"dest": ["'limit'"], "type": ["builtins.int"]},
            ["options"],
        )
    ]


def test_resolved_calls_read_keys_a_scope_adds_to_a_spread_dict() -> None:
    assert _resolved_calls()[20][0].keywords == {"type": ["float"], "dest": ["'d'"]}


def test_resolved_calls_read_a_setdefault_and_an_update_of_a_literal_dict() -> None:
    source = (
        "def f(parser):\n    extra = {}\n    extra.setdefault('type', float)\n    extra.update({'dest': 'd'})\n"
        "    parser.add_argument('--x', **extra)\n"
    )
    assert [view.keywords for view in _resolved_calls(source)[5]] == [{"type": ["float"], "dest": ["'d'"]}]
    assert [view.unread for view in _resolved_calls(source)[5]] == [[]]


# A method that only reads the dict leaves its literal keys read, so the spread keeps them and nothing is unread.
@pytest.mark.parametrize("read", ["get", "keys", "values", "items", "copy"])
def test_resolved_calls_keep_a_dict_a_reading_method_leaves_unchanged(read: str) -> None:
    arguments = "'type'" if read == "get" else ""
    source = (
        f"def f(parser):\n    extra = {{'type': float}}\n    extra.{read}({arguments})\n"
        "    parser.add_argument('--x', **extra)\n"
    )
    assert [(view.keywords, view.unread) for view in _resolved_calls(source)[4]] == [({"type": ["float"]}, [])]


@pytest.mark.parametrize(
    "change",
    [
        pytest.param("extra[key] = float", id="a subscript store of a key that is no constant"),
        pytest.param("extra |= other", id="an augmented assignment"),
        pytest.param("extra.pop('type')", id="another method that changes the dict"),
        pytest.param("extra.update(**other)", id="an update of an unpacked mapping"),
        pytest.param("extra.update(other)", id="an update of another mapping"),
    ],
)
def test_resolved_calls_keep_a_dict_changed_another_way_unread(change: str) -> None:
    source = f"def f(parser, key, other):\n    extra = {{}}\n    {change}\n    parser.add_argument('--x', **extra)\n"
    assert [view.unread for view in _resolved_calls(source)[4]] == [["extra"]]


def test_resolved_calls_keep_a_dict_an_augmented_assignment_updates_in_place_unread() -> None:
    # A resolver that reads `|=` as an update in place keeps the name bound to its literal, so only the change itself
    # says the dict is unread.
    tree = ast.parse(
        "def f(parser, other):\n    extra = {}\n    extra |= other\n    parser.add_argument('--x', **extra)\n"
    )
    resolver = CallableResolver(tree, in_place_updates=True)
    call = next(
        node.value for node in ast.walk(tree) if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
    )
    assert [[ast.unparse(item) for item in read.unread] for read in resolved_calls(call, resolver)] == [["extra"]]


def test_resolved_calls_name_a_getattr_bound_to_a_name_through_the_imports() -> None:
    assert _resolved_calls()[12] == [ResolvedCallView("json.dumps", "dumps", "j", ["data"], {}, [])]


def test_bound_values_follow_a_with_target_and_an_assignment_expression() -> None:
    views = _resolved_calls()
    assert [(view.attribute, view.receiver) for view in views[14]] == [("write", "handle")]
    assert [(view.attribute, view.receiver) for view in views[16]] == [("write", "stream")]
    tree = ast.parse(RESOLVED_SOURCE)
    resolver = CallableResolver(tree)
    handle = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Name) and node.id == "handle" and isinstance(node.ctx, ast.Load)
    )
    assert [ast.unparse(value) for value in bound_values(handle, resolver)] == ["open(stream)"]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param("x = a\nx = b\nx\n", ["b"], id="a later assignment replaces an earlier one"),
        pytest.param("x = a\nx\nx = b\n", ["a"], id="an assignment after the read does not reach it"),
        pytest.param("if c:\n    x = a\nelse:\n    x = b\nx\n", ["a", "b"], id="both arms reach"),
        pytest.param("try:\n    x = a\nexcept E:\n    x = b\nx\n", ["a", "b"], id="a try and its handler reach"),
        pytest.param(
            "x = a\n\n\ndef f():\n    global x\n    x = b\n\n\ndef g():\n    x\n",
            ["a", "b"],
            id="a global's every binding reaches another function",
        ),
        pytest.param(
            "def f():\n    x = a\n\n    def g():\n        nonlocal x\n        x = b\n\n    g()\n    x\n",
            ["a", "b"],
            id="a nonlocal's binding reaches its owner",
        ),
        pytest.param("x, x = a, b\nx\n", ["a", "b"], id="one statement's bindings are not ordered"),
        pytest.param("x = x\nx\n", ["x"], id="a name bound to itself reads the name before it"),
        pytest.param("while c:\n    x = x\nx\n", [], id="a name bound to itself in a loop is followed once"),
        pytest.param(
            "x = a\nwhile c:\n    x\n    x = b\n", ["a", "b"], id="a loop's later binding reaches its next pass"
        ),
        pytest.param(
            "while c:\n    x = a\n    x\n    x = b\n",
            ["a"],
            id="a loop's binding before the read replaces its later one",
        ),
    ],
)
def test_bound_values_read_every_binding_that_may_reach_the_read(source: str, expected: list[str]) -> None:
    tree = ast.parse(source)
    resolver = CallableResolver(tree)
    read = [node for node in ast.walk(tree) if isinstance(node, ast.Expr) and isinstance(node.value, ast.Name)][-1]
    assert sorted(ast.unparse(value) for value in bound_values(read.value, resolver)) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param("x = a\nx = f(x)\n", ["a"], id="an assignment"),
        pytest.param("x = a\nx: T = f(x)\n", ["a"], id="an annotated assignment"),
        pytest.param("x = a\nx, y = f(x), b\n", ["a"], id="an item of an unpacked tuple"),
        pytest.param("x = a\nif (x := f(x)):\n    pass\n", ["a"], id="an assignment expression"),
        pytest.param("x = a\nfor y in z:\n    x = f(x)\n", ["a", "f(x)"], id="an assignment a loop runs again"),
        pytest.param("x = a\nwhile (x := f(x)):\n    pass\n", ["a", "f(x)"], id="a while loop's test"),
        # A stated limit: a for loop's iterable and a with item's expression keep the reach any statement's part has.
        pytest.param("x = a\nfor x in [f(x)]:\n    pass\n", ["a", "f(x)"], id="a for loop's iterable"),
        pytest.param("x = a\nwith f(x) as x:\n    pass\n", ["a", "f(x)"], id="a with item's expression"),
    ],
)
def test_an_assignment_reaches_a_read_in_its_own_value_only_through_a_loop(source: str, expected: list[str]) -> None:
    # The value is evaluated before the name is bound, so outside a loop the read takes the binding before it.
    tree = ast.parse(source)
    resolver = CallableResolver(tree)
    read = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "f"
    ).args[0]
    assert sorted(ast.unparse(value) for value in bound_values(read, resolver)) == expected


def test_resolved_calls_read_a_change_beside_the_spread_in_one_tuple() -> None:
    # The update is no binding of the name, so the rule that an assignment's value does not see its own binding leaves
    # it alone: it runs before the call beside it, so the call is given shell=True.
    tree = ast.parse(
        "import subprocess\n\n\ndef f(cmd):\n    options = {}\n"
        "    a, b = options.update(shell=True), subprocess.run(cmd, **options)\n"
    )
    resolver = CallableResolver(tree)
    call = next(
        node for node in ast.walk(tree) if isinstance(node, ast.Call) and ast.unparse(node.func) == "subprocess.run"
    )
    assert [
        {key: [ast.unparse(value) for value in values] for key, values in read.keywords.items()}
        for read in resolved_calls(call, resolver)
    ] == [{"shell": ["True"]}]


@pytest.mark.parametrize("loop", [False, True], ids=["straight-line code", "a loop"])
def test_resolved_calls_spread_a_dict_call_that_rebuilds_itself_once(loop: bool) -> None:
    # The dict() call reads its own name: in a loop that name leads back to the call itself, which a walk with no set
    # of the calls it had spread followed until Python's recursion limit.
    indent = "        " if loop else "    "
    source = (
        "import subprocess\n\n\ndef f(extra, steps):\n    options = dict(extra)\n"
        + ("    for step in steps:\n" if loop else "    step = steps\n")
        + f"{indent}options = dict(**options, check=True)\n{indent}subprocess.run(step, **options)\n"
    )
    assert [(view.name, view.keywords, set(view.unread)) for view in _resolved_calls(source)[8]] == [
        ("subprocess.run", {"check": ["True"]}, {"options"})
    ]


@pytest.mark.parametrize("loop", [False, True], ids=["straight-line code", "a loop"])
def test_a_held_folder_rebound_from_itself_stays_held_outside_a_loop(loop: bool) -> None:
    # Outside a loop, `folder = folder / "part"` reads the binding before it, a held folder, so the folder it makes
    # stays held. In a loop the rebinding leads back to itself, which the temporary-folder policy's stated limit reads
    # as not held.
    indent = "        " if loop else "    "
    source = (
        "import tempfile\nimport private_folder\n\n\ndef make(parts):\n"
        "    folder = private_folder.temporary_directory()\n"
        + ("    for _ in parts:\n" if loop else "")
        + f"{indent}folder = folder / 'part'\n    tempfile.mkdtemp(dir=folder)\n"
    )
    found = skill_scripts._python_temporary_problems("a.py", ast.parse(source))
    refused = (
        "tempfile.mkdtemp is given a dir validation cannot trace to private_folder.temporary_directory() or a folder "
        f"the script already holds; pass one of those; see {skill_scripts.WORKING_FILES_DOC}"
    )
    assert [problem.split(": ", 2)[1] for problem in found] == ([refused] if loop else [])


@pytest.mark.parametrize("branches", [2, 5, 9])
def test_the_temporary_folder_policy_reads_a_folder_rebound_in_many_branches_in_bounded_reads(branches: int) -> None:
    # holds keeps the values it is in per path, but answers not held at the first one it meets again, and all() stops
    # there, so a loop that rebinds a folder from itself in many branches is read in reads that do not grow with them.
    arms = "".join(
        f'        elif text[index] == "{chr(97 + arm)}":\n            folder = folder / "{chr(97 + arm)}"\n'
        for arm in range(branches)
    )
    source = (
        "import tempfile\nimport private_folder\n\n\ndef make(text):\n"
        "    folder = private_folder.temporary_directory()\n    index = 0\n    while index < len(text):\n"
        f"        if not text:\n            pass\n{arms}        index = index + 1\n    tempfile.mkdtemp(dir=folder)\n"
    )
    reads = 0
    bound_values = validation_support.bound_values

    def counted(node: ast.expr, resolver: CallableResolver) -> list[ast.expr]:
        nonlocal reads
        reads += 1
        return bound_values(node, resolver)

    with mock.patch.object(skill_scripts, "bound_values", counted):
        found = skill_scripts._python_temporary_problems("a.py", ast.parse(source))
    assert (len(found), reads) == (1, 2)


def rebinding_walk(branches: int) -> str:
    """A loop that rebinds `node` to an attribute of itself in each of `branches` branches and one more, then reads
    it."""
    arms = "".join(
        f'        elif text[index] == "{chr(97 + arm)}":\n            node = node.parent{arm}\n'
        for arm in range(branches)
    )
    return (
        "def walk(text, path):\n    index = 0\n    node = path\n    while index < len(text):\n        if not text:\n"
        f"            node = node.parent99\n{arms}        index = index + 1\n    node.write_text(text)\n"
    )


def test_resolved_references_read_each_binding_of_a_rebound_loop_variable_once() -> None:
    # A walk that kept a set of the values it had read for each path read the bindings of `node` once per order the
    # branches can run in and named a chain for each: nine branches made millions of reads. Read once per question,
    # the reads and the references grow with the bindings.
    tree = ast.parse(rebinding_walk(9))
    resolver = CallableResolver(tree)
    read = [node for node in ast.walk(tree) if isinstance(node, ast.Name) and node.id == "node"][-1]
    reads = 0
    bound_values = validation_support.bound_values

    def counted(node: ast.expr, resolver: CallableResolver) -> list[ast.expr]:
        nonlocal reads
        reads += 1
        if reads > 100:
            raise AssertionError("resolved_references read a name's bindings more than 100 times")
        return bound_values(node, resolver)

    with mock.patch.object(validation_support, "bound_values", counted):
        references = resolved_references(read, resolver)
    steps = ["parent99", *(f"parent{arm}" for arm in range(9))]
    assert [(reference.name, reference.attribute) for reference in references] == [
        ("<local>.path", ""),
        *(pair for step in steps for pair in ((f"<local>.path.{step}", step), ("", step))),
    ]


def attribute_chain(links: int, imported_last: bool) -> str:
    """A function whose names each take an attribute of the name before in two branches, its first name a parameter,
    and whose last name is called; given imported_last, the last name's second branch takes its attribute of os
    instead, so the one import is found only after every other binding is followed."""
    lines = ["import os", "def f(a0, c):"]
    for link in range(1, links + 1):
        other = "os" if imported_last and link == links else f"a{link - 1}"
        lines += ["    if c:", f"        a{link} = a{link - 1}.x", "    else:", f"        a{link} = {other}.y"]
    return "\n".join([*lines, f"    a{links}.run()", ""])


@pytest.mark.parametrize("imported_last", [False, True], ids=["no import", "an import behind the last branch"])
def test_callable_resolver_reads_each_name_of_a_two_branch_attribute_chain_once(imported_last: bool) -> None:
    # A walk that kept a set of the names on its path read each name once per path to it, so sixteen names each
    # bound two ways to an attribute of the one before took 2 to the 17th reads. Read once per question, the reads
    # grow with the names: four a name bounds the work, which the per-path walk exceeds by thousands of times.
    links = 16
    source = attribute_chain(links, imported_last)
    resolver = CallableResolver(ast.parse(source))
    reads = 0
    imported = CallableResolver._imported

    def counted(self: CallableResolver, *arguments: object) -> bool:
        nonlocal reads
        reads += 1
        if reads > 4 * links:
            raise AssertionError(f"CallableResolver._imported read names more than {4 * links} times")
        return imported(self, *arguments)  # type: ignore[arg-type]  # the arguments are passed on unchanged

    with mock.patch.object(CallableResolver, "_imported", counted):
        problems = resolver.problems("fixture.py")
    expected = f"fixture.py:{len(source.splitlines())} cannot resolve callable alias a{links}.run; " + (
        "use a single binding to a known callable"
    )
    assert problems == ([expected] if imported_last else [])


@pytest.mark.parametrize(
    ("source", "reported"),
    [
        pytest.param("writer = other.x\nother = writer.y\nwriter.run()\n", False, id="two names in a cycle"),
        pytest.param(
            "import os\nwriter = other.x\nother = writer.y\nother = os.path\nwriter.run()\n",
            True,
            id="a cycle with an import beside it",
        ),
        pytest.param(
            "import os\nwriter = writer.x\nwriter = os.path\nwriter.run()\n", True, id="a name read from itself"
        ),
        pytest.param(
            "def f(c):\n    writer = c\n    while c:\n        writer = writer.x\n    writer.run()\n",
            False,
            id="a loop rebinding a parameter's attribute",
        ),
    ],
)
def test_callable_resolver_answers_a_name_that_leads_back_to_itself(source: str, reported: bool) -> None:
    # A name read again in one question is cut, as the path's own set cut it: whether an import is reached through
    # the bindings does not depend on the route, so a cycle gives the answer it gave when each path kept its own set.
    expected = [
        f"fixture.py:{len(source.splitlines())} cannot resolve callable alias writer.run; "
        "use a single binding to a known callable"
    ]
    assert CallableResolver(ast.parse(source)).problems("fixture.py") == (expected if reported else [])


def test_resolved_references_keep_their_walk_on_the_resolver_unless_it_stops() -> None:
    # What a value names depends only on the module, so a second question reads only the name it is asked about; a
    # walk an exception stopped part way through is dropped, so the next question reads every value again.
    tree = ast.parse(rebinding_walk(3))
    resolver = CallableResolver(tree)
    read = [node for node in ast.walk(tree) if isinstance(node, ast.Name) and node.id == "node"][-1]
    expected = resolved_references(read, resolver)
    # A finished question leaves no value waiting for its group, so the next one starts from an empty stack.
    assert resolver.walk is not None
    assert resolver.walk.stack == []
    calls: list[ast.expr] = []
    bound_values = validation_support.bound_values

    def counted(node: ast.expr, resolver: CallableResolver) -> list[ast.expr]:
        calls.append(node)
        return bound_values(node, resolver)

    with mock.patch.object(validation_support, "bound_values", counted):
        assert resolved_references(read, resolver) == expected
    assert calls == [read]
    tree = ast.parse("import os\nfound = getattr(os, 'sep')\nfound\n")
    resolver = CallableResolver(tree)
    with (
        mock.patch.object(validation_support, "attribute_lookups", side_effect=RuntimeError("stopped")),
        pytest.raises(RuntimeError, match="stopped"),
    ):
        resolved_references(last_expression(tree), resolver)
    assert resolver.walk is None
    references = resolved_references(last_expression(tree), resolver)
    assert [(reference.name, reference.attribute) for reference in references] == [("os.sep", "sep")]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        pytest.param(
            "owner = os\nif flag:\n    found = owner.path\nelse:\n    found = owner.sep\nfound",
            [("os.path", "path"), ("os.sep", "sep")],
            id="a binding two routes reach names on both",
        ),
        pytest.param(
            "found = os\nwhile flag:\n    found = found.path\nfound",
            [("os", ""), ("os.path", "path"), ("", "path")],
            id="a binding that leads back to itself names one step",
        ),
        pytest.param(
            "found = os\nwhile flag:\n    if other:\n        found = found.path\n"
            "    else:\n        found = found.sep\nfound",
            [("os", ""), ("os.path", "path"), ("", "path"), ("os.sep", "sep"), ("", "sep")],
            id="bindings that lead back to each other name one step each",
        ),
        pytest.param("found = found\nfound.path", [("", "path")], id="a receiver bound to nothing it names"),
        pytest.param(
            "found = found\ngetattr(found, 'path')", [("", "path")], id="a lookup's receiver bound to nothing it names"
        ),
        pytest.param("from builtins import open as opener\nopener", [("open", "")], id="a name for a builtin"),
        # The walk enters a chain's links innermost first; each names what reading it from the outside in named.
        pytest.param("import subprocess\nsubprocess.a.a", [("subprocess.a.a", "a")], id="a chain names each link"),
        pytest.param(
            "found = os\nwhile flag:\n    found = found.path.sep\nfound",
            [("os", ""), ("", "sep")],
            id="a group reached from an inner link of a chain names nothing beyond itself",
        ),
        pytest.param(
            "found = os\nwhile flag:\n    found = getattr(found.path, 'sep')\nfound",
            [("os", ""), ("", "sep")],
            id="a group reached from the object of a lookup names nothing beyond itself",
        ),
        pytest.param("for c in z:\n    found = found().x\nfound", [("", "x")], id="a call of itself in a loop"),
        pytest.param("for k in keys:\n    found = found()\nfound", [("", "")], id="a call alone in a loop"),
        pytest.param(
            "import ctypes\ny = ctypes\nwhile flag:\n    x = y.windll\n    y = x.kernel32\ny",
            [("ctypes", ""), ("", "kernel32")],
            id="a group of bindings that lead back to each other names nothing beyond itself",
        ),
    ],
)
def test_resolved_references_name_each_binding_outside_a_loop_that_leads_back(
    source: str, expected: list[tuple[str, str]]
) -> None:
    tree = ast.parse("import os\n" + source)
    references = resolved_references(last_expression(tree), CallableResolver(tree))
    assert [(reference.name, reference.attribute) for reference in references] == expected


def test_resolved_references_read_a_name_from_outside_the_module_as_naming_nothing() -> None:
    tree = ast.parse("import os\nos\n")
    outside = last_expression(ast.parse("os\n"))
    references = resolved_references(outside, CallableResolver(tree))
    assert [(reference.name, reference.attribute) for reference in references] == [("", "")]


def test_resolved_references_drop_builtins_and_read_a_getattr_of_a_constant_name() -> None:
    tree = ast.parse("import builtins\nimport json\nbuiltins.float\ngetattr(json, 'dump')\ngetattr(json, name)\n")
    resolver = CallableResolver(tree)
    expressions = [node.value for node in tree.body if isinstance(node, ast.Expr)]
    assert [
        [(reference.name, reference.attribute) for reference in resolved_references(expression, resolver)]
        for expression in expressions
    ] == [[("float", "float")], [("json.dump", "dump")], [("", "")]]


def test_place_key_keys_an_instance_or_class_attribute_by_its_class() -> None:
    classes = {"Store", "Other"}
    tree = ast.parse("self.text\nStore.text\ntext\nthing.text\n")
    places = [node.value for node in tree.body if isinstance(node, ast.Expr)]
    assert [place_key(place, "Store.save", classes) for place in places] == [
        "Store.text",
        "Store.text",
        "text",
        "thing.text",
    ]
    assert place_key(places[0], "Other.save", classes) == "Other.text"
    assert place_key(places[2], "Store", classes) == "Store.text"


def test_a_relative_import_binds_its_package_s_module_and_nothing_outside_a_package_or_past_its_top() -> None:
    tree = ast.parse("from . import pipeline\nfrom .kinds import SKILL as KIND\nfrom .. import tools\n")
    assert relative_import_aliases(tree, "deployer") == {
        "pipeline": "deployer.pipeline",
        "KIND": "deployer.kinds.SKILL",
    }
    assert relative_import_aliases(tree, "skills.alpha") == {
        "pipeline": "skills.alpha.pipeline",
        "KIND": "skills.alpha.kinds.SKILL",
        "tools": "skills.tools",
    }
    # A module of no package, as a script in a folder without __init__.py, cannot import relatively at all.
    assert relative_import_aliases(tree, "") == {}


def test_resolved_references_name_a_chain_of_vars_lookups_as_deep_as_python_reader_reads() -> None:
    # Each lookup nests two levels, a subscript and the call inside it; the walk enters them innermost first.
    links = (nesting_depth.TREE_DEPTH_LIMIT - 4) // 2
    tree = python_reader.parse("import os\n" + "vars(" * links + "os" + ")['a']" * links + "\n")
    references = resolved_references(last_expression(tree), CallableResolver(tree))
    assert [(reference.name, reference.attribute) for reference in references] == [("os" + ".a" * links, "a")]


def rebinding_chain(attribute: str, hops: int) -> str:
    """A module that binds x0 to subprocess, rebinds each next name from the one before it, `hops` times, plain or
    through `attribute` when one is given, and calls run on the last."""
    step = f".{attribute}" if attribute else ""
    lines = ["import subprocess", "x0 = subprocess"]
    lines += [f"x{hop} = x{hop - 1}{step}" for hop in range(1, hops + 1)]
    return "\n".join([*lines, f"x{hops}.run('git')", ""])


# The longest run the JSON write policy is given in a test, since its own reading grows with the square of a run.
REBINDING_SQUARE_BOUND = 500


# Each run is longer than the walks once recursed through within Python's default recursion limit, plain rebindings
# ending in the alias walk and rebindings through an attribute in both walks, crafted forms no repository file writes.
@pytest.mark.parametrize(("attribute", "hops"), [("", 2000), ("a", 300)])
def test_a_run_of_rebindings_longer_than_the_recursion_limit_is_named_through(attribute: str, hops: int) -> None:
    """The alias walk and the reference walk each follow a run of rebindings, one statement each, to the import it
    starts from, and the claim policies that read it return, never overflowing the recursion limit."""
    source = rebinding_chain(attribute, hops)
    tree = ast.parse(source)
    call = last_expression(tree)
    assert isinstance(call, ast.Call)
    expected = "subprocess" + f".{attribute}" * hops * bool(attribute) + ".run"
    assert CallableResolver(tree).name(call.func) == expected
    assert expected in [reference.name for reference in resolved_references(call.func, CallableResolver(tree))]
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary) / "repository with spaces"
        path = root / "tools" / "chain.py"
        path.parent.mkdir(parents=True)
        path.write_text(source, encoding="utf-8")
        policies = [
            python_checks.int_parse_problems,
            python_checks.ctypes_declaration_problems,
            python_checks.time_option_problems,
        ]
        # The JSON write policy's own reading of a module takes time that grows with the square of a run, so it reads
        # only the shorter run; the alias walk it overflowed in on the longer one is held above.
        policies += [python_checks.json_write_problems] if hops < REBINDING_SQUARE_BOUND else []
        for policy in policies:
            assert isinstance(policy(root, [path]), list), policy.__name__


# Each receiver form the reference walk reads a constant attribute through, one hop of a run, as attribute_lookups
# reads them: an attribute, a getattr call, the object's own lookup method, an attrgetter applied to it, and a lookup in
# the namespace vars or __dict__ gives.
LOOKUP_STEPS = {
    "an attribute": "x{previous}.a",
    "a getattr call": "getattr(x{previous}, 'a')",
    "the object's lookup method": "x{previous}.__getattribute__('a')",
    "an attrgetter": "operator.attrgetter('a')(x{previous})",
    "a lookup in vars": "vars(x{previous})['a']",
    "a lookup in __dict__": "x{previous}.__dict__['a']",
}


@pytest.mark.parametrize("step", list(LOOKUP_STEPS))
def test_a_run_of_lookups_longer_than_the_recursion_limit_is_named_through(step: str) -> None:
    """The reference walk enters, deepest first, each receiver it reads a constant attribute through, whatever form the
    lookup takes, so a run of lookups, one statement each, names its call and never overflows the recursion limit."""
    hops = 300
    lines = ["import operator", "import subprocess", "x0 = subprocess"]
    lines += [f"x{hop} = " + LOOKUP_STEPS[step].format(previous=hop - 1) for hop in range(1, hops + 1)]
    tree = ast.parse("\n".join([*lines, f"x{hops}.run('git')", ""]))
    call = last_expression(tree)
    assert isinstance(call, ast.Call)
    expected = "subprocess" + ".a" * hops + ".run"
    assert expected in [reference.name for reference in resolved_references(call.func, CallableResolver(tree))]


def test_a_run_of_rebindings_that_rebinds_a_name_partway_is_judged_unresolved() -> None:
    """A run of rebindings that binds one name twice partway leaves its call unnamed, so unresolved asks whether the
    run reaches an import through every name it is bound from, which it reads without recursing once per binding."""
    hops = 2000
    lines = ["import subprocess", "x0 = subprocess"]
    lines += [f"x{hop} = x{hop - 1}" for hop in range(1, hops + 1)]
    lines.insert(hops // 2 + 2, f"x{hops // 2} = x{hops // 2 - 1}")
    tree = ast.parse("\n".join([*lines, f"x{hops}.run('git')", ""]))
    call = last_expression(tree)
    assert isinstance(call, ast.Call)
    resolver = CallableResolver(tree)
    assert resolver.name(call.func) == ""
    assert resolver.unresolved(call)
