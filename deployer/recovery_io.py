"""What recovery's steps read, write, and print, passed to each step: the disk, or a preview that never writes.

Recovery reconciles an interrupted run by steps that read what stands on disk, move and delete copies, and print why a
step stops. The dry run answers whether the next deployment's recovery will reconcile each run by running those same
steps, in recovery's order, against PreviewIO, which answers each read as the disk would after the writes the steps
made before it, holds those writes in memory instead of making them, and records the WARNING and ERROR lines the
steps print. Recovery and finalization pass DiskIO, which is the calls the steps made before they took one, so what
they do and print is unchanged.

A write this account's own access refuses, the preview refuses as the disk would. What it cannot see is a write that
fails for another reason while recovery acts, such as of a file another program holds open. A read it cannot answer as
the disk would, it records, so the dry run says it cannot tell rather than answer.
"""

from __future__ import annotations

import errno
import os
import posixpath
import sys
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

import file_presence
from path_containment import within

from . import fsops, hashing, platform_support

Kind = Literal["a folder", "a file", "something else", "nothing"]


class RecoveryIO(Protocol):
    """Every read, write, and printed line of a recovery step."""

    def is_occupied(self, path: Path) -> bool: ...
    def is_directory(self, path: Path, *, other_is_absent: bool = False) -> bool: ...
    def is_link_or_junction(self, path: Path) -> bool: ...
    def kind_of(self, path: Path) -> Kind: ...
    # Each takes the hash the run's journal holds for the copy, if any, as hashing.matches_recorded judges it.
    def hash_present(self, path: Path, journaled: str | None = None) -> str | None: ...
    def digests_present(self, path: Path, journaled: str | None = None) -> dict[str, str] | None: ...
    def left_out(self, path: Path) -> tuple[str, ...]: ...
    def matching(self, folder: Path, pattern: str) -> list[Path]: ...
    def listing(self, folder: Path) -> list[Path]: ...
    def canonical_directory(self, path: Path) -> str: ...
    # fsops.move, named apart from it since the write policy reads a .move(target) on any receiver as Path.move.
    def relocate(self, source: Path, destination: Path) -> None: ...
    def remove(self, path: Path) -> None: ...
    def remove_file(self, path: Path) -> None: ...
    def remove_empty_folder(self, path: Path) -> None: ...
    def make_directories(self, path: Path) -> None: ...
    # The complete lines of a run's journal, and a line appended to it, as a deletion records what it deletes.
    def recorded_lines(self, journal_file: Path) -> list[str]: ...
    def record_line(self, journal_file: Path, line: str) -> None: ...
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


def hash_on_disk(path: Path, journaled: str | None = None) -> str | None:
    """The hash of what is at `path`, or None when nothing is: `journaled` when hashing.matches_recorded finds the copy
    unchanged by it. A path whose metadata cannot be read raises its OSError rather than reading as absent, and content
    hashing refuses, such as a link inside it, raises its DeployError."""
    if not file_presence.is_occupied(path):
        return None
    existing = hashing.hash_path(path)
    return journaled if journaled is not None and hashing.matches_recorded(path, existing, journaled) else existing


def digests_on_disk(path: Path, journaled: str | None = None) -> dict[str, str] | None:
    """hashing.journaled_digests of what is at `path`, or None when nothing is, refused as hash_on_disk refuses it."""
    if not file_presence.is_occupied(path):
        return None
    return hashing.journaled_digests(path, journaled)


def complete_lines(text: str) -> list[str]:
    """The lines of a journal's text that end with their newline: a last line without one was cut off by an
    interruption, and recovery drops it before it appends a line."""
    return text.split("\n")[:-1]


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

    def hash_present(self, path: Path, journaled: str | None = None) -> str | None:
        return hash_on_disk(path, journaled)

    def digests_present(self, path: Path, journaled: str | None = None) -> dict[str, str] | None:
        return digests_on_disk(path, journaled)

    def left_out(self, path: Path) -> tuple[str, ...]:
        return hashing.left_out(path)

    def matching(self, folder: Path, pattern: str) -> list[Path]:
        return file_presence.matching(folder, pattern)

    def listing(self, folder: Path) -> list[Path]:
        return list(folder.iterdir())

    def canonical_directory(self, path: Path) -> str:
        return platform_support.canonical_directory(path)

    def relocate(self, source: Path, destination: Path) -> None:
        fsops.move(source, destination)

    def remove(self, path: Path) -> None:
        fsops.remove(path)

    def remove_file(self, path: Path) -> None:
        fsops.remove_file(path)

    def remove_empty_folder(self, path: Path) -> None:
        fsops.remove_empty_folder(path)

    def make_directories(self, path: Path) -> None:
        fsops.make_directories(path)

    def recorded_lines(self, journal_file: Path) -> list[str]:
        return complete_lines(journal_file.read_text(encoding="utf-8", errors="replace"))

    def record_line(self, journal_file: Path, line: str) -> None:
        fsops.append_line(journal_file, line)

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
    the source and then the destination. A write in a place platform_support.refused_write refuses this account raises
    the disk's PermissionError. Following a link the preview moved into another folder is refused with an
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
        self._recorded: dict[str, list[str]] = {}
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

    def hash_present(self, path: Path, journaled: str | None = None) -> str | None:
        # Hashing refuses a link at the path without following it, so a moved link hashes as it did where it stood.
        found = self._found(path, follow=False)
        if found.disk is None:
            return hashing.tree_hash({}) if found.made else None  # a made folder holds no file
        self._refuse_changed_inside(path)
        return hash_on_disk(found.disk, journaled)

    def digests_present(self, path: Path, journaled: str | None = None) -> dict[str, str] | None:
        found = self._found(path, follow=False)
        if found.disk is None:
            return {} if found.made else None
        self._refuse_changed_inside(path)
        return digests_on_disk(found.disk, journaled)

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
        asked = folder if found.disk is None else found.disk
        return self._after_changes(folder, listed, lambda name: platform_support.name_matches(name, pattern, asked))

    def listing(self, folder: Path) -> list[Path]:
        """What DiskIO.listing gives for folder after the preview's changes."""
        found = self._found(folder, follow=True)
        if found.disk is None:
            if found.made:
                return self._after_changes(folder, [], lambda name: True)
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), os.fspath(folder))
        return self._after_changes(folder, list(found.disk.iterdir()), lambda name: True)

    def _after_changes(self, folder: Path, listed: list[Path], wanted: Callable[[str], bool]) -> list[Path]:
        """The paths `listed` names in folder, as the disk gave them, after the preview's changes in folder: what the
        preview changed there answers for itself, whatever the disk lists under its name, and what it moved or made
        there and `wanted` takes is added."""
        folder_key = self._key(folder)
        changed = [entry for entry in self._changed.values() if self._key(entry.path.parent) == folder_key]
        changed_names = {self._key(entry.path) for entry in changed}
        result = [folder / path.name for path in listed if self._key(folder / path.name) not in changed_names]
        result.extend(
            entry.path for entry in changed if (entry.origin is not None or entry.made) and wanted(entry.path.name)
        )
        return sorted(result)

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

    def _refuse_unwritable(self, place: Path, named: Path, destination: Path | None = None) -> None:
        """Raise the PermissionError the disk would for a write of `named`, and a move's `destination`, in `place`. A
        place the preview made is this account's own."""
        found = self._found(place, follow=True)
        refusal = None if found.disk is None else platform_support.refused_write(found.disk)
        if refusal is not None:
            second = None if destination is None else os.fspath(destination)
            raise PermissionError(refusal.errno, refusal.strerror, os.fspath(named), None, second)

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
        written_in = [source.parent, destination.parent]
        if self._key(source.parent) != self._key(destination.parent) and not self.is_link_or_junction(source):
            # A folder moved into another records which folder holds it, so the move writes in it too.
            written_in += [source] if self.is_directory(source, other_is_absent=True) else []
        for place in written_in:
            self._refuse_unwritable(place, source, destination)
        inside = list(self._moved_inside(source, destination))
        self._set(destination, _Entry(destination, found.disk, found.made))
        for moved, entry in inside:
            self._changed[self._key(moved)] = entry
        self._set(source, _Entry(source))

    def remove(self, path: Path) -> None:
        self._set(path, _Entry(path))

    def remove_file(self, path: Path) -> None:
        if not self.is_occupied(path):
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), os.fspath(path))
        self._refuse_unwritable(path.parent, path)
        self._set(path, _Entry(path))

    def remove_empty_folder(self, path: Path) -> None:
        """fsops.remove_empty_folder's refusal of a folder that holds anything, after the preview's changes."""
        if self.listing(path):
            raise OSError(errno.ENOTEMPTY, os.strerror(errno.ENOTEMPTY), os.fspath(path))
        self._refuse_unwritable(path.parent, path)
        self._set(path, _Entry(path))

    def recorded_lines(self, journal_file: Path) -> list[str]:
        """The journal's complete lines on disk, then each line the preview recorded in it."""
        found = self._found(journal_file, follow=False)
        on_disk = [] if found.disk is None else DISK.recorded_lines(found.disk)
        return [*on_disk, *self._recorded.get(self._key(journal_file), [])]

    def record_line(self, journal_file: Path, line: str) -> None:
        self._refuse_unwritable(journal_file, journal_file)
        self._recorded.setdefault(self._key(journal_file), []).append(line)

    def make_directories(self, path: Path) -> None:
        missing: list[Path] = []
        for folder in (path, *path.parents):
            if self.is_directory(folder, other_is_absent=True):
                break
            if self.is_occupied(folder):
                raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), os.fspath(folder))
            missing.append(folder)
        if missing:
            self._refuse_unwritable(missing[-1].parent, missing[-1])
        for folder in reversed(missing):
            self._set(folder, _Entry(folder, made=True))

    # Lines, recorded.

    def warn(self, message: str) -> None:
        self.lines.append(f"  WARNING: {message}")

    def report(self, lines: Sequence[str]) -> None:
        self.lines.extend(lines)

    def say(self, line: str) -> None:
        del line  # Progress lines say what recovery does, never why it stops.
