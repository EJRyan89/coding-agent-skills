"""Start each runtime command line this repository builds, signed out, and report whether its runtime parses it.

Usage:
  python tools/runtime_command_lines.py [--runtime NAME ...] [--timeout SECONDS] [--summary FILE]

Every command line comes from the function that builds it for a real run, never from a copy here: the Copilot CLI
review host's `copilot_command` in ejryan89-code-review-core, `run_command` in tools/runtime_canary.py,
`claude_command` and `trigger_command` in tools/skill_evals_runs.py, the plugin canary's sessions and its
`claude plugin` validate, marketplace add, install, list, and details commands in tools/plugin_canary.py, the last
started in its order on this checkout's plugins assembled as it assembles them, the skill listings and the Codex
catalog in deployer/discovery.py, the Codex sandbox probe in deployer/tools.py, and the Codex and Copilot CLI passes of
docs/releasing.md's "Outside review" in tools/outside_review.py. A builder that reads the
runtime's version is given the version the installed runtime's `--version` prints, so the line checked is the one a
real run would start there.

Each command line is checked twice. Each flag it passes is looked for in its runtime's help for the subcommand it
starts, such as `codex exec --help`. Then it is started signed out, with a prompt on its stdin for the review host and
the outside review, which read theirs there, and nothing for the rest, in a throwaway home that is a git
repository of its own, as the real runs make the folder they start in, or in the review host's own workspace: its
environment keeps only the variables a program needs to start, every home and configuration folder is inside the
throwaway home, every request goes to a proxy nothing listens on, and Copilot CLI's auto-update is off. So no runtime
finds a sign-in or reaches a model, and the start shows only whether the runtime got past parsing its arguments. A
start is ended at --timeout (default 30 seconds) with every process it started.

It prints one fact per line:

  VERSION <runtime> <version>                        what its --version prints, or unknown
  SAMPLE_BEHIND <runtime> <sample> <recorded> <version>  a sample of its output captured under
                                                     tests/fixtures/captured-output records an older version, so it
                                                     is due to be captured again (tools/captured_samples.py); never
                                                     a failure
  MISSING <runtime> "<reason>"                       it is not installed where deploy.py check looks; exit 1
  UNSAFE <runtime> "<reason>"                        it cannot be started signed out, or git cannot make its
                                                     throwaway home a repository of its own, so none of its command
                                                     lines is started; exit 1
  HELP_FAILED <runtime> <command> "<reason>"         the help its flags are looked for in could not be read: it
                                                     could not start, did not finish, or exited non-zero; the line
                                                     is still started and judged, with no UNLISTED; exit 1
  MODEL_DIFFERS claude <alias> <pinned> <resolved>   Claude Code resolves the alias to another model ID than the one
                                                     the skill evaluations pin under its name; never a failure
  ACCEPTED <runtime> <command>                       it got past its arguments: it ended at sign-in or at the
                                                     unreachable model, still ran at the time limit having started its
                                                     session, or finished with status 0
  ACCEPTED <runtime> <command> UNLISTED "<flags>"    the same, though its help lists none of these flags
  REMOVED <runtime> <command> <flag> "<message>"     it refused the flag as unknown, removed, or renamed; exit 1
  REFUSED <runtime> <command> "<message>"            it refused its arguments another way, such as a value; exit 1
  FAILED <runtime> <command> "<message>"             it could not start, or ended without reaching its session and
                                                     without an argument error, or, for an alias, ended without
                                                     naming the model it resolves to; exit 1

Claude Code is also started once on each alias of a model that MODELS in tools/skill_evals_records.py pins, as the
command `model-alias-<alias>`. Its init event names the model the alias resolves to before any request, so the check
needs no model. An alias moves with a release (https://code.claude.com/docs/en/model-config): on the latest one a
MODEL_DIFFERS line means the pinned ID has fallen behind, and on an older one it can mean that the runtime has. It
cannot see an alias that a provider, an organization's settings, or an ANTHROPIC_DEFAULT_*_MODEL variable sends
elsewhere, nor one that a signed-in session resolves differently, and it sees a move only when it next runs.

A message is the runtime's own, with the throwaway home named <temp>, this checkout <source>, and the profile folder
<home>. With --summary FILE it also appends a Markdown table of the same facts to FILE, as the workflow does with its
step summary.

Exit status:
  0  every runtime command line was started and accepted
  1  a line the facts above end in exit 1, such as MISSING, REMOVED, or REFUSED, or a last line FAILED <reason>
  2  a usage error

It is the check .github/workflows/runtime-command-lines.yml runs weekly on the latest release of every runtime, on a
fresh Windows runner and a fresh Linux one. It starts no model, so tests/run_validation.py could run it, but it reads
the runtimes installed on the machine, so it is a scheduled signal and never a required check.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import os
import re
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import private_folder
import search_boundary
from flat_text import flat_text, single_line
from git_client import GitError
from markdown_literal import markdown_line
from process_exit import stated_exit
from runtime_support import NAMED_RUNTIMES, RuntimeTable
from runtime_support import RUNTIMES as RUNTIME_NAMES
from seconds_option import positive_seconds
from skill_roots import sibling_scripts
from text_lines import program_lines

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))
from review_config import REVIEWER_EFFORTS
from review_hosts import (
    COPILOT_SYNC_SESSION_VERSION,
    copilot_added_roots,
    copilot_command,
    isolated_copilot_environment,
)

from deployer import discovery, platform_support
from deployer import tools as deployer_tools
from tools import captured_samples, claude_stream, outside_review, plugin_canary, runtime_canary, skill_evals_runs
from tools.runtime_canary import RUNTIMES, Completed, quote
from tools.skill_evals_records import MODELS, names_model

DEFAULT_TIMEOUT = 30.0
# A port nothing listens on, so a runtime that found a credential after all could still reach no model through it.
UNREACHABLE_PROXY = "http://127.0.0.1:9"
PROXY_VARIABLES = ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "https_proxy", "http_proxy", "all_proxy")
# The variables naming each runtime's, and GitHub CLI's, configuration folder, and the folder signed_out puts each in
# under its home. They are named here, where runtime_changelogs reads them from the code, since signed_out builds no
# environment on a machine whose GitHub CLI sits beside the runtime or Node.js.
CONFIGURATION_VARIABLES = ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "COPILOT_HOME", "GH_CONFIG_DIR")
CONFIGURATION_FOLDERS = dict(zip(CONFIGURATION_VARIABLES, (".claude", ".codex", ".copilot", ".gh"), strict=True))
# What a builder is given where a real run gives its own: the canary's fixture skill, a request, and a plugin.
REQUEST = "runtime command line check"
REVIEWED_SKILL = "review-prs"
PLUGIN = "runtime-command-lines"

# How each runtime's argument parser refuses a flag, naming it: Claude Code's commander ("unknown option"), Codex's and
# Copilot CLI's clap ("unexpected argument ... found"), and Copilot's own refusal of a flag it dropped.
FLAG_REFUSALS = (
    re.compile(r"unknown option '(?P<flag>-[^'\s]+)'"),
    re.compile(r"unexpected argument '(?P<flag>-[^'\s]+)' found"),
    re.compile(r"(?<![\w-])(?P<flag>--?[A-Za-z][\w-]*) (?:was|has been) (?:removed|renamed)"),
)
# How each parser refuses its arguments without naming an unknown flag: a value, a missing value, or a count, and
# Copilot CLI's refusal of any argument it does not know, an unknown flag among them, which names none.
ARGUMENT_REFUSALS = re.compile(
    r"^\s*error: (?:invalid value|option '[^']+' argument|too many arguments|missing required argument|"
    r"the following required arguments|the argument '[^']+' cannot be used|a value is required|"
    r"invalid command format)",
    re.MULTILINE | re.IGNORECASE,
)
# What each runtime prints once it is past its arguments and has started its session, signed out: Claude Code's init
# event or its sign-in refusal, Codex exec's sign-in refusal or, before Codex 0.176.0, its thread start, after which it
# retried the unreachable model until the time limit, and Copilot CLI's sign-in refusal. Codex refuses in `run_main` of
# codex-rs/exec/src/lib.rs (https://github.com/openai/codex/blob/main/codex-rs/exec/src/lib.rs), which is handed the
# arguments clap has already parsed and refuses after it has read every `-c` override, so a flag or value it does not
# take is still refused first; judge reads each argument refusal before this in any case.
SESSION_STARTED: RuntimeTable[re.Pattern[str]] = {
    "claude-code": re.compile(r'"subtype":"init"|Not logged in'),
    "codex": re.compile(r'"type":"thread\.started"|Not logged in\. Run `codex login`'),
    "copilot-cli": re.compile(r"No authentication information found"),
}
# The facts that end the check in exit 1, and those about a runtime rather than one of its command lines.
FAILING = frozenset({"MISSING", "UNSAFE", "HELP_FAILED", "REMOVED", "REFUSED", "FAILED"})
RUNTIME_FACTS = frozenset({"VERSION", "MISSING", "UNSAFE"})
# The summary's verdict when no line failed.
ALL_ACCEPTED = "Every runtime accepted every command line."

# Starts a program with its arguments, working directory, environment, time limit, and all it reads on stdin, and
# returns what it did, a failure to start it included, never raising for the run itself.
Starter = Callable[[list[str], Path, dict[str, str], float, str], Completed]


def start(arguments: list[str], cwd: Path, environment: dict[str, str], timeout: float, stdin: str) -> Completed:
    """Run the program as the runtime canary runs a runtime, within `timeout` in its own process tree, which the limit
    ends with every process it started, with `stdin` all it reads there."""
    return runtime_canary.run_process(arguments, cwd, environment, timeout, stdin.encode("utf-8"))


@dataclass(frozen=True)
class Fact:
    """One line a watch prints, its word and then its values, which its summary reads from here and never by splitting
    the line back into fields, since a value that holds a space, as a path may, would move every later one."""

    kind: str
    values: tuple[str, ...]
    # The index of each value the line quotes, as text that may hold a space or a quote.
    quoted: tuple[int, ...] = ()

    def shown(self, start: int = 0) -> str:
        """The values from `start` on, as the line prints them."""
        return " ".join(
            quote(value) if index in self.quoted else value for index, value in enumerate(self.values) if index >= start
        )

    @property
    def line(self) -> str:
        return f"{self.kind} {self.shown()}"


def behind_facts(
    samples: Sequence[captured_samples.Sample], runtime: str, version: tuple[int, ...], label: str
) -> list[Fact]:
    """SAMPLE_BEHIND, by `label`, for each of `samples` of `runtime` older than `version`."""
    return [
        Fact("SAMPLE_BEHIND", (label, item.path, item.recorded, item.latest))
        for item in captured_samples.behind(list(samples), runtime, version, label)
    ]


@dataclass(frozen=True)
class CommandLine:
    """One command line a builder made, with where and how the check starts it."""

    runtime: str
    name: str
    arguments: list[str]
    cwd: Path
    environment: dict[str, str] = field(repr=False)
    # What a real run writes to its stdin, which is all it reads there.
    stdin: str = ""
    # The alias it starts Claude Code's session on, when it is started to show the model that alias resolves to.
    alias: str | None = None

    @property
    def subcommand(self) -> list[str]:
        """The words after the program that choose its subcommand, whose help lists the flags it takes."""
        words: list[str] = []
        for argument in self.arguments[1:]:
            if argument.startswith("-"):
                break
            words.append(argument)
        return words

    @property
    def flags(self) -> list[str]:
        """Each flag the command line passes, without a value joined to it by `=`, in order, each once."""
        found = [argument.split("=", 1)[0] for argument in self.arguments[1:] if re.match(r"-{1,2}[A-Za-z]", argument)]
        return list(dict.fromkeys(found))


class Unsafe(Exception):
    """The runtime cannot be started signed out, so it is not started."""


def without_gh(search_path: str, executable: str) -> str:
    """`search_path` without each directory that holds GitHub CLI, since Copilot CLI signs in with `gh auth token`,
    which on Windows answers from the credential store whatever its configuration folder says, and skips that only when
    no `gh` is on its search path. Raise Unsafe when the runtime's own directory or Node.js's holds `gh` too."""
    directories = [directory for directory in search_path.split(os.pathsep) if directory]
    node = platform_support.find_on_path("node", search_path)
    needed = {platform_support.path_key(Path(program).parent) for program in (executable, node) if program}
    kept = []
    for directory in directories:
        if platform_support.find_on_path("gh", directory) is None:
            kept.append(directory)
        elif platform_support.path_key(directory) in needed:
            raise Unsafe(
                f"GitHub CLI is in {directory}, beside the runtime or Node.js, so its sign-in cannot be hidden"
            )
    return os.pathsep.join(kept)


def signed_out(home: Path, executable: str, base: Mapping[str, str] | None = None) -> dict[str, str]:
    """An environment in which no runtime finds a sign-in or reaches a model: the variables a program needs to start,
    taken from `base` or this process, a PATH without GitHub CLI, every home and runtime configuration folder inside
    `home`, every request through UNREACHABLE_PROXY, and Copilot CLI on the version installed."""
    environment = platform_support.signed_out_environment(os.environ if base is None else base, home)
    environment["PATH"] = without_gh(environment.get("PATH", ""), executable)
    folders = {name: home / folder for name, folder in CONFIGURATION_FOLDERS.items()}
    for folder in folders.values():
        folder.mkdir(parents=True, exist_ok=True)
    return {
        **environment,
        **{name: str(folder) for name, folder in folders.items()},
        **dict.fromkeys(PROXY_VARIABLES, UNREACHABLE_PROXY),
        "NO_PROXY": "",
        **runtime_canary.PINNED_VERSION,
    }


def claude_lines(executable: str, root: Path, environment: dict[str, str]) -> list[CommandLine]:
    """The canary's, the skill evaluations', and the plugin canary's Claude Code sessions, then the plugin canary's
    `claude plugin` commands, in the order it starts them, on this checkout's plugins assembled as it assembles them:
    the plugin with options is the one validated and installed, so its install passes --config. Last is a session on
    each alias of a model the skill evaluations pin."""
    home = root / "home"
    agents = home / skill_evals_runs.STATE / skill_evals_runs.AGENTS
    agents.parent.mkdir(parents=True, exist_ok=True)
    agents.write_text("{}", encoding="utf-8")
    plugin = root / "plugin"
    plugin.mkdir(exist_ok=True)
    paths = {PLUGIN: str(plugin)}
    marketplace = root / "marketplace"
    built_plugins = plugin_canary.build(marketplace, [runtime_canary.REPOSITORY_ROOT])
    configured = next(item for item in built_plugins if plugin_canary.option_values(marketplace, item))
    identifier = f"{configured.name}@{plugin_canary.MARKETPLACE}"
    built = {
        "runtime-canary": runtime_canary.run_command("claude", executable, runtime_canary.FIXTURE_SKILL, home),
        "skill-evals-review": skill_evals_runs.claude_command(executable, REQUEST, home, REVIEWED_SKILL),
        "skill-evals-trigger": skill_evals_runs.trigger_command(executable, REQUEST, skill_evals_runs.SESSION_MODEL),
        "plugin-canary-probe": plugin_canary.session_command(executable, REQUEST, paths),
        "plugin-canary-guard": plugin_canary.guard_command(executable, REQUEST, paths),
        "plugin-canary-unguarded": plugin_canary.unguarded_command(executable, REQUEST, paths),
        "plugin-canary-validate": plugin_canary.validate_command(executable, marketplace / configured.name),
        "plugin-canary-marketplace": plugin_canary.marketplace_command(executable, marketplace),
        "plugin-canary-install": plugin_canary.install_command(
            executable, identifier, plugin_canary.option_values(marketplace, configured)
        ),
        "plugin-canary-list": plugin_canary.list_command(executable),
        "plugin-canary-details": plugin_canary.details_command(executable, identifier),
        "import-records": claude_stream.context_command(executable),
    }
    aliases = [
        CommandLine(
            "claude",
            f"model-alias-{alias}",
            skill_evals_runs.request_command(executable, REQUEST, alias),
            home,
            environment,
            alias=alias,
        )
        for alias in MODELS
    ]
    return [*(CommandLine("claude", name, arguments, home, environment) for name, arguments in built.items()), *aliases]


def codex_lines(executable: str, root: Path, environment: dict[str, str]) -> list[CommandLine]:
    """The canary's Codex exec session, the deployer's skill listing and catalog, `check`'s sandbox probe, and the
    outside review's pass, which reads its prompt from stdin."""
    home = root / "home"
    built = {
        "runtime-canary": runtime_canary.run_command("codex", executable, runtime_canary.FIXTURE_SKILL, home),
        "skill-listing": discovery.listing_command("codex", executable),
        "skill-catalog": discovery.catalog_command(executable),
        "sandbox-probe": deployer_tools.codex_sandbox_command(executable),
    }
    return [
        *(CommandLine("codex", name, arguments, home, environment) for name, arguments in built.items()),
        CommandLine(
            "codex",
            "outside-review",
            outside_review.codex_command(executable, home, root / "outside-review.md"),
            home,
            environment,
            REQUEST,
        ),
    ]


def copilot_lines(
    executable: str, root: Path, environment: dict[str, str], version: tuple[int, ...] | None
) -> list[CommandLine]:
    """The review host's Copilot CLI review, in the isolation it builds, the canary's session, the skill listing,
    and the outside review's pass, which reads its prompt from stdin. A version that cannot be read is taken to be the
    latest, as the canary takes it."""
    home = root / "home"
    version = version or COPILOT_SYNC_SESSION_VERSION
    # The reviewer below the run directory and the isolation in it, as a run lays them out.
    run_directory = root / "review-run"
    materialized = run_directory / "reviewer"
    materialized.mkdir(parents=True, exist_ok=True)
    workspace, review_environment = isolated_copilot_environment(
        run_directory / "copilot-isolation-1", environment, added_roots=copilot_added_roots(run_directory)
    )
    review = copilot_command(
        executable,
        version=version,
        run_directory=run_directory,
        materialized_root=materialized,
        result_path=run_directory / "result.json",
        effort=sorted(REVIEWER_EFFORTS)[0],
    )
    return [
        # The host writes the review's prompt on stdin, which is all Copilot reads there.
        CommandLine("copilot", "review-host", review, workspace, review_environment, REQUEST),
        CommandLine(
            "copilot",
            "runtime-canary",
            runtime_canary.run_command("copilot", executable, runtime_canary.FIXTURE_SKILL, home, version=version),
            home,
            environment,
        ),
        CommandLine("copilot", "skill-listing", discovery.listing_command("copilot", executable), home, environment),
        CommandLine(
            "copilot",
            "outside-review",
            outside_review.copilot_command(executable, home, version),
            home,
            environment,
            REQUEST,
        ),
    ]


def command_lines(
    runtime: str, executable: str, root: Path, environment: dict[str, str], version: tuple[int, ...] | None
) -> list[CommandLine]:
    (root / "home").mkdir(parents=True, exist_ok=True)
    if runtime == "claude":
        return claude_lines(executable, root, environment)
    if runtime == "codex":
        return codex_lines(executable, root, environment)
    if runtime == "copilot":
        return copilot_lines(executable, root, environment, version)
    raise ValueError(f"no command lines for {runtime}")


def own_message(completed: Completed) -> str:
    """What the runtime said last, on one line: why it could not start, else its last line of stderr, else of
    stdout, else that it printed nothing, with its status where it ended by itself."""
    for stream in (completed.stderr, completed.stdout):
        lines = [line.strip() for line in program_lines(stream) if line.strip()]
        if lines:
            return completed.error or single_line(lines[-1])
    if completed.error:
        return completed.error
    if completed.timed_out:
        return "it printed nothing"
    return f"exited with status {stated_exit(completed.returncode)} and printed nothing"


def judge(line: CommandLine, completed: Completed, unlisted: Sequence[str], timeout: float) -> Fact:
    """The one fact the start shows about the command line."""
    label = (line.runtime, line.name)
    if completed.error:
        return Fact("FAILED", (*label, completed.error), (2,))
    output = f"{completed.stderr}\n{completed.stdout}"
    for pattern in FLAG_REFUSALS:
        found = pattern.search(output)
        if found:
            message = next(text for text in program_lines(output) if found.group(0) in text)
            return Fact("REMOVED", (*label, found.group("flag"), single_line(message.strip())), (3,))
    refused = ARGUMENT_REFUSALS.search(output)
    if refused:
        message = program_lines(output[refused.start() :])[0]
        return Fact("REFUSED", (*label, single_line(message.strip())), (2,))
    started = SESSION_STARTED[NAMED_RUNTIMES[line.runtime]].search(output)
    if started or (completed.returncode == 0 and not completed.timed_out):
        return Fact("ACCEPTED", (*label, "UNLISTED", " ".join(unlisted)), (3,)) if unlisted else Fact("ACCEPTED", label)
    if completed.timed_out:
        late = f"it showed no session start within {timeout:g} seconds: {own_message(completed)}"
        return Fact("FAILED", (*label, late), (2,))
    return Fact("FAILED", (*label, own_message(completed)), (2,))


def resolved_model(output: str) -> str:
    """The model ID the session's init event names; raise StreamError when the stream has no such event, the event names
    none, or the stream cannot be read as far as it."""
    for event in claude_stream.events(output):
        if event.get("type") == "system" and event.get("subtype") == "init":
            model = event.get("model")
            if isinstance(model, str) and model:
                return model
            raise claude_stream.StreamError("its init event names no model")
    raise claude_stream.StreamError("its stream holds no init event")


def alias_facts(line: CommandLine, alias: str, completed: Completed, accepted: Fact) -> list[Fact]:
    """What an accepted start on an alias shows: MODEL_DIFFERS after `accepted` when the alias resolves to another
    model ID than MODELS pins, and FAILED alone when the start names no model, since the two cannot be compared."""
    try:
        model = resolved_model(completed.stdout)
    except claude_stream.StreamError as exc:
        return [Fact("FAILED", (line.runtime, line.name, str(exc)), (2,))]
    if names_model(model, MODELS[alias]):
        return [accepted]
    return [accepted, Fact("MODEL_DIFFERS", (line.runtime, alias, MODELS[alias], model))]


def listed(flag: str, help_text: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(flag)}(?![\w-])", help_text) is not None


def check(
    runtime: str,
    executable: str,
    root: Path,
    runner: Starter,
    timeout: float,
    environment: dict[str, str],
    samples: Sequence[captured_samples.Sample] = (),
) -> Iterator[Fact]:
    """VERSION, SAMPLE_BEHIND for each of `samples` of the runtime older than it, then one fact per command line the
    repository builds for `runtime`, and MODEL_DIFFERS after one whose alias resolves to another ID than is pinned."""
    version = runtime_canary.read_version(
        executable,
        lambda arguments, cwd, variables, limit: runner(arguments, cwd, variables, limit, ""),
        environment,
        root,
    )
    yield Fact("VERSION", (runtime, runtime_canary.version_text(version)))
    if version:
        yield from behind_facts(samples, NAMED_RUNTIMES[runtime], version, runtime)
    helps: dict[tuple[str, ...], tuple[str, str]] = {}
    for line in command_lines(runtime, executable, root, environment, version):
        words = tuple(line.subcommand)
        if words not in helps:
            shown = runner([executable, *words, "--help"], line.cwd, line.environment, timeout, "")
            helps[words] = (f"{shown.stdout}\n{shown.stderr}", help_failure(shown, timeout))
        help_text, failure = helps[words]
        if failure:
            yield Fact("HELP_FAILED", (line.runtime, line.name, failure), (2,))
        unlisted = [] if failure else [flag for flag in line.flags if not listed(flag, help_text)]
        completed = runner(line.arguments, line.cwd, line.environment, timeout, line.stdin)
        fact = judge(line, completed, unlisted, timeout)
        if line.alias is not None and fact.kind == "ACCEPTED":
            yield from alias_facts(line, line.alias, completed, fact)
        else:
            yield fact


def help_failure(shown: Completed, timeout: float) -> str:
    """Why a runtime's help could not be read, so its flags cannot be looked for there, or "" when it was."""
    if shown.error:
        return shown.error
    if shown.timed_out:
        return f"its help did not finish within {timeout:g} seconds"
    if shown.returncode != 0:
        return f"its help exited with status {stated_exit(shown.returncode)}: {own_message(shown)}"
    return ""


def bound_home(home: Path) -> None:
    """Make the throwaway home a git repository of its own, as the canaries and the skill evaluations make the home
    their sessions start in, so a runtime started there reads project skills and agents from it alone; raise Unsafe
    with git's reason when git cannot, which ends that runtime's lines and no other's."""
    try:
        search_boundary.bound_search(home)
    except GitError as exc:
        raise Unsafe(f"{runtime_canary.UNBOUNDED}: {flat_text(str(exc))}") from exc


def runtime_lines(
    runtime: str,
    executable: str | None,
    root: Path,
    runner: Starter,
    timeout: float,
    samples: Sequence[captured_samples.Sample] = (),
) -> Iterator[Fact]:
    if executable is None:
        yield Fact("MISSING", (runtime, "it is not installed where deploy.py check looks"), (1,))
        return
    try:
        environment = signed_out(root / "home", executable)
        bound_home(root / "home")
    except Unsafe as exc:
        yield Fact("UNSAFE", (runtime, str(exc)), (1,))
        return
    yield from check(runtime, executable, root, runner, timeout, environment, samples)


def failed(facts: Sequence[Fact]) -> bool:
    """Whether any fact shows a command line refused, a runtime missing, or a start that could not be made safely."""
    return any(fact.kind in FAILING for fact in facts)


def summary(facts: Sequence[Fact]) -> str:
    """A Markdown table of the facts, one row per runtime version or command line: the runtime, then the command line
    or the sample a fact names, else the fact's word, then the rest of the fact as its line prints it, each cell written
    through markdown_line, as literal text on one line, since a fact quotes the runtime's own output."""
    rows = ["## Runtime command lines", "", "| Runtime | Command line | Outcome |", "| --- | --- | --- |"]
    for fact in facts:
        if fact.kind in RUNTIME_FACTS:
            cells = (fact.values[0], fact.kind.lower(), fact.shown(1))
        else:
            cells = (fact.values[0], fact.values[1], f"{fact.kind} {fact.shown(2)}".strip())
        rows.append(f"| {' | '.join(markdown_line(cell) for cell in cells)} |")
    count = sum(1 for fact in facts if fact.kind in FAILING)
    verdict = f"{count} line(s) failed." if count else ALL_ACCEPTED
    return "\n".join([*rows, "", verdict, ""]) + "\n"


def run(
    runtimes: Sequence[str],
    timeout: float,
    root: Path,
    runner: Starter = start,
    which: Callable[[str], str | None] = platform_support.find_executable,
    say: Callable[[str], None] = print,
    samples: Sequence[captured_samples.Sample] | None = None,
) -> list[Fact]:
    """Check each runtime's command lines from `root`, printing each fact's line as it is made, with each path under
    `root`, this checkout, and the profile folder named by its placeholder; return the facts as printed. The samples
    aged against each runtime's version are `samples`, or those this checkout records."""
    paths = {root: "<temp>", runtime_canary.REPOSITORY_ROOT: "<source>", platform_support.home_directory(): "<home>"}
    if samples is None:
        samples = captured_samples.read(runtime_canary.REPOSITORY_ROOT, RUNTIME_NAMES)
    facts: list[Fact] = []
    for runtime in runtimes:
        for fact in runtime_lines(runtime, which(runtime), root / runtime, runner, timeout, samples):
            shown = replace(fact, values=tuple(runtime_canary.placeholders(value, paths) for value in fact.values))
            say(shown.line)
            facts.append(shown)
    return facts


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0] if __doc__ else None)
    parser.add_argument("--runtime", action="append", choices=RUNTIMES, help="check only this runtime; repeatable")
    parser.add_argument("--timeout", type=positive_seconds, default=DEFAULT_TIMEOUT, metavar="SECONDS")
    parser.add_argument("--summary", type=Path, metavar="FILE", help="append a Markdown table of the facts to FILE")
    namespace = parser.parse_args(arguments)
    with tempfile.TemporaryDirectory(
        prefix="runtime-command-lines-", dir=private_folder.temporary_directory()
    ) as directory:
        facts = run(namespace.runtime or list(RUNTIMES), namespace.timeout, Path(directory))
    if namespace.summary is not None:
        with namespace.summary.open("a", encoding="utf-8") as stream:
            stream.write(summary(facts))
    return 1 if failed(facts) else 0


if __name__ == "__main__":
    run_main(main)
