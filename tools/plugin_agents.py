"""An agent's definition as a Claude Code plugin carries it: the frontmatter without its hooks, and those hooks as
entries of the plugin's hooks file.

The `hooks` key is found on the line the frontmatter reader reads it from, a blank before its colon included, and a
`hooks` key written twice is refused, since moving one block would leave the other in the definition unread.

A plugin agent's own `hooks` are ignored, so a plugin runs them from `hooks/hooks.json`, for every matching tool call of
every session; a hook an agent declares must therefore hold to its own agent itself, as the code-review reviewer guard
does from the `agent_type` of each call. The hooks are read from the subset of YAML they are written in, block
mappings whose values are scalars, block mappings, or sequences of block mappings, and anything else is refused, as is
a scalar of digits that are not ASCII digits and a line indented with anything but spaces, since YAML indents with
spaces alone and reads a no-break space or another Unicode space as text; only spaces and tabs, YAML's blanks, are
stripped around a value. A command names a script under the deployed skills
directory, which a plugin does not have, so each `os.path.expanduser('~/.claude/skills/<path>')` becomes the same path
under the plugin's root, which Claude Code exports to a plugin hook as CLAUDE_PLUGIN_ROOT; a command that names the
home's Claude folder any other way, as `$HOME/.claude`, `%USERPROFILE%\\.claude`, or a `.claude` it joins to a home, is
refused: once those paths are rewritten, a command names no `.claude` folder, in any case, at all.

An agent's own `Stop` hook, which Claude Code runs as `SubagentStop` when that agent ends, moves into the hooks file as
`SubagentStop`, matching the plugin's agent alone by its namespaced type, `<plugin>:<agent>`, anchored at both ends,
since the hooks file's `SubagentStop` runs for every subagent of every session; `plugin_events` gives the move.

A plugin is one tree for every platform, so a command that starts Python by the plugin's name for it, `python`, is
written to start `python3` where sh finds no `python`, as macOS and Linux installs name it, and `python` under
PowerShell, which runs a hook on Windows without Git Bash. Limit: a command that starts Python other than as its
first word, such as after `cd` or `env`, keeps its `python`; no agent's hook is written so.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))

import frontmatter
import whole_number
from skill_menu import PLUGIN_PYTHON, plugin_hook_command
from text_lines import lines_and_breaks

HOOKS_KEY = "hooks"
# YAML's blanks, the only characters it strips around a plain scalar; a no-break space and the other Unicode spaces are
# text to it, and it indents with spaces alone.
YAML_BLANKS = " \t"
# The events an agent's own hooks fire on that a plugin's hooks file names otherwise: an agent's `Stop` is the
# `SubagentStop` of that agent.
AGENT_EVENTS = {"Stop": "SubagentStop"}
# An agent type a matcher can name as itself, with no character a regular expression reads otherwise.
AGENT_TYPE = re.compile(r"[A-Za-z0-9_-]+(?::[A-Za-z0-9_-]+)?")
KEY_LINE = re.compile(r"^(?P<key>[A-Za-z][A-Za-z0-9_]*):(?:[ \t]+(?P<value>.*))?$")
DEPLOYED_SCRIPT = re.compile(r"os\.path\.expanduser\('~/\.claude/skills/(?P<path>[A-Za-z0-9_./-]+)'\)")

Node = str | int | list["Node"] | dict[str, "Node"]
CONTENT_ERRORS_ALLOWED = {
    "plugin_agent": (
        "it splits an agent's frontmatter that the deployer's source reader has already read, refusing it as a "
        "BuildError before plugin_build renders the agent, so frontmatter refuses nothing here"
    ),
}


class AgentError(ValueError):
    """An agent's hooks a plugin cannot carry as written."""


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _scalar(key: str, inline: str, following: list[str]) -> str | int:
    """A key's scalar value as frontmatter.py reads it, continuation lines included; a number of digits alone, as a
    timeout is, is an integer."""
    lines = [
        f"{key}: {inline}",
        *(f"  {line.strip(YAML_BLANKS)}" if line.strip(YAML_BLANKS) else "" for line in following),
    ]
    try:
        value = frontmatter.Frontmatter(lines).string(key)
    except frontmatter.FrontmatterError as exc:
        raise AgentError(f"hooks: {exc}") from exc
    if value is None:
        raise AgentError(f"hooks: {key} has no value")
    if not value.isdigit():
        return value
    refused = AgentError(f"hooks: {key} is not a number of at most {whole_number.DIGIT_LIMIT} ASCII digits: {value}")
    return whole_number.read(value, refused)


def _node(lines: list[str], start: int, end: int) -> Node:
    """The block mapping or sequence lines[start:end] hold, all at the indentation of the first."""
    indent = _indent(lines[start])
    if lines[start].strip(YAML_BLANKS).startswith("- "):
        items: list[Node] = []
        heads = [index for index in range(start, end) if _indent(lines[index]) == indent]
        for number, head in enumerate(heads):
            if not lines[head].strip(YAML_BLANKS).startswith("- "):
                raise AgentError(
                    f"hooks: a sequence item and a key share an indentation: {lines[head].strip(YAML_BLANKS)}"
                )
            tail = heads[number + 1] if number + 1 < len(heads) else end
            # "- key: value" opens a mapping whose first key sits where its "-" was, two columns in.
            items.append(
                _node(
                    [*lines[:head], " " * (indent + 2) + lines[head].strip(YAML_BLANKS)[2:], *lines[head + 1 :]],
                    head,
                    tail,
                )
            )
        return items
    mapping: dict[str, Node] = {}
    heads = [
        index for index in range(start, end) if _indent(lines[index]) == indent and lines[index].strip(YAML_BLANKS)
    ]
    for number, head in enumerate(heads):
        tail = heads[number + 1] if number + 1 < len(heads) else end
        match = KEY_LINE.fullmatch(lines[head].strip(YAML_BLANKS))
        if match is None or match.group("key") in mapping:
            raise AgentError(f"hooks: not a key of its own: {lines[head].strip(YAML_BLANKS)}")
        inline = match.group("value")
        if inline:
            mapping[match.group("key")] = _scalar(match.group("key"), inline, lines[head + 1 : tail])
        elif head + 1 < tail and _indent(lines[head + 1]) > indent:
            mapping[match.group("key")] = _node(lines, head + 1, tail)
        else:
            raise AgentError(f"hooks: {match.group('key')} has no value")
    return mapping


def _plugin_command(command: str) -> str:
    """A hook's command as the plugin runs it: each deployed script under the plugin's root instead, and a command
    that starts the plugin's Python, as an agent's hook renders `{{PYTHON}}`, started as skill_menu's
    plugin_hook_command starts it in every shell Claude Code runs a hook in."""

    def plugin_path(match: re.Match[str]) -> str:
        parts = ", ".join(f"'{part}'" for part in match.group("path").split("/"))
        return f"os.path.join(os.environ['CLAUDE_PLUGIN_ROOT'], 'skills', {parts})"

    rewritten = DEPLOYED_SCRIPT.sub(plugin_path, command)
    # The home has many spellings, so a folder named `.claude` is refused under any of them, in any case, which Windows
    # folds; `.claude-plugin` is not. Only an ASCII name character, as written, continues the name: under IGNORECASE an
    # ASCII class would also take the letters that fold to ASCII, such as the Kelvin sign.
    if re.search(r"\.claude(?!(?-i:[A-Za-z0-9_-]))", rewritten, re.IGNORECASE):
        raise AgentError("hooks: a command names the home's Claude folder other than as a deployed script's path")
    program, _, arguments = rewritten.partition(" ")
    if program != PLUGIN_PYTHON:
        return rewritten
    try:
        return plugin_hook_command(arguments)
    except ValueError as exc:
        raise AgentError(f"hooks: {exc}") from exc


def _commands(hooks: Node) -> Node:
    """`hooks` with every command rewritten for the plugin, refused unless it is a mapping of event names."""
    if not isinstance(hooks, dict):
        raise AgentError("hooks: not a mapping of event names")

    def rewrite(node: Node) -> Node:
        if isinstance(node, dict):
            return {
                key: _plugin_command(value) if key == "command" and isinstance(value, str) else rewrite(value)
                for key, value in node.items()
            }
        if isinstance(node, list):
            return [rewrite(item) for item in node]
        return node

    return rewrite(hooks)


def plugin_agent(text: str) -> tuple[str, dict[str, Node]]:
    """An agent definition without its hooks, and those hooks by event, with each command rewritten for the plugin;
    an agent without hooks comes back as it is, with none."""
    # Lines end where YAML ends one, at CR, LF, and CRLF, and each kept line keeps the break it was written with.
    lines, breaks = lines_and_breaks(text)
    found = frontmatter.split(frontmatter.document_lines(text))
    if found is None:
        return text, {}
    head, _ = found
    document = frontmatter.Frontmatter(head)
    if HOOKS_KEY not in document:
        return text, {}
    if document.repeats(HOOKS_KEY):
        raise AgentError("hooks: written more than once, so no one block of event names can be moved")
    # The hooks key's line is the one the frontmatter reader reads it from, by its own KEY pattern, which takes blanks
    # before the colon; only a key line at column 0 matches KEY, so the reader read the key from exactly this line.
    start, inline = next(
        (index, match.group(2))
        for index, line in enumerate(head)
        if (match := frontmatter.KEY.match(line)) is not None and match.group(1) == HOOKS_KEY
    )
    end = next(
        (index for index in range(start + 1, len(head)) if head[index] and not head[index][0].isspace()), len(head)
    )
    if inline or start + 1 == end:
        raise AgentError("hooks: not a block mapping of event names")
    # A line indented with anything but spaces is not the item or key it reads as once its blanks are stripped.
    for line in head[start + 1 : end]:
        if (rest := line.lstrip(" ")) and rest[0].isspace():
            raise AgentError(f"hooks: a line is indented with a character other than a space: {line.strip()!r}")
    hooks = _commands(_node(head, start + 1, end))
    if not isinstance(hooks, dict):
        raise AgentError("hooks: not a mapping of event names")
    # The opening delimiter and the head before the hooks key, then the head after it, the closing delimiter, and the
    # body: head[index] is lines[index + 1].
    kept = [*range(start + 1), *range(end + 1, len(lines))]
    return "".join(lines[index] + breaks[index] for index in kept), hooks


def plugin_events(hooks: dict[str, Node], agent_type: str) -> dict[str, Node]:
    """An agent's hooks by event as a plugin's hooks file runs them for the agent of `agent_type`: each event an agent
    names for itself, as `Stop`, under the event the hooks file names it by, `SubagentStop`, with a matcher of that
    agent type alone, anchored at both ends; every other event as it is. An entry of such an event that gives its own
    matcher is refused, since an agent's `Stop` matches nothing, and so is an agent type a matcher cannot name as
    itself."""
    if not AGENT_TYPE.fullmatch(agent_type):
        raise AgentError(f"hooks: the agent type {agent_type} cannot be matched as itself")
    moved: dict[str, Node] = {}
    for event, entries in hooks.items():
        if event not in AGENT_EVENTS:
            moved[event] = entries
            continue
        matched: list[Node] = []
        for entry in entries if isinstance(entries, list) else [entries]:
            if not isinstance(entry, dict) or "matcher" in entry:
                raise AgentError(f"hooks: a {event} entry is a mapping of hooks with no matcher of its own")
            matched.append({"matcher": f"^{agent_type}$", **entry})
        moved[AGENT_EVENTS[event]] = matched
    return moved
