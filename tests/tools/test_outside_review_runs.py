"""Regression suite for tools/outside_review.py's due, prompt, and record commands and tools/outside_review_runs.py
under them: what each area holds unread, the prompt a run gives an agent, and the record a run leaves."""

from __future__ import annotations

import contextlib
import io
import json
import signal
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

import console

import file_presence
import json_reader
import pytest
from fixture_template import FixtureTemplate
from git_client import GitClient, GitError
from markdown_sections import markdown_section
from release_tags import last_release
from tree_removal import remove_tree

from tools import outside_review, outside_review_runs

REPOSITORY = Path(__file__).resolve().parents[2]
RECORD = "docs/outside-reviews.json"
GUARD = "skills/ejryan89-code-review-core/scripts/review_guard.py"
STATE = "skills/ejryan89-code-review-core/scripts/review_state.py"
REVIEW = "skills/review-prs/SKILL.md"


def git(directory: Path, *arguments: str) -> str:
    result = GitClient().run(arguments, directory=directory)
    assert result.returncode == 0, f"git {' '.join(arguments)} failed: {result.stderr}"
    return result.stdout.strip()


def write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")


def lines_of(count: int, word: str = "value") -> str:
    return "".join(f"{word}_{number} = {number}\n" for number in range(count))


def build(root: Path) -> None:
    git(root, "init", "--quiet", "--initial-branch=main")
    git(root, "config", "user.name", "Fixture")
    git(root, "config", "user.email", "fixture@example.com")
    write(
        root,
        {
            "source.json": "{}\n",
            ".claude/skills/alpha/SKILL.md": "alpha\n",
            "deployer/plan.py": "plan = 1\n",
            REVIEW: "review\n",
        },
    )
    git(root, "add", "--all")
    git(root, "commit", "--quiet", "-m", "first release")
    git(root, "tag", "v0.1.0")
    write(root, {RECORD: json.dumps({"start": git(root, "rev-parse", "HEAD"), "runs": []}, indent=2) + "\n"})
    git(root, "add", "--all")
    git(root, "commit", "--quiet", "-m", "start the record")


FIXTURE = FixtureTemplate("outside-review-runs", build)


class RunsTestCase(unittest.TestCase):
    """A hub, a linked worktree on its `main` commit where the commands run, and clones made as a test asks."""

    @override
    def setUp(self) -> None:
        self.temporary = Path(tempfile.mkdtemp(prefix="outside-review-test-")).resolve()
        self.addCleanup(remove_tree, self.temporary)
        self.hub = FIXTURE.copy(self.temporary / "hub checkout")
        self.root = self.temporary / "linked checkout"
        git(self.hub, "worktree", "add", "--quiet", "--detach", str(self.root))
        self.start = git(self.root, "rev-parse", "v0.1.0^{commit}")
        self.clones = 0
        # Recording a run leaves Ctrl+C ignored until its process ends, which here is the whole suite's.
        self.addCleanup(signal.signal, signal.SIGINT, signal.getsignal(signal.SIGINT))

    def commit(self, files: dict[str, str], message: str = "change") -> str:
        write(self.root, files)
        git(self.root, "add", "--all")
        git(self.root, "commit", "--quiet", "-m", message)
        return git(self.root, "rev-parse", "HEAD")

    def clone(self, commit: str = "HEAD") -> Path:
        self.clones += 1
        clone = self.temporary / f"clone {self.clones}"
        head = git(self.root, "rev-parse", commit)
        git(self.temporary, "clone", "--quiet", "--no-checkout", str(self.root), str(clone))
        git(clone, "checkout", "--quiet", "--detach", head)
        return clone

    def run_main(
        self, *arguments: str, root: Path | None = None, today: date = date(2026, 3, 4)
    ) -> tuple[int, list[str]]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = outside_review.main([*arguments, "--root", str(root or self.root)], today=lambda: today)
        return code, output.getvalue().splitlines()

    def due(self, *arguments: str) -> list[str]:
        code, lines = self.run_main("due", *arguments)
        self.assertEqual(0, code, lines)
        return lines

    def prompt(self, *arguments: str, commit: str = "HEAD") -> tuple[Path, list[str]]:
        clone = self.clone(commit)
        code, lines = self.run_main("prompt", *arguments, "--clone", str(clone))
        self.assertEqual(0, code, lines)
        return clone, lines

    def prompt_of(self, clone: Path) -> str:
        return (clone / ".outside-review" / "prompt.md").read_text(encoding="utf-8")

    def diff_of(self, clone: Path) -> str:
        return (clone / ".outside-review" / "changes.diff").read_text(encoding="utf-8")

    def report(self, clone: Path, coverage: dict[str, str]) -> Path:
        report = clone / ".outside-review" / "report.md"
        body = [f'COVERAGE {how} "{path}"' for path, how in coverage.items()]
        report.write_text(
            "\n".join(["## Findings", "", "None.", "", "## Coverage", "", *body]) + "\n", encoding="utf-8"
        )
        return report

    def record(self, clone: Path, *arguments: str, minutes: int = 9, agent: str = "codex") -> tuple[int, list[str]]:
        return self.run_main("record", "--clone", str(clone), "--agent", agent, "--minutes", str(minutes), *arguments)

    def read(
        self, clone: Path, coverage: dict[str, str], *, found: tuple[int, int, int] = (1, 1, 0), minutes: int = 9
    ) -> list[str]:
        reported, confirmed, missed = map(str, found)
        counts = ("--reported", reported, "--confirmed", confirmed, "--missed", missed)
        code, lines = self.record(clone, "--report", str(self.report(clone, coverage)), *counts, minutes=minutes)
        self.assertEqual(0, code, lines)
        return lines

    def runs(self) -> list[dict[str, Any]]:
        document = json.loads((self.root / RECORD).read_text(encoding="utf-8"))
        runs: list[dict[str, Any]] = document["runs"]
        return runs

    def keep(self, message: str = "record a run") -> None:
        self.commit({}, message)


class CountTests(RunsTestCase):
    def test_nothing_is_due_below_the_threshold_and_an_area_is_due_at_it(self) -> None:
        self.commit({"deployer/plan.py": lines_of(2499)})
        lines = self.due()
        self.assertIn(f"AREA deployer 2499 2500 {self.start}", lines)
        self.assertEqual("NOTHING_DUE", lines[-1])
        self.commit({"deployer/other.py": "one = 1\n"})
        self.assertEqual("DUE deployer 2500", self.due()[-1])

    def test_lines_added_and_removed_again_since_the_last_reading_are_not_counted(self) -> None:
        self.commit({"deployer/other.py": lines_of(3000)})
        self.commit({"deployer/other.py": "one = 1\n", "deployer/plan.py": ""})
        self.assertIn(f"AREA deployer 1 2500 {self.start}", self.due())

    def test_tests_documents_and_every_file_under_tests_are_left_out_of_the_count(self) -> None:
        self.commit(
            {
                "skills/beta/scripts/test_beta.py": lines_of(3000),
                "tests/validation/policy.py": lines_of(3000),
                "conftest.py": lines_of(3000),
                "docs/guide.md": lines_of(3000),
                "skills/beta/scripts/run.sh": "echo one\n",
                ".github/workflows/check.yml": "on: push\n",
                ".github/workflows/other.yaml": "on: push\n",
                "tools/start.ps1": "Get-Date\n",
            }
        )
        lines = self.due()
        self.assertIn(f"AREA other-skills 1 2500 {self.start}", lines)
        self.assertIn(f"AREA infrastructure 3 2500 {self.start}", lines)
        self.assertEqual("NOTHING_DUE", lines[-1])

    def test_the_risky_files_are_counted_beside_their_area_and_due_sooner(self) -> None:
        self.commit({GUARD: lines_of(1000)})
        lines = self.due()
        self.assertIn(f"AREA code-review 1000 2500 {self.start}", lines)
        self.assertIn(f"AREA risky 1000 1000 {self.start}", lines)
        self.assertEqual("DUE risky 1000", lines[-1])

    def test_a_recorded_commit_the_checkout_does_not_hold_is_refused(self) -> None:
        self.commit({"deployer/plan.py": lines_of(10)})
        away = git(self.root, "rev-parse", "HEAD")
        git(self.root, "checkout", "--quiet", "--detach", "HEAD~1")
        self.commit({RECORD: json.dumps({"start": away, "runs": []}) + "\n"})
        code, lines = self.run_main("due")
        self.assertEqual((1, [f"FAILED HEAD does not hold {away}, which {RECORD} counts from"]), (code, lines))


class PromptTests(RunsTestCase):
    def test_the_prompt_names_the_range_and_each_changed_file_but_the_tests(self) -> None:
        self.commit(
            {
                "deployer/plan.py": "plan = 2\n",
                "deployer/new `file`.py": "new = 1\n",
                "agents/reviewer.md": "reviewer\n",
                "deployer/test_plan.py": "test = 1\n",
                "tools/worktrees.py": "tool = 1\n",
            }
        )
        head = git(self.root, "rev-parse", "HEAD")
        clone, lines = self.prompt("deployer")
        folder = clone / ".outside-review"
        self.assertEqual(
            [
                f"HEAD {head}",
                f"RANGE deployer {self.start}",
                "FILES 3",
                f'PROMPT "{(folder / "prompt.md").as_posix()}"',
                f'DIFF "{(folder / "changes.diff").as_posix()}"',
            ],
            lines,
        )
        prompt = self.prompt_of(clone)
        self.assertIn('- M `"deployer/plan.py"`', prompt)
        self.assertIn('- A `"deployer/new \\u0060file\\u0060.py"`', prompt)
        self.assertIn('- A `"agents/reviewer.md"`', prompt)
        for left_out in ("test_plan.py", "worktrees.py"):
            self.assertNotIn(left_out, prompt)
        self.assertIn(self.start, prompt)
        self.assertIn(head, prompt)
        diff = self.diff_of(clone)
        self.assertIn("+plan = 2", diff)
        self.assertIn("+new = 1", diff)
        self.assertNotIn("test = 1", diff)

    def test_the_prompt_asks_for_what_the_record_and_the_triage_need(self) -> None:
        self.commit({"deployer/plan.py": "plan = 2\n"})
        clone, _ = self.prompt("deployer")
        prompt = self.prompt_of(clone)
        for asked in (
            "Change nothing",
            "reproduction",
            "which of this repository's own checks should have caught it",
            "no file in this repository writes",
            'COVERAGE read "deployer/plan.py"',
            "a file you call `not-read` is given to another reader, and one you call `read` or `skimmed` is given to "
            "nobody",
        ):
            self.assertIn(asked, prompt)

    def test_a_risky_prompt_says_what_each_group_can_lose(self) -> None:
        self.commit({GUARD: "guard = 1\n"})
        clone, _ = self.prompt("risky")
        prompt = self.prompt_of(clone)
        self.assertTrue(prompt.startswith("# Outside review: the risky files\n"), prompt)
        risks = "\n".join(f"- **{name}**: {what}" for name, what in outside_review_runs.RISKS)
        self.assertIn(f"Ask of each, where it applies:\n\n{risks}\n\n## What not to report\n", prompt)

    def test_two_small_areas_share_a_prompt_each_with_its_own_range(self) -> None:
        self.commit(
            {"deployer/left.py": "left = 1\n", "deployer/plan.py": "plan = 2\n", "tools/worktrees.py": "tool = 1\n"}
        )
        clone, _ = self.prompt("deployer")
        self.read(clone, {"deployer/plan.py": "read"})
        self.keep()
        read_at = self.runs()[0]["to"]
        head = self.commit({"deployer/plan.py": "plan = 3\n"})
        clone, lines = self.prompt("deployer", "infrastructure")
        self.assertIn(f"RANGE deployer {read_at}", lines)
        self.assertIn(f"RANGE infrastructure {self.start}", lines)
        prompt = self.prompt_of(clone)
        self.assertTrue(
            prompt.startswith(
                "# Outside review: the deployer and the repository's infrastructure and documents\n\nYou are reading "
            ),
            prompt,
        )
        self.assertIn(
            f"## What to read\n\nRead what changed in `{self.start}..{head}`, `{read_at}..{head}`. This clone has the "
            "last commit checked out, and `.outside-review/changes.diff` holds the whole diff of the files below, so "
            "you need no git. Each path is a JSON string in code formatting. `A` is an added file, `M` a changed one, "
            'and `D` a deleted one.\n\n- A `"deployer/left.py"`\n- M `"deployer/plan.py"`\n'
            f'- A `"{RECORD}"`\n- A `"tools/worktrees.py"`\n\n'
            "Read each file with its change, and whatever calls it",
            prompt,
        )
        self.assertIn("names.\n\n## What not to report\n", prompt)
        diff = self.diff_of(clone)
        self.assertIn("-plan = 2", diff)
        self.assertIn("+tool = 1", diff)
        self.assertEqual(4, sum(line.startswith("diff --git ") for line in diff.splitlines()))
        every = dict.fromkeys(("deployer/left.py", "deployer/plan.py", RECORD, "tools/worktrees.py"), "read")
        self.assertEqual("RECORDED read deployer infrastructure codex", self.read(clone, every)[0])
        self.assertEqual({"deployer/left.py": self.start}, self.runs()[-1]["carried"])

    def test_text_and_names_outside_ascii_reach_the_prompt_the_diff_and_the_record(self) -> None:
        # A letter no file system stores as two characters, and a byte that is no UTF-8.
        (self.root / "deployer" / "latin.py").write_bytes(b"name = '\xe9'\n")
        self.commit({"deployer/\u00f8.py": "name = '\u00f8'\n"})
        clone, _ = self.prompt("deployer")
        folder = clone / ".outside-review"
        prompt, diff = (folder / "prompt.md").read_bytes(), (folder / "changes.diff").read_bytes()
        self.assertIn('- A `"deployer/\u00f8.py"`\n'.encode(), prompt)
        self.assertIn("+name = '\u00f8'\n".encode(), diff)
        self.assertIn(b"+name = '?'\n", diff)
        self.assertNotIn(b"\r", prompt + diff)
        self.read(clone, {"deployer/latin.py": "read"})
        self.assertEqual(["deployer/\u00f8.py"], self.runs()[0]["unread"])
        text = (self.root / RECORD).read_bytes().decode("utf-8")
        self.assertEqual(json.dumps(json.loads(text), indent=2, ensure_ascii=False) + "\n", text)

    def test_an_area_with_nothing_unread_has_no_prompt(self) -> None:
        clone = self.clone()
        code, lines = self.run_main("prompt", "deployer", "--clone", str(clone))
        self.assertEqual((1, ["FAILED deployer holds no changed file to read"]), (code, lines))
        self.assertFalse((clone / ".outside-review").exists())

    def test_an_area_with_no_file_in_the_part_asked_for_has_no_prompt(self) -> None:
        self.commit({REVIEW: "review, changed\n"})
        clone = self.clone()
        code, lines = self.run_main("prompt", "code-review", "--part", "risky", "--clone", str(clone))
        self.assertEqual((1, ["FAILED code-review holds no changed file in its risky part"]), (code, lines))
        self.assertFalse((clone / ".outside-review").exists())

    def test_only_a_clone_of_its_own_is_written_into(self) -> None:
        self.commit({"deployer/plan.py": "plan = 2\n"})
        for folder, reason in (
            (self.root, "is a checkout this one shares its Git directory with, not a throwaway clone"),
            (self.hub, "is a checkout this one shares its Git directory with, not a throwaway clone"),
            (self.temporary, "is not the top of a Git checkout"),
        ):
            with self.subTest(folder=folder.name):
                code, lines = self.run_main("prompt", "deployer", "--clone", str(folder))
                self.assertEqual((1, [f"FAILED {folder.as_posix()} {reason}"]), (code, lines))
                self.assertFalse((folder / ".outside-review").exists())

    @unittest.skipIf(
        sys.platform == "win32", "a symbolic link needs a privilege there, and only work on this repository runs this"
    )
    def test_a_link_to_a_checkout_hides_neither_that_it_is_this_one_nor_that_it_is_a_clone(self) -> None:
        clone = self.clone()
        link, clone_link = self.temporary / "hub link", self.temporary / "clone link"
        link.symlink_to(self.hub, target_is_directory=True)
        clone_link.symlink_to(clone, target_is_directory=True)

        class Linked(GitClient):
            """Git answering for the folder `asked` with each path as it runs through `link`, not `real`."""

            def __init__(self, asked: Path, real: Path, link: Path) -> None:
                super().__init__()
                self.asked, self.real, self.link = asked, real, link

            @override
            def rev_parse_paths(
                self, options: Sequence[str], *, directory: str | Path, timeout: float | None = None
            ) -> list[Path] | None:
                found = super().rev_parse_paths(options, directory=directory, timeout=timeout)
                if directory != self.asked or found is None:
                    return found
                return [self.link / path.resolve().relative_to(self.real) for path in found]

        for case, client, root, folder in (
            ("the folder is a link", GitClient(), self.root, link),
            ("git answers for the folder through a link", Linked(self.hub, self.hub, link), self.root, self.hub),
            ("git answers for this checkout through a link", Linked(link, self.hub, link), link, self.hub),
        ):
            with self.subTest(case), self.assertRaises(outside_review_runs.ReviewError) as refused:
                outside_review_runs.refuse_unless_throwaway(client, root, folder)
            self.assertIn("is a checkout this one shares its Git directory with", str(refused.exception))
        outside_review_runs.refuse_unless_throwaway(GitClient(), self.root, clone_link)
        outside_review_runs.refuse_unless_throwaway(Linked(clone, clone, clone_link), self.root, clone)

    def test_a_clone_git_cannot_answer_for_is_refused_with_its_reason(self) -> None:
        with (
            mock.patch.object(GitClient, "rev_parse_paths", side_effect=GitError("the clone broke")),
            self.assertRaises(outside_review_runs.audit.AuditError) as refused,
        ):
            outside_review_runs.refuse_unless_throwaway(GitClient(), self.root, self.hub)
        self.assertEqual("git rev-parse: the clone broke", str(refused.exception))

    def test_a_clone_that_already_holds_a_prompt_is_refused_so_its_report_stays(self) -> None:
        self.commit({"deployer/plan.py": "plan = 2\n"})
        clone, _ = self.prompt("deployer")
        report = self.report(clone, {})
        before = report.read_bytes()
        code, lines = self.run_main("prompt", "deployer", "--clone", str(clone))
        self.assertEqual(1, code)
        self.assertIn("already holds a prompt", lines[-1])
        self.assertEqual(before, report.read_bytes())

    def test_a_prompt_for_no_one_scope_is_a_usage_error(self) -> None:
        for arguments, reason in (
            ((), "only one of them"),
            (("deployer", "--whole"), "only one of them"),
            (("--whole", "--part", "risky"), "--part goes with areas"),
            (("risky", "code-review"), "risky is read alone"),
            (("risky", "--part", "rest"), "risky is read alone"),
        ):
            with self.subTest(arguments=arguments):
                errors = io.StringIO()
                with self.assertRaises(SystemExit) as stopped, contextlib.redirect_stderr(errors):
                    self.run_main("prompt", *arguments, "--clone", str(self.temporary))
                self.assertEqual(2, stopped.exception.code)
                self.assertIn(reason, errors.getvalue())


class RecordTests(RunsTestCase):
    def test_a_reading_is_recorded_and_moves_where_its_area_counts_from(self) -> None:
        head = self.commit({"deployer/plan.py": lines_of(2500), "tools/worktrees.py": "tool = 1\n"})
        clone, _ = self.prompt("deployer")
        lines = self.read(clone, {"deployer/plan.py": "read"}, found=(3, 1, 0))
        self.assertEqual(["RECORDED read deployer codex", "RUNS 1 10"], lines)
        given = json.loads((clone / ".outside-review" / "scope.json").read_text(encoding="utf-8"))
        self.assertEqual(
            [
                {
                    "date": "2026-03-04",
                    "agent": "codex",
                    "minutes": 9,
                    "outcome": "read",
                    "reported": 3,
                    "confirmed": 1,
                    "missed": 0,
                    "from": {"deployer": self.start},
                    "carried": {},
                    "to": head,
                    "whole": None,
                    "repeat": False,
                    "unread": [],
                    "id": given["id"],
                }
            ],
            self.runs(),
        )
        self.keep()
        lines = self.due()
        self.assertIn(f"AREA deployer 0 2500 {head}", lines)
        self.assertIn(f"AREA infrastructure 1 2500 {self.start}", lines)

    def test_a_file_not_read_or_left_out_of_the_coverage_is_in_the_next_prompt_with_its_older_range(self) -> None:
        self.commit({f"deployer/{name}.py": lines_of(900, name) for name in ("one", "two", "three")})
        clone, _ = self.prompt("deployer")
        lines = self.read(clone, {"deployer/one.py": "read", "deployer/two.py": "not-read"})
        self.assertIn('UNREAD deployer "deployer/three.py"', lines)
        self.assertIn('UNREAD deployer "deployer/two.py"', lines)
        self.keep()
        lines = self.due()
        self.assertIn('UNREAD deployer "deployer/two.py"', lines)
        self.assertTrue(any(line.startswith("AREA deployer 1800 2500 ") for line in lines), lines)
        self.commit({"deployer/one.py": lines_of(901, "one")})
        clone, _ = self.prompt("deployer")
        diff = self.diff_of(clone)
        self.assertIn("+two_0 = 0", diff)
        self.assertNotIn("+one_0 = 0", diff)
        self.assertIn("+one_900 = 900", diff)
        self.read(clone, {"deployer/one.py": "read"})
        self.keep()
        lines = self.due()
        self.assertIn('UNREAD deployer "deployer/two.py"', lines)
        self.assertTrue(any(line.startswith("AREA deployer 1800 2500 ") for line in lines), lines)

    def test_a_second_agent_s_run_of_the_same_range_never_makes_a_file_unread_again(self) -> None:
        self.commit({"deployer/one.py": "one = 1\n", "deployer/two.py": "two = 2\n", "deployer/three.py": "x = 3\n"})
        first, _ = self.prompt("deployer")
        second, _ = self.prompt("deployer")
        self.read(first, {"deployer/one.py": "read"})
        report = self.report(second, {"deployer/two.py": "read"})
        counts = ("--reported", "1", "--confirmed", "0", "--missed", "0")
        self.assertEqual(0, self.record(second, "--report", str(report), *counts, agent="copilot")[0])
        self.keep()
        unread = [line for line in self.due() if line.startswith("UNREAD")]
        self.assertEqual(['UNREAD deployer "deployer/three.py"'], unread)

    def test_a_run_prompted_before_a_later_reading_was_recorded_moves_nothing_back(self) -> None:
        self.commit({"deployer/one.py": "one = 1\n"})
        early, _ = self.prompt("deployer")
        head = self.commit({"deployer/two.py": "two = 2\n"})
        late, _ = self.prompt("deployer")
        self.read(late, {"deployer/one.py": "read", "deployer/two.py": "read"})
        self.read(early, {"deployer/one.py": "read"})
        self.keep()
        self.assertIn(f"AREA deployer 0 2500 {head}", self.due())

    def test_the_coverage_is_read_however_the_agent_marks_up_its_lines(self) -> None:
        files = [f"deployer/{name}.py" for name in ("one", "two", "three", "four")]
        self.commit(dict.fromkeys(files, "x = 1\n"))
        clone, _ = self.prompt("deployer")
        report = clone / ".outside-review" / "report.md"
        coverage = (
            f'- COVERAGE read "{files[0]}"\n`COVERAGE read "{files[1]}"`\nCOVERAGE skimmed {files[2]}\n'
            f"* COVERAGE read: `{files[3]}`\n"
        )
        report.write_bytes(b"A quote \x93 that is no UTF-8.\n" + coverage.encode())
        code, lines = self.record(
            clone, "--report", str(report), "--reported", "1", "--confirmed", "0", "--missed", "0"
        )
        self.assertEqual((0, ["RECORDED read deployer codex", "RUNS 1 10"]), (code, lines))

    def test_a_run_that_shows_no_reading_is_recorded_as_short_and_leaves_the_area_due(self) -> None:
        self.commit({"deployer/plan.py": lines_of(2500)})
        for coverage, found, minutes in (
            ({}, (0, 0, 0), 30),
            ({}, (2, 1, 0), 30),
            ({"deployer/plan.py": "not-read"}, (0, 0, 0), 30),
            ({"deployer/plan.py": "read"}, (0, 0, 0), 4),
        ):
            with self.subTest(coverage=coverage, found=found, minutes=minutes):
                clone, _ = self.prompt("deployer")
                lines = self.read(clone, coverage, found=found, minutes=minutes)
                self.assertEqual("RECORDED short deployer codex", lines[0])
                self.keep()
                self.assertEqual("DUE deployer 2500", self.due()[-1])
        self.assertIn("NOT_READ deployer short codex 4", self.due())

    def test_a_quiet_run_of_five_minutes_that_covers_its_files_is_a_reading(self) -> None:
        self.commit({"deployer/plan.py": lines_of(2500)})
        clone, _ = self.prompt("deployer")
        lines = self.read(clone, {"deployer/plan.py": "read"}, found=(0, 0, 0), minutes=5)
        self.assertEqual("RECORDED read deployer codex", lines[0])

    def test_a_refusal_and_a_failure_leave_the_area_due_and_count_against_the_allowance(self) -> None:
        self.commit({"deployer/plan.py": lines_of(2500)})
        for outcome in ("refused", "failed"):
            clone, _ = self.prompt("deployer")
            code, lines = self.record(clone, "--outcome", outcome)
            self.assertEqual((0, f"RECORDED {outcome} deployer codex"), (code, lines[0]))
            self.assertEqual([0, 0, 0], [self.runs()[-1][name] for name in ("reported", "confirmed", "missed")])
            self.keep()
        lines = self.due()
        self.assertIn("NOT_READ deployer refused codex 1", lines)
        self.assertIn("NOT_READ deployer failed codex 1", lines)
        self.assertIn("RUNS 2 10", lines)
        self.assertEqual("DUE deployer 2500", lines[-1])

    def test_a_refused_area_can_be_split_and_the_rest_stays_unread(self) -> None:
        self.commit({GUARD: "guard = 1\n", REVIEW: "review, changed\n"})
        clone, lines = self.prompt("code-review", "--part", "risky")
        self.assertIn("FILES 1", lines)
        prompt = self.prompt_of(clone)
        self.assertIn(GUARD, prompt)
        self.assertNotIn(f'"{REVIEW}"', prompt)
        self.assertIn(f'UNREAD code-review "{REVIEW}"', self.read(clone, {GUARD: "read"}))
        self.keep()
        clone, lines = self.prompt("code-review")
        self.assertIn("FILES 1", lines)
        self.assertIn(f'"{REVIEW}"', self.prompt_of(clone))

    def test_what_the_earlier_reading_missed_makes_one_more_reading_due_and_no_more(self) -> None:
        self.commit({GUARD: lines_of(1000), REVIEW: "review, changed\n"})
        head = git(self.root, "rev-parse", "HEAD")
        clone, _ = self.prompt("code-review")
        self.read(clone, {GUARD: "read", REVIEW: "read"})
        self.keep()
        self.assertFalse([line for line in self.due() if line.startswith("REPEAT")])
        clone, _ = self.prompt("risky", commit=head)
        self.read(clone, {GUARD: "read"}, found=(2, 1, 1))
        self.keep()
        self.assertEqual(f"REPEAT risky {head}", self.due()[-1])
        code, lines = self.run_main("prompt", "--repeat", "--clone", str(self.clone()))
        self.assertEqual(1, code)
        self.assertIn(f"check the clone out at {head}", lines[-1])
        clone, lines = self.prompt("--repeat", commit=head)
        self.assertIn(f"RANGE risky {self.start}", lines)
        self.read(clone, {GUARD: "read"}, found=(1, 1, 1))
        self.keep()
        self.assertTrue(self.runs()[-1]["repeat"])
        self.assertEqual("NOTHING_DUE", self.due()[-1])

    def test_a_repeat_after_an_area_run_reads_its_risky_files_alone(self) -> None:
        head = self.commit({GUARD: "guard = 1\n", REVIEW: "review, changed\n"})
        clone, _ = self.prompt("code-review")
        self.read(clone, {GUARD: "read", REVIEW: "read"}, found=(1, 1, 1))
        self.keep()
        self.assertEqual(f"REPEAT code-review {head}", self.due()[-1])
        clone, lines = self.prompt("--repeat", commit=head)
        self.assertIn("FILES 1", lines)
        self.assertNotIn(f'"{REVIEW}"', self.prompt_of(clone))

    def repeat(self, head: str) -> tuple[list[str], str]:
        """The lines and the diff of the repeat prompt due at `head`."""
        self.keep()
        clone, lines = self.prompt("--repeat", commit=head)
        return lines, self.diff_of(clone)

    def repeat_beside(self, left: str) -> None:
        """Check the repeat of a run whose range another run, recorded first, covered but for a file it calls `left`."""
        head = self.commit({GUARD: "guard = 1\n", STATE: "state = 1\n"})
        first, _ = self.prompt("risky")
        second, _ = self.prompt("risky")
        self.read(first, {GUARD: "read", STATE: left})
        self.read(second, {GUARD: "read", STATE: "read"}, found=(1, 1, 1))
        lines, diff = self.repeat(head)
        self.assertIn(f"RANGE risky {self.start}", lines)
        self.assertIn("FILES 2", lines)
        self.assertIn("+guard = 1", diff)
        self.assertIn("+state = 1", diff)

    def test_a_repeat_reads_the_run_s_own_range_when_another_run_of_it_was_recorded_first(self) -> None:
        self.repeat_beside("read")

    def test_a_repeat_reads_more_than_the_files_an_earlier_run_of_its_range_left_unread(self) -> None:
        self.repeat_beside("not-read")

    def test_a_repeat_reads_a_file_the_run_carried_from_the_commit_the_run_read_it_from(self) -> None:
        self.commit({GUARD: "guard = 1\n", STATE: "state = 1\n"})
        first, _ = self.prompt("risky")
        beside, _ = self.prompt("risky")
        self.read(first, {GUARD: "read"})
        self.keep()
        head = self.commit({GUARD: "guard = 2\n"})
        carrying, _ = self.prompt("risky")
        # Takes the carried file off the unread ones after `carrying` was given it.
        self.read(beside, {STATE: "read"})
        self.read(carrying, {GUARD: "read", STATE: "read"}, found=(1, 1, 1))
        self.assertEqual({STATE: self.start}, self.runs()[-1]["carried"])
        self.keep()
        clone, lines = self.prompt("--repeat", commit=head)
        diff = self.diff_of(clone)
        self.assertIn("FILES 2", lines)
        self.assertIn("+state = 1", diff)
        self.assertIn("-guard = 1", diff)
        self.assertIn("+guard = 2", diff)
        self.read(clone, {GUARD: "read", STATE: "read"})
        self.assertEqual({STATE: self.start}, self.runs()[-1]["carried"])

    def test_a_repeat_of_a_run_that_read_no_risky_file_reads_what_it_read(self) -> None:
        head = self.commit({GUARD: "guard = 1\n", REVIEW: "review, changed\n"})
        clone, _ = self.prompt("code-review", "--part", "rest")
        self.read(clone, {REVIEW: "read"}, found=(1, 1, 1))
        lines, diff = self.repeat(head)
        self.assertIn("FILES 1", lines)
        self.assertIn("+review, changed", diff)

    def test_one_repeat_reads_again_what_two_runs_of_one_range_read(self) -> None:
        head = self.commit({GUARD: "guard = 1\n", STATE: "state = 1\n"})
        first, _ = self.prompt("risky")
        second, _ = self.prompt("risky")
        self.read(first, {GUARD: "read"}, found=(1, 1, 1))
        self.read(second, {STATE: "read"}, found=(1, 1, 1))
        self.keep()
        self.assertEqual([f"REPEAT risky {head}"], [line for line in self.due() if line.startswith("REPEAT ")])
        clone, lines = self.prompt("--repeat", commit=head)
        self.assertIn("FILES 2", lines)
        self.read(clone, {GUARD: "read", STATE: "read"}, found=(1, 1, 1))
        self.keep()
        self.assertEqual("NOTHING_DUE", self.due()[-1])

    def split_runs(self) -> tuple[str, Path, Path]:
        """The commit an area split in two is read at, and the clones of its risky part and of the rest, both prompted
        before either is recorded."""
        head = self.commit({GUARD: "guard = 1\n", REVIEW: "review, changed\n"})
        return head, self.prompt("code-review", "--part", "risky")[0], self.prompt("code-review", "--part", "rest")[0]

    def test_one_repeat_of_a_split_area_reads_the_risky_part_and_the_rest(self) -> None:
        head, risky, rest = self.split_runs()
        self.read(risky, {GUARD: "read"}, found=(1, 1, 1))
        self.read(rest, {REVIEW: "read"}, found=(1, 1, 1))
        self.keep()
        clone, lines = self.prompt("--repeat", commit=head)
        self.assertIn("FILES 2", lines)
        self.read(clone, {GUARD: "read"})
        lines, diff = self.repeat(head)
        self.assertIn("FILES 1", lines)
        self.assertIn("+review, changed", diff)

    def test_a_repeat_settles_only_the_runs_recorded_before_it(self) -> None:
        head, risky, rest = self.split_runs()
        self.read(risky, {GUARD: "read"}, found=(1, 1, 1))
        self.keep()
        clone, _ = self.prompt("--repeat", commit=head)
        self.read(clone, {GUARD: "read"})
        self.read(rest, {REVIEW: "read"}, found=(1, 1, 1))
        self.keep()
        self.assertEqual(f"REPEAT code-review {head}", self.due()[-1])
        clone, lines = self.prompt("--repeat", commit=head)
        self.assertIn("FILES 1", lines)
        self.read(clone, {REVIEW: "read"})
        self.keep()
        self.assertEqual("NOTHING_DUE", self.due()[-1])

    def test_two_readings_of_an_area_up_to_one_commit_from_two_starts_are_two_repeats(self) -> None:
        head = self.commit({GUARD: "guard = 1\n", REVIEW: "review, changed\n"})
        clone, _ = self.prompt("code-review", "--part", "risky")
        self.read(clone, {GUARD: "read"}, found=(1, 1, 1))
        clone, _ = self.prompt("code-review", "--part", "rest", commit=head)
        self.read(clone, {REVIEW: "read"}, found=(1, 1, 1))
        self.keep()
        due = f"REPEAT code-review {head}"
        self.assertEqual([due, due], [line for line in self.due() if line.startswith("REPEAT ")])
        for path, left in ((GUARD, [due]), (REVIEW, [])):
            clone, _ = self.prompt("--repeat", commit=head)
            self.assertIn(f'"{path}"', self.prompt_of(clone))
            self.read(clone, {path: "read"})
            self.keep()
            self.assertEqual(left, [line for line in self.due() if line.startswith("REPEAT ")])

    def test_what_a_repeat_left_unread_stays_due_as_a_repeat_of_its_own(self) -> None:
        head = self.commit({GUARD: "guard = 1\n", STATE: "state = 1\n"})
        clone, _ = self.prompt("risky")
        self.read(clone, {GUARD: "read", STATE: "read"}, found=(1, 1, 1))
        self.keep()
        clone, _ = self.prompt("--repeat", commit=head)
        self.read(clone, {GUARD: "read"})
        self.keep()
        self.assertEqual(f"REPEAT risky {head}", self.due()[-1])
        clone, lines = self.prompt("--repeat", commit=head)
        self.assertIn("FILES 1", lines)
        self.assertIn(f'"{STATE}"', self.prompt_of(clone))
        self.read(clone, {STATE: "read"})
        self.keep()
        self.assertEqual("NOTHING_DUE", self.due()[-1])

    def test_a_repeat_with_none_due_is_refused(self) -> None:
        code, lines = self.run_main("prompt", "--repeat", "--clone", str(self.clone()))
        self.assertEqual((1, ["FAILED no run is due a repeat reading"]), (code, lines))

    def test_counts_that_contradict_each_other_or_the_outcome_are_refused_and_nothing_is_written(self) -> None:
        self.commit({"deployer/plan.py": "plan = 2\n"})
        clone, _ = self.prompt("deployer")
        report = str(self.report(clone, {"deployer/plan.py": "read"}))
        before = (self.root / RECORD).read_bytes()
        for arguments, reason in (
            (("--reported", "1", "--confirmed", "2", "--missed", "0", "--report", report), "more findings confirmed"),
            (("--reported", "2", "--confirmed", "1", "--missed", "2", "--report", report), "more findings missed"),
            (("--outcome", "refused", "--reported", "1"), "takes no report and no counts"),
            (("--reported", "1", "--confirmed", "1", "--missed", "0"), "needs --report"),
            (("--confirmed", "0", "--missed", "0", "--report", report), "needs --report"),
            (("--reported", "1", "--missed", "0", "--report", report), "needs --report"),
            (("--reported", "1", "--confirmed", "1", "--report", report), "needs --report"),
        ):
            with self.subTest(arguments=arguments):
                code, lines = self.record(clone, *arguments)
                self.assertEqual(1, code)
                self.assertIn(reason, lines[-1])
        self.assertEqual(before, (self.root / RECORD).read_bytes())

    def test_a_run_recorded_while_another_is_being_written_is_refused_and_neither_is_lost(self) -> None:
        self.commit({"deployer/plan.py": "plan = 2\n", "tools/worktrees.py": "tool = 1\n"})
        first, second = self.prompt("deployer")[0], self.prompt("infrastructure")[0]
        write_record = outside_review_runs.write_record
        beside: list[tuple[int, list[str]]] = []

        def interrupted(root: Path, record: outside_review_runs.Record) -> None:
            if not beside:
                beside.append((0, []))
                beside[0] = self.record(second, "--outcome", "failed")
            write_record(root, record)

        with mock.patch.object(outside_review_runs, "write_record", interrupted):
            self.assertEqual(0, self.record(first, "--outcome", "failed")[0])
        reason = f"another run is writing a record of {self.root.as_posix()}; run this again once it has ended"
        self.assertEqual([(1, [f"FAILED {reason}"])], beside)
        self.assertEqual(
            (0, ["RECORDED failed infrastructure codex", "RUNS 2 10"]), self.record(second, "--outcome", "failed")
        )
        self.assertEqual([{"deployer": self.start}, {"infrastructure": self.start}], [r["from"] for r in self.runs()])
        self.assertEqual(f"M {RECORD}", git(self.root, "status", "--porcelain"))

    def test_a_run_whose_release_git_cannot_name_is_not_recorded_so_a_retry_counts_it_once(self) -> None:
        self.commit({"deployer/plan.py": "plan = 2\n"})
        clone, _ = self.prompt("deployer")
        with mock.patch.object(outside_review_runs, "last_release", side_effect=GitError("the tags broke")):
            refused = self.record(clone, "--outcome", "failed")
        self.assertEqual((1, ["FAILED git for-each-ref: the tags broke"]), refused)
        self.assertEqual([], self.runs())
        self.assertEqual("RUNS 1 10", self.record(clone, "--outcome", "failed")[1][-1])

    def test_an_interrupt_once_the_write_has_begun_reports_the_run_recorded_and_a_retry_counts_it_once(self) -> None:
        self.commit({"deployer/plan.py": "plan = 2\n"})
        clone, _ = self.prompt("deployer")
        write_record = outside_review_runs.write_record

        def interrupted(root: Path, record: outside_review_runs.Record) -> None:
            signal.raise_signal(signal.SIGINT)
            write_record(root, record)
            signal.raise_signal(signal.SIGINT)

        recorded = ["RECORDED failed deployer codex", "RUNS 1 10"]
        with mock.patch.object(outside_review_runs, "write_record", interrupted):
            self.assertEqual((0, recorded), self.as_the_program(clone, "--outcome", "failed"))
        written = (self.root / RECORD).read_bytes()
        self.assertEqual((0, recorded), self.as_the_program(clone, "--outcome", "failed"))
        self.assertEqual(written, (self.root / RECORD).read_bytes())
        self.assertEqual(1, len(self.runs()))

    def test_an_interrupt_before_the_write_records_nothing_and_a_retry_counts_the_run_once(self) -> None:
        self.commit({"deployer/plan.py": "plan = 2\n"})
        clone, _ = self.prompt("deployer")

        def interrupted(git: GitClient, root: Path, commit: str) -> str | None:
            signal.raise_signal(signal.SIGINT)
            return last_release(git, root, commit)

        with mock.patch.object(outside_review_runs, "last_release", interrupted):
            self.assertEqual((130, ["FAILED interrupted"]), self.as_the_program(clone, "--outcome", "failed"))
        self.assertEqual([], self.runs())
        self.assertEqual("RUNS 1 10", self.record(clone, "--outcome", "failed")[1][-1])

    def as_the_program(self, clone: Path, *arguments: str) -> tuple[int, list[str]]:
        """The record command as its program ends, an interrupt included: its exit status and the lines it prints."""
        run = ("record", "--root", str(self.root), "--clone", str(clone), "--agent", "codex", "--minutes", "9")
        output = io.StringIO()
        # Python's own handler, which a suite started in the background of a shell, where SIGINT is ignored, lacks.
        signal.signal(signal.SIGINT, signal.default_int_handler)
        with contextlib.redirect_stdout(output), pytest.raises(SystemExit) as ended:
            console.run_main(lambda: outside_review.main([*run, *arguments]))
        assert isinstance(ended.value.code, int)
        return ended.value.code, output.getvalue().splitlines()

    def test_a_retry_after_other_runs_prints_what_it_recorded_and_writes_nothing(self) -> None:
        self.commit({"deployer/plan.py": "plan = 2\n", "deployer/other.py": "one = 1\n"})
        first, second = self.prompt("deployer")[0], self.prompt("deployer")[0]
        printed = self.read(first, {"deployer/plan.py": "read"})
        self.assertEqual(["RECORDED read deployer codex", 'UNREAD deployer "deployer/other.py"', "RUNS 1 10"], printed)
        # Another clone's run alike in every count is a run of its own.
        self.assertEqual("RUNS 2 10", self.read(second, {"deployer/plan.py": "read"})[-1])
        written = (self.root / RECORD).read_bytes()
        self.assertEqual([*printed[:-1], "RUNS 2 10"], self.read(first, {"deployer/plan.py": "read"}))
        self.assertEqual(written, (self.root / RECORD).read_bytes())

    def test_a_retry_on_a_later_day_prints_what_it_recorded_and_writes_nothing(self) -> None:
        self.commit({"deployer/plan.py": "plan = 2\n"})
        clone, _ = self.prompt("deployer")
        run = ("record", "--clone", str(clone), "--agent", "codex", "--minutes", "9", "--outcome", "failed")
        recorded = (0, ["RECORDED failed deployer codex", "RUNS 1 10"])
        self.assertEqual(recorded, self.run_main(*run))
        written = (self.root / RECORD).read_bytes()
        self.assertEqual(recorded, self.run_main(*run, today=date(2026, 3, 5)))
        self.assertEqual(written, (self.root / RECORD).read_bytes())
        self.assertEqual(1, len(self.runs()))

    def test_a_recorded_run_given_another_result_is_refused_and_the_record_stays(self) -> None:
        self.commit({"deployer/plan.py": "plan = 2\n"})
        clone, _ = self.prompt("deployer")
        self.assertEqual(0, self.record(clone, "--outcome", "failed")[0])
        written = (self.root / RECORD).read_bytes()
        reason = f"{RECORD} already holds this run with another result, as run 1; correct it there"
        self.assertEqual((1, [f"FAILED {reason}"]), self.record(clone, "--outcome", "refused"))
        self.assertEqual(written, (self.root / RECORD).read_bytes())

    def test_recording_leaves_each_earlier_run_as_it_was_one_with_no_id_included(self) -> None:
        self.commit({"deployer/plan.py": "plan = 2\n"})
        head = git(self.root, "rev-parse", "HEAD")
        earlier = {
            "date": "2026-03-04",
            "agent": "codex",
            "minutes": 9,
            "outcome": "failed",
            "reported": 0,
            "confirmed": 0,
            "missed": 0,
            "from": {"deployer": self.start},
            "carried": {},
            "to": head,
            "whole": None,
            "repeat": False,
            "unread": [],
        }
        self.commit({RECORD: json.dumps({"start": self.start, "runs": [earlier]}, indent=2) + "\n"})
        clone, _ = self.prompt("deployer")
        self.assertEqual("RUNS 2 10", self.record(clone, "--outcome", "failed")[1][-1])
        self.assertEqual(list(earlier.items()), list(self.runs()[0].items()))
        given = json.loads((clone / ".outside-review" / "scope.json").read_text(encoding="utf-8"))
        self.assertEqual(given["id"], self.runs()[1]["id"])

    def test_a_run_that_read_a_commit_the_checkout_does_not_hold_is_not_recorded(self) -> None:
        head = self.commit({"deployer/plan.py": "plan = 2\n"})
        clone, _ = self.prompt("deployer")
        git(self.root, "checkout", "--quiet", "--detach", "HEAD~1")
        reason = f"HEAD does not hold {head}, which the run read; record it where that commit is merged"
        self.assertEqual((1, [f"FAILED {reason}"]), self.record(clone, "--outcome", "failed"))
        self.assertEqual([], self.runs())

    def test_the_main_checkout_is_never_written(self) -> None:
        self.commit({"deployer/plan.py": "plan = 2\n"})
        clone, _ = self.prompt("deployer")
        git(self.hub, "merge", "--quiet", "--ff-only", git(self.root, "rev-parse", "HEAD"))
        code, lines = self.run_main(
            "record", "--clone", str(clone), "--agent", "codex", "--minutes", "1", "--outcome", "failed", root=self.hub
        )
        self.assertEqual(1, code)
        self.assertIn("the main checkout", lines[-1])
        self.assertEqual("", git(self.hub, "status", "--porcelain"))

    def test_a_clone_with_no_prompt_or_a_changed_run_file_is_refused(self) -> None:
        self.commit({"deployer/plan.py": "plan = 2\n"})
        code, lines = self.record(self.clone(), "--outcome", "failed")
        self.assertEqual(1, code)
        self.assertRegex(lines[-1], r"^FAILED cannot read .*/\.outside-review/scope\.json: ")
        clone, _ = self.prompt("deployer")
        scope = clone / ".outside-review" / "scope.json"
        written = json.loads(scope.read_text(encoding="utf-8"))
        for changed, reason in (
            ({"to": 1}, "must have exactly carried, files, from, id, repeat, to, whole"),
            ({**written, "to": "main"}, "has a to that is not a full commit"),
            ({**written, "id": ""}, "has an id that is not one prompt gives"),
        ):
            with self.subTest(changed=changed):
                scope.write_text(json.dumps(changed) + "\n", encoding="utf-8")
                code, lines = self.record(clone, "--outcome", "failed")
                self.assertEqual((1, [f"FAILED {scope.as_posix()} {reason}"]), (code, lines))

    def test_a_report_that_cannot_be_read_is_refused_with_the_system_s_reason(self) -> None:
        self.commit({"deployer/plan.py": "plan = 2\n"})
        clone, _ = self.prompt("deployer")
        report = clone / ".outside-review" / "report.md"
        counts = ("--reported", "1", "--confirmed", "1", "--missed", "0")
        read_regular = file_presence.read_regular

        def broken(path: Path) -> bytes:
            if path == report:
                raise OSError(5, "the disk broke")
            return read_regular(path)

        with mock.patch.object(file_presence, "read_regular", broken):
            code, lines = self.record(clone, "--report", str(report), *counts)
        self.assertEqual((1, [f"FAILED cannot read the report {report.as_posix()}: the disk broke"]), (code, lines))

    def test_the_program_names_a_folder_whose_name_is_no_text_in_its_reason(self) -> None:
        clone = self.temporary / "missing \udcff"
        run = ("--clone", str(clone), "--agent", "codex", "--minutes", "1", "--outcome", "failed")
        arguments = ("record", "--root", str(self.root), *run)
        finished = subprocess.run(
            [sys.executable, "-B", str(REPOSITORY / "tools" / "outside_review.py"), *arguments],
            capture_output=True,
            check=False,
        )
        self.assertEqual((1, b""), (finished.returncode, finished.stderr))
        named = f"FAILED cannot read {self.temporary.as_posix()}/missing ?/.outside-review/scope.json: ".encode()
        self.assertTrue(finished.stdout.startswith(named), finished.stdout)
        self.assertTrue(finished.stdout.endswith(b"\n") and b"\r" not in finished.stdout, finished.stdout)


class RecordedRuns(RunsTestCase):
    """A record the test writes, each run a reading of the deployer area changed as the test asks."""

    def entry(self, agent: str = "codex", **changed: object) -> dict[str, object]:
        head = git(self.root, "rev-parse", "HEAD")
        base: dict[str, object] = {
            "date": "2026-03-04",
            "agent": agent,
            "minutes": 9,
            "outcome": "read",
            "reported": 0,
            "confirmed": 0,
            "missed": 0,
            "from": {"deployer": self.start},
            "carried": {},
            "to": head,
            "whole": None,
            "repeat": False,
            "unread": [],
        }
        return {**base, **changed}

    def save(self, *entries: dict[str, object]) -> None:
        self.commit({RECORD: json.dumps({"start": self.start, "runs": list(entries)}, indent=2) + "\n"})


class RepeatTests(RecordedRuns):
    def test_a_repeat_reads_and_settles_its_own_range_alone_and_only_when_it_was_a_reading(self) -> None:
        head = self.commit({"deployer/plan.py": "plan = 2\n", "tools/worktrees.py": "tool = 1\n"})
        missed = self.entry(reported=1, confirmed=1, missed=1)
        elsewhere = {**missed, "from": {"infrastructure": self.start}}
        failed = self.entry(outcome="failed", repeat=True)
        self.save(missed, elsewhere, failed)
        both = [f"REPEAT deployer {head}", f"REPEAT infrastructure {head}"]
        self.assertEqual(both, [line for line in self.due() if line.startswith("REPEAT ")])
        clone, lines = self.prompt("--repeat", commit=head)
        self.assertIn("FILES 1", lines)
        self.assertIn('- M `"deployer/plan.py"`', self.prompt_of(clone))
        self.save(missed, elsewhere, failed, {**elsewhere, "missed": 0, "repeat": True, "to": head})
        self.assertEqual(both[:1], [line for line in self.due() if line.startswith("REPEAT ")])

    def test_a_repeat_carries_no_file_it_was_not_given(self) -> None:
        head = self.commit({GUARD: "guard = 1\n", REVIEW: "review, changed\n"})
        read = self.entry(reported=1, confirmed=1, missed=1, carried={REVIEW: self.start})
        self.save({**read, "from": {"code-review": self.start}})
        clone, lines = self.prompt("--repeat", commit=head)
        self.assertIn("FILES 1", lines)
        self.read(clone, {GUARD: "read"})
        self.assertEqual({}, self.runs()[-1]["carried"])


class AllowanceTests(RecordedRuns):
    def test_the_allowance_counts_codex_runs_since_the_last_release(self) -> None:
        self.save(self.entry(), self.entry(), self.entry("copilot"))
        self.assertIn("RUNS 2 10", self.due())
        git(self.root, "tag", "v0.2.0")
        self.commit({"deployer/plan.py": "plan = 2\n"})
        self.assertIn("RUNS 0 10", self.due())

    def test_a_repeat_made_after_the_release_that_holds_what_it_reads_counts_for_the_next_one(self) -> None:
        head = self.commit({"deployer/plan.py": "plan = 2\n"})
        self.save(self.entry(reported=1, confirmed=1, missed=1, to=head))
        git(self.root, "tag", "v0.2.0")
        self.commit({"deployer/plan.py": "plan = 3\n"})
        self.assertIn("RUNS 0 10", self.due())
        for count in range(1, 11):
            clone, _ = self.prompt("--repeat", commit=head)
            self.assertEqual(f"RUNS {count} 10", self.record(clone, "--outcome", "failed")[1][-1])
        self.assertEqual(["ALLOWANCE_SPENT 10", f"REPEAT deployer {head}"], self.due()[-2:])
        self.keep()
        git(self.root, "tag", "v0.3.0")
        self.assertIn("RUNS 0 10", self.due())

    def test_an_area_only_read_again_since_the_release_is_not_one_this_release_has_read(self) -> None:
        self.save(self.entry(reported=1, confirmed=1, missed=1))
        git(self.root, "tag", "v0.2.0")
        again = [self.entry(repeat=True, to=self.start)] * 6
        first = json.loads((self.root / RECORD).read_text(encoding="utf-8"))["runs"]
        self.save(*first, *again)
        self.commit({"deployer/plan.py": lines_of(2500)})
        lines = self.due()
        self.assertIn("RUNS 6 10", lines)
        self.assertEqual("DUE deployer 2500", lines[-1])

    def test_a_release_whose_copy_of_the_record_is_none_is_refused_by_name(self) -> None:
        good = (self.root / RECORD).read_text(encoding="utf-8")
        for number, (text, reason) in enumerate(
            (("{", "Expecting property name"), ('{"runs": 1}\n', "holds no list of runs")), start=2
        ):
            with self.subTest(text=text):
                self.commit({RECORD: text})
                git(self.root, "tag", f"v0.{number}.0")
                self.commit({RECORD: good})
                code, lines = self.run_main("due")
                self.assertEqual(1, code)
                self.assertTrue(lines[-1].startswith(f"FAILED {RECORD} in v0.{number}.0 "), lines)
                self.assertIn(reason, lines[-1])

    def test_a_release_s_copy_git_cannot_read_is_reported_with_its_reason_and_nothing_is_recorded(self) -> None:
        self.commit({"deployer/plan.py": "plan = 2\n"})
        clone, _ = self.prompt("deployer")
        written = (self.root / RECORD).read_bytes()
        for command in (
            ("due",),
            ("record", "--clone", str(clone), "--agent", "codex", "--minutes", "9", "--outcome", "failed"),
        ):
            with (
                self.subTest(command=command[0]),
                mock.patch.object(GitClient, "file_at", side_effect=GitError("the copy broke")) as read,
            ):
                self.assertEqual((1, ["FAILED git cat-file: the copy broke"]), self.run_main(*command))
                self.assertEqual(("refs/tags/v0.1.0", RECORD), read.call_args.args)
                self.assertEqual(written, (self.root / RECORD).read_bytes())

    def test_tags_git_cannot_read_are_reported_with_its_reason(self) -> None:
        with mock.patch.object(outside_review_runs, "last_release", side_effect=GitError("the tags broke")):
            self.assertEqual((1, ["FAILED git for-each-ref: the tags broke"]), self.run_main("due"))

    def test_an_area_already_read_in_this_release_is_held_once_the_rest_is_kept_for_the_end(self) -> None:
        for used, printed in ((3, "DUE"), (4, "HOLD")):
            with self.subTest(used=used):
                self.save(*[self.entry()] * used)
                self.commit(
                    {
                        "deployer/plan.py": lines_of(2500, f"plan{used}"),
                        "tools/worktrees.py": lines_of(2500),
                        GUARD: lines_of(1000),
                    }
                )
                lines = self.due()
                self.assertIn(f"{printed} deployer 2500", lines)
                self.assertIn("DUE infrastructure 2500", lines)
                self.assertIn("DUE risky 1000", lines)

    def test_a_spent_allowance_is_named_before_what_is_due(self) -> None:
        self.save(*[self.entry()] * 10)
        self.assertEqual("NOTHING_DUE", self.due()[-1])
        self.assertNotIn("ALLOWANCE_SPENT 10", self.due())
        self.commit({"tools/worktrees.py": lines_of(2500)})
        lines = self.due()
        self.assertLess(lines.index("ALLOWANCE_SPENT 10"), lines.index("DUE infrastructure 2500"))

    def test_the_allowance_is_marked_after_as_many_runs_as_it_has_left(self) -> None:
        self.commit({"tools/worktrees.py": lines_of(2500), GUARD: lines_of(1000)})
        both = ["DUE infrastructure 2500", "DUE risky 1000"]
        for used, printed in ((8, both), (9, [both[0], "ALLOWANCE_SPENT 10", both[1]])):
            with self.subTest(used=used):
                self.save(*[self.entry()] * used)
                lines = self.due()
                self.assertEqual(printed, lines[-len(printed) :])
                self.assertEqual(used == 9, "ALLOWANCE_SPENT 10" in lines)

    def test_a_held_area_is_no_run_past_the_allowance(self) -> None:
        self.save(*[self.entry()] * 10)
        self.commit({"deployer/plan.py": lines_of(2500)})
        lines = self.due()
        self.assertEqual("HOLD deployer 2500", lines[-1])
        self.assertNotIn("ALLOWANCE_SPENT 10", lines)

    def test_an_area_already_read_is_held_when_the_runs_due_before_it_leave_only_what_the_end_needs(self) -> None:
        # Five of ten used leaves one run beside the four kept, which the area not read yet takes.
        self.save(*[self.entry()] * 5)
        self.commit({"deployer/plan.py": lines_of(2500), "tools/worktrees.py": lines_of(2500)})
        self.assertEqual(["HOLD deployer 2500", "DUE infrastructure 2500"], self.due()[-2:])

    def test_of_two_areas_already_read_the_first_takes_the_one_run_the_end_does_not_need(self) -> None:
        both = {"deployer": self.start, "infrastructure": self.start}
        self.save(*[{**self.entry(), "from": both}] * 5)
        self.commit({"deployer/plan.py": lines_of(2500), "tools/worktrees.py": lines_of(2500)})
        self.assertEqual(["DUE deployer 2500", "HOLD infrastructure 2500"], self.due()[-2:])

    def test_an_allowance_overspent_is_spent_before_the_first_run(self) -> None:
        self.save(*[self.entry()] * 11)
        lines = self.due()
        self.assertIn("RUNS 11 10", lines)
        self.assertEqual("NOTHING_DUE", lines[-1])
        self.commit({"tools/worktrees.py": lines_of(2500), GUARD: lines_of(1000)})
        self.assertEqual(["ALLOWANCE_SPENT 10", "DUE infrastructure 2500", "DUE risky 1000"], self.due()[-3:])

    def test_an_area_already_read_is_held_when_a_repeat_leaves_only_what_the_end_needs(self) -> None:
        missed = self.entry(reported=1, confirmed=1, missed=1)
        self.save(*[self.entry()] * 4, missed)
        self.commit({"deployer/plan.py": lines_of(2500)})
        self.assertEqual([f"REPEAT deployer {missed['to']}", "HOLD deployer 2500"], self.due()[-2:])

    def test_a_run_that_was_no_reading_is_counted_for_its_own_area_and_a_repeat_for_none(self) -> None:
        elsewhere = {**self.entry(outcome="refused"), "from": {"infrastructure": self.start}}
        self.save(elsewhere, self.entry(outcome="refused", repeat=True), self.entry(outcome="refused"))
        self.assertEqual(
            {"NOT_READ deployer refused codex 1", "NOT_READ infrastructure refused codex 1"},
            {line for line in self.due() if line.startswith("NOT_READ ")},
        )


class EndTests(RecordedRuns):
    def test_the_end_joins_small_areas_and_names_one_risky_part_to_read_whole(self) -> None:
        self.commit(
            {
                "deployer/plan.py": lines_of(1500),
                "tools/worktrees.py": lines_of(1000),
                "skills/beta/scripts/run.py": lines_of(2200),
                "skills/review-prs/scripts/run.py": lines_of(1900),
                STATE: "state = 1\n",
            }
        )
        lines = self.due("--end")
        first = next(iter(outside_review_runs.WHOLE_PARTS))
        self.assertEqual(
            ["END 2200 other-skills", "END 1901 code-review", "END 2500 deployer infrastructure"],
            [line for line in lines if line.startswith("END ")],
        )
        self.assertEqual(f"WHOLE {first}", lines[-1])

    def test_the_end_names_a_repeat_first_and_an_area_run_leaves_the_whole_part_due(self) -> None:
        both = {"deployer": self.start, "infrastructure": self.start}
        read = {**self.entry(reported=1, confirmed=1, missed=1), "from": both}
        self.save(read)
        self.commit({"deployer/plan.py": lines_of(2500)})
        lines = self.due("--end")
        self.assertEqual(
            [
                f"REPEAT deployer infrastructure {read['to']}",
                "END 2500 deployer infrastructure",
                f"WHOLE {next(iter(outside_review_runs.WHOLE_PARTS))}",
            ],
            lines[-3:],
        )
        self.assertFalse([line for line in lines if line.startswith("DUE ")])

    def test_the_end_spends_no_run_on_documents_alone_and_joins_them_to_a_run_of_code(self) -> None:
        self.commit({"docs/guide.md": "guide\n"})
        self.assertFalse([line for line in self.due("--end") if line.startswith("END ")])
        self.commit({"deployer/plan.py": lines_of(10)})
        self.assertIn("END 10 deployer infrastructure", self.due("--end"))

    def test_the_end_reads_code_that_was_only_removed_beside_an_area_with_no_room(self) -> None:
        self.commit({"deployer/plan.py": "", "docs/guide.md": "guide\n"})
        self.assertIn("END 0 deployer infrastructure", self.due("--end"))
        self.commit({"tools/worktrees.py": lines_of(2501)})
        lines = self.due("--end")
        self.assertIn("END 2501 infrastructure", lines)
        self.assertIn("END 0 deployer", lines)

    def test_the_end_marks_the_allowance_before_the_first_run_past_it(self) -> None:
        self.save(*[self.entry()] * 9)
        self.commit({"deployer/plan.py": lines_of(2500), "tools/worktrees.py": lines_of(2501)})
        self.assertEqual(
            [
                "END 2501 infrastructure",
                "ALLOWANCE_SPENT 10",
                "END 2500 deployer",
                f"WHOLE {next(iter(outside_review_runs.WHOLE_PARTS))}",
            ],
            self.due("--end")[-4:],
        )

    def test_the_part_read_whole_is_the_one_read_least_recently_and_one_is_read_a_release(self) -> None:
        first, second = list(outside_review_runs.WHOLE_PARTS)[:2]
        whole = {**self.entry(), "whole": first, "from": {}}
        self.save(whole)
        self.assertFalse([line for line in self.due("--end") if line.startswith("WHOLE ")])
        git(self.root, "tag", "v0.2.0")
        self.commit({"docs/guide.md": "guide\n"})
        self.assertEqual(f"WHOLE {second}", self.due("--end")[-1])

    def test_a_whole_prompt_lists_the_part_s_files_and_its_run_is_recorded(self) -> None:
        name, paths = next(iter(outside_review_runs.WHOLE_PARTS.items()))
        self.commit(dict.fromkeys(paths, "x = 1\n"))
        clone, lines = self.prompt("--whole")
        self.assertIn(f"WHOLE {name}", lines)
        self.assertFalse([line for line in lines if line.startswith("DIFF ")])
        prompt = self.prompt_of(clone)
        self.assertTrue(prompt.startswith(f"# Outside review: the risky files, part {name}\n"), prompt)
        listed = "\n".join(f'- `"{path}"`' for path in paths)
        self.assertIn(
            f"## What to read\n\nRead each file below whole, as it is at commit {git(clone, 'rev-parse', 'HEAD')}, "
            "which this clone has checked out. This is not a review of a recent change: the whole file is in "
            f"question.\n\n{listed}\n\nRead each file, and whatever calls it",
            prompt,
        )
        lines = self.read(clone, dict.fromkeys(paths, "read"))
        self.assertEqual(f"RECORDED read {name} codex", lines[0])
        run = self.runs()[0]
        self.assertEqual((name, {}, False), (run["whole"], run["from"], run["repeat"]))

    def test_what_a_whole_reading_left_unread_is_read_before_another_part(self) -> None:
        (first, paths), (second, _) = list(outside_review_runs.WHOLE_PARTS.items())[:2]
        every = [path for part in outside_review_runs.WHOLE_PARTS.values() for path in part]
        self.commit(dict.fromkeys(every, "x = 1\n"))
        clone, _ = self.prompt("--whole")
        lines = self.read(clone, {paths[0]: "read"}, found=(1, 1, 1))
        self.assertIn(f'UNREAD {first} "{paths[1]}"', lines)
        self.keep()
        # A miss in a part makes no repeat due: every part is read whole again in a later release.
        self.assertFalse([line for line in self.due("--end") if line.startswith(("REPEAT ", "WHOLE "))])
        git(self.root, "tag", "v0.2.0")
        (self.root / paths[2]).unlink()
        self.commit({"docs/guide.md": "guide\n"})
        self.assertEqual(f"WHOLE {first}", self.due("--end")[-1])
        clone, lines = self.prompt("--whole")
        self.assertIn(f"WHOLE {first}", lines)
        self.assertIn("FILES 1", lines)
        self.assertIn(f'- `"{paths[1]}"`', self.prompt_of(clone))
        self.read(clone, {paths[1]: "read"})
        self.keep()
        self.assertIn(f"WHOLE {second}", self.prompt("--whole")[1])


class ReadRecordTests(RecordedRuns):
    def test_a_record_of_another_shape_is_refused_naming_the_run(self) -> None:
        for changed, reason in (
            ({"agent": "claude"}, "agent"),
            ({"outcome": "clean"}, "outcome"),
            ({"minutes": True}, "minutes"),
            ({"confirmed": 1}, "confirmed"),
            ({"date": "2026-02-30"}, "date"),
            ({"to": "main"}, "to"),
            ({"from": {"somewhere": "0" * 40}}, "from"),
            ({"from": {}}, "from"),
            ({"from": {"risky": "0" * 40, "deployer": "0" * 40}}, "has a from that is not its areas"),
            ({"whole": "writes"}, "is not empty beside a whole"),
            ({"whole": "nowhere", "from": {}}, "has a whole that is not null or one of"),
            ({"carried": {"deployer/plan.py": "main"}}, "has a carried that is not"),
            ({"carried": ["deployer/plan.py"]}, "has a carried that is not"),
            ({"carried": {"deployer/plan.py": "0" * 40}, "whole": "writes", "from": {}}, "has a carried that is not"),
            ({"minutes": -1}, "has a minutes that is not a whole number"),
            ({"missed": -1}, "has a missed that is not a whole number"),
            ({"repeat": 1}, "repeat"),
            ({"unread": "x"}, "unread"),
            ({"extra": 1}, "exactly"),
            ({"id": None}, "has an id that is not one prompt gives"),
            ({"id": "0" * 31}, "has an id that is not one prompt gives"),
        ):
            with self.subTest(changed=changed):
                self.save(self.entry(), self.entry(**changed))
                code, lines = self.run_main("due")
                self.assertEqual(1, code)
                self.assertTrue(lines[-1].startswith(f"FAILED {RECORD} run 2 "), lines)
                self.assertIn(reason, lines[-1])

    def test_a_record_that_is_no_record_is_refused_with_its_reason(self) -> None:
        for document, reason in (
            ([], "must be an object with exactly a start and its runs"),
            ({"start": "main", "runs": []}, "must have a full commit as its start and a list as its runs"),
        ):
            with self.subTest(document=document):
                write(self.root, {RECORD: json.dumps(document)})
                self.assertEqual((1, [f"FAILED {RECORD} {reason}"]), self.run_main("due"))

    def test_a_record_that_cannot_be_read_is_refused_with_the_system_s_reason(self) -> None:
        broken = OSError(5, "the disk broke")
        with mock.patch.object(json_reader, "read_file", side_effect=broken):
            self.assertEqual((1, [f"FAILED cannot read {RECORD}: the disk broke"]), self.run_main("due"))

    def test_a_missing_record_is_refused(self) -> None:
        (self.root / RECORD).unlink()
        code, lines = self.run_main("due")
        self.assertEqual(1, code)
        self.assertTrue(lines[-1].startswith(f"FAILED cannot read {RECORD}"), lines)


def test_this_repository_s_record_can_be_read_and_starts_at_a_commit_it_holds() -> None:
    record = outside_review_runs.read_record(REPOSITORY / RECORD)
    client = GitClient()
    assert client.commit_of(record.start, directory=REPOSITORY) == record.start


def test_every_risky_file_exists_and_belongs_to_one_group_and_one_part() -> None:
    paths = [path for part in outside_review_runs.WHOLE_PARTS.values() for path in part]
    assert len(paths) == len(set(paths))
    assert set(paths) == outside_review_runs.RISKY
    assert [path for path in paths if not (REPOSITORY / path).is_file()] == []


def test_the_procedure_states_the_numbers_the_script_holds() -> None:
    section = markdown_section((REPOSITORY / "docs" / "releasing.md").read_text(encoding="utf-8"), "## Outside review")
    assert section is not None
    for stated in (
        f"{outside_review_runs.AREA_LINES:,} added lines",
        f"{outside_review_runs.RISKY_LINES:,} added lines",
        f"{outside_review_runs.ALLOWANCE} Codex runs",
        f"{outside_review_runs.QUIET_MINUTES} minutes",
        f"last {outside_review_runs.END_RUNS} runs",
        RECORD,
    ):
        assert stated in section, stated


def test_an_argument_left_out_or_of_no_kind_is_a_usage_error() -> None:
    clone, agent, minutes = ("--clone", "nowhere"), ("--agent", "codex"), ("--minutes", "1")
    for arguments, reason in (
        ((), "the following arguments are required: command"),
        (("prompt", "deployer"), "the following arguments are required: --clone"),
        (("prompt", "nowhere", *clone), "argument area: invalid choice: 'nowhere'"),
        (("prompt", "deployer", "--part", "most", *clone), "argument --part: invalid choice: 'most'"),
        (("record", *agent, *minutes), "the following arguments are required: --clone"),
        (("record", *clone, *minutes), "the following arguments are required: --agent"),
        (("record", *clone, *agent), "the following arguments are required: --minutes"),
        (("record", *clone, *minutes, "--agent", "claude"), "argument --agent: invalid choice: 'claude'"),
        (("record", *clone, *agent, *minutes, "--outcome", "read"), "argument --outcome: invalid choice: 'read'"),
    ):
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors), pytest.raises(SystemExit) as stopped:
            outside_review.main(arguments)
        assert (stopped.value.code, reason in errors.getvalue()) == (2, True), errors.getvalue()


def test_a_git_failure_is_reported_with_no_traceback() -> None:
    output = io.StringIO()
    with (
        contextlib.redirect_stdout(output),
        mock.patch.object(outside_review_runs.audit, "commit_of", side_effect=failure()),
    ):
        code = outside_review.main(["due"])
    assert (code, output.getvalue()) == (1, "FAILED git broke\n")


def test_a_diff_git_cannot_make_is_reported_with_no_traceback() -> None:
    class NoNumstat(GitClient):
        @override
        def names(
            self, arguments: Sequence[str], *, directory: str | Path | None = None, timeout: float | None = None
        ) -> list[str]:
            if "--numstat" in arguments:
                raise GitError("the diff broke")
            return super().names(arguments, directory=directory, timeout=timeout)

    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = outside_review.main(["due"], git=NoNumstat())
    assert (code, output.getvalue()) == (1, "FAILED git diff: the diff broke\n")


def failure() -> Exception:
    refused: Exception = outside_review_runs.audit.AuditError("git broke")
    return refused
