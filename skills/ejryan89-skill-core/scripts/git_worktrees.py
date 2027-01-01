"""What git says a repository's worktrees are and what each checkout has changed: the one reading the worktree survey
in tools/worktrees.py and repo-cleanup share.

`list_worktrees` reads `git worktree list --porcelain -z`, whose records and fields end in NUL, so a path that holds
a line break is read whole. Git added `-z` there in 2.36 (`LIST_Z_GIT`), and an older one refuses it: a listing that
fails asks `git version`, and on a Git older than that raises a `GitError` naming the version it needs and the one it
found, never a reading of the older listing, whose paths are not quoted. A listing that fails on a Git that has `-z`,
or whose version cannot be read, raises git's own failure.

`changes` reads `git status --porcelain -z` with `--untracked-files=normal`, so an untracked file counts whatever
`status.showUntrackedFiles` says, and reads a rename or a copy, which that layout gives as the new path followed by the
one it came from, as one change. `untracked_files` reads `git ls-files --others`. Both are the readings of a checkout's
untracked files through `GitClient`, and both leave out each untracked AppleDouble sidecar macOS writes beside a file on
a FAT, exFAT, or SMB volume, and each `.DS_Store` Finder writes into a folder it opens, which no ignore rule names, as
`file_presence.untracked_sidecars` finds them.

`distance` counts how far one commit is from another, and gives no number a shallow clone, whose history is cut, would
get wrong; `is_shallow` says whether a clone is one.

Every listing passes `--no-optional-locks`: a status otherwise refreshes the checkout's index and writes it back under
its lock, and the checkouts read are often ones another session is committing in. A git that exits nonzero raises the
client's classified `GitError` with its `returncode`, so an unreadable checkout is never read as one with nothing
changed; one that cannot run or finish raises it without one.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import file_presence
import versions
import whole_number
from flat_text import reason_line
from git_client import GitClient, GitError, nul_fields, output_line

# Reads without the index refresh a status otherwise writes back, so reading a checkout never takes its index lock.
NO_OPTIONAL_LOCKS = "--no-optional-locks"
# The status listing every reading of a checkout's changes uses. status.showUntrackedFiles=no would hide untracked
# files from it, and fail it with --ignored, so the untracked-files mode is named rather than taken from the user's
# configuration.
STATUS_ARGUMENTS = ("status", "--porcelain", "-z", "--untracked-files=normal")
# The listing of the untracked files git does not ignore, each named from the checkout's top by --full-name. It ends
# at `--` and names no pathspec: `untracked_files` adds each one it reads, prefixed with TOP, or TOP alone for every
# file, so what it covers does not depend on the folder git runs in.
UNTRACKED_ARGUMENTS = ("ls-files", "-z", "--others", "--exclude-standard", "--full-name", "--")
# The pathspec magic that reads a pattern from the checkout's top, wherever in it git runs; alone, the whole checkout.
TOP = ":(top)"
BRANCH_PREFIX = "refs/heads/"
# The status code `git status --porcelain` gives an untracked path.
UNTRACKED = "??"
# The first Git whose `worktree list --porcelain` takes `-z`, from its 2.36.0 release notes.
LIST_Z_GIT = (2, 36)


@dataclass(frozen=True)
class Worktree:
    """One worktree: its path, the commit its HEAD names (empty for a bare repository), the branch checked out in it
    without `refs/heads/` (None when its HEAD is detached, or for a bare repository), whether it is the main worktree,
    which git lists first, and whether `git worktree prune` would drop git's record of it, as when its folder is
    gone."""

    path: str
    head: str
    branch: str | None
    main: bool
    prunable: bool = False


@dataclass(frozen=True)
class Change:
    """One changed, untracked, or ignored path: its two-letter status code, its path, and, for a rename or a copy,
    the path it came from."""

    code: str
    path: str
    original: str | None = None


@dataclass(frozen=True)
class Distance:
    """How many commits a commit holds that another lacks, and how many it lacks. In a shallow clone only a 0 is sure:
    None beside a 0 is at least 1, by a number git cannot tell, and None for both leaves open whether either is 0."""

    ahead: int | None
    behind: int | None


def is_shallow(client: GitClient, directory: str | Path) -> bool:
    """Whether the repository holding `directory` is a shallow clone, whose history git shows cut at some commits."""
    answer = output_line(client.output(["rev-parse", "--is-shallow-repository"], directory=directory))
    if answer not in ("true", "false"):
        raise GitError(f"git answered {answer!r} for whether {directory} is a shallow clone")
    return answer == "true"


def distance(client: GitClient, directory: str | Path, commit: str, other: str) -> Distance:
    """How far `commit` is from `other`. A cut history can hide that one commit holds another, and so add to a count,
    but never shows one holding what it lacks, so a 0 stands in a shallow clone too."""
    compared = ["rev-list", "--left-right", "--count", f"{commit}...{other}"]
    counts = output_line(client.output(compared, directory=directory))
    unread = GitError(f"git rev-list answered {counts!r} for how far {commit} is from {other}, not two")
    left, _, right = counts.partition("\t")
    ahead, behind = whole_number.read(left, unread), whole_number.read(right, unread)
    if not (ahead or behind) or not is_shallow(client, directory):
        return Distance(ahead, behind)
    return Distance(None if ahead else 0, None if behind else 0)


def list_worktrees(client: GitClient, directory: str | Path) -> list[Worktree]:
    """Every worktree of the repository holding `directory`, the main worktree first."""
    records: list[dict[str, str]] = []
    try:
        listing = client.output([NO_OPTIONAL_LOCKS, "worktree", "list", "--porcelain", "-z"], directory=directory)
    except GitError as exc:
        found = git_version(client, directory) if exc.answered else None
        if found is not None and found < LIST_Z_GIT:
            raise GitError(
                f"git worktree list -z needs Git {versions.text(LIST_Z_GIT)} or newer; found {versions.text(found)}",
                kind=exc.kind,
                returncode=exc.returncode,
                stderr=exc.stderr,
            ) from exc
        raise
    for field in nul_fields(listing, "git worktree"):
        key, _, value = field.partition(" ")
        if key == "worktree":
            records.append({"path": value})
        elif records and key in ("HEAD", "branch", "prunable"):
            records[-1][key] = value
    return [
        Worktree(
            record["path"],
            record.get("HEAD", ""),
            branch.removeprefix(BRANCH_PREFIX) if (branch := record.get("branch")) else None,
            index == 0,
            "prunable" in record,
        )
        for index, record in enumerate(records)
    ]


def git_version(client: GitClient, directory: str | Path) -> versions.Version | None:
    """The version `git version` prints, or None when it fails or prints none `versions.find` reads."""
    try:
        return versions.find(client.output([NO_OPTIONAL_LOCKS, "version"], directory=directory))
    except GitError:
        return None


def changes(client: GitClient, directory: str | Path, *options: str) -> list[Change]:
    """Each path `git status` lists for the checkout at `directory`, given `options` after `STATUS_ARGUMENTS`, such
    as `--ignored=matching`, which adds each ignored path with the code `!!`, but the untracked AppleDouble sidecars
    macOS writes beside each file on a FAT, exFAT, or SMB volume and the `.DS_Store` Finder writes into each folder it
    opens, which no ignore rule names, as `file_presence.untracked_sidecars` finds them. Git names each path from the
    checkout's top, which is asked for only when an untracked name is one `file_presence.may_be_system_file` takes; a
    tracked one, such a file committed by mistake included, is always a change; a GitError when git's listing is cut
    short, a field with no NUL after it or a rename or copy with no path it came from."""
    found: list[Change] = []
    listing = client.output([NO_OPTIONAL_LOCKS, *STATUS_ARGUMENTS, *options], directory=directory)
    fields = iter(nul_fields(listing, "git status"))
    for field in fields:
        if not field:
            continue
        code, path = field[:2], field[3:]
        moved = "R" in code or "C" in code
        original = next(fields, None) if moved else None
        if moved and original is None:
            raise GitError(f"git status printed a listing this cannot read: {reason_line(listing, end=True)}")
        found.append(Change(code, path, original))
    # Status names a wholly untracked folder, never what it holds, so a folder holding only sidecars stays a change
    # here, failing closed, though untracked_files, which names each file, leaves its sidecars out.
    candidates = [
        change.path for change in found if change.code == UNTRACKED and file_presence.may_be_system_file(change.path)
    ]
    if not candidates:
        return found
    sidecars = _sidecars(client, directory, candidates)
    return [change for change in found if change.code != UNTRACKED or change.path not in sidecars]


def untracked_files(client: GitClient, directory: str | Path, *pathspecs: str) -> list[str]:
    """Each untracked file git does not ignore in the checkout at `directory`, as `ls-files --others` names it from the
    checkout's top, in git's order, but the AppleDouble sidecars macOS writes beside each file on a FAT, exFAT, or SMB
    volume and the `.DS_Store` Finder writes into each folder it opens, which no ignore rule names, as
    `file_presence.untracked_sidecars` finds them: the one reading of a checkout's untracked files through `GitClient`.
    With `pathspecs`, only the files one of them matches, each read from the top, as `:(top)` reads it. The top is
    asked for only when a name is one `file_presence.may_be_system_file` takes. A GitError when git's listing is cut
    short, its last name with no NUL after it."""
    scope = [f"{TOP}{pathspec}" for pathspec in pathspecs] if pathspecs else [TOP]
    listing = client.output([NO_OPTIONAL_LOCKS, *UNTRACKED_ARGUMENTS, *scope], directory=directory)
    names = [name for name in nul_fields(listing, "git ls-files") if name]
    candidates = [name for name in names if file_presence.may_be_system_file(name)]
    if not candidates:
        return names
    sidecars = _sidecars(client, directory, candidates)
    return [name for name in names if name not in sidecars]


def _sidecars(client: GitClient, directory: str | Path, candidates: list[str]) -> frozenset[str]:
    """Which of `candidates`, untracked names git gave from the top of the checkout at `directory`, are sidecars, read
    in the top `rev-parse --show-toplevel` names, where every listing starts its names wherever in the checkout it
    runs. None when the top cannot be read, and none in a folder of it that cannot be listed, so a check of a
    checkout never comes out cleaner because the filter could not run."""
    try:
        top = output_line(client.output([NO_OPTIONAL_LOCKS, "rev-parse", "--show-toplevel"], directory=directory))
    except GitError:
        return frozenset()
    return file_presence.untracked_sidecars(Path(top), candidates)


def changed_paths(client: GitClient, directory: str | Path) -> int:
    """How many paths in the checkout at `directory` are changed or untracked, a rename or a copy counted once."""
    return len(changes(client, directory))
