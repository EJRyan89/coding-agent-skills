"""audit-skill run on the skills this source tree ships and keeps, rather than on a throwaway tree.

Each test reads files of skills other than audit-skill, which it neither imports nor names, so they sit in a suite of
their own: tests/validation/job_selection.py's CHANGE_REACHES selects this suite for a change to any skill's files, its
metadata, an agent, or a runtime prompt sample, without running the whole of test_skill_inventory.py for each one.
"""

from __future__ import annotations

import io
import json
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import skill_inventory

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
# Every skill this source ships or keeps, by the folders skills sit in.
SKILL_FOLDERS = sorted(
    path.parent
    for root in (REPOSITORY_ROOT / "skills", REPOSITORY_ROOT / ".claude" / "skills")
    for path in root.glob("*/SKILL.md")
)
# Every candidate line the subagent, model, and runtime checks print, which no skill this source ships yields.
SUBAGENT_CANDIDATES = (
    "AGENT_UNDEFINED",
    "AGENT_UNDECLARED",
    "AGENT_UNREADABLE",
    "UNGUARDED_SUBAGENT",
    "PINNED_SUBAGENT",
    "RUNTIME_OVERCLAIMED",
    "RUNTIME_UNDECLARED",
    "RUNTIME_UNREADABLE",
)


def run(*arguments: str) -> tuple[int, list[str], str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = skill_inventory.main(list(arguments))
    return code, stdout.getvalue().splitlines(), stderr.getvalue()


def lines(command: str, target: Path, prefixes: tuple[str, ...]) -> list[str]:
    """The lines a command prints for `target` that start with one of `prefixes`, the command having succeeded."""
    code, printed, error = run(command, str(target))
    assert code == 0, error
    return [line for line in printed if line.startswith(prefixes)]


def test_this_source_ships_and_keeps_skills() -> None:
    assert any(folder.parent.name == "skills" and folder.parent.parent.name == ".claude" for folder in SKILL_FOLDERS)
    assert any(folder.parent == REPOSITORY_ROOT / "skills" for folder in SKILL_FOLDERS)


@pytest.mark.parametrize("folder", SKILL_FOLDERS, ids=lambda folder: folder.relative_to(REPOSITORY_ROOT).as_posix())
def test_no_skill_this_source_ships_or_keeps_yields_a_subagent_model_or_runtime_candidate(folder: Path) -> None:
    found = []
    for command, target in (("scan", folder), ("tools", folder / "SKILL.md")):
        code, printed, _ = run(command, str(target))
        assert code == 0, (command, printed[-1:])
        found += [line for line in printed if line.startswith(SUBAGENT_CANDIDATES)]
    assert found == []


def test_review_prs_names_the_reviewer_its_tools_model_and_guard() -> None:
    skill = REPOSITORY_ROOT / "skills" / "review-prs"
    definition = REPOSITORY_ROOT / "agents" / "code-review-reviewer.md"
    assert lines("scan", skill, ("AGENT",)) == [
        f"AGENT code-review-reviewer {definition.as_posix()}",
        "AGENT_TOOLS code-review-reviewer Read,Grep,Glob,Write,Edit,Bash",
        "AGENT_MODEL code-review-reviewer inherit",
        "AGENT_CLAUDE_MD code-review-reviewer omitted",
        "AGENT_HOOK code-review-reviewer PreToolUse Read|Grep|Glob|Write|Edit|Bash {{PYTHON}} timeout=30 "
        "on_failure=block",
    ]
    assert "DECLARED agent code-review-reviewer via ejryan89-code-review-core" in lines(
        "inventory", skill, ("DECLARED",)
    )


def test_review_prs_and_review_document_take_each_role_from_printed_lines_and_pin_nothing() -> None:
    for name in ("review-prs", "review-document"):
        found = lines("tools", REPOSITORY_ROOT / "skills" / name / "SKILL.md", ("SUBAGENT", "PINNED"))
        assert {" ".join([line.split()[0], *line.split()[3:]]) for line in found} == {
            "SUBAGENT_MODEL printed MODEL",
            "SUBAGENT_EFFORT printed EFFORT",
        }, name


def test_review_document_states_each_runtimes_level_needs_and_reason() -> None:
    skill = REPOSITORY_ROOT / "skills" / "review-document"
    metadata = json.loads((REPOSITORY_ROOT / "deploy-meta" / "review-document.json").read_text(encoding="utf-8"))
    codex = metadata["runtime_support"]["codex"]
    runtime = lines("tools", skill / "SKILL.md", ("RUNTIME",))
    assert "RUNTIME claude-code full needs=none" in runtime
    assert f"RUNTIME codex partial needs={','.join(codex['needs'])} {codex['reason']}" in runtime
    assert "RUNTIME_NEEDS fail-closed-agent-hooks agent code-review-reviewer" in runtime
    assert "RUNTIME_NEEDS sandbox-network tool gh" in runtime
    assert [line for line in runtime if line.startswith("RUNTIME_OVERCLAIMED")] == []
    declared = lines("inventory", skill, ("DECLARED optional-tool",))
    assert declared == [f"DECLARED optional-tool {tool}" for tool in metadata["optional_tools"]]
