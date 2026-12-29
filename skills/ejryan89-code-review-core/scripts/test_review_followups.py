from __future__ import annotations

import contextlib
import io
import json
import os
import re
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from collections.abc import Callable, Sequence
from datetime import date
from pathlib import Path
from typing import Any, ClassVar, cast, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import file_presence
import github_client
import review_batches
import review_github
import review_operation
import review_pipeline
import review_run
import review_runtime
import skill_roots
from github_client import CommandResult, GitHubError
from review_config import (
    ConfigurationError,
    ConfigurationFieldError,
    resolve_repositories,
    selected_repository_set,
    validate_config,
)
from review_io import FileUnreadable, PersistenceError
from review_records import ReviewRecord
from review_runtime import RequestCoverage, RuntimeContractError, RuntimeContractFieldError
from review_state import StateError
from skill_roots import sibling_scripts
from test_file_lock import writers_opened
from test_private_folder import judged_folder_calls, recording_temporary_folders
from test_review_archive import unlistable, unstatable
from test_review_config_validation import native
from test_review_runtime import CUT_REASON, LONG_OUTPUT

SCRIPT_DIRECTORY = Path(__file__).resolve().parent

HEAD = "c" * 40
# `printf 'a\n' | git hash-object --stdin`: the blob id of a file holding "a" and a newline.
A_TXT_BLOB = "78981922613b2afb6025042ff6bd878ac1994e85"
# `printf 'bad\n' | git hash-object --stdin`
BAD_BLOB = "67be85f1274474029aad8a75b823592324305aa4"
NOT_HEX = "a string with a character that is not a lowercase hexadecimal digit"


def field_pattern(path: str, expected: str, found: str) -> str:
    """The whole message a field of the wrong kind raises, built from literal kinds rather than the reader's own."""
    return f"^{re.escape(f'{path} must be {expected}, found {found}')}$"


def tarball(members: dict[str, bytes], *, prefix: str = "owner-repo-ccc/") -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, data in members.items():
            info = tarfile.TarInfo(prefix + name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def writing(data: bytes) -> Callable[[str, str, Path], None]:
    """A tarball fetcher that writes the data to its target, whatever repository and commit it is asked for."""

    def fetch(repository: str, commit: str, target: Path) -> None:
        target.write_bytes(data)

    return fetch


def serving(stdout: str) -> Callable[[Sequence[str]], CommandResult]:
    """A gh runner that answers every command with `stdout`."""
    return lambda _arguments: CommandResult(0, stdout, "")


class GitHubSnapshotTests(unittest.TestCase):
    def snapshot(
        self, members: dict[str, bytes], changed: tuple[str, ...] = (), exclude: tuple[str, ...] = ()
    ) -> tuple[Path, dict[str, Any]]:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        destination = Path(temporary.name).resolve() / "source"
        data = tarball(members)
        metadata = review_runtime.materialize_source_snapshot_from_github(
            "owner/repo",
            HEAD,
            destination,
            fetcher=writing(data),
            changed_paths=changed,
            exclude=exclude,
        )
        return destination, metadata

    def test_the_archive_is_fetched_into_the_temporary_directory_private_folder_judged(self) -> None:
        # The archive is read back and extracted into the snapshot reviewers trust, so it lies only where no other
        # account can swap it between the fetch and the extraction.
        with recording_temporary_folders() as calls:
            destination, _ = self.snapshot({"src/A.cs": b"class A {}\n"})
        self.assertEqual(b"class A {}\n", (destination / "src" / "A.cs").read_bytes())
        judged = judged_folder_calls(calls, "code-review-source-")
        self.assertTrue(judged, "no archive folder was made")
        self.assertTrue(all(judged), calls)

    def test_tarball_snapshot_leaves_out_configured_paths_and_a_changed_one_is_unavailable(self) -> None:
        destination, metadata = self.snapshot(
            {
                "src/A.cs": b"class A {}\n",
                "src/Strings.resx": b"<root/>\n",
                "src/Form1.Designer.cs": b"partial class Form1 {}\n",
                "Reports/Monthly/summary.rdlc": b"<Report/>\n",
                "CLAUDE.md": b"instructions",
            },
            changed=("src/Form1.Designer.cs", "src/A.cs"),
            exclude=("**/*.RESX", "**/*.designer.cs", "Reports/**", "CLAUDE.md"),
        )
        self.assertEqual(
            {
                "src/Strings.resx": "configured",
                "src/Form1.Designer.cs": "configured",
                "Reports/Monthly/summary.rdlc": "configured",
                "CLAUDE.md": "agent-instruction",  # its own reason comes first
            },
            metadata["excluded_paths"],
        )
        self.assertEqual(["src/A.cs"], list(metadata["source_hashes"]))
        self.assertEqual(
            sorted([review_runtime.SOURCE_SNAPSHOT_MANIFEST, "src/A.cs"]),
            sorted(path.relative_to(destination).as_posix() for path in destination.rglob("*") if path.is_file()),
        )
        review_runtime.verify_source_snapshot(destination, expected_repository="owner/repo", expected_commit=HEAD)
        # The changed file the maintainer's exclusion matches still makes the review incomplete; the other does not.
        diff = destination.parent / "diff.patch"
        diff.write_text(
            "".join(
                f"diff --git a/{path} b/{path}\nindex 1111111..2222222 100644\n--- a/{path}\n+++ b/{path}\n"
                "@@ -1 +1 @@\n-old\n+new\n"
                for path in ("src/A.cs", "src/Form1.Designer.cs")
            ),
            encoding="utf-8",
        )
        self.assertEqual(
            ["src/Form1.Designer.cs"], review_runtime.review_coverage(diff, metadata)["unavailable_sources"]
        )

    def test_tarball_snapshot_strips_top_folder_and_records_exclusions(self) -> None:
        big = b"x" * (review_runtime.MAX_SOURCE_FILE_BYTES + 1)
        destination, metadata = self.snapshot(
            {
                "src/A.cs": b"class A {}\n",
                "img.png": b"\x89PNG\0",
                "C:../escape.txt": b"x",
                "data/a:b.txt": b"x",
                "CLAUDE.md": b"instructions",
                "db/Changed.sql": big,
                "db/Context.sql": big,
            },
            changed=("db/Changed.sql",),
        )
        self.assertTrue((destination / "src/A.cs").is_file())
        self.assertTrue((destination / "db/Changed.sql").is_file())
        excluded = metadata["excluded_paths"]
        self.assertEqual("binary", excluded["img.png"])
        self.assertEqual("unsafe-path", excluded["C:../escape.txt"])
        self.assertEqual("unsafe-path", excluded["data/a:b.txt"])
        self.assertEqual("agent-instruction", excluded["CLAUDE.md"])
        self.assertEqual("file-size-limit", excluded["db/Context.sql"])
        self.assertEqual([], list(destination.parent.rglob("escape.txt")))
        review_runtime.verify_source_snapshot(destination, expected_repository="owner/repo", expected_commit=HEAD)

    def test_tarball_snapshot_excludes_a_symbolic_link_and_a_fifo(self) -> None:
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
            for name, kind, link in (
                ("node_modules", tarfile.SYMTYPE, "/opt/runtime/node_modules"),
                ("run/pipe", tarfile.FIFOTYPE, ""),
                ("src/Hard.cs", tarfile.LNKTYPE, "src/A.cs"),
                ("dev/tty", tarfile.CHRTYPE, ""),
            ):
                info = tarfile.TarInfo("owner-repo-ccc/" + name)
                info.type, info.linkname = kind, link
                archive.addfile(info)
            info = tarfile.TarInfo("owner-repo-ccc/src/A.cs")
            info.size = 11
            archive.addfile(info, io.BytesIO(b"class A {}\n"))
        data = buffer.getvalue()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        destination = Path(temporary.name).resolve() / "source"
        metadata = review_runtime.materialize_source_snapshot_from_github(
            "owner/repo",
            HEAD,
            destination,
            fetcher=writing(data),
            changed_paths=("node_modules",),
        )
        self.assertEqual(
            {
                "node_modules": "symbolic-link",
                "run/pipe": "non-regular",
                "src/Hard.cs": "non-regular",
                "dev/tty": "non-regular",
            },
            metadata["excluded_paths"],
        )
        self.assertFalse((destination / "node_modules").exists())
        self.assertFalse((destination / "run").exists())
        self.assertTrue((destination / "src" / "A.cs").is_file())

    def test_an_undecodable_name_is_an_unsafe_path(self) -> None:
        # tarfile keeps each undecodable byte as a lone surrogate; the manifest names it with U+FFFD, as the diff does.
        destination, metadata = self.snapshot({"src/bad\udce2\udc82.py": b"bad\n", "src/ok.py": b"ok\n"})
        self.assertEqual({"src/bad\ufffd\ufffd.py": "unsafe-path"}, metadata["excluded_paths"])
        self.assertEqual(["ok.py"], [path.name for path in (destination / "src").iterdir()])
        review_runtime.verify_source_snapshot(destination, expected_repository="owner/repo", expected_commit=HEAD)

    def test_case_collisions_keep_the_first_spelling_and_exclude_the_rest(self) -> None:
        # In the archive's order, each later spelling of a file, or of a folder on its way, is never written.
        destination, metadata = self.snapshot(
            {"src/A.cs": b"one\n", "SRC/a.cs": b"two\n", "SRC/B.cs": b"three\n", "src/a.CS": b"four\n"}
        )
        self.assertEqual(
            dict.fromkeys(["SRC/a.cs", "SRC/B.cs", "src/a.CS"], "name-collision"), metadata["excluded_paths"]
        )
        self.assertEqual(["src/A.cs"], sorted(metadata["source_hashes"]))
        self.assertEqual(b"one\n", (destination / "src" / "A.cs").read_bytes())

    def test_fetch_failure_leaves_no_destination(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "source"

            def failing(repository: str, commit: str, target: Path) -> None:
                raise RuntimeContractError("boom")

            with self.assertRaisesRegex(RuntimeContractError, "boom"):
                review_runtime.materialize_source_snapshot_from_github("owner/repo", HEAD, destination, fetcher=failing)
            self.assertFalse(destination.exists())

    def test_a_tarball_download_s_long_reason_is_given_on_one_line_cut_after_500_characters(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            downloader = ScriptedDownloader([CommandResult(1, "", LONG_OUTPUT)], content=tarball({"a.txt": b"a\n"}))
            github = github_client.GitHubClient(serving("{}"), sleeper=lambda seconds: None, downloader=downloader)
            with self.assertRaises(RuntimeContractError) as raised:
                review_runtime.github_tarball_fetcher("owner/repo", HEAD, Path(temporary) / "source.tar.gz", github)
        self.assertEqual(f"Cannot download owner/repo@{HEAD}: {CUT_REASON}", str(raised.exception))

    def test_tarball_download_failures_are_contract_errors_and_rate_limits_are_retried(self) -> None:
        limited = CommandResult(1, "", "gh: API rate limit exceeded (HTTP 403)")
        cases: dict[str, list[CommandResult | GitHubError]] = {
            "missing gh": [GitHubError(github_client.MISSING_CLI, kind="prerequisite")],
            "not found": [CommandResult(1, "", "gh: Not Found (HTTP 404)")],
            "rate limit, then a tarball": [limited, CommandResult(0, "", "")],
        }
        tree = {
            "sha": HEAD,
            "truncated": False,
            "tree": [{"path": "a.txt", "mode": "100644", "type": "blob", "sha": A_TXT_BLOB}],
        }
        for case, answers in cases.items():
            with self.subTest(case=case), tempfile.TemporaryDirectory() as temporary:
                downloader = ScriptedDownloader(answers, content=tarball({"a.txt": b"a\n"}))
                waits: list[float] = []
                github = github_client.GitHubClient(
                    serving(json.dumps(tree)), sleeper=waits.append, downloader=downloader
                )
                target = Path(temporary) / "source.tar.gz"
                if case.startswith("rate limit"):
                    review_runtime.github_tarball_fetcher("owner/repo", HEAD, target, github)
                    self.assertEqual([5.0], waits)
                else:
                    with self.assertRaisesRegex(RuntimeContractError, f"Cannot download owner/repo@{HEAD}") as context:
                        review_runtime.github_tarball_fetcher("owner/repo", HEAD, target, github)
                    self.assertIn("install GitHub CLI" if case == "missing gh" else "Not Found", str(context.exception))
                    self.assertEqual([], waits)
                self.assertEqual(["gh", "api", f"repos/owner/repo/tarball/{HEAD}"], downloader.calls[0])


class ScriptedDownloader:
    """Stands in for gh writing a tarball: each call takes the next answer, raising it if it is an error."""

    def __init__(self, answers: list[CommandResult | GitHubError], *, content: bytes = b"archive") -> None:
        self.answers = list(answers)
        self.content = content
        self.calls: list[list[str]] = []

    def __call__(self, arguments: Sequence[str], target: Path) -> CommandResult:
        self.calls.append(list(arguments))
        answer = self.answers.pop(0)
        if isinstance(answer, GitHubError):
            raise answer
        target.write_bytes(self.content if answer.returncode == 0 else b"partial")
        return answer


class GitHubTarballVerificationTests(unittest.TestCase):
    """GitHub builds its tarball with `git archive`, which honours the commit's .gitattributes, so the fetcher checks
    the tarball against the commit's tree and refuses any file it left out or rewrote."""

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.checkout = self.root / "checkout"
        self.checkout.mkdir()
        self.git("init", "-b", "main")
        self.git("config", "core.autocrlf", "false")

    def git(self, *arguments: str, data: bytes = b"") -> bytes:
        result = subprocess.run(
            ["git", "-C", str(self.checkout), *arguments], input=data, capture_output=True, check=False
        )
        if result.returncode != 0:
            raise AssertionError(result.stderr.decode("utf-8", "replace"))
        return result.stdout

    def commit(self, files: dict[str, bytes], links: dict[str, bytes] | None = None) -> str:
        for name, content in files.items():
            target = self.checkout / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        self.git("add", ".")
        for name, link_target in (links or {}).items():
            blob = self.git("hash-object", "-w", "--stdin", data=link_target).decode("ascii").strip()
            self.git("update-index", "--add", "--cacheinfo", f"120000,{blob},{name}")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "fixture")
        return self.git("rev-parse", "HEAD").decode("ascii").strip()

    def tree(self, commit: str) -> dict[str, Any]:
        """The commit's tree as GitHub's trees API lists it with `recursive=1`, folders included."""
        entries = []
        for record in self.git("ls-tree", "-r", "-t", "-z", commit).split(b"\0"):
            if record:
                meta, path = record.split(b"\t", 1)
                mode, kind, sha = meta.decode("ascii").split()
                entries.append({"path": path.decode("utf-8"), "mode": mode, "type": kind, "sha": sha})
        return {"sha": commit, "truncated": False, "tree": entries}

    def client(
        self, commit: str, *, archive: Sequence[str] = (), tree: Any = None, data: bytes | None = None
    ) -> tuple[github_client.GitHubClient, list[list[str]]]:
        """A GitHub client whose tarball is `git archive` of the commit (with `archive` options before it) or `data`,
        and whose trees API answers with `tree`, the commit's own tree by default."""
        if data is None:
            data = self.git(*archive, "archive", "--format=tar.gz", "--prefix=owner-repo-ccc/", commit)
        listing = json.dumps(self.tree(commit) if tree is None else tree)
        commands: list[list[str]] = []

        def runner(arguments: Sequence[str]) -> CommandResult:
            commands.append(list(arguments))
            return CommandResult(0, listing, "")

        downloader = ScriptedDownloader([CommandResult(0, "", "")], content=data)
        return github_client.GitHubClient(runner, sleeper=lambda _seconds: None, downloader=downloader), commands

    def test_a_tarball_of_the_exact_tree_is_snapshotted(self) -> None:
        head = self.commit({"src/A.cs": b"class A {}\r\n", "run.sh": b"echo run\n"}, links={"tools/cache": b"/opt"})
        github, commands = self.client(head)
        destination = self.root / "source"
        metadata = review_runtime.materialize_source_snapshot_from_github(
            "owner/repo",
            head,
            destination,
            fetcher=lambda repository, commit, target: review_runtime.github_tarball_fetcher(
                repository, commit, target, github
            ),
        )
        self.assertEqual([["gh", "api", f"repos/owner/repo/git/trees/{head}?recursive=1"]], commands)
        self.assertEqual(b"class A {}\r\n", (destination / "src" / "A.cs").read_bytes())
        self.assertEqual(["run.sh", "src/A.cs"], sorted(metadata["source_hashes"]))
        self.assertEqual({"tools/cache": "symbolic-link"}, metadata["excluded_paths"])

    def test_a_file_the_attributes_dropped_or_rewrote_fails_closed(self) -> None:
        head = self.commit(
            {
                ".gitattributes": b"hidden.py export-ignore\nstamp.py export-subst\n",
                "hidden.py": b"print('hidden')\n",
                "stamp.py": b"VERSION = '$Format:%H$'\n",
                "plain.txt": b"plain\n",
            }
        )
        cases = {
            "attributes": ((), ['"hidden.py"', '"stamp.py"'], ['"plain.txt"']),
            "line endings": (("-c", "core.autocrlf=true"), ['"plain.txt"'], []),
        }
        for case, (archive, named, unnamed) in cases.items():
            github, _ = self.client(head, archive=archive)
            with (
                self.subTest(case=case),
                self.assertRaisesRegex(RuntimeContractError, "is not the commit's exact tree") as context,
            ):
                review_runtime.github_tarball_fetcher("owner/repo", head, self.root / f"{case}.tar.gz", github)
            message = str(context.exception)
            self.assertIn("checkout_path", message)
            for path in named:
                self.assertIn(path, message)
            for path in unnamed:
                self.assertNotIn(path, message)

    def test_a_listing_that_is_truncated_malformed_or_short_fails_closed(self) -> None:
        head = self.commit({"a.txt": b"a\n"})
        cases: dict[str, tuple[Any, str]] = {
            "truncated": ({**self.tree(head), "truncated": True}, "truncated"),
            "a file the tarball holds is missing": ({"truncated": False, "tree": []}, '"a.txt"'),
        }
        for case, (tree, message) in cases.items():
            github, _ = self.client(head, tree=tree)
            with self.subTest(case=case), self.assertRaisesRegex(RuntimeContractError, message):
                review_runtime.github_tarball_fetcher("owner/repo", head, self.root / "source.tar.gz", github)

    def test_a_listing_field_of_the_wrong_kind_fails_closed_naming_it(self) -> None:
        head = self.commit({"a.txt": b"a\n"})
        blob = {"path": "a.txt", "mode": "100644", "type": "blob", "sha": A_TXT_BLOB}

        def listing(**fields: Any) -> dict[str, Any]:
            return {"truncated": False, "tree": [{**blob, **fields}]}

        object_id = "a lowercase hexadecimal digest of 40 or 64 characters"
        entry = "tree listing.tree[0]"
        cases: tuple[tuple[Any, str, str, str], ...] = (
            ([], "tree listing", "an object", "an array"),
            ({"truncated": False, "tree": {}}, "tree listing.tree", "an array", "an object"),
            ({"truncated": False, "tree": ["a.txt"]}, entry, "an object", 'string "a.txt"'),
            (listing(type="file"), f"{entry}.type", 'one of "blob", "tree", "commit"', 'string "file"'),
            (listing(type=None), f"{entry}.type", 'one of "blob", "tree", "commit"', "null"),
            (listing(path=7), f"{entry}.path", "a non-empty string", "integer 7"),
            (listing(path=""), f"{entry}.path", "a non-empty string", "an empty string"),
            (listing(mode=100644), f"{entry}.mode", "a string", "integer 100644"),
            ({"truncated": False, "tree": [{"path": "a.txt", "type": "blob"}]}, f"{entry}.mode", "a string", "null"),
            (listing(sha=None), f"{entry}.sha", object_id, "null"),
            (listing(sha=A_TXT_BLOB.upper()), f"{entry}.sha", object_id, NOT_HEX),
            (listing(sha=A_TXT_BLOB[:39]), f"{entry}.sha", object_id, "a string of 39 characters"),
        )
        for tree, path, expected, found in cases:
            github, _ = self.client(head, tree=tree)
            field = f"{path} must be {expected}, found {found}"
            with (
                self.subTest(path=path, found=found),
                self.assertRaisesRegex(RuntimeContractError, re.escape(f" cannot be checked: {field}; ")) as context,
            ):
                review_runtime.github_tarball_fetcher("owner/repo", head, self.root / "source.tar.gz", github)
            self.assertIsInstance(context.exception.__cause__, RuntimeContractFieldError)
            self.assertEqual(field, str(context.exception.__cause__))

    def test_an_undecodable_name_matches_the_listing_that_replaces_its_bytes(self) -> None:
        # GitHub's listing cannot carry the bytes; one U+FFFD each is what the tarball's name is compared as.
        tree = {
            "truncated": False,
            "tree": [{"path": "bad\ufffd\ufffd.py", "mode": "100644", "type": "blob", "sha": BAD_BLOB}],
        }
        github, _ = self.client(HEAD, tree=tree, data=tarball({"bad\udce2\udc82.py": b"bad\n"}))
        review_runtime.github_tarball_fetcher("owner/repo", HEAD, self.root / "source.tar.gz", github)


class ConfigOperationSetTests(unittest.TestCase):
    def config(self, **extra: object) -> dict[str, Any]:
        generic = {"reviewer": {"id": "generic", "protocol_version": 1, "scope": "generic"}, "checkout_path": None}
        value = {
            "schema_version": 1,
            "default_repository_set": "primary",
            "repository_sets": {"primary": ["owner/one"], "tracked": ["owner/one", "owner/two"]},
            "repositories": {"owner/one": generic, "owner/two": generic},
            "archive_root": native("C:/A"),
            "summary_root": native("C:/S"),
            "dashboard_file": native("C:/D.md"),
        }
        value.update(extra)
        return validate_config(value)

    def test_operation_set_overrides_default_but_not_explicit_choices(self) -> None:
        config = self.config(operation_repository_sets={"update-pr-dashboard": "tracked"})
        self.assertEqual(["owner/one", "owner/two"], resolve_repositories(config, operation="update-pr-dashboard"))
        self.assertEqual(["owner/one"], resolve_repositories(config, operation="review-prs"))
        self.assertEqual(
            ["owner/one"], resolve_repositories(config, operation="update-pr-dashboard", repository_set="primary")
        )
        self.assertEqual(
            ["owner/two"], resolve_repositories(config, explicit=["owner/two"], operation="update-pr-dashboard")
        )
        self.assertEqual("tracked", selected_repository_set(config, operation="update-pr-dashboard"))
        self.assertEqual("primary", selected_repository_set(config, operation="review-insights"))
        self.assertEqual("tracked", selected_repository_set(config, repository_set="tracked", operation="review-prs"))

    def test_invalid_operation_sets_are_rejected(self) -> None:
        with self.assertRaisesRegex(
            ConfigurationFieldError,
            field_pattern(
                "config.operation_repository_sets", "an object of known fields", 'unknown field "review-everything"'
            ),
        ):
            self.config(operation_repository_sets={"review-everything": "tracked"})
        with self.assertRaisesRegex(ConfigurationError, "existing set"):
            self.config(operation_repository_sets={"review-prs": "missing"})


class ReviewedHeadTests(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.directory = self.root / "owner" / "repo" / "pulls" / "5"
        self.directory.mkdir(parents=True)

    @override
    def tearDown(self) -> None:
        self.temporary.cleanup()

    def write_legacy(self, **overrides: object) -> None:
        value = {
            "schema_version": 1,
            "kind": "legacy-review-index",
            "repository": "owner/repo",
            "pull_number": 5,
            "reviewed_at": "2026-01-01T00:00:00+00:00",
            "reviewed_head_sha": "a" * 40,
            "verdict": "APPROVED",
            "source_sha256": "0" * 64,
            "source_path": "C:/legacy/review-5.md",
            "source_file_sha256": "0" * 64,
        }
        value.update(overrides)
        (self.directory / "legacy-review.json").write_text(json.dumps(value), encoding="utf-8")

    def test_legacy_index_counts_as_reviewed(self) -> None:
        self.assertIsNone(review_operation.reviewed_head(self.root, "owner/repo", 5))
        self.write_legacy()
        self.assertEqual(
            {
                "head_sha": "a" * 40,
                "base_sha": None,
                "source": "legacy",
                "version": None,
                "incomplete": False,
                "verdict": "APPROVED",
                "counts": None,
                "ledger": None,
                "report": None,
            },
            review_operation.reviewed_head(self.root, "owner/repo", 5),
        )
        self.assertEqual(
            {5: review_operation.ReviewedCommits("a" * 40, None)},
            review_operation.latest_reviewed_commits(self.root, "owner/repo", [5, 6]),
        )

    def test_legacy_counts_and_report_come_from_the_migrated_report(self) -> None:
        self.write_legacy()
        (self.directory / "legacy-review.md").write_text(
            "<summary><strong>MUST FIX (1)</strong></summary>\n<summary><strong>SUGGESTIONS (3)</strong></summary>\n",
            encoding="utf-8",
        )
        reviewed = review_operation.reviewed_head(self.root, "owner/repo", 5)
        if reviewed is None:
            self.fail("the migrated legacy review is the reviewed head")
        self.assertEqual({"MUST_FIX": 1, "SHOULD_FIX": 0, "SUGGESTION": 3}, reviewed["counts"])
        # Its findings were never converted, so it cannot say how many were addressed.
        self.assertEqual(
            {
                "open": {"MUST_FIX": 1, "SHOULD_FIX": 0, "SUGGESTION": 3},
                "addressed": None,
                "since": None,
                "version": None,
            },
            reviewed["ledger"],
        )
        self.assertEqual(str(self.directory / "legacy-review.md"), reviewed["report"])

    def test_a_legacy_report_it_cannot_read_is_neither_counted_nor_linked(self) -> None:
        self.write_legacy()
        report = self.directory / "legacy-review.md"
        heading = "<summary><strong>MUST FIX ({})</strong></summary>\n"
        read_text = Path.read_text

        def refused(path: Path, *args: Any, **kwargs: Any) -> str:
            if path == report:
                raise PermissionError(13, "Permission denied", str(path))
            return read_text(path, *args, **kwargs)

        for name, content, reader in (
            ("a count past the digit limit", heading.format("1" + "0" * 5000), read_text),
            ("a read refused", heading.format(1), refused),
        ):
            with self.subTest(name), mock.patch.object(Path, "read_text", reader):
                report.write_text(content, encoding="utf-8")
                reviewed = review_operation.reviewed_head(self.root, "owner/repo", 5)
                if reviewed is None:
                    self.fail("the legacy review still counts as reviewed")
                self.assertEqual((None, None, None), (reviewed["counts"], reviewed["ledger"], reviewed["report"]))

    def test_a_legacy_index_it_cannot_stat_or_read_is_refused_naming_it_never_read_as_unreviewed(self) -> None:
        # Read as no index, the pull request would be offered for review again over a review it may hold.
        self.write_legacy()
        path = self.directory / "legacy-review.json"
        real_open = Path.open

        def refused(candidate: Path, *args: Any, **kwargs: Any) -> Any:
            if candidate == path:
                raise PermissionError(13, "Permission denied", str(candidate))
            return real_open(candidate, *args, **kwargs)

        reason = f"Cannot read valid JSON from {path}: [Errno 13] Permission denied: {str(path)!r}"
        failures: tuple[tuple[str, Callable[[], contextlib.AbstractContextManager[object]]], ...] = (
            ("a stat refused", lambda: unstatable(path)),
            ("a read refused", lambda: mock.patch.object(Path, "open", refused)),
        )
        readers: dict[str, Callable[[], object]] = {
            "legacy_index": lambda: review_operation.legacy_index(self.root, "owner/repo", 5),
            "reviewed_head": lambda: review_operation.reviewed_head(self.root, "owner/repo", 5),
            "latest_reviewed_commits": lambda: review_operation.latest_reviewed_commits(self.root, "owner/repo", [5]),
        }
        for name, failure in failures:
            for reader, read in readers.items():
                with self.subTest(name, reader=reader), failure(), self.assertRaises(FileUnreadable) as caught:
                    read()
                self.assertEqual(reason, str(caught.exception))
        path.unlink()
        self.assertIsNone(review_operation.legacy_index(self.root, "owner/repo", 5), "an index not there is absent")

    @unittest.skipIf(sys.platform == "win32", "Windows has no FIFO a folder can hold")
    def test_a_fifo_in_the_legacy_report_s_place_is_unreadable_before_anything_opens_it(self) -> None:
        # read_text() on a FIFO with no writer blocked the dashboard's count; its kind is judged before the open.
        report = self.directory / "legacy-review.md"
        self.directory.mkdir(parents=True, exist_ok=True)
        os.mkfifo(report)  # type: ignore[attr-defined, unused-ignore]  # POSIX only: Windows has no os.mkfifo
        with writers_opened(report) as opened:
            self.assertIsNone(review_operation.legacy_counts(report))
        self.assertEqual([], opened)

    def test_a_legacy_count_past_the_digit_limit_or_in_other_digits_makes_the_report_unreadable(self) -> None:
        report = self.directory / "counted.md"
        self.directory.mkdir(parents=True, exist_ok=True)
        heading = "<summary><strong>MUST FIX ({})</strong></summary>\n"
        report.write_text(heading.format(2) + heading.format(5), encoding="utf-8")
        self.assertEqual({"MUST_FIX": 7, "SHOULD_FIX": 0, "SUGGESTION": 0}, review_operation.legacy_counts(report))
        # An Arabic-Indic three, which the pattern's `\d` admits and int() reads, and a count past the digit limit.
        for count in (chr(0x0663), "1" + "0" * 5000):
            with self.subTest(count=count[:4]):
                report.write_text(heading.format(1) + heading.format(count), encoding="utf-8")
                self.assertIsNone(review_operation.legacy_counts(report))

    def test_invalid_legacy_index_is_treated_as_unreviewed(self) -> None:
        for overrides in (
            {"pull_number": 6},
            {"repository": "owner/other"},
            {"reviewed_head_sha": "zz"},
            {"extra": 1},
            {"schema_version": True},
            {"schema_version": 1.0},
        ):
            with self.subTest(overrides=overrides):
                self.write_legacy(**overrides)
                self.assertIsNone(review_operation.reviewed_head(self.root, "owner/repo", 5))

    def test_a_legacy_index_field_of_the_wrong_kind_is_absent(self) -> None:
        path = self.directory / "legacy-review.json"
        for name, overrides in (
            ("schema_version a string", {"schema_version": "1"}),
            ("schema_version a boolean", {"schema_version": True}),
            ("schema_version null", {"schema_version": None}),
            ("kind an integer", {"kind": 1}),
            ("kind an array", {"kind": ["legacy-review-index"]}),
            ("kind another value", {"kind": "review-index"}),
            ("repository an integer", {"repository": 5}),
            ("repository empty", {"repository": ""}),
            ("repository an object", {"repository": {"owner": "owner"}}),
            ("pull_number a string", {"pull_number": "5"}),
            ("pull_number a float", {"pull_number": 5.0}),
            ("pull_number a boolean", {"pull_number": True}),
            ("reviewed_head_sha an integer", {"reviewed_head_sha": 5}),
            ("reviewed_head_sha uppercase", {"reviewed_head_sha": "A" * 40}),
            ("reviewed_head_sha short", {"reviewed_head_sha": "a" * 39}),
            ("verdict an array", {"verdict": ["APPROVED"]}),
        ):
            with self.subTest(name):
                self.write_legacy(**overrides)
                self.assertIsNone(review_operation.legacy_index(self.root, "owner/repo", 5))
                self.assertIsNone(review_operation.reviewed_head(self.root, "owner/repo", 5))
        for name, content in (("an array", "[]"), ("a string", '"legacy"'), ("null", "null"), ("an integer", "5")):
            with self.subTest(name):
                path.write_text(content, encoding="utf-8")
                self.assertIsNone(review_operation.legacy_index(self.root, "owner/repo", 5))
        self.write_legacy()
        value = json.loads(path.read_text(encoding="utf-8"))
        del value["reviewed_head_sha"]
        path.write_text(json.dumps(value), encoding="utf-8")
        self.assertIsNone(review_operation.legacy_index(self.root, "owner/repo", 5), "a missing field")

    def test_a_non_string_or_missing_legacy_verdict_is_absent(self) -> None:
        verdicts: tuple[object, ...] = (None, True, 7, 0.5, [], {})
        for overrides in ({}, *({"verdict": value} for value in verdicts)):
            with self.subTest(overrides=overrides):
                self.write_legacy()
                path = self.directory / "legacy-review.json"
                value = json.loads(path.read_text(encoding="utf-8"))
                value.pop("verdict")
                value.update(overrides)
                path.write_text(json.dumps(value), encoding="utf-8")
                before = path.read_bytes()
                self.assertIsNone(review_operation.legacy_index(self.root, "owner/repo", 5))
                self.assertIsNone(review_operation.reviewed_head(self.root, "owner/repo", 5))
                self.assertEqual({}, review_operation.latest_reviewed_commits(self.root, "owner/repo", [5]))
                self.assertEqual(before, path.read_bytes(), "an invalid legacy index is never rewritten")

    def test_legacy_string_verdicts_keep_their_values_and_normalization(self) -> None:
        for verdict in ("APPROVED", "CHANGES REQUESTED", "CHANGES_REQUESTED", "", "unknown legacy verdict"):
            with self.subTest(verdict=verdict):
                self.write_legacy(verdict=verdict)
                index = review_operation.legacy_index(self.root, "owner/repo", 5)
                reviewed = review_operation.reviewed_head(self.root, "owner/repo", 5)
                if index is None or reviewed is None:
                    self.fail("string legacy verdicts remain readable without checking their values")
                self.assertEqual(verdict, index["verdict"])
                self.assertEqual(verdict.replace(" ", "_"), reviewed["verdict"])
                self.assertEqual(
                    {5: review_operation.ReviewedCommits("a" * 40, None)},
                    review_operation.latest_reviewed_commits(self.root, "owner/repo", [5]),
                )

    def test_legacy_json_that_is_not_json_is_invalid_but_programming_errors_propagate(self) -> None:
        self.write_legacy()
        path = self.directory / "legacy-review.json"
        for content in (b"{", b"\xff"):
            with self.subTest(content=content):
                path.write_bytes(content)
                self.assertIsNone(review_operation.legacy_index(self.root, "owner/repo", 5))
        with (
            mock.patch.object(review_operation, "read_json", side_effect=AttributeError("reader bug")),
            self.assertRaisesRegex(AttributeError, "reader bug"),
        ):
            review_operation.legacy_index(self.root, "owner/repo", 5)

    def test_record_takes_precedence_over_legacy(self) -> None:
        self.write_legacy(verdict=None)
        # The fields reviewed_head reads, the review's identity among them, as a validated record holds them.
        record = {
            "repository": "example/one",
            "pull_request": {"number": 12, "head_sha": "b" * 40, "base_sha": "c" * 40},
            "review": {
                "version": 2,
                "verdict": "INCOMPLETE",
                "counts": {"MUST_FIX": 0, "SHOULD_FIX": 0, "SUGGESTION": 1},
                "coverage": {"unavailable_sources": ["big.sql"]},
            },
            "ledger": [
                {
                    "version": 2,
                    "id": "F001",
                    "severity": "SUGGESTION",
                    "category": "Correctness",
                    "state": "open",
                    "judged_in": 2,
                    "dispositions": [],
                    "repeats": [],
                }
            ],
        }
        with mock.patch.object(review_operation, "latest_record", return_value=record):
            self.assertEqual(
                {
                    "head_sha": "b" * 40,
                    "base_sha": "c" * 40,
                    "source": "record",
                    "version": 2,
                    "incomplete": True,
                    "verdict": "INCOMPLETE",
                    "counts": {"MUST_FIX": 0, "SHOULD_FIX": 0, "SUGGESTION": 1},
                    "ledger": {
                        "open": {"MUST_FIX": 0, "SHOULD_FIX": 0, "SUGGESTION": 1},
                        "repeats": 0,
                        "unverified": {"MUST_FIX": 0, "SHOULD_FIX": 0, "SUGGESTION": 0},
                        "addressed": 0,
                        "since": 2,
                        "version": 2,
                    },
                    "report": str(self.directory / "review-v2.md"),
                },
                review_operation.reviewed_head(self.root, "owner/repo", 5),
            )

    def test_a_legacy_review_without_its_report_is_still_a_reviewed_head(self) -> None:
        self.write_legacy()
        self.assertEqual(
            {
                "head_sha": "a" * 40,
                "base_sha": None,
                "source": "legacy",
                "version": None,
                "incomplete": False,
                "verdict": "APPROVED",
                "counts": None,
                "ledger": None,
                "report": None,
            },
            review_operation.reviewed_head(self.root, "owner/repo", 5),
        )
        self.assertIsNone(review_operation.reviewed_head(self.root, "owner/repo", 6))

    def test_a_repository_has_no_watermark_until_one_is_recorded(self) -> None:
        state = {"schema_version": 1, "repositories": {"owner/repo": {"merged_since": "2026-09-26"}}}
        self.assertEqual(date(2026, 9, 26), review_operation.recorded_watermark(state, "owner/repo"))
        self.assertIsNone(review_operation.recorded_watermark(state, "owner/new"))
        state = {"schema_version": 1, "repositories": {"owner/repo": {"merged_since": "not-a-date"}}}
        with self.assertRaisesRegex(StateError, "owner/repo.merged_since must begin with a YYYY-MM-DD date"):
            review_operation.recorded_watermark(state, "owner/repo")


class EnumerateBatchTests(unittest.TestCase):
    """`enumerate` against a gh runner that serves the listings a repository's history answers."""

    REPOSITORY = "owner/repo"
    TODAY = date(2026, 3, 10)

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.archive = self.root / "archive"
        self.state_path = self.root / "state" / "state.json"
        patcher = mock.patch.dict(os.environ, {"CODE_REVIEW_STATE": str(self.state_path)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.config = self.root / "config.json"
        generic = {
            "id": "generic",
            "protocol_version": 1,
            "trusted_ref": None,
            "scope": "generic",
            "manifest_path": None,
        }
        self.config.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "default_repository_set": "all",
                    "repository_sets": {"all": [self.REPOSITORY]},
                    "repositories": {self.REPOSITORY: {"reviewer": generic, "checkout_path": None}},
                    "archive_root": str(self.archive),
                    "local_mirror_root": None,
                    "summary_root": str(self.root / "summaries"),
                    "dashboard_file": str(self.root / "dashboard.md"),
                    "github_login": "reviewer",
                    "runtime": "claude-code",
                    "verdict_policy": {"request_changes_for": ["MUST_FIX"], "should_fix_threshold": 3},
                    "dashboard": {},
                }
            ),
            encoding="utf-8",
        )
        self.pulls: list[dict[str, Any]] = []
        self.endpoints: list[str] = []
        self.open_listing: list[dict[str, Any]] | None = None  # what the open listing serves, when it differs
        # What GitHub answers for a comparison (`base...head`) or a recursive tree (a commit): a JSON value, or the
        # stderr of a failed call.
        self.objects: dict[str, object] = {}

    def pull(
        self, number: int, *, merged: str | None = None, updated: str | None = None, is_open: bool = False
    ) -> None:
        self.pulls.append(
            {
                "number": number,
                "title": f"Change {number}",
                "html_url": f"https://github.com/{self.REPOSITORY}/pull/{number}",
                "state": "open" if is_open else "closed",
                "draft": False,
                "merged_at": merged,
                "updated_at": updated or merged or "2026-01-01T00:00:00Z",
                "base": {"ref": "main", "sha": "a" * 40},
                "head": {"ref": f"feature-{number}", "sha": f"{number:040d}"},
            }
        )

    def review(self, number: int, **overrides: Any) -> None:
        """A migrated legacy review of the pull request's current head, which counts as reviewed."""
        directory = self.archive / "owner" / "repo" / "pulls" / str(number)
        directory.mkdir(parents=True, exist_ok=True)
        index = {
            "schema_version": 1,
            "kind": "legacy-review-index",
            "repository": self.REPOSITORY,
            "pull_number": number,
            "reviewed_at": "2026-01-01T00:00:00+00:00",
            "reviewed_head_sha": f"{number:040d}",
            "verdict": "APPROVED",
            "source_sha256": "0" * 64,
            "source_path": "C:/legacy/review.md",
            "source_file_sha256": "0" * 64,
            **overrides,
        }
        (directory / "legacy-review.json").write_text(json.dumps(index), encoding="utf-8")

    def runner(self, arguments: Sequence[str]) -> CommandResult:
        endpoint = arguments[-1]
        self.endpoints.append(endpoint)
        if "/compare/" in endpoint or "/git/trees/" in endpoint:
            key = (
                endpoint.split("/compare/", 1)[-1]
                .split("/git/trees/", 1)[-1]
                .removesuffix("?recursive=1")
                .removesuffix("?per_page=1")
            )
            value = self.objects[key]
            if isinstance(value, str):
                return CommandResult(1, "", value)
            return CommandResult(0, json.dumps(value), "")
        query = dict(part.split("=", 1) for part in endpoint.split("?", 1)[1].split("&"))
        selected = [pull for pull in self.pulls if query["state"] in {"all", pull["state"]}]
        if query["state"] == "open" and self.open_listing is not None:
            selected = self.open_listing
        if "--paginate" in arguments:
            pages = [selected[start : start + 100] for start in range(0, max(len(selected), 1), 100)]
            return CommandResult(0, json.dumps(pages), "")
        selected = sorted(selected, key=lambda pull: pull["updated_at"], reverse=True)
        start = (int(query["page"]) - 1) * 100
        return CommandResult(0, json.dumps(selected[start : start + 100]), "")

    def enumerate(self, *, force: bool = False) -> dict[str, Any]:
        services = review_run.Services(github=review_github.GitHubClient(self.runner), today=lambda: self.TODAY)
        self.endpoints.clear()
        batch = review_batches.enumerate_batch(
            self.root / "batch.json", force=force, config_path=self.config, services=services
        )
        entry: dict[str, Any] = batch["repositories"][self.REPOSITORY]
        return entry

    def watermark(self, value: str) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        state = {"schema_version": 1, "repositories": {self.REPOSITORY: {"merged_since": value}}}
        self.state_path.write_text(json.dumps(state), encoding="utf-8")

    def refused_alike(self) -> str:
        """What advance and enumerate both refuse the state with, enumerate before it asks GitHub or writes a batch."""
        batch = self.root / "batch.json"
        written = batch.read_bytes()
        refusals = []
        for command in (
            lambda: review_batches.advance_watermarks(batch, config_path=self.config),
            lambda: self.enumerate(),
        ):
            with self.assertRaises((StateError, PersistenceError, OSError)) as refused:
                command()
            refusals.append((type(refused.exception), str(refused.exception)))
        self.assertEqual(refusals[0], refusals[1])
        self.assertEqual([], self.endpoints)
        self.assertEqual(written, batch.read_bytes())
        return refusals[0][1]

    def test_every_state_advance_refuses_is_refused_by_enumerate_before_the_batch_is_reviewed(self) -> None:
        self.pull(1, is_open=True)
        self.enumerate()
        sound = json.dumps({"schema_version": 1, "repositories": {}})
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        for content, reason in (
            ("{", "Cannot read valid JSON"),
            ('{"schema_version": 9, "repositories": {}}', "Unsupported state schema version"),
        ):
            with self.subTest(content=content):
                self.state_path.write_text(content, encoding="utf-8")
                self.assertIn(reason, self.refused_alike())
        self.state_path.write_text(sound, encoding="utf-8")
        with (
            self.subTest("in a skills directory"),
            mock.patch.object(skill_roots, "SKILLS_ROOT", self.state_path.parent),
        ):
            self.assertIn("is inside the skills directory", self.refused_alike())
        self.state_path.chmod(stat.S_IREAD)
        try:
            with self.subTest("read-only"):
                self.assertIn("is read-only; make it writable", self.refused_alike())
        finally:
            self.state_path.chmod(stat.S_IREAD | stat.S_IWRITE)
        self.state_path.unlink()
        self.state_path.mkdir()
        with self.subTest("a folder"):
            self.assertIn("not a file", self.refused_alike())

    @unittest.skipIf(sys.platform == "win32", "a symbolic link to a file needs a privilege on Windows")
    def test_a_state_linked_to_nothing_is_refused_before_github_is_asked_and_the_link_kept(self) -> None:
        # Read as a first run's, the whole batch would be reviewed before advance refused to write the watermark.
        self.pull(1, is_open=True)
        self.enumerate()
        kept = self.root / "disk" / "state.json"
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.symlink_to(kept)
        self.assertEqual(str(file_presence.LinkToNothing(self.state_path)), self.refused_alike())
        self.assertTrue(self.state_path.is_symlink())
        self.assertFalse(kept.exists())
        kept.parent.mkdir()
        kept.write_text(json.dumps({"schema_version": 1, "repositories": {}}), encoding="utf-8")
        self.assertEqual("full", self.enumerate()["listing"]["scan"], "the state is back, and is read through the link")

    def test_first_run_lists_the_whole_history_once_then_advance_records_a_watermark(self) -> None:
        for number in range(1, 151):
            self.pull(number, merged="2025-06-01T00:00:00Z")
        self.pull(151, is_open=True, updated="2026-03-09T00:00:00Z")
        entry = self.enumerate()
        self.assertEqual(["repos/owner/repo/pulls?state=all&per_page=100"], self.endpoints)
        self.assertEqual({"scan": "full", "pages": 2, "pulls": 151, "read": 1}, entry["listing"])
        self.assertEqual([151], [pull["number"] for pull in entry["eligible"]])

        review_batches.advance_watermarks(self.root / "batch.json", config_path=self.config)
        entry = self.enumerate()
        self.assertEqual(
            [
                "repos/owner/repo/pulls?state=open&per_page=100",
                "repos/owner/repo/pulls?state=closed&sort=updated&direction=desc&per_page=100&page=1",
            ],
            self.endpoints,
        )
        self.assertEqual({"scan": "watermark", "pages": 2, "pulls": 101, "read": 1}, entry["listing"])
        self.assertEqual(self.TODAY.isoformat(), entry["previous_watermark"])

    def test_a_watermark_run_reads_the_archive_only_for_open_pulls_and_those_merged_since(self) -> None:
        self.watermark("2026-03-01")
        for number in range(1, 251):  # history merged before the watermark, every pull reviewed
            self.pull(number, merged="2025-01-01T00:00:00Z")
            self.review(number)
        self.pull(251, merged="2026-02-20T00:00:00Z", updated="2026-03-08T00:00:00Z")  # commented on after merging
        self.pull(252, merged="2026-03-01T09:00:00Z")  # merged on the watermark day
        self.pull(253, merged="2026-03-05T09:00:00Z")
        self.review(253)
        self.pull(254, is_open=True, updated="2026-03-09T00:00:00Z")
        entry = self.enumerate()
        # One open page and one closed page, which ends behind the watermark: the history before it is never read.
        self.assertEqual(2, len(self.endpoints))
        self.assertEqual({"scan": "watermark", "pages": 2, "pulls": 101, "read": 3}, entry["listing"])
        self.assertEqual([252, 254], [pull["number"] for pull in entry["eligible"]])

    def test_a_pull_merged_between_the_listings_is_kept_once_as_merged(self) -> None:
        self.watermark("2026-03-01")
        self.pull(7, merged="2026-03-09T00:00:00Z")
        self.open_listing = [dict(self.pulls[0], state="open", merged_at=None)]
        entry = self.enumerate()
        self.assertEqual([("MERGED", 7)], [(pull["state"], pull["number"]) for pull in entry["eligible"]])
        self.assertEqual(1, entry["listing"]["pulls"])

    def test_a_review_it_cannot_read_fails_its_repository_never_the_batch_and_never_offers_the_pull_again(self) -> None:
        self.watermark("2026-03-01")
        self.pull(1, is_open=True)
        self.review(1)
        folder = self.archive / "owner" / "repo" / "pulls" / "1"
        index = folder / "legacy-review.json"
        failures: tuple[tuple[str, Callable[[], contextlib.AbstractContextManager[object]], str], ...] = (
            ("a pull folder it cannot list", lambda: unlistable(folder), f"Permission denied: {str(folder)!r}"),
            (
                "an index it cannot stat",
                lambda: unstatable(index),
                f"Cannot read valid JSON from {index}: [Errno 13] Permission denied: {str(index)!r}",
            ),
        )
        for name, failure, reason in failures:
            with self.subTest(name):
                with failure():
                    entry = self.enumerate()
                self.assertEqual((False, []), (entry["complete"], entry["eligible"]))
                self.assertIn(reason, entry["error"])
        self.assertEqual([], self.enumerate()["eligible"], "read, the review counts")

    # The base the review recorded, the reviewed head, and the pull request's own change as reviewed.
    REVIEWED_BASE = "e" * 40
    REVIEWED = "f" * 40
    OWN: ClassVar[list[dict[str, str]]] = [{"filename": "src/app.py", "status": "modified", "sha": "blob1"}]

    def moved(self, number: int, after: object, mode: str = "100644") -> None:
        """Pull request `number`, open and last reviewed at `REVIEWED` on `REVIEWED_BASE`, whose current head the
        listing's base commit compares as `after`."""
        self.pull(number, is_open=True)
        head = f"{number:040d}"
        self.objects[f"{self.REVIEWED_BASE}...{self.REVIEWED}"] = {"status": "ahead", "files": self.OWN}
        self.objects[f"{'a' * 40}...{head}"] = after
        self.objects[self.REVIEWED] = {"truncated": False, "tree": [{"path": "src/app.py", "mode": "100644"}]}
        self.objects[head] = {"truncated": False, "tree": [{"path": "src/app.py", "mode": mode}]}

    def reviewed_on_base(self, base: str | None = None) -> contextlib.AbstractContextManager[object]:
        """Every listed pull request's latest review read `REVIEWED`, compared with `base`, `REVIEWED_BASE` unless
        given."""
        commits = review_operation.ReviewedCommits(self.REVIEWED, base or self.REVIEWED_BASE)
        return mock.patch.object(
            review_batches,
            "latest_reviewed_commits",
            side_effect=lambda root, repository, numbers: dict.fromkeys(numbers, commits),
        )

    def test_a_rebase_that_left_the_diff_as_it_was_is_not_selected_and_a_changed_diff_is(self) -> None:
        self.watermark("2026-03-01")
        self.moved(1, {"status": "ahead", "files": self.OWN})
        self.moved(2, {"status": "ahead", "files": [dict(self.OWN[0], sha="blob2")]})
        self.moved(3, {"status": "ahead", "files": self.OWN}, mode="100755")
        with self.reviewed_on_base():
            entry = self.enumerate()
        self.assertEqual((True, None), (entry["complete"], entry["error"]))
        self.assertEqual([2, 3], [pull["number"] for pull in entry["eligible"]])
        # The reviewed head against the base its review recorded, never against the base branch as it is now.
        self.assertIn(f"repos/owner/repo/compare/{self.REVIEWED_BASE}...{self.REVIEWED}", self.endpoints)
        self.assertNotIn(f"repos/owner/repo/compare/main...{self.REVIEWED}", self.endpoints)

    # The reviewed head's merge base with the base its review recorded, which a retarget keeps unless the new base
    # no longer holds it, as a squash merge of the lower branch leaves it.
    MERGE_BASE = "2" * 40

    def retargeted(
        self, number: int, merge_base: str | dict[str, Any], **pull: Any
    ) -> review_operation.ReviewedCommits:
        """Pull request `number`, last reviewed at its current head on `REVIEWED_BASE`, now listed on another base
        commit with no new head, as GitHub retargets one once the lower pull request of its stack is squash-merged,
        whose head has `merge_base` with that base: a commit, or an answer naming none. Every comparison lists the
        head's own change, as both do when the lower and upper branches change one file; returns its latest review's
        commits."""
        self.pull(number, **pull)
        head = f"{number:040d}"
        answer: dict[str, Any] = (
            {"merge_base_commit": {"sha": merge_base}} if isinstance(merge_base, str) else merge_base
        )
        self.objects[f"{self.REVIEWED_BASE}...{head}"] = {
            "status": "ahead",
            "files": self.OWN,
            "merge_base_commit": {"sha": self.MERGE_BASE},
        }
        self.objects[f"{'a' * 40}...{head}"] = {"status": "ahead", "files": self.OWN, **answer}
        return review_operation.ReviewedCommits(head, self.REVIEWED_BASE)

    def reviewed_as(self, reviews: dict[int, review_operation.ReviewedCommits]) -> Any:
        return mock.patch.object(
            review_batches,
            "latest_reviewed_commits",
            side_effect=lambda root, repository, numbers: {n: reviews[n] for n in numbers if n in reviews},
        )

    def test_a_retarget_is_selected_only_when_it_moved_the_head_s_merge_base(self) -> None:
        self.watermark("2026-03-01")
        reviews = {
            1: self.retargeted(1, self.MERGE_BASE, is_open=True),  # a merge of the lower branch left it
            2: self.retargeted(2, "1" * 40, is_open=True),  # a squash merge moved it, though the files match
            3: self.retargeted(3, {}, is_open=True),  # a comparison that names none decides nothing
        }
        with self.reviewed_as(reviews):
            entry = self.enumerate()
        self.assertEqual((True, None), (entry["complete"], entry["error"]))
        self.assertEqual([2, 3], [pull["number"] for pull in entry["eligible"]])
        self.assertIn(f"repos/owner/repo/compare/{self.REVIEWED_BASE}...{1:040d}?per_page=1", self.endpoints)
        self.assertEqual([], [endpoint for endpoint in self.endpoints if "/git/trees/" in endpoint])
        self.assertEqual([], [endpoint for endpoint in self.endpoints if endpoint.endswith(f"...{1:040d}")])

    def test_a_merged_pull_listed_for_its_new_base_holds_the_watermark_until_reviewed_there(self) -> None:
        self.watermark("2026-03-01")
        reviewed = self.retargeted(4, "1" * 40, merged="2026-03-05T09:00:00Z")
        with self.reviewed_as({4: reviewed}):
            self.assertEqual([4], [pull["number"] for pull in self.enumerate()["eligible"]])
            self.assertEqual(
                {self.REPOSITORY: review_batches.WatermarkChange("moved", "2026-03-01", "2026-03-04")},
                review_batches.advance_watermarks(self.root / "batch.json", config_path=self.config),
            )
        with self.reviewed_as({4: review_operation.ReviewedCommits(reviewed.head_sha, "a" * 40)}):
            self.assertEqual(
                {self.REPOSITORY: review_batches.WatermarkChange("moved", "2026-03-04", "2026-03-10")},
                review_batches.advance_watermarks(self.root / "batch.json", config_path=self.config),
            )

    def test_a_comparison_that_fails_or_cannot_be_made_keeps_the_pull_eligible(self) -> None:
        self.watermark("2026-03-01")
        self.moved(1, "HTTP 403: Resource not accessible by integration")  # fails for this pull request alone
        self.moved(2, {"status": "ahead"})  # a comparison that lists no files decides nothing
        with self.reviewed_on_base():
            entry = self.enumerate()
        self.assertEqual((True, None), (entry["complete"], entry["error"]))
        self.assertEqual([1, 2], [pull["number"] for pull in entry["eligible"]])

    def test_a_reviewed_base_github_no_longer_has_keeps_the_pull_eligible(self) -> None:
        self.watermark("2026-03-01")
        self.moved(1, {"status": "ahead", "files": self.OWN})
        self.objects[f"{self.REVIEWED_BASE}...{self.REVIEWED}"] = "HTTP 404: Not Found"
        with self.reviewed_on_base():
            entry = self.enumerate()
        self.assertEqual([1], [pull["number"] for pull in entry["eligible"]])

    def test_a_listing_gh_fails_at_length_fails_the_repository_on_one_line_cut_after_500_characters(self) -> None:
        with mock.patch.object(self, "runner", return_value=CommandResult(1, "", LONG_OUTPUT)):
            entry = self.enumerate()
        self.assertEqual((False, CUT_REASON), (entry["complete"], entry["error"]))

    def test_a_failure_every_call_would_meet_fails_the_repository_and_keeps_its_watermark(self) -> None:
        self.watermark("2026-03-01")
        self.moved(1, "HTTP 401: Bad credentials")
        with self.reviewed_on_base():
            entry = self.enumerate()
        self.assertEqual((False, []), (entry["complete"], entry["eligible"]))
        self.assertIn("HTTP 401", entry["error"])
        self.assertEqual(
            {self.REPOSITORY: review_batches.WatermarkChange("failed", "2026-03-01", None)},
            review_batches.advance_watermarks(self.root / "batch.json", config_path=self.config),
        )

    def test_force_compares_nothing(self) -> None:
        self.watermark("2026-03-01")
        self.moved(1, {"status": "ahead", "files": self.OWN})
        with self.reviewed_on_base():
            entry = self.enumerate(force=True)
        self.assertEqual([1], [pull["number"] for pull in entry["eligible"]])
        self.assertEqual([], [endpoint for endpoint in self.endpoints if "/compare/" in endpoint])

    def test_force_reads_no_review(self) -> None:
        self.watermark("2026-03-01")
        self.pull(1, is_open=True)
        self.review(1)
        entry = self.enumerate(force=True)
        self.assertEqual(0, entry["listing"]["read"])
        self.assertEqual([1], [pull["number"] for pull in entry["eligible"]])

    def test_malformed_legacy_verdicts_stay_eligible_and_do_not_complete_merged_work(self) -> None:
        self.pull(1, is_open=True)
        self.pull(2, merged="2026-03-05T09:00:00Z")
        self.pull(3, merged="2026-03-08T09:00:00Z")
        self.review(3, verdict="CHANGES REQUESTED")
        verdicts: tuple[object, ...] = (None, True, 7, 0.5, [], {})
        for verdict in verdicts:
            with self.subTest(verdict=verdict):
                self.watermark("2026-03-01")
                self.review(1, verdict=verdict)
                self.review(2, verdict=verdict)
                entry = self.enumerate()
                self.assertEqual((True, None), (entry["complete"], entry["error"]))
                self.assertEqual([1, 2], [pull["number"] for pull in entry["eligible"]])
                self.assertEqual(
                    {self.REPOSITORY: review_batches.WatermarkChange("moved", "2026-03-01", "2026-03-04")},
                    review_batches.advance_watermarks(self.root / "batch.json", config_path=self.config),
                )
                state = json.loads(self.state_path.read_text(encoding="utf-8"))
                self.assertEqual("2026-03-04", state["repositories"][self.REPOSITORY]["merged_since"])
        self.review(2, verdict="APPROVED")
        self.assertEqual(
            {self.REPOSITORY: review_batches.WatermarkChange("moved", "2026-03-04", "2026-03-10")},
            review_batches.advance_watermarks(self.root / "batch.json", config_path=self.config),
        )

    def test_a_missing_legacy_verdict_prints_pull_and_safe_watermark_statuses(self) -> None:
        self.watermark("2026-03-01")
        self.pull(2, merged="2026-03-05T09:00:00Z")
        self.review(2)
        path = self.archive / "owner" / "repo" / "pulls" / "2" / "legacy-review.json"
        index = json.loads(path.read_text(encoding="utf-8"))
        index.pop("verdict")
        path.write_text(json.dumps(index), encoding="utf-8")
        services = review_run.Services(github=review_github.GitHubClient(self.runner), today=lambda: self.TODAY)
        batch_path = self.root / "batch.json"
        for command, arguments, expected in (
            ("enumerate", ["--output", str(batch_path)], "PULL owner/repo#2"),
            ("advance", ["--batch", str(batch_path)], "WATERMARK owner/repo 2026-03-01 -> 2026-03-04"),
        ):
            with self.subTest(command=command), mock.patch("sys.stdout", new_callable=io.StringIO) as printed:
                code = review_pipeline.main(["--config", str(self.config), command, *arguments], services=services)
                self.assertEqual(0, code)
                self.assertIn(expected, printed.getvalue().splitlines())
                self.assertNotIn("FAILED", printed.getvalue())


class CoverageTests(unittest.TestCase):
    POLICY: ClassVar[dict[str, Any]] = {"request_changes_for": ["MUST_FIX"], "should_fix_threshold": 3}

    def request(self, exclude: tuple[str, ...] = ()) -> tuple[review_runtime.AdapterRequest, Path]:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        data = tarball({"src/A.cs": b"class A {}\n", "db/Big.sql": b"x" * 64})
        with mock.patch.object(review_runtime, "MAX_CHANGED_FILE_BYTES", 32):
            review_runtime.materialize_source_snapshot_from_github(
                "owner/repo",
                HEAD,
                root / "source",
                fetcher=writing(data),
                changed_paths=("db/Big.sql", "src/A.cs"),
                exclude=exclude,
            )
            diff = root / "diff.patch"
            diff.write_text(
                "diff --git a/src/A.cs b/src/A.cs\n--- a/src/A.cs\n+++ b/src/A.cs\n@@ -1 +1,2 @@\n class A {}\n+// x\n"
                "diff --git a/db/Big.sql b/db/Big.sql\n--- a/db/Big.sql\n+++ b/db/Big.sql\n@@ -1 +1 @@\n-y\n+x\n",
                encoding="utf-8",
            )
            request = review_runtime.build_adapter_request(
                mode="initial",
                repository="owner/repo",
                pull_number=3,
                base_ref="main",
                base_sha="a" * 40,
                head_sha=HEAD,
                title="t",
                url="https://github.com/owner/repo/pull/3",
                diff_path=diff,
                source_snapshot_root=root / "source",
            )
        return request, root

    def record(
        self,
        request: review_runtime.AdapterRequest,
        findings: list[dict[str, Any]],
        uncovered: list[str] | None = None,
    ) -> ReviewRecord:
        from review_records import build_record

        adapter: dict[str, Any] = {"name": "generic", "scope": "generic", "source_commit": None, "source_hashes": {}}
        result: Any = {
            "protocol_version": 1,
            "repository": "owner/repo",
            "pull_number": 3,
            "head_sha": HEAD,
            "summary": "s",
            "reviewer": "generic",
            "status": "complete",
            "findings": findings,
            "prior_dispositions": [],
        }
        return build_record(
            # Finalize reads the request back from its file, untyped; this hands it over directly.
            review_operation.request_to_record_input(cast(dict[str, Any], request), adapter, uncovered_files=uncovered),
            result,
            version=1,
            policy=self.POLICY,
        )

    @staticmethod
    def finding(severity: str) -> dict[str, Any]:
        return {
            "candidate_key": "k",
            "severity": severity,
            "category": "C",
            "path": "src/A.cs",
            "line": 2,
            "body": "b",
            "evidence": "e",
            "source": "generic",
        }

    def test_request_lists_changed_files_the_snapshot_could_not_provide(self) -> None:
        request, _ = self.request()
        gap = {"unavailable_sources": ["db/Big.sql"], "unavailable_reasons": {"db/Big.sql": "file-size-limit"}}
        self.assertEqual({**gap, "unreviewed_files": {}}, request["coverage"])

    def test_report_names_configured_exclusions_and_other_coverage_gap_causes(self) -> None:
        from review_records import render_markdown, validate_record

        large = "`db/Big.sql` (too large for the source snapshot, so reviewers saw only their diff)"
        configured = "(excluded by the repository's `snapshot_exclude`, so reviewers saw only their diff)"
        cases = (
            ((), {"db/Big.sql": "file-size-limit"}, large),
            (("db/*.sql",), {"db/Big.sql": "configured"}, f"`db/Big.sql` {configured}"),
            (
                ("src/*.cs",),
                {"db/Big.sql": "file-size-limit", "src/A.cs": "configured"},
                f"{large}; `src/A.cs` {configured}",
            ),
        )
        for exclude, excluded_paths, named in cases:
            with self.subTest(exclude=exclude):
                request, root = self.request(exclude)
                snapshot = json.loads((root / "source" / review_runtime.SOURCE_SNAPSHOT_MANIFEST).read_text("utf-8"))
                self.assertEqual(excluded_paths, snapshot["excluded_paths"])
                coverage = {"unavailable_sources": sorted(excluded_paths), "unavailable_reasons": excluded_paths}
                self.assertEqual({**coverage, "unreviewed_files": {}}, request["coverage"])
                record = self.record(request, [])
                self.assertEqual(coverage, record["review"]["coverage"])
                self.assertEqual("INCOMPLETE", record["review"]["verdict"])
                validate_record(record)
                before = json.loads(json.dumps(record))
                report = render_markdown(record, record_payload_hash="0" * 64)
                self.assertEqual(before, record)
                self.assertEqual(
                    ["> **Not reviewed in full:** reviewers were not given these changed files whole: " + named + "."],
                    [line for line in report.splitlines() if line.startswith("> **Not reviewed in full:**")],
                )

    def test_verdict_precedence_and_rendering(self) -> None:
        from review_records import RecordError, render_markdown, validate_record

        request, _ = self.request()
        incomplete = self.record(request, [self.finding("SUGGESTION")])
        self.assertEqual("INCOMPLETE", incomplete["review"]["verdict"])
        gap = {"unavailable_sources": ["db/Big.sql"], "unavailable_reasons": {"db/Big.sql": "file-size-limit"}}
        self.assertEqual(gap, incomplete["review"]["coverage"])
        validate_record(incomplete)
        self.assertIn("**Not reviewed in full:**", render_markdown(incomplete, record_payload_hash="0" * 64))
        self.assertEqual("CHANGES_REQUESTED", self.record(request, [self.finding("MUST_FIX")])["review"]["verdict"])
        request["coverage"] = cast(RequestCoverage, {"unavailable_sources": []})
        complete = self.record(request, [self.finding("SUGGESTION")])
        self.assertEqual("APPROVED", complete["review"]["verdict"])
        self.assertNotIn("coverage", complete["review"])
        report = render_markdown(complete, record_payload_hash="0" * 64)
        self.assertNotIn("Not reviewed in full", report)
        self.assertNotIn("snapshot_exclude", report)
        broken = json.loads(json.dumps(incomplete))
        del broken["review"]["coverage"]
        with self.assertRaisesRegex(RecordError, "must list its unavailable sources"):
            validate_record(broken)

    def test_a_malformed_list_of_documents_without_a_reviewer_is_refused_naming_its_place(self) -> None:
        from review_records import RecordError, RecordFieldError, validate_record

        request, _ = self.request()
        request["coverage"] = cast(RequestCoverage, {"unavailable_sources": []})
        record = self.record(request, [self.finding("SUGGESTION")], uncovered=["README.md"])
        field = "record.review.coverage.documents_without_reviewer"
        documents: Any
        for documents, path, expected, found in (
            ("README.md", field, "an array", 'string "README.md"'),
            ([""], f"{field}[0]", "a non-empty string", "an empty string"),
            ([3], f"{field}[0]", "a non-empty string", "integer 3"),
        ):
            broken = json.loads(json.dumps(record))
            broken["review"]["coverage"]["documents_without_reviewer"] = documents
            with (
                self.subTest(documents=documents),
                self.assertRaisesRegex(RecordFieldError, field_pattern(path, expected, found)),
            ):
                validate_record(broken)
        broken = json.loads(json.dumps(record))
        broken["review"]["coverage"]["documents_without_reviewer"] = ["a.md", "a.md"]
        with self.assertRaisesRegex(RecordError, "coverage is malformed"):
            validate_record(broken)

    def test_uncovered_files_a_manifest_ignores_are_listed_without_making_the_review_incomplete(self) -> None:
        from review_records import RecordError, RecordFieldError, render_markdown, validate_record

        request, _ = self.request()
        request["coverage"] = cast(RequestCoverage, {"unavailable_sources": []})
        record = self.record(request, [self.finding("SUGGESTION")], uncovered=["README.md", ".github/ci.yml"])
        self.assertEqual("APPROVED", record["review"]["verdict"], "a deliberate opt-out is not a coverage gap")
        self.assertEqual(
            {"unavailable_sources": [], "uncovered_files": [".github/ci.yml", "README.md"]},
            record["review"]["coverage"],
        )
        validate_record(record)
        report = render_markdown(record, record_payload_hash="0" * 64)
        self.assertIn(
            "> **Not reviewed:** no specialist covers these changed files, and the reviewer manifest sets "
            "`uncovered` to `ignore`, so no reviewer saw them: `.github/ci.yml`, `README.md`.",
            report,
        )
        self.assertNotIn("Not reviewed in full", report)
        self.assertNotIn("coverage", self.record(request, [self.finding("SUGGESTION")], uncovered=[])["review"])

        request, _ = self.request()
        both = self.record(request, [], uncovered=["README.md"])
        self.assertEqual("INCOMPLETE", both["review"]["verdict"])
        gap = {"unavailable_sources": ["db/Big.sql"], "unavailable_reasons": {"db/Big.sql": "file-size-limit"}}
        self.assertEqual({**gap, "uncovered_files": ["README.md"]}, both["review"]["coverage"])
        validate_record(both)
        report = render_markdown(both, record_payload_hash="0" * 64)
        self.assertIn("**Not reviewed in full:**", report)
        self.assertIn("**Not reviewed:**", report)

        broken = json.loads(json.dumps(record))
        broken["review"]["coverage"]["uncovered_files"] = ["README.md", "README.md"]
        with self.assertRaisesRegex(RecordError, "coverage is malformed"):
            validate_record(broken)
        uncovered = "record.review.coverage.uncovered_files"
        for malformed, path, expected, found in (
            ("README.md", uncovered, "an array", 'string "README.md"'),
            ([""], f"{uncovered}[0]", "a non-empty string", "an empty string"),
            ([3], f"{uncovered}[0]", "a non-empty string", "integer 3"),
        ):
            broken = json.loads(json.dumps(record))
            broken["review"]["coverage"]["uncovered_files"] = malformed
            with (
                self.subTest(malformed=malformed),
                self.assertRaisesRegex(RecordFieldError, field_pattern(path, expected, found)),
            ):
                validate_record(broken)
        for coverage, expected, found in (
            ({"uncovered_files": ["README.md"]}, "an object with field unavailable_sources", "an object without it"),
            (
                {"unavailable_sources": [], "uncovered_files": ["README.md"], "skipped": []},
                "an object of known fields",
                'unknown field "skipped"',
            ),
        ):
            broken = json.loads(json.dumps(record))
            broken["review"]["coverage"] = coverage
            with (
                self.subTest(coverage=coverage),
                self.assertRaisesRegex(RecordFieldError, field_pattern("record.review.coverage", expected, found)),
            ):
                validate_record(broken)


class TrackerIncompleteTests(unittest.TestCase):
    def test_incomplete_review_is_shown_but_not_reoffered_until_head_changes(self) -> None:
        sys.path.insert(0, str(sibling_scripts("update-pr-dashboard")))
        import update_pr_dashboard as tracker
        from pr_change import CHANGED, UNCHANGED

        class Detector:
            def __init__(self, result: str) -> None:
                self.result = result

            def detect(self, *args: object) -> str:
                return self.result

        item = {
            "repository": "owner/repo",
            "number": 3,
            "base_ref": "main",
            "head_sha": HEAD,
            "reviewed_head_sha": "b" * 40,
            "reviewed_incomplete": True,
        }
        self.assertEqual("incomplete", tracker._ai_review(item, Detector(UNCHANGED)))
        self.assertEqual("stale", tracker._ai_review(item, Detector(CHANGED)))
        self.assertEqual("current", tracker._ai_review({**item, "reviewed_incomplete": False}, Detector(UNCHANGED)))


class ReleaseGuidelineTests(unittest.TestCase):
    @staticmethod
    def git(path: Path, *arguments: str) -> str:
        return subprocess.run(
            ["git", "-C", str(path), *arguments], capture_output=True, text=True, encoding="utf-8", check=True
        ).stdout.strip()

    def commit(self, checkout: Path, files: dict[str, str], message: str, *, orphan: str | None = None) -> str:
        if orphan:
            self.git(checkout, "checkout", "-q", "--orphan", orphan)
            self.git(checkout, "rm", "-rqf", "--cached", ".")
        for relative, content in files.items():
            target = checkout / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        self.git(checkout, "add", *files)
        self.git(checkout, "-c", "user.name=F", "-c", "user.email=f@example.invalid", "commit", "-q", "-m", message)
        return self.git(checkout, "rev-parse", "HEAD")

    def test_specialist_guidelines_come_from_the_base_commit_when_present(self) -> None:
        import review_specialists

        manifest = {
            "schema_version": 2,
            "id": "fixture",
            "protocol_version": 1,
            "kind": "specialists",
            "supports": ["initial"],
            "required_capabilities": ["agent-delegation"],
            "resources": ["docs/conventions.md"],
            "specialists": [
                {
                    "id": "db-review",
                    "category": "Database",
                    "profile": "agents/db.md",
                    "include": [r"\.sql$"],
                    "exclude": [],
                    "resources": ["docs/db.md", "docs/new.md"],
                    "when": None,
                }
            ],
            "conditions": {},
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            checkout = root / "repo"
            checkout.mkdir()
            self.git(checkout, "init", "-q", "-b", "main")
            trusted = self.commit(
                checkout,
                {
                    ".review/manifest.json": json.dumps(manifest),
                    "docs/conventions.md": "main conventions\n",
                    "docs/db.md": "main db rules\n",
                    "docs/new.md": "main-only rules\n",
                    "agents/db.md": "main profile\n",
                },
                "main",
            )
            release = self.commit(
                checkout,
                {
                    "docs/db.md": "release db rules\n",
                    "docs/conventions.md": "old conventions\n",
                    "agents/db.md": "old git-based profile\n",
                },
                "release",
                orphan="release",
            )
            loaded = review_runtime.load_manifest_from_commit(checkout, trusted, ".review/manifest.json")
            destination = root / "reviewer"
            review_runtime.materialize_reviewer(checkout, trusted, loaded, destination, guideline_commit=release)

            def read(relative: str) -> str:
                return (destination / relative).read_text(encoding="utf-8")

            self.assertEqual("release db rules\n", read("docs/db.md"))
            self.assertEqual("main-only rules\n", read("docs/new.md"))
            self.assertEqual("main conventions\n", read("docs/conventions.md"))
            self.assertEqual("main profile\n", read("agents/db.md"))
            metadata = json.loads(read("materialization.json"))
            self.assertEqual({"docs/db.md": release, "docs/new.md": trusted}, metadata["guideline_sources"])
            review_specialists.load_materialized_manifest(destination)
            with self.assertRaisesRegex(RuntimeContractError, "Guideline commit is invalid"):
                review_runtime.materialize_reviewer(checkout, trusted, loaded, root / "bad", guideline_commit="main")
