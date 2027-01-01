"""The flag store: adding, editing, resolving, and validating improvement flags."""

from __future__ import annotations

import errno
import functools
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import atomic_file
import file_lock
import file_presence
import review_flags
import skill_roots
from review_flags import (
    FlagAlreadyResolved,
    FlagError,
    add_flag,
    default_flags_path,
    edit_flag,
    empty_store,
    load_store,
    resolve_flag,
    store_lock,
)
from review_io import FileUnreadable, PersistenceError, ResourceLock
from test_atomic_file import BACK_OFF, NO_WAITS, hidden_for_a_moment, without_waits
from test_permission_denial import can_deny_access
from test_review_archive import unstatable
from test_review_io import assert_locks_folder_judged

# Leaves out a test whose permission refuses root nothing on Linux and macOS, where no mode stops root.
DENIABLE = unittest.skipUnless(can_deny_access(), "a mode refuses root nothing on Linux and macOS")

SKIP_ALLOWED = {
    "<module>": "DENIABLE leaves out, for root on Linux and macOS, a test whose permission refuses root nothing "
    "there, so that its outcome never depends on who runs it, as test_permission_denial.can_deny_access reads the "
    "user",
}


class FlagStoreReplacedForAMomentTests(unittest.TestCase):
    """The flag store, which flag-review-finding replaces through atomic_file while a review, the dashboard, or
    review-insights reads it without the store lock, checked and read while Windows hides its name for a moment. Holds
    on every platform, by injected absences."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "flags.json"

    def first_flag(self) -> dict[str, Any]:
        """The store's first flag, added without real waits for the store no flag was in yet."""
        with mock.patch.object(atomic_file, "REFUSAL_WAITS", NO_WAITS):
            return add_flag(self.path, category="Guideline", body="Consider a repository rule.")

    def test_a_store_hidden_from_its_check_is_read_never_taken_for_an_empty_one(self) -> None:
        flag = self.first_flag()
        for tries in (1, 5):
            with self.subTest(tries=tries):
                with hidden_for_a_moment(self.path, tries) as waits:
                    self.assertEqual([flag], load_store(self.path)["flags"])
                self.assertEqual(BACK_OFF[:tries], waits)

    @unittest.skipIf(sys.platform == "win32", "a symbolic link to a file needs a privilege on Windows")
    def test_each_change_of_a_linked_store_is_written_where_the_link_leads_and_the_link_kept(self) -> None:
        kept = self.path.parent / "synced" / "flags.json"
        kept.parent.mkdir()
        kept.write_text(json.dumps(empty_store()), encoding="utf-8")
        kept.chmod(0o640)
        self.path.symlink_to(kept)
        flag = add_flag(self.path, category="Guideline", body="Consider a repository rule.")["id"]
        self.assertEqual("Consider a repository rule.", load_store(kept)["flags"][0]["body"])
        edit_flag(self.path, flag, body="Edited.")
        self.assertEqual("Edited.", load_store(kept)["flags"][0]["body"])
        resolve_flag(self.path, flag, "Done.")
        self.assertEqual("resolved", load_store(kept)["flags"][0]["status"])
        self.assertEqual(0o640, stat.S_IMODE(kept.stat().st_mode))
        self.assertTrue(self.path.is_symlink())
        self.assertEqual([kept.parent / ".locks", kept], sorted(kept.parent.iterdir()))
        self.assertEqual([self.path, kept.parent], sorted(self.path.parent.iterdir()), "no lock beside the link")

    def linked_store(self) -> tuple[Path, str]:
        """The store `self.path` is a link to, in a folder of its own, holding one flag, and that flag's ID."""
        kept = self.path.parent / "synced" / "flags.json"
        kept.parent.mkdir()
        flag = add_flag(kept, category="Guideline", body="Consider a repository rule.")["id"]
        self.path.symlink_to(kept)
        return kept, flag

    def changes(self, flag: str) -> dict[str, Callable[[], object]]:
        """Each change of the store at `self.path`."""
        return {
            "add": lambda: add_flag(self.path, category="Guideline", body="New."),
            "edit": lambda: edit_flag(self.path, flag, body="Edited."),
            "resolve": lambda: resolve_flag(self.path, flag, "Done."),
        }

    @unittest.skipIf(sys.platform == "win32", "a symbolic link to a file needs a privilege on Windows")
    def test_a_store_has_one_lock_by_every_path_that_leads_to_it(self) -> None:
        kept, _ = self.linked_store()
        twice, folder = self.path.with_name("twice.json"), self.path.with_name("folder")
        twice.symlink_to(self.path)
        folder.symlink_to(kept.parent)
        expected = kept.parent.resolve() / ".locks" / "flags.lock"
        for path in (kept, self.path, twice, folder / kept.name):
            with self.subTest(path=path.relative_to(self.path.parent)):
                self.assertEqual(expected, store_lock(path).directory.resolve())

    @unittest.skipIf(sys.platform == "win32", "a symbolic link to a file needs a privilege on Windows")
    def test_a_change_through_a_link_waits_for_one_made_by_the_store_s_own_path(self) -> None:
        # Each change reads the whole store and writes it back, so two at once would lose the first one's.
        kept, flag = self.linked_store()
        before = kept.read_bytes()
        for name, change in self.changes(flag).items():
            with (
                self.subTest(change=name),
                store_lock(kept),
                mock.patch.object(review_flags, "ResourceLock", functools.partial(ResourceLock, timeout_seconds=0)),
                self.assertRaisesRegex(PersistenceError, "another change to the flag store holds it$"),
            ):
                change()
            self.assertEqual(before, kept.read_bytes())

    @unittest.skipIf(sys.platform == "win32", "a symbolic link to a file needs a privilege on Windows")
    def test_a_linked_store_s_lock_its_file_system_refuses_names_the_folder_the_link_leads_to(self) -> None:
        # As for a store linked to on a network disk with no file locks, though the link lies on a local one.
        kept, flag = self.linked_store()
        before = kept.read_bytes()
        held = kept.parent.resolve() / ".locks" / "flags.lock.held"
        for name, change in self.changes(flag).items():
            with (
                self.subTest(change=name),
                mock.patch.object(file_lock, "_lock", side_effect=OSError(errno.ENOTSUP, "No locks available")),
                self.assertRaises(PersistenceError) as raised,
            ):
                change()
            message = str(raised.exception)
            self.assertTrue(message.startswith(f"Cannot lock {held}: No locks available"), message)
            self.assertTrue(message.endswith("; keep the flag store on a local disk"), message)
            self.assertEqual(before, kept.read_bytes())

    @DENIABLE
    @unittest.skipIf(sys.platform == "win32", "a symbolic link to a file needs a privilege on Windows")
    def test_a_linked_store_needs_only_the_folder_the_link_leads_to_writable(self) -> None:
        kept, flag = self.linked_store()
        shutil.rmtree(kept.parent / ".locks")
        before = kept.read_bytes()
        self.path.parent.chmod(0o555)
        self.addCleanup(self.path.parent.chmod, 0o755)
        kept.parent.chmod(0o555)
        self.addCleanup(kept.parent.chmod, 0o755)
        for name, change in self.changes(flag).items():
            with self.subTest(change=name), self.assertRaisesRegex(PersistenceError, "Cannot prepare lock parent"):
                change()
            self.assertEqual((before, [kept]), (kept.read_bytes(), list(kept.parent.iterdir())))
        kept.parent.chmod(0o755)
        for change in self.changes(flag).values():
            change()
        self.assertEqual(["resolved", "open"], [item["status"] for item in load_store(kept)["flags"]])

    @unittest.skipIf(sys.platform == "win32", "a symbolic link to a file needs a privilege on Windows")
    def test_each_change_of_a_store_linked_to_nothing_is_refused_naming_the_link_and_the_old_flags_kept(self) -> None:
        kept = self.path.parent / "disk" / "flags.json"
        kept.parent.mkdir()
        self.path.symlink_to(kept)
        kept.write_text(json.dumps(empty_store()), encoding="utf-8")
        flag = add_flag(self.path, category="Guideline", body="Consider a repository rule.")["id"]
        away = kept.parent.rename(self.path.parent / "away")
        entries = sorted(self.path.parent.iterdir())
        for name, change in self.changes(flag).items():
            with (
                self.subTest(change=name),
                self.assertRaisesRegex(
                    file_presence.LinkToNothing,
                    "not there; bring the file back, or remove the link",
                ),
            ):
                change()
            self.assertEqual(entries, sorted(self.path.parent.iterdir()))
        self.assertEqual([], load_store(self.path)["flags"], "a reader still reads the link as the file missing")
        away.rename(kept.parent)
        self.assertEqual([flag], [item["id"] for item in load_store(self.path)["flags"]])

    @unittest.skipIf(sys.platform == "win32", "a symbolic link to a file needs a privilege on Windows")
    def test_a_first_flag_for_a_store_linked_to_nothing_is_refused_before_the_lock_makes_its_folder(self) -> None:
        self.path.symlink_to(self.path.parent / "disk" / "flags.json")
        with self.assertRaises(file_presence.LinkToNothing):
            add_flag(self.path, category="Guideline", body="New.")
        with self.assertRaises(file_presence.LinkToNothing):
            store_lock(self.path)
        self.assertEqual([self.path], list(self.path.parent.iterdir()))

    @unittest.skipIf(sys.platform == "win32", "a symbolic link to a file needs a privilege on Windows")
    def test_a_store_linked_to_a_file_that_is_no_store_is_refused_and_the_file_kept(self) -> None:
        kept = self.path.parent / "kept.txt"
        self.path.symlink_to(kept)
        for content in ("", "kept\n", '{"schema_version": 1, "repositories": {}}'):
            kept.write_text(content, encoding="utf-8")
            with self.subTest(content=content), self.assertRaises((FlagError, PersistenceError)):
                add_flag(self.path, category="Guideline", body="Consider a repository rule.")
            self.assertEqual((content, True), (kept.read_text(encoding="utf-8"), self.path.is_symlink()))

    def test_a_store_hidden_after_its_check_is_read_after_short_waits(self) -> None:
        flag = self.first_flag()
        with hidden_for_a_moment(self.path, 2, passing=1) as waits:
            self.assertEqual([flag], load_store(self.path)["flags"])
        self.assertEqual(BACK_OFF[:2], waits)

    def test_a_change_whose_store_is_hidden_before_the_lock_changes_the_flag(self) -> None:
        flag = self.first_flag()["id"]
        with hidden_for_a_moment(self.path, 2) as waits:
            self.assertEqual("Edited.", edit_flag(self.path, flag, body="Edited.")["body"])
        self.assertEqual(BACK_OFF[:2], waits)

    def test_a_store_missing_throughout_is_empty_once_the_back_off_is_spent(self) -> None:
        # The admitted form: before the first flag, there is no store, and a change of a flag names it unknown.
        with hidden_for_a_moment(self.path, None) as waits:
            self.assertEqual([], load_store(self.path)["flags"])
        self.assertEqual(BACK_OFF, waits)
        with (
            hidden_for_a_moment(self.path, None) as waits,
            self.assertRaisesRegex(FlagError, "^Unknown flag ID: RF-1$"),
        ):
            edit_flag(self.path, "RF-1", body="Edited.")
        self.assertEqual(BACK_OFF, waits)


class FlagTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        without_waits(self)  # most stores here are new, which a check of a replaced file finds missing after its waits

    def test_a_flag_store_inside_a_skills_directory_is_refused_by_every_change_writing_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            own, deployed, adapters = (Path(temporary) / name for name in ("source", "claude", "agents"))
            with (
                mock.patch.object(skill_roots, "SKILLS_ROOT", own),
                mock.patch.object(skill_roots, "deployed_skill_roots", return_value=(deployed, adapters)),
            ):
                for root in (own, deployed, adapters):
                    # A store an earlier version left there, which a change must leave as it is, lock folder and all.
                    store = root / "flag-review-finding" / "flags.json"
                    held = Path(temporary) / "held.json"
                    flag = add_flag(held, category="Guideline", body="Consider a repository rule.")["id"]
                    store.parent.mkdir(parents=True)
                    store.write_bytes(held.read_bytes())
                    changes: dict[str, Callable[[], object]] = {
                        "add": functools.partial(add_flag, store, category="Guideline", body="Another."),
                        "add through CODE_REVIEW_FLAGS": lambda: add_flag(
                            default_flags_path(), category="Guideline", body="Another."
                        ),
                        "edit": functools.partial(edit_flag, store, flag, body="Edited."),
                        "resolve": functools.partial(resolve_flag, store, flag, "Accepted"),
                    }
                    for name, change in changes.items():
                        with (
                            self.subTest(root=root.name, change=name),
                            mock.patch.dict(os.environ, {"CODE_REVIEW_FLAGS": str(store)}),
                            self.assertRaises(FlagError) as raised,
                        ):
                            change()
                        self.assertEqual(
                            f"{store} is inside the skills directory {root}; name a flag store outside every skills "
                            "directory",
                            str(raised.exception),
                        )
                        self.assertEqual(held.read_bytes(), store.read_bytes())
                        self.assertEqual(["flags.json"], sorted(item.name for item in store.parent.iterdir()))
                    held.unlink()

    def test_each_change_judges_where_a_linked_locks_folder_leads(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary).resolve() / "flags.json"
            flag = add_flag(path, category="Guideline", body="Consider a repository rule.")["id"]
            changes: dict[str, Callable[[], object]] = {
                "add": lambda: add_flag(path, category="Guideline", body="Another."),
                "edit": lambda: edit_flag(path, flag, body="Edited."),
                "resolve": lambda: resolve_flag(path, flag, "Accepted"),
            }

            def refusal(change: Callable[[], object]) -> str:
                try:
                    change()
                except PersistenceError as error:
                    return str(error)
                return ""

            for name, change in changes.items():
                with self.subTest(change=name):
                    assert_locks_folder_judged(self, path.parent, functools.partial(refusal, change))

    def test_a_flag_store_lock_the_file_system_refuses_names_the_flag_store(self) -> None:
        # Pinned against a literal: each change the store takes its lock for names the store to keep on a local disk.
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "flags.json"
            flag = add_flag(path, category="Guideline", body="Consider a repository rule.")["id"]
            before = path.read_bytes()
            changes: dict[str, Callable[[], object]] = {
                "add": lambda: add_flag(path, category="Guideline", body="Another."),
                "edit": lambda: edit_flag(path, flag, body="Edited."),
                "resolve": lambda: resolve_flag(path, flag, "Accepted"),
            }
            for name, change in changes.items():
                with (
                    self.subTest(name),
                    mock.patch.object(file_lock, "_lock", side_effect=OSError(errno.ENOTSUP, "No locks available")),
                    self.assertRaises(PersistenceError) as raised,
                ):
                    change()
                self.assertEqual(
                    f"Cannot lock {Path(temporary) / '.locks' / 'flags.lock.held'}: No locks available; a review lock "
                    "needs a folder on a file system that supports file locks, which some network and synced folders "
                    "do not; keep the flag store on a local disk",
                    str(raised.exception),
                )
                self.assertEqual(before, path.read_bytes())

    def test_a_first_flag_whose_lock_is_refused_leaves_the_store_s_folder_as_it_was(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "flags.json"
            with (
                mock.patch.object(file_lock, "DELETES_AT_RELEASE", True),
                mock.patch.object(file_lock, "_lock", side_effect=OSError(errno.ENOTSUP, "No locks available")),
                self.assertRaisesRegex(PersistenceError, "^Cannot lock "),
            ):
                add_flag(path, category="Guideline", body="Consider a repository rule.")
            self.assertEqual([], list(Path(temporary).iterdir()))

    def test_a_flag_names_its_review_by_record_hash_only_beside_a_finding(self) -> None:
        finding: dict[str, Any] = {
            "repository": "example/one",
            "pull_number": 12,
            "review_version": 2,
            "finding_id": "F001",
        }
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "flags.json"
            created = add_flag(path, category="false-positive", body="Wrong.", review_sha256="c" * 64, **finding)
            self.assertEqual("c" * 64, created["review_sha256"])
            self.assertEqual(created, load_store(path)["flags"][0])
            self.assertIsNone(add_flag(path, category="false-positive", body="Wrong.", **finding)["review_sha256"])
            before = path.read_bytes()
            refusals: tuple[tuple[dict[str, Any], str], ...] = (
                ({"review_sha256": "C" * 64, **finding}, "flag.review_sha256 must be a lowercase hexadecimal digest"),
                ({"review_sha256": "c" * 63, **finding}, "flag.review_sha256 must be a lowercase hexadecimal digest"),
                (
                    {"review_sha256": "c" * 64, "repository": "example/one", "pull_number": 12},
                    "^Only a flag that names a finding names its review's record hash$",
                ),
            )
            for arguments, message in refusals:
                with self.subTest(message=message, arguments=arguments), self.assertRaisesRegex(FlagError, message):
                    add_flag(path, category="false-positive", body="Wrong.", **arguments)
            self.assertEqual(before, path.read_bytes())

    def test_add_and_resolve_flag(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "flags.json"
            created = add_flag(
                path,
                category="Guideline",
                body="Consider a repository rule.",
                repository="example/one",
                pull_number=12,
                review_version=2,
                finding_id="F001",
            )
            self.assertEqual("RF-000001", created["id"])
            self.assertEqual(2, created["review_version"])
            resolved = resolve_flag(path, created["id"], "Accepted")
            self.assertEqual("resolved", resolved["status"])
            self.assertEqual(2, load_store(path)["next_id"])
            self.assertEqual(3, json.loads(path.read_text(encoding="utf-8"))["schema_version"])
            before = path.read_bytes()
            with self.assertRaises(FlagAlreadyResolved) as caught:
                resolve_flag(path, created["id"], "Again")
            self.assertIsInstance(caught.exception, FlagError)
            self.assertEqual(created["id"], caught.exception.flag_id)
            self.assertEqual(f"Flag is already resolved: {created['id']}", str(caught.exception))
            self.assertEqual(before, path.read_bytes())

    def test_resolution_validation_and_unknown_ids_are_not_already_resolved(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "flags.json"
            created = add_flag(path, category="guideline", body="Body")
            resolve_flag(path, created["id"], "First")
            before = path.read_bytes()
            for flag_id, resolution, message in (
                (created["id"], " \t", "Resolution is required"),
                ("RF-000009", "Done", "Unknown flag ID: RF-000009"),
            ):
                with self.subTest(flag_id=flag_id), self.assertRaises(FlagError) as caught:
                    resolve_flag(path, flag_id, resolution)
                self.assertIs(FlagError, type(caught.exception))
                self.assertEqual(message, str(caught.exception))
                self.assertEqual(before, path.read_bytes())

    def test_edit_changes_only_the_category_and_body_of_an_open_flag(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "flags.json"
            created = add_flag(
                path,
                category="Guideline",
                body="First rationale.",
                repository="example/one",
                pull_number=12,
                review_version=2,
                finding_id="F001",
            )
            edited = edit_flag(path, created["id"], category="noise", body="Corrected rationale.")
            expected = {**created, "category": "noise", "body": "Corrected rationale."}
            self.assertEqual(expected, edited)
            self.assertEqual([expected], load_store(path)["flags"])
            self.assertEqual(2, load_store(path)["next_id"])
            body_only = edit_flag(path, created["id"], body="Body alone.")
            self.assertEqual({**expected, "body": "Body alone."}, body_only)
            category_only = edit_flag(path, created["id"], category="missed")
            self.assertEqual({**expected, "body": "Body alone.", "category": "missed"}, category_only)

    def test_edit_refusals_name_their_reason_and_leave_the_store_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "flags.json"
            open_flag = add_flag(path, category="guideline", body="Open.")
            resolved = add_flag(path, category="guideline", body="Resolved.")
            resolve_flag(path, resolved["id"], "Done")
            before = path.read_bytes()
            refusals: tuple[tuple[str, dict[str, str], str], ...] = (
                (resolved["id"], {"body": "New."}, f"Flag {resolved['id']} is resolved; only an open flag is edited"),
                ("RF-000009", {"body": "New."}, "Unknown flag ID: RF-000009"),
                (open_flag["id"], {"category": " \t"}, "Flag category must not be blank"),
                (open_flag["id"], {"category": ""}, "Flag category must not be blank"),
                (open_flag["id"], {"body": "\n"}, "Flag body must not be blank"),
                (open_flag["id"], {}, "Name a new category, a new body, or both"),
            )
            for flag_id, changes, message in refusals:
                with self.subTest(flag_id=flag_id, changes=changes), self.assertRaises(FlagError) as caught:
                    edit_flag(path, flag_id, **changes)
                self.assertIs(FlagError, type(caught.exception))
                self.assertEqual(message, str(caught.exception))
                self.assertEqual(before, path.read_bytes())

    def test_a_store_it_cannot_stat_is_refused_naming_it_never_started_over(self) -> None:
        # Read as no store, add would write a one-flag store over every flag under the lock and give RF-000001 again,
        # and edit and resolve would call a flag that is there unknown.
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "flags.json"
            created = add_flag(path, category="Guideline", body="Consider a repository rule.")
            before = path.read_bytes()
            calls: dict[str, Callable[[], object]] = {
                "load": lambda: load_store(path),
                "add": lambda: add_flag(path, category="Guideline", body="Another rule."),
                "edit": lambda: edit_flag(path, created["id"], body="Edited."),
                "resolve": lambda: resolve_flag(path, created["id"], "Accepted"),
            }
            for name, call in calls.items():
                with self.subTest(name), unstatable(path), self.assertRaises(FileUnreadable) as caught:
                    call()
                reason = f"[Errno 13] Permission denied: {str(path)!r}"
                self.assertEqual(f"Cannot read valid JSON from {path}: {reason}", str(caught.exception))
                self.assertEqual(before, path.read_bytes())

    def test_a_store_it_cannot_read_is_refused_before_the_lock_makes_its_folder(self) -> None:
        # Refused only once the lock was taken, a change would leave the store's .locks folder behind.
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary) / "code-review"
            folder.mkdir()
            path = folder / "flags.json"
            path.write_text("{not json", encoding="utf-8")
            calls: dict[str, Callable[[], object]] = {
                "add": lambda: add_flag(path, category="Guideline", body="Another rule."),
                "edit": lambda: edit_flag(path, "RF-000001", body="Edited."),
                "resolve": lambda: resolve_flag(path, "RF-000001", "Accepted"),
            }
            for name, call in calls.items():
                with self.subTest(name), self.assertRaises(PersistenceError) as caught:
                    call()
                self.assertIn(str(path), str(caught.exception))
                self.assertEqual(["flags.json"], sorted(entry.name for entry in folder.iterdir()))

    def test_a_read_only_store_is_refused_before_the_lock_makes_its_folder(self) -> None:
        # The replace refuses a read-only store too, but only once the lock was taken, which leaves its .locks folder.
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary) / "code-review"
            path = folder / "flags.json"
            add_flag(path, category="Guideline", body="A rule.")
            shutil.rmtree(folder / ".locks")
            before = path.read_bytes()
            path.chmod(stat.S_IREAD)
            calls: dict[str, Callable[[], object]] = {
                "add": lambda: add_flag(path, category="Guideline", body="Another rule."),
                "edit": lambda: edit_flag(path, "RF-000001", body="Edited."),
                "resolve": lambda: resolve_flag(path, "RF-000001", "Accepted"),
            }
            try:
                for name, call in calls.items():
                    with self.subTest(name), self.assertRaises(FlagError) as caught:
                        call()
                    self.assertEqual(
                        f"The flag store {path} is read-only; make it writable to change it", str(caught.exception)
                    )
                    self.assertEqual(["flags.json"], sorted(entry.name for entry in folder.iterdir()))
                    self.assertEqual(before, path.read_bytes())
            finally:
                path.chmod(stat.S_IREAD | stat.S_IWRITE)

    def test_edit_of_a_value_of_the_wrong_kind_fails_before_the_store_is_read(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "flags.json"
            with self.assertRaises(FlagError):
                edit_flag(path, "RF-000001", category=7)  # type: ignore[arg-type]  # a caller outside the CLI
            self.assertFalse(path.exists())

    def test_a_finding_is_named_with_its_review_version(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "flags.json"
            invalid_options: tuple[dict[str, Any], ...] = (
                {"repository": "example/one", "pull_number": 12, "finding_id": "F001"},
                {"repository": "example/one", "review_version": 1, "finding_id": "F001"},
                {"repository": "example/one", "pull_number": 12, "review_version": 0, "finding_id": "F001"},
                {"repository": "example/one", "review_version": 1},
                {"repository": "example/one", "pull_number": 12, "review_version": True},
            )
            for options in invalid_options:
                with self.subTest(options=options), self.assertRaises(FlagError):
                    add_flag(path, category="Guideline", body="Body.", **options)
            self.assertFalse(path.exists())
            unbound = add_flag(path, category="Guideline", body="Body.", repository="example/one", pull_number=12)
            self.assertIsNone(unbound["review_version"])

    def test_version_one_stores_are_upgraded_without_review_versions(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "flags.json"
            legacy = {
                "id": "RF-000001",
                "status": "open",
                "created_at": "2026-01-16T00:00:00+00:00",
                "resolved_at": None,
                "repository": "example/one",
                "pull_number": 12,
                "finding_id": "F001",
                "category": "Guideline",
                "body": "Body.",
                "resolution": None,
            }
            path.write_text(json.dumps({"schema_version": 1, "next_id": 2, "flags": [legacy]}), encoding="utf-8")
            self.assertEqual({**legacy, "review_version": None, "review_sha256": None}, load_store(path)["flags"][0])
            add_flag(path, category="Guideline", body="Second.")
            written = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(3, written["schema_version"])
            self.assertEqual([None, None], [flag["review_version"] for flag in written["flags"]])
            path.write_text(json.dumps({"schema_version": 4, "next_id": 1, "flags": []}), encoding="utf-8")
            with self.assertRaisesRegex(FlagError, "schema version is unsupported"):
                load_store(path)
