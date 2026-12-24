"""Python's command line as its interpreter reads it, for the policies that read a command starting it.

suite_discovery reads where a command that starts a repository script names the script past the interpreter's options,
and skill_scripts reads the module a command starts with -m, so a checker started as `-mruff` or `-Im ruff` is held to
its runner as `-m ruff` is.
"""

from __future__ import annotations

from collections.abc import Sequence

# The interpreter's command-line options, as Python's documentation of its command line lists them: those that take
# the next argument as their value, -W and -X also written with the value joined, as -Wdefault; -m and -c, which end
# the options with a module or a program text; and the flags, the short ones also combined behind one dash, as -IB.
INTERPRETER_VALUE_OPTIONS = frozenset({"-W", "-X", "--check-hash-based-pycs"})
INTERPRETER_JOINED_VALUES = ("-W", "-X")
INTERPRETER_PROGRAMS = ("-m", "-c")
INTERPRETER_SHORT_FLAGS = frozenset("bBdEhiIOPqRsSuvVx")
INTERPRETER_LONG_FLAGS = frozenset({"--help", "--help-env", "--help-xoptions", "--help-all", "--version"})
MODULE_OPTION = "m"


def interpreter_flag(option: str) -> bool:
    """Whether an interpreter option takes no separate value: a long flag, -W or -X with its value joined, or short
    flags behind one dash."""
    if option in INTERPRETER_LONG_FLAGS or (option[:2] in INTERPRETER_JOINED_VALUES and len(option) > 2):
        return True
    return len(option) > 1 and not option.startswith("--") and set(option[1:]) <= INTERPRETER_SHORT_FLAGS


def started_modules(words: Sequence[str | None]) -> set[str]:
    """Each module a command's words may start with -m, as the interpreter reads one: -m after any short flags behind
    the same dash, as -Im, with its module joined, as -mruff, or as the next word. Every word is read, wherever it
    stands, so a word after a script's own options is read as one too, which fails closed."""
    modules: set[str] = set()
    for index, word in enumerate(words):
        if word is None or not word.startswith("-") or word.startswith("--"):
            continue
        letters = word[1:]
        position = next((place for place, letter in enumerate(letters) if letter not in INTERPRETER_SHORT_FLAGS), None)
        if position is None or letters[position] != MODULE_OPTION:
            continue
        module = letters[position + 1 :] or next(iter(words[index + 1 : index + 2]), None)
        if module:
            modules.add(module)
    return modules


def started_packages(words: Sequence[str | None]) -> set[str]:
    """The top package of each module started_modules reads, the package Python imports first, so `-m pytest.__main__`
    starts pytest and `-m mypy.dmypy` mypy: the one reading by which a policy names what a -m starts."""
    return {module.split(".")[0] for module in started_modules(words)}
