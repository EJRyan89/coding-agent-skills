"""Holds ejryan89-skill-core's COMMAND_WRAPPERS to each wrapper program's real option catalogue: command_wrappers.py
places a wrapper's program past every option its builds take, so each row must hold every option the GNU and Rust
coreutils builds list, each taking its value as they take it, and read a dash word as macOS's getopt-only build does.

The rows come from tests/fixtures/option-catalogues/option-catalogues.json, each program's options as its --help or its
getopt table lists them; for the programs the Rust coreutils (uutils) replace, as ubuntu-26.04 does, from
option-catalogues-uutils.json too; and for the wrappers macOS installs, Apple's builds of FreeBSD's, from
option-catalogues-bsd.json. Where installed, env, nice, nohup, stdbuf, timeout, and xargs are checked against the
options their programs list, using Git Bash on Windows and the system's programs elsewhere. The suite also checks
installed BSD builds of chroot and time on macOS. For GNU and uutils builds it reads --help and selects the catalogue
from --version. For BSD builds it checks the usage synopsis printed for an invalid option against the BSD catalogue.
Either output the suite reads no option in fails for a wrapper whose catalogue lists options, so no catalogue is held
to nothing.
Other wrappers and GNU and uutils builds of chroot and time are held to their checked-in catalogues alone.

The suite lives under tests/ rather than beside command_wrappers.py, since finding the system's Bash and naming its
platform go through deployer/platform_support.py, which ejryan89-skill-core never imports.
"""

from __future__ import annotations

import functools
import itertools
import json
import re
import sys
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import bash_agreement
import bash_syntax
import command_wrappers
import option_reader
from bash_agreement import PINNED_BUILTINS, PINNED_FROM_BASH
from command_wrappers import COMMAND_WRAPPERS, UNREAD_PART, UNREAD_PROGRAM, unwrapped

from deployer import platform_support

SKIP_ALLOWED = {
    "CatalogueTests.lists_every_option": "a program the system does not install has no --help to read",
}

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "option-catalogues"
CATALOGUES = FIXTURES / "option-catalogues.json"
# The Rust coreutils' builds of the wrappers they replace, catalogued beside the GNU builds, so each row is held to
# every option either takes.
RUST_CATALOGUES = FIXTURES / "option-catalogues-uutils.json"
# macOS's builds of the wrappers it installs, Apple's builds of FreeBSD's, catalogued from Apple's source.
BSD_CATALOGUES = FIXTURES / "option-catalogues-bsd.json"
# Each implementation a program's --version names in parentheses after its name, with its catalogue: GNU's prints
# `env (GNU coreutils) 8.32`, and the Rust coreutils' `env (uutils coreutils) 0.10.0`. A BSD build takes no --version.
IMPLEMENTATIONS = {"GNU": CATALOGUES, "uutils": RUST_CATALOGUES, "BSD": BSD_CATALOGUES}
VERSION_LINE = re.compile(r"(\S+) \((GNU|uutils) [a-z]+\) ")
# A getopt string's letters, each with whether it takes a value.
GETOPT_LETTER = re.compile(r"(.)(:?)")
# What FreeBSD's nice reads as a niceness: strtol's whole word, in base 10.
NICENESS = re.compile(r"\s*[+-]?[0-9]+")
HELP_OPTION = re.compile(r"^\s+(?:(-[A-Za-z0-9]),?\s*)?(?:(--[a-z][a-z0-9-]*)(\[=|=)?)?")
# The wrappers whose --help this suite reads where the system installs them.
CHECKED = ("env", "nice", "nohup", "stdbuf", "timeout", "xargs")
# The wrappers whose installed build this suite reads only where it is the one macOS installs: Apple's chroot and time,
# each held to its BSD catalogue. Their GNU builds, which Git Bash and Linux install, were catalogued from their own
# --help or getopt table and are held to the catalogue alone.
MACOS_CHECKED = ("chroot", "time")
# Each wrapper's --help and --version, and what it prints for -@, an option no implementation takes, which is where a
# BSD build prints its usage synopsis: its nice and nohup run --help as a program. A BSD build refuses each with a
# failing status, and what it printed is still read.
DISCOVER = r"""cd "$1" || exit 1
shift
for name in "$@"; do
  path=$(type -P "$name") || continue
  printf '%s\n' "$path" > "path.$name"
  "$path" --help < /dev/null > "help.$name" 2>&1 || :
  "$path" --version < /dev/null > "version.$name" 2>&1 || :
  "$path" -@ < /dev/null > "usage.$name" 2>&1 || :
done"""
# A usage synopsis's options: a bracket that opens on one option, or on options joined by |, each a long option, one
# letter, or several letters that take no value, and the value word that follows it, when it takes one. An option may
# name its own value word, as timeout's [-k time | --kill-after time] does, or share the last one, as env's
# [-L|-U user[/class]].
USAGE_ALTERNATIVE = r"--?[A-Za-z0-9][\w-]*(?:\s+[^\s\[\]|-][^\s\[\]|]*)?"
USAGE_OPTION = re.compile(rf"\[\s*({USAGE_ALTERNATIVE}(?:\s*\|\s*{USAGE_ALTERNATIVE})*)")
# A synopsis's placeholder for a value, capitals and a number, as sort's POS1.
PLACEHOLDER = re.compile(r"[A-Z]{2,}\d+")
WORKSPACE = tempfile.TemporaryDirectory(prefix="wrapper-catalogues.")
# The --help of GNU coreutils 9.12's env and timeout, the release option-catalogues.json was last read from, as each
# usage() in src/env.c and src/timeout.c prints it with no markup.
COREUTILS_9_12_HELP = {
    "env": """Usage: env [OPTION]... [-] [NAME=VALUE]... [COMMAND [ARG]...]
Set each NAME to VALUE in the environment and run COMMAND.

Mandatory arguments to long options are mandatory for short options too.
  -a, --argv0=ARG
         pass ARG as the zeroth argument of COMMAND
  -i, --ignore-environment
         start with an empty environment
      --env0-from=FILE
         read NUL-delimited environment entries from FILE
  -0, --null
         end each output line with NUL, not newline
  -u, --unset=NAME
         remove variable from the environment
  -C, --chdir=DIR
         change working directory to DIR
  -S, --split-string=S
         process and split S into separate arguments;
         used to pass multiple arguments on shebang lines
      --block-signal[=SIG]
         block delivery of SIG signal(s) to COMMAND
      --default-signal[=SIG]
         reset handling of SIG signal(s) to the default
      --ignore-signal[=SIG]
         set handling of SIG signal(s) to do nothing
      --list-signal-handling
         list non default signal handling to standard error
  -v, --debug
         print verbose information for each processing step
      --help
         display this help and exit
      --version
         output version information and exit

A mere - implies -i.  If no COMMAND, print the resulting environment.
""",
    "timeout": """Usage: timeout [OPTION]... DURATION COMMAND [ARG]...
Start COMMAND, and kill it if still running after DURATION.

Mandatory arguments to long options are mandatory for short options too.
  -f, --foreground
         when not running timeout directly from a shell prompt,
         allow COMMAND to read from the TTY and get TTY signals;
         in this mode, children of COMMAND will not be timed out
  -k, --kill-after=DURATION
         also send a KILL signal if COMMAND is still running
         this long after the initial signal was sent
  -p, --preserve-status
         exit with the same status as COMMAND,
         even when the command times out
  -s, --signal=SIGNAL
         specify the signal to be sent on timeout;
         SIGNAL may be a name like 'HUP' or a number;
         see 'kill -l' for a list of signals
  -v, --verbose
         diagnose to standard error any signal sent upon timeout
      --help
         display this help and exit
      --version
         output version information and exit

Exit status:
  124  if COMMAND times out, and --preserve-status is not specified
  -    the exit status of COMMAND otherwise
""",
}


@dataclass(frozen=True)
class Option:
    short: str | None
    long: str | None
    value: str  # "none", "value", or "optional"


@functools.cache
def catalogue(path: Path) -> dict[str, dict[str, object]]:
    loaded: dict[str, dict[str, object]] = json.loads(path.read_text(encoding="utf-8"))
    return loaded


def listed_options(path: Path, program: str) -> list[Option]:
    """The options one catalogue lists for a program."""
    entries = catalogue(path)[program]["options"]
    assert isinstance(entries, list)
    return [Option(entry["short"], entry["long"], entry["value"]) for entry in entries]


def names(options: list[Option]) -> set[str]:
    return {each for option in options for each in (option.short, option.long) if each}


def implementation(version: str) -> str | None:
    """The implementation a program's --version names on its first line, GNU or uutils; None for any other."""
    lines = version.strip().splitlines()
    match = VERSION_LINE.match(lines[0]) if lines else None
    return match[2] if match else None


def installed_implementation(version: str) -> str | None:
    """The implementation of a wrapper the system installs: the one its --version names, or on macOS, whose own
    wrappers are Apple's builds of FreeBSD's and name none, BSD."""
    return implementation(version) or ("BSD" if platform_support.MACOS else None)


def synopsis_word(word: str, valued: bool) -> list[Option]:
    """The options one option word of a synopsis names."""
    if word.startswith("--"):
        return [Option(None, word, "value" if valued else "none")]
    body = word[1:]
    if PLACEHOLDER.fullmatch(body):
        return []
    if PLACEHOLDER.fullmatch(body[1:]) or (valued and len(body) == 1):
        return [Option(word[:2], None, "value")]
    return [Option(f"-{letter}", None, "none") for letter in body]


def usage_options(text: str, program: str) -> tuple[Option, ...]:
    """The options a BSD build's usage synopsis lists, from its `usage: <program>` line, in either case, and the
    indented lines after it, each with whether it takes a value."""
    lines = text.splitlines()
    start = next((index for index, line in enumerate(lines) if line.casefold().startswith(f"usage: {program} ")), None)
    if start is None:
        return ()
    synopsis = [lines[start]]
    synopsis += itertools.takewhile(lambda line: line[:1].isspace(), lines[start + 1 :])
    found: list[Option] = []
    for match in USAGE_OPTION.finditer(" ".join(synopsis)):
        alternatives = [each.split() for each in match.group(1).split("|")]
        shared = len(alternatives[-1]) > 1
        for words in alternatives:
            found += synopsis_word(words[0], shared or len(words) > 1)
    return tuple(dict.fromkeys(found))


def help_options(text: str) -> tuple[Option, ...]:
    """The options a program's --help lists, each with whether it takes a value."""
    found: list[Option] = []
    for line in text.splitlines():
        match = HELP_OPTION.match(line)
        if match is None or not (match.group(1) or match.group(2)):
            continue
        short, long, equals = match.groups()
        if long is None and short is not None and not re.match(r"^\s+-[A-Za-z0-9](?:,|\s{2}|\s*$)", line):
            continue
        value = {"[=": "optional", "=": "value"}.get(equals or "", "none")
        if value == "none" and short is not None and long is None:
            words = line.split()
            value = "value" if len(words) > 1 and words[1].isupper() else "none"
        found.append(Option(short, long, value))
    return tuple(dict.fromkeys(found))


def getopt_letters(program: str) -> dict[str, bool] | None:
    """The letters of a getopt-only build macOS installs, from its catalogue entry's getopt string, each with whether it
    takes a value; None for a program with no such build."""
    entry = catalogue(BSD_CATALOGUES).get(program)
    if entry is None or "getopt" not in entry:
        return None
    return {match[1]: bool(match[2]) for match in GETOPT_LETTER.finditer(str(entry["getopt"]))}


def bsd_getopt(program: str, words: list[str]) -> tuple[int, list[tuple[str, str | None]]] | None:
    """A getopt-only build's reading of its words as FreeBSD's getopt(3) reads them: where its options end, with each
    letter it read and that letter's value; None where it refuses a word, printing its usage and running nothing. `--`
    ends the options; a word without a dash, or a lone `-` where `-` is no letter, is the first after them; any other
    dash word is a bundle of letters, `--unset` the letter `-` and more, a value-taking letter ending it with the rest
    of the word or the next word as its value. nice reads an obsolete first word, -<number> or --<number>, as -n with
    the rest attached, and refuses a niceness strtol does not read whole."""
    letters = getopt_letters(program)
    assert letters is not None
    words = list(words)
    if program == "nice" and words and words[0][:1] == "-" and words[0][1:2] in {"-", *"0123456789"}:
        words[0] = words[0] if words[0] == "--" else "-n" + words[0][1:]
    read: list[tuple[str, str | None]] = []
    index = 0
    while index < len(words):
        word = words[index]
        if word == "--":
            index += 1
            break
        if not word.startswith("-") or (word == "-" and "-" not in letters):
            break
        body, taken = word[1:] or "-", 0
        for position, letter in enumerate(body):
            if letter not in letters:
                return None
            value = None
            if letters[letter]:
                value = body[position + 1 :]
                if not value:
                    if index + 1 >= len(words):
                        return None
                    value, taken = words[index + 1], 1
            read.append((letter, value))
            if value is not None:
                break
        index += 1 + taken
    if program == "nice" and any(not NICENESS.fullmatch(value or "") for _, value in read):
        return None
    return index, read


def find_bash() -> str:
    bash = platform_support.find_bash()
    if bash is None:
        raise AssertionError(f"{platform_support.BASH_MISSING} Bash lists the wrappers' options the fixture is held to")
    return bash


@functools.cache
def installed_help() -> dict[str, tuple[str, str, str]]:
    """The --help, the --version, and the refusal of an unknown option of each wrapper CHECKED or MACOS_CHECKED names
    that the system installs."""
    workspace = Path(WORKSPACE.name)
    programs = (*CHECKED, *MACOS_CHECKED)
    result = platform_support.run_tool(
        [find_bash(), "-c", DISCOVER, "discover", platform_support.normalize(workspace), *programs], timeout=120
    )
    if result.returncode != 0:
        raise AssertionError(f"Bash could not list the wrappers: {result.output.strip()}")
    return {
        name: (
            (workspace / f"help.{name}").read_text(encoding="utf-8", errors="replace"),
            (workspace / f"version.{name}").read_text(encoding="utf-8", errors="replace"),
            (workspace / f"usage.{name}").read_text(encoding="utf-8", errors="replace"),
        )
        for name in programs
        if (workspace / f"path.{name}").is_file()
    }


class CatalogueTests(unittest.TestCase):
    def test_each_wrapper_row_reads_every_option_its_gnu_and_rust_builds_list_as_they_take_it(self) -> None:
        # command_wrappers.py places a wrapper's program past every option either build takes, so its row holds the
        # union of the two catalogues, each option taking its value as both list it. findutils' getopt table takes
        # --max-lines's value as optional, though its --help, which the catalogue records, writes it as taking one.
        exceptions = {("xargs", "--max-lines"): "optional"}
        kinds = {"value": option_reader.VALUE, "none": option_reader.NO_VALUE, "optional": option_reader.OPTIONAL_VALUE}
        held = [
            name for name in COMMAND_WRAPPERS if name in catalogue(CATALOGUES) or name in catalogue(RUST_CATALOGUES)
        ]
        self.assertLessEqual({"env", "nice", "nohup", "stdbuf", "timeout", "chroot", "xargs"}, set(held))
        for name in held:
            with self.subTest(program=name):
                table = COMMAND_WRAPPERS[name]
                row = {f"-{letter}": kind for letter, kind in table.short.items()} | dict(table.long)
                listed: dict[str, str] = {}
                for path in (CATALOGUES, RUST_CATALOGUES):
                    if name in catalogue(path):
                        for option in listed_options(path, name):
                            for each in (option.short, option.long):
                                if each:
                                    kind = exceptions.get((name, each), option.value)
                                    self.assertEqual(kinds[kind], listed.setdefault(each, kinds[kind]), each)
                self.assertEqual(listed, row)

    def test_every_catalogue_holds_only_wrappers_each_with_its_provenance(self) -> None:
        for path in IMPLEMENTATIONS.values():
            for name, entry in catalogue(path).items():
                with self.subTest(catalogue=path.name, program=name):
                    self.assertIn(name, COMMAND_WRAPPERS)
                    self.assertTrue(str(entry["source"]).strip())
        self.assertEqual(["chroot", "env", "nice", "nohup", "stdbuf", "timeout"], sorted(catalogue(RUST_CATALOGUES)))
        self.assertEqual(
            ["chroot", "env", "nice", "nohup", "stdbuf", "time", "timeout", "xargs"], sorted(catalogue(BSD_CATALOGUES))
        )

    def test_each_wrapper_row_reads_every_option_a_macos_build_lists_that_it_reads_as_that_build_takes_it(
        self,
    ) -> None:
        # A row may leave a macOS build's option out, since a word it does not settle leaves the program unread, but an
        # option both read must take its value alike, or the row places the program a word away from where that build
        # runs it. Each getopt_long build takes a long option's value attached by `=` or as the next word, as a row's
        # value-taking long option is read.
        kinds = {"value": option_reader.VALUE, "none": option_reader.NO_VALUE, "optional": option_reader.OPTIONAL_VALUE}
        for name in catalogue(BSD_CATALOGUES):
            with self.subTest(program=name):
                table = COMMAND_WRAPPERS[name]
                row = {f"-{letter}": kind for letter, kind in table.short.items()} | dict(table.long)
                for option in listed_options(BSD_CATALOGUES, name):
                    for each in (option.short, option.long):
                        if each in row:
                            self.assertEqual(kinds[option.value], row[each], each)
        # The row reads every option macOS's timeout takes, and that build takes every option the row reads but -V and
        # --version, which it refuses, running nothing.
        table = COMMAND_WRAPPERS["timeout"]
        row_names = {f"-{letter}" for letter in table.short} | set(table.long)
        timeout = names(listed_options(BSD_CATALOGUES, "timeout"))
        self.assertEqual(set(), timeout - row_names)
        self.assertEqual({"-V", "--version"}, row_names - timeout)

    def test_every_row_reads_dash_words_as_each_macos_build_that_takes_dash_as_a_letter(self) -> None:
        # A build whose getopt lists `-` reads every long option word as a bundle of its letters, so each row of a
        # program with such a build holds that build's letters; a row of any other program holds none.
        dashed = {
            name: {letter: "value" if takes else "none" for letter, takes in letters.items()}
            for name in catalogue(BSD_CATALOGUES)
            if (letters := getopt_letters(name)) is not None and "-" in letters
        }
        self.assertEqual(["env"], sorted(dashed))
        for name, table in COMMAND_WRAPPERS.items():
            with self.subTest(wrapper=name):
                build = dashed.get(name)
                self.assertEqual(build, None if table.dash_build is None else dict(table.dash_build))
                self.assertEqual(set(build or ()), set(table.dash_safe))

    def test_a_runner_the_system_installs_is_read_as_the_build_its_version_names_or_on_macos_bsd(self) -> None:
        refused = "env: illegal option -- -\nusage: env [-0iv] [-C workdir] [-P utilpath] [-S string]\n"
        for macos, version, expected in (
            (False, "env (GNU coreutils) 9.5\n", "GNU"),
            (True, "env (GNU coreutils) 9.5\n", "GNU"),
            (True, "env (uutils coreutils) 0.10.0\n", "uutils"),
            (True, refused, "BSD"),
            (True, "nice: --version: No such file or directory\n", "BSD"),
            (False, refused, None),
            (False, "env (BusyBox) v1.36\n", None),
        ):
            with self.subTest(macos=macos, version=version), mock.patch.object(platform_support, "MACOS", macos):
                self.assertEqual(expected, installed_implementation(version))

    def lists_every_option(self, name: str) -> None:
        helps = installed_help()
        if name not in helps:
            self.skipTest(f"{name} is not installed here")
        text, version, usage = helps[name]
        first = (version.strip().splitlines() or [""])[0]
        build = installed_implementation(version)
        if name in MACOS_CHECKED and build != "BSD":
            # A GNU or Rust build of one of these is held to its catalogue alone; see MACOS_CHECKED.
            return
        self.assertIsNotNone(build, f"{name}'s --version names neither GNU nor uutils: {first!r}")
        assert build is not None
        path = IMPLEMENTATIONS[build]
        self.assertIn(name, catalogue(path), f"{path.name} has no catalogue of {name}, which is {first!r} here")
        listed = names(listed_options(path, name))
        bsd = path is BSD_CATALOGUES
        options = usage_options(usage, name) if bsd else help_options(text)
        if catalogue(path)[name]["options"]:
            # A synopsis or a --help the reader finds nothing in would hold the catalogue to nothing.
            printed = usage if bsd else text
            self.assertTrue(options, f"{name} printed no options this suite reads: {printed.strip()[:400]!r}")
        for option in options:
            for each in (option.short, option.long):
                if each is not None:
                    with self.subTest(option=each):
                        self.assertIn(each, listed, f"{first} lists an option {path.name}'s {name} does not")

    def test_the_installed_runners_list_no_option_the_fixture_leaves_out(self) -> None:
        for name in CHECKED:
            with self.subTest(program=name):
                self.lists_every_option(name)

    def test_a_help_this_suite_reads_no_option_in_holds_the_catalogue_to_nothing_and_fails(self) -> None:
        # A --help that is empty, or laid out in a form the reader misses, would leave no option to check, so a GNU or
        # uutils build fails as a BSD synopsis does, never passes having checked none.
        for version in ("timeout (GNU coreutils) 9.4\n", "timeout (uutils coreutils) 0.0.30\n"):
            for text in ("", "Usage: timeout DURATION COMMAND\nNo option is listed here.\n"):
                helps = {"timeout": (text, version, "")}
                with (
                    self.subTest(version=version, text=text),
                    mock.patch.object(sys.modules[__name__], "installed_help", return_value=helps),
                    self.assertRaisesRegex(AssertionError, "printed no options this suite reads"),
                ):
                    self.lists_every_option("timeout")

    def test_the_wrappers_macos_builds_of_its_own_list_no_option_the_fixture_leaves_out(self) -> None:
        for name in MACOS_CHECKED:
            with self.subTest(program=name):
                self.lists_every_option(name)


# macOS's builds of the wrappers whose catalogue entry gives a getopt string, read as FreeBSD's getopt reads them.
class MacosBuildTests(unittest.TestCase):
    def test_a_long_option_macos_s_env_reads_as_a_bundle_never_hides_its_command(self) -> None:
        # Apple's env reads --unset as `-` and -u with nset attached, so tar and find are the programs it runs; the
        # shared reader leaves such a word's program unread rather than take another word for it.
        self.assertEqual((1, [("-", None), ("u", "nset")]), bsd_getopt("env", ["--unset", "tar", "xf", "a.tar"]))
        for words in (["--unset", "tar", "xf", "a.tar"], ["--unset", "find", ".", "-delete"], ["-0", "--unset", "tar"]):
            with self.subTest(words=words):
                [read] = unwrapped(["env", *words])
                self.assertTrue(read.startswith(UNREAD_PROGRAM), read)
        # A word Apple's env refuses runs nothing there, and one it reads alike places the program after it.
        self.assertIsNone(bsd_getopt("env", ["--null", "ls"]))
        for words in (["--unset=X", "ls", "-la"], ["--null", "--debug", "ls", "-la"], ["-u", "X", "ls", "-la"]):
            with self.subTest(words=words):
                self.assertEqual(["ls", "-la"], unwrapped(["env", *words]))

    def test_macos_s_getopt_only_builds_are_read_as_freebsd_s_getopt_reads_them(self) -> None:
        for program, words, expected in (
            ("env", ["-i", "-", "-u", "X", "ls"], (4, [("i", None), ("-", None), ("u", "X")])),
            ("env", ["-iuX", "--", "ls"], (2, [("i", None), ("u", "X")])),
            ("env", ["-S"], None),
            ("time", ["--portability", "ls"], None),
            ("time", ["-p", "ls"], (1, [("p", None)])),
            ("chroot", ["/srv", "ls"], (0, [])),
            ("nohup", ["--help", "ls"], None),
            ("nice", ["--5", "ls"], (1, [("n", "-5")])),
            ("nice", ["-5", "ls"], (1, [("n", "5")])),
            ("nice", ["--adjustment", "5", "ls"], None),
            ("nice", ["-n", "x", "ls"], None),
            ("stdbuf", ["-oL", "-e", "0", "ls"], (3, [("o", "L"), ("e", "0")])),
            ("stdbuf", ["--output=L", "ls"], None),
        ):
            with self.subTest(program=program, words=words):
                self.assertEqual(expected, bsd_getopt(program, words))


class ReaderTests(unittest.TestCase):
    def test_the_gnu_catalogue_lists_every_option_coreutils_9_12_s_help_lists_as_it_takes_it(self) -> None:
        # A machine whose coreutils is newer than the one catalogued fails the installed check above, so the catalogue
        # is held here, on every platform, to the --help of the release it was last read from.
        for name, text in COREUTILS_9_12_HELP.items():
            with self.subTest(program=name):
                listed = set(listed_options(CATALOGUES, name))
                printed = help_options(text)
                self.assertIn(Option(None, "--help", "none"), printed)
                self.assertEqual(set(), set(printed) - listed)

    def test_the_implementation_is_the_one_the_program_s_version_names(self) -> None:
        for version, expected in (
            ("env (GNU coreutils) 8.32\nCopyright (C) 2020 Free Software Foundation, Inc.\n", "GNU"),
            ("xargs (GNU findutils) 4.10.0\n", "GNU"),
            ("env (uutils coreutils) 0.10.0\n", "uutils"),
            ("\n  nice (uutils coreutils) 0.8.0\n", "uutils"),
            ("env 1.0\n", None),
            ("env (BusyBox) v1.36\n", None),
            ("", None),
        ):
            with self.subTest(version=version):
                self.assertEqual(expected, implementation(version))

    def test_reads_each_option_of_an_apple_synopsis_with_its_value_kind(self) -> None:
        env = (
            "env: illegal option -- @\n"
            "usage: env [-0iv] [-C workdir] [-P utilpath] [-S string]\n"
            "           [-u name] [name=value ...] [utility [argument ...]]\n"
        )
        self.assertEqual(
            (
                Option("-0", None, "none"),
                Option("-i", None, "none"),
                Option("-v", None, "none"),
                Option("-C", None, "value"),
                Option("-P", None, "value"),
                Option("-S", None, "value"),
                Option("-u", None, "value"),
            ),
            usage_options(env, "env"),
        )
        xargs = (
            "xargs: illegal option -- @\n"
            "usage: xargs [-0opt] [-E eofstr] [-I replstr [-R replacements] [-S replsize]]\n"
            "             [-J replstr] [-L number] [-n number [-x]] [-P maxprocs]\n"
            "             [-s size] [utility [argument ...]]\n"
        )
        self.assertEqual(
            {"-0", "-o", "-p", "-t", "-E", "-I", "-R", "-S", "-J", "-L", "-n", "-x", "-P", "-s"},
            {option.short for option in usage_options(xargs, "xargs")},
        )
        self.assertIn(Option("-x", None, "none"), usage_options(xargs, "xargs"))
        self.assertIn(Option("-R", None, "value"), usage_options(xargs, "xargs"))
        self.assertEqual(
            (Option("-n", None, "value"),),
            usage_options("nice: illegal option -- @\nusage: nice [-n increment] utility [argument ...]\n", "nice"),
        )
        self.assertEqual((), usage_options("usage: nohup [--] utility [arguments]\n", "nohup"))

    def test_reads_apple_chroot_s_time_s_and_stdbuf_s_synopses_each_option_in_its_row(self) -> None:
        chroot = (
            "chroot: illegal option -- @\nusage: chroot [-g group] [-G group,group,...] [-u user] newroot [command]\n"
        )
        time = "time: illegal option -- @\nusage: time [-al] [-h | -p] [-o file] utility [argument ...]\n"
        stdbuf = (
            "stdbuf: illegal option -- @\n"
            "usage: stdbuf [-e 0|L|B|<sz>] [-i 0|L|B|<sz>] [-o 0|L|B|<sz>] <cmd> [args ...]\n"
        )
        for name, text, expected in (
            ("chroot", chroot, {Option(each, None, "value") for each in ("-g", "-G", "-u")}),
            ("stdbuf", stdbuf, {Option(each, None, "value") for each in ("-e", "-i", "-o")}),
            (
                "time",
                time,
                {*(Option(each, None, "none") for each in ("-a", "-l", "-h", "-p")), Option("-o", None, "value")},
            ),
        ):
            with self.subTest(program=name):
                self.assertEqual(expected, set(usage_options(text, name)))
                self.assertLessEqual(expected, set(listed_options(BSD_CATALOGUES, name)))

    def test_reads_options_joined_by_a_bar_as_each_taking_the_value(self) -> None:
        self.assertEqual(
            (Option("-L", None, "value"), Option("-U", None, "value"), Option("-P", None, "value")),
            usage_options("usage: env [-L|-U user[/class]] [-P utilpath]\n", "env"),
        )

    def test_reads_options_joined_by_a_bar_each_naming_its_own_value(self) -> None:
        # macOS's timeout prints its synopsis with a capital U, each long option beside its letter.
        timeout = (
            "timeout: invalid option -- @\n"
            "Usage: timeout [-f | --foreground] [-k time | --kill-after time] [-p | --preserve-status] "
            "[-s signal | --signal signal]  [-v | --verbose] <duration> <command> [arg ...]\n"
        )
        self.assertEqual(
            (
                Option("-f", None, "none"),
                Option(None, "--foreground", "none"),
                Option("-k", None, "value"),
                Option(None, "--kill-after", "value"),
                Option("-p", None, "none"),
                Option(None, "--preserve-status", "none"),
                Option("-s", None, "value"),
                Option(None, "--signal", "value"),
                Option("-v", None, "none"),
                Option(None, "--verbose", "none"),
            ),
            usage_options(timeout, "timeout"),
        )
        self.assertLessEqual(
            names(list(usage_options(timeout, "timeout"))), names(listed_options(BSD_CATALOGUES, "timeout"))
        )

    def test_reads_nothing_but_the_program_s_own_synopsis(self) -> None:
        # GNU's refusal names no synopsis, and a line that is not indented ends the synopsis.
        self.assertEqual((), usage_options("env: invalid option -- '@'\nTry 'env --help'\n", "env"))
        self.assertEqual((), usage_options("usage: nice [-n increment] utility\n", "env"))
        self.assertEqual(
            (Option("-i", None, "none"),), usage_options("usage: env [-i] utility\nother: [-q] x\n", "env")
        )

    def test_reads_short_long_and_value_kinds_from_a_help(self) -> None:
        text = (
            "Usage: env [OPTION]...\n"
            "  -i, --ignore-environment  start with an empty environment\n"
            "  -C, --chdir=DIR       change working directory to DIR\n"
            "      --block-signal[=SIG]    block delivery of SIG signal(s) to COMMAND\n"
            "      --help     display this help and exit\n"
        )
        self.assertEqual(
            (
                Option("-i", "--ignore-environment", "none"),
                Option("-C", "--chdir", "value"),
                Option(None, "--block-signal", "optional"),
                Option(None, "--help", "none"),
            ),
            help_options(text),
        )


# Why compgen given -C, -F, or -W runs text no reader reads.
COMPGEN_REASON = "runs its -C command or its -F function, or expands its -W wordlist's substitutions"
COMPOUND_REASON = "expands each word of a compound assignment a quoted value spells"


def runner_builtins() -> tuple[tuple[int, int], frozenset[str]]:
    """The validated Bash's release, as its major and minor numbers, and the builtins it prints."""
    return bash_agreement.compgen("-b")


def builtin_tables() -> dict[str, set[str]]:
    """Each table command_wrappers decides a builtin in, by name."""
    return {
        "COMMAND_WRAPPERS": set(COMMAND_WRAPPERS) & (PINNED_BUILTINS | runner_builtins()[1]),
        "SCRIPT_BUILTINS": set(command_wrappers.SCRIPT_BUILTINS),
        "OPTION_WRAPPERS": set(command_wrappers.OPTION_WRAPPERS),
        "REFUSED_BUILTINS": set(command_wrappers.REFUSED_BUILTINS),
        "RUNS_NOTHING": set(command_wrappers.RUNS_NOTHING),
        "NOT_READ": set(command_wrappers.NOT_READ),
    }


def test_every_builtin_bash_prints_is_decided_once() -> None:
    release, names = runner_builtins()
    catalogue = names | PINNED_BUILTINS
    tables = builtin_tables()
    decided = set().union(*tables.values())
    assert sorted(catalogue - decided) == [], (
        "decide each in command_wrappers: a wrapper, OPTION_WRAPPERS, SCRIPT_BUILTINS, REFUSED_BUILTINS, RUNS_NOTHING,"
        " or NOT_READ"
    )
    assert sorted(names - PINNED_BUILTINS) == [], "pin each in PINNED_BUILTINS"
    if release >= PINNED_FROM_BASH:
        assert sorted(PINNED_BUILTINS - names) == [], f"Bash {release} no longer has these: unpin and undecide each"
    assert sorted(decided - catalogue) == [], "remove each from its table: no Bash has it"
    for (first, one), (second, other) in itertools.combinations(tables.items(), 2):
        assert sorted(one & other) == [], f"each is in both {first} and {second}"


# For each use REFUSED_BUILTINS names, a script whose use runs the command `touch M` hidden from every reader, in a
# folder of its own, with the first Bash release known to run it: Bash 3.2 runs a subscript's command for let,
# declare, typeset, local, read, and unset, and, once the variable has the integer attribute, for export, readonly,
# and getopts; Bash 5.3 for printf -v, test -v, [ -v, and wait -p, which Bash 5.1 added, too, and for Bash 5.3's
# `${ command; }` forms in a subscript. compgen -W expands every command substitution its wordlist holds, on both. fc
# runs history, which a script keeps off, and enable -f needs a shared object, so neither is probed.
REFUSED_PROBES = [
    ("source", "printf 'touch M\\n' > s.sh; source ./s.sh", (3, 2)),
    (".", "printf 'touch M\\n' > s.sh; . ./s.sh", (3, 2)),
    ("mapfile", "mapfile -C 'touch M' -c 1 <<< x", (4, 0)),
    ("readarray", "readarray -C 'touch M' -c 1 <<< x", (4, 0)),
    ("compgen", "compgen -C 'touch M' x", (3, 2)),
    ("let", "let 'a[$(touch M)]=1'", (3, 2)),
    ("let", "let 'a[b[0]+$(touch M)]=1'", (3, 2)),
    ("let", "let 'a[$[0]+$(touch M)]=1'", (3, 2)),
    ("declare", "declare 'a[$(touch M)]=1'", (3, 2)),
    ("declare", "declare 'a[b[0]+$(touch M)]=1'", (3, 2)),
    ("typeset", "typeset 'a[$(touch M)]=1'", (3, 2)),
    ("local", "f() { local 'a[$(touch M)]=1'; }; f", (3, 2)),
    ("read", "read 'a[$(touch M)]' <<< x", (3, 2)),
    ("read", "read 'a[b[0]+$(touch M)]' <<< x", (3, 2)),
    ("unset", "unset 'a[$(touch M)]'", (3, 2)),
    ("unset", "unset 'a[b[0]+$(touch M)]'", (3, 2)),
    ("export", "declare -i x; export x='a[$(touch M)]'", (3, 2)),
    ("readonly", "declare -i y; readonly y='a[$(touch M)]'", (3, 2)),
    ("getopts", "declare -i OPTARG; getopts a: o -a 'a[$(touch M)]'", (3, 2)),
    ("printf", "printf -v 'a[$(touch M)]' x", PINNED_FROM_BASH),
    ("printf", "printf -v 'a[b[0]+$(touch M)]' x", PINNED_FROM_BASH),
    ("test", "test -v 'a[$(touch M)]'", PINNED_FROM_BASH),
    ("test", "test -v 'a[b[0]+$(touch M)]'", PINNED_FROM_BASH),
    ("[", "[ -v 'a[$(touch M)]' ]", PINNED_FROM_BASH),
    ("compgen", "compgen -W '$(touch M)' x", (3, 2)),
    ("compgen", "compgen -aW '`touch M`' x", (3, 2)),
    ("printf", "printf -v 'a[${ touch M; }]' y", PINNED_FROM_BASH),
    ("let", "let 'a[${ touch M; }]=1'", PINNED_FROM_BASH),
    ("declare", "declare 'a[${| touch M; }]=1'", PINNED_FROM_BASH),
    ("read", "read 'a[${ touch M; }]' <<< x", PINNED_FROM_BASH),
    ("wait", "sleep 0 & wait -n -p 'a[$(touch M)]'", PINNED_FROM_BASH),
    # A declaration builtin reads a value whose text opens with `(` as a compound assignment for an array, by -a or -A
    # or as `a` already is, and expands each word it holds: quoted, escaped, or from a variable.
    ("declare", "declare -a b='($(touch M) 1)'", (3, 2)),
    ("declare", "declare a='($(touch M))'", (3, 2)),
    ("declare", "declare -a b[0]='($(touch M))'", (3, 2)),
    ("declare", "declare -a b+='(`touch M`)'", (3, 2)),
    ("declare", "declare -a b=\\(\\$\\(touch\\ M\\)\\)", (3, 2)),
    ("declare", "v='$(touch M)'; declare -a b=\"($v)\"", (3, 2)),
    ("declare", "declare -A h='([k]=$(touch M))'", (4, 0)),
    ("typeset", "typeset -a b='($(touch M))'", (3, 2)),
    ("local", "f() { local -a b='($(touch M))'; }; f", (3, 2)),
    ("readonly", "readonly -a b='($(touch M))'", (3, 2)),
    ("export", "export -a b='($(touch M))'", (3, 2)),
    # An element's, or a name a variable gives, as Bash reads each declaration argument after its expansion.
    ("declare", "declare -a b[i]+='($(touch M))'", (3, 2)),
    ("declare", "declare -A h[k]='($(touch M))'", (4, 0)),
    ("declare", "declare -a 'b'[0]='($(touch M))'", (3, 2)),
    ("declare", "n=b; declare -a \"$n\"='($(touch M) 1)'", (3, 2)),
    # An unquoted subscript is a glob word whose substitution, quoted or escaped, Bash expands as it reads the name.
    ("read", "read a['$(touch M)'] <<< x", (3, 2)),
    ("read", "read a[\\$\\(touch\\ M\\)] <<< x", (3, 2)),
    ("declare", "declare a['$(touch M)']=1", (3, 2)),
    ("let", "let a['$(touch M)']=1", (3, 2)),
    ("printf", "printf -v a['$(touch M)'] x", PINNED_FROM_BASH),
    ("test", "test -v a['$(touch M)']", PINNED_FROM_BASH),
    # A substitution that ends the value prints the rest of the compound assignment Bash then expands.
    ("declare", "declare -a b='(1 '\"$(printf %s '$(touch M))')\"", (3, 2)),
    ("declare", "declare -a b='(1 '\"`printf %s '$(touch M))'`\"", (3, 2)),
    # Bash drops a backslash and its line break as it reads the compound assignment's words.
    ("declare", "declare -a b='($\\\n(touch M))'", (3, 2)),
]
# Builtins that RUNS_NOTHING holds, given a word whose subscript holds a command, which no Bash expands.
QUIET_PROBES = {
    "shift": "shift 'a[$(touch M)]'",
    "kill": "kill -l 'a[$(touch M)]'",
    "ulimit": "ulimit 'a[$(touch M)]'",
}
# The nearest declarations each reader reads, which no Bash runs a hidden command for: a value that opens with a blank
# or a letter, not `(`, an unquoted array, whose substitutions the grammar reads as its own, and a value that opens with
# `(` but holds no expansion, as a regex does.
QUIET_DECLARATIONS = [
    ("declare", "declare -a b=' ($(touch M))'"),
    ("declare", "declare -a b='x($(touch M))'"),
    ("declare", "declare -a b=(1 '$(touch M)')"),
    ("local", "f() { local re='(^|/)x$'; }; f"),
    ("readonly", "readonly PATTERN='(feat|fix)'"),
    ("declare", "declare -a b='(a$|b)'"),
    ("declare", "declare -a b[0]='(1 2)'"),
]


def runs_hidden_command(script: str, folder: Path) -> bool:
    """Whether the validated Bash, running `script` in `folder` with an array `a` set, makes the marker file M."""
    command = [find_bash(), "-c", f'cd "$1" || exit 1; a=(1); {script}', "probe", platform_support.normalize(folder)]
    platform_support.run_tool(command)
    return (folder / "M").exists()


def builtin_words(script: str, name: str) -> list[str]:
    """The words of the simple command in `script` whose program is the builtin `name`, each part only running
    settles UNREAD_PART, as the readers give them to command_wrappers."""
    commands = [bash_syntax.command_words(command, UNREAD_PART) for command in bash_syntax.simple_commands(script)]
    return next(words for words in commands if words[:1] == [name])


@pytest.mark.parametrize(("name", "script", "since"), REFUSED_PROBES)
def test_each_refused_builtin_use_runs_its_hidden_command_in_bash_and_every_reader_refuses_it(
    name: str, script: str, since: tuple[int, int], tmp_path: Path
) -> None:
    assert name in command_wrappers.REFUSED_BUILTINS
    assert unwrapped(builtin_words(script, name))[0].startswith(UNREAD_PROGRAM)
    release, names = runner_builtins()
    if name in names and release >= since:
        assert runs_hidden_command(script, tmp_path), f"Bash {release} ran nothing for {script}"


@pytest.mark.parametrize("name", list(QUIET_PROBES))
def test_a_builtin_that_runs_nothing_runs_no_command_a_subscript_holds_and_is_read(name: str, tmp_path: Path) -> None:
    script = QUIET_PROBES[name]
    assert name in command_wrappers.RUNS_NOTHING
    assert unwrapped(builtin_words(script, name)) == []
    assert not runs_hidden_command(script, tmp_path), f"Bash {runner_builtins()[0]} ran {script}"


@pytest.mark.parametrize(("name", "script"), QUIET_DECLARATIONS)
def test_a_declaration_with_no_quoted_compound_value_runs_nothing_hidden_and_is_read(
    name: str, script: str, tmp_path: Path
) -> None:
    assert unwrapped(builtin_words(script, name)) == []
    assert not runs_hidden_command(script, tmp_path), f"Bash {runner_builtins()[0]} ran {script}"


@pytest.mark.parametrize(
    "words",
    [
        ["mapfile", "-t", "lines"],
        ["compgen", "-A", "file", "a"],
        ["enable", "-n", "echo"],
        ["fc", "-l"],
        ["printf", "-v", "a[1]", "x"],
        ["printf", "%s\n", "a[b]"],
        ["read", "-r", "line"],
        ["let", "a[1]=2"],
        ["export", "PATH=/usr/bin"],
        ["getopts", "ab:", "option"],
        ["printf", "-v", "a[${#x}]", "y"],
        # An unquoted array's value is the grammar's `(`, alone or as a reader's marker for it.
        ["declare", "-a", "a=("],
        ["local", "-a", "a=%unread%"],
        ["declare", "a= (1)"],
        ["declare", "a=x(1)"],
        ["declare", "(1)"],
        # A value that opens with `(` but holds no expansion runs nothing, as a regex's does.
        ["local", "re=(^|/)x$"],
        ["readonly", "PATTERN=(feat|fix)"],
        ["declare", "-a", "a=()"],
        ["declare", "-a", "a=(1 2)"],
        ["typeset", "-A", "h=([k]=v)"],
        # An element's value with no expansion, the marker a reader puts after a glob word following it.
        ["declare", "-a", "b[0]=(1 2)%unread%glob%"],
        ["declare", "-a", "b[0]=(1 2)%unread%3%glob%"],
        # A value a variable gives whole is read as data: a stated limit, a design question.
        ["declare", "-a", "b=$v"],
    ],
)
def test_a_builtin_use_that_runs_no_hidden_text_is_read(words: list[str]) -> None:
    assert unwrapped(words) == []


@pytest.mark.parametrize(
    ("words", "reason"),
    [
        (["source", "x"], "runs a file's commands"),
        ([".", "x"], "runs a file's commands"),
        (["fc"], "runs commands again from the history"),
        (["fc", "-s"], "runs commands again from the history"),
        (["fc", "-le"], "runs commands again from the history"),
        (["mapfile", "-tC", "cb", "lines"], "runs its -C callback in the shell itself"),
        (["readarray", "-C", "cb"], "runs its -C callback in the shell itself"),
        (["compgen", "-F", "f", "x"], COMPGEN_REASON),
        (["compgen", "-W", "$(x)", "a"], COMPGEN_REASON),
        (["compgen", "-aW", "a b", "a"], COMPGEN_REASON),
        (["compgen", "-V", "arr", "-W", "a[$(x)]"], COMPGEN_REASON),
        (["printf", "-v", "a[${ x; }]", "y"], "expands a command substitution in an array subscript"),
        (["declare", "a[${| x; }]=1"], "expands a command substitution in an array subscript"),
        (["let", "a[b[0]+$(x)]=1"], "expands a command substitution in an array subscript"),
        (["export", "x=a[`y`]"], "expands a command substitution in an array subscript"),
        (["enable", "-f", "lib.so", "x"], "loads a builtin from a shared object"),
        (["printf", "-v", "a[`x`]", "y"], "expands a command substitution in an array subscript"),
        (["test", "-v", "a[<(x)]"], "expands a command substitution in an array subscript"),
        (["declare", "a[>(x)]=1"], "expands a command substitution in an array subscript"),
        (["declare", "-a", "a=($(x) 1)"], COMPOUND_REASON),
        (["declare", "a=(1 `x`)"], COMPOUND_REASON),
        (["typeset", "-A", "h=([k]=${x})"], COMPOUND_REASON),
        (["local", "a+=(<(x))"], COMPOUND_REASON),
        (["readonly", "-a", "a=(%unread%)"], COMPOUND_REASON),
        (["export", "-a", "a=($v)"], COMPOUND_REASON),
        (["declare", "-a", "$n=($(x) 1)"], COMPOUND_REASON),
        (["declare", "-a", "b=(1 $(x))%unread%glob%"], COMPOUND_REASON),
        # A substitution that ends the value may print a `)` and the words Bash expands, so its marker is read.
        (["declare", "-a", "b=(1 %unread%"], COMPOUND_REASON),
        (["declare", "-a", "b=(1 %unread%3%"], COMPOUND_REASON),
        (["declare", "-a", "a=($\\\n(x))"], COMPOUND_REASON),
    ],
)
def test_each_refused_builtin_use_is_an_unread_program_naming_why(words: list[str], reason: str) -> None:
    assert unwrapped(words) == [f"{UNREAD_PROGRAM}{words[0]} {reason}"]
    # A wrapper's command is read as the command it runs, so a refused use behind one is refused there.
    assert unwrapped(["command", *words]) == words


@pytest.mark.parametrize(
    ("words", "runs"),
    [
        (["jobs", "-x", "git", "push"], ["git", "push"]),
        (["jobs", "-lx", "cd", "/x"], ["cd", "/x"]),
        (["jobs", "-x", "--", "cd", "/x"], ["cd", "/x"]),
        (["jobs", "-l"], []),
        (["jobs", "%1"], []),
        (["jobs", "--", "-x", "y"], []),
        (["jobs", "-q", "x"], [f"{UNREAD_PROGRAM}jobs -q"]),
    ],
)
def test_jobs_given_x_runs_the_command_its_operands_name_and_otherwise_none(words: list[str], runs: list[str]) -> None:
    assert unwrapped(words) == runs


def test_jobs_given_x_runs_its_command_in_bash_itself(tmp_path: Path) -> None:
    assert "jobs" in command_wrappers.OPTION_WRAPPERS
    assert runs_hidden_command("jobs -x touch M", tmp_path)
    assert unwrapped(builtin_words("jobs -x touch M", "jobs")) == ["touch", "M"]


def test_each_option_runner_s_reason_names_every_letter_that_refuses_it() -> None:
    for name, (letters, _) in command_wrappers.OPTION_RUNNERS.items():
        given = command_wrappers.REFUSED_BUILTINS[name].partition(":")[0]
        assert [letter for letter in letters if f"-{letter}" not in given] == [], name
    # compgen's -W expands its wordlist's substitutions, so its reason names it with -C and -F.
    assert command_wrappers.REFUSED_BUILTINS["compgen"].startswith("given -C or -F or -W:")
