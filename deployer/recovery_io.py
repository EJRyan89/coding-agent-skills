"""What recovery's steps read, write, and print, passed to each step: the disk, or a preview that never writes.

Recovery reconciles an interrupted run by steps that read what stands on disk, move and delete copies, and print why a
step stops. The dry run answers whether the next deployment's recovery will reconcile each run by running those same
steps, in recovery's order, against PreviewIO, which answers each read as the disk would after the writes the steps
made before it, holds those writes in memory instead of making them, and records the WARNING and ERROR lines the
steps print. Recovery and finalization pass DiskIO, which is the calls the steps made before they took one, so what
they do and print is unchanged.

What the preview cannot see is a write that fails while recovery acts, such as of a file another program holds open.
A read it cannot answer as the disk would, it records, so the dry run says it cannot tell rather than answer.
"""

from __future__ import annotations

import errno
import fnmatch
import os
import posixpath
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

import file_presence
import link_probe
from path_containment import within

from . import fsops, hashing, platform_support

Kind = Literal["a folder", "a file", "something else", "nothing"]


class RecoveryIO(Protocol):
    """Every read, write, and printed line of a recovery step."""

    def is_occupied(self, path: Path) -> bool: ...
    def is_directory(self, path: Path, *, other_is_absent: bool = False) -> bool: ...
    def is_link_or_junction(self, path: Path) -> bool: ...
    def kind_of(self, path: Path) -> Kind: ...
    def hash_present(self, path: Path) -> str | None: ...
    def left_out(self, path: Path) -> tuple[str, ...]: ...
    def matching(self, folder: Path, pattern: str) -> list[Path]: ...
    def canonical_directory(self, path: Path) -> str: ...
    def is_empty_folder(self, path: Path) -> bool: ...
    # fsops.move, named apart from it since the write policy reads a .move(target) on any receiver as Path.move.
    def relocate(self, source: Path, destination: Path) -> None: ...
    def remove(self, path: Path) -> None: ...
    def remove_empty_folder(self, path: Path) -> None: ...
    def make_directories(self, path: Path) -> None: ...
    def warn(self, message: str) -> None: ...
    def report(self, lines: Sequence[str]) -> None: ...
    def say(self, line: str) -> None: ...


def kind_on_disk(path: Path) -> Kind:
    """What stands at path, following no link: the caller has refused one already."""
    if file_presence.is_directory(path, other_is_absent=True):
        return "a folder"
    try:
        return "a file" if file_presence.is_present(path) else "nothing"
    except file_presence.NotAFile:
        return "something else"


def empty_folder_on_disk(path: Path) -> bool:
    """Whether a folder itself, never a link to one, stands at path holding nothing, as fsops.move's reservation of a
    folder's destination does until the rename replaces it. A path whose stat fails is no such folder, and a folder
    whose listing fails raises that OSError."""
    return link_probe.is_plain_directory(path) and not file_presence.listed(path)


def hash_on_disk(path: Path) -> str | None:
    """The hash of what is at `path`, or None when nothing is. A path whose metadata cannot be read raises its OSError
    rather than reading as absent, and content hashing refuses, such as a link inside it, raises its DeployError."""
    if not file_presence.is_occupied(path):
        return None
    return hashing.hash_path(path)


class DiskIO:
    """The disk itself: the calls each recovery step made before it took a RecoveryIO, printing as it did."""

    def is_occupied(self, path: Path) -> bool:
        return file_presence.is_occupied(path)

    def is_directory(self, path: Path, *, other_is_absent: bool = False) -> bool:
        return file_presence.is_directory(path, other_is_absent=other_is_absent)

    def is_link_or_junction(self, path: Path) -> bool:
        return platform_support.is_link_or_junction(path)

    def kind_of(self, path: Path) -> Kind:
        return kind_on_disk(path)

    def hash_present(self, path: Path) -> str | None:
        return hash_on_disk(path)

    def left_out(self, path: Path) -> tuple[str, ...]:
        return hashing.left_out(path)

    def matching(self, folder: Path, pattern: str) -> list[Path]:
        return file_presence.matching(folder, pattern)

    def canonical_directory(self, path: Path) -> str:
        return platform_support.canonical_directory(path)

    def is_empty_folder(self, path: Path) -> bool:
        return empty_folder_on_disk(path)

    def relocate(self, source: Path, destination: Path) -> None:
        fsops.move(source, destination)

    def remove(self, path: Path) -> None:
        fsops.remove(path)

    def remove_empty_folder(self, path: Path) -> None:
        fsops.remove_empty_folder(path)

    def make_directories(self, path: Path) -> None:
        fsops.make_directories(path)

    def warn(self, message: str) -> None:
        print(f"  WARNING: {message}", file=sys.stderr)

    def report(self, lines: Sequence[str]) -> None:
        print(*lines, sep="\n", file=sys.stderr)

    def say(self, line: str) -> None:
        print(line)


DISK = DiskIO()


@dataclass(frozen=True)
class _Entry:
    """What the preview holds at a path it changed: nothing (origin None, not made), what stood on disk at origin, or a
    folder it made, which holds nothing until something moves into it. `path` is spelled as the step that changed it
    spelled it, so a listing names it so."""

    path: Path
    origin: Path | None = None
    made: bool = False


@dataclass(frozen=True)
class _Found:
    """Where a read of a path lands: on disk at `disk`, nothing at all, or a folder the preview made."""

    disk: Path | None
    made: bool = False


class PreviewIO:
    """The disk as recovery's steps would leave it, kept in memory and never written.

    The preview holds, for each path a step moved, removed, or made, by platform_support.path_key, what stands there
    now. A read of any path is answered from its nearest changed ancestor, the path itself included: nothing below a
    removed path, a folder the preview made and nothing below it, or the disk at the path the moved thing came from,
    with the rest of the path appended, read when asked. A path with no changed ancestor is read from the disk. A read
    the disk refuses raises as it would in recovery, so the step fails as it would there.

    A move refuses a destination where something stands, with fsops.move's FileExistsError, and a source where
    nothing does, or a destination whose folder is not there, with the FileNotFoundError fsops.move raises, naming
    the source and then the destination. Following a link the preview moved into another folder is refused with an
    OSError naming the path, since a relative link there leads elsewhere than it did, and so is a hash or listing of a
    folder the preview changed something inside, and a path resolved through a copy it moved; recovery's steps hash
    and list only copies and roots they move whole. Each is a read the preview cannot answer as the disk would, not one
    recovery refuses, so the first is kept in `cannot_tell`, and the dry run says it cannot tell whether the run will
    be recovered, never that recovery stops.

    warn and report record their lines in `lines`, as recovery prints them, and print nothing; say, recovery's progress
    line, is dropped, since it never says why recovery stops.
    """

    def __init__(self) -> None:
        self._changed: dict[str, _Entry] = {}
        self.lines: list[str] = []
        self.cannot_tell: str | None = None

    # Where a path lands.

    def _key(self, path: Path) -> str:
        return platform_support.path_key(path)

    def _nearest(self, path: Path) -> tuple[Path, _Entry] | None:
        """The nearest changed ancestor of path, the path itself first, with what stands there."""
        for ancestor in (path, *path.parents):
            entry = self._changed.get(self._key(ancestor))
            if entry is not None:
                return ancestor, entry
        return None

    def _found(self, path: Path, *, follow: bool) -> _Found:
        """Where a read of path lands. follow says the read follows a link at path itself; a read of anything below a
        changed path follows the links on its way."""
        nearest = self._nearest(path)
        if nearest is None:
            return _Found(path)
        ancestor, entry = nearest
        rest = path.parts[len(ancestor.parts) :]
        if entry.origin is None:
            return _Found(None, made=entry.made and not rest)
        if (
            (rest or follow)
            and self._key(ancestor.parent) != self._key(entry.origin.parent)
            and platform_support.is_link_or_junction(entry.origin)
        ):
            raise self._cannot_tell("the preview cannot follow a link it moved to another folder", path)
        return _Found(entry.origin.joinpath(*rest))

    def _cannot_tell(self, reason: str, path: Path) -> OSError:
        """A read the preview cannot answer as the disk would, recorded in cannot_tell, the first one kept, and returned
        as the OSError the step fails with, since recovery itself would read the disk and might go on."""
        if self.cannot_tell is None:
            self.cannot_tell = f"{platform_support.normalize(path)}: {reason}"
        return OSError(errno.ENOTSUP, reason, os.fspath(path))

    def _below(self, path: Path) -> list[str]:
        """The keys of the changes below path, not path's own."""
        key = self._key(path)
        return [other for other in self._changed if within(other, key, strict=True)]

    def _refuse_changed_inside(self, path: Path) -> None:
        if self._below(path):
            raise self._cannot_tell("the preview cannot read a folder it changed something inside", path)

    # Reads.

    def is_occupied(self, path: Path) -> bool:
        found = self._found(path, follow=False)
        if found.disk is None:
            return found.made
        return file_presence.is_occupied(found.disk)

    def is_directory(self, path: Path, *, other_is_absent: bool = False) -> bool:
        found = self._found(path, follow=True)
        if found.disk is None:
            return found.made
        return file_presence.is_directory(found.disk, other_is_absent=other_is_absent)

    def is_link_or_junction(self, path: Path) -> bool:
        found = self._found(path, follow=False)
        return found.disk is not None and platform_support.is_link_or_junction(found.disk)

    def kind_of(self, path: Path) -> Kind:
        found = self._found(path, follow=True)
        if found.disk is None:
            return "a folder" if found.made else "nothing"
        return kind_on_disk(found.disk)

    def hash_present(self, path: Path) -> str | None:
        # Hashing refuses a link at the path without following it, so a moved link hashes as it did where it stood.
        found = self._found(path, follow=False)
        if found.disk is None:
            return hashing.tree_hash({}) if found.made else None  # a made folder holds no file
        self._refuse_changed_inside(path)
        return hash_on_disk(found.disk)

    def left_out(self, path: Path) -> tuple[str, ...]:
        found = self._found(path, follow=False)
        if found.disk is None:
            return ()
        self._refuse_changed_inside(path)
        return hashing.left_out(found.disk)

    def matching(self, folder: Path, pattern: str) -> list[Path]:
        """What file_presence.matching finds for a pattern of one name in folder, after the preview's changes."""
        if "/" in pattern or pattern == "**":
            raise ValueError(f"the preview matches a pattern of one name, not {pattern!r}")
        found = self._found(folder, follow=True)
        listed = [] if found.disk is None else file_presence.matching(found.disk, pattern)
        folder_key = self._key(folder)
        changed = [entry for entry in self._changed.values() if self._key(entry.path.parent) == folder_key]
        # What the preview changed in the folder answers for itself, whatever the disk lists under its name.
        changed_names = {self._key(entry.path) for entry in changed}
        result = [folder / path.name for path in listed if self._key(folder / path.name) not in changed_names]
        result.extend(
            entry.path
            for entry in changed
            if (entry.origin is not None or entry.made) and fnmatch.fnmatch(entry.path.name, pattern)
        )
        return sorted(result)

    def is_empty_folder(self, path: Path) -> bool:
        """Whether a folder itself stands at path holding nothing once the preview's changes are made: one the preview
        made, or one on disk, each with what the preview moved into it, made in it, or took from it."""
        found = self._found(path, follow=False)
        if found.disk is None:
            if not found.made:
                return False
            held: set[str] = set()
        elif empty_folder_on_disk(found.disk):
            held = set()
        elif link_probe.is_plain_directory(found.disk):
            held = {self._key(path / entry.name) for entry in file_presence.listed(found.disk)}
        else:
            return False
        folder_key = self._key(path)
        for entry in self._changed.values():
            if self._key(entry.path.parent) == folder_key:
                if entry.origin is not None or entry.made:
                    held.add(self._key(entry.path))
                else:
                    held.discard(self._key(entry.path))
        return not held

    def canonical_directory(self, path: Path) -> str:
        nearest = self._nearest(path)
        if nearest is None:
            return platform_support.canonical_directory(path)
        ancestor, entry = nearest
        rest = path.parts[len(ancestor.parts) :]
        if entry.origin is not None and (rest or platform_support.is_link_or_junction(entry.origin)):
            # realpath would follow what stands below the moved copy, or the link it is, from where it stood.
            raise self._cannot_tell("the preview cannot resolve a path through a copy it moved", path)
        # Nothing stands at a removed path, and a made folder holds nothing the preview did not put there, so realpath
        # would resolve the rest by name, below the folder that holds it.
        return posixpath.join(self.canonical_directory(ancestor.parent), ancestor.name, *rest)

    # Writes, kept in memory.

    def _set(self, path: Path, entry: _Entry) -> None:
        for other in self._below(path):
            del self._changed[other]
        self._changed[self._key(path)] = entry

    def _moved_inside(self, source: Path, destination: Path) -> Iterator[tuple[Path, _Entry]]:
        """The changes below source, as they stand once source is at destination."""
        for key in self._below(source):
            entry = self._changed[key]
            moved = destination.joinpath(*entry.path.parts[len(source.parts) :])
            yield moved, _Entry(moved, entry.origin, entry.made)

    def relocate(self, source: Path, destination: Path) -> None:
        if self.is_occupied(destination):
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), os.fspath(destination))
        found = self._found(source, follow=False)
        missing = (found.disk is None and not found.made) or (
            found.disk is not None and not file_presence.is_occupied(found.disk)
        )
        # A rename makes no folder on the way, so one into a folder that is not there fails too, and fsops.move names
        # both paths, the source first, whichever is missing.
        if missing or not self.is_directory(destination.parent):
            raise FileNotFoundError(
                errno.ENOENT, os.strerror(errno.ENOENT), os.fspath(source), None, os.fspath(destination)
            )
        inside = list(self._moved_inside(source, destination))
        self._set(destination, _Entry(destination, found.disk, found.made))
        for moved, entry in inside:
            self._changed[self._key(moved)] = entry
        self._set(source, _Entry(source))

    def remove(self, path: Path) -> None:
        self._set(path, _Entry(path))

    def remove_empty_folder(self, path: Path) -> None:
        """Remove an empty folder as fsops.remove_empty_folder does, refusing one that holds anything with the
        platform's OSError."""
        if not self.is_empty_folder(path):
            raise OSError(errno.ENOTEMPTY, os.strerror(errno.ENOTEMPTY), os.fspath(path))
        self._set(path, _Entry(path))

    def make_directories(self, path: Path) -> None:
        missing: list[Path] = []
        for folder in (path, *path.parents):
            if self.is_directory(folder, other_is_absent=True):
                break
            if self.is_occupied(folder):
                raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), os.fspath(folder))
            missing.append(folder)
        for folder in reversed(missing):
            self._set(folder, _Entry(folder, made=True))

    # Lines, recorded.

    def warn(self, message: str) -> None:
        self.lines.append(f"  WARNING: {message}")

    def report(self, lines: Sequence[str]) -> None:
        self.lines.extend(lines)

    def say(self, line: str) -> None:
        del line  # Progress lines say what recovery does, never why it stops.
