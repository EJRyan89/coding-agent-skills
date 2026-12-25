"""Canonical, locale-independent content hashes for deployed files and directories."""

from __future__ import annotations

import hashlib
import os
import re
import stat
from collections.abc import Iterator
from pathlib import Path, PurePosixPath

import apple_double
import ds_store
import file_presence

from . import platform_support
from .errors import DeployError, SourceRefusal

HASH_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
# The step each refusal of a tree the deployer cannot hash ends with: a folder it cannot list, a file whose name it
# cannot encode, and a link it will not follow.
UNLISTED_REMEDY = "Give your account read access to it, or move it out of the way, then rerun with --dry-run."
UNENCODABLE_REMEDY = "Rename or remove that file, then rerun with --dry-run."
LINKED_REMEDY = "Remove the link, or replace it with a copy of what it points to, then rerun with --dry-run."
# The step a refusal of a FIFO, socket, device, or other special file ends with: no deployment holds one.
SPECIAL_REMEDY = "Remove it, or move it out of the tree, then rerun with --dry-run."
# Each special kind a stat mode gives, as a refusal names it; any other that is no file, folder, or link is a special
# file.
SPECIAL_KINDS = (
    (stat.S_ISFIFO, "FIFO (named pipe)"),
    (stat.S_ISSOCK, "socket"),
    (stat.S_ISCHR, "character device"),
    (stat.S_ISBLK, "block device"),
)


PRESENCE_ALLOWED = {
    "file_digests": (
        "a path it cannot stat is read as a file, whose own metadata's read raises the error, so a failed stat is "
        "never hashed as anything"
    ),
}


def file_hash(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


def tree_hash(files: dict[str, bytes]) -> str:
    """Hash a tree from its sorted POSIX relative paths and each file's content digest."""
    return _hash_of_parts({relative: hashlib.sha256(content).digest() for relative, content in files.items()})


def _hash_of_parts(parts: dict[str, bytes]) -> str:
    digest = hashlib.sha256()
    for relative in sorted(parts, key=lambda path: path.encode("utf-8")):
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(parts[relative])
    return "sha256:" + digest.hexdigest()


def hash_of_digests(digests: dict[str, str]) -> str:
    """The hash hash_path gives the tree or file whose file_digests are `digests`: the one digest of a file, keyed by
    "", or the tree hash of a folder's, built from each file's digest as tree_hash builds it from each file."""
    if set(digests) == {""}:
        return digests[""]
    return _hash_of_parts(
        {relative: bytes.fromhex(value.removeprefix("sha256:")) for relative, value in digests.items()}
    )


def special_kind(metadata: os.stat_result) -> str | None:
    """What a path whose own metadata, never followed through a link, is `metadata` is, as a refusal names it, when it
    is a special file: a FIFO, a socket, a device, or any other kind that is no regular file, folder, or link. None
    for those three, which their own readers judge."""
    mode = metadata.st_mode
    if stat.S_ISREG(mode) or stat.S_ISDIR(mode) or stat.S_ISLNK(mode):
        return None
    return next((kind for test, kind in SPECIAL_KINDS if test(mode)), "special file")


def _refusal(problem: str, step: str, *, of_source: bool) -> DeployError:
    """The refusal of what a tree holds: with `of_source`, the tree is a skill folder of the source, so it is a
    SourceRefusal, which --at ends with a step naming the commit it exported; otherwise the tree is the home's."""
    if of_source:
        return SourceRefusal(problem, step)
    return DeployError(problem, step)


def refuse_special(path: Path, *, of_source: bool = False) -> None:
    """Refuse `path` when it is a special file by its own metadata, naming it and its kind, before anything opens it:
    opening a FIFO blocks until another process opens its other end, and a device or socket holds no content a
    deployment could hold. A path whose metadata cannot be read raises its OSError. `of_source` as `_refusal` reads
    it."""
    kind = special_kind(os.lstat(path))
    if kind is not None:
        raise _refusal(
            f"ERROR: Refusing to hash content containing a {kind}: {platform_support.normalize(path)}",
            SPECIAL_REMEDY,
            of_source=of_source,
        )


def _refuse_unlisted(error: OSError) -> None:
    """Refuse a folder os.walk cannot list, which it would otherwise skip: its files would be judged free of links
    and left out of the hash, so a tree whose contents were never read would compare as unmodified. os.walk passes the
    error os.scandir raised, which names the folder."""
    folder = platform_support.normalize(Path(error.filename))
    raise DeployError(
        f"ERROR: Cannot list {folder} to hash it or check it for links: {error.strerror or error}", UNLISTED_REMEDY
    )


def _hashable_name(root: Path, path: Path, *, of_source: bool = False) -> str:
    """The POSIX relative name tree_hash hashes as UTF-8. A name UTF-8 cannot encode, such as a lone surrogate on
    Windows or a byte that is not UTF-8 on Linux, which Python reads as a surrogate escape, is refused naming the item
    and the path, never left to raise a UnicodeEncodeError that names neither. `of_source` as `_refusal` reads it: a
    commit can hold such a name, which Linux checks out as its bytes."""
    relative = path.relative_to(root).as_posix()
    try:
        relative.encode("utf-8")
    except UnicodeEncodeError as error:
        # The path with the character UTF-8 cannot encode written as its escape, so every stream prints it alike.
        shown = platform_support.normalize(path).encode("utf-8", "backslashreplace").decode("utf-8")
        raise _refusal(
            f"ERROR: Cannot hash {root.name}: the name of {shown} is not valid UTF-8",
            UNENCODABLE_REMEDY,
            of_source=of_source,
        ) from error
    return relative


def _shown_name(root: Path, path: Path) -> str:
    """The POSIX relative name of what read_tree leaves out, a character UTF-8 cannot encode written as its escape:
    nothing hashes it, so it is named, never refused as _hashable_name refuses a name it hashes."""
    return path.relative_to(root).as_posix().encode("utf-8", "backslashreplace").decode("utf-8")


def _walk(root: Path) -> Iterator[tuple[str, list[str], list[str]]]:
    return os.walk(root, onerror=_refuse_unlisted, followlinks=False)


def find_link(path: Path) -> Path | None:
    """Return the first symlink or junction at or beneath a path, without following any. A path whose metadata cannot
    be read raises its OSError, never read as holding no link."""
    if platform_support.is_link_or_junction(path):
        return path
    try:
        if not file_presence.is_directory(path):
            return None
    except file_presence.NotADirectory:
        return None
    for directory, subdirectories, names in _walk(path):
        base = Path(directory)
        for name in [*subdirectories, *names]:
            if platform_support.is_link_or_junction(base / name):
                return base / name
    return None


def read_tree(root: Path, *, of_source: bool = False) -> dict[str, bytes]:
    """Read every file beneath root; a symlink or junction anywhere, a folder that cannot be listed, a FIFO, socket,
    device, or other special file (`refuse_special`), or a file whose name is not valid UTF-8 is an error, never
    skipped. This is the one reader of names from disk that tree_hash hashes; the deployer writes every other tree it
    hashes, under names it chose. With `of_source`, the tree is a skill folder of the source, and each refusal of what
    it holds is a SourceRefusal (`_refusal`); a folder that cannot be listed is the machine's, and stays plain.

    Python bytecode caches are ignored: running a deployed script creates them, and they
    must not make an untouched skill look locally modified.

    So are the AppleDouble `._<name>` sidecars macOS writes beside a file or folder on a FAT, exFAT, or SMB volume, as
    `apple_double.is_sidecar` recognizes one, by its sibling in the same folder and its header: one in a source
    checkout there is no file of the skill, and is not deployed, and one macOS writes beside a deployed file there
    must not make the skill look locally modified. The header is read only once `find_link` found no link in the tree,
    and only from an entry its own metadata shows a regular file, so it is never read through a link, a pipe, or a
    device; any other `._` file is read and hashed as the skill's own. The look at an entry's kind and its read are
    two steps, so a file replaced by a FIFO between them is opened: a stated limit, since a non-blocking open is a flag
    only POSIX defines, and only a local process can plant one, git committing none.

    So is the `.DS_Store` Finder writes into each folder it opens, on any volume, as `ds_store.is_ds_store` recognizes
    one, by its name and its header, read under the same rules: one in a source checkout, which .gitignore hides from
    git, is no file of the skill, and one Finder writes into a deployed skill's folder must not make the skill look
    locally modified. Any other `.DS_Store` is read and hashed as the skill's own.
    """
    return _read(root, of_source=of_source)[0]


def left_out(path: Path) -> tuple[str, ...]:
    """The POSIX relative names of what read_tree leaves out beneath a folder at `path`, sorted: each `__pycache__`
    folder, each other `*.pyc` file, each AppleDouble sidecar, and each `.DS_Store` Finder wrote. Nothing for a file.
    It refuses what read_tree refuses, a link included.

    A hash that leaves these out says whether a copy changed, never alone that a copy may be deleted: a committed
    run's transient backup that holds any of them is kept, and so is a copy a rollback would remove as its run's own,
    where the rollback stops, since a user's sourceless `.pyc`, a sidecar's Finder metadata, or a folder's Finder view
    settings would otherwise be lost.
    """
    # A link is read, so read_tree refuses it; a path whose stat fails raises its OSError, never read as no folder.
    if platform_support.is_link_or_junction(path) or file_presence.is_directory(path, other_is_absent=True):
        return tuple(sorted(_read(path)[1], key=lambda name: name.encode("utf-8")))
    return ()


def holds_ds_store(path: Path) -> bool:
    """Whether the folder at `path` holds, anywhere beneath it, a `.DS_Store` Finder wrote, which read_tree leaves
    out. False for a file."""
    return any(PurePosixPath(name).name == ds_store.NAME for name in left_out(path))


def hash_counting_ds_store(path: Path) -> str:
    """The hash of the folder at `path` as read_tree gave it before it left Finder's `.DS_Store` out: its files, each
    `.DS_Store` Finder wrote among them, but what read_tree leaves out besides.

    It serves the transition `docs/design.md` records for Finder's `.DS_Store`: a deployment from a source whose skill
    folder held one shipped it and recorded a hash counting it, so only this hash can tell that copy unchanged.
    """
    return tree_hash(_read(path, counting_ds_store=True)[0])


def journaled_digests(path: Path, journaled: str | None) -> dict[str, str]:
    """file_digests of `path`, with each `.DS_Store` Finder wrote among them when only the hash counting those files
    is `journaled`, the hash an interrupted run's journal holds for the copy.

    It is the transition `docs/design.md` records for recovery: a run from before the hash left the file out journaled
    a hash counting it, and an exact match of that hash proves every file these digests name byte for byte what the run
    journaled, the `.DS_Store` files included. What they do not name of left_out's, such as a `.pyc`, is not proven.
    """
    digests = file_digests(path)
    if journaled is None or hash_of_digests(digests) == journaled or not holds_ds_store(path):
        return digests
    counting = {name: file_hash(content) for name, content in _read(path, counting_ds_store=True)[0].items()}
    return counting if hash_of_digests(counting) == journaled else digests


def matches_recorded(path: Path, existing: str, recorded: str) -> bool:
    """Whether the installed copy at `path`, whose hash_path is `existing`, is unchanged since the deployment that
    recorded `recorded` for it, in the manifest or in its run's journal, with the transition `docs/design.md` records
    for Finder's `.DS_Store` applied."""
    if existing == recorded:
        return True
    return holds_ds_store(path) and hash_counting_ds_store(path) == recorded


def _read(
    root: Path, *, of_source: bool = False, counting_ds_store: bool = False
) -> tuple[dict[str, bytes], list[str]]:
    """read_tree's walk: the files it hashes, and the names of what it leaves out, as left_out gives them. With
    `counting_ds_store`, each `.DS_Store` Finder wrote is hashed as a file of the tree, as hash_counting_ds_store
    gives it."""
    link = find_link(root)
    if link is not None:
        raise _refusal(
            f"ERROR: Refusing to hash content containing a symlink or junction: {platform_support.normalize(link)}",
            LINKED_REMEDY,
            of_source=of_source,
        )
    files: dict[str, bytes] = {}
    skipped: list[str] = []
    for directory, subdirectories, names in _walk(root):
        listing = frozenset((*subdirectories, *names))
        base = Path(directory)
        skipped += [_shown_name(root, base / name) for name in subdirectories if name == "__pycache__"]
        subdirectories[:] = [name for name in subdirectories if name != "__pycache__"]
        for name in names:
            path = base / name
            refuse_special(path, of_source=of_source)
            finders = not counting_ds_store and ds_store.is_ds_store(path)
            if name.endswith(".pyc") or apple_double.is_sidecar(path, listing) or finders:
                skipped.append(_shown_name(root, path))
                continue
            files[_hashable_name(root, path, of_source=of_source)] = path.read_bytes()
    return files, skipped


def file_digests(path: Path) -> dict[str, str]:
    """Each file's own hash from the one read hash_path makes of `path`, by its POSIX relative path, or by "" for a
    path that is a file, refusing what hash_path refuses; hash_of_digests gives hash_path's hash from them."""
    if path.is_dir() or platform_support.is_link_or_junction(path):
        return {relative: file_hash(content) for relative, content in read_tree(path).items()}
    refuse_special(path)
    return {"": file_hash(path.read_bytes())}


def hash_path(path: Path) -> str:
    """The hash of the tree or file at `path`, a special file refused unopened as read_tree refuses one beneath it."""
    return hash_of_digests(file_digests(path))
