"""Fixture tests for tests/validation/skill_layout.py.

Each policy fails on a violating input and passes on a conforming one.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import file_presence
import runtime_support
import skill_layout
from skill_layout import (
    MAXIMUM_INLINE_EXECUTABLE_LINES,
    METADATA_DOC,
    REPOSITORY_SKILL_SHIMS,
    ExecutableFence,
    capability_guide_problems,
    deploy_variable_problems,
    embedded_program_problems,
    find_executable_fences,
    fixture_source_problems,
    marketplace_problems,
    metadata_format_problems,
    output_placeholder_problems,
    outside_write_problems,
    own_needs,
    plugin_tree_problems,
    repository_skill_name_problems,
    runtime_page_problems,
    runtime_statement_source_problems,
    runtime_support_problems,
    script_dependency_problems,
    script_language_problems,
    script_layout_problems,
    shared_guidance_problems,
    sibling_path_problems,
    skill_file_spelling_problems,
    skill_path_problems,
    skill_tree_problems,
    trigger_scenario_problems,
    unlinked_runtime_pages,
    unsupported_script_problems,
)
from skill_scripts import WORKING_FILES_DOC, skill_command_problems
from validation_support import REPOSITORY_SKILLS, SKILL_GUIDE, write_fixture_tree

from deployer import platform_support, verify

# The AppleDouble header macOS opens each `._<name>` sidecar with on a FAT, exFAT, or SMB volume, written out
# independently of apple_double.HEADER, and a sidecar's first bytes, planted so a test holds on every platform.
APPLE_DOUBLE_HEADER = b"\x00\x05\x16\x07\x00\x02\x00\x00"
SIDECAR_BYTES = APPLE_DOUBLE_HEADER + b"Mac OS X        \x00\x02"


class SkillTreeFixtures(unittest.TestCase):
    def test_an_executable_outside_a_skills_scripts_fails_in_every_kind_of_skill(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/alpha/SKILL.md": "",
                    "skills/alpha/scripts/run.py": "",
                    "skills/alpha/scripts/nested/run.sh": "",
                    "skills/alpha/scripts/nested/data.json": "",
                    # Python's compiled modules, which no commit holds.
                    "skills/alpha/scripts/__pycache__/run.cpython-311.pyc": "",
                    "skills/alpha/tool.py": "",
                    "skills/alpha/references/notes.md": "",
                    "skills/beta/SKILL.md": "",
                    "skills/beta/helper.ps1": "",
                    ".claude/skills/local/SKILL.md": "",
                    ".claude/skills/local/run.sh": "",
                    ".claude/skills/local/scripts/run.sh": "",
                },
            )
            below = "is in a folder below its skill's scripts/, which the script policies do not read; move it to"
            self.assertEqual(
                [
                    f"skills/alpha/scripts/nested/data.json {below} skills/alpha/scripts/",
                    f"skills/alpha/scripts/nested/run.sh {below} skills/alpha/scripts/",
                    "skills/alpha/tool.py is an executable file outside its skill's scripts/; move it to "
                    "skills/alpha/scripts/",
                    "skills/beta/helper.ps1 is an executable file outside its skill's scripts/; move it to "
                    "skills/beta/scripts/",
                    ".claude/skills/local/run.sh is an executable file outside its skill's scripts/; move it to "
                    ".claude/skills/local/scripts/",
                ],
                script_layout_problems(root),
            )

    def test_every_directory_under_skills_is_a_skill_or_a_shared_asset(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "source.json": json.dumps({"shared_assets": {"shared.md": "owner", "templates": "owner"}}),
                    "skills/alpha/SKILL.md": "",
                    "skills/alpha/scripts/run.py": "",
                    "skills/shared.md": "",
                    # A shared asset source.json declares may be a directory.
                    "skills/templates/one/page.md": "",
                    # A category of skills is no longer a layout the deployer reads.
                    "skills/group/inner/SKILL.md": "",
                    "skills/nested/SKILL.md": "",
                    "skills/nested/child/SKILL.md": "",
                    "skills/empty/notes.md": "",
                },
            )
            self.assertEqual(
                [
                    "skills/empty holds no SKILL.md and source.json declares no such shared asset",
                    "skills/group holds no SKILL.md and source.json declares no such shared asset",
                    "skills/group/inner/SKILL.md is deeper than skills/<name>",
                    "skills/nested/child/SKILL.md is deeper than skills/<name>",
                ],
                skill_tree_problems(root),
            )

    def test_a_skill_md_of_another_kind_is_named_so_never_as_a_folder_holding_none(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, {"skills/alpha/SKILL.md": "", "skills/folded/SKILL.md/notes.md": ""})
            reason = file_presence.refusal_reason(root / "skills" / "folded" / "SKILL.md")
            self.assertEqual("is not a file", reason)
            self.assertEqual([f"skills/folded/SKILL.md {reason}"], skill_tree_problems(root))

    def test_a_flat_skills_directory_has_no_tree_problems(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root, {"skills/alpha/SKILL.md": "", "skills/beta/scripts/run.py": "", "skills/beta/SKILL.md": ""}
            )
            self.assertEqual([], skill_tree_problems(root))

    def test_a_skill_file_spelled_in_another_case_is_refused_in_every_skill_tree(self) -> None:
        # A runtime opens it as SKILL.md only where its folder folds case, and validation, the plugin build, and the
        # shims find a skill by SKILL.md exactly, so each tree holds that one spelling on every platform.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/good/SKILL.md": "",
                    "skills/lower/skill.md": "",
                    f"{REPOSITORY_SKILLS}/good/SKILL.md": "",
                    f"{REPOSITORY_SKILLS}/mixed/Skill.MD": "",
                    f"{REPOSITORY_SKILL_SHIMS}/good/SKILL.md": "",
                    f"{REPOSITORY_SKILL_SHIMS}/lower/skill.md": "",
                    "skills/good/notes/skill.md": "",
                },
            )
            self.assertEqual(
                [
                    "skills/lower/skill.md is spelled in another case than SKILL.md; rename it SKILL.md",
                    f"{REPOSITORY_SKILLS}/mixed/Skill.MD is spelled in another case than SKILL.md; rename it SKILL.md",
                    f"{REPOSITORY_SKILL_SHIMS}/lower/skill.md is spelled in another case than SKILL.md; rename it "
                    "SKILL.md",
                ],
                skill_file_spelling_problems(root),
            )

    def test_a_skill_tree_that_is_absent_holds_no_misspelled_skill_file(self) -> None:
        # A tree that does not exist holds no file to refuse, so the policy passes with any of them missing, but not
        # with all, since it then judged nothing.
        unread = ["no skill's main file was read, so the skill file spelling policy could not judge anything"]
        for tree, problems in ((None, unread), ("skills", []), (REPOSITORY_SKILLS, []), (REPOSITORY_SKILL_SHIMS, [])):
            with self.subTest(tree=tree), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                write_fixture_tree(root, {} if tree is None else {f"{tree}/alpha/SKILL.md": ""})
                self.assertEqual(problems, skill_file_spelling_problems(root))

    def test_a_repository_skill_or_shim_must_be_named_as_a_skill_and_as_its_folder(self) -> None:
        def skill(name: str) -> str:
            return f"---\nname: {name}\ndescription: Does a thing. Use it when asked.\n---\n"

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    f"{REPOSITORY_SKILLS}/good-skill/SKILL.md": skill("good-skill"),
                    f"{REPOSITORY_SKILL_SHIMS}/good-skill/SKILL.md": skill("good-skill"),
                    f"{REPOSITORY_SKILLS}/Claude_Tool/SKILL.md": skill("some-other-name"),
                    f"{REPOSITORY_SKILL_SHIMS}/Claude_Tool/SKILL.md": skill("some-other-name"),
                    f"{REPOSITORY_SKILLS}/claude-helper/SKILL.md": skill("claude-helper"),
                    f"{REPOSITORY_SKILLS}/-dash/SKILL.md": skill("-dash"),
                    f"{REPOSITORY_SKILLS}/renamed/SKILL.md": skill("old-name"),
                    f"{REPOSITORY_SKILLS}/repo--cleanup/SKILL.md": skill("repo--cleanup"),
                    f"{REPOSITORY_SKILL_SHIMS}/nameless/SKILL.md": "---\ndescription: Does a thing.\n---\n",
                    f"{REPOSITORY_SKILLS}/unreadable/SKILL.md": "---\nname: [unreadable, list]\n---\n",
                },
            )
            problems = repository_skill_name_problems(root)
            invalid = (
                "is not a skill name: at most 64 lowercase letters, digits, and hyphens, no leading, trailing, or "
                "consecutive hyphens"
            )
            expected = [
                f"{REPOSITORY_SKILLS}/-dash/SKILL.md: '-dash' {invalid}",
                (f"{REPOSITORY_SKILLS}/Claude_Tool/SKILL.md: 'Claude_Tool' {invalid}"),
                (f"{REPOSITORY_SKILLS}/Claude_Tool/SKILL.md declares name 'some-other-name', not its folder's name"),
                f"{REPOSITORY_SKILLS}/claude-helper/SKILL.md: 'claude-helper' contains the reserved word 'claude'",
                f"{REPOSITORY_SKILLS}/renamed/SKILL.md declares name 'old-name', not its folder's name 'renamed'",
                f"{REPOSITORY_SKILLS}/repo--cleanup/SKILL.md: 'repo--cleanup' {invalid}",
                f"{REPOSITORY_SKILLS}/unreadable/SKILL.md: its frontmatter cannot be read: ",
                f"{REPOSITORY_SKILL_SHIMS}/Claude_Tool/SKILL.md: 'Claude_Tool' {invalid}",
                f"{REPOSITORY_SKILL_SHIMS}/Claude_Tool/SKILL.md declares name 'some-other-name', not its folder's name",
                f"{REPOSITORY_SKILL_SHIMS}/nameless/SKILL.md declares no name, not its folder's name 'nameless'",
            ]
            self.assertEqual(len(expected), len(problems), problems)
            for want, found in zip(expected, problems, strict=True):
                self.assertTrue(found.startswith(want), (want, found))
            self.assertFalse([problem for problem in problems if "good-skill" in problem], problems)


class SkillLayoutFixtures(unittest.TestCase):
    def test_shared_guidance_policy_finds_a_skill_naming_a_shared_markdown_asset(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = {"shared_assets": {"runtime-compatibility.md": "owner", "helper.json": "dependency"}}
            files = {
                "source.json": json.dumps(source),
                "skills/alpha/SKILL.md": "Read runtime-compatibility.md before you start.\n",
                "skills/beta/SKILL.md": "First read ../runtime-compatibility.md.\n",
                # Only Markdown guidance is the adapter's to point to.
                "skills/gamma/SKILL.md": "Load helper.json for the table.\n",
                "skills/delta/SKILL.md": "Nothing shared here.\n",
            }
            write_fixture_tree(root, files)
            self.assertEqual(
                [
                    "skills/alpha/SKILL.md points to runtime-compatibility.md; the runtime adapter does that",
                    "skills/beta/SKILL.md points to runtime-compatibility.md; the runtime adapter does that",
                ],
                shared_guidance_problems(root),
            )

    def test_embedded_script_policy_recognizes_long_executable_fences(self) -> None:
        short_example = ["```bash", "echo one", "echo two", "```"]
        embedded_program = ["```python", *[f"line_{n}()" for n in range(6)], "```"]
        self.assertEqual(2, find_executable_fences(short_example)[0].body_line_count)
        self.assertGreater(
            find_executable_fences(embedded_program)[0].body_line_count,
            MAXIMUM_INLINE_EXECUTABLE_LINES,
        )
        self.assertEqual([], find_executable_fences(["```text", *["x"] * 9, "```"]))
        # A fence left open runs to the end of the file, as the renderer reads it; unclosed_fence_problems reports it.
        self.assertEqual([ExecutableFence(1, "sh", 2)], find_executable_fences(["```sh", "echo open", "echo more"]))
        # The detector the renderer uses: a tilde fence counts, and a longer opener holds a three-backtick line.
        tilde_program = ["~~~bash", *[f"echo {n}" for n in range(6)], "~~~"]
        self.assertEqual([ExecutableFence(1, "bash", 6)], find_executable_fences(tilde_program))
        nested = ["````markdown", "```bash", *[f"echo {n}" for n in range(6)], "```", "````"]
        self.assertEqual([], find_executable_fences(nested), "a Markdown example is not an executable fence")

    def test_fence_length_policy_holds_repository_skills(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            program = "```bash\n" + "".join(f"echo {n}\n" for n in range(6)) + "```\n"
            example = "```powershell\n" + "".join(f"echo {n}\n" for n in range(5)) + "```\n"
            write_fixture_tree(
                root,
                {".claude/skills/alpha/SKILL.md": example + program, "skills/beta/SKILL.md": program},
            )
            self.assertEqual(
                [
                    ".claude/skills/alpha/SKILL.md:8 contains a bash fence with 6 lines. Markdown may contain only "
                    "short command examples of at most 5 lines; move executable logic to the skill's scripts/ "
                    "directory."
                ],
                embedded_program_problems(root, REPOSITORY_SKILLS),
            )

    def test_every_label_a_program_or_command_fence_may_carry_is_held_to_the_rules(self) -> None:
        def fence(label: str, line: str, count: int = 12) -> str:
            return f"```{label}\n" + "".join(f"{line} {n}\n" for n in range(count)) + "```\n\n"

        labels = ("py", "python3", "zsh", "ksh", "cmd", "bat", "node", "mjs", "console", "python")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            text = "".join(fence(label, "run") for label in labels) + fence("text", "plain")
            write_fixture_tree(root, {"skills/demo/SKILL.md": text})
            reported = [
                problem.split(" contains a ", 1)[1].split(" fence", 1)[0] for problem in embedded_program_problems(root)
            ]
            self.assertEqual(list(labels), reported)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(root, {"skills/demo/SKILL.md": "```py\nos.system('tool --output \"<file>\"')\n```\n"})
            write_fixture_tree(root, {"skills/demo/notes.md": '```text\ntool --output "<file>"\n```\n'})
            self.assertEqual(
                [
                    "skills/demo/SKILL.md:2 leaves --output to the agent; let the script choose and print the path; "
                    f"see {WORKING_FILES_DOC}"
                ],
                output_placeholder_problems(root),
            )

    def test_output_placeholder_policy_holds_repository_skills(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            fence = '```bash\npython -B tools/a.py "<skill>"\npython -B tools/a.py --output "<file>"\n```\n'
            write_fixture_tree(root, {".claude/skills/alpha/SKILL.md": fence})
            self.assertEqual(
                [
                    ".claude/skills/alpha/SKILL.md:3 leaves --output to the agent; let the script choose and print "
                    f"the path; see {WORKING_FILES_DOC}"
                ],
                output_placeholder_problems(root, REPOSITORY_SKILLS),
            )

    def test_fixture_source_policy_detects_each_problem(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)

            def write(relative_path: str, text: str) -> None:
                (root / relative_path).parent.mkdir(parents=True, exist_ok=True)
                (root / relative_path).write_text(text, encoding="utf-8")

            write("source.json", json.dumps({"id": "owner/shipped", "bundles": {"suite": {"members": ["alpha"]}}}))
            write("deploy-meta/alpha.json", "{}")
            write("skills/alpha/SKILL.md", "# alpha\n")
            write("skills/alpha/notes.md", "See tests/fixtures/probe for a sample.\n")
            write("tests/fixtures/same/source.json", json.dumps({"id": "owner/shipped"}))
            write("tests/fixtures/clash/source.json", json.dumps({"id": "test/clash"}))
            write("tests/fixtures/clash/deploy-meta/alpha.json", "{}")
            write("tests/fixtures/clash/deploy-meta/suite.json", "{}")
            write("tests/fixtures/clash/skills/alpha/SKILL.md", "# alpha\n")
            write("tests/fixtures/clash/skills/suite/SKILL.md", "```bash\npython -B scripts/run.py\n```\n")
            self.assertEqual(
                [
                    "tests/fixtures/clash skill alpha shares its name with a shipped skill or bundle",
                    "tests/fixtures/clash skill suite shares its name with a shipped skill or bundle",
                    "tests/fixtures/clash: skills/suite/SKILL.md:2 runs a script by a bare relative path; see "
                    '"Paths to a skill\'s own files" in docs/adding-a-skill.md',
                    "tests/fixtures/same/source.json reuses the shipped source ID",
                    "tests/fixtures/same: no skill or agent document was read, so the skill path policy could not "
                    "judge anything",
                    "skills/alpha/notes.md names tests/fixtures, which never ships",
                ],
                fixture_source_problems(root),
            )

    def test_fixture_source_policy_names_bundles_of_another_kind_and_reads_null_bundles_as_none(self) -> None:
        for bundles, problems in (
            ([], ["source.json bundles is not a JSON object, which the deployer refuses"]),
            ("suite", ["source.json bundles is not a JSON object, which the deployer refuses"]),
            (None, []),
        ):
            with self.subTest(bundles=bundles), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                write_fixture_tree(
                    root,
                    {
                        "source.json": json.dumps({"id": "owner/shipped", "bundles": bundles}),
                        "deploy-meta/alpha.json": "{}",
                        "skills/alpha/SKILL.md": "# alpha\n",
                    },
                )
                self.assertEqual(problems, fixture_source_problems(root))

    def test_fixture_source_policy_refuses_a_source_it_cannot_read_by_name(self) -> None:
        for text, problem in (
            ("[]", "is not a JSON object"),
            ('"owner/shipped"', "is not a JSON object"),
            ("{not json", "cannot be read: Expecting property name enclosed in double quotes"),
            # The interpreter words the depth error by its version, as a recursion limit or a stack overflow.
            ("[" * 100_000 + "]" * 100_000, "cannot be read: "),
        ):
            with self.subTest(text=text[:20]), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                write_fixture_tree(
                    root,
                    {
                        "source.json": json.dumps({"id": "owner/shipped"}),
                        "deploy-meta/alpha.json": "{}",
                        "skills/alpha/SKILL.md": "# alpha\n",
                        "tests/fixtures/odd/source.json": text,
                        "tests/fixtures/odd/deploy-meta/beta.json": "{}",
                        "tests/fixtures/odd/skills/beta/SKILL.md": "# beta\n",
                    },
                )
                problems = fixture_source_problems(root)
                self.assertEqual(1, len(problems), problems)
                self.assertTrue(problems[0].startswith(f"tests/fixtures/odd/source.json {problem}"), problems)

    def test_unsupported_script_policy_rejects_javascript_and_typescript_anywhere_in_a_skill(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            files = {
                **dict.fromkeys(
                    ("scripts/run.js", "scripts/tool.MJS", "scripts/test_tool.cjs", "types.ts", "scripts/ok.py"), "\n"
                ),
                "SKILL.md": "# demo\n",
                "scripts/helper.psm1": "Write-Host hi\n",
                "references/run.cmd": "@echo off\ndel /q *\n",
                "references/run.bat": "@echo off\n",
                "references/run": '#!/usr/bin/env bash\nrm -rf "$1"\n',
                # A script named by its extension may start with #!, and a file that does not is no program.
                "scripts/tool.sh": "#!/usr/bin/env bash\necho hi\n",
                "references/notes.txt": "a note\n",
            }
            write_fixture_tree(root, {f"skills/demo/{name}": text for name, text in files.items()})
            write_fixture_tree(root, {".claude/skills/local/SKILL.md": "# local\n", ".claude/skills/local/x.cmd": ""})
            reason = "a skill's executable files are Bash, Python, and PowerShell"
            self.assertEqual(
                [
                    f".claude/skills/local/x.cmd: {reason}",
                    f"skills/demo/references/run starts with #!, so it runs as a program; {reason}, named by their "
                    "extension",
                    f"skills/demo/references/run.bat: {reason}",
                    f"skills/demo/references/run.cmd: {reason}",
                    f"skills/demo/scripts/helper.psm1: {reason}",
                    f"skills/demo/scripts/run.js: {reason}",
                    f"skills/demo/scripts/test_tool.cjs: {reason}",
                    f"skills/demo/scripts/tool.MJS: {reason}",
                    f"skills/demo/types.ts: {reason}",
                ],
                unsupported_script_problems(root),
            )

    def test_script_language_policy_detects_a_missing_interpreter_and_a_stale_guide(self) -> None:
        # The command that runs .py scripts here: python on Windows and python3 elsewhere.
        python = "python" if platform_support.WINDOWS else "python3"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "docs").mkdir()
            guide = root / "docs" / "adding-a-skill.md"
            guide.write_text(
                "# Adding a skill\n\nA skill's executable files are Bash, Python, and PowerShell: `.bash`, `.sh`, "
                "`.py`, `.ps1`, and `.js` files. JavaScript and TypeScript (`.mjs`, `.bat`, `.cmd`, `.psm1`) are "
                "rejected.\n",
                encoding="utf-8",
            )
            self.assertEqual(
                [
                    "deployer/tools.py does not list `pwsh`, which runs `.ps1` scripts",
                    f"{SKILL_GUIDE} names `.js` as an executable extension",
                    f"{SKILL_GUIDE} does not name `.cjs` as unsupported",
                    f"{SKILL_GUIDE} does not name `.js` as unsupported",
                    f"{SKILL_GUIDE} does not name `.ts` as unsupported",
                ],
                script_language_problems(root, {"bash", python}),
            )
            guide.write_text("# Adding a skill\n", encoding="utf-8")
            self.assertEqual(
                [f"{SKILL_GUIDE} does not state which languages a skill's executable files may use"],
                script_language_problems(root, {"bash", python, "pwsh"}),
            )

    def test_skill_path_policy_detects_install_paths_bare_scripts_and_undeclared_siblings(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "deploy-meta").mkdir()
            (root / "agents").mkdir()
            skills = {"alpha": {"skill_deps": ["core"]}, "beta": {}, "core": {}, "audit-skill": {}}
            for skill, metadata in skills.items():
                (root / "deploy-meta" / f"{skill}.json").write_text(json.dumps(metadata), encoding="utf-8")
                (root / "skills" / skill / "scripts").mkdir(parents=True)
                (root / "skills" / skill / "SKILL.md").write_text(f"# {skill}\n", encoding="utf-8")
            (root / "skills" / "alpha" / "scripts" / "run.py").write_text("", encoding="utf-8")
            (root / "skills" / "core" / "scripts" / "lib.py").write_text("", encoding="utf-8")
            (root / "skills" / "alpha" / "references").mkdir()
            (root / "skills" / "alpha" / "references" / "checks.md").write_text(
                "See ${CLAUDE_SKILL_DIR}/references/checks.md and ${CLAUDE_SKILL_DIR}/references/<target>.md.\n"
                "A reference file may describe `scripts/run.py`, which Claude Code does not expand variables in.\n",
                encoding="utf-8",
            )
            (root / "skills" / "alpha" / "SKILL.md").write_text(
                "Searches `{{HOME}}/.claude/skills/<SKILL_NAME>/`.\n"
                "```bash\n"
                'python -B "${CLAUDE_SKILL_DIR}/scripts/run.py" --in "data/scripts/x"\n'
                'python -B "${CLAUDE_SKILL_DIR}/../core/scripts/lib.py"\n'
                "```\n"
                'Prose names `scripts/run.py`, grants `Bash(python -B "${CLAUDE_SKILL_DIR}/scripts/*)`, and points at '
                "${CLAUDE_SKILL_DIR}/references/checks.md.\n"
                "Give the user ${CLAUDE_SKILL_DIR}/references/gone.md "
                "and `${CLAUDE_SKILL_DIR}/../core/scripts/old.py`.\n"
                "Read `references/checks.md`, `./scripts/run.py`, `../core/scripts/lib.py`, and `references/`.\n"
                "Read `${CLAUDE_SKILL_DIR}/references/checks.md`; the target's `.github/scripts/x.py` and "
                "`data/references/y` are not ours.\n"
                "```text\n"
                "`scripts/run.py` in an example fence\n"
                "```\n",
                encoding="utf-8",
            )
            # audit-skill describes the scripts/ convention of the skills it audits, so that span is its own.
            (root / "skills" / "audit-skill" / "SKILL.md").write_text(
                "Recommend a tested command under `scripts/`, never `scripts/x.py`.\n", encoding="utf-8"
            )
            (root / "skills" / "beta" / "SKILL.md").write_text(
                "Read `{{HOME}}/.claude/skills/core/notes.md`.\n"
                "```bash\n"
                "python -B scripts/run.py\n"
                'TOOL="../core/scripts/lib.py"\n'
                'python -B "${CLAUDE_SKILL_DIR}/../core/scripts/lib.py"\n'
                "```\n",
                encoding="utf-8",
            )
            (root / "agents" / "helper.md").write_text(
                "Run `{{HOME}}/.claude/skills/beta/x.py`.\n"
                "          command: 'python -B \"$HOME/x.py\"'\n"
                "          command: 'python -B \"${HOME}/x.py\"'\n"
                "          command: 'python -B \"$env:HOME/x.py\"'\n"
                "          command: python -I -B -c \"import os; os.path.expanduser('~/x.py')\"\n"
                "Mentions $HOMEPAGE and $HOME_DIR.\n",
                encoding="utf-8",
            )
            doc = '"Paths to a skill\'s own files" in docs/adding-a-skill.md'
            agents_doc = '"Subagent definitions" in docs/adding-a-skill.md'
            self.assertEqual(
                [
                    f"agents/helper.md:1 names skill beta by its install path; see {doc}",
                    f"agents/helper.md:2 finds a file through $HOME; see {agents_doc}",
                    f"agents/helper.md:3 finds a file through $HOME; see {agents_doc}",
                    f"agents/helper.md:4 finds a file through $HOME; see {agents_doc}",
                    f"skills/alpha/SKILL.md:6 names `scripts/run.py` by a bare relative path; see {doc}",
                    "skills/alpha/SKILL.md:7 names ${CLAUDE_SKILL_DIR}/references/gone.md, which does not exist",
                    "skills/alpha/SKILL.md:7 names ${CLAUDE_SKILL_DIR}/../core/scripts/old.py, which does not exist",
                    f"skills/alpha/SKILL.md:8 names `references/checks.md` by a bare relative path; see {doc}",
                    f"skills/alpha/SKILL.md:8 names `./scripts/run.py` by a bare relative path; see {doc}",
                    f"skills/alpha/SKILL.md:8 names `../core/scripts/lib.py` by a bare relative path; see {doc}",
                    f"skills/alpha/SKILL.md:8 names `references/` by a bare relative path; see {doc}",
                    f"skills/audit-skill/SKILL.md:1 names `scripts/x.py` by a bare relative path; see {doc}",
                    f"skills/beta/SKILL.md:1 names skill core by its install path; see {doc}",
                    f"skills/beta/SKILL.md:3 runs a script by a bare relative path; see {doc}",
                    f"skills/beta/SKILL.md:4 runs a script by a bare relative path; see {doc}",
                    "skills/beta/SKILL.md:5 reaches ../core without declaring it in skill_deps",
                ],
                skill_path_problems(root),
            )

    def test_a_bare_own_path_is_read_from_each_code_span_whole(self) -> None:
        # changed: the single-backtick pattern this read before named ` and scripts/b.py ` from between the
        # double runs on line 2, and missed nothing else here.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "deploy-meta").mkdir()
            (root / "agents").mkdir()
            (root / "deploy-meta" / "alpha.json").write_text("{}", encoding="utf-8")
            (root / "skills" / "alpha").mkdir(parents=True)
            (root / "skills" / "alpha" / "SKILL.md").write_text(
                "Run `scripts/a.py`.\nsee ``x`` and scripts/b.py `y`\n``a`scripts/c.py``\nsee ``scripts/d.py``\n",
                encoding="utf-8",
            )
            doc = '"Paths to a skill\'s own files" in docs/adding-a-skill.md'
            self.assertEqual(
                [
                    f"skills/alpha/SKILL.md:1 names `scripts/a.py` by a bare relative path; see {doc}",
                    f"skills/alpha/SKILL.md:4 names `scripts/d.py` by a bare relative path; see {doc}",
                ],
                skill_path_problems(root),
            )

    def test_every_posix_shell_s_fence_runs_no_script_by_a_bare_relative_path(self) -> None:
        # changed: only `bash`, `sh`, and `shell` fences were read as shell, so the same line in a `zsh`, `ksh`, `dash`,
        # or `console` fence passed; markdown_sections' FENCE_LANGUAGES names every POSIX shell's label.
        labels = ("bash", "zsh", "ksh", "dash", "console")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "deploy-meta").mkdir()
            (root / "agents").mkdir()
            (root / "deploy-meta" / "alpha.json").write_text("{}", encoding="utf-8")
            (root / "skills" / "alpha").mkdir(parents=True)
            fences = "".join(f"```{label}\npython3 scripts/run.py\n```\n" for label in labels)
            (root / "skills" / "alpha" / "SKILL.md").write_text(fences, encoding="utf-8")
            doc = '"Paths to a skill\'s own files" in docs/adding-a-skill.md'
            self.assertEqual(
                [
                    f"skills/alpha/SKILL.md:{3 * index + 2} runs a script by a bare relative path; see {doc}"
                    for index in range(len(labels))
                ],
                skill_path_problems(root),
            )

    def test_an_install_path_is_refused_under_every_spelling_of_the_home(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "deploy-meta").mkdir()
            (root / "agents").mkdir()
            for skill in ("alpha", "beta"):
                (root / "skills" / skill).mkdir(parents=True)
                (root / "deploy-meta" / f"{skill}.json").write_text("{}", encoding="utf-8")
            (root / "skills" / "beta" / "SKILL.md").write_text("# beta\n", encoding="utf-8")
            (root / "skills" / "alpha" / "SKILL.md").write_text(
                "Read `{{HOME}}/.claude/skills/beta/a.md`.\n"
                "Read `$HOME/.claude/skills/beta/a.md`.\n"
                "Read `${HOME}/.claude/skills/beta/a.md`.\n"
                "Read `~/.claude/skills/beta/a.md`.\n"
                "Read `$HOMEPAGE/.claude/skills/beta/a.md` and `{{HOME}}/.claude/skills/stranger/a.md`.\n"
                "Run `os.path.expanduser('~/.claude/skills/beta/scripts/b.py')`.\n",
                encoding="utf-8",
            )
            # An agent's hook runs a skill's script through expanduser, the form a plugin build rewrites; a skill has
            # ${CLAUDE_SKILL_DIR} instead, and an agent's prose has no hook to excuse it.
            (root / "agents" / "helper.md").write_text(
                "          runpy.run_path(os.path.expanduser('~/.claude/skills/beta/scripts/b.py'))\n"
                "Read `~/.claude/skills/beta/a.md`.\n",
                encoding="utf-8",
            )
            doc = '"Paths to a skill\'s own files" in docs/adding-a-skill.md'
            self.assertEqual(
                [
                    f"agents/helper.md:2 names skill beta by its install path; see {doc}",
                    *(
                        f"skills/alpha/SKILL.md:{line} names skill beta by its install path; see {doc}"
                        for line in (1, 2, 3, 4, 6)
                    ),
                ],
                skill_path_problems(root),
            )

    def test_skill_path_policy_reads_each_document_once_and_each_check_only_where_it_applies(self) -> None:
        """Which documents skill_path_problems reads (every agent, grouped skills, nested files, never a directory
        without SKILL.md), and where each check is off: fence openers, non-shell fences, prose, agents, skills."""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)

            def write(relative_path: str, text: str) -> None:
                (root / relative_path).parent.mkdir(parents=True, exist_ok=True)
                (root / relative_path).write_text(text, encoding="utf-8")

            for skill, metadata in {
                "alpha": {"skill_deps": ["core"]},
                "audit-skill": {},
                "core": {},
                "hollow": {},
                "inner": {"skill_deps": ["core"]},
            }.items():
                write(f"deploy-meta/{skill}.json", json.dumps(metadata))
            write(
                "skills/alpha/SKILL.md",
                "Names `scripts/`, which only audit-skill may.\n"  # 1
                "Then run scripts/run.py yourself.\n"  # 2
                "Read {{HOME}}/.claude/skills/unknown/x and {{HOME}}/.claude/skills/inner/y.\n"  # 3
                'Use "$HOME/x" freely.\n'  # 4
                "See ${CLAUDE_SKILL_DIR}/references/ and ${CLAUDE_SKILL_DIR}/references/deep/notes.md.\n"  # 5
                "```bash ${CLAUDE_SKILL_DIR}/../undeclared/x\n"  # 6
                "sh scripts/x.sh\n"  # 7
                "```\n"  # 8
                "```python\n"  # 9
                "subprocess.run(['python', 'scripts/x.py'])\n"  # 10
                "```\n"  # 11
                "```Shell\n"  # 12
                "bash ./scripts/y.sh\n"  # 13
                "```\n",  # 14
            )
            write(
                "skills/alpha/references/deep/notes.md",
                "Reach ${CLAUDE_SKILL_DIR}/../stranger/x.md, as `scripts/z.py` says.\n",
            )
            write("skills/audit-skill/SKILL.md", "Recommend `scripts/`.\n")
            write("skills/core/SKILL.md", "# core\n")
            write("skills/hollow/notes.md", "Read {{HOME}}/.claude/skills/core/x.\n")
            write("skills/inner/SKILL.md", "Read `scripts/run.py`.\n")
            write("agents/a.md", "Run ${CLAUDE_SKILL_DIR}/../core/x and ${CLAUDE_SKILL_DIR}/gone.md.\n")
            write("agents/b.md", 'command: "$HOME/x"\n')
            doc = '"Paths to a skill\'s own files" in docs/adding-a-skill.md'
            agents_doc = '"Subagent definitions" in docs/adding-a-skill.md'
            self.assertEqual(
                [
                    f"agents/b.md:1 finds a file through $HOME; see {agents_doc}",
                    f"skills/alpha/SKILL.md:1 names `scripts/` by a bare relative path; see {doc}",
                    f"skills/alpha/SKILL.md:3 names skill inner by its install path; see {doc}",
                    f"skills/alpha/SKILL.md:7 runs a script by a bare relative path; see {doc}",
                    f"skills/alpha/SKILL.md:13 runs a script by a bare relative path; see {doc}",
                    "skills/alpha/references/deep/notes.md:1 reaches ../stranger without declaring it in skill_deps",
                    "skills/alpha/references/deep/notes.md:1 names ${CLAUDE_SKILL_DIR}/../stranger/x.md, "
                    "which does not exist",
                    f"skills/inner/SKILL.md:1 names `scripts/run.py` by a bare relative path; see {doc}",
                ],
                skill_path_problems(root),
            )

    def test_output_placeholder_policy_flags_output_options_only_in_command_fences(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "skills" / "alpha" / "references").mkdir(parents=True)
            (root / "skills" / "alpha" / "SKILL.md").write_text(
                'Prose may say --output "<file>".\n'
                "```bash\n"
                'python -B "${CLAUDE_SKILL_DIR}/scripts/a.py" enumerate --output "<batch file>"\n'
                'python -B "${CLAUDE_SKILL_DIR}/scripts/a.py" sweep --plans <plan directory> --output=<x>\n'
                'python -B "${CLAUDE_SKILL_DIR}/scripts/a.py" check --run "<run directory>" --input "<input file>"\n'
                'python -B "${CLAUDE_SKILL_DIR}/scripts/a.py" install --spec "<spec file>" --plan "<plan file>"\n'
                'python -B "${CLAUDE_SKILL_DIR}/scripts/a.py" collect --output "$TMP/x.json"\n'
                "```\n"
                '```text\n--output "<file>"\n```\n',
                encoding="utf-8",
            )
            (root / "skills" / "alpha" / "references" / "notes.md").write_text(
                "```powershell\npython -B x.py --output-dir '<dir>' --out <file>\n```\n", encoding="utf-8"
            )
            see = f"let the script choose and print the path; see {WORKING_FILES_DOC}"
            self.assertEqual(
                [
                    f"skills/alpha/SKILL.md:3 leaves --output to the agent; {see}",
                    f"skills/alpha/SKILL.md:4 leaves --plans to the agent; {see}",
                    f"skills/alpha/SKILL.md:4 leaves --output to the agent; {see}",
                    f"skills/alpha/references/notes.md:2 leaves --output-dir to the agent; {see}",
                    f"skills/alpha/references/notes.md:2 leaves --out to the agent; {see}",
                ],
                output_placeholder_problems(root),
            )

    def test_metadata_format_policy_detects_other_indentation_and_layout(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "deploy-meta").mkdir()
            files = {
                "canonical": '{\n    "required_vars": [],\n    "shared_deps": ["runtime-compatibility.md"]\n}\n',
                "two-space": '{\n  "required_vars": [],\n  "shared_deps": ["runtime-compatibility.md"]\n}\n',
                "expanded": '{\n    "required_vars": [],\n    "shared_deps": [\n        "runtime-compatibility.md"\n'
                "    ]\n}\n",
                "no-newline": '{\n    "required_vars": []\n}',
            }
            for name, text in files.items():
                (root / "deploy-meta" / f"{name}.json").write_text(text, encoding="utf-8", newline="")
            doc = '"Metadata" in docs/adding-a-skill.md'
            self.assertEqual(
                [
                    f"deploy-meta/expanded.json is not in the canonical metadata format; see {doc}",
                    f"deploy-meta/no-newline.json is not in the canonical metadata format; see {doc}",
                    f"deploy-meta/two-space.json is not in the canonical metadata format; see {doc}",
                ],
                metadata_format_problems(root),
            )

    def test_runtime_support_policy_holds_each_declaration_to_what_the_skill_needs(self) -> None:
        full = {"claude-code": "full", "codex": "full", "copilot-cli": "full"}
        user_only = {"level": "partial", "needs": ["user-only-start"], "reason": "Start it interactively."}
        hidden = {"level": "none", "reason": "Nothing starts it."}
        delegating = '---\nname: {0}\ndescription: d\nallowed-tools: ["Agent", "Workflow"]\n---\n'
        metadata = {
            "plain": {"runtime_support": full},
            "undeclared": {},
            "malformed": {"runtime_support": {**full, "codex": {"level": "partial", "needs": ["telepathy"]}}},
            "user-only": {"runtime_support": {**full, "copilot-cli": user_only}},
            "user-only-claimed-full": {"runtime_support": full},
            "delegates": {
                "runtime_support": {
                    "claude-code": "full",
                    "codex": {"level": "partial", "needs": ["workflow"], "reason": "No effort."},
                    "copilot-cli": {"level": "partial", "needs": ["agent-delegation"], "reason": "Inline."},
                }
            },
            "over-claims": {"runtime_support": {**full, "codex": hidden}},
            "hidden": {
                "selectable": False,
                "runtime_support": {"claude-code": hidden, "codex": hidden, "copilot-cli": hidden},
            },
            "hidden-full": {"selectable": False, "runtime_support": full},
            # It invokes delegates, so the step that does inherits what delegates needs, though not its start.
            "invoker": {"runtime_support": full},
            # It starts an agent whose definition declares hooks, which only Claude Code blocks a tool call on when
            # one fails.
            "guarded": {
                "runtime_support": {
                    "claude-code": "full",
                    "codex": "full",
                    "copilot-cli": {"level": "partial", "needs": ["fail-closed-agent-hooks"], "reason": "x"},
                }
            },
            # It names the guarded agent but starts no subagent, so the agent's hooks are not its need.
            "mentions-agent": {"runtime_support": full},
            # A network tool, required or optional, needs network access, which Codex's default sandbox turns off.
            "networked": {"tools": ["gh"], "runtime_support": full},
            "optionally-networked": {
                "optional_tools": ["copilot"],
                "runtime_support": {
                    **full,
                    "codex": {"level": "partial", "needs": ["sandbox-network"], "reason": "No network."},
                },
            },
            # So does a Bash script's git subcommand that reaches a remote, a command substitution's included, though
            # git is never declared as a tool; a local git command and a test suite's fetch do not.
            "fetches": {"runtime_support": full},
            "fetches-in-a-substitution": {
                "runtime_support": {
                    **full,
                    "codex": {"level": "partial", "needs": ["sandbox-network"], "reason": "No network."},
                },
            },
            "reads-git-locally": {"runtime_support": full},
            # A Python script's git call that reaches a remote needs it as a Bash script's does.
            "fetches-from-python": {"runtime_support": full},
            # A module a script runs with that states a write outside the workspace, its own or a dependency's, needs
            # what Codex's sandbox refuses; one the scripts never import does not.
            "stores-in-the-home": {"runtime_support": full},
            "stores-through-a-dependency": {"skill_deps": ["stores-in-the-home"], "runtime_support": full},
            "never-imports-the-store": {"skill_deps": ["stores-in-the-home"], "runtime_support": full},
            # A script's suffix is read in any case.
            "stores-from-a-capital-suffix": {"runtime_support": full},
            # A git command only a grant names needs what a script's does, and a sibling's script that is not there
            # shows nothing.
            "commits-by-a-grant": {"runtime_support": full},
            "grants-a-missing-script": {"runtime_support": full},
        }
        user_only_md = "---\nname: {0}\ndescription: d\ndisable-model-invocation: true\n---\n"
        plain_md = "---\nname: {0}\ndescription: d\n---\n"
        invoker_md = plain_md + "Then invoke `delegates` once.\n"
        bodies = {
            "user-only": user_only_md,
            "user-only-claimed-full": user_only_md,
            "delegates": delegating,
            "invoker": invoker_md,
            "guarded": '---\nname: {0}\ndescription: d\nallowed-tools: ["Agent"]\n---\nStart `guarded-reviewer`.\n',
            "mentions-agent": plain_md + "Never start `guarded-reviewer`.\n",
            "commits-by-a-grant": '---\nname: {0}\ndescription: d\nallowed-tools: ["Bash(git commit *)"]\n---\n',
            "grants-a-missing-script": (
                "---\nname: {0}\ndescription: d\nallowed-tools:\n"
                "  - 'Bash(python \"${{CLAUDE_SKILL_DIR}}/../stores-in-the-home/scripts/gone.py\" *)'\n---\n"
            ),
        }
        hooked_agent = "---\nname: guarded-reviewer\ndescription: d\nhooks:\n  PreToolUse:\n    - matcher: Bash\n---\n"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    **{f"deploy-meta/{name}.json": json.dumps(value) for name, value in metadata.items()},
                    **{f"skills/{name}/SKILL.md": bodies.get(name, plain_md).format(name) for name in metadata},
                    "agents/guarded-reviewer.md": hooked_agent,
                    "skills/fetches/scripts/update.sh": 'git -C "$CLONE" fetch --quiet origin\n',
                    "skills/reads-git-locally/scripts/status.sh": 'git -C "$CLONE" status --porcelain  # fetch later\n',
                    # Bash ends a line at LF alone, so a lone CR keeps the fetch inside the comment.
                    "skills/reads-git-locally/scripts/notes.sh": "# notes\rgit fetch origin\n",
                    "skills/reads-git-locally/scripts/test_status.sh": 'git -C "$CLONE" fetch origin\n',
                    "skills/reads-git-locally/scripts/test_status.py": 'git(root, "fetch", "origin")\n',
                    "skills/fetches-from-python/scripts/update.py": 'services.git.run(["fetch", "origin"])\n',
                    "skills/stores-in-the-home/scripts/store.py": 'WRITES_OUTSIDE_WORKSPACE = "the store"\n',
                    "skills/stores-through-a-dependency/scripts/run.py": "import store\n",
                    "skills/never-imports-the-store/scripts/run.py": "import json\n",
                    "skills/stores-from-a-capital-suffix/scripts/store.PY": 'WRITES_OUTSIDE_WORKSPACE = "the store"\n',
                },
            )
            # Bash continues a line only where the backslash stands before a LF.
            continued = "if ! OUTPUT=$(git -c core.quotepath=off ls-remote --tags \\\n  origin 2>&1); then exit 1; fi\n"
            write_fixture_tree(root, {"skills/fetches-in-a-substitution/scripts/sync.sh": continued}, newline="\n")
            doc = '"Metadata" in docs/adding-a-skill.md'
            hidden_rule = "but a hidden skill is none on every runtime"
            self.assertEqual(
                [
                    "deploy-meta/commits-by-a-grant.json declares codex full, but codex lacks "
                    f"write-outside-workspace, so it is partial or none; see {doc}",
                    "deploy-meta/delegates.json declares copilot-cli needs agent-delegation, "
                    f"but copilot-cli lacks workflow; see {doc}",
                    "deploy-meta/fetches-from-python.json declares codex full, but codex lacks sandbox-network, "
                    f"write-outside-workspace, so it is partial or none; see {doc}",
                    "deploy-meta/fetches.json declares codex full, but codex lacks sandbox-network, "
                    f"write-outside-workspace, so it is partial or none; see {doc}",
                    "deploy-meta/guarded.json declares codex full, but codex lacks fail-closed-agent-hooks, "
                    f"so it is partial or none; see {doc}",
                    f"deploy-meta/hidden-full.json declares claude-code full, {hidden_rule}",
                    f"deploy-meta/hidden-full.json declares codex full, {hidden_rule}",
                    f"deploy-meta/hidden-full.json declares copilot-cli full, {hidden_rule}",
                    "deploy-meta/invoker.json declares codex full, but codex lacks workflow, so it is partial or none; "
                    f"see {doc}",
                    "deploy-meta/invoker.json declares copilot-cli full, but copilot-cli lacks workflow, "
                    f"so it is partial or none; see {doc}",
                    f"deploy-meta/malformed.json: codex needs unknown capability 'telepathy'; see {doc}",
                    "deploy-meta/networked.json declares codex full, but codex lacks sandbox-network, "
                    f"so it is partial or none; see {doc}",
                    "deploy-meta/over-claims.json declares codex none, but codex offers everything the skill needs, "
                    f"so it is full; see {doc}",
                    "deploy-meta/stores-from-a-capital-suffix.json declares codex full, but codex lacks "
                    f"write-outside-workspace, so it is partial or none; see {doc}",
                    "deploy-meta/stores-in-the-home.json declares codex full, but codex lacks "
                    f"write-outside-workspace, so it is partial or none; see {doc}",
                    "deploy-meta/stores-through-a-dependency.json declares codex full, but codex lacks "
                    f"write-outside-workspace, so it is partial or none; see {doc}",
                    f"deploy-meta/undeclared.json declares no runtime_support; see {doc}",
                    "deploy-meta/user-only-claimed-full.json declares copilot-cli full, but copilot-cli lacks "
                    f"user-only-start, so it is partial or none; see {doc}",
                ],
                runtime_support_problems(root),
            )

    def test_a_reason_for_a_capability_a_guide_gives_must_point_to_that_guide(self) -> None:
        pointer = runtime_support.guide_pointer("codex", "sandbox-network")

        def codex(reason: str, needs: tuple[str, ...] = ("sandbox-network",)) -> str:
            partial = {"level": "partial", "needs": list(needs), "reason": reason}
            return json.dumps({"runtime_support": {"claude-code": "full", "codex": partial, "copilot-cli": "full"}})

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deploy-meta/points.json": codex(f"Its gh calls need the network. {pointer}"),
                    "deploy-meta/restates.json": codex(
                        "Its gh calls need the network unless [sandbox_workspace_write] network_access is true."
                    ),
                    "deploy-meta/unguided.json": codex("It uses the Workflow tool.", ("workflow",)),
                    "deploy-meta/malformed.json": json.dumps({"runtime_support": {"codex": "full"}}),
                    "docs/codex-support.md": (
                        "# Codex support\n\n## Network access\n\nProse.\n\n## Writing outside the workspace\n\nProse.\n"
                    ),
                },
            )
            self.assertEqual(
                [
                    "deploy-meta/restates.json: the codex reason for lacking sandbox-network does not carry "
                    f"{pointer!r}; point to the guide rather than restating its settings"
                ],
                capability_guide_problems(root),
            )
            (root / "docs/codex-support.md").write_text("# Codex support\n\n## Network\n\nProse.\n", encoding="utf-8")
            self.assertIn(
                'docs/codex-support.md has no "## Network access" section, which runtime_support.CAPABILITY_GUIDES '
                "names",
                capability_guide_problems(root),
            )

    def test_the_guide_policy_cannot_pass_when_it_reads_no_guided_declaration(self) -> None:
        unmeasured = (
            "could not measure: no readable deploy-meta declaration lacks a capability "
            "runtime_support.CAPABILITY_GUIDES names, so no reason was held to its guide"
        )
        guide = "# Codex support\n\n## Network access\n\nProse.\n\n## Writing outside the workspace\n\nProse.\n"
        unguided = {"level": "partial", "needs": ["workflow"], "reason": "It uses the Workflow tool."}
        for files in (
            {"docs/codex-support.md": guide},
            {"docs/codex-support.md": guide, "deploy-meta/malformed.json": json.dumps({"runtime_support": {}})},
            {
                "docs/codex-support.md": guide,
                "deploy-meta/unguided.json": json.dumps(
                    {"runtime_support": {"claude-code": "full", "codex": unguided, "copilot-cli": "full"}}
                ),
            },
        ):
            with self.subTest(files=sorted(files)), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                write_fixture_tree(root, files)
                self.assertEqual([unmeasured], capability_guide_problems(root))

    def test_runtime_support_policy_fails_on_a_bash_script_the_grammar_refuses_naming_the_script(self) -> None:
        # Bash runs the lines before a syntax error, so the git commands it runs cannot be trusted as read, and
        # reading none would pass a skill whose script reaches a remote: in a Bash script, and in the Bash a
        # PowerShell script's shell runs.
        full = {"claude-code": "full", "codex": "full", "copilot-cli": "full"}
        for script, text, reason in (
            ("update.sh", "git fetch origin\nif true; then\n", "not Bash the grammar reads (expected `fi`)"),
            (
                "update.ps1",
                "bash -c 'git fetch origin; if true; then'\n",
                "a Bash script it runs is not Bash the grammar reads (expected `fi`)",
            ),
        ):
            with self.subTest(script=script), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                write_fixture_tree(
                    root,
                    {
                        "deploy-meta/broken.json": json.dumps({"runtime_support": full}),
                        "skills/broken/SKILL.md": "---\nname: broken\ndescription: d\n---\n",
                        f"skills/broken/scripts/{script}": text,
                    },
                )
                problem = f"cannot read skills/broken/scripts/{script}: {reason}; see {METADATA_DOC}"
                self.assertEqual([f"deploy-meta/broken.json: {problem}"], runtime_support_problems(root))

    def test_runtime_support_policy_names_a_skill_whose_grants_or_frontmatter_it_cannot_read(self) -> None:
        full = {"claude-code": "full", "codex": "full", "copilot-cli": "full"}
        for skill, reason in (
            # The open pattern's text holds the Agent grant, so the need it shows would go unread.
            (
                "---\nname: broken\ndescription: d\nallowed-tools: Read, Bash(a (b), Agent\n---\n",
                "leaves the pattern of Bash open; close its parenthesis",
            ),
            ("---\nname: broken\ndescription: d\nallowed-tools: Agent\n", "frontmatter is not closed"),
            ("# broken\n", "no frontmatter"),
        ):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                write_fixture_tree(
                    root,
                    {
                        "deploy-meta/broken.json": json.dumps({"runtime_support": full}),
                        "skills/broken/SKILL.md": skill,
                    },
                )
                problem = f"cannot read skills/broken/SKILL.md: {reason}"
                self.assertEqual(
                    [f"deploy-meta/broken.json: {problem}; see {METADATA_DOC}"], runtime_support_problems(root)
                )

    def test_runtime_page_policy_holds_each_support_statement_to_the_metadata(self) -> None:
        partial = {"level": "partial", "needs": ["fail-closed-agent-hooks"], "reason": "No guard."}
        support = {"claude-code": "full", "codex": partial, "copilot-cli": partial}
        page = (
            "The `synthesizer` synthesis runs without the guard: its support is `partial`, lacking "
            "`fail-closed-agent-hooks`. The `synthesizer` skill is `full` here.\n\n"
            "The `synthesizer` support is `partial`, lacking `sandbox-network`. The `fetcher` skill is `full` and the "
            "`synthesizer` is `partial`. The `fetcher`\nskill is `partial`, lacking `sandbox-network`.\n\n"
            "```text\nThe `fetcher` skill is `none`.\n```\n"
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "deploy-meta/synthesizer.json": json.dumps({"runtime_support": support}),
                    "deploy-meta/fetcher.json": json.dumps(
                        {"runtime_support": {"claude-code": "full", "codex": "full", "copilot-cli": "full"}}
                    ),
                    "docs/codex-support.md": "",
                    "docs/copilot-support.md": page,
                },
            )
            doc = '"Metadata" in docs/adding-a-skill.md'
            self.assertEqual(
                [
                    "docs/copilot-support.md says synthesizer is full on copilot-cli, but its deploy-meta declares "
                    f"partial lacking fail-closed-agent-hooks; see {doc}",
                    "docs/copilot-support.md says synthesizer is partial lacking sandbox-network on copilot-cli, but "
                    f"its deploy-meta declares partial lacking fail-closed-agent-hooks; see {doc}",
                    "docs/copilot-support.md says fetcher is partial lacking sandbox-network on copilot-cli, but its "
                    f"deploy-meta declares full; see {doc}",
                ],
                runtime_page_problems(root),
            )

    def test_deploy_variable_policy_detects_unused_and_undeclared_variables(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "deploy-meta").mkdir()
            (root / "deploy-meta" / "alpha.json").write_text(
                json.dumps({"required_vars": ["REPOS_ROOT", "HOME"]}), encoding="utf-8"
            )
            (root / "skills" / "alpha").mkdir(parents=True)
            (root / "skills" / "alpha" / "SKILL.md").write_text("{{REPOS_ROOT}} {{SOURCE_ROOT}}\n", encoding="utf-8")
            (root / "skills" / "shared.md").write_text("{{REPOS_ROOT}} {{HOME}}\n", encoding="utf-8")
            (root / "source.json").write_text(json.dumps({"shared_assets": {"shared.md": "owner"}}), encoding="utf-8")
            self.assertEqual(
                [
                    "configure never prompts for configured variable SPARE",
                    "configure prompts for unknown variable EXTRA",
                    "skill alpha uses {{SOURCE_ROOT}} without declaring it in required_vars",
                    "skill alpha declares required variable HOME but never uses it",
                    "configured variable SPARE is not required by any skill",
                    "shared asset shared.md uses non-derived variable REPOS_ROOT",
                    "derived variable UNUSED_DERIVED is not used by any skill or shared asset",
                ],
                deploy_variable_problems(
                    root, {"REPOS_ROOT", "SPARE"}, {"REPOS_ROOT", "EXTRA"}, {"HOME", "SOURCE_ROOT", "UNUSED_DERIVED"}
                ),
            )

    def test_a_declared_shared_asset_that_is_not_there_is_named_and_a_folder_one_is_read(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "deploy-meta").mkdir()
            (root / "skills" / "folder-asset").mkdir(parents=True)
            (root / "source.json").write_text(
                json.dumps({"shared_assets": {"missing.md": "owner", "folder-asset": "owner"}}), encoding="utf-8"
            )
            self.assertEqual(
                ["source.json declares shared asset missing.md, which skills/ does not hold"],
                deploy_variable_problems(root, set(), set(), set()),
            )

    @unittest.skipIf(
        sys.platform == "win32", "a symbolic link needs a privilege there, and only work on this repository runs this"
    )
    def test_plugin_policy_reads_a_plugin_manifest_that_is_a_link_to_nothing_as_none(self) -> None:
        # Nothing can be read through a link to nothing, so the checkout's skills never read as a plugin's.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_plugin_sources(root, PLUGIN_SOURCES)
            (root / ".claude-plugin" / "plugin.json").symlink_to(root / "nowhere.json")
            self.assertEqual([], plugin_tree_problems(root, {"suite": plugin_files()}, VERSION))

    @unittest.skipIf(
        sys.platform == "win32", "a symbolic link needs a privilege there, and only work on this repository runs this"
    )
    def test_a_declared_shared_asset_that_is_a_link_to_nothing_is_not_there(self) -> None:
        # Nothing can be read through a link to nothing, so the asset is named as not held, never read.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "deploy-meta").mkdir()
            (root / "skills").mkdir()
            (root / "skills" / "gone.md").symlink_to(root / "nowhere.md")
            (root / "source.json").write_text(json.dumps({"shared_assets": {"gone.md": "owner"}}), encoding="utf-8")
            self.assertEqual(
                ["source.json declares shared asset gone.md, which skills/ does not hold"],
                deploy_variable_problems(root, set(), set(), set()),
            )

    def test_metadata_policies_name_a_name_list_of_another_kind_and_read_a_null_one_as_none(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "source.json": "{}",
                    "deploy-meta/alpha.json": json.dumps({"required_vars": "HOME", "skill_deps": [1]}),
                    "deploy-meta/beta.json": json.dumps({"required_vars": None, "skill_deps": None}),
                    "skills/alpha/SKILL.md": "# alpha\n",
                    "skills/beta/SKILL.md": "# beta\n",
                    "skills/beta/scripts/run.py": "x = 1\n",
                },
            )
            self.assertEqual(
                ["deploy-meta/alpha.json required_vars is not a list of names, which the deployer refuses"],
                deploy_variable_problems(root, set(), set(), set()),
            )
            self.assertEqual(
                ["deploy-meta/alpha.json skill_deps is not a list of names, which the deployer refuses"],
                script_dependency_problems(root),
            )

    def test_script_dependency_policy_detects_an_undeclared_sibling(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "deploy-meta").mkdir()
            for skill, metadata in {"user": {"skill_deps": ["core"]}, "core": {"selectable": False}}.items():
                (root / "deploy-meta" / f"{skill}.json").write_text(json.dumps(metadata), encoding="utf-8")
                (root / "skills" / skill / "scripts").mkdir(parents=True)
                (root / "skills" / skill / "SKILL.md").write_text(f"# {skill}\n", encoding="utf-8")

            def insert(skill: str) -> str:
                return f'sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "{skill}" / "scripts"))\n'

            scripts = root / "skills" / "user" / "scripts"
            looked_up = 'sys.path.insert(0, str(sibling_scripts("looked-up")))\n'
            (scripts / "user.py").write_text(insert("core") + insert("other") + looked_up, encoding="utf-8")
            # A regression suite runs from the source tree, where every skill is present.
            (scripts / "test_user.py").write_text(insert("suite-only"), encoding="utf-8")
            # A skill naming its own scripts directory needs no declaration.
            (root / "skills" / "core" / "scripts" / "core.py").write_text(insert("core"), encoding="utf-8")
            self.assertEqual(
                [
                    "skills/user/scripts/user.py puts looked-up's scripts on sys.path without declaring looked-up "
                    'in skill_deps; see "Paths to a skill\'s own files" in docs/adding-a-skill.md',
                    "skills/user/scripts/user.py puts other's scripts on sys.path without declaring other in "
                    'skill_deps; see "Paths to a skill\'s own files" in docs/adding-a-skill.md',
                ],
                script_dependency_problems(root),
            )

    def test_sibling_path_policy_holds_every_module_to_the_lookup(self) -> None:
        bootstrap = 'sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))\n'
        lookup = 'from skill_roots import sibling_scripts\nsys.path.insert(0, str(sibling_scripts("dep")))\n'
        hand_written = 'sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "dep" / "scripts"))\n'
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_fixture_tree(
                root,
                {
                    "skills/user/scripts/user.py": bootstrap + lookup,
                    "skills/user/scripts/test_user.py": bootstrap + lookup + hand_written,
                    # A skill may name its own scripts directory; only a sibling's goes through the lookup.
                    "skills/dep/scripts/dep.py": bootstrap + hand_written,
                    f"{REPOSITORY_SKILLS}/local/scripts/local.py": (
                        'sys.path.insert(0, str(ROOT / "skills" / "ejryan89-skill-core" / "scripts"))\n'
                        'sys.path.append(str(ROOT / "skills" / "dep" / "scripts"))\n'
                    ),
                    "tools/tool.py": "sys.path.insert(0, str(sibling_scripts(NAME)))\n",
                    "tests/suite/test_suite.py": (
                        'sys.path.insert(0, str(skill_roots.sibling_scripts("ejryan89-skill-core")))\n'
                        f"TEXT = {hand_written!r}\n"
                    ),
                    "deploy.py": 'sys.path.insert(0, str(sibling_scripts(name="dep")))\n',
                    # A fixture tree is another repository, read and never run from here.
                    "tests/fixtures/repo/skills/x/scripts/x.py": hand_written,
                },
            )
            doc = 'see "Validation" in docs/adding-a-skill.md'
            self.assertEqual(
                [
                    f"{REPOSITORY_SKILLS}/local/scripts/local.py:2 puts dep's scripts on sys.path by a hand-written "
                    f'path; put sibling_scripts("dep") from skill_roots there instead; {doc}',
                    "deploy.py:1 passes sibling_scripts a name it cannot read; pass the skill's name as one string "
                    f"literal; {doc}",
                    "skills/user/scripts/test_user.py:4 puts dep's scripts on sys.path by a hand-written path; put "
                    f'sibling_scripts("dep") from skill_roots there instead; {doc}',
                    "tests/suite/test_suite.py:1 looks up ejryan89-skill-core through sibling_scripts; the line that "
                    "puts it "
                    f"on sys.path already does; {doc}",
                    "tools/tool.py:1 passes sibling_scripts a name it cannot read; pass the skill's name as one "
                    f"string literal; {doc}",
                ],
                sibling_path_problems(root),
            )


TRIGGER_DOC = 'see "Skill evaluations" in docs/skill-evaluations.md'
MISSING_ALPHA = (
    "skills/alpha may be started by the model and has no trigger scenario under tests/fixtures/skill-evals/alpha/; "
    + TRIGGER_DOC
)


def trigger_spec(skill: str, requests: int = 3) -> dict[str, Any]:
    return {
        "skill": skill,
        "mode": "trigger",
        "requests": [f"Do the {skill} task, phrasing {number}." for number in range(1, requests + 1)],
        "near_misses": ["Do another task."],
        "unserved": ["Do what no skill does."],
    }


def trigger_tree(root: Path, scenarios: Mapping[str, object]) -> None:
    """A source tree with alpha, which the model may start, and beta, which only the user may, and these scenarios."""
    write_fixture_tree(
        root,
        {
            "skills/alpha/SKILL.md": "---\nname: alpha\ndescription: Alpha. Use it when asked.\n---\n",
            "skills/beta/SKILL.md": "---\nname: beta\ndescription: Beta.\ndisable-model-invocation: true\n---\n",
            **{
                f"tests/fixtures/skill-evals/{folder}/scenario.json": spec
                if isinstance(spec, str)
                else json.dumps(spec)
                for folder, spec in scenarios.items()
            },
        },
    )


def test_trigger_scenario_policy_passes_each_skill_the_model_may_start_holding_one(tmp_path: Path) -> None:
    # A review scenario is the evaluation's own to load, and a user-only skill needs no trigger scenario.
    trigger_tree(tmp_path, {"alpha/description": trigger_spec("alpha"), "alpha/review": {"mode": "initial"}})
    assert trigger_scenario_problems(tmp_path) == []


@pytest.mark.parametrize(
    ("scenarios", "problems"),
    [
        pytest.param({}, [MISSING_ALPHA], id="no scenario"),
        pytest.param(
            {"alpha/description": trigger_spec("alpha", requests=0)},
            [
                f"tests/fixtures/skill-evals/alpha/description holds 0 requests, fewer than 3; {TRIGGER_DOC}",
                MISSING_ALPHA,
            ],
            id="no requests",
        ),
        pytest.param(
            {"alpha/description": trigger_spec("alpha", requests=2)},
            [
                f"tests/fixtures/skill-evals/alpha/description holds 2 requests, fewer than 3; {TRIGGER_DOC}",
                MISSING_ALPHA,
            ],
            id="too few requests",
        ),
        pytest.param(
            {"alpha/description": trigger_spec("alpha"), "ghost/description": trigger_spec("ghost")},
            [
                "tests/fixtures/skill-evals/ghost/description names ghost, which is no skill under skills/; "
                + TRIGGER_DOC
            ],
            id="no such skill",
        ),
        pytest.param(
            {"alpha/description": trigger_spec("alpha"), "beta/description": trigger_spec("beta")},
            [
                "tests/fixtures/skill-evals/beta/description names beta, which sets disable-model-invocation, so no "
                f"request can start it; {TRIGGER_DOC}"
            ],
            id="user-only skill",
        ),
        pytest.param(
            {"alpha/description": trigger_spec("beta")},
            [
                'tests/fixtures/skill-evals/alpha/description names skill "beta", not its folder\'s, alpha; '
                + TRIGGER_DOC,
                MISSING_ALPHA,
            ],
            id="another folder's skill",
        ),
        pytest.param(
            {"alpha/description": {**trigger_spec("alpha"), "near_misses": []}},
            [f"tests/fixtures/skill-evals/alpha/description holds no near miss; {TRIGGER_DOC}", MISSING_ALPHA],
            id="no near miss",
        ),
        pytest.param(
            {"alpha/description": {**trigger_spec("alpha"), "unserved": []}},
            [
                "tests/fixtures/skill-evals/alpha/description holds no unserved request, a near miss no skill "
                f"serves; {TRIGGER_DOC}",
                MISSING_ALPHA,
            ],
            id="no unserved request",
        ),
        pytest.param(
            {"alpha/description": {key: value for key, value in trigger_spec("alpha").items() if key != "unserved"}},
            [
                "tests/fixtures/skill-evals/alpha/description holds no unserved request, a near miss no skill "
                f"serves; {TRIGGER_DOC}",
                MISSING_ALPHA,
            ],
            id="no unserved list",
        ),
        pytest.param(
            {"alpha/description": trigger_spec("alpha"), "alpha/broken": "{not json"},
            [
                "tests/fixtures/skill-evals/alpha/broken/scenario.json cannot be read: Expecting property name "
                "enclosed in double quotes: line 1 column 2 (char 1)"
            ],
            id="unreadable scenario",
        ),
    ],
)
def test_trigger_scenario_policy_refuses_a_missing_or_unloadable_scenario(
    scenarios: Mapping[str, object], problems: list[str], tmp_path: Path
) -> None:
    trigger_tree(tmp_path, scenarios)
    assert trigger_scenario_problems(tmp_path) == problems


def test_trigger_scenario_policy_refuses_a_scenario_nested_past_the_parser_s_depth(tmp_path: Path) -> None:
    trigger_tree(tmp_path, {"alpha/description": trigger_spec("alpha"), "alpha/deep": "[" * 100_000 + "]" * 100_000})
    problems = trigger_scenario_problems(tmp_path)
    assert len(problems) == 1, problems
    assert problems[0].startswith("tests/fixtures/skill-evals/alpha/deep/scenario.json cannot be read: "), problems


GUARD_PATH = "~/.claude/skills/ejryan89-code-review-core/scripts/review_guard.py"
PLUGIN_GUARD = (
    "os.path.join(os.environ['CLAUDE_PLUGIN_ROOT'], 'skills', 'ejryan89-code-review-core', 'scripts', "
    "'review_guard.py')"
)
HELPER_HOOKS = (
    "hooks:\n"
    "  PreToolUse:\n"
    '    - matcher: "Read|Bash"\n'
    "      hooks:\n"
    "        - type: command\n"
    "          command: >-\n"
    '            {{PYTHON}} -I -c "import os, runpy;\n'
    f"            runpy.run_path(os.path.expanduser('{GUARD_PATH}'))\"\n"
    "          timeout: 30\n"
    "          onFailure: block\n"
)
# The version each fixture plugin is built with.
VERSION = "1.0.0"
PLUGIN_SOURCES = {
    "skills/alpha/SKILL.md": "---\nname: alpha\n---\n\nRun {{PYTHON}} -B it, then start `helper`.\n",
    "skills/alpha/scripts/tool.py": "print('tool')\n",
    "skills/alpha/scripts/test_tool.py": "def test_tool():\n    pass\n",
    "agents/helper.md": f"---\nname: helper\ntools: Read\n{HELPER_HOOKS}---\n\nHelp.\n",
    ".claude-plugin/marketplace.json": json.dumps(
        {"name": "fixture", "plugins": [{"name": "suite", "description": "A suite.", "source": "./suite"}]}
    ),
}
HELPER_ARGUMENTS = f'-I -c "import os, runpy; runpy.run_path({PLUGIN_GUARD})"'
# The agent's hook as the plugin runs it in every shell: sh starts python, or python3 where it finds no python, and
# PowerShell starts python and exits with its status.
HELPER_COMMAND = (
    f"set -- \\\n$global:LASTEXITCODE = 1\nset -- \\\npython {HELPER_ARGUMENTS}\nset -- \\\nexit $LASTEXITCODE\n"
    f'p=$(command -v python); exec "${{p:-python3}}" {HELPER_ARGUMENTS}'
)
HELPER_HANDLER: dict[str, object] = {"type": "command", "command": HELPER_COMMAND, "timeout": 30, "onFailure": "block"}
PLUGIN_HOOK_FILE = {"hooks": {"PreToolUse": [{"matcher": "Read|Bash", "hooks": [HELPER_HANDLER]}]}}


def write_plugin_sources(root: Path, files: Mapping[str, str]) -> None:
    for relative, text in files.items():
        (root / relative).parent.mkdir(parents=True, exist_ok=True)
        (root / relative).write_bytes(text.encode("utf-8"))


def plugin_files() -> dict[str, bytes]:
    """The files a conforming plugin of the PLUGIN_SOURCES tree holds, written out as the assembler writes them."""
    return {
        "skills/alpha/SKILL.md": b"---\nname: alpha\n---\n\nRun python -B it, then start `suite:helper`.\n",
        "skills/alpha/scripts/tool.py": b"print('tool')\n",
        "agents/helper.md": b"---\nname: helper\ntools: Read\n---\n\nHelp.\n",
        ".claude-plugin/plugin.json": json.dumps(
            {"name": "suite", "description": "A suite.", "version": "1.0.0"}
        ).encode(),
        "hooks/hooks.json": json.dumps(PLUGIN_HOOK_FILE).encode(),
    }


def test_plugin_policy_passes_a_plugin_that_holds_its_sources_with_the_pinned_answers(tmp_path: Path) -> None:
    write_plugin_sources(tmp_path, PLUGIN_SOURCES)
    assert plugin_tree_problems(tmp_path, {"suite": plugin_files()}, VERSION) == []


@pytest.mark.parametrize(
    ("stray", "problems"),
    [
        ("skills/alpha/scripts/__pycache__/tool.cpython-311.pyc", []),
        ("skills/alpha/scripts/tool.pyc", []),
        ("skills/alpha/scripts/notes.txt", ["plugin suite: leaves out skills/alpha/scripts/notes.txt"]),
    ],
)
def test_plugin_policy_skips_bytecode_the_builder_never_reads_but_not_a_stray_file(
    stray: str, problems: list[str], tmp_path: Path
) -> None:
    write_plugin_sources(tmp_path, {**PLUGIN_SOURCES, stray: "x"})
    assert plugin_tree_problems(tmp_path, {"suite": plugin_files()}, VERSION) == problems


def test_plugin_policy_passes_an_agent_without_hooks_and_a_plugin_without_a_hooks_file(tmp_path: Path) -> None:
    write_plugin_sources(
        tmp_path, {**PLUGIN_SOURCES, "agents/helper.md": "---\nname: helper\ntools: Read\n---\n\nHelp.\n"}
    )
    files = plugin_files()
    del files["hooks/hooks.json"]
    assert plugin_tree_problems(tmp_path, {"suite": files}, VERSION) == []


def test_plugin_policy_reads_an_agents_frontmatter_and_hooks_where_yaml_ends_a_line(tmp_path: Path) -> None:
    # An agent written with lone CRs: its frontmatter takes the pinned words, and its hooks are compared with the
    # plugin's hooks file, the agent kept with each break it was written with.
    agent = f"---\nname: helper\ntools: Read\ndescription: Under {{{{REPOS_ROOT}}}}.\n{HELPER_HOOKS}---\n\nHelp.\n"
    write_plugin_sources(tmp_path, {**PLUGIN_SOURCES, "agents/helper.md": agent.replace("\n", "\r")})
    files = plugin_files()
    built = "---\nname: helper\ntools: Read\ndescription: Under your repositories root.\n---\n\nHelp.\n"
    files["agents/helper.md"] = built.replace("\n", "\r").encode()
    assert plugin_tree_problems(tmp_path, {"suite": files}, VERSION) == []


@pytest.mark.parametrize("key", ["hooks :", "hooks\t:"])
def test_plugin_policy_reads_an_agents_hooks_key_as_the_frontmatter_reader_does(key: str, tmp_path: Path) -> None:
    # The build moves the hooks of an agent whose key has blanks before its colon, so the policy expects them moved.
    agent = PLUGIN_SOURCES["agents/helper.md"].replace("hooks:\n  PreToolUse", f"{key}\n  PreToolUse")
    assert key in agent
    write_plugin_sources(tmp_path, {**PLUGIN_SOURCES, "agents/helper.md": agent})
    assert plugin_tree_problems(tmp_path, {"suite": plugin_files()}, VERSION) == []


HELPER_STOP = (
    "  Stop:\n"
    "    - hooks:\n"
    "        - type: command\n"
    "          command: >-\n"
    '            {{PYTHON}} -I -c "import os, runpy;\n'
    f"            runpy.run_path(os.path.expanduser('{GUARD_PATH}'))\"\n"
    "          timeout: 30\n"
)


@pytest.mark.parametrize(
    ("event", "matcher", "problems"),
    [
        ("SubagentStop", "^suite:helper$", []),
        (
            "SubagentStop",
            "^suite:other$",
            ['plugin suite: hooks/hooks.json holds SubagentStop: - matcher: "^suite:other$", which no agent declares'],
        ),
        # The end mark under another event, or kept as the agent's own Stop, which a plugin's hooks file runs for the
        # main session's end, is held by its event, never by the matcher's text alone.
        (
            "PreToolUse",
            "^suite:helper$",
            ['plugin suite: hooks/hooks.json holds PreToolUse: - matcher: "^suite:helper$", which no agent declares'],
        ),
        (
            "Stop",
            "^suite:helper$",
            ['plugin suite: hooks/hooks.json holds Stop: - matcher: "^suite:helper$", which no agent declares'],
        ),
        # The Stop handler under the agent's own PreToolUse event and matcher: each of its fields is one some handler
        # declares, so only the handler compared whole, without PreToolUse's onFailure, is refused.
        (
            "PreToolUse",
            "Read|Bash",
            [
                'plugin suite: hooks/hooks.json holds a PreToolUse handler for "Read|Bash" whose fields no agent '
                "declares together"
            ],
        ),
    ],
)
def test_plugin_policy_holds_an_agents_stop_hook_to_its_subagent_stop_matching_that_agent(
    tmp_path: Path, event: str, matcher: str, problems: list[str]
) -> None:
    # The plugin carries an agent's own Stop hook as SubagentStop, which runs for every subagent, so it matches the
    # agent by its namespaced type; a matcher naming any other agent, or that hook under any other event, is one no
    # agent declares.
    agent = f"---\nname: helper\ntools: Read\n{HELPER_HOOKS}{HELPER_STOP}---\n\nHelp.\n"
    write_plugin_sources(tmp_path, {**PLUGIN_SOURCES, "agents/helper.md": agent})
    files = plugin_files()
    stop = {"type": "command", "command": HELPER_COMMAND, "timeout": 30}
    hooks = {**PLUGIN_HOOK_FILE["hooks"]}
    hooks[event] = [*hooks.get(event, []), {"matcher": matcher, "hooks": [stop]}]
    files["hooks/hooks.json"] = json.dumps({"hooks": hooks}).encode()
    assert plugin_tree_problems(tmp_path, {"suite": files}, VERSION) == problems


def test_plugin_policy_refuses_a_handler_its_agent_declares_with_its_fields_in_another_order(tmp_path: Path) -> None:
    # The stated limit of `_declared_handlers`: a handler's fields are read in the order the agents write them, type,
    # command, timeout, onFailure. The agent's Stop handler written with its timeout before its command is read as no
    # handler, so the plugin's SubagentStop handler built from it is refused, though each of its fields is declared.
    command_first = HELPER_STOP.index("          command: >-\n")
    timeout = "          timeout: 30\n"
    reordered = HELPER_STOP[:command_first] + timeout + HELPER_STOP[command_first:].replace(timeout, "")
    assert reordered != HELPER_STOP
    agent = f"---\nname: helper\ntools: Read\n{HELPER_HOOKS}{reordered}---\n\nHelp.\n"
    write_plugin_sources(tmp_path, {**PLUGIN_SOURCES, "agents/helper.md": agent})
    files = plugin_files()
    stop = {"type": "command", "command": HELPER_COMMAND, "timeout": 30}
    hooks = {**PLUGIN_HOOK_FILE["hooks"], "SubagentStop": [{"matcher": "^suite:helper$", "hooks": [stop]}]}
    files["hooks/hooks.json"] = json.dumps({"hooks": hooks}).encode()
    assert plugin_tree_problems(tmp_path, {"suite": files}, VERSION) == [
        'plugin suite: hooks/hooks.json holds a SubagentStop handler for "^suite:helper$" whose fields no agent '
        "declares together"
    ]


def other_hooks(**changes: object) -> bytes:
    handler = {**HELPER_HANDLER, **changes}
    return json.dumps({"hooks": {"PreToolUse": [{"matcher": "Read|Bash", "hooks": [handler]}]}}).encode()


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"extra.txt": b"x"}, "plugin suite: extra.txt comes from no skill file or agent a deployment ships"),
        ({"tests/fixtures/x/SKILL.md": b"x"}, "plugin suite: tests/fixtures/x/SKILL.md comes from no skill file"),
        ({"skills/alpha/scripts/test_tool.py": b"x"}, "plugin suite: skills/alpha/scripts/test_tool.py comes from no"),
        ({"skills/beta/SKILL.md": b"x"}, "plugin suite: skills/beta/SKILL.md has no source file"),
        ({"skills/alpha/scripts/tool.py": b"print('other')\n"}, "plugin suite: skills/alpha/scripts/tool.py differs"),
        ({"agents/helper.md": b"Help {{HOME}}.\n"}, "plugin suite: agents/helper.md keeps a template token"),
        ({"skills/alpha/scripts/tool.py": None}, "plugin suite: leaves out skills/alpha/scripts/tool.py"),
        (
            {"skills/alpha/SKILL.md": b"---\nname: alpha\n---\n\nRun python -B it, then start `helper`.\n"},
            "plugin suite: skills/alpha/SKILL.md differs",
        ),
        (
            {
                "agents/helper.md": f"---\nname: helper\ntools: Read\n{HELPER_HOOKS}---\n\nHelp.\n".replace(
                    "{{PYTHON}}", "python"
                ).encode()
            },
            "plugin suite: agents/helper.md differs",
        ),
        (
            {".claude-plugin/plugin.json": b'{"name": "suite", "description": "Other.", "version": "1"}'},
            "differs from its marketplace",
        ),
        (
            {".claude-plugin/plugin.json": b'{"name": "suite", "description": "A suite.", "version": "9.9.9"}'},
            "differs from its marketplace",
        ),
        (
            {".claude-plugin/plugin.json": b'{"name": "other", "description": "A suite.", "version": "1.0.0"}'},
            "differs from its marketplace",
        ),
        (
            {".claude-plugin/plugin.json": b'{"name": "suite", "description": "A suite."}'},
            "differs from its marketplace",
        ),
        ({".claude-plugin/plugin.json": b"[]"}, "is no manifest of a plugin"),
        ({".claude-plugin/plugin.json": None}, "is no manifest of a plugin"),
        ({"hooks/hooks.json": None}, "its agents declare hooks, but it has no hooks/hooks.json"),
        ({"hooks/hooks.json": b"[]"}, "is not a hooks file of matchers and handlers"),
        ({"hooks/hooks.json": other_hooks(onFailure="continue")}, "holds onFailure: continue, which no agent declares"),
        ({"hooks/hooks.json": other_hooks(timeout=600)}, "holds timeout: 600, which no agent declares"),
        (
            {"hooks/hooks.json": other_hooks(command=HELPER_COMMAND.replace(PLUGIN_GUARD, f"'{GUARD_PATH}'"))},
            "holds command: >- python -I -c",
        ),
        # The hook as the plugin ran it before, which blocks every call it matches where Python is python3 alone.
        (
            {"hooks/hooks.json": other_hooks(command=f"python {HELPER_ARGUMENTS}")},
            "starts python by that name alone",
        ),
        # The shells starting Python with different arguments.
        (
            {"hooks/hooks.json": other_hooks(command=HELPER_COMMAND.replace("-I -c", "-c", 1))},
            "holds command: >- set",
        ),
    ],
)
def test_plugin_policy_refuses_what_its_sources_do_not_hold(
    change: Mapping[str, bytes | None], problem: str, tmp_path: Path
) -> None:
    write_plugin_sources(tmp_path, PLUGIN_SOURCES)
    files = plugin_files()
    for path, content in change.items():
        if content is None:
            del files[path]
        else:
            files[path] = content
    problems = plugin_tree_problems(tmp_path, {"suite": files}, VERSION)
    assert len(problems) == 1, problems
    assert problem in problems[0]


def test_plugin_policy_refuses_a_token_the_source_left_with_no_pinned_answer(tmp_path: Path) -> None:
    write_plugin_sources(tmp_path, {**PLUGIN_SOURCES, "skills/alpha/scripts/tool.py": "Root {{HOME}}.\n"})
    files = {**plugin_files(), "skills/alpha/scripts/tool.py": b"Root {{HOME}}.\n"}
    assert plugin_tree_problems(tmp_path, {"suite": files}, VERSION) == [
        "plugin suite: skills/alpha/scripts/tool.py keeps a template token"
    ]


ROOTED_SOURCE = (
    "---\nname: alpha\ndescription: Sweeps under {{REPOS_ROOT}}.\n---\n\n"
    'Run {{PYTHON}} -B it --root "{{REPOS_ROOT}}" --protected "{{REPO_CLEANUP_PROTECTED}}", then start `helper`.\n'
)
ROOTED_PLUGIN = (
    b"---\nname: alpha\ndescription: Sweeps under your repositories root.\n---\n\n"
    b'Run python -B it --root "${user_config.repos_root}" --protected "", then start `suite:helper`.\n'
)
ROOTED_OPTIONS = {
    "repos_root": {
        "type": "directory",
        "title": "Repositories root",
        "description": "The absolute path of the folder holding your git repositories, which repo-cleanup sweeps. "
        "It is used as typed.",
        "required": True,
    }
}


def rooted_manifest(**extra: object) -> bytes:
    return json.dumps({"name": "suite", "description": "A suite.", "version": "1.0.0", **extra}).encode()


@pytest.mark.parametrize(
    ("skill", "manifest", "problems"),
    [
        (ROOTED_PLUGIN, rooted_manifest(userConfig=ROOTED_OPTIONS), []),
        (
            ROOTED_PLUGIN,
            rooted_manifest(),
            ["plugin suite: .claude-plugin/plugin.json must declare userConfig for ['repos_root']"],
        ),
        (
            ROOTED_PLUGIN.replace(b"your repositories root", b"${user_config.repos_root}"),
            rooted_manifest(userConfig=ROOTED_OPTIONS),
            ["plugin suite: skills/alpha/SKILL.md differs from skills/alpha/SKILL.md"],
        ),
    ],
)
def test_plugin_policy_holds_the_repositories_root_to_a_declared_option_and_words_in_the_frontmatter(
    skill: bytes, manifest: bytes, problems: list[str], tmp_path: Path
) -> None:
    write_plugin_sources(tmp_path, {**PLUGIN_SOURCES, "skills/alpha/SKILL.md": ROOTED_SOURCE})
    files = {**plugin_files(), "skills/alpha/SKILL.md": skill, ".claude-plugin/plugin.json": manifest}
    assert plugin_tree_problems(tmp_path, {"suite": files}, VERSION) == problems


def test_plugin_policy_refuses_an_option_no_carried_skill_reads(tmp_path: Path) -> None:
    write_plugin_sources(tmp_path, PLUGIN_SOURCES)
    files = {**plugin_files(), ".claude-plugin/plugin.json": rooted_manifest(userConfig=ROOTED_OPTIONS)}
    assert plugin_tree_problems(tmp_path, {"suite": files}, VERSION) == [
        "plugin suite: .claude-plugin/plugin.json must declare userConfig for no option"
    ]


def test_plugin_policy_refuses_a_checkout_that_holds_a_plugin_manifest(tmp_path: Path) -> None:
    write_plugin_sources(tmp_path, {**PLUGIN_SOURCES, ".claude-plugin/plugin.json": "{}"})
    assert plugin_tree_problems(tmp_path, {"suite": plugin_files()}, VERSION) == [
        ".claude-plugin/plugin.json makes the checkout's skills read as a plugin's"
    ]


@pytest.mark.parametrize(
    ("readme", "problems"),
    [
        (b"# Suite\n", []),
        (b"# Other\n", ["plugin suite: README.md is not .claude-plugin/README.md"]),
        (None, ["plugin suite: README.md is not .claude-plugin/README.md"]),
    ],
)
def test_plugin_policy_holds_each_plugins_readme_to_the_sources(
    readme: bytes | None, problems: list[str], tmp_path: Path
) -> None:
    write_plugin_sources(tmp_path, {**PLUGIN_SOURCES, ".claude-plugin/README.md": "# Suite\n"})
    files = plugin_files()
    if readme is not None:
        files["README.md"] = readme
    assert plugin_tree_problems(tmp_path, {"suite": files}, VERSION) == problems


def test_plugin_policy_refuses_a_readme_the_sources_do_not_hold(tmp_path: Path) -> None:
    write_plugin_sources(tmp_path, PLUGIN_SOURCES)
    files = {**plugin_files(), "README.md": b"# Suite\n"}
    assert plugin_tree_problems(tmp_path, {"suite": files}, VERSION) == [
        "plugin suite: README.md comes from no skill file or agent a deployment ships"
    ]


REPOSITORY = "https://github.com/owner/suite"


def entry(name: str, **source: object) -> dict[str, object]:
    url = f"{REPOSITORY}/releases/download/v1.2.3/{name}.zip"
    return {"name": name, "repository": REPOSITORY, "source": {"source": "archive", "url": url, **source}}


def marketplace(tmp_path: Path, *entries: dict[str, object]) -> Path:
    (tmp_path / ".claude-plugin").mkdir()
    (tmp_path / ".claude-plugin" / "marketplace.json").write_text(
        json.dumps({"name": "m", "plugins": list(entries)}), encoding="utf-8"
    )
    return tmp_path


def test_marketplace_policy_passes_each_plugins_own_asset_of_one_release_pinned_or_not(tmp_path: Path) -> None:
    root = marketplace(tmp_path, entry("suite", sha256="a" * 64), entry("suite-extra"))
    assert marketplace_problems(root) == []


@pytest.mark.parametrize(
    ("changed", "problem"),
    [
        ({"source": "./suite"}, "marketplace entry suite: its source is not an archive at a release asset"),
        ({"source": {"source": "github", "repo": "owner/suite"}}, "is not an archive at a release asset"),
        (
            {"source": {"source": "archive", "url": f"{REPOSITORY}/releases/download/v1.2/suite.zip"}},
            "is not an archive at a release asset",
        ),
        (
            {"source": {"source": "archive", "url": f"{REPOSITORY}/releases/download/v1.2.3/other.zip"}},
            "its asset is not its own under its repository",
        ),
        ({"repository": "https://github.com/owner/other"}, "its asset is not its own under its repository"),
        ({"source": entry("suite", sha256="ABC")["source"]}, "its sha256 is not a digest"),
        ({"source": entry("suite", headers={"x": "y"})["source"]}, "holds more than an archive's url and sha256"),
    ],
)
def test_marketplace_policy_refuses_a_source_that_is_not_the_plugins_release_asset(
    changed: dict[str, object], problem: str, tmp_path: Path
) -> None:
    root = marketplace(tmp_path, {**entry("suite"), **changed})
    problems = marketplace_problems(root)
    assert len(problems) == 1, problems
    assert problem in problems[0]


def test_marketplace_policy_refuses_assets_of_two_releases(tmp_path: Path) -> None:
    other = entry("suite-extra")
    other["source"] = {"source": "archive", "url": f"{REPOSITORY}/releases/download/v1.2.4/suite-extra.zip"}
    assert marketplace_problems(marketplace(tmp_path, entry("suite"), other)) == [
        "the marketplace names assets of more than one release: v1.2.3, v1.2.4"
    ]


# A path a layout policy needs that is of another kind, or that a stat cannot examine, is named so, never as missing.
def test_a_skill_file_of_another_kind_is_named_so_never_as_no_skill_file(tmp_path: Path) -> None:
    write_fixture_tree(tmp_path, {"skills/alpha/SKILL.md/notes.md": "", "skills/beta/notes.md": ""})
    assert skill_tree_problems(tmp_path) == [
        "skills/alpha/SKILL.md is not a file",
        "skills/beta holds no SKILL.md and source.json declares no such shared asset",
    ]


HOME_IMPORT = "from executable_locator import absolute_home\n\n\n"
HOME_READ = HOME_IMPORT + "def folder():\n    return absolute_home()\n"


@pytest.mark.parametrize(
    ("text", "problems"),
    [
        pytest.param(HOME_READ + '\n\nWRITES_OUTSIDE_WORKSPACE = "the store"\n', [], id="a stated write"),
        pytest.param(HOME_READ + '\n\nHOME_READS_ALLOWED = {"folder": "only read"}\n', [], id="a sanctioned read"),
        pytest.param("import json\n", [], id="a module that never looks the home folder up"),
        pytest.param(
            HOME_READ,
            [
                "skills/alpha/scripts/run.py:5 finds the home folder, which Codex's sandbox lets no command write; "
                "state what the module writes there in WRITES_OUTSIDE_WORKSPACE, or why it only reads in "
                'HOME_READS_ALLOWED; see "Metadata" in docs/adding-a-skill.md'
            ],
            id="neither",
        ),
        pytest.param(
            'import executable_locator as e\n\nHOME = e.absolute_home()\nHOME_READS_ALLOWED = {"folder": "read"}\n',
            [
                "skills/alpha/scripts/run.py:3 finds the home folder, which Codex's sandbox lets no command write; "
                "state what the module writes there in WRITES_OUTSIDE_WORKSPACE, or why it only reads in "
                'HOME_READS_ALLOWED; see "Metadata" in docs/adding-a-skill.md',
                "skills/alpha/scripts/run.py: HOME_READS_ALLOWED allows folder, which holds nothing it sanctions; "
                "remove the entry",
            ],
            id="an aliased module, and an entry for another scope",
        ),
        pytest.param(
            HOME_READ + '\n\nWRITES_OUTSIDE_WORKSPACE = "a"\nHOME_READS_ALLOWED = {"folder": "only read"}\n',
            [
                "skills/alpha/scripts/run.py: HOME_READS_ALLOWED allows folder, which holds nothing it sanctions; "
                "remove the entry"
            ],
            id="a read sanctioned in a module that states a write",
        ),
        *(
            pytest.param(
                text,
                [
                    "skills/alpha/scripts/run.py: WRITES_OUTSIDE_WORKSPACE must be one module-level assignment of a "
                    "non-empty reason"
                ],
                id=name,
            )
            for name, text in {
                "an empty statement": 'WRITES_OUTSIDE_WORKSPACE = ""\n',
                "a statement inside a function": 'def f():\n    WRITES_OUTSIDE_WORKSPACE = "a"\n',
                "a statement made twice": 'WRITES_OUTSIDE_WORKSPACE = "a"\nWRITES_OUTSIDE_WORKSPACE = "b"\n',
            }.items()
        ),
    ],
)
def test_a_module_that_finds_the_home_folder_states_what_it_writes_there(
    tmp_path: Path, text: str, problems: list[str]
) -> None:
    write_fixture_tree(tmp_path, {"skills/alpha/scripts/run.py": text, "skills/alpha/scripts/test_run.py": HOME_READ})
    assert outside_write_problems(tmp_path) == problems


def test_the_home_policy_cannot_pass_when_it_reads_no_script(tmp_path: Path) -> None:
    (tmp_path / "skills").mkdir()
    assert outside_write_problems(tmp_path) == ["could not measure: skills/ holds no Python script"]


def test_a_capability_guide_of_another_kind_is_named_so_never_as_one_without_its_section(tmp_path: Path) -> None:
    document = runtime_support.CAPABILITY_GUIDES["codex", "sandbox-network"][0]
    (tmp_path / document).mkdir(parents=True)
    assert f"{document} is not a file, which runtime_support.CAPABILITY_GUIDES names as a guide" in (
        capability_guide_problems(tmp_path)
    )


def test_a_plugin_file_whose_source_is_of_another_kind_is_named_so_never_as_one_without_a_source(
    tmp_path: Path,
) -> None:
    write_plugin_sources(tmp_path, PLUGIN_SOURCES)
    (tmp_path / "skills" / "alpha" / "scripts" / "other.py").mkdir()
    files = {**plugin_files(), "skills/alpha/scripts/other.py": b"x"}
    assert "plugin suite: skills/alpha/scripts/other.py has a source that is not a file" in plugin_tree_problems(
        tmp_path, {"suite": files}, VERSION
    )


def test_a_skill_dir_path_a_stat_cannot_examine_is_named_so_never_as_one_that_does_not_exist(tmp_path: Path) -> None:
    write_fixture_tree(
        tmp_path,
        {
            "deploy-meta/alpha.json": "{}",
            "skills/alpha/SKILL.md": "Read ${CLAUDE_SKILL_DIR}/references/denied.md.\n",
        },
    )
    (tmp_path / "agents").mkdir()
    denied = PermissionError(13, "Permission denied")
    with mock.patch.object(file_presence, "is_there", side_effect=denied):
        problems = skill_path_problems(tmp_path)
    assert problems == [
        f"skills/alpha/SKILL.md:1 names ${{CLAUDE_SKILL_DIR}}/references/denied.md, which cannot be examined: {denied}"
    ]


def test_a_capability_guide_a_stat_cannot_examine_is_named_so_never_as_one_without_its_section(tmp_path: Path) -> None:
    document = runtime_support.CAPABILITY_GUIDES["codex", "sandbox-network"][0]
    denied = PermissionError(13, "Permission denied")
    with mock.patch.object(file_presence, "is_present", side_effect=denied):
        problems = capability_guide_problems(tmp_path)
    assert (
        f"{document} cannot be examined: Permission denied, which runtime_support.CAPABILITY_GUIDES names as a guide"
        in problems
    )


def test_a_plugin_file_whose_source_a_stat_cannot_examine_is_named_so_never_as_one_without_a_source(
    tmp_path: Path,
) -> None:
    write_plugin_sources(tmp_path, PLUGIN_SOURCES)
    source = tmp_path / "skills" / "alpha" / "scripts" / "tool.py"
    real = file_presence.is_present
    denied = PermissionError(13, "Permission denied")

    def present(path: Path, **options: bool) -> bool:
        if path == source:
            raise denied
        return real(path, **options)

    with mock.patch.object(file_presence, "is_present", side_effect=present):
        problems = plugin_tree_problems(tmp_path, {"suite": plugin_files()}, VERSION)
    assert (
        "plugin suite: skills/alpha/scripts/tool.py has a source that cannot be examined: Permission denied" in problems
    )


# The characters str.splitlines breaks a line at and text_lines, as YAML 1.2 and CommonMark, does not.
TEXT_SEPARATORS = ("\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029")

SEPARATOR = pytest.mark.parametrize("separator", TEXT_SEPARATORS, ids=lambda separator: f"U+{ord(separator):04X}")


@SEPARATOR
def test_an_embedded_program_is_a_fence_that_opens_where_commonmark_breaks_a_line(
    separator: str, tmp_path: Path
) -> None:
    program = "".join(f"echo {number}\n" for number in range(6))
    write_fixture_tree(tmp_path, {"skills/demo/SKILL.md": f"Intro{separator}```bash\n{program}"})
    assert embedded_program_problems(tmp_path) == []


@SEPARATOR
def test_a_runtime_page_statement_is_read_from_the_lines_commonmark_breaks(separator: str, tmp_path: Path) -> None:
    write_fixture_tree(
        tmp_path,
        {
            "deploy-meta/fetcher.json": json.dumps(
                {"runtime_support": {"claude-code": "full", "codex": "full", "copilot-cli": "full"}}
            ),
            "docs/copilot-support.md": (
                f"Intro{separator}```\n\n`fetcher` is `partial` lacking `sandbox-network`.\n```\n"
            ),
        },
    )
    assert runtime_page_problems(tmp_path) == [
        "could not measure: docs/codex-support.md, codex's support page, is missing",
        "docs/copilot-support.md says fetcher is partial lacking sandbox-network on copilot-cli, but its "
        'deploy-meta declares full; see "Metadata" in docs/adding-a-skill.md',
    ]


@pytest.mark.parametrize(
    ("page", "read"),
    [
        # The documents every reader of Markdown's blocks splits alike, through markdown_sections' `blocks`: a true
        # statement with no full stop, then a false one that a quote, a thematic break, or a `1.` item makes a block of
        # its own, so its sentence is read; a line numbered 2 continues the paragraph, so the sentence names two
        # levels and is no statement, written `2)` since a sentence ends at `2.`; and a statement in indented code is
        # code.
        pytest.param("`fetcher` is `full`\n> `fetcher` is `none`\n", True, id="quote"),
        pytest.param("`fetcher` is `full`\n***\n`fetcher` is `none`\n", True, id="thematic-break"),
        pytest.param("`fetcher` is `full`\n1. `fetcher` is `none`\n", True, id="item-numbered-1"),
        pytest.param("`fetcher` is `full`\n2) `fetcher` is `none`\n", False, id="line-numbered-2"),
        pytest.param("Intro.\n\n    `fetcher` is `none`\n", False, id="indented-code"),
        pytest.param("- `fetcher` is `full`\n- `fetcher` is `none`\n", True, id="list-items"),
        # A list item stays open past a blank line, so the next item, numbered 2, opens a block of its own.
        pytest.param(
            "1. `fetcher` is `full`\n\n   `fetcher` is `full`\n2) `fetcher` is `none`\n",
            True,
            id="item-after-an-item-s-paragraph",
        ),
        # changed: the single-backtick pattern this read before read ` the skill ` and ` is ` from between the spans,
        # so the sentence named no skill and was no statement.
        pytest.param("Under ``a`` the skill `fetcher` is `none`.\n", True, id="a-span-written-with-two-backticks"),
    ],
)
def test_a_runtime_page_statement_is_a_sentence_of_one_block(page: str, read: bool, tmp_path: Path) -> None:
    write_fixture_tree(
        tmp_path,
        {
            "deploy-meta/fetcher.json": json.dumps(
                {"runtime_support": {"claude-code": "full", "codex": "full", "copilot-cli": "full"}}
            ),
            "docs/codex-support.md": "",
            "docs/copilot-support.md": page,
        },
    )
    problem = (
        "docs/copilot-support.md says fetcher is none on copilot-cli, but its deploy-meta declares full; see "
        '"Metadata" in docs/adding-a-skill.md'
    )
    assert runtime_page_problems(tmp_path) == ([problem] if read else [])


@SEPARATOR
def test_a_skill_path_is_placed_on_the_line_commonmark_breaks(separator: str, tmp_path: Path) -> None:
    write_fixture_tree(
        tmp_path,
        {"deploy-meta/alpha.json": "{}", "skills/alpha/SKILL.md": f"Intro{separator}Run `scripts/run.py`.\n"},
    )
    (tmp_path / "agents").mkdir()
    assert skill_path_problems(tmp_path) == [
        "skills/alpha/SKILL.md:1 names `scripts/run.py` by a bare relative path; see "
        '"Paths to a skill\'s own files" in docs/adding-a-skill.md'
    ]


@SEPARATOR
def test_an_output_placeholder_is_placed_on_the_line_commonmark_breaks(separator: str, tmp_path: Path) -> None:
    write_fixture_tree(tmp_path, {"skills/demo/SKILL.md": f'```bash\necho{separator}tool --output "<file>"\n```\n'})
    assert output_placeholder_problems(tmp_path) == [
        f"skills/demo/SKILL.md:2 leaves --output to the agent; let the script choose and print the path; "
        f"see {WORKING_FILES_DOC}"
    ]


@pytest.mark.parametrize(
    ("supported", "expected"),
    [
        # An extension written alone in a span of two backticks is named. The single-backtick pattern this read
        # before named it too, from the single-backtick pair inside the double runs.
        pytest.param("`.bash`, `.sh`, ``.py``, and `.ps1` files", [], id="a-span-of-two-backticks"),
        # changed: the pattern read `.x` from inside the span ``.x`.py``, a false executable extension the policy
        # reported.
        pytest.param(
            "`.bash`, `.sh`, ``.x`.py``, `.py`, and `.ps1` files",
            [],
            id="a-backtick-inside-a-span-of-two",
        ),
        # changed: the pattern paired a stray backtick with the first of a double run and reported `.q`, which
        # CommonMark reads as text, since no later single backtick closes it.
        pytest.param(
            "`.bash`, `.sh`, `.py`, and `.ps1` files, not a stray `.q``x`` run",
            [],
            id="a-stray-backtick-before-a-double-run",
        ),
    ],
)
def test_the_script_languages_are_the_code_spans_commonmark_pairs(
    supported: str, expected: list[str], tmp_path: Path
) -> None:
    python = platform_support.PYTHON
    write_fixture_tree(
        tmp_path,
        {
            SKILL_GUIDE: f"A skill's executable files are Bash, Python, and PowerShell: {supported}. JavaScript and "
            "TypeScript are not: `.js`, `.mjs`, `.cjs`, `.ts`, `.psm1`, `.cmd`, and `.bat` files are rejected.\n"
        },
    )
    assert script_language_problems(tmp_path, {"bash", python, "pwsh"}) == expected


@SEPARATOR
def test_the_script_language_statement_is_one_line_as_commonmark_breaks_it(separator: str, tmp_path: Path) -> None:
    python = platform_support.PYTHON
    write_fixture_tree(
        tmp_path,
        {
            SKILL_GUIDE: "A skill's executable files are Bash, Python, and PowerShell: `.bash`, `.sh`, `.py`, and "
            f"`.ps1` files.{separator}JavaScript and TypeScript are not: `.js`, `.mjs`, `.cjs`, `.ts`, `.psm1`, "
            "`.cmd`, and `.bat` files are rejected.\n"
        },
    )
    assert script_language_problems(tmp_path, {"bash", python, "pwsh"}) == []


def test_own_needs_reads_no_sidecar_macos_writes_beside_a_script_as_a_script(tmp_path: Path) -> None:
    write_fixture_tree(
        tmp_path,
        {
            "deploy-meta/alpha.json": json.dumps({"tools": []}),
            "skills/alpha/SKILL.md": "---\nname: alpha\ndescription: Alpha.\n---\n\n# alpha\n",
            "skills/alpha/scripts/run.py": "print('alpha')\n",
        },
    )
    (tmp_path / "agents").mkdir()
    # The header, then the binary entries a real sidecar holds, which are not UTF-8.
    (tmp_path / "skills" / "alpha" / "scripts" / "._run.py").write_bytes(SIDECAR_BYTES + b"\x00\x00\xb0\xff\xfe")
    assert own_needs(tmp_path, "alpha") == set()


@pytest.mark.parametrize(
    "allowed",
    [
        pytest.param(
            '["Read", "Bash(bash \\"${CLAUDE_SKILL_DIR}/scripts/update.sh\\" *)", "Agent", "Workflow"]', id="a list"
        ),
        pytest.param('Read, Bash(bash "${CLAUDE_SKILL_DIR}/scripts/update.sh" *), Agent, Workflow', id="a scalar"),
        pytest.param("Read Agent Workflow Bash(bash scripts/update.sh *)", id="a scalar split by spaces"),
        pytest.param(
            "Bash(bash scripts/update.sh *), Agent(worker, researcher), Workflow(release)", id="each with a pattern"
        ),
        pytest.param("Bash(bash scripts/update.sh *), Task, Workflow", id="Agent's older name"),
        pytest.param("Bash(bash scripts/update.sh *), Task(Explore), Workflow", id="Agent's older name with a pattern"),
    ],
)
def test_own_needs_reads_each_grant_of_allowed_tools_in_every_form_claude_code_reads(
    tmp_path: Path, allowed: str
) -> None:
    # update-coding-agent-skills' grants: a shell grant that starts bash by its bare name, beside Agent and Workflow.
    write_fixture_tree(
        tmp_path,
        {
            "deploy-meta/alpha.json": json.dumps({"tools": []}),
            "skills/alpha/SKILL.md": (
                f"---\nname: alpha\ndescription: Alpha.\nallowed-tools: {allowed}\n---\n\n# alpha\n"
            ),
        },
    )
    (tmp_path / "agents").mkdir()
    assert own_needs(tmp_path, "alpha") == {"git-bash", "agent-delegation", "workflow"}


def test_own_needs_reads_a_null_tools_list_as_none_and_leaves_one_of_another_kind_to_the_command_policy(
    tmp_path: Path,
) -> None:
    write_fixture_tree(
        tmp_path,
        {
            "deploy-meta/alpha.json": json.dumps({"tools": None, "optional_tools": ["gh"]}),
            "deploy-meta/beta.json": json.dumps({"tools": "gh", "optional_tools": None}),
            "skills/alpha/SKILL.md": "---\nname: alpha\ndescription: Alpha.\n---\n\n# alpha\n",
            "skills/beta/SKILL.md": "---\nname: beta\ndescription: Beta.\n---\n\n# beta\n",
        },
    )
    (tmp_path / "agents").mkdir()
    assert own_needs(tmp_path, "alpha") == {"sandbox-network"}
    # The text "gh" is no list of names, so it declares no network tool, and skill_command_problems names it.
    assert own_needs(tmp_path, "beta") == set()
    assert skill_command_problems(tmp_path, {"gh"}, {"git", "python"}) == [
        "deploy-meta/beta.json tools is not a list of names, which the deployer refuses",
        "skill alpha declares tool gh but never runs it",
    ]


def test_the_skill_path_policy_reads_null_skill_deps_as_none_and_one_of_another_kind_as_none(tmp_path: Path) -> None:
    reach = '```bash\npython -B "${CLAUDE_SKILL_DIR}/../core/scripts/lib.py"\n```\n'
    write_fixture_tree(
        tmp_path,
        {
            "deploy-meta/alpha.json": json.dumps({"skill_deps": None}),
            "deploy-meta/beta.json": json.dumps({"skill_deps": "core"}),
            "deploy-meta/core.json": "{}",
            "skills/alpha/SKILL.md": reach,
            "skills/beta/SKILL.md": reach,
            "skills/core/SKILL.md": "# core\n",
            "skills/core/scripts/lib.py": "",
        },
    )
    (tmp_path / "agents").mkdir()
    assert skill_path_problems(tmp_path) == [
        "skills/alpha/SKILL.md:2 reaches ../core without declaring it in skill_deps",
        "skills/beta/SKILL.md:2 reaches ../core without declaring it in skill_deps",
    ]


# A guidance record of one Codex page and Codex's changelog, written out here rather than built from guidance_record.
SOURCES_RECORD = json.dumps(
    {
        "pages": [
            {"url": "https://example.com/codex/hooks", "subject": "codex", "governs": "hooks", "read": ["v0.1.0"]}
        ],
        "changelogs": [
            {
                "subject": "codex",
                "url": "https://raw.githubusercontent.com/example/codex/main/CHANGELOG.md",
                "format": "markdown",
                "read_through": "1.0.0",
            }
        ],
    }
)
GUIDANCE = ".claude/skills/audit-repository/references/guidance.json"
LESSON = '"A statement about another program cites its current source" in docs/lessons.md'


def unlinked(line: int, sentence: str) -> str:
    return (
        f"docs/codex-support.md:{line} states how a runtime behaves with no link in its block to a page {GUIDANCE} "
        f"lists: {sentence!r}; link the runtime's page that says so, or name the sentence in UNSOURCED_STATEMENTS "
        f"with why it needs none; see {LESSON}"
    )


def write_sources_fixture(root: Path, page: str) -> None:
    write_fixture_tree(root, {GUIDANCE: SOURCES_RECORD, "docs/codex-support.md": page})


@pytest.fixture
def no_exemptions() -> Iterator[None]:
    """The repository's UNSOURCED_STATEMENTS left out: a fixture page holds none of the sentences they name."""
    with mock.patch.dict(skill_layout.UNSOURCED_STATEMENTS, clear=True):
        yield


@pytest.mark.usefixtures("no_exemptions")
def test_a_runtime_statement_with_no_link_in_its_block_fails_and_one_beside_a_recorded_page_passes(
    tmp_path: Path,
) -> None:
    write_sources_fixture(
        tmp_path,
        "# Codex support\n\n"
        "Codex runs hooks. A hook that fails lets the call through.\n\n"
        "Codex runs hooks ([Hooks](https://example.com/codex/hooks#events)).\n\n"
        "- Codex lists every release\n  in its [changelog](https://raw.githubusercontent.com/example/codex/refs/heads/main/CHANGELOG.md).\n"
        "- `codex exec` uses a read-only sandbox.\n",
    )
    assert runtime_statement_source_problems(tmp_path) == [
        "docs/codex-support.md:3 states how a runtime behaves with no link in its block to a page .claude/skills/"
        "audit-repository/references/guidance.json lists: 'Codex runs hooks.'; link the runtime's page that says so, "
        'or name the sentence in UNSOURCED_STATEMENTS with why it needs none; see "A statement about another program '
        'cites its current source" in docs/lessons.md',
        unlinked(9, "- `codex exec` uses a read-only sandbox."),
    ]


@pytest.mark.usefixtures("no_exemptions")
def test_a_runtime_statement_whose_block_links_a_page_the_record_does_not_list_fails(tmp_path: Path) -> None:
    write_sources_fixture(
        tmp_path,
        "Codex runs hooks ([Hooks](https://example.com/codex/hooks), [blog](https://example.com/blog#hooks)).\n\n"
        "Codex runs rules ([Design](design.md)).\n",
    )
    assert runtime_statement_source_problems(tmp_path) == [
        "docs/codex-support.md:1 states how a runtime behaves and its block links https://example.com/blog, which "
        f"{GUIDANCE} does not list: 'Codex runs hooks ([Hooks](https://example.com/codex/hooks), "
        "[blog](https://example.com/blog#hooks)).'; add the page to the record or link the page it lists; see "
        f"{LESSON}",
        unlinked(3, "Codex runs rules ([Design](design.md))."),
    ]


@pytest.mark.parametrize(
    ("sentence", "statement"),
    [
        pytest.param("Codex looks for skills under HOME.", True, id="name-and-verb"),
        pytest.param("Codex CLI has no command that lists skills.", True, id="title-and-auxiliary"),
        pytest.param("GitHub Copilot CLI reads skills in one order.", True, id="github-title"),
        pytest.param("Claude Code blocks the call.", True, id="claude-code"),
        pytest.param("The adapters land where Codex never looks.", True, id="one-adverb"),
        pytest.param("Codex's sandbox cannot start either kind.", True, id="possessive-and-one-word"),
        pytest.param("`copilot -p` does not expand the prompt.", True, id="runtime-command"),
        pytest.param("It fails on Copilot CLI as before.", False, id="not-a-verb"),
        pytest.param("The tested Copilot CLI versions are in the README.", False, id="plural-noun"),
        pytest.param("The skills' scripts run in Codex's sandbox.", False, id="no-verb-after"),
        pytest.param("`python deploy.py verify` checks Codex.", False, id="other-code-span"),
        pytest.param("See [Codex runs hooks](https://example.com/x) for more.", False, id="link-text"),
        pytest.param("`codex` is the name.", True, id="the-program-alone"),
        pytest.param("The canary reaches Copilot only through `copilot -p`.", False, id="adverb-without-verb"),
        pytest.param("Prefer the codex runs here.", False, id="lower-case-name"),
        pytest.param("No Codex sandbox can start a packaged app.", True, id="one-word-of-the-subject"),
        pytest.param("A headless `copilot -p` session cannot ask.", True, id="a-runtime-command-and-one-word"),
        pytest.param("`verify` starts Copilot with arguments the repository writes.", False, id="a-word-that-ends-it"),
        pytest.param("The tested Copilot CLI versions are in the README.", False, id="a-plural-then-a-verb"),
        pytest.param("Codex CLI before 0.88.0 does not say.", False, id="more-than-one-word"),
    ],
)
@pytest.mark.usefixtures("no_exemptions")
def test_a_runtime_statement_is_a_runtimes_name_then_a_finite_verb(
    sentence: str, statement: bool, tmp_path: Path
) -> None:
    write_sources_fixture(tmp_path, f"Codex runs hooks ([Hooks](https://example.com/codex/hooks)).\n\n{sentence}\n")
    assert runtime_statement_source_problems(tmp_path) == ([unlinked(3, sentence)] if statement else [])


def test_an_unsourced_statement_named_with_its_reason_passes_and_a_stale_entry_fails(tmp_path: Path) -> None:
    write_sources_fixture(tmp_path, "Codex runs hooks.\n\nCodex runs rules.\n")
    exempt = {
        ("docs/codex-support.md", "Codex runs hooks."): "observed by deploy.py verify",
        ("docs/codex-support.md", "Codex runs agents."): "no longer on the page",
    }
    with mock.patch.dict(skill_layout.UNSOURCED_STATEMENTS, exempt, clear=True):
        assert runtime_statement_source_problems(tmp_path) == [
            unlinked(3, "Codex runs rules."),
            "UNSOURCED_STATEMENTS names 'Codex runs agents.', which docs/codex-support.md does not hold as a sentence "
            "stating how a runtime behaves; remove the entry",
        ]


@pytest.mark.usefixtures("no_exemptions")
def test_the_runtime_statement_policy_reports_an_unreadable_record_and_pages_with_no_statement(tmp_path: Path) -> None:
    write_fixture_tree(tmp_path, {"docs/codex-support.md": "Codex runs hooks.\n"})
    assert runtime_statement_source_problems(tmp_path) == [
        "cannot read the sources the runtime support pages may link: no guidance record at "
        f"{(tmp_path / GUIDANCE).as_posix()}"
    ]
    write_sources_fixture(tmp_path, "Codex support.\n\n```text\nCodex runs hooks.\n```\n")
    assert runtime_statement_source_problems(tmp_path) == [
        "could not measure: no sentence of docs/codex-support.md, docs/copilot-support.md, docs/installation.md "
        "states how a runtime behaves, so none was held to its source"
    ]


@pytest.mark.usefixtures("no_exemptions")
def test_the_installation_guide_s_runtime_statements_are_held_to_a_recorded_source(tmp_path: Path) -> None:
    write_fixture_tree(
        tmp_path,
        {
            GUIDANCE: SOURCES_RECORD,
            "docs/installation.md": "# Installation\n\n"
            "Codex runs hooks.\n\n"
            "Codex runs rules ([Hooks](https://example.com/codex/hooks)).\n",
        },
    )
    assert runtime_statement_source_problems(tmp_path) == [
        f"docs/installation.md:3 states how a runtime behaves with no link in its block to a page {GUIDANCE} lists: "
        "'Codex runs hooks.'; link the runtime's page that says so, or name the sentence in UNSOURCED_STATEMENTS "
        f"with why it needs none; see {LESSON}"
    ]


@pytest.mark.parametrize(
    ("sentence", "read"),
    [
        pytest.param("| Codex | Codex runs hooks. |", False, id="a-table-row"),
        pytest.param("The deployer keeps the adapters where Codex never looks.", False, id="the-deployer"),
        pytest.param("- The deployer keeps the adapters where Codex never looks.", False, id="the-deployer-in-an-item"),
        pytest.param("`python deploy.py check` reports Codex as it finds it.", False, id="a-deploy-py-command-line"),
        pytest.param("`python3 deploy.py` reads what Codex lists.", False, id="python3-deploy-py"),
        pytest.param("`verify` exits 1 when Codex fails.", False, id="verify"),
        pytest.param("`check` reports what Codex runs.", False, id="check"),
        pytest.param("When Codex runs, the deployer waits.", True, id="the-deployer-after-the-start"),
        pytest.param("The `codex sandbox` line reports the mode.", True, id="a-check-line-s-name"),
        pytest.param("`deploy.py check` reports what Codex runs.", True, id="deploy-py-without-python"),
        pytest.param("`check --all` reports what Codex runs.", True, id="check-with-arguments"),
        pytest.param("The deployer's copy is what Codex reads.", True, id="the-deployer-s"),
    ],
)
@pytest.mark.usefixtures("no_exemptions")
def test_a_table_row_and_a_sentence_whose_subject_is_the_deployer_are_left_unread(
    sentence: str, read: bool, tmp_path: Path
) -> None:
    # Leaving these out is a heuristic, as the policy's limits say: the first deployer sentence's main claim is about
    # Codex, and it is left unread all the same.
    page = f"Codex runs hooks ([Hooks](https://example.com/codex/hooks)).\n\n{sentence}\n"
    for name in ("docs/codex-support.md", "docs/installation.md"):
        with tempfile.TemporaryDirectory(dir=tmp_path) as temporary:
            root = Path(temporary)
            write_fixture_tree(root, {GUIDANCE: SOURCES_RECORD, name: page})
            problems = runtime_statement_source_problems(root)
            assert [problem.split(" ", 1)[0] for problem in problems] == ([f"{name}:3"] if read else []), problems


def test_a_support_page_the_readme_does_not_link_is_reported() -> None:
    linked = "| [Codex support](docs/codex-support.md) |\n| [Copilot support](docs/copilot-support.md) |\n"
    assert unlinked_runtime_pages(linked) == []
    # A page named in text alone is not linked.
    named = linked.replace("[Copilot support](docs/copilot-support.md)", "docs/copilot-support.md")
    assert unlinked_runtime_pages(named) == ["README.md does not link docs/copilot-support.md"]


def test_each_runtimes_support_page_is_the_one_verify_names() -> None:
    # A reader who follows verify's line and the policy that holds a page to the metadata read the same page.
    assert skill_layout.RUNTIME_PAGES is verify.SUPPORT


def test_the_runtime_page_policy_reads_no_skill_support_in_the_installation_guide(tmp_path: Path) -> None:
    # runtime_page_problems reads RUNTIME_PAGES as one page per runtime; the installation guide is no runtime's page,
    # so a skill's level stated there is not compared with its metadata.
    write_fixture_tree(
        tmp_path,
        {
            "deploy-meta/fetcher.json": json.dumps(
                {"runtime_support": {"claude-code": "full", "codex": "full", "copilot-cli": "full"}}
            ),
            "docs/codex-support.md": "",
            "docs/copilot-support.md": "",
            "docs/installation.md": "`fetcher` is `none`.\n",
        },
    )
    assert runtime_page_problems(tmp_path) == []


def test_the_runtime_programs_a_code_span_may_start_are_each_runtimes_command() -> None:
    # Derived from the deployer's tool catalogue by leaving Git out, so pinned against each runtime's own command.
    assert {"claude", "codex", "copilot"} == skill_layout.RUNTIME_PROGRAMS


def test_the_script_dependency_policy_says_so_when_the_declared_skills_hold_no_script(tmp_path: Path) -> None:
    line = "no skill script was read, so the script dependency policy could not judge anything"
    alpha = {"skills/alpha/SKILL.md": "# alpha\n", "skills/alpha/scripts/test_run.py": "x = 1\n"}
    write_fixture_tree(tmp_path, {**alpha, "deploy-meta/alpha.json": "{}"})
    assert script_dependency_problems(tmp_path) == [line]
    write_fixture_tree(tmp_path, {"deploy-meta/alpha.json": '{"skill_deps": "beta"}'})
    assert script_dependency_problems(tmp_path) == [
        "deploy-meta/alpha.json skill_deps is not a list of names, which the deployer refuses",
        line,
    ]


def test_the_sibling_path_policy_says_so_when_it_reads_no_module(tmp_path: Path) -> None:
    write_fixture_tree(tmp_path, {"tests/fixtures/run.py": "x = 1\n", "tools/run.sh": "x=1\n"})
    assert sibling_path_problems(tmp_path) == [
        "no module this policy reads was read, so the sibling path policy could not judge anything"
    ]
