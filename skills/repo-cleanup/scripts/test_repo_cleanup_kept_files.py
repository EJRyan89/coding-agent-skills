"""What a sweep leaves as it found it: an ignored file an update of a branch would replace, and a linked worktree Git
cannot read, each named with Git's reason."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

from test_repo_cleanup import GIT_CONFIG, SweepFixture, build_template, facts, git

# The settings conftest.py adds to the global configuration of every home this suite's git runs in.
git_config = GIT_CONFIG

KEPT = "local.ini"
MINE = "the user's own\n"


def setUpModule() -> None:
    build_template()


class IgnoredFileTests(SweepFixture):
    """An ignored file is the user's, and `git status` does not show it, so an update that would replace it is
    refused."""

    def track_remotely(self, branch: str = "main") -> str:
        """A commit on origin's `branch` that tracks the file, made in the collaborator's clone."""
        git(self.other, "fetch", "--quiet", "origin")
        git(self.other, "switch", "--quiet", "--detach", f"origin/{branch}")
        (self.other / KEPT).write_text("tracked\n", encoding="utf-8")
        git(self.other, "add", "--force", KEPT)
        new = self.commit(self.other, f"track {KEPT}")
        git(self.other, "push", "--quiet", "origin", f"HEAD:refs/heads/{branch}")
        git(self.other, "switch", "--quiet", "main")
        return new

    def ignore(self, directory: Path) -> None:
        """The user's own copy of the file in a checkout, which every checkout of the clone ignores."""
        exclude = self.clone / ".git" / "info" / "exclude"
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text(f"/{KEPT}\n", encoding="utf-8")
        (directory / KEPT).write_text(MINE, encoding="utf-8")
        self.assertEqual("", git(directory, "status", "--porcelain"))

    def kept(self, directory: Path) -> None:
        self.assertEqual(MINE, (directory / KEPT).read_text(encoding="utf-8"))

    def test_the_switch_to_the_default_branch_never_replaces_an_ignored_file(self) -> None:
        self.track_remotely()
        git(self.clone, "pull", "--quiet", "--ff-only", "origin", "main")
        git(self.clone, "switch", "--quiet", "-c", "untrack")
        git(self.clone, "rm", "--quiet", "--cached", KEPT)
        self.commit(self.clone, f"stop tracking {KEPT}")
        git(self.clone, "push", "--quiet", "-u", "origin", "untrack")
        self.merge_remotely_after_fetch("untrack")
        self.ignore(self.clone)
        code, lines = self.sweep()
        self.kept(self.clone)
        self.assertEqual("untrack", git(self.clone, "branch", "--show-current"))
        ((outcome, why),) = facts(lines, "CHECKOUT")
        self.assertEqual((0, "failed"), (code, outcome), lines)
        self.assertIn(KEPT, why)
        self.assertEqual(git(self.other, "rev-parse", "main"), self.tip("main"), "main still moves, by its ref alone")

    def merge_remotely_after_fetch(self, name: str) -> None:
        git(self.other, "fetch", "--quiet", "origin")
        git(self.other, "merge", "--quiet", "--ff-only", "origin/main")
        self.merge_remotely(name)

    def test_the_fast_forward_of_the_default_branch_never_replaces_an_ignored_file(self) -> None:
        before = self.tip("main")
        self.track_remotely()
        self.ignore(self.clone)
        code, lines = self.sweep()
        self.kept(self.clone)
        self.assertEqual((0, before), (code, self.tip("main")), lines)
        (skipped,) = [line for line in self.summary(lines).splitlines() if "Fast-forward skipped" in line]
        self.assertIn("main (behind 1; ", skipped)
        self.assertIn(KEPT, skipped)

    def test_the_fast_forward_of_a_linked_worktree_never_replaces_an_ignored_file(self) -> None:
        tip = self.push_branch("open")
        self.github.pull("open", "OPEN", tip)
        tree = self.area / "open wt"
        git(self.clone, "worktree", "add", "--quiet", str(tree), "open")
        self.track_remotely("open")
        self.ignore(tree)
        code, lines = self.sweep()
        self.kept(tree)
        self.assertEqual((0, tip), (code, self.tip("open")), lines)
        (preserved,) = [line for line in self.summary(lines).splitlines() if "Preserved:" in line]
        self.assertIn("open: fast-forward failed: ", preserved)
        self.assertIn(KEPT, preserved)


class UnreadableWorktreeTests(SweepFixture):
    def swept_with_reason(self, tree: Path, said: str) -> None:
        """A sweep is not quiet, and its summary names the branch's worktree and Git's reason."""
        code, lines = self.sweep()
        self.assertEqual([[self.clone.as_posix(), "cleaned"]], facts(lines, "REPO"), lines)
        (row,) = [line for line in self.summary(lines).splitlines() if "Dirty worktrees skipped" in line]
        self.assertEqual(0, code, lines)
        self.assertIn(f"1 — {tree.as_posix()} (topic; cannot be read: git status failed in ", row)
        self.assertIn(said, row)
        self.assertIsNotNone(self.tip("topic"))

    def linked(self) -> Path:
        tree = self.area / "topic wt"
        self.github.pull("topic", "MERGED", self.push_branch("topic"))
        git(self.clone, "worktree", "add", "--quiet", str(tree), "topic")
        return tree

    def corrupt_index(self, tree: Path) -> None:
        Path(git(tree, "rev-parse", "--path-format=absolute", "--git-path", "index")).write_bytes(b"not an index")

    def test_a_locked_worktree_whose_folder_is_away_is_named_with_git_s_reason(self) -> None:
        tree = self.linked()
        git(self.clone, "worktree", "lock", str(tree))
        tree.rename(self.root / "unmounted")
        self.swept_with_reason(tree, "topic wt")

    def test_a_worktree_with_a_corrupt_index_and_an_edit_is_named_with_git_s_reason(self) -> None:
        tree = self.linked()
        (tree / "draft.txt").write_text("draft\n", encoding="utf-8")
        self.corrupt_index(tree)
        self.swept_with_reason(tree, "index")
        self.assertTrue((tree / "draft.txt").is_file())

    def test_a_detached_worktree_with_a_corrupt_index_is_named_among_the_detached_ones(self) -> None:
        tree = self.area / "detached wt"
        git(self.clone, "worktree", "add", "--quiet", "--detach", str(tree), "main")
        self.corrupt_index(tree)
        code, lines = self.sweep()
        self.assertEqual((0, [[self.clone.as_posix(), "cleaned"]]), (code, facts(lines, "REPO")), lines)
        rows = self.summary(lines).splitlines()
        (row,) = [line for line in rows if "Detached (kept)" in line]
        self.assertIn(f"1 — {tree.as_posix()} (git status failed in ", row)
        self.assertIn("index", row)
        self.assertEqual(["0"], [line.split()[-1] for line in rows if "Dirty worktrees skipped" in line], rows)
        self.assertEqual([], facts(lines, "CONFIRM_DETACHED"))
