"""Shell and PowerShell targets: tokens in shipped Bash and PowerShell, ShellCheck on skill scripts and Markdown
Bash fences, and PSScriptAnalyzer on .ps1 files and PowerShell fences.
"""

from __future__ import annotations

import ast
import itertools
import os
import re
import tempfile
import unittest
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import file_presence
import frontmatter
import whole_number
from bash_syntax import (
    COMMAND_OPENERS,
    BashSyntaxError,
    Command,
    CommandList,
    FunctionDefinition,
    HereDocument,
    If,
    Lexer,
    Operator,
    Pipeline,
    Simple,
    Word,
    builtin_words,
    command_bodies,
    command_words,
    every_command,
    expanded_words,
    here_documents,
    parse,
    settled_text,
    source_lines,
)
from command_wrappers import UNREAD_PART, UNREAD_PROGRAM, bash_program, find_actions, unwrapped
from git_subcommands import names_no_program
from job_pool import refuse_termination, run_process
from path_containment import posix_within
from shell_home import user_modules_environment
from skill_scripts import PYTHON_NAMES
from text_lines import LINE_BREAK, LINE_FEED, line_index, line_starts, program_lines
from toolchain import (
    VALIDATION_FLOORS,
    bash_syntax_job,
    find_git_bash,
    find_psscriptanalyzer,
    find_shellcheck,
    powershell_json,
    shellcheck_job,
    shellcheck_output,
)
from validation_support import (
    REPOSITORY_ROOT,
    TEMPLATE_TOKEN,
    find_fences,
    is_shell_script,
    is_test_script,
    nothing_read,
    prose_code_spans,
    python_trees,
    relative,
    repository_files,
    repository_skill_directories,
    under,
)

from deployer import config, platform_support, render, tools

SHELL_LABELS = {"shell": "Bash", "powershell": "PowerShell"}
POWERSHELL_ESCAPE = "`"
# The finder whose result runs each context's rendered script, called as a function or a method.
SHELL_FINDERS = {"find_bash": "shell", "find_pwsh": "powershell", "find_powershell": "powershell"}
SHELL_WORD_BREAKS = " \t\n;|&()"
# What _bash_tokens writes in each token's place before the grammar reads the text: plain word characters, as a value
# that needs no quoting renders, numbered by the token's place among the text's tokens, so each one the grammar gives
# back is placed where the value would stand.
TOKEN_MARKER = re.compile(r"TEMPLATE_TOKEN_([0-9]+)_")
# Python named by hand, as a word of its own, where a shipped skill writes {{PYTHON}} so that the command renders as the
# platform names it: python on Windows and python3 elsewhere. Python is read by any name skill_scripts' PYTHON_NAMES
# gives, in any case and with or without .exe, as `Python3`, `python3.12`, `python.exe`, and `py`, since each runs on
# some machines and not others.
HAND_WRITTEN_PYTHON = rf"(?:{PYTHON_NAMES})(?:\.exe)?"
HAND_WRITTEN_INTERPRETER = re.compile(rf"(?<![\w./{{}}-]){HAND_WRITTEN_PYTHON}(?![\w./}}-])", re.IGNORECASE)
# An inline code span in a shipped skill's Markdown prose that runs Python named by hand: the interpreter, its options,
# then what it runs. A span naming the interpreter or an option alone, such as `python -c`, names no command.
HAND_WRITTEN_SPAN_COMMAND = re.compile(rf"\s*{HAND_WRITTEN_PYTHON}(?:\s+-\S*)*\s+[^-\s]", re.IGNORECASE)
INTERPRETER_DOC = '"Template values" in docs/adding-a-skill.md'
# A token config.OPTIONAL_VARIABLES lets render empty, quoted as a word of its own. Windows PowerShell 5.1 drops an
# empty argument, so the option before it takes the next one; joined to its option, as --name="{{TOKEN}}", the
# word is never empty.
LONE_OPTIONAL_TOKEN = re.compile(
    r"(?<![^ \t\n;|&()])([\"'])\{\{(" + "|".join(config.OPTIONAL_VARIABLES) + r")\}\}\1(?![^ \t\n;|&()])"
)


# Commands whose program the commands reader cannot read, by the scope that starts them, and why.
COMMANDS_ALLOWED = {
    "run_bash_suite": "starts the Git Bash toolchain.find_git_bash located",
}


def _shell_units(path: Path) -> list[tuple[str, int, str]]:
    """A shipped file's Bash and PowerShell as (context, first line, text), classified as the deployer renders it. A
    fence left open runs to the end of what holds it, so its commands reach every check; unclosed_fence_problems
    reports it. Each line of a fence is read as CommonMark gives it to the fence's content, without the indentation
    of the fence and of the list items that hold it, so an indented fence's here-document closes at its delimiter,
    and a column a check reports counts from the content's start. A stated limit: a `console` fence is read whole, its
    prompts and output included, where the renderer reads a session's commands alone through markdown_sections'
    session_commands; no Markdown in the repository holds a `console` fence, and one read so is held to more checks,
    not fewer."""
    context = render.SUFFIX_CONTEXT.get(path.suffix.casefold())
    text = path.read_text(encoding="utf-8", errors="replace")
    if context in SHELL_LABELS:
        return [(context, 1, text)]
    if context != "markdown":
        return []
    lines = LINE_BREAK.split(text)
    return [
        (
            render.fence_context(fence),
            fence.opener + 2,
            "\n".join(fence.content(lines[index]) for index in fence.body()),
        )
        for fence in find_fences(lines)
        if render.fence_context(fence) in SHELL_LABELS
    ]


def markdown_read(root: Path, path: Path) -> bool:
    """Whether the fence policies read a file: Markdown outside tests/fixtures, which are other trees."""
    return path.suffix.casefold() == ".md" and not path.relative_to(root).as_posix().startswith("tests/fixtures/")


def unclosed_fence_problems(root: Path, files: list[Path]) -> list[str]:
    """Report each fence a Markdown file opens and never closes, outside tests/fixtures, which are other trees.

    One left open runs to the end of what holds it, so GitHub shows the rest of the file as code and every reader of
    fences reads it as the fence's body, which is rarely what its author meant.
    """
    read = [
        path
        for path in sorted(files, key=lambda found: found.relative_to(root).as_posix())
        if markdown_read(root, path)
    ]
    if not read:
        return [nothing_read("Markdown file outside tests/fixtures", "unclosed fence")]
    problems: list[str] = []
    for path in read:
        name = path.relative_to(root).as_posix()
        lines = LINE_BREAK.split(path.read_text(encoding="utf-8", errors="replace"))
        problems += [
            f"{name}:{fence.opener + 1} opens a {fence.language or 'plain'} fence it never closes; close it"
            for fence in find_fences(lines)
            if fence.closer is None
        ]
    return problems


def unknown_fence_label_problems(root: Path, files: list[Path]) -> list[str]:
    """Report each fence a Markdown file opens under a label the deployer reads as neither a language nor text, and
    each with no label, outside tests/fixtures, which are other trees.

    The deployer refuses a token in such a fence, and every check that reads fences by their language passes it by,
    ShellCheck, PSScriptAnalyzer, and the rules for executable fences among them, so a fence a reader runs would reach
    no check under a label none of them knows.
    """
    read = [
        path
        for path in sorted(files, key=lambda found: found.relative_to(root).as_posix())
        if markdown_read(root, path)
    ]
    if not read:
        return [nothing_read("Markdown file outside tests/fixtures", "unknown fence label")]
    problems: list[str] = []
    for path in read:
        name = path.relative_to(root).as_posix()
        lines = LINE_BREAK.split(path.read_text(encoding="utf-8", errors="replace"))
        problems += [
            f"{name}:{fence.opener + 1} opens "
            + (
                f"a {fence.language} fence, a label the deployer reads"
                if fence.language
                else "a fence with no label, which the deployer reads"
            )
            + " as neither a language nor text; label it with the language it holds, or text"
            for fence in find_fences(lines)
            if render.fence_context(fence) == render.UNKNOWN_FENCE
        ]
    return problems


def _shell_tokens(text: str, context: str) -> list[tuple[int, str, bool | None]]:
    """Each token outside a comment, as (line offset, name, whether it sits inside quotes), in the order the text holds
    them: Bash's as _bash_tokens reads them, and PowerShell's as _powershell_tokens does. Raises BashSyntaxError for
    Bash the grammar refuses."""
    return _bash_tokens(text) if context == "shell" else _powershell_tokens(text)


def _bash_tokens(text: str) -> list[tuple[int, str, bool | None]]:
    """Each token of a Bash text outside a comment, read through ejryan89-skill-core's bash_syntax, the repository's
    one Bash grammar, as (line offset, name, whether it sits inside quotes). A token is quoted when every character of
    it stands inside single or double quotes in its word, wherever Bash reads that word: a command's, an assignment's,
    a redirection's, a case's or a loop's, in a substitution's command too, and inside a `${ }` expansion when the
    expansion is quoted; an escape before it quotes only its first character, so it is not. A here-document's body is
    data that no word splitting reaches, so a token in its text is quoted; one in a substitution the body runs is read
    in that substitution's command. A token that stands where the grammar keeps no text of its own, in a `$'...'`
    string that holds an escape, an array assignment's value, arithmetic, or a function's name, or in an unquoted
    `${ }` expansion, whose own quotes the grammar does not keep, is None, which validation cannot judge. Each token
    is read where a value that needs no quoting would stand, TOKEN_MARKER, so a token joined to a `$NAME` before it
    is read as part of the name, as Bash reads the rendered value, and is None too. A stated limit: a token in a `${ }`
    expansion's parameter name, index, or `!` or `#` prefix, as `"${{{X}}:-a}"`, `"${!{{X}}}"`, `"${#{{X}}}"`, or
    `"${Y[{{X}}]}"`, is read as quoted, though a value with a space breaks it; no skill writes one. Raises
    BashSyntaxError for Bash the grammar refuses, and for text that already holds a TOKEN_MARKER."""
    if TOKEN_MARKER.search(text):
        raise BashSyntaxError("it holds text of the form validation marks each token with")
    places = itertools.count()
    marked = TEMPLATE_TOKEN.sub(lambda _: f"TEMPLATE_TOKEN_{next(places)}_", text)
    placed: dict[int, tuple[int, bool | None]] = {}
    for command in every_command(marked):
        for word in expanded_words(command):
            for index, rank, verdict in _word_markers(word):
                if placed.get(index, (3, False))[0] > rank:
                    placed[index] = (rank, verdict)
        for document in here_documents(command):
            for marker in TOKEN_MARKER.finditer(document.body):
                placed.setdefault(_marker_place(marker), (2, True))
    tree = parse(marked)
    # Bash ends a line at LF alone; each token's line is found over the starts, read once.
    starts = line_starts(text, LINE_FEED)
    found: list[tuple[int, str, bool | None]] = []
    for index, token in enumerate(TEMPLATE_TOKEN.finditer(text)):
        if index in placed:
            quoted: bool | None = placed[index][1]
        elif _in_comment(marked, f"TEMPLATE_TOKEN_{index}_", tree):
            continue
        else:
            quoted = None
        found.append((line_index(starts, token.start()), token.group(1), quoted))
    return found


def _in_comment(marked: str, marker: str, tree: CommandList) -> bool:
    """Whether the grammar reads nothing where a marker stands, so it is in a comment: the text without it reads as the
    same tree. Text that no longer reads without it, as a function named by the token alone, holds it as code."""
    try:
        return parse(marked.replace(marker, "", 1)) == tree
    except BashSyntaxError:
        return False


def _marker_place(marker: re.Match[str]) -> int:
    """The place among the text's tokens a TOKEN_MARKER names."""
    return whole_number.read(marker.group(1), BashSyntaxError("a token marker names no place"))


def _word_markers(word: Word) -> Iterator[tuple[int, int, bool | None]]:
    """Each token marker a Bash word holds, as (its index, how near the word's own text it stands, whether every
    character of it is quoted): 0 in a run of the word's literal text, which breaks at each expansion, and 1 in a
    `${ }` expansion's text, whose own substitutions the grammar reads as commands: quoted when the expansion is, and
    None, which validation cannot judge, when it is not, since the grammar keeps no quotes of the expansion's own."""
    runs: list[list[tuple[str, bool]]] = [[]]
    for part in word.parts:
        if part.kind == "text":
            runs[-1] += [(character, part.quoted) for character in part.text]
            continue
        runs.append([])
        # A marker in a parameter's name, as `"$Y{{X}}"` gives, is no value of its own once rendered, quoted or not.
        quoted = True if part.quoted and part.kind != "parameter" else None
        yield from ((_marker_place(marker), 1, quoted) for marker in TOKEN_MARKER.finditer(part.text))
    for run in runs:
        for marker in TOKEN_MARKER.finditer("".join(character for character, _ in run)):
            yield _marker_place(marker), 0, all(quoted for _, quoted in run[marker.start() : marker.end()])


def _powershell_tokens(text: str) -> list[tuple[int, str, bool | None]]:
    """Each token of a PowerShell text outside a comment, as (line offset, name, whether it sits inside quotes), read
    one character at a time: a backtick escapes the character after it outside single quotes, and a `#` that starts a
    word outside quotes starts a comment."""
    found: list[tuple[int, str, bool | None]] = []
    quote: str | None = None
    line = 0
    word_start = True
    index = 0
    while index < len(text):
        token = TEMPLATE_TOKEN.match(text, index)
        if token:
            found.append((line, token.group(1), quote is not None))
            index = token.end()
            word_start = False
            continue
        char = text[index]
        if char == POWERSHELL_ESCAPE and quote != "'":
            following = text[index + 1 : index + 2]
            # An escape before a token does not quote the value the token renders to.
            if following and not TEMPLATE_TOKEN.match(text, index + 1):
                line += following == "\n"
                index += 2
                word_start = False
                continue
        elif quote is None and char == "#" and word_start:
            end = text.find("\n", index)
            index = len(text) if end < 0 else end
            continue
        elif quote is None and char in "'\"":
            quote = char
        elif char == quote:
            quote = None
        line += char == "\n"
        word_start = quote is None and char in SHELL_WORD_BREAKS
        index += 1
    return found


def _lone_optional_tokens(text: str) -> list[tuple[int, str]]:
    """Each token that may render empty quoted as a word of its own, as (line offset, name)."""
    starts = line_starts(text, LINE_FEED)
    return [(line_index(starts, lone.start()), lone.group(2)) for lone in LONE_OPTIONAL_TOKEN.finditer(text)]


def _called(node: ast.AST) -> str:
    """The name a call calls, as a function or a method, or "" for anything else."""
    if not isinstance(node, ast.Call):
        return ""
    function = node.func
    return (
        function.attr if isinstance(function, ast.Attribute) else function.id if isinstance(function, ast.Name) else ""
    )


def _single_assignments(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[tuple[str, ast.expr]]:
    return [
        (node.targets[0].id, node.value)
        for node in ast.walk(function)
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
    ]


def _spaced_value(value: ast.expr) -> bool:
    """Whether an expression is built from a literal holding a space, other than a template that carries a token."""
    return any(
        isinstance(part, ast.Constant)
        and isinstance(part.value, str)
        and " " in part.value
        and not TEMPLATE_TOKEN.search(part.value)
        for part in ast.walk(value)
    )


def _runs(value: ast.expr, finders: dict[str, str]) -> str | None:
    """The context whose finder starts a run_tool call, as its first argument's first item, or None."""
    if _called(value) != "run_tool" or not isinstance(value, ast.Call) or not value.args:
        return None
    command = value.args[0]
    first = command.elts[0] if isinstance(command, (ast.List, ast.Tuple)) and command.elts else None
    if isinstance(first, ast.Name):
        return finders.get(first.id)
    return SHELL_FINDERS.get(_called(first)) if first is not None else None


def _spaced_runs(function: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    """The contexts in which a test runs a rendered result and asserts its output against a value with a space."""
    assignments = _single_assignments(function)
    finders = {name: SHELL_FINDERS[_called(value)] for name, value in assignments if _called(value) in SHELL_FINDERS}
    spaced = {name for name, value in assignments if _spaced_value(value)}
    runs = {name: context for name, value in assignments if (context := _runs(value, finders))}
    contexts: set[str] = set()
    for node in ast.walk(function):
        if _called(node) in {"assertEqual", "assertIn"} and isinstance(node, ast.Call) and len(node.args) >= 2:
            first, second = ({part.id for part in ast.walk(arg) if isinstance(part, ast.Name)} for arg in node.args[:2])
            for ran, against in ((first, second), (second, first)):
                if against & spaced:
                    contexts |= {runs[name] for name in ran & set(runs)}
    return contexts


def _literal_tokens(function: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    """The tokens a function's string literals carry, its docstring and comments aside."""
    docstring = ast.get_docstring(function, clean=False)
    return {
        token
        for node in ast.walk(function)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value != docstring
        for token in TEMPLATE_TOKEN.findall(node.value)
    }


def _executed_shell_tokens(root: Path, unreadable: list[str]) -> set[tuple[str, str]]:
    """The (context, token) pairs a tests/deployer test named *with_spaces* renders and executes with a spaced value.

    The test function carries the token in a string literal, binds a value built from a literal with a space, runs
    the rendered result with that context's finder through run_tool, and asserts the run's output against that value.
    """
    executed: set[tuple[str, str]] = set()
    suites = [path for path in file_presence.matching(root / "tests" / "deployer", "*.py") if is_test_script(path)]
    for _, _, tree in python_trees(suites, root, unreadable):
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not node.name.startswith("test_") or "with_spaces" not in node.name:
                continue
            executed |= {(context, token) for context in _spaced_runs(node) for token in _literal_tokens(node)}
    return executed


def shell_token_problems(root: Path) -> list[str]:
    """Report a token in shipped Bash or PowerShell outside quotes, one that may render empty as an argument of its
    own, or one with no execution fixture in that language.

    "Template values" in docs/adding-a-skill.md keeps tokens quoted in executable content, and CLAUDE.md asks for a
    rendered execution fixture with representative values containing spaces.
    """
    unquoted: list[str] = []
    first: dict[tuple[str, str], tuple[str, int]] = {}
    files = sorted(
        (
            path
            for path in file_presence.matching(root / "skills", "**/*")
            if render.SUFFIX_CONTEXT.get(path.suffix.casefold()) in {*SHELL_LABELS, "markdown"}
            and file_presence.is_present(path, other_is_absent=True)
        ),
        key=lambda path: path.relative_to(root).as_posix(),
    )
    if not files:
        return [nothing_read("shipped shell script or Markdown", "shell token")]
    for path in files:
        name = path.relative_to(root).as_posix()
        for context, start, text in _shell_units(path):
            unquoted += [
                f"{name}:{start + offset} passes {{{{{token}}}}} as an argument of its own in {SHELL_LABELS[context]}, "
                "which Windows PowerShell drops when the value is empty; join it to its option, as "
                f'--name="{{{{{token}}}}}"'
                for offset, token in _lone_optional_tokens(text)
            ]
            try:
                tokens = _shell_tokens(text, context)
            except BashSyntaxError as error:
                unquoted.append(
                    f"{name}:{start} holds Bash validation cannot read ({error}), so its tokens cannot be judged; "
                    "write it as Bash reads it"
                )
                continue
            for offset, token, quoted in tokens:
                line = start + offset
                if quoted is None:
                    unquoted.append(
                        f"{name}:{line} has {{{{{token}}}}} where validation cannot read whether Bash quotes it; "
                        "write it in a quoted word of a command"
                    )
                # An interpreter is a command word from a fixed set, so it renders unquoted, as a command must.
                elif not quoted and token not in config.INTERPRETER_VARIABLES:
                    unquoted.append(f"{name}:{line} has {{{{{token}}}}} outside quotes in {SHELL_LABELS[context]}")
                first.setdefault((context, token), (name, line))
    executed = _executed_shell_tokens(root, unquoted)
    missing = sorted(
        (name, line, token, context)
        for (context, token), (name, line) in first.items()
        if (context, token) not in executed
    )
    return unquoted + [
        f"{name}:{line} carries {{{{{token}}}}} in {SHELL_LABELS[context]}, but no tests/deployer test named "
        "*with_spaces* renders and executes it there"
        for name, line, token, context in missing
    ]


def _prose_code_spans(path: Path) -> list[tuple[int, str]]:
    """Each inline code span outside a Markdown file's fences, as (line number, text)."""
    lines = LINE_BREAK.split(path.read_text(encoding="utf-8", errors="replace"))
    return [(index + 1, span) for index, span in prose_code_spans(lines)]


def interpreter_problems(root: Path) -> list[str]:
    """Report Python named by hand in a shipped skill's Markdown Bash or PowerShell, in a code span of its prose that
    runs it, or in a shell grant of its allowed-tools, where {{PYTHON}} belongs so that the command and the grant render
    as the platform names Python.

    A script under scripts/ runs from the checkout in its suite, unrendered, so it names the interpreter itself.
    """
    problems: list[str] = []
    paths = sorted(
        file_presence.matching(root / "skills", "**/*.md"), key=lambda found: found.relative_to(root).as_posix()
    )
    if not paths:
        return [nothing_read("shipped skill's Markdown", "interpreter")]
    for path in paths:
        name = path.relative_to(root).as_posix()
        for context, start, text in _shell_units(path):
            for offset, line in enumerate(text.split("\n")):
                if HAND_WRITTEN_INTERPRETER.search(line):
                    problems.append(
                        f"{name}:{start + offset} names Python by hand in {SHELL_LABELS[context]}; write "
                        f"{{{{PYTHON}}}}; see {INTERPRETER_DOC}"
                    )
        problems += [
            f"{name}:{number} names Python by hand in the code span `{span}`; write {{{{PYTHON}}}}; "
            f"see {INTERPRETER_DOC}"
            for number, span in _prose_code_spans(path)
            if HAND_WRITTEN_SPAN_COMMAND.match(span)
        ]
        if path.name != "SKILL.md":
            continue
        try:
            value = frontmatter.parse(frontmatter.document_text(path)).value(frontmatter.ALLOWED_TOOLS_KEY)
        except frontmatter.LoneCarriageReturnError as error:
            # Refused for Codex, so its grants are read by no reader here: named, never passed unchecked.
            problems.append(f"{name}: its allowed-tools cannot be checked for Python named by hand: {error}")
            continue
        except frontmatter.FrontmatterError:
            continue  # skill_layout names a frontmatter the reader refuses otherwise
        try:
            grants = frontmatter.allowed_grants(value)
        except frontmatter.FrontmatterError as error:
            problems.append(f"{name}: its allowed-tools cannot be checked for Python named by hand: {error}")
            continue
        problems += [
            f"{name} grants {grant}, which names Python by hand; write {{{{PYTHON}}}}; see {INTERPRETER_DOC}"
            for grant in grants
            if grant.startswith(("Bash(", "PowerShell(")) and HAND_WRITTEN_INTERPRETER.search(grant)
        ]
    return problems


def run_bash_suite(target: str) -> None:
    """Start a Bash suite as Git Bash's own program, from the repository root, with no shell above it.

    Windows ends a Git Bash process on a CI runner now and then with 0x80000004, and a Bash above the suite's reads that
    end as exit 0 or reports only its low byte, 4, so the runner would see a pass or an unnamed exit. Started directly,
    the suite's own status reaches the runner, which names a termination as one.
    """
    run_process([find_git_bash(), target])


def shell_script_targets(root: Path) -> list[Path]:
    """Every Bash script under skills/, and under each repository skill's scripts/."""
    scripts = [
        path
        for path in file_presence.matching(root / "skills", "**/*")
        if file_presence.is_present(path, other_is_absent=True) and is_shell_script(path)
    ]
    for skill in repository_skill_directories(root):
        scripts += [
            path
            for path in file_presence.matching(skill / "scripts", "**/*")
            if file_presence.is_present(path, other_is_absent=True) and is_shell_script(path)
        ]
    return sorted(scripts, key=lambda path: path.relative_to(root).as_posix().casefold())


def static_shell_check() -> None:
    scripts = shell_script_targets(REPOSITORY_ROOT)
    if not scripts:
        raise AssertionError("No shell scripts were found to validate.")
    shellcheck = find_shellcheck()
    if shellcheck is None:
        raise AssertionError(f"ShellCheck was not found: {platform_support.install_hint('ShellCheck')}")
    # Each syntax check and ShellCheck start as their own programs, with no shell above them, for the reason
    # run_bash_suite gives: a Bash above a child that Windows ends reads that end as exit 0, so `set -e` went on and an
    # ended check passed. Started directly, each one's own status reaches the runner, which names a termination.
    bash = find_git_bash()
    for path in scripts:
        bash_syntax_job(bash, relative(path))
    shellcheck_job(shellcheck, "--severity=warning", *(relative(path) for path in scripts))


# PSScriptAnalyzer reads every .ps1 under these roots, and every PowerShell fence in Markdown outside tests/.
SCRIPT_ANALYZER_ROOTS = ("tools", "tests", "skills", ".claude/skills")
# Reads the targets from the JSON file PSSA_TARGETS names and prints one JSON array of Warning and Error findings.
# Given no settings, PSScriptAnalyzer reads a PSScriptAnalyzerSettings.psd1 beside a file it is given, or in the
# working folder for a fence's text, which could turn its rules off; -Settings @{} keeps every rule on.
SCRIPT_ANALYZER_RUN = (
    "$ErrorActionPreference = 'Stop'; "
    "[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); "
    "Import-Module PSScriptAnalyzer -MinimumVersion $env:PSSA_FLOOR; "
    "$targets = @(Get-Content -LiteralPath $env:PSSA_TARGETS -Raw -Encoding utf8 | ConvertFrom-Json); "
    "$found = [Collections.Generic.List[object]]::new(); "
    "for ($index = 0; $index -lt $targets.Count; $index++) { "
    "$target = $targets[$index]; "
    "$source = if ($null -ne $target.path) { @{ Path = $target.path } } else { @{ ScriptDefinition = $target.text } }; "
    "foreach ($record in Invoke-ScriptAnalyzer @source -Settings @{} -Severity Warning, Error) { "
    "$found.Add([ordered]@{ target = $index; line = $record.Line; rule = $record.RuleName; "
    'severity = "$($record.Severity)"; message = $record.Message }) } }; '
    "[Console]::Out.WriteLine((ConvertTo-Json -InputObject $found.ToArray() -Compress -Depth 3))"
)


@dataclass(frozen=True)
class PowerShellTarget:
    """A .ps1 file (path) or a PowerShell fence (text) for PSScriptAnalyzer, named by where its first line sits."""

    name: str
    first_line: int
    path: Path | None
    text: str | None


def powershell_targets(root: Path, files: list[Path]) -> list[PowerShellTarget]:
    """Every .ps1 under SCRIPT_ANALYZER_ROOTS, and every non-empty PowerShell fence in Markdown outside tests/."""
    targets: list[PowerShellTarget] = []
    for path in sorted(files, key=lambda path: path.relative_to(root).as_posix()):
        name = path.relative_to(root).as_posix()
        suffix = path.suffix.casefold()
        if suffix == ".ps1" and any(posix_within(name, top, strict=True) for top in SCRIPT_ANALYZER_ROOTS):
            targets.append(PowerShellTarget(name, 1, path, None))
        elif suffix == ".md" and not name.startswith("tests/"):
            targets += [
                PowerShellTarget(name, start, None, text)
                for context, start, text in _shell_units(path)
                if context == "powershell" and text.strip()
            ]
    return targets


def script_analyzer_check(root: Path, files: list[Path]) -> None:
    """Fail, naming each finding by file, line, and rule, when PSScriptAnalyzer warns on any PowerShell target."""
    if find_psscriptanalyzer() is None:
        raise AssertionError(f"PSScriptAnalyzer was not found: {platform_support.install_hint('PSScriptAnalyzer')}")
    targets = powershell_targets(root, files)
    if not targets:
        raise AssertionError(nothing_read("PowerShell script or fence", "PSScriptAnalyzer"))
    findings = powershell_json(
        SCRIPT_ANALYZER_RUN,
        [{"path": str(target.path) if target.path else None, "text": target.text} for target in targets],
        "PSSA_TARGETS",
        "PSScriptAnalyzer could not run",
        # The data folder the shell's pwsh reads, so a module installed for the current user loads (shell_home.py).
        {
            "PSSA_FLOOR": tools.format_version(VALIDATION_FLOORS["PSScriptAnalyzer"]),
            **user_modules_environment(os.environ),
        },
    )
    if findings:
        reported = [
            f"  {targets[finding['target']].name}:{targets[finding['target']].first_line + finding['line'] - 1}: "
            f"{finding['rule']} ({finding['severity']}): {finding['message']}"
            for finding in findings
        ]
        raise AssertionError(
            "PSScriptAnalyzer found these Warning and Error diagnostics. Fix each at its cause; never suppress one "
            'with SuppressMessageAttribute or a settings file (CLAUDE.md, "Required validation"):\n'
            + "\n".join(reported)
        )


def static_powershell_check(root: Path = REPOSITORY_ROOT) -> None:
    script_analyzer_check(root, repository_files(root))


# ShellCheck reads every Bash fence in Markdown outside these roots: Markdown under skills/ is rendered and checked at
# deployment, with its tokens substituted, and tests/ holds fixtures.
MARKDOWN_SHELL_EXCLUDED_ROOTS = ("skills", "tests")


@dataclass(frozen=True)
class BashFence:
    """A Bash fence in Markdown, named by its file and the line its body starts on."""

    name: str
    first_line: int
    text: str


def markdown_shell_targets(root: Path, files: list[Path]) -> list[BashFence]:
    """Every non-empty Bash fence in Markdown outside MARKDOWN_SHELL_EXCLUDED_ROOTS, a fence left open included, which
    runs to the end of its file as _shell_units reads it."""
    targets: list[BashFence] = []
    for path in sorted(files, key=lambda path: path.relative_to(root).as_posix()):
        name = path.relative_to(root).as_posix()
        if path.suffix.casefold() != ".md" or name.split("/")[0] in MARKDOWN_SHELL_EXCLUDED_ROOTS:
            continue
        targets += [
            BashFence(name, start, text)
            for context, start, text in _shell_units(path)
            if context == "shell" and text.strip()
        ]
    return targets


INT_PARSE_ALLOWED = {
    "markdown_shell_check": "ShellCheck writes each warning's line number",
}


def markdown_shell_check(root: Path, files: list[Path]) -> None:
    """Fail, naming each finding by file, line, and code, when ShellCheck warns on a Bash fence in Markdown.

    Each fence is checked as a fragment under the header deployer/render.py gives the command examples it extracts,
    the one sanctioned suppression (CLAUDE.md, "Required validation").
    """
    shellcheck = find_shellcheck()
    if shellcheck is None:
        raise AssertionError(f"ShellCheck was not found: {platform_support.install_hint('ShellCheck')}")
    targets = markdown_shell_targets(root, files)
    if not targets:
        raise AssertionError(nothing_read("Bash fence in Markdown", "Markdown ShellCheck"))
    header_lines = render.SHELLCHECK_HEADER.count("\n")
    with tempfile.TemporaryDirectory(prefix="markdown-shellcheck-") as directory:
        fragments: dict[str, BashFence] = {}
        for index, target in enumerate(targets):
            path = Path(directory) / f"{index}.sh"
            path.write_text(f"{render.SHELLCHECK_HEADER}{target.text}\n", encoding="utf-8", newline="\n")
            fragments[platform_support.normalize(path)] = target
        options = ("--format=gcc", "--severity=warning", *fragments)
        check = render.shellcheck_command(shellcheck, *options)
        result = shellcheck_output(shellcheck, *options)
    refuse_termination(check, result.returncode, result.output)
    if result.returncode == 0:
        return
    reported: list[str] = []
    for line in program_lines(result.output):
        found = next((path for path in fragments if line.startswith(f"{path}:")), None)
        position = re.match(r":(\d+)(:.*)$", line[len(found) :]) if found else None
        if found is None or position is None:
            reported.append(f"  {line}")
            continue
        target = fragments[found]
        reported.append(
            f"  {target.name}:{target.first_line + int(position.group(1)) - header_lines - 1}{position.group(2)}"
        )
    raise AssertionError(
        "ShellCheck found these warnings in Bash fences in Markdown. Fix each at its cause; never suppress one "
        '(CLAUDE.md, "Required validation"):\n' + "\n".join(reported)
    )


def static_markdown_shell_check(root: Path = REPOSITORY_ROOT) -> None:
    markdown_shell_check(root, repository_files(root))


LANGUAGE_READER_ALLOWED = {
    "SHELLCHECK_DISABLE": "finds a ShellCheck directive's `#` wherever it stands in a Bash line, which fails closed, "
    "not a Markdown ATX heading",
}
# A ShellCheck directive that disables a check, wherever it stands on its line, since ShellCheck reads one after `{`,
# `then`, or `(` as the next command's; a `#` that opens no comment, as inside a quoted word, is refused alike, which
# fails closed. The header deployer/render.py adds to the command examples it extracts is the one sanctioned
# suppression, and it lives in that Python module, never in a Bash file or fence.
SHELLCHECK_DISABLE = re.compile(r"#[ \t]*shellcheck[ \t][^\n]*\bdisable[ \t]*=", re.IGNORECASE)
# PSScriptAnalyzer's suppression attribute, under any of the names PowerShell resolves to it, wherever it stands in an
# attribute list: first after the bracket, or after another attribute and a comma, on the same line or the next.
SUPPRESS_MESSAGE = re.compile(r"\bSuppressMessage(?:Attribute)?\s*\(", re.IGNORECASE)
# Configuration files ShellCheck and PSScriptAnalyzer find on their own, which could disable a rule for every file.
SHELL_CONFIGURATION_FILES = frozenset({".shellcheckrc", "shellcheckrc", "psscriptanalyzersettings.psd1"})


# The files whose shell units the suppression policy reads.
SHELL_SUPPRESSION_SUFFIXES = frozenset({".sh", ".bash", ".ps1", ".md"})


def shell_suppression_problems(root: Path, files: list[Path]) -> list[str]:
    """Each ShellCheck disable directive in a Bash file or a Markdown Bash fence, each SuppressMessageAttribute in a
    .ps1 file or a Markdown PowerShell fence, and each ShellCheck or PSScriptAnalyzer configuration file."""
    if not any(
        path.name.casefold() in SHELL_CONFIGURATION_FILES or path.suffix.casefold() in SHELL_SUPPRESSION_SUFFIXES
        for path in files
    ):
        return [nothing_read("shell, PowerShell, or Markdown file or shell check configuration", "shell suppression")]
    found: list[str] = []
    for path in sorted(files, key=lambda path: path.relative_to(root).as_posix()):
        name = path.relative_to(root).as_posix()
        if path.name.casefold() in SHELL_CONFIGURATION_FILES:
            found.append(f"{name} configures {'ShellCheck' if 'shellcheck' in path.name else 'PSScriptAnalyzer'}")
            continue
        if path.suffix.casefold() not in SHELL_SUPPRESSION_SUFFIXES:
            continue
        for context, start, text in _shell_units(path):
            pattern, what = (
                (SHELLCHECK_DISABLE, "a ShellCheck disable directive")
                if context == "shell"
                else (SUPPRESS_MESSAGE, "SuppressMessageAttribute")
            )
            # A unit's lines end at LF alone; each suppression's line is found over the starts, read once.
            starts = line_starts(text, LINE_FEED)
            found += [
                f"{name}:{start + line_index(starts, match.start())} suppresses a rule with {what}"
                for match in pattern.finditer(text)
            ]
    return [f"{problem}; fix the cause instead" for problem in found]


# A shell presence test is false alike for nothing there, something of another kind, a link to nothing, and a path a
# stat cannot examine, so a branch it takes that prints a FAILED line names the last three as missing, where
# ejryan89-skill-core's file_presence names each as itself. A shipped Bash script names the kind it found through one
# presence function instead, as update.sh's file_presence does. The policy reads each test of a file's presence or kind,
# a `[`, `[[`, or `test` command holding one unary operator of PRESENCE_TEST_OPERATORS and its operand, after any `!`s,
# its program read as Bash finds it (bash_program), so /usr/bin/test and test.exe are test, past the assignments before
# it and each wrapper command_wrappers reads, as builtin, command, env, exec, and sudo. A command whose program
# validation cannot read, a word that is no literal (names_no_program) or a wrapper option or builtin command_wrappers
# refuses (UNREAD_PROGRAM), and eval, whose words run as a script, is read as a test when its words end as one does, and
# refused with why where its False reaches a FAILED line, never passed. The policy refuses a test where its False
# reaches a FAILED line: in an `if` or `elif` condition whose branch, taken when the test is false, prints one, the
# `then` branch after a negated test and the later branches after a plain one, or before a `&&` after a negated test or
# a `||` after a plain one whose next command prints one. A FAILED line is a word, after the command's name, whose text
# starts with FAILED and a space or ends there. Stated limits: a test compound of `-a`, `-o`, or parentheses is not
# read, nor a FAILED line a function the branch calls prints, one a here-document's body holds, or one held in a
# variable the branch prints, nor a test whose False reaches FAILED through `A && B || C`, a test inside `{ }` or `( )`
# in a condition, or a `$?` read later, nor a test held in the text eval or a shell's -c runs, as `eval '[ -f x ]'`; no
# shipped script writes any of them. A command whose program cannot be read and whose words end as a presence test's do
# is refused even when it runs another program, as `"$tar" -f x`; no shipped script writes one before a FAILED line.
PRESENCE_TEST_OPERATORS = frozenset({"-a", "-b", "-c", "-d", "-e", "-f", "-h", "-L", "-p", "-S", "-s"})
# A word gh reads as its limit, which a Bash test operator spells too.
GH_LIMIT_ALLOWED = {
    "PRESENCE_TEST_OPERATORS": "-L is Bash's test for a symbolic link among the presence tests, a word no gh command "
    "is given"
}
TEST_COMMANDS = {"[": "]", "[[": "]]", "test": None}
FAILED_WORD = re.compile(r"FAILED(?: |$)")


# Why a presence test's program is unread: a program word that is no literal, a parameter, a substitution, or a glob
# or brace expansion, which command_words marks with UNREAD_PART; and eval, whose words run as a script.
UNLITERAL_PROGRAM = "its program is no literal"
EVAL = "eval"
EVAL_SCRIPT = "eval runs its words as a script"


@dataclass(frozen=True)
class PresenceTest:
    """A test of a file's presence or kind a pipeline runs alone: its command, its operator, whether it is true when
    the test itself is false, by the `!`s before it, the pipeline's included, and, for a command whose program
    validation cannot read but whose words end as a presence test's do, why it cannot be read."""

    command: Simple
    operator: str
    negated: bool
    unread: str | None = None


def _test_arguments(arguments: list[str], closing: str | None) -> tuple[str, bool] | None:
    """The operator of a presence test's arguments after its program, and whether its `!`s negate it, when they are
    exactly the `!`s, one operator of PRESENCE_TEST_OPERATORS and its operand, and the closing word `[` or `[[` takes;
    or None."""
    if closing is not None:
        if not arguments or arguments[-1] != closing:
            return None
        arguments = arguments[:-1]
    negations = len(list(itertools.takewhile(lambda word: word == "!", arguments)))
    arguments = arguments[negations:]
    if len(arguments) != 2 or arguments[0] not in PRESENCE_TEST_OPERATORS:
        return None
    return arguments[0], negations % 2 == 1


def _ending_test(words: list[str]) -> tuple[str, bool] | None:
    """The operator of the presence test words end as, after an unread program: an operator and its operand, after
    any `!`s, before the closing word of `[` or `[[` or none; or None."""
    if words and words[-1] in TEST_COMMANDS.values():
        words = words[:-1]
    if len(words) < 2 or words[-2] not in PRESENCE_TEST_OPERATORS:
        return None
    negations = len(list(itertools.takewhile(lambda word: word == "!", reversed(words[:-2]))))
    return words[-2], negations % 2 == 1


def _presence_test(pipeline: Pipeline) -> PresenceTest | None:
    """The test of a file's presence or kind a pipeline runs alone, its program read past assignments and wrappers
    as Bash finds it, or one whose program cannot be read and whose words end as one; or None."""
    if len(pipeline.commands) != 1 or not isinstance(command := pipeline.commands[0], Simple):
        return None
    words = command_words(command, UNREAD_PART)
    while words:
        program = bash_program(words[0])
        unread = UNLITERAL_PROGRAM if names_no_program(words[0]) else EVAL_SCRIPT if program == EVAL else None
        if unread is None and program in TEST_COMMANDS:
            test = _test_arguments(words[1:], TEST_COMMANDS[program])
            if test is None:
                return None
            return PresenceTest(command, test[0], test[1] != pipeline.negated)
        inner = [] if unread is not None else unwrapped(words)
        if inner and inner[0].startswith(UNREAD_PROGRAM):
            unread = inner[0].removeprefix(UNREAD_PROGRAM)
        if unread is not None:
            ending = _ending_test(words[1:])
            if ending is None:
                return None
            return PresenceTest(command, ending[0], ending[1] != pipeline.negated, unread)
        words = inner
    return None


def _prints_failed(node: CommandList | Command) -> bool:
    """Whether a list or a command runs a simple command, at any depth of the compound commands it holds, one of whose
    words after the command's name starts a FAILED line."""
    if isinstance(node, CommandList):
        return any(
            _prints_failed(command)
            for and_or, _ in node.items
            for pipeline in [and_or.first, *(pipeline for _, pipeline in and_or.rest)]
            for command in pipeline.commands
        )
    if isinstance(node, Simple):
        return any(
            word.parts and word.parts[0].kind == "text" and FAILED_WORD.match(word.parts[0].text)
            for word in node.words[1:]
        )
    if isinstance(node, FunctionDefinition):
        return False
    return any(_prints_failed(body) for body in command_bodies(node))


def _presence_refusals(lists: list[CommandList], commands: list[Command]) -> Iterator[PresenceTest]:
    """Each presence test whose False reaches a FAILED line: in an `if` condition, or before a `&&` or a `||` in a
    list."""
    for command in commands:
        if not isinstance(command, If):
            continue
        for index, (condition, body) in enumerate(command.clauses):
            later = [part for _, part in command.clauses[index + 1 :]] + (
                [command.otherwise] if command.otherwise else []
            )
            for and_or, _ in condition.items:
                for pipeline in [and_or.first, *(pipeline for _, pipeline in and_or.rest)]:
                    if (test := _presence_test(pipeline)) is None:
                        continue
                    if any(_prints_failed(branch) for branch in ([body] if test.negated else later)):
                        yield test
    for listed in lists:
        for and_or, _ in listed.items:
            chain = [("", and_or.first), *and_or.rest]
            for (_, pipeline), (joiner, following) in itertools.pairwise(chain):
                if (test := _presence_test(pipeline)) is None:
                    continue
                if joiner == ("&&" if test.negated else "||") and any(
                    _prints_failed(command) for command in following.commands
                ):
                    yield test


def shell_presence_problems(root: Path, files: list[Path]) -> list[str]:
    """Each test of a file's presence or kind in a Bash script of a skill whose False reaches a FAILED line, which
    names something of another kind, a link to nothing, or a path a stat cannot examine as missing."""
    problems: list[str] = []
    scripts = sorted(
        (
            path
            for path in files
            if is_shell_script(path)
            and not is_test_script(path)
            and under(path.relative_to(root).as_posix(), ("skills", ".claude/skills"))
        ),
        key=lambda path: path.relative_to(root).as_posix(),
    )
    if not scripts:
        return [nothing_read("skill's Bash script", "shell presence")]
    for path in scripts:
        name = path.relative_to(root).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as error:
            problems.append(
                f"{name} cannot be read ({error.strerror or error}), so its presence tests cannot be judged"
            )
            continue
        except UnicodeDecodeError:
            problems.append(f"{name} is not UTF-8 text, so its presence tests cannot be judged")
            continue
        try:
            commands = every_command(text)
            lists = [parse(text)] + [body for command in commands for body in command_bodies(command)]
        except BashSyntaxError as error:
            problems.append(
                f"{name} holds Bash validation cannot read ({error}), so its presence tests cannot be judged"
            )
            continue
        problems += [_presence_problem(name, test) for test in _presence_refusals(lists, commands)]
    return problems


def _presence_problem(name: str, test: PresenceTest) -> str:
    if test.unread is not None:
        return (
            f"{name}:{test.command.line} runs what may be a {test.operator} test through a program validation cannot "
            f"read ({test.unread}) before a FAILED line; write its program out as test or [, or name what is there "
            "through one presence function, as update.sh's file_presence does"
        )
    return (
        f"{name}:{test.command.line} reads a {test.operator} test's False as missing before a FAILED line, which a "
        "folder, a link to nothing, and a path a stat cannot examine give alike; name what is there through one "
        "presence function, as update.sh's file_presence does"
    )


# The Bash 4 forms the portability policy refuses, which macOS's /bin/bash 3.2 refuses or reads differently: the case
# modifications and the `@` transformations of a parameter expansion, the operators Bash 4 added, and the builtins and
# declaration options it added.
BASH_4_EXPANSION = re.compile(
    r"\$\{[#!]?(?:[A-Za-z_][A-Za-z0-9_]*|[0-9]+|[@*])(?:\[[^]]*\])?(?:\^\^?|,,?|@[QEPAaKkUuL])"
)
BASH_4_OPERATORS = frozenset({"|&", "&>>", ";&", ";;&"})
BASH_4_BUILTINS = frozenset({"mapfile", "readarray"})
# The declaration builtins, and the option letters Bash 4 added to them: an associative array, a name reference, case
# folding to lower or upper case, and a global declaration inside a function.
DECLARATION_BUILTINS = frozenset({"declare", "typeset", "local", "readonly"})
BASH_4_DECLARATION_LETTERS = frozenset("Anlug")
COPROCESS = "coproc"


@dataclass(frozen=True)
class GnuOnlyOptions:
    """A utility's options as getopt reads them, for the portability policy: the short option letters that take a
    value, the GNU-only short letters, the GNU-only long options by their name before any `=`, whether every long
    option is GNU-only, as for cp and mv, whose macOS builds read none, whether its options end at its first operand,
    as for xargs, whose operand is the program it runs, and whether its options are primaries read anywhere, as for
    find. `bare` names a letter refused only with nothing attached, as sed's -i, whose suffix macOS's sed takes from
    the next word."""

    valued: frozenset[str] = frozenset()
    letters: frozenset[str] = frozenset()
    long: frozenset[str] = frozenset()
    every_long: bool = False
    first_operand_ends: bool = False
    primaries: frozenset[str] = frozenset()
    bare: frozenset[str] = frozenset()


GNU_ONLY_OPTIONS = {
    "sed": GnuOnlyOptions(valued=frozenset("efl"), bare=frozenset("i"), long=frozenset({"--in-place"})),
    "date": GnuOnlyOptions(valued=frozenset("dfrsv"), letters=frozenset("d"), long=frozenset({"--date"})),
    "stat": GnuOnlyOptions(valued=frozenset("cft"), letters=frozenset("c"), long=frozenset({"--format", "--printf"})),
    "grep": GnuOnlyOptions(valued=frozenset("efmABCdD"), letters=frozenset("P"), long=frozenset({"--perl-regexp"})),
    "xargs": GnuOnlyOptions(
        valued=frozenset("adEIJLnPRsS"), letters=frozenset("a"), long=frozenset({"--arg-file"}), first_operand_ends=True
    ),
    "cp": GnuOnlyOptions(every_long=True),
    "mv": GnuOnlyOptions(every_long=True),
    "find": GnuOnlyOptions(primaries=frozenset({"-printf", "-fprintf"})),
}


def _gnu_only_option(table: GnuOnlyOptions, arguments: list[str]) -> str | None:
    """The first option of arguments, a utility's words after its name, that only GNU's build reads, as the utility's
    table says, written as its word holds it, a long option up to its `=`; None for none."""
    if table.primaries:
        return next((word for word in arguments if word in table.primaries), None)
    words = iter(arguments)
    for word in words:
        if word == "--":
            return None
        if word.startswith("--"):
            name = word.split("=", 1)[0]
            if table.every_long or name in table.long:
                return name
            continue
        if not word.startswith("-") or word == "-":
            if table.first_operand_ends:
                return None
            continue
        for index, letter in enumerate(word[1:], start=1):
            attached = word[index + 1 :]
            if letter in table.letters or (letter in table.bare and not attached):
                return word[: index + 1]
            if letter in table.valued or letter in table.bare:
                if not attached:
                    next(words, None)
                break
    return None


def _utility_problems(name: str, line: int, words: list[str]) -> list[tuple[int, str]]:
    """The GNU-only option of the command words run, past each wrapper and through find's actions, as
    command_wrappers reads them, each with its line."""
    problems: list[tuple[int, str]] = []
    while words:
        program = bash_program(words[0])
        table = GNU_ONLY_OPTIONS.get(program)
        option = None if table is None else _gnu_only_option(table, words[1:])
        if option is not None:
            problems.append(
                (
                    line,
                    f"{name}:{line} runs {program} {option}, an option only GNU's {program} reads and macOS's refuses "
                    "or reads differently; write what both builds read",
                )
            )
        if program == "find":
            for action in find_actions(words[1:]):
                problems += _utility_problems(name, line, action)
            return problems
        unwrapped_words = unwrapped(words)
        if not unwrapped_words or unwrapped_words[0].startswith(UNREAD_PROGRAM):
            return problems
        words = unwrapped_words
    return problems


def _bash_4_command_problems(name: str, command: Command) -> list[tuple[int, str]]:
    """The Bash 4 forms a command's words, its here-documents' bodies, and, for a simple command, its builtin
    use, each with its line."""
    forms = [
        (word.line, match.group() + "}")
        for word in expanded_words(command)
        for part in word.parts
        if part.kind == "dynamic"
        for match in BASH_4_EXPANSION.finditer(part.text)
    ]
    forms += [
        (redirect.target.line, match.group() + "}")
        for redirect in ([] if isinstance(command, FunctionDefinition) else command.redirects)
        if redirect.here is not None and redirect.target is not None
        for part in redirect.here.expansions
        for match in BASH_4_EXPANSION.finditer(part.text)
    ]
    if isinstance(command, Simple):
        words = [settled_text(word) for word in builtin_words(command.words[_assignments(command) :])]
        program = words[0] if words else None
        if program in BASH_4_BUILTINS:
            forms.append((command.line, program))
        if program in DECLARATION_BUILTINS:
            for option in itertools.takewhile(lambda word: word is not None and word[:1] in "-+", words[1:]):
                if option is not None and BASH_4_DECLARATION_LETTERS & set(option[1:]):
                    forms.append((command.line, f"{program} {option}"))
    return [_bash_4_problem(name, place, form) for place, form in forms]


def _assignments(command: Simple) -> int:
    return next((index for index, word in enumerate(command.words) if word.assignment is None), len(command.words))


def _bash_4_problem(name: str, line: int, form: str) -> tuple[int, str]:
    return (
        line,
        f"{name}:{line} uses {form}, a Bash 4 form macOS's /bin/bash 3.2 refuses or reads differently; write it as "
        "Bash 3.2 reads it, as the Bash row of docs/dependency-updates.md says the repository's shell scripts do",
    )


def _token_problems(name: str, text: str) -> list[tuple[int, str]]:
    """The Bash 4 operators and coprocesses text's tokens, and those of each substitution in it, hold, as Bash's
    lexer reads them, so quoted text and a comment hold none, each with its line."""
    problems: list[tuple[int, str]] = []
    previous: Word | Operator | None = None
    for token in Lexer(text, lines=source_lines(text)).run():
        if isinstance(token, Operator) and token.text in BASH_4_OPERATORS:
            problems.append(_bash_4_problem(name, token.line, token.text))
        if (
            isinstance(token, Word)
            and token.literal == COPROCESS
            and (previous is None or isinstance(previous, Operator) or previous.literal in COMMAND_OPENERS)
        ):
            problems.append(_bash_4_problem(name, token.line, COPROCESS))
        if isinstance(token, (Word, HereDocument)):
            for substitution in token.substitutions:
                problems += _token_problems(name, substitution)
        # A here-document's body stands after the line that opened it, so the token before the next word is the
        # word or operator before it.
        previous = previous if isinstance(token, HereDocument) else token
    return problems


def shell_portability_problems(root: Path, files: list[Path]) -> list[str]:
    """Each Bash 4 form, and each option only GNU's utilities read, in a tracked shell script outside tests/fixtures,
    whose scenarios hold Linux-only scripts on purpose, read through bash_syntax as Bash reads them: what macOS's own
    /bin/bash 3.2 and its BSD utilities refuse or read differently.

    Limits, each a form no repository script writes: a Bash 4 feature outside BASH_4_EXPANSION, BASH_4_OPERATORS,
    BASH_4_BUILTINS, and BASH_4_DECLARATION_LETTERS, such as a negative array subscript, `[[ -v NAME ]]`, or `wait -n`,
    is not read; an expansion in an array assignment's value, an assigned element's subscript, or an arithmetic
    expression is not read; an expansion in a here-document's own text, outside a command substitution there, is named
    at the line of the redirection that opens it; a `${ }` expansion nested in another's default is read as written,
    even inside quotes Bash removes; a GNU-only option outside GNU_ONLY_OPTIONS is not read, nor a long one abbreviated,
    as `date --dat=@0`, nor one in a script eval, a trap, or a shell's -c runs, nor one a word only running settles,
    which is passed."""
    problems: list[str] = []
    scripts = sorted(
        (
            path
            for path in files
            if is_shell_script(path) and not under(path.relative_to(root).as_posix(), ("tests/fixtures",))
        ),
        key=lambda path: path.relative_to(root).as_posix(),
    )
    if not scripts:
        return [nothing_read("shell script", "macOS shell portability")]
    for path in scripts:
        name = path.relative_to(root).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as error:
            problems.append(f"{name} cannot be read ({error.strerror or error}), so its Bash cannot be judged")
            continue
        except UnicodeDecodeError:
            problems.append(f"{name} is not UTF-8 text, so its Bash cannot be judged")
            continue
        try:
            commands = every_command(text)
            found = _token_problems(name, text)
        except BashSyntaxError as error:
            problems.append(f"{name} holds Bash validation cannot read ({error}), so its forms cannot be judged")
            continue
        for command in commands:
            found += _bash_4_command_problems(name, command)
            if isinstance(command, Simple):
                words = command_words(command)
                found += _utility_problems(name, command.line, words) if words else []
        problems += [problem for _, problem in sorted(found, key=lambda found_at: found_at[0])]
    return problems


class ShellTargetsPolicies(unittest.TestCase):
    def test_every_markdown_fence_is_closed(self) -> None:
        self.assertEqual([], unclosed_fence_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_every_markdown_fence_carries_a_label_the_deployer_reads(self) -> None:
        self.assertEqual([], unknown_fence_label_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_shell_tokens_are_quoted_and_executed_by_a_fixture(self) -> None:
        self.assertEqual([], shell_token_problems(REPOSITORY_ROOT))

    def test_shipped_skills_name_python_through_the_interpreter_token(self) -> None:
        self.assertEqual([], interpreter_problems(REPOSITORY_ROOT))

    def test_the_interpreter_token_renders_only_python_or_python3(self) -> None:
        # Pinned against the names the port renders, not the deployer's own constant.
        self.assertEqual({"PYTHON": frozenset({"python", "python3"})}, config.INTERPRETER_VARIABLES)
        self.assertEqual("python" if platform_support.WINDOWS else "python3", platform_support.PYTHON)

    def test_shell_scripts_use_no_bash_4_form_and_no_option_only_gnu_s_utilities_read(self) -> None:
        self.assertEqual([], shell_portability_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_no_shell_presence_test_reads_another_kind_as_missing(self) -> None:
        self.assertEqual([], shell_presence_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_repository_suppresses_no_shellcheck_or_psscriptanalyzer_rule(self) -> None:
        self.assertEqual([], shell_suppression_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))
