"""List the skills Codex and GitHub Copilot CLI discover, without starting a model.

Copilot CLI prints its skills with `copilot skill list --json`, one entry per name: the copy it will use. Codex CLI
has no listing command; its app server answers a `skills/list` request, a JSON-RPC message on stdin, with every copy
it finds, user-only skills included, and those it could not load with its reasons, and needs no sign-in to do so. The
app server is experimental, so a Codex release may change that answer. `codex debug prompt-input` is no substitute: it
lists only the skills the model may choose for itself, so it leaves user-only skills out, which is what makes it the
check that a user-only skill stays out of the model's catalog.
"""

from __future__ import annotations

import contextlib
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import IO

import json_reader
import json_writer
from bounded_process import KILL_WAIT_SECONDS, ProcessTree, read_back, without_repository_variables
from name_lists import listed_names
from process_exit import stated_exit
from runtime_support import NAMED_RUNTIMES, RUNTIME_NAMES, RUNTIME_TITLES, RuntimeTable
from text_lines import program_lines

from . import platform_support

# Each runtime's listing names its field skills, a word the manifest also uses as a key; neither listing is a manifest.
# Commands whose program the commands reader cannot read, by the scope that starts them, and why.
COMMANDS_ALLOWED = {
    "converse": "starts the runtime command line its caller builds from the program deployer.tools located",
}


OWNER_ONLY_ALLOWED = {
    "_start": "starts a runtime's app server with its stdin and stdout pipes held open for a conversation, which "
    "run_bounded's bounded run cannot hold",
}
POLICED_CALL_ALLOWED = {
    "_start": "takes its process tree's start options, creationflags on Windows and start_new_session elsewhere, which "
    "job_tree builds for each platform",
}
KINDS_ALLOWED = {
    "parse_copilot": "reads Copilot CLI's skill listing, whose field is named skills",
    "parse_codex": "reads the Codex app server's skills/list answer, whose field is named skills",
}

# The arguments each runtime lists its skills with, which discover reads the answer to.
LISTING_ARGUMENTS: RuntimeTable[tuple[str, ...]] = {
    "codex": ("app-server",),
    "copilot-cli": ("skill", "list", "--json"),
}
RUNTIME_ALLOWED = {
    "LISTING_ARGUMENTS claude-code": "Claude Code reads the deployed skills themselves, through no adapter to find",
}
# The runtimes listed, by their short names, and the title each is reported under.
RUNTIMES = tuple(RUNTIME_NAMES[runtime] for runtime in LISTING_ARGUMENTS)
LABELS = {RUNTIME_NAMES[runtime]: RUNTIME_TITLES[runtime] for runtime in LISTING_ARGUMENTS}
DEFAULT_TIMEOUT = 120
# The most a listing keeps of what a runtime writes, in characters of its output and bytes of its errors: far more than
# any skill listing, Codex's catalog included, so a runtime that writes without end is refused long before its deadline
# rather than held in memory until it.
LISTING_OUTPUT_LIMIT = 16 * 1024 * 1024


class Overflowed:
    """What the reader queues in place of a line once the runtime's output has passed LISTING_OUTPUT_LIMIT."""


OVERFLOWED = Overflowed()
# What the reader queues for the listing to take: a line, OVERFLOWED, or None at the end of the output.
QueuedLine = str | Overflowed | None
# How long a program may take to exit once its stdin closes, before it is killed.
CLOSE_GRACE = 5
CODEX_LIST_ID = 1
# The model-free view of the skills Codex offers the model, which leaves out a skill only the user may start.
CODEX_CATALOG = ("debug", "prompt-input")
# Codex's skills message is Codex's own output, whose backticks quote a value in a line format Codex writes, not
# Markdown's code spans, so markdown_sections is not its reader.
LANGUAGE_READER_ALLOWED = {
    "CODEX_CATALOG_ROOT": "reads Codex's skills message, whose backticks quote a value in Codex's own line format",
}
# Each pattern reads one line of the skills message, as program_lines splits it, whole.
CODEX_CATALOG_ROOT = re.compile(r"- `(r\d+)` = `([^`]+)`")
# A skill's file runs from its last "(file: " to the line's closing parenthesis, so an absolute path holding a space
# or a parenthesis, as a home such as D:/Profiles/A Name (Work) does, is read whole. A plugin's skill is named
# <plugin>:<skill>, as computer-use:computer-use or spreadsheets:Spreadsheets, and is read under that whole name: a
# deployed adapter's name holds no colon, so the catalog never offers a plugin's skill as an adapter of its bare name.
CODEX_CATALOG_SKILL = re.compile(r"- ((?:[\w.-]+:)?[\w.-]+): .*\(file: (\S.*)\)")
# The heading of the skills message's list of skills, under which every list item is one skill.
CODEX_CATALOG_SKILLS = "### Available skills"
# Filesystem writes that tests/run_validation.py allows outside deployer/fsops.py, with the reason.
FSOPS_ALLOWED = {
    "tempfile.TemporaryFile": "a runtime's stderr is captured in an unnamed file under the system temporary directory, "
    "outside every managed root, which closing it deletes; it changes no deployed state",
}


@dataclass(frozen=True)
class Listed:
    """One copy of a skill a runtime lists: its directory, with forward slashes, and whether it is enabled."""

    directory: str
    enabled: bool


Listing = dict[str, list[Listed]]


@dataclass(frozen=True)
class Refused:
    """A skill a runtime found but could not load: its directory, with forward slashes, and the runtime's reason."""

    directory: str
    reason: str


@dataclass(frozen=True)
class Discovered:
    """What a runtime lists, and the skills it found but could not load."""

    listing: Listing
    refused: tuple[Refused, ...] = ()


class ListingError(Exception):
    """The runtime could not list its skills; the message says why."""


# Starts a program in a directory with an environment, writes each request as a line on its stdin, and returns its
# stdout lines up to and including the first one `answered` accepts, or to the end when there is none.
Converse = Callable[[list[str], Path, Mapping[str, str], list[str], "Callable[[str], bool] | None", float], list[str]]
# converse returns the lines a runtime wrote on stdout, which a reader thread hands it through a queue, so validation
# reads its return as a program's output only by this declaration.
OUTPUT_SOURCES = {"converse": "the lines a runtime wrote on stdout, read through a reader thread and a queue"}


def converse(
    arguments: list[str],
    cwd: Path,
    environment: Mapping[str, str],
    requests: list[str],
    answered: Callable[[str], bool] | None,
    timeout: float,
) -> list[str]:
    lines: queue.Queue[QueuedLine] = queue.Queue()
    with tempfile.TemporaryFile() as errors, contextlib.ExitStack() as held:
        tree = platform_support.process_tree()
        process, stdin, stdout = _start(arguments, cwd, environment, errors, tree)
        # Leaving the tree ends whatever the program started, such as the runtime a launcher script runs, which a kill
        # of the program alone would leave running.
        _hold(held, tree, process, stdin, stdout)
        reader = threading.Thread(target=_read_lines, args=(stdout, lines, LISTING_OUTPUT_LIMIT), daemon=True)
        reader.start()
        received: list[str] = []
        deadline = time.monotonic() + timeout
        try:
            _send(stdin, requests, answered)
            if _receive(lines, process, received, answered, deadline, timeout):
                return received
        finally:
            stderr = _close(process, stdin, reader, errors)
    if answered is not None:
        raise ListingError(_ended("it exited before answering", process.returncode, stderr))
    if process.returncode != 0:
        raise ListingError(_ended("it failed", process.returncode, stderr))
    return received


def _start(
    arguments: list[str], cwd: Path, environment: Mapping[str, str], errors: IO[bytes], tree: ProcessTree
) -> tuple[subprocess.Popen[str], IO[str], IO[str]]:
    """The started program and its stdin and stdout pipes, its stderr going to errors, started as `tree` holds it.

    Its environment is `environment` without git's repository-selecting variables, so a runtime lists the skills of
    `cwd` and the home, never those of a repository a shell's `GIT_DIR` names.
    """
    try:
        process = subprocess.Popen(
            arguments,
            cwd=cwd,
            env=without_repository_variables(environment),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=errors,
            text=True,
            encoding="utf-8",
            errors="replace",
            **tree.start_options(),
        )
    except OSError as exc:
        raise ListingError(f"cannot start it: {exc}") from exc
    stdin, stdout = process.stdin, process.stdout
    # Both were requested as pipes above; a program started without them cannot be asked anything.
    if stdin is None or stdout is None:
        _kill(process)
        raise ListingError("its pipes did not open")
    return process, stdin, stdout


def _hold(
    held: contextlib.ExitStack, tree: ProcessTree, process: subprocess.Popen[str], stdin: IO[str], stdout: IO[str]
) -> None:
    """Hold the started program in `tree` until `held` closes; one that cannot be held is ended, and its pipes closed,
    as they are when anything else, such as a Ctrl-C, leaves the tree before it holds the program."""
    try:
        held.enter_context(tree.hold(process))
    except OSError as exc:
        _close_pipes(stdin, stdout)
        raise ListingError(f"cannot end what it starts: {exc}") from exc
    except BaseException:
        _close_pipes(stdin, stdout)
        raise


def _close_pipes(stdin: IO[str], stdout: IO[str]) -> None:
    """Close the pipes of a program that will not be talked to."""
    for pipe in (stdin, stdout):
        with contextlib.suppress(OSError):
            pipe.close()


def _read_lines(stdout: IO[str], lines: queue.Queue[QueuedLine], limit: int) -> None:
    """Queue each line the program prints, then None at the end of its output, or OVERFLOWED, and stop reading, once
    the output has passed `limit` characters. A line is read at most one character past what is left, so one that never
    ends is bounded too."""
    kept = 0
    with stdout:
        while line := stdout.readline(limit - kept + 1):
            kept += len(line)
            if kept > limit:
                lines.put(OVERFLOWED)
                return
            lines.put(line)
    lines.put(None)


def _send(stdin: IO[str], requests: list[str], answered: Callable[[str], bool] | None) -> None:
    # A program that has already exited refuses its requests; its exit code and errors say why.
    with contextlib.suppress(OSError):
        for request in requests:
            stdin.write(request + "\n")
        stdin.flush()
        if answered is None:
            # The Codex app server stops at the end of stdin, before it answers, so stdin stays open
            # until an awaited answer arrives.
            stdin.close()


def _receive(
    lines: queue.Queue[QueuedLine],
    process: subprocess.Popen[str],
    received: list[str],
    answered: Callable[[str], bool] | None,
    deadline: float,
    timeout: float,
) -> bool:
    """Add each line to received until answered accepts one, which returns True, or the output ends. Output past
    LISTING_OUTPUT_LIMIT kills the program and refuses the listing.

    The deadline is read before each line is taken and again once it arrives, never only when no line is waiting:
    Queue.get returns a queued line however little time is left, so a program whose output never pauses would
    otherwise outlive it. Once the deadline has passed, the program is killed and no line is taken, an answer
    included."""
    while True:
        left = deadline - time.monotonic()
        try:
            if left <= 0:
                raise queue.Empty
            line = lines.get(timeout=left)
            if time.monotonic() >= deadline:
                raise queue.Empty
        except queue.Empty:
            process.kill()
            raise ListingError(f"no answer within {timeout:g} seconds") from None
        if line is None:
            return False
        if isinstance(line, Overflowed):
            process.kill()
            raise ListingError(
                f"its output passed {LISTING_OUTPUT_LIMIT} characters, far more than any skill listing, "
                "so it was stopped"
            )
        received.append(line.rstrip("\n"))
        if answered is not None and answered(line):
            return True


def _close(process: subprocess.Popen[str], stdin: IO[str], reader: threading.Thread, errors: IO[bytes]) -> str:
    """Close stdin, wait for the program (killing it after the grace), and return what it wrote to stderr: its first
    LISTING_OUTPUT_LIMIT bytes, followed by bounded_process's CUT_NOTE when it wrote more."""
    with contextlib.suppress(OSError):
        stdin.close()
    try:
        process.wait(timeout=CLOSE_GRACE)
    except subprocess.TimeoutExpired:
        _kill(process)
    reader.join(timeout=CLOSE_GRACE)
    return read_back(errors, LISTING_OUTPUT_LIMIT).decode("utf-8", "replace").strip()


def _kill(process: subprocess.Popen[str]) -> None:
    """Kill the program and wait for it to be reported gone, at most KILL_WAIT_SECONDS: a kill not reported by then
    leaves the refusal its caller raises next to say why, rather than holding the listing past its deadline."""
    process.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=KILL_WAIT_SECONDS)


def _ended(what: str, code: int | None, stderr: str) -> str:
    """How a program ended, its code None when it was killed and never reported gone."""
    last = program_lines(stderr)[-1] if stderr else ""
    stated = "None" if code is None else stated_exit(code)
    return f"{what} with exit code {stated}" + (f": {last}" if last else "")


def _directory(path: str) -> str:
    return platform_support.normalize(os.path.normpath(path))


def parse_copilot(output: str) -> Listing:
    """The skills in `copilot skill list --json` output, whose paths are skill directories."""
    try:
        entries = json_reader.loads(output)
    except ValueError as exc:  # a decoding error, the digit limit, or nesting json_reader refuses
        raise ListingError(f"its skill list is not JSON: {exc}") from None
    if isinstance(entries, dict):
        entries = entries.get("skills")
    if not isinstance(entries, list):
        raise ListingError("its skill list is not a JSON array")
    found: Listing = {}
    for entry in entries:
        name, path, enabled = _skill(entry, "its skill list")
        found.setdefault(name, []).append(Listed(_directory(path), enabled))
    return found


def _shape(entry: object) -> str:
    """What an entry holds, for a refusal: its keys, or its JSON type."""
    if isinstance(entry, dict):
        return f"an object with {listed_names(sorted(map(str, entry)), line=str) or 'no key'}"
    return "a list" if isinstance(entry, list) else type(entry).__name__


def _skill(entry: object, where: str) -> tuple[str, str, bool]:
    """A listed skill's name, path, and whether it is enabled. An entry that is not an object with a string name and
    path and a boolean enabled is refused, since a listing read past it would report the skill missing or turned off
    when the runtime said something this reader does not know."""
    if isinstance(entry, dict):
        name, path, enabled = entry.get("name"), entry.get("path"), entry.get("enabled")
        if isinstance(name, str) and isinstance(path, str) and isinstance(enabled, bool):
            return name, path, enabled
    raise ListingError(f"{where} has an entry of a shape this reader does not know: {_shape(entry)}")


def codex_requests(cwd: Path) -> list[str]:
    """The app server's handshake, then a request for the skills it finds from `cwd`."""
    messages = [
        {
            "method": "initialize",
            "id": 0,
            "params": {"clientInfo": {"name": "coding-agent-skills", "title": "coding-agent-skills", "version": "1"}},
        },
        {"method": "initialized", "params": {}},
        {"method": "skills/list", "id": CODEX_LIST_ID, "params": {"cwds": [str(cwd)]}},
    ]
    return [json_writer.dumps(message) for message in messages]


def _codex_answer(line: str) -> dict[str, object] | None:
    """The message a line holds when it is the app server's answer to `skills/list`, or None for any other line: one
    that is not JSON, such as stray output, another message, and one json_reader refuses that answers no pending
    request. An answer json_reader refuses, for a repeated key, NaN, a number too large, an integer of too many digits,
    nesting too deep, or a lone surrogate, raises ListingError naming the refusal, since passing over it would report
    that Codex did not answer when it did."""
    try:
        message = json_reader.loads(line)
    except json_reader.JsonRefused as exc:
        if json_reader.answers_request(line, CODEX_LIST_ID):
            raise ListingError(f"its skills/list answer was refused: {exc}") from None
        return None
    except ValueError:  # a line that is not JSON, or not UTF-8
        return None
    return (
        message if isinstance(message, dict) and json_reader.is_request_id(message.get("id"), CODEX_LIST_ID) else None
    )


def codex_answered(line: str) -> bool:
    """Whether a line is the app server's answer to `skills/list`, a refused one included, which parse_codex
    reports."""
    try:
        return _codex_answer(line) is not None
    except ListingError:
        return True


def _codex_groups(lines: list[str]) -> list[dict[str, object]]:
    """The groups of the app server's answer to `skills/list`, one per working directory asked about."""
    answers = [message for line in lines if (message := _codex_answer(line))]
    if not answers:
        raise ListingError("it did not answer the skills/list request")
    answer = answers[-1]
    if "error" in answer:
        error = answer["error"]
        reason = error.get("message") if isinstance(error, dict) else error
        raise ListingError(f"it refused the skills/list request: {reason}")
    result = answer.get("result")
    data = result.get("data") if isinstance(result, dict) else None
    if not isinstance(data, list):
        raise ListingError("its skills/list answer has no data")
    for group in data:
        if not isinstance(group, dict):
            raise ListingError(
                f"its skills/list answer has a group of a shape this reader does not know: {_shape(group)}"
            )
    return data


def _entries(group: dict[str, object], field: str) -> list[object]:
    """The entries of a group's field, none when the group leaves it out; a field of another shape is refused."""
    listed = group.get(field)
    if listed is None:
        return []
    if not isinstance(listed, list):
        raise ListingError(f"its skills/list answer's {field} is {_shape(listed)}, not an array")
    return listed


def parse_codex(lines: list[str]) -> Listing:
    """The skills in the app server's answer to `skills/list`, whose paths are SKILL.md files."""
    found: Listing = {}
    for group in _codex_groups(lines):
        for entry in _entries(group, "skills"):
            name, path, enabled = _skill(entry, "its skills/list answer")
            found.setdefault(name, []).append(Listed(_directory(str(Path(path).parent)), enabled))
    return found


def parse_codex_refusals(lines: list[str]) -> tuple[Refused, ...]:
    """The skill files the app server's answer to `skills/list` says Codex could not load, with its reasons."""
    refused: list[Refused] = []
    for group in _codex_groups(lines):
        for entry in _entries(group, "errors"):
            path = entry.get("path") if isinstance(entry, dict) else None
            if not isinstance(entry, dict) or not isinstance(path, str):
                raise ListingError(
                    f"its skills/list answer has an error of a shape this reader does not know: {_shape(entry)}"
                )
            message = entry.get("message")
            if message is not None and not isinstance(message, str):
                raise ListingError(f"its skills/list answer has an error whose message is {_shape(message)}, not text")
            reason = message or "no reason given"
            refused.append(Refused(_directory(str(Path(path).parent)), reason))
    return tuple(refused)


def parse_codex_catalog(lines: list[str]) -> Listing:
    """The skills `codex debug prompt-input` offers the model, by the directories of their SKILL.md files.

    Its output is a JSON list of the messages Codex would send. The skills message names each root as
    "- `r0` = `<directory>`" and each skill as "- <name>: <description> (file: r0/<name>/SKILL.md)", or, without a
    roots table, by the file's absolute path; a plugin's skill is named "<plugin>:<skill>" and keyed by that whole
    name, which no deployed adapter's name can be. Output without that message, or whose message lists no skill, is
    refused: Codex lists its own system skills there, so either says Codex wrote its prompt in a shape this reader does
    not know, and an empty catalog read from it would pass every user-only adapter as kept out.
    """
    try:
        messages = json_reader.loads("\n".join(lines))
        texts = _strings(messages)
    # json_reader refuses nesting past its limit, so _strings walks what it gave well inside the recursion limit.
    except ValueError as exc:  # a decoding error, the digit limit, or nesting json_reader refuses
        raise ListingError(f"its prompt input is not JSON: {exc}") from None
    skills = [text for text in texts if CODEX_CATALOG_SKILLS in text]
    if not skills:
        raise ListingError(f"its prompt input has no skills message, which lists them under {CODEX_CATALOG_SKILLS}")
    found: Listing = {}
    for text in skills:
        roots = {root[1]: root[2] for line in program_lines(text) if (root := CODEX_CATALOG_ROOT.fullmatch(line))}
        for name, file in _catalog_skills(text):
            alias, _, rest = file.partition("/")
            path = f"{roots[alias]}/{rest}" if alias in roots else file
            found.setdefault(name, []).append(Listed(_directory(str(Path(path).parent)), True))
    if not found:
        raise ListingError(f"its prompt input lists no skill under {CODEX_CATALOG_SKILLS}")
    return found


def _catalog_skills(text: str) -> list[tuple[str, str]]:
    """Each skill a skills message lists, as its name and file; a list item under its "### Available skills" that
    is not of that shape is refused, since passing over it would report the skill out of the model's catalog."""
    skills: list[tuple[str, str]] = []
    for line in program_lines(text.split(CODEX_CATALOG_SKILLS, 1)[1]):
        if line.startswith(("#", "<")):
            break
        if line.startswith("- "):
            listed = CODEX_CATALOG_SKILL.fullmatch(line)
            if listed is None:
                raise ListingError(f"its prompt input lists a skill in a shape this reader does not know: {line}")
            skills.append((listed[1], listed[2]))
    return skills


def _strings(node: object) -> list[str]:
    if isinstance(node, str):
        return [node]
    values = node.values() if isinstance(node, dict) else node if isinstance(node, list) else []
    return [text for value in values for text in _strings(value)]


def list_skills(
    runtime: str,
    executable: str,
    cwd: Path,
    environment: Mapping[str, str],
    timeout: float = DEFAULT_TIMEOUT,
    talk: Converse | None = None,
) -> Listing:
    """The skills `runtime` finds when started in `cwd`; raise ListingError when it cannot say."""
    return discover(runtime, executable, cwd, environment, timeout, talk).listing


def discover(
    runtime: str,
    executable: str,
    cwd: Path,
    environment: Mapping[str, str],
    timeout: float = DEFAULT_TIMEOUT,
    talk: Converse | None = None,
) -> Discovered:
    """The skills `runtime` finds when started in `cwd`, with those it could not load where it says so (Codex);
    raise ListingError when it cannot say."""
    talk = talk or converse
    command = listing_command(runtime, executable)
    if runtime == "codex":
        lines = talk(command, cwd, environment, codex_requests(cwd), codex_answered, timeout)
        return Discovered(parse_codex(lines), parse_codex_refusals(lines))
    if runtime == "copilot":
        return Discovered(parse_copilot("\n".join(talk(command, cwd, environment, [], None, timeout))))
    raise ValueError(f"no reader for the skill listing of {runtime}")


def listing_command(runtime: str, executable: str) -> list[str]:
    """The command that lists the skills `runtime` finds: Codex's app server, which answers `skills/list` on stdin,
    or Copilot CLI's `skill list --json`."""
    if runtime not in RUNTIMES:
        raise ValueError(f"no skill listing for {runtime}")
    return [executable, *LISTING_ARGUMENTS[NAMED_RUNTIMES[runtime]]]


def catalog_command(executable: str) -> list[str]:
    """The command that prints the skills Codex offers the model, which starts no model."""
    return [executable, *CODEX_CATALOG]


def codex_catalog(
    executable: str,
    cwd: Path,
    environment: Mapping[str, str],
    timeout: float = DEFAULT_TIMEOUT,
    talk: Converse | None = None,
) -> Listing:
    """The skills Codex offers the model when started in `cwd`, from `codex debug prompt-input`, which starts no
    model; raise ListingError when it cannot say."""
    talk = talk or converse
    return parse_codex_catalog(talk(catalog_command(executable), cwd, environment, [], None, timeout))
