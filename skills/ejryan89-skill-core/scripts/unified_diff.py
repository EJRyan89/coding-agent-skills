"""The one reader of the files a unified diff changes: each file's paths, where its head lands under a root, and its
hunks.

review-repository's conditions read a pull request's diff through it, and implement-change's local checks read the
change since the base through it, so both take a diff's files, its renames and copies, and its refused paths alike.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from diff_paths import header_path, snapshot_path, unquote


@dataclass(frozen=True)
class FileDiff:
    """One file's part of a unified diff: the paths its headers name, where the head's lands in the snapshot, and
    its hunks."""

    old: str | None  # the path before the change: None for an added file
    new: str | None  # the path at the head: None for a deleted file
    head: Path | None  # where `new` lands in the snapshot, the one place a condition reads the file from
    lines: tuple[str, ...]  # its lines from its first hunk header on

    @property
    def path(self) -> str:
        """The path a reviewer knows the file by: the head's, or a deleted file's old one."""
        return self.new or self.old or ""


def read_files(text: str, root: Path) -> tuple[list[FileDiff], list[str]]:
    """Each file a unified diff changes, in diff order, and each path refused, once.

    A file's paths come from its `---`, `+++`, `rename from`, `rename to`, `copy from`, and `copy to` lines before its
    first hunk, decoded through diff_paths; inside a hunk, an added line that begins `++ ` or a removed one that begins
    `-- ` is content.
    A file any of whose paths `snapshot_path` refuses, as one that could land outside the snapshot at `root`, is left
    out whole and its path refused, so no condition reads it or names it.

    It reads any text: text with no `diff --git` line, an empty one included, changes no file, and text before the
    first such line is no file's own, so a byte-order mark there leaves that file's `---` and `+++` lines naming it. A
    diff cut off part way is read as the files and lines it holds, and anything after a hunk's last line, a NUL byte
    included, is that hunk's content."""
    files: list[FileDiff] = []
    refused: list[str] = []
    for section in re.split(r"^diff --git .*$", text.replace("\r\n", "\n"), flags=re.MULTILINE):
        lines = section.split("\n")
        first = next((index for index, line in enumerate(lines) if line.startswith("@@")), len(lines))
        old = new = None
        for line in lines[:first]:
            if line.startswith("--- "):
                old = header_path(line[4:])
            elif line.startswith("+++ "):
                new = header_path(line[4:])
            elif line.startswith(("rename from ", "copy from ")):
                old = unquote(line.split(" from ", 1)[1])
            elif line.startswith(("rename to ", "copy to ")):
                new = unquote(line.split(" to ", 1)[1])
        if old is None and new is None:
            continue
        landed = {path: snapshot_path(root, path) for path in (new, old) if path is not None}
        unsafe = next((path for path, place in landed.items() if place is None), None)
        if unsafe is not None:
            if unsafe not in refused:
                refused.append(unsafe)
            continue
        files.append(FileDiff(old, new, None if new is None else landed[new], tuple(lines[first:])))
    return files, refused
