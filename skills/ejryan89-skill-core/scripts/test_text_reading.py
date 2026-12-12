"""The text-read probe of a scaling test, and its own tests.

`assert_reads_per_character` holds that a reading reads no more than a bound of characters for each character of its
input: the work a reading does inside C, which `test_steps_in_proportion`'s counter cannot see, summed through three
seams, never timed.

- **The input.** The reading is given a `ReadText`, a `str` whose slices and scanning methods add what they read, and
  which carries itself onto every string it gives back: each slice; each piece of `split`, `rsplit`, `splitlines`,
  `partition`, and `rpartition`; the strip family, `replace`, `removeprefix`, `removesuffix`, and the case and padding
  methods; `+` either way and `%`; and `str()` of it, or an f-string holding it alone. So the lines a reader splits off
  and scans again still count.
- **Patterns.** Each compiled pattern a probed module holds, as an attribute or one level inside a dict, list, or tuple
  it holds, and the module's `re`, `re.compile` included, read through a `ReadPattern`: a search adds the text from
  `pos` to the match's end, or to `endpos`; a whole-text call adds the span it covers; and each string a match or a
  call gives back is a `ReadText`.
- **Helpers.** Each named attribute of a probed module adds the length of the first string it is given, and carries
  itself onto what it returns.

A failed `match` at one position adds one, as one character tried, so a reader that matches a pattern at the start of
each line of the whole text stays linear. A pattern whose match at one position scans on to the end, and every other
backtracking inside one `re` call, is `test_pattern_shapes`' to refuse.

The reading must read at least its input's length, or the probe fails: a reading that read nothing the probe sees went
round it. These leave the probe, as an exact `str`: `"".join`, an f-string or `format` with other text in it, `bytes`
and `encode`, `io.StringIO`, and the readers in C, such as `json` and `ast`. A reading through one of them alone is
refused by that floor. A reading that copies its text through one after a reading the probe saw, then rescans the
copy at each position, passes: no probed reader does so today, so each site's test is shown failing on a per-position
mutant of its own reading path, and a contributor adding a site shows the same, and runs its test under two hash
seeds, such as `PYTHONHASHSEED=0` and `PYTHONHASHSEED=1`, before it lands, since a reading whose path walks a set may
read another amount under another seed.

The probe replaces module attributes, so it sees every thread that reads through a probed module; no suite runs a
second thread through one. It then reads the plain text the same way and fails when the two readings give different
results, so a reader that takes another path for a `str` subclass, by `type(text) is str`, and a call the probe passes
on wrongly, both fail rather than measure another reading.
"""

from __future__ import annotations

import dataclasses
import re
import reprlib
import sys
import types
import warnings
from collections.abc import Callable, Iterable, Iterator
from contextlib import ExitStack, contextmanager
from typing import Any, cast, override
from unittest import mock

import pytest


class Reading:
    """What one reading read, in all and through each seam."""

    def __init__(self) -> None:
        self.read = 0
        self.by_seam: dict[str, int] = {}
        self.result: object = None

    def add(self, seam: str, amount: int) -> None:
        self.read += amount
        self.by_seam[seam] = self.by_seam.get(seam, 0) + amount


def _span(length: int, start: Any, end: Any) -> tuple[int, int]:
    begin, stop, _ = slice(start, end).indices(length)
    return begin, max(begin, stop)


def _carried(value: Any, reading: Reading) -> Any:
    """A string derived from the input, or each string in a list or tuple of them, as a ReadText."""
    if isinstance(value, str) and not isinstance(value, ReadText):
        return ReadText(value, reading)
    if isinstance(value, list | tuple):
        return type(value)(_carried(each, reading) for each in value)
    return value


class ReadText(str):
    """The input text: each slice adds its length, each scanning method the part of the text it scanned, and each
    string it gives back is a ReadText adding to the same reading."""

    reading: Reading

    def __new__(cls, text: str, reading: Reading) -> ReadText:
        made = str.__new__(cls, text)
        made.reading = reading
        return made

    @override
    def __getitem__(self, key: Any) -> str:
        piece = str.__getitem__(self, key)
        if isinstance(key, slice):
            self.reading.add("slice", len(piece))
            return ReadText(piece, self.reading)
        return piece

    @override
    def __str__(self) -> str:
        return self

    @override
    def __format__(self, spec: str) -> str:
        return self if not spec else ReadText(str.__format__(self, spec), self.reading)

    @override
    def __add__(self, other: str) -> str:
        return ReadText(str.__add__(self, other), self.reading)

    def __radd__(self, other: str) -> str:
        return ReadText(str.__add__(other, self), self.reading)

    @override
    def __mod__(self, values: Any) -> str:
        return ReadText(str.__mod__(self, values), self.reading)

    @override
    def __iter__(self) -> Iterator[str]:
        self.reading.add("iter", len(self))
        return str.__iter__(self)

    @override
    def __contains__(self, sub: object) -> bool:
        self.reading.add("in", len(self))
        return str.__contains__(self, sub)  # type: ignore[operator]  # str's own containment, given any object

    @override
    def count(self, sub: str, start: Any = None, end: Any = None) -> int:
        begin, stop = _span(len(self), start, end)
        self.reading.add("str.count", stop - begin)
        return str.count(self, sub, start, end)

    @override
    def find(self, sub: str, start: Any = None, end: Any = None) -> int:
        begin, stop = _span(len(self), start, end)
        found = str.find(self, sub, start, end)
        self.reading.add("str.find", (found + len(sub) if found >= 0 else stop) - begin)
        return found

    @override
    def index(self, sub: str, start: Any = None, end: Any = None) -> int:
        self.find(sub, start, end)
        return str.index(self, sub, start, end)

    @override
    def rfind(self, sub: str, start: Any = None, end: Any = None) -> int:
        begin, stop = _span(len(self), start, end)
        found = str.rfind(self, sub, start, end)
        self.reading.add("str.rfind", stop - (found if found >= 0 else begin))
        return found

    @override
    def rindex(self, sub: str, start: Any = None, end: Any = None) -> int:
        self.rfind(sub, start, end)
        return str.rindex(self, sub, start, end)

    @override
    def startswith(self, prefix: Any, start: Any = None, end: Any = None) -> bool:
        self.reading.add("str.startswith", 1)
        return str.startswith(self, prefix, start, end)

    @override
    def endswith(self, suffix: Any, start: Any = None, end: Any = None) -> bool:
        self.reading.add("str.endswith", 1)
        return str.endswith(self, suffix, start, end)


# The methods that read the whole text and may give back strings derived from it.
WHOLE_TEXT_METHODS = (
    "split",
    "rsplit",
    "splitlines",
    "partition",
    "rpartition",
    "replace",
    "strip",
    "lstrip",
    "rstrip",
    "removeprefix",
    "removesuffix",
    "lower",
    "upper",
    "casefold",
    "title",
    "capitalize",
    "swapcase",
    "ljust",
    "rjust",
    "center",
    "zfill",
    "expandtabs",
    "translate",
    "encode",
    "isspace",
    "isascii",
    "isdigit",
    "isdecimal",
    "isalnum",
    "isalpha",
    "isidentifier",
)


def _whole(name: str) -> Callable[..., Any]:
    method = getattr(str, name)

    def whole(self: ReadText, *args: Any, **kwargs: Any) -> Any:
        self.reading.add(f"str.{name}", len(self))
        return _carried(method(self, *args, **kwargs), self.reading)

    return whole


for _name in WHOLE_TEXT_METHODS:
    setattr(ReadText, _name, _whole(_name))


class ReadMatch:
    """A match whose groups are ReadTexts."""

    def __init__(self, match: re.Match[str], reading: Reading) -> None:
        self.match, self.reading = match, reading

    def __getattr__(self, name: str) -> Any:
        return getattr(self.match, name)

    def __getitem__(self, group: Any) -> Any:
        return _carried(self.match[group], self.reading)

    def __bool__(self) -> bool:
        return True

    def group(self, *groups: Any) -> Any:
        return _carried(self.match.group(*groups), self.reading)

    def groups(self, default: Any = None) -> Any:
        return _carried(self.match.groups(default), self.reading)

    def groupdict(self, default: Any = None) -> dict[str, Any]:
        return {name: _carried(value, self.reading) for name, value in self.match.groupdict(default).items()}


class ReadPattern:
    """A compiled pattern whose calls add the text each read: a search from `pos` to the match's end, or to `endpos`
    when nothing matches; a match at one position what it matched, or one when it fails; and every other call the
    span it covers."""

    def __init__(self, pattern: re.Pattern[str], reading: Reading) -> None:
        self.pattern, self.reading = pattern, reading

    def __getattr__(self, name: str) -> Any:
        return getattr(self.pattern, name)

    def _bounds(self, string: str, pos: int, endpos: int | None) -> tuple[int, int]:
        """The part of `string` a call between `pos` and `endpos` reads, each clamped to the text as `re` clamps it."""
        begin = min(max(pos, 0), len(string))
        stop = len(string) if endpos is None else min(max(endpos, 0), len(string))
        return begin, max(begin, stop)

    def _matched(self, found: re.Match[str] | None) -> ReadMatch | None:
        return None if found is None else ReadMatch(found, self.reading)

    def search(self, string: str, pos: int = 0, endpos: int | None = None) -> ReadMatch | None:
        begin, stop = self._bounds(string, pos, endpos)
        found = self.pattern.search(string, pos, sys.maxsize if endpos is None else endpos)
        self.reading.add("pattern", (found.end() if found else stop) - begin)
        return self._matched(found)

    def match(self, string: str, pos: int = 0, endpos: int | None = None) -> ReadMatch | None:
        begin, _ = self._bounds(string, pos, endpos)
        found = self.pattern.match(string, pos, sys.maxsize if endpos is None else endpos)
        self.reading.add("pattern", found.end() - begin if found else 1)
        return self._matched(found)

    def fullmatch(self, string: str, pos: int = 0, endpos: int | None = None) -> ReadMatch | None:
        begin, stop = self._bounds(string, pos, endpos)
        self.reading.add("pattern", stop - begin)
        return self._matched(self.pattern.fullmatch(string, pos, sys.maxsize if endpos is None else endpos))

    def finditer(self, string: str, pos: int = 0, endpos: int | None = None) -> Iterator[ReadMatch]:
        begin, stop = self._bounds(string, pos, endpos)
        self.reading.add("pattern", stop - begin)
        return (
            ReadMatch(found, self.reading)
            for found in self.pattern.finditer(string, pos, sys.maxsize if endpos is None else endpos)
        )

    def findall(self, string: str, pos: int = 0, endpos: int | None = None) -> list[Any]:
        begin, stop = self._bounds(string, pos, endpos)
        self.reading.add("pattern", stop - begin)
        return cast(
            list[Any],
            _carried(self.pattern.findall(string, pos, sys.maxsize if endpos is None else endpos), self.reading),
        )

    def _replacement(self, repl: Any) -> Any:
        return repl if not callable(repl) else lambda found: repl(ReadMatch(found, self.reading))

    def sub(self, repl: Any, string: str, count: int = 0) -> str:
        self.reading.add("pattern", len(string))
        return cast(str, _carried(self.pattern.sub(self._replacement(repl), string, count), self.reading))

    def subn(self, repl: Any, string: str, count: int = 0) -> tuple[str, int]:
        self.reading.add("pattern", len(string))
        replaced, made = self.pattern.subn(self._replacement(repl), string, count)
        return _carried(replaced, self.reading), made

    def split(self, string: str, maxsplit: int = 0) -> list[Any]:
        self.reading.add("pattern", len(string))
        return cast(list[Any], _carried(self.pattern.split(string, maxsplit), self.reading))


# text_lines' readers of a text's lines, which a probed reader numbers its lines through: each a helper the probe
# reads through, given a module that holds it.
LINE_HELPERS = ("line_starts", "line_index", "text_lines")

# The module-level functions of `re` that read a text through a pattern, each with where `flags` stands among the
# arguments after the pattern, as `re` declares them.
RE_READERS = {"search": 1, "match": 1, "fullmatch": 1, "finditer": 1, "findall": 1, "sub": 3, "subn": 3, "split": 2}


def _re_reader(name: str, flags_at: int, reading: Reading) -> Callable[..., Any]:
    """`re`'s module-level `name`, reading through a ReadPattern, its arguments taken as `re` takes them."""

    def call(pattern: Any, *args: Any, **kwargs: Any) -> Any:
        if len(args) > flags_at + 1:
            raise TypeError(f"re.{name} takes at most {flags_at + 2} positional arguments, {len(args) + 1} given")
        flags = args[flags_at] if len(args) > flags_at else kwargs.pop("flags", 0)
        compiled = re.compile(pattern.pattern if isinstance(pattern, ReadPattern) else pattern, flags)
        return getattr(ReadPattern(compiled, reading), name)(*args[:flags_at], **kwargs)

    return call


def _read_re(reading: Reading) -> types.SimpleNamespace:
    """`re`, whose compiled patterns and module-level readers read through a ReadPattern."""
    namespace = types.SimpleNamespace(**{name: getattr(re, name) for name in dir(re) if not name.startswith("__")})
    namespace.compile = lambda pattern, flags=0: ReadPattern(re.compile(pattern, flags), reading)
    for name, flags_at in RE_READERS.items():
        setattr(namespace, name, _re_reader(name, flags_at, reading))
    return namespace


def _probed(value: Any, reading: Reading) -> Any:
    """`value` with each text pattern it is, or holds one level down in a dict, list, tuple, or frozen dataclass, read
    through a ReadPattern; or `value` itself when it holds none."""
    if isinstance(value, re.Pattern) and isinstance(value.pattern, str):
        return ReadPattern(value, reading)
    if isinstance(value, dict) and any(isinstance(each, re.Pattern) for each in value.values()):
        return {key: _probed(each, reading) if isinstance(each, re.Pattern) else each for key, each in value.items()}
    if isinstance(value, list | tuple) and any(isinstance(each, re.Pattern) for each in value):
        return type(value)(_probed(each, reading) if isinstance(each, re.Pattern) else each for each in value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        fields = {
            field.name: ReadPattern(getattr(value, field.name), reading)
            for field in dataclasses.fields(value)
            if isinstance(getattr(value, field.name), re.Pattern)
        }
        return dataclasses.replace(value, **fields) if fields else value
    return value


@contextmanager
def reading_through(modules: Iterable[types.ModuleType], helpers: Iterable[str] = ()) -> Iterator[Reading]:
    """Each module's patterns and `re`, and each of its attributes named in `helpers`, read into one Reading."""
    reading = Reading()
    named = set(helpers)
    with ExitStack() as stack:
        for module in modules:
            for name, value in list(vars(module).items()):
                probed = _probed(value, reading)
                if probed is not value:
                    stack.enter_context(mock.patch.object(module, name, probed))
            if getattr(module, "re", None) is re:
                stack.enter_context(mock.patch.object(module, "re", _read_re(reading)))
            for name in named & set(vars(module)):
                stack.enter_context(mock.patch.object(module, name, _helper(getattr(module, name), name, reading)))
        yield reading


def _helper(helper: Callable[..., Any], name: str, reading: Reading) -> Callable[..., Any]:
    def read(*args: Any, **kwargs: Any) -> Any:
        reading.add(f"helper {name}", len(next((each for each in args if isinstance(each, str)), "")))
        return _carried(helper(*args, **kwargs), reading)

    return read


def characters_read(
    read: Callable[[str], object], text: str, modules: Iterable[types.ModuleType], helpers: Iterable[str] = ()
) -> Reading:
    """What `read` reads of `text`, through every seam, given it as a ReadText, and what it gave back."""
    with reading_through(modules, helpers) as reading:
        reading.result = read(ReadText(text, reading))
    return reading


def assert_reads_per_character(
    read: Callable[[str], object],
    text: str,
    per_character: float,
    modules: Iterable[types.ModuleType],
    helpers: Iterable[str] = (),
) -> None:
    """Fail when `read` reads `per_character` times the characters of `text` or more, the reading a site guards
    against; fewer than `text` holds, a reading that went round the probe; or when it gives back another result than
    the same reading of the plain text, a reading the probe changed."""
    reading = characters_read(read, text, modules, helpers)
    plain = read(text)
    if reading.result != plain:
        pytest.fail(f"the probed reading gave {reprlib.repr(reading.result)}, the plain one {reprlib.repr(plain)}")
    seams = ", ".join(f"{seam} {amount}" for seam, amount in sorted(reading.by_seam.items()))
    if reading.read < len(text):
        pytest.fail(f"{reading.read} characters read of {len(text)}: the reading went round the probe ({seams})")
    if reading.read >= per_character * len(text):
        pytest.fail(f"{reading.read / len(text):.2f} characters read per character, at least {per_character} ({seams})")


# A module of patterns and helpers for the probe's own tests, as a probed reader's module holds them.
reader = types.ModuleType("reader")
vars(reader).update(
    re=re,
    NEWLINE=re.compile("\n"),
    OPENER=re.compile("<!--"),
    CLOSER=re.compile("-->"),
    LEADING_BLANKS=re.compile("[ \t]*"),
    TABLE={"word": re.compile("[a-z]+")},
    PAIR=(re.compile("a"), "a"),
)


def line_starts(text: str) -> list[int]:
    """Where each line of `text` starts."""
    return [0, *(found.end() for found in reader.NEWLINE.finditer(text))]


reader.__dict__["line_starts"] = line_starts


def lines_numbered(text: str) -> list[int]:
    """The line of each `x`, from the line starts found once."""
    starts = reader.line_starts(text)
    line, numbered = 0, []
    for position in range(len(text)):
        while line + 1 < len(starts) and starts[line + 1] <= position:
            line += 1
        if text[position] == "x":
            numbered.append(line)
    return numbered


def lines_counted_from_the_start(text: str) -> list[int]:
    """The line of each `x`, counted from the text's start, as line numbering once read."""
    return [text.count("\n", 0, position) for position in range(len(text)) if text[position] == "x"]


def lines_split_from_the_start(text: str) -> list[int]:
    """The line of each `x`, from a split of the text before it, as skill_inventory once numbered."""
    return [len(text[:position].splitlines()) for position in range(len(text)) if text[position] == "x"]


def comments_closed(text: str) -> int:
    """Each opener's closer, searched for from the opener."""
    closed, position = 0, 0
    while (opener := reader.OPENER.search(text, position)) is not None:
        closer = reader.CLOSER.search(text, opener.end())
        if closer is None:
            break
        closed, position = closed + 1, closer.end()
    return closed


def comments_closed_from_the_start(text: str) -> int:
    """Each opener's closer, searched for from the text's start and skipped up to the opener."""
    closed, position = 0, 0
    while (opener := reader.OPENER.search(text, position)) is not None:
        closer = next((each for each in reader.CLOSER.finditer(text) if each.start() >= opener.end()), None)
        if closer is None:
            break
        closed, position = closed + 1, closer.end()
    return closed


def lines_rescanned(text: str) -> int:
    """Each line's spaces counted again from the line's start at each character: quadratic in a line's length."""
    return sum(line.count(" ", 0, end) for line in text.splitlines() for end in range(len(line)))


def blanks_matched_per_line(text: str) -> int:
    """The leading blanks of each line, matched at its start in the whole text."""
    return sum(reader.LEADING_BLANKS.match(text, start).end() - start for start in reader.line_starts(text))


def compiled_in_the_call(text: str) -> int:
    """A pattern compiled during the reading, searched from the start for each line."""
    newline = reader.re.compile("\n")
    return sum(len(newline.findall(text, 0, end)) for end in reader.line_starts(text))


def copied_by_an_fstring(text: str) -> int:
    """The text copied by an f-string, then counted from its start at each line."""
    copy = f"{text}"
    return sum(copy.count("\n", 0, end) for end in range(0, len(copy), 4))


def copied_by_a_join(text: str) -> int:
    """The text copied by a join, which leaves the probe, then counted from its start at each line."""
    copy = "".join([text])
    return sum(copy.count("\n", 0, end) for end in range(0, len(copy), 4))


def words_rescanned_from_a_group(text: str) -> int:
    """Each match's text, taken from its group and scanned again from its start for each of its characters."""
    total = 0
    for found in reader.TABLE["word"].finditer(text):
        word = found.group()
        total += sum(word.count("a", 0, end) for end in range(len(word)))
    return total


def held_in_a_tuple(text: str) -> int:
    """A pattern held in a tuple, searched from the start for each line."""
    pattern, _ = reader.PAIR
    return sum(len(pattern.findall(text, 0, end)) for end in reader.line_starts(text))


LINES = "ab x\n" * 400
LONG_LINES = ("a " * 200 + "\n") * 4
COMMENTS = "<!-- a -->" * 400
WORDS = "a" * 400 + " "


@pytest.mark.parametrize(
    ("read", "text", "helpers"),
    [
        pytest.param(lines_numbered, LINES, ["line_starts"], id="line-starts-found-once"),
        pytest.param(comments_closed, COMMENTS, [], id="closers-searched-from-each-opener"),
        pytest.param(blanks_matched_per_line, "  a\n" * 400, ["line_starts"], id="a-failed-match-counts-one"),
    ],
)
def test_a_linear_reading_reads_a_bounded_number_of_characters_per_character(
    read: Callable[[str], object], text: str, helpers: list[str]
) -> None:
    assert_reads_per_character(read, text, 8, [reader], helpers)


@pytest.mark.parametrize(
    ("read", "text", "seam"),
    [
        pytest.param(lines_counted_from_the_start, LINES, "str.count", id="counted-from-the-start"),
        pytest.param(lines_split_from_the_start, LINES, "slice", id="a-prefix-split-per-position"),
        pytest.param(comments_closed_from_the_start, COMMENTS, "pattern", id="a-search-from-the-start-per-opener"),
        pytest.param(lines_rescanned, LONG_LINES, "str.count", id="a-line-from-splitlines-rescanned"),
        pytest.param(compiled_in_the_call, LINES, "pattern", id="a-pattern-compiled-in-the-call"),
        pytest.param(copied_by_an_fstring, LINES, "str.count", id="an-fstring-copy-rescanned"),
        pytest.param(words_rescanned_from_a_group, WORDS * 2, "str.count", id="a-group-rescanned"),
        pytest.param(held_in_a_tuple, LINES, "pattern", id="a-pattern-held-in-a-tuple"),
    ],
)
def test_a_reading_that_rereads_its_text_fails_through_the_seam_that_saw_it(
    read: Callable[[str], object], text: str, seam: str
) -> None:
    with pytest.raises(pytest.fail.Exception, match=rf"characters read per character, at least 8 \(.*{seam} \d+"):
        assert_reads_per_character(read, text, 8, [reader], ["line_starts"])


def test_a_reading_that_went_round_the_probe_is_refused() -> None:
    with pytest.raises(pytest.fail.Exception, match=r"^0 characters read of 2000: the reading went round the probe"):
        assert_reads_per_character(copied_by_a_join, LINES, 1e9, [reader])


def test_a_helper_adds_the_text_it_is_given_and_a_pattern_what_it_scans() -> None:
    with reading_through([reader], ["line_starts"]) as reading:
        starts = reader.line_starts(ReadText("a\nb", reading))
    assert starts == [0, 2]
    assert reading.by_seam == {"helper line_starts": 3, "pattern": 3}


def test_the_probe_puts_back_every_pattern_helper_and_re_it_replaced() -> None:
    held = dict(vars(reader))
    characters_read(lines_numbered, LINES, [reader], ["line_starts"])
    assert vars(reader) == held


def test_a_derived_string_keeps_adding_to_the_reading() -> None:
    reading = Reading()
    text = ReadText("ab\ncd", reading)
    first, _ = text.splitlines()
    assert isinstance(first, ReadText)
    assert isinstance(f"{text}", ReadText)
    assert isinstance(str(text), ReadText)
    assert isinstance(text + "x", ReadText)
    assert isinstance("x" + text, ReadText)
    assert not isinstance("".join([text]), ReadText)  # a join leaves the probe, as the docstring says
    first.count("a")
    assert reading.by_seam == {"str.splitlines": 5, "str.count": 2}


@pytest.mark.parametrize(
    ("name", "args"),
    [
        pytest.param("search", ("B", "aB", re.IGNORECASE), id="search-flags-third"),
        pytest.param("search", ("b", "aB"), id="search-no-flags"),
        pytest.param("match", ("A", "ab", re.IGNORECASE), id="match-flags-third"),
        pytest.param("fullmatch", ("a.b", "a\nb", re.DOTALL), id="fullmatch-flags-third"),
        pytest.param("finditer", ("A", "aba", re.IGNORECASE), id="finditer-flags-third"),
        pytest.param("findall", ("A", "aba", re.IGNORECASE), id="findall-flags-third"),
        pytest.param("sub", ("A", "x", "aba", 0, re.IGNORECASE), id="sub-flags-fifth"),
        pytest.param("subn", ("A", "x", "aba", 1, re.IGNORECASE), id="subn-flags-fifth"),
        pytest.param("split", ("A", "aba", 0, re.IGNORECASE), id="split-flags-fourth"),
    ],
)
def test_a_module_level_reader_of_re_takes_its_arguments_as_re_does(name: str, args: tuple[Any, ...]) -> None:
    def spans(result: Any) -> Any:
        if isinstance(result, Iterator):
            result = list(result)
        if isinstance(result, list):
            return [spans(each) for each in result]
        return None if result is None else result if not hasattr(result, "span") else (result.span(), result.group())

    pattern, *rest = args
    # `re` warns of `count` and `maxsplit` given by position, the form a call passing `flags` by position takes.
    with warnings.catch_warnings(), reading_through([reader]) as reading:
        warnings.simplefilter("ignore", DeprecationWarning)
        probed = getattr(reader.re, name)(
            pattern, *[ReadText(each, reading) if isinstance(each, str) else each for each in rest]
        )
        plain = getattr(re, name)(*args)
    assert spans(probed) == spans(plain)


def test_a_reader_of_re_given_more_arguments_than_re_takes_raises_as_re_does() -> None:
    with pytest.raises(TypeError), reading_through([reader]):
        reader.re.search("a", "a", 0, 0)
    with pytest.raises(TypeError):
        re.search("a", "a", 0, 0)  # type: ignore[call-overload]  # the call re itself refuses


def test_a_search_from_past_the_text_s_end_reads_nothing() -> None:
    with reading_through([reader]) as reading:
        text = ReadText("ab", reading)
        assert reader.NEWLINE.search(text, 8) is None
        assert reader.NEWLINE.fullmatch(text, 8) is None
        assert reader.NEWLINE.match(text, -4, -2) is None
    assert reading.by_seam == {"pattern": 1}


def read_only_an_exact_str(text: str) -> int:
    """The newlines of a text, read through the patterns only when it is an exact `str`."""
    return len(reader.NEWLINE.findall(text)) if type(text) is str else text.count("\n") + 1


def test_a_reading_the_probe_changes_fails_on_its_result() -> None:
    with pytest.raises(pytest.fail.Exception, match=r"^the probed reading gave 401, the plain one 400$"):
        assert_reads_per_character(read_only_an_exact_str, LINES, 8, [reader])
