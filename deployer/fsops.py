"""Every mutating filesystem operation the deployer performs.

Tests replace these functions to inject failures at precise points.
"""

from __future__ import annotations

import os
import shutil
import stat
import tarfile
import tempfile
from collections.abc import Callable
from pathlib import Path

import file_lock
import file_presence
from atomic_file import ReadOnlyTargetError, create_exclusive, is_read_only, while_refused

from . import platform_support

PLATFORM_ALLOWED = {
    "chmod": "remove() adds owner write permission to retry deleting a file Windows marks read-only, such as a "
    "version-control pack file; changing a permission is a filesystem write, so it belongs here, not in "
    "platform_support",
}


# The mode Python's open gives a new file, less the umask, which write_file gives each file it creates.
NEW_FILE_MODE = 0o666


PRESENCE_ALLOWED = {
    "write_atomic": (
        "removes its own temporary file before raising again the failure that stopped the write, which an error of "
        "the stat must not replace"
    ),
}


def move(source: Path, destination: Path) -> None:
    """Rename without ever replacing an existing destination: a FileExistsError leaves both as they were.

    Journal finalization and recovery rely on it, and so does the lock's removal of a stale record, which moves a
    record another deployment took meanwhile back only while nothing is in its place, so platform_support refuses an
    existing destination where the platform's rename would replace it.
    """
    platform_support.refuse_existing_destination(destination)
    source.rename(destination)


def make_directory(path: Path) -> None:
    path.mkdir()


def open_lock_file(path: Path) -> int:
    """Open the deployment lock's file, creating it, for ejryan89-skill-core's file_lock to lock."""
    return file_lock.open_for_lock(path)


def make_directories(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def _retry_writable(function: Callable[[str], object], name: str, error: BaseException) -> None:
    """Retry a deletion that failed on a read-only file once, after making it writable; re-raise anything else."""
    if not isinstance(error, PermissionError):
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
    """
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
