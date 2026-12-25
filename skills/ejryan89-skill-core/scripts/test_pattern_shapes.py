"""The backtracking shapes of a regular expression, read from its parsed form, and the check of the modules whose
scaling tests guard against backtracking inside one `re` call.

A scaling test cannot see a pattern's backtracking: `test_steps_in_proportion`'s counter counts one step for a call
into `re`, and `test_text_reading`'s probe counts what a search covers, not what it tries. So the modules whose
defects took one of these shapes have their patterns read here instead, by `shapes`:

- ADJACENT: two unbounded repeats of one character each that can meet with only optional items between them, whose
  classes share a character, with something after them that can fail, as closing_references' separator once was,
  `[* \\t]*:?[* \\t]*`: a run of shared characters can be split between them in as many ways as it is long, each tried
  when what follows fails.
- LOOP: an unbounded repeat whose body can end in one such repeat and start in another sharing a character, as the
  container markers once were, `(?:[ \\t]*>[ \\t]*)*`: a run can be split between turns in exponentially many ways.
- LEAD: a pattern whose first consuming item is an unbounded repeat of one character, with no start anchor and no
  lookbehind refusing its class, followed by something that can fail, as versions' pattern once was,
  `[0-9]+(?:\\.[0-9]+){1,2}`: a search starts again from each character of a run and reads the rest of it each time.
  It costs only where the pattern is searched; one only matched at a position is listed as known, with its caller.
- UNKNOWN: a form `shapes` does not reason about, which must be listed as known with a reason rather than passed: a
  conditional group; a back reference inside a repeat; and an alternation inside a repeat whose branches can start
  with the same character, or one of which can match nothing, as in `(a|aa)*b`, where a run can be split between
  branches in exponentially many ways.

A class is read over `ALPHABET`, the first blocks of Unicode and a few characters further on. Every class that can match
a character past those blocks, every class `re.IGNORECASE` folds a letter into included, also holds `BEYOND`, so any two
such classes share a character, and a lookbehind's class never covers one: the approximation can only flag a pattern,
never clear one.

`shapes` reads a pattern through `re._parser`, a private module of the standard library whose name has held since
Python 3.11; if a release moves it, this suite fails on its import rather than passing.

`test_the_class_a_modules_hold_no_backtracking_shape_but_those_known` reads each of `CLASS_A_MODULES`: every pattern it
holds as an attribute or one level inside a dict, list, or tuple, and every pattern its functions pass to `re` as a
literal or a module-level string, found through `ast`. A pattern its functions pass to `re` in any other form is
unknown, as is one whose call passes flags in any form but `re` flags joined by `|`. Patterns outside these modules
are not read here: the repository-wide scan's findings are open as an issue.
"""

from __future__ import annotations

import ast
import importlib
import inspect
import re
import types
from collections.abc import Callable, Iterable, Iterator, Sequence
from itertools import product
from typing import Any

import closing_references
import forms_considered
import hidden_comments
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
# The characters a class is tried on: the first few blocks of Unicode, and a few spaces and digits from further on.
ALPHABET = [chr(code) for code in range(0x250)] + ["\u2003", "\u3000", "\u0660", "\uff10", "\U0001f600"]
# The last code point of the blocks ALPHABET holds whole, and what stands for every character past them.
LAST_READ = 0x24F
BEYOND = "a character past the blocks ALPHABET holds whole"
UNBOUNDED = constants.MAXREPEAT
REPEATS = (constants.MAX_REPEAT, constants.MIN_REPEAT, constants.POSSESSIVE_REPEAT)
CAN_FAIL = (constants.AT, constants.ASSERT, constants.ASSERT_NOT, constants.GROUPREF, constants.GROUPREF_EXISTS)
CATEGORIES: dict[str, Callable[[str], bool]] = {
    "CATEGORY_DIGIT": str.isdecimal,
    "CATEGORY_SPACE": str.isspace,
    "CATEGORY_WORD": lambda character: character.isalnum() or character == "_",
    "CATEGORY_LINEBREAK": lambda character: character == "\n",
}

type Item = tuple[Any, Any]


def _in_category(category: Any, character: str) -> bool:
    name = str(category)
    for positive, test in CATEGORIES.items():
        if name == positive:
            return bool(test(character))
        if name == positive.replace("CATEGORY_", "CATEGORY_NOT_"):
            return not test(character)
    return True


def _past_alphabet(op: Any, av: Any, flags: int) -> bool:
    """Whether one single-character item can match a character past the blocks ALPHABET holds whole."""
    folded = bool(flags & re.IGNORECASE)

    def beyond(low: int, high: int) -> bool:
        return high > LAST_READ or (
            folded and any(chr(code).lower() != chr(code).upper() for code in range(low, high + 1))
        )

    def reaches(kind: Any, value: Any) -> bool:
        if kind == constants.LITERAL:
            return beyond(value, value)
        if kind == constants.RANGE:
            return beyond(value[0], value[1])
        return not (kind == constants.CATEGORY and str(value) == "CATEGORY_LINEBREAK")

    if op == constants.IN:
        return any(reaches(kind, value) for kind, value in av)
    return reaches(op, av)


def _characters(op: Any, av: Any, flags: int) -> frozenset[str] | None:
    """The characters one single-character item matches, over ALPHABET with BEYOND for every one past it, or None
    for any other item."""
    if op not in (constants.LITERAL, constants.NOT_LITERAL, constants.ANY, constants.CATEGORY, constants.IN):
        return None
    beyond = frozenset([BEYOND]) if _past_alphabet(op, av, flags) else frozenset()
    return beyond | _alphabet_characters(op, av, flags)


def _alphabet_characters(op: Any, av: Any, flags: int) -> frozenset[str]:
    """The characters of ALPHABET one single-character item matches."""

    def literal(code: int, character: str) -> bool:
        return character == chr(code) or (bool(flags & re.IGNORECASE) and character.lower() == chr(code).lower())

    def ranged(low: int, high: int, character: str) -> bool:
        cases = {character, character.lower()[0], character.upper()[0]} if flags & re.IGNORECASE else {character}
        return any(low <= ord(each) <= high for each in cases)

    def member(character: str) -> bool:
        for kind, value in av:
            if kind == constants.LITERAL and literal(value, character):
                return True
            if kind == constants.RANGE and ranged(value[0], value[1], character):
                return True
            if kind == constants.CATEGORY and _in_category(value, character):
                return True
        return False

    if op == constants.LITERAL:
        return frozenset(character for character in ALPHABET if literal(av, character))
    if op == constants.NOT_LITERAL:
        return frozenset(character for character in ALPHABET if not literal(av, character))
    if op == constants.ANY:
        return frozenset(character for character in ALPHABET if character != "\n" or flags & re.DOTALL)
    if op == constants.CATEGORY:
        return frozenset(character for character in ALPHABET if _in_category(av, character))
    negated = any(kind == constants.NEGATE for kind, _ in av)
    return frozenset(character for character in ALPHABET if member(character) != negated)


def _least_width(items: Sequence[Item], state: Any) -> int:
    return int(parser.SubPattern(state, list(items)).getwidth()[0]) if items else 0


def _can_fail(items: Sequence[Item], state: Any) -> bool:
    """Whether `items` can fail where they are tried: they consume, or they test something."""
    if _least_width(items, state) > 0:
        return True
    return any(op in CAN_FAIL or (op == constants.SUBPATTERN and _can_fail(av[3], state)) for op, av in items)


def _run(item: Item, flags: int) -> frozenset[str] | None:
    """The class of an unbounded, backtracking repeat of one character, or None."""
    op, av = item
    if op in (constants.MAX_REPEAT, constants.MIN_REPEAT) and av[1] == UNBOUNDED and len(av[2]) == 1:
        op, value = av[2][0]
        return _characters(op, value, flags)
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


def _lead(items: list[Item], state: Any, flags: int, guard: frozenset[str] = frozenset()) -> bool:
    """Whether the first consuming item is an unbounded repeat of one character the guard does not cover, with
    something after it that can fail."""
    for index, (op, av) in enumerate(items):
        tail = items[index + 1 :]
        if op == constants.AT and av in (constants.AT_BEGINNING_STRING, constants.AT_BEGINNING):
            return False
        if op == constants.ASSERT_NOT and av[0] == -1 and len(av[1]) == 1:
            op, value = av[1][0]
            guard |= (_characters(op, value, flags) or frozenset()) - {BEYOND}
            continue
        if op in (constants.ASSERT, constants.ASSERT_NOT, constants.AT):
            continue
        if op == constants.SUBPATTERN:
            return _lead(list(av[3]) + tail, state, flags | av[1], guard)
        if op == constants.BRANCH:
            return any(_lead(list(branch) + tail, state, flags, guard) for branch in av[1])
        run = _run((op, av), flags)
        return run is not None and not run <= guard and _can_fail(tail, state)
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
            rights = _edge_runs(items[index + 1 :], state, here, first=True)
            lefts = _runs_at(item, state, here, first=False) if rights else []
            if any(left & right for left in lefts for right in rights) and (
                after_fails or _can_fail(items[index + 1 :], state)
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


# The modules whose scaling tests guard against backtracking inside one `re` call.
CLASS_A_MODULES = (
    closing_references,
    forms_considered,
    hidden_comments,
    link_targets,
    markdown_sections,
    text_lines,
    versions,
)

# The shapes these modules hold that do not cost what their name says, each with why.
MATCHED_AT_A_POSITION = "LEAD costs only a search; this one is only matched at a position"
KNOWN: dict[str, tuple[list[str], str]] = {
    "closing_references.CLOSING_LINE": (["LEAD"], f"{MATCHED_AT_A_POSITION}, by closing_references' line check"),
    "forms_considered.TITLE": (["LEAD"], f"{MATCHED_AT_A_POSITION}: fullmatch of a whole title"),
    "hidden_comments.BARE_MARKER": (["LEAD"], f"{MATCHED_AT_A_POSITION}: fullmatch of a line"),
    "hidden_comments.BLOCK_COMMENT": (["LEAD"], f"{MATCHED_AT_A_POSITION}: match at a line's start"),
    "hidden_comments.EMPTY_HEADING": (["LEAD"], f"{MATCHED_AT_A_POSITION}: fullmatch of a line"),
    "markdown_sections.FENCE_OPENER": (["LEAD"], f"{MATCHED_AT_A_POSITION}: fullmatch of a line"),
    "markdown_sections.LIST_ITEM": (["LEAD"], f"{MATCHED_AT_A_POSITION}: fullmatch of a line"),
    "markdown_sections.QUOTE_MARKER": (["LEAD"], f"{MATCHED_AT_A_POSITION}: match at a line's start"),
    "markdown_sections.THEMATIC_BREAK": (
        ["UNKNOWN"],
        "a back reference to the marker in a repeat, only fullmatched; the marker and the blanks around it share no"
        " character",
    ),
    "text_lines.KEPT_LINE": (
        ["LEAD"],
        "searched, but its second alternative matches the rest of a last line without a break wherever the first fails",
    ),
    "versions.re.finditer at line 41": (["UNKNOWN"], "built by versions.pattern, whose output the test below reads"),
    "versions.re.fullmatch at line 50": (["UNKNOWN"], "built by versions.pattern, whose output the test below reads"),
}


def _held_patterns(module: types.ModuleType) -> Iterator[tuple[str, str, int]]:
    """Each text pattern `module` holds, as an attribute or one level inside a dict, list, or tuple, by name."""
    for name, value in vars(module).items():
        held = (
            [(name, value)]
            if isinstance(value, re.Pattern)
            else [(f"{name}[{key!r}]", each) for key, each in value.items()]
            if isinstance(value, dict)
            else [(f"{name}[{index}]", each) for index, each in enumerate(value)]
            if isinstance(value, list | tuple)
            else []
        )
        for label, each in held:
            if isinstance(each, re.Pattern) and isinstance(each.pattern, str):
                yield label, each.pattern, each.flags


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


def _passed_patterns(module: types.ModuleType) -> Iterator[tuple[str, str | None, int]]:
    """Each pattern `module`'s functions pass to a function of `re`, by line, with the flags the call passes: its text
    when it is a literal or a module-level string and the flags are read, or None for any other form. A pattern the
    module compiles as it loads is one it holds."""
    tree = ast.parse(inspect.getsource(module))
    functions = [
        node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda)
    ]
    for node in sorted(
        {id(each): each for function in functions for each in ast.walk(function)}.values(),
        key=lambda each: (getattr(each, "lineno", 0), getattr(each, "col_offset", 0)),
    ):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "re"
            and node.func.attr in FLAGS_AT
            and node.args
        ):
            continue
        given = node.args[0]
        text = (
            given.value
            if isinstance(given, ast.Constant) and isinstance(given.value, str)
            else value
            if isinstance(given, ast.Name) and isinstance(value := getattr(module, given.id, None), str)
            else None
        )
        flags = _passed_flags(node, node.func.attr)
        yield f"re.{node.func.attr} at line {node.lineno}", None if flags is None else text, flags or 0


def class_a_shapes() -> dict[str, list[str]]:
    """Every shape the class (a) modules hold, by module and pattern, with UNKNOWN for a pattern not read."""
    found: dict[str, list[str]] = {}
    for module in CLASS_A_MODULES:
        name = module.__name__
        for label, text, flags in [*_held_patterns(module), *_passed_patterns(module)]:
            held = ["UNKNOWN"] if text is None else shapes(text, flags)
            if held:
                found[f"{name}.{label}"] = held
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
    return shapes(rf"\A(?:{pattern.pattern})\Z", pattern.flags)


def test_the_class_a_modules_hold_no_backtracking_shape_but_those_known() -> None:
    found = class_a_shapes()
    assert {name: held for name, held in found.items() if KNOWN.get(name, ([], ""))[0] != held} == {}
    assert sorted(set(KNOWN) - set(found)) == [], "a known shape no longer held"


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
        pytest.param(r"(?:[ \t]*(?:>|[-*+])[ \t]*)*#", ["LOOP"], id="container-markers"),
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
        pytest.param(r"(?:[ \t]*(?:>|[-*+])[ \t])*#", id="container-markers-each-ending-in-one-blank"),
        pytest.param(r"^\s+$", id="blanks-anchored"),
        pytest.param(r"(?<![a-z])[a-z]+:[0-9]+", id="a-run-refused-a-start-inside-itself"),
        pytest.param(r"(?>[ \t]*)[ \t]*x", id="an-atomic-group"),
        pytest.param(r"[ \t]*+[ \t]*x", id="a-possessive-repeat"),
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
        pytest.param(r"(?:x|)*b", ["UNKNOWN"], id="an-alternative-matching-nothing-in-a-repeat"),
        pytest.param(
            "[\u4e00-\u4eff]*[\u4e80]*x", ["ADJACENT", "LEAD"], id="runs-sharing-a-character-past-the-alphabet"
        ),
        pytest.param("(?i)k*[\u2120-\u212f]*x", ["ADJACENT", "LEAD"], id="a-letter-folded-to-one-past-the-alphabet"),
        pytest.param(r"(?<!\s)\s+:x", ["LEAD"], id="a-lookbehind-never-covers-a-class-past-the-alphabet"),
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
    )
    exec(compile(source, "passing", "exec"), vars(module))  # noqa: S102 - the fixture's own source, written above
    monkeypatch.setattr(inspect, "getsource", lambda _module: source)  # the fixture has no file to read
    assert list(_passed_patterns(module)) == [
        ("re.search at line 4", "[ \t]*:?[ \t]*x", 0),
        ("re.match at line 6", "[ \t]+x", 0),
        ("re.search at line 8", None, 0),
        ("re.split at line 10", "a+b", re.IGNORECASE | re.MULTILINE),
        ("re.fullmatch at line 12", None, 0),
        ("re.sub at line 14", None, 0),
    ]


def test_a_pattern_held_in_a_dict_list_or_tuple_is_read() -> None:
    module = types.ModuleType("holding")
    vars(module).update(TABLE={"key": re.compile("a+b")}, PAIR=(re.compile("c"), "c"), SOLE=re.compile("d"))
    assert sorted(_held_patterns(module)) == [
        ("PAIR[0]", "c", re.UNICODE),
        ("SOLE", "d", re.UNICODE),
        ("TABLE['key']", "a+b", re.UNICODE),
    ]
