"""The validation prerequisites: where each tool is found, its version, and its floor."""

from __future__ import annotations

import python_floor

import os
import re
import sys
import sysconfig
import tempfile
import unittest
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import file_presence
import json_reader
import json_writer
from git_worktrees import LIST_Z_GIT
from job_pool import Terminated, program_output, refuse_termination, run_process
from process_exit import stated_exit
from python_command_line import started_operands
from runtime_support import RUNTIME_NAMES, RUNTIME_TITLES
from shell_home import user_modules_environment
from text_lines import program_lines, text_lines
from validation_support import REPOSITORY_ROOT, continued_lines, find_fences, markdown_section, repository_files

from deployer import platform_support, render, tools, verify

# Commands whose program the commands reader cannot read, by the scope that starts them, and why.
COMMANDS_ALLOWED = {
    "shellcheck_job": "the ShellCheck runner starts the program its caller located",
    "shellcheck_output": "the ShellCheck runner for a check that reads its findings starts the program its caller "
    "located",
    "bash_syntax_job": "the Bash syntax runner starts the Bash its caller located",
    "ruff_job": "the ruff runner starts the program find_ruff located",
    "mypy_job": "the mypy runner starts the program find_mypy located",
    "read_tool_version": "runs the version probe of a prerequisite its finder located",
}


# The readers of a requirements file, which split it where pip does.
LINE_SPLIT_ALLOWED = {
    "requirements_problems": (
        "pip reads a requirements file's lines with str.splitlines, so a requirement is read where pip breaks its line"
    ),
    "locked_requirements": (
        "pip reads a requirements file's lines with str.splitlines, so a requirement is read where pip breaks its line"
    ),
    "lock_problems": (
        "pip reads a requirements file's lines with str.splitlines, so a requirement is read where pip breaks its line"
    ),
    "ToolchainPolicies.test_the_mutation_gate_installs_its_pinned_tools_and_nothing_else": (
        "pip reads a requirements file's lines with str.splitlines, so a requirement is read where pip breaks its line"
    ),
    "ToolchainPolicies.test_ci_exercises_each_floor": (
        "pip reads a requirements file's lines with str.splitlines, so a requirement is read where pip breaks its line"
    ),
}


PRESENCE_ALLOWED = {
    "read_module_version": (
        "None reads as a version it cannot tell, which the prerequisite check reports, never as a version that "
        "meets the floor"
    ),
}


def find_git_bash() -> str:
    found = platform_support.find_bash()
    if found:
        return found
    raise AssertionError(
        f"{platform_support.BASH_MISSING} {platform_support.BASH_NAME} is required for repository validation."
    )


def find_shellcheck() -> str | None:
    return platform_support.find_executable("shellcheck")


# PSScriptAnalyzer is a PowerShell module, so it is found through pwsh and versioned from its module manifest.
NEWEST_SCRIPT_ANALYZER = (
    "Get-Module -ListAvailable PSScriptAnalyzer | Sort-Object Version -Descending | "
    "Select-Object -First 1 -ExpandProperty Path"
)
# A manifest's ModuleVersion line, matched at the start of each line where PowerShell ends one.
MODULE_VERSION = re.compile(r"\s*ModuleVersion\s*=\s*['\"]([0-9.]+)['\"]", re.IGNORECASE)


def find_psscriptanalyzer() -> str | None:
    """The manifest of the newest PSScriptAnalyzer pwsh can load, or None when pwsh lists none.

    pwsh is given the data folder of the shell that started the run (shell_home.py), so it lists a module installed
    for the current user while a suite's git runs in a temporary home. Raises Terminated when pwsh was ended before it
    wrote anything, which says nothing about the module.
    """
    probe = [find_powershell(), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", NEWEST_SCRIPT_ANALYZER]
    result = program_output(probe, user_modules_environment(os.environ))
    refuse_termination(probe, result.returncode, result.output)
    lines = [line.strip() for line in program_lines(result.output) if line.strip()]
    found = lines[-1] if result.returncode == 0 and lines else ""
    return found if found.casefold().endswith(".psd1") else None


def read_module_version(manifest: str) -> tuple[int, ...] | None:
    """A PowerShell module's ModuleVersion, read from its manifest, which may be UTF-8 or UTF-16.

    A stated limit: a `ModuleVersion` whose value sits on a line after its `=`, which PowerShell accepts and no
    manifest the check reads writes, is not read, and is reported as a version it cannot tell.
    """
    try:
        data = Path(manifest).read_bytes()
    except OSError:
        return None
    # Either encoding reads a byte it cannot decode, such as the half of a character a truncated file ends with, as a
    # replacement character, so a manifest cut short reads as far as it goes.
    utf16 = data[:2] in (b"\xff\xfe", b"\xfe\xff")
    text = data.decode("utf-16" if utf16 else "utf-8-sig", "replace")
    # PowerShell ends a line at CR, LF, and CRLF, so each is read where it does.
    match = next((found for line in text_lines(text) if (found := MODULE_VERSION.match(line))), None)
    return tools.parse_version(match.group(1)) if match else None


def find_powershell() -> str:
    found = platform_support.find_executable("pwsh")
    if found:
        return found
    raise AssertionError("PowerShell 7 (pwsh) was not found in PATH. It is required for repository validation.")


def powershell_json(
    script: str, inputs: object, variable: str, failure: str, environment: Mapping[str, str] | None = None
) -> list[Any]:
    """The JSON list the last line of a PowerShell script's output holds, the script given inputs as JSON in a
    throwaway file whose path it finds in the environment variable named `variable`, beside `environment`.

    Every policy that asks PowerShell to read something runs it here, so each refuses a termination, an exit status
    other than 0, and output that is not a list the same way. Raises Terminated when pwsh was ended before it wrote
    anything, and AssertionError opening with `failure`, the exit status, and the output otherwise.
    """
    command = [find_powershell(), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script]
    with tempfile.TemporaryDirectory(prefix="powershell-json-") as directory:
        request = Path(directory) / "inputs.json"
        json_writer.write(request, inputs)
        result = program_output(command, {**(environment or {}), variable: str(request)})
    refuse_termination(command, result.returncode, result.output)
    lines = [line for line in program_lines(result.output) if line.strip()]
    try:
        found = json_reader.loads(lines[-1]) if result.returncode == 0 and lines else None
    except json_reader.CONTENT_ERRORS:
        found = None
    if not isinstance(found, list):
        raise AssertionError(f"{failure} (exit code {stated_exit(result.returncode)}):\n{result.output}")
    return found


# Concise output names one file per line instead of printing each diff, and no cache is written into the tree. Given a
# folder, ruff passes over each file a gitignore names, the home's and a .ignore above the repository included, so a
# setting outside the repository could keep a file from being checked; ruff reads every file under its targets.
RUFF_OPTIONS = ("--output-format", "concise", "--no-cache", "--no-respect-gitignore")
# mypy resolves an import through MYPYPATH ahead of mypy_path, so a stub in a folder it names could stand in for a
# module the repository checks; mypy reads only the paths the configuration names.
MYPY_ENVIRONMENT = {"MYPYPATH": ""}


def shellcheck_job(shellcheck: str, *arguments: str) -> None:
    """Run ShellCheck on `arguments` as a job, reading no rc file and no SHELLCHECK_OPTS; run_process says how a
    failure is raised."""
    run_process(render.shellcheck_command(shellcheck, *arguments), render.SHELLCHECK_ENVIRONMENT)


def shellcheck_output(shellcheck: str, *arguments: str) -> platform_support.ToolResult:
    """Run ShellCheck on `arguments` as a job does, reading no rc file and no SHELLCHECK_OPTS, for a caller that reads
    its findings; program_output says what it gives."""
    return program_output(render.shellcheck_command(shellcheck, *arguments), render.SHELLCHECK_ENVIRONMENT)


def bash_syntax_job(bash: str, path: str) -> None:
    """Parse a Bash file with `bash -n` as a job, running none of it."""
    run_process([bash, "-n", path])


def ruff_job(ruff: str, subcommand: Sequence[str], targets: Sequence[str], cwd: Path) -> None:
    """Run a ruff subcommand on targets from cwd as a job, reading every file under them."""
    run_process([ruff, *subcommand, *RUFF_OPTIONS, *targets], cwd=cwd)


def mypy_job(mypy: str, configuration: Path, arguments: Sequence[str], cwd: Path) -> None:
    """Run mypy from cwd as a job, with the one configuration given and no MYPYPATH."""
    run_process([mypy, "--config-file", str(configuration), *arguments], MYPY_ENVIRONMENT, cwd=cwd)


def find_ruff() -> str | None:
    """ruff from this interpreter, where requirements/requirements-dev.txt installs it even when its scripts are not on
    PATH."""
    try:
        from ruff.__main__ import find_ruff_bin  # type: ignore[import-untyped]  # ruff ships no type information

        found: str = find_ruff_bin()
        return found
    except (ImportError, FileNotFoundError):
        return platform_support.find_executable("ruff")


def find_mypy() -> str | None:
    """mypy from this interpreter's scripts directory, where requirements/requirements-dev.txt installs it, or else from
    PATH."""
    scripts = sysconfig.get_path("scripts")
    return platform_support.find_on_path("mypy", scripts) or platform_support.find_executable("mypy")


def find_pytest() -> str | None:
    """pytest from this interpreter's scripts directory, where requirements/requirements-dev.txt installs it, or else
    from PATH. The runner starts it as `python -m pytest`, so this interpreter's copy is the one whose version counts.
    """
    scripts = sysconfig.get_path("scripts")
    return platform_support.find_on_path("pytest", scripts) or platform_support.find_executable("pytest")


PREREQUISITES: tuple[tuple[str, str, Callable[[], str | None]], ...] = (
    (platform_support.BASH_NAME, platform_support.BASH_NAME, find_git_bash),
    ("ShellCheck", "ShellCheck", find_shellcheck),
    ("PSScriptAnalyzer", "PSScriptAnalyzer", find_psscriptanalyzer),
    ("PowerShell 7 (pwsh)", "PowerShell", find_powershell),
    ("ruff", "ruff", find_ruff),
    ("mypy", "mypy", find_mypy),
    ("pytest", "pytest", find_pytest),
)


def missing_prerequisites(
    prerequisites: tuple[tuple[str, str, Callable[[], str | None]], ...] = PREREQUISITES,
) -> list[str]:
    """Describe every required tool that cannot be found, with its install hint."""
    missing: list[str] = []
    for label, hint_key, finder in prerequisites:
        try:
            found = finder()
        except AssertionError:
            found = None
        except Terminated as exc:
            missing.append(f"  - {label}: could not be looked for, because {exc}; run validation again")
            continue
        if not found:
            missing.append(f"  - {label}: {platform_support.install_hint(hint_key)}")
    return missing


# The oldest release of each validation tool the suite is known to work with. docs/dependency-updates.md owns these. CI
# installs PSScriptAnalyzer, ruff, mypy, and pytest at their floors on every leg, Python at the newest release of its
# floor's minor version, and ShellCheck at its floor on every leg: Chocolatey's on the Windows legs, and on the Linux
# and macOS legs the pinned release's own archive, checked against its pinned digest. PowerShell 7 and Bash arrive
# unpinned with each runner image, and the macOS legs install Homebrew's Bash. The shell scripts need no Bash 4, but the
# suites hold ejryan89-skill-core's bash_syntax.py to the Bash validation finds, and the reader reads
# Bash as 5.2 and later do, where macOS's own /bin/bash is 3.2. ruff's, mypy's, and pytest's floors are their pins in
# requirements/requirements-dev.txt, because a newer release can change the formatting style, report new errors, or
# collect and report tests differently in an unchanged tree.
DEPENDENCY_DOC = "docs/dependency-updates.md"
VALIDATION_FLOORS: dict[str, tuple[int, ...]] = {
    "Python": python_floor.MINIMUM_PYTHON,
    platform_support.BASH_NAME: (5, 2),
    "ShellCheck": (0, 9, 0),
    "PSScriptAnalyzer": (1, 25, 0),
    "PowerShell 7 (pwsh)": (7, 0),
    "ruff": (0, 17, 8),
    "mypy": (2, 5, 0),
    "pytest": (9, 2, 0),
}


# The Python packages validation and CI take from PyPI, which "Development dependencies" in the dependency document
# lists, and no others. hypothesis is a library the generated-test suites import, not a tool validation starts, so it
# has no floor in VALIDATION_FLOORS and no install hint: a suite run without it fails on the import, which names it.
DEVELOPMENT_PACKAGES = ("ruff", "mypy", "pytest", "hypothesis")
# The packages only the mutation gate's workflow installs, from requirements/requirements-mutation.txt, beside those:
# mutmut, which makes the mutants, and coverage.py, which measures which suites reach each line.
MUTATION_PACKAGES = ("mutmut", "coverage")
REQUIREMENT_PIN = re.compile(r"(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)==(?P<version>[0-9][0-9A-Za-z.+!-]*)")
# Each set's hand-edited input, and the lock pip-tools compiles from it, which pins every package the set installs,
# transitive ones included, each with the sha256 hash of every file PyPI holds for its version. CI installs a lock with
# --require-hashes, so nothing it does not pin, and no file whose hash it does not hold, is installed. The mutation
# input takes the development input whole and the development lock as a constraint, so its lock is the mutation job's
# one install, and a package both locks hold is pinned alike in each. The inputs and locks sit in one folder, from which
# pip reads an include and pip-tools and Dependabot compile a lock, so the includes and each lock's header and comments
# name the files from there.
REQUIREMENTS_FOLDER = "requirements"
DEVELOPMENT_INPUT = f"{REQUIREMENTS_FOLDER}/requirements-dev.in"
DEVELOPMENT_LOCK = f"{REQUIREMENTS_FOLDER}/requirements-dev.txt"
MUTATION_INPUT = f"{REQUIREMENTS_FOLDER}/requirements-mutation.in"
MUTATION_LOCK = f"{REQUIREMENTS_FOLDER}/requirements-mutation.txt"
MUTATION_INCLUDES = (f"-r {Path(DEVELOPMENT_INPUT).name}", f"-c {Path(DEVELOPMENT_LOCK).name}")
LOCK_HASH = re.compile(r"--hash=sha256:[0-9a-f]{64}")
# Each locked package that needs another on Windows alone, which a lock compiled on another platform leaves out.
WINDOWS_REQUIREMENTS = {"pytest": "colorama"}
# How CI runs pip: every download checked against the lock's hashes, and no source distribution, whose build would
# run its own code where a Python has no wheel.
HASH_CHECKED_INSTALL = "--require-hashes --only-binary :all:"


@dataclass(frozen=True)
class Locked:
    """One package a lock pins: its version and the hashes pip accepts for it."""

    version: str
    hashes: frozenset[str]


def package_name(name: str) -> str:
    """A package's name as PyPI compares it, so `Typing_Extensions` and `typing-extensions` are one package."""
    return re.sub(r"[-_.]+", "-", name).lower()


def requirements_problems(text: str, packages: tuple[str, ...], includes: tuple[str, ...] = ()) -> list[str]:
    """Every line of a requirements input that is not a comment, a blank line, one of `includes` as written, or
    `name==version` for one of `packages`, so an unpinned package, another index, another included file, or an
    install from a repository fails, and every package it does not pin exactly once."""
    problems: list[str] = []
    pinned: list[str] = []
    for number, line in enumerate(text.splitlines(), start=1):
        content = line.strip()
        if not content or content.startswith("#") or content in includes:
            continue
        match = REQUIREMENT_PIN.fullmatch(content)
        if match is None or match.group("name") not in packages:
            problems.append(f"line {number} is not name==version for one of {list(packages)}: {content!r}")
        else:
            pinned.append(match.group("name"))
    problems += [
        f"{package} is pinned {pinned.count(package)} times, not once"
        for package in packages
        if pinned.count(package) != 1
    ]
    return problems


def locked_requirements(text: str) -> tuple[dict[str, Locked], list[str]]:
    """Each package a lock pins, by name, and every requirement in it that is not `name==version` with sha256 hashes
    and nothing else: an unhashed or unpinned package, a marker, an option, an included file, or an install from a URL
    fails, and so does a package pinned twice or a hash listed twice for one package. A requirement continues across
    lines that end in a backslash; a comment line, such as pip-tools' `# via` lines between two requirements, is
    skipped."""
    requirements: list[str] = []
    parts: list[str] = []
    for line in text.splitlines():
        content = line.strip()
        if not content or content.startswith("#"):
            continue
        parts.append(content.removesuffix("\\").strip())
        if not content.endswith("\\"):
            requirements.append(" ".join(parts))
            parts = []
    if parts:
        requirements.append(" ".join(parts))
    locked: dict[str, Locked] = {}
    problems: list[str] = []
    for requirement in requirements:
        pin, *options = requirement.split()
        match = REQUIREMENT_PIN.fullmatch(pin)
        if match is None or not options or not all(LOCK_HASH.fullmatch(option) for option in options):
            problems.append(f"{requirement!r} is not name==version with sha256 hashes and nothing else")
            continue
        name = package_name(match.group("name"))
        if name in locked:
            problems.append(f"{name} is locked more than once")
        if len(options) != len(set(options)):
            problems.append(f"{name} lists a hash more than once")
        locked[name] = Locked(match.group("version"), frozenset(options))
    return locked, problems


def lock_problems(lock: str, inputs: str, shared: Mapping[str, Locked] | None = None) -> list[str]:
    """Report a lock that holds a requirement locked_requirements refuses, that pins a package its inputs pin at
    another version or not at all, that leaves out what a package it holds needs on Windows, or that pins a package
    `shared` locks at another version or with other hashes."""
    locked, problems = locked_requirements(lock)
    for line in inputs.splitlines():
        match = REQUIREMENT_PIN.fullmatch(line.strip())
        if match is None:
            continue
        name, version = package_name(match.group("name")), match.group("version")
        if name not in locked:
            problems.append(f"the input pins {name}=={version}, which the lock does not hold")
        elif locked[name].version != version:
            problems.append(f"the input pins {name}=={version}, which the lock pins at {locked[name].version}")
    problems += [
        f"the lock holds {name}, which needs {needed} on Windows, and not {needed}, as a lock compiled elsewhere "
        f"leaves it out: copy its entry back, as {DEPENDENCY_DOC} says"
        for name, needed in WINDOWS_REQUIREMENTS.items()
        if name in locked and needed not in locked
    ]
    for name, entry in (shared or {}).items():
        if locked.get(name) != entry:
            problems.append(f"{name} is not locked as the development lock locks it, at {entry.version} and its hashes")
    return problems


# A word that runs pip: pip, pip3, or pip3.11, as a name or the last part of a path, with or without .exe, as in
# `python -m pip`, `pip3`, or `uv pip`.
PIP_PROGRAM = re.compile(r"(?:.*[/\\])?pip(?:3(?:\.\d+)*)?(?:\.exe)?", re.IGNORECASE)
# The module Python's -m starts pip as, joined to -m, as `python -mpip`, or as the next word. A word is read with the
# quotes that open or close it taken off, not a quote inside it, so `-m"pip"` and `-m'pip'`, which a shell runs as
# -mpip, start no pip this reads, a stated limit no workflow or fence writes.
PIP_MODULE = "pip"
# What ends one command and starts the next on a line, in Bash and PowerShell: a list operator, a pipe, or `;`.
COMMAND_BREAK = re.compile(r"&&|\|\||[;|&]")


# pip's commands, as pip's own `pip help` lists them, and those of them that may resolve or fetch a distribution, each
# read as an install, which must be the pinned one.
PIP_SUBCOMMANDS = frozenset(
    {"install", "lock", "download", "uninstall", "freeze", "inspect", "list", "show", "check", "config", "search"}
    | {"cache", "index", "wheel", "hash", "completion", "debug", "help"}
)
PIP_RESOLVING_SUBCOMMANDS = frozenset({"install", "lock", "download", "wheel"})
# pip's general options, which stand before its command, as `pip help` lists them: those that take a value, as the next
# word or after =, and those that take none, the short ones also clustered behind one dash, as -qq.
PIP_VALUED_OPTIONS = frozenset(
    {"--python", "--log", "--keyring-provider", "--proxy", "--retries", "--timeout", "--exists-action"}
    | {"--trusted-host", "--cert", "--client-cert", "--cache-dir", "--use-feature", "--use-deprecated"}
    | {"--resume-retries"}
)
PIP_FLAG_OPTIONS = frozenset(
    {"-h", "--help", "--debug", "--isolated", "--require-virtualenv", "-v", "--verbose", "-V", "--version", "-q"}
    | {"--quiet", "--no-input", "--no-proxy-env", "--no-cache-dir", "--disable-pip-version-check", "--no-color"}
)
PIP_SHORT_FLAGS = frozenset(option[1] for option in PIP_FLAG_OPTIONS if len(option) == len("-q"))


def _runs_install(words: list[str]) -> bool:
    """Whether a pip given these words may resolve or fetch a distribution: a command of PIP_RESOLVING_SUBCOMMANDS
    among them, or, past pip's general options and the values they take, a command pip does not list; or a general
    option pip does not list, whose value pip may take, which fails closed. A pip given no words, or only general
    options, runs no command."""
    words = [word.strip("'\"") for word in words]
    if PIP_RESOLVING_SUBCOMMANDS.intersection(words):
        return True
    index = 0
    while index < len(words):
        word = words[index]
        name, equals, _ = word.partition("=")
        if name in PIP_VALUED_OPTIONS:
            index += 1 if equals else 2
        elif word in PIP_FLAG_OPTIONS or (
            len(word) > 1 and word.startswith("-") and not word.startswith("--") and set(word[1:]) <= PIP_SHORT_FLAGS
        ):
            index += 1
        elif word.startswith("-"):
            return True
        else:
            return word not in PIP_SUBCOMMANDS
    return False


def pip_installs(workflow: str) -> list[tuple[int, list[str], str]]:
    """Each command of a workflow that runs pip as an install, as _runs_install reads its words, as the number of its
    first line, the words after the pip, or after the -m that starts it, as started_operands reads one, and the
    command, however its options and spacing fall, onto however many lines a trailing backslash or backtick continues
    it, and wherever among the commands a list operator, a pipe, or `;` joins on one line it stands."""
    found: list[tuple[int, list[str], str]] = []
    for number, line in continued_lines(workflow):
        for command in COMMAND_BREAK.split(line):
            words = command.split()
            unquoted = [word.strip("'\"") for word in words]
            starts = [index + 1 for index, word in enumerate(unquoted) if PIP_PROGRAM.fullmatch(word)]
            if (module := started_operands(unquoted, PIP_MODULE)) is not None:
                starts.append(module)
            for start in sorted(starts):
                if _runs_install(words[start:]):
                    found.append((number, words[start:], command))
                    break
    return found


# pip reads its options with optparse, which takes a long option by any prefix that names it alone and a short option's
# value attached or as the next word, after any short flags clustered before it. --requirement shares `--require` with
# --require-hashes and --require-virtualenv, so a prefix names it alone from `--requirem` on, and a shorter one is
# ambiguous, which pip refuses. Of pip install's short options, these take a value, which ends a cluster.
REQUIREMENT_OPTION = "--requirement"
REQUIREMENT_PREFIX = "--requirem"
PIP_SHORT_VALUES = frozenset("cefirt")


def _clustered_requirement(word: str) -> tuple[str, str] | None:
    """The short flags before a cluster's -r and the value attached after it, or None when no -r is in the cluster
    before an option that takes the rest of the word as its value."""
    for index, letter in enumerate(word[1:], start=1):
        if letter == "r":
            return word[:index], word[index + 1 :]
        if letter in PIP_SHORT_VALUES:
            return None
    return None


def install_words(words: list[str]) -> list[str]:
    """The words after a pip, unquoted, with each requirements file named in a form optparse reads written as
    `-r <file>`: `-r<file>`, `--requirement=<file>`, a prefix of --requirement that names it alone, with its value
    attached or after it, and -r after short flags clustered before it, as `-qr <file>` writes it."""
    read: list[str] = []
    for word in (word.strip("'\"") for word in words):
        name, equals, value = word.partition("=")
        if name.startswith(REQUIREMENT_PREFIX) and REQUIREMENT_OPTION.startswith(name):
            read += ["-r", value] if equals else ["-r"]
        elif word.startswith("-") and not word.startswith("--") and (cut := _clustered_requirement(word)) is not None:
            flags, attached = cut
            read += [flags] if flags != "-" else []
            read += ["-r", attached] if attached else ["-r"]
        else:
            read.append(word)
    return read


def names_requirements(words: list[str]) -> bool:
    """Whether the words after a pip name a requirements file, in any form install_words reads, or by a prefix of
    --requirement too short to name it alone, which pip refuses but which a reader must not take for no file."""
    names = (word.strip("'\"").partition("=")[0] for word in words)
    return "-r" in install_words(words) or any(
        name.startswith("--") and len(name) > 2 and REQUIREMENT_OPTION.startswith(name) for name in names
    )


def checks_hashes(words: list[str], locks: tuple[str, ...]) -> bool:
    """Whether the words after a pip read `install --require-hashes --only-binary :all:` and then only `-r <lock>` for
    one of `locks`, each requirements file in any form install_words reads."""
    words = install_words(words)
    flags = ["install", *HASH_CHECKED_INSTALL.split()]
    files = words[len(flags) :]
    pairs = list(zip(files[::2], files[1::2], strict=False))
    return (
        words[: len(flags)] == flags
        and bool(pairs)
        and not len(files) % 2
        and all(flag == "-r" and path in locks for flag, path in pairs)
    )


def hash_install_problems(workflow: str, locks: tuple[str, ...]) -> list[str]:
    """Report each line of a workflow whose pip command, which may resolve or fetch a distribution as pip_installs
    reads one, does not check hashes, may build a source distribution, or installs anything but a lock: pip must be
    followed by `install --require-hashes --only-binary :all:` and then only `-r <lock>` for one of `locks`, so a
    workflow with no locks may run no such pip command at all."""
    return [
        f"line {number} does not install only {list(locks)} with {HASH_CHECKED_INSTALL}: {line.strip()!r}"
        for number, words, line in pip_installs(workflow)
        if not checks_hashes(words, locks)
    ]


DEVELOPMENT_HEADING = "## Development environment"
LINUX_VALIDATION_HEADING = "### Validating on Linux"
# The virtual environment .github/CONTRIBUTING.md installs the development dependencies into on macOS and Linux, and
# the Debian and Ubuntu package that ships Python's venv module apart from Python.
VENV_FOLDER = "~/.venvs/coding-agent-skills"
VENV_MODULE_PACKAGE = "python3-venv"


def venv_route(section: str) -> list[str]:
    """The commands a section's fences run, in order, to install the development dependencies into VENV_FOLDER: each
    `&&`-joined command that names the folder, and, from a package install that names VENV_MODULE_PACKAGE among others,
    that install with its options and VENV_MODULE_PACKAGE alone."""
    lines = text_lines(section)
    route: list[str] = []
    for fence in find_fences(lines):
        for index in fence.body():
            for command in (part.strip() for part in lines[index].split("&&")):
                words = command.split()
                if VENV_FOLDER in command:
                    route.append(command)
                elif VENV_MODULE_PACKAGE in words and "install" in words:
                    start = words.index("install") + 1
                    options = [word for word in words[start:] if word.startswith("-")]
                    route.append(" ".join([*words[:start], *options, VENV_MODULE_PACKAGE]))
    return route


def fence_install_problems(markdown: str, locks: tuple[str, ...]) -> list[str]:
    """Report each pip install in a Markdown fence that installs from a requirements file other than as CI installs
    a lock, so a documented install of a lock checks hashes and builds no source distribution, as hash_install_problems
    holds a workflow's. A fence's pip install that names no requirements file, such as one of pip-tools, is not
    one."""
    lines = text_lines(markdown)
    body = {index + 1 for fence in find_fences(lines) for index in fence.body()}
    return [
        f"line {number} does not install only {list(locks)} with {HASH_CHECKED_INSTALL}: {line.strip()!r}"
        for number, words, line in pip_installs(markdown)
        if number in body and names_requirements(words) and not checks_hashes(words, locks)
    ]


def floor_copy_problems(text: str, pattern: str, floor: str) -> list[str]:
    """Report a document that names no copy of a floor where `pattern`, whose one group is the version, finds it, and
    each copy that names a version other than the floor."""
    found = re.findall(pattern, text)
    if not found:
        return [f"no copy of the floor matches {pattern!r}"]
    return [f"{version} is named where the floor is {floor}" for version in found if version != floor]


def read_tool_version(path: str) -> tuple[int, ...] | None:
    if path.casefold().endswith(".psd1"):
        return read_module_version(path)
    result = program_output([path, "--version"])
    return tools.parse_version(result.output) if result.returncode == 0 else None


def tool_versions(
    prerequisites: tuple[tuple[str, str, Callable[[], str | None]], ...] = PREREQUISITES,
    read_version: Callable[[str], tuple[int, ...] | None] = read_tool_version,
) -> dict[str, tuple[int, ...] | None]:
    """The version of each required tool that is found, or None where it cannot be read."""
    versions: dict[str, tuple[int, ...] | None] = {}
    for label, _, finder in prerequisites:
        try:
            found = finder()
        except (AssertionError, Terminated):  # missing_prerequisites reports either
            found = None
        if found:
            versions[label] = read_version(found)
    return versions


def outdated_prerequisites(versions: dict[str, tuple[int, ...] | None], python: tuple[int, ...]) -> list[str]:
    """Describe every found tool older than its floor, or whose version cannot be read, with its install hint."""
    hints = {label: hint_key for label, hint_key, _ in PREREQUISITES}
    found = {"Python": python, **versions}
    outdated: list[str] = []
    for label, floor in VALIDATION_FLOORS.items():
        if label not in found:
            continue
        version = found[label]
        if version is not None and version >= floor:
            continue
        # The install hint only of a tool reported, so a tool at its floor needs none.
        hint = f": {platform_support.install_hint(hints[label])}" if label in hints else ""
        if version is None:
            outdated.append(
                f"  - {label}: its version could not be read; the floor is {tools.format_version(floor)} in "
                f"{DEPENDENCY_DOC}{hint}"
            )
        elif version < floor:
            outdated.append(
                f"  - {label} {tools.format_version(version)} is older than the floor "
                f"{tools.format_version(floor)} in {DEPENDENCY_DOC}{hint}"
            )
    return outdated


def report_prerequisite_problems(versions: dict[str, tuple[int, ...] | None]) -> bool:
    missing = missing_prerequisites()
    outdated = outdated_prerequisites(versions, tools.python_version())
    if missing:
        print("Repository validation cannot run; required tools were not found:", file=sys.stderr)
        for line in missing:
            print(line, file=sys.stderr)
    if outdated:
        print("Repository validation cannot run; required tools are older than their floors:", file=sys.stderr)
        for line in outdated:
            print(line, file=sys.stderr)
    if missing or outdated:
        for line in platform_support.INSTALL_HELP:
            print(line, file=sys.stderr)
    return bool(missing or outdated)


# Homebrew commands that install a package by naming it, the current form and the retired `brew cask install` alike,
# each followed by the rest of its command: up to a list operator, a pipe, or a Markdown cell or code span's end.
BREW_INSTALL = re.compile(r"\bbrew\s+(?:cask\s+)?(?:install|reinstall|upgrade)\b(?P<arguments>[^\n|`;&]*)")
# The packages Homebrew no longer has, as a brew command names them, bare or by their tap. Homebrew dropped its
# PowerShell cask, and with no formula of that name a bare `brew install powershell` fails the same way; the preview
# cask that remains installs pwsh-preview, which the deployer and the skills never look for.
REMOVED_BREW_PACKAGES = {"powershell": "install Microsoft's .pkg from PowerShell's GitHub releases instead"}


def removed_install_problems(text: str) -> list[str]:
    """Report each command in `text` that installs, with Homebrew, a package REMOVED_BREW_PACKAGES names: a document,
    an install hint, or a workflow that holds one sends a person or a runner to a command that fails. A line a backslash
    continues is read with the next, as the shell reads it, and reported by its first line; a backtick is not read as a
    continuation, since a Markdown line ends with one wherever it ends with a code span."""
    problems: list[str] = []
    for number, line in continued_lines(text, "\\"):
        for match in BREW_INSTALL.finditer(line):
            for word in match["arguments"].split():
                package = word.strip("'\"").rsplit("/", 1)[-1]
                if package in REMOVED_BREW_PACKAGES:
                    problems.append(
                        f"line {number}: {match.group(0).strip()!r} installs Homebrew's {package}, which Homebrew no "
                        f"longer has; {REMOVED_BREW_PACKAGES[package]}"
                    )
    return problems


# The one documented copy of tools.TESTED_PLATFORMS, in docs/installation.md, cell by cell, and the README's platform
# rows, each of which says its platform's tested variants in tools.tested_text's words.
TESTED_PLATFORMS_HEADING = "### Tested platforms"
TESTED_COLUMNS = ("Platform", "Machine", "Python", "Build floor")
TESTED_CELLS: tuple[Callable[[tools.PlatformEntry], str], ...] = (
    tools.machines_text,
    tools.bits_text,
    tools.floor_text,
)
README_PLATFORMS_HEADING = "## Supported platforms and runtimes"
TESTED_PLATFORMS_LINK = "([Tested platforms](docs/installation.md#tested-platforms))"


NO_TESTED_PLATFORMS = "tools.TESTED_PLATFORMS declares no platform, so no document could be measured against it"


def _table_cells(row: str) -> list[str]:
    """A table row's cells, for a table whose cells hold no escaped pipe, as the tested platforms' do."""
    return [cell.strip() for cell in row.strip().strip("|").split("|")]


def platform_table_problems(text: str, entries: Sequence[tools.PlatformEntry]) -> list[str]:
    """Each way the "Tested platforms" table of `text`, an installation guide, differs from `entries`: a header other
    than TESTED_COLUMNS, a platform with no row or with two, a cell its column's renderer words otherwise, or a row
    naming no platform the deployer runs on."""
    if not entries:
        return [NO_TESTED_PLATFORMS]
    section = markdown_section(text, TESTED_PLATFORMS_HEADING)
    if section is None:
        return [f"there is no {TESTED_PLATFORMS_HEADING!r} section to hold tools.TESTED_PLATFORMS"]
    rows = [_table_cells(line) for line in text_lines(section) if line.startswith("|")]
    if len(rows) < 2 or tuple(rows[0]) != TESTED_COLUMNS:
        return [f"the {TESTED_PLATFORMS_HEADING!r} table's columns are not {' | '.join(TESTED_COLUMNS)}"]
    body = rows[2:]
    problems: list[str] = []
    names = {platform_support.SUPPORTED_PLATFORMS[entry.platform]: entry for entry in entries}
    for name, entry in names.items():
        found = [row for row in body if row[0] == name]
        if len(found) != 1:
            problems.append(f"{name} has {len(found)} rows in the table, where tools.TESTED_PLATFORMS declares one")
            continue
        [row] = found
        if len(row) != len(TESTED_COLUMNS):
            problems.append(f"{name}'s row has {len(row)} cells, not one per column")
            continue
        for column, cell, renderer in zip(TESTED_COLUMNS[1:], row[1:], TESTED_CELLS, strict=True):
            if cell != renderer(entry):
                problems.append(
                    f"{name}'s {column} cell says {cell!r}, where tools.TESTED_PLATFORMS says {renderer(entry)!r}"
                )
    problems += [
        f"the table's row for {row[0]!r} names no platform the deployer runs on" for row in body if row[0] not in names
    ]
    return problems


def readme_platform_problems(text: str, entries: Sequence[tools.PlatformEntry]) -> list[str]:
    """Each platform whose row of the README's platform table, the one row that opens with its name, does not say
    `Supported, <its tested variants> (<the link to the guide's table>)` in tools.tested_text's words."""
    if not entries:
        return [NO_TESTED_PLATFORMS]
    section = markdown_section(text, README_PLATFORMS_HEADING)
    if section is None:
        return [f"there is no {README_PLATFORMS_HEADING!r} section to state the tested platforms"]
    rows = [line for line in text_lines(section) if line.startswith("|")]
    problems: list[str] = []
    for entry in entries:
        name = platform_support.SUPPORTED_PLATFORMS[entry.platform]
        found = [row for row in rows if _table_cells(row)[0].split(",")[0] == name]
        stated = f"Supported, {tools.tested_text(entry)} {TESTED_PLATFORMS_LINK}"
        if len(found) != 1:
            problems.append(f"{name} has {len(found)} rows in the README's platform table, not one")
        elif not _table_cells(found[0])[1].startswith(stated):
            problems.append(f"{name}'s README row does not open with {stated!r}")
    return problems


class ToolchainPolicies(unittest.TestCase):
    def test_validation_floors_are_the_documented_versions(self) -> None:
        self.assertIn(platform_support.BASH_NAME, ("Git Bash", "Bash"))
        self.assertEqual(
            {
                "Python": (3, 14, 0),
                platform_support.BASH_NAME: (5, 2),
                "ShellCheck": (0, 9, 0),
                "PSScriptAnalyzer": (1, 25, 0),
                "PowerShell 7 (pwsh)": (7, 0),
                "ruff": (0, 17, 8),
                "mypy": (2, 5, 0),
                "pytest": (9, 2, 0),
            },
            VALIDATION_FLOORS,
        )
        document = (REPOSITORY_ROOT / DEPENDENCY_DOC).read_text(encoding="utf-8")
        for row in (
            "| Python | 3.14.0 |",
            "| Git Bash, or Bash on Linux and macOS | 5.2 |",
            "| ShellCheck | 0.9.0 |",
            "| PSScriptAnalyzer | 1.25.0 |",
            "| PowerShell 7 (`pwsh`) | 7.0 |",
            "| ruff | 0.17.8 |",
            "| mypy | 2.5.0 |",
            "| pytest | 9.2.0 |",
        ):
            with self.subTest(row=row):
                self.assertIn(row, document)

    def test_the_mutation_gate_installs_its_pinned_tools_and_nothing_else(self) -> None:
        requirements = (REPOSITORY_ROOT / MUTATION_INPUT).read_text(encoding="utf-8")
        self.assertEqual(
            ["mutmut==3.10.0", "coverage==7.18.0"], [line for line in requirements.splitlines() if "==" in line]
        )
        self.assertEqual(("mutmut", "coverage"), MUTATION_PACKAGES)
        self.assertEqual(("-r requirements-dev.in", "-c requirements-dev.txt"), MUTATION_INCLUDES)
        self.assertEqual([], requirements_problems(requirements, MUTATION_PACKAGES, MUTATION_INCLUDES))
        document = (REPOSITORY_ROOT / DEPENDENCY_DOC).read_text(encoding="utf-8")
        self.assertIn("| mutmut | 3.10.0 | `requirements/requirements-mutation.in` |", document)
        self.assertIn("| coverage.py | 7.18.0 | `requirements/requirements-mutation.in` |", document)

    def test_every_package_installed_is_locked_with_hashes_and_installed_with_hash_checking(self) -> None:
        self.assertEqual(
            (
                "requirements/requirements-dev.in",
                "requirements/requirements-dev.txt",
                "requirements/requirements-mutation.in",
                "requirements/requirements-mutation.txt",
            ),
            (DEVELOPMENT_INPUT, DEVELOPMENT_LOCK, MUTATION_INPUT, MUTATION_LOCK),
        )
        development = (REPOSITORY_ROOT / DEVELOPMENT_INPUT).read_text(encoding="utf-8")
        development_lock = (REPOSITORY_ROOT / DEVELOPMENT_LOCK).read_text(encoding="utf-8")
        self.assertEqual([], lock_problems(development_lock, development))
        locked, _ = locked_requirements(development_lock)
        mutation = (REPOSITORY_ROOT / MUTATION_INPUT).read_text(encoding="utf-8")
        mutation_lock = (REPOSITORY_ROOT / MUTATION_LOCK).read_text(encoding="utf-8")
        self.assertEqual([], lock_problems(mutation_lock, development + mutation, locked))
        # Every workflow is read, and one that installs no lock may run no pip install.
        expected = {
            "validate.yml": (("requirements/requirements-dev.txt",), 3),
            # The select job, each leg's reach job, and each leg's job of mutants.
            "mutation.yml": (("requirements/requirements-mutation.txt",), 5),
            "python-diagnostics.yml": (("requirements/requirements-dev.txt",), 1),
        }
        workflows = file_presence.matching(REPOSITORY_ROOT / ".github" / "workflows", "*.y*ml")
        self.assertLessEqual(set(expected), {workflow.name for workflow in workflows})
        for workflow in workflows:
            locks, installs = expected.get(workflow.name, ((), 0))
            with self.subTest(workflow=workflow.name):
                text = workflow.read_text(encoding="utf-8")
                self.assertEqual(installs, len(pip_installs(text)))
                self.assertEqual([], hash_install_problems(text, locks))

    def test_every_documented_install_of_a_lock_checks_hashes_as_ci_does(self) -> None:
        locks = (DEVELOPMENT_LOCK, MUTATION_LOCK)
        documented: set[str] = set()
        for path in repository_files(REPOSITORY_ROOT):
            if path.suffix != ".md":
                continue
            name = path.relative_to(REPOSITORY_ROOT).as_posix()
            text = path.read_text(encoding="utf-8")
            with self.subTest(document=name):
                self.assertEqual([], fence_install_problems(text, locks))
            # With no lock allowed, each install from a requirements file in a fence is reported, so this counts them.
            if fence_install_problems(text, ()):
                documented.add(name)
        self.assertLessEqual({".github/CONTRIBUTING.md", DEPENDENCY_DOC}, documented)
        # The command validation prints for a missing or outdated development dependency, each one with a floor,
        # installs the lock the same way, on each platform.
        for hints in (
            platform_support.WINDOWS_INSTALL_HINTS,
            platform_support.LINUX_INSTALL_HINTS,
            platform_support.MACOS_INSTALL_HINTS,
        ):
            for package in (package for package in DEVELOPMENT_PACKAGES if package in VALIDATION_FLOORS):
                with self.subTest(hint=hints[package]):
                    self.assertEqual(1, len(pip_installs(hints[package])))
                    self.assertEqual([], hash_install_problems(hints[package], (DEVELOPMENT_LOCK,)))

    def test_each_unix_development_install_hint_runs_contributings_virtual_environment_commands(self) -> None:
        # Homebrew's, Debian's, and Ubuntu's Pythons refuse a pip install as an externally managed environment (PEP
        # 668), so on macOS and Linux the hint validation prints for a missing or outdated development dependency runs
        # the route the section of .github/CONTRIBUTING.md it names gives, in order, taken from that section's fences
        # rather than restated here: on Linux, the install of the venv module Debian and Ubuntu ship apart first.
        contributing = (REPOSITORY_ROOT / ".github" / "CONTRIBUTING.md").read_text(encoding="utf-8")
        linux = markdown_section(contributing, LINUX_VALIDATION_HEADING) or ""
        development = markdown_section(contributing, DEVELOPMENT_HEADING) or ""
        # The macOS route is the development section's own, before the Linux section it holds.
        macos = development.split(LINUX_VALIDATION_HEADING, 1)[0]
        for name, section, hints in (
            ("Linux", linux, platform_support.LINUX_INSTALL_HINTS),
            ("macOS", macos, platform_support.MACOS_INSTALL_HINTS),
        ):
            route = venv_route(section)
            # The route holds the environment's creation and the lock's install into it, so an empty reading fails.
            self.assertEqual(2, sum(VENV_FOLDER in command for command in route), (name, route))
            for package in (package for package in DEVELOPMENT_PACKAGES if package in VALIDATION_FLOORS):
                with self.subTest(platform=name, package=package):
                    self.assertIn(" && ".join(route), hints[package])
        self.assertIn(VENV_MODULE_PACKAGE, " ".join(venv_route(linux)))

    def test_no_document_or_install_hint_names_a_package_homebrew_removed(self) -> None:
        documents = [path for path in repository_files(REPOSITORY_ROOT) if path.suffix == ".md"]
        # The document that holds the install tables is among those read, so an empty listing cannot pass.
        self.assertIn("docs/installation.md", {path.relative_to(REPOSITORY_ROOT).as_posix() for path in documents})
        for path in documents:
            with self.subTest(document=path.relative_to(REPOSITORY_ROOT).as_posix()):
                self.assertEqual([], removed_install_problems(path.read_text(encoding="utf-8")))
        platforms = {
            "Windows": (platform_support.WINDOWS_INSTALL_HINTS, platform_support.WINDOWS_INSTALL_HELP),
            "Linux": (platform_support.LINUX_INSTALL_HINTS, platform_support.LINUX_INSTALL_HELP),
            "macOS": (platform_support.MACOS_INSTALL_HINTS, platform_support.MACOS_INSTALL_HELP),
        }
        for platform, (hints, help_lines) in platforms.items():
            with self.subTest(platform=platform):
                # Each platform's hints, PowerShell's among them, and its help lines are read, never an empty text.
                self.assertIn("PowerShell", hints)
                self.assertTrue(help_lines)
                self.assertEqual([], removed_install_problems("\n".join([*hints.values(), *help_lines])))

    def test_each_documented_copy_of_a_floor_is_the_floor_and_the_dependency_document_names_it(self) -> None:
        catalogue = {**tools.SKILL_TOOLS, **tools.VERIFY_TOOLS}
        floors = {name: tools.format_version(tool.minimum) for name, tool in catalogue.items() if tool.minimum}
        python = tools.format_version(python_floor.MINIMUM_PYTHON)
        minor = tools.format_version(python_floor.MINIMUM_PYTHON[:2])
        shellcheck = tools.format_version(VALIDATION_FLOORS["ShellCheck"])
        found_python = r"Python (\d+\.\d+\.\d+)"
        worktree_git = tools.format_version(LIST_Z_GIT)
        copilot = r"Copilot CLI (?:older than )?(\d+(?:\.\d+)+)"
        # Each runtime verify lists has its floor in the installation guide and in its own support page.
        runtime_floors = [
            (
                "## Runtime tool floors",
                document,
                rf"{RUNTIME_TITLES[runtime]} (?:(?:before|older than) )?(\d+(?:\.\d+)+)",
                floors.get(RUNTIME_NAMES[runtime], "missing from deployer/tools.py"),
            )
            for runtime, page in verify.SUPPORT.items()
            for document in ("docs/installation.md", page)
        ]
        dotnet = r"\.NET SDK (\S+) or newer"
        # Each copy of a floor outside its declaration: the part of the dependency document that names the copy (a
        # floor's row, or the runtime tool floors section), the document that holds it, the pattern whose group is
        # the version, and the floor it must be.
        copies = (
            ("| Python |", "CLAUDE.md", found_python, python),
            ("| Python |", ".github/CONTRIBUTING.md", found_python, python),
            ("| Python |", ".github/CONTRIBUTING.md", r"python@?(\d+\.\d+)", minor),
            ("| Python |", "README.md", found_python, python),
            ("| Python |", "docs/installation.md", found_python, python),
            ("| Python |", "docs/installation.md", r"`Python\.Python\.(\d+\.\d+)`", minor),
            ("| Python |", "docs/code-review-operations.md", found_python, python),
            ("| ShellCheck |", "docs/installation.md", r"CI uses (\d+\.\d+\.\d+)", shellcheck),
            ("## Runtime tool floors", "docs/installation.md", r"GitHub CLI \(`gh`\) (\S+) or newer", floors["gh"]),
            ("## Runtime tool floors", "docs/installation.md", r"\bGit (\S+) or newer", worktree_git),
            *runtime_floors,
            ("## Runtime tool floors", "docs/code-review-operations.md", copilot, floors["copilot"]),
            ("## Runtime tool floors", "docs/code-review-operations-contract.md", copilot, floors["copilot"]),
            ("## Runtime tool floors", "docs/installation.md", dotnet, floors["dotnet"]),
            ("## Runtime tool floors", "docs/skills.md", dotnet, floors["dotnet"]),
        )
        dependencies = (REPOSITORY_ROOT / DEPENDENCY_DOC).read_text(encoding="utf-8")
        for part, document, pattern, expected in copies:
            if part.startswith("|"):
                named = next(line for line in text_lines(dependencies) if line.startswith(part))
            else:
                named = markdown_section(dependencies, part) or ""
            with self.subTest(document=document, pattern=pattern):
                text = (REPOSITORY_ROOT / document).read_text(encoding="utf-8")
                self.assertEqual([], floor_copy_problems(text, pattern, expected))
                self.assertIn("the README" if document == "README.md" else f"`{document}`", named)

    def test_the_documented_tested_platforms_are_the_declared_ones(self) -> None:
        guide = (REPOSITORY_ROOT / "docs/installation.md").read_text(encoding="utf-8")
        readme = (REPOSITORY_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertEqual([], platform_table_problems(guide, tools.TESTED_PLATFORMS))
        self.assertEqual([], readme_platform_problems(readme, tools.TESTED_PLATFORMS))

    def test_ci_exercises_each_floor(self) -> None:
        workflow = (REPOSITORY_ROOT / ".github/workflows/validate.yml").read_text(encoding="utf-8")
        # The workflow pins each tool once in its env, which the install command and the cache key both read.
        self.assertRegex(
            workflow, r"(?m)^env:\n  SHELLCHECK_VERSION: '0\.9\.0'\n  PSSCRIPTANALYZER_VERSION: '1\.25\.0'$"
        )
        self.assertIn("choco install shellcheck --version $env:SHELLCHECK_VERSION ", workflow)
        self.assertIn(
            "Install-Module PSScriptAnalyzer -RequiredVersion $env:PSSCRIPTANALYZER_VERSION -Scope CurrentUser -Force",
            workflow,
        )
        # The floor runs on every event; the latest release only on the schedule, where it cannot block a pull request,
        # on the Windows, Linux, and macOS legs.
        self.assertEqual(
            3,
            workflow.count(
                "python-version: ${{ github.event_name == 'schedule' && fromJSON('[\"3.14\", \"3.x\"]') "
                "|| fromJSON('[\"3.14\"]') }}"
            ),
        )
        self.assertIn("if: github.event_name == 'schedule' && matrix.python-version == '3.x'", workflow)
        # Both matrix entries install the pinned development dependencies, so ruff, mypy, and pytest run at their
        # floors.
        self.assertIn(
            "python -m pip install --require-hashes --only-binary :all: -r requirements/requirements-dev.txt", workflow
        )
        self.assertIn("python -m mypy --version", workflow)
        requirements = (REPOSITORY_ROOT / DEVELOPMENT_INPUT).read_text(encoding="utf-8")
        self.assertEqual(
            ["ruff==0.17.8", "mypy==2.5.0", "pytest==9.2.0", "hypothesis==6.177.1"],
            [line for line in requirements.splitlines() if "==" in line],
        )
        # Every other line is a comment or blank, and the packages are the ones the dependency document lists.
        self.assertEqual(("ruff", "mypy", "pytest", "hypothesis"), DEVELOPMENT_PACKAGES)
        self.assertEqual([], requirements_problems(requirements, DEVELOPMENT_PACKAGES))
        document = (REPOSITORY_ROOT / DEPENDENCY_DOC).read_text(encoding="utf-8")
        self.assertIn(
            "pinned in `requirements/requirements-dev.txt`, and no others: `ruff`, the formatter "
            "and linter, `mypy`, the type "
            "checker, `pytest`, the test runner, which starts every Python suite, and `hypothesis`, which generates",
            document,
        )
        dependabot = (REPOSITORY_ROOT / ".github/dependabot.yml").read_text(encoding="utf-8")
        self.assertRegex(
            dependabot,
            r"(?m)^  - package-ecosystem: pip\n    directory: /requirements\n    schedule:\n      interval: weekly$",
        )
        # The aggregate job keeps the one required status check context of this workflow that branch protection names,
        # over the Windows legs, the Linux job, the macOS job, and the known-failure issues' job alike, and the scope
        # job that says whether the macOS legs run.
        self.assertRegex(
            workflow, r"(?m)^  validate:\n(?:    .*\n)*?    needs: \[scope, suite, linux, macos, known-failures\]$"
        )
