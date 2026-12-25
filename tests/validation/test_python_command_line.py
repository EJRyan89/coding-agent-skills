"""Fixture tests for tests/validation/python_command_line.py.

Its catalogue is pinned to Python's documented command line, and its reading of -m to the interpreter's.
"""

from __future__ import annotations

import pytest
import python_command_line


def test_the_catalogue_is_python_s_documented_command_line() -> None:
    # Python's command-line documentation: -c, -m, -W, -X, and --check-hash-based-pycs take a separate value, -W and -X
    # also one joined, and these short and long options are flags.
    assert frozenset({"-W", "-X", "--check-hash-based-pycs"}) == python_command_line.INTERPRETER_VALUE_OPTIONS
    assert python_command_line.INTERPRETER_JOINED_VALUES == ("-W", "-X")
    assert python_command_line.INTERPRETER_PROGRAMS == ("-m", "-c")
    assert frozenset("bBdEhiIOPqRsSuvVx") == python_command_line.INTERPRETER_SHORT_FLAGS
    assert (
        frozenset({"--help", "--help-env", "--help-xoptions", "--help-all", "--version"})
        == python_command_line.INTERPRETER_LONG_FLAGS
    )


@pytest.mark.parametrize(
    ("option", "flag"),
    [
        ("-IB", True),
        ("-OO", True),
        ("-Wdefault", True),
        ("-Xdev", True),
        ("--version", True),
        ("-W", False),
        ("-m", False),
        ("-Im", False),
        ("--check-hash-based-pycs", False),
        ("-", False),
    ],
)
def test_an_option_is_a_flag_when_it_takes_no_separate_value(option: str, flag: bool) -> None:
    assert python_command_line.interpreter_flag(option) is flag


@pytest.mark.parametrize(
    ("words", "modules"),
    [
        pytest.param(["python", "-m", "ruff", "check"], {"ruff"}, id="-m module"),
        pytest.param(["python", "-mruff", "check"], {"ruff"}, id="-m joined"),
        pytest.param(["python", "-Im", "ruff"], {"ruff"}, id="-m after a flag"),
        pytest.param(["python", "-IBmmypy.dmypy"], {"mypy.dmypy"}, id="-m after flags, joined"),
        pytest.param(["python", "-W", "mypy", "x.py"], set(), id="-W takes the next word"),
        pytest.param(["python", "-Wmruff", "x.py"], set(), id="-W takes its value joined"),
        pytest.param(["python", "-Ic", "import ruff"], set(), id="-c ends the options"),
        pytest.param(["git", "commit", "-am", "ruff"], set(), id="a letter Python lacks"),
        pytest.param(["python", "-m", None], set(), id="a module known only at run time"),
        pytest.param(["python", "-m"], set(), id="-m last"),
        pytest.param(["python", "--m", "ruff"], set(), id="a long option"),
        pytest.param([None, "-m", "ruff"], {"ruff"}, id="any program's words"),
    ],
)
def test_started_modules_reads_m_as_the_interpreter_does(words: list[str | None], modules: set[str]) -> None:
    assert python_command_line.started_modules(words) == modules


@pytest.mark.parametrize(
    ("words", "packages"),
    [
        pytest.param(["python", "-m", "pytest.__main__"], {"pytest"}, id="a submodule's package"),
        pytest.param(["python", "-mmypy.dmypy"], {"mypy"}, id="a joined submodule's package"),
        pytest.param(["python", "-m", "pytest"], {"pytest"}, id="a package"),
        pytest.param(["python", "-m", "pytest_cov"], {"pytest_cov"}, id="a package of its own"),
        pytest.param(["python", "-m", None], set(), id="a module known only at run time"),
    ],
)
def test_started_packages_reads_each_module_by_its_top_package(words: list[str | None], packages: set[str]) -> None:
    assert python_command_line.started_packages(words) == packages


@pytest.mark.parametrize(
    ("words", "operand"),
    [
        pytest.param(["python", "-mpip", "install"], 2, id="joined to -m"),
        pytest.param(["python", "-Impip", "install"], 2, id="joined behind a flag"),
        pytest.param(["python", "-m", "pip", "install"], 3, id="the next word"),
        pytest.param(["python", "-Im", "pip", "install"], 3, id="the next word behind a flag"),
        pytest.param(["python", "-m", "pip.__main__", "install"], 3, id="a submodule of the package"),
        pytest.param(["python", "-mpip.__main__"], 2, id="a joined submodule, with no operand"),
        pytest.param(["python", "-m", "pip_tools", "x"], None, id="another package"),
        pytest.param(["python", "-m", None, "install"], None, id="a module known only at run time"),
        pytest.param(["python", "-W", "-mpip", "x.py"], 3, id="a word read wherever it stands, failing closed"),
        pytest.param(["pip", "install"], None, id="the program, not -m"),
    ],
)
def test_started_operands_finds_where_a_package_started_with_m_reads_its_own(
    words: list[str | None], operand: int | None
) -> None:
    assert python_command_line.started_operands(words, "pip") == operand
