"""A sweep of a shallow clone, whose history is cut: git's counts and its answer that one commit does not hold another
can be wrong there, so the sweep gives no number it cannot tell, and still fast-forwards what it can prove."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import override

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

from test_repo_cleanup import GIT_CONFIG, REMOTE_URL, SweepFixture, build_template, facts, git
from tree_removal import remove_tree

# The settings conftest.py adds to the global configuration of every home this suite's git runs in.
git_config = GIT_CONFIG
UNSHALLOW = "run git fetch --unshallow, then sweep again"


def setUpModule() -> None:
    """Build the repositories every Fixture test starts from, with Git isolated as each test isolates it."""
    build_template()


class ShallowTests(SweepFixture):
    """The clone under REPOS_ROOT holds the one latest commit of each of origin's branches."""

    @override
    def setUp(self) -> None:
        super().setUp()
        for number in range(3):
            self.commit(self.other, f"commit {number}")
        git(self.other, "branch", "old", "main~2")
        git(self.other, "push", "--quiet", "origin", "main")
        self.push_branch("topic")
        git(self.other, "fetch", "--quiet", "origin")
        remove_tree(self.clone)
        # git ignores --depth for a path, so the clone reads origin through its file: address.
        address = self.remote.as_uri()
        git(self.root, "clone", "--quiet", "--depth", "1", "--no-single-branch", address, str(self.clone))
        git(self.clone, "remote", "set-url", "origin", REMOTE_URL)
        git(self.clone, "config", f"url.{address}.insteadOf", REMOTE_URL)

    def merge_old_branch(self, into: str) -> None:
        """Move `into` on origin two commits, by a merge of a branch older than the clone's history."""
        git(self.other, "switch", "--quiet", "old")
        self.commit(self.other, "side")
        git(self.other, "switch", "--quiet", into)
        git(self.other, "merge", "--quiet", "--no-ff", "-m", "merged", "old")
        git(self.other, "push", "--quiet", "origin", into)

    def swept(self) -> tuple[list[str], str]:
        """The block a sweep prints for the clone, and its summary."""
        code, lines = self.sweep()
        self.assertEqual(0, code, lines)
        block = self.blocks(lines)["my repo"]
        return block, self.summary(block)

    def test_a_default_branch_behind_is_fast_forwarded_and_one_kept_back_gives_no_number(self) -> None:
        self.merge_old_branch("main")
        git(self.clone, "config", "core.excludesFile", str(self.root / "ignore"))
        (self.root / "ignore").write_text("kept.txt\n", encoding="utf-8")
        (self.other / "kept.txt").write_text("theirs\n", encoding="utf-8")
        git(self.other, "add", "--force", "kept.txt")
        git(self.other, "commit", "--quiet", "-m", "kept")
        git(self.other, "push", "--quiet", "origin", "main")
        (self.clone / "kept.txt").write_text("mine\n", encoding="utf-8")
        _, summary = self.swept()
        self.assertIn(f"main (behind origin/main by a number a shallow clone cannot tell; {UNSHALLOW})\n", summary)
        self.assertNotRegex(summary, r"behind \d")
        self.assertIn("  Fast-forward skipped:    1 — ", summary)
        (self.clone / "kept.txt").unlink()
        _, summary = self.swept()
        self.assertIn("main (up to date; fast-forwarded)\n", summary)
        self.assertEqual(git(self.other, "rev-parse", "main"), self.tip("main"))

    def test_a_default_branch_it_cannot_compare_is_neither_moved_nor_called_diverged(self) -> None:
        start = self.tip("main")
        self.commit(self.other, "later")
        git(self.other, "push", "--quiet", "origin", "main")
        git(self.clone, "fetch", "--quiet", "--depth", "1")
        block, summary = self.swept()
        why = f"not at origin/main, and a shallow clone cannot tell which is ahead; {UNSHALLOW}"
        self.assertIn(f"main ({why})\n", summary)
        self.assertEqual(start, self.tip("main"))
        self.assertEqual([], facts(block, "FF_DEFAULT"), "the summary says it")
        git(self.clone, "fetch", "--quiet", "--unshallow")
        _, summary = self.swept()
        self.assertIn("main (up to date; fast-forwarded)\n", summary)

    def test_a_default_branch_with_commits_of_its_own_is_ahead_without_a_number(self) -> None:
        self.commit(self.clone, "mine")
        _, summary = self.swept()
        self.assertIn(f"main (ahead of origin/main by a number a shallow clone cannot tell; {UNSHALLOW})\n", summary)

    def test_another_branch_is_forwarded_when_git_can_prove_it_and_else_named_with_why(self) -> None:
        git(self.clone, "branch", "--quiet", "topic", "origin/topic")
        self.merge_old_branch("topic")
        _, summary = self.swept()
        self.assertIn("  Branches fast-forwarded: 1 — topic\n", summary)
        self.advance_remotely("topic")
        git(self.clone, "fetch", "--quiet", "--depth", "1")
        start = self.tip("topic")
        _, summary = self.swept()
        self.assertIn("  Diverged (manual):       0\n", summary)
        why = f"not at its upstream's commit, and a shallow clone cannot tell which is ahead; {UNSHALLOW}"
        self.assertIn(f"topic ({why})", summary)
        self.assertEqual(start, self.tip("topic"))

    def test_another_branch_with_commits_of_its_own_stays_and_is_not_called_diverged(self) -> None:
        git(self.clone, "branch", "--quiet", "topic", "origin/topic")
        made = self.commit_locally("topic")
        _, summary = self.swept()
        self.assertEqual(made, self.tip("topic"))
        self.assertEqual("", summary, "the repository is quiet: nothing was moved, and nothing diverged")

    def test_another_branch_kept_back_by_its_worktree_s_changes_gives_no_number(self) -> None:
        git(self.clone, "branch", "--quiet", "topic", "origin/topic")
        start = self.tip("topic")
        tree = self.root / "topic wt"
        git(self.clone, "worktree", "add", "--quiet", str(tree), "topic")
        (tree / "new.txt").write_text("new\n", encoding="utf-8")
        self.advance_remotely("topic")
        _, summary = self.swept()
        self.assertRegex(summary, r"  Fast-forward skipped:    1 — topic \(worktree .* has 1 uncommitted change\)")
        self.assertEqual(start, self.tip("topic"))

    def test_a_pull_request_it_cannot_match_is_unverified_with_why_and_the_branch_stays(self) -> None:
        git(self.clone, "switch", "--quiet", "-c", "amended")
        (self.clone / "file.txt").write_text("work\n", encoding="utf-8")
        git(self.clone, "add", "file.txt")
        pulled = self.commit(self.clone, "work")
        git(self.clone, "push", "--quiet", "--set-upstream", "origin", "amended")
        git(self.other, "fetch", "--quiet")
        git(self.other, "merge", "--quiet", "--squash", "origin/amended")
        squashed = self.commit(self.other, "squashed")
        self.commit(self.other, "later")
        git(self.other, "push", "--quiet", "origin", "main", ":amended")
        git(self.clone, "commit", "--quiet", "--amend", "-m", "work, reworded")
        git(self.clone, "switch", "--quiet", "main")
        self.github.pull("amended", "MERGED", pulled, merge_commit=squashed)
        git(self.clone, "fetch", "--quiet", "--depth", "1")
        _, summary = self.swept()
        self.assertIn("  PR history unmatched:    0\n", summary)
        self.assertIn(f"amended (this clone is shallow, so what landed cannot be told; {UNSHALLOW})", summary)
        self.assertIsNotNone(self.tip("amended"))
        git(self.clone, "fetch", "--quiet", "--unshallow")
        self.swept()
        self.assertIsNone(self.tip("amended"), "the whole history proves it landed")
