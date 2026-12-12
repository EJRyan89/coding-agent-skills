"""Regression tests for the one resolver of a Markdown link's destination to a repository path."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import link_targets
import markdown_sections
from link_destinations import Destination, link_destinations
from link_targets import Cover, link_spans, link_target
from test_steps_in_proportion import assert_steps_alike, derived_bound
from test_text_reading import assert_reads_per_character

SKILL = ".claude/skills/review/SKILL.md"


@pytest.mark.parametrize(
    ("linking_file", "destination", "expected"),
    [
        # A relative destination is read from the linking file's folder, as GitHub and Claude Code read it.
        (SKILL, "references/rules.md", ".claude/skills/review/references/rules.md"),
        # A leading `./` is that same folder.
        (SKILL, "./references/rules.md", ".claude/skills/review/references/rules.md"),
        (SKILL, "../shared/a.md", ".claude/skills/shared/a.md"),
        (SKILL, "../../../docs/rules.md", "docs/rules.md"),
        (SKILL, "references/./x/../rules.md", ".claude/skills/review/references/rules.md"),
        # A destination that starts with `/` is read from the repository root, never kept as `dir///x.md`.
        ("dir/g.md", "/x.md", "x.md"),
        (SKILL, "/docs/rules.md", "docs/rules.md"),
        (SKILL, "/docs/../x.md", "x.md"),
        # A file at the root links from the root.
        ("README.md", "docs/a.md", "docs/a.md"),
        ("", "docs/a.md", "docs/a.md"),
        # Only a fragment: the linking file itself.
        (SKILL, "", SKILL),
    ],
)
def test_a_destination_resolves_from_the_linking_files_folder_or_the_root(
    linking_file: str, destination: str, expected: str
) -> None:
    assert link_target(linking_file, destination) == expected


@pytest.mark.parametrize(
    ("linking_file", "destination"),
    [
        ("docs/a.md", "../../x.md"),
        ("a.md", "../x.md"),
        ("a.md", "/../x.md"),
        ("docs/a.md", ".."),
        ("docs/a.md", "/"),
        ("", ""),
    ],
)
def test_a_destination_out_of_the_repository_or_at_its_root_leads_to_no_file(
    linking_file: str, destination: str
) -> None:
    assert link_target(linking_file, destination) is None


@pytest.mark.parametrize(
    ("line", "span"),
    [
        # An inline link, from the `[` of its text to its `)`.
        ("See [references/rules.md](references/rules.md) now.", "[references/rules.md](references/rules.md)"),
        ("[a](x.md 'title (b.md)') and c.md", "[a](x.md 'title (b.md)')"),
        ('[a]( <x y.md> "t") then', '[a]( <x y.md> "t")'),
        ("[a](x.md (t)) then", "[a](x.md (t))"),
        # Brackets in the text balance, and an escaped or code-span bracket is no bracket.
        ("x [a [b] c](d.md) y", "[a [b] c](d.md)"),
        ("x [a \\] b](d.md) y", "[a \\] b](d.md)"),
        ("x [a `]` b](d.md) y", "[a `]` b](d.md)"),
        ("x [a [b](d.md) y", "[b](d.md)"),
        # A double run that no other matches is text, so the `[` after it opens the link's text; the old code-span
        # pattern paired its last backtick with the one before `c` and blanked the `[`.
        ("``a [b](d.md) `c`", "[b](d.md)"),
        # A definition takes its whole line, from its label.
        ("  [r]: docs/a.md 'title'", "[r]: docs/a.md 'title'"),
        # No `[` opens the text: from the `]`.
        ("a](d.md) b", "](d.md)"),
        # A link that does not close, its title never closing or no `)` after it: its destination alone, so what follows
        # is still read rather than hidden.
        ('[a](x.md "t and docs/b.md', "x.md"),
        ('[a](x.md "t" and docs/b.md', "x.md"),
        # An escaped closer closes nothing: a title runs to its unescaped closer, and the link to the `)` after it.
        ('[a](x.md "a\\" ) b") c.md', '[a](x.md "a\\" ) b")'),
        ("[a](x.md (t\\) u)) c.md", "[a](x.md (t\\) u))"),
        ("[a](x.md 'it\\'s') c.md", "[a](x.md 'it\\'s')"),
        # Text after a title is passed over to the next `)`, a stated limit.
        ('[a](x.md "t" docs/b.md (see)) c', '[a](x.md "t" docs/b.md (see)'),
    ],
)
def test_a_link_s_span_runs_from_its_text_to_its_end(line: str, span: str) -> None:
    (destination,) = link_destinations([line])
    ((start, end),) = link_spans(line, [destination])
    assert line[start:end] == span


def test_each_link_on_a_line_has_its_own_span() -> None:
    line = "[a](x.md) then [b [c]](y.md 'z') and z](w.md)"
    spans = link_spans(line, link_destinations([line]))
    assert [line[start:end] for start, end in spans] == ["[a](x.md)", "[b [c]](y.md 'z')", "](w.md)"]
    assert link_spans(line, []) == []


@pytest.mark.parametrize(
    ("spans", "inside", "outside"),
    [
        ([], [], [(0, 5)]),
        ([(4, 9), (0, 3)], [(2, 5), (8, 20), (0, 1)], [(3, 4), (9, 12)]),
        # Nested and overlapping spans merge, so a column the outer one takes is taken.
        ([(0, 20), (3, 8), (18, 25)], [(10, 12), (22, 30), (24, 25)], [(25, 30), (30, 31)]),
    ],
)
def test_a_cover_says_whether_a_link_takes_any_column_of_a_run(
    spans: list[tuple[int, int]], inside: list[tuple[int, int]], outside: list[tuple[int, int]]
) -> None:
    cover = Cover.of(spans)
    assert all(cover.overlaps(start, end) for start, end in inside)
    assert not any(cover.overlaps(start, end) for start, end in outside)


# The scaling test reads the same characters as eight lines and as one line eight times as long, with each line's
# destinations found before it, and counts the steps of each reading. A reader whose steps grow with the line's length
# takes about as many either way, a ratio of 1.000 here; with the line's brackets matched again in Python for each link,
# the reading took 7.962 times the steps on one shape as on the other. The bound is the two ratios' geometric midpoint.
# The line masked again for each link, as link_span once did, is work in C, which no step counts: the probe reads it,
# about 24,000 characters for each of the line's against three, and the bound is twice three.
LINES = 8
LINKS = 1000
SCALING_BOUND = derived_bound(1.000, 7.962)
READ_PER_CHARACTER = 6


def _spans_read(found: list[tuple[str, list[Destination]]]) -> None:
    for line, destinations in found:
        link_spans(line, destinations)


def _found(lines: list[str]) -> list[tuple[str, list[Destination]]]:
    return [(line, link_destinations([line])) for line in lines]


@pytest.mark.parametrize("unit", ["[a](d/b.md) ", "a](d/b.md) "], ids=["opened", "no-opening-bracket"])
def test_a_line_of_links_takes_work_in_proportion_to_its_length(unit: str) -> None:
    # link_span read the whole line again for each link: it masked its code spans, sliced it, and walked back to its
    # start, so a line of 8000 links took about 8 times as long as eight lines of 1000, and about 16 times without a
    # `[`.
    short = _found([unit * LINKS] * LINES)
    long = _found([unit * LINKS * LINES])
    assert_steps_alike(_spans_read, short, long, LINKS * LINES, SCALING_BOUND)
    ((line, destinations),) = long
    assert_reads_per_character(
        lambda text: link_spans(text, destinations), line, READ_PER_CHARACTER, [link_targets, markdown_sections]
    )
