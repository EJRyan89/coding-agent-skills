"""What a skill's scripts may do: the commands they run, how they read gh output, how they run git and gh, the
"Script results" contract, the console setup, and the function names CodeQL reads as secrets.
"""

from __future__ import annotations

from console import INTERRUPTED_EXIT

import ast
import contextlib
import functools
import itertools
import re
import unittest
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Literal

import exit_constants
import file_presence
import json_reader
import python_reader
import whole_number
from bash_syntax import (
    GLOB_TAG,
    BashSyntaxError,
    Command,
    CommandList,
    FunctionDefinition,
    Part,
    Simple,
    Word,
    builtin_words,
    command_bodies,
    command_words,
    every_command,
    expanded_words,
    expands_to_words,
    here_documents,
    line_numbers,
    parse,
    program_word,
    settled_text,
    simple_commands,
    source_lines,
    unsettled_part,
    word_text,
)
from call_tables import EVENT_LOOP, PROCESS_STARTS, TEXT_OPENERS
from command_wrappers import (
    AWK_UNSETTLED,
    SCRIPT_SHELLS,
    SHELL_ARGUMENT_LETTERS,
    UNREAD_PROGRAM,
    bash_program,
    find_actions,
    shell_script_index,
    trap_action,
    unwrapped,
)
from device_names import is_reserved_device_name
from diff_paths import DRIVE
from duplication import SKILL_CORE_SCRIPTS
from exit_calls import EXIT_CALLS, call_code, exit_argument, exit_name
from fsops_platform import CHECKED_TEMPORARY_DIRECTORY, TEMPORARY_DIRECTORY_CALL, write_destinations, write_nodes
from gh_shorthands import GH_VALUE_SHORTHANDS, shorthands
from git_client import dashed_subcommand
from git_subcommands import UNREAD_PART, parameters_unread, powershell_program
from kinds_table import LOOKUP_METHODS
from markdown_sections import SHELL_FENCES
from module_assignments import assigned_names, sole_assignment
from path_containment import posix_within
from path_keys import path_order
from powershell_commands import COMMANDS_RUN, SOURCES_VARIABLE, UNREAD_WORD
from powershell_commands import command_words as powershell_command_words
from powershell_startup import POWERSHELL_PROGRAMS, UnknownWord, startup_command
from python_checks import (
    PRINTS,
    _arguments_by_parameter,
    _called_key,
    _environment_argument,
    _process_start,
    _top_functions,
    git_client_classes,
    is_validation_program,
    reaches,
    sanctioned_problems,
)
from python_command_line import started_packages
from python_names import TYPE_PARAMETERS, loaded_module, parent_nodes, string_literal
from skill_roots import SKILL_CORE
from text_lines import LINE_BREAK, LINE_FEED, line_index, line_starts, text_lines
from toolchain import powershell_json
from validation_support import (
    BASH_CONTINUATION,
    COMPUTED_NAME,
    MODULE_SCOPE,
    POWERSHELL_CONTINUATION,
    REPOSITORY_ROOT,
    REPOSITORY_SKILLS,
    VALIDATION_DOC,
    AttributeLookup,
    CallableResolver,
    UnreadablePython,
    _NameScope,
    attribute_lookups,
    bound_values,
    call_argument,
    call_arguments,
    continued_lines,
    find_fences,
    import_aliases,
    is_main_guard,
    is_test_script,
    listed_names,
    literal_lookups,
    module_allowance,
    module_imports,
    module_lookup,
    module_statements,
    nothing_read,
    parse_python,
    parse_source,
    python_source,
    python_trees,
    qualified_name,
    repository_files,
    resolved_calls,
    resolved_references,
    scoped_nodes,
    skill_dependency_closure,
    skill_script_directories,
    skills_by_name,
)

from deployer import platform_support, render

LINE_SPLIT_ALLOWED = {
    "_one_line_literal": (
        "reads a literal holding any character str.splitlines breaks at as more than one line, which is stricter "
        "than a terminal: such a string may break the line it prints on somewhere"
    ),
}
PLATFORM_ALLOWED = {
    "pathlib.PureWindowsPath": "reads a command's program after either path separator on every platform",
    "/proc": "names Linux's per-process descriptor path as one spelling of a standard stream the console-setup policy "
    "refuses on every platform; it opens nothing",
}
WALK_ALLOWED = {
    "_TemporaryReader.holds": (
        "a stated limit in its docstring: a chain of conditional rebindings is read once per path, and no script "
        "here rebinds a folder in such a chain; the walk is bounded by the bindings and calls one script holds, and "
        "a value reached again on its path ends it"
    ),
}
SHELL_BUILTINS = {
    "alias",
    "break",
    "cd",
    "command",
    "continue",
    "declare",
    "dirs",
    "echo",
    "eval",
    "exec",
    "exit",
    "export",
    "false",
    "getopts",
    "hash",
    "let",
    "local",
    "mapfile",
    "popd",
    "printf",
    "pushd",
    "pwd",
    "read",
    "readarray",
    "readonly",
    "return",
    "set",
    "shift",
    "shopt",
    "source",
    "test",
    "trap",
    "true",
    "type",
    "ulimit",
    "umask",
    "unalias",
    "unset",
    "wait",
}
COMMAND_NAME = re.compile(r"[A-Za-z][A-Za-z0-9._-]*")
COMMANDS_DOC = '"Commands skills may run" in docs/adding-a-skill.md'
# What shell_commands gives, before the grammar's reason, for Bash the grammar refuses: no program's name, so the
# declared-tool policy fails it even where skill_command_problems did not name the file it stands in.
UNREAD_BASH = "<not bash> "


def refused_bash_problem(where: str, marker: str, doc: str) -> str:
    """The problem a policy reports for Bash the grammar refuses, given where it stands and shell_commands' marker."""
    return (
        f"{where} runs Bash the grammar does not read ({marker.removeprefix(UNREAD_BASH)}); Bash runs the lines "
        f"before a syntax error, so none of its programs can be trusted as read; see {doc}"
    )


def _program_word(word: str) -> set[str]:
    """What a word a wrapper runs as a program names: a literal command, nothing for a template token or a path, which
    a command word is read as too, bash for the running bash's own BASH alone, which reading_words reads as
    RUNNING_BASH_TEXT, and UNREAD_PROGRAM for one built from a variable or a substitution, which a Bash command's word
    holds as UNREAD_PART."""
    if word == RUNNING_BASH_TEXT:
        return {"bash"}
    if COMMAND_NAME.fullmatch(word):
        return {word}
    if "$" in word or "`" in word or UNREAD_PART in word:
        return {f"{UNREAD_PROGRAM}{word}"}
    return set()


def _wrapped_programs(
    words: list[str],
    commands: list[list[str]] | None = None,
    unread: str | None = None,
    program: Callable[[str], str] = bash_program,
) -> set[str]:
    """The programs a simple command runs through its first word: what a wrapper such as xargs or env runs, what find's
    -exec runs, what eval or a shell's -c script runs, and what the script pwsh or Windows PowerShell is started to run
    runs, followed through a wrapper of a wrapper, and what the action a trap sets runs, as trap_action reads it,
    which Bash runs as eval runs its script. Given `commands`, it also appends the words of each command a wrapper or
    find's action runs, from its program on, and of each command the script eval, a shell's -c, a trap's action, or a
    PowerShell start-up runs holds, as shell_commands and powershell_startup_programs read them. `unread`, given, is
    the word the caller wrote for one it cannot read, as powershell_readings writes UNREAD_WORD: in a program's place
    it is UNREAD_PROGRAM, and a start-up or a shell reads it as a word it cannot read. A shell, find, or wrapper is
    the one `program` reads its first word as naming by its file name, in any case, so `/bin/bash -c`, `bash.exe -c`,
    and `/usr/bin/env` run what their bare names run."""
    found: set[str] = set()
    while words:
        known = [None if word == unread else word for word in words]
        started = powershell_startup_programs(known, commands)
        if started is not None:
            return found | started
        head, rest = words[0], words[1:]
        # eval is a builtin, which no path names.
        if head == "eval":
            return found | shell_commands(" ".join(rest), commands)
        # trap is a builtin too, whose action Bash runs as eval runs its script when the condition fires.
        if head == "trap":
            trapped = trap_action(rest)
            return found if trapped is None else found | shell_commands(trapped, commands)
        name = "bash" if head == RUNNING_BASH_TEXT else program(head) if head != unread else head
        if name in SCRIPT_SHELLS:
            return found | _started_shell_programs(name, known[1:], commands)
        if name == "find":
            for action in find_actions(rest):
                if commands is not None:
                    commands.append(action)
                found |= _wrapped_program_word(action, unread) | _wrapped_programs(action, commands, unread, program)
            return found
        wrapped = unwrapped([name, *rest])
        if not wrapped:
            return found
        if wrapped[0].startswith(UNREAD_PROGRAM):
            return found | {wrapped[0]}
        found |= _wrapped_program_word(wrapped, unread)
        if commands is not None:
            commands.append(wrapped)
        words = wrapped
    return found


def _wrapped_program_word(words: list[str], unread: str | None) -> set[str]:
    """What the program of a command a wrapper or find's action runs names, as _program_word reads it, and
    UNREAD_PROGRAM with the command's words for a program that is the caller's `unread` word."""
    if unread is not None and words[0] == unread:
        return {f"{UNREAD_PROGRAM}{' '.join(words)}"}
    return _program_word(words[0])


def powershell_startup_programs(
    words: Sequence[str | None], commands: list[list[str]] | None = None
) -> set[str] | None:
    """What a command that starts Windows PowerShell or pwsh runs: every program the script its -Command,
    -CommandWithArgs, or Windows PowerShell's positional command holds runs, as powershell_commands reads it, with its
    parameters read as ejryan89-skill-core's powershell_startup reads them. A script the policy cannot read gives
    UNREAD_PROGRAM: an -EncodedCommand's, one read from standard input, a missing one, and one a word given as None,
    whose text the caller cannot read, holds or may name. None for a command that starts neither program. Given
    `commands`, it also appends the words of each external command the script runs, as powershell_readings reads
    them."""
    if not words or words[0] is None:
        return None
    program = platform_support.program_name(PureWindowsPath(words[0]).name).casefold()
    if program not in POWERSHELL_PROGRAMS:
        return None
    rest = list(words[1:])
    command = startup_command(rest, positional_command=program == "powershell", positional_file=program == "pwsh")
    if command is None:
        return set()
    if isinstance(command, UnknownWord) or command.encoded:
        return _unread_start(words)
    script = rest[command.start : command.start + 1 if command.with_arguments else len(rest)]
    texts = [word for word in script if word is not None]
    if not texts or texts == ["-"] or len(texts) < len(script):
        return _unread_start(words)
    reading = _powershell_script_reading(" ".join(texts))
    if commands is not None:
        commands.extend(list(command) for command in reading.commands)
    return set(reading.programs)


def _unread_start(words: Sequence[str | None]) -> set[str]:
    """The UNREAD_PROGRAM a start-up whose script the policy cannot read gives: its words, `<value>` for each it
    cannot read."""
    return {f"{UNREAD_PROGRAM}{' '.join(word if word is not None else '<value>' for word in words)}"}


# What each PowerShell script a start-up runs has been read to, for this process, by _powershell_script_reading or
# prime. Each reading is the one powershell_readings gives the script, so a reading held here is never replaced.
_SCRIPT_READINGS: dict[str, PowerShellReading] = {}

# The texts each prime collects while it runs a read: a script _powershell_script_reading lacks is added to the last
# list rather than read, and the read is run again once prime has read them all in one pwsh start.
_DEFERRED: list[list[str]] = []


def _powershell_script_reading(script: str) -> PowerShellReading:
    """What one PowerShell script a start-up runs, read once for each text in a validation run."""
    if (reading := _SCRIPT_READINGS.get(script)) is not None:
        return reading
    if _DEFERRED:
        # Read as running nothing until prime runs the read again with the script read.
        _DEFERRED[-1].append(script)
        return PowerShellReading(frozenset(), ())
    reading = _SCRIPT_READINGS[script] = powershell_readings([script])[0]
    return reading


def prime[Primed](read: Callable[[], Primed]) -> Primed:
    """What `read` gives once every PowerShell script it reaches through _powershell_script_reading is held in this
    process's readings: run it, deferring each script not yet read, read those in one powershell_readings call, which
    is one pwsh start for them all, and run it again until it defers none. A script a deferred script starts is read
    the same way before it: each level's scripts are read once to find what they start and once more after those are
    held, and the deepest level once, so a nesting n levels deep takes 2n - 1 pwsh starts rather than one for each
    script. The readings are what a single source's call gives, so priming changes no result, only how many times
    pwsh starts."""
    while True:
        _DEFERRED.append([])
        try:
            result = read()
        finally:
            deferred = _DEFERRED.pop()
        if not deferred:
            return result
        texts = list(dict.fromkeys(deferred))
        _SCRIPT_READINGS.update(zip(texts, prime(functools.partial(powershell_readings, texts)), strict=True))


def shell_commands(script: str, commands: list[list[str]] | None = None) -> set[str]:
    """Literal command names a Bash script runs, read through ejryan89-skill-core's bash_syntax, the repository's one
    Bash grammar, which Bash's own syntax check holds: the program of each simple command Bash may run, wherever it
    starts one, in a substitution, a case item, a function's body, and an unquoted here-document's substitutions too,
    and never in a comment or a here-document's body, ignoring keywords, case words and patterns, and the script's own
    functions, wherever it defines one; and each program a wrapper, find's -exec, eval, a shell's -c script, a trap's
    action, or a PowerShell start-up's script runs. A part of a word only running settles, such as a substitution, is
    UNREAD_PART where it stands, followed by its word's place, as reading_words gives it, so a wrapper's program holding
    one is UNREAD_PROGRAM, and eval, a shell's -c, a trap, or env -S reads it as one word. A program's word Bash makes
    other words of, a glob or a brace expansion (expands_to_words), is UNREAD_PROGRAM with the word as written, and so
    is any wrapper's program holding one, as `{git,x} push` and `xargs gi? push`. The program is named by its
    word as the script writes it, or, inside a script eval, a shell's -c, a trap's action, or env -S runs, with
    UNREAD_WORD for each such part, since that script's text is the words its command reads, not as written. Given
    `commands`, it also appends the words of each simple command it reads, from its program on, a substitution's
    included. A script the grammar refuses, or whose eval or -c script or trap action it refuses, gives UNREAD_BASH and
    the grammar's reason: Bash runs the lines before a syntax error, so none of the script's programs can be trusted as
    read."""
    try:
        read = every_command(script)
        functions = {command.name for command in read if isinstance(command, FunctionDefinition) and command.name}
        found: set[str] = set()
        # A script eval or a trap runs is read in the shell that runs it, which may have bound BASH.
        bound = bool(_BASH_BOUND and _BASH_BOUND[-1]) or binds_running_bash(script, read)
        _BASH_BOUND.append(bound)
        try:
            _shell_programs(read, functions, found, commands, running_bash=not bound)
        finally:
            _BASH_BOUND.pop()
    except BashSyntaxError as exc:
        return {f"{UNREAD_BASH}{exc}"}
    return found - functions


def _program_names(commands: Iterable[Sequence[str]]) -> set[str]:
    """The program of each command, by its name in lower case: a path's base name, without .exe."""
    return {platform_support.program_name(PureWindowsPath(words[0]).name).casefold() for words in commands if words}


def shell_program_names(script: str) -> set[str]:
    """The program of each command a Bash script starts, as _program_names names it."""
    commands: list[list[str]] = []
    shell_commands(script, commands)
    return _program_names(commands)


def powershell_program_names(script: str) -> set[str]:
    """The program of each command a PowerShell script starts, as _program_names names it."""
    return _program_names(_powershell_script_reading(script).commands)


def _command_program_names(words: list[str]) -> set[str]:
    """The program a command's words start, and each one a wrapper, a shell's -c, or a PowerShell start-up among them
    runs, as _program_names names it. UNREAD_WORD stands for a word that is no literal."""
    commands = [words]
    _wrapped_programs(words, commands, UNREAD_WORD)
    return _program_names(commands)


def _shell_programs(
    read: list[Command],
    functions: set[str],
    found: set[str],
    commands: list[list[str]] | None,
    running_bash: bool,
) -> None:
    """Add to `found` the programs of each simple command among `read` that shell_commands names, as it reads them."""
    for command in (command for command in read if isinstance(command, Simple)):
        words, written = reading_words(command, running_bash)
        if not words or words[0] in functions:
            continue
        # The running bash's own BASH alone names Bash where a program is read, and is `$BASH` anywhere else.
        recorded = len(commands) if commands is not None else 0
        if words[0] == RUNNING_BASH_TEXT:
            found.add("bash")
        # A program's word Bash makes other words of names a program no literal settles.
        if (program := program_word(command)) is not None and expands_to_words(program):
            found.add(f"{UNREAD_PROGRAM}{program.raw}")
        if COMMAND_NAME.fullmatch(words[0]):
            found.add(words[0])
        wrapped = _wrapped_programs(words, commands)
        if not any(name.startswith(UNREAD_PROGRAM) for name in wrapped):
            wrapped |= _parameter_awk_programs(command, words)
        found |= {_as_written(name, written) for name in wrapped}
        if commands is not None:
            commands.append(words)
            for listed in commands[recorded:]:
                listed[:] = [word.replace(RUNNING_BASH_TEXT, "$BASH") for word in listed]


def _parameter_awk_programs(command: Simple, words: list[str]) -> set[str]:
    """The UNREAD_PROGRAM of each awk a simple command runs whose program a parameter's value settles, as `awk
    "$prog"`, given the command's words, where a parameter keeps its text: the command read again with each parameter
    UNREAD_PART, as command_git_subcommands reads one, but for its program's word."""
    if not any("awk" in word for word in words) or (unread := parameters_unread(command)) == command:
        return set()
    read = _wrapped_programs([words[0], *reading_words(unread)[0][1:]])
    return {name for name in read if name.startswith(UNREAD_PROGRAM) and name.endswith(AWK_UNSETTLED)}


# A part only running settles as reading_words places it: UNREAD_PART, then its word's place and a %, which no other
# word of the command holds, or UNREAD_PART alone.
PLACED_PART = re.compile(re.escape(UNREAD_PART) + r"(?:[0-9]+%)?")


# The one parameter a program's word may hold alone and still name its program: BASH, which Bash sets itself to the
# bash that runs the script, whatever the environment it inherits holds, so "$BASH", in double quotes, runs Bash, a
# standard command, in a script that never binds it (binds_running_bash).
RUNNING_BASH = [("parameter", "BASH")]
# BASH wherever a script's text holds it, but not as the start of a longer name such as BASH_SOURCE: whatever stands
# before it, so the value an option bundle holds, as `-vBASH`, counts too, failing closed for a name ending in BASH.
NAMES_RUNNING_BASH = re.compile(r"BASH(?![A-Za-z0-9_])")
# Indirection, which may read or assign the variable whatever name a value gives it, BASH's included.
INDIRECTION = "${!"
# The declarations that may make a nameref, whose later assignment binds whatever variable it names.
NAMEREF_BUILTINS = frozenset({"declare", "local", "typeset"})
DECLARATION_NAMES = NAMEREF_BUILTINS | {"export", "readonly"}
# The builtins that bind the variable an argument names, evaluate it as arithmetic, as let does, or run its text as a
# script, so one given a word only running settles may bind BASH by a name the script computes, as `read "BA$x"`.
NAMING_BUILTINS = frozenset({"getopts", "let", "mapfile", "read", "readarray", "eval", "trap"})
# The builtins that bind only the name an option gives: printf's -v and wait's -p.
NAMING_OPTIONS = {"printf": "v", "wait": "p"}
# What opens arithmetic in a word, (( )), $(( )), and $[ ], whose expression Bash evaluates, assignments included.
ARITHMETIC_OPENERS = ("$((", "$[", "((")
SOURCE_BUILTINS = frozenset({".", "source"})
# The builtins a command may bind a variable through, or run a builtin through, which a variable the script assigns
# one of these names makes a command word name.
BINDING_BUILTINS = DECLARATION_NAMES | NAMING_BUILTINS | SOURCE_BUILTINS | set(NAMING_OPTIONS) | {"builtin", "command"}
# Whether the script each shell_commands call reads, or one that runs it as eval or a trap does, binds BASH.
_BASH_BOUND: list[bool] = []


def is_running_bash(word: Word) -> bool:
    """Whether a word is the running bash's own BASH alone in double quotes, `"$BASH"` or `"${BASH}"` (RUNNING_BASH):
    unquoted, word splitting, IFS, and globbing may make its value other words, or none once unset clears it, so the
    next word runs, where a quoted empty word is a command name Bash refuses."""
    parts = [part for part in word.parts if part.kind != "text" or part.text]
    return [(part.kind, part.text) for part in parts] == RUNNING_BASH and all(part.quoted for part in parts)


def binds_running_bash(text: str, read: list[Command]) -> bool:
    """Whether a script may bind BASH, so that its value is no longer the running bash, given its text and its
    commands as every_command reads them. Failing closed, it may unless every whole word BASH its text holds, a
    comment, a here-document, a redirection's descriptor, and an eval's or a trap's text included, is a word that is
    BASH alone (is_running_bash) read as a command's program (_running_bash_programs), unless no word once Bash removes
    its quotes (_unquoted) and no here-document body once its backslashes go (_unescaped) holds one, which no program
    word does, as `declare 'BA'SH=x` and `read BA\\SH` would, and unless the text holds no
    indirection (INDIRECTION), no arithmetic holds a name only running settles (_computes_in_arithmetic), and no
    command binds a name the text cannot show (_simple_binds_running_bash).

    Limits: Bash can still assign BASH where this reading evaluates nothing, so a script that does is read as the
    program the word names, as bash; no repository script writes any of them: arithmetic that evaluates a variable's
    value as an expression, as `y=BA$s=1; : $((y))`, or a value assigned to a variable declared integer; the operands of
    `[[ ]]`'s arithmetic tests, as -eq; an array subscript, and a substring's offset or length, holding a name only
    running settles; a printf or wait option word only running settles wholly, as `printf "$format"`; an ANSI-C string
    whose escapes spell the name, as `declare $'\\x42ASH'=x`, whose text the grammar does not decode; a coprocess's name
    written with a quote, an escape, or an expansion, as `coproc BA'SH' { :; }`; an unset of a name only running
    settles, as `unset "BA$x"`, which leaves BASH empty; and a builtin named by a variable the script computes or never
    assigns, as `"$b" "BA$x"` with b from the environment, since failing closed there would refuse every program a
    variable names, as update.sh's "$PYTHON"; one the script assigns a builtin's name, as `b=read`, binds
    (_builtin_variables)."""
    if INDIRECTION in text:
        return True
    programs = sum(_running_bash_programs(command) for command in read if isinstance(command, Simple))
    if len(NAMES_RUNNING_BASH.findall(text)) != programs:
        return True
    builtins = _builtin_variables(read)
    for command in read:
        words = expanded_words(command)
        if any(_computes_in_arithmetic(word.raw) or NAMES_RUNNING_BASH.search(_unquoted(word)) for word in words):
            return True
        bodies = [document.body for document in here_documents(command)]
        if any(_computes_in_arithmetic(body) or NAMES_RUNNING_BASH.search(_unescaped(body)) for body in bodies):
            return True
        if isinstance(command, Simple) and _simple_binds_running_bash(command, builtins):
            return True
    return False


def _builtin_variables(read: list[Command]) -> set[str]:
    """The variables a script assigns, before a command or as a declaration's argument, a value naming one of the
    BINDING_BUILTINS, as `b=read`."""
    named: set[str] = set()
    for command in (command for command in read if isinstance(command, Simple)):
        for assignment in (word.assignment for word in command.words if word.assignment is not None):
            value = assignment.value
            if all(part.kind == "text" for part in value) and "".join(part.text for part in value) in BINDING_BUILTINS:
                named.add(assignment.name)
    return named


def _unquoted(word: Word) -> str:
    """A word's text once Bash removes its quotes and backslashes, as its text parts hold it, with a NUL in place of
    each part only running settles, so `'BA'SH` and `BA\\SH` read as BASH, and "$BASH", a parameter, holds none."""
    return "".join(part.text if part.kind == "text" else "\0" for part in word.parts)


def _unescaped(body: str) -> str:
    """A here-document's body without its backslashes and the newlines they escape, failing closed for a backslash
    Bash keeps."""
    return body.replace("\\\n", "").replace("\\", "")


def _computes_in_arithmetic(text: str) -> bool:
    """Whether a word's or a here-document's text opens arithmetic (ARITHMETIC_OPENERS) and holds, past its openers, a
    `$` or a backquote, which may make the name an assignment in it binds, as `(( BA$x = 1 ))`; failing closed, one
    outside the arithmetic counts too."""
    if not any(opener in text for opener in ARITHMETIC_OPENERS):
        return False
    rest = text.replace("$((", "").replace("$[", "")
    return "$" in rest or "`" in rest


def _running_bash_programs(command: Simple) -> int:
    """1 for a simple command whose program, or the program a wrapper of it runs as unwrapped reads one, is a word
    that is BASH alone, and 0 for any other."""
    words, _ = reading_words(command, running_bash=True)
    while words:
        if words[0] == RUNNING_BASH_TEXT:
            return 1
        words = unwrapped([bash_program(words[0]), *words[1:]])
    return 0


def _simple_binds_running_bash(command: Simple, builtins: set[str]) -> bool:
    """Whether a simple command may bind BASH by a name binds_running_bash cannot read in its text, or runs, by a
    command word that is a variable alone, `$b` or `${b}`, quoted or not, one of `builtins`, which the script assigns
    a builtin's name."""
    prefix = list(itertools.takewhile(lambda word: word.assignment is not None, command.words))
    words = builtin_words(command.words[len(prefix) :])
    if not words:
        return False
    program = settled_text(words[0])
    parts = [part for part in words[0].parts if part.kind != "text" or part.text]
    if program is None and len(parts) == 1 and parts[0].kind == "parameter" and parts[0].text in builtins:
        return True
    if program in SOURCE_BUILTINS:
        return True
    arguments = words[1:]
    texts = [settled_text(word) for word in arguments]
    if program in DECLARATION_NAMES:
        options = itertools.takewhile(lambda text: text != "--", texts)
        if program in NAMEREF_BUILTINS and any(text and text.startswith("-") and "n" in text for text in options):
            return True
        return any(word.assignment is None and text is None for word, text in zip(arguments, texts, strict=True))
    if program in NAMING_BUILTINS:
        return any(text is None for text in texts)
    letter = NAMING_OPTIONS.get(program or "")
    return letter is not None and _option_names_unsettled(arguments, texts, letter)


def _option_names_unsettled(arguments: list[Word], texts: list[str | None], letter: str) -> bool:
    """Whether an option word, alone or in a bundle such as `-np`, gives the option `letter` a name only running
    settles: in the same word, as `-v"$name"`, or as the next word, as `-v "$name"`."""
    for place, (word, text) in enumerate(zip(arguments, texts, strict=True)):
        if text is None:
            lead = "".join(part.text for part in itertools.takewhile(lambda part: part.kind == "text", word.parts))
            if lead.startswith("-") and letter in lead[1:]:
                return True
        elif text.startswith("-") and not text.startswith("--") and letter in text[1:]:
            given = text[text.index(letter, 1) + 1 :]
            if not given and (texts[place + 1] if place + 1 < len(texts) else "") is None:
                return True
    return False


# What reading_words reads such a word as, which shell_commands reads as bash where it reads a program and records as
# `$BASH` everywhere else; no word a script writes reads as it, since a written % stays text beside the rest.
RUNNING_BASH_TEXT = "%running-bash%"


def reading_words(command: Simple, running_bash: bool = False) -> tuple[list[str], dict[str, str]]:
    """A simple command's words from its program, as command_words gives them, with each part only running settles
    UNREAD_PART, then the word's place among them and a %, so each word holding one is told apart from another, and a
    word Bash makes other words of, a glob or a brace expansion (expands_to_words), that text and GLOB_TAG after its
    own, so a
    subscript's substitution stays read and a script eval, a shell's -c, or a trap runs from such a word keeps its
    first program's name; and each such word beside the word as the script writes it. Given `running_bash`, for a
    command of a script that never binds BASH (binds_running_bash), a word that is the running bash's own BASH alone,
    `"$BASH"` or `"${BASH}"` (is_running_bash), is RUNNING_BASH_TEXT."""
    words = command.words[len(command.words) - len(command_words(command)) :]
    reading: list[str] = []
    written: dict[str, str] = {}
    for place, word in enumerate(words):
        if running_bash and is_running_bash(word):
            reading.append(RUNNING_BASH_TEXT)
            continue
        placed = f"{UNREAD_PART}{place}%"
        parts = tuple(Part("text", placed) if unsettled_part(part) else part for part in word.parts)
        text = word_text(Word(word.raw, parts))
        if expands_to_words(word):
            text += placed + GLOB_TAG
        reading.append(text)
        if placed in text:
            written[text] = word.raw
    return reading, written


def _as_written(name: str, written: dict[str, str]) -> str:
    """An UNREAD_PROGRAM name with each word reading_words placed given back as the script writes it, and any part
    only running settles left, from a script eval, a shell's -c, a trap's action, or env -S runs, as UNREAD_WORD;
    any other name unchanged."""
    if not name.startswith(UNREAD_PROGRAM) or UNREAD_PART not in name:
        return name
    text = name.removeprefix(UNREAD_PROGRAM)
    for read, raw in written.items():
        text = text.replace(read, raw)
    return f"{UNREAD_PROGRAM}{PLACED_PART.sub(UNREAD_WORD, text)}"


def powershell_script_commands(script: str) -> tuple[tuple[str, ...], ...]:
    """The words of each external command one PowerShell script runs, as powershell_readings reads them: the
    PowerShellReader through which ejryan89-skill-core's git_subcommands reads the script a start-up runs."""
    return _powershell_script_reading(script).commands


# The contexts deployer/render.py gives a fence of commands for a command shell: a POSIX shell's, fish's, and cmd's.
COMMAND_SHELL_CONTEXTS = frozenset(render.FENCE_CONTEXT[label] for label in SHELL_FENCES)


def _fences(markdown: str, *contexts: str) -> list[str]:
    """The body of each fence that deployer/render.py renders in one of these contexts: shell for a Bash, sh, zsh, or
    console fence, and powershell for a PowerShell, ps1, or pwsh fence. A fence left open runs to the end of what holds
    it, as the renderer reads it, so its commands are held like any other's; unclosed_fence_problems reports it. Each
    line is read as CommonMark gives it to the fence's content, without the indentation of the fence and of the list
    items that hold it, so an indented fence's here-document closes at its delimiter. A `console` fence is read whole,
    a session's prompts and output included, which audit-skill reads apart; no fence here is labelled `console`, and a
    line read so names more programs to declare, not fewer."""
    lines = text_lines(markdown)
    return [
        "\n".join(fence.content(lines[index]) for index in fence.body())
        for fence in find_fences(lines)
        if render.fence_context(fence) in contexts
    ]


# The calls that start a command, as call_tables' PROCESS_STARTS names them, and the position and keyword of the
# argument that names it. An event loop's runner methods are named under EVENT_LOOP and count on any receiver.
COMMAND_RUNNERS: dict[str, tuple[int, str]] = {name: start.command for name, start in PROCESS_STARTS.items()}
# The runners that run their command through a shell, whose every program the Bash reader reads; a runner that hands its
# keywords to subprocess.Popen does too when given shell= anything but False.
SHELL_RUNNERS = frozenset(name for name, start in PROCESS_STARTS.items() if start.through_shell)
# The runners that hand their keywords to subprocess.Popen, whose executable= replaces the program the command names.
EXECUTABLE_RUNNERS = frozenset(name for name, start in PROCESS_STARTS.items() if start.popen_keywords)
# ejryan89-skill-core's clients: each runs its one command for every call a script makes through it.
CLIENT_CLASSES = {"git_client.GitClient": "git", "github_client.GitHubClient": "gh"}
# shutil.which finds the program a script then runs. A script that takes it as an injected service calls it by its
# own name, such as services.which("dotnet"), so a call of any function named which counts too, and so do
# ejryan89-skill-core's locator's find_executable, find_program, and find_only_program, which the deployer's
# platform_support also names, find_executables, which lists every match in its search order, and path_programs, which
# lists every match on PATH. A lookup takes the program's name first, or by one of LOOKUP_KEYWORDS.
COMMAND_LOOKUP = "shutil.which"
LOOKUP_NAMES = frozenset(
    {"which", "path_programs", "find_executable", "find_executables", "find_program", "find_only_program"}
)
LOOKUP_KEYWORDS = frozenset({"cmd", "name"})
COMMAND_SPLIT = "shlex.split"
# Calls whose result names the program their first argument does: a path or text conversion, a copy into a list or a
# tuple, a split or a join of a command, ejryan89-skill-core's located_command, which names a command's program by the
# path the locator finds for it, and path_containment's resolutions of a path; and the path methods that do the same for
# the path they are called on.
PROGRAM_CONVERSIONS = frozenset(
    {
        "executable_locator.located_command",
        "path_containment.resolved_path",
        "path_containment.strictly_resolved_path",
        "str",
        "list",
        "tuple",
        "os.fspath",
        "os.path.abspath",
        "os.path.normpath",
        "os.path.realpath",
        "pathlib.Path",
        "pathlib.PurePath",
        "shlex.join",
        COMMAND_SPLIT,
    }
)
PATH_METHODS = frozenset({"absolute", "resolve"})
# The interpreter running the script, which "Commands skills may run" calls by the platform's Python command.
INTERPRETER = "sys.executable"
INTERPRETER_PROGRAM = platform_support.PYTHON
# A module states why it starts a command whose program the policy cannot read beside the code, as a module-level
# COMMANDS_ALLOWED = {scope: reason}, where a scope is the function or class holding what cannot be read, by qualified
# name, or a module-level assignment's target. An allowance the module no longer needs is reported.
COMMANDS_ALLOWANCE = "COMMANDS_ALLOWED"


@dataclass(frozen=True)
class Unreadable:
    """A place the program a command starts cannot be read from, and what it holds."""

    node: ast.AST
    description: str

    @property
    def line(self) -> int:
        return int(getattr(self.node, "lineno", 0))


# What the reader finds for a command: the string literal that names its program, or where it cannot read one.
Source = ast.Constant | Unreadable
Function = ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda


@dataclass
class Question:
    """What one reading of a command expression, CommandReader.program_literals, has read. `cut` is the placeholders
    the `%` and `.format()` expressions above the current one cut each source's text at, in the order they apply to
    it, each once, since a second cut at the same placeholder changes nothing. `reading` holds the keys whose read is
    on the current path, a cycle when reached again; `read` holds each key whose read is done, with the cut it was
    read under, since what a key gives depends on the key and on that cut."""

    cut: tuple[str, ...] = ()
    reading: set[tuple[str, object]] = field(default_factory=set)
    read: set[tuple[str, object, tuple[str, ...]]] = field(default_factory=set)

    def on_path(self, key: tuple[str, object]) -> bool:
        return key in self.reading

    def done(self, key: tuple[str, object]) -> bool:
        return (*key, self.cut) in self.read

    def start(self, key: tuple[str, object]) -> None:
        self.reading.add(key)

    def finish(self, key: tuple[str, object]) -> None:
        self.reading.discard(key)
        self.read.add((*key, self.cut))


@dataclass(frozen=True)
class _Element:
    """A name bound to each element of a collection in turn, by a for loop or a comprehension."""

    collection: ast.expr


Binding = ast.expr | _Element | None


@dataclass(frozen=True)
class _Cut:
    """A `%` or `.format()` a run of links passed: the placeholder its sources are cut at on the way back, the kind
    its findings name, and the cut the question had before it."""

    placeholder: str
    kind: str
    outer: tuple[str, ...]


# What a link does on the way back: a cut's prefixes, or a key's finish.
_Exit = _Cut | tuple[str, object]


def _is_lookup(call: ast.Call, aliases: dict[str, str]) -> bool:
    """Whether a call looks a program up: shutil.which under any name its imports give it, or a function named in
    LOOKUP_NAMES."""
    function = call.func
    if isinstance(function, ast.Attribute) and function.attr in LOOKUP_NAMES:
        return True
    return (isinstance(function, ast.Name) and function.id in LOOKUP_NAMES) or (
        qualified_name(function, aliases) == COMMAND_LOOKUP
    )


def _lookup_argument(call: ast.Call) -> ast.expr | None:
    """The name a lookup looks up: its first argument, or its cmd or name keyword."""
    return call_argument(call, 0, *sorted(LOOKUP_KEYWORDS))


def _program_name(command: str) -> str | None:
    """The program a command string starts, by its first word and without a .exe suffix, or None for a path or a word
    that names no program."""
    words = command.split(None, 1)
    name = words[0] if words else ""
    name = platform_support.program_name(name)
    return name if COMMAND_NAME.fullmatch(name) else None


# A word that names a program by a path: one holding a separator, or a Windows drive.
PATH_WORD = re.compile(r"[^/\\]*[/\\].*|[A-Za-z]:.*")


def _read_literal(source: ast.Constant) -> Source:
    """What a string literal a command starts names: the literal itself when its first word names a program, the
    executable's base name, without a .exe suffix, when the whole literal is one path to it, and Unreadable for a path
    spaces or arguments follow, which could be part of the path or not, or for a literal that names no program."""
    value = str(source.value)
    if _program_name(value):
        return source
    words = value.split()
    if not words or not PATH_WORD.fullmatch(words[0]):
        return Unreadable(source, f"the program in `{ast.unparse(source)}`, which names none")
    if len(words) > 1:
        return Unreadable(source, f"the program in `{ast.unparse(source)}`, a path that a space may be part of")
    name = "" if words[0][-1] in "/\\" else platform_support.program_name(PureWindowsPath(words[0]).name)
    if not COMMAND_NAME.fullmatch(name):
        return Unreadable(source, f"the program in `{ast.unparse(source)}`, a path that names none")
    return ast.copy_location(ast.Constant(name), source)


def _text_constant(node: ast.Constant) -> ast.Constant:
    """A string or bytes literal as the text it holds, so a bytes command names its program as a string one does."""
    value = node.value.decode("utf-8", "replace") if isinstance(node.value, bytes) else node.value
    return ast.copy_location(ast.Constant(value), node)


def _read_literals(sources: list[Source]) -> list[Source]:
    return [_read_literal(source) if isinstance(source, ast.Constant) else source for source in sources]


def _reached_name(node: ast.expr, resolver: CallableResolver) -> str:
    """The dotted name an expression stands for through the module's imports, the names it binds to one, and a module
    it reaches by its name, as module_lookup reads it: subprocess.run for importlib.import_module("subprocess").run,
    and ?.run, COMPUTED_NAME standing for the module, for importlib.import_module(name).run; "" for none."""
    if isinstance(node, ast.Attribute):
        base = _reached_name(node.value, resolver)
        return f"{base}.{node.attr}" if base else ""
    return module_lookup(node, resolver) or (resolver.name(node) if isinstance(node, ast.Name) else "")


def _type_uses(tree: ast.Module, resolver: CallableResolver) -> set[int]:
    """The nodes that use a class as a type, which starts nothing: an annotation, a type statement's value, a type
    parameter's bound, a subscripted generic such as subprocess.Popen[bytes], and the class isinstance or issubclass
    checks against. A subscripted generic is a name or an attribute; a collection indexed where it is written, as
    {"run": subprocess.run}["run"], hands on each runner it holds."""
    roots: list[ast.expr] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.arg | ast.AnnAssign) and node.annotation is not None:
            roots.append(node.annotation)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.returns is not None:
            roots.append(node.returns)
        elif isinstance(node, ast.TypeAlias):
            roots.append(node.value)
        elif isinstance(node, ast.TypeVar) and node.bound is not None:
            roots.append(node.bound)
        elif isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name | ast.Attribute):
            roots.append(node.value)
        elif isinstance(node, ast.Call) and resolver.name(node.func) in {"isinstance", "issubclass"}:
            roots += node.args[1:2]
    return {id(found) for root in roots for found in ast.walk(root)}


class _NameBindings:
    """Every value the module binds each name to, in the lexical scope that owns the name: an assigned value, each
    element of what a loop or a comprehension walks, or None for a store whose value the reader cannot read, such as
    a with statement's target, an import, a type statement, a type parameter, or an unpacking it cannot pair. A
    function's parameters are read through its calls instead."""

    def __init__(self, tree: ast.Module, resolver: CallableResolver) -> None:
        self.scopes = resolver.scopes
        self.values: dict[tuple[int, str], list[Binding]] = defaultdict(list)
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    self._bind(target, node.value, node)
            elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and node.value is not None:
                self._bind(node.target, node.value, node)
            elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
                element = _Element(node.iter) if isinstance(node.target, ast.Name) else None
                self._bind(node.target, element, node.target)
            elif isinstance(node, ast.withitem) and node.optional_vars is not None:
                self._bind(node.optional_vars, None, node.optional_vars)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    self.values[self.key(node, (alias.asname or alias.name).split(".")[0])].append(None)
            elif isinstance(node, ast.TypeAlias):
                self._bind(node.name, None, node.name)
            elif isinstance(node, TYPE_PARAMETERS):
                self.values[self.key(node, node.name)].append(None)

    def key(self, node: ast.AST, name: str) -> tuple[int, str]:
        """The scope that owns a name where node uses or stores it, and the name."""
        scope = self.scopes.get(id(node))
        owner = scope.owner(name) if scope is not None else None
        return (id(owner) if owner is not None else 0, name)

    def _bind(self, target: ast.expr, value: Binding, anchor: ast.AST) -> None:
        """Bind each name a target stores: a name to value, and each name an unpacking stores to the item it pairs
        with, or to None when it cannot pair them. A walrus target is placed by its expression, its anchor."""
        if isinstance(target, ast.Starred):
            self._bind(target.value, None, anchor)
        elif isinstance(target, ast.Name):
            self.values[self.key(target if id(target) in self.scopes else anchor, target.id)].append(value)
        elif isinstance(target, (ast.Tuple, ast.List)):
            items = value.elts if isinstance(value, (ast.Tuple, ast.List)) else []
            paired = len(items) == len(target.elts) and not any(isinstance(item, ast.Starred) for item in target.elts)
            for index, item in enumerate(target.elts):
                self._bind(item, items[index] if paired else None, anchor)

    def of(self, node: ast.Name) -> tuple[tuple[int, str], list[Binding]]:
        """The key of the name a node uses, and every value its scope binds it to."""
        key = self.key(node, node.id)
        return key, self.values.get(key, [])


def _scope_names(tree: ast.Module) -> dict[int, str]:
    """The scope holding each node, by its id, as scoped_nodes names it."""
    return {id(node): scope for node, scope in scoped_nodes(tree.body)}


def _own_nodes(function: Function) -> list[ast.AST]:
    """The nodes of a function's body, without those of the functions and classes it defines."""
    pending: list[ast.AST] = [*function.body] if isinstance(function.body, list) else [function.body]
    found: list[ast.AST] = []
    while pending:
        node = pending.pop()
        found.append(node)
        pending += [
            child
            for child in ast.iter_child_nodes(node)
            if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda))
        ]
    return found


def _calls(call: ast.Call, name: str) -> bool:
    """Whether a call may call the function of that name: by the name itself, or as a method of anything."""
    function = call.func
    return (isinstance(function, ast.Name) and function.id == name) or (
        isinstance(function, ast.Attribute) and function.attr == name
    )


def _argument(function: Function, parameter: ast.arg, call: ast.Call) -> ast.expr | Unreadable | None:
    """What a call passes a parameter: its argument, its default when it passes none, None when it has neither, or
    Unreadable when an unpacked argument may hold it."""
    arguments = function.args
    keyword = next((item.value for item in call.keywords if item.arg == parameter.arg), None)
    if keyword is not None:
        return keyword
    positional = [*arguments.posonlyargs, *arguments.args]
    bound = isinstance(call.func, ast.Attribute) and bool(positional) and positional[0].arg in {"self", "cls"}
    unpacked = any(isinstance(item, ast.Starred) for item in call.args) or any(
        item.arg is None for item in call.keywords
    )
    if parameter in positional:
        index = positional.index(parameter) - bound
        if 0 <= index < len(call.args) and not unpacked:
            return call.args[index]
    if unpacked:
        return Unreadable(call, f"the program in `{ast.unparse(call)}`, which unpacks its arguments")
    if parameter in positional:
        offset = positional.index(parameter) - (len(positional) - len(arguments.defaults))
        return arguments.defaults[offset] if offset >= 0 else None
    return arguments.kw_defaults[arguments.kwonlyargs.index(parameter)]


def _prefixes(sources: list[Source], placeholder: str, kind: str) -> list[Source]:
    """Each string's literal prefix before its first placeholder, or Unreadable where that prefix names no program."""
    found: list[Source] = []
    for source in sources:
        if isinstance(source, ast.Constant) and isinstance(source.value, str) and placeholder in source.value:
            prefix = source.value.split(placeholder, 1)[0]
            if _program_name(prefix):
                found.append(ast.copy_location(ast.Constant(prefix), source))
            else:
                found.append(Unreadable(source, f"{kind} command without a literal program prefix"))
        else:
            found.append(source)
    return found


class CommandReader:
    """The programs a Python module runs, each call resolved through the module's imports and each command it passes
    followed to what names its program: a literal the module binds the name to, a lookup, or, for a parameter, what
    each call of its function in the module passes. A literal path names its program by its base name. Where none can
    be read, the reader says so, as it does for a runner the module hands on as a value or takes by getattr, so a
    command whose program it cannot read never passes unseen.
    """

    def __init__(
        self,
        tree: ast.Module,
        runners: Mapping[str, tuple[int, str]] = COMMAND_RUNNERS,
        clients: Mapping[str, str] = CLIENT_CLASSES,
    ) -> None:
        self.tree = tree
        self.runners = runners
        self.known_clients = clients
        self.runner_attributes = frozenset(runner.rpartition(".")[2] for runner in runners)
        self.resolver = CallableResolver(tree)
        self.bindings = _NameBindings(tree, self.resolver)
        self.scope_names = _scope_names(tree)
        self.calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
        self.called = {id(call.func) for call in self.calls}
        # The values the module binds a name to, which a call through that name is resolved by.
        self.alias_values = {
            id(value)
            for scope in {id(scope): scope for scope in self.resolver.scopes.values()}.values()
            for values in scope.bindings.values()
            for value in values
            if isinstance(value, ast.expr)
        }
        # The names the module uses other than by calling them, such as a function it hands on as a value.
        self.handed_on = {
            node.id if isinstance(node, ast.Name) else node.attr
            for node in ast.walk(tree)
            if (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)) or isinstance(node, ast.Attribute)
            if id(node) not in self.called
        }
        # The functions other modules may call: the module's own and its classes' methods, by a public name.
        self.public = {
            id(definition)
            for statement in tree.body
            for definition in ([statement] if not isinstance(statement, ast.ClassDef) else statement.body)
            if isinstance(definition, (ast.FunctionDef, ast.AsyncFunctionDef)) and not definition.name.startswith("_")
        }
        self.functions: dict[str, list[Function]] = defaultdict(list)
        self.parameters: dict[tuple[int, str], tuple[Function, ast.arg]] = {}
        self.parameter_functions: dict[int, Function] = {}
        self.attributes: dict[str, list[ast.expr]] = defaultdict(list)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                self._read_function(node)
            elif isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
                for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    if isinstance(target, ast.Attribute):
                        self.attributes[target.attr].append(node.value)
        self.clients = self._client_classes()
        self._texts: dict[int, ast.Constant] = {}
        self._commands: dict[frozenset[str], set[str]] = {}
        self._named_programs: set[str] | None = None
        self._problems: dict[str, list[str]] = {}
        self._unreadable: list[Unreadable] | None = None

    def _client_classes(self) -> dict[str, str]:
        """The command each ejryan89-skill-core client runs, by the client's qualified name, with each subclass of one
        another module defines that the reader was given, as skill_client_classes reads them, and the module's own
        classes that derive from one, each by its local name, so a call through a subclass runs the client's command."""
        clients = dict(self.known_clients)
        classes = [node for node in ast.walk(self.tree) if isinstance(node, ast.ClassDef)]
        while True:
            derived = {
                f"<local>.{node.name}": command
                for node in classes
                if f"<local>.{node.name}" not in clients
                for base in node.bases
                if (command := _client_command(clients, self.resolver.name(base)))
            }
            if not derived:
                return clients
            clients.update(derived)

    def client_command(self, name: str) -> str | None:
        """The command a call of a qualified name runs as a client, or None for a name that is no client's."""
        return _client_command(self.clients, name)

    def _read_function(self, function: Function) -> None:
        if not isinstance(function, ast.Lambda):
            self.functions[function.name].append(function)
        arguments = function.args
        variadic = [argument for argument in (arguments.vararg, arguments.kwarg) if argument is not None]
        for argument in [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs, *variadic]:
            self.parameters[(id(self.resolver.scopes[id(argument)]), argument.arg)] = (function, argument)
            self.parameter_functions[id(argument)] = function

    def program_literals(self, node: ast.expr | None, question: Question | None = None) -> list[Source]:
        """What names the program a command expression runs: a string, the first item of a list or tuple, the left
        side of a +, the literal prefix of an f-string or of a % or .format() string, what a join, a split, a path
        conversion, or a lookup is given, what one of the module's own functions returns, every value a name is bound
        to, and, for a parameter, what every call of its function passes it. Anything else is Unreadable, and so is an
        f-string or a format whose prefix names no program.

        One question, the reading of one expression, follows each binding, function, collection, attribute, and
        parameter once under each cut, the placeholders a `%` or `.format()` above it cuts its sources' text at, as
        `question` records them. Outside a cycle, what a key gives depends on the key and that cut, and the answer is
        a union of sources, so a key read again under the same cut adds nothing new and is not walked again, while one
        reached under another cut is read again, since that route keeps different text. What is placed at the
        expression that reached a key, the Unreadable for a name bound to nothing the module reads or a function that
        returns none, is still given at each such expression. A key on the path, under any cut, is a cycle and gives
        nothing, as a walk with a set of the keys on its path gives.

        A stated limit: inside a cycle through a `%` or `.format()`, a key on the path cuts off a route that reaches it
        under another cut, so that route's cut source, a cut prefix or its "without a literal program prefix"
        finding, can be missing, while the uncut literal is still given. `prefix = command` after
        `command = prefix % part` in a loop, run as `prefix if flag else command`, gives `'git status %s; curl x'` but
        not `'git status '`; no module here rebinds a command from its own cut.

        A run of links that each hand one value on, a conversion, a lookup, a list's first item, the left side of a +,
        an unpacking, a walrus, a path method, a join, a `%` or `.format()` cut, or a name bound once, one statement
        each, is walked in a loop, never recursing once per link: what each link does on the way back, a key's finish
        and a cut's prefixes, is kept in order and done in reverse once the run's end is read. A stated limit, failing
        closed: a link with more than one way on, an if-expression, an or, a name bound more than once, a function's
        return, an attribute, or a parameter, recurses once per such link, so a run of thousands of those ends the
        policy in a RecursionError rather than a pass; no module here writes one."""
        question = Question() if question is None else question
        exits: list[_Exit] = []
        node = self._run_end(node, question, exits)
        found = self._end_sources(node, question)
        for exit_ in reversed(exits):
            if isinstance(exit_, _Cut):
                question.cut = exit_.outer
                found = _prefixes(found, exit_.placeholder, exit_.kind)
            else:
                question.finish(exit_)
        return found

    def _run_end(self, node: ast.expr | None, question: Question, exits: list[_Exit]) -> ast.expr | None:
        """The node a run of single links from a command expression ends at, None for one that gives nothing, each
        link's way back added to exits in the order the run takes them: a cut entered, or a name's key started."""
        while True:
            following = self._next_link(node, question, exits)
            if following is node:
                return node
            node = following

    def _next_link(self, node: ast.expr | None, question: Question, exits: list[_Exit]) -> ast.expr | None:
        """The one node a link hands its value on to, or the node itself when it is no single link: a name bound
        once and already on the path, or already read under this cut, gives nothing, as None."""
        if isinstance(node, (ast.Starred, ast.NamedExpr, ast.Await)):
            return node.value
        if isinstance(node, (ast.List, ast.Tuple)) and node.elts:
            return node.elts[0]
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            empty = isinstance(node.left, (ast.List, ast.Tuple)) and not node.left.elts
            return node.right if empty else node.left
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
            return self._enter_cut(node.left, "%", "%-format", question, exits)
        if isinstance(node, ast.Call):
            return self._call_link(node, question, exits)
        if isinstance(node, ast.Name):
            return self._name_link(node, question, exits)
        return node

    def _enter_cut(
        self, node: ast.expr, placeholder: str, kind: str, question: Question, exits: list[_Exit]
    ) -> ast.expr:
        """The string a `%` or `.format()` fills in, read on under the question's cut with this placeholder applied
        first, each source cut at its first placeholder on the way back."""
        outer = question.cut
        question.cut = (placeholder, *(applied for applied in outer if applied != placeholder))
        exits.append(_Cut(placeholder, kind, outer))
        return node

    def _call_link(self, call: ast.Call, question: Question, exits: list[_Exit]) -> ast.expr | None:
        function = call.func
        if _is_lookup(call, self.resolver.aliases(function)):
            return _lookup_argument(call)
        if self.resolver.name(function) in PROGRAM_CONVERSIONS and call.args:
            return call.args[0]
        if isinstance(function, ast.Attribute):
            receiver = function.value
            if function.attr in PATH_METHODS:
                return receiver
            if function.attr == "format":
                return self._enter_cut(receiver, "{", ".format()", question, exits)
            if function.attr == "join" and isinstance(receiver, ast.Constant) and isinstance(receiver.value, str):
                return call.args[0] if call.args else None
        return call

    def _name_link(self, node: ast.Name, question: Question, exits: list[_Exit]) -> ast.expr | None:
        """The one value a name that is no parameter is bound to, read under its key, or None when that key is on the
        path or read under this cut; the name itself for any other name, which _name_sources reads."""
        key, values = self.bindings.of(node)
        value = values[0] if len(values) == 1 else None
        if self.parameters.get(key) is not None or not isinstance(value, ast.expr):
            return node
        read = ("name", key)
        if question.on_path(read) or question.done(read):
            return None
        question.start(read)
        exits.append(read)
        return value

    def _end_sources(self, node: ast.expr | None, question: Question) -> list[Source]:
        """What names the program at the end of a run of single links: a literal, an f-string's prefix, or what each
        way on from an if-expression, an or, a call of the module's own function, a name, or an attribute gives."""
        if node is None:
            return []
        if isinstance(node, ast.Constant):
            return [self._as_text(node)] if isinstance(node.value, (str, bytes)) else []
        if isinstance(node, ast.JoinedStr):
            first = node.values[0] if node.values else None
            if isinstance(first, ast.Constant) and isinstance(first.value, str) and _program_name(first.value):
                return [first]
            return [Unreadable(node, "f-string command without a literal program prefix")]
        if isinstance(node, (ast.List, ast.Tuple)):
            return [Unreadable(node, f"the program in `{ast.unparse(node)}`, which the module fills in elsewhere")]
        if isinstance(node, ast.IfExp):
            return self.program_literals(node.body, question) + self.program_literals(node.orelse, question)
        if isinstance(node, ast.BoolOp):
            return [found for value in node.values for found in self.program_literals(value, question)]
        if isinstance(node, ast.Call):
            return self._returned(node, question)
        if isinstance(node, ast.Name):
            return self._name_sources(node, question)
        if isinstance(node, ast.Attribute):
            return self._attribute_sources(node, question)
        return [Unreadable(node, f"the program in `{ast.unparse(node)}`")]

    def _as_text(self, node: ast.Constant) -> ast.Constant:
        """A string literal itself, or a bytes literal as the string it holds, placed in the literal's scope."""
        if isinstance(node.value, str):
            return node
        if id(node) not in self._texts:
            self._texts[id(node)] = _text_constant(node)
            self.scope_names[id(self._texts[id(node)])] = self.scope_names.get(id(node), MODULE_SCOPE)
        return self._texts[id(node)]

    def _returned(self, call: ast.Call, question: Question) -> list[Source]:
        """What a call of one of the module's own functions returns, or Unreadable for any other call."""
        function = call.func
        name = function.attr if isinstance(function, ast.Attribute) else getattr(function, "id", "")
        own = not isinstance(function, ast.Name) or self.resolver.name(function) == f"<local>.{name}"
        definitions = self.functions.get(name, []) if own else []
        if not definitions:
            return [Unreadable(call, f"the program in `{ast.unparse(call)}`")]
        found: list[Source] = []
        for definition in definitions:
            key = ("returns", id(definition))
            if question.on_path(key):
                continue
            values = [node.value for node in _own_nodes(definition) if isinstance(node, ast.Return) and node.value]
            if not values:
                found.append(Unreadable(call, f"the program in `{ast.unparse(call)}`, whose function returns none"))
            if question.done(key):
                continue
            question.start(key)
            found += [source for value in values for source in self.program_literals(value, question)]
            question.finish(key)
        return found

    def _name_sources(self, node: ast.Name, question: Question) -> list[Source]:
        key, values = self.bindings.of(node)
        read = ("name", key)
        if question.on_path(read):
            return []
        parameter = self.parameters.get(key)
        found: list[Source] = []
        if parameter is None and (not values or None in values):
            found.append(Unreadable(node, f"the program in `{node.id}`, which the module binds to nothing it reads"))
        if question.done(read):
            return found
        question.start(read)
        for value in values:
            if isinstance(value, _Element):
                found += self._element_sources(value.collection, question)
            elif value is not None:
                found += self.program_literals(value, question)
        if parameter is not None:
            found += self._argument_sources(*parameter, question)
        question.finish(read)
        return found

    def _element_sources(self, collection: ast.expr, question: Question) -> list[Source]:
        """What names the program of each element of a collection a loop or a comprehension walks."""
        if isinstance(collection, (ast.List, ast.Tuple, ast.Set)):
            return [found for item in collection.elts for found in self.program_literals(item, question)]
        key, values = self.bindings.of(collection) if isinstance(collection, ast.Name) else ((0, ""), [])
        if values and all(isinstance(value, (ast.List, ast.Tuple, ast.Set)) for value in values):
            elements = ("elements", key)
            if question.on_path(elements) or question.done(elements):
                return []
            question.start(elements)
            sources = [
                found
                for value in values
                if isinstance(value, (ast.List, ast.Tuple, ast.Set))
                for found in self._element_sources(value, question)
            ]
            question.finish(elements)
            return sources
        return [Unreadable(collection, f"the program in each item of `{ast.unparse(collection)}`")]

    def _attribute_sources(self, node: ast.Attribute, question: Question) -> list[Source]:
        """The interpreter for sys.executable, or every value the module assigns an attribute of that name."""
        if self.resolver.name(node) == INTERPRETER:
            return [ast.copy_location(ast.Constant(INTERPRETER_PROGRAM), node)]
        values = self.attributes.get(node.attr, [])
        if not values:
            return [Unreadable(node, f"the program in `{ast.unparse(node)}`")]
        attribute = ("attribute", node.attr)
        if question.on_path(attribute) or question.done(attribute):
            return []
        question.start(attribute)
        sources = [found for value in values for found in self.program_literals(value, question)]
        question.finish(attribute)
        return sources

    def _argument_sources(self, function: Function, parameter: ast.arg, question: Question) -> list[Source]:
        """What every call of a function in the module passes a parameter that names a program, and Unreadable when
        the module may not hold every call: none calls it, it hands the function on as a value, other modules may call
        it by its public name, or the parameter is variadic."""
        name = "" if isinstance(function, ast.Lambda) else function.name
        variadic = parameter in (function.args.vararg, function.args.kwarg)
        calls = [call for call in self.calls if _calls(call, name)] if name and not variadic else []
        if not calls:
            return [
                Unreadable(parameter, f"the program in parameter {parameter.arg}, which no call in this module passes")
            ]
        found: list[Source] = []
        if name in self.handed_on:
            found.append(
                Unreadable(parameter, f"the program in parameter {parameter.arg}, whose function is passed on")
            )
        elif id(function) in self.public:
            found.append(
                Unreadable(parameter, f"the program in parameter {parameter.arg}, which other modules may pass")
            )
        read = ("parameter", id(parameter))
        if question.on_path(read) or question.done(read):
            return found
        question.start(read)
        for call in calls:
            argument = _argument(function, parameter, call)
            found += [argument] if isinstance(argument, Unreadable) else self.program_literals(argument, question)
        question.finish(read)
        return found

    def _runner(self, function: ast.expr) -> str:
        """The COMMAND_RUNNERS entry a callable expression names, or "" for none: through the module's imports, the
        names it binds to one, and a module it reaches by its name, as importlib.import_module("subprocess").run names
        subprocess.run, or an event loop's runner method called on any receiver."""
        original = self.resolver.original(function)
        for name in (self.resolver.name(function), _reached_name(original, self.resolver)):
            if name in self.runners:
                return name
        method = f"{EVENT_LOOP}.{original.attr}" if isinstance(original, ast.Attribute) else ""
        return method if method in self.runners else ""

    def _command_arguments(self, call: ast.Call) -> list[ast.expr | Unreadable]:
        """The argument of a COMMAND_RUNNERS call that names the program it starts, its executable= when it gives one,
        since that replaces the program and leaves the command's first item only the name the program is told, and
        nothing for another call."""
        name = self._runner(call.func)
        runner = self.runners.get(name)
        if runner is None:
            return []
        executable = next((item.value for item in call.keywords if item.arg == "executable"), None)
        if executable is not None and name in EXECUTABLE_RUNNERS:
            return [executable]
        argument = call_argument(call, *runner)
        if isinstance(argument, ast.Starred):
            return [Unreadable(call, f"the program in `{ast.unparse(call)}`, which unpacks its arguments")]
        return [] if argument is None else [argument]

    def _sources(self, call: ast.Call) -> list[Source]:
        return _read_literals(
            [
                found
                for argument in self._command_arguments(call)
                for found in ([argument] if isinstance(argument, Unreadable) else self.program_literals(argument))
            ]
        )

    def _names_a_runner(self, node: ast.expr) -> bool:
        """Whether an expression names a COMMAND_RUNNERS call, through the module's imports or any value the module
        binds the name to, even where a name bound more than once does not resolve. Each name is followed once per
        question, since whether a binding leads to a runner does not depend on the route to it."""
        pending = [node]
        seen: set[int] = set()
        while pending:
            current = pending.pop()
            if self._runner(current):
                return True
            scope = self.resolver.scopes.get(id(current))
            if not isinstance(current, ast.Name) or scope is None or id(current) in seen:
                continue
            seen.add(id(current))
            owner = scope.owner(current.id)
            values = owner.bindings[current.id] if owner is not None else []
            pending += [value for value in values if isinstance(value, (ast.Name, ast.Attribute))]
        return False

    def _takes_a_runner(self, lookup: AttributeLookup) -> bool:
        """Whether a lookup by name may take a runner: one a string literal names on its module, or on a module looked
        up by a computed name, or any attribute a computed name may name on a runner's module or such a module."""
        module = _reached_name(lookup.receiver, self.resolver)
        if not module:
            return False
        name = lookup.name
        if isinstance(name, ast.Constant):
            return isinstance(name.value, str) and (
                f"{module}.{name.value}" in self.runners
                or (module == COMPUTED_NAME and name.value.partition(".")[0] in self.runner_attributes)
            )
        return any(module == COMPUTED_NAME or runner.startswith(f"{module}.") for runner in self.runners)

    def _runners_handed_on(self) -> list[Unreadable]:
        """Each runner the module uses other than by calling it or binding a name to it, whose commands the reader
        cannot follow: one handed to functools.partial, map, a Thread's target, or a collection, or taken by any lookup
        by name attribute_lookups reads, and each runner's name taken from a module the module looks up by a computed
        name, which may be the runner's."""
        found: list[Unreadable] = []
        types = _type_uses(self.tree, self.resolver)
        for node in ast.walk(self.tree):
            lookups = attribute_lookups(node, lambda function: [self.resolver.name(function)])
            if any(self._takes_a_runner(lookup) for lookup in lookups):
                found.append(Unreadable(node, f"the program `{ast.unparse(node)}` runs, which a lookup by name takes"))
            elif (
                isinstance(node, ast.Attribute)
                and node.attr in self.runner_attributes
                and _reached_name(node.value, self.resolver) == COMPUTED_NAME
            ):
                found.append(
                    Unreadable(
                        node, f"the program `{ast.unparse(node)}` runs, from a module looked up by a computed name"
                    )
                )
            elif (
                isinstance(node, (ast.Name, ast.Attribute))
                and isinstance(node.ctx, ast.Load)
                and id(node) not in self.called
                and id(node) not in self.alias_values
                and id(node) not in types
                and self._names_a_runner(node)
            ):
                found.append(
                    Unreadable(node, f"the program `{ast.unparse(node)}` runs, which the module hands on as a value")
                )
        return found

    @staticmethod
    def _named(sources: list[Source]) -> list[tuple[int, str]]:
        return [
            (source.lineno, name)
            for source in sources
            if isinstance(source, ast.Constant)
            and isinstance(source.value, str)
            and (name := _program_name(source.value))
        ]

    def _runs_a_shell(self, call: ast.Call) -> bool:
        """Whether a runner call runs its command through a shell: one of SHELL_RUNNERS, or shell= anything but
        False given to a runner that hands it to subprocess.Popen."""
        name = self._runner(call.func)
        shell = next((item.value for item in call.keywords if item.arg == "shell"), None)
        given = shell is not None and not (isinstance(shell, ast.Constant) and not shell.value)
        return name in SHELL_RUNNERS or (name in EXECUTABLE_RUNNERS and given)

    def _shell_scripts(self, call: ast.Call) -> list[tuple[int, str]]:
        """The line and program of each command a script runs that a runner's list starts a shell with -c to run, the
        -c read among the shell's other options as shell_script_index reads it, up to the list's first item that is
        not a literal string, or starts pwsh or Windows PowerShell to run, as powershell_startup_programs reads it."""
        found: list[tuple[int, str]] = []
        for argument in self._command_arguments(call):
            items = argument.elts if isinstance(argument, (ast.List, ast.Tuple)) else []
            texts = [_text_constant(item).value if isinstance(item, ast.Constant) else None for item in items]
            literal = list(itertools.takewhile(lambda text: isinstance(text, str), texts))
            started = powershell_startup_programs([text if isinstance(text, str) else None for text in texts])
            if started is not None:
                found += [(call.lineno, name) for name in sorted(started)]
                continue
            words = [text for text in literal if isinstance(text, str)]
            if not words or platform_support.program_name(PureWindowsPath(words[0]).name) not in SCRIPT_SHELLS:
                continue
            index = shell_script_index(words[1:])
            if index is not None:
                script = items[index + 1]
                found += [(script.lineno, name) for name in sorted(shell_commands(words[index + 1]))]
        return found

    def started(self, call: ast.Call) -> list[tuple[int, str]]:
        """The line and program of each command a COMMAND_RUNNERS call may start, and nothing for another call: every
        program a command it runs through a shell names, as the Bash reader reads it, and every program the script a
        list starts a shell with -c to run names."""
        sources = self._sources(call)
        if self._runs_a_shell(call):
            named = [
                (source.lineno, name)
                for source in sources
                if isinstance(source, ast.Constant) and isinstance(source.value, str)
                for name in sorted(shell_commands(source.value))
            ]
        else:
            named = self._named(sources)
        return named + self._shell_scripts(call)

    def starts_process(self) -> bool:
        """Whether the module calls a command runner or an ejryan89-skill-core client, even with a dynamic command.

        An import, command lookup, or command list alone starts nothing. This does not say whether the process
        runs code from the target repository; that is the script's RUNS_REPOSITORY_CODE declaration.
        """
        return bool(self._runners_handed_on()) or any(
            self._runner(node.func) or self.client_command(self.resolver.name(node.func)) for node in self.calls
        )

    def scope(self, source: Unreadable) -> str:
        """The function, class, or module-level assignment holding what cannot be read, as COMMANDS_ALLOWED names it."""
        return self.scope_names.get(id(source.node), MODULE_SCOPE)

    def unreadable(self) -> list[Unreadable]:
        """Each place a command the module starts names a program the reader cannot read, once, in line order."""
        if self._unreadable is None:
            started = [source for call in self.calls for source in self._sources(call)]
            found = {
                (source.line, source.description, self.scope(source)): source
                for source in [*started, *self._runners_handed_on()]
                if isinstance(source, Unreadable)
            }
            self._unreadable = [found[key] for key in sorted(found)]
        return self._unreadable

    def declared_runner(self, source: Unreadable, module: str) -> bool:
        """Whether what cannot be read is the command parameter of a function COMMAND_RUNNERS names, whose command is
        read instead at every call of it."""
        function = self.parameter_functions.get(id(source.node))
        if function is None or isinstance(function, ast.Lambda) or id(function) not in self.public:
            return False
        runner = self.runners.get(f"{module}.{function.name}")
        positional = [*function.args.posonlyargs, *function.args.args]
        return runner is not None and positional[runner[0] : runner[0] + 1] == [source.node]

    def problems(self, path: str) -> list[str]:
        """Each call through an alias that cannot be resolved, and each command whose program cannot be read where the
        module's COMMANDS_ALLOWED does not state why, then each allowance the module no longer needs."""
        if path not in self._problems:
            self._problems[path] = self._read_problems(path)
        return list(self._problems[path])

    def _read_problems(self, path: str) -> list[str]:
        problems = self.resolver.problems(path)
        allowed = module_allowance(self.tree, COMMANDS_ALLOWANCE)
        if allowed is None:
            problems.append(f"{path}: {COMMANDS_ALLOWANCE} must map each scope to the reason its program is unread")
            allowed = {}
        module = PurePosixPath(path).stem
        found = [source for source in self.unreadable() if not self.declared_runner(source, module)]
        problems += [
            f"{path}:{source.line} cannot read {source.description}; name the program with a literal or a lookup, "
            f"or state why in {COMMANDS_ALLOWANCE}; see {COMMANDS_DOC}"
            for source in found
            if self.scope(source) not in allowed
        ]
        problems += [
            f"{path}: {COMMANDS_ALLOWANCE} allows {scope}, which starts no command whose program is unread"
            for scope in sorted(set(allowed) - {self.scope(source) for source in found})
        ]
        return problems

    def commands(self, known: set[str]) -> set[str]:
        """Every program the module runs through a runner or an ejryan89-skill-core client, or looks up with which, and
        every known tool a list or tuple begins with, since a module may hand that command to a function of its own."""
        key = frozenset(known)
        if key not in self._commands:
            found: set[str] = set()
            for node in ast.walk(self.tree):
                if isinstance(node, (ast.List, ast.Tuple)) and node.elts:
                    first = node.elts[0]
                    text = _text_constant(first).value if isinstance(first, ast.Constant) else None
                    if isinstance(text, str) and text in known:
                        found.add(text)
                elif isinstance(node, ast.Call):
                    client = self.client_command(self.resolver.name(node.func))
                    found |= {client} if client else set()
                    if _is_lookup(node, self.resolver.aliases(node.func)):
                        looked_up = _read_literals(self.program_literals(_lookup_argument(node)))
                        found |= {name for _, name in self._named(looked_up)}
                    found |= {name for _, name in self.started(node)}
            self._commands[key] = found
        return self._commands[key]

    def named(self, tools: Collection[str]) -> set[str]:
        """Which of `tools` the module names as a command's program, wherever the command is started: what a runner
        here starts, what each list and tuple begins with or runs through a wrapper or a shell, what each shlex.split
        begins with, and what each lookup finds.

        A lookup whose result is only tested asks whether the tool is installed and names no command; one kept in a
        name counts, though the module may only test the name later. A program the reader cannot read is not named
        here: `problems` reports it where it is started, unless COMMANDS_ALLOWED says why. A stated limit: a command
        handed to another module's runner as one plain string, or with a program the reader cannot read, is not named;
        that runner's module states under COMMANDS_ALLOWED where its programs are read."""
        if self._named_programs is None:
            self._named_programs = self._read_named_programs()
        return self._named_programs & set(tools)

    def _read_named_programs(self) -> set[str]:
        tested = _only_tested(self.tree)
        found: set[str] = set()
        for call in self.calls:
            found |= {name for _, name in self.started(call)}
            # started names no program a shell's string gives by its path.
            for argument in self._command_arguments(call) if self._runs_a_shell(call) else []:
                sources = [] if isinstance(argument, Unreadable) else self.program_literals(argument)
                for source in sources:
                    if isinstance(source, ast.Constant):
                        found |= shell_program_names(str(source.value))
        for node in ast.walk(self.tree):
            if isinstance(node, ast.List | ast.Tuple) and node.elts:
                texts = [_text_constant(item).value if isinstance(item, ast.Constant) else None for item in node.elts]
                found |= _command_program_names([text if isinstance(text, str) else UNREAD_WORD for text in texts])
            elif not isinstance(node, ast.Call) or not (
                self.resolver.name(node.func) == COMMAND_SPLIT
                or (id(node) not in tested and _is_lookup(node, self.resolver.aliases(node.func)))
            ):
                continue
            found |= {name for _, name in self._named(_read_literals(self.program_literals(node)))}
        return _program_names([name] for name in found)


def _only_tested(tree: ast.Module) -> set[int]:
    """The expressions a module only tests: an if statement's condition, what `not` negates, and what is compared with
    None. A lookup tested in another form counts as naming its program, which errs towards refusing."""
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.If):
            found.add(id(node.test))
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            found.add(id(node.operand))
        elif isinstance(node, ast.Compare) and ast.unparse(node.comparators[0]) == "None":
            found.add(id(node.left))
    return found


def _client_command(clients: Mapping[str, str], name: str) -> str | None:
    """The command a client class of `clients` runs when a qualified name reaches it: the same name, or either one the
    other's dotted tail, as a module imported by its bare name reaches one keyed by its path from the repository
    root."""
    if name in clients:
        return clients[name]
    return next((command for known, command in clients.items() if reaches(name, known)), None)


@functools.cache
def _read_commands(source: str, clients: tuple[tuple[str, str], ...] = ()) -> CommandReader:
    return CommandReader(parse_source(source, "<commands>"), clients=dict(clients) if clients else CLIENT_CLASSES)


def command_reader(path: Path, clients: tuple[tuple[str, str], ...] = ()) -> CommandReader:
    """The CommandReader of a Python file as it is now, built once for each content and set of clients in a
    validation run, so every policy that reads a file's commands shares one reading of it and a file that changes is
    read again. `clients` is what skill_client_classes gives, or empty for ejryan89-skill-core's own clients alone. A
    file no policy can read raises UnreadablePython."""
    return _read_commands(python_source(path), clients)


def skill_client_classes(root: Path) -> tuple[tuple[str, str], ...]:
    """The command each ejryan89-skill-core client runs, by the qualified name of the client and of each class in any
    skill's scripts that subclasses one, at any depth and in any module, or of a name a module binds to one, so a call
    through a subclass another module defines runs the client's command, as the git status policy reads GitClient's
    subclasses, or empty when no module subclasses one. A script no policy can read adds none; the policy that reads
    it reports it."""
    trees: list[tuple[str, ast.Module]] = []
    for scripts in skill_script_directories(root):
        for path in file_presence.matching(scripts, "**/*.py"):
            if not is_test_script(path):
                with contextlib.suppress(UnreadablePython):
                    trees.append((path.relative_to(root).as_posix(), command_reader(path).tree))
    found: dict[str, str] = {}
    for client, command in CLIENT_CLASSES.items():
        found.update(dict.fromkeys(sorted(git_client_classes(trees, client)), command))
    # With no subclass outside the clients' own modules, each file's reading is the one every other policy shares.
    return () if found == CLIENT_CLASSES else tuple(sorted(found.items()))


@dataclass(frozen=True)
class PowerShellReading:
    """What one PowerShell source runs: `programs`, as powershell_commands gives them, and `commands`, the words of
    each external command it runs, its program's name or path first and UNREAD_WORD for a word that is no literal, a
    command a script it starts runs included, and UNREAD_WORD alone for a command whose program it cannot read."""

    programs: frozenset[str]
    commands: tuple[tuple[str, ...], ...]


def powershell_readings(sources: list[str]) -> list[PowerShellReading]:
    """What each PowerShell source runs, read by PowerShell's own parser in one call for them all, through
    ejryan89-skill-core's powershell_commands, which audit-skill's runtime-support reader runs too."""
    if not sources:
        return []
    found = powershell_json(COMMANDS_RUN, sources, SOURCES_VARIABLE, "PowerShell could not read the commands")
    programs: list[set[str]] = [set() for _ in sources]
    commands: list[list[list[str]]] = [[] for _ in sources]
    for item in found:
        source = item["source"]
        if (words := powershell_command_words(item)) is None:
            programs[source].add(f"{UNREAD_PROGRAM}{item['unread']}")
            # A program only running names may run any git subcommand, as powershell_commands.read keeps it.
            commands[source].append([UNREAD_WORD])
        elif name := _program_name(item["name"]):
            texts = [name, *words[1:]]
            programs[source].add(name)
            programs[source] |= _wrapped_programs(texts, commands[source], UNREAD_WORD, powershell_program)
            commands[source].append(texts)
        else:
            # A program named by a path names no tool the declared-tool policy holds, but the command still runs, and
            # git_subcommands reads the git it names by its file name. A shell, find, or wrapper named by a path still
            # runs what its file name's program runs.
            programs[source] |= _wrapped_programs(words, commands[source], UNREAD_WORD, powershell_program)
            commands[source].append(words)
    return [
        PowerShellReading(frozenset(names), tuple(tuple(words) for words in run))
        for names, run in zip(programs, commands, strict=True)
    ]


def powershell_commands(sources: list[str]) -> list[set[str]]:
    """The external programs each PowerShell source runs, read by PowerShell's own parser in one call for them all, and
    the program each wrapper, find's action, or shell or PowerShell start-up among them runs, as _wrapped_programs
    reads it."""
    return [set(reading.programs) for reading in powershell_readings(sources)]


def _started_shell_programs(name: str, words: list[str | None], commands: list[list[str]] | None = None) -> set[str]:
    """What a command a PowerShell source runs starts as a shell, given its words after its name, each a literal's
    text or None: the script a pwsh or Windows PowerShell start-up runs, as powershell_startup_programs reads it, and
    the script a Bash shell's -c runs, as shell_script_index reads it up to the first word that is no literal, which
    leaves the script unread when it stands among the shell's options. Given `commands`, it also appends the words of
    each command either script runs."""
    started = powershell_startup_programs([name, *words], commands)
    if started is not None:
        return started
    if name not in SCRIPT_SHELLS:
        return set()
    literal = [word for word in itertools.takewhile(lambda word: word is not None, words) if word is not None]
    index = shell_script_index(literal)
    if index is not None:
        return shell_commands(literal[index], commands)
    if len(literal) < len(words) and all(word.startswith(("-", "+")) for word in literal):
        # The shell's options run on into a word the source does not spell, which may be its -c script.
        return _unread_start([name, *words])
    return set()


def _powershell_sources(path: Path) -> list[str]:
    """The PowerShell a file holds: a .ps1 script, or Markdown's PowerShell fences."""
    suffix = path.suffix.casefold()
    if suffix == ".ps1":
        return [path.read_text(encoding="utf-8-sig", errors="replace")]
    if suffix == ".md":
        return _fences(path.read_text(encoding="utf-8", errors="replace"), "powershell")
    return []


def _file_commands(
    path: Path, known: set[str], powershell: dict[str, set[str]], clients: tuple[tuple[str, str], ...] = ()
) -> set[str]:
    """The programs a file runs, where powershell holds what each PowerShell source read for the run runs and clients
    what skill_client_classes gives. A Python file no policy can read runs nothing here; skill_command_problems reports
    it."""
    text = path.read_text(encoding="utf-8", errors="replace")
    suffix = path.suffix.casefold()
    found = {command for source in _powershell_sources(path) for command in powershell[source]}
    if suffix == ".py":
        with contextlib.suppress(UnreadablePython):
            found |= command_reader(path, clients).commands(known)
    elif suffix in {".sh", ".bash"}:
        found |= shell_commands(text)
    elif suffix == ".md":
        found |= {command for block in _fences(text, *COMMAND_SHELL_CONTEXTS) for command in shell_commands(block)}
    return found


def _skill_files(directory: Path) -> list[Path]:
    """A skill's files, without its tests."""
    return [
        path
        for path in file_presence.matching(directory, "**/*")
        if file_presence.is_present(path, other_is_absent=True) and not is_test_script(path)
    ]


NAMED_SCRIPT = re.compile(r"/([a-z0-9-]+)/scripts/([A-Za-z_]\w*)\.py\b")


def _referenced_scripts(path: Path) -> frozenset[str]:
    """Module names a file imports, and script names it gives by a path through another skill's scripts/; none for a
    Python file no policy can read, which skill_command_problems reports."""
    if path.suffix.casefold() != ".py":
        return _references(path.read_text(encoding="utf-8", errors="replace"), False)
    try:
        return _references(python_source(path), True)
    except UnreadablePython:
        return frozenset()


@functools.cache
def _references(text: str, python: bool) -> frozenset[str]:
    """What _referenced_scripts finds in a file's text, read once for each content in a validation run."""
    if not python:
        return frozenset(name for _, name in NAMED_SCRIPT.findall(text))
    try:
        tree = parse_source(text, "<references>")
    except UnreadablePython:
        return frozenset()
    # A module-level sanction such as DUPLICATION_ALLOWED names, in its reasons, the other files that hold a copy,
    # which the module does not run.
    sanctions = {
        line
        for node in tree.body
        if isinstance(node, (ast.Assign, ast.AnnAssign))
        and any(
            isinstance(target, ast.Name) and target.id.endswith("_ALLOWED")
            for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
        )
        for line in range(node.lineno, (node.end_lineno or node.lineno) + 1)
    }
    unsanctioned = "".join(
        line for number, line in enumerate(text_lines(text, keepends=True), 1) if number not in sanctions
    )
    return frozenset({name for _, name in NAMED_SCRIPT.findall(unsanctioned)}) | {
        found.module.split(".")[0] for found in module_imports(tree)
    }


def _reached_dependency_scripts(root: Path, skill: str, own: list[Path]) -> list[Path]:
    """The dependency scripts a skill runs: those its own files import or name, and what those import in turn."""
    scripts: dict[str, Path] = {}
    skills = skills_by_name(root)
    for dependency in skill_dependency_closure(root, skill):
        found = file_presence.matching(skills[dependency] / "scripts", "*.py") if dependency in skills else []
        for path in found:
            if not is_test_script(path):
                scripts.setdefault(path.stem, path)
    own_modules = {path.stem for path in own if path.suffix.casefold() == ".py"}
    pending = sorted({name for path in own for name in _referenced_scripts(path)} - own_modules)
    reached: set[str] = set()
    while pending:
        name = pending.pop()
        if name in reached or name not in scripts:
            continue
        reached.add(name)
        pending.extend(_referenced_scripts(scripts[name]))
    return [scripts[name] for name in sorted(reached)]


def skill_command_problems(root: Path, known: set[str], standard: set[str]) -> list[str]:
    """Report commands a skill runs that are neither standard nor declared, and declared tools it never runs.

    A skill runs what its own scripts and Bash examples run, and what the scripts of its skill_deps that it reaches
    run: a dependency's tools are not the skill's unless it imports or names the script that runs them, and then the
    skill declares them too, so a skill that reaches ejryan89-skill-core's GitHub client declares gh. A file holding
    Bash the grammar refuses, a script, a fence, or the script a command it runs hands a shell, is reported by its
    path: Bash runs the lines before a syntax error, so none of the file's programs can be trusted as read.

    A stated limit: a program whose own word spells it in another case than the catalogue, as `Curl`, or a shell a
    Python list starts, as `Bash`, is refused as one a standard install lacks, never read as the tool it runs.
    """
    skills: list[tuple[str, set[str], list[Path], list[Path]]] = []
    listed: list[str] = []
    directories = skills_by_name(root)
    for metadata in file_presence.matching(root / "deploy-meta", "*.json"):
        document = json_reader.loads(metadata.read_text(encoding="utf-8"))
        declared = set(listed_names(metadata, document, "tools", listed)) | set(
            listed_names(metadata, document, "optional_tools", listed)
        )
        own = _skill_files(directories[metadata.stem]) if metadata.stem in directories else []
        skills.append((metadata.stem, declared, own, _reached_dependency_scripts(root, metadata.stem, own)))
    if not skills:
        return [nothing_read("deploy-meta file", "skill command")]
    # PowerShell reads every source in one start, which costs far more than reading one.
    sources = sorted(
        {source for *_, own, deps in skills for path in own + deps for source in _powershell_sources(path)}
    )
    powershell = dict(zip(sources, powershell_commands(sources), strict=True))
    clients = skill_client_classes(root)
    problems: list[str] = listed
    for skill, declared, own, dependency_scripts in skills:
        for path in own + dependency_scripts:
            if path.suffix.casefold() == ".py":
                name = path.relative_to(root).as_posix()
                try:
                    problems += command_reader(path, clients).problems(name)
                except UnreadablePython as error:
                    problems.append(f"{name} {error}")
        read = {path: _file_commands(path, known, powershell, clients) for path in own + dependency_scripts}
        # Ordered by each file's path as written, so every platform reports them alike, whatever order it lists them.
        problems += [
            refused_bash_problem(f"skill {skill}: {shown}", name, COMMANDS_DOC)
            for shown, commands in sorted((path.relative_to(root).as_posix(), names) for path, names in read.items())
            for name in sorted(commands)
            if name.startswith(UNREAD_BASH)
        ]
        read = {
            path: {name for name in commands if not name.startswith(UNREAD_BASH)} for path, commands in read.items()
        }
        used = {command for path in own for command in read[path]}
        reached: dict[str, Path] = {}
        for path in dependency_scripts:
            for command in read[path]:
                reached.setdefault(command, path)
        unread = sorted(name for name in [*used, *reached] if name.startswith(UNREAD_PROGRAM))
        problems += [
            f"skill {skill} runs a program it names by `{name.removeprefix(UNREAD_PROGRAM)}`, which the policy cannot "
            f"read; name the program with a literal, or, where an option or an awk program starts it, declare it and "
            f"run it as a command of its own, or move the work to a tested script; see {COMMANDS_DOC}"
            for name in dict.fromkeys(unread)
        ]
        used -= set(unread)
        reached = {name: path for name, path in reached.items() if name not in unread}
        for name in sorted((used & known) - declared):
            problems.append(f"skill {skill} runs {name} without declaring it in tools")
        for name in sorted((set(reached) & known) - used - declared):
            through = reached[name].relative_to(root).as_posix()
            problems.append(f"skill {skill} runs {name} through {through} without declaring it in tools")
        for name in sorted(declared - used - set(reached)):
            problems.append(f"skill {skill} declares tool {name} but never runs it")
        for name in sorted(used - known - standard - SHELL_BUILTINS):
            problems.append(f"skill {skill} runs {name}, which a standard install lacks; see {COMMANDS_DOC}")
    return problems


def optional_tool_placement_problems(root: Path, always_optional: set[str]) -> list[str]:
    """Report a skill that lists under tools a tool the catalogue makes optional for every skill.

    check, the deploy warning, and the skill reference treat such a tool as optional whatever a skill declares, so
    the declaration says so too and the metadata and the catalogue cannot disagree.
    """
    problems: list[str] = []
    for metadata in file_presence.matching(root / "deploy-meta", "*.json"):
        document = json_reader.loads(metadata.read_text(encoding="utf-8"))
        problems.extend(
            f"skill {metadata.stem} lists {name} under tools, which the catalogue makes optional for every "
            f"skill; declare it in optional_tools; see {COMMANDS_DOC}"
            for name in sorted(set(listed_names(metadata, document, "tools", problems)) & always_optional)
        )
    return problems


GH_SHELL_CALL = re.compile(r"(?:^|[\s;|&(])gh\s")
# A word that passes gh a filter by its long name, in each form gh's flag parser reads: --jq or --template alone, or
# with `=` and the filter. The Python and the shell readers both read a word through gh_filter_flag.
GH_FILTER_WORD = re.compile(r"(--jq|--template)(?:=.*)?", re.DOTALL)
# The shorthands, which other commands take for something else: gh's -t is the title of `pr create` and `issue
# create`, and git's -q is quiet. A Python list holds each as a filter only in a gh command whose output is JSON, one
# given --json or gh api; a shell command that runs gh holds -q as one wherever it stands, and -t only there.
GH_FILTER_SHORTHANDS = frozenset({"-q", "-t"})
GH_SHELL_WORD_BREAK = re.compile(r"[\s;|&()]+")


def gh_filter_flag(word: str) -> str | None:
    """The filter flag a word passes gh, as --jq, --template, -q, or -t, alone, with its filter attached, or after
    shorthands in the same word that may take no value, or None when it passes none."""
    match = GH_FILTER_WORD.fullmatch(word)
    if match is not None:
        return match.group(1)
    # ejryan89-skill-core's gh_shorthands reads a cluster as gh's flag parser does, letter by letter until a letter
    # that takes a value or a `=`; a letter its GH_VALUE_SHORTHANDS does not name is read as one that takes none.
    for shorthand in shorthands(word, GH_VALUE_SHORTHANDS):
        if shorthand.flag in GH_FILTER_SHORTHANDS:
            return shorthand.flag
    return None


def _gh_json_output(words: list[str]) -> bool:
    """Whether a gh command's words, after gh or without it, ask for JSON: --json, alone or with `=`, or api first."""
    first = words[1:2] if words[:1] == ["gh"] else words[:1]
    return first == ["api"] or any(word == "--json" or word.startswith("--json=") for word in words)


def _command_items(node: ast.expr) -> list[ast.expr | None] | None:
    """The items of the command a list or tuple literal writes, or a `+` of them does, in order, with None for an
    operand that is no literal sequence, which holds words it does not write; None for an expression that is
    neither."""
    if isinstance(node, (ast.List, ast.Tuple)):
        return list(node.elts)
    if not isinstance(node, ast.BinOp) or not isinstance(node.op, ast.Add):
        return None
    left, right = _command_items(node.left), _command_items(node.right)
    if left is None and right is None:
        return None
    return [*(left if left is not None else [None]), *(right if right is not None else [None])]


def _gh_filter_flags(tree: ast.Module) -> list[tuple[int, str]]:
    """The line and flag of each gh filter a Python module passes. A list, a tuple, or a `+` of them holds a shorthand
    as a filter when it asks for JSON, or when it runs gh and unpacks words it does not write, which may."""
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            flag = gh_filter_flag(node.value)
            if flag in ("--jq", "--template"):
                found.append((node.lineno, flag))
        elif isinstance(node, ast.expr) and (items := _command_items(node)) is not None:
            values = [item.value for item in items if isinstance(item, ast.Constant) and isinstance(item.value, str)]
            runs_gh = bool(items) and isinstance(items[0], ast.Constant) and items[0].value == "gh"
            unpacked = any(item is None or isinstance(item, ast.Starred) for item in items)
            if _gh_json_output(values) or (runs_gh and unpacked):
                found += [
                    (node.lineno, flag) for value in values if (flag := gh_filter_flag(value)) in GH_FILTER_SHORTHANDS
                ]
    return found


def _gh_shell_filter_flags(text: str, continuation: str) -> list[tuple[int, str]]:
    """The line and flag of each gh filter a shell script passes in a command that runs gh, read with the lines its
    `continuation` mark continues it onto, by the command's first line. Stated limits, forms no script here writes: a
    gh named by its path, as gh.exe, or in quotes, one in backquotes, and a quoted flag, as "--jq", are not read."""
    found: list[tuple[int, str]] = []
    for number, line in continued_lines(text, continuation):
        if GH_SHELL_CALL.search(line):
            words = [word for word in GH_SHELL_WORD_BREAK.split(line) if word]
            json_output = "gh" in words and _gh_json_output(words[words.index("gh") :])
            # git's -q never sits in a command that runs gh, so a shell -q is a filter wherever it does.
            found += [
                (number, flag)
                for word in words
                if (flag := gh_filter_flag(word)) is not None and (flag != "-t" or json_output)
            ]
    return found


def gh_filter_problems(root: Path) -> list[str]:
    """Report shipped and repository skill scripts that filter gh output with --jq, --template, or their shorthands
    instead of parsing its JSON.

    Python parsing has one shape check that fails closed and can be tested offline from a fixture; a jq expression
    is a second language that only gh itself can run.
    """
    problems: list[str] = []
    paths = [
        path
        for skills in ("skills", REPOSITORY_SKILLS)
        for path in file_presence.matching(root / skills, "**/scripts/*")
        if path.suffix.casefold() in {".py", ".sh", ".bash", ".ps1"}
        and file_presence.is_present(path, other_is_absent=True)
        and not is_test_script(path)
    ]
    if not paths:
        return [nothing_read("skill script", "gh filter")]
    for path in sorted(paths, key=lambda path: path.relative_to(root).as_posix()):
        name = path.relative_to(root).as_posix()
        # The bytes as written, since Bash ends a line at LF alone and read_text would make a lone CR one.
        text = path.read_bytes().decode("utf-8", "replace")
        found: list[tuple[int, str]] = []
        suffix = path.suffix.casefold()
        if suffix == ".py":
            for _, _, tree in python_trees([path], root, problems):
                found += _gh_filter_flags(tree)
        else:
            found += _gh_shell_filter_flags(text, POWERSHELL_CONTINUATION if suffix == ".ps1" else BASH_CONTINUATION)
        for number, flag in sorted(set(found)):
            problems.append(
                f"{name}:{number} filters gh output with {flag}; parse its JSON in Python instead; see {COMMANDS_DOC}"
            )
    return problems


CONSOLE_RUNNER = "run_main"
CONSOLE_FUNCTION = f"console.{CONSOLE_RUNNER}"
CONSOLE_DOC = '"Script results" in docs/adding-a-skill.md'


def console_entry_points(root: Path) -> list[Path]:
    """The Python that can run as a program: every shipped and repository skill's scripts outside ejryan89-skill-core,
    deploy.py, the deployer, and tools/, regression suites aside."""
    files = [
        path
        for scripts in skill_script_directories(root)
        if scripts.parent.name != SKILL_CORE
        for path in file_presence.matching(scripts, "*.py")
    ]
    files += [
        root / "deploy.py",
        *file_presence.matching(root / "deployer", "**/*.py"),
        *file_presence.matching(root / "tools", "**/*.py"),
    ]
    return sorted(
        (path for path in files if file_presence.is_present(path, other_is_absent=True) and not is_test_script(path)),
        key=lambda path: path.relative_to(root).as_posix(),
    )


def program_modules(root: Path) -> list[Path]:
    """The Python whose __main__ block is held to run_main: console_entry_points, ejryan89-skill-core's modules, and
    everything under tests/ but its fixtures, regression suites aside."""
    fixtures = root / "tests" / "fixtures"
    more = [
        *file_presence.matching(root / SKILL_CORE_SCRIPTS, "*.py"),
        *file_presence.matching(root / "tests", "**/*.py", skip=lambda folder: folder == fixtures),
    ]
    return sorted(
        {*console_entry_points(root), *(path for path in more if not is_test_script(path))},
        key=lambda path: path.relative_to(root).as_posix(),
    )


# The standard streams run_main configures, under every name sys gives them.
STANDARD_STREAMS = frozenset(
    f"sys.{name}" for stream in ("stdin", "stdout", "stderr") for name in (stream, f"__{stream}__")
)
# Calls that build a text stream over a binary stream or a file descriptor, choosing its encoding: every text opener
# call_tables names, codecs.open among them, which given a standard stream or its descriptor sets the encoding of what
# it builds over it; the codecs calls that build a stream over one; and the codecs calls that return a class that does.
STREAM_WRAPPERS = frozenset(TEXT_OPENERS) | frozenset(
    {
        "codecs.EncodedFile",
        "codecs.StreamReaderWriter",
        "codecs.StreamRecoder",
        "codecs.StreamReader",
        "codecs.StreamWriter",
    }
)
CODEC_WRAPPERS = frozenset({"codecs.getwriter", "codecs.getreader"})
# A codec's own stream classes, as `encodings.utf_8.StreamWriter` or `codecs.lookup("utf-8").streamwriter` names them.
CODEC_STREAM_CLASSES = frozenset({"StreamReader", "StreamWriter", "StreamReaderWriter", "StreamRecoder"})
CODEC_STREAM_ATTRIBUTES = frozenset({"streamreader", "streamwriter"})
# The standard streams' descriptors, the calls that take one as the file they open or copy, and the names a call may
# pass that file by; tempfile's openers take no file. The console's device names open the same streams by path.
STANDARD_DESCRIPTORS = frozenset({0, 1, 2})
DESCRIPTOR_TAKERS = frozenset(name for name in STREAM_WRAPPERS if not name.startswith("tempfile.")) | frozenset(
    {"io.FileIO", "os.dup"}
)
FILE_KEYWORDS = ("file", "fd", "filename", "fileobj", "stream", "buffer", "raw")
# What a name bound to a standard stream may hold and still be that stream: a layer under it, by attribute or by
# method, or a binary layer or a descriptor copy built over it or its descriptor.
STREAM_LAYERS = frozenset({"buffer", "raw"})
STREAM_LAYER_METHODS = frozenset({"detach", "fileno"})
BINARY_LAYERS = frozenset(
    {"io.FileIO", "io.BufferedWriter", "io.BufferedReader", "io.BufferedRandom", "io.BufferedRWPair", "os.dup"}
)
# What every reserved name that opens the console starts with, as ejryan89-skill-core's device_names reads them:
# con, conin$, and conout$. None of the others, the printer, the ports, aux, and the null device, does.
CONSOLE_DEVICE_PREFIX = "con"
# The paths that open the console on Linux, compared as Linux resolves them: a standard stream by its name or its
# descriptor, the descriptor through /dev/fd or the process's own descriptor folder, by self, thread-self, or a process
# number, which the kernel reads without a leading zero; and the terminal itself, the controlling one, a virtual
# console, a pseudo-terminal, or the system console.
POSIX_CONSOLE_DEVICE = re.compile(
    r"/dev/(?:std(?:in|out|err)|fd/[012]|tty\d*|pts/\d+|console)|/proc/(?:self|thread-self|[1-9]\d*)/fd/[012]"
)


def is_console_device(path: str) -> bool:
    """Whether a path opens the console: one whose last segment, after either separator and any drive, is a console
    device name in every form Windows reads, any case, before an extension or a colon, as `conout$`, `CON:`, and
    `con.txt` are, in any folder; or a Linux path to a standard stream or a terminal, however its separators fall and
    whatever `.` or `..` segments it holds, `..` read lexically."""
    segments = [segment for segment in re.split(r"[\\/]", path) if segment]
    last = DRIVE.sub("", segments[-1], count=1) if segments else ""
    if is_reserved_device_name(last) and last.casefold().startswith(CONSOLE_DEVICE_PREFIX):
        return True
    if not path.startswith("/"):
        return False
    # Linux reads any run of slashes as one and `..` as the folder above, the root's being the root.
    parts: list[str] = []
    for part in path.split("/"):
        if part == "..":
            parts = parts[:-1]
        elif part not in ("", "."):
            parts.append(part)
    return POSIX_CONSOLE_DEVICE.fullmatch("/" + "/".join(parts)) is not None


RECONFIGURE = "reconfigure"
# The call that builds a caller of the method it names, applied to the object after, as
# operator.methodcaller("reconfigure", encoding="utf-8")(sys.stdout) reconfigures the stream.
METHOD_CALLER = "operator.methodcaller"


def _may_name_reconfigure(node: ast.expr) -> bool:
    """Whether an attribute's name, as a lookup by name is given it, is reconfigure, or a name computed at run time,
    which may be."""
    return not isinstance(node, ast.Constant) or node.value == RECONFIGURE


def _looks_up_a_computed_name(node: ast.expr, resolver: CallableResolver) -> bool:
    """Whether an expression may be a lookup by name, in any form attribute_lookups reads, given a name computed at run
    time, itself or through a name bound to one, which may look up reconfigure; resolved_calls reads every lookup of a
    constant name."""
    return any(
        not isinstance(lookup.name, ast.Constant)
        for value in bound_values(node, resolver)
        for lookup in attribute_lookups(
            value, lambda function: [reference.name for reference in resolved_references(function, resolver)]
        )
    )


def _reconfigures(node: ast.Call, resolver: CallableResolver) -> bool:
    """Whether a call may reconfigure a stream's encoding: a reconfigure it may run, on any receiver, as resolved_calls
    reads it through names, a lookup by a constant name, and functools.partial, or a lookup by a computed name, given
    an encoding or a `**` it cannot read; or an operator.methodcaller of reconfigure or of a computed name given one."""
    for read in resolved_calls(node, resolver):
        changes = "encoding" in read.keywords or bool(read.unread)
        if changes and read.attribute == RECONFIGURE:
            return True
        if read.name == METHOD_CALLER and read.args and _may_name_reconfigure(read.args[0]) and changes:
            return True
    return _looks_up_a_computed_name(node.func, resolver) and any(
        keyword.arg in {"encoding", None} for keyword in node.keywords
    )


@dataclass(frozen=True)
class _StreamNames:
    """The names a module binds, anywhere in it, to a standard stream or what reaches one, such as its buffer or its
    fileno(); to a standard descriptor or a console device's path; and to a codec's stream class, such as what
    codecs.getwriter returns."""

    streams: frozenset[str]
    descriptors: frozenset[str]
    codec_classes: frozenset[str]


def _bindings(tree: ast.Module) -> list[tuple[str, ast.expr]]:
    """Each name an assignment, an annotated assignment, or a walrus binds a value to, with that value."""
    bound: list[tuple[str, ast.expr]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            bound += [(target.id, node.value) for target in node.targets if isinstance(target, ast.Name)]
        elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and node.value and isinstance(node.target, ast.Name):
            bound.append((node.target.id, node.value))
    return bound


def _is_standard_descriptor(node: ast.AST, names: _StreamNames | None) -> bool:
    """Whether an expression is a standard stream's descriptor or a console device's path, as a literal or a name bound
    to one."""
    if isinstance(node, ast.Constant):
        value = node.value
        return (isinstance(value, int) and not isinstance(value, bool) and value in STANDARD_DESCRIPTORS) or (
            isinstance(value, (str, bytes))
            and is_console_device(value.decode("utf-8", "replace") if isinstance(value, bytes) else value)
        )
    return names is not None and isinstance(node, ast.Name) and node.id in names.descriptors


def _opens_a_standard_descriptor(node: ast.AST, aliases: dict[str, str], names: _StreamNames | None) -> bool:
    """Whether a call opens or copies a standard descriptor, given as the file it takes, such as io.FileIO(1)."""
    return (
        isinstance(node, ast.Call)
        and qualified_name(node.func, aliases) in DESCRIPTOR_TAKERS
        and any(_is_standard_descriptor(file, names) for file in call_arguments(node, 0, FILE_KEYWORDS))
    )


def _names_a_standard_stream(node: ast.AST, aliases: dict[str, str], names: _StreamNames | None = None) -> bool:
    """Whether an expression reaches a standard stream, such as sys.stdout.buffer or sys.stderr.fileno(), a name bound
    to one, or a call that opens a standard descriptor, such as io.FileIO(1)."""
    return any(
        qualified_name(part, aliases) in STANDARD_STREAMS
        or (names is not None and isinstance(part, ast.Name) and part.id in names.streams)
        or _opens_a_standard_descriptor(part, aliases, names)
        for part in ast.walk(node)
    )


def _is_stream_value(node: ast.AST, aliases: dict[str, str], names: _StreamNames) -> bool:
    """Whether an expression's value is a standard stream itself or a layer under it: the stream, a name bound to one,
    its buffer or raw file, what its detach() or fileno() returns, or a binary layer or descriptor copy over one. What
    the stream reads or returns otherwise, such as sys.stdin.read(), is data, not the stream."""
    if qualified_name(node, aliases) in STANDARD_STREAMS or (isinstance(node, ast.Name) and node.id in names.streams):
        return True
    if isinstance(node, ast.Attribute) and node.attr in STREAM_LAYERS:
        return _is_stream_value(node.value, aliases, names)
    if not isinstance(node, ast.Call):
        return False
    if isinstance(node.func, ast.Attribute) and node.func.attr in STREAM_LAYER_METHODS:
        return _is_stream_value(node.func.value, aliases, names)
    return qualified_name(node.func, aliases) in BINARY_LAYERS and any(
        _is_stream_value(file, aliases, names) or _is_standard_descriptor(file, names)
        for file in call_arguments(node, 0, FILE_KEYWORDS)
    )


def _looked_up(node: ast.AST, aliases: dict[str, str]) -> list[tuple[str, str]]:
    """Each attribute a node reads by a literal name, in every form attribute_lookups reads, as getattr(codecs,
    "getwriter") reads codecs.getwriter: the dotted name of the object it is read on, "" when that is no dotted name,
    and the attribute's name."""
    return [
        (qualified_name(lookup.receiver, aliases), name)
        for lookup, name in literal_lookups(node, lambda function: [qualified_name(function, aliases)])
        if lookup.alone
    ]


def _is_codec_class(node: ast.AST, aliases: dict[str, str], names: _StreamNames | None) -> bool:
    """Whether an expression is a codec's stream class: what codecs.getwriter or getreader returns, a codec's
    StreamWriter and its kin, codecs.lookup(...).streamwriter, or a name bound to one of them, each read as an
    attribute or as a lookup by name, as getattr(codecs, "getwriter")("utf-8") is."""
    if any(
        name.rpartition(".")[2] in CODEC_STREAM_ATTRIBUTES | CODEC_STREAM_CLASSES
        for _, name in _looked_up(node, aliases)
    ):
        return True
    if isinstance(node, ast.Call):
        return qualified_name(node.func, aliases) in CODEC_WRAPPERS or any(
            f"{receiver}.{name}" in CODEC_WRAPPERS for receiver, name in _looked_up(node.func, aliases) if receiver
        )
    if isinstance(node, ast.Attribute) and node.attr in CODEC_STREAM_ATTRIBUTES:
        return True
    if isinstance(node, ast.Name) and names is not None and node.id in names.codec_classes:
        return True
    return qualified_name(node, aliases).rpartition(".")[2] in CODEC_STREAM_CLASSES


def _stream_names(tree: ast.Module, aliases: dict[str, str]) -> _StreamNames:
    """The names the module binds to a standard stream, descriptor, or codec stream class, each followed through the
    names bound before it, in any order, until no binding adds one."""
    bound = _bindings(tree)
    names = _StreamNames(frozenset(), frozenset(), frozenset())
    while True:
        found = _StreamNames(
            frozenset(name for name, value in bound if _is_stream_value(value, aliases, names)),
            frozenset(name for name, value in bound if _is_standard_descriptor(value, names)),
            frozenset(name for name, value in bound if _is_codec_class(value, aliases, names)),
        )
        if found == names:
            return names
        names = found


def _is_stream_wrapper(function: ast.expr, aliases: dict[str, str], names: _StreamNames) -> bool:
    """Whether a call's function builds a text stream: a text opener, a codecs stream, a codec's stream class, or a
    class a call or a name returns, as codecs.getwriter("utf-8") does."""
    return qualified_name(function, aliases) in STREAM_WRAPPERS or _is_codec_class(function, aliases, names)


def _changes_a_stream(node: ast.AST, aliases: dict[str, str], resolver: CallableResolver, names: _StreamNames) -> bool:
    """Whether a node sets a stream's encoding: a reconfigure call that may pass one, as _reconfigures reads it; an
    assignment or setattr that replaces a standard stream; or a text wrapper built over one, its buffer, or its
    descriptor, inline or through a name bound to it, or partially applied by functools.partial."""
    if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        return any(
            isinstance(target, ast.Attribute) and qualified_name(target, aliases) in STANDARD_STREAMS
            for target in targets
        )
    if not isinstance(node, ast.Call):
        return False
    if _reconfigures(node, resolver):
        return True
    function = node.func
    if qualified_name(function, aliases) in {"setattr", "builtins.setattr"} and len(node.args) > 1:
        stream = node.args[1]
        return (
            qualified_name(node.args[0], aliases) == "sys"
            and isinstance(stream, ast.Constant)
            and isinstance(stream.value, str)
            and f"sys.{stream.value}" in STANDARD_STREAMS
        )
    arguments = [*node.args, *(keyword.value for keyword in node.keywords)]
    if qualified_name(function, aliases) == "functools.partial" and node.args:
        function, arguments = node.args[0], arguments[1:]
    if not _is_stream_wrapper(function, aliases, names):
        return False
    files = call_arguments(node, 0, FILE_KEYWORDS) if function is node.func else node.args[1:2]
    return any(_names_a_standard_stream(argument, aliases, names) for argument in arguments) or (
        qualified_name(function, aliases) in DESCRIPTOR_TAKERS
        and any(_is_standard_descriptor(file, names) for file in files)
    )


def _stream_change_lines(tree: ast.Module, aliases: dict[str, str]) -> list[int]:
    """The lines on which a module sets a standard stream's encoding itself."""
    resolver = CallableResolver(tree)
    names = _stream_names(tree, aliases)
    return sorted(
        {
            node.lineno
            for node in ast.walk(tree)
            if isinstance(node, (ast.stmt, ast.expr)) and _changes_a_stream(node, aliases, resolver, names)
        }
    )


def main_blocks(tree: ast.Module) -> list[ast.If]:
    """Each `if __name__ == "__main__":` block that runs at module level, one in a module-level if, try, or with block
    included, and its test written either way round."""
    return [node for node in module_statements(tree.body) if isinstance(node, ast.If) and is_main_guard(node.test)]


# The functions an entry point runs as its program, by name.
ENTRY_FUNCTIONS = frozenset({"main", "_main"})


def _unguarded_main_lines(tree: ast.Module, aliases: dict[str, str]) -> list[int]:
    """The lines of each module-level statement outside every __main__ block that runs main, or run_main, as the
    program, itself or as any argument an exit call of ejryan89-skill-core's exit_calls is given, by position or by
    any keyword, which Python runs before it calls the exit, even one it then refuses, so it runs whenever the module
    is imported. A stated limit: a main run anywhere but as the statement itself or as an exit call's argument is not
    read, such as one nested inside that argument, as `sys.exit(main() or 0)` or `sys.exit(int(main()))`, an
    assignment's value, as `code = main()`, an argument of another call, as `print(main())`, or a statement inside a
    module-level loop."""
    guarded = {id(node) for block in main_blocks(tree) for node in ast.walk(block)}
    lines: list[int] = []
    for statement in module_statements(tree.body):
        if id(statement) in guarded:
            continue
        call = statement.value if isinstance(statement, ast.Expr) else getattr(statement, "exc", None)
        runs: list[ast.expr] = [call] if isinstance(call, ast.expr) else []
        if isinstance(call, ast.Call) and exit_name(qualified_name(call.func, aliases)) in EXIT_CALLS:
            runs = [
                given.value if isinstance(given, ast.Starred) else given
                for given in [*call.args, *(keyword.value for keyword in call.keywords)]
            ]
        if any(
            isinstance(run, ast.Call)
            and (
                (isinstance(run.func, ast.Name) and run.func.id in ENTRY_FUNCTIONS)
                or qualified_name(run.func, aliases) == CONSOLE_FUNCTION
            )
            for run in runs
        ):
            lines.append(statement.lineno)
    return lines


def _runs_through_the_runner(statement: ast.stmt, aliases: dict[str, str]) -> bool:
    """Whether a statement calls ejryan89-skill-core's run_main, resolved through the module's imports."""
    return (
        isinstance(statement, ast.Expr)
        and isinstance(statement.value, ast.Call)
        and qualified_name(statement.value.func, aliases) == CONSOLE_FUNCTION
    )


# The table that excuses a module's __main__ block from starting with run_main, and its one key.
MAIN_ALLOWANCE = "MAIN_ALLOWED"
MAIN_BLOCK = "__main__"


def _main_block_problems(name: str, tree: ast.Module, aliases: dict[str, str]) -> list[str]:
    """Each __main__ block that does not start with run_main in a module that gives no reason in MAIN_ALLOWED, or the
    table when every block does."""
    bypassing = [node.lineno for node in main_blocks(tree) if not _runs_through_the_runner(node.body[0], aliases)]
    allowed = module_allowance(tree, MAIN_ALLOWANCE)
    if not bypassing:
        unused = f"every __main__ block starts with {CONSOLE_RUNNER}(), so delete it"
        return [] if allowed == {} else [f"{name}: {MAIN_ALLOWANCE} sanctions nothing: {unused}"]
    if allowed is not None and set(allowed) == {MAIN_BLOCK}:
        return []
    return [
        f"{name}:{line} does not call {SKILL_CORE}'s {CONSOLE_RUNNER}() first in its __main__ block; see {CONSOLE_DOC}"
        for line in bypassing
    ]


def console_setup_problems(root: Path) -> list[str]:
    """Report a program, a module program_modules lists, whose __main__ block does not start by calling
    ejryan89-skill-core's run_main(), unless the module says why beside it as `MAIN_ALLOWED = {"__main__": reason}`, or
    that runs main outside one; such a table that excuses nothing; and a module console_entry_points lists that
    reconfigures a stream's encoding itself. A stated limit: a program with no __main__ block that runs no main is not
    read as one.

    Skill scripts, deploy.py, the deployer, and tools/ print paths and text the user wrote, which a Windows pipe's
    legacy code page cannot encode, and promise a FAILED line, never a traceback, when they fail; one runner sets up
    the console and keeps that promise, so the copies cannot drift apart again.

    A wrapper is refused over a standard stream, a layer under it, or its descriptor, inline or through a name the
    module binds to one anywhere, as it is when built from a class a name holds. It does not see a stream reached
    through a function's parameter or return, an attribute, a container, or a descriptor that arithmetic computes.
    """
    problems: list[str] = []
    held_to_streams = set(console_entry_points(root))
    programs = program_modules(root)
    if not programs:
        return [nothing_read("program", "console setup")]
    for path, name, tree in python_trees(programs, root, problems):
        aliases = import_aliases(tree)
        if path in held_to_streams:
            problems += [
                f"{name}:{line} reconfigures a stream itself; call {CONSOLE_RUNNER}() from {SKILL_CORE} instead; "
                f"see {CONSOLE_DOC}"
                for line in _stream_change_lines(tree, aliases)
            ]
        problems += _main_block_problems(name, tree, aliases)
        problems += [
            f'{name}:{line} runs main outside an `if __name__ == "__main__":` block, so importing it runs it; run '
            f"{SKILL_CORE}'s {CONSOLE_RUNNER}(main) first in that block instead; see {CONSOLE_DOC}"
            for line in _unguarded_main_lines(tree, aliases)
        ]
    return problems


RESULTS_DOC = '"Script results" in docs/adding-a-skill.md'
CONTRACT_EXEMPTION = "EXIT_CONTRACT_EXEMPT"
CONTRACT_EXIT_CODES = {0, 1, 2}


def _contract_exemption(tree: ast.Module) -> str | None:
    """A module's EXIT_CONTRACT_EXEMPT reason, "" when it has none, or None when it is not a non-empty string: the
    first top-level statement that binds the name, read through module_assignments, gives it alone where it assigns
    the name and nothing else, plainly or annotated, and any other binding of it, such as a chained or unpacking
    assignment, reads as no reason. One that a module-level if, try, or with binds is not read, on purpose: an
    exemption is the module's whole answer to the contract, never one a branch may leave unbound, so such a module is
    held to the contract as one with none."""
    for node in tree.body:
        if CONTRACT_EXEMPTION not in assigned_names(node):
            continue
        assigned = sole_assignment(node)
        value = assigned[1] if assigned else None
        if isinstance(value, ast.Constant) and isinstance(value.value, str) and value.value.strip():
            return value.value
        return None
    return ""


def _mentions_failed(node: ast.expr) -> bool:
    """Whether a message holds the word FAILED in any literal it is built from: a string, an f-string, a
    concatenation, or a % or .format() template."""
    return any(
        isinstance(part, ast.Constant) and isinstance(part.value, str) and "FAILED" in part.value
        for part in ast.walk(node)
    )


# The standard streams, by every name sys gives them. What ends the process with a code is ejryan89-skill-core's
# exit_calls.EXIT_CALLS.
STANDARD_ERROR = frozenset({"sys.stderr", "sys.__stderr__"})
STANDARD_OUTPUT = frozenset({"sys.stdout", "sys.__stdout__"})
PARSER_CLASS = "argparse.ArgumentParser"
# The call that adds a subcommand's parser, argparse's add_subparsers(...).add_parser(...), whose result is a parser.
SUBPARSER_CALL = "add_parser"
# The typing forms an annotation may wrap a parser's class in, read as the type they wrap: the first item of each, and
# every member of a Union.
ANNOTATION_UNION = "typing.Union"
ANNOTATION_WRAPPERS = frozenset(
    {ANNOTATION_UNION, "typing.Optional", "typing.ClassVar", "typing.Final", "typing.Annotated"}
)
# The decorators that make a method static, a class method, or a property, as bare names and as resolved through an
# import of builtins or functools.
STATIC_METHOD = frozenset({"staticmethod", "builtins.staticmethod"})
CLASS_METHOD = frozenset({"classmethod", "builtins.classmethod"})
PROPERTIES = frozenset({"property", "builtins.property", "functools.cached_property"})
# How a method reaches its own class through its receiver, as type(self) or self.__class__.
CLASS_OF = "type"
CLASS_ATTRIBUTE = "__class__"
# The word that makes a receiver's own name read as a parser's, as parser or self.arg_parser.
PARSER_WORD = "parser"
# What a module's names stand for where a node sits: one table for the whole module, as import_aliases gives, or a
# reader of each node's own scope, as CallableResolver's aliases.
Aliases = dict[str, str] | Callable[[ast.AST], dict[str, str]]


def _aliases_at(aliases: Aliases, node: ast.AST) -> dict[str, str]:
    """The table of what names stand for where the node sits."""
    return aliases if isinstance(aliases, dict) else aliases(node)


def is_parser_annotation(annotation: ast.expr | None, aliases: Aliases) -> bool:
    """Whether an annotation names argparse's parser: as a name, a quoted one, either side of a `|` union, or the type
    a typing wrapper wraps, such as Optional[...], ClassVar[...], Final[...], Annotated[<type>, ...], or any member of
    Union[...], each part quoted or not. A stated limit: a quoted annotation that does not parse or nests past
    nesting_depth's TREE_DEPTH_LIMIT is read as naming nothing."""
    if annotation is None:
        return False
    table = _aliases_at(aliases, annotation)
    pending: list[ast.expr] = [annotation]
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            try:
                node = python_reader.parse_expression(node.value).body
            except python_reader.PythonRefused:
                continue
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            pending += [node.left, node.right]
        elif isinstance(node, ast.Subscript) and (wrapper := qualified_name(node.value, table)) in ANNOTATION_WRAPPERS:
            items = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            pending += items if wrapper == ANNOTATION_UNION else items[:1]
        elif qualified_name(node, table) == PARSER_CLASS:
            return True
    return False


def spelling(node: ast.AST) -> str:
    """The spelling a receiver or an assignment target is read by: a name, or an attribute chain on one or on
    type(<one>), such as self.cli or type(self).cli; "" for anything else, such as a subscript, a tuple, or a call's
    result."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = spelling(node.value)
        return f"{base}.{node.attr}" if base else ""
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == CLASS_OF
        and len(node.args) == 1
        and not node.keywords
        and (inner := spelling(node.args[0]))
    ):
        return f"{CLASS_OF}({inner})"
    return ""


def _parser_targets(node: ast.AST, aliases: Aliases, builders: set[str]) -> list[ast.expr]:
    """The targets one statement binds to an argument parser: one annotated as a parser, or one assigned
    argparse.ArgumentParser(...), a subcommand's add_parser(...), or a call of a function, by its spelling, that the
    builders name as returning a parser."""
    if not isinstance(node, (ast.Assign, ast.AnnAssign)):
        return []
    targets: list[ast.expr] = [*node.targets] if isinstance(node, ast.Assign) else [node.target]
    if isinstance(node, ast.AnnAssign) and is_parser_annotation(node.annotation, aliases):
        return targets
    if not isinstance(node.value, ast.Call):
        return []
    callee = node.value.func
    if (
        qualified_name(callee, _aliases_at(aliases, callee)) == PARSER_CLASS
        or (isinstance(callee, ast.Attribute) and callee.attr == SUBPARSER_CALL)
        or spelling(callee) in builders
    ):
        return targets
    return []


def _class_scope(owner: ast.ClassDef) -> list[ast.AST]:
    """Every node of a class's own scope: its body's statements, at any depth of an if, try, with, or loop, and the
    functions and classes it defines, never what one of those defines inside itself."""
    pending: list[ast.AST] = list(owner.body)
    found: list[ast.AST] = []
    while pending:
        node = pending.pop()
        found.append(node)
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            pending.extend(ast.iter_child_nodes(node))
    return found


def _decorated(function: ast.FunctionDef | ast.AsyncFunctionDef, aliases: Aliases, names: frozenset[str]) -> bool:
    """Whether a function carries one of the named decorators, each read through the imports where it sits."""
    return any(
        qualified_name(decorator, _aliases_at(aliases, decorator)) in names for decorator in function.decorator_list
    )


@dataclass(frozen=True)
class Spellings:
    """The receivers that are argument parsers in one scope: the spellings bound to one, such as cli or self.cli, and
    the spellings of the functions that return one, such as build or self.build, whose call is a parser."""

    names: frozenset[str] = frozenset()
    builders: frozenset[str] = frozenset()

    def __or__(self, other: Spellings) -> Spellings:
        return Spellings(self.names | other.names, self.builders | other.builders)


@dataclass(frozen=True)
class ParserBindings:
    """What a module binds to an argument parser, as parser_names reads it: the spellings read anywhere in it, and
    those read only in a method of a class, by the method's id."""

    module: Spellings
    methods: dict[int, Spellings]

    def at(self, function: ast.AST | None) -> Spellings:
        """The spellings read in a function's own body: the module's, and a method's own."""
        own = self.methods.get(id(function))
        return self.module if own is None else self.module | own

    def is_parser(self, receiver: ast.expr, function: ast.AST | None) -> bool:
        """Whether a receiver in a function's own body, or in the module's when function is None, is an argument
        parser: a name or attribute named for one, a spelling bound to one, or a call of a function that returns
        one."""
        name = (
            receiver.id
            if isinstance(receiver, ast.Name)
            else receiver.attr
            if isinstance(receiver, ast.Attribute)
            else ""
        )
        if PARSER_WORD in name.casefold():
            return True
        spellings = self.at(function)
        if isinstance(receiver, ast.Call):
            return spelling(receiver.func) in spellings.builders
        return spelling(receiver) in spellings.names


@dataclass
class _ClassReading:
    """One class as parser_names reads it: the spelling it is reached by, its bases, its methods with their receivers,
    and the names it binds to a parser, its own and then with those of its bases: at class level, by its body, a
    property, or a method that returns one, and on an instance, by a method's assignment to its receiver."""

    owner: ast.ClassDef
    path: str
    bases: list[str]
    receivers: dict[int, tuple[ast.FunctionDef | ast.AsyncFunctionDef, str, bool]] = field(default_factory=dict)
    names: set[str] = field(default_factory=set)
    builders: set[str] = field(default_factory=set)
    instance: set[str] = field(default_factory=set)
    inherited_names: set[str] = field(default_factory=set)
    inherited_builders: set[str] = field(default_factory=set)


def _classes(tree: ast.Module) -> list[_ClassReading]:
    """Every class of a module, with the spelling it is reached by: its name, after the names of the classes that hold
    it, as Outer.Inner, and its own name alone for one a function defines."""
    found: list[_ClassReading] = []
    pending: list[tuple[ast.AST, str]] = [(tree, "")]
    while pending:
        node, prefix = pending.pop()
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                path = f"{prefix}{child.name}"
                found.append(_ClassReading(child, path, [spelling(base) for base in child.bases]))
                pending.append((child, f"{path}."))
            else:
                pending.append((child, "" if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else prefix))
    return found


def _lineage(reading: _ClassReading, by_path: dict[str, list[_ClassReading]]) -> list[_ClassReading]:
    """A class and every class it inherits from that the module defines, each base read by the spelling it is
    reached by, once however the bases repeat or cycle."""
    found: list[_ClassReading] = []
    seen: set[int] = set()
    pending = [reading]
    while pending:
        each = pending.pop()
        if id(each) in seen:
            continue
        seen.add(id(each))
        found.append(each)
        pending += [base for spelled in each.bases for base in by_path.get(spelled, [])]
    return found


def _receiver_prefixes(receiver: str) -> tuple[str, ...]:
    """The spellings a method reaches its class by through its receiver: the receiver, type(<receiver>), and
    <receiver>.__class__."""
    return (receiver, f"{CLASS_OF}({receiver})", f"{receiver}.{CLASS_ATTRIBUTE}")


def _read_class(reading: _ClassReading, aliases: Aliases, builders: set[str]) -> None:
    """Read what a class's own scope binds to a parser at class level, and the receiver each of its methods takes."""
    for node in _class_scope(reading.owner):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            reading.names.update(
                target.id for target in _parser_targets(node, aliases, builders) if isinstance(target, ast.Name)
            )
            continue
        if is_parser_annotation(node.returns, aliases):
            (reading.names if _decorated(node, aliases, PROPERTIES) else reading.builders).add(node.name)
        receiver = [*node.args.posonlyargs, *node.args.args][:1]
        if receiver and not _decorated(node, aliases, STATIC_METHOD):
            reading.receivers[id(node)] = (node, receiver[0].arg, _decorated(node, aliases, CLASS_METHOD))


def _bind_instances(reading: _ClassReading, aliases: Aliases, builders: set[str]) -> list[ast.expr]:
    """Read the attributes a class's methods bind to a parser on their receivers, which belong to the class, not to
    the module, and give each target that binds one."""
    found: list[ast.expr] = []
    for method, receiver, _ in reading.receivers.values():
        prefixes = _receiver_prefixes(receiver)
        called = builders | {f"{prefix}.{name}" for prefix in prefixes for name in reading.inherited_builders}
        for node in _own_nodes(method):
            for target in _parser_targets(node, aliases, called):
                spelled = spelling(target)
                if spelled.startswith(f"{receiver}."):
                    reading.instance.add(spelled.removeprefix(f"{receiver}."))
                    found.append(target)
    return found


def _bound_spellings(node: ast.AST, aliases: Aliases, builders: set[str], receiver_bound: set[int]) -> set[str]:
    """The spellings one statement binds to a parser, but for an attribute a method binds on its receiver."""
    return {
        spelled
        for target in _parser_targets(node, aliases, builders)
        if id(target) not in receiver_bound and (spelled := spelling(target))
    }


def _method_spellings(
    method: ast.FunctionDef | ast.AsyncFunctionDef,
    receiver: str,
    reading: _ClassReading,
    instance: set[str],
    reading_with: tuple[Aliases, set[str], set[int]],
) -> Spellings:
    """What a method reads as a parser beyond the module's: its class's parsers on its receiver, the class-level ones
    through type(<receiver>) and <receiver>.__class__ as well, its own local names bound to one, and its class's
    methods that return one, called on its receiver."""
    aliases, builders, receiver_bound = reading_with
    prefixes = _receiver_prefixes(receiver)
    reached = {f"{prefix}.{name}" for prefix in prefixes for name in reading.inherited_names}
    reached |= {f"{receiver}.{name}" for name in instance}
    called = builders | {f"{prefix}.{name}" for prefix in prefixes for name in reading.inherited_builders}
    for node in _own_nodes(method):
        reached |= _bound_spellings(node, aliases, called, receiver_bound)
    return Spellings(frozenset(reached), frozenset(called))


def parser_names(tree: ast.Module, aliases: Aliases) -> ParserBindings:
    """What a module binds to an argument parser, the one reader of its parser bindings, which the script-results
    policy and the exit tables both read: each spelling, such as cli or self.cli, bound by assignment to
    argparse.ArgumentParser(...), a subcommand's add_parser(...), or a call of a function annotated to return a parser,
    or annotated as one, and each parameter annotated as one; and each function annotated to return one, whose call is
    one, as `build().error(...)`.

    A binding in a module-level function or the module's body is read anywhere in the module, as written at the
    binding. A class's are read in that class's methods and its subclasses', through each one's first parameter, its
    receiver, and nowhere else: a name its own scope binds, under an if, try, or with as well, a property or method
    annotated to return a parser, and an attribute one of its methods binds on its receiver, as self.cli =
    argparse.ArgumentParser(). A class-level one is read on the receiver as self.cli, type(self).cli, and
    self.__class__.cli, and through the class's own name, as Tool.cli, or Outer.Inner.cli for a nested class, anywhere
    in the module; one bound on an instance is read on the receiver alone, and not in a class method. A method's own
    local name bound to what one of its class's methods returns, as `made = self.build()`, is read in that method
    alone. A static method has no receiver.

    Stated limits, which no repository code reaches: a base class another module defines is not read, nor a class or
    a parser reached through another name bound to it, such as `T = Tool`, nor an attribute set on a class from outside
    its scope or through type(self). A base is looked up among the module's classes by its spelling as written, never
    through the scope of a class that encloses it, and a class a function or method defines is reached by its own name
    alone. An attribute a class method binds on its receiver, as `cls.cli = ...`, is read as an instance's, so in the
    class's instance methods and not in a class method. A class body's own statements do not read the names it binds,
    as `cli.error(...)` after `cli = argparse.ArgumentParser()` in the same body. An instance reached outside its
    class's methods, as `Tool().cli` or `tool.cli` after `tool = Tool()`, is not read. A function or lambda nested in a
    method does not read its receiver's attributes."""
    classes = _classes(tree)
    class_scoped = {id(node) for reading in classes for node in _class_scope(reading.owner)}
    # The functions outside every class's scope annotated to return a parser, called by their names.
    builders = {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and id(node) not in class_scoped
        and is_parser_annotation(node.returns, aliases)
    }
    by_path: dict[str, list[_ClassReading]] = {}
    for reading in classes:
        by_path.setdefault(reading.path, []).append(reading)
        _read_class(reading, aliases, builders)
    lineages = {id(reading): _lineage(reading, by_path) for reading in classes}
    for reading in classes:
        reading.inherited_names = {name for each in lineages[id(reading)] for name in each.names}
        reading.inherited_builders = {name for each in lineages[id(reading)] for name in each.builders}
    # What a class binds at class level is reached through its own name anywhere in the module.
    names = {f"{reading.path}.{name}" for reading in classes for name in reading.inherited_names}
    builders |= {f"{reading.path}.{name}" for reading in classes for name in reading.inherited_builders}
    receiver_bound = {id(target) for reading in classes for target in _bind_instances(reading, aliases, builders)}
    methods = {
        id(method): _method_spellings(
            method,
            receiver,
            reading,
            set() if class_method else {name for each in lineages[id(reading)] for name in each.instance},
            (aliases, builders, receiver_bound),
        )
        for reading in classes
        for method, receiver, class_method in reading.receivers.values()
    }
    for node in ast.walk(tree):
        if id(node) in class_scoped:
            continue
        if isinstance(node, ast.arg) and is_parser_annotation(node.annotation, aliases):
            names.add(node.arg)
        names.update(_bound_spellings(node, aliases, builders, receiver_bound))
    return ParserBindings(Spellings(frozenset(names), frozenset(builders)), methods)


def _call_breaches(
    node: ast.Call, resolver: CallableResolver, parsers: ParserBindings, in_handler: bool, holder: ast.AST | None
) -> list[str]:
    """What one call does that "Script results" rules out, read in the function whose own body holds it."""
    breaches: list[str] = []
    function = resolver.name(node.func)
    if (
        isinstance(node.func, ast.Attribute)
        and node.func.attr == "error"
        and in_handler
        and parsers.is_parser(node.func.value, holder)
    ):
        breaches.append("reports a failure through parser.error; print FAILED <reason> and exit 1")
    stream: ast.expr | None = None
    message = node.args[0] if node.args else None
    if function in PRINTS:
        stream = next((keyword.value for keyword in node.keywords if keyword.arg == "file"), None)
    elif isinstance(node.func, ast.Attribute) and node.func.attr == "write":
        stream = node.func.value
    elif function == "json.dump":
        stream, message = call_argument(node, 1, "fp"), node
    target = resolver.name(stream) if stream is not None else "sys.stdout" if function in PRINTS else ""
    if target in STANDARD_ERROR and message is not None and _mentions_failed(message):
        breaches.append("prints FAILED on stderr; print it on stdout")
    if (
        target in STANDARD_OUTPUT
        and isinstance(message, ast.Call)
        and resolver.name(message.func) in {"json.dumps", "json.dump"}
    ):
        breaches.append("prints JSON; print one fact per line")
    return breaches


class _ExitCodes:
    """The codes one script's exits give, as "Script results" holds them: an int literal, negative or not, a name of a
    constant, or one an import names, read through ejryan89-skill-core's exit_constants as validation's exit tables and
    audit-skill's inventory read it, in modules `locate` finds, and either arm of a conditional. An import a function, a
    lambda, or a class body binds itself is read through what that import names, as `from codes import STALE` inside
    `main` is. Any other name that starts at one such a scope or a comprehension binds itself, a local or a parameter,
    holds a value the run computes, which the exit tables follow, so it is not read here; a name of the module's or an
    import's that exit_constants cannot settle is unread, a breach of its own, never a pass. Stated limits, forms no
    repository code writes: a local that hides a module constant of the same name in a function nested inside the one
    that binds it is read as the local; a name that starts at a class's own body is not read; and an exit given any
    other expression, such as arithmetic, `and` or `or`, a subscript, or a unary operation but a minus sign before an
    int literal, is not read."""

    def __init__(self, tree: ast.Module, resolver: CallableResolver, locate: exit_constants.Locate) -> None:
        self.resolver = resolver
        self.constants = exit_constants.read(tree, import_aliases(tree))
        self.locate = locate

    def _constants_of(self, node: ast.expr) -> exit_constants.ModuleConstants | None:
        """The constants a dotted name is read against: the module's, for one that starts at a name no function,
        lambda, comprehension, or class body binds itself; for one that starts at an import such a scope binds, that
        import alone, through what the scope's names give it, so an import bound again there is unread; and None for
        any other expression, a local or a parameter among them, which is not read."""
        root = node
        while isinstance(root, ast.Attribute):
            root = root.value
        if not isinstance(root, ast.Name):
            return None
        scope = self.resolver.scopes.get(id(root))
        owner = scope.owner(root.id) if scope is not None else None
        if owner is None or owner.parent is None:
            return self.constants
        if root.id in owner.imports:
            return exit_constants.ModuleConstants({}, frozenset(), {root.id: self.resolver.aliases(root)[root.id]})
        return None

    def breaches(self, node: ast.expr, allowed: frozenset[int]) -> list[str]:
        """What an exit given `node` breaks: each code it can give outside `allowed`, or a name it cannot read."""
        if isinstance(node, ast.IfExp):
            return self.breaches(node.body, allowed) + self.breaches(node.orelse, allowed)
        if (number := exit_constants.int_literal(node)) is not None:
            numbers = frozenset({number})
        elif isinstance(node, ast.Constant):
            numbers = frozenset()
        elif (constants := self._constants_of(node)) is not None:
            read = exit_constants.resolve(node, constants, self.locate)
            if read is None:
                return [
                    f"exits {ast.unparse(node)}, a code validation cannot read; give 0, 1, or 2 as an int literal or "
                    "a constant bound to one"
                ]
            numbers = read
        else:
            return []
        return [f"exits {number}; scripts exit only 0, 1, or 2" for number in sorted(numbers - allowed)]


def _catches_interrupt(handler: ast.ExceptHandler, resolver: CallableResolver) -> bool:
    """Whether an except clause names KeyboardInterrupt, alone or in a tuple, through the module's names."""
    caught = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(
        each is not None and resolver.name(each) in {"KeyboardInterrupt", "builtins.KeyboardInterrupt"}
        for each in caught
    )


class _ConstantsFinder:
    """Finds the constants of a module a skill's script imports by its dotted name, as Python's import finds it from
    import_folders, each module read once a run; None for one it does not find or cannot parse, whose names are
    unread."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.read: dict[Path, exit_constants.ModuleConstants | None] = {}

    def _constants(self, path: Path) -> exit_constants.ModuleConstants | None:
        if path not in self.read:
            try:
                tree = parse_python(path)
            except UnreadablePython:
                self.read[path] = None
            else:
                self.read[path] = exit_constants.read(tree, import_aliases(tree))
        return self.read[path]

    def locator(self, folder: PurePosixPath) -> exit_constants.Locate:
        """The locator for a script in `folder`, relative to the root."""
        folders = import_folders(self.root, folder)

        def locate(dotted: str) -> exit_constants.ModuleConstants | None:
            relative = PurePosixPath(*dotted.split("."))
            for each in folders:
                for candidate in (relative.with_suffix(".py"), relative / "__init__.py"):
                    path = self.root / each / candidate
                    if file_presence.is_present(path, other_is_absent=True):
                        return self._constants(path)
            return None

        return locate


# The codes a script exits with: the contract's, and run_main's Ctrl+C code, which "Script results" lists beside them,
# where an except clause that names KeyboardInterrupt gives it. A stated limit, a form no repository code writes: 130 is
# allowed anywhere lexically inside such a clause, in a function or lambda defined there and called elsewhere too.
INTERRUPTED_EXIT_CODES = frozenset({*CONTRACT_EXIT_CODES, INTERRUPTED_EXIT})


def _contract_breaches(tree: ast.Module, locate: exit_constants.Locate) -> list[tuple[int, str]]:
    """Where a script reports in a way "Script results" rules out, with what it does instead, each name read through
    the module's imports and the names it binds to one, and each exit code as _ExitCodes reads it."""
    breaches: list[tuple[int, str]] = []
    resolver = CallableResolver(tree)
    codes = _ExitCodes(tree, resolver, locate)
    # Each node's names read in its own scope, and an annotation the resolver never visited, such as a function's
    # return annotation, in the module's.
    parsers = parser_names(tree, lambda node: resolver.aliases(node if id(node) in resolver.scopes else tree))
    # The function whose own body holds each node, where a method reads its receiver's parsers.
    holders = {
        id(inner): function
        for function in ast.walk(tree)
        if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
        for inner in _own_nodes(function)
    }
    handlers = [node for node in ast.walk(tree) if isinstance(node, ast.ExceptHandler)]
    in_handler = {id(inner) for handler in handlers for statement in handler.body for inner in ast.walk(statement)}
    interrupted = {
        id(inner)
        for handler in handlers
        if _catches_interrupt(handler, resolver)
        for statement in handler.body
        for inner in ast.walk(statement)
    }

    def allowed(node: ast.AST) -> frozenset[int]:
        return INTERRUPTED_EXIT_CODES if id(node) in interrupted else frozenset(CONTRACT_EXIT_CODES)

    # The module-level main or _main, whose own returns run_main exits with, not those of the functions it defines:
    # each return holders gives it, the innermost function that holds the return.
    entry_points = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in {"main", "_main"}]
    for entry_point in entry_points:
        breaches.extend(
            (node.lineno, breach)
            for node in ast.walk(entry_point)
            if isinstance(node, ast.Return) and node.value is not None and holders.get(id(node)) is entry_point
            for breach in codes.breaches(node.value, allowed(node))
        )
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            breaches += [
                (node.lineno, breach)
                for breach in _call_breaches(node, resolver, parsers, id(node) in in_handler, holders.get(id(node)))
            ]
            function = exit_name(resolver.name(node.func))
            code = (
                exit_argument(node, function) if function in EXIT_CALLS and call_code(node, function) is None else None
            )
            if code is not None:
                breaches += [(node.lineno, breach) for breach in codes.breaches(code, allowed(node))]
    return sorted(breaches)


# A shipped or repository skill's stdout holds one fact per line, whatever outside value a line carries: a path, a
# file's content, a model's result, or git's or gh's error text may hold a line break, and the line after it reads as a
# fact of its own. So every stdout print in a shipped or repository skill's scripts prints text that cannot hold one: a
# literal on one line, a name the module binds once to such a literal, or what a choke point returns,
# ejryan89-skill-core's flat_text, fact_line, single_line, document_line, or console's failed_line; an f-string whose
# every value is one of those; an either-or of two of them; or a join of a comprehension whose every item is one, the
# final pass over every line. A print that must print something else, such as a Markdown report the skill shows as it
# is, is sanctioned beside the code as a module-level PRINT_ALLOWED = {scope: reason}. A module that speaks another
# protocol, under EXIT_CONTRACT_EXEMPT, is not read. A print passed as an argument, by position or by keyword, is
# followed into the parameter that takes it of a function, or of a class's __init__, that the module or another module
# defines at its top level, the other module's named through the module's imports, and on through each call that passes
# that parameter on and each attribute of self a method of the class binds to it; a call through any of them is a stdout
# print. A module a call names by its stem is the one in the caller's own scripts folder, in ejryan89-skill-core's, or
# in a skill_deps dependency's, in that order, as Python's import finds it, and each module of that stem where none
# holds it. Limits: a print a function returns, a container holds, or functools.partial binds is not followed, nor one a
# method's parameter takes, a call through self or any other receiver filling it, one an __init__ the class's own body
# does not define takes, as a dataclass's generated one or a base class's, one **kwargs takes, one a nested function's
# parameter takes, or one a name binds conditionally, as emit = emit or print, nor an attribute stored on or read on
# anything but a method's own self, nor sys.stdout.write passed as a value; and document_line keeps a tab, so a
# tab-separated fact line printed through it may gain a field, which this policy cannot tell from a document's own line,
# so document_line is for a document's own lines alone.
OUTPUT_CHOKE_POINTS = frozenset(
    {
        "flat_text.flat_text",
        "flat_text.fact_line",
        "flat_text.single_line",
        "flat_text.document_line",
        "console.failed_line",
    }
)
PRINT_ALLOWANCE = "PRINT_ALLOWED"
LOCAL_PREFIX = "<local>."
STREAM_WRITES = frozenset({"write", "writelines"})


def _one_line_literal(node: ast.expr) -> bool:
    """Whether a node is a literal that prints on one line: a string no line break splits, or any other constant."""
    if not isinstance(node, ast.Constant):
        return False
    return not isinstance(node.value, str) or node.value.splitlines() in ([], [node.value])


@dataclass(frozen=True)
class _Callee:
    """A callable a call fills: a function a module defines at its top level, or the __init__ of a class it defines
    there, which a call of the class fills from its second parameter on, after self."""

    function: ast.FunctionDef | ast.AsyncFunctionDef
    bound: bool

    def filled(self, call: ast.Call) -> Iterator[tuple[ast.arg, ast.expr]]:
        """Each parameter a call fills, with the argument it fills it with."""
        if not self.bound:
            return _arguments_by_parameter(self.function, call)
        receiver = ast.Constant(None)
        shifted = ast.Call(func=call.func, args=[receiver, *call.args], keywords=call.keywords)
        return (pair for pair in _arguments_by_parameter(self.function, shifted) if pair[1] is not receiver)


def _callees(tree: ast.Module) -> dict[str, _Callee]:
    """Each function a module defines at its top level, and each class there whose own body defines __init__, by
    name."""
    found = {name: _Callee(function, bound=False) for name, function in _top_functions(tree).items()}
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            for method in node.body:
                if isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef) and method.name == "__init__":
                    found[node.name] = _Callee(method, bound=True)
    return found


class _PassedPrints:
    """Where a module's calls reach print by a parameter or an attribute rather than by a name the module's imports
    and bindings give print: each parameter of a callable the module defines at its top level that a call passes
    print, and each attribute of self a method of a class the module defines binds to print. print is what the
    module's resolver reads as print, a name the module binds once to a name or an attribute that holds it, or a
    parameter or an attribute this reader has found holds it."""

    def __init__(self, tree: ast.Module, resolver: CallableResolver, name: str) -> None:
        self.resolver = resolver
        self.stem = PurePosixPath(name).stem
        self.folder = PurePosixPath(name).parent
        self.callees = _callees(tree)
        self.parameters: set[tuple[int, str]] = set()
        self.attributes: set[tuple[int, str]] = set()
        # Each method's own receiver, its first parameter, by the scope that binds it, with the class it belongs to.
        self.receivers: dict[tuple[int, str], int] = {}
        nodes = list(ast.walk(tree))
        for node in nodes:
            if not isinstance(node, ast.ClassDef):
                continue
            for method in node.body:
                if isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef) and (
                    positional := [*method.args.posonlyargs, *method.args.args]
                ):
                    self.receivers[(id(resolver.scopes[id(positional[0])]), positional[0].arg)] = id(node)
        self.calls = [node for node in nodes if isinstance(node, ast.Call)]
        self.stores = [
            (target, node.value)
            for node in nodes
            if isinstance(node, ast.Assign | ast.AnnAssign) and node.value is not None
            for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
            if isinstance(target, ast.Attribute)
        ]

    def _owner(self, node: ast.Name) -> _NameScope | None:
        """The scope that owns the name a node reads, or None."""
        scope = self.resolver.scopes.get(id(node))
        return scope.owner(node.id) if scope is not None else None

    def _holder(self, node: ast.Attribute) -> int | None:
        """The class whose method's own receiver an attribute is read on, or None for any other receiver."""
        receiver = node.value
        if not isinstance(receiver, ast.Name) or (owner := self._owner(receiver)) is None:
            return None
        return self.receivers.get((id(owner), receiver.id))

    def prints(self, node: ast.expr) -> bool:
        """Whether an expression stands for print."""
        if self.resolver.name(node) in PRINTS:
            return True
        seen: set[int] = set()
        while isinstance(node, ast.Name) and id(node) not in seen:
            seen.add(id(node))
            owner = self._owner(node)
            if owner is None:
                return False
            if (id(owner), node.id) in self.parameters:
                return True
            values = owner.bindings[node.id]
            if len(values) != 1 or not isinstance(values[0], ast.Name | ast.Attribute):
                return False
            node = values[0]
        if not isinstance(node, ast.Attribute):
            return False
        holder = self._holder(node)
        return holder is not None and (holder, node.attr) in self.attributes

    def seed(self, function: str, parameter: str) -> bool:
        """Record that a parameter of a callable the module defines holds print, and whether it was not yet known."""
        callee = self.callees.get(function)
        arguments = callee.function.args if callee is not None else None
        found = [] if arguments is None else [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]
        for argument in found:
            if argument.arg == parameter:
                key = (id(self.resolver.scopes[id(argument)]), parameter)
                if key in self.parameters:
                    return False
                self.parameters.add(key)
                return True
        return False

    def _called(
        self, call: ast.Call, imported: Callable[[str], Sequence[_PassedPrints]]
    ) -> list[tuple[_PassedPrints, str, _Callee]]:
        """The callable a call names, with the module that defines it at its top level and its name: the module's own,
        or another module's, named through the module's imports by a qualified name that ends in that module's stem
        and the callable's name, as `imported` finds the module of that stem; none for a call of anything else."""
        qualified = self.resolver.name(call.func)
        local = qualified.removeprefix(LOCAL_PREFIX)
        if local != qualified:
            key = None if "." in local else (self.stem, local)
            owners: Sequence[_PassedPrints] = [self]
        else:
            key = _called_key(qualified)
            owners = imported(key[0]) if key is not None else []
        if key is None:
            return []
        return [(owner, key[1], callee) for owner in owners if (callee := owner.callees.get(key[1])) is not None]

    def settle(self, imported: Callable[[str], Sequence[_PassedPrints]]) -> list[tuple[_PassedPrints, str, str]]:
        """Follow print through the module's calls and stores until they find nothing new, and return each parameter
        of a callable another module defines that a call here passes print, as that module's reader, the callable's
        name, and the parameter's."""
        passed: list[tuple[_PassedPrints, str, str]] = []
        changed = True
        while changed:
            changed = False
            for call in self.calls:
                for owner, name, callee in self._called(call, imported):
                    for parameter, given in callee.filled(call):
                        if not self.prints(given):
                            continue
                        if owner is self:
                            changed = self.seed(name, parameter.arg) or changed
                        else:
                            passed.append((owner, name, parameter.arg))
            for target, value in self.stores:
                holder = self._holder(target)
                if holder is not None and (holder, target.attr) not in self.attributes and self.prints(value):
                    self.attributes.add((holder, target.attr))
                    changed = True
        return passed


def import_folders(root: Path, folder: PurePosixPath) -> list[PurePosixPath]:
    """The folders a skill's script imports a module from by its bare name, in the order Python finds it: the script's
    own folder, ejryan89-skill-core's scripts, which every dependent puts on its path, and the scripts of each skill
    its skill_deps reach."""
    core = PurePosixPath("skills", SKILL_CORE, "scripts")
    skill = folder.parent
    dependencies = skill_dependency_closure(root, skill.name) if skill.parent == PurePosixPath("skills") else []
    return [folder, core, *(PurePosixPath("skills", name, "scripts") for name in dependencies)]


def _passed_prints(root: Path, modules: Sequence[tuple[str, ast.Module, CallableResolver]]) -> dict[str, _PassedPrints]:
    """Each module's passed prints by its name, each parameter a call in another module passes print seeded, read
    again until no module seeds a parameter of another's it had not. A module another names by its stem is the one
    the first of import_folders holding that stem holds, or, where none does, each module of that stem."""
    readers = {name: _PassedPrints(tree, resolver, name) for name, tree, resolver in modules}
    placed = {(reader.folder, reader.stem): reader for reader in readers.values()}
    by_stem: dict[str, list[_PassedPrints]] = defaultdict(list)
    for reader in readers.values():
        by_stem[reader.stem].append(reader)
    folders = {folder: import_folders(root, folder) for folder in {reader.folder for reader in readers.values()}}

    def importer(reader: _PassedPrints) -> Callable[[str], Sequence[_PassedPrints]]:
        def imported(stem: str) -> Sequence[_PassedPrints]:
            found = next((placed[key] for folder in folders[reader.folder] if (key := (folder, stem)) in placed), None)
            return [found] if found is not None else by_stem.get(stem, [])

        return imported

    pending = list(readers.values())
    while pending:
        stale: dict[int, _PassedPrints] = {}
        for reader in pending:
            for other, function, parameter in reader.settle(importer(reader)):
                if other.seed(function, parameter):
                    stale[id(other)] = other
        pending = list(stale.values())
    return readers


@dataclass(frozen=True)
class _OutputReader:
    """Reads what a module's stdout prints print: its imports and bindings, the module's own stem, so a choke point's
    own module calls it by its bare name, and the parameters and attributes print is passed into."""

    resolver: CallableResolver
    stem: str
    passed: _PassedPrints

    def name(self, node: ast.expr) -> str:
        qualified = self.resolver.name(node)
        return (
            f"{self.stem}.{qualified.removeprefix(LOCAL_PREFIX)}" if qualified.startswith(LOCAL_PREFIX) else qualified
        )

    def flat(self, node: ast.expr) -> bool:
        """Whether the text a node gives cannot hold a line break."""
        if isinstance(node, ast.Constant):
            return _one_line_literal(node)
        if isinstance(node, ast.Name):
            return self.module_constant(node)
        if isinstance(node, ast.JoinedStr):
            return all(
                self.flat(part.value) if isinstance(part, ast.FormattedValue) else self.flat(part)
                for part in node.values
            )
        if isinstance(node, ast.IfExp):
            return self.flat(node.body) and self.flat(node.orelse)
        if not isinstance(node, ast.Call):
            return False
        if self.name(node.func) in OUTPUT_CHOKE_POINTS:
            return True
        return (
            isinstance(node.func, ast.Attribute)
            and node.func.attr == "join"
            and isinstance(node.func.value, ast.Constant)
            and isinstance(node.func.value.value, str)
            and len(node.args) == 1
            and not node.keywords
            and isinstance(node.args[0], ast.GeneratorExp | ast.ListComp)
            and self.flat(node.args[0].elt)
        )

    def module_constant(self, node: ast.Name) -> bool:
        """Whether a name is one the module binds once, at its top, to a one-line literal, and no parameter or local
        of the scope reading it hides."""
        owner = self.resolver.scopes[id(node)].owner(node.id)
        if owner is None or owner.parent is not None:
            return False
        values = owner.bindings[node.id]
        return len(values) == 1 and isinstance(values[0], ast.Constant) and _one_line_literal(values[0])

    def printed(self, node: ast.Call) -> list[ast.expr] | None:
        """What a call prints on stdout, or None when it is no stdout print: print, under either name the builtins
        give it, given no file or sys.stdout, with its separator and its end, or a write to sys.stdout."""
        if self.passed.prints(node.func):
            stream = next((keyword.value for keyword in node.keywords if keyword.arg == "file"), None)
            if (
                stream is not None
                and not (isinstance(stream, ast.Constant) and stream.value is None)
                and self.resolver.name(stream) not in STANDARD_OUTPUT
            ):
                return None
            separators = [keyword.value for keyword in node.keywords if keyword.arg in {"sep", "end", None}]
            return [*node.args, *separators]
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr in STREAM_WRITES
            and self.resolver.name(node.func.value) in STANDARD_OUTPUT
        ):
            return [*node.args, *(keyword.value for keyword in node.keywords)]
        return None


def print_choke_point_problems(root: Path) -> list[str]:
    """Each stdout print in a shipped or repository skill's scripts, tests aside, whose text could hold a line break
    and no PRINT_ALLOWED entry sanctions, then each entry that sanctions nothing."""
    problems: list[str] = []
    paths = sorted(
        (
            path
            for scripts in skill_script_directories(root)
            for path in file_presence.matching(scripts, "*.py")
            if file_presence.is_present(path, other_is_absent=True) and not is_test_script(path)
        ),
        key=path_order,
    )
    if not paths:
        return [nothing_read("skill script", "print choke point")]
    modules = [(name, tree, CallableResolver(tree)) for _, name, tree in python_trees(paths, root, problems)]
    passed = _passed_prints(root, modules)
    for name, tree, resolver in modules:
        if _contract_exemption(tree):
            continue
        reader = _OutputReader(resolver, PurePosixPath(name).stem, passed[name])
        found = [
            (
                node.lineno,
                scope,
                "prints text that may hold a line break; pass each outside value through flat_text, fact_line, or "
                f"single_line, or state why in {PRINT_ALLOWANCE}; see {RESULTS_DOC}",
            )
            for node, scope in scoped_nodes(tree.body)
            if isinstance(node, ast.Call)
            and (printed := reader.printed(node)) is not None
            and not all(reader.flat(item) for item in printed)
        ]
        problems += sanctioned_problems(name, tree, PRINT_ALLOWANCE, found)
    return problems


# CodeQL's sensitive-data heuristic treats a call to a function whose name says "secret" or "trusted" (but not
# "untrusted" or "is_trusted") as returning a secret, and raises clear-text logging on wherever the result is printed.
# A commit SHA from a function named that way was flagged twice, so shipped code names such functions otherwise.
CODEQL_SECRET_NAME = re.compile(r"secret|(?<!un)(?<!un_)(?<!is)(?<!is_)trusted", re.IGNORECASE)


def secret_named_function_problems(root: Path) -> list[str]:
    """Report each function in shipped or deployer code whose name CodeQL reads as returning a secret."""
    files = [
        root / "deploy.py",
        *file_presence.matching(root / "deployer", "**/*.py"),
        *file_presence.matching(root / "tools", "**/*.py"),
    ]
    files += [path for scripts in skill_script_directories(root) for path in file_presence.matching(scripts, "**/*.py")]
    problems: list[str] = []
    ordered = sorted(
        (path for path in files if file_presence.is_present(path, other_is_absent=True) and not is_test_script(path)),
        key=lambda p: p.as_posix(),
    )
    if not ordered:
        return [nothing_read("module this policy reads", "secret-named function")]
    for _, name, tree in python_trees(ordered, root, problems):
        problems.extend(
            f"{name}:{node.lineno}: function {node.name} is named so CodeQL treats its result as a secret "
            "and flags printing it; name it for what it returns"
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and CODEQL_SECRET_NAME.search(node.name)
        )
    return problems


# Each tempfile call that makes a folder or a named file, by the position of its `dir` argument. TemporaryFile and
# SpooledTemporaryFile are left out: the file has no name another account could swap, only the descriptor this process
# holds.
TEMPORARY_MAKERS = {
    "tempfile.mkdtemp": 2,
    "tempfile.mkstemp": 2,
    "tempfile.mktemp": 2,
    "tempfile.TemporaryDirectory": 2,
    "tempfile.NamedTemporaryFile": 6,
}
TEMPORARY_FOLDER = "private_folder.temporary_directory()"
# The calls whose one argument and result name the same folder, as a later call's `dir`, path_containment's resolutions
# of a path among them.
FOLDER_KEEPING_CALLS = frozenset(
    {
        "pathlib.Path",
        "os.fspath",
        "str",
        "os.path.realpath",
        "os.path.abspath",
        "path_containment.resolved_path",
        "path_containment.strictly_resolved_path",
    }
)
# The path methods whose result names the folder their receiver names.
FOLDER_KEEPING_METHODS = frozenset({"resolve", "absolute"})
# What names the temporary directory as tempfile finds it, unjudged: its lookup, its cached value, and, read from any
# mapping by a subscript or a getter, or expanded in a string, the variables it reads first.
TEMPORARY_LOOKUPS = frozenset({"tempfile.gettempdir", "tempfile.gettempdirb"})
TEMPORARY_VALUE = "tempfile.tempdir"
TEMPORARY_VARIABLES = frozenset({"TMP", "TEMP", "TMPDIR"})
ENVIRONMENT_GETTERS = frozenset({"os.getenv", "os.getenvb"})
EXPANDED_TEMPORARY_VARIABLE = re.compile(r"\$\{?(?:TMPDIR|TEMP|TMP)\b|%(?:TMPDIR|TEMP|TMP)%")
DUPLICATION_ALLOWED = {
    "TEMPORARY_FOLDER_ROOTS": (
        "the folders whose Python the temporary-folder policy reads, a different fact from PACKAGE_ROOTS in "
        "skills/ejryan89-skill-core/scripts/type_check_roots.py, the folders other type-check roots import, which "
        "coincides with it in value today; importing one would move the other with it"
    ),
}
# The folders, besides each skill's scripts, whose Python the policy reads: the deployer's and the repository tools'.
TEMPORARY_FOLDER_ROOTS = ("deployer", "tools")
WORKING_FILES_DOC = '"Working files" in docs/adding-a-skill.md'
# The Bash program that makes a temporary file or folder, and the options of it that leave where to its template.
MKTEMP = "mktemp"
MKTEMP_TEMPLATE_OPTIONS = frozenset({"-d", "-q", "--directory", "--quiet"})
# The words a command runs ejryan89-skill-core's judge of the temporary directory with: the script, named directly or
# by a variable assigned a value naming it, and its command.
TEMPORARY_JUDGE = ("private_folder.py", "temporary-directory")
# Each name Python's interpreter answers to, read in any case: python, python3, python3.12, or py. A program that runs
# the judge is named so, and shell_targets reads Python named by hand in a skill's Markdown by it.
PYTHON_NAMES = r"python(?:3(?:\.\d+)?)?|py"
PYTHON_PROGRAM = re.compile(PYTHON_NAMES, re.IGNORECASE)
TEMPORARY_VARIABLE_WORD = re.compile(r"\$\{?(?:TMPDIR|TEMP|TMP)\b")
# A path at or below a fixed temporary directory, /tmp or /var/tmp, either also below macOS's /private, where a word, a
# value, or a string may start it: not inside a name, after a variable, quoted or not, or below another folder.
TEMPORARY_PATH = re.compile(r"(?<![\w.$/\\})])(?<![\w})]['\"])/(?:private/)?(?:var/)?tmp(?![\w.-])")
SHELL_VARIABLE_REFERENCE = re.compile(r"\$\{?#?([A-Za-z_]\w*)")
# A Bash variable read for its value, whole or with a prefix or a suffix removed, as `$JUDGED`, `${JUDGED}`, or
# `${TEMPORARY%/}`: never with a fallback, an alternative, a substitution, a slice, or its length.
JUDGED_REFERENCE = re.compile(r"\$(?:\{([A-Za-z_]\w*)(?:(?:##?|%%?)[^}]*)?\}|([A-Za-z_]\w*))")
# The builtins whose arguments assign variables, as an assignment before a command's program does.
DECLARING = frozenset({"export", "local", "readonly", "declare", "typeset"})
# The dynamic parts of a Bash word whose own text the grammar does not keep: a `$'...'` string holding an escape,
# arithmetic, the deprecated `$[ ]` among it, and an array's value; the policy reads such a word as written.
RAW_PARTS = frozenset({"$'", "$((", "$[", "((", "("})
# What a literal `$`, quoted, escaped, or in a quoted here-document's body, is read as, so it expands no variable: a
# character none of the policy's patterns reads as one, which no word or path holds before a `/` either.
LITERAL_DOLLAR = "\\"
# Each PowerShell spelling that names the temporary directory unjudged: its .NET and cmdlet lookups, and the variables
# it reads, through the env: drive in any spelling or the Environment class.
POWERSHELL_TEMPORARY = re.compile(
    r"New-TemporaryFile|GetTempPath|GetTempFileName|(?:env:[\\/]?|Environment::)(?:TMPDIR|TEMP|TMP)\b"
    r"|GetEnvironmentVariable\(\s*['\"](?:TMPDIR|TEMP|TMP)['\"]"
    r"|GetEnvironmentVariables\(\)\s*(?:\[\s*['\"]|\.)(?:TMPDIR|TEMP|TMP)\b|%(?:TMPDIR|TEMP|TMP)%",
    re.IGNORECASE,
)
# Each PowerShell reading of an environment variable by a name that is no literal, which may be TMPDIR, TEMP, or TMP:
# the env: drive given no name after it, as `Join-Path Env: TEMP` and "Env:$name" give, and a lookup through the
# Environment class given anything but one string literal that expands no variable.
POWERSHELL_UNREAD_VARIABLE = re.compile(
    r"(?<![\w-])env:(?![\\/]?[^\W\d]\w*)"
    r"|GetEnvironmentVariable\(\s*(?!['\"][^'\"$]*['\"]\s*[,)])"
    r"|GetEnvironmentVariables\(\)\s*(?:\[|\.(?:get_)?Item\()\s*(?!['\"][^'\"$]*['\"]\s*[\])])",
    re.IGNORECASE,
)
# What a Bash variable holds at a place in its script, read in text order: the judge's folder, the temporary directory
# unjudged, or anything else.
ShellValue = Literal["judged", "temporary", "other"]
FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef


def _dir_values(call: ast.Call, position: int) -> list[ast.expr]:
    """The `dir` a tempfile call is given, by keyword or at `position`, each that is not the constant None."""
    given = [keyword.value for keyword in call.keywords if keyword.arg == "dir"]
    if len(call.args) > position and not any(isinstance(argument, ast.Starred) for argument in call.args[:position]):
        given.append(call.args[position])
    return [value for value in given if not (isinstance(value, ast.Constant) and value.value is None)]


def _bound_root(function: ast.expr, resolver: CallableResolver) -> bool:
    """Whether the name a dotted callable starts from is one the module binds, as by an import: the resolver reads a
    name nothing binds as itself, so a module that never imports private_folder would pass by spelling its name."""
    root = function
    while isinstance(root, ast.Attribute):
        root = root.value
    scope = resolver.scopes.get(id(root))
    return isinstance(root, ast.Name) and scope is not None and scope.owner(root.id) is not None


def _span(node: ast.AST) -> tuple[tuple[int, int], tuple[int, int]]:
    start = (getattr(node, "lineno", 0), getattr(node, "col_offset", 0))
    return start, (getattr(node, "end_lineno", None) or start[0], getattr(node, "end_col_offset", None) or start[1])


@dataclass(frozen=True)
class _Parameter:
    """A parameter of a function the module defines, given no default, and where its callers pass it."""

    function: FunctionNode
    name: str
    position: int | None
    method: bool


class _TemporaryReader:
    """What one module's code makes in the temporary directory: each `dir` it traces to a folder the module holds, and
    each write it traces to the temporary directory as tempfile finds it, a parameter followed into the arguments every
    call of its function in the module passes. A function the module never calls is taken to be handed a folder its
    caller holds, since another module's calls are not read."""

    def __init__(self, tree: ast.Module) -> None:
        self.tree = tree
        self.resolver = CallableResolver(tree)
        self.functions: list[tuple[FunctionNode, bool]] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                self.functions += [
                    (child, not _is_static(child)) for child in node.body if isinstance(child, FunctionNode)
                ]
        methods = {id(function) for function, _ in self.functions}
        self.functions += [
            (node, False) for node in ast.walk(tree) if isinstance(node, FunctionNode) and id(node) not in methods
        ]
        self.calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
        self.parents = parent_nodes(tree)
        functions = {id(call.func) for call in self.calls}
        # Each reference to a function by its name that is no call's function: a value handed on, as to
        # functools.partial, a thread, map, or another name, whose calls the module does not show.
        self.values: dict[str, list[ast.expr]] = {}
        for node in ast.walk(tree):
            if (
                isinstance(node, (ast.Name, ast.Attribute))
                and isinstance(node.ctx, ast.Load)
                and id(node) not in functions
            ):
                self.values.setdefault(node.id if isinstance(node, ast.Name) else node.attr, []).append(node)

    def parameter(self, name: ast.Name) -> _Parameter | None:
        """The parameter a name reads, given no default, in the innermost function the module defines around it."""
        scope = self.resolver.scopes.get(id(name))
        owner = scope.owner(name.id) if scope is not None else None
        if owner is None or name.id in owner.imports:
            return None
        found: list[_Parameter] = []
        for function, method in self.functions:
            start, end = _span(function)
            if not start <= _span(name)[0] <= end:
                continue
            arguments = function.args
            positional = [*arguments.posonlyargs, *arguments.args]
            names = [argument.arg for argument in positional]
            if name.id in names:
                found.append(_Parameter(function, name.id, names.index(name.id), method))
            elif name.id in [argument.arg for argument in arguments.kwonlyargs]:
                found.append(_Parameter(function, name.id, None, method))
        return max(found, key=lambda parameter: _span(parameter.function)[0], default=None)

    def arguments(self, parameter: _Parameter) -> list[ast.expr | None]:
        """What each call of the parameter's function in the module passes it, None for a call that may pass it
        through an unpacked argument and for each place the function is handed on as a value; a call that leaves it
        out is left out."""
        passed: list[ast.expr | None] = [None for _ in self.values.get(parameter.function.name, [])]
        for call in self.calls:
            func = call.func
            by_name = isinstance(func, ast.Name) and func.id == parameter.function.name
            by_attribute = isinstance(func, ast.Attribute) and func.attr == parameter.function.name
            if not by_name and not by_attribute:
                continue
            keyword = [item.value for item in call.keywords if item.arg == parameter.name]
            if keyword:
                passed += keyword
                continue
            index = None
            if parameter.position is not None:
                index = parameter.position - (1 if parameter.method and by_attribute else 0)
            if index is not None and 0 <= index < len(call.args):
                given = call.args[: index + 1]
                passed.append(None if any(isinstance(item, ast.Starred) for item in given) else call.args[index])
            elif any(isinstance(item, ast.Starred) for item in call.args) or any(
                item.arg is None for item in call.keywords
            ):
                passed.append(None)
        return passed

    def handed_alongside(self, parameter: _Parameter) -> list[ast.expr]:
        """Every other argument of each call the parameter's function is handed to as a value, such as
        `functools.partial(make, folder)` or `threading.Thread(target=make, args=(folder,))`, any of which may reach
        the parameter."""
        found: list[ast.expr] = []
        for reference in self.values.get(parameter.function.name, []):
            parent = self.parents.get(id(reference))
            while parent is not None and not isinstance(parent, ast.Call):
                parent = self.parents.get(id(parent))
            if parent is not None:
                given = [*parent.args, *(keyword.value for keyword in parent.keywords)]
                found += [argument for argument in given if argument is not reference]
        return found

    def holds(self, value: ast.expr, seen: frozenset[int] = frozenset()) -> bool:
        """Whether every value an expression may stand for is a folder the module holds: CHECKED_TEMPORARY_DIRECTORY
        called with nothing, a folder tempfile.mkdtemp made, whose own `dir` is held where it is made, a parameter
        every call in the module passes such a folder and whose function is never handed on as a value, or one of
        these kept by FOLDER_KEEPING_CALLS or FOLDER_KEEPING_METHODS, joined by `/` to what _joins_below accepts,
        chosen between by a conditional, or, for a held name, its parent or one of its `parents`. Anything else, such as
        tempfile.gettempdir(), a variable of the environment, or a literal, is not held.

        A stated limit: a folder rebound from itself, as `folder = folder / "part"`, in a loop, is read as not
        held, since the rebinding reads as leading back to its own binding, so a script that makes a temporary folder
        or file in such a folder is refused even when the folder it starts from is held; no script here rebinds a
        folder that way. Another: a name joined by `/` is read as below the folder even where it holds an absolute path
        no literal shows, which replaces the folder; no script here joins one. A chain of conditional rebindings with no
        cycle, as `f1 = f0 if flag else f0` repeated, is read once per path, so its reads double with each link."""
        if id(value) in seen:
            return False
        seen = seen | {id(value)}
        parameter = self.parameter(value) if isinstance(value, ast.Name) else None
        if parameter is not None and not all(
            argument is not None and self.holds(argument, seen) for argument in self.arguments(parameter)
        ):
            return False
        values = bound_values(value, self.resolver)
        return bool(values) and all(self._held(found, seen) for found in values)

    def _held(self, value: ast.expr, seen: frozenset[int]) -> bool:
        if isinstance(value, ast.Name):
            # A name that stands for itself: a parameter given no default, whose arguments holds judged, or a binding
            # whose value is unknown, such as a loop's or a with item's target, or an import.
            return self.parameter(value) is not None
        if isinstance(value, ast.IfExp):
            return self.holds(value.body, seen) and self.holds(value.orelse, seen)
        if isinstance(value, ast.BinOp) and isinstance(value.op, ast.Div):
            return self.holds(value.left, seen) and self._joins_below(value.right)
        if isinstance(value, ast.Attribute) and value.attr == "parent":
            return isinstance(value.value, ast.Name) and self.holds(value.value, seen)
        if (
            isinstance(value, ast.Subscript)
            and isinstance(value.value, ast.Attribute)
            and value.value.attr == "parents"
        ):
            return isinstance(value.value.value, ast.Name) and self.holds(value.value.value, seen)
        if not isinstance(value, ast.Call):
            return False
        called = _reached_name(value.func, self.resolver)
        if called == CHECKED_TEMPORARY_DIRECTORY:
            return not value.args and not value.keywords and _bound_root(value.func, self.resolver)
        if called == TEMPORARY_DIRECTORY_CALL:
            return True
        if called in FOLDER_KEEPING_CALLS:
            return len(value.args) == 1 and not value.keywords and self.holds(value.args[0], seen)
        if isinstance(value.func, ast.Attribute) and value.func.attr in FOLDER_KEEPING_METHODS:
            return not value.args and self.holds(value.func.value, seen)
        return False

    def _joins_below(self, name: ast.expr) -> bool:
        """Whether a name joined to a held folder by `/` stays below it: a name whose every value is no absolute path
        literal, or a relative string literal, neither of which reads the temporary directory. An absolute path on the
        right replaces the folder on the left."""
        if not isinstance(name, (ast.Name, ast.Constant)) or self.reads_temporary_directory(name):
            return False
        values = bound_values(name, self.resolver) if isinstance(name, ast.Name) else [name]
        return all(
            not isinstance(value, ast.Constant) or (isinstance(value.value, str) and not _absolute_literal(value.value))
            for value in values
        )

    def reads_temporary_directory(self, node: ast.AST) -> bool:
        """Whether an expression, followed through every name it reads to each value it may stand for, and through a
        parameter to what each call in the module passes it or hands on beside it, names the temporary directory as
        tempfile finds it, unjudged: TEMPORARY_LOOKUPS called, TEMPORARY_VALUE, or one of TEMPORARY_VARIABLES read
        from a mapping, by a subscript, ENVIRONMENT_GETTERS, or a LOOKUP_METHODS method, or expanded in a string, as
        os.path.expandvars does, or a string holding a TEMPORARY_PATH. It follows a worklist, so a long chain of names
        never deepens the stack."""
        pending: list[ast.AST] = [node]
        seen: set[int] = set()
        while pending:
            for part in ast.walk(pending.pop()):
                if id(part) in seen:
                    continue
                seen.add(id(part))
                if self._names_temporary_directory(part):
                    return True
                if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Load):
                    pending += [value for value in bound_values(part, self.resolver) if value is not part]
                    parameter = self.parameter(part)
                    if parameter is not None:
                        pending += [value for value in self.arguments(parameter) if value is not None]
                        pending += self.handed_alongside(parameter)
        return False

    def _temporary_key(self, key: ast.expr) -> bool:
        """Whether a key, as a literal, text or bytes, or through each value a name may stand for, is one of
        TEMPORARY_VARIABLES."""
        return any(_temporary_variable(value) for value in bound_values(key, self.resolver))

    def _names_temporary_directory(self, part: ast.AST) -> bool:
        if isinstance(part, ast.Call):
            called = _reached_name(part.func, self.resolver)
            getter = (
                called in ENVIRONMENT_GETTERS
                or called.rpartition(".")[2] in LOOKUP_METHODS
                or (isinstance(part.func, ast.Attribute) and part.func.attr in LOOKUP_METHODS)
            )
            return called in TEMPORARY_LOOKUPS or (getter and bool(part.args) and self._temporary_key(part.args[0]))
        if isinstance(part, ast.Name) and id(part) not in self.resolver.scopes:
            # A name the resolver gives no scope, as a comprehension's own assignment expression read in its element.
            return False
        if isinstance(part, (ast.Attribute, ast.Name)):
            return _reached_name(part, self.resolver) == TEMPORARY_VALUE
        if isinstance(part, ast.Subscript):
            return self._temporary_key(part.slice)
        if isinstance(part, ast.Constant) and isinstance(part.value, (str, bytes)):
            text = part.value.decode("utf-8", "replace") if isinstance(part.value, bytes) else part.value
            return EXPANDED_TEMPORARY_VARIABLE.search(text) is not None or TEMPORARY_PATH.search(text) is not None
        return False


def _absolute_literal(text: str) -> bool:
    """Whether a path literal is absolute on any platform: rooted, or naming a drive."""
    return text.startswith(("/", "\\")) or DRIVE.match(text) is not None


def _is_static(function: FunctionNode) -> bool:
    return any(isinstance(item, ast.Name) and item.id == "staticmethod" for item in function.decorator_list)


def _temporary_variable(node: ast.AST) -> bool:
    value = (
        node.value.decode("utf-8", "replace")
        if isinstance(node, ast.Constant) and isinstance(node.value, bytes)
        else None
    )
    return isinstance(node, ast.Constant) and (node.value if value is None else value) in TEMPORARY_VARIABLES


def _python_temporary_problems(name: str, tree: ast.Module) -> list[str]:
    reader = _TemporaryReader(tree)
    problems: list[str] = []
    for call in reader.calls:
        if (called := _reached_name(call.func, reader.resolver)) not in TEMPORARY_MAKERS:
            continue
        given = _dir_values(call, TEMPORARY_MAKERS[called])
        if not given:
            problems.append(
                f"{name}:{call.lineno}: {called} leaves its folder to TMPDIR; pass dir={TEMPORARY_FOLDER}, or a "
                f"folder the script already holds; see {WORKING_FILES_DOC}"
            )
        elif not all(reader.holds(value) for value in given):
            problems.append(
                f"{name}:{call.lineno}: {called} is given a dir validation cannot trace to {TEMPORARY_FOLDER} or a "
                f"folder the script already holds; pass one of those; see {WORKING_FILES_DOC}"
            )
    for node, token in write_nodes(tree, reader.resolver):
        if not isinstance(node, ast.Call) or token.startswith("tempfile."):
            continue
        destinations = write_destinations(node, reader.resolver.aliases(node.func))
        if any(reader.reads_temporary_directory(destination) for destination in destinations):
            problems.append(
                f"{name}:{node.lineno}: {token} writes in the temporary directory as tempfile finds it, unjudged; "
                f"make the folder with tempfile.mkdtemp(dir={TEMPORARY_FOLDER}); see {WORKING_FILES_DOC}"
            )
    for call in reader.calls:
        started = _started_arguments(call, reader.resolver)
        if started is not None and any(reader.reads_temporary_directory(argument) for argument in started[1]):
            problems.append(
                f"{name}:{call.lineno}: {started[0]} starts a command given the temporary directory as tempfile finds "
                f"it, or a path in it, unjudged; give it a folder made with tempfile.mkdtemp(dir={TEMPORARY_FOLDER}); "
                f"see {WORKING_FILES_DOC}"
            )
    return problems


def _started_arguments(call: ast.Call, resolver: CallableResolver) -> tuple[str, list[ast.expr]] | None:
    """The name of the PROCESS_STARTS entry a call names and every argument it is given but its environment, any of
    which may name where the command it starts writes, both read as the process-environment policy reads them; None for
    a call that starts no process."""
    found = _process_start(call, resolver)
    if found is None:
        return None
    named, start = found
    environment = _environment_argument(call, start)
    given = [*call.args, *(item.value for item in call.keywords)]
    return named, [argument for argument in given if argument is not environment]


def _without_comment(line: str) -> str:
    """A PowerShell line up to a `#` that starts a word outside quotes, where its comment starts. Outside single
    quotes, a backtick keeps the character after it from opening or closing a string or starting a comment, and an
    escaped blank or `;` before a `#` from ending a word there."""
    quote = ""
    index = 0
    escaped = -1
    while index < len(line):
        character = line[index]
        if character == "`" and quote != "'":
            escaped = index + 1
            index += 2
            continue
        if quote:
            quote = "" if character == quote else quote
        elif character in "'\"":
            quote = character
        elif character == "#" and (index == 0 or (line[index - 1] in " \t;" and escaped != index - 1)):
            return line[:index]
        index += 1
    return line


def _code_lines(text: str) -> list[tuple[int, str]]:
    """Each line of a PowerShell script with its number, its comment left out; PowerShell ends a line at CR, LF, or
    CRLF."""
    lines = LINE_BREAK.split(text)
    if lines[-1] == "":
        lines.pop()
    return [(number, _without_comment(line)) for number, line in enumerate(lines, 1)]


def _is_program(word: str, program: str) -> bool:
    """Whether a command word runs `program`, bare, by a path, or with an extension such as .exe."""
    return platform_support.program_name(PureWindowsPath(word).name).casefold() == program


def _assigned_words(command: Simple) -> list[Word]:
    """The words of a simple command that assign a whole variable, as Bash reads them: those before its program, and
    the arguments of a DECLARING builtin after it that are assignments. An element's assignment, NAME[SUBSCRIPT]=,
    assigns part of one, so it is read as a word."""
    prefix = list(itertools.takewhile(lambda word: word.assignment is not None, command.words))
    rest = command.words[len(prefix) :]
    if rest and rest[0].literal in DECLARING:
        prefix += [word for word in rest[1:] if word.assignment is not None]
    return [word for word in prefix if word.assignment is not None and not word.assignment.element]


def _word_text(word: Word, parts: tuple[Part, ...] | None = None) -> str:
    """The text of a word, or of an assignment's value, as the policy reads it for what it names: word_text's, each
    expansion by the text that names it, each command or process substitution by its form alone, since its own
    commands are read where they stand, and each literal `$`, quoted or escaped, as LITERAL_DOLLAR, so it expands
    nothing; or, where the grammar keeps no text of a part of its own, an array's value, arithmetic, or a `$'...'`
    string holding an escape, the text as written."""
    parts = word.parts if parts is None else parts
    if word.array or word.arithmetic or any(part.kind == "dynamic" and part.text in RAW_PARTS for part in parts):
        return word.raw if parts is word.parts else word.raw.partition("=")[2]
    literal = tuple(
        Part("text", part.text.replace("$", LITERAL_DOLLAR), part.quoted) if part.kind == "text" else part
        for part in parts
    )
    return word_text(Word(word.raw, literal))


class _TemporaryBash:
    """Where a Bash script names the temporary directory unjudged, read through ejryan89-skill-core's bash_syntax, the
    repository's one Bash grammar, in text order: each command in the order the script writes it, wherever Bash runs
    one, in a list, a compound command, a function's body, and a command or process substitution, and each word a
    command expands, a redirection's target included, and each here-document's body. What each variable holds at
    each place, ShellValue, is the value of the assignment to it written last before that place, whatever branch it
    sits in: "judged", a value that is one command substitution running the judge as its one command, or that starts
    by reading a variable holding the judged folder, in a JUDGED_REFERENCE form; "temporary", a value whose text
    outside its substitutions expands TMPDIR, TEMP, or TMP, holds a TEMPORARY_PATH, or reads a variable holding the
    temporary directory unjudged; or "other", as any other value and every append is. Raises BashSyntaxError for a
    script the grammar refuses, or a substitution in it that it refuses, one in a here-document's body included."""

    def __init__(self, text: str) -> None:
        # Every value written for each variable, wherever it stands, by which a variable may name the judge's script.
        self.assigned: dict[str, list[str]] = {}
        read = every_command(text)
        # Whether a word that is BASH alone names the running bash here, as shell_commands reads it.
        self.running_bash = not binds_running_bash(text, read)
        for command in read:
            if isinstance(command, Simple):
                for word in _assigned_words(command):
                    assert word.assignment is not None
                    value = _word_text(word, word.assignment.value)
                    self.assigned.setdefault(word.assignment.name, []).append(value)
        self.values: dict[str, list[tuple[int, ShellValue]]] = {}
        # The place each word and each here-document's body stands at, counted in text order.
        self.place = 0
        # The line of each mktemp command not judged, and the first text on each line that names the temporary
        # directory unjudged.
        self.unjudged: set[int] = set()
        self.named: dict[int, str] = {}
        self.read_list(parse(text))

    def read_list(self, node: CommandList) -> None:
        for and_or, _ in node.items:
            for pipeline in [and_or.first, *(pipeline for _, pipeline in and_or.rest)]:
                for command in pipeline.commands:
                    self.read_command(command)

    def read_command(self, node: Command) -> None:
        """Read a command where the script writes it: each word, its substitutions read as the commands they run,
        unless one runs the judge, which may name the temporary directory, as `update.sh` hands its judge
        `"${TMPDIR:-/tmp}"`; an assignment's value, which only gives the variable what it holds; and each mktemp."""
        if isinstance(node, FunctionDefinition):
            self.read_command(node.body)
            return
        assigning = _assigned_words(node) if isinstance(node, Simple) else []
        for word in expanded_words(node):
            if any(word is assigned for assigned in assigning):
                self.read_substitutions(word.substitutions)
                self.assign(word)
            else:
                self.name(_word_text(word), word.line)
                self.read_substitutions(word.substitutions)
            self.place += 1
        for document in here_documents(node):
            text = document.body.replace("$", LITERAL_DOLLAR) if document.quoted else document.body
            self.name(text, source_lines(document.body) or line_numbers(document.body))
            # A body's substitution the grammar cannot read is refused with the script, as every other one is,
            # rather than read as running nothing, so a mktemp in it is never passed unjudged.
            if document.unclosed:
                raise BashSyntaxError("a here-document's body holds an expansion it never closes")
            self.read_substitutions(document.substitutions)
            self.place += 1
        if isinstance(node, Simple):
            self.judge_mktemp(node)
        for listed in command_bodies(node):
            self.read_list(listed)

    def read_substitutions(self, sources: Sequence[str]) -> None:
        """Read the commands each substitution runs, unless it runs the judge."""
        for source in sources:
            if not self.runs_judge(source):
                self.read_list(parse(source))

    def assign(self, word: Word) -> None:
        """Give the variable a word assigns the value it holds from here on."""
        assignment = word.assignment
        assert assignment is not None
        value = _word_text(word, assignment.value)
        parts = [part for part in assignment.value if part.text or part.kind != "text"]
        substitution = len(parts) == 1 and parts[0].kind == "dynamic" and parts[0].text in ("$(", "`")
        if not assignment.appends and substitution and len(word.substitutions) == 1:
            held: ShellValue = "judged" if self.runs_judge(word.substitutions[0]) else "other"
        else:
            held = "other"
        if held != "judged" and self.temporary_words(value):
            held = "temporary"
        named = JUDGED_REFERENCE.match(value)
        if held == "other" and not assignment.appends and named and self.held(named[1] or named[2]) == "judged":
            held = "judged"
        self.values.setdefault(assignment.name, []).append((self.place, held))

    def held(self, name: str) -> ShellValue | None:
        """What a variable holds here: its last assignment's value written before this place, or None."""
        found = [value for at, value in self.values.get(name, []) if at < self.place]
        return found[-1] if found else None

    def _names_judge(self, word: str) -> bool:
        if word.endswith(TEMPORARY_JUDGE[0]):
            return True
        named = SHELL_VARIABLE_REFERENCE.match(word)
        return named is not None and any(TEMPORARY_JUDGE[0] in value for value in self.assigned.get(named.group(1), []))

    def runs_judge(self, source: str) -> bool:
        """Whether a substitution's text runs only the judge, as `python [options] private_folder.py
        temporary-directory [folder]`, its one command, with the interpreter by its name or a variable, as update.sh's
        "$PYTHON", or as the script itself, named directly or by a variable assigned a value naming it; any other
        program merely names it, and a list, a pipeline, or a compound command runs more than the judge."""
        items = parse(source).items
        and_or = items[0][0] if len(items) == 1 and not items[0][1] else None
        if and_or is None or and_or.rest or and_or.first.negated or len(and_or.first.commands) != 1:
            return False
        command = and_or.first.commands[0]
        words = command_words(command, "_") if isinstance(command, Simple) else []
        if not words:
            return False
        if self._names_judge(words[0]):
            return words[1:2] == [TEMPORARY_JUDGE[1]]
        if not (
            SHELL_VARIABLE_REFERENCE.fullmatch(words[0])
            or PYTHON_PROGRAM.fullmatch(platform_support.program_name(PureWindowsPath(words[0]).name))
        ):
            return False
        rest = list(itertools.dropwhile(lambda word: word.startswith("-"), words[1:]))
        return len(rest) > 1 and self._names_judge(rest[0]) and rest[1] == TEMPORARY_JUDGE[1]

    def temporary_words(self, text: str) -> list[re.Match[str]]:
        """Each place in a text that names the temporary directory unjudged here: TMPDIR, TEMP, or TMP expanded, a
        TEMPORARY_PATH, or a variable holding the temporary directory."""
        found = [*TEMPORARY_VARIABLE_WORD.finditer(text), *TEMPORARY_PATH.finditer(text)]
        found += [
            reference
            for reference in SHELL_VARIABLE_REFERENCE.finditer(text)
            if self.held(reference.group(1)) == "temporary"
        ]
        return sorted(found, key=lambda found: found.start())

    def name(self, text: str, line: int | Sequence[int]) -> None:
        """Note the first text naming the temporary directory unjudged on each line a text holds, which starts on
        `line`, or whose characters stand on `line`'s lines."""
        # A text that starts on `line` counts its lines at LF alone, as Bash does, over its line starts, read once.
        starts = line_starts(text, LINE_FEED) if not isinstance(line, Sequence) else []
        for found in self.temporary_words(text):
            at = line[found.start()] if isinstance(line, Sequence) else line + line_index(starts, found.start())
            self.named.setdefault(at, found.group(0))

    def judge_mktemp(self, command: Simple) -> None:
        """Note a command that runs mktemp, bare, by a path, or with .exe, itself or through a wrapper, eval, a shell's
        -c script, or a trap's action, as shell_commands reads them, unless the words after it give it only options that
        leave where it makes the file to its one template, which starts by reading, in a JUDGED_REFERENCE form, a
        variable holding the judged folder here and names no other temporary directory."""
        words = command_words(command)
        if self.running_bash:
            # As reading_words reads it: a word that is BASH alone is the running bash, so the script its -c gives is
            # read, as bash's is.
            own = command.words[len(command.words) - len(words) :]
            words = [
                RUNNING_BASH_TEXT if is_running_bash(word) else text for word, text in zip(own, words, strict=True)
            ]
        runs: list[list[str]] = [words]
        _wrapped_programs(words, runs)
        for run in runs:
            if not run or not _is_program(run[0], MKTEMP):
                continue
            arguments = run[1:]
            templates = [argument for argument in arguments if not argument.startswith("-")]
            named = JUDGED_REFERENCE.match(templates[0]) if len(templates) == 1 else None
            if not (
                all(argument in MKTEMP_TEMPLATE_OPTIONS for argument in arguments if argument.startswith("-"))
                and named is not None
                and self.held(named[1] or named[2]) == "judged"
                and not TEMPORARY_VARIABLE_WORD.search(templates[0])
            ):
                self.unjudged.add(command.line)


def _bash_temporary_problems(name: str, text: str) -> list[str]:
    try:
        reading = _TemporaryBash(text)
    except BashSyntaxError as error:
        return [
            f"{name}:1: validation cannot read the script as Bash ({error}), so where it makes its temporary files is "
            f"unjudged; write it as Bash reads it; see {WORKING_FILES_DOC}"
        ]
    problems: list[str] = []
    for number in sorted(reading.unjudged | set(reading.named)):
        if number in reading.unjudged:
            problems.append(
                f"{name}:{number}: mktemp makes a file validation cannot trace to the folder `python "
                "private_folder.py temporary-directory` prints; give it one template in a variable assigned from that "
                f"folder, as update-coding-agent-skills' update.sh does; see {WORKING_FILES_DOC}"
            )
        if number in reading.named:
            problems.append(
                f"{name}:{number}: {reading.named[number]} names the temporary directory unjudged; work in the folder "
                "`python private_folder.py temporary-directory` prints, as update-coding-agent-skills' update.sh "
                f"does; see {WORKING_FILES_DOC}"
            )
    return problems


def _without_block_comments(text: str) -> str:
    """A PowerShell script with each `<# ... #>` block comment left out, keeping its line breaks so every later line
    keeps its number; one left open runs to the end."""
    kept: list[str] = []
    index = 0
    while (start := text.find("<#", index)) >= 0:
        end = text.find("#>", start + 2)
        stop = len(text) if end < 0 else end + 2
        kept += [text[index:start], "\n" * text.count("\n", start, stop)]
        index = stop
    return "".join([*kept, text[index:]])


def _powershell_temporary_problems(name: str, text: str) -> list[str]:
    judge = (
        f"make the file in the folder `python private_folder.py temporary-directory` prints; see {WORKING_FILES_DOC}"
    )
    problems: list[str] = []
    for number, line in _code_lines(_without_block_comments(text)):
        problems += [
            f"{name}:{number}: {found.group(0)} names the temporary directory unjudged; {judge}"
            for found in sorted(
                [*POWERSHELL_TEMPORARY.finditer(line), *TEMPORARY_PATH.finditer(line)], key=lambda found: found.start()
            )
        ]
        problems += [
            f"{name}:{number}: {found.group(0).strip()} reads an environment variable by a name that is no literal, "
            f"which may be TMPDIR, TEMP, or TMP; name the variable in a literal, and {judge}"
            for found in POWERSHELL_UNREAD_VARIABLE.finditer(line)
        ]
    return problems


def _script_text(path: Path, name: str, problems: list[str]) -> str | None:
    """A Bash or PowerShell script's text, or None once problems names why it cannot be read, as python_trees names a
    Python file's."""
    try:
        return path.read_bytes().decode("utf-8-sig")
    except OSError as error:
        problems.append(f"{name} cannot be read: {error.strerror or error}")
    except UnicodeDecodeError as error:
        problems.append(f"{name} holds a byte that is not UTF-8 at offset {error.start}; save it as UTF-8")
    return None


SHELL_TEMPORARY_READERS = (("**/*.sh", _bash_temporary_problems), ("**/*.ps1", _powershell_temporary_problems))


def temporary_folder_problems(root: Path) -> list[str]:
    """Each place in a shipped or repository skill's scripts, the deployer, or the repository tools, tests aside, that
    makes a temporary folder or file where no check ran that no other account can rename a folder above it and swap
    what a later step reads: a tempfile call left to TMPDIR or given a `dir` that is not the temporary directory
    `private_folder.temporary_directory()` judges or a folder the script already holds, a write into the temporary
    directory as tempfile finds it or by a fixed path, or a process started with an argument naming it, a Bash mktemp
    given no template from a variable holding the folder `private_folder.py temporary-directory` prints, a Bash word
    naming the temporary directory unjudged, and a PowerShell spelling that names the temporary directory, a fixed
    path in it, or an environment variable by a name that is no literal."""
    problems: list[str] = []
    sources = [
        *(scripts for scripts in skill_script_directories(root)),
        *(root / folder for folder in TEMPORARY_FOLDER_ROOTS),
    ]

    def matching(pattern: str) -> list[Path]:
        found = [path for source in sources for path in file_presence.matching(source, pattern)]
        if pattern == "**/*.py":
            found.append(root / "deploy.py")
        return sorted(
            (
                path
                for path in found
                if file_presence.is_present(path, other_is_absent=True) and not is_test_script(path)
            ),
            key=lambda path: path.relative_to(root).as_posix(),
        )

    modules = matching("**/*.py")
    shells = [(path, reader) for pattern, reader in SHELL_TEMPORARY_READERS for path in matching(pattern)]
    if not modules and not shells:
        return [nothing_read("script or module this policy reads", "temporary folder")]
    for _, name, tree in python_trees(modules, root, problems):
        problems.extend(_python_temporary_problems(name, tree))
    for path, reader in shells:
        name = path.relative_to(root).as_posix()
        text = _script_text(path, name, problems)
        if text is not None:
            problems.extend(reader(name, text))
    return problems


def _shell_exits(script: str) -> Iterator[tuple[int, str]]:
    """The line and digits of each exit a Bash script gives digits, as Bash reads its words, past a wrapper such as
    `command`. Raises BashSyntaxError where the grammar refuses the script."""
    for command in simple_commands(script):
        words = reading_words(command)[0]
        while words and words[0] != "exit":
            words = unwrapped(words)
        if words[1:] and words[1].isdecimal():
            yield command.line, words[1]


def script_contract_problems(root: Path) -> list[str]:
    """Report skill scripts that break "Script results": a failure through parser.error or on stderr, JSON output,
    or an exit code other than 0, 1, and 2, or 130 where an except clause that names KeyboardInterrupt gives it, a
    Python script's read as _ExitCodes reads it, with each module its imports name found as _ConstantsFinder finds
    it, and a Bash script's as the digits its exit is given. A module that must speak another protocol says why in
    EXIT_CONTRACT_EXEMPT. Stated limits, forms no repository code writes: a Bash script's exit given anything but
    digits, as `exit "$CODE"`, one in text eval, a trap, or a shell's -c runs, and a PowerShell script's exit are not
    read, and neither are those _ExitCodes and INTERRUPTED_EXIT_CODES state."""
    problems: list[str] = []
    finder = _ConstantsFinder(root)
    paths = sorted(
        (
            path
            for scripts in skill_script_directories(root)
            for path in file_presence.matching(scripts, "*")
            if path.suffix in {".py", ".sh", ".bash"}
            and file_presence.is_present(path, other_is_absent=True)
            and not is_test_script(path)
        ),
        key=path_order,
    )
    if not paths:
        return [nothing_read("skill script", "script contract")]
    for path in paths:
        name = path.relative_to(root).as_posix()
        # The bytes as written, since Bash ends a line at LF alone and read_text would make a lone CR one.
        text = path.read_bytes().decode("utf-8", "replace")
        if path.suffix == ".py":
            try:
                tree = parse_python(path)
            except UnreadablePython as error:
                problems.append(f"{name} {error}")
                continue
            exemption = _contract_exemption(tree)
            if exemption is None:
                problems.append(f"{name}: {CONTRACT_EXEMPTION} must be a non-empty string saying why")
            elif not exemption:
                locate = finder.locator(PurePosixPath(name).parent)
                problems += [
                    f"{name}:{line} {breach}; see {RESULTS_DOC}" for line, breach in _contract_breaches(tree, locate)
                ]
        else:
            try:
                exits = list(_shell_exits(text))
            except BashSyntaxError as error:
                problems.append(refused_bash_problem(name, str(error), RESULTS_DOC))
                continue
            # A code past the digit limit, or in digits other than ASCII, is outside the contract too.
            problems += [
                f"{name}:{line} exits {code}; scripts exit only 0, 1, or 2; see {RESULTS_DOC}"
                for line, code in exits
                if whole_number.parse(code) not in CONTRACT_EXIT_CODES
            ]
    return problems


# The command each shared client runs, and the client a skill script runs it through. A program is read as one of them
# by its name as written, after its path and .exe, so git in another case, as `Git`, is not read as git, a stated
# limit no repository code writes: it is no declared tool, which skill_command_problems refuses.
CLIENT_COMMANDS = {"git": "git_client.py's GitClient", "gh": "github_client.py's GitHubClient"}
CLIENTS_DOC = '"Script results" in docs/adding-a-skill.md'


def _client_commands(node: ast.AST, reader: CommandReader) -> list[tuple[int, str]]:
    """The line and the git or gh command a node starts: a list or tuple that begins with it, or a call that runs a
    command given it, such as `subprocess.run("git fetch", shell=True)`, directly or through a name bound to it, git's
    dashed program, as git-fetch, read as git; and UNREAD_BASH for Bash such a call hands a shell that the grammar
    refuses, which may run either."""
    found: list[tuple[int, str]] = []
    if isinstance(node, (ast.List, ast.Tuple)) and node.elts:
        first = node.elts[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, (str, bytes)):
            found = [(first.lineno, str(_text_constant(first).value).split(" ", 1)[0])]
    elif isinstance(node, ast.Call):
        found = reader.started(node)
    # git runs its dashed program, git-<name>, as `git <name>`.
    found = [(line, "git" if dashed_subcommand(command) else command) for line, command in found]
    return [(line, command) for line, command in found if command in CLIENT_COMMANDS or command.startswith(UNREAD_BASH)]


def client_command_problems(root: Path) -> list[str]:
    """Report a Python skill script outside ejryan89-skill-core that runs git or gh itself instead of through
    ejryan89-skill-core.

    The clients read no stdin, turn every prompt off, bound each command with a timeout, and classify its failures;
    a command a script starts itself has none of that, so a sweep can wait forever on a credential prompt.
    """
    problems: list[str] = []
    clients = skill_client_classes(root)
    paths = sorted(
        (
            path
            for scripts in skill_script_directories(root)
            for path in file_presence.matching(scripts, "**/*.py")
            if not is_test_script(path)
            and not posix_within(path.relative_to(root).as_posix(), SKILL_CORE_SCRIPTS, strict=True)
        ),
        key=path_order,
    )
    if not paths:
        return [nothing_read("skill script", "client command")]
    for path in paths:
        name = path.relative_to(root).as_posix()
        try:
            reader = command_reader(path, clients)
        except UnreadablePython as error:
            problems.append(f"{name} {error}")
            continue
        problems += reader.problems(name)
        commands = {found for node in ast.walk(reader.tree) for found in _client_commands(node, reader)}
        for line, command in sorted(commands):
            if command.startswith(UNREAD_BASH):
                problems.append(refused_bash_problem(f"{name}:{line}", command, COMMANDS_DOC))
                continue
            problems.append(
                f"{name}:{line} runs {command} itself; run it through {SKILL_CORE}'s {CLIENT_COMMANDS[command]}, "
                f"which bounds it and turns prompts off; see {CLIENTS_DOC}"
            )
    return problems


# The repository's own process wrappers, each handed the whole command, by every name a module's imports give them: a
# deployer module imports platform_support relatively, which the resolver names <local>.platform_support.
REPOSITORY_RUNNERS: dict[str, tuple[int, str]] = {
    **COMMAND_RUNNERS,
    **{f"{prefix}platform_support.run_tool": (0, "arguments") for prefix in ("", "deployer.", "<local>.")},
    "job_pool.run_process": (0, "arguments"),
    "job_pool.program_output": (0, "arguments"),
}
# The one runner of each checker whose findings could be turned off by a setting outside the repository, by its file
# and function: it alone starts the checker, with the options and the environment that keep those settings out. The
# deployer's runners start it through platform_support.run_tool, and validation's as jobs, through run_process, or
# through program_output for a check that reads its findings.
CHECKER_RUNNERS = {
    "shellcheck": frozenset(
        {
            ("deployer/render.py", "run_shellcheck"),
            ("tests/validation/toolchain.py", "shellcheck_job"),
            ("tests/validation/toolchain.py", "shellcheck_output"),
        }
    ),
    "bash -n": frozenset(
        {("deployer/render.py", "run_bash_syntax_check"), ("tests/validation/toolchain.py", "bash_syntax_job")}
    ),
    "ruff": frozenset({("tests/validation/toolchain.py", "ruff_job")}),
    "mypy": frozenset({("tests/validation/toolchain.py", "mypy_job")}),
}
# The settings each checker's runner starts it with, which no other function names, and where each is defined.
CHECKER_SETTINGS = {
    "SHELLCHECK_ENVIRONMENT": ("shellcheck", "deployer/render.py"),
    "RUFF_OPTIONS": ("ruff", "tests/validation/toolchain.py"),
    "MYPY_ENVIRONMENT": ("mypy", "tests/validation/toolchain.py"),
}
CHECKER_PROGRAMS = frozenset({"shellcheck", "ruff", "mypy"})
# mypy's package installs other programs that run its checks, dmypy, its daemon, and mypyc among them, and holds its
# daemon as the module mypy.dmypy; each program named mypy-anything or dmypy is read as mypy, which fails closed.
MYPY_PROGRAMS = ("mypy", "dmypy")
# The checkers whose Python packages would run them in this process, past their runners and the settings they keep
# out, and the one import of either outside a regression suite: the locator of the ruff program, which runs nothing.
CHECKER_PACKAGES = frozenset({"mypy", "ruff"})
CHECKER_IMPORTS = frozenset({("tests/validation/toolchain.py", "find_ruff")})
SHELL_PROGRAMS = frozenset({"bash", "sh"})
# bash's single-letter options, as its manual's Invocation section gives them: the letters of the set builtin, and -c,
# -i, -l, -r, -s, and -D, which take no value, behind one dash in any bundle, and command_wrappers'
# SHELL_ARGUMENT_LETTERS, -o and -O, which take the next word as an option's name. Its syntax check is -n, or -o noexec.
BASH_SHORT_FLAGS = frozenset("abefhkmnptuvxBCEHPTcilrsD")
BASH_SYNTAX_CHECK = "n"
BASH_SYNTAX_CHECK_OPTION = ("o", "noexec")
# The one place a PowerShell script may run PSScriptAnalyzer, and the settings it must pass so that no settings file
# beside a target or in the working folder is read.
SCRIPT_ANALYZER_RUNNER = ("tests/validation/shell_targets.py", "SCRIPT_ANALYZER_RUN")
SCRIPT_ANALYZER_SETTINGS = "-Settings @{}"
SCRIPT_ANALYZER_COMMAND = "Invoke-ScriptAnalyzer"
# Where every command a module starts must name a program the reader can read, or say why in COMMANDS_ALLOWED: the
# deployer, the tools, and validation, whose programs directly under tests/, the runner and the known-failure job's
# among them, python_checks.is_validation_program names. A skill's scripts are held to it by skill_command_problems.
READABLE_COMMAND_ROOTS = ("deployer", "tools", "tests/validation", "deploy.py")
CHECKER_ROOTS = (*READABLE_COMMAND_ROOTS, "skills", ".claude/skills", "conftest.py")
# The reader's problem with a call through an alias it cannot resolve, and the alias.
UNRESOLVED_ALIAS = re.compile(r" cannot resolve callable alias (\S+);")


def _literal_words(node: ast.expr) -> list[str | None]:
    """Each item of a command list or tuple as the string it holds, or None for an item that is not a literal."""
    items = node.elts if isinstance(node, (ast.List, ast.Tuple)) else []
    return [string_literal(item) for item in items]


def _shell_text(node: ast.expr) -> str | None:
    """A shell script a command hands a shell: a literal, or an f-string read with each placeholder as one word."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(str(part.value) if isinstance(part, ast.Constant) else " placeholder " for part in node.values)
    return None


def _checker_named(name: str) -> str | None:
    """The checker of CHECKER_PROGRAMS a program or a module names, in any case, without .exe, and by its top package,
    as `Ruff` and `mypy.dmypy` do, with every program of MYPY_PROGRAMS's names read as mypy; or None."""
    top = platform_support.program_name(name).casefold().split(".")[0]
    if top.startswith(MYPY_PROGRAMS):
        return "mypy"
    return top if top in CHECKER_PROGRAMS else None


def _runs_bash_syntax_check(words: Sequence[str | None]) -> bool:
    """Whether bash, given these words, may only check their script's syntax: -n alone or in a bundle of its letters, as
    -en, or -o in such a bundle, as -eo, whose name, the next word or one after it, is noexec."""
    for index, word in enumerate(words):
        if word is None or not word.startswith("-") or word.startswith("--"):
            continue
        letters = word[1:]
        if not letters or not set(letters) <= BASH_SHORT_FLAGS | SHELL_ARGUMENT_LETTERS:
            continue
        if BASH_SYNTAX_CHECK in letters:
            return True
        named = words[index + 1 : index + 1 + sum(letter in SHELL_ARGUMENT_LETTERS for letter in letters)]
        valued = [letter for letter in letters if letter in SHELL_ARGUMENT_LETTERS]
        if any(pair == BASH_SYNTAX_CHECK_OPTION for pair in zip(valued, named, strict=False)):
            return True
    return False


def started_checkers(reader: CommandReader, call: ast.Call) -> set[str]:
    """Each checker of CHECKER_RUNNERS a runner call may start: by the program it names, in any case, as `ruff` or
    `dmypy` names one, by the module Python's -m starts, as `-m ruff`, `-mruff`, or `-Im mypy` names one, as bash's
    syntax check, `bash -n`, `sh -en`, or `bash -o noexec`, or in a script a shell is handed with -c, read among its
    other options as shell_script_index reads it, as `-ec` or `-e -c`, an f-string's included; and UNREAD_BASH for
    Bash it hands a shell that the grammar refuses, which may start any. A program known only at run time may be
    Python or a shell, so its words are read as either's, which fails closed."""
    programs = {name for _, name in reader.started(call)}
    found = {name for name in programs if name.startswith(UNREAD_BASH)}
    found |= {checker for name in programs if (checker := _checker_named(name)) is not None}
    shells = {platform_support.program_name(name).casefold() for name in programs} & SHELL_PROGRAMS
    for argument in reader._command_arguments(call):
        if isinstance(argument, Unreadable):
            continue
        words = _literal_words(argument)
        if (shells or not programs) and _runs_bash_syntax_check(words):
            found.add("bash -n")
        found |= {checker for package in started_packages(words) if (checker := _checker_named(package)) is not None}
        # A word known only at run time is read where it stands as a word that is no option, so the script a -c
        # runs may be an f-string.
        index = shell_script_index(["" if word is None else word for word in words[1:]])
        if isinstance(argument, (ast.List, ast.Tuple)) and index is not None:
            script = _shell_text(argument.elts[index + 1])
            started = shell_commands(script) if script is not None else set()
            found |= {name for name in started if name.startswith(UNREAD_BASH)}
            found |= {checker for name in started if (checker := _checker_named(name)) is not None}
    return found


def _checker_files(root: Path, files: list[Path]) -> list[tuple[Path, str]]:
    names = [(path, path.relative_to(root).as_posix()) for path in files if path.suffix == ".py"]
    return sorted(
        (
            (path, name)
            for path, name in names
            if not is_test_script(path)
            and (is_validation_program(name) or any(posix_within(name, top) for top in CHECKER_ROOTS))
        ),
        key=lambda found: path_order(found[0]),
    )


def checker_command_problems(root: Path, files: list[Path]) -> list[str]:
    """Each process start outside its checker's runner that may start ShellCheck, ruff, mypy, or a `bash -n`; each
    import of mypy or ruff but CHECKER_IMPORTS, which would run it in this process; each function but a runner that
    names a runner's settings; each PSScriptAnalyzer run written outside SCRIPT_ANALYZER_RUNNER, and that runner without
    SCRIPT_ANALYZER_SETTINGS; and, under READABLE_COMMAND_ROOTS or in a validation program, each command whose
    program the reader cannot read where the module's COMMANDS_ALLOWED does not say why.

    A start is read as its program reads its words, as started_checkers says, and PSScriptAnalyzer's command in any
    case, as PowerShell resolves it. The runner's SCRIPT_ANALYZER_SETTINGS is read in the case written, so the runner
    written with `-settings @{}` is refused, which fails closed.

    Stated limits, each a form no repository code writes: a checker a launcher starts, as `uvx ruff`, `pipx run mypy`,
    or `uv run ruff`, is not named; nor is a syntax check by a shell other than bash and sh, as `dash -n` or `zsh -n`,
    nor a `bash -n` inside the script a shell's -c runs. mypy's stub tools, `stubtest` and `stubgen`, are no check of
    the repository under its settings and are not named as programs; `-m mypy.stubtest` is read by its top package as
    mypy and refused, which fails closed.

    It holds an honest new caller, not code written to pass it: a name built at run time from pieces, such as
    "Invoke-Script" + "Analyzer", a `-c` script or a `-n` joined from strings, or `-m ruff` spread from a variable,
    is outside what it reads."""
    checked = list(_checker_files(root, files))
    if not checked:
        return [nothing_read("Python module", "checker command")]
    problems: list[str] = []
    for path, name in checked:
        try:
            reader = CommandReader(parse_python(path), REPOSITORY_RUNNERS)
        except UnreadablePython as error:
            problems.append(f"{name} {error}")
            continue
        problems += _checker_start_problems(reader, name)
        problems += _checker_import_problems(reader, name)
        problems += _checker_setting_problems(reader, name)
        problems += _script_analyzer_problems(reader, name)
        if is_validation_program(name) or any(posix_within(name, top) for top in READABLE_COMMAND_ROOTS):
            problems += _readable_command_problems(reader, name)
    return problems


def _readable_command_problems(reader: CommandReader, name: str) -> list[str]:
    """The reader's problems with the module, leaving out an alias it cannot resolve that no runner has the name of,
    such as importlib.import_module, which starts no command."""
    return [
        problem
        for problem in reader.problems(name)
        if not (alias := UNRESOLVED_ALIAS.search(problem))
        or alias.group(1).rpartition(".")[2] in reader.runner_attributes
    ]


def _checker_start_problems(reader: CommandReader, name: str) -> list[str]:
    problems: list[str] = []
    for call in reader.calls:
        scope = reader.scope_names.get(id(call), MODULE_SCOPE)
        for checker in sorted(started_checkers(reader, call)):
            if checker.startswith(UNREAD_BASH):
                problems.append(refused_bash_problem(f"{name}:{call.lineno}", checker, VALIDATION_DOC))
            elif (name, scope) not in CHECKER_RUNNERS[checker]:
                runners = " or ".join(f"{file}:{function}" for file, function in sorted(CHECKER_RUNNERS[checker]))
                problems.append(
                    f"{name}:{call.lineno} starts {checker} outside its runner; call {runners}, which keeps settings "
                    f"outside the repository from turning its findings off; see {VALIDATION_DOC}"
                )
    return problems


def _imported_modules(node: ast.AST) -> list[str]:
    """The modules an import statement, importlib.import_module, or __import__ given a literal name imports."""
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom):
        return [node.module] if node.level == 0 and node.module else []
    module = loaded_module(node) if isinstance(node, ast.Call) else None
    return [] if module is None else [module]


def _called_name(call: ast.Call) -> str:
    function = call.func
    return (
        function.attr if isinstance(function, ast.Attribute) else function.id if isinstance(function, ast.Name) else ""
    )


def _checker_import_problems(reader: CommandReader, name: str) -> list[str]:
    problems: list[str] = []
    for node in ast.walk(reader.tree):
        packages = sorted({module.split(".")[0] for module in _imported_modules(node)} & CHECKER_PACKAGES)
        if packages and (name, reader.scope_names.get(id(node), MODULE_SCOPE)) not in CHECKER_IMPORTS:
            problems += [
                f"{name}:{getattr(node, 'lineno', 0)} imports {package}, which would run it in this process past its "
                "runner and the settings it keeps out; start it through its runner"
                for package in packages
            ]
    return problems


def _checker_setting_problems(reader: CommandReader, name: str) -> list[str]:
    problems: list[str] = []
    for node in ast.walk(reader.tree):
        word = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else None
        if word not in CHECKER_SETTINGS:
            continue
        checker, home = CHECKER_SETTINGS[word]
        scope = reader.scope_names.get(id(node), MODULE_SCOPE)
        if (name, scope) in CHECKER_RUNNERS[checker] or (name == home and scope == word):
            continue
        problems.append(f"{name}:{getattr(node, 'lineno', 0)} names {word} outside the {checker} runner; call it")
    return problems


def _script_analyzer_problems(reader: CommandReader, name: str) -> list[str]:
    problems: list[str] = []
    texts: list[str] = []
    for node in ast.walk(reader.tree):
        text = node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""
        # A string that is the command's name alone names it, as this policy does, and runs nothing.
        # PowerShell resolves a command's name in any case, so the name is read case-folded.
        folded = text.casefold()
        if SCRIPT_ANALYZER_COMMAND.casefold() not in folded or folded == SCRIPT_ANALYZER_COMMAND.casefold():
            continue
        if (name, reader.scope_names.get(id(node), MODULE_SCOPE)) == SCRIPT_ANALYZER_RUNNER:
            texts.append(text)
        else:
            runner = ":".join(SCRIPT_ANALYZER_RUNNER)
            problems.append(f"{name}:{getattr(node, 'lineno', 0)} runs PSScriptAnalyzer outside {runner}; run it there")
    if texts and SCRIPT_ANALYZER_SETTINGS not in "".join(texts):
        problems.append(
            f"{name}: {SCRIPT_ANALYZER_RUNNER[1]} runs PSScriptAnalyzer without {SCRIPT_ANALYZER_SETTINGS}, so a "
            "settings file beside a target or in the working folder is read"
        )
    return problems


class SkillScriptsPolicies(unittest.TestCase):
    def test_skill_scripts_follow_the_script_results_contract(self) -> None:
        # An agent that learned one script's results can read every other's.
        self.assertEqual([], script_contract_problems(REPOSITORY_ROOT))

    def test_skill_scripts_print_each_line_through_a_choke_point(self) -> None:
        # A value holding a line break printed a second line an agent read as a fact of its own.
        self.assertEqual([], print_choke_point_problems(REPOSITORY_ROOT))

    def test_skill_scripts_name_the_folder_of_each_temporary_folder_or_file(self) -> None:
        # A run folder left to TMPDIR lay below folders another account could rename, which swapped its prompts.
        self.assertEqual([], temporary_folder_problems(REPOSITORY_ROOT))

    def test_no_shipped_function_is_named_so_codeql_reads_its_result_as_a_secret(self) -> None:
        self.assertEqual([], secret_named_function_problems(REPOSITORY_ROOT))

    def test_skills_run_only_standard_or_declared_commands(self) -> None:
        from deployer import tools

        self.assertEqual(
            [], skill_command_problems(REPOSITORY_ROOT, set(tools.SKILL_TOOLS), set(tools.STANDARD_COMMANDS))
        )

    def test_each_checker_starts_only_from_its_runner_and_every_repository_command_is_read(self) -> None:
        self.assertEqual([], checker_command_problems(REPOSITORY_ROOT, repository_files(REPOSITORY_ROOT)))

    def test_skills_declare_a_tool_optional_for_every_skill_as_optional(self) -> None:
        from deployer import tools

        always_optional = {name for name, tool in tools.SKILL_TOOLS.items() if tool.optional}
        self.assertEqual([], optional_tool_placement_problems(REPOSITORY_ROOT, always_optional))

    def test_skill_scripts_parse_gh_json_instead_of_filtering_it(self) -> None:
        self.assertEqual([], gh_filter_problems(REPOSITORY_ROOT))

    def test_skill_scripts_run_git_and_gh_through_skill_core(self) -> None:
        self.assertEqual([], client_command_problems(REPOSITORY_ROOT))

    def test_entry_points_set_up_the_console_through_skill_core(self) -> None:
        self.assertEqual([], console_setup_problems(REPOSITORY_ROOT))
