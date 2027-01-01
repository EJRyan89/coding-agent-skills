"""Regression tests for the one check of how a main checkout differs from a clean one of its default branch at the
commit its remote's default branch holds."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import ClassVar, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import file_presence
import git_worktrees
import hub_state
import json_writer
from git_client import GitClient, GitError, GitResult, subprocess_runner
from git_worktrees import Change
from hub_state import (
    RECORD_NAME,
    Difference,
    RecordError,
    changes,
    differences,
    escaped_name,
    read_record,
)
from test_atomic_file import BACK_OFF, hidden_for_a_moment
from test_permission_denial import makes_file_links

# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = unittest.skipUnless(makes_file_links(), "Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "LINKABLE leaves out a test that makes a symbolic link where "
    "test_permission_denial.makes_file_links finds that Windows withholds the privilege it needs",
}


class HubTestCase(unittest.TestCase):
    """A hub cloned from a bare origin, on main at origin/main with nothing changed."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="hub state "))).resolve()
        self.origin = self.root / "origin.git"
        self.git(self.root, "init", "-q", "--bare", "-b", "main", str(self.origin))
        seed = self.root / "seed"
        self.git(self.root, "clone", "-q", str(self.origin), str(seed))
        self.commit(seed, "README.md", "first")
        self.git(seed, "push", "-q", "origin", "main")
        self.hub = self.root / "the hub"
        self.git(self.root, "clone", "-q", str(self.origin), str(self.hub))
        self.seed = seed

    def git(self, directory: Path, *arguments: str) -> str:
        return subprocess.run(
            ["git", "-C", str(directory), *arguments], capture_output=True, text=True, encoding="utf-8", check=True
        ).stdout.strip()

    def commit(self, checkout: Path, name: str, message: str) -> None:
        (checkout / name).write_text(f"{message}\n", encoding="utf-8")
        self.git(checkout, "add", name)
        self.git(checkout, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", message)

    def found(self) -> list[Difference]:
        return differences(GitClient(), self.hub, "main")


# The AppleDouble header and the bytes after it, as macOS writes a sidecar beside a file on a FAT or exFAT volume.
SIDECAR_BYTES = b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        \x00\x02"


class DifferenceTests(HubTestCase):
    def test_a_clean_hub_on_main_at_origin_s_main_differs_in_nothing(self) -> None:
        self.assertEqual([], self.found())

    def test_a_tracked_change_and_an_untracked_file_are_named(self) -> None:
        (self.hub / "README.md").write_text("edited\n", encoding="utf-8")
        (self.hub / "stray file.txt").write_text("stray\n", encoding="utf-8")
        self.assertEqual(
            [Difference("changed", "it has 2 uncommitted or untracked paths: README.md, stray file.txt")],
            self.found(),
        )

    def test_past_the_named_paths_the_rest_are_counted(self) -> None:
        for name in ("a", "b", "c", "d", "e"):
            (self.hub / name).write_text(name, encoding="utf-8")
        self.assertEqual(
            [Difference("changed", "it has 5 uncommitted or untracked paths: a, b, c, and 2 more")], self.found()
        )

    def test_a_path_that_would_read_as_two_or_as_the_count_is_named_in_quotes(self) -> None:
        # Each name repo-cleanup's own lists quote: one holding a comma or a semicolon, or beginning with "and ", in
        # double quotes with JSON's escapes, so it reads as one name and never as the count of the rest.
        # So is one whose flattened form begins "and ", its leading blank dropped or, where the file system allows one
        # in a name, its tab made a space.
        tabbed = [] if sys.platform == "win32" else [("and\t2 more", '"and\\t2 more"')]
        for name, shown in (
            ("a, b.txt", '"a, b.txt"'),
            ("x; y", '"x; y"'),
            ("and 2 more", '"and 2 more"'),
            (" and 2 more", '" and 2 more"'),
            *tabbed,
        ):
            with self.subTest(name=name):
                path = self.hub / name
                path.write_text("x", encoding="utf-8")
                found = self.found()
                path.unlink()
                self.assertEqual([Difference("changed", f"it has 1 uncommitted or untracked path: {shown}")], found)
        # A name that needs no quotes is named as before, beside one that does.
        (self.hub / "plain.txt").write_text("x", encoding="utf-8")
        (self.hub / "a, b.txt").write_text("x", encoding="utf-8")
        self.assertEqual(
            [Difference("changed", 'it has 2 uncommitted or untracked paths: "a, b.txt", plain.txt')], self.found()
        )

    if sys.platform != "win32":  # Windows refuses a file name holding a double quote or a control character

        def test_a_quoted_path_shows_its_quotes_and_its_control_and_format_characters_escaped(self) -> None:
            (self.hub / 'say "hi", \x1b[2J\u202e').write_text("x", encoding="utf-8")
            self.assertEqual(
                [Difference("changed", 'it has 1 uncommitted or untracked path: "say \\"hi\\", \\u001b[2J\\u202e"')],
                self.found(),
            )

    def test_a_quoted_path_holding_a_byte_that_is_not_utf_8_shows_it_as_the_replacement_character(self) -> None:
        # GitClient decodes a path's bytes that are not UTF-8 with surrogateescape, so such a path holding a comma is
        # quoted with each such byte shown as U+FFFD, as repo-cleanup's own lists show it, and never refused.
        given = [Change("??", "a,\udce9.txt"), Change("??", "plain\udce9.txt")]
        with mock.patch.object(git_worktrees, "changes", return_value=given):
            found = self.found()
        self.assertEqual(
            [Difference("changed", 'it has 2 uncommitted or untracked paths: "a,\ufffd.txt", plain\udce9.txt')], found
        )

    if sys.platform.startswith("linux"):  # macOS and Windows refuse a file name whose bytes are not UTF-8

        def test_an_untracked_file_whose_name_is_not_utf_8_and_holds_a_comma_is_named(self) -> None:
            (self.hub / os.fsdecode(b"a,\xe9.txt")).write_text("x", encoding="utf-8")
            self.assertEqual(
                [Difference("changed", 'it has 1 uncommitted or untracked path: "a,\ufffd.txt"')], self.found()
            )

    def test_an_untracked_sidecar_macos_writes_is_no_change(self) -> None:
        (self.hub / "._README.md").write_bytes(SIDECAR_BYTES)
        self.assertEqual([], self.found())

    def test_an_untracked_ds_store_finder_wrote_is_no_change_and_any_other_stays_named(self) -> None:
        # Finder's header, written out rather than taken from ds_store, as Finder writes one into each folder it opens.
        (self.hub / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1" + b"\x00" * 16)
        self.assertEqual([], self.found())
        (self.hub / ".DS_Store").write_bytes(b"my own notes, long enough to hold a header\n")
        self.assertEqual([Difference("changed", "it has 1 uncommitted or untracked path: .DS_Store")], self.found())

    def test_each_dot_underscore_file_that_is_no_untracked_sidecar_stays_named(self) -> None:
        # Only an untracked ._<name> holding the header beside <name> is left out: one with no <name> beside it, one
        # without the header, and a tracked one, modified, are each still a change to the hub.
        cases = {
            "no file beside it": ("._x", SIDECAR_BYTES, "?? ._x"),
            "no header": ("._README.md", b"not a sidecar\n", "?? ._README.md"),
        }
        for case, (name, data, _) in cases.items():
            with self.subTest(case):
                (self.hub / name).write_bytes(data)
                self.assertEqual(
                    [Difference("changed", f"it has 1 uncommitted or untracked path: {name}")], self.found()
                )
                (self.hub / name).unlink()
        (self.hub / "._README.md").write_bytes(SIDECAR_BYTES)
        self.git(self.hub, "add", "._README.md")
        self.git(self.hub, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "sidecar")
        self.git(self.hub, "push", "-q", "origin", "main")
        (self.hub / "._README.md").write_bytes(SIDECAR_BYTES + b"changed")
        self.assertEqual([Difference("changed", "it has 1 uncommitted or untracked path: ._README.md")], self.found())

    def test_a_sidecar_whose_checkout_top_or_folder_cannot_be_read_stays_named(self) -> None:
        # Where git cannot name the checkout's top, or the sidecar's folder cannot be listed, the name is kept.
        (self.hub / "._README.md").write_bytes(SIDECAR_BYTES)
        named = [Difference("changed", "it has 1 uncommitted or untracked path: ._README.md")]

        def run(command: Sequence[str], timeout: float) -> GitResult:
            if "--show-toplevel" in command:
                return GitResult(128, "", "fatal: not a git repository")
            return subprocess_runner(command, timeout)

        with self.subTest("no top"):
            self.assertEqual(named, differences(GitClient(run), self.hub, "main"))
        with (
            self.subTest("unlistable folder"),
            mock.patch.object(file_presence, "_entries", side_effect=PermissionError),
        ):
            self.assertEqual(named, self.found())

    def test_an_ignored_file_is_no_change(self) -> None:
        self.commit(self.seed, ".gitignore", "ignored.txt")
        self.git(self.seed, "push", "-q", "origin", "main")
        self.git(self.hub, "pull", "-q", "--ff-only", "origin", "main")
        (self.hub / "ignored.txt").write_text("ignored\n", encoding="utf-8")
        self.assertEqual([], self.found())

    def test_a_hub_on_another_branch_is_named_with_it(self) -> None:
        self.git(self.hub, "switch", "-q", "-c", "feat/stray")
        self.assertEqual([Difference("branch", "it is on feat/stray, not main")], self.found())

    def test_a_detached_hub_is_named_detached(self) -> None:
        self.git(self.hub, "switch", "-q", "--detach")
        self.assertEqual([Difference("branch", "it is on a detached HEAD, not main")], self.found())

    def test_a_tag_named_like_the_hub_s_branch_never_renames_the_branch(self) -> None:
        # git symbolic-ref --short names a branch heads/<name> when a tag shares its name; the full name never does.
        self.git(self.hub, "tag", "main")
        self.assertEqual([], self.found())
        self.git(self.hub, "switch", "-q", "-c", "feat/stray")
        self.git(self.hub, "tag", "feat/stray")
        self.assertEqual([Difference("branch", "it is on feat/stray, not main")], self.found())

    def test_a_head_naming_a_ref_that_is_no_branch_is_named_by_its_full_name(self) -> None:
        self.git(self.hub, "tag", "v1")
        self.git(self.hub, "symbolic-ref", "HEAD", "refs/tags/v1")
        self.assertEqual([Difference("branch", "it is on refs/tags/v1, not main")], self.found())

    def test_a_commit_made_in_the_hub_is_counted_ahead(self) -> None:
        self.commit(self.hub, "stray.txt", "a commit made in the hub")
        self.assertEqual([Difference("ahead", "it is 1 commit ahead of origin/main")], self.found())

    def test_a_hub_origin_moved_past_is_counted_behind(self) -> None:
        self.commit(self.seed, "a.txt", "second")
        self.commit(self.seed, "b.txt", "third")
        self.git(self.seed, "push", "-q", "origin", "main")
        self.git(self.hub, "fetch", "-q", "origin")
        self.assertEqual([Difference("behind", "it is 2 commits behind origin/main")], self.found())

    def test_a_hub_that_diverged_is_counted_both_ways(self) -> None:
        self.commit(self.seed, "a.txt", "second")
        self.git(self.seed, "push", "-q", "origin", "main")
        self.git(self.hub, "fetch", "-q", "origin")
        self.commit(self.hub, "stray.txt", "a commit made in the hub")
        self.assertEqual(
            [
                Difference("ahead", "it is 1 commit ahead of origin/main"),
                Difference("behind", "it is 1 commit behind origin/main"),
            ],
            self.found(),
        )

    def shallow_hub(self) -> None:
        """The hub as a clone of origin's latest commit alone, whose history starts there."""
        for name in ("a.txt", "b.txt"):
            self.commit(self.seed, name, name)
        self.git(self.seed, "push", "-q", "origin", "main")
        self.hub = self.root / "shallow hub"
        self.git(self.root, "clone", "-q", "--depth", "1", self.origin.as_uri(), str(self.hub))
        self.assertEqual([], self.found(), "a shallow hub at origin's commit differs in nothing")

    def test_a_shallow_hub_says_it_is_ahead_or_behind_without_a_number(self) -> None:
        self.shallow_hub()
        # A branch older than the clone's one commit, merged: git counts that branch's whole history as behind.
        self.git(self.seed, "switch", "-q", "-c", "old", "main~2")
        self.commit(self.seed, "side.txt", "side")
        self.git(self.seed, "switch", "-q", "main")
        self.git(self.seed, "-c", "user.name=t", "-c", "user.email=t@example.com", "merge", "-q", "--no-edit", "old")
        self.git(self.seed, "push", "-q", "origin", "main")
        self.git(self.hub, "fetch", "-q", "origin")
        uncounted = "by a number of commits a shallow clone cannot tell; run git fetch --unshallow to count them"
        self.assertEqual([Difference("behind", f"it is behind origin/main, {uncounted}")], self.found())
        self.git(self.hub, "merge", "-q", "--ff-only", "origin/main")
        self.commit(self.hub, "stray.txt", "a commit made in the hub")
        self.assertEqual([Difference("ahead", f"it is ahead of origin/main, {uncounted}")], self.found())

    def test_a_hub_fetched_to_one_commit_is_never_called_ahead(self) -> None:
        self.shallow_hub()
        self.commit(self.seed, "c.txt", "third")
        self.git(self.seed, "push", "-q", "origin", "main")
        self.git(self.hub, "fetch", "-q", "--depth", "1", "origin")
        said = (
            "it is not at the commit of origin/main, and a shallow clone cannot tell whether it is ahead or behind; "
            "run git fetch --unshallow to compare them"
        )
        self.assertEqual([Difference("unknown", said)], self.found())
        self.git(self.hub, "fetch", "-q", "--unshallow", "origin")
        self.assertEqual([Difference("behind", "it is 1 commit behind origin/main")], self.found())

    def test_a_hub_with_no_remote_tracking_ref_says_so(self) -> None:
        self.git(self.hub, "update-ref", "-d", "refs/remotes/origin/main")
        self.assertEqual([Difference("unknown", "git holds no origin/main to compare it with")], self.found())

    def test_a_branch_or_tag_named_like_the_tracking_ref_is_not_read_for_it(self) -> None:
        self.git(self.hub, "update-ref", "-d", "refs/remotes/origin/main")
        self.git(self.hub, "tag", "origin/main")
        self.git(self.hub, "branch", "remotes/origin/main")
        self.assertEqual([Difference("unknown", "git holds no origin/main to compare it with")], self.found())

    def test_every_difference_is_reported_together(self) -> None:
        self.commit(self.hub, "stray.txt", "a commit made in the hub")
        self.git(self.hub, "switch", "-q", "-c", "feat/stray")
        (self.hub / "README.md").write_text("edited\n", encoding="utf-8")
        self.assertEqual(
            ["changed", "branch", "ahead"],
            [difference.kind for difference in self.found()],
        )

    if sys.platform != "win32":  # Windows refuses a file name holding a line break

        def test_a_path_holding_a_line_break_is_named_on_one_line(self) -> None:
            (self.hub / "two\nlines").write_text("x", encoding="utf-8")
            self.assertEqual([Difference("changed", "it has 1 uncommitted or untracked path: two lines")], self.found())

    def test_a_rename_is_named_once_by_its_new_path_beside_an_edit_and_an_untracked_file(self) -> None:
        self.commit(self.hub, "old.txt", "renamed")
        self.git(self.hub, "mv", "old.txt", "new.txt")
        (self.hub / "README.md").write_text("edited\n", encoding="utf-8")
        (self.hub / "stray.txt").write_text("stray\n", encoding="utf-8")
        self.assertEqual(
            [
                Difference("changed", "it has 3 uncommitted or untracked paths: README.md, new.txt, stray.txt"),
                Difference("ahead", "it is 1 commit ahead of origin/main"),
            ],
            self.found(),
        )

    def test_reading_the_hub_never_writes_its_index(self) -> None:
        # A file whose timestamp moved but whose content did not: a status with optional locks refreshes its index
        # entry and writes the index back under its lock, which a commit in the hub at that moment needs.
        readme = self.hub / "README.md"
        moved = readme.stat().st_mtime + 5
        os.utime(readme, (moved, moved))
        index = self.hub / ".git" / "index"
        before = (index.read_bytes(), index.stat().st_mtime_ns)
        self.assertEqual([], self.found())
        self.assertEqual(before, (index.read_bytes(), index.stat().st_mtime_ns))


class ReadingTests(unittest.TestCase):
    def test_a_checkout_git_cannot_read_raises(self) -> None:
        def run(command: Sequence[str], timeout: float) -> GitResult:
            return GitResult(128, "", "fatal: not a git repository")

        with self.assertRaises(GitError):
            differences(GitClient(run), Path("/nowhere"), "main")

    def test_counts_git_does_not_give_raise(self) -> None:
        for counts in ("x\n", "1\n", "1\t\n", "\u0661\t0\n"):
            answers = iter(["", "main\n", "c0ffee\0refs/remotes/origin/main\n", counts])

            def run(command: Sequence[str], timeout: float, answers: Iterator[str] = answers) -> GitResult:
                return GitResult(0, next(answers), "")

            with self.subTest(counts=counts), self.assertRaises(GitError):
                differences(GitClient(run), Path("/hub"), "main")


class RecordReplacedForAMomentTests(unittest.TestCase):
    """The record, which a shepherd tick replaces through atomic_file while a dry-run tick reads it, checked and read
    while Windows hides its name for a moment. Holds on every platform, by injected absences."""

    RECORD: ClassVar[dict[str, object]] = {"version": 2, "settings": {}, "files": {}}

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.record = Path(temporary.name) / RECORD_NAME

    def test_a_record_hidden_from_its_check_is_read_never_taken_for_none(self) -> None:
        json_writer.write(self.record, self.RECORD)
        for tries in (1, 5):
            with self.subTest(tries=tries):
                with hidden_for_a_moment(self.record, tries) as waits:
                    self.assertIsNotNone(read_record(self.record))
                self.assertEqual(BACK_OFF[:tries], waits)

    def test_a_record_hidden_after_its_check_is_read_after_short_waits(self) -> None:
        json_writer.write(self.record, self.RECORD)
        with hidden_for_a_moment(self.record, 2, passing=1) as waits:
            self.assertIsNotNone(read_record(self.record))
        self.assertEqual(BACK_OFF[:2], waits)

    def test_a_record_missing_throughout_is_none_once_the_back_off_is_spent(self) -> None:
        # The admitted form: before the first tick writes it, there is no record.
        with hidden_for_a_moment(self.record, None) as waits:
            self.assertIsNone(read_record(self.record))
        self.assertEqual(BACK_OFF, waits)


class ConfigurationCase(HubTestCase):
    """A hub whose configuration a tick records in its git directory."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.record = self.hub / ".git" / RECORD_NAME

    def configure(self, *arguments: str) -> None:
        self.git(self.hub, "config", "--local", *arguments)

    def tick(self, *, keep: bool = True) -> list[Difference]:
        return changes(GitClient(), self.hub, "main", keep=keep)


class ConfigurationTests(ConfigurationCase):
    """The record of the hub's configuration that the shepherd's tick keeps, and what it reports against it."""

    def test_a_first_tick_reports_nothing_and_records_the_configuration(self) -> None:
        self.configure("alias.sneak", "!true")
        self.assertEqual([], self.tick())
        self.assertTrue(self.record.is_file())
        self.assertEqual([], self.tick())

    def test_the_record_holds_its_version_each_setting_s_digest_and_each_file_s_and_nothing_else(self) -> None:
        # A pinned contract value: version 2, the record written once the hub guard's opt-in was no longer read.
        self.configure("alias.sneak", "!true")
        self.tick()
        recorded = json.loads(self.record.read_text(encoding="utf-8"))
        self.assertEqual({"version", "settings", "files"}, set(recorded))
        self.assertEqual(2, recorded["version"])
        self.assertIn("alias.sneak", recorded["settings"])

    def test_a_record_of_version_one_reads_as_none_and_the_tick_replaces_it(self) -> None:
        # Version 1 left the hub guard's opt-in out of its digests, so its settings cannot be compared with these: the
        # first tick after it reports nothing, as a first tick does, and the next compares with what it recorded.
        self.configure("example.optin", "true")
        earlier = {"version": 1, "guarded": True, "opted_in": True, "settings": {}, "files": {}}
        json_writer.write(self.record, earlier)
        self.assertIsNone(read_record(self.record))
        self.assertEqual([], self.tick())
        self.assertEqual(2, json.loads(self.record.read_text(encoding="utf-8"))["version"])
        self.configure("--unset", "example.optin")
        self.assertEqual(
            [Difference("configured", "its git configuration changed since the previous tick: example.optin removed")],
            self.tick(),
        )

    def test_a_setting_added_changed_or_removed_is_named_by_its_name_alone(self) -> None:
        self.configure("core.hooksPath", "hooks")
        self.configure("user.name", "someone")
        self.tick()
        self.configure("alias.sneak", "!secret value")
        self.configure("core.hooksPath", "elsewhere")
        self.configure("--unset", "user.name")
        self.assertEqual(
            [
                Difference(
                    "configured",
                    "its git configuration changed since the previous tick: alias.sneak added, core.hookspath "
                    "changed, user.name removed",
                )
            ],
            self.tick(),
        )
        self.assertNotIn("secret value", self.record.read_text(encoding="utf-8"), "the record keeps digests only")

    def test_a_setting_whose_name_would_read_as_two_is_named_in_quotes(self) -> None:
        # A subsection may hold ", ", so its setting's name is quoted as a changed path is.
        self.tick()
        self.configure("remote.a, b.url", "elsewhere")
        self.configure("alias.sneak", "status")
        self.assertEqual(
            [
                Difference(
                    "configured",
                    'its git configuration changed since the previous tick: alias.sneak added, "remote.a, b.url" added',
                )
            ],
            self.tick(),
        )

    def test_a_setting_keyed_by_a_url_is_named_with_the_url_s_credentials_redacted(self) -> None:
        # git config url."https://<token>@github.com/".insteadOf is a common way to give git a token.
        instead = "url.https://SECRETTOK@github.com/.insteadOf"
        shown = "url.https://<credentials>@github.com/.insteadof"
        said = "its git configuration changed since the previous tick: "
        self.tick()
        self.configure(instead, "https://github.com/")
        self.assertEqual([Difference("configured", f"{said}{shown} added")], self.tick())
        self.configure(instead, "gh:")
        self.assertEqual([Difference("configured", f"{said}{shown} changed")], self.tick())
        self.configure("--unset", instead)
        self.assertEqual([Difference("configured", f"{said}{shown} removed")], self.tick())

    def test_two_settings_that_differ_only_in_a_url_s_credentials_are_told_apart(self) -> None:
        self.configure("url.https://SECRETTOK1@github.com/.insteadOf", "https://github.com/")
        self.tick()
        self.configure("--unset", "url.https://SECRETTOK1@github.com/.insteadOf")
        self.configure("url.https://SECRETTOK2@github.com/.insteadOf", "https://github.com/")
        shown = "url.https://<credentials>@github.com/.insteadof"
        self.assertEqual(
            [
                Difference(
                    "configured",
                    f"its git configuration changed since the previous tick: {shown} removed, {shown} added",
                )
            ],
            self.tick(),
        )

    def test_a_value_added_to_a_setting_that_holds_several_changes_it(self) -> None:
        self.configure("--add", "remote.origin.fetch", "+refs/notes/*:refs/notes/*")
        self.tick()
        self.configure("--add", "remote.origin.fetch", "+refs/tags/*:refs/tags/*")
        self.assertEqual(["configured"], [difference.kind for difference in self.tick()])

    def test_past_the_named_settings_the_rest_are_counted(self) -> None:
        self.tick()
        for name in ("a", "b", "c", "d", "e"):
            self.configure(f"alias.{name}", "status")
        self.assertEqual(
            "its git configuration changed since the previous tick: alias.a added, alias.b added, alias.c added, and "
            "2 more",
            self.tick()[0].text,
        )

    def test_a_branch_s_settings_which_git_writes_for_each_worktree_branch_are_not_watched(self) -> None:
        self.tick()
        self.configure("branch.fix/v1.2.remote", "origin")
        self.configure("branch.fix/v1.2.merge", "refs/heads/fix/v1.2")
        self.assertEqual([], self.tick())
        self.configure("branch.autoSetupMerge", "always")
        self.assertEqual(
            [
                Difference(
                    "configured", "its git configuration changed since the previous tick: branch.autosetupmerge added"
                )
            ],
            self.tick(),
            "a branch setting with no branch named is the repository's own",
        )

    def test_the_hub_s_own_branch_settings_are_watched_and_a_worktree_branch_s_are_not(self) -> None:
        self.tick()
        self.configure("branch.main.pushRemote", "elsewhere")
        self.configure("branch.fix/main.remote", "origin")
        self.assertEqual(
            [
                Difference(
                    "configured", "its git configuration changed since the previous tick: branch.main.pushremote added"
                )
            ],
            self.tick(),
        )

    def append_configuration(self, text: bytes) -> None:
        with (self.hub / ".git" / "config").open("ab") as configuration:
            configuration.write(text)

    def test_a_value_that_is_not_utf_8_is_digested_as_its_bytes(self) -> None:
        self.tick()
        self.append_configuration(b"[user]\n\tname = Jos\xe9\n")
        self.assertEqual(
            [Difference("configured", "its git configuration changed since the previous tick: user.name added")],
            self.tick(),
        )
        self.assertEqual([], self.tick(), "the record was written, so the change is named once")

    def test_a_name_given_alone_rewritten_with_an_empty_value_is_changed(self) -> None:
        self.append_configuration(b"[core]\n\tfsmonitor\n")
        self.tick()
        self.configure("core.fsmonitor", "")
        self.assertEqual(
            [Difference("configured", "its git configuration changed since the previous tick: core.fsmonitor changed")],
            self.tick(),
            "git reads a name alone as true and an empty value as false",
        )

    def test_a_name_that_is_not_utf_8_is_recorded_and_named_by_its_bytes(self) -> None:
        self.tick()
        self.append_configuration(b'[remote "caf\xe9"]\n\turl = elsewhere\n[remote "caf\\\\xe9"]\n\turl = other\n')
        self.assertEqual(
            [
                Difference(
                    "configured",
                    "its git configuration changed since the previous tick: remote.caf\\\\xe9.url added, "
                    "remote.caf\\xe9.url added",
                )
            ],
            self.tick(),
            "a byte and the text spelling it are told apart",
        )
        self.assertEqual([], self.tick(), "the record was written, so the change is named once")

    def test_a_repository_git_cannot_find_raises_naming_the_folder(self) -> None:
        outside = self.root / "not a repository"
        outside.mkdir()
        with self.assertRaises(GitError) as raised:
            changes(GitClient(), outside, "main", keep=True)
        self.assertEqual(f"{outside.as_posix()} is not in a git repository", str(raised.exception))

    def test_without_keep_the_record_is_compared_and_left(self) -> None:
        self.tick()
        recorded = self.record.read_bytes()
        self.configure("alias.sneak", "!true")
        self.assertEqual(["configured"], [difference.kind for difference in self.tick(keep=False)])
        self.assertEqual(recorded, self.record.read_bytes())
        self.assertEqual(["configured"], [difference.kind for difference in self.tick()])
        self.assertEqual([], self.tick())

    def test_without_keep_and_no_record_nothing_is_written(self) -> None:
        self.assertEqual([], self.tick(keep=False))
        self.assertFalse(self.record.exists())

    def test_a_record_that_cannot_be_read_is_named_and_replaced(self) -> None:
        for content in ("not json", '{"version": 3, "settings": {}, "files": {}}', "[]"):
            with self.subTest(content=content):
                self.record.write_text(content, encoding="utf-8")
                found = self.tick()
                self.assertEqual(["record"], [difference.kind for difference in found])
                self.assertTrue(
                    found[0].text.startswith(
                        f"its record of the previous tick, {self.record.as_posix()}, could not be read: "
                    ),
                    found[0].text,
                )
                self.assertEqual([], self.tick(), "the record was replaced by this tick's")

    def test_a_record_that_cannot_be_written_is_named(self) -> None:
        self.record.mkdir()
        found = self.tick()
        self.assertEqual(["record", "record"], [difference.kind for difference in found])
        self.assertIn("could not be written: ", found[1].text)

    def test_a_record_the_writer_refuses_is_named(self) -> None:
        with mock.patch.object(hub_state, "write_record", side_effect=ValueError("refused at the write")):
            found = self.tick()
        self.assertEqual(
            [
                Difference(
                    "record",
                    f"its record of the previous tick, {self.record.as_posix()}, could not be written: refused at the "
                    "write",
                )
            ],
            found,
        )

    def test_a_record_refused_at_a_setting_keyed_by_a_url_is_named_with_its_credentials_redacted(self) -> None:
        key = "url.https://SECRETTOK@github.com/.insteadof"
        shown = "url.https://<credentials>@github.com/.insteadof"
        digest = "0" * 64
        cases = {
            f'{{"version": 2, "settings": {{"{key}": "0"}}, "files": {{}}}}': f"record.settings[{shown}]",
            f'{{"version": 2, "settings": {{"{key}": "{digest}", "{key}": "{digest}"}}, "files": {{}}}}': (
                f"the JSON repeats the key '{shown}' in one object"
            ),
        }
        for content, named in cases.items():
            with self.subTest(named=named):
                self.record.write_text(content, encoding="utf-8")
                (found,) = self.tick()
                self.assertIn(named, found.text)
                self.assertNotIn("SECRETTOK", found.text)

    def test_a_record_is_read_only_as_the_tick_writes_it(self) -> None:
        digest = "0" * 64
        cases = {
            "an unknown field": {"version": 2, "settings": {}, "files": {}, "extra": 1},
            "the guard's field of version 1": {"version": 2, "guarded": True, "settings": {}, "files": {}},
            "a digest of another length": {"version": 2, "settings": {"a": "0"}, "files": {}},
            "no settings": {"version": 2, "files": {"hooks/pre-commit": digest}},
            "no files": {"version": 2, "settings": {"a": digest}},
            "files that are no object": {"version": 2, "settings": {}, "files": []},
            "a file's digest of another length": {"version": 2, "settings": {}, "files": {"hooks/pre-commit": "0"}},
            "a version that is a boolean": {"version": True, "guarded": True, "opted_in": True, "settings": {}},
        }
        for name, value in cases.items():
            with self.subTest(name=name):
                json_writer.write(self.record, value)
                with self.assertRaises(RecordError):
                    read_record(self.record)


class FileTests(ConfigurationCase):
    """The record of the hub's hooks and info files that the shepherd's tick keeps, and what it reports against it."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.hooks = self.hub / ".git" / "hooks"
        self.hooks.mkdir(exist_ok=True)
        self.info = self.hub / ".git" / "info"
        self.info.mkdir(exist_ok=True)

    def hook(self, name: str, text: str, *, executable: bool = True) -> Path:
        path = self.hooks / name
        path.write_text(text, encoding="utf-8")
        path.chmod(0o755 if executable else 0o644)
        return path

    def files_changed(self, named: str) -> list[Difference]:
        return [Difference("hooks", f"its git hooks or info files changed since the previous tick: {named}")]

    def test_a_hook_added_changed_or_removed_is_named_once_by_its_name_alone(self) -> None:
        self.hook("pre-push", "#!/bin/sh\nexit 0\n")
        self.hook("post-merge", "#!/bin/sh\nexit 0\n")
        self.assertEqual([], self.tick())
        self.hook("pre-commit", "#!/bin/sh\necho secret hook\n")
        self.hook("pre-push", "#!/bin/sh\nexit 1\n")
        (self.hooks / "post-merge").unlink()
        self.assertEqual(
            self.files_changed("hooks/post-merge removed, hooks/pre-commit added, hooks/pre-push changed"), self.tick()
        )
        self.assertEqual([], self.tick(), "the record was written, so the change is named once")
        self.assertNotIn("secret hook", self.record.read_text(encoding="utf-8"), "the record keeps digests only")

    def test_git_s_samples_are_not_watched(self) -> None:
        self.tick()
        self.hook("pre-commit.sample", "#!/bin/sh\nexit 1\n")
        self.assertEqual([], self.tick(), "git never runs a hook by a .sample name")

    def test_each_info_file_git_reads_added_changed_or_removed_is_named(self) -> None:
        exclude, attributes = self.info / "exclude", self.info / "attributes"
        exclude.write_text("# git ls-files --others --exclude-from=.git/info/exclude\n", encoding="utf-8")
        attributes.unlink(missing_ok=True)
        self.tick()
        exclude.write_text("stray.txt\n", encoding="utf-8")
        attributes.write_text("* -diff\n", encoding="utf-8")
        self.assertEqual(self.files_changed("info/attributes added, info/exclude changed"), self.tick())
        exclude.unlink()
        self.assertEqual(self.files_changed("info/exclude removed"), self.tick())
        (self.info / "sparse-checkout").write_text("/*\n", encoding="utf-8")
        self.assertEqual([], self.tick(), "only the two info files every worktree's status reads are watched")

    def test_an_exclude_that_hides_an_untracked_hub_file_is_named_though_the_file_is_not(self) -> None:
        self.tick()
        (self.hub / "stray.txt").write_text("stray\n", encoding="utf-8")
        (self.info / "exclude").write_text("stray.txt\n", encoding="utf-8")
        self.assertEqual([], self.found())
        self.assertEqual(self.files_changed("info/exclude changed"), self.tick())

    def test_past_the_named_files_the_rest_are_counted(self) -> None:
        self.tick()
        for name in ("a", "b", "c", "d"):
            self.hook(name, name)
        self.assertEqual(self.files_changed("hooks/a added, hooks/b added, hooks/c added, and 1 more"), self.tick())

    def test_a_first_tick_names_no_file_and_records_them(self) -> None:
        self.hook("pre-commit", "#!/bin/sh\n")
        self.assertEqual([], self.tick())
        recorded = json.loads(self.record.read_text(encoding="utf-8"))
        self.assertIn("hooks/pre-commit", recorded["files"])
        self.hook("pre-commit", "#!/bin/sh\nexit 2\n")
        self.assertEqual(self.files_changed("hooks/pre-commit changed"), self.tick())

    def test_without_keep_a_changed_file_is_named_and_the_record_left(self) -> None:
        self.tick()
        recorded = self.record.read_bytes()
        self.hook("pre-commit", "#!/bin/sh\n")
        for _ in range(2):
            self.assertEqual(self.files_changed("hooks/pre-commit added"), self.tick(keep=False))
        self.assertEqual(recorded, self.record.read_bytes())

    def test_a_folder_in_the_hooks_folder_is_watched_by_its_kind(self) -> None:
        self.tick()
        (self.hooks / "pre-commit").mkdir()
        self.assertEqual(self.files_changed("hooks/pre-commit added"), self.tick())
        (self.hooks / "pre-commit").rmdir()
        self.hook("pre-commit", "")
        self.assertEqual(self.files_changed("hooks/pre-commit changed"), self.tick())

    def test_a_hook_that_cannot_be_read_raises_with_the_reason_and_writes_no_record(self) -> None:
        self.hook("pre-commit", "#!/bin/sh\n")
        with (
            mock.patch.object(Path, "read_bytes", side_effect=PermissionError(13, "Permission denied")),
            self.assertRaises(GitError) as raised,
        ):
            self.tick()
        self.assertEqual("[Errno 13] Permission denied", str(raised.exception))
        self.assertFalse(self.record.exists())

    def test_a_hooks_folder_that_cannot_be_listed_raises_with_the_reason(self) -> None:
        with (
            mock.patch.object(os, "scandir", side_effect=PermissionError(13, "Permission denied")),
            self.assertRaises(GitError) as raised,
        ):
            self.tick()
        self.assertEqual("[Errno 13] Permission denied", str(raised.exception))

    def test_a_hooks_folder_that_is_not_there_holds_no_hooks(self) -> None:
        self.hook("pre-commit", "#!/bin/sh\n")
        self.tick()
        (self.hooks / "pre-commit").unlink()
        for sample in self.hooks.iterdir():
            sample.unlink()
        self.hooks.rmdir()
        self.assertEqual(self.files_changed("hooks/pre-commit removed"), self.tick())

    @LINKABLE
    def test_a_linked_hook_is_read_through_and_a_link_to_nothing_is_no_hook(self) -> None:
        target = self.root / "hook target"
        (self.hooks / "pre-commit").symlink_to(target)
        self.assertEqual([], self.tick())
        target.write_text("#!/bin/sh\n", encoding="utf-8")
        target.chmod(0o755)
        self.assertEqual(self.files_changed("hooks/pre-commit added"), self.tick())
        target.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        self.assertEqual(self.files_changed("hooks/pre-commit changed"), self.tick())

    if sys.platform != "win32":  # Windows keeps no executable bit, and decodes no name as Linux and macOS do

        def test_a_hook_made_executable_is_changed_and_an_info_file_s_mode_is_not(self) -> None:
            self.hook("pre-commit", "#!/bin/sh\n", executable=False)
            (self.info / "exclude").write_text("", encoding="utf-8")
            self.tick()
            (self.hooks / "pre-commit").chmod(0o755)
            (self.info / "exclude").chmod(0o755)
            self.assertEqual(
                self.files_changed("hooks/pre-commit changed"),
                self.tick(),
                "git runs a hook only when it is executable, and reads an info file whatever its mode",
            )
            (self.hooks / "pre-commit").chmod(0o744)
            self.assertEqual([], self.tick(), "only whether its owner may run it counts")

        def test_a_hook_name_that_is_not_utf_8_is_escaped_as_a_setting_s_is(self) -> None:
            self.assertEqual("pre\\xe9", escaped_name(os.fsencode(os.fsdecode(b"pre\xe9"))))
            self.assertEqual("a\\\\xe9", escaped_name(os.fsencode("a\\xe9")))

    if sys.platform.startswith("linux"):  # macOS and Windows refuse a file name that is not UTF-8

        def test_a_hook_whose_name_is_not_utf_8_is_recorded_and_named_by_its_bytes(self) -> None:
            self.tick()
            for name in (b"caf\xe9", b"caf\\xe9"):
                path = Path(os.fsdecode(bytes(self.hooks) + b"/" + name))
                path.write_bytes(b"#!/bin/sh\n")
            self.assertEqual(self.files_changed("hooks/caf\\\\xe9 added, hooks/caf\\xe9 added"), self.tick())
            self.assertEqual([], self.tick(), "the record was written, so the change is named once")
