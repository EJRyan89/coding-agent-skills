"""Regression tests for catalogue_tests.py, the one reading of a module's CATALOGUE_TESTS: the catalogues it decides,
each with the test that holds every entry of it."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import catalogue_tests
import python_reader


def declared(source: str) -> dict[str, str] | None:
    return catalogue_tests.declared(python_reader.parse(source))


def test_the_table_s_name_is_pinned() -> None:
    assert catalogue_tests.TABLE == "CATALOGUE_TESTS"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "CATALOGUE_TESTS = {'reserved words': 'tests/test_a.py::test_x'}\n",
            {"reserved words": "tests/test_a.py::test_x"},
        ),
        ("CATALOGUE_TESTS: dict[str, str] = {'words': 't/test_a.py::C.test_x'}\n", {"words": "t/test_a.py::C.test_x"}),
        ("CATALOGUE_TESTS = {}\n", {}),
        # A module that binds no table, or binds the name only inside a function, declares none.
        ("NOT_READ = {'coproc': 'why'}\n", {}),
        ("def f():\n    CATALOGUE_TESTS = {'a': 'b'}\n", {}),
    ],
)
def test_a_literal_dictionary_of_texts_at_module_level_is_the_declaration(
    source: str, expected: dict[str, str]
) -> None:
    assert declared(source) == expected


@pytest.mark.parametrize(
    "source",
    [
        "CATALOGUE_TESTS = {'words': ''}\n",
        "CATALOGUE_TESTS = {'words': '   '}\n",
        "CATALOGUE_TESTS = {'': 'tests/test_a.py::test_x'}\n",
        "CATALOGUE_TESTS = {'words': 1}\n",
        "CATALOGUE_TESTS = {1: 'tests/test_a.py::test_x'}\n",
        "CATALOGUE_TESTS = ['tests/test_a.py::test_x']\n",
        "CATALOGUE_TESTS = {'words': TEST}\n",
    ],
)
def test_any_other_value_is_no_declaration(source: str) -> None:
    assert declared(source) is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("tests/tools/test_a.py::test_x", ("tests/tools/test_a.py", "test_x")),
        ("tests/tools/test_a.py::Catalogue.test_x", ("tests/tools/test_a.py", "Catalogue.test_x")),
        ("skills/a b/scripts/test_a.py::test_x", ("skills/a b/scripts/test_a.py", "test_x")),
    ],
)
def test_a_reference_is_a_suite_path_and_a_test_s_qualified_name(value: str, expected: tuple[str, str]) -> None:
    assert catalogue_tests.reference(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "tests/tools/test_a.py",
        "test_x",
        "::test_x",
        "tests/tools/test_a.py::",
        "tests/tools/test_a.py::test_x::test_y",
        "tests/tools/test_a.py::A.B.test_x",
        "tests/tools/test_a.py::test_x[case]",
        "tests/tools/test_a.py::1test",
        "/abs/test_a.py::test_x",
        "tests/../test_a.py::test_x",
        "tests\\tools\\test_a.py::test_x",
    ],
)
def test_any_other_reference_is_refused(value: str) -> None:
    assert catalogue_tests.reference(value) is None


SUITE = """
import unittest
import unittest as ut
import builtins
from unittest import IsolatedAsyncioTestCase
from unittest import TestCase as Base
from unittest import case
from unittest.async_case import IsolatedAsyncioTestCase as AsyncCase


def test_function():
    def test_nested():
        pass


async def test_waits():
    pass


def helper():
    pass


class Catalogue(unittest.TestCase):
    def test_method(self):
        pass

    def setUp(self):
        pass

    def helper(self):
        pass

    class Inner:
        def test_inner(self):
            pass


class Aliased(ut.TestCase):
    def test_aliased(self):
        pass


class Imported(Base):
    def test_imported(self):
        pass


class Waits(IsolatedAsyncioTestCase):
    async def test_waits(self):
        pass


class LocalCase(unittest.TestCase):
    def __init__(self, name="runTest"):
        super().__init__(name)


class Inherited(LocalCase):
    def test_inherited(self):
        pass


class Mixed(Catalogue, object):
    def test_mixed(self):
        pass


class TestPlain:
    def test_plain(self):
        pass


class TestObject(object):
    def test_object(self):
        pass


class TestBased(TestPlain):
    def test_based(self):
        pass


class Modular(case.TestCase):
    def test_modular(self):
        pass


class AsyncModular(AsyncCase):
    async def test_async_modular(self):
        pass


class TestBuiltinObject(builtins.object):
    def test_builtin_object(self):
        pass


class TestGrandchild(TestBased):
    def test_grandchild(self):
        pass


class TestAttribute:
    label = "a class attribute"

    def test_label(self):
        pass


class TestInitBased(TestPlain):
    def __init__(self):
        pass

    def test_guard(self):
        pass


class Helper:
    def test_guard(self):
        pass


class TestInit:
    def __init__(self):
        pass

    def test_guard(self):
        pass


class TestNew:
    def __new__(cls):
        return super().__new__(cls)

    def test_guard(self):
        pass


class Constructs:
    def __init__(self):
        pass


class TestInherits(Constructs):
    def test_guard(self):
        pass


class TestCaseInit(unittest.TestCase):
    def __init__(self, name="runTest"):
        super().__init__(name)

    def test_guard(self):
        pass


class TestOff:
    __test__ = False

    def test_guard(self):
        pass


class CaseOff(unittest.TestCase):
    __test__ = False

    def test_guard(self):
        pass


class OffBase:
    __test__ = False


class TestOffBase(OffBase):
    def test_guard(self):
        pass


class CaseThenOff(unittest.TestCase, OffBase):
    def test_guard(self):
        pass


class TestAnnotatedOff:
    __test__: bool = False

    def test_guard(self):
        pass


class Checks:
    __test__ = True

    def test_guard(self):
        pass


class ChecksAnnotated:
    __test__: bool = True

    def test_guard(self):
        pass


class OnBase:
    __test__ = True


class ChecksOnBase(OnBase):
    def test_guard(self):
        pass


class TestOnOverOff(OffBase):
    __test__ = True

    def test_guard(self):
        pass


class ChecksOffOverOn(OnBase):
    __test__ = False

    def test_guard(self):
        pass


class ChecksRebound:
    __test__ = False
    __test__ = True

    def test_guard(self):
        pass


class ChecksOnThenOff(OnBase, OffBase):
    def test_guard(self):
        pass


class ChecksOffThenOn(OffBase, OnBase):
    def test_guard(self):
        pass


class OffRoot:
    __test__ = False


class Through(OffRoot):
    pass


class OnOverRoot(OffRoot):
    __test__ = True


class ChecksDiamond(Through, OnOverRoot):
    def test_guard(self):
        pass


class ChecksOnInit:
    __test__ = True

    def __init__(self):
        pass

    def test_guard(self):
        pass


class CaseOn(unittest.TestCase):
    __test__ = True

    def test_guard(self):
        pass


class ChecksTruthy:
    __test__ = 1

    def test_guard(self):
        pass


class TestTruthy:
    __test__ = 1

    def test_guard(self):
        pass


class CaseTruthy(unittest.TestCase):
    __test__ = 1

    def test_guard(self):
        pass


class TestTruthyInit:
    __test__ = 1

    def __init__(self):
        pass

    def test_guard(self):
        pass


class TestTruthyNew:
    __test__ = "yes"

    def __new__(cls):
        return super().__new__(cls)

    def test_guard(self):
        pass


class TestAnnotatedOnly:
    __test__: bool

    def test_guard(self):
        pass


class ChecksAnnotatedOnly:
    __test__: bool

    def test_guard(self):
        pass


class ChecksMethodFlag:
    def __test__(self):
        pass

    def test_guard(self):
        pass


class TestMethodFlag:
    def __test__(self):
        pass

    def test_guard(self):
        pass


class TestScoped:
    values = [__test__ for __test__ in (False,)]
    pick = staticmethod(lambda: (__test__ := False))

    class Inner:
        __test__ = False

    def helper(self):
        __test__ = False
        return __test__

    def test_guard(self):
        pass


class OddBase:
    for __test__ in (False,):
        pass


class TestOnOdd(OddBase):
    def test_guard(self):
        pass


class TestPlainOverOdd(OddBase):
    __test__ = True

    def test_guard(self):
        pass


test_assigned = test_function
"""

# Each name refusal decides in SUITE, with why it refuses the name, or None when pytest, at its defaults, collects a
# test of that name: the forms tests/validation/test_workarounds.py holds to what pytest itself collects from SUITE.
NO_TEST = catalogue_tests.NO_TEST
UNCOLLECTED = catalogue_tests.UNCOLLECTED
DECIDED: list[tuple[str, str | None]] = [
    ("test_function", None),
    ("test_waits", None),
    ("Catalogue.test_method", None),
    # A unittest.TestCase subclass of any name, through any import of it, or through the suite's own subclass of it,
    # even one that defines __init__.
    ("Aliased.test_aliased", None),
    ("Imported.test_imported", None),
    ("Waits.test_waits", None),
    ("Inherited.test_inherited", None),
    ("Mixed.test_mixed", None),
    ("TestCaseInit.test_guard", None),
    ("Modular.test_modular", None),
    ("AsyncModular.test_async_modular", None),
    # A class whose name starts with `Test` and whose lineage, the suite's own classes, defines no __init__ or __new__.
    ("TestPlain.test_plain", None),
    ("TestObject.test_object", None),
    ("TestBased.test_based", None),
    ("TestBuiltinObject.test_builtin_object", None),
    ("TestGrandchild.test_grandchild", None),
    # A class attribute of another name switches nothing off.
    ("TestAttribute.test_label", None),
    # A class of any name whose __test__ is True, as the class looks it up: the nearest class in the order Python
    # resolves an attribute in that binds it, its own body's last binding of it first, binds it to True, by an
    # assignment or an annotated one, in the class itself or a base, and over a False its own base binds.
    ("Checks.test_guard", None),
    ("ChecksAnnotated.test_guard", None),
    ("ChecksOnBase.test_guard", None),
    ("TestOnOverOff.test_guard", None),
    ("ChecksRebound.test_guard", None),
    ("ChecksOnThenOff.test_guard", None),
    ("ChecksDiamond.test_guard", None),
    ("CaseOn.test_guard", None),
    # An annotation with no value binds nothing, and a binding in a nested scope, a method's body, a nested class, or a
    # comprehension's target, binds nothing on the class.
    ("TestAnnotatedOnly.test_guard", None),
    ("TestScoped.test_guard", None),
    ("TestPlainOverOdd.test_guard", None),
    ("Catalogue", NO_TEST),
    ("test_nested", NO_TEST),
    ("test_function.test_nested", NO_TEST),
    ("Catalogue.Inner.test_inner", NO_TEST),
    ("Catalogue.test_missing", NO_TEST),
    ("test_missing", NO_TEST),
    # A function or method pytest and unittest do not collect as a test, its name not starting with `test`.
    ("helper", NO_TEST),
    ("Catalogue.helper", NO_TEST),
    ("Catalogue.setUp", NO_TEST),
    # A method of a class pytest never collects: a plain class of another name, a `Test` class that defines __init__
    # or __new__ or inherits one, and a class that sets __test__, by an assignment or an annotated one, or inherits it
    # set.
    ("Helper.test_guard", UNCOLLECTED),
    ("TestInit.test_guard", UNCOLLECTED),
    ("TestNew.test_guard", UNCOLLECTED),
    ("TestInherits.test_guard", UNCOLLECTED),
    ("TestInitBased.test_guard", UNCOLLECTED),
    ("TestOff.test_guard", UNCOLLECTED),
    ("CaseOff.test_guard", UNCOLLECTED),
    ("TestOffBase.test_guard", UNCOLLECTED),
    ("TestAnnotatedOff.test_guard", UNCOLLECTED),
    # A TestCase whose later base sets __test__: every base is read, not only those before the TestCase.
    ("CaseThenOff.test_guard", UNCOLLECTED),
    # A __test__ of True that a nearer class binds to False, or that a class with __init__ binds, and one bound to a
    # value other than True, which pytest reads as no __test__ of True.
    ("ChecksOffOverOn.test_guard", UNCOLLECTED),
    ("ChecksOffThenOn.test_guard", UNCOLLECTED),
    ("ChecksOnInit.test_guard", UNCOLLECTED),
    ("ChecksTruthy.test_guard", UNCOLLECTED),
    # A `Test` class that binds __test__ to a value other than True and defines __init__ or __new__, which pytest
    # never collects whatever __test__ holds.
    ("TestTruthyInit.test_guard", UNCOLLECTED),
    ("TestTruthyNew.test_guard", UNCOLLECTED),
    # A class of another name with no __test__ of True: an annotation with no value, and a method named __test__.
    ("ChecksAnnotatedOnly.test_guard", UNCOLLECTED),
    ("ChecksMethodFlag.test_guard", UNCOLLECTED),
    # A base that binds __test__ by a loop, nearest to a class that binds none.
    ("TestOnOdd.test_guard", catalogue_tests.UNSETTLED),
]
# The tests pytest collects from SUITE that refusal refuses, which a reference cannot name, each with why: one bound
# by assignment, and a method a class inherits, since the method is read in the class's own body alone; and a method of
# a `Test` class that binds __test__ to a true value other than True, a method included, which pytest reads as no
# __test__ of True and collects by its name.
STRICTER_REFUSALS = {
    "test_assigned": NO_TEST,
    "Mixed.test_method": NO_TEST,
    "TestBased.test_plain": NO_TEST,
    "TestGrandchild.test_based": NO_TEST,
    "TestGrandchild.test_plain": NO_TEST,
    "TestTruthy.test_guard": catalogue_tests.UNJUDGED,
    "TestMethodFlag.test_guard": catalogue_tests.UNJUDGED,
    "CaseTruthy.test_guard": catalogue_tests.UNJUDGED,
}
STRICTER = list(STRICTER_REFUSALS)

# The classes whose collection the suite alone cannot settle, which refusal refuses as UNSETTLED though pytest may
# collect them: a base imported from another module, a base the suite defines only later, a metaclass, and a decorator.
UNSETTLED_SUITE = """
import unittest

from support import SupportCase


class Elsewhere(SupportCase):
    def test_guard(self):
        pass


class TestElsewhere(SupportCase):
    def test_guard(self):
        pass


class TestLater(Afterwards):
    def test_guard(self):
        pass


class Afterwards(unittest.TestCase):
    pass


class TestMeta(metaclass=type):
    def test_guard(self):
        pass


def decorate(cls):
    return cls


@decorate
class TestDecorated:
    def test_guard(self):
        pass


class TestOnElsewhere(TestElsewhere):
    def test_guard(self):
        pass


class TestOnMeta(TestMeta):
    def test_guard(self):
        pass


import support


class TestOnAttribute(support.SupportCase):
    def test_guard(self):
        pass


class CaseThenElsewhere(unittest.TestCase, SupportCase):
    def test_guard(self):
        pass


class TestSelf(TestSelf):
    def test_guard(self):
        pass


class TestAugmented:
    __test__ = True
    __test__ &= False

    def test_guard(self):
        pass


class TestDeleted:
    __test__ = True
    del __test__

    def test_guard(self):
        pass


class TestWalrus:
    (__test__ := False)

    def test_guard(self):
        pass


class TestLooped:
    for __test__ in (False,):
        pass

    def test_guard(self):
        pass


class TestWith:
    with contextlib.nullcontext(False) as __test__:
        pass

    def test_guard(self):
        pass


class TestTried:
    try:
        __test__ = False
    except ValueError:
        pass

    def test_guard(self):
        pass


class TestCaught:
    try:
        pass
    except ValueError as __test__:
        pass

    def test_guard(self):
        pass


class TestBranched:
    if True:
        __test__ = False

    def test_guard(self):
        pass


class TestMatched:
    match False:
        case __test__:
            pass

    def test_guard(self):
        pass


class TestImported:
    import os as __test__

    def test_guard(self):
        pass


class TestNestedFlag:
    class __test__:
        pass

    def test_guard(self):
        pass


class TestUnpacked:
    __test__, other = False, 1

    def test_guard(self):
        pass


class TestPlainThenOdd:
    __test__ = True
    if True:
        __test__ = False

    def test_guard(self):
        pass


class TestDeclaredGlobal:
    global __test__

    def test_guard(self):
        pass


class TestStarred:
    match [False]:
        case [*__test__]:
            pass

    def test_guard(self):
        pass


class TestMappingRest:
    match {}:
        case {**__test__}:
            pass

    def test_guard(self):
        pass
"""
UNSETTLED = [
    "Elsewhere.test_guard",
    "TestElsewhere.test_guard",
    "TestLater.test_guard",
    "TestMeta.test_guard",
    "TestDecorated.test_guard",
    # A class whose base is the suite's own, but whose base's lineage the suite does not settle.
    "TestOnElsewhere.test_guard",
    "TestOnMeta.test_guard",
    # A base named by an attribute of an imported module, a TestCase with a later base the suite does not settle, and a
    # class named as its own base, which ends the walk rather than looping.
    "TestOnAttribute.test_guard",
    "CaseThenElsewhere.test_guard",
    "TestSelf.test_guard",
    # A class whose body binds __test__ in a form other than a plain assignment, an annotated one with a value, or a
    # method at the top of its body, whatever value the form gives it, beside a plain binding or alone.
    "TestAugmented.test_guard",
    "TestDeleted.test_guard",
    "TestWalrus.test_guard",
    "TestLooped.test_guard",
    "TestWith.test_guard",
    "TestTried.test_guard",
    "TestCaught.test_guard",
    "TestBranched.test_guard",
    "TestMatched.test_guard",
    "TestImported.test_guard",
    "TestNestedFlag.test_guard",
    "TestUnpacked.test_guard",
    "TestPlainThenOdd.test_guard",
    "TestDeclaredGlobal.test_guard",
    "TestStarred.test_guard",
    "TestMappingRest.test_guard",
]
# Classes whose bases Python can put in no order, so it refuses to define them and pytest collects nothing from the
# suite: a base listed before its own subclass, and a class whose base is such a class. pytest cannot read this suite,
# so it is no part of SUITE.
UNORDERED_SUITE = """
class Base:
    pass


class Derived(Base):
    pass


class TestUnordered(Base, Derived):
    def test_guard(self):
        pass


class TestOnUnordered(TestUnordered):
    def test_guard(self):
        pass
"""


@pytest.mark.parametrize("name", ["TestUnordered.test_guard", "TestOnUnordered.test_guard"])
def test_a_method_of_a_class_python_can_put_in_no_order_is_refused(name: str) -> None:
    assert catalogue_tests.refusal(python_reader.parse(UNORDERED_SUITE), name) == catalogue_tests.UNCOLLECTED


def test_a_class_python_can_put_in_no_order_is_refused_by_python_itself() -> None:
    with pytest.raises(TypeError, match=r"\(MRO\)"):
        exec(UNORDERED_SUITE, {})  # noqa: S102 - the fixture's own source, to show Python refuses its classes


@pytest.mark.parametrize(("name", "expected"), DECIDED)
def test_a_suite_defines_a_test_pytest_collects(name: str, expected: str | None) -> None:
    assert catalogue_tests.refusal(python_reader.parse(SUITE), name) == expected


@pytest.mark.parametrize("name", UNSETTLED)
def test_a_method_of_a_class_the_suite_alone_does_not_settle_is_refused(name: str) -> None:
    assert catalogue_tests.refusal(python_reader.parse(UNSETTLED_SUITE), name) == catalogue_tests.UNSETTLED


@pytest.mark.parametrize(("name", "refused"), STRICTER_REFUSALS.items())
def test_a_test_bound_by_assignment_inherited_or_switched_on_by_another_true_value_is_refused(
    name: str, refused: str
) -> None:
    assert catalogue_tests.refusal(python_reader.parse(SUITE), name) == refused


def test_a_class_is_refused_as_its_methods_are_and_a_class_the_suite_does_not_define_is_no_test() -> None:
    # class_refusal answers for a class what refusal answers for each method its body defines, past whether the
    # method is a test, so a reader of every test a class holds, inherited ones included, decides the class here.
    cases = [
        *((SUITE, name, expected) for name, expected in DECIDED),
        *((SUITE, name, refused) for name, refused in STRICTER_REFUSALS.items()),
        *((UNSETTLED_SUITE, name, catalogue_tests.UNSETTLED) for name in UNSETTLED),
        *((UNORDERED_SUITE, name, catalogue_tests.UNCOLLECTED) for name in ("TestUnordered.test_guard",)),
    ]
    held = [(source, name, expected) for source, name, expected in cases if "." in name and expected != NO_TEST]
    assert held
    for source, name, expected in held:
        owner = name.rpartition(".")[0]
        assert catalogue_tests.class_refusal(python_reader.parse(source), owner) == expected, name
    assert catalogue_tests.class_refusal(python_reader.parse(SUITE), "Gone") == catalogue_tests.NO_TEST
    for source in (SUITE, UNSETTLED_SUITE, UNORDERED_SUITE):
        tree = python_reader.parse(source)
        defined = {node.name for node in tree.body if isinstance(node, ast.ClassDef)}
        assert catalogue_tests.class_refusals(tree) == {
            name: catalogue_tests.class_refusal(tree, name) for name in defined
        }


# A suite that defines a class of one name twice: Python binds the name to the later class, so pytest collects that one
# alone, with its own methods.
REDEFINED_SUITE = """
import unittest


class Plain(unittest.TestCase):
    def test_first(self):
        pass


class Plain:
    def test_second(self):
        pass


class Case:
    def test_first(self):
        pass


class Case(unittest.TestCase):
    def test_second(self):
        pass
"""


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Plain.test_first", catalogue_tests.NO_TEST),
        ("Plain.test_second", catalogue_tests.UNCOLLECTED),
        ("Case.test_first", catalogue_tests.NO_TEST),
        ("Case.test_second", None),
    ],
)
def test_a_class_defined_twice_is_read_as_its_later_definition_alone(name: str, expected: str | None) -> None:
    assert catalogue_tests.refusal(python_reader.parse(REDEFINED_SUITE), name) == expected


def test_each_refusal_names_its_cause() -> None:
    assert catalogue_tests.NO_TEST == "defines no test of that name"
    assert catalogue_tests.UNCOLLECTED == (
        "defines it in a class pytest does not collect, whose lineage binds __test__ nearest to False, or which is no "
        "unittest TestCase and either has a name not starting with `Test` and no __test__ of True or a lineage that "
        "defines __init__ or __new__, or whose bases Python can put in no order"
    )
    # pytest collects a `Test` class or a TestCase whose __test__ is any true value, so a refusal of one bound to
    # another value says it is refused unjudged, never that pytest does not collect it.
    assert catalogue_tests.UNJUDGED == (
        "defines it in a class pytest collects by its name or as a unittest TestCase when its __test__ is true, whose "
        "lineage binds __test__ nearest to a value other than the literal True or False, which is refused unjudged"
    )
    assert catalogue_tests.UNSETTLED == (
        "defines it in a class whose collection the suite alone does not settle, through a base imported from another "
        "module or defined later in the suite, a metaclass or another class keyword, a decorator, or a binding of "
        "__test__ other than a plain assignment, an annotated one with a value, or a method at the top of the class's "
        "body"
    )
