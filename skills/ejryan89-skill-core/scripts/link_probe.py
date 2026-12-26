"""The one test of whether a path is a symbolic link or a Windows junction, for every skill that must never follow one.

A path is a link when its own metadata, never its target's, says so: a symbolic link, or, on Windows, any reparse
point, so a junction, a mount point, and a placeholder a sync client stands in for a file are each judged alike, since
each may lead somewhere the caller did not choose. Only Windows has the attribute, so elsewhere a link is a symbolic
link.

`is_link_or_junction` reads that metadata from the `lstat` result a listing already holds, or else with one `lstat`,
and lets an `OSError` through, for a caller that tells a missing path from an unreadable one. `is_plain_directory`
and `is_plain_file` fail closed: a path whose metadata cannot be read is neither. `link_text` reads where a link says
it leads, and names a link Windows cannot read rather than raising ValueError.
"""

from __future__ import annotations

import os
import stat

StrPath = str | os.PathLike[str]


def is_link_or_junction(path: StrPath, metadata: os.stat_result | None = None) -> bool:
    """Whether `path` is a symbolic link, a junction, or another reparse point, judged from `metadata` when given,
    which must be `path`'s own `lstat` result, or else from one `lstat` of it, whose `OSError` is raised."""
    if metadata is None:
        metadata = os.lstat(path)
    attributes = getattr(metadata, "st_file_attributes", 0)
    return stat.S_ISLNK(metadata.st_mode) or bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def is_link_kept_as_folder(path: StrPath, metadata: os.stat_result) -> bool:
    """Whether `path`, whose own `lstat` result is `metadata`, is a link Windows keeps as a folder, as it keeps one made
    to a folder, which no rename there replaces with a file. No link is one on Linux and macOS."""
    attributes = getattr(metadata, "st_file_attributes", 0)
    return is_link_or_junction(path, metadata) and bool(attributes & stat.FILE_ATTRIBUTE_DIRECTORY)


class UnreadableLink(OSError):
    """A link whose text cannot be read: Windows's os.readlink reads only a symbolic link or a junction, and raises
    ValueError for another reparse point, such as an app execution alias or a WSL link, whose target cannot be told.
    Its text is that reason."""


def link_text(path: StrPath) -> str:
    """The text of the link at `path`, as os.readlink gives it, repeated separators kept. A reparse point Windows
    cannot read raises UnreadableLink, an OSError, so a caller that catches the whole family names it; any other
    OSError, such as of a path that is no link, is raised as it is."""
    try:
        return os.readlink(path)  # noqa: PTH115 - Path.readlink collapses repeated separators in the target
    except ValueError as error:
        raise UnreadableLink(str(error)) from error


def is_plain_directory(path: StrPath, metadata: os.stat_result | None = None) -> bool:
    """Whether `path` is a directory that is no link or junction; False when its metadata cannot be read."""
    metadata = _own_metadata(path, metadata)
    return metadata is not None and stat.S_ISDIR(metadata.st_mode) and not is_link_or_junction(path, metadata)


def is_plain_file(path: StrPath, metadata: os.stat_result | None = None) -> bool:
    """Whether `path` is a regular file that is no link or reparse point; False when its metadata cannot be read."""
    metadata = _own_metadata(path, metadata)
    return metadata is not None and stat.S_ISREG(metadata.st_mode) and not is_link_or_junction(path, metadata)


def _own_metadata(path: StrPath, metadata: os.stat_result | None) -> os.stat_result | None:
    if metadata is not None:
        return metadata
    try:
        return os.lstat(path)
    except OSError:
        return None
