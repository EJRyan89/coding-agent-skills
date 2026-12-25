"""Regression tests for the one reading of the commands that run a command a later word names."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from command_wrappers import (
    COMMAND_WRAPPERS,
    FIND_COMMANDS,
    UNREAD_PART,
    UNREAD_PROGRAM,
    bash_program,
    find_actions,
    shell_script_index,
    split_line,
    trap_action,
    unwrapped,
    wrapper_name,
)
from option_reader import option_table
from powershell_commands import UNREAD_WORD


def test_the_catalogue_names_each_wrapper_and_find_s_actions() -> None:
    assert set(COMMAND_WRAPPERS) == {
        "command",
        "builtin",
        "exec",
        "nohup",
        "time",
        "nice",
        "env",
        "timeout",
        "stdbuf",
        "xargs",
        "sudo",
        "doas",
        "setsid",
        "ionice",
        "chrt",
        "taskset",
        "chroot",
        "unbuffer",
        "chronic",
        "strace",
        "ltrace",
    }
    assert {"-exec", "-execdir", "-ok", "-okdir"} == FIND_COMMANDS


@pytest.mark.parametrize(
    ("words", "program"),
    [
        (["xargs", "git", "push"], ["git", "push"]),
        (["xargs", "-0n", "1", "git", "push"], ["git", "push"]),
        (["env", "-i", "A=1", "-u", "B", "git"], ["git"]),
        (["env", "-S", "git push", "x"], ["git", "push", "x"]),
        (["env", "--split-string=-u B git push"], ["git", "push"]),
        # Its value attached, --unset places the program alike on macOS's env, where it is -u with nset=B attached.
        (["env", "--unset=B", "--null", "git"], ["git"]),
        # The Rust coreutils' env sets variables from the file -f or --file names, and runs the program after it.
        (["env", "-f", "vars", "git", "status"], ["git", "status"]),
        (["env", "--file=vars", "git", "status"], ["git", "status"]),
        (["env", "--file", "vars", "git", "status"], ["git", "status"]),
        (["env", "-ifvars", "git"], ["git"]),
        # GNU's env, from coreutils 9.12, sets variables from the file --env0-from names, and runs the program after it.
        (["env", "--env0-from", "vars", "git", "status"], ["git", "status"]),
        (["env", "--env0-from=vars", "-i", "git"], ["git"]),
        # Their -h and -V run nothing, so the word after them is read as a program that never runs.
        (["nice", "-h", "git"], ["git"]),
        (["timeout", "-V", "5", "git"], ["git"]),
        (["timeout", "--signal", "TERM", "5", "git"], ["git"]),
        # macOS's timeout, FreeBSD's, takes each value attached or as the next word, and its letters bundled, as GNU's.
        (["timeout", "-k1", "-sTERM", "5", "git"], ["git"]),
        (["timeout", "-k", "1", "-s", "TERM", "5", "git"], ["git"]),
        (["timeout", "--kill-after=1", "--signal=TERM", "5", "git"], ["git"]),
        (["timeout", "--kill-after", "1", "--foreground", "5", "git"], ["git"]),
        (["timeout", "-fpv", "--preserve-status", "--verbose", "5", "git"], ["git"]),
        (["timeout", "-fk", "1", "5", "git"], ["git"]),
        (["timeout", "--", "5", "git"], ["git"]),
        (["nice", "-5", "git"], ["git"]),
        (["nice", "-n", "5", "git"], ["git"]),
        (["stdbuf", "-o", "L", "git"], ["git"]),
        (["exec", "-a", "name", "git"], ["git"]),
        (["command", "-p", "git"], ["git"]),
        (["builtin", "git"], ["git"]),
        (["nohup", "git"], ["git"]),
        (["time", "-p", "git"], ["git"]),
        (["command", "-v", "git"], []),
        (["command", "-pv", "git"], []),
        (["command", "-pV", "git"], []),
        (["command", "--", "git", "-v"], ["git", "-v"]),
        (["command", "git", "push", "-v"], ["git", "push", "-v"]),
        (["command", "-p", "git", "push", "-V"], ["git", "push", "-V"]),
        (["env"], []),
        (["git", "push"], []),
        (["sudo", "git", "push"], ["git", "push"]),
        (["sudo", "-u", "me", "-E", "A=1", "git"], ["git"]),
        (["sudo", "--user=me", "-h", "git"], ["git"]),
        (["sudo", "-hhost", "--preserve-env", "git"], ["git"]),
        (["sudo", "-a", "type", "--auth-type", "type", "git"], ["git"]),
        (["doas", "-u", "me", "-n", "git"], ["git"]),
        (["setsid", "-fw", "git"], ["git"]),
        (["ionice", "-c", "2", "-n7", "--ignore", "git"], ["git"]),
        (["chrt", "-f", "--sched-runtime", "5", "10", "git"], ["git"]),
        (["chrt", "-T", "5", "-o", "0", "git"], ["git"]),
        (["taskset", "-c", "0-3", "git"], ["git"]),
        (["taskset", "0x1", "git"], ["git"]),
        (["chroot", "--userspec", "me", "/root", "git"], ["git"]),
        (["unbuffer", "-p", "git"], ["git"]),
        (["chronic", "-ev", "git"], ["git"]),
        (["strace", "-f", "-o", "log", "-e", "trace=all", "-s", "80", "git"], ["git"]),
        (["strace", "--output=log", "--quiet", "git"], ["git"]),
        (["ltrace", "-f", "-o", "log", "-l", "lib", "git"], ["git"]),
        # A wrapper is read by its file name, as Bash finds it, so a path or .exe runs the same wrapper.
        (["/usr/bin/env", "A=1", "git", "push"], ["git", "push"]),
        (["/usr/bin/sudo", "-u", "me", "git"], ["git"]),
        (["env.exe", "-i", "git"], ["git"]),
        (["/opt/homebrew/bin/gtimeout", "5", "git"], ["git"]),
        (["/usr/bin/command", "-v", "git"], []),
        (["/usr/bin/jobs", "-x", "git", "status"], ["git", "status"]),
    ],
)
def test_unwrapped_reads_past_a_wrapper_to_the_command_it_runs(words: list[str], program: list[str]) -> None:
    assert unwrapped(words) == program


# Bash asks the folders of PATH for a program, and macOS's and Windows' ignore case, so a program's name is read in any
# case on every machine. It looks a builtin up in its own table, as written, so a word that is a builtin's name in
# another case is no builtin, and one no platform ships as a program stays as written.
@pytest.mark.parametrize(
    ("word", "program"),
    [
        ("git", "git"),
        ("Git", "git"),
        ("/usr/bin/GIT", "git"),
        ("Git.EXE", "git"),
        ("/opt/homebrew/bin/Gtimeout", "gtimeout"),
        ("Command", "command"),
        ("Echo", "echo"),
        ("eval", "eval"),
        ("Eval", "Eval"),
        ("Trap", "Trap"),
        ("Exec", "Exec"),
        ("EXIT", "EXIT"),
        ("Source", "Source"),
        ("Builtin", "Builtin"),
    ],
)
def test_bash_program_folds_a_program_s_name_and_keeps_a_builtin_s_as_written(word: str, program: str) -> None:
    assert bash_program(word) == program


@pytest.mark.parametrize(
    ("words", "unread"),
    [
        (["timeout", "--sig", "TERM", "5", "git"], "timeout --sig"),
        # macOS's timeout abbreviates a long name too, so --kill and --pres stay unread.
        (["timeout", "--kill", "1", "5", "git"], "timeout --kill"),
        (["timeout", "--pres", "5", "git"], "timeout --pres"),
        # Its --foreground takes no value and refuses one, running nothing.
        (["timeout", "--foreground=x", "5", "git"], "timeout --foreground=x"),
        (["xargs", "--max-a", "1", "git"], "xargs --max-a"),
        (["env", "-W", "git"], "env -W"),
        # macOS's env reads --unset as `-` and -u with nset attached, and git as its program.
        (["env", "--unset", "git", "push"], "env --unset"),
        (["env", "-i", "--unset", "x", "git"], "env --unset"),
        (["sudo", "--us", "me", "git"], "sudo --us"),
        (["doas", "--user", "me", "git"], "doas --user"),
        (["chronic", "-x", "git"], "chronic -x"),
        # A wrapper by its path is named as written.
        (["/usr/bin/timeout", "--sig", "TERM", "5", "git"], "/usr/bin/timeout --sig"),
        (["/usr/bin/fc", "-s"], "/usr/bin/fc runs commands again from the history"),
        (["/usr/bin/jobs", "-q", "git", "status"], "/usr/bin/jobs -q"),
        (["jobs", "-q", "git", "status"], "jobs -q"),
        (["/usr/bin/env", "-S", "-W git"], "/usr/bin/env -W"),
        (["genv", "-S", "-W git"], "genv -W"),
    ],
)
def test_an_option_the_table_does_not_settle_leaves_the_program_unread(words: list[str], unread: str) -> None:
    assert unwrapped(words) == [f"{UNREAD_PROGRAM}{unread}"]


SYSTEM = "awk may start a program through system()"
PIPE = "awk may start a program through a pipe"
UNSETTLED = "awk may start a program in text whose reading is in doubt"


@pytest.mark.parametrize(
    ("words", "unread"),
    [
        (["tar", "--use-compress-program=git push", "-cf", "a", "b"], "tar --use-compress-program"),
        (["tar", "--use-compress-program", "git push", "-cf", "a", "b"], "tar --use-compress-program"),
        (["tar", "-xf", "a", "--use-comp=zstd"], "tar --use-comp"),
        (["tar", "-I", "zstd", "-cf", "a", "b"], "tar -I"),
        (["tar", "-Izstd", "-cf", "a", "b"], "tar -I"),
        (["tar", "-cIf", "zstd", "a", "b"], "tar -I"),
        # The old spelling, a first word of letters with no dash, whose values are the words after it.
        (["tar", "cfI", "a", "zstd", "b"], "tar I"),
        (["tar", "-xf", "a", "--to-command=git push"], "tar --to-command"),
        (["tar", "-xf", "a", "--checkpoint=1", "--checkpoint-action=exec=git push"], "tar --checkpoint-action"),
        (["tar", "-xf", "a", "--info-script=x"], "tar --info-script"),
        (["tar", "-xf", "a", "--new-volume-script=x"], "tar --new-volume-script"),
        (["tar", "-xMF", "x"], "tar -F"),
        (["tar", "-xf", "h:a", "--rsh-command=x"], "tar --rsh-command"),
        (["tar", "-xf", "h:a", "--rmt-command=x"], "tar --rmt-command"),
        # bsdtar's -W, whose value is a long option without its dashes.
        (["tar", "-W", "use-compress-program=x", "-xf", "a"], "tar --use-compress-program"),
        (["bsdtar", "-xWuse-comp=x", "-f", "a"], "bsdtar --use-comp"),
        (["tar", "-xWF", "x"], "tar -F"),
        # bsdtar's -L and -H take no value, so the letters after either are read.
        (["tar", "-cLWuse-compress-program=x", "-f", "a", "b"], "tar --use-compress-program"),
        (["tar", "-cHWuse-compress-program=x", "-f", "a", "b"], "tar --use-compress-program"),
        (["sort", "-S", "1", "--compress-program=git push"], "sort --compress-program"),
        (["sort", "f", "--comp", "x"], "sort --comp"),
        (["awk", 'BEGIN{system("git push")}'], SYSTEM),
        (["awk", "-F", ":", "-vx=1", "--", 'BEGIN { system ("git push") }'], SYSTEM),
        (["awk", '{ print | "git push" }'], PIPE),
        (["awk", '"git fetch" | getline x'], PIPE),
        (["awk", 'BEGIN { "git fetch" |& getline }'], PIPE),
        (["awk", 'BEGIN { f = "system"; @f("git push") }'], "awk may start a program through gawk's @"),
        # A quote in a regular expression opens no string, and one in a string or a comment none either, so none hides
        # the call after it.
        (["awk", '/"/ { system("git push") } /"/'], SYSTEM),
        (["awk", '{ sub(/["]/, ""); system("git push " "") }'], SYSTEM),
        (["awk", '# a "\n{ system("git push") } # "'], SYSTEM),
        (["awk", '{ x = "\\\\"; system("git push"); y = "" }'], SYSTEM),
        # A division is none either, and a line a backslash continues is one line.
        (["awk", '{ x = $1 / 2; print | "git push"; y = 1 / 2 }'], PIPE),
        (["awk", '{ x = $1 \\\n / 2; print | "git push"; y = 1 / 2 }'], PIPE),
        # So is one after a subscript, a string, or a name that opens with an underscore.
        (["awk", '{ x = a[1] / 2; print | "git push"; y = 1 / 2 }'], PIPE),
        (["awk", '{ x = "4" / 2; print | "git push"; y = 1 / 2 }'], PIPE),
        (["awk", '{ x = _n / 2; print | "git push"; y = 1 / 2 }'], PIPE),
        # Where a slash may open a regular expression or divide, or text opens and does not close, nothing is settled.
        (["awk", '{ x++ / 2; print "|"; y = 1 / 2 }'], UNSETTLED),
        (["awk", '{ if (x) /"/ ; system("git push") }'], UNSETTLED),
        (["awk", '/[/]/ { print "|" }'], UNSETTLED),
        (["awk", '{ print "| }'], UNSETTLED),
        (["awk", f"{{ print {UNREAD_PART} }}"], "awk runs a program only running settles"),
        # A PowerShell command's word no literal holds, as powershell_commands writes it.
        (["awk", UNREAD_WORD], "awk runs a program only running settles"),
        # The program -f names is a file no reader reads, and an option but -F and -v is one of a build's own.
        (["awk", "-f", "run.awk", "f"], "awk -f"),
        (["awk", "--file=run.awk"], "awk --file"),
        (["awk", "-F:", "-e", "x"], "awk -e"),
        (["/usr/bin/tar", "-I", "zstd"], "/usr/bin/tar -I"),
        (["gtar", "-I", "zstd"], "gtar -I"),
        (["bsdtar", "--use-compress-program", "x"], "bsdtar --use-compress-program"),
        (["gsort", "--compress-program=x"], "gsort --compress-program"),
        (["gawk", 'BEGIN{system("x")}'], "gawk may start a program through system()"),
        (["mawk", 'BEGIN{system("x")}'], "mawk may start a program through system()"),
        (["nawk", 'BEGIN{system("x")}'], "nawk may start a program through system()"),
    ],
)
def test_a_use_of_tar_sort_or_awk_that_may_start_a_program_leaves_it_unread(words: list[str], unread: str) -> None:
    assert unwrapped(words) == [f"{UNREAD_PROGRAM}{unread}"]


@pytest.mark.parametrize(
    "words",
    [
        ["tar"],
        ["tar", "-x", "-f", "-", "-C", "folder"],
        ["tar", "-czf", "I.tgz", "-CFolder", "Images"],
        ["tar", "-cfI", "Images"],
        ["tar", "xzf", "I.tgz"],
        ["tar", "--extract", "--to-stdout", "--checkpoint=9", "--file=a"],
        ["tar", "-cf", "a", "--", "-I", "--to-command"],
        # GNU tar's -W takes no value.
        ["tar", "-cf", "a", "b", "-W"],
        ["sort"],
        ["sort", "-u", "--check", "f"],
        ["sort", "--", "--compress-program"],
        ["awk"],
        ["awk", "-F"],
        ["awk", "--"],
        # A lone - ends awk's options and is its program.
        ["awk", "-", "-f", "f"],
        ["awk", "-F", "\\t", '$2 != "deploy.py"'],
        ["awk", "-F|", "-v", "x=1", '$1 ~ /a|b/ || $2 { print "x|y" } # a | b'],
        ["awk", 'BEGIN { for (n in ENVIRON) if (n ~ /^GIT_(TRACE|DIR)[|"]/) print n }'],
        ["awk", "{ print $1 / 2, systems }", "a|b", "-f"],
        # A slash whose reading is in doubt matters only in a program that holds what may start another.
        ["awk", "{ if (x || (a + b) / 2) print }"],
        ["awk", 'function f(x) { return /a|b/ }\n/c|d/ && !/e|f/ { print "system(" }'],
    ],
)
def test_a_use_of_tar_sort_or_awk_that_starts_no_program_runs_nothing_more(words: list[str]) -> None:
    assert unwrapped(words) == []


def test_an_awk_program_built_to_make_the_reading_retry_costs_one_pass() -> None:
    # Each bracket reads two ways, and the line ends before the regular expression closes, so a pattern that retried
    # would not finish.
    assert unwrapped(["awk", "/" + "[^a]" * 5000 + "\n|"]) == [f"{UNREAD_PROGRAM}{UNSETTLED}"]


# A wrapper a package manager installs under a g or u prefix, as Homebrew installs GNU's coreutils and findutils and the
# Rust coreutils, is read as the wrapper it builds, its options and env's split line included.
@pytest.mark.parametrize(
    ("words", "program"),
    [
        (["gtimeout", "5", "git", "push"], ["git", "push"]),
        (["utimeout", "--signal", "TERM", "5", "git", "push"], ["git", "push"]),
        (["genv", "GIT_DIR=x", "git", "status"], ["git", "status"]),
        (["uenv", "-i", "A=1", "git", "status"], ["git", "status"]),
        (["genv", "-S", "git push", "x"], ["git", "push", "x"]),
        (["gnice", "-n", "5", "git"], ["git"]),
        (["gnohup", "git"], ["git"]),
        (["gstdbuf", "-o", "L", "git"], ["git"]),
        (["gxargs", "-n", "1", "git", "push"], ["git", "push"]),
        (["gtime", "-p", "git"], ["git"]),
        (["ucommand", "-v", "git"], []),
    ],
)
def test_unwrapped_reads_a_wrapper_under_a_prefix_as_the_wrapper_it_builds(
    words: list[str], program: list[str]
) -> None:
    assert unwrapped(words) == program


def test_an_option_a_prefixed_wrapper_does_not_settle_is_named_by_the_wrapper_as_written() -> None:
    assert unwrapped(["gtimeout", "--sig", "TERM", "5", "git"]) == [f"{UNREAD_PROGRAM}gtimeout --sig"]


@pytest.mark.parametrize(
    ("program", "name"),
    [
        ("gtimeout", "timeout"),
        ("uenv", "env"),
        ("gxargs", "xargs"),
        ("timeout", "timeout"),
        # Only a g or u before a wrapper's whole name builds it.
        ("xtimeout", "xtimeout"),
        ("ggtimeout", "ggtimeout"),
        ("gtimeouts", "gtimeouts"),
        ("git", "git"),
        ("g", "g"),
        ("", ""),
    ],
)
def test_wrapper_name_reads_a_prefix_only_before_a_wrapper(program: str, name: str) -> None:
    assert wrapper_name(program) == name


def test_wrapper_name_reads_a_prefix_before_a_caller_s_own_catalogue() -> None:
    catalogue = {"run": option_table("u:")}
    assert wrapper_name("grun", catalogue) == "run"
    assert wrapper_name("gtimeout", catalogue) == "gtimeout"
    assert unwrapped(["urun", "-u", "me", "git"], catalogue) == ["git"]


def test_a_caller_s_own_catalogue_is_read_the_same_way() -> None:
    assert unwrapped(["run", "-u", "me", "git"], {"run": option_table("u:")}) == ["git"]
    assert unwrapped(["run", "git"]) == []


def test_a_split_line_shlex_cannot_split_stays_one_word() -> None:
    assert split_line("git 'push") == ["git 'push"]
    assert split_line("git 'a b'") == ["git", "a b"]


@pytest.mark.parametrize(
    ("words", "actions"),
    [
        ([".", "-exec", "git", "push", "{}", "+"], [["git", "push", "{}"]]),
        ([".", "-exec", "git", "push", ";"], [["git", "push"]]),
        ([".", "-execdir", "git", "push"], [["git", "push"]]),
        ([".", "-exec", "a", ";", "-ok", "b", "{}", "+"], [["a"], ["b", "{}"]]),
        ([".", "-exec", "+", "{}", "+"], [["+", "{}"]]),
        ([".", "-name", "x", "-exec"], []),
    ],
)
def test_find_s_actions_each_run_to_the_word_that_ends_it(words: list[str], actions: list[list[str]]) -> None:
    assert find_actions(words) == actions


@pytest.mark.parametrize(
    ("arguments", "index"),
    [
        (["-c", "git push"], 1),
        (["-lc", "git push"], 1),
        (["-e", "-c", "git push"], 2),
        (["-o", "pipefail", "-c", "git push"], 3),
        # Bash takes a value for each of -o and -O in one bundle, in order.
        (["-oO", "pipefail", "nullglob", "-c", "git push"], 4),
        (["-Ooc", "nullglob", "pipefail", "git push"], 3),
        (["--rcfile", "rc", "-c", "git push"], 3),
        (["-c", "--", "git push"], 2),
        (["script.sh"], None),
        (["-e"], None),
        (["-", "-c"], None),
        # Bash takes a lone `-` as `--`, so the next word is the script, and a lone `+` as an option word with no
        # letters, after which its options go on.
        (["-c", "-", "git push"], 2),
        (["-c", "+", "git push"], 2),
        (["+", "-c", "git push"], 2),
        (["-c", "+", "-O", "extglob", "git push"], 4),
        (["-c", "-", "-O", "extglob"], 2),
        # After `--` the next word is the script even where it opens with a dash: Bash runs `-x` as a command.
        (["-c", "--", "-x"], 2),
        (["+"], None),
    ],
)
def test_a_shell_s_c_script_is_found_as_the_shell_reads_its_options(arguments: list[str], index: int | None) -> None:
    assert shell_script_index(arguments) == index


# Each of these is checked against Bash: `bash -c "trap 'echo A' EXIT"` prints A, as `trap -- 'echo A' EXIT` and
# `trap 'echo A' 0` do; `trap -p 'echo A' EXIT` refuses the action as a signal; and after `trap 'echo A' EXIT`, each of
# `trap EXIT`, `trap - EXIT`, and `trap 0 INT` resets the exit trap, so nothing prints.
@pytest.mark.parametrize(
    ("arguments", "action"),
    [
        (["exit 130", "INT"], "exit 130"),
        (["--", "rm -f x", "EXIT", "INT"], "rm -f x"),
        (["echo A", "0"], "echo A"),
        (["", "INT"], ""),
        (["EXIT"], None),
        (["-", "EXIT"], None),
        (["0", "INT"], None),
        (["-p", "echo A", "EXIT"], None),
        (["-lp"], None),
        (["--", "EXIT"], None),
        ([], None),
    ],
)
def test_a_trap_s_action_is_its_first_operand_when_a_condition_follows(
    arguments: list[str], action: str | None
) -> None:
    assert trap_action(arguments) == action
