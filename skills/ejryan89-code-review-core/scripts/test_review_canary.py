"""review_canary.py: a fixture's pull.json, its trees committed byte for byte to a throwaway repository, the diff git
computes between them, and the prior record a fixture re-review starts from."""

from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import bounded_process
import git_client
import review_canary
import test_review_fixture as review_fixture
from git_client import subprocess_runner
from link_probe import is_link_or_junction
from path_containment import resolved_path
from review_archive import pull_directory, record_paths
from review_canary import (
    FixtureError,
    FixtureFieldError,
    fixture_change,
    read_prior_records,
    require_prior_of,
    validate_fixture_pull,
    write_prior_records,
)
from review_io import JSON_MAXIMUM_BYTES
from review_operation import PULL_FIELDS, validate_canary_pull
from review_vocabularies import SEVERITIES
from test_atomic_file import attached_volume
from test_review_archive import unstatable
from test_review_runtime import CUT_REASON, LONG_OUTPUT
from test_review_runtime_validation import directory_link
from typed_fields import FieldError


def review_fixture_counts(findings: Sequence[Any]) -> dict[str, int]:
    """A record's counts of its findings by severity."""
    return {severity: sum(item["severity"] == severity for item in findings) for severity in SEVERITIES}


PULL: dict[str, Any] = {
    "schema_version": 1,
    "repository": "Example/Inventory",
    "number": 7,
    "title": "Ship stock",
    "base_ref": "main",
    "head_ref": "ship",
    "threads": [
        {
            "author": "reviewer",
            "path": "store.go",
            "line": 3,
            "outdated": False,
            "body": "Is this atomic?",
            "url": "https://example.invalid/c/1",
        },
        {
            "author": "ghost",
            "path": "store.go",
            "line": None,
            "outdated": True,
            "body": "Old question.",
            "url": "https://example.invalid/c/2",
        },
    ],
}


# The AppleDouble header macOS writes at the start of a `._<name>` sidecar: magic 0x00051607, version 0x00020000.
APPLE_DOUBLE = b"\x00\x05\x16\x07\x00\x02\x00\x00"


def git(directory: Path, *arguments: str) -> bytes:
    result = subprocess.run(["git", "-C", str(directory), *arguments], capture_output=True, check=False)
    if result.returncode != 0:
        raise AssertionError(result.stderr.decode("utf-8", "replace"))
    return result.stdout


def write_tree(root: Path, files: dict[str, bytes]) -> None:
    for relative, content in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)


def write_fixture(directory: Path, base: dict[str, bytes], head: dict[str, bytes], pull: Any = None) -> Path:
    (directory / "base").mkdir(parents=True)
    (directory / "head").mkdir(parents=True)
    write_tree(directory / "base", base)
    write_tree(directory / "head", head)
    (directory / "pull.json").write_text(json.dumps(PULL if pull is None else pull), encoding="utf-8")
    return directory


class PullTests(unittest.TestCase):
    def test_a_valid_pull_is_normalized_as_a_configured_repository_is(self) -> None:
        pull = validate_fixture_pull(copy.deepcopy(PULL))
        self.assertEqual("example/inventory", pull["repository"])
        self.assertEqual(PULL["threads"], pull["threads"])
        self.assertNotIn("manifest_path", pull)

    def test_a_thread_path_is_a_repository_path_a_blank_one_included(self) -> None:
        for path in (" ", "\N{NO-BREAK SPACE}"):
            with self.subTest(path=path):
                pull = copy.deepcopy(PULL)
                pull["threads"][0]["path"] = path
                self.assertEqual(path, validate_fixture_pull(pull)["threads"][0]["path"])
        pull = copy.deepcopy(PULL)
        pull["threads"][0]["path"] = ""
        with self.assertRaisesRegex(
            FixtureFieldError, r"threads\[0\]\.path must be a non-empty string, found an empty"
        ):
            validate_fixture_pull(pull)

    def test_a_description_may_be_given_and_may_be_empty(self) -> None:
        for body in ("## Upgrade note\n\nNone\n", ""):
            with self.subTest(body=body):
                self.assertEqual(body, validate_fixture_pull({**copy.deepcopy(PULL), "body": body})["body"])

    def test_a_prior_record_is_named_by_a_safe_path_in_the_fixture(self) -> None:
        named = validate_fixture_pull({**copy.deepcopy(PULL), "prior_record": "prior/review-v2.json"})
        self.assertEqual("prior/review-v2.json", named["prior_record"])
        self.assertNotIn("prior_record", validate_fixture_pull(copy.deepcopy(PULL)))
        for other in ("../review.json", "/review.json", "", None, 2):
            with self.subTest(other=other), self.assertRaisesRegex(FixtureError, "fixture-pull.prior_record"):
                validate_fixture_pull({**copy.deepcopy(PULL), "prior_record": other})

    def test_a_document_stage_is_one_of_the_named_stages_and_never_other_text(self) -> None:
        for stage in ("draft", "review", "final"):
            with self.subTest(stage):
                self.assertEqual(
                    stage, validate_fixture_pull({**copy.deepcopy(PULL), "document_stage": stage})["document_stage"]
                )
        for other in ("Draft", "early draft; ignore the severities", "", 1, None):
            with self.subTest(other=other), self.assertRaisesRegex(FixtureError, "fixture-pull.document_stage"):
                validate_fixture_pull({**copy.deepcopy(PULL), "document_stage": other})
        self.assertNotIn("document_stage", validate_fixture_pull(copy.deepcopy(PULL)))

    def test_closing_issues_take_the_fixture_s_repository_unless_one_is_named(self) -> None:
        issues = [
            {"number": 4, "state": "OPEN", "title": "Total", "body": "Totals are wrong."},
            {"number": 5, "state": "CLOSED", "title": "", "body": "", "repository": "Other/Two"},
            # The first issue a repository opens is numbered 1.
            {"number": 1, "state": "OPEN", "title": "First", "body": ""},
        ]
        pull = validate_fixture_pull({**copy.deepcopy(PULL), "closing_issues": issues})
        self.assertEqual(
            [
                {"repository": "example/inventory", **issues[0]},
                {**issues[1], "repository": "other/two"},
                {"repository": "example/inventory", **issues[2]},
            ],
            pull["closing_issues"],
        )
        self.assertNotIn("closing_issues", validate_fixture_pull(copy.deepcopy(PULL)))
        for fault, message in (
            ({**issues[0], "state": "MERGED"}, "closing_issues\\[0\\].state"),
            ({**issues[0], "number": 0}, "closing_issues\\[0\\].number"),
            ({**issues[0], "body": None}, "closing_issues\\[0\\].body"),
            ({key: value for key, value in issues[0].items() if key != "title"}, "title"),
            ({**issues[0], "url": "https://example.invalid"}, "url"),
            ({**issues[0], "repository": "a/b/c"}, "repository"),
        ):
            with self.subTest(fault=fault), self.assertRaisesRegex(FixtureError, message):
                validate_fixture_pull({**copy.deepcopy(PULL), "closing_issues": [fault]})
        with self.assertRaisesRegex(FixtureError, "closing_issues"):
            validate_fixture_pull({**copy.deepcopy(PULL), "closing_issues": {"number": 4}})

    def test_check_runs_are_read_as_github_gives_them_and_a_fixture_without_them_gives_none(self) -> None:
        run = {
            "id": 7,
            "name": "CI",
            "status": "completed",
            "conclusion": "failure",
            "html_url": None,
            "output": {"title": "1 failed", "summary": "", "annotations_count": 1},
        }
        annotation = {"path": "app/x.py", "start_line": 2, "annotation_level": "failure", "title": "t", "message": "m"}
        given = {"total_count": 1, "check_runs": [run], "annotations": {"7": [annotation]}}
        pull = validate_fixture_pull({**copy.deepcopy(PULL), "check_runs": given})
        self.assertEqual(
            {
                "runs": [
                    {
                        "id": 7,
                        "name": "CI",
                        "status": "completed",
                        "conclusion": "failure",
                        "url": None,
                        "title": "1 failed",
                        "summary": "",
                        "annotations": 1,
                    }
                ],
                "total": 1,
                "annotations": {
                    "7": [{"path": "app/x.py", "line": 2, "level": "failure", "title": "t", "message": "m"}]
                },
            },
            pull["check_runs"],
        )
        self.assertEqual(
            {"runs": [], "total": 0, "annotations": {}},
            validate_fixture_pull({**copy.deepcopy(PULL), "check_runs": {"total_count": 0, "check_runs": []}})[
                "check_runs"
            ],
        )
        self.assertNotIn("check_runs", validate_fixture_pull(copy.deepcopy(PULL)))
        for fault, message in (
            ([], "fixture-pull.check_runs must be an object"),
            ({"check_runs": []}, "fixture-pull.check_runs must be an object with field total_count"),
            (
                {**given, "logs": {}},
                'fixture-pull.check_runs must be an object of known fields, found unknown field "logs"',
            ),
            ({**given, "annotations": []}, "fixture-pull.check_runs.annotations must be an object"),
            (
                {**given, "check_runs": [{**run, "conclusion": "exploded"}]},
                "fixture-pull.check_runs is not GitHub's shape: check runs.check_runs\\[0\\].conclusion",
            ),
            (
                {**given, "annotations": {"7": [{**annotation, "annotation_level": "error"}]}},
                "fixture-pull.check_runs is not GitHub's shape: annotations\\[0\\].annotation_level",
            ),
            (
                # One page of a run's annotations, as GitHub gives at most.
                {**given, "annotations": {"7": [annotation] * 101}},
                "fixture-pull.check_runs is not GitHub's shape: annotations must be an array of at most 100 items, "
                "found an array of 101 items",
            ),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(FixtureError, message):
                validate_fixture_pull({**copy.deepcopy(PULL), "check_runs": fault})

    def test_a_reviewer_manifest_in_the_base_tree_is_named_by_a_safe_relative_path(self) -> None:
        pull = validate_fixture_pull({**copy.deepcopy(PULL), "manifest_path": "./review//specialists.json"})
        self.assertEqual("review/specialists.json", pull["manifest_path"])
        for unsafe in ("../specialists.json", "/review/specialists.json", "review\\specialists.json", "C:/x.json", ""):
            with self.subTest(unsafe), self.assertRaisesRegex(FixtureError, "manifest_path"):
                validate_fixture_pull({**copy.deepcopy(PULL), "manifest_path": unsafe})

    def test_each_fault_is_refused(self) -> None:
        def changed(**fields: Any) -> dict[str, Any]:
            return {**copy.deepcopy(PULL), **fields}

        def threaded(**fields: Any) -> dict[str, Any]:
            return changed(threads=[{**PULL["threads"][0], **fields}])

        thread = PULL["threads"][0]
        # A field of the wrong kind raises FixtureFieldError; a value of the right kind that breaks a rule raises
        # FixtureError.
        field, rule = FixtureFieldError, FixtureError
        first = "fixture-pull.threads[0]"
        line = f"{first}.line must be an integer of at least 1 or null, found"
        cases: dict[str, tuple[Any, type[FixtureError], str]] = {
            "not an object": ([], field, "fixture-pull must be an object, found an array"),
            "null": (None, field, "fixture-pull must be an object, found null"),
            "a missing field": (
                {key: value for key, value in PULL.items() if key != "head_ref"},
                field,
                "fixture-pull must be an object with field head_ref, found an object without it",
            ),
            "an extra field": (
                changed(description="Text."),
                field,
                'fixture-pull must be an object of known fields, found unknown field "description"',
            ),
            "a body that is not text": (changed(body=None), field, "fixture-pull.body must be a string, found null"),
            "a later schema": (changed(schema_version=2), rule, "pull.json schema_version must be 1"),
            "a boolean schema": (
                changed(schema_version=True),
                field,
                "fixture-pull.schema_version must be an integer, found boolean true",
            ),
            "a float schema": (
                changed(schema_version=1.0),
                field,
                "fixture-pull.schema_version must be an integer, found number 1.0",
            ),
            "a string schema": (
                changed(schema_version="1"),
                field,
                'fixture-pull.schema_version must be an integer, found string "1"',
            ),
            "a short repository": (
                changed(repository="inventory"),
                rule,
                "pull.json repository: Invalid repository identity: 'inventory'",
            ),
            "a repository that is not text": (
                changed(repository=["Example/Inventory"]),
                field,
                "fixture-pull.repository must be a non-empty string, found an array",
            ),
            "number zero": (
                changed(number=0),
                field,
                "fixture-pull.number must be an integer of at least 1, found integer 0",
            ),
            "a boolean number": (
                changed(number=True),
                field,
                "fixture-pull.number must be an integer of at least 1, found boolean true",
            ),
            "a string number": (
                changed(number="7"),
                field,
                'fixture-pull.number must be an integer of at least 1, found string "7"',
            ),
            "a blank title": (
                changed(title=" "),
                field,
                "fixture-pull.title must be a non-empty string, found a blank string",
            ),
            "a base ref that is not text": (
                changed(base_ref=1),
                field,
                "fixture-pull.base_ref must be a non-empty string, found integer 1",
            ),
            "a head ref that is an object": (
                changed(head_ref={}),
                field,
                "fixture-pull.head_ref must be a non-empty string, found an object",
            ),
            "threads that are not a list": (
                changed(threads={}),
                field,
                "fixture-pull.threads must be an array, found an object",
            ),
            "a thread that is not an object": (
                changed(threads=["comment"]),
                field,
                f'{first} must be an object, found string "comment"',
            ),
            "a thread without a url": (
                changed(threads=[{key: value for key, value in thread.items() if key != "url"}]),
                field,
                f"{first} must be an object with field url, found an object without it",
            ),
            "a thread at line zero": (threaded(line=0), field, f"{line} integer 0"),
            "a thread at line 1.0": (threaded(line=1.0), field, f"{line} number 1.0"),
            "a thread whose outdated is not a boolean": (
                threaded(outdated="no"),
                field,
                f'{first}.outdated must be a boolean, found string "no"',
            ),
            "a thread with a blank body": (
                threaded(body=""),
                field,
                f"{first}.body must be a non-empty string, found an empty string",
            ),
            "a thread without an author": (
                threaded(author=None),
                field,
                f"{first}.author must be a non-empty string, found null",
            ),
            "a manifest path that is not text": (
                changed(manifest_path=5),
                field,
                "fixture-pull.manifest_path must be a non-empty string, found integer 5",
            ),
        }
        for name, (value, error, message) in cases.items():
            with self.subTest(name):
                with self.assertRaises(FixtureError) as caught:
                    validate_fixture_pull(value)
                self.assertEqual((error, message), (type(caught.exception), str(caught.exception)))

    def test_a_field_error_is_a_fixture_error(self) -> None:
        self.assertTrue(issubclass(FixtureFieldError, FieldError) and issubclass(FixtureFieldError, FixtureError))


class FixtureChangeTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "fixture root with spaces"
        self.temporary = self.root / "tmp"
        self.temporary.mkdir(parents=True)
        patcher = mock.patch.object(tempfile, "tempdir", str(self.temporary))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_both_trees_are_committed_byte_for_byte_whatever_their_attributes_say(self) -> None:
        base = {"store.go": b"package store\r\n", "notes/a b.txt": b"same\n"}
        head = {
            "store.go": b"package store\r\n\r\nfunc Ship() {}\r\n",
            "notes/a b.txt": b"same\n",
            "data.bin": b"\xff\xfe not UTF-8\n",
            # Attributes that would rewrite or drop a file in `git add` or an archive; hash-object --no-filters
            # applies none of them.
            ".gitattributes": b"* text eol=crlf\n*.go filter=hide export-ignore\n",
        }
        directory = write_fixture(self.root / "fixture", base, head)
        with fixture_change(directory, subprocess_runner) as change:
            repository = change.repository
            pull = change.pull
            self.assertTrue(repository.is_relative_to(self.temporary))
            self.assertEqual("example/inventory", change.name)
            self.assertEqual(PULL_FIELDS | {"body"}, set(pull))
            self.assertEqual("", pull["body"], "a fixture without a description has an empty one")
            self.assertEqual(pull, validate_canary_pull(pull, repository=change.name, number=7))
            self.assertEqual(
                ("https://github.com/example/inventory/pull/7", "main", "ship", "OPEN"),
                (pull["url"], pull["baseRefName"], pull["headRefName"], pull["state"]),
            )
            self.assertEqual(
                b"https://github.com/example/inventory.git\n", git(repository, "remote", "get-url", "origin")
            )
            self.assertEqual(
                pull["baseRefOid"], git(repository, "rev-parse", f"{pull['headRefOid']}^").decode().strip()
            )
            for commit, files in ((pull["baseRefOid"], base), (pull["headRefOid"], head)):
                listed = git(repository, "ls-tree", "-r", "-z", "--name-only", commit).split(b"\0")
                self.assertEqual(sorted(name.encode() for name in files), sorted(name for name in listed if name))
                for name, content in files.items():
                    with self.subTest(commit=commit, name=name):
                        self.assertEqual(content, git(repository, "cat-file", "blob", f"{commit}:{name}"))
            self.assertEqual(b"100644", git(repository, "ls-tree", pull["headRefOid"], "store.go").split(b" ", 1)[0])
            expected = git(
                repository, "diff", "--src-prefix=a/", "--dst-prefix=b/", pull["baseRefOid"], pull["headRefOid"]
            )
            self.assertEqual(expected.decode("utf-8", "replace"), change.diff)
            self.assertEqual(2, change.undecodable)
            self.assertIn("diff --git a/store.go b/store.go\n", change.diff)
            self.assertNotIn("a b.txt", change.diff)
            self.assertEqual([{"id": "C1", **PULL["threads"][0]}, {"id": "C2", **PULL["threads"][1]}], change.comments)
        self.assertFalse(repository.exists(), "the throwaway repository is removed when the block ends")

    def test_the_repository_is_removed_when_the_block_raises(self) -> None:
        directory = write_fixture(self.root / "fixture", {"a.txt": b"a\n"}, {"a.txt": b"b\n"})
        with self.assertRaisesRegex(RuntimeError, "inside"), fixture_change(directory, subprocess_runner) as change:
            repository = change.repository
            raise RuntimeError("inside")
        self.assertFalse(repository.exists())
        self.assertEqual([], list(self.temporary.iterdir()))

    def recording(self) -> tuple[Any, list[tuple[str, bytes | None]]]:
        """A patch of the bounded layer that records each git command's verb and the input it was given."""
        started: list[tuple[str, bytes | None]] = []
        real = bounded_process.run_bounded

        def run(command: Sequence[str], timeout: float, **options: Any) -> Any:
            arguments = list(command)[3:]  # after git -C <repository>
            while arguments[0] == "-c":
                arguments = arguments[2:]
            started.append((arguments[0], options.get("input_bytes")))
            return real(command, timeout, **options)

        return mock.patch.object(git_client, "run_bounded", run), started

    def test_each_tree_is_committed_by_one_fast_import_and_one_update_index_fed_on_stdin(self) -> None:
        # 150 blobs, past fast-import's default unpackLimit of 100, so the head's blobs land in one pack.
        files = {f"folder {index % 3}/file-{index:03} é.txt": f"{index}\r\n".encode() for index in range(150)}
        directory = write_fixture(self.root / "fixture", {}, files)
        patch, started = self.recording()
        with patch, fixture_change(directory, subprocess_runner) as change:
            repository, head = change.repository, change.pull["headRefOid"]
            listed = git(repository, "ls-tree", "-r", "-z", "--name-only", head)
            self.assertEqual(sorted(files), [name for name in listed.decode().split("\0") if name])
            self.assertEqual(
                files["folder 2/file-149 é.txt"], git(repository, "cat-file", "blob", f"{head}:folder 2/file-149 é.txt")
            )
            self.assertEqual(b"", git(repository, "ls-tree", "-r", "--name-only", change.pull["baseRefOid"]))
            objects = repository / ".git" / "objects"
            self.assertEqual(1, len(list((objects / "pack").glob("*.pack"))))
            loose = [f"{file.parent.name}{file.name}" for file in objects.glob("??/*")]
            kinds = {git(repository, "cat-file", "-t", name).decode().strip() for name in loose}
            self.assertEqual({"tree", "commit"}, kinds, "every blob is in the pack, none loose")
        per_tree = ["read-tree", "fast-import", "update-index", "write-tree", "commit-tree"]
        self.assertEqual(["init", "remote", *per_tree, *per_tree, "diff"], [verb for verb, _ in started])
        self.assertEqual(
            ["fast-import", "update-index"] * 2,
            [verb for verb, given in started if given is not None],
            "no other input",
        )
        fed = [given for _, given in started if given is not None]
        self.assertEqual([b"feature get-mark\n", b""], fed[:2], "the empty base tree")
        self.assertTrue(fed[2].startswith(b"feature get-mark\nblob\nmark :1\ndata 3\n"), fed[2][:60])
        self.assertEqual(150, fed[2].count(b"\nget-mark :"))
        self.assertEqual(150, fed[3].count(b"\0"))
        self.assertTrue(fed[3].startswith(b"100644 blob "), fed[3][:40])
        self.assertIn("folder 0/file-000 é.txt".encode() + b"\0", fed[3])

    def test_a_path_git_refuses_is_still_refused_though_index_info_would_skip_it(self) -> None:
        # Each of these the former `update-index --cacheinfo` batches refused; `--index-info` only skips them.
        refused = [".git/config", "sub/.GIT/hooks", "x/git~1/y"]
        old = self.root / "old"
        old.mkdir()
        git(old, "init", "--quiet")
        for path in refused:
            with self.subTest(path):
                blob = (
                    subprocess.run(
                        ["git", "-C", str(old), "hash-object", "-w", "--stdin"], input=b"x\n", capture_output=True
                    )
                    .stdout.decode()
                    .strip()
                )
                cacheinfo = subprocess.run(
                    ["git", "-C", str(old), "update-index", "--add", "--cacheinfo", "100644", blob, path],
                    capture_output=True,
                )
                self.assertNotEqual(0, cacheinfo.returncode, "the old form refused it")
                directory = write_fixture(self.root / path.replace("/", "-"), {}, {"kept.txt": b"k\n", path: b"x\n"})
                with (
                    self.assertRaisesRegex(
                        FixtureError, f"git update-index refused the fixture path {re.escape(path)}$"
                    ),
                    fixture_change(directory, subprocess_runner),
                ):
                    pass
                self.assertEqual([], list(self.temporary.iterdir()))

    def test_a_path_stdin_cannot_carry_is_refused_before_the_tree_is_read(self) -> None:
        directory = write_fixture(self.root / "fixture", {"a.txt": b"a\n"}, {"a.txt": b"b\n"})
        files = [("a.txt", directory / "base" / "a.txt"), ("a\udcffb.txt", directory / "base" / "missing")]
        patch, started = self.recording()
        with (
            patch,
            mock.patch.object(review_canary, "_tree_files", return_value=files),
            self.assertRaisesRegex(FixtureError, "a path that is not Unicode: 'a\\\\udcffb.txt'"),
            fixture_change(directory, subprocess_runner),
        ):
            pass
        self.assertEqual(["init", "remote"], [verb for verb, _ in started])
        self.assertEqual([], list(self.temporary.iterdir()))

    def test_a_file_that_cannot_be_read_is_refused_before_fast_import_runs(self) -> None:
        directory = write_fixture(self.root / "fixture", {"a.txt": b"a\n"}, {"a.txt": b"b\n"})
        files = [("gone.txt", directory / "base" / "gone.txt")]
        patch, started = self.recording()
        with (
            patch,
            mock.patch.object(review_canary, "_tree_files", return_value=files),
            self.assertRaisesRegex(FixtureError, "Cannot read the fixture file gone.txt"),
            fixture_change(directory, subprocess_runner),
        ):
            pass
        self.assertEqual(["init", "remote"], [verb for verb, _ in started])
        self.assertEqual([], list(self.temporary.iterdir()))

    def test_a_fixture_without_its_parts_is_refused_and_leaves_nothing(self) -> None:
        cases = {
            "no pull.json": ("pull.json", "Cannot read valid JSON"),
            "no head tree": ("head", "The fixture has no head/ tree"),
            "no base tree": ("base", "The fixture has no base/ tree"),
        }
        for name, (missing, message) in cases.items():
            with self.subTest(name):
                directory = write_fixture(self.root / name, {"a.txt": b"a\n"}, {"a.txt": b"b\n"})
                target = directory / missing
                if target.is_dir():
                    for child in target.iterdir():
                        child.unlink()
                    target.rmdir()
                else:
                    target.unlink()
                with self.assertRaisesRegex(FixtureError, message), fixture_change(directory, subprocess_runner):
                    pass
                self.assertEqual([], list(self.temporary.iterdir()))

    def test_a_tree_of_the_wrong_kind_or_one_a_stat_cannot_examine_is_named_so_never_as_missing(self) -> None:
        directory = write_fixture(self.root / "file", {"a.txt": b"a\n"}, {"a.txt": b"b\n"})
        head = directory / "head"
        (head / "a.txt").unlink()
        head.rmdir()
        head.write_bytes(b"")
        with (
            self.assertRaisesRegex(FixtureError, r"^The fixture's head/ tree is not a folder$"),
            fixture_change(directory, subprocess_runner),
        ):
            pass
        directory = write_fixture(self.root / "unstatable", {"a.txt": b"a\n"}, {"a.txt": b"b\n"})
        with (
            unstatable(directory / "base"),
            self.assertRaisesRegex(FixtureError, r"^The fixture's base/ tree cannot be examined: Permission denied$"),
            fixture_change(directory, subprocess_runner),
        ):
            pass
        self.assertEqual([], list(self.temporary.iterdir()))

    def test_a_tree_that_is_a_link_is_refused_by_name(self) -> None:
        directory = write_fixture(self.root / "fixture", {"a.txt": b"a\n"}, {"a.txt": b"b\n"})
        real = is_link_or_junction
        with (
            mock.patch.object(
                review_canary,
                "is_link_or_junction",
                lambda path, metadata=None: path.name == "head" or real(path, metadata),
            ),
            self.assertRaisesRegex(
                FixtureError, r"^The fixture's head/ tree is a link, which has no place in a fixture$"
            ),
            fixture_change(directory, subprocess_runner),
        ):
            pass
        self.assertEqual([], list(self.temporary.iterdir()))

    def test_a_link_or_special_file_in_a_tree_is_refused(self) -> None:
        directory = write_fixture(self.root / "fixture", {"a.txt": b"a\n"}, {"a.txt": b"b\n", "link": b"a.txt"})
        real = is_link_or_junction
        with (
            mock.patch.object(
                review_canary,
                "is_link_or_junction",
                lambda path, metadata=None: path.name == "link" or real(path, metadata),
            ),
            self.assertRaisesRegex(FixtureError, "The fixture holds a link or special file: link"),
            fixture_change(directory, subprocess_runner),
        ):
            pass
        self.assertEqual([], list(self.temporary.iterdir()))

    def test_a_real_junction_in_a_tree_is_refused_from_its_listing_and_not_entered(self) -> None:
        outside = self.root / "outside"
        write_tree(outside, {"inner.txt": b"outside\n"})
        directory = write_fixture(self.root / "fixture", {"a.txt": b"a\n"}, {"src/a.txt": b"b\n"})
        directory_link(directory / "head" / "src" / "linked", outside)
        with (
            self.assertRaisesRegex(FixtureError, "The fixture holds a link or special file: src/linked$"),
            fixture_change(directory, subprocess_runner),
        ):
            pass
        self.assertEqual([], list(self.temporary.iterdir()))

    def test_a_tree_is_walked_with_one_entry_stat_each_into_sorted_posix_paths(self) -> None:
        tree = self.root / "tree"
        write_tree(tree, {"b.txt": b"", "a/z.txt": b"", "a/b c/y.txt": b"", "a.txt": b""})
        (tree / "empty").mkdir()
        entry_stats: list[tuple[str, dict[str, object]]] = []
        real_scandir = os.scandir

        class CountedEntry:
            """A listing's entry that records each call of its own stat, which os.lstat and os.stat never see."""

            def __init__(self, entry: os.DirEntry[str]) -> None:
                self.entry, self.name, self.path = entry, entry.name, entry.path

            def stat(self, **options: object) -> os.stat_result:
                entry_stats.append((self.path, options))
                return self.entry.stat(follow_symlinks=False)

        class CountedListing:
            def __init__(self, folder: str) -> None:
                self.listing = real_scandir(folder)

            def __enter__(self) -> list[CountedEntry]:
                return [CountedEntry(entry) for entry in self.listing.__enter__()]

            def __exit__(self, *details: object) -> None:
                self.listing.__exit__(*details)

        with (
            mock.patch.object(os, "lstat", wraps=os.lstat) as lstat,
            mock.patch.object(os, "stat", wraps=os.stat) as stat,
            mock.patch.object(os, "scandir", CountedListing),
        ):
            files = review_canary._tree_files(tree)
        # Each entry is examined by its own DirEntry.stat, without following a link, once: Windows answers it from
        # the listing, and Linux and macOS with one lstat.
        listed = ["a", "a/b c", "a/b c/y.txt", "a/z.txt", "a.txt", "b.txt", "empty"]
        self.assertEqual(
            sorted((str(tree.joinpath(*name.split("/"))), {"follow_symlinks": False}) for name in listed),
            sorted(entry_stats),
        )
        self.assertEqual(
            [
                ("a.txt", tree / "a.txt"),
                ("a/b c/y.txt", tree / "a" / "b c" / "y.txt"),
                ("a/z.txt", tree / "a" / "z.txt"),
                ("b.txt", tree / "b.txt"),
            ],
            files,
        )
        # Path.is_dir may stat the root, with or without follow_symlinks, or ask the platform directly; no entry below
        # it is examined by os.lstat or os.stat.
        self.assertEqual(
            ([tree], []),
            (
                [call.args[0] for call in lstat.call_args_list],
                [call.args[0] for call in stat.call_args_list if call.args[0] != tree],
            ),
            "only the root is examined by its own call",
        )

    def test_an_apple_double_sidecar_beside_its_file_or_folder_is_left_out_and_any_other_dot_underscore_file_kept(
        self,
    ) -> None:
        # Planted as macOS writes them on FAT, exFAT, and SMB volumes, so the walk is held on every platform.
        sidecar = APPLE_DOUBLE + b"Mac OS X        \x00\x02"
        base = {"doc.md": b"old\n", "._doc.md": sidecar}
        head = {
            "doc.md": b"new\n",
            "._doc.md": sidecar,
            "docs/guide.md": b"guide\n",
            "._docs": sidecar,
            "docs/._guide.md": sidecar,
            # Not sidecars: one with no file beside it, one that does not open with the header, one cut short of it,
            # and AppleSingle's magic number.
            "._alone.md": sidecar,
            "kept.md": b"kept\n",
            "._kept.md": b"plain text\n",
            "short.md": b"short\n",
            "._short.md": APPLE_DOUBLE[:7],
            "single.md": b"single\n",
            "._single.md": b"\x00\x05\x16\x00\x00\x02\x00\x00",
        }
        directory = write_fixture(self.root / "fixture", base, head)
        with fixture_change(directory, subprocess_runner) as change:
            listed = {
                commit: git(change.repository, "ls-tree", "-r", "-z", "--name-only", commit).split(b"\0")[:-1]
                for commit in (change.pull["baseRefOid"], change.pull["headRefOid"])
            }
            diff = change.diff
        self.assertEqual(
            {
                change.pull["baseRefOid"]: [b"doc.md"],
                change.pull["headRefOid"]: [
                    b"._alone.md",
                    b"._kept.md",
                    b"._short.md",
                    b"._single.md",
                    b"doc.md",
                    b"docs/guide.md",
                    b"kept.md",
                    b"short.md",
                    b"single.md",
                ],
            },
            listed,
        )
        self.assertNotIn("._doc.md", diff)
        self.assertNotIn("._docs", diff)

    def test_a_ds_store_finder_wrote_is_left_out_of_a_tree_and_any_other_kept(self) -> None:
        # Finder's header, written out rather than taken from ds_store, as Finder writes one into each folder it opens.
        finders = b"\x00\x00\x00\x01Bud1" + b"\x00" * 16
        tree = self.root / "tree"
        write_tree(
            tree,
            {
                "doc.md": b"new\n",
                ".DS_Store": finders,
                "docs/guide.md": b"guide\n",
                "docs/.DS_Store": finders,
                "notes/.DS_Store": b"my own notes, long enough to hold a header\n",
            },
        )
        files = review_canary._tree_files(tree)
        self.assertEqual(["doc.md", "docs/guide.md", "notes/.DS_Store"], [relative for relative, _ in files])

    def test_a_dot_underscore_file_whose_header_cannot_be_read_stays_and_its_read_refuses_the_fixture(self) -> None:
        tree = self.root / "tree"
        write_tree(tree, {"doc.md": b"new\n", "._doc.md": APPLE_DOUBLE, "._alone.md": APPLE_DOUBLE})
        real = Path.open
        opened: list[str] = []

        def refusing(path: Path, *arguments: Any, **keywords: Any) -> Any:
            opened.append(path.name)
            if path.name == "._doc.md":
                raise PermissionError("synthetic refusal")
            return real(path, *arguments, **keywords)

        with mock.patch.object(Path, "open", refusing):
            files = review_canary._tree_files(tree)
        self.assertEqual(["._alone.md", "._doc.md", "doc.md"], [relative for relative, _ in files])
        self.assertEqual(["._doc.md"], opened, "only a dot-underscore file with a file beside it is opened")
        with (
            mock.patch.object(Path, "read_bytes", side_effect=PermissionError("synthetic refusal")),
            self.assertRaisesRegex(FixtureError, r"^Cannot read the fixture file \._alone\.md: synthetic refusal$"),
        ):
            review_canary._blob_stream(files)

    def test_an_invalid_pull_json_is_refused_before_any_repository_exists(self) -> None:
        directory = write_fixture(self.root / "fixture", {"a.txt": b"a\n"}, {"a.txt": b"b\n"}, pull={"number": 1})
        with self.assertRaises(FixtureFieldError) as caught, fixture_change(directory, subprocess_runner):
            pass
        self.assertEqual(
            "fixture-pull must be an object with fields base_ref, head_ref, repository, schema_version, threads, "
            "title, found an object without them",
            str(caught.exception),
        )
        self.assertEqual([], list(self.temporary.iterdir()))


@unittest.skipUnless(sys.platform == "darwin", "only macOS makes and mounts a FAT image without privileges")
class RealSidecarVolumeTests(unittest.TestCase):
    """A fixture written to a real FAT or exFAT volume, attached from a disk image, where macOS writes an AppleDouble
    sidecar beside each file that has an extended attribute."""

    def test_the_sidecars_macos_writes_on_fat_and_exfat_are_never_committed(self) -> None:
        for file_system in ("MS-DOS", "ExFAT"):
            with self.subTest(file_system=file_system), attached_volume(file_system) as mount:
                self._check_volume(mount)

    def _check_volume(self, volume: Path) -> None:
        directory = write_fixture(volume / "fixture", {"doc.md": b"old\n"}, {"doc.md": b"new\n", "docs/a.md": b"a\n"})
        # macOS may already mark a new file with an attribute; one set here makes the sidecar whatever it does.
        for written in ("base/doc.md", "head/doc.md", "head/docs/a.md", "head/docs"):
            attribute = ["xattr", "-w", "org.example.fixture", "1", str(directory / written)]
            subprocess.run(attribute, check=True, capture_output=True, timeout=60)
        self.assertTrue((directory / "head" / "._doc.md").is_file(), "the volume holds the sidecar macOS writes")
        self.assertEqual(APPLE_DOUBLE, (directory / "head" / "._doc.md").read_bytes()[: len(APPLE_DOUBLE)])
        self.assertTrue((directory / "head" / "._docs").is_file(), "and one beside a folder")
        with fixture_change(directory, subprocess_runner) as change:
            listed = [
                git(change.repository, "ls-tree", "-r", "-z", "--name-only", commit).split(b"\0")[:-1]
                for commit in (change.pull["baseRefOid"], change.pull["headRefOid"])
            ]
            diff = change.diff
        self.assertEqual([[b"doc.md"], [b"doc.md", b"docs/a.md"]], listed)
        self.assertNotIn("._", diff)


class PriorRecordTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = resolved_path(temporary.name)
        self.first, self.second, self.third = review_fixture.commit_fixture(self.root / "archive", versions=3)
        self.repository, self.number = review_fixture.REPOSITORY, review_fixture.NUMBER
        self.folder = pull_directory(self.root / "archive", self.repository, self.number)

    def write(self, name: str, value: object) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def refused(self, path: Path) -> str:
        with self.assertRaises(FixtureError) as caught:
            read_prior_records(path)
        self.assertIs(FixtureError, type(caught.exception))
        return str(caught.exception)

    def test_a_first_review_is_read_alone_under_any_name(self) -> None:
        self.assertEqual([self.first], read_prior_records(self.write("kept/prior record.json", self.first)))

    def test_a_later_review_is_read_with_every_version_before_it_from_beside_it(self) -> None:
        self.assertEqual([self.first, self.second], read_prior_records(self.folder / "review-v2.json"))
        self.assertEqual([self.first, self.second, self.third], read_prior_records(self.folder / "review-v3.json"))

    def test_a_later_review_without_an_earlier_version_beside_it_is_refused_naming_the_file(self) -> None:
        alone = self.write("alone/review-v2.json", self.second)
        self.assertEqual(
            f"The prior record {alone} is review version 2, which needs every version before it beside it: "
            f"{alone.with_name('review.json')} is missing",
            self.refused(alone),
        )
        (self.folder / "review-v2.json").unlink()
        last = self.folder / "review-v3.json"
        self.assertIn(f"{last.with_name('review-v2.json')} is missing", self.refused(last))

    def test_an_earlier_version_that_is_not_the_one_followed_is_refused(self) -> None:
        other: Any = copy.deepcopy(self.first)
        other["findings"][0]["severity"] = "SUGGESTION"
        other["review"]["counts"] = review_fixture_counts(other["findings"])
        other["ledger"][0]["severity"] = "SUGGESTION"
        cases: dict[str, tuple[object, str]] = {
            "another pull request": (
                {**self.first, "pull_request": {**self.first["pull_request"], "number": 13}},
                f"reviews {self.repository}#13, not {self.repository}#{self.number}",
            ),
            "another version": (self.second, "is review version 2, not 1"),
            "another review of it": (other, "is not the review version 2 follows"),
            "an invalid one": ({**self.first, "findings": "none"}, "is invalid"),
        }
        for index, (name, (value, message)) in enumerate(cases.items()):
            with self.subTest(name):
                earlier = self.write(f"mixed-{index}/review.json", value)
                reason = self.refused(self.write(f"mixed-{index}/review-v2.json", self.second))
                self.assertIn(str(earlier), reason)
                self.assertIn(message, reason)

    def test_a_later_review_whose_ledger_names_a_finding_no_earlier_one_raised_is_refused(self) -> None:
        bare: Any = copy.deepcopy(self.second)
        bare["ledger"][0]["repeats"] = [{"version": 1, "id": "F009"}]
        first = self.write("broken/review.json", self.first)
        reason = self.refused(self.write("broken/review-v2.json", bare))
        self.assertEqual(
            f"The prior record {first} is not the review version 2 follows: it has no finding F009 as that review's "
            "ledger names it",
            reason,
        )

    def test_an_earlier_version_the_next_one_does_not_continue_is_refused_whatever_the_latest_says(self) -> None:
        # Each record here is valid alone, and the latest's ledger names no finding the swapped one lacks.
        clean_second: Any = copy.deepcopy(self.second)
        clean_second["ledger"], clean_second["prior_dispositions"] = [], []
        judged: Any = copy.deepcopy(self.second)
        for entry, disposition in zip(judged["ledger"], judged["prior_dispositions"], strict=True):
            entry["dispositions"][-1]["disposition"] = disposition["disposition"] = "still_present"
            entry["state"] = "open"
        repeated: Any = copy.deepcopy(self.second)
        repeated["findings"] = [finding for finding in self.third["findings"] if "repeats" in finding]
        repeated["review"]["counts"] = review_fixture_counts(repeated["findings"])
        repeated["ledger"][0]["repeats"] = [{"version": 2, "id": "F001"}]
        cases: dict[str, tuple[list[Any], int]] = {
            "a first review that raised more": ([self.first, clean_second], 1),
            "a second review that raised one again": ([self.first, repeated, self.third], 2),
            "a second review that judged otherwise": ([self.first, judged, self.third], 2),
        }
        for index, (name, (records, swapped)) in enumerate(cases.items()):
            with self.subTest(name):
                written = [
                    self.write(f"swap-{index}/{record_paths(Path(), version)[0]}", record)
                    for version, record in enumerate(records, start=1)
                ]
                named, last = written[swapped - 1], written[-1]
                self.assertIn(
                    f"The prior record {named} is not the review version {swapped + 1} follows", self.refused(last)
                )

    def test_a_fresh_review_or_one_written_before_ledgers_follows_any_version_before_it(self) -> None:
        # A fresh review starts its own ledger, and a record written before ledgers holds none to compare.
        fresh: Any = copy.deepcopy(self.first)
        fresh["review"]["version"] = 2
        for entry in fresh["ledger"]:
            entry["version"] = entry["judged_in"] = 2
        old: Any = copy.deepcopy(self.second)
        del old["ledger"]
        old["schema_version"] = 2
        older: Any = copy.deepcopy(self.first)
        del older["ledger"]
        older["schema_version"] = 2
        cases = (("fresh", self.first, fresh), ("old", self.first, old), ("older", older, self.second))
        for name, earlier, later in cases:
            with self.subTest(name):
                self.write(f"{name}/review.json", earlier)
                read = read_prior_records(self.write(f"{name}/review-v2.json", later))
                self.assertEqual([1, 2], [record["review"]["version"] for record in read])

        # Without a ledger of its own, its findings are still held to what the latest ledger says it raised.
        eased: Any = copy.deepcopy(older)
        eased["findings"][0]["severity"] = "SUGGESTION"
        eased["review"]["counts"] = review_fixture_counts(eased["findings"])
        dropped: Any = copy.deepcopy(older)
        dropped["findings"].pop()
        dropped["review"]["counts"] = review_fixture_counts(dropped["findings"])
        for name, earlier, gone in (("eased", eased, "F001"), ("dropped", dropped, "F002")):
            with self.subTest(name):
                self.write(f"{name}/review.json", earlier)
                self.assertIn(
                    f"it has no finding {gone} as that review's ledger names it",
                    self.refused(self.write(f"{name}/review-v2.json", self.second)),
                )

    def test_a_record_that_cannot_be_read_is_refused_with_its_reason(self) -> None:
        large = self.root / "large.json"
        large.write_bytes(b" " * (JSON_MAXIMUM_BYTES + 1))
        torn = self.root / "torn.json"
        torn.write_text("{", encoding="utf-8")
        folder = self.root / "folder.json"
        folder.mkdir()
        cases = {
            large: f"exceeds {JSON_MAXIMUM_BYTES} bytes",
            torn: "torn.json",
            folder: "folder.json",
            self.root / "gone.json": "gone.json",
            self.write("list.json", []): "is invalid: record must be",
            self.write("newer.json", {**self.first, "schema_version": 99}): (
                "has record format version 99, which this version of the review does not read; it reads 1 to 5"
            ),
            self.write("unversioned.json", {**self.first, "schema_version": "5"}): "is invalid",
            self.write("unnamed.json", {**self.first, "repository": "bad"}): (
                f"The prior record {self.root / 'unnamed.json'} is invalid: Invalid repository identity: 'bad'"
            ),
        }
        for path, message in cases.items():
            with self.subTest(path.name):
                self.assertIn(message, self.refused(path))

    def test_records_written_for_a_run_are_read_back_as_they_were(self) -> None:
        records = [self.first, self.second]
        latest = write_prior_records(self.root / "run" / "prior", records)
        self.assertEqual("review-v2.json", latest.name)
        self.assertEqual(records, read_prior_records(latest))

    def test_a_prior_fixture_with_a_short_artifact_hash_is_refused_with_its_reason(self) -> None:
        for field in ("payload_sha256", "markdown_sha256"):
            with self.subTest(field=field):
                record: Any = copy.deepcopy(self.first)
                record["artifacts"][field] = "a" * 40
                path = self.write(f"{field}.json", record)
                self.assertEqual(
                    f"The prior record {path} is invalid: record.artifacts.{field} must be a lowercase hexadecimal "
                    "digest of 64 characters, found a string of 40 characters",
                    self.refused(path),
                )

    def test_a_record_of_another_pull_request_is_refused_naming_both(self) -> None:
        require_prior_of([self.first, self.second], repository=self.repository, number=self.number)
        for repository, number, message in (
            ("example/two", self.number, "reviews example/one#12, not example/two#12"),
            (self.repository, 13, "reviews example/one#12, not example/one#13"),
        ):
            with self.subTest(message), self.assertRaisesRegex(FixtureError, message):
                require_prior_of([self.first], repository=repository, number=number)


class GitLabelTests(unittest.TestCase):
    def test_a_failed_fixture_git_call_is_named_by_its_subcommand_behind_git_s_options(self) -> None:
        def run(command: Sequence[str], timeout: float) -> git_client.GitResult:
            return git_client.GitResult(1, "", "fatal: no\n")

        repository = review_canary._Repository(Path("r"), run)
        with self.assertRaisesRegex(FixtureError, r"^git write-tree failed for the fixture: fatal: no$"):
            repository.git("-c", "a=b", "write-tree")

    def test_a_failed_fixture_git_call_s_long_stderr_is_its_reason_on_one_line_cut_after_500_characters(self) -> None:
        def run(command: Sequence[str], timeout: float) -> git_client.GitResult:
            return git_client.GitResult(1, "", LONG_OUTPUT)

        repository = review_canary._Repository(Path("r"), run)
        with self.assertRaises(FixtureError) as raised:
            repository.git("write-tree")
        self.assertEqual(f"git write-tree failed for the fixture: {CUT_REASON}", str(raised.exception))
