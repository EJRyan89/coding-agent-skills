"""A commit made while a sweep or a confirmation runs is never lost with its branch, and a branch that Git still uses,
or whose settings outlive it, is handled as git branch -D handles it."""

from __future__ import annotations

import contextlib
import functools
import io
import os
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import git_client
import repo_cleanup as rc
from git_client import GitClient, GitResult
from test_repo_cleanup import GIT_CONFIG, Fixture, build_template, deletes_branch, facts, git, stat_failing_at
from tree_removal import remove_tree

# The settings conftest.py adds to the global configuration of every home this suite's git runs in.
git_config = GIT_CONFIG


def setUpModule() -> None:
    build_template()


def removes_worktree(command: Sequence[str]) -> bool:
    return "worktree" in command and "remove" in command


def lists_ignored(command: Sequence[str]) -> bool:
    return any(argument.startswith("--ignored") for argument in command)


class MovedTipCase(Fixture):
    """A repository in which another program commits just before one of the cleanup's own git commands."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.services = rc.Services(gh=self.github)

    def before(self, matches: Callable[[Sequence[str]], bool], act: Callable[[], object]) -> list[int]:
        """Run `act` once, just before the first git command `matches` names; the list holds an entry once it ran."""
        ran: list[int] = []

        def runner(command: Sequence[str], timeout: float) -> GitResult:
            if not ran and matches(command):
                ran.append(1)
                act()
            return git_client.subprocess_runner(command, timeout)

        self.services = rc.Services(git=GitClient(runner), gh=self.github)
        return ran

    @override
    def invoke(self, *arguments: str) -> tuple[int, list[str]]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = rc.main(list(arguments), self.services)
        return code, output.getvalue().splitlines()

    @override
    def apply(self) -> tuple[int, list[str]]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            accepted = rc.apply(str(self.plan_file), self.services)
        return int(not accepted), output.getvalue().splitlines()

    def planned(self, *, skip_checkout: bool = False) -> None:
        finished, lines = self.sync(skip_checkout)
        self.assertIsInstance(finished, dict, lines)
        self.plan()

    def linked(self, name: str) -> Path:
        tree = self.area / f"{name} wt"
        git(self.clone, "worktree", "add", "--quiet", str(tree), name)
        return tree


class CommitWhileDeletingTests(MovedTipCase):
    def assert_kept(self, name: str, before: str, code: int, lines: list[str]) -> None:
        """The branch holds the commit made meanwhile, and the run says it moved, which is no failure."""
        tip = self.tip(name)
        self.assertIsNotNone(tip, lines)
        self.assertEqual(before, git(self.clone, "rev-parse", f"{tip}^"))
        self.assertEqual((0, [[name, "moved"]]), (code, facts(lines, "PRESERVED")), lines)
        self.assertEqual([], facts(lines, "DELETED"))

    def test_a_squash_merged_branch_keeps_a_commit_made_as_it_is_deleted(self) -> None:
        tip = self.finished_branch("topic", merged=False)
        self.planned()
        ran = self.before(lambda command: deletes_branch(command, "topic"), lambda: self.commit_locally("topic"))
        code, lines = self.apply()
        self.assertTrue(ran)
        self.assert_kept("topic", tip, code, lines)

    def test_a_worktree_s_branch_keeps_a_commit_made_as_the_worktree_is_removed(self) -> None:
        tip = self.finished_branch("topic", merged=False)
        tree = self.linked("topic")
        self.planned()
        ran = self.before(removes_worktree, lambda: self.commit(tree, "late work"))
        code, lines = self.apply()
        self.assertTrue(ran)
        self.assert_kept("topic", tip, code, lines)
        self.assertEqual(1, len(facts(lines, "REMOVED")))

    def test_a_worktree_that_moves_while_it_is_checked_is_kept_with_its_branch(self) -> None:
        tip = self.finished_branch("topic", merged=False)
        tree = self.linked("topic")
        self.planned()
        ran = self.before(lists_ignored, lambda: self.commit(tree, "late work"))
        code, lines = self.apply()
        self.assertTrue(ran)
        self.assert_kept("topic", tip, code, lines)
        self.assertTrue(tree.is_dir(), "a worktree someone is working in stays")

    def test_a_confirmed_branch_keeps_a_commit_made_as_it_is_deleted(self) -> None:
        git(self.clone, "switch", "--quiet", "-c", "work", "main")
        tip = self.commit(self.clone, "unpublished work")
        git(self.clone, "switch", "--quiet", "main")
        self.planned()
        self.apply()
        _, lines = self.confirm("delete-local", "work")
        self.assertEqual([["work", tip]], facts(lines, "UNMERGED"))
        ran = self.before(lambda command: deletes_branch(command, "work"), lambda: self.commit_locally("work"))
        code, lines = self.confirm("force-delete", "work")
        self.assertTrue(ran)
        self.assert_kept("work", tip, code, lines)

    def test_a_branch_the_default_branch_holds_keeps_a_commit_made_as_it_is_deleted(self) -> None:
        # The clone is on another branch, whose HEAD does not hold the merged one.
        git(self.clone, "switch", "--quiet", "-c", "elsewhere", "main")
        tip = self.finished_branch("topic")
        self.planned(skip_checkout=True)
        ran = self.before(lambda command: deletes_branch(command, "topic"), lambda: self.commit_locally("topic"))
        code, lines = self.apply()
        self.assertTrue(ran)
        self.assert_kept("topic", tip, code, lines)

    def test_a_confirmed_worktree_that_moves_while_it_is_checked_is_kept(self) -> None:
        git(self.clone, "branch", "scratch", "main")
        tip = self.tip("scratch") or ""
        tree = self.linked("scratch")
        self.planned()
        self.apply()
        ran = self.before(lists_ignored, lambda: self.commit(tree, "late work"))
        code, lines = self.confirm("delete-local", "scratch")
        self.assertTrue(ran)
        self.assert_kept("scratch", tip, code, lines)
        self.assertTrue(tree.is_dir())

    def test_a_detached_worktree_that_moves_while_it_is_checked_is_kept(self) -> None:
        tree = self.area / "detached wt"
        git(self.clone, "worktree", "add", "--quiet", "--detach", str(tree), "main")
        self.planned()
        self.apply()
        ran = self.before(lists_ignored, lambda: self.commit(tree, "late work"))
        code, lines = self.invoke("remove-directory", "--plan", str(self.plan_file), "--path", str(tree))
        self.assertTrue(ran)
        self.assertEqual((0, ["moved"]), (code, [fields[1] for fields in facts(lines, "PRESERVED")]), lines)
        self.assertEqual("late work", git(tree, "log", "-1", "--format=%s"))


class BranchMovedTests(MovedTipCase):
    """A worktree given another branch, or none, at the commit it was judged at is no longer the one judged."""

    def assert_stays(self, tree: Path, name: str, code: int, lines: list[str]) -> None:
        self.assertEqual((0, [[name, "moved"]]), (code, facts(lines, "PRESERVED")), lines)
        self.assertEqual(([], []), (facts(lines, "REMOVED"), facts(lines, "DELETED")), lines)
        self.assertTrue(tree.is_dir(), "a worktree someone is working in stays")

    def assert_kept_after(self, *moved: str) -> None:
        """`git switch` with these arguments, run while the worktree is checked, keeps it and its branch."""
        tip = self.finished_branch("topic", merged=False)
        tree = self.linked("topic")
        self.planned()
        ran = self.before(lists_ignored, lambda: git(tree, "switch", "--quiet", *moved))
        code, lines = self.apply()
        self.assertTrue(ran)
        self.assert_stays(tree, "topic", code, lines)
        self.assertEqual((tip, tip), (self.tip("topic"), git(tree, "rev-parse", "HEAD")))

    def test_a_branch_s_worktree_switched_to_another_at_the_same_commit_is_kept(self) -> None:
        self.assert_kept_after("-c", "other")

    def test_a_branch_s_worktree_detached_at_the_same_commit_is_kept(self) -> None:
        self.assert_kept_after("--detach")

    def test_a_detached_worktree_given_a_branch_at_the_same_commit_is_kept(self) -> None:
        tree = self.area / "detached wt"
        git(self.clone, "worktree", "add", "--quiet", "--detach", str(tree), "main")
        self.planned()
        _, lines = self.apply()
        ((offered, _),) = facts(lines, "CONFIRM_DETACHED")
        git(tree, "switch", "--quiet", "-c", "started")
        code, lines = self.invoke("remove-directory", "--plan", str(self.plan_file), "--path", offered)
        self.assert_stays(tree, offered, code, lines)
        self.assertEqual("started", git(tree, "branch", "--show-current"))


class GoneTests(MovedTipCase):
    """A branch, worktree, or directory someone removed since the plan is not one that stays: it is reported already
    gone, never kept or moved, and is no failure."""

    def offered_worktree(self) -> tuple[Path, str]:
        """A clean detached worktree the sweep offered, and its path as offered."""
        tree = self.area / "detached wt"
        git(self.clone, "worktree", "add", "--quiet", "--detach", str(tree), "main")
        self.planned()
        _, lines = self.apply()
        ((offered, _),) = facts(lines, "CONFIRM_DETACHED")
        return tree, offered

    def remove_directory(self, path: str) -> tuple[int, list[str]]:
        return self.invoke("remove-directory", "--plan", str(self.plan_file), "--path", path)

    def assert_gone(self, kind: str, name: str, code: int, lines: list[str]) -> None:
        self.assertEqual((0, [[name]], []), (code, facts(lines, kind), facts(lines, "PRESERVED")), lines)
        rows = [fields[0] for fields in facts(lines, "SUMMARY")]
        self.assertEqual([], [row for row in rows if name in row], "nothing of it is kept, and this run removed none")

    def test_an_offered_branch_deleted_by_hand_is_already_deleted(self) -> None:
        git(self.clone, "branch", "topic", "main")
        self.planned()
        self.apply()
        git(self.clone, "branch", "-D", "topic")
        for attempt in ("first", "second"):
            with self.subTest(attempt=attempt):
                self.assert_gone("ALREADY_DELETED", "topic", *self.confirm("delete-local", "topic"))

    def test_an_offered_branch_deleted_as_it_is_deleted_is_already_deleted(self) -> None:
        git(self.clone, "branch", "topic", "main")
        self.planned()
        self.apply()
        ran = self.before(
            lambda command: deletes_branch(command, "topic"), lambda: git(self.clone, "branch", "-D", "topic")
        )
        code, lines = self.confirm("delete-local", "topic")
        self.assertTrue(ran)
        self.assert_gone("ALREADY_DELETED", "topic", code, lines)

    def test_an_unmerged_branch_deleted_by_hand_is_already_deleted(self) -> None:
        git(self.clone, "switch", "--quiet", "-c", "draft", "main")
        self.commit(self.clone, "unpublished work")
        git(self.clone, "switch", "--quiet", "main")
        self.planned()
        self.apply()
        _, lines = self.confirm("delete-local", "draft")
        self.assertEqual(1, len(facts(lines, "UNMERGED")), lines)
        git(self.clone, "branch", "-D", "draft")
        self.assert_gone("ALREADY_DELETED", "draft", *self.confirm("force-delete", "draft"))

    def test_a_branch_deleted_between_the_plan_and_its_apply_is_already_deleted_and_never_offered(self) -> None:
        git(self.clone, "branch", "fresh", "main")
        self.finished_branch("finished")
        self.planned()
        for name in ("fresh", "finished"):
            git(self.clone, "branch", "-D", name)
        code, lines = self.apply()
        self.assertEqual([["finished"], ["fresh"]], facts(lines, "ALREADY_DELETED"), lines)
        self.assertEqual((0, [], []), (code, facts(lines, "PRESERVED"), facts(lines, "CONFIRM_LOCAL")), lines)

    def test_a_branch_deleted_as_its_worktree_is_checked_is_already_deleted_and_the_worktree_stays(self) -> None:
        self.finished_branch("topic", merged=False)
        tree = self.linked("topic")
        self.planned()

        def start_another() -> None:
            git(tree, "switch", "--quiet", "-c", "other")
            git(self.clone, "branch", "-D", "topic")

        ran = self.before(lists_ignored, start_another)
        code, lines = self.apply()
        self.assertTrue(ran)
        self.assertEqual((0, [["topic"]]), (code, facts(lines, "ALREADY_DELETED")), lines)
        self.assertEqual(([], []), (facts(lines, "PRESERVED"), facts(lines, "REMOVED")), lines)
        self.assertEqual("other", git(tree, "branch", "--show-current"))

    def test_an_offered_worktree_removed_by_hand_is_already_removed(self) -> None:
        tree, offered = self.offered_worktree()
        git(self.clone, "worktree", "remove", str(tree))
        self.assert_gone("ALREADY_REMOVED", offered, *self.remove_directory(offered))

    def test_an_offered_worktree_removed_while_it_is_checked_is_already_removed(self) -> None:
        tree, offered = self.offered_worktree()
        listing = rc.ignored_paths

        def removed_first(*arguments: object) -> object:
            kept = listing(*arguments)  # type: ignore[arg-type]  # the arguments ignored_paths was called with
            git(self.clone, "worktree", "remove", str(tree))
            return kept

        with mock.patch.object(rc, "ignored_paths", removed_first):
            code, lines = self.remove_directory(offered)
        self.assert_gone("ALREADY_REMOVED", offered, code, lines)

    def test_an_offered_worktree_removed_as_git_removes_it_is_already_removed(self) -> None:
        tree, offered = self.offered_worktree()
        ran = self.before(removes_worktree, lambda: git(self.clone, "worktree", "remove", str(tree)))
        code, lines = self.remove_directory(offered)
        self.assertTrue(ran)
        self.assert_gone("ALREADY_REMOVED", offered, code, lines)

    def test_a_worktree_removed_between_the_plan_and_its_apply_is_already_removed_and_never_offered(self) -> None:
        tree = self.area / "detached wt"
        git(self.clone, "worktree", "add", "--quiet", "--detach", str(tree), "main")
        self.planned()
        git(self.clone, "worktree", "remove", str(tree))
        code, lines = self.apply()
        ((name,),) = facts(lines, "ALREADY_REMOVED")
        self.assertTrue(rc.same_path(str(tree), name), (tree, name))
        self.assertEqual([], facts(lines, "CONFIRM_DETACHED"), lines)
        self.assert_gone("ALREADY_REMOVED", name, code, lines)

    def test_a_folder_git_no_longer_lists_as_the_worktree_is_kept(self) -> None:
        tree, offered = self.offered_worktree()
        git(self.clone, "worktree", "remove", str(tree))
        tree.mkdir()
        (tree / "notes.txt").write_text("started again\n", encoding="utf-8")
        code, lines = self.remove_directory(offered)
        self.assertEqual((0, [[offered, "moved"]]), (code, facts(lines, "PRESERVED")), lines)
        self.assertEqual([], facts(lines, "ALREADY_REMOVED"), lines)

    def test_a_worktree_git_still_lists_is_kept_though_its_folder_is_gone(self) -> None:
        for name, late, expected in (
            ("as offered", False, (1, "cannot be read for what its removal would lose: ")),
            ("at a later commit", True, (0, "moved")),
        ):
            with self.subTest(name):
                tree, offered = self.offered_worktree()
                if late:
                    self.commit(tree, "late work")
                remove_tree(tree)
                code, lines = self.remove_directory(offered)
                ((kept, why),) = facts(lines, "PRESERVED")
                self.assertEqual((expected[0], offered, []), (code, kept, facts(lines, "ALREADY_REMOVED")), lines)
                self.assertIn(expected[1], why)
                git(self.clone, "worktree", "prune")

    def test_a_worktree_whose_path_cannot_be_examined_is_kept(self) -> None:
        tree, offered = self.offered_worktree()
        git(self.clone, "worktree", "remove", str(tree))
        with stat_failing_at(Path(offered)):
            code, lines = self.remove_directory(offered)
        self.assertEqual((0, [[offered, "moved"]]), (code, facts(lines, "PRESERVED")), lines)
        self.assertEqual([], facts(lines, "ALREADY_REMOVED"), lines)

    def test_an_offered_directory_deleted_by_hand_is_already_removed(self) -> None:
        leftover = self.area / "leftover"
        leftover.mkdir(parents=True)
        self.planned()
        _, lines = self.apply()
        ((offered,),) = facts(lines, "ORPHAN")
        leftover.rmdir()
        self.assert_gone("ALREADY_REMOVED", offered, *self.remove_directory(offered))

    def gone_first(self, name: str, tree: Path) -> contextlib.AbstractContextManager[object]:
        """The cleanup's function `name`, before which someone deletes `tree`."""
        real = getattr(rc, name)

        def after_removal(*arguments: object) -> object:
            if tree.exists():
                remove_tree(tree)
                git(self.clone, "worktree", "prune")
            return real(*arguments)

        return mock.patch.object(rc, name, after_removal)

    def test_an_offered_directory_deleted_while_it_is_checked_is_already_removed(self) -> None:
        leftover = self.area / "leftover"
        for step in ("misplaced_reason", "still_untracked", "tracked_reason", "changed_since_offer", "remove_tree"):
            with self.subTest(step):
                leftover.mkdir(parents=True)
                self.planned()
                _, lines = self.apply()
                ((offered,),) = facts(lines, "ORPHAN")
                with self.gone_first(step, leftover):
                    code, lines = self.remove_directory(offered)
                self.assert_gone("ALREADY_REMOVED", offered, code, lines)

    def test_an_offered_directory_that_cannot_be_examined_is_kept(self) -> None:
        leftover = self.area / "leftover"
        leftover.mkdir(parents=True)
        self.planned()
        _, lines = self.apply()
        ((offered,),) = facts(lines, "ORPHAN")
        with stat_failing_at(Path(offered)):
            code, lines = self.remove_directory(offered)
        ((kept, _),) = facts(lines, "PRESERVED")
        self.assertEqual((1, offered, []), (code, kept, facts(lines, "ALREADY_REMOVED")), lines)

    def test_a_directory_deleted_as_the_sweep_reads_it_is_neither_offered_nor_kept(self) -> None:
        leftover = self.area / "leftover"
        leftover.mkdir(parents=True)
        self.planned()
        with self.gone_first("tree_digest", leftover):
            code, lines = self.apply()
        ((name,),) = facts(lines, "ALREADY_REMOVED")
        self.assertEqual([], facts(lines, "ORPHAN"), lines)
        self.assert_gone("ALREADY_REMOVED", name, code, lines)

    def test_an_offered_worktree_removed_as_its_commit_is_checked_is_already_removed(self) -> None:
        tree, offered = self.offered_worktree()
        with mock.patch.object(rc, "reachable", return_value=False), self.gone_first("default_refs", tree):
            code, lines = self.remove_directory(offered)
        self.assert_gone("ALREADY_REMOVED", offered, code, lines)


class GoneBranchWorktreeTests(MovedTipCase):
    """A branch whose own worktree someone removed since the plan: the worktree is reported already removed, and the
    branch, which nobody was asked about without it, stays for that reason, which is no failure."""

    def finished_worktree(self) -> Path:
        """A finished branch whose worktree the sweep removes without asking."""
        self.finished_branch("topic", merged=False)
        tree = self.linked("topic")
        self.planned()
        return tree

    def offered_worktree(self) -> tuple[Path, str]:
        """A local-only branch offered with its clean worktree, and the worktree's path as offered."""
        git(self.clone, "branch", "topic", "main")
        tree = self.linked("topic")
        self.planned()
        _, lines = self.apply()
        ((_, offered),) = facts(lines, "CONFIRM_LOCAL")
        return tree, offered

    def take_away(self, tree: Path) -> None:
        git(self.clone, "worktree", "remove", str(tree))

    def assert_branch_stays(self, tree: Path, code: int, lines: list[str]) -> None:
        ((gone,),) = facts(lines, "ALREADY_REMOVED")
        self.assertTrue(rc.same_path(str(tree), gone), (tree, gone))
        self.assertEqual((0, [["topic", "its worktree is gone"]]), (code, facts(lines, "PRESERVED")), lines)
        self.assertEqual(([], []), (facts(lines, "REMOVED"), facts(lines, "DELETED")), lines)
        self.assertIsNotNone(self.tip("topic"), "nobody was asked about the branch without its worktree")
        rows = [fields[0] for fields in facts(lines, "SUMMARY")]
        self.assertEqual([], [row for row in rows if gone in row], "the summary names no worktree that is gone")
        self.assertTrue(any("topic: its worktree is gone" in row for row in rows), rows)

    def test_one_removed_between_the_plan_and_its_apply(self) -> None:
        tree = self.finished_worktree()
        self.take_away(tree)
        self.assert_branch_stays(tree, *self.apply())

    def test_one_removed_while_it_is_checked_or_as_git_removes_it(self) -> None:
        for name, moment in (("checked", lists_ignored), ("removed", removes_worktree)):
            with self.subTest(name):
                tree = self.finished_worktree()
                ran = self.before(moment, functools.partial(self.take_away, tree))
                code, lines = self.apply()
                self.assertTrue(ran)
                self.assert_branch_stays(tree, code, lines)
                git(self.clone, "branch", "-D", "topic")

    def test_one_removed_before_its_offer_is_never_offered(self) -> None:
        git(self.clone, "branch", "topic", "main")
        tree = self.linked("topic")
        self.planned()
        self.take_away(tree)
        code, lines = self.apply()
        self.assertEqual([], facts(lines, "CONFIRM_LOCAL"), lines)
        self.assert_branch_stays(tree, code, lines)

    def test_one_removed_before_its_confirmation(self) -> None:
        tree, _ = self.offered_worktree()
        self.take_away(tree)
        for attempt in ("first", "second"):
            with self.subTest(attempt=attempt):
                self.assert_branch_stays(tree, *self.confirm("delete-local", "topic"))

    def test_one_removed_while_its_confirmation_checks_it(self) -> None:
        tree, _ = self.offered_worktree()
        ran = self.before(lists_ignored, lambda: self.take_away(tree))
        code, lines = self.confirm("delete-local", "topic")
        self.assertTrue(ran)
        self.assert_branch_stays(tree, code, lines)

    def test_one_removed_with_its_branch_leaves_nothing_kept(self) -> None:
        tree, offered = self.offered_worktree()
        self.take_away(tree)
        git(self.clone, "branch", "-D", "topic")
        code, lines = self.confirm("delete-local", "topic")
        self.assertEqual(
            (0, [[offered]], [["topic"]], []),
            (code, *(facts(lines, kind) for kind in ("ALREADY_REMOVED", "ALREADY_DELETED", "PRESERVED"))),
            lines,
        )
        self.assertEqual([], [row for row in facts(lines, "SUMMARY") if "topic" in row[0]], lines)

    def test_a_branch_checked_out_somewhere_else_moved(self) -> None:
        tree, _ = self.offered_worktree()
        elsewhere = self.area / "elsewhere"
        git(self.clone, "worktree", "move", str(tree), str(elsewhere))
        code, lines = self.confirm("delete-local", "topic")
        self.assertEqual(
            (0, [["topic", "moved"]], []), (code, facts(lines, "PRESERVED"), facts(lines, "ALREADY_REMOVED")), lines
        )
        self.assertTrue(elsewhere.is_dir())

    def test_a_sweep_shows_the_branch_that_stays_with_its_reason(self) -> None:
        self.finished_branch("topic", merged=False)
        tree = self.linked("topic")
        ran = self.before(lists_ignored, lambda: self.take_away(tree))
        _, lines = self.invoke("sweep", "--repos-root", str(self.clone.parent), str(self.clone))
        self.assertTrue(ran)
        self.assertEqual(([], []), (facts(lines, "ALREADY_REMOVED"), facts(lines, "PRESERVED")), lines)
        rows = [fields[0] for fields in facts(lines, "SUMMARY")]
        kept = [row for row in rows if "Preserved:" in row]
        self.assertEqual(["1 — topic: its worktree is gone"], [row.partition(":")[2].strip() for row in kept], lines)


class BranchInUseTests(MovedTipCase):
    """A branch an operation under way in some worktree returns to is kept, though no worktree has it checked out."""

    def conflicting(self, name: str) -> str:
        """A finished, unmerged branch whose one change conflicts with one the default branch has."""
        git(self.clone, "switch", "--quiet", "-c", name, "main")
        (self.clone / "both.txt").write_text(f"{name}\n", encoding="utf-8")
        git(self.clone, "add", "both.txt")
        tip = self.commit(self.clone, f"{name} work")
        git(self.clone, "push", "--quiet", "-u", "origin", name)
        git(self.clone, "switch", "--quiet", "main")
        self.delete_remotely(name)
        self.github.pull(name, "MERGED", tip)
        return tip

    def upstream_conflict(self) -> None:
        (self.other / "both.txt").write_text("upstream\n", encoding="utf-8")
        git(self.other, "add", "both.txt")
        self.commit(self.other, "upstream work")
        git(self.other, "push", "--quiet", "origin", "main")
        git(self.clone, "fetch", "--quiet", "origin", "main")

    def stopped(self, tree: Path, *arguments: str) -> None:
        """Run a git command that stops on a conflict."""
        result = subprocess.run(["git", "-C", str(tree), *arguments], capture_output=True, text=True, encoding="utf-8")
        self.assertNotEqual(0, result.returncode, result.stdout)

    def assert_in_use(self, name: str, tip: str) -> None:
        self.planned()
        code, lines = self.apply()
        self.assertEqual((1, tip, []), (code, self.tip(name), facts(lines, "DELETED")), lines)
        ((kept, why),) = facts(lines, "PRESERVED")
        self.assertEqual(name, kept)
        self.assertTrue(why.startswith("a worktree may be using it: "), why)

    def test_a_branch_a_paused_rebase_returns_to_is_kept(self) -> None:
        tip = self.conflicting("topic")
        self.upstream_conflict()
        self.stopped(self.linked("topic"), "rebase", "origin/main")
        self.assert_in_use("topic", tip)

    def test_a_branch_a_paused_rebase_updates_is_kept(self) -> None:
        tip = self.conflicting("lower")
        self.upstream_conflict()
        tree = self.area / "upper wt"
        git(self.clone, "worktree", "add", "--quiet", "-b", "upper", str(tree), "lower")
        self.commit(tree, "upper work")
        self.stopped(tree, "rebase", "--update-refs", "origin/main")
        self.assert_in_use("lower", tip)

    def test_a_branch_a_bisect_returns_to_is_kept(self) -> None:
        self.push_branch("topic")
        tree = self.linked("topic")
        self.commit(tree, "second")
        tip = self.commit(tree, "third")
        git(tree, "push", "--quiet", "origin", "topic")
        self.delete_remotely("topic")
        self.github.pull("topic", "MERGED", tip)
        git(tree, "bisect", "start", "topic", "main")
        self.assert_in_use("topic", tip)


class DeletionTests(MovedTipCase):
    """What deleting a branch at its tip does besides, on a branch the user chose to delete."""

    def offered(self, *names: str) -> None:
        for name in names:
            git(self.clone, "branch", name, "main")
        self.planned()
        self.apply()

    def settings(self) -> list[str]:
        return git(self.clone, "config", "--local", "--name-only", "--list").splitlines()

    def test_the_question_whether_a_branch_is_in_use_follows_no_setting_and_starts_no_hook(self) -> None:
        self.offered("scratch")
        for key, value in {
            "fetch.prune": "true",
            "fetch.pruneTags": "true",
            "fetch.recurseSubmodules": "true",
            "fetch.writeCommitGraph": "true",
            "remote.origin.tagOpt": "--tags",
            "protocol.file.allow": "never",
        }.items():
            git(self.clone, "config", key, value)
        git(self.clone, "tag", "mine", "main")
        head = self.clone / ".git" / "FETCH_HEAD"
        head.unlink(missing_ok=True)
        others = git(self.clone, "for-each-ref", "--exclude=refs/heads/scratch")
        log = self.root / "hook log"
        hook = self.clone / ".git" / "hooks" / "reference-transaction"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(f'#!/bin/sh\n{{ echo "$1"; cat; }} >>"{log.as_posix()}"\n', encoding="utf-8", newline="\n")
        hook.chmod(0o755)
        git(self.clone, "config", "core.hooksPath", hook.parent.as_posix())
        code, lines = self.confirm("delete-local", "scratch")
        self.assertEqual((0, [["scratch"]]), (code, facts(lines, "DELETED")), lines)
        self.assertEqual(others, git(self.clone, "for-each-ref"))
        self.assertFalse(head.exists())
        told = log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(1, told.count("committed"), "the user's hook hears of the deletion alone")
        self.assertTrue(told[told.index("committed") + 1].endswith(" refs/heads/scratch"), told)

    def test_a_list_of_allowed_protocols_in_the_environment_keeps_no_branch(self) -> None:
        self.offered("scratch", "spare")
        for name, allowed in {"scratch": "https:ssh", "spare": ""}.items():
            with self.subTest(allowed=allowed), mock.patch.dict(os.environ, {"GIT_ALLOW_PROTOCOL": allowed}):
                code, lines = self.confirm("delete-local", name)
                self.assertEqual((0, [[name]]), (code, facts(lines, "DELETED")), lines)

    def test_a_deleted_branch_s_settings_go_with_it_and_no_other_s(self) -> None:
        self.offered("topic", "topic.next", "plain", "plain.next")
        for name in ("topic", "topic.next", "plain.next"):
            git(self.clone, "config", f"branch.{name}.description", "notes")
        code, lines = self.confirm("delete-local", "topic", "plain")
        self.assertEqual((0, [["topic"], ["plain"]]), (code, facts(lines, "DELETED")), lines)
        self.assertEqual(
            {"branch.topic.next.description", "branch.plain.next.description"},
            {key for key in self.settings() if key.endswith(".description")},
        )

    def test_settings_git_cannot_remove_are_reported_beside_the_deletion(self) -> None:
        self.offered("topic")
        git(self.clone, "config", "branch.topic.description", "notes")
        lock = self.clone / ".git" / "config.lock"
        lock.touch()
        code, lines = self.confirm("delete-local", "topic")
        self.assertEqual((1, [["topic"]]), (code, facts(lines, "DELETED")), lines)
        ((kept, why),) = facts(lines, "PRESERVED")
        self.assertEqual("topic", kept)
        self.assertTrue(why.startswith("deleted, but its settings in Git's configuration stay: "), why)
        self.assertIsNone(self.tip("topic"))
        lock.unlink()
        code, lines = self.confirm("delete-local", "topic")
        self.assertEqual((0, [["topic"]]), (code, facts(lines, "ALREADY_DELETED")), lines)

    def test_a_symbolic_branch_is_deleted_and_never_the_branch_it_points_at(self) -> None:
        git(self.clone, "branch", "target", "main")
        git(self.clone, "symbolic-ref", "refs/heads/alias", "refs/heads/target")
        self.offered()
        code, lines = self.confirm("delete-local", "alias")
        self.assertEqual((0, [["alias"]]), (code, facts(lines, "DELETED")), lines)
        self.assertEqual((None, git(self.clone, "rev-parse", "main")), (self.tip("alias"), self.tip("target")))

    def test_a_branch_whose_ref_is_locked_is_kept_with_git_s_reason(self) -> None:
        self.offered("scratch")
        (self.clone / ".git" / "refs" / "heads" / "scratch.lock").touch()
        code, lines = self.confirm("delete-local", "scratch")
        self.assertEqual((1, []), (code, facts(lines, "DELETED")), lines)
        ((kept, why),) = facts(lines, "PRESERVED")
        self.assertEqual("scratch", kept)
        self.assertIn("refs/heads/scratch", why)
        self.assertIsNotNone(self.tip("scratch"))
