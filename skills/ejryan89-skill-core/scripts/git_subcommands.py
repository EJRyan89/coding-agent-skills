"""The one reader of the git subcommands a skill's Bash and PowerShell scripts run.

A skill's runtime support is held to the git subcommands its scripts run, since one that reaches a remote needs network
access. Repository validation's runtime-support policy and audit-skill's runtime-support reader both read a script's
git subcommands here, so the two derive the same needs: a Bash script by `bash_git_subcommands`, and a PowerShell
script by `powershell_git_subcommands` over the commands PowerShell's own parser lists for it, as
powershell_commands's COMMANDS_RUN reads them. A Python script's git calls are runtime_support's
`python_git_subcommands`.

A Bash script is read through bash_syntax, the repository's one Bash grammar, which Bash's own syntax check holds: a
command is read wherever Bash starts one, in a substitution, a case item, and a function's body too, and a comment and a
here-document's body run nothing, but the command substitutions of an unquoted body run. A script the grammar cannot
read raises its BashSyntaxError, for its caller to fail. A command is read past its leading assignments, each wrapper of
command_wrappers' catalogue, and find's actions, to a git command's own words, and into the script eval, a shell's -c, a
trap's action, or a pwsh or Windows PowerShell start-up runs. A program is the one its word's file name names, so git
named by a path or with .exe is git, in Bash as written and in PowerShell in any case. The script a start-up runs is
PowerShell, which the caller's PowerShellReader lists the commands of, so validation reads it through its toolchain and
a skill's script through powershell_commands.read.

A command whose program only running names, as `"$git" push`, `"$@"`, or the script `eval "$(ssh-agent -s)"` runs,
may be git running any subcommand, and so may a script eval, a shell's -c, a trap's action, or a start-up runs that a
part only running settles holds: each reads as UNREAD_WORD, which reaches a remote. A dashed program, `git-<name>`, is
read as git runs it, `git <name>` with none of git's own options. A Bash parameter keeps its text where it gives git
a word, as `git "$sub"` reads the subcommand `$sub`, which may be any; where it gives the script a start-up runs, as
`pwsh -Command "$cmd"`, its text is not the script Bash hands the start-up, so that script may run any subcommand too,
while `pwsh -Command '$cmd'` runs the PowerShell `$cmd`, which runs nothing.

A stated limit: PowerShell's `--%` before a native program's words is read as a literal word, so `env --% git push`
names no git call. A shell named by a variable, as `"$BASH"`, is a program only running names, so `exec "$BASH"
<script>` and `"$BASH" -c 'git push'` each read as a git that may run any subcommand, which refuses more than it must.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from pathlib import PureWindowsPath

import bash_syntax
import command_wrappers
import git_client
from command_wrappers import UNREAD_PART as UNREAD_PART  # re-exported: every reader of a script's words names it here
from command_wrappers import bash_program
from executable_locator import program_name
from powershell_commands import UNREAD_WORD
from powershell_startup import POWERSHELL_PROGRAMS, UnknownWord, startup_command

PLATFORM_ALLOWED = {
    "pathlib.PureWindowsPath": "a PowerShell command's first word names its program as PowerShell reads a path on "
    "Windows, where a backslash separates names as a forward slash does, so the program is read by Windows' path rules "
    "on every platform the script is read on",
}

# The prefix of the dashed program git installs for each of its commands, as git-fetch, which git runs `git fetch` as.
DASHED_GIT = "git-"

# The words of each external command a PowerShell script runs, its program's name first, as
# powershell_commands.command_words gives them.
PowerShellReader = Callable[[str], Sequence[Sequence[str]]]


def bash_git_subcommands(text: str, read_powershell: PowerShellReader) -> set[str]:
    """The subcommand of each git command a Bash script runs, read through bash_syntax, the grammar Bash's own syntax
    check holds: one wherever Bash starts a command, a substitution's, a case item's, and a function body's included,
    one a wrapper, find's actions, eval, a shell's -c script, a trap's action, as command_wrappers.trap_action reads it,
    or a PowerShell start-up runs, and one a substitution in an unquoted here-document's body runs. A comment, and a
    here-document's body, are read as Bash reads them, so neither runs a command, and a line ends at LF alone.

    A script the grammar cannot read raises its BashSyntaxError, and so does the script eval, a shell's -c, or a trap's
    action runs: Bash runs the lines before a syntax error, so a reader that guessed at such a script could miss a git
    command it runs. A part of a word only running settles, such as a substitution, is UNREAD_PART where it stands: one
    word in the script eval, a shell's -c, or a trap's action runs, so `eval "git push $(x)"` reads push and `eval
    "$(ssh-agent -s)"`, whose program only running names, may run any, and a git subcommand holding it is UNREAD_WORD,
    one that may be any. So is a
    word Bash makes other words of, a glob or a brace expansion, as in `git {push,x}` or `git pu?h`, and a command
    whose program's word is one (command_git_subcommands) is UNREAD_WORD itself. An ANSI-C
    `$'...'` string holding an escape is such a part, so `bash -c $'git push\\n'` reads UNREAD_WORD.

    Beyond what it reads: a here-document a shell reads as its script, as in `bash <<EOF`, `bash -s <<'EOF'`, or
    `source /dev/stdin <<EOF`, is data, so a git command in its body goes unread; and a brace word that eval, a
    shell's -c, a trap, or env -S runs, whose first alternative holds the program and a space, as
    `eval {'git push',x}`, reads its script's first program as the literal `{git`. No script here writes either."""
    return {
        found
        for command in bash_syntax.simple_commands(text)
        for found in command_git_subcommands(command, read_powershell)
    }


def command_git_subcommands(command: bash_syntax.Simple, read_powershell: PowerShellReader) -> set[str]:
    """The git subcommands one simple command runs, as program_git_subcommands reads its words, each part only running
    settles UNREAD_PART; a command whose program's word is a glob or a brace expansion, which Bash makes other words
    of (bash_syntax.expands_to_words), as `{git,x} push`, may be git running any subcommand, so it is UNREAD_WORD.

    A parameter keeps its text, which a reader names as the subcommand it gives git, as `$sub` in `git "$sub"`. That
    text is not the script Bash hands a PowerShell start-up, as in `pwsh -Command "$cmd"`, whose PowerShell `$cmd` runs
    nothing, so a command that holds a parameter and runs no subcommand that may be any is read again with each
    parameter UNREAD_PART (parameters_unread), and is UNREAD_WORD too where that reading is: one a parameter's value
    may make run any subcommand."""
    program = bash_syntax.program_word(command)
    if program is not None and bash_syntax.expands_to_words(program):
        return {UNREAD_WORD}
    found = program_git_subcommands(bash_syntax.command_words(command, UNREAD_PART), read_powershell)
    unread = parameters_unread(command)
    if unread == command or any(may_be_any(subcommand) for subcommand in found):
        return found
    return found | (
        {UNREAD_WORD} & program_git_subcommands(bash_syntax.command_words(unread, UNREAD_PART), read_powershell)
    )


def parameters_unread(command: bash_syntax.Simple) -> bash_syntax.Simple:
    """A simple command with each parameter in its words, `$NAME`, a special parameter such as `$1` or `$@`, or a `${ }`
    expansion, a part only running settles, UNREAD_PART, as a substitution is."""
    return replace(
        command,
        words=[
            replace(
                word,
                parts=tuple(bash_syntax.Part("text", UNREAD_PART) if parameter(part) else part for part in word.parts),
            )
            for word in command.words
        ],
    )


def parameter(part: bash_syntax.Part) -> bool:
    """Whether a word's part is a parameter, `$NAME`, or a dynamic part Bash expands from a `$`, such as `$1`, `$@`, or
    `${NAME}`."""
    return part.kind == "parameter" or (part.kind == "dynamic" and part.text.startswith("$"))


def may_be_any(subcommand: str) -> bool:
    """Whether a git subcommand a reading found may be any: UNREAD_WORD, or one no literal names, as `$sub`."""
    return subcommand == UNREAD_WORD or names_no_program(subcommand)


def powershell_git_subcommands(commands: Iterable[Sequence[str]], read_powershell: PowerShellReader) -> set[str]:
    """The subcommand of each git command a PowerShell script runs, given the words of each external command it runs:
    git's own, and one a wrapper, find's actions, a shell's -c script, or a PowerShell start-up runs. A word that is
    no literal is the parser's UNREAD_WORD, so a subcommand no literal names is read as that word, and a command whose
    program is UNREAD_WORD, one only running names, may be git running any subcommand, so it is read as UNREAD_WORD
    too. PowerShell finds
    the program a command names in any case and by a path with either slash, so `Git`, `GIT.EXE`, and
    `C:/Program Files/Git/cmd/git` run git; a Bash script's program is matched as written."""
    return {
        subcommand
        for words in commands
        if words
        for subcommand in (
            {UNREAD_WORD}
            if words[0] == UNREAD_WORD
            else program_git_subcommands(
                [bash_word(word) for word in [powershell_program(words[0]), *words[1:]]], read_powershell
            )
        )
    }


def bash_word(word: str) -> str:
    """A PowerShell command's word in the form a Bash command's word takes, so program_git_subcommands reads the two
    alike: the parser's UNREAD_WORD, a word no literal holds, as UNREAD_PART, one word only running settles, which
    the script eval or a shell's -c runs keeps one word; any other word unchanged."""
    return UNREAD_PART if word == UNREAD_WORD else word


def powershell_program(word: str) -> str:
    """The program a PowerShell command's first word names, as PowerShell finds it: its file name without .exe in any
    case, folded; UNREAD_WORD unchanged."""
    return word if word == UNREAD_WORD else program_name(PureWindowsPath(word).name).casefold()


def program_git_subcommands(words: list[str], read_powershell: PowerShellReader) -> set[str]:
    """The git subcommand a simple command runs, given its words from its program's name, each part only running
    settles as UNREAD_PART, a PowerShell command's as bash_word renders it: git's own, or one each wrapper of
    command_wrappers' catalogue, find's actions, eval, a shell's -c script, a trap's action, which Bash runs as eval
    runs its script, or a PowerShell start-up's script runs. A dashed program, `git-<name>` by its file name, is git
    running <name>, with none of git's own options, as git runs it. A command whose program command_wrappers.unwrapped
    cannot read, UNREAD_PROGRAM, as `timeout --sig TERM 5 git push` or `source lib.sh`, and a program no literal names
    (names_no_program), the command's own as `"$tool" push` or `"$@"`, or one a wrapper or find's action runs, as
    `env "$tool" push`, may be git running any subcommand, so each is UNREAD_WORD; so is a -c script or a trap action
    that is UNREAD_PART alone, a command whose program only running names."""
    while words:
        head, rest = words[0], words[1:]
        name = bash_program(head)
        if name == "git":
            subcommand = git_client.subcommand(rest)
            return {UNREAD_WORD if subcommand and UNREAD_PART in subcommand else subcommand} if subcommand else set()
        if name.startswith(DASHED_GIT) and name != DASHED_GIT:
            # git runs its dashed program as `git <name>`, with none of git's own options before the name.
            subcommand = name.removeprefix(DASHED_GIT)
            return {UNREAD_WORD if UNREAD_PART in subcommand else subcommand}
        if names_no_program(name):
            # A program only running names, as `"$git" push` or the script `eval "$x"` runs, may be git.
            return {UNREAD_WORD}
        if head == "eval":
            # Each UNREAD_PART stands in eval's script as one word, never as script text of its own.
            return bash_git_subcommands(" ".join(rest), read_powershell)
        if head == "trap":
            # Bash runs the action as eval runs its script when the condition fires.
            action = command_wrappers.trap_action(rest)
            return set() if action is None else bash_git_subcommands(action, read_powershell)
        if name in command_wrappers.SCRIPT_SHELLS:
            index = command_wrappers.shell_script_index(rest)
            if index is None:
                return set()
            # A script only running settles is read as eval's is, so `bash -c "$script"` may run git.
            return bash_git_subcommands(rest[index], read_powershell)
        program = program_name(PureWindowsPath(head).name).casefold()
        if program in POWERSHELL_PROGRAMS:
            return startup_git_subcommands(program, rest, read_powershell)
        if name == "find":
            return {
                found
                for action in command_wrappers.find_actions(rest)
                for found in (
                    {UNREAD_WORD} if names_no_program(action[0]) else program_git_subcommands(action, read_powershell)
                )
            }
        words = command_wrappers.unwrapped([name, *rest])
        # A program command_wrappers cannot read, or one a wrapper runs that no literal names, may be git running any
        # subcommand.
        if words and (words[0].startswith(command_wrappers.UNREAD_PROGRAM) or names_no_program(words[0])):
            return {UNREAD_WORD}
    return set()


def names_no_program(word: str) -> bool:
    """Whether a program's word, as program_git_subcommands is given it, is no literal: it holds a parameter's `$`, a
    backquote, or UNREAD_PART, a part only running settles, as validation's command policy reads a wrapper's
    program."""
    return "$" in word or "`" in word or UNREAD_PART in word


def startup_git_subcommands(program: str, words: list[str], read_powershell: PowerShellReader) -> set[str]:
    """The git subcommands the script a pwsh or Windows PowerShell start-up runs, given its words after the program,
    as powershell_startup reads its parameters: none for a start-up that runs no script, an -EncodedCommand, or a
    script read from standard input; UNREAD_WORD, a subcommand that may be any, for a script a word holding a part
    only running settles, UNREAD_PART, holds or may name."""
    known = [None if UNREAD_PART in word else word for word in words]
    command = startup_command(known, positional_command=program == "powershell", positional_file=program == "pwsh")
    if isinstance(command, UnknownWord):
        # A word only running settles may name the script a start-up runs.
        return {UNREAD_WORD}
    if command is None or command.encoded:
        return set()
    script = known[command.start : command.start + 1 if command.with_arguments else len(known)]
    texts = [word for word in script if word is not None]
    if len(texts) < len(script):
        # A script a word only running settles holds may run git.
        return {UNREAD_WORD}
    if not texts or texts == ["-"]:
        return set()
    return powershell_git_subcommands(read_powershell(" ".join(texts)), read_powershell)
