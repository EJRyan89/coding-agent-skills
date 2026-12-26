"""The backtracking shapes of a regular expression, read from its parsed form, and the check of the modules whose
scaling tests guard against backtracking inside one `re` call.

A scaling test cannot see a pattern's backtracking: `test_steps_in_proportion`'s counter counts one step for a call
into `re`, and `test_text_reading`'s probe counts what a search covers, not what it tries. So the modules whose
defects took one of these shapes have their patterns read here instead, by `shapes`:

- ADJACENT: two unbounded repeats of one character each whose classes share a character, with only items between them
  that are optional or can match it too, and something after them that can fail, as closing_references' separator once
  was, `[* \\t]*:?[* \\t]*`: a run of shared characters can be split between them in as many ways as it is long, each
  tried when what follows fails.
- LOOP: an unbounded repeat whose body can end in one such repeat and start in another sharing a character, as the
  container markers once were, `(?:[ \\t]*>[ \\t]*)*`: a run can be split between turns in exponentially many ways.
- LEAD: a searched pattern that can start again inside a run it reads: each item it must match before an unbounded
  repeat of one character can match the repeat's characters, as in versions' pattern once,
  `[0-9]+(?:\\.[0-9]+){1,2}`, or a wiki link's, `\\[\\[([^\\]]+)\\]\\]`, and no lookbehind or word boundary refuses a
  start there: the search reads the rest of the run from each place in it. A run a lookahead reads, or one that keeps
  what it read, counts too.
- UNKNOWN: a form `shapes` does not reason about, which must be listed as known with a reason rather than passed: a
  conditional group; a back reference inside a repeat; and an alternation inside a repeat whose branches can start
  with the same character, or one of which can match nothing, as in `(a|aa)*b`, where a run can be split between
  branches in exponentially many ways.

A class is read over `ALPHABET`, the first blocks of Unicode and one character past them for each kind a category tells
apart. A class that can match some of a kind past the blocks holds that character, and a lookbehind refuses it only when
it refuses the whole kind: the approximation can only flag a pattern, never clear one.

`shapes` reads a pattern through `re._parser`, a private module of the standard library whose name has held since
Python 3.11; if a release moves it, this suite fails on its import rather than passing.

`assert_known_shapes` reads the modules it is given: every pattern one holds, as an attribute or inside its dicts,
lists, and tuples, and every pattern its functions pass to `re`, found through `ast`, as a literal, a module-level
string, or an f-string of those. A pattern passed in any other form is unknown, as is one whose call passes flags in any
form but `re` flags joined by `|`. Each is judged as its module uses it: by LEAD only when it is searched, and to its
text's end when it is given to `fullmatch`. Limits: a pattern of a module no suite gives it is not read, and a pattern
another module searches is judged by its own module's use alone.
"""

from __future__ import annotations

import ast
import functools
import importlib
import inspect
import re
import sys
import types
from collections.abc import Iterable, Iterator, Mapping, Sequence
from itertools import product
from typing import Any

import analyzer_config
import bash_syntax
import closing_references
import command_wrappers
import forms_considered
import frontmatter
import hidden_comments
import link_destinations
import link_targets
import markdown_sections
import pytest
import text_lines
import versions
from test_text_reading import RE_READERS

# The standard library's own reader of a pattern's parsed form, which typeshed does not describe: imported by name, so
# what it holds is read as Any.
parser = importlib.import_module("re._parser")
constants = importlib.import_module("re._constants")
# The characters a class is tried on: the first few blocks of Unicode, and past them one character for each kind a
# category tells apart: a space, a digit, a letter, and any other.
LAST_READ = 0x24F
PAST = ("\u2003", "\uff10", "\u4e00", "\U0001f600")
LETTER_PAST = "\u4e00"
ALPHABET = frozenset(chr(code) for code in range(LAST_READ + 1)) | frozenset(PAST)
# The characters of the blocks a letter past them folds to or from, as `k` does from the Kelvin sign.
FOLDED_PAST = frozenset(
    cased
    for character in map(chr, range(LAST_READ + 1, sys.maxunicode + 1))
    for cased in (character.lower(), character.upper())
    if len(cased) == 1 and ord(cased) <= LAST_READ
)
# A range past the blocks longer than this is taken to hold every kind.
RANGE_READ = 0x1000
UNBOUNDED = constants.MAXREPEAT
REPEATS = (constants.MAX_REPEAT, constants.MIN_REPEAT, constants.POSSESSIVE_REPEAT)
CAN_FAIL = (constants.AT, constants.ASSERT, constants.ASSERT_NOT, constants.GROUPREF, constants.GROUPREF_EXISTS)
CATEGORIES = {
    "CATEGORY_DIGIT": r"\d",
    "CATEGORY_NOT_DIGIT": r"\D",
    "CATEGORY_SPACE": r"\s",
    "CATEGORY_NOT_SPACE": r"\S",
    "CATEGORY_WORD": r"\w",
    "CATEGORY_NOT_WORD": r"\W",
}

type Item = tuple[Any, Any]


@functools.cache
def _category(name: str, ascii_only: bool) -> frozenset[str]:
    """The characters of ALPHABET a category such as `\\w` matches."""
    escape = re.compile(CATEGORIES[name], re.ASCII if ascii_only else 0)
    return frozenset(character for character in ALPHABET if escape.match(character))


def _kind(character: str) -> str:
    """The character of PAST that stands for `character`'s kind."""
    space, digit, letter, other = PAST
    return (
        space if character.isspace() else digit if character.isdecimal() else letter if character.isalnum() else other
    )


@functools.cache
def _ranged(low: int, high: int, folded: bool, whole: bool) -> frozenset[str]:
    """The characters of ALPHABET a range matches. A character of PAST is one the range holds some of its kind, or,
    with `whole`, all of it, which no range is taken to."""

    def held(character: str) -> bool:
        cases = {character, character.lower()[0], character.upper()[0]} if folded else {character}
        return any(low <= ord(each) <= high for each in cases)

    read = frozenset(character for character in ALPHABET if character not in PAST and held(character))
    if whole:
        return read
    past = range(max(low, LAST_READ + 1), high + 1)
    kinds = frozenset(PAST) if len(past) > RANGE_READ else frozenset(_kind(chr(code)) for code in past)
    cased = folded and not FOLDED_PAST.isdisjoint(read)
    return read | kinds | (frozenset([LETTER_PAST]) if cased else frozenset())


def _characters(op: Any, av: Any, flags: int, *, whole: bool = False) -> frozenset[str] | None:
    """The characters of ALPHABET one single-character item matches, or None for any other item. A character of PAST is
    there when the item can match one of its kind, or, with `whole`, when it matches every one."""

    def member(kind: Any, value: Any, whole: bool) -> frozenset[str]:
        if kind == constants.CATEGORY:
            return _category(str(value), bool(flags & re.ASCII))
        low, high = (value, value) if kind == constants.LITERAL else value
        return _ranged(low, high, bool(flags & re.IGNORECASE), whole)

    if op == constants.ANY:
        return ALPHABET if flags & re.DOTALL else ALPHABET - {"\n"}
    if op in (constants.LITERAL, constants.CATEGORY):
        return member(op, av, whole)
    if op == constants.NOT_LITERAL:
        return ALPHABET - member(constants.LITERAL, av, not whole)
    if op == constants.IN:
        negated = any(kind == constants.NEGATE for kind, _ in av)
        members = [member(kind, value, whole != negated) for kind, value in av if kind != constants.NEGATE]
        held = frozenset[str]().union(*members)
        return ALPHABET - held if negated else held
    return None


def _least_width(items: Sequence[Item], state: Any) -> int:
    return int(parser.SubPattern(state, list(items)).getwidth()[0]) if items else 0


def _can_fail(items: Sequence[Item], state: Any) -> bool:
    """Whether `items` can fail where they are tried: they consume, or they test something."""
    if _least_width(items, state) > 0:
        return True
    return any(
        op in CAN_FAIL
        or (op == constants.SUBPATTERN and _can_fail(av[3], state))
        or (op == constants.ATOMIC_GROUP and _can_fail(av, state))
        or (op == constants.BRANCH and all(_can_fail(branch, state) for branch in av[1]))
        for op, av in items
    )


def _repeated(items: Sequence[Item], flags: int) -> frozenset[str] | None:
    """The characters one turn of a repeat of `items` can match alone: one character, or the alternatives that are one,
    as in `(?:[^\\\\]|\\\\.)*`; None when no turn is a single character."""
    if len(items) != 1:
        return None
    op, av = items[0]
    if op == constants.SUBPATTERN:
        return _repeated(av[3], flags | av[1])
    if op == constants.BRANCH:
        alone = [each for branch in av[1] if (each := _repeated(branch, flags)) is not None]
        return frozenset[str]().union(*alone) if alone else None
    return _characters(op, av, flags)


def _run(item: Item, flags: int) -> frozenset[str] | None:
    """The class of an unbounded, backtracking repeat of one character, or None."""
    op, av = item
    if op in (constants.MAX_REPEAT, constants.MIN_REPEAT) and av[1] == UNBOUNDED:
        return _repeated(av[2], flags)
    if op == constants.SUBPATTERN and len(av[3]) == 1:
        return _run(av[3][0], flags | av[1])
    return None


def _edge_runs(items: Sequence[Item], state: Any, flags: int, *, first: bool) -> list[frozenset[str]]:
    """The classes of the runs `items` can start (or end) with, over items that may match nothing."""
    found: list[frozenset[str]] = []
    for item in items if first else list(reversed(items)):
        found += _runs_at(item, state, flags, first=first)
        if _least_width([item], state) > 0:
            break
    return found


def _runs_at(item: Item, state: Any, flags: int, *, first: bool) -> list[frozenset[str]]:
    op, av = item
    if (run := _run(item, flags)) is not None:
        return [run]
    if op == constants.SUBPATTERN:
        return _edge_runs(av[3], state, flags | av[1], first=first)
    if op in (constants.MAX_REPEAT, constants.MIN_REPEAT):
        return _edge_runs(av[2], state, flags, first=first)
    if op == constants.BRANCH:
        return [run for branch in av[1] for run in _edge_runs(branch, state, flags, first=first)]
    return []  # an atomic group and a possessive repeat give nothing back; a lookaround consumes nothing


def _meets(
    run: frozenset[str],
    items: Sequence[Item],
    state: Any,
    flags: int,
    between: tuple[frozenset[str] | None, ...] = (),
) -> bool:
    """Whether a run of the characters of `run` can be split between it and an unbounded repeat of one character among
    `items`: over what may match nothing, and over any item, `between` holding those read so far, that can match a
    character both repeats can."""
    for index, (op, av) in enumerate(items):
        tail = items[index + 1 :]
        inner: list[tuple[Sequence[Item], int]] = []
        if op == constants.SUBPATTERN:
            inner = [(av[3], flags | av[1])]
        elif op == constants.ATOMIC_GROUP:
            inner = [(av, flags)]
        elif op == constants.BRANCH:
            inner = [(branch, flags) for branch in av[1]]
        elif op in REPEATS and _repeated(av[2], flags) is None:
            inner = [(av[2], flags)]
        if inner:
            if any(_meets(run, [*body, *tail], state, here, between) for body, here in inner):
                return True
            if op in REPEATS and av[0] == 0:
                continue
            return False
        if op in (constants.AT, constants.ASSERT, constants.ASSERT_NOT):
            continue
        read = _repeated(av[2], flags) if op in REPEATS else _characters(op, av, flags)
        if op in REPEATS and av[1] == UNBOUNDED and read is not None:
            both = read & run
            if both and all(each is None or each & both for each in between):
                return True
        if op not in REPEATS or av[0] > 0:
            if read is not None and not read & run:
                return False
            between = (*between, read)
    return False


def _sequences(
    items: Sequence[Item], flags: int, state: Any, after_fails: bool, repeated: bool
) -> Iterator[tuple[list[Item], int, bool, bool]]:
    """Every sequence of items in the parsed pattern, with its flags, whether what follows it can fail, and whether it
    sits inside a repeat."""
    listed = list(items)
    yield listed, flags, after_fails, repeated
    for index, (op, av) in enumerate(listed):
        rest = after_fails or _can_fail(listed[index + 1 :], state)
        if op == constants.SUBPATTERN:
            yield from _sequences(av[3], flags | av[1], state, rest, repeated)
        elif op in REPEATS:
            yield from _sequences(av[2], flags, state, rest, repeated or av[1] > 1)
        elif op == constants.BRANCH:
            for branch in av[1]:
                yield from _sequences(branch, flags, state, rest, repeated)
        elif op in (constants.ASSERT, constants.ASSERT_NOT):
            yield from _sequences(av[1], flags, state, True, repeated)
        elif op == constants.ATOMIC_GROUP:
            yield from _sequences(av, flags, state, rest, repeated)


def _refused_before(items: Sequence[Item], first: frozenset[str] | None, flags: int) -> frozenset[str]:
    """The characters that cannot stand before a match, by the lookbehinds and word boundaries that open `items`, for a
    match whose first character is one of `first`."""
    refused: frozenset[str] = frozenset()
    word = _category("CATEGORY_WORD", bool(flags & re.ASCII))
    for op, av in items:
        if op == constants.AT and av == constants.AT_BOUNDARY and first is not None:
            refused |= word if first <= word else frozenset() if first & word else ALPHABET - word
        elif op in (constants.ASSERT, constants.ASSERT_NOT) and av[0] == -1 and len(av[1]) == 1:
            behind, value = av[1][0]
            held = _characters(behind, value, flags, whole=op == constants.ASSERT_NOT) or frozenset()
            refused |= held if op == constants.ASSERT_NOT else ALPHABET - held
    return refused


def _lead(
    items: Sequence[Item],
    state: Any,
    flags: int,
    opening: tuple[Item, ...] = (),
    before: tuple[frozenset[str] | None, ...] = (),
) -> bool:
    """Whether a search can start again inside a run the pattern reads: each item it must match before an unbounded
    repeat of one character can match a character of the repeat, nothing that stands before a match refuses a start
    inside it, and something after it can fail. `opening` holds the tests read so far, and `before` what each item that
    must match has matched."""
    for index, (op, av) in enumerate(items):
        tail = items[index + 1 :]
        inner: list[tuple[Sequence[Item], int]] = []
        if op in (constants.AT, constants.ASSERT, constants.ASSERT_NOT):
            if not before and op == constants.AT and av in (constants.AT_BEGINNING_STRING, constants.AT_BEGINNING):
                return False
            ahead = op != constants.AT and av[0] == 1
            if ahead and _lead([*av[1], (constants.AT, constants.AT_END)], state, flags, opening, before):
                return True  # a lookahead's run is read from each start, whether it holds or not
            opening = opening if before else (*opening, (op, av))
            continue
        if op == constants.SUBPATTERN:
            inner = [(av[3], flags | av[1])]
        elif op == constants.ATOMIC_GROUP:
            inner = [(av, flags)]
        elif op == constants.BRANCH:
            inner = [(branch, flags) for branch in av[1]]
        elif op in REPEATS and _repeated(av[2], flags) is None:
            inner = [(av[2], flags)]
        if inner:
            if any(_lead([*body, *tail], state, here, opening, before) for body, here in inner):
                return True
            if op in REPEATS and av[0] == 0:
                continue
            return False
        read = _repeated(av[2], flags) if op in REPEATS else _characters(op, av, flags)
        if (
            op in REPEATS
            and av[1] == UNBOUNDED
            and read is not None
            and all(each is None or each & read for each in before)
            and not read <= _refused_before(opening, before[0] if before else read, flags)
            and _can_fail(tail, state)
        ):
            return True
        if op not in REPEATS or av[0] > 0:
            before = (*before, read)
    return False


def _first(items: Sequence[Item], state: Any, flags: int) -> frozenset[str] | None:
    """The characters `items` can start with, or None for any: items that can match nothing, or an item not read."""
    for index, (op, av) in enumerate(items):
        rest = list(items[index + 1 :])
        if op in (constants.AT, constants.ASSERT, constants.ASSERT_NOT):
            continue
        if (characters := _characters(op, av, flags)) is not None:
            return characters
        if op == constants.SUBPATTERN:
            return _first(list(av[3]) + rest, state, flags | av[1])
        if op == constants.ATOMIC_GROUP:
            return _first(list(av) + rest, state, flags)
        if op in REPEATS:
            body = _first(av[2], state, flags)
            if body is None or av[0] > 0:
                return body
            following = _first(rest, state, flags)
            return None if following is None else body | following
        if op == constants.BRANCH:
            starts = [_first(list(branch) + rest, state, flags) for branch in av[1]]
            read = [each for each in starts if each is not None]
            return frozenset().union(*read) if len(read) == len(starts) else None
        return None
    return None


def _branches_overlap(branches: Sequence[Sequence[Item]], state: Any, flags: int) -> bool:
    """Whether two branches can start with the same character, a branch that can match nothing counting as any."""
    starts = [_first(branch, state, flags) for branch in branches]
    return any(
        one is None or other is None or bool(one & other)
        for index, one in enumerate(starts)
        for other in starts[index + 1 :]
    )


def shapes(pattern: str, flags: int = 0) -> list[str]:
    """The backtracking shapes `pattern` holds, in order of name, UNKNOWN among them for a form not reasoned about;
    none when it reads in time in proportion to the text it is tried on."""
    parsed = parser.parse(pattern, flags)
    state = parsed.state
    flags |= state.flags
    found: set[str] = set()
    for items, here, after_fails, repeated in _sequences(parsed.data, flags, state, False, False):
        for index, item in enumerate(items):
            op, av = item
            if op == constants.GROUPREF_EXISTS or (op == constants.GROUPREF and repeated):
                found.add("UNKNOWN")
            if op == constants.BRANCH and repeated and _branches_overlap(av[1], state, here):
                found.add("UNKNOWN")
            if op in (constants.ATOMIC_GROUP, constants.POSSESSIVE_REPEAT):
                continue
            rest = items[index + 1 :]
            if (after_fails or _can_fail(rest, state)) and any(
                _meets(left, rest, state, here) for left in _runs_at(item, state, here, first=False)
            ):
                found.add("ADJACENT")
            if op in (constants.MAX_REPEAT, constants.MIN_REPEAT) and av[1] == UNBOUNDED and _run(item, here) is None:
                ends = _edge_runs(av[2], state, here, first=False)
                starts = _edge_runs(av[2], state, here, first=True)
                if any(end & start for end in ends for start in starts):
                    found.add("LOOP")
    if _lead(list(parsed.data), state, flags):
        found.add("LEAD")
    return sorted(found)


# The modules of ejryan89-skill-core that read text somebody else writes; each skill's suite checks its own by
# assert_known_shapes.
CLASS_A_MODULES = (
    analyzer_config,
    bash_syntax,
    closing_references,
    command_wrappers,
    forms_considered,
    frontmatter,
    hidden_comments,
    link_destinations,
    link_targets,
    markdown_sections,
    text_lines,
    versions,
)

# The shapes these modules hold that do not cost what their name says, each with why.
LAST_LINE = (
    "searched, but its second alternative matches the rest of a last line without a break wherever the first fails"
)
THEMATIC_BREAK = (
    ["UNKNOWN"],
    "a back reference to the marker in a repeat, only fullmatched; the marker and the blanks around it share no"
    " character",
)
NAME_IN_A_BODY = (
    ["LEAD"],
    "a closing word inside a repository's name reads the rest of the name again: about a second on the longest body"
    " GitHub takes, all of it `fix-`",
)
KNOWN: dict[str, tuple[list[str], str]] = {
    "analyzer_config.ANALYZER_CONFIG_LINE": (["LEAD"], LAST_LINE),
    "closing_references.CLOSING_REFERENCE": NAME_IN_A_BODY,
    "closing_references.CLOSING_START": NAME_IN_A_BODY,
    "command_wrappers.ASSIGNMENT": (
        ["LEAD"],
        "its module never uses it; its one reader only matches it at a word's start",
    ),
    "frontmatter.BARE_PARENTHESIS": (
        ["LEAD"],
        "an escaped quote is read to the next one like it, so only the last of each kind reads on to the text's end",
    ),
    "frontmatter.COMMENT": (["LEAD"], "given one line, which the comment always reaches the end of"),
    "frontmatter.ENTRY_NAME": (
        ["LEAD"],
        "its one required character is a match alone, and it reads to the last one like it in the run, so none is left"
        " to start at",
    ),
    "hidden_comments.HIDDEN_COMMENT": (["LEAD"], "an unclosed comment runs to the text's end, so none ever fails"),
    "markdown_sections.THEMATIC_BREAK": THEMATIC_BREAK,
    "text_lines.KEPT_LINE": (["LEAD"], LAST_LINE),
    "versions.re.finditer in find": (["UNKNOWN"], "built by versions.pattern, whose output the test below reads"),
    "versions.re.fullmatch in read": (["UNKNOWN"], "built by versions.pattern, whose output the test below reads"),
}


def _held_patterns(module: types.ModuleType) -> Iterator[tuple[str, str, int]]:
    """Each text pattern `module` holds, as an attribute or inside its dicts, lists, and tuples, by name."""

    def held(label: str, value: object) -> Iterator[tuple[str, str, int]]:
        if isinstance(value, re.Pattern) and isinstance(value.pattern, str):
            yield label, value.pattern, value.flags
        elif isinstance(value, dict):
            for key, each in value.items():
                yield from held(f"{label}[{key!r}]", each)
        elif isinstance(value, list | tuple):
            for index, each in enumerate(value):
                yield from held(f"{label}[{index}]", each)

    for name, value in vars(module).items():
        if not name.startswith("__"):
            yield from held(name, value)


# Where `flags` stands among the arguments after the pattern of each function of `re` a pattern is passed to.
FLAGS_AT = {**RE_READERS, "compile": 0}


def _flag_value(node: ast.expr) -> int | None:
    """The flags `node` names when it is `re` flags joined by `|`, or None for any other form."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        left, right = _flag_value(node.left), _flag_value(node.right)
        return None if left is None or right is None else left | right
    if (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "re"
        and isinstance(flag := getattr(re, node.attr, None), re.RegexFlag)
    ):
        return int(flag)
    return None


def _passed_flags(node: ast.Call, name: str) -> int | None:
    """The flags a call to `re`'s `name` passes, 0 for none, or None for flags in a form `_flag_value` does not read."""
    at = FLAGS_AT[name] + 1
    if any(keyword.arg is None for keyword in node.keywords) or any(
        isinstance(each, ast.Starred) for each in node.args
    ):
        return None
    given = node.args[at] if len(node.args) > at else next((k.value for k in node.keywords if k.arg == "flags"), None)
    return 0 if given is None else _flag_value(given)


def _module_text(node: ast.expr, module: types.ModuleType) -> str | None:
    """The text of a literal, a module-level string, or an f-string of only those, or None for any other form."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.Name):
        value = getattr(module, node.id, None)
        return value if isinstance(value, str) else None
    if isinstance(node, ast.FormattedValue) and node.conversion == -1 and node.format_spec is None:
        return _module_text(node.value, module)
    if isinstance(node, ast.JoinedStr):
        parts = [_module_text(each, module) for each in node.values]
        read = [each for each in parts if each is not None]
        return "".join(read) if len(read) == len(parts) else None
    return None


def _passed_patterns(module: types.ModuleType) -> Iterator[tuple[str, str | None, int]]:
    """Each pattern `module`'s functions pass to a function of `re`, by the function that passes it, with the flags the
    call passes: its text when _module_text reads it and the flags are read, or None for any other form. A pattern the
    module compiles as it loads is one it holds."""

    def passed(node: ast.AST, function: str) -> Iterator[tuple[str, str | None, int]]:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            function = node.name
        elif isinstance(node, ast.Lambda):
            function = function or "a lambda"
        if (
            function
            and isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "re"
            and node.func.attr in FLAGS_AT
            and node.args
        ):
            flags = _passed_flags(node, node.func.attr)
            text = None if flags is None else _module_text(node.args[0], module)
            yield f"re.{node.func.attr} in {function}", text, flags or 0
        for child in ast.iter_child_nodes(node):
            yield from passed(child, function)

    yield from passed(ast.parse(inspect.getsource(module)), "")


def _methods(module: types.ModuleType) -> dict[str, set[str]]:
    """The methods `module` calls on each name it holds, with `search` for a name it uses in any other way."""
    tree = ast.parse(inspect.getsource(module))
    called = {
        id(node.func.value): node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    found: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            found.setdefault(node.id, set()).add(called.get(id(node), "search"))
    return found


def held_shapes(*modules: types.ModuleType) -> dict[str, list[str]]:
    """Every shape the modules' patterns hold as each module uses them, by module and pattern: LEAD only where one is
    searched, and to its text's end where it is given to `fullmatch`; UNKNOWN for a pattern not read. A pattern its own
    module never uses counts as searched. The shapes of each call a function makes are listed by themselves, so a reason
    given for one call holds no other."""
    found: dict[str, list[str]] = {}
    for module in modules:
        methods = _methods(module)
        for label, text, flags in [*_held_patterns(module), *_passed_patterns(module)]:
            name = label.partition("[")[0]
            used = {label.split()[0].removeprefix("re.")} if label.startswith("re.") else methods.get(name, {"search"})
            held = {"UNKNOWN"} if text is None else set(shapes(text, flags))
            if used <= {"match", "fullmatch"}:
                held.discard("LEAD")
            if text is not None and "fullmatch" in used:
                held.update(whole_line_shapes(re.compile(text, flags)))
            if held:
                key = f"{module.__name__}.{label}"
                found[key] = sorted([*found.get(key, []), *held])
    return found


def short_texts(alphabet: Sequence[str], longest: int, prefixes: Sequence[str] = ("",)) -> Iterator[str]:
    """Each prefix followed by each join of up to `longest` of the alphabet's pieces."""
    for prefix in prefixes:
        for size in range(longest + 1):
            yield from (prefix + "".join(rest) for rest in product(alphabet, repeat=size))


def assert_matched_alike(old: re.Pattern[str], new: re.Pattern[str], method: str, texts: Iterable[str]) -> None:
    """Holds a pattern written again to the spelling it replaced: the same span, groups, and group spans on each text,
    by the method its callers call."""
    for text in texts:
        before, after = getattr(old, method)(text), getattr(new, method)(text)
        assert (after and (after.regs, after.groups())) == (before and (before.regs, before.groups())), text


def whole_line_shapes(pattern: re.Pattern[str]) -> list[str]:
    """The shapes a pattern holds as `fullmatch` reads it, from its text's start to its end, which `shapes` cannot see
    in the pattern itself: its last run is then followed by something that can fail."""
    text = re.sub(r"\A\(\?[aimsux]+\)", "", pattern.pattern)  # flags for the whole pattern, which `flags` holds too
    return shapes(rf"\A(?:{text})\Z", pattern.flags)


def assert_known_shapes(known: Mapping[str, tuple[list[str], str]], *modules: types.ModuleType) -> None:
    """Holds the modules' patterns to no backtracking shape but those `known` lists, each with why it costs nothing."""
    found = held_shapes(*modules)
    assert {name: held for name, held in found.items() if known.get(name, ([], ""))[0] != held} == {}
    assert sorted(set(known) - set(found)) == [], "a known shape no longer held"


def test_the_class_a_modules_hold_no_backtracking_shape_but_those_known() -> None:
    assert_known_shapes(KNOWN, *CLASS_A_MODULES)


# Each pattern as it was written before it read each run once, the oracle its new spelling is held to, with the method
# its callers call and texts of the characters that decide it.
@pytest.mark.parametrize(
    ("old", "new", "method", "texts"),
    [
        pytest.param(
            r"^([A-Za-z0-9_][A-Za-z0-9_.-]*)[ \t]*:(?:[ \t]+(.*?))?[ \t]*$",
            frontmatter.KEY,
            "match",
            short_texts("a: \t#", 6),
            id="a-frontmatter-key",
        ),
        pytest.param(
            r"^-(?:[ \t]+(.*))?$",
            frontmatter.SEQUENCE_ITEM,
            "match",
            short_texts("a- \t\n", 5, ("-",)),
            id="a-sequence-item",
        ),
        pytest.param(r"[ \t]+#.*$", frontmatter.COMMENT, "search", short_texts("a# \t", 7), id="a-yaml-comment"),
        pytest.param(
            markdown_sections.LIST_ITEM.pattern.replace("++", "+").replace("*+", "*"),
            markdown_sections.LIST_ITEM,
            "fullmatch",
            short_texts("-1. \ta\n", 5),
            id="a-list-item",
        ),
        pytest.param(
            markdown_sections.FENCE_OPENER.pattern.replace("}+", "}").replace("*+", "*"),
            markdown_sections.FENCE_OPENER,
            "fullmatch",
            short_texts(["`", "```", "~~~", " ", ">", "- ", "a", "\n"], 4),
            id="a-fence-opener",
        ),
        pytest.param(
            r"(?P<marker>`{3,}|~{3,})(?P<info>.*)",
            markdown_sections.FENCE_RUN,
            "fullmatch",
            short_texts(["`", "```", "~~~", " ", "a", "\n"], 5),
            id="a-fence-run",
        ),
    ],
)
def test_a_pattern_written_again_matches_as_it_did(
    old: str, new: re.Pattern[str], method: str, texts: Iterable[str]
) -> None:
    assert_matched_alike(re.compile(old, new.flags), new, method, texts)


def test_a_flow_item_is_read_as_the_earlier_pattern_read_it() -> None:
    earlier = re.compile(r"""[ \t]*(?:"((?:[^"\\]|\\.)*)"|'((?:[^']|'')*)'|([^,\[\]{}"'#][^,\[\]{}]*?))[ \t]*(,|$)""")

    def read(pattern: re.Pattern[str], text: str) -> object:
        # A plain item's blanks at either end are its caller's to drop, so only what it holds between them is compared.
        found = pattern.match(text)
        return found and (found.end(), *(None if each is None else each.strip(" \t") for each in found.groups()))

    for text in short_texts("a ,\"'#[\\\t", 5):
        assert read(frontmatter.FLOW_ITEM, text) == read(earlier, text), text


def test_a_definition_s_label_ends_where_the_earlier_pattern_ended_it() -> None:
    earlier = re.compile(r" {0,3}\[(?:[^\\\[\]]|\\.)*[^\s\\\[\]](?:[^\\\[\]]|\\.)*\]:[ \t]*")
    for text in short_texts("a []\\:\t", 5, ("", "[")):
        old, new = earlier.match(text), link_destinations.DEFINITION_OPENER.match(text)
        assert (new and new.end()) == (old and old.end()), text


def test_a_subscript_s_substitution_is_found_where_the_earlier_pattern_found_one() -> None:
    earlier = re.compile(r"\[.*(?:\$\(|`|[<>]\(|\$\{[\s|])", re.DOTALL)
    for text in short_texts("[$({`a\n", 5):
        found = command_wrappers.SUBSCRIPT_SUBSTITUTION.search(text)
        assert (found is None) == (earlier.search(text) is None), text


def test_an_expansion_starts_where_the_earlier_pattern_found_it() -> None:
    earlier = re.compile(r"[*?]|\[.*\]|\{.*(?:,|\.\.).*\}")
    for text in short_texts("a[]{},.*\n", 5):
        found = earlier.search(text)
        assert bash_syntax.expands_at(text) == (None if found is None else found.start()), text


def test_the_names_a_text_assigns_are_those_the_earlier_pattern_found() -> None:
    earlier = re.compile(r"\$\{(!?)([A-Za-z_]\w*(?:\[.*?\])?):?=", re.ASCII)
    for text in short_texts(["${", "a", "[", "]", ":", "=", "!", "\n"], 5, ("", "${a[")):
        expected = [found.group(1) + found.group(2) for found in earlier.finditer(text)]
        assert list(bash_syntax.assigned_names(text)) == expected, text


class CountedSearches:
    """A pattern that counts its searches."""

    def __init__(self, pattern: re.Pattern[str]) -> None:
        self.pattern, self.searches = pattern, 0

    def search(self, text: str, position: int = 0) -> re.Match[str] | None:
        self.searches += 1
        return self.pattern.search(text, position)


@pytest.mark.parametrize("ending", ["", "]=x", "\n"], ids=["none", "one-for-all", "a-line-s-end"])
def test_the_end_of_an_assigned_subscript_is_searched_for_once_for_every_subscript_before_it(
    monkeypatch: pytest.MonkeyPatch, ending: str
) -> None:
    ends = CountedSearches(bash_syntax.ASSIGNED_SUBSCRIPT_END)
    monkeypatch.setattr(bash_syntax, "ASSIGNED_SUBSCRIPT_END", ends)
    list(bash_syntax.assigned_names("${a[" * 1000 + ending))
    assert ends.searches == 1


@pytest.mark.parametrize(("least", "most"), [(2, 3), (1, None), (3, 3)])
def test_the_versions_a_search_builds_hold_no_backtracking_shape(least: int, most: int | None) -> None:
    assert shapes(versions.pattern(least, most)) == []


@pytest.mark.parametrize(
    ("pattern", "held"),
    [
        pytest.param(
            r"(?i)(?<![A-Za-z0-9])fixes(?![A-Za-z0-9])[* \t]*:?[* \t]*<?#[0-9]+", ["ADJACENT"], id="closing-separator"
        ),
        pytest.param(r"[0-9]+(?:\.[0-9]+){1,2}", ["LEAD"], id="versions-before-its-lookbehind"),
        pytest.param(r"(`+)(.+?)\1", ["ADJACENT", "LEAD"], id="the-old-code-span"),
        pytest.param(r"^(?:[ \t]*(?:>|[-*+])[ \t]*)*#", ["LOOP"], id="container-markers"),
        pytest.param(r"\[\[([^\]]+)\]\]", ["LEAD"], id="a-wiki-link"),
        pytest.param(r"x?[a-z]+:", ["LEAD"], id="a-run-after-an-optional-character"),
        pytest.param(r"[ \t]++#", ["LEAD"], id="a-possessive-run-searched"),
        pytest.param(r"(?=[a-z]*:)[a-z]", ["LEAD"], id="a-run-a-lookahead-reads"),
        pytest.param(r"^[ \t]*(?:- )?[ \t]*x", ["ADJACENT"], id="blanks-around-an-optional-marker"),
        pytest.param(r"^\[(?:[^\\\]]|\\.)*[^\s\\\]](?:[^\\\]]|\\.)*\]:", ["ADJACENT"], id="a-definition-s-label"),
        pytest.param(r"^[^,]*[ \t]*(,|$)", ["ADJACENT"], id="blanks-before-a-comma-or-the-end"),
        pytest.param(r"\s+$", ["LEAD"], id="trailing-blanks-searched"),
        pytest.param(r"(a)(?(1)b|c)", ["UNKNOWN"], id="a-conditional-group"),
        pytest.param(r"(a)(?:x\1)+", ["UNKNOWN"], id="a-back-reference-in-a-repeat"),
    ],
)
def test_each_shape_a_defect_took_is_held(pattern: str, held: list[str]) -> None:
    assert shapes(pattern) == held


@pytest.mark.parametrize(
    "pattern",
    [
        pytest.param(r"(?i)(?<![A-Za-z0-9])fixes(?![A-Za-z0-9])[* \t]*(?::[* \t]*)?<?#[0-9]+", id="closing-separator"),
        pytest.param(r"(?<![0-9])[0-9]+(?:\.[0-9]+){1,2}", id="versions-with-its-lookbehind"),
        pytest.param(r"^(?:[ \t]*(?:>|[-*+])[ \t])*#", id="container-markers-each-ending-in-one-blank"),
        pytest.param(r"(?<![^\]])(?:(?!\[\[)[^\]])*+\[\[([^\]]++)\]\]", id="a-wiki-link-read-from-its-run-s-start"),
        pytest.param(r"^.*[^ \t][ \t]*$", id="a-value-to-its-last-character-that-is-no-blank"),
        pytest.param(r"\b\w+:", id="a-word-from-its-boundary"),
        pytest.param(r"(?<=[.!?])\s+x", id="blanks-after-a-character-that-is-none"),
        pytest.param(r"^\s+\d+x", id="blanks-and-digits-past-the-alphabet"),
        pytest.param(r"^\s+$", id="blanks-anchored"),
        pytest.param(r"(?<![a-z])[a-z]+:[0-9]+", id="a-run-refused-a-start-inside-itself"),
        pytest.param(r"^(?>[ \t]*)[ \t]*x", id="an-atomic-group"),
        pytest.param(r"^[ \t]*+[ \t]*x", id="a-possessive-repeat"),
        pytest.param(r"(?:ab|cd)*x", id="alternatives-in-a-repeat-starting-apart"),
    ],
)
def test_a_pattern_whose_runs_cannot_share_a_character_holds_no_shape(pattern: str) -> None:
    assert shapes(pattern) == []


@pytest.mark.parametrize(
    ("pattern", "held"),
    [
        pytest.param(r"(a|aa)*b", ["UNKNOWN"], id="overlapping-alternatives-in-a-repeat"),
        pytest.param(r"(?:a|a)+b", ["UNKNOWN"], id="the-same-alternative-twice-in-a-repeat"),
        pytest.param(r"^(?:x|)*b", ["UNKNOWN"], id="an-alternative-matching-nothing-in-a-repeat"),
        pytest.param(
            "[\u4e00-\u4eff]*[\u4e80]*x", ["ADJACENT", "LEAD"], id="runs-sharing-a-character-past-the-alphabet"
        ),
        pytest.param("(?i)k*[\u2120-\u212f]*x", ["ADJACENT", "LEAD"], id="a-letter-folded-to-one-past-the-alphabet"),
        pytest.param(
            "(?<![\u4e00-\u4e10])[\u4e00-\u4eff]+:", ["LEAD"], id="a-lookbehind-of-some-of-a-kind-past-the-alphabet"
        ),
    ],
)
def test_a_form_the_check_cannot_clear_is_flagged(pattern: str, held: list[str]) -> None:
    assert shapes(pattern) == held


def test_a_pattern_that_must_reach_the_text_s_end_is_read_to_it() -> None:
    row = re.compile(r"-+[ \t]*(?:\|[ \t]*-+)*[ \t]*")
    assert (shapes(row.pattern), whole_line_shapes(row)) == ([], ["ADJACENT"])
    assert whole_line_shapes(re.compile(r"-++[ \t]*+(?:\|[ \t]*+-++)*+[ \t]*+")) == []


def test_a_pattern_passed_to_re_in_any_form_but_a_literal_or_module_string_is_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = types.ModuleType("passing")
    source = (
        "import re\nSPACES = '[ \\t]+x'\n"
        "def literal(text):\n    return re.search('[ \\t]*:?[ \\t]*x', text)\n"
        "def named(text):\n    return re.match(SPACES, text)\n"
        "def built(text, word):\n    return re.search(f'{word}+', text)\n"
        "def flagged(text):\n    return re.split('a+b', text, 0, re.I | re.M)\n"
        "def chosen(text, flags):\n    return re.fullmatch('a+b', text, flags=flags)\n"
        "def spread(text, options):\n    return re.sub('a+b', '', text, **options)\n"
        "def joined(text):\n    return re.match(f'{SPACES}y', text)\n"
    )
    exec(compile(source, "passing", "exec"), vars(module))  # noqa: S102 - the fixture's own source, written above
    monkeypatch.setattr(inspect, "getsource", lambda _module: source)  # the fixture has no file to read
    assert list(_passed_patterns(module)) == [
        ("re.search in literal", "[ \t]*:?[ \t]*x", 0),
        ("re.match in named", "[ \t]+x", 0),
        ("re.search in built", None, 0),
        ("re.split in flagged", "a+b", re.IGNORECASE | re.MULTILINE),
        ("re.fullmatch in chosen", None, 0),
        ("re.sub in spread", None, 0),
        ("re.match in joined", "[ \t]+xy", 0),
    ]


def test_each_call_a_function_makes_is_held_by_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    source = (
        "import re\n"
        "def once(text, word):\n    return re.search(word, text), re.search('a', text)\n"
        "def twice(text, word):\n    return re.search(word, text), re.search(f'{word}+', text)\n"
    )
    module = types.ModuleType("calling")
    exec(compile(source, "calling", "exec"), vars(module))  # noqa: S102 - the fixture's own source, written above
    monkeypatch.setattr(inspect, "getsource", lambda _module: source)  # the fixture has no file to read
    assert held_shapes(module) == {
        "calling.re.search in once": ["UNKNOWN"],
        "calling.re.search in twice": ["UNKNOWN", "UNKNOWN"],
    }


def test_a_pattern_is_judged_by_how_its_module_uses_it(monkeypatch: pytest.MonkeyPatch) -> None:
    source = (
        "import re\n"
        "MATCHED = SEARCHED = WHOLE = PASSED = UNUSED = re.compile('a+b*')\n"
        "FOUND = re.compile('a+b')\n"
        "def read(text):\n"
        "    return MATCHED.match(text), SEARCHED.search(text), WHOLE.fullmatch(text), use(PASSED)\n"
        "def twice(text):\n    return FOUND.match(text) or FOUND.search(text)\n"
    )
    module = types.ModuleType("using")
    vars(module)["use"] = None
    exec(compile(source, "using", "exec"), vars(module))  # noqa: S102 - the fixture's own source, written above
    monkeypatch.setattr(inspect, "getsource", lambda _module: source)  # the fixture has no file to read
    assert held_shapes(module) == {"using.FOUND": ["LEAD"]}
    changed = source.replace("a+b*", "a+b")
    exec(compile(changed, "using", "exec"), vars(module))  # noqa: S102 - the fixture's own source, written above
    monkeypatch.setattr(inspect, "getsource", lambda _module: changed)
    assert sorted(held_shapes(module)) == ["using.FOUND", "using.PASSED", "using.SEARCHED", "using.UNUSED"]


def test_a_pattern_held_in_a_dict_list_or_tuple_is_read() -> None:
    module = types.ModuleType("holding")
    vars(module).update(TABLE={"key": re.compile("a+b")}, PAIR=(("c", re.compile("c")), "c"), SOLE=re.compile("d"))
    assert sorted(_held_patterns(module)) == [
        ("PAIR[0][1]", "c", re.UNICODE),
        ("SOLE", "d", re.UNICODE),
        ("TABLE['key']", "a+b", re.UNICODE),
    ]
