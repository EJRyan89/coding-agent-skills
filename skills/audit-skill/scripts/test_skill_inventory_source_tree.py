"""audit-skill run on the skills this source tree ships and keeps, rather than on a throwaway tree.

Each test reads files of skills other than audit-skill, which it neither imports nor names, so they sit in a suite of
their own: tests/validation/job_selection.py's CHANGE_REACHES selects this suite for a change to any skill's files, its
metadata, an agent, or a runtime prompt sample, without running the whole of test_skill_inventory.py for each one.

The check of every skill runs `scan` without its status lines, which write no subagent, model, or runtime candidate
and read every script of ejryan89-skill-core again for each skill, most of what the whole scan of a skill costs;
test_status_lines_write_no_subagent_model_or_runtime_candidate holds that they write none, and the scan of review-prs
below runs them whole.
"""

from __future__ import annotations

import ast
import io
import json
import re
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import skill_inventory
from markdown_sections import code_spans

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
    "PINNED_UNREADABLE",
    "RUNTIME_OVERCLAIMED",
    "RUNTIME_UNDECLARED",
    "RUNTIME_UNREADABLE",
)
# The top-level functions and classes of skill_inventory.py that write a line starting with one of SUBAGENT_CANDIDATES.
CANDIDATE_WRITERS = {"agent_lines", "setting_lines", "runtime_lines"}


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


def definitions(module: ast.Module) -> dict[str, ast.FunctionDef | ast.ClassDef]:
    """The functions and classes `module` defines at its top level, by name."""
    return {node.name: node for node in module.body if isinstance(node, ast.FunctionDef | ast.ClassDef)}


def candidate_writers(module: ast.Module) -> set[str]:
    """The top-level functions and classes of `module` holding a string, or an f-string's leading text, that is one
    of SUBAGENT_CANDIDATES alone or followed by a space, as a line the code writes starts."""
    found = set()
    for name, definition in definitions(module).items():
        for node in ast.walk(definition):
            text = node.values[0] if isinstance(node, ast.JoinedStr) and node.values else node
            if not isinstance(text, ast.Constant) or not isinstance(text.value, str):
                continue
            if any(text.value == word or text.value.startswith(f"{word} ") for word in SUBAGENT_CANDIDATES):
                found.add(name)
    return found


def reached_definitions(module: ast.Module, start: str) -> set[str]:
    """The top-level functions and classes of `module` that `start` names, or that one it names names, in turn: what
    a call from `start` can reach by name. A name a definition binds itself, as a parameter or by assigning it, is its
    own variable rather than the module's function or class of that name."""
    found = definitions(module)
    reached, pending = set(), [start]
    while pending:
        name = pending.pop()
        if name in reached:
            continue
        reached.add(name)
        nodes = list(ast.walk(found[name]))
        bound = {node.arg for node in nodes if isinstance(node, ast.arg)}
        bound |= {node.id for node in nodes if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}
        pending += [
            node.id for node in nodes if isinstance(node, ast.Name) and node.id in found and node.id not in bound
        ]
    return reached


def test_candidate_writers_finds_a_written_candidate_and_what_a_definition_reaches() -> None:
    module = ast.parse(
        "def a():\n    return [f'AGENT_UNDEFINED {x}']\n"
        "def b():\n    return ['RUNTIME_UNDECLARED']\n"
        "def c():\n    return ['RUNTIME_UNDECLARED_LATER', 'NOT AGENT_UNDEFINED', f'{x} PINNED_SUBAGENT']\n"
        "def d():\n    return c() + e + G().h()\n"
        "def e():\n    return a\n"
        "def f(a):\n    b = 1\n    return a + b\n"
        "class G:\n    def h(self):\n        return 'UNGUARDED_SUBAGENT x'\n"
        "CHECKS = ['PINNED_SUBAGENT']\n"
    )
    assert candidate_writers(module) == {"a", "b", "G"}
    assert reached_definitions(module, "d") == {"a", "c", "d", "e", "G"}
    assert reached_definitions(module, "f") == {"f"}


def test_status_lines_write_no_subagent_model_or_runtime_candidate() -> None:
    """The check of every skill below leaves out the status lines, so they must write no candidate it looks for."""
    module = ast.parse(Path(skill_inventory.__file__).read_text(encoding="utf-8"))
    assert candidate_writers(module) == CANDIDATE_WRITERS
    assert reached_definitions(module, "status_lines").isdisjoint(CANDIDATE_WRITERS)


@pytest.mark.parametrize("folder", SKILL_FOLDERS, ids=lambda folder: folder.relative_to(REPOSITORY_ROOT).as_posix())
def test_no_skill_this_source_ships_or_keeps_yields_a_subagent_model_or_runtime_candidate(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each command also runs with the review confinement's judge refusing to run, which the command line never
    reaches, so its reads and lines are what they are without a confinement."""

    def unconfined(*_: object) -> str:
        raise AssertionError("the command line judged a path as a review's confinement does")

    monkeypatch.setattr(skill_inventory, "status_lines", lambda _: [])
    monkeypatch.setattr(skill_inventory.Confinement, "relative", unconfined)
    found = []
    for command, target in (("inventory", folder), ("scan", folder), ("tools", folder / "SKILL.md")):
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
        # The count of what each Read of its diff returned, which decides nothing: a count that fails leaves the read
        # uncounted, which runs the reviewer again and never passes it, so it blocks nothing.
        "AGENT_HOOK code-review-reviewer PostToolUse Read {{PYTHON}} timeout=30 on_failure=default",
        # The mark of the reviewer's end, which decides nothing either: a mark that fails leaves the attempt running
        # until the reviewer limit, so it blocks nothing; an agent's Stop matches no tool, so its matcher is `*`.
        "AGENT_HOOK code-review-reviewer Stop * {{PYTHON}} timeout=30 on_failure=default",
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


# A prompt a skill quotes for a subagent that reads a file a placeholder names, as `Read <prompt file> and follow it.`
QUOTED_FILE_PROMPT = re.compile(r"Read <[^>]+>")


@pytest.mark.parametrize("folder", SKILL_FOLDERS, ids=lambda folder: folder.name)
def test_every_quoted_prompt_that_hands_a_subagent_a_file_is_a_runtime_prompt(folder: Path) -> None:
    # The file a subagent is told to read is written at runtime, so the audit sees its prompt only through a sample,
    # whatever the placeholder calls it.
    main = folder / "SKILL.md"
    text = main.read_text(encoding="utf-8").splitlines()
    handed = [
        index + 1
        for index in skill_inventory.prose_lines(text)
        if skill_inventory.DELEGATION.search(text[index])
        and any(QUOTED_FILE_PROMPT.match(span.text) for span in code_spans(text[index]))
    ]
    printed = lines("scan", main, ("RUNTIME_PROMPT ",))
    found = {int(line.split()[2]) for line in printed if line.split()[1] == main.as_posix()}
    assert [line for line in handed if line not in found] == []


@pytest.mark.parametrize("folder", SKILL_FOLDERS, ids=lambda folder: folder.name)
def test_every_runtime_prompt_a_skill_this_source_ships_or_keeps_hands_a_subagent_has_a_sample(folder: Path) -> None:
    # tools/runtime_prompts.py keeps a sample for each skill whose subagent reads a prompt a script writes, so the audit
    # measures what the subagent reads, a repository skill's included.
    assert lines("scan", folder / "SKILL.md", ("RUNTIME_PROMPT_UNSAMPLED",)) == []


def test_no_skill_here_has_a_fence_whose_label_the_audit_does_not_know() -> None:
    unknown = [
        line
        for folder in SKILL_FOLDERS
        for line in skill_inventory.scan([folder], compare_status=False)
        if line.startswith("CUE ") and line.split()[3] == "unknown-fence"
    ]
    assert unknown == []
