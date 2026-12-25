"""The one reading of a module's CATALOGUE_TESTS: the catalogues of published entries the module decides, such as a
shell's reserved words, a tool's options, or a language's import forms, each with the one test that holds every entry
of it read, refused, or named with why in the module's tables, as NOT_READ.

A module declares it beside the code that reads the catalogues, as a module-level
`CATALOGUE_TESTS = {"<catalogue>": "<suite path>::<test>"}`, the suite's path from the top of the repository and the
test one pytest collects from it: a top-level function, or a method of a top-level class pytest collects. Repository
validation, in tests/validation/workarounds.py, holds each value to a test its suite defines, and holds a module that
binds NOT_READ to naming one; implement-change's fix brief lists the catalogues of each file it names, so an author
names the test for a construct among them rather than the catalogue by hand. Which entries a named test holds is
review's judgment: nothing here reads the test's body.
"""

from __future__ import annotations

import ast
import re

import python_names
import python_reader

# The module-level table a module declares its catalogue tests in.
TABLE = "CATALOGUE_TESTS"
# What separates a reference's suite path from its test, as pytest names a test.
SEPARATOR = "::"
# What a test function's or test method's name starts with, as pytest and unittest collect one.
TEST_PREFIX = "test"
# The unittest classes pytest's unittest plugin collects every subclass of, whatever its name or constructor, by each
# name the unittest package exports them under.
TEST_CASES = frozenset(
    {
        "unittest.TestCase",
        "unittest.case.TestCase",
        "unittest.IsolatedAsyncioTestCase",
        "unittest.async_case.IsolatedAsyncioTestCase",
    }
)
# What the name of any other class pytest collects starts with, as its default python_classes reads one; the
# repository's pytest configuration, which validation pins, sets no other.
TEST_CLASS_PREFIX = "Test"
# The methods whose definition in a class or its lineage keeps pytest from collecting a class that is no TestCase.
CONSTRUCTORS = frozenset({"__init__", "__new__"})
# The attribute a class binds to tell pytest whether to collect it: pytest collects a class of any name that binds it
# to True, and none that binds it to anything else it reads as false. A binding to another value is read as false.
COLLECT_FLAG = "__test__"
# What _collect_flag answers for a class whose body binds __test__ in a form other than a plain assignment, an annotated
# one with a value, or a method at the top of its body, whose value the suite alone does not settle.
UNREAD_FLAG = "unread"
# What _collect_flag gives for __test__ bound to a value other than the literal True or False, a method included.
OTHER_FLAG = "other"
# The nodes that bind the name their `name` field holds: a definition, an exception handler's, and a match capture's.
NAMED_BINDINGS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.ExceptHandler, ast.MatchAs, ast.MatchStar)
# The base every class has, which adds nothing to what pytest decides.
OBJECT = frozenset({"object", "builtins.object"})
# A test's qualified name: a function's name, or a class's and its method's.
QUALIFIED_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?")


def declared(tree: ast.Module) -> dict[str, str] | None:
    """The module's CATALOGUE_TESTS from the first module-level assignment that binds it, with or without an
    annotation; empty when the module binds none, and None when it is no literal dictionary of non-empty texts."""
    for node in tree.body:
        if not isinstance(node, ast.Assign | ast.AnnAssign) or node.value is None:
            continue
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if not any(isinstance(target, ast.Name) and target.id == TABLE for target in targets):
            continue
        try:
            table = python_reader.literal(node.value)
        except python_reader.CONTENT_ERRORS:
            return None
        texts = isinstance(table, dict) and all(
            isinstance(text, str) and text.strip() for pair in table.items() for text in pair
        )
        return table if texts else None
    return {}


def reference(value: str) -> tuple[str, str] | None:
    """A reference's suite path and test name, or None when it is not `<suite path>::<test>`: the path relative,
    written with `/`, and holding no `..` part, and the test one name or a class's and its method's."""
    path, separator, name = value.partition(SEPARATOR)
    parts = path.split("/")
    if (
        not separator
        or not path
        or "\\" in path
        or path.startswith("/")
        or any(part in {"", ".", ".."} for part in parts)
        or not QUALIFIED_NAME.fullmatch(name)
    ):
        return None
    return path, name


# Why a suite does not define a test a reference names, each read after "whose suite": it defines nothing of that name
# pytest could collect; it defines the method in a class pytest does not collect; it defines the method in a class
# whose collection turns on the truth of a value this reader does not judge; or it defines the method in a class whose
# collection the suite alone does not settle.
NO_TEST = "defines no test of that name"
UNCOLLECTED = (
    "defines it in a class pytest does not collect, whose lineage binds __test__ nearest to False, or which is no "
    "unittest TestCase and either has a name not starting with `Test` and no __test__ of True or a lineage that "
    "defines __init__ or __new__, or whose bases Python can put in no order"
)
UNJUDGED = (
    "defines it in a class pytest collects by its name or as a unittest TestCase when its __test__ is true, whose "
    "lineage binds __test__ nearest to a value other than the literal True or False, which is refused unjudged"
)
UNSETTLED = (
    "defines it in a class whose collection the suite alone does not settle, through a base imported from another "
    "module or defined later in the suite, a metaclass or another class keyword, a decorator, or a binding of __test__ "
    "other than a plain assignment, an annotated one with a value, or a method at the top of the class's body"
)


def refusal(tree: ast.Module, name: str) -> str | None:
    """Why a suite does not define the test a qualified name names as pytest, at its defaults, collects one, as NO_TEST,
    UNCOLLECTED, UNJUDGED, or UNSETTLED; None when it does: a top-level function, or a method of a top-level class
    pytest collects, whose name starts with `test`. Never a function nested in another, a helper of another name, or an
    assignment.

    pytest collects a class that is a unittest TestCase, through any import of one or through the suite's own subclass
    of one, and any other class whose name starts with `Test` or whose __test__ is True, and whose lineage defines no
    __init__ or __new__; it collects neither when its __test__ is false. Its __test__ is what the nearest class in the
    order Python looks an attribute up in that binds it, by a plain assignment, an annotated one with a value, or a
    method at the top of its body, binds it to last, read only as the literal True or False: a `Test` class whose
    lineage defines no __init__ or __new__, or a TestCase, that binds it to any other value, a method included, is
    refused as UNJUDGED, though pytest collects it when the value is true, and any other class that does is refused as
    UNCOLLECTED, since pytest collects it only for a __test__ of True itself. An annotation with no value binds nothing.
    A class whose bases Python can put in no order is refused, since Python refuses to define it. A class whose lineage
    the suite alone does not settle is refused though pytest may collect it: one with a base imported from another
    module or defined only later in the suite, a metaclass or another class keyword, or a decorator, and one whose
    nearest class to bind __test__ binds it in any other form, such as an augmented assignment, a `del`, a loop, an
    import, or a binding under an `if` or a `try`."""
    owner, _, method = name.rpartition(".")
    if not method.startswith(TEST_PREFIX):
        return NO_TEST
    functions = (ast.FunctionDef, ast.AsyncFunctionDef)
    if not owner:
        return None if any(isinstance(node, functions) and node.name == method for node in tree.body) else NO_TEST
    # The later of two classes of one name is the one Python binds it to, as class_refusal reads the class.
    node = next((node for node in reversed(tree.body) if isinstance(node, ast.ClassDef) and node.name == owner), None)
    if node is None or not any(isinstance(child, functions) and child.name == method for child in node.body):
        return NO_TEST
    return class_refusal(tree, owner)


def class_refusal(tree: ast.Module, name: str) -> str | None:
    """Why pytest, at its defaults, collects no test from a suite's top-level class of a name, as refusal reads a
    class: NO_TEST when the suite's top level defines no class of that name, UNCOLLECTED, or UNSETTLED; None when it
    collects the class, and with it each test method the class defines or inherits."""
    classes = {node.name: (index, node) for index, node in enumerate(tree.body) if isinstance(node, ast.ClassDef)}
    if name not in classes:
        return NO_TEST
    return _class_decision(classes, python_names.import_aliases(tree), name)


def class_refusals(tree: ast.Module) -> dict[str, str | None]:
    """What class_refusal answers for each top-level class of a suite, by its name, the suite read once."""
    classes = {node.name: (index, node) for index, node in enumerate(tree.body) if isinstance(node, ast.ClassDef)}
    aliases = python_names.import_aliases(tree)
    return {name: _class_decision(classes, aliases, name) for name in classes}


def _class_decision(classes: Classes, aliases: dict[str, str], name: str) -> str | None:
    index, node = classes[name]
    lineage = _lineage(classes, aliases, index, node)
    if lineage is None:
        return UNSETTLED
    order, test_case = lineage
    if order is None:
        return UNCOLLECTED
    flag = next((bound for member in order if (bound := _collect_flag(member)) is not None), None)
    if flag == UNREAD_FLAG:
        return UNSETTLED
    constructed = any(_binds(member, CONSTRUCTORS) for member in order)
    named = node.name.startswith(TEST_CLASS_PREFIX)
    if flag == OTHER_FLAG:
        return UNJUDGED if test_case or (named and not constructed) else UNCOLLECTED
    collected = flag is not False and (test_case or ((flag is True or named) and not constructed))
    return None if collected else UNCOLLECTED


# A suite's top-level classes by name, each with its position in the suite's body.
Classes = dict[str, tuple[int, ast.ClassDef]]


def _lineage(
    classes: Classes, aliases: dict[str, str], index: int, node: ast.ClassDef
) -> tuple[list[ast.ClassDef] | None, bool] | None:
    """The suite's own classes in a class's lineage, in the order Python looks an attribute up in them, itself first,
    or None when Python can put them in no order, and whether a unittest TestCase is among its bases; None when a class
    in it has a decorator or a keyword, or a base that is neither object, a TestCase, nor a top-level class the suite
    defines before it. Each base comes earlier in the body than the class it bases, so the walk ends."""
    if node.decorator_list or node.keywords:
        return None
    bases: list[ast.ClassDef] = []
    orders: list[list[ast.ClassDef] | None] = []
    test_case = False
    for base in node.bases:
        qualified = python_names.qualified_name(base, aliases)
        if qualified in TEST_CASES:
            test_case = True
            continue
        if qualified in OBJECT:
            continue
        found = classes.get(base.id) if isinstance(base, ast.Name) and base.id not in aliases else None
        if found is None or found[0] >= index:
            return None
        inherited = _lineage(classes, aliases, *found)
        if inherited is None:
            return None
        bases.append(found[1])
        orders.append(inherited[0])
        test_case = test_case or inherited[1]
    return _merged(node, bases, orders), test_case


def _merged(
    node: ast.ClassDef, bases: list[ast.ClassDef], orders: list[list[ast.ClassDef] | None]
) -> list[ast.ClassDef] | None:
    """The order Python looks an attribute up in a class's own lineage in, its C3 linearization: the class, then the
    merge of each base's order and of the bases themselves, each step taking the first head no list holds past its
    head; None when a base has no order or no head is free, where Python refuses to define the class. object and the
    TestCase bases are left out of every list, since they bind no __test__, so a class Python refuses to define only
    for where object or a TestCase stands among its bases, as `class TestX(object, Base)` or
    `class Case(unittest.TestCase, SuiteCase)`, is read as ordered; pytest collects nothing from such a suite."""
    if any(order is None for order in orders):
        return None
    sequences = [list(order) for order in orders if order is not None] + [bases]
    merged = [node]
    while sequences := [sequence for sequence in sequences if sequence]:
        head = next(
            (sequence[0] for sequence in sequences if not any(sequence[0] in other[1:] for other in sequences)),
            None,
        )
        if head is None:
            return None
        merged.append(head)
        sequences = [sequence[1:] if sequence[0] is head else sequence for sequence in sequences]
    return merged


def _collect_flag(node: ast.ClassDef) -> bool | str | None:
    """What a class's own body binds __test__ to last, by a plain assignment, an annotated one with a value, or a
    method at the top of its body: True for the literal True, False for the literal False, and OTHER_FLAG for any
    other value or a method; None when its body binds none, and UNREAD_FLAG when it binds it in any other form."""
    flag: bool | str | None = None
    read: list[ast.AST] = []
    for child in node.body:
        if COLLECT_FLAG in _bound(child):
            value = child.value if isinstance(child, ast.Assign | ast.AnnAssign) else None
            flag = value.value if isinstance(value, ast.Constant) and isinstance(value.value, bool) else OTHER_FLAG
            if isinstance(child, ast.Assign):
                read += [target for target in child.targets if isinstance(target, ast.Name)]
            else:
                read.append(child.target if isinstance(child, ast.AnnAssign) else child)
    if any(binding not in read for binding in _flag_bindings(node.body)):
        return UNREAD_FLAG
    return flag


def _flag_bindings(body: list[ast.stmt]) -> list[ast.AST]:
    """Each node that binds or deletes __test__ in a class's own scope: a name stored or deleted, a function or class
    defined, an import, an exception or a match capture, or a global or nonlocal declaration, at any depth of the body
    but in a nested function's or class's body, or a comprehension's target, which are scopes of their own. An
    annotation with no value binds nothing."""
    found: list[ast.AST] = []
    pending: list[ast.AST] = list(body)
    while pending:
        node = pending.pop()
        named = (
            node.name
            if isinstance(node, NAMED_BINDINGS)
            else node.rest
            if isinstance(node, ast.MatchMapping)
            else node.asname or node.name.partition(".")[0]
            if isinstance(node, ast.alias)
            else node.id
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store | ast.Del)
            else None
        )
        if named == COLLECT_FLAG or (isinstance(node, ast.Global | ast.Nonlocal) and COLLECT_FLAG in node.names):
            found.append(node)
        if isinstance(node, ast.AnnAssign) and node.value is None:
            pending.append(node.annotation)
        elif isinstance(node, ast.comprehension):
            pending += [node.iter, *node.ifs]
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda):
            pending += [child for field, value in ast.iter_fields(node) if field != "body" for child in _nodes(value)]
        else:
            pending += ast.iter_child_nodes(node)
    return found


def _nodes(value: object) -> list[ast.AST]:
    """The syntax nodes a node's field holds: the node itself, or those in its list."""
    if isinstance(value, ast.AST):
        return [value]
    return [item for item in value if isinstance(item, ast.AST)] if isinstance(value, list) else []


def _binds(node: ast.ClassDef, names: frozenset[str]) -> bool:
    """Whether a class's own body binds any of names, by a method or an assignment."""
    return any(_bound(child) & names for child in node.body)


def _bound(child: ast.stmt) -> set[str]:
    """The names a statement of a class's body binds, by a method or an assignment: a method's name, and each plain
    name an assignment or an annotated one with a value targets; an annotation with no value binds nothing."""
    if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
        return {child.name}
    targets = (
        child.targets
        if isinstance(child, ast.Assign)
        else [child.target]
        if isinstance(child, ast.AnnAssign) and child.value is not None
        else []
    )
    return {target.id for target in targets if isinstance(target, ast.Name)}
