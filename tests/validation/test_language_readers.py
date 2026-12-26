"""Fixture tests for tests/validation/language_readers.py.

The policy fails on a pattern that spells a language's structure outside the module that owns the language, and on a
brace-depth count, and passes on the same pattern in the owner, on one the module sanctions with a reason, and on a
pattern of another language that only looks alike. A sanction that excuses nothing, or gives no reason, fails.
"""

from __future__ import annotations

import ast
import sys
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import language_readers
from language_readers import (
    BASH_OWNER,
    DOCUMENT_SPAN_READER,
    LINE_SPAN_READERS,
    MARKDOWN_OWNER,
    PROSE_PATH_OWNER,
    is_blank_class,
    language_reader_problems,
    spelled_families,
    unread_python,
)
from validation_support import REPOSITORY_ROOT, CallableResolver, parse_python, write_fixture_tree

READER = "tools/reader.py"
# One pattern of each family as a reader outside the owner would write it, with the family it spells and its owner.
FAMILY_PATTERNS = {
    "a Bash function header": (BASH_OWNER, r'HEADER = re.compile(r"^\s*([A-Za-z_]\w*)\s*\(\s*\)\s*\{")'),
    "a Bash `function` header": (BASH_OWNER, r'HEADER = re.compile(r"^\s*function\s+(\w+)")'),
    "a bare Bash function header": (BASH_OWNER, r'HEADER = re.compile(r"^\s*(\w+)\s*\(\)\s*\{")'),
    "a `#` comment test": (BASH_OWNER, r'HEADER = re.compile(r"^\s*#")'),
    "a `#` comment test after a class of blanks": (BASH_OWNER, r'HEADER = re.compile(r"^[\t\v\f \x85\xa0]*#")'),
    "a `function` header after classes of blanks": (
        BASH_OWNER,
        r'HEADER = re.compile(r"^[ \t]*function[\x00\t ]+(\w)")',
    ),
    "an ATX heading by its marks": (MARKDOWN_OWNER, r'HEADER = re.compile(r" {0,3}(#{1,6})[ \t]+(.*)")'),
    "an ATX heading by its first marks": (MARKDOWN_OWNER, r'HEADER = re.compile(r"## (.*)")'),
    # A class of blanks reads as itself outside the comment test and the function header, so it spells a heading.
    "an ATX heading by a class of blanks after its marks": (MARKDOWN_OWNER, r'HEADER = re.compile(r"^##[ \t]+(.*)")'),
    "an f-string's ATX heading": (MARKDOWN_OWNER, r'HEADER = re.compile(rf"^## {NAME}[ \t]*$")'),
    "a single-backtick code span": (MARKDOWN_OWNER, r'HEADER = re.compile(r"`([^`]+)`")'),
    "a code span after a lookahead": (MARKDOWN_OWNER, r'HEADER = re.compile(r"`(?!--)[^`\n]+`")'),
    "a named group's code span": (MARKDOWN_OWNER, r'HEADER = re.compile(r"`(?P<path>[^`]+)`")'),
    "a code span of a positive class": (MARKDOWN_OWNER, r'HEADER = re.compile(r"`([A-Z][A-Z0-9]*)`")'),
    "a code span of an escape's class": (MARKDOWN_OWNER, r'HEADER = re.compile(r"`(\w+)`")'),
    "a fence prompt": (MARKDOWN_OWNER, r'HEADER = re.compile(r"\A[ \t]*\$ ")'),
    "a prose path": (PROSE_PATH_OWNER, r'HEADER = re.compile(r"(?<![\w./-])(?:[\w.-]+/)+[\w.-]+\.\w+")'),
}
BRACE_COUNT = "def depth(line):\n    return line.count('{') - line.count('}')\n"
ALLOWED = 'LANGUAGE_READER_ALLOWED = {"HEADER": "reads a format no language owner reads"}\n'


class LanguageReaderCase(unittest.TestCase):
    """Runs the policy over fixture files written to a temporary root."""

    def problems(self, files: dict[str, str]) -> list[str]:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, files, newline="\n")
            return language_reader_problems(root, [root / name for name in files])

    def module(self, pattern: str, header: str = "import re\n\nNAME = 'x'\n") -> str:
        return f"{header}{pattern}\n"


class LanguageReaderFixtures(LanguageReaderCase):
    def test_each_family_fails_outside_its_owner_and_passes_in_it(self) -> None:
        for label, (owner, pattern) in FAMILY_PATTERNS.items():
            with self.subTest(label):
                problems = self.problems({READER: self.module(pattern)})
                self.assertEqual(1, len(problems), problems)
                self.assertTrue(problems[0].startswith(f"{READER}:4 spells "), problems)
                self.assertIn(f"outside {owner}, the module that owns its reading", problems[0])
                self.assertIn("LANGUAGE_READER_ALLOWED", problems[0])
                self.assertEqual([], self.problems({owner: self.module(pattern)}))

    def test_a_brace_depth_count_fails_outside_the_bash_grammar_and_passes_in_it(self) -> None:
        problems = self.problems({READER: BRACE_COUNT})
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith(f"{READER}:2 spells a brace-depth count outside {BASH_OWNER}"))
        self.assertEqual([], self.problems({BASH_OWNER: BRACE_COUNT}))

    def test_a_sanctioned_reader_passes_and_a_stale_or_reasonless_sanction_fails(self) -> None:
        pattern = FAMILY_PATTERNS["a `#` comment test"][1]
        self.assertEqual([], self.problems({READER: self.module(pattern, f"import re\n\n{ALLOWED}")}))
        stale = self.problems({READER: f"import re\n\n{ALLOWED}HEADER = re.compile(r'#\\d+')\n"})
        self.assertEqual(
            [f"{READER}: LANGUAGE_READER_ALLOWED allows HEADER, which holds nothing it sanctions; remove the entry"],
            stale,
        )
        reasonless = self.problems(
            {READER: self.module(pattern, 'import re\n\nLANGUAGE_READER_ALLOWED = {"HEADER": ""}\n')}
        )
        self.assertIn(
            f"{READER}: LANGUAGE_READER_ALLOWED must map each function, class, or assignment to its reason", reasonless
        )

    def test_a_pattern_call_is_read_through_the_module_s_imports(self) -> None:
        aliased = "import re as regex\n\n\ndef read(line):\n    return regex.match(r'^\\s*#', line)\n"
        imported = "from re import fullmatch\n\n\ndef read(line):\n    return fullmatch(r'## (.*)', line)\n"
        for name, text in (("an aliased module", aliased), ("an imported function", imported)):
            with self.subTest(name):
                problems = self.problems({READER: text})
                self.assertEqual(1, len(problems), problems)
                self.assertTrue(problems[0].startswith(f"{READER}:5 spells "), problems)

    def test_a_pattern_of_another_language_that_only_looks_alike_passes(self) -> None:
        # A noqa or type-ignore comment's `#`, an issue reference, a YAML comment after a blank, a C# directive, an
        # escaped `#`, a class that holds a backtick, and a call's optional parentheses spell none of the families.
        patterns = [
            r"#\s*noqa\b",
            r"#\d+(?:,? (?:and )?#\d+)*",
            r"(?:^|[ \t])#",
            r"[ \t]*#[ \t]*([A-Za-z]+)",
            r"\\*#",
            r"`--[\w-]+",
            r"[^`\s]+",
            r"(?:\(\))?",
        ]
        # Each stands in the module as written, a raw literal, so its backslashes reach the policy as they are.
        module = "import re\n\n" + "".join(
            f"P{index} = re.compile(r'{pattern}')\n" for index, pattern in enumerate(patterns)
        )
        self.assertEqual([], self.problems({READER: module}))

    def test_a_class_holding_any_character_but_a_blank_reads_as_no_blanks(self) -> None:
        # A class reads as `\s` in the comment test and the function header only when every character it matches is a
        # blank, so a class that also matches `#`, a word character, or a line's other characters, or none at all,
        # spells neither family, and an escaped bracket opens no class.
        patterns = [
            r"^[^#]*#",
            r"^[\s\S]*#",
            r"^[\w ]*#",
            r"^[^\n]*#",
            r"^[^\s\S]*#",
            r"^[ \t#]*#",
            r"^[ X]*#",
            r"^\[ \t\]*#",
            r"function[^\n]+(\w)",
            r"function[\w ]+(\w)",
            r"function[ \t-]+(\w)",
            r"myfunction\s+(\w)",
        ]
        # Each pattern stands in the module as written, a raw literal, so its backslashes reach the policy as they are.
        for pattern in patterns:
            with self.subTest(pattern=pattern):
                self.assertEqual([], self.problems({READER: self.module(f"P = re.compile(r'{pattern}')")}))
        # Patterns of the same shape whose classes hold blanks alone, in either order and with a NUL, spell them, a
        # class right before `function` included, which reads as `\s` with no word boundary before the keyword.
        blanks = [
            r"^[\t ]*#",
            r"^[ \t\x0b\x0c]*#",
            r"^[^\S]*#",
            r"function[\x00 ]+(\w)",
            r"function[\x00]+(\w)",
            r"^[ ]*function[\t]+(\w)",
            r"^[ \t]function\s+(\w+)",
            r"^[\s]function\s+(\w)",
            r"^\sfunction\s+(\w)",
        ]
        for pattern in blanks:
            with self.subTest(pattern=pattern):
                problems = self.problems({READER: self.module(f"P = re.compile(r'{pattern}')")})
                self.assertEqual(1, len(problems), problems)
                self.assertTrue(problems[0].startswith(f"{READER}:4 spells "), problems)

    def test_a_class_of_blanks_holding_an_escaped_line_break_reads_as_blanks(self) -> None:
        # A non-raw literal's `\\` and `\n` reach the policy as a backslash and a line break, which `re` reads as a
        # line break, a blank, so the class holds blanks alone and the pattern spells the comment test.
        problems = self.problems({READER: self.module(r'P = re.compile("^[ \\\n]*#")')})
        self.assertEqual(1, len(problems), problems)
        self.assertTrue(problems[0].startswith(f"{READER}:4 spells a `#` comment test"), problems)

    def test_a_class_re_refuses_reads_as_no_blanks_and_raises_nothing(self) -> None:
        # A reversed range is a class `re` refuses to compile, so it is no class of blanks, and the policy reports the
        # module's pattern as spelling no family rather than failing on it.
        for pattern in (r"^[z-a]*#", r"function[\x0b-\t]+(\w)", r"^[\x0c-\t]*#"):
            with self.subTest(pattern=pattern):
                self.assertEqual([], self.problems({READER: self.module(f"P = re.compile(r'{pattern}')")}))

    def test_a_nested_set_class_is_read_with_no_warning_escaping_the_policy(self) -> None:
        # `re` warns that `[[ ]` may read as a nested set some day; the policy reads it as `re` does today, a class of
        # `[` and a space, which is no class of blanks, and lets no warning reach the run's output.
        is_blank_class.cache_clear()
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            problems = self.problems({READER: self.module("P = re.compile(r'^[[ ]*#')")})
        self.assertEqual([], problems)
        self.assertEqual([], [str(warning.message) for warning in caught])

    def test_a_pattern_held_in_a_name_and_joined_in_later_is_not_read_as_the_module_states(self) -> None:
        module = "import re\n\nSPAN = r'`[^`]+`'\nCUE = re.compile(rf'see {SPAN}')\n"
        self.assertEqual([], self.problems({READER: module}))

    def test_each_stated_limit_passes_as_the_module_states(self) -> None:
        # Each form the module's docstring names as a limit, which no code in the repository writes, passes.
        limits = {
            "a bytes pattern": "import re\nP = re.compile(rb'^\\s*#')\n",
            "a pattern by keyword": "import re\nP = re.compile(pattern=r'^\\s*#')\n",
            "a pattern joined by +": "import re\nP = re.compile(r'^\\s*' + '#')\n",
            "a pattern built by %": "import re\nP = re.compile(r'%s#' % r'^\\s*')\n",
            "a pattern built by format": "import re\nP = re.compile(r'^\\s*{}'.format('#'))\n",
            "a star import": "from re import *\nP = compile(r'^\\s*#')\n",
            "a glob": "import fnmatch\nP = fnmatch.translate('## *')\n",
            "a verbose pattern": "import re\nP = re.compile(r'\\( \\s* \\)', re.VERBOSE)\n",
            "function and a space": "import re\nP = re.compile(r'^function (\\w+)')\n",
            "marks in a group": "import re\nP = re.compile(r'^(#+) (.*)')\n",
            "marks counted from two": "import re\nP = re.compile(r'#{2,} ')\n",
            "marks counted by a plus": "import re\nP = re.compile(r'^ {0,3}#+[ \\t]')\n",
            "marks then a blank class": "import re\nP = re.compile(r'^##\\s+(.*)')\n",
            "a comment test with more after it": "import re\nP = re.compile(r'^\\s*#.*')\n",
            "a comment test indented by spaces": "import re\nP = re.compile(r'^ *#')\n",
            "a prompt after blanks": "import re\nP = re.compile(r'^\\s*\\$\\s+')\n",
            "a multiline prompt": "import re\nP = re.compile(r'(?m)^\\$ ')\n",
            "a prompt indented by spaces": "import re\nP = re.compile(r'^ *\\$ ')\n",
            "a prompt then a blank class": "import re\nP = re.compile(r'^\\$\\s')\n",
            "a path with no lookbehind": "import re\nP = re.compile(r'(?:[\\w.-]+/)+[\\w.-]+\\.\\w+')\n",
            "a path counted from one": "import re\nP = re.compile(r'(?<![\\w./-])(?:[\\w.-]+/){1,}\\w+')\n",
            "a path split by a backslash": "import re\nP = re.compile(r'(?<![\\w./-])(?:[\\w.-]+[/\\\\])+\\w+')\n",
            "a span starting with literal text": "import re\nP = re.compile(r'`--[\\w-]+`')\n",
            "a literal word in optional backticks": "import re\nP = re.compile(r'\\bon `?(haiku|opus)`?')\n",
            "a brace count compared": "def opens(line):\n    return line.count('{') > line.count('}')\n",
            "the owner's pattern used line by line": (
                "from markdown_sections import ATX_HEADING\n\n\ndef read(lines):\n"
                "    return [ATX_HEADING.match(line) for line in lines]\n"
            ),
            "a span behind two lookarounds": "import re\nP = re.compile(r'`(?!-)(?!\\s)[^`]+`')\n",
            "a span behind nested groups": "import re\nP = re.compile(r'`((?:[^`]+))`')\n",
            "a span behind a group, then a lookahead": "import re\nP = re.compile(r'`(?:(?!`).)+`')\n",
            "a lookaround holding a class": "import re\nP = re.compile(r'`(?=[a-z])[^`]+`')\n",
            "a lookaround holding a group": "import re\nP = re.compile(r'`(?!(?:--))[^`]+`')\n",
            "a lookaround past its bound": "import re\nP = re.compile(r'`(?!" + "x" * 65 + ")[^`]+`')\n",
            "a conditional group": "import re\nP = re.compile(r'`(?(1)[^`]|x)`')\n",
            "a span opened by a class": "import re\nP = re.compile(r'[`]([^`]+)[`]')\n",
            "a span opened by an escape": "import re\nP = re.compile(r'\\x60([^\\x60]+)\\x60')\n",
            "a bare header before blanks": "import re\nP = re.compile(r'\\(\\)\\s+\\{')\n",
            "a bare header before spaces": "import re\nP = re.compile(r'\\(\\) *\\{')\n",
            "a bare header before a space": "import re\nP = re.compile(r'\\(\\) \\{')\n",
            "a bare header with no body": "import re\nP = re.compile(r'^(\\w+)\\(\\)$')\n",
            "parentheses spaced inside": "import re\nP = re.compile(r'\\( *\\)')\n",
            "function after \\b": "import re\nP = re.compile(r'\\bfunction\\s+(\\w)')\n",
            "function after \\A": "import re\nP = re.compile(r'\\Afunction\\s+(\\w)')\n",
            "function after \\t": "import re\nP = re.compile(r'\\tfunction\\s+(\\w)')\n",
            "function after \\n": "import re\nP = re.compile(r'\\nfunction\\s+(\\w)')\n",
            "function after \\x20": "import re\nP = re.compile(r'\\x20function\\s+(\\w)')\n",
        }
        for label, module in limits.items():
            with self.subTest(label):
                self.assertEqual([], self.problems({READER: module}))

    def test_each_module_s_imports_are_resolved_once_for_both_rules(self) -> None:
        reads = "from markdown_sections import code_spans\n\n\ndef read(line):\n    return code_spans(line)\n"
        built: list[ast.Module] = []

        def build(tree: ast.Module) -> CallableResolver:
            built.append(tree)
            return CallableResolver(tree)

        with mock.patch.object(language_readers, "CallableResolver", side_effect=build):
            problems = self.problems({"tools/plain.py": "VALUE = 1\n", READER: reads})
        self.assertEqual(1, len(problems), problems)
        self.assertEqual(2, len(built))

    def test_a_module_that_does_not_parse_is_named_and_the_others_are_still_read(self) -> None:
        # A file no policy can read is a problem by its name, never one read as holding no pattern, and the policy
        # goes on to the modules after it.
        violating = self.module(FAMILY_PATTERNS["a `#` comment test"][1])
        problems = self.problems({"tools/broken.py": "def broken(:\n", READER: violating})
        self.assertEqual(2, len(problems), problems)
        self.assertTrue(problems[0].startswith("tools/broken.py "), problems)
        self.assertTrue(problems[1].startswith(f"{READER}:4 spells a `#` comment test outside {BASH_OWNER}"), problems)

    def test_a_backtick_before_any_character_is_read_as_a_span(self) -> None:
        # A backtick followed by an unescaped `.`, as a span read by any character, is refused as one; no code here
        # writes it.
        problems = self.problems({READER: self.module(r'HEADER = re.compile(r"`(.+?)`")')})
        self.assertEqual(1, len(problems), problems)
        self.assertIn("spells a single-backtick code span", problems[0])

    def test_a_function_after_an_escaped_backslash_and_an_s_is_read_as_a_header(self) -> None:
        # `\\sfunction` matches a backslash, an `s`, and `function`, which the header family reads as `\s` before the
        # keyword, so it is refused as one; no code here writes it.
        problems = self.problems({READER: self.module(r'HEADER = re.compile(r"\\sfunction\s+(\w)")')})
        self.assertEqual(1, len(problems), problems)
        self.assertIn("spells a Bash function header", problems[0])

    def test_a_module_outside_the_roots_is_reported_and_one_inside_or_left_out_is_not(self) -> None:
        # The policy reads the duplication policy's roots and leaves out its omissions, so a module elsewhere is one its
        # rule speaks of and it does not read; each omission holds a module here, or it would be reported as stale.
        files = {
            "tools/ok.py": "X = 1\n",
            "tests/support.py": "X = 1\n",
            "deploy.py": "X = 1\n",
            "conftest.py": "X = 1\n",
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, {**files, "stray/tool.py": "X = 1\n"}, newline="\n")
            paths = [root / name for name in files]
            self.assertEqual([], unread_python(root, paths))
            self.assertEqual(
                [
                    "the language reader policy does not read stray/tool.py; add its root to the policy's scope, or "
                    "state why it is left out"
                ],
                unread_python(root, [*paths, root / "stray/tool.py"]),
            )

    def test_suites_and_fixtures_are_not_read(self) -> None:
        pattern = self.module(FAMILY_PATTERNS["a `#` comment test"][1])
        files = {"tools/test_reader.py": pattern, "tests/fixtures/tool/reader.py": pattern}
        self.assertEqual(
            ["no Python file was read, so the language reader policy could not judge anything"], self.problems(files)
        )

    def test_a_line_s_code_spans_read_outside_the_owner_fail_however_the_reader_is_reached(self) -> None:
        # A line's spans read alone read a line inside a code block as prose, whether or not the caller walks the
        # blocks first, so every reference outside the owner is refused, a walk beside it included.
        readers = {
            "a per-line loop": (
                "from markdown_sections import code_spans\n\n\n"
                "def spans(lines):\n    return [s.text for line in lines for s in code_spans(line)]\n"
            ),
            "a loop that skips code blocks": (
                "from markdown_sections import code_block_lines, code_spans\n\n\ndef spans(lines):\n"
                "    code = code_block_lines(lines)\n"
                "    return [s.text for i, line in enumerate(lines) if i not in code for s in code_spans(line)]\n"
            ),
            "without_code_spans": (
                "from markdown_sections import without_code_spans\n\n\n"
                "def spans(lines):\n    return [without_code_spans(line) for line in lines]\n"
            ),
            "the module's attribute": (
                "import markdown_sections\n\n\n"
                "def spans(lines):\n    return [markdown_sections.code_spans(line) for line in lines]\n"
            ),
            "another name": (
                "from markdown_sections import code_spans as spans_of\n\n\n"
                "def spans(lines):\n    return [spans_of(line) for line in lines]\n"
            ),
            "the reader code_spans reads each line with": (
                "from markdown_sections import CodeSpanReader\n\n\n"
                "def spans(lines):\n    return [list(CodeSpanReader(line).spans()) for line in lines]\n"
            ),
            "a value passed on": (
                "from markdown_sections import code_spans\n\n\n"
                "def spans(lines):\n    return list(map(code_spans, lines))\n"
            ),
        }
        for label, module in readers.items():
            with self.subTest(label):
                problems = self.problems({READER: module})
                self.assertEqual(1, len(problems), problems)
                self.assertRegex(
                    problems[0],
                    rf"\A{READER}:[56] reads one line's code spans with (?:(?:without_)?code_spans|CodeSpanReader) ",
                )
                self.assertIn(
                    f"outside {MARKDOWN_OWNER}, which reads a line inside a code block as prose; read a document's "
                    "spans through markdown_sections.prose_code_spans, or state in LANGUAGE_READER_ALLOWED why the "
                    "line is read alone",
                    problems[0],
                )
                self.assertEqual([], self.problems({MARKDOWN_OWNER: module}))

    def test_a_document_s_spans_through_prose_code_spans_pass_and_a_sanctioned_line_reader_passes(self) -> None:
        document = (
            "from markdown_sections import prose_code_spans\n\n\n"
            "def spans(lines):\n    return [text for _, text in prose_code_spans(lines)]\n"
        )
        self.assertEqual([], self.problems({READER: document}))
        cell = (
            "from markdown_sections import code_spans\n\n"
            'LANGUAGE_READER_ALLOWED = {"first_cell": "reads one table cell, never a document\'s line"}\n\n\n'
            "def first_cell(row):\n    return code_spans(row.split('|')[1])\n"
        )
        self.assertEqual([], self.problems({READER: cell}))
        unsanctioned = cell.replace('"first_cell"', '"other"')
        self.assertEqual(
            [
                f"{READER}:7 reads one line's code spans with code_spans outside {MARKDOWN_OWNER}, which reads a line "
                "inside a code block as prose; read a document's spans through markdown_sections.prose_code_spans, "
                "or state in LANGUAGE_READER_ALLOWED why the line is read alone",
                f"{READER}: LANGUAGE_READER_ALLOWED allows other, which holds nothing it sanctions; remove the entry",
            ],
            self.problems({READER: unsanctioned}),
        )

    def test_the_owner_defines_the_readers_the_rule_names(self) -> None:
        # Pinned against independent literals: the line readers the rule refuses and the document reader it names.
        self.assertEqual(
            frozenset(
                {
                    "markdown_sections.code_spans",
                    "markdown_sections.without_code_spans",
                    "markdown_sections.CodeSpanReader",
                }
            ),
            LINE_SPAN_READERS,
        )
        self.assertEqual("markdown_sections.prose_code_spans", DOCUMENT_SPAN_READER)
        tree = parse_python(REPOSITORY_ROOT / MARKDOWN_OWNER)
        self.assertTrue(isinstance(tree, ast.Module))
        defined = {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.ClassDef))}
        self.assertLessEqual({"code_spans", "without_code_spans", "CodeSpanReader", "prose_code_spans"}, defined)

    def test_a_name_bound_twice_a_private_reader_or_a_re_exported_one_is_not_read_as_the_module_states(self) -> None:
        # Each stated limit of the line-span rule passes: a name bound more than once is not resolved, a private reader
        # of the owner's is not refused, and a reader re-exported through another module is read as that module's.
        limits = {
            "a fallback import": (
                "try:\n    from markdown_sections import code_spans\nexcept ImportError:\n"
                "    from vendored import code_spans\n\n\n"
                "def spans(lines):\n    return [code_spans(line) for line in lines]\n"
            ),
            "the same import twice": (
                "from markdown_sections import code_spans\nfrom markdown_sections import code_spans\n\n\n"
                "def spans(lines):\n    return [code_spans(line) for line in lines]\n"
            ),
            "a private reader of the owner's": (
                "from markdown_sections import _segment_code_spans\n\n\n"
                "def spans(lines):\n    return [_segment_code_spans(line, 0) for line in lines]\n"
            ),
            "a re-export": (
                "from other import code_spans\n\n\ndef spans(lines):\n    return [code_spans(line) for line in lines]\n"
            ),
        }
        for label, module in limits.items():
            with self.subTest(label):
                # The re-exporting module only imports the reader, which reads no spans, so nothing is refused.
                files = {READER: module, "tools/other.py": "from markdown_sections import code_spans\n"}
                self.assertEqual([], self.problems(files))

    def test_the_owners_spell_the_families_they_own(self) -> None:
        # The policy passes over each owner because it reads the language there, as the owner's own patterns show.
        tree = parse_python(REPOSITORY_ROOT / MARKDOWN_OWNER)
        self.assertTrue(isinstance(tree, ast.Module))
        found = {family.name for _, _, family in spelled_families(tree)}
        self.assertLessEqual({"an ATX heading", "a fence prompt"}, found)


def test_the_scope_check_that_reads_no_module_says_so() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        write_fixture_tree(root, {"tools/test_reader.py": "X = 1\n", "README.md": "# x\n"})
        assert unread_python(root, [root / "tools/test_reader.py", root / "README.md"]) == [
            "no non-test Python module was read, so the language reader scope policy could not judge anything"
        ]
