r"""The folded range policy: in a pattern that ignores case, a range of ASCII letters is read in ASCII.

Four letters outside ASCII fold to one inside it: U+017F to `s`, U+212A to `k`, and U+0131 and U+0130 to `i`. So under
`re.IGNORECASE` without `re.ASCII`, `[a-z]` takes them too, and a boundary, a name, or a host reads a letter the
program it stands for does not. In each non-test module ruff formats outside `tests/fixtures`, the policy reads the
pattern each `re` call is given, through `ast`, and refuses a class holding a range that covers an ASCII letter,
whatever the range's ends are, when it takes one of the four, or negated misses one, only because it ignores case. A
class read in ASCII, by `re.ASCII` or in a `(?a:...)` group, one whose case counts, one whose range covers no `i`,
`k`, or `s`, and one that takes the letter anyway, as `[\wa-z]` does, pass. A scope that must take them states why in
a module-level FOLDED_RANGE_ALLOWED = {scope: reason}, and an entry that sanctions nothing is reported.

A part of a pattern the policy cannot tell, such as a name imported from another module, reads as an empty group, and
the rest is still judged, a value beside it in an f-string, a `%` format, or a `.format` call included. A pattern `re`
refuses as so read is reported, and flags it cannot tell count as ignoring case. Its stated limits, each a passing row
of the fixture suite: a range in a part it cannot tell; a letter written outside a range, as in `github` or `[sz]`;
and a pattern of bytes, which folds no letter outside ASCII. PowerShell and Bash are not read.

Which flags hold at a class is known only from the parsed pattern, which the standard library gives through
`re._parser` alone, a private module. A Python release that moves it, or changes what it gives, fails the policy with a
message that names it: before each run the policy reads patterns whose answers it knows, and an item it has no name for
is refused.
"""

from __future__ import annotations

import ast
import importlib
import platform
import re
import string
import unittest
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from duplication import PATTERN_CALLS, StaticWalk, _bound_text, _flags, _static_text
from language_readers import FIXTURES
from memoized_walk import MemoizedWalk
from python_checks import formatted_modules, sanctioned_problems
from validation_support import (
    REPOSITORY_ROOT,
    CallableResolver,
    call_argument,
    python_trees,
    repository_files,
    scope_problems,
    scoped_nodes,
    under,
)

INDIRECTION_ALLOWED = {
    "breaks_rule": "loads the standard library's `re._parser`, which has no type stub, by its literal name, and "
    "reports a Python release without it as a problem rather than failing every policy's import",
}
ALLOWANCE = "FOLDED_RANGE_ALLOWED"
FOLDED_LETTERS = "\u017f\u212a\u0131\u0130"
# What stands in a pattern for a part the policy cannot tell: a group, so a quantifier after it still has an item.
UNTOLD = "(?:)"
# A field of a `%` format: `%`, a mapping's key, flags, a width, a precision, and the conversion.
PERCENT_FIELD = re.compile(r"%(?:\([^)]*\))?[-#0 +]*[0-9*]*(?:\.[0-9*]*)?(.)", re.DOTALL)
# A field of a `str.format` template, by its value's name or place, or a brace it writes doubled.
FORMAT_FIELD = re.compile(r"\{\{|\}\}|\{(?P<name>\w*)(?:[^{}]|\{[^{}]*\})*\}")
# Where each function of `re` takes its flags.
FLAGS_POSITION = {
    "re.compile": 1,
    "re.match": 2,
    "re.fullmatch": 2,
    "re.search": 2,
    "re.findall": 2,
    "re.finditer": 2,
    "re.split": 3,
    "re.sub": 4,
    "re.subn": 4,
}
PRIVATE_READER = "re._parser"
# The parsed pattern's items that hold no other, by name, a class apart.
LEAVES = frozenset({"LITERAL", "NOT_LITERAL", "ANY", "AT", "CATEGORY", "GROUPREF", "FAILURE"})
# The categories a class may hold, by name, as a pattern writes each.
CATEGORIES = {
    "CATEGORY_DIGIT": r"\d",
    "CATEGORY_NOT_DIGIT": r"\D",
    "CATEGORY_SPACE": r"\s",
    "CATEGORY_NOT_SPACE": r"\S",
    "CATEGORY_WORD": r"\w",
    "CATEGORY_NOT_WORD": r"\W",
}
# Patterns read before each run, with whether each breaks the rule: a reader that answers another way has changed.
KNOWN = {
    "[a-z]": True,
    "x|(?:y(?=[A-Z]))*": True,
    "(?a:[a-z])": False,
    "(?-i:[A-Za-z])": False,
    r"[\wa-z]": False,
    "[a-f0-9]": False,
}
REFUSAL = (
    "gives re a class with a range of ASCII letters that ignores case, so U+017F, U+212A, U+0131, and U+0130 are "
    "judged as the letters they fold to; read the class in ASCII with (?a:...), spell both cases in (?-i:...), pass "
    rf"re.ASCII, or take any letter with [^\W\d], or state why in {ALLOWANCE}"
)


class PrivateReaderChanged(Exception):
    """`re._parser` is gone, or gives something the policy does not know."""

    def __init__(self, change: str) -> None:
        super().__init__(
            f"Python {platform.python_version()}: {PRIVATE_READER}, a private module of the standard library this "
            f"policy reads patterns with, {change}; bring tests/validation/folded_ranges.py up to it"
        )


def classes(items: Iterable[tuple[Any, Any]], flags: int) -> Iterator[tuple[list[tuple[Any, Any]], int]]:
    """Each class among a parsed pattern's items, as its own items, with the flags that hold there."""
    for form, value in items:
        match str(form):
            case "IN":
                yield value, flags
            case "SUBPATTERN":
                _, added, removed, inner = value
                kept = flags & ~(re.ASCII | re.UNICODE) if added & (re.ASCII | re.UNICODE) else flags
                yield from classes(inner, (kept | added) & ~removed)
            case "MAX_REPEAT" | "MIN_REPEAT" | "POSSESSIVE_REPEAT":
                yield from classes(value[2], flags)
            case "ASSERT" | "ASSERT_NOT":
                yield from classes(value[1], flags)
            case "ATOMIC_GROUP":
                yield from classes(value, flags)
            case "BRANCH":
                for branch in value[1]:
                    yield from classes(branch, flags)
            case "GROUPREF_EXISTS":
                for branch in value[1:]:
                    yield from classes(branch or (), flags)
            case name:
                if name not in LEAVES:
                    raise PrivateReaderChanged(f"gives an item the policy does not know, {name}")


def class_text(members: list[tuple[Any, Any]]) -> str:
    """A class as a pattern writes it, from its parsed items."""

    def member(form: str, value: Any) -> str:
        if form == "NEGATE":
            return "^"
        if form == "LITERAL":
            return f"\\U{value:08x}"
        if form == "RANGE":
            return f"\\U{value[0]:08x}-\\U{value[1]:08x}"
        if form == "CATEGORY" and str(value) in CATEGORIES:
            return CATEGORIES[str(value)]
        raise PrivateReaderChanged(f"gives a class an item the policy does not know, {form} {value}")

    return f"[{''.join(member(str(form), value) for form, value in members)}]"


def holds_letter_range(members: list[tuple[Any, Any]]) -> bool:
    """Whether a class holds a range that covers an ASCII letter, whatever its ends are."""
    return any(
        value[0] <= ord(letter) <= value[1]
        for form, value in members
        if str(form) == "RANGE"
        for letter in string.ascii_letters
    )


def takes_folded_letter(members: list[tuple[Any, Any]], flags: int) -> bool:
    """Whether a class, under the flags that hold at it, judges one of FOLDED_LETTERS as it does only because it
    ignores case."""
    if not flags & re.IGNORECASE or flags & re.ASCII:
        return False
    text = class_text(members)
    folding, exact = re.compile(text, re.IGNORECASE), re.compile(text)
    return any(bool(folding.match(letter)) != bool(exact.match(letter)) for letter in FOLDED_LETTERS)


def breaks_rule(pattern: str, flags: int) -> bool:
    """Whether a pattern compiled with `flags` holds a range of ASCII letters that also takes a letter folding to one.
    Raises re.error for a pattern `re` refuses."""
    re.compile(pattern, flags)
    try:
        parsed = importlib.import_module("re._parser").parse(pattern, flags)
        return any(
            takes_folded_letter(members, held) and holds_letter_range(members)
            for members, held in classes(parsed.data, flags | parsed.state.flags)
        )
    except (ImportError, AttributeError, TypeError, ValueError, LookupError) as error:
        raise PrivateReaderChanged(f"cannot be read as the policy reads it: {error}") from error


def check_reader() -> None:
    """Raise PrivateReaderChanged unless the reader answers each of KNOWN as it is known to."""
    for pattern, expected in KNOWN.items():
        if breaks_rule(pattern, re.IGNORECASE) != expected:
            raise PrivateReaderChanged(f"no longer reads {pattern} as it did")


def percent_text(template: str, values: list[str]) -> str:
    """A `%` format's text, each field given its value's text whatever its conversion, and UNTOLD where it has none."""
    left = iter(values)
    return PERCENT_FIELD.sub(lambda field: "%" if field[1] == "%" else next(left, UNTOLD), template)


def format_text(template: str, values: list[str], named: dict[str | None, str]) -> str:
    """A `str.format` template's text, each field given its value's text whatever its specification, and UNTOLD where
    it has none."""
    left = iter(values)
    given = {str(place): text for place, text in enumerate(values)} | named

    def value(field: re.Match[str]) -> str:
        name = field["name"]
        if name is None:
            return field[0][0]  # a doubled brace
        return given.get(name, UNTOLD) if name else next(left, UNTOLD)

    return FORMAT_FIELD.sub(value, template)


def pattern_text(node: ast.expr, resolver: CallableResolver) -> str:
    """The text of the pattern an expression gives, UNTOLD standing for each part the policy cannot tell."""

    def read(part: ast.expr, walk: StaticWalk) -> str:
        text = _static_text(part, resolver)
        if text is not None:
            return text
        if isinstance(part, ast.JoinedStr):
            return "".join(read(value, walk) for value in part.values)
        if isinstance(part, ast.FormattedValue):
            return read(part.value, walk)
        if isinstance(part, ast.BinOp) and isinstance(part.op, ast.Add):
            return read(part.left, walk) + read(part.right, walk)
        if isinstance(part, ast.Name):
            return _bound_text(part, resolver, walk) or UNTOLD
        match part:
            case ast.BinOp(left=template, op=ast.Mod(), right=given):
                values = given.elts if isinstance(given, ast.Tuple) else [given]
                return percent_text(read(template, walk), [read(value, walk) for value in values])
            case ast.Call(func=ast.Attribute(value=template, attr="format"), args=values, keywords=keywords):
                named = {keyword.arg: read(keyword.value, walk) for keyword in keywords}
                return format_text(read(template, walk), [read(value, walk) for value in values], named)
            case ast.Call(func=ast.Attribute(value=ast.Constant(value=str(between)), attr="join"), args=[joined]) if (
                isinstance(joined, (ast.Tuple, ast.List))
            ):
                return between.join(read(value, walk) for value in joined.elts)
        return UNTOLD

    return read(node, MemoizedWalk(read, UNTOLD))


def module_findings(tree: ast.Module) -> list[tuple[int, str, str]]:
    """Each pattern a module gives `re` that breaks the rule, or that `re` refuses as the policy read it, as its line,
    its scope, and its refusal."""
    resolver = CallableResolver(tree)
    found: list[tuple[int, str, str]] = []
    for node, scope in scoped_nodes(tree.body):
        function = resolver.name(node.func) if isinstance(node, ast.Call) else ""
        if not isinstance(node, ast.Call) or function not in PATTERN_CALLS:
            continue
        pattern = call_argument(node, 0, "pattern")
        if pattern is None or (isinstance(pattern, ast.Constant) and isinstance(pattern.value, bytes)):
            continue
        given = _flags(call_argument(node, FLAGS_POSITION[function], "flags"), resolver)
        text = pattern_text(pattern, resolver)
        try:
            broken = breaks_rule(text, given if isinstance(given, int) else re.IGNORECASE)
        except re.error as error:
            refusal = f"gives re a pattern the policy cannot read, {text!r}: {error}; state why in {ALLOWANCE}"
            found.append((node.lineno, scope, f"{scope} {refusal}"))
            continue
        if broken:
            found.append((node.lineno, scope, f"{scope} {REFUSAL}"))
    return found


def read_modules(root: Path, files: list[Path]) -> list[Path]:
    """The Python the policy reads: each non-test module ruff formats, the fixture trees left out."""
    return [root / name for name in sorted(formatted_modules(root, files)) if not under(name, (FIXTURES,))]


def unread_python(root: Path, files: list[Path]) -> list[str]:
    """Each non-test module ruff formats that the policy neither reads nor leaves out with a reason."""
    read = [path.relative_to(root).as_posix() for path in read_modules(root, files)]
    omitted = {FIXTURES: "review inputs, not this code"}
    return scope_problems("the folded range policy", formatted_modules(root, files), read, omitted)


def folded_range_problems(root: Path, files: list[Path]) -> list[str]:
    """Each pattern that breaks the rule, by its line, unless its scope's FOLDED_RANGE_ALLOWED entry states why; each
    entry that sanctions nothing; or, alone, that no file was read or that the private reader has changed."""
    read = read_modules(root, files)
    if not read:
        return ["no Python file was read, so the folded range policy could not judge anything"]
    problems: list[str] = []
    try:
        check_reader()
        for _, name, tree in python_trees(read, root, problems):
            problems += sanctioned_problems(name, tree, ALLOWANCE, module_findings(tree))
    except PrivateReaderChanged as error:
        return [str(error)]
    return problems


class FoldedRangePolicies(unittest.TestCase):
    def test_a_range_of_ascii_letters_that_ignores_case_is_read_in_ascii(self) -> None:
        self.assertEqual([], folded_range_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_the_folded_range_policy_reads_every_module_its_rule_speaks_of(self) -> None:
        self.assertEqual([], unread_python(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))
