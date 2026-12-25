"""Regression tests for forms_considered.py, the one reader of a fix pull request's `## Forms considered` section.

The section's reading, form by form, is shown in `tests/validation/test_pull_request_body.py`, the fixture suite of the
body check that reads it here; these show the reader's own answers.
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import forms_considered
import hidden_comments
import markdown_sections
import text_lines
from forms_considered import (
    FormsFault,
    TitleFault,
    forms_fault,
    forms_section,
    is_fix_title,
    is_placeholder,
    placeholder_forms,
    title_fault,
)
from test_hidden_comments import SCALING, SMALL_BODIES, WALKS_PER_LINE
from test_steps_in_proportion import assert_steps_in_proportion, derived_bound
from test_text_reading import LINE_HELPERS, assert_reads_per_character
from text_lines import LINE_BREAK

TEMPLATE = (
    "## Changes\n\n-\n\n## Forms considered\n\n"
    "<!-- For a fix, replace None with the forms the fix weighed. -->\n\nNone\n\n## Implications\n"
)
WEIGHED = "The construct is a path's quoting; single, double, and no quotes each read; `test_x` fails reverted."


def body(forms: str | None) -> str:
    """A pull request body with the section holding `forms`, or with no section when it is None."""
    section = "" if forms is None else f"## Forms considered\n\n{forms}\n\n"
    return f"Why.\n\n## Changes\n\n- `x.py`: y.\n\n{section}## Implications\n\nNone\n"


@pytest.mark.parametrize(
    ("forms", "fault"),
    [
        (None, FormsFault.MISSING),
        ("None", FormsFault.PLACEHOLDER),
        ("<!-- For a fix, replace None with the forms the fix weighed. -->\n\nNone", FormsFault.PLACEHOLDER),
        ("For a fix, replace None with the forms the fix weighed.", FormsFault.PLACEHOLDER),
        ("", FormsFault.EMPTY),
        ("TBD", FormsFault.EMPTY),
        ("- n/a", FormsFault.EMPTY),
        (WEIGHED, None),
    ],
)
def test_each_section_is_judged_against_the_template(forms: str | None, fault: FormsFault | None) -> None:
    assert forms_fault(body(forms), TEMPLATE) is fault


# Sections whose only characters besides markup render as nothing, or as a blank cell, each written as an escape: a
# format character, an invisible character of another category, a reserved unassigned code point, and the blank braille
# pattern, alone or around a filler word.
INVISIBLE_SECTIONS = {
    "a zero-width space": ("\u200b", FormsFault.EMPTY),
    "a combining grapheme joiner": ("- \u034f", FormsFault.EMPTY),
    "variation selectors": ("\ufe0f\ufe00\U000e0100", FormsFault.EMPTY),
    "Hangul fillers": ("\u115f\u1160\u3164\uffa0", FormsFault.EMPTY),
    "a Khmer inherent vowel": ("\u17b4", FormsFault.EMPTY),
    "a reserved default ignorable code point": ("\U000e0fff", FormsFault.EMPTY),
    "the blank braille pattern": ("\u2800", FormsFault.EMPTY),
    "a filler behind a grapheme joiner": ("N\u034fone", FormsFault.PLACEHOLDER),
    "a filler behind a variation selector": ("TB\ufe0eD", FormsFault.EMPTY),
}


@pytest.mark.parametrize(("forms", "fault"), INVISIBLE_SECTIONS.values(), ids=INVISIBLE_SECTIONS.keys())
def test_a_section_of_characters_that_render_as_nothing_holds_no_text(forms: str, fault: FormsFault) -> None:
    assert forms_fault(body(forms), TEMPLATE) is fault
    assert forms_fault(body(f"{forms}{WEIGHED}"), TEMPLATE) is None


# A fix's own forms that show `<!--` in code, which GitHub renders as text, so no comment hides what follows it.
CODE_OPENERS = {
    "a fenced <!-- with no -->": f"```\n<!-- an opener the fix reads\n```\n\n{WEIGHED}",
    "an inline <!--": f"`<!--` with no closing marker is the construct. {WEIGHED}",
    "an inline <!-- in a double-backtick span": f"``<!-- `x` `` is the construct. {WEIGHED}",
    "an indented <!-- after a blank line": f"Read:\n\n    <!-- an opener the fix reads\n\n{WEIGHED}",
}


@pytest.mark.parametrize("forms", CODE_OPENERS.values(), ids=CODE_OPENERS.keys())
def test_a_comment_opener_code_shows_hides_nothing(forms: str) -> None:
    assert forms_fault(body(forms), TEMPLATE) is None
    section = forms_section(body(forms))
    assert section is not None
    assert section.strip().endswith(forms.splitlines()[-1])


# Bodies whose `## Forms considered` section runs to their end, holding lists, quotes, comments, and tables with the
# setext underlines each holds or ends, so every line is read for a setext heading and for the lines a container
# holds. SCALING's bodies hold no section, so their reading ends before either.
SECTION_SCALING = {
    "items and quotes holding underlines": ("## Forms considered\n\n", "- a\n  b\n  ---\n> c\n> ===\n\n", ""),
    "items holding only a comment under paragraphs": (
        "## Forms considered\n\n",
        "w\n- <!-- c -->\n  x\n  ---\n\n",
        "",
    ),
    "lazy lines of items and quotes": ("## Forms considered\n\n", "- a\nlazy\n===\n\n> q\nlazy\n===\n\n", ""),
    "numbered items leaving bullets": ("## Forms considered\n\n", "- a\n2. b\n\n   text\n   ---\n\n", ""),
    "tables under rules": ("## Forms considered\n\n", "| a |\n| - |\n| b |\n---\n\n", ""),
    "comment blocks in items holding underlines": (
        "## Forms considered\n\n",
        "- <!--\n  x\n  -->\n  y\n  ---\n\n",
        "",
    ),
}
# How many times over markdown_sections' walk may read a body's lines: each window hidden_comments walks is read for
# its blocks and its headings, within WALKS_PER_LINE each, and the whole body once more for its code and once for the
# lines its containers hold.
WALKS_PER_LINE_READ = 2 * WALKS_PER_LINE + 2
# The walks of the whole body forms_section makes when no comment block's window reaches the body's start and end: its
# blocks, its headings, and its code for hidden_comments, and the lines its containers hold.
FULL_WALKS = 4


@pytest.mark.parametrize(
    ("head", "unit", "tail"),
    [*SCALING.values(), *SECTION_SCALING.values()],
    ids=[*SCALING.keys(), *SECTION_SCALING.keys()],
)
def test_the_walks_read_each_line_a_bounded_number_of_times(head: str, unit: str, tail: str) -> None:
    # Counting the lines the walks read, at two sizes, holds the reading linear without timing it.
    for repeats in (100, 400):
        text = head + unit * repeats + tail
        with mock.patch("markdown_sections._walk", wraps=markdown_sections._walk) as walk:
            forms_considered.forms_section(text)
        read = sum(len(call.args[0]) for call in walk.call_args_list)
        assert read <= WALKS_PER_LINE_READ * (text.count("\n") + 1)


@pytest.mark.parametrize(("head", "unit", "tail"), SECTION_SCALING.values(), ids=SECTION_SCALING.keys())
def test_a_section_is_read_in_four_walks_of_the_whole_body(head: str, unit: str, tail: str) -> None:
    text = head + unit * 100 + tail
    # The section runs to the body's end, so no heading cuts its reading short.
    section = forms_section(text + "\nlast")
    assert section is not None
    assert section.endswith("\nlast")
    lines = len(LINE_BREAK.split(text))
    with mock.patch("markdown_sections._walk", wraps=markdown_sections._walk) as walk:
        forms_section(text)
    assert sum(len(call.args[0]) == lines for call in walk.call_args_list) == FULL_WALKS


# A body of SCALE times the units is read against the smaller one, and the steps of each reading counted. Each case
# gives the steps' growth for the reading as it is and for a mutant of the slower reading its shape catches, by which
# its bound is derived: hidden_comments' mutants for its cases, as test_hidden_comments names them, a walk that never
# starts past a settled heading for the HTML headings, and, for the section's own cases, the lines its items and
# quotes hold found again at each underline. The walk count above, which runs first, fails a reading that walks too
# far before this one counts it. The probe reads at most about 497 characters for each of a body's, and twice that is
# its bound.
SCALE = 8
SMALL_BODY = 2_000
BODY_READ_PER_CHARACTER = 1_000
SCALING_RATIOS: dict[str, tuple[float, float] | None] = {
    "closed comments": (7.953, 52.096),
    "empty comments": (7.973, 57.113),
    "openers a fence shows": (7.882, 56.405),
    "comments inside lines": (7.907, 44.134),
    "unclosed comments inside lines": (7.943, 50.335),
    "comments holding a fence-like line": (7.964, 44.044),
    "fences showing an opener closed after them": (7.994, 41.304),
    "quoted comments holding a fence-like line": (7.98, 34.168),
    "comments in a list item": (8.543, 27.391),
    "comments in a list item holding a fence-like line": (8.472, 25.505),
    "comments in an item in a quote": (7.31, 22.419),
    "comments their item stops holding": (7.968, 39.539),
    "HTML headings holding a fence-like line": (7.963, 56.432),
    "unclosed comments that open list items": (8.054, 62.367),
    "unclosed comments in list items": (8.042, 62.155),
    "unclosed comments in items above a fence-like line": (8.024, 59.978),
    "nested list items": (8.454, 18.356),
    "nested quote markers": (7.961, 25.603),
    "items and quotes holding underlines": (7.958, 60.751),
    "items holding only a comment under paragraphs": (7.951, 60.446),
    "lazy lines of items and quotes": (7.955, 61.919),
    "numbered items leaving bullets": (7.96, 60.653),
    "tables under rules": (7.946, 60.769),
    "comment blocks in items holding underlines": (8.606, 53.895),
}


@pytest.mark.parametrize(
    ("head", "unit", "tail"),
    [*SCALING.values(), *SECTION_SCALING.values()],
    ids=[*SCALING.keys(), *SECTION_SCALING.keys()],
)
def test_a_body_scale_times_as_long_is_read_in_about_scale_times_the_time(head: str, unit: str, tail: str) -> None:
    cases = {**SCALING, **SECTION_SCALING}
    name = next(name for name, case in cases.items() if case == (head, unit, tail))
    repeats = max(1, SMALL_BODIES.get(name, SMALL_BODY) // len(unit))
    small, large = head + unit * repeats + tail, head + unit * repeats * SCALE + tail
    ratios = SCALING_RATIOS[name]
    assert ratios is not None
    assert_steps_in_proportion(forms_section, small, large, SCALE, derived_bound(*ratios))
    probed = [forms_considered, hidden_comments, markdown_sections, text_lines]
    assert_reads_per_character(forms_section, large, BODY_READ_PER_CHARACTER, probed, LINE_HELPERS)


def test_every_body_case_has_its_measured_ratios() -> None:
    assert SCALING_RATIOS.keys() == {**SCALING, **SECTION_SCALING}.keys()


def test_a_body_with_no_comment_is_read_as_it_is_whatever_its_backtick_runs() -> None:
    # A line of backtick runs once made every body's code-span search take time growing with their square.
    def body(backticks: int) -> str:
        return "`" * backticks + "a" * (backticks - 40) + "\n\n## Forms considered\n\nText.\n"

    # The run opens a fence, as GitHub reads a line of backticks whose text after them holds none, so the fence holds
    # the heading. The code-span search that once tried each length of the run from each backtick inside one search
    # is refused by test_pattern_shapes; the reading now reads about 41 characters for each of the body's, whatever its
    # length, and the bound is about twice that.
    assert forms_section(body(32_768)) is None
    assert_reads_per_character(forms_section, body(32_768), 85, [forms_considered, markdown_sections, text_lines])


def test_the_section_ends_at_the_next_second_level_heading() -> None:
    assert forms_section(body(WEIGHED)) == f"\n{WEIGHED}\n"


@pytest.mark.parametrize(
    "title", ["fix: read a path", "fix(deployer): read a path", "fix!: read a path", "Fix: read a path", " fix: x "]
)
def test_a_fix_title_is_read_as_a_fix(title: str) -> None:
    assert is_fix_title(title)


@pytest.mark.parametrize(
    "title", ["docs: say what a fix owes", "fixes: read a path", "a fix: read a path", "fix:read a path", "fix", ""]
)
def test_any_other_title_is_not_a_fix(title: str) -> None:
    assert not is_fix_title(title)


@pytest.mark.parametrize(
    ("title", "fault"),
    [
        *(
            (f"{kind}: read a path", None)
            for kind in ("feat", "fix", "docs", "test", "refactor", "chore", "ci", "build")
        ),
        ("fix(review-insights, repo-cleanup): read a path", None),
        (" fix: read a path ", None),
        ("read a path", TitleFault.FORM),
        ("fix:read a path", TitleFault.FORM),
        ("fix(): read a path", TitleFault.FORM),
        ("Fix: read a path", TitleFault.TYPE),
        ("fixes!: read a path", TitleFault.TYPE),
        ("fix!: read a path", TitleFault.BREAKING),
        ("fix(deployer)!: read a path", TitleFault.BREAKING),
    ],
)
def test_each_title_is_judged_against_the_typed_form(title: str, fault: TitleFault | None) -> None:
    assert title_fault(title) is fault


# Each issue's body, with the section GitHub renders for it, by `gh api markdown`.
GITHUB_SECTIONS = {
    # A numbered line under a bullet's text opens an item of its own, so a heading indented less than its text is the
    # document's and ends the section.
    "a heading after a numbered item that left a bullet": (
        "## Forms considered\n\n- a\n2. b\n  ## Not the end\n\ntext",
        "\n- a\n2. b",
    ),
    # A `<!--` within a list item's text, with no `-->` in it, is text, so the section after it shows.
    "an opener prose shows in an earlier section": (
        "## Summary\n\n- `forms_considered.py`: a <!-- that prose shows no longer hides the rest.\n\n"
        "## Forms considered\n\nFilled.",
        "\nFilled.",
    ),
    "an unclosed opener inside a paragraph": (
        "## Forms considered\n\ntext <!-- a\n\nVISIBLE",
        "\ntext <!-- a\n\nVISIBLE",
    ),
    # A fence its list item stops holding ends there, so the comment under it opens a block that holds the fence-like
    # line, and the heading after its `-->` is the section's.
    "a comment after a fence its item ends": (
        "## Summary\n\n- a\n  ```\n<!--\n```\n-->\n## Forms considered\n\nOnly this one.\n\n```\n```",
        "\nOnly this one.\n\n```\n```",
    ),
    # An HTML heading opens a block that runs to the blank line under it, so the lines it holds are neither a fence nor
    # a heading.
    "a heading an HTML heading's block holds": ("<h2>Y</h2>\n- ```\n## Forms considered\n---\n\ntext", None),
    # A heading or an underline a comment hides, opened in a quote or a list item and closed past it, ends nothing.
    "a heading inside a comment a quote opens": (
        "## Forms considered\n\nw1\n\n> <!-- c\n\n## w5\n> <!-- d -->\n\nw9\n",
        "\nw1\n\n> \n\nw9\n",
    ),
    "an underline inside a comment a list item opens": (
        "## Forms considered\n\nw1\n\n- <!-- c\n\nw5\n---\n<!-- d -->\n\nw9\n",
        "\nw1\n\n- \n\nw9\n",
    ),
    # An item that holds only a comment is empty once GitHub hides it, so the text under it is no lazy line of the item
    # and the underline makes it a heading.
    "an underline under an item that holds only a comment": (
        "## Forms considered\n\nw1\n\n- <!-- w2 -->\nw3\n---\nw4\n",
        "\nw1\n\n- ",
    ),
    # A line an HTML heading's block holds is passed on as HTML, where no backtick opens a code span, so its `<!--`
    # opens a comment that hides the rest of the body.
    "a backticked opener an HTML heading's block holds": ("<h2>x</h2>\n`<!--` y\n\n## Forms considered\n\nw1", None),
    # The lines an HTML heading's block holds are no fence, so the paragraph after the list is no item's text and the
    # underline under it makes it a heading.
    "an underline after a fence-like line an HTML heading's block holds": (
        "<h2>x</h2>\n```\n\n## Forms considered\n\nw1\n\n- w2\n\nw3\n---\n\nw4",
        "\nw1\n\n- w2\n",
    ),
    "an underline after a tilde line an HTML heading's block holds": (
        "<h2>x</h2>\n~~~\n\n## Forms considered\n\nw1\n\n- w2\n\nw3\n===\n\nw4",
        "\nw1\n\n- w2\n",
    ),
    # A numbered line under a bullet's text opens an item of its own, whose content starts a column further in, so a
    # paragraph indented two columns after a blank line is the document's, and the underline under it makes it a
    # heading that ends the section.
    "an underline after a numbered item that left a bullet": (
        "## Forms considered\n\n- a\n2. b\n\n  Text\n  ---\nafter",
        "\n- a\n2. b\n",
    ),
    # An item that holds only a comment, right under a paragraph, interrupts it, as an item with text does, so the
    # line under it is the item's, and an underline the item does not hold is a rule, which ends nothing.
    "a rule under an item that holds only a comment and interrupts a paragraph": (
        "## Forms considered\n\nw1\n- <!-- w2 -->\n  w3\n---\n\nw4",
        "\nw1\n- \n  w3\n---\n\nw4",
    ),
    # A bare marker opens an item that holds the lines indented to its content, so the comment and the heading under
    # it are the item's.
    "a comment under an item that opens empty": (
        "## Forms considered\n\n-\n  <!-- a\n  -->\n  ## not a section\n\nafter",
        "\n-\n  \n  ## not a section\n\nafter",
    ),
}


@pytest.mark.parametrize(("text", "section"), GITHUB_SECTIONS.values(), ids=GITHUB_SECTIONS.keys())
def test_the_section_is_the_one_github_renders(text: str, section: str | None) -> None:
    assert forms_section(text) == section


# Generated bodies, each read as GitHub renders it (`gh api markdown`), that the mutation gate's surviving mutants
# read otherwise: each changes the section of one of them or fails on it.
GENERATED_SECTIONS = [
    (
        "## Forms considered\n\n- a\n  ##\n\nafter\n\n## End\n",
        "\n- a\n  ##\n\nafter\n",
    ),
    (
        "   w1 lazy\n\n<h1>w2\nw3 -->\n<h1>w4\n## Forms considered\n",
        None,
    ),
    (
        "w1 <!-- w2\n<h2>\nw3\n~~~\n\n- w4\n  ```\n## Forms considered\n\n",
        "\n",
    ),
    (
        "- w1\n  ```\n\n## Forms considered\n\n<!-- w2 -->\n<h2>w3</h2>",
        "\n",
    ),
    (
        "-\n  <h2>Y</h2>\n> q\n## Forms considered\n  - b\n    code\n\n## End\ntail",
        "  - b\n    code\n",
    ),
    (
        "-->\n\nw1\n===\nw2 -->\n## Forms considered\n\n> ## w3\n\nw4 -->\n    <!-- w5\n",
        "\n> ## w3\n\nw4 -->\n    <!-- w5\n",
    ),
    (
        "  - b\n   - deep\n> ---\n## Forms considered\n| - |\n---\nlazy\n\n## End\ntail",
        "",
    ),
    (
        "> - w1\n\n## Forms considered\n\n> w2 <!-- w3\n> <!-- w4\n  ## w5\n- <!-- w6\n",
        "\n> w2 <!-- w3\n> ",
    ),
    (
        "  text\n\t- t\n- the <!-- no closer\n## Forms considered\n- <!-- x\n\n-\n- \n\n## End\ntail",
        "- ",
    ),
    (
        "  <!-- w1\n\n# w2\n<h2>\nw3\n\n  w4 indented\n2. w5\n\nw6 -->\n<h1>w7\n## Forms considered\n\n",
        None,
    ),
    (
        (
            "-->\n<!--\n1. c\n## Forms considered\na -->\n- a\n  <h2>Y</h2>\n2. b\n      text\n<!-- c -->\n"
            "\n## End\ntail"
        ),
        None,
    ),
    (
        (
            "w1\n===\n## Forms considered\n\n- w2\n  ```\n\n> <!-- w3\nw4 -->\n- \n\n- w5 <!-- w6\n\n~~~\n"
            "> - w7\n\n- <!-- w8\n\n"
        ),
        "\n- w2\n  ```\n\n> ",
    ),
    (
        (
            "> - w1\n> w2 <!-- w3\n> <!-- w4 -->\n## Forms considered\n\nw5 <!-- w6 --> w7\n  w8 indented\n"
            "- w9\n  ```\n`<!--` w10\n- "
        ),
        "\nw5  w7\n  w8 indented\n- w9\n  ```",
    ),
    (
        (
            "---\n> - w1\n## Forms considered\n\n- a\n2. w2\n- a\n2. w3\n\n> <!-- w4\n- <!-- w5\n\n"
            "> ## Forms considered\n>\n\nw6\n---\nw7 -->\n---\n> w8\n\n"
        ),
        "\n- a\n2. w2\n- a\n2. w3\n\n> ",
    ),
    (
        (
            "- w1\n  ```\n  w2\n#\n2. w3\n\n- ## Forms considered\n\n- w4\n<!-- w5 -->\n\n#\n\n> w6\n"
            "    <!-- w7\n\n   w8 lazy\n## Forms considered\n\nw9\n---\n#\n\n"
        ),
        "",
    ),
    (
        (
            "<h2>w1</h2>\nw2 <!-- w3\nw4 <!-- w5 --> w6\n`<!--` w7\n~~~\n\nw8 <!-- w9\n\n"
            "## Forms considered\n\n>\n\n```\n<!--\n```\n-->\n- w10\n  ---\n\n### w11\n\n"
        ),
        None,
    ),
    (
        (
            "<!--\n```\n-->\n## Forms considered\n-\n- w1\n  ```\n\nw2\n---\n\n-->\n### w3\n"
            "> ## Forms considered\nw4 text\n\n- w5\n  ---\n- a\n2. w6\n<h2>w7</h2>\n\n# w8\n\n"
            "- w9 <!-- w10\n\n"
        ),
        "-\n- w1\n  ```\n",
    ),
    (
        (
            "- w1\n  ```\n<h1>w2\n> - w3\n\nw4\n---\n- w5\n  ---\n\n<!--\n```\n-->\nw6 -->\n\n#\n\n"
            "  ## w7\n\n## Forms considered\n\n<!--\n```\n-->\n- <h2>w8</h2>\n\n- w9\n  ```\n  w10\n  ```\n"
            "    <!-- w11\n  w12 indented\n"
        ),
        "\n\n- <h2>w8</h2>\n\n- w9\n  ```\n  w10\n  ```\n    ",
    ),
    (
        (
            "- w1\n  ```\n  - w2\n<!--\nw3\n-->\n\n<!--\n```\n-->\n\n- w4 <!-- w5\n\nw6\n===\n<!--\n#\n"
            "| w7 |\n| --- |\n| w8 |\nw9 -->\n\n## Forms considered\n\nw10\n===\nw11 <!-- w12 --> w13\n"
            "  w14 indented\n\n- ## w15\n\n"
        ),
        "",
    ),
    (
        (
            "w1 <!-- w2 --> w3\n\n## Forms considered\n\n| w4 |\n| --- |\n| w5 |\n- w6\n\n"
            "w7 <!-- w8 --> w9\n\nw10 text\nw11 <!-- w12 --> w13\n- <!-- w14\n<!--\nw15\n-->\n-\n"
            "- w16 <!-- w17\n\n> <h1>w18</h1>\n\n<!-- w19\n"
        ),
        (
            "\n| w4 |\n| --- |\n| w5 |\n- w6\n\nw7  w9\n\nw10 text\nw11  w13\n- \n-\n- w16 <!-- w17\n\n"
            "> <h1>w18</h1>\n\n"
        ),
    ),
]


@pytest.mark.parametrize(("text", "section"), GENERATED_SECTIONS)
def test_a_generated_body_is_read_as_github_renders_it(text: str, section: str | None) -> None:
    assert forms_section(text) == section


# Where a setext or HTML heading ends the section, read through markdown_sections' contained_lines, each pinned to
# GitHub's rendering: an underline or an HTML heading a list item or a quote holds is inside the section, and one no
# container holds ends it.
SETEXT_AND_HTML_ENDS = {
    "underline in an item's later paragraph": ("- a\n\n  text\n  ---", True),
    "underline in a quote": ("> text\n> ---", True),
    "underline below a lazy line of an item": ("- a\ntext\n---", True),
    "equals underline in a numbered item": ("1. a\n   b\n   ===", True),
    "equals line below a lazy line of a quote": ("> a\ntext\n===", True),
    "underline in an item that holds only a comment, under a paragraph": ("w1\n- <!-- w2 -->\n  w3\n  ---", True),
    "underline in a nested item": ("- a\n  - b\n\n    text\n    ---", True),
    "underline in a quote in an item": ("- a\n  > text\n  > ---", True),
    "HTML heading in an item": ("- a\n  <h2>x</h2>", True),
    "HTML heading in a quote": ("> <h2>x</h2>", True),
    "underline after a list": ("- a\n\ntext\n===", False),
    "underline under a paragraph": ("text\n---", False),
    "HTML heading": ("<h2>x</h2>", False),
    # A table's rows run on to the underline, which is then a rule, so no heading ends the section there, while a
    # paragraph after the table is a heading's text.
    "underline under a table's rows": ("| a |\n| - |\n| b |\n---", True),
    "underline under a paragraph after a table": ("| a |\n| - |\n| b |\n\ntext\n---", False),
    # An ATX heading with no text, a run of `#` alone, is a heading too.
    "empty heading": ("text\n\n##", False),
    "empty heading with trailing spaces": ("text\n#  ", False),
    "empty heading in a quote": ("> ##", True),
    "empty heading in an item": ("- ##", True),
}


@pytest.mark.parametrize(("forms", "inside"), SETEXT_AND_HTML_ENDS.values(), ids=SETEXT_AND_HTML_ENDS.keys())
def test_a_setext_or_html_heading_ends_the_section_only_outside_every_container(forms: str, inside: bool) -> None:
    section = forms_section(f"## Forms considered\n\n{forms}\n\nafter\n\n## End\n")
    assert section is not None
    assert ("after" in section) is inside, section


def test_an_underline_under_an_html_block_is_read_within_the_module_s_stated_limit() -> None:
    # GitHub reads the `<div>` block to its blank line, the underline among its lines, so the section holds it and
    # the paragraph after it; hidden_comments reads the block as a paragraph, so the underline makes it a heading.
    assert forms_section("## Forms considered\n\n<div>\ntext\n</div>\n---\n\nafter") == ""


@pytest.mark.parametrize("text", ["## Forms considered", "## Forms considered\n## Next\n\ntext"])
def test_a_heading_with_no_line_before_the_next_holds_an_empty_section(text: str) -> None:
    assert forms_section(text) == ""
    assert forms_fault(text, TEMPLATE) is FormsFault.EMPTY


def test_the_template_s_guidance_is_the_comments_github_hides_never_one_code_shows() -> None:
    # A template that shows a comment in code, in a fence or an inline span, holds no guidance there, as GitHub shows.
    template = (
        "## Forms considered\n\n```\n<!-- shown in a fence -->\n```\n\n`<!-- shown in a span -->` text.\n\n"
        "<!-- The guidance. -->\n\nNone\n"
    )
    visible, guidance = placeholder_forms(template)
    assert guidance == {"the guidance"}
    assert "shown in a fence" in visible
    assert "shown in a span" in visible


def test_an_empty_comment_in_the_template_is_no_guidance() -> None:
    # An empty comment's words are none, so it is no guidance that would match any section.
    template = "## Forms considered\n\n<!-- -->\n<!-- Weigh the forms. -->\n\nNone\n"
    assert placeholder_forms(template)[1] == {"weigh the forms"}
    assert is_placeholder("weigh the forms", template)


def test_the_template_s_visible_text_is_read_from_its_first_character() -> None:
    assert placeholder_forms("## Forms considered\nNone\n")[0] == "none"


def test_a_forms_heading_written_with_a_tab_after_its_marks_is_the_section_s() -> None:
    # changed: the heading's own pattern read only spaces after its marks, where CommonMark reads a tab as well.
    assert forms_section("## Summary\n\n##\tForms considered\n\nThe forms.\n\n## Next\n") == "\nThe forms.\n"
