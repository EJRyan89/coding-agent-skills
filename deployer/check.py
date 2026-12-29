"""The read-only check command: report each prerequisite, its version, and what needs it."""

from __future__ import annotations

import argparse
import dataclasses
import sys

import json_writer
from pdf_tool import skipped_text

from . import manifest, platform_support, source, source_commit, tools
from .arguments import CHECK_COMMAND, parse_command
from .errors import DeployError, debug_requested, fail, os_error
from .kinds import AGENT_KIND, SKILL
from .paths import Paths
from .report import (
    WHOLE_FOLDER,
    ReportLine,
    currently_chosen,
    paragraph,
    print_report,
    warn_claude_config,
    warn_ignored_home,
)

# UNTESTED marks a machine outside tools.TESTED_PLATFORMS: a warning, never a reason check exits 1.
CHECK_ACTIONS = ("MISSING", "OUTDATED", "UNUSABLE", "UNTESTED", "FOUND", "OPTIONAL")
# What check says of Linux, which shows a process no emulation, so a tested-looking machine may be emulated.
LINUX_EMULATION = "Linux does not show whether a Python runs under emulation"
NEEDED_TO_DEPLOY = "needed to deploy"
CODEX_SANDBOX_SECTION = '"Windows sandbox mode" in docs/codex-support.md'
INSTALL_SECTION = '"Installing the tools" in docs/installation.md'
PYTHON_ALIAS_SECTION = '"Python app execution aliases" in docs/codex-support.md'
POWERSHELL_ALIAS_SECTION = '"PowerShell app execution alias" in docs/codex-support.md'
# What check asks for when a tool needed to deploy is missing or unusable, keyed by (missing, unusable): every kind of
# problem the deploy tools have is named, none in place of another. None of them has a floor check holds it to but
# Python's, which every entry point checks before check can run.
BLOCKED_LEADS = {
    (True, False): "Install the missing tools",
    (False, True): "Put right what each unusable tool's line names",
    (True, True): "Install the missing tools and put right what each unusable tool's line names",
}


def _version_text(probe: tools.Probe) -> str:
    if probe.pdf_identity is not None:
        return f" {probe.pdf_identity.provider} {probe.pdf_identity.version_text}"
    return f" {tools.format_version(probe.version)}" if probe.version else ""


def _newer_needs(probe: tools.Probe) -> str:
    """What a usable tool's line adds for each skill that needs a newer release of it, or nothing."""
    needs = (f"; {skill} needs {tools.format_version(needed)} or newer" for skill, needed in probe.too_old_for.items())
    return "".join(needs)


def platform_line(facts: platform_support.MachineFacts) -> ReportLine:
    """The machine's line: its operating system and build, its machine, and its Python, FOUND on a platform
    tools.TESTED_PLATFORMS declares, and UNTESTED, naming each fact outside it and what is tested, elsewhere. Only where
    every fact was read is it called a tested platform: Linux shows no emulation, so there it says what is tested."""
    entry = tools.tested_platform(facts.platform)
    name = platform_support.SUPPORTED_PLATFORMS[facts.platform]
    build = facts.build_text or "unknown"
    system = f"Windows build {build}" if facts.platform == "win32" else f"{name} {build}"
    python = f"{facts.python_bits}-bit Python"
    if facts.python_machine is not None and facts.python_machine != facts.machine:
        python = f"{facts.python_machine} {python}"
    if facts.emulated:
        python = f"{python} under emulation"
    label = f"Platform {system}, {facts.machine or 'machine unknown'}, {python}"
    reasons = _untested_reasons(facts, entry)
    if reasons:
        detail = f"{'; '.join(reasons)}; {name} is {tools.tested_text(entry)}; see {tools.TESTED_PLATFORMS_SECTION}"
        return ReportLine(label, "UNTESTED", detail)
    if facts.platform == "linux":
        return ReportLine(label, "FOUND", f"{tools.tested_text(entry)}; {LINUX_EMULATION}")
    return ReportLine(label, "FOUND", "a tested platform")


def _untested_reasons(facts: platform_support.MachineFacts, entry: tools.PlatformEntry) -> list[str]:
    """Each fact that puts the machine outside its platform's tested variants, or that could not be read where it
    should have been."""
    reasons: list[str] = []
    if facts.machine is None:
        reasons.append("its machine could not be read")
    elif facts.machine not in entry.machines:
        reasons.append(f"{facts.machine} is untested")
    if facts.python_bits not in entry.python_bits:
        reasons.append(f"a {facts.python_bits}-bit Python is untested")
    if facts.emulated:
        reasons.append("an emulated Python is untested")
    elif facts.emulated is None and facts.platform != "linux":
        reasons.append("whether its Python runs under emulation could not be read")
    build = facts.build
    if entry.build_floor and build is None:
        reasons.append("its build could not be read")
    elif entry.build_floor and build is not None and build < entry.build_floor:
        reasons.append(f"builds before {tools.floor_text(entry)} are untested")
    return reasons


def _git_deploy_line() -> ReportLine:
    """Git as a deployment needs it from a Git checkout, whose commit each deployment records and refuses to go on
    without (source_commit.head_commit)."""
    probe = tools.probe(tools.GIT)
    detail = f"{NEEDED_TO_DEPLOY} from a Git checkout; used by every skill"
    if probe.path is None:
        return ReportLine(tools.GIT.label, "MISSING", detail)
    if probe.refusal is not None:
        return ReportLine(tools.GIT.label, "UNUSABLE", f"{detail}; {probe.refusal}")
    return ReportLine(f"{tools.GIT.label}{_version_text(probe)}", "FOUND", f"{detail}{_newer_needs(probe)}")


def _deploy_lines(checkout: bool) -> list[ReportLine]:
    label = f"Python {tools.format_version(tools.python_version())}"
    minimum = tools.format_version(tools.MINIMUM_PYTHON)
    lines = [ReportLine(label, "FOUND", f"{NEEDED_TO_DEPLOY}; {minimum} or newer")]
    for tool in tools.DEPLOY_TOOLS:
        try:
            probe = tools.probe(tool)
        except platform_support.ToolTimedOut:
            # A probe that hangs stops the check, as every hung probe does, once its processes are ended.
            raise
        except (DeployError, OSError) as exc:
            # A tool that cannot be located, such as Git Bash beside a git whose exec path fails, is reported, and the
            # check goes on to the others.
            failure = exc if isinstance(exc, DeployError) else os_error(exc, f"locate {tool.label}")
            reason = failure.lines[0].removeprefix("ERROR: ")
            lines.append(ReportLine(tool.label, "UNUSABLE", f"{NEEDED_TO_DEPLOY}; {reason}"))
            continue
        if probe.path is None:
            hint = platform_support.install_hint(tool.label)
            lines.append(ReportLine(tool.label, "MISSING", f"{NEEDED_TO_DEPLOY}; {hint}"))
        elif probe.refusal is not None:
            # Found, but its version probe could not start it, so no deployment could run it either.
            lines.append(ReportLine(tool.label, "UNUSABLE", f"{NEEDED_TO_DEPLOY}; {probe.refusal}"))
        elif tool.name == "git-bash":
            lines.append(
                ReportLine(tool.label, "FOUND", f"{NEEDED_TO_DEPLOY}; {platform_support.normalize(probe.path)}")
            )
        elif tool.name == "powershell" and probe.version is not None and probe.version < (7,):
            detail = "enough to deploy; the validation suite needs PowerShell 7"
            lines.append(ReportLine(f"{tool.label}{_version_text(probe)}", "FOUND", detail))
        else:
            lines.append(ReportLine(f"{tool.label}{_version_text(probe)}", "FOUND", NEEDED_TO_DEPLOY))
    if checkout:
        lines.append(_git_deploy_line())
    return lines


def _skill_lines(src: source.Source, owned: manifest.Ownership, checkout: bool) -> list[ReportLine]:
    users = source.tool_users(src, sorted(src.bundles), source.root_names(src))
    required = source.required_tools(src, sorted(src.bundles), source.root_names(src))
    # A tool a skill declares is found as the skill finds it, and each runtime verify runs as verify finds it, even
    # when no skill declares it. Copilot CLI is both, and the two lookups part on a shell script, npm's copilot.cmd,
    # which the review skills pass over and verify starts.
    runtimes = {name: tools.probe(tool) for name, tool in tools.VERIFY_TOOLS.items()}
    lines: list[ReportLine] = []
    for name, roots in users.items():
        tool = tools.SKILL_TOOLS[name]
        # A tool every root using it is an unchosen opt-in item for is optional, like a tool marked optional or one
        # that every skill using it declares optional. An opt-in item is chosen when the requested roots stand for it,
        # not when it is installed, so a tool another root also uses stays needed.
        dormant = {
            root
            for root in roots
            if source.is_opt_in(src, root)
            and not currently_chosen(src, owned, root, "bundle" if root in src.bundles else "skill")
        }
        optional = tool.optional or dormant == set(roots) or name not in required
        named = [f"opt-in {root}" if root in dormant else root for root in roots]
        probe = tools.probe(tool)
        runtime = runtimes.pop(name, None)
        if runtime is None or _same_program(probe, runtime):
            # verify starts the program the skills run, or runs none, so one line names every use.
            uses = [] if runtime is None else list(runtime.tool.other_uses)
            lines.append(_tool_line(tool, optional, [*named, *uses], probe))
        else:
            # The two lookups found different programs, so each gets a line that leads with who uses it.
            lines.append(_tool_line(tool, optional, named, probe, lead_with_use=True))
            lines.append(_tool_line(runtime.tool, runtime.tool.optional, [], runtime, lead_with_use=True))
    lines.extend(_tool_line(runtime.tool, runtime.tool.optional, [], runtime) for runtime in runtimes.values())
    # From a Git checkout, Git is a deployment's tool and reported with them.
    reported = [tool for tool in tools.REPORTED_TOOLS if not (checkout and tool is tools.GIT)]
    lines.extend(_tool_line(tool, tool.optional, []) for tool in reported)
    return lines


def _setting_lines() -> list[ReportLine]:
    """What a runtime needs before it can run a skill's scripts: on every platform, the skills' Python command and its
    version, and where this platform has them, what pwsh runs where there is one and, when Codex CLI is installed and
    meets its floor, the sandbox it would use."""
    lines = [_python_command_line()]
    if platform_support.HAS_APP_EXECUTION_ALIASES:
        pwsh = platform_support.find_executable("pwsh")
        if pwsh is not None:
            lines.append(_pwsh_command_line(pwsh))
    if platform_support.CODEX_NEEDS_SANDBOX_SETTING:
        codex = tools.probe(tools.CODEX)
        if codex.path is not None and codex.refusal is None and not codex.outdated:
            lines.append(_codex_sandbox_line(codex.path))
    return lines


def _python_command_line() -> ReportLine:
    """The Python command every skill's scripts run, held to the deployer's floor, since the deployer may run under
    another, newer Python. Where Windows' app execution aliases exist, an alias is named before anything starts it."""
    tool = tools.SKILL_PYTHON
    command = platform_support.PYTHON
    program = tool.locate()
    if program is None:
        return ReportLine(
            tool.label, "MISSING", f"every skill's scripts run {command}; put Python on PATH; see {INSTALL_SECTION}"
        )
    runs = f"runs {platform_support.normalize(program)}"
    aliases = platform_support.HAS_APP_EXECUTION_ALIASES
    if aliases and platform_support.is_app_execution_alias(program):
        return ReportLine(
            tool.label,
            "UNUSABLE",
            f"runs the app execution alias {platform_support.normalize(program)}, which Codex CLI cannot start; "
            f"{platform_support.APP_EXECUTION_ALIAS_REMEDY}; see {PYTHON_ALIAS_SECTION}",
        )
    # The program just found and judged no alias is the one probed, so no second lookup can find another.
    probe = tools.probe(dataclasses.replace(tool, locate=lambda: program))
    if probe.refusal is not None or probe.version is None:
        return ReportLine(tool.label, "UNUSABLE", f"{runs}; {probe.refusal}; see {INSTALL_SECTION}")
    version = f"Python {tools.format_version(probe.version)}"
    if probe.outdated:
        minimum = tools.format_version(tools.MINIMUM_PYTHON)
        return ReportLine(
            tool.label,
            "OUTDATED",
            f"{runs}, {version}; every skill's scripts run {command}, which needs {minimum} or newer; "
            f"see {INSTALL_SECTION}",
        )
    return ReportLine(tool.label, "FOUND", f"{runs}, {version}" + (", not an app execution alias" if aliases else ""))


def _pwsh_command_line(program: str) -> ReportLine:
    """Codex CLI runs every command through the pwsh it finds, and Windows PowerShell only when there is none, so a
    pwsh that is an app execution alias, the packaged PowerShell's, stops every command; with no pwsh, nothing does."""
    label = "pwsh command"
    if platform_support.is_app_execution_alias(program):
        return ReportLine(
            label,
            "UNUSABLE",
            f"runs the app execution alias {platform_support.normalize(program)}, the packaged PowerShell, which "
            f"Codex CLI runs every command through and cannot start; {platform_support.POWERSHELL_ALIAS_REMEDY}; "
            f"see {POWERSHELL_ALIAS_SECTION}",
        )
    return ReportLine(label, "FOUND", f"runs {platform_support.normalize(program)}, not an app execution alias")


def _codex_sandbox_line(codex: str) -> ReportLine:
    label = "codex sandbox"
    probe = tools.codex_sandbox_mode(codex)
    mode = probe.mode
    if mode == tools.CODEX_WRITABLE_SANDBOX:
        # The configured mode only: running a command in the sandbox could start the elevated sandbox's setup, which
        # asks for an administrator's approval, so the section gives that model-free command to run by hand.
        return ReportLine(
            label, "FOUND", f"{mode} configured; confirm its sandbox starts a command as {CODEX_SANDBOX_SECTION} shows"
        )
    if mode is None:
        # A probe that did not start, failed, or named no mode shows no setting to be missing, so none is asked for.
        by_hand = " ".join(tools.codex_sandbox_command("codex"))
        return ReportLine(
            label,
            "UNUSABLE",
            f"{probe.unread}; run '{by_hand}' by hand to see why; see {CODEX_SANDBOX_SECTION}",
        )
    # prefer_mxc takes effect only where the device offers MXC; elsewhere Codex uses [windows] sandbox, and with no
    # value there it has no Windows sandbox, so the remedy names the two together, as the section's TOML does.
    return ReportLine(
        label,
        "UNUSABLE",
        f"{mode}, so Codex CLI blocks every skill script; "
        'set [features] prefer_mxc = true with [windows] sandbox = "elevated" as its fallback in '
        f"~/.codex/config.toml; see {CODEX_SANDBOX_SECTION}",
    )


def _same_program(first: tools.Probe, second: tools.Probe) -> bool:
    """Whether two lookups of one tool found the same program, at the same version and with the same refusal."""
    return (first.path, first.version, first.refusal) == (second.path, second.version, second.refusal)


def _tool_line(
    tool: tools.Tool,
    optional: bool,
    roots: list[str],
    probe: tools.Probe | None = None,
    *,
    lead_with_use: bool = False,
) -> ReportLine:
    """The tool's line, from `probe` when the caller has probed it. With `lead_with_use`, an outdated or unusable
    line names who uses the tool too, as a tool reported on two lines must."""
    used_by = f"used by {', '.join([*roots, *tool.other_uses])}"
    probe = tools.probe(tool) if probe is None else probe
    lead = f"{used_by}; " if lead_with_use else ""
    if probe.path is None:
        hint = "" if tool.install_hint is None else f"; {tool.install_hint}"
        missing = ("OPTIONAL", f"not installed; {used_by}{hint}") if optional else ("MISSING", f"{used_by}{hint}")
        return ReportLine(tool.label, *missing)
    if probe.refusal is not None:
        return ReportLine(
            f"{tool.label}{_version_text(probe)}",
            "OUTDATED" if probe.outdated else "UNUSABLE",
            f"{lead}{probe.refusal}",
        )
    if probe.outdated:
        minimum = tools.format_version(tool.minimum)
        return ReportLine(f"{tool.label}{_version_text(probe)}", "OUTDATED", f"{lead}needs {minimum} or newer")
    found = "OPTIONAL" if optional else "FOUND"
    detail = f"{used_by}; {skipped_text(probe.skipped)}" if probe.skipped else used_by
    return ReportLine(f"{tool.label}{_version_text(probe)}", found, f"{detail}{_newer_needs(probe)}")


def run(arguments: list[str], paths: Paths) -> int:
    """`python deploy.py check` with these arguments."""
    namespace = parse_command([CHECK_COMMAND, *arguments])
    return namespace if isinstance(namespace, int) else execute(namespace, paths)


def execute(namespace: argparse.Namespace, paths: Paths) -> int:
    debug = debug_requested(namespace.debug)
    machine: ReportLine | None = None
    try:
        platform_support.ensure_supported()
        # Read before any program starts, so a machine whose every command is refused, as an emulated or 32-bit Python
        # on Windows may be, still learns why below.
        machine = platform_line(platform_support.machine_facts())
        source_id = source.load_source_id(paths)
        src = source.discover(paths, source_id)
        # check takes no lock, so another deployment may be replacing the manifest as it reads it.
        recorded = manifest.load(paths.manifest_file, replaced=True)
        owned = recorded.ownership(source_id)
        deployed = source_commit.describe(paths.source_dir, recorded.source_commit(source_id))
        pinned = recorded.source_ref(source_id)
        checkout = source_commit.is_checkout(paths.source_dir)
        deploy_lines = [machine, *_deploy_lines(checkout)]
        skill_lines = [*_skill_lines(src, owned, checkout), *_setting_lines()]
    except (DeployError, OSError, json_writer.JsonWriteRefused, KeyboardInterrupt) as exc:
        if machine is not None and machine.action == "UNTESTED":
            # The refusal may be the machine's own doing, so it is named beside it, flushed first to stay in order.
            sys.stdout.flush()
            print(paragraph(f"UNTESTED: {machine.text}"), file=sys.stderr)
        return fail(exc, debug, "finish the check")
    print("")
    print(f"Source: {source.label(src.source_id, src.name)}")
    print(f"Deployed commit: {deployed}" + (f", pinned with --at {pinned}" if pinned is not None else ""))
    print(f"Home: {platform_support.normalize(paths.home)}")
    warn_ignored_home(paths.home)
    skills, agents = owned.of(SKILL), owned.of(AGENT_KIND)
    if skills or agents:
        warn_claude_config(paths, skills, agents)
    else:
        warn_claude_config(paths, WHOLE_FOLDER, WHOLE_FOLDER)
    print_report("CHECK", CHECK_ACTIONS, [*deploy_lines, *skill_lines])
    actions = {line.action for line in deploy_lines}
    lead = BLOCKED_LEADS.get(("MISSING" in actions, "UNUSABLE" in actions))
    if lead is not None:
        print(f'{lead} before deploying; see "Installing the tools" in')
        print("docs/installation.md. Open a new terminal afterwards so the tools are on PATH.")
        print("")
        return 1
    if any(line.action in ("MISSING", "OUTDATED", "UNUSABLE") for line in skill_lines):
        print("Ready to deploy. Skills cannot use a missing, outdated, or unusable tool")
        print("until it is installed, updated, or set up as its line says.")
    else:
        print("Ready to deploy.")
    print("")
    return 0
