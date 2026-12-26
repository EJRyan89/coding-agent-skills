from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent_configuration import AGENT_FOLDERS, held_code_path, is_agent_instruction_path, names_agent_configuration
from runtime_support import CONFIGURATION_HOMES


def test_each_catalogued_runtime_s_configuration_folder_is_an_agent_folder() -> None:
    # A review writes a folder missing here into its snapshot as ordinary source, the head's own instructions included.
    assert {folder.casefold() for folder, _ in CONFIGURATION_HOMES.values()} <= AGENT_FOLDERS


def test_the_agent_folders_are_these_and_no_other() -> None:
    # A review reads a change in a folder added here from the diff alone, and reports no coverage gap for it.
    assert {".agents", ".claude", ".codex", ".copilot", ".cursor", ".windsurf"} == AGENT_FOLDERS


@pytest.mark.parametrize(
    ("expected", "relative"),
    [
        (True, ".claude/settings.json"),
        (True, "deep/.Codex/config.toml"),
        (True, ".cursor/rules/x.py"),
        (True, "docs/CLAUDE.md"),
        (True, "Agents.Override.md"),
        (True, "AGENTS.md"),
        (True, "sub/CLAUDE.local.md"),
        (True, "docs/Copilot-Instructions.md"),
        (True, "GEMINI.md"),
        (True, "nested/.github/skills/x/SKILL.md"),
        (True, ".github/Instructions/x.md"),
        (True, ".github/x/style.instructions.md"),
        # Copilot CLI's project folder, its repository settings, and its repository-level hook files.
        (True, ".copilot/skills/x/SKILL.md"),
        (True, ".copilot/mcp-config.json"),
        (True, "nested/.Copilot/agents/x.md"),
        (True, ".github/copilot/settings.json"),
        (True, ".github/Copilot/settings.local.json"),
        (True, ".github/hooks/guard.json"),
        (True, "nested/.github/Hooks/Guard.JSON"),
        # Claude Code's project MCP servers, in any folder.
        (True, ".mcp.json"),
        (True, "sub/.MCP.json"),
        # Copilot CLI's MCP servers, language servers, and extensions in a `.github` folder.
        (True, ".github/mcp.json"),
        (True, "nested/.GitHub/MCP.JSON"),
        (True, ".github/lsp.json"),
        (True, "nested/.github/LSP.json"),
        (True, ".github/extensions/x/extension.mjs"),
        (True, "nested/.github/Extensions/x/README.md"),
        (False, "src/app.py"),
        (False, ".github/workflows/ci.yml"),
        (False, "dot-claude/x.py"),
        (False, "claude/x.py"),
        # A hook script, a hook file below the hooks folder's top, and an MCP file by another name stay source.
        (False, ".github/hooks/run.sh"),
        (False, ".github/hooks/scripts/guard.json"),
        (False, "hooks/guard.json"),
        (False, "docs/mcp.json"),
        (False, "copilot/settings.json"),
        # A settings file of that name outside a `.github` folder's top, and an extensions folder outside `.github`.
        (False, "docs/lsp.json"),
        (False, ".github/workflows/mcp.json"),
        (False, ".github/config/lsp.json"),
        (False, "extensions/x/extension.mjs"),
    ],
)
def test_a_path_is_agent_configuration_by_its_case_folded_folders_and_name(expected: bool, relative: str) -> None:
    assert is_agent_instruction_path(relative) is expected


@pytest.mark.parametrize(
    ("relative", "held"),
    [
        (".claude/scripts/tool.py", "source-snapshot-text/dot-claude/scripts/tool.py"),
        ("a/.Agents/b/.windsurf/c.TSX", "source-snapshot-text/a/dot-Agents/b/dot-windsurf/c.TSX"),
        # A file named as an agent folder keeps its name: only a folder on the way is spelled otherwise.
        (".codex/.cursor.sh", "source-snapshot-text/dot-codex/.cursor.sh"),
    ],
)
def test_a_code_file_in_an_agent_folder_is_held_with_each_agent_folder_spelled_dot(relative: str, held: str) -> None:
    assert held_code_path(relative) == held
    assert not names_agent_configuration(held)


@pytest.mark.parametrize(
    "suffix",
    [".py", ".pyi", ".sh", ".bash", ".ps1", ".psm1", ".js", ".mjs", ".cjs", ".ts", ".mts", ".cts", ".jsx", ".tsx"],
)
def test_each_code_suffix_is_held_in_any_case(suffix: str) -> None:
    for spelled in (suffix, suffix.upper()):
        assert held_code_path(f".claude/tool{spelled}") == f"source-snapshot-text/dot-claude/tool{spelled}"


@pytest.mark.parametrize(
    "relative",
    [
        "src/tool.py",
        ".claude/settings.json",
        ".claude/skills/x/SKILL.md",
        ".claude/x.pyc",
        ".claude/noext",
        # Its held path would still name an instruction file, in a case or compatibility form.
        ".claude/CLAUDE.md/x.py",
        ".claude/\uff23\uff2c\uff21\uff35\uff24\uff25.md/x.py",
        ".claude/a.instructions.md/x.py",
        ".claude/.github/skills/x.py",
    ],
)
def test_a_path_held_nowhere_stays_agent_configuration(relative: str) -> None:
    assert held_code_path(relative) is None


@pytest.mark.parametrize(
    ("expected", "relative"),
    [
        (True, "x/\uff0eclaude/y.py"),
        (True, "x/\u216d\u216c\uff21\uff35\uff24\uff25.md"),
        (True, "folder.instructions.md/x.py"),
        (False, "source-snapshot-text/dot-claude/x.py"),
    ],
)
def test_a_name_in_any_case_width_or_compatibility_form_names_agent_configuration(
    expected: bool, relative: str
) -> None:
    assert names_agent_configuration(relative) is expected
