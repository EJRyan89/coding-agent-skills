"""The one reader of a tree a skill promises to read only inside, for each skill the tree read policy names.

dotnet-dependencies promises to read only inside the tree it examines, and dotnet-format only inside the repository.
Each keeps the promise through a `TreeReader` bound to that tree: every stat, open, read, listing, and walk of a path in
their scripts goes through one, and validation refuses a direct read there (the tree read policy in
`tests/validation/fsops_platform.py`), so a caller that bypasses the reader fails validation rather than waiting for a
review to find it. dotnet-dependencies reads a package unpacked in the NuGet cache, which lies outside the examined
tree, through a reader bound to the cache folder, so no link is followed out of that either. audit-skill reads the skill
folder it audits through a reader bound to that folder too, the places outside it stated in TREE_READ_ALLOWED, and
review-document the document it reviews, the checkout around it, and the working directory its resolve searches, each
through a reader bound to it. audit-ai-config reads the repository it audits through a reader bound to it,
curate-agent-memory the memory store and the repository through a reader bound to each, and review-insights a guidance
file's working-tree copy through a reader bound to the configured checkout.

Each call judges its path before it touches it (`refusal`), from the path's text and then by its links:

- by its text, as `dotnet_solution.refusal` judges it: one outside the tree, or written as a network share or a device,
  is refused unopened. A segment Windows reserves as a device, such as `Con.cs`, is not refused here, since the
  reader also reads names a listing or git gives, which a tree on Linux or macOS may hold; a caller judging a path a
  file names, such as a solution's entry, asks `dotnet_solution.refusal` itself first, which refuses one;
- by its links, as `folder_walk.followed_inside` follows them: each name down from the tree is judged from its own
  metadata and each link from its text, so a link, or a `..` a link's text holds, that leads outside the tree is
  refused with nothing outside it stat, listed, or opened to decide, and so is a name whose metadata cannot be read.
  The path is judged both as written, each `..` taken after following the link before it, as Linux and macOS open it,
  and normalized as text, as Windows opens it, on every platform, so a path either reading leads out of the tree is
  refused wherever it runs, and so is one whose `..` climbs above the tree once the links before it are followed.

A refused path raises `TreeRefused`, an `OSError` naming the path and the reason as `<path> cannot be examined:
<reason>`, the words both skills use for a path they do not touch, so a caller that turns an `OSError` into its own
refusal refuses this one alike, and a caller that words its own refusal takes `reason`. A path the reader lets through
is then read as `file_presence` and `dotnet_solution` read one: presence lets a failed stat through, and a file's bytes
are read within `dotnet_solution.READ_LIMIT_BYTES` from a regular file only.

`occupied` and `is_link` ask about a place itself, never what a link there leads to, so they judge the folder holding it
and examine the name from its own metadata, as MSBuild's `Exists()` and a writer's check of a link ask. `key` is
`dotnet_solution.entry_key`: the path as the file system compares it (`same_path`) only inside the tree with no link
leading out, and its text otherwise, since the key's case probe lists each folder on the path.

Limits: deciding whether a path lies in the tree asks `path_keys` how the tree's own folders and the folders above them
compare names, which lists each of those folders, the tree's parent included, and looks up one entry and its
case-swapped name, from their own metadata without following either, so a sibling of the tree may be looked up but is
never followed, listed, or read; every `within` call does this, before the reader as after it; the look at a path's
links and its read are two steps, so a name replaced by a link between them is read through; a hard link is the file
itself, read as a file of the tree wherever its other names lie; and a link whose absolute target names a place inside
the tree through another spelling of it, such as macOS's /tmp for /private/tmp, is refused, though it leads inside.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path

import file_presence
from atomic_file import is_read_only, present_when_replaced, read_refusals, replaced_file, while_refused
from dotnet_solution import FileRefused, decode_text, entry_key, lexical_absolute, read_bounded, refusal
from folder_walk import SKIPPED_FOLDERS, LeadsOutside, Walk, followed_inside, walk_files
from folders_up import folders_up
from link_probe import is_link_or_junction, link_text
from path_keys import name_matches, opens_as

# Why a path is refused when a `..` in it, taken after the links before it are followed, climbs above the tree's top.
CLIMBS_OUT = "a `..` in it climbs above the examined tree once the links before it are followed"


class TreeRefused(OSError):
    """A path the reader does not touch: `path` and `reason`, which the message joins as `<path> cannot be examined:
    <reason>`."""

    def __init__(self, path: Path, reason: str) -> None:
        super().__init__(f"{path} cannot be examined: {reason}")
        self.path = path
        self.reason = reason


class _RefusedForAMoment(OSError):
    """A read of a replaced file refused with an error the replace may give for a moment, carrying the reader's own
    `FileRefused`, raised by `TreeReader.contents` alone so only its own read is tried again."""

    def __init__(self, refused: FileRefused) -> None:
        super().__init__(str(refused))
        self.refused = refused


class TreeReader:
    """A reader bound to `tree`, the tree a skill examines, made absolute without reaching the file system, which reads
    nothing outside it, as the module states."""

    def __init__(self, tree: Path) -> None:
        self.tree = lexical_absolute(tree)

    def refusal(self, path: Path) -> str | None:
        """Why the reader does not touch `path`, judged by its text and then by its links as the module states, or None
        for a path whose links all stay inside the tree, and one with a name that is not there, whose read then finds
        nothing."""
        absolute = lexical_absolute(path)
        if (refused := refusal(absolute, self.tree, devices=False)) is not None:
            return refused
        for named in dict.fromkeys((path.absolute(), absolute)):
            inside, linked = followed_inside(named, self.tree)
            if linked is not None:
                return linked
            if inside is None:
                return CLIMBS_OUT
        return None

    def leads_out(self, path: Path) -> bool:
        """Whether `refusal` refuses `path` because it leads out of the tree: by its text, or through a link on its way,
        or a `..` a link's text holds, that leads outside (`folder_walk.LeadsOutside`). Any other refusal, a name whose
        metadata cannot be read, a link whose text cannot be read, a loop of links, or a `..` of the path's own that
        climbs out once the links before it are followed, is not one, and neither is a path the reader lets through."""
        absolute = lexical_absolute(path)
        if refusal(absolute, self.tree, devices=False) is not None:
            return True
        for named in dict.fromkeys((path.absolute(), absolute)):
            inside, linked = followed_inside(named, self.tree)
            if linked is not None:
                return isinstance(linked, LeadsOutside)
            if inside is None:
                return False
        return False

    def judged(self, path: Path) -> Path:
        """`path`, or `TreeRefused` when `refusal` refuses it."""
        if (refused := self.refusal(path)) is not None:
            raise TreeRefused(path, refused)
        return path

    def present(self, path: Path, *, other_is_absent: bool = False, replaced: bool = False) -> bool:
        """`file_presence.is_present` of a judged path: whether a regular file is there, following links. For a file
        the caller says another process `replaced` through `atomic_file`, `atomic_file.present_when_replaced`'s:
        nothing there is waited out on Windows, where the replace may hide the name for a moment, so a file there
        throughout is never taken for none."""
        judged = self.judged(path)
        if replaced:
            return present_when_replaced(judged, other_is_absent=other_is_absent)
        return file_presence.is_present(judged, other_is_absent=other_is_absent)

    def folder(self, path: Path, *, other_is_absent: bool = False) -> bool:
        """`file_presence.is_directory` of a judged path: whether a folder is there, following links."""
        return file_presence.is_directory(self.judged(path), other_is_absent=other_is_absent)

    def there(self, path: Path) -> bool:
        """`file_presence.is_there` of a judged path: whether anything a reader meets is there."""
        return file_presence.is_there(self.judged(path))

    def occupied(self, path: Path) -> bool:
        """`file_presence.is_occupied`: whether anything takes the place `path` names, a link to nothing included. The
        folder holding it is judged, and the place is examined from its own metadata, never through a link there."""
        self.judged(path.parent)
        return file_presence.is_occupied(path)

    def is_link(self, path: Path) -> bool:
        """Whether `path` is a symbolic link, a junction, or another reparse point, judged from its own metadata
        (`link_probe`) after the folder holding it is judged, so the link is never followed."""
        self.judged(path.parent)
        return is_link_or_junction(path)

    def link_text(self, path: Path) -> str:
        """The text of the link at `path` as `link_probe.link_text` gives it, never followed, after the folder holding
        it is judged: a place outside the tree it names is never reached."""
        self.judged(path.parent)
        return link_text(path)

    def opens_as(self, path: Path, name: str) -> bool:
        """`path_keys.opens_as` after the folder holding `path` is judged: whether that folder gives `path`'s own entry
        when a program opens `name` there, as the folder's file system compares names. The folder is listed and the
        entry examined from its own metadata, never through a link; a folder the reader refuses raises
        `TreeRefused`."""
        self.judged(path.parent)
        return opens_as(path, name)

    def matches(self, path: Path, pattern: str) -> bool:
        """`path_keys.name_matches` after the folder holding `path` is judged: whether `path`'s name, which a listing
        of that folder gave, matches the glob `pattern` as the folder's file system compares names. A folder the
        reader refuses raises `TreeRefused`."""
        self.judged(path.parent)
        return name_matches(path.name, pattern, path.parent)

    def missing_reason(self, path: Path, *, folder: bool = False) -> str | None:
        """`file_presence.refusal_reason` of a judged path, or `cannot be examined: <reason>` for a refused one, in the
        words `refusal_reason` gives a path a stat cannot examine."""
        if (refused := self.refusal(path)) is not None:
            return f"cannot be examined: {refused}"
        return file_presence.refusal_reason(path, folder=folder)

    def require(
        self, path: Path, error: Callable[[str], Exception], missing: str, subject: str, *, folder: bool = False
    ) -> None:
        """`file_presence.require` of a judged path: return when a regular file, or with `folder` a folder, is there;
        otherwise raise the caller's `error`, with `missing` when nothing is there, and with `subject` followed by
        `missing_reason`'s reason when something else is, a stat cannot examine it, or the reader refuses it."""
        reason = self.missing_reason(path, folder=folder)
        if reason == file_presence.MISSING:
            raise error(missing)
        if reason is not None:
            raise error(f"{subject} {reason}")

    def status(self, path: Path) -> os.stat_result:
        """The status of what a judged path leads to, following links."""
        return self.judged(path).stat()

    def read_only(self, path: Path) -> bool:
        """`atomic_file.is_read_only` of a judged path: whether it, or the file a link there leads to, is read-only."""
        return is_read_only(self.judged(path))

    def replaced_file(self, path: Path, *, mode: int = 0o600) -> tuple[Path, int]:
        """`atomic_file.replaced_file` of a judged path: the file of the tree a replacement of it writes, so a link
        there stays a link, and the mode it takes."""
        return replaced_file(self.judged(path), mode=mode)

    def contents(self, path: Path, *, replaced: bool = False, maximum_bytes: int | None = None) -> bytes:
        """The bytes of the regular file a judged path leads to, within `maximum_bytes`, or when it is None within
        `dotnet_solution.read_bounded`'s own bound; a file over it raises `dotnet_solution.FileTooLarge`. For a file the
        caller says another process `replaced` through `atomic_file`, a read refused with one of the errors
        `atomic_file.read_refusals(replaced=True)` names, a name hidden for a moment or an open Windows refuses while
        the replace holds the old file, is tried again after `atomic_file.while_refused`'s waits, and the last try's
        `FileRefused` is raised once they are spent. Any other refusal is raised at once."""
        judged = self.judged(path)
        if not replaced:
            return read_bounded(judged, maximum_bytes=maximum_bytes)

        def read() -> bytes:
            try:
                return read_bounded(judged, maximum_bytes=maximum_bytes)
            except FileRefused as refused:
                if isinstance(refused.error, read_refusals(replaced=True)):
                    raise _RefusedForAMoment(refused) from None
                raise

        try:
            return while_refused(read, _RefusedForAMoment)
        except _RefusedForAMoment as moment:
            raise moment.refused from None

    def text(self, path: Path) -> str:
        """The text of an MSBuild, solution, or configuration file at a judged path, as `dotnet_solution.read_text`
        decodes one."""
        return decode_text(self.contents(path))

    def listing(self, folder: Path) -> list[Path]:
        """The entries of a judged folder, in path order, as `file_presence.listed` lists them; a folder it cannot list
        raises the listing's `OSError`. It leaves out the AppleDouble sidecars macOS writes, as `search` does, opening
        only a `._` regular file whose sibling the folder lists, never through a link. Any other entry is only named,
        never examined: a caller judges each one it reads through the reader again."""
        return file_presence.listed(self.judged(folder))

    def search(
        self,
        top: Path,
        wanted: Callable[[str], bool],
        *,
        skipped: frozenset[str] = SKIPPED_FOLDERS,
        prune: Callable[[Path], bool] | None = None,
        limit: int | None = None,
        follow: Callable[[Path], bool] | None = None,
    ) -> Walk:
        """`folder_walk.walk_files` below a judged `top`, given the tree, so it follows no link entry out of it, not
        even to learn what it is. `follow` is passed through: a link entry leading out of the tree is never offered to
        it, since the walk judges such an entry first and reports it as `LINKED`, so only a folder link that stays
        inside is, and one it accepts is entered, unless it comes back into a folder the walk is inside, which is
        reported as `LOOP` and not entered, so the walk ends."""
        return walk_files(
            self.judged(top), wanted, skipped=skipped, prune=prune, follow=follow, limit=limit, tree=self.tree
        )

    def climb(self, start: Path, stop: Path | None = None) -> Iterator[Path]:
        """`start`, a judged path inside the tree, and each folder above it up to the tree's top, nearest first, as
        `folders_up` gives them, so the climb never leaves the tree; with `stop`, it ends at that folder too when it
        meets it first, compared by `key`. Keying each folder asks `path_keys` about the folders on its way, as the
        module's first limit states."""
        folders = folders_up(self.judged(start), self.tree)
        if stop is None:
            return folders
        end = self.key(stop)

        def until_stop() -> Iterator[Path]:
            for folder in folders:
                yield folder
                if self.key(folder) == end:
                    return

        return until_stop()

    def key(self, path: Path) -> str:
        """What a collection compares `path` by, `dotnet_solution.entry_key` in the tree: `same_path` for a path inside
        it that no link leads out of, and its text, made absolute without reaching the file system, for any other,
        since the key's case probe lists the folders on the path."""
        return entry_key(path, self.tree)
