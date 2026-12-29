from __future__ import annotations

import errno
import io
import itertools
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterator, Sequence
from contextlib import (
    AbstractContextManager,
    ExitStack,
    chdir,
    contextmanager,
    nullcontext,
    redirect_stderr,
    redirect_stdout,
    suppress,
)
from functools import partial
from pathlib import Path
from typing import Any, override
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import atomic_file
import file_presence
import folder_walk
import memory_audit
import path_keys
import private_folder
import registry_policy
import skill_roots
import tree_reader
from executable_locator import RelativeEnvironmentPath
from file_presence import NotAFile
from flat_text import flat_text
from git_client import MISSING_GIT, GitClient, GitError, GitResult
from path_containment import without_extended_prefix
from prose_paths import PATH_CHARACTER
from test_atomic_file import BACK_OFF, hidden_for_a_moment, without_waits
from test_path_keys import comparing_paths_as_windows
from test_pattern_shapes import assert_known_shapes, assert_matched_alike, short_texts
from test_permission_denial import makes_file_links
from tree_reader import TreeReader

# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = unittest.skipUnless(makes_file_links(), "Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "LINKABLE leaves out a test that makes a symbolic link where "
    "test_permission_denial.makes_file_links finds that Windows withholds the privilege it needs",
}


def temporary_store_folds_case() -> bool:
    """Whether the file system holding the temporary directory, where every fixture store lives, compares names
    without regard to case, as NTFS does and a Linux file system does not."""
    with tempfile.TemporaryDirectory() as directory:
        (Path(directory) / "Probe.md").write_bytes(b"")
        return (Path(directory) / "probe.md").exists()


# The tests that need a store where MEMORY.md and memory.md are one file run where the store is one, and their
# counterparts where it is not.
FOLDS_CASE = temporary_store_folds_case()

# Characters a reader splits a line at: the two a shell does, and the three str.splitlines also does.
# How a path a later command takes is refused when a line cannot print it as it is.
UNPRINTABLE = "holds a character a line shows only as a space or an escape, or ends in whitespace a line drops"
LINE_BREAKS = ("\n", "\r", "\u2028", "\u2029", "\x85")

# The characters str.splitlines breaks a line at and text_lines, as YAML 1.2 and CommonMark, does not.
TEXT_SEPARATORS = ("\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029")


def file_name_breaks() -> tuple[str, ...]:
    """The line breaks the temporary directory's file system takes in a file name: Windows refuses CR and LF."""
    accepted = []
    with tempfile.TemporaryDirectory() as directory:
        for character in LINE_BREAKS:
            try:
                (Path(directory) / f"probe{character}.md").write_bytes(b"")
            except OSError:
                continue
            accepted.append(character)
    return tuple(accepted)


NAME_BREAKS = file_name_breaks()
RESOLVE_LABELS = (
    "REPO ",
    "MEMORY_DIR ",
    "SOURCE ",
    "EXISTS ",
    "REFUSED ",
    "NO_MEMORY_DIR",
    "CANDIDATE ",
    "NOTE ",
    "FAILED ",
)


def one_fact_per_line(test: unittest.TestCase, output: str, prefixes: tuple[str, ...]) -> list[str]:
    """The lines of `output`, after asserting that each starts with a fact's label and holds no other line break."""
    lines = output.split("\n")
    test.assertEqual("", lines.pop(), "output ends with one newline")
    for line in lines:
        test.assertEqual([line], line.splitlines(), "a line holds another line break")
        test.assertTrue(line.startswith(prefixes), line)
    return lines


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


def directory_link(link: Path, target: Path) -> Path:
    """A link at `link` to the directory `target`: a junction on Windows, which needs no privilege, else a symbolic
    link. Removing `target` afterwards leaves it dangling."""
    if sys.platform == "win32":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    else:
        link.symlink_to(target, target_is_directory=True)
    return link


def outside_folder(case: unittest.TestCase) -> Path:
    """A folder outside every tree a test examines, one level down in a temporary folder of its own, so it is no
    entry of any folder the tree reader asks how it compares names: deciding whether a path lies in a tree asks
    each folder above the tree, the temporary directory included, and may look up any one entry there by its own
    metadata, never following it, as the tree reader's stated limit says."""
    container = Path(tempfile.mkdtemp()).resolve()
    case.addCleanup(shutil.rmtree, container, ignore_errors=True)
    folder = container / "outside"
    folder.mkdir()
    return folder


@contextmanager
def looks_past(links: Sequence[Path], outside: Path) -> Iterator[list[str]]:
    """Record each stat, listing, or followed stat that reaches past one of `links` or into `outside`: an os.stat,
    os.lstat, os.scandir, or os.listdir of a path below a link or inside `outside`, however spelled, and an os.stat of a
    link itself, which follows it. An os.lstat of a link reads only its own metadata and is not recorded."""

    def key(path: object) -> str:
        text = os.path.normcase(Path(os.fsdecode(path)).absolute())  # type: ignore[arg-type]  # a path-like the call took
        return text.casefold()

    linked = [key(link) for link in links]
    far = {key(outside), key(os.path.realpath(outside))}
    looked: list[str] = []

    def past(path: object, follows: bool) -> bool:
        if isinstance(path, int):
            return False
        named = key(path)
        below = any(named.startswith(top + os.sep) for top in [*linked, *far]) or named in far
        return below or (follows and named in linked)

    def recorded(name: str) -> Callable[..., Any]:
        real = getattr(os, name)

        def call(path: object = ".", *arguments: object, **options: object) -> Any:
            follows = name != "lstat" and options.get("follow_symlinks", True) is not False
            if past(path, follows):
                looked.append(f"{name} {os.fsdecode(path)}")  # type: ignore[arg-type]  # the same
            return real(path, *arguments, **options)

        return call

    with ExitStack() as stack:
        for name in ("stat", "lstat", "scandir", "listdir"):
            stack.enter_context(mock.patch.object(os, name, recorded(name)))
        yield looked


def memory(name: str, body: str, kind: str = "feedback") -> str:
    return f"---\nname: {name}\ndescription: {name} description\nmetadata:\n  type: {kind}\n---\n\n{body}\n"


def ls_files_failing(real: Callable[..., str]) -> Callable[..., str]:
    """GitClient.output that raises GitError for `git ls-files` and runs every other command as it is."""

    def output(self: GitClient, arguments: list[str], *rest: Any, **options: Any) -> str:
        if arguments[:1] == ["ls-files"]:
            raise GitError("no git")
        return real(self, arguments, *rest, **options)

    return output


@contextmanager
def registry_patches(policy_text: Callable[[str], str | None]) -> Iterator[None]:
    """Claude Code's registry policies read through `policy_text`, as on Windows, on every platform."""
    with (
        mock.patch.object(memory_audit, "MANAGED_FROM_REGISTRY", True),
        mock.patch.object(registry_policy, "policy_text", side_effect=policy_text),
    ):
        yield


@contextmanager
def stat_failing_at(path: Path) -> Iterator[None]:
    """A stat of one path that fails, as a denied one does: Path.stat, os.stat, and os.lstat raise PermissionError
    for it, through links or not, and each presence predicate answers False for it, as every one does for a failed
    stat from Python 3.14 on, on Windows without calling a stat. Every other path is answered as it is."""
    real_stat = Path.stat

    def denied() -> PermissionError:
        return PermissionError(13, "Permission denied", str(path))

    def is_path(name: object) -> bool:
        return isinstance(name, (str, os.PathLike)) and Path(name) == path

    def path_stat(self: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if self == path:
            raise denied()
        return real_stat(self, follow_symlinks=follow_symlinks)

    def stat_function(real: Callable[..., os.stat_result]) -> Callable[..., os.stat_result]:
        def answer(name: Any, *rest: Any, **options: Any) -> os.stat_result:
            if is_path(name):
                raise denied()
            return real(name, *rest, **options)

        return answer

    def method(real: Callable[..., bool]) -> Callable[..., bool]:
        return lambda self, *rest, **options: False if self == path else real(self, *rest, **options)

    def function(real: Callable[..., bool]) -> Callable[..., bool]:
        return lambda name, *rest: False if is_path(name) else real(name, *rest)

    with ExitStack() as stack:
        stack.enter_context(mock.patch.object(Path, "stat", autospec=True, side_effect=path_stat))
        for name in ("stat", "lstat"):
            stack.enter_context(mock.patch.object(os, name, side_effect=stat_function(getattr(os, name))))
        for name in ("exists", "is_file", "is_dir"):
            real = getattr(Path, name)
            stack.enter_context(mock.patch.object(Path, name, autospec=True, side_effect=method(real)))
        for name in ("exists", "lexists", "isfile", "isdir"):
            stack.enter_context(mock.patch.object(os.path, name, side_effect=function(getattr(os.path, name))))
        yield


def run_main(*arguments: str) -> tuple[int, str, str]:
    """Run the command line in process; a usage error's SystemExit becomes its code."""
    stdout, stderr = io.StringIO(), io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        try:
            code = memory_audit.main(list(arguments))
        except SystemExit as exit_:
            if not isinstance(exit_.code, int):
                raise AssertionError(f"exit code {exit_.code!r}") from exit_
            code = exit_.code
    return code, stdout.getvalue(), stderr.getvalue()


class CommandLineContractTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(self._temporary.name)

    @override
    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_usage_errors_exit_2(self) -> None:
        for arguments in (
            ["audit"],
            ["reindex", "--memory-dir"],
            ["delete", "--memory-dir", str(self.root)],
            ["resolve", "--unknown"],
            ["forget"],
        ):
            with self.subTest(arguments=arguments):
                code, stdout, stderr = run_main(*arguments)
                self.assertEqual((2, ""), (code, stdout))
                self.assertIn("usage:", stderr)


class MemoryAuditTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        # Resolved, so a path a memory cites by its absolute spelling holds no Windows short name such as RUNNER~1,
        # whose `~` no cited path holds.
        self.root = Path(self._temporary.name).resolve()
        self.memory_dir = self.root / "memory"
        self.repo = self.root / "repo"
        self.memory_dir.mkdir()
        self.repo.mkdir()

    @override
    def tearDown(self) -> None:
        self._temporary.cleanup()

    def run_audit(self, **options: Any) -> dict[str, Any]:
        return memory_audit.audit(self.memory_dir, self.repo, **options)

    def by_file(self, result: dict[str, Any]) -> dict[str, dict[str, Any]]:
        return {entry["file"]: entry for entry in result["memories"]}

    def test_index_consistency_is_reported(self) -> None:
        write(self.memory_dir / "kept.md", memory("kept", "Kept body."))
        write(self.memory_dir / "orphan.md", memory("orphan", "Orphan body."))
        write(
            self.memory_dir / "MEMORY.md",
            "# Memory Index\n\n- [Kept](kept.md) — hook\n- [Gone](gone.md) — hook\n- [Kept again](kept.md) — hook\n"
            f"- [Long line is fine](kept.md) — {'x' * 400}\n",
        )
        result = self.run_audit()
        self.assertEqual(["orphan.md"], result["unindexed_files"])
        self.assertEqual(["gone.md"], result["index"]["missing_files"])
        self.assertEqual(["kept.md"], result["index"]["duplicate_entries"])
        self.assertFalse(result["index"]["over_limit"])
        self.assertFalse(result["index"]["near_limit"])

    if FOLDS_CASE:

        def test_a_case_variant_index_is_not_a_memory(self) -> None:
            for name in ("memory.md", "Memory.md"):
                with self.subTest(name=name):
                    (self.memory_dir / memory_audit.INDEX_NAME).unlink(missing_ok=True)
                    index = write(self.memory_dir / name, "# Memory Index\n\nNotes stay here.\n")
                    required = self.memory_dir / memory_audit.INDEX_NAME
                    self.assertTrue(required.is_file(), "the fixture requires a case-insensitive store")
                    self.assertTrue(required.samefile(index))
                    result = self.run_audit()
                    self.assertTrue(result["index"]["exists"])
                    self.assertEqual(str(required), result["index"]["path"])
                    self.assertEqual(0, result["index"]["entries"])
                    self.assertEqual(3, result["index"]["lines"])
                    self.assertEqual(index.stat().st_size, result["index"]["bytes"])
                    self.assertEqual([], result["memories"])
                    self.assertEqual([], result["unindexed_files"])
                    write(self.memory_dir / "rule.md", memory("rule", "Rule body."))
                    result = self.run_audit()
                    self.assertEqual(["rule.md"], list(self.by_file(result)))
                    self.assertEqual(["rule.md"], result["unindexed_files"])
                    self.assertEqual("rule description", self.by_file(result)["rule.md"]["description"])
                    (self.memory_dir / "rule.md").unlink()
                    index.unlink()

    else:

        def test_a_case_variant_of_the_index_is_a_memory_of_its_own(self) -> None:
            write(self.memory_dir / memory_audit.INDEX_NAME, "# Memory Index\n")
            write(self.memory_dir / "memory.md", memory("variant", "Variant body."))
            result = self.run_audit()
            self.assertTrue(result["index"]["exists"])
            self.assertEqual(str(self.memory_dir / memory_audit.INDEX_NAME), result["index"]["path"])
            self.assertEqual(["memory.md"], list(self.by_file(result)))
            self.assertEqual(["memory.md"], result["unindexed_files"])

    def test_a_store_without_an_index_reports_an_absent_empty_index(self) -> None:
        write(self.memory_dir / "rule.md", memory("rule", "Rule body."))
        (self.memory_dir / memory_audit.INDEX_NAME).unlink(missing_ok=True)
        index = self.run_audit()["index"]
        self.assertEqual((False, 0, 0, 0), (index["exists"], index["entries"], index["lines"], index["bytes"]))

    def test_a_dot_prefixed_index_target_marks_the_memory_as_indexed(self) -> None:
        write(self.memory_dir / "rule.md", memory("rule", "Rule body."))
        write(self.memory_dir / "MEMORY.md", "- [Rule](./rule.md) — hook\n")
        result = self.run_audit()
        self.assertEqual([], result["unindexed_files"])
        self.assertTrue(self.by_file(result)["rule.md"]["indexed"])
        self.assertEqual([], result["index"]["missing_files"])
        self.assertEqual([], result["index"]["duplicate_entries"])

    def test_duplicate_index_targets_keep_their_original_spellings_in_the_report(self) -> None:
        write(self.memory_dir / "rule.md", memory("rule", "Rule body."))
        write(
            self.memory_dir / "MEMORY.md",
            "- [Rule](./rule.md) — hook\n- [Rule again](rule.md) — hook\n"
            "- [Gone](./gone.md) — hook\n- [Gone again](gone.md) — hook\n",
        )
        result = self.run_audit()
        self.assertEqual([], result["unindexed_files"])
        self.assertEqual(["./gone.md", "gone.md"], result["index"]["missing_files"])
        self.assertEqual(["./gone.md", "./rule.md", "gone.md", "rule.md"], result["index"]["duplicate_entries"])

    if FOLDS_CASE:

        def test_case_only_index_targets_are_indexed_and_duplicate_where_the_store_folds_case(self) -> None:
            write(self.memory_dir / "rule.md", memory("rule", "Rule body."))
            self.assertTrue((self.memory_dir / "RULE.md").is_file(), "the fixture requires a case-insensitive store")
            write(self.memory_dir / "MEMORY.md", "- [Rule](RULE.md) — hook\n")
            result = self.run_audit()
            self.assertEqual([], result["unindexed_files"])
            self.assertTrue(self.by_file(result)["rule.md"]["indexed"])
            write(self.memory_dir / "MEMORY.md", "- [Rule](./rule.md) — hook\n- [Rule again](RULE.md) — hook\n")
            result = self.run_audit()
            self.assertEqual([], result["unindexed_files"])
            self.assertEqual([], result["index"]["missing_files"])
            self.assertEqual(["./rule.md", "RULE.md"], result["index"]["duplicate_entries"])

    else:

        def test_a_case_only_index_target_names_another_file(self) -> None:
            write(self.memory_dir / "rule.md", memory("rule", "Rule body."))
            write(self.memory_dir / "MEMORY.md", "- [Rule](RULE.md) — hook\n")
            result = self.run_audit()
            self.assertEqual(["rule.md"], result["unindexed_files"])
            self.assertFalse(self.by_file(result)["rule.md"]["indexed"])
            self.assertEqual(["RULE.md"], result["index"]["missing_files"])

    def test_index_line_and_byte_limits_are_both_enforced(self) -> None:
        write(self.memory_dir / "MEMORY.md", "\n".join(f"line {n}" for n in range(250)))
        self.assertTrue(self.run_audit()["index"]["over_limit"])
        write(self.memory_dir / "MEMORY.md", "\n".join("x" * 200 for _ in range(130)))
        index = self.run_audit()["index"]
        self.assertLess(index["lines"], memory_audit.INDEX_LINE_LIMIT)
        self.assertGreater(index["bytes"], memory_audit.INDEX_BYTE_LIMIT)
        self.assertTrue(index["over_limit"])
        write(self.memory_dir / "MEMORY.md", "\n".join(f"line {n}" for n in range(185)))
        index = self.run_audit()["index"]
        self.assertFalse(index["over_limit"])
        self.assertTrue(index["near_limit"])

    def test_frontmatter_fields_including_nested_type_are_read(self) -> None:
        write(self.memory_dir / "one.md", memory("one-slug", "Body.", kind="project"))
        entry = self.by_file(self.run_audit())["one.md"]
        self.assertEqual("one-slug", entry["name"])
        self.assertEqual("one-slug description", entry["description"])
        self.assertEqual("project", entry["type"])

    def test_a_block_scalar_description_is_read_whole(self) -> None:
        write(
            self.memory_dir / "folded.md",
            "---\nname: folded\ndescription: >-\n  First line of the hook\n  continues here.\n"
            "metadata:\n  type: project\n---\n\nBody.\n",
        )
        entry = self.by_file(self.run_audit())["folded.md"]
        self.assertEqual("First line of the hook continues here.", entry["description"])
        self.assertEqual("project", entry["type"])

    def test_links_resolve_by_name_or_file_stem(self) -> None:
        write(self.memory_dir / "first.md", memory("first-slug", "See [[second]], [[first-slug]] and [[missing-one]]."))
        write(self.memory_dir / "second.md", memory("other-slug", "Second."))
        entry = self.by_file(self.run_audit())["first.md"]
        self.assertEqual(["first-slug", "missing-one", "second"], entry["links"])
        self.assertEqual(["missing-one"], entry["broken_links"])

    def test_cited_paths_are_checked_and_identifiers_ignored(self) -> None:
        write(self.repo / "docs" / "guide.md", "Guide.\n")
        write(
            self.memory_dir / "paths.md",
            memory(
                "paths",
                "Read `docs/guide.md:12` and `docs/removed.md`, not `owner/repo` or `https://x.test/a.md` "
                "or `skills/<name>/SKILL.md`.",
            ),
        )
        cited = {
            item["path"]: (item["exists"], item["unreadable"])
            for item in self.by_file(self.run_audit())["paths.md"]["cited_paths"]
        }
        self.assertEqual({"docs/guide.md": (True, None), "docs/removed.md": (False, None)}, cited)

    def test_a_cited_path_is_read_with_every_character_prose_paths_gives_a_path_but_tilde(self) -> None:
        # A name may hold `+`, `&`, `%`, and `@` past its start as prose_paths gives a path, and `(`, `)`, and a space;
        # a `~` past a path's start, and a character prose ends or joins words with, are stated limits.
        write(self.repo / "src" / "c++" / "here.cpp", "Here.\n")
        write(
            self.memory_dir / "paths.md",
            memory(
                "paths",
                "See `src/c++/a.cpp`, `docs/Q&A.md`, `docs/50%.md`, `docs/a@b.md`, `docs/notes (old).md`, "
                "`src/c++/here.cpp`, and `docs/x-y_z.md`, not `docs/RUNNER~1/a.md`, `docs/a'b.md`, `docs/a=b.md`, "
                "`docs/a;b.md`, `docs/a,b.md`, `docs/a!b.md`, `docs/$name.md`, `$HOME/.claude/settings.json`, "
                "`%LOCALAPPDATA%\\Python\\bin\\python.exe`, `%USERPROFILE%/.claude/CLAUDE.md`, `docs/%TEMP%/a.md`, "
                "`cd x && python tools/a.py`, `run & tools/a.py`, or `a/&&/b.md`.",
            ),
        )
        cited = {
            item["path"]: (item["exists"], item["unreadable"])
            for item in self.by_file(self.run_audit())["paths.md"]["cited_paths"]
        }
        self.assertEqual(
            {
                "src/c++/a.cpp": (False, None),
                "docs/Q&A.md": (False, None),
                "docs/50%.md": (False, None),
                "docs/a@b.md": (False, None),
                "docs/notes (old).md": (False, None),
                "src/c++/here.cpp": (True, None),
                "docs/x-y_z.md": (False, None),
            },
            cited,
        )

    def test_a_cited_path_name_holds_each_path_character_of_prose_paths_but_a_separator_and_tilde(self) -> None:
        # The name class is prose_paths' PATH_CHARACTER less `/`, `\`, and `~`, with `(`, `)`, and a space, each read
        # inside a name, where the refusals of a variable's and a shell command's names do not reach it.
        character = re.compile(PATH_CHARACTER)
        name = re.compile(rf"^{memory_audit.PATH_NAME}$")
        for code in range(0x250):
            one = chr(code)
            with self.subTest(character=hex(code)):
                expected = (bool(character.fullmatch(one)) and one not in "/\\~") or one in "() "
                self.assertEqual(expected, bool(name.match(f"a{one}b")))

    def test_a_cited_path_is_a_code_span_of_any_backtick_run(self) -> None:
        # changed: the single-backtick pattern this read before cited `and docs/guide.md` from between the
        # double runs on the second line, and missed the span written with two backticks on the third.
        write(self.repo / "docs" / "guide.md", "Guide.\n")
        write(
            self.memory_dir / "paths.md",
            memory("paths", "See `docs/guide.md` here.\nSee ``x`` and docs/gone.md `y`.\nSee ``docs/two.md`` too.\n"),
        )
        cited = {
            item["path"]: (item["exists"], item["unreadable"])
            for item in self.by_file(self.run_audit())["paths.md"]["cited_paths"]
        }
        self.assertEqual({"docs/guide.md": (True, None), "docs/two.md": (False, None)}, cited)

    def test_a_path_a_fenced_or_indented_code_block_shows_is_not_cited(self) -> None:
        # changed: the body was read whole, so a ``` fence's backtick runs paired with each other and hid the spans
        # inside it by chance, while a ~~~ fence or an indented block showed its backticked paths as citations, where
        # GitHub renders every one of them as the block's text.
        write(
            self.memory_dir / "paths.md",
            memory(
                "paths",
                "Prose.\n\n~~~\n`docs/tilde.md`\n~~~\n\n    `docs/indented.md`\n\n```text\n`docs/fenced.md`\n```\n\n"
                "- Item:\n\n  ~~~\n  `docs/listed.md`\n  ~~~\n\n> ~~~\n> `docs/quoted.md`\n> ~~~\n\n"
                "See `docs/prose.md`.\n",
            ),
        )
        cited = {
            item["path"]: (item["exists"], item["unreadable"])
            for item in self.by_file(self.run_audit())["paths.md"]["cited_paths"]
        }
        self.assertEqual({"docs/prose.md": (False, None)}, cited)

    def test_a_cited_home_path_is_checked_under_the_absolute_home(self) -> None:
        home = self.root / "home"
        write(home / "notes" / "rule.md", "Rule.\n")
        write(self.memory_dir / "paths.md", memory("paths", "Read `~/notes/rule.md`, not `~/notes/gone.md`."))
        with mock.patch.object(Path, "home", return_value=home):
            report = self.run_audit()
        cited = {
            item["path"]: (item["exists"], item["unreadable"])
            for item in self.by_file(report)["paths.md"]["cited_paths"]
        }
        self.assertEqual({"~/notes/rule.md": (True, None), "~/notes/gone.md": (False, None)}, cited)

    def test_a_cited_path_with_one_name_after_its_root_is_checked(self) -> None:
        # changed: PATH_LIKE asked for a second name after a root, so a home dotfile, a home folder, a drive-root file,
        # and a file at the root were never read as cited paths, and the audit never said one was missing. A ./, .\, or
        # ../ path with one name was read already, its dots taken for a name.
        home = self.root / "home"
        write(home / ".zprofile", "export X=1\n")
        (home / ".codex").mkdir()
        write(self.repo / "x", "X.\n")
        write(
            self.memory_dir / "paths.md",
            memory(
                "paths",
                "See `~/.zprofile`, `~/.codex`, `~/.gone`, `~/notes/`, `C:\\x.md`, `D:/y.md`, `./x`, `.\\gone.md`, "
                "`../up.md`, and `/root.md`.",
            ),
        )
        with mock.patch.object(Path, "home", return_value=home):
            report = self.run_audit()
        cited = {
            item["path"]: (item["exists"], item["unreadable"])
            for item in self.by_file(report)["paths.md"]["cited_paths"]
        }
        self.assertEqual(
            {
                "~/.zprofile": (True, None),
                "~/.codex": (True, None),
                "~/.gone": (False, None),
                "~/notes/": (False, None),
                "C:\\x.md": (False, None),
                "D:/y.md": (False, None),
                "./x": (True, None),
                ".\\gone.md": (False, None),
                "../up.md": (False, None),
                "/root.md": (False, None),
            },
            cited,
        )

    def test_a_root_alone_or_a_word_that_only_looks_rooted_is_not_a_cited_path(self) -> None:
        # A root with no name after it, prose joined with a slash, a slash command, and a regular expression's escape
        # that a lone `\` begins are not cited, nor is a bare name.
        write(
            self.memory_dir / "paths.md",
            memory(
                "paths",
                "Not `~/`, `~`, `./`, `../`, `C:\\`, `D:/`, `/`, `and/or`, `/compact`, `/model`, `\\w+/`, "
                "`\\d+/`, `\\d.md`, or `notes.md`.",
            ),
        )
        self.assertEqual([], self.by_file(self.run_audit())["paths.md"]["cited_paths"])

    def test_an_output_inside_the_home_derived_projects_folder_is_refused_before_writing(self) -> None:
        write(self.memory_dir / "MEMORY.md", "")
        home = self.root / "home"
        projects = home / ".claude" / "projects"
        target = projects / "C--other" / "memory" / "report.json"
        target.parent.mkdir(parents=True)
        environment = {name: value for name, value in os.environ.items() if name != "CLAUDE_CONFIG_DIR"}
        with mock.patch.dict(os.environ, environment, clear=True), mock.patch.object(Path, "home", return_value=home):
            self.assertEqual(
                (
                    1,
                    f"FAILED {target} is inside Claude Code's projects folder {projects}; omit --output to write a "
                    "new temporary file\n",
                    "",
                ),
                run_main("audit", "--memory-dir", str(self.memory_dir), "--output", str(target)),
            )
        self.assertFalse(target.exists())

    def test_an_output_spelled_so_a_file_system_merges_it_with_the_memory_directory_is_refused(self) -> None:
        # APFS opens the long s as s, and a case-insensitive file system PROJECT MEMORIES as project memories, so
        # either spelling writes into the memory directory the audit reads.
        memories = self.root / "project memories"
        write(memories / "MEMORY.md", "")
        for spelled in ("project memorie\u017f", "PROJECT MEMORIES"):
            target = self.root / spelled / "report.json"
            with self.subTest(target=target):
                self.assertEqual(
                    (
                        1,
                        f"FAILED {target} is inside the memory directory {memories}; omit --output to write a new "
                        "temporary file\n",
                        "",
                    ),
                    run_main("audit", "--memory-dir", str(memories), "--output", str(target)),
                )
                self.assertFalse((memories / "report.json").exists())

    def test_a_cited_path_it_cannot_stat_is_unreadable_never_not_found(self) -> None:
        write(self.repo / "tools" / "run.py", "print()\n")
        write(self.memory_dir / "paths.md", memory("paths", "Run `tools/run.py`."))
        with stat_failing_at(self.repo / "tools" / "run.py"):
            report = self.run_audit()
        cited = {
            item["path"]: (item["exists"], item["unreadable"])
            for item in self.by_file(report)["paths.md"]["cited_paths"]
        }
        self.assertEqual({"tools/run.py": (None, "Permission denied")}, cited)

    def test_overlaps_point_at_matching_destination_text(self) -> None:
        write(
            self.repo / "docs" / "guidelines.md",
            "# Tests\n\n- Name the object under test after its class, never the generic sut variable name.\n\n"
            "- Unrelated rule about database migration folders and release versions.\n",
        )
        write(
            self.memory_dir / "sut.md",
            memory("sut", "Never name the object under test sut; derive the variable name from its class."),
        )
        overlaps = self.by_file(self.run_audit())["sut.md"]["overlaps"]
        self.assertEqual(1, len(overlaps))
        self.assertTrue(overlaps[0]["file"].endswith("guidelines.md"))
        self.assertEqual(3, overlaps[0]["line"])
        self.assertEqual(0, self.by_file(self.run_audit())["sut.md"]["overlaps_omitted"])

    def elsewhere(self) -> Path:
        """A folder outside the repository and the memory store, in a temporary folder of its own, so it is no sibling
        of either: deciding whether a path lies in a tree asks the tree's parent how it compares names, which on Windows
        looks up a sibling's own entry, never following it, as the tree reader's stated limit says."""
        return outside_folder(self)

    def outside_rule(self) -> Path:
        """A folder outside the repository and the memory store holding a rule a memory overlaps."""
        outside = self.elsewhere()
        write(
            outside / "guidelines.md",
            "# Tests\n\n- Name the object under test after its class, never the generic sut variable name.\n",
        )
        write(
            self.memory_dir / "sut.md",
            memory("sut", "Never name the object under test sut; derive the variable name from its class."),
        )
        return outside

    def test_a_linked_folder_leading_out_of_the_repository_is_never_followed_for_overlaps(self) -> None:
        # A junction on Windows, a symbolic link on Linux and macOS, where a destination pattern's folder is: the
        # repository's reader judges the link from its own metadata and text, so nothing it leads to is listed, stat,
        # or read, and the rule there draws no overlap.
        outside = self.outside_rule()
        links = [directory_link(self.repo / "docs", outside), directory_link(self.repo / "nested", outside)]
        with looks_past(links, outside) as looked:
            report = self.run_audit()
        self.assertEqual([], looked, "nothing past the links is looked at")
        self.assertEqual([], self.by_file(report)["sut.md"]["overlaps"])

    @LINKABLE
    def test_a_destination_file_linked_out_of_the_repository_is_passed_over_unread(self) -> None:
        outside = self.outside_rule()
        links = [self.repo / "CLAUDE.md", self.repo / "README.md", self.repo / "notes" / "AGENTS.md"]
        for link in links:
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(outside / "guidelines.md")
        with looks_past(links, outside) as looked:
            report = self.run_audit()
        self.assertEqual([], looked, "no link is followed, not even to learn what it is")
        self.assertEqual([], self.by_file(report)["sut.md"]["overlaps"])

    @LINKABLE
    def test_a_user_claude_md_linked_from_dotfiles_is_measured_where_a_repository_link_out_is_not(self) -> None:
        # The user's configuration directory is the user's own, so its CLAUDE.md linked from a dotfiles checkout is
        # read through the link, as Claude Code loads it; the same link in the repository, which the user may not have
        # written, is still passed over unread.
        dotfiles = self.outside_rule()
        user_dir = self.root / "user-config"
        user_dir.mkdir()
        (user_dir / "CLAUDE.md").symlink_to(dotfiles / "guidelines.md")
        overlaps = memory_audit.audit(self.memory_dir, self.repo, user_dir=user_dir)["memories"][0]["overlaps"]
        self.assertEqual([str(user_dir / "CLAUDE.md")], [overlap["file"] for overlap in overlaps])
        (self.repo / "CLAUDE.md").symlink_to(dotfiles / "guidelines.md")
        overlaps = memory_audit.audit(self.memory_dir, self.repo)["memories"][0]["overlaps"]
        self.assertEqual([], overlaps)

    def test_a_cited_path_through_a_link_out_of_the_repository_is_never_followed(self) -> None:
        # A junction on Windows, a symbolic link on Linux and macOS: the cited path is not reported as there or not,
        # but as one the repository's reader refuses, with the link it names and where it leads.
        outside = self.elsewhere()
        write(outside / "rule.md", "Rule.\n")
        link = directory_link(self.repo / "shared", outside)
        write(self.memory_dir / "paths.md", memory("paths", "Read `shared/rule.md`."))
        with looks_past([link], outside) as looked:
            report = self.run_audit()
        self.assertEqual([], looked)
        [cited] = self.by_file(report)["paths.md"]["cited_paths"]
        self.assertEqual(("shared/rule.md", None), (cited["path"], cited["exists"]))
        self.assertIn("outside the examined tree", cited["unreadable"])

    def test_an_absolute_cited_path_into_the_repository_through_a_link_out_is_never_followed(self) -> None:
        # A junction on Windows, a symbolic link on Linux and macOS: an absolute path naming a place in the repository
        # is looked up through the repository's reader, as the same path written relative is.
        outside = self.elsewhere()
        write(outside / "rule.md", "Rule.\n")
        link = directory_link(self.repo / "shared", outside)
        cited = (self.repo / "shared" / "rule.md").as_posix()
        write(self.memory_dir / "paths.md", memory("paths", f"Read `{cited}`."))
        with looks_past([link], outside) as looked:
            report = self.run_audit()
        self.assertEqual([], looked)
        [found] = self.by_file(report)["paths.md"]["cited_paths"]
        self.assertEqual((cited, None), (found["path"], found["exists"]))
        self.assertIn("outside the examined tree", found["unreadable"])

    def test_a_cited_path_naming_a_tree_by_its_text_is_judged_by_that_trees_reader_however_written(self) -> None:
        # A junction on Windows, a symbolic link on Linux and macOS, in the repository and in the store: each spelling
        # names a place in one of them once its `..` is taken as text, whatever base it was written from, so that
        # tree's reader refuses it, with nothing past the link looked at; a path naming neither is looked up where it
        # names.
        outside = self.elsewhere()
        write(outside / "rule.md", "Rule.\n")
        links = [directory_link(self.repo / "shared", outside), directory_link(self.memory_dir / "slink", outside)]
        root = self.root.as_posix()
        refused = [
            "../repo/shared/rule.md",
            f"{root}/repo/../repo/shared/rule.md",
            f"{root}/repo/sub/../../repo/shared/rule.md",
            "~/../repo/shared/rule.md",
            "../memory/slink/rule.md",
        ]
        write(self.memory_dir / "paths.md", memory("paths", " ".join(f"Read `{path}`." for path in refused)))
        with (
            mock.patch.object(memory_audit, "absolute_home", return_value=self.root / "home"),
            looks_past(links, outside) as looked,
        ):
            report = self.run_audit()
        self.assertEqual([], looked)
        cited = {entry["path"]: entry for entry in self.by_file(report)["paths.md"]["cited_paths"]}
        self.assertEqual(sorted(refused), sorted(cited))
        for path in refused:
            with self.subTest(path=path):
                self.assertIsNone(cited[path]["exists"])
                self.assertTrue(cited[path]["unreadable"])
        found = os.path.relpath(outside / "rule.md", self.repo).replace(os.sep, "/")
        write(self.memory_dir / "paths.md", memory("paths", f"Read `{found}`."))
        [named] = self.by_file(self.run_audit())["paths.md"]["cited_paths"]
        self.assertEqual((found, True), (named["path"], named["exists"]), "a path naming neither tree is looked up")

    def test_a_cited_path_climbing_out_after_a_link_inside_is_judged_by_the_repositorys_reader(self) -> None:
        # A junction on Windows, a symbolic link on Linux and macOS: `deep` leads deeper into the repository, so a path
        # whose own `..` then climbs past the repository's top names, as the system opens it, the repository's
        # `shared`, a link out; its text names no place in the repository, but the link it meets first lies inside, so
        # the repository's reader refuses it, with nothing past `shared` looked at.
        outside = self.elsewhere()
        write(outside / "rule.md", "Rule.\n")
        (self.repo / "a" / "b").mkdir(parents=True)
        directory_link(self.repo / "deep", self.repo / "a" / "b")
        shared = directory_link(self.repo / "shared", outside)
        self.cited_unplaced_and_unread(
            [
                "deep/../../../repo/shared/rule.md",
                f"{self.repo.as_posix()}/deep/../../../repo/shared/rule.md",
                "../repo/deep/../../../repo/shared/rule.md",
            ],
            shared,
            outside,
        )

    @LINKABLE
    def test_a_cited_path_climbing_out_after_a_relative_link_inside_is_judged_by_the_repositorys_reader(self) -> None:
        # The same through a link whose text is relative, which a junction's never is, written with the platform's own
        # separator, since Windows refuses to follow one whose text is `a/b`.
        outside = self.elsewhere()
        write(outside / "rule.md", "Rule.\n")
        (self.repo / "a" / "b").mkdir(parents=True)
        (self.repo / "rdeep").symlink_to(Path("a/b"), target_is_directory=True)
        shared = directory_link(self.repo / "shared", outside)
        self.cited_unplaced_and_unread(["rdeep/../../../repo/shared/rule.md"], shared, outside)

    def cited_unplaced_and_unread(self, refused: Sequence[str], shared: Path, outside: Path) -> None:
        """The audit places none of the cited paths `refused`, and looks at nothing past `shared`, a link to
        `outside`."""
        write(self.memory_dir / "paths.md", memory("paths", " ".join(f"Read `{path}`." for path in refused)))
        with looks_past([shared], outside) as looked:
            report = self.run_audit()
        self.assertEqual([], looked)
        cited = {entry["path"]: entry for entry in self.by_file(report)["paths.md"]["cited_paths"]}
        self.assertEqual(sorted(refused), sorted(cited))
        for path in refused:
            with self.subTest(path=path):
                self.assertIsNone(cited[path]["exists"])
                self.assertTrue(cited[path]["unreadable"])

    def test_a_cited_path_whose_dot_dot_follows_a_link_inside_is_judged_by_the_repositorys_reader(self) -> None:
        # A junction on Windows, a symbolic link on Linux and macOS: `top` leads to the repository itself, so
        # `top/../outside/rule.md` names the repository's parent through it, which its reader refuses rather than the
        # path being looked up where its text names.
        directory_link(self.repo / "top", self.repo)
        write(self.root / "outside" / "rule.md", "Rule.\n")
        write(self.memory_dir / "paths.md", memory("paths", "Read `top/../outside/rule.md`."))
        [cited] = self.by_file(self.run_audit())["paths.md"]["cited_paths"]
        self.assertEqual(("top/../outside/rule.md", None), (cited["path"], cited["exists"]))
        self.assertTrue(cited["unreadable"])

    def test_a_cited_path_whose_dot_dot_climbs_out_past_a_link_is_never_followed(self) -> None:
        # A junction on Windows, a symbolic link on Linux and macOS: `a/../../x.md` names the repository's parent as
        # written, but Linux and macOS open it as <outside>/x.md, through the link, so the reader refuses it.
        outside = self.elsewhere()
        write(outside / "x.md", "Here.\n")
        (outside / "1" / "2").mkdir(parents=True)
        link = directory_link(self.repo / "a", outside / "1" / "2")
        write(self.memory_dir / "paths.md", memory("paths", "Read `a/../../x.md`."))
        with looks_past([link], outside) as looked:
            report = self.run_audit()
        self.assertEqual([], looked)
        [found] = self.by_file(report)["paths.md"]["cited_paths"]
        self.assertEqual(("a/../../x.md", None), (found["path"], found["exists"]))
        self.assertIn("outside the examined tree", found["unreadable"])

    def cited_entries(self, paths: Sequence[str], **options: Any) -> dict[str, dict[str, Any]]:
        """The audit's cited_paths entry for each of `paths`, cited by one memory, by path."""
        write(self.memory_dir / "paths.md", memory("paths", " ".join(f"Read `{path}`." for path in paths)))
        report = self.run_audit(**options) if options else self.run_audit()
        return {entry["path"]: entry for entry in self.by_file(report)["paths.md"]["cited_paths"]}

    def test_a_cited_path_naming_a_tree_through_a_link_above_it_is_judged_by_that_trees_reader(self) -> None:
        # A junction on Windows, a symbolic link on Linux and macOS: `above` leads to the folder holding the repository
        # and the store, as a ~/code link to where a repository lives does, and `oin` into the repository itself, so
        # each path names the repository's `shared`, or the store's `slink`, a link out, through a link outside both;
        # the link above is followed by its text to the tree it reaches, whose reader refuses the rest, with nothing
        # past the link out looked at.
        outside = self.elsewhere()
        write(outside / "rule.md", "Rule.\n")
        links = [directory_link(self.repo / "shared", outside), directory_link(self.memory_dir / "slink", outside)]
        home = self.root / "home"
        home.mkdir()
        directory_link(home / "code", self.root)
        directory_link(self.root / "above", self.root)
        directory_link(self.root / "oin", self.repo)
        root = self.root.as_posix()
        refused = [
            f"{root}/above/repo/shared/rule.md",
            f"{root}/oin/shared/rule.md",
            f"{root}/above/oin/shared/rule.md",
            "../above/repo/shared/rule.md",
            "~/code/repo/shared/rule.md",
            "~/code/memory/slink/rule.md",
        ]
        with (
            mock.patch.object(memory_audit, "absolute_home", return_value=home),
            looks_past(links, outside) as looked,
        ):
            cited = self.cited_entries(refused)
        self.assertEqual([], looked)
        self.assertEqual(sorted(refused), sorted(cited))
        for path in refused:
            with self.subTest(path=path):
                self.assertIsNone(cited[path]["exists"])
                self.assertIn("outside the examined tree", cited[path]["unreadable"])

    def test_a_cited_path_naming_a_tree_given_through_a_link_by_another_spelling_is_judged_by_its_reader(self) -> None:
        # A junction on Windows, a symbolic link on Linux and macOS: the repository is given through `above`, as macOS
        # gives /tmp for /private/tmp, and the memory cites it by the folder `above` leads to, so its text names no
        # tree, but the folder it reaches is the repository's, whose reader refuses `shared`, a link out.
        outside = self.elsewhere()
        write(outside / "rule.md", "Rule.\n")
        link = directory_link(self.repo / "shared", outside)
        directory_link(self.root / "above", self.root)
        cited = f"{self.repo.as_posix()}/shared/rule.md"
        write(self.memory_dir / "paths.md", memory("paths", f"Read `{cited}`."))
        with looks_past([link], outside) as looked:
            report = memory_audit.audit(self.memory_dir, self.root / "above" / "repo")
        self.assertEqual([], looked)
        [found] = self.by_file(report)["paths.md"]["cited_paths"]
        self.assertEqual((cited, None), (found["path"], found["exists"]))
        self.assertIn("outside the examined tree", found["unreadable"])
        write(self.repo / "docs" / "kept.md", "Kept.\n")
        cited = f"{self.repo.as_posix()}/docs/kept.md"
        write(self.memory_dir / "paths.md", memory("paths", f"Read `{cited}`."))
        [found] = self.by_file(memory_audit.audit(self.memory_dir, self.root / "above" / "repo"))["paths.md"][
            "cited_paths"
        ]
        self.assertEqual((cited, True, None), (found["path"], found["exists"], found["unreadable"]))

    def test_a_cited_path_reaching_a_tree_through_a_link_above_it_is_looked_up_through_that_trees_reader(self) -> None:
        # A junction on Windows, a symbolic link on Linux and macOS: a path through `above` that meets no link inside
        # the repository is looked up there, found or not, and one through a name there whose metadata cannot be read
        # is refused by the repository's reader, naming why.
        write(self.repo / "docs" / "kept.md", "Kept.\n")
        (self.repo / "dim").mkdir()
        directory_link(self.root / "above", self.root)
        root = self.root.as_posix()
        cited = [f"{root}/above/repo/docs/kept.md", f"{root}/above/repo/docs/gone.md", f"{root}/above/repo/gone/x.md"]
        dim = f"{root}/above/repo/dim/x.md"
        with stat_failing_at(self.repo / "dim"):
            entries = self.cited_entries([*cited, dim])
        self.assertEqual(
            {
                cited[0]: (True, None),
                cited[1]: (False, None),
                cited[2]: (False, None),
                dim: (None, "Permission denied"),
            },
            {path: (entry["exists"], entry["unreadable"]) for path, entry in entries.items()},
        )

    def test_a_cited_path_through_links_that_reach_no_tree_is_looked_up_where_it_names(self) -> None:
        # A junction on Windows, a symbolic link on Linux and macOS: links outside both trees that lead nowhere into
        # either are followed by their text, and the path is looked up where it names, found or not, a name that is
        # no folder on the way included.
        outside = self.elsewhere()
        write(outside / "rule.md", "Rule.\n")
        directory_link(self.root / "olink", outside)
        directory_link(self.root / "above", self.root)
        write(self.root / "plain.txt", "Plain.\n")
        root = self.root.as_posix()
        cited = self.cited_entries(
            [
                f"{root}/olink/rule.md",
                f"{root}/above/olink/rule.md",
                f"{root}/above/olink/gone.md",
                f"{root}/above/nowhere/gone.md",
                f"{root}/above/plain.txt/gone.md",
            ]
        )
        self.assertEqual(
            {
                f"{root}/olink/rule.md": (True, None),
                f"{root}/above/olink/rule.md": (True, None),
                f"{root}/above/olink/gone.md": (False, None),
                f"{root}/above/nowhere/gone.md": (False, None),
                f"{root}/above/plain.txt/gone.md": (False, None),
            },
            {path: (entry["exists"], entry["unreadable"]) for path, entry in cited.items()},
        )

    def test_a_cited_path_whose_two_readings_reach_a_tree_and_none_is_unplaced_never_looked_up(self) -> None:
        # A junction on Windows, a symbolic link on Linux and macOS: `xlink` leads into the repository's `a/b`, so Linux
        # and macOS open `xlink/../../shared` as the repository's `shared`, a link out, while Windows takes the `..`
        # as text first and opens the folder beside `xlink`: the path cannot be placed, so it is not looked up.
        outside = self.elsewhere()
        write(outside / "rule.md", "Rule.\n")
        (self.repo / "a" / "b").mkdir(parents=True)
        link = directory_link(self.repo / "shared", outside)
        (self.root / "box").mkdir()
        directory_link(self.root / "box" / "xlink", self.repo / "a" / "b")
        cited = f"{self.root.as_posix()}/box/xlink/../../shared/rule.md"
        with looks_past([link], outside) as looked:
            [entry] = self.cited_entries([cited]).values()
        self.assertEqual([], looked)
        self.assertIsNone(entry["exists"])
        self.assertIn(memory_audit.UNPLACED, entry["unreadable"])

    @LINKABLE
    def test_a_link_outside_the_trees_whose_text_two_readings_place_apart_leaves_a_cited_path_unplaced(self) -> None:
        # `l`'s text climbs back past `a`, a link to `deep/x/y`: Linux and macOS take each `..` after following `a`, so
        # it leads into `deep`, where nothing is, while taken as text it leads to the repository's `shared`, a link out.
        # Which the system opens cannot be told here, so the path is not looked up.
        outside = self.elsewhere()
        write(outside / "rule.md", "Rule.\n")
        link = directory_link(self.repo / "shared", outside)
        (self.root / "deep" / "x" / "y").mkdir(parents=True)
        (self.root / "box").mkdir()
        directory_link(self.root / "box" / "a", self.root / "deep" / "x" / "y")
        (self.root / "l").symlink_to("box/a/../../repo/shared", target_is_directory=True)
        with looks_past([link], outside) as looked:
            [entry] = self.cited_entries([f"{self.root.as_posix()}/l/rule.md"]).values()
        self.assertEqual([], looked)
        self.assertIsNone(entry["exists"])
        self.assertIn(memory_audit.UNPLACED, entry["unreadable"])

    def test_a_cited_path_reaching_a_store_inside_the_repository_is_judged_by_the_stores_reader(self) -> None:
        # A junction on Windows, a symbolic link on Linux and macOS: the store lies inside the repository, and its
        # `slink` leads to the repository's `docs`, out of the store; a path naming it, through `above` or by its own
        # spelling, is judged by the store's reader, the deepest tree it names, which refuses the link.
        write(self.repo / "docs" / "rule.md", "Rule.\n")
        store = self.repo / "store"
        write(store / "MEMORY.md", "")
        directory_link(store / "slink", self.repo / "docs")
        directory_link(self.root / "above", self.root)
        cited = [f"{self.root.as_posix()}/above/repo/store/slink/rule.md", f"{store.as_posix()}/slink/rule.md"]
        write(store / "paths.md", memory("paths", " ".join(f"Read `{path}`." for path in cited)))
        entries = self.by_file(memory_audit.audit(store, self.repo))["paths.md"]["cited_paths"]
        self.assertEqual(sorted(cited), sorted(entry["path"] for entry in entries))
        for entry in entries:
            with self.subTest(path=entry["path"]):
                self.assertIsNone(entry["exists"])
                self.assertIn("outside the examined tree", entry["unreadable"])

    def test_a_cited_path_whose_two_readings_reach_one_tree_at_two_places_is_unplaced(self) -> None:
        # A junction on Windows, a symbolic link on Linux and macOS: `L` leads to the repository's `a` and `M`, beside
        # it outside, to its `b`. Linux and macOS open `L/../M` as the repository's own `M`, a link to `c`, while
        # Windows takes the `..` as text and opens the outside `M`, so the path names two places in the repository.
        (self.repo / "a").mkdir()
        write(self.repo / "b" / "x.md", "Here.\n")
        (self.repo / "c").mkdir()
        directory_link(self.repo / "M", self.repo / "c")
        (self.root / "o").mkdir()
        directory_link(self.root / "o" / "L", self.repo / "a")
        directory_link(self.root / "o" / "M", self.repo / "b")
        # `N` is a plain folder in the repository, so Linux and macOS open `L/../N` as the repository's `N` with no link
        # inside it, and Windows the outside `N`, a link to the repository's `c`: two places again, each reached past
        # the last name of the path.
        write(self.repo / "N" / "x.md", "Here.\n")
        directory_link(self.root / "o" / "N", self.repo / "c")
        cited = [f"{self.root.as_posix()}/o/L/../M/x.md", f"{self.root.as_posix()}/o/L/../N/x.md"]
        entries = self.cited_entries(cited)
        for path in cited:
            with self.subTest(path=path):
                self.assertIsNone(entries[path]["exists"])
                self.assertIn(memory_audit.UNPLACED, entries[path]["unreadable"])

    def test_a_cited_path_through_a_link_above_a_tree_keeps_its_place_inside_and_leaves_by_its_own_dotdot(self) -> None:
        # A junction on Windows, a symbolic link on Linux and macOS: through `above`, a `..` that climbs back out of the
        # repository leaves it, so the path is looked up where it names; a link inside the repository, `inlink` to its
        # own `docs`, hands the whole rest of the path, names after the link included, to the repository's reader.
        write(self.root / "else" / "x.md", "Here.\n")
        write(self.repo / "docs" / "kept.md", "Kept.\n")
        directory_link(self.repo / "inlink", self.repo / "docs")
        directory_link(self.root / "above", self.root)
        root = self.root.as_posix()
        cited = [
            f"{root}/above/repo/docs/../../else/x.md",
            f"{root}/above/repo/inlink/kept.md",
            f"{root}/above/repo/inlink/gone.md",
        ]
        entries = self.cited_entries(cited)
        self.assertEqual(
            {cited[0]: (True, None), cited[1]: (True, None), cited[2]: (False, None)},
            {path: (entry["exists"], entry["unreadable"]) for path, entry in entries.items()},
        )

    def test_a_name_inside_a_tree_whose_metadata_cannot_be_read_ends_the_walk_there(self) -> None:
        # A junction on Windows, a symbolic link on Linux and macOS: the repository's `locked/sub`, reached through
        # `above`, cannot be told to be a link or not, so Linux and macOS's reading of `sub/..` ends there, while
        # Windows takes the `..` as text first and reaches `locked/x.md`: the path cannot be placed.
        write(self.repo / "locked" / "x.md", "Here.\n")
        (self.repo / "locked" / "sub").mkdir()
        directory_link(self.root / "above", self.root)
        real_is_link = tree_reader.TreeReader.is_link

        def is_link(reader: tree_reader.TreeReader, path: Path) -> bool:
            if path.name == "sub":
                raise PermissionError(errno.EACCES, "Permission denied", str(path))
            return real_is_link(reader, path)

        with mock.patch.object(tree_reader.TreeReader, "is_link", autospec=True, side_effect=is_link):
            [entry] = self.cited_entries([f"{self.root.as_posix()}/above/repo/locked/sub/../x.md"]).values()
        self.assertIsNone(entry["exists"])
        self.assertIn(memory_audit.UNPLACED, entry["unreadable"])

    def test_a_cited_path_through_as_many_links_as_the_limit_outside_the_trees_is_placed_and_one_more_is_not(
        self,
    ) -> None:
        # Junctions on Windows, symbolic links on Linux and macOS: `c1` leads to `c2` and so on, the last to the
        # repository, so a path through `c1` meets LINK_LIMIT links on its way and is judged by the repository's reader;
        # through `c0`, one more, it is not placed.
        write(self.repo / "docs" / "kept.md", "Kept.\n")
        chain = [self.root / f"c{index}" for index in range(folder_walk.LINK_LIMIT + 1)]
        directory_link(chain[-1], self.repo)
        for link, target in reversed(list(itertools.pairwise(chain))):
            directory_link(link, target)
        root = self.root.as_posix()
        entries = self.cited_entries([f"{root}/c1/docs/kept.md", f"{root}/c0/docs/kept.md"])
        within, beyond = entries[f"{root}/c1/docs/kept.md"], entries[f"{root}/c0/docs/kept.md"]
        self.assertEqual((True, None), (within["exists"], within["unreadable"]))
        self.assertIsNone(beyond["exists"])
        self.assertIn(f"more than {folder_walk.LINK_LIMIT} links", beyond["unreadable"])

    def test_a_place_two_trees_side_by_side_name_has_the_deeper_trees_reader(self) -> None:
        # A junction on Windows, a symbolic link on Linux and macOS: the repository's `l` is a link on the way, so the
        # place names the repository, and its text names the store beside it, deeper below the shared folder: the
        # store's reader judges it, whatever the order of their names.
        store = self.root / "a" / "mem"
        store.mkdir(parents=True)
        directory_link(self.repo / "l", self.root)
        place = self.repo / "l" / ".." / ".." / "a" / "mem" / "x.md"
        reader, placed = memory_audit.cited_place(place, [self.repo, store])
        self.assertEqual((store, place), (reader.tree if reader else None, placed))

    def test_a_cited_path_climbing_out_of_a_store_inside_the_repository_stays_with_the_repositorys_reader(self) -> None:
        # A junction on Windows, a symbolic link on Linux and macOS: `S`, outside both trees, leads into the store,
        # which lies inside the repository; a walk to it passes the repository's own folder first, so a `..` out of the
        # store is still inside the repository, whose reader refuses its `shared`, a link out, with nothing past that
        # link looked at.
        outside = self.elsewhere()
        write(outside / "rule.md", "Rule.\n")
        link = directory_link(self.repo / "shared", outside)
        store = self.repo / "store"
        write(store / "MEMORY.md", "")
        (self.root / "o").mkdir()
        directory_link(self.root / "o" / "S", store)
        cited = f"{self.root.as_posix()}/o/S/../shared/rule.md"
        write(store / "paths.md", memory("paths", f"Read `{cited}`."))
        with looks_past([link], outside) as looked:
            [entry] = self.by_file(memory_audit.audit(store, self.repo))["paths.md"]["cited_paths"]
        self.assertEqual([], looked)
        self.assertIsNone(entry["exists"])
        self.assertTrue(entry["unreadable"])

    @LINKABLE
    def test_a_cited_path_through_a_link_whose_own_text_climbs_out_of_the_store_is_judged_there_too(self) -> None:
        # `T`'s `..` is in its own text, so both readings agree and the repository's reader judges the path.
        outside = self.elsewhere()
        write(outside / "rule.md", "Rule.\n")
        link = directory_link(self.repo / "shared", outside)
        store = self.repo / "store"
        write(store / "MEMORY.md", "")
        (self.root / "o").mkdir()
        (self.root / "o" / "T").symlink_to("../repo/store/..", target_is_directory=True)
        cited = f"{self.root.as_posix()}/o/T/shared/rule.md"
        write(store / "paths.md", memory("paths", f"Read `{cited}`."))
        with looks_past([link], outside) as looked:
            [entry] = self.by_file(memory_audit.audit(store, self.repo))["paths.md"]["cited_paths"]
        self.assertEqual([], looked)
        self.assertIsNone(entry["exists"])
        self.assertIn("outside the examined tree", entry["unreadable"])

    def test_a_reparse_point_outside_the_trees_whose_text_windows_does_not_read_leaves_a_cited_path_unplaced(
        self,
    ) -> None:
        # Windows's os.readlink reads only a symbolic link or a mount point and raises ValueError for any other reparse
        # point, such as an app execution alias or a WSL link: where it leads cannot be told, so the path is not
        # looked up, and the audit goes on.
        directory_link(self.root / "alias", self.root)
        real_readlink = os.readlink

        def readlink(path: Any, *rest: Any, **options: Any) -> Any:
            if Path(path) == self.root / "alias":
                raise ValueError("not a symbolic link")
            return real_readlink(path, *rest, **options)

        with mock.patch.object(os, "readlink", side_effect=readlink):
            [entry] = self.cited_entries([f"{self.root.as_posix()}/alias/x.md"]).values()
        self.assertIsNone(entry["exists"])
        self.assertIn(memory_audit.UNPLACED, entry["unreadable"])
        self.assertIn("not a symbolic link", entry["unreadable"])

    @LINKABLE
    def test_a_cited_path_through_a_loop_of_links_outside_the_trees_is_unplaced(self) -> None:
        (self.root / "loop").symlink_to("loop")
        [entry] = self.cited_entries([f"{self.root.as_posix()}/loop/rule.md"]).values()
        self.assertIsNone(entry["exists"])
        self.assertIn(f"more than {folder_walk.LINK_LIMIT} links", entry["unreadable"])

    def test_a_cited_path_whose_link_or_name_outside_the_trees_cannot_be_read_is_unreadable(self) -> None:
        # A junction on Windows, a symbolic link on Linux and macOS: a link outside both trees whose text cannot be
        # read, or a name whose own metadata cannot be, leaves where the path leads unknown, so it is not looked up.
        directory_link(self.root / "above", self.root)
        (self.root / "dim").mkdir()
        cited = [f"{self.root.as_posix()}/above/repo/x.md", f"{self.root.as_posix()}/dim/x.md"]
        real_readlink = os.readlink

        def readlink(path: Any, *rest: Any, **options: Any) -> Any:
            if Path(path) == self.root / "above":
                raise PermissionError(errno.EACCES, "Permission denied", str(path))
            return real_readlink(path, *rest, **options)

        with (
            mock.patch.object(os, "readlink", side_effect=readlink),
            stat_failing_at(self.root / "dim"),
        ):
            entries = self.cited_entries(cited)
        self.assertEqual(
            dict.fromkeys(cited, (None, "Permission denied")),
            {path: (entry["exists"], entry["unreadable"]) for path, entry in entries.items()},
        )

    def test_a_tree_the_file_system_gives_no_file_number_leaves_a_path_on_its_device_unplaced(self) -> None:
        # Where the file system gives a folder no file number, a cited path cannot be told to reach the tree by
        # another spelling, so a path through a name on the tree's device is not looked up; one whose text names a
        # tree is still judged by its reader.
        write(self.root / "else" / "x.md", "Here.\n")
        write(self.repo / "docs" / "kept.md", "Kept.\n")
        real_status = tree_reader.TreeReader.status

        def status(reader: tree_reader.TreeReader, path: Path) -> os.stat_result:
            found = real_status(reader, path)
            return os.stat_result((found.st_mode, 0, found.st_dev, *tuple(found)[3:]))

        with mock.patch.object(tree_reader.TreeReader, "status", autospec=True, side_effect=status):
            entries = self.cited_entries([f"{self.root.as_posix()}/else/x.md", "docs/kept.md"])
        self.assertIsNone(entries[f"{self.root.as_posix()}/else/x.md"]["exists"])
        self.assertEqual(
            "it cannot be placed inside or outside the repository and the memory store: the file system gives "
            f"{self.repo} no file number to compare",
            entries[f"{self.root.as_posix()}/else/x.md"]["unreadable"],
        )
        self.assertEqual((True, None), (entries["docs/kept.md"]["exists"], entries["docs/kept.md"]["unreadable"]))

    @LINKABLE
    def test_a_memory_linked_out_of_the_store_is_unreadable_and_never_followed(self) -> None:
        outside = self.elsewhere()
        write(outside / "kept.md", memory("kept", "Kept body."))
        link = self.memory_dir / "kept.md"
        link.symlink_to(outside / "kept.md")
        write(self.memory_dir / "MEMORY.md", "- [Kept](kept.md) — hook\n")
        with looks_past([link], outside) as looked:
            report = self.run_audit()
        self.assertEqual([], looked, "the link is judged from its own metadata alone")
        self.assertEqual([], report["memories"])
        self.assertEqual([{"file": "kept.md", "reason": "not a regular file"}], report["unreadable"])

    @LINKABLE
    def test_an_index_linked_out_of_the_store_is_refused_unread(self) -> None:
        outside = self.elsewhere()
        write(outside / "MEMORY.md", "- [Kept](kept.md) — hook\n")
        index = self.memory_dir / "MEMORY.md"
        index.symlink_to(outside / "MEMORY.md")
        with looks_past([index], outside) as looked:
            code, stdout, stderr = run_main("audit", "--memory-dir", str(self.memory_dir))
        self.assertEqual([], looked)
        prefix = f"FAILED {self.memory_dir} is not a memory directory: its MEMORY.md cannot be read: "
        self.assertEqual((1, ""), (code, stderr))
        self.assertTrue(stdout.startswith(prefix), stdout)
        self.assertIn("outside the examined tree", stdout)

    def test_overlaps_past_the_limit_are_counted_as_left_out(self) -> None:
        rule = "- Name the object under test after its class, never the generic sut variable name.\n\n"
        write(self.repo / "docs" / "guidelines.md", "# Tests\n\n" + rule * (memory_audit.OVERLAP_LIMIT + 1))
        write(
            self.memory_dir / "sut.md",
            memory("sut", "Never name the object under test sut; derive the variable name from its class."),
        )
        entry = self.by_file(self.run_audit())["sut.md"]
        self.assertEqual(memory_audit.OVERLAP_LIMIT, len(entry["overlaps"]))
        self.assertEqual(1, entry["overlaps_omitted"])

    def test_equal_overlaps_past_the_limit_are_cut_in_one_order_on_every_platform(self) -> None:
        # A separator sorts before a digit in a POSIX path and after it in a Windows one, and after a dash in both, so
        # a path ordered as text puts another folder first on each.
        rule = "- Name the object under test after its class, never the generic sut variable name.\n"
        folders = ("api", "api-two", "api2", "api3")
        user_dir = self.root / "user-config"
        for base in (self.repo / "docs", user_dir / "rules"):
            with self.subTest(base=base.name):
                for folder in folders:
                    write(base / folder / "guidelines.md", rule)
                write(
                    self.memory_dir / "sut.md",
                    memory("sut", "Never name the object under test sut; derive the variable name from its class."),
                )
                entry = self.by_file(self.run_audit(user_dir=user_dir))["sut.md"]
                self.assertEqual(
                    [str(base / folder / "guidelines.md") for folder in folders[:3]],
                    [str(Path(overlap["file"])) for overlap in entry["overlaps"]],
                )
                self.assertEqual(1, entry["overlaps_omitted"])
                shutil.rmtree(base)

    def test_a_memory_too_short_to_overlap_leaves_no_overlap_out(self) -> None:
        rule = "- Name the object under test after its class, never the generic sut variable name.\n\n"
        write(self.repo / "docs" / "guidelines.md", "# Tests\n\n" + rule * (memory_audit.OVERLAP_LIMIT + 1))
        write(self.memory_dir / "short.md", memory("short", "Sut naming."))
        entry = self.by_file(self.run_audit())["short.md"]
        self.assertEqual(([], 0), (entry["overlaps"], entry["overlaps_omitted"]))

    def test_large_unrelated_blocks_do_not_register_as_overlaps(self) -> None:
        glossary = " ".join(f"term{n} means something specific here" for n in range(200))
        write(self.repo / "docs" / "glossary.md", f"{glossary} object test class variable name\n")
        write(
            self.memory_dir / "sut.md",
            memory("sut", "Never name the object under test sut; derive the variable name from its class."),
        )
        self.assertEqual([], self.by_file(self.run_audit())["sut.md"]["overlaps"])

    def test_extra_instruction_files_are_searched(self) -> None:
        instructions = write(
            self.root / "user" / "CLAUDE.md",
            "- Always prefix local branches with the personal namespace followed by a kebab-case description.\n",
        )
        write(
            self.memory_dir / "branch.md",
            memory("branch", "Prefix local branches with the personal namespace and a kebab-case description."),
        )
        overlaps = memory_audit.audit(self.memory_dir, None, [instructions])["memories"][0]["overlaps"]
        self.assertEqual(str(instructions), overlaps[0]["file"])

    def test_all_instruction_and_guidance_destinations_are_searched(self) -> None:
        rule = "Never name the object under test sut; derive the variable name from its class instead."
        destinations = [
            ".claude/rules/testing/naming.md",
            "CLAUDE.local.md",
            ".claude/CLAUDE.md",
            # GitHub surfaces a README, and reads the contributing guide, from the root, .github/, and docs/.
            "README.md",
            ".github/README.md",
            "docs/README.md",
            "CONTRIBUTING.md",
            ".github/CONTRIBUTING.md",
            "docs/CONTRIBUTING.md",
            "src/AGENTS.md",
            ".github/copilot-instructions.md",
        ]
        write(self.memory_dir / "sut.md", memory("sut", rule))
        for relative in destinations:
            with self.subTest(destination=relative):
                write(self.repo / relative, f"- {rule}\n")
                overlaps = self.by_file(self.run_audit())["sut.md"]["overlaps"]
                self.assertTrue(any(Path(o["file"]).as_posix().endswith(relative) for o in overlaps), overlaps)
                (self.repo / relative).unlink()

    def test_an_instruction_file_whose_stat_fails_fails_the_audit_rather_than_losing_its_overlaps(self) -> None:
        rule = "Never name the object under test sut; derive the variable name from its class instead."
        write(self.memory_dir / "sut.md", memory("sut", rule))
        user_dir = self.root / "user-config"
        named = write(self.root / "named" / "CLAUDE.md", f"- {rule}\n")
        # One named on the command line, one a pattern naming one file finds, and one a wildcard pattern finds.
        for path in (
            named,
            write(user_dir / "CLAUDE.md", f"- {rule}\n"),
            write(self.repo / "docs" / "a.md", f"- {rule}\n"),
        ):
            with self.subTest(path=path):
                found = memory_audit.audit(self.memory_dir, self.repo, [named], user_dir=user_dir)
                self.assertIn(str(path), [o["file"] for o in found["memories"][0]["overlaps"]])
                # The repository's reader refuses its file with TreeRefused, an OSError naming the path as `path`.
                with stat_failing_at(path), self.assertRaises(OSError) as raised:
                    memory_audit.audit(self.memory_dir, self.repo, [named], user_dir=user_dir)
                self.assertEqual(str(path), str(getattr(raised.exception, "path", None) or raised.exception.filename))
        write(self.memory_dir / "MEMORY.md", "")
        for path in (named, self.repo / "docs" / "a.md"):
            with self.subTest(path=path), stat_failing_at(path):
                code, stdout, _ = run_main(
                    "audit",
                    "--memory-dir",
                    str(self.memory_dir),
                    "--repo",
                    str(self.repo),
                    "--instructions",
                    str(named),
                )
            self.assertEqual((1, f"FAILED Permission denied: {path}\n"), (code, stdout))

    def test_a_link_inside_the_repository_the_reader_refuses_fails_the_audit_never_passed_over(self) -> None:
        # A junction on Windows, a symbolic link on Linux and macOS, to a folder inside the repository whose name
        # cannot be examined: the reader refuses it, but it does not lead out, so the audit fails naming it rather than
        # passing the instruction file over as one a link leads out to.
        write(self.repo / "locked" / "guides" / "a.md", "- Rule.\n")
        directory_link(self.repo / "docs", self.repo / "locked" / "guides")
        write(self.memory_dir / "MEMORY.md", "")
        with stat_failing_at(self.repo / "locked" / "guides"):
            code, stdout, _ = run_main("audit", "--memory-dir", str(self.memory_dir), "--repo", str(self.repo))
        self.assertEqual(1, code)
        self.assertTrue(stdout.startswith("FAILED "), stdout)
        self.assertIn("Permission denied", stdout)

    @LINKABLE
    def test_an_instruction_file_that_is_a_link_to_itself_fails_the_audit_never_passed_over(self) -> None:
        (self.repo / "CLAUDE.md").symlink_to("CLAUDE.md")
        write(self.memory_dir / "MEMORY.md", "")
        code, stdout, _ = run_main("audit", "--memory-dir", str(self.memory_dir), "--repo", str(self.repo))
        self.assertEqual(1, code)
        self.assertTrue(stdout.startswith("FAILED "), stdout)
        self.assertIn("links lie on the way to it", stdout)

    def test_a_memory_directory_or_repository_holding_dot_dot_is_read_as_the_folder_the_system_opens(self) -> None:
        # `links` leads to a folder beside another store and repository. Linux and macOS follow it before the `..`, so
        # they open those; Windows takes the `..` by name, so it opens the ones beside `links`. Each command reads, and
        # delete deletes from, the store the system opens, and an audit compares it with the repository it opens.
        elsewhere = self.root / "elsewhere"
        (elsewhere / "deep").mkdir(parents=True)
        directory_link(self.root / "links", elsewhere / "deep")
        rule = "Never name the object under test sut; derive the variable name from its class instead."
        for folder, name in ((self.root, "beside"), (elsewhere, "elsewhere")):
            write(folder / "memory" / f"{name}.md", memory(name, rule))
            write(folder / "memory" / "shared.md", memory("shared", "Shared body."))
            write(folder / "memory" / "MEMORY.md", f"- [{name}]({name}.md) — hook\n")
            write(folder / "repo" / "CLAUDE.md", f"{rule} Kept {name}.\n")
        opened, other = ("beside", "elsewhere") if sys.platform == "win32" else ("elsewhere", "beside")
        stores = {"beside": self.root / "memory", "elsewhere": elsewhere / "memory"}
        store = f"{(self.root / 'links').as_posix()}/../memory"
        repo = f"{(self.root / 'links').as_posix()}/../repo"
        output = self.root / "report.json"
        code, stdout, _ = run_main("audit", "--memory-dir", store, "--repo", repo, "--output", str(output))
        self.assertEqual((0, f"REPORT {output}\n"), (code, stdout))
        found = {entry["file"]: entry for entry in json.loads(output.read_text("utf-8"))["memories"]}
        self.assertEqual({f"{opened}.md", "shared.md"}, set(found))
        excerpts = [overlap["excerpt"] for overlap in found[f"{opened}.md"]["overlaps"]]
        self.assertEqual([f"{rule} Kept {opened}."], excerpts)
        code, stdout, _ = run_main("reindex", "--memory-dir", store)
        self.assertEqual(0, code, stdout)
        self.assertIn(f"INDEX_LINE {opened}.md", stdout)
        code, stdout, _ = run_main("delete", "--memory-dir", store, "shared.md")
        self.assertEqual((0, "DELETED shared.md\n"), (code, stdout))
        self.assertFalse((stores[opened] / "shared.md").exists())
        self.assertTrue((stores[other] / "shared.md").exists())

    def test_a_home_holding_dot_dot_gives_the_store_the_system_opens_which_later_commands_open(self) -> None:
        # Linux and macOS follow `links` before the `..`, so they open the home beside where it leads; Windows takes the
        # `..` by name, so it opens the one beside `links`. MEMORY_DIR names that store with no `..` left in it, so a
        # tool that takes a `..` as text opens it too.
        elsewhere = self.root / "elsewhere"
        (elsewhere / "deep").mkdir(parents=True)
        directory_link(self.root / "links", elsewhere / "deep")
        git("-C", str(self.repo), "init", "-q", "-b", "main")
        project = memory_audit.encode_project(str(self.repo))
        for folder, name in ((self.root, "beside"), (elsewhere, "elsewhere")):
            store = folder / "a home" / ".claude" / "projects" / project / "memory"
            write(store / f"{name}.md", memory(name, "Kept body."))
            write(store / "MEMORY.md", f"- [{name}]({name}.md) — hook\n")
        opened = "beside" if sys.platform == "win32" else "elsewhere"
        home = (self.root if sys.platform == "win32" else elsewhere) / "a home"
        spelled = f"{(self.root / 'links').as_posix()}/../a home"
        with mock.patch.dict(os.environ):
            os.environ.pop("CLAUDE_CONFIG_DIR", None)
            code, stdout, _ = run_main("resolve", "--repo", str(self.repo), "--home", spelled)
        self.assertEqual(0, code, stdout)
        lines = stdout.splitlines()
        printed = f"MEMORY_DIR {home / '.claude' / 'projects' / project / 'memory'}"
        self.assertIn(printed, lines)
        self.assertEqual([], [line for line in lines if line.startswith("REFUSED")])
        code, stdout, _ = run_main("reindex", "--memory-dir", printed.removeprefix("MEMORY_DIR "))
        self.assertEqual((0, True), (code, f"INDEX_LINE {opened}.md" in stdout), stdout)

    def test_a_guidance_file_or_a_report_named_with_dot_dot_is_printed_as_the_system_opens_it(self) -> None:
        # The agent reads the report REPORT names and each passage the report names, so neither path keeps a `..`.
        elsewhere = self.root / "elsewhere"
        (elsewhere / "deep").mkdir(parents=True)
        directory_link(self.root / "links", elsewhere / "deep")
        rule = "Never name the object under test sut; derive the variable name from its class instead."
        write(self.memory_dir / "sut.md", memory("sut", rule))
        write(self.memory_dir / "MEMORY.md", "- [sut](sut.md) — hook\n")
        opened = self.root if sys.platform == "win32" else elsewhere
        for folder in (self.root, elsewhere):
            write(folder / "user" / "CLAUDE.md", f"{rule}\n")
            write(folder / "named" / "AGENTS.md", f"{rule}\n")
        spelled = f"{(self.root / 'links').as_posix()}/.."
        arguments = ("--user-dir", f"{spelled}/user", "--instructions", f"{spelled}/named/AGENTS.md")
        code, stdout, _ = run_main(
            "audit", "--memory-dir", str(self.memory_dir), *arguments, "--output", f"{spelled}/report.json"
        )
        self.assertEqual((0, f"REPORT {opened / 'report.json'}\n"), (code, stdout))
        (entry,) = json.loads((opened / "report.json").read_text("utf-8"))["memories"]
        named = {str(opened / "user" / "CLAUDE.md"), str(opened / "named" / "AGENTS.md")}
        self.assertEqual(named, {str(Path(overlap["file"])) for overlap in entry["overlaps"]})

    def test_a_relative_memory_directory_or_repository_holding_dot_dot_is_joined_to_the_working_directory(
        self,
    ) -> None:
        # The system opens a relative path from the process's working directory, which on Linux and macOS has followed
        # the link a shell came through, so `../memory` from `links` reads the decoy store beside where `links` leads,
        # as `ls ../memory` does there, not the store beside `links` that `cd ../memory` reaches by $PWD. Windows keeps
        # the junction in the working directory and takes the `..` by name.
        write(self.memory_dir / "kept.md", memory("kept", "Kept body."))
        write(self.memory_dir / "MEMORY.md", "- [Kept](kept.md) — hook\n")
        elsewhere = self.root / "elsewhere"
        write(elsewhere / "memory" / "decoy.md", memory("decoy", "Decoy body."))
        write(elsewhere / "memory" / "MEMORY.md", "- [Decoy](decoy.md) — hook\n")
        (elsewhere / "repo").mkdir()
        (elsewhere / "deep").mkdir()
        links = directory_link(self.root / "links", elsewhere / "deep")
        output = self.root / "report.json"
        with mock.patch.dict(os.environ, {"PWD": str(links)}), chdir(links):
            keeps_link = Path.cwd() == links
            code, stdout, _ = run_main(
                "audit", "--memory-dir", "../memory", "--repo", "../repo", "--output", str(output)
            )
        self.assertEqual((0, f"REPORT {output}\n"), (code, stdout))
        read = [entry["file"] for entry in json.loads(output.read_text("utf-8"))["memories"]]
        self.assertEqual(["kept.md"] if keeps_link else ["decoy.md"], read)

    def test_an_instruction_file_that_cannot_be_read_fails_the_audit_rather_than_losing_its_overlaps(self) -> None:
        rule = "Never name the object under test sut; derive the variable name from its class instead."
        write(self.memory_dir / "sut.md", memory("sut", rule))
        write(self.memory_dir / "MEMORY.md", "")
        named = write(self.root / "named" / "CLAUDE.md", f"- {rule}\n")
        report = self.root / "report.json"
        real = Path.read_text

        def read_text(path: Path, *arguments: Any, **keywords: Any) -> str:
            if path == named:
                raise PermissionError(13, "Permission denied", str(path))
            return real(path, *arguments, **keywords)

        with mock.patch.object(Path, "read_text", read_text):
            code, stdout, _ = run_main(
                "audit", "--memory-dir", str(self.memory_dir), "--instructions", str(named), "--output", str(report)
            )
        self.assertEqual((1, f"FAILED Permission denied: {named}\n"), (code, stdout))
        self.assertFalse(report.exists(), "a failed audit writes no report")

    def instruction_file_not_found(self, named: Path, intended: Path, report: Path) -> None:
        """The audit given `intended` and `named` fails naming `named` as not found, and writes no report."""
        code, stdout, _ = run_main(
            "audit",
            "--memory-dir",
            str(self.memory_dir),
            "--instructions",
            str(intended),
            "--instructions",
            str(named),
            "--output",
            str(report),
        )
        self.assertEqual((1, f"FAILED instruction file not found: {named}\n"), (code, stdout))
        self.assertFalse(report.exists(), "a failed audit writes no report")

    @LINKABLE
    def test_an_instruction_file_that_is_a_link_to_nothing_fails_the_audit_naming_it(self) -> None:
        write(self.memory_dir / "MEMORY.md", "")
        intended = write(self.root / "named" / "CLAUDE.md", "- A rule.\n")
        nothing = self.root / "named" / "nothing.md"
        nothing.symlink_to(self.root / "named" / "gone.md")
        self.instruction_file_not_found(nothing, intended, self.root / "report.json")

    def test_an_instruction_file_with_nothing_there_fails_the_audit_naming_it(self) -> None:
        # A file the user names is one they expect the audit to read; measured as no file, every rule it holds would
        # read as having no home yet.
        rule = "Never name the object under test sut; derive the variable name from its class instead."
        write(self.memory_dir / "sut.md", memory("sut", rule))
        write(self.memory_dir / "MEMORY.md", "")
        intended = write(self.root / "named" / "CLAUDE.md", f"- {rule}\n")
        report = self.root / "report.json"
        self.instruction_file_not_found(self.root / "named" / "CLAUDE.mdd", intended, report)
        code, stdout, _ = run_main(
            "audit", "--memory-dir", str(self.memory_dir), "--instructions", str(intended), "--output", str(report)
        )
        self.assertEqual((0, f"REPORT {report}\n"), (code, stdout))
        overlaps = json.loads(report.read_text("utf-8"))["memories"][0]["overlaps"]
        self.assertEqual([str(intended)], [overlap["file"] for overlap in overlaps], "the named file is measured")

    def test_a_named_repo_or_user_dir_that_is_no_folder_fails_the_audit(self) -> None:
        # A mistyped root read as a root holding nothing would report no overlaps and every cited path missing.
        write(self.memory_dir / "sut.md", memory("sut", "See `docs/guide.md`."))
        write(self.memory_dir / "MEMORY.md", "")
        user_dir = self.root / "user-config"
        user_dir.mkdir()
        missing = self.root / "no root"
        a_file = write(self.root / "a file", "")
        cases = {
            "a missing repo": (("--repo", str(missing)), f"FAILED repository not found: {missing}"),
            "a missing user dir": (("--user-dir", str(missing)), f"FAILED user directory not found: {missing}"),
            "a repo that is a file": (("--repo", str(a_file)), f"FAILED repository {a_file} is not a folder"),
            "a user dir that is a file": (
                ("--user-dir", str(a_file)),
                f"FAILED user directory {a_file} is not a folder",
            ),
        }
        report = self.root / "report.json"
        for name, (option, line) in cases.items():
            with self.subTest(name):
                arguments = ("--repo", str(self.repo), "--user-dir", str(user_dir), *option)
                code, stdout, _ = run_main(
                    "audit", "--memory-dir", str(self.memory_dir), *arguments, "--output", str(report)
                )
                self.assertEqual((1, f"{line}\n"), (code, stdout))
                self.assertFalse(report.exists(), "a failed audit writes no report")
        code, stdout, _ = run_main(
            "audit",
            "--memory-dir",
            str(self.memory_dir),
            "--repo",
            str(self.repo),
            "--user-dir",
            str(user_dir),
            "--output",
            str(report),
        )
        self.assertEqual((0, f"REPORT {report}\n"), (code, stdout), "present folders still pass")

    def test_a_missing_default_user_dir_stays_optional(self) -> None:
        write(self.memory_dir / "sut.md", memory("sut", "Kept body."))
        write(self.memory_dir / "MEMORY.md", "")
        report = self.root / "report.json"
        config = self.root / "no config"
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(config)}):
            code, stdout, _ = run_main(
                "audit", "--memory-dir", str(self.memory_dir), "--repo", str(self.repo), "--output", str(report)
            )
        self.assertFalse(config.exists())
        self.assertEqual((0, f"REPORT {report}\n"), (code, stdout))

    def test_an_instruction_file_whose_stat_fails_fails_the_audit_rather_than_reading_as_missing(self) -> None:
        write(self.memory_dir / "sut.md", memory("sut", "Kept body."))
        write(self.memory_dir / "MEMORY.md", "")
        named = self.root / "named" / "CLAUDE.md"
        real = Path.stat

        def stat(path: Path, *arguments: Any, **keywords: Any) -> os.stat_result:
            if path == named:
                raise PermissionError(13, "Permission denied", str(path))
            return real(path, *arguments, **keywords)

        with mock.patch.object(Path, "stat", stat), self.assertRaises(PermissionError):
            memory_audit.audit(self.memory_dir, None, [named])

    def test_a_folder_named_like_an_instruction_file_is_passed_over(self) -> None:
        rule = "Never name the object under test sut; derive the variable name from its class instead."
        write(self.memory_dir / "sut.md", memory("sut", rule))
        named, user_dir = self.root / "named.md", self.root / "user-config"
        for folder in (named, user_dir / "CLAUDE.md", self.repo / "docs" / "folder.md"):
            folder.mkdir(parents=True)
        found = memory_audit.audit(self.memory_dir, self.repo, [named], user_dir=user_dir)
        self.assertEqual([], found["memories"][0]["overlaps"])

    def test_user_level_rules_and_skipped_directories(self) -> None:
        rule = "Never name the object under test sut; derive the variable name from its class instead."
        user_dir = self.root / "user-config"
        write(user_dir / "rules" / "preferences.md", f"- {rule}\n")
        write(self.repo / "node_modules" / "pkg" / "README.md", f"- {rule}\n")
        write(self.memory_dir / "sut.md", memory("sut", rule))
        overlaps = memory_audit.audit(self.memory_dir, self.repo, user_dir=user_dir)["memories"][0]["overlaps"]
        self.assertEqual([str(user_dir / "rules" / "preferences.md")], [o["file"] for o in overlaps])

    def test_age_is_measured_from_modification_time(self) -> None:
        path = write(self.memory_dir / "old.md", memory("old", "Old."))
        os.utime(path, (1_000_000, 1_000_000))
        entry = memory_audit.audit(self.memory_dir, now=1_000_000 + 86400 * 3)["memories"][0]
        self.assertEqual(3.0, entry["age_days"])

    def main_output(self, *arguments: str, environment: dict[str, str] | None = None) -> str:
        captured = io.StringIO()
        with (
            redirect_stdout(captured),
            mock.patch.dict(os.environ, environment or {}),
            mock.patch.object(tempfile, "tempdir", str(self.root / "Temporary Files")),
        ):
            (self.root / "Temporary Files").mkdir(exist_ok=True)
            (self.memory_dir / "MEMORY.md").touch()
            self.assertEqual(0, memory_audit.main(["audit", "--memory-dir", str(self.memory_dir), *arguments]))
        return captured.getvalue()

    def test_the_report_lists_the_memories_in_one_order_on_every_platform(self) -> None:
        for name in ("alpha", "local", "Zeta", "local-two"):
            write(self.memory_dir / f"{name}.md", memory(name, "Body."))
        output = self.root / "ordered report.json"
        with comparing_paths_as_windows():
            self.main_output("--output", str(output))
        read = [entry["file"] for entry in json.loads(output.read_text("utf-8"))["memories"]]
        self.assertEqual(["Zeta.md", "alpha.md", "local-two.md", "local.md"], read)

    def test_command_line_writes_the_report_to_a_new_temporary_file(self) -> None:
        write(self.memory_dir / "one.md", memory("one", "Body."))
        first, second = (self.main_output().strip() for _ in range(2))
        for line in (first, second):
            self.assertRegex(line, r"^REPORT \S")
            path = Path(line.removeprefix("REPORT "))
            # The report lies in the temporary directory as private_folder judged it, resolved where it judges one.
            with mock.patch.object(tempfile, "tempdir", str(self.root / "Temporary Files")):
                self.assertEqual(private_folder.temporary_directory(), path.parent)
            report = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(["one.md"], [entry["file"] for entry in report["memories"]])
        self.assertNotEqual(first, second, "a rerun must not overwrite the report the agent is still reading")
        explicit = self.root / "chosen report.json"
        self.assertEqual(f"REPORT {explicit}", self.main_output("--output", str(explicit)).strip())
        self.assertTrue(explicit.is_file())

    def test_an_output_inside_a_skills_directory_is_refused_before_writing(self) -> None:
        write(self.memory_dir / "one.md", memory("one", "Body."))
        skills_root = Path(memory_audit.__file__).resolve().parents[2]
        home = self.root / "home"
        targets = [
            skills_root / "curate-agent-memory" / "report.json",  # beside SKILL.md
            skills_root / "review-prs" / "report.json",
            home / ".claude" / "skills" / "curate-agent-memory" / "report.json",
            home / ".agents" / "skills" / "curate-agent-memory" / "report.json",
        ]
        with mock.patch.object(Path, "home", return_value=home):
            for target in targets:
                self.addCleanup(target.unlink, missing_ok=True)  # if a regression wrote it
                target.parent.mkdir(parents=True, exist_ok=True)
                with self.subTest(target=target):
                    code, stdout, stderr = run_main(
                        "audit", "--memory-dir", str(self.memory_dir), "--output", str(target)
                    )
                    self.assertEqual((1, ""), (code, stderr))
                    self.assertTrue(stdout.startswith(f"FAILED {target} is inside the skills directory "), stdout)
                    self.assertEqual(1, len(stdout.splitlines()), stdout)
                    self.assertFalse(target.exists())

    @unittest.skipIf(sys.platform == "win32", "a link loop, which test_path_containment reads there for every caller")
    def test_an_output_through_a_symbolic_link_loop_is_a_failed_line(self) -> None:
        write(self.memory_dir / "MEMORY.md", "")
        write(self.memory_dir / "one.md", memory("one", "Body."))
        loop = self.root / "loop"
        loop.symlink_to(loop)
        target = loop / "report.json"
        code, stdout, stderr = run_main("audit", "--memory-dir", str(self.memory_dir), "--output", str(target))
        self.assertEqual(
            (1, f"FAILED cannot write {target}: Too many levels of symbolic links\n", ""), (code, stdout, stderr)
        )

    @unittest.skipIf(sys.platform == "win32", "Windows mode bits say nothing about who may write a folder")
    def test_a_default_report_in_a_temporary_directory_another_account_could_rename_is_a_failed_line(self) -> None:
        write(self.memory_dir / "MEMORY.md", "")
        write(self.memory_dir / "one.md", memory("one", "Body."))
        shared = Path(os.path.realpath(self.root)) / "shared"
        own = shared / "u" / "tmp"
        own.mkdir(parents=True)
        shared.chmod(0o777)
        try:
            with mock.patch.object(tempfile, "tempdir", str(own)):
                code, stdout, stderr = run_main("audit", "--memory-dir", str(self.memory_dir))
        finally:
            shared.chmod(0o755)
        self.assertEqual(
            (
                1,
                f"FAILED the audit report cannot be written: a folder made in the temporary directory {own} could be "
                f"replaced by another account: its ancestor {shared} can be written by users other than its owner and "
                "is not sticky (mode 777); set TMPDIR to a folder of this user's own below folders no other account "
                "can write\n",
                "",
            ),
            (code, stdout, stderr),
        )
        self.assertEqual([], list(own.iterdir()), "no report was made there")

    def test_an_unwritable_output_is_a_failed_line(self) -> None:
        write(self.memory_dir / "MEMORY.md", "")
        write(self.memory_dir / "one.md", memory("one", "Body."))
        target = self.root / "no such folder" / "report.json"
        code, stdout, stderr = run_main("audit", "--memory-dir", str(self.memory_dir), "--output", str(target))
        self.assertEqual((1, ""), (code, stderr))
        self.assertRegex(stdout, rf"\AFAILED cannot write {re.escape(str(target))}: [^\n]+\n\Z")
        # audit makes no folder, though the create it writes through would.
        self.assertFalse(target.parent.exists())

    def test_an_output_whose_folder_is_a_file_is_a_failed_line_and_never_read_as_already_there(self) -> None:
        # The create's folder step reads a file in the folder's place as an entry there, which is no report.
        write(self.memory_dir / "MEMORY.md", "")
        folder = write(self.root / "a file", "kept\n")
        target = folder / "report.json"
        self.assertEqual(
            (1, f"FAILED cannot write {target}: {os.strerror(errno.ENOTDIR)}\n", ""),
            run_main("audit", "--memory-dir", str(self.memory_dir), "--output", str(target)),
        )
        self.assertEqual("kept\n", folder.read_text(encoding="utf-8"))

    def test_the_report_is_two_space_indented_in_its_keys_order_escaped_past_ascii(self) -> None:
        # The agent and the person it reports to read the file as text, so its bytes are fixed.
        write(self.memory_dir / "MEMORY.md", "")
        write(self.memory_dir / "one.md", memory("one", "Body."))
        target = self.root / "report.json"
        instructions = self.root / "CLAUDE.md"
        write(instructions, "- A rule.\n")
        with mock.patch.object(memory_audit, "audit", return_value={"name": "café", "counts": [1]}) as audited:
            code, _, _ = run_main(
                "audit",
                "--memory-dir",
                str(self.memory_dir),
                "--repo",
                str(self.root),
                "--instructions",
                str(instructions),
                "--output",
                str(target),
            )
        self.assertEqual(0, code)
        # The report is the audit of the memory directory, the repository, and the instruction files it was given.
        self.assertEqual((self.memory_dir, self.root, [instructions]), audited.call_args.args)
        # Written as UTF-8 bytes, so each line ends in \n on every platform.
        self.assertEqual(b'{\n  "name": "caf\\u00e9",\n  "counts": [\n    1\n  ]\n}\n', target.read_bytes())

    def test_a_report_json_cannot_hold_is_refused_by_name_before_the_output_exists(self) -> None:
        write(self.memory_dir / "MEMORY.md", "")
        write(self.memory_dir / "one.md", memory("one", "Body."))
        target = self.root / "report.json"
        # A memory's text or a path may hold a lone surrogate, which no UTF-8 file can hold.
        for value, refusal in (
            (float("nan"), "the value holds NaN or an infinity, which JSON does not define"),
            ("\udc80", "the value holds a lone surrogate U+DC80, which UTF-8 cannot encode"),
        ):
            with self.subTest(refusal=refusal), mock.patch.object(memory_audit, "audit", return_value={"x": value}):
                self.assertEqual(
                    (1, f"FAILED the audit report cannot be written: {refusal}\n", ""),
                    run_main("audit", "--memory-dir", str(self.memory_dir), "--output", str(target)),
                )
            self.assertFalse(target.exists())

    def test_an_existing_output_is_refused_and_left_alone(self) -> None:
        write(self.memory_dir / "MEMORY.md", "- [one](one.md) — one\n")
        write(self.memory_dir / "one.md", memory("one", "Body."))
        write(self.root / "CLAUDE.md", "- A rule.\n")
        for target in (self.memory_dir / "one.md", self.memory_dir / "MEMORY.md", self.root / "CLAUDE.md"):
            before = target.read_bytes()
            with self.subTest(target=target.name):
                self.assertEqual(
                    (
                        1,
                        f"FAILED {target} already exists, and audit never replaces a file; omit --output to write a "
                        "new temporary file\n",
                        "",
                    ),
                    run_main("audit", "--memory-dir", str(self.memory_dir), "--output", str(target)),
                )
                self.assertEqual(before, target.read_bytes())

    def test_an_output_a_line_cannot_print_as_it_is_is_refused_before_writing(self) -> None:
        # The REPORT line prints the path the agent reads the report from, so one the line would change names another
        # file: it is refused before anything is written.
        write(self.memory_dir / "MEMORY.md", "")
        cases = [
            ("zero" + chr(0x200D) + "width.json", UNPRINTABLE),
            ("hangul" + chr(0x3164) + "filler.json", UNPRINTABLE),
            ("line" + chr(10) + "break.json", "holds a line break"),
        ]
        if sys.platform != "win32":  # Windows names no file that ends in a space.
            cases.append(("trailing.json ", UNPRINTABLE))
        for name, reason in cases:
            target = self.root / "out" / name
            with self.subTest(name=ascii(name)):
                self.assertEqual(
                    (
                        1,
                        f"FAILED {flat_text(repr(str(target)))} {reason}; omit --output to write a new temporary"
                        " file\n",
                        "",
                    ),
                    run_main("audit", "--memory-dir", str(self.memory_dir), "--output", str(target)),
                )
                self.assertFalse(target.parent.exists())

    def test_an_output_inside_a_memory_store_is_refused_before_writing(self) -> None:
        write(self.memory_dir / "MEMORY.md", "")
        config = self.root / "config"
        projects = config / "projects"
        for target, inside in (
            (self.memory_dir / "report.json", f"the memory directory {self.memory_dir}"),
            (projects / "C--other" / "memory" / "report.json", f"Claude Code's projects folder {projects}"),
        ):
            target.parent.mkdir(parents=True, exist_ok=True)
            with self.subTest(target=target), mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(config)}):
                self.assertEqual(
                    (1, f"FAILED {target} is inside {inside}; omit --output to write a new temporary file\n", ""),
                    run_main("audit", "--memory-dir", str(self.memory_dir), "--output", str(target)),
                )
                self.assertFalse(target.exists())

    def test_an_output_that_appears_after_the_check_is_never_replaced(self) -> None:
        write(self.memory_dir / "MEMORY.md", "")
        target = write(self.root / "late.json", "kept\n")
        with mock.patch.object(memory_audit, "output_refusal", return_value=None):
            self.assertEqual(
                (1, f"FAILED {target} already exists, and audit never replaces a file\n", ""),
                run_main("audit", "--memory-dir", str(self.memory_dir), "--output", str(target)),
            )
        self.assertEqual("kept\n", target.read_text(encoding="utf-8"))
        self.assertEqual(sorted(["late.json", "memory", "repo"]), sorted(item.name for item in self.root.iterdir()))

    @LINKABLE
    def test_a_dangling_link_at_the_output_is_never_replaced_or_followed(self) -> None:
        write(self.memory_dir / "MEMORY.md", "")
        out = self.root / "out"
        out.mkdir()
        target = out / "report.json"
        target.symlink_to(self.root / "nowhere.json")
        refusals = (
            (nullcontext(), "; omit --output to write a new temporary file"),
            (mock.patch.object(memory_audit, "output_refusal", return_value=None), ""),
        )
        for refusal, remedy in refusals:
            with self.subTest(checked=not remedy), refusal:
                self.assertEqual(
                    (1, f"FAILED {target} already exists, and audit never replaces a file{remedy}\n", ""),
                    run_main("audit", "--memory-dir", str(self.memory_dir), "--output", str(target)),
                )
            self.assertEqual(self.root / "nowhere.json", without_extended_prefix(target.readlink()))
            self.assertEqual(["report.json"], [item.name for item in out.iterdir()])
            self.assertFalse((self.root / "nowhere.json").exists())

    def test_entries_that_are_no_regular_file_are_unreadable_and_the_rest_are_audited(self) -> None:
        write(self.memory_dir / "MEMORY.md", "- [a](a.md) — a\n- [gone](dangling.md) — gone\n")
        write(self.memory_dir / "a.md", memory("a", "Body of a."))
        write(self.memory_dir / "locked.md", memory("locked", "Locked."))
        (self.memory_dir / "sub.md").mkdir()
        write(self.root / "target" / "inner.md", memory("inner", "Inner."))
        directory_link(self.memory_dir / "linked.md", self.root / "target")
        (self.root / "vanished").mkdir()
        directory_link(self.memory_dir / "dangling.md", self.root / "vanished")
        (self.root / "vanished").rmdir()
        code, stdout, stderr = run_main("audit", "--memory-dir", str(self.memory_dir), "--output", str(self.root / "r"))
        self.assertEqual((0, f"REPORT {self.root / 'r'}\n", ""), (code, stdout, stderr))
        report = json.loads((self.root / "r").read_text(encoding="utf-8"))
        self.assertEqual(["a.md", "locked.md"], [entry["file"] for entry in report["memories"]])
        not_regular = [
            {"file": name, "reason": "not a regular file"} for name in ("dangling.md", "linked.md", "sub.md")
        ]
        self.assertEqual(not_regular, report["unreadable"])
        self.assertEqual([], report["index"]["missing_files"], "a dangling link is there, just not a memory")
        original = Path.open

        def opened(path: Path, *arguments: object, **options: object) -> object:
            if path.name == "locked.md":
                raise PermissionError(13, "Access is denied", str(path))
            return original(path, *arguments, **options)  # type: ignore[call-overload]  # forwards open's own options

        # The tree reader reads a memory through Path.open, within its bound.
        with mock.patch.object(Path, "open", autospec=True, side_effect=opened):
            result = self.run_audit()
        self.assertEqual(["a.md"], [entry["file"] for entry in result["memories"]])
        self.assertEqual(
            sorted([*not_regular, {"file": "locked.md", "reason": "Access is denied"}], key=lambda e: e["file"]),
            result["unreadable"],
        )

    def test_command_line_searches_the_claude_config_directory_by_default(self) -> None:
        rule = "Never name the object under test sut; derive the variable name from its class instead."
        write(self.memory_dir / "sut.md", memory("sut", rule))
        config = self.root / "Config Dir"
        write(config / "CLAUDE.md", f"- {rule}\n")
        home = self.root / "home"
        write(home / ".claude" / "rules" / "style.md", f"- {rule}\n")
        explicit = self.root / "explicit"
        write(explicit / "CLAUDE.md", f"- {rule}\n")
        cases = (
            ({"CLAUDE_CONFIG_DIR": str(config)}, (), config / "CLAUDE.md"),
            ({"CLAUDE_CONFIG_DIR": ""}, (), home / ".claude" / "rules" / "style.md"),
            ({"CLAUDE_CONFIG_DIR": str(config)}, ("--user-dir", str(explicit)), explicit / "CLAUDE.md"),
        )
        for environment, arguments, expected in cases:
            with (
                self.subTest(environment=environment, arguments=arguments),
                mock.patch.object(Path, "home", return_value=home),
            ):
                line = self.main_output(*arguments, environment=environment).strip()
                report = json.loads(Path(line.removeprefix("REPORT ")).read_text(encoding="utf-8"))
                self.assertEqual([str(expected)], [o["file"] for o in report["memories"][0]["overlaps"]])

    def test_a_config_directory_that_is_not_an_absolute_path_fails_an_audit_that_reads_it(self) -> None:
        # Before, the audit read the folder it names relative to its own working directory.
        (self.memory_dir / "MEMORY.md").touch()
        explicit = self.root / "explicit"
        explicit.mkdir()
        output = self.root / "report.json"
        for value in RELATIVE_VALUES:
            for arguments in ((), ("--output", str(output)), ("--user-dir", str(explicit), "--output", str(output))):
                with self.subTest(value=value, arguments=arguments), mock.patch.dict(os.environ, {CONFIG: value}):
                    code, stdout, stderr = run_main("audit", "--memory-dir", str(self.memory_dir), *arguments)
                    self.assertEqual((1, config_refusal(value), ""), (code, stdout, stderr))
                    self.assertFalse(output.exists())
        # An audit given its configuration directory and no report file reads nothing CLAUDE_CONFIG_DIR names.
        with mock.patch.dict(os.environ, {CONFIG: "relative config"}):
            self.assertTrue(self.main_output("--user-dir", str(explicit)).startswith("REPORT "))


def tracked_descriptors(folder: Path) -> tuple[dict[int, int], Callable[..., tuple[int, str]]]:
    """A record of the descriptors tempfile.mkstemp opens in `folder`, where atomic_file writes a report's copy, each
    with the calls made on it so far, and the mkstemp that records them."""
    real_mkstemp = tempfile.mkstemp
    calls: dict[int, int] = {}

    def mkstemp(*arguments: Any, **options: Any) -> tuple[int, str]:
        descriptor, name = real_mkstemp(*arguments, **options)
        if Path(name).parent.resolve() == folder.resolve():
            calls[descriptor] = 0
        return descriptor, name

    return calls, mkstemp


@contextmanager
def failing_write(folder: Path) -> Iterator[None]:
    """A write into a new file in `folder` lands its first bytes and then fails, as a disk that fills part way does."""
    calls, mkstemp = tracked_descriptors(folder)
    real_write = os.write

    def write(descriptor: int, data: Any) -> int:
        if descriptor not in calls:
            return real_write(descriptor, data)
        calls[descriptor] += 1
        if calls[descriptor] > 1:
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        return real_write(descriptor, bytes(data[:3]))

    with mock.patch.object(tempfile, "mkstemp", mkstemp), mock.patch.object(os, "write", write):
        yield


@contextmanager
def failing_close(folder: Path) -> Iterator[None]:
    """The close of a new file in `folder`, once the whole report is written, fails, as a network share that reports
    a failed flush at the close does; the descriptor is closed all the same."""
    calls, mkstemp = tracked_descriptors(folder)
    real_close = os.close

    def close(descriptor: int) -> None:
        real_close(descriptor)
        if descriptor in calls:
            raise OSError(errno.EIO, os.strerror(errno.EIO))

    with mock.patch.object(tempfile, "mkstemp", mkstemp), mock.patch.object(os, "close", close):
        yield


@contextmanager
def unremovable_copies(folder: Path) -> Iterator[None]:
    """A copy atomic_file made in `folder`, a dot file, cannot be removed, as a folder that refuses deletions does."""
    real_unlink = Path.unlink

    def unlink(path: Path, missing_ok: bool = False) -> None:
        if path.parent.resolve() == folder.resolve() and path.name.startswith("."):
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(path))
        real_unlink(path, missing_ok=missing_ok)

    with mock.patch.object(Path, "unlink", autospec=True, side_effect=unlink):
        yield


@contextmanager
def refused_link(folder: Path) -> Iterator[None]:
    """A hard link into `folder` is refused with EPERM, as a file system without hard links, such as FAT or exFAT,
    refuses one even where nothing is at its target."""
    real_link = os.link

    def link(source: Any, target: Any, *arguments: Any, **options: Any) -> None:
        if Path(target).parent.resolve() == folder.resolve():
            raise OSError(errno.EPERM, os.strerror(errno.EPERM), str(source), str(target))
        real_link(source, target, *arguments, **options)

    with mock.patch.object(os, "link", link):
        yield


class ReportWriteTests(unittest.TestCase):
    """The report is made whole or not at all: a write that fails part way leaves no report and no copy beside it,
    so the next audit writes it, and a copy left beside a report that is made is named."""

    @override
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(os.path.realpath(self._temporary.name))
        self.memory_dir = self.root / "memory"
        write(self.memory_dir / "MEMORY.md", "- [one](one.md) — one\n")
        write(self.memory_dir / "one.md", memory("one", "Body."))
        self.out = self.root / "out"
        self.out.mkdir()
        self.target = self.out / "report.json"
        self.temporary = self.root / "Temporary Files"
        self.temporary.mkdir()

    @override
    def tearDown(self) -> None:
        self._temporary.cleanup()

    def audit(self, *arguments: str) -> tuple[int, str, str]:
        with mock.patch.object(tempfile, "tempdir", str(self.temporary)):
            return run_main("audit", "--memory-dir", str(self.memory_dir), *arguments)

    def assert_report(self, path: Path) -> None:
        data = path.read_bytes()
        self.assertTrue(data.endswith(b"}\n"), data[-20:])
        self.assertEqual(["one.md"], [entry["file"] for entry in json.loads(data)["memories"]])

    def failures(self) -> tuple[tuple[str, Callable[[Path], Any], str], ...]:
        return (
            ("write", failing_write, os.strerror(errno.ENOSPC)),
            ("close", failing_close, os.strerror(errno.EIO)),
        )

    def test_an_output_whose_write_fails_part_way_leaves_nothing_and_the_next_audit_writes_it(self) -> None:
        for side, failure, why in self.failures():
            with self.subTest(side=side):
                with failure(self.out):
                    code, stdout, stderr = self.audit("--output", str(self.target))
                self.assertEqual((1, f"FAILED cannot write {self.target}: {why}\n", ""), (code, stdout, stderr))
                self.assertEqual([], list(self.out.iterdir()), "no report and no copy is left")
                self.assertEqual((0, f"REPORT {self.target}\n", ""), self.audit("--output", str(self.target)))
                self.assert_report(self.target)
                self.assertEqual(["report.json"], [item.name for item in self.out.iterdir()])
                self.target.unlink()

    def test_a_default_report_whose_write_fails_part_way_leaves_nothing_and_the_next_audit_writes_one(self) -> None:
        for side, failure, why in self.failures():
            with self.subTest(side=side):
                with failure(self.temporary):
                    code, stdout, stderr = self.audit()
                self.assertEqual((1, f"FAILED the audit report cannot be written: {why}\n", ""), (code, stdout, stderr))
                self.assertEqual([], list(self.temporary.iterdir()), "no report and no copy is left")
                code, stdout, stderr = self.audit()
                self.assertEqual((0, ""), (code, stderr))
                report = Path(stdout.removeprefix("REPORT ").removesuffix("\n"))
                self.assertEqual([report], list(self.temporary.iterdir()))
                self.assert_report(report)
                report.unlink()

    @unittest.skipIf(sys.platform == "win32", "Windows keeps no permission bits but read-only")
    def test_the_report_is_its_owners_alone_to_read_and_write(self) -> None:
        # Holds on Linux and macOS: the report holds the memories' text, so it is private wherever it is written.
        self.assertEqual(0, self.audit("--output", str(self.target))[0])
        code, stdout, _ = self.audit()
        self.assertEqual(0, code)
        for report in (self.target, Path(stdout.removeprefix("REPORT ").removesuffix("\n"))):
            with self.subTest(report=report):
                self.assertEqual(0o600, stat.S_IMODE(report.stat().st_mode))

    def test_a_copy_left_beside_a_report_that_is_made_is_named_and_the_report_is_whole(self) -> None:
        for folder, arguments in ((self.out, ("--output", str(self.target))), (self.temporary, ())):
            with self.subTest(folder=folder.name):
                with unremovable_copies(folder):
                    code, stdout, stderr = self.audit(*arguments)
                (copy,) = [item for item in folder.iterdir() if item.name.startswith(".")]
                (report,) = [item for item in folder.iterdir() if not item.name.startswith(".")]
                self.assert_report(report)
                removal = PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(copy))
                made = f"{report} is made, but {copy}, its copy beside it, cannot be removed: {removal}"
                self.assertEqual((1, f"FAILED the audit report {made}\n", ""), (code, stdout, stderr))
                copy.unlink()
                report.unlink()

    def test_an_unfinished_copy_that_cannot_be_removed_is_named_and_no_report_is_made(self) -> None:
        for folder, arguments, failed in (
            (self.out, ("--output", str(self.target)), f"cannot write {self.target}"),
            (self.temporary, (), "the audit report cannot be written"),
        ):
            with self.subTest(folder=folder.name):
                with failing_write(folder), unremovable_copies(folder):
                    code, stdout, stderr = self.audit(*arguments)
                (copy,) = list(folder.iterdir())
                self.assertTrue(copy.name.startswith("."), copy)
                removal = PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(copy))
                left = f"Cannot remove {copy}, the unfinished copy of "
                self.assertEqual((1, ""), (code, stderr))
                self.assertTrue(stdout.startswith(f"FAILED {failed}: {left}"), stdout)
                self.assertTrue(stdout.endswith(f": {removal}\n"), stdout)
                if arguments:
                    self.assertEqual(f"FAILED {failed}: {left}{self.target}: {removal}\n", stdout)
                copy.unlink()

    def test_a_folder_whose_file_system_refuses_hard_links_gets_no_report_and_a_line_naming_the_refusal(self) -> None:
        # The limit atomic_file.create_bytes states: the copy is put in place by a hard link, which FAT or exFAT
        # refuses, so neither a report nor a copy is left, and the line says the file system refused, never that the
        # report already exists.
        refused = f"the file system refused to link the finished copy into place: {os.strerror(errno.EPERM)}"
        for folder, arguments, failed in (
            (self.out, ("--output", str(self.target)), f"cannot write {self.target}"),
            (self.temporary, (), "the audit report cannot be written"),
        ):
            with self.subTest(folder=folder.name):
                with refused_link(folder):
                    self.assertEqual((1, f"FAILED {failed}: {refused}\n", ""), self.audit(*arguments))
                self.assertEqual([], list(folder.iterdir()), "no report and no copy is left")

    def test_a_default_report_takes_the_next_fresh_name_when_one_is_taken(self) -> None:
        taken = write(self.temporary / f"memory-audit-{'a' * 16}.json", "kept\n")
        with mock.patch.object(secrets, "token_hex", side_effect=["a" * 16, "b" * 16]):
            code, stdout, stderr = self.audit()
        fresh = self.temporary / f"memory-audit-{'b' * 16}.json"
        self.assertEqual((0, f"REPORT {fresh}\n", ""), (code, stdout, stderr))
        self.assertEqual("kept\n", taken.read_text(encoding="utf-8"))
        self.assert_report(fresh)
        self.assertEqual(sorted([taken, fresh]), sorted(self.temporary.iterdir()))

    def test_a_default_report_with_no_fresh_name_left_is_a_failed_line(self) -> None:
        taken = write(self.temporary / f"memory-audit-{'a' * 16}.json", "kept\n")
        with mock.patch.object(secrets, "token_hex", return_value="a" * 16) as named:
            code, stdout, stderr = self.audit()
        tries = memory_audit.REPORT_NAME_TRIES
        self.assertEqual(100, tries)
        self.assertEqual(tries, named.call_count)
        self.assertEqual(
            (
                1,
                f"FAILED the audit report cannot be written: no name tried in {self.temporary} was free after {tries} "
                "tries\n",
                "",
            ),
            (code, stdout, stderr),
        )
        self.assertEqual([taken], list(self.temporary.iterdir()))


# The variable naming Claude Code's configuration directory, and values of it that name no absolute path.
CONFIG = "CLAUDE_CONFIG_DIR"
RELATIVE_VALUES = (
    ".",
    "relative config",
    "config/.claude",
    *(("C:config", r"\config") if sys.platform == "win32" else ()),
)


def config_refusal(value: str) -> str:
    return (
        f"FAILED {CONFIG} is {value!r}, which is not an absolute path; set it to the absolute path of the Claude "
        "configuration directory, or unset it\n"
    )


HOME_VARIABLE = "USERPROFILE" if sys.platform == "win32" else "HOME"


def home_refusal(value: str) -> str:
    return (
        f"FAILED {HOME_VARIABLE} is {value!r}, which is not an absolute path; set it to the absolute path of your "
        "home folder\n"
    )


class HomeFolderTests(unittest.TestCase):
    """A home folder that is not an absolute path, which Path.home() takes as given from the variable, is refused by
    every command that reads it, rather than read relative to the working directory."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.memory_dir = self.root / "memory"
        write(self.memory_dir / "MEMORY.md", "")
        self.repo = self.root / "repo"
        self.repo.mkdir()

    def run_with_home(self, home: Path, *arguments: str) -> tuple[int, str, str]:
        with (
            mock.patch.object(Path, "home", return_value=home),
            mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": str(self.root)}),
        ):
            os.environ.pop(CONFIG, None)
            return run_main(*arguments)

    def test_each_command_that_reads_the_home_refuses_one_that_is_not_absolute(self) -> None:
        # Before, each read the folder relative to its working directory.
        commands = (
            ("resolve", "--repo", str(self.repo)),
            ("audit", "--memory-dir", str(self.memory_dir)),
            ("audit", "--memory-dir", str(self.memory_dir), "--output", str(self.root / "report.json")),
            ("skill-source", "demo", "--repo", str(self.repo)),
            # These read the home only for the deployer's skills directories a store may not lie in.
            ("reindex", "--memory-dir", str(self.memory_dir)),
            ("reindex", "--memory-dir", str(self.memory_dir), "--write"),
            ("delete", "--memory-dir", str(self.memory_dir), "kept.md"),
        )
        write(self.memory_dir / "kept.md", memory("kept", "A memory delete must not remove."))
        index = (self.memory_dir / "MEMORY.md").read_bytes()
        for arguments in commands:
            with self.subTest(arguments=arguments):
                result = self.run_with_home(Path("relative home"), *arguments)
                self.assertEqual((1, home_refusal("relative home"), ""), result)
        self.assertFalse((self.root / "report.json").exists())
        self.assertTrue((self.memory_dir / "kept.md").is_file())
        self.assertEqual(index, (self.memory_dir / "MEMORY.md").read_bytes())

    def test_a_home_python_cannot_find_is_refused_by_its_variable(self) -> None:
        with (
            mock.patch.object(Path, "home", side_effect=RuntimeError("Could not determine home directory.")),
            mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": str(self.root)}),
        ):
            result = run_main("resolve", "--repo", str(self.repo))
        self.assertEqual((1, home_refusal(""), ""), result)

    def test_a_cited_home_path_is_never_completed_from_a_relative_home(self) -> None:
        write(self.memory_dir / "cited.md", memory("cited", "See `~/notes/rule.md` for the rule."))
        result = self.run_with_home(
            Path("relative home"), "audit", "--memory-dir", str(self.memory_dir), "--user-dir", str(self.root)
        )
        self.assertEqual((1, home_refusal("relative home"), ""), result)

    def test_an_explicit_home_still_needs_an_absolute_home_folder(self) -> None:
        # --home names where Claude Code's settings are read, but the skills directories the deployer owns, which no
        # store may lie in, are still under the home folder.
        home = self.root / "home"
        home.mkdir()
        arguments = ("resolve", "--repo", str(self.repo), "--home", str(home))
        self.assertEqual((1, home_refusal("relative home"), ""), self.run_with_home(Path("relative home"), *arguments))
        self.assertEqual(0, self.run_with_home(home, *arguments)[0])


class ConfigDirectoryTests(unittest.TestCase):
    def test_the_config_directory_is_the_absolute_path_named_else_the_home_s_claude_folder(self) -> None:
        home = Path(tempfile.gettempdir()).resolve() / "home"
        config = Path(tempfile.gettempdir()).resolve() / "config"
        for environment, expected in (
            ({}, home / ".claude"),
            ({CONFIG: ""}, home / ".claude"),
            ({CONFIG: str(config)}, config),
        ):
            with self.subTest(environment=environment):
                self.assertEqual(expected, memory_audit.config_directory(home, environment))

    def test_a_config_directory_that_is_not_an_absolute_path_is_refused_with_its_value(self) -> None:
        for value in RELATIVE_VALUES:
            with self.subTest(value=value), self.assertRaises(RelativeEnvironmentPath) as raised:
                memory_audit.config_directory(Path(tempfile.gettempdir()), {CONFIG: value})
            self.assertEqual((CONFIG, value), (raised.exception.variable, raised.exception.value))


class ReindexTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.memory_dir = Path(self._temporary.name) / "memory"
        self.memory_dir.mkdir()
        self.index = self.memory_dir / "MEMORY.md"
        self.index.write_bytes(b"")

    @override
    def tearDown(self) -> None:
        self._temporary.cleanup()

    def reindex(self, *extra: str, code: int = 0) -> list[str]:
        result = run_main("reindex", "--memory-dir", str(self.memory_dir), *extra)
        self.assertEqual((code, ""), (result[0], result[2]), result[1])
        return result[1].splitlines()

    def test_the_index_reads_as_utf8_keeping_non_ascii_text_and_replacing_an_undecodable_byte(self) -> None:
        self.index.write_bytes("# Café notes 設計\n".encode() + b"Kept \xff line\n")
        self.assertEqual("# Café notes 設計\nKept � line\n", memory_audit.reindex(self.memory_dir)["content"])

    def test_the_index_s_entries_read_as_utf8_replacing_an_undecodable_byte(self) -> None:
        self.index.write_bytes("# Café 設計\n".encode() + b"- [Kept](kept.md) \xff hook\n")
        _, lines = memory_audit.index_of(memory_audit.read_index(self.index))
        self.assertEqual(["# Café 設計", "- [Kept](kept.md) � hook"], lines)

    def test_no_index_reads_as_none_and_a_directory_in_its_place_raises(self) -> None:
        self.index.unlink()
        self.assertEqual("", memory_audit.reindex(self.memory_dir)["content"])
        self.index.mkdir()
        with self.assertRaises(NotAFile):
            memory_audit.reindex(self.memory_dir)

    def snapshot(self) -> dict[str, bytes]:
        return {path.name: path.read_bytes() for path in self.memory_dir.iterdir() if path.name != "MEMORY.md"}

    @unittest.skipIf(sys.platform == "win32", "a symbolic link to a file needs a privilege on Windows")
    def test_an_index_linked_to_a_file_of_the_store_is_written_there_and_stays_linked(self) -> None:
        write(self.memory_dir / "a.md", memory("a", "Body."))
        kept = self.memory_dir / "shared" / "index.md"
        kept.parent.mkdir()
        write(kept, "# Memory Index\n")
        kept.chmod(0o640)
        self.index.unlink()
        self.index.symlink_to(Path("shared") / "index.md")
        self.assertEqual(["INDEX_LINE a.md", "ADDED a.md", f"WROTE {self.index.as_posix()}"], self.reindex("--write"))
        self.assertEqual("# Memory Index\n- [a](a.md) — a description\n", kept.read_text(encoding="utf-8"))
        self.assertEqual(0o640, stat.S_IMODE(kept.stat().st_mode))
        self.assertTrue(self.index.is_symlink())

    @unittest.skipIf(sys.platform == "win32", "a symbolic link to a file needs a privilege on Windows")
    def test_the_writer_refuses_an_index_linked_to_nothing_in_the_store_and_keeps_the_link(self) -> None:
        self.index.unlink()
        self.index.symlink_to(Path("shared") / "index.md")
        with self.assertRaises(file_presence.LinkToNothing):
            memory_audit.write_index(self.index, "# Memory Index\n", None)
        self.assertEqual((True, False), (self.index.is_symlink(), (self.memory_dir / "shared").exists()))

    @unittest.skipIf(sys.platform == "win32", "a symbolic link to a file needs a privilege on Windows")
    def test_an_index_linked_to_nothing_out_of_the_store_is_refused_as_a_link_out_first(self) -> None:
        # TreeReader judges the link before anything asks what it leads to.
        self.index.unlink()
        self.index.symlink_to(self.memory_dir.parent / "outside.md")
        with self.assertRaises(tree_reader.TreeRefused):
            memory_audit.write_index(self.index, "# Memory Index\n", None)
        self.assertTrue(self.index.is_symlink())

    @unittest.skipIf(sys.platform == "win32", "a symbolic link to a file needs a privilege on Windows")
    def test_an_index_linked_to_a_memory_is_refused_by_the_preview_and_the_write_and_the_memory_kept(self) -> None:
        # Written through, the index would take the memory's place, and no command here changes a memory.
        write(self.memory_dir / "a.md", memory("a", "Body."))
        write(self.memory_dir / "b.md", memory("b", "Body."))
        self.index.unlink()
        self.index.symlink_to("a.md")
        before = self.snapshot()
        refusal = (
            f"FAILED cannot write {self.index.as_posix()}: it is a link to a.md, which is one of the store's "
            "memories; make MEMORY.md a file of its own, or link it to a file in the store that is no memory"
        )
        for extra in ((), ("--write",)):
            with self.subTest(extra=extra):
                self.assertEqual(refusal, self.reindex(*extra, code=1)[-1])
                self.assertEqual(before, self.snapshot())
                self.assertTrue(self.index.is_symlink())

    def test_index_is_rebuilt_in_place_from_frontmatter(self) -> None:
        write(self.memory_dir / "kept.md", memory("kept", "Body."))
        write(self.memory_dir / "manual.md", "---\nname: manual\n---\n\nBody line.\n")
        write(self.memory_dir / "plain.md", "# Plain heading\n\nNo frontmatter here.\n")
        write(self.memory_dir / "bracket.md", "---\nname: Use [x] style\n---\nText.\n")
        write(self.memory_dir / "a-new.md", memory("new one", "New."))
        write(
            self.index,
            "# Memory Index\n\n## Work\n"
            "- [Hand title](kept.md) — stale hook\n"
            "- [Gone](gone.md) — missing file\n"
            "- [Manual](manual.md): hand-written hook\n"
            "- [Again](./kept.md) — duplicate\n\n",
        )
        before = self.snapshot()
        lines = self.reindex("--write")
        self.assertEqual(
            "# Memory Index\n\n## Work\n"
            "- [Hand title](kept.md) — kept description\n"
            "- [Manual](manual.md) — hand-written hook\n"
            "- [new one](a-new.md) — new one description\n"
            "- [Use (x) style](bracket.md) — Text.\n"
            "- [plain](plain.md) — Plain heading\n",
            self.index.read_text(encoding="utf-8"),
        )
        self.assertEqual(
            [
                "INDEX_LINE kept.md",
                "INDEX_LINE manual.md",
                "INDEX_LINE a-new.md",
                "INDEX_LINE bracket.md",
                "INDEX_LINE plain.md",
                "ADDED a-new.md",
                "ADDED bracket.md",
                "ADDED plain.md",
                "DROPPED missing gone.md",
                "DROPPED duplicate ./kept.md",
                f"WROTE {self.index.as_posix()}",
            ],
            lines,
        )
        self.assertEqual(before, self.snapshot(), "memory files must never change")
        self.assertEqual(["UNCHANGED"], self.reindex("--write")[-1:])

    def test_a_dot_prefixed_target_is_read_by_the_name_it_was_judged_by(self) -> None:
        # POSIX reads `.\` as part of a file name, so the file read must be the stripped name on every platform.
        write(self.memory_dir / "kept.md", memory("kept", "Body."))
        write(self.index, "- [Kept](.\\kept.md) — hook\n")
        # Windows reads `.\` as the current folder, so the names joined to the store are what show the defect there.
        joined: list[object] = []
        original = Path.__truediv__

        def recording(path: Path, key: str) -> Path:
            joined.append(key)
            return original(path, key)

        with mock.patch.object(Path, "__truediv__", autospec=True, side_effect=recording):
            lines = self.reindex()
        self.assertEqual(["INDEX_LINE .\\kept.md", f"WOULD_WRITE {self.index.as_posix()}"], lines)
        self.assertIn("kept.md", joined)
        self.assertNotIn(".\\kept.md", joined)
        self.assertEqual("kept.md", memory_audit.store_name(".\\kept.md"))
        self.assertEqual("kept.md", memory_audit.store_name("./.\\kept.md"))

    def test_an_entry_with_no_title_takes_the_file_name_it_was_judged_by(self) -> None:
        # With no title and no name, the title is the stem of the stripped name, never of `.\\kept`.
        write(self.memory_dir / "kept.md", "---\ndescription: kept description\n---\n\nBody.\n")
        write(self.index, "- [](.\\kept.md) — hook\n")
        self.assertEqual("- [kept](.\\kept.md) — kept description\n", memory_audit.reindex(self.memory_dir)["content"])

    def test_without_write_nothing_changes(self) -> None:
        write(self.memory_dir / "one.md", memory("one", "Body."))
        self.assertEqual(["INDEX_LINE one.md", "ADDED one.md", f"WOULD_WRITE {self.index.as_posix()}"], self.reindex())
        self.assertEqual(b"", self.index.read_bytes())
        self.reindex("--write")
        self.assertEqual("- [one](one.md) — one description\n", self.index.read_text(encoding="utf-8"))
        self.assertEqual(["MEMORY.md", "one.md"], sorted(path.name for path in self.memory_dir.iterdir()))

    def test_an_entry_at_the_old_staging_name_and_the_file_it_links_to_are_left_untouched(self) -> None:
        write(self.memory_dir / "one.md", memory("one", "Body."))
        outside = write(Path(self._temporary.name) / "outside.txt", "outside\n")
        for staged in ("hard link", "file"):
            with self.subTest(staged=staged):
                self.index.write_bytes(b"")
                staging = self.memory_dir / ".MEMORY.md.tmp"
                staging.unlink(missing_ok=True)
                if staged == "hard link":
                    os.link(outside, staging)
                else:
                    write(staging, "kept by the user\n")
                before = staging.read_bytes()
                self.assertEqual(
                    (0, ["INDEX_LINE one.md", "ADDED one.md", f"WROTE {self.index.as_posix()}"]),
                    memory_audit.reindex_lines(self.memory_dir, True),
                )
                self.assertEqual(b"outside\n", outside.read_bytes())
                self.assertEqual(before, staging.read_bytes())
                self.assertFalse(self.index.samefile(outside))
                self.assertEqual("- [one](one.md) — one description\n", self.index.read_text(encoding="utf-8"))
                self.assertEqual(
                    [".MEMORY.md.tmp", "MEMORY.md", "one.md"], sorted(path.name for path in self.memory_dir.iterdir())
                )

    def test_the_rebuilt_index_keeps_its_permissions_and_a_new_one_is_readable_by_everyone(self) -> None:
        write(self.memory_dir / "one.md", memory("one", "Body."))
        self.index.chmod(0o640)
        kept = stat.S_IMODE(self.index.stat().st_mode)
        with mock.patch("memory_audit.replace_text", wraps=atomic_file.replace_text) as replace:
            self.assertEqual(0, memory_audit.reindex_lines(self.memory_dir, True)[0])
            self.index.unlink()
            self.assertEqual(0, memory_audit.reindex_lines(self.memory_dir, True)[0])
        self.assertEqual([kept, 0o644], [call.kwargs["mode"] for call in replace.call_args_list])
        self.assertEqual("- [one](one.md) — one description\n", self.index.read_text(encoding="utf-8"))

    def test_a_read_only_index_is_refused_and_left_as_it_was(self) -> None:
        write(self.memory_dir / "one.md", memory("one", "Body."))
        self.index.write_bytes(b"# Kept index\n")
        self.index.chmod(stat.S_IREAD)
        code, lines = memory_audit.reindex_lines(self.memory_dir, True)
        self.assertEqual(
            (1, f"FAILED cannot write {self.index.as_posix()}: the file is read-only; make it writable to replace it"),
            (code, lines[-1]),
        )
        self.assertEqual(b"# Kept index\n", self.index.read_bytes())
        self.assertFalse(self.index.stat().st_mode & stat.S_IWUSR)
        self.assertEqual(["MEMORY.md", "one.md"], sorted(path.name for path in self.memory_dir.iterdir()))

    @contextmanager
    def changed_while_read(self, change: Callable[[], object]) -> Iterator[None]:
        """`change` made once, as another session makes it, after the index is read and while the memories are."""
        read = memory_audit.memory_text
        changed: list[object] = []

        def reading(reader: tree_reader.TreeReader, path: Path) -> str:
            if not changed:
                changed.append(change())
            return read(reader, path)

        with mock.patch.object(memory_audit, "memory_text", side_effect=reading):
            yield
        self.assertEqual(1, len(changed), "the change was never made")

    def test_an_index_another_session_changes_during_the_rebuild_is_refused_and_kept(self) -> None:
        # Before, the line another session saved while the memories were read was dropped, and the run printed WROTE.
        write(self.memory_dir / "one.md", memory("one", "Body."))
        refusal = f"FAILED cannot write {self.index.as_posix()}: it changed after this run read it; run reindex again"
        saved = "- [Saved](one.md) — a line saved meanwhile\n".encode()
        # Two bytes that are no UTF-8 decode to one character, so a comparison of the text would miss the last change.
        for before, after in (
            (b"# Index\n", b"# Index\n\nA note saved meanwhile\n"),
            (b"# Index\n", saved),
            (b"", saved),
            (b"# Index\n", b""),
            (b"# Index\n", b"# Index\r\n"),
            (b"# Index \xff\n", b"# Index \xfe\n"),
        ):
            with self.subTest(before=before, after=after):
                self.index.write_bytes(before)
                with self.changed_while_read(partial(self.index.write_bytes, after)):
                    code, lines = memory_audit.reindex_lines(self.memory_dir, True)
                self.assertEqual((1, refusal), (code, lines[-1]))
                self.assertFalse([line for line in lines if line.startswith("WROTE")])
                self.assertEqual(after, self.index.read_bytes())
                self.assertEqual(["MEMORY.md", "one.md"], sorted(path.name for path in self.memory_dir.iterdir()))
        self.index.write_bytes(b"# Index\n\nA note saved meanwhile\n")
        self.assertEqual(f"WROTE {self.index.as_posix()}", self.reindex("--write")[-1])
        self.assertIn("A note saved meanwhile\n", self.index.read_text(encoding="utf-8"))

    def test_an_index_saved_as_the_new_one_is_staged_or_while_its_replace_waits_is_refused_and_kept(self) -> None:
        # The wait is Windows': a session in the middle of a save holds the index open, which refuses the replace.
        write(self.memory_dir / "one.md", memory("one", "Body."))
        refusal = f"FAILED cannot write {self.index.as_posix()}: it changed after this run read it; run reindex again"
        saved = b"# Index\n\nA note saved meanwhile\n"
        fsync = os.fsync

        def staged(descriptor: int) -> None:
            self.index.write_bytes(saved)
            fsync(descriptor)

        def wait(_seconds: float) -> None:
            self.index.write_bytes(saved)

        refused = mock.patch.object(Path, "replace", side_effect=PermissionError(13, "the file is being used"))
        waiting = mock.patch("atomic_file.time.sleep", wait)
        cases: dict[str, list[AbstractContextManager[object]]] = {
            "staged": [mock.patch("atomic_file.os.fsync", staged)],
            "waiting": [refused, waiting],
        }
        for name, patches in cases.items():
            with self.subTest(name), ExitStack() as stack:
                self.index.write_bytes(b"# Index\n")
                for patch in patches:
                    stack.enter_context(patch)
                code, lines = memory_audit.reindex_lines(self.memory_dir, True)
                self.assertEqual((1, refusal), (code, lines[-1]))
                self.assertEqual(saved, self.index.read_bytes())
                self.assertEqual(["MEMORY.md", "one.md"], sorted(path.name for path in self.memory_dir.iterdir()))

    def test_an_index_made_or_removed_during_the_rebuild_is_refused(self) -> None:
        write(self.memory_dir / "one.md", memory("one", "Body."))
        refusal = f"FAILED cannot write {self.index.as_posix()}: it changed after this run read it; run reindex again"
        self.index.write_bytes(b"# Index\n")
        with self.changed_while_read(self.index.unlink):
            code, lines = memory_audit.reindex_lines(self.memory_dir, True)
        self.assertEqual((1, refusal, False), (code, lines[-1], self.index.exists()))
        with self.changed_while_read(lambda: self.index.write_bytes(b"")):
            code, lines = memory_audit.reindex_lines(self.memory_dir, True)
        self.assertEqual((1, refusal, b""), (code, lines[-1], self.index.read_bytes()))

    def test_an_index_written_again_with_the_same_bytes_during_the_rebuild_is_replaced(self) -> None:
        write(self.memory_dir / "one.md", memory("one", "Body."))
        self.index.write_bytes(b"# Index\n")
        with self.changed_while_read(lambda: self.index.write_bytes(b"# Index\n")):
            code, lines = memory_audit.reindex_lines(self.memory_dir, True)
        self.assertEqual((0, f"WROTE {self.index.as_posix()}"), (code, lines[-1]))

    def test_a_preview_writes_nothing_and_refuses_nothing_when_the_index_changes(self) -> None:
        write(self.memory_dir / "one.md", memory("one", "Body."))
        with self.changed_while_read(lambda: self.index.write_bytes(b"# Saved\n")):
            code, lines = memory_audit.reindex_lines(self.memory_dir, False)
        self.assertEqual((0, f"WOULD_WRITE {self.index.as_posix()}"), (code, lines[-1]))
        self.assertEqual(b"# Saved\n", self.index.read_bytes())

    def test_a_write_that_fails_part_way_leaves_the_index_as_it_was(self) -> None:
        write(self.memory_dir / "one.md", memory("one", "Body."))
        self.index.write_bytes(b"# Kept index\n")
        write_part = os.write

        def part_way(descriptor: int, data: bytes | memoryview) -> int:
            write_part(descriptor, bytes(data[:3]))
            raise OSError(28, "No space left on device")

        with mock.patch.object(os, "write", side_effect=part_way):
            code, lines = memory_audit.reindex_lines(self.memory_dir, True)
        self.assertEqual(
            (1, f"FAILED cannot write {self.index.as_posix()}: No space left on device"), (code, lines[-1])
        )
        self.assertEqual(b"# Kept index\n", self.index.read_bytes())
        self.assertEqual(["MEMORY.md", "one.md"], sorted(path.name for path in self.memory_dir.iterdir()))

    def outside_memory(self) -> Path:
        """A memory file beside the store, which no index entry may bring into it."""
        return write(Path(self._temporary.name) / "outside" / "secret.md", memory("secret", "Secret body."))

    def assert_target_never_read(self, target: str, reason: str) -> None:
        """An entry linking `target` stays as written and is reported unreadable by reindex and audit alike."""
        write(self.memory_dir / "kept.md", memory("kept", "Body."))
        write(self.index, f"- [Secret]({target}) — hand hook\n- [Kept](kept.md) — stale hook\n")
        lines = self.reindex("--write")
        self.assertEqual(
            f"- [Secret]({target}) — hand hook\n- [Kept](kept.md) — kept description\n",
            self.index.read_text(encoding="utf-8"),
        )
        self.assertEqual(
            [
                f"INDEX_LINE {target}",
                "INDEX_LINE kept.md",
                f"UNREADABLE {target}: {reason}",
                f"WROTE {self.index.as_posix()}",
            ],
            lines,
        )
        result = memory_audit.audit(self.memory_dir)
        self.assertEqual([{"file": target, "reason": reason}], result["unreadable"])
        self.assertEqual([], result["index"]["missing_files"])
        self.assertEqual(["kept.md"], [entry["file"] for entry in result["memories"]])

    def test_a_target_with_a_parent_segment_is_never_read(self) -> None:
        self.outside_memory()
        self.assert_target_never_read("../outside/secret.md", "not a file name directly inside the memory directory")

    def test_an_absolute_target_is_never_read(self) -> None:
        secret = self.outside_memory()
        self.assert_target_never_read(secret.as_posix(), "not a file name directly inside the memory directory")

    def test_a_target_through_a_link_or_junction_is_never_followed(self) -> None:
        directory_link(self.memory_dir / "linked", self.outside_memory().parent)
        self.assert_target_never_read("linked/secret.md", "not a file name directly inside the memory directory")

    def test_a_target_that_is_no_markdown_file_is_never_read(self) -> None:
        write(self.memory_dir / "notes.txt", memory("notes", "Body."))
        self.assert_target_never_read("notes.txt", "not a .md file")

    def test_a_target_directly_in_the_store_is_still_read(self) -> None:
        write(self.memory_dir / "kept.md", memory("kept", "Body."))
        write(self.memory_dir / "other.md", memory("other", "Body."))
        write(self.index, "- [Kept](./kept.md) — stale hook\n- [Other](other.md) — stale hook\n")
        self.reindex("--write")
        self.assertEqual(
            "- [Kept](./kept.md) — kept description\n- [Other](other.md) — other description\n",
            self.index.read_text(encoding="utf-8"),
        )

    def test_audit_and_reindex_agree_on_target_identity_and_preserve_the_surviving_link(self) -> None:
        write(self.memory_dir / "rule.md", memory("rule", "Rule body."))
        before = self.snapshot()
        # Case variants of one target are one file only where the store folds case.
        variants = (("./rule.md", "RULE.md"), ("RULE.md", "rule.md")) if FOLDS_CASE else ()
        for first, second in (("rule.md", "./rule.md"), *variants):
            with self.subTest(first=first, second=second):
                original = f"# Index\n\n- [Rule]({first}) — hook\n- [Rule again]({second}) — hook\n"
                write(self.index, original)
                report = memory_audit.audit(self.memory_dir)
                self.assertEqual([], report["unindexed_files"])
                self.assertEqual([], report["index"]["missing_files"])
                self.assertEqual(sorted([first, second]), report["index"]["duplicate_entries"])
                self.assertTrue(report["memories"][0]["indexed"])
                expected = [f"INDEX_LINE {first}", f"DROPPED duplicate {second}"]
                self.assertEqual([*expected, f"WOULD_WRITE {self.index.as_posix()}"], self.reindex())
                self.assertEqual(original, self.index.read_text(encoding="utf-8"))
                self.assertEqual([*expected, f"WROTE {self.index.as_posix()}"], self.reindex("--write"))
                self.assertEqual(
                    f"# Index\n\n- [Rule]({first}) — rule description\n", self.index.read_text(encoding="utf-8")
                )
                report = memory_audit.audit(self.memory_dir)
                self.assertEqual([], report["unindexed_files"])
                self.assertEqual([], report["index"]["missing_files"])
                self.assertEqual([], report["index"]["duplicate_entries"])
                self.assertTrue(report["memories"][0]["indexed"])
                self.assertEqual([f"INDEX_LINE {first}", "UNCHANGED"], self.reindex("--write"))
                self.assertEqual(before, self.snapshot(), "memory files must never change")

    def test_parenthesized_targets_preserve_existing_titles_hooks_and_memories(self) -> None:
        cases = (
            ("decision(cache).md", "decision(cache).md"),
            ("decision(cache).md", r"decision\(cache\).md"),
            ("decision(cache(inner)).md", "./decision(cache(inner)).md"),
            ("decision(cache(inner)).md", r"decision\(cache(inner)\).md"),
            ("decision)cache.md", r"decision\)cache.md"),
            ("decision(cache.md", r"decision\(cache.md"),
        )
        for file, target in cases:
            with self.subTest(target=target):
                path = write(self.memory_dir / file, "---\nname: derived title\n---\n\nDerived body hook.\n")
                original = f"# Index\n\n- [Chosen title]({target}) — Keep this hook (and this detail)\n"
                write(self.index, original)
                before = self.snapshot()
                report = memory_audit.audit(self.memory_dir)
                self.assertEqual([], report["unindexed_files"])
                self.assertEqual([], report["index"]["missing_files"])
                self.assertEqual([], report["index"]["duplicate_entries"])
                self.assertEqual(1, report["index"]["entries"])
                self.assertTrue(report["memories"][0]["indexed"])
                self.assertEqual(original, memory_audit.reindex(self.memory_dir)["content"])
                for extra in ((), ("--write",), ("--write",)):
                    self.assertEqual([f"INDEX_LINE {target}", "UNCHANGED"], self.reindex(*extra))
                    self.assertEqual(original.encode("utf-8"), self.index.read_bytes())
                    self.assertEqual(before, self.snapshot(), "memory files must never change")
                path.unlink()

    def test_escaped_and_balanced_targets_share_identity_but_keep_report_spellings(self) -> None:
        file = "decision(cache).md"
        write(self.memory_dir / file, memory("decision-cache", "Body."))
        # The second spelling also differs in case only where the store folds case.
        second = "DECISION(cache).md" if FOLDS_CASE else "decision(cache).md"
        first, gone = r"./decision\(cache\).md", r"gone\(cache\).md"
        original = f"- [Chosen title]({first}) — stale hook\n- [Duplicate]({second}) — hook\n- [Gone]({gone})\n"
        write(self.index, original)
        before = self.snapshot()
        report = memory_audit.audit(self.memory_dir)
        self.assertEqual([], report["unindexed_files"])
        self.assertEqual([gone], report["index"]["missing_files"])
        self.assertEqual(sorted([first, second]), report["index"]["duplicate_entries"])
        expected = [f"INDEX_LINE {first}", f"DROPPED duplicate {second}", f"DROPPED missing {gone}"]
        self.assertEqual([*expected, f"WOULD_WRITE {self.index.as_posix()}"], self.reindex())
        self.assertEqual(original.encode("utf-8"), self.index.read_bytes())
        self.assertEqual([*expected, f"WROTE {self.index.as_posix()}"], self.reindex("--write"))
        self.assertEqual(
            f"- [Chosen title]({first}) — decision-cache description\n", self.index.read_text(encoding="utf-8")
        )
        self.assertEqual([f"INDEX_LINE {first}", "UNCHANGED"], self.reindex("--write"))
        self.assertEqual([], memory_audit.audit(self.memory_dir)["index"]["missing_files"])
        self.assertEqual(before, self.snapshot(), "memory files must never change")

    def test_generated_parenthesized_targets_round_trip_through_audit_and_reindex(self) -> None:
        for file, target in (
            ("decision(cache).md", r"decision\(cache\).md"),
            ("decision(cache(inner)).md", r"decision\(cache\(inner\)\).md"),
            ("decision(cache.md", r"decision\(cache.md"),
            ("decision)cache.md", r"decision\)cache.md"),
            ("decision (cache).md", r"<decision \(cache\).md>"),
        ):
            with self.subTest(file=file):
                path = write(self.memory_dir / file, "---\nname: Chosen title\n---\n\nBody hook.\n")
                write(self.index, "")
                before = self.snapshot()
                expected = ["INDEX_LINE " + file, "ADDED " + file]
                self.assertEqual([*expected, f"WOULD_WRITE {self.index.as_posix()}"], self.reindex())
                self.assertEqual(b"", self.index.read_bytes())
                self.assertEqual([*expected, f"WROTE {self.index.as_posix()}"], self.reindex("--write"))
                self.assertEqual(f"- [Chosen title]({target}) — Body hook.\n", self.index.read_text(encoding="utf-8"))
                report = memory_audit.audit(self.memory_dir)
                self.assertEqual([], report["unindexed_files"])
                self.assertEqual([], report["index"]["missing_files"])
                self.assertTrue(report["memories"][0]["indexed"])
                self.assertEqual([f"INDEX_LINE {target}", "UNCHANGED"], self.reindex("--write"))
                self.assertEqual(before, self.snapshot(), "memory files must never change")
                path.unlink()

    def test_an_entry_is_read_as_commonmark_reads_a_link_destination(self) -> None:
        # Before link_destinations the target kept its `%20` and its `<` and `>`, so neither entry named its memory, an
        # entry in a code block was read as one, and a title was read into the target, which dropped the entry.
        for name in ("my rule.md", "pointed rule.md", "fenced.md", "titled.md"):
            write(self.memory_dir / name, "Body.\n")
        original = (
            "- [Encoded](my%20rule.md) — encoded hook\n"
            "- [Pointed](<pointed rule.md>) — pointed hook\n"
            "```text\n"
            "- [Fenced](fenced.md) — in code\n"
            "```\n"
            '- [Titled](titled.md "A title") — titled hook\n'
        )
        write(self.index, original)
        entries, _ = memory_audit.index_of(memory_audit.read_index(self.index))
        self.assertEqual(
            [("1", "my%20rule.md", "my rule.md"), ("2", "<pointed rule.md>", "pointed rule.md")],
            [(entry["line"], entry["file"], entry["target"]) for entry in entries],
        )
        report = memory_audit.audit(self.memory_dir)
        self.assertEqual(["fenced.md", "titled.md"], report["unindexed_files"])
        self.assertEqual([], report["index"]["missing_files"])
        self.assertEqual(
            original + "- [fenced](fenced.md) — Body.\n- [titled](titled.md) — Body.\n",
            memory_audit.reindex(self.memory_dir)["content"],
        )

    def test_blanks_around_an_entry_destination_are_not_its_file(self) -> None:
        write(self.memory_dir / "rule.md", "Body.\n")
        original = "- [Rule](  rule.md \t) — kept hook\n- [Tabbed](\trule.md) — duplicate\n"
        write(self.index, original)
        entries, _ = memory_audit.index_of(memory_audit.read_index(self.index))
        self.assertEqual([("rule.md", "rule.md")] * 2, [(entry["file"], entry["target"]) for entry in entries])
        report = memory_audit.audit(self.memory_dir)
        self.assertEqual(([], []), (report["unindexed_files"], report["index"]["missing_files"]))

    def test_a_backtick_in_a_name_title_or_hook_never_hides_an_entry_from_its_reader(self) -> None:
        # A backtick in the title could pair with one in the file name or the hook into a code span over the
        # destination, which the reader blanks, so each reindex added the memory again. A lone one pairs with none,
        # so it is kept; a title's that pairs with the hook's is written as `'`, and the hook's then pairs with none.
        write(self.memory_dir / "a`b.md", "plain\n")
        write(self.memory_dir / "keyed.md", "---\nname: Escape the ` key\ndescription: use `x` here\n---\nBody.\n")
        expected = "- [a`b](a%60b.md) — plain\n- [Escape the ' key](keyed.md) — use `x` here\n"
        for _ in range(3):
            self.reindex("--write")
            self.assertEqual(expected, self.index.read_text(encoding="utf-8"))
        report = memory_audit.audit(self.memory_dir)
        self.assertEqual(([], []), (report["unindexed_files"], report["index"]["missing_files"]))
        self.assertEqual("UNCHANGED", self.reindex("--write")[-1])

    def test_a_title_s_backtick_after_an_unmatched_run_is_written_as_a_quote_when_it_pairs_with_the_hook(self) -> None:
        # CommonMark reads the title's double run, which no other matches, as text, and pairs its single backtick with
        # the hook's first one into a code span over the destination. The old reader paired the double run with that
        # single backtick, so the line was written as given and rendered on GitHub as no link.
        write(self.memory_dir / "f.md", "---\nname: ``b `\ndescription: '`x` b'\n---\nBody.\n")
        for _ in range(2):
            self.reindex("--write")
            self.assertEqual("- [''b '](f.md) — `x` b\n", self.index.read_text(encoding="utf-8"))
        report = memory_audit.audit(self.memory_dir)
        self.assertEqual(([], []), (report["unindexed_files"], report["index"]["missing_files"]))
        self.assertEqual("UNCHANGED", self.reindex("--write")[-1])

    def test_a_line_an_earlier_reindex_wrote_over_its_own_destination_is_kept_as_text_beside_the_entry(self) -> None:
        # The line the old reader wrote for this title is no entry as CommonMark reads it, so the memory is indexed
        # again below it, once, and the old line is the user's to delete, as the upgrade note says.
        write(self.memory_dir / "f.md", "---\nname: ``b `\ndescription: '`x` b'\n---\nBody.\n")
        write(self.index, "- [``b `](f.md) — `x` b\n")
        self.assertEqual(["INDEX_LINE f.md", "ADDED f.md"], self.reindex("--write")[:2])
        self.assertEqual("- [``b `](f.md) — `x` b\n- [''b '](f.md) — `x` b\n", self.index.read_text(encoding="utf-8"))
        self.assertEqual("UNCHANGED", self.reindex("--write")[-1])

    def test_inline_code_in_a_hook_is_kept_when_the_title_holds_no_backtick(self) -> None:
        # Writing every backtick as `'` rewrote inline code in hand-written and description hooks on every reindex.
        write(self.memory_dir / "kept.md", "Body.\n")
        described = "---\nname: Arming\ndescription: run `gh pr merge N --auto`\n---\nBody.\n"
        write(self.memory_dir / "described.md", described)
        original = "- [Kept](kept.md) — arm with `gh pr merge N` here\n"
        write(self.index, original)
        expected = original + "- [Arming](described.md) — run `gh pr merge N --auto`\n"
        for _ in range(2):
            self.reindex("--write")
            self.assertEqual(expected, self.index.read_text(encoding="utf-8"))
        self.assertEqual("UNCHANGED", self.reindex("--write")[-1])

    def test_a_backtick_in_a_kept_file_spelling_never_pairs_with_one_in_the_hook(self) -> None:
        # A hand-written destination keeps its raw backtick, so the hook's backticks are the ones written as `'`.
        write(self.memory_dir / "a`b.md", "---\ndescription: use `x` here\n---\nBody.\n")
        write(self.index, "- [Ab](a`b.md) — old hook\n")
        for _ in range(3):
            self.reindex("--write")
            self.assertEqual("- [Ab](a`b.md) — use 'x' here\n", self.index.read_text(encoding="utf-8"))
        report = memory_audit.audit(self.memory_dir)
        self.assertEqual(([], []), (report["unindexed_files"], report["index"]["missing_files"]))

    def test_a_new_entry_reads_back_as_its_memory_however_the_name_is_spelled(self) -> None:
        # The old writer escaped only a backslash and parentheses, so a space, `%`, `#`, or `&` read back as another
        # name, or as no link at all.
        for name in ("100% sure.md", "a#b.md", "tab&amp;.md"):
            write(self.memory_dir / name, "Body.\n")
        self.reindex("--write")
        self.assertEqual(
            "- [100% sure](<100%25 sure.md>) — Body.\n- [a#b](a%23b.md) — Body.\n- [tab&amp;](tab\\&amp;.md) — Body.\n",
            self.index.read_text(encoding="utf-8"),
        )
        report = memory_audit.audit(self.memory_dir)
        self.assertEqual(([], []), (report["unindexed_files"], report["index"]["missing_files"]))
        self.assertEqual("UNCHANGED", self.reindex("--write")[-1])

    def test_target_escape_parity_and_incomplete_links_are_not_misparsed(self) -> None:
        for target, decoded in (
            (r"folder\decision\(cache\).md", r"folder\decision(cache).md"),
            (r"folder\\decision(cache).md", r"folder\decision(cache).md"),
            (r"decision\_cache.md", "decision_cache.md"),
            (r"folder\\\(cache\).md", r"folder\(cache).md"),
        ):
            with self.subTest(target=target):
                write(self.index, f"- [Title]({target}) — hook (detail)\n")
                entries, _ = memory_audit.index_of(memory_audit.read_index(self.index))
                self.assertEqual(1, len(entries))
                self.assertEqual(target, entries[0]["file"])
                self.assertEqual(decoded, entries[0]["target"])
                self.assertEqual("hook (detail)", entries[0]["hook"])
                write(self.index, memory_audit.index_line("Title", decoded, "hook"))
                generated, _ = memory_audit.index_of(memory_audit.read_index(self.index))
                self.assertEqual(decoded, generated[0]["target"])
        for line in (
            "- [Unclosed](decision(cache.md) — hook",
            r"- [Escaped closing delimiter](decision.md\)",
            "- [Empty]() — hook",
            "- [Not a link] decision(cache).md",
        ):
            with self.subTest(line=line):
                write(self.index, line + "\n")
                self.assertEqual([], memory_audit.index_of(memory_audit.read_index(self.index))[0])
                self.assertEqual(line + "\n", memory_audit.reindex(self.memory_dir)["content"])
                self.assertEqual(["UNCHANGED"], self.reindex("--write"))

    def test_an_empty_index_without_memories_is_unchanged(self) -> None:
        self.assertEqual(["UNCHANGED"], self.reindex("--write"))
        self.assertEqual(["MEMORY.md"], [path.name for path in self.memory_dir.iterdir()])
        self.assertEqual(b"", self.index.read_bytes())

    if FOLDS_CASE:

        def test_a_case_variant_index_without_memories_never_gets_a_self_entry(self) -> None:
            self.index.unlink()
            for name in ("memory.md", "Memory.md"):
                with self.subTest(name=name):
                    self.index.unlink(missing_ok=True)
                    index = write(self.memory_dir / name, "")
                    self.assertTrue(self.index.is_file(), "the fixture requires a case-insensitive store")
                    self.assertTrue(self.index.samefile(index))
                    for extra in ((), ("--write",), ("--write",)):
                        self.assertEqual(["UNCHANGED"], self.reindex(*extra))
                        self.assertEqual([], memory_audit.audit(self.memory_dir)["memories"])
                        self.assertEqual(b"", index.read_bytes())
                        self.assertEqual([name], [path.name for path in self.memory_dir.iterdir()])
                    index.unlink()

    if FOLDS_CASE:

        def test_a_case_variant_index_rebuild_preserves_memories_and_never_adds_itself(self) -> None:
            self.index.unlink()
            rule = write(self.memory_dir / "rule.md", memory("rule", "Rule body."))
            before = rule.read_bytes()
            for name in ("memory.md", "Memory.md"):
                with self.subTest(name=name):
                    self.index.unlink(missing_ok=True)
                    index = write(self.memory_dir / name, "# Memory Index\n\nNotes stay here.\n")
                    original = index.read_bytes()
                    self.assertTrue(self.index.is_file(), "the fixture requires a case-insensitive store")
                    self.assertTrue(self.index.samefile(index))
                    expected = ["INDEX_LINE rule.md", "ADDED rule.md"]
                    self.assertEqual([*expected, f"WOULD_WRITE {self.index.as_posix()}"], self.reindex())
                    self.assertEqual(original, index.read_bytes(), "preview must leave the index unchanged")
                    report = memory_audit.audit(self.memory_dir)
                    self.assertEqual(["rule.md"], [entry["file"] for entry in report["memories"]])
                    self.assertEqual(["rule.md"], report["unindexed_files"])
                    self.assertEqual([*expected, f"WROTE {self.index.as_posix()}"], self.reindex("--write"))
                    self.assertEqual(
                        "# Memory Index\n\nNotes stay here.\n- [rule](rule.md) — rule description\n",
                        self.index.read_text(encoding="utf-8"),
                    )
                    report = memory_audit.audit(self.memory_dir)
                    self.assertEqual(["rule.md"], [entry["file"] for entry in report["memories"]])
                    self.assertEqual([], report["unindexed_files"])
                    self.assertTrue(report["memories"][0]["indexed"])
                    self.assertEqual(1, report["index"]["entries"])
                    self.assertEqual([], report["index"]["missing_files"])
                    self.assertEqual([], report["index"]["duplicate_entries"])
                    self.assertEqual(["INDEX_LINE rule.md", "UNCHANGED"], self.reindex("--write"))
                    self.assertEqual(before, rule.read_bytes(), "memory files must never change")
                    self.assertEqual(["rule.md"], memory_audit.reindex(self.memory_dir)["entries"])
                    self.assertEqual(2, len(list(self.memory_dir.iterdir())), "no temporary file may remain")
                    self.index.unlink()

    def test_a_block_scalar_description_becomes_the_whole_hook(self) -> None:
        write(
            self.memory_dir / "folded.md",
            "---\nname: folded\ndescription: >-\n  First line of the hook\n  continues here.\n---\n\nBody.\n",
        )
        self.reindex("--write")
        self.assertEqual(
            "- [folded](folded.md) — First line of the hook continues here.\n", self.index.read_text(encoding="utf-8")
        )

    def test_derived_titles_escape_brackets_before_shared_flattening_without_truncation(self) -> None:
        title = " \tUse [café]\u00a0[設計]\u2003" + "x" * 151
        write(self.memory_dir / "bracket.md", f"---\nname: {title}\n---\nBody.\n")
        write(self.memory_dir / "stem [title].md", "Body.\n")
        before = self.snapshot()
        with mock.patch.object(memory_audit, "flat_text", wraps=flat_text) as flatten:
            result = memory_audit.reindex(self.memory_dir)
        self.assertEqual(
            f"- [Use (café) (設計) {'x' * 151}](bracket.md) — Body.\n- [stem (title)](<stem [title].md>) — Body.\n",
            result["content"],
        )
        flatten.assert_any_call(title.strip().replace("[", "(").replace("]", ")"))
        flatten.assert_any_call("stem (title)")
        self.assertEqual(before, self.snapshot())
        self.assertEqual(b"", self.index.read_bytes())

    def test_long_descriptions_become_one_short_line(self) -> None:
        description = "word " * 60
        write(self.memory_dir / "long.md", f"---\nname: long\ndescription: {description}\n---\nBody.\n")
        self.reindex("--write")
        hook = self.index.read_text(encoding="utf-8").split(" — ", 1)[1].rstrip("\n")
        self.assertLessEqual(len(hook), 150)
        self.assertTrue(hook.endswith("word..."), hook)

    def test_a_long_block_scalar_description_is_cut_like_any_other(self) -> None:
        lines = "".join(f"  line {number} of a long literal hook\n" for number in range(12))
        write(self.memory_dir / "literal.md", f"---\nname: literal\ndescription: |\n{lines}---\nBody.\n")
        self.reindex("--write")
        hook = self.index.read_text(encoding="utf-8").split(" — ", 1)[1].rstrip("\n")
        self.assertTrue(hook.startswith("line 0 of a long literal hook line 1 of"), hook)
        self.assertLessEqual(len(hook), 150)
        self.assertTrue(hook.endswith("..."), hook)
        self.assertNotIn("line 11", hook)

    def test_index_size_against_the_load_limit_is_reported(self) -> None:
        for number in range(181):
            write(self.memory_dir / f"m{number:03}.md", memory(f"m{number}", "Body."))
        self.assertIn("NEAR_LIMIT lines=181/200 bytes=", "\n".join(self.reindex()))
        for number in range(181, 201):
            write(self.memory_dir / f"m{number:03}.md", memory(f"m{number}", "Body."))
        lines = self.reindex("--write", code=1)
        self.assertIn("OVER_LIMIT lines=201/200 bytes=", "\n".join(lines))
        self.assertEqual(f"WROTE {self.index.as_posix()}", lines[-1], "an index over the limit is still written")

    def test_a_failed_write_is_the_last_line_and_leaves_no_temporary_file(self) -> None:
        write(self.memory_dir / "one.md", memory("one", "Body."))
        with mock.patch.object(os, "replace", side_effect=PermissionError(13, "Access is denied")):
            lines = self.reindex("--write", code=1)
        self.assertEqual(
            ["INDEX_LINE one.md", "ADDED one.md", f"FAILED cannot write {self.index.as_posix()}: Access is denied"],
            lines,
        )
        self.assertEqual(["MEMORY.md", "one.md"], sorted(path.name for path in self.memory_dir.iterdir()))
        self.assertEqual(b"", self.index.read_bytes())

    def test_an_unreadable_memory_is_a_failed_line(self) -> None:
        write(self.memory_dir / "one.md", memory("one", "Body."))
        # The tree reader reads a memory through Path.open and names the file it could not read.
        original = Path.open

        def opened(path: Path, *arguments: object, **options: object) -> object:
            if path.name == "one.md":
                raise PermissionError(13, "Access is denied", str(path))
            return original(path, *arguments, **options)  # type: ignore[call-overload]  # forwards open's own options

        with mock.patch.object(Path, "open", autospec=True, side_effect=opened):
            self.assertEqual([f"FAILED Access is denied: {self.memory_dir / 'one.md'}"], self.reindex(code=1))

    def test_an_entry_it_cannot_inspect_is_a_failed_line_and_nothing_is_written(self) -> None:
        # A memory whose stat fails may be one it cannot read, so the rebuild fails rather than keep it as a
        # non-memory, whether the index names it or not.
        write(self.memory_dir / "one.md", memory("one", "Body."))
        write(self.memory_dir / "two.md", memory("two", "Body."))
        self.index.write_bytes(b"- [one](one.md) \xe2\x80\x94 one description\n")
        real = os.lstat
        for name in ("one.md", "two.md"):
            denied = self.memory_dir / name

            def lstat(path: object, *arguments: object, denied: Path = denied, **keywords: object) -> os.stat_result:
                if Path(os.fsdecode(path)) == denied:  # type: ignore[arg-type]  # a path-like the stat was given
                    raise PermissionError(13, "Permission denied", os.fsdecode(path))  # type: ignore[arg-type]  # the same
                return real(path, *arguments, **keywords)  # type: ignore[arg-type]  # the same

            with self.subTest(name=name):
                with mock.patch.object(os, "lstat", lstat):
                    lines = self.reindex("--write", code=1)
                self.assertEqual([f"FAILED a memory cannot be read: {name}: Permission denied"], lines)
                self.assertEqual(b"- [one](one.md) \xe2\x80\x94 one description\n", self.index.read_bytes())

    def test_entries_that_are_no_regular_file_stay_as_written_and_are_never_added(self) -> None:
        root = self.memory_dir.parent
        self.index.write_text("- [Kept](dangling.md) — kept as written\n", encoding="utf-8")
        write(self.memory_dir / "a.md", memory("a", "Body."))
        (self.memory_dir / "sub.md").mkdir()
        write(root / "target" / "inner.md", memory("inner", "Inner."))
        directory_link(self.memory_dir / "linked.md", root / "target")
        (root / "vanished").mkdir()
        directory_link(self.memory_dir / "dangling.md", root / "vanished")
        (root / "vanished").rmdir()
        self.assertEqual(
            [
                "INDEX_LINE dangling.md",
                "INDEX_LINE a.md",
                "ADDED a.md",
                "UNREADABLE dangling.md: not a regular file",
                "UNREADABLE linked.md: not a regular file",
                "UNREADABLE sub.md: not a regular file",
                f"WROTE {self.index.as_posix()}",
            ],
            self.reindex("--write"),
        )
        self.assertEqual(
            "- [Kept](dangling.md) — kept as written\n- [a](a.md) — a description\n",
            self.index.read_text(encoding="utf-8"),
        )

    def test_a_memory_named_with_a_line_break_is_refused_and_nothing_is_written(self) -> None:
        write(self.memory_dir / "one.md", memory("one", "Body."))
        for character in NAME_BREAKS:
            name = f"bad{character}ADDED forged.md"
            with self.subTest(character=repr(character)):
                write(self.memory_dir / name, memory("bad", "Body."))
                code, output, error = run_main("reindex", "--memory-dir", str(self.memory_dir), "--write")
                self.assertEqual((1, ""), (code, error))
                self.assertEqual(
                    [f"FAILED a memory file name holds a line break, so no entry can link it: {name!r}"],
                    one_fact_per_line(self, output, ("FAILED ",)),
                )
                self.assertEqual(b"", self.index.read_bytes())
                (self.memory_dir / name).unlink()

    def test_printed_file_names_are_flattened_and_entries_keep_the_exact_target(self) -> None:
        write(self.memory_dir / "two  spaces.md", memory("two  spaces", "Body."))
        write(self.index, "- [Gone](<gone  twice.md>) — missing\n")
        code, output, error = run_main("reindex", "--memory-dir", str(self.memory_dir), "--write")
        self.assertEqual((0, ""), (code, error))
        self.assertEqual(
            [
                "INDEX_LINE two spaces.md",
                "ADDED two spaces.md",
                "DROPPED missing <gone twice.md>",
                f"WROTE {self.index.as_posix()}",
            ],
            one_fact_per_line(self, output, ("INDEX_LINE ", "ADDED ", "DROPPED ", "WROTE ")),
        )
        self.assertEqual(
            "- [two spaces](<two  spaces.md>) — two spaces description\n", self.index.read_text(encoding="utf-8")
        )


class DeleteTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(self._temporary.name)
        self.memory_dir = self.root / "memory"
        write(self.memory_dir / "keep.md", memory("keep", "Keep."))
        write(self.memory_dir / "gone.md", memory("gone", "Gone."))
        write(self.memory_dir / "other.md", memory("other", "Other."))
        write(self.memory_dir / "MEMORY.md", "- [keep](keep.md) — keep description\n")
        write(self.memory_dir / "sub" / "inner.md", memory("inner", "Inner."))
        write(self.memory_dir / "notes.txt", "Notes.\n")
        write(self.root / "outside.md", memory("outside", "Outside."))

    @override
    def tearDown(self) -> None:
        self._temporary.cleanup()

    def delete(self, *names: str) -> tuple[int, list[str]]:
        captured = io.StringIO()
        with redirect_stdout(captured):
            code = memory_audit.main(["delete", "--memory-dir", str(self.memory_dir), *names])
        return code, captured.getvalue().splitlines()

    def snapshot(self) -> dict[str, bytes]:
        return {
            path.relative_to(self.root).as_posix(): path.read_bytes() for path in self.root.rglob("*") if path.is_file()
        }

    def test_named_memories_are_deleted(self) -> None:
        index = (self.memory_dir / "MEMORY.md").read_bytes()
        self.assertEqual((0, ["DELETED gone.md", "DELETED other.md"]), self.delete("gone.md", "other.md"))
        self.assertEqual(
            ["memory/MEMORY.md", "memory/keep.md", "memory/notes.txt", "memory/sub/inner.md", "outside.md"],
            sorted(self.snapshot()),
        )
        self.assertEqual(index, (self.memory_dir / "MEMORY.md").read_bytes())

    def test_any_refused_name_deletes_nothing(self) -> None:
        refusals = {
            "../outside.md": "FAILED ../outside.md: not a file name directly inside the memory directory",
            "..\\outside.md": "FAILED ..\\outside.md: not a file name directly inside the memory directory",
            "..": "FAILED ..: not a file name directly inside the memory directory",
            str(
                self.root / "outside.md"
            ): f"FAILED {self.root / 'outside.md'}: not a file name directly inside the memory directory",
            "sub/inner.md": "FAILED sub/inner.md: not a file name directly inside the memory directory",
            "sub": "FAILED sub: not a .md file",
            "notes.txt": "FAILED notes.txt: not a .md file",
            "MEMORY.md": "FAILED MEMORY.md: the index is rebuilt with reindex, never deleted",
            "memory.md": "FAILED memory.md: the index is rebuilt with reindex, never deleted",
            "absent.md": "FAILED absent.md: no such file",
        }
        before = self.snapshot()
        for name, failure in refusals.items():
            with self.subTest(name=name):
                self.assertEqual((1, [failure]), self.delete(name))
                self.assertEqual((1, [failure]), self.delete("keep.md", name, "gone.md"))
                self.assertEqual(before, self.snapshot())

    def test_every_refusal_is_reported(self) -> None:
        before = self.snapshot()
        self.assertEqual(
            (
                1,
                [
                    "FAILED MEMORY.md: the index is rebuilt with reindex, never deleted",
                    "FAILED absent.md: no such file",
                ],
            ),
            self.delete("gone.md", "MEMORY.md", "absent.md"),
        )
        self.assertEqual(before, self.snapshot())

    def test_a_name_given_twice_is_refused(self) -> None:
        before = self.snapshot()
        self.assertEqual((1, ["FAILED KEEP.md: named more than once"]), self.delete("keep.md", "KEEP.md"))
        self.assertEqual(before, self.snapshot())

    def test_a_subdirectory_named_like_a_memory_is_refused(self) -> None:
        (self.memory_dir / "folder.md").mkdir()
        before = self.snapshot()
        self.assertEqual((1, ["FAILED folder.md: not a regular file"]), self.delete("folder.md", "gone.md"))
        self.assertEqual(before, self.snapshot())
        self.assertTrue((self.memory_dir / "folder.md").is_dir())

    def test_a_link_is_never_followed(self) -> None:
        target = self.root / "target"
        write(target / "precious.md", memory("precious", "Precious."))
        link = directory_link(self.memory_dir / "linked.md", target)
        self.assertEqual((1, ["FAILED linked.md: not a regular file"]), self.delete("linked.md", "gone.md"))
        self.assertTrue((target / "precious.md").is_file())
        self.assertTrue((self.memory_dir / "gone.md").is_file())
        self.assertTrue(link.exists())

    def test_a_read_only_memory_among_several_is_refused_before_any_is_deleted(self) -> None:
        # Windows will not delete a read-only file, so delete refuses one with the rest of its checks, everywhere.
        locked = self.memory_dir / "other.md"
        locked.chmod(stat.S_IREAD)
        before = self.snapshot()
        self.assertEqual(
            (1, ["FAILED other.md: the file is read-only; make it writable to delete it"]),
            self.delete("gone.md", "other.md", "keep.md"),
        )
        self.assertEqual(before, self.snapshot())
        # Writable again, it is a memory delete removes.
        locked.chmod(stat.S_IREAD | stat.S_IWRITE)
        self.assertEqual((0, ["DELETED gone.md", "DELETED other.md"]), self.delete("gone.md", "other.md"))

    def test_a_failure_mid_way_reports_what_was_already_deleted(self) -> None:
        unlink = Path.unlink

        def failing(path: Path, missing_ok: bool = False) -> None:
            if path.name == "other.md":
                raise PermissionError(13, "Access is denied")
            unlink(path, missing_ok)

        with mock.patch.object(Path, "unlink", autospec=True, side_effect=failing):
            self.assertEqual(
                (1, ["DELETED gone.md", "FAILED other.md: Access is denied"]),
                self.delete("gone.md", "other.md", "keep.md"),
            )
        self.assertEqual(
            [
                "memory/MEMORY.md",
                "memory/keep.md",
                "memory/notes.txt",
                "memory/other.md",
                "memory/sub/inner.md",
                "outside.md",
            ],
            sorted(self.snapshot()),
        )

    def test_a_name_holding_a_line_break_is_refused_on_one_line(self) -> None:
        for character in LINE_BREAKS:
            name = f"gone{character}DELETED keep.md"
            with self.subTest(character=repr(character)):
                if character in NAME_BREAKS:
                    write(self.memory_dir / name, memory("bad", "Bad."))
                before = self.snapshot()
                code, output, error = run_main("delete", "--memory-dir", str(self.memory_dir), name, "gone.md")
                self.assertEqual((1, ""), (code, error))
                self.assertEqual(
                    [
                        "FAILED gone DELETED keep.md: the name holds a line break, so no line can name it; "
                        "rename the file first"
                    ],
                    one_fact_per_line(self, output, ("FAILED ",)),
                )
                self.assertEqual(before, self.snapshot())

    def test_deleted_and_failed_names_are_flattened(self) -> None:
        write(self.memory_dir / "two  spaces.md", memory("two", "Two."))
        code, output, error = run_main("delete", "--memory-dir", str(self.memory_dir), "two  spaces.md")
        self.assertEqual(
            (0, ["DELETED two spaces.md"], ""), (code, one_fact_per_line(self, output, ("DELETED ",)), error)
        )
        self.assertFalse((self.memory_dir / "two  spaces.md").exists())
        with mock.patch.object(Path, "unlink", side_effect=PermissionError(13, " Access\r\n is\u2028denied ")):
            code, output, error = run_main("delete", "--memory-dir", str(self.memory_dir), "gone.md")
        self.assertEqual(
            (1, ["FAILED gone.md: Access is denied"], ""), (code, one_fact_per_line(self, output, ("FAILED ",)), error)
        )


class MemoryStoreGuardTests(unittest.TestCase):
    """audit, reindex, and delete take only a directory that is a memory store, never one inside a skills directory."""

    @override
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(self._temporary.name)
        self.home = self.root / "home"
        # The audit names the home as its --user-dir, which must be a folder.
        self.home.mkdir()
        self.skills_root = self.root / "source skills"

    @override
    def tearDown(self) -> None:
        self._temporary.cleanup()

    def populate(self, directory: Path, index: bool = True) -> dict[str, bytes]:
        write(directory / "SKILL.md", "---\nname: some-skill\ndescription: d\n---\nBody.\n")
        write(directory / "notes.md", memory("notes", "Notes."))
        if index:
            write(directory / "MEMORY.md", "- [notes](notes.md) — stale hook\n")
        return self.snapshot()

    def snapshot(self) -> dict[str, bytes]:
        return {
            path.relative_to(self.root).as_posix(): path.read_bytes() for path in self.root.rglob("*") if path.is_file()
        }

    def run_all(self, directory: Path) -> list[tuple[int, str, str]]:
        (self.root / "reports").mkdir(exist_ok=True)
        with (
            mock.patch.object(Path, "home", return_value=self.home),
            mock.patch.object(skill_roots, "SKILLS_ROOT", self.skills_root),
            mock.patch.object(tempfile, "tempdir", str(self.root / "reports")),
        ):
            return [
                run_main("audit", "--memory-dir", str(directory), "--user-dir", str(self.home)),
                run_main("reindex", "--memory-dir", str(directory), "--write"),
                run_main("delete", "--memory-dir", str(directory), "SKILL.md", "notes.md"),
            ]

    def test_a_directory_without_an_index_is_refused_and_left_alone(self) -> None:
        directory = self.root / "plain folder"
        before = self.populate(directory, index=False)
        failure = f"FAILED {directory} is not a memory directory: it holds no MEMORY.md\n"
        self.assertEqual([(1, failure, "")] * 3, self.run_all(directory))
        self.assertEqual(before, self.snapshot())

    def test_a_directory_in_the_index_place_is_refused_as_an_unreadable_index_and_left_alone(self) -> None:
        directory = self.root / "store"
        before = self.populate(directory, index=False)
        (directory / "MEMORY.md").mkdir()
        failure = f"FAILED {directory} is not a memory directory: its MEMORY.md cannot be read: not a file\n"
        self.assertEqual([(1, failure, "")] * 3, self.run_all(directory))
        self.assertEqual(before, self.snapshot())
        self.assertTrue((directory / "MEMORY.md").is_dir())

    def test_the_index_read_raises_for_a_directory_in_its_place_and_reads_no_index_as_empty(self) -> None:
        index = self.root / "MEMORY.md"
        self.assertEqual(([], []), memory_audit.index_of(memory_audit.read_index(index)))
        index.mkdir()
        with self.assertRaises(NotAFile):
            memory_audit.index_of(memory_audit.read_index(index))

    def test_a_directory_inside_a_skills_directory_is_refused_and_left_alone(self) -> None:
        for root in (self.home / ".claude" / "skills", self.home / ".agents" / "skills", self.skills_root):
            directory = root / "some-skill"
            with self.subTest(root=root):
                before = self.populate(directory)
                failure = (
                    f"FAILED {directory} is inside the skills directory {root}; "
                    "name the memory directory resolve printed\n"
                )
                self.assertEqual([(1, failure, "")] * 3, self.run_all(directory))
                self.assertEqual(before, self.snapshot())

    def test_a_memory_store_beside_a_skills_directory_is_changed(self) -> None:
        directory = self.root / "projects" / "memory"
        self.populate(directory)
        (directory / "SKILL.md").unlink()
        write(self.skills_root / "some-skill" / "SKILL.md", "---\nname: some-skill\n---\n")
        audited, reindexed, deleted = self.run_all(directory)
        self.assertEqual((0, ""), (audited[0], audited[2]))
        # The report lies in the temporary directory as private_folder judged it, resolved where it judges one.
        with mock.patch.object(tempfile, "tempdir", str(self.root / "reports")):
            reports = private_folder.temporary_directory()
        self.assertTrue(audited[1].startswith(f"REPORT {reports}"), audited[1])
        self.assertEqual((0, f"INDEX_LINE notes.md\nWROTE {(directory / 'MEMORY.md').as_posix()}\n", ""), reindexed)
        self.assertEqual((1, "FAILED SKILL.md: no such file\n", ""), deleted)
        self.assertEqual(
            "- [notes](notes.md) — notes description\n", (directory / "MEMORY.md").read_text(encoding="utf-8")
        )


class ConsoleTests(unittest.TestCase):
    def test_output_a_cp1252_console_cannot_encode_is_written_as_utf_8(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            memory_dir = Path(temporary) / "memory dir"
            write(memory_dir / "MEMORY.md", "")
            write(memory_dir / "arrow → ✓.md", memory("arrow", "Body."))
            result = subprocess.run(
                [sys.executable, "-B", memory_audit.__file__, "reindex", "--memory-dir", str(memory_dir)],
                capture_output=True,
                env={**os.environ, "PYTHONIOENCODING": "cp1252"},
                check=False,
            )
        self.assertEqual(0, result.returncode, result.stderr.decode("utf-8", "replace"))
        self.assertEqual(
            f"INDEX_LINE arrow → ✓.md\nADDED arrow → ✓.md\nWOULD_WRITE {(memory_dir / 'MEMORY.md').as_posix()}\n",
            result.stdout.decode("utf-8").replace("\r\n", "\n"),
        )


def git(*arguments: str) -> None:
    subprocess.run(["git", *arguments], check=True, capture_output=True)


# Settings text that is JSON but holds no object.
NO_OBJECTS = ("[]", '"text"', "null")


class ResolveTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(self._temporary.name)
        self.home = self.root / "home"
        self.repo = self.root / "repo"
        self.managed = self.root / "managed" / "managed-settings.json"
        self.repo.mkdir()
        git("-C", str(self.repo), "init", "-q", "-b", "main")
        git(
            "-C",
            str(self.repo),
            "-c",
            "user.name=T",
            "-c",
            "user.email=t@example.invalid",
            "commit",
            "-q",
            "--allow-empty",
            "-m",
            "init",
        )

    @override
    def tearDown(self) -> None:
        self._temporary.cleanup()

    def resolve(self, environment: dict[str, str] | None = None, repo: Path | None = None) -> dict[str, Any]:
        return memory_audit.resolve(repo or self.repo, self.home, environment or {}, self.managed)

    def derived(self, root: Path | None = None) -> Path:
        folder = memory_audit.encode_project(str((root or self.repo).resolve()))
        return self.home / ".claude" / "projects" / folder / "memory"

    def store(self, directory: Path) -> Path:
        """Make directory a memory store, one holding MEMORY.md, as every later command requires."""
        write(directory / "MEMORY.md", "")
        return directory

    def worktree_with_local_settings(self, main: Path | None = None) -> tuple[Path, Path, Path]:
        """A linked worktree of `main`, the test's repository by default, and the settings.local.json at the main
        checkout's root and in the worktree, neither written."""
        main = main or self.repo
        worktree = self.root / "wt"
        git("-C", str(main), "worktree", "add", "-q", "-b", "feature", str(worktree))
        return worktree, main / ".claude" / "settings.local.json", worktree / ".claude" / "settings.local.json"

    def test_the_local_file_at_the_main_checkouts_root_is_judged_by_the_main_checkouts_own_tracking(self) -> None:
        # The main checkout tracks its settings.local.json, so Claude Code counts it as supplied by the repository and
        # ignores its choice while reads outside the working directories are blocked. The worktree branched before
        # the file was committed, so the worktree tracks none: judged there, the choice would be the user's own.
        worktree, at_root, _ = self.worktree_with_local_settings()
        write(at_root, json.dumps({"autoMemoryDirectory": "~/memory-root"}))
        write(
            self.home / ".claude" / "settings.json",
            json.dumps({"permissions": {memory_audit.BLOCK_READS: True}}),
        )
        with mock.patch.object(memory_audit, "WORKTREE_SHARES_LOCAL_SETTINGS", True):
            self.assertEqual(str(self.home / "memory-root"), self.resolve(repo=worktree)["memory_dir"])
            git("-C", str(self.repo), "add", "-f", ".claude/settings.local.json")
            git("-C", str(self.repo), "commit", "-q", "-m", "track the local settings")
            tracked = ["git", "-C", str(worktree), "ls-files", ".claude/settings.local.json"]
            self.assertEqual("", subprocess.run(tracked, check=True, capture_output=True, encoding="utf-8").stdout)
            result = self.resolve(repo=worktree)
        self.assertIsNone(result["memory_dir"])
        self.assertIn(f"permissions.{memory_audit.BLOCK_READS} is on in user settings", result["notes"][-1])

    def test_a_worktree_reads_the_local_settings_at_the_main_checkouts_root_first(self) -> None:
        # Before, only the worktree's own file was read. Claude Code uses the file at the main checkout's root in a
        # worktree, and still reads one an earlier version left in the starting directory, the root's value winning
        # (https://code.claude.com/docs/en/settings, "Where Claude Code keeps the local file in a git repository").
        worktree, at_root, own = self.worktree_with_local_settings()
        write(at_root, json.dumps({"autoMemoryDirectory": "~/memory-root"}))
        with mock.patch.object(memory_audit, "WORKTREE_SHARES_LOCAL_SETTINGS", True):
            result = self.resolve(repo=worktree)
            self.assertEqual(str(self.home / "memory-root"), result["memory_dir"])
            self.assertIn(str(self.repo.resolve() / ".claude" / "settings.local.json"), result["source"])
            write(own, json.dumps({"autoMemoryDirectory": "~/memory-worktree"}))
            self.assertEqual(str(self.home / "memory-root"), self.resolve(repo=worktree)["memory_dir"])
            at_root.unlink()
            self.assertEqual(str(self.home / "memory-worktree"), self.resolve(repo=worktree)["memory_dir"])

    def test_a_block_on_outside_reads_in_the_main_checkouts_local_settings_counts_in_a_worktree(self) -> None:
        worktree, at_root, own = self.worktree_with_local_settings()
        write(at_root, json.dumps({"permissions": {"blockReadsOutsideWorkingDirectories": True}}))
        # A project's settings.json is always the repository's, so a block in any scope keeps its choice unused.
        write(own.with_name("settings.json"), json.dumps({"autoMemoryDirectory": "~/memory-worktree"}))
        with mock.patch.object(memory_audit, "WORKTREE_SHARES_LOCAL_SETTINGS", True):
            result = self.resolve(repo=worktree)
        self.assertIsNone(result["memory_dir"])
        self.assertIn("permissions.blockReadsOutsideWorkingDirectories is on in local settings", result["notes"][-1])

    def test_where_the_local_file_stays_put_a_worktree_reads_only_its_own(self) -> None:
        # On Windows, and where the root, its .git, or its .claude is not the user's, Claude Code keeps the file in
        # the starting directory, as when the repository's root is the home folder.
        worktree, at_root, own = self.worktree_with_local_settings()
        write(at_root, json.dumps({"autoMemoryDirectory": "~/memory-root"}))
        write(own, json.dumps({"autoMemoryDirectory": "~/memory-worktree"}))
        expected = str(self.home / "memory-worktree")
        with self.subTest("Windows"), mock.patch.object(memory_audit, "WORKTREE_SHARES_LOCAL_SETTINGS", False):
            self.assertEqual(expected, self.resolve(repo=worktree)["memory_dir"])
        root = self.repo.resolve()
        for entry in (root, root / ".git", root / ".claude"):
            with (
                self.subTest(entry=entry.name),
                mock.patch.object(memory_audit, "WORKTREE_SHARES_LOCAL_SETTINGS", True),
                mock.patch.object(memory_audit, "owned_by_user", side_effect=lambda path, entry=entry: path != entry),
            ):
                self.assertEqual(expected, self.resolve(repo=worktree)["memory_dir"])

    def test_where_the_main_checkout_is_the_home_folder_a_worktree_reads_only_its_own_local_settings(self) -> None:
        git("-C", str(self.repo), "worktree", "add", "-q", "-b", "feature", str(self.root / "wt"))
        write(self.repo / ".claude" / "settings.local.json", json.dumps({"autoMemoryDirectory": "~/memory-root"}))
        write(
            self.root / "wt" / ".claude" / "settings.local.json",
            json.dumps({"autoMemoryDirectory": str(self.root / "elsewhere")}),
        )
        with mock.patch.object(memory_audit, "WORKTREE_SHARES_LOCAL_SETTINGS", True):
            result = memory_audit.resolve(self.root / "wt", self.repo, {}, self.managed)
        self.assertEqual(str(self.root / "elsewhere"), result["memory_dir"])

    def test_the_owner_of_an_entry_is_the_user_unless_another_account_owns_it(self) -> None:
        self.assertTrue(memory_audit.owned_by_user(self.repo))
        self.assertTrue(memory_audit.owned_by_user(self.repo / "missing"))
        with mock.patch.object(private_folder, "user_id", return_value=-1):
            self.assertFalse(memory_audit.owned_by_user(self.repo))

    LONG_NAME = "-Users-" + "x" * 223

    def long_resolve(self) -> dict[str, Any]:
        """resolve for a repository whose derived folder name is LONG_NAME, 230 characters."""
        with mock.patch.object(memory_audit, "encode_project", return_value=self.LONG_NAME):
            return self.resolve()

    def test_a_derived_name_over_200_characters_is_the_one_folder_its_first_200_start(self) -> None:
        # Before, the 230-character name was used as it is, which Claude Code never names a folder: it cuts the name
        # to 200 characters and ends it with a hash of the path (https://code.claude.com/docs/en/sessions, "Where
        # transcripts are stored"), which no page documents, so the folder is found by its first 200.
        projects = self.home / ".claude" / "projects"
        folder = projects / (self.LONG_NAME[:200] + "-1a2b3c")
        (folder / "memory").mkdir(parents=True)
        (projects / self.LONG_NAME[:200]).mkdir()
        (projects / ("-Users-other" + "y" * 200)).mkdir()
        result = self.long_resolve()
        self.assertEqual((str(folder / "memory"), True), (result["memory_dir"], result["exists"]))
        self.assertIn("matched by its first 200 characters", result["source"])
        self.assertIn(
            "The derived project folder name is longer than 200 characters, which Claude Code cuts to 200 and ends "
            "with a hash it does not document; the one folder whose name starts with its first 200 was taken.",
            result["notes"],
        )

    def test_a_derived_name_over_200_characters_with_no_folder_or_several_is_left_unresolved(self) -> None:
        projects = self.home / ".claude" / "projects"
        for count in (0, 2):
            for index in range(count):
                (projects / f"{self.LONG_NAME[:200]}-{index}" / "memory").mkdir(parents=True)
            with self.subTest(count=count):
                result = self.long_resolve()
                self.assertIsNone(result["memory_dir"])
                self.assertIn(
                    "The derived project folder name is longer than 200 characters, which Claude Code cuts to 200 and "
                    f"ends with a hash it does not document, and {count} folders under {str(projects)!r} start with "
                    "its first 200, so which is this project's cannot be told.",
                    result["notes"],
                )
                self.assertEqual(
                    sorted(str(projects / f"{self.LONG_NAME[:200]}-{index}" / "memory") for index in range(count)),
                    result["candidates"],
                )

    def test_a_derived_name_over_200_characters_under_a_projects_folder_that_cannot_be_listed_is_unresolved(
        self,
    ) -> None:
        projects = self.home / ".claude" / "projects"
        projects.mkdir(parents=True)
        with stat_failing_at(projects):
            result = self.long_resolve()
        self.assertIsNone(result["memory_dir"])
        self.assertIn(
            f"The derived project folder name is longer than 200 characters, and {str(projects)!r}, where Claude Code "
            "keeps the folder it cuts to 200 and ends with a hash, cannot be read: Permission denied",
            result["notes"],
        )

    def test_default_is_derived_from_the_main_worktree_and_shared_by_worktrees(self) -> None:
        self.derived().mkdir(parents=True)
        worktree = self.root / "wt"
        git("-C", str(self.repo), "worktree", "add", "-q", "-b", "feature", str(worktree))
        for repo in (self.repo, worktree):
            with self.subTest(repo=repo.name):
                result = self.resolve(repo=repo)
                self.assertEqual(str(self.derived()), result["memory_dir"])
                self.assertTrue(result["exists"])
                self.assertIn("main worktree", result["source"])

    def test_a_repository_holding_dot_dot_is_resolved_as_the_folder_the_system_opens(self) -> None:
        # `links` leads elsewhere, beside a repository and a folder of the same names. Linux and macOS follow it before
        # the `..`, so they open those; Windows takes the `..` by name, so it opens the ones beside `links`.
        elsewhere = self.root / "elsewhere"
        (elsewhere / "deep").mkdir(parents=True)
        (elsewhere / "repo").mkdir()
        git("-C", str(elsewhere / "repo"), "init", "-q", "-b", "main")
        for folder in (self.root, elsewhere):
            (folder / "plain").mkdir()
        directory_link(self.root / "links", elsewhere / "deep")
        opened = self.root if sys.platform == "win32" else elsewhere
        for case, name in {"a repository": "repo", "a folder in no repository": "plain"}.items():
            with self.subTest(case), mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": str(self.root)}):
                spelled = f"{(self.root / 'links').as_posix()}/../{name}"
                code, stdout, stderr = run_main("resolve", "--repo", spelled, "--home", str(self.home))
                self.assertEqual((0, ""), (code, stderr), stdout)
                (repo,) = [line.removeprefix("REPO ") for line in stdout.splitlines() if line.startswith("REPO ")]
                self.assertEqual((opened / name).resolve(), Path(repo).resolve())

    def test_a_relative_repository_holding_dot_dot_is_resolved_against_the_working_directory(self) -> None:
        # The system opens `../repo` from the process's working directory, which on Linux and macOS has followed
        # `links`, so resolve names the decoy repository beside where it leads, not the repository beside `links` that
        # a shell's cd reaches, whatever $PWD says. Windows keeps the junction there and takes the `..` by name.
        elsewhere = self.root / "elsewhere"
        (elsewhere / "deep").mkdir(parents=True)
        (elsewhere / self.repo.name).mkdir()
        git("-C", str(elsewhere / self.repo.name), "init", "-q", "-b", "main")
        links = directory_link(self.root / "links", elsewhere / "deep")
        environment = {"GIT_CEILING_DIRECTORIES": str(self.root), "PWD": str(links)}
        with mock.patch.dict(os.environ, environment), chdir(links):
            keeps_link = Path.cwd() == links
            code, stdout, stderr = run_main(
                "resolve", "--repo", f"..{os.sep}{self.repo.name}", "--home", str(self.home)
            )
        self.assertEqual((0, ""), (code, stderr), stdout)
        (repo,) = [line.removeprefix("REPO ") for line in stdout.splitlines() if line.startswith("REPO ")]
        expected = self.repo if keeps_link else elsewhere / self.repo.name
        self.assertEqual(expected.resolve(), Path(repo).resolve())

    def test_missing_derived_directory_lists_candidates(self) -> None:
        other = self.home / ".claude" / "projects" / "C--elsewhere" / "memory"
        other.mkdir(parents=True)
        result = self.resolve()
        self.assertFalse(result["exists"])
        self.assertEqual([str(other)], result["candidates"])

    def test_the_candidates_are_named_in_one_order_on_every_platform(self) -> None:
        projects = self.home / ".claude" / "projects"
        expected = [str(projects / name / "memory") for name in ("C--app", "C--app-two", "C--app2")]
        for path in expected:
            Path(path).mkdir(parents=True)
        self.assertEqual(expected, self.resolve()["candidates"])

    def test_auto_memory_directory_follows_settings_precedence(self) -> None:
        scopes = {
            "user": self.home / ".claude" / "settings.json",
            "project": self.repo / ".claude" / "settings.json",
            "local": self.repo / ".claude" / "settings.local.json",
            "managed": self.managed,
        }
        for scope, path in scopes.items():
            write(path, json.dumps({"autoMemoryDirectory": f"~/memory-{scope}"}))
            result = self.resolve()
            with self.subTest(scope=scope):
                self.assertEqual(str(self.home / f"memory-{scope}"), result["memory_dir"])
                self.assertIn(f"{scope} settings", result["source"])

    RegistryValue = dict[str, Any] | str | Exception | None

    def registry(self, hklm: RegistryValue = None, hkcu: RegistryValue = None) -> Any:
        """Claude Code's registry policies, each hive's Settings value, as Windows holds them, read on every platform:
        a dict is written as its JSON, a string as it is, an exception is raised, and None is no value."""

        def policy_text(hive: str) -> str | None:
            value = {"HKLM": hklm, "HKCU": hkcu}[hive]
            if isinstance(value, Exception):
                raise value
            return json.dumps(value) if isinstance(value, dict) else value

        return registry_patches(policy_text)

    def test_managed_settings_files_merge_in_name_order_past_hidden_and_other_files(self) -> None:
        # Before, only managed-settings.json was read. Claude Code merges it first, then every *.json file in
        # managed-settings.d in alphabetical order, ignoring hidden files and files that don't end in .json, a later
        # file's single value replacing an earlier one's (https://code.claude.com/docs/en/managed-settings, "Split a
        # file-based policy across teams").
        drop_ins = self.managed.parent / "managed-settings.d"
        write(self.managed, json.dumps({"autoMemoryDirectory": "~/memory-0"}))
        write(drop_ins / "10-a.json", json.dumps({"autoMemoryDirectory": "~/memory-10"}))
        write(drop_ins / "20-b.json", json.dumps({"autoMemoryDirectory": "~/memory-20", "permissions": {}}))
        write(drop_ins / ".99-hidden.json", json.dumps({"autoMemoryDirectory": "~/memory-hidden"}))
        write(drop_ins / "99-notes.txt", json.dumps({"autoMemoryDirectory": "~/memory-text"}))
        result = self.resolve()
        self.assertEqual(str(self.home / "memory-20"), result["memory_dir"])
        self.assertEqual(
            f"autoMemoryDirectory in managed settings ({self.managed}, {drop_ins / '10-a.json'}, "
            f"{drop_ins / '20-b.json'})",
            result["source"],
        )

    def test_a_managed_settings_file_whose_name_holds_the_separator_reads_as_one_file(self) -> None:
        drop_in = self.managed.parent / "managed-settings.d" / "10-a, b.json"
        write(self.managed, "{}")
        write(drop_in, json.dumps({"autoMemoryDirectory": "~/memory-10"}))
        self.assertEqual(
            f"autoMemoryDirectory in managed settings ({self.managed}, {json.dumps(str(drop_in), ensure_ascii=False)})",
            self.resolve()["source"],
        )

    def test_managed_settings_files_merge_objects_key_by_key_and_combine_lists(self) -> None:
        # Nested blocks merge key by key, each key inside following the same rules, and two lists combine with
        # duplicates removed (https://code.claude.com/docs/en/managed-settings, "Split a file-based policy across
        # teams").
        self.assertEqual(
            {"permissions": {"allow": ["a", "b", "c"], "blockReadsOutsideWorkingDirectories": True, "deny": ["d"]}},
            memory_audit.merged_settings(
                {"permissions": {"allow": ["a", "b"], "blockReadsOutsideWorkingDirectories": True}},
                {"permissions": {"allow": ["b", "c"], "deny": ["d"]}},
            ),
        )
        self.assertEqual([{"x": 1}, {"x": 2}], memory_audit.merged_settings([{"x": 1}], [{"x": 1}, {"x": 2}]))
        (self.home / "chosen").mkdir(parents=True)
        project = self.repo / ".claude" / "settings.json"
        write(project, json.dumps({"autoMemoryDirectory": "~/chosen"}))
        drop_ins = self.managed.parent / "managed-settings.d"
        write(drop_ins / "10-a.json", json.dumps({"permissions": {"blockReadsOutsideWorkingDirectories": True}}))
        write(drop_ins / "20-b.json", json.dumps({"permissions": {"allow": ["Read"]}}))
        self.assertEqual(self.blocked_note("managed", "project", project), self.resolve()["notes"][-1])

    def test_managed_settings_of_control_keys_alone_or_null_values_do_not_count(self) -> None:
        write(self.home / ".claude" / "settings.json", json.dumps({"autoMemoryDirectory": "~/memory-user"}))
        write(self.managed, json.dumps({"managedSourcesBehavior": "first-wins", "wslInheritsWindowsSettings": True}))
        write(self.managed.parent / "managed-settings.d" / "10-a.json", json.dumps({"autoMemoryDirectory": None}))
        with self.registry(hkcu={"autoMemoryDirectory": "~/memory-hkcu"}):
            self.assertEqual(str(self.home / "memory-hkcu"), self.resolve()["memory_dir"])
        self.assertEqual(str(self.home / "memory-user"), self.resolve()["memory_dir"])

    def test_the_first_managed_source_that_delivers_a_policy_is_the_only_one_read(self) -> None:
        # Claude Code uses the highest-ranked source that delivers at least one policy key and ignores the rest: the
        # HKLM registry, then the files, then the HKCU registry (https://code.claude.com/docs/en/managed-settings,
        # "How Claude Code combines managed sources").
        write(self.home / ".claude" / "settings.json", json.dumps({"autoMemoryDirectory": "~/memory-user"}))
        write(self.managed, json.dumps({"autoMemoryDirectory": "~/memory-files"}))
        hkcu = {"autoMemoryDirectory": "~/memory-hkcu"}
        with self.registry(hklm={"autoMemoryDirectory": "~/memory-hklm"}, hkcu=hkcu):
            result = self.resolve()
        self.assertEqual(str(self.home / "memory-hklm"), result["memory_dir"])
        self.assertEqual(
            "autoMemoryDirectory in managed settings (HKLM\\SOFTWARE\\Policies\\ClaudeCode Settings)",
            result["source"],
        )
        with self.registry(hklm={"model": "chosen"}, hkcu=hkcu):
            self.assertEqual(str(self.home / "memory-user"), self.resolve()["memory_dir"])
        with self.registry(hkcu=hkcu):
            self.assertEqual(str(self.home / "memory-files"), self.resolve()["memory_dir"])

    def test_merged_managed_sources_take_the_first_admin_source_that_sets_the_directory(self) -> None:
        # With managedSourcesBehavior "merge", a single value comes from the highest-ranked source that sets it, and
        # the HKCU registry takes no part (https://code.claude.com/docs/en/managed-settings, "Compose every managed
        # source").
        write(self.managed, json.dumps({"autoMemoryDirectory": "~/memory-files"}))
        hkcu = {"autoMemoryDirectory": "~/memory-hkcu"}
        with self.registry(hklm={"managedSourcesBehavior": "merge", "model": "chosen"}, hkcu=hkcu):
            self.assertEqual(str(self.home / "memory-files"), self.resolve()["memory_dir"])
        self.managed.unlink()
        write(self.home / ".claude" / "settings.json", json.dumps({"autoMemoryDirectory": "~/memory-user"}))
        with self.registry(hklm={"managedSourcesBehavior": "merge", "model": "chosen"}, hkcu=hkcu):
            self.assertEqual(str(self.home / "memory-user"), self.resolve()["memory_dir"])

    def test_a_block_in_a_managed_source_counts_from_the_source_claude_code_reads(self) -> None:
        (self.home / "chosen").mkdir(parents=True)
        project = self.repo / ".claude" / "settings.json"
        write(project, json.dumps({"autoMemoryDirectory": "~/chosen"}))
        self.block_reads(self.managed)
        with self.registry(hklm={"model": "chosen"}):
            self.assertEqual(str(self.home / "chosen"), self.resolve()["memory_dir"])
        with self.registry(hklm={"managedSourcesBehavior": "merge", "model": "chosen"}):
            self.assertEqual(self.blocked_note("managed", "project", project), self.resolve()["notes"][-1])
        with self.registry(hklm={"permissions": {"blockReadsOutsideWorkingDirectories": True}}):
            self.assertEqual(self.blocked_note("managed", "project", project), self.resolve()["notes"][-1])

    def test_merged_managed_sources_block_where_one_blocks_whatever_another_s_permissions_hold(self) -> None:
        # Claude Code honors a true block from any source, so a merged source whose `permissions` is no object leaves
        # the repository's choice unresolved only where no source blocks, and never the user's choice.
        (self.home / "chosen").mkdir(parents=True)
        project = self.repo / ".claude" / "settings.json"
        hklm = {"managedSourcesBehavior": "merge", "permissions": "text"}
        origin = "HKLM\\SOFTWARE\\Policies\\ClaudeCode Settings"
        write(project, json.dumps({"autoMemoryDirectory": "~/chosen"}))
        self.block_reads(self.managed)
        with self.registry(hklm=hklm):
            self.assertEqual(self.blocked_note("managed", "project", project), self.resolve()["notes"][-1])
        write(self.managed, json.dumps({"model": "x"}))
        with self.registry(hklm=hklm):
            result = self.resolve()
        self.assertIsNone(result["memory_dir"])
        self.assertEqual(f"Cannot read {origin}: its permissions is not an object", result["notes"][-1])
        project.unlink()
        write(self.home / ".claude" / "settings.json", json.dumps({"autoMemoryDirectory": "~/chosen"}))
        with self.registry(hklm=hklm):
            self.assertEqual(str(self.home / "chosen"), self.resolve()["memory_dir"])

    def test_a_registry_policy_that_is_no_json_object_leaves_the_directory_unresolved(self) -> None:
        cases: tuple[tuple[str | Exception, str], ...] = (
            ("{", "Cannot read HKLM\\SOFTWARE\\Policies\\ClaudeCode Settings: "),
            ("", "Cannot read HKLM\\SOFTWARE\\Policies\\ClaudeCode Settings: "),
            (
                registry_policy.NotAPolicyString(
                    "HKLM\\SOFTWARE\\Policies\\ClaudeCode value Settings is not a string (registry type 4)"
                ),
                "Cannot read HKLM\\SOFTWARE\\Policies\\ClaudeCode ",
            ),
            *(
                (value, "Cannot read HKLM\\SOFTWARE\\Policies\\ClaudeCode Settings: its top level is not an object")
                for value in NO_OBJECTS
            ),
        )
        for value, why in cases:
            with self.subTest(value=value), self.registry(hklm=value):
                result = self.resolve()
            self.assertIsNone(result["memory_dir"])
            self.assertTrue(result["notes"][-1].startswith(why), result["notes"][-1])

    def test_a_malformed_user_registry_policy_is_passed_over_with_a_note(self) -> None:
        # "A malformed value in the user-writable HKCU registry key never blocks launch"
        # (https://code.claude.com/docs/en/managed-settings, "Find entries Claude Code dropped"), which lists the
        # malformed forms for HKLM: a value that isn't a string, is empty, or doesn't hold a JSON object.
        key = "HKCU\\SOFTWARE\\Policies\\ClaudeCode"
        not_a_string = registry_policy.NotAPolicyString(f"{key} value Settings is not a string (registry type 4)")
        derived = self.resolve()
        user = self.home / ".claude" / "settings.json"
        cases: tuple[tuple[str | Exception, str], ...] = (
            ("{", f"Cannot read {key} Settings: "),
            ("", f"Cannot read {key} Settings: "),
            (not_a_string, f"Cannot read {key} value Settings is not a string (registry type 4)"),
            *((value, f"Cannot read {key} Settings: its top level is not an object;") for value in NO_OBJECTS),
        )
        for value, why in cases:
            with self.subTest(value=value), self.registry(hkcu=value):
                user.unlink(missing_ok=True)
                result = self.resolve()
                self.assertIsNotNone(result["memory_dir"])
                self.assertEqual(derived["memory_dir"], result["memory_dir"])
                (note,) = (note for note in result["notes"] if "HKCU" in note)
                self.assertTrue(note.startswith(why), note)
                passed = "; Claude Code starts despite a malformed value there, so this audit passes it over."
                self.assertTrue(note.endswith(passed), note)
                write(user, json.dumps({"autoMemoryDirectory": "~/memory-user"}))
                result = self.resolve()
                self.assertEqual(str(self.home / "memory-user"), result["memory_dir"])
                self.assertIn(note, result["notes"])

    def test_a_managed_file_that_holds_no_object_leaves_the_directory_unresolved(self) -> None:
        # Claude Code refuses to start on a managed settings file whose top level isn't an object
        # (https://code.claude.com/docs/en/managed-settings, "Find entries Claude Code dropped").
        drop_in = self.managed.parent / "managed-settings.d" / "10-a.json"
        for file in (self.managed, drop_in):
            for value in NO_OBJECTS:
                with self.subTest(file=file.name, value=value):
                    write(self.managed, json.dumps({"autoMemoryDirectory": "~/memory-files"}))
                    write(file, value)
                    result = self.resolve()
                    self.assertIsNone(result["memory_dir"])
                    self.assertEqual(f"Cannot read {file}: its top level is not an object", result["notes"][-1])

    def test_an_empty_managed_settings_file_sets_nothing(self) -> None:
        # "An empty managed settings file counts as `{}`"
        # (https://code.claude.com/docs/en/managed-settings, "Find entries Claude Code dropped").
        derived = self.resolve()
        self.assertIsNotNone(derived["memory_dir"])
        write(self.managed, "")
        self.assertEqual(derived, self.resolve())
        with self.registry(hkcu={"autoMemoryDirectory": "~/memory-hkcu"}):
            self.assertEqual(str(self.home / "memory-hkcu"), self.resolve()["memory_dir"])
        drop_in = self.managed.parent / "managed-settings.d" / "10-a.json"
        write(drop_in, json.dumps({"autoMemoryDirectory": "~/memory-drop-in"}))
        self.assertEqual(str(self.home / "memory-drop-in"), self.resolve()["memory_dir"])

    def test_an_empty_drop_in_or_a_managed_file_of_whitespace_leaves_the_directory_unresolved(self) -> None:
        # The page names neither beside the empty managed settings file, so each is still text that is not JSON.
        drop_in = self.managed.parent / "managed-settings.d" / "10-a.json"
        for file, text in ((drop_in, ""), (self.managed, " \n"), (self.managed, "\ufeff")):
            with self.subTest(file=file.name, text=text):
                write(self.managed, json.dumps({"autoMemoryDirectory": "~/memory-files"}))
                write(file, text)
                result = self.resolve()
                self.assertIsNone(result["memory_dir"])
                self.assertTrue(result["notes"][-1].startswith(f"Cannot read {file}: "), result["notes"][-1])
                drop_in.unlink(missing_ok=True)

    def test_a_user_or_project_settings_file_that_holds_no_object_sets_nothing(self) -> None:
        derived = self.resolve()["memory_dir"]
        self.assertIsNotNone(derived)
        for file in (self.home / ".claude" / "settings.json", self.repo / ".claude" / "settings.json"):
            for value in NO_OBJECTS:
                with self.subTest(file=file, value=value):
                    write(file, value)
                    self.assertEqual(derived, self.resolve()["memory_dir"])

    def test_a_user_registry_policy_only_the_audits_own_reader_refuses_leaves_the_directory_unresolved(self) -> None:
        # Claude Code may read each of these, so the folder it names may be the one Claude Code uses, not the derived.
        chosen = '"autoMemoryDirectory": "~/memory-hkcu"'
        for value, why in (
            (f'{{{chosen}, "model": "a", "model": "b"}}', "the JSON repeats the key 'model' in one object"),
            (f'{{{chosen}, "n": 1e400}}', "the JSON holds a number too large for a float"),
            (f'{{{chosen}, "n": {"9" * 5000}}}', "the JSON holds an integer of more than 4300 digits"),
            (f'{{{chosen}, "n": {"[" * 2000}{"]" * 2000}}}', "the JSON nests deeper than the parser can read"),
            (f'{{{chosen}, "n": "\\ud800"}}', "the JSON holds a lone surrogate U+D800, which UTF-8 cannot encode"),
        ):
            with self.subTest(why=why), self.registry(hkcu=value):
                result = self.resolve()
                self.assertIsNone(result["memory_dir"])
                self.assertEqual(
                    f"Cannot read HKCU\\SOFTWARE\\Policies\\ClaudeCode Settings: {why}", result["notes"][-1]
                )

    def test_a_malformed_admin_source_leaves_the_directory_unresolved_whatever_the_user_registry_holds(self) -> None:
        hkcu = {"autoMemoryDirectory": "~/memory-hkcu"}
        with self.registry(hklm="{", hkcu=hkcu):
            self.assertIsNone(self.resolve()["memory_dir"])
        write(self.managed, "{")
        with self.registry(hkcu=hkcu):
            result = self.resolve()
        self.assertIsNone(result["memory_dir"])
        self.assertTrue(result["notes"][-1].startswith(f"Cannot read {self.managed}: "), result["notes"][-1])

    def test_a_malformed_user_registry_policy_is_not_named_where_an_admin_source_counts(self) -> None:
        write(self.managed, json.dumps({"autoMemoryDirectory": "~/memory-files"}))
        with self.registry(hkcu="{"):
            result = self.resolve()
        self.assertEqual(str(self.home / "memory-files"), result["memory_dir"])
        self.assertFalse([note for note in result["notes"] if "HKCU" in note])

    def test_a_user_registry_policy_that_cannot_be_read_fails_naming_it(self) -> None:
        # The page speaks of a malformed value only, so one this audit is denied may still choose the folder.
        denied = PermissionError(13, "Access is denied")
        with self.registry(hkcu=denied), self.assertRaises(PermissionError) as context:
            self.resolve()
        self.assertEqual(
            "cannot read the managed policy HKCU\\SOFTWARE\\Policies\\ClaudeCode Settings: Access is denied",
            context.exception.strerror,
        )

    def test_a_registry_policy_that_cannot_be_read_fails_naming_it(self) -> None:
        denied = PermissionError(13, "Access is denied")
        with self.registry(hklm=denied), self.assertRaises(PermissionError) as context:
            self.resolve()
        self.assertEqual(
            "cannot read the managed policy HKLM\\SOFTWARE\\Policies\\ClaudeCode Settings: Access is denied",
            context.exception.strerror,
        )

    def test_an_answer_on_wsl_says_the_windows_managed_settings_it_cannot_read_may_apply(self) -> None:
        # On WSL, Claude Code inherits the Windows managed settings when wslInheritsWindowsSettings is on
        # (https://code.claude.com/docs/en/managed-settings, "How Claude Code combines managed sources"); the audit
        # does not read the Windows side, so every answer there says they may win.
        note = (
            "On WSL, Claude Code inherits the Windows managed settings when wslInheritsWindowsSettings is on; this "
            "audit cannot read them, and they win over every settings file when they apply."
        )
        with mock.patch.object(memory_audit, "UNDER_WSL", True):
            self.assertIn(note, self.resolve()["notes"])
            write(self.managed, json.dumps({"autoMemoryDirectory": "~/memory-files"}))
            self.assertIn(note, self.resolve()["notes"])
        with mock.patch.object(memory_audit, "UNDER_WSL", False):
            self.assertNotIn(note, self.resolve()["notes"])

    def test_every_answer_says_a_managed_source_the_audit_cannot_read_wins_over_the_settings_files(self) -> None:
        note = (
            "A managed source this audit cannot read, server-managed settings or a macOS configuration profile, wins "
            "over every settings file when the machine has one, and a --settings file passed when Claude Code starts "
            "can also set autoMemoryDirectory; this audit cannot see either."
        )
        self.assertIn(note, self.resolve()["notes"])
        write(self.managed, json.dumps({"autoMemoryDirectory": "~/memory-files"}))
        self.assertIn(note, self.resolve()["notes"])

    def test_a_missing_settings_named_directory_lists_candidates(self) -> None:
        other = self.home / ".claude" / "projects" / "C--elsewhere" / "memory"
        other.mkdir(parents=True)
        write(self.home / ".claude" / "settings.json", json.dumps({"autoMemoryDirectory": "~/memory-user"}))
        result = self.resolve()
        self.assertEqual(str(self.home / "memory-user"), result["memory_dir"])
        self.assertFalse(result["exists"])
        self.assertEqual([str(other)], result["candidates"])

    def test_an_existing_directory_lists_no_candidates(self) -> None:
        (self.home / ".claude" / "projects" / "C--elsewhere" / "memory").mkdir(parents=True)
        self.store(self.home / "memory-user")
        self.store(self.derived())
        with self.subTest(source="derived"):
            self.assertNotIn("candidates", self.resolve())
        write(self.home / ".claude" / "settings.json", json.dumps({"autoMemoryDirectory": "~/memory-user"}))
        with self.subTest(source="settings"):
            result = self.resolve()
            self.assertTrue(result["exists"])
            self.assertNotIn("candidates", result)

    def test_a_memory_directory_whose_stat_fails_is_refused_with_the_candidates_rather_than_missing(self) -> None:
        other = self.home / ".claude" / "projects" / "C--elsewhere" / "memory"
        other.mkdir(parents=True)
        settings = self.home / ".claude" / "settings.json"
        write(settings, json.dumps({"autoMemoryDirectory": "~/memory-user"}))
        for source, directory in (("settings", self.home / "memory-user"), ("derived", self.derived())):
            with self.subTest(source=source):
                if source == "derived":
                    settings.unlink()
                self.store(directory)
                with stat_failing_at(directory):
                    result = self.resolve()
                self.assertEqual(str(directory), result["memory_dir"])
                self.assertEqual(
                    (True, f"{directory} cannot be examined: Permission denied", [str(other)]),
                    (result["exists"], result.get("refused"), result.get("candidates")),
                )

    def test_a_file_in_the_memory_directorys_place_is_refused_as_not_a_folder_rather_than_missing(self) -> None:
        other = self.home / ".claude" / "projects" / "C--elsewhere" / "memory"
        other.mkdir(parents=True)
        settings = self.home / ".claude" / "settings.json"
        write(settings, json.dumps({"autoMemoryDirectory": "~/memory-user"}))
        for source, directory in (("settings", self.home / "memory-user"), ("derived", self.derived())):
            with self.subTest(source=source):
                if source == "derived":
                    settings.unlink()
                write(directory, "not a folder")
                result = self.resolve()
                self.assertEqual(
                    (str(directory), True, f"{directory} is not a folder", [str(other)]),
                    (result["memory_dir"], result["exists"], result.get("refused"), result.get("candidates")),
                )
                self.assertEqual([], [note for note in result["notes"] if note.startswith("Left out")])
                directory.unlink()

    def test_a_link_to_nothing_in_the_memory_directorys_place_is_missing(self) -> None:
        directory = self.derived()
        directory.parent.mkdir(parents=True)
        target = self.home / "gone"
        target.mkdir()
        directory_link(directory, target)
        target.rmdir()
        result = self.resolve()
        self.assertEqual((False, None), (result["exists"], result.get("refused")))

    def test_a_candidate_whose_stat_fails_is_left_out_with_a_note(self) -> None:
        projects = self.home / ".claude" / "projects"
        other = projects / "C--elsewhere" / "memory"
        other.mkdir(parents=True)
        locked = projects / "C--locked" / "memory"
        locked.mkdir(parents=True)
        with stat_failing_at(locked):
            result = self.resolve()
        self.assertEqual([str(other)], result["candidates"])
        self.assertIn(
            f"Left out a memory directory that cannot be looked at: {str(locked)!r}: Permission denied",
            result["notes"],
        )
        with stat_failing_at(projects):
            result = self.resolve()
        self.assertEqual([], result["candidates"])
        self.assertIn(
            f"Left out the memory directories under {str(projects)!r}, which cannot be read: Permission denied",
            result["notes"],
        )

    def test_a_file_in_the_place_of_the_projects_folder_lists_no_candidates_and_no_note(self) -> None:
        write(self.home / ".claude" / "projects", "notes\n")
        result = self.resolve()
        self.assertEqual((False, []), (result["exists"], result["candidates"]))
        self.assertEqual([], [note for note in result["notes"] if note.startswith("Left out")])

    def test_an_unusable_settings_value_lists_candidates(self) -> None:
        other = self.home / ".claude" / "projects" / "C--elsewhere" / "memory"
        other.mkdir(parents=True)
        write(self.home / ".claude" / "settings.json", json.dumps({"autoMemoryDirectory": "relative/path"}))
        result = self.resolve()
        self.assertIsNone(result["memory_dir"])
        self.assertEqual([str(other)], result["candidates"])

    def test_without_a_managed_settings_file_no_managed_scope_is_read_and_a_note_says_so(self) -> None:
        write(self.managed, json.dumps({"autoMemoryDirectory": "~/memory-managed"}))
        write(self.home / ".claude" / "settings.json", json.dumps({"autoMemoryDirectory": "~/memory-user"}))
        result = memory_audit.resolve(self.repo, self.home, {}, None)
        self.assertEqual(str(self.home / "memory-user"), result["memory_dir"])
        note = (
            "The Program Files folder is not named by an absolute path, so managed settings were not read; one there "
            "can set autoMemoryDirectory."
        )
        self.assertIn(note, result["notes"])
        self.assertNotIn(note, self.resolve()["notes"])

    def test_project_directory_name_and_config_dir_are_honored(self) -> None:
        config = self.root / "config"
        result = self.resolve({"CLAUDE_CONFIG_DIR": str(config), "CLAUDE_CODE_PROJECT_DIR_NAME": "shared"})
        self.assertEqual(str(config / "projects" / "shared" / "memory"), result["memory_dir"])
        self.assertEqual("CLAUDE_CODE_PROJECT_DIR_NAME", result["source"])
        result = self.resolve({"CLAUDE_CONFIG_DIR": str(config), "CLAUDE_CODE_PROJECT_DIR_NAME": "work_1-a" + "b" * 56})
        self.assertEqual(str(config / "projects" / ("work_1-a" + "b" * 56) / "memory"), result["memory_dir"])

    def test_a_project_directory_name_without_a_config_dir_is_ignored_and_the_name_derived(self) -> None:
        # Before, the name was honored without CLAUDE_CONFIG_DIR, which Claude Code ignores it without
        # (https://code.claude.com/docs/en/sessions, "Name the project directory yourself").
        result = self.resolve({"CLAUDE_CODE_PROJECT_DIR_NAME": "shared"})
        self.assertEqual(str(self.derived()), result["memory_dir"])
        self.assertIn("main worktree", result["source"])
        self.assertIn(
            "CLAUDE_CODE_PROJECT_DIR_NAME is set, but Claude Code ignores it while CLAUDE_CONFIG_DIR is unset, so the "
            "name was derived.",
            result["notes"],
        )

    def test_a_project_directory_name_claude_code_does_not_accept_is_ignored_and_the_name_derived(self) -> None:
        # Before, `..` named the configuration directory itself, outside projects/, and `a/b` a folder below another
        # project's. Claude Code takes 1 to 64 letters, digits, hyphens, or underscores that name no Windows device.
        config = self.root / "config"
        derived = config / "projects" / memory_audit.encode_project(str(self.repo.resolve())) / "memory"
        for name in ("..", "a/b", "", "a" * 65, "CON", "com1", "dots.name", "sp ace"):
            with self.subTest(name=name):
                result = self.resolve({"CLAUDE_CONFIG_DIR": str(config), "CLAUDE_CODE_PROJECT_DIR_NAME": name})
                self.assertEqual(str(derived), result["memory_dir"])
                self.assertIn("main worktree", result["source"])
                self.assertIn(
                    "CLAUDE_CODE_PROJECT_DIR_NAME is not 1 to 64 letters, digits, hyphens, or underscores naming no "
                    f"Windows device, so Claude Code ignores it and the name was derived: {name!r}",
                    result["notes"],
                )

    def test_a_config_dir_that_is_not_an_absolute_path_fails_resolve_on_one_line(self) -> None:
        # Before, resolve named a memory directory under the folder it names relative to its working directory.
        for value in RELATIVE_VALUES:
            with (
                self.subTest(value=value),
                mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": str(self.root), CONFIG: value}),
                mock.patch.object(memory_audit, "managed_settings_path", return_value=self.managed),
            ):
                code, stdout, stderr = run_main("resolve", "--repo", str(self.repo), "--home", str(self.home))
            self.assertEqual((1, config_refusal(value), ""), (code, stdout, stderr))

    SETTINGS_NOTE = (
        "NOTE A managed source this audit cannot read, server-managed settings or a macOS configuration profile, wins "
        "over every settings file when the machine has one, and a --settings file passed when Claude Code starts can "
        "also set autoMemoryDirectory; this audit cannot see either."
    )
    DERIVED_NOTE = "NOTE The directory name is derived by convention; confirm it before changing anything."

    def resolve_lines(self, *arguments: str, cwd: Path | None = None, code: int = 0) -> list[str]:
        """Run resolve from cwd with no Claude Code environment overrides and the test's managed settings, holding
        its output to one fact per line."""
        with (
            mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": str(self.root)}),
            mock.patch.object(Path, "cwd", return_value=cwd or self.repo),
            mock.patch.object(memory_audit, "managed_settings_path", return_value=self.managed),
        ):
            for name in ("CLAUDE_CONFIG_DIR", "CLAUDE_CODE_PROJECT_DIR_NAME"):
                os.environ.pop(name, None)
            result = run_main("resolve", "--home", str(self.home), *arguments)
        self.assertEqual((code, ""), (result[0], result[2]), result[1])
        return one_fact_per_line(self, result[1], RESOLVE_LABELS)

    def test_a_settings_value_holding_a_line_break_is_refused_on_one_line(self) -> None:
        user = self.home / ".claude" / "settings.json"
        # The project's settings are named under the repository root git reports, which is the long form of a
        # temporary directory Windows may give by its short name.
        for scope, settings, shown in (
            ("user", user, user),
            ("project", self.repo / ".claude" / "settings.json", self.repo.resolve() / ".claude" / "settings.json"),
        ):
            for character in LINE_BREAKS:
                value = f"~/forged{character}SOURCE autoMemoryDirectory in user settings ({user}){character}EXISTS yes"
                with self.subTest(scope=scope, character=repr(character)):
                    write(settings, json.dumps({"autoMemoryDirectory": value}))
                    self.assertEqual(
                        [
                            f"REPO {self.repo.resolve()}",
                            "NO_MEMORY_DIR",
                            self.SETTINGS_NOTE,
                            f"NOTE autoMemoryDirectory in {shown} holds a line break: {flat_text(repr(value))}",
                        ],
                        self.resolve_lines(),
                    )
            settings.unlink()

    def test_a_settings_value_a_line_cannot_print_as_it_is_is_refused_naming_the_setting(self) -> None:
        # The directory printed would name another folder, and the note names the setting that chose it.
        user = self.home / ".claude" / "settings.json"
        for value in ("~/zero" + chr(0x200D) + "width", "~/hangul" + chr(0x3164) + "filler", "~/trailing "):
            with self.subTest(value=ascii(value)):
                write(user, json.dumps({"autoMemoryDirectory": value}))
                self.assertEqual(
                    [
                        f"REPO {self.repo.resolve()}",
                        "NO_MEMORY_DIR",
                        self.SETTINGS_NOTE,
                        f"NOTE autoMemoryDirectory in {user} holds a character a line shows only as a space or an "
                        f"escape, or ends in whitespace a line drops: {flat_text(repr(value))}",
                    ],
                    self.resolve_lines(),
                )

    def test_a_memory_directory_double_quotes_do_not_keep_is_refused_naming_the_character(self) -> None:
        # A repository's own settings can choose the directory, which the skill passes back as --memory-dir
        # "<memory dir>", where a shell would run `$(...)`.
        project = self.repo / ".claude" / "settings.json"
        held = {"$(mkdir pwned)": "a dollar sign", "`mkdir pwned`": "a backtick", "\u201c": "a curly double quote"}
        if sys.platform != "win32":
            held |= {'"': "a double quote", "\\": "a backslash"}
        for text, name in held.items():
            value = f"~/notes{text}"
            with self.subTest(value=value):
                write(self.home / f"notes{text}" / "MEMORY.md", "")
                write(project, json.dumps({"autoMemoryDirectory": value}))
                shown = project.resolve()
                self.assertEqual(
                    [
                        f"REPO {self.repo.resolve()}",
                        "NO_MEMORY_DIR",
                        self.SETTINGS_NOTE,
                        f"NOTE autoMemoryDirectory in {shown} holds {name}, which a command cannot pass back in double "
                        f"quotes: {flat_text(repr(value))}",
                    ],
                    self.resolve_lines(),
                )

    def test_a_project_directory_name_holding_a_line_break_is_ignored_on_one_line(self) -> None:
        # Before, such a name was honored, and the directory it named was refused as one a line cannot print. Claude
        # Code ignores it as no name it accepts, so the note naming it holds to one line.
        config = self.root / "config"
        derived = config / "projects" / memory_audit.encode_project(str(self.repo.resolve())) / "memory"
        for name in [f"shared{character}EXISTS yes" for character in LINE_BREAKS] + ["pro" + chr(0x200C) + "ject"]:
            with self.subTest(name=ascii(name)):
                result = self.resolve({"CLAUDE_CONFIG_DIR": str(config), "CLAUDE_CODE_PROJECT_DIR_NAME": name})
                lines = one_fact_per_line(
                    self, "\n".join(memory_audit.resolve_lines(self.repo, result)) + "\n", RESOLVE_LABELS
                )
                self.assertIn(f"MEMORY_DIR {derived}", lines)
                self.assertIn(
                    "NOTE CLAUDE_CODE_PROJECT_DIR_NAME is not 1 to 64 letters, digits, hyphens, or underscores naming "
                    f"no Windows device, so Claude Code ignores it and the name was derived: {flat_text(repr(name))}",
                    lines,
                )

    def test_a_candidate_holding_a_line_break_is_left_out_with_a_note(self) -> None:
        projects = self.home / ".claude" / "projects"
        (projects / "C--elsewhere" / "memory").mkdir(parents=True)
        for character in NAME_BREAKS:
            (projects / f"C--x{character}CANDIDATE forged" / "memory").mkdir(parents=True)
        lines = self.resolve_lines()
        self.assertEqual(
            [f"CANDIDATE {projects / 'C--elsewhere' / 'memory'}"],
            [line for line in lines if line.startswith("CANDIDATE ")],
        )
        left_out = sorted(str(projects / f"C--x{character}CANDIDATE forged" / "memory") for character in NAME_BREAKS)
        self.assertEqual(
            [
                f"NOTE Left out a memory directory whose path holds a line break: {flat_text(repr(path))}"
                for path in left_out
            ],
            [line for line in lines if line.startswith("NOTE Left out")],
        )

    def test_a_candidate_a_line_cannot_print_as_it_is_is_left_out_with_a_note(self) -> None:
        projects = self.home / ".claude" / "projects"
        (projects / "C--elsewhere" / "memory").mkdir(parents=True)
        hidden = projects / ("C--pro" + chr(0x200D) + "ject") / "memory"
        hidden.mkdir(parents=True)
        lines = self.resolve_lines()
        self.assertEqual(
            [f"CANDIDATE {projects / 'C--elsewhere' / 'memory'}"],
            [line for line in lines if line.startswith("CANDIDATE ")],
        )
        self.assertEqual(
            [f"NOTE Left out a memory directory whose path {UNPRINTABLE}: {flat_text(repr(str(hidden)))}"],
            [line for line in lines if line.startswith("NOTE Left out")],
        )

    def test_a_repository_path_a_line_cannot_print_as_it_is_is_a_failed_line(self) -> None:
        for name in ("pro" + chr(0x200C) + "ject", "hangul" + chr(0x3164) + "filler", "trailing "):
            repo = self.root / name
            with self.subTest(name=ascii(name)):
                self.assertEqual(
                    [f"FAILED the repository path {UNPRINTABLE}: {flat_text(repr(str(repo)))}"],
                    self.resolve_lines("--repo", str(repo), code=1),
                )

    def test_a_working_directory_whose_repository_a_line_cannot_print_as_it_is_is_a_failed_line(self) -> None:
        # With no --repo the repository is the working directory's top level, which is held to the same rule.
        for name in ("pro" + chr(0x200C) + "ject", "hangul" + chr(0x3164) + "filler"):
            repo = self.root / name
            (repo / "src").mkdir(parents=True)
            git("-C", str(repo), "init", "-q", "-b", "main")
            with self.subTest(name=ascii(name)):
                self.assertEqual(
                    [f"FAILED the repository path {UNPRINTABLE}: {flat_text(repr(str(repo.resolve())))}"],
                    self.resolve_lines(cwd=repo / "src", code=1),
                )

    def test_a_repository_path_holding_a_line_break_is_a_failed_line(self) -> None:
        for character in LINE_BREAKS:
            repo = self.root / f"re{character}REPO forged"
            with self.subTest(character=repr(character)):
                self.assertEqual(
                    [f"FAILED the repository path holds a line break: {flat_text(repr(str(repo)))}"],
                    self.resolve_lines("--repo", str(repo), code=1),
                )

    def test_the_source_is_flattened(self) -> None:
        for character in LINE_BREAKS:
            result = {
                "memory_dir": "memory dir",
                "source": f"settings{character}EXISTS yes",
                "exists": True,
                "notes": [],
            }
            with self.subTest(character=repr(character)):
                self.assertEqual(
                    [f"REPO {self.repo}", "MEMORY_DIR memory dir", "SOURCE settings EXISTS yes", "EXISTS yes"],
                    one_fact_per_line(
                        self, "\n".join(memory_audit.resolve_lines(self.repo, result)) + "\n", RESOLVE_LABELS
                    ),
                )

    def block_reads(self, path: Path, value: object = True, **settings: object) -> None:
        write(path, json.dumps({**settings, "permissions": {"blockReadsOutsideWorkingDirectories": value}}))

    def blocked_note(self, by: str, scope: str, path: Path) -> str:
        return (
            f"permissions.blockReadsOutsideWorkingDirectories is on in {by} settings, so Claude Code loads no auto "
            f"memory from {str(self.home / 'chosen')!r}, which autoMemoryDirectory in {scope} settings ({path}) "
            "chooses, and saves none to it."
        )

    def test_a_repository_choice_is_not_used_while_reads_outside_are_blocked(self) -> None:
        (self.home / "chosen").mkdir(parents=True)
        project = self.repo / ".claude" / "settings.json"
        other = self.home / ".claude" / "projects" / "C--elsewhere" / "memory"
        other.mkdir(parents=True)
        for by, path in (
            ("managed", self.managed),
            ("local", self.repo / ".claude" / "settings.local.json"),
            ("project", project),
            ("user", self.home / ".claude" / "settings.json"),
        ):
            with self.subTest(by=by):
                write(project, json.dumps({"autoMemoryDirectory": "~/chosen"}))
                self.block_reads(path, **({"autoMemoryDirectory": "~/chosen"} if path == project else {}))
                result = self.resolve()
                self.assertIsNone(result["memory_dir"])
                self.assertEqual([str(other)], result["candidates"])
                self.assertEqual(self.blocked_note(by, "project", project), result["notes"][-1])
                path.unlink()

    def test_only_a_true_block_from_any_scope_counts(self) -> None:
        (self.home / "chosen").mkdir(parents=True)
        project = self.repo / ".claude" / "settings.json"
        write(project, json.dumps({"autoMemoryDirectory": "~/chosen"}))
        self.block_reads(self.managed, value=False)
        self.block_reads(self.home / ".claude" / "settings.json", value="true")
        self.assertEqual(str(self.home / "chosen"), self.resolve()["memory_dir"])
        self.block_reads(self.home / ".claude" / "settings.json")
        self.assertEqual(self.blocked_note("user", "project", project), self.resolve()["notes"][-1])

    def test_permissions_of_another_kind_leave_the_directory_unresolved_by_name(self) -> None:
        (self.home / "chosen").mkdir(parents=True)
        project = self.repo / ".claude" / "settings.json"
        user = self.home / ".claude" / "settings.json"
        for permissions in ("text", ["blockReadsOutsideWorkingDirectories"], None):
            with self.subTest(permissions=permissions):
                write(project, json.dumps({"autoMemoryDirectory": "~/chosen"}))
                write(user, json.dumps({"permissions": permissions}))
                result = self.resolve()
                self.assertIsNone(result["memory_dir"])
                self.assertEqual(f"Cannot read {user}: its permissions is not an object", result["notes"][-1])

    def test_managed_permissions_of_another_kind_leave_unresolved_only_a_repository_s_choice(self) -> None:
        # The skill reference: a `permissions` that is not an object leaves unresolved "a directory a repository's
        # settings choose", whose use the block on outside reads decides. The managed sources are read before any
        # choice, so their `permissions` must not decide the folders no block applies to.
        (self.home / "chosen").mkdir(parents=True)
        project = self.repo / ".claude" / "settings.json"
        user = self.home / ".claude" / "settings.json"
        for permissions in ("text", ["blockReadsOutsideWorkingDirectories"]):
            with self.subTest(permissions=permissions):
                write(self.managed, json.dumps({"model": "x", "permissions": permissions}))
                # Nothing chooses a folder, so Claude Code derives one.
                self.assertEqual(str(self.derived()), self.resolve()["memory_dir"])
                # The user's settings choose one.
                write(user, json.dumps({"autoMemoryDirectory": "~/chosen"}))
                self.assertEqual(str(self.home / "chosen"), self.resolve()["memory_dir"])
                user.unlink()
                # The managed settings choose one themselves.
                write(self.managed, json.dumps({"autoMemoryDirectory": "~/chosen", "permissions": permissions}))
                self.assertEqual(str(self.home / "chosen"), self.resolve()["memory_dir"])
                # A repository's settings choose one, which the block decides.
                write(self.managed, json.dumps({"model": "x", "permissions": permissions}))
                write(project, json.dumps({"autoMemoryDirectory": "~/chosen"}))
                result = self.resolve()
                self.assertIsNone(result["memory_dir"])
                self.assertEqual(f"Cannot read {self.managed}: its permissions is not an object", result["notes"][-1])
                project.unlink()

    def test_an_untracked_local_choice_is_the_user_own_and_used(self) -> None:
        (self.home / "chosen").mkdir(parents=True)
        local = self.repo / ".claude" / "settings.local.json"
        write(local, json.dumps({"autoMemoryDirectory": "~/chosen"}))
        self.block_reads(self.home / ".claude" / "settings.json")
        result = self.resolve()
        self.assertEqual(str(self.home / "chosen"), result["memory_dir"])
        self.assertEqual(
            [
                self.SETTINGS_NOTE.removeprefix("NOTE "),
                "Claude Code honors a repository-level autoMemoryDirectory only after the folder is trusted.",
            ],
            result["notes"],
        )
        for supplied, patch in (
            ("tracked", None),
            ("a link", mock.patch.object(TreeReader, "is_link", return_value=True)),
            # git answers the main worktree, so only the listing of tracked files fails.
            (
                "unknown to git",
                mock.patch.object(GitClient, "output", autospec=True, side_effect=ls_files_failing(GitClient.output)),
            ),
            # A folder whose own metadata cannot be read cannot tell either.
            (
                "unreadable",
                mock.patch.object(TreeReader, "is_link", side_effect=PermissionError(13, "no")),
            ),
        ):
            with self.subTest(supplied=supplied):
                if patch is None:
                    git("-C", str(self.repo), "add", "--force", ".claude/settings.local.json")
                    result = self.resolve()
                    git("-C", str(self.repo), "rm", "--cached", "-q", ".claude/settings.local.json")
                else:
                    with patch:
                        result = self.resolve()
                self.assertIsNone(result["memory_dir"])
                self.assertEqual(self.blocked_note("user", "local", local), result["notes"][-1])

    def test_a_local_choice_tracked_under_another_case_is_the_repository_own(self) -> None:
        # Claude Code asks git with a case-ignoring pathspec, since a disk that ignores case opens the tracked file
        # under the name it reads. The index entries are written directly, so the test runs on every disk.
        (self.home / "chosen").mkdir(parents=True)
        local = self.repo / ".claude" / "settings.local.json"
        write(local, json.dumps({"autoMemoryDirectory": "~/chosen"}))
        self.block_reads(self.home / ".claude" / "settings.json")
        blob = subprocess.run(
            ["git", "-C", str(self.repo), "hash-object", "-w", str(local)],
            check=True,
            capture_output=True,
            encoding="utf-8",
        ).stdout.strip()
        for tracked in (".claude/SETTINGS.LOCAL.JSON", ".CLAUDE/settings.local.json", ".Claude/Settings.Local.Json"):
            with self.subTest(tracked=tracked):
                git("-C", str(self.repo), "update-index", "--add", "--cacheinfo", f"100644,{blob},{tracked}")
                try:
                    self.assertTrue(memory_audit.repository_supplied(self.repo, "local"))
                    result = self.resolve()
                finally:
                    git("-C", str(self.repo), "update-index", "--force-remove", tracked)
                self.assertIsNone(result["memory_dir"])
                self.assertEqual(self.blocked_note("user", "local", local), result["notes"][-1])

    def test_local_settings_through_a_linked_claude_folder_are_the_repository_own(self) -> None:
        # Claude Code counts the file the repository's when .claude is a link, and Node reads a junction as one.
        self.assertFalse(memory_audit.repository_supplied(self.repo, "local"))
        outside = self.home / "outside"
        outside.mkdir(parents=True)
        claude = self.repo / ".claude"
        if claude.exists():
            claude.rename(self.home / "moved-claude")
        directory_link(claude, outside)
        self.assertTrue(memory_audit.repository_supplied(self.repo, "local"))

    def test_local_settings_git_cannot_tell_about_are_the_repository_own(self) -> None:
        local = self.repo / ".claude" / "settings.local.json"
        write(local, "{}")
        self.assertFalse(memory_audit.repository_supplied(self.repo, "local"), "untracked")
        git("-C", str(self.repo), "add", "--force", ".claude/settings.local.json")
        self.assertTrue(memory_audit.repository_supplied(self.repo, "local"), "tracked")
        git("-C", str(self.repo), "rm", "--cached", "-q", ".claude/settings.local.json")
        (self.repo / ".git" / "config").write_text("[core\nbogus\n", encoding="utf-8")
        self.assertTrue(memory_audit.repository_supplied(self.repo, "local"), "a configuration git cannot parse")

    def test_local_settings_in_no_repository_are_the_users(self) -> None:
        plain = self.root / "plain folder"
        write(plain / ".claude" / "settings.local.json", "{}")
        with mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": str(self.root)}):
            self.assertFalse(memory_audit.repository_supplied(plain, "local"))

    def test_the_main_worktree_core_worktree_names_is_read_whole(self) -> None:
        common = self.root / "shared git"
        paths = [self.root / "linked", self.root / "shared git" / "worktrees" / "linked", common]

        def main_worktree_given(configured: str | None) -> Path | None:
            with (
                mock.patch.object(GitClient, "rev_parse_paths", return_value=paths),
                mock.patch.object(GitClient, "quiet_output", return_value=configured),
            ):
                return memory_audit.main_worktree(self.root / "linked")

        # Only the line end git prints is cut: a name may end in another space or in any letter.
        self.assertEqual((common / "../work\tX").resolve(), main_worktree_given("../work\tX\r\n"))
        self.assertEqual((common / "../work\t").resolve(), main_worktree_given("../work\t\n"))
        with self.assertRaises(GitError) as context:
            main_worktree_given("\r\n")
        self.assertEqual(f"git config gave core.worktree in {common / 'config'} an empty value", str(context.exception))
        with self.assertRaises(memory_audit.UnknownMainWorktree):
            main_worktree_given(None)

    def test_a_shared_git_directory_spelled_in_another_case_is_the_main_worktree_s_where_it_folds(self) -> None:
        # git names the shared Git directory as it was given, so on a folding file system .GIT is the main
        # worktree's own; on a case-sensitive one it is another folder, read through core.worktree.
        main = self.root / "main"
        common = main / ".GIT"
        common.mkdir(parents=True)
        paths = [self.root / "linked", common / "worktrees" / "linked", common]
        for folds in (True, False):
            with (
                self.subTest(folds=folds),
                mock.patch.dict(path_keys._FOLDS_CASE, {str(main): folds}),
                mock.patch.object(GitClient, "rev_parse_paths", return_value=paths),
                mock.patch.object(GitClient, "quiet_output", return_value=None),
            ):
                if folds:
                    self.assertEqual(main, memory_audit.main_worktree(self.root / "linked"))
                else:
                    with self.assertRaises(memory_audit.UnknownMainWorktree):
                        memory_audit.main_worktree(self.root / "linked")

    def test_a_used_repository_choice_states_the_block_rule(self) -> None:
        self.store(self.home / "chosen")
        project = self.repo / ".claude" / "settings.json"
        write(project, json.dumps({"autoMemoryDirectory": "~/chosen"}))
        self.assertEqual(
            [
                f"REPO {self.repo.resolve()}",
                f"MEMORY_DIR {self.home / 'chosen'}",
                f"SOURCE autoMemoryDirectory in project settings ({project.resolve()})",
                "EXISTS yes",
                self.SETTINGS_NOTE,
                "NOTE Claude Code honors a repository-level autoMemoryDirectory only after the folder is trusted.",
                "NOTE Claude Code ignores it while permissions.blockReadsOutsideWorkingDirectories is on, which a "
                "--settings file can set.",
            ],
            self.resolve_lines(),
        )
        write(self.home / ".claude" / "settings.json", json.dumps({"autoMemoryDirectory": "~/chosen"}))
        project.unlink()
        self.block_reads(self.managed)
        self.assertEqual(str(self.home / "chosen"), self.resolve()["memory_dir"], "a user's choice is not blocked")

    def test_command_line_defaults_to_the_current_repository(self) -> None:
        self.store(self.derived())
        (self.repo / "src" / "deep").mkdir(parents=True)
        root = self.repo.resolve()
        expected = [
            f"REPO {root}",
            f"MEMORY_DIR {self.derived()}",
            f"SOURCE derived from the repository's main worktree ({root})",
            "EXISTS yes",
            self.SETTINGS_NOTE,
            self.DERIVED_NOTE,
        ]
        self.assertEqual(expected, self.resolve_lines(cwd=self.repo / "src" / "deep"))
        self.assertEqual(expected, self.resolve_lines("--repo", str(root), cwd=self.root))

    def test_command_line_lists_candidates_when_the_directory_is_missing(self) -> None:
        other = self.home / ".claude" / "projects" / "C--elsewhere" / "memory"
        other.mkdir(parents=True)
        lines = self.resolve_lines()
        self.assertEqual(
            ["EXISTS no", f"CANDIDATE {other}"], [line for line in lines if line.startswith(("EXISTS", "CANDIDATE"))]
        )

    def test_command_line_lists_candidates_when_the_settings_named_directory_is_missing(self) -> None:
        other = self.home / ".claude" / "projects" / "C--elsewhere" / "memory"
        other.mkdir(parents=True)
        settings = self.home / ".claude" / "settings.json"
        write(settings, json.dumps({"autoMemoryDirectory": "~/memory-user"}))
        self.assertEqual(
            [
                f"REPO {self.repo.resolve()}",
                f"MEMORY_DIR {self.home / 'memory-user'}",
                f"SOURCE autoMemoryDirectory in user settings ({settings})",
                "EXISTS no",
                f"CANDIDATE {other}",
                self.SETTINGS_NOTE,
            ],
            self.resolve_lines(),
        )

    def test_notes_use_shared_flattening_without_truncating_or_reordering_facts(self) -> None:
        note = " \tRead\r\n café\u00a0設計\u2003notes.\v " + "x" * 151
        result = {
            "memory_dir": "memory dir",
            "source": "settings",
            "exists": False,
            "candidates": ["first", "second"],
            "notes": [note, " \r\n\t "],
        }
        with mock.patch.object(memory_audit, "flat_text", wraps=flat_text) as flatten:
            lines = memory_audit.resolve_lines(self.repo, result)
        self.assertEqual(
            [
                f"REPO {self.repo}",
                "MEMORY_DIR memory dir",
                "SOURCE settings",
                "EXISTS no",
                "CANDIDATE first",
                "CANDIDATE second",
                f"NOTE Read café 設計 notes. {'x' * 151}",
                "NOTE ",
            ],
            lines,
        )
        self.assertEqual([mock.call("settings"), mock.call(note), mock.call(" \r\n\t ")], flatten.call_args_list)

    def test_error_reasons_use_shared_flattening_and_preserve_strerror_selection(self) -> None:
        message = " \tCannot\r\n read  café\u00a0設計\u2003memory.\v "
        for error, flattened, description in (
            (OSError(13, message, "one.md"), [message, "one.md"], "Cannot read café 設計 memory.: one.md"),
            (OSError(message), [message], "Cannot read café 設計 memory."),
        ):
            with (
                self.subTest(error=error),
                mock.patch.object(memory_audit, "flat_text", wraps=flat_text) as flatten,
                mock.patch.object(memory_audit, "run", side_effect=error),
            ):
                self.assertEqual((1, f"FAILED {description}\n", ""), run_main("resolve", "--repo", str(self.repo)))
            self.assertEqual([mock.call(text) for text in flattened], flatten.call_args_list)

    def test_command_line_reports_no_directory_as_a_result(self) -> None:
        write(self.home / ".claude" / "settings.json", json.dumps({"autoMemoryDirectory": "relative/path"}))
        self.assertEqual(
            [
                f"REPO {self.repo.resolve()}",
                "NO_MEMORY_DIR",
                self.SETTINGS_NOTE,
                f"NOTE autoMemoryDirectory in {self.home / '.claude' / 'settings.json'} is not an absolute or ~/ path: "
                "'relative/path'",
            ],
            self.resolve_lines(),
        )

    def test_command_line_outside_a_repository_fails(self) -> None:
        outside = self.root / "plain folder"
        outside.mkdir()
        self.assertEqual(["FAILED not inside a Git repository; pass --repo"], self.resolve_lines(cwd=outside, code=1))

    def new_repository(self, folder: Path, *options: str) -> Path:
        """A repository at folder with one commit, made with git init's options."""
        git("-C", str(folder.parent), "init", "-q", "-b", "main", *options, folder.name)
        git("-C", str(folder), "commit", "-q", "--allow-empty", "-m", "init")
        return folder

    def test_a_submodule_and_a_separate_git_directory_derive_from_their_own_working_tree(self) -> None:
        source = self.new_repository(self.root / "submodule source")
        git("-C", str(self.repo), "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(source), "sub")
        submodule = self.repo / "sub"
        linked = self.root / "submodule worktree"
        git("-C", str(submodule), "worktree", "add", "-q", "-b", "feature", str(linked))
        separate = self.new_repository(self.root / "separate", f"--separate-git-dir={self.root / 'separate git'}")
        for folder, main in ((submodule, submodule), (linked, submodule), (separate, separate)):
            with self.subTest(folder=folder.name):
                result = self.resolve(repo=folder)
                self.assertEqual(str(self.derived(main)), result["memory_dir"])
                self.assertEqual(f"derived from the repository's main worktree ({main.resolve()})", result["source"])

    def test_a_linked_worktree_of_a_separate_git_directory_resolves_to_no_directory(self) -> None:
        separate = self.new_repository(self.root / "separate", f"--separate-git-dir={self.root / 'separate git'}")
        linked = self.root / "separate worktree"
        git("-C", str(separate), "worktree", "add", "-q", "-b", "feature", str(linked))
        other = self.store(self.home / ".claude" / "projects" / "C--elsewhere" / "memory")
        result = self.resolve(repo=linked)
        self.assertIsNone(result["memory_dir"])
        self.assertEqual([str(other)], result["candidates"])
        shared = (self.root / "separate git").resolve()
        self.assertEqual(
            f"{linked.resolve()} is a linked worktree whose shared Git directory {shared} "
            "names no main worktree; run resolve with --repo naming the main worktree, or pass --memory-dir.",
            result["notes"][-1],
        )

    def test_a_managed_choice_resolves_where_git_cannot_name_the_main_checkout(self) -> None:
        # Managed settings outrank every local file, so a folder they choose needs no main checkout found; only a
        # choice below them waits on it, since the main checkout's local file could override that choice.
        separate = self.new_repository(self.root / "separate", f"--separate-git-dir={self.root / 'separate git'}")
        linked = self.root / "separate worktree"
        git("-C", str(separate), "worktree", "add", "-q", "-b", "feature", str(linked))
        write(self.managed, json.dumps({"autoMemoryDirectory": "~/memory-managed"}))
        self.assertEqual(str(self.home / "memory-managed"), self.resolve(repo=linked)["memory_dir"])
        failing = mock.patch.object(memory_audit, "main_worktree", side_effect=GitError("git did not finish"))
        with failing:
            self.assertEqual(str(self.home / "memory-managed"), self.resolve()["memory_dir"])

    def test_a_choice_below_the_local_files_waits_on_the_main_checkout_only_where_its_local_file_applies(self) -> None:
        # A user setting and CLAUDE_CODE_PROJECT_DIR_NAME both rank below the local file at the main checkout's root,
        # which could choose another folder, so where Claude Code reads that file a worktree git cannot name the main
        # checkout of stays unresolved. On Windows it keeps the local file in the starting directory alone, so neither
        # choice depends on the main checkout, and git is asked for it only to derive the folder's name.
        separate = self.new_repository(self.root / "separate", f"--separate-git-dir={self.root / 'separate git'}")
        linked = self.root / "separate worktree"
        git("-C", str(separate), "worktree", "add", "-q", "-b", "feature", str(linked))
        config = self.home / ".claude"
        user = config / "settings.json"
        named = {"CLAUDE_CONFIG_DIR": str(config), "CLAUDE_CODE_PROJECT_DIR_NAME": "shared"}
        unknown = "names no main worktree; run resolve with --repo naming the main worktree, or pass --memory-dir."
        for shares, expected in ((False, True), (True, False)):
            with self.subTest(shares=shares), mock.patch.object(memory_audit, "WORKTREE_SHARES_LOCAL_SETTINGS", shares):
                write(user, json.dumps({"autoMemoryDirectory": "~/memory-user"}))
                result = self.resolve(repo=linked)
                self.assertEqual(str(self.home / "memory-user") if expected else None, result["memory_dir"])
                user.unlink()
                result = self.resolve(named, repo=linked)
                self.assertEqual(
                    str(config / "projects" / "shared" / "memory") if expected else None, result["memory_dir"]
                )
                if not expected:
                    self.assertTrue(result["notes"][-1].endswith(unknown), result["notes"])
                # With nothing chosen, the folder's name is derived from the main checkout, which git cannot name.
                result = self.resolve(repo=linked)
                self.assertIsNone(result["memory_dir"])
                self.assertTrue(result["notes"][-1].endswith(unknown), result["notes"])

    def test_an_empty_core_worktree_is_reported_not_followed(self) -> None:
        separate = self.new_repository(self.root / "separate", f"--separate-git-dir={self.root / 'separate git'}")
        linked = self.root / "separate worktree"
        git("-C", str(separate), "worktree", "add", "-q", "-b", "feature", str(linked))
        shared = (self.root / "separate git").resolve()
        with (shared / "config").open("a", encoding="utf-8") as config:
            config.write("[core]\n\tworktree =\n")
        lines = self.resolve_lines("--repo", str(linked), cwd=self.root, code=1)
        self.assertEqual(
            [
                "FAILED git could not read the repository: "
                f"git config gave core.worktree in {shared / 'config'} an empty value"
            ],
            lines,
        )

    def test_a_core_worktree_git_cannot_read_is_reported_not_taken_for_none(self) -> None:
        separate = self.new_repository(self.root / "separate", f"--separate-git-dir={self.root / 'separate git'}")
        linked = self.root / "separate worktree"
        git("-C", str(separate), "worktree", "add", "-q", "-b", "feature", str(linked))
        run = GitClient.run
        refused = "warning: unable to access 'config': Permission denied\n"

        def answering(client: GitClient, arguments: Sequence[str], **options: Any) -> GitResult:
            if "core.worktree" in arguments:
                return GitResult(1, "", refused)
            return run(client, arguments, **options)

        with mock.patch.object(GitClient, "run", autospec=True, side_effect=answering):
            lines = self.resolve_lines("--repo", str(linked), cwd=self.root, code=1)
        self.assertEqual([f"FAILED git could not read the repository: {flat_text(refused)}"], lines)

    def test_a_git_failure_is_reported_by_its_own_reason(self) -> None:
        worktree = self.root / "wt"
        git("-C", str(self.repo), "worktree", "add", "-q", "-b", "feature", str(worktree))
        self.store(self.derived(worktree))  # where a silent fallback to the worktree's own folder would land
        refused = (
            f"fatal: detected dubious ownership in repository at '{worktree}'\nTo add an exception, run git config\n"
        )
        for failure, shown in (
            (GitError("git rev-parse did not finish within 300 seconds", kind="timeout"), None),
            (GitError(MISSING_GIT, kind="prerequisite"), None),
            (GitResult(128, "", refused), flat_text(refused)),
        ):
            if isinstance(failure, GitError):
                patch = mock.patch.object(GitClient, "run", side_effect=failure)
                shown = str(failure)
            else:
                patch = mock.patch.object(GitClient, "run", return_value=failure)
            for arguments, cwd in (((), worktree), (("--repo", str(worktree)), self.root)):
                with self.subTest(failure=shown, arguments=arguments), patch:
                    self.assertEqual(
                        [f"FAILED git could not read the repository: {shown}"],
                        self.resolve_lines(*arguments, cwd=cwd, code=1),
                    )

    def test_a_folder_in_no_repository_is_its_own_project(self) -> None:
        folder = self.root / "plain folder"
        folder.mkdir()
        derived = self.store(self.derived(folder))
        self.assertEqual(
            [
                f"REPO {folder.resolve()}",
                f"MEMORY_DIR {derived}",
                f"SOURCE derived from the folder ({folder.resolve()}), which is in no Git repository",
                "EXISTS yes",
                self.SETTINGS_NOTE,
                self.DERIVED_NOTE,
            ],
            self.resolve_lines("--repo", str(folder), cwd=self.root),
        )

    def test_a_subdirectory_as_repo_resolves_like_the_working_directory(self) -> None:
        chosen = self.store(self.home / "chosen")
        write(self.repo / ".claude" / "settings.json", json.dumps({"autoMemoryDirectory": "~/chosen"}))
        (self.repo / "src").mkdir()
        settings = (self.repo / ".claude" / "settings.json").resolve()
        from_inside = self.resolve_lines(cwd=self.repo / "src")
        self.assertEqual(from_inside, self.resolve_lines("--repo", str(self.repo / "src"), cwd=self.root))
        self.assertEqual(
            [
                f"REPO {self.repo.resolve()}",
                f"MEMORY_DIR {chosen}",
                f"SOURCE autoMemoryDirectory in project settings ({settings})",
            ],
            from_inside[:3],
        )

    def test_a_directory_the_later_commands_refuse_is_reported_with_the_candidates(self) -> None:
        other = self.store(self.home / ".claude" / "projects" / "C--elsewhere" / "memory")
        self.derived().mkdir(parents=True)
        facts = ("EXISTS", "REFUSED", "CANDIDATE")
        self.assertEqual(
            [
                "EXISTS yes",
                f"REFUSED {self.derived()} is not a memory directory: it holds no MEMORY.md",
                f"CANDIDATE {other}",
            ],
            [line for line in self.resolve_lines() if line.startswith(facts)],
        )
        self.derived().rmdir()
        skill = self.store(self.home / ".claude" / "skills" / "some-skill")
        write(
            self.home / ".claude" / "settings.json", json.dumps({"autoMemoryDirectory": "~/.claude/skills/some-skill"})
        )
        with mock.patch.object(Path, "home", return_value=self.home):
            lines = self.resolve_lines()
        self.assertEqual(
            [
                "EXISTS yes",
                f"REFUSED {skill} is inside the skills directory {self.home / '.claude' / 'skills'}; name the memory "
                "directory resolve printed",
                f"CANDIDATE {other}",
            ],
            [line for line in lines if line.startswith(facts)],
        )

    def test_invalid_or_unreadable_settings_leave_the_directory_unresolved(self) -> None:
        settings = self.home / ".claude" / "settings.json"
        write(settings, json.dumps({"autoMemoryDirectory": "relative/path"}))
        self.assertIsNone(self.resolve()["memory_dir"])
        write(settings, "{not json")
        self.assertIsNone(self.resolve()["memory_dir"])

    def test_a_repository_settings_folder_linked_out_of_the_repository_is_refused_never_followed(self) -> None:
        # A junction on Windows, a symbolic link on Linux and macOS: the repository's settings are read through its
        # reader, so a .claude folder leading out of it is refused, failing resolve as an unreadable settings file
        # does, and the settings where it leads are never read to choose the memory directory.
        outside = outside_folder(self)
        write(outside / "settings.json", json.dumps({"autoMemoryDirectory": str(outside / "memory")}))
        link = directory_link(self.repo / ".claude", outside)
        with looks_past([link], outside) as looked:
            lines = self.resolve_lines(code=1)
        self.assertEqual([], looked)
        self.assertEqual(1, len(lines), lines)
        self.assertTrue(lines[0].startswith("FAILED cannot read the settings file "), lines)
        self.assertIn("outside the examined tree", lines[0])

    def test_a_settings_file_that_cannot_be_read_fails_rather_than_leaving_the_directory_unresolved(self) -> None:
        # A settings file git or the disk cannot give is not one that sets nothing: the directory it may choose is
        # unknown, so resolve fails naming it rather than offering the candidates as if no setting chose one.
        settings = self.home / ".claude" / "settings.json"
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.mkdir()
        lines = self.resolve_lines(code=1)
        self.assertEqual(1, len(lines), lines)
        self.assertTrue(lines[0].startswith(f"FAILED cannot read the settings file {settings}: "), lines)
        settings.rmdir()
        write(settings, "{}")
        denied = OSError(13, "Permission denied", str(settings))
        real = Path.read_bytes
        with mock.patch.object(
            Path, "read_bytes", lambda path: (_ for _ in ()).throw(denied) if path == settings else real(path)
        ):
            self.assertEqual(
                [f"FAILED cannot read the settings file {settings}: Permission denied"], self.resolve_lines(code=1)
            )


class SkillSourceTests(unittest.TestCase):
    """skill-source names a skill's editable source, never a file inside a skills directory."""

    LABELS = ("SKILL_FILE ", "NOTE ", "FAILED ")

    @override
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(self._temporary.name)
        self.home = self.root / "home"
        self.repo = self.root / "repo"
        self.checkout = self.root / "source checkout"
        self.skills_root = self.root / "running skills"
        self.source_file = write(self.checkout / "skills" / "demo" / "SKILL.md", "---\nname: demo\n---\n")
        # Many tests here have no manifest, which Windows waits out as a name a replace may hide: no time is spent.
        without_waits(self)

    @override
    def tearDown(self) -> None:
        self._temporary.cleanup()

    def manifest(self, **sources: str) -> Path:
        """A deployer manifest recording each source ID's checkout as deploying the skill demo."""
        entries = {
            source: {"source_dir": folder, "skills": {"demo": {"hash": "0" * 64}}} for source, folder in sources.items()
        }
        return write(self.home / ".claude" / "skills" / ".deploy-manifest.json", json.dumps({"sources": entries}))

    def source(self, *arguments: str, code: int = 0) -> list[str]:
        with (
            mock.patch.object(Path, "home", return_value=self.home),
            mock.patch.object(skill_roots, "SKILLS_ROOT", self.skills_root),
        ):
            result = run_main("skill-source", *arguments, "--repo", str(self.repo), "--home", str(self.home))
        self.assertEqual((code, ""), (result[0], result[2]), result[1])
        return one_fact_per_line(self, result[1], self.LABELS)

    def test_the_manifest_source_and_a_project_skill_are_named(self) -> None:
        self.manifest(main=str(self.checkout))
        project = write(self.repo / ".claude" / "skills" / "demo" / "SKILL.md", "---\nname: demo\n---\n")
        write(self.home / ".claude" / "skills" / "demo" / "SKILL.md", "---\nname: demo\n---\n")
        self.assertEqual([f"SKILL_FILE {self.source_file}", f"SKILL_FILE {project}"], self.source("demo"))

    def test_a_source_file_or_a_home_holding_dot_dot_names_the_file_the_system_opens(self) -> None:
        # The agent edits the file SKILL_FILE names, so the line holds no `..` a tool could take as text.
        elsewhere = self.root / "elsewhere"
        (elsewhere / "deep").mkdir(parents=True)
        directory_link(self.root / "links", elsewhere / "deep")
        sources = {}
        for folder in (self.root, elsewhere):
            write(folder / "own" / "SKILL.md", "---\nname: demo\n---\n")
            source = folder / "source"
            sources[folder] = write(source / "skills" / "demo" / "SKILL.md", "---\nname: demo\n---\n")
            manifest = {"sources": {"one": {"source_dir": str(source), "skills": {"demo": {}}}}}
            write(folder / "a home" / ".claude" / "skills" / ".deploy-manifest.json", json.dumps(manifest))
        opened = self.root if sys.platform == "win32" else elsewhere
        spelled = f"{(self.root / 'links').as_posix()}/.."
        for arguments, named in (
            (("--file", f"{spelled}/own/SKILL.md"), opened.resolve() / "own" / "SKILL.md"),
            (("demo", "--home", f"{spelled}/a home", "--repo", str(self.repo)), sources[opened]),
        ):
            with (
                self.subTest(arguments=arguments[0]),
                mock.patch.object(Path, "home", return_value=self.home),
                mock.patch.object(skill_roots, "SKILLS_ROOT", self.skills_root),
            ):
                code, stdout, _ = run_main("skill-source", *arguments)
                self.assertEqual((0, f"SKILL_FILE {named}\n"), (code, stdout))

    def test_a_repository_holding_dot_dot_is_searched_as_the_folder_the_system_opens(self) -> None:
        # `links` leads elsewhere, beside a repository with a project skill of the same name. Linux and macOS follow it
        # before the `..`, so they open that one; Windows takes the `..` by name, so it opens the one beside `links`.
        elsewhere = self.root / "elsewhere"
        (elsewhere / "deep").mkdir(parents=True)
        projects = [
            write(folder / ".claude" / "skills" / "demo" / "SKILL.md", "---\nname: demo\n---\n")
            for folder in (self.repo, elsewhere / "repo")
        ]
        directory_link(self.root / "links", elsewhere / "deep")
        spelled = f"{(self.root / 'links').as_posix()}/../repo"
        with (
            mock.patch.object(Path, "home", return_value=self.home),
            mock.patch.object(skill_roots, "SKILLS_ROOT", self.skills_root),
        ):
            code, stdout, stderr = run_main("skill-source", "demo", "--repo", spelled, "--home", str(self.home))
        self.assertEqual((0, ""), (code, stderr), stdout)
        (found,) = [line.removeprefix("SKILL_FILE ") for line in stdout.splitlines()]
        opened = projects[0] if sys.platform == "win32" else projects[1]
        self.assertEqual(opened.resolve(), Path(found).resolve())

    def test_without_home_the_home_folder_is_read(self) -> None:
        self.manifest(main=str(self.checkout))
        with (
            mock.patch.object(Path, "home", return_value=self.home),
            mock.patch.object(skill_roots, "SKILLS_ROOT", self.skills_root),
        ):
            code, stdout, stderr = run_main("skill-source", "demo", "--repo", str(self.repo))
        self.assertEqual((0, f"SKILL_FILE {self.source_file}\n", ""), (code, stdout, stderr))

    def test_a_skill_with_no_source_is_a_failed_line(self) -> None:
        missing = (
            "FAILED no editable source of skill {}: the deployer's manifest records none, and the repository has no "
            "project skill of that name; name its source file with --file"
        )
        write(self.home / ".claude" / "skills" / "demo" / "SKILL.md", "---\nname: demo\n---\n")
        self.assertEqual([missing.format("demo")], self.source("demo", code=1))
        self.manifest(main=str(self.checkout))
        self.assertEqual([missing.format("other")], self.source("other", code=1))
        # A manifest that records no sources at all names none, unlike one whose sources are of another kind.
        write(self.home / ".claude" / "skills" / ".deploy-manifest.json", json.dumps({"manifest_version": 8}))
        self.assertEqual([missing.format("demo")], self.source("demo", code=1))

    def test_a_recorded_source_of_another_kind_is_named_so(self) -> None:
        folder = self.root / "recorded" / "skills" / "demo" / "SKILL.md"
        folder.mkdir(parents=True)
        self.recorded_source_noted(folder, "is not a file")

    @LINKABLE
    def test_a_recorded_source_that_is_a_link_to_nothing_is_named_as_missing(self) -> None:
        link = self.root / "recorded" / "skills" / "demo" / "SKILL.md"
        link.parent.mkdir(parents=True)
        link.symlink_to(self.root / "nowhere.md")
        self.recorded_source_noted(link, "is missing")

    def recorded_source_noted(self, path: Path, wording: str) -> None:
        """The skill's one recorded source, below the folder `recorded`, is noted as `wording` and not used."""
        self.manifest(recorded=str(self.root / "recorded"))
        self.assertEqual(
            [
                f"NOTE {path} {wording}",
                "FAILED no editable source of skill demo: the deployer's manifest records none, and the "
                "repository has no project skill of that name; name its source file with --file",
            ],
            self.source("demo", code=1),
        )

    def test_a_recorded_source_a_stat_cannot_examine_is_named_so_never_as_missing(self) -> None:
        locked = write(self.root / "locked" / "skills" / "demo" / "SKILL.md", "---\nname: demo\n---\n")
        self.manifest(locked=str(self.root / "locked"))
        with stat_failing_at(locked):
            lines = self.source("demo", code=1)
        self.assertEqual(
            [
                f"NOTE {locked} cannot be examined: Permission denied",
                "FAILED no editable source of skill demo: the deployer's manifest records none, and the repository "
                "has no project skill of that name; name its source file with --file",
            ],
            lines,
        )

    def test_a_source_inside_a_skills_directory_or_holding_a_line_break_is_passed_over(self) -> None:
        deployed = self.home / ".claude" / "skills" / "demo-home"
        write(deployed / "skills" / "demo" / "SKILL.md", "---\nname: demo\n---\n")
        self.manifest(deployed=str(deployed), gone=str(self.root / "gone"))
        self.assertEqual(
            [
                f"NOTE {deployed / 'skills' / 'demo' / 'SKILL.md'} is inside the skills directory "
                f"{self.home / '.claude' / 'skills'}; the deployer stops updating a skill changed there",
                f"NOTE {self.root / 'gone' / 'skills' / 'demo' / 'SKILL.md'} is missing",
                "FAILED no editable source of skill demo: the deployer's manifest records none, and the repository "
                "has no project skill of that name; name its source file with --file",
            ],
            self.source("demo", code=1),
        )
        for character in LINE_BREAKS:
            folder = f"{self.checkout}{character}SKILL_FILE forged"
            with self.subTest(character=repr(character)):
                self.manifest(forged=folder, main=str(self.checkout))
                self.assertEqual(
                    [
                        f"NOTE {flat_text(repr(Path(folder) / 'skills' / 'demo' / 'SKILL.md'))} holds a line break",
                        f"SKILL_FILE {self.source_file}",
                    ],
                    self.source("demo"),
                )

    def test_a_source_a_line_cannot_print_as_it_is_is_passed_over(self) -> None:
        # The agent edits the printed SKILL_FILE, which would name another file.
        folder = f"{self.checkout}" + chr(0x200C) + "copy"
        self.manifest(forged=folder, main=str(self.checkout))
        self.assertEqual(
            [
                f"NOTE {flat_text(repr(Path(folder) / 'skills' / 'demo' / 'SKILL.md'))} {UNPRINTABLE}",
                f"SKILL_FILE {self.source_file}",
            ],
            self.source("demo"),
        )

    def test_a_named_file_is_checked_against_every_skills_directory(self) -> None:
        self.assertEqual([f"SKILL_FILE {self.source_file}"], self.source("--file", str(self.source_file)))
        for root in (self.home / ".claude" / "skills", self.home / ".agents" / "skills", self.skills_root):
            target = write(root / "demo" / "SKILL.md", "---\nname: demo\n---\n")
            with self.subTest(root=root):
                self.assertEqual(
                    [
                        f"NOTE {target} is inside the skills directory {root}; the deployer stops updating a skill "
                        "changed there",
                        f"FAILED {target} cannot be edited as a skill's source",
                    ],
                    self.source("--file", str(target), code=1),
                )

    def test_an_unreadable_manifest_or_a_bad_name_is_a_failed_line(self) -> None:
        write(self.home / ".claude" / "skills" / ".deploy-manifest.json", "{not json")
        lines = self.source("demo", code=1)
        self.assertEqual(1, len(lines))
        self.assertTrue(lines[0].startswith("FAILED cannot read the deployer manifest: "), lines)
        manifest = self.home / ".claude" / "skills" / ".deploy-manifest.json"
        manifest.unlink()
        manifest.mkdir()
        lines = self.source("demo", code=1)
        self.assertEqual(1, len(lines))
        self.assertTrue(lines[0].startswith("FAILED cannot read the deployer manifest: "), lines)
        for name in ("../demo", "demo\nSKILL_FILE forged", "demo\u2028x"):
            with self.subTest(name=repr(name)):
                self.assertEqual([f"FAILED {flat_text(repr(name))} is not a skill name"], self.source(name, code=1))

    def test_a_manifest_of_another_shape_is_a_failed_line_rather_than_no_source(self) -> None:
        manifest = self.home / ".claude" / "skills" / ".deploy-manifest.json"
        cases = {
            "it is not a JSON object": [],
            "its sources is not an object": {"sources": ["main"]},
            "its source 'main' is not an object whose skills is an object": {"sources": {"main": "checkout"}},
            "its source 'other' deploys demo but records no source_dir": {
                "sources": {"other": {"source_dir": 7, "skills": {"demo": {}}}}
            },
            "its source 'third' is not an object whose skills is an object": {
                "sources": {"third": {"source_dir": str(self.checkout), "skills": ["demo"]}}
            },
            "its source 'fourth' deploys demo but records no source_dir": {
                "sources": {"fourth": {"skills": {"demo": {}}}}
            },
        }
        for reason, document in cases.items():
            with self.subTest(reason=reason):
                write(manifest, json.dumps(document))
                self.assertEqual([f"FAILED cannot read the deployer manifest: {reason}"], self.source("demo", code=1))

    def test_a_source_entry_the_deployer_accepts_without_skills_or_source_dir_names_no_source(self) -> None:
        # The deployer reads a missing skills as none and never needs source_dir, so neither fails another source.
        manifest = self.home / ".claude" / "skills" / ".deploy-manifest.json"
        sources = {
            "bare": {},
            "unrooted": {"skills": {"other": {"hash": "0" * 64}}},
            "main": {"source_dir": str(self.checkout), "skills": {"demo": {"hash": "0" * 64}}},
        }
        write(manifest, json.dumps({"sources": sources}))
        self.assertEqual([f"SKILL_FILE {self.source_file}"], self.source("demo"))

    def test_a_git_failure_is_a_note_and_the_manifest_source_is_still_named(self) -> None:
        self.manifest(main=str(self.checkout))
        with (
            mock.patch.object(Path, "home", return_value=self.home),
            mock.patch.object(skill_roots, "SKILLS_ROOT", self.skills_root),
            mock.patch.object(Path, "cwd", return_value=self.repo),
            mock.patch.object(GitClient, "run", side_effect=GitError(MISSING_GIT, kind="prerequisite")),
        ):
            result = run_main("skill-source", "demo", "--home", str(self.home))
        self.assertEqual(
            (
                0,
                f"NOTE no project skill was looked for: git could not read the repository: {MISSING_GIT}\n"
                f"SKILL_FILE {self.source_file}\n",
                "",
            ),
            result,
        )

    def test_a_project_skill_whose_stat_fails_is_a_failed_line_rather_than_no_project_skill(self) -> None:
        self.manifest(main=str(self.checkout))
        project = write(self.repo / ".claude" / "skills" / "demo" / "SKILL.md", "---\nname: demo\n---\n")
        real_stat = Path.stat

        def denied(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
            if path == project:
                raise PermissionError(13, "Access is denied", str(path))
            return real_stat(path, follow_symlinks=follow_symlinks)

        with mock.patch.object(Path, "stat", autospec=True, side_effect=denied):
            self.assertEqual([f"FAILED Access is denied: {project}"], self.source("demo", code=1))

    def test_a_name_and_a_file_together_are_a_usage_error(self) -> None:
        code, output, error = run_main("skill-source", "demo", "--file", str(self.source_file))
        self.assertEqual((2, ""), (code, output))
        self.assertIn("not allowed with argument", error)


@pytest.mark.parametrize(
    "arguments", [["audit"], ["reindex"], ["delete", "keep.md"]], ids=["audit", "reindex", "delete"]
)
def test_a_missing_memory_directory_is_a_failed_line(tmp_path: Path, arguments: list[str]) -> None:
    absent = tmp_path / "absent dir"
    command, *rest = arguments
    assert (1, f"FAILED memory directory not found: {absent}\n", "") == run_main(
        command, "--memory-dir", str(absent), *rest
    )


@pytest.mark.parametrize(
    "arguments", [["audit"], ["reindex"], ["delete", "keep.md"]], ids=["audit", "reindex", "delete"]
)
def test_a_memory_directory_whose_stat_fails_is_refused_rather_than_not_found(
    tmp_path: Path, arguments: list[str]
) -> None:
    locked = tmp_path / "locked dir"
    locked.mkdir()
    command, *rest = arguments
    with stat_failing_at(locked):
        assert (1, f"FAILED memory directory {locked} cannot be examined: Permission denied\n", "") == run_main(
            command, "--memory-dir", str(locked), *rest
        )


@pytest.mark.parametrize(
    "arguments", [["audit"], ["reindex"], ["delete", "keep.md"]], ids=["audit", "reindex", "delete"]
)
def test_a_file_in_the_memory_directory_place_is_not_a_folder_rather_than_not_found(
    tmp_path: Path, arguments: list[str]
) -> None:
    file = tmp_path / "memory file"
    file.write_text("", encoding="utf-8")
    command, *rest = arguments
    assert (1, f"FAILED memory directory {file} is not a folder\n", "") == run_main(
        command, "--memory-dir", str(file), *rest
    )


# Pinned while parse_frontmatter is kept instead of ejryan89-skill-core's frontmatter.py; see the comment above it.
@pytest.mark.parametrize(
    ("text", "values", "body"),
    [
        pytest.param(
            "---\nname: n\ndescription: `x` y\n---\nBody.",
            {"name": "n", "description": "`x` y"},
            "Body.",
            id="a-backtick-value",
        ),
        pytest.param("---\nname: first\nname: second\n---\nBody.", {"name": "first"}, "Body.", id="a-repeated-key"),
        pytest.param(
            "---\nmetadata:\n  type: user\n  type: other\n---\nBody.",
            {"type": "user"},
            "Body.",
            id="a-repeated-nested-key",
        ),
        pytest.param("---\nname: open\nBody.", {}, "---\nname: open\nBody.", id="never-closed"),
    ],
)
def test_frontmatter_the_shared_reader_would_refuse_is_read_leniently(
    text: str, values: dict[str, str], body: str
) -> None:
    assert (values, body) == memory_audit.parse_frontmatter(text)


@pytest.mark.parametrize(
    ("text", "values"),
    [
        pytest.param(
            "---\ndescription: >\n  one\n  two\n\n  three\n---\n", {"description": "one two\nthree"}, id="folded"
        ),
        pytest.param("---\ndescription: |-\n  one\n    two\n---\n", {"description": "one\n  two"}, id="literal-strip"),
        pytest.param(
            "---\ndescription: |1- # note\n   one\n   two\n\n---\n",
            {"description": "one\n  two"},
            id="literal-with-indentation-and-comment",
        ),
        pytest.param(
            "---\ndescription: >-\n  type: not a key\nname: n\n---\n",
            {"description": "type: not a key", "name": "n"},
            id="a-key-inside-the-block",
        ),
        pytest.param(
            "---\nmetadata:\n  note: |\n    nested\n  type: user\n---\n",
            {"note": "nested", "type": "user"},
            id="nested-under-metadata",
        ),
        pytest.param("---\ndescription: >-\nname: n\n---\n", {"name": "n"}, id="an-empty-block"),
        pytest.param("---\ndescription: >-\n  never closed\n", {}, id="never-closed"),
    ],
)
def test_block_scalars_fold_or_keep_lines_as_their_style_says(text: str, values: dict[str, str]) -> None:
    assert values == memory_audit.parse_frontmatter(text)[0]


@pytest.mark.parametrize(
    ("text", "limit", "expected"),
    [
        pytest.param(" \talpha\r\n beta \v café\u00a0設計\u2003", 150, "alpha beta café 設計", id="mixed-whitespace"),
        pytest.param(" \t\r\n\u00a0\u2003", 150, "", id="whitespace-only"),
        pytest.param("x" * 149, 150, "x" * 149, id="under-the-limit"),
        pytest.param("x" * 150, 150, "x" * 150, id="at-the-limit"),
        pytest.param("x" * 151, 150, "x" * 147 + "...", id="over-the-limit"),
        pytest.param("設" * 150, 150, "設" * 150, id="wide-at-the-limit"),
        pytest.param("設" * 151, 150, "設" * 147 + "...", id="wide-over-the-limit"),
        pytest.param("alpha\tbeta\r\ngamma", 10, "alpha...", id="cut-at-a-word"),
        pytest.param("alpha,;:.\tbeta gamma", 12, "alpha...", id="cut-before-punctuation"),
    ],
)
def test_hooks_use_shared_flattening_before_exact_character_and_word_cutoffs(
    text: str, limit: int, expected: str
) -> None:
    with mock.patch.object(memory_audit, "flat_text", wraps=flat_text) as flatten:
        assert expected == memory_audit.one_line(text, limit)
    flatten.assert_called_once_with(text)


class JsonFileDecodingTests(unittest.TestCase):
    """Each JSON file reads as UTF-8 on every platform, whatever the locale's codec."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_settings_after_a_byte_order_mark_read_their_non_ascii_text(self) -> None:
        path = self.root / "settings.json"
        text = json.dumps({"autoMemoryDirectory": "café"}, ensure_ascii=False)
        path.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
        self.assertEqual({"autoMemoryDirectory": "café"}, memory_audit.read_settings(path))

    def test_a_manifest_source_dir_reads_its_non_ascii_text(self) -> None:
        manifest = self.root / ".claude" / "skills" / memory_audit.MANIFEST_NAME
        manifest.parent.mkdir(parents=True)
        source = {"source_dir": "/café", "skills": {"example": {}}}
        manifest.write_bytes(json.dumps({"sources": {"one": source}}, ensure_ascii=False).encode("utf-8"))
        self.assertEqual(
            [Path("/café") / "skills" / "example" / "SKILL.md"],
            memory_audit.manifest_skill_files(self.root, "example"),
        )


class ReplacedIndexTests(unittest.TestCase):
    """MEMORY.md, which another session's reindex --write replaces through atomic_file while this one reads it: a name
    Windows hides for a moment during the replace is waited out, at the check and at the read, so an index there
    throughout is never read as none. Holds on every platform, by injected absences, with no wait taking time."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.memory_dir = Path(temporary.name) / "memory"
        write(self.memory_dir / "beta.md", memory("Beta", "Beta body."))
        write(self.memory_dir / "alpha.md", memory("Alpha", "Alpha body."))
        # The user's own order and heading, which a rebuild from no index would lose.
        self.index = write(
            self.memory_dir / memory_audit.INDEX_NAME,
            "# Kept heading\n\n- [Beta](beta.md) — second by name, first here\n- [Alpha](alpha.md) — hook\n",
        )

    def test_an_index_hidden_for_a_moment_is_read_as_the_index_there(self) -> None:
        expected = (
            memory_audit.index_of(memory_audit.read_index(self.index)),
            memory_audit.index_text(memory_audit.read_index(self.index)),
            memory_audit.reindex(self.memory_dir)["content"],
            memory_audit.audit(self.memory_dir)["index"],
        )
        self.assertIn("# Kept heading", expected[2])
        # passing 0 hides the name from the check, passing 1 from the read after a check that found it.
        for passing in (0, 1):
            for tries in (1, 5):
                with self.subTest(passing=passing, tries=tries):
                    with hidden_for_a_moment(self.index, tries, passing=passing):
                        found = memory_audit.index_of(memory_audit.read_index(self.index))
                    with hidden_for_a_moment(self.index, tries, passing=passing):
                        text = memory_audit.index_text(memory_audit.read_index(self.index))
                    with hidden_for_a_moment(self.index, tries, passing=passing):
                        content = memory_audit.reindex(self.memory_dir)["content"]
                    with hidden_for_a_moment(self.index, tries, passing=passing):
                        index = memory_audit.audit(self.memory_dir)["index"]
                    self.assertEqual(expected, (found, text, content, index))

    def test_a_store_whose_index_is_hidden_for_a_moment_is_a_memory_directory(self) -> None:
        for tries in (1, 5):
            with self.subTest(tries=tries), hidden_for_a_moment(self.index, tries) as waits:
                self.assertIsNone(memory_audit.store_refusal(self.memory_dir))
            self.assertEqual(BACK_OFF[:tries], waits)

    def test_an_index_missing_throughout_is_none_once_the_back_off_is_spent(self) -> None:
        with hidden_for_a_moment(self.index, None) as waits:
            self.assertEqual(([], []), memory_audit.index_of(memory_audit.read_index(self.index)))
        self.assertEqual(BACK_OFF, waits)
        with hidden_for_a_moment(self.index, None):
            self.assertEqual("", memory_audit.index_text(memory_audit.read_index(self.index)))
        with hidden_for_a_moment(self.index, None):
            refusal = memory_audit.store_refusal(self.memory_dir)
        self.assertEqual(f"{self.memory_dir} is not a memory directory: it holds no MEMORY.md", refusal)


class ReplacedManifestTests(unittest.TestCase):
    """The deployer's manifest, which a deployment replaces while this skill may read it: a name Windows hides for a
    moment during the replace is waited out, at the check and at the read, never read as no manifest. Holds on every
    platform, by injected absences."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.manifest = self.root / ".claude" / "skills" / memory_audit.MANIFEST_NAME

    def write_manifest(self) -> None:
        self.manifest.parent.mkdir(parents=True)
        source = {"source_dir": "/source", "skills": {"example": {}}}
        self.manifest.write_text(json.dumps({"sources": {"one": source}}), encoding="utf-8")

    def test_a_manifest_hidden_for_a_moment_is_read_after_short_waits(self) -> None:
        self.write_manifest()
        expected = [Path("/source") / "skills" / "example" / "SKILL.md"]
        # passing 0 hides the name from the check, passing 1 from the read after a check that found it.
        for passing in (0, 1):
            for tries in (1, 5):
                with self.subTest(passing=passing, tries=tries):
                    with hidden_for_a_moment(self.manifest, tries, passing=passing) as waits:
                        self.assertEqual(expected, memory_audit.manifest_skill_files(self.root, "example"))
                    self.assertEqual(BACK_OFF[:tries], waits)

    def test_a_manifest_the_check_finds_and_every_read_misses_fails_once_the_back_off_is_spent(self) -> None:
        self.write_manifest()
        with hidden_for_a_moment(self.manifest, None, passing=1) as waits, self.assertRaises(FileNotFoundError):
            memory_audit.manifest_skill_files(self.root, "example")
        self.assertEqual(BACK_OFF, waits)

    def test_a_manifest_missing_throughout_is_none_once_the_back_off_is_spent(self) -> None:
        with hidden_for_a_moment(self.manifest, None) as waits:
            self.assertEqual([], memory_audit.manifest_skill_files(self.root, "example"))
        self.assertEqual(BACK_OFF, waits)

    def test_on_macos_and_linux_no_manifest_is_none_at_once(self) -> None:
        # A rename there never hides the name it replaces, so a missing manifest is not waited for.
        waits: list[float] = []
        with (
            mock.patch.object(atomic_file, "NAME_HIDDEN_WHILE_REPLACED", False),
            mock.patch.object(atomic_file, "time", mock.Mock(sleep=waits.append)),
        ):
            self.assertEqual([], memory_audit.manifest_skill_files(self.root, "example"))
        self.assertEqual([], waits)


class ManagedSettingsPathTests(unittest.TestCase):
    """Windows' managed settings file, run on every platform: it is under the Program Files folder only when that
    folder is named by an absolute path, so no settings are read relative to the working directory."""

    def managed(self, program_files: str | None) -> Path | None:
        environment = {key: value for key, value in os.environ.items() if key.upper() != "PROGRAMFILES"}
        if program_files is not None:
            environment["PROGRAMFILES"] = program_files
        with mock.patch.object(sys, "platform", "win32"), mock.patch.dict(os.environ, environment, clear=True):
            return memory_audit.managed_settings_path()

    def test_an_absolute_program_files_folder_holds_the_managed_settings(self) -> None:
        folder = Path(tempfile.gettempdir()).resolve()
        self.assertEqual(folder / "ClaudeCode" / "managed-settings.json", self.managed(str(folder)))

    def test_an_unset_empty_or_relative_program_files_folder_gives_no_managed_settings(self) -> None:
        for value in (None, "", ".", "Program Files"):
            with self.subTest(value=value):
                self.assertIsNone(self.managed(value))


def link_folder(target: Path, link: Path) -> None:
    """A real link to a folder: a junction on Windows, which needs no privilege, else a symbolic link."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def test_a_target_through_a_linked_folder_out_of_the_store_is_keyed_by_its_text_never_followed(tmp_path: Path) -> None:
    # A junction on Windows, a symbolic link on Linux and macOS: the store's reader keys a target by its text once a
    # link on its way leads out of the store, so the folder it leads to is never reached to compare it.
    memory, real = tmp_path / "memory", tmp_path / "real"
    memory.mkdir()
    real.mkdir()
    link_folder(real, memory / "shared")
    named = memory_audit.target_identity(memory, "shared/note.md")
    assert named != memory_audit.target_identity(real, "note.md")
    assert named == memory_audit.target_identity(memory, "./shared/note.md")
    assert named != memory_audit.target_identity(memory, "note.md")


def test_a_destination_named_twice_is_read_once_and_case_counts_where_the_file_system_keeps_it(
    tmp_path: Path,
) -> None:
    real = tmp_path / "real"
    real.mkdir()
    link_folder(real, tmp_path / "linked")
    notes = real / "CLAUDE.md"
    notes.write_text("rules\n", encoding="utf-8")
    named = [notes, tmp_path / "linked" / "CLAUDE.md", real / "." / "CLAUDE.md"]
    assert memory_audit.destination_files(None, named) == [notes]
    lower = real / "claude.md"
    lower.write_text("rules\n", encoding="utf-8")
    # NTFS and macOS's default APFS fold the two names into one file; a case-sensitive file system, as Linux's are,
    # keeps two files, and both are read. The file system decides, never the platform's name.
    expected = [notes] if path_keys.folds_case(real) else [notes, lower]
    assert memory_audit.destination_files(None, [notes, lower]) == expected


def test_a_destination_named_and_found_by_a_pattern_is_read_once_through_the_repositorys_reader(tmp_path: Path) -> None:
    notes = write(tmp_path / "CLAUDE.md", "rules\n")
    sources = memory_audit.destination_sources(tmp_path, [tmp_path / "." / "CLAUDE.md"])
    assert list(sources) == [tmp_path / "." / "CLAUDE.md"]
    assert memory_audit.destination_files(tmp_path, [notes]) == [notes]
    found = memory_audit.destination_sources(tmp_path, [])
    assert list(found) == [notes]
    reader = found[notes]
    assert reader is not None
    assert reader.tree == tmp_path


def test_a_destination_pattern_match_under_a_skipped_folder_below_the_top_is_passed_over(tmp_path: Path) -> None:
    guide = write(tmp_path / "docs" / "guide.md", "rules\n")
    write(tmp_path / "docs" / "node_modules" / "vendored.md", "rules\n")
    write(tmp_path / "docs" / "notes" / ".tox" / "deep.md", "rules\n")
    assert memory_audit.destination_files(tmp_path, []) == [guide]


# Every folder ejryan89-skill-core's folder walk skips by name, written out rather than read from it.
WALK_SKIPPED = (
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
)


def test_the_destination_walk_skips_the_folder_walks_folders_and_every_nested_checkout(tmp_path: Path) -> None:
    # The audit walked with its own set, without .hg, .svn, .tox, .nox, and .vs, and entered nested checkouts, so an
    # overlap could cite another repository's instructions. A packages folder is now searched, as a JavaScript
    # workspace's packages hold their own CLAUDE.md.
    top = write(tmp_path / "CLAUDE.md", "rules\n")
    workspace = write(tmp_path / "packages" / "app" / "CLAUDE.md", "rules\n")
    # Each at the top, which the walk searches though it holds .git, so no folder is passed over as a nested checkout
    # rather than by its name.
    for folder in WALK_SKIPPED:
        write(tmp_path / folder / "CLAUDE.md", "rules\n")
    write(tmp_path / "vendor" / "clone" / ".git" / "HEAD", "ref: refs/heads/main\n")
    write(tmp_path / "vendor" / "clone" / "CLAUDE.md", "rules\n")
    write(tmp_path / "vendor" / "clone" / "docs" / "AGENTS.md", "rules\n")
    write(tmp_path / "modules" / "sub" / ".git", "gitdir: ../../.git/modules/sub\n")
    write(tmp_path / "modules" / "sub" / "AGENTS.md", "rules\n")
    assert memory_audit.destination_files(tmp_path, []) == [top, workspace]


def test_an_instruction_file_is_found_by_the_name_its_folder_gives_it(tmp_path: Path) -> None:
    # The pattern matched CLAUDE.md as spelled, so where the folder folds case a pkg/claude.md, which Claude Code opens
    # as pkg/CLAUDE.md, was never measured; where the folder keeps case, it is another file.
    lower = write(tmp_path / "pkg" / "claude.md", "rules\n")
    write(tmp_path / "pkg" / "notes" / "Agents.MD", "rules\n")
    folds = (tmp_path / "pkg" / "CLAUDE.md").exists()
    expected = [lower, tmp_path / "pkg" / "notes" / "Agents.MD"] if folds else []
    assert memory_audit.destination_files(tmp_path, []) == expected


def test_a_file_a_wildcard_pattern_names_is_found_as_its_folder_compares_names(tmp_path: Path) -> None:
    guide = write(tmp_path / "docs" / "Guide.MD", "rules\n")
    found = [guide] if (tmp_path / "docs" / "guide.md").exists() else []
    assert memory_audit.pattern_files(tmp_path, "docs/**/*.md") == found
    assert memory_audit.user_pattern_files(tmp_path, "docs/**/*.md") == found
    for folds in (True, False):
        with mock.patch.object(path_keys, "folds_case", return_value=folds):
            assert memory_audit.pattern_files(tmp_path, "docs/**/*.md") == ([guide] if folds else [])
            assert memory_audit.user_pattern_files(tmp_path, "docs/**/*.md") == ([guide] if folds else [])


def test_a_folder_a_destination_pattern_matches_is_passed_over(tmp_path: Path) -> None:
    guide = write(tmp_path / "docs" / "guide.md", "rules\n")
    (tmp_path / "docs" / "folder.md").mkdir()
    (tmp_path / "AGENTS.md").mkdir()
    (tmp_path / "README.md").mkdir()
    assert memory_audit.destination_files(tmp_path, []) == [guide]


def test_memory_entries_lists_the_memory_files_and_names_what_is_none(tmp_path: Path) -> None:
    store = tmp_path / "memory"
    store.mkdir()
    for name in ("MEMORY.md", "beta.md", "alpha.md", "notes.txt"):
        (store / name).write_text("", encoding="utf-8")
    (store / "folder.md").mkdir()
    files, others = memory_audit.memory_entries(store)
    assert [path.name for path in files] == ["alpha.md", "beta.md"]
    assert others == [("folder.md", "not a regular file")]


def test_a_look_past_a_link_or_outside_is_recorded_in_any_case(tmp_path: Path) -> None:
    # macOS opens a folder by its name in another case, so a look spelled so is one the recorder must not miss.
    outside, link = tmp_path / "outside", tmp_path / "link"
    with looks_past([link], outside) as looked:
        for reach in (tmp_path / "OUTSIDE" / "x.md", tmp_path / "Link" / "x.md"):
            with suppress(OSError):
                os.lstat(reach)
    assert looked == [f"lstat {tmp_path / 'OUTSIDE' / 'x.md'}", f"lstat {tmp_path / 'Link' / 'x.md'}"]


def test_the_listing_the_index_and_delete_agree_on_a_memory_file_s_name_in_another_case(tmp_path: Path) -> None:
    # The store itself is asked, so Notes.MD is a memory file for all three where it folds case, and for none where it
    # keeps it.
    store = tmp_path / "memory"
    notes = write(store / "Notes.MD", "x\n")
    answers: list[tuple[bool, AbstractContextManager[object]]] = [((store / "notes.md").exists(), nullcontext())]
    answers += [(folds, mock.patch.object(path_keys, "folds_case", return_value=folds)) for folds in (True, False)]
    for folds, answered in answers:
        with answered:
            problem = None if folds else "not a .md file"
            assert memory_audit.memory_entries(store) == ([notes] if folds else [], [])
            assert memory_audit.index_target_problem(store, "Notes.MD") == problem
            assert memory_audit.refusal(store, "Notes.MD") == problem


# The first bytes macOS writes in an AppleDouble sidecar on a FAT, exFAT, or SMB volume, written out so the listing is
# held to the bytes macOS writes, not to the constant it uses.
SIDECAR_BYTES = b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        \x00\x02"


def test_memory_entries_leaves_out_the_sidecar_beside_a_memory_and_keeps_any_other_dot_underscore_file(
    tmp_path: Path,
) -> None:
    # Holds on every platform: the sidecars are planted with the bytes macOS writes.
    store = tmp_path / "memory"
    store.mkdir()
    for name in ("MEMORY.md", "alpha.md", "beta.md"):
        (store / name).write_text("", encoding="utf-8")
    for sidecar in ("._MEMORY.md", "._alpha.md"):
        (store / sidecar).write_bytes(SIDECAR_BYTES)
    # One with no header beside its file, and one with the header and no sibling, are the store's own files.
    (store / "._beta.md").write_text("notes\n", encoding="utf-8")
    (store / "._gamma.md").write_bytes(SIDECAR_BYTES)
    files, others = memory_audit.memory_entries(store)
    assert [path.name for path in files] == ["._beta.md", "._gamma.md", "alpha.md", "beta.md"]
    assert others == []


def test_memory_entries_refuses_a_store_it_cannot_list_never_reads_it_as_empty(tmp_path: Path) -> None:
    store = tmp_path / "memory"
    store.mkdir()
    (store / "alpha.md").write_text("", encoding="utf-8")
    real = os.scandir

    def scandir(path: Any = ".") -> Any:
        if isinstance(path, (str, os.PathLike)) and Path(path) == store:
            raise PermissionError(13, "Permission denied", str(path))
        return real(path)

    with mock.patch.object(os, "scandir", scandir), pytest.raises(PermissionError) as raised:
        memory_audit.memory_entries(store)
    assert raised.value.filename == str(store)


@contextmanager
def listing_refused(folder: Path) -> Iterator[None]:
    """`folder` as one whose listing is refused: os.scandir and os.listdir raise PermissionError naming it. Every
    other folder is listed as it is."""

    def refusing(real: Callable[..., Any]) -> Callable[..., Any]:
        def call(path: Any = ".", *rest: Any, **options: Any) -> Any:
            if isinstance(path, (str, os.PathLike)) and Path(path) == folder:
                raise PermissionError(13, "Permission denied", str(path))
            return real(path, *rest, **options)

        return call

    with ExitStack() as stack:
        for name in ("scandir", "listdir"):
            stack.enter_context(mock.patch.object(os, name, refusing(getattr(os, name))))
        yield


def test_a_destination_pattern_never_lists_a_skipped_folder_so_one_it_cannot_list_inside_it_is_passed_over(
    tmp_path: Path,
) -> None:
    guide = write(tmp_path / "docs" / "guide.md", "rules\n")
    write(tmp_path / "docs" / "node_modules" / "deep" / "vendored.md", "rules\n")
    with listing_refused(tmp_path / "docs" / "node_modules" / "deep"):
        assert memory_audit.destination_files(tmp_path, []) == [guide]


def test_a_destination_folder_it_cannot_list_outside_a_skipped_one_fails_the_audit(tmp_path: Path) -> None:
    write(tmp_path / "docs" / "notes" / "deep.md", "rules\n")
    with listing_refused(tmp_path / "docs" / "notes"), pytest.raises(PermissionError) as raised:
        memory_audit.destination_files(tmp_path, [])
    assert raised.value.filename == str(tmp_path / "docs" / "notes")


def test_a_skill_file_holding_a_line_break_prints_on_one_line() -> None:
    # A skill's source_dir is read from the deployer manifest, so a break in it split the SKILL_FILE line.
    with mock.patch.object(memory_audit, "run", return_value=(0, ["SKILL_FILE /src/a\nNOTE b\u2029c/SKILL.md"])):
        assert run_main("skill-source", "a") == (0, "SKILL_FILE /src/a NOTE b c/SKILL.md\n", "")


@pytest.mark.parametrize("separator", TEXT_SEPARATORS)
def test_frontmatter_lines_break_only_where_yaml_breaks_one(separator: str) -> None:
    text = f"---\nname: a{separator}description: forged\n---\nBody{separator}more."
    assert memory_audit.parse_frontmatter(text) == (
        {"name": f"a{separator}description: forged"},
        f"Body{separator}more.",
    )


@pytest.mark.parametrize("separator", TEXT_SEPARATORS)
def test_a_delimiter_is_three_hyphens_and_yaml_whitespace_alone(separator: str) -> None:
    opened = f"---{separator}\nname: a\n---\nBody."
    assert memory_audit.parse_frontmatter(opened) == ({}, opened)
    closed = f"---\nname: a\n---{separator}\nlate: b\n---\nBody."
    assert memory_audit.parse_frontmatter(closed) == ({"name": "a", "late": "b"}, "Body.")
    assert memory_audit.parse_frontmatter("--- \t\nname: a\n---\t\nBody.") == ({"name": "a"}, "Body.")


@pytest.mark.parametrize("separator", TEXT_SEPARATORS)
def test_an_index_line_breaks_only_where_commonmark_breaks_one(separator: str, tmp_path: Path) -> None:
    line = f"- [A](a.md) — first{separator}- [B](b.md) — forged"
    index = write(tmp_path / "MEMORY.md", f"{line}\n")
    entries, lines = memory_audit.index_of(memory_audit.read_index(index))
    assert lines == [line]
    assert [(entry["line"], entry["target"]) for entry in entries] == [("1", "a.md")]


@pytest.mark.parametrize("separator", TEXT_SEPARATORS)
def test_a_destination_block_breaks_only_where_commonmark_breaks_a_line(separator: str, tmp_path: Path) -> None:
    guide = write(tmp_path / "CLAUDE.md", f"alpha beta{separator}- gamma delta\n")
    blocks = memory_audit.destination_blocks([guide])
    assert [(file, start, text) for file, start, text, _ in blocks] == [
        (str(guide), 1, f"alpha beta{separator}- gamma delta")
    ]


@pytest.mark.parametrize(
    ("document", "expected"),
    [
        pytest.param(
            "Keep every function short and focused.\n> Note: the tests are exempt from this rule.\nRun the suite:\n"
            "```bash\npython -B tests/run_validation.py\n```\n",
            [
                (1, "Keep every function short and focused."),
                (2, "> Note: the tests are exempt from this rule. Run the suite:"),
            ],
            id="reproduction",
        ),
        pytest.param(
            "Keep rules short.\n> Note: tests are exempt.\n",
            [(1, "Keep rules short."), (2, "> Note: tests are exempt.")],
            id="quote",
        ),
        pytest.param(
            "Quoted text.\n> more quoted text\n",
            [(1, "Quoted text."), (2, "> more quoted text")],
            id="quote-after-text",
        ),
        pytest.param(
            "> Quoted.\n> Still quoted.\n- an item\n",
            [(1, "> Quoted. > Still quoted."), (3, "- an item")],
            id="quote-then-item",
        ),
        pytest.param(
            "Run the suite:\n```bash\npython -B tests/run.py\n```\nAfter the fence.\n",
            [(1, "Run the suite:"), (5, "After the fence.")],
            id="fence",
        ),
        pytest.param("- an item\n  ~~~\n  code in the item\n  ~~~\n", [(1, "- an item")], id="fence-in-item"),
        pytest.param("Some text.\n\n    indented code\n", [(1, "Some text.")], id="indented-code"),
        pytest.param(
            "Text continues\n    indented past four\n", [(1, "Text continues indented past four")], id="lazy-indented"
        ),
        pytest.param(
            "First rule.\n***\nSecond rule.\n", [(1, "First rule."), (3, "Second rule.")], id="thematic-break"
        ),
        pytest.param("First rule.\n___\n", [(1, "First rule.")], id="underscore-break"),
        pytest.param("Steps follow.\n1. first step\n", [(1, "Steps follow."), (2, "1. first step")], id="numbered"),
        pytest.param("Text.\n2. no list here\n", [(1, "Text. 2. no list here")], id="numbered-not-one"),
        pytest.param("Text.\n+ plus item\n", [(1, "Text."), (2, "+ plus item")], id="plus-item"),
        pytest.param("Text.\n1) paren item\n", [(1, "Text."), (2, "1) paren item")], id="numbered-paren"),
        pytest.param(
            "1. first step\n2. second step\n", [(1, "1. first step"), (2, "2. second step")], id="numbered-list"
        ),
        pytest.param("Text.\n    # not heading\n", [(1, "Text. # not heading")], id="lazy-heading-shape"),
        pytest.param("- an item\n    # Item heading\n", [(1, "- an item")], id="heading-in-item"),
        # Past MAX_BLOCK_INDENT columns from the item's content, a heading-shaped line continues the item's text.
        pytest.param("- an item\n      # deep text\n", [(1, "- an item # deep text")], id="deep-line-in-item"),
        pytest.param("- an item\n# Heading\nAfter.\n", [(1, "- an item"), (3, "After.")], id="heading-after-item"),
        pytest.param("Text.\n   # Heading\nAfter.\n", [(1, "Text."), (3, "After.")], id="heading-indented-three"),
        pytest.param("Text.\n\u00a0\nMore.\n", [(1, "Text. \u00a0 More.")], id="no-break-space-line"),
        pytest.param(
            "| a | b |\n| - | - |\nAfter text.\n",
            [(1, "| a | b |"), (2, "| - | - |"), (3, "After text.")],
            id="line-after-table-row",
        ),
        pytest.param(
            "1. an item\n\n    # Item heading\nAfter.\n", [(1, "1. an item"), (4, "After.")], id="heading-after-blank"
        ),
        pytest.param("Text.\n```\ncode line\nmore code\n", [(1, "Text.")], id="unclosed-fence"),
        pytest.param(
            "Build rules\n===========\nRun the suite before every push.\n",
            [(1, "Build rules =========== Run the suite before every push.")],
            id="setext-limit",
        ),
        pytest.param(
            "Keep the index short.\n<!-- generated:summary -->\nMore prose here.\n",
            [(1, "Keep the index short. <!-- generated:summary --> More prose here.")],
            id="html-limit",
        ),
        pytest.param("Tag notes.\n#hashtag stays text\n", [(1, "Tag notes. #hashtag stays text")], id="hashtag"),
        pytest.param("#hashtag opens a paragraph\n", [(1, "#hashtag opens a paragraph")], id="hashtag-first"),
        pytest.param("# Title\nBody text.\n#\nMore.\n", [(2, "Body text."), (4, "More.")], id="headings"),
        pytest.param(
            "- an item\n  its second line\n- next\n", [(1, "- an item its second line"), (3, "- next")], id="item-lines"
        ),
        pytest.param(
            "Text.\n| a | b |\n| - | - |\n", [(1, "Text."), (2, "| a | b |"), (3, "| - | - |")], id="table-rows"
        ),
    ],
)
def test_a_destination_block_is_a_block_as_github_renders_it(
    document: str, expected: list[tuple[int, str]], tmp_path: Path
) -> None:
    guide = write(tmp_path / "CLAUDE.md", document)
    blocks = memory_audit.destination_blocks([guide])
    assert [(start, text) for _, start, text, _ in blocks] == expected


@pytest.mark.parametrize("separator", TEXT_SEPARATORS)
def test_reindex_breaks_the_index_and_a_body_only_where_commonmark_breaks_a_line(
    separator: str, tmp_path: Path
) -> None:
    write(tmp_path / "plain.md", f"---\nname: plain\n---\n\nFirst{separator}# Second\n")
    current = f"# Notes{separator}- [Gone](gone.md) — x\n- [Plain](plain.md)\n"
    write(tmp_path / "MEMORY.md", current)
    rebuilt = memory_audit.reindex(tmp_path)
    assert rebuilt["dropped"] == []
    assert rebuilt["content"] == f"# Notes{separator}- [Gone](gone.md) — x\n- [Plain](plain.md) — First # Second\n"


@pytest.mark.parametrize(
    ("document", "expected"),
    [
        # The documents every reader of Markdown's blocks splits alike, through markdown_sections' `blocks`.
        pytest.param("Text.\n> quoted\n", [(1, "Text."), (2, "> quoted")], id="quote"),
        pytest.param("Text.\n***\nMore.\n", [(1, "Text."), (3, "More.")], id="thematic-break"),
        pytest.param("Text.\n1. first\n", [(1, "Text."), (2, "1. first")], id="item-numbered-1"),
        pytest.param("Text.\n2. second\n", [(1, "Text. 2. second")], id="line-numbered-2"),
        pytest.param("Text.\n\n    code\n", [(1, "Text.")], id="indented-code"),
        pytest.param(
            "1. Run it.\n\n   It prints.\n2. Then stop.\n",
            [(1, "1. Run it."), (3, "It prints."), (4, "2. Then stop.")],
            id="item-after-an-item-s-paragraph",
        ),
    ],
)
def test_destination_blocks_split_as_every_markdown_block_reader_splits_them(
    document: str, expected: list[tuple[int, str]]
) -> None:
    assert memory_audit.passages(document.split("\n")) == expected


def test_a_destination_document_is_read_as_utf_8_with_each_undecodable_byte_replaced(tmp_path: Path) -> None:
    guide = tmp_path / "CLAUDE.md"
    guide.write_bytes("Café rule text.\n".encode() + b"Broken \xff byte.\n")
    blocks = memory_audit.destination_blocks([guide])
    assert [(start, text) for _, start, text, _ in blocks] == [(1, "Café rule text. Broken \ufffd byte.")]


@pytest.mark.parametrize(
    ("body", "hook"),
    [
        ("#hashtag notes\n", "#hashtag notes"),
        ("# Plain heading\n", "Plain heading"),
        ("## Closed heading ##\n", "Closed heading"),
        ("#\nText.\n", ""),
        ("\n\n", ""),
    ],
)
def test_a_derived_hook_drops_an_atx_heading_s_marks_and_keeps_a_hashtag(body: str, hook: str, tmp_path: Path) -> None:
    write(tmp_path / "plain.md", body)
    write(tmp_path / "MEMORY.md", "- [Plain](plain.md)\n")
    expected = "- [Plain](plain.md)" + (f" — {hook}" if hook else "") + "\n"
    assert memory_audit.reindex(tmp_path)["content"] == expected


def test_a_folder_the_destination_walk_could_not_list_raises_the_error_the_walk_recorded(tmp_path: Path) -> None:
    write(tmp_path / "docs" / "guide.md", "rules\n")
    recorded = PermissionError(13, "Permission denied", str(tmp_path / "docs" / "notes"))
    walk = folder_walk.Walk(
        not_entered=[folder_walk.NotEntered(tmp_path / "docs" / "notes", "unlistable", "cannot be listed", recorded)]
    )
    with mock.patch.object(TreeReader, "search", return_value=walk), pytest.raises(PermissionError) as raised:
        memory_audit.pattern_files(tmp_path, "docs/**/*.md")
    assert raised.value is recorded


def test_no_pattern_reads_a_run_of_a_memory_s_text_again() -> None:
    known = {
        "memory_audit.PATH_LIKE": (
            ["UNKNOWN"],
            "the alternative that matches nothing is the text's end, in a lookahead whose turn always reads a name",
        )
    }
    assert_known_shapes(known, memory_audit)


@pytest.mark.parametrize(
    ("old", "new", "alphabet"),
    [
        pytest.param(
            r"^\s*(?:[—–:-]\s*)?(?P<hook>.*?)\s*$",  # noqa: RUF001 - the en dash is meant
            memory_audit.INDEX_HOOK,
            "a -:\t",
            id="an-index-line-s-hook",
        ),
        pytest.param(
            r"^\s*(?P<key>[A-Za-z_][\w-]*)\s*:\s*(?P<value>.*)$",
            memory_audit.FRONTMATTER_KEY,
            "a: -\t",
            id="a-frontmatter-key",
        ),
    ],
)
def test_a_pattern_written_again_matches_as_it_did(old: str, new: re.Pattern[str], alphabet: str) -> None:
    assert_matched_alike(re.compile(old), new, "match", short_texts(alphabet, 6))


def test_a_wiki_link_is_named_as_the_earlier_pattern_named_it() -> None:
    earlier = re.compile(r"\[\[([^\]]+)\]\]")
    for text in short_texts("[]a", 9):
        assert memory_audit.WIKI_LINK.findall(text) == earlier.findall(text), text
