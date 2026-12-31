#!/usr/bin/env python3
"""Opt-in MCP stdio handshake for audit-ai-config: initialize and list tools, never call one.

    python -B mcp_handshake.py [--root <repository>] [--server NAME] [--timeout SECONDS]

Without --root, the repository is the one holding the working directory, as the audit finds it.

A --root holding `..` is read as the system opens it, as the audit reads it.

This STARTS repository-configured commands, so run it only after the user explicitly
authorizes operational validation of a trusted repository. Each stdio server declared in
.mcp.json, .github/mcp.json, .vscode/mcp.json, or .codex/config.toml is started with its
configured command, arguments, working directory, and environment (the working directory is under the root, and a
command with a directory part that is not absolute is relative to it, as a client starts it; a server whose working
directory or such a command leads out of the root, through `..`, an absolute path, or a link, is refused with a
CONFIG_ERROR and never started), the environment added to this
process's but never carrying git's repository-selecting variables, such as a shell's or its configuration's
GIT_DIR, which ejryan89-skill-core's bounded_process.streaming removes; it receives initialize,
notifications/initialized, and tools/list, each one line of JSON ended by a line feed and never a carriage
return, and is then stopped. --timeout bounds each server from its start to its stop, so neither the server nor a
program its launcher started and left holding its output keeps the run waiting past it, whether on a response or on a
request the server does not read ('timed out sending a request'); a server still running
then is killed, and up to ten seconds more are allowed for it to be reported gone. A definition the operating system
would refuse to start, with a NUL character in its command, args, cwd, or env, or an env name that is empty or holds
'=', fails that server before it starts, and the servers after it still run. Identical definitions in
several files are started once. A handshake passes only when the initialize result has the fields
the MCP schema requires and a protocol version this client supports, and every tools/list page, followed through
nextCursor, is a valid list of tools; a nextCursor over 4096 characters fails the server rather than being sent back,
and a line over 16 MiB, whatever it holds, fails it rather than being read whole. A response is the message whose id
is the number the request was sent with, however it is spelled (json_reader's is_request_id). A line that is not JSON,
and a message that answers no pending request, are passed over; a response to initialize or tools/list that
ejryan89-skill-core's json_reader refuses, for a repeated key, NaN or Infinity, a number too large, an integer of too
many digits, nesting too deep, at any depth, or a lone surrogate, fails the server at once ('the server's response to
<method> was refused: <reason>') rather than being waited out, since json_reader's answers_request finds its id
without reading the rest. Each config is read by audit_ai_config.py's reader of that file, so the audit and the
handshake report the same problems for it. One line per config problem, then one per server, each on one line: a name,
command, type, or reason the repository's configuration or a server supplies is flattened onto it with
ejryan89-skill-core's flat_text, and a server's own words, its last stderr line, its error, its protocol version, or
why its response was refused, which names a key it repeats, are cut past 500 characters, ending in "...".

    CONFIG_ERROR <file> <reason>        the file could not be read or parsed, so none of its servers was checked,
                                        or its servers are not an object (a table in TOML), or
                                        .vscode/mcp.json has no 'servers' wrapper, or one server
                                        names neither a command nor a url, or its cwd or relative command is
                                        outside the repository (Server '<name>': cwd '<cwd>' is outside the
                                        repository, or command '<command>' is), which is then SKIPPED while
                                        the others run, or its definition nests too deep to read (Server
                                        '<name>': its definition nests too deep to compare with the others),
                                        which is never started while the others run, or Claude Code skips a
                                        server of .mcp.json, which is started all the same when it is a stdio or
                                        local one, since Copilot CLI reads that file too
    CONFIG_WARNING <file> <reason>      .mcp.json or .github/mcp.json lacks its servers key, or an entry is
                                        not an object (a table in TOML) and is not a server; the others run,
                                        but for --server naming that entry, where nothing runs and this line is
                                        the result
    HANDSHAKE_OK <name> source=<files> protocol=<version> tools=<count|none>
    HANDSHAKE_FAILED <name> source=<files> <reason>
    SKIPPED <name> source=<files> transport=<transport>
                                        a remote transport, a server without a command, or one a CONFIG_ERROR
                                        refused
    NO_SERVERS                          no config had a CONFIG_ERROR and none declares a server
    FAILED <reason>                     last line: the root is not a Git repository, no folder from the working
                                        directory up holds one, its .git could not be examined, or no server
                                        has the name --server gives

Exit status:
  0  no CONFIG_ERROR was printed and no started server failed
  1  a CONFIG_ERROR was printed, a server failed, or a last line FAILED <reason>
  2  a usage error
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import contextlib
import json
import os
import shutil
import subprocess
from typing import Any

import json_reader
import json_writer
from audit_ai_config import (
    CODEX_CONFIG,
    MCP_JSON_FILES,
    codex_mcp_entries,
    declared_type,
    enclosing_checkout,
    leaves_root,
    not_a_checkout,
    read_mcp_json,
)
from bounded_process import Streaming, streaming
from executable_locator import find_executable
from flat_text import REASON_BYTES, flat_text, reason_line, single_line
from path_containment import resolved_path
from seconds_option import positive_seconds
from text_lines import program_lines

# Every server this starts is a command the target repository configures, so the skill leaves this script ungranted
# and the user approves each run.
RUNS_REPOSITORY_CODE = "starts each stdio MCP server command the target repository configures"
# Each server's cwd and command are judged inside the repository by audit_ai_config's tree reader (outside_problem),
# and the configuration files are read through it. The reads that are not, each with why.
TREE_READ_ALLOWED = {
    "handshake_root": (
        "resolves, its links followed, the repository the user names, before a reader is bound to it, since it chooses "
        "the tree the reader is bound to",
        ("main",),
    ),
    "resolve_command": (
        "finds the program a server's command names: a bare name on the search path, outside the repository by "
        "design; an absolute command where it names, which runs as configured, wherever it points, so shutil.which "
        "stats it there; and a relative one with a directory part where a client starts it, which outside_problem "
        "judged inside the repository first",
        ("handshake",),
    ),
}
OWNER_ONLY_ALLOWED = {
    "group_servers": "builds a key that compares a user's MCP server definitions, where a TOML nan or date must stay "
    "distinct rather than be refused; it writes no JSON anyone reads",
}
PROTOCOL_VERSION = "2025-06-18"
# Revisions whose initialize and tools/list shapes this client validates; a server may answer with any of them.
SUPPORTED_PROTOCOL_VERSIONS = frozenset({"2024-11-05", "2025-03-26", PROTOCOL_VERSION})
MAX_TOOL_PAGES = 100
# The longest tools/list nextCursor the handshake sends back; a cursor is an opaque token a server keeps short, and one
# longer is the server's failure rather than a request the handshake writes whatever its size.
MAX_CURSOR_CHARACTERS = 4096
# The longest line of a server's output the handshake reads, in MiB, far past any page of tools a server lists.
MAX_LINE_MIB = 16
# Seconds a server gets to exit once its stdin closes, within --timeout, before it is killed.
EXIT_WAIT_SECONDS = 2.0


Problem = tuple[str, str, str]  # (ERROR or WARNING, source, message)
# Why a server whose definition nests past nesting_depth's DEPTH_LIMIT, which json_writer.nests_too_deep judges the same
# on every Python version, is never started: the key that groups it is its JSON text, which json.dumps stops with a
# RecursionError on one version and writes whole on another.
TOO_DEEP = "its definition nests too deep to compare with the others"


def declared_servers(root: Path) -> tuple[list[tuple[str, str, dict[str, Any]]], list[Problem], set[str], bool]:
    """Return (name, source, definition) for every server definition, in file order, each config problem, the names
    of the entries that are not servers, and whether a file's servers could not be read.

    A config that cannot be read is a problem to report, never an empty server list: otherwise a malformed
    file would read as "no servers" and the handshake would pass. A reader that returns no servers beside an ERROR
    read none of the file's, so no name can be said to be missing from it.
    """
    found: list[tuple[str, str, dict[str, Any]]] = []
    problems: list[Problem] = []
    not_servers: set[str] = set()
    unread = False
    readings = [(rel, *read_mcp_json(root, rel)) for rel in MCP_JSON_FILES]
    readings.append((CODEX_CONFIG, *codex_mcp_entries(root)))
    for rel, servers, findings in readings:
        problems.extend((finding.severity, rel, finding.message) for finding in findings)
        found.extend((name, rel, entry) for name, entry in servers.items() if isinstance(entry, dict))
        not_servers.update(name for name, entry in servers.items() if not isinstance(entry, dict))
        unread = unread or (not servers and any(finding.severity == "ERROR" for finding in findings))
    return found, problems, not_servers, unread


def transport(entry: dict[str, Any], sources: list[str]) -> str:
    """The declared type, else stdio for a command. Codex reads a bare url as streamable HTTP, but a JSON file's url
    with no type names no transport: Claude Code reads such an entry as stdio and skips it."""
    declared = declared_type(entry)
    if declared is not None:
        return declared
    if isinstance(entry.get("command"), str) and entry["command"].strip():
        return "stdio"
    return "http" if sources == [CODEX_CONFIG] and isinstance(entry.get("url"), str) else "unknown"


def connection(entry: dict[str, Any]) -> dict[str, Any]:
    return {key: entry[key] for key in ("command", "args", "cwd", "env", "url", "type") if key in entry}


def group_servers(
    root: Path, only: str | None
) -> tuple[list[tuple[str, list[str], dict[str, Any]]], list[Problem], bool, bool]:
    """The servers to start, each definition once with every file that declares it, the configuration problems,
    whether the name `only` may be declared (always, without one), and whether any file declares a server, of that name
    or another: an entry so named that is refused for its depth or is not a server is named by that problem, and a file
    whose servers could not be read may hold it, so neither is reported as a name that does not exist."""
    groups: dict[tuple[str, str], tuple[str, list[str], dict[str, Any]]] = {}
    servers, problems, not_servers, unread = declared_servers(root)
    matched = only is None or unread or only in not_servers
    for name, source, entry in servers:
        if only is not None and name != only:
            continue
        matched = True
        if json_writer.nests_too_deep(connection(entry)):
            problems.append(("ERROR", source, f"Server '{name}': {TOO_DEEP}"))
            continue
        # A TOML date or time has no JSON form; repr keeps such a definition distinct, and the handshake then
        # rejects the value as it rejects any other of the wrong type.
        key = (name, json.dumps(connection(entry), sort_keys=True, default=repr))
        if key in groups:
            groups[key][1].append(source)
        else:
            groups[key] = (name, [source], entry)
    return list(groups.values()), problems, matched, bool(servers)


class Session:
    """A started server, run by ejryan89-skill-core's bounded process layer so that `--timeout` bounds the whole
    session: a server, or a program a launcher started that holds its stdout, can neither hold a read nor the stop past
    it."""

    def __init__(self, running: Streaming) -> None:
        self.running = running

    def send(self, message: dict[str, Any]) -> None:
        try:
            text = json_writer.dumps(message)
        except json_writer.CONTENT_ERRORS as error:
            # A tools/list cursor is the server's own value, which can hold what JSON cannot carry back, such as a
            # lone surrogate it escaped; that is the server's failure, reported for it alone.
            raise RuntimeError(f"cannot send the server's value back: {error}") from error
        # Stdin is binary, so each message ends with exactly the newline the stdio transport frames it with. The write
        # is bounded like a read, so a server that stops reading cannot hold it past --timeout.
        try:
            self.running.write(text.encode("utf-8") + b"\n")
        except subprocess.TimeoutExpired:
            raise RuntimeError("timed out sending a request") from None

    def response(self, request_id: int, method: str) -> dict[str, Any]:
        """The result of the response to the request `request_id` sent for `method`, passing over a line that is not
        JSON, a message with another id or none, and one json_reader refuses that does not answer this request; a
        response to it json_reader refuses fails at once, naming the refusal, rather than being waited for."""
        limit = MAX_LINE_MIB * 1024 * 1024
        while True:
            try:
                line = self.running.readline(limit + 1)
            except subprocess.TimeoutExpired:
                raise RuntimeError("timed out waiting for a response") from None
            if not line:
                raise RuntimeError(self.exited() or "server exited before responding")
            if len(line) > limit:
                raise RuntimeError(f"the server wrote a line over {MAX_LINE_MIB} MiB")
            text = line.decode("utf-8", "replace")
            try:
                message = json_reader.loads(text)
            except json_reader.JsonRefused as error:
                if json_reader.answers_request(text, request_id):
                    raise RuntimeError(
                        f"the server's response to {method} was refused: {reason_line(str(error))}"
                    ) from error
                continue
            except ValueError:  # a line that is not JSON, such as a server's stray output
                continue
            if isinstance(message, dict) and json_reader.is_request_id(message.get("id"), request_id):
                if "error" in message:
                    raise RuntimeError(f"server returned an error: {reason_line(json_writer.dumps(message['error']))}")
                result = message.get("result")
                if not isinstance(result, dict):
                    raise RuntimeError("response has no result object")
                return result

    def exited(self) -> str | None:
        """'server exited before responding[: <last stderr line>]' once the server has exited, else None, the line read
        from the end of its stderr and cut as `reason_line` cuts it.

        A server that exits at once can be gone before the first request is written, so the write fails with a
        broken pipe; that is the same failure as exiting before a response, and its stderr says why.
        """
        try:
            self.running.wait()
        except subprocess.TimeoutExpired:
            return None
        said = self.running.errors(REASON_BYTES, end=True).decode("utf-8", "replace")
        lines = [line.strip() for line in program_lines(said)]
        last = next((line for line in reversed(lines) if line), "")
        detail = f": {reason_line(last)}" if last else ""
        return f"server exited before responding{detail}"

    def end_requests(self) -> None:
        """Close the server's stdin, which tells a stdio server to exit; a server that has not read what is buffered
        within --timeout is left to the stop, which kills it."""
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            self.running.end_input()


def initialize_result(result: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """The protocol version and capabilities of a valid InitializeResult, or RuntimeError."""
    version = result.get("protocolVersion")
    if not isinstance(version, str):
        raise RuntimeError("initialize result has no protocolVersion")
    if version not in SUPPORTED_PROTOCOL_VERSIONS:
        raise RuntimeError(f"server chose unsupported protocol version {reason_line(json_writer.dumps(version))}")
    capabilities = result.get("capabilities")
    if not isinstance(capabilities, dict):
        raise RuntimeError("initialize result has no capabilities object")
    if "tools" in capabilities and not isinstance(capabilities["tools"], dict):
        raise RuntimeError("initialize result capabilities.tools is not an object")
    info = result.get("serverInfo")
    if not isinstance(info, dict) or not all(isinstance(info.get(key), str) for key in ("name", "version")):
        raise RuntimeError("initialize result has no serverInfo name and version")
    if "instructions" in result and not isinstance(result["instructions"], str):
        raise RuntimeError("initialize result instructions is not a string")
    return version, capabilities


def tool_count(session: Session) -> int:
    """Count the tools across every tools/list page, or raise RuntimeError for an invalid result."""
    count = 0
    cursor: str | None = None
    seen: set[str] = set()
    for request_id in range(2, 2 + MAX_TOOL_PAGES):
        request: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": "tools/list"}
        if cursor is not None:
            request["params"] = {"cursor": cursor}
        session.send(request)
        result = session.response(request_id, "tools/list")
        tools = result.get("tools")
        if not isinstance(tools, list):
            raise RuntimeError("tools/list result has no tools array")
        for tool in tools:
            if (
                not isinstance(tool, dict)
                or not isinstance(tool.get("name"), str)
                or not isinstance(tool.get("inputSchema"), dict)
                or tool["inputSchema"].get("type") != "object"
            ):
                raise RuntimeError("tools/list returned a tool without a name and object inputSchema")
        count += len(tools)
        cursor = result.get("nextCursor")
        if cursor is None:
            return count
        if not isinstance(cursor, str) or cursor in seen:
            raise RuntimeError("tools/list returned an invalid or repeated nextCursor")
        if len(cursor) > MAX_CURSOR_CHARACTERS:
            raise RuntimeError(f"tools/list returned a nextCursor over {MAX_CURSOR_CHARACTERS} characters")
        seen.add(cursor)
    raise RuntimeError(f"tools/list did not finish within {MAX_TOOL_PAGES} pages")


# The functions that start a command whose program tests/run_validation.py cannot read here, with the reason.
COMMANDS_ALLOWED = {
    "resolve_command": "finds the stdio MCP server the audited repository configures, by the command its "
    "configuration names; the program is the repository's, never the skill's",
    "handshake": "starts the stdio MCP server the audited repository configures, which "
    "RUNS_REPOSITORY_CODE declares; the program is the repository's, never the skill's",
}


def has_directory_part(command: str) -> bool:
    return any(separator in command for separator in (os.sep, os.altsep) if separator)


def resolve_command(command: str, cwd: Path) -> str | None:
    """The program a server's command names: a path is relative to the server's working directory, the directory a
    client starts it in, and a bare name is the program ejryan89-skill-core's locator finds for it, so the folder this
    script runs from, which `shutil.which` searches first on Windows, never decides it."""
    if has_directory_part(command):
        return shutil.which(str(cwd / command))
    return find_executable(command)


def definition_problem(entry: dict[str, Any]) -> str | None:
    """Why a stdio server's definition cannot start, or None: a cwd, args, or env of the wrong kind, or a value the
    operating system refuses, a NUL character in the command, an argument, the cwd, or an env name or value, or an env
    name that is empty or holds '=', which starting it would raise as ValueError rather than fail as that server."""
    cwd = entry.get("cwd", ".")
    if not isinstance(cwd, str):
        return "cwd must be a string"
    args = entry.get("args") or []
    if not isinstance(args, list) or not all(isinstance(arg, str) for arg in args):
        return "args must be a list of strings"
    env = entry.get("env") or {}
    if not isinstance(env, dict) or not all(isinstance(value, str) for value in env.values()):
        return "env must map names to strings"
    fields = (("command", [entry["command"]]), ("args", args), ("cwd", [cwd]), ("env", [*env, *env.values()]))
    for field, values in fields:
        if any("\0" in value for value in values):
            return f"{field} holds a NUL character"
    refused = next((name for name in env if not name or "=" in name), None)
    if refused is not None:
        return f"env name '{refused}' is empty or holds '='"
    return None


def outside_problem(root: Path, entry: dict[str, Any]) -> str | None:
    """Why a stdio server would start outside the repository, or None: its cwd, or a command with a directory part
    that is not absolute, leads out of the root once `..` parts and links are resolved, or cannot be resolved. A
    definition that cannot start, which definition_problem names, is the handshake's failure to report."""
    if definition_problem(entry) is not None:
        return None
    configured_cwd = entry.get("cwd", ".")
    cwd = root / configured_cwd
    if leaves_root(root, cwd):
        return f"cwd '{configured_cwd}' is outside the repository"
    command = entry["command"]
    if has_directory_part(command) and not Path(command).is_absolute() and leaves_root(root, cwd / command):
        return f"command '{command}' is outside the repository"
    return None


def handshake(root: Path, entry: dict[str, Any], timeout: float) -> str:
    """Return 'protocol=<v> tools=<n>' or raise RuntimeError with the failure reason."""
    problem = definition_problem(entry)
    if problem is not None:
        raise RuntimeError(problem)
    problem = outside_problem(root, entry)
    if problem is not None:  # main reports it as a CONFIG_ERROR and never gets here; another caller fails
        raise RuntimeError(problem)
    cwd = root / entry.get("cwd", ".")
    command = resolve_command(entry["command"], cwd)
    if command is None:
        raise RuntimeError(f"command not found: {entry['command']}")
    args = entry.get("args") or []
    env_values = entry.get("env") or {}
    try:
        with streaming(
            [command, *args],
            idle_timeout=timeout,
            timeout=timeout,
            env={**os.environ, **env_values},  # streaming drops git's repository-selecting variables from both
            cwd=cwd,
            exit_wait=EXIT_WAIT_SECONDS,
        ) as running:
            session = Session(running)
            try:
                return _initialize_and_list(session)
            except (OSError, json_writer.JsonWriteRefused) as error:
                raise RuntimeError(session.exited() or f"could not talk to the server: {error}") from error
            finally:
                session.end_requests()
    except (
        OSError,
        json_writer.JsonWriteRefused,
    ) as error:  # talking to the server raises RuntimeError above, so this is starting it
        raise RuntimeError(f"could not start: {error}") from error


def _initialize_and_list(session: Session) -> str:
    """'protocol=<v> tools=<n>' from a started server, or RuntimeError with the failure reason."""
    session.send(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "audit-ai-config", "version": "1"},
            },
        }
    )
    version, capabilities = initialize_result(session.response(1, "initialize"))
    session.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    tools = str(tool_count(session)) if "tools" in capabilities else "none"
    return f"protocol={version} tools={tools}"


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--root", type=Path, help="repository root (defaults to the repository holding the current directory)"
    )
    parser.add_argument("--server", help="handshake only the server with this name")
    parser.add_argument(
        "--timeout",
        type=positive_seconds,
        default=30.0,
        help="seconds per server, from its start to its stop (default 30)",
    )
    args = parser.parse_args(arguments)
    if args.root is None:
        # The audit's own search for the repository holding the current directory.
        given, refusal = enclosing_checkout(Path.cwd())
    else:
        # A root holding `..` is resolved as the system opens it before a reader is bound to it, as the audit's is.
        given = handshake_root(args.root) if ".." in args.root.parts else args.root
        refusal = not_a_checkout(given)
    if refusal is not None:
        print(single_line(f"FAILED {refusal}"))
        return 1
    root = handshake_root(given)
    groups, problems, matched, declared = group_servers(root, args.server)
    refused = refuse_outside(root, groups, problems)
    for severity, source, message in problems:
        print(single_line(f"CONFIG_{severity} {source} {flat_text(message)}"))
    failed = any(severity == "ERROR" for severity, _, _ in problems)
    if not groups:
        if not matched:
            print(single_line(f"FAILED no MCP server named {args.server}"))
            return 1
        if not failed and not declared:
            print("NO_SERVERS")
        return 1 if failed else 0
    for index, (name, sources, entry) in enumerate(groups):
        # The name, the type, and a failure's reason are the repository's text or carry it, so each is flattened.
        label = f"{flat_text(name)} source={','.join(sources)}"
        if index in refused or not starts(entry, sources):
            print(single_line(f"SKIPPED {label} transport={flat_text(transport(entry, sources))}"))
            continue
        try:
            print(single_line(f"HANDSHAKE_OK {label} {handshake(root, entry, args.timeout)}"))
        except RuntimeError as error:
            failed = True
            print(single_line(f"HANDSHAKE_FAILED {label} {flat_text(str(error))}"))
    return 1 if failed else 0


def handshake_root(root: Path) -> Path:
    """The repository the user names, made absolute with its links followed, as the audit takes its root: the tree
    whose reader then judges each server's cwd and command."""
    return resolved_path(root)


def starts(entry: dict[str, Any], sources: list[str]) -> bool:
    """Whether the handshake starts this server: a stdio or local one with a command."""
    return transport(entry, sources) in {"stdio", "local"} and isinstance(entry.get("command"), str)


def refuse_outside(
    root: Path, groups: list[tuple[str, list[str], dict[str, Any]]], problems: list[Problem]
) -> set[int]:
    """The indexes of the servers that would start outside the repository, each added to `problems` as an ERROR in
    every file that declares it, so it is reported with the other config problems and never started."""
    refused: set[int] = set()
    for index, (name, sources, entry) in enumerate(groups):
        problem = outside_problem(root, entry) if starts(entry, sources) else None
        if problem is not None:
            refused.add(index)
            problems.extend(("ERROR", source, f"Server '{name}': {problem}") for source in sources)
    return refused


if __name__ == "__main__":
    run_main(main)
