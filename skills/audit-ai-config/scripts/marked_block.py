# This module ports marked v15.0.0's block lexer (https://github.com/markedjs/marked): Lexer.blockTokens in Lexer.ts,
# the block tokenizers in Tokenizer.ts, and their rules in rules.ts. marked's licence, from its LICENSE.md at v15.0.0,
# follows as it is written there, its two sections each under its name, the second rewrapped to this file's width.
#
# Marked:
#
# Copyright (c) 2018+, MarkedJS (https://github.com/markedjs/)
# Copyright (c) 2011-2018, Christopher Jeffrey (https://github.com/chjj/)
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in
# all copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
# THE SOFTWARE.
#
# Markdown:
#
# Copyright © 2004, John Gruber
# http://daringfireball.net/
# All rights reserved.
#
# Redistribution and use in source and binary forms, with or without modification, are permitted provided that the
# following conditions are met:
#
# * Redistributions of source code must retain the above copyright notice, this list of conditions and the following
#   disclaimer.
# * Redistributions in binary form must reproduce the above copyright notice, this list of conditions and the
#   following disclaimer in the documentation and/or other materials provided with the distribution.
# * Neither the name “Markdown” nor the names of its contributors may be used to endorse or promote products derived
#   from this software without specific prior written permission.
#
# This software is provided by the copyright holders and contributors “as is” and any express or implied
# warranties, including, but not limited to, the implied warranties of merchantability and fitness for a particular
# purpose are disclaimed. In no event shall the copyright owner or contributors be liable for any direct, indirect,
# incidental, special, exemplary, or consequential damages (including, but not limited to, procurement of substitute
# goods or services; loss of use, data, or profits; or business interruption) however caused and on any theory of
# liability, whether in contract, strict liability, or tort (including negligence or otherwise) arising in any way out
# of the use of this software, even if advised of the possibility of such damage.
"""marked v15.0.0's block lexer, as Claude Code lexes a CLAUDE.md, for audit-ai-config's reading of its @path imports.

Claude Code lexes a CLAUDE.md with a Markdown lexer that derives from marked (https://github.com/markedjs/marked), with
GitHub's extensions off, and reads its imports from the tokens. This module ports marked v15.0.0's block lexer,
`Lexer.blockTokens` and the block tokenizers in `Tokenizer.ts` with their rules in `rules.ts`, each function naming the
lines it ports, and nothing else: inline lexing is audit_ai_config's port (`_InlineLexer`), which reads each token's
inline source this lexer queues.

One tokenizer is not ported, the blockquote's, since Claude Code's lexer reads a blockquote's lines its own way, which
marked's releases do not: where marked would start a blockquote, at any depth, lexing stops, and `lex` gives the tokens
of the top-level blocks before the one it stopped in, and where that block starts. A list item's `loose` and task
fields decide only how an item renders, so they are not ported either. Nothing is read past a budget of work, a depth
of nested lists, or a form marked's lexer itself refuses: past a depth or at such a form it raises `Unread`, and the
caller's `spend`, charged for each line and token read, stops it past the caller's budget.

JavaScript's regular expressions are spelled here as Python reads them: `$` with no `m` flag as `\\Z`, `.` as
`JS_DOT`, `\\s` as the class of `JS_SPACE`, `\\d` as `[0-9]`, and `[a-z]` with the `i` flag under `re.ASCII`, since
neither JavaScript class matches a character beyond ASCII that Python's would. A rule is matched at a position, never
on a copy of what follows it, so `^` is the position matched at and no rule looks behind it. JavaScript's trim() is
`js_trim`, and its trimEnd() `rstrip(JS_SPACE_CHARACTERS)`, which each read a run of spaces once, where a pattern
anchored at the end would try it from each of its characters. JavaScript counts a string in UTF-16 units, so a
character beyond U+FFFF is two: where marked slices a line past characters other than spaces, the slice is
`js_slice`'s.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

LANGUAGE_READER_ALLOWED = {
    "HEADING": (
        "is marked v15.0.0's ATX heading rule, which Claude Code's import reader lexes with; markdown_sections reads "
        "CommonMark's headings, where marked's rule ends a heading's text at a JavaScript line terminator and reads "
        "JavaScript's spaces"
    ),
    "LHEADING_BLOCK_START": (
        "is the ATX heading start marked v15.0.0's setext heading rule stops at, which Claude Code's import reader "
        "lexes with; markdown_sections reads CommonMark's headings"
    ),
    "PARAGRAPH": (
        "is the ATX heading start marked v15.0.0's paragraph rule stops at, which Claude Code's import reader lexes "
        "with; markdown_sections reads CommonMark's headings, and marked's rule reads JavaScript's spaces after the #s"
    ),
}
DUPLICATION_ALLOWED = {
    "find_fences": (
        "FENCES is marked v15.0.0's fence rule, which Claude Code's import reader lexes with, and ITEM_FENCES, "
        "LHEADING_BLOCK_START, and PARAGRAPH spell its opening run again where marked's rules do, to stop a list item, "
        "a setext heading, or a paragraph before a fence; "
        "skills/ejryan89-skill-core/scripts/markdown_sections.py's find_fences reads CommonMark's fences, which "
        "marked's rule parts from: its close takes any run of backticks or tildes after the opener's, and a fence a "
        "list item holds is read inside that item's own lexing"
    ),
}

# JavaScript's `\s`, which marked's rules and trim() read: Python's `\s` holds U+001C to U+001F and not U+FEFF.
JS_SPACE = "\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
# The characters of JS_SPACE, one by one, for str.strip and a test of one character.
JS_SPACE_CHARACTERS = "\t\n\v\f\r \u00a0\u1680\u2028\u2029\u202f\u205f\u3000\ufeff" + "".join(
    chr(code) for code in range(0x2000, 0x200B)
)
# JavaScript's `.` stops at these line terminators.
JS_DOT = r"[^\n\r\u2028\u2029]"
# The kinds of token marked's block lexer tries, in its order (Lexer.ts:132-284).
BLOCK_KINDS = (
    "space",
    "code",
    "fences",
    "heading",
    "hr",
    "blockquote",
    "list",
    "html",
    "def",
    "lheading",
    "paragraph",
    "text",
)
# How many lists may nest, each item's text lexed again inside the one holding it, before the lexing stops.
MAX_NESTING = 100

# rules.ts:73-76, the block rules marked's block lexer tries in order (rules.ts:77-152).
NEWLINE = re.compile(r"(?:[ \t]*(?:\n|\Z))+")
BLOCK_CODE = re.compile(r"(?:(?: {4}| {0,3}\t)[^\n]+(?:\n(?:[ \t]*(?:\n|\Z))*)?)+")
FENCES = re.compile(
    r" {0,3}(`{3,}(?=[^`\n]*(?:\n|\Z))|~{3,})([^\n]*)(?:\n|\Z)(?:|([\s\S]*?)(?:\n|\Z))(?: {0,3}\1[~`]* *(?=\n|\Z)|\Z)"
)
HR_BODY = r" {0,3}(?:(?:-[\t ]*){3,}|(?:_[ \t]*){3,}|(?:\*[ \t]*){3,})(?:\n+|\Z)"
HR = re.compile(HR_BODY)
HEADING = re.compile(rf" {{0,3}}(#{{1,6}})(?=[{JS_SPACE}]|\Z)({JS_DOT}*)(?:\n+|\Z)")
BULLET = r"(?:[*+-]|[0-9]{1,9}[.)])"
# What a setext heading's text may not start with, nor any line of it after the first (rules.ts:81-88).
LHEADING_BLOCK_START = re.compile(
    rf"{BULLET} |(?: {{4}}| {{0,3}}\t)| {{0,3}}(?:`{{3,}}|~{{3,}})| {{0,3}}>| {{0,3}}#{{1,6}}| {{0,3}}<[^\n>]+>\n"
)
LHEADING_BLANK = re.compile(rf"[{JS_SPACE}]*?\n")
LHEADING_UNDERLINE = re.compile(r"\n {0,3}(=+|-+) *(?:\n+|\Z)")
LINE_TERMINATOR = re.compile(r"[\n\r\u2028\u2029]")
BLOCK_TEXT = re.compile(r"[^\n]+")
DEF = re.compile(
    rf" {{0,3}}\[((?![{JS_SPACE}]*\])(?:\\{JS_DOT}|[^\[\]\\])+)\]: *(?:\n[ \t]*)?"
    rf"([^<{JS_SPACE}][^{JS_SPACE}]*|<{JS_DOT}*?>)"
    r"""(?:(?: +(?:\n[ \t]*)?| *\n[ \t]*)((?:"(?:\\"?|[^"\\])*"|'[^'\n]*(?:\n[^'\n]+)*\n?'|\([^()]*\))))? *(?:\n+|\Z)"""
)
LIST = re.compile(rf"( {{0,3}}{BULLET})([ \t][^\n]+?)?(?:\n|\Z)")
HTML_TAG_NAMES = (
    "address|article|aside|base|basefont|blockquote|body|caption|center|col|colgroup|dd|details|dialog|dir|div|dl|dt|"
    "fieldset|figcaption|figure|footer|form|frame|frameset|h[1-6]|head|header|hr|html|iframe|legend|li|link|main|menu|"
    "menuitem|meta|nav|noframes|ol|optgroup|option|p|param|search|section|summary|table|tbody|td|tfoot|th|thead|title|"
    "tr|track|ul"
)
HTML_ATTRIBUTE = rf""" +[a-zA-Z:_][\w.:-]*(?: *= *"[^"\n]*"| *= *'[^'\n]*'| *= *[^{JS_SPACE}"'=<>`]+)?"""
# marked's HTML block rule. Its first kind, `[\s\S]*?(?:</\1>[^\n]*\n+|\Z)` in marked, ends at the first closing tag on
# a line a line feed ends, or else at the end. Spelled so here, each closing tag on a last line with no line feed would
# be read to that line's end again, so it is spelled by lines, the first closing tag of a line taken atomically: the
# same end, each line read once.
HTML = re.compile(
    r" {0,3}(?:"
    rf"<(script|pre|style|textarea)[{JS_SPACE}>](?:(?:[^\n]*\n)*?(?>[^\n]*?</\1>)[^\n]*\n+|[\s\S]*\Z)"
    r"|<!--(?:-?>|[\s\S]*?(?:-->|\Z))[^\n]*(\n+|\Z)"
    r"|<\?[\s\S]*?(?:\?>\n*|\Z)"
    r"|<![A-Z][\s\S]*?(?:>\n*|\Z)"
    r"|<!\[CDATA\[[\s\S]*?(?:\]\]>\n*|\Z)"
    rf"|</?(?:{HTML_TAG_NAMES})(?: +|\n|/?>)[\s\S]*?(?:(?:\n[ \t]*)+\n|\Z)"
    rf"|<(?!script|pre|style|textarea)(?:[a-z][\w-]*)(?:{HTML_ATTRIBUTE})*? */?>(?=[ \t]*(?:\n|\Z))"
    r"[\s\S]*?(?:(?:\n[ \t]*)+\n|\Z)"
    rf"|</(?!script|pre|style|textarea)[a-z][\w-]*[{JS_SPACE}]*>(?=[ \t]*(?:\n|\Z))[\s\S]*?(?:(?:\n[ \t]*)+\n|\Z)"
    r")",
    re.IGNORECASE | re.ASCII,
)
PARAGRAPH = re.compile(
    r"[^\n]+(?:\n(?!"
    rf"{HR_BODY}"
    rf"| {{0,3}}#{{1,6}}(?:[{JS_SPACE}]|\Z)"
    r"| {0,3}>"
    r"| {0,3}(?:`{3,}(?=[^`\n]*\n)|~{3,})[^\n]*\n"
    r"| {0,3}(?:[*+-]|1[.)]) "
    rf"|</?(?:{HTML_TAG_NAMES})(?: +|\n|/?>)|<(?:script|pre|style|textarea|!--)"
    r"| +\n)[^\n]+)*"
)
# Only whether a blockquote starts matters, since its tokenizer is not ported (rules.ts:139-141).
BLOCKQUOTE_START = re.compile(r" {0,3}>")

# rules.ts:19-72, the helpers of the tokenizers.
CARRIAGE_RETURN = re.compile(r"\r\n|\r")
CODE_REMOVE_INDENT = re.compile(r"(?:\A|(?<=[\n\r\u2028\u2029]))(?: {1,4}| {0,3}\t)")
LEADING_TABS = re.compile(r"\A\t+")
BLANK_LINE = re.compile(r"[ \t]*\Z")
JS_SPACE_RUN = re.compile(rf"[{JS_SPACE}]+")
# A list item's line breaks: how far in each break may stand, from no column to three (rules.ts:66-70).
NEXT_BULLET = tuple(re.compile(rf" {{0,{n}}}{BULLET}(?:[ \t][^\n]*)?(?:\n|\Z)") for n in range(4))
ITEM_HR = tuple(re.compile(rf" {{0,{n}}}(?:(?:- *){{3,}}|(?:_ *){{3,}}|(?:\* *){{3,}})(?:\n+|\Z)") for n in range(4))
ITEM_FENCES = tuple(re.compile(rf" {{0,{n}}}(?:```|~~~)") for n in range(4))
ITEM_HEADING = tuple(re.compile(rf" {{0,{n}}}#") for n in range(4))
ITEM_HTML = tuple(re.compile(rf" {{0,{n}}}<(?:[a-z]{JS_DOT}*>|!--)", re.IGNORECASE | re.ASCII) for n in range(4))


class Unread(Exception):
    """Lexing stopped before the end: over its budget, past MAX_NESTING, or at a form marked's lexer refuses."""


class _Blockquote(Exception):
    """marked would start a blockquote here."""


@dataclass(eq=False)
class Inline:
    """One entry of marked's inline queue: the source a block token's inline tokens are lexed from."""

    src: str


@dataclass(eq=False)
class Token:
    """A block token, with what the import walker reads: its type, raw and text, the inline source it queued, and a
    list's items."""

    type: str
    raw: str
    text: str = ""
    inline: Inline | None = None
    items: list[Item] = field(default_factory=list)


@dataclass(eq=False)
class Item:
    """A list item: its raw, its text, and the block tokens its text lexes to."""

    raw: str
    text: str
    tokens: list[Token] = field(default_factory=list)


@dataclass
class Lexed:
    """What marked lexes, its line breaks normalized; its top-level block tokens; the reference link labels its
    definitions define; and where the top-level block marked would start a blockquote in starts, or None. `consumed`
    gives each top-level step, its kind and the span of `src` it took, in order."""

    src: str
    tokens: list[Token]
    labels: set[str]
    quote_at: int | None
    consumed: list[tuple[str, int, int]]


def js_trim(text: str) -> str:
    """JavaScript's trim(): `text` without its leading and trailing JavaScript whitespace."""
    return text.strip(JS_SPACE_CHARACTERS)


def js_slice(text: str, start: int) -> str:
    """JavaScript's slice(start): `text` from its `start`th UTF-16 unit, each character beyond U+FFFF counted as two.
    A slice that falls between a pair's two units starts with the pair's low surrogate, as JavaScript's does."""
    units = 0
    for index, character in enumerate(text):
        if units >= start:
            return text[index:]
        if ord(character) > 0xFFFF:
            if units + 1 == start:
                return chr(0xDC00 + ((ord(character) - 0x10000) & 0x3FF)) + text[index + 1 :]
            units += 2
        else:
            units += 1
    return ""


def lex(text: str, spend: Callable[[int], None]) -> Lexed:
    """marked's block lexing of `text` (`Lexer.lex`, Lexer.ts:84-99), each carriage return or CRLF read as a line feed
    first, up to where it would start a blockquote. `spend` is charged the work: each source a block lexing starts on,
    each line a list item's loop reads, and each token's raw; it raises to stop the lexing."""
    src = CARRIAGE_RETURN.sub("\n", text)
    lexer = _BlockLexer(spend)
    tokens: list[Token] = []
    try:
        lexer.block_tokens(src, tokens, top_level=True)
    except _Blockquote:
        return Lexed(src, tokens, lexer.labels, lexer.top_at, lexer.consumed)
    return Lexed(src, tokens, lexer.labels, None, lexer.consumed)


class _BlockLexer:
    """One lexing's state: marked's `state.top`, its reference links, its inline queue, and the nesting depth."""

    def __init__(self, spend: Callable[[int], None]) -> None:
        self.spend = spend
        self.top = True
        self.labels: set[str] = set()
        self.queue: list[Inline] = []
        self.depth = 0
        self.top_at = 0
        self.consumed: list[tuple[str, int, int]] = []
        # Where the last setext heading scan that found none started and stopped, in which source.
        self.no_heading: tuple[str, int, int] = ("", 0, -1)

    def inline(self, src: str) -> Inline:
        """Lexer.ts:288-291: queue `src` for inline lexing."""
        entry = Inline(src)
        self.queue.append(entry)
        return entry

    def block_tokens(self, src: str, tokens: list[Token], *, top_level: bool = False) -> list[Token]:
        """Lexer.ts:107-286, the block lexing of `src` into `tokens`, GitHub's extensions off and no extension."""
        self.depth += 1
        if self.depth > MAX_NESTING:
            raise Unread
        self.spend(len(src))
        position = 0
        while position < len(src):
            if top_level:
                self.top_at = position
            kind, end = self._next_token(src, position, tokens)
            self.spend(end - position)
            if top_level:
                self.consumed.append((kind, position, end))
            position = end
        self.top = True
        self.depth -= 1
        return tokens

    def _next_token(self, src: str, position: int, tokens: list[Token]) -> tuple[str, int]:
        """Lexer.ts:132-284: the token at `position`, tried in marked's order, added to `tokens` or merged into the last
        one; its kind and where it ends."""
        last = tokens[-1] if tokens else None
        for kind in BLOCK_KINDS:
            token = self._tokenize(kind, src, position)
            if token is not None:
                self._add(kind, token, last, tokens)
                return kind, position + len(token.raw)
        # Lexer.ts:274-282: marked throws "Infinite loop on byte".
        raise Unread

    def _tokenize(self, kind: str, src: str, position: int) -> Token | None:
        """The token of `kind` at `position`, or None."""
        match kind:
            case "space":
                return self._space(src, position)
            case "code":
                return self._code(src, position)
            case "fences":
                return self._fences(src, position)
            case "heading":
                return self._heading(src, position)
            case "hr":
                return self._hr(src, position)
            case "blockquote":
                return self._blockquote(src, position)
            case "list":
                return self._list(src, position)
            case "html":
                return self._html(src, position)
            case "def":
                return self._def(src, position)
            case "lheading":
                return self._lheading(src, position)
            case "paragraph":
                return self._paragraph(src, position)
            case _:
                return self._text(src, position)

    def _add(self, kind: str, token: Token, last: Token | None, tokens: list[Token]) -> None:
        """Lexer.ts:132-270: a token added to `tokens`, or merged into the last one as marked merges it."""
        if kind == "space" and len(token.raw) == 1 and last is not None:
            last.raw += "\n"
        elif kind == "code" and last is not None and last.type in ("paragraph", "text"):
            last.raw += "\n" + token.raw
            last.text += "\n" + token.text
            self.queue[-1].src = last.text
        elif kind == "def":
            if last is not None and last.type in ("paragraph", "text"):
                last.raw += "\n" + token.raw
                last.text += "\n" + token.raw
                self.queue[-1].src = last.text
            else:
                self.labels.add(token.text)
        elif kind == "text" and last is not None and last.type == "text":
            last.raw += "\n" + token.raw
            last.text += "\n" + token.text
            self.queue.pop()
            self.queue[-1].src = last.text
        else:
            tokens.append(token)

    def _space(self, src: str, position: int) -> Token | None:
        """Tokenizer.ts:79-87."""
        cap = NEWLINE.match(src, position)
        if cap and cap.end() > position:
            return Token("space", cap.group())
        return None

    def _code(self, src: str, position: int) -> Token | None:
        """Tokenizer.ts:89-102: an indented code block, its text without the indentation or the line breaks after it."""
        cap = BLOCK_CODE.match(src, position)
        if not cap:
            return None
        return Token("code", cap.group(), CODE_REMOVE_INDENT.sub("", cap.group()).rstrip("\n"))

    def _fences(self, src: str, position: int) -> Token | None:
        """Tokenizer.ts:104-117: a fenced code block, whose text the walker skips."""
        cap = FENCES.match(src, position)
        return Token("code", cap.group()) if cap else None

    def _heading(self, src: str, position: int) -> Token | None:
        """Tokenizer.ts:119-143: an ATX heading, its text without a closing run of #."""
        cap = HEADING.match(src, position)
        if not cap:
            return None
        text = js_trim(cap.group(2))
        if text.endswith("#"):
            trimmed = text.rstrip("#")
            if not trimmed or trimmed.endswith(" "):
                text = js_trim(trimmed)
        return Token("heading", cap.group(), text, self.inline(text))

    def _hr(self, src: str, position: int) -> Token | None:
        """Tokenizer.ts:145-153: a thematic break, the line breaks after it left out of its raw."""
        cap = HR.match(src, position)
        return Token("hr", cap.group().rstrip("\n")) if cap else None

    def _blockquote(self, src: str, position: int) -> Token | None:
        """Tokenizer.ts:155-237, not ported: where marked would start a blockquote, lexing stops."""
        if BLOCKQUOTE_START.match(src, position):
            raise _Blockquote
        return None

    def _html(self, src: str, position: int) -> Token | None:
        """Tokenizer.ts:446-458: an HTML block."""
        cap = HTML.match(src, position)
        return Token("html", cap.group(), cap.group()) if cap else None

    def _def(self, src: str, position: int) -> Token | None:
        """Tokenizer.ts:460-474: a reference link definition, its text the label marked keys it by."""
        cap = DEF.match(src, position)
        if not cap:
            return None
        return Token("def", cap.group(), JS_SPACE_RUN.sub(" ", cap.group(1).lower()))

    def _lheading(self, src: str, position: int) -> Token | None:
        """Tokenizer.ts:539-550, rules.ts:81-88: a setext heading. marked's rule takes the text lazily, one character
        or one line break at a time, up to the first line break an underline follows, through no line break before a
        blank line or a line a block may start at, and no other line terminator. That is read line by line here, and a
        scan that finds none is remembered, so the lines of a list item's text, each tried in turn, are read once."""
        if LHEADING_BLOCK_START.match(src, position):
            return None
        source, start, stop = self.no_heading
        if source is src and start <= position < stop:
            return None
        at = position
        while True:
            terminator = LINE_TERMINATOR.search(src, at)
            if terminator is None or terminator.group() != "\n":
                self.no_heading = (src, position, len(src) if terminator is None else terminator.start())
                return None
            line_break = terminator.start()
            if line_break > position:
                underline = LHEADING_UNDERLINE.match(src, line_break)
                if underline:
                    text = src[position:line_break]
                    return Token("heading", src[position : underline.end()], text, self.inline(text))
            if LHEADING_BLANK.match(src, line_break + 1) or LHEADING_BLOCK_START.match(src, line_break + 1):
                self.no_heading = (src, position, line_break)
                return None
            at = line_break + 1

    def _paragraph(self, src: str, position: int) -> Token | None:
        """Tokenizer.ts:552-565, only at the top level of what is lexed (Lexer.ts:245)."""
        if not self.top:
            return None
        cap = PARAGRAPH.match(src, position)
        if not cap:
            return None
        return Token("paragraph", cap.group(), cap.group(), self.inline(cap.group()))

    def _text(self, src: str, position: int) -> Token | None:
        """Tokenizer.ts:567-578."""
        cap = BLOCK_TEXT.match(src, position)
        if not cap:
            return None
        return Token("text", cap.group(), cap.group(), self.inline(cap.group()))

    def _list(self, src: str, position: int) -> Token | None:
        """Tokenizer.ts:239-262 and 407-417: a list, its items read one by one (`_list_item`), the last one's trailing
        whitespace left out, and each item's text lexed again as blocks, not at the top level."""
        cap = LIST.match(src, position)
        if not cap:
            return None
        bullet = js_trim(cap.group(1))
        ordered = len(bullet) > 1
        bullet_rule = rf"[0-9]{{1,9}}{re.escape(bullet[-1])}" if ordered else re.escape(bullet)
        item_rule = re.compile(rf"( {{0,3}}{bullet_rule})((?:[\t ][^\n]*)?(?:\n|\Z))")
        items: list[Item] = []
        at = position
        while at < len(src):
            item = self._list_item(src, at, item_rule)
            if item is None:
                break
            items.append(item)
            at += len(item.raw)
        if not items:
            raise Unread
        items[-1].raw = items[-1].raw.rstrip(JS_SPACE_CHARACTERS)
        items[-1].text = items[-1].text.rstrip(JS_SPACE_CHARACTERS)
        raw = "".join(item.raw for item in items).rstrip(JS_SPACE_CHARACTERS)
        for item in items:
            self.top = False
            item.tokens = self.block_tokens(item.text, [])
        return Token("list", raw, items=items)

    def _list_item(self, src: str, position: int, item_rule: re.Pattern[str]) -> Item | None:
        """Tokenizer.ts:264-302 and 383-405: the item at `position`, or None where the list ends: its first line, its
        indent, and, unless it starts with two blank lines, the lines it continues to (`_item_lines`)."""
        cap = item_rule.match(src, position)
        if not cap or HR.match(src, position):
            return None
        at = cap.end()
        line = LEADING_TABS.sub(lambda tabs: " " * (3 * len(tabs.group())), cap.group(2).split("\n", 1)[0], count=1)
        next_end = src.find("\n", at)
        next_line = src[at : len(src) if next_end == -1 else next_end]
        blank = not js_trim(line)
        contents = ""
        if blank:
            indent = len(cap.group(1)) + 1
        else:
            indent = _search_non_space(cap.group(2))
            indent = 1 if indent > 4 else indent
            contents = line[indent:]
            indent += len(cap.group(1))
        if blank and BLANK_LINE.match(next_line):
            end = at + len(next_line) + 1
            self.spend(len(next_line) + 1)
            return Item(src[position:end], contents)
        end, contents = self._item_lines(src, at, indent, line, contents, blank=blank)
        return Item(src[position:end], contents)

    def _item_lines(
        self, src: str, position: int, indent: int, line: str, contents: str, *, blank: bool
    ) -> tuple[int, str]:
        """Tokenizer.ts:304-381: the lines after an item's first that it holds, each without `indent` columns where it
        has them, up to one that ends it (`_ends_item`), or a less indented one that does not continue a paragraph
        (`_lazy_stop`); where they end, and the item's text."""
        limit = min(3, indent - 1)
        parts = [contents]
        at = position
        while at < len(src):
            line_end = src.find("\n", at)
            raw_line = src[at : len(src) if line_end == -1 else line_end]
            self.spend(len(raw_line) + 1)
            without_tabs = raw_line.replace("\t", "    ")
            if _ends_item(raw_line, limit):
                break
            if _search_non_space(without_tabs) >= indent or not js_trim(raw_line):
                parts.append("\n" + without_tabs[indent:])
            elif blank or _lazy_stop(line, limit):
                break
            else:
                parts.append("\n" + raw_line)
            if not blank and not js_trim(raw_line):
                blank = True
            at += len(raw_line) + 1
            line = js_slice(without_tabs, indent)
        return min(at, len(src) + 1), "".join(parts)


def _search_non_space(text: str) -> int:
    """JavaScript's search(/[^ ]/): where the first character other than a space stands, or -1."""
    stripped = len(text) - len(text.lstrip(" "))
    return stripped if stripped < len(text) else -1


def _ends_item(line: str, limit: int) -> bool:
    """Tokenizer.ts:318-343: whether a line ends the list item before it, by opening a fence, a heading, an HTML block,
    another item, or a thematic break at most `limit` columns in."""
    return bool(
        ITEM_FENCES[limit].match(line)
        or ITEM_HEADING[limit].match(line)
        or ITEM_HTML[limit].match(line)
        or NEXT_BULLET[limit].match(line)
        or ITEM_HR[limit].match(line)
    )


def _lazy_stop(line: str, limit: int) -> bool:
    """Tokenizer.ts:351-366: whether the item's last line read, `line`, is one no less indented line can continue as a
    paragraph: indented code, a fence's opener, a heading, or a thematic break."""
    return bool(
        _search_non_space(line.replace("\t", "    ")) >= 4
        or ITEM_FENCES[limit].match(line)
        or ITEM_HEADING[limit].match(line)
        or ITEM_HR[limit].match(line)
    )
