"""The external tools the deployer and the skills run, and how to find them and read their versions."""

from __future__ import annotations

# MINIMUM_PYTHON, the Python floor, with its reason, is ejryan89-skill-core's, where every entry point checks it.
from python_floor import MINIMUM_PYTHON as MINIMUM_PYTHON

import re
import sys
from collections.abc import Callable
from dataclasses import dataclass

import versions
from flat_text import reason_line
from git_worktrees import LIST_Z_GIT
from pdf_tool import (
    MINIMUMS,
    PdfIdentity,
    PdfProvider,
    PdfToolRefused,
    Skipped,
    install_text,
    probe_pdftotext,
    select_pdftotext,
)
from process_exit import stated_exit

from . import platform_support
from .discovery import CODEX_CATALOG


@dataclass(frozen=True)
class PlatformEntry:
    """One operating system, by its sys.platform, as a CI leg tests it: the machines it runs on, the pointer widths of
    the Python, which runs natively on the machine, and the oldest build, () when none is declared."""

    platform: str
    machines: frozenset[str]
    python_bits: frozenset[int]
    build_floor: tuple[int, ...] = ()


# The variants the CI legs run, and no others: validate.yml and deployable.yml run a native 64-bit Python on x86_64
# Windows and Linux runners and on arm64 macOS runners, at each runner image's own build, so no build floor is claimed.
# check warns on a machine outside these and refuses none. "Tested platforms" in docs/installation.md and the README's
# platform rows are held to this declaration; a variant joins it only once a leg runs it and passes.
TESTED_PLATFORMS = (
    PlatformEntry("win32", frozenset({"x86_64"}), frozenset({64})),
    PlatformEntry("linux", frozenset({"x86_64"}), frozenset({64})),
    PlatformEntry("darwin", frozenset({"arm64"}), frozenset({64})),
)
TESTED_PLATFORMS_SECTION = '"Tested platforms" in docs/installation.md'


def tested_platform(platform: str) -> PlatformEntry:
    """The tested variants of a platform the deployer runs on."""
    return next(entry for entry in TESTED_PLATFORMS if entry.platform == platform)


def machines_text(entry: PlatformEntry) -> str:
    """The tested machines, as the Machine cell of "Tested platforms" words them."""
    return " or ".join(sorted(entry.machines))


def bits_text(entry: PlatformEntry) -> str:
    """The tested pointer widths of Python, as the Python cell words them."""
    return " or ".join(f"{bits}-bit" for bits in sorted(entry.python_bits))


def floor_text(entry: PlatformEntry) -> str:
    """The build floor, as the Build floor cell words it."""
    return format_version(entry.build_floor) if entry.build_floor else "none"


def tested_text(entry: PlatformEntry) -> str:
    """The tested variants in words, from the cells' own renderers, as check and the README's platform rows say them."""
    text = f"tested natively on {machines_text(entry)} with a {bits_text(entry)} Python"
    return f"{text}, build {floor_text(entry)} or later" if entry.build_floor else text


# Commands whose program the commands reader cannot read, by the scope that starts them, and why.
COMMANDS_ALLOWED = {
    "codex_sandbox_command": "builds the probe for the Codex CLI its caller located",
    "codex_sandbox_mode": "runs the probe for the Codex CLI its caller located",
    "probe": "runs the version probe of the program each tool's locator finds",
}


@dataclass(frozen=True)
class Tool:
    """A tool by its deploy-meta name, how to locate it, and its version or provider support requirement, if any."""

    name: str
    label: str
    locate: Callable[[], str | None]
    version_arguments: tuple[str, ...] = ("--version",)
    minimum: tuple[int, ...] = ()
    optional: bool = False
    other_uses: tuple[str, ...] = ()
    # The skills that need a newer release of a tool other skills run on an older one, each with the release it needs.
    # A tool older than one stays usable, and its line in `deploy.py check` names the skill.
    newer_for: dict[str, tuple[int, ...]] | None = None
    # The PDF parser floors, by provider, for a tool pdf_tool probes; it owns the probe, its arguments, and the exit
    # statuses each provider is allowed, so such a tool sets nothing else about its version. It chooses among every
    # program the locator finds by the tool's name, as the extraction does, so `locate` only says one is installed.
    provider_minimum: dict[PdfProvider, tuple[int, ...]] | None = None
    # What `deploy.py check` adds when the tool is not installed, as each refusal of it does: what to install on this
    # platform, or None.
    install_hint: str | None = None
    # Why every start of the tool in a repository's folder runs code that repository names, or empty for a tool whose
    # start does not. A skill's entry point that starts such a tool declares RUNS_REPOSITORY_CODE, so no grant lets it
    # run unasked; tests/validation/skill_grants.py holds every skill to it.
    runs_repository_code: str = ""


POWERSHELL_VERSION = ("-NoProfile", "-NonInteractive", "-Command", "$PSVersionTable.PSVersion.ToString()")

DEPLOY_TOOLS = (
    Tool("git-bash", platform_support.BASH_NAME, lambda: platform_support.find_bash(), version_arguments=()),
    Tool("shellcheck", "ShellCheck", lambda: platform_support.find_executable("shellcheck")),
    Tool("powershell", "PowerShell", lambda: platform_support.find_powershell(), POWERSHELL_VERSION),
)

# Commands every deployment already provides, so skills may run them without declaring them: Git, Bash and the
# utilities that come with it, PowerShell 7, and the platform's own, such as Python's command name. Keep in step with
# "Commands skills may run" in docs/adding-a-skill.md.
STANDARD_COMMANDS = (
    frozenset(
        {
            "git",
            "bash",
            "sh",
            "pwsh",
            "awk",
            "basename",
            "cat",
            "cmp",
            "comm",
            "cp",
            "curl",
            "cut",
            "date",
            "diff",
            "dirname",
            "env",
            "expr",
            "find",
            "grep",
            "gzip",
            "head",
            "ls",
            "mkdir",
            "mktemp",
            "mv",
            "od",
            "paste",
            "ps",
            "readlink",
            "realpath",
            "rm",
            "rmdir",
            "sed",
            "seq",
            "sleep",
            "sort",
            "stat",
            "tail",
            "tar",
            "tee",
            "touch",
            "tr",
            "uniq",
            "wc",
            "xargs",
        }
    )
    | platform_support.STANDARD_COMMANDS
)

# The Python command every skill's scripts run, {{PYTHON}}: the first python3, or python on Windows, on PATH, which
# need not be the interpreter running the deployer. The skills share the deployer's floor.
SKILL_PYTHON = Tool(
    "python-command",
    f"{platform_support.PYTHON} command",
    lambda: platform_support.find_executable(platform_support.PYTHON),
    minimum=MINIMUM_PYTHON,
)

COPILOT_MINIMUM = (1, 0, 88)
# Copilot CLI as the code-review skills run it, through their bounded Copilot host, which starts it with a command line
# built from reviewed content and so finds it by the host's own lookup, refusing a host whose only `copilot` is a
# shell script such as npm's `copilot.cmd`; `check` reports that refusal as the host words it.
COPILOT = Tool(
    "copilot",
    "copilot",
    lambda: platform_support.find_only_program(
        "copilot", platform_support.COPILOT_LABEL, platform_support.COPILOT_PROGRAM_INSTALL
    ),
    minimum=COPILOT_MINIMUM,
    optional=True,
)
# Copilot CLI as `verify` starts it, to list its skills with arguments the repository writes, which a shell script
# passes through unchanged, so an npm install serves. `check` reports it on the skills' line when both lookups find
# the same program, and on a line of its own when they part.
COPILOT_RUNTIME = Tool(
    "copilot",
    "copilot",
    lambda: platform_support.find_executable("copilot"),
    minimum=COPILOT_MINIMUM,
    optional=True,
    other_uses=("Copilot verification",),
)
# 0.88.0 is the first release whose app-server skills/list answer says whether each skill is enabled, which verify
# reads to report a disabled adapter.
CODEX = Tool(
    "codex",
    "codex",
    lambda: platform_support.find_executable("codex"),
    minimum=(0, 88, 0),
    optional=True,
    other_uses=("Codex verification",),
)

CODEX_WRITABLE_SANDBOX = "workspace-write"
# The documented probe of the sandbox Codex CLI would run a skill's scripts in, which starts no model: the
# instructions it would send name the sandbox_mode in effect, workspace-write once the Windows sandbox setting is read.
# It is the subcommand whose output the skill catalog reads, so it is that one copy. Codex's own --sandbox flag asks
# for the mode, given before the subcommand, which takes no --sandbox of its own, in place of the `-c sandbox_mode=`
# override Codex deprecated for any key that has a flag (docs/codex-support.md).
CODEX_SANDBOX_PROBE = ("--sandbox", CODEX_WRITABLE_SANDBOX, *CODEX_CATALOG)
# Codex's instructions are Codex's own output, whose backticks quote a value in a sentence Codex writes, not Markdown's
# code spans, so markdown_sections is not their reader.
LANGUAGE_READER_ALLOWED = {
    "CODEX_SANDBOX_MODE": "reads the sandbox mode Codex's own instructions name, quoted by backticks in its sentence",
}
CODEX_SANDBOX_MODE = re.compile(r"sandbox_mode` is `([a-z-]+)`")


def codex_sandbox_command(codex: str) -> list[str]:
    """The probe's command line for the Codex CLI at this path."""
    return [codex, *CODEX_SANDBOX_PROBE]


@dataclass(frozen=True)
class CodexSandbox:
    """What the sandbox probe read: the mode Codex CLI would run a skill's scripts in, or None with why it named
    none."""

    mode: str | None
    unread: str = ""


def codex_sandbox_mode(codex: str) -> CodexSandbox:
    """The sandbox mode the Codex CLI at this path would run a skill's scripts in, or why it names none: a probe
    that exits nonzero is named by its exit code and what Codex printed on one line, such as a configuration it cannot
    load, and one that exits 0 by naming no mode.

    A probe that does not finish raises ToolTimedOut, which stops `check` as every other tool's deadline does; one the
    system cannot start names the system's reason.
    """
    command = codex_sandbox_command(codex)
    probe = " ".join(["codex", *CODEX_CATALOG])
    try:
        result = platform_support.run_tool(command)
    except OSError as exc:
        return CodexSandbox(None, f"{probe} could not start: {reason_line(exc.strerror or str(exc))}")
    if result.returncode != 0:
        printed = reason_line(result.output)
        return CodexSandbox(
            None,
            f"{probe} failed with exit code {stated_exit(result.returncode)}" + (f": {printed}" if printed else ""),
        )
    found = CODEX_SANDBOX_MODE.search(result.output)
    return CodexSandbox(found.group(1)) if found else CodexSandbox(None, f"{probe} named no sandbox mode")


# Tools a skill may declare in its deploy-meta "tools" list. Python is a deployment requirement already, and Git,
# which every skill runs, is reported apart in REPORTED_TOOLS below.
SKILL_TOOLS = {
    tool.name: tool
    for tool in (
        # 2.48.0 added `gh api --paginate --slurp`, which skill scripts use to parse paginated output as JSON.
        Tool("gh", "gh", lambda: platform_support.find_program("gh"), minimum=(2, 48, 0)),
        COPILOT,
        # The deprecated dotnet-format global tool, which formats only a .sln holding a project older than SDK-style,
        # so a skill that runs it declares it optional.
        Tool(
            "dotnet-format",
            "dotnet-format",
            lambda: platform_support.find_program("dotnet-format"),
            runs_repository_code="it loads the solution through MSBuild, which runs the tasks and imports its project"
            " files name, and runs the analyzers its packages bring",
        ),
        # The .NET SDK's `dotnet format` formats a .slnx solution, which the dotnet-format global tool cannot open,
        # and a .sln of SDK-style projects, whose analyzers the global tool cannot load, so a skill that formats
        # declares it required; 9.0.200 is the first SDK that reads .slnx.
        Tool(
            "dotnet",
            "dotnet",
            lambda: platform_support.find_program("dotnet"),
            minimum=(9, 0, 200),
            runs_repository_code="its host starts the SDK the nearest global.json names, which sdk.paths may place in"
            " the repository, and MSBuild runs the tasks and imports the project files name",
        ),
        # Shared maintained-release policy; check and each extraction use the same locator and bounded vendor probe.
        Tool(
            "pdftotext",
            "pdftotext",
            lambda: platform_support.find_executable("pdftotext"),
            provider_minimum=MINIMUMS,
            install_hint=install_text(),
        ),
    )
}

# The runtimes `deploy.py verify` asks for their skill listings, by their names in discovery.RUNTIMES. No skill runs
# Codex CLI, so only this catalogue names it.
VERIFY_TOOLS = {tool.name: tool for tool in (CODEX, COPILOT_RUNTIME)}

# Git, which every skill runs and a deployment from a Git checkout needs to record its commit. It has no floor:
# repo-cleanup alone lists a repository's worktrees through git_worktrees, which needs the release it names.
GIT = Tool(
    "git",
    "Git",
    lambda: platform_support.find_program("git"),
    other_uses=("every skill",),
    newer_for={"repo-cleanup": LIST_Z_GIT},
)

# Tools `deploy.py check` reports so that its output alone answers a bug report: Git, and Claude Code, which no
# deployment needs. 2.1.295 is the first Claude Code that honors a hook's
# `onFailure: block`, which the code-review reviewer's guard declares so that a guard that cannot start, times out, or
# exits with an unexpected status denies the call; an older one ignores the setting and lets that call through. The
# reviewer's second hook, after each Read, counts the lines the Read tool's response gives as returned; the floor is
# not raised for it, since a Claude Code whose response gives no such lines has its reviewers' diff reads counted as
# none, so each is run again once and its review recorded INCOMPLETE, never passed as read.
REPORTED_TOOLS = (
    GIT,
    Tool(
        "claude",
        "Claude Code",
        lambda: platform_support.find_executable("claude"),
        minimum=(2, 1, 295),
        optional=True,
        other_uses=("every skill run in Claude Code",),
    ),
)


def parse_version(text: str) -> tuple[int, ...] | None:
    """The first version of two or three numbers a tool's version command prints, as ejryan89-skill-core's `versions`
    reads it."""
    return versions.find(text)


def format_version(version: tuple[int, ...]) -> str:
    return versions.text(version)


@dataclass(frozen=True)
class Probe:
    tool: Tool
    path: str | None
    version: tuple[int, ...] | None
    pdf_identity: PdfIdentity | None = None
    refusal: str | None = None
    # The programs a provider probe passed over before the one it chose, or all of them when it refused.
    skipped: tuple[Skipped, ...] = ()

    @property
    def outdated(self) -> bool:
        if self.pdf_identity is not None:
            return self.pdf_identity.outdated
        return bool(self.tool.minimum) and self.version is not None and self.version < self.tool.minimum

    @property
    def too_old_for(self) -> dict[str, tuple[int, ...]]:
        """The skills `newer_for` names whose release is newer than the version read, each with that release."""
        if self.version is None:
            return {}
        return {skill: needed for skill, needed in (self.tool.newer_for or {}).items() if self.version < needed}


def probe(tool: Tool) -> Probe:
    """Locate a tool and, when it reports one, read its version."""
    if tool.provider_minimum is not None:
        return _provider_probe(tool)
    try:
        path = tool.locate()
    except platform_support.ShellScriptsOnly as exc:
        # Installed, but only as shell scripts the skill that runs the tool refuses, so it is reported unusable with
        # the skill's own refusal, which names each script and what to install instead, and is never started.
        return Probe(tool, exc.scripts[0], None, refusal=str(exc))
    if path is None or not tool.version_arguments:
        return Probe(tool, path, None)
    try:
        result = platform_support.run_tool([path, *tool.version_arguments])
    except OSError as exc:
        # A program the system cannot start, such as a script whose interpreter is gone, is unusable whatever its
        # floor, so the probe refuses it with the system's reason, and each reader reports that tool and goes on.
        return Probe(
            tool, path, None, refusal=f"version probe could not start it: {reason_line(exc.strerror or str(exc))}"
        )
    version = parse_version(result.output) if result.returncode == 0 else None
    if version is None and tool.minimum:
        # A version that cannot be read is no evidence the floor is met, so the probe refuses it as pdf_tool's does,
        # naming what the tool printed, on one line, or, when it printed nothing, its exit status alone.
        printed = reason_line(result.output)
        if result.returncode != 0:
            found = f"failed with exit status {stated_exit(result.returncode)}" + (f": {printed}" if printed else "")
        else:
            found = f"printed no version, only: {printed}" if printed else "printed no version"
        refusal = f"version probe {found}; needs {format_version(tool.minimum)} or newer"
        return Probe(tool, path, None, refusal=refusal)
    return Probe(tool, path, version)


def _provider_probe(tool: Tool) -> Probe:
    """The program pdf_tool chooses among every one the locator finds, as each extraction chooses it, or the first
    found with the refusal that names every one it passed over."""
    found = platform_support.find_executables(tool.name)
    if not found:
        return Probe(tool, None, None)
    try:
        selection = select_pdftotext(found, probe_pdftotext)
    except PdfToolRefused as exc:
        version = None if exc.identity is None else exc.identity.version
        return Probe(tool, found[0], version, exc.identity, str(exc))
    return Probe(tool, selection.path, selection.identity.version, selection.identity, skipped=selection.skipped)


def python_version() -> tuple[int, ...]:
    return tuple(sys.version_info[:3])
