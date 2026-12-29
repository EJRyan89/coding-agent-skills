"""What a checkout has changed since a commit, committed, staged, unstaged, or untracked, read without writing the
checkout's index: the one listing every skill script and tool that compares a commit with the working tree uses.

A working-tree `git diff` refreshes each index entry whose stat data no longer matches its file and writes the index
back under its lock, and `--no-optional-locks` does not stop it, so a commit made in the same checkout during the read
fails on the lock. `changed_since` reads `git diff --raw` with `diff.autoRefreshIndex` off (`NO_REFRESH`), which writes
nothing. That read does not compare content for an entry whose stat data moved, such as a file touched but unchanged: it
lists it as modified with the working tree's object unnamed (all zeros). For that shape alone, status `M` with equal
modes, the listing asks git what it would store for the file and drops the entry when that is the commit's object. What
git stores depends on the file's index entry, since a line-ending conversion git decides by itself leaves a file alone
whose object there already holds CRLF, which `git hash-object` does not look at; so `git update-index --info-only`
answers, on a throwaway copy of the index, and neither the checkout's index nor its objects are written. A link is
hashed from its own text as git stores it (`stored_link_text`). Each path is examined through ejryan89-skill-core's
`TreeReader` bound to the checkout's top, so nothing outside the checkout is reached: a path the reader refuses, as one
below a link leading out, and a link whose text cannot be read are kept as git lists them, and so is every other record:
a submodule, whose shape can be the same, is judged by git from its checked-out commit and never from stat data, and a
tracked file now something other than a regular file or a link, such as a folder or a FIFO, is a change and is never
opened. The result is what git's own refreshing diff lists. `git status` also names a file whose new line endings give
it another size though git would store the same object.

Untracked files come from `git_worktrees.untracked_files`, which takes no lock and leaves out the AppleDouble sidecars
macOS writes on a FAT, exFAT, or SMB volume and the `.DS_Store` Finder writes, with the status `?`.
Renames are not found, so a rename is its deletion and its addition. A patch read compares content itself, so a
caller that reads a patch only puts `NO_REFRESH` before its `diff`.

A git that fails raises the client's `GitError`, a file git cannot read included, and so does an index that cannot be
copied and a raw record that does not read as git's raw form, rather than being guessed at.
"""

from __future__ import annotations

import os
import re
import stat
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import git_worktrees
import private_folder
from atomic_file import read_refusals, while_refused
from git_client import (
    NO_HOOKS,
    NO_MONITOR,
    GitClient,
    GitError,
    GitResult,
    nul_fields,
    output_line,
    subprocess_runner,
)
from path_containment import text_without_extended_prefix
from tree_reader import TreeReader, TreeRefused

PRESENCE_ALLOWED = {
    "_unchanged": (
        "a link whose text cannot be read, such as a reparse point Windows cannot read, stays in the listing as the "
        "change git named, so its failed read is never taken for an unchanged link or for nothing there"
    ),
}

# Turns off the index refresh a working-tree diff otherwise writes back under the index's lock.
NO_REFRESH = ("-c", "diff.autoRefreshIndex=false")
# Keeps a command on the throwaway index to that file: no hook in the hooks folder and no file system monitor runs, a
# split index writes no shared part beside the checkout's own, and a sparse index stores no tree among the checkout's
# objects. A hook the configuration names (`hook.<name>.command`) still runs, given the copy as its index, as it does at
# any git command that writes one.
ONLY_THE_COPY = (
    *("-c", f"core.hooksPath={NO_HOOKS}"),
    *("-c", f"core.fsmonitor={NO_MONITOR}"),
    *("-c", "core.splitIndex=false"),
    *("-c", "index.sparse=false"),
)
SUBMODULE = "160000"
LINK = "120000"
UNTRACKED = "?"
# `:<old mode> <new mode> <old object> <new object> <status>`, the header of one `--raw -z` record without renames.
RAW_RECORD = re.compile(
    r":(?P<old>[0-7]{6}) (?P<new>[0-7]{6}) (?P<before>[0-9a-f]+) (?P<after>[0-9a-f]+) (?P<status>[A-Z])"
)


@dataclass(frozen=True)
class Change:
    """One changed path: git's status letter (`A`, `D`, `M`, `T`, `U`), or `?` for an untracked file."""

    status: str
    path: str


@dataclass(frozen=True)
class _Record:
    old_mode: str
    new_mode: str
    before: str
    after: str
    status: str
    path: str

    def unhashed(self) -> bool:
        """Whether git listed this entry from its stat data alone, without hashing the working tree's file."""
        return (
            self.status == "M"
            and self.old_mode == self.new_mode
            and self.old_mode != SUBMODULE
            and not self.after.strip("0")
        )


def changed_since(client: GitClient, directory: str | Path, commit: str, *pathspecs: str) -> list[Change]:
    """Each path in the checkout at `directory` that differs from `commit`, or is untracked, named from the checkout's
    top and limited to `pathspecs`, each read from the top, sorted by path. A GitError when either listing is cut short,
    its last field with no NUL after it, or a record does not read as git's raw form; a TypeError for an
    isolated client."""
    if client.isolated:
        raise TypeError(
            "changed_since takes no isolated GitClient: it reads a copy of the index through a runner of its own, "
            "which an isolated client does not take"
        )
    scope = [f"{git_worktrees.TOP}{pathspec}" for pathspec in pathspecs]
    listing = client.output(
        [*NO_REFRESH, "diff", "--raw", "-z", "--no-abbrev", "--no-renames", commit, "--", *scope],
        directory=directory,
    )
    records = _records(listing)
    unchanged = _unchanged(client, directory, commit, [record for record in records if record.unhashed()])
    found = [Change(record.status, record.path) for record in records if record.path not in unchanged]
    found += [Change(UNTRACKED, path) for path in git_worktrees.untracked_files(client, directory, *pathspecs)]
    return sorted(found, key=lambda change: change.path)


def _records(listing: str) -> list[_Record]:
    fields = nul_fields(listing, "git diff")
    if len(fields) % 2:
        raise GitError(f"unreadable diff record: {fields[-1]!r} names no path")
    records: list[_Record] = []
    for header, path in zip(fields[::2], fields[1::2], strict=True):
        matched = RAW_RECORD.fullmatch(header)
        if matched is None or not path:
            raise GitError(f"unreadable diff record: {header!r}")
        old, new, before, after, status = matched.group("old", "new", "before", "after", "status")
        records.append(_Record(old, new, before, after, status, path))
    return records


def _unchanged(client: GitClient, directory: str | Path, commit: str, records: list[_Record]) -> set[str]:
    """The paths among `records` for which git would store the object `commit` holds."""
    if not records:
        return set()
    top = Path(output_line(client.output(["rev-parse", "--show-toplevel"], directory=directory)))
    reader = TreeReader(top)
    files: list[str] = []
    same: set[str] = set()
    for record in records:
        kind = _kind(reader, top / record.path)
        if record.old_mode == LINK and kind == "link":
            try:
                text = stored_link_text(reader.link_text(top / record.path))
            except OSError:
                # A link whose text cannot be read, a reparse point Windows cannot read included, is a change, as git
                # listed it.
                continue
            hashed = output_line(client.output(["hash-object", "--stdin"], directory=top, input_bytes=text))
            if hashed == record.before:
                same.add(record.path)
        elif kind == "file":
            # A link among them is one git checked out as a file, where core.symlinks is off.
            files.append(record.path)
    if files:
        same |= set(files) - _stored_otherwise(client, top, commit, files)
    return same


def _stored_otherwise(client: GitClient, top: Path, commit: str, files: list[str]) -> set[str]:
    """The paths for which git would store another object than `commit` holds, `files` read from the working tree and
    every other path from the index."""
    index = Path(
        output_line(client.output(["rev-parse", "--path-format=absolute", "--git-path", "index"], directory=top))
    )
    try:
        with tempfile.TemporaryDirectory(prefix="git-index-", dir=private_folder.temporary_directory()) as folder:
            copy = Path(folder) / "index"
            _copy_index(index, copy)
            own = _client_on(copy, client.timeout)
            given = "".join(f"{path}\0" for path in files).encode("utf-8", "surrogateescape")
            own.output(
                [*ONLY_THE_COPY, "update-index", "-z", "--info-only", "--stdin"], directory=top, input_bytes=given
            )
            listing = own.output(
                [*ONLY_THE_COPY, "diff", "-z", "--cached", "--raw", "--no-abbrev", "--no-renames", commit, "--"],
                directory=top,
            )
    except OSError as exc:
        raise GitError(f"the checkout's index cannot be copied: {exc}", kind="execution") from exc
    return {record.path for record in _records(listing)}


def _copy_index(index: Path, copy: Path) -> None:
    """Copy the index with its modification time, by which git tells an entry written in the same moment as its file,
    whose content it then compares."""

    def read() -> tuple[bytes, int]:
        with index.open("rb") as held:
            return held.read(), os.fstat(held.fileno()).st_mtime_ns

    content, modified = while_refused(read, read_refusals(replaced=True))
    copy.write_bytes(content)
    os.utime(copy, ns=(modified, modified))


def _client_on(index: Path, timeout: float) -> GitClient:
    """A client whose every command reads and writes `index` as git's index."""

    def run(command: Sequence[str], timeout: float, *, input_bytes: bytes | None = None) -> GitResult:
        return subprocess_runner(command, timeout, input_bytes=input_bytes, index_file=index)

    return GitClient(run, input_runner=run, timeout=timeout)


def stored_link_text(text: str) -> bytes:
    """What git stores for a link whose text the system gives as `text`: the same bytes on Linux and macOS, and on
    Windows the text without the extended-length prefix Windows puts before an absolute target, each separator a
    `/`."""
    return os.fsencode(text_without_extended_prefix(text).replace(os.sep, "/"))


def _kind(reader: TreeReader, path: Path) -> str | None:
    """`link` or `file` for a link or a regular file at `path`, judged through `reader`, never following a link; None
    for anything else, nothing, or a path the reader refuses, as one below a link leading out of the checkout, which is
    a change git listed and nothing here opens."""
    try:
        if reader.is_link(path):
            return "link"
        return "file" if stat.S_ISREG(reader.status(path).st_mode) else None
    except (TreeRefused, FileNotFoundError):
        return None
