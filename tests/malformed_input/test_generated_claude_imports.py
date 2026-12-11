"""audit-ai-config's CLAUDE.md import reader, held to recorded readings and to the one property its gates must keep.

The reader recognizes three forms in which Claude Code's lexer reads a line otherwise than its readings did before (a
setext list item, the lines after empty items, and a lone tag after a heading), and changes only the lines of those
forms (`_gates`). This suite holds that from three sides:

- tools/reader_outputs.py records what read_claude_imports returns, with and without its gates, on a fixed set of
  documents: a grid of lone tags after each kind of heading and break, and in its forms file each form's
  reproductions, inputs a differential review against Claude Code's lexer found, and documents chosen because they
  fire each gate or none. Validation fails while the record is stale, as for every recorded reader.
- tests/fixtures/claude-imports/claude-code-loads.json records what Claude Code loads for each of those documents. It
  holds Claude Code's outputs only, never its code: each document was read offline with the lexer of the Claude Code
  version it names and its loader's front-matter split, which takes a leading byte-order mark off and then the front
  matter when another `---` stands at the fourth character or later. Every path it loads that the reading without the
  gates names as loading or unknown, the gated reading names as loading or unknown, and every such path the reading
  without the gates names anywhere, the gated reading names somewhere. To record it again, for another Claude Code
  version or for documents added to the reader's forms, read every document the reader's grid and forms file hold
  through that version's lexer the same way, and write each document's text and the paths its import reader loads,
  with the version, in this file's shape.
- The generated tests state the property for any text: each line no gate recognizes reads exactly as without the
  gates; a lone tag's block names inside HTML every path the reading without the gates gives it; and a recognized list
  line loses only a path that stands inside its one plain code span. Each gate's form is built directly, whole or with
  one named condition broken, and the gate is held to recognize every whole form and no broken one.

The port of marked v15.0.0's block lexer (`_port_imports`), which read_claude_imports does not call yet, is held from
three sides of its own:

- Every document of claude-code-loads.json and of tests/fixtures/claude-imports/port-acceptance.json, which records
  Claude Code's loads the same way for the rows of the issues the port closes, the rows its reviews asked for, the forms
  where marked v15.0.0 and Claude Code's lexer part, each cut down to what still parts them, and a seeded sample of
  generated documents: the port names every path Claude Code loads as loading or unknown, and loads none it does not.
  The number of port-acceptance.json's documents is pinned, so an emptied or shortened file fails rather than passing
  with nothing to read.
- Both fixtures name the newest Claude Code the README's supported-runtimes table names, so a README that raises it
  fails until both are read again through that version's lexer.
- The generated property: any text joined from the pieces of Markdown's blocks and the characters JavaScript and Python
  read apart lexes without raising, its top-level steps take the text in order up to a blockquote or its end, and its
  tokens' raw text is what those steps took.

Every generated test runs deterministically, as "Generated tests" in docs/dependency-updates.md says. The empty text
is always among the examples, since its reading once raised IndexError.
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

import pytest
from hypothesis import HealthCheck, configuration, example, given, settings
from hypothesis import strategies as st
from reader_table import REPOSITORY

sys.path.insert(0, str(REPOSITORY))
sys.path.insert(0, str(REPOSITORY / "skills" / "ejryan89-skill-core" / "scripts"))

from skill_roots import sibling_scripts
from text_lines import text_lines

sys.path.insert(0, str(sibling_scripts("audit-ai-config")))

import audit_ai_config
import marked_block

from tools import reader_outputs

FIXTURES = REPOSITORY / "tests" / "fixtures" / "claude-imports"
LINE_ENDS = ("\n", "\r\n", "\r")

# The budget: examples per test, with no deadline and no too_slow health check, which fail on wall-clock time, so a slow
# leg is never a failure; derandomize and no database, so every run tries the same examples.
GENERATED = settings(
    derandomize=True,
    database=None,
    max_examples=300,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)


@pytest.fixture(autouse=True, scope="module")
def hypothesis_storage() -> Iterator[None]:
    """Hypothesis's own files in a temporary folder of this suite's, never a .hypothesis folder in the checkout."""
    checkout = REPOSITORY / ".hypothesis"
    before = hypothesis_files(checkout)
    with tempfile.TemporaryDirectory(prefix="hypothesis-") as folder:
        configuration.set_hypothesis_home_dir(folder)
        try:
            yield
        finally:
            configuration.set_hypothesis_home_dir(None)
    assert hypothesis_files(checkout) == before, "a generated test wrote into .hypothesis in the checkout"


def hypothesis_files(folder: Path) -> dict[str, tuple[int, int]] | None:
    """Each file in a .hypothesis folder with its size and modification time, or None when there is none: a folder an
    earlier run outside the runner left must stay as it was, as a missing one must stay missing."""
    if not folder.exists():
        return None
    return {
        path.relative_to(folder).as_posix(): (path.stat().st_size, path.stat().st_mtime_ns)
        for path in folder.rglob("*")
        if path.is_file()
    }


def recorded(name: str) -> list[dict[str, object]]:
    """The documents a fixture file records, in order."""
    documents: list[dict[str, object]] = json.loads((FIXTURES / name).read_text(encoding="utf-8"))["documents"]
    return documents


def reading(imports: audit_ai_config.ClaudeImports) -> dict[str, list[str]]:
    """A reading as the fixtures record it."""
    return {
        "loaded": imports.loaded,
        "in_html": imports.in_html,
        "in_unsure_code": imports.in_unsure_code,
        "in_unsure_markup": imports.in_unsure_markup,
    }


def joined(by_line: list[audit_ai_config.ClaudeImports]) -> audit_ai_config.ClaudeImports:
    """One reading of a file from its lines' readings, each list in line order."""
    return audit_ai_config.ClaudeImports(
        [path for line in by_line for path in line.loaded],
        [path for line in by_line for path in line.in_html],
        [path for line in by_line for path in line.in_unsure_code],
        [path for line in by_line for path in line.in_unsure_markup],
    )


def every_path(imports: audit_ai_config.ClaudeImports) -> Counter[str]:
    """Every path a reading names, wherever it names it, each as often as it is named."""
    return Counter(imports.loaded + imports.in_html + imports.in_unsure_code + imports.in_unsure_markup)


CLAUDE_CODE_LOADS = recorded("claude-code-loads.json")
DOCUMENT_IDS = [f"document-{index}" for index in range(len(CLAUDE_CODE_LOADS))]
RECORDED_NAME = "audit_ai_config.read_claude_imports"


def recorded_forms() -> dict[str, str]:
    """The documents tools/reader_outputs.py records read_claude_imports on: its grid, then its forms file."""
    entry = next(entry for entry in reader_outputs.RECORDED if entry.name == RECORDED_NAME)
    return {**entry.grid(), **reader_outputs.reproductions(REPOSITORY, RECORDED_NAME)}


@pytest.mark.parametrize("claude_code", CLAUDE_CODE_LOADS, ids=DOCUMENT_IDS)
def test_the_gated_reading_names_every_path_claude_code_loads_that_the_ungated_reading_named(
    claude_code: dict[str, object],
) -> None:
    """Every path Claude Code loads that the reading without the gates names as loading or unknown is named so still,
    never moved only into the INFO, and every one it names anywhere is named somewhere."""
    text, loads = claude_code["text"], claude_code["loads"]
    assert isinstance(text, str)
    assert isinstance(loads, list)
    before = reading(audit_ai_config.read_claude_imports(text, gated=False))
    after = reading(audit_ai_config.read_claude_imports(text))
    known = ("loaded", "in_unsure_code", "in_unsure_markup")
    named_before = {path for field in before.values() for path in field}
    named_after = {path for field in after.values() for path in field}
    unknown_or_loading = [
        path
        for path in loads
        if any(path in before[field] for field in known) and not any(path in after[field] for field in known)
    ]
    assert unknown_or_loading == []
    assert [path for path in loads if path in named_before and path not in named_after] == []


def test_claude_code_s_loads_are_recorded_for_every_recorded_document_once() -> None:
    """Claude Code's loads name each document the reader's output is recorded on, and no other, once each, and are
    the folder's only file."""
    texts = [text for document in CLAUDE_CODE_LOADS if isinstance(text := document["text"], str)]
    assert len(texts) == len(set(texts)) == len(CLAUDE_CODE_LOADS)
    assert sorted(texts) == sorted(recorded_forms().values())
    assert sorted(path.name for path in FIXTURES.iterdir()) == ["claude-code-loads.json", "port-acceptance.json"]


def plain_span_line(line: str) -> bool:
    """Whether a line holds no backtick, or two single ones with no backslash, <, or [ to pair them otherwise."""
    ticks = line.count("`")
    return ticks == 0 or (ticks == 2 and "``" not in line and not any(character in line for character in "\\<["))


def in_span(line: str) -> Counter[str]:
    """The paths a raw reading of a line finds whose @ stands between its only two backticks."""
    ticks = [column for column, character in enumerate(line) if character == "`"]
    if len(ticks) != 2:
        return Counter()
    return Counter(
        path
        for match in audit_ai_config.RAW_IMPORT.finditer(line)
        if ticks[0] < match.start(1) < ticks[1] and (path := audit_ai_config._import_path(match.group(1)))
    )


# How far a path runs before markup could end it, which a line naming the path writes after its @ too.
PATH_CORE = re.compile(r"[A-Za-z0-9./~-]*")


def lines_naming(lines: list[str], path: str) -> set[int]:
    """The lines with an @, no letter or digit before it, followed by as much of the path as no markup could end."""
    core = PATH_CORE.match(path)
    assert core
    pattern = re.compile(rf"(?<![^\W_])@{re.escape(core.group())}(?![A-Za-z0-9./~-])")
    return {index for index, line in enumerate(lines) if pattern.search(line)}


def loading_or_unknown(imports: audit_ai_config.ClaudeImports) -> set[str]:
    """The paths a reading names as loading or unknown, outside the inside-HTML INFO."""
    return set(imports.loaded + imports.in_unsure_code + imports.in_unsure_markup)


def assert_the_gates_change_only_their_lines(text: str) -> audit_ai_config._Gates:
    """The property, line by line and path by path, and the gates that recognized the text's forms. A gated line
    names a path as unknown only where the reading without the gates names it, and must when another line names it
    too; it loses a path only where no other line names it, so the file's report keeps every path it named."""
    by_line, gates = audit_ai_config._claude_import_lines(text, gated=True)
    without, none = audit_ai_config._claude_import_lines(text, gated=False)
    assert none == audit_ai_config._Gates()
    assert audit_ai_config.read_claude_imports(text) == joined(by_line)
    assert len(by_line) == len(without)
    lines = text_lines(text)
    plain = all(plain_span_line(lines[index]) for index in gates.not_raw)
    for index, (gated, before) in enumerate(zip(by_line, without, strict=True)):
        if index in gates.in_block:
            assert (gated.loaded, gated.in_unsure_code) == ([], [])
            assert set(gated.in_unsure_markup) <= loading_or_unknown(before)
            assert {path for path in loading_or_unknown(before) if lines_naming(lines, path) - {index}} <= set(
                gated.in_unsure_markup
            )
            assert every_path(before) - Counter(gated.in_html) == Counter()
        elif index in gates.not_raw:
            lost = every_path(before) - every_path(gated)
            assert every_path(gated) - every_path(before) == Counter()
            assert lost - in_span(lines[index]) == Counter()
            assert plain or not lost
            assert not [path for path in lost if lines_naming(lines, path) - {index}]
        else:
            assert gated == before
    for path in loading_or_unknown(joined(without)) - loading_or_unknown(joined(by_line)):
        assert len(lines_naming(lines, path)) <= 1, path
    return gates


# Text a recognized line may hold: words, imports, and code spans holding them, each starting as GATE_TEXT_START allows
# and holding nothing GATE_QUIET refuses, so a line of them joined by single spaces is quiet.
WORDS = ("Use", "see", "run", "a", "(note)", '"q"', "'q'", "@x.md", "@y.md", "`cat @x.md`", "`b`", "here")
TEXT_LINES = st.lists(st.sampled_from(WORDS), min_size=1, max_size=4).map(" ".join)
LIST_MARKERS = st.sampled_from(("-", "*", "+", "1.", "2)", "999999999."))
# A line whose one code span holds a path no other line names, which a list form's gate leaves out where the form's
# other lines hold no backtick (`one_span`).
SPAN_LINE = "Use `cat @s.md` here"
# What may stand around a form, a blank line apart: front matter first, a block that ends before the blank line, and a
# block after.
FRONT_MATTERS = ("", "---\nk: v\n---", "---\nnote: @f.md\n---", "﻿---\nk: v\n---")
BLOCKS_BEFORE = (
    "",
    "Intro @i.md",
    "# Heading",
    "```\ncode @c.md\n```",
    "<!-- note @n.md -->",
    "<div>\n@d.md\n</div>",
    "> quote @q.md",
    "- a\n- b @b.md",
    "    indented @k.md",
)
# The blocks after a form include lines naming @x.md again where this reader reads the line otherwise than Claude
# Code's lexer: a numbered item after an indented comment, which it does not read raw, and an indented tag continuing a
# paragraph, or a comment's opener in an HTML block, which it reads as HTML.
BLOCKS_AFTER = (
    "",
    "Outro @o.md",
    "- c @c.md",
    "# End",
    "See @x.md",
    "# T\n  <!-- c -->\n2. Run `cat @x.md now`",
    "Text\n    <div>\n@x.md",
    "<b>\n<!--\n\n@x.md",
)
SETTINGS = st.tuples(
    st.sampled_from(FRONT_MATTERS),
    st.sampled_from(BLOCKS_BEFORE),
    st.sampled_from(BLOCKS_AFTER),
    st.sampled_from(LINE_ENDS),
    st.booleans(),
)


def placed(form: list[str], setting: tuple[str, str, str, str, bool]) -> tuple[str, int]:
    """A file holding a form's lines between the blocks a setting draws, each a blank line apart, its lines ended as
    the setting draws, and the index of the form's first line."""
    front_matter, before, after, end, ends_last = setting
    lines = [line for part in (front_matter, before) if part for line in [*part.split("\n"), ""]]
    first = len(lines)
    lines += form
    if after:
        lines += ["", *after.split("\n")]
    return end.join(lines) + (end if ends_last else ""), first


@st.composite
def one_span(draw: st.DrawFn, lines: list[str]) -> list[str]:
    """The lines as drawn, or, half the time, with their backticks taken out and one of them SPAN_LINE, so the gate
    leaves its path out."""
    if not draw(st.booleans()):
        return lines
    lines = [line.replace("`", "") for line in lines]
    lines[draw(st.integers(0, len(lines) - 1))] = SPAN_LINE
    return lines


@st.composite
def setext_items(draw: st.DrawFn) -> tuple[list[str], int, str]:
    """An item whose text runs on and ends in an = underline, whole or with one condition broken, the index in
    it of the first line the gate recognizes, and the condition broken."""
    lines = [f"{draw(LIST_MARKERS)} {draw(TEXT_LINES)}", *draw(st.lists(TEXT_LINES, min_size=1, max_size=3))]
    lines = [lines[0], *draw(one_span(lines[1:]))]
    underline = "=" * draw(st.integers(1, 4)) + " " * draw(st.integers(0, 2))
    broken = draw(st.sampled_from(("", "indented", "tab", "unquiet", "no continuation", "dash underline")))
    if broken == "indented":
        lines[0] = "  " + lines[0]
    elif broken == "tab":
        lines[-1] += "\tx"
    elif broken == "unquiet":
        lines[-1] += draw(st.sampled_from((" #", " ~", " *", " =", " <", " >", " |", " --", " __", "  x")))
    elif broken == "no continuation":
        lines = lines[:1]
    elif broken == "dash underline":
        underline = "---"
    return [*lines, underline], 0, broken


@st.composite
def empty_item_runs(draw: st.DrawFn) -> tuple[list[str], int, str]:
    """A run of list markers alone and the lines after it, whole or with one condition broken, the index in it
    of the first line the gate recognizes, and the condition broken."""
    markers = [draw(LIST_MARKERS) + draw(st.sampled_from(("", " ", "\t"))) for _ in range(draw(st.integers(1, 3)))]
    text = draw(one_span(draw(st.lists(TEXT_LINES, min_size=1, max_size=3))))
    broken = draw(st.sampled_from(("", "indented", "tab", "digit start")))
    if broken == "indented":
        markers[0] = " " + markers[0]
    elif broken == "tab":
        text[0] += "\tx"
    elif broken == "digit start":
        text[0] = "7 " + text[0]
    return [*markers, *text], len(markers), broken


@st.composite
def lone_tag_blocks(draw: st.DrawFn) -> tuple[list[str], int, str]:
    """A heading, a lone tag after it, and the lines of the block it starts, whole or with one condition
    broken, the index in it of the tag's line, and the condition broken."""
    heading = draw(st.sampled_from(("# T", "## Title", "***", "---", "___", "Title\n===", "Title\n---"))).split("\n")
    name = draw(st.sampled_from(("span", "img", "x-y", "x_y", "SPAN", "a")))
    tag = draw(
        st.sampled_from(
            (
                f"<{name}>",
                f"</{name}>",
                f"<{name}/>",
                f'<{name} src="logo.png">',
                f"<{name} a='b' c=d e>",
                f"<{name} />",
            )
        )
    )
    held = draw(st.lists(TEXT_LINES, max_size=3))
    broken = draw(st.sampled_from(("", "no heading", "raw name", "bad attribute", "tab", "fence", "comment")))
    if broken == "no heading":
        heading = ["Text"]
    elif broken == "raw name":
        tag = draw(st.sampled_from(("</pre>", "</script>", "</style>", "</textarea>", "</prefix>", "<prefix>")))
    elif broken == "bad attribute":
        tag = draw(st.sampled_from(('<img src="a"alt="b">', "<span =x>", '<a href="x" / >', "<img alt='it's'>")))
    elif broken == "tab":
        held.append("see\t@t.md")
    elif broken == "fence":
        held.append("```")
    elif broken == "comment":
        held.append("<!-- c -->")
    return [*heading, tag, *held], len(heading), broken


def assert_recognized_exactly_when_whole(form: tuple[list[str], int, str], text: str, first: int, kind: str) -> None:
    """A whole form's lines from the gated one on are all the gate's, and no line of a broken form is any gate's."""
    lines, gated_from, broken = form
    held = set(range(first + gated_from, first + len(lines)))
    gates = assert_the_gates_change_only_their_lines(text)
    if broken:
        assert held.isdisjoint(gates.not_raw | gates.in_block), broken
    else:
        assert held <= getattr(gates, kind)


# How many whole forms of each gate a run builds at least: each condition is broken in an equal share of examples, so
# this is a floor below the budget's share, and a strategy that stopped building whole forms fails the test. Of those,
# how many lose a path on a gated line, or name it only inside HTML, at least, so the property's account of a lost path
# is never held on too few examples to show it.
WHOLE_FORMS = 30
LOSING_FORMS = 8


def assert_each_gate_holds(forms: st.SearchStrategy[tuple[list[str], int, str]], kind: str) -> None:
    """Run the gate's property over its generated forms, and hold that whole forms were among them."""
    whole: list[str] = []
    losing: list[str] = []

    @GENERATED
    @given(form=forms, setting=SETTINGS)
    def holds(form: tuple[list[str], int, str], setting: tuple[str, str, str, str, bool]) -> None:
        text, first = placed(form[0], setting)
        assert_recognized_exactly_when_whole(form, text, first, kind)
        if not form[2]:
            whole.append(text)
            if loses_a_path(text):
                losing.append(text)

    holds()
    assert len(set(whole)) >= WHOLE_FORMS
    assert len(set(losing)) >= LOSING_FORMS


def loses_a_path(text: str) -> bool:
    """Whether a gated line names, as loading or unknown, fewer paths than the reading without the gates gives it."""
    by_line, gates = audit_ai_config._claude_import_lines(text, gated=True)
    without = audit_ai_config._claude_import_lines(text, gated=False)[0]
    return any(
        loading_or_unknown(without[index]) - loading_or_unknown(by_line[index])
        for index in gates.not_raw | gates.in_block
    )


def test_an_item_under_a_setext_underline_is_recognized_exactly_when_whole() -> None:
    assert_each_gate_holds(setext_items(), "not_raw")


def test_the_lines_after_empty_items_are_recognized_exactly_when_whole() -> None:
    assert_each_gate_holds(empty_item_runs(), "not_raw")


def test_a_lone_tag_s_block_is_recognized_exactly_when_whole() -> None:
    assert_each_gate_holds(lone_tag_blocks(), "in_block")


# Lines of every kind the lexers read differently near the gates, and short runs of the characters that decide it.
LINES = st.one_of(
    st.sampled_from(
        (
            "",
            " ",
            "\t",
            "- item",
            "* item @a.md",
            "1. Use `cat @x.md` here",
            "-",
            "- ",
            "-\t",
            "2)",
            "Use `cat @x.md` here",
            "see @y.md",
            "`a` and `b` @w.md",
            "[c](d) @e.md",
            "Title #",
            "# T",
            "## T @h.md",
            "***",
            "---",
            "___",
            "===",
            "= ",
            "<span>",
            "</span>",
            '<img src="a">',
            "</pre>",
            "<pre>",
            "<!-- c @c.md -->",
            "<!--",
            "-->",
            "```",
            "~~~",
            "> quote @q.md",
            ">@x.md",
            "    code @k.md",
            "\tsee @t.md",
            "Text",
        )
    ),
    st.text(alphabet="-*=#<>`@ abx.\t\\[", max_size=12),
)


@GENERATED
@given(
    lines=st.lists(LINES, min_size=1, max_size=8),
    end=st.sampled_from(LINE_ENDS),
    ends_last=st.booleans(),
)
@example(lines=[""], end="\n", ends_last=False)
def test_every_line_no_gate_recognizes_reads_as_without_the_gates(lines: list[str], end: str, ends_last: bool) -> None:
    text = end.join(lines) + (end if ends_last else "")
    assert_the_gates_change_only_their_lines(text)


# A version as the README writes one.
VERSION = re.compile(r"\b[0-9]+(?:\.[0-9]+)+\b")


def port_problems(loads: list[str], imports: audit_ai_config.ClaudeImports) -> list[str]:
    """Where a reading parts from what Claude Code loads: a path it loads that the reading names neither as loading nor
    as unknown, and one the reading names as loading that it does not load. The inside-HTML INFO counts as neither."""
    unknown = set(imports.in_unsure_code) | set(imports.in_unsure_markup)
    dropped = [f"drops {path}" for path in loads if path not in imports.loaded and path not in unknown]
    named = [f"loads {path}, which Claude Code does not" for path in dict.fromkeys(imports.loaded) if path not in loads]
    return dropped + named


@pytest.mark.parametrize("name", ["claude-code-loads.json", "port-acceptance.json"])
def test_the_port_reads_every_recorded_document_as_claude_code_loads_it_or_names_it_unknown(name: str) -> None:
    """The port of marked's block lexer (audit_ai_config._port_imports) on the recorded documents, and on those
    port-acceptance.json records the same way: the rows of the issues it closes, the forms where marked v15.0.0 and
    Claude Code's lexer part, each cut down to what still parts them, and a seeded sample of generated documents."""
    problems = {}
    for index, document in enumerate(recorded(name)):
        text, loads = document["text"], document["loads"]
        assert isinstance(text, str)
        assert isinstance(loads, list)
        if found := port_problems(loads, audit_ai_config._port_imports(text)):
            problems[index] = found
    assert problems == {}


# The documents port-acceptance.json was written with, as its builder in the measurement notes printed them: the guard
# above reads every one, so a file emptied or cut short fails here rather than passing with nothing to read.
PORT_ACCEPTANCE_DOCUMENTS = 2195


def test_port_acceptance_holds_every_document_it_was_written_with() -> None:
    assert len(recorded("port-acceptance.json")) == PORT_ACCEPTANCE_DOCUMENTS


def test_the_port_s_check_refuses_a_dropped_path_and_one_claude_code_does_not_load() -> None:
    imports = audit_ai_config.ClaudeImports
    assert port_problems(["a.md"], imports(["a.md"], [])) == []
    assert port_problems(["a.md"], imports([], [], ["a.md"])) == []
    assert port_problems(["a.md"], imports([], [], [], ["a.md"])) == []
    assert port_problems([], imports([], [], ["b.md"], ["c.md"])) == []
    assert port_problems(["a.md"], imports([], ["a.md"])) == ["drops a.md"]
    assert port_problems(["a.md"], imports(["a.md", "b.md", "b.md"], [])) == ["loads b.md, which Claude Code does not"]


def newest_claude_code(readme: str) -> str:
    """The newest Claude Code version the README's supported-runtimes table names, in whichever column."""
    row = next(line for line in readme.split("\n") if line.startswith("| Claude Code |"))
    versions: list[str] = [match.group() for match in VERSION.finditer(row)]
    return max(versions, key=lambda version: tuple(int(part) for part in version.split(".")))


def test_claude_code_s_loads_are_recorded_with_the_newest_claude_code_the_readme_names() -> None:
    """A README naming a newer Claude Code fails this until every document is read again through its lexer and the
    port compared with it again."""
    newest = newest_claude_code((REPOSITORY / "README.md").read_text(encoding="utf-8"))
    for name in ("claude-code-loads.json", "port-acceptance.json"):
        assert json.loads((FIXTURES / name).read_text(encoding="utf-8"))["claude_code"] == newest, name


def test_the_newest_version_is_read_from_any_column_of_the_claude_code_row() -> None:
    readme = "| Runtime | a | b |\n|---|---|---|\n| Claude Code | 2.1.340 | 2.1.99 |\n| Codex CLI | 9.9.9 | 9.9.9 |\n"
    assert newest_claude_code(readme) == "2.1.340"


# Characters JavaScript and Python read apart, and the pieces of Markdown's blocks, which a generated text joins.
JS_APART = (
    "\x1c",
    "\x1f",
    "\x85",
    "\u00a0",
    "\u2028",
    "\u2029",
    "\ufeff",
    "\u017f",
    "\u212a",
    "\u0661",
    "\r",
    "\r\n",
    "\v",
    "\U0001d11e",
    "\\\U0001d11e",
)
BLOCK_PIECES = (
    "- ",
    "* ",
    "1. ",
    "2) ",
    "> ",
    "# ",
    "===",
    "---",
    "```",
    "~~~",
    "    ",
    "  ",
    "\t",
    "<!--",
    "-->",
    "<div>",
    "<pre>",
    "</pre>",
    "<a b='c'>",
    "<?",
    "<!X",
    "[x]: /u",
    "[x]",
    "[@a.md]",
    "*",
    "_",
    "`",
    "\\",
    "@a.md",
    "@b_c.md",
    "a",
    " ",
    "\n",
    "\n\n",
)


@GENERATED
@given(text=st.lists(st.sampled_from(BLOCK_PIECES + JS_APART), max_size=40).map("".join))
@example(text="")
def test_the_port_lexes_any_text_whole_up_to_a_blockquote_and_never_raises(text: str) -> None:
    """The top-level steps take the text from its start to the blockquote, or its end, each where the one before it
    stopped, so every @ stands in one token or after the blockquote; the tokens' raws are those steps' text but the
    definitions', a space of one character after a token written as the line feed marked merges into it; and the
    reading never raises."""
    audit_ai_config._port_imports(text)
    lexed = marked_block.lex(audit_ai_config._lexed_body(text), lambda work: None)
    end = len(lexed.src) if lexed.quote_at is None else lexed.quote_at
    assert [start for _, start, _ in lexed.consumed] == [0, *(stop for _, _, stop in lexed.consumed)][:-1]
    assert (lexed.consumed[-1][2] if lexed.consumed else 0) == end
    taken: list[str] = []
    for kind, start, stop in lexed.consumed:
        if kind != "def":
            taken.append("\n" if kind == "space" and stop - start == 1 and taken else lexed.src[start:stop])
    assert "".join(token.raw for token in lexed.tokens) == "".join(taken)
