"""Regression tests for the one test of whether a path lies inside a tree."""

from __future__ import annotations

import contextlib
import errno
import os
import sys
import tempfile
import unittest
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import path_containment
import path_keys
from path_containment import (
    may_begin_as,
    may_lie_in,
    named_path,
    overlaps,
    posix_within,
    refusal,
    refused_in,
    resolved_path,
    strictly_resolved_path,
    within,
    written_refusal,
)
from test_permission_denial import makes_file_links

# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = unittest.skipUnless(makes_file_links(), "Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "LINKABLE leaves out a test that makes a symbolic link where "
    "test_permission_denial.makes_file_links finds that Windows withholds the privilege it needs",
}


def is_loop(error: OSError) -> bool:
    """Whether the system refused a symbolic link loop, which Windows gives an error number of its own, ELOOP only
    elsewhere: ERROR_CANT_RESOLVE_FILENAME, 1921."""
    return error.errno == errno.ELOOP or getattr(error, "winerror", None) == 1921


def link_folder(target: Path, link: Path) -> None:
    """A real link to a folder: a junction on Windows, which needs no privilege, else a symbolic link."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


@contextlib.contextmanager
def nul_resolved_as_on_windows() -> Iterator[None]:
    """`os.path.realpath` as Windows answers a path holding a NUL: given back made absolute, or, when strict, an
    OSError, where Linux and macOS raise ValueError. Any other path is resolved as the platform resolves it."""
    real = os.path.realpath

    def realpath(path: str | os.PathLike[str], *, strict: bool = False) -> str:
        text = os.fspath(path)
        if "\0" not in text:
            return real(text, strict=strict)
        if strict:
            raise OSError("embedded null character")
        return os.path.abspath(text)  # noqa: PTH100 - as Windows' realpath does

    with mock.patch.object(os.path, "realpath", realpath):
        yield


@LINKABLE
class ResolvedPathTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(os.path.realpath(temporary.name))

    def test_a_link_and_a_parent_reference_are_followed(self) -> None:
        target = self.root / "target"
        target.mkdir()
        (self.root / "link").symlink_to(target, target_is_directory=True)
        self.assertEqual(target / "x", resolved_path(self.root / "link" / "inner" / ".." / "x"))
        self.assertEqual(target, resolved_path(str(self.root / "link")))

    def test_a_symbolic_link_loop_is_left_unresolved(self) -> None:
        loop = self.root / "loop"
        loop.symlink_to(loop)
        for path in (loop, loop / "x"):
            with self.subTest(path=path):
                self.assertEqual(path, resolved_path(path))

    def test_a_symbolic_link_loop_raises_oserror_from_a_strict_resolution(self) -> None:
        loop = self.root / "loop"
        loop.symlink_to(loop)
        for path in (loop, loop / "x"):
            with self.subTest(path=path), self.assertRaises(OSError) as raised:
                strictly_resolved_path(path)
            self.assertTrue(is_loop(raised.exception), raised.exception)

    def test_a_strictly_resolved_path_follows_links_and_refuses_a_missing_part(self) -> None:
        target = self.root / "target"
        target.mkdir()
        (target / "x").write_text("", encoding="utf-8")
        (self.root / "link").symlink_to(target, target_is_directory=True)
        self.assertEqual(target / "x", strictly_resolved_path(self.root / "link" / "x"))
        with self.assertRaises(FileNotFoundError):
            strictly_resolved_path(self.root / "link" / "missing")


class NamedPathTests(unittest.TestCase):
    """`links` leads to `far/deep`, so Linux and macOS open `links/..` as `far` and Windows, by name, as the root."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(os.path.realpath(temporary.name))
        (self.root / "far" / "deep").mkdir(parents=True)
        link_folder(self.root / "far" / "deep", self.root / "links")
        self.stepped = self.root if sys.platform == "win32" else self.root / "far"

    def test_a_dot_dot_after_a_link_steps_back_as_the_system_opens_it(self) -> None:
        self.assertEqual(self.stepped / "repo", named_path(self.root / "links" / ".." / "repo"))
        self.assertEqual(self.stepped, named_path(self.root / "links" / ".."))

    def test_every_dot_dot_up_to_the_last_is_resolved(self) -> None:
        spelled = self.root / "links" / ".." / "x" / ".." / "repo"
        self.assertEqual(self.stepped / "repo", named_path(spelled))

    def test_a_link_after_the_last_dot_dot_is_kept_as_named(self) -> None:
        spelled = self.root / "far" / ".." / "links" / "x"
        self.assertEqual(self.root / "links" / "x", named_path(spelled))

    def test_a_path_with_no_dot_dot_is_kept_as_named(self) -> None:
        for path in (self.root / "links" / "x", Path("links/x"), Path(), Path("a..b")):
            with self.subTest(path=path):
                self.assertEqual(path, named_path(path))

    def test_a_relative_path_is_opened_from_the_working_directory(self) -> None:
        with contextlib.chdir(self.root):
            self.assertEqual(self.stepped / "repo", named_path(Path("links/../repo")))
        with contextlib.chdir(self.root / "far" / "deep"):
            self.assertEqual(self.root / "far" / "repo", named_path(Path("../repo")))


class WithinTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tree = Path(temporary.name).resolve() / "tree"

    def test_a_path_below_the_tree_is_within_and_the_tree_itself_only_when_not_strict(self) -> None:
        self.assertTrue(within(self.tree / "a" / "b.txt", self.tree))
        self.assertTrue(within(self.tree / "a" / "b.txt", self.tree, strict=True))
        self.assertTrue(within(self.tree, self.tree))
        self.assertFalse(within(self.tree, self.tree, strict=True))
        self.assertFalse(within(self.tree / "a" / "..", self.tree, strict=True))

    def test_a_parent_segment_a_sibling_sharing_the_name_and_the_parent_are_outside(self) -> None:
        self.assertFalse(within(self.tree / ".." / "other", self.tree))
        self.assertFalse(within(self.tree / "a" / ".." / ".." / "tree-other", self.tree))
        self.assertFalse(within(self.tree.parent / "tree-other" / "x", self.tree))
        self.assertFalse(within(self.tree.parent, self.tree))
        self.assertTrue(within(self.tree / "a" / ".." / "b", self.tree, strict=True))

    def test_text_and_path_forms_compare_alike(self) -> None:
        self.assertTrue(within(str(self.tree / "a"), str(self.tree)))
        self.assertTrue(within(os.fspath(self.tree / "a"), self.tree))

    def test_a_relative_path_is_taken_against_the_working_directory(self) -> None:
        with mock.patch.object(Path, "cwd", return_value=self.tree):
            self.assertTrue(within("a/b", self.tree, strict=True))
            self.assertTrue(within(PurePosixPath("a/b"), "a"))
            self.assertFalse(within(PurePosixPath("a/../b"), "a"))
            self.assertFalse(within("../x", self.tree))
        self.assertFalse(within(self.tree / "a", "a"))

    def test_names_compare_as_the_tree_s_file_system_compares_them(self) -> None:
        # The temporary directory folds case on NTFS and APFS by default and keeps it on Linux: within follows the file
        # system, never the platform's name.
        self.tree.mkdir()
        folds = path_keys.folds_case(self.tree.parent)
        (self.tree.parent / "Probe").mkdir()
        self.assertEqual(folds, (self.tree.parent / "pROBE").is_dir())
        self.assertEqual(folds, within(self.tree / "A", self.tree / "a"))
        self.assertEqual(folds, within(self.tree.parent / "TREE" / "x", self.tree))

    def test_a_spelling_the_tree_s_file_system_folds_is_inside_it_whatever_the_platform(self) -> None:
        for folds in (True, False):
            with (
                self.subTest(folds=folds),
                mock.patch.dict(path_keys._FOLDS_CASE, {str(self.tree.parent): folds}),
            ):
                self.assertEqual(folds, within(self.tree.parent / "TREE" / "skills" / "x", self.tree))
                self.assertEqual(folds, within(self.tree.parent / "Tree", self.tree, strict=False))
                self.assertFalse(within(self.tree.parent / "Tree", self.tree, strict=True))
                self.assertFalse(within(self.tree.parent / "TREE-other" / "x", self.tree))

    def test_a_normalization_form_is_inside_only_where_the_tree_s_directory_finds_one_entry(self) -> None:
        composed, decomposed = "caf\u00e9", "cafe\u0301"
        tree = self.tree.parent / composed
        tree.mkdir()
        try:
            one = os.path.samestat(os.lstat(self.tree.parent / decomposed), os.lstat(tree))
        except FileNotFoundError:
            one = False
        self.assertEqual(one, within(self.tree.parent / decomposed / "x", tree))

    def test_a_sibling_spelled_with_a_sign_lowercase_merges_is_outside_where_the_file_system_keeps_it_apart(
        self,
    ) -> None:
        # str.lower takes the Kelvin, Angstrom, and Ohm signs to k, the small a with ring, and the small omega, but
        # NTFS and Linux's file systems keep each apart from those letters, so a folder spelled with the sign is
        # another folder, outside the tree, wherever the tree's own directory does not find one entry under both.
        for sign, letter in (("\u212a", "K"), ("\u212b", "\u00c5"), ("\u2126", "\u03a9")):
            tree = self.tree.parent / f"{letter}x"
            tree.mkdir()
            sibling = self.tree.parent / f"{sign}x"
            try:
                one = os.path.samestat(os.lstat(sibling), os.lstat(tree))
            except FileNotFoundError:
                one = False
            with self.subTest(sign=sign):
                self.assertEqual(one, within(sibling / "evil", tree))
                if sys.platform in ("win32", "linux"):
                    self.assertFalse(within(sibling / "evil", tree))

    def test_a_tree_on_a_network_share_holds_only_its_own_spelling(self) -> None:
        # Nothing answers for a share, which may keep case, so another case below its anchor is outside.
        self.assertFalse(within("//srv/share/TREE/x", "//srv/share/tree"))
        self.assertTrue(within("//srv/share/tree/x", "//srv/share/tree"))

    def test_the_path_judged_is_never_asked(self) -> None:
        judged = self.tree.parent / "judged"
        (judged / "deep").mkdir(parents=True)
        asked: list[str] = []
        real = path_keys._asked_folds_case

        def answer(directory: str) -> bool | None:
            asked.append(directory)
            return real(directory)

        with mock.patch.object(path_keys, "_asked_folds_case", side_effect=answer):
            self.assertFalse(within(judged / "deep" / "x", self.tree))
        self.assertTrue(asked)
        self.assertFalse([directory for directory in asked if directory.startswith(str(judged))])

    @unittest.skipUnless(sys.platform == "win32", "only Windows has drives")
    def test_another_drive_is_outside(self) -> None:
        self.assertFalse(within("D:/tree/x", "C:/tree"))
        self.assertTrue(within("c:/Tree/x", "C:/tree"))
        self.assertFalse(within("//host/share/tree/x", "C:/tree"))


class RefusedInTests(unittest.TestCase):
    """`refused_in` refuses a path that may lie in the tree as given or as resolved, and `overlaps` two trees either of
    which may lie in the other, so neither a link nor a spelling a file system merges takes a path out."""

    LONG_S = "\N{LATIN SMALL LETTER LONG S}"

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.tree = self.root / ".claude" / "skills"
        self.tree.mkdir(parents=True)

    def test_a_spelling_a_file_system_merges_with_the_tree_s_is_refused(self) -> None:
        for spelled in (f"{self.LONG_S}kills", "SKILLS", f"{self.LONG_S}KILLS"):
            with self.subTest(spelled=spelled):
                self.assertTrue(refused_in(self.root / ".claude" / spelled / "review-prs" / "config.json", self.tree))
                self.assertTrue(refused_in(self.root / ".claude" / spelled, self.tree))

    def test_a_path_outside_the_tree_or_beside_it_is_not_refused(self) -> None:
        for path in (self.root / ".claude" / "skills-old" / "x", self.root / ".claude", self.root / "elsewhere"):
            with self.subTest(path=path):
                self.assertFalse(refused_in(path, self.tree))
        self.assertFalse(refused_in(self.tree / ".." / "other" / "x", self.tree))

    def test_a_link_that_leads_into_the_tree_is_refused_as_resolved(self) -> None:
        link = self.root / "link"
        link_folder(self.tree, link)
        self.assertFalse(may_lie_in(link / "x", self.tree), "only resolving shows it inside")
        self.assertTrue(refused_in(link / "x", self.tree))

    def test_a_tree_named_through_a_link_refuses_the_path_its_target_spells(self) -> None:
        link = self.root / "link"
        link_folder(self.tree, link)
        self.assertTrue(refused_in(self.tree / "x", link))

    def test_a_path_that_cannot_be_resolved_is_refused_never_raised(self) -> None:
        # Where such a path leads cannot be told, and a check where inside means refuse never reads that as outside.
        outside = self.root / "elsewhere"
        unresolvable = ValueError("lstat: embedded null character in path"), OSError(errno.EIO, "Input/output error")
        for failure in unresolvable:
            with self.subTest(failure=failure), mock.patch.object(os.path, "realpath", side_effect=failure):
                self.assertTrue(refused_in(outside, self.tree))
                self.assertTrue(overlaps(outside, self.tree))
        for path in (f"{outside}\0", self.tree / "a\0b"):
            with self.subTest(path=path):
                self.assertTrue(refused_in(path, self.tree))
                self.assertTrue(overlaps(self.tree, path))

    def test_a_nul_is_refused_where_resolving_it_raises_nothing(self) -> None:
        outside = self.root / "elsewhere"
        with nul_resolved_as_on_windows():
            for path, tree in ((f"{outside}\0", self.tree), (outside, f"{self.tree}\0"), (outside, Path("a\0b"))):
                with self.subTest(path=path, tree=tree):
                    self.assertTrue(refused_in(path, tree))
                    self.assertTrue(overlaps(path, tree))
            self.assertFalse(refused_in(outside, self.tree))

    def test_two_trees_overlap_when_either_may_lie_in_the_other(self) -> None:
        inside = self.tree / "a"
        self.assertTrue(overlaps(inside, self.tree))
        self.assertTrue(overlaps(self.tree, inside))
        self.assertTrue(overlaps(self.root / ".claude" / f"{self.LONG_S}kills", self.tree))
        self.assertTrue(overlaps(self.tree, self.tree))
        self.assertFalse(overlaps(self.root / ".claude" / "skills-old", self.tree))
        self.assertFalse(overlaps(self.root / "elsewhere", self.tree))


class MayBeginAsTests(unittest.TestCase):
    """`may_begin_as` takes a file, and each entry of its folder whose name begins with the file's in any spelling a
    file system may merge, so a check refuses whatever is kept beside the file without naming each ending."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def test_the_file_what_begins_with_its_name_and_what_lies_below_either_match_in_any_spelling(self) -> None:
        file = self.root / "work" / "sql.result.json"
        for name in (
            "sql.result.json",
            "sql.result.json.accepted",
            "sql.result.jsonx",
            "SQL.Result.json.kept",
            "sql.re\N{LATIN SMALL LETTER LONG S}ult.json.kept",
            "sql.result.json.kept/..namedfork/data",
            "other/../sql.result.json.kept",
        ):
            with self.subTest(name=name):
                self.assertTrue(may_begin_as(self.root / "work" / name, file))
        self.assertTrue(may_begin_as(self.root / "WORK" / "sql.result.json.kept", file))

    def test_another_name_another_folder_and_a_folder_on_the_way_do_not_match(self) -> None:
        file = self.root / "work" / "sql.result.json"
        for name in (
            "sql.result.jso",
            "sql.prompt.md",
            "my-sql.result.json",
            ".sql.result.json",
            "kept/sql.result.json",
        ):
            with self.subTest(name=name):
                self.assertFalse(may_begin_as(self.root / "work" / name, file))
        for path in (file.parent, self.root, self.root / "work2" / file.name, self.root / file.name):
            with self.subTest(path=path):
                self.assertFalse(may_begin_as(path, file))


class MayLieInTests(unittest.TestCase):
    """`may_lie_in` takes each spelling that differs from the tree's by case, as NTFS's letter table or Unicode's case
    folding maps it, or by composition, for the tree's, without asking any directory, so a check that refuses what lies
    inside refuses each of them."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def test_a_path_below_the_tree_lies_in_it_and_the_tree_itself_only_when_not_strict(self) -> None:
        tree = self.root / "tree"
        self.assertTrue(may_lie_in(tree / "a" / "b.txt", tree, strict=True))
        self.assertTrue(may_lie_in(tree, tree))
        self.assertFalse(may_lie_in(tree, tree, strict=True))

    def test_a_parent_segment_a_sibling_sharing_the_name_and_the_parent_are_outside(self) -> None:
        tree = self.root / "tree"
        self.assertFalse(may_lie_in(tree / ".." / "other", tree))
        self.assertFalse(may_lie_in(self.root / "tree-other" / "x", tree))
        self.assertFalse(may_lie_in(self.root, tree))
        self.assertTrue(may_lie_in(self.root / "other" / ".." / "tree" / "x", tree))

    def test_a_case_or_form_variant_lies_in_the_tree_whether_or_not_it_is_there_on_every_file_system(self) -> None:
        # Every platform and file system: no directory is asked, so a case-sensitive one, which keeps the spellings
        # apart, and a missing tree, which nothing can be asked about, give the same answer as APFS or NTFS.
        variants = (("tree", "TREE"), ("trüb", "TRÜB"), ("café", "café"))
        for made in (False, True):
            for name, variant in variants:
                with self.subTest(made=made, name=name, variant=variant):
                    tree = self.root / str(made) / name
                    if made:
                        tree.mkdir(parents=True)
                    self.assertTrue(may_lie_in(self.root / str(made) / variant / "x", tree))
                    if not made and not name.isascii():
                        # `within` keeps a non-ASCII variant of a missing tree apart, since no directory holds it.
                        self.assertFalse(within(self.root / str(made) / variant / "x", tree))

    def test_a_spelling_unicode_case_folding_takes_to_the_tree_s_lies_in_it(self) -> None:
        # Every platform: APFS folds the long s (U+017F) onto `s`, which NTFS's one-letter table keeps apart, so
        # `.claude/<long s>kills` opened the real `.claude/skills` while `may_lie_in` read it as outside. Unicode case
        # folding, applied after the one-letter table, takes it and the sharp s's expansion to the tree's spelling; a
        # name that differs by any other letter stays outside.
        long_s, sharp_s = "\N{LATIN SMALL LETTER LONG S}", "\N{LATIN SMALL LETTER SHARP S}"
        tree = self.root / ".claude" / "skills"
        self.assertTrue(may_lie_in(self.root / ".claude" / f"{long_s}kills" / "a" / "SKILL.md", tree))
        self.assertTrue(may_lie_in(self.root / ".claude" / f"{long_s}KILLS" / "a", tree))
        self.assertTrue(may_lie_in(self.root / f"stra{sharp_s}e" / "x", self.root / "STRASSE"))
        self.assertFalse(may_lie_in(self.root / ".claude" / "tkills" / "a" / "SKILL.md", tree))
        self.assertFalse(may_lie_in(self.root / ".claude" / f"{long_s}kill" / "a", tree))
        # Case folding may decompose: the long s with an acute folds to s and the acute, composed again to the s with
        # an acute, so the two lie in each other whichever is the tree.
        acute, s_acute = "\N{COMBINING ACUTE ACCENT}", "\N{LATIN SMALL LETTER S WITH ACUTE}"
        self.assertTrue(may_lie_in(self.root / f"{long_s}{acute}" / "x", self.root / s_acute))
        self.assertTrue(may_lie_in(self.root / s_acute / "x", self.root / f"{long_s}{acute}"))
        self.assertFalse(may_lie_in(self.root / f"t{acute}" / "x", self.root / s_acute))
        # The one-letter fold runs on the decomposed name before case folding, so a letter whose case folding expands
        # is folded with the marks after it in place: the alpha with psili and ypogegrammeni (U+1F80) and a circumflex
        # lie in a tree spelled with the alpha with psili, the circumflex, and an iota, which case folding alone,
        # composing the iota before the circumflex, keeps apart.
        circumflex = "\N{COMBINING CIRCUMFLEX ACCENT}"
        alpha = "\N{GREEK SMALL LETTER ALPHA WITH PSILI AND YPOGEGRAMMENI}"
        spelled = f"\N{GREEK SMALL LETTER ALPHA WITH PSILI}{circumflex}\N{GREEK SMALL LETTER IOTA}"
        self.assertTrue(may_lie_in(self.root / f"{alpha}{circumflex}" / "x", self.root / spelled))

    def test_no_directory_is_asked(self) -> None:
        tree = self.root / "tree"
        tree.mkdir()
        with (
            mock.patch.object(path_keys, "folds_case", side_effect=AssertionError("asked")),
            mock.patch.object(path_keys, "_one_entry", side_effect=AssertionError("asked")),
        ):
            self.assertTrue(may_lie_in(self.root / "TREE" / "x", tree))

    def test_a_network_share_s_names_fold_too(self) -> None:
        # Every platform: two leading separators open a share's anchor on Windows, which holds the host and the share,
        # and a system-defined one on POSIX, under which the host and the share are names no directory answers for;
        # either way every part is folded, where `within` compares the names under a POSIX one as written.
        self.assertTrue(may_lie_in("//HOST/Share/x", "//host/share"))
        self.assertTrue(may_lie_in("//HOST/Share/x/y", "//host/share/X"))

    @unittest.skipIf(sys.platform == "win32", "Windows' UNC anchor holds the host and the share, which within folds")
    def test_within_compares_the_names_under_a_posix_double_separator_anchor_as_written(self) -> None:
        # POSIX: under `//` the host and the share are names no directory answers for, so `within` keeps their case,
        # the answer that admits less, where `may_lie_in` folds them, the answer that refuses more.
        self.assertFalse(within("//HOST/Share/x", "//host/share"))
        self.assertTrue(may_lie_in("//HOST/Share/x", "//host/share"))

    @unittest.skipUnless(sys.platform == "win32", "only Windows drops a trailing dot and reads the \\\\?\\ prefix")
    def test_a_trailing_dot_and_the_extended_prefix_are_read_as_windows_opens_them(self) -> None:
        tree = self.root / "tree"
        self.assertTrue(may_lie_in(Path(f"{tree}.") / "missing", tree))
        self.assertTrue(may_lie_in(Path(f"\\\\?\\{tree}\\x"), tree))


class ExtendedPrefixTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "only Windows spells a path with an extended-length prefix")
    def test_within_compares_a_path_and_a_tree_without_the_extended_length_prefix(self) -> None:
        # Path.resolve gives a long path, or one whose last segment Windows rewrites, with the prefix and a tree
        # without it, so either spelling on either side compares as the plain path.
        for path, tree in (
            ("\\\\?\\C:\\tree\\a", "C:\\tree"),
            ("C:\\tree\\a", "\\\\?\\C:\\tree"),
            ("\\\\?\\c:\\TREE\\a", "\\\\?\\C:\\tree"),
            ("\\\\?\\UNC\\host\\share\\a", "\\\\host\\share"),
            ("\\\\.\\C:\\tree\\a", "C:\\tree"),
            ("C:\\tree\\a", "\\\\.\\c:\\tree"),
            ("\\\\.\\UNC\\host\\share\\a", "\\\\?\\UNC\\host\\share"),
        ):
            with self.subTest(path=path, tree=tree):
                self.assertTrue(within(path, tree))
                self.assertFalse(within(path, tree.replace("tree", "other").replace("share", "other")))

    @unittest.skipUnless(sys.platform == "win32", "only Windows spells a path with an extended-length prefix")
    def test_either_prefix_is_removed_before_a_drive_letter_or_a_share_and_kept_before_anything_else(self) -> None:
        volume = "\\\\?\\Volume{00000000-0000-0000-0000-000000000000}\\skills"
        cases = {
            "\\\\?\\C:\\skills\\x": "C:\\skills\\x",
            "\\\\?\\c:\\skills": "c:\\skills",
            "\\\\?\\UNC\\host\\share\\skills\\x": "\\\\host\\share\\skills\\x",
            "\\\\?\\unc\\host\\share\\skills": "\\\\host\\share\\skills",
            "C:\\skills\\x": "C:\\skills\\x",
            "\\\\host\\share\\skills": "\\\\host\\share\\skills",
            volume: volume,
            "\\\\.\\C:\\skills\\x": "C:\\skills\\x",
            "\\\\.\\UNC\\host\\share\\skills": "\\\\host\\share\\skills",
            "\\\\.\\pipe\\x": "\\\\.\\pipe\\x",
        }
        for spelled, plain in cases.items():
            with self.subTest(path=spelled):
                self.assertEqual(Path(plain), path_containment.without_extended_prefix(Path(spelled)))

    @unittest.skipIf(sys.platform == "win32", "Windows reads the prefix as part of a drive")
    def test_elsewhere_the_prefix_characters_are_an_ordinary_name(self) -> None:
        for spelled in ("\\\\?\\C:\\skills", "/home/you/\\\\?\\C:\\skills"):
            with self.subTest(path=spelled):
                self.assertEqual(Path(spelled), path_containment.without_extended_prefix(Path(spelled)))

    def test_a_text_with_no_prefix_is_given_back_as_written(self) -> None:
        for text in ("", "./a", "a//b", "a/", "/a/./b/"):
            with self.subTest(text=text):
                self.assertEqual(text, path_containment.text_without_extended_prefix(text))

    @unittest.skipUnless(sys.platform == "win32", "only Windows spells a path with an extended-length prefix")
    def test_only_the_prefix_leaves_a_text(self) -> None:
        cases = {
            "\\\\?\\C:\\a\\\\b\\": "C:\\a\\\\b\\",
            "\\\\?\\UNC\\host\\share\\a\\": "\\\\host\\share\\a\\",
        }
        for text, plain in cases.items():
            with self.subTest(text=text):
                self.assertEqual(plain, path_containment.text_without_extended_prefix(text))


class PosixWithinTests(unittest.TestCase):
    def test_a_name_in_the_folder_is_within_and_the_folder_itself_only_when_not_strict(self) -> None:
        self.assertTrue(posix_within("skills/a/b.py", "skills"))
        self.assertTrue(posix_within("skills/a/b.py", "skills/a", strict=True))
        self.assertTrue(posix_within("skills", "skills"))
        self.assertFalse(posix_within("skills", "skills", strict=True))

    def test_a_sibling_sharing_the_name_another_case_and_the_parent_are_outside(self) -> None:
        self.assertFalse(posix_within("skills-extra/a.py", "skills"))
        self.assertFalse(posix_within("Skills/a.py", "skills"))
        self.assertFalse(posix_within("skills", "skills/a"))
        self.assertFalse(posix_within("other/skills/a.py", "skills"))


class WrittenRefusalTests(unittest.TestCase):
    def test_a_plain_relative_entry_is_accepted_in_either_separator(self) -> None:
        for entry in ("a.txt", "docs/a.md", "docs\\a.md", "./docs/a.md", "docs/./a.md"):
            with self.subTest(entry=entry):
                self.assertIsNone(written_refusal(entry))

    def test_each_form_that_leaves_or_names_no_tree_path_is_refused_by_name(self) -> None:
        cases = {
            "": "the entry is empty, so it names no path inside the tree",
            "//?/C:/a.md": "the entry names a device, which is never opened",
            "\\\\.\\pipe\\x": "the entry names a device, which is never opened",
            "\\\\host\\share\\a.md": "the entry names a network share, which is never opened, so no host is contacted",
            "//host/share/a.md": "the entry names a network share, which is never opened, so no host is contacted",
            "/etc/passwd": "the entry is absolute, not a path relative to the tree",
            "\\rooted\\a.md": "the entry is absolute, not a path relative to the tree",
            "C:/a.md": "the entry names a drive, which Windows joins as a new root",
            "c:a.md": "the entry names a drive, which Windows joins as a new root",
            "docs/D:x": "the entry names a drive, which Windows joins as a new root",
            "../a.md": "the entry climbs out of its folder with a `..` segment",
            "docs/../a.md": "the entry climbs out of its folder with a `..` segment",
            "docs\\..\\a.md": "the entry climbs out of its folder with a `..` segment",
            "docs//a.md": "the entry holds an empty segment",
            "docs/": "the entry holds an empty segment",
        }
        trailing = "the entry has a segment ending in a dot or a space, which Windows drops, so it names another file"
        for entry in ("a.", "a ", "docs./a.md", "docs /a.md", "...", ".. ", ". ", ".. /Roaming", "docs\\a. "):
            cases[entry] = trailing
        for entry, reason in cases.items():
            with self.subTest(entry=entry):
                self.assertEqual(reason, written_refusal(entry))

    def test_a_dot_or_a_space_inside_a_name_and_a_lone_dot_segment_are_accepted(self) -> None:
        for entry in (".", "./a", "a/./b", ".a", "a.b", "a b", "..a", "a/.github/b"):
            with self.subTest(entry=entry):
                self.assertIsNone(written_refusal(entry))

    def test_a_reserved_device_name_in_any_segment_is_refused_on_every_platform(self) -> None:
        for entry in (
            "NUL",
            "sub/NUL",
            "CON",
            "docs\\con.txt",
            "aux .md",
            "a/Com1.tar.gz/b.md",
            "LPT¹",
            "conin$",
            "NUL:",
            "sub/NUL:",
            "CON:",
            "COM1:",
            "NUL:stream",
            "docs\\con.txt:stream",
        ):
            with self.subTest(entry=entry):
                self.assertEqual(
                    "the entry names a reserved device as a segment, which Windows opens instead of a file",
                    written_refusal(entry),
                )

    def test_a_name_that_only_starts_like_a_device_is_accepted(self) -> None:
        for entry in ("console.md", "nul-check/a.md", "com10.txt", "docs/auxiliary"):
            with self.subTest(entry=entry):
                self.assertIsNone(written_refusal(entry))

    def test_a_nul_character_is_refused_wherever_it_sits(self) -> None:
        for entry in ("a\0b", "\0", "docs/a.md\0"):
            with self.subTest(entry=entry):
                self.assertEqual("the entry holds a NUL character, which no file name holds", written_refusal(entry))

    def test_a_name_holding_a_colon_past_its_start_is_no_drive(self) -> None:
        self.assertIsNone(written_refusal("docs/ab:c.md"))
        self.assertIsNone(written_refusal("1:a.md"))
        self.assertIsNone(written_refusal("ab:c"))


class RefusalTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name).resolve()
        self.tree = base / "tree"
        (self.tree / "docs").mkdir(parents=True)
        (self.tree / "docs" / "a.md").write_text("inside\n", encoding="utf-8")
        self.outside = base / "outside"
        self.outside.mkdir()
        (self.outside / "a.md").write_text("outside\n", encoding="utf-8")

    def test_a_segment_windows_drops_the_end_of_is_refused_for_that_never_for_a_link(self) -> None:
        # Windows reads `.. /docs` as `docs` and `.../a.md` as `a.md`, a file inside the tree, so the refusal names the
        # spelling, not a link that does not exist.
        trailing = "the entry has a segment ending in a dot or a space, which Windows drops, so it names another file"
        for entry in (".. /docs", ".../a.md", "docs/a.md."):
            with self.subTest(entry=entry):
                self.assertEqual(trailing, refusal(entry, self.tree))

    def test_a_file_inside_the_tree_and_one_not_yet_written_are_accepted(self) -> None:
        self.assertIsNone(refusal("docs/a.md", self.tree))
        self.assertIsNone(refusal("docs\\a.md", self.tree))
        self.assertIsNone(refusal("docs/new/b.md", self.tree))

    def test_an_entry_below_a_file_is_accepted_since_nothing_lies_there(self) -> None:
        self.assertIsNone(refusal("docs/a.md/b.md", self.tree))

    def test_a_parent_segment_and_an_absolute_entry_are_refused_as_written_before_any_lookup(self) -> None:
        with (
            mock.patch.object(Path, "resolve", side_effect=AssertionError("resolved")),
            mock.patch.object(path_containment, "is_link_or_junction", side_effect=AssertionError("probed")),
        ):
            self.assertEqual(
                "the entry climbs out of its folder with a `..` segment", refusal("../outside/a.md", self.tree)
            )
            self.assertEqual(
                "the entry is absolute, not a path relative to the tree",
                refusal((self.outside / "a.md").as_posix().removeprefix(self.outside.drive), self.tree),
            )

    def test_a_device_name_and_a_nul_character_get_a_reason_never_an_exception(self) -> None:
        device = "the entry names a reserved device as a segment, which Windows opens instead of a file"
        cases = {
            "NUL": device,
            "sub/NUL": device,
            "CON": device,
            "a\0b": "the entry holds a NUL character, which no file name holds",
        }
        for entry, reason in cases.items():
            with self.subTest(entry=entry):
                self.assertEqual(reason, refusal(entry, self.tree))

    def test_a_link_that_leads_outside_is_refused_as_resolved(self) -> None:
        link_folder(self.outside, self.tree / "linked")
        self.assertEqual(
            "a symbolic link or junction leads the entry outside the tree", refusal("linked/a.md", self.tree)
        )

    def test_a_link_that_stays_inside_is_refused_by_the_link_probe(self) -> None:
        link_folder(self.tree / "docs", self.tree / "alias")
        self.assertEqual(
            "a symbolic link or junction lies on the entry's path, which is never followed",
            refusal("alias/a.md", self.tree),
        )

    def test_a_link_is_found_whichever_separator_the_entry_is_written_with(self) -> None:
        link_folder(self.tree / "docs", self.tree / "alias")
        for entry in ("alias/a.md", "alias\\a.md"):
            with self.subTest(entry=entry):
                self.assertEqual(
                    "a symbolic link or junction lies on the entry's path, which is never followed",
                    refusal(entry, self.tree),
                )

    def test_a_link_below_a_plain_folder_is_found(self) -> None:
        link_folder(self.tree / "docs", self.tree / "docs" / "alias")
        self.assertEqual(
            "a symbolic link or junction lies on the entry's path, which is never followed",
            refusal("docs/alias/a.md", self.tree),
        )

    def test_an_entry_that_cannot_be_resolved_is_refused_with_the_reason(self) -> None:
        denied = PermissionError(errno.EACCES, "Permission denied")
        with mock.patch.object(Path, "resolve", side_effect=denied):
            self.assertEqual("the entry cannot be resolved: Permission denied", refusal("docs/a.md", self.tree))

    @unittest.skipIf(sys.platform == "win32", "a symbolic link needs a privilege on Windows")
    def test_an_entry_that_passes_through_a_symbolic_link_loop_is_refused_as_a_link(self) -> None:
        loop = self.tree / "docs" / "loop"
        loop.symlink_to(loop)
        first, second = self.tree / "first", self.tree / "second"
        first.symlink_to(second)
        second.symlink_to(first)
        for entry in ("docs/loop", "docs/loop/a.md", "first", "first/a.md"):
            with self.subTest(entry=entry):
                self.assertEqual(
                    "a symbolic link or junction lies on the entry's path, which is never followed",
                    refusal(entry, self.tree),
                )

    def test_a_link_state_that_cannot_be_read_is_refused_with_the_reason(self) -> None:
        denied = PermissionError(errno.EACCES, "Permission denied")
        with mock.patch.object(path_containment, "is_link_or_junction", side_effect=denied):
            self.assertEqual(
                "the entry's link state cannot be read: Permission denied", refusal("docs/a.md", self.tree)
            )

    def test_the_probe_reads_each_part_from_the_tree_down(self) -> None:
        probed: list[Path] = []

        def recording(path: Path) -> bool:
            probed.append(path)
            return False

        with mock.patch.object(path_containment, "is_link_or_junction", side_effect=recording):
            self.assertIsNone(refusal("docs/a.md", self.tree))
        self.assertEqual([self.tree / "docs", self.tree / "docs" / "a.md"], probed)


class RelativeWithinTests(unittest.TestCase):
    def test_a_path_in_its_tree_is_given_relative_to_it_and_one_outside_is_none(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            tree = Path(temporary) / "tree"
            self.assertEqual(Path("a", "b.py"), path_containment.relative_within(tree / "a" / "b.py", tree))
            self.assertEqual(Path("a"), path_containment.relative_within(tree / "a" / ".." / "a", tree))
            self.assertEqual(Path(), path_containment.relative_within(tree, tree))
            self.assertIsNone(path_containment.relative_within(tree, tree, strict=True))
            for outside in (Path(temporary), Path(temporary) / "tree2" / "a", tree / ".." / "other"):
                with self.subTest(outside=outside):
                    self.assertIsNone(path_containment.relative_within(outside, tree))

    @unittest.skipUnless(sys.platform == "win32", "only Windows spells a path with an extended-length prefix")
    def test_a_prefix_on_one_side_alone_still_gives_the_relative_path(self) -> None:
        # Path.resolve gives a path too long for MAX_PATH with the prefix and a short tree without it.
        for path, tree in (
            ("\\\\?\\C:\\tree\\tools\\calc.py", "C:\\tree"),
            ("C:\\tree\\tools\\calc.py", "\\\\?\\C:\\tree"),
            ("\\\\.\\c:\\TREE\\tools\\calc.py", "C:\\tree"),
        ):
            with self.subTest(path=path, tree=tree):
                self.assertEqual(Path("tools", "calc.py"), path_containment.relative_within(path, tree))

    @unittest.skipUnless(sys.platform == "win32", "only Windows names a drive, whose root NTFS folds")
    def test_a_case_only_difference_is_judged_as_within_judges_it_and_keeps_the_path_s_spelling(self) -> None:
        self.assertEqual(Path("Tools", "X.py"), path_containment.relative_within("C:\\TREE\\Tools\\X.py", "c:\\tree"))

    def test_which_parts_lie_below_the_tree_comes_from_the_compared_form_never_a_relative_to(self) -> None:
        # A case rule other than the one within compared by can never make the answer raise or disagree. within is
        # stubbed, since Python 3.11's is_relative_to calls relative_to itself.
        with (
            mock.patch.object(path_containment, "within", return_value=True),
            mock.patch.object(Path, "relative_to", side_effect=AssertionError("relative_to is never called")),
        ):
            self.assertEqual(Path("a", "b.py"), path_containment.relative_within("tree/a/b.py", "tree"))
