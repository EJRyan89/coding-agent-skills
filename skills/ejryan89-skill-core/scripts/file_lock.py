"""The one lock the operating system holds for the process that takes it, and releases when that process ends.

A lock judged by its holder's process identity can be reclaimed only by moving or deleting what the judge saw, and no
filesystem step deletes a path only while it still holds what was judged, so two reclaimers can each take a lock the
other made. A lock the operating system holds needs no reclaim: it ends with its holder, however the holder ends.

The lock is `fcntl.flock` on Linux and macOS, which holds it per open file, so a second open in the same process, or
another thread's, is refused too, and on Windows `msvcrt.locking` of one byte far past the file's end, held per
handle. Windows refuses every other handle a read of a byte it locks, so a lock on the file's content would stop a
backup, an indexer, or a sync client reading the file; past its end there is nothing to read.
`lockf` would not serve, since it drops every lock a process holds on a file when any of its handles to the file
closes. A descriptor Python opens is never inherited, so no process the holder starts holds the lock after it ends.

`take` opens the file, creating it but never through a symbolic link to nothing, on Windows too, whose exclusive create
follows a link (`open_for_lock`), and takes the lock without waiting; it answers None while another holds it, or when a
signal interrupted the attempt, and raises `FileLockError` when the file system refuses the lock itself. A refusal is
`unsupported` only when its reason says the file system offers no lock at all, as a mount without lock support does; any
other, such as a lock table that is full or a lock service that does not answer, may come while another process holds
the lock, so the file is no one's to delete only after an unsupported refusal, and `refusal_step` gives every caller's
refusal the one step for each. On Linux and macOS `release` deletes the file and lets the lock go, so a run leaves
nothing behind; a waiter may hold a descriptor of the file a release deleted and then take the lock of that deleted
file, so `take` keeps a lock only while its path still names the file it locked. On Windows `release` lets the lock go
and leaves the file (`DELETES_AT_RELEASE`): a name another handle holds open, even one opened only to read its
attributes, as a stat, an antivirus, or an indexer opens one, is not deleted at once but left pending until that
handle closes, and every open of it meanwhile is refused as access denied, so a deletion would refuse the next taker.

`open_shared` reads a file beside a lock, such as one naming its holder, without keeping the holder from removing it.
"""

from __future__ import annotations

import contextlib
import errno
import os
import stat
import sys
from collections.abc import Callable
from pathlib import Path
from typing import IO

import atomic_file
import ctypes_bindings
import file_presence
import link_probe

# The errors a lock attempt gives when another holds the lock: msvcrt.locking sets EACCES, or EDEADLOCK, which its
# blocking form gives after its retries; flock gives EWOULDBLOCK, which is EAGAIN on Linux and macOS.
if sys.platform == "win32":
    import msvcrt

    HELD_ERRNOS = frozenset({errno.EACCES, errno.EDEADLOCK})
    # A release leaves the file: its deletion would leave the name pending while another handle holds it, refusing
    # every open of it, and the lock is the locked byte, never the file's presence.
    DELETES_AT_RELEASE = False
else:
    import fcntl

    HELD_ERRNOS = frozenset({errno.EWOULDBLOCK, errno.EAGAIN})
    DELETES_AT_RELEASE = True
# A lock attempt a signal interrupted, which takes nothing, so it is tried again as one another holds is.
RETRY_ERRNOS = frozenset({errno.EINTR})
# The errors that say the file system offers no lock at all, so no process can hold the file's lock.
UNSUPPORTED_ERRNOS = frozenset({errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS})


# The byte Windows locks: past the end of the empty file, within the offsets every Windows file system takes.
LOCKED_OFFSET = 2**30


class FileLockError(OSError):
    """The file system refused the lock itself, rather than another process holding it."""

    @property
    def unsupported(self) -> bool:
        """Whether the reason says the file system offers no lock at all, so no process holds this file's lock; any
        other refusal may come while another process holds it."""
        return self.errno in UNSUPPORTED_ERRNOS


def refusal_step(error: FileLockError, subject: str, place: str) -> str:
    """The step a refusal of the lock ends with, as a clause with no capital or full stop, for the caller to place:
    for a file system that offers no lock at all, that `subject` needs one that does, and for any other refusal, such
    as of a lock table that is full or a lock service that does not answer, which may pass, to retry. Each ends by
    naming `place`, what the caller's user keeps on a local disk."""
    if error.unsupported:
        return (
            f"{subject} needs a folder on a file system that supports file locks, which some network and synced "
            f"folders do not; keep {place} on a local disk"
        )
    return (
        "a file system may refuse a lock this way for a moment, as when its lock table is full or its lock service "
        f"does not answer; retry in a moment, and if it keeps refusing, keep {place} on a local disk"
    )


def _link_to_nothing(path: Path) -> FileExistsError:
    """The refusal of a symbolic link to nothing in the lock file's place, naming the path: `open_for_lock` refuses to
    create through it, and `held_elsewhere` refuses it as that open would, so a preview never reads it as free."""
    return FileExistsError(errno.EEXIST, "a symbolic link to nothing is in the lock file's place; remove it", str(path))


# The open's flag that returns at once from a FIFO rather than waiting for its other end, where the platform has one,
# so what was opened can be judged; a regular file's reads and locks ignore it. Windows has neither the flag nor a FIFO
# a folder can hold.
NONBLOCKING = getattr(os, "O_NONBLOCK", 0)


def _not_regular(path: Path) -> OSError:
    """The refusal of anything but a regular file in the lock file's place, naming the path: no `take` made it, and a
    FIFO, a socket, or a device it leads to holds no lock of this one's kind."""
    return OSError(errno.EINVAL, "it is not a regular file, so its lock is not tried", str(path))


def _open_regular(path: Path, flags: int) -> int:
    """Open the regular file at `path` with `flags`, as a stat that follows a link finds it: anything else is refused
    with `_not_regular` before it is opened. What replaces the file between that stat and the open is judged by an
    fstat of what the open found, which never waits on a FIFO, and is closed and refused the same way. A socket refuses
    the open itself, with its platform's reason, so an open that fails where a stat then finds anything but a regular
    file is refused the same way; any other failure, a stat's or an open's, is raised as it came."""
    if not stat.S_ISREG(path.stat().st_mode):
        raise _not_regular(path)
    try:
        descriptor = os.open(path, flags | NONBLOCKING)
    except FileNotFoundError:
        raise
    except OSError as exc:
        try:
            regular = stat.S_ISREG(path.stat().st_mode)
        except OSError:
            raise exc from None
        if regular:
            raise
        raise _not_regular(path) from exc
    try:
        regular = stat.S_ISREG(os.fstat(descriptor).st_mode)
    except BaseException:
        os.close(descriptor)
        raise
    if not regular:
        os.close(descriptor)
        raise _not_regular(path)
    return descriptor


# How many times `open_for_lock` tries the exclusive create and the open of a file already there, while a release
# deletes the file between the two, and `held_elsewhere` its stat and open of a file another taker makes meanwhile.
OPEN_ATTEMPTS = 3


def _own_entry(path: Path) -> os.stat_result | None:
    """What stands at `path` itself, never followed through a link: None when nothing is, and the lstat's OSError when
    it cannot tell. Asked where an open or a stat that follows a link found nothing, so a link to nothing is refused
    as one only while link_probe finds a link there, and a lock file another taker made since is no link."""
    try:
        return os.lstat(path)
    except file_presence.ABSENT:
        return None


def _is_link(path: Path, entry: os.stat_result | None) -> bool:
    return entry is not None and link_probe.is_link_or_junction(path, entry)


def open_for_lock(path: Path) -> int:
    """Open `path` for locking, readable and writable by its owner only: created when nothing is there, and opened as
    it is when a file is, but never through a symbolic link to nothing, which a `FileExistsError` naming the path
    refuses, so the open never creates the file such a link leads to.

    The create is atomic_file's `create_exclusive`, which looks for any entry first and checks after that the file it
    made is the path's own, since Windows' exclusive create follows a link; a file already there is opened without
    creating, which a link to nothing fails as not found. A release on Linux or macOS may delete the file between the
    two, or between the create and its check, so they are tried again, and the last `FileNotFoundError` is raised
    when every attempt met that, as one for a folder that is not there does.

    A file already there is opened only while a stat finds a regular file, and kept only while an fstat of what was
    opened does too (`_open_regular`), and the open never waits on a FIFO: a FIFO, a socket, or a link to a device in
    the file's place, there before the open or put there since, is refused with the OSError `held_elsewhere` gives,
    never locked, and left as it is."""
    attempt = 1
    while True:
        try:
            return atomic_file.create_exclusive(path, os.O_RDWR)
        except FileExistsError:
            pass
        except FileNotFoundError:
            if attempt == OPEN_ATTEMPTS:
                raise
            attempt += 1
            continue
        try:
            return _open_regular(path, os.O_RDWR)
        except FileNotFoundError:
            if _is_link(path, _own_entry(path)):
                raise _link_to_nothing(path) from None
            if attempt == OPEN_ATTEMPTS:
                raise
        attempt += 1


def _lock(descriptor: int) -> None:
    if sys.platform == "win32":
        os.lseek(descriptor, LOCKED_OFFSET, os.SEEK_SET)
        msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
    else:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(descriptor: int) -> None:
    if sys.platform == "win32":
        os.lseek(descriptor, LOCKED_OFFSET, os.SEEK_SET)
        msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
    else:
        fcntl.flock(descriptor, fcntl.LOCK_UN)


def try_lock(descriptor: int) -> bool:
    """Take the lock of an open file without waiting: True when taken, False while another holds it or when a
    signal interrupted the attempt, and a `FileLockError` with the platform's reason when the file system refuses the
    lock."""
    try:
        _lock(descriptor)
    except OSError as exc:
        if exc.errno in HELD_ERRNOS or exc.errno in RETRY_ERRNOS:
            return False
        raise FileLockError(exc.errno, exc.strerror or str(exc)) from exc
    return True


def _names(descriptor: int, path: Path) -> bool:
    """Whether `path` still names the file open at `descriptor`."""
    try:
        named = path.stat()
    except FileNotFoundError:
        return False
    held = os.fstat(descriptor)
    return (named.st_dev, named.st_ino) == (held.st_dev, held.st_ino)


def take(path: Path, open_file: Callable[[Path], int] = open_for_lock) -> int | None:
    """Open `path` through `open_file`, creating it, and take its lock without waiting: the open descriptor, which
    holds the lock until `release`, or None while another process holds it or, on Linux and macOS, a release deleted
    the file meanwhile.

    The OSError of the open is raised as it came, and a `FileLockError` when the file system refuses the lock.
    """
    descriptor = open_file(path)
    try:
        if try_lock(descriptor):
            if _names(descriptor, path):
                return descriptor
            _unlock(descriptor)
    except BaseException:
        os.close(descriptor)
        raise
    os.close(descriptor)
    return None


def release(descriptor: int, path: Path, remove: Callable[[Path], None] = os.unlink) -> None:
    """Let the lock taken at `descriptor` go, closing it, and on Linux and macOS first delete `path` through `remove`.
    On Windows `remove` is never called and the file stays for the next taker, who takes it as it is
    (`DELETES_AT_RELEASE`).

    A file that cannot be deleted stays for the next holder, who takes and deletes it, so a failed deletion is not
    raised; nor is a failed unlock, since closing the descriptor ends the lock all the same.
    """
    if not DELETES_AT_RELEASE:
        _let_go(descriptor)
        return
    try:
        with contextlib.suppress(OSError):
            remove(path)
    finally:
        _let_go(descriptor)


def _let_go(descriptor: int) -> None:
    try:
        with contextlib.suppress(OSError):
            _unlock(descriptor)
    finally:
        with contextlib.suppress(OSError):
            os.close(descriptor)


def held_elsewhere(path: Path) -> bool:
    """Whether another open of the file at `path` holds its lock, one in this process included, creating nothing:
    False when nothing is there, and a symbolic link to nothing refused with the `FileExistsError` `open_for_lock`
    gives it, since a `take` refuses that link rather than finding the lock free.

    The lock is taken and let go at once when it is free, so a process that tries it meanwhile is refused for that
    moment. The OSError of the open is raised as it came, and a `FileLockError` when the file system refuses the lock.
    Anything at `path` but a regular file, as the stat that follows a link finds it, is refused with an OSError naming
    the path before any open, as `open_for_lock` refuses it (`_open_regular`): it is no file a `take` made, and opening
    a FIFO blocks until another process opens its other end. What replaces the file between the stat and the open is
    refused by an fstat of what the open found, which never waits on a FIFO.

    A stat or open that finds nothing is answered by what stands at `path` itself: nothing is a free lock, a link is the
    link to nothing refused, and a file another taker made since is looked at again, as `open_for_lock` tries again,
    so its lock is answered as any other holder's; once the attempts are spent, the last FileNotFoundError is raised.
    """
    attempt = 1
    while True:
        try:
            descriptor = _open_regular(path, os.O_RDONLY)
        except FileNotFoundError:
            entry = _own_entry(path)
            if entry is None:
                return False
            if _is_link(path, entry):
                raise _link_to_nothing(path) from None
            if attempt == OPEN_ATTEMPTS:
                raise
            attempt += 1
            continue
        try:
            if not try_lock(descriptor):
                return True
            _unlock(descriptor)
            return False
        finally:
            os.close(descriptor)


def open_shared(path: Path) -> IO[bytes]:
    """Open a file for reading through a handle that lets other processes delete or rename it meanwhile, as open()'s
    does not on Windows, so a process waiting for another to remove a file may read it. The reader still reads what it
    opened once the file is gone."""
    if sys.platform == "win32":
        kernel32 = ctypes_bindings.kernel32()
        generic_read = 0x80000000
        share_read_write_delete = 0x1 | 0x2 | 0x4
        open_existing = 3
        normal = 0x80
        handle = kernel32.CreateFileW(
            str(path), generic_read, share_read_write_delete, None, open_existing, normal, None
        )
        if handle is None or handle == ctypes_bindings.INVALID_HANDLE_VALUE:
            code = ctypes_bindings.last_error("CreateFileW")
            raise OSError(None, ctypes_bindings.error_text(code), str(path), code)
        try:
            descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY)
        except OSError:
            kernel32.CloseHandle(handle)
            raise
        return os.fdopen(descriptor, "rb")
    return path.open("rb")
