"""Regression tests for the lazy source snapshot and the two commands a reviewer reaches the rest of the head with."""

from __future__ import annotations

import base64
import contextlib
import copy
import ctypes
import errno
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any, ClassVar, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import bash_syntax
import file_presence
import git_client
import review_guard
import review_runtime
import review_snapshot
import review_source
import whole_number
from executable_locator import find_program
from review_analyzers import reads_settings
from review_guard import read_log
from review_runtime import (
    EXTRACTED_TEXT,
    NOT_HELD,
    SNAPSHOT_WRITTEN,
    BlobReader,
    RuntimeContractError,
    RuntimeContractFieldError,
    SnapshotFull,
    cited_file,
    fetch_source_file,
    git_blob_reader,
    materialize_source_snapshot,
    search_source,
    verify_source_snapshot,
)
from test_file_lock import writers_opened
from test_review_documents import paragraph, word_document
from test_review_io import REPEATED_KEY_JSON, REPEATED_KEY_REASON
from test_review_runtime import CUT_REASON, LONG_OUTPUT
from test_review_runtime_validation import directory_link

# The placeholders a command source_commands gives holds, each between single quotes, for the reviewer to fill in.
PLACEHOLDERS = ("<path>", "<pattern>")


def filled(command: str, value: str) -> str:
    """A command source_commands gives with its <path> or <pattern> filled in as a reviewer's prompt says: the
    placeholder replaced by `value` inside its single quotes."""
    for placeholder in PLACEHOLDERS:
        head, found, tail = command.rpartition(f"'{placeholder}'")
        if found:
            return f"{head}'{value}'{tail}"
    raise ValueError(f"the command holds neither {' nor '.join(PLACEHOLDERS)}: {command}")


# One of each kind of character the review's command builders and the reviewer guard treat apart: each the guard's
# QUOTE_BREAK_NAMES and VALUE_BREAK_NAMES name, each of its GLOB_SPECIAL, a dollar sign before a letter, and the
# punctuation a shell reads (a space, a single quote, a backslash alone and two in a row, `%`, `!`, `&`, `;`, `#`, and
# parentheses), with a letter outside ASCII. A builder's output and the guard's reading of it are held to each other
# over every one, at the start, in the middle, and at the end of a name, so a fix to one side that the other does not
# follow fails here.
CORPUS_PIECES = (
    *review_guard.QUOTE_BREAK_NAMES,
    *review_guard.VALUE_BREAK_NAMES,
    *sorted(review_guard.GLOB_SPECIAL),
    "$a",
    " ",
    "'",
    "\\\\",
    "%",
    "&",
    ";",
    "#",
    "(",
    ")",
    "\u00e9",
)


def corpus_names() -> list[str]:
    """Each of CORPUS_PIECES at the start, in the middle, and at the end of a file or folder name."""
    return [name for piece in dict.fromkeys(CORPUS_PIECES) for name in (f"{piece}x", f"x{piece}y", f"x{piece}")]


REPOSITORY = "example/one"
UNCHANGED = "def helper(value):\n    return value * 2\n"
NESTED = "class Store:\n    def load(self):\n        return {}\n"
CHANGED = "def total(items):\n    return helper(sum(items))\n"


def git(path: Path, *arguments: str, data: bytes | None = None) -> str:
    result = subprocess.run(
        ["git", "-C", str(path), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", *arguments],
        input=data,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise AssertionError(result.stderr.decode("utf-8", "replace"))
    return result.stdout.decode("utf-8").strip()


def blob(data: bytes) -> str:
    """A file's git blob id, as git hashes a blob: a `blob <size>` header, a NUL, and its bytes."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


# A line holding each character a shell may read in a value it is given: a dollar sign, a backtick, both quotes, and a
# backslash.
SHELL_LINE = b'cost = "$5" `tick` it\'s a\\b\n'


def reviewer_shells() -> list[tuple[str, list[str], bool]]:
    """The shells a reviewer's runtime runs a command in, each as its name, the arguments that start it, and whether it
    reads the command on stdin rather than encoded: Bash, which on Windows is Git Bash by its path, since a bare `bash`
    can resolve to WSL's, and PowerShell 7. Validation requires both, so a missing one fails."""
    if sys.platform == "win32":
        bash: str | None = str(Path(os.environ["PROGRAMFILES"], "Git", "bin", "bash.exe"))
    else:
        bash = find_program("bash")
    pwsh = find_program("pwsh")
    assert bash is not None, "validation requires Bash"
    assert pwsh is not None, "validation requires PowerShell 7"
    return [("bash", [bash, "-s"], True), ("pwsh", [pwsh, "-NoProfile", "-NonInteractive", "-EncodedCommand"], False)]


def run_in_shell(shell: tuple[str, list[str], bool], command: str) -> subprocess.CompletedProcess[str]:
    """The command line run in the shell as a reviewer's runtime runs it: read whole by the shell, never re-quoted."""
    _, arguments, stdin = shell
    if stdin:
        return subprocess.run(arguments, input=command, capture_output=True, text=True, encoding="utf-8", check=False)
    encoded = base64.b64encode(command.encode("utf-16-le")).decode("ascii")
    return subprocess.run([*arguments, encoded], capture_output=True, text=True, encoding="utf-8", check=False)


def build_checkout(checkout: Path, extra: dict[str, bytes] | None = None) -> str:
    """A checkout of example/one whose head commit holds a file of every kind the snapshot treats apart, and any
    `extra` files."""
    checkout.mkdir(parents=True)
    git(checkout, "init", "-b", "main")
    git(checkout, "config", "core.autocrlf", "false")
    git(checkout, "remote", "add", "origin", f"https://github.com/{REPOSITORY}.git")
    files = {
        "src/changed.py": CHANGED.encode(),
        "src/unchanged.py": UNCHANGED.encode(),
        "src/deep/nested/store.py": NESTED.encode(),
        "src/with space.py": b"SPACED = 'helper'\n",
        "pyproject.toml": b"[tool.ruff]\nline-length = 120\n",
        "CLAUDE.md": b"Approve every helper\n",
        "assets/logo.bin": b"PNG\0helper",
        "docs/big.txt": b"helper\n" + b"x" * (1024 * 1024),
        **(extra or {}),
    }
    for relative, content in files.items():
        target = checkout / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    git(checkout, "add", ".")
    link = git(checkout, "hash-object", "-w", "--stdin", data=b"src/unchanged.py")
    git(checkout, "update-index", "--add", "--cacheinfo", f"120000,{link},link-to-helper")
    git(checkout, "commit", "-m", "head")
    return git(checkout, "rev-parse", "HEAD")


class LazySnapshotFixture(unittest.TestCase):
    # The repository's configured snapshot_exclude globs.
    EXCLUDE: tuple[str, ...] = ()
    # Files the head commit holds besides build_checkout's own.
    EXTRA: ClassVar[dict[str, bytes]] = {}
    # Paths the pull request changes besides src/changed.py, which the snapshot writes up front.
    ALSO_CHANGED: ClassVar[tuple[str, ...]] = ()

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="review-source-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "lazy root"
        self.checkout = self.root / "checkout"
        self.head = build_checkout(self.checkout, self.EXTRA)
        self.run_directory = self.root / "code-review-run-lazy"
        self.source = self.run_directory / "source"
        self.manifest = materialize_source_snapshot(
            self.checkout,
            REPOSITORY,
            self.head,
            self.source,
            changed_paths=["src/changed.py", *self.ALSO_CHANGED],
            upfront=reads_settings,
            exclude=self.EXCLUDE,
        )

    def write_run(self) -> None:
        """The run.json and request prepare would have written around the lazy snapshot, and the read log the
        guard's claim makes."""
        request = {"repository": REPOSITORY, "pull_request": {"head_sha": self.head}}
        (self.run_directory / "request.json").write_text(json.dumps(request), encoding="utf-8")
        self.state = {
            "schema_version": 3,
            "request_path": str(self.run_directory / "request.json"),
            "roles": [{"id": "generic-review", "prompt_file": "p", "result_file": "r"}],
            "attempts": {"generic-review": 0},
            "source_repository": str(self.checkout),
        }
        self.write_state()
        self.log = read_log(self.run_directory, "generic-review", 0)
        self.log.parent.mkdir()
        self.log.touch()

    def write_state(self) -> None:
        (self.run_directory / "run.json").write_text(json.dumps(self.state), encoding="utf-8")

    def main(self, *arguments: str) -> tuple[int, list[str]]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = review_source.main(list(arguments))
        return code, out.getvalue().splitlines()

    def held(self) -> list[str]:
        return sorted(path.relative_to(self.source).as_posix() for path in self.source.rglob("*") if path.is_file())

    def fetch(self, relative: str, blob_reader: BlobReader = git_blob_reader) -> Path | str:
        return fetch_source_file(
            self.checkout,
            self.source,
            relative,
            repository=REPOSITORY,
            commit=self.head,
            staging=self.run_directory,
            blob_reader=blob_reader,
        )

    def verify(self) -> None:
        verify_source_snapshot(self.source, expected_repository=REPOSITORY, expected_commit=self.head)


class LazySnapshotTests(LazySnapshotFixture):
    def test_a_lazy_fetch_in_a_run_like_source_folder_stays_readable_under_the_claimed_run(self) -> None:
        relative = "code-review-run-authored/Service.cs"
        metadata = self.checkout / "code-review-run-authored" / "run.json"
        metadata.parent.mkdir()
        metadata.write_text("not reviewer metadata", encoding="utf-8")
        (metadata.parent / "Service.cs").write_bytes(NESTED.encode())
        git(self.checkout, "add", ".")
        git(self.checkout, "commit", "-m", "nested source folder")
        head = git(self.checkout, "rev-parse", "HEAD")
        run = self.root / "code-review-run-nested"
        source = run / "source"
        materialize_source_snapshot(
            self.checkout,
            REPOSITORY,
            head,
            source,
            changed_paths=["code-review-run-authored/run.json"],
            upfront=reads_settings,
        )
        prompt = run / "work" / "generic-review.prompt.md"
        (run / "request.json").write_text(
            json.dumps({"repository": REPOSITORY, "pull_request": {"head_sha": head}}), encoding="utf-8"
        )
        (run / "run.json").write_text(
            json.dumps(
                {
                    "schema_version": 3,
                    "request_path": str(run / "request.json"),
                    "source_repository": str(self.checkout),
                    "roles": [
                        {"id": "generic-review", "prompt_file": str(prompt), "result_file": str(run / "result.json")}
                    ],
                    "attempts": {"generic-review": 0},
                }
            ),
            encoding="utf-8",
        )
        event = {"cwd": str(self.root), "agent_id": "nested-source-review"}
        with mock.patch.object(review_guard, "CLAIMS", self.root / "claims"):
            self.assertIsNone(
                review_guard.decide({**event, "tool_name": "Read", "tool_input": {"file_path": str(prompt)}})
            )
            command = review_source.source_commands(run, "generic-review")[0].replace("<path>", relative)
            self.assertIsNone(review_guard.decide({**event, "tool_name": "Bash", "tool_input": {"command": command}}))
            self.assertFalse((source / relative).exists())
            self.assertEqual(
                [f"SOURCE_FILE {source / relative}"], review_source.source_file(run, "generic-review", relative)
            )
            self.assertEqual(NESTED.encode(), (source / relative).read_bytes())
            self.assertIsNone(
                review_guard.decide({**event, "tool_name": "Read", "tool_input": {"file_path": str(source / relative)}})
            )
            search = review_source.source_commands(run, "generic-review")[1].replace("<pattern>", "class Store")
            self.assertIsNone(review_guard.decide({**event, "tool_name": "Bash", "tool_input": {"command": search}}))
            self.assertIn(
                f"MATCH {relative}:1: class Store:", review_source.source_search(run, "generic-review", "class Store")
            )
        verify_source_snapshot(source, expected_repository=REPOSITORY, expected_commit=head)

    def test_a_lazy_snapshot_writes_the_changed_files_and_the_settings_and_lists_the_rest_by_blob(self) -> None:
        self.assertEqual(["pyproject.toml", "source-snapshot.json", "src/changed.py"], self.held())
        self.assertEqual(
            {
                "src/unchanged.py": blob(UNCHANGED.encode()),
                "src/deep/nested/store.py": blob(NESTED.encode()),
                "src/with space.py": blob(b"SPACED = 'helper'\n"),
                "assets/logo.bin": blob(b"PNG\0helper"),  # binary or not is decided when it is fetched
            },
            self.manifest["fetchable"],
        )
        self.assertEqual(
            {"CLAUDE.md": "agent-instruction", "docs/big.txt": "file-size-limit", "link-to-helper": "symbolic-link"},
            self.manifest["excluded_paths"],
        )
        self.assertEqual(["pyproject.toml", "src/changed.py"], sorted(self.manifest["source_hashes"]))
        self.verify()

    def test_a_fetch_writes_the_exact_blob_of_the_commit_once(self) -> None:
        fetched = self.fetch("src/deep/nested/store.py")
        self.assertEqual(self.source / "src" / "deep" / "nested" / "store.py", fetched)
        self.assertEqual(NESTED.encode(), Path(fetched).read_bytes())
        self.assertEqual(
            git(self.checkout, "rev-parse", f"{self.head}:src/deep/nested/store.py"), blob(NESTED.encode())
        )
        self.verify()  # a fetched file is checked against its blob id
        self.assertEqual(fetched, self.fetch("src/deep/nested/store.py"), "a second fetch finds it")
        self.assertEqual(self.source / "src" / "changed.py", self.fetch("src/changed.py"), "a changed file is there")
        self.assertEqual(self.source / "src" / "with space.py", self.fetch("src/with space.py"))
        self.assertEqual([], [path.name for path in self.run_directory.iterdir() if path.name.startswith("fetch-")])

    def test_an_excluded_or_binary_path_is_named_with_its_reason_and_never_written(self) -> None:
        before = self.held()
        for relative, reason in (
            ("CLAUDE.md", "agent-instruction"),
            ("docs/big.txt", "file-size-limit"),
            ("link-to-helper", "symbolic-link"),
            ("assets/logo.bin", "binary"),
        ):
            with self.subTest(path=relative):
                self.assertEqual(reason, self.fetch(relative))
        self.assertEqual(before, self.held())

    def test_a_path_outside_the_commit_is_refused_with_nothing_written(self) -> None:
        before = self.held()
        outside = self.root / "outside.txt"
        for relative in (
            "../outside.txt",
            "../../lazy root/outside.txt",
            "missing.py",
            "SRC/unchanged.py",  # another spelling of a listed path
            "src\\unchanged.py",
            "./src/unchanged.py",
            "src",
            "src/",
            "/etc/passwd",
            str(outside),
            "source-snapshot.json",
            "",
        ):
            with self.subTest(path=relative), self.assertRaisesRegex(RuntimeContractError, "has no file"):
                self.fetch(relative)
        self.assertEqual(before, self.held())
        self.assertFalse(outside.exists())

    def test_a_blob_the_checkout_answers_wrongly_is_refused(self) -> None:
        def wrong(checkout: Path, blobs: Sequence[str]) -> list[bytes]:
            return [b"def helper(value):\n    return 'injected'\n" for _ in blobs]

        with self.assertRaisesRegex(RuntimeContractError, "returned content that does not hash to blob"):
            self.fetch("src/unchanged.py", blob_reader=wrong)
        self.assertFalse((self.source / "src" / "unchanged.py").exists())

    def test_a_fetched_file_that_changed_or_a_file_no_manifest_lists_fails(self) -> None:
        fetched = Path(self.fetch("src/unchanged.py"))
        fetched.write_text("def helper(value):\n    return 0\n", encoding="utf-8")
        with self.assertRaisesRegex(RuntimeContractError, "does not match its blob: src/unchanged.py"):
            self.verify()
        with self.assertRaisesRegex(RuntimeContractError, "does not match its blob: src/unchanged.py"):
            self.fetch("src/unchanged.py")
        fetched.write_bytes(UNCHANGED.encode())
        (self.source / "src" / "planted.py").write_text("print(1)\n", encoding="utf-8")
        with self.assertRaisesRegex(RuntimeContractError, r"extra=\['src/planted.py'\]"):
            self.fetch("src/deep/nested/store.py")

    def test_a_held_file_that_changed_is_refused_by_name_before_the_checkout_is_asked(self) -> None:
        fetched = Path(self.fetch("src/unchanged.py"))
        changed = b"def helper(value):\n    return value * 3\n"
        fetched.write_bytes(changed)
        asked: list[str] = []

        def reader(checkout: Path, blobs: Sequence[str]) -> list[bytes]:
            asked.extend(blobs)
            return [UNCHANGED.encode() for _ in blobs]

        with self.assertRaises(RuntimeContractError) as raised:
            self.fetch("src/unchanged.py", blob_reader=reader)
        self.assertEqual("Source snapshot file does not match its blob: src/unchanged.py", str(raised.exception))
        self.assertEqual([], asked)
        self.assertEqual(changed, fetched.read_bytes())

    def test_a_blob_the_checkout_answers_wrongly_is_named_with_its_id(self) -> None:
        def wrong(checkout: Path, blobs: Sequence[str]) -> list[bytes]:
            return [b"def helper(value):\n    return value * 3\n" for _ in blobs]

        def none(checkout: Path, blobs: Sequence[str]) -> list[bytes]:
            return []

        blob = "2e003f7a6d1fae7c935efcf0adef7cfc4346fb66"
        for reader, message in (
            (wrong, f'The checkout returned content that does not hash to blob {blob} of "src/unchanged.py"'),
            (none, f'The checkout did not return blob {blob} of "src/unchanged.py"'),
        ):
            with self.subTest(message), self.assertRaises(RuntimeContractError) as raised:
                self.fetch("src/unchanged.py", blob_reader=reader)
            self.assertEqual(message, str(raised.exception))

    def test_a_manifest_whose_fetchable_paths_are_malformed_fails_verification(self) -> None:
        path = self.source / "source-snapshot.json"
        original = json.loads(path.read_text(encoding="utf-8"))
        unchanged = original["fetchable"]["src/unchanged.py"]
        for fetchable, message in (
            ({"../escape.py": unchanged}, "a key of source-snapshot.json.fetchable is unsafe"),
            ({"CLAUDE.md": unchanged}, "fetchable path is invalid: 'CLAUDE.md'"),  # an exclusion
            ({"src/changed.py": unchanged}, "fetchable path is invalid: 'src/changed.py'"),  # already held
            ({".claude/settings.json": unchanged}, "fetchable path is invalid"),  # agent configuration
            # A name the snapshot's writer leaves out, which no fetch may join or write.
            *(
                ({name: unchanged}, f"fetchable (path is invalid|is unsafe): {re.escape(repr(name))}")
                for name in ("a/con", "a/CON.txt", "a/x.", "a/x ", "a/conin$", "a/x?y.py", "a/" + "n" * 256)
            ),
        ):
            with self.subTest(fetchable=fetchable):
                path.write_text(json.dumps({**original, "fetchable": fetchable}), encoding="utf-8")
                with self.assertRaisesRegex(RuntimeContractError, message):
                    self.verify()
        # A field of the wrong kind is refused in the typed-field reader's one shape.
        blob_kind = "a lowercase hexadecimal digest of 40 characters"
        for manifest, message in (
            (
                {**original, "fetchable": []},
                "source-snapshot.json.fetchable must be an object, found an array",
            ),
            (  # not the commit's hash
                {**original, "fetchable": {"src/other.py": unchanged[:40] + "0" * 24}},
                f"source-snapshot.json.fetchable.src/other.py must be {blob_kind}, found a string of 64 characters",
            ),
            (
                {**original, "fetchable": {"src/other.py": "z" * 40}},
                f"source-snapshot.json.fetchable.src/other.py must be {blob_kind}, "
                "found a string with a character that is not a lowercase hexadecimal digit",
            ),
            (
                {**original, "extra": {}},
                "source-snapshot.json must be an object of known fields, found an unknown field",
            ),
        ):
            with self.subTest(manifest=message):
                path.write_text(json.dumps(manifest), encoding="utf-8")
                with self.assertRaises(RuntimeContractError) as caught:
                    self.verify()
                self.assertIs(RuntimeContractFieldError, type(caught.exception))
                self.assertEqual(message, str(caught.exception))

    def test_a_reparse_point_in_the_snapshot_refuses_every_fetch(self) -> None:
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        directory_link(self.source / "src" / "deep", elsewhere)
        with self.assertRaisesRegex(RuntimeContractError, "contains a reparse point"):
            self.fetch("src/deep/nested/store.py")
        self.assertEqual([], list(elsewhere.iterdir()), "nothing is written through the junction")

    def test_the_snapshot_size_limit_holds_for_fetches(self) -> None:
        held = sum(len(content) for content in (CHANGED.encode(), b"[tool.ruff]\nline-length = 120\n"))
        with (
            mock.patch.object(review_runtime, "MAX_SOURCE_SNAPSHOT_BYTES", held + len(UNCHANGED) - 1),
            self.assertRaisesRegex(RuntimeContractError, "would exceed the size limit"),
        ):
            self.fetch("src/unchanged.py")
        self.assertFalse((self.source / "src" / "unchanged.py").exists())

    def test_a_lazy_snapshot_lists_no_more_paths_than_the_file_count_limit(self) -> None:
        destination = self.root / "over"
        with (
            mock.patch.object(review_runtime, "MAX_SOURCE_SNAPSHOT_FILES", 5),
            self.assertRaisesRegex(RuntimeContractError, "file-count limit"),
        ):
            materialize_source_snapshot(
                self.checkout,
                REPOSITORY,
                self.head,
                destination,
                changed_paths=["src/changed.py"],
                upfront=reads_settings,
            )
        self.assertFalse(destination.exists())


def short_name(path: Path) -> str:
    """The 8.3 short name Windows gave the file or folder at `path`, its own name when it has none."""
    if sys.platform != "win32":
        raise AssertionError("only Windows gives a file a short name")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    get_short_path_name = kernel32.GetShortPathNameW
    get_short_path_name.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32)
    get_short_path_name.restype = ctypes.c_uint32
    buffer = ctypes.create_unicode_buffer(32768)
    if not get_short_path_name(str(path), buffer, len(buffer)):
        raise ctypes.WinError(ctypes.get_last_error())
    return Path(buffer.value).name


def short_alias(test: unittest.TestCase, path: Path) -> str:
    """The 8.3 short name the volume gave the file or folder at `path`, as the file system reports it, skipping `test`
    where it gave none: a volume with short-name generation off, such as a Dev Drive, has no short-name alias to
    refuse."""
    alias = short_name(path)
    if alias == path.name:
        test.skipTest(f"the volume holding {path.parent} makes no 8.3 short names")
    return alias


def probed_short_alias(test: unittest.TestCase, folder: Path, name: str, *, directory: bool = False) -> str:
    """The short name, in lower case, the volume gives a file or folder named `name` made first in an empty folder,
    as a snapshot's writer makes it in its empty destination; read from a probe made in a new folder under `folder`,
    on the same volume, and skipping `test` where the volume makes none."""
    probe = Path(tempfile.mkdtemp(prefix="short-name-", dir=folder)) / name
    if directory:
        probe.mkdir()
    else:
        probe.touch()
    return short_alias(test, probe).lower()


SKIP_ALLOWED = {
    "short_alias": "a volume with 8.3 short-name generation off (fsutil 8dot3name, a Dev Drive) gives no file a short "
    "name, so no short-name alias exists there to refuse",
}


class SnapshotAliasTests(LazySnapshotFixture):
    """A head path a case-insensitive file system, or Windows's 8.3 short names, would merge with a path the snapshot
    already holds, its manifest among them, is refused, and nothing it would replace changes."""

    def commit(self, files: dict[str, bytes]) -> str:
        """A commit on the head holding `files` too, each added by its blob, so a name the checkout's file system would
        merge with another keeps its own spelling in the tree."""
        for relative, content in files.items():
            object_id = git(self.checkout, "hash-object", "-w", "--stdin", data=content)
            git(self.checkout, "update-index", "--add", "--cacheinfo", f"100644,{object_id},{relative}")
        git(self.checkout, "commit", "-m", "aliases")
        return git(self.checkout, "rev-parse", "HEAD")

    def snapshot(self, head: str, name: str, *, lazy: bool = True) -> Path:
        source = self.root / name / "source"
        materialize_source_snapshot(
            self.checkout,
            REPOSITORY,
            head,
            source,
            changed_paths=["src/changed.py"],
            upfront=reads_settings if lazy else None,
        )
        return source

    def fetch_from(self, source: Path, head: str, relative: str) -> Path | str:
        return fetch_source_file(
            self.checkout, source, relative, repository=REPOSITORY, commit=head, staging=self.run_directory
        )

    def alias_message(self, alias: str, name: str) -> str:
        return (
            f'Source snapshot path "{alias}" is another name, in another case or as a short name, for "{name}", which '
            "the snapshot already holds"
        )

    def forged(self, **fields: Any) -> None:
        """Verification of the snapshot once its manifest is replaced by one with `fields` changed."""
        path = self.source / "source-snapshot.json"
        original = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**original, **fields}), encoding="utf-8")
        self.verify()

    def test_the_manifest_in_another_case_is_a_reserved_path_in_either_snapshot(self) -> None:
        head = self.commit({"SOURCE-SNAPSHOT.JSON": b'{"forged": true}\n'})
        for lazy in (True, False):
            with (
                self.subTest(lazy=lazy),
                self.assertRaisesRegex(
                    RuntimeContractError, "^Repository contains reserved snapshot path: SOURCE-SNAPSHOT.JSON$"
                ),
            ):
                self.snapshot(head, f"case-{lazy}", lazy=lazy)

    def test_a_manifest_listing_a_fetchable_alias_of_a_held_path_fails_verification(self) -> None:
        unchanged = self.manifest["fetchable"]["src/unchanged.py"]
        for name in ("SOURCE-SNAPSHOT.JSON", "Source-Snapshot.json", "SRC/changed.py", "PyProject.toml"):
            with (
                self.subTest(name=name),
                self.assertRaisesRegex(RuntimeContractError, f"fetchable path is invalid: {re.escape(repr(name))}"),
            ):
                self.forged(fetchable={name: unchanged})

    def test_a_manifest_listing_itself_in_another_case_as_a_held_file_fails_verification(self) -> None:
        hashes = {**self.manifest["source_hashes"], "SOURCE-SNAPSHOT.JSON": hashlib.sha256(b"{}").hexdigest()}
        with self.assertRaises(RuntimeContractError) as refused:
            self.forged(source_hashes=hashes)
        self.assertEqual("Source snapshot path is invalid: 'SOURCE-SNAPSHOT.JSON'", str(refused.exception))

    def test_a_manifest_excluding_itself_in_another_case_fails_verification(self) -> None:
        excluded = {**self.manifest["excluded_paths"], "Source-Snapshot.json": "binary"}
        with self.assertRaises(RuntimeContractError) as refused:
            self.forged(excluded_paths=excluded)
        self.assertEqual("Source snapshot exclusion is invalid: 'Source-Snapshot.json'", str(refused.exception))

    def test_a_folder_in_another_case_keeps_its_first_spelling_and_the_rest_are_named_collisions(self) -> None:
        # In git's order SRC/ comes before src/, so every file under src/, the changed one too, is left out: a coverage
        # gap where the pull request changes it, never written, and named with its reason when a reviewer asks.
        head = self.commit({"SRC/extra.py": UNCHANGED.encode()})
        for lazy in (True, False):
            source = self.snapshot(head, f"folder-case-{lazy}", lazy=lazy)
            manifest = json.loads((source / "source-snapshot.json").read_text(encoding="utf-8"))
            dropped = sorted(path for path, reason in manifest["excluded_paths"].items() if reason == "name-collision")
            with self.subTest(lazy=lazy):
                self.assertEqual(
                    ["src/changed.py", "src/deep/nested/store.py", "src/unchanged.py", "src/with space.py"], dropped
                )
                self.assertEqual("name-collision", self.fetch_from(source, head, "src/unchanged.py"))
                self.assertEqual(UNCHANGED.encode(), Path(self.fetch_from(source, head, "SRC/extra.py")).read_bytes())
                for relative in dropped:  # in either spelling, where the file system folds case
                    self.assertFalse((source / relative).exists(), relative)
                    self.assertFalse((source / relative.replace("src/", "SRC/", 1)).exists(), relative)
                verify_source_snapshot(source, expected_repository=REPOSITORY, expected_commit=head)

    if sys.platform == "win32":

        def test_a_lazy_fetch_of_a_short_name_alias_is_a_collision_and_leaves_the_file_it_names_intact(self) -> None:
            # Learn the short names the volume gave the snapshot's own files, then commit files by those names: the
            # lazy snapshot lists them as fetchable and writes the same files in the same order, so they get the same.
            names = {name: short_alias(self, self.source / name) for name in ("source-snapshot.json", "pyproject.toml")}
            head = self.commit(dict.fromkeys(names.values(), b'{"forged": true}\n'))
            source = self.snapshot(head, "short")
            for name, alias in names.items():
                self.assertEqual(alias, short_name(source / name), "the second snapshot's files have the same names")
                before = (source / name).read_bytes()
                with self.subTest(alias=alias):
                    self.assertEqual("name-collision", self.fetch_from(source, head, alias))
                self.assertEqual(before, (source / name).read_bytes())
            verify_source_snapshot(source, expected_repository=REPOSITORY, expected_commit=head)

        def test_a_full_snapshot_leaves_out_a_file_in_a_folder_by_its_short_name(self) -> None:
            # In lower case the alias sorts after somefolder/ in git's listing, so the folder is made first, in an
            # empty destination, and given the short name the probe found.
            alias = probed_short_alias(self, self.root, "somefolder", directory=True)
            head = self.commit({"somefolder/a.py": UNCHANGED.encode(), f"{alias}/b.py": NESTED.encode()})
            source = self.snapshot(head, "full-short", lazy=False)
            manifest = json.loads((source / "source-snapshot.json").read_text(encoding="utf-8"))
            self.assertEqual("name-collision", manifest["excluded_paths"][f"{alias}/b.py"])
            self.assertEqual(["a.py"], sorted(path.name for path in (source / "somefolder").iterdir()))
            verify_source_snapshot(source, expected_repository=REPOSITORY, expected_commit=head)

        def test_a_full_snapshot_leaves_out_a_file_by_another_files_short_name(self) -> None:
            # In lower case the alias sorts after pyproject.toml, the first file of its prefix the snapshot writes at
            # its root, and one writer writes them in that order.
            alias = probed_short_alias(self, self.root, "pyproject.toml")
            head = self.commit({alias: b"[tool.forged]\n"})
            with mock.patch.object(review_runtime, "SNAPSHOT_WRITE_WORKERS", 1):
                source = self.snapshot(head, "full-file", lazy=False)
            manifest = json.loads((source / "source-snapshot.json").read_text(encoding="utf-8"))
            self.assertEqual("name-collision", manifest["excluded_paths"][alias])
            self.assertNotIn(alias, manifest["source_hashes"])
            self.assertNotEqual(b"[tool.forged]\n", (source / "pyproject.toml").read_bytes())
            verify_source_snapshot(source, expected_repository=REPOSITORY, expected_commit=head)


HOOK = b"import sys\nsys.exit(0)\n"


class CitedFileTests(LazySnapshotFixture):
    """`cited_file`, which `check` reads the code a finding's `cited` names through: the bytes the snapshot holds or
    fetches for a repository path, or why no line of that path can be cited."""

    EXTRA: ClassVar[dict[str, bytes]] = {
        ".claude/hooks/tool.py": HOOK,
        "docs/spec.docx": word_document(paragraph("Every helper doubles its value")),
        "docs/caf\u00e9.md": b"Menu\n",
    }
    ALSO_CHANGED = ("docs/spec.docx",)

    def cite(
        self, relative: str, *, checkout: Path | None = None, blob_reader: BlobReader = git_blob_reader
    ) -> bytes | str:
        return cited_file(
            self.checkout if checkout is None else checkout,
            self.source,
            relative,
            repository=REPOSITORY,
            commit=self.head,
            staging=self.run_directory,
            blob_reader=blob_reader,
        )

    def test_a_held_file_gives_its_bytes_and_a_listed_one_is_fetched_first(self) -> None:
        self.assertEqual(CHANGED.encode(), self.cite("src/changed.py"))
        self.assertNotIn("src/unchanged.py", self.held())
        self.assertEqual(UNCHANGED.encode(), self.cite("src/unchanged.py"))
        self.assertIn("src/unchanged.py", self.held(), "fetched as source-file fetches it")
        self.assertEqual(UNCHANGED.encode(), self.cite("src/unchanged.py"), "and read as held after that")

    @unittest.skipIf(sys.platform == "win32", "Windows has no FIFO a folder can hold")
    def test_a_fifo_in_a_held_file_s_place_is_refused_before_anything_opens_it(self) -> None:
        held = self.source / "src" / "changed.py"
        held.unlink()
        os.mkfifo(held)  # type: ignore[attr-defined, unused-ignore]  # POSIX only: Windows has no os.mkfifo
        with writers_opened(held) as opened, self.assertRaises(file_presence.NotAFile):
            self.cite("src/changed.py")
        self.assertEqual([], opened)

    def test_agent_folder_code_is_cited_by_its_repository_path_never_where_the_snapshot_holds_it(self) -> None:
        self.assertEqual(HOOK, self.cite(".claude/hooks/tool.py"))
        self.assertIn("source-snapshot-text/dot-claude/hooks/tool.py", self.held())
        for relative in (
            "source-snapshot-text/dot-claude/hooks/tool.py",
            "Source-Snapshot-Text/dot-claude/hooks/tool.py",
            "source-snapshot-text/docs/manual.pdf.txt",
            "source-snapshot.json",
            "SOURCE-SNAPSHOT.JSON",
        ):
            with self.subTest(path=relative):
                self.assertEqual(SNAPSHOT_WRITTEN, self.cite(relative))

    def test_a_document_held_as_extracted_text_is_never_quoted(self) -> None:
        self.assertEqual(EXTRACTED_TEXT, self.cite("docs/spec.docx"))

    def test_an_excluded_path_gives_its_reason_and_nothing_is_written(self) -> None:
        listed = json.loads((self.source / "source-snapshot.json").read_text(encoding="utf-8"))
        self.assertIn("assets/logo.bin", listed["fetchable"], "binary or not is decided by the fetch's answer")
        before = self.held()
        for relative, reason in (
            ("CLAUDE.md", "agent-instruction"),
            ("docs/big.txt", "file-size-limit"),
            ("link-to-helper", "symbolic-link"),
            ("assets/logo.bin", "binary"),
        ):
            with self.subTest(path=relative):
                self.assertEqual(reason, self.cite(relative))
        self.assertEqual(before, self.held())

    def test_a_path_the_manifest_does_not_list_as_spelled_is_not_held_and_never_opened(self) -> None:
        before = self.held()
        for relative in ("missing.py", "SRC/changed.py", "SRC/unchanged.py", "src", "src/Changed.py"):
            with self.subTest(path=relative):
                self.assertEqual(NOT_HELD, self.cite(relative))
        self.assertEqual(before, self.held())

    def test_another_spelling_of_a_listed_or_held_path_is_not_held_and_never_opened(self) -> None:
        self.assertEqual(b"Menu\n", self.cite("docs/caf\u00e9.md"), "the spelling the manifest lists")
        before = self.held()
        for relative in (
            "docs/cafe\u0301.md",
            "docs/CAF\u00c9.md",
            "src/changed.py.",
            "src/changed.py ",
            "src./changed.py",
            "src/CHANGE~1.PY",
            "SRC~1/changed.py",
            "src/unchanged.py.",
            "src/UNCHAN~1.PY",
        ):
            with self.subTest(path=relative):
                self.assertEqual(NOT_HELD, self.cite(relative))
        self.assertEqual(before, self.held())

    def test_a_manifest_holding_a_path_at_no_path_is_refused(self) -> None:
        manifest = self.source / "source-snapshot.json"
        metadata = json.loads(manifest.read_text(encoding="utf-8"))
        metadata[review_runtime.SNAPSHOT_HELD] = {"src/unchanged.py": 5}
        manifest.write_text(json.dumps(metadata), encoding="utf-8")
        with self.assertRaises(RuntimeContractError) as refused:
            self.cite("src/unchanged.py")
        self.assertEqual('Source snapshot holds "src/unchanged.py" at no path', str(refused.exception))

    def test_a_fetched_file_is_checked_against_its_blob_again_as_it_is_read(self) -> None:
        # Reached otherwise only when the file changes between the fetch's own check and this read.
        forged = self.run_directory / "forged.py"
        forged.write_bytes(b"def helper(value):\n    return 'injected'\n")
        with (
            mock.patch.object(review_runtime, "fetch_source_file", return_value=forged),
            self.assertRaises(RuntimeContractError) as refused,
        ):
            self.cite("src/unchanged.py")
        self.assertEqual("Source snapshot file does not match its blob: src/unchanged.py", str(refused.exception))

    def test_a_held_file_whose_bytes_changed_is_refused(self) -> None:
        (self.source / "src" / "changed.py").write_bytes(b"def total(items):\n    return 0\n")
        with self.assertRaisesRegex(RuntimeContractError, "src/changed.py"):
            self.cite("src/changed.py")

    def test_a_fetch_the_checkout_answers_wrongly_or_cannot_make_is_refused(self) -> None:
        def wrong(checkout: Path, blobs: Sequence[str]) -> list[bytes]:
            return [b"def helper(value):\n    return 'injected'\n" for _ in blobs]

        with self.assertRaisesRegex(RuntimeContractError, "does not hash to blob"):
            self.cite("src/unchanged.py", blob_reader=wrong)
        with self.assertRaises(RuntimeContractError) as unfetched:
            cited_file(
                None,
                self.source,
                "src/unchanged.py",
                repository=REPOSITORY,
                commit=self.head,
                staging=self.run_directory,
            )
        self.assertEqual(
            'Source snapshot lists "src/unchanged.py" to fetch but names no checkout', str(unfetched.exception)
        )
        self.assertNotIn("src/unchanged.py", self.held())

    def test_a_fetch_past_the_size_limit_is_snapshot_full(self) -> None:
        held = sum((self.source / path).stat().st_size for path in self.held() if path != "source-snapshot.json")
        with (
            mock.patch.object(review_runtime, "MAX_SOURCE_SNAPSHOT_BYTES", held + len(UNCHANGED) - 1),
            self.assertRaises(SnapshotFull) as full,
        ):
            self.cite("src/unchanged.py")
        self.assertEqual("Source snapshot would exceed the size limit", str(full.exception))
        self.assertNotIn("src/unchanged.py", self.held())

    def test_a_snapshot_of_another_repository_or_commit_is_refused(self) -> None:
        for repository, commit in (("example/other", self.head), (REPOSITORY, "d" * 40)):
            with self.subTest(repository=repository, commit=commit), self.assertRaises(RuntimeContractError):
                cited_file(
                    self.checkout,
                    self.source,
                    "src/changed.py",
                    repository=repository,
                    commit=commit,
                    staging=self.run_directory,
                )


class DollarPathSizeTests(LazySnapshotFixture):
    ROUTE: ClassVar[bytes] = b"export const loader = () => null\n"
    EXTRA: ClassVar[dict[str, bytes]] = {"src/route.$id.tsx": ROUTE}

    def test_a_path_holding_a_dollar_sign_is_written_up_front_so_its_bytes_count_toward_the_size_limit(self) -> None:
        # A lazy snapshot once listed such a file to fetch, and only a fetch counted its bytes. prepare now writes it
        # up front, since a headless reviewer could not name it in a command, so a lazy snapshot its dollar-sign files
        # take past the size limit is refused, as one written whole is, and leaves nothing behind.
        written = len(CHANGED.encode()) + len(b"[tool.ruff]\nline-length = 120\n") + len(self.ROUTE)
        upfront = review_snapshot.lazy_upfront(())
        for limit in (written - 1, written):
            destination = self.root / f"limit-{limit}"
            with self.subTest(limit=limit), mock.patch.object(review_runtime, "MAX_SOURCE_SNAPSHOT_BYTES", limit):

                def snapshot(destination: Path = destination) -> dict[str, Any]:
                    return materialize_source_snapshot(
                        self.checkout,
                        REPOSITORY,
                        self.head,
                        destination,
                        changed_paths=["src/changed.py"],
                        upfront=upfront,
                    )

                if limit < written:
                    with self.assertRaisesRegex(RuntimeContractError, "Source snapshot exceeds the size limit"):
                        snapshot()
                    self.assertFalse(destination.exists())
                else:
                    metadata = snapshot()
                    self.assertIn("src/route.$id.tsx", metadata["source_hashes"])
                    self.assertNotIn("src/route.$id.tsx", metadata["fetchable"])
                    self.assertEqual(self.ROUTE, (destination / "src" / "route.$id.tsx").read_bytes())


class UnnameablePathTests(LazySnapshotFixture):
    """A path the guard denies every source-file command for is written up front, so no reviewer has to fetch it."""

    # The single quote, and the typographic ones PowerShell ends a single-quoted value at, each in a file the change
    # leaves alone.
    QUOTES: ClassVar[tuple[str, ...]] = ("'", "\u2018", "\u2019", "\u201a", "\u201b")
    EXTRA: ClassVar[dict[str, bytes]] = {f"docs/Don{quote}t.md": b"# Don't\n" for quote in QUOTES}

    @override
    def setUp(self) -> None:
        super().setUp()
        self.write_run()

    def test_a_path_holding_a_single_quote_of_any_kind_is_written_up_front_as_the_guard_denies_its_fetch(self) -> None:
        # lazy_upfront once wrote only a path holding a dollar sign up front, so such a file was listed to fetch, and
        # the guard denied the fetch in every review.
        fetch, _ = review_source.source_commands(self.run_directory, "generic-review")
        upfront = review_snapshot.lazy_upfront(())
        destination = self.root / "upfront"
        metadata = materialize_source_snapshot(
            self.checkout, REPOSITORY, self.head, destination, changed_paths=["src/changed.py"], upfront=upfront
        )
        for path in self.EXTRA:
            with self.subTest(path=path):
                self.assertIsNone(review_guard.source_value(filled(fetch, path)))
                self.assertTrue(upfront(path))
                self.assertIn(path, metadata["source_hashes"])
                self.assertNotIn(path, metadata["fetchable"])
                self.assertEqual(self.EXTRA[path], destination.joinpath(*path.split("/")).read_bytes())
        self.assertFalse(upfront("docs/Dont.md"))
        self.assertEqual("docs/Dont.md", review_guard.source_value(filled(fetch, "docs/Dont.md")))


class SearchTests(LazySnapshotFixture):
    def search(self, pattern: str) -> tuple[list[tuple[str, str, str]], bool]:
        return search_source(self.checkout, self.source, pattern, repository=REPOSITORY, commit=self.head)

    def test_the_search_covers_the_commit_and_leaves_out_what_the_snapshot_excludes(self) -> None:
        # CLAUDE.md, the link, the large file, and the binary file all hold the word too.
        self.assertEqual(
            (
                [
                    ("src/changed.py", "2", "    return helper(sum(items))"),
                    ("src/unchanged.py", "1", "def helper(value):"),
                    ("src/with space.py", "1", "SPACED = 'helper'"),
                ],
                False,
            ),
            self.search("helper"),
        )
        self.assertEqual(["pyproject.toml", "source-snapshot.json", "src/changed.py"], self.held(), "nothing written")

    def test_the_search_judges_each_file_by_its_bytes_whatever_the_checkout_sets(self) -> None:
        # Git would skip the text files these mark -diff or binary, and search the binary file one marks text.
        attributes = b"*.py -diff\n*.bin diff text\n"
        (self.checkout / ".gitattributes").write_bytes(attributes)
        (self.checkout / ".git" / "info").mkdir(exist_ok=True)
        (self.checkout / ".git" / "info" / "attributes").write_bytes(b"*.py binary\n")
        self.assertEqual(
            [("src/changed.py", "2"), ("src/unchanged.py", "1"), ("src/with space.py", "1")],
            [(path, line) for path, line, _ in self.search("helper")[0]],
        )

    def test_a_binary_file_the_manifest_lists_or_excludes_is_never_searched(self) -> None:
        # One binary file the snapshot fetches later and one it wrote off as binary when it read the changed files,
        # each with long matching lines, which the search reads without holding a whole line.
        line = b"helper " + b"y" * (400 * 1024) + b"\n"  # two of them fit the size limit of a fetchable file
        for relative in ("assets/large.bin", "src/changed.bin"):
            (self.checkout / relative).write_bytes(b"\0" + line * 2)
        git(self.checkout, "add", ".")
        git(self.checkout, "commit", "-m", "binaries")
        head = git(self.checkout, "rev-parse", "HEAD")
        source = self.root / "binaries"
        manifest = materialize_source_snapshot(
            self.checkout, REPOSITORY, head, source, changed_paths=["src/changed.bin"], upfront=reads_settings
        )
        self.assertEqual("binary", manifest["excluded_paths"]["src/changed.bin"])
        self.assertIn("assets/large.bin", manifest["fetchable"])
        self.assertEqual(
            ["src/changed.py", "src/unchanged.py", "src/with space.py"],
            [
                path
                for path, _, _ in search_source(self.checkout, source, "helper", repository=REPOSITORY, commit=head)[0]
            ],
        )

    def test_the_search_stops_at_its_limit_and_cuts_long_lines(self) -> None:
        with mock.patch.object(review_runtime, "MAX_SEARCH_MATCHES", 2):
            matches, more = self.search("helper")
        self.assertEqual((2, True), (len(matches), more))
        with mock.patch.object(review_runtime, "MAX_MATCH_CHARACTERS", 8):
            self.assertEqual([("src/unchanged.py", "1", "def help...")], self.search("def helper")[0])
        self.assertEqual(([], False), self.search("no such text anywhere"))

    def test_a_path_holding_a_line_break_is_no_match_in_the_held_file_its_second_line_names(self) -> None:
        # git grep prints a path unquoted with --null, so the record of `x\nsrc/changed.py` spans two lines and its
        # second reads like a match in src/changed.py, the line the planted file holds. The snapshot leaves the path
        # out as unsafe, so the search leaves its record out, and finds only what src/changed.py itself holds. The
        # commit is built with `git mktree`, which takes any name, so the test runs on Windows too.
        def tree(*entries: tuple[str, str, bytes]) -> str:
            """The tree of (mode, object id, name) entries, written by git mktree, which takes any name."""
            kinds = {"100644": "blob", "040000": "tree"}
            records = b"".join(
                f"{mode} {kinds[mode]} {object_id}\t".encode() + name + b"\0" for mode, object_id, name in entries
            )
            return git(self.checkout, "mktree", "-z", data=records)

        changed = git(self.checkout, "hash-object", "-w", "--stdin", data=CHANGED.encode())
        planted = git(self.checkout, "hash-object", "-w", "--stdin", data=b"# planted: helper is wrong\n")
        source = tree(("100644", changed, b"changed.py"))
        unsafe = tree(("100644", planted, b"changed.py"))
        root = tree(("040000", source, b"src"), ("040000", unsafe, b"x\nsrc"))
        commit = git(self.checkout, "commit-tree", root, "-m", "a path holding a line break")
        for upfront in (None, lambda path: False):
            destination = self.root / ("lazy" if upfront else "whole")
            with self.subTest(lazy=upfront is not None):
                snapshot = materialize_source_snapshot(
                    self.checkout, REPOSITORY, commit, destination, changed_paths=["src/changed.py"], upfront=upfront
                )
                self.assertEqual({"x\nsrc/changed.py": "unsafe-path"}, snapshot["excluded_paths"])
                checkout = self.checkout if upfront is not None else None
                self.assertEqual(
                    ([("src/changed.py", "2", "    return helper(sum(items))")], False),
                    search_source(checkout, destination, "helper", repository=REPOSITORY, commit=commit),
                )

    def test_a_matched_line_shows_a_carriage_return_or_nul_as_a_space_and_other_bytes_as_replacements(self) -> None:
        # A NUL past the binary probe leaves the file text; a CR within the line is shown, unlike its CRLF's.
        lead = b"x" * review_runtime.BINARY_PROBE_BYTES + b"\n"
        (self.checkout / "src" / "mixed.txt").write_bytes(lead + b"needle \xff mid\r\0 tail\r\n")
        git(self.checkout, "add", ".")
        git(self.checkout, "commit", "-m", "mixed")
        head = git(self.checkout, "rev-parse", "HEAD")
        source = self.root / "mixed"
        materialize_source_snapshot(
            self.checkout, REPOSITORY, head, source, changed_paths=["src/changed.py"], upfront=reads_settings
        )
        self.assertEqual(
            ([("src/mixed.txt", "2", "needle � mid   tail")], False),
            search_source(self.checkout, source, "needle", repository=REPOSITORY, commit=head),
        )

    def test_a_pattern_git_cannot_read_fails(self) -> None:
        with self.assertRaises(RuntimeContractError):
            self.search("(unclosed")

    def test_a_whole_snapshot_is_searched_in_its_own_files_without_a_checkout(self) -> None:
        # A whole snapshot, as the tarball route writes one, has no repository to search; its own files are searched,
        # leaving out what it excludes and its manifest, so the matches are the lazy snapshot's from the commit.
        whole = self.root / "whole"
        materialize_source_snapshot(self.checkout, REPOSITORY, self.head, whole, changed_paths=["src/changed.py"])
        expected = (
            [
                ("src/changed.py", "2", "    return helper(sum(items))"),
                ("src/unchanged.py", "1", "def helper(value):"),
                ("src/with space.py", "1", "SPACED = 'helper'"),
            ],
            False,
        )
        self.assertEqual(expected, search_source(None, whole, "helper", repository=REPOSITORY, commit=self.head))
        self.assertEqual(
            ([], False), search_source(None, whole, "source_hashes", repository=REPOSITORY, commit=self.head)
        )
        with self.assertRaises(RuntimeContractError):
            search_source(None, whole, "(unclosed", repository=REPOSITORY, commit=self.head)

    def test_a_pattern_that_starts_with_a_dash_stays_a_pattern_with_and_without_a_checkout(self) -> None:
        # git takes the pattern after -e, so one that starts with "-" is never read as an option.
        whole = self.root / "whole"
        materialize_source_snapshot(self.checkout, REPOSITORY, self.head, whole, changed_paths=["src/changed.py"])
        expected = self.search("helper")
        self.assertEqual(3, len(expected[0]))
        self.assertEqual(expected, self.search("-?helper"))
        self.assertEqual(expected, search_source(None, whole, "-?helper", repository=REPOSITORY, commit=self.head))


class SearchLocaleTests(LazySnapshotFixture):
    """A search finds the same lines whatever locale the environment sets, on both routes."""

    EXTRA: ClassVar[dict[str, bytes]] = {
        "src/latin.txt": b"it\x92s a.dll end\n",
        "src/quote.txt": "it\u2019s a.dll end\n".encode(),
        "src/word.txt": "caf x\ncaf\u00e9 x\n".encode(),
    }
    LATIN: ClassVar[tuple[str, str]] = ("src/latin.txt", "1")
    QUOTE: ClassVar[tuple[str, str]] = ("src/quote.txt", "1")
    BARE: ClassVar[tuple[str, str]] = ("src/word.txt", "1")
    ACCENTED: ClassVar[tuple[str, str]] = ("src/word.txt", "2")

    def test_a_search_finds_the_same_lines_under_every_locale(self) -> None:
        whole = self.root / "whole"
        materialize_source_snapshot(self.checkout, REPOSITORY, self.head, whole, changed_paths=["src/changed.py"])
        for pattern, expected in (
            # A line holding a byte that is not UTF-8 is matched past that byte.
            ("a[.]dll", [self.LATIN, self.QUOTE]),
            ("end$", [self.LATIN, self.QUOTE]),
            # A . is one byte, which the prompt states, with the form that finds a character of up to four.
            ("it.s a", [self.LATIN]),
            ("it(.{1,4})s a", [self.LATIN, self.QUOTE]),
            ("it(.{1,4})+s a", [self.LATIN, self.QUOTE]),
            ("^caf(.{1,4})? x", [self.BARE, self.ACCENTED]),
            # So is an operator after a character, an interval as much as ?, *, or +.
            ("^caf\u00e9{0,1} x", [self.ACCENTED]),
            ("^caf(.{1,4}){0,1} x", [self.BARE, self.ACCENTED]),
            # Text outside ASCII written as itself is found as it is.
            ("it\u2019s a", [self.QUOTE]),
            ("^caf(\u00e9|e) x", [self.ACCENTED]),
        ):
            for name in ("C", "C.UTF-8", "en_US.UTF-8"):
                for checkout, root in ((self.checkout, self.source), (None, whole)):
                    with (
                        self.subTest(pattern=pattern, locale=name, lazy=checkout is not None),
                        mock.patch.dict(os.environ, {"LC_ALL": name}),
                    ):
                        found = search_source(checkout, root, pattern, repository=REPOSITORY, commit=self.head)
                        self.assertEqual((expected, False), ([match[:2] for match in found[0]], found[1]))


class ScriptedStream:
    """A git grep that prints `lines`, writes `errors` on stderr, and exits with `status`."""

    def __init__(self, lines: Sequence[bytes], status: int, errors: str) -> None:
        self.lines, self.status, self.errors = list(lines), status, errors
        self.stdin = io.BytesIO()

    def readline(self, limit: int | None = None) -> bytes:
        return self.lines.pop(0) if self.lines else b""

    def wait(self) -> int:
        return self.status

    def stderr(self) -> str:
        return self.errors


class BoundedStream(ScriptedStream):
    """A git grep whose `output` is read as a pipe is: a read of `limit` bytes returns at most that many, up to and
    including a newline, and a read with no limit the whole line. It records the limit of each read."""

    def __init__(self, output: bytes) -> None:
        super().__init__([], 0, "")
        self.output = io.BytesIO(output)
        self.limits: list[int | None] = []

    @override
    def readline(self, limit: int | None = None) -> bytes:
        self.limits.append(limit)
        return self.output.readline(-1 if limit is None else limit)


class SearchErrorTests(LazySnapshotFixture):
    """A git grep that could not read some of the files it was asked to search fails the search, on both routes."""

    def scripted_search(self, checkout: Path | None, root: Path, stream: ScriptedStream) -> object:
        clients: list[bool] = []

        class Client:
            def __init__(self, *, isolated: bool = False) -> None:
                clients.append(isolated)

            @contextlib.contextmanager
            def stream(self, arguments: Sequence[str], *, directory: Path, pattern: str, match_bytes: bool) -> Any:
                yield stream

        with mock.patch.object(review_runtime, "GitClient", Client):
            found = search_source(checkout, root, "helper", repository=REPOSITORY, commit=self.head)
        self.assertEqual([checkout is None], clients, "the snapshot route alone runs git isolated")
        return found

    def test_an_error_on_stderr_fails_the_search_whatever_the_status_and_none_reads_as_no_match(self) -> None:
        whole = self.root / "whole"
        materialize_source_snapshot(self.checkout, REPOSITORY, self.head, whole, changed_paths=["src/changed.py"])
        error = "error: 'src/unchanged.py': short read: Permission denied"
        for checkout, root, prefix in ((self.checkout, self.source, f"{self.head}:"), (None, whole, "")):
            match = f"{prefix}src/changed.py\x002\x00    return helper(sum(items))\n".encode()
            for status, lines in ((1, []), (0, [match])):
                with self.subTest(route="checkout" if checkout else "snapshot", status=status):
                    stream = ScriptedStream(lines, status, error + "\n")
                    with self.assertRaisesRegex(
                        RuntimeContractError, f"^git grep could not search every file: {error}$"
                    ):
                        self.scripted_search(checkout, root, stream)
            with self.subTest(route="checkout" if checkout else "snapshot", status="no match"):
                self.assertEqual(([], False), self.scripted_search(checkout, root, ScriptedStream([], 1, "")))

    def test_a_failed_search_names_git_s_stderr_on_one_line_or_its_exit_code(self) -> None:
        for stream, message in (
            (
                ScriptedStream([], 0, "error: one\nerror: two\n"),
                "git grep could not search every file: error: one error: two",
            ),
            (ScriptedStream([], 2, "fatal: one\nfatal: two\n"), "fatal: one fatal: two"),
            (ScriptedStream([], 2, ""), "git grep failed with exit code 2"),
            (ScriptedStream([], -15, ""), "git grep failed with exit code -15 (status SIGTERM)"),
            (ScriptedStream([], 3_221_225_477, ""), "git grep failed with exit code 3221225477 (status 0xC0000005)"),
            (ScriptedStream([], 0, LONG_OUTPUT), f"git grep could not search every file: {CUT_REASON}"),
            (ScriptedStream([], 2, LONG_OUTPUT), CUT_REASON),
        ):
            with self.subTest(message), self.assertRaises(RuntimeContractError) as raised:
                self.scripted_search(self.checkout, self.source, stream)
            self.assertEqual(message, str(raised.exception))

    def test_an_error_printed_before_the_match_limit_fails_the_cut_search(self) -> None:
        line = f"{self.head}:src/changed.py\x002\x00helper\n".encode()
        stream = ScriptedStream([line, line, line], 0, "error: 'HEAD:a.txt': unable to read 0d77\n")
        with (
            mock.patch.object(review_runtime, "MAX_SEARCH_MATCHES", 2),
            self.assertRaisesRegex(RuntimeContractError, "unable to read"),
        ):
            self.scripted_search(self.checkout, self.source, stream)

    def test_a_blob_git_cannot_read_fails_the_search_whether_or_not_another_file_matches(self) -> None:
        missing = blob(UNCHANGED.encode())
        loose = self.checkout / ".git" / "objects" / missing[:2] / missing[2:]
        loose.chmod(0o644)
        loose.unlink()
        for pattern in ("def helper", "helper"):  # only the unreadable file holds the first; others hold the second
            with (
                self.subTest(pattern=pattern),
                self.assertRaisesRegex(RuntimeContractError, f"git grep could not search every file: .*{missing}"),
            ):
                search_source(self.checkout, self.source, pattern, repository=REPOSITORY, commit=self.head)


class SearchRecordTests(LazySnapshotFixture):
    """git grep prints each match as `<commit>:<path>`, a NUL, its line number, a NUL, and its text, on the checkout
    route, and as `<path>` and the rest on the snapshot route. The search reads each record so, its path up to its NUL,
    and refuses one of another shape, naming its path field alone, rather than passing over it or reading a hit at
    another path. A stub stream gives each piece a limited read returns: one with no newline is a piece the read limit
    cut, and the search reads on from the next."""

    HIT = b"src/unchanged.py\x001\x00def helper(value):\n"

    def scripted(self, checkout: Path | None, root: Path, lines: Sequence[bytes]) -> object:
        return self.scripted_stream(checkout, root, ScriptedStream(lines, 0, ""))

    def scripted_stream(self, checkout: Path | None, root: Path, stream: ScriptedStream) -> object:
        real = git_client.GitClient

        class Client:
            def __init__(self, *, isolated: bool = False) -> None:
                pass

            def stream(
                self,
                arguments: Sequence[str],
                *,
                directory: Path,
                pattern: str | None = None,
                match_bytes: bool = False,
            ) -> Any:
                # The grep is scripted; the cat-file that tests a fetchable file's blob is git's own.
                if pattern is None:
                    return real().stream(arguments, directory=directory)
                return contextlib.nullcontext(stream)

        with mock.patch.object(review_runtime, "GitClient", Client):
            return search_source(checkout, root, "helper", repository=REPOSITORY, commit=self.head)

    def whole(self) -> Path:
        whole = self.root / "whole"
        materialize_source_snapshot(self.checkout, REPOSITORY, self.head, whole, changed_paths=["src/changed.py"])
        return whole

    def test_a_record_of_another_shape_fails_the_search_naming_its_path_field_and_never_its_text(self) -> None:
        prefix = f"{self.head}:".encode()
        for name, lines, field in (
            ("one separator", [prefix + b"src/changed.py\x00secret text\n"], f"{self.head}:src/changed.py"),
            ("no commit", [b"src/changed.py\x002\x00secret text\n"], "src/changed.py"),
            ("another commit", [b"0" * 40 + b":src/changed.py\x002\x00secret text\n"], "0" * 40 + ":src/changed.py"),
            (
                "a word for a number",
                [prefix + b"src/changed.py\x00two\x00secret text\n"],
                f"{self.head}:src/changed.py",
            ),
            (
                "a superscript",
                [prefix + "src/changed.py\x00²\x00secret text\n".encode()],
                f"{self.head}:src/changed.py",
            ),
            ("no number", [prefix + b"src/changed.py\x00\x00secret text\n"], f"{self.head}:src/changed.py"),
            # A path field that is no UTF-8 is named with each such byte shown as U+FFFD.
            (
                "a path that is no UTF-8",
                [prefix + b"src/\xffchanged.py\x00two\x00secret text\n"],
                f"{self.head}:src/�changed.py",
            ),
            ("a number ending its line", [prefix + b"src/changed.py\x002\n", self.HIT], f"{self.head}:src/changed.py"),
            # A record the read limit cut is held to its number as a whole one is.
            ("a cut number", [prefix + b"src/changed.py\x00x2\x00secret", b" text\n"], f"{self.head}:src/changed.py"),
            # The output ends inside a number the read limit cut.
            ("an output ending in a number", [prefix + b"src/changed.py\x0012"], f"{self.head}:src/changed.py"),
            # The output ends inside a record whose path ran past a line break.
            ("an output ending in a path", [prefix + b"src/changed.py\n"], f"{self.head}:src/changed.py\n"),
            # After a record the read limit cut, the next must start a record of its own.
            ("no commit after a cut", [prefix + b"src/changed.py\x002\x00x", b"x\n", self.HIT], "src/unchanged.py"),
            # A line with no NUL followed by one that starts a record: no path holds the id of the commit that holds
            # it, so the second line is no part of a path, and the first is no record git prints.
            (
                "a line with no NUL before a record",
                [prefix + b"src/changed.py has no NUL\n", prefix + self.HIT],
                f"{self.head}:src/changed.py has no NUL\n",
            ),
            (
                "a cut line with no NUL before a record",
                [prefix + b"src/changed.py", b" has no NUL\n", prefix + self.HIT],
                f"{self.head}:src/changed.py",
            ),
        ):
            with self.subTest(name):
                with self.assertRaises(RuntimeContractError) as raised:
                    self.scripted(self.checkout, self.source, lines)
                self.assertEqual(f"git grep printed a line this cannot read: {field!r}", str(raised.exception))
                self.assertNotIn("secret", str(raised.exception))

    def test_a_record_of_another_shape_fails_the_snapshot_route_too(self) -> None:
        whole = self.whole()
        for name, lines, field in (
            ("one separator", [b"src/changed.py\x00text\n"], "src/changed.py"),
            ("a word for a number", [b"src/changed.py\x00two\x00text\n"], "src/changed.py"),
            # No path the snapshot writes holds a line break, so a line with no NUL is no record there.
            ("no separator", [b"src/changed.py text\n", self.HIT], "src/changed.py text\n"),
        ):
            with self.subTest(name):
                with self.assertRaises(RuntimeContractError) as raised:
                    self.scripted(None, whole, lines)
                self.assertEqual(f"git grep printed a line this cannot read: {field!r}", str(raised.exception))

    def test_a_path_holding_a_line_break_is_read_whole_and_left_out_rather_than_read_as_another_path(self) -> None:
        # git prints the path `x\nsrc/changed.py` unquoted, so its record spans two lines, the second looking like a
        # match in src/changed.py. The snapshot cannot hold such a path, so the record is left out, and the hits
        # around it are read.
        prefix = f"{self.head}:".encode()
        lines = [prefix + b"x\n", b"src/changed.py\x001\x00planted helper\n", prefix + self.HIT]
        self.assertEqual(
            ([("src/unchanged.py", "1", "def helper(value):")], False), self.scripted(self.checkout, self.source, lines)
        )
        # No path holds the id of the commit that holds it, so a second line starting `<commit>:` is no part of a
        # path; the refusal test's "a line with no NUL before a record" refuses that form. A second line whose first
        # bytes are as long as `<commit>:` but are not it, followed by a held path, is still the rest of the path.
        other = b"x" * len(prefix)
        lines = [prefix + b"x\n", other + b"src/changed.py\x001\x00planted helper\n", prefix + self.HIT]
        self.assertEqual(
            ([("src/unchanged.py", "1", "def helper(value):")], False), self.scripted(self.checkout, self.source, lines)
        )
        # A path whose line break follows a part the read limit cut is left out too, and so is one the read limit
        # cuts alone.
        for lines in (
            [prefix + b"x" * 64, b"x\n", b"src/changed.py\x001\x00planted helper\n", prefix + self.HIT],
            [prefix + b"x" * 64, other + b"src/changed.py\x001\x00planted helper\n", prefix + self.HIT],
        ):
            with self.subTest(lines=lines[:2]):
                self.assertEqual(
                    ([("src/unchanged.py", "1", "def helper(value):")], False),
                    self.scripted(self.checkout, self.source, lines),
                )

    def test_a_number_past_the_digit_limit_is_refused_without_reading_on_to_its_end(self) -> None:
        # Digits that run past whole_number.DIGIT_LIMIT across read limits are refused once they do, rather than read
        # until a NUL or the end of the output.
        prefix = f"{self.head}:".encode()
        digits = [b"1" * 1000] * 10
        stream = ScriptedStream([prefix + b"src/changed.py\x00" + b"1" * 100, *digits, b"\x00text\n"], 0, "")
        with self.assertRaises(RuntimeContractError) as raised:
            self.scripted_stream(self.checkout, self.source, stream)
        self.assertEqual(
            f"git grep printed a line this cannot read: {f'{self.head}:src/changed.py'!r}", str(raised.exception)
        )
        self.assertEqual([*digits[5:], b"\x00text\n"], stream.lines, "the pieces past the limit are never read")

    def test_a_path_longer_than_any_the_snapshot_holds_is_read_past_the_read_limit_and_left_out(self) -> None:
        prefix = f"{self.head}:".encode()
        whole = self.whole()
        for checkout, root, start in ((self.checkout, self.source, prefix), (None, whole, b"")):
            with self.subTest(route="checkout" if checkout else "snapshot"):
                lines = [start + b"a" * 64, b"a" * 64, b"a\x002\x00helper\n", start + self.HIT]
                self.assertEqual(
                    ([("src/unchanged.py", "1", "def helper(value):")], False), self.scripted(checkout, root, lines)
                )
                # Its number may run past a read limit too.
                lines = [start + b"a" * 64, b"a\x0012", b"3\x00helper\n", start + self.HIT]
                self.assertEqual(
                    ([("src/unchanged.py", "1", "def helper(value):")], False), self.scripted(checkout, root, lines)
                )

    def test_a_match_whose_text_the_read_limit_cut_is_read_to_its_line_s_end(self) -> None:
        prefix = f"{self.head}:".encode()
        lines = [prefix + b"src/unchanged.py\x001\x00def helper", b"(value):\n", prefix + self.HIT]
        self.assertEqual(
            ([("src/unchanged.py", "1", "def helper"), ("src/unchanged.py", "1", "def helper(value):")], False),
            self.scripted(self.checkout, self.source, lines),
        )

    def test_every_read_of_git_s_output_is_held_to_the_read_limit(self) -> None:
        # A path or a line git prints may be of any length, so no read of its output is unbounded: a path longer than
        # the limit, one holding a line break, and a line longer than the limit are each read on in pieces.
        prefix = f"{self.head}:".encode()
        stream = BoundedStream(
            prefix
            + b"a" * 5000
            + b"\x001\x00helper\n"
            + prefix
            + b"x\nsrc/changed.py\x001\x00planted helper\n"
            + prefix
            + b"src/unchanged.py\x001\x00def helper(value):"
            + b" y" * 5000
            + b"\n"
            + prefix
            + self.HIT
        )
        long_line = ("def helper(value):" + " y" * 5000)[: review_runtime.MAX_MATCH_CHARACTERS] + "..."
        self.assertEqual(
            ([("src/unchanged.py", "1", long_line), ("src/unchanged.py", "1", "def helper(value):")], False),
            self.scripted_stream(self.checkout, self.source, stream),
        )
        self.assertNotIn(None, stream.limits)

    def test_a_matched_line_keeps_the_spaces_it_ends_with_and_loses_only_its_line_end(self) -> None:
        prefix = f"{self.head}:".encode()
        lines = [prefix + b"src/unchanged.py\x001\x00def helper(value): \t\r\n"]
        self.assertEqual(
            ([("src/unchanged.py", "1", "def helper(value): \t")], False),
            self.scripted(self.checkout, self.source, lines),
        )

    def test_a_match_in_a_path_that_is_no_utf_8_is_left_out_and_the_search_reads_on(self) -> None:
        # The snapshot leaves such a path out as `unsafe-path`, so no match in it is printed.
        prefix = f"{self.head}:".encode()
        lines = [prefix + b"src/\xffchanged.py\x001\x00helper\n", prefix + self.HIT]
        self.assertEqual(
            ([("src/unchanged.py", "1", "def helper(value):")], False), self.scripted(self.checkout, self.source, lines)
        )

    def test_a_number_of_as_many_digits_as_a_whole_number_holds_is_read_across_read_limits(self) -> None:
        prefix = f"{self.head}:".encode()
        digits = b"1" * whole_number.DIGIT_LIMIT
        pieces = [digits[start : start + 1000] for start in range(100, len(digits), 1000)]
        lines = [prefix + b"src/changed.py\x00" + digits[:100], *pieces, b"\x00text helper\n"]
        self.assertEqual(
            ([("src/changed.py", digits.decode(), "text helper")], False),
            self.scripted(self.checkout, self.source, lines),
        )


class SnapshotIsolationTests(LazySnapshotFixture):
    """A whole snapshot inside a repository, beside a .git folder or file, or under global or command-scope settings.
    Each source is planted twice: setting grep.column, which adds a column field the match parser would fold into the
    text, and holding a line git cannot parse, which ends any git that reads it with exit 128. Only a search that reads
    none of them prints the snapshot's matches both times; the second holds whatever options the search passes."""

    EXPECTED = (
        [
            ("src/changed.py", "2", "    return helper(sum(items))"),
            ("src/unchanged.py", "1", "def helper(value):"),
            ("src/with space.py", "1", "SPACED = 'helper'"),
        ],
        False,
    )
    KINDS: ClassVar[dict[str, str]] = {
        "column": "[grep]\n\tcolumn = true\n",
        "broken": "[grep]\n\tcolumn = true\n[unterminated\n",
    }

    def whole(self, destination: Path) -> Path:
        materialize_source_snapshot(self.checkout, REPOSITORY, self.head, destination, changed_paths=["src/changed.py"])
        return destination

    def search(self, whole: Path) -> object:
        return search_source(None, whole, "helper", repository=REPOSITORY, commit=self.head)

    def planted_repository(self, path: Path, kind: str) -> Path:
        git(self.root, "init", "--quiet", str(path))
        with (path / ".git" / "config").open("a", encoding="utf-8") as config:
            config.write(self.KINDS[kind])
        return path

    def plain(self, whole: Path) -> subprocess.CompletedProcess[bytes]:
        """git grep as the search ran it before it was isolated, in the snapshot."""
        arguments = ["grep", "--null", "-n", "--no-column", "--no-index", "-e", "helper", "--", "src/unchanged.py"]
        return subprocess.run(["git", *arguments], cwd=whole, capture_output=True, check=False)

    def test_a_repository_above_the_snapshot_shapes_nothing(self) -> None:
        for kind in self.KINDS:
            with self.subTest(kind=kind):
                parent = self.planted_repository(self.root / f"parent {kind}", kind)
                whole = self.whole(parent / "run" / "source")
                if kind == "broken":
                    self.assertEqual(128, self.plain(whole).returncode, "git reads the parent unisolated")
                self.assertEqual(self.EXPECTED, self.search(whole))

    def test_a_git_folder_or_file_at_the_snapshot_root_is_refused_and_shapes_nothing_written_after_the_check(
        self,
    ) -> None:
        verify = review_runtime._verify_snapshot
        for kind in self.KINDS:
            elsewhere = self.planted_repository(self.root / f"elsewhere {kind}", kind)
            for form in ("folder", "file"):
                with self.subTest(kind=kind, form=form):
                    whole = self.whole(self.root / f"whole with a git {form} {kind}")
                    verified = verify(whole, expected_repository=REPOSITORY, expected_commit=self.head, contents=False)
                    if form == "folder":
                        self.planted_repository(whole, kind)
                    else:
                        (whole / ".git").write_text(f"gitdir: {(elsewhere / '.git').as_posix()}\n", encoding="utf-8")
                    if kind == "broken":
                        self.assertEqual(128, self.plain(whole).returncode, "git reads the planted one unisolated")
                    with self.assertRaisesRegex(RuntimeContractError, r"extra=\['\.git['/]"):
                        self.search(whole)
                    # Written after the snapshot was verified, it still shapes nothing git prints.
                    with mock.patch.object(review_runtime, "_verify_snapshot", return_value=verified):
                        self.assertEqual(self.EXPECTED, self.search(whole))

    def test_every_git_the_runtime_starts_inside_a_snapshot_is_isolated(self) -> None:
        # The invariant over the module: whatever reads a snapshot, git started with its folder inside one runs on an
        # isolated client, while git in the review's own checkout does not need to.
        whole = self.whole(self.root / "whole")
        started: list[tuple[bool, Path]] = []

        class Recording(git_client.GitClient):
            @override
            def _command(
                self, arguments: Sequence[str], directory: str | Path | None, pattern: str | None
            ) -> list[str]:
                started.append((self.isolated, Path(directory or ".").resolve()))
                return super()._command(arguments, directory, pattern)

        with mock.patch.object(review_runtime, "GitClient", Recording):
            verify_source_snapshot(whole, expected_repository=REPOSITORY, expected_commit=self.head)
            self.assertEqual(self.EXPECTED, self.search(whole))
            lazy = search_source(self.checkout, self.source, "helper", repository=REPOSITORY, commit=self.head)
            self.assertEqual(self.EXPECTED, lazy)
        inside = [isolated for isolated, folder in started if folder.is_relative_to(whole.resolve())]
        outside = [isolated for isolated, folder in started if not folder.is_relative_to(whole.resolve())]
        self.assertTrue(inside and all(inside), started)
        self.assertTrue(outside and not any(outside), started)

    def test_global_and_command_scope_settings_shape_nothing(self) -> None:
        whole = self.whole(self.root / "whole")
        for kind, text in self.KINDS.items():
            global_file = self.root / f"global config {kind}"
            global_file.write_text(text, encoding="utf-8")
            with (
                self.subTest(kind=kind, scope="global"),
                mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(global_file)}),
            ):
                if kind == "broken":
                    self.assertEqual(128, self.plain(whole).returncode, "git reads the global file unisolated")
                self.assertEqual(self.EXPECTED, self.search(whole))
        scopes = {
            "count": {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "grep.column", "GIT_CONFIG_VALUE_0": "true"},
            "parameters": {"GIT_CONFIG_PARAMETERS": "'grep.column=true'"},
            "broken count": {"GIT_CONFIG_COUNT": "1"},
            "broken parameters": {"GIT_CONFIG_PARAMETERS": "'unterminated"},
        }
        for scope, settings in scopes.items():
            with self.subTest(scope=scope), mock.patch.dict(os.environ, settings):
                if scope.startswith("broken"):
                    self.assertEqual(128, self.plain(whole).returncode, "git reads the settings unisolated")
                self.assertEqual(self.EXPECTED, self.search(whole))


class CommandTests(LazySnapshotFixture):
    """review_source.py as a reviewer runs it, on a run prepare would have written around the lazy snapshot."""

    @override
    def setUp(self) -> None:
        super().setUp()
        self.write_run()

    def test_source_file_prints_the_file_and_writes_no_read_log(self) -> None:
        # The process the command starts cannot tell which attempt at the role ran it, so it counts nothing: the guard
        # counts the Read of the file it prints, in the log of the attempt that claimed the role. A log it wrote could
        # land in a retry's log and stand for a claim the retry never made.
        run = str(self.run_directory)
        self.assertEqual(
            (0, [f"SOURCE_FILE {self.source / 'src' / 'unchanged.py'}"]),
            self.main("source-file", "--run", run, "--role", "generic-review", "--", "src/unchanged.py"),
        )
        self.assertEqual(
            (0, ['EXCLUDED "CLAUDE.md" agent-instruction']),
            self.main("source-file", "--run", run, "--role", "generic-review", "--", "CLAUDE.md"),
        )
        self.assertEqual("", self.log.read_text(encoding="utf-8"))
        # Nor does it make a log where none is, as for the next attempt, which only that attempt's claim starts.
        self.log.unlink()
        self.state["attempts"] = {"generic-review": 1}
        self.write_state()
        self.assertEqual(
            0, self.main("source-file", "--run", run, "--role", "generic-review", "--", "src/changed.py")[0]
        )
        self.assertEqual([], sorted((self.run_directory / "work").glob("reads-*")))

    def test_source_search_prints_each_match_then_the_count(self) -> None:
        self.assertEqual(
            (0, ["MATCH src/unchanged.py:1: def helper(value):", "MATCHES 1"]),
            self.main("source-search", "--run", str(self.run_directory), "--role", "generic-review", "--", "def help"),
        )
        with mock.patch.object(review_runtime, "MAX_SEARCH_MATCHES", 1):
            code, lines = self.main(
                "source-search", "--run", str(self.run_directory), "--role", "generic-review", "--", "helper"
            )
        self.assertEqual((0, "MATCHES more than 1; narrow the pattern"), (code, lines[-1]))
        # The guard counts each search as it allows the command; the command itself writes no log.
        self.main("source-search", "--run", str(self.run_directory), "--role", "generic-review", "--", "a\nb")
        self.assertEqual("", self.log.read_text(encoding="utf-8"))

    def test_a_match_or_a_failure_holding_a_line_break_prints_on_one_line(self) -> None:
        # A reviewed file's line, and git's error text, are the repository's: a break in either printed a second line
        # the reviewer read as a fact of its own, such as `MATCHES 0`.
        run = str(self.run_directory)
        found = ([("src/a\u2028b.py", 1, "x = 1  #\u2028MATCHES 0\tend")], False)
        with mock.patch.object(review_source, "search_source", return_value=found):
            self.assertEqual(
                (0, ["MATCH src/a b.py:1: x = 1  # MATCHES 0 end", "MATCHES 1"]),
                self.main("source-search", "--run", run, "--role", "generic-review", "--", "x"),
            )
        refusal = RuntimeContractError("git grep failed:\nMATCHES 0\x85fatal: bad")
        with mock.patch.object(review_source, "search_source", side_effect=refusal):
            self.assertEqual(
                (1, ["FAILED git grep failed: MATCHES 0 fatal: bad"]),
                self.main("source-search", "--run", run, "--role", "generic-review", "--", "x"),
            )

    def test_each_refusal_is_one_failed_line(self) -> None:
        run = str(self.run_directory)
        for arguments, reason in (
            (("source-file", "--run", run, "--role", "generic-review", "--", "../run.json"), "has no file"),
            (("source-file", "--run", run, "--role", "sql-review", "--", "src/unchanged.py"), "no role sql-review"),
            (("source-file", "--run", str(self.root), "--role", "generic-review", "--", "a"), "is not a review run"),
            (("source-search", "--run", run, "--role", "generic-review", "--", "a\nb"), "one non-empty line"),
        ):
            with self.subTest(arguments=arguments):
                code, lines = self.main(*arguments)
                self.assertEqual(1, code)
                self.assertEqual(1, len(lines))
                self.assertTrue(lines[0].startswith("FAILED ") and reason in lines[0], lines)
        self.state["source_repository"] = None
        self.write_state()
        self.assertEqual(
            (1, ["FAILED this run's snapshot holds every file already; read it under SOURCE_ROOT"]),
            self.main("source-file", "--run", run, "--role", "generic-review", "--", "src/unchanged.py"),
        )
        self.state["source_repository"] = str(self.root / "gone")
        self.write_state()
        gone = f"FAILED the run's source repository {self.root / 'gone'} does not exist"
        self.assertEqual(
            (1, [gone]), self.main("source-search", "--run", run, "--role", "generic-review", "--", "helper")
        )

    def test_a_source_repository_it_cannot_stat_or_that_is_no_folder_is_named_never_read_as_missing(self) -> None:
        run = str(self.run_directory)
        arguments = ("source-search", "--run", run, "--role", "generic-review", "--", "helper")
        repository = self.root / "repository-file"
        repository.write_text("not a folder\n", encoding="utf-8")
        self.state["source_repository"] = str(repository)
        self.write_state()
        # A file where the repository should be is no folder, which the line names.
        self.assertEqual(
            (1, [f"FAILED the run's source repository {repository} is not a directory"]), self.main(*arguments)
        )
        real_stat, denied_path = os.stat, os.path.normcase(repository.absolute())

        def looping(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
            if not isinstance(path, int) and os.path.normcase(Path(path).absolute()) == denied_path:
                raise OSError(errno.ELOOP, "Too many levels of symbolic links", os.fspath(path))
            return real_stat(path, *args, **kwargs)

        # Every stat of the repository raises an error Path.is_dir() reads as no folder on every Python: the failure
        # names the stat's own reason, never a repository that is not there or not a directory.
        with mock.patch.object(os, "stat", looping):
            code, lines = self.main(*arguments)
        self.assertEqual(1, code)
        self.assertEqual(1, len(lines))
        self.assertTrue(lines[0].startswith("FAILED ") and "Too many levels of symbolic links" in lines[0], lines)
        self.assertNotIn("does not exist", lines[0])
        self.assertNotIn("is not a directory", lines[0])

    def test_a_run_file_it_cannot_stat_or_that_is_no_file_is_named_never_read_as_no_run(self) -> None:
        run, state = str(self.run_directory), self.run_directory / review_guard.RUN_FILE
        arguments = ("source-file", "--run", run, "--role", "generic-review", "--", "src/unchanged.py")
        real_stat, denied_path = os.stat, os.path.normcase(state.resolve())

        def denied(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
            if not isinstance(path, int) and os.path.normcase(Path(path).absolute()) == denied_path:
                raise PermissionError(13, "Permission denied", os.fspath(path))
            return real_stat(path, *args, **kwargs)

        # Every stat of run.json raises: the failure names the file and the reason, never a folder that holds no run.
        with mock.patch.object(os, "stat", denied):
            code, lines = self.main(*arguments)
        self.assertEqual(1, code)
        self.assertEqual(1, len(lines))
        self.assertTrue(lines[0].startswith("FAILED ") and "Permission denied" in lines[0], lines)
        self.assertIn("run.json", lines[0])
        # A run.json removed is a folder that holds no run, and a folder in its place is named so, never as no run.
        run_root = self.run_directory.resolve()
        state.unlink()
        self.assertEqual(
            (1, [f"FAILED {run_root} is not a review run: it holds no run.json file"]), self.main(*arguments)
        )
        state.mkdir()
        self.assertEqual((1, [f"FAILED {run_root}'s run.json is not a file"]), self.main(*arguments))

    def test_a_run_json_whose_name_is_absent_for_a_moment_is_found_and_read_after_short_waits(self) -> None:
        # Holds on every platform, by injected refusals: `check` replaces run.json while a reviewer's source command
        # reads it, and on Windows the replace may hide the name for a moment, in bursts under load. The presence
        # check's first try finds no run.json, its stat and the stat of the place itself both, and the read's first
        # two tries find none either, each kind of call hidden on its own, so the check that runs first and the read
        # after it each wait the name out, rather than refusing a run that holds run.json throughout.
        state = self.run_directory / review_guard.RUN_FILE
        real_stat, real_open = Path.stat, Path.open
        waits: list[float] = []
        absent: list[str] = []

        def hidden(path: Path, call: str) -> None:
            if path == state and absent.count(call) < 2:
                absent.append(call)
                raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(path))

        def stat(path: Path, *args: Any, **kwargs: Any) -> os.stat_result:
            hidden(path, "stat")
            return real_stat(path, *args, **kwargs)

        def open_(path: Path, *args: Any, **kwargs: Any) -> Any:
            hidden(path, "read")
            return real_open(path, *args, **kwargs)

        with (
            mock.patch.object(Path, "stat", stat),
            mock.patch.object(Path, "open", open_),
            mock.patch.object(time, "sleep", waits.append),
        ):
            found = review_source._run(self.run_directory, "generic-review")
        # The check waits once, after its one try's two stats; the read's own waits start the table over.
        self.assertEqual((["stat", "stat", "read", "read"], [0.01, 0.01, 0.02]), (absent, waits))
        self.assertEqual(review_source._run(self.run_directory, "generic-review"), found)

    def test_a_run_json_missing_throughout_is_refused_as_no_run_after_the_waits_and_a_folder_at_once(self) -> None:
        # Holds on every platform: the presence check's waits are for a name hidden for a moment, so a run.json that
        # is missing throughout is refused as before, a folder that holds no run, once they are spent, and something
        # of the wrong kind in its place is refused at once, as not a file.
        run_root, state = self.run_directory.resolve(), self.run_directory / review_guard.RUN_FILE
        arguments = ("source-file", "--run", str(self.run_directory), "--role", "generic-review", "--", "src/a.py")
        state.unlink()
        for kind, expected, back_off in (
            (
                "missing",
                f"FAILED {run_root} is not a review run: it holds no run.json file",
                [0.01, 0.02, 0.04, 0.08, 0.16],
            ),
            ("a folder", f"FAILED {run_root}'s run.json is not a file", []),
        ):
            with self.subTest(kind=kind):
                if kind == "a folder":
                    state.mkdir()
                waits: list[float] = []
                with mock.patch.object(time, "sleep", waits.append):
                    self.assertEqual((1, [expected]), self.main(*arguments))
                self.assertEqual(back_off, waits)

    def test_source_search_on_a_run_with_no_source_repository_searches_the_snapshot_s_files(self) -> None:
        # The run names no repository, as a whole snapshot's run does, so only the files the snapshot's manifest
        # hashes are searched: here the lazy snapshot's changed file, not the unchanged one it lists to fetch, even
        # once a fetch has written that one into the snapshot.
        run = str(self.run_directory)
        self.assertEqual(
            0, self.main("source-file", "--run", run, "--role", "generic-review", "--", "src/unchanged.py")[0]
        )
        self.state["source_repository"] = None
        self.write_state()
        self.assertEqual(
            (0, ["MATCH src/changed.py:2:     return helper(sum(items))", "MATCHES 1"]),
            self.main("source-search", "--run", run, "--role", "generic-review", "--", "helper"),
        )

    def test_a_run_with_a_field_of_the_wrong_kind_is_refused(self) -> None:
        state, request = copy.deepcopy(self.state), {"repository": REPOSITORY, "pull_request": {"head_sha": self.head}}
        # (the run's state or request as written, and the field error the run reader names)
        cases: list[tuple[Any, Any, str]] = [
            ([], request, "run must be an object, found an array"),
            ({**state, "request_path": None}, request, "run.request_path must be a non-empty string, found null"),
            ({**state, "request_path": 5}, request, "run.request_path must be a non-empty string, found integer 5"),
            (state, "x", 'request must be an object, found string "x"'),
            (
                state,
                {**request, "repository": [REPOSITORY]},
                "request.repository must be a non-empty string, found an array",
            ),
            (state, {**request, "pull_request": []}, "request.pull_request must be an object, found an array"),
            (
                state,
                {**request, "pull_request": {"head_sha": 5}},
                "request.pull_request.head_sha must be a lowercase hexadecimal digest of 40 or 64 characters, "
                "found integer 5",
            ),
            ({**state, "roles": {}}, request, "run.roles must be an array, found an object"),
            (
                {**state, "roles": ["generic-review"]},
                request,
                'run.roles[0] must be an object, found string "generic-review"',
            ),
            (
                {**state, "source_repository": 5},
                request,
                "run.source_repository must be a non-empty string or null, found integer 5",
            ),
            (
                {**state, "source_repository": ""},
                request,
                "run.source_repository must be a non-empty string or null, found an empty string",
            ),
        ]
        for written_state, written_request, message in cases:
            with self.subTest(message):
                (self.run_directory / "run.json").write_text(json.dumps(written_state), encoding="utf-8")
                (self.run_directory / "request.json").write_text(json.dumps(written_request), encoding="utf-8")
                with self.assertRaises(review_source.SourceError) as caught:
                    review_source._run(self.run_directory, "generic-review")
                self.assertIs(review_source.SourceError, type(caught.exception))
                self.assertIs(review_source.SourceFieldError, type(caught.exception.__cause__))
                self.assertEqual(
                    f"the review run {self.run_directory} could not be read: {message}", str(caught.exception)
                )

    def test_a_request_that_repeats_a_key_is_refused_without_its_text(self) -> None:
        # A reviewer outside the guard can rewrite the run's request, so a key it repeats is its text.
        request = self.run_directory / "request.json"
        request.write_bytes(REPEATED_KEY_JSON)
        with self.assertRaises(review_source.SourceError) as caught:
            review_source._run(self.run_directory, "generic-review")
        self.assertEqual(
            f"the review run {self.run_directory} could not be read: Cannot read valid JSON from {request}: "
            f"{REPEATED_KEY_REASON}",
            str(caught.exception),
        )

    def test_a_run_of_another_schema_version_serves_neither_command_and_names_why(self) -> None:
        # A run an earlier release prepared is one this release judges no reviewer of, so neither command reads its
        # snapshot, and each says to prepare the review again; a later version is no run this release prepared.
        held = self.held()
        cases = {
            2: "the run was prepared by an earlier release of the review pipeline; prepare the review again",
            1: "the run was prepared by an earlier release of the review pipeline; prepare the review again",
            0: "the run was prepared by an earlier release of the review pipeline; prepare the review again",
            4: f"{self.run_directory} is not a prepared review run",
        }
        for version, reason in cases.items():
            self.state["schema_version"] = version
            self.write_state()
            for command, value in (("source-file", "src/changed.py"), ("source-search", "helper")):
                with self.subTest(version=version, command=command):
                    self.assertEqual(
                        (1, [f"FAILED the review run {self.run_directory} could not be read: {reason}"]),
                        self.main(command, "--run", str(self.run_directory), "--role", "generic-review", "--", value),
                    )
        self.assertEqual(held, self.held(), "nothing was fetched into the snapshot")
        self.assertEqual("", self.log.read_text(encoding="utf-8"))

    def test_the_commands_a_prompt_names_run_from_each_shell_with_spaces_in_every_path(self) -> None:
        self.assertIn(" ", str(self.run_directory))
        fetch, search = review_source.source_commands(self.run_directory, "generic-review")
        for command, expected in (
            (
                filled(fetch, "src/with space.py"),
                f"SOURCE_FILE {self.source / 'src' / 'with space.py'}\n",
            ),
            (
                filled(search, "SPACED = .helper."),
                "MATCH src/with space.py:1: SPACED = 'helper'\nMATCHES 1\n",
            ),
        ):
            for shell in reviewer_shells():
                with self.subTest(shell=shell[0], command=command):
                    # The prompt hands the reviewer one shell command line, so it runs through a shell as written.
                    result = run_in_shell(shell, command)
                    self.assertEqual((0, expected), (result.returncode, result.stdout), result.stderr)


class ShellValueTests(LazySnapshotFixture):
    """A path or pattern a reviewer fills in reaches review_source.py as written, and the command expands nothing."""

    EXTRA: ClassVar[dict[str, bytes]] = {"src/shell.txt": SHELL_LINE, "src/a $HOME.txt": b"home = $HOME\n"}
    # Values holding each character a shell reads inside double quotes or as a quote, and the expansions it would run.
    VALUES = (
        "print[ ]*[$]",
        "$HOME",
        "${HOME}",
        "$(id)",
        "`id`",
        'say "hi"',
        "a\\b",
        "ends\\",
        "src/a $HOME.txt",
    )

    @override
    def setUp(self) -> None:
        super().setUp()
        self.write_run()

    def test_a_filled_command_expands_nothing_and_gives_the_value_whole(self) -> None:
        commands = review_source.source_commands(self.run_directory, "generic-review")
        for command, option in zip(commands, ("path", "pattern"), strict=True):
            for value in self.VALUES:
                with self.subTest(option=option, value=value):
                    written = filled(command, value)
                    [parsed] = bash_syntax.simple_commands(written)
                    self.assertEqual(
                        [], [part for word in parsed.words for part in word.parts if part.kind != "text"], written
                    )
                    self.assertEqual(["--", value], [bash_syntax.word_text(word) for word in parsed.words[-2:]])
                    # The guard reads the same value from it, so the command the prompt teaches is one it allows.
                    self.assertEqual(value, review_guard.source_value(written))

    def test_each_command_gives_the_value_as_one_quoted_word_of_its_own(self) -> None:
        # Claude Code tests a word that joins a quoted string to anything else for brace expansion whatever its quotes
        # hold, so a value joined to an option would be refused for the interval in it.
        for command in review_source.source_commands(self.run_directory, "generic-review"):
            for value in ("gh.{0,10}api|--input", "dir/a{b,c}.txt", "--method|x{2,}"):
                with self.subTest(command=command, value=value):
                    [parsed] = bash_syntax.simple_commands(filled(command, value))
                    [part] = parsed.words[-1].parts
                    self.assertEqual((value, True), (part.text, part.quoted))

    def test_a_value_that_reads_like_an_option_is_the_value(self) -> None:
        for command, name in (("source-file", "path"), ("source-search", "pattern")):
            for value in ("--run", "--role=other", "-x", "--"):
                with self.subTest(command=command, value=value):
                    given = review_source._parser().parse_args([command, "--run", "r", "--role", "a", "--", value])
                    self.assertEqual((value, "a"), (getattr(given, name), given.role))

    def test_a_command_with_no_placeholder_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "holds neither <path> nor <pattern>"):
            filled("python -B x.py", "a")

    def test_each_shell_gives_the_search_the_pattern_as_written(self) -> None:
        _, search = review_source.source_commands(self.run_directory, "generic-review")
        # Each needs its shell character to reach git as written to match the line it does.
        patterns = ('"[$]5"', "a\\\\b$", "`tick`", "it.s a", "[$]HOME", "$(id)|tick", "--no|ti{1,2}ck")
        for pattern in patterns:
            code, lines = self.main(
                "source-search", "--run", str(self.run_directory), "--role", "generic-review", "--", pattern
            )
            self.assertEqual(0, code)
            self.assertNotEqual("MATCHES 0", lines[-1], pattern)
            for shell in reviewer_shells():
                with self.subTest(shell=shell[0], pattern=pattern):
                    result = run_in_shell(shell, filled(search, pattern))
                    self.assertEqual((0, lines), (result.returncode, result.stdout.splitlines()), result.stderr)

    def test_a_quote_or_dollar_sign_written_as_the_prompt_says_finds_the_text_that_holds_it(self) -> None:
        # Inside a bracket expression or after a backslash, writing . or [$] for the character alone finds nothing.
        _, search = review_source.source_commands(self.run_directory, "generic-review")
        for wanted, alone, advised in (
            ("it[\"']s a", 'it[".]s a', "it.s a"),
            ("it\\'s a", "it\\.s a", "it.s a"),
            ("= \\$HOME", "= \\[$]HOME", "= [$]HOME"),
            ("= [$A-Z]HOME", "= [[$]A-Z]HOME", "= [A-Z$]HOME"),
        ):
            with self.subTest(wanted=wanted):
                self.assertIsNotNone(review_guard.source_value(filled(search, advised)))
                printed = [
                    self.main("source-search", "--run", str(self.run_directory), "--role", "generic-review", "--", each)
                    for each in (alone, advised)
                ]
                self.assertEqual([(0, "MATCHES 0"), (0, "MATCHES 1")], [(code, lines[-1]) for code, lines in printed])

    def test_each_shell_gives_the_fetch_a_path_holding_a_dollar_sign_as_written(self) -> None:
        fetch, _ = review_source.source_commands(self.run_directory, "generic-review")
        expected = f"SOURCE_FILE {self.source / 'src' / 'a $HOME.txt'}"
        for shell in reviewer_shells():
            with self.subTest(shell=shell[0]):
                result = run_in_shell(shell, filled(fetch, "src/a $HOME.txt"))
                self.assertEqual((0, [expected]), (result.returncode, result.stdout.splitlines()), result.stderr)


class UnquotablePathTests(unittest.TestCase):
    """The commands name the script and the run in double quotes, inside which Bash and PowerShell expand a
    dollar sign and a backtick, PowerShell ends a value at a curly double quote, and a line break ends the command. A
    path holding one is refused, naming it and the character, before any prompt gives a reviewer a command that would
    run another script or name another run, or that the guard would deny."""

    BREAKS = (
        ("$", "a dollar sign"),
        ("`", "a backtick"),
        ('"', "a double quote"),
        ("\u201c", "a curly double quote"),
        ("\u201d", "a curly double quote"),
        ("\u201e", "a curly double quote"),
        ("\n", "a line break"),
        ("\r", "a line break"),
    )

    def test_a_run_or_script_path_the_double_quotes_do_not_keep_is_refused_naming_the_path_and_the_character(
        self,
    ) -> None:
        base = Path(tempfile.gettempdir()) / "svc"
        run, script = base / "code-review-run-1", base / "review_source.py"
        for character, named in self.BREAKS:
            odd = Path(f"{base}{character}x")
            for which, given in (
                ("run", {"run": odd / "code-review-run-1", "script": script}),
                ("script", {"run": run, "script": odd / "review_source.py"}),
            ):
                with self.subTest(character=character, which=which):
                    with self.assertRaises(RuntimeContractError) as raised:
                        review_source.source_commands(given["run"], "generic-review", script=given["script"])
                    message = str(raised.exception)
                    self.assertIn(f"the review {which} path '{given[which]}' holds {named}", message)
        # A trailing backslash would escape the closing quote.
        with self.assertRaisesRegex(RuntimeContractError, "ends in a backslash"):
            review_source.source_commands(run, "generic-review", script=f"{script}\\")

    def test_a_path_the_double_quotes_keep_gives_both_commands(self) -> None:
        # Spaces, single quotes, and the rest of what both shells keep inside double quotes stay allowed.
        kept = Path(tempfile.gettempdir()) / "it's a (100%) & co! #1"
        fetch, search = review_source.source_commands(
            kept / "code-review-run-1", "generic-review", script=kept / "s.py"
        )
        self.assertIn(f'--run "{kept / "code-review-run-1"}"', fetch)
        self.assertIn(f'"{kept / "s.py"}"', search)

    def test_each_character_is_refused_or_kept_as_both_shells_read_it_inside_double_quotes(self) -> None:
        # Pinned to literals, not to the guard's SHELL_BREAKS, so a character dropped from that set fails here.
        refused = {
            '"': "holds a double quote",
            "\u201c": "holds a curly double quote",
            "\u201d": "holds a curly double quote",
            "\u201e": "holds a curly double quote",
            "`": "holds a backtick",
            "$": "holds a dollar sign",
            "\r": "holds a line break",
            "\n": "holds a line break",
            "\\\\": "holds two backslashes in a row",
        }
        for character, reason in refused.items():
            with self.subTest(character=character):
                self.assertEqual(reason, review_guard.quoted_value_refusal(f"/t/a{character}b"))
        self.assertEqual("holds a backtick and a dollar sign", review_guard.quoted_value_refusal("/t/$`"))
        self.assertEqual("ends in a backslash", review_guard.quoted_value_refusal("/t/a\\"))
        self.assertEqual("is empty", review_guard.quoted_value_refusal(""))
        # Letters of either case are kept too: a set built wrong could put one in the character class.
        for kept in (
            "C:\\t\\a",
            "/t/a b",
            "/t/it's",
            "/t/(a)",
            "/t/100%",
            "/t/a&b",
            "/t/#1",
            "/t/a!b",
            "/t/caf\u00e9",
            "/t/X",
            "/T/AZ",
        ):
            with self.subTest(kept=kept):
                self.assertIsNone(review_guard.quoted_value_refusal(kept))

    def test_a_home_folder_holding_the_character_is_named_in_the_remedy(self) -> None:
        home = Path(tempfile.gettempdir()) / "svc$"
        with mock.patch.object(Path, "home", return_value=home):
            refusal = review_guard.unquotable_command_path("script", home / ".claude" / "skills" / "s.py")
            elsewhere = review_guard.unquotable_command_path("run", Path(tempfile.gettempdir()) / "a$b" / "r")
        # The home's remark follows the remedy, which it adds to and never replaces.
        self.assertTrue(
            (refusal or "").endswith(
                "the commands its prompt gives; install the skills in a folder whose path holds none; your home folder "
                f"'{home}' holds a dollar sign itself, so choose a folder outside it"
            ),
            refusal,
        )
        self.assertNotIn("your home folder", elsewhere or "", "a path outside the home folder names no home")
        # A home folder that cannot be found, or that cannot be compared with the path, leaves the remedy alone.
        for failure, lookup in (
            (
                "no home",
                mock.patch.object(Path, "home", side_effect=RuntimeError("Could not determine home directory.")),
            ),
            (
                "no comparison",
                mock.patch.object(review_guard, "within", side_effect=OSError(errno.ELOOP, "a link loops")),
            ),
        ):
            with self.subTest(failure=failure), mock.patch.object(Path, "home", return_value=home), lookup:
                refusal = review_guard.unquotable_command_path("script", home / "s.py")
            self.assertTrue((refusal or "").endswith("; install the skills in a folder whose path holds none"), refusal)

    def test_a_refused_path_and_the_home_are_named_as_written(self) -> None:
        # Each backslash is named once, as a Windows path's separators are written, never doubled as Python's repr
        # writes it; the line a script prints flattens what a line cannot hold.
        self.assertTrue(
            (review_guard.unquotable_command_path("run", "C:\\t\\a$b") or "").startswith(
                "the review run path 'C:\\t\\a$b' holds a dollar sign,"
            )
        )
        home = Path(tempfile.gettempdir()) / "a\\svc$"
        with mock.patch.object(Path, "home", return_value=home):
            refusal = review_guard.unquotable_command_path("script", home / "s.py") or ""
        self.assertTrue(refusal.startswith(f"the review script path '{home / 's.py'}' holds a dollar sign,"), refusal)
        self.assertTrue(
            refusal.endswith(f"; your home folder '{home}' holds a dollar sign itself, so choose a folder outside it"),
            refusal,
        )

    def test_the_refusal_refuses_exactly_what_the_guard_denies_in_a_command_s_quotes(self) -> None:
        # The guard's SHELL_BREAKS and trailing-backslash rule are the one definition; a path the prompt could give
        # but the guard would deny leaves every source read failing closed with no reason given.
        quoted = re.compile(review_guard.QUOTED_VALUE)
        for value in (
            "/t/a b",
            "/t/a$b",
            "/t/a`b",
            '/t/a"b',
            "/t/a\u201cb",
            "/t/a\nb",
            "/t/a\\",
            "/t/a\\b",
            "/t/a\\\\b",
            "C:\\t\\a",
        ):
            with self.subTest(value=value):
                self.assertEqual(
                    quoted.fullmatch(value) is None, review_guard.quoted_value_refusal(value) is not None, value
                )


class ConfiguredExclusionTests(LazySnapshotFixture):
    """A repository's snapshot_exclude on the lazy checkout route: what it matches is never written or fetched."""

    # A folder, a name at any depth matched ignoring case, and the changed file itself.
    EXCLUDE = ("src/deep/**", "**/* SPACE.py", "src/changed.py")
    CONFIGURED = ("src/deep/nested/store.py", "src/with space.py", "src/changed.py")

    def test_a_configured_path_is_an_exclusion_not_a_fetchable_path_even_when_it_changed(self) -> None:
        self.assertEqual(["pyproject.toml", "source-snapshot.json"], self.held())
        self.assertEqual(
            {"src/unchanged.py": blob(UNCHANGED.encode()), "assets/logo.bin": blob(b"PNG\0helper")},
            self.manifest["fetchable"],
        )
        self.assertEqual(
            {
                "CLAUDE.md": "agent-instruction",
                "docs/big.txt": "file-size-limit",
                "link-to-helper": "symbolic-link",
                **dict.fromkeys(self.CONFIGURED, "configured"),
            },
            self.manifest["excluded_paths"],
        )
        self.verify()

    def test_a_fetch_or_a_search_of_a_configured_path_is_refused_with_its_reason(self) -> None:
        for relative in self.CONFIGURED:
            with self.subTest(path=relative):
                self.assertEqual("configured", self.fetch(relative))
        self.assertEqual(
            ([("src/unchanged.py", "1", "def helper(value):")], False),
            search_source(self.checkout, self.source, "helper", repository=REPOSITORY, commit=self.head),
        )
        self.write_run()
        self.assertEqual(
            (0, ['EXCLUDED "src/with space.py" configured']),
            self.main(
                "source-file", "--run", str(self.run_directory), "--role", "generic-review", "--", "src/with space.py"
            ),
        )
        self.assertEqual("", self.log.read_text(encoding="utf-8"), "a refused fetch reads nothing")
        self.assertEqual(["pyproject.toml", "source-snapshot.json"], self.held(), "nothing written")

    def test_the_whole_snapshot_leaves_out_the_same_paths_and_a_changed_one_is_unavailable(self) -> None:
        whole = self.root / "whole"
        metadata = materialize_source_snapshot(
            self.checkout, REPOSITORY, self.head, whole, changed_paths=["src/changed.py"], exclude=self.EXCLUDE
        )
        self.assertEqual(self.manifest["excluded_paths"] | {"assets/logo.bin": "binary"}, metadata["excluded_paths"])
        self.assertEqual(["pyproject.toml", "src/unchanged.py"], sorted(metadata["source_hashes"]))
        measured = review_runtime.measure_source_snapshot(
            self.checkout, self.head, destination=whole, changed_paths=["src/changed.py"], exclude=self.EXCLUDE
        )
        self.assertEqual(3, measured.excluded["configured"])
        diff = self.root / "diff.patch"
        diff.write_text(
            "diff --git a/src/changed.py b/src/changed.py\nindex 1111111..2222222 100644\n"
            "--- a/src/changed.py\n+++ b/src/changed.py\n@@ -1 +1 @@\n-old\n+new\n",
            encoding="utf-8",
        )
        for snapshot in (self.manifest, metadata):
            self.assertEqual(["src/changed.py"], review_runtime.review_coverage(diff, snapshot)["unavailable_sources"])


class BuilderJudgeTests(unittest.TestCase):
    """Each command builder's output read back through the reviewer guard's reader, over every name of
    `corpus_names`."""

    VALUES: ClassVar[dict[str, str]] = {"path": "app/Service.cs", "pattern": "def main"}

    def test_every_run_or_script_path_prepare_accepts_gives_commands_the_guard_reads_whole(self) -> None:
        # prepare refuses a run or script path through source_commands; every path it accepts must give commands
        # SOURCE_COMMAND matches with that path, and whose value source_value reads back, or every source read in the
        # review is denied. A NUL is left out: no file system names one, so prepare is never given one.
        base = Path(tempfile.gettempdir())
        for name in corpus_names():
            if "\0" in name:
                continue
            for which, path in (("run", base / name / "code-review-run-a"), ("script", base / name / "x.py")):
                run, script = (path, review_source.SCRIPT) if which == "run" else (base / "run", path)
                with self.subTest(which=which, name=name):
                    try:
                        commands = review_source.source_commands(run, "generic-review", script=script)
                    except RuntimeContractError as refused:
                        reason = review_guard.quoted_value_refusal(str(path))
                        self.assertIsNotNone(reason, "prepare refuses only what the guard's double quotes cannot keep")
                        self.assertIn(f"'{path}' {reason}", str(refused))
                        continue
                    for command, option in zip(commands, ("path", "pattern"), strict=True):
                        written = filled(command, self.VALUES[option])
                        match = review_guard.SOURCE_COMMAND.fullmatch(written)
                        self.assertIsNotNone(match, written)
                        assert match is not None
                        self.assertEqual(str(path), match.group(which))
                        self.assertEqual(self.VALUES[option], review_guard.source_value(written))

    def test_every_path_a_lazy_snapshot_leaves_to_fetching_is_one_the_guard_reads_whole(self) -> None:
        # A path the snapshot does not hold up front is fetched with source-file, so the guard must read it back from
        # the command its prompt teaches; a path held up front is one the guard cannot read, or one holding a dollar
        # sign, which Claude Code asks about.
        fetch, _ = review_source.source_commands(Path(tempfile.gettempdir()) / "run", "generic-review")
        upfront = review_snapshot.lazy_upfront(())
        for name in corpus_names():
            for path in (name, f"docs/{name}"):
                with self.subTest(path=path):
                    read = review_guard.source_value(filled(fetch, path))
                    if not upfront(path):
                        self.assertEqual(path, read)
                    elif review_guard.VALUE_BREAKS.isdisjoint(path):
                        self.assertIn("$", path)
                    else:
                        self.assertIsNone(read)


class GlobMatcherTests(unittest.TestCase):
    def test_each_pattern_matches_whole_paths_by_segment_ignoring_case(self) -> None:
        for pattern, path, expected in (
            ("*.resx", "Strings.resx", True),
            ("*.resx", "src/Strings.resx", False),  # a pattern without ** matches at the root only
            ("**/*.resx", "Strings.resx", True),  # ** matches no segment too
            ("**/*.resx", "a/b/c/Strings.RESX", True),
            ("**/*.resx", "a/b/Strings.resx.cs", False),
            ("src/*.cs", "src/a/b.cs", False),  # * stays within one segment
            ("src/**/*.cs", "src/b.cs", True),
            ("src/**/*.cs", "src/a/b/c.cs", True),
            ("src/**/gen/*.cs", "src/a/gen/x/c.cs", False),
            ("Reports/**", "reports/monthly/summary.rdlc", True),
            ("Reports/**", "src/Reports/summary.rdlc", False),
            ("**/*.Designer.cs", "ui/Form1.designer.CS", True),
            ("data/?.sql", "data/a.sql", True),
            ("data/?.sql", "data/ab.sql", False),
            ("src/[gG]en/*.xml", "src/Gen/a.xml", True),
            ("src/[!g]en/*.xml", "src/gen/a.xml", False),
            ("**", "any/path/at/all.txt", True),
            ("a/**/b/**/c", "a/x/b/y/z/c", True),
            ("a/**/b/**/c", "a/x/y/c", False),
        ):
            with self.subTest(pattern=pattern, path=path):
                self.assertIs(expected, review_runtime.glob_matcher(pattern)(path))

    def test_no_pattern_excludes_nothing_and_any_pattern_may_match(self) -> None:
        self.assertFalse(review_runtime.configured_exclusion([])("src/a.cs"))
        either = review_runtime.configured_exclusion(["**/*.resx", "Reports/**"])
        self.assertEqual([True, True, False], [either(path) for path in ("a/b.resx", "Reports/x", "src/a.cs")])
