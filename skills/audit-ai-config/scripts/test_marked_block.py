"""Tests of marked_block, the port of marked v15.0.0's block lexer, and of audit_ai_config's reading of a CLAUDE.md's
imports through it (`_port_imports`), which read_claude_imports returns.

Each token row is marked v15.0.0's own lexing of its text, GitHub's extensions off, with its blockquote tokenizer
stopping the lexing where it would start a blockquote. The issue rows are those of the issues this reading closes, and
the recorded rows those the review of the built port asked for, each with what Claude Code 2.1.332 loads for it;
tests/malformed_input/test_generated_claude_imports.py holds the reading to every recorded document, these rows among
them, and to generated ones. Each shape's work is pinned at two sizes, so a reading that charges more than in
proportion to its text fails without a clock. The regular expression engine's steps are charged to no budget: a
structural test refuses the backtracking forms in the patterns of the port, of audit_ai_config, and of
markdown_sections, which it reads headings through, a pin holds the closed comments' removal to the text before the last
`-->`, and the rest was reviewed by hand.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

import audit_ai_config as audit
import markdown_sections
import marked_block
import pytest


def _never(work: int) -> None:
    """A spend that stops nothing."""


def tree(tokens: list[marked_block.Token]) -> list[list[Any]]:
    """Each token as its type, its inline source or else its raw, and its items' trees."""
    rows: list[list[Any]] = []
    for token in tokens:
        row: list[Any] = [token.type, token.inline.src if token.inline else token.raw]
        if token.items:
            row.append([tree(item.tokens) for item in token.items])
        rows.append(row)
    return rows


# Each text, where the top-level block marked would start a blockquote in starts, the labels it defines, and its tokens,
# as marked v15.0.0 lexes it.
TOKEN_ROWS: list[tuple[str, int | None, list[str], list[list[Any]]]] = [
    # A list item's lines are text tokens, merged, never a paragraph.
    ("- a\n  b\n", None, [], [["list", "- a\n  b\n", [[["text", "a\nb"]]]]]),
    # After a nested list, marked lexes the rest of the item as at the top level, so a paragraph.
    (
        "- a\n  - b\n\n  c\n",
        None,
        [],
        [
            [
                "list",
                "- a\n  - b\n\n  c\n",
                [[["text", "a"], ["list", "- b", [[["text", "b"]]]], ["space", "\n\n"], ["paragraph", "c"]]],
            ]
        ],
    ),
    # Indented code and a definition after a text token are merged into it.
    ("- a\n      code\n", None, [], [["list", "- a\n      code\n", [[["text", "a\ncode"]]]]]),
    ("- a\n  [x]: /u\n", None, [], [["list", "- a\n  [x]: /u\n", [[["text", "a\n[x]: /u"]]]]]),
    # Labels are lowercased, their whitespace runs read as one space.
    ("[x]: /u\n\n[X  y]: /v 't'\n[x]: /w\n", None, ["x", "x y"], []),
    ('[a]: <b c> "t"\n[a]\n', None, ["a"], [["paragraph", "[a]"]]),
    # A closing run of # goes only after a space; a JavaScript line terminator ends no heading.
    (
        "# a #\n# a#\n# #\n#\u2028a\n",
        None,
        [],
        [["heading", "a"], ["heading", "a#"], ["heading", ""], ["paragraph", "#\u2028a"]],
    ),
    ("# a\ufeff\n", None, [], [["heading", "a"]]),
    ("- a\n  ===\n", None, [], [["list", "- a\n  ===\n", [[["heading", "a"]]]]]),
    ("a\n===\nb\n---\n", None, [], [["heading", "a"], ["heading", "b"]]),
    ("a\n    ===\n", None, [], [["paragraph", "a\n    ==="]]),
    # Where a blockquote would start, at any depth, lexing stops at the top-level block holding it.
    ("a\n> q\nb\n", 2, [], [["paragraph", "a"]]),
    ("- a\n  > q\n- b\n", 0, [], []),
    ("- a\n> q\n", 0, [], []),
    ("a\r\nb\rc\n", None, [], [["paragraph", "a\nb\nc"]]),
    ("<div>\n@x.md\n\nb\n", None, [], [["html", "<div>\n@x.md\n\n"], ["paragraph", "b"]]),
    ("<!-- c --> @a.md\n", None, [], [["html", "<!-- c --> @a.md\n"]]),
    ("<pre>\n@a.md\n</pre>\n@b.md\n", None, [], [["html", "<pre>\n@a.md\n</pre>\n"], ["paragraph", "@b.md"]]),
    (
        "- a\n  <!-- c -->\n  b\n",
        None,
        [],
        [["list", "- a\n  <!-- c -->\n  b\n", [[["text", "a"], ["html", "<!-- c -->\n"], ["text", "b"]]]]],
    ),
    # JavaScript's case-insensitive [A-Z] and \d match ASCII only, and its trim() takes no U+001C.
    ("<!\u017f x>\n", None, [], [["paragraph", "<!\u017f x>"]]),
    ("\u0661. a\n", None, [], [["paragraph", "\u0661. a"]]),
    ("- \x1c\n  a\n", None, [], [["list", "- \x1c\n  a\n", [[["text", "\x1c\na"]]]]]),
    ("-\ta\n\tb\n", None, [], [["list", "-\ta\n\tb\n", [[["text", "   a\n   b"]]]]]),
    ("- a\nb\n- c\n", None, [], [["list", "- a\nb\n- c\n", [[["text", "a\nb"]], [["text", "c"]]]]]),
    (
        "1. a\n2. b\n\n3) c\n",
        None,
        [],
        [
            ["list", "1. a\n2. b", [[["text", "a"]], [["text", "b"]]]],
            ["space", "\n\n"],
            ["list", "3) c\n", [[["text", "c"]]]],
        ],
    ),
    ("- a\n\n\n- b\n", None, [], [["list", "- a\n\n\n- b\n", [[["text", "a"], ["space", "\n\n"]], [["text", "b"]]]]]),
    ("- \n\n  a\n", None, [], [["paragraph", "- "], ["space", "\n\n"], ["paragraph", "  a"]]),
    ("-\n  a\n", None, [], [["list", "-\n  a\n", [[["space", "\n"], ["text", "a"]]]]]),
    ("```\n@a.md\n```\nt\n", None, [], [["code", "```\n@a.md\n```\n"], ["paragraph", "t"]]),
    ("    code\nt\n", None, [], [["code", "    code\n"], ["paragraph", "t"]]),
    ("t\n    more\n", None, [], [["paragraph", "t\n    more"]]),
    ("* * *\n- - -\n", None, [], [["hr", "* * *\n"], ["hr", "- - -\n"]]),
    # JavaScript slices a lazy line of a list item past its indent in UTF-16 units, a character beyond U+FFFF counting
    # as two, so the line read for what may stop the item starts as marked's does (js_slice).
    (
        "- a\n\U0001f680x    y\nRun `cat @x.md` now\n",
        None,
        [],
        [
            [
                "list",
                "- a\n\U0001f680x    y\nRun `cat @x.md` now\n",
                [[["text", "a\n\U0001f680x    y\nRun `cat @x.md` now"]]],
            ]
        ],
    ),
    (
        "- a\n\U0001f680    launch\nRun `cat @x.md` now\n",
        None,
        [],
        [
            ["list", "- a\n\U0001f680    launch\n", [[["text", "a\n\U0001f680    launch"]]]],
            ["paragraph", "Run `cat @x.md` now"],
        ],
    ),
    (
        "- Notes \U0001f4dd\n\U0001f4dd # heading-ish\nSee `cat @x.md` here\n",
        None,
        [],
        [
            [
                "list",
                "- Notes \U0001f4dd\n\U0001f4dd # heading-ish\n",
                [[["text", "Notes \U0001f4dd\n\U0001f4dd # heading-ish"]]],
            ],
            ["paragraph", "See `cat @x.md` here"],
        ],
    ),
    (
        "- a\n\U0001f680\U0001f680  ```\nRun `cat @x.md` now\n",
        None,
        [],
        [
            [
                "list",
                "- a\n\U0001f680\U0001f680  ```\nRun `cat @x.md` now\n",
                [[["text", "a\n\U0001f680\U0001f680  ```\nRun `cat @x.md` now"]]],
            ]
        ],
    ),
    (
        "-  a\n\U0001f680   # b\nRun `cat @x.md` now\n",
        None,
        [],
        [
            ["list", "-  a\n\U0001f680   # b\n", [[["text", "a\n\U0001f680   # b"]]]],
            ["paragraph", "Run `cat @x.md` now"],
        ],
    ),
    (
        "-  a\n\U0001f680\U0001f680 # b\nRun `cat @x.md` now\n",
        None,
        [],
        [
            [
                "list",
                "-  a\n\U0001f680\U0001f680 # b\nRun `cat @x.md` now\n",
                [[["text", "a\n\U0001f680\U0001f680 # b\nRun `cat @x.md` now"]]],
            ]
        ],
    ),
    # An HTML block of type 1 ends at the first closing tag of its own name on a line a line feed ends, the name read in
    # any case, and else at the end, closing tags on a last line with no line feed included.
    ("<pre>\na</pre>b</pre>", None, [], [["html", "<pre>\na</pre>b</pre>"]]),
    ("<pre>\na</pre>b\nc @x.md\n", None, [], [["html", "<pre>\na</pre>b\n"], ["paragraph", "c @x.md"]]),
    ("<pre>\n</pre></pre>\n@x.md\n", None, [], [["html", "<pre>\n</pre></pre>\n"], ["paragraph", "@x.md"]]),
    ("<PRE>\nx</pre> y\n\n@x.md\n", None, [], [["html", "<PRE>\nx</pre> y\n\n"], ["paragraph", "@x.md"]]),
    ("<pre>\nx\n</pre", None, [], [["html", "<pre>\nx\n</pre"]]),
    ("<script>\n</pre>\n@x.md\n", None, [], [["html", "<script>\n</pre>\n@x.md\n"]]),
    # JavaScript's spaces, not Python's, in an HTML block of type 1 and in the blank line a setext heading may not
    # run over; a code line's indent removed after any JavaScript line terminator; and [a-z] read as ASCII.
    ("<pre\ufeffx>\n@a.md\n\nb @b.md\n", None, [], [["html", "<pre\ufeffx>\n@a.md\n\nb @b.md\n"]]),
    (
        "<pre\x1cx>\n@a.md\n\nb @b.md\n",
        None,
        [],
        [["paragraph", "<pre\x1cx>\n@a.md"], ["space", "\n\n"], ["paragraph", "b @b.md"]],
    ),
    (
        "<pre\x85x>\n@a.md\n\nb @b.md\n",
        None,
        [],
        [["paragraph", "<pre\x85x>\n@a.md"], ["space", "\n\n"], ["paragraph", "b @b.md"]],
    ),
    ("a @x.md\n\x1c\n===\n", None, [], [["heading", "a @x.md\n\x1c"]]),
    ("a @x.md\n\x85\n===\n", None, [], [["heading", "a @x.md\n\x85"]]),
    (
        "- a\n  b `cat @x.md`\n\x1c\n===\n",
        None,
        [],
        [["list", "- a\n  b `cat @x.md`\n\x1c\n===\n", [[["heading", "a\nb `cat @x.md`\n\x1c"]]]]],
    ),
    (
        "- x\n      a\u2028    b @c.md\n",
        None,
        [],
        [["list", "- x\n      a\u2028    b @c.md\n", [[["text", "x\na\u2028b @c.md"]]]]],
    ),
    (
        "- a\n<\u212a>\nRun `cat @x.md` now\n",
        None,
        [],
        [["list", "- a\n<\u212a>\nRun `cat @x.md` now\n", [[["text", "a\n<\u212a>\nRun `cat @x.md` now"]]]]],
    ),
    (
        "- a\n<\u017f>\nRun `cat @x.md` now\n",
        None,
        [],
        [["list", "- a\n<\u017f>\nRun `cat @x.md` now\n", [[["text", "a\n<\u017f>\nRun `cat @x.md` now"]]]]],
    ),
]


def full_tree(lexed: marked_block.Lexed) -> list[Any]:
    """Where a blockquote would start, the labels, and each token as its type, raw, text, inline source, and items,
    each item as its raw, text, and tokens; a code, list, space, or rule token's text, which marked does not set or the
    walk does not read, left out."""

    def full(token: marked_block.Token) -> list[Any]:
        text = None if token.type in ("code", "list", "space", "hr") else token.text
        items = [[item.raw, item.text, [full(inner) for inner in item.tokens]] for item in token.items]
        return [token.type, token.raw, text, token.inline.src if token.inline else None, items]

    return [lexed.quote_at, sorted(lexed.labels), [full(token) for token in lexed.tokens]]


# Each text with its tokens as marked v15.0.0 gives them whole, raw, text, inline source, and items: the shortest of the
# recorded documents on which a mutant the mutation gate left alive parts from marked; and, where no recorded document
# does, a heading's closing run of #, and a block tag of each line of the names interrupting a paragraph, which marked
# reads case-sensitively there.
FULL_TOKEN_ROWS: list[tuple[str, list[Any]]] = [
    (
        "-\t\ufeff\n   \t\n    \U0001f4dd \x1c",
        [
            None,
            [],
            [
                ["list", "-", None, None, [["-", "", []]]],
                ["code", "\t\ufeff\n   \t\n    \U0001f4dd \x1c", None, None, []],
            ],
        ],
    ),
    (
        "- a\n      code\n",
        [
            None,
            [],
            [
                [
                    "list",
                    "- a\n      code\n",
                    None,
                    None,
                    [["- a\n      code", "a\n    code", [["text", "a\n\n    code", "a\ncode", "a\ncode", []]]]],
                ]
            ],
        ],
    ),
    (
        "- a\n  [x]: /u\n",
        [
            None,
            [],
            [
                [
                    "list",
                    "- a\n  [x]: /u\n",
                    None,
                    None,
                    [["- a\n  [x]: /u", "a\n[x]: /u", [["text", "a\n\n[x]: /u", "a\n[x]: /u", "a\n[x]: /u", []]]]],
                ]
            ],
        ],
    ),
    ("#", [None, [], [["heading", "#", "", "", []]]]),
    (
        "\U0001d11e#\n  -   - -\t \n",
        [
            None,
            [],
            [
                ["paragraph", "\U0001d11e#\n", "\U0001d11e#", "\U0001d11e#", []],
                ["hr", "  -   - -\t \n", None, None, []],
            ],
        ],
    ),
    ("<!--", [None, [], [["html", "<!--", "<!--", None, []]]]),
    ("\x1c\n===", [None, [], [["heading", "\x1c\n===", "\x1c", "\x1c", []]]]),
    ("\x1c", [None, [], [["paragraph", "\x1c", "\x1c", "\x1c", []]]]),
    ("-\t\ufeff", [None, [], [["list", "-", None, None, [["-", "", []]]], ["code", "\t\ufeff", None, None, []]]]),
    (
        "- \x1c",
        [None, [], [["list", "- \x1c", None, None, [["- \x1c", "\x1c", [["text", "\x1c", "\x1c", "\x1c", []]]]]]]],
    ),
    (
        "1. \t\n\n1. </pre>\n-\ufeff",
        [
            None,
            [],
            [
                [
                    "list",
                    "1. \t\n\n1. </pre>\n-",
                    None,
                    None,
                    [
                        ["1. \t\n\n", "", []],
                        [
                            "1. </pre>\n-",
                            "</pre>\n-",
                            [["text", "</pre>\n", "</pre>", "</pre>", []], ["list", "-", None, None, [["-", "", []]]]],
                        ],
                    ],
                ],
                ["paragraph", "\ufeff", "\ufeff", "\ufeff", []],
            ],
        ],
    ),
    (
        "- \ufeff\n\x1c",
        [
            None,
            [],
            [
                ["list", "-", None, None, [["-", "", []]]],
                ["paragraph", " \ufeff\n\x1c", " \ufeff\n\x1c", " \ufeff\n\x1c", []],
            ],
        ],
    ),
    (
        "\n-\n     \n\U0001d11e- ",
        [
            None,
            [],
            [
                ["space", "\n", None, None, []],
                ["list", "-", None, None, [["-", "", []]]],
                ["space", "\n     \n", None, None, []],
                ["paragraph", "\U0001d11e- ", "\U0001d11e- ", "\U0001d11e- ", []],
            ],
        ],
    ),
    (
        "2)   - ===\n\U0001d11e-\t\t\n\U0001d11e[@a.md]",
        [
            None,
            [],
            [
                [
                    "list",
                    "2)   - ===\n\U0001d11e-\t\t\n\U0001d11e[@a.md]",
                    None,
                    None,
                    [
                        [
                            "2)   - ===\n\U0001d11e-\t\t\n\U0001d11e[@a.md]",
                            "- ===\n\U0001d11e-\t\t\n\U0001d11e[@a.md]",
                            [
                                [
                                    "list",
                                    "- ===\n\U0001d11e-\t\t\n\U0001d11e[@a.md]",
                                    None,
                                    None,
                                    [
                                        [
                                            "- ===\n\U0001d11e-\t\t\n\U0001d11e[@a.md]",
                                            "===\n\U0001d11e-\t\t\n\U0001d11e[@a.md]",
                                            [
                                                [
                                                    "text",
                                                    "===\n\n\U0001d11e-\t\t\n\n\U0001d11e[@a.md]",
                                                    "===\n\U0001d11e-\t\t\n\U0001d11e[@a.md]",
                                                    "===\n\U0001d11e-\t\t\n\U0001d11e[@a.md]",
                                                    [],
                                                ]
                                            ],
                                        ]
                                    ],
                                ]
                            ],
                        ]
                    ],
                ]
            ],
        ],
    ),
    ("# a X#", [None, [], [["heading", "# a X#", "a X#", "a X#", []]]]),
    ("# X#", [None, [], [["heading", "# X#", "X#", "X#", []]]]),
    (
        "a\n<tr>\n@x.md\n",
        [None, [], [["paragraph", "a\n", "a", "a", []], ["html", "<tr>\n@x.md\n", "<tr>\n@x.md\n", None, []]]],
    ),
    ("a\n<TR>\n@x.md\n", [None, [], [["paragraph", "a\n<TR>\n@x.md\n", "a\n<TR>\n@x.md", "a\n<TR>\n@x.md", []]]]),
    (
        "a\n<fieldset>\n@x.md\n",
        [
            None,
            [],
            [["paragraph", "a\n", "a", "a", []], ["html", "<fieldset>\n@x.md\n", "<fieldset>\n@x.md\n", None, []]],
        ],
    ),
    (
        "a\n<menuitem>\n@x.md\n",
        [
            None,
            [],
            [["paragraph", "a\n", "a", "a", []], ["html", "<menuitem>\n@x.md\n", "<menuitem>\n@x.md\n", None, []]],
        ],
    ),
]


@pytest.mark.parametrize(("text", "tokens"), FULL_TOKEN_ROWS)
def test_each_token_s_raw_text_and_inline_source_are_marked_s(text: str, tokens: list[Any]) -> None:
    assert full_tree(marked_block.lex(text, _never)) == tokens


def test_the_depth_falls_back_one_level_as_each_nested_lexing_ends() -> None:
    # The second branch reaches the cap only when the first gave its depth back one level at a time.
    text = "- a\n  - b\n    - c\n  - d\n    - e\n      - f\n"
    with mock.patch.object(marked_block, "MAX_NESTING", 4):
        marked_block.lex(text.removesuffix("      - f\n"), _never)
        with pytest.raises(marked_block.Unread):
            marked_block.lex(text, _never)


@pytest.mark.parametrize(("text", "quote_at", "labels", "tokens"), TOKEN_ROWS)
def test_each_text_lexes_to_marked_s_tokens(
    text: str, quote_at: int | None, labels: list[str], tokens: list[Any]
) -> None:
    lexed = marked_block.lex(text, _never)
    assert (lexed.quote_at, sorted(lexed.labels), tree(lexed.tokens)) == (quote_at, labels, tokens)


def test_the_top_level_steps_take_the_text_up_to_the_blockquote_in_order() -> None:
    # Each step's span follows the one before it, a definition's included, and the tokens' raws are the spans of the
    # steps other than definitions, a single line feed's space merged into the token before it.
    text = "a\n\n[x]: /u\n- b\n\n# c\n> q\nd\n"
    lexed = marked_block.lex(text, _never)
    assert [kind for kind, _, _ in lexed.consumed] == ["paragraph", "space", "def", "list", "space", "heading"]
    assert [span[1:] for span in lexed.consumed] == [(0, 1), (1, 3), (3, 11), (11, 14), (14, 16), (16, 20)]
    assert lexed.quote_at == 20
    assert "".join(token.raw for token in lexed.tokens) == text[:3] + text[11:20]


def test_the_lexing_is_charged_each_source_line_and_token_it_reads() -> None:
    # Pinned at a fixed size: each source a block lexing starts on, each line a list item's loop reads, and each
    # token's raw, so a list item's text is charged again for each list holding it.
    spent: dict[str, int] = {}
    shapes = {
        "paragraph": "a\nb\n",
        "items": "- a\n  b\n- c\n",
        "nested items": "- a\n  - b\n",
        "an item ending early": "-\n\n",
        "a heading and a break": "# a\n---\n",
    }
    for name, text in shapes.items():
        charged: list[int] = []
        marked_block.lex(text, charged.append)
        spent[name] = sum(charged)
    assert spent == {
        "paragraph": 8,
        "items": 40,
        "nested items": 38,
        "an item ending early": 7,
        "a heading and a break": 16,
    }


def test_lists_nested_past_the_cap_are_not_read() -> None:
    def nested(levels: int) -> str:
        return "".join("  " * level + "- a @x.md\n" for level in range(levels))

    marked_block.lex(nested(marked_block.MAX_NESTING - 1), _never)
    with pytest.raises(marked_block.Unread):
        marked_block.lex(nested(marked_block.MAX_NESTING), _never)
    imports = audit._port_imports(nested(marked_block.MAX_NESTING))
    assert imports == audit.ClaudeImports([], [], [], ["x.md"] * marked_block.MAX_NESTING)


def test_a_form_marked_refuses_is_not_read() -> None:
    # marked throws "Infinite loop on byte" where no tokenizer takes the text, which a text token always does; with it
    # taking nothing, an item's line is left to none.
    with mock.patch.object(marked_block, "BLOCK_TEXT", re.compile(r"(?!)")):
        with pytest.raises(marked_block.Unread):
            marked_block.lex("- a\n", _never)
        assert audit._port_imports("- a @x.md\n") == audit.ClaudeImports([], [], [], ["x.md"])


def test_a_reading_past_its_budget_names_every_import_unsure() -> None:
    with mock.patch.object(audit, "WORK_PER_CHARACTER", 0), mock.patch.object(audit, "WORK_ALLOWANCE", 10):
        assert audit._port_imports("a\n\n@x.md and *@y.md*\n") == audit.ClaudeImports(
            [], [], [], ["x.md", "y.md", "y.md*"]
        )
    with mock.patch.object(audit, "_Budget", wraps=audit._Budget) as made:
        audit._port_imports("\ufeff---\nk\n---\n@x.md\n")
    made.assert_called_once_with(128 * len("@x.md\n") + 4_096)


def test_a_shared_budget_is_charged_and_raises_past_its_end() -> None:
    budget = audit._Budget(10**6)
    assert audit._inline_imports("*a* @b.md", {}, frozenset(), budget=budget).placed == {4: "b.md"}
    assert budget.left < 10**6
    with pytest.raises(audit._OverBudget):
        audit._inline_imports("*a* @b.md", {}, frozenset(), budget=audit._Budget(0))
    assert audit._inline_imports("*a* @b.md", {}, frozenset()).placed == {4: "b.md"}


def test_the_insides_of_the_comments_the_inline_lexer_reads_are_given() -> None:
    comments: list[str] = []
    reading = audit._inline_imports("a <!-- @c.md --> <!--> [<!-- d -->](u) @e.md", {}, frozenset(), comments=comments)
    assert sorted(comments) == ["", " @c.md ", " d "]
    assert list(reading.placed.values()) == ["e.md"]


SHAPES: dict[str, Callable[[int], str]] = {
    "an unclosed comment": lambda lines: "<!--\n" + "a @x.md\n" * lines,
    "an unclosed div": lambda lines: "<div>\n" + "a @x.md\n" * lines,
    "an unclosed pre": lambda lines: "<pre>\n" + "a @x.md\n" * lines,
    "an unclosed processing instruction": lambda lines: "<?\n" + "a @x.md\n" * lines,
    "an unclosed declaration": lambda lines: "<!X\n" + "a @x.md\n" * lines,
    "an unclosed fence": lambda lines: "```\n" + "a @x.md\n" * lines,
    "a paragraph and an underline": lambda lines: "a @x.md\n" * lines + "===\n",
    "a paragraph": lambda lines: "a @x.md\n" * lines,
    "text and headings": lambda lines: "a @x.md\n# h\n" * (lines // 2),
    "text and dashes": lambda lines: "a @x.md\n---\n" * (lines // 2),
    "an unclosed title": lambda lines: "[a]: /u '" + "b @x.md\n" * lines,
    "definitions": lambda lines: "[a]: /u\n" * lines + "@x.md\n",
    "list items": lambda lines: "- a @x.md\n  b\n" * (lines // 2),
    "numbered items": lambda lines: "1. a @x.md\n" * lines,
    "items opening blank": lambda lines: "- \n  a @x.md\n" * (lines // 2),
    "items continued lazily": lambda lines: "- a @x.md\nb\n" * (lines // 2),
    "one item continued lazily": lambda lines: "- a\n" + "b @x.md\n" * lines,
    "one item's brackets": lambda lines: "- a\n" + "[b @x.md\n" * lines,
    "items nested twenty deep": lambda lines: "".join("  " * (line % 20) + "- a @x.md\n" for line in range(lines)),
    "one line of tag attributes": lambda lines: "<a" + " b" * (8 * lines) + "\n@x.md\n",
    "one line of numbered markers": lambda lines: "1. " * (32 * lines) + "x @x.md\n",
    "one line of blockquote markers": lambda lines: "> " * (4 * lines) + "x @x.md\n",
    "an item line's spaces": lambda lines: "- a" + " " * (8 * lines) + "b @x.md\n",
    "an item's blank lines": lambda lines: "- a" + "\n" * (8 * lines) + "  b @x.md\n",
    "a heading's spaces": lambda lines: "# a" + " " * (8 * lines) + "b @x.md\n",
    "an HTML block's spaces": lambda lines: "<div>" + " " * (8 * lines) + "x @x.md\n",
    "a link destination's spaces": lambda lines: "[a](<x" + " " * (8 * lines) + "y>) @x.md\n",
    "closing tags on a last line with no line feed": lambda lines: "<pre>\n@x.md " + "</pre>" * (2 * lines),
    "comment openers after a closed comment": lambda lines: "<!-- a -->" + "<!--" * (4 * lines) + " @x.md\n",
    "spaces before a link destination cut at a parenthesis": lambda lines: (
        "[a](" + " " * (8 * lines) + "x" * (8 * lines) + ")y) @x.md\n"
    ),
    # Each line a JavaScript space marked does not count as blank, then spaces, so the rest of the paragraph after
    # each line's break is one run of JavaScript's spaces, which the break's rule once read again from each break.
    "a paragraph of vertical tab lines": lambda lines: "a @x.md\n" + "\v   \n" * lines + "b\n",
    "a paragraph of no-break space lines": lambda lines: "a @x.md\n" + "\u00a0   \n" * lines + "b\n",
    # Each code block's neighbours, and each setext underline's text, were once read anew for every block or underline.
    "fences between text": lambda lines: "```\n@a.md\n```\nt @b.md\n" * (lines // 4),
    "indented code after text": lambda lines: "t\n\n    @a.md\nt\n" * (lines // 4),
    "quoted fences": lambda lines: "> t\n> ```\n> @a\n> ```\n" * (lines // 4),
    "code in list items": lambda lines: "- `cat @a.md` x\n" * lines,
    "underlines after quoted text": lambda lines: "> a @x.md\n" + "b\n" * (lines // 2) + "===\n" * (lines // 2),
    "underlines after a list item": lambda lines: "- a @x.md\n" + "  b\n" * (lines // 2) + "===\n" * (lines // 2),
    "dashes after a quote": lambda lines: "> a @x.md\n" + "---\n" * lines,
    # The inline lexer's shapes, which marked's own expressions read again from each delimiter, bracket, tag, or
    # backtick run; deeply nested emphasis, which marked reads again at each level, runs out of its budget and is
    # named as unknown.
    "one line of star openers": lambda lines: "*a " * (8 * lines) + "@c.md\n",
    "one line of underscore openers": lambda lines: "_a " * (8 * lines) + "@c.md\n",
    "one long star run": lambda lines: "*" * (16 * lines) + "a @c.md\n",
    "one line of nested emphasis": lambda lines: "*a " * (4 * lines) + "@c.md" + " a*" * (4 * lines) + "\n",
    "one line of link openers": lambda lines: "[a](" * (8 * lines) + "@c.md\n",
    "one line of brackets": lambda lines: "[a " * (8 * lines) + "@c.md" + "]" * (8 * lines) + "\n",
    "one line of comment openers": lambda lines: "x" + " <!--" * (8 * lines) + " @c.md\n",
    "one line of quoted attributes": lambda lines: "x" + ' <a b="' * (8 * lines) + " @c.md\n",
    "one line of backtick runs": lambda lines: "x @x.md " + " ".join("`" * (run % 50 + 1) for run in range(8 * lines)),
    "emphasis across lines": lambda lines: "*a\n" * lines + "@c.md*\n",
    # Each lone tag's block was once judged anew from the tag to the file's next blank line.
    "lone tags after headings": lambda lines: "# T\n<b>\n" * (lines // 2) + "@x.md\n",
    "lone tags after headings, with imports": lambda lines: "# T\n<b>\n@a.md\n" * (lines // 3),
}


# The work each shape's reading charges its budget, at SHAPES' two sizes: a fixed count, so a reading that charges for
# more than a linear share of its text, as one that read a list item's text again from each of its lines would, fails
# here with no clock read. The regular expression engine's own steps are not charged; the test of the patterns below,
# and the review of the port's patterns, guard those.
WORK = {
    "an unclosed comment": (16010, 64010),
    "an unclosed div": (32022, 128022),
    "an unclosed pre": (32022, 128022),
    "an unclosed processing instruction": (40016, 160016),
    "an unclosed declaration": (40020, 160020),
    "an unclosed fence": (16008, 64008),
    "a paragraph and an underline": (32008, 128008),
    "a paragraph": (32000, 128000),
    "text and headings": (20000, 80000),
    "text and dashes": (20000, 80000),
    "an unclosed title": (32036, 128036),
    "definitions": (16024, 64024),
    "list items": (39990, 159990),
    "numbered items": (62989, 251989),
    "items opening blank": (26000, 104000),
    "items continued lazily": (36990, 147990),
    "one item continued lazily": (56014, 224014),
    "one item's brackets": (64014, 256014),
    "items nested twenty deep": (734490, 2937990),
    "one line of tag attributes": (64036, 256036),
    "one line of numbered markers": (9585851, 38385851),
    "one line of blockquote markers": (8008, 32008),
    "an item line's spaces": (48056, 192056),
    "an item's blank lines": (40067, 160067),
    "a heading's spaces": (32040, 128040),
    "an HTML block's spaces": (32050, 128050),
    "a link destination's spaces": (32077, 128077),
    "closing tags on a last line with no line feed": (38046, 152046),
    "comment openers after a closed comment": (32034, 128034),
    "spaces before a link destination cut at a parenthesis": (88073, 352073),
    "a paragraph of vertical tab lines": (17041, 68041),
    "a paragraph of no-break space lines": (17041, 68041),
    "fences between text": (15000, 60000),
    "indented code after text": (7500, 30000),
    "quoted fences": (5250, 21000),
    "code in list items": (92984, 371984),
    "underlines after quoted text": (3010, 12010),
    "underlines after a list item": (20050, 80050),
    "dashes after a quote": (4010, 16010),
    "one line of star openers": (120022, 480022),
    "one line of underscore openers": (120022, 480022),
    "one long star run": (96031, 384031),
    "one line of nested emphasis": (3077337, 12292865),
    "one line of link openers": (200027, 800027),
    "one line of brackets": (136023, 544023),
    "one line of comment openers": (216034, 864034),
    "one line of quoted attributes": (232032, 928032),
    "one line of backtick runs": (638040, 2547504),
    "emphasis across lines": (16033, 64033),
    "lone tags after headings": (15517, 62017),
    "lone tags after headings, with imports": (18308, 73308),
}


def work(text: str) -> int:
    """The work `_port_imports` charges its budget for `text`."""
    made: list[tuple[int, audit._Budget]] = []
    budget = audit._Budget

    def tracked(left: int) -> audit._Budget:
        made.append((left, budget(left)))
        return made[-1][1]

    with mock.patch.object(audit, "_Budget", side_effect=tracked):
        audit._port_imports(text)
    return sum(left - spent.left for left, spent in made)


@pytest.mark.parametrize("name", SHAPES)
def test_each_shape_charges_its_budget_in_proportion_to_its_size(name: str) -> None:
    assert (work(SHAPES[name](1_000)), work(SHAPES[name](4_000))) == WORK[name]


def test_the_deepest_shapes_reach_the_nesting_cap_and_the_blockquote() -> None:
    assert audit._port_imports(SHAPES["one line of numbered markers"](1_000)) == audit.ClaudeImports(
        [], [], [], ["x.md"]
    )
    assert audit._port_imports(SHAPES["one line of blockquote markers"](1_000)) == audit.ClaudeImports(
        [], [], ["x.md"], [], ["x.md"]
    )


# The backtracking forms a pattern of the port may not take, since each reads a run again from each of its characters,
# work the budget does not see: it counts lines and tokens, not the regular expression engine's steps. A pattern ending
# in a repeated class, `\s`-like escape, or `.` and then `\Z` or `$`, used by a method that tries it from each position
# in turn, as the port's trims once were; a lazy `[\s\S]*?`, `.*?`, negated class, or JS_DOT repeat outside an atomic
# group, which reads its text once, followed in the same alternative by a repeated class anchored to a line feed or the
# end, which reads that class's run again from each place the lazy repeat stops, as marked's own HTML block rule does
# for each closing tag on a last line with no line feed; and a lookaround whose body is a repeated class anchored to the
# end, which a pattern matched at each position reads again from each of them. A match at one position of a pattern
# ending in a run, as BLANK_LINE's on one line, reads it once. An interpolated value is read as `X`. The modules held to
# it are the port's, audit_ai_config's, and markdown_sections', whose ATX_HEADING audit_ai_config reads headings with.
END_ANCHORED_RUN = re.compile(r"(?:\]|\\[sSwWdD]|\.|X)[+*]\??(?:\\Z|\$)\)?$")
LAZY_THEN_ANCHORED_RUN = re.compile(
    r"(?:\[\\s\\S\]|\[\^[^\]]*\]|(?<![\\\]])\.|X)[*+]\?[^|]*?(?:\[[^\]]*\]|\\s|\.)[*+]\??(?:\\n|\\Z|\$)(?![?*])"
)
LOOKAROUND_RUN_TO_END = re.compile(r"\(\?<?[=!](?:\[[^\]]*\]|\\s|\.)[*+]\??(?:\\Z|\$)\)")
SCANNING = frozenset({"sub", "subn", "search", "findall", "finditer", "split"})
PATTERN_CALLS = SCANNING | {"compile", "match", "fullmatch"}


def _pattern_text(node: ast.expr) -> str | None:
    """A pattern's text as written, each interpolated value or name read as `X`, or None for one computed otherwise."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(
            part.value if isinstance(part, ast.Constant) and isinstance(part.value, str) else "X"
            for part in node.values
        )
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _pattern_text(node.left), _pattern_text(node.right)
        return None if left is None or right is None else left + right
    if isinstance(node, ast.Name):
        return "X"
    return None


def _compiled_text(node: ast.expr) -> str | None:
    """The text of the pattern a `re.<function>(pattern, ...)` call is given, or None for any other expression."""
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "re"
        and node.func.attr in PATTERN_CALLS
        and node.args
    ):
        return _pattern_text(node.args[0])
    return None


# A pattern's text in the pieces that count for nesting: an escape, a character class, an atomic group's opener, or one
# character.
PATTERN_PIECE = re.compile(r"\\.|\[\^?\]?(?:\\.|[^\]\\])*\]|\(\?>|.", re.DOTALL)


def _outside_atomic_groups(text: str) -> str:
    """`text` with each atomic group `(?>...)` read as `A`: the engine gives back none of what one matched, so a lazy
    repeat inside it is not tried again from each place it could stop."""
    kept: list[str] = []
    depth = 0
    for piece in PATTERN_PIECE.findall(text):
        if piece == "(?>" or (depth and piece == "("):
            kept += ["A"] * (depth == 0)
            depth += 1
        elif depth and piece == ")":
            depth -= 1
        elif depth == 0:
            kept.append(piece)
    return "".join(kept)


def backtracking_forms(sources: list[str]) -> list[str]:
    """Each backtracking form in `sources`: `lazy: ` or `lookaround: ` and a pattern's text, and `scan: ` and a scanning
    call on a pattern ending in a run, through a module-level name compiled so in any of the sources, as one module
    imports another's, `re.<method>` given such a pattern, or `re.compile(...)` of one called at once."""
    trees = [ast.parse(source) for source in sources]
    found: list[str] = []
    ended: set[str] = set()
    for node in (node for tree in trees for node in ast.walk(tree)):
        text = _compiled_text(node) if isinstance(node, ast.expr) else None
        if text is not None:
            found += [f"lazy: {text}"] * bool(LAZY_THEN_ANCHORED_RUN.search(_outside_atomic_groups(text)))
            found += [f"lookaround: {text}"] * bool(LOOKAROUND_RUN_TO_END.search(text))
        if isinstance(node, ast.Assign) and (text := _compiled_text(node.value)) and END_ANCHORED_RUN.search(text):
            ended |= {target.id for target in node.targets if isinstance(target, ast.Name)}
    for node in (node for tree in trees for node in ast.walk(tree)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in SCANNING:
            receiver = node.func.value
            text = _compiled_text(node) if isinstance(receiver, ast.Name) and receiver.id == "re" else None
            text = _compiled_text(receiver) if text is None else text
            if (isinstance(receiver, ast.Name) and receiver.id in ended) or (text and END_ANCHORED_RUN.search(text)):
                found.append(f"scan: {ast.unparse(node)}")
    return found


@pytest.mark.parametrize(
    "raw",
    [
        "<!-- a -->",
        "<!-- a --><!--",
        "<!-- a --><!-- b -->x<!--<!--",
        "<!-->",
        "<!---->-->",
        "x<!-- a\n -->y-->z<!--",
        "-->",
        "<!--",
    ],
)
def test_the_closed_comments_are_taken_out_as_javascript_s_replace_takes_them(raw: str) -> None:
    # Searched only up to the last -->, so the openers after it are read once; Claude Code's walk replaces with
    # the pattern itself.
    assert audit._without_closed_comments(raw) == audit.CLOSED_COMMENT.sub("", raw)


# An HTML block's comments are taken out with nothing in their place, so the text right after one still starts an
# import; and an _ with a letter on both sides is no cut of a path, read where the readings may disagree, even when it
# stands second to last.
@pytest.mark.parametrize(
    ("text", "read"),
    [
        ("<div>\n<!-- a -->@x.md\n", audit.ClaudeImports([], ["x.md"])),
        ("> @a_b\n", audit.ClaudeImports([], [], ["a_b"], [], ["a_b"])),
    ],
)
def test_a_comment_leaves_no_trace_and_an_underscore_inside_a_word_is_no_cut(
    text: str, read: audit.ClaudeImports
) -> None:
    assert audit._port_imports(text) == read


def test_the_closed_comments_are_searched_for_only_up_to_the_last_closer() -> None:
    # The removal's text, recorded as the walk hands it over, ends at the last -->: the openers after it, which the
    # substitution would read again from each of them, are never searched.
    searched: list[str] = []

    class Recording:
        def sub(self, replacement: str, text: str) -> str:
            searched.append(text)
            return CLOSED_COMMENT.sub(replacement, text)

    CLOSED_COMMENT = audit.CLOSED_COMMENT
    text = SHAPES["comment openers after a closed comment"](10)
    with mock.patch.object(audit, "CLOSED_COMMENT", Recording()):
        assert audit._port_imports(text).loaded == ["x.md"]
    assert searched == ["<!-- a -->"]


def test_no_pattern_of_the_port_reads_a_run_again_from_each_of_its_characters() -> None:
    # audit_ai_config's break and frontmatter entry patterns, and markdown_sections' ATX_HEADING, each once read a run
    # of whitespace again from each place a lazy repeat or a match stopped, so the test reads all three modules.
    modules = (marked_block, audit, markdown_sections)
    sources = [Path(module.__file__).read_text(encoding="utf-8") for module in modules if module.__file__]
    assert len(sources) == 3
    assert backtracking_forms(sources) == []


# The forms the test above refuses, each as a module's source: the trim the port once wrote, with its pattern compiled
# in one module and used in another as audit_ai_config used marked_block's; the spellings `re.sub` and a pattern
# compiled and called at once; marked's HTML block rule as the port once spelled it, and by lines with its closing tag
# not atomic; the break pattern matched at each position; and the frontmatter entry and ATX heading patterns as they
# were written. Then the forms it leaves alone: a strip, one match at a position, a run not at the end, the HTML rule
# as the port spells it now, a lazy repeat whose anchor is optional, a lookahead that ends at a character, and the
# break, frontmatter entry, and ATX heading patterns as they are written now.
OLD_TRIM = r"""import re
JS_SPACE_END = re.compile(rf"[{JS_SPACE}]+\Z")
def js_trim(text):
    return JS_SPACE_END.sub("", text)
"""
OLD_HTML = r"""import re
HTML = re.compile(rf"<(script|pre|style|textarea)[{JS_SPACE}>][\s\S]*?(?:</\1>[^\n]*\n+|\Z)")
"""
BACKTRACKING_SOURCES = [
    ([OLD_TRIM], ["scan: JS_SPACE_END.sub('', text)"]),
    (
        [OLD_TRIM, "from marked_block import JS_SPACE_END\nJS_SPACE_END.sub('', href)\n"],
        ["scan: JS_SPACE_END.sub('', text)", "scan: JS_SPACE_END.sub('', href)"],
    ),
    ([r"""re.sub(r"\s+$", "", text)"""], [r"scan: re.sub('\\s+$', '', text)"]),
    ([r"""re.compile(r"[ \t]*\Z").search(text)"""], [r"scan: re.compile('[ \\t]*\\Z').search(text)"]),
    ([OLD_HTML], [r"lazy: <(script|pre|style|textarea)[X>][\s\S]*?(?:</\1>[^\n]*\n+|\Z)"]),
    ([r"""BREAK = re.compile(rf"(?: {{2,}}|\\)\n(?![{JS_SPACE}]*\Z)")"""], [r"lookaround: (?: {2,}|\\)\n(?![X]*\Z)"]),
    ([r"""re.match(r"^(\w+):[ \t]*(.*?)[ \t]*$", line)"""], [r"lazy: ^(\w+):[ \t]*(.*?)[ \t]*$"]),
    (
        [r"""ATX = re.compile(r" {0,3}(?P<marks>#{1,6})[ \t]+(?P<text>.*?)(?:[ \t]+#+)?[ \t]*$")"""],
        [r"lazy:  {0,3}(?P<marks>#{1,6})[ \t]+(?P<text>.*?)(?:[ \t]+#+)?[ \t]*$"],
    ),
    (
        [r"""HTML = re.compile(rf"<(pre)[{S}>](?:(?:[^\n]*\n)*?(?:[^\n]*?</\1>)[^\n]*\n+|[\s\S]*\Z)")"""],
        [r"lazy: <(pre)[X>](?:(?:[^\n]*\n)*?(?:[^\n]*?</\1>)[^\n]*\n+|[\s\S]*\Z)"],
    ),
    (['def js_trim(text):\n    return text.rstrip(" ")\n'], []),
    (
        [
            r"""BLANK_LINE = re.compile(r"[ \t]*\Z")
BLANK_LINE.match(line)
"""
        ],
        [],
    ),
    (
        [
            r"""RUN = re.compile(r"[ \t]+")
RUN.sub(" ", text)
"""
        ],
        [],
    ),
    (
        [r"""HTML = re.compile(rf"<(pre)[{S}>](?:(?:[^\n]*\n)*?(?>[^\n]*?</\1>)[^\n]*\n+|[\s\S]*\Z)")"""],
        [],
    ),
    ([r"""FRONT_MATTER = re.compile(rf"---[{S}]*\n[\s\S]*?---[{S}]*\n?")"""], []),
    ([r"""BREAK = re.compile(r"(?: {2,}|\\)\n(?![ \t]*x)")"""], []),
    ([r"""BREAK = re.compile(r"(?: {2,}|\\)\n")"""], []),
    ([r"""ENTRY = re.compile(r"^(\w+):[ \t]*+((?:.*[^ \t\n])?)[ \t]*$")"""], []),
    (
        [
            r"""ATX = re.compile(
    r" {0,3}(?P<marks>#{1,6})[ \t]++(?P<text>[^\n]*[^ \t\n](?=[ \t]+#+[ \t]*$)|(?:[^\n]*[^ \t\n])?)"
    r"(?:[ \t]+#+)?[ \t]*$"
)"""
        ],
        [],
    ),
]


@pytest.mark.parametrize(("sources", "found"), BACKTRACKING_SOURCES)
def test_each_backtracking_form_is_found_and_a_linear_one_is_not(sources: list[str], found: list[str]) -> None:
    assert backtracking_forms(sources) == found


@pytest.mark.parametrize(
    ("text", "imports"),
    [
        # A list item's text token is read raw too, its code span included; a paragraph's is not.
        ("- `cat @x.md`\n", audit.ClaudeImports(["x.md`"], [])),
        ("`cat @x.md`\n", audit.ClaudeImports([], [])),
        # Of an HTML block that starts as a comment, what follows the comment is read raw; any other is named.
        ("<!-- c --> @a.md\n", audit.ClaudeImports(["a.md"], [])),
        (" <!-- c --> @a.md\n", audit.ClaudeImports(["a.md"], [])),
        ("<div>\n@x.md <!-- @y.md -->\n", audit.ClaudeImports([], ["x.md"])),
        ("a <!-- @c.md --> @d.md\n", audit.ClaudeImports(["d.md"], ["c.md"])),
        # Each import counts as often as it is written.
        ("@a.md @a.md\n- @a.md\n", audit.ClaudeImports(["a.md", "a.md", "a.md"], [])),
        # Claude Code's loader takes the front matter off, after a byte order mark.
        ("---\nk: @x.md\n---\n@y.md\n", audit.ClaudeImports(["y.md"], [])),
        ("\ufeff---\nk: @x.md\n---\n@y.md\n", audit.ClaudeImports(["y.md"], [])),
        # From the blockquote on, each import is unknown, and one written with no markup is still examined.
        ("@a.md\n> q\n@b.md\n", audit.ClaudeImports(["a.md"], [], ["b.md"], [], ["b.md"])),
        (
            "> q\n\n*see @docs/a_b_c_d_e_f_g_h_i.md*\n",
            audit.ClaudeImports([], [], ["docs/a_b_c_d_e_f_g_h_i.md", "docs/a_b_c_d_e_f_g_h_i.md*"]),
        ),
        # A tab after a path is read as written and as a space.
        ("> q\n@p.md\\\t\n", audit.ClaudeImports([], [], ["p.md", "p.md "], [], ["p.md"])),
        # A label the blockquote's lines may define makes the bracket before them unknown.
        ("[@x.md]\n\n> q\n\n[@x.md]: /u\n", audit.ClaudeImports([], [], ["x.md", "x.md]:"], ["x.md"])),
        ("[see @x.md][r]\n\n> q\n[r]: /u\n", audit.ClaudeImports([], [], [], ["x.md][r]", "x.md"])),
        ("[see @x.md][r s]\n\n> q\n[r s]: /u\n", audit.ClaudeImports([], [], [], ["x.md][r", "x.md"])),
        ("[x]: /u\n\n[@a.md][x]\n\n> q\n[x]: /v\n", audit.ClaudeImports(["a.md"], [])),
        # A backslash before punctuation beyond U+FFFF makes its unit's imports unknown.
        ("a \\\U0001d11e @x.md*\n", audit.ClaudeImports([], [], [], ["x.md", "x.md*"])),
        ("- a \\\U0001d11e @x.md*\n", audit.ClaudeImports(["x.md*"], [], [], ["x.md", "x.md*"])),
    ],
)
def test_each_import_is_read_as_claude_code_s_walk_reads_its_token(text: str, imports: audit.ClaudeImports) -> None:
    assert audit._port_imports(text) == imports


def test_the_second_reading_is_charged_to_the_first_reading_s_budget() -> None:
    # A label the blockquote's lines define has the blocks before it read again, and that reading spends the one
    # budget the file has, never one of its own.
    budgets: list[object] = []

    class Recording(audit._PortWalk):
        def __init__(self, labels: frozenset[str], budget: audit._Budget) -> None:
            budgets.append(budget)
            super().__init__(labels, budget)

    with mock.patch.object(audit, "_PortWalk", Recording):
        audit._port_imports("[see @x.md][r]\n\n> q\n[r]: /u\n")
    assert len(budgets) == 2
    assert budgets[1] is budgets[0]


def test_an_import_with_more_markup_than_the_cuts_is_named_unknown_never_loaded() -> None:
    # The stated limit: a path Claude Code ends after more than UNSURE_CUTS markup characters is not among the paths
    # named, but the import is named as unknown, never loaded.
    imports = audit._port_imports("> q\n\n@a*b*c*d*e*f*g*h*i*j.md\n")
    assert imports.loaded == []
    assert imports.in_unsure_code == [
        "a",
        "a*b",
        "a*b*c",
        "a*b*c*d",
        "a*b*c*d*e",
        "a*b*c*d*e*f",
        "a*b*c*d*e*f*g",
        "a*b*c*d*e*f*g*h",
        "a*b*c*d*e*f*g*h*i*j.md",
    ]


@pytest.mark.parametrize(
    ("written", "paths", "plain"),
    [
        ("a.md", ["a.md"], True),
        ("docs/a_b.md_", ["docs/a_b.md", "docs/a_b.md_"], False),
        ("_a.md", ["_a.md"], False),
        ("a__b.md", ["a", "a_", "a__b.md"], False),
        ("a_\U0001d400.md", ["a", "a_\U0001d400.md"], False),
        ("a_\U00010000.md", ["a", "a_\U00010000.md"], False),
        ("a_é.md", ["a_é.md"], True),
        ("a\\ b", ["a", "a b"], False),
    ],
)
def test_an_import_is_cut_before_markup_but_an_underscore_inside_a_word(
    written: str, paths: list[str], plain: bool
) -> None:
    assert audit._cut_paths(written) == (paths, plain)


# Every row of the issues this reading closes, with what Claude Code 2.1.332 loads, and what the reading gives: loaded,
# inside HTML, and named as unknown from a blockquote on. A row that stands after a blockquote is unknown, never loaded
# and never dropped, which is how each such issue's defect, a path Claude Code does not load named as loading and
# examined for a missing file, or one it loads left out, is gone.
ISSUE_ROWS: list[tuple[str, str, list[str], list[str], list[str], list[str]]] = [
    ("#3970", "- a\n> q `cat @x.md`\n", [], [], [], ["x.md", "x.md`"]),
    ("#3970", "- a\n> q\nUse `cat @x.md`\n===\n", [], [], [], ["x.md", "x.md`"]),
    ("#3972", "- \n  Run `cat @x.md` now\n", [], [], [], []),
    ("#3972", "1. \n   Run `cat @x.md` now\n", [], [], [], []),
    ("#3972", "> - \nRun `cat @x.md` now\n", [], [], [], ["x.md", "x.md`"]),
    ("#3974", "- - b `cat @x.md`\n===\n", [], [], [], []),
    ("#3974", "> - a\n>   - b `cat @x.md`\n>   ===\n", [], [], [], ["x.md", "x.md`"]),
    ("#3979", "</pre>\n>@x.md\n", ["x.md"], [], [], ["x.md"]),
    ("#3979", "Intro\n\n</style>\n>@x.md\n", ["x.md"], [], [], ["x.md"]),
    ("#3979", "</prefix>\n>@x.md\n", ["x.md"], [], [], ["x.md"]),
    ("#3979", "</pre>\n+ m\n><pre></pre>\n` @w`\n", ["w`"], [], [], ["w", "w`"]),
    ("#3979", "</pre>\n1) ``\n>~~~\n` @w`\n", ["w`"], [], [], ["w", "w`"]),
    ("#3979", "1)\t</pre>\n\t\t0. # ` @d`\n", ["d`"], ["d`"], [], []),
    ("#3979", "<prefix>\n@not_raw.md\n", ["not_raw.md"], ["not_raw.md"], [], []),
    ("#3979", "<prefix>\n>@x.md\n", ["x.md"], [], [], ["x.md"]),
    ("#3986", "# T\n  <!-- c -->\n2. Run `cat @x.md now`\n", ["x.md"], ["x.md"], [], []),
    ("#3986", "---\n  <!-- c -->\n2. Run `cat @x.md now`\n", ["x.md"], ["x.md"], [], []),
    ("#3986", "Title\n===\n  <!-- c -->\n2. Run `cat @x.md now`\n", ["x.md"], ["x.md"], [], []),
    ("#3986", "<!-- a -->\n  <!-- c -->\n2. Run `cat @x.md now`\n", ["x.md"], ["x.md"], [], []),
    ("#3986", "<pre>x</pre>\n  <!-- c -->\n2. Run `cat @x.md now`\n", ["x.md"], ["x.md"], [], []),
    ("#3968", "-\n  Run `cat @x.md` now\n", ["x.md`"], ["x.md`"], [], []),
    ("#3968", "1.\n   Run `cat @x.md` now\n", ["x.md`"], ["x.md`"], [], []),
    ("#3969", "- a\n<span>\n@x.md\n", [], [], ["x.md"], []),
    ("#3969", "- a\n  <span>\n  @x.md\n", [], [], ["x.md"], []),
    ("#3969", "1. a\n<span>\n@x.md\n", [], [], ["x.md"], []),
    ("#3969", "> - a\n> <span>\n> @x.md\n", [], [], [], ["x.md"]),
    ("#3971", "[a]: /u\n<span>\n@x.md\n", [], [], ["x.md"], []),
    ("#3971", "Text\n> <span>\n> @x.md\n", [], [], [], ["x.md"]),
    ("#3971", "- a\n- <span>\n  @x.md\n", [], [], ["x.md"], []),
    ("#3973", "> # T\n> <span>\n> @x.md\n", [], [], [], ["x.md"]),
    ("#3973", "- # T\n  <span>\n  @x.md\n", [], [], ["x.md"], []),
    ("#3973", "> ---\n> <span>\n> @x.md\n", [], [], [], ["x.md"]),
    ("#3977", "> - a\n    # h `cat @h.md`\n", ["h.md`"], [], [], ["h.md", "h.md`"]),
    ("#3977", "-\t@p.md\n>   ~~~\nUse `cat @x.md` here\n", ["p.md", "x.md`"], [], [], ["p.md", "x.md", "x.md`"]),
    ("#3982", "---\nnote: see @x.md\n---\n# Title\n", [], [], [], []),
    ("#3982", "\ufeff---\nk: @x.md\n---\n", [], [], [], []),
    ("#3982", "---\na\nb `x --- @y.md` c\n", ["y.md`"], ["y.md`"], [], []),
]


# Rows the review of the built port asked for, each with what Claude Code 2.1.332 loads and the reading's output:
# loaded, inside HTML, named unknown from a blockquote on, and named unknown where readings disagree. A character beyond
# U+FFFF before a list item's lazy line, which JavaScript counts as two, and JavaScript's spaces where Python's differ;
# then HTML blocks of the first kind as the port spells their rule by lines, and the link destination trims.
RECORDED_ROWS: list[tuple[str, list[str], list[str], list[str], list[str], list[str]]] = [
    ("- a\n\U0001f680x    y\nRun `cat @x.md` now\n", ["x.md`"], ["x.md`"], [], [], []),
    ("- a\n\U0001f680    launch\nRun `cat @x.md` now\n", [], [], [], [], []),
    ("- Notes \U0001f4dd\n\U0001f4dd # heading-ish\nSee `cat @x.md` here\n", [], [], [], [], []),
    ("- a\n\U0001f680\U0001f680  ```\nRun `cat @x.md` now\n", ["x.md`"], ["x.md`"], [], [], []),
    ("-  a\n\U0001f680   # b\nRun `cat @x.md` now\n", [], [], [], [], []),
    ("<pre\ufeffx>\n@a.md\n\nb @b.md\n", [], [], ["a.md", "b.md"], [], []),
    ("<pre\x1cx>\n@a.md\n\nb @b.md\n", ["a.md", "b.md"], ["a.md", "b.md"], [], [], []),
    ("<pre\x85x>\n@a.md\n\nb @b.md\n", ["a.md", "b.md"], ["a.md", "b.md"], [], [], []),
    ("a @x.md\n\x1c\n===\n", ["x.md"], ["x.md"], [], [], []),
    ("a @x.md\n\x85\n===\n", ["x.md"], ["x.md"], [], [], []),
    ("- a\n  b `cat @x.md`\n\x1c\n===\n", [], [], [], [], []),
    ("- x\n      a\u2028    b @c.md\n", ["c.md"], ["c.md"], [], [], []),
    ("- a\n<\u212a>\nRun `cat @x.md` now\n", ["x.md`"], ["x.md`"], [], [], []),
    ("- a\n<\u017f>\nRun `cat @x.md` now\n", ["x.md`"], ["x.md`"], [], [], []),
    ("-  a\n\U0001f680\U0001f680 # b\nRun `cat @x.md` now\n", ["x.md`"], ["x.md`"], [], [], []),
    # HTML blocks of the first kind, each ending as marked ends it.
    ("<pre>\na</pre>b</pre>", [], [], [], [], []),
    ("<pre>\na</pre>b\nc @x.md\n", ["x.md"], ["x.md"], [], [], []),
    ("<pre>\n</pre></pre>\n@x.md\n", ["x.md"], ["x.md"], [], [], []),
    ("<PRE>\nx</pre> y\n\n@x.md\n", ["x.md"], ["x.md"], [], [], []),
    ("<pre>\nx\n</pre", [], [], [], [], []),
    ("<script>\n</pre>\n@x.md\n", [], [], ["x.md"], [], []),
    # A link destination trimmed of JavaScript's spaces, not Python's: the whole one, and the text before its first
    # unbalanced parenthesis, which marked cuts short by the spaces before it.
    ("[see @x.md](<x>\x85)\n", ["x.md]("], ["x.md]("], [], [], []),
    ("[a](   \x85@y)z)\n", ["y)z)"], ["y)z)"], [], [], []),
]


@pytest.mark.parametrize(("text", "loads", "loaded", "in_html", "unknown", "markup"), RECORDED_ROWS)
def test_each_recorded_row_is_read_as_claude_code_loads_it(
    text: str, loads: list[str], loaded: list[str], in_html: list[str], unknown: list[str], markup: list[str]
) -> None:
    imports = audit._port_imports(text)
    assert (imports.loaded, imports.in_html, imports.in_unsure_code, imports.in_unsure_markup) == (
        loaded,
        in_html,
        unknown,
        markup,
    )
    assert set(imports.loaded) <= set(loads) <= set(imports.loaded) | set(imports.in_unsure_code)


@pytest.mark.parametrize(
    ("text", "start", "sliced"),
    [
        ("abc", 0, "abc"),
        ("abc", 2, "c"),
        ("abc", 5, ""),
        ("\U0001f680x", 2, "x"),
        ("\U0001f680x", 1, "\ude80x"),
        ("a\U0001f680\U0001f680 # b", 2, "\ude80\U0001f680 # b"),
        ("a\U0001f680\U0001f680 # b", 3, "\U0001f680 # b"),
        ("\u00e9\U0001d11e", 3, ""),
        ("\uffffa", 1, "a"),
    ],
)
def test_a_slice_counts_utf_16_units(text: str, start: int, sliced: str) -> None:
    assert marked_block.js_slice(text, start) == sliced


def test_a_trim_takes_javascript_s_spaces_and_no_others() -> None:
    assert marked_block.js_trim("\ufeff\u00a0 a b\u2028\u3000") == "a b"
    assert marked_block.js_trim("\x1ca\x85") == "\x1ca\x85"
    assert set(marked_block.JS_SPACE_CHARACTERS) == {
        character for character in map(chr, range(0x10000)) if re.fullmatch(f"[{marked_block.JS_SPACE}]", character)
    }


@pytest.mark.parametrize(("issue", "text", "loads", "loaded", "in_html", "unknown"), ISSUE_ROWS)
def test_each_issue_row_is_read_as_claude_code_loads_it_or_named_unknown(
    issue: str, text: str, loads: list[str], loaded: list[str], in_html: list[str], unknown: list[str]
) -> None:
    imports = audit._port_imports(text)
    assert (imports.loaded, imports.in_html, imports.in_unsure_code, imports.in_unsure_markup) == (
        loaded,
        in_html,
        unknown,
        [],
    ), issue
    assert set(imports.loaded) <= set(loads), issue
    assert set(loads) <= set(imports.loaded) | set(imports.in_unsure_code), issue
