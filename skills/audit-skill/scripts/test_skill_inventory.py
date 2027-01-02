from __future__ import annotations

import ast
import errno
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack, contextmanager, redirect_stderr, redirect_stdout
from functools import partial
from itertools import combinations_with_replacement, pairwise, permutations
from pathlib import Path
from typing import Any, NoReturn, override
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import check_provenance
import command_wrappers
import dotnet_solution
import exit_calls
import exit_constants
import git_subcommands
import markdown_sections
import nesting_depth
import powershell_commands
import skill_inventory
import skill_menu
import text_lines as line_reading
import tree_reader
from file_presence import NotAFile
from flat_text import single_line
from git_client import GitClient, GitError, GitResult
from path_containment import resolved_path, within
from test_pattern_shapes import assert_known_shapes, assert_matched_alike, short_texts
from test_permission_denial import makes_file_links
from test_powershell_commands import unhurried
from test_steps_in_proportion import assert_steps_in_proportion, derived_bound
from test_text_reading import LINE_HELPERS, assert_reads_per_character
from text_lines import text_lines

# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = pytest.mark.skipif(not makes_file_links(), reason="Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "LINKABLE leaves out a test that makes a symbolic link where "
    "test_permission_denial.makes_file_links finds that Windows withholds the privilege it needs",
}


@pytest.fixture(autouse=True, scope="module")
def unhurried_reads() -> Iterator[None]:
    """Every pwsh read the suite makes waits as long as the runner lets the suite run, never the module's deadline."""
    with unhurried():
        yield


SCRIPT = Path(__file__).resolve().parent / "skill_inventory.py"


def write(path: Path, text: str | bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
    return path


def run(*arguments: str) -> tuple[int, list[str], str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = skill_inventory.main(list(arguments))
    return code, stdout.getvalue().splitlines(), stderr.getvalue()


def git(*arguments: str) -> None:
    subprocess.run(["git", *arguments], check=True, capture_output=True)


def execute(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *arguments], capture_output=True, text=True, encoding="utf-8", check=False
    )


class TemporaryTestCase(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(self._temporary.name).resolve()

    @override
    def tearDown(self) -> None:
        self._temporary.cleanup()


class LocateTests(TemporaryTestCase):
    @override
    def setUp(self) -> None:
        super().setUp()
        self.home = self.root / "home with space"
        self.repo = self.root / "repo"
        self.user_skills = self.home / ".claude" / "skills"

    def locate(self, name: str, *extra: str) -> tuple[int, list[str], str]:
        return run("locate", name, "--home", str(self.home), *extra)

    def test_single_user_skill_reports_file_directory_and_scope(self) -> None:
        skill = write(self.user_skills / "alpha" / "SKILL.md", "x")
        code, lines, _ = self.locate("alpha", "--repo", str(self.repo))
        self.assertEqual(0, code)
        self.assertEqual(
            [
                f"REPO {self.repo.as_posix()}",
                f"SKILL_FILE {skill.as_posix()}",
                f"SKILL_DIR {skill.parent.as_posix()}",
                "SCOPE user",
            ],
            lines,
        )

    def test_step_1_passes_the_skill_a_request_names_since_locate_refuses_the_request(self) -> None:
        # What a session that starts the skill for a user's question passes as its argument.
        write(self.user_skills / "alpha" / "SKILL.md", "x")
        for request in (
            "What does the alpha skill cost to run?",
            "alpha: why is it slow?",
            "alpha, check before I ship",
        ):
            with self.subTest(request):
                code, lines, _ = self.locate(request)
                self.assertEqual((1, True), (code, lines[-1].startswith("FAILED ")), lines)
        self.assertEqual(0, self.locate("alpha")[0])
        body = (Path(__file__).resolve().parents[1] / "SKILL.md").read_text(encoding="utf-8")
        step = body.partition("## Step 1 ")[2].partition("## Step 2 ")[0]
        self.assertIn("For a request in words, such as `alpha: why is it slow?`, pass only the name", step)
        # Codex and Copilot CLI read the skill through its adapter, which fills no placeholder in.
        self.assertNotIn("$ARGUMENTS", body)
        self.assertIn("When the user named no skill, ask which one to audit", step)

    def test_a_skill_at_a_path_a_line_cannot_print_as_it_is_fails_naming_it(self) -> None:
        # Every later command takes SKILL_FILE and SKILL_DIR as printed, which would name another folder.
        homes = ["zero" + chr(0x200D) + "width", "hangul" + chr(0x3164) + "filler", "word" + chr(0x2060) + "joiner"]
        if sys.platform != "win32":  # Windows names no folder that holds a tab.
            homes.append("tab" + chr(9) + "home")
        for home in homes:
            with self.subTest(home=ascii(home)):
                self.home = self.root / home
                skill = write(self.home / ".claude" / "skills" / "alpha" / "SKILL.md", "x")
                code, lines, errors = self.locate("alpha", "--repo", str(self.repo))
                self.assertEqual((1, ""), (code, errors))
                self.assertEqual(
                    [
                        single_line(
                            f"FAILED the skill's path {skill.as_posix()!r} holds a character a line shows only as a "
                            "space or an escape, or ends in whitespace a line drops, so the path printed would name "
                            "another folder; audit a copy at another path"
                        )
                    ],
                    lines,
                )

    def test_a_skill_at_a_path_double_quotes_do_not_keep_fails_naming_the_character(self) -> None:
        # Every later command takes SKILL_FILE and SKILL_DIR inside double quotes, where a shell would run `$(...)`.
        self.home = self.root / "home$(mkdir pwned)"
        skill = write(self.home / ".claude" / "skills" / "alpha" / "SKILL.md", "x")
        code, lines, errors = self.locate("alpha", "--repo", str(self.repo))
        self.assertEqual((1, ""), (code, errors))
        self.assertEqual(
            [
                f"FAILED the skill's path {skill.as_posix()!r} holds a dollar sign, which a command cannot pass back "
                "in double quotes, so the path printed would name another folder; audit a copy at another path"
            ],
            lines,
        )

    def test_the_default_home_is_the_users_and_a_relative_one_fails_by_its_variable(self) -> None:
        # The default was Path.home(), which reads a relative profile folder as given, so a skill was looked for
        # under the working directory.
        skill = write(self.user_skills / "alpha" / "SKILL.md", "x")
        with mock.patch.object(Path, "home", return_value=self.home):
            code, lines, _ = run("locate", "alpha", "--repo", str(self.repo))
        self.assertEqual((0, f"SKILL_FILE {skill.as_posix()}"), (code, lines[1]))
        with mock.patch.object(Path, "home", return_value=Path("relative home")):
            code, lines, _ = run("locate", "alpha", "--repo", str(self.repo))
        self.assertEqual(1, code)
        self.assertRegex(lines[-1], r"^FAILED [A-Z]+ is 'relative home', which is not an absolute path; pass --home$")

    def test_project_skill_found_through_the_current_git_root(self) -> None:
        git("init", "-q", str(self.repo))
        skill = write(self.repo / ".agents" / "skills" / "alpha" / "SKILL.md", "x")
        (self.repo / "nested").mkdir()
        completed = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "locate", "alpha", "--home", str(self.home)],
            cwd=self.repo / "nested",
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(0, completed.returncode, completed.stderr)
        lines = completed.stdout.splitlines()
        self.assertEqual(f"SKILL_FILE {skill.as_posix()}", lines[1])
        self.assertEqual("SCOPE project-agents", lines[3])

    def test_a_checkout_git_cannot_read_fails_naming_git_instead_of_searching_no_repository(self) -> None:
        git("init", "-q", str(self.repo))
        write(self.user_skills / "alpha" / "SKILL.md", "x")
        (self.repo / ".git" / "config").write_text("[core\nbogus\n", encoding="utf-8")
        completed = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "locate", "alpha", "--home", str(self.home)],
            cwd=self.repo,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(1, completed.returncode, completed.stderr)
        lines = completed.stdout.splitlines()
        self.assertEqual(1, len(lines), lines)
        self.assertTrue(lines[0].startswith(f"FAILED git could not read the checkout at {self.repo.as_posix()}"))
        self.assertIn("bad config line 1", lines[0])

    def test_the_same_file_reached_through_two_roots_counts_once(self) -> None:
        skill = write(self.user_skills / "alpha" / "SKILL.md", "x")
        code, lines, _ = self.locate("alpha", "--repo", str(self.home))
        self.assertEqual(0, code)
        self.assertIn(f"SKILL_FILE {skill.as_posix()}", lines)

    def test_two_distinct_copies_are_ambiguous(self) -> None:
        user = write(self.user_skills / "alpha" / "SKILL.md", "x")
        project = write(self.repo / ".claude" / "skills" / "alpha" / "SKILL.md", "y")
        code, lines, _ = self.locate("alpha", "--repo", str(self.repo))
        self.assertEqual(1, code)
        self.assertEqual(
            [
                f"AMBIGUOUS user {user.as_posix()}",
                f"AMBIGUOUS project-claude {project.as_posix()}",
                f"STOP ambiguous skill name 'alpha' — found at: {user.as_posix()}, {project.as_posix()}."
                " Rename one or delete the duplicate.",
            ],
            lines[1:],
        )

    def test_the_stop_naming_two_copies_reads_each_path_as_one(self) -> None:
        # A copy whose path holds ", " is quoted on the STOP line, so it never reads as two paths.
        self.repo = self.root / "repo, two"
        user = write(self.user_skills / "alpha" / "SKILL.md", "x")
        project = write(self.repo / ".claude" / "skills" / "alpha" / "SKILL.md", "y")
        code, lines, _ = self.locate("alpha", "--repo", str(self.repo))
        self.assertEqual(1, code)
        self.assertEqual(
            f"STOP ambiguous skill name 'alpha' — found at: {user.as_posix()}, \"{project.as_posix()}\"."
            " Rename one or delete the duplicate.",
            lines[-1],
        )

    def test_a_shim_that_points_to_the_project_skill_is_that_skill(self) -> None:
        pointer = "Read and follow `../../../.claude/skills/alpha/SKILL.md` as the authoritative workflow.\n"
        write(self.repo / ".agents" / "skills" / "alpha" / "SKILL.md", pointer)
        project = write(self.repo / ".claude" / "skills" / "alpha" / "SKILL.md", "y")
        code, lines, _ = self.locate("alpha", "--repo", str(self.repo))
        self.assertEqual(0, code)
        self.assertEqual([f"SKILL_FILE {project.as_posix()}", "SCOPE project-claude"], [lines[1], lines[3]])

    def test_a_project_agents_copy_that_points_elsewhere_stays_ambiguous(self) -> None:
        pointer = "Read and follow `../../../.claude/skills/beta/SKILL.md` as the authoritative workflow.\n"
        agents = write(self.repo / ".agents" / "skills" / "alpha" / "SKILL.md", pointer)
        project = write(self.repo / ".claude" / "skills" / "alpha" / "SKILL.md", "y")
        code, lines, _ = self.locate("alpha", "--repo", str(self.repo))
        self.assertEqual(1, code)
        self.assertEqual(
            [f"AMBIGUOUS project-agents {agents.as_posix()}", f"AMBIGUOUS project-claude {project.as_posix()}"],
            lines[1:3],
        )
        self.assertTrue(lines[3].startswith("STOP ambiguous skill name 'alpha'"))

    def source_skill(self, name: str) -> Path:
        write(self.repo / "deploy-meta" / f"{name}.json", "{}")
        return write(self.repo / "skills" / name / "SKILL.md", "source")

    def test_source_skill_found_in_a_repository_with_its_metadata(self) -> None:
        skill = self.source_skill("alpha")
        code, lines, _ = self.locate("alpha", "--repo", str(self.repo))
        self.assertEqual(0, code)
        self.assertEqual(
            [
                f"REPO {self.repo.as_posix()}",
                f"SKILL_FILE {skill.as_posix()}",
                f"SKILL_DIR {skill.parent.as_posix()}",
                "SCOPE source",
            ],
            lines,
        )

    def test_source_skill_is_preferred_over_the_deployed_user_copy(self) -> None:
        write(self.user_skills / "alpha" / "SKILL.md", "deployed")
        skill = self.source_skill("alpha")
        code, lines, _ = self.locate("alpha", "--repo", str(self.repo))
        self.assertEqual(0, code)
        self.assertEqual([f"SKILL_FILE {skill.as_posix()}", "SCOPE source"], [lines[1], lines[3]])

    def test_skills_folder_without_metadata_is_not_a_source(self) -> None:
        user = write(self.user_skills / "alpha" / "SKILL.md", "deployed")
        write(self.repo / "skills" / "alpha" / "SKILL.md", "not a source skill")
        write(self.repo / "deploy-meta" / "beta.json", "{}")
        code, lines, _ = self.locate("alpha", "--repo", str(self.repo))
        self.assertEqual(0, code)
        self.assertEqual([f"SKILL_FILE {user.as_posix()}", "SCOPE user"], [lines[1], lines[3]])

    def test_source_skill_and_a_project_skill_stay_ambiguous(self) -> None:
        source = self.source_skill("alpha")
        write(self.user_skills / "alpha" / "SKILL.md", "deployed")
        project = write(self.repo / ".claude" / "skills" / "alpha" / "SKILL.md", "y")
        code, lines, _ = self.locate("alpha", "--repo", str(self.repo))
        self.assertEqual(1, code)
        self.assertEqual(
            [f"AMBIGUOUS project-claude {project.as_posix()}", f"AMBIGUOUS source {source.as_posix()}"], lines[1:3]
        )
        self.assertTrue(lines[3].startswith("STOP ambiguous skill name 'alpha'"))

    def test_missing_skill_lists_available_source_skills(self) -> None:
        self.source_skill("alpha")
        write(self.repo / "skills" / "shared-asset" / "SKILL.md", "x")
        code, lines, _ = self.locate("missing", "--repo", str(self.repo))
        self.assertEqual(1, code)
        self.assertEqual(
            [
                "NOT_FOUND missing",
                "AVAILABLE source alpha",
                "STOP skill 'missing' not found. Available skills: source: alpha",
            ],
            lines[1:],
        )

    def test_an_available_skill_whose_folder_holds_the_separator_reads_as_one_skill(self) -> None:
        write(self.user_skills / "a, b" / "SKILL.md", "x")
        write(self.user_skills / "c" / "SKILL.md", "x")
        code, lines, _ = self.locate("missing", "--repo", str(self.repo))
        self.assertEqual(1, code)
        self.assertEqual("STOP skill 'missing' not found. Available skills: user: \"a, b\", c", lines[-1])

    def test_missing_skill_lists_available_skills_per_scope(self) -> None:
        write(self.user_skills / "Beta" / "SKILL.md", "x")
        write(self.user_skills / "alpha" / "SKILL.md", "x")
        (self.user_skills / "empty").mkdir()
        write(self.repo / ".agents" / "skills" / "gamma" / "SKILL.md", "x")
        code, lines, _ = self.locate("missing", "--repo", str(self.repo))
        self.assertEqual(1, code)
        self.assertEqual(
            [
                "NOT_FOUND missing",
                "AVAILABLE user alpha",
                "AVAILABLE user Beta",
                "AVAILABLE project-agents gamma",
                "STOP skill 'missing' not found. Available skills: user: alpha, Beta / project-agents: gamma",
            ],
            lines[1:],
        )

    def test_an_empty_name_and_no_name_both_stop_with_the_usage_and_search_nothing(self) -> None:
        # OPTION_DEFAULT_ALLOWED's reason for locate's name: an empty name is the name left out, never a search.
        write(self.user_skills / "alpha" / "SKILL.md", "x")
        for name in (("",), (" ",), ()):
            with self.subTest(name=name), mock.patch.object(skill_inventory, "search_roots") as searched:
                code, lines, _ = run("locate", *name, "--home", str(self.home), "--repo", str(self.repo))
                self.assertEqual((1, [f"STOP {skill_inventory.USAGE}"]), (code, lines))
                searched.assert_not_called()

    def test_the_stop_line_names_every_scope_as_locate_prints_it(self) -> None:
        write(self.user_skills / "alpha" / "SKILL.md", "x")
        write(self.repo / ".agents" / "skills" / "beta" / "SKILL.md", "x")
        write(self.repo / ".claude" / "skills" / "gamma" / "SKILL.md", "x")
        write(self.repo / ".claude" / "skills" / "delta" / "SKILL.md", "x")
        self.source_skill("epsilon")
        code, lines, _ = self.locate("missing", "--repo", str(self.repo))
        self.assertEqual(1, code)
        self.assertEqual(
            "STOP skill 'missing' not found. Available skills: user: alpha / project-agents: beta"
            " / project-claude: delta, gamma / source: epsilon",
            lines[-1],
        )

    def test_outside_a_repository_only_the_user_scope_is_searched(self) -> None:
        write(self.root / ".claude" / "skills" / "alpha" / "SKILL.md", "x")
        lines = skill_inventory.locate("alpha", self.home, None)
        self.assertEqual(
            ["REPO none", "NOT_FOUND alpha", "STOP skill 'alpha' not found. Available skills: none"], lines
        )

    def test_an_empty_name_stops_with_the_usage_line(self) -> None:
        for arguments in (("",), ("  ",), ()):
            with self.subTest(arguments=arguments):
                code, lines, error = run("locate", *arguments, "--home", str(self.home), "--repo", str(self.repo))
                self.assertEqual((1, ""), (code, error))
                self.assertEqual(
                    ["STOP usage: audit-skill SKILL [PLUGIN_DIR], where SKILL is a skill's name or <plugin>:<name>"],
                    lines,
                )

    def test_invalid_names_are_rejected(self) -> None:
        for name in ("../alpha", "a/b", "a:b:c", "plug/in:alpha"):
            with self.subTest(name=name):
                code, lines, error = self.locate(name)
                self.assertEqual((1, ""), (code, error))
                self.assertEqual(1, len(lines))
                self.assertTrue(lines[0].startswith("FAILED invalid skill name"))

    def test_git_toplevel_finds_the_root_or_nothing(self) -> None:
        git("init", "-q", str(self.repo))
        (self.repo / "sub").mkdir()
        toplevel = skill_inventory.git_toplevel(self.repo / "sub")
        if toplevel is None:
            self.fail("a subdirectory of a repository has a top level")
        self.assertEqual(self.repo, toplevel.resolve())
        plain = self.root / "plain"
        plain.mkdir()
        with mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": str(self.root)}):
            self.assertIsNone(skill_inventory.git_toplevel(plain))

    def test_git_that_cannot_run_finish_or_read_the_checkout_is_named(self) -> None:
        def stalled(command: Sequence[str], timeout: float) -> GitResult:
            raise GitError("git did not finish within 300 seconds", kind="timeout")

        def dubious(command: Sequence[str], timeout: float) -> GitResult:
            return GitResult(128, "", "fatal: detected dubious ownership in repository at 'C:/work/repo'\n")

        for runner, reason in ((stalled, "did not finish"), (dubious, "dubious ownership")):
            with self.subTest(reason), self.assertRaises(skill_inventory.InputError) as context:
                skill_inventory.git_toplevel(self.root, GitClient(runner))
            self.assertIn(f"git could not read the checkout at {self.root.as_posix()}", str(context.exception))
            self.assertIn(reason, str(context.exception))

    def test_the_top_level_is_the_absolute_path_git_answers(self) -> None:
        answers = {
            "a path": (GitResult(0, "C:/work/repo with space\n", ""), Path("C:/work/repo with space")),
            "no repository": (GitResult(128, "", "fatal: not a git repository"), None),
        }
        for case, (answer, expected) in answers.items():
            commands: list[list[str]] = []

            def answering(
                command: Sequence[str],
                timeout: float,
                *,
                answer: GitResult = answer,
                commands: list[list[str]] = commands,
            ) -> GitResult:
                commands.append(list(command))
                return answer

            with self.subTest(case=case):
                self.assertEqual(expected, skill_inventory.git_toplevel(self.root, GitClient(answering)))
                self.assertEqual(
                    [["git", "-C", str(self.root), "rev-parse", "--path-format=absolute", "--show-toplevel"]],
                    commands,
                )


class InventoryTests(TemporaryTestCase):
    def inventory(self) -> list[str]:
        code, lines, error = run("inventory", str(self.root))
        self.assertEqual(0, code, error)
        return lines

    def test_files_are_classified_sized_and_estimated(self) -> None:
        # prose: "---\n" "name: x\n" "---\n" "abcd\n" = 21 chars; code: "```bash\n" "ls\n" "```\n" = 15 chars.
        write(self.root / "SKILL.md", "---\nname: x\n---\nabcd\n```bash\nls\n```\n")
        write(self.root / "scripts" / "run.py", "x = 1\n")
        write(self.root / "docs" / "guide.md", "12345678\n")
        write(self.root / "data.json", "{}\n")
        write(self.root / "logo.png", b"\x89PNG\0\x01")
        write(self.root / "scripts" / "__pycache__" / "run.pyc", b"\0")
        self.assertEqual(
            [
                "FILE data 3 1 data.json",
                "FILE doc 9 3 docs/guide.md",
                "FILE data 6 0 logo.png",
                "FILE helper 6 2 scripts/run.py",
                "FILE main 36 11 SKILL.md",
                "TOTAL main 1 36 11",
                "TOTAL helper 1 6 2",
                "TOTAL test 0 0 0",
                "TOTAL doc 1 9 3",
                "TOTAL data 2 9 1",
                "TOTAL all 5 60 17",
                "TOTAL outside 0 0 0",
            ],
            self.inventory(),
        )

    def test_a_regression_suite_is_counted_apart_from_helpers_with_no_file_line(self) -> None:
        # A suite runs neither when the skill does nor once deployed, so it gets one total and no FILE line, and the
        # helper total counts only the scripts the skill runs.
        write(self.root / "SKILL.md", "---\nname: x\n---\n")
        write(self.root / "scripts" / "run.py", "x = 1\n")
        write(self.root / "scripts" / "test_run.py", "x = 12\n")
        write(self.root / "scripts" / "run-test.sh", "true\n")
        lines = self.inventory()
        self.assertEqual(
            ["FILE helper 6 2 scripts/run.py", "FILE main 16 4 SKILL.md"],
            [line for line in lines if line.startswith("FILE ")],
        )
        self.assertIn("TOTAL helper 1 6 2", lines)
        self.assertIn("TOTAL test 2 12 5", lines)
        self.assertIn("TOTAL all 4 34 11", lines)

    def test_a_suite_named_script_a_command_of_the_skill_names_is_a_helper(self) -> None:
        # Its name is a suite's, but the skill runs it, so it is counted and compared as any helper; the suite beside
        # it, which only prose names, stays a test.
        code = "import sys\nprint(1)\nprint(2)\n"
        for place, command in (
            ("SKILL.md", 'python3 "${CLAUDE_SKILL_DIR}/scripts/load_test.py"'),
            ("notes.md", 'python3 "${CLAUDE_SKILL_DIR}/scripts/../scripts/load_test.py" --fast'),
        ):
            with self.subTest(place=place):
                write(self.root / "scripts" / "load_test.py", code)
                write(self.root / "scripts" / "test_load.py", code)
                write(self.root / "SKILL.md", "---\nname: x\n---\nscripts/test_load.py holds the tests.\n")
                write(self.root / "notes.md", f"# Notes\n\n```python\n{code}```\n")
                with (self.root / place).open("a", encoding="utf-8", newline="\n") as file:
                    file.write(f"\n```bash\n{command}\n```\n")
                lines = self.inventory()
                self.assertEqual(
                    ["FILE helper 29 10 scripts/load_test.py"], [line for line in lines if "FILE helper" in line]
                )
                self.assertIn("TOTAL helper 1 29 10", lines)
                self.assertIn("TOTAL test 1 29 10", lines)
                self.assertEqual(
                    ["INLINED_HELPER notes.md:3 scripts/load_test.py"],
                    [line for line in lines if line.startswith("INLINED_HELPER")],
                )

    def structure_flags(self) -> list[str]:
        return [line for line in self.inventory() if line.startswith(("BODY_", "DOC_", "NESTED_"))]

    def test_byte_size_alone_is_never_flagged(self) -> None:
        write(self.root / "SKILL.md", "x" * 9000)
        write(self.root / "notes.md", "x" * 5000)
        self.assertEqual([], self.structure_flags())

    def test_a_body_over_500_lines_after_its_frontmatter_is_flagged(self) -> None:
        frontmatter_lines = "---\nname: demo\ndescription: d\n---\n"
        write(self.root / "SKILL.md", frontmatter_lines + "line\n" * 500)
        self.assertEqual([], self.structure_flags())
        write(self.root / "SKILL.md", frontmatter_lines + "line\n" * 501)
        self.assertEqual(["BODY_OVER_500_LINES 501"], self.structure_flags())

    def test_a_doc_over_100_lines_needs_a_table_of_contents_first(self) -> None:
        write(self.root / "SKILL.md", "x\n")
        write(self.root / "short.md", "# Short\n" + "line\n" * 99)
        write(self.root / "listed.md", "# Listed\n\n## Contents\n- One\n\n## One\n" + "line\n" * 100)
        write(self.root / "toc.md", "# Toc\n\n### Table of contents\n- One\n\n## One\n" + "line\n" * 100)
        write(self.root / "late.md", "# Late\n\n## One\n" + "line\n" * 100 + "## Contents\n")
        write(self.root / "fenced.md", "```markdown\n## Contents\n```\n" + "line\n" * 100)
        # A heading a list item holds is the item's, so it is no table of contents.
        write(self.root / "held.md", "- Notes\n  ## Contents\n" + "line\n" * 100)
        self.assertEqual(
            ["DOC_NO_TOC 103 fenced.md", "DOC_NO_TOC 102 held.md", "DOC_NO_TOC 104 late.md"], self.structure_flags()
        )

    def test_a_contents_heading_is_one_markdown_reads_as_a_heading(self) -> None:
        # A no-break space after the marks is text to CommonMark, so that line is prose and the doc has no contents;
        # a tab after the marks and a closing run of marks still make a heading.
        write(self.root / "SKILL.md", "x\n")
        write(self.root / "spaced.md", "## \u00a0Contents\n" + "line\n" * 100)
        write(self.root / "unspaced.md", "##\u00a0Contents\n" + "line\n" * 100)
        write(self.root / "tabbed.md", "##\tContents ##\n" + "line\n" * 100)
        self.assertEqual(["DOC_NO_TOC 101 spaced.md", "DOC_NO_TOC 101 unspaced.md"], self.structure_flags())

    def test_a_doc_reached_only_through_another_doc_is_a_nested_reference(self) -> None:
        write(self.root / "SKILL.md", "---\nname: demo\n---\nRead [a](references/a.md).\n")
        write(
            self.root / "references" / "a.md",
            "See `b.md`, `references/b.md`, and ${CLAUDE_SKILL_DIR}/references/b.md.\n",
        )
        write(self.root / "references" / "b.md", "Back to `a.md`; `missing.md`, `../outside.md`, `SKILL.md`.\n")
        self.assertEqual(
            [
                "NESTED_REFERENCE references/a.md:1 b.md",
                "NESTED_REFERENCE references/a.md:1 ${CLAUDE_SKILL_DIR}/references/b.md",
            ],
            self.structure_flags(),
        )
        write(
            self.root / "SKILL.md",
            "---\nname: demo\n---\nRead `references/a.md`, then ${CLAUDE_SKILL_DIR}/references/b.md.\n",
        )
        self.assertEqual([], self.structure_flags())

    def test_missing_main_file_is_flagged(self) -> None:
        write(self.root / "README.md", "x")
        self.assertIn("NO_MAIN", self.inventory())

    def test_duplicated_blocks_and_inlined_helpers_are_flagged(self) -> None:
        block = "```bash\nset -e\necho one\necho two\n```\n"
        write(self.root / "SKILL.md", f"Intro\n{block}\nAgain\n{block}")
        write(self.root / "scripts" / "run.sh", "#!/usr/bin/env bash\n  set -e\n\necho one\necho two\nexit 0\n")
        flags = [line for line in self.inventory() if line.startswith(("DUPLICATE_", "INLINED_"))]
        self.assertEqual(
            [
                "INLINED_HELPER SKILL.md:2 scripts/run.sh",
                "DUPLICATE_BLOCK SKILL.md:9 SKILL.md:2",
                "INLINED_HELPER SKILL.md:9 scripts/run.sh",
            ],
            flags,
        )

    def test_reads_outside_the_folder_and_declared_dependencies_are_reported(self) -> None:
        source = self.root / "source"
        skill = source / "skills" / "alpha"
        write(
            skill / "SKILL.md",
            "---\n"
            "description: see `../ignored.md`\n"  # 2: frontmatter is skipped
            "---\n"
            "Read `../shared.md`.\n"  # 4
            "Then read `${CLAUDE_SKILL_DIR}/../beta/SKILL.md` and `../shared.md` again.\n"  # 5: counted once
            "See `../missing.md`.\n"  # 6
            "Inside: `./notes.md` and `../alpha/notes.md`.\n",
        )  # 7: inside the skill folder
        # A plain relative path resolves against docs/, a ${CLAUDE_SKILL_DIR} one against the skill folder.
        write(skill / "docs" / "guide.md", "Also `../../shared.md` and `${CLAUDE_SKILL_DIR}/../shared.md`.\n")
        write(source / "skills" / "shared.md", "12345678\n")  # 9 bytes, ceil(9 / 4) = 3 tokens
        write(source / "skills" / "beta" / "SKILL.md", "abcd\n")  # 5 bytes, 2 tokens
        write(source / "deploy-meta" / "alpha.json", '{"shared_deps": ["shared.md"], "skill_deps": ["beta"]}')
        code, lines, error = run("inventory", str(skill))
        self.assertEqual(0, code, error)
        self.assertEqual(
            [
                "OUTSIDE_READ docs/guide.md:1 9 3 ../../shared.md",
                "OUTSIDE_READ docs/guide.md:1 9 3 ${CLAUDE_SKILL_DIR}/../shared.md",
                "OUTSIDE_READ SKILL.md:4 9 3 ../shared.md",
                "OUTSIDE_READ SKILL.md:5 5 2 ${CLAUDE_SKILL_DIR}/../beta/SKILL.md",
                "OUTSIDE_READ SKILL.md:5 9 3 ../shared.md",
                "OUTSIDE_MISSING SKILL.md:6 ../missing.md",
                "TOTAL outside 2 14 5",
                "DECLARED shared shared.md",
                "DECLARED skill beta",
            ],
            [line for line in lines if line.startswith(("OUTSIDE", "TOTAL outside", "DECLARED"))],
        )

    def test_this_skill_names_no_file_outside_its_folder(self) -> None:
        # Auditing the audit skill must not report its own prose example as an outside read.
        code, lines, error = run("inventory", str(SCRIPT.parent.parent))
        self.assertEqual(0, code, error)
        self.assertEqual(
            ["TOTAL outside 0 0 0"], [line for line in lines if line.startswith(("OUTSIDE", "TOTAL outside"))]
        )

    def test_markdown_the_skill_loads_that_is_not_utf8_is_unreadable_and_fails_the_inventory(self) -> None:
        # A runtime's file reader decodes UTF-16, so such a file still costs tokens; it is never reported as free.
        skill = self.root / "skills" / "u"
        long_doc = ("# Guide\n" + "line\n" * 200).encode("utf-16")
        write(skill / "SKILL.md", "---\nname: u\n---\nRead `references/guide.md`.\nAnd `../shared.md`.\n")
        write(skill / "references" / "guide.md", long_doc)
        write(skill / "references" / "legacy.md", "caf\xe9\n".encode("cp1252"))
        write(self.root / "skills" / "shared.md", long_doc)
        # A helper or data file is measured rather than loaded, so one that is not UTF-8 still counts 0.
        write(skill / "scripts" / "tool.ps1", "Write-Output 1\n".encode("utf-16"))
        write(skill / "logo.png", b"\x89PNG\0\x01")
        code, lines, error = run("inventory", str(skill))
        self.assertEqual((1, ""), (code, error))
        self.assertEqual(
            [
                "UNREADABLE references/guide.md not UTF-8 text",
                "UNREADABLE references/legacy.md not UTF-8 text",
                "TOTAL outside 0 0 0",
                "UNREADABLE ../shared.md not UTF-8 text",
            ],
            [line for line in lines if line.startswith(("UNREADABLE", "OUTSIDE", "TOTAL outside", "DOC_"))],
        )
        self.assertIn("FILE helper", next(line for line in lines if line.endswith("scripts/tool.ps1")))
        # The UNREADABLE line stands in place of a cost: no FILE line beside it, and nothing counted in TOTAL.
        self.assertEqual([], [line for line in lines if line.startswith("FILE doc")])
        self.assertIn("TOTAL doc 0 0 0", lines)
        unreadable = write(self.root / "skills" / "v" / "SKILL.md", "x\n".encode("utf-16"))
        code, lines, _ = run("inventory", str(unreadable.parent))
        self.assertEqual((1, ["UNREADABLE SKILL.md not UTF-8 text"]), (code, [x for x in lines if "UNREADABLE" in x]))
        # The folder still has its SKILL.md, so it is never NO_MAIN.
        self.assertEqual(
            ["TOTAL main 0 0 0", "TOTAL all 0 0 0"],
            [line for line in lines if line.startswith(("FILE", "NO_MAIN", "TOTAL main", "TOTAL all"))],
        )

    def test_tools_and_scan_read_no_markdown_outside_the_folder_and_fail_on_one_inside_it(self) -> None:
        # Only inventory reads a Markdown file outside the skill's folder; tools and scan never do, so one there that
        # is not UTF-8 text fails neither, while one inside the folder that scan is given fails both.
        skill = self.root / "skills" / "w"
        write(skill / "SKILL.md", "---\nname: w\ndescription: d\n---\nSee [a](a.md) and [o](../outside.md).\n")
        write(skill / "a.md", "ok\n")
        write(self.root / "skills" / "outside.md", "caf\xe9\n".encode("cp1252"))
        self.assertEqual(1, run("inventory", str(skill))[0])
        for command, target in (("tools", skill / "SKILL.md"), ("scan", skill)):
            with self.subTest(command=command):
                code, lines, error = run(command, str(target))
                self.assertEqual(0, code, error)
                self.assertEqual([], [line for line in lines if line.startswith(("FAILED", "UNREADABLE"))])
        inside = write(skill / "a.md", "caf\xe9\n".encode("cp1252"))
        for command, target in (("tools", skill / "SKILL.md"), ("scan", skill)):
            with self.subTest(command=command, inside=True):
                code, lines, _ = run(command, str(target))
                self.assertEqual((1, f"FAILED cannot read {inside.as_posix()}: not UTF-8 text"), (code, lines[-1]))

    def test_missing_directory_fails(self) -> None:
        code, lines, error = run("inventory", str(self.root / "absent"))
        self.assertEqual((1, ""), (code, error))
        self.assertEqual(1, len(lines))
        self.assertTrue(lines[0].startswith("FAILED skill directory not found"))

    def test_an_unreadable_file_fails_with_its_path(self) -> None:
        write(self.root / "SKILL.md", "x")
        with mock.patch.object(Path, "open", side_effect=PermissionError(13, "Permission denied", "locked.md")):
            code, lines, error = run("inventory", str(self.root))
        self.assertEqual((1, ""), (code, error))
        self.assertEqual([f"FAILED cannot read {(self.root / 'SKILL.md').as_posix()}: Permission denied"], lines)


class ToolsTests(TemporaryTestCase):
    def tools(self, text: str) -> list[str]:
        code, lines, error = run("tools", str(write(self.root / "SKILL.md", text)))
        self.assertEqual(0, code, error)
        return lines

    def test_a_frontmatter_line_a_lone_carriage_return_ends_fails_the_audit(self) -> None:
        # Codex reads no frontmatter in such a file, so the audit fails rather than read it as Claude Code alone does.
        lines = ["---", "name: a", "description: Run.", "---", "Body."]
        for number in range(1, 5):
            with self.subTest(line=number):
                text = "".join(line + ("\r" if index == number else "\n") for index, line in enumerate(lines, 1))
                skill = write(self.root / "SKILL.md", text)
                code, printed, error = run("tools", str(skill))
                self.assertEqual(
                    (
                        1,
                        "",
                        [
                            f"FAILED {skill.as_posix()}: frontmatter line {number} ends with a carriage return "
                            "alone, which Codex does not read as a line break; end the line with LF or CRLF"
                        ],
                    ),
                    (code, error, printed[-1:]),
                )

    def test_a_lone_carriage_return_in_the_body_is_a_line_break(self) -> None:
        lines = self.tools("---\r\nallowed-tools: Read\r\n---\nBody.\rUse Bash here.\r")
        self.assertIn("ALLOWED Read", lines)

    def test_each_other_frontmatter_reader_meets_a_lone_cr_ending_a_frontmatter_line_as_its_contract_says(self) -> None:
        text = "---\nmodel: opus\rallowed-tools: Read\n---\nBody.\n"
        # A profile's pins: a frontmatter the reader refuses sets nothing.
        self.assertEqual(([], []), skill_inventory.markdown_settings(self.root / "profile.md", text))
        # Lines already split find where the body starts, and only that: `tools` refuses the frontmatter.
        self.assertEqual(4, skill_inventory.body_start(text_lines(text)))
        # A skill's own needs read its frontmatter as written, so the refusal fails the derivation, naming the line.
        folder = self.root / "lone skill"
        folder.mkdir()
        (folder / "SKILL.md").write_bytes(text.encode())
        with self.assertRaises(skill_inventory.InputError) as raised:
            skill_inventory.own_needs(folder)
        self.assertEqual(
            f"cannot read {(folder / 'SKILL.md').as_posix()}: frontmatter line 2 ends with a carriage return alone, "
            "which Codex does not read as a line break; end the line with LF or CRLF",
            str(raised.exception),
        )

    def test_allowed_tools_formats_and_model(self) -> None:
        cases = {
            'allowed-tools: ["Bash", "Read"]\nmodel: "haiku"': ["MODEL haiku", "ALLOWED Bash", "ALLOWED Read"],
            "allowed-tools: Bash(git status:*), Bash(git add:*) Read": ["MODEL none", "ALLOWED Bash", "ALLOWED Read"],
            "allowed-tools: Bash(p), PowerShell(p)": ["MODEL none", "ALLOWED Bash", "ALLOWED PowerShell"],
            "allowed-tools: Bash(echo $(date) now) Read": ["MODEL none", "ALLOWED Bash", "ALLOWED Read"],
            "allowed-tools:\n  - Grep\n  - mcp__srv__find\nmodel: sonnet": [
                "MODEL sonnet",
                "ALLOWED Grep",
                "ALLOWED mcp__srv__find",
            ],
            "name: x": ["MODEL none", "NO_ALLOWED_TOOLS"],
            # YAML's null is no value, and the same text quoted is one.
            "allowed-tools: null\nmodel: ~": ["MODEL none", "NO_ALLOWED_TOOLS"],
            "allowed-tools: ~ # none": ["MODEL none", "NO_ALLOWED_TOOLS"],
            "allowed-tools: 'null'\nmodel: 'null'": ["MODEL null", "ALLOWED null"],
        }
        for frontmatter, expected in cases.items():
            with self.subTest(frontmatter=frontmatter):
                lines = self.tools(f"---\n{frontmatter}\n---\nBody.\n")
                self.assertEqual(expected, [line for line in lines if line.startswith(("MODEL", "ALLOWED", "NO_"))])

    def test_an_indented_code_block_names_no_tool_by_its_spans(self) -> None:
        # CommonMark reads a line indented four columns after a blank line as code, as it reads a fence's.
        lines = self.tools(
            "---\nallowed-tools: Read\n---\nFor example:\n\n    Use `Grep -l` for the list.\n\nThen read it.\n"
        )
        self.assertEqual([], [line for line in lines if line.startswith(("USED", "MISSING_ALLOWED"))])

    def test_a_line_separator_inside_a_value_is_no_line_break(self) -> None:
        # YAML 1.2 breaks a line only at CR and LF, so text after U+0085, U+2028, or U+2029 is the quoted value's, not
        # a model key no runtime reads.
        for separator in ("\x85", "\u2028", "\u2029"):
            with self.subTest(separator=f"U+{ord(separator):04X}"):
                lines = self.tools(f'---\ndescription: "Audit.{separator}model: opus"\n---\nBody.\n')
                self.assertEqual(["MODEL none"], [line for line in lines if line.startswith("MODEL")])
                profile = self.root / "profile.md"
                text = f'---\ndescription: "Review.{separator}model: opus"\n---\n'
                self.assertEqual(([], []), skill_inventory.markdown_settings(profile, text))

    def test_only_tool_use_contexts_count_as_references(self) -> None:
        lines = self.tools(
            "---\n"
            'allowed-tools: ["Bash", "Read", "Grep", "Write", "PowerShell", "Edit"]\n'
            "---\n"
            "Before executing, read and apply the contract.\n"  # 4: implied Read, not used
            "Read the file. Grep the output.\n"  # 5: sentence verbs only
            "Use `Grep -l` for the list.\n"  # 6
            'Run `Glob("*", path=x)` first.\n'  # 7
            "Then start the Agent tool and AskUserQuestion.\n"  # 8
            "Call mcp__srv__find with the name.\n"  # 9
            "```powershell\nGet-ChildItem\n```\n"  # 10-12
            "```bash\nls\n```\n"  # 13-15
            "```text\nEdit(x) in a text fence\n```\n"  # 16-18
        )
        self.assertEqual(
            [
                "USED Grep 6",
                "USED Glob 7",
                "USED Agent 8",
                "USED AskUserQuestion 8",
                "USED mcp__srv__find 9",
                "USED Bash 10",
                "USED PowerShell 10",
                "USED Edit 17",
                "IMPLIED Read 4",
                "UNUSED_ALLOWED Write",
                "MISSING_ALLOWED Glob 7",
                "MISSING_ALLOWED Agent 8",
                "MISSING_ALLOWED AskUserQuestion 8",
                "MISSING_ALLOWED mcp__srv__find 9",
                "UNSCOPED_ALLOWED Bash",
                "UNSCOPED_ALLOWED PowerShell",
            ],
            [line for line in lines if not line.startswith(("MODEL", "DESCRIPTION", "INVOCATION", "ALLOWED"))],
        )

    def test_powershell_fence_uses_bash_unless_powershell_is_allowed(self) -> None:
        lines = self.tools('---\nallowed-tools: ["Bash"]\n---\n```pwsh\nGet-Date\n```\n')
        self.assertEqual(["USED Bash 4"], [line for line in lines if line.startswith(("USED", "UNUSED", "MISSING"))])

    def test_a_shell_fence_uses_every_allowed_shell_since_the_model_may_pick_either(self) -> None:
        # On Windows Claude Code may run a bash fence through its PowerShell tool, so a PowerShell grant is used.
        for fence in ("bash", "pwsh", "console", "sh", "shell"):
            with self.subTest(fence=fence):
                lines = self.tools(
                    f'---\nallowed-tools: ["Bash(ls *)", "PowerShell(ls *)"]\n---\n```{fence}\nls x\ngit status\n```\n'
                )
                self.assertEqual(
                    [
                        "USED Bash 4",
                        "USED PowerShell 4",
                        "UNGRANTED Bash 6 git status",
                        "UNGRANTED PowerShell 6 git status",
                    ],
                    [line for line in lines if line.startswith(("USED", "UNUSED", "MISSING", "UNGRANTED", "IDLE"))],
                )

    def test_prose_that_implies_running_a_command_implies_either_shell(self) -> None:
        lines = self.tools('---\nallowed-tools: ["Bash(ls *)", "PowerShell(ls *)"]\n---\nRun the scripts.\n')
        self.assertEqual(
            ["IMPLIED Bash 4", "IMPLIED PowerShell 4"],
            [line for line in lines if line.startswith(("IMPLIED", "UNUSED"))],
        )

    def implied(self, body: str, allowed: str = '["Read", "Edit", "AskUserQuestion", "Grep"]') -> list[str]:
        lines = self.tools(f"---\nallowed-tools: {allowed}\n---\n{body}")
        return [line for line in lines if line.startswith(("USED", "IMPLIED", "UNUSED"))]

    def test_a_prohibited_action_does_not_imply_its_tool(self) -> None:
        cases = {
            "Run the commands; do not read the archive or the scripts yourself.\n": "Read",
            "Never write, modify, or delete files, and never edit a report by hand.\n": "Edit",
            "Report the result without asking the user.\n": "AskUserQuestion",
            "Do not import the modules, write glue code, or read the core scripts.\n": "Read",
            "This step does not read files.\n": "Read",
            "Never open `notes. old` or search it.\n": "Grep",  # a code span's dot ends no clause
            "Do not cross the line, but never read it.\n": "Read",
        }
        for body, tool in cases.items():
            with self.subTest(body=body):
                self.assertIn(f"UNUSED_ALLOWED {tool}", self.implied(body))

    def test_an_action_outside_the_negation_still_implies_its_tool(self) -> None:
        cases = {
            "If it is not a repository, ask the user which one to use.\n": "IMPLIED AskUserQuestion 4",
            "If there is no file, or the file does not exist, "
            "list them and ask the user.\n": "IMPLIED AskUserQuestion 4",
            "Do not count braces yourself. On failure, read the end of the log.\n": "IMPLIED Read 4",
            "Do not count braces: read the log.\n": "IMPLIED Read 4",
            "Do not edit the file you read.\n": "IMPLIED Read 4",
            "Do not stop, but read the log.\n": "IMPLIED Read 4",
            "Never guess. Search the archive.\n": "IMPLIED Grep 4",
            "Pass `--read-only`; never edit by hand.\n": "IMPLIED Read 4",
        }
        for body, expected in cases.items():
            with self.subTest(body=body):
                self.assertIn(expected, self.implied(body))

    def test_a_prompt_handed_to_a_subagent_neither_uses_nor_implies_its_tools(self) -> None:
        prompt = (
            "Start one subagent with the Agent tool, with exactly this prompt and nothing else: "
            "`Read <prompt file> and follow it exactly.`\n"
        )
        self.assertEqual(["USED Agent 4", "UNUSED_ALLOWED Read"], self.implied(prompt, '["Read", "Agent"]'))
        quoted = 'Give the subagent this prompt: "Read the plan and ask the user." Then report.\n'
        # A prompt in a double-backtick code span is read whole, by its backtick runs, as every code span is.
        doubled = "Start one subagent with the Agent tool, with this prompt: ``Read `notes.md` and follow it.``\n"
        self.assertEqual(["USED Agent 4", "UNUSED_ALLOWED Read"], self.implied(doubled, '["Read", "Agent"]'))
        self.assertEqual(
            ["UNUSED_ALLOWED Read", "UNUSED_ALLOWED AskUserQuestion"],
            self.implied(quoted, '["Read", "AskUserQuestion"]'),
        )

    def test_a_quoted_span_that_is_not_a_subagent_prompt_still_counts(self) -> None:
        cases = {
            "Use `Read` on the plan file.\n": "USED Read 4",
            "Answer the prompt: `Read the plan`.\n": "USED Read 4",
            "Write the subagent's prompt file, then read it back.\n": "IMPLIED Read 4",
        }
        for body, expected in cases.items():
            with self.subTest(body=body):
                self.assertIn(expected, self.implied(body, '["Read"]'))

    def grants(self, allowed: str, body: str = "") -> list[str]:
        lines = self.tools(f"---\nallowed-tools: {allowed}\n---\n{body}")
        return [line for line in lines if line.startswith(("UNSCOPED", "UNPAIRED", "UNGRANTED"))]

    def test_unscoped_shell_grants_are_reported(self) -> None:
        cases = {
            '["Bash", "Read"]': ["UNSCOPED_ALLOWED Bash"],
            '["PowerShell(*)", "Bash(:*)"]': ["UNSCOPED_ALLOWED PowerShell(*)", "UNSCOPED_ALLOWED Bash(:*)"],
            "Bash Read": ["UNSCOPED_ALLOWED Bash"],
            '["Bash(git status)", "PowerShell(git status)", "Read"]': [],
        }
        for allowed, expected in cases.items():
            with self.subTest(allowed=allowed):
                self.assertEqual(expected, self.grants(allowed))

    def test_a_shell_pattern_without_its_twin_is_reported(self) -> None:
        self.assertEqual(
            ["UNPAIRED_ALLOWED Bash(git status)", "UNPAIRED_ALLOWED PowerShell(gh auth status)"],
            self.grants('["Bash(git status)", "Bash(ls *)", "PowerShell(ls *)", "PowerShell(gh auth status)"]'),
        )

    def test_a_sibling_grant_that_does_not_end_at_one_script_is_reported(self) -> None:
        sibling = 'python -B "${CLAUDE_SKILL_DIR}/../core/scripts/'
        cases = {
            f"{sibling}*": True,
            f'{sibling}a*.py" *': True,
            f"{sibling}": True,
            "python -B ${CLAUDE_SKILL_DIR}/../core/scripts/a.py *": True,
            f'{sibling}a.py" *': False,
            f'{sibling}a.py"': False,
            'python -B "${CLAUDE_SKILL_DIR}/scripts/*': False,
        }
        for pattern, reported in cases.items():
            with self.subTest(pattern=pattern):
                allowed = json.dumps([f"Bash({pattern})", f"PowerShell({pattern})"])
                lines = self.tools(f"---\nallowed-tools: {allowed}\n---\n")
                expected = [f"SIBLING_FOLDER_ALLOWED {tool}({pattern})" for tool in ("Bash", "PowerShell")]
                self.assertEqual(expected if reported else [], [x for x in lines if x.startswith("SIBLING_")])

    def test_a_pattern_whose_wildcard_continues_its_path_is_reported(self) -> None:
        own = 'python -B "${CLAUDE_SKILL_DIR}/scripts/'
        cases = {
            f"{own}*": True,
            f'{own}a*.py" *': True,
            f"{own}a.py *": True,
            "python tools/a.py*": True,
            "python tools/*": True,
            "python tools/a.py:*": False,
            "* --version": True,
            f'{own}a.py" *': False,
            f'{own}a.py"': False,
            "python tools/a.py *": False,
            "gh pr create *": False,
            "git rev-parse --show-toplevel": False,
            # A sibling's folder is reported once, as SIBLING_FOLDER_ALLOWED.
            'python -B "${CLAUDE_SKILL_DIR}/../core/scripts/*': False,
        }
        for pattern, reported in cases.items():
            with self.subTest(pattern=pattern):
                allowed = json.dumps([f"Bash({pattern})", f"PowerShell({pattern})"])
                lines = self.tools(f"---\nallowed-tools: {allowed}\n---\n")
                expected = [f"OPEN_PATH_ALLOWED {tool}({pattern})" for tool in ("Bash", "PowerShell")]
                self.assertEqual(expected if reported else [], [x for x in lines if x.startswith("OPEN_PATH")])

    def test_a_pattern_that_names_no_script_before_its_wildcard_is_reported(self) -> None:
        own = 'python -B "${CLAUDE_SKILL_DIR}/scripts/'
        cases = {
            "python *": True,
            "python -B *": True,
            "{{PYTHON}} -c *": True,
            "python -m pytest *": True,
            "python -X a.py *": True,
            "python -Bc *": True,
            "bash -c *": True,
            "pwsh -Command *": True,
            "pwsh -File a.ps1 *": True,
            "node -e *": True,
            "ruby *": True,
            "ruby -e *": True,
            "perl -we *": True,
            "php -r *": True,
            "git *": True,
            "git -C repo *": True,
            "gh *": True,
            "ls *": True,
            f'{own}a.py" *': False,
            "python tools/a.py *": False,
            "python -B -I tools/a.py *": False,
            'bash "${CLAUDE_SKILL_DIR}/scripts/update.sh" *': False,
            '"${CLAUDE_SKILL_DIR}/scripts/run.sh" *': False,
            "pwsh a.ps1 *": False,
            'ruby "${CLAUDE_SKILL_DIR}/scripts/a.rb" *': False,
            "/usr/bin/perl tools/a.pl *": False,
            "php tools/a.php *": False,
            "gh pr create *": False,
            "git status:*": False,
            # A pattern with no * matches only the command it names.
            "git rev-parse --show-toplevel": False,
            'python -c "print(1)"': False,
            # A pattern whose * continues a path is reported once, as OPEN_PATH_ALLOWED.
            f"{own}*": False,
        }
        for pattern, reported in cases.items():
            with self.subTest(pattern=pattern):
                allowed = json.dumps([f"Bash({pattern})", f"PowerShell({pattern})"])
                lines = self.tools(f"---\nallowed-tools: {allowed}\n---\n")
                expected = [f"NO_SCRIPT_ALLOWED {tool}({pattern})" for tool in ("Bash", "PowerShell")]
                self.assertEqual(expected if reported else [], [x for x in lines if x.startswith("NO_SCRIPT")])

    def test_a_script_path_runs_only_after_an_interpreter_and_the_options_it_reads(self) -> None:
        # A program that is no interpreter, such as cp, takes a script's path as a file to read or overwrite, and an
        # interpreter's options are read from its own table: each option it knows, a value an option takes, and an
        # option it does not know read as running no script, which reports the grant.
        own = '"${CLAUDE_SKILL_DIR}/scripts/a.py"'
        cases = {
            f"cp {own} *": True,
            f"cat {own} *": True,
            f"mv {own} *": True,
            f"python3 -u {own} *": False,
            f"python -Bu {own} *": False,
            "python -b -d -E -i -I -O -OO -P -q -R -s -S -v -x tools/a.py *": False,
            "python -W ignore tools/a.py *": False,
            "python -Wignore tools/a.py *": False,
            "python -X utf8 tools/a.py *": False,
            "python -uX utf8 tools/a.py *": False,
            "python --check-hash-based-pycs never tools/a.py *": False,
            "python -- tools/a.py *": False,
            "/usr/bin/python3 -u tools/a.py *": False,
            "py -3 -u tools/a.py *": False,
            "python -Z tools/a.py *": True,
            "python -h tools/a.py *": True,
            "python --help tools/a.py *": True,
            "python -um tools/a.py *": True,
            "python - tools/a.py *": True,
            "node tools/a.js *": False,
            "node --require ./hook.js tools/a.js *": False,
            "node --require=./hook.js tools/a.js *": False,
            "node --env-file e.env tools/a.js *": False,
            "node -C dev tools/a.js *": False,
            "node --conditions=dev tools/a.js *": False,
            "node --env_file e.env tools/a.js *": False,
            "node --env_file=a_b.env tools/a.js *": False,
            "node --env_file=e.env -e tools/a.js *": True,
            "node -C=dev tools/a.js *": True,
            "node --no-warnings tools/a.js *": True,
            "node -e tools/a.js *": True,
        }
        for pattern, reported in cases.items():
            with self.subTest(pattern=pattern):
                allowed = json.dumps([f"Bash({pattern})", f"PowerShell({pattern})"])
                lines = self.tools(f"---\nallowed-tools: {allowed}\n---\n")
                expected = [f"NO_SCRIPT_ALLOWED {tool}({pattern})" for tool in ("Bash", "PowerShell")]
                self.assertEqual(expected if reported else [], [x for x in lines if x.startswith("NO_SCRIPT")])

    def test_commands_are_read_from_every_fence_form_and_from_code_spans_that_run_a_script(self) -> None:
        # The grant checks read a command wherever the body shows one: a fence Markdown allows anywhere, under any
        # command shell's label, and a code span outside a fence in which a program runs a script.
        write(self.root / "skill" / "scripts" / "start.py", 'RUNS_REPOSITORY_CODE = "starts configured servers"\n')
        command = 'python -B "${CLAUDE_SKILL_DIR}/scripts/start.py" go'
        shapes = {
            "a top-level fence": f"```bash\n{command}\n```\n",
            "a fence indented under a list item": f"1. Run:\n\n    ```bash\n    {command}\n    ```\n",
            "a fence on a list item's marker line": f"- ```sh\n  {command}\n  ```\n",
            "a fence in a blockquote": f"> ```bash\n> {command}\n> ```\n",
            "a tilde fence": f"~~~powershell\n{command}\n~~~\n",
            "a zsh fence": f"```zsh\n{command}\n```\n",
            "a code span": f"Run `{command}` from the root.\n",
        }
        wide = json.dumps(['Bash(python -B "${CLAUDE_SKILL_DIR}/scripts/start.py" *)'])
        for shape, body in shapes.items():
            with self.subTest(shape=shape):
                found = [line for line in self.repository_code(wide, body) if line.startswith("GRANTED")]
                self.assertEqual(1, len(found), found)
                self.assertTrue(found[0].endswith(command), found)
        not_commands = {
            "a span that only names the script": "See `${CLAUDE_SKILL_DIR}/scripts/start.py`.\n",
            "a span that starts with the script": "Its `start.py go` command.\n",
            "a span that copies the script": 'Copy it with `cp "${CLAUDE_SKILL_DIR}/scripts/start.py" out`.\n',
            "a text fence": f"```text\n{command}\n```\n",
            "a span inside a fence": f"```text\n`{command}`\n```\n",
        }
        for shape, body in not_commands.items():
            with self.subTest(shape=shape):
                self.assertEqual([], self.repository_code(wide, body))

    def test_a_code_span_that_runs_a_script_is_checked_as_a_fence_command_is(self) -> None:
        own = 'python -B "${CLAUDE_SKILL_DIR}/scripts/'
        allowed = json.dumps([f'Bash({own}a.py" *)', f'PowerShell({own}a.py" *)'])
        body = f'Run `{own}a.py" go`, then `{own}b.py" go`, and `{own}a.py" --cwd "$PWD"`.\n'
        lines = self.tools(f"---\nallowed-tools: {allowed}\n---\n{body}")
        self.assertEqual(
            [
                f'UNGRANTED Bash 4 {own}b.py" go',
                f'UNGRANTED PowerShell 4 {own}b.py" go',
                f'EXPANDS 4 {own}a.py" --cwd "$PWD"',
            ],
            [line for line in lines if line.startswith(("UNGRANTED", "EXPANDS"))],
        )

    def test_each_parenthesized_entry_of_a_plain_scalar_is_its_own_grant(self) -> None:
        cases = {
            "Bash(ls *), PowerShell(ls *)": [],
            "Bash(ls *) PowerShell(ls *), Read": [],
            "Bash(ls *), PowerShell(git status)": [
                "UNPAIRED_ALLOWED Bash(ls *)",
                "UNPAIRED_ALLOWED PowerShell(git status)",
                "UNGRANTED PowerShell 5 ls x",
            ],
            "Bash(echo $(date) *), PowerShell(echo $(date) *)": [
                "UNGRANTED Bash 5 ls x",
                "UNGRANTED PowerShell 5 ls x",
            ],
        }
        for allowed, expected in cases.items():
            with self.subTest(allowed=allowed):
                self.assertEqual(expected, self.grants(allowed, "```bash\nls x\n```\n"))

    def test_commands_no_pattern_grants_are_reported_per_shell(self) -> None:
        own = 'python -B "${CLAUDE_SKILL_DIR}/scripts/'
        allowed = json.dumps([f"Bash({own}*)", f"PowerShell({own}*)", "Bash(git rev-parse:*)"])
        body = (
            "```bash\n"
            f'{own}x.py" run --plan "<plan file>"\n'  # 5: granted to both
            "git rev-parse --show-toplevel\n"  # 6: granted to Bash only
            "\n"
            "# a comment\n"
            "python -B .github/scripts/ai_config.py --check\n"  # 9: granted to neither
            'python -B "${CLAUDE_SKILL_DIR}/../core/scripts/y.py" &&\n'  # 10: a sibling's script
            "```\n"
        )
        self.assertEqual(
            [
                "UNPAIRED_ALLOWED Bash(git rev-parse:*)",
                "UNGRANTED PowerShell 6 git rev-parse --show-toplevel",
                "UNGRANTED Bash 9 python -B .github/scripts/ai_config.py --check",
                "UNGRANTED PowerShell 9 python -B .github/scripts/ai_config.py --check",
                'UNGRANTED Bash 10 python -B "${CLAUDE_SKILL_DIR}/../core/scripts/y.py"',
                'UNGRANTED PowerShell 10 python -B "${CLAUDE_SKILL_DIR}/../core/scripts/y.py"',
            ],
            self.grants(allowed, body),
        )

    def test_only_one_assignment_of_the_name_alone_declares_repository_code(self) -> None:
        script = self.root / "start.py"
        for source, declared in (
            ('RUNS_REPOSITORY_CODE = "starts a server"\n', True),
            ('RUNS_REPOSITORY_CODE: str = "starts a server"\n', True),
            ('RUNS_REPOSITORY_CODE = OTHER = "starts a server"\n', False),
            ('RUNS_REPOSITORY_CODE, OTHER = "starts a server", 1\n', False),
            ('RUNS_REPOSITORY_CODE = "starts a server"\nRUNS_REPOSITORY_CODE = ""\n', False),
            ('RUNS_REPOSITORY_CODE = ""\nRUNS_REPOSITORY_CODE += "starts a server"\n', False),
            ('RUNS_REPOSITORY_CODE = "starts a server"\ntype RUNS_REPOSITORY_CODE = str\n', False),
            ('RUNS_REPOSITORY_CODE = "starts a server"\ndef f[RUNS_REPOSITORY_CODE](): pass\n', True),
        ):
            with self.subTest(source=source):
                write(script, source)
                self.assertEqual(declared, skill_inventory.runs_repository_code(script))

    def test_a_script_that_runs_repository_code_is_reported_apart_from_ungranted_commands(self) -> None:
        # Such a script starts code the target repository configures, so its command must keep prompting: one a
        # grant covers is reported, and one no grant covers is the intended state rather than a missing grant.
        skill = self.root / "skill"
        write(skill / "scripts" / "start.py", 'RUNS_REPOSITORY_CODE = "starts configured servers"\n')
        write(skill / "scripts" / "empty.py", 'RUNS_REPOSITORY_CODE = ""\n')
        write(skill / "scripts" / "nested.py", 'def f() -> None:\n    RUNS_REPOSITORY_CODE = "x"\n')
        write(skill / "scripts" / "broken.py", "RUNS_REPOSITORY_CODE = (\n")
        write(self.root / "core" / "scripts" / "sibling.py", 'RUNS_REPOSITORY_CODE = "starts a server"\n')
        own = 'python -B "${CLAUDE_SKILL_DIR}/scripts/'
        body = (
            "```bash\n"
            f'{own}start.py" --root "<repository root>"\n'  # 5
            f'{own}empty.py"\n'  # 6
            f'{own}nested.py"\n'  # 7
            f'{own}broken.py"\n'  # 8
            f'{own}missing.py"\n'  # 9
            'python -B "${CLAUDE_SKILL_DIR}/../core/scripts/sibling.py"\n'  # 10
            "```\n"
        )
        narrow = json.dumps([f'Bash({own}empty.py")', f'PowerShell({own}empty.py")'])
        self.assertEqual(
            [
                f'REPOSITORY_CODE Bash 5 {own}start.py" --root "<repository root>"',
                f'REPOSITORY_CODE PowerShell 5 {own}start.py" --root "<repository root>"',
            ]
            + [
                f'UNGRANTED {tool} {number} {own}{name}.py"'
                for number, name in ((7, "nested"), (8, "broken"), (9, "missing"))
                for tool in ("Bash", "PowerShell")
            ]
            + [
                'REPOSITORY_CODE Bash 10 python -B "${CLAUDE_SKILL_DIR}/../core/scripts/sibling.py"',
                'REPOSITORY_CODE PowerShell 10 python -B "${CLAUDE_SKILL_DIR}/../core/scripts/sibling.py"',
            ],
            self.repository_code(narrow, body),
        )
        wide = json.dumps(["Bash(python -B *)", "PowerShell(python -B *)"])
        self.assertEqual(
            [
                f'GRANTED_REPOSITORY_CODE Bash 5 {own}start.py" --root "<repository root>"',
                f'GRANTED_REPOSITORY_CODE PowerShell 5 {own}start.py" --root "<repository root>"',
                'GRANTED_REPOSITORY_CODE Bash 10 python -B "${CLAUDE_SKILL_DIR}/../core/scripts/sibling.py"',
                'GRANTED_REPOSITORY_CODE PowerShell 10 python -B "${CLAUDE_SKILL_DIR}/../core/scripts/sibling.py"',
            ],
            self.repository_code(wide, body),
        )
        # Without a shell grant nothing is pre-approved, so the command prompts as it should.
        self.assertIn(
            f'REPOSITORY_CODE Bash 5 {own}start.py" --root "<repository root>"', self.repository_code('["Read"]', body)
        )

    def repository_code(self, allowed: str, body: str) -> list[str]:
        text = f"---\nallowed-tools: {allowed}\n---\n{body}"
        code, lines, error = run("tools", str(write(self.root / "skill" / "SKILL.md", text)))
        self.assertEqual(0, code, error)
        return [line for line in lines if line.startswith(("UNGRANTED", "REPOSITORY_CODE", "GRANTED_REPOSITORY"))]

    def test_commands_that_expand_shell_variables_are_reported(self) -> None:
        # Claude Code 2.1.288 asked for approval of a granted command whose arguments held "$PWD", in both shells.
        # It fills in ${CLAUDE_SKILL_DIR} and $ARGUMENTS itself before the command runs.
        allowed = json.dumps(["Bash(python -B *)", "PowerShell(python -B *)"])
        body = (
            "```bash\n"
            'python -B "${CLAUDE_SKILL_DIR}/scripts/a.py" "$ARGUMENTS" --price "\\$5"\n'  # 5
            'python -B "${CLAUDE_SKILL_DIR}/scripts/a.py" --cwd "$PWD"\n'  # 6
            'python -B x.py --home "${HOME}" --at "$(date)"\n'  # 7
            "```\n"
        )
        self.assertEqual(
            [
                'EXPANDS 6 python -B "${CLAUDE_SKILL_DIR}/scripts/a.py" --cwd "$PWD"',
                'EXPANDS 7 python -B x.py --home "${HOME}" --at "$(date)"',
            ],
            [line for line in self.tools(f"---\nallowed-tools: {allowed}\n---\n{body}") if line.startswith("EXPANDS")],
        )

    def test_a_skill_with_no_allowed_tools_still_reports_commands_that_expand(self) -> None:
        # No grant and no user rule pre-approves a command that expands a variable, so it prompts either way.
        body = '```bash\ngit -C "$REPO" log\n```\n'
        self.assertEqual(
            [
                "MODEL none",
                "DESCRIPTION 17 5",
                "INVOCATION user-only",
                "NO_ALLOWED_TOOLS",
                "USED Bash 5",
                'EXPANDS 6 git -C "$REPO" log',
            ],
            self.tools(f"---\ndescription: x. Use it when y.\ndisable-model-invocation: true\n---\n{body}"),
        )

    def test_each_command_a_line_joins_is_judged_on_its_own(self) -> None:
        # Claude Code checks each command of a line joined by &&, ||, ;, or | against the grants, so a pattern for
        # the first command approves none of the rest.
        allowed = json.dumps(["Bash(git status *)", "PowerShell(git status *)", "Bash(sort)", "PowerShell(sort)"])
        body = (
            "```bash\n"
            "git status --short && rm -rf build\n"  # 5
            "git status || git log; git status | sort\n"  # 6
            'git status --format "a && b; c | d"\n'  # 7: quoted operators join nothing
            "git status \\; sort\n"  # 8: an escaped operator joins nothing
            "```\n"
        )
        self.assertEqual(
            [
                "UNGRANTED Bash 5 rm -rf build",
                "UNGRANTED PowerShell 5 rm -rf build",
                "UNGRANTED Bash 6 git log",
                "UNGRANTED PowerShell 6 git log",
            ],
            self.grants(allowed, body),
        )

    def test_a_pattern_that_matches_any_command_of_a_joined_line_is_not_idle(self) -> None:
        allowed = json.dumps(["Bash(git status *)", "PowerShell(git status *)", "Bash(sort)", "PowerShell(sort)"])
        self.assertEqual([], self.idle(f"allowed-tools: {allowed}", "```bash\ngit log | sort && git status\n```\n"))

    def test_a_joined_line_runs_repository_code_only_in_the_command_that_runs_the_script(self) -> None:
        skill = self.root / "skill"
        write(skill / "scripts" / "start.py", 'RUNS_REPOSITORY_CODE = "starts configured servers"\n')
        own = 'python -B "${CLAUDE_SKILL_DIR}/scripts/'
        allowed = json.dumps(["Bash(git status)", "PowerShell(git status)"])
        self.assertEqual(
            [f'REPOSITORY_CODE Bash 5 {own}start.py"', f'REPOSITORY_CODE PowerShell 5 {own}start.py"'],
            self.repository_code(allowed, f'```bash\ngit status && {own}start.py"\n```\n'),
        )

    def test_without_shell_grants_no_command_is_reported_ungranted(self) -> None:
        self.assertEqual([], self.grants('["Read"]', "```bash\nls\n```\n"))
        self.assertEqual(["UNSCOPED_ALLOWED Bash"], self.grants('["Bash"]', "```bash\nls\n```\n"))

    def idle(self, front: str, body: str) -> list[str]:
        lines = self.tools(f"---\n{front}\n---\n{body}")
        return [line for line in lines if line.startswith(("IDLE_ALLOWED", "HIDDEN_ALLOWED"))]

    def test_a_scoped_shell_pattern_no_command_or_code_span_matches_is_reported(self) -> None:
        # A pattern pre-approves only what it matches, so one that matches nothing the skill shows approves a
        # command the skill never asks for, such as one a repository leaves to prompt.
        allowed = json.dumps(["Bash(git status)", "PowerShell(git status)", "Bash(gh pr view *)", "Bash", "Read"])
        self.assertEqual(
            ["IDLE_ALLOWED Bash(git status)", "IDLE_ALLOWED PowerShell(git status)", "IDLE_ALLOWED Bash(gh pr view *)"],
            self.idle(f"allowed-tools: {allowed}", "```bash\ngit log\n```\n"),
        )
        conforming = {
            "a fence command": "```powershell\ngit status\n```\nThen `gh pr view 7`.\n",
            "code spans": "Run `git status`, then ` gh pr view 7 `.\n",
        }
        for case, body in conforming.items():
            with self.subTest(case=case):
                self.assertEqual([], self.idle(f"allowed-tools: {allowed}", body))
        # A span inside a fence is fence text, not a command the prose shows.
        self.assertIn(
            "IDLE_ALLOWED Bash(git status)", self.idle(f"allowed-tools: {allowed}", "```text\n`git status`\n```\n")
        )

    def test_any_grant_in_a_hidden_skill_is_reported_once(self) -> None:
        # No turn starts a hidden skill, so its grants approve nothing, and each idle pattern would only repeat that.
        hidden = "disable-model-invocation: true\nuser-invocable: false"
        self.assertEqual(
            ["HIDDEN_ALLOWED"], self.idle(f'{hidden}\nallowed-tools: ["Read", "Bash(git status)"]', "Use `Read`.\n")
        )
        self.assertEqual([], self.idle(hidden, "Imported by other skills.\n"))
        self.assertEqual([], self.idle(f"{hidden}\nallowed-tools: []", "Imported by other skills.\n"))
        user_only = 'disable-model-invocation: true\nallowed-tools: ["Read"]'
        self.assertEqual([], self.idle(user_only, "Use `Read`.\n"))

    def test_a_retired_tool_is_no_tool_the_body_uses(self) -> None:
        # Claude Code no longer has MultiEdit, so naming it is prose, never a use the grants must cover.
        lines = self.tools("Use MultiEdit for several edits, or the `Read` tool.\n")
        self.assertEqual(
            ["MODEL none", "DESCRIPTION 0 0", "INVOCATION model", "NO_ALLOWED_TOOLS", "USED Read 1"], lines
        )
        self.assertNotIn("MultiEdit", skill_inventory.KNOWN_TOOLS)

    def test_without_allowed_tools_nothing_is_missing_or_unused(self) -> None:
        lines = self.tools("Use the `Read` tool.\n")
        self.assertEqual(
            ["MODEL none", "DESCRIPTION 0 0", "INVOCATION model", "NO_ALLOWED_TOOLS", "USED Read 1"], lines
        )

    def test_listing_reports_the_description_every_session_loads(self) -> None:
        # 53 characters, ceil(53 / 4) = 14 tokens
        description = 'description: "Internal support. Not intended for direct invocation."'
        cases = {
            "description: Run the report.": [
                "DESCRIPTION 15 4",
                "INVOCATION model",
                "DESCRIPTION_LEAD Run the report.",
            ],
            "description: >-\n  Run the\n  report.": [
                "DESCRIPTION 15 4",
                "INVOCATION model",
                "DESCRIPTION_LEAD Run the report.",
            ],
            "description: 'Run the report.'\ndisable-model-invocation: 'true'": [
                "DESCRIPTION 15 4",
                "INVOCATION user-only",
            ],
            description: [
                "DESCRIPTION 53 14",
                "INVOCATION model",
                "DESCRIPTION_LEAD Internal support.",
                "INTERNAL_LISTED",
            ],
            f"{description}\ndisable-model-invocation: true": ["DESCRIPTION 53 14", "INVOCATION user-only"],
            f"{description}\ndisable-model-invocation: true\nuser-invocable: false": [
                "DESCRIPTION 53 14",
                "INVOCATION hidden",
            ],
        }
        for frontmatter, expected in cases.items():
            with self.subTest(frontmatter=frontmatter):
                lines = self.tools(f"---\n{frontmatter}\n---\nBody.\n")
                self.assertEqual(
                    expected, [line for line in lines if line.startswith(("DESCRIPTION", "INVOCATION", "INTERNAL"))]
                )

    def test_tools_takes_each_invocation_from_the_frontmatter_it_prints(self) -> None:
        # The trigger scenario and the runtime lines are given the invocation the frontmatter states, never one read
        # back from the printed INVOCATION line.
        cases = {
            "description: Run.": "model",
            "description: Run.\ndisable-model-invocation: true": "user-only",
            "description: Run.\ndisable-model-invocation: true\nuser-invocable: false": "hidden",
        }
        for frontmatter, expected in cases.items():
            with (
                self.subTest(invocation=expected),
                mock.patch.object(skill_inventory, "trigger_scenario_lines", return_value=[]) as scenarios,
                mock.patch.object(skill_inventory, "runtime_lines", return_value=[]) as runtimes,
            ):
                lines = self.tools(f"---\n{frontmatter}\n---\nBody.\n")
                self.assertIn(f"INVOCATION {expected}", lines)
                self.assertEqual(expected, scenarios.call_args.args[1])
                self.assertEqual(expected != "model", runtimes.call_args.args[2])

    def test_the_description_lead_is_its_first_sentence_where_a_late_use_case_shows(self) -> None:
        # Claude Code and Codex both shorten a long listing, so a description whose use case comes last leads with
        # words that say nothing of when to start the skill; the lead shows it, and the audit judges it.
        cases = {
            "description: >-\n  Built over many releases by the platform team, e.g. for audits.\n"
            "  Use it to check a deployment's manifest.": "DESCRIPTION_LEAD Built over many releases by the platform"
            " team, e.g. for audits.",
            "description: Check a deployment's manifest. Use it when asked.": "DESCRIPTION_LEAD Check a deployment's"
            " manifest.",
            "description: check a manifest when asked": "DESCRIPTION_LEAD check a manifest when asked",
            # A semicolon joins two clauses of one sentence; it ends no sentence.
            "description: Audit a skill; Claude Code reads it. Use it when asked.": "DESCRIPTION_LEAD Audit a skill;"
            " Claude Code reads it.",
        }
        for frontmatter, expected in cases.items():
            with self.subTest(frontmatter=frontmatter):
                lines = self.tools(f"---\n{frontmatter}\n---\nBody.\n")
                self.assertEqual([expected], [line for line in lines if line.startswith("DESCRIPTION_LEAD")])

    def test_a_source_skill_the_model_may_start_names_its_trigger_scenario(self) -> None:
        write(self.root / "deploy-meta" / "alpha.json", "{}")
        skill = write(self.root / "skills" / "alpha" / "SKILL.md", "---\ndescription: Run.\n---\nBody.\n")
        scenarios = self.root / "tests" / "fixtures" / "skill-evals" / "alpha"
        write(scenarios / "review" / "scenario.json", '{"mode": "review", "requests": ["a"]}')
        code, lines, error = run("tools", str(skill))
        self.assertEqual(0, code, error)
        self.assertIn(f"NO_TRIGGER_SCENARIO {scenarios.as_posix()}", lines, "a review scenario judges no description")
        spec = write(
            scenarios / "description" / "scenario.json",
            '{"mode": "trigger", "requests": ["a", "b", "c"], "near_misses": ["d", "e"]}',
        )
        broken = write(scenarios / "broken" / "scenario.json", "{")
        _, lines, _ = run("tools", str(skill))
        found = [line for line in lines if line.startswith(("INVOCATION", "TRIGGER", "NO_"))]
        self.assertEqual(
            [
                "INVOCATION model",
                f"TRIGGER_SCENARIO_UNREADABLE {broken.as_posix()} not JSON:",
                f"TRIGGER_SCENARIO {spec.as_posix()} 3 2",
                "NO_ALLOWED_TOOLS",
            ],
            [found[0], found[1][: found[1].index(" not JSON:") + len(" not JSON:")], *found[2:]],
        )

    def test_a_trigger_scenario_after_an_unreadable_one_is_still_named(self) -> None:
        write(self.root / "deploy-meta" / "alpha.json", "{}")
        skill = write(self.root / "skills" / "alpha" / "SKILL.md", "---\ndescription: Run.\n---\nBody.\n")
        scenarios = self.root / "tests" / "fixtures" / "skill-evals" / "alpha"
        first = write(scenarios / "a-broken" / "scenario.json", '{"mode": "trigger", "requests": "Run it."}')
        second = write(scenarios / "b-description" / "scenario.json", '{"mode": "trigger", "requests": ["a"]}')
        _, lines, _ = run("tools", str(skill))
        self.assertEqual(
            [
                f"TRIGGER_SCENARIO_UNREADABLE {first.as_posix()} its requests is not a list",
                f"TRIGGER_SCENARIO {second.as_posix()} 1 0",
            ],
            [line for line in lines if line.startswith("TRIGGER")],
        )

    def test_a_trigger_scenario_whose_requests_or_near_misses_are_not_a_list_is_unreadable(self) -> None:
        write(self.root / "deploy-meta" / "alpha.json", "{}")
        skill = write(self.root / "skills" / "alpha" / "SKILL.md", "---\ndescription: Run.\n---\nBody.\n")
        spec = self.root / "tests" / "fixtures" / "skill-evals" / "alpha" / "description" / "scenario.json"
        cases = {
            '{"mode": "trigger", "requests": "Run it.", "near_misses": []}': "requests",
            '{"mode": "trigger", "requests": ["a"], "near_misses": {"d": 1}}': "near_misses",
            '{"mode": "trigger", "requests": ["a"], "near_misses": [], "unserved": "e"}': "unserved",
            '{"mode": "trigger"}': None,
        }
        for text, field in cases.items():
            with self.subTest(text=text):
                write(spec, text)
                _, lines, _ = run("tools", str(skill))
                expected = (
                    f"TRIGGER_SCENARIO {spec.as_posix()} 0 0"
                    if field is None
                    else f"TRIGGER_SCENARIO_UNREADABLE {spec.as_posix()} its {field} is not a list"
                )
                self.assertEqual([expected], [line for line in lines if line.startswith("TRIGGER")])

    def test_a_trigger_scenario_counts_its_unserved_requests_among_its_near_misses(self) -> None:
        # The evaluator runs the neighbours' requests and then the unserved ones as near misses, and the inventory
        # counted only the first, so a scenario whose only near misses were unserved was reported as having none.
        write(self.root / "deploy-meta" / "alpha.json", "{}")
        skill = write(self.root / "skills" / "alpha" / "SKILL.md", "---\ndescription: Run.\n---\nBody.\n")
        spec = self.root / "tests" / "fixtures" / "skill-evals" / "alpha" / "description" / "scenario.json"
        cases = {
            '{"mode": "trigger", "requests": ["a"], "near_misses": ["b", "c"], "unserved": ["d"]}': "1 3",
            '{"mode": "trigger", "requests": ["a"], "near_misses": [], "unserved": ["d", "e"]}': "1 2",
            '{"mode": "trigger", "requests": ["a"], "near_misses": ["b", "c"], "unserved": []}': "1 2",
        }
        for text, counts in cases.items():
            with self.subTest(text=text):
                write(spec, text)
                _, lines, _ = run("tools", str(skill))
                self.assertEqual(
                    [f"TRIGGER_SCENARIO {spec.as_posix()} {counts}"],
                    [line for line in lines if line.startswith("TRIGGER")],
                )

    def test_a_user_only_repository_or_deployed_skill_names_no_trigger_scenario(self) -> None:
        write(self.root / "deploy-meta" / "alpha.json", "{}")
        cases = {
            "user-only source skill": (
                self.root / "skills" / "alpha" / "SKILL.md",
                "---\ndescription: Run.\ndisable-model-invocation: true\n---\nBody.\n",
            ),
            "repository skill": (self.root / ".claude" / "skills" / "alpha" / "SKILL.md", "Body.\n"),
            "deployed copy": (self.root / "home" / ".claude" / "skills" / "alpha" / "SKILL.md", "Body.\n"),
        }
        for case, (path, text) in cases.items():
            with self.subTest(case=case):
                code, lines, error = run("tools", str(write(path, text)))
                self.assertEqual(0, code, error)
                self.assertEqual([], [line for line in lines if "TRIGGER_SCENARIO" in line])

    def test_frontmatter_it_cannot_read_fails_with_the_reason(self) -> None:
        cases = {
            "---\ndescription:\n  nested: value\n---\nBody.\n": "description: a nested mapping is not supported",
            "---\nmodel: [a, b]\n---\nBody.\n": "model must be a single value",
            "---\nname: x\nBody.\n": "frontmatter is not closed",
        }
        for text, reason in cases.items():
            with self.subTest(reason=reason):
                code, lines, error = run("tools", str(write(self.root / "SKILL.md", text)))
                self.assertEqual((1, ""), (code, error))
                self.assertEqual(1, len(lines))
                self.assertTrue(lines[0].startswith("FAILED "))
                self.assertIn(reason, lines[0])

    def test_keys_it_does_not_read_may_be_structured(self) -> None:
        lines = self.tools("---\ndescription: Run.\nhooks:\n  PreToolUse:\n    - matcher: Bash\n---\nBody.\n")
        self.assertEqual(
            ["MODEL none", "DESCRIPTION 4 1", "INVOCATION model", "DESCRIPTION_LEAD Run.", "NO_ALLOWED_TOOLS"], lines
        )

    def test_a_null_description_is_none(self) -> None:
        lines = self.tools("---\ndescription: null\n---\nBody.\n")
        self.assertEqual(["MODEL none", "DESCRIPTION 0 0", "INVOCATION model", "NO_ALLOWED_TOOLS"], lines)

    def test_missing_file_fails(self) -> None:
        code, lines, error = run("tools", str(self.root / "absent.md"))
        self.assertEqual((1, ""), (code, error))
        self.assertEqual(1, len(lines))
        self.assertTrue(lines[0].startswith("FAILED skill file not found"))

    def test_a_file_that_is_not_utf8_text_fails_instead_of_reading_as_empty(self) -> None:
        for content in ("---\nallowed-tools: Read\n---\ncaf\xe9\n".encode("cp1252"), b"---\n\0\n---\n"):
            with self.subTest(content=content):
                skill = write(self.root / "SKILL.md", content)
                code, lines, error = run("tools", str(skill))
                self.assertEqual((1, ""), (code, error))
                self.assertEqual([f"FAILED cannot read {skill.as_posix()}: not UTF-8 text"], lines)


class ScanTests(TemporaryTestCase):
    def test_cues_are_reported_with_lines_and_context(self) -> None:
        skill = write(
            self.root / "SKILL.md",
            "---\n"
            "description: parse every file in a loop\n"  # 2: frontmatter is skipped
            "---\n"
            "Find the skill and run `git rev-parse --show-toplevel`.\n"  # 4: no cue
            "Use `find . -name x` or `cat`.\n"  # 5
            "For each file, parse the output and sort it.\n"  # 6
            "Read the file and then search it for X.\n"  # 7
            "Start one `Agent` now.\n"  # 8
            'Run `Glob("**/*")` without a cap.\n'  # 9
            '`Grep("x", glob="**/*", head_limit=20)` is bounded.\n'  # 10
            "Write a Python script to normalize it.\n"  # 11
            "```bash\n"  # 12
            "find . -type f | wc -l\n"  # 13
            "python -c 'print(1)'\n"  # 14
            "```\n"
            "```text\n"
            "parse and sort for each\n"  # 17: prose cues do not apply in code
            "```\n",
        )
        code, lines, error = run("scan", str(skill))
        self.assertEqual(0, code, error)
        self.assertEqual(
            [
                (5, "shell-file-command"),
                (6, "loop"),
                (6, "rule-based-work"),
                (7, "read-then-search"),
                (8, "agent"),
                (9, "wide-glob"),
                (11, "generated-code"),
                (11, "rule-based-work"),
                (13, "shell-file-command"),
                (14, "generated-code"),
                (8, "subagent-reply"),  # the Agent delegation never bounds its reply
            ],
            [(int(line.split()[2]), line.split()[3]) for line in lines],
        )
        self.assertEqual(f"CUE {skill.as_posix()} 5 shell-file-command Use `find . -name x` or `cat`.", lines[0])

    def test_a_fenced_file_command_is_read_past_keywords_assignments_and_wrappers(self) -> None:
        for command in (
            "if true; then cat notes.txt; fi",
            "if grep -q x file; then :; fi",
            "A=1 grep x file",
            "time ls",
            "env LC_ALL=C sort < x | xargs wc -l",
            "nohup tail -f log",
            'bash -c "head -n 1 file"',
            # A lone `-` ends a shell's options, so the word after it is the script; a lone `+` is an option word.
            'bash -c - "head -n 1 file"',
            'bash + -c "head -n 1 file"',
            "eval sed -n 1p file",
            "{ ls; }",
        ):
            with self.subTest(command=command):
                skill = write(self.root / "SKILL.md", f"```bash\n{command}\n```\n")
                code, lines, error = run("scan", str(skill))
                self.assertEqual(0, code, error)
                self.assertIn(f"CUE {skill.as_posix()} 2 shell-file-command {command}", lines)
        # A quoted keyword is the program Bash runs, never a keyword before one.
        for command in ("git ls-files", "echo cat", "printf '%s' head", 'xargs "$tool" x', "'then' cat notes.txt"):
            with self.subTest(command=command):
                skill = write(self.root / "SKILL.md", f"```bash\n{command}\n```\n")
                code, lines, error = run("scan", str(skill))
                self.assertEqual(0, code, error)
                self.assertNotIn("shell-file-command", " ".join(lines))

    def test_a_program_no_reader_reads_is_named_among_the_programs_a_command_runs(self) -> None:
        # A wrapper option the table does not settle, or a builtin's use that runs text no reader reads, leaves its
        # program unread, so the reader names it by its UNREAD_PROGRAM word rather than passing it; a glob or brace
        # program's word ends with the marker for a part only running settles.
        unread = command_wrappers.UNREAD_PROGRAM
        self.assertEqual(
            [
                (1, ["timeout", "--sig", "TERM", "5", "git", "push"]),
                (1, [f"{unread}timeout --sig"]),
                (2, ["source", "lib.sh"]),
                (2, [f"{unread}source runs a file's commands"]),
                (3, [f"{{git,x}}{git_subcommands.UNREAD_PART}glob%", "push"]),
                (4, ["timeout", "--signal", "TERM", "5", "git", "push"]),
                (4, ["git", "push"]),
            ],
            skill_inventory.bash_programs(
                "timeout --sig TERM 5 git push\nsource lib.sh\n{git,x} push\ntimeout --signal TERM 5 git push\n"
            ),
        )

    def test_a_shell_whose_script_is_missing_or_unsettled_runs_no_file_command(self) -> None:
        # The script `bash -c` runs is a substitution's output, or none at all, so no command in it can be read; the
        # substitution itself runs `prepare`, no file command (`$(cat x)` would run cat).
        for command in ('bash -c "$(prepare)"', "bash -c"):
            with self.subTest(command=command):
                skill = write(self.root / "SKILL.md", f"```bash\n{command}\n```\n")
                code, lines, error = run("scan", str(skill))
                self.assertEqual(0, code, error)
                self.assertNotIn("shell-file-command", " ".join(lines))

    def test_inline_python_is_generated_code_in_every_interpreter_spelling(self) -> None:
        # The token is split so that a deployment, which renders this file, leaves it for the scan to read.
        token = "{{" + "PYTHON}}"
        for interpreter in (token, "python", "python3", "Python3"):
            for command in (f"{interpreter} -c 'print(1)'", f'{interpreter} -B -I -c "import sys"'):
                for place, content in (
                    ("fence", f"```bash\n{command}\n```\n"),
                    ("inline code", f"Run `{command}` to count them.\n"),
                ):
                    with self.subTest(command=command, place=place):
                        skill = write(self.root / "SKILL.md", content)
                        code, lines, error = run("scan", str(skill))
                        self.assertEqual(0, code, error)
                        self.assertEqual(["generated-code"], [line.split()[3] for line in lines])

    def test_code_given_to_an_interpreter_on_its_command_line_is_generated_code_in_every_form(self) -> None:
        token = "{{" + "PYTHON}}"
        for command in (
            f"{token} -Bc 'print(1)'",
            f"{token} -config",  # Python reads it as -c with the code onfig
            "python -X utf8 -c 'print(1)'",
            "python -Xutf8 -W ignore --check-hash-based-pycs never -c 'print(1)'",
            "python3.11 -c 'print(1)'",
            "python.exe -c 'x'",
            "/usr/bin/python3 -c 'x'",
            "py -c 'print(1)'",
            "py -3 -c 'print(1)'",
            "py -3.11-64 -I -c 'print(1)'",
            f'"{token}" -c "print(1)"',
            "echo 'print(1)' | python -",
            "echo 'print(1)' | python -B -",
            "git status && python3 -c 'x'",
            "node -e 'console.log(1)'",
            "node --no-warnings -pe '1'",
            "node --eval='1'",
            "node --env-file e.env -e 'console.log(1)'",
            "node -C dev -e 'console.log(1)'",
            "node --experimental-loader ./hooks.mjs -e '1'",
            "node --test-reporter ./report.mjs -p '1'",
            "node --permission --allow-fs-read ./data.js -p '1'",
            # Node reads an underscore in a long option's name as a dash.
            "node --no-warnings --experimental_loader ./hooks.mjs -e '1'",
            "node --test_reporter ./report.mjs --print '1'",
            "node --allow_fs-read ./data.js --eval='1'",
            # An option no table holds, whose next word may be its value.
            "node --title x -e '1'",
            "node --title x --no-warnings --redirect-warnings out.txt -pe '1'",
            "echo '1' | node --title x -",
            "pwsh -Command '1'",
            "pwsh -NoProfile -c '1'",
            "pwsh -cwa 'Get-Item $args' x",
            "pwsh -NoProfile -CommandWithArgs 'Get-Item $args' x",
            "powershell.exe -ExecutionPolicy Bypass -EncodedCommand ZQBjAGgAbwA=",
            # Windows PowerShell runs its first word that is no parameter as -Command's.
            "powershell 'Remove-Item x'",
            "powershell -NoProfile Get-Date",
            "powershell.exe -ExecutionPolicy Bypass Get-Date",
            "powershell -ep Bypass -WindowStyle Hidden -NonInteractive 'Get-Date'",
            "powershell -Version 5.1 -NoLogo Get-Date",
            "powershell -NoLogo -Unknown Get-Date",
            "PowerShell.exe Get-Date",
        ):
            for place, content in (
                ("fence", f"```bash\n{command}\n```\n"),
                ("inline code", f"Run `{command}` to count them.\n"),
            ):
                with self.subTest(command=command, place=place):
                    skill = write(self.root / "SKILL.md", content)
                    code, lines, error = run("scan", str(skill))
                    self.assertEqual(0, code, error)
                    self.assertIn("generated-code", [line.split()[3] for line in lines])

    def test_a_here_document_s_delimiter_is_read_in_ascii(self) -> None:
        # A long s folds to an ASCII letter when case is ignored.
        for delimiter, cued in (("EOF", True), ("eof", True), ("\u017f", False)):
            with self.subTest(delimiter=delimiter):
                skill = write(self.root / "SKILL.md", f"```bash\ncat <<{delimiter}\nx\n{delimiter}\n```\n")
                code, lines, error = run("scan", str(skill))
                self.assertEqual(0, code, error)
                self.assertEqual(cued, "generated-code" in [line.split()[3] for line in lines if line])

    def test_a_plain_python_command_is_not_generated_code(self) -> None:
        token = "{{" + "PYTHON}}"
        for command in (
            token + ' -B "${CLAUDE_SKILL_DIR}/scripts/count.py" -c 3',
            f"{token} -m json.tool -c",
            "python3 scripts/count.py --config -c",
            "python -X dev scripts/count.py -c",
            "py -3 scripts/count.py -c",
            f"{token}-c",
            "cpython -c 'print(1)'",
            "node scripts/count.js -e",
            "node -r ./setup.js scripts/count.js -e",
            "node --env-file e.env serve -p 8080",
            "node --env_file e.env serve -p 8080",
            "node --env_file=a_b.env serve -p 8080",
            # An option no table holds: the script after it, by its suffix, after `=`, or past one value.
            "node --no-warnings scripts/count.js -p 8080",
            "node --title x scripts/count.js -e",
            "node --title=x serve -p 8080",
            "node --title x serve -p 8080",
            "node --no-warnings --env-file e.env serve -p 8080",
            "node --title -- serve -p 8080",
            "pwsh -File scripts/count.ps1 -Command x",
            "pwsh -NoProfile -ExecutionPolicy Bypass -File x.ps1",
            "pwsh x.ps1",
            "pwsh -NoProfile x.ps1",
            "powershell -File x.ps1 Get-Date",
            "powershell -NoProfile -ExecutionPolicy Bypass -File x.ps1",
            "the .py file and py.typed -c",
        ):
            for place, content in (
                ("fence", f"```bash\n{command}\n```\n"),
                ("inline code", f"Run `{command}` to count them.\n"),
            ):
                with self.subTest(command=command, place=place):
                    skill = write(self.root / "SKILL.md", content)
                    code, lines, error = run("scan", str(skill))
                    self.assertEqual(0, code, error)
                    self.assertEqual([], [line for line in lines if line])

    def test_prose_naming_windows_powershell_is_not_generated_code_outside_a_code_span(self) -> None:
        for line, cued in (
            ("Windows PowerShell reads the profile first.\n", False),
            ("On Windows, powershell reads the profile first.\n", False),
            ("Run `powershell Get-Date` once.\n", True),
        ):
            with self.subTest(line=line):
                skill = write(self.root / "SKILL.md", line)
                code, lines, error = run("scan", str(skill))
                self.assertEqual(0, code, error)
                self.assertEqual(["generated-code"] if cued else [], [entry.split()[3] for entry in lines if entry])

    def test_a_runtime_prompt_s_writer_is_the_nearest_script_of_any_suffix_and_never_a_data_file(self) -> None:
        # A script whose suffix the search lacked was passed over for an earlier one, which wrote no prompt, and a
        # data file whose suffix starts with a script's was cut short and named.
        for name in ("write.rb", "write.pl", "write.php", "write.ts", "write.cjs", "write.py"):
            with self.subTest(name):
                skill = write(
                    self.root / "SKILL.md",
                    "```bash\n"
                    'python -B "${CLAUDE_SKILL_DIR}/scripts/list.py"\n'
                    f'run "{skill_inventory.SKILL_DIR_PREFIX}scripts/{name}"\n'
                    "cp ${CLAUDE_SKILL_DIR}/scripts/roles.json .\n"
                    "```\n"
                    "Start one subagent with this prompt: `Read <prompt file> and follow it.`\n",
                )
                _, lines, _ = run("scan", str(skill))
                self.assertEqual(
                    [f"RUNTIME_PROMPT {skill.as_posix()} 6 {skill_inventory.SKILL_DIR_PREFIX}scripts/{name}"],
                    [line for line in lines if line.startswith("RUNTIME_PROMPT ")],
                )

    def test_per_item_commands_relayed_output_replies_and_runtime_prompts(self) -> None:
        delegation = "Start one subagent per role with this prompt: `Read <prompt file> and follow it.`\n"
        skill = write(
            self.root / "SKILL.md",
            "For each pull request, run the prepare command.\n"  # 1
            "Show its stdout to the user as-is.\n"  # 2
            "```bash\n"
            'python -B "${CLAUDE_SKILL_DIR}/scripts/pipeline.py" prepare\n'  # 4: the command that writes the prompt
            "```\n" + delegation,  # 6
        )
        code, lines, error = run("scan", str(skill))
        self.assertEqual(0, code, error)
        self.assertEqual(
            [(1, "loop"), (1, "per-item-command"), (2, "relayed-output"), (6, "agent"), (6, "subagent-reply")],
            [(int(line.split()[2]), line.split()[3]) for line in lines if line.startswith("CUE ")],
        )
        self.assertEqual(
            [f"RUNTIME_PROMPT {skill.as_posix()} 6 " + "${CLAUDE_SKILL_DIR}/scripts/pipeline.py"],
            [line for line in lines if line.startswith("RUNTIME_PROMPT ")],
        )

        bounded = write(self.root / "bounded.md", delegation + "Each subagent must reply with exactly: DONE.\n")
        _, lines, _ = run("scan", str(bounded))
        self.assertEqual(
            [
                f"RUNTIME_PROMPT {bounded.as_posix()} 1 unknown",
                f"RUNTIME_PROMPT_UNSAMPLED {bounded.as_posix()} 1 not in a skill source tree",
            ],
            [line for line in lines if " agent " not in line],
            "a bounded reply is not flagged, and no earlier command names the writer",
        )

    def test_a_subagent_told_to_read_and_follow_any_placeholder_s_file_reads_a_runtime_prompt(self) -> None:
        # A script may write the file a subagent follows under any name, such as a BRIEF it prints; reading one only to
        # judge it hands the subagent no prompt.
        skill = write(
            self.root / "SKILL.md",
            "Start one read-only subagent per `BRIEF` line. Give each this prompt: `Read <file> and follow it.`\n"
            "Start one subagent with this prompt: `Read <brief>, and follow it exactly.`\n"
            "Read <notes> and summarize it for the user.\n",
        )
        _, lines, _ = run("scan", str(skill))
        self.assertEqual(
            [f"RUNTIME_PROMPT {skill.as_posix()} 1 unknown", f"RUNTIME_PROMPT {skill.as_posix()} 2 unknown"],
            [line for line in lines if line.startswith("RUNTIME_PROMPT ")],
        )

    def test_a_line_that_describes_subagents_cues_no_delegation(self) -> None:
        # A line that names a subagent only as what something is, as what it owns or a compound noun's modifier, as the
        # object of a clause that describes something else, under a negation, or in a status line's description starts
        # none; a line that names one as the doer of a task does, whatever verb gives it the task.
        skill = write(
            self.root / "SKILL.md",
            "- An agent in `.claude/agents` is a Claude Code subagent, read with the sub-agents page's fields.\n"  # 1
            "| Claude Code | `.claude/agents/**/*.md` | Each subagent's `name` and `description` |\n"  # 2
            "- `UNGUARDED_SUBAGENT`: the line starts a general-purpose subagent where a guarded type exists.\n"  # 3
            "- When the change adds or removes an `Agent` grant, update the metadata.\n"  # 4
            "- A skill that is usually run with `/name` and followed by work that starts subagents.\n"  # 5
            "- Add `--inline` when this session cannot start subagents, and never start a subagent twice.\n"  # 6
            "- State one start of the program for each subagent call; a name starting with `-` is skipped.\n"  # 7
            "Start one fresh subagent of type `reviewer` for each role.\n"  # 8
            "4. Check the runs, starting a fresh native subagent for each `RETRY`.\n"  # 9
            "If the Workflow tool refuses the script, start every role as a native subagent.\n"  # 10
            "Spawn a subagent to read it.\n"  # 11
            "Use the `Agent` tool for the search.\n"  # 12
            "- A subagent reads a prompt that the named script writes.\n",  # 13
        )
        _, lines, _ = run("scan", str(skill))
        self.assertEqual([8, 9, 10, 11, 12, 13], cued_lines(lines, "agent"))
        self.assertEqual([8], cued_lines(lines, "subagent-reply"))
        describing = "".join(skill.read_text(encoding="utf-8").splitlines(True)[:7])
        described = write(self.root / "described.md", describing)
        described_lines = skill_inventory.scan([described])
        self.assertEqual([], cued_lines(described_lines, "agent") + cued_lines(described_lines, "subagent-reply"))

    def test_a_subagent_named_as_a_word_a_condition_a_participle_or_a_printed_line_s_subject_is_no_agent_cue(
        self,
    ) -> None:
        # The forms a rubric uses to say what a subagent does elsewhere: the word quoted as itself, a subordinate
        # clause's subject, the start event's participle, a status line with arguments, and a compound noun.
        describing = [
            'prose names the tool\'s action ("read", "search", "subagent") without naming the tool.',
            "One start of the program for each call while the subagent runs.",
            "Warn that every subagent started later in the turn inherits the model.",
            "- Each `RUNTIME_PROMPT <file> <line>`: a subagent reads a prompt that the named script writes.",
            "- `RUNTIME_PROMPT_SAMPLE <sample> <tokens>`, the estimate; each file it tells the subagent to read.",
            "For each subagent invocation:",
            "The same rules hold for each model and effort a subagent starts on, wherever the skill sets it.",
            "Read as its configuration reference and its hooks, subagents, and rules pages describe.",
            "A subagent on haiku is cheaper, the docs say.",
            "Do not read the file, or hand it to a subagent.",
        ]
        skill = write(self.root / "SKILL.md", "".join(f"{line}\n" for line in describing))
        _, lines, _ = run("scan", str(skill))
        self.assertEqual([], cued_lines(lines, "agent"))

    def test_a_line_that_names_a_subagent_as_the_doer_of_a_task_is_an_agent_cue(self) -> None:
        # The verb that gives the task is open: a causative, a request, a hand-off, the tool's call, a noun subject, or
        # a passive's agent all make the subagent the doer.
        doing = [
            "Have a general-purpose subagent review each file.",
            "Ask a subagent to check the diff.",
            "Send each file to a subagent.",
            "Hand it to a general-purpose subagent.",
            "Call the `Agent` tool for each file.",
            "Invoke a subagent per role.",
            "Create one subagent per file.",
            "Fan out one subagent per file.",
            "Let a subagent check it.",
            "A general-purpose subagent reviews each file.",
            "Each file is reviewed by a subagent.",
            "Get the subagents to report back.",
            # audit-repository's: "at once" is no subordinate clause.
            "Start one reader per `BRIEF` line, all at once: in Claude Code a subagent that cannot edit.",
            "Without it, start a general-purpose subagent.",
            "Do not read the file, and hand it to a subagent.",
        ]
        skill = write(self.root / "SKILL.md", "".join(f"{line}\n" for line in doing))
        _, lines, _ = run("scan", str(skill))
        self.assertEqual(list(range(1, len(doing) + 1)), cued_lines(lines, "agent"))

    def source_skill(self, name: str = "alpha") -> Path:
        """A skill in a source tree whose subagent reads a prompt its script writes at runtime."""
        write(self.root / "deploy-meta" / f"{name}.json", "{}")
        return write(
            self.root / "skills" / name / "SKILL.md",
            "```bash\n"
            'python -B "${CLAUDE_SKILL_DIR}/scripts/pipeline.py" prepare\n'
            "```\n"
            "Start one subagent with this prompt: `Read <prompt file> and follow it.`\n"  # 4
            "Each subagent must reply with exactly: DONE.\n",
        )

    def test_a_runtime_prompt_with_no_sample_says_why(self) -> None:
        skill = self.source_skill()
        _, lines, _ = run("scan", str(skill))
        samples = (self.root / "docs" / "runtime-prompts" / "alpha").as_posix()
        self.assertEqual(
            [
                f"RUNTIME_PROMPT {skill.as_posix()} 4 " + "${CLAUDE_SKILL_DIR}/scripts/pipeline.py",
                f"RUNTIME_PROMPT_UNSAMPLED {skill.as_posix()} 4 no sample under {samples}",
            ],
            [line for line in lines if line.startswith("RUNTIME_PROMPT")],
        )

        loose = write(self.root / "loose" / "SKILL.md", skill.read_text(encoding="utf-8"))
        _, lines, _ = run("scan", str(loose))
        self.assertEqual(
            [f"RUNTIME_PROMPT_UNSAMPLED {loose.as_posix()} 4 not in a skill source tree"],
            [line for line in lines if line.startswith("RUNTIME_PROMPT_")],
        )

    def test_a_repository_skill_of_a_source_tree_keeps_its_samples_in_that_tree(self) -> None:
        # A skill under .claude/skills is the source tree's own, so its samples sit beside the shipped skills' samples;
        # a .claude/skills folder in a checkout that is no skill source tree keeps none.
        text = self.source_skill().read_text(encoding="utf-8")
        skill = write(self.root / ".claude" / "skills" / "beta" / "SKILL.md", text)
        write(self.root / "source.json", "{}")
        samples = self.root / "docs" / "runtime-prompts" / "beta"
        _, lines, _ = run("scan", str(skill))
        self.assertEqual(
            [f"RUNTIME_PROMPT_UNSAMPLED {skill.as_posix()} 4 no sample under {samples.as_posix()}"],
            [line for line in lines if line.startswith("RUNTIME_PROMPT_")],
        )

        brief = write(samples / "brief.txt", "Write the result to <temp>/result.json.\n")
        _, lines, _ = run("scan", str(skill))
        self.assertEqual(
            [f"RUNTIME_PROMPT_SAMPLE {brief.as_posix()} 10", f"REPLY_BOUNDED {brief.as_posix()} no"],
            [line for line in lines if line.startswith(("RUNTIME_PROMPT_", "REPLY_BOUNDED"))],
        )

        other = write(self.root / "other" / ".claude" / "skills" / "beta" / "SKILL.md", text)
        _, lines, _ = run("scan", str(other))
        self.assertEqual(
            [f"RUNTIME_PROMPT_UNSAMPLED {other.as_posix()} 4 not in a skill source tree"],
            [line for line in lines if line.startswith("RUNTIME_PROMPT_")],
        )

    def test_a_runtime_prompt_in_a_folder_whose_path_holds_a_space_keeps_its_line(self) -> None:
        text = self.source_skill().read_text(encoding="utf-8")
        for folder in ("space dir/my-skill", "two  spaces/my skill"):
            with self.subTest(folder=folder):
                skill = write(self.root / folder / "SKILL.md", text)
                code, lines, error = run("scan", str(skill))
                self.assertEqual(0, code, error)
                self.assertEqual(
                    [
                        f"RUNTIME_PROMPT {skill.as_posix()} 4 " + "${CLAUDE_SKILL_DIR}/scripts/pipeline.py",
                        f"RUNTIME_PROMPT_UNSAMPLED {skill.as_posix()} 4 not in a skill source tree",
                    ],
                    [line for line in lines if line.startswith("RUNTIME_PROMPT")],
                )

    def test_a_sample_is_measured_with_the_files_it_names_and_whether_it_bounds_the_reply(self) -> None:
        skill = self.source_skill()
        write(self.root / "skills" / "core" / "references" / "reviewer.md", "x" * 40 + "\n")
        write(self.root / "skills" / "core" / "scripts" / "check.py", "print()\n")
        samples = self.root / "docs" / "runtime-prompts" / "alpha"
        bounded = write(
            samples / "reviewer.txt",
            "Follow <source>\\skills\\core\\references\\reviewer.md, for what to review.\n"
            'Run python -B "<source>\\skills\\core\\scripts\\check.py" --run "<temp>\\run".\n'
            "Then reply with exactly: WROTE <temp>\\run\\result.json\n",
        )
        unbounded = write(samples / "synthesis.txt", "Write the result to <temp>/result.json.\n")
        write(samples / "notes.md", "Not a sample.\n")
        _, lines, _ = run("scan", str(skill), str(write(self.root / "skills" / "alpha" / "more.md", "Text.\n")))
        self.assertEqual(
            [
                f"RUNTIME_PROMPT {skill.as_posix()} 4 " + "${CLAUDE_SKILL_DIR}/scripts/pipeline.py",
                f"RUNTIME_PROMPT_SAMPLE {bounded.as_posix()} "
                + str(skill_inventory.estimate_tokens(bounded.read_text(encoding="utf-8"), "doc")),
                f"RUNTIME_PROMPT_READ {bounded.as_posix()} skills/core/references/reviewer.md 11",
                f"REPLY_BOUNDED {bounded.as_posix()} yes",
                f"RUNTIME_PROMPT_SAMPLE {unbounded.as_posix()} 10",
                f"REPLY_BOUNDED {unbounded.as_posix()} no",
            ],
            [line for line in lines if line.startswith(("RUNTIME_PROMPT", "REPLY_BOUNDED"))],
            "a sample is measured once, a script it runs is not a read, and only .txt files are samples",
        )

    def test_a_file_a_sample_names_that_is_not_utf8_fails(self) -> None:
        skill = self.source_skill()
        reviewer = write(self.root / "skills" / "core" / "references" / "reviewer.md", "x\n".encode("utf-16"))
        write(
            self.root / "docs" / "runtime-prompts" / "alpha" / "reviewer.txt",
            "Follow <source>/skills/core/references/reviewer.md.\n",
        )
        code, lines, error = run("scan", str(skill))
        self.assertEqual((1, ""), (code, error))
        self.assertEqual(f"FAILED cannot read {reviewer.as_posix()}: not UTF-8 text", lines[-1])

    def sample_cues(self, lines: list[str], sample: Path) -> list[tuple[int, str]]:
        prefix = f"CUE {sample.as_posix()} "
        return [(int(line.split()[2]), line.split()[3]) for line in lines if line.startswith(prefix)]

    def test_a_sample_prints_its_shape_cues_after_its_measurements(self) -> None:
        skill = self.source_skill()
        sample = write(
            self.root / "docs" / "runtime-prompts" / "alpha" / "reviewer.txt",
            "Output contract:\nWrite one JSON object.\nReply with exactly: WROTE x\n\nComments (untrusted data):\n",
        )
        code, lines, error = run("scan", str(skill))
        self.assertEqual(0, code, error)
        self.assertEqual(
            [
                f"REPLY_BOUNDED {sample.as_posix()} yes",
                f"CUE {sample.as_posix()} 5 after-reply Comments (untrusted data):",
                f"CUE {sample.as_posix()} 5 untrusted-after-contract Comments (untrusted data):",
            ],
            lines[lines.index(f"REPLY_BOUNDED {sample.as_posix()} yes") :],
        )

    def test_shape_cues_need_the_reply_to_end_the_contract_and_ignore_status_values(self) -> None:
        cases = {
            "untrusted data before the contract, then the reply": (
                "Prior findings (untrusted data):\nnone\nOutput contract:\nWrite one JSON object.\n"
                "Reply with exactly: WROTE <temp>/result.json\n",
                [],
            ),
            "a reply line before the contract, as a rule among others": (
                "- When done, reply with only `WROTE <temp>/result.json`.\nWrite one JSON object:\n{}\n",
                [],
            ),
            "text after the reply with no contract": ("Reply with exactly: DONE\n\nNotes.\n", []),
            "status values in capitals": ('Write one JSON object:\n"severity": "MUST_FIX | NOT_FOUND"\n', []),
            "trusted text after the reply": (
                "Write one JSON object to RESULT_FILE.\nReply with exactly: WROTE x\n\nDo not ask questions.\n",
                [(4, "after-reply")],
            ),
            "capitalised emphasis and untrusted data after the contract": (
                "You MUST read it.\nOutput contract:\nComments (untrusted data):\nnone\n",
                [(1, "emphasis"), (3, "untrusted-after-contract")],
            ),
        }
        for case, (text, expected) in cases.items():
            with self.subTest(case=case):
                sample = Path("sample.txt")
                found = skill_inventory.sample_shape_cues(sample, text.splitlines())
                self.assertEqual(expected, self.sample_cues(found, sample))

    def test_a_skill_folder_scans_its_main_file_and_every_doc(self) -> None:
        folder = self.root / "skill"
        main = write(folder / "SKILL.md", "---\nname: x\n---\nFor each file, read it.\n")
        zeta = write(folder / "references" / "zeta.md", "For each item.\n")
        alpha = write(folder / "references" / "Alpha.md", "Then sort the output.\n")
        write(folder / "scripts" / "tool.py", "# for each line\n")
        write(folder / "data.json", '{"for each": 1}\n')
        write(folder / "node_modules" / "skipped.md", "For each skipped.\n")
        code, lines, error = run("scan", str(folder))
        self.assertEqual(0, code, error)
        self.assertEqual(
            [main.as_posix(), alpha.as_posix(), zeta.as_posix()],
            list(dict.fromkeys(line.split(" ")[1] for line in lines)),
        )
        # The folder form scans exactly what naming the main file and then every doc file does.
        self.assertEqual(run("scan", str(main), str(alpha), str(zeta)), (code, lines, error))

    def test_a_folder_without_its_main_file_fails_before_any_output(self) -> None:
        folder = self.root / "no main"
        write(folder / "references" / "a.md", "For each item.\n")
        code, lines, error = run("scan", str(folder))
        self.assertEqual((1, ""), (code, error))
        self.assertEqual([f"FAILED no SKILL.md in {folder.as_posix()}"], lines)

    def test_long_lines_are_truncated(self) -> None:
        skill = write(self.root / "SKILL.md", "For each " + "x" * 300 + "\n")
        _, lines, _ = run("scan", str(skill))
        self.assertEqual(160, len(lines[0].split(" loop ", 1)[1]))
        self.assertTrue(lines[0].endswith("..."))

    def test_missing_files_fail_before_any_output(self) -> None:
        present = write(self.root / "SKILL.md", "For each item.\n")
        code, lines, error = run("scan", str(present), str(self.root / "absent.md"))
        self.assertEqual((1, ""), (code, error))
        self.assertEqual(1, len(lines))
        self.assertTrue(lines[0].startswith("FAILED file not found"))
        self.assertIn("absent.md", lines[0])

    def test_a_file_that_is_not_utf8_text_fails_before_any_output(self) -> None:
        present = write(self.root / "SKILL.md", "For each item.\n")
        legacy = write(self.root / "legacy.md", "For each caf\xe9.\n".encode("cp1252"))
        code, lines, error = run("scan", str(present), str(legacy))
        self.assertEqual((1, ""), (code, error))
        self.assertEqual([f"FAILED cannot read {legacy.as_posix()}: not UTF-8 text"], lines)

    def test_a_prose_line_that_starts_a_subagent_is_an_agent_cue(self) -> None:
        skill = write(
            self.root / "SKILL.md",
            "Start one subagent per file, and reply with DONE.\n"  # 1
            "Read the subagents' notes.\n"  # 2: names subagents, starts none
            "```text\nsubagent in a fence\n```\n",
        )
        _, lines, _ = run("scan", str(skill))
        self.assertEqual(
            [(1, "agent")],
            [(int(line.split()[2]), line.split()[3]) for line in lines if line.split()[3] == "agent"],
        )


PROSE_CUE_NAMES = {name for name, _ in skill_inventory.PROSE_CUES}


@pytest.mark.parametrize(
    ("line", "cue"),
    [
        # A flag chosen per printed line or value, after it or before it, or each printed path passed on.
        (
            "Invoke it with `--pull <pr>` for each `missing` and `--re-review <pr>` for each `stale`.",
            "assembled-arguments",
        ),
        ("Run it with one `--run` per `RUN` directory.", "assembled-arguments"),
        ("Pass `--repository-set <name>` when `set=` names one.", "assembled-arguments"),
        ('For a `SYNTHESIZED` line, the subject is `--synthesized "<title>"`.', "assembled-arguments"),
        ("Pass the main file followed by every `doc` path:", "assembled-arguments"),
        # Output split, grouped, keyed on a message's text, or renamed to a status.
        ("If it is too large, split its file list between two readers by directory.", "parsed-output"),
        ("Prepare the pull requests in groups of up to four.", "parsed-output"),
        ("- **`the run recorded no review; ...`**: the session ended early.", "parsed-output"),
        ("When it refuses, report it as `PINNED` below.", "parsed-output"),
        ("Use the label, such as `v2 F002`: review version `2` and finding `F002`.", "parsed-output"),
        # A last-seen value, a count, or a list of printed lines carried to a later step.
        ("Show the text of the last summary printed for each repository.", "carried-state"),
        ("Finish with how many were skipped.", "carried-state"),
        ("Run it with one argument per directory the first step printed.", "carried-state"),
        ("Keep a running total of the failures.", "carried-state"),
        # The follow-ups a change owes, decided by listed rules.
        ("After any frontmatter change to a skill, regenerate the reference.", "owed-by-rules"),
        ("When the change touches a skill's prompt, also run the evaluation.", "owed-by-rules"),
        ("Name the skills the change touched: a changed script or metadata.", "owed-by-rules"),
        ("Drift and polish go into the next milestone.", "owed-by-rules"),
        # A file or message drafted by hand.
        ("1. Write the title and the body from the repository's template, each to a file.", "hand-drafted"),
        ("1) Write the title and the body from the repository's template, each to a file.", "hand-drafted"),
        ("Copy the `RUNTIME`, `MATRIX`, and `SKIPPED` lines into the pull request.", "hand-drafted"),
        ("If it is empty, print `usage: tool <name>` and stop.", "hand-drafted"),
        ("Finish with `Processed <N> repositories.` from the count.", "hand-drafted"),
    ],
)
def test_a_deterministic_prose_shape_is_its_cue(line: str, cue: str, tmp_path: Path) -> None:
    skill = write(tmp_path / "SKILL.md", line + "\n")
    _, lines, _ = run("scan", str(skill))
    assert cue in [found.split()[3] for found in lines if found]


@pytest.mark.parametrize(
    "line",
    [
        # Flags the user chose, a flag with no printed value after its quantifier, and a pasted block.
        "Pass after the clone path each of `--cross-major` and `--unpin` that the user started it with.",
        'Add `--remove "<pr>"` for each removal and `--candidates` unless `--no-review` was given.',
        "Name each confirmed pull request with its own `--confirm`.",
        "Then add `--force` when given. Ask once for the run, never per pull request.",
        # A value shown once, a recommendation to split a file, and lines that come in groups.
        "Associate it using the finding's label, such as `v2 F002`, as the report shows it.",
        # A span of long s letters, which fold to an ASCII letter, holds no status word.
        "When it refuses, report it as `\u017f\u017f\u017f` below.",
        "Recommend splitting the body into reference files.",
        "`CONFLICT` lines come in groups of two or more versions.",
        "- **`judgment`**: the evaluation's result for that model.",
        # A no-break space after a dash opens no list item, so the line is no keyed item.
        "-\u00a0**`the run recorded no review; ...`**: the session ended early.",
        # A line the last command printed, with no per-item record, and a rule that sets no follow-up.
        "For each `ROLE` line the last `prepare` printed, start one subagent.",
        "Read the files the change touches and their tests.",
        "When the change sets or clears a flag, update the metadata.",
        "Decide whether the change touches that skill's prompt.",
        "The script names the shipped skills a change reaches.",
        # A script that drafts, a block pasted as printed, and a line the script prints.
        "It drafts the body from the repository's pull request template.",
        "Paste the lines between `CITATION BEGIN` and `CITATION END` into the pull request as they are.",
        "It prints `UPDATED <dashboard> rows=<count>` on success.",
        "File each finding as one issue written from the template its field names.",
    ],
)
def test_prose_a_script_already_does_or_the_user_decides_is_no_deterministic_prose_cue(
    line: str, tmp_path: Path
) -> None:
    skill = write(tmp_path / "SKILL.md", line + "\n")
    _, lines, _ = run("scan", str(skill))
    assert [found for found in lines if found and found.split()[3] in PROSE_CUE_NAMES] == []


def test_deterministic_prose_cues_skip_fences_and_frontmatter(tmp_path: Path) -> None:
    skill = write(
        tmp_path / "SKILL.md",
        "---\ndescription: Finish with how many were skipped.\n---\n```text\nFinish with how many were skipped.\n```\n",
    )
    code, lines, error = run("scan", str(skill))
    assert (code, [line for line in lines if line], error) == (0, [], "")


class StatusLineTests(TemporaryTestCase):
    """The status lines and exit codes a skill's Markdown names, compared with what its scripts print and exit with."""

    def skill(self, body: str, script: str = "", name: str = "tool.py") -> Path:
        folder = self.root / "repo" / "skills" / "alpha"
        write(self.root / "repo" / ".git" / "HEAD", "ref: refs/heads/main\n")
        write(folder / "SKILL.md", "---\nname: alpha\n---\n" + body)
        if script:
            write(folder / "scripts" / name, script)
        return folder

    def status(self, folder: Path) -> list[str]:
        code, lines, error = run("scan", str(folder))
        self.assertEqual((0, ""), (code, error))
        return [
            line
            for line in lines
            if line.startswith(("UNPRINTED ", "UNEXPLAINED ", "EXIT_MISMATCH ", "EXIT_UNREAD ", "UNREAD_EXIT "))
        ]

    def test_a_document_promising_a_line_no_script_prints_is_unprinted(self) -> None:
        folder = self.skill(
            "It prints `READY <run>` and then `DONE`, or `GONE <path>` when it removed one.\n",
            'import sys\n\ndef main() -> int:\n    print(f"READY {sys.argv}")\n    print("DONE")\n    return 0\n',
        )
        self.assertEqual([f"UNPRINTED {(folder / 'SKILL.md').as_posix()} 4 GONE"], self.status(folder))

    def test_a_status_word_or_exit_code_in_an_indented_code_block_is_no_statement(self) -> None:
        folder = self.skill(
            "It prints `READY`.\n\nFor example:\n\n    It prints `GONE <path>` and exits 3.\n\nThen stop.\n",
            'print("READY")\n',
        )
        self.assertEqual([], self.status(folder))
        main = folder / "SKILL.md"
        main.write_text(
            "---\nname: alpha\n---\nIt prints `READY`.\n\nIt prints `GONE <path>` and exits 3.\n", encoding="utf-8"
        )
        self.assertEqual(
            [f"UNPRINTED {main.as_posix()} 6 GONE", f"EXIT_MISMATCH {main.as_posix()} 6 3"],
            self.status(folder),
            "the same line read as prose is a statement",
        )

    def test_a_script_whose_output_cannot_be_measured_fails_the_scan_rather_than_printing_nothing(self) -> None:
        for name, content, reason in (
            ("tool.py", b"print('READY')\n\xff\n", "not UTF-8 text"),
            ("tool.sh", b"echo READY\n\xff\n", "not UTF-8 text"),
            ("binary.py", b"\xff\xfe\0", "not UTF-8 text"),
            ("broken.py", b"def (:\n", "not valid Python"),
        ):
            with self.subTest(name=name):
                folder = self.skill("It prints `READY` and then `DONE`.\n")
                script = folder / "scripts" / name
                script.parent.mkdir(parents=True, exist_ok=True)
                script.write_bytes(content)
                code, lines, _ = run("scan", str(folder))
                self.assertEqual((1, f"FAILED cannot read {script.resolve().as_posix()}: {reason}"), (code, lines[-1]))
                script.unlink()

    def test_a_script_with_a_long_sum_or_elif_chain_is_scanned_as_the_valid_python_it_is(self) -> None:
        # Each link of a chain nests its tree one level deeper; chains of these lengths were refused as not valid
        # Python while the tree was held to a document's limit of a hundred levels.
        for terms in (99, 100, 150):
            body = (
                "TOTAL = "
                + " + ".join(["1"] * terms)
                + "\n\nif TOTAL == 0:\n    pass\n"
                + "elif TOTAL:\n    pass\n" * terms
            )
            with self.subTest(terms=terms):
                folder = self.skill("It prints `READY` and then `DONE`.\n")
                script = folder / "scripts" / "tool.py"
                script.parent.mkdir(parents=True, exist_ok=True)
                script.write_text(f'{body}print("READY")\nprint("DONE")\n', encoding="utf-8")
                code, lines, error = run("scan", str(folder))
                self.assertEqual((0, ""), (code, error), lines)
                script.unlink()

    def test_a_script_past_the_readers_bound_fails_the_scan_as_python_it_does_not_follow(self) -> None:
        # A sum of 199 terms nests 201 levels: valid Python, so the line never calls it invalid.
        folder = self.skill("It prints `READY` and then `DONE`.\n")
        script = folder / "scripts" / "tool.py"
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text("TOTAL = " + " + ".join(["1"] * 199) + '\nprint("READY")\n', encoding="utf-8")
        code, lines, _ = run("scan", str(folder))
        self.assertEqual(
            (1, f"FAILED cannot read {script.resolve().as_posix()}: Python that nests deeper than the reader follows"),
            (code, lines[-1]),
        )

    def test_a_command_naming_a_script_that_does_not_exist_is_named_on_its_own_line(self) -> None:
        folder = self.skill(
            "Run it:\n\n```bash\n"
            'python -B "${CLAUDE_SKILL_DIR}/scripts/missing_tool.py" run --report "<insights.json>"'
            ' --data "${CLAUDE_SKILL_DIR}/references/data.json" --then "${CLAUDE_SKILL_DIR}/scripts/later.py"\n'  # 7
            "```\n\nThen `python -B tools/gone.py check` from the repository, and `python $HOME/x.py`.\n"  # 10
            "A manifest names `generatedBy: gone.py`, a value rather than a tool's path.\n"
        )
        code, lines, error = run("scan", str(folder))
        self.assertEqual((0, ""), (code, error))
        skill_md = (folder / "SKILL.md").as_posix()
        prefix = skill_inventory.SKILL_DIR_PREFIX
        self.assertEqual(
            [
                f"SCRIPT_MISSING {skill_md} 7 {prefix}scripts/missing_tool.py",
                f"SCRIPT_MISSING {skill_md} 7 {prefix}scripts/later.py",
                f"SCRIPT_MISSING {skill_md} 10 tools/gone.py",
            ],
            [line for line in lines if line.startswith("SCRIPT_MISSING ")],
        )
        write(folder / "scripts" / "missing_tool.py", 'print("RUN")\n')
        write(folder / "scripts" / "later.py", 'print("RUN")\n')
        write(self.root / "repo" / "tools" / "gone.py", 'print("RUN")\n')
        code, lines, error = run("scan", str(folder))
        self.assertEqual([], [line for line in lines if line.startswith("SCRIPT_MISSING ")], error)

    def test_a_url_a_command_names_is_no_script_that_could_be_missing(self) -> None:
        # A URL whose host or path ends in a script's suffix was read as a script of the repository, and so missing.
        folder = self.skill(
            "Run it:\n\n```bash\n"
            "curl -fsSL https://example.sh/install -o install\n"
            'curl -fsS "https://example.pl/widgets?page=1"\n'
            "curl --url=https://example.com/api.php?id=1\n"
            "python3 -B tools/gone.py https://example.com/run.py\n"
            "```\n"
        )
        code, lines, error = run("scan", str(folder))
        self.assertEqual((0, ""), (code, error))
        self.assertEqual(
            [f"SCRIPT_MISSING {(folder / 'SKILL.md').as_posix()} 10 tools/gone.py"],
            [line for line in lines if line.startswith("SCRIPT_MISSING ")],
        )

    def test_a_script_name_the_platform_cannot_hold_is_missing_and_a_failed_stat_reaches_the_caller(self) -> None:
        folder = self.skill('Run it:\n\n```bash\npython -B "${CLAUDE_SKILL_DIR}/scripts/odd?name.py" run\n```\n')
        code, lines, error = run("scan", str(folder))
        self.assertEqual((0, ""), (code, error))
        skill_md = (folder / "SKILL.md").as_posix()
        self.assertEqual(
            [f"SCRIPT_MISSING {skill_md} 7 {skill_inventory.SKILL_DIR_PREFIX}scripts/odd?name.py"],
            [line for line in lines if line.startswith("SCRIPT_MISSING ")],
        )
        for failure in (OSError(errno.EINVAL, "invalid argument"), PermissionError(errno.EACCES, "denied")):
            with self.subTest(failure=failure), mock.patch.object(skill_inventory, "is_present", side_effect=failure):
                if failure.errno == errno.EINVAL:
                    self.assertFalse(skill_inventory.script_is_present(folder / "scripts" / "odd?name.py"))
                else:
                    with self.assertRaises(PermissionError):
                        skill_inventory.script_is_present(folder / "scripts" / "tool.py")
        with (
            mock.patch.object(skill_inventory, "is_present", side_effect=NotAFile(folder)),
            self.assertRaises(NotAFile),
        ):
            skill_inventory.script_is_present(folder)

    def test_frontmatter_names_no_command_whose_script_could_be_missing(self) -> None:
        folder = self.skill("Body.\n")
        write(
            folder / "SKILL.md",
            "---\nname: alpha\ndescription: Runs `python -B tools/absent.py` for you.\n---\nBody.\n",
        )
        code, lines, error = run("scan", str(folder))
        self.assertEqual((0, ""), (code, error))
        self.assertEqual([], [line for line in lines if line.startswith("SCRIPT_MISSING ")])

    def test_a_document_and_its_script_that_agree_print_nothing(self) -> None:
        folder = self.skill(
            "Run it:\n\n```bash\n"
            'python -B "${CLAUDE_SKILL_DIR}/scripts/tool.py" run\n'
            "```\n\nIt prints `READY <run>`, or a last line `FAILED <reason>` and exits 1.\n",
            "from console import run_main\n\n"
            'def main() -> int:\n    print(f"READY {1}")\n    return 0\n\n'
            'if __name__ == "__main__":\n    run_main(main)\n',
        )
        self.assertEqual([], self.status(folder))

    def test_a_line_the_script_prints_that_the_document_never_names_is_unexplained(self) -> None:
        folder = self.skill(
            '```bash\npython -B "${CLAUDE_SKILL_DIR}/scripts/tool.py" run\n```\n\nIt prints `READY <run>`.\n',
            "def main(lines: list[str]) -> int:\n"
            '    print(f"READY {1}")\n'  # 2
            '    lines.append("NOTHING_TO_DO")\n'  # 3
            '    return ["STALE x"] and 0\n',  # 4: a listed string
        )
        script = (folder / "scripts" / "tool.py").as_posix()
        self.assertEqual(
            [f"UNEXPLAINED {script} 3 NOTHING_TO_DO", f"UNEXPLAINED {script} 4 STALE"], self.status(folder)
        )

    def test_values_a_script_compares_looks_up_or_passes_are_no_lines(self) -> None:
        folder = self.skill(
            '```bash\npython -B "${CLAUDE_SKILL_DIR}/scripts/tool.py"\n```\n',
            '"""DOCUMENTED <line> a docstring names it."""\n'
            "import os\n\n"
            "def main(state: str) -> int:\n"
            '    """INNER also a docstring."""\n'
            '    if state == "MERGED":\n'
            "        return 0\n"
            '    run(["git", "rev-parse", "HEAD"], key={"OPEN": 1}, name="OWNER")\n'
            '    return int(os.environ["GITHUB_STEP_SUMMARY"] or 0)\n',
        )
        self.assertEqual([], self.status(folder))

    def test_a_word_the_script_holds_anywhere_or_completes_from_a_prefix_is_printed(self) -> None:
        folder = self.skill(
            "It prints `RUNTIME <runtime> DISAGREES <level>`, `CONFIG_ERROR <file>`, and `OVERDUE <role>` lines.\n",
            "def main(severity: str, level: str) -> None:\n"
            '    print(f"RUNTIME x DISAGREES {level}")\n'
            '    print(f"CONFIG_{severity} file")\n'
            '    state = "overdue"\n'
            "    print(state.upper())\n",
        )
        self.assertEqual([], self.status(folder))

    def test_only_a_prose_line_about_output_names_lines_and_an_example_names_none(self) -> None:
        folder = self.skill(
            "No `SHOULD FIX` tier.\n"
            "Recommend a one-line reply such as `WROTE <path>`, which the subagent prints.\n"
            "```text\nIt prints `ABSENT` here.\n```\n",
            'print("PRESENT")\n',
        )
        self.assertEqual([], self.status(folder))

    def test_an_exit_code_no_script_uses_is_a_mismatch(self) -> None:
        folder = self.skill(
            "It exits 3 when the plan is stale, exit code 2 for a usage error, and exits 1 on a `FAILED` line.\n",
            "import argparse\nimport sys\n\nfrom console import run_main\n\n"
            "STALE = 4\n\n"
            "def main() -> int:\n    argparse.ArgumentParser().parse_args()\n    return STALE if sys.argv else 0\n",
        )
        console = self.root / "repo" / "skills" / "ejryan89-skill-core" / "scripts" / "console.py"
        write(console, "def run_main(main):\n    return main()\n")
        self.assertEqual([f"EXIT_MISMATCH {(folder / 'SKILL.md').as_posix()} 4 3"], self.status(folder))

    def test_an_exit_code_past_the_digit_limit_is_a_mismatch_as_stated(self) -> None:
        code = "1" + "0" * 5000
        folder = self.skill(f"It exits with code {code} when the plan is stale.\n", "import sys\n\nsys.exit(1)\n")
        self.assertEqual([f"EXIT_MISMATCH {(folder / 'SKILL.md').as_posix()} 4 {code}"], self.status(folder))

    def test_an_exit_code_stated_as_exit_code_of_is_read_from_its_own_group(self) -> None:
        # The second form of a stated code, whose number is the pattern's second group, the first being None.
        folder = self.skill("A stale plan is exit code of 5.\n", "import sys\n\nsys.exit(1)\n")
        self.assertEqual([f"EXIT_MISMATCH {(folder / 'SKILL.md').as_posix()} 4 5"], self.status(folder))

    def test_a_shell_exit_past_the_digit_limit_or_in_other_digits_is_no_code_read_but_an_unread_exit(self) -> None:
        script = "exit 3\nexit 1" + "0" * 5000 + "\nexit " + chr(0x0663) + "\n"
        for suffix in (".sh", ".ps1"):
            with self.subTest(suffix):
                facts = skill_inventory.shell_facts(script, suffix)
                self.assertEqual({0, 3}, facts.codes)
                self.assertEqual([2, 3], [line for line, _ in facts.unread])

    def test_a_stated_code_a_shell_exit_given_a_variable_may_give_is_unread_never_a_mismatch(self) -> None:
        # A shell exit given a variable was read as no exit, so the code it gives was a false EXIT_MISMATCH.
        for name, script, line in (
            ("run.sh", '#!/usr/bin/env bash\nrc=3\nexit "$rc"\n', 3),
            ("run.ps1", "$rc = 3\nexit $rc\n", 2),
        ):
            with self.subTest(name):
                folder = self.skill("It exits 3 when the input is malformed.\n", script, name)
                self.assertEqual(
                    self.unread_at(folder, 3, (folder / "scripts" / name, line, "$rc")), self.status(folder)
                )
                (folder / "scripts" / name).unlink()

    def test_exit_codes_come_from_exit_calls_and_named_constants(self) -> None:
        folder = self.skill(
            "It exits 3 or exits with status 5, never 2.\n",
            "import sys\n\nREFUSED = 5\n\n"
            "def stop() -> None:\n    sys.exit(3)\n\n"
            "def refuse() -> None:\n    raise SystemExit(REFUSED)\n",
        )
        self.assertEqual([], self.status(folder))
        write(folder / "SKILL.md", "---\nname: alpha\n---\nIt exits 2 on a usage error.\n")
        self.assertEqual(
            [f"EXIT_MISMATCH {(folder / 'SKILL.md').as_posix()} 4 2"], self.status(folder), "no argparse, no 2"
        )

    def test_an_annotated_final_or_nested_constant_gives_its_code_as_validation_reads_it(self) -> None:
        # exit_codes read a constant only from a plain module-level assignment, so each of these was a false
        # EXIT_MISMATCH for the code the script exits with.
        for case, constant in (
            ("annotated", "STALE: int = 3\n"),
            ("final", "from typing import Final\n\nSTALE: Final = 3\n"),
            ("final of int", "from typing import Final\n\nSTALE: Final[int] = 3\n"),
            ("nested in an if", "if sys.platform == 'win32':\n    STALE = 3\nelse:\n    STALE = 3\n"),
            ("nested in a with", "with open(__file__) as handle:\n    STALE = 3\n"),
            ("in a try's handler", "try:\n    import fast\nexcept ImportError:\n    STALE = 3\n"),
        ):
            with self.subTest(case):
                folder = self.skill(
                    "It exits 3 when the plan is stale.\n",
                    f"import sys\n\n{constant}\ndef stop() -> None:\n    sys.exit(STALE)\n",
                )
                self.assertEqual([], self.status(folder))

    def test_a_constant_an_import_names_is_read_in_the_skill_s_own_module_or_ejryan89_skill_core_s(self) -> None:
        folder = self.skill(
            "It exits 3 when the plan is stale, and 4 when it is held.\n",
            "import sys\n\nimport codes\nfrom codes import STALE\n\n"
            "def stop() -> None:\n    sys.exit(STALE)\n\n"
            "def hold() -> int:\n    return codes.HELD\n",
        )
        write(folder / "scripts" / "codes.py", "from typing import Final\n\nSTALE: Final = 3\nHELD = 4\n")
        self.assertEqual([], self.status(folder))
        core = self.root / "repo" / "skills" / "ejryan89-skill-core" / "scripts"
        write(core / "codes.py", "STALE = 3\nHELD = 4\n")
        (folder / "scripts" / "codes.py").unlink()
        self.assertEqual([], self.status(folder), "read in ejryan89-skill-core's scripts")

    def test_a_constant_a_package_holds_is_unread_since_the_scan_reads_no_subfolder(self) -> None:
        # The scan reads a scripts folder's own files, so a package's modules are none of the scripts the locator
        # looks among, and a constant one holds is unread, never a code the script does not exit with.
        for case, script, module, constant in (
            (
                "from the package",
                "import sys\n\nfrom pkg import STALE\n\ndef stop() -> None:\n    sys.exit(STALE)\n",
                "pkg",
                "STALE",
            ),
            (
                "from its module",
                "import sys\n\nimport pkg.codes\n\ndef stop() -> None:\n    sys.exit(pkg.codes.STALE)\n",
                "pkg.codes",
                "pkg.codes.STALE",
            ),
        ):
            with self.subTest(case):
                folder = self.skill("It exits 3 when the plan is stale.\n", script)
                write(folder / "scripts" / "pkg" / "__init__.py", "STALE = 3\n")
                write(folder / "scripts" / "pkg" / "codes.py", "STALE = 3\n")
                tool = folder / "scripts" / "tool.py"
                self.assertEqual(self.unread_at(folder, 3, (tool, 3, module), (tool, 6, constant)), self.status(folder))

    def test_a_stated_code_an_unread_constant_may_give_is_unread_never_a_mismatch(self) -> None:
        # A constant exit_codes cannot read was taken as no code at all, so the code it gives was a false
        # EXIT_MISMATCH MUST FIX; it is EXIT_UNREAD, for the auditor to check by hand.
        for case, constant, exits in (
            ("bound to an expression", "STALE = 2 + 1\n", [(6, "STALE")]),
            ("rebound", "STALE = 3\nSTALE += 1\n", [(7, "STALE")]),
            (
                "imported from a module the audit does not read",
                "from elsewhere import STALE\n",
                [(3, "elsewhere"), (6, "STALE")],
            ),
            ("relatively imported", "from .codes import STALE\n", [(3, ".codes"), (6, "STALE")]),
        ):
            with self.subTest(case):
                folder = self.skill(
                    "It exits 3 when the plan is stale.\n",
                    f"import sys\n\n{constant}\ndef stop() -> None:\n    sys.exit(STALE)\n",
                )
                tool = folder / "scripts" / "tool.py"
                self.assertEqual(self.unread_at(folder, 3, *((tool, *each) for each in exits)), self.status(folder))

    def test_an_unread_exit_in_any_script_makes_each_stated_code_no_script_gives_unread(self) -> None:
        # Each script's unread exits are kept, whichever script is read after it.
        for unread, plain in (("a_tool.py", "z_tool.py"), ("z_tool.py", "a_tool.py")):
            with self.subTest(unread):
                folder = self.skill(
                    "It exits 3 when the plan is stale.\n",
                    "import sys\n\nfrom elsewhere import STALE\n\ndef stop() -> None:\n    sys.exit(STALE)\n",
                    unread,
                )
                write(folder / "scripts" / plain, "import sys\n\nsys.exit(1)\n")
                tool = folder / "scripts" / unread
                self.assertEqual(
                    self.unread_at(folder, 3, (tool, 3, "elsewhere"), (tool, 6, "STALE")), self.status(folder)
                )
                (folder / "scripts" / unread).unlink()
                (folder / "scripts" / plain).unlink()

    def test_a_code_a_function_binds_itself_is_unread_never_a_mismatch(self) -> None:
        # A local or a parameter is the function's own, which the constant reading does not reach, so its code is
        # unread; it was read as no code, a false EXIT_MISMATCH.
        folder = self.skill(
            "It exits 3 when the plan is stale.\n",
            "import sys\n\nSTALE = 4\n\n"
            "def stop(code: int) -> None:\n    sys.exit(code)\n\n"
            "def held() -> int:\n    STALE = 3\n    return STALE\n\n"
            "def result(run) -> None:\n    sys.exit(run.returncode)\n",
        )
        tool = folder / "scripts" / "tool.py"
        self.assertEqual(
            self.unread_at(folder, 3, (tool, 6, "code"), (tool, 13, "run.returncode")), self.status(folder)
        )

    def unread_at(self, folder: Path, code: int, *exits: tuple[Path, int, str]) -> list[str]:
        """The EXIT_UNREAD line a stated code on SKILL.md's fourth line prints, and the UNREAD_EXIT line of each exit
        it rests on."""
        skill = (folder / "SKILL.md").as_posix()
        return [f"EXIT_UNREAD {skill} 4 {code}"] + [
            f"UNREAD_EXIT {path.as_posix()} {n} {text}" for path, n, text in exits
        ]

    def test_an_exit_given_a_parameter_or_a_local_is_named_by_its_script_line_and_expression(self) -> None:
        # An EXIT_UNREAD named no exit, so the auditor searched every script the skill reads by hand.
        for case, script, line, text in (
            ("a parameter", "import sys\n\ndef stop(code):\n    sys.exit(code)\n\nstop(3)\n", 4, "code"),
            (
                "a local",
                "import sys\n\ndef main() -> int:\n    code = 3\n    return code\n\nsys.exit(main())\n",
                5,
                "code",
            ),
        ):
            with self.subTest(case):
                folder = self.skill("It exits 3 when the plan is stale.\n", script)
                expected = self.unread_at(folder, 3, (folder / "scripts" / "tool.py", line, text))
                self.assertEqual(expected, self.status(folder))

    def test_an_exit_call_an_unpacking_binds_in_an_imported_module_is_named_where_it_is_written(self) -> None:
        # An unpacking: the reference to sys.exit is the exit the stated code rests on.
        folder = self.skill("It exits 3 when the plan is stale.\n", "import errs\n\nerrs.go()\n")
        write(folder / "scripts" / "errs.py", "import sys\na, b = sys.exit, 1\ndef go():\n    a(3)\n")
        self.assertEqual(
            self.unread_at(folder, 3, (folder / "scripts" / "errs.py", 2, "sys.exit")), self.status(folder)
        )

    def test_a_shell_exit_given_a_variable_is_named_by_its_word(self) -> None:
        # Bash's `rc=3; exit "$rc"`, and PowerShell's `exit $rc`.
        for name, script in (
            ("run.sh", '#!/usr/bin/env bash\nrc=3\nexit "$rc"\n'),
            ("run.ps1", "$rc = 3\n\nexit $rc\n"),
        ):
            with self.subTest(name):
                folder = self.skill("Run `bash ${CLAUDE_SKILL_DIR}/scripts/" + name + "`; it exits 3.\n", script, name)
                self.assertEqual(self.unread_at(folder, 3, (folder / "scripts" / name, 3, "$rc")), self.status(folder))
                (folder / "scripts" / name).unlink()

    def test_an_exit_a_function_of_an_imported_module_reaches_settles_where_it_is_written(self) -> None:
        # A for or with target, an unpacked call, and a registry keep a function whose own exit is read where it is
        # written, so a stated 3 settles and a stated 4 is a mismatch, as Python exits 0 or 3. Data-only references to
        # the function or a class, and a value that exits while the module is imported, run nothing the function's own
        # reading does not hold.
        three = "import sys\ndef three():\n    sys.exit(3)\n"
        for case, errs in (
            ("a for target", three + "for f in [three]:\n    pass\ndef go():\n    f()\n"),
            (
                "a with target",
                "import contextlib\n" + three + "with contextlib.nullcontext(three) as f:\n    pass\n"
                "def go():\n    f()\n",
            ),
            ("an unpacked call", three + "def make():\n    return three, 1\nrun, _ = make()\ndef go():\n    run()\n"),
            (
                "a registry",
                "from reg import REG, register\n"
                + three.replace("def three", "@register\ndef three")
                + "def go():\n    REG['three']()\n",
            ),
            ("a data attribute", three + "print(three.__name__)\ndef go():\n    return f'{three.__doc__}'\n"),
            (
                "a class's data",
                three + "class Job:\n    LIMIT = 2\ndef go():\n    return Job.LIMIT + 1, Job.__dict__\n",
            ),
            ("a value that exits on import", three + "ROOT = three()\ndef go():\n    return ROOT / 'x'\n"),
        ):
            for stated, expected in ((3, []), (4, ["EXIT_MISMATCH"])):
                with self.subTest(case, stated=stated):
                    folder = self.skill(f"It exits {stated} when the plan is stale.\n", "import errs\n\nerrs.go()\n")
                    write(folder / "scripts" / "errs.py", errs)
                    write(
                        folder / "scripts" / "reg.py",
                        "REG = {}\ndef register(f):\n    REG[f.__name__] = f\n    return f\n",
                    )
                    self.assertEqual(expected, [line.split()[0] for line in self.status(folder)])

    def test_a_literal_a_constant_and_an_imported_constant_settle_with_no_line(self) -> None:
        for case, script in (
            ("a literal", "import sys\n\nsys.exit(3)\n"),
            ("a module constant", "import sys\n\nSTALE = 3\n\nsys.exit(STALE)\n"),
            ("an imported constant", "import sys\n\nfrom codes import STALE\n\nsys.exit(STALE)\n"),
            (
                "a constant run_main's function returns",
                "from console import run_main\n\nfrom codes import STALE\n\n"
                "def main() -> int:\n    return STALE\n\nrun_main(main)\n",
            ),
        ):
            with self.subTest(case):
                folder = self.skill("It exits 3 when the plan is stale.\n", script)
                write(folder / "scripts" / "codes.py", "STALE = 3\n")
                write(folder / "scripts" / "beside.py", "import sys\n\ndef stop(code):\n    sys.exit(code)\n")
                self.assertEqual([], self.status(folder))

    def test_an_unread_exit_in_a_core_module_no_script_imports_hides_no_mismatch(self) -> None:
        # Every unread exit of every script read, ejryan89-skill-core's included, turned each stated code no read exit
        # gives into EXIT_UNREAD, hiding a real mismatch; a core module a script imports is reached.
        core = self.root / "repo" / "skills" / "ejryan89-skill-core" / "scripts"
        for imports, reached in (("", False), ("import helper\n\n", True)):
            with self.subTest(reached=reached):
                folder = self.skill("It exits 3 when the plan is stale.\n", imports + "import sys\n\nsys.exit(4)\n")
                write(core / "helper.py", "import sys\n\ndef stop(code):\n    sys.exit(code)\n")
                expected = (
                    self.unread_at(folder, 3, (core / "helper.py", 4, "code"))
                    if reached
                    else [f"EXIT_MISMATCH {(folder / 'SKILL.md').as_posix()} 4 3"]
                )
                self.assertEqual(expected, self.status(folder))

    def test_a_script_beside_a_command_a_wrapper_runs_is_reached(self) -> None:
        # A command runs a sibling's shell wrapper, which execs a Python script beside it: that script is reached,
        # though no import names it, and the exec, the wrapper's end, exits with the code of a program the inventory
        # does not tie to the script it names, so it is one exit to read.
        folder = self.skill(
            '```bash\nbash "${CLAUDE_SKILL_DIR}/../other/scripts/run.sh"\n```\nIt exits 3 when stale.\n'
        )
        other = folder.parent / "other" / "scripts"
        write(other / "run.sh", '#!/usr/bin/env bash\nexec python3 "$(dirname "$0")/x.py"\n')
        write(other / "x.py", "import sys\n\ndef stop(c):\n    sys.exit(c)\n\nstop(3)\n")
        skill = (folder / "SKILL.md").as_posix()
        self.assertEqual(
            [
                f"EXIT_UNREAD {skill} 7 3",
                f'UNREAD_EXIT {(other / "run.sh").resolve().as_posix()} 2 exec python3 "$(dirname "$0")/x.py"',
                f"UNREAD_EXIT {(other / 'x.py').resolve().as_posix()} 4 c",
            ],
            self.status(folder),
        )

    def test_a_run_main_of_the_skill_s_own_reached_other_than_by_its_plain_call_is_unread_never_a_mismatch(
        self,
    ) -> None:
        # A run_main of the script's own exits with what its parameter returns, read only at the calls its module makes
        # by its plain name: through an alias that exit was read nowhere, no code, and through an import of it from
        # another module, though the importer's call was unread, the module's own reading left the exit to callers
        # it never saw, so a stated 3 was a mismatch either way.
        runner = "def run_main(main):\n    raise SystemExit(main())\n"
        go = "def go():\n    return 3\n"
        for case, script, extra, unread in (
            ("an alias", runner + go + "runner = run_main\nrunner(go)\n", "", ("tool.py", 2, "main()")),
            ("an import", "from runner import run_main\n" + go + "run_main(go)\n", runner, ("tool.py", 4, "run_main")),
        ):
            with self.subTest(case):
                folder = self.skill("It exits 3 when the plan is stale.\n", script)
                if extra:
                    write(folder / "scripts" / "runner.py", extra)
                name, line, written = unread
                self.assertEqual(
                    self.unread_at(folder, 3, (folder / "scripts" / name, line, written)), self.status(folder)
                )
                (folder / "scripts" / "runner.py").unlink(missing_ok=True)

    def test_a_class_below_another_module_s_class_that_sets_its_own_code_is_unread_never_a_mismatch(self) -> None:
        # A class whose base another module gives, which may be a SystemExit subclass, and that sets its own code was
        # read as no exit class: the module's reading of its base held 3, the class's own 7 was read nowhere, and a
        # stated 7 was a mismatch though Python exits 7.
        usage = "class Usage(SystemExit):\n    def __init__(self):\n        super().__init__(3)\n"
        for case, body in (
            ("by super given its base", "    def __init__(self):\n        super(Usage, self).__init__(7)\n"),
            ("by its code", "    def __init__(self):\n        super().__init__()\n        self.code = 7\n"),
        ):
            with self.subTest(case):
                script = f"from errors import Usage\n\nclass Stale(Usage):\n{body}\nraise Stale()\n"
                folder = self.skill("It exits 7 when the plan is stale.\n", script)
                write(folder / "scripts" / "errors.py", usage)
                self.assertEqual(
                    self.unread_at(folder, 7, (folder / "scripts" / "tool.py", 3, "Stale")), self.status(folder)
                )

    def test_a_script_in_a_language_the_inventory_does_not_read_is_unread_never_a_failed_scan(self) -> None:
        # A Node script a command ran was read as Bash, which the grammar refuses, and the scan ended FAILED, so a skill
        # that ships one was not audited at all. Its codes are unread, and each status word its text holds may
        # be a line it prints, so one the Markdown never names is still unexplained.
        for name in ("check_lock.js", "check_lock.mjs", "check_lock.cjs", "check_lock.ts", "check_lock.JS"):
            with self.subTest(name):
                folder = self.skill(
                    "Run `node ${CLAUDE_SKILL_DIR}/scripts/" + name + "`. It prints `STALE` and exits 4 when the lock "
                    "file is stale.\n",
                    'const fs = require("fs");\nif (fs.readFileSync("package-lock.json", "utf8").includes("stale")) '
                    '{\n  console.log("STALE");\n  process.exit(4);\n}\nconsole.log("FRESH");\n',
                    name,
                )
                suffix = name.rpartition(".")[2]
                script = folder / "scripts" / name
                self.assertEqual(
                    [
                        *self.unread_at(folder, 4, (script, 1, f"<the whole .{suffix} script, not read>")),
                        f"UNEXPLAINED {script.as_posix()} 6 FRESH",
                    ],
                    self.status(folder),
                )
                script.unlink(missing_ok=True)

    def test_a_ruby_perl_or_php_script_beside_a_python_one_is_unread_never_a_mismatch(self) -> None:
        # A command's script was found by its suffix, and these had none the inventory knew, so what only such a script
        # prints and exits with was judged against the Python script alone: a false UNPRINTED and EXIT_MISMATCH.
        for program, name, text in (
            ("ruby", "check.rb", 'puts "BROKEN #{widget}"\nexit 3\n'),
            ("perl", "check.pl", 'print "BROKEN $x";\nexit 3;\n'),
            ("php", "check.php", '<?php\necho "BROKEN $x";\nexit(3);\n'),
        ):
            with self.subTest(name):
                command = f"{program} {skill_inventory.SKILL_DIR_PREFIX}scripts/{name}"
                folder = self.skill(
                    f"Run `{command}`. It prints `BROKEN` and exits 3 when a widget is broken.\n\n"
                    "Then run `python3 ${CLAUDE_SKILL_DIR}/scripts/list.py`, whose `SEEN` lines need nothing.\n",
                    text,
                    name,
                )
                write(folder / "scripts" / "list.py", 'print("SEEN widget")\n')
                script = folder / "scripts" / name
                suffix = name.rpartition(".")[2]
                self.assertEqual(
                    self.unread_at(folder, 3, (script, 1, f"<the whole .{suffix} script, not read>")),
                    self.status(folder),
                )
                main = folder / "SKILL.md"
                fenced = main.read_text(encoding="utf-8").replace(f"Run `{command}`. It", "Run the check. It")
                write(main, f"{fenced}\n```bash\n{command} widgets\n```\n")
                self.assertEqual(
                    self.unread_at(folder, 3, (script, 1, f"<the whole .{suffix} script, not read>")),
                    self.status(folder),
                )
                _, lines, _ = run("inventory", str(folder))
                self.assertEqual(
                    ["scripts/" + name, "scripts/list.py"],
                    sorted(line.split()[-1] for line in lines if line.startswith("FILE helper ")),
                )
                script.unlink()

    def test_a_line_a_script_not_read_completes_at_run_time_is_printed(self) -> None:
        # A word's start a Node template string completes, as CONFIG_ in `CONFIG_${kind}`, was not read, so a line the
        # script does print was unprinted.
        folder = self.skill(
            "Run `node ${CLAUDE_SKILL_DIR}/scripts/check.js`. It prints `CONFIG_MISSING` when no file is found.\n",
            "const kind = process.argv[2];\nconsole.log(`CONFIG_${kind}`);\n",
            "check.js",
        )
        self.assertEqual([], self.status(folder))

    def test_an_exit_whose_code_comes_from_elsewhere_is_unread_never_a_mismatch(self) -> None:
        # Each was read as no exit, or a bare exit as 0, so a code the script does exit with was a false EXIT_MISMATCH,
        # a MUST FIX its author could not satisfy without rewriting a correct script.
        upstream = "git rev-parse --abbrev-ref '@{upstream}'"
        for case, name, script, line, text in (
            (
                "argparse's own exit",
                "check_plan.py",
                "import argparse\nfrom pathlib import Path\n\nparser = argparse.ArgumentParser()\n"
                'parser.add_argument("plan")\narguments = parser.parse_args()\n'
                'if "stale" in Path(arguments.plan).read_text(encoding="utf-8"):\n'
                '    parser.exit(3, "STALE the plan is stale\\n")\nprint("FRESH")\n',
                8,
                "parser.exit(3, 'STALE the plan is stale\\n')",
            ),
            (
                "a failing command under set -e",
                "check_pushed.sh",
                f'set -euo pipefail\n{upstream} >/dev/null\necho "PUSHED"\n',
                1,
                "set -euo pipefail",
            ),
            (
                "a bare exit",
                "check_pushed.sh",
                f'if ! {upstream} >/dev/null 2>&1; then\n    echo "NO_UPSTREAM"\n    false\n    exit\nfi\n'
                'echo "PUSHED"\n',
                4,
                "exit",
            ),
            ("the last command's status", "check_pushed.sh", f"echo CHECKING\n{upstream} >/dev/null\n", 2, upstream),
            (
                "an exec of a script the scan does not read",
                "check_plan.sh",
                'here="$(dirname "$0")"\nexec python3 "$here/lib/plan.py" "$@"\n',
                2,
                'exec python3 "$here/lib/plan.py" "$@"',
            ),
            (
                "os.execv",
                "check_plan.py",
                "import os\nimport sys\nfrom pathlib import Path\n\n"
                "checker = Path(__file__).parent / 'lib' / 'plan.sh'\n"
                "os.execv('/bin/bash', ['bash', str(checker), *sys.argv[1:]])\n",
                6,
                "os.execv('/bin/bash', ['bash', str(checker), *sys.argv[1:]])",
            ),
        ):
            with self.subTest(case):
                code = 1 if name == "check_pushed.sh" else 3
                folder = self.skill(f"It exits {code} when the check fails.\n", script, name)
                self.assertEqual(
                    self.unread_at(folder, code, (folder / "scripts" / name, line, text)), self.status(folder)
                )
                (folder / "scripts" / name).unlink()

    def test_a_bash_script_s_end_that_settles_keeps_a_stated_code_no_exit_gives_a_mismatch(self) -> None:
        # An if whose condition fails exits 0, and a function's definition exits 0, so neither end may give the code.
        skill = (self.root / "repo" / "skills" / "alpha" / "SKILL.md").as_posix()
        for case, scripts in (
            ("an if that ends the script", {"check.sh": 'if grep -q stale plan.md; then echo "STALE"; exit 3; fi\n'}),
            (
                "a function library beside a Python script",
                {"common.sh": 'say() { echo "$1"; }\n', "check.py": "import sys\n\nsys.exit(3)\n"},
            ),
            ("an end on echo", {"check.sh": "exit 3\necho DONE\n"}),
            ("an empty script", {"check.sh": "# nothing yet\n", "check.py": "import sys\n\nsys.exit(3)\n"}),
            ("an exec of redirections alone", {"check.sh": "exec >log 2>&1\nexec 3>&1\nexit 3\n"}),
        ):
            with self.subTest(case):
                folder = self.skill("It exits 4 when the plan is stale.\n")
                for name, script in scripts.items():
                    write(folder / "scripts" / name, script)
                self.assertEqual([f"EXIT_MISMATCH {skill} 4 4"], self.status(folder))
                for name in scripts:
                    (folder / "scripts" / name).unlink()

    def test_a_script_a_command_starts_with_errexit_is_unread_at_its_first_line(self) -> None:
        # Bash given -e exits with the status of the first command that fails, so the script's codes are not only its
        # own exits.
        starts: tuple[str, ...] = (
            "bash -e",
            "bash -eu",
            "sh -e",
            "bash -o errexit",
            "bash -e -o functrace",
            "bash --rcfile f -e",
        )
        # A + option before -e, and -o grouped after another letter, taking the next word as its name.
        starts += ("bash +x -e", "bash -xo errexit")
        for shell in starts:
            with self.subTest(shell):
                folder = self.skill(
                    "Run it:\n\n```bash\n" + shell + " ${CLAUDE_SKILL_DIR}/scripts/check.sh\n```\n\n"
                    "It exits 1 when the branch has no upstream.\n",
                    "git fetch --quiet\nexit 0\n",
                    "check.sh",
                )
                script = (folder / "scripts" / "check.sh").as_posix()
                self.assertEqual(
                    [
                        f"EXIT_UNREAD {(folder / 'SKILL.md').as_posix()} 10 1",
                        f"UNREAD_EXIT {script} 1 <started with errexit: SKILL.md line 7>",
                    ],
                    self.status(folder),
                )
        # Pins: a shell given no errexit, one given -c, which runs its string in a child that is not given -e, one that
        # turns errexit off, and one whose first word that is no option is another script, which the shell runs in
        # place of this one, the skill's script its argument.
        # A long option is the shell's own, though its letters hold an e; a word after -o's name is no option; +c is
        # no option bash takes.
        for shell in (
            "bash -x",
            "bash -ec",
            "bash +e",
            "bash -e other.sh",
            "bash --verbose",
            "bash -o errexit x.sh",
            "bash -e +c",
        ):
            with self.subTest(shell):
                folder = self.skill(
                    "Run it:\n\n```bash\n" + shell + " ${CLAUDE_SKILL_DIR}/scripts/check.sh\n```\n\n"
                    "It exits 1 when it fails.\n",
                    "git fetch --quiet\nexit 0\n",
                    "check.sh",
                )
                self.assertEqual([f"EXIT_MISMATCH {(folder / 'SKILL.md').as_posix()} 10 1"], self.status(folder))
        # A repository skill names the script from the repository root.
        folder = self.skill(
            "Run it:\n\n```bash\nbash -e skills/alpha/scripts/check.sh\n```\n\n"
            "It exits 1 when the branch has no upstream.\n",
            "git fetch --quiet\nexit 0\n",
            "check.sh",
        )
        self.assertEqual(
            [
                f"EXIT_UNREAD {(folder / 'SKILL.md').as_posix()} 10 1",
                f"UNREAD_EXIT {(folder / 'scripts' / 'check.sh').as_posix()} 1 <started with errexit: SKILL.md line 7>",
            ],
            self.status(folder),
        )

    def test_a_powershell_script_under_the_stop_preference_exits_1_and_no_other_code_it_does_not_give(self) -> None:
        # The issue's skill: pwsh exits 1 when the lock file cannot be read, which was a false EXIT_MISMATCH.
        run_it = 'Run it:\n\n```powershell\npwsh -File "${CLAUDE_SKILL_DIR}/scripts/check.ps1"\n```\n\n'
        script = (
            "$ErrorActionPreference = 'Stop'\nGet-Content -Path package-lock.json | Out-Null\n"
            'Write-Output "FRESH"\nexit 0\n'
        )
        folder = self.skill(
            run_it + "It prints `FRESH`, and exits 1 when the lock file cannot be read.\n", script, "check.ps1"
        )
        self.assertEqual([], self.status(folder))
        # A terminating error gives 1 and only 1, so a stated 2 is still a code no exit gives.
        folder = self.skill(
            run_it + "It prints `FRESH`, and exits 2 when the lock file cannot be read.\n", script, "check.ps1"
        )
        self.assertEqual([f"EXIT_MISMATCH {(folder / 'SKILL.md').as_posix()} 10 2"], self.status(folder))
        # The code only settles a stated one, as a Python script's 1 does: a skill that states none gets no line.
        folder = self.skill(run_it + "It prints `FRESH`.\n", script, "check.ps1")
        self.assertEqual([], self.status(folder))

    def test_a_script_not_read_names_no_unread_exit_when_every_stated_code_settles(self) -> None:
        folder = self.skill(
            "Run `node ${CLAUDE_SKILL_DIR}/scripts/check.js`. It exits 3 when the plan is stale.\n",
            "import sys\n\nsys.exit(3)\n",
        )
        script = write(folder / "scripts" / "check.js", 'console.log("READY");\nprocess.exit(5);\n')
        self.assertEqual([f"UNEXPLAINED {script.as_posix()} 1 READY"], self.status(folder))

    def test_no_unread_exit_is_named_when_every_stated_code_settles(self) -> None:
        folder = self.skill(
            "It exits 3 when the plan is stale.\n", "import sys\n\ndef stop(code):\n    sys.exit(code)\n\nsys.exit(3)\n"
        )
        self.assertEqual([], self.status(folder))

    def test_argparse_imported_by_name_exits_2_and_an_uncaught_exception_exits_1(self) -> None:
        # Exit 2 was read only for `import argparse`, and 1 only through run_main or an exit call, though any Python
        # script that raises exits 1.
        for case, script, code in (
            ("argparse by name", "from argparse import ArgumentParser\n\nArgumentParser().parse_args()\n", 2),
            ("argparse below a name", "import argparse as a\n\na.ArgumentParser().parse_args()\n", 2),
            ("an uncaught exception", "print('READY')\n", 1),
        ):
            with self.subTest(case):
                folder = self.skill(f"It exits {code} when the input is malformed.\n", script)
                self.assertEqual([], self.status(folder))

    def test_a_constant_a_later_assignment_replaces_gives_only_its_last_value(self) -> None:
        # Every literal binding was unioned, so the 3 the script never exits with was read as a code it does.
        for case, constant in (
            ("at the top", "STALE = 3\nSTALE = 4\n"),
            ("in one if arm", "if sys.platform == 'win32':\n    STALE = 3\n    STALE = 4\nelse:\n    STALE = 4\n"),
        ):
            with self.subTest(case):
                folder = self.skill(
                    "It exits 3 when the plan is stale.\n",
                    f"import sys\n\n{constant}\ndef stop() -> None:\n    sys.exit(STALE)\n",
                )
                self.assertEqual([f"EXIT_MISMATCH {(folder / 'SKILL.md').as_posix()} 4 3"], self.status(folder))

    def test_a_name_a_function_declares_global_or_binds_only_in_a_nested_scope_is_the_module_s(self) -> None:
        # A global the function assigns is the module's, bound otherwise than to a literal, so its code is unread; a
        # name only a nested function binds is the module's constant, read as 3.
        folder = self.skill(
            "It exits 3 when the plan is stale.\n",
            "import sys\n\nSTALE = 3\n\ndef stop() -> None:\n    global STALE\n    STALE = 3\n    sys.exit(STALE)\n",
        )
        self.assertEqual(self.unread_at(folder, 3, (folder / "scripts" / "tool.py", 8, "STALE")), self.status(folder))
        folder = self.skill(
            "It exits 3 when the plan is stale.\n",
            "import sys\n\nSTALE = 3\n\n"
            "def stop() -> None:\n    def helper() -> None:\n        STALE = 9\n    sys.exit(STALE)\n",
        )
        self.assertEqual([], self.status(folder))

    def test_a_name_a_function_or_lambda_binds_itself_is_not_the_module_s_constant_and_is_unread(self) -> None:
        for case, function, line in (
            ("a lambda parameter", "handler = lambda STALE: sys.exit(STALE)\n", 5),
            (
                "an except name",
                "def stop() -> None:\n    try:\n        pass\n    except OSError as STALE:\n        sys.exit(STALE)\n",
                9,
            ),
            (
                "a match capture",
                "def stop(x) -> None:\n    match x:\n        case STALE:\n            sys.exit(STALE)\n",
                8,
            ),
            (
                "a nested definition",
                "def stop() -> None:\n    def STALE() -> None:\n        pass\n    sys.exit(STALE)\n",
                8,
            ),
        ):
            with self.subTest(case):
                folder = self.skill("It exits 3 when the plan is stale.\n", f"import sys\n\nSTALE = 3\n\n{function}")
                self.assertEqual(
                    self.unread_at(folder, 3, (folder / "scripts" / "tool.py", line, "STALE")), self.status(folder)
                )

    def test_quit_a_code_keyword_a_bare_system_exit_and_a_message_exit_as_validation_reads_them(self) -> None:
        # The exit calls were exit, _exit, and SystemExit given a positional code, so each of these was a false
        # EXIT_MISMATCH: quit, a code given by its keyword, a SystemExit raised as the class, which exits 0, and a
        # message, which Python prints and exits 1 for.
        folder = self.skill(
            "It exits 0 when nothing is stale.\nIt exits 1 with a message.\n"
            "It exits 3, exits 4, or exits 5 on each refusal.\n",
            "import os\nimport sys\n\n"
            "def done() -> None:\n    raise SystemExit\n\n"
            "def stale() -> None:\n    sys.exit('the plan is stale')\n\n"
            "def refuse() -> None:\n    quit(3)\n\n"
            "def held() -> None:\n    exit(code=4)\n\n"
            "def gone() -> None:\n    os._exit(status=5)\n",
        )
        self.assertEqual([], self.status(folder))

    def test_an_exit_call_python_refuses_for_its_arguments_exits_1_whatever_code_it_names(self) -> None:
        # sys.exit takes its code by position alone and SystemExit takes no keyword, so each call below raises
        # TypeError and exits 1; it was read as exiting 4, an EXIT_MISMATCH against a SKILL.md that named 1 alone.
        folder = self.skill(
            "It exits 1 on a refusal.\n",
            "import sys\n\n"
            "def held() -> None:\n    sys.exit(code=4)\n\n"
            "def raised() -> None:\n    raise SystemExit(code=4)\n",
        )
        self.assertEqual([], self.status(folder))

    def test_a_code_an_exit_call_unpacks_from_its_arguments_is_unread(self) -> None:
        # changed: an unpacked argument was read as no exit, so the 4 OPTIONS gives was a false EXIT_MISMATCH.
        folder = self.skill(
            "It exits 3 or exits 4.\n",
            "import sys\n\nOPTIONS = {'code': 4}\n\n"
            "def refuse(code: str) -> None:\n    exit(code=3)\n    exit(**OPTIONS)\n    sys.exit(*code)\n",
        )
        tool = folder / "scripts" / "tool.py"
        self.assertEqual(self.unread_at(folder, 4, (tool, 7, "**OPTIONS"), (tool, 8, "*code")), self.status(folder))

    def test_an_exit_call_is_read_by_the_name_its_imports_resolve_never_by_a_methods_name(self) -> None:
        # The calls were matched by their last name, so stack.exit(5) read as an exit with 5, and an exit imported
        # under another name, such as os._exit as leave, was not read at all. A method named exit is no exit call,
        # but it may be argparse's, of a parser built where the script does not show, so it is unread, never a code
        # and never no exit; smtp.quit is no exit at all.
        folder = self.skill(
            "It exits 3, exits 4, or exits 5 on a refusal.\n",
            "import sys as system\nfrom os import _exit as leave\n\n"
            "def close(smtp, stack, parser) -> None:\n"
            "    smtp.quit(5)\n    stack.exit(5)\n    parser.exit(status=5, message='usage')\n\n"
            "def refuse() -> None:\n    system.exit(3)\n\n"
            "def stop() -> None:\n    leave(status=4)\n",
        )
        tool = folder / "scripts" / "tool.py"
        self.assertEqual(
            self.unread_at(folder, 5, (tool, 6, "stack.exit(5)"), (tool, 7, "parser.exit(status=5, message='usage')")),
            self.status(folder),
        )

    def test_a_shell_script_prints_what_it_echoes_and_exits_with_what_it_exits(self) -> None:
        folder = self.skill(
            '```bash\nbash "${CLAUDE_SKILL_DIR}/scripts/update.sh"\n```\n\n'
            "It prints `UP_TO_DATE <sha>` and exits 0, or exits 4.\n",
            '#!/usr/bin/env bash\n# PINNED in a comment prints nothing\necho "UP_TO_DATE $sha"\n'
            'echo "PINNED $ref"\nexit 3\n',
            name="update.sh",
        )
        script = (folder / "scripts" / "update.sh").as_posix()
        self.assertEqual(
            [f"EXIT_MISMATCH {(folder / 'SKILL.md').as_posix()} 8 4", f"UNEXPLAINED {script} 4 PINNED"],
            self.status(folder),
        )

    def test_a_repository_tool_is_explained_by_its_skill_and_a_sibling_skills_script_is_not(self) -> None:
        folder = self.skill(
            "```bash\npython -B tools/canary.py\n"
            'python -B "${CLAUDE_SKILL_DIR}/../core/scripts/pipeline.py" run\n```\n\n'
            "The pipeline prints `ROLE <id>` lines.\n"
        )
        tool = write(self.root / "repo" / "tools" / "canary.py", 'print("DEPLOYED x")\n')
        write(folder.parent / "core" / "scripts" / "pipeline.py", 'print("ROLE x")\nprint("NOTE x")\n')
        write(folder.parent / "core" / "scripts" / "records.py", 'print("RECORDED x")\n')
        write(folder.parent / "core" / "scripts" / "test_pipeline.py", 'print("SUITE_ONLY x")\n')
        self.assertEqual([f"UNEXPLAINED {tool.resolve().as_posix()} 1 DEPLOYED"], self.status(folder))
        write(
            folder / "SKILL.md",
            "---\nname: alpha\n---\n```bash\npython -B tools/canary.py\n"
            'python -B "${CLAUDE_SKILL_DIR}/../core/scripts/pipeline.py" run\n```\n\n'
            "It prints `DEPLOYED <id>`, then `RECORDED <x>`, never `SUITE_ONLY <x>`.\n",
        )
        self.assertEqual(
            [f"UNPRINTED {(folder / 'SKILL.md').as_posix()} 9 SUITE_ONLY"],
            self.status(folder),
            "the scripts beside a script the skill runs count, its suites never",
        )

    def test_skill_cores_failed_line_counts_and_its_own_lines_do_where_the_skill_reaches_them(self) -> None:
        # Any ejryan89-skill-core script's lines settled a word the Markdown names, so a core module no script of the
        # skill imports hid an UNPRINTED word; only a core module the skill reaches prints for it.
        folder = self.skill(
            "It prints `UNSAFE <path>` or `FAILED <reason>` lines.\n", 'from console import run_main\n\nprint("OK x")\n'
        )
        unprinted = [f"UNPRINTED {(folder / 'SKILL.md').as_posix()} 4 UNSAFE"]
        self.assertEqual(unprinted, self.status(folder))
        write(folder.parent / "ejryan89-skill-core" / "scripts" / "guard.py", 'print(f"UNSAFE {1}")\n')
        self.assertEqual(unprinted, self.status(folder))
        write(folder / "scripts" / "tool.py", 'from console import run_main\nimport guard\n\nprint("OK x")\n')
        self.assertEqual([], self.status(folder))

    def test_a_prefix_a_reached_script_prints_completes_a_word_whatever_the_scripts_read_after_it_print(self) -> None:
        # Each reached script adds the prefixes it prints, so a core module read after the script that prints CONFIG_
        # leaves CONFIG_ERROR completed.
        folder = self.skill("It prints `CONFIG_ERROR <file>` lines.\n", 'import guard\n\nprint(f"CONFIG_{1} file")\n')
        write(folder.parent / "ejryan89-skill-core" / "scripts" / "guard.py", 'print("OK x")\n')
        self.assertEqual([], self.status(folder))

    def test_a_skill_core_module_s_exit_settles_a_stated_code_only_where_the_skill_reaches_it(self) -> None:
        # Any ejryan89-skill-core script's exits settled a code the Markdown states, so a core module no script of the
        # skill imports hid an EXIT_MISMATCH; only a core module the skill reaches exits for it.
        folder = self.skill("It exits 3 when the plan is stale.\n", "import sys\n\nsys.exit(4)\n")
        write(
            folder.parent / "ejryan89-skill-core" / "scripts" / "guard.py",
            "import sys\n\ndef stop():\n    sys.exit(3)\n",
        )
        self.assertEqual([f"EXIT_MISMATCH {(folder / 'SKILL.md').as_posix()} 4 3"], self.status(folder))
        write(folder / "scripts" / "tool.py", "import sys\nimport guard\n\nguard.stop()\nsys.exit(4)\n")
        self.assertEqual([], self.status(folder))
        command = '```bash\npython -B "${CLAUDE_SKILL_DIR}/../ejryan89-skill-core/scripts/stop.py"\n```\n\n'
        write(folder / "SKILL.md", f"---\nname: alpha\n---\n{command}It exits 3 when the plan is stale.\n")
        write(folder / "scripts" / "tool.py", "import sys\n\nsys.exit(4)\n")
        write(folder.parent / "ejryan89-skill-core" / "scripts" / "stop.py", "import sys\n\nsys.exit(3)\n")
        self.assertEqual([], self.status(folder))  # a core script a command runs is reached

    def test_a_skill_that_holds_and_runs_no_script_compares_nothing(self) -> None:
        folder = self.skill("It prints `NOWHERE <x>` and exits 9.\n")
        self.assertEqual([], self.status(folder))

    def test_a_script_named_outside_the_skill_compares_nothing_more(self) -> None:
        folder = self.skill(
            '```bash\npython -B "${CLAUDE_SKILL_DIR}/scripts/tool.py"\npython -B "$HOME/x.py"\n```\n\n'
            "It prints `BROKEN <x>`.\n",
            "x = 1\n",
        )
        self.assertEqual([f"UNPRINTED {(folder / 'SKILL.md').as_posix()} 9 BROKEN"], self.status(folder))

    def test_scanning_files_compares_no_status_lines(self) -> None:
        folder = self.skill("It prints `GONE <x>`.\n", 'print("HERE")\n')
        _, lines, _ = run("scan", str(folder / "SKILL.md"))
        self.assertEqual([], [line for line in lines if line])


class InstructionsTests(unittest.TestCase):
    def test_every_line_the_script_prints_has_a_stated_handling(self) -> None:
        # The fact names the script prints: a string, or an f-string's leading text, that starts with an upper-case
        # name followed by a space or ending there. Tool names are data, not facts, and so are the keys of a
        # module-level sanction, such as LANGUAGE_READER_ALLOWED, which name the constants it excuses.
        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        sanction_keys = {
            id(key)
            for statement in tree.body
            if isinstance(statement, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id.endswith("_ALLOWED") for target in statement.targets)
            and isinstance(statement.value, ast.Dict)
            for key in statement.value.keys
        }
        printed: set[str] = set()
        for node in ast.walk(tree):
            if id(node) in sanction_keys:
                continue
            if isinstance(node, ast.JoinedStr) and node.values and isinstance(node.values[0], ast.Constant):
                node = node.values[0]
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                match = re.match(r"([A-Z][A-Z0-9]+(?:_[A-Z0-9]+)*)(?: |$)", node.value)
                if match and match.group(1) not in skill_inventory.KNOWN_TOOLS:
                    printed.add(match.group(1))
        self.assertLess({"FAILED", "NO_MAIN", "DECLARED_UNREADABLE", "NO_ALLOWED_TOOLS", "RUNTIME_PROMPT"}, printed)
        skill = SCRIPT.parents[1]
        instructions = "\n".join(
            path.read_text(encoding="utf-8")
            for path in (skill / "SKILL.md", *(skill / "references" / name for name in REFERENCE_FILES))
        )
        self.assertEqual(
            [], sorted(name for name in printed if not re.search(rf"`{name}(?:[ `])", instructions)), "unhandled"
        )


class TemplateValueTests(unittest.TestCase):
    def test_every_template_value_the_skill_requires_is_one_a_command_or_grant_uses(self) -> None:
        # A value only a sentence names promises what no command reads, as a home folder the script never searches
        # would, and the deployment would require it for that sentence alone.
        skill = SCRIPT.parents[1]
        lines = (skill / "SKILL.md").read_text(encoding="utf-8").splitlines()
        languages, _ = skill_inventory.parse_fences(lines)
        start = skill_inventory.body_start(lines)
        commands = [line for index, line in enumerate(lines) if index < start or languages[index] is not None]
        used = set(re.findall(r"\{\{([A-Z_]+)\}\}", "\n".join(commands)))
        metadata = json.loads((skill.parents[1] / "deploy-meta" / f"{skill.name}.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(used), sorted(metadata["required_vars"]))


class ExitContractTests(TemporaryTestCase):
    """The process-level contract: 1 with a last stdout line FAILED for a failure, 2 for usage alone."""

    def test_a_missing_input_exits_1_with_failed_on_stdout(self) -> None:
        completed = execute("inventory", str(self.root / "absent"))
        self.assertEqual(1, completed.returncode)
        self.assertEqual("", completed.stderr)
        self.assertTrue(completed.stdout.splitlines()[-1].startswith("FAILED skill directory not found"))

    def test_output_survives_a_console_that_cannot_encode_it(self) -> None:
        # A Windows pipe defaults to a legacy code page, and every fact names its file as it is named.
        skill = write(self.root / "skill → ✓" / "SKILL.md", "For each item.\n")
        completed = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "scan", str(skill)],
            capture_output=True,
            env={**os.environ, "PYTHONIOENCODING": "cp1252"},
            check=False,
        )
        self.assertEqual(0, completed.returncode, completed.stderr.decode("utf-8", "replace"))
        self.assertEqual(
            [f"CUE {skill.as_posix()} 1 loop For each item."], completed.stdout.decode("utf-8").splitlines()
        )


# Claude Code compares the command's text, quotes included: `*` matches any text, a pattern without one
# matches exactly, and the legacy `prefix:*` matches the prefix followed by arguments. Claude Code 2.1.288
# on Windows denied the unquoted form below for the quoted command and ran the quoted form, in both shells.
@pytest.mark.parametrize(
    ("pattern", "command", "expected"),
    [
        ('python -B "${CLAUDE_SKILL_DIR}/scripts/*', 'python -B "${CLAUDE_SKILL_DIR}/scripts/a.py" --help', True),
        ("python -B ${CLAUDE_SKILL_DIR}/scripts/* *", 'python -B "${CLAUDE_SKILL_DIR}/scripts/a.py" --help', False),
        ("git rev-parse --show-toplevel", "git rev-parse --show-toplevel", True),
        ("git rev-parse --show-toplevel", "git rev-parse --show-toplevel x", False),
        ("git rev-parse:*", "git rev-parse --git-dir", True),
        ("git rev-parse:*", "git rev-parsed", False),
        ("ls *", "ls -la", True),
        ("ls *", "lsof", False),
        # A `*` at the end after a space, as the only wildcard, also matches the bare command; without the space
        # it continues the word.
        ("ls *", "ls", True),
        ("ls:*", "ls", True),
        ("ls*", "lsof", True),
        ("* --help *", "npm --help", False),
        ('python -B "${CLAUDE_SKILL_DIR}/scripts/a.py" *', 'python -B "${CLAUDE_SKILL_DIR}/scripts/a.py"', True),
        ("python tools/a.py *", "python tools/a.py --write", True),
        ("python tools/a.py *", "python tools/a.py/../../b.py", False),
        ("python tools/a.py*", "python tools/a.py/../../b.py", True),
        # No path is normalized, so a pattern ending in a folder also matches a `..` path out of it, and one
        # ending at a script's closing quote matches only that script.
        (
            'python -B "${CLAUDE_SKILL_DIR}/scripts/*',
            'python -B "${CLAUDE_SKILL_DIR}/scripts/../../core/scripts/config.py" write x',
            True,
        ),
        (
            'python -B "${CLAUDE_SKILL_DIR}/../core/scripts/a.py" *',
            'python -B "${CLAUDE_SKILL_DIR}/../core/scripts/a.py" run',
            True,
        ),
        (
            'python -B "${CLAUDE_SKILL_DIR}/../core/scripts/a.py" *',
            'python -B "${CLAUDE_SKILL_DIR}/../core/scripts/a.py/../config.py" write x',
            False,
        ),
        (
            'python -B "${CLAUDE_SKILL_DIR}/scripts/a.py" *',
            'python -B "${CLAUDE_SKILL_DIR}/scripts/a.py/../../../core/scripts/config.py" write x',
            False,
        ),
    ],
)
def test_grant_patterns_match_as_claude_code_does(pattern: str, command: str, expected: bool) -> None:
    assert expected == skill_inventory.grants(pattern, command)


@pytest.mark.parametrize(
    ("pattern", "command", "expected"),
    [
        ("git status *", "git status --short && rm -rf build", False),
        ("git status *", "git status ; rm -rf build", False),
        ("git status *", "git status || rm -rf build", False),
        ("git status *", "git status | rm -rf build", False),
        ("git status *", "git status && git status --short", True),
        ("git *", 'git commit -m "a && b; c | d"', True),
        ("git *", "git commit -m 'a && b'", True),
        ("git *", "git log 2>&1", True),
    ],
)
def test_a_joined_command_is_granted_only_when_the_pattern_matches_each_command(
    pattern: str, command: str, expected: bool
) -> None:
    assert expected == skill_inventory.grants(pattern, command)


def test_a_grant_covers_what_a_pattern_with_any_text_for_each_wildcard_matches() -> None:
    # The reading a grant had before it was read piece by piece, whose every `*` tried each length of text in turn.
    commands = [*short_texts("ab ", 5), "a\nb", "a:b", "a.b", "ab*"]
    for pattern in [*short_texts("ab *", 5), "a:*", "a*:*", "*:*", "a.*b", "a*b*:*"]:
        written = pattern[:-2] + " *" if pattern.endswith(":*") else pattern
        expression = re.compile(".*".join(re.escape(part) for part in written.split("*")), re.DOTALL)
        bare = written[:-2] if written.endswith(" *") and written.count("*") == 1 else None
        for command in commands:
            expected = command == bare or expression.fullmatch(command) is not None
            assert skill_inventory.grants_one(pattern, command) == expected, (pattern, command)


class CountedCommand(str):
    """A command that counts the searches made of it."""

    __slots__ = ("searches",)

    @override
    def find(self, *arguments: Any) -> int:
        self.searches = getattr(self, "searches", 0) + 1
        return super().find(*arguments)


def test_a_grant_searches_a_command_once_for_each_piece_between_its_wildcards() -> None:
    command = CountedCommand("a" * 100 + "c")
    assert not skill_inventory.grants_one("a*a*a*a*b", command)
    assert not hasattr(command, "searches"), "a command that lacks the grant's last piece is not searched"
    assert not skill_inventory.grants_one("a*a*b*a*c", command)
    assert command.searches == 2
    covered = CountedCommand("a" * 100 + "c")
    assert skill_inventory.grants_one("a*a*a*a*c", covered)
    assert covered.searches == 3


def test_a_command_is_split_at_each_operator_outside_quotes_and_escapes() -> None:
    assert skill_inventory.command_parts("a && b || c; d | e 'f; g' \"h | i\" | j \\&& k") == [
        "a",
        "b",
        "c",
        "d",
        "e 'f; g' \"h | i\"",
        "j \\&& k",
    ]


@pytest.mark.parametrize(
    "arguments",
    [
        pytest.param((), id="no-command"),
        pytest.param(("unknown",), id="unknown-command"),
        pytest.param(("inventory",), id="inventory-without-a-directory"),
    ],
)
def test_a_usage_error_exits_2(arguments: tuple[str, ...]) -> None:
    completed = execute(*arguments)
    assert completed.returncode == 2
    assert completed.stdout == ""
    assert "usage:" in completed.stderr


# Every line skill_inventory.py prints that is a measurement or a location rather than a check, and so rests on no
# guidance; a new line belongs here or among the checks.
MEASUREMENT_LINES = frozenset(
    {
        "AGENT",
        "AGENT_CLAUDE_MD",
        "AGENT_MODEL",
        "AGENT_TOOLS",
        "AGENT_UNREADABLE",
        "ALLOWED",
        "AMBIGUOUS",
        "AVAILABLE",
        "CARRIED_BY",
        "COMMIT",
        "CUE",
        "DECLARED",
        "DECLARED_UNREADABLE",
        "DESCRIPTION_LEAD",
        "FAILED",
        "FILE",
        "FINDINGS",
        "IMPLIED",
        "LEFT_OUT",
        "NOT_A_CHECK",
        "NOT_FOUND",
        "NO_ALLOWED_TOOLS",
        "NO_FINDINGS_FILE",
        "NO_MAIN",
        "OUTSIDE_UNREAD",
        "PINNED_UNREADABLE",
        "PLUGIN",
        "PLUGINS_UNREADABLE",
        "PLUGIN_CARRIES",
        "REPO",
        "REPORT",
        "REPOSITORY_CODE",
        "RUNTIME",
        "RUNTIME_NEEDS",
        "RUNTIME_PROMPT_READ",
        "RUNTIME_PROMPT_SAMPLE",
        "RUNTIME_UNDECLARED",
        "RUNTIME_UNREADABLE",
        "SCOPE",
        "SCRIPT_UNREAD",
        "SKILL_DIR",
        "SKILL_FILE",
        "STOP",
        "SUBAGENT_EFFORT",
        "SUBAGENT_MODEL",
        "TOTAL",
        "TRIGGER_SCENARIO",
        "TRIGGER_SCENARIO_UNREADABLE",
        "UNREADABLE",
        "UNREAD_EXIT",
        "USED",
        "WITHHELD",
    }
)
PROVENANCE = SCRIPT.parents[1] / "references" / "provenance.json"
# The reference files that hold the rules SKILL.md has the agent apply to the lines the script prints.
REFERENCE_FILES = ("judgment.md", "delegation-and-model.md")


def test_every_line_the_script_prints_is_a_check_or_a_measurement() -> None:
    printed = set(skill_inventory.python_facts(SCRIPT.read_text(encoding="utf-8")).lines)
    assert set() == skill_inventory.CHECK_LINES & MEASUREMENT_LINES
    assert sorted(printed) == sorted(skill_inventory.CHECK_LINES | MEASUREMENT_LINES)


def test_the_cues_are_the_ones_scan_names() -> None:
    assert {
        "after-reply",
        "agent",
        "assembled-arguments",
        "carried-state",
        "emphasis",
        "generated-code",
        "hand-drafted",
        "loop",
        "owed-by-rules",
        "parsed-output",
        "per-item-command",
        "read-then-search",
        "relayed-output",
        "rule-based-work",
        "shell-file-command",
        "subagent-reply",
        "unknown-fence",
        "untrusted-after-contract",
        "wide-glob",
    } == skill_inventory.CUE_NAMES


def test_every_check_has_a_provenance_entry_and_every_entry_names_a_check() -> None:
    entries = json.loads(PROVENANCE.read_text(encoding="utf-8"))["checks"]
    assert sorted(skill_inventory.CHECKS - set(entries)) == [], "checks without an entry"
    assert sorted(set(entries) - skill_inventory.CHECKS) == [], "entries without a check"
    assert sorted(skill_inventory.CHECKS) == sorted(check_provenance.load(PROVENANCE, skill_inventory.CHECKS))


def test_provenance_names_each_source_of_a_check_and_refuses_a_measurement() -> None:
    code, lines, _ = run("provenance", "DOC_NO_TOC", "FILE", "UNSCOPED_ALLOWED", "DOC_NO_TOC")
    assert code == 1
    assert lines == [
        "PAGE DOC_NO_TOC https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices For "
        "reference files longer than 100 lines, include a table of contents at the top, so Claude sees the full "
        "scope even when it previews the file with a partial read.",
        "NOT_A_CHECK FILE",
        "PAGE UNSCOPED_ALLOWED https://code.claude.com/docs/en/permissions A rule that names a tool with no "
        "specifier, such as Bash, matches every use of that tool.",
    ]


def test_provenance_of_checks_alone_exits_0_and_a_decision_is_one_line() -> None:
    code, lines, _ = run("provenance", "UNPRINTED")
    assert code == 0
    assert len(lines) == 1
    assert lines[0].startswith("DECISION UNPRINTED A skill's Markdown keys on the lines")


def test_provenance_of_unpaired_allowed_cites_claude_codes_tools_page_before_the_decision() -> None:
    code, lines, _ = run("provenance", "UNPAIRED_ALLOWED")
    assert code == 0
    assert [line.split(" ", 3)[:3] for line in lines] == [
        ["PAGE", "UNPAIRED_ALLOWED", "https://code.claude.com/docs/en/tools-reference"],
        ["DECISION", "UNPAIRED_ALLOWED", "On"],
    ]


def test_provenance_of_expands_says_no_page_states_it_and_what_it_rests_on() -> None:
    code, lines, _ = run("provenance", "EXPANDS")
    assert code == 0
    assert len(lines) == 1
    assert lines[0].startswith("DECISION EXPANDS ")
    assert "No Claude Code page states this" in lines[0]
    assert "the fixture skill runtime-canary-expansion" in lines[0]
    assert "an unquoted $NAME, a ${NAME}, and a command substitution, which EXPANDS also reports, rest on" in lines[0]


def test_provenance_fails_on_a_file_that_leaves_a_check_out() -> None:
    with tempfile.TemporaryDirectory() as folder:
        path = write(Path(folder) / "provenance.json", json.dumps({"checks": {"wide-glob": [{"decision": "A."}]}}))
        with pytest.raises(skill_inventory.InputError) as caught:
            skill_inventory.provenance(["wide-glob"], path)
    assert "provenance.json: no entry for AGENT_HOOK, AGENT_UNDECLARED, " in str(caught.value)


def test_require_text_refuses_a_file_it_cannot_read_with_the_reason() -> None:
    with tempfile.TemporaryDirectory() as folder:
        path = write(Path(folder) / "With Space" / "SKILL.md", "text")
        with (
            mock.patch.object(Path, "open", side_effect=PermissionError(13, "Permission denied")),
            pytest.raises(skill_inventory.InputError) as caught,
        ):
            skill_inventory.require_text(path)
    assert str(caught.value) == f"cannot read {path.as_posix()}: Permission denied"


GUARDED_AGENT = (
    "---\n"
    "name: guarded\n"
    "description: Runs one prepared role.\n"
    "tools: Read, Grep\n"
    "model: inherit\n"
    "omitClaudeMd: true\n"
    "hooks:\n"
    "  PreToolUse:\n"
    '    - matcher: "Read|Grep"\n'
    "      hooks:\n"
    "        - type: command\n"
    "          command: >-\n"
    '            python -I -B -c "import guard;\n'
    '            guard.main()"\n'
    "          timeout: 30\n"
    "          onFailure: block\n"
    "  Stop:\n"
    "    - hooks:\n"
    "        - type: command\n"
    "          command: 'node \"$HOME/stop.js\"'\n"
    "---\n"
    "Follow the prompt file.\n"
)


# JSON past the parser's nesting limit, and JSON holding more digits than Python converts to an integer from text.
UNPARSEABLE_JSON = {"too_deep": "[" * 100_000 + "]" * 100_000, "over_long_integer": '{"value": ' + "1" * 5_000 + "}"}
# Python source past the parser's limits: too deep for its stack, and too many nested parentheses.
UNPARSEABLE_PYTHON = {"too_deep": "-" * 100_000 + "1\n", "too_many_parentheses": "x = " + "(" * 300 + ")" * 300 + "\n"}
# Each character a line reader may end a line on, and a control character a terminal reads as the start of an escape.
LINE_UNSAFE_CHARACTERS = ("\n", "\r", "\x0b", "\x0c", "\x1c", "\x85", "\u2028", "\u2029", "\x1b", "\x00", "\x7f")
LINE_UNSAFE = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029]")


class SourceTreeTestCase(TemporaryTestCase):
    """A skill in a throwaway source tree, with its metadata, its siblings, and the agents beside them."""

    def skill(self, body: str, metadata: object = None, name: str = "alpha", frontmatter: str = "") -> Path:
        write(self.root / "deploy-meta" / f"{name}.json", json.dumps({} if metadata is None else metadata))
        return write(self.root / "skills" / name / "SKILL.md", f"---\ndescription: Run.\n{frontmatter}---\n{body}")

    def agent(self, name: str, text: str = GUARDED_AGENT) -> Path:
        return write(self.root / "agents" / f"{name}.md", text)

    def lines(self, command: str, target: Path, prefixes: tuple[str, ...]) -> list[str]:
        code, lines, error = run(command, str(target))
        self.assertEqual(0, code, error)
        return [line for line in lines if line.startswith(prefixes)]


# The built-in subagents and the "Other" helper agents of Claude Code's sub-agents page, typed here rather than read
# from the constant under test: https://code.claude.com/docs/en/sub-agents
BUILT_IN_AGENTS = (
    "general-purpose",
    "Explore",
    "Plan",
    "claude",
    "statusline-setup",
    "claude-code-guide",
    "web-fetch",
)


class AgentTests(SourceTreeTestCase):
    def test_inventory_declares_agents_with_the_skill_that_declares_them_and_tools(self) -> None:
        skill = self.skill(
            "Body.\n",
            {"skill_deps": ["core"], "agent_deps": ["own"], "tools": ["gh"], "optional_tools": ["copilot"]},
        )
        write(self.root / "deploy-meta" / "core.json", '{"skill_deps": ["base"], "agent_deps": ["guarded", "own"]}')
        write(self.root / "deploy-meta" / "base.json", '{"agent_deps": ["deep"]}')
        self.assertEqual(
            [
                "DECLARED skill core",
                "DECLARED agent own",
                "DECLARED agent guarded via core",
                "DECLARED agent deep via base",
                "DECLARED tool gh",
                "DECLARED optional-tool copilot",
            ],
            self.lines("inventory", skill.parent, ("DECLARED",)),
        )

    def test_a_definition_s_values_print_as_one_field_of_one_line_whatever_they_hold(self) -> None:
        skill = self.skill("Start one fresh subagent of type `guarded` for each role.\n", {"agent_deps": ["guarded"]})
        # Separators YAML reads as text inside a value; a control character YAML forbids makes the definition
        # unreadable instead, as the next test shows.
        forged = GUARDED_AGENT.replace("model: inherit", "model: in\u2028herit\x85").replace(
            "timeout: 30", "timeout: 3\u20290"
        )
        definition = self.agent("guarded", forged.replace("tools: Read, Grep", "tools: Read, Bash(x\u2028[31m), Grep"))
        code, lines, error = run("scan", str(skill.parent))
        self.assertEqual(0, code, error)
        self.assertEqual(
            [
                f"AGENT guarded {definition.as_posix()}",
                "AGENT_TOOLS guarded Read,Bash(x[31m),Grep",
                "AGENT_MODEL guarded inherit",
                "AGENT_CLAUDE_MD guarded omitted",
                "AGENT_HOOK guarded PreToolUse Read|Grep python timeout=30 on_failure=block",
                "AGENT_HOOK guarded Stop * node timeout=default on_failure=default",
            ],
            [line for line in lines if line.startswith("AGENT")],
        )
        self.assertEqual([], [line for line in lines if LINE_UNSAFE.search(line)])

    def test_tools_is_read_entry_by_entry_and_text_that_is_no_entry_makes_the_definition_unreadable(self) -> None:
        # Claude Code's sub-agents page writes `Agent(worker, researcher)` in tools, a comma inside one entry.
        skill = self.skill("Start one fresh subagent of type `guarded` for each role.\n", {"agent_deps": ["guarded"]})
        for written, line in (
            ("tools: Agent(worker, researcher), Read", "AGENT_TOOLS guarded Agent(worker,researcher),Read"),
            ('tools:\n  - "Agent(worker, researcher)"\n  - Read', "AGENT_TOOLS guarded Agent(worker,researcher),Read"),
            ("tools: Read; Grep", "holds text that is no entry: ';'"),
        ):
            with self.subTest(written=written):
                definition = self.agent("guarded", GUARDED_AGENT.replace("tools: Read, Grep", written))
                code, lines, error = run("scan", str(skill.parent))
                self.assertEqual(0, code, error)
                if line.startswith("AGENT_TOOLS"):
                    self.assertIn(line, lines)
                else:
                    self.assertIn(f"AGENT_UNREADABLE {definition.as_posix()} tools {line}", lines)

    def test_a_grant_whose_pattern_s_end_is_unclear_fails_tools_rather_than_hiding_the_grants_after_it(self) -> None:
        skill = write(
            self.root / "skills" / "alpha" / "SKILL.md",
            '---\nname: alpha\nallowed-tools: Read, Bash(printf "(" *), Agent\n---\nBody.\n',
        )
        reason = (
            "a quoted or escaped parenthesis changes where the pattern of Bash ends; take it, or the quote, out of "
            "the pattern"
        )
        code, lines, _ = run("tools", str(skill))
        self.assertEqual((1, [f"FAILED {skill.as_posix()}: {reason}"]), (code, lines))

    def test_an_empty_tools_list_grants_no_tool_and_the_rest_of_the_definition_is_reported(self) -> None:
        # Claude Code's errors page: "If you leave the `tools` list empty ... launches the subagent without tools."
        skill = self.skill("Start one fresh subagent of type `guarded` for each role.\n", {"agent_deps": ["guarded"]})
        for written in ("tools: []", 'tools: ""', 'tools: [""]'):
            with self.subTest(written=written):
                self.agent("guarded", GUARDED_AGENT.replace("tools: Read, Grep", written))
                lines = self.lines("scan", skill.parent, ("AGENT",))
                self.assertIn("AGENT_TOOLS guarded none", lines)
                self.assertIn("AGENT_MODEL guarded inherit", lines)
                self.assertTrue(any(line.startswith("AGENT_HOOK guarded PreToolUse") for line in lines), lines)

    def test_a_definition_holding_a_control_character_yaml_forbids_is_unreadable_on_one_line(self) -> None:
        # YAML 1.2 allows ESC nowhere in a stream, so the reader refuses the definition rather than read its grants.
        skill = self.skill("Start one fresh subagent of type `guarded` for each role.\n", {"agent_deps": ["guarded"]})
        definition = self.agent("guarded", GUARDED_AGENT.replace("tools: Read, Grep", "tools: Read\x1b[31m, Grep"))
        code, lines, error = run("scan", str(skill.parent))
        self.assertEqual(0, code, error)
        self.assertEqual(
            [
                f"AGENT_UNREADABLE {definition.as_posix()} frontmatter line 3 holds U+001B, which YAML forbids",
            ],
            [line for line in lines if line.startswith("AGENT")],
        )
        self.assertEqual([], [line for line in lines if LINE_UNSAFE.search(line)])

    def test_a_value_a_metadata_file_gives_stays_on_its_line(self) -> None:
        skill = self.skill("Body.\n", {"tools": ["gh\nAGENT forged", "git\u2028AGENT forged\x1b[0m"]})
        code, lines, error = run("inventory", str(skill.parent))
        self.assertEqual(0, code, error)
        self.assertEqual(
            ["DECLARED tool gh AGENT forged", "DECLARED tool git AGENT forged [0m"],
            [line for line in lines if "forged" in line],
        )

    def test_a_dependencys_metadata_it_cannot_read_is_named_and_leaves_its_agents_unknown(self) -> None:
        self.agent("helper")
        skill = self.skill("Body.\n", {"skill_deps": ["beta"], "agent_deps": ["helper"]})
        self.skill("Body.\n", {"agent_deps": "reviewer"}, name="beta")
        code, lines, error = run("inventory", str(skill.parent))
        self.assertEqual(0, code, error)
        beta = (self.root / "deploy-meta" / "beta.json").as_posix()
        self.assertEqual(
            [f"DECLARED_UNREADABLE {beta}", "DECLARED skill beta"],
            [line for line in lines if line.startswith("DECLARED")],
        )
        self.assertIsNone(skill_inventory.declared_agents(skill.parent))

    @LINKABLE
    def test_a_dependencys_metadata_that_is_a_link_to_nothing_is_no_metadata_never_unreadable(self) -> None:
        # Nothing can be read through a link to nothing, so the dependency has no metadata, as with no file at all.
        skill = self.skill("Body.\n", {"skill_deps": ["beta"]})
        self.skill("Body.\n", {}, name="beta")
        beta = self.root / "deploy-meta" / "beta.json"
        beta.unlink()
        beta.symlink_to(self.root / "nowhere.json")
        code, lines, error = run("inventory", str(skill.parent))
        self.assertEqual(0, code, error)
        self.assertEqual(["DECLARED skill beta"], [line for line in lines if line.startswith("DECLARED")])
        self.assertFalse(skill_inventory.unreadable_metadata(self.root, "beta"))
        # A .git that is a link to nothing is no repository for the skill's commands to run from either.
        (self.root / ".git").symlink_to(self.root / "no-git")
        self.assertNotEqual(self.root, skill_inventory.repository_root(skill.parent))

    def test_a_dependencys_metadata_that_exists_but_cannot_be_read_is_unreadable_and_a_missing_one_is_not(self) -> None:
        # SKILL.md names these causes of DECLARED_UNREADABLE, which prints only a path: a file that exists but cannot
        # be read is one, and a file that is missing is none, since a skill with no metadata declares nothing.
        skill = self.skill("Body.\n", {"skill_deps": ["beta", "gamma"]})
        self.skill("Body.\n", {}, name="beta")
        beta = self.root / "deploy-meta" / "beta.json"
        beta.unlink()
        beta.mkdir()
        code, lines, error = run("inventory", str(skill.parent))
        self.assertEqual(0, code, error)
        self.assertEqual(
            [f"DECLARED_UNREADABLE {beta.as_posix()}", "DECLARED skill beta", "DECLARED skill gamma"],
            [line for line in lines if line.startswith("DECLARED")],
        )

    def test_metadata_whose_name_list_is_of_another_kind_is_unreadable(self) -> None:
        for key in ("shared_deps", "skill_deps", "agent_deps", "tools", "optional_tools"):
            for value in ("ejryan89-skill-core", [1], {"name": "x"}):
                with self.subTest(key=key, value=value):
                    skill = self.skill("Body.\n")
                    metadata = write(self.root / "deploy-meta" / "alpha.json", json.dumps({key: value}))
                    code, lines, error = run("inventory", str(skill.parent))
                    self.assertEqual(0, code, error)
                    self.assertIn(f"DECLARED_UNREADABLE {metadata.as_posix()}", lines)
                    self.assertEqual([], [line for line in lines if line.startswith("DECLARED ")])

    def test_unparseable_metadata_is_unreadable_and_the_inventory_carries_on(self) -> None:
        for shape, text in UNPARSEABLE_JSON.items():
            with self.subTest(shape=shape):
                skill = self.skill("Body.\n")
                metadata = write(self.root / "deploy-meta" / "alpha.json", text)
                code, lines, error = run("inventory", str(skill.parent))
                self.assertEqual(0, code, error)
                self.assertIn(f"DECLARED_UNREADABLE {metadata.as_posix()}", lines)

    def test_unparseable_data_files_and_scenarios_are_passed_over_and_an_unparseable_script_fails_the_scan(
        self,
    ) -> None:
        for shape in sorted({*UNPARSEABLE_JSON, *UNPARSEABLE_PYTHON}):
            with self.subTest(shape=shape):
                skill = self.skill('```bash\npython "${CLAUDE_SKILL_DIR}/scripts/broken.py"\n```\n')
                script = write(skill.parent / "scripts" / "broken.py", UNPARSEABLE_PYTHON.get(shape, "x = 1\n"))
                write(skill.parent / "references" / "settings.json", UNPARSEABLE_JSON.get(shape, "{}"))
                scenario = self.root / "tests" / "fixtures" / "skill-evals" / "alpha" / "broken" / "scenario.json"
                write(scenario, UNPARSEABLE_JSON.get(shape, "{}"))
                for command, target in (("inventory", skill.parent), ("scan", skill.parent), ("tools", skill)):
                    code, lines, error = run(command, str(target))
                    if command == "scan" and shape in UNPARSEABLE_PYTHON:
                        # What the script prints cannot be measured, so the comparison never reads it as nothing.
                        self.assertEqual(
                            (1, f"FAILED cannot read {script.resolve().as_posix()}: not valid Python"),
                            (code, lines[-1]),
                            error,
                        )
                        continue
                    self.assertEqual(0, code, (command, lines, error))
                    self.assertEqual([], [line for line in lines if line.startswith("FAILED")], command)

    def test_scan_reads_the_definition_of_each_type_the_skill_names(self) -> None:
        skill = self.skill("Start one fresh subagent of type `guarded` for each role.\n", {"agent_deps": ["guarded"]})
        definition = self.agent("guarded")
        self.assertEqual(
            [
                f"AGENT guarded {definition.as_posix()}",
                "AGENT_TOOLS guarded Read,Grep",
                "AGENT_MODEL guarded inherit",
                "AGENT_CLAUDE_MD guarded omitted",
                "AGENT_HOOK guarded PreToolUse Read|Grep python timeout=30 on_failure=block",
                "AGENT_HOOK guarded Stop * node timeout=default on_failure=default",
            ],
            self.lines("scan", skill.parent, ("AGENT",)),
        )

    def test_a_definition_with_no_tools_model_or_hooks_grants_everything_and_follows_the_session(self) -> None:
        skill = self.skill("Start a `plain` subagent.\n", {"agent_deps": ["plain"]})
        definition = self.agent("plain", "---\nname: plain\ndescription: Anything.\n---\nBody.\n")
        self.assertEqual(
            [
                f"AGENT plain {definition.as_posix()}",
                "AGENT_TOOLS plain all",
                "AGENT_MODEL plain none",
                "AGENT_CLAUDE_MD plain loaded",
            ],
            self.lines("scan", skill.parent, ("AGENT",)),
        )

    def test_a_type_with_no_definition_or_no_declaration_is_a_candidate(self) -> None:
        skill = self.skill(
            "Start one subagent of type `missing`.\n"  # 4
            "If this session has no `missing` type, use a general-purpose subagent instead.\n"
            "Then start an `orphan` subagent, and an `Explore` subagent to search.\n",  # 6
        )
        self.agent("orphan")
        lines = self.lines("scan", skill.parent, ("AGENT_UNDEFINED", "AGENT_UNDECLARED", "UNGUARDED"))
        self.assertEqual(
            [f"AGENT_UNDEFINED {skill.as_posix()} 4 missing", f"AGENT_UNDECLARED {skill.as_posix()} 6 orphan"], lines
        )

    def test_an_indented_code_block_names_no_type(self) -> None:
        skill = self.skill("For example:\n\n    Start an `orphan` subagent, and one of type `missing`.\n\nThen stop.\n")
        self.agent("orphan")
        self.assertEqual([], self.lines("scan", skill.parent, ("AGENT", "UNGUARDED")))

    def test_the_built_in_types_are_the_sub_agents_pages(self) -> None:
        self.assertEqual(frozenset(BUILT_IN_AGENTS), skill_inventory.BUILTIN_AGENTS)

    def test_no_built_in_type_is_undefined(self) -> None:
        # The list was general-purpose, Explore, and Plan, so a skill delegating to claude-code-guide drew a false
        # AGENT_UNDEFINED, and then left out web-fetch, which the page's Other table lists too.
        skill = self.skill("".join(f"Start a `{name}` subagent to look.\n" for name in BUILT_IN_AGENTS))
        self.assertEqual([], self.lines("scan", skill.parent, ("AGENT_UNDEFINED", "AGENT_UNDECLARED")))

    def test_a_definition_of_a_built_in_types_name_is_read_as_the_type_it_overrides(self) -> None:
        # A user or project subagent overrides the built-in one of its name, so the skill starts its own definition,
        # with that definition's grants, model, and hooks, and needs it installed.
        skill = self.skill("Start an `Explore` subagent to look.\n")
        definition = self.agent("Explore", "---\nname: Explore\ntools: Bash\nmodel: opus\n---\nBody.\n")
        self.assertEqual(
            [
                f"AGENT_UNDECLARED {skill.as_posix()} 4 Explore",
                f"AGENT Explore {definition.as_posix()}",
                "AGENT_TOOLS Explore Bash",
                "AGENT_MODEL Explore opus",
                "AGENT_CLAUDE_MD Explore loaded",
            ],
            self.lines("scan", skill.parent, ("AGENT",)),
        )
        write(self.root / "deploy-meta" / "alpha.json", '{"agent_deps": ["Explore"]}')
        self.assertNotIn(f"AGENT_UNDECLARED {skill.as_posix()} 4 Explore", self.lines("scan", skill.parent, ("AGENT",)))

    def test_a_general_purpose_definition_of_the_skills_own_is_the_type_a_line_starts(self) -> None:
        # A line that starts a general-purpose subagent starts the skill's own general-purpose definition when it
        # ships one, so the line names that type and is not unguarded, while the built-in alone leaves it unguarded.
        skill = self.skill("Start a `general-purpose` subagent with this prompt.\n", {"agent_deps": ["guarded"]})
        self.agent("guarded")
        self.assertEqual(
            [f"UNGUARDED_SUBAGENT {skill.as_posix()} 4 guarded"], self.lines("scan", skill.parent, ("UNGUARDED",))
        )
        self.agent("general-purpose", GUARDED_AGENT.replace("name: guarded", "name: general-purpose"))
        self.assertEqual([], self.lines("scan", skill.parent, ("UNGUARDED",)))

    def test_outside_a_source_tree_a_named_type_needs_only_its_definition(self) -> None:
        home = self.root / "home"
        skill = write(home / ".claude" / "skills" / "alpha" / "SKILL.md", "Start a subagent of type `guarded`.\n")
        write(home / ".claude" / "agents" / "guarded.md", GUARDED_AGENT)
        lines = self.lines("scan", skill.parent, ("AGENT",))
        self.assertIn("AGENT_TOOLS guarded Read,Grep", lines)
        self.assertEqual([], [line for line in lines if line.startswith(("AGENT_UNDEFINED", "AGENT_UNDECLARED"))])

    def test_an_unreadable_definition_is_reported_in_place_of_its_grants(self) -> None:
        skill = self.skill("Start a subagent of type `broken`.\n", {"agent_deps": ["broken"]})
        definition = self.agent("broken", "---\nname: a\nmodel: [a\n---\nBody.\n")
        lines = self.lines("scan", skill.parent, ("AGENT",))
        self.assertEqual(1, len(lines), lines)
        self.assertTrue(lines[0].startswith(f"AGENT_UNREADABLE {definition.as_posix()} "), lines)

    def test_a_general_purpose_subagent_is_unguarded_only_where_a_guarded_type_is_at_hand(self) -> None:
        body = (
            "Start one fresh general-purpose subagent with this prompt.\n"  # 4
            "If this session has no `guarded` type, use a general-purpose subagent instead.\n"  # 5
        )
        skill = self.skill(body, {"skill_deps": ["core"]})
        self.assertEqual([], self.lines("scan", skill.parent, ("UNGUARDED",)), "no guarded type is declared")
        write(self.root / "deploy-meta" / "core.json", '{"agent_deps": ["guarded"]}')
        self.agent("guarded")
        self.assertEqual(
            [f"UNGUARDED_SUBAGENT {skill.as_posix()} 4 guarded"],
            self.lines("scan", skill.parent, ("UNGUARDED",)),
            "the fallback line names the guarded type, so it is not unguarded",
        )
        self.agent("guarded", "---\nname: guarded\ndescription: No hooks.\n---\nBody.\n")
        self.assertEqual([], self.lines("scan", skill.parent, ("UNGUARDED",)), "a type with no hook guards nothing")

    def test_a_line_that_describes_the_general_purpose_type_is_not_unguarded(self) -> None:
        # The rubric's own lines before the change that added a guarded agent to audit-skill's closure: each says what
        # the check reports for another skill, and none starts a subagent.
        skill = self.skill(
            "`scan` reads the definition of each subagent type the skill names; general-purpose has none.\n"  # 4
            "- `AGENT_UNDEFINED`: every run takes the fallback, such as a general-purpose subagent.\n"  # 5
            "- `UNGUARDED_SUBAGENT`: the line starts a general-purpose subagent where a guarded type exists.\n"  # 6
            "Start one general-purpose subagent with this prompt.\n"  # 7
            "Have a general-purpose subagent review each file.\n",  # 8
            {"agent_deps": ["guarded"]},
        )
        self.agent("guarded")
        self.assertEqual(
            [f"UNGUARDED_SUBAGENT {skill.as_posix()} {line} guarded" for line in (7, 8)],
            self.lines("scan", skill.parent, ("UNGUARDED",)),
        )


class SubagentSettingTests(SourceTreeTestCase):
    def test_a_json_data_file_the_reader_refuses_for_anything_but_a_repeated_key_sets_nothing_unremarked(self) -> None:
        path = self.root / "settings.json"
        self.assertEqual(
            ([("model", path, 1, "sonnet")], []), skill_inventory.json_settings(path, '{"model": "sonnet"}')
        )
        refused = {
            **UNPARSEABLE_JSON,
            "nan": "NaN",
            "infinity": "-Infinity",
            "too_large_for_a_float": "1e400",
            "lone_surrogate": '"\\ud800"',
            "not_json": "<value>",
        }
        for shape, text in refused.items():
            with self.subTest(shape=shape):
                # Nesting past the recursion limit included: json_reader refuses it as a ValueError, never a
                # RecursionError, so the file reads as one that sets nothing, and only a repeated key is remarked on.
                self.assertEqual(
                    ([], []), skill_inventory.json_settings(path, '{"model": "sonnet", "x": ' + text + "}")
                )

    def test_a_json_data_file_that_repeats_a_key_prints_that_its_settings_went_unread(self) -> None:
        skill = self.skill("Body.\n")
        references = skill.parent / "references"
        repeated = write(references / "settings.json", '{"a": {"effort": "low", "effort": "high"}}')
        # Any repeated key leaves the file unread, a setting key or not; a template whose object repeats a key before
        # its parse fails is remarked on too; a repeat after an earlier refusal is not, since the reader stops there.
        other = write(references / "names.json", '{"model": "haiku", "description": "a", "description": "b"}')
        template = write(references / "template.json", '{"a": {"k": 1, "k": 2}, "b": <value>}')
        write(references / "masked.json", '{"model": "haiku", "model": "opus", "n": NaN}')
        # A key holding line-unsafe characters is named escaped, so the line stays one line.
        unsafe = write(references / "unsafe.json", '{"a\\nb\\t": 1, "a\\nb\\t": 2}')
        printed = self.lines("tools", skill, ("PINNED",))
        self.assertEqual(
            sorted(
                [
                    f"PINNED_UNREADABLE {repeated.as_posix()} the JSON repeats the key 'effort' in one object",
                    f"PINNED_UNREADABLE {other.as_posix()} the JSON repeats the key 'description' in one object",
                    f"PINNED_UNREADABLE {template.as_posix()} the JSON repeats the key 'k' in one object",
                    f"PINNED_UNREADABLE {unsafe.as_posix()} the JSON repeats the key 'a\\nb\\t' in one object",
                ]
            ),
            sorted(printed),
        )
        self.assertEqual([], [line for line in printed if LINE_UNSAFE.search(line)])

    def test_a_reference_that_repeats_a_setting_key_prints_that_key_unread_beside_the_other_key_s_pin(self) -> None:
        skill = self.skill("Body.\n")
        references = skill.parent / "references"
        both = write(references / "both.md", "---\nmodel: haiku\neffort: low\neffort: high\n---\n# Profile\n")
        spaced = write(references / "spaced.md", "---\nmodel: haiku\nmodel : opus\n---\n# Profile\n")
        # A repeat of a key that sets nothing changes nothing.
        named = write(references / "named.md", "---\nname: a\nname: b\nmodel: opus\n---\n# Profile\n")
        self.assertEqual(
            sorted(
                [
                    f"PINNED_SUBAGENT {both.as_posix()} 2 model haiku",
                    f"PINNED_SUBAGENT {named.as_posix()} 4 model opus",
                    f"PINNED_UNREADABLE {both.as_posix()} effort appears more than once",
                    f"PINNED_UNREADABLE {spaced.as_posix()} model appears more than once",
                ]
            ),
            sorted(self.lines("tools", skill, ("PINNED",))),
        )

    def test_a_value_the_frontmatter_reader_refuses_leaves_the_other_key_s_pin_printed(self) -> None:
        # Each key is read on its own, so a value refused for any reason but a repeat sets nothing for its key alone,
        # and is not remarked on; a block the reader refuses whole, a quoted key among them, sets nothing.
        profile = self.root / "profile.md"
        cases = {
            "---\nmodel: haiku\neffort: [low]\n---\n": ([("model", profile, 2, "haiku")], []),
            "---\nmodel: [haiku]\neffort: low\n---\n": ([("effort", profile, 3, "low")], []),
            '---\nmodel: haiku\n"model": opus\n---\n': ([], []),
            "---\nmodel: haiku\nmodel: opus\neffort: [low]\n---\n": ([], [(profile, "model appears more than once")]),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(expected, skill_inventory.markdown_settings(profile, text))

    def test_a_script_dict_that_repeats_a_setting_key_prints_every_pin_and_that_the_key_repeats(self) -> None:
        skill = self.skill("Body.\n")
        script = write(
            skill.parent / "scripts" / "roles.py",
            'ROLE = {"model": "opus",\n'  # 1
            '        "model": "haiku"}\n'  # 2
            'NAMES = {"name": 1, "name": 2}\n'  # 3: a key that sets nothing
            'A = {"effort": "low"}\n'  # 4
            'B = {"effort": "high"}\n'  # 5: one key in two dicts is no repeat
            'C = {**A, "effort": "max", "reviewer_model": "x", "reviewer_model": "y"}\n'  # 6
            'run(model="sonnet")\n',  # 7
        )
        self.assertEqual(
            [
                f"PINNED_SUBAGENT {script.as_posix()} 1 model opus",
                f"PINNED_SUBAGENT {script.as_posix()} 2 model haiku",
                f"PINNED_SUBAGENT {script.as_posix()} 4 effort low",
                f"PINNED_SUBAGENT {script.as_posix()} 5 effort high",
                f"PINNED_SUBAGENT {script.as_posix()} 6 effort max",
                f"PINNED_SUBAGENT {script.as_posix()} 7 model sonnet",
                f"PINNED_UNREADABLE {script.as_posix()} the dict at line 1 repeats the key 'model'",
                f"PINNED_UNREADABLE {script.as_posix()} the dict at line 6 repeats the key 'reviewer_model'",
            ],
            self.lines("tools", skill, ("PINNED",)),
        )

    def test_an_agent_definition_that_repeats_a_setting_key_prints_that_key_unread(self) -> None:
        skill = self.skill(
            "Start a subagent of type `twice` for each role.\n"
            "Start a subagent of type `both` for each role.\n"
            "Start a subagent of type `latin` for each role.\n"
            "Start a subagent of type `absent` for each role.\n",
            {"agent_deps": ["twice", "both", "latin", "absent"]},
        )
        twice = self.agent("twice", "---\nname: twice\ndescription: T.\nmodel: haiku\nmodel: opus\neffort: low\n---\n")
        # The definition's first refusal is its tools, and only the setting key it repeats is remarked on.
        both = self.agent(
            "both", "---\nname: both\ndescription: B.\ntools: Read\ntools: Grep\nmodel: haiku\nmodel : opus\n---\n"
        )
        write(self.root / "agents" / "latin.md", "---\nname: latin\ndescription: caf\xe9\n---\n".encode("cp1252"))
        self.assertEqual(
            [
                f"PINNED_UNREADABLE {twice.as_posix()} model appears more than once",
                f"PINNED_UNREADABLE {both.as_posix()} model appears more than once",
            ],
            self.lines("tools", skill, ("PINNED",)),
        )
        # scan names each unreadable definition by the reason it names today.
        self.assertEqual(
            [
                f"AGENT_UNREADABLE {twice.as_posix()} model appears more than once",
                f"AGENT_UNREADABLE {both.as_posix()} tools appears more than once",
            ],
            [line for line in self.lines("scan", skill.parent, ("AGENT_UNREADABLE",)) if "latin" not in line],
        )

    def test_a_refusal_reached_through_two_folders_is_printed_once(self) -> None:
        skill = self.skill("Read [the profile](../core/references/profile.md).\n", {"skill_deps": ["core"]})
        write(self.root / "deploy-meta" / "core.json", "{}")
        profile = write(
            self.root / "skills" / "core" / "references" / "profile.md", "---\nmodel: haiku\nmodel: opus\n---\n# P\n"
        )
        self.assertEqual(
            [f"PINNED_UNREADABLE {profile.as_posix()} model appears more than once"],
            self.lines("tools", skill, ("PINNED",)),
        )

    def test_each_json_setting_is_numbered_at_its_own_place_counting_lf_alone(self) -> None:
        path = self.root / "settings.json"
        text = (
            '{\r"a": {"model": "opus"},\n"b": [{"effort": "high"}, {"model": "opus"}],\r\n\n'
            '"c": {"effort"  :  "low"},\n"d": {"model": "claude-x\\u002d1"}, "e": {"model": "sonnet"}}'
        )
        # A CR alone starts no line; a setting written twice is numbered at each place it is written; and one whose text
        # the file writes with an escape is numbered 1, where no search finds it.
        self.assertEqual(
            [
                ("model", path, 1, "claude-x-1"),
                ("model", path, 1, "opus"),
                ("effort", path, 2, "high"),
                ("model", path, 2, "opus"),
                ("effort", path, 4, "low"),
                ("model", path, 5, "sonnet"),
            ],
            skill_inventory.json_settings(path, text).pins,
        )

    def test_a_json_setting_written_at_several_depths_is_numbered_at_each(self) -> None:
        # In an object, inside one nested in it, in an array, and in an array inside that: each is its own setting.
        path = self.root / "settings.json"
        text = (
            '{"outer": {"inner": {"effort": "high"},\n'
            '           "effort": "high"},\n'
            ' "list": [{"effort": "high"},\n'
            '          [{"effort": "high"}]],\n'
            ' "last": {"effort": "high"}}\n'
        )
        self.assertEqual(
            [
                ("effort", path, 1, "high"),
                ("effort", path, 2, "high"),
                ("effort", path, 3, "high"),
                ("effort", path, 4, "high"),
                ("effort", path, 5, "high"),
            ],
            skill_inventory.json_settings(path, text).pins,
        )

    def test_a_json_file_that_sets_one_effort_on_two_roles_pins_each_at_its_own_line(self) -> None:
        skill = self.skill("Body.\n")
        settings = write(
            skill.parent / "references" / "settings.json", '{"a": {"effort": "high"},\n "b": {"effort": "high"}}'
        )
        self.assertEqual(
            [
                f"PINNED_SUBAGENT {settings.as_posix()} 1 effort high",
                f"PINNED_SUBAGENT {settings.as_posix()} 2 effort high",
            ],
            self.lines("tools", skill, ("PINNED",)),
        )

    def test_a_json_file_of_settings_eight_times_as_long_is_read_in_about_eight_times_the_time(self) -> None:
        # Searching for each setting and counting its line from the file's start is quadratic. In C, as the reading did
        # before it read the line starts once, the probe sees it: this reading reads about 3.4 characters for each of
        # the file's, that one 999 at the smaller size and 7,965 at the larger. In Python, its steps grew 62.5 times for
        # eight times the settings, against 7.99 for this reading.
        def settings(count: int) -> str:
            return "[\n" + ",\n".join(f'{{"model": "claude-{index}"}}' for index in range(count)) + "\n]"

        path = self.root / "settings.json"
        read = partial(skill_inventory.json_settings, path)
        assert_steps_in_proportion(read, settings(1000), settings(8000), 8, derived_bound(7.994, 62.473))
        assert_reads_per_character(read, settings(8000), 7, [skill_inventory, line_reading], LINE_HELPERS)

    def test_a_bash_script_s_commands_are_numbered_where_text_lines_breaks_its_lines(self) -> None:
        # Bash ends the script's lines at LF alone, so cat b.txt is on Bash's line 2 and head d.txt on its line 5, and
        # each is numbered by the index of the line text_lines gives it.
        script = "echo a\r\ncat a.txt\rcat b.txt\n\ncat c.txt\r\r\nhead d.txt\n"
        self.assertEqual(
            ({1, 4, 6}, {}), skill_inventory.shell_file_commands(Path("run.sh"), script, text_lines(script), 0)
        )

    def test_a_bash_script_eight_times_as_long_is_numbered_in_about_eight_times_the_time(self) -> None:
        # Numbering each command by splitting the script from its start is quadratic. In C, as the reading did before it
        # read the line starts once, the probe sees it: this reading reads about 9.7 characters for each of the
        # script's, that one 1,506 at the smaller size and 12,006 at the larger. In Python, its steps grew 52.0 times
        # for eight times the script, against 8.00 for this reading.
        def commands(script: str) -> object:
            return skill_inventory.shell_file_commands(Path("run.sh"), script, text_lines(script), 0)

        script = "cat a.txt\n" * 8000
        assert_steps_in_proportion(commands, "cat a.txt\n" * 1000, script, 8, derived_bound(7.999, 52.024))
        assert_reads_per_character(commands, script, 20, [skill_inventory, line_reading], LINE_HELPERS)

    def test_a_doc_that_is_not_utf8_text_fails_tools_whether_the_skill_or_a_dependency_holds_it(self) -> None:
        # The module docstring: tools, which reads the text itself, fails on a Markdown file the skill loads that is not
        # UTF-8 text, never measuring the rest as though it were absent.
        skill = self.skill("Body.\n", {"skill_deps": ["core"]})
        self.skill("Core.\n", name="core")
        # A helper or data file is measured rather than loaded, so one that is not UTF-8 text fails nothing.
        write(self.root / "skills" / "core" / "scripts" / "tool.ps1", "Write-Output 1\n".encode("utf-16"))
        write(self.root / "skills" / "core" / "logo.png", b"\x89PNG\0\x01")
        self.assertEqual(0, run("tools", str(skill))[0])
        for owner in ("core", "alpha"):
            legacy = write(self.root / "skills" / owner / "references" / "legacy.md", "caf\xe9\n".encode("cp1252"))
            with self.subTest(owner=owner):
                code, lines, error = run("tools", str(skill))
                self.assertEqual((1, ""), (code, error))
                self.assertEqual(f"FAILED cannot read {legacy.as_posix()}: not UTF-8 text", lines[-1])
            legacy.unlink()

    def test_a_relayed_line_is_where_a_role_takes_its_model_and_effort(self) -> None:
        skill = self.skill(
            "When a `MODEL` line names that role, start its subagent on that model.\n"  # 4
            "When an `EFFORT` line names that role, start its subagent at that reasoning effort.\n"  # 5
            "Each `MODEL` line names a role; no sentence here delegates.\n",
        )
        self.assertEqual(
            [
                f"SUBAGENT_MODEL {skill.as_posix()} 4 printed MODEL",
                f"SUBAGENT_EFFORT {skill.as_posix()} 5 printed EFFORT",
            ],
            self.lines("tools", skill, ("SUBAGENT", "PINNED")),
        )

    def test_a_body_that_starts_a_subagent_on_a_literal_model_or_effort_pins_it(self) -> None:
        skill = self.skill(
            "Start one subagent on `haiku` at low effort for each file.\n"  # 4
            "Run the review subagent on opus.\n"  # 5
            "A subagent on haiku is cheaper, the docs say.\n",  # 6: starts nothing
        )
        self.assertEqual(
            [
                f"SUBAGENT_MODEL {skill.as_posix()} 4 haiku",
                f"SUBAGENT_EFFORT {skill.as_posix()} 4 low",
                f"SUBAGENT_MODEL {skill.as_posix()} 5 opus",
                f"PINNED_SUBAGENT {skill.as_posix()} 4 model haiku",
                f"PINNED_SUBAGENT {skill.as_posix()} 4 effort low",
                f"PINNED_SUBAGENT {skill.as_posix()} 5 model opus",
            ],
            self.lines("tools", skill, ("SUBAGENT", "PINNED")),
        )

    def test_a_frontmatter_setting_is_numbered_at_the_line_the_frontmatter_reader_reads_its_key_from(self) -> None:
        # The frontmatter reader takes `model : haiku` for the model key, so the pin is that line's, never the
        # opening `---` nor a body line that starts with `model:`.
        profile = self.root / "profile.md"
        cases = {
            "---\nname: x\nmodel : haiku\n---\nBody.\n": [("model", profile, 3, "haiku")],
            "---\nname: x\nmodel : haiku\n---\nBody.\nmodel: opus\n": [("model", profile, 3, "haiku")],
            "---\neffort:\tlow\nmodel:\thaiku\n---\nmodel: opus\neffort: high\n": [
                ("model", profile, 3, "haiku"),
                ("effort", profile, 2, "low"),
            ],
            "---\r\nname: x\r\nmodel: haiku\r\n---\r\n": [("model", profile, 3, "haiku")],
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual((expected, []), skill_inventory.markdown_settings(profile, text))
        skill = self.skill("Body.\n")
        written = write(
            skill.parent / "references" / "profile.md", "---\nname: x\nmodel : haiku\n---\nBody.\nmodel: opus\n"
        )
        self.assertEqual(
            [f"PINNED_SUBAGENT {written.as_posix()} 3 model haiku"], self.lines("tools", skill, ("PINNED",))
        )

    def test_a_profile_a_configuration_a_script_or_a_definition_pins_a_role(self) -> None:
        skill = self.skill(
            "Start a subagent of type `cheap` for each role.\n"
            'Run `python -B "${CLAUDE_SKILL_DIR}/../reach/scripts/run.py"`.\n',
            {"skill_deps": ["core"], "agent_deps": ["cheap"]},
        )
        self.agent("cheap", "---\nname: cheap\ndescription: Cheap.\nmodel: haiku\n---\nBody.\n")
        core = self.root / "skills" / "core"
        write(self.root / "deploy-meta" / "core.json", "{}")
        profile = write(core / "references" / "profile.md", "---\nmodel: haiku\neffort: inherit\n---\n# Profile\n")
        write(core / "references" / "other.md", "---\nmodel: inherit\n---\n# Inherits\n")
        config = write(
            core / "references" / "config.json",
            '{\n  "roles": [\n    {"reviewer_effort": "low"},\n    {"reviewer_model": "opus"}\n  ]\n}\n',
        )
        script = write(
            core / "scripts" / "dispatch.py", 'ROLE = {"model": "sonnet", "effort": None}\nrun(effort="low")\n'
        )
        write(core / "scripts" / "test_dispatch.py", 'CASE = {"model": "haiku"}\n')
        reached = write(self.root / "skills" / "reach" / "scripts" / "run.py", 'start(model="claude-opus-5-5")\n')
        self.assertEqual(
            [
                f"PINNED_SUBAGENT {(self.root / 'agents' / 'cheap.md').as_posix()} 4 model haiku",
                f"PINNED_SUBAGENT {config.as_posix()} 3 effort low",
                f"PINNED_SUBAGENT {config.as_posix()} 4 model opus",
                f"PINNED_SUBAGENT {profile.as_posix()} 2 model haiku",
                f"PINNED_SUBAGENT {script.as_posix()} 1 model sonnet",
                f"PINNED_SUBAGENT {script.as_posix()} 2 effort low",
                f"PINNED_SUBAGENT {reached.as_posix()} 1 model claude-opus-5-5",
            ],
            self.lines("tools", skill, ("PINNED",)),
        )

    def test_a_definition_whose_settings_are_null_inherits_every_tool_and_sets_no_model_or_effort(self) -> None:
        for null in ("null", "~", "NULL # inherited"):
            with self.subTest(null=null):
                text = f"---\nname: x\ndescription: d\ntools: {null}\nmodel: {null}\neffort: {null}\n---\nBody.\n"
                path = write(self.root / "agents" / "x.md", text)
                read = skill_inventory.read_agent(path)
                assert isinstance(read, skill_inventory.AgentDefinition)
                self.assertEqual(("all", "none", None), (read.tools, read.model, read.effort))
                self.assertEqual(([], []), skill_inventory.markdown_settings(path, text))
        path = write(self.root / "agents" / "x.md", "---\nname: x\ndescription: d\ntools: 'null'\n---\nBody.\n")
        read = skill_inventory.read_agent(path)
        assert isinstance(read, skill_inventory.AgentDefinition)
        self.assertEqual("null", read.tools)

    def test_a_definition_the_frontmatter_reader_refuses_whole_keeps_its_path(self) -> None:
        # An unreadable definition carries the path setting_lines names it by: read_agent keeps the path of one whose
        # file it cannot read or decode, or whose frontmatter the reader refuses whole, as of one whose value it
        # refuses.
        agents = self.root / "agents"
        cases = {
            "missing": None,
            "latin": "---\nname: latin\ndescription: caf\xe9\n---\n".encode("cp1252"),
            "control": "---\nname: control\ndescription: a\x1bb\n---\n",
            "repeated": "---\nname: repeated\ndescription: R.\nmodel: haiku\nmodel: opus\n---\n",
        }
        for name, text in cases.items():
            with self.subTest(name=name):
                path = agents / f"{name}.md" if text is None else write(agents / f"{name}.md", text)
                definition = skill_inventory.read_agent(path, name)
                self.assertIsInstance(definition, skill_inventory.UnreadableAgent)
                self.assertEqual(path, definition.path)

    def test_a_data_file_of_another_kind_leaves_the_pins_of_the_files_after_it_printed(self) -> None:
        skill = self.skill("Body.\n")
        references = skill.parent / "references"
        # Each file sorts before the one after it, so a walk that stopped at a file neither JSON nor Python would
        # leave the later files' pins unprinted.
        write(references / "a-notes.txt", "model: opus\n")
        config = write(references / "b-config.json", '{"model": "haiku"}\n')
        write(references / "c-notes.yaml", "effort: high\n")
        script = write(references / "d-roles.py", 'ROLE = {"effort": "low"}\n')
        self.assertEqual(
            [
                f"PINNED_SUBAGENT {config.as_posix()} 1 model haiku",
                f"PINNED_SUBAGENT {script.as_posix()} 1 effort low",
            ],
            self.lines("tools", skill, ("PINNED",)),
        )

    def test_a_started_definition_s_pins_are_printed_beside_the_pins_the_skill_states(self) -> None:
        skill = self.skill(
            "Start a subagent of type `cheap` for each role.\n"  # 4
            "Run the review subagent on opus.\n",  # 5
            {"agent_deps": ["cheap"]},
        )
        cheap = self.agent("cheap", "---\nname: cheap\ndescription: Cheap.\nmodel: haiku\neffort: low\n---\nBody.\n")
        self.assertEqual(
            [
                f"PINNED_SUBAGENT {skill.as_posix()} 5 model opus",
                f"PINNED_SUBAGENT {cheap.as_posix()} 4 model haiku",
                f"PINNED_SUBAGENT {cheap.as_posix()} 5 effort low",
            ],
            self.lines("tools", skill, ("PINNED",)),
        )


class RuntimeSupportTests(SourceTreeTestCase):
    GRANTS = 'allowed-tools: ["Agent", "Read"]\n'

    def runtime(self, skill: Path) -> list[str]:
        return self.lines("tools", skill, ("RUNTIME",))

    def full(self, **extra: object) -> dict[str, object]:
        return {"runtime_support": {"claude-code": "full", "codex": "full", "copilot-cli": "full"}, **extra}

    def test_a_scoped_grant_s_need_is_shown_by_the_grant_as_written(self) -> None:
        skill = self.skill(
            "Start a subagent of type `guarded`.\n",
            self.full(agent_deps=["guarded"]),
            frontmatter="allowed-tools: Agent(guarded, Explore)\n",
        )
        self.agent("guarded")
        lines = self.runtime(skill)
        self.assertIn("RUNTIME_NEEDS agent-delegation grant Agent(guarded, Explore)", lines)
        self.assertIn("RUNTIME_NEEDS fail-closed-agent-hooks agent guarded", lines)

    def test_full_on_a_runtime_that_lacks_the_guard_an_agent_needs_is_overclaimed(self) -> None:
        skill = self.skill(
            "Start a subagent of type `guarded`.\n", self.full(agent_deps=["guarded"]), frontmatter=self.GRANTS
        )
        self.agent("guarded")
        self.assertEqual(
            [
                "RUNTIME claude-code full needs=none",
                "RUNTIME codex full needs=none",
                "RUNTIME copilot-cli full needs=none",
                "RUNTIME_NEEDS agent-delegation grant Agent",
                "RUNTIME_NEEDS fail-closed-agent-hooks agent guarded",
                "RUNTIME_OVERCLAIMED codex fail-closed-agent-hooks",
                "RUNTIME_OVERCLAIMED copilot-cli fail-closed-agent-hooks",
            ],
            self.runtime(skill),
        )

    def test_full_on_codex_for_a_network_tool_or_a_git_fetch_is_overclaimed(self) -> None:
        skill = self.skill("Body.\n", self.full(optional_tools=["gh"]))
        self.assertIn("RUNTIME_OVERCLAIMED codex sandbox-network", self.runtime(skill))
        skill = self.skill("Body.\n", self.full(), name="beta")
        write(skill.parent / "scripts" / "update.sh", '# git fetch here is a comment\ngit -C "$CLONE" status\n')
        write(skill.parent / "scripts" / "test_update.sh", "git fetch origin\n")
        self.assertEqual([], [line for line in self.runtime(skill) if line.startswith("RUNTIME_OVERCLAIMED")])
        write(
            skill.parent / "scripts" / "update.sh",
            'if ! OUT=$(git -C "$CLONE" fetch --tags origin 2>&1); then\n  exit 1\nfi\n',
        )
        self.assertEqual(
            [
                "RUNTIME_NEEDS sandbox-network git fetch scripts/update.sh",
                "RUNTIME_NEEDS write-outside-workspace git fetch scripts/update.sh",
                "RUNTIME_OVERCLAIMED codex sandbox-network,write-outside-workspace",
            ],
            [line for line in self.runtime(skill) if line.startswith(("RUNTIME_NEEDS", "RUNTIME_OVERCLAIMED"))],
        )

    def test_eval_reads_the_git_command_around_a_substitution_and_any_its_output_may_run(self) -> None:
        # The substitution's output is no script the text settles, so it is one word and the rest is read; a script
        # that is that word alone runs a program only running names, which may be git running any subcommand.
        skill = self.skill("Body.\n", self.full())
        text = 'eval "$(ssh-agent -s)"\neval "git push origin $(git branch --show-current)"\n'
        write(skill.parent / "scripts" / "update.sh", text)
        self.assertEqual(
            [
                "RUNTIME_NEEDS sandbox-network git <value> scripts/update.sh",
                "RUNTIME_NEEDS write-outside-workspace git <value> scripts/update.sh",
                "RUNTIME_NEEDS sandbox-network git push scripts/update.sh",
                "RUNTIME_NEEDS write-outside-workspace git push scripts/update.sh",
                "RUNTIME_OVERCLAIMED codex sandbox-network,write-outside-workspace",
            ],
            [line for line in self.runtime(skill) if line.startswith(("RUNTIME_NEEDS", "RUNTIME_OVERCLAIMED"))],
        )

    def test_full_on_codex_for_a_git_fetch_in_a_bash_suffixed_script_is_overclaimed(self) -> None:
        skill = self.skill("Body.\n", self.full())
        write(skill.parent / "scripts" / "update.BASH", 'git -C "$CLONE" fetch origin\n')
        self.assertEqual(
            [
                "RUNTIME_NEEDS sandbox-network git fetch scripts/update.BASH",
                "RUNTIME_NEEDS write-outside-workspace git fetch scripts/update.BASH",
                "RUNTIME_OVERCLAIMED codex sandbox-network,write-outside-workspace",
            ],
            [line for line in self.runtime(skill) if line.startswith(("RUNTIME_NEEDS", "RUNTIME_OVERCLAIMED"))],
        )

    def test_full_on_codex_for_a_git_push_in_a_powershell_script_is_overclaimed(self) -> None:
        skill = self.skill("Body.\n", self.full())
        write(skill.parent / "scripts" / "update.ps1", "git status\n# git push\n")
        write(skill.parent / "scripts" / "test_update.ps1", "git push\n")
        self.assertEqual([], [line for line in self.runtime(skill) if line.startswith("RUNTIME_OVERCLAIMED")])
        write(skill.parent / "scripts" / "update.ps1", "Start-Process git -ArgumentList 'push', 'origin'\n")
        self.assertEqual(
            [
                "RUNTIME_NEEDS sandbox-network git push scripts/update.ps1",
                "RUNTIME_NEEDS write-outside-workspace git push scripts/update.ps1",
                "RUNTIME_OVERCLAIMED codex sandbox-network,write-outside-workspace",
            ],
            [line for line in self.runtime(skill) if line.startswith(("RUNTIME_NEEDS", "RUNTIME_OVERCLAIMED"))],
        )

    def test_full_on_codex_for_a_git_subcommand_no_literal_names_is_overclaimed(self) -> None:
        skill = self.skill("Body.\n", self.full())
        write(skill.parent / "scripts" / "update.sh", 'git -C "$CLONE" "$sub"\n')
        self.assertEqual(
            [
                "RUNTIME_NEEDS sandbox-network git $sub scripts/update.sh",
                "RUNTIME_NEEDS write-outside-workspace git $sub scripts/update.sh",
                "RUNTIME_OVERCLAIMED codex sandbox-network,write-outside-workspace",
            ],
            [line for line in self.runtime(skill) if line.startswith(("RUNTIME_NEEDS", "RUNTIME_OVERCLAIMED"))],
        )

    def test_full_on_codex_for_a_git_command_no_reader_reads_is_overclaimed(self) -> None:
        # A program no reader reads may be git running any subcommand, and so may a glob or brace word, which Bash
        # makes other words of; the nearest forms each reader reads give the subcommand they name.
        skill = self.skill("Body.\n", self.full())
        for text in (
            "timeout --sig TERM 5 git push",
            "source lib.sh",
            "declare -a a='($(git push))'",
            'env "$tool" push',
            "git {push,x}",
            "git pu?h",
            "{git,x} push",
            "read a['$(git push)'] <<< 1",
            "n=b; declare -a \"$n\"='($(git push) 1)'",
            "tar --use-compress-program='git push' -cf a b",
            'prog=\'BEGIN{system("git push")}\'; awk "$prog"',
        ):
            with self.subTest(text=text):
                write(skill.parent / "scripts" / "update.sh", f"{text}\n")
                self.assertEqual(
                    [
                        "RUNTIME_NEEDS sandbox-network git <value> scripts/update.sh",
                        "RUNTIME_NEEDS write-outside-workspace git <value> scripts/update.sh",
                        "RUNTIME_OVERCLAIMED codex sandbox-network,write-outside-workspace",
                    ],
                    [line for line in self.runtime(skill) if line.startswith(("RUNTIME_NEEDS", "RUNTIME_OVERCLAIMED"))],
                )
        for text in (
            "timeout --signal TERM 5 git status",
            "env git status",
            "declare -a a=(1 2)",
            "f() { local re='(^|/)x$'; }",
            "readonly PATTERN='(feat|fix)'",
            "tar -xf a | awk '{ print $1 }' | sort -u",
        ):
            with self.subTest(text=text):
                write(skill.parent / "scripts" / "update.sh", f"{text}\n")
                self.assertEqual([], [line for line in self.runtime(skill) if line.startswith("RUNTIME_OVERCLAIMED")])

    def test_a_powershell_script_pwsh_cannot_read_fails_the_runtime_derivation(self) -> None:
        skill = self.skill("Body.\n", self.full())
        write(skill.parent / "scripts" / "update.ps1", "git push\n")
        with (
            mock.patch.object(powershell_commands, "find_executable", return_value=None),
            self.assertRaises(skill_inventory.InputError) as raised,
        ):
            skill_inventory.own_needs(skill.parent)
        self.assertEqual("cannot read a PowerShell script's commands: pwsh was not found", str(raised.exception))

    def test_full_on_codex_for_a_python_git_fetch_is_overclaimed(self) -> None:
        skill = self.skill("Body.\n", self.full())
        write(skill.parent / "scripts" / "test_update.py", 'git(root, "fetch", "origin")\n')
        write(skill.parent / "scripts" / "update.py", 'git(root, "status")\n')
        self.assertEqual([], [line for line in self.runtime(skill) if line.startswith("RUNTIME_OVERCLAIMED")])
        write(skill.parent / "scripts" / "update.py", 'services.git.run(["fetch", "origin"])\n')
        self.assertEqual(
            [
                "RUNTIME_NEEDS sandbox-network git fetch scripts/update.py",
                "RUNTIME_NEEDS write-outside-workspace git fetch scripts/update.py",
                "RUNTIME_OVERCLAIMED codex sandbox-network,write-outside-workspace",
            ],
            [line for line in self.runtime(skill) if line.startswith(("RUNTIME_NEEDS", "RUNTIME_OVERCLAIMED"))],
        )

    def test_full_on_codex_for_a_python_git_subcommand_no_literal_names_is_overclaimed(self) -> None:
        # The evidence keeps its `git <subcommand> <script>` shape: the unread subcommand is the parser's word for a
        # value, never an empty field.
        skill = self.skill("Body.\n", self.full())
        write(skill.parent / "scripts" / "update.py", 'git.output(["-C", directory, verb])\n')
        unread = powershell_commands.UNREAD_WORD
        self.assertEqual(
            [
                f"RUNTIME_NEEDS sandbox-network git {unread} scripts/update.py",
                f"RUNTIME_NEEDS write-outside-workspace git {unread} scripts/update.py",
                "RUNTIME_OVERCLAIMED codex sandbox-network,write-outside-workspace",
            ],
            [line for line in self.runtime(skill) if line.startswith(("RUNTIME_NEEDS", "RUNTIME_OVERCLAIMED"))],
        )

    def test_full_on_codex_for_a_module_that_writes_outside_the_workspace_is_overclaimed(self) -> None:
        skill = self.skill("Body.\n", self.full(skill_deps=["store"]))
        write(skill.parent / "scripts" / "run.py", "import state\n")
        store = write(self.root / "skills" / "store" / "scripts" / "state.py", "def default_path(): ...\n")
        self.assertEqual([], [line for line in self.runtime(skill) if line.startswith("RUNTIME_OVERCLAIMED")])
        write(store, 'WRITES_OUTSIDE_WORKSPACE = "the store, in the home folder"\n')
        self.assertEqual(
            [
                "RUNTIME_NEEDS write-outside-workspace module state.py",
                "RUNTIME_OVERCLAIMED codex write-outside-workspace",
            ],
            [line for line in self.runtime(skill) if line.startswith(("RUNTIME_NEEDS", "RUNTIME_OVERCLAIMED"))],
        )
        write(store, "def (\n")
        with self.assertRaises(skill_inventory.InputError) as raised:
            skill_inventory.own_needs(skill.parent)
        self.assertEqual(
            "cannot read a module scripts/run.py runs with: state.py: invalid syntax at line 1", str(raised.exception)
        )

    def test_a_sibling_script_a_grant_runs_shows_its_needs(self) -> None:
        grant = 'Bash(python "${CLAUDE_SKILL_DIR}/../store/scripts/save.py" *)'
        skill = self.skill("Body.\n", self.full(), frontmatter=f"allowed-tools: [{grant!r}]\n")
        write(self.root / "skills" / "store" / "scripts" / "save.py", 'import state\n\ngit(root, "commit")\n')
        write(self.root / "skills" / "store" / "scripts" / "state.py", 'WRITES_OUTSIDE_WORKSPACE = "the store"\n')
        self.assertEqual(
            [
                "RUNTIME_NEEDS write-outside-workspace git commit ../store/scripts/save.py",
                "RUNTIME_NEEDS write-outside-workspace module state.py",
                "RUNTIME_OVERCLAIMED codex write-outside-workspace",
            ],
            [line for line in self.runtime(skill) if line.startswith(("RUNTIME_NEEDS", "RUNTIME_OVERCLAIMED"))],
        )

    def test_a_sibling_script_a_grant_names_that_is_not_there_shows_no_needs(self) -> None:
        grant = 'Bash(python "${CLAUDE_SKILL_DIR}/../store/scripts/gone.py" *)'
        skill = self.skill("Body.\n", self.full(), frontmatter=f"allowed-tools: [{grant!r}]\n")
        write(self.root / "skills" / "store" / "scripts" / "save.py", 'git(root, "commit")\n')
        self.assertEqual(
            [], [line for line in self.runtime(skill) if line.startswith(("RUNTIME_NEEDS", "RUNTIME_OVERCLAIMED"))]
        )

    def test_a_git_command_only_a_grant_names_shows_its_need(self) -> None:
        skill = self.skill("Body.\n", self.full(), frontmatter="allowed-tools: ['Bash(git commit *)']\n")
        self.assertEqual(
            [
                "RUNTIME_NEEDS write-outside-workspace grant Bash(git commit *)",
                "RUNTIME_OVERCLAIMED codex write-outside-workspace",
            ],
            [line for line in self.runtime(skill) if line.startswith(("RUNTIME_NEEDS", "RUNTIME_OVERCLAIMED"))],
        )

    def test_a_skill_with_readable_metadata_or_none_at_all_has_its_needs_derived(self) -> None:
        readable = self.skill("Body.\n", self.full(tools=["gh"]))
        self.assertEqual({"sandbox-network"}, skill_inventory.own_needs(readable.parent))
        bare = write(self.root / "skills" / "beta" / "SKILL.md", "---\ndescription: Run.\n---\nBody.\n")
        self.assertFalse((self.root / "deploy-meta" / "beta.json").exists())
        self.assertEqual(set(), skill_inventory.own_needs(bare.parent))

    def test_metadata_it_cannot_read_is_named_rather_than_read_as_no_declaration(self) -> None:
        skill = self.skill("Body.\n", self.full(tools="gh"))
        self.assertEqual(["RUNTIME_UNREADABLE its metadata cannot be read"], self.runtime(skill))
        metadata = self.root / "deploy-meta" / "alpha.json"
        with self.assertRaises(skill_inventory.InputError) as raised:
            skill_inventory.own_needs(skill.parent)
        self.assertEqual(f"cannot read {metadata.as_posix()}: not metadata it reads", str(raised.exception))

    def test_a_python_script_that_does_not_parse_fails_the_runtime_derivation(self) -> None:
        skill = self.skill("Body.\n", self.full())
        write(skill.parent / "scripts" / "update.py", "git(\n")
        with self.assertRaisesRegex(skill_inventory.InputError, "update.py: not valid Python"):
            skill_inventory.own_needs(skill.parent)

    def test_a_python_script_past_the_readers_bound_fails_the_runtime_derivation_as_valid_python(self) -> None:
        # A sum of 199 terms nests 201 levels: valid Python the parser reads, past the reader's 200-level bound.
        skill = self.skill("Body.\n", self.full())
        script = write(skill.parent / "scripts" / "update.py", "x = " + " + ".join(["1"] * 199) + "\n")
        with self.assertRaises(skill_inventory.InputError) as raised:
            skill_inventory.own_needs(skill.parent)
        self.assertEqual(
            f"cannot read {script.as_posix()}: Python that nests deeper than the reader follows", str(raised.exception)
        )

    def test_a_bash_script_the_grammar_refuses_fails_the_runtime_derivation(self) -> None:
        # Bash runs the lines before a syntax error, so its git commands cannot be trusted as read, and reading none
        # would pass a skill whose script reaches a remote.
        for text in ("git fetch\nif true; then\n", "eval 'git push \"'\n"):
            with self.subTest(text=text):
                skill = self.skill("Body.\n", self.full())
                script = write(skill.parent / "scripts" / "update.sh", text)
                with self.assertRaises(skill_inventory.InputError) as raised:
                    skill_inventory.own_needs(skill.parent)
                self.assertRegex(
                    str(raised.exception),
                    rf"^cannot read {re.escape(script.as_posix())}: not Bash the grammar reads \(",
                )

    def test_a_powershell_script_pwsh_does_not_read_in_time_fails_naming_the_timeout_never_the_script(self) -> None:
        # A read that runs out of time says nothing of the script, so it is never reported as the script's refusal.
        skill = self.skill("Body.\n", self.full())
        write(skill.parent / "scripts" / "update.ps1", "bash -c 'git fetch; if true; then'\n")
        with (
            mock.patch.object(powershell_commands, "find_executable", return_value="pwsh"),
            mock.patch.object(
                powershell_commands, "run_bounded", side_effect=subprocess.TimeoutExpired(["pwsh"], 120.0)
            ),
            mock.patch.object(powershell_commands, "READ_SECONDS", 120.0),
            self.assertRaises(skill_inventory.InputError) as raised,
        ):
            skill_inventory.own_needs(skill.parent)
        self.assertEqual(
            "cannot read a PowerShell script's commands: pwsh did not finish within 120 seconds", str(raised.exception)
        )

    def test_a_powershell_script_whose_bash_shell_runs_bash_the_grammar_refuses_fails_naming_it(self) -> None:
        # The -c script a PowerShell script's Bash shell runs is read as Bash, so one the grammar refuses fails the
        # derivation as a Bash script does, naming the PowerShell script it stands in.
        skill = self.skill("Body.\n", self.full())
        script = write(skill.parent / "scripts" / "update.ps1", "bash -c 'git fetch; if true; then'\n")
        with self.assertRaises(skill_inventory.InputError) as raised:
            skill_inventory.own_needs(skill.parent)
        self.assertEqual(
            f"cannot read {script.as_posix()}: a Bash script it runs is not Bash the grammar reads (expected `fi`)",
            str(raised.exception),
        )

    def test_a_partial_declaration_naming_the_lack_is_not_overclaimed(self) -> None:
        partial = {"level": "partial", "needs": ["sandbox-network"], "reason": "Its gh calls need the network."}
        support = {"claude-code": "full", "codex": partial, "copilot-cli": "full"}
        skill = self.skill("Body.\n", {"tools": ["gh"], "runtime_support": support})
        self.assertEqual(
            [
                "RUNTIME claude-code full needs=none",
                "RUNTIME codex partial needs=sandbox-network Its gh calls need the network.",
                "RUNTIME copilot-cli full needs=none",
                "RUNTIME_NEEDS sandbox-network tool gh",
            ],
            self.runtime(skill),
        )

    def test_a_skill_needs_what_each_skill_it_invokes_needs_but_not_its_user_only_start(self) -> None:
        skill = self.skill("Then invoke `beta --quick` for each one.\n", self.full())
        self.skill(
            "Run `gamma` once, then invoke `gamma`.\n",
            {"tools": ["gh"]},
            name="beta",
            frontmatter='allowed-tools: ["Agent"]\ndisable-model-invocation: true\n',
        )
        self.skill("Then invoke `alpha` again.\n", name="gamma", frontmatter='allowed-tools: ["Workflow"]\n')
        self.assertEqual(
            [
                "RUNTIME_NEEDS agent-delegation skill beta",
                "RUNTIME_NEEDS workflow skill beta",
                "RUNTIME_NEEDS sandbox-network skill beta",
                "RUNTIME_OVERCLAIMED codex workflow,sandbox-network",
                "RUNTIME_OVERCLAIMED copilot-cli workflow",
            ],
            [line for line in self.runtime(skill) if line.startswith(("RUNTIME_NEEDS", "RUNTIME_OVERCLAIMED"))],
        )

    def test_an_invoked_skill_s_required_and_optional_tools_each_carry_its_network_need(self) -> None:
        for key in ("tools", "optional_tools"):
            with self.subTest(key=key):
                skill = self.skill("Then invoke `beta`.\n", self.full())
                self.skill("Body.\n", {key: ["gh"]}, name="beta")
                self.assertEqual(
                    ["RUNTIME_NEEDS sandbox-network skill beta"],
                    [line for line in self.runtime(skill) if line.startswith("RUNTIME_NEEDS")],
                )

    def test_a_lowercase_skill_md_audited_on_its_own_invokes_nothing_and_reads_no_other_file(self) -> None:
        self.skill("Body.\n", self.full())
        skill = self.root / "skills" / "alpha" / "SKILL.md"
        lowered = skill.with_name("skill.md")
        skill.rename(lowered)
        # The main file in another case, which only a folder that folds case takes for SKILL.md: there it is audited
        # on its own, invoking nothing, and where the folder keeps case the folder has no SKILL.md to audit.
        if (lowered.parent / "SKILL.md").exists():  # the folder's own lookup, which asks its file system
            self.assertEqual(
                [
                    "RUNTIME claude-code full needs=none",
                    "RUNTIME codex full needs=none",
                    "RUNTIME copilot-cli full needs=none",
                ],
                self.runtime(lowered),
            )
        else:
            code, lines, _ = run("tools", str(lowered))
            self.assertEqual((1, [f"FAILED no SKILL.md in {lowered.parent}"]), (code, lines))

    def test_an_invoked_skill_with_a_lowercase_skill_md_carries_its_needs_only_where_its_folder_folds_case(
        self,
    ) -> None:
        # The sibling was known only by an exact SKILL.md, so where its folder folds case and a runtime opens its
        # skill.md, what it needs was not carried to the skill invoking it.
        skill = self.skill("Then invoke `beta`.\n", self.full())
        self.skill("Body.\n", {"tools": ["gh"]}, name="beta")
        beta = self.root / "skills" / "beta"
        (beta / "SKILL.md").rename(beta / "skill.md")
        folds = (beta / "SKILL.md").exists()  # the folder's own lookup, which asks its file system
        self.assertEqual(
            ["RUNTIME_NEEDS sandbox-network skill beta"] if folds else [],
            [line for line in self.runtime(skill) if line.startswith("RUNTIME_NEEDS")],
        )

    def test_a_missing_or_malformed_declaration_and_a_skill_outside_a_source_tree(self) -> None:
        self.assertEqual(["RUNTIME_UNDECLARED"], self.runtime(self.skill("Body.\n")))
        broken = self.runtime(self.skill("Body.\n", {"runtime_support": {"codex": "full"}}, name="beta"))
        self.assertEqual(["RUNTIME_UNREADABLE runtime_support does not declare claude-code"], broken)
        deployed = write(self.root / "home" / ".claude" / "skills" / "alpha" / "SKILL.md", "Body.\n")
        self.assertEqual([], self.runtime(deployed))


# A plugin agent as tools/plugin_build.py writes it: the definition without its hooks, which move into the plugin's
# hooks file with each template value answered.
PLUGIN_AGENT = "---\nname: guarded\ndescription: Runs one prepared role.\ntools: Read, Grep\nmodel: inherit\n---\nGo.\n"
PLUGIN_HOOKS = {
    "hooks": {
        "PreToolUse": [
            {
                "matcher": "Read|Grep",
                "hooks": [{"type": "command", "command": 'python -I -B -c "import guard"', "timeout": 30}],
            }
        ],
        "Stop": [{"hooks": [{"type": "command", "command": "node stop.js", "onFailure": "block"}, {"type": "x"}]}],
    }
}


class PluginTests(TemporaryTestCase):
    """A skill's plugin form, in a plugin tree laid out as tools/plugin_build.py writes one and Claude Code installs
    one: the manifest, the skills with their template values answered, the agents namespaced under the plugin."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.home = self.root / "home with space"
        self.built = self.root / "built plugins"

    def plugin(self, name: str = "fixture-skills", folder: Path | None = None, hooks: object = None) -> Path:
        root = (self.built if folder is None else folder) / name
        write(root / ".claude-plugin" / "plugin.json", json.dumps({"name": name, "version": "0.0.0-dev"}))
        if hooks is not None:
            write(root / "hooks" / "hooks.json", json.dumps(hooks))
        return root

    def skill(self, root: Path, name: str = "alpha", text: str = "---\ndescription: Run.\n---\nBody.\n") -> Path:
        return write(root / "skills" / name / "SKILL.md", text)

    def locate(self, argument: str) -> list[str]:
        code, lines, error = run("locate", argument, "--home", str(self.home), "--repo", str(self.root / "repo"))
        self.assertEqual(("", 0 if lines and lines[-1].startswith("PLUGIN ") else 1), (error, code))
        return lines[1:]

    def test_a_directory_in_the_hooks_file_place_is_refused_by_name_never_read_as_no_hooks(self) -> None:
        root = self.plugin()
        skill = self.skill(root)
        hooks = root / "hooks" / "hooks.json"
        hooks.mkdir(parents=True)
        with self.assertRaises(skill_inventory.InputError) as caught:
            skill_inventory.plugin_hooks(skill.parent)
        self.assertEqual(f"cannot read {hooks.as_posix()}: not a file", str(caught.exception))

    def test_locate_finds_a_skill_in_a_built_plugin_folder_with_its_plugin(self) -> None:
        root = self.plugin()
        skill = self.skill(root)
        write(self.home / ".claude" / "skills" / "alpha" / "SKILL.md", "deployed")
        found = [
            f"SKILL_FILE {skill.as_posix()}",
            f"SKILL_DIR {skill.parent.as_posix()}",
            "SCOPE plugin",
            f"PLUGIN fixture-skills {root.as_posix()}",
        ]
        self.assertEqual(found, self.locate(f"alpha {self.built}"))
        self.assertEqual(found, self.locate(f"fixture-skills:alpha {root}"))

    def test_a_skill_two_plugins_carry_is_ambiguous_until_its_plugin_is_named(self) -> None:
        default, dotnet = self.plugin(), self.plugin("fixture-skills-dotnet")
        self.skill(default, "core")
        core = self.skill(dotnet, "core")
        lines = self.locate(f"core {self.built}")
        self.assertEqual(["AMBIGUOUS plugin", "AMBIGUOUS plugin"], [" ".join(line.split()[:2]) for line in lines[:2]])
        self.assertTrue(lines[2].endswith("Name the plugin, as <plugin>:<skill>, or its folder."), lines)
        self.assertEqual(f"SKILL_FILE {core.as_posix()}", self.locate(f"fixture-skills-dotnet:core {self.built}")[0])

    def test_an_installed_plugin_is_audited_when_it_is_the_only_copy_or_is_named(self) -> None:
        cache = self.home / ".claude" / "plugins" / "cache" / "fixture-market" / "fixture-skills"
        root = self.plugin(folder=cache, name="1.0.0")
        write(root / ".claude-plugin" / "plugin.json", json.dumps({"name": "fixture-skills"}))
        self.skill(root)
        self.assertEqual("SCOPE plugin", self.locate("alpha")[2])
        deployed = write(self.home / ".claude" / "skills" / "alpha" / "SKILL.md", "deployed")
        code, lines, _ = run("locate", "alpha", "--home", str(self.home))
        self.assertEqual((0, f"SKILL_FILE {deployed.as_posix()}", "SCOPE user"), (code, lines[1], lines[-1]))
        self.assertEqual(f"PLUGIN fixture-skills {root.as_posix()}", self.locate("fixture-skills:alpha")[-1])

    def test_a_skill_no_plugin_carries_lists_each_plugins_skills_by_their_plugin_names(self) -> None:
        self.skill(self.plugin(), "alpha")
        self.skill(self.plugin("other"), "beta")
        code, lines, _ = run("locate", f"gamma {self.built}", "--home", str(self.home))
        self.assertEqual(1, code)
        self.assertEqual(
            [
                "NOT_FOUND gamma",
                "AVAILABLE plugin fixture-skills:alpha",
                "AVAILABLE plugin other:beta",
                "STOP skill 'gamma' not found. Available skills: plugin: fixture-skills:alpha, other:beta",
            ],
            lines[1:],
        )

    def test_a_plugin_folder_that_does_not_exist_fails(self) -> None:
        code, lines, _ = run("locate", f"alpha {self.root / 'absent'}", "--home", str(self.home))
        self.assertEqual((1, [f"FAILED plugin folder not found: {(self.root / 'absent').as_posix()}"]), (code, lines))

    def test_inventory_names_the_plugin_and_what_it_carries_beside_the_skill(self) -> None:
        root = self.plugin()
        skill = self.skill(root)
        self.skill(root, "ejryan89-skill-core")
        write(root / "agents" / "guarded.md", PLUGIN_AGENT)
        code, lines, _ = run("inventory", str(skill.parent))
        self.assertEqual(0, code)
        self.assertEqual(
            [
                "CARRIED_BY fixture-skills",
                "PLUGIN_CARRIES skill ejryan89-skill-core",
                "PLUGIN_CARRIES agent fixture-skills:guarded",
            ],
            [line for line in lines if line.startswith(("CARRIED_BY", "PLUGIN", "LEFT_OUT", "DECLARED"))],
        )

    def test_scan_reads_namespaced_agents_and_the_hooks_the_plugin_runs_in_every_session(self) -> None:
        root = self.plugin(hooks=PLUGIN_HOOKS)
        skill = self.skill(
            root,
            text="---\ndescription: Run.\n---\n"  # 1-3
            "Start one fresh subagent of type `fixture-skills:guarded` for each role.\n"  # 4
            "Without it, start a general-purpose subagent.\n",  # 5
        )
        definition = write(root / "agents" / "guarded.md", PLUGIN_AGENT)
        code, lines, _ = run("scan", str(skill.parent))
        self.assertEqual(0, code)
        self.assertEqual(
            [
                f"AGENT fixture-skills:guarded {definition.as_posix()}",
                "AGENT_TOOLS fixture-skills:guarded Read,Grep",
                "AGENT_MODEL fixture-skills:guarded inherit",
                "AGENT_CLAUDE_MD fixture-skills:guarded loaded",
                "PLUGIN_HOOK PreToolUse Read|Grep python timeout=30 on_failure=default",
                "PLUGIN_HOOK Stop * node timeout=default on_failure=block",
                f"UNGUARDED_SUBAGENT {skill.as_posix()} 5 fixture-skills:guarded",
            ],
            [line for line in lines if line.startswith(("AGENT", "PLUGIN", "UNGUARDED"))],
        )

    def test_scan_reads_the_python_a_plugin_hook_starts_in_every_shell_and_any_other_hook_by_its_first_word(
        self,
    ) -> None:
        # The build writes a hook that starts Python in sh and PowerShell alike, whose first word is `set`.
        started = skill_menu.plugin_hook_command('-I -B -c "import guard"')
        handlers = [{"type": "command", "command": command} for command in (started, "python3 x.py")]
        hooks = {"hooks": {"PreToolUse": [{"matcher": "Read", "hooks": handlers}]}}
        root = self.plugin(hooks=hooks)
        skill = self.skill(root, text="---\ndescription: Run.\n---\nStart a `fixture-skills:guarded` subagent.\n")
        write(root / "agents" / "guarded.md", PLUGIN_AGENT)
        code, lines, _ = run("scan", str(skill.parent))
        self.assertEqual(0, code)
        self.assertEqual(
            [
                "PLUGIN_HOOK PreToolUse Read python timeout=default on_failure=default",
                "PLUGIN_HOOK PreToolUse Read python3 timeout=default on_failure=default",
            ],
            [line for line in lines if line.startswith("PLUGIN_HOOK")],
        )

    def test_a_skill_in_a_plugin_without_hooks_prints_none(self) -> None:
        skill = self.skill(self.plugin(), text="---\ndescription: Run.\n---\nStart a general-purpose subagent.\n")
        code, lines, _ = run("scan", str(skill.parent))
        self.assertEqual((0, []), (code, [line for line in lines if line.startswith(("PLUGIN", "UNGUARDED"))]))

    def test_a_hooks_file_that_is_not_json_fails_the_scan(self) -> None:
        root = self.plugin()
        write(root / "hooks" / "hooks.json", "{not json")
        code, lines, _ = run("scan", str(self.skill(root).parent))
        self.assertEqual(1, code)
        self.assertTrue(lines[-1].startswith(f"FAILED {(root / 'hooks' / 'hooks.json').as_posix()} is not JSON"))

    def test_a_hooks_file_that_is_not_a_json_object_fails_the_scan(self) -> None:
        for shape, text in (("list", "[]"), ("string", '"hooks"'), ("null", "null")):
            with self.subTest(shape=shape):
                root = self.plugin(folder=self.root / shape)
                hooks = write(root / "hooks" / "hooks.json", text)
                code, lines, _ = run("scan", str(self.skill(root).parent))
                self.assertEqual((1, f"FAILED {hooks.as_posix()} is not a JSON object"), (code, lines[-1]))

    def test_a_hooks_file_member_of_another_kind_fails_the_scan_by_name(self) -> None:
        group = {"matcher": "Bash", "hooks": [{"type": "command", "command": "check"}]}

        def handlers(*listed: object) -> dict[str, object]:
            return {"hooks": {"PreToolUse": [{**group, "hooks": list(listed)}]}}

        handler_kind = "each handler of hook event 'PreToolUse' must be an object naming its type as text"
        cases: dict[str, tuple[object, str]] = {
            "hooks": ({"hooks": [group]}, "'hooks' must be an object mapping event names to matcher groups"),
            "event": ({"hooks": {"PreToolUse": group}}, "hook event 'PreToolUse' must be a list of matcher groups"),
            "group": (
                {"hooks": {"PreToolUse": ["Bash"]}},
                "each matcher group of hook event 'PreToolUse' must be an object",
            ),
            "matcher": (
                {"hooks": {"PreToolUse": [{**group, "matcher": ["Bash"]}]}},
                "a matcher of hook event 'PreToolUse' must be text",
            ),
            "handlers": (
                {"hooks": {"PreToolUse": [{**group, "hooks": {"type": "command", "command": "check"}}]}},
                "each matcher group of hook event 'PreToolUse' needs a 'hooks' list",
            ),
            "handler": (handlers("check"), handler_kind),
            "type": (handlers({"type": 1, "command": "check"}), handler_kind),
            "command": (
                handlers({"type": "command", "command": ["check"]}),
                "a command hook of hook event 'PreToolUse' needs its command as text",
            ),
        }
        for member, (document, reason) in cases.items():
            with self.subTest(member=member):
                root = self.plugin(folder=self.root / member, hooks=document)
                code, lines, _ = run("scan", str(self.skill(root).parent))
                hooks = (root / "hooks" / "hooks.json").as_posix()
                self.assertEqual(
                    (1, f"FAILED {hooks} is not a hooks file Claude Code reads: {reason}"), (code, lines[-1])
                )

    def test_a_hooks_file_without_hooks_or_with_handlers_of_another_type_holds_no_command_hook(self) -> None:
        documents = {
            "absent": {},
            "null": {"hooks": None},
            "prompt": {"hooks": {"Stop": [{"hooks": [{"type": "prompt", "prompt": "Check."}]}]}},
        }
        for name, document in documents.items():
            with self.subTest(document=name):
                root = self.plugin(folder=self.root / name, hooks=document)
                self.assertEqual([], skill_inventory.plugin_hooks(self.skill(root).parent))

    def test_each_command_hook_names_its_matcher_group_counted_from_one_across_events(self) -> None:
        def command(name: str) -> dict[str, str]:
            return {"type": "command", "command": name}

        events = {
            "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "prompt", "prompt": "Check."}, command("one")]}],
            "Stop": [{"hooks": [command("two")]}, {"matcher": "Read", "hooks": [command("three"), command("four")]}],
        }
        root = self.plugin(hooks={"hooks": events})
        found = skill_inventory.plugin_hooks(self.skill(root).parent)
        self.assertEqual(
            [
                ("PreToolUse", 1, "one", "Bash"),
                ("Stop", 2, "two", "*"),
                ("Stop", 3, "three", "Read"),
                ("Stop", 3, "four", "Read"),
            ],
            [(hook.event, hook.group, hook.program, matcher) for hook, matcher in found],
        )

    def test_a_matcher_group_without_a_matcher_or_with_an_empty_one_matches_every_tool(self) -> None:
        groups = [
            {"hooks": [{"type": "command", "command": "one"}]},
            {"matcher": "", "hooks": [{"type": "command", "command": "two"}]},
        ]
        root = self.plugin(hooks={"hooks": {"PreToolUse": groups}})
        found = skill_inventory.plugin_hooks(self.skill(root).parent)
        self.assertEqual([("one", "*"), ("two", "*")], [(hook.program, matcher) for hook, matcher in found])

    def test_an_unparseable_hooks_file_fails_the_scan(self) -> None:
        for shape, text in UNPARSEABLE_JSON.items():
            with self.subTest(shape=shape):
                root = self.plugin(folder=self.root / shape)
                hooks = write(root / "hooks" / "hooks.json", text)
                code, lines, _ = run("scan", str(self.skill(root).parent))
                self.assertEqual(1, code)
                self.assertTrue(lines[-1].startswith(f"FAILED {hooks.as_posix()} is not JSON: "), lines[-1])

    def test_an_unparseable_manifest_names_no_plugin_and_the_scan_carries_on(self) -> None:
        for shape, text in UNPARSEABLE_JSON.items():
            with self.subTest(shape=shape):
                root = self.plugin(folder=self.root / shape, hooks=PLUGIN_HOOKS)
                write(root / ".claude-plugin" / "plugin.json", text)
                code, lines, error = run("scan", str(self.skill(root).parent))
                self.assertEqual(0, code, error)
                self.assertEqual([], [line for line in lines if line.startswith(("PLUGIN", "FAILED"))])

    def test_every_hooks_field_prints_as_one_field_of_one_line_whatever_it_holds(self) -> None:
        for index, character in enumerate(LINE_UNSAFE_CHARACTERS):
            with self.subTest(character=repr(character)):
                forged = f"x{character}PLUGIN_HOOK forged"
                handler = {"type": "command", "command": f"py{character}thon -c 1", "timeout": forged}
                group = {"matcher": f"Read{forged}", "hooks": [{**handler, "onFailure": forged}]}
                root = self.plugin(folder=self.root / f"case {index}", hooks={"hooks": {f"Pre{forged}": [group]}})
                code, lines, error = run("scan", str(self.skill(root).parent))
                self.assertEqual(0, code, error)
                field = "xPLUGIN_HOOKforged"
                program = "py" if character.isspace() else "python"
                self.assertEqual(
                    [f"PLUGIN_HOOK Pre{field} Read{field} {program} timeout={field} on_failure={field}"],
                    [line for line in lines if "PLUGIN_HOOK" in line],
                )
                self.assertEqual([], [line for line in lines if LINE_UNSAFE.search(line)])

    def test_tools_judges_each_grant_against_the_plugins_answered_commands(self) -> None:
        # tools/plugin_build.py answers {{PYTHON}} with python in the fence and in the grant that names it, so the
        # answered grant matches its fence; a grant written by hand for another interpreter matches no command.
        own = '"${CLAUDE_SKILL_DIR}/scripts/tool.py"'
        quoted = own.replace('"', '\\"')
        skill = self.skill(
            self.plugin(),
            text="---\ndescription: Run.\n"
            f'allowed-tools: ["Bash(python -B {quoted} list *)", "Bash(python3 -B {quoted} report *)"]\n'
            "---\n```bash\n"
            f"python -B {own} list\n"
            "```\n```bash\n"
            f"python -B {own} report\n"  # 9
            "```\n",
        )
        code, lines, _ = run("tools", str(skill))
        self.assertEqual(0, code)
        self.assertEqual(
            [f"UNGRANTED Bash 9 python -B {own} report", f"IDLE_ALLOWED Bash(python3 -B {own} report *)"],
            [line for line in lines if line.startswith(("UNGRANTED Bash", "IDLE_ALLOWED"))],
        )


class SourcePluginTests(SourceTreeTestCase):
    """In its source tree, the plugins the source makes that carry the skill, or why none does."""

    def source(self, document: object = None) -> None:
        write(self.root / "source.json", json.dumps({"id": "owner/fixture-skills"} if document is None else document))
        write(self.root / ".claude-plugin" / "marketplace.json", '{"plugins": []}')

    def plugins(self, skill: Path) -> list[str]:
        return self.lines("inventory", skill.parent, ("CARRIED_BY", "LEFT_OUT", "PLUGINS_UNREADABLE"))

    def test_the_plugins_that_carry_the_skill_are_named(self) -> None:
        self.source({"id": "owner/fixture-skills", "bundles": {"dotnet": {"members": ["dotnet-one"], "opt_in": True}}})
        core = self.skill("Core.\n", {"selectable": False}, name="core")
        self.skill("Alpha.\n", {"skill_deps": ["core"]})
        self.skill("One.\n", {"skill_deps": ["core"]}, name="dotnet-one")
        self.assertEqual(["CARRIED_BY fixture-skills", "CARRIED_BY fixture-skills-dotnet"], self.plugins(core))

    def test_a_skill_no_plugin_carries_names_each_item_that_needs_it_and_why(self) -> None:
        self.source()
        rooted = self.skill("Rooted.\n", {"selectable": False, "required_vars": ["SOURCE_ROOT"]}, name="rooted")
        cleanup = self.skill("Cleanup.\n", {"skill_deps": ["rooted"]}, name="cleanup")
        orphan = self.skill("Orphan.\n", {"selectable": False}, name="orphan")
        # Built so that no template token appears in a skill's files, where the deployer would render one.
        reason = "LEFT_OUT cleanup rooted takes {" + "{SOURCE_ROOT}" + "}, which a plugin has no value for"
        self.assertEqual([reason], self.plugins(cleanup))
        self.assertEqual([reason], self.plugins(rooted))
        self.assertEqual(["LEFT_OUT orphan no menu item needs it"], self.plugins(orphan))

    def test_a_source_without_a_marketplace_makes_no_plugin_and_one_it_cannot_read_says_so(self) -> None:
        skill = self.skill("Alpha.\n")
        self.assertEqual([], self.plugins(skill))
        self.source({"id": "no-slash"})
        lines = self.plugins(skill)
        self.assertEqual(1, len(lines), lines)
        self.assertTrue(lines[0].startswith("PLUGINS_UNREADABLE ") and "names no source ID" in lines[0], lines)

    @LINKABLE
    def test_a_metadata_entry_whose_stat_fails_makes_the_plugins_unreadable_and_the_inventory_goes_on(self) -> None:
        # A link to itself fails its stat with ELOOP: the inventory names it and goes on, never ending FAILED.
        self.source()
        skill = self.skill("Alpha.\n")
        (self.root / "deploy-meta" / "x.json").symlink_to("x.json")
        plugins = self.plugins(skill)
        self.assertEqual(1, len(plugins), plugins)
        self.assertTrue(plugins[0].startswith("PLUGINS_UNREADABLE ") and "deploy-meta/x.json" in plugins[0], plugins)

    @LINKABLE
    def test_a_source_file_that_is_a_link_out_of_the_tree_makes_the_plugins_unreadable(self) -> None:
        # The examined repository's authors choose what a link reaches, so its source is never read through one.
        self.source()
        skill = self.skill("Alpha.\n")
        outside = write(self.root.parent / "outside.json", json.dumps({"id": "outside/secret"}))
        (self.root / "source.json").unlink()
        (self.root / "source.json").symlink_to(outside)
        plugins = self.plugins(skill)
        self.assertEqual(1, len(plugins), plugins)
        self.assertTrue(plugins[0].startswith("PLUGINS_UNREADABLE ") and "a link" in plugins[0], plugins)

    def test_a_dependency_list_of_another_kind_makes_the_plugins_unreadable_as_the_metadata_is(self) -> None:
        # The metadata says DECLARED_UNREADABLE, so the plugins cannot be planned either: never a CARRIED_BY that
        # reads the dependencies as none.
        self.source()
        skill = self.skill("Alpha.\n", {"skill_deps": "core"})
        declared = self.lines("inventory", skill.parent, ("DECLARED_UNREADABLE",))
        self.assertEqual(1, len(declared), declared)
        self.assertTrue(declared[0].endswith("deploy-meta/alpha.json"), declared)
        lines = self.plugins(skill)
        self.assertEqual(1, len(lines), lines)
        self.assertTrue(lines[0].startswith("PLUGINS_UNREADABLE ") and "skill_deps is not a list" in lines[0], lines)

    def test_a_null_dependency_list_and_null_bundles_read_as_none_as_the_deployer_reads_them(self) -> None:
        # The deployer's loader deploys this source, so the metadata is readable and the plugin carries the skill.
        self.source({"id": "owner/fixture-skills", "bundles": None})
        skill = self.skill("Alpha.\n", {"skill_deps": None, "shared_deps": None, "required_vars": None})
        self.assertEqual([], self.lines("inventory", skill.parent, ("DECLARED_UNREADABLE",)))
        self.assertEqual(["CARRIED_BY fixture-skills"], self.plugins(skill))

    def test_a_byte_order_mark_and_a_folder_named_like_metadata_read_as_the_deployer_reads_them(self) -> None:
        # The deployer's loader deploys this source: it reads source.json and the metadata past their byte-order marks,
        # as Windows PowerShell 5.1 saves them, and passes over a folder named like a skill's metadata.
        self.source()
        skill = self.skill("Alpha.\n", {"skill_deps": []})
        for path in (self.root / "source.json", self.root / "deploy-meta" / "alpha.json"):
            path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
        (self.root / "deploy-meta" / "gamma.json").mkdir()
        self.assertEqual([], self.lines("inventory", skill.parent, ("DECLARED_UNREADABLE",)))
        self.assertEqual(["CARRIED_BY fixture-skills"], self.plugins(skill))


class JsonFileDecodingTests(TemporaryTestCase):
    """Each JSON file the inventory reads decodes as UTF-8 on every platform, whatever the locale's codec."""

    def write_json(self, path: Path, value: object) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(json.dumps(value, ensure_ascii=False).encode("utf-8"))

    def test_metadata_reads_its_non_ascii_text(self) -> None:
        self.write_json(self.root / "deploy-meta" / "example.json", {"about": "café"})
        self.assertEqual({"about": "café"}, skill_inventory.read_metadata(self.root, "example"))

    def test_a_plugin_manifest_beside_non_ascii_text_names_its_plugin(self) -> None:
        self.write_json(self.root / ".claude-plugin" / "plugin.json", {"description": "café", "name": "example"})
        self.assertEqual("example", skill_inventory.manifest_name(self.root))

    def test_a_trigger_scenario_with_non_ascii_requests_is_counted(self) -> None:
        self.write_json(self.root / "deploy-meta" / "example.json", {})
        scenario = self.root / skill_inventory.TRIGGER_SCENARIOS / "example" / "description" / "scenario.json"
        self.write_json(scenario, {"mode": "trigger", "requests": ["café"], "near_misses": []})
        self.assertEqual(
            [f"TRIGGER_SCENARIO {scenario.as_posix()} 1 0"],
            skill_inventory.trigger_scenario_lines(self.root / "skills" / "example", "model"),
        )

    def test_a_scenario_file_that_cannot_be_read_is_named_and_never_reads_as_missing(self) -> None:
        self.write_json(self.root / "deploy-meta" / "example.json", {})
        scenarios = self.root / skill_inventory.TRIGGER_SCENARIOS / "example"
        write(scenarios / "broken" / "scenario.json", "{")
        self.write_json(scenarios / "listed" / "scenario.json", ["trigger"])
        (scenarios / "folder" / "scenario.json").mkdir(parents=True)
        lines = skill_inventory.trigger_scenario_lines(self.root / "skills" / "example", "model")
        self.assertEqual(
            [
                ("TRIGGER_SCENARIO_UNREADABLE", (scenarios / name / "scenario.json").as_posix())
                for name in ("broken", "folder", "listed")
            ],
            [tuple(line.split()[:2]) for line in lines],
        )
        self.assertIn("not JSON", lines[0])
        self.assertTrue(lines[2].endswith("not a JSON object"), lines[2])
        # A folder where the file should be is refused by the JSON reader before anything opens it, in the same words
        # on every platform, rather than with the error each platform's open gives for a folder.
        folder = (scenarios / "folder" / "scenario.json").as_posix()
        self.assertEqual(f"TRIGGER_SCENARIO_UNREADABLE {folder} not a file", lines[1])


def test_a_line_splits_into_sentences_and_clauses_before_a_capital_span_emphasis_or_parenthesis() -> None:
    line = "Read it. Then stop; `NEXT` runs! (Once) more? *Done* here, e.g. lower stays."
    assert skill_inventory.sentences(line) == [
        "Read it.",
        "Then stop;",
        "`NEXT` runs!",
        "(Once) more?",
        "*Done* here, e.g. lower stays.",
    ]


def link_folder(target: Path, link: Path) -> None:
    """A real link to a folder: a junction on Windows, which needs no privilege, else a symbolic link."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def test_a_skill_folder_and_a_link_to_it_are_one_skill(tmp_path: Path) -> None:
    target = tmp_path / "skills" / "real"
    target.mkdir(parents=True)
    link = tmp_path / "linked"
    link_folder(target, link)
    assert skill_inventory.identity(link) == skill_inventory.identity(target)
    assert skill_inventory.identity(tmp_path / "skills" / ".." / "linked") == skill_inventory.identity(target)
    assert skill_inventory.identity(tmp_path / "skills") != skill_inventory.identity(target)


@contextmanager
def denied_stat(target: Path) -> Iterator[None]:
    """A stat of `target` alone that fails, as one in a folder the user may not search does: Path.stat raises
    PermissionError for it, through links or not, and each presence predicate answers False for it, as every one does
    for a failed stat from Python 3.14 on, on Windows without calling Path.stat. Every other path is answered as it is.
    """
    real = Path.stat

    def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if path == target:
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        return real(path, follow_symlinks=follow_symlinks)

    def method(predicate: Callable[..., bool]) -> Callable[..., bool]:
        return lambda path, *rest, **options: False if path == target else predicate(path, *rest, **options)

    def function(predicate: Callable[..., bool]) -> Callable[..., bool]:
        return lambda name, *rest: False if Path(name) == target else predicate(name, *rest)

    with ExitStack() as stack:
        stack.enter_context(mock.patch.object(Path, "stat", autospec=True, side_effect=stat))
        for name in ("exists", "is_file", "is_dir"):
            real_method = getattr(Path, name)
            stack.enter_context(mock.patch.object(Path, name, autospec=True, side_effect=method(real_method)))
        for name in ("exists", "lexists", "isfile", "isdir"):
            stack.enter_context(mock.patch.object(os.path, name, side_effect=function(getattr(os.path, name))))
        yield


PROMPT_BODY = (
    "```bash\n"
    'python -B "${CLAUDE_SKILL_DIR}/scripts/pipeline.py" prepare\n'
    "```\n"
    "Start one subagent with this prompt: `Read <prompt file> and follow it.`\n"
)


def source_skill(root: Path, body: str = "Body.\n", metadata: object = None) -> Path:
    """The folder of a skill alpha in a source tree under root, with its metadata."""
    write(root / "deploy-meta" / "alpha.json", json.dumps({} if metadata is None else metadata))
    write(root / "skills" / "alpha" / "SKILL.md", f"---\ndescription: Run.\n---\n{body}")
    return root / "skills" / "alpha"


def plugin_in_cache(home: Path) -> Path:
    """An installed plugin in Claude Code's plugin cache that carries the skill alpha."""
    plugin = home / skill_inventory.PLUGIN_CACHE / "fixture"
    write(plugin / ".claude-plugin" / "plugin.json", json.dumps({"name": "fixture"}))
    write(plugin / "skills" / "alpha" / "SKILL.md", "plugin")
    return plugin


def locate_arguments(root: Path, name: str = "alpha") -> list[str]:
    return ["locate", name, "--home", str(root / "home"), "--repo", str(root / "repo")]


def user_skill_folder(root: Path) -> tuple[list[str], Path]:
    write(root / "home" / ".claude" / "skills" / "alpha" / "SKILL.md", "x")
    return locate_arguments(root), root / "home" / ".claude" / "skills" / "alpha"


def user_skills_root(root: Path) -> tuple[list[str], Path]:
    write(root / "home" / ".claude" / "skills" / "alpha" / "SKILL.md", "x")
    return locate_arguments(root, "beta"), root / "home" / ".claude" / "skills"


def located_source_metadata(root: Path) -> tuple[list[str], Path]:
    source_skill(root / "repo")
    return locate_arguments(root), root / "repo" / "deploy-meta" / "alpha.json"


def plugin_cache_folder(root: Path) -> tuple[list[str], Path]:
    plugin_in_cache(root / "home")
    return locate_arguments(root), root / "home" / skill_inventory.PLUGIN_CACHE


def plugin_manifest(root: Path) -> tuple[list[str], Path]:
    plugin = plugin_in_cache(root / "home")
    return locate_arguments(root), plugin / ".claude-plugin" / "plugin.json"


def inventoried_metadata(root: Path) -> tuple[list[str], Path]:
    return ["inventory", str(source_skill(root))], root / "deploy-meta" / "alpha.json"


def runtime_prompt_samples(root: Path) -> tuple[list[str], Path]:
    folder = source_skill(root, PROMPT_BODY)
    write(root / skill_inventory.RUNTIME_PROMPT_SAMPLES / "alpha" / "reviewer.txt", "Review.\n")
    return ["scan", str(folder)], root / skill_inventory.RUNTIME_PROMPT_SAMPLES / "alpha"


def scripts_folder(root: Path) -> tuple[list[str], Path]:
    folder = source_skill(root, PROMPT_BODY)
    write(folder / "scripts" / "pipeline.py", 'print("RUN")\n')
    return ["scan", str(folder)], folder / "scripts"


def agents_folder(root: Path) -> tuple[list[str], Path]:
    folder = source_skill(
        root, "Start one fresh subagent of type `guarded` for each role.\n", {"agent_deps": ["guarded"]}
    )
    write(root / "agents" / "guarded.md", GUARDED_AGENT)
    return ["scan", str(folder)], root / "agents"


def declared_agent_definition(root: Path) -> tuple[list[str], Path]:
    folder = source_skill(root, "Start a general-purpose subagent for each role.\n", {"agent_deps": ["guarded"]})
    write(root / "agents" / "guarded.md", GUARDED_AGENT)
    return ["scan", str(folder)], root / "agents" / "guarded.md"


def located_main_file(root: Path) -> tuple[list[str], Path]:
    arguments, folder = user_skill_folder(root)
    return arguments, folder / "SKILL.md"


def listed_skill_folder(root: Path) -> tuple[list[str], Path]:
    _, folder = user_skill_folder(root)
    return locate_arguments(root, "beta"), folder


def cached_plugin_folder(root: Path) -> tuple[list[str], Path]:
    return locate_arguments(root), plugin_in_cache(root / "home")


def plugin_sibling_skill(root: Path) -> tuple[list[str], Path]:
    plugin = plugin_in_cache(root / "home")
    write(plugin / "skills" / "beta" / "SKILL.md", "plugin")
    return ["inventory", str(plugin / "skills" / "alpha")], plugin / "skills" / "beta"


def inventoried_doc(root: Path) -> tuple[list[str], Path]:
    folder = source_skill(root)
    return ["inventory", str(folder)], write(folder / "guide.md", "Guide.\n")


def core_script(root: Path) -> tuple[list[str], Path]:
    folder = source_skill(root, PROMPT_BODY)
    write(folder / "scripts" / "pipeline.py", 'print("RUN")\n')
    return ["scan", str(folder)], write(root / "skills" / "ejryan89-skill-core" / "scripts" / "core.py", 'print("X")\n')


def prompt_skill_main_file(root: Path) -> tuple[list[str], Path]:
    folder = source_skill(root)
    return ["scan", str(write(folder / "guide.md", PROMPT_BODY))], folder / "SKILL.md"


def sample_named_source(root: Path) -> tuple[list[str], Path]:
    folder = source_skill(root, PROMPT_BODY)
    write(root / skill_inventory.RUNTIME_PROMPT_SAMPLES / "alpha" / "reviewer.txt", "Read <source>/docs/guide.md.\n")
    return ["scan", str(folder)], write(root / "docs" / "guide.md", "Guide.\n")


def repository_git_entry(root: Path) -> tuple[list[str], Path]:
    folder = source_skill(root)
    return ["scan", str(folder)], folder.resolve().parent.parent / ".git"


def dependency_skill_folder(root: Path) -> tuple[list[str], Path]:
    folder = source_skill(root, metadata={"skill_deps": ["beta"]})
    write(root / "deploy-meta" / "beta.json", "{}")
    write(root / "skills" / "beta" / "SKILL.md", "---\ndescription: Help.\n---\nBody.\n")
    return ["tools", str(folder / "SKILL.md")], root / "skills" / "beta"


def inventoried_skill_folder(root: Path) -> tuple[list[str], Path]:
    folder = source_skill(root)
    return ["inventory", str(folder)], folder


def tools_skill_file(root: Path) -> tuple[list[str], Path]:
    folder = source_skill(root)
    return ["tools", str(folder / "SKILL.md")], folder / "SKILL.md"


def named_plugin_folder(root: Path) -> tuple[list[str], Path]:
    plugin = plugin_in_cache(root / "home")
    return ["locate", f"alpha {plugin.parent}", "--home", str(root / "home")], plugin.parent


def repository_code_script(root: Path) -> tuple[list[str], Path]:
    folder = root / "skill"
    write(folder / "scripts" / "start.py", 'RUNS_REPOSITORY_CODE = "starts configured servers"\n')
    command = 'python -B "${CLAUDE_SKILL_DIR}/scripts/start.py"'
    text = f'---\nallowed-tools: ["Bash(python -B *)"]\n---\n```bash\n{command}\n```\n'
    return ["tools", str(write(folder / "SKILL.md", text))], folder / "scripts" / "start.py"


@pytest.mark.parametrize(
    "fixture",
    [
        user_skill_folder,
        user_skills_root,
        located_source_metadata,
        plugin_cache_folder,
        plugin_manifest,
        inventoried_metadata,
        runtime_prompt_samples,
        scripts_folder,
        agents_folder,
        declared_agent_definition,
        repository_code_script,
        located_main_file,
        listed_skill_folder,
        cached_plugin_folder,
        plugin_sibling_skill,
        inventoried_doc,
        core_script,
        prompt_skill_main_file,
        sample_named_source,
        repository_git_entry,
        dependency_skill_folder,
        inventoried_skill_folder,
        tools_skill_file,
        named_plugin_folder,
    ],
)
def test_a_file_or_folder_whose_stat_fails_fails_the_command_rather_than_reading_as_absent(
    fixture: Callable[[Path], tuple[list[str], Path]], tmp_path: Path
) -> None:
    arguments, target = fixture(tmp_path)
    with denied_stat(target):
        code, lines, error = run(*arguments)
    assert (code, lines, error) == (1, [f"FAILED cannot read {target.as_posix()}: Permission denied"], "")


def test_an_outside_file_whose_stat_fails_is_unreadable_rather_than_missing(tmp_path: Path) -> None:
    folder = source_skill(tmp_path, "Read ../shared.md.\n")
    shared = write(tmp_path / "skills" / "shared.md", "Shared.\n")
    with denied_stat(shared):
        code, lines, error = run("inventory", str(folder))
    assert (code, error) == (1, "")
    assert [line for line in lines if line.startswith(("OUTSIDE_", "UNREADABLE "))] == [
        "UNREADABLE ../shared.md Permission denied"
    ]


def test_a_marketplace_whose_stat_fails_is_unreadable_rather_than_absent(tmp_path: Path) -> None:
    folder = source_skill(tmp_path)
    marketplace = write(tmp_path / ".claude-plugin" / "marketplace.json", '{"plugins": []}')
    with denied_stat(marketplace):
        code, lines, error = run("inventory", str(folder))
    assert (code, error) == (0, "")
    assert [line for line in lines if line.startswith("PLUGINS_")] == [
        f"PLUGINS_UNREADABLE {marketplace.as_posix()} cannot be read: Permission denied"
    ]


def test_a_dependency_s_metadata_whose_stat_fails_is_unreadable_rather_than_absent(tmp_path: Path) -> None:
    folder = source_skill(tmp_path, metadata={"skill_deps": ["beta"]})
    metadata = tmp_path / "deploy-meta" / "beta.json"
    with denied_stat(metadata):
        code, lines, error = run("inventory", str(folder))
    assert (code, error) == (0, "")
    assert [line for line in lines if line.startswith("DECLARED")] == [
        f"DECLARED_UNREADABLE {metadata.as_posix()}",
        "DECLARED skill beta",
    ]


def trigger_scenarios_folder(root: Path) -> tuple[list[str], Path]:
    folder = source_skill(root)
    scenarios = root / skill_inventory.TRIGGER_SCENARIOS / "alpha"
    write(scenarios / "description" / "scenario.json", '{"mode": "trigger", "requests": ["a"], "near_misses": []}')
    return ["tools", str(folder / "SKILL.md")], scenarios


def stray_among_trigger_scenarios(root: Path) -> tuple[list[str], Path]:
    arguments, scenarios = trigger_scenarios_folder(root)
    return arguments, scenarios / "notes.txt"


def stray_in_plugin_cache(root: Path) -> tuple[list[str], Path]:
    plugin_in_cache(root / "home")
    return locate_arguments(root), root / "home" / skill_inventory.PLUGIN_CACHE / "notes.txt"


def stray_in_skills_root(root: Path) -> tuple[list[str], Path]:
    _, folder = user_skill_folder(root)
    return locate_arguments(root, "beta"), folder.parent / "notes.txt"


def stray_beside_a_plugin_skill(root: Path) -> tuple[list[str], Path]:
    plugin = plugin_in_cache(root / "home")
    return ["inventory", str(plugin / "skills" / "alpha")], plugin / "skills" / "notes.txt"


def stray_named_as_a_sibling_skill(root: Path) -> tuple[list[str], Path]:
    folder = source_skill(root, "Run `${CLAUDE_SKILL_DIR}/../beta/scripts/run.py`.\n")
    return ["tools", str(folder / "SKILL.md")], root / "skills" / "beta"


@pytest.mark.parametrize(
    "fixture",
    [
        stray_in_plugin_cache,
        stray_in_skills_root,
        stray_beside_a_plugin_skill,
        stray_named_as_a_sibling_skill,
        stray_among_trigger_scenarios,
    ],
)
def test_a_file_among_the_folders_a_command_lists_is_passed_over_as_no_folder_never_refused(
    fixture: Callable[[Path], tuple[list[str], Path]], tmp_path: Path
) -> None:
    arguments, stray = fixture(tmp_path)
    without = run(*arguments)
    write(stray, "notes\n")
    assert run(*arguments) == without
    assert not any(line.startswith("FAILED") for line in without[1])


def test_plugin_roots_are_found_in_the_order_of_their_folder_names_without_regard_to_case(tmp_path: Path) -> None:
    # Casefolded, "ß" reads as "ss" and sorts before "st"; by code point, or lower-cased as Windows compares, after.
    for name in ("st", "ß"):
        write(tmp_path / name / ".claude-plugin" / "plugin.json", json.dumps({"name": "fixture"}))
    assert skill_inventory.plugin_roots(tmp_path) == [tmp_path / "ß", tmp_path / "st"]


def test_each_outside_reference_on_a_line_is_judged_after_a_missing_or_unreadable_one(tmp_path: Path) -> None:
    folder = source_skill(tmp_path, "See ../missing.md, ../denied.md, and ../shared.md.\n")
    denied = write(tmp_path / "skills" / "denied.md", "Denied.\n")
    write(tmp_path / "skills" / "shared.md", "12345678\n")  # 9 bytes, ceil(9 / 4) = 3 tokens
    with denied_stat(denied):
        code, lines, error = run("inventory", str(folder))
    assert (code, error) == (1, "")
    assert [line for line in lines if line.startswith(("OUTSIDE_", "UNREADABLE "))] == [
        "OUTSIDE_MISSING SKILL.md:4 ../missing.md",
        "OUTSIDE_READ SKILL.md:4 9 3 ../shared.md",
        "UNREADABLE ../denied.md Permission denied",
    ]


@contextmanager
def unlistable(folder: Path) -> Iterator[None]:
    """`folder` as one whose listing is refused, as one the user may not read is: os.scandir and os.listdir raise
    PermissionError naming it, which Path.iterdir raises too, while Path.glob matches nothing in it. Its stat, and
    every other folder, are read as they are."""

    def refusing(real: Callable[..., object]) -> Callable[..., object]:
        def answer(name: object = ".", *rest: object) -> object:
            if isinstance(name, (str, os.PathLike)) and Path(name) == folder:
                raise PermissionError(errno.EACCES, "Permission denied", str(name))
            return real(name, *rest)

        return answer

    with ExitStack() as stack:
        for name in ("scandir", "listdir"):
            stack.enter_context(mock.patch.object(os, name, side_effect=refusing(getattr(os, name))))
        yield


def trigger_scenario_folder(root: Path) -> tuple[list[str], Path]:
    arguments, scenarios = trigger_scenarios_folder(root)
    return arguments, scenarios / "description"


def invoked_skill_folder(root: Path) -> tuple[list[str], Path]:
    support = {"claude-code": "full", "codex": "full", "copilot-cli": "full"}
    folder = source_skill(root, "Then invoke `beta` for each one.\n", {"runtime_support": support})
    write(root / "skills" / "beta" / "SKILL.md", '---\ndescription: Help.\nallowed-tools: ["Agent"]\n---\nBody.\n')
    return ["tools", str(folder / "SKILL.md")], root / "skills" / "beta"


@pytest.mark.parametrize(
    "fixture",
    [trigger_scenarios_folder, trigger_scenario_folder, runtime_prompt_samples, agents_folder, invoked_skill_folder],
)
def test_a_folder_the_command_cannot_list_fails_it_rather_than_reading_as_empty(
    fixture: Callable[[Path], tuple[list[str], Path]], tmp_path: Path
) -> None:
    arguments, folder = fixture(tmp_path)
    code, lines, error = run(*arguments)
    assert (code, error) == (0, ""), lines
    with unlistable(folder):
        code, lines, error = run(*arguments)
    assert (code, lines, error) == (1, [f"FAILED cannot read {folder.as_posix()}: Permission denied"], "")


def test_folder_files_lists_each_file_below_the_skill_but_those_in_skipped_folders(tmp_path: Path) -> None:
    skill = tmp_path / "skill"
    for name in (
        "SKILL.md",
        "scripts/run.py",
        "references/deep/notes.md",
        ".git/config",
        "scripts/__pycache__/run.pyc",
        "node_modules/x.js",
    ):
        (skill / name).parent.mkdir(parents=True, exist_ok=True)
        (skill / name).write_text("", encoding="utf-8")
    (skill / "empty").mkdir()
    listed = [path.relative_to(skill).as_posix() for path in skill_inventory.folder_files(skill)]
    assert listed == ["references/deep/notes.md", "scripts/run.py", "SKILL.md"]


def listed_below(skill: Path, *names: str) -> list[str]:
    """The files `folder_files` lists in `skill` once each of `names` is written there, relative to it."""
    for name in names:
        write(skill / name, "")
    return [path.relative_to(skill).as_posix() for path in skill_inventory.folder_files(skill)]


SKILL_OWN_FILES = ("SKILL.md", "scripts/run.py", "references/deep/notes.md")
SKILL_OWN_LISTED = ["references/deep/notes.md", "scripts/run.py", "SKILL.md"]


def test_folder_files_passes_over_every_folder_of_version_control_dependencies_and_build_output(
    tmp_path: Path,
) -> None:
    # The inventory skipped only .git, __pycache__, and node_modules, so it sized a virtual environment, a test
    # runner's environments, another version control's store, and build output as the skill's own files.
    skipped = (
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        ".venv",
        "venv",
        ".tox",
        ".nox",
        "__pycache__",
        "bin",
        "obj",
        ".vs",
    )
    # A .git below the top makes its folder a nested checkout, which the test below covers, so it is planted on top.
    below = [f"scripts/{folder}/deep/inside.md" for folder in skipped if folder != ".git"]
    planted = [f"{folder}/inside.py" for folder in skipped] + below
    assert listed_below(tmp_path / "skill", *SKILL_OWN_FILES, *planted) == SKILL_OWN_LISTED


def test_folder_files_passes_over_a_skipped_folder_in_another_case(tmp_path: Path) -> None:
    # The skip set was compared by exact spelling, so Node_Modules and .GIT were entered on every file system.
    planted = ("Node_Modules/x.js", ".GIT/config", "scripts/__PYCACHE__/run.pyc", "BIN/tool.exe", ".Venv/lib/site.py")
    assert listed_below(tmp_path / "skill", *SKILL_OWN_FILES, *planted) == SKILL_OWN_LISTED


def test_folder_files_passes_over_a_nested_checkout_marked_by_a_git_folder_or_a_git_file(tmp_path: Path) -> None:
    # A clone holds a .git folder, and a worktree or submodule a .git file; either folder is another repository's.
    planted = ("vendor/clone/.git/HEAD", "vendor/clone/lib.py", "vendor/worktree/.git", "vendor/worktree/lib.md")
    assert listed_below(tmp_path / "skill", *SKILL_OWN_FILES, *planted) == SKILL_OWN_LISTED


def test_folder_files_reads_a_git_entry_in_another_case_as_a_checkout_only_where_its_folder_folds_case(
    tmp_path: Path,
) -> None:
    # On a folding file system git opens vendor/clone/.GIT as its .git folder, so the folder is a nested checkout; on a
    # case-sensitive one .GIT is another folder, which the skip set passes over by name, and lib.py is the skill's.
    skill = tmp_path / "skill"
    listed = listed_below(skill, *SKILL_OWN_FILES, "vendor/clone/.GIT/HEAD", "vendor/clone/lib.py")
    folds = (skill / "vendor" / "clone" / ".git").exists()
    expected = SKILL_OWN_LISTED if folds else [*SKILL_OWN_LISTED, "vendor/clone/lib.py"]
    assert listed == expected


def test_folder_files_sizes_nothing_through_a_link_to_a_folder_or_a_link_whose_folder_is_gone(tmp_path: Path) -> None:
    # A link to a folder may lead out of the skill or back into it, and one to nothing leads nowhere, so the walk enters
    # neither, as the walk before it did; link_folder makes a junction on Windows, so this runs on every platform.
    outside, gone = tmp_path / "outside", tmp_path / "gone"
    write(outside / "elsewhere.md", "")
    gone.mkdir()
    skill = tmp_path / "skill"
    for name in SKILL_OWN_FILES:
        write(skill / name, "")
    link_folder(outside, skill / "references" / "linked")
    link_folder(gone, skill / "scripts" / "dangling")
    gone.rmdir()
    listed = [path.relative_to(skill).as_posix() for path in skill_inventory.folder_files(skill)]
    assert listed == SKILL_OWN_LISTED


def test_folder_files_refuses_a_folder_below_the_skill_it_cannot_list(tmp_path: Path) -> None:
    # A glob matches nothing in a folder it cannot list, which would leave its files out of the measure.
    skill = tmp_path / "skill"
    (skill / "references").mkdir(parents=True)
    (skill / "references" / "notes.md").write_text("", encoding="utf-8")
    with unlistable(skill / "references"), pytest.raises(PermissionError) as raised:
        skill_inventory.folder_files(skill)
    assert raised.value.filename == str(skill / "references")


def test_folder_files_never_lists_a_skipped_folder_so_one_it_cannot_list_inside_it_is_passed_over(
    tmp_path: Path,
) -> None:
    skill = tmp_path / "skill"
    (skill / "node_modules" / "deep").mkdir(parents=True)
    (skill / "node_modules" / "deep" / "x.js").write_text("", encoding="utf-8")
    (skill / "SKILL.md").write_text("", encoding="utf-8")
    with unlistable(skill / "node_modules" / "deep"):
        listed = [path.relative_to(skill).as_posix() for path in skill_inventory.folder_files(skill)]
    assert listed == ["SKILL.md"]


def linking_skill(root: Path, body: str) -> Path:
    """A skill folder whose SKILL.md body is `body`, with a nested checkout at vendor/docs, marked by a .git file."""
    skill = root / "skill"
    write(skill / "SKILL.md", f"---\nname: skill\n---\n{body}")
    write(skill / "vendor" / "docs" / ".git", "gitdir: elsewhere\n")
    return skill


def test_folder_files_lists_a_markdown_file_the_skill_links_in_a_skipped_folder_or_a_nested_checkout(
    tmp_path: Path,
) -> None:
    # The walk passed over both folders, and outside_lines over every target inside the skill, so the runtime loaded
    # each linked file while the inventory, scan, and the model reading never saw it. Unlinked files there stay out.
    skill = linking_skill(
        tmp_path,
        "Read [g](vendor/docs/guide.md) and [b](bin/notes.md),\n"
        "then `${CLAUDE_SKILL_DIR}/.venv/env.md` and `../skill/node_modules/pkg/readme.md`.\n",
    )
    for name in ("vendor/docs/guide.md", "bin/notes.md", ".venv/env.md", "node_modules/pkg/readme.md"):
        write(skill / name, "Linked.\n")
    for name in ("vendor/docs/unlinked.md", "bin/other.md", "node_modules/pkg/index.js"):
        write(skill / name, "Unlinked.\n")
    listed = [path.relative_to(skill).as_posix() for path in skill_inventory.folder_files(skill)]
    assert listed == [".venv/env.md", "bin/notes.md", "node_modules/pkg/readme.md", "SKILL.md", "vendor/docs/guide.md"]
    scanned = [path.relative_to(skill).as_posix() for path in skill_inventory.scanned_files(skill)]
    assert scanned == ["SKILL.md", ".venv/env.md", "bin/notes.md", "node_modules/pkg/readme.md", "vendor/docs/guide.md"]


def test_folder_files_lists_a_file_linked_only_from_a_linked_file_the_walk_passed_over(tmp_path: Path) -> None:
    # The runtime follows the guide's own link, so the file it names is loaded too, wherever it lies.
    skill = linking_skill(tmp_path, "Read `vendor/docs/guide.md`.\n")
    write(skill / "vendor" / "docs" / "guide.md", "Then read `more.md` and `../../bin/last.md`.\n")
    write(skill / "vendor" / "docs" / "more.md", "More.\n")
    write(skill / "bin" / "last.md", "Last.\n")
    listed = [path.relative_to(skill).as_posix() for path in skill_inventory.folder_files(skill)]
    assert listed == ["bin/last.md", "SKILL.md", "vendor/docs/guide.md", "vendor/docs/more.md"]


def test_inventory_sizes_a_linked_file_the_walk_passed_over_and_stops_on_one_that_is_not_utf8(tmp_path: Path) -> None:
    # The issue's reproduction printed only FILE main and TOTAL outside 0 0 0, exit 0: neither link was counted, and a
    # linked file that is not UTF-8 text did not stop the audit, as a Markdown file the skill loads does elsewhere.
    skill = linking_skill(tmp_path, "Read [g](vendor/docs/guide.md) and [b](bin/notes.md).\n")
    write(skill / "vendor" / "docs" / "guide.md", "12345678\n")  # 9 bytes, ceil(9 / 4) = 3 tokens
    notes = write(skill / "bin" / "notes.md", "abcd\n")  # 5 bytes, 2 tokens
    code, lines, error = run("inventory", str(skill))
    assert (code, error) == (0, "")
    assert [line for line in lines if line.startswith(("FILE doc", "TOTAL doc"))] == [
        "FILE doc 5 2 bin/notes.md",
        "FILE doc 9 3 vendor/docs/guide.md",
        "TOTAL doc 2 14 5",
    ]
    write(notes, "caf\xe9\n".encode("cp1252"))
    code, lines, error = run("inventory", str(skill))
    assert (code, error) == (1, "")
    assert "UNREADABLE bin/notes.md not UTF-8 text" in lines


def test_a_link_that_leaves_the_skill_after_its_first_part_is_an_outside_read(tmp_path: Path) -> None:
    # Only a path that starts with ../ was read as leaving the folder, so one that leaves through a later .. or a link
    # to a folder outside was neither an outside read nor a file of the skill: the read it costs had no line at all.
    folder = source_skill(
        tmp_path, "Read `references/../../shared.md` and `linked/elsewhere.md`.\nThen `linked/missing.md`.\n"
    )
    write(tmp_path / "skills" / "shared.md", "12345678\n")  # 9 bytes, ceil(9 / 4) = 3 tokens
    write(tmp_path / "outside" / "elsewhere.md", "abcd\n")  # 5 bytes, 2 tokens
    link_folder(tmp_path / "outside", folder / "linked")
    code, lines, error = run("inventory", str(folder))
    assert (code, error) == (0, "")
    assert [line for line in lines if line.startswith(("OUTSIDE_", "TOTAL outside"))] == [
        "OUTSIDE_READ SKILL.md:4 9 3 references/../../shared.md",
        "OUTSIDE_READ SKILL.md:4 5 2 linked/elsewhere.md",
        "OUTSIDE_MISSING SKILL.md:5 linked/missing.md",
        "TOTAL outside 2 14 5",
    ]


def test_a_link_that_leaves_the_skill_after_a_leading_dot_slash_is_read(tmp_path: Path) -> None:
    # Neither pattern read ./../ as leaving the folder, so such a path got no line: neither an outside read, a missing
    # one, nor a file of the skill when it led back into a skipped folder.
    skill = tmp_path / "skill"
    write(
        skill / "SKILL.md",
        "---\nname: skill\n---\n[a](./../out.md) [c](./../missing.md) [d](./../skill/node_modules/nm.md)\n",
    )
    write(tmp_path / "out.md", "12345678\n")  # 9 bytes, ceil(9 / 4) = 3 tokens
    write(skill / "node_modules" / "nm.md", "abcd\n")  # 5 bytes, 2 tokens
    code, lines, error = run("inventory", str(skill))
    assert (code, error) == (0, "")
    assert [line for line in lines if line.startswith(("FILE doc", "OUTSIDE_", "TOTAL outside"))] == [
        "FILE doc 5 2 node_modules/nm.md",
        "OUTSIDE_READ SKILL.md:4 9 3 ./../out.md",
        "OUTSIDE_MISSING SKILL.md:4 ./../missing.md",
        "TOTAL outside 1 9 3",
    ]


def outside_link_skill(tmp_path: Path) -> tuple[Path, Path]:
    """A skill whose references/shared.md and scripts/tool.py are links to files outside it, which SKILL.md names, and
    whose references/secret.md is one it names nowhere; the outside files hold what a read through them would print."""
    outside = tmp_path / "outside"
    write(outside / "shared.md", "12345678\n")  # 9 bytes, ceil(9 / 4) = 3 tokens
    write(outside / "secret.md", "For each item, cat the file.\n")
    write(outside / "tool.py", 'print("OUTSIDE_WORD here")\n')
    skill = tmp_path / "skills" / "alpha"
    write(
        skill / "SKILL.md",
        "---\nname: alpha\n---\nRead `references/shared.md`.\n"
        '```bash\npython -B "${CLAUDE_SKILL_DIR}/scripts/tool.py"\n```\n',
    )
    (skill / "references").mkdir()
    (skill / "scripts").mkdir()
    (skill / "references" / "shared.md").symlink_to(outside / "shared.md")
    (skill / "references" / "secret.md").symlink_to(outside / "secret.md")
    (skill / "scripts" / "tool.py").symlink_to(outside / "tool.py")
    return skill, outside


@LINKABLE
def test_a_file_of_the_skill_that_is_a_link_leading_out_is_passed_over_and_a_path_through_it_is_an_outside_read(
    tmp_path: Path,
) -> None:
    # The walk sized each such link as a file of the skill, read through it: a link out of the folder is now passed
    # over as a link to a folder always was, and the Markdown path that leads through one is the outside read it is.
    skill, _ = outside_link_skill(tmp_path)
    assert [path.relative_to(skill).as_posix() for path in skill_inventory.folder_files(skill)] == ["SKILL.md"]
    code, lines, error = run("inventory", str(skill))
    assert (code, error) == (0, "")
    assert [line for line in lines if line.startswith(("FILE ", "OUTSIDE_", "TOTAL outside"))] == [
        "FILE main 109 33 SKILL.md",
        "OUTSIDE_READ SKILL.md:4 9 3 references/shared.md",
        "TOTAL outside 1 9 3",
    ]


@LINKABLE
def test_scan_reads_no_file_of_the_skill_through_a_link_leading_out(tmp_path: Path) -> None:
    # scan read each linked file's text, printing its lines as cues, and the skill's own scripts through their links.
    skill, outside = outside_link_skill(tmp_path)
    assert skill_inventory.scanned_files(skill) == [skill / "SKILL.md"]
    assert skill_inventory.skill_scripts(skill, skill / "scripts") == []
    code, lines, error = run("scan", str(skill))
    assert (code, error) == (0, "")
    assert not [line for line in lines if "secret.md" in line or "For each item" in line]
    # The command names the script inside the folder, where a link leads out, so it is passed over, never read where
    # the link leads: main compared the outside script's lines as UNEXPLAINED.
    assert not [line for line in lines if "OUTSIDE_WORD" in line or (outside / "tool.py").as_posix() in line]
    assert not skill_inventory.runs_repository_code(skill / "scripts" / "tool.py", skill)


@LINKABLE
def test_a_skill_md_that_is_a_link_leading_out_of_its_folder_is_no_main_file(tmp_path: Path) -> None:
    write(tmp_path / "outside" / "SKILL.md", "---\nname: alpha\n---\nBody.\n")
    skill = tmp_path / "skills" / "alpha"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").symlink_to(tmp_path / "outside" / "SKILL.md")
    assert skill_inventory.main_files(skill) == []
    code, lines, _ = run("inventory", str(skill))
    assert (code, "NO_MAIN" in lines) == (0, True)
    assert run("scan", str(skill))[:2] == (1, [f"FAILED no SKILL.md in {skill.as_posix()}"])
    assert run("tools", str(skill / "SKILL.md"))[1][-1].startswith(
        f"FAILED {(skill / 'SKILL.md').as_posix()} cannot be examined: "
    )
    home = tmp_path / "home"
    write(home / ".claude" / "skills" / "alpha" / "README.md", "")
    (home / ".claude" / "skills" / "alpha" / "SKILL.md").symlink_to(tmp_path / "outside" / "SKILL.md")
    code, lines, _ = run("locate", "alpha", "--home", str(home), "--repo", str(tmp_path / "skills"))
    assert (code, lines[1], lines[-1].startswith("STOP skill 'alpha' not found")) == (1, "NOT_FOUND alpha", True)


def test_a_scripts_folder_that_is_a_link_leading_out_is_passed_over(tmp_path: Path) -> None:
    # link_folder makes a junction on Windows, so this runs on every platform. main read the script a command runs
    # through the link, and listed and read every script beside it there.
    write(tmp_path / "outside" / "tool.py", 'print("OUTSIDE_WORD here")\n')
    write(tmp_path / "outside" / "other.py", 'print("BESIDE_WORD here")\n')
    skill = tmp_path / "skills" / "alpha"
    write(skill / "SKILL.md", '---\nname: alpha\n---\n```bash\npython -B "${CLAUDE_SKILL_DIR}/scripts/tool.py"\n```\n')
    link_folder(tmp_path / "outside", skill / "scripts")
    assert skill_inventory.skill_scripts(skill, skill / "scripts") == []
    with mock.patch.object(skill_inventory, "outside_bytes", side_effect=AssertionError("read outside")):
        assert skill_inventory.status_lines(skill) == []
        assert skill_inventory.command_scripts(skill, None, skill_inventory.skill_markdown(skill)) == ([], [], [])


def test_a_helper_or_data_file_over_the_readers_bound_is_sized_unread(tmp_path: Path) -> None:
    # It is measured rather than loaded, so its size comes from its status through the reader, and it counts no text.
    skill = tmp_path / "skill"
    write(skill / "SKILL.md", "---\nname: skill\n---\nBody.\n")
    write(skill / "data.bin", b"0" * 41)
    write(skill / "scripts" / "big.py", 'MODEL = "haiku"\n' + "#" * 41 + "\n")
    with mock.patch.object(dotnet_solution, "READ_LIMIT_BYTES", 40):
        code, lines, error = run("inventory", str(skill))
        tools_code, tools_lines, _ = run("tools", str(skill / "SKILL.md"))
    assert (code, error, tools_code) == (0, "", 0)
    assert [line for line in lines if line.startswith(("FILE data", "FILE helper"))] == [
        "FILE data 41 0 data.bin",
        "FILE helper 58 0 scripts/big.py",
    ]
    assert not [line for line in tools_lines if line.startswith("PINNED_SUBAGENT")]


LINK_REASON = "a link, which a reader of an examined source does not follow"
KIND_REASON = "not a file"


def examined_source(tmp_path: Path) -> Path:
    """A source tree holding the skill `example`, with its metadata, as the readers of an examined source see one."""
    root = tmp_path / "source"
    write(root / "deploy-meta" / "example.json", "{}")
    write(root / "skills" / "example" / "SKILL.md", "---\nname: example\n---\nBody.\n")
    return root


@LINKABLE
def test_a_plugin_manifest_that_is_a_link_or_at_a_linked_folder_names_no_plugin(tmp_path: Path) -> None:
    # The examined repository's authors choose what a link reaches, so its manifest is never read through one.
    outside = write(tmp_path / "outside" / "plugin.json", json.dumps({"name": "secret"}))
    linked_file = tmp_path / "file"
    (linked_file / ".claude-plugin").mkdir(parents=True)
    (linked_file / ".claude-plugin" / "plugin.json").symlink_to(outside)
    linked_folder = tmp_path / "folder"
    linked_folder.mkdir()
    (linked_folder / ".claude-plugin").symlink_to(outside.parent, target_is_directory=True)
    assert skill_inventory.manifest_name(linked_file) is None
    assert skill_inventory.manifest_name(linked_folder) is None


@pytest.mark.skipif(sys.platform == "win32", reason="a named pipe is a POSIX file")
def test_a_plugin_manifest_that_is_a_pipe_names_no_plugin_and_is_never_opened(tmp_path: Path) -> None:
    # Opening a pipe waits for a writer, so the audit would hang on a manifest the authors made one.
    (tmp_path / ".claude-plugin").mkdir()
    os.mkfifo(tmp_path / ".claude-plugin" / "plugin.json")  # type: ignore[attr-defined, unused-ignore]  # POSIX only: Windows has no os.mkfifo
    assert skill_inventory.manifest_name(tmp_path) is None


def test_a_plugin_manifest_over_the_readers_bound_names_no_plugin(tmp_path: Path) -> None:
    write(tmp_path / ".claude-plugin" / "plugin.json", json.dumps({"name": "example", "pad": "x" * 40}))
    with mock.patch.object(dotnet_solution, "READ_LIMIT_BYTES", 40):
        assert skill_inventory.manifest_name(tmp_path) is None
    assert skill_inventory.manifest_name(tmp_path) == "example"


@LINKABLE
def test_a_trigger_scenario_that_is_a_link_is_unreadable_naming_the_link(tmp_path: Path) -> None:
    root = examined_source(tmp_path)
    outside = write(tmp_path / "outside.json", json.dumps({"mode": "trigger", "requests": [], "near_misses": []}))
    spec = root / skill_inventory.TRIGGER_SCENARIOS / "example" / "description" / "scenario.json"
    spec.parent.mkdir(parents=True)
    spec.symlink_to(outside)
    assert skill_inventory.trigger_scenario_lines(root / "skills" / "example", "model") == [
        f"TRIGGER_SCENARIO_UNREADABLE {spec.as_posix()} {LINK_REASON}"
    ]


@pytest.mark.skipif(sys.platform == "win32", reason="a named pipe is a POSIX file")
def test_a_trigger_scenario_that_is_a_pipe_is_unreadable_and_never_opened(tmp_path: Path) -> None:
    root = examined_source(tmp_path)
    spec = root / skill_inventory.TRIGGER_SCENARIOS / "example" / "description" / "scenario.json"
    spec.parent.mkdir(parents=True)
    os.mkfifo(spec)  # type: ignore[attr-defined, unused-ignore]  # POSIX only: Windows has no os.mkfifo
    assert skill_inventory.trigger_scenario_lines(root / "skills" / "example", "model") == [
        f"TRIGGER_SCENARIO_UNREADABLE {spec.as_posix()} {KIND_REASON}"
    ]


def test_a_trigger_scenario_over_the_readers_bound_is_unreadable_with_the_readers_reason(tmp_path: Path) -> None:
    root = examined_source(tmp_path)
    spec = root / skill_inventory.TRIGGER_SCENARIOS / "example" / "description" / "scenario.json"
    write(spec, json.dumps({"mode": "trigger", "requests": ["x" * 40], "near_misses": []}))
    reason = "the file is larger than the reader's bound of 40 bytes, so it is not read"
    with mock.patch.object(dotnet_solution, "READ_LIMIT_BYTES", 40):
        assert skill_inventory.trigger_scenario_lines(root / "skills" / "example", "model") == [
            f"TRIGGER_SCENARIO_UNREADABLE {spec.as_posix()} {reason}"
        ]


def test_an_outside_read_over_the_readers_bound_is_unreadable_with_the_readers_reason(tmp_path: Path) -> None:
    # A Markdown file the skill names outside its folder is read within the same bound as one inside it.
    root = examined_source(tmp_path)
    skill = root / "skills" / "example"
    write(skill / "SKILL.md", "---\nname: example\n---\nRead `../shared.md`.\n")
    write(root / "skills" / "shared.md", "x" * 51)
    reason = "the file is larger than the reader's bound of 50 bytes, so it is not read"
    with mock.patch.object(dotnet_solution, "READ_LIMIT_BYTES", 50):
        code, lines, error = run("inventory", str(skill))
    assert (code, error) == (1, "")
    assert [line for line in lines if line.startswith(("OUTSIDE", "UNREADABLE", "TOTAL outside"))] == [
        "TOTAL outside 0 0 0",
        f"UNREADABLE ../shared.md {reason}",
    ]


def test_a_doc_over_the_readers_bound_fails_with_the_readers_reason(tmp_path: Path) -> None:
    # A Markdown file the skill loads is read whole or not at all, and the reader's own reason names why.
    skill = tmp_path / "skill"
    write(skill / "SKILL.md", "---\nname: skill\n---\nBody.\n")
    doc = write(skill / "references" / "big.md", "x" * 41)
    reason = "the file is larger than the reader's bound of 40 bytes, so it is not read"
    with mock.patch.object(dotnet_solution, "READ_LIMIT_BYTES", 40):
        with pytest.raises(skill_inventory.InputError) as caught:
            skill_inventory.require_text(doc)
        assert str(caught.value) == f"cannot read {doc.as_posix()}: {reason}"
        assert run("inventory", str(skill))[:2] == (1, [f"FAILED cannot read {doc.as_posix()}: {reason}"])
        assert run("scan", str(skill))[:2] == (1, [f"FAILED cannot read {doc.as_posix()}: {reason}"])


def test_own_needs_names_a_path_the_reader_refuses_once(tmp_path: Path) -> None:
    skill = tmp_path / "skills" / "alpha"
    main = write(skill / "SKILL.md", "---\nname: alpha\n---\nBody.\n")
    refused = tree_reader.TreeRefused(main, "a reason")
    with (
        mock.patch.object(tree_reader.TreeReader, "contents", side_effect=refused),
        pytest.raises(skill_inventory.InputError) as caught,
    ):
        skill_inventory.own_needs(skill)
    assert str(caught.value) == f"{main.as_posix()} cannot be examined: a reason"


def test_a_path_the_user_names_through_a_dot_dot_is_resolved_before_the_reader_reads_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The reader judges a path below its tree as written, so each of these failed with a `..` in the folder's name.
    repo = tmp_path / "repo"
    write(repo / "deploy-meta" / "alpha.json", "{}")
    skill = write(repo / "skills" / "alpha" / "SKILL.md", "---\nname: alpha\n---\nBody.\n").parent
    write(repo / "skills" / "beta" / "SKILL.md", "---\nname: beta\n---\nBody.\n")
    plugin = tmp_path / "out" / "demo"
    write(plugin / skill_menu.PLUGIN_MANIFEST, json.dumps({"name": "demo"}))
    write(plugin / "skills" / "gamma" / "SKILL.md", "---\nname: gamma\n---\nBody.\n")
    (tmp_path / "home").mkdir()
    monkeypatch.chdir(repo / "skills" / "beta")
    for arguments in (
        ("inventory", "../alpha"),
        ("inventory", str(repo / "skills" / "beta" / ".." / "alpha")),
        ("tools", "../alpha/SKILL.md"),
        ("scan", "../alpha"),
    ):
        code, lines, _ = run(*arguments)
        assert (code, [line for line in lines if line.startswith("FAILED")]) == (0, []), arguments
    home = str(tmp_path / "home")
    code, lines, _ = run("locate", "alpha", "--repo", "../..", "--home", home)
    assert (code, lines[1:]) == (
        0,
        [f"SKILL_FILE {(skill / 'SKILL.md').as_posix()}", f"SKILL_DIR {skill.as_posix()}", "SCOPE source"],
    )
    code, lines, _ = run("locate", "demo:gamma ../../../out", "--repo", str(repo), "--home", home)
    assert (code, lines[-1]) == (0, f"PLUGIN demo {plugin.as_posix()}")
    # Only the part up to the last `..` is resolved: a skill folder that is a link is read under the name given.
    real = write(tmp_path / "real" / "delta" / "SKILL.md", "---\nname: delta\n---\nBody.\n").parent
    link_folder(real, repo / "skills" / "delta")
    code, lines, _ = run("inventory", "../delta")
    assert (code, [line for line in lines if line.startswith(("FILE", "FAILED"))]) == (0, ["FILE main 26 7 SKILL.md"])


def test_a_path_whose_dot_dot_follows_a_link_is_the_one_the_system_opens(tmp_path: Path) -> None:
    # Linux and macOS follow `links` before the `..`, so they open the repository beside where it leads; Windows takes
    # the `..` by name, so it opens the one beside `links`.
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "deep").mkdir(parents=True)
    link_folder(elsewhere / "deep", tmp_path / "links")
    for folder in (tmp_path, elsewhere):
        write(folder / "repo" / ".claude" / "skills" / "alpha" / "SKILL.md", "---\nname: alpha\n---\nBody.\n")
    (tmp_path / "home").mkdir()
    opened = (tmp_path if sys.platform == "win32" else elsewhere) / "repo"
    spelled = str(tmp_path / "links" / ".." / "repo")
    code, lines, _ = run("locate", "alpha", "--repo", spelled, "--home", str(tmp_path / "home"))
    skill = opened.resolve() / ".claude" / "skills" / "alpha"
    assert (code, lines[:3]) == (
        0,
        [
            f"REPO {opened.resolve().as_posix()}",
            f"SKILL_FILE {(skill / 'SKILL.md').as_posix()}",
            f"SKILL_DIR {skill.as_posix()}",
        ],
    )


@LINKABLE
def test_a_name_after_the_last_dot_dot_is_judged_by_the_reader_as_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Resolving the whole path followed a SKILL.md that is a link out of its folder, reading the file it leads to.
    outside = write(tmp_path / "outside" / "gamma-SKILL.md", "---\nname: gamma\n---\nBody.\n")
    gamma = tmp_path / "skills" / "gamma"
    gamma.mkdir(parents=True)
    (gamma / "SKILL.md").symlink_to(outside)
    (tmp_path / "skills" / "beta").mkdir()
    monkeypatch.chdir(tmp_path / "skills" / "beta")
    code, lines, _ = run("tools", "../gamma/SKILL.md")
    assert code == 1
    assert lines[-1].startswith(f"FAILED {(gamma.resolve() / 'SKILL.md').as_posix()} cannot be examined: ")


def test_scan_fails_on_a_script_of_the_skill_over_the_readers_bound(tmp_path: Path) -> None:
    skill = tmp_path / "skill"
    write(skill / "SKILL.md", "---\nname: skill\n---\nBody.\n")
    script = write(skill / "scripts" / "big.py", 'print("DONE")\n' + "#" * 41 + "\n")
    reason = "the file is larger than the reader's bound of 40 bytes, so it is not read"
    with mock.patch.object(dotnet_solution, "READ_LIMIT_BYTES", 40):
        code, lines, _ = run("scan", str(skill))
    assert (code, lines[-1]) == (1, f"FAILED cannot read {script.resolve().as_posix()}: {reason}")


@LINKABLE
def test_a_script_a_link_leads_out_of_is_passed_over_in_a_skill_reached_through_a_linked_folder(tmp_path: Path) -> None:
    # The skill is audited through a link to its folder, and its command names the script from the repository root,
    # which is the resolved checkout: only the folder as it opens holds that spelling, so passed_over judges it there.
    write(tmp_path / "outside" / "tool.py", 'print("OUTSIDE_WORD here")\n')
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    real = write(
        repo / "skills" / "alpha" / "SKILL.md",
        "---\nname: alpha\n---\n```bash\n"
        "python -B skills/alpha/scripts/tool.py\n"
        'python -B "${CLAUDE_SKILL_DIR}/scripts/tool.py"\n```\n',
    ).parent
    (real / "scripts").mkdir()
    (real / "scripts" / "tool.py").symlink_to(tmp_path / "outside" / "tool.py")
    linked = tmp_path / "linked"
    link_folder(real, linked)
    script = repo.resolve() / "skills" / "alpha" / "scripts" / "tool.py"
    assert skill_inventory.passed_over(linked, script)
    with mock.patch.object(skill_inventory, "outside_bytes", side_effect=AssertionError("read outside")):
        code, lines, error = run("scan", str(linked))
    assert (code, error) == (0, "")
    assert not [line for line in lines if "OUTSIDE_WORD" in line or "tool.py" in line.split(" ")[1:2]]


def test_a_refusal_of_the_reader_fails_naming_the_path_and_why(tmp_path: Path) -> None:
    # A path the reader does not touch ends the command as the .NET skills name one, never as a stat's failure.
    skill = tmp_path / "skill"
    write(skill / "SKILL.md", "---\nname: skill\n---\nBody.\n")
    refused = tree_reader.TreeRefused(skill / "SKILL.md", "a reason")
    with mock.patch.object(tree_reader.TreeReader, "contents", side_effect=refused):
        assert run("inventory", str(skill))[:2] == (
            1,
            [f"FAILED {(skill / 'SKILL.md').as_posix()} cannot be examined: a reason"],
        )
        assert run("tools", str(skill / "SKILL.md"))[:2] == (
            1,
            [f"FAILED {(skill / 'SKILL.md').as_posix()} cannot be examined: a reason"],
        )


def test_inventory_reads_each_link_spelling_commonmark_allows(tmp_path: Path) -> None:
    # Both reference patterns read only [\w./-] paths, so a percent-encoded or backslash link was read by its tail and
    # resolved to a file that was not there, and a <...> link with spaces or an absolute one was not read at all: none
    # got a line, and a file the skill loads was left out of the measure with nothing said.
    skill = tmp_path / "skill"
    outside = write(tmp_path / "abs" / "x.md", "12345678\n")  # 9 bytes, ceil(9 / 4) = 3 tokens
    write(tmp_path / "my out.md", "12345678\n")
    absolute = outside.as_posix()
    write(
        skill / "SKILL.md",
        "---\nname: skill\n---\n"
        f"[a](bin/my%20notes.md) [b](<bin/my spaced.md>) [c](bin\\win.md) [d]({absolute})\n"
        f"[e](../my%20out.md) [f](<{tmp_path.as_posix()}/abs/gone.md>)\n",
    )
    for name in ("bin/my notes.md", "bin/my spaced.md"):
        write(skill / name, "abcd\n")  # 5 bytes, 2 tokens
    # A Windows path reads the backslash as a separator, into the skipped bin folder; elsewhere it is part of the name.
    win = write(skill / Path("bin\\win.md"), "abcd\n")
    code, lines, error = run("inventory", str(skill))
    assert (code, error) == (0, "")
    assert [line for line in lines if line.startswith(("FILE doc", "OUTSIDE_", "TOTAL outside"))] == [
        "FILE doc 5 2 bin/my notes.md",
        "FILE doc 5 2 bin/my spaced.md",
        f"FILE doc 5 2 {win.relative_to(skill).as_posix()}",
        f"OUTSIDE_READ SKILL.md:4 9 3 {absolute}",
        "OUTSIDE_READ SKILL.md:5 9 3 ../my%20out.md",
        f"OUTSIDE_MISSING SKILL.md:5 <{tmp_path.as_posix()}/abs/gone.md>",
        "TOTAL outside 2 18 6",
    ]


def test_a_backslash_in_a_link_is_read_as_the_platform_reads_a_path(tmp_path: Path) -> None:
    # The pattern read only the tail after the backslash, win.md, which no platform reads the link as.
    links = skill_inventory.markdown_links(tmp_path, "SKILL.md", "doc", "Read [c](bin\\win.md).\n")
    assert links == [(1, "bin\\win.md", resolved_path(tmp_path / Path("bin\\win.md")))]


def test_a_link_destination_is_read_once_and_a_path_in_prose_still_counts(tmp_path: Path) -> None:
    # A link's text and a path in prose or code are still read; a URL's destination, and the tail of an encoded one,
    # are not read as a path of the skill.
    text = "[`a.md`](<b c.md>) `d.md` [e](https://example.com/x%20f.md) [g](h.md#step)\n"
    links = skill_inventory.markdown_links(tmp_path, "SKILL.md", "doc", text)
    assert [reference for _, reference, _ in links] == ["a.md", "<b c.md>", "d.md", "h.md#step"]


@pytest.mark.parametrize(
    ("text", "references"),
    [
        # Both prose patterns read only [\w./-] and let a match start after `%` or `\`, so each read a path's tail.
        ("Read bin/x%20y.md first.\n", ["bin/x%20y.md"]),
        ("`[a](bin/my%20notes.md)`\n", ["bin/my%20notes.md"]),
        ("Then read `..\\shared\\guide.md`.\n", ["..\\shared\\guide.md"]),
        ("Read sub\\d.md.\n", ["sub\\d.md"]),
        # Neither read an absolute path at all.
        ("And /opt/notes.md.\n", ["/opt/notes.md"]),
        ("And `C:\\notes\\a.md` or (C:/notes/b.md).\n", ["C:\\notes\\a.md", "C:/notes/b.md"]),
        # A path's head was read too: `x.md` out of `x.md.bak`.
        ("Keep x.md.bak and y.md-old.\n", []),
        # The tail of a URL, a glob, a placeholder, or a word is no absolute path.
        ("See https://example.com/a/b.md, <home>/c.md, `skills/*/SKILL.md`, and e/f.md.\n", ["e/f.md"]),
        ("**g.md**, ${CLAUDE_SKILL_DIR}/h.md, and ./../i.md.\n", ["g.md", "${CLAUDE_SKILL_DIR}/h.md", "./../i.md"]),
        # A path holding `+`, `@`, or `~` was read from after that character; it is read whole.
        ("Read refs/v+2/a.md.\n", ["refs/v+2/a.md"]),
        ("Read /home/you/a@b/x.md.\n", ["/home/you/a@b/x.md"]),
        ("Read `C:\\PROGRA~1\\notes\\a.md`.\n", ["C:\\PROGRA~1\\notes\\a.md"]),
        # A path after `,` or `:` was read by its tail; none is read.
        ("Read refs/a,b/x.md, C:z.md, and mailto:a@b.md.\n", []),
        ("Read x!y.md.\n", []),
        # A path's start was refused after listed characters, so it started after every other one: `&` too, whose
        # path is read whole, and `'`, `=`, `#`, `;`, and a glob's `*`, after which none is read.
        (
            "Read docs/R&D/plan.md, /opt/Q&A.md, and `C:\\Q&A\\x.md`.\n",
            ["docs/R&D/plan.md", "/opt/Q&A.md", "C:\\Q&A\\x.md"],
        ),
        ("Read notes/o'brien.md, refs/a=b/x.md, refs/a#b/x.md, and refs/a;b/x.md.\n", []),
        ("Read `.github/instructions/**/*.instructions.md` and docs/*-support.md.\n", []),
        # A quote or emphasis that opens a path still starts it.
        ("Read 'a.md', \"b.md\", *c.md*, and `d.md`.\n", ["a.md", "b.md", "c.md", "d.md"]),
        # An emphasis `_` started only the tail of a name that holds one, since `_` is a path character.
        ("Read _c.md_, `references/{lang}_guide.md`, `${PREFIX}_notes.md`, and --doc=_draft.md.\n", []),
        # A bare glob's `*` started a tail; an emphasis `*` starts a path only when it closes right after the `.md`.
        ("Read `*.instructions.md`, *-support.md, and *_test.md.\n", []),
        ("Read *a.md*, **g.md**, and *${CLAUDE_SKILL_DIR}/h.md*.\n", ["a.md", "g.md", "${CLAUDE_SKILL_DIR}/h.md"]),
    ],
)
def test_a_path_in_prose_or_code_is_read_whole_or_not_at_all(text: str, references: list[str], tmp_path: Path) -> None:
    assert [reference for _, reference, _ in skill_inventory.markdown_links(tmp_path, "SKILL.md", "doc", text)] == (
        references
    )


def test_a_path_holding_an_ampersand_named_by_skill_md_is_no_nested_reference(tmp_path: Path) -> None:
    # SKILL.md's `references/Q&A.md` was read as `A.md`, so a doc linking Q&A.md was flagged as reached only through it.
    texts = {
        "SKILL.md": ("main", "---\nname: demo\n---\nRead `references/Q&A.md` and [the guide](references/guide.md).\n"),
        "references/guide.md": ("doc", "See [the answers](Q&A.md).\n"),
        "references/Q&A.md": ("doc", "Answers.\n"),
    }
    assert skill_inventory.nested_flags(tmp_path, texts) == []


@pytest.mark.parametrize(
    ("text", "references"),
    [
        # Prose separates words with spaces, so a path holding one is read from after its last space.
        ("`/opt/my notes/a.md`\n", ["notes/a.md"]),
        ("`C:\\Program Files\\x\\a.md`\n", ["Files\\x\\a.md"]),
        # An absolute path that starts anywhere but at a listed start is not read.
        ("Run --doc=/abs/a.md, key:/abs/b.md, |/abs/c.md|, */abs/e.md, #/abs/f.md, and ;/abs/g.md.\n", []),
        # A path followed right away by `&` is not read, `a.md&b.md` is one path, and none starts after an entity.
        ("Read a.md&nbsp;, ?f=b.md&x=1, c.md&d.md, and &lt;e.md&gt;.\n", ["c.md&d.md"]),
        # Nor is a UNC path, a home or variable path, or a backslash after ${CLAUDE_SKILL_DIR}.
        ("Read \\\\server\\share\\a.md, ~/b.md, $HOME/c.md, ${VAR}/d.md, and ${CLAUDE_SKILL_DIR}\\..\\e.md.\n", []),
        # A Markdown backslash escape in prose stays in the name.
        ("Read a\\_b.md.\n", ["a\\_b.md"]),
    ],
)
def test_a_prose_path_is_read_within_its_stated_limits(text: str, references: list[str], tmp_path: Path) -> None:
    # The limits skill_inventory's docstring states, each pinned so a change to them is seen.
    assert [reference for _, reference, _ in skill_inventory.markdown_links(tmp_path, "SKILL.md", "doc", text)] == (
        references
    )


def test_a_prose_path_resolves_as_the_platform_reads_it(tmp_path: Path) -> None:
    # A backslash is a separator on Windows and part of the name elsewhere, as in a link; an absolute path is read
    # from the root it names; a percent sign is part of the name, as prose is not percent-encoded.
    skill = tmp_path / "skill"
    absolute = resolved_path(tmp_path / "abs" / "notes.md")
    text = f"Read `..\\shared\\guide.md`, bin/x%20y.md, and {absolute.as_posix()}.\n"
    assert skill_inventory.markdown_links(skill, "SKILL.md", "doc", text) == [
        (1, "..\\shared\\guide.md", resolved_path(skill / Path("..\\shared\\guide.md"))),
        (1, "bin/x%20y.md", resolved_path(skill / "bin" / "x%20y.md")),
        (1, absolute.as_posix(), absolute),
    ]


def test_inventory_reads_a_backslash_or_absolute_path_in_prose_as_an_outside_read(tmp_path: Path) -> None:
    # A backslash path was read by its tail beside the naming file, and an absolute one not at all, so neither read
    # from outside the folder got a line.
    skill = tmp_path / "skill"
    write(tmp_path / "shared" / "guide.md", "12345678\n")  # 9 bytes, ceil(9 / 4) = 3 tokens
    outside = write(tmp_path / "abs" / "x.md", "abcd\n")  # 5 bytes, 2 tokens
    gone = (tmp_path / "abs" / "gone.md").as_posix()
    write(
        skill / "SKILL.md",
        f"---\nname: skill\n---\nRead `..\\shared\\guide.md`.\nThen {outside.as_posix()} and `{gone}`.\n",
    )
    code, lines, error = run("inventory", str(skill))
    assert (code, error) == (0, "")
    backslash_separates = Path("a\\b").name == "b"  # the platform's own reading of a path
    expected = ["OUTSIDE_READ SKILL.md:4 9 3 ..\\shared\\guide.md"] if backslash_separates else []
    assert [line for line in lines if line.startswith(("OUTSIDE_", "TOTAL outside"))] == [
        *expected,
        f"OUTSIDE_READ SKILL.md:5 5 2 {outside.as_posix()}",
        f"OUTSIDE_MISSING SKILL.md:5 {gone}",
        f"TOTAL outside {len(expected) + 1} {9 * len(expected) + 5} {3 * len(expected) + 2}",
    ]


@pytest.mark.parametrize(
    ("link", "name"),
    [
        ("../guides/b.md", "guides/b.md"),
        ("my%20doc.md", "references/my doc.md"),
        ("<my doc.md>", "references/my doc.md"),
        ("{root}/guides/abs.md", "guides/abs.md"),
        ("sub\\d.md", "references/sub\\d.md"),
    ],
)
def test_nested_flags_reads_links_as_the_measure_does(link: str, name: str, tmp_path: Path) -> None:
    # nested_flags read through a second reader that took INSIDE_REFERENCE alone, so a link that starts with ../, or
    # one in any spelling that pattern does not read, was never flagged though the measure reads it.
    link = link.format(root=resolved_path(tmp_path).as_posix())
    texts = {
        "SKILL.md": ("main", "---\nname: demo\n---\nRead [a](references/a.md).\n"),
        "references/a.md": ("doc", f"See [b]({link}) and [c](c.md).\n"),
        name: ("doc", "Nested.\n"),
        "references/c.md": ("doc", "Nested too.\n"),
    }
    assert skill_inventory.nested_flags(tmp_path, texts) == [
        f"NESTED_REFERENCE references/a.md:1 {link}",
        "NESTED_REFERENCE references/a.md:1 c.md",
    ]


class MainFileCaseTests(TemporaryTestCase):
    """A skill's main file is SKILL.md as its folder's file system compares names, as the runtime that opens it finds
    it: in any case where the folder folds case, and exactly SKILL.md where it does not. It was SKILL.md in any case
    everywhere, so in a case-sensitive folder skill.md passed for the main file, and both spellings were returned."""

    def folder(self, name: str) -> Path:
        folder = self.root / "skills" / "alpha"
        write(folder / name, "---\nname: alpha\n---\nBody.\n")
        write(folder / "notes.md", "Notes.\n")
        return folder

    def test_skill_md_in_another_case_is_the_main_file_only_where_the_folder_folds_case(self) -> None:
        folder = self.folder("skill.md")
        folds = (folder / "SKILL.md").exists()  # the folder's own lookup, which asks its file system
        self.assertEqual([folder / "skill.md"] if folds else [], skill_inventory.main_files(folder))
        self.assertEqual("main" if folds else "doc", skill_inventory.category(Path("skill.md"), folder))
        self.assertEqual(folder if folds else None, skill_inventory.skill_folder(folder / "notes.md"))

    def test_scan_and_inventory_take_a_lowercase_skill_md_as_main_only_where_the_folder_folds_case(self) -> None:
        # scanned_files, inventory, and data_settings pass the skill folder to category, which asks it.
        folder = self.folder("skill.md")
        lowered = folder / "skill.md"
        if (folder / "SKILL.md").exists():  # the folder's own lookup, which asks its file system
            self.assertEqual([lowered, folder / "notes.md"], skill_inventory.scanned_files(folder))
            lines = skill_inventory.inventory(folder)
            self.assertIn("FILE main", next(line for line in lines if line.endswith(" skill.md")))
            self.assertNotIn("NO_MAIN", lines)
        else:
            with self.assertRaisesRegex(skill_inventory.InputError, f"^no SKILL.md in {folder.as_posix()}$"):
                skill_inventory.scanned_files(folder)
            lines = skill_inventory.inventory(folder)
            self.assertIn("FILE doc", next(line for line in lines if line.endswith(" skill.md")))
            self.assertIn("NO_MAIN", lines)

    def test_exactly_skill_md_is_the_main_file_either_way(self) -> None:
        folder = self.folder("SKILL.md")
        self.assertEqual([folder / "SKILL.md"], skill_inventory.main_files(folder))
        self.assertEqual("main", skill_inventory.category(Path("SKILL.md"), folder))
        self.assertEqual(folder, skill_inventory.skill_folder(folder / "notes.md"))

    def test_a_skill_with_a_lowercase_skill_md_is_located_only_where_its_folder_folds_case(self) -> None:
        home = self.root / "home"
        folder = home / ".claude" / "skills" / "alpha"
        skill = write(folder / "skill.md", "x")
        folds = (folder / "SKILL.md").exists()  # the folder's own lookup, which asks its file system
        code, lines, _ = run("locate", "alpha", "--home", str(home))
        expected = (0, f"SKILL_FILE {skill.as_posix()}") if folds else (1, "NOT_FOUND alpha")
        self.assertEqual(expected, (code, lines[1]))


@LINKABLE
def test_each_path_refusal_names_a_link_to_nothing_as_not_found_never_as_the_wrong_kind(tmp_path: Path) -> None:
    # Nothing can be read through a link to nothing, so each refusal reads it as the path not there.
    link, folder_link = tmp_path / "link.md", tmp_path / "folder link"
    link.symlink_to(tmp_path / "nowhere.md")
    folder_link.symlink_to(tmp_path / "nowhere", target_is_directory=True)
    home = tmp_path / "home"
    home.mkdir()
    cases = [
        (("scan", str(link)), f"FAILED file not found: {link.as_posix()}"),
        (("tools", str(link)), f"FAILED skill file not found: {link}"),
        (("inventory", str(folder_link)), f"FAILED skill directory not found: {folder_link}"),
        (
            ("locate", f"alpha {folder_link}", "--home", str(home)),
            f"FAILED plugin folder not found: {folder_link.as_posix()}",
        ),
    ]
    for arguments, line in cases:
        assert (1, [line]) == run(*arguments)[:2], arguments


def test_each_path_refusal_names_the_wrong_kind_never_as_not_found(tmp_path: Path) -> None:
    file, folder = tmp_path / "file.md", tmp_path / "folder"
    file.write_text("For each item.\n", encoding="utf-8")
    folder.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    cases = [
        (("inventory", str(file)), f"FAILED skill directory {file} is not a folder"),
        (("tools", str(folder)), f"FAILED skill file {folder} is not a file"),
        (("locate", f"alpha {file}", "--home", str(home)), f"FAILED plugin folder {file.as_posix()} is not a folder"),
    ]
    for arguments, line in cases:
        assert (1, [line]) == run(*arguments)[:2], arguments
    # Something other than a file or a folder, as a pipe, given to scan is named as no file, never as not found.
    real = Path.stat
    pipe = os.stat_result((0o010644, 0, 0, 1, 0, 0, 0, 0, 0, 0))

    def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        return pipe if path in (file, other) else real(path, follow_symlinks=follow_symlinks)

    other = tmp_path / "other.md"
    other.write_text("Other.\n", encoding="utf-8")
    with mock.patch.object(Path, "stat", autospec=True, side_effect=stat):
        assert (1, [f"FAILED not a file: {file.as_posix()}, {other.as_posix()}"]) == run("scan", str(file), str(other))[
            :2
        ]


def test_each_path_a_scan_refusal_lists_reads_as_one_path(tmp_path: Path) -> None:
    # A path holding ", " is quoted, so "a, b.md" never reads as two paths, "a" and "b.md".
    odd, plain = tmp_path / "a, b.md", tmp_path / "c.md"
    assert run("scan", str(odd), str(plain))[:2] == (
        1,
        [f'FAILED file not found: "{odd.as_posix()}", {plain.as_posix()}'],
    )
    odd.write_text("Odd.\n", encoding="utf-8")
    plain.write_text("Plain.\n", encoding="utf-8")
    real = Path.stat
    pipe = os.stat_result((0o010644, 0, 0, 1, 0, 0, 0, 0, 0, 0))

    def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        return pipe if path in (odd, plain) else real(path, follow_symlinks=follow_symlinks)

    with mock.patch.object(Path, "stat", autospec=True, side_effect=stat):
        assert run("scan", str(odd), str(plain))[:2] == (
            1,
            [f'FAILED not a file: "{odd.as_posix()}", {plain.as_posix()}'],
        )


# The characters str.splitlines breaks a line at and text_lines, as YAML 1.2 and CommonMark, does not.
TEXT_SEPARATORS = ("\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029")
SEPARATOR = pytest.mark.parametrize("separator", TEXT_SEPARATORS, ids=lambda separator: f"U+{ord(separator):04X}")


@SEPARATOR
def test_the_token_estimate_finds_a_fence_only_on_a_line_commonmark_breaks(separator: str) -> None:
    # 22 characters of prose and none of code: ceil(3 * 22 / 12) = 6. Broken at the separator, the ``` opened a fence.
    assert skill_inventory.estimate_tokens(f"intro{separator}```\nplain words\n", "doc") == 6


@SEPARATOR
def test_a_fenced_block_holds_the_lines_commonmark_breaks(separator: str) -> None:
    assert skill_inventory.normalized_blocks(f"```\na{separator}b\nc\n```\n") == [(1, (f"a{separator}b", "c"))]


@SEPARATOR
def test_a_body_is_counted_in_the_lines_commonmark_breaks(separator: str) -> None:
    text = "---\nname: demo\n---\n" + f"a{separator}b\n" * 500
    assert skill_inventory.structure_flags("main", text, "SKILL.md") == []
    assert skill_inventory.structure_flags("main", text + "c\n", "SKILL.md") == ["BODY_OVER_500_LINES 501"]


@SEPARATOR
def test_a_nested_reference_is_read_from_the_lines_yaml_and_commonmark_break(separator: str, tmp_path: Path) -> None:
    texts = {
        # The --- after the separator is text in the description, so the frontmatter, and the link in it, runs on.
        "SKILL.md": (
            "main",
            f"---\nname: demo\ndescription: d{separator}---\nnote: `references/a.md`\n---\nRead `references/b.md`.\n",
        ),
        "references/b.md": ("doc", f"Intro{separator}then `a.md`.\n"),
        "references/a.md": ("doc", "A.\n"),
    }
    assert skill_inventory.nested_flags(tmp_path, texts) == ["NESTED_REFERENCE references/b.md:1 a.md"]


@SEPARATOR
def test_an_outside_read_is_placed_on_the_line_commonmark_breaks(separator: str, tmp_path: Path) -> None:
    skill = tmp_path / "skills" / "alpha"
    write(tmp_path / "skills" / "shared.md", "12345678\n")
    texts = {"SKILL.md": ("main", f"---\nname: alpha\n---\nIntro{separator}read `../shared.md`.\n")}
    assert skill_inventory.outside_lines(skill, texts) == [
        "OUTSIDE_READ SKILL.md:4 9 3 ../shared.md",
        "TOTAL outside 1 9 3",
    ]


@SEPARATOR
def test_an_inlined_helper_is_compared_in_the_lines_its_interpreter_breaks(separator: str) -> None:
    texts = {
        "SKILL.md": ("main", "```bash\ntwo\nthree\nfour\n```\n"),
        "scripts/run.sh": ("helper", f"one{separator}two\nthree\nfour\n"),
    }
    assert skill_inventory.duplicate_flags(texts) == []
    texts["scripts/run.sh"] = ("helper", f"one{separator}\ntwo\nthree\nfour\n")
    assert skill_inventory.duplicate_flags(texts) == ["INLINED_HELPER SKILL.md:1 scripts/run.sh"]


@SEPARATOR
def test_a_scan_cue_is_placed_on_the_line_commonmark_breaks(separator: str, tmp_path: Path) -> None:
    notes = write(tmp_path / "notes.md", f"Intro{separator}For each item.\n")
    assert [line for line in skill_inventory.scan([notes]) if line.startswith("CUE ")] == [
        f"CUE {notes.as_posix()} 1 loop Intro{separator}For each item."
    ]


@SEPARATOR
def test_a_runtime_prompt_cue_is_placed_on_the_line_the_prompt_breaks(separator: str, tmp_path: Path) -> None:
    sample = write(tmp_path / "sample.txt", f"Intro{separator}You MUST read it.\n")
    assert [line for line in skill_inventory.measure_sample(tmp_path, sample) if line.startswith("CUE ")] == [
        f"CUE {sample.as_posix()} 1 emphasis Intro{separator}You MUST read it."
    ]


@SEPARATOR
def test_a_powershell_comment_runs_to_the_line_its_tokenizer_breaks(separator: str) -> None:
    assert skill_inventory.shell_facts(f"# note{separator}exit 4\n", ".ps1").codes == {0}
    assert skill_inventory.shell_facts("# note\nexit 4\n", ".ps1").codes == {0, 4}


@pytest.mark.parametrize("blank", ["\x1c", "\x1d", "\x1e", "\x1f", "\x0b", "\x0c", "\u00a0", "X"])
def test_a_powershell_line_is_a_comment_only_where_its_hash_follows_spaces_and_tabs(blank: str) -> None:
    # pwsh runs `exit 4` after a file, group, record, or unit separator, which str.lstrip skips; it reads the vertical
    # tab, the form feed, and U+00A0 as blanks, which this reader keeps as code, since keeping a comment costs only the
    # words it holds and dropping a line pwsh runs loses its exit.
    assert skill_inventory.shell_facts(f"{blank}#x; exit 4\n", ".ps1").codes == {0, 4}
    assert skill_inventory.shell_facts(" \t#x; exit 4\n", ".ps1").codes == {0}


def test_a_fence_line_is_a_comment_only_where_its_hash_follows_spaces_and_tabs() -> None:
    # Bash's blanks are a space and a tab, so a line whose `#` follows a vertical tab runs `git push` after `$'\v#x'`.
    body = ["```bash", "\x0b#x; git push", " \t# note", "X#x; git push", "```", "```powershell", "\x1c#x; git push"]
    body += ["\t# note", "```"]
    assert skill_inventory.fence_commands(body, 0) == [
        (2, "#x; git push"),
        (4, "X#x; git push"),
        (7, "#x; git push"),
    ]


def test_a_bash_comment_runs_to_the_line_feed_alone() -> None:
    assert skill_inventory.shell_facts("# note\rexit 4\n", ".sh").codes == {0}
    # Bash reads a CR as part of its line, so `exit` after it is one of echo's words: `printf 'echo DONE\rexit 4\n' |
    # bash` exits 0.
    assert skill_inventory.shell_facts("echo DONE\rexit 4\n", ".bash").codes == {0}


@SEPARATOR
def test_a_status_line_is_placed_on_the_line_commonmark_breaks(separator: str, tmp_path: Path) -> None:
    folder = tmp_path / "repo" / "skills" / "alpha"
    write(tmp_path / "repo" / ".git" / "HEAD", "ref: refs/heads/main\n")
    write(folder / "SKILL.md", f"---\nname: alpha\n---\nIntro{separator}It prints `GONE <path>` when it removed one.\n")
    write(folder / "scripts" / "tool.py", 'def main() -> int:\n    print("DONE")\n    return 0\n')
    assert [line for line in skill_inventory.status_lines(folder) if line.startswith("UNPRINTED ")] == [
        f"UNPRINTED {(folder / 'SKILL.md').as_posix()} 4 GONE"
    ]


@SEPARATOR
def test_a_skills_markdown_is_read_in_the_lines_commonmark_breaks(separator: str, tmp_path: Path) -> None:
    main = write(tmp_path / "SKILL.md", f"---\nname: alpha\n---\nIntro{separator}more\n")
    assert skill_inventory.skill_markdown(tmp_path) == [(main, ["---", "name: alpha", "---", f"Intro{separator}more"])]


def cued_lines(lines: list[str], cue: str) -> list[int]:
    return [int(line.split()[2]) for line in lines if line.startswith("CUE ") and line.split()[3] == cue]


def test_a_bash_fence_is_read_whole_with_each_command_on_the_line_it_starts(tmp_path: Path) -> None:
    skill = write(
        tmp_path / "SKILL.md",
        "```bash\n"
        "echo start \\\n"
        "  | grep x\n"  # 3: a continued command's pipe
        "cat <<EOF\n"  # 4
        "head is data\n"  # 5: a here-document's body runs nothing
        "EOF\n"
        "printf '%s\\n' \"a\n"
        'b" | sort | tail -n 1\n'  # 8: after a quoted string that spans lines
        'case "$(echo x | sed -n 1p)" in x) : ;; esac\n'  # 9: a case word's substitution runs
        "# cat in a comment\n"
        'echo "cat quoted"\n'
        "```\n",
    )
    assert cued_lines(skill_inventory.scan([skill]), "shell-file-command") == [3, 4, 8, 9]


def test_a_fence_whose_label_the_audit_does_not_know_is_cued_at_its_opening_line(tmp_path: Path) -> None:
    skill = write(
        tmp_path / "SKILL.md",
        "---\nname: x\n---\n"
        "```posh\ngit push\n```\n"  # 4
        "~~~shell-script\ngit push\n~~~\n"  # 7
        "```\ngit push\n```\n"  # 10: no label
        "- Step:\n\n  ```POSH title\n  git push\n  ```\n",  # 15: in a list item, its label the first word
    )
    lines = skill_inventory.scan([skill])
    assert [line for line in lines if " unknown-fence " in line] == [
        f"CUE {skill.as_posix()} 4 unknown-fence posh",
        f"CUE {skill.as_posix()} 7 unknown-fence shell-script",
        f"CUE {skill.as_posix()} 10 unknown-fence none",
        f"CUE {skill.as_posix()} 15 unknown-fence POSH",
    ]


@pytest.mark.parametrize("label", ["bash", "BASH", "console", "fish", "cmd", "pwsh", "python", "js", "yaml", "json"])
def test_a_fence_whose_label_the_audit_knows_is_not_cued(tmp_path: Path, label: str) -> None:
    skill = write(tmp_path / "SKILL.md", f"```{label}\nx\n```\n\n~~~{label}\nx\n~~~\n")
    assert cued_lines(skill_inventory.scan([skill]), "unknown-fence") == []


def test_a_text_fence_and_an_indented_code_block_are_no_unknown_fence(tmp_path: Path) -> None:
    # An indented block can carry no label, so it is never one the author could name.
    skill = write(tmp_path / "SKILL.md", "```text\nx\n```\n\n```md\nx\n```\n\nIntro.\n\n    git push\n")
    assert cued_lines(skill_inventory.scan([skill]), "unknown-fence") == []


# A line of an unknown fence may be a command, so it clears a finding that the skill shows no such command.
@pytest.mark.parametrize("label", ["posh", "", "shell-session"])
@pytest.mark.parametrize(
    "lines",
    [
        "python3 scripts/stamp.py",
        "$ python3 scripts/stamp.py",
        "user@host:~$ python3 scripts/stamp.py",
        "% python3 scripts/stamp.py",
        "(venv) $ python3 scripts/stamp.py\nstamped",
        "[root@host dir]# python3 scripts/stamp.py",
        "python3 \\\nscripts/stamp.py",
        "user@host:~$ python3 \\\n> scripts/stamp.py",
    ],
)
def test_a_grant_a_line_of_an_unknown_fence_matches_is_neither_idle_nor_unused(
    tmp_path: Path, label: str, lines: str
) -> None:
    allowed = ["Bash(python3 scripts/stamp.py)", "PowerShell(python3 scripts/stamp.py)"]
    assert grant_lines(tmp_path, allowed, f"```{label}\n{lines}\n```\n") == []


def test_an_unknown_fence_clears_only_the_grants_its_lines_match(tmp_path: Path) -> None:
    allowed = ["Bash(git status)", "PowerShell(git push)"]
    idle, unused = "IDLE_ALLOWED PowerShell(git push)", "UNUSED_ALLOWED PowerShell"
    assert grant_lines(tmp_path, allowed, "```\ngit status\n```\n") == [unused, idle]
    # A grant of every command is matched by any line but a comment, which no shell runs.
    assert grant_lines(tmp_path, ["Bash"], "```\ngit status\n```\n") == []
    assert grant_lines(tmp_path, ["Bash"], "```\n# Heading\n\n```\n") == ["UNUSED_ALLOWED Bash"]
    assert grant_lines(tmp_path, ["Bash", "WebFetch"], "```\ngit status\n```\n") == ["UNUSED_ALLOWED WebFetch"]


@pytest.mark.parametrize("label", ["", "diff", "output", "shell-session"])
@pytest.mark.parametrize("prompt", ["", "user@host:~$ "])
def test_a_grant_of_a_repository_code_script_an_unknown_fence_shows_is_reported(
    tmp_path: Path, label: str, prompt: str
) -> None:
    # The grant pre-approves repository code whether or not the line is a command, and the author picks the label.
    write(tmp_path / "scripts" / "start.py", 'RUNS_REPOSITORY_CODE = "starts configured servers"\n')
    command = 'python3 "${CLAUDE_SKILL_DIR}/scripts/start.py" go'
    body = f"```{label}\nother\n{prompt}{command}\n```\n"

    def reported(allowed: list[str]) -> list[str]:
        skill = write(tmp_path / "SKILL.md", f"---\nallowed-tools: {json.dumps(allowed)}\n---\n{body}")
        code, lines, error = run("tools", str(skill))
        assert code == 0, error
        judged = ("GRANTED_REPOSITORY_CODE", "REPOSITORY_CODE", "UNGRANTED", "EXPANDS", "USED", "MISSING", "IDLE")
        return [line for line in lines if line.startswith(judged)]

    pattern = 'python3 "${CLAUDE_SKILL_DIR}/scripts/start.py" *'
    assert reported([f"Bash({pattern})"]) == [f"GRANTED_REPOSITORY_CODE Bash 6 {command}"]
    assert reported(["Bash", "PowerShell"]) == [
        f"GRANTED_REPOSITORY_CODE {tool} 6 {command}" for tool in ("Bash", "PowerShell")
    ]
    # No grant covers it, so it prompts, and the line itself draws nothing.
    assert reported(["Bash(git status)"]) == ["IDLE_ALLOWED Bash(git status)"]
    assert reported([]) == []


def test_a_fence_in_the_frontmatter_gets_no_unknown_fence_cue(tmp_path: Path) -> None:
    frontmatter = "---\nname: x\ndescription: |\n  Runs:\n\n  ```\n  git push\n  ```\n---\n"
    skill = write(tmp_path / "SKILL.md", frontmatter + "```\ngit push\n```\n")
    assert cued_lines(skill_inventory.scan([skill]), "unknown-fence") == [10]


def test_a_script_file_holding_a_fence_line_gets_no_unknown_fence_cue(tmp_path: Path) -> None:
    script = write(tmp_path / "scripts" / "notes.py", 'TEXT = """\n```posh\ngit push\n```\n"""\n')
    assert cued_lines(skill_inventory.scan([script]), "unknown-fence") == []


@pytest.mark.parametrize("label", ["posh", ""])
def test_an_unknown_fence_names_a_file_command_only_as_written_since_its_lines_may_be_text(
    tmp_path: Path, label: str
) -> None:
    fence = f"```{label}\nFind the file\nfind . -name x\n/usr/bin/cat x\n```\n"
    skill = write(tmp_path / "SKILL.md", fence)
    assert cued_lines(skill_inventory.scan([skill]), "shell-file-command") == [3, 4]


@pytest.mark.parametrize("label", ["posh", ""])
def test_an_unknown_fence_yields_no_use_or_ungranted_command(tmp_path: Path, label: str) -> None:
    # Its lines may be output or a template, so they are never read as commands a finding names.
    skill = write(
        tmp_path / "SKILL.md",
        f"---\nname: x\nallowed-tools: Bash(git status)\n---\n`git status`\n\n```{label}\ngit push $(x)\n```\n",
    )
    _, lines, _ = run("tools", str(skill))
    assert [line for line in lines if line.startswith(("USED", "MISSING_ALLOWED", "UNGRANTED", "EXPANDS"))] == []
    write(skill, f"---\nname: x\nallowed-tools: Read\n---\n```{label}\ngit push\n```\n")
    _, lines, _ = run("tools", str(skill))
    assert [line for line in lines if line.startswith(("USED", "MISSING_ALLOWED"))] == []


def test_a_file_command_of_an_unknown_fence_is_cued_as_in_one_with_no_label(tmp_path: Path) -> None:
    skill = write(tmp_path / "SKILL.md", "```posh\ncat a\n```\n```\ncat b\n```\n```posh\nif cat x; then\n```\n")
    lines = skill_inventory.scan([skill])
    assert cued_lines(lines, "shell-file-command") == [2, 5]
    assert [line for line in lines if line.startswith("BASH_UNREADABLE")] == []


def test_a_bash_fence_bash_refuses_is_named_unread_and_other_fences_hold_no_bash(tmp_path: Path) -> None:
    skill = write(
        tmp_path / "SKILL.md",
        "Intro.\n"
        "```sh\n"  # 2
        "if grep -q x file; then\n"
        "```\n"
        "```\n"
        "cat untagged\n"  # 6: an untagged fence the grammar reads is Bash
        "```\n"
        "```\n"
        "if cat x; then\n"  # 9: one it refuses may be no Bash, so it is neither cued nor named
        "```\n"
        "```text\n"
        "ls -la\n"  # 12: a fence of a language that is no shell holds no command
        "```\n"
        "```python\n"
        "cat = 1\n"
        "```\n",
    )
    lines = skill_inventory.scan([skill])
    assert [line for line in lines if line.startswith("BASH_UNREADABLE ")] == [
        f"BASH_UNREADABLE {skill.as_posix()} 2 expected `fi`"
    ]
    assert cued_lines(lines, "shell-file-command") == [6]


def test_another_shell_s_fence_runs_the_program_each_line_s_first_word_names(tmp_path: Path) -> None:
    skill = write(
        tmp_path / "SKILL.md",
        "```fish\n"
        "cat x | head\n"  # 2
        "```\n"
        "```cmd\n"
        '> find /i "x" notes.txt\n'  # 5: after a `> ` prompt
        "echo cat\n"
        "C:\\tools\\cat.exe x\n"  # 7: by its file name, without .exe
        "```\n"
        "```powershell\n"
        "Cat notes.txt | Select-String x\n"  # 10: PowerShell finds a program in any case
        "Get-Content x\n"
        "cat.exe x\n"  # 12
        "```\n"
        "```console\n"
        "$ ls -la\n"  # 15: after a `$ ` prompt
        "total 0\n"
        "```\n",
    )
    lines = skill_inventory.scan([skill])
    assert cued_lines(lines, "shell-file-command") == [2, 5, 7, 10, 12, 15]
    assert not [line for line in lines if line.startswith("BASH_UNREADABLE ")]


def test_a_console_fence_with_a_prompt_reads_its_prompted_and_continuation_lines_and_no_output(tmp_path: Path) -> None:
    skill = write(
        tmp_path / "SKILL.md",
        "```console\n"
        "$ git checkout v1\n"
        "HEAD is now at 1a2b3c4 msg\n"  # 3: git's output, whose first word casefolds to head
        "head of the output\n"  # 4: output, though Bash would run head if it were a command
        "$ echo a |\n"
        "> cat y\n"  # 6: the continuation of the command above
        "  $ cat x\n"  # 7: a prompt after blanks
        "$ Cat x\n"  # 8: a folder that ignores case, as macOS's does, gives Bash cat for Cat
        "done\n"
        "> cat z\n"  # 10: a `> ` line after output is output too
        "$ cat a | \\\n"  # 11
        "  grep b\n"  # 12: a line after a backslash continues the command, with no `> ` prompt
        "grep c\n"  # 13: output once the command ends
        "$ echo \\\\\n"  # 14: an escaped backslash continues nothing
        "head d\n"
        "$ echo b |\n"
        "  > cat y\n"  # 17: a `> ` prompt after blanks
        "output ends in C:\\\n"  # a backslash ending output continues no command
        "cat w\n"
        "$ echo \\\\\\\n"  # 20: an escaped backslash, then one that continues the command
        "cat v\n"  # 21
        "```\n",
    )
    assert cued_lines(skill_inventory.scan([skill]), "shell-file-command") == [6, 7, 8, 11, 12, 17, 21]


def test_a_console_fence_without_a_prompt_reads_every_line_as_written_and_a_script_s_in_any_case(
    tmp_path: Path,
) -> None:
    skill = write(
        tmp_path / "SKILL.md",
        "```console\n"
        "Ls is fun\n"  # 2: with no prompt, a line may be output, so its first word is read as written
        "cat x\n"  # 3: with no prompt to tell a command from output, every line is read
        "```\n"
        "```fish\n"
        "Cat x\n"  # 6: a script's line is a command, which fish finds as Bash does
        "grep x y\n"  # 7
        "$ Cat x\n"  # 8
        "```\n"
        "```cmd\n"
        "CAT.EXE x\n"  # 11: cmd and PowerShell find a program in any case
        "```\n"
        "```powershell\n"
        "Cat x\n"  # 14
        "```\n"
        "```console\n"
        "$HOME/bin/tool x\n"  # a `$` with no space after it is no prompt
        "$\n"
        "cat x\n"  # 19: so this fence is read whole
        "```\n",
    )
    assert cued_lines(skill_inventory.scan([skill]), "shell-file-command") == [3, 6, 7, 8, 11, 14, 19]


def grant_lines(tmp_path: Path, allowed: list[str], body: str) -> list[str]:
    skill = write(tmp_path / "SKILL.md", f"---\nallowed-tools: {json.dumps(allowed)}\n---\n{body}")
    code, lines, error = run("tools", str(skill))
    assert code == 0, error
    return [line for line in lines if line.startswith(("UNGRANTED", "EXPANDS", "IDLE_ALLOWED", "UNUSED_ALLOWED"))]


def test_the_grant_checks_read_a_console_session_s_prompted_commands_without_their_prompt_or_output(
    tmp_path: Path,
) -> None:
    tool = 'python3 -B "${CLAUDE_SKILL_DIR}/scripts/tool.py"'
    allowed = [f"Bash({tool} *)", f"PowerShell({tool} *)", "Bash(cat notes.txt)", "PowerShell(cat notes.txt)"]
    body = (
        "```console\n"
        f"$ {tool} run\n"  # 5: granted once its prompt is removed, so its grants are not idle
        "DONE written to $HOME/out\n"  # output, which neither runs unasked nor expands
        "user@host:~$ git status\n"  # 7
        '(venv) $ echo "$HOME"\n'  # 8
        "cat notes.txt\n"  # output, so the grant for it approves nothing the skill runs
        "```\n"
    )
    assert grant_lines(tmp_path, allowed, body) == [
        "UNGRANTED Bash 7 git status",
        "UNGRANTED PowerShell 7 git status",
        'UNGRANTED Bash 8 echo "$HOME"',
        'UNGRANTED PowerShell 8 echo "$HOME"',
        'EXPANDS 8 echo "$HOME"',
        "IDLE_ALLOWED Bash(cat notes.txt)",
        "IDLE_ALLOWED PowerShell(cat notes.txt)",
    ]


@pytest.mark.parametrize(
    ("fence", "expected"),
    [
        # A console session's command, continued after a backslash with Bash's `> ` prompt, is one command.
        ("```console\n$ git status \\\n> --short\n```\n", [(5, "git status --short")]),
        # And continued without the prompt, the next line's blanks kept as Bash keeps them.
        ("```console\n$ git status \\\n  --short\n```\n", [(5, "git status   --short")]),
        # A Bash fence's continued command is one command too.
        ("```bash\ngit status \\\n  --short\n```\n", [(5, "git status   --short")]),
        # An escaped backslash continues nothing, so the next line is a command of its own.
        ("```bash\necho a \\\\\n--short\n```\n", [(6, "--short")]),
        # A comment's backslash continues nothing either.
        ("```bash\n# note \\\ngit status\n```\n", [(6, "git status")]),
        # PowerShell continues a line with a backtick, so a backslash there joins nothing.
        ("```powershell\necho a \\\ngit status\n```\n", [(6, "git status")]),
        # A fence that ends on a continued line keeps that line as its own command, its backslash stripped.
        ("```bash\necho a\ngit status \\\n```\n", [(6, "git status")]),
        # A console session's command Bash has not finished runs on through the unprompted lines that finish it: a
        # quoted string's next line is part of it, never output.
        ('```console\n$ git commit -m "one\ntwo"\n[main 1a2b3c4] one\n```\n', [(5, 'git commit -m "one two"')]),
    ],
)
def test_the_grant_checks_join_a_line_a_backslash_continues_as_bash_does(
    fence: str, expected: list[tuple[int, str]], tmp_path: Path
) -> None:
    allowed = ["Bash(echo *)", "PowerShell(echo *)"]
    ungranted = [line for line in grant_lines(tmp_path, allowed, fence) if line.startswith("UNGRANTED ")]
    assert ungranted == [
        f"UNGRANTED {tool} {line} {command}" for line, command in expected for tool in ("Bash", "PowerShell")
    ]


def test_the_grant_checks_read_the_command_after_a_pipe_a_session_line_ends_with(tmp_path: Path) -> None:
    # Bash reads the unprompted line after a `|` that ends a session's line as the pipe's next command, never output,
    # and Claude Code checks each side of the pipe as a command of its own.
    fence = "```console\n$ git log --oneline |\n  head -n 1\n1a2b3c4 one\n```\n"
    allowed = ["Bash(echo *)", "PowerShell(echo *)"]
    assert [line for line in grant_lines(tmp_path, allowed, fence) if line.startswith("UNGRANTED ")] == [
        "UNGRANTED Bash 5 git log --oneline",
        "UNGRANTED Bash 5 head -n 1",
        "UNGRANTED PowerShell 5 git log --oneline",
        "UNGRANTED PowerShell 5 head -n 1",
    ]


def test_scan_reads_the_scripts_a_console_session_runs_and_not_those_its_output_names(tmp_path: Path) -> None:
    folder = tmp_path / "skill"
    write(
        folder / "SKILL.md",
        "```console\n"
        '$ python3 -B "${CLAUDE_SKILL_DIR}/scripts/gone.py" run\n'  # 2: a command running a script that is not there
        'wrote "${CLAUDE_SKILL_DIR}/scripts/later.py"\n'  # output, which runs nothing
        "```\n",
    )
    code, lines, error = run("scan", str(folder))
    assert (code, error) == (0, "")
    prefix = skill_inventory.SKILL_DIR_PREFIX
    assert [line for line in lines if line.startswith("SCRIPT_MISSING ")] == [
        f"SCRIPT_MISSING {(folder / 'SKILL.md').as_posix()} 2 {prefix}scripts/gone.py"
    ]


@pytest.mark.parametrize(
    "prompt",
    [
        "$ ",
        "  $ ",
        "user@host:~$ ",
        "user@host ~$ ",
        "MacBook:~ user$ ",
        "(venv) $ ",
        "(venv)$ ",
        "[user@host dir]$ ",
        "[root@host dir]# ",
        "root@host:~# ",
        "% ",
        "\u276f ",  # the heavy right angle some prompts use
        "sh-5.2$ ",
    ],
)
def test_each_session_prompt_starts_a_command_for_the_cue_and_the_grant_checks(prompt: str, tmp_path: Path) -> None:
    allowed = ["Bash(cat x)", "PowerShell(cat x)"]
    body = f"```console\n{prompt}cat x\nhead of the output\n```\n"  # the command on line 5, its output on line 6
    assert grant_lines(tmp_path, allowed, body) == []
    assert cued_lines(skill_inventory.scan([tmp_path / "SKILL.md"]), "shell-file-command") == [5]


def test_a_user_and_host_prompt_ends_at_its_prompt_character(tmp_path: Path) -> None:
    # Pygments reads `user@host:~$ ls # ` as the prompt, so its command would be `list`.
    allowed = ["Bash(ls *)", "PowerShell(ls *)"]
    body = "```console\nuser@host:~$ ls # list\nhead of the output\n```\n"  # the command on line 5
    assert grant_lines(tmp_path, allowed, body) == []
    assert cued_lines(skill_inventory.scan([tmp_path / "SKILL.md"]), "shell-file-command") == [5]


def test_a_session_command_loses_only_its_own_prompt(tmp_path: Path) -> None:
    # `> cat x` writes to a file named cat, so the `> ` after the prompt is the command's, not a second prompt.
    skill = write(tmp_path / "SKILL.md", "```console\n$ > cat x\n$ cat y\n```\n")
    assert cued_lines(skill_inventory.scan([skill]), "shell-file-command") == [3]


def test_a_prompted_comment_s_backslash_continues_no_session_command(tmp_path: Path) -> None:
    # Bash continues no comment's line, so the line after `$ # note \` is output: the grant for it approves nothing.
    allowed = ["Bash(cat x)", "PowerShell(cat x)"]
    body = "```console\n$ # note \\\ncat x\n```\n"
    assert grant_lines(tmp_path, allowed, body) == ["IDLE_ALLOWED Bash(cat x)", "IDLE_ALLOWED PowerShell(cat x)"]
    assert cued_lines(skill_inventory.scan([tmp_path / "SKILL.md"]), "shell-file-command") == []


@pytest.mark.parametrize(
    "line",
    [
        "# install the deps",  # a bare `# ` starts a comment, though Pygments takes it as root's prompt
        "shellcheck # lint",  # Pygments takes a word starting with sh before a prompt character as one
        "$HOME/bin/tool x",  # Pygments takes a prompt with no space after it
    ],
)
def test_a_console_fence_whose_lines_only_resemble_a_prompt_is_read_whole(line: str, tmp_path: Path) -> None:
    allowed = ["Bash(cat x)", "PowerShell(cat x)"]
    body = f"```console\n{line}\ncat x\n```\n"  # a bare command on line 6
    assert not [entry for entry in grant_lines(tmp_path, allowed, body) if entry.startswith("IDLE_ALLOWED")]
    assert cued_lines(skill_inventory.scan([tmp_path / "SKILL.md"]), "shell-file-command") == [6]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Bash ends a line at LF alone, and scan numbers a file's lines where text_lines breaks them, CR included.
        ("echo a\r\ncat x\n", [2]),
        ("echo a\rcat x\nhead y\n", [3]),
    ],
)
def test_a_bash_script_given_to_scan_is_read_whole_on_the_lines_scan_numbers(
    text: str, expected: list[int], tmp_path: Path
) -> None:
    script = write(tmp_path / "tool.sh", text)
    assert cued_lines(skill_inventory.scan([script]), "shell-file-command") == expected


def test_a_bash_script_bash_refuses_given_to_scan_is_named_unread_on_its_first_line(tmp_path: Path) -> None:
    script = write(tmp_path / "tool.sh", "if true; then\ncat x\n")
    lines = skill_inventory.scan([script])
    assert f"BASH_UNREADABLE {script.as_posix()} 1 expected `fi`" in lines
    assert cued_lines(lines, "shell-file-command") == []


def test_a_bash_script_s_facts_are_read_as_bash_runs_it() -> None:
    script = (
        "\f# READY\n"  # Bash runs the program $'\\f#', so this is no comment
        "echo DONE # NOTE\n"
        'log "echo QUOTED"\n'
        'eval "echo GONE"\n'  # 4
        "cat <<EOF\n"
        "echo BODY\n"
        "exit 3\n"
        "EOF\n"
        "echo \\\n"
        "  STARTED\n"  # printed by the command on line 9
        "trap 'exit 5' HUP\n"  # Bash runs the action when the condition fires
        "trap 6 INT\n"  # a first operand that is an unsigned integer is a condition, so this sets no action
        "exit 4\n"
    )
    facts = skill_inventory.shell_facts(script, ".sh")
    assert facts.lines == {"DONE": 2, "GONE": 4, "STARTED": 9}
    assert facts.codes == {0, 4, 5}
    assert facts.words == {"READY", "DONE", "QUOTED", "GONE", "EOF", "BODY", "STARTED", "HUP", "INT"}


@pytest.mark.parametrize("suffix", [".js", ".mjs", ".cjs", ".ts", ".rb", ".JS", ""])
def test_a_script_in_a_language_the_inventory_does_not_read_is_one_unread_exit(suffix: str) -> None:
    # Only Python, Bash, and PowerShell are read; any other script was read as Bash, and the grammar's refusal ended
    # the scan. What it prints and exits with is not measured: every status word its text holds may be a line it
    # prints, at the line it first appears, every word's start a value completes may start one, and its exit is
    # unread, on its first line.
    text = '// PENDING\nconsole.log("STALE");\nconsole.log(`CONFIG_${kind}`, "STALE");\nprocess.exit(4); /* exit 9 */\n'
    facts = skill_inventory.script_facts(Path("scripts") / f"check{suffix}", text)
    assert facts.words == {"PENDING", "STALE"}
    assert facts.lines == {"PENDING": 1, "STALE": 2}
    assert facts.prefixes == {"CONFIG_"}
    assert facts.codes == {0}
    assert facts.unread == [(1, f"<the whole {suffix} script, not read>" if suffix else "<the whole script, not read>")]


def test_a_script_not_read_prints_a_line_of_a_status_word_three_characters_long_and_none_shorter() -> None:
    # A status word is at least three characters, so ID names no line: in a script not read, a word of exactly three
    # may start a line it prints, as in any script read, and one of two is a word but never a line.
    text = 'console.log("OK");\nconsole.log("BAD");\n'
    facts = skill_inventory.script_facts(Path("scripts") / "check.js", text)
    assert facts.words == {"OK", "BAD"}
    assert facts.lines == {"BAD": 2}


def test_a_bash_script_bash_refuses_stops_the_status_comparison(tmp_path: Path) -> None:
    folder = tmp_path / "alpha"
    write(folder / "SKILL.md", "---\nname: alpha\n---\nRun it.\n")
    script = write(folder / "scripts" / "tool.sh", "if true; then\necho DONE\n")
    with pytest.raises(skill_inventory.InputError, match=r"not Bash the grammar reads \(expected `fi`\)$") as raised:
        skill_inventory.status_lines(folder)
    assert str(raised.value) == f"cannot read {script.as_posix()}: not Bash the grammar reads (expected `fi`)"


def test_a_bash_script_s_prints_exits_and_function_names_are_read_by_their_commands() -> None:
    script = (
        "printf '%s' SKIPPED\n"  # 1: the format is the first word, so no status word starts it
        "printf DONE\n"  # 2
        "echo -n -e READY\n"  # 3: past echo's options
        "echo\n"
        "exit\n"
        "exit 1" + "0" * 5000 + "\n"  # past the digit limit
        "exit " + chr(0x0663) + "\n"  # in digits other than ASCII
        "REPORT_IT() { :; }\n"
        "exit 7\n"
    )
    facts = skill_inventory.shell_facts(script, ".sh")
    assert facts.lines == {"DONE": 2, "READY": 3}
    assert facts.codes == {0, 7}
    assert "REPORT_IT" in facts.words


def test_an_indented_or_quoted_fence_is_read_as_commonmark_gives_its_content(tmp_path: Path) -> None:
    skill = write(
        tmp_path / "SKILL.md",
        "1. Step:\n"
        "\n"
        "   ```bash\n"
        "   cat >out <<EOF\n"  # 4
        "   x\n"
        "   EOF\n"  # the list item's indentation is not the delimiter's, so this closes the body
        "   grep y file\n"  # 7
        "   ```\n"
        "\n"
        "> ```bash\n"
        "> tail x\n"  # 11
        "> ```\n",
    )
    lines = skill_inventory.scan([skill])
    assert cued_lines(lines, "shell-file-command") == [4, 7, 11]
    assert not [line for line in lines if line.startswith("BASH_UNREADABLE ")]


def test_an_indented_code_block_s_spans_cue_no_delegation_or_shell_command(tmp_path: Path) -> None:
    skill = write(
        tmp_path / "SKILL.md",
        "For example:\n"
        "\n"
        "    Start one `Agent` and run `cat notes.txt`.\n"  # 3: code, as CommonMark reads it
        "\n"
        "- A list item:\n"
        "\n"
        "    Start one `Agent` and run `cat notes.txt`.\n",  # 7: the item's paragraph, not code
    )
    lines = skill_inventory.scan([skill])
    assert cued_lines(lines, "agent") == [7]
    assert cued_lines(lines, "shell-file-command") == [7]


def test_the_token_estimate_counts_an_indented_code_block_as_code() -> None:
    # 7 characters of prose and 14 of code: ceil((3 * 7 + 4 * 14) / 12) = 7; read as prose, ceil(3 * 21 / 12) = 6.
    assert skill_inventory.estimate_tokens("intro\n\n    code line\n", "doc") == 7
    # Frontmatter is never Markdown's code, however far a value is indented.
    # 20 characters of prose: ceil(3 * 20 / 12) = 5; read as Markdown, the indented line after the blank would be code.
    assert skill_inventory.estimate_tokens("---\na: |\n\n    b\n---\n", "main") == 5


def test_a_fence_that_ends_inside_a_here_document_is_named_unread(tmp_path: Path) -> None:
    skill = write(
        tmp_path / "SKILL.md",
        "```bash\n"  # 1
        "cat >out <<EOF\n"
        "x\n"
        "```\n"
        "```\n"  # 5: untagged, so it is neither cued nor named
        "cat >out <<EOF\n"
        "```\n",
    )
    lines = skill_inventory.scan([skill])
    assert [line for line in lines if line.startswith("BASH_UNREADABLE ")] == [
        f"BASH_UNREADABLE {skill.as_posix()} 1 a here-document is still open where the fence ends"
    ]
    assert cued_lines(lines, "shell-file-command") == []


def test_a_trap_s_action_runs_its_programs_and_exits_with_its_codes(tmp_path: Path) -> None:
    skill = write(
        tmp_path / "SKILL.md",
        "```bash\n"
        "trap 'rm -f x; cat log' EXIT\n"  # 2
        "trap - EXIT\n"
        'trap "$(cleanup)" EXIT\n'  # an action only running settles runs no program this can see
        'trap "tail $(log_file)" EXIT\n'  # 5: an action read as eval's is, its unsettled part one word
        'trap "$(cat x)" EXIT\n'  # 6: the substitution itself runs cat
        "```\n",
    )
    lines = skill_inventory.scan([skill])
    assert cued_lines(lines, "shell-file-command") == [2, 5, 6]
    assert not [line for line in lines if line.startswith("BASH_UNREADABLE ")]
    folder = tmp_path / "alpha"
    write(
        folder / "SKILL.md",
        "---\nname: alpha\n---\n"
        'Run `bash "${CLAUDE_SKILL_DIR}/scripts/run.sh"`. It prints `READY`, and exits 130 when interrupted.\n',
    )
    write(folder / "scripts" / "run.sh", "#!/usr/bin/env bash\ntrap 'exit 130' INT\necho READY\n")
    assert skill_inventory.status_lines(folder) == []


def test_a_script_that_duplicates_a_descriptor_right_before_another_redirection_is_scanned(tmp_path: Path) -> None:
    folder = tmp_path / "alpha"
    write(folder / "SKILL.md", '---\nname: alpha\n---\nRun `bash "${CLAUDE_SKILL_DIR}/scripts/run.sh"`.\n')
    script = write(folder / "scripts" / "run.sh", "#!/usr/bin/env bash\necho hi 2>&1>/dev/null\necho READY\n")
    assert run("scan", str(folder)) == (0, [f"UNEXPLAINED {script.as_posix()} 3 READY"], "")


def test_a_partly_consumed_tab_keeps_its_columns_so_an_unstripped_delimiter_leaves_the_body_open(
    tmp_path: Path,
) -> None:
    # The list item takes two columns of the tab before EOF, and CommonMark gives the other two as spaces, which `<<-`
    # does not strip, so no line closes the here-document.
    skill = write(
        tmp_path / "SKILL.md",
        "- Step:\n"
        "\n"
        "  ```bash\n"  # 3
        "  cat <<-EOF\n"
        "\tx\n"
        "\tEOF\n"
        "  grep y f\n"
        "  ```\n",
    )
    lines = skill_inventory.scan([skill])
    assert [line for line in lines if line.startswith("BASH_UNREADABLE ")] == [
        f"BASH_UNREADABLE {skill.as_posix()} 3 a here-document is still open where the fence ends"
    ]
    assert cued_lines(lines, "shell-file-command") == []


def test_a_script_eval_or_a_shell_runs_that_bash_refuses_names_its_fence_unread(tmp_path: Path) -> None:
    # The script eval or a shell's -c runs is Bash too, so one the grammar refuses leaves the fence unread.
    for command in ("eval 'if true; then'", "bash -c 'if true; then'"):
        skill = write(tmp_path / "SKILL.md", f"```bash\ncat x\n{command}\n```\n")
        lines = skill_inventory.scan([skill])
        assert [line for line in lines if line.startswith("BASH_UNREADABLE ")] == [
            f"BASH_UNREADABLE {skill.as_posix()} 1 expected `fi`"
        ], command
        assert cued_lines(lines, "shell-file-command") == [], command


def outside_report(folder: Path) -> list[str]:
    code, lines, error = run("inventory", str(folder))
    assert (code, error) == (0, "")
    return [line for line in lines if line.startswith(("OUTSIDE_", "TOTAL outside"))]


def test_a_path_a_bash_fence_command_writes_or_passes_to_a_program_is_no_outside_read(tmp_path: Path) -> None:
    # Every .md path on a fence line was read as a file the skill loads, so a command's output option, a scratch
    # body passed with --body-file, and a redirection's target were each a false OUTSIDE_MISSING, a MUST FIX.
    scratch = (tmp_path / "scratch" / "issue-body.md").as_posix()
    folder = source_skill(
        tmp_path,
        "```bash\n"
        f"gh issue create --title t --body-file {scratch}\n"
        "gh pr create --body-file ../pr-body.md > ../log.md\n"
        "python scripts/render.py --output ../out.md <<'EOF'\n"
        "cat ../in-a-document.md\n"
        "EOF\n"
        "```\n",
    )
    assert outside_report(folder) == ["TOTAL outside 0 0 0"]


def test_a_path_a_bash_fence_file_command_prints_is_an_outside_read(tmp_path: Path) -> None:
    write(tmp_path / "skills" / "shared.md", "12345678\n")  # 9 bytes, ceil(9 / 4) = 3 tokens
    folder = source_skill(
        tmp_path,
        "```sh\n"
        "cat ../shared.md > ../written.md\n"
        "grep -n x < ../input.md\n"
        "sudo head \\\n"
        "  ../continued.md\n"
        'echo "$(tail ../substituted.md)" > ../echoed.md\n'
        'bash -c "wc ../wrapped.md"\n'
        "head ../twice.md; gh issue create --body-file ../twice.md\n"
        "```\n",
    )
    assert outside_report(folder) == [
        "OUTSIDE_READ SKILL.md:5 9 3 ../shared.md",
        "OUTSIDE_MISSING SKILL.md:6 ../input.md",
        "OUTSIDE_MISSING SKILL.md:8 ../continued.md",
        "OUTSIDE_MISSING SKILL.md:9 ../substituted.md",
        "OUTSIDE_MISSING SKILL.md:10 ../wrapped.md",
        "OUTSIDE_MISSING SKILL.md:11 ../twice.md",
        "TOTAL outside 1 9 3",
    ]


@pytest.mark.parametrize(
    ("label", "prompt"),
    [("powershell", ""), ("pwsh", "> "), ("cmd", ""), ("fish", ""), ("console", "$ ")],
)
def test_another_shell_fence_reads_a_path_only_on_a_line_that_runs_a_file_command(
    label: str, prompt: str, tmp_path: Path
) -> None:
    folder = source_skill(
        tmp_path,
        f"```{label}\n{prompt}gh pr create --body-file ../pr-body.md\n{prompt}cat ../read.md\n```\n",
    )
    assert outside_report(folder) == ["OUTSIDE_MISSING SKILL.md:6 ../read.md", "TOTAL outside 0 0 0"]


def test_a_console_session_reads_no_path_its_output_names(tmp_path: Path) -> None:
    folder = source_skill(tmp_path, "```console\n$ make report\nwrote ../report.md\n$ cat ../read.md\n```\n")
    assert outside_report(folder) == ["OUTSIDE_MISSING SKILL.md:7 ../read.md", "TOTAL outside 0 0 0"]


def test_a_bash_fence_the_grammar_refuses_reads_a_path_on_a_line_that_runs_a_file_command(tmp_path: Path) -> None:
    folder = source_skill(tmp_path, "```bash\ncat ../read.md\ngh pr create --body-file ../pr-body.md )\n```\n")
    assert outside_report(folder) == ["OUTSIDE_MISSING SKILL.md:5 ../read.md", "TOTAL outside 0 0 0"]


def test_prose_and_an_untagged_fence_read_every_path_they_name(tmp_path: Path) -> None:
    folder = source_skill(
        tmp_path, "Pass `--body-file ../span.md`.\n\n```\ngh pr create --body-file ../untagged.md\n```\n"
    )
    assert outside_report(folder) == [
        "OUTSIDE_MISSING SKILL.md:4 ../span.md",
        "OUTSIDE_MISSING SKILL.md:7 ../untagged.md",
        "TOTAL outside 0 0 0",
    ]


def test_a_bash_fence_a_here_document_runs_to_the_end_of_reads_a_path_on_a_line_that_runs_a_file_command(
    tmp_path: Path,
) -> None:
    # Bash takes the text's end for the unclosed here-document's, so the grammar alone would read `cat ../body.md` as
    # the document's data; such a fence is read by first word, as scan's cue refuses it.
    folder = source_skill(tmp_path, "```bash\ncat ../read.md\npython x.py << EOF\ncat ../body.md\n```\n")
    assert outside_report(folder) == [
        "OUTSIDE_MISSING SKILL.md:5 ../read.md",
        "OUTSIDE_MISSING SKILL.md:7 ../body.md",
        "TOTAL outside 0 0 0",
    ]


@pytest.mark.parametrize(
    ("label", "prompt", "refused"),
    [
        ("powershell", "", ""),
        ("pwsh", "> ", ""),
        ("cmd", "", ""),
        ("fish", "", ""),
        ("console", "$ ", ""),
        ("bash", "$ ", ""),
        ("bash", "", "gh pr create )\n"),
    ],
)
def test_a_line_read_by_its_first_word_reads_no_path_after_a_redirection_a_pipe_or_another_command(
    label: str, prompt: str, refused: str, tmp_path: Path
) -> None:
    # A line read by its first word read every path on it, so a redirection's target, or Out-File's or Set-Content's
    # after a pipe or a `;`, was an outside read whenever a file command started the line.
    folder = source_skill(
        tmp_path,
        f"```{label}\n"
        f"{prompt}cat ../shared.md > ../log.md\n"
        f"{prompt}cat ../piped.md | Out-File ../w.md\n"
        f"{prompt}grep -n x ../listed.md; Set-Content ../set.md x\n"
        f"{refused}```\n",
    )
    assert outside_report(folder) == [
        "OUTSIDE_MISSING SKILL.md:5 ../shared.md",
        "OUTSIDE_MISSING SKILL.md:6 ../piped.md",
        "OUTSIDE_MISSING SKILL.md:7 ../listed.md",
        "TOTAL outside 0 0 0",
    ]


@pytest.mark.parametrize("label", ["bash", "sh", "shell", "zsh"])
def test_a_bash_fence_written_with_prompts_is_read_as_a_session(label: str, tmp_path: Path) -> None:
    # The grammar took a `$ ` prompt for the program, so a file command after one read nothing.
    folder = source_skill(
        tmp_path,
        f"```{label}\n$ cat ../shared.md\nfind more in ../notes.md\n$ gh pr create --body-file ../pr-body.md\n"
        "wrote ../output.md\n"
        "$ head \\\n> ../continued.md\n```\n",
    )
    assert outside_report(folder) == ["OUTSIDE_MISSING SKILL.md:5 ../shared.md", "TOTAL outside 0 0 0"]


@pytest.mark.parametrize(
    "fence",
    [
        "cat ../read.md\ncat <<'EOF' > ../written.md\n$ example\nEOF\n",
        "grep x ../read.md\necho 'one\n$ two'\n",
    ],
    ids=["here-document", "quoted-string"],
)
def test_a_prompt_inside_a_here_document_or_a_string_leaves_a_bash_fence_read_through_the_grammar(
    fence: str, tmp_path: Path
) -> None:
    # A `$ ` line anywhere in the fence made it a session, so a prompt shown inside a here-document's body or a quoted
    # string dropped every read on the fence's unprompted lines.
    folder = source_skill(tmp_path, f"```bash\n{fence}```\n")
    assert outside_report(folder) == ["OUTSIDE_MISSING SKILL.md:5 ../read.md", "TOTAL outside 0 0 0"]


def test_a_prompt_after_an_assignment_makes_a_bash_fence_read_by_command_line(tmp_path: Path) -> None:
    # Bash reads `A=1` as an assignment before the program, so the `$` after it is the prompt; the grammar would miss
    # the path in the comment the next line's file command is written with.
    folder = source_skill(tmp_path, "```bash\nA=1 $ ls\nwc x # see ../a.md\n```\n")
    assert outside_report(folder) == ["OUTSIDE_MISSING SKILL.md:6 ../a.md", "TOTAL outside 0 0 0"]


def test_a_quoted_dollar_is_no_prompt_and_leaves_a_bash_fence_read_through_the_grammar(tmp_path: Path) -> None:
    # Only an unquoted `$` is a prompt; read by command line, the file command after a pipe read nothing.
    folder = source_skill(tmp_path, "```bash\n'$' x\necho y | cat ../a.md\n```\n")
    assert outside_report(folder) == ["OUTSIDE_MISSING SKILL.md:6 ../a.md", "TOTAL outside 0 0 0"]


def test_every_shell_fence_after_another_fence_is_read_by_its_commands(tmp_path: Path) -> None:
    # A fence of another label, or a Bash fence the grammar read, must not end the reading of the fences after it.
    folder = source_skill(
        tmp_path,
        "```text\nx\n```\n```bash\ncat ../read.md\n```\n```bash\ngh pr create --body-file ../written.md\n```\n"
        "```fish\ngh pr create --body-file ../fish.md\n```\n",
    )
    assert outside_report(folder) == ["OUTSIDE_MISSING SKILL.md:8 ../read.md", "TOTAL outside 0 0 0"]


def test_a_file_command_is_found_in_any_case_but_in_a_console_fence_with_no_prompt(tmp_path: Path) -> None:
    # PowerShell runs `CAT` as cat, and so does Bash or fish in a folder that ignores case; a line of a console fence
    # with no prompt may be output, so it is read as written.
    folder = source_skill(
        tmp_path,
        "```powershell\nCAT ../shouted.md\n```\n```fish\nCAT ../fish.md\n$ CAT ../prompted.md\n```\n"
        "```bash\n$ CAT ../session.md\nCAT ../output.md\n```\n```console\nCAT ../unprompted.md\n```\n",
    )
    assert outside_report(folder) == [
        "OUTSIDE_MISSING SKILL.md:5 ../shouted.md",
        "OUTSIDE_MISSING SKILL.md:8 ../fish.md",
        "OUTSIDE_MISSING SKILL.md:9 ../prompted.md",
        "OUTSIDE_MISSING SKILL.md:12 ../session.md",
        "TOTAL outside 0 0 0",
    ]


def test_a_folder_s_entries_are_named_as_the_folder_compares_names(tmp_path: Path) -> None:
    sample = write(tmp_path / "samples" / "Sample.TXT", "x\n")
    scenario = write(tmp_path / "scenarios" / "one" / "Scenario.JSON", "{}\n")
    folds = (tmp_path / "samples" / "sample.txt").exists()
    assert skill_inventory.listed_entries(sample.parent, "*.txt") == ([sample] if folds else [])
    assert skill_inventory.listed_in_folders(tmp_path / "scenarios", "scenario.json") == ([scenario] if folds else [])


def test_a_path_a_file_command_reads_twice_is_named_twice_and_one_it_also_writes_once(tmp_path: Path) -> None:
    text = "```bash\ncat ../a.md ../a.md\ncat ../b.md > ../b.md\n```\n"
    links = skill_inventory.markdown_links(tmp_path, "SKILL.md", "doc", text)
    assert [(line, reference) for line, reference, _ in links] == [(2, "../a.md"), (2, "../a.md"), (3, "../b.md")]


def test_a_path_passed_to_the_script_a_substitution_prints_is_no_read(tmp_path: Path) -> None:
    # The script `bash -c` runs is what `cat` prints, so `cat` reads none of its words. The substitution is one word
    # only running settles; read as its own `$(`, the script is refused, and the fence's other reads with it.
    folder = source_skill(tmp_path, '```bash\nbash -c "$(cat) ../script-argument.md"\necho x | cat ../read.md\n```\n')
    assert outside_report(folder) == ["OUTSIDE_MISSING SKILL.md:6 ../read.md", "TOTAL outside 0 0 0"]


def test_a_path_in_a_quoted_argument_is_placed_on_the_line_it_stands_on(tmp_path: Path) -> None:
    # A path a file command's quoted argument holds after a newline stands on a later line than the word starts on,
    # each counted from the path before it, with a line after the word so that no count lands on the fence's last.
    folder = source_skill(tmp_path, '```bash\ngrep -e x "\n../first.md\n../second.md"\necho done\n```\n')
    assert outside_report(folder) == [
        "OUTSIDE_MISSING SKILL.md:6 ../first.md",
        "OUTSIDE_MISSING SKILL.md:7 ../second.md",
        "TOTAL outside 0 0 0",
    ]


# Each reader of a line's code spans reads them through markdown_sections' code_spans, which pairs whole backtick runs
# as CommonMark does. A span written with single backticks reads as the single-backtick pattern it replaced read it;
# a case marked "changed" read otherwise before, and the comment beside it says how.
@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("Run `git status` here with `Read`", ["Read"]),
        # changed: the pattern read `a`, then ``b`` with `` as a span, and missed `Read`.
        ("Use the ``a`b`` with `Read`", ["Read"]),
        # changed: the pattern read the text between the double runs, ` and `, as a span, and missed `Bash x`.
        ("see ``Read`` and `Bash x`", ["Read", "Bash"]),
        ("``a`Read x``", []),
    ],
)
def test_a_line_s_tool_references_read_its_code_spans_whole(line: str, expected: list[str]) -> None:
    assert skill_inventory.line_references(line, None, ["Read", "Bash"], []) == expected


def test_a_code_span_loses_only_its_quotes_and_a_fence_s_line_has_no_code_spans() -> None:
    assert skill_inventory.line_references('Run `"Read"` and `XBash`', None, ["Read", "Bash"], []) == ["Read"]
    assert skill_inventory.line_references("`Read` here", "text", ["Read", "Bash"], []) == []


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("Do not run `a. b` now. Then go.", [(6, 22)]),
        # changed: the pattern blanked only `a`, so the dot in ``. b`` ended the clause at column 11.
        ("Never ``a`. b`` here. Go.", [(5, 21)]),
        ("Don't `x` ``. y``. Fine.", [(5, 18)]),
    ],
)
def test_a_dot_in_a_code_span_of_any_run_ends_no_negated_clause(line: str, expected: list[tuple[int, int]]) -> None:
    assert skill_inventory.negated_ranges(line) == expected


def test_a_code_span_written_with_two_backticks_is_read_as_generated_code() -> None:
    assert skill_inventory.generated_code("a ``b`python -c 'x'`` c", False)


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("It prints `GONE` when done.", ["UNPRINTED SKILL.md 1 GONE"]),
        # changed: the pattern's span opened on the second backtick, so the example lead "such as" ended in a backtick.
        ("It prints a line such as ``GONE x``.", []),
        # changed: the pattern read ` and ` between the double runs as a span, and missed `GONE x`.
        ("It prints ``WENT`` and `GONE x`.", ["UNPRINTED SKILL.md 1 WENT", "UNPRINTED SKILL.md 1 GONE"]),
        ("It prints ``a`GONE``.", []),
    ],
)
def test_a_stated_line_reads_each_code_span_whole(line: str, expected: list[str]) -> None:
    assert skill_inventory.stated_lines(Path(), Path("SKILL.md"), [line], set(), set()) == expected


def test_the_shell_file_cue_reads_each_code_span_whole(tmp_path: Path) -> None:
    # changed: line 5's pattern read `cat y ` between the double run and `z` as a span, and cued the line.
    skill = write(tmp_path / "SKILL.md", "# S\n\nUse `cat x` now.\nUse ``cat `x` y`` now.\nUse ``x``cat y `z` now.\n")
    assert cued_lines(skill_inventory.scan([skill]), "shell-file-command") == [3, 4]


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("`helper` and ``helper``", ["helper", "helper"]),
        # changed: the pattern read `x`, then ` and ` as a span, and missed `y`.
        ("see ``x`` and `y`", ["x", "y"]),
        ("``a`b``", []),
        ("`` `x` ``", []),
        # A type a delegation line names, read from its code spans by whole backtick runs. changed: a double-backtick
        # span was missed, and one holding a single-backtick name took that name.
        ("Start a subagent of type ``reviewer``.", ["reviewer"]),
        ("Start the ``reviewer`` subagent.", ["reviewer"]),
        ("Start a subagent with ``run type `reviewer` now``.", []),
        ("Start a subagent with subagent_type: reviewer.", ["reviewer"]),
    ],
)
def test_a_line_s_agents_are_its_code_spans_read_whole(line: str, expected: list[str]) -> None:
    assert skill_inventory.line_agents(line, {"helper", "x", "y"}) == expected


# The first bytes macOS writes in an AppleDouble sidecar on a FAT, exFAT, or SMB volume, written out so the listings are
# held to the bytes macOS writes, not to the constant they use.
SIDECAR_BYTES = b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        \x00\x02"


def test_the_one_folder_listings_leave_out_a_sidecar_beside_its_file_and_keep_any_other_dot_underscore_file(
    tmp_path: Path,
) -> None:
    # Holds on every platform: the sidecars are planted with the bytes macOS writes.
    folder = tmp_path / "Folder With Spaces"
    for name in ("run.py", "check.py", "notes.md", "agent.md"):
        write(folder / name, "x\n")
    for sidecar in ("._run.py", "._notes.md"):
        write(folder / sidecar, SIDECAR_BYTES)
    # One with no header beside its file, and one with the header and no sibling, are the folder's own files.
    write(folder / "._check.py", "x\n")
    write(folder / "._gone.md", SIDECAR_BYTES)
    assert [path.name for path in skill_inventory.listed_entries(folder, "*.md")] == [
        "._gone.md",
        "agent.md",
        "notes.md",
    ]
    assert [path.name for path in skill_inventory.outside_scripts(folder)] == ["._check.py", "check.py", "run.py"]
    # The skill's own scripts, listed through the reader bound to the skill folder.
    skill = tmp_path / "skill"
    for name in ("run.py", "check.py"):
        write(skill / "scripts" / name, "x\n")
    write(skill / "scripts" / "._run.py", SIDECAR_BYTES)
    write(skill / "scripts" / "._check.py", "x\n")
    scripts = skill_inventory.skill_scripts(skill, skill / "scripts")
    assert [path.name for path in scripts] == ["._check.py", "check.py", "run.py"]


def test_the_inventory_leaves_out_a_ds_store_finder_wrote_and_counts_any_other(tmp_path: Path) -> None:
    # Finder's header, written out rather than taken from ds_store, so the inventory is held to the bytes Finder
    # writes; it holds on every platform.
    finders = b"\x00\x00\x00\x01Bud1" + b"\x00" * 4
    skill = tmp_path / "Skill With Spaces"
    write(skill / "SKILL.md", "---\nname: demo\ndescription: Demo.\n---\nRun `scripts/run.py`.\n")
    write(skill / "scripts" / "run.py", "print('x')\n")
    write(skill / "references" / "notes.md", "Notes.\n")
    code, before, error = run("inventory", str(skill))
    assert (code, error) == (0, "")
    for folder in (skill, skill / "scripts", skill / "references"):
        write(folder / ".DS_Store", finders)
    code, after, error = run("inventory", str(skill))
    assert (code, error) == (0, "")
    assert after == before
    # One that does not open with Finder's header is the skill's own file, and is counted.
    write(skill / "scripts" / ".DS_Store", "my own notes, long enough to hold a header\n")
    code, kept, error = run("inventory", str(skill))
    assert (code, error) == (0, "")
    files = [line.rsplit(" ", 3) for line in kept if line.startswith("FILE ") and line not in before]
    assert [(kind, size, path) for kind, size, _tokens, path in files] == [("FILE data", "43", "scripts/.DS_Store")]
    assert next(line for line in kept if line.startswith("TOTAL data ")).startswith("TOTAL data 1 43 ")


def test_local_names_are_a_function_s_parameters_and_own_bindings_but_its_declared_and_nested_scopes_names() -> None:
    tree = ast.parse(
        "def outer(a, /, b, *rest, c, **more):\n"
        "    global DECLARED\n"
        "    DECLARED = 1\n"
        "    stored = 2\n"
        "    def nested(inner):\n"
        "        nonlocal stored\n"
        "        stored = 3\n"
        "        hidden = 4\n"
        "    class Kind:\n"
        "        attribute = 5\n"
        "    try:\n"
        "        pass\n"
        "    except OSError as caught:\n"
        "        pass\n"
        "    match a:\n"
        "        case [first, *others]:\n"
        "            pass\n"
        "    del removed\n"
        "    handler = lambda given: given\n"
    )
    outer = tree.body[0]
    assert isinstance(outer, ast.FunctionDef)
    nested = outer.body[3]
    assert isinstance(nested, ast.FunctionDef)
    handler = outer.body[-1]
    assert isinstance(handler, ast.Assign)
    assert isinstance(handler.value, ast.Lambda)
    assert skill_inventory.local_names(outer) == {
        "a",
        "b",
        "rest",
        "c",
        "more",
        "stored",
        "nested",
        "Kind",
        "caught",
        "first",
        "others",
        "removed",
        "handler",
    }
    assert skill_inventory.local_names(nested) == {"inner", "hidden"}
    assert skill_inventory.local_names(handler.value) == {"given"}


def test_the_module_locator_finds_a_module_a_package_or_a_dotted_module_among_the_scripts_read(
    tmp_path: Path,
) -> None:
    script = tmp_path / "skill" / "scripts" / "tool.py"
    core = tmp_path / "core"
    read = {
        "codes": exit_constants.ModuleConstants({"OWN": frozenset({3})}, frozenset(), {}),
        "pkg": exit_constants.ModuleConstants({"PACKAGE": frozenset({4})}, frozenset(), {}),
        "pkg.inner": exit_constants.ModuleConstants({"INNER": frozenset({5})}, frozenset(), {}),
        "shared": exit_constants.ModuleConstants({"CORE": frozenset({6})}, frozenset(), {}),
    }
    modules = {
        skill_inventory.opened_path(script.parent / "codes.py"): read["codes"],
        skill_inventory.opened_path(script.parent / "pkg" / "__init__.py"): read["pkg"],
        skill_inventory.opened_path(script.parent / "pkg" / "inner.py"): read["pkg.inner"],
        skill_inventory.opened_path(core / "shared.py"): read["shared"],
    }
    locate = skill_inventory.module_locator(script, [core], modules)
    for dotted, expected in read.items():
        assert locate(dotted) is expected, dotted
    assert locate("absent") is None
    assert locate("pkg.absent") is None


def every_module(_dotted: str) -> bool:
    """A module reading that reads every module an import names, as the scan reads ejryan89-skill-core's console,
    so a test of another form meets no unread import."""
    return True


@pytest.mark.parametrize(
    ("script", "codes", "unread"),
    [
        pytest.param(
            "from console import run_main\ndef main() -> int:\n    return 4\nrun_main(main)\n",
            {4},
            [],
            id="a return run_main reads",
        ),
        pytest.param(
            "import sys\ndef main(x):\n    return 3 if x else 4\nsys.exit(main(1))\n",
            {3, 4},
            [],
            id="both arms of a conditional",
        ),
        pytest.param(
            "def main() -> int:\n    return 'text'\n\ndef flag() -> int:\n    return True\n",
            set(),
            [],
            id="returns no exit reaches",
        ),
        pytest.param(
            "import sys\n\nSTALE = 3\n\ndef held() -> int:\n    STALE = 9\n    return STALE\n\n"
            "def stop() -> None:\n    sys.exit(STALE)\n",
            {3},
            [],
            id="a name one function binds and another reads as the module's",
        ),
        pytest.param(
            "import sys\n\nSTALE = 3\n\ndef stop[STALE]() -> None:\n    sys.exit(STALE)\n",
            set(),
            [(6, "STALE")],
            id="a name its function's type parameter binds",
        ),
        pytest.param(
            "import sys\n\nSTALE = 3\n\nclass Holder[*STALE]:\n    def stop(self) -> None:\n        sys.exit(STALE)\n",
            set(),
            [(7, "STALE")],
            id="a name its class's type parameter binds",
        ),
        pytest.param(
            "import sys\n\nSTALE = 3\n\ndef stop[**STALE](code: int = sys.exit(STALE)) -> None:\n    pass\n",
            {3},
            [],
            id="a default, which runs outside its function's type parameters",
        ),
        pytest.param(
            "import sys\n\nSTALE = 3\n\ndef stop[*STALE](*, code: int = sys.exit(STALE)) -> None:\n    pass\n",
            {3},
            [],
            id="a keyword-only default, which runs outside them too",
        ),
        pytest.param(
            "import sys\n\nSTALE = 3\n\n@sys.exit(STALE)\ndef stop[STALE]() -> None:\n    pass\n",
            {3},
            [],
            id="a decorator, which runs outside them too",
        ),
    ],
)
def test_exit_codes_reads_returns_conditionals_and_each_function_s_own_names(
    script: str, codes: set[int], unread: list[tuple[int, str]]
) -> None:
    # A name a function binds itself, a type parameter included, is not the module's constant, so its code is
    # unread; it was read as no code with nothing unread. A function no exit reaches gives no code, whatever it
    # returns.
    assert skill_inventory.exit_codes(ast.parse(script), reads=every_module) == (codes, unread)


def test_exit_codes_leaves_a_constant_a_type_statement_binds_again_unread() -> None:
    script = "import sys\n\nSTALE = 3\ntype STALE = int\n\ndef stop() -> None:\n    sys.exit(STALE)\n"
    assert skill_inventory.exit_codes(ast.parse(script)) == (set(), [(7, "STALE")])


@pytest.mark.parametrize(
    ("script", "function"),
    [
        pytest.param("import sys\n(sys.exit if quiet else print)(3)\n", "sys.exit", id="an if"),
        pytest.param("import sys\n(sys.exit or print)(3)\n", "sys.exit", id="an or"),
        pytest.param("import sys\n(leave := sys.exit)(3)\n", "sys.exit", id="an assignment expression"),
        pytest.param("import sys\n[sys.exit][0](3)\n", "sys.exit", id="a subscript of a literal list"),
        pytest.param("import sys\n{'x': sys.exit}['x'](3)\n", "sys.exit", id="a subscript of a dict"),
        pytest.param("import sys\n(s := sys).exit(3)\n", "sys", id="an attribute of a walrus's value"),
    ],
)
def test_an_exit_call_whose_function_a_value_chooses_is_unread_never_no_exit(script: str, function: str) -> None:
    # Its function's dotted name was "", so the call was skipped and the code it exits with left out. The exit, or
    # its module, is named where the value takes it, since the reader follows no value to its call.
    assert skill_inventory.exit_codes(ast.parse(script)) == (set(), [(2, function)])


def test_an_exit_call_its_function_names_directly_is_read_and_another_call_is_no_exit() -> None:
    assert skill_inventory.exit_codes(ast.parse("import sys\n(sys.exit)(3)\nprint(4)\n")) == ({3}, [])


def test_a_string_a_call_whose_function_a_value_chooses_takes_is_a_line_it_may_print() -> None:
    # A print chosen by a value was read as no print, so the line it prints was never compared with the Markdown;
    # a call that names no printing function prints nothing.
    for script in ('(print if quiet else log)("READY x")\n', '[print][0]("READY x")\n', 'print("READY x")\n'):
        assert skill_inventory.python_facts(script).lines == {"READY": 1}, script
    assert skill_inventory.python_facts('log("READY x")\n').lines == {}


def test_a_listed_string_a_call_whose_function_a_value_chooses_takes_is_a_line_it_may_print() -> None:
    # A list a call takes is printed only when the call may print, which a call a value chooses may.
    assert skill_inventory.python_facts('(print if quiet else log)(["READY x"])\n').lines == {"READY": 1}
    assert skill_inventory.python_facts('log(["READY x"])\n').lines == {}


@pytest.mark.parametrize(
    ("script", "codes"),
    [
        pytest.param("import sys\nsys.exit(-1)\n", {-1}, id="an exit call"),
        pytest.param("from console import run_main\ndef main():\n    return -1\nrun_main(main)\n", {-1}, id="a return"),
        pytest.param("import sys\nSTALE = -1\nsys.exit(STALE)\n", {-1}, id="a constant"),
        pytest.param("import sys\nsys.exit(1)\n", {1}, id="a positive literal"),
    ],
)
def test_a_negative_literal_exit_is_read_as_the_code_it_is(script: str, codes: set[int]) -> None:
    # A minus before an int literal is an ast.UnaryOp, which was read as no code at all.
    assert skill_inventory.exit_codes(ast.parse(script), reads=every_module) == (codes, [])


def test_a_constant_off_the_script_s_own_class_is_unread_whatever_module_shares_its_name() -> None:
    # The script's own class was read as a module of its name, so a module the locator found by that name gave the
    # exit its constant.
    found = exit_constants.read(ast.parse("STALE = 0\n"), {})

    def locate(dotted: str) -> exit_constants.ModuleConstants | None:
        return found if dotted == "Codes" else None

    own = "import sys\nclass Codes:\n    STALE = 4\nsys.exit(Codes.STALE)\n"
    assert skill_inventory.exit_codes(ast.parse(own), locate, every_module) == (set(), [(4, "Codes.STALE")])
    imported = "import sys\nimport Codes\nsys.exit(Codes.STALE)\n"
    assert skill_inventory.exit_codes(ast.parse(imported), locate, every_module) == ({0}, [])


@pytest.mark.parametrize(
    ("script", "suffix"),
    [
        pytest.param('#!/usr/bin/env bash\nrc=3\nexit "$rc"\n', ".sh", id="a Bash variable"),
        pytest.param("exit $((1 + 2))\n", ".sh", id="a Bash arithmetic expansion"),
        pytest.param("exit -1\n", ".sh", id="a Bash word that is no whole number"),
        pytest.param("$rc = 3\nexit $rc\n", ".ps1", id="a PowerShell variable"),
        pytest.param("exit ($rc + 1)\n", ".ps1", id="a PowerShell expression"),
        pytest.param("exit -1\n", ".ps1", id="a PowerShell negative number"),
        # PowerShell's keywords ignore case, and its exit takes any expression, so each of these exits with a code the
        # reader cannot settle: each is an unread exit, never a code and never no exit.
        pytest.param("$rc = 3\nExit $rc\n", ".ps1", id="a PowerShell exit in another case"),
        pytest.param("EXIT $LASTEXITCODE\n", ".ps1", id="a PowerShell exit in capitals"),
        pytest.param("exit 0x3\n", ".ps1", id="a PowerShell hexadecimal number"),
        pytest.param("exit rc\n", ".ps1", id="a PowerShell bare word"),
        pytest.param("exit {3}\n", ".ps1", id="a PowerShell script block"),
        pytest.param("exit 3.5\n", ".ps1", id="a PowerShell fraction"),
        pytest.param("exit\x0c$rc\n", ".ps1", id="a PowerShell variable after a form feed"),
    ],
)
def test_a_shell_exit_whose_code_is_no_digits_is_unread_never_no_exit(script: str, suffix: str) -> None:
    # The shell readers kept an exit only when its word was digits, so a stated code it gives was a false
    # EXIT_MISMATCH.
    facts = skill_inventory.shell_facts(script, suffix)
    assert facts.codes == {0}
    assert [line for line, _ in facts.unread] == [script.count("\n")]


@pytest.mark.parametrize(
    ("script", "unread"),
    [
        # Under errexit, any command that fails ends the script with its own status.
        pytest.param("set -euo pipefail\necho ok\n", [(1, "set -euo pipefail")], id="set -euo"),
        pytest.param("set -e\necho ok\n", [(1, "set -e")], id="set -e"),
        pytest.param("set -x -e\necho ok\n", [(1, "set -x -e")], id="set -e after another option"),
        pytest.param("set -o errexit\necho ok\n", [(1, "set -o errexit")], id="set -o errexit"),
        pytest.param("set -o pipefail -o errexit\necho ok\n", [(1, "set -o pipefail -o errexit")], id="a second -o"),
        pytest.param("shopt -s -o errexit\necho ok\n", [(1, "shopt -s -o errexit")], id="shopt -s -o"),
        pytest.param("shopt -so errexit\necho ok\n", [(1, "shopt -so errexit")], id="shopt -so"),
        pytest.param("builtin set -e\necho ok\n", [(1, "builtin set -e")], id="behind builtin"),
        pytest.param("#!/bin/bash -e\necho ok\n", [(1, "#!/bin/bash -e")], id="a shebang's -e"),
        pytest.param("#!/usr/bin/env -S bash -eu\necho ok\n", [(1, "#!/usr/bin/env -S bash -eu")], id="env -S"),
        pytest.param("#!/bin/bash -o errexit\necho ok\n", [(1, "#!/bin/bash -o errexit")], id="a shebang's -o"),
        # A bare exit exits with the last command's status.
        pytest.param("if a; then\n  exit\nfi\necho ok\n", [(2, "exit")], id="a bare exit"),
        # exec runs the program in the script's place, which exits with codes the scan does not read; an exec at the
        # end is recorded once.
        pytest.param("exec python3 x.py\n", [(1, "exec python3 x.py")], id="an exec at the end"),
        pytest.param("exec -a name prog arg\necho ok\n", [(1, "exec -a name prog arg")], id="an exec with -a"),
        pytest.param(
            'here="$(dirname "$0")"\nexec python3 "$here/lib/plan.py" "$@"\n',
            [(2, 'exec python3 "$here/lib/plan.py" "$@"')],
            id="an exec as written",
        ),
        # The script exits with its last command's status, read where it is written: a branch's last command, and
        # a group's or a subshell's.
        pytest.param('echo a\nmain "$@"\n', [(2, 'main "$@"')], id="a program at the end"),
        pytest.param("false\n", [(1, "false")], id="false, never read as a code"),
        pytest.param("if a\nthen\n  run\nelse\n  echo ok\nfi\n", [(3, "run")], id="an if's branch"),
        pytest.param("if a; then echo ok; elif b; then run; fi\n", [(1, "run")], id="an elif's branch"),
        pytest.param("case $1 in\n  a) run ;;\n  *) echo ok ;;\nesac\n", [(2, "run")], id="a case's branch"),
        pytest.param("{ echo a; run; }\n", [(1, "run")], id="a group"),
        pytest.param("(\n  run --now\n)\n", [(2, "run --now")], id="a subshell"),
        pytest.param("echo a\nwhile read l; do echo $l; done\n", [(2, "<the script's end: a while loop>")], id="while"),
        pytest.param("for f in a b\ndo\n  echo $f\ndone\n", [(1, "<the script's end: a for loop>")], id="for"),
        pytest.param("(( n > 1 ))\n", [(1, "<the script's end: an arithmetic command>")], id="arithmetic"),
        pytest.param("echo a\nfind . | sort\n", [(2, "<the script's end: a pipeline>")], id="a pipeline"),
        pytest.param("! grep -q x f\n", [(1, "<the script's end: a pipeline>")], id="a negation"),
        pytest.param("test -f x && echo ok\n", [(1, "<the script's end: an && or || list>")], id="an and list"),
        pytest.param("x=$(run)\n", [(1, "<the script's end: an assignment's command substitution>")], id="x=$(run)"),
        # An end whose first command is compound is read at that command's first word, not at a later part's line.
        pytest.param(
            "echo ok\nif a; then b; fi &&\n  c\n",
            [(2, "<the script's end: an && or || list>")],
            id="a list after an if",
        ),
        pytest.param(
            "echo ok\ncase $1 in a) b ;; esac |\n  sort\n", [(2, "<the script's end: a pipeline>")], id="a case piped"
        ),
        pytest.param(
            "echo ok\n{ a; } ||\n  b\n", [(2, "<the script's end: an && or || list>")], id="a list after a group"
        ),
        pytest.param("echo ok\n( a ) |\n  b\n", [(2, "<the script's end: a pipeline>")], id="a subshell piped"),
        # A function's definition is a command with a line of its own, where the end starts.
        pytest.param(
            "echo ok\nf() { :; } &&\n  b\n",
            [(2, "<the script's end: an && or || list>")],
            id="a list after a function's definition",
        ),
        pytest.param(
            "echo ok\nf() { :; } |\n  b\n", [(2, "<the script's end: a pipeline>")], id="a function's definition piped"
        ),
        # Read at the condition, which comes before the body.
        pytest.param(
            "echo ok\nif a\nthen b; fi &&\n  c\n",
            [(2, "<the script's end: an && or || list>")],
            id="a list after an if whose body is on a later line",
        ),
        pytest.param(
            "echo ok\nwhile a\ndo b; done\n",
            [(2, "<the script's end: a while loop>")],
            id="a loop whose body is on a later line",
        ),
        pytest.param("if a; then echo a; else run; fi\n", [(1, "run")], id="an else that ends on a command"),
        pytest.param('echo ok\n"$tool" run\n', [(2, '"$tool" run')], id="a program the text does not settle"),
        # The shebang's options run up to the first word that is none; a shell named without a folder is a shell.
        pytest.param("#!/bin/bash -e extra\necho ok\n", [(1, "#!/bin/bash -e extra")], id="a shebang's word after -e"),
        pytest.param("#!sh -e\necho ok\n", [(1, "#!sh -e")], id="a shebang's shell with no folder"),
    ],
)
def test_a_bash_exit_whose_code_comes_from_elsewhere_is_unread(script: str, unread: list[tuple[int, str]]) -> None:
    # Each was read as no exit, or a bare exit as 0, so a code the script exits with was a false EXIT_MISMATCH.
    assert skill_inventory.bash_facts(script).unread == unread


def test_the_skill_names_every_script_end_the_inventory_prints() -> None:
    # SKILL.md named only the pipeline form of `<the script's end: ...>`, so the agent met the others unexplained.
    # Each end below is one script_end and simple_end print; the UNREAD_EXIT entry of the rules SKILL.md has the agent
    # read, references/judgment.md, names what each is.
    ends = [
        "run | sort\n",
        "! run\n",
        "a && b\n",
        "a || b\n",
        "while a; do b; done\n",
        "until a; do b; done\n",
        "for x in a; do b; done\n",
        "for ((i = 0; i < 1; i++)); do b; done\n",
        "select x in a; do b; done\n",
        "(( x ))\n",
        "x=$(run)\n",
    ]
    lines = (SCRIPT.parents[1] / "references" / "judgment.md").read_text(encoding="utf-8").splitlines()
    entry = next(line for line in lines if line.startswith("- `UNREAD_EXIT "))
    printed = set()
    for script in ends:
        [(_, written)] = skill_inventory.bash_facts(script).unread
        match = re.fullmatch(r"<the script's end: (.+)>", written)
        assert match, written
        printed.add(match.group(1))
    assert printed == {
        "a pipeline",
        "an && or || list",
        "a while loop",
        "an until loop",
        "a for loop",
        "a select loop",
        "an arithmetic command",
        "an assignment's command substitution",
    }
    assert sorted(what for what in printed if what not in entry) == []


ERREXIT_COMMAND = '```bash\nbash -e "${CLAUDE_SKILL_DIR}/scripts/check.sh"\n```\n'


def errexit_skill(tmp_path: Path) -> tuple[Path, Path, list[tuple[Path, list[str]]]]:
    """A skill whose SKILL.md starts scripts/check.sh with `bash -e`, the script not yet written: the folder, the
    script's path, and the Markdown as errexit_starts takes it."""
    skill = tmp_path / "alpha"
    (skill / "scripts").mkdir(parents=True)
    text = "---\nname: alpha\n---\n" + ERREXIT_COMMAND
    write(skill / "SKILL.md", text)
    return skill, skill / "scripts" / "check.sh", [(skill / "SKILL.md", text.splitlines())]


def test_errexit_starts_names_a_script_among_found_that_a_command_starts_with_errexit(tmp_path: Path) -> None:
    # The control for the skips below: each of them gives the same script among `found` and expects nothing.
    skill, script, markdown = errexit_skill(tmp_path)
    write(script, "exit 0\n")
    found = [skill_inventory.opened_path(script)]
    assert skill_inventory.errexit_starts(skill, None, markdown, found) == [
        (found[0], "<started with errexit: SKILL.md line 5>")
    ]


def test_errexit_starts_passes_over_a_script_no_file_holds_even_among_found(tmp_path: Path) -> None:
    skill, script, markdown = errexit_skill(tmp_path)
    assert skill_inventory.errexit_starts(skill, None, markdown, [skill_inventory.opened_path(script)]) == []


def test_errexit_starts_passes_over_a_script_not_among_found(tmp_path: Path) -> None:
    skill, script, markdown = errexit_skill(tmp_path)
    write(script, "exit 0\n")
    assert skill_inventory.errexit_starts(skill, None, markdown, []) == []


@LINKABLE
def test_errexit_starts_passes_over_a_script_a_link_leads_out_of_the_folder_even_among_found(tmp_path: Path) -> None:
    # The skill's reader never reads through such a link, so the script is passed over as command_scripts passes it.
    skill, script, markdown = errexit_skill(tmp_path)
    write(tmp_path / "outside" / "check.sh", "exit 0\n")
    script.symlink_to(tmp_path / "outside" / "check.sh")
    assert skill_inventory.errexit_starts(skill, None, markdown, [skill_inventory.opened_path(script)]) == []


def test_errexit_starts_reads_each_command_past_one_it_passes_over(tmp_path: Path) -> None:
    # A script no file holds, a shell given no option, and one given no errexit are each passed over, and the command
    # after them is still read.
    skill, script, _ = errexit_skill(tmp_path)
    write(script, "exit 0\n")
    text = (
        "---\nname: alpha\n---\n```bash\n"
        'bash -e "${CLAUDE_SKILL_DIR}/scripts/gone.sh"\n'
        'bash "${CLAUDE_SKILL_DIR}/scripts/check.sh"\n'
        'bash -x "${CLAUDE_SKILL_DIR}/scripts/check.sh"\n'
        'bash -e "${CLAUDE_SKILL_DIR}/scripts/check.sh"\n```\n'
    )
    write(skill / "SKILL.md", text)
    found = [skill_inventory.opened_path(script)]
    started = skill_inventory.errexit_starts(skill, None, [(skill / "SKILL.md", text.splitlines())], found)
    assert started == [(found[0], "<started with errexit: SKILL.md line 8>")]


@LINKABLE
def test_command_scripts_reads_each_command_past_a_script_it_passes_over(tmp_path: Path) -> None:
    skill, _, _ = errexit_skill(tmp_path)
    write(tmp_path / "outside" / "out.sh", "exit 0\n")
    (skill / "scripts" / "out.sh").symlink_to(tmp_path / "outside" / "out.sh")
    text = (
        "---\nname: alpha\n---\n```bash\n"
        'bash "${CLAUDE_SKILL_DIR}/scripts/out.sh"\nbash "${CLAUDE_SKILL_DIR}/scripts/gone.sh"\n```\n'
    )
    write(skill / "SKILL.md", text)
    found, missing, unread = skill_inventory.command_scripts(skill, None, [(skill / "SKILL.md", text.splitlines())])
    assert (found, missing, unread) == (
        [],
        ["SCRIPT_MISSING " + (skill / "SKILL.md").as_posix() + " 6 ${CLAUDE_SKILL_DIR}/scripts/gone.sh"],
        [],
    )


def test_a_script_named_from_the_repository_root_keeps_its_name_as_written(tmp_path: Path) -> None:
    # Only quotes are taken off the name, never a letter it starts with.
    lines = ["---", "name: alpha", "---", "```bash", "python -B Xtools/check.py", "```"]
    names = skill_inventory.command_script_names(
        tmp_path / "alpha", tmp_path, [(tmp_path / "alpha" / "SKILL.md", lines)]
    )
    assert [(text, script) for *_, text, script in names] == [("Xtools/check.py", tmp_path / "Xtools" / "check.py")]


def test_errexit_starts_labels_a_command_in_markdown_outside_the_folder_by_its_full_path(tmp_path: Path) -> None:
    skill, script, _ = errexit_skill(tmp_path)
    write(script, "exit 0\n")
    shared = tmp_path / "shared" / "guide.md"
    write(shared, "Run it:\n\n" + ERREXIT_COMMAND)
    found = [skill_inventory.opened_path(script)]
    started = skill_inventory.errexit_starts(
        skill, None, [(shared, shared.read_text(encoding="utf-8").splitlines())], found
    )
    assert started == [(found[0], f"<started with errexit: {shared.as_posix()} line 4>")]


@pytest.mark.parametrize(
    "script",
    [
        pytest.param("set -u\necho ok\n", id="set -u"),
        pytest.param("set +e\necho ok\n", id="set +e"),
        pytest.param("set -- -e\necho ok\n", id="set -- -e"),
        pytest.param("set -o pipefail\necho ok\n", id="set -o pipefail"),
        pytest.param("shopt -s nullglob\necho ok\n", id="shopt -s"),
        pytest.param("shopt -u -o errexit\necho ok\n", id="shopt -u -o errexit"),
        pytest.param("#!/bin/bash\necho ok\n", id="a shebang without -e"),
        pytest.param("#!/usr/bin/python3 -e\necho ok\n", id="a shebang of no shell"),
        pytest.param("#!/bin/bash --norc\necho ok\n", id="a shebang's long option"),
        pytest.param("exec >log 2>&1\necho ok\n", id="an exec of redirections alone"),
        pytest.param("exec 3>&1\necho ok\n", id="an exec of a descriptor"),
        pytest.param("echo ok\nexec 3>&1\n", id="an exec of a descriptor at the end"),
        pytest.param("echo ok\nexec >log 2>&1\n", id="an exec of redirections alone at the end"),
        pytest.param("", id="an empty script"),
        pytest.param("# only a comment\n", id="a comment alone"),
        pytest.param('say() { echo "$1"; }\n', id="a function's definition"),
        pytest.param("echo ok\n", id="echo"),
        pytest.param("printf '%s\\n' ok\n", id="printf"),
        pytest.param("true\n", id="true"),
        pytest.param(":\n", id="the null command"),
        pytest.param("x=1\n", id="an assignment"),
        pytest.param("exit 3\n", id="an exit read as its code"),
        pytest.param("if grep -q stale plan.md; then echo STALE; exit 3; fi\n", id="an if whose branch exits"),
        pytest.param("case $1 in\n  a) exit 3 ;;\nesac\n", id="a case whose branch exits"),
        pytest.param("if a; then echo a; else echo b; fi\n", id="an if whose branches settle"),
        pytest.param("{ echo a; }\n", id="a group that settles"),
        pytest.param("run &\n", id="a command in the background"),
    ],
)
def test_a_bash_script_whose_exits_all_settle_records_nothing_unread(script: str) -> None:
    assert skill_inventory.bash_facts(script).unread == []


@pytest.mark.parametrize(
    ("script", "unread"),
    [
        pytest.param(
            "import argparse\nparser = argparse.ArgumentParser()\nparser.exit(3, 'stale')\n",
            [(3, "parser.exit(3, 'stale')")],
            id="argparse's exit",
        ),
        # A parser built in another module the script reaches, or a subclass's own self.exit, holds no import of
        # argparse, so an exit method is unread wherever it is called.
        pytest.param("def close(stack):\n    stack.exit(5)\n", [(2, "stack.exit(5)")], id="any receiver"),
        pytest.param(
            "class Parser(Base):\n    def stop(self):\n        self.exit(2)\n", [(3, "self.exit(2)")], id="self.exit"
        ),
        *(
            pytest.param(f"import os\nos.{name}('x', ['x'])\n", [(2, f"os.{name}('x', ['x'])")], id=f"os.{name}")
            for name in ("execl", "execle", "execlp", "execlpe", "execv", "execve", "execvp", "execvpe")
        ),
        pytest.param("from os import execvp as run\nrun('x', ['x'])\n", [(2, "run('x', ['x'])")], id="an exec alias"),
    ],
)
def test_a_python_exit_whose_code_comes_from_elsewhere_is_unread(script: str, unread: list[tuple[int, str]]) -> None:
    # A method named exit was read as no exit, and os.exec* too, though the process becomes the program it starts.
    assert skill_inventory.exit_codes(ast.parse(script)) == (set(), unread)


@pytest.mark.parametrize(
    ("script", "unread"),
    [
        pytest.param("import sys\nsys.exit(3)\n", [], id="an exit call"),
        pytest.param("def close(smtp):\n    smtp.quit(5)\n", [], id="another method"),
        pytest.param("import os\nos.execute = 1\nos.getcwd()\n", [], id="another os call"),
        # A receiver already recorded unread is not recorded again at the call: each exit gets one record.
        pytest.param("import click\n\ndef stop(ctx):\n    click.exit(3)\n", [(1, "click")], id="an unread import"),
        pytest.param("import sys\nsystem = sys\nsystem.exit(3)\n", [(2, "sys")], id="a module bound to a name"),
    ],
)
def test_a_python_exit_method_on_a_receiver_already_unread_is_recorded_once(
    script: str, unread: list[tuple[int, str]]
) -> None:
    assert skill_inventory.exit_codes(ast.parse(script))[1] == unread


@pytest.mark.parametrize("suffix", [".sh", ".ps1"])
def test_a_shell_exit_given_digits_is_read_and_unread_nothing(suffix: str) -> None:
    facts = skill_inventory.shell_facts("exit 3\n", suffix)
    assert (facts.codes, facts.unread) == ({0, 3}, [])


@pytest.mark.parametrize(
    "script",
    [
        "Exit 3\n",
        "EXIT 3; Write-Output done\n",
        "if ($x) { exit 3 } # done\n",
        # PowerShell reads any blank between the keyword and its argument, a no-break space and a vertical tab
        # among them.
        "exit\u00a03\n",
        "exit\x0b3\n",
    ],
)
def test_a_powershell_exit_given_digits_is_read_in_any_case_and_before_a_statement_s_end(script: str) -> None:
    facts = skill_inventory.shell_facts(script, ".ps1")
    assert (facts.codes, facts.unread) == ({0, 3}, [])


@pytest.mark.parametrize(
    "script",
    [
        "exit\n",
        "exit; Write-Output done\n",
        "if ($x) { exit }\n",
        "$exit = 3\n",
        "$p.ExitCode\n",
        "Stop-Exit 3\n",
        # A cmdlet whose name starts with exit, and a scoped variable named exit, are no exit keyword.
        "Exit-PSSession\n",
        "Exit-PSHostProcess\n",
        "$global:exit = 3\n",
        "$script:exit 3\n",
    ],
)
def test_a_powershell_exit_given_no_code_or_a_name_that_holds_exit_is_neither_a_code_nor_unread(script: str) -> None:
    facts = skill_inventory.shell_facts(script, ".ps1")
    assert (facts.codes, facts.unread) == ({0}, [])


@pytest.mark.parametrize(
    "script",
    [
        # The issue's script: under the Stop preference a cmdlet that fails ends the script, which pwsh exits 1 for.
        pytest.param(
            "$ErrorActionPreference = 'Stop'\nGet-Content -Path package-lock.json | Out-Null\nexit 0\n",
            id="the issue's",
        ),
        pytest.param('$ErrorActionPreference = "Stop"\n', id="double quotes"),
        pytest.param("$ErrorActionPreference='stop'\n", id="no blanks, any case"),
        pytest.param("$global:ERRORACTIONPREFERENCE = 'Stop'\n", id="a scope"),
        pytest.param("${ErrorActionPreference} = 'Stop'\n", id="braces"),
        pytest.param(
            "$ErrorActionPreference = [System.Management.Automation.ActionPreference]::Stop\n", id="the enum's member"
        ),
        pytest.param("$ErrorActionPreference = 1\n", id="Stop's number"),
        pytest.param("Set-Location $Here; $ErrorActionPreference = 'Stop'\n", id="after a semicolon"),
        # Inquire fails under -NonInteractive, and a value only running settles may be Stop.
        pytest.param("$ErrorActionPreference = 'Inquire'\n", id="Inquire"),
        pytest.param("$ErrorActionPreference = $Preference\n", id="a variable"),
        pytest.param("$ErrorActionPreference =\n    'Continue'\n", id="a value on the next line"),
        # One command's -ErrorAction Stop turns its error into a terminating one.
        pytest.param("Get-Content -Path x -ErrorAction Stop | Out-Null\n", id="-ErrorAction"),
        pytest.param("Get-Content x -ea:1\n", id="-ea: and Stop's number"),
        pytest.param("Get-Content x -ErrorA 'Stop'\n", id="a prefix, quoted"),
        pytest.param("Get-Content x -EA $Preference\n", id="a variable's"),
        # A value no ActionPreference names or numbers, whole from its first character to its last, is one that may
        # be Stop, though it starts or ends with one that names a value that continues.
        pytest.param("Get-Content x -ea XIgnore\n", id="a name that starts with another"),
        pytest.param("Get-Content x -ea IgnoreX\n", id="a name that ends past another"),
        # throw ends the script with a terminating error where nothing catches it, and so does ThrowTerminatingError.
        pytest.param('throw "the lock is missing"\n', id="throw"),
        pytest.param("if (-not $x) { throw }\n", id="throw in a block"),
        pytest.param("param($Path = $(throw 'a path is required'))\n", id="throw a subexpression runs"),
        pytest.param("$Paths = @(throw 'no paths')\n", id="throw an array subexpression runs"),
        pytest.param("$v = $env:LOCK_PATH ?? $(throw 'no lock')\n", id="throw a subexpression runs after ??"),
        pytest.param("$v = $Ready ? 'go' : $(throw 'not ready')\n", id="throw a subexpression runs in a ternary"),
        pytest.param("Get-Item lock.json || $(throw 'missing')\n", id="throw a subexpression runs after ||"),
        pytest.param("$PSCmdlet.ThrowTerminatingError($record)\n", id="ThrowTerminatingError"),
        # Inside an advanced function ThrowTerminatingError ends only its statement, and pwsh runs on to exit 0; read
        # as ending the script, which reads more, never less.
        pytest.param(
            "function F { [CmdletBinding()] param() $PSCmdlet.ThrowTerminatingError($r) }\nF\n",
            id="ThrowTerminatingError in an advanced function",
        ),
        # Read where it is written, whatever catches it, as every Python script gets 1 though it catches every
        # exception: a try's catch and a trap that continue are not followed.
        pytest.param("try { throw 'x' } catch { Write-Output 'MISSING' }\n", id="throw a try catches"),
        pytest.param(
            "try {\n    Get-Content x -ErrorAction Stop\n} catch {\n    exit 0\n}\n", id="-ErrorAction a try catches"
        ),
        pytest.param("trap { continue }\n$ErrorActionPreference = 'Stop'\n", id="the preference under a trap"),
    ],
)
def test_a_powershell_terminating_error_exits_with_the_code_pwsh_gives_it(script: str) -> None:
    # Only the exit statements were read, so a stated 1 for a terminating error was a false EXIT_MISMATCH.
    facts = skill_inventory.shell_facts(script, ".ps1")
    assert (facts.codes, facts.unread) == ({0, 1}, [])


@pytest.mark.parametrize("folded", ["\u017f", "\u212a", "\u0131", "\u0130"])
def test_an_error_action_parameter_is_spelled_in_ascii(folded: str) -> None:
    # pwsh reads no letter that only folds to an ASCII one as part of the parameter's name.
    assert skill_inventory.POWERSHELL_ERROR_ACTION.search(" -ErrorAction Stop")
    assert not skill_inventory.POWERSHELL_ERROR_ACTION.search(f" -ErrorA{folded}tion Stop")


@pytest.mark.parametrize(
    "script",
    [
        # A preference under which a failing command does not end the script, by name or number.
        "$ErrorActionPreference = 'Continue'\n",
        "$ErrorActionPreference = 'SilentlyContinue'\n",
        "$ErrorActionPreference = [System.Management.Automation.ActionPreference]::Ignore\n",
        "$ErrorActionPreference = 0\n",
        "Get-Content x -ErrorAction SilentlyContinue\n",
        "Get-Content x -ea 0\n",
        "Get-Content x -EA:Ignore\n",
        "Get-Content x -ErrorAction 'Continue'\n",
        "Get-Content x -ea 4\n",
        "Get-Content x -ea 2\n",
        # A value ends where its statement or its block does, or at a pipe or a comma.
        "Get-Content x -ea 0; Write-Output y\n",
        "Invoke-Command { Get-Content x -ea Ignore}\n",
        "Get-Content x -ea Ignore| Out-Null\n",
        "Get-Content x, y -ea:SilentlyContinue,\n",
        "if (Get-Content x -ea 0) { Write-Output y }\n",
        # A command whose name ends in -ea takes no -ea parameter there.
        "Get-ea Stop\n",
        # The preference read, compared, or written in a comment or a string sets nothing.
        "if ($ErrorActionPreference -eq 'Stop') { Write-Output 'strict' }\n",
        "# $ErrorActionPreference = 'Stop'\n",
        "Write-Output '$ErrorActionPreference = 1 and -ErrorAction Stop'\n",
        # A native command's failure is an error only under the Stop preference, which pwsh shows by exiting 0.
        "$PSNativeCommandUseErrorActionPreference = $true\n",
        # Another parameter, and a word that holds throw, are neither.
        "Get-Content x -ErrorVariable Stop\n",
        "Get-Thing -ErrorAppendix Stop\n",
        "Write-Output a `\nthrow\n",
        "$t = @{ throw = 3 }\n",
        "Write-Output throw\n",
        "Invoke-Throw\n",
        "$throw = 3\n",
        "# throw\n",
        # In parentheses, a pipe, or a return's pipeline, throw is a command name pwsh does not find, a
        # non-terminating error after which it runs on and exits 0.
        "$v = (throw 'x')\n",
        "Write-Output (throw 'x')\n",
        "Write-Output 1 | throw 'x'\n",
        "return throw 'x'\n",
        "Get-Item lock.json && throw 'present'\n",
        "Get-Item lock.json || throw 'missing'\n",
        # A bare throw after ?? or in a ternary's branch is a ParserError ("You must provide a value expression
        # following the '??' operator"): pwsh refuses the script before it runs, so no throw ends it. The
        # `$(throw ...)` that runs there is read, in the terminating-error test.
        "$v = $env:LOCK_PATH ?? throw 'no lock'\n",
        "$v = $Ready ? 'go' : throw 'not ready'\n",
    ],
)
def test_a_powershell_script_no_terminating_error_ends_gives_no_code_for_one(script: str) -> None:
    facts = skill_inventory.shell_facts(script, ".ps1")
    assert (facts.codes, facts.unread) == ({0}, [])


def test_python_trees_reads_each_python_script_past_a_shell_script_or_one_that_does_not_parse(
    tmp_path: Path,
) -> None:
    texts = {tmp_path / "a.sh": "exit 1\n", tmp_path / "b.py": "def (\n", tmp_path / "c.py": "C = 3\n"}
    found = skill_inventory.python_constants(skill_inventory.python_trees(texts))
    assert list(found) == [skill_inventory.opened_path(tmp_path / "c.py")]
    assert found[skill_inventory.opened_path(tmp_path / "c.py")].values == {"C": frozenset({3})}


def test_a_stated_code_no_script_exits_with_is_a_mismatch_unless_the_caller_says_an_exit_is_unread() -> None:
    lines = ["---", "name: alpha", "---", "It exits 3."]
    assert skill_inventory.stated_codes(Path("SKILL.md"), lines, set()) == ["EXIT_MISMATCH SKILL.md 4 3"]
    assert skill_inventory.stated_codes(Path("SKILL.md"), lines, set(), True) == ["EXIT_UNREAD SKILL.md 4 3"]


def test_the_scan_s_fence_readers_read_a_session_s_unfinished_command_on_through_the_lines_that_finish_it() -> None:
    # fence_reads and first_word_commands read a console session through session_commands, given the Bash grammar's
    # awaits_more, so a quoted path a command carries onto an unprompted line is the command's, never output's.
    lines = ["```console", '$ grep -c x "docs/a.md', 'docs/b.md"', "2", "```"]
    (fence,) = markdown_sections.find_fences(lines)
    assert skill_inventory.first_word_commands(fence, lines) == [(1, 'grep -c x "docs/a.md\ndocs/b.md"')]
    reads = skill_inventory.fence_reads(lines, 0)
    assert reads[1] == Counter({"docs/a.md": 1, "docs/b.md": 1})
    assert reads[2] == Counter()


def test_a_setting_is_read_only_in_a_sentence_that_names_a_subagent_as_the_doer_of_a_task() -> None:
    # A sentence that names a subagent only as what owns the setting, or under a negation, starts none on it; one that
    # gives a subagent a task does, whatever verb gives it.
    path = Path("SKILL.md")
    lines = [
        "A subagent's model is the one its `MODEL` line names, on sonnet by default.",
        "Never start a subagent on `MODEL` or on opus.",
        "Have a subagent review each file on haiku at high effort, on the model its `MODEL` line names.",
    ]
    assert skill_inventory.stated_settings([(path, lines)]) == [
        ("model", path, 3, "printed MODEL", False),
        ("model", path, 3, "haiku", True),
        ("effort", path, 3, "high", True),
    ]


def test_a_relayed_setting_is_a_code_span_whose_first_word_is_a_status_word_read_whole() -> None:
    # changed: a single-backtick reading took `MODEL` from inside the double-backtick span, whose first word is `run`.
    path = Path("SKILL.md")
    lines = ["Start the subagent with ``run `MODEL` here``.", "Start the subagent on `MODEL` and ``EFFORT x``."]
    assert skill_inventory.stated_settings([(path, lines)]) == [
        ("model", path, 2, "printed MODEL", False),
        ("effort", path, 2, "printed EFFORT", False),
    ]


@pytest.mark.parametrize(
    "line",
    [
        "Pass `Read it. Then go.` When a `MODEL` line names a role, start its subagent on that model.",
        # review-prs' review step, whose quoted prompt holds a sentence's end: a code span read within one sentence
        # paired the prompt's closing backtick with the next span's opening one, and missed `MODEL`.
        "Start one subagent of type `code-review-reviewer`, with exactly this prompt and nothing else: `Read <prompt "
        "file> and follow it exactly. It is your complete task.` When a `MODEL` line names that role, start its "
        "subagent on that model.",
    ],
)
def test_a_relayed_setting_s_span_is_read_on_the_whole_line_a_sentence_split_inside_a_span_holds(line: str) -> None:
    path = Path("SKILL.md")
    assert ("model", path, 1, "printed MODEL", False) in skill_inventory.stated_settings([(path, [line])])


@pytest.mark.parametrize(
    ("script", "unread"),
    [
        pytest.param("import sys\nsys.exit(len(errors))\n", "len(errors)", id="a call of another module's function"),
        pytest.param("import sys\nsys.exit(1 + 2)\n", "1 + 2", id="arithmetic"),
        pytest.param("import sys\nsys.exit(app.run())\n", "app.run()", id="a method call"),
        pytest.param("import sys\nsys.exit(*codes)\n", "*codes", id="a starred argument"),
        pytest.param("import sys\nsys.exit(CODES[0])\n", "CODES[0]", id="a subscript"),
        pytest.param("import sys\nsys.exit(rc or 3)\n", "rc or 3", id="an or"),
        pytest.param("import sys\nfrom codes import STALE\nsys.exit(-STALE)\n", "-STALE", id="minus a name unread"),
        pytest.param("import sys\nsys.exit(~3)\n", "~3", id="another unary operation"),
        pytest.param(
            "from console import run_main\nrun_main(main)\ndef main():\n    return len(x)\n",
            "len(x)",
            id="a return run_main reads",
        ),
        pytest.param("raise SystemExit(len(errors))\n", "len(errors)", id="a raised SystemExit"),
    ],
)
def test_an_exit_whose_code_is_an_expression_the_reader_cannot_settle_is_unread_never_no_exit(
    script: str, unread: str
) -> None:
    # Only a literal or a name was read; any other expression was read as no exit at all, so a stated code it gives
    # was a false EXIT_MISMATCH.
    assert skill_inventory.exit_codes(ast.parse(script), reads=every_module) == (set(), [(script.count("\n"), unread)])


@pytest.mark.parametrize(
    ("script", "codes"),
    [
        pytest.param("import sys\nSTALE = 3\nsys.exit(-STALE)\n", {-3}, id="minus a constant"),
        pytest.param("import sys\nSTALE = 3\nsys.exit(+STALE)\n", {3}, id="plus a constant"),
        pytest.param("import sys\ndef main():\n    return 3\nsys.exit(main())\n", {3}, id="an own function's return"),
        pytest.param("def main():\n    return 3\nraise SystemExit(main())\n", {3}, id="a raised own function's"),
        pytest.param(
            "import sys\ndef run():\n    return 4\ndef main():\n    return run()\nsys.exit(main())\n",
            {4},
            id="through another own function",
        ),
        pytest.param(
            "import sys\ndef main():\n    return 3 if x else helper()\ndef helper():\n    return 5\nsys.exit(main())\n",
            {3, 5},
            id="through a conditional into another function",
        ),
        pytest.param("import sys\ndef main():\n    return main()\nsys.exit(main())\n", set(), id="a recursion"),
        pytest.param("import sys\ndef main():\n    pass\nsys.exit(main())\n", set(), id="a function returning none"),
        pytest.param("import sys\nsys.exit(f'failed: {x}')\n", {1}, id="a formatted message"),
    ],
)
def test_an_exit_code_an_own_function_returns_or_a_sign_on_a_constant_gives_is_read(
    script: str, codes: set[int]
) -> None:
    # A call of the module's own function, such as sys.exit(main()), the most common way a script exits, is read
    # through the function's returns, never as unread; a sign before a constant, and a message an f-string formats,
    # were read as no exit.
    assert skill_inventory.exit_codes(ast.parse(script)) == (codes, [])


def test_a_method_an_own_class_defines_is_not_followed_by_a_bare_call_of_its_name() -> None:
    script = "import sys\nclass App:\n    def main(self):\n        return 3\nsys.exit(main())\n"
    assert skill_inventory.exit_codes(ast.parse(script)) == (set(), [(5, "main()")])


@pytest.mark.parametrize(
    ("script", "unread"),
    [
        pytest.param("import sys\nleave = sys.exit\nleave(3)\n", [(2, "sys.exit")], id="a bound name"),
        pytest.param("import sys\nleave: object = sys.exit\nleave(3)\n", [(2, "sys.exit")], id="an annotated binding"),
        pytest.param(
            "import sys\nfirst = sys.exit\nleave = first\nleave(3)\n",
            [(2, "sys.exit")],
            id="a name bound to a bound name",
        ),
        pytest.param(
            "import sys\ndef stop():\n    leave = sys.exit\n    leave(3)\n",
            [(3, "sys.exit")],
            id="a name a function binds",
        ),
        pytest.param("import sys\nleave = sys.exit\n", [(2, "sys.exit")], id="a name bound and never called"),
        pytest.param("import sys\ngetattr(sys, 'exit')(3)\n", [(2, "sys")], id="a getattr of a constant name"),
        pytest.param("import sys\ngetattr(sys, name)(3)\n", [(2, "sys")], id="a getattr of a name"),
        pytest.param("import sys as s\ngetattr(s, name)(3)\n", [(2, "s")], id="of an imported alias"),
        pytest.param("import sys\nsystem = sys\nsystem.exit(3)\n", [(2, "sys")], id="a module bound to a name"),
        pytest.param("import functools, sys\nfunctools.partial(sys.exit, 3)()\n", [(2, "sys.exit")], id="a partial"),
        pytest.param(
            "from functools import partial\nimport sys\npartial(sys.exit)(3)\n",
            [(3, "sys.exit")],
            id="a partial given none",
        ),
        pytest.param(
            "import functools, sys\nleave = functools.partial(sys.exit)\nleave(3)\n",
            [(2, "sys.exit")],
            id="a bound partial",
        ),
        pytest.param(
            "import functools, sys\nleave = functools.partial(getattr(sys, 'exit'), 3)\nleave()\n",
            [(2, "sys")],
            id="a partial of a getattr",
        ),
        pytest.param(
            "import functools, sys\nleave = functools.partial(sys.exit if quiet else print)\nleave(3)\n",
            [(2, "sys.exit")],
            id="a partial of a chosen function",
        ),
        pytest.param(
            "import os\nfrom functools import partial\npartial(os._exit, status=3)()\n",
            [(3, "os._exit")],
            id="os._exit",
        ),
    ],
)
def test_an_exit_call_reached_through_a_name_getattr_or_partial_is_named_where_it_leaves_sight(
    script: str, unread: list[tuple[int, str]]
) -> None:
    # A call was an exit call only by the dotted name its imports resolve it to, so each of these was read as no exit;
    # then the reader followed each form to the exit call. It now reads an exit only where it is written, so the exit,
    # or its module, is named where a binding, a getattr, or a partial takes it out of sight.
    assert skill_inventory.exit_codes(ast.parse(script)) == (set(), unread)


@pytest.mark.parametrize(
    "script",
    [
        "leave = len\nleave(3)\n",
        "import sys\ngetattr(sys, 'argv')(3)\n",
        "getattr(parser, name)(3)\n",
        "handlers = {'q': print}\nhandlers['q'](3)\n",
        "import functools\nfunctools.partial(print, 3)()\n",
    ],
)
def test_a_call_no_name_getattr_or_partial_leads_to_an_exit_is_no_exit(script: str) -> None:
    assert skill_inventory.exit_codes(ast.parse(script)) == (set(), [])


@pytest.mark.parametrize(
    "script",
    [
        pytest.param('out = print\nout("READY x")\n', id="a bound name"),
        pytest.param('import sys\nwrite = sys.stdout.write\nwrite("READY x\\n")\n', id="a bound method"),
        pytest.param('import sys\ngetattr(sys.stdout, "write")("READY x\\n")\n', id="a getattr"),
        pytest.param('import functools\nfunctools.partial(print, "READY x")()\n', id="a partial given the line"),
        pytest.param('import functools\nout = functools.partial(print, end="")\nout("READY x")\n', id="a partial"),
    ],
)
def test_a_line_a_print_reached_through_a_name_getattr_or_partial_prints_is_read(script: str) -> None:
    # A print was read by its call's own name alone, so a line printed through any of these was never compared.
    assert list(skill_inventory.python_facts(script).lines) == ["READY"]


def test_a_line_a_call_no_name_getattr_or_partial_leads_to_a_print_takes_is_no_printed_line() -> None:
    for script in ('out = log\nout("READY x")\n', 'import functools\nfunctools.partial(log, "READY x")()\n'):
        assert skill_inventory.python_facts(script).lines == {}, script


@pytest.mark.parametrize(
    "script",
    [
        pytest.param('Write-Output "exit 3 now"\n', id="a double-quoted string"),
        pytest.param("Write-Output 'exit 3 now'\n", id="a single-quoted string"),
        pytest.param("Write-Output \u201cexit 3 now\u201d\n", id="a string in curly double quotes"),
        pytest.param("Write-Output \u2018exit 3 now\u2019\n", id="a string in curly single quotes"),
        pytest.param('Write-Output "say ""; exit 3"\n', id="a doubled quote inside a string"),
        pytest.param('Write-Output "say `"; exit 3"\n', id="an escaped quote inside a string"),
        pytest.param("Write-Output 'it''s; exit 3'\n", id="a doubled single quote inside a string"),
        pytest.param('$text = @"\nexit 3\n"@\n', id="an expandable here-string"),
        pytest.param("$text = @'\n{ exit 3 }\n'@\n", id="a literal here-string"),
        pytest.param("Get-Thing # exit 3\n", id="a trailing comment"),
        pytest.param("Get-Thing; # exit 3\n", id="a comment after a statement's end"),
        pytest.param("<# exit 3 #>\n", id="a block comment"),
        pytest.param("<#\nnotes\nexit 3\n#>\nGet-Thing\n", id="a block comment over lines"),
        pytest.param("Write-Output exit 3\n", id="an argument"),
        pytest.param("Write-Output `\n  exit 3\n", id="an argument on a continued line"),
        pytest.param("Get-Thing |\n  exit 3\n", id="a pipeline's next command"),
        pytest.param("$codes = @{ exit = 3 }\n", id="a hashtable key"),
        pytest.param('Write-Output "[Environment]::Exit(3)"\n', id="an exit method in a string"),
        pytest.param("Get-Thing # $host.SetShouldExit(3)\n", id="a host exit in a comment"),
    ],
)
def test_a_powershell_exit_in_a_string_a_comment_or_an_argument_is_no_exit(script: str) -> None:
    # A line was read with a regular expression that skipped only a line starting with `#`, so an exit anywhere else
    # on a line, in a string or a comment included, was read as a code the script exits with.
    facts = skill_inventory.shell_facts(script, ".ps1")
    assert (facts.codes, facts.unread) == ({0}, [])


@pytest.mark.parametrize(
    "script",
    [
        "exit 3 # done\n",
        "Get-Thing; exit 3\n",
        "<# note #> exit 3\n",
        "<#\nnote\n#>\nexit 3\n",
        '$a = "x"; exit 3\n',
        "if ($x) {\n    exit 3\n}\n",
        "$out = $(exit 3)\n",
        "Get-Thing && exit 3\n",
        "Get-Thing || exit 3\n",
        # A trailing || or && ends a pipeline, so the next line starts a statement; || read as a pipe dropped it.
        "Get-Thing ||\n  exit 3\n",
        "Get-Thing &&\n  exit 3\n",
        "Write-Output `\n  done\nexit 3\n",
        '$t = @"\ntext\n"@\nexit 3\n',
        "Write-Output it`'s; exit 3\n",
    ],
)
def test_a_powershell_exit_where_a_statement_starts_outside_strings_and_comments_is_read(script: str) -> None:
    facts = skill_inventory.shell_facts(script, ".ps1")
    assert (facts.codes, facts.unread) == ({0, 3}, [])


def test_a_powershell_exit_given_a_string_is_unread_as_written() -> None:
    facts = skill_inventory.shell_facts('$rc = 3\nexit "$rc"\n', ".ps1")
    assert (facts.codes, facts.unread) == ({0}, [(2, '"$rc"')])


def test_a_powershell_print_or_status_word_in_a_comment_is_neither_printed_nor_held() -> None:
    # The print reader read the same lines the exit reader did, so a comment's Write-Output example printed its word.
    for script in ('Get-Thing # Write-Output "READY x"\n', '<#\nWrite-Output "READY x"\n#>\n'):
        facts = skill_inventory.shell_facts(script, ".ps1")
        assert (facts.lines, facts.words) == ({}, set()), script
    facts = skill_inventory.shell_facts('Write-Output "READY x" # done\n', ".ps1")
    assert (facts.lines, facts.words) == ({"READY": 1}, {"READY"})


@pytest.mark.parametrize(
    "script",
    [
        "[Environment]::Exit(3)\n",
        "[System.Environment]::Exit(3)\n",
        "[environment]::exit( 3 )\n",
        "if ($bad) { [Environment]::Exit(3) }\n",
        "$host.SetShouldExit(3)\n",
        "$Host.SetShouldExit(3); return\n",
    ],
)
def test_a_powershell_call_that_ends_the_process_with_digits_exits_with_them(script: str) -> None:
    # Only the exit keyword was read as an exit, so a stated code such a call gives was a false EXIT_MISMATCH.
    facts = skill_inventory.shell_facts(script, ".ps1")
    assert (facts.codes, facts.unread) == ({0, 3}, [])


@pytest.mark.parametrize(
    ("script", "code"),
    [
        ("[Environment]::Exit($rc)\n", "$rc"),
        ("$host.SetShouldExit($LASTEXITCODE)\n", "$LASTEXITCODE"),
        ('[Environment]::Exit("3")\n', '"3"'),
        ("[Environment]::Exit(($rc))\n", "($rc"),
    ],
)
def test_a_powershell_call_that_ends_the_process_with_anything_but_digits_is_unread(script: str, code: str) -> None:
    facts = skill_inventory.shell_facts(script, ".ps1")
    assert (facts.codes, facts.unread) == ({0}, [(1, code)])


@pytest.mark.parametrize(
    ("script", "read"),
    [
        pytest.param("leave = leave\nleave(3)\n", (set(), []), id="a name bound to itself"),
        pytest.param("leave = [leave][0]\nleave(3)\n", (set(), []), id="a name a display of itself chooses"),
        pytest.param("import sys\ngetattr(sys)(3)\n", (set(), [(2, "sys")]), id="a getattr given no name"),
        pytest.param("import functools\nfunctools.partial(*calls)(3)\n", (set(), []), id="a partial of an unpacking"),
        pytest.param(
            "import sys\nfrom app import main\ndef main():\n    return 3\nsys.exit(main())\n",
            (set(), [(5, "main()")]),
            id="a function an import binds too",
        ),
        pytest.param(
            "import sys\ndef main():\n    def inner():\n        return 4\n    return 3\nsys.exit(main())\n",
            ({3}, []),
            id="a function's own returns, not its nested function's",
        ),
    ],
)
def test_the_exit_reader_ends_at_a_cycle_and_reads_no_form_it_cannot_follow(
    script: str, read: tuple[set[int], list[tuple[int, str]]]
) -> None:
    assert skill_inventory.exit_codes(ast.parse(script), reads=every_module) == read


@pytest.mark.parametrize(
    ("script", "read"),
    [
        pytest.param("[Environment]::Exit()\n", ({0}, [(1, "()")]), id="an exit call given nothing"),
        pytest.param('Write-Output "exit 3\n', ({0}, []), id="a string no quote closes"),
        pytest.param("<# exit 3\n", ({0}, []), id="a block comment nothing closes"),
        pytest.param('$t = @"\nexit 3\n', ({0}, []), id="a here-string nothing closes"),
        pytest.param("exit 3; exit 4\n", ({0, 3, 4}, []), id="two exits on a line"),
        pytest.param("exit $a; [Environment]::Exit($b)\n", ({0}, [(1, "$a"), (1, "$b")]), id="in order on a line"),
    ],
)
def test_the_powershell_reader_ends_at_an_unclosed_string_or_comment_and_reads_each_exit_on_a_line(
    script: str, read: tuple[set[int], list[tuple[int, str]]]
) -> None:
    facts = skill_inventory.shell_facts(script, ".ps1")
    assert (facts.codes, facts.unread) == read


def test_an_exit_call_reached_through_more_bindings_than_the_reader_follows_is_unread_never_an_error() -> None:
    # Each binding is a statement of its own, so the tree's depth bound does not hold the chain, and following it
    # recursed once per link. The exit reader follows no binding, so the exit is named where the first one takes it;
    # the print reader still follows the chain.
    links = "".join(f"leave{index + 1} = leave{index}\n" for index in range(400))
    script = f"import sys\nleave0 = sys.exit\n{links}leave400(3)\n"
    assert skill_inventory.exit_codes(ast.parse(script)) == (set(), [(2, "sys.exit")])
    printing = f"leave0 = print\n{links}leave400('READY x')\n"
    assert skill_inventory.python_facts(printing).lines == {"READY": printing.count("\n")}


def test_a_system_exit_subclass_whose_base_is_bound_past_the_bound_is_unread_never_an_error() -> None:
    # The class's base is reached through more bindings than the reader follows, so it is no exit class the reader
    # reads, and its base leaves sight; reading the bases raised past the bound. The exit reader follows no binding,
    # so SystemExit is named where the first one takes it.
    links = "".join(f"base{index + 1} = base{index}\n" for index in range(400))
    script = f"base0 = SystemExit\n{links}class Usage(base400):\n    pass\nraise Usage(3)\n"
    assert skill_inventory.exit_codes(ast.parse(script)) == (set(), [(1, "SystemExit")])


def test_an_exit_code_returned_through_more_own_functions_than_the_reader_follows_is_unread_never_an_error() -> None:
    functions = "".join(f"def step{index}():\n    return step{index + 1}()\n" for index in range(400))
    script = f"import sys\n{functions}def step400():\n    return 3\nsys.exit(step0())\n"
    codes, unread = skill_inventory.exit_codes(ast.parse(script))
    assert codes == set()
    assert len(unread) == 1
    assert re.fullmatch(r"step\d+\(\)", unread[0][1])


def test_a_question_asked_after_one_the_bound_ended_reads_its_chain_whole() -> None:
    # The bound's error left each unfinished reading as if finished, so a later call through a shorter part of the
    # same chain read as no exit. The exit reader follows no binding now; the print reader still does.
    links = "".join(f"leave{index + 1} = leave{index}\n" for index in range(400))
    script = f"leave0 = print\n{links}leave400('READY x')\nleave5('DONE y')\n"
    assert skill_inventory.python_facts(script).lines["DONE"] == script.count("\n")


def test_a_chain_of_subscripted_bindings_is_read_once_per_binding() -> None:
    # Each binding chooses between two subscripts of the next, so reading the chain anew at each choice takes time
    # that doubles with every link: 2 ** 40 readings here. The print reader follows the chain; the exit reader names
    # the exit where the display holds it.
    links = "".join(f"pick{index} = [pick{index + 1}[0], pick{index + 1}[1]]\n" for index in range(40))
    script = f"import sys\n{links}pick40 = [sys.exit, print]\npick0[0]('READY x')\n"
    last = script.count("\n")
    assert skill_inventory.exit_codes(ast.parse(script)) == (set(), [(last - 1, "sys.exit")])
    assert skill_inventory.python_facts(script).lines == {"READY": last}


def test_codes_an_own_function_returns_through_repeated_calls_are_read_once_each() -> None:
    # Each function returns the next one's codes from two calls, so codes kept once per call double with every link.
    functions = "".join(
        f"def step{index}():\n    return step{index + 1}() if x else step{index + 1}()\n" for index in range(60)
    )
    script = f"import sys\n{functions}def step60():\n    return 3\nsys.exit(step0())\n"
    assert skill_inventory.exit_codes(ast.parse(script)) == ({3}, [])


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        pytest.param(
            "import builtins, sys\nbuiltins.getattr(sys, 'exit')(3)\n", (set(), [(2, "sys")]), id="a constant name"
        ),
        pytest.param(
            "import builtins, sys\nbuiltins.getattr(sys, name)(3)\n", (set(), [(2, "sys")]), id="any other name"
        ),
        pytest.param(
            "import builtins, sys\nbuiltins.getattr(sys, 'argv')\n", (set(), []), id="a constant name no exit has"
        ),
    ],
)
def test_an_exit_call_reached_through_builtins_getattr_names_its_module_as_a_bare_getattr_does(
    script: str, expected: tuple[set[int], list[tuple[int, str]]]
) -> None:
    assert skill_inventory.exit_codes(ast.parse(script)) == expected


def test_a_line_a_print_reached_through_builtins_getattr_prints_is_read() -> None:
    script = 'import builtins, sys\nbuiltins.getattr(sys.stdout, "write")("READY x\\n")\n'
    assert list(skill_inventory.python_facts(script).lines) == ["READY"]


def test_an_exit_call_a_name_an_assignment_expression_binds_is_named_where_it_is_bound() -> None:
    script = "import sys\nif (stop := sys.exit):\n    stop(3)\n"
    assert skill_inventory.exit_codes(ast.parse(script)) == (set(), [(2, "sys.exit")])


@pytest.mark.parametrize(
    "script",
    [
        pytest.param('if (out := print):\n    out("READY x")\n', id="through the name it binds"),
        pytest.param('(out := print)("READY x")\n', id="through the expression itself"),
    ],
)
def test_a_line_a_print_an_assignment_expression_reaches_prints_is_read(script: str) -> None:
    assert list(skill_inventory.python_facts(script).lines) == ["READY"]


@pytest.mark.parametrize(
    ("script", "unread"),
    [
        pytest.param(
            "import sys\ndef main():\n    rc = run()\n    return rc\nsys.exit(main())\n",
            [(4, "rc")],
            id="a local an own function returns",
        ),
        pytest.param(
            "import sys\ndef main(code):\n    return code\nsys.exit(main(3))\n",
            [(3, "code")],
            id="a parameter it returns",
        ),
        pytest.param(
            "from console import run_main\ndef main():\n    rc = run()\n    return rc\nrun_main(main)\n",
            [(4, "rc")],
            id="a local a function run_main runs returns",
        ),
        pytest.param(
            "import sys\ndef stop(code):\n    sys.exit(code)\n", [(3, "code")], id="a parameter an exit takes"
        ),
        pytest.param("import sys\ndef stop(rc):\n    sys.exit(-rc)\n", [(3, "-rc")], id="minus a parameter"),
        pytest.param("import sys\nhandler = lambda code: sys.exit(code)\n", [(2, "code")], id="a lambda's parameter"),
    ],
)
def test_an_exit_code_a_local_or_a_parameter_gives_is_unread_never_no_exit(
    script: str, unread: list[tuple[int, str]]
) -> None:
    # A local or a parameter was read as no code with nothing unread, so a stated code only it gives was a false
    # EXIT_MISMATCH.
    assert skill_inventory.exit_codes(ast.parse(script), reads=every_module) == (set(), unread)


DEMO_SKILL = (
    "---\nname: demo\ndescription: Demo skill.\n---\n\n# Demo\n\n"
    "Run `python ${CLAUDE_SKILL_DIR}/scripts/demo.py`. The script exits 7 when the input is malformed.\n"
)


@pytest.mark.parametrize(
    "script",
    [
        pytest.param(
            "import sys\n\n\ndef main() -> int:\n    return 3\n\n\nsys.exit(main())\n", id="beside skill-core"
        ),
        pytest.param(
            "import sys\n\n\ndef width(text: str) -> int:\n    return len(text)\n\n\n"
            'def main() -> int:\n    print(width("abc"))\n    return 3\n\n\nsys.exit(main())\n',
            id="with a helper no exit reaches",
        ),
    ],
)
def test_a_code_no_script_exits_with_is_a_mismatch_beside_skill_core_s_helpers(tmp_path: Path, script: str) -> None:
    # Every function annotated to return an int was an exit's code, so a helper's computed return, in the skill's
    # script or in any of ejryan89-skill-core's that every skill reads, was an unread exit, and no stated code could
    # be a mismatch: each was EXIT_UNREAD.
    folder = tmp_path / "skills" / "demo"
    (folder / "scripts").mkdir(parents=True)
    (folder / "SKILL.md").write_text(DEMO_SKILL, encoding="utf-8")
    (folder / "scripts" / "demo.py").write_text(script, encoding="utf-8")
    core = Path(skill_inventory.__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"
    copy = tmp_path / "skills" / "ejryan89-skill-core" / "scripts"
    shutil.copytree(core, copy, ignore=shutil.ignore_patterns("test_*", "__pycache__"))
    assert skill_inventory.status_lines(folder) == [f"EXIT_MISMATCH {(folder / 'SKILL.md').as_posix()} 8 7"]


@pytest.mark.parametrize(
    "script",
    [
        pytest.param("def width(text) -> int:\n    return len(text)\n", id="a computed return"),
        pytest.param("def width() -> int:\n    return 80\n", id="a literal return"),
    ],
)
def test_a_function_annotated_to_return_an_int_that_no_exit_reaches_gives_no_code(script: str) -> None:
    assert skill_inventory.exit_codes(ast.parse(script)) == (set(), [])


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        pytest.param(
            "from console import run_main\ndef main():\n    return 3\nrun_main(main)\n", ({3}, []), id="its function"
        ),
        pytest.param(
            "import sys\nfrom console import run_main\ndef main(argv):\n    return 3\n"
            "run_main(lambda: main(sys.argv))\n",
            ({3}, []),
            id="a lambda calling its function",
        ),
        pytest.param(
            "import console\ndef main():\n    return 3 if x else 4\nconsole.run_main(main)\n",
            ({3, 4}, []),
            id="by module",
        ),
        pytest.param(
            "from console import run_main\nfrom tool import main\nrun_main(main)\n",
            (set(), [(3, "main")]),
            id="an imported function, unread",
        ),
        pytest.param(
            "def run_main(*words):\n    return 3\nrun_main('audit')\n", (set(), []), id="a script's own run_main"
        ),
        pytest.param(
            "def run_main(main):\n    raise SystemExit(main())\ndef go():\n    return 3\nrun_main(go)\n",
            ({3}, []),
            id="a script's own run_main passing on, called by its plain name",
        ),
        pytest.param(
            "def run_main(main):\n    raise SystemExit(main())\ndef go():\n    return 3\nrunner = run_main\n"
            "runner(go)\n",
            (set(), [(2, "main()")]),
            id="a script's own run_main passing on, through an alias",
        ),
        pytest.param(
            "def run_main(main):\n    raise SystemExit(main())\ndef go():\n    return 3\nrun_main(go)\n"
            "atexit.register(run_main, go)\n",
            (set(), [(2, "main()")]),
            id="a script's own run_main passing on, called and given away",
        ),
        pytest.param(
            "@trace\ndef run_main(main):\n    raise SystemExit(main())\ndef go():\n    return 3\nrun_main(go)\n",
            (set(), [(3, "main()")]),
            id="a script's own decorated run_main",
        ),
        pytest.param(
            "from runner import run_main\ndef go():\n    return 3\nrun_main(go)\n",
            (set(), [(4, "run_main")]),
            id="another module's run_main",
        ),
        pytest.param(
            "import runner\ndef go():\n    return 3\nrunner.run_main(go)\n",
            (set(), [(4, "runner.run_main")]),
            id="another module's run_main by its module",
        ),
        pytest.param(
            "from runner import run_main\nstart = run_main\n",
            (set(), [(2, "run_main")]),
            id="another module's run_main kept",
        ),
    ],
)
def test_run_main_exits_with_what_the_function_it_runs_returns(
    script: str, expected: tuple[set[int], list[tuple[int, str]]]
) -> None:
    assert skill_inventory.exit_codes(ast.parse(script), reads=every_module) == expected


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        pytest.param("from os import *\n_exit(3)\n", ({0, 1, 3}, []), id="an exit call a module of Python's own holds"),
        pytest.param("from sys import *\nexit(3)\n", ({0, 1, 3}, []), id="sys's exit, which shadows the builtin"),
        pytest.param("from json import *\n_exit(3)\n", ({0, 1}, []), id="a module of Python's own holding none"),
        pytest.param(
            "from os import *\n_exit = print\n_exit(3)\n",
            ({0, 1}, [(3, "_exit")]),
            id="a name the script binds too, their order unread",
        ),
        pytest.param(
            "from helpers import *\n_exit(3)\n",
            ({0, 1}, [(2, "_exit")]),
            id="a module of the skill's, which may bind it",
        ),
    ],
)
def test_an_exit_call_a_star_import_binds_is_read_as_the_exit_call(
    script: str, expected: tuple[set[int], list[tuple[int, str]]]
) -> None:
    # A star import of os binds _exit, which a name no scope binds stands for: read as no exit, a stated 3 was a
    # mismatch that the code would contradict.
    facts = skill_inventory.python_facts(script, reads=every_module)
    assert (facts.codes, facts.unread) == expected


def test_a_name_a_function_binds_beside_a_star_import_reads_as_its_own_binding() -> None:
    # A star import binds module names only, so a function's own _exit is what its call reads, here print.
    facts = skill_inventory.python_facts(
        "from os import *\ndef stop():\n    _exit = print\n    _exit(3)\nstop()\n", reads=every_module
    )
    assert (facts.codes, facts.unread) == ({0, 1}, [])


def test_a_star_import_of_python_s_own_beside_one_of_a_module_not_read_leaves_the_exit_unread() -> None:
    # Which star import binds _exit last is a matter of order the reader does not read, and yaml may bind it to
    # anything, so the call is unread, beside the import of the module the scan does not read.
    facts = skill_inventory.python_facts("from os import *\nfrom yaml import *\n_exit(3)\n")
    assert (facts.codes, facts.unread) == ({0, 1}, [(2, "yaml"), (3, "_exit")])


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        pytest.param(
            "from errors import Usage\nclass Stale(Usage):\n    def __init__(self):\n        super().__init__(7)\n"
            "raise Stale()\n",
            ({0, 1}, [(2, "Stale")]),
            id="an __init__ of its own",
        ),
        pytest.param(
            "import errors\nclass Stale(errors.Usage):\n    code = 7\nraise Stale()\n",
            ({0, 1}, [(2, "Stale")]),
            id="a code of its own, by its module",
        ),
        pytest.param(
            "from errors import Usage\nclass Stale(Usage):\n    pass\nraise Stale()\n",
            ({0, 1}, []),
            id="nothing of its own, which exits as its module reads its base",
        ),
        pytest.param(
            "import argparse\nclass Keep(argparse.Action):\n    def __init__(self, *a):\n"
            "        super().__init__(*a)\n",
            ({0, 1, 2}, []),
            id="a base of Python's own",
        ),
    ],
)
def test_a_class_below_another_module_s_class_is_unread_where_it_sets_its_own_code(
    script: str, expected: tuple[set[int], list[tuple[int, str]]]
) -> None:
    facts = skill_inventory.python_facts(script, reads=every_module)
    assert (facts.codes, facts.unread) == expected


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        pytest.param(
            "import sys\ndef main():\n    return 3\ndef main():\n    return 4\nsys.exit(main())\n",
            (set(), [(6, "main()")]),
            id="bound twice",
        ),
        pytest.param(
            "import sys\ndef main():\n    return 3\nmain = lambda: 4\nsys.exit(main())\n",
            (set(), [(5, "main()")]),
            id="rebound after its def",
        ),
        pytest.param(
            "import sys\ndef main():\n    return 4\ndef outer():\n    def main():\n        return 3\n"
            "    sys.exit(main())\nouter()\n",
            (set(), [(7, "main()")]),
            id="nested in another function, beside a module-level one of its name",
        ),
    ],
)
def test_a_call_of_a_function_bound_more_than_once_or_nested_is_unread_at_the_call(
    script: str, expected: tuple[set[int], list[tuple[int, str]]]
) -> None:
    # Only a module-level def bound once is read through its returns: which binding a call reads, or which function a
    # nested name stands for, is not read, so the exit is unread where it is written, never the first def's code.
    assert skill_inventory.exit_codes(ast.parse(script)) == expected


def test_an_async_function_s_returns_give_no_code_its_call_exits_with() -> None:
    # A call of an async def gives a coroutine, which sys.exit prints and exits 1 with, so its returns are no code.
    script = "import sys\nasync def main():\n    return 3\nsys.exit(main())\n"
    assert skill_inventory.exit_codes(ast.parse(script)) == (set(), [(4, "main()")])
    given = "from console import run_main\nasync def main():\n    return 3\nrun_main(main)\n"
    assert skill_inventory.exit_codes(ast.parse(given), reads=every_module) == (set(), [(4, "main")])


def test_a_decorated_function_s_returns_give_no_code_its_call_exits_with() -> None:
    # A decorator may replace or wrap the function, so its returns were read as the code a call of it exits with,
    # where the decorator's function gives it.
    script = "import sys\ndef wrap(f):\n    return f\n@wrap\ndef main():\n    return 3\nsys.exit(main())\n"
    assert skill_inventory.exit_codes(ast.parse(script)) == (set(), [(7, "main()")])
    given = "from console import run_main\n@wrap\ndef main():\n    return 3\nrun_main(main)\n"
    assert skill_inventory.exit_codes(ast.parse(given), reads=every_module) == (set(), [(5, "main")])


def test_a_run_main_exiting_with_what_its_parameter_returns_is_read_where_it_is_called() -> None:
    # ejryan89-skill-core's console.run_main exits with `code = main()`, which every skill's scan reads: unread there,
    # it would make every skill's stated codes unread.
    script = (
        "def run_main(main, failure=None):\n    try:\n        code = main()\n    except Exception:\n"
        "        raise SystemExit(1) from None\n    raise SystemExit(code)\n"
    )
    assert skill_inventory.exit_codes(ast.parse(script)) == ({1}, [])
    stopped = "import sys\ndef stop(main):\n    code = main()\n    sys.exit(code)\n"
    assert skill_inventory.exit_codes(ast.parse(stopped)) == (set(), [(4, "code")])


def test_a_chain_of_names_each_bound_twice_takes_work_in_proportion_to_it() -> None:
    # A name's forms were each value's forms in turn, unduplicated, so a name bound twice to the one before doubled
    # them with every link: 2 ** 80 forms here.
    def chain(links: int) -> str:
        bound = "".join(f"m{index} = m{index - 1}\nm{index} = m{index - 1}\n" for index in range(1, links))
        return f"import builtins\nm0 = builtins\n{bound}m{links - 1}.print('READY x')\n"

    def read(links: int) -> object:
        return skill_inventory.python_facts(chain(links))

    # Each name is bound twice, a choice whose binding the reader cannot order, so the print it reaches may run; the
    # exit reader names the exit module where the first binding takes it.
    assert skill_inventory.python_facts(chain(60)).lines == {"READY": chain(60).count("\n")}
    assert skill_inventory.exit_codes(ast.parse(chain(60))) == (set(), [(2, "builtins")])
    # Its steps grow 7.45 times for eight times the links. Those of a reading that kept every form a name holds double
    # with each link: no count at 80 links ends, and at 22 against 10 they grew 3,290 times. The bound is derived
    # against a reading whose steps grow with the square of the links, 64 times for eight times, which that reading
    # passes far beyond, so a quadratic reading fails it too.
    assert_steps_in_proportion(read, 10, 80, 8, derived_bound(7.447, 64))


@pytest.mark.parametrize(("depth", "functions"), [(60, 20), (150, 10)])
def test_a_chain_of_conditionals_in_followed_returns_is_read_without_running_out_of_recursion(
    depth: int, functions: int
) -> None:
    # Each arm of a conditional was read by a recursive call, which the bound on followed links did not count, so
    # conditionals nested deep enough through followed returns ended the reading in a RecursionError.
    def nested(inner: str) -> str:
        for index in range(depth):
            inner = f"(0 if c{index} else {inner})"
        return inner

    returns = "".join(f"def f{index}():\n    return {nested(f'f{index + 1}()')}\n" for index in range(functions))
    script = f"import sys\n{returns}def f{functions}():\n    return 3\nsys.exit(f0())\n"
    facts = skill_inventory.python_facts(script)
    assert (facts.codes, facts.unread) == ({0, 1, 3}, [])


@pytest.mark.parametrize(
    ("script", "unread"),
    [
        pytest.param("import sys\na, b = sys.exit, print\na(3)\n", [(2, "sys.exit")], id="a tuple assignment"),
        pytest.param("import sys\nfor leave in [sys.exit]:\n    leave(3)\n", [(2, "sys.exit")], id="a loop"),
        pytest.param("import sys\ndef stop(leave=sys.exit):\n    leave(3)\n", [(2, "sys.exit")], id="a default"),
        pytest.param("import sys\nA = {}\nA['fail'] = sys.exit\nA[k](3)\n", [(3, "sys.exit")], id="a subscript set"),
        pytest.param("import sys\nA = dict(fail=sys.exit)\nA['fail'](3)\n", [(2, "sys.exit")], id="a keyword"),
        pytest.param("import sys\nL = []\nL.append(sys.exit)\nL[0](3)\n", [(3, "sys.exit")], id="an argument"),
        pytest.param("import sys\nA = {'k': sys.exit}\nA.get(k)(3)\n", [(2, "sys.exit")], id="a method of a display"),
        pytest.param("import sys\ndef pick():\n    return sys.exit\npick()(3)\n", [(3, "sys.exit")], id="a return"),
        pytest.param(
            "import sys\nleave = sys.exit\nL = [leave]\nL[0](3)\n",
            [(2, "sys.exit")],
            id="a name bound to one",
        ),
        pytest.param("import os\nhandler = lambda: os._exit\n", [(2, "os._exit")], id="a lambda"),
        pytest.param(
            "class App:\n    def __init__(self):\n        self.leave = exit\n", [(3, "exit")], id="an attribute"
        ),
        pytest.param(
            "import functools, sys\nL.append(functools.partial(sys.exit, 3))\n", [(2, "sys.exit")], id="a partial"
        ),
    ],
)
def test_an_exit_call_whose_reference_leaves_the_reader_s_sight_is_unread_never_no_exit(
    script: str, unread: list[tuple[int, str]]
) -> None:
    # Only the routes CallTargets follows were read, so an exit call kept anywhere else was read as no exit. The exit
    # is named where it is written.
    assert skill_inventory.exit_codes(ast.parse(script)) == (set(), unread)


def test_an_exit_call_a_nested_display_holds_is_unread_where_it_is_bound() -> None:
    codes, unread = skill_inventory.exit_codes(ast.parse("import sys\nA = {'x': [sys.exit]}\nA['x'][0](3)\n"))
    assert codes == set()
    assert (2, "sys.exit") in unread


@pytest.mark.parametrize(
    "script",
    [
        pytest.param("import sys\nif leave is sys.exit:\n    pass\n", id="a comparison"),
        pytest.param("try:\n    run()\nexcept SystemExit:\n    pass\n", id="an except clause"),
        pytest.param("try:\n    run()\nexcept (SystemExit, KeyboardInterrupt):\n    pass\n", id="one of several"),
        pytest.param("ok = isinstance(error, SystemExit)\n", id="isinstance"),
        pytest.param("import sys\nsys.exit\n", id="a statement of its own"),
    ],
)
def test_an_exit_call_a_script_names_without_keeping_it_anywhere_is_no_exit(script: str) -> None:
    assert skill_inventory.exit_codes(ast.parse(script)) == (set(), [])


def test_an_exit_class_pytest_raises_names_is_no_exit() -> None:
    # The SystemExit pytest.raises names is kept nowhere, so it is no exit; a call of a function the scan cannot place
    # was unread, and is no exit now that the reader reads an exit only where it is written.
    script = "import pytest\nwith pytest.raises(SystemExit):\n    run()\n"
    assert skill_inventory.exit_codes(ast.parse(script), reads=every_module) == (set(), [])


@pytest.mark.parametrize(
    "script",
    [
        pytest.param('a, b = print, log\na("READY x")\n', id="a tuple assignment"),
        pytest.param('for out in [print]:\n    out("READY x")\n', id="a loop"),
        pytest.param('def say(out=print):\n    out("READY x")\n', id="a default"),
        pytest.param('A = {}\nA["out"] = print\nA[k]("READY x")\n', id="a subscript set"),
        pytest.param('A = dict(out=print)\nA["out"]("READY x")\n', id="a keyword"),
        pytest.param('L = []\nL.append(print)\nL[0]("READY x")\n', id="an argument"),
        pytest.param('A = {"x": [print]}\nA["x"][0]("READY x")\n', id="a nested display"),
        pytest.param('A = {"k": print}\nA.get(k)("READY x")\n', id="a method of a display"),
    ],
)
def test_a_line_a_print_whose_reference_leaves_the_reader_s_sight_may_print_is_read(script: str) -> None:
    # Only the routes CallTargets follows reached a print, so a line printed through a print kept anywhere else was
    # never compared.
    assert list(skill_inventory.python_facts(script).lines) == ["READY"]


def test_a_line_a_method_takes_is_no_printed_line_though_a_print_s_reference_leaves_sight() -> None:
    # An attribute is the method of what holds it, never the print that escaped, so its argument is not printed.
    script = 'import subprocess\nrun(emit=print)\nsubprocess.run(["HEAD x"])\nparser.add("READY x")\n'
    assert skill_inventory.python_facts(script).lines == {}


@pytest.mark.parametrize(
    ("script", "printed"),
    [
        pytest.param('run(emit=print)\nlen("READY x")\n', [], id="a builtin"),
        pytest.param('from tools import *\nrun(emit=print)\nlog("READY x")\n', [], id="a name the script never binds"),
        pytest.param('def log(line):\n    pass\nrun(emit=print)\nlog("READY x")\n', [], id="its own function"),
        pytest.param('run(emit=print)\ndef say(out):\n    out("READY x")\n', ["READY"], id="a parameter"),
        pytest.param('run(emit=print)\nout = pick()\nout("READY x")\n', ["READY"], id="a name it binds"),
        pytest.param('run(emit=print)\nwith open(p) as out:\n    out("READY x")\n', ["READY"], id="a with target"),
    ],
)
def test_a_print_whose_reference_leaves_sight_may_be_only_a_name_the_script_binds(
    script: str, printed: list[str]
) -> None:
    # Only a name the script binds as it runs can hold a print that escaped; a builtin or a name it never binds holds
    # none, so its argument is no printed line.
    assert list(skill_inventory.python_facts(script).lines) == printed


@pytest.mark.parametrize(
    ("script", "codes"),
    [
        pytest.param("import sys\nsys.exit('bad' if failed else 0)\n", {0, 1}, id="a message in a conditional"),
        pytest.param("import sys\nsys.exit(True)\n", {1}, id="True"),
        pytest.param("import sys\nsys.exit(False)\n", {0}, id="False"),
        pytest.param("import sys\nsys.exit(3.5)\n", {1}, id="a float, printed"),
        pytest.param("import sys\ndef main():\n    return 'bad'\nsys.exit(main())\n", {1}, id="a returned message"),
        pytest.param("import sys\ndef main():\n    return True\nsys.exit(main())\n", {1}, id="a returned bool"),
        pytest.param("import sys\ndef main():\n    return None\nsys.exit(main())\n", {0}, id="a returned None"),
    ],
)
def test_a_constant_an_exit_takes_exits_as_sys_exit_takes_it(script: str, codes: set[int]) -> None:
    # A constant other than an int was read as no code, though sys.exit exits 0 for None, a bool's int for a bool,
    # and 1 for anything else, which it prints.
    assert skill_inventory.exit_codes(ast.parse(script)) == (codes, [])


@pytest.mark.parametrize(
    "script",
    [
        pytest.param("$x = exit 3\n", id="an assignment"),
        pytest.param("$x += exit 3\n", id="an augmented assignment"),
    ],
)
def test_a_powershell_exit_an_assignment_runs_is_read(script: str) -> None:
    # The assignment's value is a statement PowerShell runs, so the exit is read where = starts it.
    facts = skill_inventory.shell_facts(script, ".ps1")
    assert (facts.codes, facts.unread) == ({0, 3}, [])


@pytest.mark.parametrize(
    ("script", "unread"),
    [
        pytest.param('Write-Output "$(exit 6)"\n', [(1, "$(exit 6)")], id="a subexpression of a string"),
        pytest.param('Write-Output "a $(if ($x) { exit 6 }) b"\n', [(1, "$(if ($x) { exit 6 })")], id="nested"),
        pytest.param('$t = @"\nsay $(exit 6)\n"@\n', [(2, "$(exit 6)")], id="a here-string's"),
        pytest.param('Write-Output "$([Environment]::Exit(6))"\n', [(1, "$([Environment]::Exit(6))")], id="a call"),
        pytest.param("Invoke-Expression 'exit 7'\n", [(1, "Invoke-Expression 'exit 7'")], id="Invoke-Expression"),
        pytest.param("'exit 7' | iex\n", [(1, "iex")], id="its alias"),
    ],
)
def test_a_powershell_exit_a_string_runs_is_unread(script: str, unread: list[tuple[int, str]]) -> None:
    # A string's text was masked whole, so a subexpression an expanding string runs, and a string Invoke-Expression
    # runs, gave no exit.
    facts = skill_inventory.shell_facts(script, ".ps1")
    assert (facts.codes, facts.unread) == ({0}, unread)


@pytest.mark.parametrize(
    "script",
    [
        pytest.param("Write-Output '$(exit 6)'\n", id="a verbatim string"),
        pytest.param('Write-Output "$(Get-Date) exit 6"\n', id="an exit outside the subexpression"),
        pytest.param("$iex = 3\n", id="a variable named iex"),
    ],
)
def test_a_powershell_string_that_runs_no_exit_gives_none(script: str) -> None:
    facts = skill_inventory.shell_facts(script, ".ps1")
    assert (facts.codes, facts.unread) == ({0}, [])


def test_a_chain_of_names_each_bound_to_the_last_takes_work_in_proportion_to_it() -> None:
    # Each name's forms held every name before it, and every reference read its own, so a chain took time and memory
    # in proportion to its square: 38 seconds at ten thousand names.
    def chain(links: int) -> str:
        bound = "".join(f"a{index} = a{index - 1}\n" for index in range(1, links))
        return f"import sys\na0 = sys.exit\n{bound}a{links - 1}(3)\n"

    def read(links: int) -> object:
        return skill_inventory.python_facts(chain(links))

    assert skill_inventory.exit_codes(ast.parse(chain(60))) == (set(), [(2, "sys.exit")])
    # With each name holding every name before it, the steps grew 60.0 times for eight times the links, against 7.97.
    assert_steps_in_proportion(read, 1250, 10000, 8, derived_bound(7.967, 60.024))


def test_a_chain_of_choices_each_writing_its_own_print_takes_work_in_proportion_to_it() -> None:
    # Each choice wrote its own `print`, and the functions a choice may run were kept once per node, so every link
    # held one more: 70 seconds at six thousand links.
    def chain(links: int) -> str:
        bound = "".join(f"f{index} = f{index - 1} if c else print\n" for index in range(1, links))
        return f"import sys\nf0 = sys.exit\n{bound}f{links - 1}(3)\n"

    def read(links: int) -> object:
        return skill_inventory.python_facts(chain(links))

    assert skill_inventory.exit_codes(ast.parse(chain(750))) == (set(), [(2, "sys.exit")])
    # With each dotted callee kept apart by its object rather than its text and scope, the steps grew 61.4 times for
    # eight times the links, against 8.00.
    assert_steps_in_proportion(read, 750, 6000, 8, derived_bound(7.996, 61.358))


@pytest.mark.parametrize(
    ("script", "read"),
    [
        pytest.param(
            "import sys\na = b\nb = a\nb = sys.exit\na(3)\n",
            ({0, 1}, [(4, "sys.exit")]),
            id="two names, entered at the first",
        ),
        pytest.param(
            "import sys\nb = a\na = b\nb = sys.exit\na(3)\n",
            ({0, 1}, [(4, "sys.exit")]),
            id="two names, entered at the second",
        ),
        pytest.param(
            "import sys\na = b\nb = c\nc = a\nc = sys.exit\nb(3)\na(4)\n",
            ({0, 1}, [(5, "sys.exit")]),
            id="three names",
        ),
        pytest.param("import sys\na = b\nb = a\na(3)\n", ({0, 1}, []), id="two names bound once each"),
        pytest.param(
            "import sys\ng = f if c else sys.exit\nf = g if c else print\ng(3)\nf(4)\n",
            ({0, 1}, [(2, "sys.exit")]),
            id="two choices",
        ),
        pytest.param(
            "import functools, sys\np = functools.partial(q, 1)\nq = functools.partial(p, 2)\nq = sys.exit\np()\n",
            ({0, 1}, [(4, "sys.exit")]),
            id="two partials",
        ),
        pytest.param(
            "def f(x):\n    x = x if c else 'a'\ndef g(x):\n    x = x if d else 'b'\n    x(3)\n",
            ({0, 1}, []),
            id="a choice rebinding a name in two functions",
        ),
        pytest.param(
            "import sys\nnode = sys\nnode = node.parent\nnode.exit(3)\n",
            ({0, 1}, [(2, "sys")]),
            id="a name its own attribute",
        ),
        pytest.param(
            "import sys\nstop = sys.exit\nstop = stop or print\nstop(3)\n",
            ({0, 1}, [(2, "sys.exit")]),
            id="a name its own choice",
        ),
    ],
)
def test_a_cycle_of_bindings_is_read_whole(script: str, read: tuple[set[int], list[tuple[int, str]]]) -> None:
    # Each name read while the cycle's first was still read was kept as holding only part of what the cycle held, so
    # a call through it read as no exit at all once a reference had entered the cycle elsewhere. A cycle that reaches
    # an exit holds a name bound more than once, whose binding a call reads the reader cannot order, so it is unread.
    # The exit reader follows no binding now, so the exit is named where a binding takes it out of sight.
    facts = skill_inventory.python_facts(script)
    assert (facts.codes, facts.unread) == read


@pytest.mark.parametrize(
    "script",
    [
        pytest.param("a = b\nb = a\nb = print\na('READY x')\n", id="two names"),
        pytest.param(
            "import sys\ng = f if c else sys.exit\nf = g if c else print\ng('READY x')\nf(3)\n", id="two choices"
        ),
    ],
)
def test_a_call_through_a_cycle_of_bindings_may_print(script: str) -> None:
    assert skill_inventory.python_facts(script).lines == {"READY": 4}


def test_a_cycle_of_names_each_called_takes_work_in_proportion_to_it() -> None:
    def cycle(links: int) -> str:
        bound = "".join(f"a{index} = a{index - 1}\n" for index in range(1, links))
        calls = "".join(f"a{index}({index + 3})\n" for index in range(links))
        return f"import sys\na0 = a{links - 1}\n{bound}a0 = sys.exit\n{calls}"

    def read(links: int) -> object:
        return skill_inventory.python_facts(cycle(links))

    facts = skill_inventory.python_facts(cycle(5))
    assert (facts.codes, sorted(facts.unread)) == ({0, 1}, [(7, "sys.exit")])
    # From 100 links on, each reading of the cycle reaches the depth limit and is refused before the cycle closes, so
    # how a cycle is kept never shows in what a cycle of hundreds takes: the sizes stay under the limit, and the larger
    # reading is held to never reach it. A reading that kept no reading of a cycle took steps growing 14.7 times for
    # eight times the links, against 7.37.
    assert_steps_in_proportion(read, 10, 80, 8, derived_bound(7.370, 14.746))
    reached: list[int] = []
    deeper = nesting_depth.deeper

    def counted(depth: int, error: Exception) -> int:
        reached.append(depth)
        return deeper(depth, error)

    with mock.patch.object(nesting_depth, "deeper", counted):
        read(80)
    assert max(reached) < nesting_depth.DEPTH_LIMIT


@pytest.mark.parametrize(
    ("script", "read"),
    [
        pytest.param(
            "import sys\nleave = sys.exit\nleave = print\nleave(3)\n",
            (set(), [(2, "sys.exit")]),
            id="a name its scope binds twice",
        ),
        pytest.param(
            "import sys\ndef a():\n    leave = sys.exit\n    leave(2)\ndef b():\n    leave = print\n    leave(3)\n",
            (set(), [(3, "sys.exit")]),
            id="a name two functions each bind",
        ),
        pytest.param(
            "import sys\ndef main():\n    return 4\ndef run(main):\n    sys.exit(main())\n",
            (set(), [(5, "main()")]),
            id="a parameter named as a module function",
        ),
        pytest.param(
            "class E(SystemExit):\n    pass\ndef f():\n    class E(Exception):\n        pass\n    raise E(3)\nf()\n",
            (set(), [(1, "E")]),
            id="a function's class hiding the module's exit class",
        ),
        pytest.param(
            "import sys\nleave = sys.exit\ndef f():\n    leave = print\n    leave(3)\n",
            (set(), [(2, "sys.exit")]),
            id="a function's binding hiding the module's",
        ),
        pytest.param(
            "import sys\nleave = sys.exit\ndef f():\n    leave(3)\n",
            (set(), [(2, "sys.exit")]),
            id="a function reading the module's",
        ),
        pytest.param(
            "import sys\nleave = sys.exit\nclass A:\n    leave = len\n    def go(self):\n        leave(3)\n",
            (set(), [(2, "sys.exit")]),
            id="a method reading past its class's body",
        ),
        pytest.param(
            "import sys\nleave = sys.exit\ndef f():\n    global leave\n    leave = print\nleave(3)\n",
            (set(), [(2, "sys.exit")]),
            id="a global a function binds again",
        ),
        pytest.param(
            "import sys\ndef outer():\n    leave = sys.exit\n    def inner():\n        nonlocal leave\n"
            "        leave = print\n    inner()\n    leave(3)\n",
            (set(), [(3, "sys.exit")]),
            id="a nonlocal a nested function binds again",
        ),
        pytest.param(
            "import sys\nleave = sys.exit\n[leave for leave in names]\nleave(3)\n",
            (set(), [(2, "sys.exit")]),
            id="a comprehension's own target",
        ),
        pytest.param(
            "import sys\n[(leave := sys.exit) for name in names]\nleave(3)\n",
            (set(), [(2, "sys.exit")]),
            id="an assignment expression in a comprehension, which the list keeps too",
        ),
        pytest.param("def stop(exit):\n    exit(3)\n", (set(), [(2, "exit")]), id="a parameter named as an exit call"),
        pytest.param(
            "def exit(code):\n    print(code)\nexit(3)\n",
            (set(), [(3, "exit")]),
            id="a module's function named as one, which a call may read as the builtin before the definition runs",
        ),
        pytest.param(
            "from sys import exit\ndef f():\n    exit = print\n    exit(3)\n",
            (set(), [(4, "exit")]),
            id="a function's binding hiding an import",
        ),
        pytest.param(
            "import sys\nexit = sys.exit\nexit(3)\n",
            (set(), [(2, "sys.exit"), (3, "exit")]),
            id="a module's name read as the builtin before its binding",
        ),
        pytest.param(
            "import sys\ndef f():\n    exit = sys.exit\n    exit(3)\n",
            (set(), [(3, "sys.exit"), (4, "exit")]),
            id="a function's name, its own from its start",
        ),
        pytest.param(
            "try:\n    from sys import exit as leave\nexcept ImportError:\n    leave = print\nleave(3)\n",
            (set(), [(5, "leave")]),
            id="an import and an assignment of one name",
        ),
        pytest.param(
            "import sys\ndef main():\n    return 4\n"
            "def run():\n    def main():\n        return 3\n    sys.exit(main())\n",
            (set(), [(7, "main()")]),
            id="a nested function hiding the module's",
        ),
        pytest.param(
            "import sys\nclass A:\n    def go(self):\n"
            "        def inner():\n            return 3\n        sys.exit(inner())\n",
            (set(), [(6, "inner()")]),
            id="a function a method defines",
        ),
        pytest.param(
            "import sys\ndef main():\n    return 3\ndef main():\n    return 4\nsys.exit(main())\n",
            (set(), [(6, "main()")]),
            id="a function defined twice",
        ),
        pytest.param(
            "import sys\ndef leave(code):\n    sys.exit(code)\nleave = print\nleave(3)\n",
            (set(), [(3, "code")]),
            id="a function its scope binds again",
        ),
        pytest.param(
            "import sys\nleave = sys.exit\ndef run[leave]():\n    leave(3)\n",
            (set(), [(2, "sys.exit")]),
            id="a function's type parameter hiding the module's",
        ),
        pytest.param(
            "import sys\nleave = sys.exit\nclass Run[leave]:\n    leave(3)\n",
            (set(), [(2, "sys.exit")]),
            id="a class's type parameter hiding the module's",
        ),
        pytest.param("type exit = int\nexit(3)\n", (set(), [(2, "exit")]), id="a type statement binding exit"),
    ],
)
def test_a_name_reads_its_own_scope_s_bindings_and_one_bound_more_than_once_is_unread(
    script: str, read: tuple[set[int], list[tuple[int, str]]]
) -> None:
    # A name's bindings were read from every scope of the script, in any order, so a rebound or shadowed name, a
    # parameter, or another function's local read a code no exit gives, with nothing unread.
    assert skill_inventory.exit_codes(ast.parse(script)) == read


@pytest.mark.parametrize(
    ("script", "printed"),
    [
        pytest.param('def a():\n    out = print\ndef b():\n    out = log\n    out("READY x")\n', {}, id="another's"),
        pytest.param('out = log\ndef b():\n    out = print\n    out("READY x")\n', {"READY": 4}, id="its own"),
    ],
)
def test_a_print_is_read_through_the_binding_of_the_scope_the_call_is_in(script: str, printed: dict[str, int]) -> None:
    # The print reader read a name's bindings from every scope, so another function's `out = print` made a call of a
    # function's own `out` a print.
    assert skill_inventory.python_facts(script).lines == printed


def test_names_bound_in_many_scopes_take_work_in_proportion_to_them() -> None:
    # Each function binds and calls its own `leave`, and each is read once by its scope and its name.
    def script(functions: int) -> str:
        bodies = "".join(f"def f{index}():\n    leave = sys.exit\n    leave({index})\n" for index in range(functions))
        return f"import sys\n{bodies}"

    def read(functions: int) -> object:
        return skill_inventory.python_facts(script(functions))

    assert skill_inventory.exit_codes(ast.parse(script(4))) == (
        set(),
        [(3 * index, "sys.exit") for index in range(1, 5)],
    )
    # A reading that found a name's bindings by scanning every scope's names for each question took steps growing 21.5
    # times for eight times the functions, against 8.00.
    assert_steps_in_proportion(read, 400, 3200, 8, derived_bound(7.996, 21.485))


def test_a_name_bound_many_times_takes_work_in_proportion_to_its_bindings() -> None:
    # A name bound once a line is read once, however many calls read it.
    def script(lines: int) -> str:
        return "import sys\n" + "leave = sys.exit\nleave(3)\n" * lines

    def read(lines: int) -> object:
        return skill_inventory.python_facts(script(lines))

    codes, unread = skill_inventory.exit_codes(ast.parse(script(2)))
    assert (codes, unread) == (set(), [(2, "sys.exit"), (4, "sys.exit")])
    # A reading that kept neither a name's dotted targets nor what each binding holds took steps growing 61.5 times for
    # eight times the lines, against 7.99.
    assert_steps_in_proportion(read, 500, 4000, 8, derived_bound(7.995, 61.457))


@pytest.mark.parametrize(
    ("script", "unread"),
    [
        pytest.param("from errors import Usage\nraise Usage(3)\n", [(1, "errors")], id="a class an import names"),
        pytest.param("from errors import Usage\nraise Usage\n", [(1, "errors")], id="the class itself"),
        pytest.param("import errors\nraise errors.Usage(3)\n", [(1, "errors")], id="by its module"),
        pytest.param("from .errors import Usage\nraise Usage(3)\n", [(1, ".errors")], id="by a relative import"),
        pytest.param("from errors import Usage\nE = Usage\nraise E(3)\n", [(1, "errors")], id="through a binding"),
        pytest.param(
            "from errors import Usage\nclass E(Usage):\n    pass\nraise E(3)\n", [(1, "errors")], id="a subclass of one"
        ),
        pytest.param(
            "from errors import Usage\nclass E(Usage):\n    pass\nclass F(E):\n    pass\nraise F(3)\n",
            [(1, "errors")],
            id="below a subclass of one",
        ),
        pytest.param("from errors import make\nraise make(3)\n", [(1, "errors")], id="what an import names makes"),
        pytest.param("from subprocess import CalledProcessError\nraise CalledProcessError(1, 'x')\n", [], id="stdlib"),
        pytest.param("import argparse\nraise argparse.ArgumentTypeError('x')\n", [], id="stdlib by its module"),
        pytest.param("from errors import fail\nfail(3)\n", [(1, "errors")], id="a call of a function it names"),
    ],
)
def test_a_raise_of_a_class_an_import_names_from_a_module_the_scan_cannot_place_is_unread(
    script: str, unread: list[tuple[int, str]]
) -> None:
    # A raise was read as an exit only for SystemExit and the script's own subclasses of it, so one of a subclass an
    # import names was read as no exit at all, and a stated code it gives as a mismatch. The import of a module the
    # reader does not read is what is named, since anything the module gives may exit.
    assert skill_inventory.exit_codes(ast.parse(script)) == (set(), unread)


IMPORTED_EXIT_SKILL = (
    "---\nname: demo\ndescription: Demo skill.\n---\n\n# Demo\n\n"
    "Run `python ${CLAUDE_SKILL_DIR}/scripts/demo.py`. The script exits {code} when the input is malformed.\n"
)


# A SystemExit subclass whose __init__ fixes its code, which the reader reads where the class is defined.
FIXED_USAGE = "class Usage(SystemExit):\n    def __init__(self, code):\n        super().__init__(3)\n"


@pytest.mark.parametrize(
    ("errors", "code", "expected"),
    [
        pytest.param(FIXED_USAGE, 3, [], id="the code it raises"),
        pytest.param(FIXED_USAGE, 7, ["EXIT_MISMATCH"], id="a code no exit gives"),
        pytest.param(
            "class Usage(SystemExit):\n    pass\n", 3, ["EXIT_UNREAD", "UNREAD_EXIT"], id="a code its callers give"
        ),
        pytest.param(
            "from yaml import YAMLError as Usage\n", 7, ["EXIT_UNREAD", "UNREAD_EXIT"], id="a class it cannot place"
        ),
    ],
)
def test_status_lines_read_a_raise_of_a_class_a_script_beside_it_defines(
    tmp_path: Path, errors: str, code: int, expected: list[str]
) -> None:
    # A class whose __init__ gives SystemExit its code is read where it is defined; one that passes its callers' code
    # on is named there, since the reader reads no call of it.
    folder = tmp_path / "skills" / "demo"
    (folder / "scripts").mkdir(parents=True)
    (folder / "SKILL.md").write_text(IMPORTED_EXIT_SKILL.replace("{code}", str(code)), encoding="utf-8")
    (folder / "scripts" / "errors.py").write_text(errors, encoding="utf-8")
    (folder / "scripts" / "demo.py").write_text("from errors import Usage\nraise Usage(3)\n", encoding="utf-8")
    lines = skill_inventory.status_lines(folder)
    assert [line.split()[0] for line in lines] == expected


@pytest.mark.parametrize(
    ("beside", "expected"),
    [
        pytest.param("scripts", ["EXIT_UNREAD", "UNREAD_EXIT"], id="a package beside the script"),
        pytest.param(
            "ejryan89-skill-core/scripts", ["EXIT_UNREAD", "UNREAD_EXIT"], id="a package beside ejryan89-skill-core's"
        ),
        pytest.param(None, ["EXIT_MISMATCH"], id="Python's own module"),
    ],
)
def test_status_lines_read_a_raise_of_a_class_of_a_package_named_as_one_of_python_s_own_as_unread(
    tmp_path: Path, beside: str | None, expected: list[str]
) -> None:
    # A package the scan does not read, in a folder Python searches before its own modules, was read as Python's own
    # module, so a raise of a SystemExit subclass it holds read as no exit.
    folder = tmp_path / "skills" / "demo"
    (folder / "scripts").mkdir(parents=True)
    core = tmp_path / "skills" / "ejryan89-skill-core" / "scripts"
    core.mkdir(parents=True)
    (core / "console.py").write_text("print('READY')\n", encoding="utf-8")
    (folder / "SKILL.md").write_text(IMPORTED_EXIT_SKILL.replace("{code}", "3"), encoding="utf-8")
    if beside is not None:
        package = (folder.parent if beside.startswith("ejryan89") else folder) / beside / "json"
        package.mkdir()
        (package / "__init__.py").write_text("class Usage(SystemExit):\n    pass\n", encoding="utf-8")
    (folder / "scripts" / "demo.py").write_text("from json import Usage\nraise Usage(3)\n", encoding="utf-8")
    lines = skill_inventory.status_lines(folder)
    assert [line.split()[0] for line in lines] == expected


@pytest.mark.parametrize(
    ("script", "unread"),
    [
        pytest.param("from sys import exit as stop\nrun(stop)\n", [(2, "stop")], id="sys.exit as an argument"),
        pytest.param("from os import _exit as stop\nrun(stop)\n", [(2, "stop")], id="os._exit as an argument"),
        pytest.param("from builtins import exit as stop\nrun(stop)\n", [(2, "stop")], id="exit as an argument"),
        pytest.param("from sys import exit as stop\nhandlers = [stop]\n", [(2, "stop")], id="in a display"),
        pytest.param("from sys import exit as stop\nrun(f := stop)\n", [(2, "stop")], id="through a walrus"),
        pytest.param("from sys import exit as stop\nrun(stop if q else print)\n", [(2, "stop")], id="in an arm"),
        pytest.param("from sys import exit as stop\nif stop:\n    pass\n", [], id="a test, which runs nothing"),
        pytest.param("from json import dumps as stop\nrun(stop)\n", [], id="a function of Python's own"),
    ],
)
def test_a_reference_to_an_exit_call_an_import_names_otherwise_kept_out_of_sight_is_unread(
    script: str, unread: list[tuple[int, str]]
) -> None:
    # A reference to an exit call an import binds under a name of its own, as `from sys import exit as stop` binds
    # `stop`, was read as neither an exit nor a print, so a script that passed it on read as exiting 0.
    facts = skill_inventory.python_facts(script)
    assert (facts.codes, facts.unread) == ({0, 1}, unread)


@pytest.mark.parametrize(
    ("script", "read"),
    [
        pytest.param("import builtins\nraise builtins.SystemExit(3)\n", ({0, 1, 3}, []), id="raised"),
        pytest.param("import builtins\nbuiltins.SystemExit(3)\n", ({0, 1, 3}, []), id="called"),
        pytest.param("import builtins as b\nraise b.SystemExit\n", ({0, 1}, []), id="raised as the class"),
        pytest.param(
            "from builtins import SystemExit as Stop\nraise Stop(3)\n", ({0, 1, 3}, []), id="an import of it by a name"
        ),
        pytest.param(
            "from builtins import SystemExit\nraise SystemExit(3)\n",
            ({0, 1, 3}, []),
            id="an import of it by its own name, no choice",
        ),
        pytest.param(
            "import builtins\ngetattr(builtins, 'SystemExit')(3)\n", ({0, 1}, [(2, "builtins")]), id="through getattr"
        ),
        pytest.param(
            "import builtins\nclass E(builtins.SystemExit):\n    pass\nraise E(4)\n",
            ({0, 1}, [(2, "E")]),
            id="a subclass",
        ),
        pytest.param(
            "from builtins import SystemExit as Stop\nrun(Stop)\n", ({0, 1}, [(2, "Stop")]), id="passed on, unread"
        ),
        pytest.param(
            "def stop(builtins):\n    builtins.SystemExit(3)\n",
            ({0, 1}, [(2, "builtins.SystemExit")]),
            id="through a parameter named builtins, unread",
        ),
    ],
)
def test_builtins_system_exit_is_system_exit(script: str, read: tuple[set[int], list[tuple[int, str]]]) -> None:
    # builtins.SystemExit was read as a class of Python's own that is no exit, as builtins.exit is exit.
    facts = skill_inventory.python_facts(script)
    assert (facts.codes, facts.unread) == read


@pytest.mark.parametrize(
    ("script", "unread"),
    [
        pytest.param("import sys\nrun(sys.exit.__call__)\n", [(2, "sys.exit")], id="passed on"),
        pytest.param("import sys\nsys.exit.__call__(3)\n", [(2, "sys.exit")], id="called"),
        pytest.param("run(exit.__call__)\n", [(1, "exit")], id="the exit builtin's"),
        pytest.param("import builtins\nrun(builtins.exit.__call__)\n", [(2, "builtins.exit")], id="builtins.exit's"),
        pytest.param("import os\nos._exit.__call__(3)\n", [(2, "os._exit")], id="os._exit's"),
        pytest.param("SystemExit.__call__(3)\n", [(1, "SystemExit")], id="SystemExit's"),
        pytest.param("from sys import exit as stop\nrun(stop.__call__)\n", [(2, "stop")], id="an import's"),
        pytest.param("import sys\nstop = sys.exit\nstop.__call__(3)\n", [(2, "sys.exit")], id="a name bound to one"),
        pytest.param("import sys\nprint(sys.exit.__doc__)\n", [], id="any attribute, as its text"),
        pytest.param(
            "import argparse\nparser = argparse.ArgumentParser()\nrun(parser.exit.__call__)\n",
            [],
            id="a method by an exit call's name, no exit call",
        ),
    ],
)
def test_an_attribute_of_an_exit_call_is_unread(script: str, unread: list[tuple[int, str]]) -> None:
    # An exit call's own attribute was read nowhere, so `sys.exit.__call__(3)` read as no exit.
    facts = skill_inventory.python_facts(script)
    assert facts.unread == unread
    assert 3 not in facts.codes


@pytest.mark.parametrize(
    ("script", "unread"),
    [
        pytest.param("import yaml\ns.err = yaml.ERR\nraise s.err\n", [(1, "yaml")], id="an attribute's value"),
        pytest.param("import yaml\ndef make():\n    return yaml.ERR\nraise make()\n", [(1, "yaml")], id="a return"),
        pytest.param(
            "import yaml\nclass S:\n    err = yaml.ERR\nraise S.err\n", [(1, "yaml")], id="a class body's name"
        ),
        pytest.param("import yaml\nrun(yaml.fail)\n", [(1, "yaml")], id="an argument"),
        pytest.param("from yaml import fail\nrun(fail)\n", [(1, "yaml")], id="an import of it by name"),
        pytest.param("from .errs import fail\nrun(fail)\n", [(1, ".errs")], id="a relative import"),
        pytest.param("import json\nrun(json.loads)\n", [], id="a function of Python's own"),
        pytest.param("import yaml\nif yaml.flag:\n    pass\n", [(1, "yaml")], id="a test, which runs nothing"),
    ],
)
def test_a_module_the_reader_does_not_read_is_named_by_its_import_wherever_its_names_go(
    script: str, unread: list[tuple[int, str]]
) -> None:
    # A name the scan cannot place may be a function that exits, or a SystemExit subclass's instance, with any code,
    # but a reference to it kept where the reader does not follow it read as no exit. The import of a module the
    # reader does not read is named, since any name it gives may exit, wherever the script takes it.
    facts = skill_inventory.python_facts(script)
    assert (facts.codes, facts.unread) == ({0, 1}, unread)


@pytest.mark.parametrize(
    ("alias", "printed"),
    [
        pytest.param("from builtins import print as say\n", {"READY": 6}, id="print under a name of its own"),
        pytest.param("from json import dumps as say\n", {}, id="a function of Python's own"),
    ],
)
def test_a_reference_to_a_print_an_import_names_otherwise_kept_out_of_sight_may_print(
    alias: str, printed: dict[str, int]
) -> None:
    script = f"{alias}handlers = [say]\ntry:\n    go()\nexcept E as out:\n    out('READY x')\n"
    assert skill_inventory.python_facts(script).lines == printed


# A script whose exit is a constant a module beside it gives, so what it exits with depends on the skill that holds it.
BESIDE_EXIT = "from settings import CODE\nraise SystemExit(CODE)\n"


@pytest.mark.parametrize("order", list(permutations(("three", "four", "none"))), ids="-".join)
def test_skills_judged_with_the_same_readings_each_get_the_code_their_own_module_gives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, order: tuple[str, ...]
) -> None:
    # The same script text stands in each skill, and the module it imports gives another code in one and is missing
    # from another, so a reading kept for one skill answers for another only where its imports resolve alike.
    expected = {"three": [], "four": ["EXIT_MISMATCH"], "none": ["EXIT_UNREAD", "UNREAD_EXIT", "UNREAD_EXIT"]}
    for name, code in (("three", 3), ("four", 4), ("none", None)):
        folder = tmp_path / "skills" / name
        write(folder / "SKILL.md", IMPORTED_EXIT_SKILL.replace("{code}", "3"))
        write(folder / "scripts" / "demo.py", BESIDE_EXIT)
        if code is not None:
            write(folder / "scripts" / "settings.py", f"CODE = {code}\n")
    readings = skill_inventory.ScriptReadings()
    kinds = {
        name: [line.split()[0] for line in skill_inventory.status_lines(tmp_path / "skills" / name, readings)]
        for name in order
    }
    assert kinds == expected
    # Each reading kept answers again, whichever was kept first.
    monkeypatch.setattr(skill_inventory, "script_facts", mock.Mock(side_effect=AssertionError("read again")))
    for name in order:
        lines = skill_inventory.status_lines(tmp_path / "skills" / name, readings)
        assert [line.split()[0] for line in lines] == expected[name]


@pytest.mark.parametrize("order", [("plain", "packaged"), ("packaged", "plain")], ids="-".join)
def test_skills_judged_with_the_same_readings_each_read_python_s_own_module_or_the_package_before_it(
    tmp_path: Path, order: tuple[str, ...]
) -> None:
    for name in order:
        folder = tmp_path / "skills" / name
        write(folder / "SKILL.md", IMPORTED_EXIT_SKILL.replace("{code}", "3"))
        write(folder / "scripts" / "demo.py", "from json import Usage\nraise Usage(3)\n")
    write(tmp_path / "skills" / "packaged" / "scripts" / "json" / "__init__.py", "class Usage(SystemExit):\n    pass\n")
    readings = skill_inventory.ScriptReadings()
    kinds = {
        name: [line.split()[0] for line in skill_inventory.status_lines(tmp_path / "skills" / name, readings)]
        for name in order
    }
    assert kinds == {"plain": ["EXIT_MISMATCH"], "packaged": ["EXIT_UNREAD", "UNREAD_EXIT"]}


def test_a_script_refused_for_one_skill_is_refused_for_the_next_judged_with_the_same_readings(tmp_path: Path) -> None:
    readings = skill_inventory.ScriptReadings()
    for name in ("first", "second"):
        folder = tmp_path / "skills" / name
        write(folder / "SKILL.md", IMPORTED_EXIT_SKILL.replace("{code}", "3"))
        script = write(folder / "scripts" / "demo.py", "def (\n")
        with pytest.raises(skill_inventory.InputError, match=re.escape(f"{script.as_posix()}: not valid Python")):
            skill_inventory.status_lines(folder, readings)


@pytest.mark.parametrize("found", [exit_constants.ModuleConstants({"CODE": frozenset({3})}, frozenset(), {}), None])
@pytest.mark.parametrize("known", [True, False])
def test_a_lookup_that_fails_for_one_skill_reuses_no_reading_and_keeps_none(
    tmp_path: Path, found: exit_constants.ModuleConstants | None, known: bool
) -> None:
    # A failed lookup is no answer, so it matches none kept, a module not found and one not read included.
    script = tmp_path / "demo.py"

    def located(_dotted: str) -> exit_constants.ModuleConstants | None:
        return found

    def reads(_dotted: str) -> bool:
        return known

    def refuses(dotted: str) -> NoReturn:
        raise OSError(f"cannot look for {dotted}")

    readings = skill_inventory.ScriptReadings()
    for locate, read in ((refuses, reads), (located, refuses)):
        for _ in range(2):  # before the first reading is kept, and again beside it
            with pytest.raises(OSError, match="cannot look for settings"):
                readings.facts(script, BESIDE_EXIT, locate, read)
            expected = skill_inventory.script_facts(script, BESIDE_EXIT, located, reads)
            assert readings.facts(script, BESIDE_EXIT, located, reads) == expected


def test_a_reading_is_kept_for_its_suffix_as_written(tmp_path: Path) -> None:
    # A script in a language the inventory does not read is named by its suffix as written, and the same text under
    # another suffix is another language.
    readings = skill_inventory.ScriptReadings()
    text = "echo READY\n"
    for name in ("run.mjs", "run.MJS", "run.sh"):
        path = tmp_path / name
        found = readings.facts(path, text, skill_inventory.no_modules, skill_inventory.standard_module)
        assert found == skill_inventory.script_facts(path, text)


@pytest.mark.parametrize(
    ("name", "text", "listed"),
    [
        pytest.param("tool.py", "import runpy\nrunpy.run_path('stop.py')\n", False, id="a Python script's own names"),
        pytest.param("tool.sh", "python scripts/stop.py\n", False, id="a Bash script's own names"),
        pytest.param("tool.py", "import runpy\nrunpy.run_path(NAME)\n", True, id="a Python load by no string"),
        pytest.param("tool.sh", "python ejryan89-skill-core/$NAME\n", True, id="a Bash line that names no script"),
    ],
)
def test_every_core_script_is_listed_only_for_a_script_that_may_reach_any(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, text: str, listed: bool
) -> None:
    core = tmp_path / "core"
    scripts: dict[Path, None] = {core / "stop.py": None, core / "other.py": None}
    compared: list[Path] = []

    def recording(path: Path, folder: Path, strict: bool = False) -> bool:
        compared.append(path)
        return within(path, folder, strict=strict)

    monkeypatch.setattr(skill_inventory, "within", recording)
    tree = ast.parse(text) if name.endswith(".py") else None
    named = skill_inventory.named_scripts(tmp_path / name, text, tree, [core], scripts)
    assert (set(compared), named == set(scripts)) == ((set(scripts), True) if listed else (set(), False))


BIN_EXIT_SKILL = IMPORTED_EXIT_SKILL.replace("/scripts/demo.py", "/bin/demo.py")


def test_status_lines_read_a_package_beside_a_script_a_command_runs_outside_scripts(tmp_path: Path) -> None:
    # bin/json comes before Python's own json for bin/demo.py, so its Usage may be a SystemExit subclass: unread.
    folder = tmp_path / "skills" / "demo"
    (folder / "bin" / "json").mkdir(parents=True)
    (folder / "SKILL.md").write_text(BIN_EXIT_SKILL.replace("{code}", "3"), encoding="utf-8")
    (folder / "bin" / "json" / "__init__.py").write_text("class Usage(SystemExit):\n    pass\n", encoding="utf-8")
    (folder / "bin" / "demo.py").write_text("from json import Usage\nraise Usage(3)\n", encoding="utf-8")
    lines = skill_inventory.status_lines(folder)
    assert [line.split()[0] for line in lines] == ["EXIT_UNREAD", "UNREAD_EXIT"]


@LINKABLE
def test_status_lines_pass_over_a_link_out_of_the_skill_beside_a_script_a_command_runs(tmp_path: Path) -> None:
    folder = tmp_path / "skills" / "demo"
    (folder / "bin").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "other.py").write_text("raise SystemExit(5)\n", encoding="utf-8")
    (folder / "bin" / "other.py").symlink_to(outside / "other.py")
    (folder / "SKILL.md").write_text(BIN_EXIT_SKILL.replace("{code}", "5"), encoding="utf-8")
    (folder / "bin" / "demo.py").write_text("raise SystemExit(3)\n", encoding="utf-8")
    lines = skill_inventory.status_lines(folder)
    assert [line.split()[0] for line in lines] == ["EXIT_MISMATCH"]


@pytest.mark.parametrize(
    ("script", "read"),
    [
        pytest.param(
            "import os\nif os.environ.get('X') is None:\n    exit(3)\nexit = print\n",
            (set(), [(3, "exit")]),
            id="a module's binding after the call",
        ),
        pytest.param(
            "def f():\n    exit(3)\nf()\nexit = print\n", (set(), [(2, "exit")]), id="a function reading the module's"
        ),
        pytest.param("exit = print\ndel exit\nexit(3)\n", (set(), [(3, "exit")]), id="a binding deleted"),
        pytest.param(
            "raise SystemExit(3)\nSystemExit = ValueError\n", (set(), [(1, "SystemExit")]), id="SystemExit called"
        ),
        pytest.param(
            "raise SystemExit\nSystemExit = ValueError\n",
            (set(), [(1, "SystemExit")]),
            id="SystemExit raised as itself",
        ),
        pytest.param("class A:\n    exit(3)\n    exit = print\n", (set(), [(2, "exit")]), id="a class body's binding"),
        pytest.param(
            "def g():\n    global exit\n    exit = print\nexit(3)\n", (set(), [(4, "exit")]), id="a global bound later"
        ),
        pytest.param("quit(3)\ndef quit():\n    pass\n", (set(), [(1, "quit")]), id="a definition after the call"),
        pytest.param("exit(3)\nclass exit:\n    pass\n", (set(), [(1, "exit")]), id="a class after the call"),
        pytest.param("exit(3)\nfor exit in x:\n    pass\n", (set(), [(1, "exit")]), id="a loop target after the call"),
        pytest.param("from sys import exit\nexit(3)\n", ({3}, []), id="an import of the exit call its name is"),
        pytest.param("import sys\nexit(3)\n", ({3}, []), id="the builtin, bound nowhere"),
        pytest.param(
            "def f():\n    exit = print\n    exit(3)\n", (set(), [(3, "exit")]), id="a function's own, from its start"
        ),
        pytest.param("def f():\n    print = log\n    exit(3)\n", ({3}, []), id="another name the function binds"),
    ],
)
def test_a_builtin_exit_a_module_or_a_class_binds_may_be_read_before_the_binding_so_its_call_is_unread(
    script: str, read: tuple[set[int], list[tuple[int, str]]]
) -> None:
    # Python reads a name a module or a class body has not yet bound as the builtin, so a call of `exit`, `quit`, or
    # SystemExit before such a binding runs, or after a `del`, exits; the reader read only the binding, as no exit.
    assert skill_inventory.exit_codes(ast.parse(script)) == read


@pytest.mark.parametrize(
    ("script", "read"),
    [
        pytest.param("def stop(quit):\n    quit(3)\n", (set(), [(2, "quit")]), id="quit"),
        pytest.param("def stop(sys):\n    sys.exit(3)\n", (set(), [(2, "sys.exit")]), id="sys"),
        pytest.param("def stop(os):\n    os._exit(3)\n", (set(), [(2, "os._exit")]), id="os"),
        pytest.param("def stop(SystemExit):\n    raise SystemExit(3)\n", (set(), [(2, "SystemExit")]), id="SystemExit"),
        pytest.param("def run(callback):\n    callback(3)\n", (set(), []), id="any other parameter"),
        pytest.param("def run(sys):\n    sys.write(3)\n", (set(), []), id="a method no exit call has"),
        pytest.param("def run(exit):\n    print(exit)\n", (set(), [(2, "exit")]), id="one never called"),
    ],
)
def test_a_parameter_named_as_an_exit_call_or_its_module_called_as_one_is_unread(
    script: str, read: tuple[set[int], list[tuple[int, str]]]
) -> None:
    # A parameter may be given the exit call its name is, so a call of it may exit with its code; it read as none.
    assert skill_inventory.exit_codes(ast.parse(script)) == read


EXITING_MODULE = (
    "import sys\n"
    "CODE = 5\n"
    "def fail(n):\n    sys.exit(n)\n"
    "def three():\n    sys.exit(3)\n"
    "def coded():\n    sys.exit(CODE)\n"
    "leave = sys.exit\n"
    "def make(n):\n    return SystemExit(n)\n"
    "def made():\n    return SystemExit(4)\n"
    "def _die():\n    sys.exit(4)\n"
    "def through():\n    _die()\n"
    "def nested():\n    def inner():\n        sys.exit(6)\n    inner()\n"
    "def first():\n    second()\n    sys.exit(1)\n"
    "def second():\n    first()\n    sys.exit(2)\n"
    "class Job:\n    def __init__(self):\n        sys.exit(7)\n"
    "def ok():\n    return 1\n"
)


@pytest.mark.parametrize(
    ("helper", "code", "expected"),
    [
        pytest.param("import sys\ndef fail():\n    sys.exit(3)\n", 3, [], id="the code it exits with"),
        pytest.param(
            "import sys\nfail = sys.exit\n", 3, ["EXIT_UNREAD", "UNREAD_EXIT"], id="a name bound to an exit call"
        ),
        pytest.param("import sys\ndef fail():\n    sys.exit(3)\n", 7, ["EXIT_MISMATCH"], id="a code no exit gives"),
        pytest.param(
            "from yaml import safe_load as fail\n", 7, ["EXIT_UNREAD", "UNREAD_EXIT"], id="a function it cannot place"
        ),
    ],
)
def test_status_lines_read_a_call_of_a_function_a_script_beside_it_defines(
    tmp_path: Path, helper: str, code: int, expected: list[str]
) -> None:
    folder = tmp_path / "skills" / "demo"
    (folder / "scripts").mkdir(parents=True)
    (folder / "SKILL.md").write_text(IMPORTED_EXIT_SKILL.replace("{code}", str(code)), encoding="utf-8")
    (folder / "scripts" / "errs.py").write_text(helper, encoding="utf-8")
    (folder / "scripts" / "demo.py").write_text("from errs import fail\nfail(3)\n", encoding="utf-8")
    lines = skill_inventory.status_lines(folder)
    assert [line.split()[0] for line in lines] == expected


def test_status_lines_read_a_call_of_a_function_of_a_package_named_as_one_of_python_s_own_as_unread(
    tmp_path: Path,
) -> None:
    # A package the scan does not read, beside the script, is the one Python imports, so its function may exit.
    folder = tmp_path / "skills" / "demo"
    (folder / "scripts" / "json").mkdir(parents=True)
    (folder / "SKILL.md").write_text(IMPORTED_EXIT_SKILL.replace("{code}", "3"), encoding="utf-8")
    (folder / "scripts" / "json" / "__init__.py").write_text(
        "import sys\ndef loads(x):\n    sys.exit(3)\n", encoding="utf-8"
    )
    (folder / "scripts" / "demo.py").write_text("import json\njson.loads('x')\n", encoding="utf-8")
    lines = skill_inventory.status_lines(folder)
    assert [line.split()[0] for line in lines] == ["EXIT_UNREAD", "UNREAD_EXIT"]


THREE = "import sys\ndef three():\n    sys.exit(3)\ndef ok():\n    return 1\n"


REGISTER = "REG = {}\ndef register(k, f):\n    REG[k] = f\n"
GO_REG = "def go():\n    REG['a']()\n"
SINGLE_DISPATCH = (
    "import functools, sys\n@functools.singledispatch\ndef handle(x):\n    return 0\n{register}\ndef _(x: int):\n"
    "    {body}\n"
)


STORED = THREE + REGISTER + "register('a', three)\n"


JOB = "class Job:\n    class Config:\n        pass\n    def __init__(self):\n        sys.exit(4)\n"


def test_an_exit_call_a_function_local_partial_is_given_leaves_sight() -> None:
    # escapes read functools.partial through the module's imports, so a parameter named partial read as it, and the
    # exit call it was given read as kept in sight.
    script = "import sys\nfrom functools import partial\ndef f(partial):\n    p = partial(sys.exit, 3)\n    p()\n"
    assert skill_inventory.exit_codes(ast.parse(script)) == (set(), [(4, "sys.exit")])


def test_distinct_keeps_one_attribute_by_its_name_of_what_a_call_makes() -> None:
    # A name bound to many calls' results holds an attribute of each; one by its name is enough.
    first, second, other = (ast.parse(text, mode="eval").body for text in ("a().exit", "b().exit", "a().quit"))
    found = [skill_inventory.CallTarget(each) for each in (first, second, other)]
    kept = skill_inventory.distinct(found, lambda _callee: 0)
    assert [ast.unparse(each.callee) for each in kept] == ["a().exit", "a().quit"]


@pytest.mark.parametrize(
    ("script", "read"),
    [
        pytest.param(
            "class Usage(SystemExit):\n    pass\nraise Usage(2)\n", (set(), [(1, "Usage")]), id="a raise of a plain one"
        ),
        pytest.param(
            "class Done(SystemExit):\n    pass\nraise Done\n", (set(), [(1, "Done")]), id="a raise of the class"
        ),
        pytest.param(
            "class Done(SystemExit):\n    pass\ndef stop():\n    raise Done(3)\nstop()\n",
            (set(), [(1, "Done")]),
            id="in a function",
        ),
        pytest.param(
            "class Usage(SystemExit):\n    def __init__(self, why):\n        super().__init__(2)\n"
            "        self.why = why\nraise Usage('x')\n",
            ({2}, []),
            id="an __init__ choosing a literal",
        ),
        pytest.param(
            "class A(SystemExit):\n    def __init__(self):\n        super().__init__(2)\nclass B(A):\n    pass\n"
            "raise B()\n",
            ({2}, []),
            id="a subclass of one inheriting its __init__",
        ),
        pytest.param(
            "class Usage(SystemExit):\n    def __init__(self, rc):\n        super().__init__(rc)\nraise Usage(4)\n",
            (set(), [(3, "rc"), (1, "Usage")]),
            id="an __init__ passing its parameter on",
        ),
        pytest.param(
            "class Usage(SystemExit):\n    def __init__(self):\n        super().__init__(2)\n"
            "        self.code = 5\nraise Usage()\n",
            (set(), [(1, "Usage")]),
            id="one that sets its code",
        ),
        pytest.param(
            "class Usage(SystemExit):\n    @property\n    def code(self):\n        return 5\nraise Usage(2)\n",
            (set(), [(1, "Usage")]),
            id="one with a code property",
        ),
        pytest.param(
            "class Done(SystemExit):\n    pass\nL = [Done]\nL[0](3)\n",
            (set(), [(1, "Done")]),
            id="one kept in a list",
        ),
        pytest.param(
            "class Done(SystemExit):\n    pass\nE = Done\nraise E(3)\n",
            (set(), [(1, "Done")]),
            id="a name bound to one",
        ),
        pytest.param(
            "class Done(SystemExit):\n    pass\ndef stop() -> Done:\n    return Done(3)\n",
            (set(), [(1, "Done")]),
            id="one an annotation names",
        ),
        pytest.param(
            "class Usage(SystemExit):\n    def __init__(self, why):\n        super().__init__(2)\n"
            "class BadFlag(Usage):\n    def __init__(self, flag):\n        super().__init__(f'bad {flag}')\n"
            "raise BadFlag('x')\n",
            ({2}, [(4, "BadFlag")]),
            id="an __init__ calling another's",
        ),
        pytest.param(
            "class A(SystemExit):\n    def __init__(self):\n        super().__init__(4)\n"
            "class B(A):\n    def __init__(self):\n        super().__init__()\nraise B()\n",
            ({4}, [(4, "B")]),
            id="an __init__ calling another's with nothing",
        ),
        pytest.param(
            "class Report:\n    def __init__(self, *args):\n        super().__init__(9)\n"
            "class Usage(Report, SystemExit):\n    pass\nraise Usage(3)\n",
            (set(), [(4, "Usage")]),
            id="after a mixin's __init__",
        ),
        pytest.param(
            "class Report:\n    code = 9\nclass Usage(Report, SystemExit):\n    pass\nraise Usage(3)\n",
            (set(), [(3, "Usage")]),
            id="after a mixin's code",
        ),
        pytest.param(
            "class A(SystemExit):\n    pass\nclass B(SystemExit):\n    def __init__(self):\n"
            "        super().__init__(4)\nclass C(A, B):\n    pass\nraise C()\n",
            ({4}, [(1, "A"), (6, "C")]),
            id="two bases, one with an __init__",
        ),
        pytest.param(
            "class A(SystemExit):\n    pass\nclass B(SystemExit):\n    pass\nclass C(A, B):\n    pass\nraise C(3)\n",
            (set(), [(1, "A"), (3, "B"), (5, "C")]),
            id="two bases, neither with an __init__",
        ),
        pytest.param(
            "class Usage(SystemExit, metaclass=Meta):\n    pass\nraise Usage(3)\n",
            (set(), [(1, "Usage")]),
            id="one with a metaclass",
        ),
        pytest.param(
            "def deco(c):\n    c.code = property(lambda s: 9)\n    return c\n@deco\nclass E(SystemExit):\n    pass\n"
            "raise E(3)\n",
            (set(), [(5, "E")]),
            id="one a decorator gives its code",
        ),
        pytest.param(
            "from dataclasses import dataclass\n@dataclass\nclass E(SystemExit):\n    pass\nraise E(3)\n",
            (set(), [(3, "E")]),
            id="a dataclass",
        ),
        pytest.param(
            "def deco(c):\n    c.code = property(lambda s: 9)\n    return c\n@deco\nclass A(SystemExit):\n    pass\n"
            "class B(A):\n    pass\nraise B(3)\n",
            (set(), [(5, "A"), (7, "B")]),
            id="below a decorated one",
        ),
        pytest.param(
            "import typing\n@typing.final\nclass E(SystemExit):\n    pass\nraise E(3)\n",
            (set(), [(3, "E")]),
            id="one any decorator marks",
        ),
        pytest.param(
            "class Usage(SystemExit):\n    @classmethod\n    def of(cls, why):\n        return cls(2)\n"
            "raise Usage.of('bad')\n",
            (set(), [(1, "Usage")]),
            id="one a classmethod makes",
        ),
        pytest.param(
            "class Usage(SystemExit):\n    @classmethod\n    def fail(cls):\n        raise cls(2)\nUsage.fail()\n",
            (set(), [(1, "Usage")]),
            id="one a classmethod raises",
        ),
    ],
)
def test_a_class_of_the_script_s_own_that_subclasses_system_exit_exits_as_system_exit_or_is_unread(
    script: str, read: tuple[set[int], list[tuple[int, str]]]
) -> None:
    # A class's base was read as kept nowhere, so a raise of a SystemExit subclass was read as no exit; a
    # super().__init__ call was read as SystemExit's own however many classes lay between, and an attribute of one,
    # such as a classmethod, was read as kept nowhere, so each read a code Python does not exit with, or none.
    assert skill_inventory.exit_codes(ast.parse(script)) == read


@pytest.mark.parametrize(
    ("script", "unread"),
    [
        pytest.param(
            "import sys\nclass Cli:\n    leave = sys.exit\nCli.leave(2)\n", [(3, "sys.exit")], id="by the class"
        ),
        pytest.param(
            "import sys\nclass Cli:\n    leave = sys.exit\n    def go(self):\n        self.leave(2)\n",
            [(3, "sys.exit")],
            id="by self",
        ),
        pytest.param(
            "import sys\nclass Cli:\n    if quiet:\n        leave = sys.exit\n", [(4, "sys.exit")], id="in a block"
        ),
        pytest.param("import sys\n@sys.exit\nclass Cli:\n    pass\n", [(2, "sys.exit")], id="a class decorator"),
    ],
)
def test_an_exit_call_a_class_body_binds_or_decorates_a_class_with_is_unread(
    script: str, unread: list[tuple[int, str]]
) -> None:
    # A class body's name was read as a name CallTargets follows, but it becomes the class's attribute, and a class's
    # decorator was read as kept nowhere, so either exit was read as no exit.
    assert skill_inventory.exit_codes(ast.parse(script)) == (set(), unread)


@pytest.mark.parametrize(
    ("script", "printed"),
    [
        pytest.param('class A:\n    out = print\nA.out("READY x")\n', ["READY"], id="a class body's name"),
        pytest.param(
            "class A:\n    def __init__(self):\n        self.out = print\n"
            '    def go(self):\n        self.out("READY x")\n',
            ["READY"],
            id="an attribute assigned",
        ),
        pytest.param('class A:\n    out = print\nparser.add("READY x")\n', [], id="another attribute"),
    ],
)
def test_a_print_an_attribute_keeps_may_print_through_an_attribute_by_that_name(
    script: str, printed: list[str]
) -> None:
    # An attribute was always read as the method of what holds it, so a print kept as one printed nothing.
    assert list(skill_inventory.python_facts(script).lines) == printed


@pytest.mark.parametrize(
    ("script", "read"),
    [
        pytest.param(
            "import sys\ndef run_main(f):\n    sys.exit(f())\ndef main():\n    return 3\nrun_main(main)\n",
            ({3}, []),
            id="the script's own run_main",
        ),
        pytest.param(
            "import sys\ndef run_main(f):\n    sys.exit(f())\ndef main():\n    return 3\nrun_main(f=main)\n",
            ({3}, []),
            id="its own by its parameter's keyword",
        ),
        pytest.param(
            "from console import run_main\ndef main():\n    return 3\nrun_main(main=main)\n",
            ({3}, []),
            id="console's by its keyword",
        ),
        pytest.param(
            "from console import run_main\ndef main():\n    return 3\nrun_main(entry=main)\n",
            (set(), [(4, "run_main(entry=main)")]),
            id="by another keyword",
        ),
        pytest.param(
            "from console import run_main\nrun_main(**options)\n",
            (set(), [(2, "run_main(**options)")]),
            id="by unpacked keywords",
        ),
        pytest.param(
            "import sys\nclass App:\n    def run_main(self, f):\n        sys.exit(f())\n"
            "def main():\n    return 3\nApp().run_main(main)\n",
            (set(), [(4, "f()")]),
            id="a method named run_main",
        ),
        pytest.param(
            "import sys\ndef outer():\n    def run_main(f):\n        sys.exit(f())\n    run_main(main)\n"
            "def main():\n    return 3\n",
            (set(), [(4, "f()")]),
            id="a nested run_main",
        ),
    ],
)
def test_a_run_main_given_its_function_by_keyword_or_defined_by_the_script_is_read(
    script: str, read: tuple[set[int], list[tuple[int, str]]]
) -> None:
    # A run_main of the script's own left its exit to its callers, which only console.run_main's calls read, and a
    # call that named its function by keyword read nothing, so either was read as no exit; a method named run_main
    # left its exit to calls that a call by its name never reaches.
    assert skill_inventory.exit_codes(ast.parse(script), reads=every_module) == read


@pytest.mark.parametrize(
    ("script", "unread"),
    [
        pytest.param(
            '& ([scriptblock]::Create("exit 3"))\n', [(1, '[scriptblock]::Create("exit 3"))')], id="a scriptblock"
        ),
        pytest.param(
            "$b = [System.Management.Automation.ScriptBlock]::Create($text)\n",
            [(1, "[System.Management.Automation.ScriptBlock]::Create($text)")],
            id="under its namespace",
        ),
        pytest.param("$b = [scriptblock]::CreateDelegate\n", [], id="another member"),
    ],
)
def test_a_powershell_scriptblock_made_from_a_string_is_an_unread_exit(
    script: str, unread: list[tuple[int, str]]
) -> None:
    # The string was masked, so an exit [scriptblock]::Create runs from one was read as none.
    assert skill_inventory.shell_facts(script, ".ps1").unread == unread


@pytest.mark.parametrize(
    ("script", "printed"),
    [
        pytest.param("try:\n    go()\nexcept E as out:\n    out('READY x')\n", {"READY": 4}, id="a caught exception"),
        pytest.param("match x:\n    case [*out]:\n        out('READY x')\n", {"READY": 3}, id="a starred capture"),
        pytest.param("match x:\n    case {**out}:\n        out('READY x')\n", {"READY": 3}, id="a mapping's rest"),
        pytest.param("match x:\n    case _ as out:\n        out('READY x')\n", {"READY": 3}, id="a capture"),
        pytest.param("out('READY x')\n", {}, id="a name nothing binds"),
    ],
)
def test_a_name_any_binding_holds_may_be_a_print_that_left_sight(script: str, printed: dict[str, int]) -> None:
    # Each name the script binds, by any form bound_name reads, may hold a print a display keeps, and a name it never
    # binds is a builtin or none.
    assert skill_inventory.python_facts(f"handlers = [print]\n{script}").lines == {
        word: line + 1 for word, line in printed.items()
    }


@pytest.mark.parametrize(
    ("script", "printed"),
    [
        pytest.param('write-host "FAILED x"\n', {"FAILED": 1}, id="in lower case"),
        pytest.param("Echo FAILED\n", {"FAILED": 1}, id="capitalized"),
        pytest.param("WRITE-OUTPUT 'READY'\n", {"READY": 1}, id="in upper case"),
        pytest.param('Write-Host "failed x"\n', {}, id="a word in lower case"),
    ],
)
def test_a_powershell_print_is_read_in_any_case(script: str, printed: dict[str, int]) -> None:
    # PowerShell reads command names in any case, but only the names as written printed a word, so the word read as
    # one no script prints.
    assert skill_inventory.shell_facts(script, ".ps1").lines == printed


@pytest.mark.parametrize(
    ("script", "reads", "expected"),
    [
        pytest.param("import os\nmodule = os\nmodule._exit(3)\n", None, (set(), [(2, "os")]), id="os used as a value"),
        pytest.param("import sys\nprint(sys.exit.__name__)\n", None, (set(), []), id="an exit call's __name__"),
        pytest.param("import sys\nprint(sys.exit.__qualname__)\n", None, (set(), []), id="an exit call's __qualname__"),
        pytest.param("import sys\nprint(sys.exit.__module__)\n", None, (set(), []), id="an exit call's __module__"),
        pytest.param("from os.path import *\n_exit(3)\n", None, (set(), []), id="a star import of a dotted module"),
        pytest.param("from os import *\nexit(3)\n", None, ({3}, []), id="a star import that binds no exit's name"),
        pytest.param(
            "from helpers import *\nraise exit\n", every_module, (set(), []), id="a raise of an exit call's name"
        ),
        pytest.param(
            "from yaml import *\nraise SystemExit\n",
            None,
            (set(), [(1, "yaml"), (2, "SystemExit")]),
            id="a raise of SystemExit a star import may rebind",
        ),
        pytest.param(
            "from os import *\nfrom os import _exit\n_exit(3)\n",
            None,
            (set(), [(3, "_exit")]),
            id="a name a star import and an import both bind",
        ),
        pytest.param(
            "import sys\ndef main():\n    if sys.argv:\n        return 3\n    return 4\nsys.exit(main())\n",
            None,
            ({3, 4}, []),
            id="every return of a function",
        ),
        pytest.param("class A(B):\n    pass\nclass B(A):\n    pass\n", None, (set(), []), id="a cycle of bases"),
        pytest.param(
            "from yaml import Base\nclass Stop(Base, Exception):\n"
            "    def __init__(self):\n        super().__init__(7)\n",
            None,
            (set(), [(1, "yaml"), (2, "Stop")]),
            id="another module's base before one of Python's own",
        ),
        pytest.param(
            "class Stale(Exception):\n    def __init__(self):\n        super().__init__('stale')\n",
            None,
            (set(), []),
            id="a builtin base and an __init__ of its own",
        ),
        pytest.param(
            "from yaml import *\nclass Stop(SystemExit):\n    def __init__(self):\n        super().__init__(7)\n"
            "raise Stop()\n",
            None,
            (set(), [(1, "yaml"), (2, "Stop")]),
            id="SystemExit a star import may rebind as a base",
        ),
        pytest.param(
            "class Stop(SystemExit):\n    def __init__(self):\n        super().__init__(code=7)\nraise Stop()\n",
            None,
            ({1}, []),
            id="SystemExit's code given by a keyword it refuses",
        ),
        pytest.param("def handle(error: SystemExit) -> None:\n    pass\n", None, (set(), []), id="an annotation"),
        pytest.param("import os\nshow(os, 'sep')\n", None, (set(), [(2, "os")]), id="os given to another call"),
        pytest.param("import os\nif hasattr(os, 'O_BINARY'):\n    pass\n", None, (set(), []), id="os given to hasattr"),
        pytest.param(
            "import builtins\nimport os\nbuiltins.hasattr(os, 'O_BINARY')\n",
            None,
            (set(), []),
            id="os given to builtins.hasattr",
        ),
        pytest.param("import os\ndef f(module: os) -> None:\n    pass\n", None, (set(), []), id="os as an annotation"),
        pytest.param(
            "import sys\ndef run_main(*, main):\n    sys.exit(main())\ndef go():\n    return 3\nrun_main(main=go)\n",
            None,
            (set(), [(6, "run_main(main=go)")]),
            id="a run_main of its own that takes its function by keyword alone",
        ),
        pytest.param(
            "import helpers.runner\nhelpers.runner.run_main(go)\n",
            every_module,
            (set(), [(2, "helpers.runner.run_main")]),
            id="a run_main of a module in a package",
        ),
    ],
)
def test_each_form_the_exit_reader_reads_gives_its_codes_and_its_unread_exits(
    script: str, reads: Callable[[str], bool] | None, expected: tuple[set[int], list[tuple[int, str]]]
) -> None:
    # Each form pins one reading the exit reader's lines decide: a module used as a value and the data attributes
    # that run nothing, what a star import binds, every return of a function, a cycle of bases, the classes that set a
    # code of their own, the annotations and calls a module or an exit call stays in sight in, and the run_main calls.
    tree = ast.parse(script)
    found = skill_inventory.exit_codes(tree) if reads is None else skill_inventory.exit_codes(tree, reads=reads)
    assert found == expected


def test_an_exit_is_read_through_as_many_calls_as_the_depth_limit_allows_and_unread_where_it_runs_past() -> None:
    # A chain of the script's own functions is read through DEPTH_LIMIT calls, at any point in the script, and a chain
    # one longer is unread at the call past the limit, so the depth each reading reaches is undone after it.
    def chain(prefix: str, links: int, code: int) -> str:
        calls = "".join(f"def {prefix}{index}():\n    return {prefix}{index + 1}()\n" for index in range(links - 1))
        return calls + f"def {prefix}{links - 1}():\n    return {code}\n"

    limit = nesting_depth.DEPTH_LIMIT
    script = "import sys\n" + chain("f", limit, 3) + chain("g", limit + 1, 4) + "sys.exit(f0())\nsys.exit(g0())\n"
    past = 1 + 2 * limit + 2 * limit
    assert skill_inventory.exit_codes(ast.parse(script)) == ({3}, [(past, f"g{limit}()")])


def test_the_scripts_a_script_reaches_are_each_leading_part_of_a_dotted_import_and_its_own_imports(
    tmp_path: Path,
) -> None:
    # Each leading part of a dotted module an import names is a module of its own, a package's __init__ or a module
    # beside it, and each module reached is read for its own imports in turn, from its own folder.
    files = {
        "main.py": "from pkg.mod import thing\nfrom helpers.sub import other\n",
        "pkg/__init__.py": "",
        "pkg/mod.py": "import deep\n",
        "helpers.py": "",
        "pkg/deep.py": "",
    }
    trees = {}
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        trees[skill_inventory.opened_path(path)] = ast.parse(text)
    start = skill_inventory.opened_path(tmp_path / "main.py")
    reached = skill_inventory.reached([start], [], trees, {})
    assert sorted(path.relative_to(start.parent).as_posix() for path in reached) == sorted(files)


def test_a_dotted_module_of_a_package_beside_the_script_is_not_read_as_python_s_own(tmp_path: Path) -> None:
    # Python finds a package beside the script before its own module of that name, so neither the package nor a
    # dotted module of it is Python's own.
    script = tmp_path / "main.py"
    reads = skill_inventory.module_reads(script, [], {}, frozenset({tmp_path / "email"}))
    assert (reads("email"), reads("email.utils"), reads("json.decoder")) == (False, False, True)


@pytest.mark.parametrize("alias", ["exit", "quit", "SystemExit"])
def test_a_print_imported_under_an_exit_call_s_name_that_leaves_sight_prints_what_any_call_is_given(alias: str) -> None:
    # A reference was read as an exit call's name first, so a print imported under one was read as no print, and a
    # line printed through it where it was passed on was not read.
    script = f'from builtins import print as {alias}\nhandle({alias})\ndef go(report):\n    report("READY")\n'
    assert skill_inventory.python_facts(script).lines == {"READY": 4}


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        pytest.param("p = print\nhandle(p)\n", {"READY": 4}, id="a print an assignment binds, given away"),
        pytest.param("def f():\n    p = print\n    handle(p)\n", {"READY": 5}, id="a function's own binding of one"),
        pytest.param("print.__doc__\n", {}, id="a print that holds an attribute"),
        pytest.param("p = print\np.__doc__\n", {}, id="a bound print that holds an attribute"),
        pytest.param(
            "import sys\nsys.argv\nhandle(print)\n", {"READY": 5}, id="a print past a name holding an attribute"
        ),
    ],
)
def test_a_reference_to_a_print_leaves_sight_by_what_is_done_with_it_and_never_by_holding_an_attribute(
    script: str, expected: dict[str, int]
) -> None:
    # A print that leaves sight may be any call, so a line a parameter's call prints is read; what holds an attribute
    # is read as the attribute's own reference, and the walk reads every reference after it.
    report = 'def go(report):\n    report("READY")\n'
    assert skill_inventory.python_facts(script + report).lines == expected


def test_each_attribute_a_print_is_kept_by_is_read_as_a_print_where_it_is_called() -> None:
    # Every escaping reference adds the attributes it is kept by, so the first one's stays beside the last one's.
    script = (
        "class Report:\n    def __init__(self):\n        self.out = print\n        self.err = print\n"
        '    def go(self):\n        self.out("READY")\n        self.err("DONE")\n'
    )
    assert skill_inventory.python_facts(script).lines == {"READY": 6, "DONE": 7}


def test_a_reference_followed_past_the_depth_limit_may_be_a_print() -> None:
    # The chain's links are written deeper than the reference, so the walk meets the reference first and follows the
    # whole chain from it; a chain one link past the limit is read as one that may print, though it ends at len.
    def script(length: int) -> str:
        links = ["a0 = len", *(f"a{index} = a{index - 1}" for index in range(1, length))]
        body = "".join(f"        {link}\n" for link in links)
        return f'handle(a{length - 1})\nif True:\n    if True:\n{body}def go(report):\n    report("READY")\n'

    limit = nesting_depth.DEPTH_LIMIT
    assert skill_inventory.python_facts(script(limit)).lines == {}
    assert skill_inventory.python_facts(script(limit + 1)).lines == {"READY": limit + 6}


def test_the_modules_whose_value_the_exit_reader_reads_as_an_exit_are_those_exit_calls_names() -> None:
    # The exit reader reads sys, os, and builtins taken as a value as an exit, since each holds an exit call; the set
    # is derived from exit_calls' EXIT_CALLS, so an exit call of another module is read the same way once named there.
    assert {"builtins", "os", "sys"} == skill_inventory.EXIT_MODULES
    assert {name.rpartition(".")[0] for name in exit_calls.EXIT_CALLS} - {""} == skill_inventory.EXIT_MODULES


CORE_PATH = '"$(dirname -- "$0")/../../ejryan89-skill-core/scripts'
LOADS = "import importlib\nimport runpy\nimport sys\n\n"


@pytest.mark.parametrize(
    ("name", "script", "settled"),
    [
        pytest.param("tool.sh", f'python3 {CORE_PATH}/stop.py"\nexit 4\n', True, id="a Bash command runs it"),
        pytest.param("tool.sh", f'python3 {CORE_PATH}/other.py"\nexit 4\n', False, id="a Bash command runs another"),
        pytest.param("tool.sh", f'# python3 {CORE_PATH}/stop.py"\nexit 4\n', False, id="a Bash comment names it"),
        pytest.param("tool.sh", f'python3 {CORE_PATH}/$1"\nexit 4\n', True, id="a Bash command builds a core name"),
        pytest.param("tool.sh", "python3 C:stop.py\nexit 4\n", False, id="a Bash command names it with a drive"),
        pytest.param(
            "tool.ps1",
            '& python3 "$PSScriptRoot/../../ejryan89-skill-core/scripts/stop.py"\nexit 4\n',
            True,
            id="a PowerShell command runs it",
        ),
        pytest.param(
            "tool.py",
            'import subprocess\nimport sys\n\nsubprocess.run([sys.executable, "core/stop.py"])\nsys.exit(4)\n',
            True,
            id="a subprocess's argument list names it",
        ),
        pytest.param("tool.py", '"""Runs stop.py."""\nimport sys\n\nsys.exit(4)\n', False, id="a docstring names it"),
        pytest.param(
            "tool.py",
            'import importlib\nimport sys\n\nimportlib.import_module("stop")\nsys.exit(4)\n',
            True,
            id="import_module names it",
        ),
        pytest.param(
            "tool.py",
            "import importlib\nimport sys\n\nimportlib.import_module(sys.argv[1])\nsys.exit(4)\n",
            True,
            id="import_module is given a name no string spells",
        ),
        pytest.param(
            "tool.sh", f'  # python3 {CORE_PATH}/stop.py"\nexit 4\n', False, id="an indented Bash comment names it"
        ),
        pytest.param(
            "tool.sh",
            f'# a note\npython3 {CORE_PATH}/stop.py"\nexit 4\n',
            True,
            id="a Bash command after a comment runs it",
        ),
        pytest.param("tool.sh", 'python3 "stop.py"\nexit 4\n', True, id="a Bash command runs it by a quoted bare name"),
        pytest.param(
            "tool.sh", 'python3 "Xstop.py"\nexit 4\n', False, id="a quoted name holds a letter a quote does not"
        ),
        pytest.param("tool.py", f'{LOADS}__import__("stop")\nsys.exit(4)\n', True, id="__import__ names it"),
        pytest.param("tool.py", f'{LOADS}runpy.run_module("stop")\nsys.exit(4)\n', True, id="run_module names it"),
        pytest.param(
            "tool.py",
            f"{LOADS}runpy.run_path(sys.argv[1])\nsys.exit(4)\n",
            True,
            id="run_path is given a path no string spells",
        ),
        pytest.param(
            "tool.py",
            f'{LOADS}importlib.import_module("other")\nsys.exit(4)\n',
            False,
            id="import_module names another",
        ),
        pytest.param(
            "tool.py", f"{LOADS}importlib.import_module()\nsys.exit(4)\n", True, id="import_module is given nothing"
        ),
        pytest.param(
            "tool.py",
            f"{LOADS}name = sys.argv[1]\nimportlib.import_module(name)\nsys.exit(4)\n",
            True,
            id="import_module is given a name",
        ),
        pytest.param(
            "tool.py",
            f'{LOADS}TARGET = "core/stop.py"\n\ndef go():\n    importlib.import_module("other")\n\nsys.exit(4)\n',
            True,
            id="a string names it before a load names another",
        ),
        pytest.param(
            "tool.py",
            f'{LOADS}ARGS = ["core/stop.py", "core/missing.py"]\nsys.exit(4)\n',
            True,
            id="a string names it before one names no script",
        ),
    ],
)
def test_a_core_script_a_skill_s_script_runs_or_loads_by_name_is_reached(
    tmp_path: Path, name: str, script: str, settled: bool
) -> None:
    # Only Python imports reached a core script, so one a Bash or PowerShell command, a subprocess, or import_module
    # names was unreached and its exit hid nothing; a name only a comment or a docstring gives runs nothing, and a
    # load or a core path by a name no literal gives may be any core script, so each of them is reached. A name with
    # a drive, which Windows joins to its drive rather than to the folder, is never resolved, so it reaches nothing.
    # Every name a script gives adds what it reaches, a comment anywhere on its line or before it included.
    folder = tmp_path / "skills" / "alpha"
    files = {
        folder / "SKILL.md": "---\nname: alpha\n---\nIt exits 3 when the plan is stale.\n",
        folder / "scripts" / name: script,
        tmp_path / "skills" / "ejryan89-skill-core" / "scripts" / "stop.py": "import sys\n\nsys.exit(3)\n",
        tmp_path / "skills" / "ejryan89-skill-core" / "scripts" / "other.py": "import sys\n\nsys.exit(0)\n",
    }
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    lines = [line.split(" ")[0] for line in skill_inventory.status_lines(folder) if line.startswith("EXIT_")]
    assert lines == ([] if settled else ["EXIT_MISMATCH"])


def test_a_name_a_script_runs_is_resolved_once_and_never_with_a_drive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Windows joins `C:stop.py` to its drive's current folder rather than to the folder, so resolving it would read a
    # place outside the skill and core folders; a name the script repeats is resolved once per folder.
    core = tmp_path / "core"
    stop = core / "stop.py"
    resolved: list[Path] = []
    opened = skill_inventory.opened_path

    def recording(path: Path) -> Path:
        resolved.append(path)
        return opened(path)

    monkeypatch.setattr(skill_inventory, "opened_path", recording)
    text = 'python3 "$CORE/stop.py"\npython3 "$CORE/stop.py"\npython3 C:stop.py\n'
    found = skill_inventory.named_scripts(tmp_path / "tool.sh", text, None, [core], {opened(stop): None})
    assert (found, sorted(path.name for path in resolved)) == ({opened(stop)}, ["stop.py", "stop.py"])


@pytest.mark.parametrize("name", ["tool.sh", "tool.ps1"])
def test_a_script_line_is_a_comment_only_where_its_hash_follows_spaces_and_tabs(tmp_path: Path, name: str) -> None:
    # Bash reads a `#` as a comment's only after a space or a tab, so a line whose `#` follows a form feed, a vertical
    # tab, U+001C to U+001F, U+00A0, or U+3000, which str.lstrip skips, runs. A PowerShell line whose `#` follows
    # another blank pwsh skips, such as U+00A0, is read as code too, which reads more of it, never less. A `#` after
    # a word's character, as in `X#`, is part of that word in both shells.
    core = tmp_path / "core"
    stop = skill_inventory.opened_path(core / "stop.py")
    command = ' ; python3 "$CORE/stop.py"\n'
    for lead in ("\x0c", "\x0b", "\x1c", "\x1d", "\x1e", "\x1f", "\xa0", chr(0x3000), " \x0c", "\t\xa0", "X", " X"):
        text = f"{lead}#{command}"
        assert skill_inventory.named_scripts(tmp_path / name, text, None, [core], {stop: None}) == {stop}, repr(lead)
    # The nearest forms a comment holds: a `#` at the line's start, or after spaces and tabs alone.
    for lead in ("", " ", "\t", "  \t "):
        text = f"{lead}#{command}"
        assert skill_inventory.named_scripts(tmp_path / name, text, None, [core], {stop: None}) == set(), repr(lead)


def test_a_path_run_path_is_given_is_read_as_a_path_and_a_module_no_script_holds_reaches_nothing(
    tmp_path: Path,
) -> None:
    # run_path runs a file, so its string is read by its file name and never as a module's dotted name, which would
    # find `stop/py.py`; a load of a module no script holds reaches nothing, and adds no placeholder for one.
    core = tmp_path / "core"
    package = skill_inventory.opened_path(core / "stop" / "py.py")
    scripts = {package: None}
    for text in ('import runpy\nrunpy.run_path("stop.py")\n', 'import importlib\nimportlib.import_module("missing")\n'):
        tree = ast.parse(text)
        assert skill_inventory.named_scripts(tmp_path / "tool.py", text, tree, [core], scripts) == set()


def test_a_name_an_import_binds_as_a_print_and_an_assignment_rebinds_may_print_where_it_leaves_sight() -> None:
    # `out` is the print an import binds unless the branch rebinds it, so the name itself is kept beside what the
    # assignment binds, and a line the function it is handed to prints is read.
    script = (
        "import sys\nfrom builtins import print as out\n\nif sys.argv[1:]:\n    out = len\nhandle(out)\n\n\n"
        'def go(report):\n    report("READY")\n'
    )
    assert skill_inventory.python_facts(script).lines == {"READY": 10}


def test_no_pattern_reads_a_run_of_a_skill_s_text_again() -> None:
    a_name = "a name's own characters, as written, which repeat nothing, and what may follow them once"
    known = {
        "skill_inventory.PROSE_REFERENCE": (
            ["LEAD"],
            "each lookbehind asks for the text's start or a character no path holds, so none starts inside a path",
        ),
        "skill_inventory.re.compile in powershell_views": (["UNKNOWN"], "a line break, one quote of a class, and an @"),
        "skill_inventory.re.finditer in subagent_mentions": (["UNKNOWN"], a_name),
        "skill_inventory.re.search in status_lines": (["UNKNOWN"], a_name),
    }
    assert_known_shapes(known, skill_inventory)


@pytest.mark.parametrize(
    ("old", "new", "method", "texts"),
    [
        pytest.param(
            r"\s*(?:&&|\|\||\||\\)\s*$",
            skill_inventory.COMMAND_JOIN,
            "search",
            short_texts("a &|\\\n", 5),
            id="a-command-s-join",
        ),
        pytest.param(
            r"`([^`\n]*\s[^`\n]*)`:\s([^.]*)",
            skill_inventory.DECOMPOSED_VALUE,
            "search",
            short_texts("`a :.\t", 6),
            id="a-decomposed-value",
        ),
        pytest.param(
            r"[^\s;&|<>()*`]+\.(?:bash|cjs|js|mjs|ps1|py|sh|ts)",
            skill_inventory.SCRIPT_FILE,
            "search",
            short_texts(["a", ".", ".py", ".sh", " ", "`", ";", ".js"], 5),
            id="a-script-s-name",
        ),
        pytest.param(
            r"[\w./{}$-]*scripts/[\w.-]+\.(?:py|sh|bash|ps1|js|mjs|cjs|ts|rb|pl|php)(?![\w-])",
            skill_inventory.SCRIPT_PATH,
            "search",
            short_texts(["scripts/", "a", ".", "/", " ", ".py", "-", "$"], 5),
            id="a-script-s-path",
        ),
        pytest.param(
            r"^(-\s+)?([A-Za-z][\w-]*)\s*:(?:\s+(.*))?$",
            skill_inventory.HOOK_KEY,
            "match",
            short_texts("a-: \n", 6),
            id="a-hook-s-key",
        ),
    ],
)
def test_a_pattern_written_again_matches_as_it_did(
    old: str, new: re.Pattern[str], method: str, texts: Iterator[str]
) -> None:
    assert_matched_alike(re.compile(old, new.flags), new, method, texts)


@pytest.mark.parametrize(
    ("old", "new", "texts"),
    [
        pytest.param(
            r"(?i)\bread <[^>]*\bprompt\b[^>]*>|\bread <[^>]+>,?\s+and follow it\b",
            skill_inventory.RUNTIME_PROMPT,
            short_texts(["read <", "prompt", ">", " ", "a", ",", " and follow it", "<"], 5),
            id="a-runtime-prompt",
        ),
        pytest.param(
            r"(?i)[\w`]+,\s+\Z", skill_inventory.LISTED_NOUN_BEFORE, short_texts("a`, .\n", 6), id="a-listed-noun"
        ),
        pytest.param(
            r"(?i)`--[\w-]+[^`\n]*`[^.;]{0,40}?\bfor each `(?!--)[^`\n]+`"
            r"|\bfor each `(?!--)[^`\n]+`[^.;]{0,60}?`--[\w-]+[^`\n]*`",
            dict(skill_inventory.PROSE_CUES)["assembled-arguments"],
            short_texts(["`--a", "`", "b", "-", " for each "], 6),
            id="an-assembled-argument",
        ),
        pytest.param(
            r"^[ \t]*(?:[-*+]|[0-9]{1,9}[.)])[ \t]+\*\*`[a-z][^`]*\s[^`]*`",
            dict(skill_inventory.PROSE_CUES)["parsed-output"],
            short_texts("` a\n", 7, ("- **`a", "1. **`")),
            id="an-item-keyed-on-a-message",
        ),
        pytest.param(
            r"(?i)(?:^[ \t]*(?:(?:[-*+]|[0-9]{1,9}[.)]))?[ \t]*|[.:;]\s+|\b(?:then|and)\s+)"
            r"print\s+`[^`]*<[^`>]+>[^`]*`",
            dict(skill_inventory.PROSE_CUES)["hand-drafted"],
            short_texts("<>`a", 7, ("print `", " \t- \tprint `", ". print `", "a print `")),
            id="a-form-the-agent-prints",
        ),
    ],
)
def test_a_pattern_asked_only_whether_it_matches_answers_as_it_did(
    old: str, new: re.Pattern[str], texts: Iterator[str]
) -> None:
    earlier = re.compile(old)
    for text in texts:
        assert (new.search(text) is None) == (earlier.search(text) is None), text


def test_an_interpreter_is_found_where_the_earlier_pattern_found_it() -> None:
    earlier = re.compile(
        r"(?<![\w.{}$/\\-])[\"']?(?:[\w.:~/\\-]*[/\\])?"
        r"(\{\{PYTHON\}\}|python(?:\d+(?:\.\d+)*)?|py|node|pwsh|powershell)(?:\.exe)?[\"']?(?=\s|$|[`|;&)])",
        re.IGNORECASE,
    )

    def read(pattern: re.Pattern[str], text: str) -> object:
        # Its callers read the program's name, the match's end, and whether a whole word is one, never where it starts.
        whole = pattern.fullmatch(text)
        return [(found.span(1), found.end()) for found in pattern.finditer(text)], whole and whole.span(1)

    for text in short_texts(["py", "/", "\\", ":", "~", "$", "{", '"', " ", ".", "a", ".exe", "-"], 4):
        assert read(skill_inventory.INTERPRETER, text) == read(earlier, text), text


def test_a_prompt_s_lead_ends_where_the_earlier_pattern_ended_it() -> None:
    earlier = re.compile(r"(?i)\bprompts?\b[^`\"\n]*?:\s*")
    for text in short_texts(["prompt", "s", ":", " ", "`", '"', "a"], 6):
        ends = [found.end("blanks") for found in skill_inventory.SUBAGENT_PROMPT_LEAD.finditer(text)]
        assert ends == [found.end() for found in earlier.finditer(text)], text


def test_a_command_s_script_in_the_skill_s_folder_is_the_one_the_earlier_pattern_read() -> None:
    earlier = re.compile(r"\$\{CLAUDE_SKILL_DIR\}/([^\"'\s]+\.py)")
    for text in short_texts(["${CLAUDE_SKILL_DIR}/", ".py", "a", " ", '"', "$"], 6):
        assert skill_inventory.SKILL_DIR_SCRIPT.findall(text) == earlier.findall(text), text


def test_a_status_word_s_start_at_a_string_s_end_is_the_one_the_earlier_pattern_read() -> None:
    earlier = re.compile(r"([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*_)$")
    for text in short_texts("A1_a\n", 7):
        assert [skill_inventory.word_prefix(text)] == (earlier.findall(text) or [""]), text


# Pieces of a line that made a reader of its negations go over the line again for each: a negator, a negated action, and
# a sentence that names a subagent and starts none.
@pytest.mark.parametrize(
    ("read", "piece"),
    [
        (skill_inventory.negated_ranges, "not "),
        (skill_inventory.negated_ranges, "if not "),
        (skill_inventory.negated_ranges, "`a` "),
        (partial(skill_inventory.affirmed, re.compile("read")), "not read "),
        (partial(skill_inventory.affirmed, re.compile("read")), "not a, or read "),
        (skill_inventory.starts_subagent, "not a subagent "),
        (skill_inventory.starts_subagent, "Not a subagent. "),
        (skill_inventory.starts_subagent, "if a subagent "),
        (skill_inventory.starts_subagent, "is a subagent, "),
        (skill_inventory.without_subagent_prompts, 'subagent prompt: "a" '),
    ],
)
def test_a_line_eight_times_as_long_is_judged_in_about_eight_times_the_work(
    read: Callable[[str], object], piece: str
) -> None:
    assert_steps_in_proportion(read, piece * 200, piece * 1600, 8, derived_bound(8, 60))
    assert_reads_per_character(read, piece * 1600, 60, [skill_inventory, markdown_sections])


@pytest.mark.parametrize("between", ["\n", "\n`Read` "])
@pytest.mark.parametrize("name", ["mcp__a__{}", "mcp__a__{}*"])
def test_a_skill_naming_eight_times_the_tools_is_read_in_about_eight_times_the_work(
    tmp_path: Path, name: str, between: str
) -> None:
    def text(count: int) -> str:
        names = [name.format(f"{number:04}") for number in range(count)]
        return f"---\nname: x\nallowed-tools: {' '.join(names)}\n---\n{between.join(names)}\n"

    def read(skill: str) -> None:
        skill_inventory.tools(write(tmp_path / "SKILL.md", skill))

    assert_steps_in_proportion(read, text(40), text(320), 8, derived_bound(8, 60))


@pytest.mark.parametrize("name", ["mcp__a__{}", "`mcp__a__{}`"])
def test_a_line_naming_many_tools_is_read_once_for_all_of_them(name: str) -> None:
    named = [name.format(f"{number:04}") for number in range(320)]
    names = [name.strip("`") for name in named]

    def read(line: str) -> list[str]:
        return skill_inventory.line_references(line, None, names, [])

    assert read(" ".join(named)) == names
    assert_reads_per_character(read, " ".join(named), 60, [skill_inventory, markdown_sections])


def test_a_blanked_text_loses_every_character_a_stretch_holds_and_keeps_the_rest_in_place() -> None:
    places = [(start, end) for start in range(5) for end in range(start, 5)]
    for size in range(4):
        for stretches in combinations_with_replacement(places, size):
            held = {index for start, end in stretches for index in range(start, end)}
            expected = "".join(" " if index in held else character for index, character in enumerate("abcd"))
            assert skill_inventory.blanked("abcd", stretches) == expected, stretches


def test_a_line_s_tools_are_those_the_module_docstring_s_rules_name() -> None:
    names = ["Read", "WebFetch", "mcp__a", "mcp__a__*", "a.b"]

    def named(name: str, line: str) -> bool:
        escaped = re.escape(name)
        spans = [span.text.strip().strip("\"'") for span in markdown_sections.code_spans(line)]
        return (
            any(re.match(rf"{escaped}(?:$|[\s(])", span) for span in spans)
            or re.search(rf"(?<![\w-]){escaped}(?:\(|\s+(?:tools?|calls?|invocations?)\b)", line) is not None
            or (name not in ("Read", "a.b") and re.search(rf"(?<![\w-]){escaped}(?![\w-])", line) is not None)
        )

    for text in short_texts([*names, "`", " ", "(", "-", ".", " tool", "é", "'"], 4):
        expected = [name for name in names if named(name, text)]
        assert skill_inventory.line_references(text, None, names, []) == expected, text


def test_a_negation_reaches_what_the_rule_above_negator_says() -> None:
    def reach(line: str, start: int, end: int, at: int) -> int:
        for subordinator in skill_inventory.SUBORDINATOR.finditer(line, start, at):
            closing = skill_inventory.SUBORDINATE_END.search(line, subordinator.end(), end)
            if (closing.start() if closing else end) > at:
                return closing.start() if closing else end
        return end

    for text in short_texts(["not ", "if ", ", ", "or ", "read ", ". "], 5):
        bounds = [0, *(match.end() for match in skill_inventory.CLAUSE_END.finditer(text)), len(text)]
        ranges = [
            (negator.end(), reach(text, start, end, negator.start()))
            for start, end in pairwise(bounds)
            for negator in skill_inventory.NEGATOR.finditer(text, start, end)
        ]
        assert skill_inventory.negated_ranges(text) == ranges, text


def test_a_negated_action_is_one_a_negation_heads_or_lists() -> None:
    directly = re.compile(r"(?i)\s*(?:to\s+)?")
    listed = re.compile(r"(?i)(?:,\s*(?:(?:or|and|nor)\s+)?|\s(?:or|and|nor)\s+)$")
    for text in short_texts(["not", " ", "if ", ",", "or ", "to ", "read", ". "], 5):
        ranges = skill_inventory.negated_ranges(text)
        affirmed = any(
            not any(
                start <= read.start() < end
                and (directly.fullmatch(text[start : read.start()]) or listed.search(text[start : read.start()]))
                for start, end in ranges
            )
            for read in re.finditer("read", text)
        )
        assert skill_inventory.affirmed(re.compile("read"), text) == affirmed, text


def test_a_mention_of_a_subagent_is_judged_by_its_whole_sentence() -> None:
    # Each rule that reads the sentence before the mention, read there rather than from the places nearest the mention.
    def subordinate(before: str) -> bool:
        return any(
            not re.search(r"(?i)at\s\Z", before[: opened.start()])
            and not skill_inventory.SUBORDINATE_END.search(before, opened.end())
            for opened in skill_inventory.SUBORDINATOR.finditer(before)
        )

    def governed(text: str, start: int, at: int) -> bool:
        comma = text.rfind(",", start, at)
        return comma < 0 or re.match(r"(?i)\s*(?:or|nor)\s", text[comma + 1 :]) is not None

    def starts(text: str, at: int) -> bool:
        if skill_inventory.SUBAGENT_SUBJECT_OF_BE.match(text, at + len("subagent")):
            return False
        before = re.split(r"(?<=[.!?;])\s+(?=[A-Z`*(])", text[:at])[-1]
        if any(start <= at < end and governed(text, start, at) for start, end in skill_inventory.negated_ranges(text)):
            return False
        return skill_inventory.SUBAGENT_PASSIVE_AGENT.search(before) is not None or not (
            skill_inventory.SUBAGENT_PREDICATE.search(before)
            or skill_inventory.SUBAGENT_RELATIVE.search(re.split("[,;:]", before)[-1])
            or subordinate(before)
        )

    pieces = ["not ", "if ", "at once ", ", ", "or ", ". The ", "that runs ", "is ", "by ", "a subagent "]
    for text in short_texts(pieces, 4):
        line = f"{text}a subagent"
        expected = any(starts(line, mention.start()) for mention in re.finditer("subagent", line))
        assert skill_inventory.starts_subagent(line) == expected, line
