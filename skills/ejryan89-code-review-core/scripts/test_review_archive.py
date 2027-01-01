"""The review archive: version allocation under a lock, and archive paths."""

from __future__ import annotations

import contextlib
import errno
import io
import json
import ntpath
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import file_lock
import review_archive
from file_presence import NotADirectory, NotAFile
from review_archive import (
    ArchiveError,
    archive_head,
    commit_record,
    every_version,
    latest_record,
    list_versions,
    pull_directory,
    pull_records,
    record_files,
    record_paths,
    refuse_unrecordable,
)
from review_config import ConfigurationError
from review_io import PersistenceError, ResourceLock
from review_records import ReviewRecord, build_record, validate_adapter_result, write_record_pair
from test_atomic_file import hidden_at_look, link_folder
from test_permission_denial import makes_file_links
from test_review_io import assert_locks_folder_judged, deployed_skill
from test_review_records import valid_adapter_result, valid_request
from tree_removal import remove_tree

# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = unittest.skipUnless(makes_file_links(), "Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "LINKABLE leaves out a test that makes a symbolic link where "
    "test_permission_denial.makes_file_links finds that Windows withholds the privilege it needs",
}

# The predicates Python 3.14 and later answer False for a path whose stat fails with any OSError, on Path and in
# os.path.
SWALLOWING_PREDICATES = ("exists", "is_file", "is_dir")
SWALLOWING_OS_PATH_PREDICATES = ("exists", "lexists", "isfile", "isdir")

# Archives the record on stdin and ends its process, with no handler run, once the Markdown report is written and
# before the JSON record is, as a tool's timeout or a stopped machine does.
KILLED_BETWEEN_THE_WRITES = """
import json, os, sys
from pathlib import Path
root, version, *folders = sys.argv[1:]
sys.path[:0] = folders
import review_records
from review_archive import commit_record
review_records.atomic_write_json = lambda *_, **__: os._exit(9)
record = json.load(sys.stdin)
commit_record(Path(root), "example/one", 12, record, expected_latest_version=int(version) - 1 or None)
"""
# Asks whether a pull request's next review could be recorded and ends its process, with no handler run, as it is about
# to remove the probe file it made at the place its count names.
KILLED_AT_A_PROBE = """
import os, sys
from pathlib import Path
root, mirror, kept, *folders = sys.argv[1:]
sys.path[:0] = folders
from review_archive import refuse_unrecordable
left = [int(kept)]
unlink = Path.unlink
def removal(path, *args, **kwargs):
    if path.name.endswith(".tmp"):
        left[0] -= 1
        if left[0] == 0:
            os._exit(9)
    unlink(path, *args, **kwargs)
Path.unlink = removal
refuse_unrecordable(Path(root), "example/one", 12, 1, mirror=Path(mirror))
"""
# The title of the review it archives, which the report it leaves shows.
INTERRUPTED = "The interrupted review"


class Refusals:
    """Whether a call on `path` is refused: a call naming it, the first `times` of them when `times` is given."""

    def __init__(self, path: Path, times: int | None) -> None:
        self.path = path
        self.left = times

    def __call__(self, candidate: object = ".") -> bool:
        if not isinstance(candidate, str | os.PathLike) or Path(candidate) != self.path or self.left == 0:
            return False
        if self.left is not None:
            self.left -= 1
        return True


def refusing(original: Callable[..., Any], refuses: Refusals) -> Callable[..., Any]:
    """`original`, raising the permission error a refused stat or listing raises for a path `refuses` refuses."""

    def call(candidate: Any = ".", *args: Any, **kwargs: Any) -> Any:
        if refuses(candidate):
            raise PermissionError(errno.EACCES, "Permission denied", str(candidate))
        return original(candidate, *args, **kwargs)

    return call


def answering_false(original: Callable[..., Any], refuses: Refusals) -> Callable[..., bool]:
    """`original`, answering False for a path `refuses` refuses, as a predicate that swallows the stat's error does."""

    def predicate(candidate: Any, *args: Any, **kwargs: Any) -> bool:
        return False if refuses(candidate) else bool(original(candidate, *args, **kwargs))

    return predicate


@contextlib.contextmanager
def unstatable(path: Path, *, times: int | None = None) -> Iterator[None]:
    """`path` as one whose stat is refused looks to Python 3.14 and later: Path.stat, os.stat, and os.lstat raise a
    permission error naming it, and Path's exists, is_file, and is_dir and os.path's exists, lexists, isfile, and isdir
    answer False. With `times`, only that many of these calls are refused and the rest read the path as it is, as for
    a file another process holds for a moment. Every other path is read as it is."""
    refuses = Refusals(path, times)
    with contextlib.ExitStack() as stack:
        stack.enter_context(mock.patch.object(Path, "stat", refusing(Path.stat, refuses)))
        for name in ("stat", "lstat"):
            stack.enter_context(mock.patch.object(os, name, refusing(getattr(os, name), refuses)))
        for name in SWALLOWING_PREDICATES:
            stack.enter_context(mock.patch.object(Path, name, answering_false(getattr(Path, name), refuses)))
        for name in SWALLOWING_OS_PATH_PREDICATES:
            stack.enter_context(mock.patch.object(os.path, name, answering_false(getattr(os.path, name), refuses)))
        yield


@contextlib.contextmanager
def unlistable(folder: Path) -> Iterator[None]:
    """`folder` as one whose listing is refused: os.scandir and os.listdir raise a permission error naming it, which
    Path.iterdir and os.walk raise too, while Path.glob and Path.rglob match nothing in it, as they do on every
    supported Python. Its stat, and every other folder, are read as they are."""
    refuses = Refusals(folder, None)
    with contextlib.ExitStack() as stack:
        for name in ("scandir", "listdir"):
            stack.enter_context(mock.patch.object(os, name, refusing(getattr(os, name), refuses)))
        yield


class ArchiveTests(unittest.TestCase):
    def _record(self, repository: str, number: int, version: int) -> ReviewRecord:
        request = valid_request(repository, number)
        result = validate_adapter_result(
            valid_adapter_result(repository, number),
            expected_repository=repository,
            expected_number=number,
            expected_head_sha="b" * 40,
        )
        return build_record(
            request, result, version=version, policy={"request_changes_for": ["MUST_FIX"], "should_fix_threshold": 3}
        )

    def test_owner_prevents_same_short_name_collision(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = pull_directory(root, "owner-a/shared", 1)
            second = pull_directory(root, "owner-b/shared", 1)
            self.assertNotEqual(first, second)

    def test_a_repository_whose_folder_windows_would_share_or_open_as_a_device_is_refused_before_anything_is_written(
        self,
    ) -> None:
        # Windows trims a folder name's trailing dots, so `a.` and `a..` would name `a`'s folder, and opens a reserved
        # device name as a device: each is refused on every platform, where `a`, `.a`, and `a.b` keep folders of
        # their own. A trailing space never reaches a folder, since the identity rule refuses a space.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            kept = ["owner/a", "owner/.a", "owner/a.b", "owner/a..b", "owner/console", "owner/.con", "a_b/a"]
            self.assertEqual(
                [root.joinpath(*identity.split("/"), "pulls", "1") for identity in kept],
                [pull_directory(root, identity, 1) for identity in kept],
            )
            for identity, reason in (
                ("owner/a.", "trims the trailing dots of 'a.'"),
                ("owner/a..", "trims the trailing dots of 'a..'"),
                ("owner/con", "opens as a device 'con'"),
                ("owner/NUL.js", "opens as a device 'nul.js'"),
                ("owner/com1", "opens as a device 'com1'"),
                ("con/a", "opens as a device 'con'"),
            ):
                with self.subTest(identity=identity):
                    with self.assertRaises(ConfigurationError) as refused:
                        pull_directory(root, identity, 1)
                    # It names the folder an earlier release may have kept the repository's records in.
                    folder = root.joinpath(*identity.lower().split("/"))
                    self.assertRegex(str(refused.exception), f"^Repository {re.escape(identity.lower())} .*{reason}")
                    self.assertTrue(str(refused.exception).endswith(f"; {folder} is neither read nor written"))
                    with self.assertRaisesRegex(ConfigurationError, reason):
                        commit_record(
                            root, identity, 1, self._record("example/one", 1, 1), expected_latest_version=None
                        )
            # A trailing space, and an owner no login spells, such as one ending in a dot, never reach a folder.
            for identity in ("owner/a ", "owner./a", "a.b/a"):
                with self.subTest(identity=identity), self.assertRaisesRegex(ConfigurationError, "^Invalid repository"):
                    pull_directory(root, identity, 1)
            self.assertEqual([], list(root.iterdir()), "nothing is written for a refused repository")

    def test_every_spelling_of_one_repository_takes_one_lock(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            taken: list[Path] = []
            original = ResourceLock

            def recording(path: Path, **options: Any) -> Any:
                taken.append(path)
                return original(path, **options)

            with mock.patch.object(review_archive, "ResourceLock", recording):
                commit_record(root, "Example/One", 3, self._record("example/one", 3, 1), expected_latest_version=None)
                commit_record(root, "example/one", 3, self._record("example/one", 3, 2), expected_latest_version=1)
            self.assertEqual([root / ".locks" / "example__one#3.lock"] * 2, taken)

    def test_an_archive_lock_the_file_system_refuses_names_the_review_archive(self) -> None:
        # Pinned against a literal: the step names the archive, the folder this lock guards, to keep on a local disk.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with (
                mock.patch.object(file_lock, "_lock", side_effect=OSError(errno.ENOTSUP, "No locks available")),
                self.assertRaises(PersistenceError) as raised,
            ):
                commit_record(root, "example/one", 3, self._record("example/one", 3, 1), expected_latest_version=None)
            self.assertEqual(
                f"Cannot lock {root / '.locks' / 'example__one#3.lock.held'}: No locks available; a review lock needs "
                "a folder on a file system that supports file locks, which some network and synced folders do not; "
                "keep the review archive on a local disk",
                str(raised.exception),
            )
            self.assertIsNone(latest_record(root, "example/one", 3))

    def test_versions_are_allocated_under_lock(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            commit_record(root, "example/one", 12, self._record("example/one", 12, 1), expected_latest_version=None)
            with self.assertRaisesRegex(ArchiveError, "changed concurrently"):
                commit_record(root, "example/one", 12, self._record("example/one", 12, 2), expected_latest_version=None)
            commit_record(root, "example/one", 12, self._record("example/one", 12, 2), expected_latest_version=1)
            latest = latest_record(root, "example/one", 12)
            if latest is None:
                self.fail("the second version is archived")
            self.assertEqual(2, latest["review"]["version"])

    def test_versions_list_every_number_in_order(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            names = ["review.json", *(f"review-v{n}.json" for n in range(2, 12)), "review-v100.json"]
            # Not record names: version 1 is review.json, and versions carry no leading zeros.
            names += ["review-v1.json", "review-v0.json", "review-v01.json", "review-v010.json", "review-vx.json"]
            for name in names:
                (directory / name).write_text("{}", encoding="utf-8")
            self.assertEqual([*range(1, 12), 100], list_versions(directory))

    @LINKABLE
    def test_a_record_that_is_a_link_to_nothing_is_no_version_and_is_refused_as_missing(self) -> None:
        # Nothing can be read through the link, so the version it names is missing, as with no file at all, and the
        # history above it is refused naming it, never read with a version that has no record.
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / "review.json").symlink_to(directory / "nowhere.json")
            (directory / "review-v2.json").write_text("{}", encoding="utf-8")
            self.assertEqual([2], list_versions(directory))
            with self.assertRaises(ArchiveError) as caught:
                every_version(directory)
            self.assertIn("but no review.json", str(caught.exception))

    def test_a_record_missing_below_the_latest_is_refused_naming_it_never_read_as_a_shorter_history(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for version in (1, 2, 3):
                commit_record(
                    root,
                    "example/one",
                    12,
                    self._record("example/one", 12, version),
                    expected_latest_version=version - 1 or None,
                )
            directory = pull_directory(root, "example/one", 12)
            for name in ("review.json", "review-v2.json"):
                original = (directory / name).read_bytes()
                (directory / name).unlink()
                for reader, read in (("pull_records", pull_records), ("archive_head", archive_head)):
                    with self.subTest(name=name, reader=reader), self.assertRaises(ArchiveError) as caught:
                        read(root, "example/one", 12)
                    self.assertIn(name, str(caught.exception))
                (directory / name).write_bytes(original)
            self.assertEqual(3, len(pull_records(root, "example/one", 12)))

    def test_a_re_review_past_a_missing_record_is_refused_never_rendered_from_a_shorter_history(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for version in (1, 2, 3):
                commit_record(
                    root,
                    "example/one",
                    12,
                    self._record("example/one", 12, version),
                    expected_latest_version=version - 1 or None,
                )
            directory = pull_directory(root, "example/one", 12)
            (directory / "review.json").unlink()
            request = {**valid_request("example/one", 12), "mode": "re-review"}
            policy = {"request_changes_for": ["MUST_FIX"], "should_fix_threshold": 3}
            result = validate_adapter_result(
                valid_adapter_result("example/one", 12),
                expected_repository="example/one",
                expected_number=12,
                expected_head_sha="b" * 40,
            )
            re_review = build_record(request, result, version=4, policy=policy)
            with self.assertRaises(ArchiveError) as caught:
                commit_record(root, "example/one", 12, re_review, expected_latest_version=3)
            self.assertEqual(
                f"{directory} holds review version 3 but no review.json: a review record is missing",
                str(caught.exception),
            )
            self.assertEqual(
                ["review-v2.json", "review-v2.md", "review-v3.json", "review-v3.md", "review.md"],
                sorted(path.name for path in directory.iterdir()),
            )

    def test_record_files_are_every_pair_of_a_repository_beside_its_version_chains(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.assertEqual([], record_files(root, "example/one"), "a repository with no reviews has none")
            pulls = pull_directory(root, "Example/One", 7).parent
            for name in ("7/review.json", "7/review-v2.json", "7/review-imported.json", "12/review.json"):
                (pulls / name).parent.mkdir(parents=True, exist_ok=True)
                (pulls / name).write_text("{}", encoding="utf-8")
            (pulls / "7" / "review.md").write_text("", encoding="utf-8")
            (pulls / "7" / "notes.json").write_text("{}", encoding="utf-8")
            other = pull_directory(root, "example/other", 7)
            other.mkdir(parents=True)
            (other / "review.json").write_text("{}", encoding="utf-8")
            self.assertEqual(
                [
                    pulls / "12/review.json",
                    pulls / "7/review-imported.json",
                    pulls / "7/review-v2.json",
                    pulls / "7/review.json",
                ],
                record_files(root, "EXAMPLE/one"),
            )
            self.assertEqual([1, 2], list_versions(pulls / "7"), "the chain leaves the imported pair out")

    def test_a_record_name_matches_as_the_pipeline_writes_it_on_every_platform(self) -> None:
        # The pipeline writes review*.json itself, so a name in another case is no record on any platform. Windows'
        # path case is os.path.normcase there, which a name match must not follow; ntpath's stands for it here.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            folder = pull_directory(root, "example/one", 7)
            folder.mkdir(parents=True)
            for name in ("review.json", "Review-Imported.JSON"):
                (folder / name).write_text("{}", encoding="utf-8")
            for normcase in (os.path.normcase, ntpath.normcase):
                with self.subTest(normcase=normcase.__module__), mock.patch.object(os.path, "normcase", normcase):
                    self.assertEqual([folder / "review.json"], record_files(root, "example/one"))

    def test_a_stray_file_in_the_pulls_folder_is_passed_over_not_refused(self) -> None:
        # Only a pull request's folder holds records, so a file beside them is not one and not a reason to fail.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            folder = pull_directory(root, "example/one", 7)
            folder.mkdir(parents=True)
            (folder / "review.json").write_text("{}", encoding="utf-8")
            (folder.parent / "notes.txt").write_text("", encoding="utf-8")
            self.assertEqual([folder / "review.json"], record_files(root, "example/one"))

    def test_eleventh_review_follows_the_tenth(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            paths = [
                commit_record(
                    root,
                    "example/one",
                    12,
                    self._record("example/one", 12, version),
                    expected_latest_version=version - 1 if version > 1 else None,
                )[0]
                for version in range(1, 12)
            ]
            self.assertEqual("review-v11.json", paths[-1].name)
            latest = latest_record(root, "example/one", 12)
            if latest is None:
                self.fail("eleven versions are archived")
            self.assertEqual(11, latest["review"]["version"])

    def test_a_pulls_folder_it_cannot_stat_or_a_file_in_its_place_is_refused_not_read_as_no_reviews(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            folder = pull_directory(root, "example/one", 7)
            folder.mkdir(parents=True)
            (folder / "review.json").write_text("{}", encoding="utf-8")
            readers: dict[str, tuple[Path, Callable[[], object]]] = {
                "record_files": (folder.parent, lambda: record_files(root, "example/one")),
                "list_versions": (folder, lambda: list_versions(folder)),
            }
            for name, (path, read) in readers.items():
                with (
                    self.subTest(name, unstatable=True),
                    unstatable(path),
                    self.assertRaises(PermissionError) as raised,
                ):
                    read()
                self.assertEqual(str(path), raised.exception.filename)
            other = Path(temporary) / "other"
            pulls = pull_directory(other, "example/one", 7).parent
            pulls.parent.mkdir(parents=True)
            pulls.write_text("", encoding="utf-8")
            stand_ins: tuple[tuple[str, Callable[[], object]], ...] = (
                ("record_files", lambda: record_files(other, "example/one")),
                ("list_versions", lambda: list_versions(pulls)),
            )
            for name, read in stand_ins:
                with self.subTest(name, file_in_place=True), self.assertRaises(NotADirectory) as refused:
                    read()
                self.assertEqual(str(pulls), refused.exception.filename)

    def test_a_file_in_the_place_of_a_folder_above_the_reviews_is_refused_not_read_as_no_reviews(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "archive"
            folder = pull_directory(root, "example/one", 7)
            readers: tuple[tuple[str, Callable[[], object]], ...] = (
                ("record_files", lambda: record_files(root, "example/one")),
                ("list_versions", lambda: list_versions(folder)),
                ("latest_record", lambda: latest_record(root, "example/one", 7)),
            )
            for place in (root, root / "example", root / "example" / "one"):
                place.parent.mkdir(parents=True, exist_ok=True)
                place.write_text("", encoding="utf-8")
                for name, read in readers:
                    with self.subTest(name, place=place.name), self.assertRaises(NotADirectory) as refused:
                        read()
                    self.assertEqual(str(place), refused.exception.filename)
                place.unlink()

    def test_a_folder_it_cannot_list_is_refused_not_read_as_no_reviews(self) -> None:
        # A glob matches nothing in a folder it cannot list, so the archive lists each folder with iterdir.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            folder = pull_directory(root, "example/one", 7)
            folder.mkdir(parents=True)
            (folder / "review.json").write_text("{}", encoding="utf-8")
            readers: dict[str, tuple[Path, Callable[[], object]]] = {
                "record_files, the pulls folder": (folder.parent, lambda: record_files(root, "example/one")),
                "record_files, a pull request's folder": (folder, lambda: record_files(root, "example/one")),
                "list_versions": (folder, lambda: list_versions(folder)),
            }
            for name, (path, read) in readers.items():
                with self.subTest(name), unlistable(path), self.assertRaises(PermissionError) as raised:
                    read()
                self.assertEqual(str(path), raised.exception.filename)

    def test_a_destination_it_cannot_stat_is_refused_and_nothing_is_written(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            folder = pull_directory(root, "example/one", 12)
            folder.mkdir(parents=True)
            markdown = folder / "review.md"
            record = self._record("example/one", 12, 1)
            with unstatable(markdown), self.assertRaises(PermissionError) as raised:
                commit_record(root, "example/one", 12, record, expected_latest_version=None)
            self.assertEqual(str(markdown), raised.exception.filename)
            self.assertEqual([], sorted(path.name for path in folder.iterdir()), "no half of the pair is written")

    def _killed_between_the_writes(self, root: Path, version: int) -> tuple[Path, Path]:
        """The JSON and Markdown paths of a version whose archiving process ended after it wrote the Markdown alone."""
        record = self._record("example/one", 12, version)
        record["pull_request"]["title"] = INTERRUPTED
        folders = [str(Path(__file__).resolve().parent), str(Path(file_lock.__file__).resolve().parent)]
        ended = subprocess.run(
            [sys.executable, "-B", "-c", KILLED_BETWEEN_THE_WRITES, str(root), str(version), *folders],
            input=json.dumps(record),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        self.assertEqual((9, ""), (ended.returncode, ended.stderr))
        json_path, markdown_path = record_paths(pull_directory(root, "example/one", 12), version)
        self.assertFalse(json_path.exists(), "the process ended before the record")
        self.assertIn(INTERRUPTED, markdown_path.read_text(encoding="utf-8"))
        return json_path, markdown_path

    def test_a_review_killed_between_its_report_and_its_record_leaves_the_next_one_recorded(self) -> None:
        for version in (1, 2):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                earlier = [
                    commit_record(
                        root, "example/one", 12, self._record("example/one", 12, 1), expected_latest_version=None
                    )
                    for _ in range(version - 1)
                ]
                kept = {path: path.read_bytes() for paths in earlier for path in paths[:2]}
                pair = self._killed_between_the_writes(root, version)
                with contextlib.redirect_stderr(io.StringIO()):  # the lock says it reclaims the ended process's
                    committed = commit_record(
                        root,
                        "example/one",
                        12,
                        self._record("example/one", 12, version),
                        expected_latest_version=version - 1 or None,
                    )
                self.assertEqual(pair, committed[:2])
                self.assertEqual(version, len(pull_records(root, "example/one", 12)), "each pair validates")
                self.assertNotIn(INTERRUPTED, pair[1].read_text(encoding="utf-8"))
                self.assertEqual(kept, {path: path.read_bytes() for path in kept}, "no other version is touched")

    def test_a_leftover_report_is_replaced_only_under_the_archive_lock(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            markdown = record_paths(pull_directory(root, "example/one", 12), 1)[1]
            markdown.parent.mkdir(parents=True)
            markdown.write_text("leftover", encoding="utf-8")
            held: list[bool] = []
            original = write_record_pair

            def writing(*args: Any, **kwargs: Any) -> ReviewRecord:
                self.assertEqual("leftover", markdown.read_text(encoding="utf-8"), "nothing removes it earlier")
                held.append((root / ".locks" / "example__one#12.lock").is_dir())
                return original(*args, **kwargs)

            with mock.patch.object(review_archive, "write_record_pair", writing):
                commit_record(root, "example/one", 12, self._record("example/one", 12, 1), expected_latest_version=None)
            self.assertEqual([True], held)

    def test_a_report_whose_record_is_there_is_never_replaced_whatever_the_record_holds(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            json_path, markdown_path, _ = commit_record(
                root, "example/one", 12, self._record("example/one", 12, 1), expected_latest_version=None
            )
            report = markdown_path.read_bytes()
            for name, content in (("as archived", json_path.read_bytes()), ("empty", b""), ("torn", b'{"review": ')):
                with self.subTest(name):
                    json_path.write_bytes(content)
                    with self.assertRaisesRegex(ArchiveError, "changed concurrently: expected None, found 1"):
                        commit_record(
                            root, "example/one", 12, self._record("example/one", 12, 1), expected_latest_version=None
                        )
                    self.assertEqual((content, report), (json_path.read_bytes(), markdown_path.read_bytes()))
            with self.subTest("a record it cannot stat"), unstatable(json_path), self.assertRaises(PermissionError):
                commit_record(root, "example/one", 12, self._record("example/one", 12, 1), expected_latest_version=None)
            json_path.unlink()
            json_path.mkdir()
            with self.subTest("a folder in the record's place"), self.assertRaises(NotAFile):
                commit_record(root, "example/one", 12, self._record("example/one", 12, 1), expected_latest_version=None)
            self.assertEqual(report, markdown_path.read_bytes())

    @LINKABLE
    def test_a_report_whose_record_is_a_link_to_nothing_is_kept_and_the_refusal_names_the_link(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            json_path, markdown_path = record_paths(pull_directory(root, "example/one", 12), 1)
            json_path.parent.mkdir(parents=True)
            json_path.symlink_to(root / "nowhere.json")
            markdown_path.write_text("kept", encoding="utf-8")
            with self.assertRaises(PersistenceError) as refused:
                commit_record(root, "example/one", 12, self._record("example/one", 12, 1), expected_latest_version=None)
            self.assertEqual(f"Review destination already exists: {json_path}", str(refused.exception))
            self.assertEqual("kept", markdown_path.read_text(encoding="utf-8"))

    @LINKABLE
    def test_a_link_in_the_report_s_place_is_no_unfinished_write_and_is_refused(self) -> None:
        # The archive writes a regular file, so a link is one somebody else made, whatever it leads to.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            kept = root / "kept.md"
            kept.write_text("kept", encoding="utf-8")
            markdown_path = record_paths(pull_directory(root, "example/one", 12), 1)[1]
            markdown_path.parent.mkdir(parents=True)
            for target in (kept, root / "nowhere.md"):
                with self.subTest(target=target.name):
                    markdown_path.symlink_to(target)
                    with self.assertRaises(PersistenceError) as refused:
                        commit_record(
                            root, "example/one", 12, self._record("example/one", 12, 1), expected_latest_version=None
                        )
                    self.assertEqual(f"Review destination already exists: {markdown_path}", str(refused.exception))
                    self.assertTrue(markdown_path.is_symlink())
                    markdown_path.unlink()
            self.assertEqual("kept", kept.read_text(encoding="utf-8"))

    def test_a_folder_in_the_report_s_place_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            markdown_path = record_paths(pull_directory(root, "example/one", 12), 1)[1]
            markdown_path.mkdir(parents=True)
            with self.assertRaises(NotAFile) as refused:
                commit_record(root, "example/one", 12, self._record("example/one", 12, 1), expected_latest_version=None)
            self.assertEqual(str(markdown_path), refused.exception.filename)
            self.assertEqual([markdown_path], list(markdown_path.parent.iterdir()))


class UnrecordableTests(unittest.TestCase):
    """refuse_unrecordable: what would keep a pull request's next review from being recorded, asked before it is
    reviewed."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve()
        self.root, self.mirror = self.home / "archive", self.home / "mirror"

    def record(self, version: int) -> ReviewRecord:
        policy = {"request_changes_for": ["MUST_FIX"], "should_fix_threshold": 3}
        return build_record(valid_request(), valid_adapter_result(), version=version, policy=policy)

    def commit(self, root: Path, *versions: int) -> None:
        for version in versions:
            commit_record(root, "example/one", 12, self.record(version), expected_latest_version=version - 1 or None)

    def ask(self, latest: int | None, *, mirror: bool = False) -> None:
        refuse_unrecordable(self.root, "example/one", 12, latest, mirror=self.mirror if mirror else None)

    def refusal(self, latest: int | None, *, mirror: bool = False) -> str:
        """The refusal, once it is found to have changed nothing."""
        before = self.entries()
        with self.assertRaises(ArchiveError) as raised:
            self.ask(latest, mirror=mirror)
        self.assertEqual(before, self.entries())
        return str(raised.exception)

    def entries(self) -> dict[str, bytes | None]:
        return {
            path.relative_to(self.home).as_posix(): path.read_bytes() if path.is_file() else None
            for path in self.home.rglob("*")
        }

    def test_an_archive_that_can_hold_the_next_review_passes_and_nothing_is_left(self) -> None:
        self.ask(None, mirror=True)
        self.assertEqual({}, self.entries())
        for root in (self.root, self.mirror):
            self.commit(root, 1)
        before = self.entries()
        self.ask(1, mirror=True)
        self.assertEqual(before, self.entries())

    def test_a_file_where_the_archive_the_mirror_or_a_lock_folder_belongs_is_refused_naming_the_place(self) -> None:
        for name, root in (("review archive", self.root), ("local mirror", self.mirror)):
            for blocked in (root / "example", root / ".locks"):
                with self.subTest(name=name, blocked=blocked.name):
                    root.mkdir()
                    blocked.write_bytes(b"not a folder")
                    if blocked.name == ".locks":
                        message = self.refusal(None, mirror=True)
                        self.assertTrue(
                            message.startswith(f"The {name} {root} cannot take the next review of "), message
                        )
                        self.assertIn("example/one#12", message)
                    else:  # the versions there are not even readable
                        with self.assertRaises((ArchiveError, OSError)):
                            self.ask(None, mirror=True)
                    blocked.unlink()
                    root.rmdir()

    def test_what_stands_in_the_way_is_to_be_moved_and_what_refuses_a_write_to_be_made_writable(self) -> None:
        # Pinned against literals: no permission lets a review replace a folder, a link, or a file in a folder's place.
        move = "; move what stands in the way, or name another in the configuration"
        grant = "; make it writable, or name another in the configuration"
        kept, nothing = self.home / "kept.md", self.home / "nothing"
        for name, root in (("review archive", self.root), ("local mirror", self.mirror)):
            json_path, report = record_paths(pull_directory(root, "example/one", 12), 1)
            lock = root / ".locks" / "example__one#12.lock.held"
            cases: dict[str, tuple[Path, Callable[[Path], object], str]] = {
                "a folder as the report": (report, Path.mkdir, move),
                "a folder as the lock's file": (lock, Path.mkdir, move),
                "a file as the lock's folder": (lock.parent, Path.touch, move),
                "a read-only report": (report, lambda path: path.touch(stat.S_IRUSR), grant),
            }
            if root == self.root:  # one in the mirror is refused as its versions are read
                cases["a folder as the record"] = (json_path, Path.mkdir, move)
            if makes_file_links():
                cases["a link as the report"] = (report, lambda path: path.symlink_to(kept), move)
                cases["a link to nothing as the record"] = (json_path, lambda path: path.symlink_to(nothing), move)
                cases["a link to nothing as the lock's folder"] = (
                    lock.parent,
                    lambda path: path.symlink_to(nothing),
                    move,
                )
            for case, (place, stand, step) in cases.items():
                with self.subTest(name, case=case):
                    place.parent.mkdir(parents=True, exist_ok=True)
                    stand(place)
                    message = self.refusal(None, mirror=True)
                    self.assertTrue(
                        message.startswith(f"The {name} {root} cannot take the next review of example/one#12: "),
                        message,
                    )
                    self.assertTrue(message.endswith(step), message)
                    # An OSError quotes its path, which doubles each backslash; the place may be a folder on that path.
                    self.assertTrue(str(place) in message or repr(str(place))[:-1] in message, message)
                remove_tree(root)  # the read-only report too, which Windows keeps from shutil.rmtree

    def test_a_report_hidden_at_a_look_is_read_as_not_there(self) -> None:
        # Another run may replace a report left with no record while this one looks, which Windows may hide.
        report = record_paths(pull_directory(self.root, "example/one", 12), 1)[1]
        report.parent.mkdir(parents=True)
        report.write_text("left with no record", encoding="utf-8")
        looked = 0
        for hidden in range(1, 6):
            with self.subTest(hidden=hidden), hidden_at_look(report, hidden) as looks:
                self.ask(None)
            looked += len(looks) >= hidden
        self.assertGreater(looked, 0, "no look at the report was ever hidden")

    def test_a_linked_locks_folder_of_the_archive_or_the_mirror_is_judged_by_the_check_and_the_write(self) -> None:
        for name, root in (("review archive", self.root), ("local mirror", self.mirror)):
            root.mkdir()

            def ask(name: str = name, root: Path = root) -> str:
                try:
                    self.ask(None, mirror=True)
                except ArchiveError as error:
                    self.assertTrue(str(error).startswith(f"The {name} {root} cannot take the next review of "), error)
                    self.assertTrue(str(error).endswith(" outside every skills directory"), error)
                    return str(error)
                # The check takes no lock, so take the one it judged.
                with review_archive._archive_lock(root, "example/one", 12):
                    return ""

            def commit(root: Path = root) -> str:
                try:
                    commit_record(root, "example/one", 12, self.record(1), expected_latest_version=None)
                except PersistenceError as error:
                    return str(error)
                return ""

            for step, change in (("check", ask), ("write", commit)):
                with self.subTest(name, step=step):
                    assert_locks_folder_judged(self, root, change)
            shutil.rmtree(root)  # the check judges no lock once the archive holds the version it would write

    def test_a_folder_of_the_archive_or_the_mirror_that_leads_into_a_skill_is_refused_and_one_elsewhere_used(
        self,
    ) -> None:
        for name, root in (("review archive", self.root), ("local mirror", self.mirror)):
            root.mkdir()
            json_path = record_paths(pull_directory(root, "example/one", 12), 1)[0]
            for linked in (root / "example", root / "example" / "one", json_path.parent):
                linked.parent.mkdir(parents=True, exist_ok=True)
                with self.subTest(name, linked=linked.name):
                    with deployed_skill() as (deployed, skill):
                        link_folder(skill, linked)
                        reason = (
                            f"{json_path} is inside the skills directory {deployed}, where a file left makes the "
                            "deployer see that skill as modified; remove the link that leads there, or keep the review "
                            "archive outside every skills directory"
                        )
                        self.assertEqual(
                            f"The {name} {root} cannot take the next review of example/one#12: {reason}",
                            self.refusal(None, mirror=True),
                        )
                        with self.assertRaises(PersistenceError) as raised:
                            self.commit(root, 1)
                        self.assertEqual(reason, str(raised.exception))
                        linked.unlink()
                    elsewhere = self.home / "synced"
                    elsewhere.mkdir()
                    link_folder(elsewhere, linked)
                    self.ask(None, mirror=True)
                    self.commit(root, 1)
                    self.assertTrue((elsewhere / json_path.relative_to(linked)).is_file())
                    linked.unlink()
                    shutil.rmtree(elsewhere)
            shutil.rmtree(root)

    def test_a_report_an_interrupted_review_left_with_no_record_is_no_refusal(self) -> None:
        self.commit(self.root, 1)
        report = record_paths(pull_directory(self.root, "example/one", 12), 2)[1]
        report.write_text("left with no record", encoding="utf-8")
        self.ask(1)
        self.assertEqual("left with no record", report.read_text(encoding="utf-8"))
        report.unlink()
        report.mkdir()
        self.assertIn(f"not a file: {str(report)!r}", self.refusal(1))

    def test_a_review_recorded_since_the_archive_was_read_is_no_refusal(self) -> None:
        # finalize's own check of the version is what judges it, with the reason that names both versions.
        self.commit(self.root, 1, 2)
        self.ask(1)
        self.commit(self.mirror, 1, 2)
        self.ask(1, mirror=True)

    def test_a_review_recorded_while_the_mirror_is_read_is_no_refusal(self) -> None:
        for root in (self.root, self.mirror):
            self.commit(root, 1)
        real = every_version
        read: list[Path] = []

        def finishing(directory: Path) -> list[int]:
            read.append(directory)
            if len(read) == 1:  # the mirror's versions, which another run's review now joins, then the archive's
                for root in (self.mirror, self.root):
                    self.commit(root, 2)
            return real(directory)

        with mock.patch.object(review_archive, "every_version", finishing):
            self.ask(1, mirror=True)
        self.assertEqual(pull_directory(self.mirror, "example/one", 12), read[0])

    def test_a_mirror_an_interruption_left_ahead_is_refused_naming_both_versions_and_the_way_out(self) -> None:
        self.commit(self.mirror, 1)
        self.assertEqual(
            f"The local mirror {self.mirror} holds version 1 of example/one#12 and the review archive "
            f"{self.root} holds no review: finalize the run that wrote the mirror's, or reconcile the two, then "
            "prepare it again",
            self.refusal(None, mirror=True),
        )
        self.commit(self.root, 1)
        self.commit(self.mirror, 2)
        self.assertIn("holds version 2 of example/one#12 and the review archive", self.refusal(1, mirror=True))

    def test_a_mirror_no_interruption_leaves_is_refused_with_the_one_way_out(self) -> None:
        self.commit(self.root, 1)
        self.assertEqual(
            f"The local mirror {self.mirror} holds no review of example/one#12 and the review archive "
            f"{self.root} holds version 1: reconcile the two, then prepare it again",
            self.refusal(1, mirror=True),
        )

    def test_a_probe_a_killed_process_left_is_no_record_no_report_and_no_lock(self) -> None:
        for root in (self.root, self.mirror):
            self.commit(root, 1)
        folders = [str(Path(__file__).resolve().parent), str(Path(file_lock.__file__).resolve().parent)]
        left = []
        for probe in range(1, 5):
            killed = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-c",
                    KILLED_AT_A_PROBE,
                    str(self.root),
                    str(self.mirror),
                    str(probe),
                    *folders,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
                timeout=60,
            )
            self.assertEqual((9, ""), (killed.returncode, killed.stderr))
            left = [name for name in self.entries() if name.endswith(".tmp")]
            self.assertEqual(probe, len(left), left)
        pulls = "example/one/pulls/12"
        self.assertEqual(
            sorted(f"{root}/{folder}" for root in ("archive", "mirror") for folder in (".locks", pulls)),
            sorted(Path(name).parent.as_posix() for name in left),
        )
        for root in (self.root, self.mirror):
            directory = pull_directory(root, "example/one", 12)
            self.assertEqual([1], list_versions(directory))
            self.assertEqual([directory / "review.json"], record_files(root, "example/one"))
        self.ask(1, mirror=True)
        for root in (self.root, self.mirror):
            self.commit(root, 2)
            self.assertEqual([1, 2], every_version(pull_directory(root, "example/one", 12)))
