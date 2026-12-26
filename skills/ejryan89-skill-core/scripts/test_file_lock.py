"""Regression tests for the one lock the operating system holds for its holder and releases when the holder ends."""

from __future__ import annotations

import contextlib
import errno
import os
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import atomic_file
import ctypes_bindings
import file_lock
import file_presence

SKIP_ALLOWED = {
    "FileLockTests.require_links": "the cases are a symbolic link in the lock file's place, which Windows makes "
    "only with a privilege or developer mode a machine may lack",
}

# A child that takes the lock of the file its argument names, says so, and waits to be ended.
HOLDER = (
    "import sys, time\n"
    f"sys.path.insert(0, {str(Path(__file__).resolve().parent)!r})\n"
    "import file_lock\n"
    "from pathlib import Path\n"
    "handle = file_lock.take(Path(sys.argv[1]))\n"
    "print('held' if handle is not None else 'refused', flush=True)\n"
    "time.sleep(600)\n"
)
NOT_REGULAR = "it is not a regular file, so its lock is not tried"
POSIX_ONLY = "Windows has no FIFO or socket file a folder can hold as one"


@contextlib.contextmanager
def writers_opened(fifo: Path) -> Iterator[list[Path]]:
    """While the block runs, open and close the FIFO's writing end every fifth of a second, so an open of its reading
    end that would wait for a writer returns rather than hanging the test. The open succeeds only while a reader holds
    the FIFO open, so each one is added to the list given."""
    done, opened = threading.Event(), list[Path]()

    def release() -> None:
        while not done.wait(0.2):
            try:
                os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))  # type: ignore[attr-defined, unused-ignore]  # POSIX only
            except OSError:
                continue
            opened.append(fifo)

    releaser = threading.Thread(target=release, daemon=True)
    releaser.start()
    try:
        yield opened
    finally:
        done.set()
        releaser.join()


def make_socket(path: Path) -> None:
    """A socket file at `path`, bound in a short folder of its own, since a socket's address has a length limit a
    temporary folder's path may pass, and moved there."""
    with tempfile.TemporaryDirectory(prefix="s") as short:
        bound = Path(short) / "s"
        with socket.socket(socket.AF_UNIX) as server:  # type: ignore[attr-defined, unused-ignore]  # POSIX only
            server.bind(str(bound))
        bound.rename(path)


@contextlib.contextmanager
def attributes_open(path: Path) -> Iterator[None]:
    """While the block runs, hold a Windows handle on `path` that may only read its attributes and shares everything,
    as a stat, an antivirus, or an indexer opens one."""
    file_read_attributes, share_all, open_existing, normal = 0x80, 0x1 | 0x2 | 0x4, 3, 0x80
    kernel32 = ctypes_bindings.kernel32()
    handle = kernel32.CreateFileW(str(path), file_read_attributes, share_all, None, open_existing, normal, None)
    if handle is None or handle == ctypes_bindings.INVALID_HANDLE_VALUE:
        raise ctypes_bindings.failure("CreateFileW")
    try:
        yield
    finally:
        kernel32.CloseHandle(handle)


# How long the kernel may take to release a killed holder's lock: Windows releases it once the process's handles are
# closed, which may come a little after the process ends.
RELEASE_SECONDS = 30.0


class FileLockTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "resource.held"

    def take(self) -> int:
        handle = file_lock.take(self.path)
        assert handle is not None
        return handle

    def test_a_held_lock_refuses_every_other_open_in_this_process_until_its_release(self) -> None:
        handle = self.take()
        self.assertIsNone(file_lock.take(self.path))
        self.assertTrue(file_lock.held_elsewhere(self.path))
        self.assertEqual(b"", self.path.read_bytes(), "a holder's file stays readable")
        file_lock.release(handle, self.path)
        kept = not file_lock.DELETES_AT_RELEASE
        self.assertEqual(kept, self.path.exists(), "a release deletes the file only where DELETES_AT_RELEASE says")
        self.assertFalse(file_lock.held_elsewhere(self.path))
        self.assertEqual(kept, self.path.exists(), "asking whether a lock is held creates nothing")
        file_lock.release(self.take(), self.path)

    def test_a_free_lock_is_answered_free_and_left_in_place(self) -> None:
        self.path.write_bytes(b"")
        self.assertFalse(file_lock.held_elsewhere(self.path))
        self.assertTrue(self.path.exists())
        file_lock.release(self.take(), self.path)

    def test_the_lock_of_a_holder_that_is_killed_is_released_by_the_operating_system(self) -> None:
        child = subprocess.Popen(
            [sys.executable, "-I", "-c", HOLDER, str(self.path)], stdout=subprocess.PIPE, text=True, encoding="utf-8"
        )
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        assert child.stdout is not None
        # Closed when the test ends, before the holder is killed and waited on, so no pipe is left for the collector.
        self.addCleanup(child.stdout.close)
        self.assertEqual("held", child.stdout.readline().strip())
        self.assertIsNone(file_lock.take(self.path))
        self.assertTrue(file_lock.held_elsewhere(self.path))
        child.kill()
        child.wait()
        deadline = time.monotonic() + RELEASE_SECONDS
        handle = file_lock.take(self.path)
        while handle is None and time.monotonic() < deadline:
            time.sleep(0.1)
            handle = file_lock.take(self.path)
        self.assertIsNotNone(handle, "the killed holder's lock was never released")
        assert handle is not None
        file_lock.release(handle, self.path)

    def test_a_lock_the_file_system_refuses_is_a_file_lock_error_and_closes_its_descriptor(self) -> None:
        opened: list[int] = []

        def open_file(path: Path) -> int:
            opened.append(file_lock.open_for_lock(path))
            return opened[-1]

        with (
            mock.patch.object(file_lock, "_lock", side_effect=OSError(errno.ENOLCK, "No locks available")),
            self.assertRaises(file_lock.FileLockError) as raised,
        ):
            file_lock.take(self.path, open_file)
        self.assertEqual((errno.ENOLCK, "No locks available"), (raised.exception.errno, raised.exception.strerror))
        with self.assertRaises(OSError):
            os.fstat(opened[0])
        with (
            mock.patch.object(file_lock, "_lock", side_effect=OSError(errno.ENOLCK, "No locks available")),
            self.assertRaises(file_lock.FileLockError),
        ):
            file_lock.held_elsewhere(self.path)

    def test_only_a_refusal_that_says_the_file_system_has_no_lock_is_unsupported(self) -> None:
        for number in (errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS):
            with self.subTest(errno=errno.errorcode[number]):
                self.assertTrue(file_lock.FileLockError(number, "unsupported").unsupported)
        for number in (errno.ENOLCK, errno.EIO, errno.EBADF, errno.EINVAL):
            with self.subTest(errno=errno.errorcode[number]):
                self.assertFalse(file_lock.FileLockError(number, "transient").unsupported)

    def test_a_refusal_step_names_the_caller_s_lock_and_place_in_the_one_text(self) -> None:
        # Pinned against literals: the deployer and the review lock end their refusals with this step.
        self.assertEqual(
            "the lock needs a folder on a file system that supports file locks, which some network and synced folders "
            "do not; keep the folder on a local disk",
            file_lock.refusal_step(file_lock.FileLockError(errno.ENOTSUP, "unsupported"), "the lock", "the folder"),
        )
        self.assertEqual(
            "a file system may refuse a lock this way for a moment, as when its lock table is full or its lock service "
            "does not answer; retry in a moment, and if it keeps refusing, keep the folder on a local disk",
            file_lock.refusal_step(file_lock.FileLockError(errno.ENOLCK, "transient"), "the lock", "the folder"),
        )

    def test_every_error_a_held_or_interrupted_lock_gives_reads_as_not_taken(self) -> None:
        for number in sorted(file_lock.HELD_ERRNOS | {errno.EINTR}):
            with (
                self.subTest(errno=errno.errorcode[number]),
                mock.patch.object(file_lock, "_lock", side_effect=OSError(number, "held")),
            ):
                self.assertIsNone(file_lock.take(self.path))
                self.assertTrue(file_lock.held_elsewhere(self.path))

    def test_a_folder_in_the_files_place_is_refused_by_held_elsewhere_naming_its_path(self) -> None:
        # Holds on every platform: a folder is no lock file, so the open that would read its lock is never made.
        self.path.mkdir()
        with self.assertRaises(OSError) as raised:
            file_lock.held_elsewhere(self.path)
        self.assertEqual(str(self.path), raised.exception.filename)
        self.assertEqual("it is not a regular file, so its lock is not tried", raised.exception.strerror)

    @unittest.skipIf(sys.platform == "win32", "Windows has no FIFO a folder can hold")
    def test_a_fifo_in_the_files_place_is_refused_by_held_elsewhere_and_never_opened(self) -> None:
        # Opening a FIFO blocks until another process opens its other end. A thread opens the writing end while the
        # test runs, which succeeds only while a reader holds it open, so an open fails the test rather than hanging.
        os.mkfifo(self.path)  # type: ignore[attr-defined, unused-ignore]  # POSIX only: the test skips Windows
        done, opened = threading.Event(), []

        def release() -> None:
            while not done.wait(0.2):
                try:
                    os.close(os.open(self.path, os.O_WRONLY | os.O_NONBLOCK))  # type: ignore[attr-defined, unused-ignore]  # POSIX only
                except OSError:
                    continue
                opened.append(self.path)

        releaser = threading.Thread(target=release, daemon=True)
        releaser.start()
        try:
            with self.assertRaises(OSError) as raised:
                file_lock.held_elsewhere(self.path)
        finally:
            done.set()
            releaser.join()
        self.assertEqual([], opened)
        self.assertEqual(str(self.path), raised.exception.filename)

    def assert_not_regular(self, raised: BaseException) -> None:
        """The refusal of anything but a regular file at the lock file's place, as held_elsewhere gives it."""
        assert isinstance(raised, OSError)
        self.assertEqual((errno.EINVAL, NOT_REGULAR, str(self.path)), (raised.errno, raised.strerror, raised.filename))

    @unittest.skipIf(sys.platform == "win32", POSIX_ONLY)
    def test_a_fifo_in_the_files_place_is_refused_by_take_by_its_kind_and_kept(self) -> None:
        # The deployer's own stat judges the place first, but a FIFO made after it reaches the open; macOS refused its
        # flock as a file system with no lock, whose callers then deleted the FIFO, and Linux locked it.
        os.mkfifo(self.path)  # type: ignore[attr-defined, unused-ignore]  # POSIX only: the test skips Windows
        with writers_opened(self.path), self.assertRaises(OSError) as raised:
            file_lock.take(self.path)
        self.assert_not_regular(raised.exception)
        self.assertTrue(stat.S_ISFIFO(self.path.lstat().st_mode))

    @unittest.skipIf(sys.platform == "win32", POSIX_ONLY)
    def test_a_socket_in_the_files_place_is_refused_by_take_by_its_kind_and_kept(self) -> None:
        # Its open refuses with the platform's own reason, ENXIO on Linux and EOPNOTSUPP on macOS, which named no kind.
        make_socket(self.path)
        with self.assertRaises(OSError) as raised:
            file_lock.take(self.path)
        self.assert_not_regular(raised.exception)
        self.assertTrue(stat.S_ISSOCK(self.path.lstat().st_mode))

    @unittest.skipIf(sys.platform == "win32", "Windows has no device a link in a folder can name")
    def test_a_link_to_a_device_in_the_files_place_is_refused_by_take_by_its_kind_and_kept(self) -> None:
        # Opened through the link, the lock was taken on the device.
        self.path.symlink_to(os.devnull)
        with self.assertRaises(OSError) as raised:
            file_lock.take(self.path)
        self.assert_not_regular(raised.exception)
        self.assertEqual(Path(os.devnull), self.path.readlink())

    @unittest.skipIf(sys.platform == "win32", POSIX_ONLY)
    def test_a_fifo_put_in_the_files_place_after_held_elsewhere_s_stat_is_refused_by_its_kind_and_kept(self) -> None:
        # The stat saw a regular file; the open then met a FIFO, and waited for a writer that may never come.
        self.path.write_bytes(b"")
        real_stat = Path.stat

        def swapped(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
            found = real_stat(path, follow_symlinks=follow_symlinks)
            if path == self.path and stat.S_ISREG(found.st_mode):
                path.unlink()
                os.mkfifo(path)  # type: ignore[attr-defined, unused-ignore]  # POSIX only: the test skips Windows
            return found

        with (
            mock.patch.object(Path, "stat", swapped),
            writers_opened(self.path),
            self.assertRaises(OSError) as raised,
        ):
            file_lock.held_elsewhere(self.path)
        self.assert_not_regular(raised.exception)
        self.assertTrue(stat.S_ISFIFO(self.path.lstat().st_mode))

    @unittest.skipIf(sys.platform == "win32", POSIX_ONLY)
    def test_what_replaces_the_file_after_take_s_stat_is_refused_by_its_kind_and_kept(self) -> None:
        # The stat before the open saw the regular file; what the open then met is judged by the open's failure or by
        # an fstat of what it opened, never locked: a FIFO opened at once, a socket the open refuses, and a device.
        # The swap waits for that stat, the first that follows a link: the exclusive create's look before it does
        # not, and a swap there would be refused by that stat instead, never reaching the open.
        replacements: dict[str, Callable[[Path], object]] = {
            "a FIFO": os.mkfifo,  # type: ignore[attr-defined, unused-ignore]  # POSIX only: the test skips Windows
            "a socket": make_socket,
            "a link to a device": lambda path: path.symlink_to(os.devnull),
        }
        real_stat = Path.stat
        for kind, replace in replacements.items():
            with self.subTest(kind):
                # A subtest that failed leaves its replacement, and a FIFO left there would block the write below.
                if os.path.lexists(self.path):
                    self.path.unlink()
                self.path.write_bytes(b"")

                def swapped(
                    path: Path, *, follow_symlinks: bool = True, replace: Callable[[Path], object] = replace
                ) -> os.stat_result:
                    found = real_stat(path, follow_symlinks=follow_symlinks)
                    if path == self.path and follow_symlinks and stat.S_ISREG(found.st_mode):
                        path.unlink()
                        replace(path)
                    return found

                with (
                    mock.patch.object(Path, "stat", swapped),
                    writers_opened(self.path),
                    self.assertRaises(OSError) as raised,
                ):
                    file_lock.take(self.path)
                self.assert_not_regular(raised.exception)
                self.assertFalse(stat.S_ISREG(self.path.lstat().st_mode))

    def test_an_open_that_fails_is_raised_as_it_came(self) -> None:
        missing = self.path.parent / "missing" / "resource.held"
        with self.assertRaises(FileNotFoundError):
            file_lock.take(missing)
        self.assertFalse(file_lock.held_elsewhere(missing))

    def opens(self, refusal: OSError | None = None) -> tuple[list[int], Callable[..., int]]:
        """An os.open for the lock file's own open, never the exclusive create, that raises refusal, or opens as the
        real one does and records each descriptor it gives."""
        real_open, opened = os.open, []

        def open_(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
            if Path(path) == self.path and not flags & os.O_EXCL:
                if refusal is not None:
                    raise refusal
                opened.append(real_open(path, flags, *args, **kwargs))
                return opened[-1]
            return real_open(path, flags, *args, **kwargs)

        return opened, open_

    def lock_calls(self) -> list[tuple[str, Callable[[], object]]]:
        return [
            ("take", lambda: file_lock.take(self.path)),
            ("held_elsewhere", lambda: file_lock.held_elsewhere(self.path)),
        ]

    def test_a_lock_file_already_there_is_opened_for_its_lock_s_access_and_never_waits(self) -> None:
        # take opens it readable and writable, held_elsewhere only readable, and neither waits on what it meets, as a
        # FIFO with no writer would make it, where the platform has a flag for that.
        access = os.O_RDONLY | os.O_WRONLY | os.O_RDWR
        nonblocking = getattr(os, "O_NONBLOCK", 0)
        for (name, call), mode in zip(self.lock_calls(), (os.O_RDWR, os.O_RDONLY), strict=True):
            self.path.write_bytes(b"")  # take's release deletes it
            with self.subTest(name), mock.patch.object(os, "open", wraps=os.open) as opens:
                handle = call()
            if name == "take":
                assert isinstance(handle, int)
                file_lock.release(handle, self.path)
            flags = [
                opened.args[1]
                for opened in opens.call_args_list
                if Path(opened.args[0]) == self.path and not opened.args[1] & os.O_EXCL
            ]
            self.assertEqual([(mode, nonblocking)], [(each & access, each & nonblocking) for each in flags])

    def test_an_open_that_refuses_a_regular_file_is_raised_as_it_came_not_as_its_kind(self) -> None:
        # The stat after a failed open finds a regular file, so the open's own reason stands: the file is no FIFO or
        # socket, and a refusal by its kind would send the user after the wrong cause.
        self.path.write_bytes(b"")
        for name, call in self.lock_calls():
            with self.subTest(name):
                refusal = PermissionError(errno.EACCES, "Permission denied", str(self.path))
                _, open_ = self.opens(refusal)
                with mock.patch.object(os, "open", open_), self.assertRaises(OSError) as raised:
                    call()
                self.assertIs(refusal, raised.exception)
                self.assertEqual(b"", self.path.read_bytes())

    def test_an_open_that_fails_where_the_stat_after_it_fails_too_is_raised_as_it_came(self) -> None:
        # The stat that would judge the place's kind cannot, so nothing is known of it but the open's own reason.
        self.path.write_bytes(b"")
        for name, call in self.lock_calls():
            with self.subTest(name):
                self.assert_open_error_kept_where_the_stat_after_it_fails(call)

    def assert_open_error_kept_where_the_stat_after_it_fails(self, call: Callable[[], object]) -> None:
        refusal = PermissionError(errno.EACCES, "Permission denied", str(self.path))
        _, open_ = self.opens(refusal)
        real_stat, failed = Path.stat, []

        def open_and_note(*args: Any, **kwargs: Any) -> int:
            failed.append(True)
            return open_(*args, **kwargs)

        def stat_(path: Path, *args: Any, **kwargs: Any) -> os.stat_result:
            if failed and path == self.path:
                raise OSError(errno.EIO, "Input/output error", str(path))
            return real_stat(path, *args, **kwargs)

        with (
            mock.patch.object(os, "open", open_and_note),
            mock.patch.object(Path, "stat", stat_),
            self.assertRaises(OSError) as raised,
        ):
            call()
        self.assertIs(refusal, raised.exception)

    def test_an_fstat_that_fails_is_raised_as_it_came_and_closes_what_the_open_found(self) -> None:
        self.path.write_bytes(b"")
        for name, call in self.lock_calls():
            with self.subTest(name):
                self.assert_fstat_error_raised_and_descriptor_closed(call)

    def assert_fstat_error_raised_and_descriptor_closed(self, call: Callable[[], object]) -> None:
        opened, open_ = self.opens()
        refusal = OSError(errno.EIO, "Input/output error")
        real_fstat, real_close, closed = os.fstat, os.close, []

        def fstat_(descriptor: int) -> os.stat_result:
            if descriptor in opened:
                raise refusal
            return real_fstat(descriptor)

        def close_(descriptor: int) -> None:
            closed.append(descriptor)
            real_close(descriptor)

        with (
            mock.patch.object(os, "open", open_),
            mock.patch.object(os, "fstat", fstat_),
            mock.patch.object(os, "close", close_),
            self.assertRaises(OSError) as raised,
        ):
            call()
        for descriptor in set(opened) - set(closed):  # one the opener left open, which the assertion below names
            with contextlib.suppress(OSError):
                real_close(descriptor)
        self.assertIs(refusal, raised.exception)
        self.assertEqual(1, len(opened))
        self.assertEqual(opened, closed)

    def require_links(self) -> None:
        """Skip where no symbolic link can be made, as Windows without a privilege or developer mode: the link cases
        run on every platform that makes one, Windows included, whose exclusive create follows a link, so the lock's
        create looks for an entry first and checks after that the file it made is the path's own (atomic_file's
        `create_exclusive`)."""
        probe = self.path.parent / "probe"
        try:
            probe.symlink_to(self.path.parent / "missing")
        except (OSError, NotImplementedError) as unsupported:
            self.skipTest(f"this platform makes no symbolic link here: {unsupported}")
        probe.unlink()

    def test_a_link_to_nothing_in_the_files_place_is_refused_and_its_target_never_created(self) -> None:
        self.require_links()
        target = self.path.parent / "elsewhere"
        self.path.symlink_to(target)
        with self.assertRaises(FileExistsError) as raised:
            file_lock.take(self.path)
        self.assertEqual(str(self.path), raised.exception.filename)
        self.assertIn("a symbolic link to nothing is in the lock file's place; remove it", str(raised.exception))
        self.assertFalse(os.path.lexists(target))
        self.assertTrue(self.path.is_symlink())

    def test_a_link_to_nothing_in_the_files_place_is_refused_by_held_elsewhere_as_by_take(self) -> None:
        self.require_links()
        # A preview of a take asks held_elsewhere, so the link take refuses is refused there too, never read as free.
        target = self.path.parent / "elsewhere"
        self.path.symlink_to(target)
        with self.assertRaises(FileExistsError) as raised:
            file_lock.held_elsewhere(self.path)
        self.assertEqual(errno.EEXIST, raised.exception.errno)
        self.assertEqual(str(self.path), raised.exception.filename)
        self.assertEqual("a symbolic link to nothing is in the lock file's place; remove it", raised.exception.strerror)
        self.assertFalse(os.path.lexists(target))
        self.assertTrue(self.path.is_symlink())

    def test_a_lock_file_another_taker_makes_after_the_open_found_none_is_waited_on_not_refused_as_a_link(self) -> None:
        # The open of the file already there finds nothing, as when a release deletes it, and another taker makes and
        # holds its own lock file before the open asks why: no link is there, so the open tries again and finds that
        # file held, the answer a take gives for any other holder.
        handle = self.take()
        self.addCleanup(file_lock.release, handle, self.path)
        real_open = os.open
        missed: list[Path] = []

        def opened(place: Any, flags: int, mode: int = 0o777) -> int:
            if Path(place) == self.path and not flags & os.O_CREAT and not missed:
                missed.append(self.path)
                raise FileNotFoundError(errno.ENOENT, "deleted by a release", str(place))
            return real_open(place, flags, mode)

        with mock.patch.object(os, "open", opened):
            self.assertIsNone(file_lock.take(self.path))
        self.assertEqual([self.path], missed)
        self.assertTrue(self.path.is_file(), "the other taker's file stays")

    def test_a_lock_file_another_taker_makes_after_the_stat_found_none_is_held_elsewhere_not_a_link(self) -> None:
        # held_elsewhere's stat finds nothing, and another taker makes and holds its lock file before it asks why: no
        # link is there, so it looks again and answers that the lock is held.
        handle = self.take()
        self.addCleanup(file_lock.release, handle, self.path)
        real_stat = Path.stat
        missed: list[Path] = []

        def looked(place: Path, *, follow_symlinks: bool = True) -> os.stat_result:
            if place == self.path and follow_symlinks and not missed:
                missed.append(place)
                raise FileNotFoundError(errno.ENOENT, "deleted by a release", str(place))
            return real_stat(place, follow_symlinks=follow_symlinks)

        with mock.patch.object(Path, "stat", looked):
            self.assertTrue(file_lock.held_elsewhere(self.path))
        self.assertEqual([self.path], missed)

    def test_a_place_that_stays_empty_after_the_stat_found_none_is_free_and_a_file_that_comes_and_goes_is_raised(
        self,
    ) -> None:
        self.assertFalse(file_lock.held_elsewhere(self.path))
        # A file there at every look and gone at every stat is no link: once the attempts are spent, the stat's own
        # FileNotFoundError is raised, never the link's refusal.
        self.path.write_bytes(b"")

        stats: list[Path] = []

        def looked(place: Path, *, follow_symlinks: bool = True) -> os.stat_result:
            stats.append(place)
            raise FileNotFoundError(errno.ENOENT, "deleted by a release", str(place))

        with mock.patch.object(Path, "stat", looked), self.assertRaises(FileNotFoundError) as raised:
            file_lock.held_elsewhere(self.path)
        self.assertNotIsInstance(raised.exception, FileExistsError)
        self.assertEqual("deleted by a release", raised.exception.strerror)
        # The attempts are pinned as a literal, never through OPEN_ATTEMPTS, so a change to the count is seen.
        self.assertEqual([self.path] * 3, stats, "the stat before the open is made once for each attempt")

    def test_a_link_put_in_the_files_place_after_the_look_is_refused_and_what_the_create_made_removed(self) -> None:
        self.require_links()
        # Windows' exclusive create follows a link, so a link put in the file's place between the create's look and
        # the create itself has the file made where it leads. That is emulated here on every platform: the look finds
        # nothing, and the create goes through the link. The check after the create finds the file is not the path's
        # own, removes it, and the open refuses the link as it refuses one already there.
        target = self.path.parent / "elsewhere"
        self.path.symlink_to(target)
        real_open, real_occupied = os.open, file_presence.is_occupied
        looks: list[Path] = []

        def look(place: Path) -> bool:
            looks.append(place)
            return False if len(looks) == 1 else real_occupied(place)

        def create(opened: Any, flags: int, mode: int = 0o777) -> int:
            if Path(opened) == self.path and flags & os.O_EXCL:
                return real_open(target, flags, mode)
            return real_open(opened, flags, mode)

        with (
            mock.patch("atomic_file.is_occupied", look),
            mock.patch.object(os, "open", create),
            self.assertRaises(FileExistsError) as raised,
        ):
            file_lock.open_for_lock(self.path)
        self.assertEqual(str(self.path), raised.exception.filename)
        self.assertEqual("a symbolic link to nothing is in the lock file's place; remove it", raised.exception.strerror)
        self.assertFalse(os.path.lexists(target), "the file made where the link led is removed")
        self.assertGreaterEqual(len(looks), 2, "the create looked first, and its removal looked where the link led")
        self.assertTrue(self.path.is_symlink(), "the link is left in place")

    def test_a_file_already_there_is_opened_as_it_is(self) -> None:
        self.path.write_bytes(b"kept")
        before = self.path.stat()
        handle = self.take()
        self.addCleanup(file_lock.release, handle, self.path)
        # Read through another open, as a backup would: the descriptor's own position is the byte Windows locks.
        self.assertEqual(b"kept", self.path.read_bytes())
        self.assertEqual((before.st_dev, before.st_ino), (os.fstat(handle).st_dev, os.fstat(handle).st_ino))

    def test_a_file_a_release_deletes_between_the_create_and_the_open_is_created_again(self) -> None:
        real_open = os.open
        refusals = [FileExistsError(errno.EEXIST, "exists"), FileNotFoundError(errno.ENOENT, "gone")]

        def opened(path: Path, flags: int, mode: int = 0o777) -> int:
            if refusals:
                raise refusals.pop(0)
            return real_open(path, flags, mode)

        with mock.patch.object(os, "open", side_effect=opened) as calls:
            descriptor = file_lock.open_for_lock(self.path)
        os.close(descriptor)
        self.assertEqual(3, calls.call_count)
        self.assertTrue(calls.call_args.args[1] & os.O_EXCL, "the file is created again, exclusively")
        self.assertTrue(self.path.is_file())

    @unittest.skipIf(sys.platform == "win32", "Windows deletes no file another handle holds open")
    def test_another_takers_lock_file_put_in_place_before_the_check_is_never_removed(self) -> None:
        # A release deletes the file this create made before its check looks, and another taker creates its own lock
        # file there: the check's clean-up removes only the file this create made, so the other taker's stays, and
        # the open then opens it, where its lock is contended as any other holder's.
        real_lstat = Path.lstat
        theirs: list[os.stat_result] = []

        def look(path: Path) -> os.stat_result:
            if path == self.path and not theirs:
                self.path.unlink()
                self.path.write_bytes(b"")
                theirs.append(real_lstat(self.path))
                raise FileNotFoundError(errno.ENOENT, "deleted by a release", str(path))
            return real_lstat(path)

        with mock.patch.object(Path, "lstat", look):
            descriptor = file_lock.open_for_lock(self.path)
        self.addCleanup(os.close, descriptor)
        self.assertTrue(os.path.samestat(theirs[0], self.path.lstat()), "the other taker's lock file is never removed")
        self.assertTrue(os.path.samestat(theirs[0], os.fstat(descriptor)), "the open opens the other taker's file")

    @unittest.skipIf(sys.platform == "win32", "Windows deletes no file another handle holds open")
    def test_a_file_a_release_deletes_before_its_create_is_checked_is_created_again(self) -> None:
        # The create checks that the file it made is the one at the path; a release may delete it before the check,
        # and the open then tries again, as it does when a release deletes the file between the create and the open.
        real_open, real_fstat = os.open, os.fstat
        creates: list[int] = []

        def opened(path: Path, flags: int, mode: int = 0o777) -> int:
            descriptor = real_open(path, flags, mode)
            if flags & os.O_EXCL:
                creates.append(descriptor)
            return descriptor

        def checked(descriptor: int) -> os.stat_result:
            if creates == [descriptor]:
                self.path.unlink()
            return real_fstat(descriptor)

        with mock.patch.object(os, "open", opened), mock.patch.object(os, "fstat", checked):
            descriptor = file_lock.open_for_lock(self.path)
        self.addCleanup(os.close, descriptor)
        self.assertEqual(2, len(creates), "the file is created again, exclusively")
        named, held = self.path.stat(), os.fstat(descriptor)
        self.assertEqual((named.st_dev, named.st_ino), (held.st_dev, held.st_ino))

    def test_an_open_that_meets_a_release_every_time_raises_its_last_not_found(self) -> None:
        def opened(path: Path, flags: int, mode: int = 0o777) -> int:
            if flags & os.O_EXCL:
                raise FileExistsError(errno.EEXIST, "exists", str(path))
            raise FileNotFoundError(errno.ENOENT, "gone", str(path))

        # The file stands for the create's look and the stat before each open, so the create finds it there without
        # an open, and every open of it meets the release that deleted it after.
        self.path.write_bytes(b"")
        with mock.patch.object(os, "open", side_effect=opened) as calls, self.assertRaises(FileNotFoundError):
            file_lock.open_for_lock(self.path)
        self.assertEqual(file_lock.OPEN_ATTEMPTS, calls.call_count)
        self.assertFalse(any(call.args[1] & os.O_EXCL for call in calls.call_args_list))
        self.assertEqual(b"", self.path.read_bytes())

    def test_a_create_that_finds_no_folder_every_time_is_tried_three_times_and_raises_its_not_found(self) -> None:
        missing = self.path.parent / "missing" / "resource.held"
        with (
            mock.patch.object(atomic_file, "create_exclusive", wraps=atomic_file.create_exclusive) as creates,
            mock.patch.object(os, "open", wraps=os.open) as opens,
            self.assertRaises(FileNotFoundError),
        ):
            file_lock.open_for_lock(missing)
        # The attempts are pinned as a literal, never through OPEN_ATTEMPTS, so a change to the count is seen.
        self.assertEqual(3, creates.call_count, "the create is tried once for each attempt")
        self.assertEqual(3, opens.call_count, "nothing but the creates opens, since no file is there to open")
        self.assertFalse(os.path.lexists(missing.parent))

    def test_a_release_whose_deletion_or_unlock_fails_still_lets_the_lock_go(self) -> None:
        handle = self.take()

        def refused(path: Path) -> None:
            raise PermissionError(errno.EACCES, "Access is denied", str(path))

        with mock.patch.object(file_lock, "_unlock", side_effect=OSError(errno.EBADF, "bad")):
            file_lock.release(handle, self.path, refused)
        self.assertTrue(self.path.exists(), "a file that cannot be deleted stays for the next holder")
        with self.assertRaises(OSError):
            os.fstat(handle)
        file_lock.release(self.take(), self.path)
        self.assertEqual(not file_lock.DELETES_AT_RELEASE, self.path.exists())

    @unittest.skipIf(sys.platform == "win32", "Windows deletes no file another handle holds open")
    def test_a_waiter_that_locks_the_file_a_release_deleted_does_not_hold_the_lock(self) -> None:
        holder = self.take()

        def open_then_release(path: Path) -> int:
            descriptor = file_lock.open_for_lock(path)
            file_lock.release(holder, path)  # deletes the file this waiter holds open
            return descriptor

        self.assertIsNone(file_lock.take(self.path, open_then_release))
        file_lock.release(self.take(), self.path)

    @unittest.skipIf(sys.platform != "win32", "only Windows refuses to delete a file another handle holds open")
    def test_a_waiter_holding_the_file_open_keeps_it_through_a_release_and_takes_its_lock(self) -> None:
        holder = self.take()

        def open_then_release(path: Path) -> int:
            descriptor = file_lock.open_for_lock(path)
            file_lock.release(holder, path)  # leaves the file this waiter holds open
            return descriptor

        handle = file_lock.take(self.path, open_then_release)
        self.assertIsNotNone(handle)
        assert handle is not None
        self.assertTrue(self.path.exists())
        file_lock.release(handle, self.path)
        self.assertTrue(self.path.exists(), "a release on Windows keeps the file for the next taker")

    def test_a_release_that_deletes_nothing_still_lets_the_lock_go_and_never_calls_remove(self) -> None:
        holder = self.take()
        remove = mock.Mock()
        with mock.patch.object(file_lock, "DELETES_AT_RELEASE", False):
            file_lock.release(holder, self.path, remove)
        remove.assert_not_called()
        self.assertTrue(self.path.is_file(), "the lock file stays for the next taker")
        with self.assertRaises(OSError):
            os.fstat(holder)
        self.assertFalse(file_lock.held_elsewhere(self.path))
        handle = file_lock.take(self.path)
        self.assertIsNotNone(handle, "the next taker takes the file as it is")
        assert handle is not None
        file_lock.release(handle, self.path)

    def test_a_release_that_deletes_removes_the_file_through_remove_and_lets_the_lock_go(self) -> None:
        holder = self.take()
        remove = mock.Mock()
        with mock.patch.object(file_lock, "DELETES_AT_RELEASE", True):
            file_lock.release(holder, self.path, remove)
        remove.assert_called_once_with(self.path)
        with self.assertRaises(OSError):
            os.fstat(holder)
        self.assertFalse(file_lock.held_elsewhere(self.path))

    def test_only_windows_keeps_the_lock_file_at_release(self) -> None:
        self.assertEqual(sys.platform != "win32", file_lock.DELETES_AT_RELEASE)

    @unittest.skipIf(sys.platform != "win32", "only Windows leaves a deleted name another handle holds open in place")
    def test_a_release_while_another_handle_reads_the_file_s_attributes_leaves_the_lock_free_to_take(self) -> None:
        # A stat, an antivirus, or an indexer holds such a handle. A release that deleted the file then left its name
        # delete-pending until that handle closed, and every open of it failed with ERROR_ACCESS_DENIED meanwhile.
        holder = self.take()
        with attributes_open(self.path):
            file_lock.release(holder, self.path)
            handle = file_lock.take(self.path)
        self.assertIsNotNone(handle)
        assert handle is not None
        file_lock.release(handle, self.path)


# Read before any test patches sys.platform: OSError's own constructor follows the platform it runs on.
RUNS_ON_WINDOWS = sys.platform == "win32"
# CreateFileW's INVALID_HANDLE_VALUE, (HANDLE)-1, as its HANDLE restype returns it: every bit of a pointer set.
INVALID_HANDLE = (1 << (8 * struct.calcsize("P"))) - 1


class OpenSharedOnWindowsTests(unittest.TestCase):
    """open_shared's Windows path, run on every platform with kernel32, its error readers, and msvcrt injected."""

    @override
    def setUp(self) -> None:
        self.path = Path(tempfile.gettempdir()) / "owner.json"
        self.closed: list[object] = []
        self.handle: object = 7
        kernel32 = SimpleNamespace(CreateFileW=self.create_file, CloseHandle=self.closed.append)
        self.msvcrt = mock.Mock()
        self.last_error = mock.Mock(return_value=32)
        self.error_text = mock.Mock(return_value="The file is in use.")
        for patcher in (
            mock.patch.object(sys, "platform", "win32"),
            mock.patch.object(file_lock, "msvcrt", self.msvcrt, create=True),
            mock.patch.object(ctypes_bindings, "kernel32", return_value=kernel32),
            mock.patch.object(ctypes_bindings, "last_error", self.last_error),
            mock.patch.object(ctypes_bindings, "error_text", self.error_text),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def create_file(self, *arguments: object) -> object:
        self.opened = arguments
        return self.handle

    def test_a_handle_create_file_refuses_raises_its_last_error_for_the_path(self) -> None:
        for refused in (None, INVALID_HANDLE):
            with self.subTest(handle=refused):
                self.handle = refused
                with self.assertRaises(OSError) as caught:
                    file_lock.open_shared(self.path)
                if RUNS_ON_WINDOWS:
                    # Windows reads the fourth argument as the Windows error and maps it: a sharing violation, 32,
                    # is EACCES, so the error is a PermissionError.
                    self.assertIsInstance(caught.exception, PermissionError)
                    self.assertEqual(errno.EACCES, caught.exception.errno)
                    self.assertEqual(32, getattr(caught.exception, "winerror", None))
                else:
                    self.assertIsNone(caught.exception.errno)
                self.assertEqual("The file is in use.", caught.exception.strerror)
                self.assertEqual(str(self.path), caught.exception.filename)
                self.last_error.assert_called_with("CreateFileW")
                self.error_text.assert_called_with(32)
                self.msvcrt.open_osfhandle.assert_not_called()
                self.assertEqual([], self.closed)

    def test_the_file_is_opened_for_reading_shared_with_deletion(self) -> None:
        self.msvcrt.open_osfhandle.side_effect = OSError(errno.EMFILE, "Too many open files")
        with self.assertRaises(OSError):
            file_lock.open_shared(self.path)
        self.assertEqual((str(self.path), 0x80000000, 0x7, None, 3, 0x80, None), self.opened)
        self.last_error.assert_not_called()

    def test_a_handle_no_descriptor_takes_is_closed_and_the_error_raised(self) -> None:
        refused = OSError(errno.EMFILE, "Too many open files")
        self.msvcrt.open_osfhandle.side_effect = refused
        with self.assertRaises(OSError) as caught:
            file_lock.open_shared(self.path)
        self.assertIs(refused, caught.exception)
        self.msvcrt.open_osfhandle.assert_called_once_with(7, os.O_RDONLY)
        self.assertEqual([7], self.closed)
