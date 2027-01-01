"""How the report names each repository's main worktree that now differs from a clean checkout of its default branch
at origin's, through ejryan89-skill-core's hub_state.py: a write a session made there by mistake is seen at the next
cleanup. On the repositories test_repo_cleanup.py's Fixture builds."""

from __future__ import annotations

import contextlib
import io
import sys
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import git_client
import hub_state
import repo_cleanup as rc
from git_client import GitClient, GitResult
from test_repo_cleanup import GIT_CONFIG, SweepFixture, build_template, facts, git

# The settings conftest.py adds to the global configuration of every home this suite's git runs in.
git_config = GIT_CONFIG


def setUpModule() -> None:
    """Build the repositories every Fixture test starts from, with Git isolated as each test isolates it."""
    build_template()


class MainStateTests(SweepFixture):
    """The report names each way a planned repository's main worktree differs, and counts none as an error."""

    def test_the_report_names_how_each_main_worktree_now_differs_and_folds_only_a_quiet_one_that_does_not(
        self,
    ) -> None:
        stray = self.make_clone("stray repo")
        self.make_clone("quiet repo")
        code, lines = self.sweep()
        self.assertEqual(0, code, lines)
        root = self.repos.as_posix()
        (stray / "stray file.txt").write_text("stray\n", encoding="utf-8")
        self.commit(self.clone, "a commit made in the main worktree")

        code, lines = self.report()
        self.assertEqual(0, code, lines)
        self.assertEqual([[f"{root}/quiet repo"]], facts(lines, "QUIET"))
        blocks = self.blocks(lines)
        self.assertEqual([["it is 1 commit ahead of origin/main"]], facts(blocks["my repo"], "MAIN_DIFFERS"))
        self.assertEqual(
            [["it has 1 uncommitted or untracked path: stray file.txt"]], facts(blocks["stray repo"], "MAIN_DIFFERS")
        )
        self.assertEqual(
            [["Processed 3 repositories; skipped: 0 fetch failed, 0 aborted, 0 with an error."]],
            facts(lines, "PROCESSED"),
            "a difference is for the user, and no error of the cleanup's",
        )

    def test_a_main_worktree_left_off_its_default_branch_is_named_and_an_aborted_one_is_not(self) -> None:
        aborted = self.make_clone("aborted repo")
        (aborted / "draft.txt").write_text("draft\n", encoding="utf-8")
        git(self.clone, "switch", "--quiet", "-c", "topic/kept")
        (self.clone / "draft.txt").write_text("draft\n", encoding="utf-8")
        self.sweep()
        self.invoke(
            "sweep", "--repos-root", str(self.repos), "--record", str(self.root / "plans"), "--skip-checkout", "my repo"
        )
        root = self.repos.as_posix()
        code, lines = self.report(f"{root}/aborted repo")
        self.assertEqual(0, code, lines)
        blocks = self.blocks(lines)
        self.assertEqual(
            [["it has 1 uncommitted or untracked path: draft.txt"], ["it is on topic/kept, not main"]],
            facts(blocks["my repo"], "MAIN_DIFFERS"),
        )
        self.assertEqual([], blocks["aborted repo"])

    def test_a_main_worktree_git_cannot_read_is_named_with_git_s_reason(self) -> None:
        self.sweep()

        def refuse_status(command: Sequence[str], timeout: float) -> GitResult:
            if "status" in command:
                return GitResult(128, "", "fatal: index file corrupt")
            return git_client.subprocess_runner(command, timeout)

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = rc.main(
                ["report", "--record", str(self.root / "plans")],
                rc.Services(git=GitClient(refuse_status), gh=self.github),
            )
        self.assertEqual(0, code)
        differing = facts(output.getvalue().splitlines(), "MAIN_DIFFERS")
        self.assertEqual(1, len(differing), differing)
        self.assertTrue(differing[0][0].startswith("it could not be read: "), differing)
        self.assertIn("fatal: index file corrupt", differing[0][0])

    def test_a_shepherd_tick_s_record_is_no_difference_of_the_report(self) -> None:
        # The report reads the checkout alone: a record of version 1, which held a removed hub guard's opt-in as on, and
        # a configuration changed since a tick recorded it are the shepherd's to name, never a MAIN_DIFFERS line.
        recorded = self.make_clone("recorded repo")
        changed = self.make_clone("changed repo")
        hub_state.changes(GitClient(), changed, "main", keep=True)
        git(changed, "config", "alias.sneak", "!true")
        earlier = '{"version": 1, "guarded": true, "opted_in": true, "settings": {}}'
        (recorded / ".git" / hub_state.RECORD_NAME).write_text(earlier, encoding="utf-8")
        self.sweep()

        code, lines = self.report()
        self.assertEqual(0, code, lines)
        quiet = facts(lines, "QUIET")[0]
        for name in ("recorded repo", "changed repo"):
            self.assertIn(f"{self.repos.as_posix()}/{name}", quiet, lines)

    def test_a_main_worktree_on_detached_commits_nothing_holds_stays_there_and_is_reported(self) -> None:
        git(self.clone, "switch", "--quiet", "--detach")
        made = self.commit(self.clone, "made on a detached HEAD")
        self.commit(self.other, "upstream work")
        git(self.other, "push", "--quiet", "origin", "main")

        code, lines = self.sweep()
        self.assertEqual(0, code, lines)
        block = self.blocks(lines)["my repo"]
        self.assertEqual("failed", facts(block, "CHECKOUT")[0][0])
        self.assertIn(made[:12], facts(block, "CHECKOUT")[0][1])
        self.assertIn("main (up to date; fast-forwarded; switch to it failed)\n", self.summary(block))
        self.assertEqual(made, git(self.clone, "rev-parse", "HEAD"))

        code, lines = self.report()
        self.assertEqual(0, code, lines)
        self.assertIn(
            ["it is on a detached HEAD, not main"], facts(self.blocks(lines)["my repo"], "MAIN_DIFFERS"), lines
        )


class PrunedRecordTests(SweepFixture):
    """A worktree whose folder is gone leaves Git's record of it as the only name of a commit made on its detached
    HEAD, which a prune would drop."""

    def moved_worktree(self, *options: str, area: str = "") -> str:
        """The commit made in a worktree, in the folder `area` when given, whose folder is then moved, as by hand or
        with an unmounted drive."""
        tree = self.root / area / "moved wt"
        git(self.clone, "worktree", "add", "--quiet", *options, str(tree), "main")
        made = self.commit(tree, "made in the worktree")
        tree.rename(self.root / "elsewhere")
        return made

    def recorded(self) -> int:
        return git(self.clone, "worktree", "list", "--porcelain").count("worktree ") - 1

    def test_a_detached_commit_nothing_else_holds_keeps_its_record_until_a_branch_holds_it(self) -> None:
        made = self.moved_worktree("--detach")
        code, lines = self.sweep()
        self.assertEqual(0, code, lines)
        self.assertEqual(1, self.recorded(), "the record still names the commit")
        summary = self.summary(self.blocks(lines)["my repo"])
        self.assertIn(
            f"its folder is gone and no branch or tag holds its commit {made[:12]}; put a branch on it, or bring the "
            "folder back and run git worktree repair in it, then sweep again",
            summary,
        )
        self.assertIn("  Detached (kept):         1 — ", summary)

        git(self.clone, "branch", "kept", made)
        code, lines = self.sweep()
        self.assertEqual((0, 0), (code, self.recorded()), lines)
        self.assertEqual(made, self.tip("kept"))

    def test_a_record_that_alone_names_no_commit_is_pruned(self) -> None:
        forms = {"its branch holds it": ("-b", "topic"), "its HEAD names no commit": ("--detach",)}
        for name, options in forms.items():
            with self.subTest(name):
                self.moved_worktree(*options)
                if options == ("--detach",):
                    (kept,) = (self.clone / ".git" / "worktrees").iterdir()
                    (kept / "HEAD").write_text("", encoding="utf-8")
                code, lines = self.sweep()
                self.assertEqual((0, 0), (code, self.recorded()), lines)
                (self.root / "elsewhere").rename(self.root / f"done {name}")

    def test_a_protected_worktree_s_record_names_its_commit_too_and_stays_protected(self) -> None:
        made = self.moved_worktree("--detach", area="release")
        code, lines = self.sweep()
        self.assertEqual((0, 1), (code, self.recorded()), lines)
        self.assertEqual(["cleaned"], [line.split("\t")[2] for line in lines if line.startswith("REPO\t")])
        summary = self.summary(self.blocks(lines)["my repo"])
        self.assertIn("  Protected worktrees:     1 (preserved)", summary)
        self.assertIn("  Detached (kept):         1 — ", summary)
        self.assertIn(f"no branch or tag holds its commit {made[:12]}; put a branch on it", summary)

    def test_a_record_kept_beside_it_is_named_by_its_missing_folder_alone(self) -> None:
        held = self.root / "held wt"
        git(self.clone, "worktree", "add", "--quiet", "--detach", str(held), "main")
        held.rename(self.root / "held elsewhere")
        self.moved_worktree("--detach")
        code, lines = self.sweep()
        self.assertEqual((0, 2), (code, self.recorded()), lines)
        self.assertIn("held wt (its folder is gone)", self.summary(self.blocks(lines)["my repo"]))
