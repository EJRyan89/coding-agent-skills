"""List the branches and sentences that cover every platform but Windows and name Linux alone, so a change to
platform-specific code or prose finds the advice macOS would get wrong beside it.

    platform_siblings.py [<path> ...]

Each path is a file, written from the top of the repository as lessons_patterns.py takes one: refused as written,
then read with each `\\` as `/` and a `.` part dropped, and refused when git does not track it as written but it
names a tracked file in another case or Unicode form. With no path, every tracked Python and Markdown file is read,
git's `ls-files` run through ejryan89-skill-core's git_client, but those under `tests/fixtures/`, whose scenarios hold
Linux-only code on purpose, `docs/upgrade-notes.md`, whose release sections are a record, and a tracked file deleted
from the working tree, which holds nothing to pair; a path given is read whatever it is, and refused when it
is not there. A file that is neither Python nor Markdown holds nothing to pair. It is a lister, never a gate: a
Linux-only fact is often right, so the session judges each line, and fixes each real one or names it.

What it pairs:

- In Python, read through ejryan89-skill-core's python_reader, a branch that covers every platform but Windows: the
  `else` of an `if` or a conditional expression whose test holds on Windows alone, the body of one whose test holds
  off Windows alone, and a function or class a `skipif` or `skipIf` decorator runs off Windows alone, or a
  `skipUnless` one does. A Windows test is one the repository writes: `sys.platform` compared with
  `"win32"`, `os.name` with `"nt"`, `sys.platform.startswith("win")`, and `WINDOWS` or `platform_support.WINDOWS`,
  each negated by `not` or `!=`. An `else` that is an `elif` testing macOS, `"darwin"` or `MACOS`, is no such branch,
  since what follows it is Linux. The branch's string constants and comments are paired with LINUX_TERMS, and a
  branch that names a MACOS_TERMS term is paired with nothing.
- In Markdown, read through ejryan89-skill-core's markdown_sections `blocks`, with fences and HTML comments left out,
  each sentence that names Linux as a case or a Linux-only tool, MARKDOWN_TERMS, in a block that names no MACOS_TERMS
  term, where the sentence also names Windows, `python3`, or a `bin/` path, the forms a Windows-or-Linux split takes.
  A term or Windows inside a code span, such as a job's name, is not read.

The limits, each a form the session reads itself: a platform test the repository does not write, such as
`platform.system()`, or one through a name bound to a Windows test, is not read; a value chosen by a platform lookup,
as `HINTS.get(sys.platform, LINUX)`, is not a branch; a sentence is named at the line its block starts on; and a
sentence is split at a `.`, `;`, or `:` followed by whitespace, so a path or a version that holds one stays whole.

Every line is one fact, its fields tab-separated:

    LINUX_ONLY <path>:<first>-<last> branch <test> <terms>
                                    a Python branch, by the lines it reads, its test, `else of <test>` for an else,
                                    or `<decorator> <test>` for a decorated definition, and the terms it names,
                                    comma-separated
    LINUX_ONLY <path>:<line> sentence <terms> <sentence>
                                    a Markdown sentence, by its block's first line, the terms it names, and its text
    UNREAD <path> <reason>          a file that is not UTF-8 text, or Python that does not parse: nothing is paired
    NOTHING_PAIRED                  no other line was printed
    FAILED <reason>                 a path is refused, names a tracked file in another spelling, is not a file, is
                                    not there, or cannot be examined or read, or git could not list the repository's
                                    files

Exit status:
  0  the siblings were listed, none included
  1  a last line FAILED <reason>
  2  a usage error
"""

from __future__ import annotations

import sys
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "skills" / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import ast
import contextlib
import functools
import io
import re
import tokenize
from collections.abc import Callable, Iterator, Sequence

import file_presence
import hidden_comments
import markdown_sections
import python_reader
from flat_text import fact_line
from git_client import GitClient, GitError
from lessons_patterns import Refused, target_name
from path_containment import posix_within
from text_lines import text_lines

# The checkout this script belongs to, whose files the paths name.
REPOSITORY = Path(__file__).resolve().parents[4]
# The tracked files the sweep leaves out: the fixtures, whose scenarios hold Linux-only code on purpose, and the
# release record.
SWEEP_EXCLUDED = ("tests/fixtures", "docs/upgrade-notes.md")
# What names Linux alone in a Python branch's text: the system, a distribution and its package tools, and the
# Linux-only commands, paths, and Bash 4 forms a script would run there.
LINUX_TERMS = re.compile(
    r"\bLinux\b|\bdistribution(?:'s|s)?\b|\bapt(?:-get)?\b|\bdpkg\b|-printf\b|/proc/|\bxdg-open\b|\bsystemctl\b"
    r"|\$\{\w+(?:\^\^|,,)\}"
)
# What names Linux alone in a Markdown sentence: Linux as a case, or a Linux-only tool or path.
MARKDOWN_TERMS = re.compile(r"\b(?:[Oo]n|[Ff]or|[Ii]n) Linux\b|/proc/|\bxdg-open\b|\bsystemctl\b|\bapt-get\b|\bdpkg\b")
# What names macOS, so the text already covers it.
MACOS_TERMS = re.compile(r"\bmacOS\b|\bdarwin\b|\bHomebrew\b|\bbrew\b|\bMac\b", re.IGNORECASE)
WINDOWS_NAME = re.compile(r"\bWindows\b")
COMMAND_FORMS = re.compile(r"\bpython3\b|\bbin/")
SENTENCE_END = re.compile(r"(?<=[.;:])\s+")
# The comparisons that are a Windows test, by the value compared and what it is compared with.
WINDOWS_VALUES = {"sys.platform": "win32", "os.name": "nt"}
WINDOWS_NAMES = frozenset({"WINDOWS", "platform_support.WINDOWS"})
MACOS_VALUES = {"sys.platform": "darwin"}
MACOS_NAMES = frozenset({"MACOS", "platform_support.MACOS"})
# The decorators that skip a test, by whether they run it when their condition holds.
SKIP_WHEN = frozenset({"skipif", "skipIf"})
RUN_WHEN = frozenset({"skipUnless"})

PLATFORM_ALLOWED = {
    "/proc": "is a word of the patterns that find code and prose about Linux; nothing here opens the path",
}
LANGUAGE_READER_ALLOWED = {
    "markdown_facts": (
        "reads the code spans of one sentence of a block the blocks walk gives as prose, never a code block's line, "
        "so a span of a code block is never read as prose"
    ),
}

# One line's fact: its key, then its fields, which main prints through fact_line.
Fact = tuple[str, ...]


def platform_test(node: ast.expr, values: dict[str, str], names: frozenset[str]) -> bool | None:
    """True for a test that holds on the platform alone, False for one that holds off it alone, None for any other
    test: `<value> == "<platform>"` and `!=`, `<value>.startswith("<prefix>")`, a name of `names`, and each negated by
    `not`."""
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        inner = platform_test(node.operand, values, names)
        return None if inner is None else not inner
    text = ast.unparse(node)
    if text in names:
        return True
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], (ast.Eq, ast.NotEq)):
        compared = ast.unparse(node.left)
        value = node.comparators[0]
        if compared in values and isinstance(value, ast.Constant) and value.value == values[compared]:
            return isinstance(node.ops[0], ast.Eq)
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "startswith"
        and ast.unparse(node.func.value) in values
        and len(node.args) == 1
        and isinstance(node.args[0], ast.Constant)
        and isinstance(node.args[0].value, str)
        and values[ast.unparse(node.func.value)].startswith(node.args[0].value)
    ):
        return True
    return None


def windows_test(node: ast.expr) -> bool | None:
    return platform_test(node, WINDOWS_VALUES, WINDOWS_NAMES)


def _end(nodes: Sequence[ast.AST]) -> int:
    return max(getattr(node, "end_lineno", None) or getattr(node, "lineno", 0) for node in nodes)


def _else_start(lines: list[str], body_end: int, orelse: list[ast.stmt]) -> int:
    """The first line after an `if`'s `else:`, found from the line after its body's end."""
    for number in range(body_end + 1, orelse[0].lineno):
        if lines[number - 1].strip().startswith("else"):
            return number + 1
    return orelse[0].lineno


def branches(tree: ast.Module, lines: list[str]) -> Iterator[tuple[int, int, str]]:
    """Each branch of tree that covers every platform but Windows: its first and last line and its label."""
    for node in ast.walk(tree):
        if isinstance(node, (ast.If, ast.IfExp)):
            yield from _if_branch(node, lines)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            yield from _decorated_branch(node)


def _if_branch(node: ast.If | ast.IfExp, lines: list[str]) -> Iterator[tuple[int, int, str]]:
    holds = windows_test(node.test)
    test = ast.unparse(node.test)
    if holds is False:
        body = node.body if isinstance(node, ast.If) else [node.body]
        start = (node.test.end_lineno or node.lineno) + 1 if isinstance(node, ast.If) else node.body.lineno
        yield start, _end(body), test
    elif holds is True:
        if isinstance(node, ast.IfExp):
            yield node.orelse.lineno, _end([node.orelse]), f"else of {test}"
            return
        if not node.orelse:
            return
        chained = node.orelse[0]
        if (
            len(node.orelse) == 1
            and isinstance(chained, ast.If)
            and platform_test(chained.test, MACOS_VALUES, MACOS_NAMES) is not None
        ):
            return
        yield _else_start(lines, _end(node.body), node.orelse), _end(node.orelse), f"else of {test}"


def _decorated_branch(
    node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
) -> Iterator[tuple[int, int, str]]:
    for decorator in node.decorator_list:
        if not (isinstance(decorator, ast.Call) and decorator.args):
            continue
        name = decorator.func.attr if isinstance(decorator.func, ast.Attribute) else ast.unparse(decorator.func)
        holds = windows_test(decorator.args[0])
        if (name in SKIP_WHEN and holds is True) or (name in RUN_WHEN and holds is False):
            yield decorator.lineno, _end([node]), f"{name} {ast.unparse(decorator.args[0])}"


def _texts(tree: ast.Module, source: str) -> list[tuple[int, str]]:
    """Each string constant of tree and each comment of source, by its line, in the order the source holds them."""
    texts = [
        (node.lineno, node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]
    # Source python_reader parsed tokenizes too; a tokenizer that still stops leaves the comments unread.
    with contextlib.suppress(tokenize.TokenError, SyntaxError):
        texts += [
            (token.start[0], token.string)
            for token in tokenize.generate_tokens(io.StringIO(source).readline)
            if token.type == tokenize.COMMENT
        ]
    return sorted(texts, key=lambda text: text[0])


def _terms(texts: Sequence[str], pattern: re.Pattern[str]) -> list[str]:
    return list(dict.fromkeys(match.group() for text in texts for match in pattern.finditer(text)))


def python_facts(name: str, source: str) -> list[Fact]:
    try:
        tree = python_reader.parse(source, name)
    except python_reader.PythonRefused as error:
        return [("UNREAD", name, str(error))]
    lines = text_lines(source)
    texts = _texts(tree, source)
    facts: list[Fact] = []
    for first, last, test in sorted(branches(tree, lines)):
        held = [text for line, text in texts if first <= line <= last]
        terms = _terms(held, LINUX_TERMS)
        if terms and not any(MACOS_TERMS.search(text) for text in held):
            facts.append(("LINUX_ONLY", f"{name}:{first}-{last}", "branch", test, ", ".join(terms)))
    return facts


def markdown_facts(name: str, text: str) -> list[Fact]:
    # A comment GitHub hides becomes as many line ends as it holds, so every line after it keeps its number.
    kept: list[str] = []
    at = 0
    for start, end in hidden_comments.hidden_spans(text):
        kept += [text[at:start], "\n" * text.count("\n", start, end)]
        at = end
    lines = text_lines("".join([*kept, text[at:]]))
    facts: list[Fact] = []
    for block in markdown_sections.blocks(lines):
        if block.kind == markdown_sections.CODE:
            continue
        written = block.text(marker=False)
        if MACOS_TERMS.search(written):
            continue
        for sentence in SENTENCE_END.split(written):
            # A name in a code span, such as a job's, is no case, so terms and Windows are read outside them.
            prose = markdown_sections.without_code_spans(sentence)
            terms = _terms([prose], MARKDOWN_TERMS)
            if terms and (WINDOWS_NAME.search(prose) or COMMAND_FORMS.search(sentence)):
                facts.append(("LINUX_ONLY", f"{name}:{block.start + 1}", "sentence", ", ".join(terms), sentence))
    return facts


def file_facts(root: Path, name: str, swept: bool = False) -> list[Fact]:
    """The facts of the file `name`; Refused, naming it, for one that is not a file, is not there, or cannot be
    examined or read, except that a file the sweep reads, `swept`, that is not there holds nothing to pair: git lists a
    tracked file deleted from the working tree until the deletion is staged."""
    path = root / name
    try:
        present = file_presence.is_present(path)
    except file_presence.NotAFile:
        raise Refused(f"{name} is not a file") from None
    except OSError as error:
        raise Refused(f"{name} cannot be examined: {error.strerror or error}") from None
    if not present:
        if swept:
            return []
        raise Refused(f"{name} is not there")
    suffix = PurePosixPath(name).suffix.casefold()
    if suffix not in (".py", ".md"):
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        return [("UNREAD", name, str(error))]
    except OSError as error:
        raise Refused(f"{name} cannot be read: {error.strerror or error}") from None
    return python_facts(name, text) if suffix == ".py" else markdown_facts(name, text)


def listing(root: Path, names: Sequence[str], tracked: Callable[[], Sequence[str]] | None = None) -> list[Fact]:
    """The fact of every line the lister prints for the paths `names` in the repository at `root`, or, with none, for
    every tracked Python and Markdown file outside SWEEP_EXCLUDED that is there; `tracked` lists the tracked files,
    git's `ls-files` by default. Refused for a path given that is refused, names a tracked file in another spelling,
    is not a file, or is not there, for a file that cannot be examined or read, and GitError when git cannot list the
    files."""
    # The tracked files, listed once: each path given is compared with them, and with none they are what is read.
    lister = functools.cache(tracked or (lambda: GitClient().names(["ls-files"], directory=root)))
    if names:
        targets = list(dict.fromkeys(target_name(root, name, lister) for name in names))
    else:
        targets = sorted(
            name
            for name in lister()
            if PurePosixPath(name).suffix.casefold() in (".py", ".md")
            and not any(posix_within(name, place) for place in SWEEP_EXCLUDED)
        )
    facts = [fact for name in targets for fact in file_facts(root, name, swept=not names)]
    return facts or [("NOTHING_PAIRED",)]


def main(
    argv: Sequence[str] | None = None, root: Path = REPOSITORY, tracked: Callable[[], Sequence[str]] | None = None
) -> int:
    parser = argparse.ArgumentParser(description="List the branches and sentences that name Linux alone.")
    parser.add_argument("paths", nargs="*", metavar="path", help="a file to read, from the top; none reads them all")
    options = parser.parse_args(argv)
    try:
        facts = listing(root, options.paths, tracked)
    except Refused as error:
        print(fact_line("FAILED", error))
        return 1
    except GitError as error:
        print(fact_line("FAILED", f"git cannot list the repository's files: {error}"))
        return 1
    for fact in facts:
        print(fact_line(*fact))
    return 0


if __name__ == "__main__":
    run_main(main)
