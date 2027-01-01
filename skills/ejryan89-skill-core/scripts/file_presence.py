"""Whether a file or folder a reader may find absent is there: it, nothing, or a refusal naming what stands in its
place.

A reader that checks `is_file()` before it reads takes a directory or any other thing that is not a regular file for
no file at all, and reports the repository as having no such configuration, a pass by absence. `is_present` tells a
file, nothing, and something else apart, and raises `NotAFile`, an `OSError`, for the third, so a reader that already
turns an `OSError` from its read into its own refusal refuses this one alike. `is_directory` answers the same for a
folder, raising `NotADirectory`, and `is_there` whether anything a reader meets is there at all. `refusal_reason`
words why a file or folder a caller needs is not there, missing, of another kind, or not examinable, and `require`
raises the caller's own error with it, so a refusal never names the last two as missing.

A symbolic link whose target does not exist, a link to nothing, is read two ways on purpose. A reader asks what it can
read there, and nothing can be read through such a link, so `is_present`, `is_directory`, `is_there`, and
`refusal_reason` answer for it as for a missing path: no file, no folder, nothing there, `MISSING`. A writer asks
whether its write would land on something, and writing to such a link creates its target wherever it points, so
`is_occupied`, which a writer asks before it creates or moves anything into a place, counts the link as occupying it,
and a reader asks it only where its question is whether the place is taken, as MSBuild's `File.Exists` lookups are,
`Exists()`, its search for a file above a project, and an `Import`, never whether something it can read is there. A
caller that reads a path as missing and then writes there asks `is_occupied` before the write, or writes through a call
that replaces the link itself, such as a rename, never one that follows it.
`matching` lists what a glob pattern matches below a folder, as `Path.glob` does, but raises for a folder it cannot
list, where `Path.glob` matches nothing in it from Python 3.15 on, so a reader takes no unreadable folder for an empty
one, and for a pattern it cannot read relative to its folder on every platform, such as one naming a drive, so a
reader takes no pattern it never looked for as matching nothing. It matches the names a listing gives, so a Windows
short alias matches no name, and a class that can spell a device name matches only listed names, never a device
Windows opens.

`listed` lists one folder as `Path.iterdir` does, raising as it raises, and both it and `matching` leave out the
AppleDouble `._<name>` sidecars macOS writes beside a file or folder on a FAT, exFAT, or SMB volume, each recognized as
`folder_walk.is_sidecar_entry` recognizes one: by its sibling in the same listing and its header, read only from a
regular file, never through a link, a pipe, or a device. Any other `._` entry is the caller's, one whose metadata or
header cannot be read included, so a `._` file can hide only itself. Both leave out the `.DS_Store` Finder writes
into each folder it opens too, recognized as `folder_walk.is_ds_store_entry` recognizes it, by its exact name and its
header, read only from a regular file; any other `.DS_Store` is the caller's. `sidecars` names what `listed` leaves
out of a folder in the form `shutil.copytree` takes as its `ignore`, so a copy of a tree holds neither.

A stat it cannot make is a fourth answer, that it could not tell, and reaches the caller as the `OSError` the stat
raised: `Path.is_file`, `os.path.exists`, and `os.path.lexists` return False on every `OSError` from Python 3.14 on,
and `os.path.lexists` on a `ValueError` too, so none of them is called here. Only `FileNotFoundError` and
`NotADirectoryError` mean nothing is there. A path holding a NUL character, which no file name holds, is refused as an
`OSError` too, rather than the `ValueError` the stat raises, so the same handler refuses it.
"""

from __future__ import annotations

import errno
import os
import stat
from collections.abc import Callable, Iterable
from pathlib import Path, PureWindowsPath

import apple_double
import ds_store
import folder_walk
import path_keys
from device_names import is_reserved_device_name
from path_containment import resolved_path

PLATFORM_ALLOWED = {
    "pathlib.PureWindowsPath": "refuses a glob pattern Windows reads as more than names a forward slash separates, "
    "a root or a network share among them, on every platform, so a pattern means the same names below its folder on "
    "each"
}

# The errors a stat raises when nothing is at the path: the path or a folder above it is missing, or a folder above
# it is a file. Every other error is one the reader cannot read as absence.
ABSENT = (FileNotFoundError, NotADirectoryError)


class NotAFile(OSError):
    """Something other than a regular file stands where a file is read."""

    def __init__(self, path: Path, *, directory: bool = False) -> None:
        super().__init__(errno.EISDIR if directory else errno.EINVAL, "not a file", str(path))


class NotADirectory(OSError):
    """Something other than a directory stands where a folder is read. It is not a NotADirectoryError, which `ABSENT`
    reads as nothing being there."""

    def __init__(self, path: Path) -> None:
        super().__init__(errno.ENOTDIR, "not a directory", str(path))


class LinkToNothing(OSError):
    """A symbolic link to nothing stands where a file the user keeps is written, or, with `directory`, where a folder
    is read. It is not a FileNotFoundError, which `ABSENT` reads as nothing being there."""

    def __init__(self, path: Path, *, directory: bool = False) -> None:
        kind = "folder" if directory else "file"
        reason = f"a link to a {kind} that is not there; bring the {kind} back, or remove the link"
        super().__init__(errno.ENOENT, reason, str(path))


def _refuse_nul(path: Path) -> None:
    if "\0" in str(path):
        raise OSError(errno.EINVAL, "the path holds a NUL character, which no file name holds", str(path))


def _mode(path: Path) -> int | None:
    """The mode of what is at `path` through links, or None when nothing is there, a link to nothing included; any
    other stat error reaches the caller. The place itself is examined after the stat through it answered "not found",
    as `is_occupied` examines it, so a stat of a link that fails is reported, never read as nothing there."""
    _refuse_nul(path)
    try:
        return path.stat().st_mode
    except ABSENT:
        is_occupied(path)
        return None


def is_present(path: Path, *, other_is_absent: bool = False) -> bool:
    """Whether a regular file is at `path`, following links: False when nothing is, a link to nothing included,
    `NotAFile` when something else is, or False then too for a caller that passes `other_is_absent`, such as one
    choosing the files among a listing's entries, and the stat's `OSError` when it cannot tell."""
    mode = _mode(path)
    if mode is None:
        return False
    if stat.S_ISREG(mode):
        return True
    if other_is_absent:
        return False
    raise NotAFile(path, directory=stat.S_ISDIR(mode))


def read_regular(path: Path) -> bytes:
    """The bytes of the regular file at `path`: `NotAFile`, before anything opens the path, when something else is
    there, such as a FIFO, whose open would wait for a writer, and otherwise the error `Path.read_bytes` raises, one for
    a missing file included."""
    is_present(path)
    return path.read_bytes()


def read_regular_text(path: Path) -> str:
    """The UTF-8 text of the regular file at `path`, its line endings read as newlines, as `Path.read_text` reads it,
    refused as `read_regular` refuses one, and with a `UnicodeDecodeError` when it is not UTF-8."""
    is_present(path)
    return path.read_text(encoding="utf-8")


def is_directory(path: Path, *, other_is_absent: bool = False) -> bool:
    """Whether a folder is at `path`, following links: False when nothing is, a link to nothing included,
    `NotADirectory` when something else is, or False then too for a caller that passes `other_is_absent`, such as one
    choosing the folders among a listing's entries, and the stat's `OSError` when it cannot tell."""
    mode = _mode(path)
    if mode is None:
        return False
    if stat.S_ISDIR(mode):
        return True
    if other_is_absent:
        return False
    raise NotADirectory(path)


# What `refusal_reason` answers for a path where nothing is, so a caller that words a missing path its own way can
# tell that answer from the others.
MISSING = "is missing"


def refusal_reason(path: Path, *, folder: bool = False) -> str | None:
    """None when a regular file, or with `folder` a folder, is at `path`, following links; otherwise why not, worded to
    follow the path in a refusal: `MISSING` when nothing is there, a link to nothing included, "is not a file" or
    "is not a folder" when something else is, and "cannot be examined: <reason>" with the operating system's reason
    when a stat cannot tell. A caller that refuses a path it needs raises on any answer but None, so it never names a
    path it could not examine, or one of the wrong kind, as missing."""
    try:
        present = is_directory(path) if folder else is_present(path)
    except NotADirectory:
        return "is not a folder"
    except NotAFile:
        return "is not a file"
    except OSError as exc:
        return f"cannot be examined: {exc.strerror or exc}"
    return None if present else MISSING


def require(path: Path, error: Callable[[str], Exception], missing: str, subject: str, *, folder: bool = False) -> None:
    """Return when a regular file, or with `folder` a folder, is at `path`. Otherwise raise the caller's `error`:
    with `missing` when nothing is there, and with `subject` followed by `refusal_reason`'s reason when something
    else is there or a stat cannot examine it, so neither is ever reported as missing."""
    reason = refusal_reason(path, folder=folder)
    if reason == MISSING:
        raise error(missing)
    if reason is not None:
        raise error(f"{subject} {reason}")


def is_there(path: Path) -> bool:
    """Whether anything a reader meets is at `path`, following links: a file, a folder, or anything else, but False
    when nothing is, a link to nothing included, and the stat's `OSError` when it cannot tell. A reader asks it to
    name something of another kind apart from nothing there; `is_occupied` answers instead whether anything takes
    the place, a link to nothing included."""
    return _mode(path) is not None


def is_occupied(path: Path) -> bool:
    """Whether anything is at `path` itself, a link to nothing included, without following a link: False only when
    nothing is, and the stat's `OSError` when it cannot tell. The readers above answer a link to nothing as missing;
    this counts it as occupying its place. A writer asks it before creating there, so it never writes through the
    link to create its target, and a reader asks it where its question is whether the place is taken, as MSBuild's
    file search does, not whether something it can read is there."""
    return own_entry(path) is not None


def own_entry(path: Path) -> os.stat_result | None:
    """What is at `path` itself, a link never followed: its own stat result, or None when nothing is, and the stat's
    `OSError` when it cannot tell. A caller that acts on the entry `is_occupied` finds asks this instead, one look for
    both, since a name may be gone at a second look, as Windows hides one for a moment while it is replaced."""
    _refuse_nul(path)
    try:
        return path.stat(follow_symlinks=False)
    except ABSENT:
        return None


def link_to_nothing_on(path: Path) -> Path | None:
    """The first place along `path` as given, from its first part to the path itself, where a symbolic link to nothing
    stands, or None when none does; the stat's `OSError` when it cannot tell. A writer that resolves a path before it
    creates a folder there asks it of the path as given, since resolving takes such a link to the place it leads to,
    which the folder's creation would then make.

    It walks the parts as `path_containment.resolved_path` resolves them, so it finds every link that resolving would
    follow: a `..` after a place that is there is resolved with that place, which on Linux and macOS leads to the parent
    of the place a link leads to and on Windows to the parent by name, as each platform's resolving takes it; a `..`
    after a place nothing is at is taken by name, so a link to nothing after a missing part and a `..`, as in
    `missing/../link`, is found too."""
    current = Path(path.anchor)
    for part in path.parts[1:] if path.anchor else path.parts:
        if part == "..":
            current = resolved_path(current / "..") if is_occupied(current) else current.parent
            continue
        current = current / part
        if is_occupied(current) and not is_there(current):
            return current
    return None


def _never(path: Path) -> bool:
    return False


def matching(folder: Path, pattern: str, *, skip: Callable[[Path], bool] = _never) -> list[Path]:
    """The paths below `folder` a relative glob pattern matches, sorted by `path_keys.path_order`, as `Path.glob`
    matches them: `*`, `?`, and `[...]` within one name, and a `**` part before another any depth of folders, the
    folder itself included, without entering a symbolic link to a folder. A name is compared as the folder that lists
    it compares names, through path_keys' `name_matches`, so `*.md` matches `Notes.MD` on NTFS and macOS's default
    APFS and not on a case-sensitive file system, whatever the platform, where `Path.glob` folds case on Windows alone.
    Nothing when nothing is at `folder`, a link to nothing included, `NotADirectory` when something else is, and the
    `OSError` of a folder it cannot list, where `Path.glob` matches nothing in it from Python 3.15 on. A pattern not of
    the one form `_pattern_parts` accepts raises ValueError, so a pattern it never looked for is never read as matching
    nothing.

    `skip` names the folders below `folder` a caller leaves out, such as `node_modules` or a folder of fixtures: one it
    answers True for is never listed or entered, so a folder it cannot list inside a skipped one is never met, while
    one elsewhere still raises. A skipped folder is still a match of a final part, as an entry of the folder above
    it.

    A final part never matches an AppleDouble sidecar or Finder's `.DS_Store`, as `listed` leaves each out, so `*.md`
    gives no `._note.md` that sits beside `note.md` and opens with the AppleDouble header.

    Each path is kept once by its spelling as the listing gave it, never by `Path` equality, which on Windows lowers
    each name with `str.lower` and so takes two names the file system keeps apart, such as the Kelvin sign and K, for
    one.

    A part matches the names the folder's listing gives, never a name Windows opens that no listing gives: an 8.3
    short alias, such as `PROGRA~1` for `Program Files`, matches nothing, and a part a glob class or a wildcard can
    read as a device name, such as `[Nn][Uu][Ll]` or `co?`, matches only the names listed, which on Windows are never
    a device. So `[]` means no listed name matches, not that nothing opens by that name. The form refuses a device name
    a part spells out; no form tells an alias or a class that can spell a device from an ordinary pattern, and no
    caller writes one."""
    parts = _pattern_parts(pattern)
    if not is_directory(folder):
        return []
    found = [folder]
    for index, part in enumerate(parts):
        if part == "**":
            found = [below for base in found for below in _folders_below(base, skip)]
            continue
        last = index == len(parts) - 1
        found = [
            Path(entry.path)
            for base in found
            for entry in (_without_system_files(_entries(base)) if last else _entries(base))
            if path_keys.name_matches(entry.name, part, base)
            and (last or (entry.is_dir() and not skip(Path(entry.path))))
        ]
    return sorted({os.fspath(path): path for path in found}.values(), key=path_keys.path_order)


def _pattern_parts(pattern: str) -> tuple[str, ...]:
    """The parts of a glob pattern `matching` reads, split on `/`, or ValueError for any other pattern. It accepts one
    form, rather than refusing the spellings found so far: Windows path rules, which read either separator, read in the
    pattern exactly the parts a forward slash separates, so no part is empty or `.` or holds a backslash, and no root
    or network share is read; and each part is a name Windows reads as one name in its folder, as `_is_one_name`
    holds, so no drive or file stream is read, on any Python version, and no part is `..`, which climbs out of the
    folder. The last part is not `**`, whose matches differ between Python versions. Such a pattern names the same
    listed names below its folder on every platform; a short alias or a device name it can also spell is read as
    `matching` states, by the names a listing gives."""
    parts = tuple(pattern.split("/"))
    if PureWindowsPath(pattern).parts != parts or not all(map(_is_one_name, parts)) or parts[-1] == "**":
        raise ValueError(f"{pattern!r} is no relative glob pattern this reads")
    return parts


def _is_one_name(part: str) -> bool:
    """Whether Windows reads a pattern's part as one name in its folder: it holds no colon, which ends a drive or opens
    a stream of a file, and no NUL, which no name holds; it ends in no dot or space, which Windows drops, so it is
    neither `.` nor `..`; and it is no device name, which Windows opens in every folder."""
    return ":" not in part and "\0" not in part and not part.endswith((".", " ")) and not is_reserved_device_name(part)


def listed(folder: Path) -> list[Path]:
    """The entries of `folder`, sorted by `path_keys.path_order`, as `Path.iterdir` lists them, raising its `OSError`
    for a folder it cannot list, a missing one included, but the AppleDouble sidecars and Finder's `.DS_Store` the
    module names, which are the system's, not the folder's. An entry is examined only when its name starts with `._` and
    its sibling is listed, or it is named exactly `.DS_Store`."""
    return sorted((Path(entry.path) for entry in _without_system_files(_entries(folder))), key=path_keys.path_order)


def sidecars(folder: str | os.PathLike[str], names: Iterable[str]) -> set[str]:
    """Each of `names`, entries of `folder`, that `listed` leaves out of it as an AppleDouble sidecar or Finder's
    `.DS_Store`, in the form `shutil.copytree` takes as its `ignore`, so a copy of a tree holds what `listed` gives of
    each of its folders and neither beside them. A folder it cannot list raises as `listed` raises."""
    kept = {path.name for path in listed(Path(folder))}
    return {name for name in names if name not in kept}


def untracked_sidecars(root: Path, names: Iterable[str]) -> frozenset[str]:
    """The names among `names`, each a path git lists as untracked, from `root` and in forward slashes, that `listed`
    leaves out as the system's files, AppleDouble sidecars and Finder's `.DS_Store`: what every reader of a checkout's
    untracked files drops, so a sidecar macOS writes on a FAT, exFAT, or SMB volume, or the store Finder writes into
    each folder it opens, which no ignore rule names, is no change. A tracked name is never passed, so such a file
    committed by mistake stays a change. Only a name `may_be_system_file` takes is examined, each folder is listed
    once, and a name whose folder cannot be listed, or that its folder no longer holds, is kept, so its own reader
    reports what it meets."""
    folders: dict[str, frozenset[str]] = {}
    found: set[str] = set()
    for name in names:
        folder, _, last = name.rpartition("/")
        if not may_be_system_file(name):
            continue
        if folder not in folders:
            try:
                entries = _entries(root / folder)
            except OSError:
                entries = []
            kept = {entry.name for entry in _without_system_files(entries)}
            folders[folder] = frozenset(entry.name for entry in entries if entry.name not in kept)
        if last in folders[folder]:
            found.add(name)
    return frozenset(found)


def may_be_system_file(name: str) -> bool:
    """Whether `untracked_sidecars` examines `name`, a path in forward slashes: its last part starts with `._`, as an
    AppleDouble sidecar's does, or is exactly `.DS_Store`, as Finder's store is. A reader that lists a checkout's
    untracked names only when one may be dropped asks this, so its rule stays this module's."""
    last = name.rpartition("/")[2]
    return last.startswith(apple_double.PREFIX) or last == ds_store.NAME


def _without_system_files(entries: list[os.DirEntry[str]]) -> list[os.DirEntry[str]]:
    """`entries`, one folder's listing, but each that `folder_walk.is_sidecar_entry` takes for an AppleDouble sidecar
    given the listing's names, and each that `folder_walk.is_ds_store_entry` takes for Finder's store."""
    names = frozenset(entry.name for entry in entries)
    return [entry for entry in entries if not _is_system_file(entry, names)]


def _is_system_file(entry: os.DirEntry[str], names: frozenset[str]) -> bool:
    """`folder_walk.is_sidecar_entry` or `folder_walk.is_ds_store_entry`, but False for an entry whose own metadata
    cannot be read, which stays the caller's to examine and report, so such an entry hides only itself, and only as
    the system's file."""
    try:
        return folder_walk.is_sidecar_entry(entry, names) or folder_walk.is_ds_store_entry(entry)
    except OSError:
        return False


def _entries(folder: Path) -> list[os.DirEntry[str]]:
    """What a folder holds; a folder it cannot list raises, and a DirEntry's kind test raises every error but "not
    found"."""
    with os.scandir(folder) as listing:
        return list(listing)


def _folders_below(folder: Path, skip: Callable[[Path], bool]) -> list[Path]:
    """A folder and every folder below it, entering no symbolic link to a folder and no folder `skip` names. It walks
    with a stack of its own, as `folder_walk` does, so a tree nested deeper than the interpreter recurses is listed
    too, never ended in a RecursionError; entering no link, it meets no folder twice and so needs no depth bound."""
    found: list[Path] = []
    pending = [folder]
    while pending:
        current = pending.pop()
        found.append(current)
        below = [Path(entry.path) for entry in _entries(current) if entry.is_dir(follow_symlinks=False)]
        pending += reversed([path for path in below if not skip(path)])
    return found
