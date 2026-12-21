"""The one rename that refuses an existing destination, for the deployer's moves and the review lock's move-back.

A POSIX rename replaces a file or an empty folder at its destination, so a move that must never replace what another
process made there renames through the C library's no-replace rename on macOS and Linux, which refuses atomically:
renamex_np with RENAME_EXCL on macOS, and renameat2 with RENAME_NOREPLACE on Linux, as ctypes_bindings declares them.
Windows' own rename refuses an existing destination itself.

`rename_refusing_existing` makes that rename where the platform has it and answers False where it does not, leaving
the fallback to its caller: `deployer/fsops.move` reserves the destination or checks before renaming.
`rename_or_refuse` is the form for a caller with no fallback: on macOS and Linux without the no-replace rename it
renames nothing and raises.
"""

from __future__ import annotations

import errno
import os
import sys
from pathlib import Path

import ctypes_bindings
import file_presence
from atomic_file import while_refused

PLATFORM_ALLOWED = {
    "sys.platform": "RENAME_REPLACES tells Windows, whose own rename refuses an existing destination, from macOS and "
    "Linux, where rename(2) replaces a file or an empty folder, which only the no-replace rename refuses",
    "ctypes_bindings": "the rename that refuses an existing destination is the C library's on macOS and Linux, which "
    "ctypes_bindings declares; the call is made here, so the deployer and the skills share one",
}

# Windows' rename refuses an existing destination; a POSIX rename replaces a file or an empty directory.
RENAME_REPLACES = sys.platform != "win32"

# The errors a no-replace rename gives where the platform has it but the call cannot be made here, leaving both paths
# as they were: ENOSYS, a kernel without renameat2; EINVAL, ENOTSUP, and EOPNOTSUPP, a file system that does not
# take the flag, such as a network or FAT volume; and EPERM, a sandbox that refuses the call. A caller that meets one
# renames another way or refuses, and a genuine EINVAL or EPERM comes back from that rename as it came.
NO_REPLACE_UNAVAILABLE = frozenset({errno.ENOSYS, errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EPERM})


def rename_refusing_existing(source: Path, destination: Path) -> bool:
    """Rename through the C library's no-replace rename, True once renamed: renamex_np with RENAME_EXCL on macOS, and
    renameat2 with RENAME_NOREPLACE on Linux. False, both paths untouched, where this platform has none, as Windows,
    whose own rename refuses, or the C library lacks it, or the call cannot be made here (NO_REPLACE_UNAVAILABLE).

    An existing destination, a link to nothing included, raises FileExistsError naming the destination, as the check
    before a rename does, and so does the source's own entry (`_refuse_own_entry`); any other failure raises the
    OSError os.rename would, naming the source and the destination, one that sets no errno as EIO, and a path holding
    a NUL raises a ValueError before anything is looked up, as os.rename does where the fallback renames. Success is
    the call's return value alone. The call raises the audit event os.rename raises, so an audit hook, such as the
    fault runner's guard, judges the move as it judges a rename. A call refused with PermissionError (EACCES) is tried
    again after atomic_file's short waits (`while_refused`).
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


def rename_or_refuse(source: Path, destination: Path) -> None:
    """Rename `source` to `destination` only by a rename that refuses an existing destination, or raise, renaming
    nothing: FileExistsError naming the destination when something is there, and OSError (ENOTSUP) naming both on
    macOS and Linux where the no-replace rename cannot be made, since rename(2) would replace an empty folder or a file
    another process made there. Windows' own rename refuses an existing destination, so it renames there, tried again
    while it is refused with PermissionError as `rename_refusing_existing` is, and its refusal is raised naming the
    destination, as Windows names the source first."""
    if rename_refusing_existing(source, destination):
        return
    if RENAME_REPLACES:
        raise OSError(
            errno.ENOTSUP,
            "no rename here refuses an existing destination",
            os.fspath(source),
            None,
            os.fspath(destination),
        )
    try:
        while_refused(lambda: source.rename(destination))
    except FileExistsError:
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), os.fspath(destination)) from None


def _call_no_replace_rename(renaming: ctypes_bindings.NoReplaceRename, source: Path, destination: Path) -> bool:
    """One call of the no-replace rename `renaming` holds, answered as `rename_refusing_existing` says; it is tried
    again while it raises PermissionError (EACCES), so each try raises the audit event again."""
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
