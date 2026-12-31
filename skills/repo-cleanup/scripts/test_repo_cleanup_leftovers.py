"""The leftovers of a cleanup: branches the default branch already holds, local-only and detached worktrees, and
directories Git no longer tracks, on the repositories test_repo_cleanup.py's Fixture builds."""

from __future__ import annotations

import contextlib
import errno
import io
import os
import re
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import cleanup_policy
import git_client
import path_keys
import repo_cleanup as rc
from test_repo_cleanup import (
    GIT_CONFIG,
    UNNAMEABLE,
    Fixture,
    build_template,
    facts,
    git,
    is_regenerable,
    refusing_branch_deletion,
    stat_failing_at,
    unlistable,
)
from tree_removal import remove_tree

# Why a confirmation keeps a directory that is not as the sweep offered it.
NO_LONGER_OFFERED = "it no longer holds what the sweep offered; run the sweep again for a new plan"
# The settings conftest.py adds to the global configuration of every home this suite's git runs in.
git_config = GIT_CONFIG


def setUpModule() -> None:
    """Build the repositories every Fixture test starts from, with Git isolated as each test isolates it."""
    build_template()


def link_directory(target: Path, link: Path) -> None:
    """A link to a directory: a junction on Windows, which needs no privilege, else a symbolic link."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


@contextlib.contextmanager
def refusing_deletion(name: str) -> Iterator[None]:
    """Refuse every deletion of an entry called `name`, by os.unlink or os.rmdir, as the platform refuses one."""

    def refusing(real: Callable[..., None]) -> Callable[..., None]:
        def delete(path: Any, **options: Any) -> None:
            if Path(os.fspath(path)).name == name:
                raise PermissionError(errno.EACCES, "Permission denied", os.fspath(path))
            real(path, **options)

        return delete

    with mock.patch("os.unlink", refusing(os.unlink)), mock.patch("os.rmdir", refusing(os.rmdir)):
        yield


def rewrite(file: Path, text: str, *, later: int) -> None:
    """Write `text` into the file in place, leaving its modification time `later` seconds after what it was."""
    before = file.stat()
    file.write_text(text, encoding="utf-8")
    os.utime(file, ns=(before.st_atime_ns, before.st_mtime_ns + later * 10**9))


class LeftoverTests(Fixture):
    """Branches the default branch already holds, local-only and detached worktrees, and directories Git no longer
    tracks: each is cleaned when nothing is lost, offered when only the user may decide, or kept with the reason."""

    def landed(self, name: str) -> str:
        """A pushed branch that main holds through a merge, whose remote branch stays and that had no pull request."""
        tip = self.push_branch(name)
        self.merge_remotely(name)
        return tip

    def queried(self) -> set[str]:
        return {call[call.index("--head") + 1] for call in self.github.calls if call[:2] == ["pr", "list"]}

    def summary(self, lines: list[str]) -> str:
        return "\n".join(fields[0] for fields in facts(lines, "SUMMARY"))

    def offered(self, lines: list[str], kind: str) -> dict[str, str]:
        return {fields[0]: fields[1] for fields in facts(lines, kind)}

    def same(self, expected: Path, actual: str) -> None:
        self.assertTrue(rc.same_path(str(expected), actual), (expected, actual))

    def preserved(self, lines: list[str], *expected: tuple[Path, str]) -> None:
        """The PRESERVED lines name these paths, in Git's spelling or the one given, with these reasons."""
        actual = facts(lines, "PRESERVED")
        self.assertEqual([why for _, why in expected], [fields[1] for fields in actual], lines)
        for (path, _), fields in zip(expected, actual, strict=True):
            self.same(path, fields[0])

    def test_a_branch_main_holds_with_a_remote_and_no_pull_request_is_cleaned_as_merged(self) -> None:
        for name in ("landed", "landed-tree", "landed-dirty", "landed-locked", "landed-open"):
            self.landed(name)
        self.github.pull("landed-open", "OPEN", self.tip("landed-open") or "")
        self.landed("upstream-ahead")
        newer = self.advance_remotely("upstream-ahead")
        own = self.push_branch("own-work")
        git(self.clone, "fetch", "--quiet", "origin")
        git(self.clone, "branch", "--quiet", "--track", "started", "origin/main")
        trees = {name: self.area / f"{name} wt" for name in ("landed-tree", "landed-dirty", "landed-locked", "started")}
        for name, path in trees.items():
            git(self.clone, "worktree", "add", "--quiet", str(path), name)
        (trees["landed-dirty"] / "notes.txt").write_text("unsaved\n", encoding="utf-8")
        git(self.clone, "worktree", "lock", str(trees["landed-locked"]))
        planned, applied = self.clean()
        actions = {fields[0]: (fields[1], fields[2], fields[4], fields[5]) for fields in facts(planned, "BRANCH")}
        self.assertEqual(
            {
                "landed": ("tracking", "NONE", "delete", "-"),
                "landed-tree": ("tracking", "NONE", "remove-worktree", "-"),
                "landed-dirty": ("tracking", "-", "keep", "worktree-dirty"),
                "landed-locked": ("tracking", "NONE", "remove-worktree", "-"),
                "landed-open": ("tracking", "OPEN", "keep", "pr-open"),
                "upstream-ahead": ("tracking", "-", "keep", "-"),
                "own-work": ("tracking", "-", "keep", "-"),
                "started": ("tracking", "NONE", "keep", "in-worktree"),
            },
            actions,
        )
        self.assertTrue(trees["started"].is_dir(), "a branch started from origin/main is not one main holds")
        self.assertEqual(
            {"landed", "landed-tree", "landed-locked", "landed-open", "started"},
            self.queried(),
            "a branch without a clean worktree is looked up only when the default branch holds it",
        )
        self.assertEqual([["upstream-ahead", newer]], facts(planned, "FASTFORWARD"))
        self.assertEqual({"landed", "landed-tree"}, {fields[0] for fields in facts(applied, "DELETED")})
        self.assertEqual(["landed-tree"], [fields[1] for fields in facts(applied, "REMOVED")])
        self.assertFalse(trees["landed-tree"].exists())
        locked = [why for name, why in facts(applied, "PRESERVED") if name == "landed-locked"]
        self.assertEqual(1, len(locked), applied)
        self.assertTrue(locked[0].startswith("Git refused to remove worktree "), locked)
        for name in ("landed-dirty", "landed-locked", "landed-open"):
            self.assertIsNotNone(self.tip(name), name)
        self.assertEqual((newer, own), (self.tip("upstream-ahead"), self.tip("own-work")))
        summary = self.summary(applied)
        self.assertIn("  Dirty worktrees skipped: 1 — ", summary)
        self.assertIn("  Open PR (kept):          1 — landed-open", summary)
        git(self.clone, "worktree", "unlock", str(trees["landed-locked"]))

    def test_a_local_only_branch_in_a_clean_worktree_is_offered_and_deleted_with_it_on_confirmation(self) -> None:
        git(self.clone, "switch", "--quiet", "-c", "work", "main")
        work = self.commit(self.clone, "unpublished work")
        git(self.clone, "switch", "--quiet", "main")
        for name in ("fresh", "drafted", "reviewing", "later"):
            git(self.clone, "branch", name, "main")
        self.github.pull("reviewing", "OPEN", self.tip("reviewing") or "")
        trees = {name: self.area / f"{name} wt" for name in ("fresh", "work", "drafted", "reviewing", "later")}
        for name, path in trees.items():
            git(self.clone, "worktree", "add", "--quiet", str(path), name)
        (trees["drafted"] / "notes.txt").write_text("unsaved\n", encoding="utf-8")
        planned, applied = self.clean()
        self.assertEqual(
            {
                "fresh": ("NONE", "ask-remove-worktree"),
                "work": ("NONE", "ask-remove-worktree"),
                "later": ("NONE", "ask-remove-worktree"),
                "drafted": ("NONE", "keep"),
                "reviewing": ("OPEN", "keep"),
            },
            {fields[0]: (fields[2], fields[4]) for fields in facts(planned, "BRANCH")},
        )
        self.assertEqual(
            {"fresh wt": "ask", "work wt": "ask", "later wt": "ask", "drafted wt": "dirty:1", "reviewing wt": "keep"},
            {Path(fields[0]).name: fields[2] for fields in facts(planned, "WORKTREE")},
        )
        offered = self.offered(applied, "CONFIRM_LOCAL")
        self.assertEqual({"fresh", "work", "later"}, set(offered))
        for name, where in offered.items():
            self.same(trees[name], where)
        self.assertEqual([], facts(applied, "REMOVED"), "nothing is removed before the user answers")
        self.assertTrue(all(path.exists() for path in trees.values()))
        summary = self.summary(applied)
        self.assertIn("  Local-only (kept):       3 — ", summary)
        self.assertIn(f"work (in worktree {offered['work']})", summary)

        (trees["later"] / "notes.txt").write_text("started after the sweep\n", encoding="utf-8")
        code, lines = self.confirm("delete-local", "fresh", "work", "later", "reviewing")
        self.assertEqual(1, code, lines)
        self.assertEqual({"fresh", "work"}, {fields[1] for fields in facts(lines, "REMOVED")})
        self.assertEqual([["fresh"]], facts(lines, "DELETED"))
        self.assertEqual([["work", work]], facts(lines, "UNMERGED"))
        preserved = dict(facts(lines, "PRESERVED"))
        self.assertTrue(preserved["later"].startswith("Git refused to remove worktree "), preserved)
        self.assertEqual("not a local-only or closed branch offered by this plan", preserved["reviewing"])
        self.assertFalse(trees["fresh"].exists() or trees["work"].exists())
        self.assertTrue((trees["later"] / "notes.txt").exists())
        self.assertIsNone(self.tip("fresh"))
        self.assertIsNotNone(self.tip("later"))
        code, lines = self.confirm("force-delete", "work")
        self.assertEqual([["work"]], facts(lines, "DELETED"))
        self.assertIsNone(self.tip("work"))

    def test_a_branch_git_refuses_to_delete_after_its_worktree_is_removed_is_preserved_and_exits_1(self) -> None:
        trees = {name: self.area / f"{name} wt" for name in ("fine", "held", "beside")}
        for name, path in trees.items():
            git(self.clone, "branch", name, "main")
            git(self.clone, "worktree", "add", "--quiet", str(path), name)
        _, applied = self.clean()
        self.assertEqual({"fine", "held", "beside"}, set(self.offered(applied, "CONFIRM_LOCAL")))
        code, lines = self.confirm("delete-local", "fine")
        self.assertEqual(0, code, lines)
        self.assertEqual(
            ([["fine"]], ["fine"]), (facts(lines, "DELETED"), [fields[1] for fields in facts(lines, "REMOVED")])
        )

        output = io.StringIO()
        services = rc.Services(git=refusing_branch_deletion("held"), gh=self.github)
        with contextlib.redirect_stdout(output):
            code = rc.main(
                ["delete-local", "--plan", str(self.plan_file), "--branch", "held", "--branch", "beside"], services
            )
        lines = output.getvalue().splitlines()
        self.assertEqual(1, code, lines)
        self.assertEqual(["held", "beside"], [fields[1] for fields in facts(lines, "REMOVED")])
        self.assertEqual([["held", "error: cannot lock ref 'refs/heads/held'"]], facts(lines, "PRESERVED"))
        self.assertEqual([["beside"]], facts(lines, "DELETED"))
        self.assertFalse(trees["held"].exists() or trees["beside"].exists())
        self.assertIsNotNone(self.tip("held"))
        self.assertIsNone(self.tip("beside"))
        self.assertIn("held: error: cannot lock ref 'refs/heads/held'", self.summary(lines))

    def test_a_branch_tracking_a_remote_branch_of_another_name_is_kept_though_main_holds_it(self) -> None:
        for name in ("feature/nested", "feature/nested-tree", "exact"):
            self.landed(name)
        # A task started from origin/feature/<name> under the shorter name tracks the longer one.
        for name in ("nested", "nested-tree"):
            git(self.clone, "branch", "-m", f"feature/{name}", name)
        self.assertEqual(
            "refs/remotes/origin/feature/nested",
            git(self.clone, "rev-parse", "--symbolic-full-name", "nested@{upstream}"),
        )
        tree = self.area / "nested-tree wt"
        git(self.clone, "worktree", "add", "--quiet", str(tree), "nested-tree")
        planned, applied = self.clean()
        self.assertEqual(
            {
                "nested": ("-", "keep", "-"),
                "nested-tree": ("NONE", "keep", "in-worktree"),
                "exact": ("NONE", "delete", "-"),
            },
            {fields[0]: (fields[2], fields[4], fields[5]) for fields in facts(planned, "BRANCH")},
        )
        self.assertEqual([["exact"]], facts(applied, "DELETED"))
        self.assertEqual([], facts(applied, "REMOVED"))
        self.assertTrue(tree.is_dir())
        self.assertIsNotNone(self.tip("nested"))
        self.assertIsNotNone(self.tip("nested-tree"))

    def test_a_branch_tracking_another_remotes_branch_of_its_name_is_kept_and_a_nested_name_is_cleaned(self) -> None:
        for name in ("forked", "feature/x"):
            self.landed(name)
        git(self.clone, "remote", "add", "fork", str(self.remote))
        git(self.clone, "fetch", "--quiet", "fork")
        git(self.clone, "branch", "--quiet", "--set-upstream-to", "fork/forked", "forked")
        self.assertEqual(
            ("refs/remotes/fork/forked", "refs/remotes/origin/feature/x"),
            tuple(
                git(self.clone, "rev-parse", "--symbolic-full-name", f"{name}@{{upstream}}")
                for name in ("forked", "feature/x")
            ),
        )
        planned, applied = self.clean()
        self.assertEqual(
            {"forked": "keep", "feature/x": "delete"},
            {fields[0]: fields[4] for fields in facts(planned, "BRANCH")},
        )
        self.assertEqual([["feature/x"]], facts(applied, "DELETED"))
        self.assertIsNotNone(self.tip("forked"))
        self.assertIsNone(self.tip("feature/x"))

    def test_a_detached_worktree_is_offered_when_clean_and_on_a_remote_branch_else_kept_with_why(self) -> None:
        main = git(self.clone, "rev-parse", "main")
        pushed = self.push_branch("pushed")
        trees = {name: self.area / f"{name} wt" for name in ("on-main", "on-remote", "own-commit", "dirty")}
        for name, path in trees.items():
            git(
                self.clone, "worktree", "add", "--quiet", "--detach", str(path), pushed if name == "on-remote" else main
            )
        own = self.commit(trees["own-commit"], "detached work")
        (trees["dirty"] / "notes.txt").write_text("unsaved\n", encoding="utf-8")
        protected = self.area / "release" / "detached wt"
        git(self.clone, "worktree", "add", "--quiet", "--detach", str(protected), main)
        planned, applied = self.clean()
        self.assertEqual(
            {
                "on-main wt": "ask",
                "on-remote wt": "ask",
                "own-commit wt": "keep",
                "dirty wt": "keep",
                "detached wt": "protected",
            },
            {Path(fields[0]).name: fields[2] for fields in facts(planned, "WORKTREE")},
        )
        offered = {Path(path).name: sha for path, sha in facts(applied, "CONFIRM_DETACHED")}
        self.assertEqual({"on-main wt": main, "on-remote wt": pushed}, offered)
        summary = self.summary(applied)
        self.assertIn("  Detached (kept):         4 — ", summary)
        self.assertIn(f"own-commit wt (its commit {own[:12]} is on neither main nor a remote branch)", summary)
        self.assertIn("dirty wt (1 uncommitted change)", summary)
        self.assertIn("on-main wt (clean, its commit is on main or a remote branch)", summary)
        self.assertIn("  Protected worktrees:     1 (preserved)", summary)
        self.assertTrue(all(path.exists() for path in trees.values()), "nothing is removed before the user answers")

        git(self.clone, "update-ref", "-d", "refs/remotes/origin/pushed")
        code, lines = self.invoke(
            "remove-directory",
            "--plan",
            str(self.plan_file),
            *("--path", str(trees["on-main"])),
            *("--path", str(trees["on-remote"])),
            *("--path", str(trees["own-commit"])),
        )
        self.assertEqual(1, code, "a path the plan never offered needs the agent")
        self.assertEqual(["detached"], [fields[1] for fields in facts(lines, "REMOVED")])
        self.same(trees["on-main"], facts(lines, "REMOVED")[0][0])
        self.assertEqual(
            [
                f"its commit {pushed[:12]} is no longer on main or a remote branch",
                "not a detached worktree or orphan directory offered by this plan",
            ],
            [why for _, why in facts(lines, "PRESERVED")],
        )
        self.assertFalse(trees["on-main"].exists())
        self.assertTrue(trees["on-remote"].exists() and trees["own-commit"].exists())
        self.assertIn(" (detached)", self.summary(lines))
        code, lines = self.invoke("remove-directory", "--plan", str(self.plan_file), "--path", str(trees["on-main"]))
        self.assertEqual(0, code, "a path the plan already removed needs nothing more")
        # The path is gone, not kept: PRESERVED names what stays.
        self.preserved(lines)
        self.assertEqual(1, len(facts(lines, "ALREADY_REMOVED")), lines)
        self.same(trees["on-main"], facts(lines, "ALREADY_REMOVED")[0][0])

    def test_a_worktree_or_branch_that_moves_after_planning_is_preserved_as_moved_and_never_offered(self) -> None:
        main = git(self.clone, "rev-parse", "main")
        trees = {name: self.area / f"{name} wt" for name in ("kept", "moving")}
        for path in trees.values():
            git(self.clone, "worktree", "add", "--quiet", "--detach", str(path), main)
        git(self.clone, "branch", "fresh", "main")
        git(self.clone, "branch", "in-tree", "main")
        git(self.clone, "worktree", "add", "--quiet", str(self.area / "in-tree wt"), "in-tree")
        finished, lines = self.sync()
        self.assertIsInstance(finished, dict, lines)
        _, planned = self.plan()
        self.assertEqual(
            {"fresh": "ask-delete", "in-tree": "ask-remove-worktree"},
            {fields[0]: fields[4] for fields in facts(planned, "BRANCH") if fields[0] in {"fresh", "in-tree"}},
        )
        self.assertEqual(
            {"kept wt": "ask", "moving wt": "ask"},
            {
                Path(fields[0]).name: fields[2]
                for fields in facts(planned, "WORKTREE")
                if Path(fields[0]).name in {"kept wt", "moving wt"}
            },
        )
        moved = self.commit(trees["moving"], "work started after the plan")
        fresh = self.commit_locally("fresh")
        in_tree = self.commit(self.area / "in-tree wt", "work started after the plan")
        _, applied = self.apply()
        self.assertEqual({"kept wt": main}, {Path(path).name: sha for path, sha in facts(applied, "CONFIRM_DETACHED")})
        self.assertEqual([], facts(applied, "CONFIRM_LOCAL"))
        preserved = {Path(fields[0]).name: fields[1] for fields in facts(applied, "PRESERVED")}
        self.assertEqual({"fresh": "moved", "in-tree": "moved", "moving wt": "moved"}, preserved)
        self.assertEqual((fresh, in_tree), (self.tip("fresh"), self.tip("in-tree")))
        self.assertEqual(moved, git(trees["moving"], "rev-parse", "HEAD"))

        self.commit(trees["kept"], "work started after the offer")
        code, lines = self.invoke("remove-directory", "--plan", str(self.plan_file), "--path", str(trees["kept"]))
        self.assertEqual(0, code, lines)
        self.preserved(lines, (trees["kept"], "moved"))
        self.assertEqual([], facts(lines, "REMOVED"))
        self.assertTrue(trees["kept"].is_dir())

    def test_directories_git_no_longer_tracks_are_reported_and_deleted_only_on_confirmation(self) -> None:
        self.push_branch("live")
        self.push_branch("grouped")
        git(self.clone, "worktree", "add", "--quiet", str(self.area / "live wt"), "live")
        git(self.clone, "worktree", "add", "--quiet", str(self.area / "group" / "grouped wt"), "grouped")
        leftover = self.area / "group" / "leftover"
        leftover.mkdir()
        (leftover / "file.txt").write_text("left\n", encoding="utf-8")
        # As a removal on Windows leaves it: Git deregistered the worktree and deleted its .git file, but a locked
        # file kept the directory, and the tool that removed it left a marker to finish the cleanup later.
        stale = self.area / "stale wt"
        (stale / "src").mkdir(parents=True)
        (stale / "src" / "locked.txt").write_text("in use\n", encoding="utf-8")
        (stale / "src" / "locked.txt").chmod(stat.S_IREAD)
        (stale / ".pending-removal").write_text("", encoding="utf-8")
        outside = self.root / "outside target"
        outside.mkdir()
        (outside / "keep.txt").write_text("keep\n", encoding="utf-8")
        (outside / "inner").mkdir()
        link_directory(outside, stale / "link")
        link_directory(outside, self.area / "linked")
        # Inside a directory the search enters because it holds a worktree.
        link_directory(outside, self.area / "group" / "linked")
        pruned = self.area / "pruned wt"
        pruned.mkdir()
        (pruned / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
        task = self.clone / ".claude" / "worktrees" / "old task"
        task.mkdir(parents=True)
        (task / "notes.md").write_text("notes\n", encoding="utf-8")
        (self.clone / ".git" / "info").mkdir(exist_ok=True)
        (self.clone / ".git" / "info" / "exclude").write_text(".claude/\n", encoding="utf-8")
        _, applied = self.clean()
        orphans = [fields[0] for fields in facts(applied, "ORPHAN")]
        self.assertEqual(3, len(orphans), applied)
        for expected, actual in zip((leftover, stale, task), orphans, strict=True):
            self.same(expected, actual)
        self.assertIn("  Orphans (kept):          3 — ", self.summary(applied))
        self.assertTrue(leftover.exists() and stale.exists() and task.exists(), "nothing is deleted unasked")

        code, lines = self.invoke(
            "remove-directory", "--plan", str(self.plan_file), "--path", str(stale), "--path", str(leftover)
        )
        self.assertEqual(0, code, lines)
        self.assertEqual(2, len(facts(lines, "DELETED_DIR")), lines)
        self.assertFalse(os.path.lexists(stale) or os.path.lexists(leftover))
        self.assertTrue((outside / "keep.txt").exists(), "a link inside an orphan is removed, never followed")
        self.assertTrue((outside / "inner").is_dir())
        self.assertTrue(os.path.lexists(self.area / "linked") and (self.area / "group" / "grouped wt").is_dir())
        self.assertTrue(pruned.is_dir() and (self.area / "live wt").is_dir())
        self.assertEqual([], facts(lines, "PRUNED_DIR"), "the group still holds a worktree")
        summary = self.summary(lines)
        self.assertIn("  Orphans deleted:         2 — ", summary)
        self.assertIn("  Orphans (kept):          1 — ", summary)

        (task / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
        code, lines = self.invoke(
            "remove-directory",
            "--plan",
            str(self.plan_file),
            *("--path", str(task)),
            *("--path", str(self.area / "live wt")),
        )
        self.assertEqual(1, code, "a path the plan never offered needs the agent")
        self.preserved(
            lines,
            (task, "no longer a directory Git does not track"),
            (self.area / "live wt", "not a detached worktree or orphan directory offered by this plan"),
        )
        self.assertTrue((task / "notes.md").exists())

    def tracked_reason(self, why: str, holder: Path, *files: str) -> None:
        """The PRESERVED reason says Git tracks `files` in the directory, in the repository at `holder`."""
        prefix, listed = (
            f"Git tracks {len(files)} file{'' if len(files) == 1 else 's'} in it, in ",
            f": {', '.join(files)}",
        )
        self.assertTrue(why.startswith(prefix) and why.endswith(listed), why)
        self.same(holder, why.removeprefix(prefix).removesuffix(listed))

    def test_a_folder_git_tracks_in_the_worktree_area_is_kept_with_the_reason_and_never_deleted(self) -> None:
        templates = self.clone / ".claude" / "worktrees" / "templates"
        templates.mkdir(parents=True)
        (templates / "base.md").write_text("tracked\n", encoding="utf-8")
        git(self.clone, "add", ".claude/worktrees/templates/base.md")
        self.commit(self.clone, "track a template")
        git(self.clone, "push", "--quiet", "origin", "main")
        (templates / "local.env").write_text("ignored\n", encoding="utf-8")
        task = self.clone / ".claude" / "worktrees" / "old task"
        task.mkdir()
        (task / "notes.md").write_text("notes\n", encoding="utf-8")
        (self.clone / ".git" / "info").mkdir(exist_ok=True)
        (self.clone / ".git" / "info" / "exclude").write_text("*.env\n.claude/worktrees/old task/\n", encoding="utf-8")
        _, applied = self.clean()
        orphans = facts(applied, "ORPHAN")
        self.assertEqual(1, len(orphans), applied)
        self.same(task, orphans[0][0])
        (kept, why), *rest = facts(applied, "PRESERVED")
        self.assertEqual([], rest, applied)
        self.same(templates, kept)
        self.tracked_reason(why, self.clone, ".claude/worktrees/templates/base.md")
        self.assertIn("  Preserved:               1 — ", self.summary(applied))

        code, lines = self.invoke("remove-directory", "--plan", str(self.plan_file), "--path", str(templates))
        self.assertEqual(1, code, "a path the plan never offered needs the agent")
        self.preserved(lines, (templates, "not a detached worktree or orphan directory offered by this plan"))
        self.assertTrue((templates / "base.md").exists() and (templates / "local.env").exists())
        self.assertEqual("", git(self.clone, "status", "--porcelain"), "the main worktree lost no tracked file")

        # Git starts tracking the offered directory after the sweep: the confirmed deletion asks again.
        git(self.clone, "add", "--force", ".claude/worktrees/old task/notes.md")
        code, lines = self.invoke("remove-directory", "--plan", str(self.plan_file), "--path", str(task))
        self.assertEqual(1, code, lines)
        (kept, why), *rest = facts(lines, "PRESERVED")
        self.assertEqual([], rest, lines)
        self.same(task, kept)
        self.tracked_reason(why, self.clone, ".claude/worktrees/old task/notes.md")
        self.assertEqual([], facts(lines, "DELETED_DIR"))
        self.assertTrue((task / "notes.md").exists())

    def test_a_repository_named_like_the_shared_worktree_area_keeps_its_tracked_folders(self) -> None:
        holder = self.repos / "Worktrees"
        notes = self.area / "notes"
        notes.mkdir(parents=True)
        (notes / "readme.md").write_text("tracked by the Worktrees repository\n", encoding="utf-8")
        git(holder, "init", "--quiet")
        git(holder, "add", "my repo/notes/readme.md")
        self.commit(holder, "track notes")
        leftover = self.area / "leftover"
        leftover.mkdir()
        (leftover / "file.txt").write_text("left\n", encoding="utf-8")
        _, applied = self.clean()
        orphans = facts(applied, "ORPHAN")
        self.assertEqual(1, len(orphans), applied)
        self.same(leftover, orphans[0][0])
        (kept, why), *rest = facts(applied, "PRESERVED")
        self.assertEqual([], rest, applied)
        self.same(notes, kept)
        self.tracked_reason(why, holder, "my repo/notes/readme.md")
        self.assertTrue((notes / "readme.md").exists())

    def test_a_directory_is_kept_when_git_cannot_say_whether_a_repository_holding_it_tracks_files_in_it(self) -> None:
        holder = self.repos / "Worktrees"
        stale = self.area / "stale wt"
        stale.mkdir(parents=True)
        (holder / ".git").write_text("gitdir: nowhere\n", encoding="utf-8")
        _, applied = self.clean()
        self.assertEqual([], facts(applied, "ORPHAN"), applied)
        (kept, why), *rest = facts(applied, "PRESERVED")
        self.assertEqual([], rest, applied)
        self.same(stale, kept)
        self.assertTrue(why.startswith(f"could not ask Git whether {holder.as_posix()} tracks files in it: "), why)
        self.assertTrue(stale.is_dir())

    def test_an_orphan_is_kept_when_whether_a_directory_holding_it_is_a_repository_cannot_be_told(self) -> None:
        stale = self.area / "stale wt"
        stale.mkdir(parents=True)
        _, applied = self.clean()
        self.assertEqual(1, len(facts(applied, "ORPHAN")), applied)
        entry = self.repos / "Worktrees" / ".git"
        with stat_failing_at(entry):
            code, lines = self.invoke("remove-directory", "--plan", str(self.plan_file), "--path", str(stale))
        self.assertEqual(1, code, lines)
        why = "could not tell which directories holding it are repositories: "
        self.preserved(lines, (stale, f"{why}[Errno 13] Permission denied: {str(entry)!r}"))
        self.assertEqual([], facts(lines, "DELETED_DIR"))
        self.assertTrue(stale.is_dir())

    def test_a_directory_the_search_cannot_list_is_kept_with_why_rather_than_read_as_holding_no_leftover(self) -> None:
        stale = self.area / "stale wt"
        stale.mkdir(parents=True)
        # The worktree area itself, and a directory in it, which is searched because it might hold a worktree.
        for folder in (self.area, stale):
            with self.subTest(folder=folder):
                with unlistable(folder):
                    _, applied = self.clean()
                self.assertEqual([], facts(applied, "ORPHAN"), applied)
                why = "could not list it to look for directories Git no longer tracks: "
                self.preserved(applied, (folder, f"{why}[Errno 13] Permission denied: {str(folder)!r}"))
                self.assertTrue(stale.is_dir())

    def test_a_directory_whose_git_entry_cannot_be_told_about_is_never_offered(self) -> None:
        stale = self.area / "stale wt"
        stale.mkdir(parents=True)
        with stat_failing_at(stale / ".git"):
            _, applied = self.clean()
        self.assertEqual([], facts(applied, "ORPHAN"), applied)
        self.assertTrue(stale.is_dir())

    def test_an_offered_orphan_whose_stat_fails_is_kept_rather_than_read_as_gone(self) -> None:
        stale = self.area / "stale wt"
        stale.mkdir(parents=True)
        _, applied = self.clean()
        self.assertEqual(1, len(facts(applied, "ORPHAN")), applied)
        with stat_failing_at(stale):
            code, lines = self.invoke("remove-directory", "--plan", str(self.plan_file), "--path", str(stale))
        self.assertEqual(1, code, lines)
        why = f"could not tell whether it is still there: [Errno 13] Permission denied: {str(stale)!r}"
        self.preserved(lines, (stale, why))
        self.assertTrue(stale.is_dir())

    def outside_area(self, name: str, *inner: str) -> Path:
        """A directory outside the repository and the worktree area, holding `inner` and a victim directory in it."""
        target = self.root / name
        victim = target.joinpath(*inner, "victim")
        victim.mkdir(parents=True)
        (victim / "keep.txt").write_text("keep\n", encoding="utf-8")
        return target

    def test_a_link_on_the_way_to_a_worktree_area_is_never_followed_and_nothing_beyond_it_is_offered(self) -> None:
        # A junction on Windows and a symbolic link elsewhere: the repository's .claude, and the shared area itself.
        claude = self.outside_area("claude target", "worktrees")
        link_directory(claude, self.clone / ".claude")
        (self.clone / ".git" / "info").mkdir(exist_ok=True)
        # No trailing slash: Git lists a symbolic link as a file, which a directory-only pattern does not exclude.
        (self.clone / ".git" / "info" / "exclude").write_text(".claude\n", encoding="utf-8")
        shared = self.outside_area("shared target", "my repo")
        link_directory(shared, self.repos / "Worktrees")
        _, applied = self.clean()
        self.assertEqual([], facts(applied, "ORPHAN"))
        plan = rc.load_plan(self.plan_file)
        self.assertEqual([], rc.orphan_directories([], plan["orphan_areas"], rc.area_anchors(plan)))

        # Were a search to name a directory beyond the link, the confirmed deletion still refuses it.
        victim = self.clone / ".claude" / "worktrees" / "victim"
        output = io.StringIO()
        with (
            mock.patch.object(rc, "orphan_directories", return_value=[str(victim)]),
            contextlib.redirect_stdout(output),
        ):
            self.assertFalse(rc.delete_orphan(rc.Services(gh=self.github), plan, str(victim)))
        self.assertEqual(
            [[str(victim), "it resolves outside the worktree areas"]],
            facts(output.getvalue().splitlines(), "PRESERVED"),
        )
        self.assertTrue((claude / "worktrees" / "victim" / "keep.txt").exists())
        self.assertTrue((shared / "my repo" / "victim" / "keep.txt").exists())

    def test_a_worktree_area_that_is_itself_a_link_is_never_searched(self) -> None:
        # A junction on Windows and a symbolic link elsewhere, in place of the repository's .claude/worktrees.
        target = self.outside_area("worktrees target")
        (self.clone / ".claude").mkdir()
        link_directory(target, self.clone / ".claude" / "worktrees")
        (self.clone / ".git" / "info").mkdir(exist_ok=True)
        (self.clone / ".git" / "info" / "exclude").write_text(".claude\n", encoding="utf-8")
        _, applied = self.clean()
        self.assertEqual([], facts(applied, "ORPHAN"))
        plan = rc.load_plan(self.plan_file)
        self.assertEqual([], rc.orphan_directories([], plan["orphan_areas"], rc.area_anchors(plan)))
        self.assertTrue((target / "victim" / "keep.txt").exists())

    def test_the_confirmed_deletion_refuses_a_directory_that_resolves_outside_its_worktree_area(self) -> None:
        stale = self.area / "stale wt"
        stale.mkdir(parents=True)
        _, applied = self.clean()
        self.assertEqual(1, len(facts(applied, "ORPHAN")), applied)
        target = self.outside_area("outside target")
        link_directory(target, self.area / "linked")
        # The area is searchable, but the directory named lies beyond a link inside it.
        beyond = self.area / "linked" / "victim"
        plan = rc.load_plan(self.plan_file)
        output = io.StringIO()
        with (
            mock.patch.object(rc, "orphan_directories", return_value=[str(beyond)]),
            contextlib.redirect_stdout(output),
        ):
            self.assertFalse(rc.delete_orphan(rc.Services(gh=self.github), plan, str(beyond)))
        self.assertEqual(
            [[str(beyond), "it resolves outside the worktree areas"]],
            facts(output.getvalue().splitlines(), "PRESERVED"),
        )
        self.assertTrue((target / "victim" / "keep.txt").exists())

    def test_an_orphan_that_cannot_be_deleted_is_kept_with_the_reason_and_exits_1(self) -> None:
        stale = self.area / "stale wt"
        stale.mkdir(parents=True)
        (stale / "locked.txt").write_text("in use\n", encoding="utf-8")
        _, applied = self.clean()
        self.assertEqual(1, len(facts(applied, "ORPHAN")), applied)
        with mock.patch.object(shutil, "rmtree", side_effect=PermissionError(13, "Permission denied")):
            code, lines = self.invoke("remove-directory", "--plan", str(self.plan_file), "--path", str(stale))
        self.assertEqual(1, code, lines)
        self.preserved(lines, (stale, "could not delete it: [Errno 13] Permission denied"))
        self.assertTrue((stale / "locked.txt").exists())
        self.assertIn("  Orphans (kept):          1 — ", self.summary(lines))

    def test_an_orphan_whose_deletion_is_refused_keeps_its_permissions_and_those_of_what_it_links_to(self) -> None:
        # As in a folder its owner may not write, whose entries macOS and Linux refuse to delete, or on Windows a file
        # another process holds open. The file is the user's to read again, and the link's target is outside the orphan.
        outside = self.root / "outside target"
        outside.mkdir()
        orphans = {refused: self.area / f"stale {refused}" for refused in ("notes.txt", "link")}
        for orphan in orphans.values():
            orphan.mkdir(parents=True)
            (orphan / "notes.txt").write_text("notes\n", encoding="utf-8")
            link_directory(outside, orphan / "link")
        outside.chmod(0o444)
        self.addCleanup(outside.chmod, 0o755)
        _, applied = self.clean()
        self.assertEqual(2, len(facts(applied, "ORPHAN")), applied)
        for refused, orphan in orphans.items():
            kept = (orphan, orphan / refused, outside)
            before = [stat.S_IMODE(path.stat().st_mode) for path in kept]
            with self.subTest(refused=refused), refusing_deletion(refused):
                code, lines = self.invoke("remove-directory", "--plan", str(self.plan_file), "--path", str(orphan))
                self.assertEqual(1, code, lines)
                self.assertTrue(os.path.lexists(orphan / refused))
                self.assertEqual(before, [stat.S_IMODE(path.stat().st_mode) for path in kept])

    def worktree_facts(self, planned: list[str]) -> dict[str, tuple[str, str]]:
        """Each worktree the plan judged, by folder name: its action and detail."""
        return {Path(fields[0]).name: (fields[2], fields[3]) for fields in facts(planned, "WORKTREE")}

    def test_a_worktree_with_an_operation_in_progress_or_refs_of_its_own_is_kept_with_the_reason(self) -> None:
        for step in range(3):
            self.commit(self.clone, f"step {step}")
        git(self.clone, "push", "--quiet", "origin", "main")
        main = git(self.clone, "rev-parse", "main")
        trees = {name: self.area / f"{name} wt" for name in ("bisecting", "rebasing", "ref-holding", "plain")}
        for name in ("bisecting", "ref-holding", "plain"):
            git(self.clone, "worktree", "add", "--quiet", "--detach", str(trees[name]), main)
        git(trees["bisecting"], "bisect", "start", "main", "main~2")
        git(self.clone, "branch", "rebasing", "main~1")
        git(self.clone, "worktree", "add", "--quiet", str(trees["rebasing"]), "rebasing")
        stopped = subprocess.run(
            ["git", "-C", str(trees["rebasing"]), "rebase", "--exec", "exit 1", "main~2"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertNotEqual(0, stopped.returncode, "the rebase stops at its failing exec line")
        own = git(trees["ref-holding"], "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "kept by a worktree ref")
        git(trees["ref-holding"], "update-ref", "refs/worktree/keep", own)
        for tree in trees.values():
            self.assertEqual("", git(tree, "status", "--porcelain"), tree)
        planned, applied = self.clean()
        judged = self.worktree_facts(planned)
        self.assertEqual(("ask", "clean, its commit is on main or a remote branch"), judged["plain wt"])
        action, detail = judged["bisecting wt"]
        self.assertEqual("keep", action)
        self.assertTrue(
            detail.startswith(
                "has a bisect in progress; holds 2 refs only it sees: refs/bisect/bad, refs/bisect/good-"
            ),
            detail,
        )
        self.assertEqual(("keep", "has a rebase in progress"), judged["rebasing wt"])
        self.assertEqual(("keep", "holds 1 ref only it sees: refs/worktree/keep"), judged["ref-holding wt"])
        self.assertEqual(["plain wt"], [Path(fields[0]).name for fields in facts(applied, "CONFIRM_DETACHED")])
        self.assertIn("rebasing wt (has a rebase in progress)", self.summary(applied))

        # A ref made after the offer: the confirmed removal asks again and keeps the worktree.
        git(trees["plain"], "update-ref", "refs/worktree/later", own)
        code, lines = self.invoke("remove-directory", "--plan", str(self.plan_file), "--path", str(trees["plain"]))
        self.assertEqual(1, code, lines)
        (kept, why), *rest = facts(lines, "PRESERVED")
        self.assertEqual([], rest, lines)
        self.same(trees["plain"], kept)
        self.assertTrue(why.endswith(" holds 1 ref only it sees: refs/worktree/later"), why)
        self.assertEqual([], facts(lines, "REMOVED"))
        self.assertTrue(all(tree.is_dir() for tree in trees.values()), "nothing is removed")
        self.assertEqual(own, git(trees["plain"], "rev-parse", "refs/worktree/later"))

    def test_edits_hidden_from_status_keep_a_worktree_and_a_sparse_worktree_is_still_removed(self) -> None:
        for name, content in (("settings.json", "{}\n"), ("docs/guide.md", "guide\n"), ("src/app.py", "pass\n")):
            (self.clone / name).parent.mkdir(parents=True, exist_ok=True)
            (self.clone / name).write_text(content, encoding="utf-8")
        git(self.clone, "add", "settings.json", "docs/guide.md", "src/app.py")
        self.commit(self.clone, "files")
        git(self.clone, "push", "--quiet", "origin", "main")
        for name in ("skipped", "assumed", "sparse"):
            self.finished_branch(name)
        trees = {name: self.area / f"{name} wt" for name in ("skipped", "assumed", "sparse", "detached")}
        for name in ("skipped", "assumed", "sparse"):
            git(self.clone, "worktree", "add", "--quiet", str(trees[name]), name)
        git(self.clone, "worktree", "add", "--quiet", "--detach", str(trees["detached"]), "main")
        for name, bit in (
            ("skipped", "--skip-worktree"),
            ("assumed", "--assume-unchanged"),
            ("detached", "--assume-unchanged"),
        ):
            (trees[name] / "settings.json").write_text('{"local": true}\n', encoding="utf-8")
            git(trees[name], "update-index", bit, "settings.json")
        git(trees["sparse"], "sparse-checkout", "set", "src")
        self.assertFalse((trees["sparse"] / "docs" / "guide.md").exists(), "the sparse checkout leaves docs out")
        for tree in trees.values():
            self.assertEqual("", git(tree, "status", "--porcelain"), tree)
        planned, applied = self.clean()
        hidden = "holds edits status does not show, to 1 file marked skip-worktree or assume-unchanged: settings.json"
        judged = self.worktree_facts(planned)
        self.assertEqual(
            {"skipped wt": ("held", hidden), "assumed wt": ("held", hidden)},
            {name: judged[name] for name in ("skipped wt", "assumed wt")},
        )
        self.assertEqual(("keep", hidden), judged["detached wt"])
        self.assertEqual(["sparse wt"], [Path(fields[0]).name for fields in facts(applied, "REMOVED")])
        self.assertEqual(["sparse"], [fields[0] for fields in facts(applied, "DELETED")])
        self.assertEqual([], facts(applied, "CONFIRM_DETACHED"))
        for name in ("skipped", "assumed", "detached"):
            self.assertEqual('{"local": true}\n', (trees[name] / "settings.json").read_text(encoding="utf-8"))
        self.assertIsNotNone(self.tip("skipped"))
        self.assertIsNotNone(self.tip("assumed"))
        summary = self.summary(applied)
        self.assertIn("  Dirty worktrees skipped: 2 — ", summary)
        self.assertIn(f"(skipped; {hidden})", summary)

    def test_a_confirmed_orphan_whose_area_a_link_now_reaches_is_refused_with_the_reason_and_exits_1(self) -> None:
        stale = self.area / "stale wt"
        stale.mkdir(parents=True)
        (stale / "file.txt").write_text("left\n", encoding="utf-8")
        _, applied = self.clean()
        self.assertEqual(1, len(facts(applied, "ORPHAN")), applied)
        moved = self.root / "moved area"
        self.area.rename(moved)
        link_directory(moved, self.area)
        code, lines = self.invoke("remove-directory", "--plan", str(self.plan_file), "--path", str(stale))
        self.assertEqual(1, code, lines)
        self.preserved(lines, (stale, "it resolves outside the worktree areas"))
        self.assertTrue((moved / "stale wt" / "file.txt").is_file())

    def test_a_confirmed_orphan_that_is_a_file_now_is_kept_and_named_as_one_and_exits_1(self) -> None:
        stale = self.area / "stale wt"
        stale.mkdir(parents=True)
        _, applied = self.clean()
        self.assertEqual(1, len(facts(applied, "ORPHAN")), applied)
        stale.rmdir()
        stale.write_text("text of the user's\n", encoding="utf-8")
        code, lines = self.invoke("remove-directory", "--plan", str(self.plan_file), "--path", str(stale))
        self.assertEqual(1, code, lines)
        self.preserved(lines, (stale, "it is not a directory any more"))
        self.assertEqual("text of the user's\n", stale.read_text(encoding="utf-8"))

    def offered_leftover(self, name: str = "stale wt") -> Path:
        """A directory Git does not track, holding a note and an empty folder, that a sweep has just offered."""
        stale = self.area / name
        (stale / "src").mkdir(parents=True)
        (stale / "notes.txt").write_text("old\n", encoding="utf-8")
        _, applied = self.clean()
        self.assertEqual(1, len(facts(applied, "ORPHAN")), applied)
        return stale

    def remove(self, *paths: Path) -> tuple[int, list[str]]:
        named = [argument for path in paths for argument in ("--path", str(path))]
        return self.invoke("remove-directory", "--plan", str(self.plan_file), *named)

    def assert_kept_as_changed(self, stale: Path) -> None:
        """A confirmation keeps the directory, whose contents are not those the sweep offered, and exits 0."""
        code, lines = self.remove(stale)
        self.assertEqual([], facts(lines, "DELETED_DIR"), lines)
        self.preserved(lines, (stale, NO_LONGER_OFFERED))
        self.assertEqual(0, code, lines)
        self.assertTrue(stale.is_dir())

    def test_a_confirmed_orphan_another_directory_replaced_is_kept(self) -> None:
        stale = self.offered_leftover()
        stale.rename(self.root / "moved away")
        stale.mkdir()
        (stale / "work.txt").write_text("the user's\n", encoding="utf-8")
        self.assert_kept_as_changed(stale)
        self.assertEqual("the user's\n", (stale / "work.txt").read_text(encoding="utf-8"))

    def test_a_confirmed_orphan_deleted_and_made_again_with_the_same_entries_is_kept(self) -> None:
        stale = self.offered_leftover()
        shutil.rmtree(stale)
        (stale / "src").mkdir(parents=True)
        (stale / "notes.txt").write_text("new\n", encoding="utf-8")
        self.assert_kept_as_changed(stale)
        self.assertEqual("new\n", (stale / "notes.txt").read_text(encoding="utf-8"))

    def test_a_confirmed_orphan_whose_contents_changed_since_the_sweep_is_kept(self) -> None:
        changes: dict[str, Callable[[Path], object]] = {
            "a file added": lambda stale: (stale / "src" / "added.txt").write_text("new\n", encoding="utf-8"),
            "a folder added": lambda stale: (stale / "src" / "added").mkdir(),
            "a file edited at the same size": lambda stale: rewrite(stale / "notes.txt", "new\n", later=1),
            "a file edited and its time put back": lambda stale: rewrite(stale / "notes.txt", "longer\n", later=0),
            "a file made read-only": lambda stale: (stale / "notes.txt").chmod(stat.S_IREAD),
            "a file removed": lambda stale: (stale / "notes.txt").unlink(),
            "a file renamed": lambda stale: (stale / "notes.txt").rename(stale / "other.txt"),
            "a file moved into a folder": lambda stale: (stale / "notes.txt").rename(stale / "src" / "notes.txt"),
            "a link added": lambda stale: link_directory(self.root, stale / "link"),
        }
        for index, (name, change) in enumerate(changes.items()):
            with self.subTest(name):
                stale = self.offered_leftover(f"stale {index}")
                change(stale)
                self.assert_kept_as_changed(stale)
                remove_tree(stale)

    def test_a_confirmed_orphan_with_a_folder_replaced_by_one_of_the_same_names_is_kept(self) -> None:
        # Each new folder is made while the old one is there, so no file system gives it the old one's file number.
        for replaced in ("", "src"):
            with self.subTest(replaced or "the directory itself"):
                stale = self.area / "stale wt"
                (stale / "src").mkdir(parents=True)
                _, applied = self.clean()
                self.assertEqual(1, len(facts(applied, "ORPHAN")), applied)
                made = self.root / "made"
                made.mkdir()
                old = stale / replaced
                for child in old.iterdir():
                    child.rename(made / child.name)
                old.rmdir()
                made.rename(old)
                self.assert_kept_as_changed(stale)
                shutil.rmtree(stale)

    def test_a_ds_store_finder_wrote_since_the_sweep_leaves_the_offer_as_it_was_and_another_does_not(self) -> None:
        stale = self.offered_leftover()
        store = stale / "src" / ".DS_Store"
        store.write_bytes(b"the user's own file of that name")
        self.assert_kept_as_changed(stale)
        store.write_bytes(b"\x00\x00\x00\x01Bud1" + b"\x00" * 16)
        code, lines = self.remove(stale)
        self.assertEqual((0, 1), (code, len(facts(lines, "DELETED_DIR"))), lines)
        self.assertFalse(stale.exists())

    def test_a_directory_not_readable_whole_is_not_offered_and_a_confirmation_of_one_exits_1(self) -> None:
        stale = self.area / "stale wt"
        stale.mkdir(parents=True)
        notes = stale / "notes.txt"
        notes.write_text("old\n", encoding="utf-8")
        denied = f"[Errno 13] Permission denied: {str(notes)!r}"
        with stat_failing_at(notes):
            _, applied = self.clean()
        self.assertEqual([], facts(applied, "ORPHAN"), applied)
        self.preserved(
            applied, (stale, f"could not read all of it, so a confirmation could not tell whether it changed: {denied}")
        )
        _, applied = self.clean()
        self.assertEqual(1, len(facts(applied, "ORPHAN")), applied)
        with stat_failing_at(notes):
            code, lines = self.remove(stale)
        self.assertEqual(1, code, lines)
        self.preserved(lines, (stale, f"could not tell whether it still holds what the sweep offered: {denied}"))
        self.assertTrue(notes.is_file())

    def test_a_plan_that_records_no_contents_for_an_orphan_it_offered_deletes_nothing(self) -> None:
        # As a sweep saved a plan before it recorded them.
        stale = self.offered_leftover()
        plan = rc.load_plan(self.plan_file)
        del plan["orphan_digests"]
        rc.save_plan(self.plan_file, plan)
        code, lines = self.remove(stale)
        self.assertEqual(1, code, lines)
        why = "this plan does not record what it held when it was offered; run the sweep again for a new plan"
        self.preserved(lines, (stale, why))
        self.assertTrue((stale / "notes.txt").is_file())

    def test_an_orphan_a_deletion_removed_part_of_needs_a_new_sweep(self) -> None:
        # The folder refused holds a file, since a folder goes only once it is empty: rmtree deletes the files beside a
        # folder before it on macOS and Linux, and after it on Windows.
        stale = self.area / "stale wt"
        (stale / "src").mkdir(parents=True)
        inner = stale / "src" / "inner.txt"
        inner.write_text("old\n", encoding="utf-8")
        _, applied = self.clean()
        self.assertEqual(1, len(facts(applied, "ORPHAN")), applied)
        with refusing_deletion("src"):
            code, lines = self.remove(stale)
        self.assertEqual(1, code, lines)
        self.assertFalse(inner.exists(), "the deletion got as far as the file in the refused folder")
        self.assertTrue(inner.parent.is_dir())
        self.assert_kept_as_changed(stale)
        _, applied = self.clean()
        self.assertEqual(1, len(facts(applied, "ORPHAN")), applied)
        code, lines = self.remove(stale)
        self.assertEqual((0, 1), (code, len(facts(lines, "DELETED_DIR"))), lines)

    def test_removing_other_confirmed_directories_leaves_each_offer_as_it_was(self) -> None:
        # Beside each other in a folder the search entered for its worktree, which the removals then leave empty.
        group = self.area / "group"
        git(self.clone, "worktree", "add", "--quiet", "--detach", str(group / "detached wt"), "main")
        offered = [group / name for name in ("first", "second", "third")]
        for leftover in offered:
            (leftover / "inner").mkdir(parents=True)
            (leftover / "inner" / "notes.txt").write_text("left\n", encoding="utf-8")
        _, applied = self.clean()
        self.assertEqual(3, len(facts(applied, "ORPHAN")), applied)
        code, lines = self.remove(*offered, group / "detached wt")
        self.assertEqual(0, code, lines)
        self.assertEqual((3, 1), (len(facts(lines, "DELETED_DIR")), len(facts(lines, "REMOVED"))), lines)
        self.assertFalse(group.exists())

    def assert_linked_leftovers_deleted(self, store: Path, *worktrees: Path) -> None:
        """Two directories, each holding a hard link to `store`, as packages linked from one store, are offered and
        then deleted as confirmed, after `worktrees`. On macOS and Linux, removing one link changes the time the
        metadata of each other link changed."""
        offered = [self.area / name for name in ("first", "second")]
        for leftover in offered:
            leftover.mkdir(parents=True)
            os.link(store, leftover / "linked.txt")
        _, applied = self.clean()
        self.assertEqual(2, len(facts(applied, "ORPHAN")), applied)
        code, lines = self.remove(*worktrees, *offered)
        self.assertEqual([], facts(lines, "PRESERVED"), lines)
        self.assertEqual((0, 2), (code, len(facts(lines, "DELETED_DIR"))), lines)
        self.assertEqual(len(worktrees), len(facts(lines, "REMOVED")), lines)

    def test_directories_holding_hard_links_to_one_file_are_all_deleted_as_confirmed(self) -> None:
        store = self.root / "store.txt"
        store.write_text("linked\n", encoding="utf-8")
        self.assert_linked_leftovers_deleted(store)
        self.assertEqual("linked\n", store.read_text(encoding="utf-8"))

    def test_directories_holding_hard_links_to_a_file_of_a_worktree_removed_first_are_deleted(self) -> None:
        (self.clone / "linked.txt").write_text("linked\n", encoding="utf-8")
        git(self.clone, "add", "linked.txt")
        self.commit(self.clone, "a tracked file")
        git(self.clone, "push", "--quiet", "origin", "main")
        tree = self.area / "detached wt"
        git(self.clone, "worktree", "add", "--quiet", "--detach", str(tree), "main")
        self.assert_linked_leftovers_deleted(tree / "linked.txt", tree)

    def test_an_offered_directory_reached_through_a_link_inside_the_area_is_kept(self) -> None:
        # The link leads to the very folder that was there, so what the directory holds is as offered.
        group = self.area / "group"
        tree = group / "detached wt"
        git(self.clone, "worktree", "add", "--quiet", "--detach", str(tree), "main")
        leftover = group / "middle" / "leftover"
        leftover.mkdir(parents=True)
        (leftover / "notes.txt").write_text("left\n", encoding="utf-8")
        git(self.clone, "worktree", "add", "--quiet", "--detach", str(group / "middle" / "detached wt"), "main")
        _, applied = self.clean()
        self.same(leftover, facts(applied, "ORPHAN")[0][0])
        code, lines = self.remove(tree, group / "middle" / "detached wt")
        self.assertEqual((0, 2), (code, len(facts(lines, "REMOVED"))), lines)
        moved = self.area / "moved"
        leftover.parent.rename(moved)
        link_directory(moved, leftover.parent)
        code, lines = self.remove(leftover)
        self.assertEqual([], facts(lines, "DELETED_DIR"), lines)
        self.preserved(lines, (leftover, "no longer a directory Git does not track"))
        self.assertEqual(0, code, lines)
        self.assertTrue((moved / "leftover" / "notes.txt").is_file())

    def test_leftovers_beside_a_worktree_removed_first_are_deleted_as_confirmed(self) -> None:
        # Without its worktree the folder is itself a directory Git does not track, the outermost the search finds.
        group = self.area / "group"
        git(self.clone, "worktree", "add", "--quiet", "--detach", str(group / "detached wt"), "main")
        offered = [group / "first", group / "deeper" / "second"]
        for leftover in offered:
            leftover.mkdir(parents=True)
            (leftover / "notes.txt").write_text("left\n", encoding="utf-8")
        git(self.clone, "worktree", "add", "--quiet", "--detach", str(group / "deeper" / "detached wt"), "main")
        _, applied = self.clean()
        self.assertEqual(2, len(facts(applied, "ORPHAN")), applied)
        code, lines = self.remove(group / "detached wt", group / "deeper" / "detached wt", *offered)
        self.assertEqual([], facts(lines, "PRESERVED"), lines)
        self.assertEqual((0, 2), (code, len(facts(lines, "DELETED_DIR"))), lines)
        self.assertFalse(group.exists())

    def cloned_at(self, root: Path) -> Path:
        """A clone of the remote at `root` whose build and .claude folders Git ignores, each holding a file."""
        root.parent.mkdir(parents=True, exist_ok=True)
        git(self.root, "clone", "--quiet", str(self.remote), str(root))
        (root / ".git" / "info").mkdir(exist_ok=True)
        (root / ".git" / "info" / "exclude").write_text("/build/\n/.claude/\n", encoding="utf-8")
        for folder in (root / "build", root / ".claude" / "worktrees" / "leftover"):
            folder.mkdir(parents=True)
            (folder / "kept.txt").write_text("kept\n", encoding="utf-8")
        return root

    def swept(self, target: Path) -> tuple[Path, list[str]]:
        """The plan and the lines of a sweep of the repository named by its absolute path."""
        code, lines = self.invoke("sweep", "--repos-root", str(self.repos), str(target))
        self.assertEqual(0, code, lines)
        return Path(facts(lines, "PLAN")[0][0]), lines

    def confirm_as_offered(self, plan_file: Path, *paths: Path) -> tuple[int, list[str]]:
        """Confirm paths on a plan that offered each, as an earlier version saved one, with what each holds now."""
        plan = rc.load_plan(plan_file)
        for path in paths:
            plan["events"].append(["ORPHAN", path.as_posix()])
            plan.setdefault("orphan_digests", {})[path.as_posix()] = rc.tree_digest(path)
        rc.save_plan(plan_file, plan)
        named = [argument for path in paths for argument in ("--path", str(path))]
        return self.invoke("remove-directory", "--plan", str(plan_file), *named)

    def test_a_repository_in_the_worktree_area_named_after_it_keeps_its_git_directory_and_its_own_folders(self) -> None:
        shared = self.repos / "Worktrees"
        link = self.root / "linked" / "through"
        link.parent.mkdir()
        cases = {
            "the area is the root": (self.cloned_at(shared / "tool"), shared / "tool"),
            "the area holds the root": (self.cloned_at(shared / "held" / "held"), shared / "held" / "held"),
            "the root is reached through a link": (self.cloned_at(shared / "through"), link),
        }
        link_directory(shared / "through", link)
        (shared / "held" / "beside").mkdir()
        for name, (root, target) in cases.items():
            with self.subTest(name):
                plan_file, lines = self.swept(target)
                offered = [fields[0] for fields in facts(lines, "ORPHAN")]
                self.assertEqual([(target / ".claude" / "worktrees" / "leftover").as_posix()], offered, lines)
                own = [shared / root.relative_to(shared) / folder for folder in (".git", "build")]
                code, lines = self.confirm_as_offered(plan_file, *own)
                self.assertEqual(1, code, lines)
                self.assertEqual([], facts(lines, "DELETED_DIR"), lines)
                why = "the worktree area it lies in is the repository's own folder or holds it"
                self.preserved(lines, *((folder, why) for folder in own))
                self.assertTrue((root / "build" / "kept.txt").is_file())
                self.assertEqual("main", git(root, "branch", "--show-current"))
                leftover = target / ".claude" / "worktrees" / "leftover"
                code, lines = self.invoke("remove-directory", "--plan", str(plan_file), "--path", str(leftover))
                self.assertEqual((0, 1), (code, len(facts(lines, "DELETED_DIR"))), lines)

    def test_a_checkout_at_a_worktree_area_itself_is_never_searched_and_nothing_in_it_is_deleted(self) -> None:
        own = self.clone / ".claude" / "worktrees"
        why = "the worktree area it lies in is itself a repository or a worktree"
        remote = str(self.remote)

        def unlinked(area: Path) -> None:
            git(self.clone, "worktree", "add", "--quiet", "--detach", str(area))
            git(self.clone, "worktree", "lock", str(area))
            (area / ".git").unlink()

        cases: dict[str, tuple[Path, str, Callable[[Path], object]]] = {
            "a clone": (self.area, ".git", lambda area: git(self.root, "clone", "--quiet", remote, str(area))),
            "a clone at the repository's own area": (
                own,
                ".git",
                lambda area: git(self.root, "clone", "--quiet", remote, str(area)),
            ),
            "a linked worktree": (
                self.area,
                "scratch",
                lambda area: git(self.clone, "worktree", "add", "--quiet", "-b", "at-area", str(area)),
            ),
            "a linked worktree whose .git is gone": (self.area, "scratch", unlinked),
            "a bare clone": (
                self.area,
                "objects",
                lambda area: git(self.root, "clone", "--quiet", "--bare", remote, str(area)),
            ),
        }
        exclude = self.clone / ".git" / "info" / "exclude"
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text("/.claude/\n", encoding="utf-8")
        for name, (area, inside, make) in cases.items():
            with self.subTest(name):
                make(area)
                (area / "scratch").mkdir()
                (area / "scratch" / "kept.txt").write_text("kept\n", encoding="utf-8")
                plan_file, lines = self.swept(self.clone)
                self.assertEqual([], facts(lines, "ORPHAN"), lines)
                code, lines = self.confirm_as_offered(plan_file, area / inside)
                self.assertEqual(1, code, lines)
                self.preserved(lines, (area / inside, why))
                self.assertTrue((area / inside).exists())
                if make is unlinked:
                    git(self.clone, "worktree", "unlock", str(area))
                remove_tree(area)
                git(self.clone, "worktree", "prune")

    def test_a_bare_repository_in_a_worktree_area_is_never_offered_while_a_leftover_beside_it_is(self) -> None:
        store, leftover = self.area / "stores" / "store.git", self.area / "stores" / "leftover"
        git(self.root, "clone", "--quiet", "--bare", str(self.remote), str(store))
        # Two of the three names Git's own directory holds make no repository.
        (leftover / "objects").mkdir(parents=True)
        (leftover / "refs").mkdir()
        plan_file, lines = self.swept(self.clone)
        self.assertEqual([[leftover.as_posix()]], facts(lines, "ORPHAN"), lines)
        why = "no longer a directory Git does not track"
        code, lines = self.confirm_as_offered(plan_file, store, store.parent)
        self.assertEqual(0, code, lines)
        self.preserved(lines, (store, why), (store.parent, why))
        self.assertTrue((store / "HEAD").is_file())
        code, lines = self.invoke("remove-directory", "--plan", str(plan_file), "--path", str(leftover))
        self.assertEqual((0, 1), (code, len(facts(lines, "DELETED_DIR"))), lines)

    def test_an_area_whose_git_entry_cannot_be_told_about_is_named_and_nothing_in_it_is_deleted(self) -> None:
        stale = self.area / "stale wt"
        stale.mkdir(parents=True)
        _, applied = self.clean()
        self.assertEqual(1, len(facts(applied, "ORPHAN")), applied)
        entry = self.area / ".git"
        denied = f"[Errno 13] Permission denied: {str(entry)!r}"
        with stat_failing_at(entry):
            code, lines = self.invoke("remove-directory", "--plan", str(self.plan_file), "--path", str(stale))
            self.assertEqual(1, code, lines)
            why = f"could not tell whether the worktree area it lies in is itself a repository: {denied}"
            self.preserved(lines, (stale, why))
            _, applied = self.clean()
        self.assertEqual([], facts(applied, "ORPHAN"), applied)
        why = f"could not list it to look for directories Git no longer tracks: {denied}"
        self.preserved(applied, (self.area, why))
        self.assertTrue(stale.is_dir())

    def test_a_git_directory_kept_in_the_worktree_area_is_never_offered_or_deleted_nor_what_holds_or_lies_in_it(
        self,
    ) -> None:
        store = self.area / "stores" / "store"
        store.parent.mkdir(parents=True)
        (self.clone / ".git").rename(store)
        link_directory(store, self.clone / ".git")
        plan_file, lines = self.swept(self.clone)
        self.assertEqual([], facts(lines, "ORPHAN"), lines)
        why = f"it is, holds, or lies in the repository's own Git directory {store.as_posix()}"
        paths = (store.parent, store, store / "refs")
        # Git lists the moved directory as the main worktree, so the search passes it by; were it to name one, the
        # offer still refuses it.
        named = [path.as_posix() for path in paths]
        with mock.patch.object(rc, "orphan_search", return_value=(named, [])):
            _, applied = self.clean()
        self.assertEqual([], facts(applied, "ORPHAN"), applied)
        self.preserved(applied, *((path, why) for path in paths))
        code, lines = self.confirm_as_offered(plan_file, *paths)
        self.assertEqual(1, code, lines)
        self.assertEqual([], facts(lines, "DELETED_DIR"), lines)
        self.preserved(lines, *((path, why) for path in paths))
        self.assertEqual("main", git(self.clone, "branch", "--show-current"))

    def test_a_directory_is_kept_when_git_cannot_say_where_the_repository_s_git_directory_is(self) -> None:
        stale = self.offered_leftover()
        plan = rc.load_plan(self.plan_file)
        services = rc.Services(gh=self.github)
        failure = git_client.GitError("git rev-parse failed: no answer")
        answers: dict[str, dict[str, Any]] = {
            "could not ask Git where the repository's own Git directory is: git rev-parse failed: no answer": {
                "side_effect": failure
            },
            "Git names no Git directory for the repository": {"return_value": None},
        }
        for why, answer in answers.items():
            output = io.StringIO()
            with (
                self.subTest(why),
                mock.patch.object(services.git, "rev_parse_path", **answer),
                contextlib.redirect_stdout(output),
            ):
                self.assertFalse(rc.delete_orphan(services, plan, stale.as_posix()))
                self.preserved(output.getvalue().splitlines(), (stale, why))
                self.assertTrue((stale / "notes.txt").is_file())

    def test_an_offered_directory_around_a_deleted_one_no_longer_holds_what_was_offered(self) -> None:
        outer = self.offered_leftover("outer")
        inner = outer / "src"
        plan = rc.load_plan(self.plan_file)
        plan["events"].append(["ORPHAN", inner.as_posix()])
        plan["orphan_digests"][inner.as_posix()] = rc.tree_digest(inner)
        rc.save_plan(self.plan_file, plan)
        code, lines = self.remove(inner, outer)
        self.assertEqual(0, code, lines)
        self.same(inner, facts(lines, "DELETED_DIR")[0][0])
        self.preserved(lines, (outer, NO_LONGER_OFFERED))
        self.assertTrue((outer / "notes.txt").is_file())

    def test_an_entry_whose_name_does_not_survive_one_line_is_not_offered_and_says_why(self) -> None:
        separator = "\u2028"
        branch = f"odd{separator}gone"
        self.finished_branch(branch, merged=False, state=None)
        sha = self.tip(branch)
        detached = self.area / f"odd{separator}detached wt"
        git(self.clone, "worktree", "add", "--quiet", "--detach", str(detached), "main")
        leftover = self.area / f"left{separator}over"
        leftover.mkdir()
        _, applied = self.clean()
        for kind in ("UNMERGED", "CONFIRM_DETACHED", "ORPHAN", "CONFIRM_LOCAL"):
            self.assertEqual([], facts(applied, kind), kind)
        offers = [fields for fields in facts(applied, "PRESERVED") if fields[1].startswith("not offered: ")]
        self.assertEqual([UNNAMEABLE.format(name) for name, _ in offers], [why for _, why in offers], applied)
        self.assertEqual(
            ["left over", "odd detached wt", "odd gone"], sorted(name.rsplit("/", 1)[-1] for name, _ in offers)
        )
        self.assertTrue(all(separator not in line for line in applied), "every fact stays on one line")
        self.assertEqual(sha, self.tip(branch))
        self.assertTrue(detached.is_dir() and leftover.is_dir())

    def test_a_link_where_a_regenerable_directory_is_named_is_not_regenerable(self) -> None:
        entries = cleanup_policy.configured(".venv")
        tree = self.root / "layout"
        (tree / "web").mkdir(parents=True)
        git(tree, "init", "--quiet")  # an added entry is asked of Git, which tracks nothing here
        (tree / "web" / "package.json").write_text("{}\n", encoding="utf-8")
        target = self.outside_area("store")
        link_directory(target, tree / "web" / "node_modules")
        link_directory(target, tree / ".vs")
        link_directory(target, tree / ".venv")
        for entry in ("web/node_modules/", "web/node_modules/victim/keep.txt", ".vs/", ".vs/victim/", ".venv/lib/"):
            with self.subTest(entry=entry):
                self.assertFalse(is_regenerable(entry, tree, entries))
        (tree / "real").mkdir()
        link_directory(tree / "real", tree / "linked")
        (tree / "real" / "__pycache__").mkdir()
        (tree / "real" / ".venv").mkdir()
        self.assertTrue(is_regenerable("real/__pycache__/", tree, entries))
        self.assertTrue(is_regenerable("real/.venv/", tree, entries))
        self.assertFalse(is_regenerable("linked/__pycache__/", tree, entries), "reached through a link")
        self.assertFalse(is_regenerable("linked/.venv/", tree, entries), "an addition, through a link")

    def test_a_project_folder_that_cannot_be_listed_or_a_project_file_that_cannot_be_looked_at_keeps_with_why(
        self,
    ) -> None:
        policy = cleanup_policy.configured()
        tree = self.root / "layout"
        web = tree / "web"
        (web / "node_modules").mkdir(parents=True)
        project = web / "package.json"
        project.write_text("{}\n", encoding="utf-8")
        self.assertTrue(is_regenerable("web/node_modules/", tree, policy))
        why = f"could not look in {web.as_posix()} for the project files: [Errno 13] Permission denied: "
        for name, failing, named in (("unlistable", unlistable, web), ("unstatable", stat_failing_at, project)):
            with (
                self.subTest(name),
                failing(named),
                self.assertRaisesRegex(rc.CleanupError, f"^{re.escape(why + repr(str(named)))}$"),
            ):
                rc.regenerable_under(rc.Services(), str(tree), ["web/node_modules/"], policy)
        # A folder named like a project file is no project file.
        project.unlink()
        project.mkdir()
        self.assertFalse(is_regenerable("web/node_modules/", tree, policy))


def test_a_hidden_file_is_compared_only_when_its_index_mode_and_its_worktree_entry_are_both_regular(
    tmp_path: Path,
) -> None:
    # Every hash matches its index entry, so only an entry left uncompared is reported as edited.
    (tmp_path / "plain").write_text("x", encoding="utf-8")
    (tmp_path / "folder").mkdir()
    (tmp_path / "linked").write_text("x", encoding="utf-8")
    (tmp_path / "linked-folder").mkdir()
    listing = [
        "S 100644 1111 0\tplain",
        "S 100755 2222 0\tfolder",
        "S 120000 3333 0\tlinked",
        "S 160000 4444 0\tlinked-folder",
    ]
    hashed: list[list[str]] = []

    def git_output(services: Any, path: str, *arguments: str, input_bytes: bytes = b"") -> str:
        if arguments[0] == "ls-files":
            return "\0".join(listing)
        names = [line.strip('"') for line in input_bytes.decode("utf-8").splitlines()]
        hashed.append(names)
        return "\n".join(
            {"plain": "1111", "folder": "2222", "linked": "3333", "linked-folder": "4444"}[n] for n in names
        )

    with mock.patch.object(rc, "git_output", side_effect=git_output):
        edited = rc.hidden_edits(rc.Services(), str(tmp_path))
    assert edited == ["folder", "linked", "linked-folder"]
    assert hashed == [["plain"]]


def test_a_hidden_file_after_an_absent_one_is_still_compared(tmp_path: Path) -> None:
    # A sparse checkout leaves "absent" out, holding nothing to lose; "edited" after it differs from its index entry.
    (tmp_path / "edited").write_text("x", encoding="utf-8")
    listing = ["S 100644 1111 0\tabsent", "S 100644 2222 0\tedited"]

    def git_output(services: Any, path: str, *arguments: str, input_bytes: bytes = b"") -> str:
        return "\0".join(listing) if arguments[0] == "ls-files" else "3333"

    with mock.patch.object(rc, "git_output", side_effect=git_output):
        assert rc.hidden_edits(rc.Services(), str(tmp_path)) == ["edited"]


def test_a_hidden_file_whose_stat_fails_is_refused_rather_than_read_as_absent(tmp_path: Path) -> None:
    # held_state reads the refusal as a reason to keep the worktree, as test_repo_cleanup_held_state shows.
    locked = tmp_path / "locked"
    locked.write_text("x", encoding="utf-8")

    def git_output(services: Any, path: str, *arguments: str, input_bytes: bytes = b"") -> str:
        return "S 100644 1111 0\tlocked" if arguments[0] == "ls-files" else "1111"

    with (
        mock.patch.object(rc, "git_output", side_effect=git_output),
        stat_failing_at(locked),
        pytest.raises(rc.CleanupError) as refused,
    ):
        rc.hidden_edits(rc.Services(), str(tmp_path))
    assert str(refused.value) == (
        f"cannot tell whether the marked file locked of worktree {tmp_path} is there: "
        f"[Errno 13] Permission denied: {str(locked)!r}"
    )


def test_a_git_entry_in_another_case_holds_a_checkout_only_where_its_directory_folds_case(tmp_path: Path) -> None:
    # On a folding file system .GIT is a nested repository's .git, so the directory holding it is never an orphan.
    leftover = tmp_path.resolve() / "leftover"
    inner = leftover / "inner"
    (inner / ".GIT").mkdir(parents=True)
    (inner / ".GIT" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    for folds in (True, False):
        with mock.patch.dict(path_keys._FOLDS_CASE, {str(inner): folds}):
            assert rc.holds_checkout(leftover, []) is folds


def test_a_worktree_registered_in_a_spelling_the_file_system_merges_is_never_offered(tmp_path: Path) -> None:
    # APFS opens the long s as an s, so Git may list a worktree by a spelling that comparing names keeps apart.
    area = tmp_path.resolve() / "area"
    (area / "leftover").mkdir(parents=True)
    (area / "sweep" / "app").mkdir(parents=True)
    (area / "tasks" / "sweep" / "app").mkdir(parents=True)
    long_s = "\N{LATIN SMALL LETTER LONG S}"
    registered = [str(area / f"{long_s}weep"), str(area / f"task{long_s}" / "sweep")]
    assert rc.holds_checkout(area / "tasks", registered)
    assert rc.orphan_directories(registered, [str(area)], [str(tmp_path.resolve())]) == [(area / "leftover").as_posix()]
