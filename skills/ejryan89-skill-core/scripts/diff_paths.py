"""The repository paths a git diff's file headers name, and the line each of its hunks starts at.

Git writes a path in a `--- a/<path>` or `+++ b/<path>` line, and in a `rename from`, `rename to`, `copy from`, or
`copy to` line, as is, unless it holds a byte outside printable ASCII, a double quote, or a backslash: then it writes
the whole name, its prefix included, between double quotes, each such byte escaped as `\\a`, `\\b`, `\\t`, `\\n`, `\\v`,
`\\f`, `\\r`, `\\"`, `\\\\`, or three octal digits. A `---` or `+++` path that holds a space ends with a tab, quoted or
not, so the name's end is plain however it ends. A script that reads those lines decodes the path here, so every reader
drops the same tab and undoes the same quoting, and one that writes them, as from a listing of changed files, quotes it
here.

A decoded path is the pull request author's to choose, and pathlib on Windows reads a backslash in it as a separator,
so a script that reads the file a diff names finds it through `snapshot_path`, which holds it inside the snapshot,
and every reader of a snapshot's file by its repository path judges the name with `unsafe_snapshot_name`, so the
snapshot readers apply one rule.
"""

from __future__ import annotations

import re
from pathlib import Path

from path_containment import resolved_path, within, written_refusal

# The bytes git escapes by a letter or by themselves rather than in octal.
ESCAPED_BYTES = {"a": 0x07, "b": 0x08, "t": 0x09, "n": 0x0A, "v": 0x0B, "f": 0x0C, "r": 0x0D, '"': 0x22, "\\": 0x5C}
OCTAL_DIGITS = frozenset("01234567")
# What no path a script reads by may hold: a backslash, which Windows reads as a separator, a character Windows
# reserves in a name, a control character, DEL among them, or a lone surrogate, which surrogateescape gives a byte that
# is not UTF-8, so the name has no exact spelling to open.
UNSAFE_CHARACTERS = re.compile(r'[\\:<>"|?*\x00-\x1f\x7f\udc80-\udcff]')
# The longest segment, in UTF-16 code units, any Windows file system holds: NTFS, ReFS, exFAT, and FAT32 all stop there.
MAX_SEGMENT_UNITS = 255
DRIVE = re.compile(r"^[A-Za-z]:")
# The header lines that name a copy's source and target, which mark a file's block as a copy's.
COPY_HEADERS = ("copy from ", "copy to ")
# A unified diff's hunk header, with the first line of its new side as the first group.
HUNK_HEADER = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


class DiffPathError(ValueError):
    """A quoted path git does not write."""


# What `unquote`, `header_path`, and `git_line_path` raise on a path git does not write.
CONTENT_ERRORS: tuple[type[Exception], ...] = (DiffPathError,)
# The functions that raise CONTENT_ERRORS on content.
CONTENT_READERS = ("unquote", "header_path", "git_line_path")


def unquote(value: str) -> str:
    """`value` with git's quoting undone, or as given when it is not quoted. The escaped bytes are decoded as UTF-8,
    with one U+FFFD for each byte that is not, as a diff read with `errors="replace"` holds an unquoted name.

    Raises DiffPathError for a quoted value with no closing quote, a bare quote inside, or an escape git does not
    write."""
    if not value.startswith('"'):
        return value
    if len(value) < 2 or not value.endswith('"'):
        raise DiffPathError(f"Malformed quoted diff path: {value!r}")
    body, raw, index = value[1:-1], bytearray(), 0
    while index < len(body):
        character = body[index]
        if character == '"':
            raise DiffPathError(f"Malformed quoted diff path: {value!r}")
        if character != "\\":
            raw += character.encode("utf-8")
            index += 1
            continue
        escape = body[index + 1 : index + 2]
        if escape in ESCAPED_BYTES:
            raw.append(ESCAPED_BYTES[escape])
            index += 2
        elif len(octal := body[index + 1 : index + 4]) == 3 and set(octal) <= OCTAL_DIGITS and octal < "400":
            raw.append(int(octal, 8))
            index += 4
        else:
            raise DiffPathError(f"Malformed quoted diff path: {value!r}")
    return raw.decode("utf-8", "replace")


def quote(value: str) -> str:
    """`value` as git writes a path with core.quotePath on, its default: as given when every byte of its UTF-8 is
    printable ASCII other than a double quote or a backslash, and otherwise between double quotes, each such byte
    escaped by a letter or by itself where git does that and in three octal digits elsewhere. A surrogate-escaped
    byte, the form a name that is not UTF-8 takes in `GitResult.stdout`, is written as that byte. `unquote` undoes it
    for a path that is UTF-8 and returns each byte that is not as U+FFFD, so a surrogate-escaped byte does not come
    back."""
    data = value.encode("utf-8", "surrogateescape")
    if all(0x20 <= byte < 0x7F and byte not in (0x22, 0x5C) for byte in data):
        return value
    letters = {byte: f"\\{letter}" for letter, byte in ESCAPED_BYTES.items()}
    return (
        '"'
        + "".join(letters.get(byte) or (chr(byte) if 0x20 <= byte < 0x7F else f"\\{byte:03o}") for byte in data)
        + '"'
    )


def header_text(value: str | None) -> str:
    """What git writes after `--- ` or `+++ ` for a path given with its `a/` or `b/` prefix, or None for the side an
    added or a deleted file has no file on: the path quoted as `quote` does, and a tab after a name holding a space.
    `header_path` reads it back."""
    if value is None:
        return "/dev/null"
    return quote(value) + ("\t" if " " in value else "")


def header_path(value: str) -> str | None:
    """The repository path a `--- ` or `+++ ` line names, given the line after those four characters: its line end and
    the tab git ends a name holding a space with, quoted or not, left off before git's quoting is undone, and its `a/`
    or `b/` prefix removed; None for `/dev/null`, the side an added or a deleted file has no file on. A name that ends
    in a space keeps it."""
    path = unquote(value.removesuffix("\n").removesuffix("\r").removesuffix("\t"))
    if path == "/dev/null":
        return None
    return path[2:] if path.startswith(("a/", "b/")) else path


def _escaped(text: str, index: int) -> bool:
    """Whether the character at `index` of a quoted name is escaped: whether an odd run of backslashes stands before
    it, since git writes a backslash of the name as two."""
    start = index
    while start > 0 and text[start - 1] == "\\":
        start -= 1
    return (index - start) % 2 == 1


def git_line_path(rest: str) -> str | None:
    """The path a `diff --git` line names, given the line after `diff --git `, when it names one: the second name when
    the first is quoted, after the first quote and space that no odd run of backslashes escapes, read as `header_path`
    reads a `+++` line's, or, when neither is, the second half of the line
    split into `a/<name> b/<name>` with both names of one length, so a name holding ` b/` splits where git wrote it;
    None when neither form gives a name, as for a rename or a copy whose names differ in length, which its header
    lines name instead.

    Raises DiffPathError for a quoted second name git does not write."""
    if rest.startswith('"'):
        closing = rest.find('" ', 1)
        while closing != -1 and _escaped(rest, closing):
            closing = rest.find('" ', closing + 1)
        return None if closing == -1 else header_path(rest[closing + 2 :])
    if (len(rest) - 5) % 2 == 0 and rest.startswith("a/"):
        size = (len(rest) - 5) // 2
        if rest[2 + size : 5 + size] == " b/":
            return rest[5 + size :]
    return None


def unsafe_snapshot_name(path: str) -> bool:
    """Whether a repository path names no file a snapshot can hold as written: one holding a character
    `UNSAFE_CHARACTERS` names, one with a `.` segment or a segment over `MAX_SEGMENT_UNITS` UTF-16 code units, or one
    ejryan89-skill-core's `path_containment.written_refusal` refuses, as an absolute, drive, empty, `..`,
    reserved-device, or trailing dot or space segment. It is every rule of the code-review snapshot's writer that does
    not depend on where the snapshot is written, so the writer leaves out each name it refuses, and it is the same on
    every platform, so a path refused on one is refused on all."""
    segments = path.split("/")
    return (
        bool(UNSAFE_CHARACTERS.search(path))
        or "." in segments
        or any(len(segment.encode("utf-16-le", "surrogatepass")) // 2 > MAX_SEGMENT_UNITS for segment in segments)
        or written_refusal(path) is not None
    )


def snapshot_path(root: Path, path: str) -> Path | None:
    """Where a decoded diff path lands in the snapshot at `root`, resolved, or None when it could land outside it or
    open something other than a file there: a name `unsafe_snapshot_name` refuses, and one that resolves outside the
    resolved root, as through a link, or cannot be resolved. A path through a link loop inside the root is left
    unresolved there, as `path_containment.resolved_path` leaves it on every Python version, so the caller's stat or
    read of it refuses it in the caller's own words."""
    if unsafe_snapshot_name(path):
        return None
    try:
        base = resolved_path(root)
        target = resolved_path(base.joinpath(*path.split("/")))
    except OSError:
        return None
    return target if within(target, base) else None
