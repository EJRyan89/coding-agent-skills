"""The one removal of a folder that may hold read-only files, for the deployer and the skills' scripts.

Windows refuses to delete a read-only file, such as the objects git writes, where macOS and Linux delete one whose
folder their user may write. `remove_tree` makes a file whose deletion was refused writable and deletes it once more,
so a folder is removed alike on every platform. A deletion refused for another reason leaves what it was refused for
in place, still readable.
"""

from __future__ import annotations

import os
import shutil
import stat
from collections.abc import Callable
from pathlib import Path

from link_probe import is_link_or_junction

PLATFORM_ALLOWED = {
    "chmod": "adds owner write permission to retry a deletion Windows refuses for a file it marks read-only",
}


def retry_writable(function: Callable[..., object], name: str, error: BaseException) -> None:
    """Try a refused deletion, os.unlink or os.rmdir, once more after giving the owner write permission, as
    shutil.rmtree's `onexc`; raise `error` for anything else.

    A link is never retried, since the permission would be given to what it leads to, which may lie outside the folder
    being removed. shutil.rmtree's descriptor-based walk, which macOS and Linux use, hands a failure raised here to
    this handler again as one of reading the folder (os.scandir, os.open, os.lstat), and that is raised as it came."""
    if not isinstance(error, PermissionError) or function not in (os.unlink, os.rmdir):
        raise error
    try:
        metadata = os.lstat(name)
        link = is_link_or_junction(name, metadata)
        if not link:
            Path(name).chmod(stat.S_IMODE(metadata.st_mode) | stat.S_IWRITE)
    except OSError:
        raise error from None
    if link:
        raise error
    function(name)


def remove_tree(path: Path, *, ignore_errors: bool = False) -> None:
    """Delete a folder and everything in it, never following a link inside it.

    The first deletion refused raises its OSError, with what was not reached still there; with `ignore_errors`, it is
    left behind and the rest is deleted."""

    def refused(function: Callable[..., object], name: str, error: BaseException) -> None:
        try:
            retry_writable(function, name, error)
        except OSError:
            if not ignore_errors:
                raise

    shutil.rmtree(path, onexc=refused)
