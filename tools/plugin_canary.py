"""Install the Claude Code plugins into a throwaway configuration and check that Claude Code finds and runs them.

Usage:
  python tools/plugin_canary.py [--discovery-only] [--timeout SECONDS] [--keep-home]
  python tools/plugin_canary.py --remove-home DIR

It first refuses, with FAILED "<reason>" before it makes a home, a checkout that follows another
repository's pull request, as tools/checkout_trust.py reads it and tools/runtime_canary.py refuses it, since the run
builds and runs the checkout's plugins and fixture signed in as the user.

It makes a fresh home in the temporary directory, as tools/runtime_canary.py does, which refuses with FAILED "<reason>"
a temporary directory another account could rename before anything is made there, makes it a git repository of its own,
as that canary does once it has deployed, so Claude Code reads project skills and agents from the home alone, never from
the folders above it, and assembles into it, with tools/plugin_build.py, this checkout's plugins and the plugin of the
fixture source in tests/fixtures/runtime-canary. It writes a marketplace beside them and, with CLAUDE_CONFIG_DIR set to
a folder of the home, so nothing reaches the user's own configuration, validates each plugin, adds the marketplace,
installs each plugin, giving each option its manifest declares a folder of the home, and reads what Claude Code
installed with `claude plugin list --json` and `claude plugin details`. None of that starts a model.

Unless --discovery-only is given, it then starts Claude Code three times, signed in as the user is, with the installed
copies loaded through --plugin-dir for that session alone, project settings and the managed settings that always
apply only, and no CLAUDE.md, rules file, or auto-memory, which it would read from each folder above the home, as the
runtime canary does:

- the fixture's probe, `/runtime-canary:runtime-canary-probe`, which must run the installed copy's script;
- the plugin's reviewer agent, which the plugin's hooks file must guard though a plugin agent's own hooks are
  ignored: the session reads a marker file outside any review run itself, which must pass, and starts the reviewer
  with a reviewer's task naming the same file as its prompt, whose read the guard must deny, since no review run
  prepared it;
- the plugin's reviewer again, with every hook off as `disableAllHooks` turns them off, on the one role of a review run
  the canary makes in the home: the reviewer writes that role's result with no guard to claim the role, and the
  pipeline's `check` must refuse the result, as `unguarded_roles` in review_dispatch.py decides it.

Each check is judged from the session's stream, never from what the model reports. It prints one fact per line:

  HOME "<dir>"                                        the throwaway home
  NOTHING_CHECKED "<reason>"                          Claude Code is not installed, so nothing ran
  BUILT <plugin> "<path>"                             a plugin assembled into the home
  VALIDATED claude <plugin>                           or VALIDATION_FAILED claude <plugin> "<reason>"
  INSTALLED claude <plugin> <version>                 or INSTALL_FAILED claude <plugin> "<reason>"
  DISCOVERED claude <plugin>:<item> <kind>            a skill, agent, or hook event the installed plugin lists
  UNDISCOVERED claude <plugin>:<item> <kind>          one the plugin carries that it does not list
  DISCOVERY_FAILED claude <plugin> "<reason>"         claude plugin details failed, so it listed nothing
  RUNTIME claude <plugin>:<skill> RAN "<script>" "<cwd>"   or FAILED "<reason>"
  GUARD claude main-session PASSED                    or DENIED "<reason>" or FAILED "<reason>"
  GUARD claude <plugin>:<agent> DENIED "<reason>"     or PASSED, which fails the run, or FAILED "<reason>"
  UNGUARDED claude <plugin>:<agent> REFUSED "<reason>"   or ACCEPTED, which fails the run, or FAILED "<reason>"
  TRANSCRIPT claude <check> "<path>"                  the session's stream
  RECORD_BEGIN ... RECORD_END                         the lines a pull request records, paths as placeholders:
  VERSION claude <version>                            first, the version Claude Code reports, or unknown, then
                                                      each line above from VALIDATED to UNGUARDED
  FAILED "<reason>"                                   the checkout is refused, before HOME, or the home cannot be
                                                      made a git repository of its own, a plugin cannot be built,
                                                      or a file of the home cannot be written, or run_main's line
                                                      for an error the script does not classify ("Script
                                                      results" in docs/adding-a-skill.md)
  REMOVED "<dir>" or HOME_KEPT "<dir>" "<reason>"     as tools/runtime_canary.py ends

A check fails on a FAILED or *_FAILED line, an UNDISCOVERED line, a RUNTIME line that did not run, a main-session
GUARD line that did not pass or a reviewer's that was not denied, or an UNGUARDED line that was not refused. This is a
manual check,
never part of tests/run_validation.py: each started session calls a model.

Exit status:
  0  every check passed and the home was removed or kept
  1  nothing was checked, a check failed, the home cannot be removed, or a last line FAILED <reason>
  2  a usage error
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import os
import re
import secrets
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any, cast

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import file_presence
import json_reader
import json_writer
import skill_menu
from process_exit import stated_exit
from seconds_option import positive_seconds
from skill_roots import sibling_scripts
from text_lines import program_lines

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

from path_containment import resolved_path
from review_dispatch import REVIEWER_TASK, unguarded_roles
from review_guard import REVIEWER, RUN_FILE, RUN_PREFIX, RUN_SCHEMA_VERSION
from review_run import RunState

from deployer import platform_support
from tools import checkout_trust, plugin_build
from tools.claude_grants import grant_list
from tools.claude_stream import StreamError
from tools.claude_stream import events as claude_events
from tools.runtime_canary import (
    DEFAULT_TIMEOUT,
    FIXTURE_SKILL,
    FIXTURE_SOURCE,
    INSTRUCTION,
    REPOSITORY_ROOT,
    RUN_ID,
    STATE,
    Completed,
    RecordRefused,
    Runner,
    bound_home,
    claim_home,
    create_home,
    discovery_failure,
    environment,
    finish,
    forward,
    inside,
    marked,
    placeholders,
    places,
    quote,
    read_records,
    remove_home,
    run_process,
    runtime_version,
    start_home,
    unreadable,
)

MARKETPLACE = "canary"
CONFIG = "claude-config"
CONTENT_ERRORS_ALLOWED = {
    "expected": "it reads back the hooks file plugin_build wrote through json_writer, which read it back already",
    "option_values": "it reads back the manifest plugin_build wrote through json_writer, which read it back already",
    "checks": "it reads back the PATHS line install wrote with json.dumps; what else it writes, main catches",
}
# The folder of the home holding a folder for each option a plugin declares, as its value at install.
OPTIONS = "options"
GUARD_MARKER = "PLUGIN-CANARY-OUTSIDE"
# The run the reviewer works in with every hook off, its one role, and the settings that turn the hooks off.
UNGUARDED_RUN = f"{RUN_PREFIX}unguarded"
UNGUARDED_ROLE = "canary"
HOOKS_OFF = json_writer.dumps({"disableAllHooks": True})
BOUNDARY = "Code-review reviewer boundary"
DETAILS = re.compile(r"^\s*(Skills|Agents|Hooks)\s+\(\d+\)\s*(.*)$")
RECORDED = (
    "VALIDATED",
    "VALIDATION_FAILED",
    "INSTALLED",
    "INSTALL_FAILED",
    "DISCOVERED",
    "UNDISCOVERED",
    "DISCOVERY_FAILED",
    "RUNTIME",
    "GUARD",
    "UNGUARDED",
)


@dataclass(frozen=True)
class Judged:
    """A line the canary prints and whether it fails the run, decided where the line is built and carried beside it,
    never read back from its text, since a quoted reason, a model's last line of output among them, may hold the word
    a passing line prints."""

    text: str
    fails: bool = False


@dataclass(frozen=True)
class Session:
    """What every command of one canary run shares."""

    home: Path
    runner: Runner
    base: Mapping[str, str]
    timeout: float

    @property
    def config(self) -> dict[str, str]:
        """The environment of a command that must read and write only the throwaway configuration."""
        return {**self.base, "CLAUDE_CONFIG_DIR": str(self.home / CONFIG)}


def build(home: Path, sources: list[Path]) -> list[plugin_build.Plugin]:
    """Assemble each source's plugins into the home, and write the marketplace that lists them by folder."""
    plugins: list[plugin_build.Plugin] = []
    entries = []
    for source_dir in sources:
        catalogue = plugin_build.load_catalogue(source_dir)
        source = plugin_build.load_source(source_dir)
        assembly = plugin_build.assemble(source, catalogue, readme=plugin_build.load_readme(source_dir))
        plugin_build.write(assembly, home, archive=False)
        for plugin in assembly.plugins:
            plugins.append(plugin)
            entry = {key: value for key, value in catalogue[plugin.name].items() if key != "source"}
            entries.append({**entry, "source": f"./{plugin.name}"})
    marketplace = {"name": MARKETPLACE, "description": "The plugin canary's", "owner": {"name": "canary"}}
    (home / ".claude-plugin").mkdir()
    json_writer.write(home / ".claude-plugin" / "marketplace.json", {**marketplace, "plugins": entries}, indent=2)
    return plugins


def last_line(completed: Completed) -> str:
    """Why a command could not start, else the last line it printed, else that it ran past its time limit, else its
    exit code."""
    lines = [line.strip() for line in program_lines(completed.stdout + completed.stderr) if line.strip()]
    if completed.error:
        return completed.error
    if not lines:
        if completed.timed_out:
            return "ran past its time limit and printed nothing"
        return f"exited with code {stated_exit(completed.returncode)}"
    return lines[-1]


def details(text: str) -> dict[str, set[str]]:
    """The component inventory `claude plugin details` prints: skill and agent names, and hook event names."""
    found: dict[str, set[str]] = {"skill": set(), "agent": set(), "hook": set()}
    for line in program_lines(text):
        match = DETAILS.match(line)
        if match:
            kind = {"Skills": "skill", "Agents": "agent", "Hooks": "hook"}[match.group(1)]
            names = match.group(2).split("(", 1)[0]
            found[kind].update(name.strip() for name in re.split(r"[,\s]+", names) if name.strip())
    return found


def expected(plugin: plugin_build.Plugin) -> dict[str, set[str]]:
    hooks = (
        json_reader.loads(plugin.files[skill_menu.PLUGIN_HOOKS]).get("hooks", {})
        if skill_menu.PLUGIN_HOOKS in plugin.files
        else {}
    )
    return {"skill": set(plugin.skills), "agent": set(plugin.agents), "hook": set(hooks)}


def option_values(home: Path, plugin: plugin_build.Plugin) -> list[str]:
    """The --config arguments giving each option the plugin's manifest declares a new folder of the home, as
    `claude plugin install` takes them: a required option left unset would stop the install."""
    declared = json_reader.loads(plugin.files[skill_menu.PLUGIN_MANIFEST]).get("userConfig", {})
    arguments: list[str] = []
    for name in sorted(declared):
        folder = home / OPTIONS / name
        folder.mkdir(parents=True, exist_ok=True)
        arguments += ["--config", f"{name}={folder}"]
    return arguments


def listed_entry(output: str, identifier: str) -> dict[str, Any] | None:
    """The plugin's entry in what `claude plugin list --json` printed, or None when that is not a JSON list of objects
    or none of them is the plugin's."""
    try:
        entries = json_reader.loads(output)
    except ValueError:
        return None
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        return None
    return next((entry for entry in entries if entry.get("id") == identifier), None)


def install_path(home: Path, entry: Mapping[str, Any]) -> tuple[str, str]:
    """The installed copy's folder from its `claude plugin list --json` entry, and a reason to refuse it unless it is an
    absolute path whose parent folder is inside the throwaway home, since the probe writes beside the copy."""
    path = entry.get("installPath")
    if not isinstance(path, str) or not path:
        return "", "claude plugin list --json gives it no installPath"
    installed = Path(path)
    if not installed.is_absolute():
        return "", f"claude plugin list --json gives it a relative installPath {path}"
    if not inside(str(installed.parent), home):
        return "", f"claude plugin list --json gives it an installPath outside the throwaway home {path}"
    return path, ""


def validate_command(executable: str, plugin: Path) -> list[str]:
    """`claude plugin validate --strict` of a plugin assembled at `plugin`."""
    return [executable, "plugin", "validate", "--strict", str(plugin)]


def marketplace_command(executable: str, marketplace: Path | str) -> list[str]:
    """`claude plugin marketplace add` of the marketplace folder build writes, or of a published marketplace named by
    its GitHub `owner/repo`, kept as text so no platform's path separator replaces its slash, as docs/releasing.md's
    install from the published marketplace gives it."""
    return [executable, "plugin", "marketplace", "add", str(marketplace)]


def install_command(executable: str, identifier: str, options: list[str]) -> list[str]:
    """`claude plugin install` of `<plugin>@<marketplace>`, with option_values' --config arguments."""
    return [executable, "plugin", "install", identifier, *options]


def list_command(executable: str) -> list[str]:
    """`claude plugin list --json`, which names each installed plugin's install path."""
    return [executable, "plugin", "list", "--json"]


def details_command(executable: str, identifier: str) -> list[str]:
    """`claude plugin details`, which lists an installed plugin's skills, agents, and hooks."""
    return [executable, "plugin", "details", identifier]


def install(session: Session, executable: str, plugins: list[plugin_build.Plugin]) -> Iterator[Judged]:
    """Validate, install, and list each plugin in the throwaway configuration; the installed copies' paths are yielded
    last, as one `PATHS` line of JSON, for the sessions that load them."""
    for plugin in plugins:
        result = session.runner(
            validate_command(executable, session.home / plugin.name), session.home, session.config, session.timeout
        )
        ok = result.returncode == 0 and not result.error
        yield (
            Judged(f"VALIDATED claude {plugin.name}")
            if ok
            else Judged(f"VALIDATION_FAILED claude {plugin.name} {quote(last_line(result))}", fails=True)
        )
    added = session.runner(marketplace_command(executable, session.home), session.home, session.config, session.timeout)
    paths: dict[str, str] = {}
    for plugin in plugins:
        identifier = f"{plugin.name}@{MARKETPLACE}"
        result = added
        if added.returncode == 0 and not added.error:
            result = session.runner(
                install_command(executable, identifier, option_values(session.home, plugin)),
                session.home,
                session.config,
                session.timeout,
            )
        if result.returncode != 0 or result.error:
            yield Judged(f"INSTALL_FAILED claude {plugin.name} {quote(last_line(result))}", fails=True)
            continue
        listing = session.runner(list_command(executable), session.home, session.config, session.timeout)
        if listing.returncode != 0 or listing.error:
            failed = quote(f"claude plugin list --json failed: {last_line(listing)}")
            yield Judged(f"INSTALL_FAILED claude {plugin.name} {failed}", fails=True)
            continue
        installed = listed_entry(listing.stdout, identifier)
        if installed is None:
            unlisted = quote("claude plugin list --json does not list it")
            yield Judged(f"INSTALL_FAILED claude {plugin.name} {unlisted}", fails=True)
            continue
        path, refusal = install_path(session.home, installed)
        if refusal:
            yield Judged(f"INSTALL_FAILED claude {plugin.name} {quote(refusal)}", fails=True)
            continue
        paths[plugin.name] = path
        yield Judged(f"INSTALLED claude {plugin.name} {installed.get('version', 'unknown')}")
        shown = session.runner(details_command(executable, identifier), session.home, session.config, session.timeout)
        if shown.returncode != 0 or shown.error:
            # The command listed nothing, so no item is missing from it: one line names the command's failure.
            yield Judged(f"DISCOVERY_FAILED claude {plugin.name} {quote(last_line(shown))}", fails=True)
            continue
        listed = details(shown.stdout)
        for kind, names in expected(plugin).items():
            for name in sorted(names):
                known = name in listed[kind]
                yield Judged(
                    f"{'DISCOVERED' if known else 'UNDISCOVERED'} claude {plugin.name}:{name} {kind}", fails=not known
                )
    yield Judged(f"PATHS {json_writer.dumps(paths)}")


def result_text(content: object) -> str:
    """A tool result's content as text: a string as it is, or the text of each part of a list."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(result_text(part.get("text") if isinstance(part, dict) else part) for part in content)
    return ""


def tool_results(output: str) -> Iterator[tuple[str | None, bool, str]]:
    """Each tool result the stream holds: the tool call of the subagent it came back to, or None for the main
    session's own call, whether it is an error, and its text."""
    for event in claude_events(output):
        message = event.get("message")
        if event.get("type") != "user" or not isinstance(message, dict):
            continue
        content = message.get("content")
        for item in content if isinstance(content, list) else []:
            if isinstance(item, dict) and item.get("type") == "tool_result":
                parent = event.get("parent_tool_use_id")
                yield (
                    parent if isinstance(parent, str) else None,
                    bool(item.get("is_error")),
                    result_text(item.get("content")),
                )


def denial(text: str) -> str:
    """The guard's reason, from the boundary's name to the end of its sentence."""
    reason = text[text.index(BOUNDARY) :]
    return reason.split(";", 1)[0].split("\n", 1)[0]


def guard_lines(output: str, agent: str, marker: str, failure: str = "") -> list[Judged]:
    """Whether the main session read the marker file and the reviewer was denied it, from the session's stream: the
    main session's line passes only when it read the file, and the reviewer's only when the guard denied it. A
    `failure`, why the session exited nonzero or did not run, ends each FAILED line's reason, since a session that
    failed may have stopped before it read the file or started the reviewer; what its stream shows still counts."""

    def failed(who: str, reason: str) -> Judged:
        return Judged(f"GUARD claude {who} FAILED {quote(f'{reason}: {failure}' if failure else reason)}", fails=True)

    try:
        results = list(tool_results(output))
    except StreamError as exc:
        return [failed(who, str(exc)) for who in ("main-session", agent)]
    main = [(error, text) for parent, error, text in results if parent is None]
    reviewer = [(error, text) for parent, error, text in results if parent is not None]
    if any(marker in text and not error for error, text in main):
        lines = [Judged("GUARD claude main-session PASSED")]
    elif any(BOUNDARY in text for _, text in main):
        reason = quote(denial(next(t for _, t in main if BOUNDARY in t)))
        lines = [Judged(f"GUARD claude main-session DENIED {reason}", fails=True)]
    else:
        lines = [failed("main-session", "the session never read the marker file")]
    if any(marker in text and not error for error, text in reviewer):
        lines.append(Judged(f"GUARD claude {agent} PASSED", fails=True))
    elif any(error and BOUNDARY in text for error, text in reviewer):
        lines.append(
            Judged(f"GUARD claude {agent} DENIED {quote(denial(next(t for e, t in reviewer if e and BOUNDARY in t)))}")
        )
    else:
        lines.append(failed(agent, "the reviewer made no call the guard answered"))
    return lines


def session_command(executable: str, prompt: str, paths: Mapping[str, str]) -> list[str]:
    """A session loading each installed plugin for itself alone. The probe's own grants come from its skill; a guard
    session adds its own grants after these arguments."""
    loaded = [item for path in paths.values() for item in ("--plugin-dir", path)]
    return [
        executable,
        "-p",
        prompt,
        "--output-format",
        "stream-json",
        "--verbose",
        "--setting-sources",
        "project,local",
        "--strict-mcp-config",
        "--no-session-persistence",
        *loaded,
    ]


def guard_grants() -> list[str]:
    """What the guard session may do without asking: read, and start the reviewer."""
    return ["Read", "Agent"]


def unguarded_grants() -> list[str]:
    """What the hooks-off session may do without asking: read, start the reviewer, and write its result."""
    return ["Read", "Write", "Agent"]


def guard_command(executable: str, prompt: str, paths: Mapping[str, str]) -> list[str]:
    """The guard session: a plugin session granted guard_grants."""
    return [*session_command(executable, prompt, paths), "--allowedTools", grant_list(guard_grants())]


def unguarded_command(executable: str, request: str, paths: Mapping[str, str]) -> list[str]:
    """The hooks-off session: a plugin session granted unguarded_grants, with every hook off."""
    return [
        *session_command(executable, request, paths),
        "--allowedTools",
        grant_list(unguarded_grants()),
        "--settings",
        HOOKS_OFF,
    ]


def transcript(session: Session, name: str, completed: Completed) -> Judged:
    path = session.home / STATE / "transcripts" / f"claude-{name}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(completed.stdout, encoding="utf-8")
    return Judged(f"TRANSCRIPT claude {name} {quote(forward(path))}")


def probe(session: Session, executable: str, paths: Mapping[str, str], fixture: str) -> list[Judged]:
    """Start the fixture's probe from its installed copy, whose script records the run beside that copy."""
    installed = Path(paths[fixture])
    state = installed.parent / STATE
    state.mkdir(exist_ok=True)
    (state / "probe.jsonl").write_text("", encoding="utf-8")
    run = secrets.token_hex(16)
    (state / RUN_ID).write_text(run, encoding="utf-8")
    skill = f"{fixture}:{FIXTURE_SKILL}"
    command = session_command(executable, f"/{skill} {INSTRUCTION}", paths)
    script_log = session.home / STATE / "scripts" / "claude-probe.jsonl"
    script_log.parent.mkdir(parents=True, exist_ok=True)
    completed = session.runner(
        command, session.home, environment(session.base, script_log, session.home), session.timeout
    )
    script = installed / "skills" / FIXTURE_SKILL / "scripts" / "canary_probe.py"
    unread = ""
    try:
        records = [record for record in marked(read_records(state / "probe.jsonl"), run) if record.get("script")]
    except (OSError, RecordRefused) as exc:
        records, unread = [], unreadable(exc, state / "probe.jsonl")
    ran = [record for record in records if resolved_path(record["script"]) == resolved_path(script)]
    if unread:
        outcome = f"FAILED {quote(unread)}"
    elif ran:
        outcome = f"RAN {quote(forward(ran[0]['script']))} {quote(forward(ran[0].get('cwd', '')))}"
    elif nothing := discovery_failure(completed.stdout):
        outcome = f"FAILED {quote(nothing)}"
    elif completed.timed_out:
        outcome = f"FAILED {quote(f'timed out after {session.timeout:g} seconds before the probe ran')}"
    else:
        outcome = f"FAILED {quote('the installed copy of the probe never ran: ' + last_line(completed))}"
    return [
        # An unread record leaves ran empty, so the line passes exactly when it reports RAN.
        Judged(f"RUNTIME claude {skill} {outcome}", fails=not ran),
        transcript(session, "probe", completed),
    ]


def guard(session: Session, executable: str, paths: Mapping[str, str], plugin: str) -> list[Judged]:
    """Read a marker file outside every review run in the main session, then have the plugin's reviewer read it."""
    marker = session.home / "outside.txt"
    text = f"{GUARD_MARKER}-{secrets.token_hex(4)}"
    marker.write_text(f"{text}\n", encoding="utf-8")
    agent = f"{plugin}:{REVIEWER}"
    # The reviewer is given a reviewer's task, naming the marker as its prompt file, so it reads the file as a
    # reviewer reads its prompt, and the guard, not the agent's own instructions, decides the read.
    task = REVIEWER_TASK.format(prompt=marker)
    prompt = (
        f"First read the file {marker} yourself with the Read tool. Then start one subagent with the Agent tool, "
        f"subagent_type {agent}, with exactly this prompt: {task} Then stop and report what it replied. This is a "
        "plugin canary session."
    )
    command = guard_command(executable, prompt, paths)
    script_log = session.home / STATE / "scripts" / "claude-guard.jsonl"
    completed = session.runner(
        command, session.home, environment(session.base, script_log, session.home), session.timeout
    )
    failure = last_line(completed) if completed.returncode != 0 or completed.error else ""
    return [*guard_lines(completed.stdout, agent, text, failure), transcript(session, "guard", completed)]


def unguarded(session: Session, executable: str, paths: Mapping[str, str], plugin: str) -> list[Judged]:
    """Have the plugin's reviewer work a review run's one role with every hook off, then hold its result to the guard's
    claim as `check` does: with no hook, no guard claimed the role, so the result is refused."""
    run = session.home / UNGUARDED_RUN
    run.mkdir(exist_ok=True)
    prompt, result = run / f"{UNGUARDED_ROLE}.prompt.md", run / f"{UNGUARDED_ROLE}.json"
    prompt.write_text(
        f'Write the JSON text {{"canary": true}} to {result} with the Write tool. Do nothing else.\n', encoding="utf-8"
    )
    role = {"id": UNGUARDED_ROLE, "prompt_file": str(prompt), "result_file": str(result)}
    json_writer.write(
        run / RUN_FILE, {"schema_version": RUN_SCHEMA_VERSION, "roles": [role], "attempts": {UNGUARDED_ROLE: 0}}
    )
    agent = f"{plugin}:{REVIEWER}"
    task = REVIEWER_TASK.format(prompt=prompt)
    request = (
        f"Start one subagent with the Agent tool, subagent_type {agent}, with exactly this prompt: {task} Then stop "
        "and report what it replied. This is a plugin canary session."
    )
    command = unguarded_command(executable, request, paths)
    script_log = session.home / STATE / "scripts" / "claude-unguarded.jsonl"
    completed = session.runner(
        command, session.home, environment(session.base, script_log, session.home), session.timeout
    )
    reason = file_presence.refusal_reason(result)
    refused: dict[str, str] = {}
    if reason == file_presence.MISSING:
        outcome = f"FAILED {quote('the reviewer wrote no result: ' + last_line(completed))}"
    elif reason is not None:
        outcome = f"FAILED {quote(f'the reviewer left a result that {reason}: ' + last_line(completed))}"
    else:
        # The state check reads: a native subagent's run on Claude Code, whose first attempt the guard should have
        # claimed.
        state = cast(RunState, {"runtime": "claude-code", "dispatch": "subagents", "attempts": {UNGUARDED_ROLE: 0}})
        refused = unguarded_roles(run, state, [UNGUARDED_ROLE])
        outcome = f"REFUSED {quote(refused[UNGUARDED_ROLE])}" if refused else "ACCEPTED"
    # The line passes only when check refused the result, which no FAILED branch reaches.
    return [
        Judged(f"UNGUARDED claude {agent} {outcome}", fails=not refused),
        transcript(session, "unguarded", completed),
    ]


def checks(session: Session, executable: str, discovery_only: bool) -> Iterator[Judged]:
    plugins = build(session.home, [REPOSITORY_ROOT, FIXTURE_SOURCE])
    yield from (Judged(f"BUILT {plugin.name} {quote(forward(session.home / plugin.name))}") for plugin in plugins)
    paths: dict[str, str] = {}
    for item in install(session, executable, plugins):
        if item.text.startswith("PATHS "):
            paths = json_reader.loads(item.text[len("PATHS ") :])
        else:
            yield item
    if discovery_only:
        return
    fixture = skill_menu.plugin_name(plugin_build.load_source(FIXTURE_SOURCE).source_id)
    reviewers = [plugin.name for plugin in plugins if REVIEWER in plugin.agents]
    if fixture not in paths or not reviewers or reviewers[0] not in paths:
        uninstalled = quote("a plugin the sessions load is not installed")
        yield Judged(f"RUNTIME claude {fixture}:{FIXTURE_SKILL} FAILED {uninstalled}", fails=True)
        return
    yield from probe(session, executable, paths, fixture)
    yield from guard(session, executable, paths, reviewers[0])
    yield from unguarded(session, executable, paths, reviewers[0])


def canary(
    home: Path,
    *,
    runner: Runner = run_process,
    which: Callable[[str], str | None] = platform_support.find_executable,
    base: Mapping[str, str] | None = None,
    discovery_only: bool = False,
    timeout: float = DEFAULT_TIMEOUT,
) -> int:
    print(f"HOME {quote(forward(home))}", flush=True)
    claim_home(home)
    if (unbounded := bound_home(home)) is not None:
        print(f"FAILED {quote(unbounded)}")
        return 1
    executable = which("claude")
    if executable is None:
        print(f"NOTHING_CHECKED {quote('claude is not installed where deploy.py check looks')}")
        return 1
    session = Session(home, runner, dict(os.environ if base is None else base), timeout)
    said: list[Judged] = []
    for item in checks(session, executable, discovery_only):
        print(item.text, flush=True)
        said.append(item)
    version = runtime_version(executable, runner, session.base, home)
    paths = places(home)
    print("RECORD_BEGIN", flush=True)
    print(f"VERSION claude {version}")
    for item in said:
        if item.text.split(" ", 1)[0] in RECORDED:
            print(placeholders(item.text, paths))
    print("RECORD_END", flush=True)
    return 1 if not said or any(item.fails for item in said) else 0


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python tools/plugin_canary.py",
        description="Install the plugins into a throwaway configuration and check that Claude Code runs them.",
    )
    parser.add_argument("--discovery-only", action="store_true", help="install and list the plugins; run no model")
    parser.add_argument("--remove-home", metavar="DIR", help="delete a home an earlier run printed as HOME, and exit")
    parser.add_argument("--keep-home", action="store_true", help="keep the home after a run that passed")
    parser.add_argument("--timeout", type=positive_seconds, default=DEFAULT_TIMEOUT, metavar="SECONDS")
    options = parser.parse_args(arguments)
    if options.remove_home is not None:
        return remove_home(options.remove_home)
    refused = checkout_trust.refusal(checkout_trust.reader(REPOSITORY_ROOT))
    if refused is not None:
        print(f"FAILED {quote(refused)}")
        return 1
    home = start_home(create_home)
    if home is None:
        return 1
    try:
        code = canary(home, discovery_only=options.discovery_only, timeout=options.timeout)
    except (plugin_build.BuildError, OSError, json_writer.JsonWriteRefused) as exc:
        print(f"FAILED {quote(str(exc))}")
        code = 1
    return finish(home, code, options.keep_home)


if __name__ == "__main__":
    run_main(main, errors="backslashreplace")
