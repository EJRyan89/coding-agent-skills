"""The shared SKILL.md and agent frontmatter reader (skills/ejryan89-skill-core/scripts/frontmatter.py)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import frontmatter
from frontmatter import FrontmatterError
from text_lines import text_lines

from deployer import render, source

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def parse(block: str) -> frontmatter.Frontmatter:
    return frontmatter.parse(f"---\n{block}\n---\nBody.\n")


def split_lines(lines: list[str]) -> tuple[list[str], int] | None:
    """`frontmatter.split` of lines given as a list, as `document_lines` would split a document into them."""
    return frontmatter.split(frontmatter.DocumentLines(lines))


class HomeTests(unittest.TestCase):
    def test_the_deployer_reads_frontmatter_from_this_checkouts_skill_core(self) -> None:
        # deployer/__init__.py locates ejryan89-skill-core from its own file, never through the configured source path,
        # so the deployer, the tools, and the skills share one module object and one FrontmatterError.
        expected = REPOSITORY_ROOT / "skills" / "ejryan89-skill-core" / "scripts" / "frontmatter.py"
        self.assertEqual(expected, Path(frontmatter.__file__).resolve())
        # render and source import frontmatter and export none, so their own bindings are read through vars.
        self.assertIs(frontmatter, vars(render)["frontmatter"])
        self.assertIs(frontmatter, vars(source)["frontmatter"])
        self.assertFalse((REPOSITORY_ROOT / "deployer" / "frontmatter.py").exists())


class ScalarTests(unittest.TestCase):
    def test_plain_and_quoted_scalars(self) -> None:
        cases = {
            "key: Run the report.": "Run the report.",
            "key: Bash(git status:*), Read  # trailing comment": "Bash(git status:*), Read",
            "key: a#b": "a#b",
            'key: "Say \\"hi\\" — \\u00e9\\tthen\\\\stop"': 'Say "hi" — é\tthen\\stop',
            'key: "with # inside"  # comment': "with # inside",
            # A literal tab, which YAML allows inside double quotes and JSON only as an escape.
            'key: "a\tb"': "a\tb",
            "key: 'It''s single'": "It's single",
            "key: true": "true",
            "key:": None,
            "key:   # only a comment": None,
            'key: ""': "",
        }
        for block, expected in cases.items():
            with self.subTest(block=block):
                self.assertEqual(expected, parse(block).value("key"))

    def test_scalars_continued_on_indented_lines_are_folded(self) -> None:
        cases = {
            "key: first line\n  second line\n\n  new paragraph": "first line second line\nnew paragraph",
            'key: "quoted across\n  two lines"': "quoted across two lines",
            "key: 'single across\n  two lines'": "single across two lines",
            "key:\n  starts on the next line": "starts on the next line",
        }
        for block, expected in cases.items():
            with self.subTest(block=block):
                self.assertEqual(expected, parse(block).value("key"))

    def test_block_scalars_and_chomping(self) -> None:
        body = "  first\n  second\n\n  third\n\n"
        cases = {
            f"key: >-\n{body}": "first second\nthird",
            f"key: >\n{body}": "first second\nthird\n",
            # Keep chomping keeps the empty line after "third" and the one parse() adds before the closing delimiter.
            f"key: >+\n{body}": "first second\nthird\n\n\n",
            f"key: |-\n{body}": "first\nsecond\n\nthird",
            f"key: |\n{body}": "first\nsecond\n\nthird\n",
            "key: |\n    deeper\n      more\n": "deeper\n  more\n",
            "key: >- # comment\n  folded": "folded",
            "key: >-": "",
        }
        for block, expected in cases.items():
            with self.subTest(block=block):
                self.assertEqual(expected, parse(block).value("key"))

    def test_a_folded_block_scalars_lines_keep_their_trailing_blanks_as_yaml_reads_them(self) -> None:
        # Each expected value is Ruby's YAML (Psych): a folded line's trailing spaces and tabs are its content, kept
        # before the space a folded line break becomes, while a plain or quoted scalar's continuation drops them.
        cases = {
            "key: >\n  a  \n  b": "a   b\n",
            "key: >\n  a\t\n  b": "a\t b\n",
            "key: >\n  a  \n\n  b": "a  \nb\n",
            "key: >-\n  a  ": "a  ",
            "key: >+\n  a \n": "a \n\n",
            "key: |\n  a  \n  b": "a  \nb\n",
            "key: a  \n  b": "a b",
            'key: "a  \n  b"': "a b",
        }
        for block, expected in cases.items():
            with self.subTest(block=block):
                self.assertEqual(expected, parse(block).value("key"))

    def test_a_folded_block_scalars_leading_empty_lines_are_each_a_newline_as_yaml_reads_them(self) -> None:
        # Each expected value is Ruby's YAML (Psych): an empty line before a folded scalar's first text is a newline,
        # as it is in a literal one, and only a line break between two lines of text becomes a space.
        cases = {
            "key: >\n\n  a\n": "\na\n",
            "key: >-\n\n  a\n": "\na",
            "key: >+\n\n\n  a\n  b": "\n\na b\n",
            "key: >\n\n\n  a\n\n  b\n": "\n\na\nb\n",
            "key: >\n  \n  a\n": "\na\n",
            "key: >\n\n  a  \n  b\n": "\na   b\n",
            "key: |\n\n  a\n": "\na\n",
        }
        for block, expected in cases.items():
            with self.subTest(block=block):
                self.assertEqual(expected, parse(block).value("key"))


class SequenceTests(unittest.TestCase):
    def test_flow_and_block_sequences(self) -> None:
        cases = {
            'key: ["Bash", "Read"]': ["Bash", "Read"],
            "key: [Bash, 'Read', \"Grep\", ]": ["Bash", "Read", "Grep"],
            "key: []": [],
            "key: [Bash(git status:*)]  # comment": ["Bash(git status:*)"],
            "key:\n  - Grep\n  - 'mcp__srv__find'\n  - \"Read\"": ["Grep", "mcp__srv__find", "Read"],
            "key:\n- zero indent\n- items": ["zero indent", "items"],
        }
        for block, expected in cases.items():
            with self.subTest(block=block):
                self.assertEqual(expected, parse(block).value("key"))

    def test_only_a_true_disable_model_invocation_makes_a_skill_user_only(self) -> None:
        cases = {"true": True, "True": True, '"TRUE"': True, "false": False, "yes": False, "": False}
        for value, expected in cases.items():
            with self.subTest(value=value):
                document = frontmatter.parse(f"---\nname: a\ndisable-model-invocation: {value}\n---\n")
                self.assertIs(expected, document.user_only())
        self.assertFalse(frontmatter.parse("---\nname: a\n---\n").user_only())
        with self.assertRaisesRegex(FrontmatterError, "must be a single value"):
            frontmatter.parse("---\ndisable-model-invocation: [true]\n---\n").user_only()

    def test_a_user_only_value_from_another_reader_is_read_alike(self) -> None:
        cases: dict[object, bool] = {" TRUE ": True, "true": True, "yes": False, "": False, None: False}
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertIs(expected, frontmatter.user_only_value(value))
        self.assertFalse(frontmatter.user_only_value(["true"]))
        self.assertEqual("disable-model-invocation", frontmatter.USER_ONLY_KEY)

    # Each way a key's value is written, with the text `value` gives, and whether YAML reads it as null: the core
    # schema's spellings (https://yaml.org/spec/1.2.2/, "10.3.2. Tag Resolution"), and only where nothing quotes them.
    NULL_FORMS = (
        ("key: null", "null", True),
        ("key: Null", "Null", True),
        ("key: NULL", "NULL", True),
        ("key: ~", "~", True),
        ("key: null  # every tool", "null", True),
        ("key: ~\t# every tool", "~", True),
        ("key:\n  null", "null", True),
        ("key: # every tool\n\n  # and more\n  ~ # yes", "~", True),
        ("key: null\n\n# a comment", "null", True),
        ('key: "null"', "null", False),
        ("key: '~'", "~", False),
        ("key:\n  'null'", "null", False),
        ("key: |-\n  null", "null", False),
        ("key: >-\n  ~", "~", False),
        ("key: null\n  ~", "null ~", False),
        ("key: nULL", "nULL", False),
        ("key: nullable", "nullable", False),
        ("key: null#", "null#", False),
        ("key: ~/notes", "~/notes", False),
        ("key: none", "none", False),
        ("key: ''", "", False),
    )

    def test_a_null_is_told_from_the_same_text_quoted(self) -> None:
        for block, text, null in self.NULL_FORMS:
            with self.subTest(block=block):
                document = parse(block)
                self.assertEqual(text, document.value("key"), "`value` gives the text as written")
                self.assertEqual(None if null else text, document.value_unless_null("key"))
                self.assertEqual(None if null else text, document.string_unless_null("key"))

    def test_a_key_that_is_no_null_reads_as_value_and_string_read_it(self) -> None:
        document = parse("empty:\nlist: [null, 'a']\ntwice: ~\ntwice: ~\nnested:\n  a: b")
        self.assertIsNone(document.value_unless_null("absent"))
        self.assertIsNone(document.value_unless_null("empty"))
        self.assertIsNone(document.string_unless_null("absent"))
        self.assertEqual(["null", "a"], document.value_unless_null("list"))
        for read in (document.value_unless_null, document.string_unless_null):
            with self.assertRaisesRegex(FrontmatterError, "twice appears more than once"):
                read("twice")
            with self.assertRaisesRegex(FrontmatterError, "nested: a nested mapping is not supported"):
                read("nested")
        with self.assertRaisesRegex(FrontmatterError, "list must be a single value"):
            document.string_unless_null("list")

    def test_one_written_line_is_judged_without_its_comment(self) -> None:
        cases = {
            "~": True,
            "\t null \t": True,
            "~ # none": True,
            "null\t# x": True,
            " NULL  # a # b": True,
            "null#": False,
            "~#x": False,
            "# null": False,
            "'null'": False,
            '"~" # c': False,
            "null x": False,
            "": False,
        }
        for written, expected in cases.items():
            with self.subTest(written=written):
                self.assertIs(expected, frontmatter.is_null(written))

    def test_string_refuses_a_sequence(self) -> None:
        with self.assertRaisesRegex(FrontmatterError, "key must be a single value"):
            parse("key: [a]").string("key")


class RefusalTests(unittest.TestCase):
    def test_unsupported_forms_are_refused_when_read(self) -> None:
        cases = {
            "key:\n  nested: value": "nested mapping",
            "key:\n  - matcher: x": "one-line scalar",
            "key:\n  - a\n    - b": "indented alike",
            "key:\n  - a\n  other": "nested mapping",
            "key: {a: b}": "flow mapping",
            "key: &anchor value": "anchor",
            "key: *alias": "alias",
            "key: !tag value": "tag",
            "key: |2\n    text": "indentation indicator",
            "key: >\n  text\n    more indented": "more-indented",
            "key: |\n    text\n  less": "less indented",
            'key: "unterminated': "not closed",
            "key: 'unterminated": "not closed",
            'key: "\\x41"': "escape",
            "key: [a, b": "not closed",
            "key: [a, [b]]": "not a scalar",
            "key: [a]\n  more": "one line",
        }
        for block, message in cases.items():
            with self.subTest(block=block), self.assertRaisesRegex(FrontmatterError, f"^key: .*{message}"):
                parse(block).value("key")

    def test_values_yaml_reads_otherwise_or_not_at_all_are_refused_when_read(self) -> None:
        # Each is a block a runtime's YAML parser refuses or reads as something other than the reader's string.
        cases = {
            "key: run it: now": "holding ': ' or ending in ':'",
            "key: foo:": "holding ': ' or ending in ':'",
            "key: foo:\tbar": "holding ': ' or ending in ':'",
            "key: foo\n  bar: baz": "holding ': ' or ending in ':'",
            "key: foo:\n  bar": "holding ': ' or ending in ':'",
            "key: - x": "starting with '-' and a space",
            "key: -": "starting with '-' and a space",
            "key: ? x": "starting with '\\?' and a space",
            "key: : x": "starting with ':' and a space",
            "key:\n  ? x": "starting with '\\?' and a space",
            "key: ,x": "starting with ',', a flow indicator",
            "key: ]x": "starting with '\\]', a flow indicator",
            "key: }x": "starting with '}', a flow indicator",
            "key:\n  [a, b]": "flow sequence that does not start on its key's line",
            "key:\n  |\n  text": "block scalar that does not start on its key's line",
            "key:\n  - a b: c": "holding ': ' or ending in ':'",
            "key: [a: b]": "holding ': ' or ending in ':'",
            "key: [a:]": "holding ': ' or ending in ':'",
            "key: [- a]": "starting with '-' and a space",
            "key:\n  - a\n  \t- b": "indented with a tab",
            "key: |\n  one\n# two\n  three": "comment at column 0 ends a block scalar",
            "key: >-\n  one\n# two\n  three": "comment at column 0 ends a block scalar",
            "key: foo\n# note\n  bar": "comment at column 0 ends the value",
            "key: 'foo\n# note\n  bar'": "comment at column 0 ends the value",
            "key: foo\n  # note\n  bar": "comment ends a plain value",
            "key: foo # note\n  bar": "comment ends a plain value",
        }
        for block, message in cases.items():
            with self.subTest(block=block), self.assertRaisesRegex(FrontmatterError, f"^key: .*{message}"):
                parse(block).value("key")

    def test_yaml_values_near_the_refused_ones_are_still_read(self) -> None:
        cases = {
            "key: a:b": "a:b",
            "key: http://example.com/x": "http://example.com/x",
            "key: Bash(git status:*)": "Bash(git status:*)",
            "key: a - b ? c": "a - b ? c",
            "key: -1": "-1",
            "key: -x": "-x",
            "key: ?x": "?x",
            "key: :x": ":x",
            "key: foo # see: bar": "foo",
            "key: 'run it: now'": "run it: now",
            'key: "- x"': "- x",
            "key: [a:b, 'c: d']": ["a:b", "c: d"],
            "key:\n  - 'a: b'\n  - a:b": ["a: b", "a:b"],
            "key:\n# before the value\n  value": "value",
            "key:\n  # before the value\n  value": "value",
            "key:\n  # before the value\n  'quoted'": "quoted",
            "key:\n  - a\n# between items\n  - b\n  # and again\n  - c": ["a", "b", "c"],
            "key: |\n  one\n  # indented, so text\n  three": "one\n# indented, so text\nthree\n",
            "key: |+\n  one\n\n# after the block": "one\n\n",
            "key: plain\n  # a last comment": "plain",
            "key: |\n  \tcode after the indentation": "\tcode after the indentation\n",
        }
        for block, expected in cases.items():
            with self.subTest(block=block):
                self.assertEqual(expected, parse(block).value("key"))

    def test_a_hash_after_a_blank_yaml_reads_as_text_is_refused_rather_than_read_as_a_comment(self) -> None:
        # YAML's blanks before a comment are a space and a tab. U+0085, U+00A0, U+2003, and U+3000 are text to it, so a
        # line whose `#` follows one starts or goes on with a value, where str.strip would make it a comment.
        for blank in ("\u0085", "\u00a0", "\u2003", "\u3000"):
            for block in (
                f"key:\n  {blank}# Use it when asked.",
                f"key:\n  - a\n  {blank}# between\n  - b",
                f"key: {blank}# x",
                f"key: foo\n  {blank}# x",
            ):
                with (
                    self.subTest(block=block),
                    self.assertRaisesRegex(
                        FrontmatterError,
                        "^key: a `#` after a blank YAML reads as text, not a comment, is not supported$",
                    ),
                ):
                    parse(block).value("key")
        # The nearest forms each reader reads: a `#` after spaces and a tab, and one inside a value's text.
        cases = {
            "key:\n  \t# Use it when asked.\n  value": "value",
            "key:\n  - a\n  \t# between\n  - b": ["a", "b"],
            "key: foo\n   # x": "foo",
            "key: foo\u00a0# x": "foo\u00a0# x",
            # A letter before `#` is no blank, so the line is the value's text.
            "key:\n  X# x\n  value": "X# x value",
        }
        for block, expected in cases.items():
            with self.subTest(block=block):
                self.assertEqual(expected, parse(block).value("key"))

    def test_a_blank_yaml_reads_as_text_is_never_taken_for_indentation_or_an_indicator(self) -> None:
        # YAML's blanks are a space and a tab; U+00A0 and the other Unicode spaces are text to it, so a value that
        # starts with one is a plain scalar starting with that text, never a sequence item, a nested key, a quoted
        # scalar, or a flow sequence. The reader refuses such a value rather than read where str.strip would lead it.
        for blank in ("\u0085", "\u00a0", "\u2003", "\u2028", "\u3000"):
            for block in (
                f"key:\n  {blank}- a",
                f"key:\n  - {blank}a",
                f"key:\n  {blank}name: v",
                f"key:\n  {blank}\n  value",
                f"key: {blank}value",
                f'key: {blank}"quoted"',
                f"key: {blank}[a]",
                f"key: [{blank}a]",
                f"key: [a, {blank}]",
            ):
                with (
                    self.subTest(block=block),
                    self.assertRaisesRegex(
                        FrontmatterError,
                        f"^key: a plain value starting with U\\+{ord(blank):04X}, a blank YAML reads as text, is not "
                        "supported$",
                    ),
                ):
                    parse(block).value("key")
            # Beside a sequence's items, such a line is a value of another form.
            with self.assertRaisesRegex(FrontmatterError, "^key: a nested mapping is not supported$"):
                parse(f"key:\n  {blank}- a\n  - b").value("key")
            # Inside a value such a blank is the value's text, which folding keeps, as YAML reads it.
            cases: dict[str, frontmatter.Value] = {
                f"key: a\n  {blank} b": f"a {blank} b",
                f"key: a\n  {blank}": f"a {blank}",
                f"key: a{blank}": f"a{blank}",
                f"key: a{blank} # comment": f"a{blank}",
                f'key: "a\n  {blank}b"': f"a {blank}b",
                f"key:\n  - a{blank}": [f"a{blank}"],
                f"key: [a{blank}, b]": [f"a{blank}", "b"],
                f"key: |\n  a\n  {blank}\n": f"a\n{blank}\n",
                f"key: >\n  a\n  {blank}b\n": f"a {blank}b\n",
            }
            for block, expected in cases.items():
                with self.subTest(block=block):
                    self.assertEqual(expected, parse(block).value("key"))

    def test_a_line_of_a_blank_yaml_reads_as_text_after_a_comment_that_ends_a_value_belongs_to_no_key(self) -> None:
        # Such a line is text YAML reads, not a blank line, so after the comment that ends a value it is a line of
        # no key, as any other text there is: each reader of the lines after that comment refuses it.
        for blank in ("\u0085", "\u00a0", "\u2003", "\u2028", "\u3000"):
            for block, message in (
                (
                    f"key: |\n  one\n# note\n  {blank}",
                    "^key: a comment at column 0 ends a block scalar, so the lines after it belong to no key$",
                ),
                (
                    f"key: foo\n# note\n  {blank}",
                    "^key: a comment at column 0 ends the value, so the lines after it belong to no key$",
                ),
                (
                    f"key: foo # note\n  {blank}",
                    "^key: a comment ends a plain value, so the lines after it belong to no key$",
                ),
            ):
                with self.subTest(block=block), self.assertRaisesRegex(FrontmatterError, message):
                    parse(block).value("key")

    def test_a_line_of_a_blank_yaml_reads_as_text_is_text_wherever_a_blank_line_would_be_skipped(self) -> None:
        # Each place that skips a blank line keeps such a line, as Psych reads it: as the first line of a literal
        # block, which sets its indentation; before the first key, where it is text of no key; after a block
        # sequence's items, where it is no item; and after a quoted flow item, where it is no separator.
        for blank in ("\u00a0", "\u3000"):
            with self.subTest(blank=blank):
                self.assertEqual(f"{blank}\n a\n", parse(f"key: |\n {blank}\n  a\n").value("key"))
            for block, message in (
                (f" {blank}\nkey: a", "^frontmatter line 1 belongs to no key$"),
                (f"key:\n  - a\n  {blank}", "^key: a nested mapping is not supported$"),
                (f'key: ["a"{blank}]', "^key: a flow sequence item is not a scalar$"),
            ):
                with self.subTest(block=block), self.assertRaisesRegex(FrontmatterError, message):
                    parse(block).value("key")

    def test_an_indicator_before_any_unicode_whitespace_is_refused_as_before_an_end(self) -> None:
        # A value's trailing U+0085 or U+00A0 is no longer stripped, so an indicator before one is refused by what
        # follows it: YAML reads U+0085, U+2028, and U+2029 as line breaks, ending the value at the indicator, and the
        # reader refuses an indicator before U+00A0 or another space too rather than accept what it refused before.
        starts = "^key: a plain value starting with '\\{}' and a space is not a scalar; quote it$"
        mapping = "^key: a plain value holding ': ' or ending in ':' is a mapping; quote it$"
        for block, message in (
            ("key: -\u0085", starts.format("-")),
            ("key: x:\u0085", mapping),
            ("key: ?\u2028", starts.format("?")),
            ("key: :\u2028", starts.format(":")),
            ("key: [b:\u00a0]", mapping),
            ("key: [a, :\u00a0]", starts.format(":")),
            ("key: [x:\u00a0, b]", mapping),
            ("key: [?\u00a0]", starts.format("?")),
            ("key:\n  - ?\u00a0", starts.format("?")),
            ("key:\n  :\u3000", starts.format(":")),
            ("key: a\n  b c:\u2029", mapping),
            ("key: a:\u00a0b", mapping),
            ("key:\n  -\u2003", starts.format("-")),
        ):
            with self.subTest(block=block), self.assertRaisesRegex(FrontmatterError, message):
                parse(block).value("key")

    def test_a_line_of_a_blank_yaml_reads_as_text_is_no_blank_line(self) -> None:
        # At column 0 such a line is a value of no key, which YAML refuses; after a tab, a tab-indented one.
        for blank in ("\u00a0", "\u3000"):
            for block, message in (
                (f"name: a\n{blank}\nother: b", "^frontmatter line 2 is not a 'key: value' line$"),
                (f"name: a\n\t{blank}", "^frontmatter line 2 is indented with a tab, which YAML forbids$"),
            ):
                with self.subTest(block=block), self.assertRaisesRegex(FrontmatterError, message):
                    parse(block)

    def test_a_hash_after_a_quoted_scalar_and_a_blank_yaml_reads_as_text_is_refused(self) -> None:
        # After a quoted scalar's closing quote, a line whose `#` follows U+00A0 or U+3000 is text YAML refuses there,
        # where str.strip made it a comment; a `#` inside the quotes is the value's own text, never a comment.
        for blank in ("\u00a0", "\u3000"):
            # A backslash ending a line inside double quotes escapes the line break, so the quote stays open.
            for block in (
                f'key: "a"\n  {blank}# x',
                f"key: 'a'\n  {blank}# x",
                f'key:\n  "a"\n  {blank}# x',
                f'key: "a\\\n  b"\n  {blank}# x',
            ):
                with (
                    self.subTest(block=block),
                    self.assertRaisesRegex(FrontmatterError, "^key: .*a `#` after a blank YAML reads as text"),
                ):
                    parse(block).value("key")
            for block in (f'key: "a\n  {blank}# in"', f"key: 'a\n  {blank}# in'", f'key: "a\\"\n  {blank}# in"'):
                with self.subTest(block=block):
                    self.assertIn("# in", parse(block).string("key") or "")
        # A quote that never closes is refused as before, the reader checking no line of it as a comment.
        with self.assertRaisesRegex(FrontmatterError, "^key: (?!.*a `#` after a blank)"):
            parse('key: "a\n  \u00a0# in').value("key")
        cases = {
            'key: "a"\n  # x': "a",
            "key: 'a'\n  # x": "a",
            "key: 'it''s'\n  \t# x": "it's",
            'key: "a"  # x': "a",
        }
        for block, expected in cases.items():
            with self.subTest(block=block):
                self.assertEqual(expected, parse(block).value("key"))

    def test_a_comment_at_column_0_after_a_value_ends_it_before_the_next_key(self) -> None:
        document = parse("first: |\n  one\n# ends the block\nsecond: two\n# ends the plain value\nthird:\n  - x")
        self.assertEqual(
            ("one\n", "two", ["x"]), (document.value("first"), document.value("second"), document.value("third"))
        )

    def test_unread_keys_are_never_parsed(self) -> None:
        document = parse(
            "name: reviewer\n"
            "tools: Read, Grep\n"
            "hooks:\n"
            "  PreToolUse:\n"
            '    - matcher: "Read|Grep"\n'
            "      hooks:\n"
            "        - type: command\n"
            "          command: 'python -B \"$HOME/x.py\"'"
        )
        self.assertEqual("reviewer", document.string("name"))
        self.assertEqual("Read, Grep", document.string("tools"))
        self.assertEqual(["name", "tools", "hooks"], document.keys())
        with self.assertRaisesRegex(FrontmatterError, "hooks: a nested mapping"):
            document.value("hooks")

    def test_lines_gives_a_keys_text_as_written_for_a_value_it_does_not_read(self) -> None:
        document = parse("name: reviewer\nhooks:\n  PreToolUse:\n    - matcher: Read\n\nmodel: inherit")
        self.assertEqual(["  PreToolUse:", "    - matcher: Read", ""], document.lines("hooks"))
        self.assertEqual([], document.lines("name"))
        self.assertIsNone(document.lines("absent"))
        duplicated = parse("hooks: a\nhooks: b")
        with self.assertRaisesRegex(FrontmatterError, "hooks appears more than once"):
            duplicated.lines("hooks")

    def test_duplicate_keys_are_refused_when_read(self) -> None:
        document = parse("name: a\nname: b\nother: c")
        self.assertEqual("c", document.value("other"))
        with self.assertRaisesRegex(FrontmatterError, "name appears more than once"):
            document.string("name")

    def test_repeats_names_a_key_read_twice_and_no_other(self) -> None:
        # A key written twice, with a blank before its colon on one line too, as the reader takes it; a key written
        # once, a key absent, and a key only an indented line or a sequence item names are not repeats.
        document = parse("model: haiku\nname: a\nmodel : opus\ntools:\n  - model\nhooks:\n  model: x")
        self.assertTrue(document.repeats("model"))
        self.assertEqual(
            [False, False, False, False], [document.repeats(key) for key in ("name", "tools", "hooks", "absent")]
        )
        # Asking reads no value, so a value the reader refuses beside it raises nothing.
        self.assertFalse(parse("model: [haiku]").repeats("model"))

    def test_malformed_structure_is_refused_when_parsed(self) -> None:
        for block, message in (
            ("  indented first line", "line 1 belongs to no key"),
            ("name: a\nnot a key", "line 2 is not a 'key: value' line"),
            ("tools:\n\t- a\n\t- b", "line 2 is indented with a tab"),
            ("name: a\nhooks:\n  Pre:\n\t  - x", "line 4 is indented with a tab"),
            ("name: a\n\tmore", "line 2 is indented with a tab"),
        ):
            with self.subTest(block=block), self.assertRaisesRegex(FrontmatterError, message):
                parse(block)

    def test_comments_and_blank_lines_between_keys_are_ignored(self) -> None:
        document = parse("# leading comment\n\nname: a\n# between\n\ndescription: b")
        self.assertEqual(["name", "description"], document.keys())
        self.assertEqual(("a", "b"), (document.string("name"), document.string("description")))
        self.assertIsNone(document.value("absent"))
        self.assertNotIn("absent", document)


class DocumentTests(unittest.TestCase):
    def test_split_finds_the_body(self) -> None:
        self.assertEqual((["name: a"], 3), split_lines(["---", "name: a", "---", "Body."]))
        self.assertIsNone(split_lines(["Body only."]))
        self.assertIsNone(split_lines([]))
        with self.assertRaisesRegex(FrontmatterError, "not closed"):
            split_lines(["---", "name: a"])

    def test_the_delimiter_is_three_hyphens_and_yaml_whitespace_alone(self) -> None:
        # YAML ends a document marker at a space, a tab, or the line's end; str.rstrip also stripped a vertical tab, a
        # form feed, the file, group, and record separators, U+0085, U+2028, and U+2029, so each passed for one.
        self.assertEqual((["name: a"], 3), split_lines(["--- \t", "name: a", "---\t ", "Body."]))
        self.assertEqual((["name: a"], 3), split_lines(["---\r", "name: a", "---\r", "Body."]))
        self.assertIsNone(split_lines(["---x", "name: a", "---"]))
        for separator in ("\x85", "\u2028", "\u2029"):
            with self.subTest(separator=f"U+{ord(separator):04X}"):
                self.assertIsNone(split_lines([f"---{separator}", "name: a", "---", "Body."]))
                self.assertEqual(
                    (["name: a", f"---{separator}", "more: b"], 5),
                    split_lines(["---", "name: a", f"---{separator}", "more: b", "---", "Body."]),
                )
                with self.assertRaisesRegex(FrontmatterError, "not closed"):
                    split_lines(["---", "name: a", f"--- {separator}", "Body."])

    def test_a_character_yaml_forbids_on_a_delimiter_line_is_refused(self) -> None:
        for character in ("\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x00"):
            for lines, number in (
                ([f"---{character}", "name: a", "---", "Body."], 1),
                (["---", "name: a", f"--- {character}\t", "Body."], 3),
            ):
                with self.subTest(character=f"U+{ord(character):04X}", line=number):
                    with self.assertRaises(FrontmatterError) as raised:
                        split_lines(lines)
                    self.assertEqual(
                        f"frontmatter delimiter on line {number} holds U+{ord(character):04X}, which YAML forbids",
                        str(raised.exception),
                    )
        with self.assertRaisesRegex(FrontmatterError, "line 1 holds U\\+000C"):
            frontmatter.parse("---\x0c\nname: a\n---\nBody.\n")

    def test_a_document_s_text_keeps_every_line_break_as_written(self) -> None:
        # Path.read_text's universal newlines would turn the lone CR into a line feed, so the refusal never fired.
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "With Spaces", "SKILL.md")
            path.parent.mkdir()
            for written, expected in (
                (b"---\rname: a\r\n---\nBody.\r", "---\rname: a\r\n---\nBody.\r"),
                (b"\xef\xbb\xbf---\nname: a\n---\n", "---\nname: a\n---\n"),
            ):
                with self.subTest(written=written):
                    path.write_bytes(written)
                    self.assertEqual(expected, frontmatter.document_text(path))
            path.write_bytes(b"---\nname: a\r---\n")
            with self.assertRaises(FrontmatterError) as raised:
                frontmatter.document_lines(frontmatter.document_text(path))
            self.assertIn("frontmatter line 2 ends with a carriage return alone", str(raised.exception))

    def test_a_document_that_cannot_be_read_or_decoded_raises_as_path_read_text_does(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "SKILL.md")
            path.write_bytes(b"---\nname: \xff\n---\n")
            with self.assertRaises(UnicodeDecodeError):
                frontmatter.document_text(path)
            with self.assertRaises(FileNotFoundError):
                frontmatter.document_text(Path(folder, "missing.md"))

    def test_a_frontmatter_line_a_lone_carriage_return_ends_is_refused(self) -> None:
        # YAML and Claude Code break a line at a lone CR, but Codex splits a SKILL.md's lines at LF and CRLF alone and
        # finds no frontmatter in such a file, so it is refused rather than read as one runtime reads it.
        lines = ["---", "name: a", "description: b", "---", "Body.", ""]
        for number in range(1, 5):
            ends = ["\n"] * (len(lines) - 1)
            ends[number - 1] = "\r"
            text = "".join(line + end for line, end in zip(lines, ends, strict=False)) + lines[-1]
            expected = (
                f"frontmatter line {number} ends with a carriage return alone, which Codex does not read as a line "
                "break; end the line with LF or CRLF"
            )
            with tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "With Spaces" / "SKILL.md"
                path.parent.mkdir()
                path.write_bytes(text.encode())
                for name, reader in (
                    ("parse", lambda text=text: frontmatter.parse(text)),
                    ("read", lambda path=path: frontmatter.read(path)),
                    ("document_lines", lambda text=text: frontmatter.document_lines(text)),
                ):
                    with self.subTest(line=number, reader=name):
                        with self.assertRaises(frontmatter.LoneCarriageReturnError) as raised:
                            reader()
                        self.assertEqual((expected, number), (str(raised.exception), raised.exception.line))
                        self.assertIsInstance(raised.exception, FrontmatterError)

    def test_a_lone_carriage_return_outside_the_frontmatter_is_read_as_a_break(self) -> None:
        # The body is Markdown, which CommonMark breaks at a lone CR as YAML does; a document with no frontmatter, or
        # one never closed, has no frontmatter for any runtime.
        for text, keys in (
            ("---\nname: a\n---\nBody.\rMore.\r", ["name"]),
            ("---\r\nname: a\r\n---\r\nBody.\r", ["name"]),
            ("Body.\rMore.\r---\rname: a\r---\r", []),
        ):
            with self.subTest(text=text):
                self.assertEqual(keys, frontmatter.parse(text).keys())
                self.assertEqual(text_lines(text), frontmatter.document_lines(text))

    def test_a_line_breaks_only_where_yaml_breaks_one(self) -> None:
        # str.splitlines also breaks at U+0085, U+2028, and U+2029, which YAML 1.2 reads as text, so a key after one
        # was read that no runtime reads.
        for separator in ("\x85", "\u2028", "\u2029"):
            with self.subTest(separator=f"U+{ord(separator):04X}"):
                document = parse(f'name: a\ndescription: "hello{separator}disable-model-invocation: true"')
                self.assertEqual(["name", "description"], document.keys())
                self.assertEqual(f"hello{separator}disable-model-invocation: true", document.string("description"))
                self.assertFalse(document.user_only())
                self.assertEqual(
                    f"first{separator}second", parse(f"description: first{separator}second").string("description")
                )

    def test_a_character_yaml_forbids_in_a_stream_is_refused_rather_than_read_as_a_break(self) -> None:
        # str.splitlines broke a line at the first five, so the text after one was read as a key of its own.
        for character in ("\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x00", "\x7f", "\x9f"):
            with self.subTest(character=f"U+{ord(character):04X}"):
                with self.assertRaises(FrontmatterError) as raised:
                    parse(f"name: a\ndescription: hello{character}disable-model-invocation: true")
                self.assertEqual(
                    f"frontmatter line 2 holds U+{ord(character):04X}, which YAML forbids", str(raised.exception)
                )

    def test_each_edge_of_yamls_printable_set_is_read_as_yaml_reads_it(self) -> None:
        # YAML 1.2's c-printable: the tab, LF, CR, U+0020-U+007E, U+0085, U+00A0-U+D7FF, U+E000-U+FFFD, and
        # U+10000-U+10FFFF, written out rather than read from the reader's table.
        allowed = (0x09, 0x20, 0x7E, 0x85, 0xA0, 0xD7FF, 0xE000, 0xFFFD, 0x10000, 0x10FFFF)
        refused = (0x08, 0x1F, 0x7F, 0x84, 0x86, 0x9F, 0xD800, 0xDFFF, 0xFFFE, 0xFFFF)
        for point in allowed:
            with self.subTest(allowed=f"U+{point:04X}"):
                self.assertIsNone(frontmatter.non_printable(f"a{chr(point)}b"))
        for point in refused:
            with self.subTest(refused=f"U+{point:04X}"):
                self.assertEqual(chr(point), frontmatter.non_printable(f"a{chr(point)}b"))

    def test_parse_without_frontmatter_has_no_keys(self) -> None:
        self.assertEqual([], frontmatter.parse("Just a body.\n").keys())

    def test_read_needs_frontmatter_and_accepts_crlf_and_a_byte_order_mark(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "With Spaces" / "SKILL.md"
            path.parent.mkdir()
            path.write_bytes('﻿---\r\nname: "crlf"\r\ndescription: >-\r\n  one\r\n  two\r\n---\r\n'.encode())
            document = frontmatter.read(path)
            self.assertEqual(("crlf", "one two"), (document.string("name"), document.string("description")))
            path.write_text("No frontmatter.\n", encoding="utf-8")
            with self.assertRaisesRegex(FrontmatterError, "no frontmatter"):
                frontmatter.read(path)

    def test_read_refuses_a_file_it_cannot_decode_or_read_as_frontmatter_error(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "With Spaces" / "SKILL.md"
            path.parent.mkdir()
            path.write_bytes(b"\xff---\nname: a\n---\n")
            with self.assertRaisesRegex(FrontmatterError, "is not UTF-8"):
                frontmatter.read(path)
            path.unlink()
            path.mkdir()
            with self.assertRaisesRegex(FrontmatterError, "cannot be read"):
                frontmatter.read(path)
            with (
                mock.patch.object(Path, "read_bytes", side_effect=PermissionError(13, "Permission denied")),
                self.assertRaises(FrontmatterError) as raised,
            ):
                frontmatter.read(path)
            self.assertEqual(f"{path} cannot be read: Permission denied", str(raised.exception))


class GrantTests(unittest.TestCase):
    def test_allowed_tools_gives_the_same_grants_in_every_form_claude_code_reads(self) -> None:
        # A list, a scalar whose entries commas, spaces, or a block scalar's lines separate, and a list item that
        # holds two entries each give one grant per entry, its pattern whole up to the parenthesis that closes it.
        expected = ["Read", 'Bash(bash "x.sh" *)', "Bash(echo $(date) *)", "Agent"]
        for block in (
            'allowed-tools: ["Read", "Bash(bash \\"x.sh\\" *)", "Bash(echo $(date) *)", "Agent"]',
            'allowed-tools: Read, Bash(bash "x.sh" *), Bash(echo $(date) *), Agent',
            'allowed-tools: Read Bash(bash "x.sh" *) Bash(echo $(date) *) Agent',
            'allowed-tools: |\n  Read\n  Bash(bash "x.sh" *)\n  Bash(echo $(date) *)\n  Agent',
            'allowed-tools:\n  - Read, Bash(bash "x.sh" *)\n  - Bash(echo $(date) *)\n  - Agent\n  - Read',
        ):
            with self.subTest(block=block):
                value = parse(block).value(frontmatter.ALLOWED_TOOLS_KEY)
                self.assertEqual(expected, frontmatter.allowed_grants(value))

    def test_an_entry_s_name_pattern_and_wildcard_are_read_as_written(self) -> None:
        self.assertEqual([], frontmatter.allowed_grants(None))
        self.assertEqual(
            [("Bash", "git log:*"), ("mcp__docs__search", None)],
            frontmatter.allowed_entries("Bash(git log:*), mcp__docs__search"),
        )
        # A `*` outside a pattern names every tool.
        self.assertEqual(["*", "Bash(a, b)"], frontmatter.allowed_grants('"*", Bash(a, b)'))

    def test_a_pattern_whose_end_is_unclear_is_refused_by_every_reader_rather_than_taking_the_entries_after_it(
        self,
    ) -> None:
        # Its text would hold the grants written after it, so a reader would report a skill that grants Agent as one
        # that does not. No runtime's page says how it reads a quoted or an escaped parenthesis, so where one changes
        # the end, neither reading is taken.
        opened = "leaves the pattern of Bash open; close its parenthesis"
        quoted = (
            "a quoted or escaped parenthesis changes where the pattern of Bash ends; take it, or the quote, out of "
            "the pattern"
        )
        for value, reason in (
            ("Bash(a, b", opened),
            ("Read, Bash(a (b), Agent", opened),
            (["Agent", "Bash(x"], opened),
            ('Read, Bash(grep "(" *), Agent', quoted),
            ('Read, Bash(printf "(" *), Agent, Workflow', quoted),
            ("Read, Bash(grep '(' *), Agent", quoted),
            ('Bash(printf ")" *), Agent', quoted),
            # Nothing is left open: the second grant's parenthesis closes the first's.
            ('Bash(grep "(" *), Agent, Bash(grep ")" *)', quoted),
            (r"Bash(grep \( *), Agent, Bash(grep \) *)", quoted),
            (r"Bash(grep \"(\" *), Agent, Bash(grep \")\" *)", quoted),
            (r'Bash(grep "\"(" *), Agent, Bash(grep ")\"" *)', quoted),
            (['Bash(grep "(" *)', "Agent"], quoted),
            # Two apostrophes in one text quote what stands between them, the first pattern's end included.
            ("Bash(echo don't *), Agent, Bash(echo won't *)", quoted),
        ):
            for reader in (frontmatter.allowed_entries, frontmatter.allowed_grants, frontmatter.written_grants):
                with self.subTest(value=value, reader=reader.__name__):
                    with self.assertRaises(FrontmatterError) as raised:
                        reader(value)
                    self.assertEqual(reason, str(raised.exception))

    def test_a_quote_that_changes_no_pattern_s_end_leaves_every_entry_read(self) -> None:
        for expected in (
            ['Bash(grep "(a)" *)', "Agent"],
            ['Bash(echo "$(date)" *)', "Agent"],
            [r"Bash(grep \(a\) *)", "Agent"],
            # An apostrophe that nothing closes quotes nothing.
            ["Bash(echo don't *)", "Agent"],
            ["Bash(echo don't (x) *)", "Agent"],
            ['Bash(echo 5" *)', "Agent"],
        ):
            for value in (expected, ", ".join(expected), " ".join(expected)):
                with self.subTest(value=value):
                    self.assertEqual(expected, frontmatter.allowed_grants(value))
                    self.assertEqual(expected, frontmatter.written_grants(value))
        # Each item of a list is read alone, so an apostrophe in one never pairs with another's.
        apart = ["Bash(echo don't *)", "Agent", "Bash(echo won't *)"]
        self.assertEqual(apart, frontmatter.allowed_grants(apart))

    def test_a_grant_written_twice_is_one_grant_in_a_text_and_across_a_list(self) -> None:
        for value in ("Read, Bash(x), Read, Bash(x)", ["Read", "Bash(x)", "Read"], ["Read Read", "Bash(x), Read"]):
            with self.subTest(value=value):
                self.assertEqual(["Read", "Bash(x)"], frontmatter.allowed_grants(value))
                self.assertEqual(["Read", "Bash(x)"], frontmatter.written_grants(value))

    def test_a_name_keeps_its_wildcard_in_every_form(self) -> None:
        # Claude Code's sub-agents page grants every tool of one MCP server as `mcp__github__*`; cut at its `*`, the
        # grant would read as one of every tool. A `*` elsewhere in a name is that name's too, and a bare one is not.
        expected = ["Read", "mcp__github__*", "mcp__docs__get_*", "mcp__*__find", "*"]
        for block in (
            'allowed-tools: ["Read", "mcp__github__*", "mcp__docs__get_*", "mcp__*__find", "*"]',
            "allowed-tools: Read, mcp__github__*, mcp__docs__get_*, mcp__*__find, *",
            "allowed-tools: Read mcp__github__* mcp__docs__get_* mcp__*__find *",
            "allowed-tools: |\n  Read\n  mcp__github__*\n  mcp__docs__get_*\n  mcp__*__find\n  *",
        ):
            with self.subTest(block=block):
                value = parse(block).value(frontmatter.ALLOWED_TOOLS_KEY)
                self.assertEqual(expected, frontmatter.allowed_grants(value))
                assert value is not None
                self.assertEqual(expected, frontmatter.written_grants(value))

    def test_each_form_a_runtime_s_own_page_gives_is_read_as_written(self) -> None:
        for page, block, expected in (
            # Claude Code, code.claude.com/docs/en: skills, permissions, and sub-agents.
            ("skills", "allowed-tools: Read Grep", ["Read", "Grep"]),
            (
                "skills",
                'allowed-tools: Bash("${CLAUDE_SKILL_DIR}/scripts/render.sh" *)',
                ['Bash("${CLAUDE_SKILL_DIR}/scripts/render.sh" *)'],
            ),
            ("permissions", "allowed-tools: mcp__puppeteer", ["mcp__puppeteer"]),
            ("permissions", "allowed-tools: mcp__github__get_*", ["mcp__github__get_*"]),
            ("sub-agents", "tools: Read, Grep, Glob, Bash", ["Read", "Grep", "Glob", "Bash"]),
            ("sub-agents", "tools: Agent(worker, researcher), Read", ["Agent(worker, researcher)", "Read"]),
            ("sub-agents", "tools: mcp__github__*", ["mcp__github__*"]),
            # GitHub Copilot, docs.github.com: the custom agents reference, and adding a skill.
            ("custom agents", 'tools: ["*"]', ["*"]),
            ("custom agents", 'tools: ["read", "edit", "search"]', ["read", "edit", "search"]),
            ("custom agents", "tools: some-mcp-server/some-tool", ["some-mcp-server/some-tool"]),
            ("custom agents", "tools: ['read', 'github/*']", ["read", "github/*"]),
            ("custom agents", "tools: ['read', 'github/get_issue']", ["read", "github/get_issue"]),
            (
                "custom agents",
                "tools: read, playwright/*, github/get_issue",
                ["read", "playwright/*", "github/get_issue"],
            ),
            ("custom agents", "tools: ['tool-a', 'custom-mcp/tool-1']", ["tool-a", "custom-mcp/tool-1"]),
            ("skills on GitHub", "allowed-tools: shell", ["shell"]),
            # The Agent Skills specification, agentskills.io, whose format Codex's skills page follows; Codex's own
            # pages give neither key.
            ("specification", "allowed-tools: Bash(git:*) Bash(jq:*) Read", ["Bash(git:*)", "Bash(jq:*)", "Read"]),
        ):
            with self.subTest(page=page, block=block):
                value = parse(block).value(block.partition(":")[0])
                assert value is not None
                self.assertEqual(expected, frontmatter.allowed_grants(value))
                self.assertEqual(expected, frontmatter.written_grants(value))

    def test_a_wildcard_is_every_tool_only_as_a_whole_entry(self) -> None:
        # Alone between separators or in a list item it is an entry; whatever else it touches, it is never one.
        for value in ("*", ["*"], "Read, *", "* Read", "Read,*,Grep", '"*"'):
            with self.subTest(value=value):
                self.assertIn("*", frontmatter.allowed_grants(value))
        for text, expected in (
            ("github/*", ["github/*"]),
            ("1st-server/*", ["1st-server/*"]),
            ("io.github.example/server/*", ["io.github.example/server/*"]),
            ("docs.search:*", ["docs.search:*"]),
            ("server@*", ["server@*"]),
            ("server\u2014*", ["server\u2014*"]),
            ("*/get_issue", ["*/get_issue"]),
            ("**", ["**"]),
            ("*(x)", ["*(x)"]),
            ("Read;*", ["Read;*"]),
            ("Read ;*", ["Read"]),
            ("Read *;", ["Read"]),
            ("Bash(x)*", ["Bash(x)"]),
            ("(*)", []),
        ):
            with self.subTest(text=text):
                self.assertEqual(expected, frontmatter.allowed_grants(text))

    def test_a_written_grant_list_splits_where_allowed_tools_does_and_refuses_text_it_would_skip(self) -> None:
        # A pattern's commas stay in it, and commas or spaces separate entries.
        self.assertEqual(
            ["Bash(git log --format=%h,%s *)", "PowerShell(git log --format=%h,%s *)", "Read"],
            frontmatter.written_grants("Bash(git log --format=%h,%s *),PowerShell(git log --format=%h,%s *) Read"),
        )
        # A list's items are read the same way, each grant once.
        self.assertEqual(
            ["Agent(worker, researcher)", "Read", "Bash"],
            frontmatter.written_grants(["Agent(worker, researcher), Read", "Bash", "Read"]),
        )
        # A value that names no tool has no grant, which each caller judges.
        for empty in ("", " , ", [], [""]):
            with self.subTest(empty=empty):
                self.assertEqual([], frontmatter.written_grants(empty))
        # What the lenient reader would skip or close is refused, naming what it found.
        for text, reason in (
            ('Read, "Bash(x)"', "holds text that is no entry: '\"'"),
            ("Read, Bash(x", "leaves the pattern of Bash open"),
            ("Bash(x)Read", "puts no comma or space between Bash\\(x\\) and Read"),
            ("Read; Grep", "holds text that is no entry: ';'"),
            ("Read, Grep;", "holds text that is no entry: ';'"),
            ("; ;", "holds text that is no entry: '; ;'"),
            ("Read ;*", "holds text that is no entry: ';\\*'"),
            ("Bash(x)*", "holds text that is no entry: '\\*'"),
            ("Read;Grep", "holds text that is no entry: 'Read;Grep'"),
            (["Read", "Bash(x"], "leaves the pattern of Bash open"),
        ):
            with self.subTest(text=text), self.assertRaisesRegex(FrontmatterError, reason):
                frontmatter.written_grants(text)


class ContentErrorsTests(unittest.TestCase):
    def test_the_family_is_the_frontmatter_error(self) -> None:
        self.assertEqual((FrontmatterError,), frontmatter.CONTENT_ERRORS)

    def test_a_double_quoted_escape_json_does_not_read_is_the_frontmatter_error(self) -> None:
        with self.assertRaisesRegex(FrontmatterError, "a double-quoted value uses an escape this reader does not"):
            parse('name: "a\\q"').value("name")


def test_the_readers_that_raise_the_family_are_named() -> None:
    assert frontmatter.CONTENT_READERS == (
        "document_lines",
        "split",
        "parse",
        "read",
        "split_entries",
        "written_grants",
        "allowed_entries",
        "allowed_grants",
    )
