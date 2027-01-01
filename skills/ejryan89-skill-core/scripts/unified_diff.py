"""The files a unified diff changes: each file's paths, where its head lands under a root, and its hunks; and the lines
a review's condition names the paths it refused by.

A review's conditions read a pull request's diff through it, and implement-change's local checks read the change since
the base through it, so all take a diff's files, its renames and copies, and its refused paths alike. A condition that
judges nothing in a refused path keeps its route open and names the path to its reviewer, since the pull request's
author chose it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import json_writer
from diff_paths import COPY_HEADERS, DiffPathError, git_line_path, header_path, snapshot_path, unquote

# The mark an editor may write at a text's start, before what would be its first `diff --git` line.
BYTE_ORDER_MARK = "\ufeff"
# The bytes of the lines naming what a review's condition could not read, an eighth of what a review gives a
# condition's file, so what the condition found still fits beside them.
UNREAD_BYTES = 4 * 1024
# The line code-review-core's `files_diff` ends a file's block with when GitHub's files API counts changed lines in it
# and gives no patch, without which the block reads as an empty file's or a mode change's. No path or line of content
# makes one: a path stands after its header's own words, and content after a hunk header.
PATCH_LEFT_OUT_NOTE = "GitHub gives no patch for this file's changed lines"


@dataclass(frozen=True)
class FileDiff:
    """One file's part of a unified diff: the paths its headers name, where the head's lands in the snapshot, its
    hunks, and, for a copy, its source."""

    old: str | None  # the path before the change: None for an added file, a copy's target included
    new: str | None  # the path at the head: None for a deleted file
    head: Path | None  # where `new` lands in the snapshot, the one place a condition reads the file from
    lines: tuple[str, ...]  # its lines from its first hunk header on, a copy's against its source
    copied_from: str | None = None  # a copy's source, which the change keeps; None for every other file
    left_out: bool = False  # whether the file has changed lines the diff does not give, as PATCH_LEFT_OUT_NOTE says

    @property
    def path(self) -> str:
        """The path a reviewer knows the file by: the head's, or a deleted file's old one."""
        return self.new or self.old or ""


def read_files(text: str, root: Path) -> tuple[list[FileDiff], list[str]]:
    """Each file a unified diff changes, in diff order, and each path refused, once.

    A file's paths come from its `---`, `+++`, `rename from`, `rename to`, `copy from`, and `copy to` lines before its
    first hunk, decoded through diff_paths; inside a hunk, an added line that begins `++ ` or a removed one that begins
    `-- ` is content. A file none of those lines names, as git writes an empty or a binary file added or deleted and a
    mode change, takes its path from its `diff --git` line, through diff_paths' `git_line_path`, for both sides, or
    for the new side alone after a `new file mode` line and the old side alone after a `deleted file mode` one.
    A copy, named by its `copy from` or `copy to` lines, is a file the change adds at its target: its `old` is None,
    and `copied_from` names its source, which stays.
    A file whose header holds PATCH_LEFT_OUT_NOTE is `left_out`: lines of it changed, though it has none here.
    A file any of whose paths `snapshot_path` refuses, as one that could land outside the snapshot at `root`, is left
    out whole and its path refused, so no condition reads it or names it.

    It reads any text: text with no `diff --git` line and no `---`, `+++`, rename, or copy line, an empty one included,
    changes no file, and one byte-order mark at its start is left off, so the `diff --git` line after it opens its
    file. Other text before the first such line is no file's own unless a `---`, `+++`, rename, or copy line there
    names one: then it is that file's block, with no `diff --git` line to fall back on. A diff cut off part way is
    read as the files and lines it holds, and anything after a hunk's last line, a NUL byte included, is that hunk's
    content.

    Raises DiffPathError for a path git's quoting cannot undo, and for a file no line places: one whose `diff --git`
    line gives no path and no header line names one, as a line cut off part way, or a copy or a rename no line
    names the target of; so a file is read or refused, never passed over."""
    files: list[FileDiff] = []
    refused: list[str] = []
    # Split on each `diff --git` line, kept as the text after `diff --git `, so a block alternates with its line; the
    # text before the first is a block with no such line.
    parts = re.split(r"^diff --git (.*)$", text.replace("\r\n", "\n").removeprefix(BYTE_ORDER_MARK), flags=re.MULTILINE)
    blocks: list[tuple[str | None, str]] = [(None, parts[0]), *zip(parts[1::2], parts[2::2], strict=True)]
    for named, section in blocks:
        lines = section.split("\n")
        first = next((index for index, line in enumerate(lines) if line.startswith("@@")), len(lines))
        paths = _file_paths(named, lines[:first])
        if paths is None:
            continue
        old, new, copied_from = paths
        landed = {path: snapshot_path(root, path) for path in (new, old, copied_from) if path is not None}
        unsafe = next((path for path, place in landed.items() if place is None), None)
        if unsafe is not None:
            if unsafe not in refused:
                refused.append(unsafe)
            continue
        head = None if new is None else landed[new]
        left_out = PATCH_LEFT_OUT_NOTE in lines[:first]
        files.append(FileDiff(old, new, head, tuple(lines[first:]), copied_from, left_out))
    return files, refused


def _file_paths(named: str | None, header: list[str]) -> tuple[str | None, str | None, str | None] | None:
    """A file's old and new paths and a copy's source, from its header lines before its first hunk, or else from
    `named`, its `diff --git` line after `diff --git `; None for text before the first such line, `named` None, when
    no header line there names a path."""
    old = new = None
    for line in header:
        if line.startswith("--- "):
            old = header_path(line[4:])
        elif line.startswith("+++ "):
            new = header_path(line[4:])
        elif line.startswith(("rename from ", "copy from ")):
            old = unquote(line.split(" from ", 1)[1])
        elif line.startswith(("rename to ", "copy to ")):
            new = unquote(line.split(" to ", 1)[1])
    if any(line.startswith(COPY_HEADERS) for line in header):
        if new is None:
            raise DiffPathError(f"Diff block without a resolvable path: a copy naming no target, diff --git {named!r}")
        return None, new, old
    if new is None and any(line.startswith("rename from ") for line in header):
        raise DiffPathError(f"Diff block without a resolvable path: a rename naming no target, diff --git {named!r}")
    if old is None and new is None:
        if named is None:
            return None
        path = git_line_path(named)
        if path is None:
            raise DiffPathError(f"Diff block without a resolvable path: diff --git {named!r}")
        added = any(line.startswith("new file mode ") for line in header)
        deleted = any(line.startswith("deleted file mode ") for line in header)
        return None if added else path, None if deleted else path, None
    return old, new, None


def refusal_line(path: str, unread: str) -> str:
    """The line a condition writes for its reviewer for a path `read_files` refused, the path quoted as JSON so it
    stays one line, saying what of the file went `unread`."""
    return (
        f"REFUSED {json_writer.dumps(path)}: a path that could name a file outside the snapshot, so {unread}; judge it "
        "from the diff"
    )


def unread_lines(lines: list[str]) -> str:
    """The lines naming the files a condition refused or could not read, for the top of the file its reviewer reads,
    each ending a line, while they stay within UNREAD_BYTES, then an OMITTED line counting the rest. The author writes
    the paths, so no number or length of them pushes what the condition found past the bound a review gives the
    file, and the reviewer still learns that more went unread."""
    written: list[str] = []
    size = 0
    for line in lines:
        size += len(line.encode("utf-8")) + 1
        if size > UNREAD_BYTES:
            break
        written.append(f"{line}\n")
    left_out = len(lines) - len(written)
    return "".join(written) + (f"OMITTED {left_out} more files not read\n" if left_out else "")
