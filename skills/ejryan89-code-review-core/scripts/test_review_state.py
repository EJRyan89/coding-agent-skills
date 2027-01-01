"""ejryan89-code-review-core's watermark state and its locks."""

from __future__ import annotations

import contextlib
import copy
import errno
import functools
import io
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import threading
import time
import unittest
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import ctypes_bindings
import file_lock
import file_presence
import process_identity
import refusing_rename
import review_archive
import review_config
import review_flags
import review_hosts
import review_io
import review_state
from process_identity import ProcessStatus
from review_io import (
    FileUnreadable,
    PersistenceError,
    PersistenceFieldError,
    ResourceLock,
    atomic_write_json,
    read_json,
)
from review_state import (
    StateError,
    StateFieldError,
    changeable_state,
    empty_state,
    load_state,
    update_state,
    validate_state,
)
from test_atomic_file import BACK_OFF, hidden_for_a_moment
from test_file_lock import make_socket, writers_opened
from test_permission_denial import can_deny_access
from test_review_archive import unstatable
from test_review_io import assert_locks_folder_judged, made_once_found_missing

# Leaves out a test whose permission refuses root nothing on Linux and macOS, where no mode stops root.
DENIABLE = unittest.skipUnless(can_deny_access(), "a mode refuses root nothing on Linux and macOS")

SKIP_ALLOWED = {
    "<module>": "DENIABLE leaves out, for root on Linux and macOS, a test whose permission refuses root nothing "
    "there, so that its outcome never depends on who runs it, as test_permission_denial.can_deny_access reads the "
    "user",
}

# What the locks these tests take name as the folder to keep on a local disk; each caller names its own.
PLACE = "the locked folder"


def kept_out(paths: Iterable[Path]) -> list[Path]:
    """`paths` less what a lock keeps where a release deletes nothing (`file_lock.DELETES_AT_RELEASE`), as on Windows:
    an empty regular lock file, a `.held` file or the guard's `.prune.lock`, and a `.locks` folder holding nothing
    else. Anything with content stays."""
    if file_lock.DELETES_AT_RELEASE:
        return list(paths)

    def kept(path: Path) -> bool:
        mode = os.lstat(path).st_mode
        if (path.name.endswith(".held") or path.name == ".prune.lock") and stat.S_ISREG(mode):
            return os.lstat(path).st_size == 0
        return path.name == ".locks" and stat.S_ISDIR(mode) and all(map(kept, path.iterdir()))

    return [path for path in paths if not kept(path)]


@contextlib.contextmanager
@DENIABLE
def undeletable(path: Path) -> Iterator[None]:
    """Keep the file `path` from being deleted for the block: on Windows by holding it open, which denies its deletion,
    and elsewhere, where an open file holds nothing, by a mode on its folder that denies removing what it holds."""
    if sys.platform == "win32":
        with path.open("rb"):
            yield
        return
    path.parent.chmod(0o555)
    try:
        yield
    finally:
        path.parent.chmod(0o755)


def reporting(status: ProcessStatus) -> Callable[[int], ProcessStatus]:
    """A process probe that reports the status for every process."""
    return lambda _pid: status


class StateReplacedForAMomentTests(unittest.TestCase):
    """The batch state, which a concurrent batch run replaces through atomic_file, checked and read before any lock
    while Windows hides its name for a moment. Holds on every platform, by injected absences."""

    REPOSITORIES: ClassVar[dict[str, Any]] = {"example/one": {"merged_since": "2026-01-01T00:00:00Z"}}

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "state.json"

    def test_a_state_hidden_from_its_check_is_read_never_taken_for_a_first_run(self) -> None:
        atomic_write_json(self.path, {"schema_version": 1, "repositories": self.REPOSITORIES})
        for tries in (1, 5):
            with self.subTest(tries=tries):
                with hidden_for_a_moment(self.path, tries) as waits:
                    self.assertEqual(self.REPOSITORIES, load_state(self.path)["repositories"])
                self.assertEqual(BACK_OFF[:tries], waits)

    def test_a_state_s_check_and_update_judge_where_a_linked_locks_folder_leads(self) -> None:
        # The check, which a batch asks before its work, takes no lock: it only probes the folder one would go in.
        def refusal(step: Callable[[], object]) -> str:
            try:
                step()
                update_state(self.path, lambda state: state)
            except PersistenceError as error:
                return str(error)
            return ""

        self.path = self.path.resolve()
        atomic_write_json(self.path, empty_state())
        for name, step in (("check", lambda: changeable_state(self.path)), ("update", lambda: None)):
            with self.subTest(name):
                assert_locks_folder_judged(self, self.path.parent, functools.partial(refusal, step))

    @unittest.skipIf(sys.platform == "win32", "a symbolic link to a file needs a privilege on Windows")
    def test_an_update_of_a_linked_state_is_written_where_the_link_leads_and_the_link_kept(self) -> None:
        kept = self.path.parent / "synced" / "state.json"
        kept.parent.mkdir()
        atomic_write_json(kept, {"schema_version": 1, "repositories": {}}, mode=0o640)
        self.path.symlink_to(kept)
        update_state(self.path, lambda state: {**state, "repositories": self.REPOSITORIES})
        self.assertEqual(self.REPOSITORIES, load_state(kept)["repositories"])
        self.assertEqual(0o640, stat.S_IMODE(kept.stat().st_mode))
        self.assertTrue(self.path.is_symlink())
        self.assertEqual([kept.parent / ".locks", kept], sorted(kept.parent.iterdir()))
        self.assertEqual([self.path, kept.parent], sorted(self.path.parent.iterdir()), "no lock beside the link")

    @unittest.skipIf(sys.platform == "win32", "a symbolic link to a file needs a privilege on Windows")
    def test_an_update_through_a_link_waits_for_one_made_by_the_state_s_own_path(self) -> None:
        # Each update reads the whole state and writes it back, so two at once would lose the first one's watermark.
        kept = self.path.parent / "synced" / "state.json"
        kept.parent.mkdir()
        self.path.symlink_to(kept)
        refused: list[str] = []

        def update(state: dict[str, Any]) -> dict[str, Any]:
            with (
                mock.patch.object(review_state, "ResourceLock", functools.partial(ResourceLock, timeout_seconds=0)),
                self.assertRaises(PersistenceError) as raised,
            ):
                update_state(self.path, lambda current: current)
            refused.append(str(raised.exception))
            return {**state, "repositories": self.REPOSITORIES}

        atomic_write_json(kept, empty_state())
        update_state(kept, update)
        self.assertEqual(1, len(refused))
        self.assertTrue(refused[0].endswith(": another change to the review state holds it"), refused[0])
        self.assertEqual(self.REPOSITORIES, load_state(kept)["repositories"])

    @unittest.skipIf(sys.platform == "win32", "a symbolic link to a file needs a privilege on Windows")
    def test_an_update_of_a_state_linked_to_nothing_is_refused_naming_the_link_and_makes_nothing(self) -> None:
        self.path.symlink_to(self.path.parent / "away" / "state.json")
        with self.assertRaisesRegex(file_presence.LinkToNothing, "not there; bring the file back, or remove the link"):
            update_state(self.path, lambda state: {**state, "repositories": self.REPOSITORIES})
        self.assertEqual([self.path], list(self.path.parent.iterdir()))
        self.assertTrue(self.path.is_symlink())

    @unittest.skipIf(sys.platform == "win32", "a symbolic link to a file needs a privilege on Windows")
    def test_a_state_linked_to_a_file_that_is_no_state_is_refused_and_the_file_kept(self) -> None:
        kept = self.path.parent / "kept.txt"
        self.path.symlink_to(kept)
        for content in ("", "kept\n", '{"schema_version": 3, "flags": []}'):
            kept.write_text(content, encoding="utf-8")
            with self.subTest(content=content), self.assertRaises((StateError, PersistenceError)):
                update_state(self.path, lambda state: {**state, "repositories": self.REPOSITORIES})
            self.assertEqual((content, True), (kept.read_text(encoding="utf-8"), self.path.is_symlink()))

    def test_a_state_hidden_after_its_check_is_read_after_short_waits(self) -> None:
        atomic_write_json(self.path, {"schema_version": 1, "repositories": self.REPOSITORIES})
        with hidden_for_a_moment(self.path, 2, passing=1) as waits:
            self.assertEqual(self.REPOSITORIES, load_state(self.path)["repositories"])
        self.assertEqual(BACK_OFF[:2], waits)

    def test_an_update_whose_state_is_hidden_before_the_lock_changes_the_state_as_it_was(self) -> None:
        atomic_write_json(self.path, {"schema_version": 1, "repositories": self.REPOSITORIES})
        with hidden_for_a_moment(self.path, 2):
            updated = update_state(self.path, lambda state: state)
        self.assertEqual(self.REPOSITORIES, updated["repositories"])

    def test_a_state_missing_throughout_is_a_first_run_s_once_the_back_off_is_spent(self) -> None:
        # The admitted form: before the first batch run writes it, the state is empty.
        with hidden_for_a_moment(self.path, None) as waits:
            self.assertEqual(empty_state(), load_state(self.path))
        self.assertEqual(BACK_OFF, waits)


class StateAndLockTests(unittest.TestCase):
    def test_a_state_lock_the_file_system_refuses_names_the_review_state(self) -> None:
        # Pinned against a literal: the step names the state, the folder this lock guards, to keep on a local disk.
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "state.json"
            with (
                mock.patch.object(file_lock, "_lock", side_effect=OSError(errno.ENOTSUP, "No locks available")),
                self.assertRaises(PersistenceError) as raised,
            ):
                update_state(path, lambda state: state)
            self.assertEqual(
                f"Cannot lock {Path(temporary) / '.locks' / 'state.lock.held'}: No locks available; a review lock "
                "needs a folder on a file system that supports file locks, which some network and synced folders do "
                "not; keep the review state on a local disk",
                str(raised.exception),
            )
            self.assertFalse(path.exists())

    def test_state_update_writes_the_validated_replacement(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "state.json"
            initial = empty_state()

            def advance(state: dict[str, Any]) -> dict[str, Any]:
                replacement = copy.deepcopy(state)
                replacement["repositories"]["example/one"] = {
                    "merged_since": "2026-01-01T00:00:00Z",
                    "updated_at": "2026-01-02T00:00:00Z",
                }
                return replacement

            self.assertEqual(initial, load_state(path))
            updated = update_state(path, advance)
            self.assertEqual(updated, load_state(path))
            self.assertNotEqual(initial, updated)
            with self.assertRaisesRegex(
                StateFieldError, '^state must be an object of known fields, found unknown field "extra"$'
            ):
                update_state(path, lambda state: {**state, "extra": True})
            self.assertEqual(updated, load_state(path), "a refused replacement leaves the state as it was")

    def test_a_state_file_it_cannot_stat_is_refused_naming_it_never_read_as_a_first_run(self) -> None:
        # Read as no state, a batch run would take the first-run path and the update would write every repository's
        # merged_since over.
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "state.json"
            atomic_write_json(
                path, {"schema_version": 1, "repositories": {"example/one": {"merged_since": "2026-01-01"}}}
            )
            before = path.read_bytes()
            calls: dict[str, Callable[[], object]] = {
                "load": lambda: load_state(path),
                "update": lambda: update_state(path, lambda state: {**state, "repositories": {}}),
            }
            for name, call in calls.items():
                with self.subTest(name), unstatable(path), self.assertRaises(FileUnreadable) as caught:
                    call()
                reason = f"[Errno 13] Permission denied: {str(path)!r}"
                self.assertEqual(f"Cannot read valid JSON from {path}: {reason}", str(caught.exception))
                self.assertEqual(before, path.read_bytes())

    def test_a_state_it_cannot_change_is_refused_before_the_lock_makes_its_folder(self) -> None:
        # The replace refuses either too, but only once the lock was taken, which leaves its .locks folder behind.
        def touch(state: dict[str, Any]) -> dict[str, Any]:
            return state

        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary) / "code-review"
            folder.mkdir()
            path = folder / "state.json"
            path.write_text(json.dumps(empty_state()), encoding="utf-8")
            path.chmod(stat.S_IREAD)
            try:
                with self.assertRaises(StateError) as caught:
                    update_state(path, touch)
            finally:
                path.chmod(stat.S_IREAD | stat.S_IWRITE)
            self.assertEqual(
                f"The review state {path} is read-only; make it writable to record the batch", str(caught.exception)
            )
            self.assertEqual(["state.json"], sorted(entry.name for entry in folder.iterdir()))
            path.unlink()
            path.mkdir()
            with self.assertRaises(FileUnreadable):
                update_state(path, touch)
            self.assertEqual(["state.json"], sorted(entry.name for entry in folder.iterdir()))

    def test_a_state_whose_folder_or_lock_takes_no_new_file_is_refused_before_the_lock_makes_its_folder(self) -> None:
        def touch(state: dict[str, Any]) -> dict[str, Any]:
            return state

        with tempfile.TemporaryDirectory() as temporary:
            # A file in a folder's place refuses a new file on every platform, as a folder's mode does on POSIX.
            blocker = Path(temporary) / "coding-agent"
            blocker.write_bytes(b"not a folder")
            folder = Path(temporary) / "code-review"
            folder.mkdir()
            (folder / ".locks").write_bytes(b"not a folder")
            for path in (blocker / "code-review" / "state.json", folder / "state.json"):
                for ask in (changeable_state, lambda state: update_state(state, touch)):
                    with self.subTest(path=path, ask=ask), self.assertRaises((StateError, FileUnreadable)) as caught:
                        ask(path)
                    self.assertIn(str(path), str(caught.exception))
            self.assertEqual(["code-review", "coding-agent"], sorted(item.name for item in Path(temporary).iterdir()))
            self.assertEqual([".locks"], [item.name for item in folder.iterdir()])

    @DENIABLE
    @unittest.skipIf(sys.platform == "win32", "Windows gives a folder no permission that refuses a new file in it")
    def test_a_state_in_a_folder_that_takes_no_new_file_is_refused_with_its_remedy(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary) / "code-review"
            folder.mkdir()
            path = folder / "state.json"
            path.write_text(json.dumps(empty_state()), encoding="utf-8")
            folder.chmod(stat.S_IRUSR | stat.S_IXUSR)
            try:
                with self.assertRaises(StateError) as caught:
                    changeable_state(path)
            finally:
                folder.chmod(stat.S_IRWXU)
            self.assertTrue(str(caught.exception).startswith(f"The review state {path} cannot be written: "))
            self.assertIn("its folder takes no new file", str(caught.exception))
            self.assertTrue(str(caught.exception).endswith("; make its folder writable to record the batch"))
            self.assertEqual(["state.json"], [item.name for item in folder.iterdir()])

    def test_a_state_whose_lock_has_something_else_in_its_place_is_refused_with_the_step_to_move_it(self) -> None:
        for name, stand in (("folder", Path.touch), ("file", lambda path: path.mkdir(parents=True))):
            with self.subTest(lock=name), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "state.json"
                path.write_text(json.dumps(empty_state()), encoding="utf-8")
                locks = Path(temporary) / ".locks"
                stand(locks if name == "folder" else locks / "state.lock.held")
                with self.assertRaises(StateError) as caught:
                    changeable_state(path)
                message = str(caught.exception)
                self.assertTrue(message.startswith(f"The review state {path} cannot be written: "), message)
                self.assertTrue(message.endswith("; move what stands in the way to record the batch"), message)

    def test_a_watermark_must_begin_with_a_calendar_date(self) -> None:
        def state(value: str) -> dict[str, Any]:
            return {"schema_version": 1, "repositories": {"example/one": {"merged_since": value}}}

        for value in ("2026-03-10", "2026-03-10T00:00:00Z"):
            with self.subTest(value=value):
                self.assertEqual(state(value), validate_state(state(value)))
        # A week date and the basic form parse as ISO 8601 dates in Python, but the watermark is YYYY-MM-DD.
        for value in (
            "not-a-date",
            "",
            "2026-3-10",
            "2026-02-30",
            "2026-W10-1",
            "20260310",
            "\uff12\uff10\uff12\uff16-03-10",
        ):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(
                    StateError, r"State example/one\.merged_since must begin with a YYYY-MM-DD date"
                ),
            ):
                validate_state(state(value))

    def test_contended_lock_fails_without_removing_owner(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "resource.lock"
            with ResourceLock(path, place=PLACE):
                with (
                    self.assertRaisesRegex(PersistenceError, "Timed out"),
                    ResourceLock(path, place=PLACE, timeout_seconds=0.01),
                ):
                    pass
                self.assertTrue(path.exists())

    BACKDATED_SECONDS = 61  # past the lock's grace period

    def _backdate(self, path: Path) -> None:
        """Move `path`'s modification time back BACKDATED_SECONDS and half a second more, and hold the lock's wall
        clock still at the moment it was moved back from for the rest of the test, so the age the lock reads is that
        exactly, however long the test takes. The lock's waits keep the real clock."""
        now = time.time_ns()
        old = now - (self.BACKDATED_SECONDS * 2 + 1) * 500_000_000
        os.utime(path, ns=(old, old))
        frozen = SimpleNamespace(time=lambda: now / 1e9, monotonic=time.monotonic, sleep=time.sleep)
        self.enterContext(mock.patch.object(review_io, "time", frozen))

    def _assert_reclaimed_after(self, warning: str, path: Path, reason: str) -> None:
        """`warning` is the one warning reclaiming the lock at `path` for `reason`, whose `{age}` is the age it
        reports, BACKDATED_SECONDS: the whole seconds of the age `_backdate` gave it, on the clock it held still."""
        stated = re.escape(reason).replace(re.escape("{age}"), str(self.BACKDATED_SECONDS))
        self.assertRegex(warning, rf"\AWARNING: Reclaimed the stale lock {re.escape(str(path))}: {stated}\.\n\Z")

    def _old_lock(self, path: Path, owner: dict[str, Any]) -> None:
        path.mkdir()
        atomic_write_json(path / "owner.json", {"token": "a" * 32, "created_unix": time.time() - 7200, **owner})

    def test_lock_records_its_holder_start_time(self) -> None:
        probed: list[int] = []

        def probe(pid: int) -> ProcessStatus:
            probed.append(pid)
            return ProcessStatus(True, 1234)

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "resource.lock"
            with ResourceLock(path, place=PLACE, probe=probe):
                owner = read_json(path / "owner.json")
            self.assertEqual(os.getpid(), owner["pid"])
            self.assertEqual(1234, owner["start_time"])
            self.assertEqual([os.getpid()], probed)

    def test_old_lock_of_live_owner_is_not_reclaimed(self) -> None:
        cases: dict[str, tuple[dict[str, Any], ProcessStatus]] = {
            "same process": ({"pid": 4242, "start_time": 1234}, ProcessStatus(True, 1234)),
            "no recorded start time": ({"pid": 4242}, ProcessStatus(True, 1234)),
            "recorded start time not an integer": ({"pid": 4242, "start_time": True}, ProcessStatus(True, 1)),
            "recorded start time a string": ({"pid": 4242, "start_time": "1234"}, ProcessStatus(True, 1)),
            "recorded start time a float": ({"pid": 4242, "start_time": 1234.0}, ProcessStatus(True, 1)),
            "start time unreadable": ({"pid": 4242, "start_time": 1234}, ProcessStatus(True, None)),
            "pid not positive": ({"pid": 0, "start_time": 1234}, ProcessStatus(False, None)),
            "pid a string": ({"pid": "4242", "start_time": 1234}, ProcessStatus(False, None)),
            "pid a boolean": ({"pid": True, "start_time": 1234}, ProcessStatus(False, None)),
            "pid a float": ({"pid": 4242.0, "start_time": 1234}, ProcessStatus(False, None)),
            "pid an object": ({"pid": {}, "start_time": 1234}, ProcessStatus(False, None)),
            # Past the platform's range: never truncated to another process's PID and judged by its state.
            "pid past the platform's range": (
                {"pid": process_identity.PID_MAXIMUM + 1, "start_time": 1234},
                ProcessStatus(False, None),
            ),
        }
        for name, (owner, status) in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "resource.lock"
                self._old_lock(path, owner)
                with (
                    self.assertRaisesRegex(PersistenceError, "Timed out"),
                    ResourceLock(path, place=PLACE, timeout_seconds=0.01, probe=reporting(status)),
                ):
                    pass
                self.assertEqual(owner["pid"], read_json(path / "owner.json")["pid"])

    def test_old_lock_of_dead_or_reused_owner_is_reclaimed(self) -> None:
        cases = {
            "dead": ({"pid": 4242, "start_time": 1234}, ProcessStatus(False, None)),
            "dead without recorded start time": ({"pid": 4242}, ProcessStatus(False, None)),
            "pid reused": ({"pid": 4242, "start_time": 1234}, ProcessStatus(True, 5678)),
        }
        for name, (owner, status) in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "resource.lock"
                self._old_lock(path, owner)

                def probe(pid: int, *, status: ProcessStatus = status) -> ProcessStatus:
                    return ProcessStatus(True, 9999) if pid == os.getpid() else status

                with ResourceLock(path, place=PLACE, timeout_seconds=0.5, probe=probe):
                    self.assertEqual(os.getpid(), read_json(path / "owner.json")["pid"])
                self.assertFalse(path.exists())

    def test_recent_lock_of_live_owner_times_out_and_is_kept(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "resource.lock"
            path.mkdir()
            owner = {"pid": 4242, "token": "a" * 32, "created_unix": time.time(), "start_time": 1}
            atomic_write_json(path / "owner.json", owner)
            # The lock's clock moves only by the lock's own sleeps between tries, so it refuses only once those
            # sleeps have used up its limit, whatever the runner's speed.
            slept: list[float] = []
            clock = SimpleNamespace(time=time.time, monotonic=lambda: sum(slept), sleep=slept.append)
            with (
                mock.patch.object(review_io, "time", clock),
                self.assertRaisesRegex(
                    PersistenceError,
                    re.escape(f"Timed out waiting for lock {path}; delete it if nothing is using it") + "$",
                ),
                ResourceLock(path, place=PLACE, timeout_seconds=0.2, probe=reporting(ProcessStatus(True, 1))),
            ):
                pass
            self.assertGreaterEqual(sum(slept), 0.2, "the lock tried again until its limit had passed")
            self.assertEqual(owner, read_json(path / "owner.json"))
            self.assertEqual(["resource.lock"], [item.name for item in kept_out(Path(temporary).iterdir())])

    def test_recent_lock_of_dead_owner_is_reclaimed_with_a_warning(self) -> None:
        # A dead holder blocked every review of the repository for an hour.
        cases = {
            "dead": (ProcessStatus(False, None), "PID 4242 is not running"),
            "pid reused": (ProcessStatus(True, 5678), "PID 4242 now names another process"),
        }
        for name, (status, reason) in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "resource.lock"
                path.mkdir()
                atomic_write_json(
                    path / "owner.json",
                    {"pid": 4242, "token": "a" * 32, "created_unix": time.time(), "start_time": 1234},
                )

                def probe(pid: int, *, status: ProcessStatus = status) -> ProcessStatus:
                    return ProcessStatus(True, 9999) if pid == os.getpid() else status

                errors = io.StringIO()
                with (
                    contextlib.redirect_stderr(errors),
                    ResourceLock(path, place=PLACE, timeout_seconds=0.5, probe=probe),
                ):
                    self.assertEqual(os.getpid(), read_json(path / "owner.json")["pid"])
                self.assertEqual(f"WARNING: Reclaimed the stale lock {path}: {reason}.\n", errors.getvalue())
                self.assertEqual([], kept_out(Path(temporary).iterdir()), "the stale lock is deleted")

    def test_lock_without_owner_file_is_reclaimed_after_the_grace_period(self) -> None:
        # A process killed between creating the lock and writing its owner left a lock nothing reclaimed.
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "resource.lock"
            path.mkdir()
            with (
                self.assertRaisesRegex(PersistenceError, "Timed out"),
                ResourceLock(path, place=PLACE, timeout_seconds=0.1),
            ):
                pass
            self.assertTrue(path.is_dir(), "a lock without an owner file is kept during the grace period")
            self._backdate(path)
            errors = io.StringIO()
            with contextlib.redirect_stderr(errors), ResourceLock(path, place=PLACE, timeout_seconds=0.5):
                self.assertEqual(os.getpid(), read_json(path / "owner.json")["pid"])
            self._assert_reclaimed_after(errors.getvalue(), path, "it has had no owner file for {age} seconds")
            self.assertEqual([], kept_out(Path(temporary).iterdir()))

    def test_reclaim_puts_back_a_lock_another_process_took_meanwhile(self) -> None:
        # Moving the stale lock aside is the atomic step; a lock taken between the judgment and the move is not it.
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "resource.lock"
            self._old_lock(path, {"pid": 4242, "start_time": 1234})
            taken = {"pid": 5151, "token": "b" * 32, "created_unix": time.time(), "start_time": 1}

            def probe(pid: int) -> ProcessStatus:
                if pid == 4242:
                    shutil.rmtree(path)  # another waiter reclaims the stale lock and takes it
                    path.mkdir()
                    atomic_write_json(path / "owner.json", taken)
                    return ProcessStatus(False, None)
                return ProcessStatus(True, 1)

            with (
                self.assertRaisesRegex(PersistenceError, "Timed out"),
                ResourceLock(path, place=PLACE, timeout_seconds=0.1, probe=probe),
            ):
                pass
            self.assertEqual(taken, read_json(path / "owner.json"))
            self.assertEqual(["resource.lock"], [item.name for item in kept_out(Path(temporary).iterdir())])

    def test_a_move_back_never_replaces_a_folder_an_older_holder_made_after_the_move_aside(self) -> None:
        # A holder from before the file lock takes the lock with a bare mkdir. One that makes the folder after the
        # reclaim moved the lock aside, before it writes its owner file, must keep it: a bare rename on macOS and
        # Linux replaced the empty folder with the moved lock, and two writers held the lock.
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "resource.lock"
            self._old_lock(path, {"pid": 4242, "start_time": 1234})
            taken = {"pid": 5151, "token": "b" * 32, "created_unix": time.time(), "start_time": 1}
            inspect = ResourceLock._inspect

            def probe(pid: int) -> ProcessStatus:
                if pid == 4242:
                    shutil.rmtree(path)  # another waiter reclaims the stale lock and takes it
                    path.mkdir()
                    atomic_write_json(path / "owner.json", taken)
                    return ProcessStatus(False, None)
                return ProcessStatus(True, 1)

            def older_holder_takes_it(directory: Path) -> Any:
                if directory != path:
                    path.mkdir()  # the moved lock is not the one judged, and an older holder takes the free name
                return inspect(directory)

            with (
                mock.patch.object(ResourceLock, "_inspect", staticmethod(older_holder_takes_it)),
                self.assertRaisesRegex(PersistenceError, "could not be moved back") as raised,
                ResourceLock(path, place=PLACE, timeout_seconds=0.1, probe=probe),
            ):
                pass
            self.assertEqual([], list(path.iterdir()), "the older holder's folder is left as it made it")
            [moved] = [item for item in Path(temporary).iterdir() if item.name.startswith("resource.lock.stale.")]
            self.assertEqual(taken, read_json(moved / "owner.json"))
            message = str(raised.exception)
            self.assertIn(f"was moved to {moved} and could not be moved back to {path}", message)
            self.assertTrue(message.endswith("; delete it once nothing is using it"), message)

    def test_a_move_back_where_no_rename_refuses_an_existing_folder_moves_nothing_back(self) -> None:
        # On macOS and Linux without the no-replace rename, as on a file system that refuses its flag, rename(2) could
        # replace a folder an older holder made, so the move-back fails closed: the lock taken meanwhile stays aside,
        # named in the refusal with what to do.
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "resource.lock"
            self._old_lock(path, {"pid": 4242, "start_time": 1234})
            taken = {"pid": 5151, "token": "b" * 32, "created_unix": time.time(), "start_time": 1}

            def probe(pid: int) -> ProcessStatus:
                if pid == 4242:
                    shutil.rmtree(path)  # another waiter reclaims the stale lock and takes it
                    path.mkdir()
                    atomic_write_json(path / "owner.json", taken)
                    return ProcessStatus(False, None)
                return ProcessStatus(True, 1)

            with (
                mock.patch.object(ctypes_bindings, "no_replace_rename", side_effect=OSError("none here")),
                mock.patch.object(refusing_rename, "RENAME_REPLACES", True),
                self.assertRaisesRegex(PersistenceError, "could not be moved back") as raised,
                ResourceLock(path, place=PLACE, timeout_seconds=0.1, probe=probe),
            ):
                pass
            self.assertFalse(path.exists())
            [moved] = [item for item in Path(temporary).iterdir() if item.name.startswith("resource.lock.stale.")]
            self.assertEqual(taken, read_json(moved / "owner.json"))
            message = str(raised.exception)
            self.assertIn(f"was moved to {moved} and could not be moved back to {path}", message)
            self.assertIn("no rename here refuses an existing destination", message)
            self.assertTrue(message.endswith("; delete it once nothing is using it"), message)

    def test_release_succeeds_while_a_waiter_reads_the_owner_file(self) -> None:
        # A waiter reading the owner file made the holder's release fail, and the lock outlived both sessions.
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "resource.lock"
            errors = io.StringIO()
            with contextlib.redirect_stderr(errors):
                lock = ResourceLock(path, place=PLACE)
                lock.__enter__()
                with file_lock.open_shared(path / "owner.json") as reader:
                    lock.__exit__(None, None, None)
                    self.assertFalse(path.exists(), "the lock is released while the owner file is open")
                    self.assertEqual(lock.token, json.loads(reader.read())["token"])
                # This process's status, read before sleeping fails: the probe's own wait for ps, where there is no
                # /proc, is no wait for the lock.
                status = process_identity.process_status(os.getpid())
                with (
                    mock.patch.object(time, "sleep", side_effect=AssertionError("waited")),
                    ResourceLock(path, place=PLACE, probe=lambda _pid: status),
                ):
                    pass
            self.assertEqual("", errors.getvalue())
            self.assertEqual([], kept_out(Path(temporary).iterdir()))

    def test_release_that_cannot_remove_the_lock_warns_and_a_later_lock_reclaims_it(self) -> None:
        # The holder's work is done; a lock left behind by a process outside the protocol is stale once it exits.
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "resource.lock"
            errors = io.StringIO()
            with contextlib.redirect_stderr(errors):
                lock = ResourceLock(path, place=PLACE)
                lock.__enter__()
                with undeletable(path / "owner.json"):
                    lock.__exit__(None, None, None)
            self.assertRegex(
                errors.getvalue(),
                rf"^WARNING: Could not remove the lock {re.escape(str(path))}: .+\. A later review reclaims it once "
                r"this process has exited\.\n$",
            )
            self.assertTrue((path / "owner.json").is_file(), "the lock is left behind")
            lock.__exit__(None, None, None)  # released once: nothing more to do

            def probe(pid: int) -> ProcessStatus:
                return ProcessStatus(False, None) if pid == os.getpid() else ProcessStatus(True, 1)

            errors = io.StringIO()
            with contextlib.redirect_stderr(errors), ResourceLock(path, place=PLACE, timeout_seconds=0.5, probe=probe):
                pass
            self.assertEqual(
                f"WARNING: Reclaimed the stale lock {path}: PID {os.getpid()} is not running.\n", errors.getvalue()
            )
            self.assertEqual([], kept_out(Path(temporary).iterdir()))

    def test_release_still_refuses_a_lock_another_session_took(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "resource.lock"
            lock = ResourceLock(path, place=PLACE)
            lock.__enter__()
            atomic_write_json(path / "owner.json", {"pid": os.getpid(), "token": "b" * 32})
            with self.assertRaisesRegex(PersistenceError, "Lock ownership changed before release"):
                lock.__exit__(None, None, None)
            self.assertEqual("b" * 32, read_json(path / "owner.json")["token"])

    def test_release_refuses_an_owner_record_of_the_wrong_kind(self) -> None:
        for content, found in (([], "an array"), ("owner", 'string "owner"'), (None, "null"), (7, "integer 7")):
            with self.subTest(content=content), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "resource.lock"
                lock = ResourceLock(path, place=PLACE)
                lock.__enter__()
                atomic_write_json(path / "owner.json", content)
                with self.assertRaisesRegex(
                    PersistenceError, f"^Lock ownership changed before release: {re.escape(str(path))}$"
                ) as context:
                    lock.__exit__(None, None, None)
                self.assertIsInstance(context.exception.__cause__, PersistenceFieldError)
                self.assertEqual(f"lock owner must be an object, found {found}", str(context.exception.__cause__))
                self.assertEqual(content, read_json(path / "owner.json"), "a refused release leaves the lock")

    def test_waiter_takes_a_lock_whose_owner_file_vanishes_while_it_reads(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "resource.lock"
            path.mkdir()
            atomic_write_json(path / "owner.json", {"pid": 4242, "token": "a" * 32, "start_time": 1})
            opened: list[Path] = []

            def release_first(owner: Path) -> object:
                opened.append(owner)
                shutil.rmtree(path)  # the holder releases the lock between the waiter's stat and its read
                raise FileNotFoundError(2, "gone", str(owner))

            lock = ResourceLock(path, place=PLACE, timeout_seconds=0.5, probe=reporting(ProcessStatus(True, 1)))
            errors = io.StringIO()
            with (
                mock.patch.object(file_lock, "open_shared", side_effect=release_first),
                mock.patch.object(time, "sleep", side_effect=AssertionError("waited")),
                contextlib.redirect_stderr(errors),
                lock,
            ):
                self.assertEqual(lock.token, read_json(path / "owner.json")["token"])
            self.assertEqual([path / "owner.json"], opened)
            self.assertEqual("", errors.getvalue(), "a released lock is taken, not reclaimed")
            self.assertEqual([], kept_out(Path(temporary).iterdir()))

    def test_torn_owner_file_is_kept_within_the_grace_period_and_reclaimed_after_it(self) -> None:
        cases = {
            "truncated": b'{"pid": 4242, "tok',
            "empty": b"",
            "not an object": b'["a"]',
            "no token": b'{"pid": 4242}',
            "empty token": b'{"pid": 4242, "token": ""}',
            "token an integer": b'{"pid": 4242, "token": 7}',
            "token an array": b'{"pid": 4242, "token": ["a"]}',
            "token an object": b'{"pid": 4242, "token": {}}',
            "token null": b'{"pid": 4242, "token": null}',
            "a string": b'"owner"',
            "null": b"null",
            "an integer": b"4242",
            "not UTF-8": b'{"token": "\xff"}',
            "nested past the recursion limit": b'{"token": ' + b"[" * 30_000 + b"]" * 30_000 + b"}",
            "an over-long integer": b'{"token": ' + b"9" * (sys.get_int_max_str_digits() + 1) + b"}",
            "oversized": b'{"token": "' + b"a" * (64 * 1024) + b'"}',
        }
        for name, content in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "resource.lock"
                path.mkdir()
                owner = path / "owner.json"
                owner.write_bytes(content)
                with (
                    self.assertRaisesRegex(PersistenceError, "Timed out"),
                    ResourceLock(path, place=PLACE, timeout_seconds=0.1),
                ):
                    pass
                self.assertEqual(content, owner.read_bytes(), "a torn owner file is kept during the grace period")
                self._backdate(owner)
                errors = io.StringIO()
                with contextlib.redirect_stderr(errors), ResourceLock(path, place=PLACE, timeout_seconds=0.5):
                    self.assertEqual(os.getpid(), read_json(owner)["pid"])
                self._assert_reclaimed_after(
                    errors.getvalue(),
                    path,
                    "its owner file has not been a valid owner record for {age} seconds",
                )
                self.assertEqual([], kept_out(Path(temporary).iterdir()))

    def test_lock_probes_identity_by_default_and_never_signals(self) -> None:
        probed: list[int] = []

        def probe(pid: int) -> ProcessStatus:
            probed.append(pid)
            return ProcessStatus(pid == os.getpid(), 1234 if pid == os.getpid() else None)

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "resource.lock"
            self._old_lock(path, {"pid": 4242, "start_time": 1234})
            with (
                mock.patch.object(review_io, "process_status", probe),
                mock.patch("os.kill", side_effect=AssertionError("os.kill called")),
                ResourceLock(path, place=PLACE, timeout_seconds=0.5),
            ):
                self.assertEqual(1234, read_json(path / "owner.json")["start_time"])
            self.assertIn(4242, probed)

    def test_atomic_json_is_restrictive_and_valid(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "state.json"
            atomic_write_json(path, {"answer": 42})
            self.assertEqual({"answer": 42}, read_json(path))
            if os.name != "nt":
                self.assertEqual(0o600, path.stat().st_mode & 0o777)

    def test_atomic_json_writes_two_space_indents_sorted_keys_and_text_past_ascii_as_itself(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "state.json"
            atomic_write_json(path, {"z": "café", "a": [1]})
            self.assertEqual(
                '{\n  "a": [\n    1\n  ],\n  "z": "café"\n}\n'.encode(),
                path.read_bytes(),
            )

    def test_atomic_json_refuses_a_value_the_writer_refuses_naming_the_file_and_leaves_it(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "state.json"
            atomic_write_json(path, {"answer": 42})
            for value, held in (
                ({"answer": float("nan")}, "NaN or an infinity"),
                ({"answer": "\ud800"}, r"a lone surrogate U\+D800"),
            ):
                with (
                    self.subTest(held=held),
                    self.assertRaisesRegex(PersistenceError, f"^Cannot write {re.escape(str(path))}: .*{held}"),
                ):
                    atomic_write_json(path, value)
            self.assertEqual({"answer": 42}, read_json(path))
            self.assertEqual(["state.json"], sorted(item.name for item in Path(temporary).iterdir()))

    def test_atomic_json_gives_the_replacement_the_mode_it_is_asked_for(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "state.json"
            atomic_write_json(path, {"answer": 42}, mode=0o644)
            self.assertEqual({"answer": 42}, read_json(path))
            if os.name != "nt":  # Windows keeps no permission bits but read-only
                self.assertEqual(0o644, path.stat().st_mode & 0o777)


class ResourceFileLockTests(unittest.TestCase):
    """The file lock every holder takes before it reads, reclaims, or makes the lock directory."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.path = self.folder / "resource.lock"

    def stale_lock(self) -> None:
        self.path.mkdir()
        atomic_write_json(self.path / "owner.json", {"pid": 4242, "token": "a" * 32, "start_time": 1234})

    @staticmethod
    def probe(pid: int) -> ProcessStatus:
        """The stale holder 4242 has exited; every other process runs."""
        return ProcessStatus(pid != 4242, 1)

    def test_a_file_in_the_lock_s_place_is_refused_at_once_and_kept(self) -> None:
        # Windows answers a stat below a file as not found, so the file once read there as a lock with no owner, which
        # a take past the grace period moved aside under another name.
        real_stat = os.stat

        def windows_stat(path: Any, *arguments: Any, **options: Any) -> os.stat_result:
            try:
                return real_stat(path, *arguments, **options)
            except NotADirectoryError as exc:
                raise FileNotFoundError(errno.ENOENT, "The system cannot find the path", str(path)) from exc

        self.path.write_text("text of the user's\n", encoding="utf-8")
        long_ago = time.time() - 2 * review_io.OWNER_GRACE_SECONDS
        os.utime(self.path, (long_ago, long_ago))
        for name, answer in (("this platform", real_stat), ("Windows", windows_stat)):
            with (
                self.subTest(name),
                mock.patch.object(os, "stat", answer),
                mock.patch.object(time, "sleep", side_effect=AssertionError("it waited")),
            ):
                with self.assertRaises(PersistenceError) as refused:
                    ResourceLock(self.path, place=PLACE, probe=self.probe).__enter__()
                self.assertEqual(
                    f"Cannot acquire lock {self.path}: {file_presence.NotADirectory(self.path)}", str(refused.exception)
                )
                self.assertEqual("text of the user's\n", self.path.read_text(encoding="utf-8"))
                self.assertEqual([self.path], kept_out(self.folder.iterdir()))

    def test_a_stale_lock_whose_place_cannot_be_examined_is_judged_by_its_owner_and_reclaimed(self) -> None:
        self.stale_lock()
        real = file_presence.is_directory
        refused: list[Path] = []

        def is_directory(path: Path, *, other_is_absent: bool = False) -> bool:
            if path == self.path:
                refused.append(path)
                raise PermissionError(errno.EACCES, "Permission denied", str(path))
            return real(path, other_is_absent=other_is_absent)

        errors = io.StringIO()
        with (
            mock.patch.object(file_presence, "is_directory", is_directory),
            contextlib.redirect_stderr(errors),
            ResourceLock(self.path, place=PLACE, probe=self.probe) as lock,
        ):
            self.assertEqual(lock.token, read_json(self.path / "owner.json")["token"])
        self.assertEqual([self.path], refused)
        self.assertEqual(
            f"WARNING: Reclaimed the stale lock {self.path}: PID 4242 is not running.\n", errors.getvalue()
        )

    def test_a_lock_folder_another_taker_makes_while_it_is_checked_is_used(self) -> None:
        path = self.folder / "store" / ".locks" / "resource.lock"
        with made_once_found_missing(path.parent), ResourceLock(path, place=PLACE) as lock:
            self.assertEqual(lock.token, read_json(path / "owner.json")["token"])

    def test_what_is_in_the_place_of_a_folder_above_the_lock_is_refused_as_what_it_is(self) -> None:
        above = self.folder / "store"
        lock = above / ".locks" / "resource.lock"
        above.write_text("text of the user's\n", encoding="utf-8")
        with self.assertRaises(PersistenceError) as refused:
            ResourceLock(lock, place=PLACE).__enter__()
        self.assertEqual(
            f"Cannot prepare lock parent {lock.parent}: {file_presence.NotADirectory(above)}", str(refused.exception)
        )
        self.assertEqual("text of the user's\n", above.read_text(encoding="utf-8"))
        above.unlink()
        above.symlink_to(self.folder / "away")
        with self.assertRaises(PersistenceError) as refused:
            ResourceLock(lock, place=PLACE).__enter__()
        self.assertEqual(
            f"Cannot prepare lock parent {lock.parent}: {file_presence.LinkToNothing(above, directory=True)}",
            str(refused.exception),
        )
        self.assertFalse((self.folder / "away").exists())

    def test_no_session_takes_the_lock_while_another_reclaims_a_stale_one(self) -> None:
        """Two reclaimers must never both hold the lock: A judges a dead PID's lock stale; B enters just before A moves
        the stale lock aside, and C just after. Only A may hold the lock, so B and C wait and time out."""
        self.stale_lock()
        outcomes: dict[str, str] = {}
        holders: list[ResourceLock] = []

        def contend(name: str, timeout_seconds: float) -> None:
            lock = ResourceLock(self.path, place=PLACE, timeout_seconds=timeout_seconds, probe=self.probe)
            try:
                lock.__enter__()
            except PersistenceError as exc:
                outcomes[name] = "refused" if str(exc).startswith("Timed out waiting for lock") else str(exc)
            else:
                holders.append(lock)
                outcomes[name] = "held"

        real_rename = Path.rename
        arrived: list[str] = []

        def rename(source: Path, target: Path) -> Path:
            if source != self.path or arrived:
                return real_rename(source, target)
            arrived.append(str(target))
            contend("B", 0.2)
            try:
                return real_rename(source, target)
            finally:
                contend("C", 0.2)

        with contextlib.redirect_stderr(io.StringIO()), mock.patch.object(Path, "rename", rename):
            contend("A", 1.0)
        try:
            self.assertEqual(1, len(arrived))
            self.assertEqual({"A": "held", "B": "refused", "C": "refused"}, outcomes)
            self.assertEqual(holders[0].token, read_json(self.path / "owner.json")["token"])
        finally:
            for lock in holders:
                with contextlib.suppress(PersistenceError):
                    lock.__exit__(None, None, None)
        self.assertEqual([], kept_out(self.folder.iterdir()))

    def test_a_holder_keeps_the_file_lock_until_its_release_deletes_it(self) -> None:
        lock = ResourceLock(self.path, place=PLACE)
        with lock:
            self.assertEqual(self.folder / "resource.lock.held", lock.file_lock_path)
            self.assertIsNone(file_lock.take(lock.file_lock_path))
            with self.assertRaisesRegex(
                PersistenceError, f"^Timed out waiting for lock {re.escape(str(self.path))}: another process holds it$"
            ):
                ResourceLock(self.path, place=PLACE, timeout_seconds=0.01).__enter__()
        self.assertEqual([], kept_out(self.folder.iterdir()))

    def test_each_lock_s_time_out_names_what_holds_it_and_when_it_may_be_deleted(self) -> None:
        # Pinned against literals: a user looks for what the message names, so a lock no review holds never names one.
        for lock, holder, idle in (
            (
                review_config.config_lock(self.folder / "config.json"),
                "another change to the code-review configuration",
                "no change to the code-review configuration is running",
            ),
            (
                review_flags.store_lock(self.folder / "flags.json"),
                "another change to the flag store",
                "no change to the flag store is running",
            ),
            (
                review_state._state_lock(self.folder / "state.json"),
                "another change to the review state",
                "no change to the review state is running",
            ),
            (
                review_archive._archive_lock(self.folder, "example/one", 12),
                "another save of this pull request's review",
                "no save of this pull request's review is running",
            ),
            (
                review_hosts.host_lock(self.folder),
                "another step of this review run",
                "no step of this review run is running",
            ),
        ):
            lock.timeout_seconds = 0
            lock.directory.parent.mkdir(exist_ok=True)
            with self.subTest(lock=lock.directory.name):
                held = file_lock.take(lock.file_lock_path)
                assert held is not None
                try:
                    with self.assertRaises(PersistenceError) as raised:
                        lock.__enter__()
                finally:
                    file_lock.release(held, lock.file_lock_path)
                self.assertEqual(
                    f"Timed out waiting for lock {lock.directory}: {holder} holds it", str(raised.exception)
                )
                lock.directory.mkdir()  # as a holder from before the file lock that has written no owner file yet
                with self.assertRaises(PersistenceError) as raised:
                    lock.__enter__()
                self.assertEqual(
                    f"Timed out waiting for lock {lock.directory}; delete it if {idle}", str(raised.exception)
                )

    def test_a_release_whose_ownership_changed_still_lets_the_file_lock_go(self) -> None:
        lock = ResourceLock(self.path, place=PLACE)
        lock.__enter__()
        atomic_write_json(self.path / "owner.json", {"pid": os.getpid(), "token": "b" * 32})
        with self.assertRaisesRegex(PersistenceError, "Lock ownership changed before release"):
            lock.__exit__(None, None, None)
        self.assertEqual(not file_lock.DELETES_AT_RELEASE, lock.file_lock_path.exists())
        self.assertFalse(file_lock.held_elsewhere(lock.file_lock_path))

    @unittest.skipIf(sys.platform == "win32", "Windows has no FIFO a folder can hold")
    def test_a_fifo_in_the_owner_file_s_place_is_kept_unopened_and_waited_out(self) -> None:
        # A waiter opened the owner file to read it, and an open of a FIFO with no writer blocked every waiter.
        self.path.mkdir()
        owner = self.path / "owner.json"
        os.mkfifo(owner)  # type: ignore[attr-defined, unused-ignore]  # POSIX only: Windows has no os.mkfifo
        with (
            writers_opened(owner) as opened,
            self.assertRaisesRegex(PersistenceError, f"^Timed out waiting for lock {re.escape(str(self.path))}; "),
        ):
            ResourceLock(self.path, place=PLACE, timeout_seconds=0.1, probe=self.probe).__enter__()
        self.assertEqual([], opened)
        self.assertTrue(stat.S_ISFIFO(owner.lstat().st_mode))

    def test_a_file_system_with_no_file_lock_is_refused_and_leaves_no_file(self) -> None:
        refused = OSError(errno.ENOTSUP, "No locks available")
        with (
            mock.patch.object(file_lock, "_lock", side_effect=refused),
            self.assertRaises(PersistenceError) as raised,
        ):
            ResourceLock(self.path, place=PLACE).__enter__()
        # Pinned against a literal: the step file_lock.refusal_step shares with the deployment lock, naming this lock.
        self.assertEqual(
            f"Cannot lock {self.folder / 'resource.lock.held'}: No locks available; a review lock needs a folder on a "
            "file system that supports file locks, which some network and synced folders do not; keep the locked "
            "folder on a local disk",
            str(raised.exception),
        )
        self.assertEqual([], list(self.folder.iterdir()))

    @unittest.skipIf(sys.platform == "win32", "Windows has no FIFO, socket file, or device a folder can hold as one")
    def test_anything_but_a_regular_file_at_the_file_lock_is_refused_by_its_kind_and_kept(self) -> None:
        # macOS refused a FIFO's lock as a file system with no lock, so the lock deleted the FIFO and sent the user to
        # a local disk; Linux locked it, and a release deleted it.
        lock_file = self.folder / "resource.lock.held"
        made: dict[str, Callable[[Path], object]] = {
            "a FIFO": os.mkfifo,  # type: ignore[attr-defined, unused-ignore]  # POSIX only: the test skips Windows
            "a socket": make_socket,
            "a link to a device": lambda path: path.symlink_to(os.devnull),
        }
        for kind, make in made.items():
            with self.subTest(kind):
                if os.path.lexists(lock_file):
                    lock_file.unlink()
                make(lock_file)
                lock = ResourceLock(self.path, place=PLACE, timeout_seconds=0.01)
                with writers_opened(lock_file), self.assertRaises(PersistenceError) as raised:
                    lock.__enter__()
                    # Reached only by a lock taken on what it should refuse, which is let go so no later test meets it.
                    self.addCleanup(lock.__exit__, None, None, None)
                self.assertEqual(
                    f"Cannot open lock {lock_file}: [Errno {errno.EINVAL}] it is not a regular file, so its lock is "
                    f"not tried: '{lock_file}'",
                    str(raised.exception),
                )
                self.assertFalse(stat.S_ISREG(lock_file.lstat().st_mode))
                self.assertFalse(self.path.exists(), "no lock directory is made")

    def test_a_lock_refusal_that_may_come_beside_a_holder_removes_no_file(self) -> None:
        # ENOLCK may come while another process holds the file's lock; deleting the file would let the next waiter
        # lock a new one beside that holder.
        lock_file = self.folder / "resource.lock.held"
        handle = file_lock.take(lock_file)
        assert handle is not None
        self.addCleanup(file_lock.release, handle, lock_file)
        for number in (errno.ENOLCK, errno.EIO):
            with (
                self.subTest(errno=errno.errorcode[number]),
                mock.patch.object(file_lock, "_lock", side_effect=OSError(number, "transient")),
                mock.patch.object(Path, "unlink", side_effect=AssertionError("deleted the lock file")),
                self.assertRaisesRegex(PersistenceError, "^Cannot lock "),
            ):
                ResourceLock(self.path, place=PLACE).__enter__()
            self.assertTrue(file_lock.held_elsewhere(lock_file))

    def test_a_lock_refusal_that_may_pass_says_to_retry_rather_than_to_move_the_folder(self) -> None:
        # Pinned against a literal: ENOLCK or EIO may clear on a retry, so a user on a local disk is not sent elsewhere.
        for number in (errno.ENOLCK, errno.EIO):
            with (
                self.subTest(errno=errno.errorcode[number]),
                mock.patch.object(file_lock, "_lock", side_effect=OSError(number, "transient")),
                self.assertRaises(PersistenceError) as raised,
            ):
                ResourceLock(self.path, place=PLACE).__enter__()
            self.assertEqual(
                f"Cannot lock {self.folder / 'resource.lock.held'}: transient; a file system may refuse a lock this "
                "way for a moment, as when its lock table is full or its lock service does not answer; retry in a "
                "moment, and if it keeps refusing, keep the locked folder on a local disk",
                str(raised.exception),
            )

    def test_a_first_make_that_fails_is_refused_and_lets_the_file_lock_go(self) -> None:
        real_mkdir = Path.mkdir

        def mkdir(path: Path, *arguments: object, **options: object) -> None:
            if path == self.path:
                raise PermissionError(errno.EACCES, "Access is denied", str(path))
            real_mkdir(path, *arguments, **options)  # type: ignore[arg-type]  # the arguments Path.mkdir was given

        with (
            mock.patch.object(Path, "mkdir", mkdir),
            self.assertRaisesRegex(PersistenceError, f"^Cannot acquire lock {re.escape(str(self.path))}: "),
        ):
            ResourceLock(self.path, place=PLACE).__enter__()
        self.assertEqual([], kept_out(self.folder.iterdir()))

    def test_a_file_lock_that_cannot_be_opened_is_refused_with_the_reason(self) -> None:
        denied = PermissionError(errno.EACCES, "Access is denied")
        with (
            mock.patch.object(file_lock, "take", side_effect=denied),
            self.assertRaisesRegex(PersistenceError, "^Cannot open lock .*resource\\.lock\\.held: .*Access is denied"),
        ):
            ResourceLock(self.path, place=PLACE).__enter__()

    def test_a_failed_owner_write_lets_the_file_lock_go_and_leaves_nothing(self) -> None:
        with (
            mock.patch.object(review_io, "atomic_write_json", side_effect=PersistenceError("synthetic owner failure")),
            self.assertRaisesRegex(PersistenceError, "^synthetic owner failure$"),
        ):
            ResourceLock(self.path, place=PLACE).__enter__()
        self.assertEqual([], kept_out(self.folder.iterdir()))

    def test_a_directory_an_older_holder_makes_after_a_reclaim_is_waited_for(self) -> None:
        # A holder from before the file lock takes only the directory, between this holder's reclaim and its make.
        self.stale_lock()
        reclaimed: list[bool] = []

        def older_holder_takes_it(lock: ResourceLock) -> bool:
            reclaimed.append(True)
            return True  # the directory is there again, as the older holder made it

        with (
            mock.patch.object(ResourceLock, "_reclaim_stale", older_holder_takes_it),
            self.assertRaisesRegex(
                PersistenceError, f"^Timed out waiting for lock {re.escape(str(self.path))}; delete it if nothing is"
            ),
        ):
            ResourceLock(self.path, place=PLACE, timeout_seconds=0.01, probe=self.probe).__enter__()
        self.assertTrue(reclaimed)
        self.assertEqual(["resource.lock"], [item.name for item in kept_out(self.folder.iterdir())])

    def test_a_make_that_fails_after_a_reclaim_is_refused_and_lets_the_file_lock_go(self) -> None:
        self.stale_lock()
        real_mkdir = Path.mkdir
        made: list[Path] = []

        def mkdir(path: Path, *arguments: object, **options: object) -> None:
            if path == self.path:
                made.append(path)
                if len(made) == 2:
                    raise PermissionError(errno.EACCES, "Access is denied", str(path))
            real_mkdir(path, *arguments, **options)  # type: ignore[arg-type]  # the arguments Path.mkdir was given

        with (
            contextlib.redirect_stderr(io.StringIO()),
            mock.patch.object(Path, "mkdir", mkdir),
            self.assertRaisesRegex(PersistenceError, f"^Cannot acquire lock {re.escape(str(self.path))}: "),
        ):
            ResourceLock(self.path, place=PLACE, probe=self.probe).__enter__()
        self.assertEqual([], kept_out(self.folder.iterdir()))


class LockFoldersLeftTests(unittest.TestCase):
    """A lock that is not taken leaves no folder it made for it: each folder its call made is removed, deepest first,
    when anything raises out of the take, and a folder that was there, or that another process filled meanwhile,
    stays."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.path = self.folder / "store" / ".locks" / "resource.lock"

    def listing(self) -> list[str]:
        return sorted(item.relative_to(self.folder).as_posix() for item in self.folder.rglob("*"))

    def failures(self) -> dict[str, tuple[Any, type[BaseException], float]]:
        """Each way the take fails after the folders are made: the patch, what it raises, and the lock's timeout."""
        return {
            "no file lock": (
                mock.patch.object(file_lock, "_lock", side_effect=OSError(errno.ENOTSUP, "No locks available")),
                PersistenceError,
                10.0,
            ),
            "lock file unopenable": (
                mock.patch.object(file_lock, "take", side_effect=PermissionError(errno.EACCES, "Access is denied")),
                PersistenceError,
                10.0,
            ),
            "timed out": (mock.patch.object(file_lock, "take", return_value=None), PersistenceError, 0.01),
            "interrupted": (
                mock.patch.object(file_lock, "take", side_effect=KeyboardInterrupt),
                KeyboardInterrupt,
                10.0,
            ),
        }

    def test_a_lock_not_taken_removes_every_folder_it_made(self) -> None:
        for name, (patch, raised, timeout) in self.failures().items():
            with (
                self.subTest(name),
                mock.patch.object(file_lock, "DELETES_AT_RELEASE", True),
                patch,
                self.assertRaises(raised),
            ):
                ResourceLock(self.path, place=PLACE, timeout_seconds=timeout).__enter__()
            self.assertEqual([], self.listing())

    def test_a_lock_not_taken_where_a_release_deletes_nothing_keeps_the_folders_it_made(self) -> None:
        # On Windows a folder's removal, like a lock file's deletion, leaves its name delete-pending while another
        # handle holds it, as a waiter about to make its lock file there may, and that waiter's open is then refused.
        for name, (patch, raised, timeout) in self.failures().items():
            with (
                self.subTest(name),
                mock.patch.object(file_lock, "DELETES_AT_RELEASE", False),
                patch,
                self.assertRaises(raised),
            ):
                ResourceLock(self.path, place=PLACE, timeout_seconds=timeout).__enter__()
            self.assertEqual(["store", "store/.locks"], self.listing())

    def test_only_windows_keeps_the_folders_a_lock_not_taken_made(self) -> None:
        self.assertEqual(sys.platform != "win32", file_lock.DELETES_AT_RELEASE)

    def test_a_lock_not_taken_keeps_the_folders_that_were_there(self) -> None:
        for name, (patch, raised, timeout) in self.failures().items():
            with self.subTest(name):
                self.path.parent.parent.mkdir(exist_ok=True)
                with mock.patch.object(file_lock, "DELETES_AT_RELEASE", True), patch, self.assertRaises(raised):
                    ResourceLock(self.path, place=PLACE, timeout_seconds=timeout).__enter__()
                self.assertEqual(["store"], self.listing())

    def test_a_folder_another_lock_filled_meanwhile_stays(self) -> None:
        other = self.path.parent / "other.lock.held"

        def refused_beside_another(_descriptor: int) -> None:
            other.write_bytes(b"")
            raise OSError(errno.ENOTSUP, "No locks available")

        with (
            mock.patch.object(file_lock, "_lock", side_effect=refused_beside_another),
            self.assertRaises(PersistenceError),
        ):
            ResourceLock(self.path, place=PLACE).__enter__()
        self.assertEqual(["store", "store/.locks", "store/.locks/other.lock.held"], self.listing())

    def test_a_folder_that_cannot_be_removed_leaves_the_refusal_as_it_was(self) -> None:
        with (
            mock.patch.object(file_lock, "_lock", side_effect=OSError(errno.ENOTSUP, "No locks available")),
            mock.patch.object(Path, "rmdir", side_effect=PermissionError(errno.EACCES, "Access is denied")),
            self.assertRaises(PersistenceError) as raised,
        ):
            ResourceLock(self.path, place=PLACE).__enter__()
        self.assertTrue(str(raised.exception).startswith(f"Cannot lock {self.path.parent / 'resource.lock.held'}: "))
        self.assertEqual(["store", "store/.locks"], self.listing())

    def test_a_refusal_that_may_come_beside_a_holder_keeps_the_lock_file_and_its_folders(self) -> None:
        # ENOLCK and EIO may come while a holder runs, whose lock file this one must not delete: a removal could unlink
        # another taker's file lock, after which two reclaimers could race. The lock file, and the folders it sits in,
        # stay.
        for number in (errno.ENOLCK, errno.EIO):
            with (
                self.subTest(errno=errno.errorcode[number]),
                mock.patch.object(file_lock, "_lock", side_effect=OSError(number, "transient")),
                self.assertRaisesRegex(PersistenceError, "^Cannot lock "),
            ):
                ResourceLock(self.path, place=PLACE).__enter__()
            self.assertEqual(["store", "store/.locks", "store/.locks/resource.lock.held"], self.listing())
            shutil.rmtree(self.folder / "store")

    def test_a_lock_folder_whose_make_is_refused_after_its_parents_were_made_leaves_none_of_them(self) -> None:
        real_mkdir = Path.mkdir
        tries: list[Path] = []

        def mkdir(path: Path, *arguments: object, **options: object) -> None:
            if path == self.path.parent:
                tries.append(path)
                if len(tries) > 1:  # the first try meets no parent; every later one, after the parents are made
                    raise PermissionError(errno.EACCES, "Access is denied", str(path))
            real_mkdir(path, *arguments, **options)  # type: ignore[arg-type]  # the arguments Path.mkdir was given

        with (
            mock.patch.object(file_lock, "DELETES_AT_RELEASE", True),
            mock.patch.object(Path, "mkdir", mkdir),
            self.assertRaisesRegex(
                PersistenceError, f"^Cannot prepare lock parent {re.escape(str(self.path.parent))}: "
            ),
        ):
            ResourceLock(self.path, place=PLACE).__enter__()
        self.assertEqual([], self.listing())

    def test_a_make_that_finds_no_folder_up_to_the_root_records_none(self) -> None:
        # A drive that is not there: every make, the root's own included, finds no parent.
        made: list[Path] = []
        missing = FileNotFoundError(errno.ENOENT, "No such file or directory")
        with mock.patch.object(Path, "mkdir", side_effect=missing) as mkdir:
            review_io._make_folder(self.path.parent, made)
        self.assertEqual([], made)
        # Each folder below the root is tried, its parent made, and tried again; the root, its own parent, once.
        self.assertEqual(2 * len(self.path.parent.parents) + 1, mkdir.call_count)

    def test_a_waiter_whose_lock_folder_another_taker_removed_makes_it_again_and_takes_the_lock(self) -> None:
        # A made .locks and found the lock held; B began waiting; the holder left as A reached its deadline, so A's
        # cleanup removed the now empty .locks before B looked again. B makes it again and takes the lock, where it
        # failed to open the lock file in a folder that was gone.
        holder = ResourceLock(self.path, place=PLACE)
        waiter = ResourceLock(self.path, place=PLACE)
        saw_held, look_again = threading.Event(), threading.Event()
        waiter_take = waiter._take_file_lock
        looks: list[int | None] = []

        def waiter_looks() -> int | None:
            if looks:
                look_again.wait(10)
            handle = waiter_take()
            looks.append(handle)
            saw_held.set()
            return handle

        outcome: list[PersistenceError | None] = []

        def wait() -> None:
            try:
                with waiter:
                    outcome.append(None)
            except PersistenceError as exc:  # the waiter's refusal is the test's result; any other error leaves none
                outcome.append(exc)

        thread = threading.Thread(target=wait)

        class FolderMaker(ResourceLock):
            @override
            def _take_file_lock(self) -> int | None:
                holder.__enter__()
                thread.start()
                saw_held.wait(10)
                handle = super()._take_file_lock()
                holder.__exit__(None, None, None)
                return handle

        with mock.patch.object(waiter, "_take_file_lock", waiter_looks), self.assertRaises(PersistenceError):
            FolderMaker(self.path, place=PLACE, timeout_seconds=0).__enter__()
        self.assertEqual([None], looks, "the waiter found the lock held")
        self.assertEqual(
            file_lock.DELETES_AT_RELEASE, not self.path.parent.exists(), "the folder maker's cleanup removed .locks"
        )
        look_again.set()
        thread.join(10)
        self.assertEqual([None], outcome)

    def test_a_lock_folder_removed_between_its_make_and_the_first_open_is_made_again(self) -> None:
        take = file_lock.take
        removed: list[Path] = []

        def removed_first(path: Path, *arguments: Any) -> int | None:
            if not removed:
                removed.append(path.parent)
                path.parent.rmdir()  # another taker's cleanup, between this take's make and its open
            return take(path, *arguments)

        with mock.patch.object(file_lock, "take", removed_first):
            lock = ResourceLock(self.path, place=PLACE).__enter__()
        lock.__exit__(None, None, None)
        self.assertEqual([self.path.parent], removed)

    def test_a_lock_folder_that_cannot_be_made_again_is_refused_and_leaves_none_it_made(self) -> None:
        # The lock file's folder is gone at the open, and making it again is refused: the take ends as a refused
        # parent, naming the folder, and the folders this call made are removed.
        real_mkdir = Path.mkdir
        makes: list[Path] = []

        def mkdir(path: Path, *arguments: object, **options: object) -> None:
            if path == self.path.parent and options.get("exist_ok"):
                makes.append(path)
                if len(makes) > 1:  # `_take`'s own make passes; the make after the open found no folder is refused
                    raise PermissionError(errno.EACCES, "Access is denied", str(path))
            real_mkdir(path, *arguments, **options)  # type: ignore[arg-type]  # the arguments Path.mkdir was given

        gone = FileNotFoundError(errno.ENOENT, "No such file or directory")
        with (
            mock.patch.object(file_lock, "DELETES_AT_RELEASE", True),
            mock.patch.object(file_lock, "take", side_effect=gone),
            mock.patch.object(Path, "mkdir", mkdir),
            self.assertRaisesRegex(
                PersistenceError, f"^Cannot prepare lock parent {re.escape(str(self.path.parent))}: "
            ),
        ):
            ResourceLock(self.path, place=PLACE).__enter__()
        self.assertEqual([self.path.parent, self.path.parent], makes)
        self.assertEqual([], self.listing())

    def test_a_lock_folder_removed_before_every_open_ends_as_the_timeout(self) -> None:
        # Making the folder again is one more look within the take's one deadline, so a cleanup that races every look
        # ends as the timeout, never a spin.
        take = file_lock.take
        looks: list[Path] = []

        def removed_each_time(path: Path, *arguments: Any) -> int | None:
            looks.append(path)
            path.parent.rmdir()
            return take(path, *arguments)

        with (
            mock.patch.object(file_lock, "take", removed_each_time),
            self.assertRaisesRegex(PersistenceError, "^Timed out waiting for lock "),
        ):
            ResourceLock(self.path, place=PLACE, timeout_seconds=0).__enter__()
        self.assertEqual([self.path.parent / "resource.lock.held"], looks)
