"""The one rule for which repository paths are a coding agent's configuration, and where a code review's source
snapshot holds a code file kept in an agent-configuration folder as inert text.

ejryan89-code-review-core's snapshot leaves each agent-configuration path out as an `agent-instruction` exclusion, so
no reviewer loads a pull request's own instructions, but holds a code file kept in an agent folder at the path
`held_code_path` gives; a reader of that snapshot, such as a repository's review conditions, holds each `held` entry
of its manifest to the same function, so a forged entry never moves a file a reviewer reads.
"""

from __future__ import annotations

import unicodedata
from pathlib import PurePosixPath

# The folder at a snapshot's root that holds the text of a document whose own path a reviewer's file reader would
# parse as that format: Claude Code's Read takes any file named .pdf for a PDF and refuses text there. No path of
# the repository may be in it, as none may be the snapshot's manifest.
HELD_TEXT_FOLDER = "source-snapshot-text"
# The folders a coding agent reads its configuration from, by their case-folded name: every file in one, at any depth,
# is agent configuration, but a code file `held_code_path` holds as text in HELD_TEXT_FOLDER. `.copilot` is Copilot
# CLI's project folder, whose skills and MCP servers it loads in a trusted workspace (its changelog).
AGENT_FOLDERS = frozenset({".agents", ".claude", ".codex", ".copilot", ".cursor", ".windsurf"})
# The instruction and settings files a coding agent loads by their case-folded name, in any folder: `.mcp.json` is
# Claude Code's project MCP servers.
AGENT_INSTRUCTION_NAMES = frozenset(
    {
        "agents.md",
        "agents.override.md",
        "claude.md",
        "claude.local.md",
        "copilot-instructions.md",
        "gemini.md",
        ".mcp.json",
    }
)
# The folders right under a `.github` folder, at any depth, that hold Copilot's agents, instructions, prompts, and
# skills, Copilot CLI's repository settings, `copilot/settings.json` and `copilot/settings.local.json` (its
# configuration directory reference), and its extensions, code it runs.
COPILOT_FOLDERS = frozenset({"agents", "copilot", "extensions", "instructions", "prompts", "skills"})
# The files right in a `.github` folder, at any depth, that Copilot CLI loads as its MCP and language servers.
COPILOT_FILES = frozenset({"mcp.json", "lsp.json"})
# The folder right under a `.github` folder whose `.json` files directly in it Copilot loads as repository-level hooks
# (its hooks reference); a script or a deeper file there is source a reviewer reads.
COPILOT_HOOKS_FOLDER = "hooks"
# The case-folded suffixes of the code files in an agent folder a snapshot reads, held as text: none is a format a
# coding agent loads as instructions, definitions, or settings, and none starts with `md`, so no 8.3 short name of a
# held file ends in `.MD`.
AGENT_FOLDER_CODE_SUFFIXES = frozenset(
    {".py", ".pyi", ".sh", ".bash", ".ps1", ".psm1", ".js", ".mjs", ".cjs", ".ts", ".mts", ".cts", ".jsx", ".tsx"}
)
# How a held code file's path spells each agent folder on its way, in place of its dot: `.Claude` as `dot-Claude`.
HELD_AGENT_FOLDER_PREFIX = "dot-"


def is_agent_instruction_path(relative: str) -> bool:
    """Whether a path, read case-folded, is agent configuration: in an agent folder, an instruction file by its name,
    or in one of Copilot's folders under a `.github` folder, one of Copilot's files right in it, a `.json` file directly
    in its hooks folder, or a Copilot instructions file there. A snapshot leaves each one out as `agent-instruction`,
    but a code file `held_code_path` holds as text."""
    path = PurePosixPath(relative)
    parts = tuple(part.casefold() for part in path.parts)
    if any(part in AGENT_FOLDERS for part in parts):
        return True
    if path.name.casefold() in AGENT_INSTRUCTION_NAMES:
        return True
    # A `.github` folder at any depth holds Copilot's agents, instructions, prompts, and skills.
    for index, part in enumerate(parts[:-1]):
        if part != ".github":
            continue
        if parts[index + 1] in COPILOT_FOLDERS:
            return True
        if parts[index + 1] in COPILOT_FILES and index + 2 == len(parts):
            return True
        if parts[index + 1] == COPILOT_HOOKS_FOLDER and index + 3 == len(parts) and parts[-1].endswith(".json"):
            return True
        if path.name.casefold().endswith(".instructions.md"):
            return True
    return False


def held_code_path(relative: str) -> str | None:
    """Where a snapshot holds the code file at `relative`, kept in an agent-configuration folder, as inert text; or
    None when it holds none there, and the path stays an `agent-instruction` exclusion: a path in no agent folder, a
    file whose suffix is not in AGENT_FOLDER_CODE_SUFFIXES, or one whose held path would still name agent
    configuration (see `names_agent_configuration`).

    The held path is `relative` in HELD_TEXT_FOLDER, which no repository path may be in, with each agent folder on
    its way, found by its case-folded name as `is_agent_instruction_path` finds it, spelled with
    HELD_AGENT_FOLDER_PREFIX in place of its dot, as written otherwise: `.Claude/a.py` is held at
    `source-snapshot-text/dot-Claude/a.py`. So no runtime that walks the snapshot finds an agent folder or an
    instruction file in it, and the snapshot writes no folder by an agent folder's name that a Windows short name could
    open. Two paths held at one place are settled as any name collision is, by the snapshot's writer."""
    parts = relative.split("/")
    if not any(part.casefold() in AGENT_FOLDERS for part in parts[:-1]):
        return None
    if PurePosixPath(parts[-1]).suffix.casefold() not in AGENT_FOLDER_CODE_SUFFIXES:
        return None
    spelled = [HELD_AGENT_FOLDER_PREFIX + part[1:] if part.casefold() in AGENT_FOLDERS else part for part in parts]
    held = "/".join([HELD_TEXT_FOLDER, *spelled])
    return None if names_agent_configuration(held) else held


def names_agent_configuration(relative: str) -> bool:
    """Whether a path names agent configuration in its compatibility case fold, the furthest Unicode folds it, so no
    case, width, or compatibility form of a name gets past: an agent-instruction path by `is_agent_instruction_path`,
    or a segment, a folder's included, that is an instruction file's name or a Copilot instructions file's."""
    folded = unicodedata.normalize("NFKC", unicodedata.normalize("NFKC", relative).casefold())
    return is_agent_instruction_path(folded) or any(
        part in AGENT_INSTRUCTION_NAMES or part.endswith(".instructions.md") for part in folded.split("/")
    )
