"""Regression tests for the folder a script keeps the user's own state in, in the runtime or temporary directory."""

from __future__ import annotations

import contextlib
import inspect
import io
import os
import stat
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import private_folder
from flat_text import flat_text
from private_folder import UnsafeFolderError, ancestry_refusal, base, ensure, location, parent_refusal, refusal
from test_link_probe import link_folder
from test_permission_denial import can_deny_access, makes_file_links

# Leaves out a test whose permission refuses root nothing on Linux and macOS, where no mode stops root.
DENIABLE = unittest.skipUnless(can_deny_access(), "a mode refuses root nothing on Linux and macOS")
# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = unittest.skipUnless(makes_file_links(), "Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "DENIABLE leaves out, for root on Linux and macOS, a test whose permission refuses root nothing "
    "there, so that its outcome never depends on who runs it, as test_permission_denial.can_deny_access reads the "
    "user; and LINKABLE a test that makes a symbolic link where test_permission_denial.makes_file_links finds that "
    "Windows withholds the privilege it needs",
}

# The modes and the id the rules are held to, written out rather than read from the module's constants.
OWNER_ONLY = 0o700
DIRECTORY = stat.S_IFDIR
OTHER_USER = 4242
# The variable naming the user's runtime directory, as the XDG Base Directory specification names it.
RUNTIME = "XDG_RUNTIME_DIR"


# The tempfile calls a converted caller makes its folder or file with, each recorded by the folder it was given.
RECORDED_MAKERS = ("mkdtemp", "mkstemp", "TemporaryDirectory")


@contextlib.contextmanager
def recording_temporary_folders() -> Iterator[list[tuple[str, str | None]]]:
    """Record the prefix and the `dir` of each tempfile.mkdtemp, mkstemp, and TemporaryDirectory call until the block
    ends, as each was given by keyword or by position, while each still makes its folder or file. The suites of other
    skills import it to hold that a caller passes the folder `private_folder.temporary_directory` judged: one recorded
    with the default `dir` None lies wherever TMPDIR points, unjudged."""
    calls: list[tuple[str, str | None]] = []

    def recorder(real: Callable[..., Any]) -> Callable[..., Any]:
        signature = inspect.signature(real)

        def call(*arguments: Any, **keywords: Any) -> Any:
            bound = signature.bind(*arguments, **keywords)
            given = bound.arguments.get("dir")
            calls.append((bound.arguments.get("prefix") or "", None if given is None else os.fspath(given)))
            return real(*arguments, **keywords)

        return call

    with contextlib.ExitStack() as stack:
        for name in RECORDED_MAKERS:
            stack.enter_context(mock.patch.object(tempfile, name, recorder(getattr(tempfile, name))))
        yield calls


def judged_folder_calls(calls: list[tuple[str, str | None]], prefix: str) -> list[bool]:
    """For each recorded call whose prefix starts with `prefix`, whether its `dir` is the folder
    `private_folder.temporary_directory` hands back."""
    judged = os.fspath(private_folder.temporary_directory())
    return [folder == judged for given, folder in calls if given.startswith(prefix)]


def metadata(mode: int, owner: int) -> os.stat_result:
    """A folder's own `lstat` result, as far as the check reads it."""
    return cast(os.stat_result, SimpleNamespace(st_mode=mode, st_uid=owner, st_file_attributes=0))


class LocationTests(unittest.TestCase):
    def test_the_folder_carries_the_user_s_id_where_the_platform_has_one(self) -> None:
        base = Path("base")
        with mock.patch.object(private_folder, "user_id", return_value=1000):
            self.assertEqual(base / "state-1000", location("state", base))
        with mock.patch.object(private_folder, "user_id", return_value=None):
            self.assertEqual(base / "state", location("state", base))

    @unittest.skipUnless(sys.platform == "win32", "only Windows has no user ids")
    def test_on_windows_there_is_no_user_id_and_the_folder_carries_none(self) -> None:
        self.assertIsNone(private_folder.user_id())
        with mock.patch.dict(os.environ, {RUNTIME: ""}):
            self.assertEqual(Path(tempfile.gettempdir()) / "state", location("state"))

    def test_the_folder_lies_in_the_temporary_directory_where_no_runtime_directory_is_set(self) -> None:
        with mock.patch.dict(os.environ, {RUNTIME: ""}):
            self.assertEqual(Path(tempfile.gettempdir()), base())
            self.assertEqual(Path(tempfile.gettempdir()), location("state").parent)
        with mock.patch.dict(os.environ):
            os.environ.pop(RUNTIME, None)
            self.assertEqual(Path(tempfile.gettempdir()), base())

    def test_where_the_platform_has_no_user_ids_a_runtime_directory_is_never_followed(self) -> None:
        # Windows has none, and ensure judges only a folder's kind there, so a runtime directory another account can
        # write, such as one under C:\ProgramData, would let it make the state folder first.
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        with (
            mock.patch.object(private_folder, "user_id", return_value=None),
            mock.patch.dict(os.environ, {RUNTIME: str(Path(temporary.name).absolute())}),
        ):
            self.assertIsNone(private_folder.runtime_directory())
            self.assertEqual(Path(tempfile.gettempdir()), base())
            self.assertEqual(Path(tempfile.gettempdir()) / "state", location("state"))


@unittest.skipIf(sys.platform == "win32", "Windows has no user ids, so its runtime directory is never read")
class RuntimeDirectoryTests(unittest.TestCase):
    """A runtime directory is followed only as the XDG Base Directory specification requires one to be: a directory,
    no link, the user owns with mode 0700, in a parent no other account can rename it out of; anything else leaves the
    state folder in the temporary directory."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.runtime = self.root / "runtime"
        self.runtime.mkdir(mode=OWNER_ONLY)

    def base_for(self, value: Path | str) -> Path:
        with mock.patch.dict(os.environ, {RUNTIME: str(value)}):
            return base()

    def assert_not_followed(self, value: Path | str) -> None:
        self.assertEqual(Path(tempfile.gettempdir()), self.base_for(value))

    def test_a_directory_the_user_owns_with_mode_0700_is_followed(self) -> None:
        self.assertEqual(self.runtime, self.base_for(self.runtime))
        with mock.patch.dict(os.environ, {RUNTIME: str(self.runtime)}):
            self.assertEqual(self.runtime, location("state").parent)
            self.assertTrue(location("state").name.startswith("state"))

    def test_a_link_to_a_directory_of_the_user_s_own_is_not_followed(self) -> None:
        link = self.root / "link"
        link.symlink_to(self.runtime, target_is_directory=True)
        self.assert_not_followed(link)

    def test_a_directory_another_user_owns_is_not_followed(self) -> None:
        # The parent is this user's, which the parent check would judge another's under the id the test pretends.
        with (
            mock.patch.object(private_folder, "user_id", return_value=OTHER_USER),
            mock.patch.object(private_folder, "parent_refusal", return_value=None),
        ):
            self.assert_not_followed(self.runtime)

    @DENIABLE
    def test_a_directory_of_any_mode_but_0700_is_not_followed(self) -> None:
        for mode in (0o755, 0o750, 0o711, 0o500, 0o770, 0o707, 0o777, 0o1700):
            with self.subTest(mode=oct(mode)):
                self.runtime.chmod(mode)
                self.assert_not_followed(self.runtime)
        self.runtime.chmod(OWNER_ONLY)
        self.assertEqual(self.runtime, self.base_for(self.runtime))

    def test_a_directory_in_a_parent_others_can_write_is_followed_only_when_the_parent_is_sticky(self) -> None:
        parent = self.root / "open"
        parent.mkdir()
        runtime = parent / "runtime"
        runtime.mkdir(mode=OWNER_ONLY)
        parent.chmod(0o777)
        self.assert_not_followed(runtime)
        parent.chmod(0o1777)
        self.assertEqual(runtime, self.base_for(runtime))

    def test_a_file_or_nothing_in_its_place_is_not_followed(self) -> None:
        file = self.root / "file"
        file.write_text("x", encoding="utf-8")
        file.chmod(OWNER_ONLY)
        self.assert_not_followed(file)
        self.assert_not_followed(self.root / "missing")

    def test_a_relative_one_is_never_resolved_against_the_working_directory(self) -> None:
        # The relative path leads to the followed directory from here, so following it would show.
        self.assert_not_followed(os.path.relpath(self.runtime))
        self.assert_not_followed(str(Path("run", "user")))

    def test_a_directory_below_a_shared_folder_further_up_than_its_parent_is_not_followed(self) -> None:
        # Whoever can rename the shared folder's entry can put a tree of their own, runtime directory and all, in its
        # place, so a parent of the user's own proves nothing alone.
        shared = self.root / "shared"
        shared.mkdir()
        user = shared / "u"
        user.mkdir()
        user.chmod(0o755)
        runtime = user / "rt"
        runtime.mkdir(mode=OWNER_ONLY)
        shared.chmod(0o777)
        self.assert_not_followed(runtime)
        shared.chmod(0o1777)
        self.assertEqual(runtime, self.base_for(runtime))

    def test_a_trailing_parent_reference_is_resolved_before_the_parent_is_judged(self) -> None:
        # `rt/inner/..` names rt, whose parent is the shared folder, not `rt/inner`, which is the user's own.
        shared = self.root / "shared"
        shared.mkdir()
        runtime = shared / "rt"
        runtime.mkdir(mode=OWNER_ONLY)
        (runtime / "inner").mkdir(mode=OWNER_ONLY)
        shared.chmod(0o777)
        self.assert_not_followed(f"{runtime}/inner/..")
        shared.chmod(0o1777)
        self.assertEqual(runtime, self.base_for(f"{runtime}/inner/.."), "the resolved folder is the one followed")

    def test_a_directory_named_through_a_linked_ancestor_is_followed_by_its_resolved_path(self) -> None:
        # The link lies in a folder of the user's own, so no other account can change where it leads, and every later
        # use names the resolved directory, so none goes through the link again.
        via = self.root / "via"
        via.symlink_to(self.root, target_is_directory=True)
        self.assertEqual(self.runtime, self.base_for(via / "runtime"))


class RefusalTests(unittest.TestCase):
    """The rule, judged from a folder's metadata, so an owner no test can make is judged as a real one would be."""

    folder = Path("seals")

    def test_a_directory_the_user_owns_that_only_they_can_write_is_accepted(self) -> None:
        for mode in (OWNER_ONLY, 0o755, 0o500):
            with self.subTest(mode=oct(mode)):
                self.assertIsNone(refusal(self.folder, metadata(DIRECTORY | mode, 1000), 1000))

    def test_a_directory_another_user_owns_is_refused_naming_both_ids(self) -> None:
        self.assertEqual(
            f"{self.folder} is owned by user id {OTHER_USER}, not by this user (id 1000)",
            refusal(self.folder, metadata(DIRECTORY | OWNER_ONLY, OTHER_USER), 1000),
        )

    def test_a_directory_its_group_or_anyone_can_write_is_refused_naming_its_mode(self) -> None:
        for mode in (0o720, 0o702, 0o777, 0o1777):
            with self.subTest(mode=oct(mode)):
                self.assertEqual(
                    f"{self.folder} can be written by users other than its owner (mode {mode:o})",
                    refusal(self.folder, metadata(DIRECTORY | mode, 1000), 1000),
                )

    def test_a_link_or_a_file_is_refused_even_where_the_platform_has_no_user_ids(self) -> None:
        for user in (1000, None):
            with self.subTest(user=user):
                self.assertEqual(
                    f"{self.folder} is a link or junction, not a folder of this user's own",
                    refusal(self.folder, metadata(stat.S_IFLNK | 0o777, 1000), user),
                )
                self.assertEqual(
                    f"{self.folder} is not a directory",
                    refusal(self.folder, metadata(stat.S_IFREG | 0o600, 1000), user),
                )

    def test_with_no_user_ids_a_directory_s_owner_and_mode_are_not_judged(self) -> None:
        self.assertIsNone(refusal(self.folder, metadata(DIRECTORY | 0o777, OTHER_USER), None))


class ParentRefusalTests(unittest.TestCase):
    """A parent another account could remove or rename the folder out of, judged from its metadata."""

    parent = Path("tmp")

    def test_a_parent_root_or_the_user_owns_that_others_cannot_write_or_that_is_sticky_is_accepted(self) -> None:
        for owner, mode in ((0, 0o1777), (0, 0o755), (1000, 0o700), (1000, 0o1777), (0, 0o1770)):
            with self.subTest(owner=owner, mode=oct(mode)):
                self.assertIsNone(parent_refusal(self.parent, metadata(DIRECTORY | mode, owner), 1000))

    def test_a_parent_others_can_write_that_is_not_sticky_is_refused_naming_its_mode(self) -> None:
        for mode in (0o777, 0o770, 0o702):
            with self.subTest(mode=oct(mode)):
                self.assertEqual(
                    f"its parent {self.parent} can be written by users other than its owner and is not sticky "
                    f"(mode {mode:o})",
                    parent_refusal(self.parent, metadata(DIRECTORY | mode, 0), 1000),
                )

    def test_a_parent_another_user_owns_is_refused_even_when_only_they_can_write_it(self) -> None:
        self.assertEqual(
            f"its parent {self.parent} is owned by user id {OTHER_USER}, not by root or this user (id 1000)",
            parent_refusal(self.parent, metadata(DIRECTORY | 0o1755, OTHER_USER), 1000),
        )

    def test_with_no_user_ids_a_parent_is_not_judged(self) -> None:
        self.assertIsNone(parent_refusal(self.parent, metadata(DIRECTORY | 0o777, OTHER_USER), None))

    def test_a_folder_further_up_is_named_as_an_ancestor(self) -> None:
        self.assertEqual(
            f"its ancestor {self.parent} can be written by users other than its owner and is not sticky (mode 777)",
            parent_refusal(self.parent, metadata(DIRECTORY | 0o777, 0), 1000, "ancestor"),
        )


@unittest.skipIf(sys.platform == "win32", "Windows has no user ids, so no ancestry is judged there")
class AncestryRefusalTests(unittest.TestCase):
    """Every folder from a resolved parent up to the root, of which a link is one that was put there since."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        user = private_folder.user_id()
        assert user is not None, "the class runs only where the platform has user ids"
        self.user = user

    def test_a_resolved_parent_below_folders_no_other_account_can_rename_is_accepted(self) -> None:
        self.assertIsNone(ancestry_refusal(self.root, self.user))

    def test_a_link_as_the_parent_or_further_up_is_refused(self) -> None:
        inner = self.root / "inner"
        inner.mkdir()
        via = self.root / "via"
        via.symlink_to(self.root, target_is_directory=True)
        self.assertEqual(f"its parent {via} is a link or junction", ancestry_refusal(via, self.user))
        self.assertEqual(f"its ancestor {via} is a link or junction", ancestry_refusal(via / "inner", self.user))


class TemporaryDirectoryTests(unittest.TestCase):
    """The temporary directory a run's folder is made in, judged before anything is made in it."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def use(self, folder: Path) -> None:
        """Make `folder` the temporary directory tempfile names, as a TMPDIR set by hand would, until the test ends."""
        patcher = mock.patch.object(tempfile, "tempdir", str(folder))
        patcher.start()
        self.addCleanup(patcher.stop)

    @unittest.skipIf(sys.platform == "win32", "Windows has no user ids, so the directory is returned as given there")
    def test_the_default_temporary_directory_is_accepted_resolved(self) -> None:
        # Linux's /tmp, which root owns and is sticky, and macOS's per-user folder, reached through the /var link.
        self.assertEqual(Path(os.path.realpath(tempfile.gettempdir())), private_folder.temporary_directory())

    @unittest.skipIf(sys.platform == "win32", "Windows mode bits say nothing about who may write a folder")
    def test_one_below_a_shared_folder_that_is_not_sticky_is_refused_naming_it_before_anything_is_made(self) -> None:
        # Whoever can rename the shared folder's entry can put a tree of their own, run folder and all, in its place.
        shared = self.root / "shared"
        shared.mkdir()
        own = shared / "u" / "tmp"
        own.mkdir(parents=True)
        shared.chmod(0o777)
        self.addCleanup(shared.chmod, 0o755)
        self.use(own)
        with self.assertRaises(private_folder.UnsafeTemporaryDirectoryError) as raised:
            tempfile.mkdtemp(prefix="run-", dir=private_folder.temporary_directory())
        self.assertEqual(
            f"a folder made in the temporary directory {own} could be replaced by another account: its ancestor "
            f"{shared} can be written by users other than its owner and is not sticky (mode 777); set TMPDIR to a "
            "folder of this user's own below folders no other account can write",
            str(raised.exception),
        )
        self.assertIsInstance(raised.exception, OSError, "every caller reports it as the temporary directory failing")
        self.assertIsInstance(raised.exception, UnsafeFolderError)
        self.assertEqual([], list(own.iterdir()), "nothing was made where another account could swap it")
        shared.chmod(0o1777)
        self.assertEqual(own, private_folder.temporary_directory())

    def test_one_a_line_cannot_print_as_it_is_is_refused_on_every_platform_before_anything_is_made(self) -> None:
        # A caller prints the folder it makes there, and an agent passes the printed path back to a later step.
        # A folder above it, such as a profile folder named with a zero-width non-joiner, is judged as its own name is.
        for name in ("zero\u200dwidth joiner", "hangul\u3164filler", "pro\u200cject/tmp"):
            with self.subTest(name=name.encode("unicode_escape").decode("ascii")):
                broken = self.root / name
                broken.mkdir(parents=True)
                self.use(broken)
                # With a user id, the folder's ancestry is passed as safe, so only the path itself is judged.
                for user in (4242, None):
                    with (
                        mock.patch.object(private_folder, "user_id", return_value=user),
                        mock.patch.object(private_folder, "ancestry_refusal", return_value=None),
                        self.assertRaises(private_folder.UnsafeTemporaryDirectoryError) as raised,
                    ):
                        tempfile.mkdtemp(prefix="run-", dir=private_folder.temporary_directory())
                    self.assertEqual(
                        f"the temporary directory {str(broken)!r} holds a character a line shows only as a space or "
                        "an escape, or ends in whitespace a line drops, so the path it printed would name another "
                        "folder",
                        str(raised.exception),
                    )
                self.assertEqual([], list(broken.iterdir()))

    @unittest.skipIf(sys.platform == "win32", "Windows has no user ids, so no parent folder is judged there")
    def test_one_named_through_a_link_is_judged_and_returned_by_its_resolved_path(self) -> None:
        # The link's own folder could be another account's to change, so the resolved path is the one used.
        own = self.root / "own"
        own.mkdir()
        via = self.root / "via"
        via.symlink_to(own, target_is_directory=True)
        self.use(via)
        self.assertEqual(own, private_folder.temporary_directory())
        own.chmod(0o777)
        self.addCleanup(own.chmod, 0o700)
        with self.assertRaises(private_folder.UnsafeTemporaryDirectoryError) as raised:
            private_folder.temporary_directory()
        self.assertIn(f"its parent {own} can be written by users other than its owner", str(raised.exception))

    def test_where_the_platform_has_no_user_ids_it_is_returned_as_given_and_not_judged(self) -> None:
        shared = self.root / "shared"
        shared.mkdir()
        shared.chmod(0o777)
        self.addCleanup(shared.chmod, 0o755)
        given = self.root / "shared" / ".." / "shared"
        self.use(given)
        with mock.patch.object(private_folder, "user_id", return_value=None):
            self.assertEqual(given, private_folder.temporary_directory())

    def test_a_path_that_is_not_a_folder_is_refused_and_a_missing_one_raised_with_or_without_user_ids(self) -> None:
        file = self.root / "file"
        file.write_bytes(b"")
        missing = self.root / "missing"
        for user in (None, private_folder.user_id()):
            with self.subTest(user=user), mock.patch.object(private_folder, "user_id", return_value=user):
                shown = file if user is None else Path(os.path.realpath(file))
                with self.assertRaises(private_folder.UnsafeTemporaryDirectoryError) as raised:
                    private_folder.temporary_directory(str(file))
                self.assertEqual(f"the temporary directory {shown} is not a folder", str(raised.exception))
                with self.assertRaises(FileNotFoundError):
                    private_folder.temporary_directory(str(missing))


@unittest.skipIf(sys.platform == "win32", "Windows has no user ids, so no folder above it is judged")
class TemporaryDirectoryCommandTests(unittest.TestCase):
    """`private_folder.py temporary-directory <folder>`, which a Bash script such as update.sh runs before mktemp."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def run_command(self, *arguments: str) -> tuple[int, str]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = private_folder.main(["temporary-directory", *arguments])
        return code, output.getvalue()

    def test_a_folder_of_the_user_s_own_is_printed_resolved(self) -> None:
        own = self.root / "own"
        own.mkdir()
        (self.root / "via").symlink_to(own, target_is_directory=True)
        self.assertEqual((0, f"TEMPORARY_DIRECTORY {own}\n"), self.run_command(str(self.root / "via")))

    def test_a_folder_below_a_shared_folder_that_is_not_sticky_is_refused_naming_it(self) -> None:
        shared = self.root / "shared"
        own = shared / "u" / "tmp"
        own.mkdir(parents=True)
        shared.chmod(0o777)
        self.addCleanup(shared.chmod, 0o755)
        self.assertEqual(
            (
                1,
                f"FAILED a folder made in the temporary directory {own} could be replaced by another account: its "
                f"ancestor {shared} can be written by users other than its owner and is not sticky (mode 777); set "
                "TMPDIR to a folder of this user's own below folders no other account can write\n",
            ),
            self.run_command(str(own)),
        )

    def test_a_folder_that_does_not_exist_or_cannot_be_examined_is_refused_as_given(self) -> None:
        # Another account that can write the folder's parent could make it first, so a missing one is never accepted.
        given = f"{self.root}//absent"
        self.assertEqual(
            (1, f"FAILED the temporary directory {given} cannot be examined: No such file or directory\n"),
            self.run_command(given),
        )
        own = self.root / "own"
        own.mkdir()
        with mock.patch.object(os, "lstat", side_effect=PermissionError(13, "Permission denied")):
            self.assertEqual(
                (1, f"FAILED the temporary directory {own} cannot be examined: Permission denied\n"),
                self.run_command(str(own)),
            )

    def test_a_file_in_place_of_the_folder_is_refused_naming_it(self) -> None:
        file = self.root / "hosts"
        file.write_bytes(b"")
        self.assertEqual((1, f"FAILED the temporary directory {file} is not a folder\n"), self.run_command(str(file)))

    def test_a_folder_one_line_cannot_hold_as_it_is_is_refused(self) -> None:
        for name in (
            "line\nbreak",
            "zero\u200dwidth joiner",
            "zero\u200cwidth non-joiner",
            "right\u202eto left",
            "grapheme\u034fjoiner",
            "hangul\u3164filler",
            "variation\ufe00selector",
            "trailing space ",
            "trailing tab\t",
        ):
            with self.subTest(name=name.encode("unicode_escape").decode("ascii")):
                broken = self.root / name
                broken.mkdir()
                code, printed = self.run_command(str(broken))
                self.assertEqual(1, code)
                self.assertEqual(
                    f"FAILED the temporary directory {flat_text(repr(str(broken)))} holds a character a line shows "
                    "only as a space or an escape, or ends in whitespace a line drops, so the path it printed would "
                    "name another folder\n",
                    printed,
                )

    def test_with_no_folder_the_temporary_directory_is_judged(self) -> None:
        with mock.patch.object(tempfile, "tempdir", str(self.root)):
            self.assertEqual((0, f"TEMPORARY_DIRECTORY {self.root}\n"), self.run_command())


class RecordingTests(unittest.TestCase):
    def test_a_call_given_the_judged_folder_is_told_from_one_given_none_by_keyword_or_position(self) -> None:
        with recording_temporary_folders() as calls:
            made = tempfile.mkdtemp(prefix="judged-", dir=private_folder.temporary_directory())
            descriptor, name = tempfile.mkstemp(None, "unjudged-")
            os.close(descriptor)
            with tempfile.TemporaryDirectory(None, "positional-", str(private_folder.temporary_directory())):
                pass
        self.addCleanup(os.rmdir, made)
        self.addCleanup(os.remove, name)
        self.assertEqual([True], judged_folder_calls(calls, "judged-"))
        self.assertEqual([False], judged_folder_calls(calls, "unjudged-"))
        # TemporaryDirectory makes its folder through mkdtemp, which is recorded too.
        self.assertEqual([True, True], judged_folder_calls(calls, "positional-"))
        self.assertEqual([], judged_folder_calls(calls, "absent-"))


class EnsureTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        # Resolved, as ensure hands back a folder whose parent is resolved, and macOS's temporary directory is a link.
        self.root = Path(temporary.name).resolve()

    def test_a_missing_folder_is_made_owner_only_and_returned(self) -> None:
        folder = self.root / "state"
        self.assertEqual(folder, ensure(folder))
        self.assertTrue(folder.is_dir())
        if private_folder.user_id() is not None:
            self.assertEqual(OWNER_ONLY, stat.S_IMODE(folder.stat().st_mode))
        self.assertEqual(folder, ensure(folder), "a folder already there that passes is used as it is")

    @unittest.skipIf(sys.platform == "win32", "Windows mode bits say nothing about who may write a folder")
    def test_a_folder_others_can_write_is_refused_and_left_as_it_is(self) -> None:
        folder = self.root / "state"
        folder.mkdir()
        folder.chmod(0o777)
        with self.assertRaises(UnsafeFolderError) as raised:
            ensure(folder)
        self.assertEqual(f"{folder} can be written by users other than its owner (mode 777)", str(raised.exception))
        self.assertEqual(0o777, stat.S_IMODE(folder.stat().st_mode))

    @unittest.skipIf(sys.platform == "win32", "Windows has no user ids; WindowsTests cover what holds there")
    def test_a_folder_another_user_owns_is_refused(self) -> None:
        folder = self.root / "state"
        folder.mkdir()
        # The parent is this user's, which the parent check would judge another's under the id the test pretends.
        with (
            mock.patch.object(private_folder, "user_id", return_value=OTHER_USER),
            mock.patch.object(private_folder, "parent_refusal", return_value=None),
            self.assertRaises(UnsafeFolderError) as raised,
        ):
            ensure(folder)
        self.assertTrue(str(raised.exception).startswith(f"{folder} is owned by user id "), raised.exception)

    @unittest.skipIf(sys.platform == "win32", "Windows has no user ids; WindowsTests cover what holds there")
    def test_a_folder_in_a_parent_another_user_owns_is_refused_before_anything_is_made(self) -> None:
        folder = self.root / "state"
        with (
            mock.patch.object(private_folder, "user_id", return_value=OTHER_USER),
            self.assertRaises(UnsafeFolderError) as raised,
        ):
            ensure(folder)
        self.assertTrue(
            str(raised.exception).startswith(f"{folder}: its parent {self.root} is owned by user id "),
            raised.exception,
        )
        self.assertFalse(folder.exists())

    @unittest.skipIf(sys.platform == "win32", "Windows mode bits say nothing about who may write a folder")
    def test_a_folder_in_a_parent_others_can_write_is_refused_unless_the_parent_is_sticky(self) -> None:
        parent = self.root / "open"
        parent.mkdir()
        parent.chmod(0o777)
        folder = parent / "state"
        with self.assertRaises(UnsafeFolderError) as raised:
            ensure(folder)
        self.assertEqual(
            f"{folder}: its parent {parent} can be written by users other than its owner and is not sticky (mode 777)",
            str(raised.exception),
        )
        self.assertFalse(folder.exists(), "nothing was made where another account could rename it away")
        parent.chmod(0o1777)
        self.assertEqual(folder, ensure(folder))

    @unittest.skipIf(sys.platform == "win32", "Windows mode bits say nothing about who may write a folder")
    def test_a_folder_below_a_shared_folder_further_up_than_its_parent_is_refused(self) -> None:
        # Whoever can rename the shared folder's entry can put a tree of their own in its place between the check and
        # a write, so a parent of the user's own proves nothing alone.
        shared = self.root / "shared"
        shared.mkdir()
        user = shared / "u"
        user.mkdir()
        user.chmod(0o755)
        shared.chmod(0o777)
        folder = user / "state"
        with self.assertRaises(UnsafeFolderError) as raised:
            ensure(folder)
        self.assertEqual(
            f"{folder}: its ancestor {shared} can be written by users other than its owner and is not sticky "
            "(mode 777)",
            str(raised.exception),
        )
        self.assertFalse(folder.exists(), "nothing was made where another account could rename it away")
        shared.chmod(0o1777)
        self.assertEqual(folder, ensure(folder))

    @unittest.skipIf(sys.platform == "win32", "Windows mode bits say nothing about who may write a folder")
    def test_a_parent_reference_is_resolved_before_the_parent_is_judged_and_the_resolved_folder_returned(self) -> None:
        # `u/inner/../state` lies in u, whose parent is the shared folder, though `u/inner` is the user's own.
        shared = self.root / "shared"
        shared.mkdir()
        user = shared / "u"
        user.mkdir(mode=OWNER_ONLY)
        (user / "inner").mkdir(mode=OWNER_ONLY)
        shared.chmod(0o777)
        named = user / "inner" / ".." / "state"
        with self.assertRaises(UnsafeFolderError) as raised:
            ensure(named)
        self.assertEqual(
            f"{named}: its ancestor {shared} can be written by users other than its owner and is not sticky (mode 777)",
            str(raised.exception),
        )
        shared.chmod(0o1777)
        self.assertEqual(user / "state", ensure(named))
        self.assertTrue((user / "state").is_dir())

    @unittest.skipIf(sys.platform == "win32", "Windows has no user ids; WindowsTests cover what holds there")
    def test_a_name_ending_in_a_parent_reference_or_at_the_root_is_refused(self) -> None:
        (self.root / "inner").mkdir()
        for named in (self.root / "inner" / "..", Path(self.root.anchor)):
            with self.subTest(named=str(named)), self.assertRaises(UnsafeFolderError) as raised:
                ensure(named)
            self.assertEqual(f"{named} does not end in the name of a folder", str(raised.exception))

    @LINKABLE
    def test_a_link_to_a_folder_of_the_user_s_own_is_refused_and_nothing_is_made_through_it(self) -> None:
        target = self.root / "target"
        target.mkdir(mode=OWNER_ONLY)
        folder = self.root / "state"
        folder.symlink_to(target, target_is_directory=True)
        dangling = self.root / "dangling"
        dangling.symlink_to(self.root / "nowhere", target_is_directory=True)
        for link in (folder, dangling):
            with self.subTest(link=link.name), self.assertRaises(UnsafeFolderError) as raised:
                ensure(link)
            self.assertEqual(f"{link} is a link or junction, not a folder of this user's own", str(raised.exception))
        self.assertFalse((self.root / "nowhere").exists(), "no folder was made where the dangling link points")

    def test_a_file_in_the_folder_s_place_is_refused(self) -> None:
        folder = self.root / "state"
        folder.write_text("x", encoding="utf-8")
        with self.assertRaises(UnsafeFolderError) as raised:
            ensure(folder)
        self.assertEqual(f"{folder} is not a directory", str(raised.exception))

    def test_a_missing_parent_is_raised_rather_than_made(self) -> None:
        with self.assertRaises(FileNotFoundError):
            ensure(self.root / "missing" / "state")


class WindowsTests(unittest.TestCase):
    """What holds where the platform has no user ids, as on Windows, whose temporary directory lies under the user's
    profile, which other accounts cannot write: only the folder's kind is judged, so a link or junction and a file are
    refused, and a folder's mode bits and its parent's, which say nothing there, are not."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        patcher = mock.patch.object(private_folder, "user_id", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_folder_is_made_and_used_whatever_its_parent_s_mode_bits_say(self) -> None:
        folder = self.root / "state"
        self.assertEqual(folder, ensure(folder))
        self.assertTrue(folder.is_dir())
        self.assertEqual(folder, ensure(folder))

    def test_a_folder_is_returned_by_the_name_it_was_given(self) -> None:
        (self.root / "inner").mkdir()
        named = self.root / "inner" / ".." / "state"
        self.assertEqual(named, ensure(named))
        self.assertTrue((self.root / "state").is_dir())

    def test_a_link_or_junction_in_the_folder_s_place_is_refused_and_nothing_is_made_through_it(self) -> None:
        target = self.root / "target"
        target.mkdir()
        folder = self.root / "state"
        link_folder(target, folder)
        with self.assertRaises(UnsafeFolderError) as raised:
            ensure(folder)
        self.assertEqual(f"{folder} is a link or junction, not a folder of this user's own", str(raised.exception))
        self.assertEqual([], list(target.iterdir()))

    def test_a_file_in_the_folder_s_place_is_refused(self) -> None:
        folder = self.root / "state"
        folder.write_text("x", encoding="utf-8")
        with self.assertRaises(UnsafeFolderError) as raised:
            ensure(folder)
        self.assertEqual(f"{folder} is not a directory", str(raised.exception))
