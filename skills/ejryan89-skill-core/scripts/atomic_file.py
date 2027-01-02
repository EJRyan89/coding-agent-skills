"""The one atomic replace of a file for the skills' scripts.

A script that rewrites a plan, a record, or a state file replaces it here, so every script makes the same promise: a
reader sees the old file or the new one, never part of either, and a write that fails, whatever ends it, an OSError, a
KeyboardInterrupt, or a defect, leaves the old file in place and no copy beside it, but for one whose removal fails too,
which `UnfinishedCopyError` reports. An interrupt that arrives once the rename is made is raised with the new file in
place. The deployer does not replace through it: its writes are journaled, and every one
goes through `deployer/fsops.py`, whose `write_atomic` refuses a read-only target with this module's `is_read_only` and
`ReadOnlyTargetError`.

A read-only target is refused before a copy exists, on every platform. Windows refuses to replace a read-only file,
where Linux replaces it as it would any other, so the one answer both can give is to refuse; a file counts as
read-only when its owner may not write it, the bit the Windows read-only attribute clears. A copy that cannot be
removed because it took a read-only `mode` is made writable first, so a replace refused part way leaves nothing.

`create_bytes` makes a file that must not replace anything, such as a copy a script puts beside a user's files, with the
same promise: a reader sees no file or the whole of it, and a write that fails leaves nothing at the target, but for the
empty reservation below, and no copy beside it, but for one whose removal fails too, which `UnfinishedCopyError`
reports. Its last step links the synced copy at the target, which every platform refuses where any entry is already
there, where a rename would replace one on Linux and macOS. A file system with no hard links, such as FAT or exFAT, has
no other step that keeps that promise on every platform: macOS refuses a rename that refuses an existing entry there
too. So a caller whose readers may see an empty file asks for `allow_empty_reservation`, which reserves the target empty
with an exclusive create and then replaces the reservation with the copy; any other caller gets the link's refusal. That
reservation is the one thing a failure may leave at the target: an interrupt as it is made, a failed check of it, or a
kill before the replace leaves it empty there, as `create_bytes` says.

`replace_tracked` is the one write of a file a checkout tracks by the repository's tools and scripts, such as a
generated reference or a record. A link a branch commits at a folder on the way would put the file wherever it leads,
so `refuse_linked_folders` refuses one before anything is written, and the replace puts the file in the place of a
link at its own path rather than writing through it. A writer of several asks `refuse_unreplaceable` of each before it
replaces the first, so a refusal leaves them all as they were.

A file the user names or keeps, such as a history or a configuration, may be a link the user made, into a synced or a
dotfiles folder, so its writer replaces `replaced_file` of it: the file the link leads to is written, with the mode it
has, and the link stays. While that file is not there, `replaced_file` refuses the link rather than give up its place.

A command whose work ends in a write asks `refuse_unwritable` of the file before the work, such as before it asks
GitHub, so a file that cannot be saved costs none of it.

A writer that changes what it read, in a file another program may save without a lock, gives the replace a `check` that
raises when the file no longer holds what was read. It runs once the copy is ready and again before every try, so a save
made during a wait is kept too. A save between a check and the try after it is still replaced: only a lock both writers
take closes that.
"""

from __future__ import annotations

import contextlib
import errno
import os
import stat
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path, PurePath

from file_presence import MISSING, LinkToNothing, NotAFile, is_occupied, is_present, own_entry, refusal_reason
from link_probe import is_link_kept_as_folder, is_link_or_junction
from path_containment import resolved_path

PLATFORM_ALLOWED = {
    "sys.platform": "present_when_replaced waits out an absent name on Windows alone: Windows may hide a file's name "
    "for a moment while another process replaces it, while POSIX rename(2) promises that a process looking for the "
    "new path never finds it missing during the replace, so on macOS and Linux a wait would only delay the answer for "
    "a file missing throughout"
}

# Whether a replace may hide the target's name for a moment, as Windows' may, which present_when_replaced waits out.
NAME_HIDDEN_WHILE_REPLACED = sys.platform == "win32"

# The mode of a file a tool or a skill's script writes for others to read, such as one a checkout tracks, or a new
# index or graph a script creates: its owner writes it and everyone reads it, as an editor's new file.
TRACKED_FILE_MODE = 0o644

# The flag that opens a descriptor in binary, which only Windows defines and needs; zero elsewhere.
BINARY_OPEN = getattr(os, "O_BINARY", 0)

# The errnos a hard link is refused with where the file system has none, whatever is at the target: EPERM on Linux's
# FAT and exFAT, ENOTSUP on macOS's, EINVAL on Windows' (its ERROR_INVALID_FUNCTION), and EOPNOTSUPP or EXDEV from a
# network share. A create that allows an empty reservation falls back to one on these alone.
NO_HARD_LINK_ERRNOS = frozenset({errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EINVAL, errno.EXDEV})


class UnfinishedCopyError(OSError):
    """A replace or a create that failed and could not remove the copy it wrote beside its target, or a create that
    made its target and could not then remove the copy's own name.

    It derives from OSError, so a caller that reports a failed write as an OSError reports this one too. `copy` is
    the copy left behind, `failure` what ended the write, and `removal` the OSError that kept the copy. `made` is
    whether the target holds the bytes written: only a create sets it, once its link put the copy in place.
    """

    def __init__(
        self, *, target: Path, copy: Path, failure: BaseException, removal: OSError, made: bool = False
    ) -> None:
        if made:
            message = f"{target} is made, but {copy}, its copy beside it, cannot be removed: {removal}"
        else:
            message = f"Cannot remove {copy}, the unfinished copy of {target}: {removal}"
        super().__init__(message)
        self.target = target
        self.copy = copy
        self.failure = failure
        self.removal = removal
        self.made = made


class UnfinishedReservationError(OSError):
    """A create that reserved its target, failed before or as the copy replaced the reservation, and could not then
    remove what is at `target`: its empty reservation, or an entry another process put in its place.

    It derives from OSError, so a caller that reports a failed write as an OSError reports this one too. `failure` is
    what ended the create, and `removal` the OSError that kept the entry at `target`.
    """

    def __init__(self, *, target: Path, failure: BaseException, removal: OSError) -> None:
        super().__init__(
            f"{target} was reserved by a create that then failed, and what is there now, its empty reservation or "
            f"another entry, cannot be removed: {removal}"
        )
        self.target = target
        self.failure = failure
        self.removal = removal


class ReadOnlyTargetError(PermissionError):
    """A replace refused before a copy exists, because `target`, or the file a link at `target` leads to, is read-only.

    It derives from PermissionError, so a caller that reports a failed write as an OSError reports this one too.
    """

    def __init__(self, target: Path) -> None:
        super().__init__(errno.EACCES, "the file is read-only; make it writable to replace it", str(target))
        self.target = target


def is_read_only(path: Path) -> bool:
    """Whether `path`, or the file a link at `path` leads to, exists and its owner may not write it. A path that does
    not exist, or a link that leads nowhere, is not read-only."""
    for follow in (False, True):
        try:
            mode = path.stat(follow_symlinks=follow).st_mode
        except FileNotFoundError:
            return False
        if not mode & stat.S_IWUSR:
            return True
    return False


def _refuse_read_only(path: Path, entry: os.stat_result | None, *, follow_link: bool) -> None:
    """Raise ReadOnlyTargetError for a `path`, whose own_entry is `entry`, that is_read_only or, unless `follow_link`,
    that is read-only itself: a replace takes a link's place, so the mode of the file the link leads to is no reason to
    refuse one."""
    own = entry is not None and not entry.st_mode & stat.S_IWUSR
    if own or (follow_link and is_read_only(path)):
        raise ReadOnlyTargetError(path)


def refuse_uncreatable(path: Path) -> None:
    """Raise when the folder `path` lies in takes no new file, as a replace of `path` would find only when it writes
    its copy beside it, so a caller that replaces several files asks this of each before it changes the first.

    It creates a file there named as a replace names its copy, `.<name>.<random>.tmp`, so one left behind is known for
    one, and removes it at once; it makes no folder and writes nothing else. The folder's refusal, or anything but a
    folder in its place, is raised as the OSError of the creation's kind and errno, naming `path`. A probe file that
    cannot be removed raises UnfinishedCopyError naming it. Its stated limits: a folder that is not there is not probed,
    since the replace makes it and a refusal there is the replace's own, and a refusal no probe can foresee, such as one
    another process makes after it, is still the replace's to raise."""
    if not is_occupied(path.parent):
        return
    try:
        descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    except OSError as refusal:
        reason = f"its folder takes no new file, so it cannot be replaced: {refusal.strerror or refusal}"
        raise type(refusal)(refusal.errno, reason, str(path)) from refusal
    probe = Path(name)
    try:
        os.close(descriptor)
    finally:
        try:
            probe.unlink()
        except OSError as removal:
            raise UnfinishedCopyError(target=path, copy=probe, failure=removal, removal=removal) from removal


def refuse_unwritable(path: Path, *, follow_link: bool = True) -> None:
    """Raise what a replace of `path` would meet only when it writes, so a command whose work ends in that write asks
    this before the work: a read-only file, a folder in the file's place, or a folder that takes no new file, the
    nearest one there where the file's own is still to be made. Each is raised as an OSError naming the path, or the
    first folder still to be made above it where that is what cannot be. A link at `path` is judged as a replace that
    takes its place meets it, so for a file the user names or keeps, which may be one, the file replaced_file answers is
    what to ask about; `follow_link` is what that replace gives replace_bytes. It makes no folder, and changes nothing
    but refuse_uncreatable's probe, made and removed. Its stated limit is refuse_uncreatable's: a refusal no probe can
    foresee, such as a full disk, is still the replace's to raise."""
    entry = own_entry(path)
    if entry is not None:
        _refuse_read_only(path, entry, follow_link=follow_link)
        if is_link_kept_as_folder(path, entry):
            raise IsADirectoryError(errno.EISDIR, "a link to a folder is in the file's place", str(path))
        if stat.S_ISDIR(entry.st_mode):
            raise IsADirectoryError(errno.EISDIR, "a folder is in the file's place", str(path))
    # The nearest folder above the file that is there takes the first thing the write makes: the file, or a folder.
    above = next((count for count, folder in enumerate(path.parents) if is_occupied(folder)), 0)
    refuse_uncreatable(path.parents[above - 1] if above else path)


class LinkedFolderError(OSError):
    """A write of a tracked file refused before anything is written, because a folder on the way to it is a link."""


def refuse_linked_folders(root: Path, relative: PurePath) -> None:
    """Raise LinkedFolderError naming the first folder below `root` on the way to `root / relative` that is a link of
    any kind, a symbolic link, a junction, or another reparse point, a link to nothing included: a link a branch
    commits there would put the write wherever it leads. `root` is the caller's choice and is not judged, nor is the
    last part of `relative`, the file a replace puts in a link's place. A missing folder ends the walk, since none
    below it exists and the replace makes each one; a folder whose metadata cannot be read raises its OSError. A
    `relative` that is empty, absolute, or climbs with `..` names no place below `root` and raises ValueError."""
    if not relative.parts or relative.anchor or ".." in relative.parts:
        raise ValueError(f"{relative.as_posix()} is no path below the checkout")
    place = root
    for part in relative.parts[:-1]:
        place = place / part
        try:
            linked = is_link_or_junction(place)
        except (FileNotFoundError, NotADirectoryError):
            return
        if linked:
            raise LinkedFolderError(f"{place} is a link, which a write of a tracked file never goes through")


def refuse_unreplaceable(root: Path, relative: PurePath) -> None:
    """Raise what a replace_tracked of `root / relative` would meet only when its turn came, so a caller that replaces
    several tracked files asks this of each before it changes the first: a link at a folder on the way, a read-only
    file, a folder in the file's place, or a folder that takes no new file, the nearest one there where the file's own
    is still to be made. Each is raised as an OSError: for a link on the way, refuse_linked_folders' own, naming that
    link, and for the rest, one naming what refuse_unwritable names. A link at the file's own path, to a read-only file,
    to a folder, or to nothing included, is no refusal, since the replace takes its place, except that Windows never
    replaces a link made to a folder, so one is refused there as a folder is. It changes nothing but
    refuse_uncreatable's probe, made and removed. Its stated limit is refuse_uncreatable's: a refusal no probe can
    foresee, such as one another process makes after it, is still the replace's to raise."""
    refuse_linked_folders(root, relative)
    refuse_unwritable(root / relative, follow_link=False)


def replace_tracked(
    root: Path, relative: PurePath, content: str | bytes, *, check: Callable[[], object] | None = None
) -> None:
    """Replace the tracked file `root / relative` with `content`, text encoded as UTF-8, given TRACKED_FILE_MODE, as
    replace_bytes does, once refuse_linked_folders finds no link at a folder on the way: a link at the file's own
    path, to a file, read-only or not, or to nothing, is replaced and never written through. `check` is replace_bytes'
    own."""
    refuse_linked_folders(root, relative)
    data = content.encode("utf-8") if isinstance(content, str) else content
    replace_bytes(root / relative, data, mode=TRACKED_FILE_MODE, follow_link=False, check=check)


def replaced_file(path: Path, *, mode: int = 0o600) -> tuple[Path, int]:
    """The file a replacement of `path`, a file the user names or keeps, writes, and the mode it takes, so that a link
    there stays a link and the file it leads to takes the content: that file, through every link on the way to it, and
    the mode it has, which is the user's to set; or `path` itself and `mode` where no link is. A link to nothing raises
    LinkToNothing: a replacement in its place would leave the file it led to, on a disk that is not mounted, say, with
    nothing leading to it. A link to anything but a regular file raises NotAFile, and one that cannot be followed, such
    as a loop, its OSError. A caller with work to do before it writes calls this first too, for its refusals."""
    try:
        linked = is_link_or_junction(path)
    except (FileNotFoundError, NotADirectoryError):
        return path, mode
    if not linked:
        return path, mode
    if not present_when_replaced(path):
        raise LinkToNothing(path)
    target = resolved_path(path)
    return target, stat.S_IMODE(while_refused(target.stat, read_refusals(replaced=True)).st_mode)


def replace_text(path: Path, content: str, *, mode: int = 0o600, check: Callable[[], object] | None = None) -> None:
    """Replace `path` with `content` encoded as UTF-8, as replace_bytes does. Content that UTF-8 cannot encode raises
    its UnicodeEncodeError before a copy exists, and `path` is untouched."""
    replace_bytes(path, content.encode("utf-8"), mode=mode, check=check)


def replace_bytes(
    path: Path,
    data: bytes,
    *,
    mode: int = 0o600,
    follow_link: bool = True,
    check: Callable[[], object] | None = None,
) -> None:
    """Replace `path` with `data` through a synced copy beside it, given `mode`, making its folder first.

    A read-only `path`, or one that is a link to a read-only file unless `follow_link` is false, raises
    ReadOnlyTargetError before a copy exists. A replace refused with PermissionError, as Windows refuses one while
    another process holds `path` open, is tried again after short waits by _replace_waiting.
    On any failure, including a folder that cannot be made, `path` is untouched, the copy is removed, and the failure
    is raised as it was, except that an interrupt that arrives once the replace is made is raised with `data` at `path`.
    A copy that cannot be removed raises UnfinishedCopyError, which names it.

    `check` is called with the copy ready, before every try of the replace. What it raises ends the replace as any
    failure does, but for a PermissionError, which is tried again as a refused replace is.

    The copy's descriptor is never handed to a stream: this function alone closes it, once, whatever fails. A stream
    that closed it first would free its number for another thread's open, and a second close would close that file.
    """

    def refuse(target: Path) -> None:
        _refuse_read_only(target, own_entry(target), follow_link=follow_link)

    def place(copy: Path, target: Path) -> None:
        _replace_waiting(copy, target, check)

    _publish(path, data, mode=mode, refuse=refuse, place=place, creates=False)


def create_bytes(path: Path, data: bytes, *, mode: int = 0o600, allow_empty_reservation: bool = False) -> None:
    """Create `path` holding `data`, never replacing what is there, through a synced copy beside it given `mode`,
    making its folder first.

    A file, a folder, or a link already at `path`, one that leads nowhere included, raises FileExistsError and is left
    as it was. A failure before the link that puts the copy in place leaves nothing at `path`, removes the copy, and is
    raised as it was, but for a copy whose removal fails too, which raises UnfinishedCopyError. Once the link is made,
    `path` holds `data` whatever follows: removing the copy's own name is tried again after each OSError, after each of
    _remove_copy_name's waits and then once more at once, so a reader or a file system that refuses the removal for a
    moment keeps no create from finishing, and an OSError a later try overcomes is no failure, so the create returns; an
    interrupt or a defect there, in a wait included, is raised as it was, the copy removed; and a copy whose name no try
    can remove raises UnfinishedCopyError with `made` set, whose message says `path` is made and names the copy.

    The copy is put in place by a hard link, so a folder whose file system has none, such as FAT or exFAT, or a
    network share that refuses them, cannot hold a file this creates unless the caller allows an empty reservation.
    Without it the refusal, one of NO_HARD_LINK_ERRNOS or any other, is raised as an OSError of its errno that names
    `path` and says the file system refused the link, never a FileExistsError, with nothing at `path` and the copy
    removed.

    `allow_empty_reservation` lets a refusal of one of NO_HARD_LINK_ERRNOS fall back to two steps: an exclusive create
    reserves `path` empty, refusing any entry there as FileExistsError, and the copy then replaces the reservation.
    A reader may see the empty reservation until the replace, so allow it only where every reader takes an empty file
    for one not yet made; the file is still never seen part written. A failure raised once the reservation is checked
    removes what is at `path`, whether or not it is still there, unless it is a link, and the copy, and is raised as it
    was. A failure of the check itself removes the copy and leaves the reservation, as `create_exclusive` says why. An
    entry at `path` that cannot be looked at or removed raises UnfinishedReservationError. An interrupt as the
    reservation is made, a failed check, or a kill before the replace, leaves an empty file at `path`, which no code
    here runs to remove. An entry of another process's is replaced by the copy only when another writer deletes the
    reservation and creates its own before the replace, and, unless it is a link, removed by a failure's clean-up only
    when another writer does so between the reservation and a failed replace, which no repository code does. Windows'
    exclusive create follows a link, so only a concurrent
    writer that puts a link at `path`, in the caller's own folder, between the look for an entry and the reservation
    has the reservation made where it leads. That is refused as FileExistsError once the reservation is found not to
    be `path`'s own file, and the file made where the link led is removed when the link still leads to it, and stays
    otherwise; one that cannot be looked at or removed raises its OSError instead. Should that writer's link be
    followed and the check then interrupted, the empty file stays where the link leads.

    A `mode` its owner may not write raises ValueError before a copy exists: once linked, the copy and `path` are one
    file, which Windows refuses to remove by either name while it is read-only.
    """
    if not mode & stat.S_IWUSR:
        raise ValueError(f"create_bytes needs a mode its owner may write, not {mode:o}")

    def place(copy: Path, target: Path) -> bool:
        return _link_new(copy, target, reserve=allow_empty_reservation)

    _publish(path, data, mode=mode, refuse=lambda _target: None, place=place, creates=True)


def _link_new(copy: Path, target: Path, *, reserve: bool) -> bool:
    """Give `copy` the name `target` too, which the link refuses where any entry is, and return whether the copy's own
    name remains. A refusal of the link that says the file system has no hard links falls back, when `reserve` allows
    it, to _replace_reservation, which leaves no name of the copy's own. Any other refusal is raised with its errno,
    so as the same OSError subclass, naming `target` rather than the copy that is about to be removed."""
    try:
        os.link(copy, target)
    except FileExistsError:
        raise
    except OSError as refusal:
        if reserve and refusal.errno in NO_HARD_LINK_ERRNOS:
            _replace_reservation(copy, target)
            return False
        reason = f"the file system refused to link the finished copy into place: {refusal.strerror or refusal}"
        raise OSError(refusal.errno, reason, str(target)) from refusal
    return True


def _replace_reservation(copy: Path, target: Path) -> None:
    """Reserve `target` empty with an exclusive create, which raises FileExistsError where any entry is, then replace
    the reservation with `copy` as _replace_waiting does, since a reader may hold the empty reservation open. Whatever
    is raised once create_exclusive hands back the checked reservation, _remove_reservation removes what is at `target`
    and the failure is raised as it was; a failure of create_exclusive's own check leaves the reservation, as it says
    why. An interrupt that lands as os.open returns, or as create_exclusive hands back the checked reservation, is
    raised outside every clean-up, so it leaves the reservation, as a kill does."""
    descriptor = create_exclusive(target, os.O_WRONLY)
    try:
        os.close(descriptor)
        _replace_waiting(copy, target)
    except BaseException as failure:
        _remove_reservation(target, failure)
        raise


def _remove_reservation(target: Path, failure: BaseException) -> None:
    """Remove what is at `target` once `failure` ended a create that reserved it, after its check: its reservation,
    or an entry put in its place, but never a link or junction, which an exclusive create never makes. Another entry is
    there only when another writer deletes the reservation and creates its own between the reservation and a failed
    replace, which no repository code does. Nothing there is no failure. An entry that cannot be looked at or removed
    raises UnfinishedReservationError."""
    try:
        entry = own_entry(target)
        if entry is not None and not is_link_or_junction(target, entry):
            target.unlink(missing_ok=True)
    except OSError as removal:
        raise UnfinishedReservationError(target=target, failure=failure, removal=removal) from removal


def _publish(
    path: Path,
    data: bytes,
    *,
    mode: int,
    refuse: Callable[[Path], None],
    place: Callable[[Path, Path], object],
    creates: bool,
) -> None:
    """Write `data` to a synced copy beside `path`, given `mode`, once its folder is made and `refuse` has not refused
    `path`, then `place` the copy at `path`, and, for a create, whose `place` returns whether the copy's own name
    remains, as it does after a link, remove that name.
    Whatever fails, the copy is removed and the failure raised as it was, or UnfinishedCopyError raised for a copy
    that cannot be removed. A create whose link was made is made: _remove_copy_name tries removing the copy's name
    through its waits, the clean-up here tries once more, an OSError a later try overcomes is no failure, and an
    UnfinishedCopyError says `path` is made.

    A replace's copy is made writable before it is removed, since its mode may be read-only and Windows refuses to
    remove a read-only file. A created copy's mode is writable already, and is left alone: once linked, the copy and
    `path` are one file, and a change would change `path` too."""
    temporary: Path | None = None
    made = False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        refuse(path)
        descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        temporary = Path(temporary_name)
        try:
            temporary.chmod(mode)
            view = memoryview(data)
            while view:
                view = view[os.write(descriptor, view) :]
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        remains = place(temporary, path)
        made = creates
        if creates and remains:
            _remove_copy_name(temporary)
        temporary = None
    except BaseException as failure:
        if temporary is not None:
            try:
                if not creates:
                    with contextlib.suppress(OSError):
                        temporary.chmod(stat.S_IRUSR | stat.S_IWUSR)
                temporary.unlink(missing_ok=True)
            except OSError as removal:
                raise UnfinishedCopyError(
                    target=path, copy=temporary, failure=failure, removal=removal, made=made
                ) from removal
            if made and isinstance(failure, OSError):
                return
        raise


# The waits, in seconds, while_refused makes before each try after the first: 10, 20, 40, 80, and 160 ms, so an action
# refused throughout raises within about a third of a second, well inside a hook's time limit.
REFUSAL_WAITS = (0.01, 0.02, 0.04, 0.08, 0.16)


def while_refused[T](
    action: Callable[[], T], refusal: type[OSError] | tuple[type[OSError], ...] = PermissionError
) -> T:
    """What `action` returns, trying it again after each of its waits while a try raises `refusal`, or any of a tuple
    of refusals, and raising the last try's error when every one does. Any other error, an interrupt in a wait
    included, is raised as it was, at once.

    It is the one table of waits for a file another process holds for a moment, which the replace and the removal of a
    copy here, the reads `read_refusals` names, and `present_when_replaced`'s check share: `REFUSAL_WAITS`, read at
    each call, so a suite whose fixtures meet many files missing throughout can make each wait zero-length while its
    tries stay as they are."""
    for wait in REFUSAL_WAITS:
        try:
            return action()
        except refusal:
            time.sleep(wait)
    return action()


def read_refusals(*, replaced: bool) -> tuple[type[OSError], ...]:
    """The errors a read of a file tries again through while_refused's waits, as `json_reader.read_file` and the
    code-review pipeline's `read_json` read: a PermissionError, which Windows raises for an open that meets another
    process's replace through this module while the replace holds the old file for delete; and, for a file the caller
    says another process `replaced`, a FileNotFoundError too.

    Windows may hide the name of a file being replaced for a moment, in bursts under load, so an open in that window
    finds no file, as CI's Windows runner showed for Python's own open. Go's `cmd/internal/robustio` says the same of
    its own reads, that ERROR_FILE_NOT_FOUND can occur as a spurious error while a file is replaced, and it does not
    retry it, since the file may also not exist. Only the caller can tell those apart: a check for the file before the
    read meets the same window, so it cannot. A read the caller does not mark replaced raises an absent file at once,
    the ordinary state of one no writer has made yet; one it marks waits out the full back-off before raising."""
    return (PermissionError, FileNotFoundError) if replaced else (PermissionError,)


class _NothingThere(FileNotFoundError):
    """No file at a path another process replaces, raised by `present_when_replaced` alone, so only its own check is
    tried again and no other error is."""


def present_when_replaced(path: Path, *, other_is_absent: bool = False) -> bool:
    """Whether a regular file is at `path`, a file another process replaces through this module, as
    `file_presence.is_present` answers it, `other_is_absent` included, raising as it raises when something else is
    there or the stat fails.

    On Windows, where the replace may hide the file's name for a moment (`NAME_HIDDEN_WHILE_REPLACED`), a check that
    finds nothing is tried again after while_refused's waits, the ones a read gets for a file marked `replaced` in
    `read_refusals`: a file there throughout is never taken for none, and one missing throughout is none once the waits
    are spent, after about a third of a second. On macOS and Linux a rename never hides the name it replaces, so nothing
    there is none at once. Only that absence is tried again; something else in its place and a stat that fails are
    raised at once. Something else is never waited out either, under `other_is_absent`: the replace hides the file's
    name, and never puts another kind of entry there."""

    def present() -> bool:
        try:
            if is_present(path):
                return True
        except NotAFile:
            if other_is_absent:
                return False
            raise
        # Nothing is there: is_present answers False for nothing alone and raises for anything else.
        if not NAME_HIDDEN_WHILE_REPLACED:
            return False
        raise _NothingThere(errno.ENOENT, os.strerror(errno.ENOENT), str(path))

    try:
        return while_refused(present, _NothingThere)
    except _NothingThere:
        return False


def refusal_reason_when_replaced(path: Path) -> str | None:
    """`file_presence.refusal_reason` of a file another process replaces through this module, for a caller that
    refuses a file it needs: `MISSING` is waited out as `present_when_replaced` waits out an absent name, on Windows
    alone, so a file there throughout is never refused as missing, and one missing throughout is refused so once the
    waits are spent. Every other answer is given at once."""

    def reason() -> str | None:
        found = refusal_reason(path)
        if found == MISSING and NAME_HIDDEN_WHILE_REPLACED:
            raise _NothingThere(errno.ENOENT, os.strerror(errno.ENOENT), str(path))
        return found

    try:
        return while_refused(reason, _NothingThere)
    except _NothingThere:
        return MISSING


def _replace_waiting(copy: Path, target: Path, check: Callable[[], object] | None = None) -> None:
    """Replace `target` with `copy`, calling `check` before every try, and trying again by while_refused while a try
    is refused with PermissionError.

    The waits are for a target another process holds open for a moment, as a reader of a small file does: Windows
    refuses to replace a file while a handle holds it open without delete sharing, as Python's `open` holds every file
    it opens, with WinError 5, access denied, which Python raises as PermissionError. That code is also the one an
    access control refusal gives, so no finer test tells the two apart, and no other error is tried again. A read-only
    target is refused before a copy exists, so a PermissionError no wait clears, such as a folder its user may not
    write, is raised as it was by the last try."""

    def attempt() -> None:
        if check is not None:
            check()
        copy.replace(target)

    while_refused(attempt)


def _remove_copy_name(copy: Path) -> None:
    """Remove `copy`, a created copy's own name, trying again by while_refused once a try raises an OSError. A name
    already gone is removed at once. Anything else, an interrupt in a wait included, is raised as it was.

    The waits are for a file system that refuses the removal for a moment, as Windows does a name of a file another
    handle holds open without delete sharing, since the copy and the target are one file once linked."""
    while_refused(lambda: copy.unlink(missing_ok=True), OSError)


def create_exclusive(target: Path, flags: int, *, mode: int = 0o600) -> int:
    """Create `target` empty and exclusively, given `mode` less the umask, opened with `flags` (`os.O_WRONLY` or
    `os.O_RDWR`, with any others the caller needs) and in binary, as Python's own open opens a file, so Windows turns no
    line feed written through it into a carriage return and line feed; return its descriptor, or raise FileExistsError
    where any entry is. It is the one exclusive create of a new file that never makes a file where a link at `target`
    leads.

    The entry is looked for first, without following a link: Windows' exclusive create follows a link at `target`,
    making the file where it leads, even where it leads nowhere, as a test pins on Windows; Linux and macOS refuse any
    entry there, a link included, so on them the look and the check below never refuse what the create would not.
    Windows also refuses an exclusive create over a folder as PermissionError, so a create refused while an entry is at
    `target` raises FileExistsError too. A link put at `target` between the look and the create is caught after it: a
    created file that is not `target`'s own entry is closed, removed by _remove_followed, and refused as
    FileExistsError. A check that fails closes the file it made, removes nothing, and is raised as it was, a
    FileNotFoundError for a file another process removed before the check included. Nothing is removed because no step
    can remove `target`'s entry only while it is still the file the create made: between a look that finds it so and
    the removal, another taker may take that file, release it, which deletes it, and make its own lock file there,
    which the removal would then delete under the taker holding it. So the file it made stays, empty, as an interrupt
    or a kill leaves it, and each caller takes it as it takes that: `file_lock` as a lock file no one holds,
    `create_bytes` as its empty reservation, and the deployer as a journal or staged file created and not yet
    written."""
    if is_occupied(target):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(target))
    try:
        descriptor = os.open(target, os.O_CREAT | os.O_EXCL | BINARY_OPEN | flags, mode)
    except FileExistsError:
        raise
    except OSError as refusal:
        if is_occupied(target):
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(target)) from refusal
        raise
    try:
        reserved = os.fstat(descriptor)
        own = os.path.samestat(reserved, target.lstat())
    except BaseException:
        # Nothing at `target` is removed: it may no longer be the file the create made. A close that fails releases
        # the descriptor all the same, and the failure that ended the check is raised.
        with contextlib.suppress(OSError):
            os.close(descriptor)
        raise
    if own:
        return descriptor
    os.close(descriptor)
    _remove_followed(target, reserved)
    raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(target))


def _remove_followed(target: Path, reserved: os.stat_result) -> None:
    """Remove the file an exclusive create made by following a link at `target`, found where the link now leads and
    removed only when it is that same file, `reserved`. Anything else there, or nothing, stays; a place that cannot
    be looked at, or a file that cannot be removed, raises its OSError, which names it."""
    followed = resolved_path(target)
    entry = own_entry(followed)
    if entry is not None and os.path.samestat(reserved, entry):
        followed.unlink()
