"""Regression tests for the one folder walk the skills share: its order, the folders it skips or prunes, links,
failures, and its bound."""

from __future__ import annotations

import contextlib
import io
import os
import stat
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, get_args, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import folder_walk
from folder_walk import (
    BOUNDED,
    LINK_LIMIT,
    LINKED,
    LINKED_OUT_REASON,
    LINKED_REASON,
    LOOP,
    LOOP_REASON,
    NESTED_CHECKOUT,
    NESTED_CHECKOUT_REASON,
    SKIPPED_FOLDERS,
    UNEXAMINED,
    UNLISTABLE,
    LeadsOutside,
    NotEntered,
    followed_inside,
    is_hidden,
    outside_link_refusal,
    walk_files,
)
from path_containment import without_extended_prefix
from test_permission_denial import makes_file_links

# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = unittest.skipUnless(makes_file_links(), "Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "LINKABLE leaves out a test that makes a symbolic link where "
    "test_permission_denial.makes_file_links finds that Windows withholds the privilege it needs",
}


def link_folder(target: Path, link: Path) -> None:
    """A real link to a folder: a junction on Windows, which needs no privilege, else a symbolic link."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def remove_link(link: Path) -> None:
    """Remove a link `link_folder` made, never what it points at."""
    if sys.platform == "win32":
        link.rmdir()
    else:
        link.unlink()


def every_file(name: str) -> bool:
    return True


class WalkTestCase(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.root = self.base / "tree"
        self.root.mkdir()

    def write(self, *relatives: str) -> None:
        for relative in relatives:
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x\n", encoding="utf-8")

    def link(self, target: Path, relative: str) -> Path:
        link = self.root / relative
        link_folder(target, link)
        self.addCleanup(remove_link, link)
        return link

    def files(self, walk: folder_walk.Walk) -> list[str]:
        return [path.relative_to(self.root).as_posix() for path in walk.files]

    def not_entered(self, walk: folder_walk.Walk) -> list[tuple[str, str]]:
        return [(entry.path.relative_to(self.root).as_posix(), entry.kind) for entry in walk.not_entered]


class OrderTests(WalkTestCase):
    def test_each_folders_files_come_in_name_order_before_its_subfolders_which_are_walked_depth_first(self) -> None:
        self.write("b.txt", "a/z.txt", "a/m/one.txt", "a/b.txt", "c/c.txt", "A.txt")
        walk = walk_files(self.root, every_file)
        self.assertEqual(["A.txt", "b.txt", "a/b.txt", "a/z.txt", "a/m/one.txt", "c/c.txt"], self.files(walk))
        self.assertEqual([], walk.not_entered)

    def test_only_the_wanted_names_are_given(self) -> None:
        self.write("App.sln", "src/Lib.slnx", "src/Lib.cs", "README.md")
        walk = walk_files(self.root, lambda name: name.endswith((".sln", ".slnx")))
        self.assertEqual(["App.sln", "src/Lib.slnx"], self.files(walk))


class SkippedFolderTests(WalkTestCase):
    def test_the_skipped_folders_are_version_control_dependency_build_and_visual_studio_folders(self) -> None:
        self.assertEqual(
            {
                ".git",
                ".hg",
                ".svn",
                "node_modules",
                ".venv",
                "venv",
                ".tox",
                ".nox",
                "__pycache__",
                "bin",
                "obj",
                ".vs",
            },
            SKIPPED_FOLDERS,
        )

    def test_a_skipped_folder_is_matched_without_case_and_not_reported(self) -> None:
        self.write("src/keep.txt", "src/BIN/Debug/skip.txt", "Node_Modules/pkg/skip.txt", ".git/skip.txt")
        walk = walk_files(self.root, every_file)
        self.assertEqual((["src/keep.txt"], []), (self.files(walk), walk.not_entered))

    def test_a_caller_names_its_own_set(self) -> None:
        self.write("bin/kept.txt", "packages/Pkg/skipped.txt", "src/Packages/skipped.txt")
        walk = walk_files(self.root, every_file, skipped=frozenset({"packages"}))
        self.assertEqual(["bin/kept.txt"], self.files(walk))

    def test_a_nested_checkout_is_reported_and_not_searched_and_the_top_is_searched(self) -> None:
        self.write(".git/HEAD", "top.txt", "vendor/clone/.git/HEAD", "vendor/clone/inner.txt", "vendor/kept.txt")
        (self.root / "worktrees/task").mkdir(parents=True)
        (self.root / "worktrees/task/.git").write_text("gitdir: elsewhere\n", encoding="utf-8")
        self.write("worktrees/task/copy.txt")
        walk = walk_files(self.root, every_file)
        self.assertEqual(["top.txt", "vendor/kept.txt"], self.files(walk))
        self.assertEqual(
            [("vendor/clone", NESTED_CHECKOUT), ("worktrees/task", NESTED_CHECKOUT)], self.not_entered(walk)
        )
        self.assertEqual(
            "the folder holds another checkout, a clone, submodule, or worktree, which the search skips",
            NESTED_CHECKOUT_REASON,
        )

    def test_a_git_entry_in_another_case_marks_a_checkout_only_where_its_folder_folds_case(self) -> None:
        # On a folding file system .GIT is the clone's .git folder; on a case-sensitive one it is another folder.
        self.write("vendor/clone/.GIT/HEAD", "vendor/clone/inner.txt")
        clone = self.root / "vendor" / "clone"
        folds = (clone / ".git").exists()  # the folder's own lookup, which a folding file system answers for .GIT
        walk = walk_files(self.root, every_file)
        if folds:
            self.assertEqual(([], [("vendor/clone", NESTED_CHECKOUT)]), (self.files(walk), self.not_entered(walk)))
        else:
            self.assertEqual((["vendor/clone/inner.txt"], []), (self.files(walk), self.not_entered(walk)))


class PruneTests(WalkTestCase):
    def listed(self, top: Path, prune: Callable[[Path], bool] | None = None) -> tuple[folder_walk.Walk, list[str]]:
        """The walk, and each folder it listed, relative to the root."""
        listing = os.scandir
        folders: list[str] = []

        def scandir(path: str | os.PathLike[str]) -> object:
            folders.append(Path(path).relative_to(self.root).as_posix())
            return listing(path)

        with mock.patch.object(os, "scandir", scandir):
            walk = walk_files(top, every_file, prune=prune)
        return walk, folders

    def test_is_hidden_accepts_a_name_starting_with_a_dot_and_nothing_else(self) -> None:
        # The prune the contract names: the name alone decides, never a part above it or the file system.
        for name in (".git", ".cache", ".x.csproj", "..hidden"):
            with self.subTest(name=name):
                self.assertTrue(is_hidden(self.base / "missing" / name))
        for name in ("src", "a.b", "dot.", "_cache", " .cache", "\uff0ecache"):
            with self.subTest(name=name):
                self.assertFalse(is_hidden(self.base / ".parent" / name))
        self.assertFalse(is_hidden(Path(".hidden") / "visible"))

    def test_a_pruned_folder_is_neither_entered_nor_reported(self) -> None:
        self.write("kept.txt", ".cache/inner/skip.txt", "src/.idea/skip.txt", "src/kept.txt", ".clone/.git/HEAD")
        walk, folders = self.listed(self.root, prune=is_hidden)
        self.assertEqual(["kept.txt", "src/kept.txt"], self.files(walk))
        self.assertEqual([], walk.not_entered)
        self.assertEqual([".", "src"], folders)

    def test_prune_is_given_the_folders_path_and_skipped_folders_stay_skipped(self) -> None:
        self.write("a/drafts/skip.txt", "b/drafts/kept.txt", "bin/skip.txt")
        seen: list[Path] = []

        def prune(path: Path) -> bool:
            seen.append(path)
            return path == self.root / "a" / "drafts"

        walk = walk_files(self.root, every_file, prune=prune)
        self.assertEqual(["b/drafts/kept.txt"], self.files(walk))
        self.assertEqual([self.root / "a", self.root / "b", self.root / "a/drafts", self.root / "b/drafts"], seen)

    def test_a_pruned_link_is_not_reported_and_the_top_is_never_pruned(self) -> None:
        self.write(".top/file.txt")
        self.link(self.base, ".linked")
        self.assertEqual([], walk_files(self.root, every_file, prune=is_hidden).not_entered)
        walk = walk_files(self.root / ".top", every_file, prune=is_hidden)
        self.assertEqual([".top/file.txt"], self.files(walk))

    def test_without_prune_a_hidden_folder_is_entered(self) -> None:
        self.write(".cache/kept.txt")
        walk, folders = self.listed(self.root)
        self.assertEqual([".cache/kept.txt"], self.files(walk))
        self.assertEqual([".", ".cache"], folders)


class BoundTests(WalkTestCase):
    def test_past_its_limit_the_walk_stops_and_reports_the_next_folder(self) -> None:
        self.write("top.txt", "a/a.txt", "a/inner/inner.txt", "b/b.txt", "c/c.txt")
        walk = walk_files(self.root, every_file, limit=3)
        self.assertEqual(["top.txt", "a/a.txt", "a/inner/inner.txt"], self.files(walk))
        self.assertEqual([NotEntered(self.root / "b", BOUNDED, folder_walk.bounded_reason(3))], walk.not_entered)
        self.assertEqual(
            "the search stopped at its bound of 3 folders, before this folder and the folders after it",
            folder_walk.bounded_reason(3),
        )

    def test_the_limit_counts_the_top_and_a_walk_within_it_is_not_bounded(self) -> None:
        self.write("top.txt", "a/a.txt")
        self.assertEqual([("a", BOUNDED)], self.not_entered(walk_files(self.root, every_file, limit=1)))
        walk = walk_files(self.root, every_file, limit=2)
        self.assertEqual((["top.txt", "a/a.txt"], []), (self.files(walk), walk.not_entered))

    def test_pruned_and_skipped_folders_do_not_count_against_the_limit(self) -> None:
        self.write(".cache/a/x.txt", "node_modules/x.txt", "src/kept.txt")
        walk = walk_files(self.root, every_file, prune=is_hidden, limit=2)
        self.assertEqual((["src/kept.txt"], []), (self.files(walk), walk.not_entered))


class LinkTests(WalkTestCase):
    def test_a_linked_folder_is_reported_and_never_entered_wherever_it_leads(self) -> None:
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "outside.txt").write_text("x\n", encoding="utf-8")
        self.write("inside/inside.txt")
        self.link(outside, "out")
        self.link(self.root, "inside/loop")
        self.link(self.root / "inside", "sideways")
        gone = self.base / "gone"
        gone.mkdir()
        self.link(gone, "stale")
        gone.rmdir()
        expected = [("out", LINKED), ("sideways", LINKED), ("stale", LINKED), ("inside/loop", LINKED)]
        walk = walk_files(self.root, every_file)
        self.assertEqual(["inside/inside.txt"], self.files(walk))
        self.assertEqual(expected, self.not_entered(walk))
        self.assertEqual(
            "the folder is a junction or a symbolic link, which the search does not follow", walk.not_entered[0].reason
        )
        self.assertEqual(LINKED_REASON, walk.not_entered[0].reason)

    def test_a_link_is_judged_by_link_probe_from_the_entrys_own_metadata_and_one_to_a_file_is_a_file(self) -> None:
        reparse = stat.FILE_ATTRIBUTE_REPARSE_POINT
        gone = FileNotFoundError(2, "No such file or directory")
        cases = (
            ("a symbolic link to a folder", stat.S_IFLNK, 0, stat.S_IFDIR, True),
            ("a symbolic link that leads nowhere", stat.S_IFLNK, 0, gone, True),
            ("a symbolic link to a file", stat.S_IFLNK, 0, stat.S_IFREG, False),
            ("a symbolic link to a device", stat.S_IFLNK, 0, stat.S_IFCHR, False),
            ("a folder that is a reparse point of any tag", stat.S_IFDIR, reparse, stat.S_IFDIR, True),
            ("a file that is a reparse point", stat.S_IFREG, reparse, stat.S_IFREG, False),
            ("a plain folder", stat.S_IFDIR, 0x10, stat.S_IFDIR, False),
        )
        for case, mode, attributes, target, linked in cases:
            with self.subTest(case=case):
                own = mock.Mock(st_mode=mode, st_file_attributes=attributes)

                def metadata(*, follow_symlinks: bool = True, own: object = own, target: object = target) -> object:
                    if not follow_symlinks:
                        return own
                    if isinstance(target, OSError):
                        raise target
                    return mock.Mock(st_mode=target)

                entry = mock.Mock(spec=os.DirEntry, path=str(self.root / "entry"))
                entry.stat.side_effect = metadata
                self.assertEqual(linked, folder_walk.is_folder_link(entry))

    def test_a_link_named_like_a_skipped_folder_is_skipped_unreported(self) -> None:
        self.link(self.base, "node_modules")
        self.assertEqual([], walk_files(self.root, every_file).not_entered)

    def test_the_top_is_searched_even_when_it_is_a_link(self) -> None:
        self.write("real/file.txt")
        top = self.link(self.root / "real", "top")
        self.assertEqual([top / "file.txt"], walk_files(top, every_file).files)

    def test_a_followed_link_is_entered_but_never_back_into_a_folder_the_walk_is_inside(self) -> None:
        self.write("target/file.txt")
        self.link(self.root / "target", "linked")
        self.link(self.root, "linked_root")
        self.link(self.root / "target", "target/self")
        walk = walk_files(self.root, every_file, follow=lambda path: path.name != "linked_root")
        self.assertEqual(["linked/file.txt", "target/file.txt"], self.files(walk))
        self.assertEqual(
            [("linked_root", LINKED), ("linked/self", LOOP), ("target/self", LOOP)], self.not_entered(walk)
        )
        self.assertEqual(
            "the folder is a link back into a folder the search is inside, which it does not enter again", LOOP_REASON
        )
        walk = walk_files(self.root, every_file, follow=lambda path: True)
        self.assertIn(("linked_root", LOOP), self.not_entered(walk))
        self.assertEqual(["linked/file.txt", "target/file.txt"], self.files(walk))


class RecordedEntry:
    """A listed entry whose metadata calls are recorded in `touched` with whether each follows a link."""

    def __init__(self, entry: os.DirEntry[str], touched: list[tuple[str, bool]]) -> None:
        self.entry, self.touched, self.name, self.path = entry, touched, entry.name, entry.path

    def stat(self, *, follow_symlinks: bool = True) -> os.stat_result:
        self.touched.append((self.path, follow_symlinks))
        return self.entry.stat(follow_symlinks=follow_symlinks)

    def is_dir(self, *, follow_symlinks: bool = True) -> bool:
        self.touched.append((self.path, follow_symlinks))
        return self.entry.is_dir(follow_symlinks=follow_symlinks)

    def is_file(self, *, follow_symlinks: bool = True) -> bool:
        self.touched.append((self.path, follow_symlinks))
        return self.entry.is_file(follow_symlinks=follow_symlinks)

    def is_symlink(self) -> bool:
        self.touched.append((self.path, False))
        return self.entry.is_symlink()


@contextlib.contextmanager
def recording(touched: list[tuple[str, bool]]) -> Iterator[None]:
    """Record each path `os.stat`, `os.lstat`, `os.scandir`, `os.readlink`, `os.open`, `open`, and a listed entry's
    metadata calls reach, with whether the call follows a link there."""
    real_scandir, real_stat, real_lstat, real_readlink = os.scandir, os.stat, os.lstat, os.readlink
    real_os_open, real_open = os.open, io.open

    @contextlib.contextmanager
    def scandir(path: Any = ".") -> Iterator[Iterator[RecordedEntry]]:
        touched.append((os.fsdecode(path), True))
        with real_scandir(path) as listing:
            yield (RecordedEntry(entry, touched) for entry in listing)

    def stat(path: Any, *rest: Any, follow_symlinks: bool = True, **options: Any) -> os.stat_result:
        touched.append((os.fsdecode(path), follow_symlinks))
        return real_stat(path, *rest, follow_symlinks=follow_symlinks, **options)

    def lstat(path: Any, *rest: Any, **options: Any) -> os.stat_result:
        touched.append((os.fsdecode(path), False))
        return real_lstat(path, *rest, **options)

    def readlink(path: Any, *rest: Any, **options: Any) -> Any:
        touched.append((os.fsdecode(path), False))
        return real_readlink(path, *rest, **options)

    def os_open(path: Any, *rest: Any, **options: Any) -> int:
        touched.append((os.fsdecode(path), True))
        return real_os_open(path, *rest, **options)

    def opened(path: Any, *rest: Any, **options: Any) -> Any:
        if not isinstance(path, int):
            touched.append((os.fsdecode(path), True))
        return real_open(path, *rest, **options)

    with (
        mock.patch.object(os, "scandir", scandir),
        mock.patch.object(os, "stat", stat),
        mock.patch.object(os, "lstat", lstat),
        mock.patch.object(os, "readlink", readlink),
        mock.patch.object(os, "open", os_open),
        mock.patch.object(io, "open", opened),
        mock.patch("builtins.open", opened),
    ):
        yield


def reached(touched: list[tuple[str, bool]], links: list[Path], outside: Path) -> list[str]:
    """The touched paths below `outside`, a stat or listing of it, or a path that follows one of `links` or lies below
    it."""
    found = []
    for name, follows in touched:
        path = Path(name)
        below = path.is_relative_to(outside) and (follows or path != outside)
        if below or any((path == link and follows) or (path != link and path.is_relative_to(link)) for link in links):
            found.append(name)
    return found


@LINKABLE
class OutsideLinkTests(WalkTestCase):
    """`followed_inside` and `outside_link_refusal` follow a path's links inside a tree as text, never outside it, and
    a walk given that tree follows no link entry out of it."""

    def outside(self, link: Path, target: Path | str) -> str:
        target_text = target.as_posix() if isinstance(target, Path) else target
        return (
            f"{link.as_posix()} is a link to {target_text}, outside the examined tree {self.root.as_posix()}, which "
            "the reader does not follow"
        )

    def test_a_link_whose_target_stays_inside_the_tree_is_followed_there_and_so_is_a_plain_or_missing_path(
        self,
    ) -> None:
        # Relative and absolute targets inside the tree, a folder link inside it, and a `..` that steps back inside
        # are each followed as the system follows them; a missing name ends the look with the rest as written, and a
        # path outside the tree, or whose own `..` climbs out of it, is `within`'s question.
        self.write("Lib/Lib.csproj")
        lib = self.root / "Lib" / "Lib.csproj"
        (self.root / "In.csproj").symlink_to("Lib/Lib.csproj")
        (self.root / "Abs.csproj").symlink_to(lib)
        self.link(self.root / "Lib", "Via")
        (self.root / "Lib" / "Up.csproj").symlink_to("../Via/./Lib.csproj")
        cases = (
            (self.root / "In.csproj", lib),
            (self.root / "Abs.csproj", lib),
            (self.root / "Via" / "Lib.csproj", lib),
            (self.root / "Lib" / "Up.csproj", lib),
            (lib, lib),
            (self.root / "Gone" / "Gone.csproj", self.root / "Gone" / "Gone.csproj"),
            (lib / "Under.csproj", lib / "Under.csproj"),
            (self.base / "Elsewhere.csproj", None),
            (self.root / "Lib" / ".." / ".." / "tree" / "In.csproj", None),
        )
        for path, inside in cases:
            with self.subTest(path=path):
                self.assertEqual((inside, None), followed_inside(path, self.root))
                self.assertIsNone(outside_link_refusal(path, self.root))

    def test_the_recorder_sees_a_file_read_through_a_link_however_it_is_opened(self) -> None:
        # What holds the cases below to "opened": a reader that opens a file behind a link is seen by each way Python
        # opens one.
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "F.csproj").write_text("x\n", encoding="utf-8")
        link = self.root / "F.csproj"
        link.symlink_to(outside / "F.csproj")

        def built_in(path: Path) -> None:
            with open(path, "rb") as handle:  # noqa: PTH123 - the built-in is one of the ways recorded
                handle.read()

        def descriptor(path: Path) -> None:
            os.close(os.open(path, os.O_RDONLY))

        for name, read in (("open", built_in), ("os.open", descriptor), ("Path.read_bytes", Path.read_bytes)):
            with self.subTest(name):
                touched: list[tuple[str, bool]] = []
                with recording(touched):
                    read(link)
                self.assertEqual([str(link)], reached(touched, [link], outside))

    def test_a_link_leading_outside_the_tree_is_refused_naming_the_link_whose_text_leads_out(self) -> None:
        # An absolute target, a relative one climbing out with `..`, a `..` after a folder link that leads outside
        # (which the text alone reads as inside), and a `..` a link's text holds after a second link inside the tree,
        # which names the first link, the one whose `..` climbs out, are each refused with no stat, lstat, readlink, or
        # listing of anything outside the tree.
        outside = self.base / "outside"
        (outside / "sub").mkdir(parents=True)
        (outside / "F.csproj").write_text("x\n", encoding="utf-8")
        (self.root / "x" / "y").mkdir(parents=True)
        (self.root / "Abs.csproj").symlink_to(outside / "F.csproj")
        (self.root / "Rel.csproj").symlink_to("../outside/F.csproj")
        out = self.link(outside / "sub", "Out")
        (self.root / "Back.csproj").symlink_to("Out/../F.csproj")
        (self.root / "D2").symlink_to(self.root / "x" / "y", target_is_directory=True)
        climb = "D2/../../../outside/F.csproj"
        (self.root / "V.csproj").symlink_to(climb)
        cases = (
            (self.root / "Abs.csproj", self.outside(self.root / "Abs.csproj", outside / "F.csproj")),
            (self.root / "Rel.csproj", self.outside(self.root / "Rel.csproj", "../outside/F.csproj")),
            (self.root / "Back.csproj", self.outside(out, outside / "sub")),
            (out / "F.csproj", self.outside(out, outside / "sub")),
            (self.root / "V.csproj", self.outside(self.root / "V.csproj", climb)),
        )
        touched: list[tuple[str, bool]] = []
        for path, reason in cases:
            with self.subTest(path=path), recording(touched):
                self.assertEqual((None, reason), followed_inside(path, self.root))
        self.assertIn((str(out), False), touched)
        self.assertEqual([], reached(touched, [out], outside))

    def test_an_absolute_target_naming_the_tree_through_a_dot_dot_is_judged_by_the_text_the_link_holds(self) -> None:
        # Linux and macOS keep the `..` in the link's text, so it is refused; Windows takes it out as the link is
        # made, so the text names the tree plainly and is followed.
        project = self.root / "Lib.csproj"
        written = f"{self.root.as_posix()}/../{self.root.name}/Lib.csproj"
        alias = self.root / "Alias.csproj"
        alias.symlink_to(written)
        held = without_extended_prefix(alias.readlink())
        if sys.platform == "win32":
            self.assertEqual(project, held)
            self.assertEqual((project, None), followed_inside(alias, self.root))
        else:
            self.assertEqual(Path(written), held)
            self.assertEqual((None, self.outside(alias, written)), followed_inside(alias, self.root))

    def test_an_absolute_target_is_followed_from_the_tree_not_from_the_links_folder(self) -> None:
        # Sub/A.csproj's absolute target names .h/B.csproj from the tree's top, never from Sub, where nothing is; that
        # second link leads outside, so the path is refused naming it, with nothing outside reached.
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "F.csproj").write_text("x\n", encoding="utf-8")
        (self.root / "Sub").mkdir()
        (self.root / ".h").mkdir()
        second = self.root / ".h" / "B.csproj"
        second.symlink_to(outside / "F.csproj")
        (self.root / "Sub" / "A.csproj").symlink_to(second)
        touched: list[tuple[str, bool]] = []
        with recording(touched):
            answer = followed_inside(self.root / "Sub" / "A.csproj", self.root)
        self.assertEqual((None, self.outside(second, outside / "F.csproj")), answer)
        self.assertEqual([], reached(touched, [second], outside))

    def test_a_loop_of_links_an_unreadable_link_and_an_unreadable_name_are_refused(self) -> None:
        loop = self.root / "Loop.csproj"
        loop.symlink_to("Loop.csproj")
        self.assertEqual(40, LINK_LIMIT)
        self.assertEqual(
            "more than 40 links lie on the way to it, which the reader does not follow",
            outside_link_refusal(loop, self.root),
        )
        # A chain as long as the limit is followed; one link more is refused.
        chain = self.root / "Chain.csproj"
        chain.symlink_to("Next.csproj")
        self.write("Next.csproj")
        with mock.patch.object(folder_walk, "LINK_LIMIT", 1):
            self.assertEqual((self.root / "Next.csproj", None), followed_inside(chain, self.root))
        with mock.patch.object(folder_walk, "LINK_LIMIT", 0):
            self.assertEqual(
                "more than 0 links lie on the way to it, which the reader does not follow",
                outside_link_refusal(chain, self.root),
            )
        real_readlink = os.readlink

        def readlink(path: Any, *rest: Any, **options: Any) -> Any:
            if Path(path) == chain:
                raise PermissionError(13, "Access is denied")
            return real_readlink(path, *rest, **options)

        with mock.patch.object(os, "readlink", readlink):
            self.assertEqual(
                f"{chain.as_posix()} is a link whose target cannot be read: Access is denied",
                outside_link_refusal(chain, self.root),
            )
        locked = self.root / "Locked"
        real_lstat = os.lstat

        def lstat(path: Any, *rest: Any, **options: Any) -> os.stat_result:
            if Path(path) == locked:
                raise PermissionError(13, "Access is denied")
            return real_lstat(path, *rest, **options)

        with mock.patch.object(os, "lstat", lstat):
            self.assertEqual("Access is denied", outside_link_refusal(locked / "Lib.csproj", self.root))

    def test_only_a_way_leading_outside_is_typed_leads_outside(self) -> None:
        # A caller tells a way out of the tree from any other refusal by its type, never by reading its text back.
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "F.csproj").write_text("x\n", encoding="utf-8")
        (self.root / "Abs.csproj").symlink_to(outside / "F.csproj")
        (self.root / "Rel.csproj").symlink_to("../outside/F.csproj")
        for name in ("Abs.csproj", "Rel.csproj"):
            with self.subTest(name=name):
                reason = followed_inside(self.root / name, self.root)[1]
                self.assertIsInstance(reason, LeadsOutside)
                self.assertIsInstance(reason, str)
        loop = self.root / "Loop.csproj"
        loop.symlink_to("Loop.csproj")
        chain = self.root / "Chain.csproj"
        chain.symlink_to("Next.csproj")
        self.write("Next.csproj")
        locked = self.root / "Locked"
        real_lstat = os.lstat

        def lstat(path: Any, *rest: Any, **options: Any) -> os.stat_result:
            if Path(path) == locked:
                raise PermissionError(13, "Access is denied")
            return real_lstat(path, *rest, **options)

        with mock.patch.object(folder_walk, "LINK_LIMIT", 0):
            limited = followed_inside(chain, self.root)[1]
        with mock.patch.object(os, "lstat", lstat):
            unreadable = followed_inside(locked / "Lib.csproj", self.root)[1]
        for name, reason in (("loop", followed_inside(loop, self.root)[1]), ("limit", limited), ("lstat", unreadable)):
            with self.subTest(name=name):
                self.assertIsNotNone(reason)
                self.assertNotIsInstance(reason, LeadsOutside)

    def test_a_walk_given_its_tree_follows_no_link_entry_out_of_it_not_even_to_learn_what_it_is(self) -> None:
        # A wanted link to a file outside is given to the caller to refuse, any other link leading outside is reported
        # as a link the search does not follow, a skipped or pruned one is passed over unreported, and a link to a
        # folder inside the tree is still told apart by its target, as before.
        outside = self.base / "outside"
        (outside / "dir").mkdir(parents=True)
        (outside / "F.csproj").write_text("x\n", encoding="utf-8")
        (outside / "README").write_text("x\n", encoding="utf-8")
        self.write("Lib/Lib.csproj")
        (self.root / "F.csproj").symlink_to(outside / "F.csproj")
        (self.root / "README").symlink_to(outside / "README")
        folders = [self.link(outside / "dir", name) for name in ("Ref", "obj", ".hidden")]
        self.link(self.root / "Lib", "Inside")
        links = [self.root / "F.csproj", self.root / "README", *folders]
        touched: list[tuple[str, bool]] = []
        with recording(touched):
            walk = walk_files(self.root, lambda name: name.endswith(".csproj"), prune=is_hidden, tree=self.root)
        self.assertEqual(["F.csproj", "Lib/Lib.csproj"], self.files(walk))
        # A link leading outside is reported as the folder is listed; one inside, as the walk would enter it.
        self.assertEqual([("README", LINKED), ("Ref", LINKED), ("Inside", LINKED)], self.not_entered(walk))
        self.assertEqual(
            [LINKED_OUT_REASON, LINKED_OUT_REASON, LINKED_REASON], [entry.reason for entry in walk.not_entered]
        )
        self.assertEqual(
            "the entry is a junction or a symbolic link that leads outside the examined tree, which the search does "
            "not follow",
            LINKED_OUT_REASON,
        )
        self.assertEqual([], reached(touched, links, outside))
        # Without a tree, the walk tells a link's kind by following it, as it always has.
        touched.clear()
        with recording(touched):
            walk_files(self.root, lambda name: name.endswith(".csproj"), prune=is_hidden)
        self.assertNotEqual([], reached(touched, links, outside))


# The header macOS writes at the start of an AppleDouble sidecar, written out so the walk is held to it, not to the
# constant: the magic number 0x00051607, then the version 0x00020000, big-endian.
APPLE_DOUBLE_HEADER = b"\x00\x05\x16\x07\x00\x02\x00\x00"
SIDECAR_BYTES = APPLE_DOUBLE_HEADER + b"Mac OS X        \x00\x02"


@contextlib.contextmanager
def recording_opens(opened: list[str]) -> Iterator[None]:
    """Record the name of each file `Path.open` opens, the open `apple_double.is_sidecar` makes."""
    real = Path.open

    def recorded(path: Path, *arguments: Any, **keywords: Any) -> Any:
        opened.append(path.name)
        return real(path, *arguments, **keywords)

    with mock.patch.object(Path, "open", recorded):
        yield


class UnreadableReparsePointTests(WalkTestCase):
    """A reparse point Windows' `os.readlink` cannot read, an app execution alias or a WSL link, raises ValueError
    there rather than OSError. It is refused as any link whose text cannot be read is, and never ends the run. A real
    folder link stands in for it, a junction on Windows and a symbolic link elsewhere, with its readlink raising what
    Windows raises, so the case runs on every platform."""

    def unreadable(self, link: Path) -> contextlib.AbstractContextManager[Any]:
        real_readlink = os.readlink

        def readlink(path: Any, *rest: Any, **options: Any) -> Any:
            if Path(path) == link:
                raise ValueError("not a symbolic link")
            return real_readlink(path, *rest, **options)

        return mock.patch.object(os, "readlink", readlink)

    def test_a_link_whose_text_raises_value_error_is_refused_naming_it_and_the_walk_goes_on(self) -> None:
        self.write("Lib/Lib.csproj", "Kept.csproj")
        alias = self.link(self.root / "Lib", "Alias")
        reason = f"{alias.as_posix()} is a link whose target cannot be read: not a symbolic link"
        with self.unreadable(alias):
            self.assertEqual((None, reason), followed_inside(alias / "Lib.csproj", self.root))
            self.assertEqual(reason, outside_link_refusal(alias / "Lib.csproj", self.root))
            self.assertNotIsInstance(outside_link_refusal(alias / "Lib.csproj", self.root), LeadsOutside)
            walk = walk_files(self.root, lambda name: name.endswith(".csproj"), tree=self.root)
        self.assertEqual(["Kept.csproj", "Lib/Lib.csproj"], self.files(walk))
        self.assertEqual([NotEntered(alias, LINKED, LINKED_OUT_REASON)], walk.not_entered)


class SidecarTests(WalkTestCase):
    """A walk leaves out the AppleDouble sidecars macOS writes beside a file or folder on a FAT, exFAT, or SMB volume,
    planted here with the bytes macOS writes, so these hold on every platform; any other `._` entry is the caller's."""

    def plant(self, relative: str, content: bytes = SIDECAR_BYTES) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_a_sidecar_beside_its_file_or_folder_is_left_out_unreported_with_or_without_a_tree(self) -> None:
        self.write("doc.md", "docs/inner.md", "src/Lib.csproj")
        for sidecar in ("._doc.md", "._docs", "._src", "src/._Lib.csproj", "docs/._inner.md"):
            self.plant(sidecar)
        self.plant("._exact", APPLE_DOUBLE_HEADER)
        self.write("exact")
        for tree in (None, self.root):
            with self.subTest(tree=tree):
                walk = walk_files(self.root, every_file, tree=tree)
                self.assertEqual(["doc.md", "exact", "docs/inner.md", "src/Lib.csproj"], self.files(walk))
                self.assertEqual([], walk.not_entered)
                projects = walk_files(self.root, lambda name: name.endswith(".csproj"), tree=tree)
                self.assertEqual(["src/Lib.csproj"], self.files(projects))

    def test_any_other_dot_underscore_entry_is_the_callers(self) -> None:
        self.write("plain.md", "short.md", "doc.md", "Other.md", "._folder/inside.md", "folder/kept.md")
        kept = {
            "._alone.md": SIDECAR_BYTES,
            "._plain.md": b"plain text, long enough to hold a header\n",
            "._short.md": APPLE_DOUBLE_HEADER[:7],
            "._other.md": SIDECAR_BYTES,
            "._empty.md": b"",
            "._": SIDECAR_BYTES,
        }
        for name, content in kept.items():
            self.plant(name, content)
        walk = walk_files(self.root, every_file)
        self.assertEqual(
            [
                "._",
                "._alone.md",
                "._empty.md",
                "._other.md",
                "._plain.md",
                "._short.md",
                "Other.md",
                "doc.md",
                "plain.md",
                "short.md",
                "._folder/inside.md",
                "folder/kept.md",
            ],
            self.files(walk),
        )
        self.assertEqual([], walk.not_entered)

    def test_a_dot_underscore_file_whose_header_cannot_be_read_is_the_callers(self) -> None:
        self.write("doc.md")
        self.plant("._doc.md")
        with mock.patch.object(Path, "open", side_effect=PermissionError(13, "Permission denied")):
            walk = walk_files(self.root, every_file)
        self.assertEqual(["._doc.md", "doc.md"], self.files(walk))
        self.assertEqual([], walk.not_entered)

    def test_a_dot_underscore_entry_whose_metadata_cannot_be_read_is_reported_and_the_walk_goes_on(self) -> None:
        self.write("doc.md", "kept.md", "later/inside.md")
        self.plant("._doc.md")
        listing = os.scandir
        failure = OSError(5, "Input/output error")

        class FailingEntry:
            def __init__(self, entry: os.DirEntry[str]) -> None:
                self.entry, self.name, self.path = entry, entry.name, entry.path

            def stat(self, *, follow_symlinks: bool = True) -> os.stat_result:
                if self.name == "._doc.md":
                    raise failure
                return self.entry.stat(follow_symlinks=follow_symlinks)

            def is_dir(self, *, follow_symlinks: bool = True) -> bool:
                return self.entry.is_dir(follow_symlinks=follow_symlinks)

        @contextlib.contextmanager
        def scandir(path: Any = ".") -> Iterator[Iterator[FailingEntry]]:
            with listing(path) as entries:
                yield (FailingEntry(entry) for entry in entries)

        with mock.patch.object(os, "scandir", scandir):
            walk = walk_files(self.root, every_file)
        self.assertEqual(["doc.md", "kept.md", "later/inside.md"], self.files(walk))
        self.assertEqual(
            [NotEntered(self.root / "._doc.md", UNEXAMINED, "the entry cannot be examined: Input/output error")],
            walk.not_entered,
        )
        self.assertIs(failure, walk.not_entered[0].error)

    def test_only_a_wanted_regular_file_named_beside_its_sibling_is_opened(self) -> None:
        self.write("doc.md", "App.csproj", "readme.txt")
        for sidecar in ("._doc.md", "._App.csproj", "._alone.csproj"):
            self.plant(sidecar)
        opened: list[str] = []
        with recording_opens(opened):
            walk = walk_files(self.root, lambda name: name.endswith(".csproj"))
        self.assertEqual(["._alone.csproj", "App.csproj"], self.files(walk))
        self.assertEqual(["._App.csproj"], opened, "neither an unwanted name nor one with no sibling is opened")

    def test_an_entry_that_is_not_a_regular_file_by_its_own_metadata_is_never_opened(self) -> None:
        # A link, a reparse point of any kind, a pipe, and a device are kept unopened, judged from the entry's own
        # metadata, as link_probe judges a link, so these hold on every platform.
        reparse = stat.FILE_ATTRIBUTE_REPARSE_POINT
        cases = (
            ("a symbolic link", stat.S_IFLNK, 0, False),
            ("a file that is a reparse point", stat.S_IFREG, reparse, False),
            ("a pipe", stat.S_IFIFO, 0, False),
            ("a character device", stat.S_IFCHR, 0, False),
            ("a regular file", stat.S_IFREG, 0, True),
        )
        path = self.plant("._doc.md")
        for case, mode, attributes, sidecar in cases:
            with self.subTest(case=case):
                entry = mock.Mock(spec=os.DirEntry, path=str(path))
                entry.name = path.name
                entry.stat.return_value = mock.Mock(st_mode=mode, st_file_attributes=attributes)
                opened: list[str] = []
                with recording_opens(opened):
                    self.assertEqual(sidecar, folder_walk.is_sidecar_entry(entry, {"doc.md"}))
                self.assertEqual(["._doc.md"] if sidecar else [], opened)
                entry.stat.assert_called_once_with(follow_symlinks=False)
        plain = mock.Mock(spec=os.DirEntry, path=str(self.root / "doc.md"))
        plain.name = "doc.md"
        self.assertFalse(folder_walk.is_sidecar_entry(plain, {"doc.md", "oc.md"}))
        plain.stat.assert_not_called()


@unittest.skipIf(sys.platform == "win32", "Windows has no pipe a folder can hold")
class RealSidecarEntryTests(WalkTestCase):
    """A real link and a real pipe named like a sidecar beside their sibling are given unopened, on Linux and macOS."""

    def test_a_link_or_a_pipe_named_like_a_sidecar_is_given_and_never_opened(self) -> None:
        self.write("doc.md", "pipe.md", "out.md")
        header = self.base / "header"
        header.write_bytes(SIDECAR_BYTES)
        (self.root / "._doc.md").symlink_to(self.root / "doc.md")
        (self.root / "inside").write_bytes(SIDECAR_BYTES)
        (self.root / "._inside").symlink_to(self.root / "inside")
        (self.root / "._out.md").symlink_to(header)
        os.mkfifo(self.root / "._pipe.md")  # type: ignore[attr-defined, unused-ignore]  # Unix only
        opened: list[str] = []
        for tree in (None, self.root):
            with self.subTest(tree=tree), recording_opens(opened):
                walk = walk_files(self.root, every_file, tree=tree)
                self.assertEqual(
                    ["._doc.md", "._inside", "._out.md", "._pipe.md", "doc.md", "inside", "out.md", "pipe.md"],
                    self.files(walk),
                )
        self.assertEqual([], opened)


# The first eight bytes Finder writes in a .DS_Store, an alignment word and its magic number, written out here rather
# than taken from ds_store, so the walk is held to the bytes Finder writes.
FINDER_STORE_BYTES = b"\x00\x00\x00\x01Bud1" + b"\x00\x00\x10\x00" + b"\x00" * 16


class FinderStoreTests(WalkTestCase):
    """A walk leaves out the `.DS_Store` macOS Finder writes into each folder it opens, recognized by its name and its
    header, planted here with the bytes Finder writes, so these hold on every platform; any other file of that name is
    the caller's."""

    def plant(self, relative: str, content: bytes = FINDER_STORE_BYTES) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_a_ds_store_finder_wrote_is_left_out_unreported_with_or_without_a_tree(self) -> None:
        self.write("doc.md", "agents/reviewer.agent.md")
        for store in (".DS_Store", "agents/.DS_Store", "empty/.DS_Store"):
            self.plant(store)
        for tree in (None, self.root):
            with self.subTest(tree=tree):
                walk = walk_files(self.root, every_file, tree=tree)
                self.assertEqual(["doc.md", "agents/reviewer.agent.md"], self.files(walk))
                self.assertEqual([], walk.not_entered)

    def test_any_other_ds_store_is_the_callers(self) -> None:
        kept = {
            "plain/.DS_Store": b"my own notes, long enough to hold a header\n",
            "short/.DS_Store": FINDER_STORE_BYTES[:7],
            "empty/.DS_Store": b"",
            "other/.DS_Store": b"\x00\x00\x00\x02Bud1",
            "named/notes.DS_Store": FINDER_STORE_BYTES,
            "named/.DS_Store.bak": FINDER_STORE_BYTES,
        }
        for name, content in kept.items():
            self.plant(name, content)
        walk = walk_files(self.root, every_file)
        self.assertEqual(sorted(kept), sorted(self.files(walk)))
        self.assertEqual([], walk.not_entered)

    def test_a_ds_store_whose_header_cannot_be_read_is_the_callers(self) -> None:
        self.write("doc.md")
        self.plant(".DS_Store")
        with mock.patch.object(Path, "open", side_effect=PermissionError(13, "Permission denied")):
            walk = walk_files(self.root, every_file)
        self.assertEqual([".DS_Store", "doc.md"], self.files(walk))
        self.assertEqual([], walk.not_entered)

    def test_only_a_wanted_regular_file_named_ds_store_is_opened(self) -> None:
        self.write("doc.md", "App.csproj")
        self.plant(".DS_Store")
        self.plant("notes.DS_Store")
        opened: list[str] = []
        with recording_opens(opened):
            projects = walk_files(self.root, lambda name: name.endswith(".csproj"))
        self.assertEqual(["App.csproj"], self.files(projects))
        self.assertEqual([], opened, "a name the caller does not want is never opened")
        with recording_opens(opened):
            walk = walk_files(self.root, every_file)
        self.assertEqual(["App.csproj", "doc.md", "notes.DS_Store"], self.files(walk))
        self.assertEqual([".DS_Store"], opened)

    def test_an_entry_that_is_not_a_regular_file_by_its_own_metadata_is_never_opened(self) -> None:
        # A link, a reparse point of any kind, a pipe, and a device are kept unopened, judged from the entry's own
        # metadata, as link_probe judges a link, so these hold on every platform.
        reparse = stat.FILE_ATTRIBUTE_REPARSE_POINT
        cases = (
            ("a symbolic link", stat.S_IFLNK, 0, False),
            ("a file that is a reparse point", stat.S_IFREG, reparse, False),
            ("a pipe", stat.S_IFIFO, 0, False),
            ("a character device", stat.S_IFCHR, 0, False),
            ("a regular file", stat.S_IFREG, 0, True),
        )
        path = self.plant(".DS_Store")
        for case, mode, attributes, finders in cases:
            with self.subTest(case=case):
                entry = mock.Mock(spec=os.DirEntry, path=str(path))
                entry.name = path.name
                entry.stat.return_value = mock.Mock(st_mode=mode, st_file_attributes=attributes)
                opened: list[str] = []
                with recording_opens(opened):
                    self.assertEqual(finders, folder_walk.is_ds_store_entry(entry))
                self.assertEqual([".DS_Store"] if finders else [], opened)
                entry.stat.assert_called_once_with(follow_symlinks=False)
        other = mock.Mock(spec=os.DirEntry, path=str(self.root / "doc.md"))
        other.name = "doc.md"
        self.assertFalse(folder_walk.is_ds_store_entry(other))
        other.stat.assert_not_called()


@LINKABLE
class RealFinderStoreEntryTests(WalkTestCase):
    """A real link named `.DS_Store` to a file holding Finder's header is given unopened."""

    def test_a_link_named_ds_store_is_given_and_never_opened(self) -> None:
        header = self.base / "header"
        header.write_bytes(FINDER_STORE_BYTES)
        (self.root / ".DS_Store").symlink_to(header)
        opened: list[str] = []
        for tree in (None, self.root):
            with self.subTest(tree=tree), recording_opens(opened):
                walk = walk_files(self.root, every_file, tree=tree)
                self.assertEqual([".DS_Store"], self.files(walk))
        self.assertEqual([], opened)


class FailureTests(WalkTestCase):
    def test_a_folder_that_cannot_be_listed_is_reported_and_the_walk_goes_on(self) -> None:
        self.write("a/locked/hidden.txt", "a/open.txt", "b/open.txt")
        listing = os.scandir

        def scandir(path: str | os.PathLike[str]) -> object:
            if Path(path).name == "locked":
                raise PermissionError(13, "Access is denied")
            return listing(path)

        with mock.patch.object(os, "scandir", scandir):
            walk = walk_files(self.root, every_file)
        self.assertEqual(["a/open.txt", "b/open.txt"], self.files(walk))
        self.assertEqual(
            [NotEntered(self.root / "a/locked", UNLISTABLE, "the folder cannot be listed: Access is denied")],
            walk.not_entered,
        )

    def test_a_top_that_cannot_be_listed_is_reported(self) -> None:
        missing = self.root / "missing"
        for follow in (None, lambda path: True):
            walk = walk_files(missing, every_file, follow=follow)
            self.assertEqual([], walk.files)
            self.assertEqual([(missing, UNLISTABLE)], [(entry.path, entry.kind) for entry in walk.not_entered])

    def test_an_entry_that_cannot_be_examined_is_reported_and_the_walk_goes_on(self) -> None:
        self.write("broken.txt", "kept.txt")
        real = folder_walk.is_folder_link

        def is_folder_link(entry: os.DirEntry[str]) -> bool:
            if entry.name == "broken.txt":
                raise OSError(5, "Input/output error")
            return real(entry)

        with mock.patch.object(folder_walk, "is_folder_link", is_folder_link):
            walk = walk_files(self.root, every_file)
        self.assertEqual(["kept.txt"], self.files(walk))
        self.assertEqual(
            [NotEntered(self.root / "broken.txt", UNEXAMINED, "the entry cannot be examined: Input/output error")],
            walk.not_entered,
        )


def test_each_kind_the_walk_reports_is_named_once() -> None:
    kinds = ("linked", "loop", "nested-checkout", "unlistable", "unexamined", "bounded")
    assert get_args(folder_walk.NotEnteredKind) == kinds
    assert kinds == (LINKED, LOOP, NESTED_CHECKOUT, UNLISTABLE, UNEXAMINED, BOUNDED)
