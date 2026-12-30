from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any, override
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "skills" / "ejryan89-skill-core" / "scripts"))
# The git fixture template and the folder removal the repository-skill and tools suites share.
sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "tests" / "tools"))
# The repository's top, for the regeneration tools whose sources the gates name.
sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

import change_skill
from fixture_template import FixtureTemplate, repository_shape
from tree_removal import remove_tree

# The tools whose sources the gates hold a copy of. This folder's type check runs mypy from the folder, where tools/ is
# no package.
from tools import audit_rules, reader_outputs, runtime_prompts  # type: ignore[import-not-found]  # see above

SCRIPT = Path(__file__).resolve().parent / "change_skill.py"
REPOSITORY = Path(__file__).resolve().parents[4]
GIT_CONFIG: Mapping[str, str] = MappingProxyType({"init.defaultBranch": "main"})


def skill_text(description: str, body: str = "Run it.\n", grants: str = '["Read"]') -> str:
    return f"---\nname: x\ndescription: {description}\nallowed-tools: {grants}\n---\n\n# X\n\n{body}"


# A source tree with a shipped skill, a repository skill, a skill declaring an agent, and a skill with scenarios
# whose skill_deps reach the pipeline it runs.
BASE_FILES = {
    "skills/alpha/SKILL.md": skill_text("Alpha does a thing. Use it when asked."),
    "skills/alpha/scripts/alpha.py": "print('alpha')\n",
    "deploy-meta/alpha.json": json.dumps({"tools": [], "agent_deps": []}) + "\n",
    ".claude/skills/beta/SKILL.md": skill_text("Beta does a thing. Use it when asked."),
    "agents/helper.md": "---\nname: helper\n---\n\nHelp.\n",
    "skills/gamma/SKILL.md": skill_text("Gamma does a thing. Use it when asked."),
    "deploy-meta/gamma.json": json.dumps({"agent_deps": ["helper"]}) + "\n",
    "skills/ejryan89-code-review-core/SKILL.md": skill_text("The pipeline. Use it when asked."),
    "skills/ejryan89-code-review-core/scripts/review_pipeline.py": "print('pipeline')\n",
    "deploy-meta/ejryan89-code-review-core.json": json.dumps({"skill_deps": []}) + "\n",
    "skills/review-prs/SKILL.md": skill_text("Reviews. Use it when asked."),
    "deploy-meta/review-prs.json": json.dumps({"skill_deps": ["ejryan89-code-review-core"]}) + "\n",
    "tests/fixtures/skill-evals/review-prs/clean-change/scenario.json": "{}\n",
    "skills/runtime-compatibility.md": "Shared guidance.\n",
    "docs/guide.md": "# Guide\n",
}


def git(directory: Path, *arguments: str) -> str:
    result = subprocess.run(["git", "-C", str(directory), *arguments], capture_output=True, text=True, encoding="utf-8")
    if result.returncode != 0:
        raise AssertionError(f"git {' '.join(arguments)} failed: {result.stderr}")
    return result.stdout.strip()


def write(root: Path, files: Mapping[str, str]) -> None:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")


def run(argv: list[str], root: Path) -> tuple[int, list[str]]:
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = change_skill.main(argv, root=root)
    return code, output.getvalue().splitlines()


class SectionTests(unittest.TestCase):
    DOCUMENT = (
        "# Title\n\n## Files\n\nThe paragraph before the first subsection.\n\n"
        "### Granting tools\n\nGrant both shells.\n\n```markdown\n## Not a heading\n```\n\nStill granting.\n\n"
        "### `audit-skill`\n\nAudit it.\n\n"
        "## Validation\n\nRun the checks.\n"
    )

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "check out"
        write(self.root, {"docs/adding-a-skill.md": self.DOCUMENT, "docs/notes.txt": "## Files\n"})
        write(Path(temporary.name), {"outside.md": "## Files\n\nOutside.\n"})

    def test_a_subsection_runs_to_the_next_heading_past_a_fenced_heading_shaped_line(self) -> None:
        self.assertEqual(
            (
                0,
                [
                    'SECTION "docs/adding-a-skill.md" 7-15 ### Granting tools',
                    "",
                    "Grant both shells.",
                    "",
                    "```markdown",
                    "## Not a heading",
                    "```",
                    "",
                    "Still granting.",
                ],
            ),
            run(["section", "Granting tools"], self.root),
        )

    def test_a_section_stops_at_its_first_subsection(self) -> None:
        self.assertEqual(
            (0, ['SECTION "docs/adding-a-skill.md" 3-5 ## Files', "", "The paragraph before the first subsection."]),
            run(["section", "Files"], self.root),
        )

    def test_a_title_matches_a_heading_without_its_backticks_and_the_last_section_runs_to_the_end(self) -> None:
        self.assertEqual(
            (0, ['SECTION "docs/adding-a-skill.md" 17-19 ### `audit-skill`', "", "Audit it."]),
            run(["section", "audit-skill"], self.root),
        )
        self.assertEqual(
            (0, ['SECTION "docs/adding-a-skill.md" 21-23 ## Validation', "", "Run the checks."]),
            run(["section", "Validation", "--document", "docs/adding-a-skill.md"], self.root),
        )

    def test_a_title_no_heading_reads_lists_the_headings_and_fails(self) -> None:
        code, lines = run(["section", "Not a heading"], self.root)
        self.assertEqual(1, code)
        self.assertEqual(
            [
                "HEADING 1 # Title",
                "HEADING 3 ## Files",
                "HEADING 7 ### Granting tools",
                "HEADING 17 ### `audit-skill`",
                "HEADING 21 ## Validation",
                'FAILED no heading of the document reads "Not a heading"',
            ],
            lines,
        )

    def test_a_line_separator_in_a_heading_or_a_section_line_prints_no_line_of_its_own(self) -> None:
        # A document's line ends only at CR or LF, so each U+2028 stays inside its line; printed raw, it would start a
        # HEADING or FAILED line of its own for a reader that splits at every line break. A section line's tab and its
        # trailing spaces, a Markdown hard break, are the document's own and print as they are.
        heading = "Line\u2028HEADING 9 ## Forged"
        write(self.root, {"docs/separator.md": f"## {heading}\n\n\tOne\u2028FAILED forged  \n"})
        code, lines = run(["section", "Not a heading", "--document", "docs/separator.md"], self.root)
        self.assertEqual(
            (1, ["HEADING 1 ## Line HEADING 9 ## Forged", 'FAILED no heading of the document reads "Not a heading"']),
            (code, lines),
        )
        self.assertEqual(
            (0, ['SECTION "docs/separator.md" 1-3 ## Line HEADING 9 ## Forged', "", "\tOne FAILED forged  "]),
            run(["section", heading, "--document", "docs/separator.md"], self.root),
        )

    def test_a_title_two_headings_read_fails_rather_than_choosing(self) -> None:
        write(self.root, {"docs/twice.md": "## Files\n\none\n\n### Files\n\ntwo\n"})
        code, lines = run(["section", "Files", "--document", "docs/twice.md"], self.root)
        self.assertEqual((1, 'FAILED 2 headings of the document reads "Files"'), (code, lines[-1]))

    def test_a_document_outside_the_checkout_or_not_markdown_is_refused(self) -> None:
        for document in ("../outside.md", "docs/notes.txt", "docs/missing.md", str(self.root.parent / "outside.md")):
            with self.subTest(document=document):
                code, lines = run(["section", "Files", "--document", document], self.root)
                self.assertEqual(1, code)
                self.assertEqual([f"FAILED {document} is not a Markdown file in this checkout"], lines)
        (self.root / "docs" / "folder.md").mkdir(parents=True)
        code, lines = run(["section", "Files", "--document", "docs/folder.md"], self.root)
        self.assertEqual((1, ["FAILED docs/folder.md is not a file"]), (code, lines))

    def test_the_script_prints_a_section_of_this_checkout_as_a_program(self) -> None:
        completed = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "section", "Granting tools"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
        self.assertRegex(completed.stdout.splitlines()[0], r'^SECTION "docs/adding-a-skill\.md" \d+-\d+ ### Granting')


def test_reach_follows_skill_deps_through_a_chain_past_a_cycle_and_an_unreadable_skill() -> None:
    meta: dict[str, dict[str, object] | None] = {
        "alpha": {"skill_deps": ["beta"]},
        "beta": {"skill_deps": ["gamma", "alpha"]},
        "gamma": None,
        "delta": {"skill_deps": ["alpha"]},
    }
    assert change_skill.reach("alpha", meta) == {"alpha", "beta", "gamma"}
    assert change_skill.reach("gamma", meta) == {"gamma"}
    assert change_skill.reach("unlisted", meta) == {"unlisted"}
    assert change_skill.unreadable_in(change_skill.reach("alpha", meta), meta)
    assert not change_skill.unreadable_in(change_skill.reach("delta", {**meta, "gamma": {}}), {**meta, "gamma": {}})


def build_source_tree(root: Path) -> None:
    """A source tree holding BASE_FILES committed on main, on a branch `work` from it."""
    write(root, BASE_FILES)
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    git(root, "switch", "-q", "-c", "work")


# Building the source tree starts four git processes, so each process builds it once and each test gets a copy.
SOURCE_TREE = FixtureTemplate("source tree", build_source_tree)


class FixtureTemplateTests(unittest.TestCase):
    git_config = GIT_CONFIG

    def test_a_copied_source_tree_matches_a_freshly_built_one(self) -> None:
        fresh, copied = (Path(tempfile.mkdtemp(prefix="change-skill-template-")).resolve() for _ in range(2))
        self.addCleanup(remove_tree, fresh)
        self.addCleanup(remove_tree, copied)
        build_source_tree(fresh / "source tree")
        SOURCE_TREE.copy(copied / "source tree")
        self.assertEqual(repository_shape(fresh, ["source tree"]), repository_shape(copied, ["source tree"]))


class UserOnlyTests(unittest.TestCase):
    def test_user_only_reads_the_key_as_the_shared_reader_does(self) -> None:
        # A true in any case is user-only, as the deployer writes the adapter; frontmatter that cannot be read is not.
        cases = {
            "---\nname: z\ndisable-model-invocation: TRUE\n---\n": True,
            "---\nname: z\ndisable-model-invocation: false\n---\n": False,
            "---\nname: z\ndisable-model-invocation: [true]\n---\n": False,
            "---\nname: z\n": False,
            "# No frontmatter\n": False,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertIs(expected, change_skill.user_only(text))
        self.assertFalse(change_skill.user_only(None))


class GateTests(unittest.TestCase):
    git_config = GIT_CONFIG

    @override
    def setUp(self) -> None:
        temporary = Path(tempfile.mkdtemp(prefix="change-skill-gates-"))
        self.addCleanup(remove_tree, temporary)
        self.root = SOURCE_TREE.copy(temporary / "source tree")

    def gates(
        self, committed: Mapping[str, str] | None = None, uncommitted: Mapping[str, str] | None = None
    ) -> list[str]:
        """The lines after BASE and CHANGED for a change committed on the branch, then left in the working tree."""
        if committed:
            write(self.root, committed)
            git(self.root, "add", "-A")
            git(self.root, "commit", "-q", "-m", "change")
        write(self.root, uncommitted or {})
        code, lines = run(["gates", "--base", "main"], self.root)
        self.assertEqual(0, code, lines)
        self.assertRegex(lines[0], r"^BASE main [0-9a-f]{40}$")
        self.assertTrue(lines[1].startswith("CHANGED "))
        self.assertEqual(f"OWED {len(lines) - 3}", lines[-1])
        return lines[2:-1]

    def test_nothing_changed_owes_nothing(self) -> None:
        self.assertEqual([], self.gates())

    def test_an_untracked_sidecar_macos_writes_is_no_change_and_any_other_dot_underscore_file_is(self) -> None:
        # The AppleDouble header and the bytes after it, as macOS writes a sidecar on a FAT or exFAT volume.
        sidecar = b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        \x00\x02"
        (self.root / "skills" / "alpha" / "._SKILL.md").write_bytes(sidecar)
        code, lines = run(["gates", "--base", "main"], self.root)
        self.assertEqual((0, ["CHANGED 0", "OWED 0"]), (code, lines[1:]), lines)
        (self.root / "skills" / "alpha" / "._alone.md").write_bytes(sidecar)
        self.assertEqual(["GATE audit-skill alpha"], self.gates())

    def test_a_touched_unchanged_file_is_no_change_and_the_listing_leaves_the_index_as_it_was(self) -> None:
        # changed: the listing ran a working-tree git diff, which refreshes each entry whose stat data moved and
        # writes the index back under its lock, so a commit made in the checkout during the listing failed on it.
        skill = self.root / "skills" / "alpha" / "SKILL.md"
        moved = skill.stat().st_mtime + 7
        os.utime(skill, (moved, moved))
        index = self.root / ".git" / "index"
        before = index.read_bytes()
        code, lines = run(["gates", "--base", "main"], self.root)
        self.assertEqual((0, "CHANGED 0"), (code, lines[1]), lines)
        self.assertEqual(before, index.read_bytes(), "the listing wrote the index")

    def test_a_body_change_owes_the_cost_audit_alone(self) -> None:
        body = skill_text("Alpha does a thing. Use it when asked.", body="Run it twice.\n")
        self.assertEqual(["GATE audit-skill alpha"], self.gates(committed={"skills/alpha/SKILL.md": body}))

    def test_what_an_agent_reads_owes_the_audit_a_script_owes_it_if_its_output_changed_and_a_suite_owes_none(
        self,
    ) -> None:
        body = skill_text("Alpha does a thing. Use it when asked.", body="Run it twice.\n")
        metadata = json.dumps({"tools": ["gh"], "agent_deps": []}) + "\n"
        reference = "REGENERATE python tools/skill_reference.py --write"
        always, if_output = "GATE audit-skill alpha", "GATE audit-skill alpha if-output"
        script, suite = {"skills/alpha/scripts/alpha.py": "1\n"}, {"skills/alpha/scripts/test_alpha.py": "pass\n"}
        cases: dict[str, tuple[Mapping[str, str], list[str]]] = {
            "Markdown": ({"skills/alpha/SKILL.md": body}, [always]),
            "a reference": ({"skills/alpha/references/rules.md": "# Rules\n"}, [always]),
            "a reference that is no Markdown": ({"skills/alpha/references/rules.json": "{}\n"}, [always]),
            "Markdown beside the scripts": ({"skills/alpha/scripts/notes.md": "# Notes\n"}, [always]),
            "metadata": ({"deploy-meta/alpha.json": metadata}, [reference, always]),
            "a script": (script, [if_output]),
            "a script that is no Python": ({"skills/alpha/scripts/alpha.sh": "true\n"}, [if_output]),
            "a suite": (suite, []),
            "a script and its suite": ({**script, **suite}, [if_output]),
            "a script and Markdown": ({**script, "skills/alpha/SKILL.md": body}, [always]),
            "a repository skill's Markdown": (
                {".claude/skills/beta/references/rules.md": "# Rules\n"},
                ["GATE audit-skill beta"],
            ),
            "a repository skill's script": (
                {".claude/skills/beta/scripts/beta.py": "1\n"},
                ["GATE audit-skill beta if-output"],
            ),
            "a repository skill's suite": ({".claude/skills/beta/scripts/test_beta.py": "pass\n"}, []),
        }
        for name, (files, expected) in cases.items():
            with self.subTest(change=name):
                self.assertEqual(expected, self.gates(uncommitted=files))
                git(self.root, "checkout", "-q", "--", ".")
                git(self.root, "clean", "-q", "-f", "-d")

    def test_a_removed_reference_owes_the_audit_and_a_removed_suite_owes_none(self) -> None:
        self.on_main({"skills/alpha/references/rules.md": "# Rules\n", "skills/alpha/scripts/test_alpha.py": "pass\n"})
        (self.root / "skills/alpha/scripts/test_alpha.py").unlink()
        self.assertEqual([], self.gates())
        (self.root / "skills/alpha/references/rules.md").unlink()
        self.assertEqual(["GATE audit-skill alpha"], self.gates())

    def test_a_script_beside_a_changed_agent_owes_the_audit_of_the_skill_declaring_it(self) -> None:
        changed = {"agents/helper.md": "---\nname: helper\n---\n\nHelp more.\n", "skills/gamma/scripts/g.py": "1\n"}
        self.assertEqual(["GATE audit-skill gamma", "GATE runtime-canary gamma"], self.gates(uncommitted=changed))

    def test_the_audits_owed_come_before_those_a_printed_line_decides(self) -> None:
        body = skill_text("Gamma does a thing. Use it when asked.", body="Run it twice.\n")
        changed = {"skills/alpha/scripts/alpha.py": "1\n", ".claude/skills/beta/references/rules.md": body}
        self.assertEqual(["GATE audit-skill beta", "GATE audit-skill alpha if-output"], self.gates(uncommitted=changed))

    def test_a_description_change_owes_the_reference_the_canary_and_the_trigger_run(self) -> None:
        changed = skill_text("Alpha does another thing. Use it when asked.")
        self.assertEqual(
            [
                "REGENERATE python tools/skill_reference.py --write",
                "GATE audit-skill alpha",
                "GATE runtime-canary alpha",
                "GATE evaluate-skill alpha trigger",
            ],
            self.gates(uncommitted={"skills/alpha/SKILL.md": changed}),
        )

    def test_a_skill_with_only_a_trigger_scenario_owes_its_run_for_a_description_change_alone(self) -> None:
        scenario = {"tests/fixtures/skill-evals/alpha/description/scenario.json": '{"mode": "trigger"}\n'}
        body = skill_text("Alpha does a thing. Use it when asked.", body="Run it twice.\n")
        self.assertEqual(["GATE audit-skill alpha"], self.gates(committed={**scenario, "skills/alpha/SKILL.md": body}))
        changed = skill_text("Alpha does another thing. Use it when asked.", body="Run it twice.\n")
        self.assertEqual(
            "GATE evaluate-skill alpha trigger", self.gates(uncommitted={"skills/alpha/SKILL.md": changed})[-1]
        )

    def test_a_changed_file_whose_stat_fails_fails_rather_than_reading_as_removed(self) -> None:
        changed = self.root / "skills" / "alpha" / "SKILL.md"
        write(self.root, {"skills/alpha/SKILL.md": skill_text("Alpha does another thing. Use it when asked.")})
        real_stat = Path.stat

        def denied(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
            if path == changed:
                raise PermissionError(13, "Permission denied", str(path))
            return real_stat(path, follow_symlinks=follow_symlinks)

        with mock.patch.object(Path, "stat", autospec=True, side_effect=denied):
            code, lines = run(["gates", "--base", "main"], self.root)
        self.assertEqual((1, f"FAILED [Errno 13] Permission denied: {str(changed)!r}"), (code, lines[-1]), lines)

    def test_an_unreadable_scenario_counts_as_a_review_scenario(self) -> None:
        scenario = {"tests/fixtures/skill-evals/alpha/broken/scenario.json": "{not json\n"}
        self.assertIn(
            "GATE evaluate-skill alpha if-prompt",
            self.gates(committed=scenario, uncommitted={"skills/alpha/scripts/alpha.py": "print('more')\n"}),
        )

    def test_a_scenario_no_reader_can_read_counts_as_a_review_scenario(self) -> None:
        folder = self.root / "tests" / "fixtures" / "skill-evals" / "alpha"
        (folder / "codec").mkdir(parents=True)
        (folder / "codec" / "scenario.json").write_bytes(b'{"mode": "\xff"}\n')
        (folder / "folder" / "scenario.json").mkdir(parents=True)
        for kept in ("codec", "folder"):
            with self.subTest(kept=kept):
                other = "folder" if kept == "codec" else "codec"
                shutil.move(folder / other, self.root / other)
                self.assertIn(
                    "GATE evaluate-skill alpha if-prompt",
                    self.gates(uncommitted={"skills/alpha/scripts/alpha.py": f"print({kept!r})\n"}),
                )
                shutil.move(self.root / other, folder / other)

    def test_a_user_only_skills_description_owes_no_trigger_run(self) -> None:
        text = "---\nname: zeta\ndescription: Zeta deploys.\ndisable-model-invocation: true\n---\n\n# Zeta\n"
        new = {"skills/zeta/SKILL.md": text, "deploy-meta/zeta.json": "{}\n"}
        self.assertEqual(
            [
                "REGENERATE python tools/skill_reference.py --write",
                "GATE audit-skill zeta",
                "GATE runtime-canary zeta",
            ],
            self.gates(uncommitted=new),
        )

    def test_a_grant_change_owes_the_canary(self) -> None:
        changed = skill_text("Alpha does a thing. Use it when asked.", grants='["Read", "Grep"]')
        self.assertIn("GATE runtime-canary alpha", self.gates(committed={"skills/alpha/SKILL.md": changed}))

    def test_a_new_path_to_the_skills_own_files_owes_the_canary_but_not_the_reference(self) -> None:
        body = 'Run `python -B "${CLAUDE_SKILL_DIR}/scripts/alpha.py"`.\n'
        changed = skill_text("Alpha does a thing. Use it when asked.", body=body)
        self.assertEqual(
            ["GATE audit-skill alpha", "GATE runtime-canary alpha"],
            self.gates(uncommitted={"skills/alpha/SKILL.md": changed}),
        )

    def test_metadata_owes_the_reference_and_the_canary_only_for_what_a_runtime_finds(self) -> None:
        tools = json.dumps({"tools": ["gh"], "agent_deps": []}) + "\n"
        self.assertEqual(
            ["REGENERATE python tools/skill_reference.py --write", "GATE audit-skill alpha"],
            self.gates(committed={"deploy-meta/alpha.json": tools}),
        )
        agents = json.dumps({"tools": ["gh"], "agent_deps": ["helper"]}) + "\n"
        self.assertIn("GATE runtime-canary alpha", self.gates(uncommitted={"deploy-meta/alpha.json": agents}))

    def test_a_flip_of_selectable_owes_the_canary_because_it_adds_or_removes_the_adapter(self) -> None:
        hidden = json.dumps({"tools": [], "agent_deps": [], "selectable": False}) + "\n"
        self.assertEqual(
            [
                "REGENERATE python tools/skill_reference.py --write",
                "GATE audit-skill alpha",
                "GATE runtime-canary alpha",
            ],
            self.gates(uncommitted={"deploy-meta/alpha.json": hidden}),
        )

    def test_metadata_that_cannot_be_read_owes_the_canary(self) -> None:
        self.assertIn("GATE runtime-canary alpha", self.gates(uncommitted={"deploy-meta/alpha.json": "{not json\n"}))

    def test_metadata_past_the_integer_digit_limit_reads_as_empty_and_owes_the_canary(self) -> None:
        digits = '{"tools": [' + "1" * 5000 + "]}\n"
        self.assertIn("GATE runtime-canary alpha", self.gates(uncommitted={"deploy-meta/alpha.json": digits}))

    def test_metadata_nested_past_the_recursion_limit_reads_as_empty_and_owes_the_canary(self) -> None:
        nested = '{"tools": ' + "[" * 100_000 + "]" * 100_000 + "}\n"
        self.assertIn("GATE runtime-canary alpha", self.gates(uncommitted={"deploy-meta/alpha.json": nested}))

    def test_metadata_that_is_not_utf8_reads_as_empty_and_owes_the_canary(self) -> None:
        (self.root / "deploy-meta" / "alpha.json").write_bytes(b'{"tools": ["\xff"]}\n')
        self.assertIn("GATE runtime-canary alpha", self.gates())

    def test_unchanged_metadata_that_is_not_utf8_reads_as_empty(self) -> None:
        (self.root / "deploy-meta" / "gamma.json").write_bytes(b'{"agent_deps": ["\xff"]}\n')
        git(self.root, "commit", "-q", "-am", "gamma's metadata in another codec")
        git(self.root, "branch", "-f", "main", "HEAD")
        self.assertEqual(
            ["GATE audit-skill alpha if-output"], self.gates(uncommitted={"skills/alpha/scripts/alpha.py": "1\n"})
        )

    def on_main(self, files: Mapping[str, str]) -> None:
        """The files committed as main's own, so the change the gates read starts from them."""
        write(self.root, files)
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "files on main")
        git(self.root, "branch", "-f", "main", "HEAD")

    def test_skill_deps_of_another_kind_owe_the_evaluation_their_reach_could_hold(self) -> None:
        pipeline = {"skills/ejryan89-code-review-core/scripts/review_pipeline.py": "print('more')\n"}
        for skill_deps in ('"ejryan89-code-review-core"', "[1]"):
            with self.subTest(skill_deps=skill_deps):
                git(self.root, "checkout", "-q", "--", ".")
                self.on_main({"deploy-meta/review-prs.json": '{"skill_deps": ' + skill_deps + "}\n"})
                self.assertEqual(
                    [
                        "REGENERATE python tools/runtime_prompts.py --write",
                        "GATE audit-skill ejryan89-code-review-core if-output",
                        "GATE evaluate-skill review-prs if-prompt",
                    ],
                    self.gates(uncommitted=pipeline),
                )

    def test_agent_deps_of_another_kind_owe_the_canary_when_an_agent_changes(self) -> None:
        self.on_main({"deploy-meta/gamma.json": '{"agent_deps": "helper"}\n'})
        self.assertEqual(
            ["GATE audit-skill gamma", "GATE runtime-canary gamma"],
            self.gates(uncommitted={"agents/helper.md": "---\nname: helper\n---\n\nHelp more.\n"}),
        )

    def test_unreadable_metadata_owes_nothing_while_no_skill_is_touched_and_no_agent_changes(self) -> None:
        self.on_main({"deploy-meta/gamma.json": '{"agent_deps": "helper"}\n'})
        self.assertEqual([], self.gates(uncommitted={"docs/guide.md": "# Guide, again\n"}))
        self.assertEqual(
            ["GATE audit-skill alpha if-output"], self.gates(uncommitted={"skills/alpha/scripts/alpha.py": "1\n"})
        )

    def test_a_dependencys_unreadable_metadata_owes_the_evaluation_its_reach_could_hold(self) -> None:
        self.on_main({"deploy-meta/ejryan89-code-review-core.json": '{"skill_deps": "ejryan89-skill-core"}\n'})
        self.assertEqual(
            ["GATE audit-skill alpha if-output", "GATE evaluate-skill review-prs if-prompt"],
            self.gates(uncommitted={"skills/alpha/scripts/alpha.py": "1\n"}),
        )

    def test_a_null_name_list_reads_as_none_as_the_deployer_reads_it(self) -> None:
        text = '{"skill_deps": null, "agent_deps": null}'
        self.assertEqual({"skill_deps": None, "agent_deps": None}, change_skill.metadata(text))
        self.assertEqual({"alpha"}, change_skill.reach("alpha", {"alpha": change_skill.metadata(text)}))

    def test_a_folder_in_place_of_metadata_reads_as_empty(self) -> None:
        (self.root / "deploy-meta" / "gamma.json").unlink()
        (self.root / "deploy-meta" / "gamma.json").mkdir()
        self.assertEqual(
            [
                "REGENERATE python tools/skill_reference.py --write",
                "GATE audit-skill gamma",
                "GATE runtime-canary gamma",
            ],
            self.gates(),
        )

    def test_a_folder_named_like_metadata_is_passed_over_as_the_deployer_passes_over_it(self) -> None:
        # skills/zeta has no metadata file: a folder in its place is no metadata the deployer reads, so it declares
        # no agent, and a changed agent owes zeta nothing.
        write(self.root, {"skills/zeta/SKILL.md": skill_text("Zeta. Use it when asked.")})
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "zeta without metadata")
        git(self.root, "branch", "-f", "main", "HEAD")
        (self.root / "deploy-meta" / "zeta.json").mkdir()
        self.assertNotIn("zeta", change_skill.head_metadata(self.root))
        self.assertEqual(
            ["GATE audit-skill gamma", "GATE runtime-canary gamma"],
            self.gates(uncommitted={"agents/helper.md": "---\nname: helper\n---\n\nHelp more.\n"}),
        )

    @pytest.mark.skipif(sys.platform == "win32", reason="Windows has no FIFO a folder can hold")
    def test_a_fifo_in_place_of_metadata_or_a_scenario_is_refused_before_anything_opens_it(self) -> None:
        for relative in ("deploy-meta/zeta.json", "tests/fixtures/skill-evals/alpha/review/scenario.json"):
            with self.subTest(path=relative):
                fifo = self.root / relative
                fifo.parent.mkdir(parents=True, exist_ok=True)
                os.mkfifo(fifo)  # type: ignore[attr-defined, unused-ignore]  # POSIX only: Windows has no os.mkfifo
                with released(fifo) as opened:
                    self.assertIsNone(change_skill.metadata_file(fifo))
                    if fifo.name == "zeta.json":
                        self.assertNotIn("zeta", change_skill.head_metadata(self.root))
                self.assertEqual([], opened)

    def test_a_repository_skills_frontmatter_owes_its_shim_and_never_the_canary(self) -> None:
        changed = skill_text("Beta does another thing. Use it when asked.")
        self.assertEqual(
            ["REGENERATE python tools/skill_shims.py --write", "GATE audit-skill beta"],
            self.gates(committed={".claude/skills/beta/SKILL.md": changed}),
        )

    def test_a_changed_agent_owes_the_canary_and_the_audit_of_each_skill_declaring_it(self) -> None:
        self.assertEqual(
            ["GATE audit-skill gamma", "GATE runtime-canary gamma"],
            self.gates(uncommitted={"agents/helper.md": "---\nname: helper\n---\n\nHelp more.\n"}),
        )

    def test_metadata_saved_with_a_byte_order_mark_is_read_as_utf8(self) -> None:
        text = json.dumps({"agent_deps": ["helper"], "note": "café"}, ensure_ascii=False) + "\n"
        (self.root / "deploy-meta" / "gamma.json").write_text(text, encoding="utf-8-sig")
        git(self.root, "commit", "-q", "-am", "gamma's metadata with a byte order mark")
        git(self.root, "branch", "-f", "main", "HEAD")
        self.assertEqual(
            ["GATE audit-skill gamma", "GATE runtime-canary gamma"],
            self.gates(uncommitted={"agents/helper.md": "---\nname: helper\n---\n\nHelp more.\n"}),
        )

    def test_a_runtime_prompt_source_owes_the_samples_and_the_evaluation_of_each_skill_reaching_it(self) -> None:
        self.assertEqual(
            [
                "REGENERATE python tools/runtime_prompts.py --write",
                "GATE audit-skill ejryan89-code-review-core if-output",
                "GATE evaluate-skill review-prs if-prompt",
            ],
            self.gates(
                uncommitted={"skills/ejryan89-code-review-core/scripts/review_prompt.py": "PROMPT = 'review'\n"}
            ),
        )

    def test_a_tool_the_samples_render_through_owes_them_and_no_skill_gate(self) -> None:
        self.assertEqual(
            ["REGENERATE python tools/runtime_prompts.py --write"],
            self.gates(uncommitted={"tools/runtime_prompts.py": "pass\n"}),
        )

    def test_a_change_to_audit_skills_rules_or_their_copy_owes_the_copy_written_again(self) -> None:
        self.assertEqual(
            ["REGENERATE python tools/audit_rules.py --write"],
            self.gates(uncommitted={"skills/audit-skill/references/judgment.md": "# Judgment\n\nMore.\n"}),
        )
        copy = "skills/ejryan89-code-review-core/references/skill-audit/delegation-and-model.md"
        self.assertIn("REGENERATE python tools/audit_rules.py --write", self.gates(uncommitted={copy: "Edited.\n"}))

    def test_a_change_to_a_recorded_reader_or_its_forms_owes_the_records_written_again(self) -> None:
        for path in (
            "skills/ejryan89-skill-core/scripts/frontmatter.py",
            "tests/fixtures/reader-outputs/forms/frontmatter.parse.json",
            "tools/reader_outputs.py",
        ):
            with self.subTest(path=path):
                self.assertEqual(
                    ["REGENERATE python tools/reader_outputs.py --write"], self.gates(uncommitted={path: "x = 1\n"})
                )
                (self.root / path).unlink()
        self.assertEqual([], self.gates(uncommitted={"skills/ejryan89-skill-core/scripts/console.py": "x = 1\n"}))

    def test_a_review_repository_scenario_or_its_reviewer_owes_the_samples(self) -> None:
        scenario = "tests/fixtures/skill-evals/review-repository/open-spelling/pull.json"
        self.assertEqual(
            ["REGENERATE python tools/runtime_prompts.py --write"], self.gates(uncommitted={scenario: "{}\n"})
        )
        reviewer = ".claude/skills/review-repository/references/specialists.json"
        self.assertIn("REGENERATE python tools/runtime_prompts.py --write", self.gates(uncommitted={reviewer: "{}\n"}))

    def test_a_new_skill_owes_the_reference_the_audit_and_the_canary(self) -> None:
        new = {"skills/delta/SKILL.md": skill_text("Delta. Use it when asked."), "deploy-meta/delta.json": "{}\n"}
        self.assertEqual(
            [
                "REGENERATE python tools/skill_reference.py --write",
                "GATE audit-skill delta",
                "GATE runtime-canary delta",
                "GATE evaluate-skill delta trigger",
            ],
            self.gates(uncommitted=new),
        )

    def test_a_removed_skill_owes_the_reference_and_no_gate(self) -> None:
        git(self.root, "rm", "-q", "-r", "skills/alpha", "deploy-meta/alpha.json")
        self.assertEqual(["REGENERATE python tools/skill_reference.py --write"], self.gates())

    def test_a_shared_asset_or_another_file_owes_nothing(self) -> None:
        changed = {"skills/runtime-compatibility.md": "Changed.\n", "docs/guide.md": "# Guide\n\nMore.\n"}
        self.assertEqual([], self.gates(committed=changed))

    def test_a_base_git_cannot_find_is_a_failed_line(self) -> None:
        code, lines = run(["gates", "--base", "no-such-branch"], self.root)
        self.assertEqual(1, code)
        self.assertTrue(lines[-1].startswith("FAILED "), lines)

    def test_a_base_that_reads_as_an_option_is_a_usage_error(self) -> None:
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as raised:
            change_skill.main(["gates", "--base=--output=x"], root=self.root)
        self.assertEqual(2, raised.exception.code)
        self.assertIn("is not a ref", stderr.getvalue())

    # The gates list the scenario and metadata folders through file_presence.matching, so a folder they cannot list
    # fails the command rather than reading as one with no scenario or no metadata.

    def test_a_skills_scenario_folder_is_kept_and_a_stray_file_beside_it_is_passed_over(self) -> None:
        scenario = {
            "tests/fixtures/skill-evals/alpha/review/scenario.json": "{}\n",
            "tests/fixtures/skill-evals/notes.txt": "not a skill\n",
        }
        lines = self.gates(committed=scenario, uncommitted={"skills/alpha/scripts/alpha.py": "print('more')\n"})
        self.assertIn("GATE evaluate-skill alpha if-prompt", lines)
        self.assertEqual([], [line for line in lines if "notes" in line])

    def test_a_scenarios_folder_it_cannot_list_fails_the_gates(self) -> None:
        write(self.root, {"skills/alpha/scripts/alpha.py": "print('more')\n"})
        scenarios = self.root / "tests" / "fixtures" / "skill-evals"
        with unlistable(scenarios):
            code, lines = run(["gates", "--base", "main"], self.root)
        self.assertEqual((1, f"FAILED [Errno 13] Permission denied: {str(scenarios)!r}"), (code, lines[-1]), lines)

    def test_head_metadata_reads_each_skill_in_name_order_and_refuses_a_folder_it_cannot_list(self) -> None:
        write(self.root, {"deploy-meta/zeta.json": "{}\n", "deploy-meta/beta.json": "{}\n"})
        names = list(change_skill.head_metadata(self.root))
        self.assertEqual(sorted(names), names)
        self.assertLess(names.index("beta"), names.index("zeta"))
        metadata = self.root / "deploy-meta"
        with unlistable(metadata), self.assertRaises(PermissionError) as raised:
            change_skill.head_metadata(self.root)
        self.assertEqual(str(metadata), raised.exception.filename)

    def test_reviews_refuses_a_skills_scenario_folder_it_cannot_list(self) -> None:
        folder = self.root / "tests" / "fixtures" / "skill-evals" / "alpha"
        write(self.root, {"tests/fixtures/skill-evals/alpha/review/scenario.json": "{}\n"})
        self.assertTrue(change_skill.reviews(self.root, "alpha"))
        with unlistable(folder), self.assertRaises(PermissionError) as raised:
            change_skill.reviews(self.root, "alpha")
        self.assertEqual(str(folder), raised.exception.filename)


def tools_reached(tool: Path) -> set[str]:
    """The modules of `tools/` that `tool` imports, read through `ast`, and each of those imports in turn."""
    reached: set[str] = set()
    pending = [tool]
    while pending:
        for node in ast.walk(ast.parse(pending.pop().read_text(encoding="utf-8"))):
            if not isinstance(node, ast.ImportFrom) or node.module is None:
                continue
            if node.module == "tools":
                names = [alias.name for alias in node.names]
            elif node.module.startswith("tools."):
                names = [node.module.removeprefix("tools.")]
            else:
                continue
            for name in names:
                if name not in reached and (tool.parent / f"{name}.py").is_file():
                    reached.add(name)
                    pending.append(tool.parent / f"{name}.py")
    return reached


class RuntimePromptSourceTests(unittest.TestCase):
    def test_the_sources_are_the_skills_and_fixtures_the_sample_tool_renders_from(self) -> None:
        tool = REPOSITORY / "tools" / "runtime_prompts.py"
        tree = ast.parse(tool.read_text(encoding="utf-8"))
        siblings = {
            node.args[0].value
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "sibling_scripts"
            and isinstance(node.args[0], ast.Constant)
        }
        self.assertEqual({"ejryan89-code-review-core", "review-document", "review-insights"}, siblings)
        skills = {
            source.split("/")[1] for source in change_skill.RUNTIME_PROMPT_SOURCES if source.startswith("skills/")
        }
        self.assertEqual(siblings, skills)
        source = tool.read_text(encoding="utf-8")
        self.assertIn('"tests" / "fixtures" / "skill-evals" / "review-prs"', source)
        self.assertIn("tests/fixtures/skill-evals/review-prs/", change_skill.RUNTIME_PROMPT_SOURCES)
        reached = tools_reached(tool)
        self.assertIn("skill_evals_runs", reached)
        for module in sorted(name for name in reached if name.startswith("skill_evals")):
            with self.subTest(module=module):
                self.assertIn(f"tools/{module}.py", change_skill.RUNTIME_PROMPT_SOURCES)

    def test_the_sources_hold_each_repository_skill_the_tool_renders_and_the_reviewers_scenarios(self) -> None:
        # A repository skill's sample is rendered from its own files in this checkout, so each one's folder is a
        # source; a repository reviewer's is rendered from its scenarios too, so only the reviewer's are a source.
        repository_skills = {
            name for name in runtime_prompts.RENDERERS if (REPOSITORY / ".claude" / "skills" / name).is_dir()
        }
        self.assertEqual({"audit-repository", "review-repository"}, repository_skills)
        for name in sorted(repository_skills):
            with self.subTest(skill=name):
                self.assertIn(f".claude/skills/{name}/", change_skill.RUNTIME_PROMPT_SOURCES)
        self.assertEqual(
            REPOSITORY / "tests" / "fixtures" / "skill-evals" / "review-repository", runtime_prompts.REVIEWER_SCENARIOS
        )
        scenarios = {
            source.split("/")[3]
            for source in change_skill.RUNTIME_PROMPT_SOURCES
            if source.startswith("tests/fixtures/skill-evals/") and source.split("/")[3] in repository_skills
        }
        self.assertEqual({"review-repository"}, scenarios)


class RegenerationCatalogueTests(unittest.TestCase):
    def test_every_regeneration_the_instructions_and_the_contract_name_is_one_the_gates_can_owe(self) -> None:
        named = {
            command
            for document in ("CLAUDE.md", "docs/adding-a-skill.md")
            for command in re.findall(r"python tools/\w+\.py --write", (REPOSITORY / document).read_text("utf-8"))
        }
        self.assertLessEqual(
            {
                "python tools/skill_reference.py --write",
                "python tools/skill_shims.py --write",
                "python tools/runtime_prompts.py --write",
                "python tools/audit_rules.py --write",
                "python tools/reader_outputs.py --write",
            },
            named,
        )
        self.assertEqual(set(), named - set(change_skill.REGENERATIONS))

    def test_the_audit_rule_sources_are_the_files_the_copy_tool_reads_and_writes(self) -> None:
        self.assertEqual(
            {*audit_rules.COPIES, *audit_rules.COPIES.values(), "tools/audit_rules.py"},
            set(change_skill.AUDIT_RULE_SOURCES),
        )

    def test_the_reader_output_sources_are_each_recorded_readers_and_the_records_folder(self) -> None:
        self.assertEqual(
            {
                *(source for entry in reader_outputs.RECORDED for source in entry.sources),
                f"{reader_outputs.RECORDS.as_posix()}/",
                "tools/reader_outputs.py",
            },
            set(change_skill.READER_OUTPUT_SOURCES),
        )


# How often `released` opens the FIFO's writing end, which ends a read blocked opening it.
RELEASE_INTERVAL = 0.2


@contextlib.contextmanager
def released(fifo: Path) -> Iterator[list[Path]]:
    """While the block runs, open and close the FIFO's writing end every RELEASE_INTERVAL seconds, so a reader that
    opens it gets its end of file rather than blocking: code that opens it fails the test's assertions, never hangs it.
    A nonblocking open of the writing end succeeds only while a reader holds the FIFO open, so the list it gives names
    the FIFO once the block's code opened it, and stays empty while it never did."""
    done = threading.Event()
    opened: list[Path] = []

    def release() -> None:
        while not done.wait(RELEASE_INTERVAL):
            with contextlib.suppress(OSError):
                os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))  # type: ignore[attr-defined, unused-ignore]  # POSIX only
                opened.append(fifo)

    releaser = threading.Thread(target=release, daemon=True)
    releaser.start()
    try:
        yield opened
    finally:
        done.set()
        releaser.join()


@pytest.mark.parametrize(
    "title", ["Files", "Description", "Granting tools", "Paths to a skill's own files", "Validation"]
)
def test_every_section_the_skill_quotes_from_the_contract_is_one_heading_there(title: str) -> None:
    contract = (REPOSITORY / "docs" / "adding-a-skill.md").read_text(encoding="utf-8").splitlines()
    heading, body = change_skill.section(contract, title)
    assert title == heading.text
    assert any(line.strip() for line in body)


# Each document's "Step" section as GitHub renders it: a heading inside a list item, a code block, or a blockquote is
# part of what holds it, so the section runs past it to the next heading at the document's top level.
STEP_SECTIONS = {
    "a heading indented under a bullet item": (
        "## Step\n\n- An item:\n\n  ## Inside the item\n\n  More of the item.\n\n## Next\n",
        ["", "- An item:", "", "  ## Inside the item", "", "  More of the item."],
    ),
    "a heading right below a bullet item's text": (
        "## Step\n\n- An item\n  ## Inside the item\n\n## Next\n",
        ["", "- An item", "  ## Inside the item"],
    ),
    "a heading indented under an ordered item": (
        "## Step\n\n1. An item\n\n   ## Inside the item\n\n   More.\n\n## Next\n",
        ["", "1. An item", "", "   ## Inside the item", "", "   More."],
    ),
    "a heading indented less than an ordered item's content": (
        "## Step\n\n1. An item\n\n  ## Next\n",
        ["", "1. An item"],
    ),
    "a heading after a blank line that ends the list": (
        "## Step\n\n- An item\n\n## Next\n",
        ["", "- An item"],
    ),
    "a heading that interrupts an item's paragraph": (
        "## Step\n\n- An item\n## Next\n",
        ["", "- An item"],
    ),
    "a heading in the item after a lazy continuation": (
        "## Step\n\n- An item\nlazy line\n  ## Inside the item\n\n## Next\n",
        ["", "- An item", "lazy line", "  ## Inside the item"],
    ),
    "headings in nested items": (
        "## Step\n\n- outer\n  - inner\n    - deeper\n\n      ## In deeper\n\n  ## In outer\n\n## Next\n",
        ["", "- outer", "  - inner", "    - deeper", "", "      ## In deeper", "", "  ## In outer"],
    ),
    "a heading in a fence inside an item": (
        "## Step\n\n- An item\n\n  ```markdown\n  ## Fenced\n  ```\n\n## Next\n",
        ["", "- An item", "", "  ```markdown", "  ## Fenced", "  ```"],
    ),
    "a heading after the fence that opens an item": (
        "## Step\n\n- ```text\n  x\n  ```\n  ## Inside the item\n\n## Next\n",
        ["", "- ```text", "  x", "  ```", "  ## Inside the item"],
    ),
    "a heading indented four columns outside any list": (
        "## Step\n\n    ## Indented code\n\n## Next\n",
        ["", "    ## Indented code"],
    ),
    "a heading in a blockquote": (
        "## Step\n\n> ## Quoted\n\n## Next\n",
        ["", "> ## Quoted"],
    ),
    "a heading right after a quoted paragraph": (
        "## Step\n\n> A quoted note\n## Next\n",
        ["", "> A quoted note"],
    ),
    "a heading-shaped line indented past a paragraph": (
        "## Step\n\nText\n    # Not a heading\n   # Next\n",
        ["", "Text", "    # Not a heading"],
    ),
}


@pytest.mark.parametrize(("document", "body"), STEP_SECTIONS.values(), ids=STEP_SECTIONS.keys())
def test_a_section_runs_to_the_next_heading_github_renders_at_the_top_level(document: str, body: list[str]) -> None:
    heading, found = change_skill.section(document.split("\n"), "Step")
    assert (heading.index, found) == (0, body)
    assert "Inside the item" not in [each.text for each in change_skill.headings(document.split("\n"))]


@contextlib.contextmanager
def unlistable(folder: Path) -> Iterator[None]:
    """`folder` as one whose listing is refused: os.scandir and os.listdir raise PermissionError naming it, so
    Path.iterdir raises on every supported Python, while Path.glob and Path.rglob match nothing in it. Its stat, and
    every other folder, are read as they are."""

    def refusing(real: Callable[..., Any]) -> Callable[..., Any]:
        def call(path: Any = ".", *rest: Any, **options: Any) -> Any:
            if isinstance(path, (str, os.PathLike)) and Path(path) == folder:
                raise PermissionError(13, "Permission denied", str(path))
            return real(path, *rest, **options)

        return call

    with contextlib.ExitStack() as stack:
        for name in ("scandir", "listdir"):
            stack.enter_context(mock.patch.object(os, name, refusing(getattr(os, name))))
        yield


# The characters str.splitlines breaks a line at and text_lines, as YAML 1.2 and CommonMark, does not.
TEXT_SEPARATORS = ("\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029")
# The characters of them YAML forbids in a stream, which the frontmatter reader refuses.
YAML_FORBIDDEN = ("\x0b", "\x0c", "\x1c", "\x1d", "\x1e")


@pytest.mark.parametrize("separator", TEXT_SEPARATORS)
def test_a_section_runs_on_past_a_separator_commonmark_does_not_break_at(separator: str, tmp_path: Path) -> None:
    write(tmp_path, {"docs/adding-a-skill.md": f"## Files\n\nFirst{separator}## Validation\n"})
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        assert change_skill.main(["section", "Files"], root=tmp_path) == 0
    # The separator prints as a space, so the line it holds stays one line of the section, as the range says.
    assert output.getvalue() == 'SECTION "docs/adding-a-skill.md" 1-3 ## Files\n\nFirst ## Validation\n'


@pytest.mark.parametrize("separator", TEXT_SEPARATORS)
def test_frontmatter_lines_break_only_where_yaml_breaks_one(separator: str) -> None:
    text = f"---\nname: a{separator}description: b\n---\nBody.\n"
    assert change_skill.frontmatter_block(text) == [f"name: a{separator}description: b"]
    # The --- after the separator is text, so the frontmatter is not closed and every line is its block.
    assert change_skill.frontmatter_block(f"---\nname: a{separator}---\n") == ["---", f"name: a{separator}---"]
    expected = change_skill.UNREADABLE if separator in YAML_FORBIDDEN else None
    assert change_skill.frontmatter_value(text, "description") is expected


def test_a_frontmatter_line_a_lone_cr_ends_is_unreadable_to_every_frontmatter_reader() -> None:
    # Codex finds no frontmatter in such a file, so it is read as one that cannot be read: its whole text is its block,
    # each value is UNREADABLE, and only the user starting it is never claimed.
    text = "---\nname: a\rdescription: b\ndisable-model-invocation: true\n---\nBody.\n"
    assert change_skill.frontmatter_block(text) == [
        "---",
        "name: a",
        "description: b",
        "disable-model-invocation: true",
        "---",
        "Body.",
    ]
    assert change_skill.frontmatter_value(text, "description") is change_skill.UNREADABLE
    assert change_skill.user_only(text) is False
