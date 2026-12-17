"""Every mutating filesystem operation the deployer performs.

Tests replace these functions to inject failures at precise points.
"""

from __future__ import annotations

import errno
import os
import shutil
import stat
import sys
import tarfile
import tempfile
from collections.abc import Callable
from pathlib import Path

import ctypes_bindings
import file_lock
import file_presence
from atomic_file import ReadOnlyTargetError, create_exclusive, is_read_only, while_refused

from . import platform_support

PLATFORM_ALLOWED = {
    "chmod": "remove() adds owner write permission to retry deleting a file Windows marks read-only, such as a "
    "version-control pack file; changing a permission is a filesystem write, so it belongs here, not in "
    "platform_support",
    "ctypes_bindings": "move() renames through the C library's no-replace rename, which ctypes_bindings declares on "
    "macOS and Linux; the rename is a filesystem write, so it is made here, not in platform_support",
}

# The errors a no-replace rename gives where the platform has it but the call cannot be made here, leaving both paths
# as they were: ENOSYS, a kernel without renameat2; EINVAL, ENOTSUP, and EOPNOTSUPP, a file system that does not
# take the flag, such as a network or FAT volume; and EPERM, a sandbox that refuses the call. A move that meets one
# renames with the check before it instead, and a genuine EINVAL or EPERM comes back from that rename as it came.
NO_REPLACE_UNAVAILABLE = frozenset({errno.ENOSYS, errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EPERM})


# The mode Python's open gives a new file, less the umask, which write_file gives each file it creates.
NEW_FILE_MODE = 0o666


PRESENCE_ALLOWED = {
    "write_atomic": (
        "removes its own temporary file before raising again the failure that stopped the write, which an error of "
        "the stat must not replace"
    ),
}


def move(source: Path, destination: Path) -> None:
    """Rename refusing an existing destination: a FileExistsError naming the destination leaves both as they were.

    Journal finalization and recovery rely on it, and so does the lock's removal of a stale record, which moves a
    record another deployment took meanwhile back only while nothing is in its place. The rename refuses an existing
    destination itself, atomically: Windows' own rename does, and on macOS and Linux the C library's no-replace rename
    (`_rename_refusing_existing`). Where that rename is missing or refused (NO_REPLACE_UNAVAILABLE), a folder is
    renamed onto an empty folder of the move's own made at the destination first, which the platform's rename replaces
    only while it is empty (`_rename_onto_reservation`), and a file, or a folder whose destination could not be
    reserved, keeps the check-then-rename it made before: on each try platform_support refuses an existing destination
    before the platform's rename, so a file made at the destination between a try's check and its rename is replaced, a
    known defect of the fallback, whose issue the decisions in docs/design.md link. Keeping the fallback, rather than
    refusing to move, is the maintainer's decision of 2026-12-15, and reserving a folder's destination the decision of
    2026-12-17, which docs/design.md records with what recovery does with a reservation a kill leaves.

    A destination that is the source's own entry, as the same path, a case-only variant of it on a case-insensitive
    volume, or a hard link to it, is refused on macOS and Linux as the check refuses it, where renamex_np would rename
    onto it; Windows' own rename lets a case-only rename through, as it did.

    A rename refused with PermissionError, as Windows refuses to rename an item while another process holds it, or a
    file inside it, open without delete sharing, is tried again after atomic_file's short waits (`while_refused`), on
    every platform, as `write_atomic`'s replace is; after the last wait it raises that error, and any other error at
    once, so every caller meets a refusal throughout as it met one before. In the fallback each try checks again
    before its rename, so the wait never widens the window between a check and its rename, and a destination made
    while the move waits is refused.
    """
    if _rename_refusing_existing(source, destination):
        return
    if platform_support.RENAME_REPLACES and _is_plain_folder(source) and _rename_onto_reservation(source, destination):
        return
    while_refused(lambda: _check_then_rename(source, destination))


# The errors a rename onto the reservation gives when another entry took its place: ENOTEMPTY or EEXIST, a folder
# something wrote into; ENOTDIR, a file or link; EISDIR, as a file system may answer either.
RESERVATION_TAKEN = frozenset({errno.ENOTEMPTY, errno.EEXIST, errno.ENOTDIR, errno.EISDIR})


def _is_plain_folder(path: Path) -> bool:
    """True when the entry at `path` is a folder itself, never a link to one; False for anything else, and when its
    stat fails, which leaves the answer to the fallback's rename."""
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


def _rename_onto_reservation(source: Path, destination: Path) -> bool:
    """Move the folder `source` onto an empty folder of the move's own made at `destination` first, True once
    renamed; False, with the reservation removed, where the fallback is to move it instead.

    The platform's rename replaces an empty folder only, so whatever another program puts at the name after the
    reservation is made, a file written inside it or an entry in its place, makes the rename refuse, and both are kept.
    An existing destination makes the reservation itself refuse, with a FileExistsError naming the destination, as the
    check does. A reservation that cannot be made for any other reason, as a missing parent, leaves the fallback to
    raise what it raised before. A rename that fails is answered by removing the reservation: once it is removed the
    fallback is tried once, as on a file system that will not rename a folder onto an empty one, such as SMB, WSL's
    drvfs, or a FUSE volume; a reservation that cannot be removed raises at once, a FileExistsError naming the
    destination when another entry took its place (RESERVATION_TAKEN), and the rename's own error otherwise, so a
    retry never meets its own reservation. A refused rename is tried again inside the one reservation
    (`while_refused`), never by reserving again.
    """
    try:
        reserve_folder(destination)
    except FileExistsError as exists:
        raise FileExistsError(exists.errno, exists.strerror, os.fspath(destination)) from None
    except OSError:
        return False
    try:
        while_refused(lambda: source.rename(destination))
    except OSError as failed:
        try:
            remove_empty_folder(destination)
        except OSError:
            if failed.errno in RESERVATION_TAKEN:
                raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), os.fspath(destination)) from None
            raise failed from None
        return False
    return True


def reserve_folder(path: Path) -> None:
    """Hold a folder's destination with an empty folder until the rename replaces it (`_rename_onto_reservation`);
    one of its own so a fault can stop a move between the two, as recovery must meet."""
    path.mkdir()


def remove_empty_folder(path: Path) -> None:
    """Remove an empty folder, and only an empty one: one left anything inside raises the platform's OSError and
    stays as it is. A removal refused with PermissionError is tried again after atomic_file's short waits."""
    while_refused(lambda: path.rmdir())


def _check_then_rename(source: Path, destination: Path) -> None:
    """One try of the fallback: platform_support's check for an existing destination, then the platform's rename."""
    platform_support.refuse_existing_destination(destination)
    try:
        source.rename(destination)
    except FileExistsError as exists:
        # Windows' rename names the source first; the refusal names the destination on every path, as the check does.
        raise FileExistsError(exists.errno, exists.strerror, os.fspath(destination)) from None


def _rename_refusing_existing(source: Path, destination: Path) -> bool:
    """Rename through the C library's no-replace rename, True once renamed: renamex_np with RENAME_EXCL on macOS, and
    renameat2 with RENAME_NOREPLACE on Linux. False, both paths untouched, where this platform has none, as Windows,
    whose own rename refuses, or the C library lacks it, or the call cannot be made here (NO_REPLACE_UNAVAILABLE).

    An existing destination, a link to nothing included, raises FileExistsError naming the destination, as the check
    before a rename does, and so does the source's own entry (`_refuse_own_entry`); any other failure raises the
    OSError os.rename would, naming the source and the destination, one that sets no errno as EIO, and a path holding
    a NUL raises a ValueError before anything is looked up, as os.rename does where the fallback renames. Success is
    the call's return value alone. The call raises the audit event os.rename raises, so an audit hook, such as the
    fault runner's guard, judges the move as it judges a rename.
    """
    encoded_source, encoded_destination = os.fsencode(source), os.fsencode(destination)
    if b"\0" in encoded_source or b"\0" in encoded_destination:
        raise ValueError("embedded null byte")
    try:
        renaming = ctypes_bindings.no_replace_rename()
    except OSError:
        return False
    _refuse_own_entry(source, destination)
    return while_refused(lambda: _call_no_replace_rename(renaming, source, destination))


def _call_no_replace_rename(renaming: ctypes_bindings.NoReplaceRename, source: Path, destination: Path) -> bool:
    """One call of the no-replace rename `renaming` holds, answered as `_rename_refusing_existing` says; `move` tries
    it again while it raises PermissionError (EACCES), so each try raises the audit event again."""
    encoded_source, encoded_destination = os.fsencode(source), os.fsencode(destination)
    sys.audit("os.rename", source, destination, -1, -1)
    if renaming.renamex_np is not None:
        renamed = renaming.renamex_np(encoded_source, encoded_destination, ctypes_bindings.RENAME_EXCL)
        error = None if renamed == 0 else ctypes_bindings.errno_after("renamex_np")
    elif renaming.renameat2 is not None:
        renamed = renaming.renameat2(
            ctypes_bindings.AT_FDCWD,
            encoded_source,
            ctypes_bindings.AT_FDCWD,
            encoded_destination,
            ctypes_bindings.RENAME_NOREPLACE,
        )
        error = None if renamed == 0 else ctypes_bindings.errno_after("renameat2")
    else:
        return False
    if error is None:
        return True
    if error == 0:
        error = errno.EIO  # a failure that set no errno is still a failure, never a rename
    if error in NO_REPLACE_UNAVAILABLE:
        return False
    if error == errno.EEXIST:
        raise FileExistsError(error, os.strerror(error), os.fspath(destination))
    raise OSError(error, os.strerror(error), os.fspath(source), None, os.fspath(destination))


def _refuse_own_entry(source: Path, destination: Path) -> None:
    """Raise FileExistsError naming the destination when it is the source's own entry, as the file system answers it:
    the same path, a case-only variant on a case-insensitive volume, or a hard link. renamex_np with RENAME_EXCL treats
    that entry as no conflict and renames onto it, where the check before a rename refused it. Nothing at either path
    leaves the answer to the rename; a stat that fails otherwise raises its OSError, as the check's does. The entry
    is read before the rename, and any other entry made between the two is still refused by the rename itself."""
    try:
        destination_entry = os.lstat(destination)
        source_entry = os.lstat(source)
    except file_presence.ABSENT:
        return
    if os.path.samestat(source_entry, destination_entry):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), os.fspath(destination))


def make_directory(path: Path) -> None:
    path.mkdir()


def open_lock_file(path: Path) -> int:
    """Open the deployment lock's file, creating it, for ejryan89-skill-core's file_lock to lock."""
    return file_lock.open_for_lock(path)


def make_directories(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def _retry_writable(function: Callable[[str], object], name: str, error: BaseException) -> None:
    """Retry a deletion that failed on a read-only file once, after making it writable; re-raise anything else.

    Only a deletion, os.unlink or os.rmdir, is retried. shutil.rmtree's descriptor-based walk, which macOS and Linux
    use, hands a failure raised here to this handler again as one of reading the folder (os.scandir, os.open, os.lstat),
    and that is raised as it came, never retried by calling the read on the folder after making the folder writable, so
    a refused deletion inside a tree reaches `remove`'s waits on every platform."""
    if not isinstance(error, PermissionError) or function not in (os.unlink, os.rmdir):
        raise error
    try:
        Path(name).chmod(Path(name).stat().st_mode | stat.S_IWRITE)
    except OSError:
        raise error from None
    function(name)


def _remove_tree(path: Path) -> None:
    shutil.rmtree(path, onexc=_retry_writable)


def remove(path: Path) -> None:
    """Delete a path; a symlink or junction is unlinked itself, never followed into its target.

    A read-only file, which Windows will not delete, is made writable and deleted. A path whose stat fails raises that
    OSError, never returning as though nothing were there to delete.

    A removal refused with PermissionError, as Windows refuses to delete a file another process holds open without
    delete sharing, is tried again after atomic_file's short waits (`while_refused`), on every platform, as `move`'s
    rename is; after the last wait it raises that error, and any other error at once. Each try starts again from
    `path`, judged afresh, so a try after a tree's removal stopped partway deletes only what is left under `path`, and
    a link found there is unlinked, never followed.
    """
    while_refused(lambda: _remove_once(path))


def _remove_once(path: Path) -> None:
    """One try of `remove`."""
    if platform_support.is_link_or_junction(path):
        try:
            path.unlink()
        except OSError:
            path.rmdir()
    elif file_presence.is_directory(path, other_is_absent=True):
        _remove_tree(path)
    elif file_presence.is_occupied(path):
        try:
            path.unlink()
        except OSError as error:
            _retry_writable(os.unlink, os.fspath(path), error)


def write_file(path: Path, content: bytes) -> None:
    """Create a file the deployer writes once, such as a staged one; it is never read until the write has finished.

    The create is atomic_file's `create_exclusive`, so anything already at `path`, a symbolic link to nothing included,
    raises FileExistsError, and the write never creates the file such a link leads to, on Windows too, whose own
    exclusive create follows a link. The file gets the mode an open in "xb" mode gives a new file."""
    with os.fdopen(create_exclusive(path, os.O_WRONLY, mode=NEW_FILE_MODE), "wb") as handle:
        handle.write(content)


def write_atomic(path: Path, content: bytes) -> None:
    """Replace a file through a synced copy beside it, removing the copy if the write or the replace fails.

    A read-only target raises ReadOnlyTargetError before a copy exists, on every platform, as atomic_file refuses it:
    Windows refuses to replace a read-only file, where Linux would replace it as it would any other, so the one answer
    both can give is to refuse.

    The replace is tried again after atomic_file's short waits (`while_refused`) while it is refused with
    PermissionError, as Windows refuses one while another process holds the target open, such as a reader of the
    manifest; after the last wait it raises that error, and any other error at once.

    mkstemp creates the copy under a fresh name and refuses an existing one, so a file left at a temporary name, or
    planted there, is never written through. Its owner-only mode bits set no access control on Windows: the file
    inherits its folder's permissions, so a private file relies on its folder.
    """
    if is_read_only(path):
        raise ReadOnlyTargetError(path)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.tmp.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        while_refused(lambda: temporary.replace(path))
    except BaseException:
        if os.path.lexists(temporary):
            temporary.unlink()
        raise


def append_line(path: Path, line: str) -> None:
    """Append a line, encoded as UTF-8 and ended by a line feed, to a file `write_file` created, such as the journal,
    and sync it. The file is opened without creating it, so a missing file, a symbolic link to nothing included,
    raises FileNotFoundError, and the append never creates the file such a link leads to."""
    with path.open("r+b") as handle:
        handle.seek(0, os.SEEK_END)
        handle.write(f"{line}\n".encode())
        handle.flush()
        os.fsync(handle.fileno())


def extract_archive(archive: Path, destination: Path) -> None:
    """Extract a tar archive into destination through tarfile's data filter.

    The filter strips every leading slash from a member's name, and on Windows every leading backslash too, so
    `/etc/passwd` lands at `destination/etc/passwd` and a UNC name such as `//server/share/x` at
    `destination/server/share/x`. It refuses a name the platform still reads as absolute after that, a device, and any
    member or link that resolves outside destination. On Windows a name with a drive such as `C:/Windows/x` is
    absolute and refused; elsewhere `C:` is a directory name like any other, so it lands at
    `destination/C:/Windows/x`, and a backslash is a character of the name."""
    with tarfile.open(archive) as handle:
        handle.extractall(destination, filter="data")
