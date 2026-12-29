"""review_post.py: a pending review from chosen findings, and an edit of a pending comment, never with an event."""

from __future__ import annotations

import contextlib
import copy
import dataclasses
import hashlib
import io
import json
import os
import pickle
import shutil
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import review_post
import test_review_fixture
from git_client import GitError
from github_client import CommandResult, GitHubError
from review_config import write_config
from review_github import UPDATE_COMMENT_MUTATION, GitHubClient, PendingComment, pending_review_payload
from review_snapshot import PullDiff
from test_file_lock import writers_opened
from test_review_io import REPEATED_KEY_JSON, REPEATED_KEY_REASON
from test_review_runtime import CUT_REASON, LONG_OUTPUT

REPOSITORY = "example/one"
PULL = "12"
HEAD = test_review_fixture.HEADS[3]
OTHER_HEAD = "4" * 40
NODE = "PRRC_kwDOexample1"
# src/lock.py adds lines 13 and 14 and keeps 12 and 15; src/retry.py is new, adding lines 1 to 5.
DIFF = (
    "diff --git a/src/lock.py b/src/lock.py\n"
    "--- a/src/lock.py\n"
    "+++ b/src/lock.py\n"
    "@@ -12,2 +12,4 @@\n"
    " context\n"
    "+    log()\n"
    "+    return None\n"
    " context\n"
    "diff --git a/src/retry.py b/src/retry.py\n"
    "new file mode 100644\n"
    "--- /dev/null\n"
    "+++ b/src/retry.py\n"
    "@@ -0,0 +1,5 @@\n"
    "+a\n"
    "+b\n"
    "+c\n"
    "+d\n"
    "+for attempt in range(3):\n"
)
# The same file with line 14 kept rather than added.
DIFF_KEEPING_14 = DIFF.replace(
    "@@ -12,2 +12,4 @@\n context\n+    log()\n+    return None\n",
    "@@ -12,3 +12,4 @@\n context\n+    log()\n     return None\n",
)
# The pull request also adds a binary, whose block git writes with no hunk, so it adds no line.
DIFF_WITH_BINARY = (
    DIFF + "diff --git a/native/Foo.dll b/native/Foo.dll\n"
    "new file mode 100644\n"
    "index 0000000..1234567\n"
    "Binary files /dev/null and b/native/Foo.dll differ\n"
)
# A binary's diff block when its content does not change, which has no line saying it is binary: git's for a rename and
# for a mode change, and the one GitHub's files API gives for any rename.
UNCHANGED_BINARY = {
    "rename": "diff --git a/lib/a.dll b/native/Foo.dll\nsimilarity index 100%\nrename from lib/a.dll\n"
    "rename to native/Foo.dll\n",
    "mode": "diff --git a/native/Foo.dll b/native/Foo.dll\nold mode 100644\nnew mode 100755\n",
    "files API rename": "diff --git a/lib/a.dll b/native/Foo.dll\nrename from lib/a.dll\nrename to native/Foo.dll\n",
    # A file whose patch GitHub's files API leaves out, binary or not, has git's header alone.
    "patch left out": "diff --git a/native/Foo.dll b/native/Foo.dll\n",
}
# gh's answer to the diff of a pull request over the diff endpoint's file limit.
OVER_LIMIT = (
    "gh: Sorry, the diff exceeded the maximum number of files (300). Consider using 'List pull requests files' API "
    "or locally cloning the repository instead. (HTTP 406)"
)
# DIFF's change as GitHub's files API lists it.
FILES = [
    [
        {
            "filename": "src/lock.py",
            "status": "modified",
            "changes": 2,
            "additions": 2,
            "sha": "1" * 40,
            "patch": "@@ -12,2 +12,4 @@\n context\n+    log()\n+    return None\n context",
        },
        {
            "filename": "src/retry.py",
            "status": "added",
            "changes": 5,
            "additions": 5,
            "sha": "2" * 40,
            "patch": "@@ -0,0 +1,5 @@\n+a\n+b\n+c\n+d\n+for attempt in range(3):",
        },
    ]
]
REVIEW_ANSWER = {
    "id": 77,
    "state": "PENDING",
    "html_url": "https://github.com/example/one/pull/12#pullrequestreview-77",
}


class FakeGitHub:
    """gh as GitHub answers for example/one#12: each pull request read answers the next head of `heads`, the last one
    from then on. Every command is recorded, and each request file sent with --input is read as it is sent."""

    def __init__(
        self,
        *,
        heads: Sequence[str] = (HEAD,),
        diff: str = DIFF,
        state: str = "open",
        merged_at: str | None = None,
        review: dict[str, Any] | None = None,
        pending: list[dict[str, Any]] | None = None,
        pull: str = PULL,
        failing_writes: bool = False,
        failing_reads: bool = False,
        edited: dict[str, Any] | None = None,
        diff_refusal: str | None = None,
        files: list[list[dict[str, Any]]] | None = None,
    ) -> None:
        self.number = pull
        self.diff_refusal = diff_refusal
        self.files = FILES if files is None else files
        self.failing_reads = failing_reads
        self.edited = edited
        self.failing_writes = failing_writes
        self.heads = list(heads)
        self.diff = diff
        self.state = state
        self.merged_at = merged_at
        self.review = REVIEW_ANSWER if review is None else review
        self.pending = (
            [{"viewerDidAuthor": True, "comments": {"pageInfo": {"hasNextPage": False}, "nodes": [comment()]}}]
            if pending is None
            else pending
        )
        self.calls: list[list[str]] = []
        self.sent: list[str] = []

    def __call__(self, command: Sequence[str]) -> CommandResult:
        self.calls.append(list(command))
        arguments = list(command[1:])
        if arguments == ["api", f"repos/{REPOSITORY}/pulls/{self.number}"]:
            head = self.heads.pop(0) if len(self.heads) > 1 else self.heads[0]
            return answer(self.pull(head))
        if arguments == ["api", "-H", "Accept: application/vnd.github.diff", f"repos/{REPOSITORY}/pulls/{self.number}"]:
            if self.diff_refusal is not None:
                return CommandResult(1, "", self.diff_refusal)
            return CommandResult(0, self.diff, "")
        if arguments == ["api", "--paginate", "--slurp", f"repos/{REPOSITORY}/pulls/{self.number}/files?per_page=100"]:
            return answer(self.files)
        if "--input" in arguments and self.failing_writes:
            return CommandResult(1, "", "HTTP 502: Bad Gateway")
        if "--input" in arguments:
            self.sent.append(Path(arguments[arguments.index("--input") + 1]).read_text(encoding="utf-8"))
            if arguments[:2] == ["api", "graphql"]:
                node = json.loads(self.sent[-1])["variables"]["id"]
                if self.edited is not None:
                    return answer(self.edited)
                return answer({"data": {"updatePullRequestReviewComment": {"pullRequestReviewComment": {"id": node}}}})
            return answer(self.review)
        if arguments[:2] == ["api", "graphql"]:
            if self.failing_reads:
                return answer({"data": {"repository": None}})
            connection = {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": self.pending}
            return answer({"data": {"repository": {"pullRequest": {"reviews": connection}}}})
        raise AssertionError(f"unexpected gh command: {command}")

    def pull(self, head: str) -> dict[str, Any]:
        return {
            "number": int(self.number),
            "title": "Release the lock",
            "html_url": f"https://github.com/{REPOSITORY}/pull/{self.number}",
            "state": self.state,
            "draft": False,
            "base": {"ref": "main", "sha": "0" * 40},
            "head": {"ref": "fix", "sha": head},
            "changed_files": 2,
            "merged_at": self.merged_at,
            "body": "",
        }

    def writes(self) -> list[list[str]]:
        """Each command that could change something on GitHub: a POST, or a request sent from a file."""
        return [call for call in self.calls if "--input" in call or "POST" in call or "mutation" in " ".join(call)]


def answer(value: Any) -> CommandResult:
    return CommandResult(0, json.dumps(value), "")


def comment(node: str = NODE, path: str = "src/lock.py", line: int | None = 14) -> dict[str, Any]:
    return {"id": node, "path": path, "line": line, "originalLine": 14}


# The bodies review v3's findings F001 and F002 are posted with.
F001_BODY = "Lock leaks on the timeout path\n\nThe timeout branch returns before releasing the lock."
F002_BODY = "Name the retry limit\n\nName the retry limit so its purpose is clear."


def posted(*comments: dict[str, Any], review: int = 77, more: bool = False, mine: bool = True) -> list[dict[str, Any]]:
    """The viewer's pending reviews as GitHub answers them after a post: review `review` holding `comments`."""
    return [
        {
            "viewerDidAuthor": mine,
            "databaseId": review,
            "comments": {"pageInfo": {"hasNextPage": more}, "nodes": list(comments)},
        }
    ]


def held(node: str, path: str, line: int | None, body: str) -> dict[str, Any]:
    """A comment of a pending review as GitHub holds it: its node ID, path, line, and body."""
    return {"id": node, "path": path, "line": line, "originalLine": line, "body": body}


def payload_path(line: str, pull: str = PULL) -> Path:
    """The request file a PAYLOAD line names, after the pull request it names, which must be `pull`'s."""
    prefix = f"PAYLOAD {REPOSITORY}#{pull} "
    assert line.startswith(prefix), line
    return Path(line.removeprefix(prefix))


class PostFixture(unittest.TestCase):
    """A configuration naming example/one, an archive holding its review v3 at HEAD, and the temporary directory the
    command writes its requests in; no test of its own, so a suite that shares it runs only its own."""

    @override
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(self._temporary.name) / "root with spaces"
        self.archive = self.root / "archive"
        self.config = self.root / "config.json"
        reviewer = {
            "reviewer": {
                "id": "generic",
                "protocol_version": 1,
                "trusted_ref": None,
                "scope": "generic",
                "manifest_path": None,
            },
            "checkout_path": None,
        }
        write_config(
            {
                "schema_version": 1,
                "default_repository_set": "primary",
                "repository_sets": {"primary": [REPOSITORY]},
                "repositories": {REPOSITORY: reviewer},
                "operation_repository_sets": {},
                "archive_root": str(self.archive),
                "local_mirror_root": None,
                "summary_root": str(self.root / "summary"),
                "dashboard_file": str(self.root / "dashboard.md"),
                "github_login": "reviewer",
            },
            self.config,
        )
        test_review_fixture.commit_fixture(self.archive)
        self.temporary = self.root / "temporary"
        self.temporary.mkdir()
        patcher = mock.patch("private_folder.temporary_directory", return_value=self.temporary)
        patcher.start()
        self.addCleanup(patcher.stop)

    @override
    def tearDown(self) -> None:
        self._temporary.cleanup()

    def run_post(self, github: FakeGitHub, *arguments: str) -> tuple[int, list[str]]:
        """The command's exit code and lines. A post reads the configuration CODE_REVIEW_CONFIG names, since --post
        refuses --config, and a draft is given --config."""
        output = io.StringIO()
        if "--post" in arguments:
            with (
                mock.patch.dict(os.environ, {"CODE_REVIEW_CONFIG": str(self.config)}),
                contextlib.redirect_stdout(output),
            ):
                code = review_post.main(list(arguments), github)
        else:
            with contextlib.redirect_stdout(output):
                code = review_post.main(["--config", str(self.config), *arguments], github)
        return code, output.getvalue().splitlines()

    def review(self, github: FakeGitHub, *arguments: str) -> tuple[int, list[str]]:
        return self.run_post(github, "review", "--repository", REPOSITORY, "--pull", PULL, *arguments)

    def findings_file(self, findings: list[dict[str, Any]], **fields: Any) -> Path:
        value = {
            "protocol_version": 1,
            "repository": "review-document.local/skill-audit",
            "pull_number": 1,
            "head_sha": HEAD,
            "summary": "audit-skill example: FIX BEFORE SHIPPING",
            "reviewer": "audit-skill",
            "status": "complete",
            "findings": findings,
            **fields,
        }
        path = self.root / "report.findings.json"
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    @staticmethod
    def audit_finding(key: str, path: str, line: int, body: str) -> dict[str, Any]:
        return {
            "candidate_key": key,
            "severity": "MUST_FIX",
            "category": "token-footprint",
            "path": path,
            "line": line,
            "body": body,
            "evidence": f"{path}:{line}: text",
            "source": "audit-skill",
        }

    def sent_payload(self, github: FakeGitHub) -> dict[str, Any]:
        self.assertEqual(1, len(github.sent), github.calls)
        value: dict[str, Any] = json.loads(github.sent[0])
        return value

    def assert_refused(self, github: FakeGitHub, result: tuple[int, list[str]], *reason: str) -> None:
        code, lines = result
        self.assertEqual(1, code, lines)
        self.assertEqual(1, len(lines), lines)
        self.assertTrue(lines[0].startswith("FAILED "), lines)
        for part in reason:
            self.assertIn(part, lines[0])
        self.assertEqual([], github.writes())

    def edit(
        self, github: FakeGitHub, body: bytes, *arguments: str, comment: str = NODE, pull: str = PULL
    ) -> tuple[int, list[str]]:
        path = self.root / "body.md"
        path.write_bytes(body)
        return self.run_post(
            github,
            "edit",
            "--repository",
            REPOSITORY,
            "--pull",
            pull,
            "--comment",
            comment,
            "--body-file",
            str(path),
            *arguments,
        )


class FailingAtLength(FakeGitHub):
    """gh failing every call with a long stderr, as gh states an error it meets."""

    @override
    def __call__(self, command: Sequence[str]) -> CommandResult:
        self.calls.append(list(command))
        return CommandResult(1, "", LONG_OUTPUT)


class FailingWritesAtLength(FakeGitHub):
    """gh as FakeGitHub answers it, except that every write fails as a gateway does, with a long stderr."""

    @override
    def __call__(self, command: Sequence[str]) -> CommandResult:
        if "--input" in command:
            self.calls.append(list(command))
            return CommandResult(1, "", "HTTP 502: Bad Gateway\n" * 30)
        return super().__call__(command)


class FailingAfterThePost(FakeGitHub):
    """gh as FakeGitHub answers it, except that the read of the posted review's comments fails with a long stderr."""

    @override
    def __call__(self, command: Sequence[str]) -> CommandResult:
        if list(command[1:3]) == ["api", "graphql"]:
            self.calls.append(list(command))
            return CommandResult(1, "", LONG_OUTPUT)
        return super().__call__(command)


class PostTests(PostFixture):
    def test_without_post_it_drafts_every_comment_and_writes_nothing_to_github(self) -> None:
        github = FakeGitHub()
        code, lines = self.review(github, "--version", "3", "F002", "v3 F001")
        self.assertEqual(0, code, lines)
        self.assertEqual(
            [
                "COMMENT F002 src/retry.py:5 Name the retry limit Name the retry limit so its purpose is clear.",
                "COMMENT v3 F001 src/lock.py:14 Lock leaks on the timeout path The timeout branch returns before "
                "releasing the lock.",
            ],
            lines[1:3],
        )
        self.assertTrue(lines[3].startswith("DIGEST "), lines)
        self.assertEqual(4, len(lines), lines)
        self.assertEqual([], github.writes())
        payload = json.loads(payload_path(lines[0]).read_text(encoding="utf-8"))
        self.assertEqual(
            {
                "commit_id": HEAD,
                "comments": [
                    {
                        "path": "src/retry.py",
                        "line": 5,
                        "side": "RIGHT",
                        "body": "Name the retry limit\n\nName the retry limit so its purpose is clear.",
                    },
                    {
                        "path": "src/lock.py",
                        "line": 14,
                        "side": "RIGHT",
                        "body": "Lock leaks on the timeout path\n\n"
                        "The timeout branch returns before releasing the lock.",
                    },
                ],
            },
            payload,
        )

    def test_a_pull_request_over_githubs_diff_limit_is_drafted_from_the_diff_its_review_read(self) -> None:
        # The diff endpoint refuses it, so its lines are read as prepare read them for the review: from GitHub's files
        # API, the configuration naming no checkout for the repository.
        github = FakeGitHub(diff_refusal=OVER_LIMIT)
        code, lines = self.review(github, "--version", "3", "F002", "v3 F001")
        self.assertEqual(0, code, lines)
        self.assertEqual(
            [
                "COMMENT F002 src/retry.py:5 Name the retry limit Name the retry limit so its purpose is clear.",
                "COMMENT v3 F001 src/lock.py:14 Lock leaks on the timeout path The timeout branch returns before "
                "releasing the lock.",
            ],
            lines[1:3],
        )
        self.assertEqual([], github.writes())

    def test_a_pull_request_over_githubs_diff_limit_whose_files_github_lists_in_part_is_refused_naming_the_limit(
        self,
    ) -> None:
        github = FakeGitHub(diff_refusal=OVER_LIMIT, files=[FILES[0][:1]])
        self.assert_refused(
            github,
            self.review(github, "--version", "3", "F002"),
            f"{REPOSITORY}#{PULL} is over GitHub's diff limit of 300 files",
            "lists 1 of its 2 changed files",
            f"set checkout_path for {REPOSITORY}",
        )

    def test_the_diff_is_read_through_the_repository_s_configured_checkout_as_prepare_reads_it(self) -> None:
        # Over GitHub's limit read_pull_diff takes the diff from git in the checkout the configuration names, so the
        # repository's checkout_path reaches it, with the pull request GitHub gave.
        checkout = self.root / "checkout with spaces"
        config = json.loads(self.config.read_text(encoding="utf-8"))
        config["repositories"][REPOSITORY]["checkout_path"] = str(checkout)
        write_config(config, self.config)
        reads: list[tuple[Any, ...]] = []

        def read(repository: str, number: int, pull: dict[str, Any], given: Path | None, services: Any) -> PullDiff:
            reads.append((repository, number, pull["headRefOid"], given))
            return PullDiff(DIFF, 0)

        github = FakeGitHub(diff_refusal=OVER_LIMIT)
        with mock.patch.object(review_post, "read_pull_diff", read):
            code, lines = self.review(github, "--version", "3", "F002")
        self.assertEqual(0, code, lines)
        self.assertEqual([(REPOSITORY, int(PULL), HEAD, checkout)], reads)

    def test_a_git_failure_reading_the_diff_in_the_checkout_is_one_failed_line_with_nothing_written(self) -> None:
        # git in the checkout raises GitError, a RuntimeError, where it cannot start or finish.
        def read(repository: str, number: int, pull: dict[str, Any], given: Path | None, services: Any) -> PullDiff:
            raise GitError("git diff did not finish in the checkout")

        github = FakeGitHub(diff_refusal=OVER_LIMIT)
        with mock.patch.object(review_post, "read_pull_diff", read):
            self.assert_refused(
                github, self.review(github, "--version", "3", "F002"), "git diff did not finish in the checkout"
            )

    def test_post_with_the_drafts_digest_creates_a_pending_review_whose_payload_has_no_event(self) -> None:
        _, draft = self.review(FakeGitHub(), "--version", "3", "F001", "F002")
        digest = draft[-1].removeprefix("DIGEST ")
        github = FakeGitHub()
        code, lines = self.review(github, "--version", "3", "--post", digest, "F001", "F002")
        self.assertEqual(0, code, lines)
        self.assertEqual(draft[1:], lines[1:-2])
        self.assertEqual(f"PENDING 77 {REVIEW_ANSWER['html_url']}", lines[-2])
        posts = github.writes()
        self.assertEqual(1, len(posts), posts)
        request = payload_path(lines[0])
        self.assertEqual(
            ["gh", "api", "--method", "POST", f"repos/{REPOSITORY}/pulls/{PULL}/reviews", "--input", str(request)],
            posts[0],
        )
        payload = self.sent_payload(github)
        self.assertNotIn("event", payload)
        self.assertEqual({"commit_id", "comments"}, set(payload))
        self.assertEqual(request.read_text(encoding="utf-8"), github.sent[0])
        destination = f"repos/{REPOSITORY}/pulls/{PULL}/reviews\n"
        self.assertEqual(digest, hashlib.sha256((destination + github.sent[0]).encode("utf-8")).hexdigest())

    def test_a_post_prints_each_comments_node_id_beside_the_finding_it_came_from(self) -> None:
        github = FakeGitHub(
            pending=posted(
                held("PRRC_two", "src/retry.py", 5, F002_BODY), held("PRRC_one", "src/lock.py", 14, F001_BODY)
            )
        )
        code, lines = self.review(github, "--version", "3", "--post", self.digest("F001", "v3 F002"), "F001", "v3 F002")
        self.assertEqual(0, code, lines)
        self.assertEqual(
            [
                f"PENDING 77 {REVIEW_ANSWER['html_url']}",
                "POSTED F001 src/lock.py:14 PRRC_one",
                "POSTED v3 F002 src/retry.py:5 PRRC_two",
            ],
            lines[-3:],
        )
        self.assertEqual(1, len(github.writes()), github.calls)

    def test_a_read_that_fails_at_length_after_the_post_names_it_on_one_line_cut_after_500_characters(self) -> None:
        github = FailingAfterThePost()
        code, lines = self.review(github, "--version", "3", "--post", self.digest("F001"), "F001")
        self.assertEqual(0, code, lines)
        self.assertEqual(
            f"UNLISTED the pending review was created, but its comments' node IDs were not read: {CUT_REASON}",
            lines[-1],
        )

    def test_a_gh_failure_at_length_is_its_reason_on_one_line_cut_after_500_characters(self) -> None:
        github = FailingAtLength()
        code, lines = self.review(github, "--version", "3", "F001")
        self.assertEqual((1, [f"FAILED {CUT_REASON}"]), (code, lines))

    def test_a_read_that_fails_after_the_post_still_prints_pending_and_names_the_failure(self) -> None:
        github = FakeGitHub(failing_reads=True)
        code, lines = self.review(github, "--version", "3", "--post", self.digest("F001"), "F001")
        self.assertEqual(0, code, lines)
        self.assertEqual(f"PENDING 77 {REVIEW_ANSWER['html_url']}", lines[-2])
        self.assertTrue(lines[-1].startswith("UNLISTED the pending review was created, but "), lines)
        self.assertIn("was not found", lines[-1])
        self.assertEqual(1, len(github.writes()), github.calls)

    def test_a_comment_held_with_another_body_is_unlisted_rather_than_guessed(self) -> None:
        crlf = F001_BODY.replace("\n", "\r\n")
        github = FakeGitHub(
            pending=posted(held("PRRC_one", "src/lock.py", 14, crlf), held("PRRC_two", "src/retry.py", 5, F002_BODY))
        )
        code, lines = self.review(github, "--version", "3", "--post", self.digest("F001", "F002"), "F001", "F002")
        self.assertEqual(0, code, lines)
        self.assertEqual("POSTED F002 src/retry.py:5 PRRC_two", lines[-2])
        self.assertEqual(
            "UNLISTED F001 matches no comment of pending review 77 by path, line, and body; give edit its node ID",
            lines[-1],
        )
        self.assertNotIn("PRRC_one", "\n".join(lines))

    def test_findings_on_one_line_are_told_apart_by_body_and_identical_ones_in_order(self) -> None:
        path = self.findings_file(
            [
                self.audit_finding("A001", "src/lock.py", 13, "First."),
                self.audit_finding("A002", "src/lock.py", 13, "Second."),
                self.audit_finding("A003", "src/lock.py", 13, "First."),
            ]
        )
        github = FakeGitHub(
            pending=posted(
                held("PRRC_b", "src/lock.py", 13, "Second."),
                held("PRRC_a", "src/lock.py", 13, "First."),
                held("PRRC_c", "src/lock.py", 13, "First."),
            )
        )
        _, draft = self.review(FakeGitHub(), "--findings-file", str(path), "A001", "A002", "A003")
        code, lines = self.review(github, "--findings-file", str(path), "--post", draft[-1][7:], "A001", "A002", "A003")
        self.assertEqual(0, code, lines)
        self.assertEqual(
            [
                "POSTED A001 src/lock.py:13 PRRC_a",
                "POSTED A002 src/lock.py:13 PRRC_b",
                "POSTED A003 src/lock.py:13 PRRC_c",
            ],
            lines[-3:],
        )

    def test_findings_no_comment_matches_are_named_together_on_one_unlisted_line(self) -> None:
        crlf = {name: body.replace("\n", "\r\n") for name, body in (("F001", F001_BODY), ("F002", F002_BODY))}
        github = FakeGitHub(
            pending=posted(
                held("PRRC_one", "src/lock.py", 14, crlf["F001"]), held("PRRC_two", "src/retry.py", 5, crlf["F002"])
            )
        )
        code, lines = self.review(github, "--version", "3", "--post", self.digest("F001", "F002"), "F001", "F002")
        self.assertEqual(0, code, lines)
        self.assertEqual(f"PENDING 77 {REVIEW_ANSWER['html_url']}", lines[-2])
        self.assertEqual(
            "UNLISTED F001, F002 match no comment of pending review 77 by path, line, and body; give edit its node ID",
            lines[-1],
        )

    def test_a_review_not_found_or_read_only_in_part_is_unlisted(self) -> None:
        one = held("PRRC_one", "src/lock.py", 14, F001_BODY)
        for name, pending, reason in (
            ("another review", posted(one, review=78), "no pending review 77 of yours"),
            ("another author's", posted(one, mine=False), "no pending review 77 of yours"),
            ("more than a hundred comments", posted(one, more=True), "more than 100 comments"),
            (
                "a node ID another review of yours lists",
                [*posted(held("PRRC_one", "src/retry.py", 5, F002_BODY), review=76), *posted(one)],
                "PRRC_one is listed twice",
            ),
            (
                "two reviews of yours with that ID",
                [*posted(one), *posted(held("PRRC_two", "src/lock.py", 14, F001_BODY))],
                "databaseId 77 is listed for more than one pending review of yours",
            ),
        ):
            with self.subTest(name):
                code, lines = self.review(
                    FakeGitHub(pending=pending), "--version", "3", "--post", self.digest("F001"), "F001"
                )
                self.assertEqual(0, code, lines)
                self.assertEqual(f"PENDING 77 {REVIEW_ANSWER['html_url']}", lines[-2])
                self.assertTrue(lines[-1].startswith("UNLISTED the pending review was created, but "), lines)
                self.assertIn(reason, lines[-1])
                self.assertNotIn("POSTED", "\n".join(lines))

    def test_an_answer_repeating_a_node_id_or_listing_no_node_id_prints_no_posted_line(self) -> None:
        path = self.findings_file(
            [
                self.audit_finding("A001", "src/lock.py", 13, "First."),
                self.audit_finding("A002", "src/lock.py", 13, "Second."),
            ]
        )
        _, draft = self.review(FakeGitHub(), "--findings-file", str(path), "A001", "A002")
        for name, first, reason in (
            ("one node ID twice", "PRRC_a", "PRRC_a is listed twice"),
            ("an ID that is no node ID", "PRRC a", "must be a GraphQL node ID"),
        ):
            with self.subTest(name):
                github = FakeGitHub(
                    pending=posted(
                        held(first, "src/lock.py", 13, "First."), held("PRRC_a", "src/lock.py", 13, "Second.")
                    )
                )
                code, lines = self.review(github, "--findings-file", str(path), "--post", draft[-1][7:], "A001", "A002")
                self.assertEqual(0, code, lines)
                self.assertEqual(f"PENDING 77 {REVIEW_ANSWER['html_url']}", lines[-2])
                self.assertTrue(lines[-1].startswith("UNLISTED the pending review was created, but "), lines)
                self.assertIn(reason, lines[-1])
                self.assertNotIn("POSTED", "\n".join(lines))
                self.assertEqual(1, len(github.writes()), github.calls)

    def digest(self, *findings: str) -> str:
        """The digest a draft of review v3's `findings` prints."""
        _, draft = self.review(FakeGitHub(), "--version", "3", *findings)
        return draft[-1].removeprefix("DIGEST ")

    def test_post_with_another_digest_sends_nothing(self) -> None:
        github = FakeGitHub()
        result = self.review(github, "--version", "3", "--post", "0" * 64, "F001")
        self.assert_refused(github, result, "not " + "0" * 64, "run without --post")

    def test_a_digest_drafted_for_one_pull_request_is_refused_for_another_with_the_same_head(self) -> None:
        # The findings file names the placeholder pair, so it is taken for either pull request, which both have HEAD
        # and add the same lines: only the destination in the digest tells them apart.
        path = self.findings_file([self.audit_finding("A001", "src/lock.py", 13, "Release it.")])
        _, draft = self.run_post(
            FakeGitHub(), "review", "--repository", REPOSITORY, "--pull", "12", "--findings-file", str(path), "A001"
        )
        self.assertEqual(f"{REPOSITORY}#12", draft[0].split(" ")[1])
        github = FakeGitHub(pull="13")
        result = self.run_post(
            github,
            "review",
            "--repository",
            REPOSITORY,
            "--pull",
            "13",
            "--findings-file",
            str(path),
            "--post",
            draft[-1][7:],
            "A001",
        )
        self.assert_refused(github, result, "run without --post")

    def test_post_refuses_a_configuration_named_with_config(self) -> None:
        github = FakeGitHub()
        error = io.StringIO()
        arguments = ["--config", str(self.config), "review", "--repository", REPOSITORY, "--pull", PULL]
        with contextlib.redirect_stderr(error), self.assertRaises(SystemExit) as raised:
            review_post.main([*arguments, "--version", "3", "--post", "0" * 64, "F001"], github)
        self.assertEqual(2, raised.exception.code)
        self.assertIn("never --config", error.getvalue())
        self.assertEqual([], github.calls)

    def test_a_post_whose_answer_is_lost_says_its_outcome_is_unknown(self) -> None:
        _, draft = self.review(FakeGitHub(), "--version", "3", "F001")
        github = FakeGitHub(failing_writes=True)
        code, lines = self.review(github, "--version", "3", "--post", draft[-1][7:], "F001")
        self.assertEqual(1, code, lines)
        self.assertEqual(1, len(lines), lines)
        self.assertTrue(lines[0].startswith("FAILED HTTP 502: Bad Gateway"), lines)
        self.assertIn("the outcome of this POST request is unknown", lines[0])
        self.assertEqual(1, len(github.writes()), github.calls)

    def test_a_post_whose_answer_is_lost_at_length_still_ends_saying_its_outcome_is_unknown(self) -> None:
        # The note is what tells the user to check the pull request before posting again, so gh's long stderr
        # is cut before it and the note is kept whole.
        _, draft = self.review(FakeGitHub(), "--version", "3", "F001")
        github = FailingWritesAtLength()
        code, lines = self.review(github, "--version", "3", "--post", draft[-1][7:], "F001")
        cut = ("HTTP 502: Bad Gateway " * 30)[:500].rstrip() + "..."
        note = "(the outcome of this POST request is unknown: GitHub may have applied it, so check before repeating it)"
        self.assertEqual((1, [f"FAILED {cut} {note}"]), (code, lines))
        self.assertEqual(1, len(github.writes()), github.calls)

    def test_a_sent_review_whose_answer_cannot_be_read_says_it_was_sent(self) -> None:
        _, draft = self.review(FakeGitHub(), "--version", "3", "F001")
        github = FakeGitHub(review={"state": "PENDING", "html_url": "u"})
        code, lines = self.review(github, "--version", "3", "--post", draft[-1][7:], "F001")
        self.assertEqual(1, code, lines)
        self.assertEqual(1, len(lines), lines)
        self.assertTrue(lines[0].startswith("FAILED the outcome of this request is unknown: it was sent"), lines)
        self.assertIn("review.id", lines[0])
        self.assertIn("check the pull request", lines[0])
        self.assertEqual(1, len(github.writes()), github.calls)

    def test_a_repository_the_configuration_does_not_name_is_refused_before_github_is_asked(self) -> None:
        github = FakeGitHub()
        result = self.run_post(github, "review", "--repository", "example/two", "--pull", PULL, "--version", "3", "F1")
        self.assert_refused(github, result, "example/two is not a configured repository")
        self.assertEqual([], github.calls)

    def test_an_id_the_record_does_not_hold_is_refused_before_github_is_asked(self) -> None:
        github = FakeGitHub()
        self.assert_refused(github, self.review(github, "--version", "3", "F001", "F009"), "has no finding F009")
        self.assertEqual([], github.calls)

    def test_a_label_of_another_version_a_repeated_finding_and_a_missing_review_are_refused(self) -> None:
        for arguments, reason in (
            (("--version", "3", "v2 F001"), "names review v2, not v3"),
            (("--version", "3", "F001", "v3 F001"), "F001, v3 F001 name one finding more than once"),
            (("--version", "9", "F001"), "has no review v9"),
            (("--version", "3", "lock"), "is not a finding ID"),
        ):
            with self.subTest(arguments=arguments):
                github = FakeGitHub()
                self.assert_refused(github, self.review(github, *arguments), reason)
                self.assertEqual([], github.calls)

    def test_a_record_whose_head_is_not_the_pull_requests_head_now_is_refused(self) -> None:
        github = FakeGitHub(heads=(OTHER_HEAD,))
        self.assert_refused(
            github,
            self.review(github, "--version", "3", "F001"),
            f"review v3 reviewed {HEAD}, but {REPOSITORY}#{PULL}'s head is now {OTHER_HEAD}",
            "review it again",
        )

    def test_a_head_that_moves_while_the_diff_is_read_is_refused(self) -> None:
        github = FakeGitHub(heads=(HEAD, OTHER_HEAD))
        self.assert_refused(github, self.review(github, "--version", "3", "F001"), "moved from", "while its diff")

    def test_a_finding_on_a_line_the_pull_request_does_not_add_is_refused_naming_each(self) -> None:
        github = FakeGitHub(diff=DIFF_KEEPING_14)
        self.assert_refused(
            github,
            self.review(github, "--version", "3", "F001", "F002"),
            "F001 is on src/lock.py:14",
            f"a line {REPOSITORY}#{PULL} does not add or change at {HEAD}",
        )
        github = FakeGitHub(diff=DIFF.split("diff --git a/src/retry.py")[0])
        self.assert_refused(
            github,
            self.review(github, "--version", "3", "F002"),
            "F002 is on src/retry.py:5",
            f"a line {REPOSITORY}#{PULL} does not add or change at {HEAD}",
        )

    def test_a_finding_on_a_binary_is_refused_as_a_file_level_finding_naming_the_remedy(self) -> None:
        # A finding on a binary the review cannot read names its line 1, which the diff does not show, so no review
        # comment can hold it: the refusal says so, and how to leave it, beside any other finding off an added line.
        dll = self.audit_finding("A001", "native/Foo.dll", 1, "Re-added.")
        off = self.audit_finding("A002", "src/lock.py", 12, "Kept.")
        path = self.findings_file([dll, off])
        github = FakeGitHub(diff=DIFF_WITH_BINARY)
        self.assert_refused(
            github,
            self.review(github, "--findings-file", str(path), "A001", "A002"),
            "A001 is on native/Foo.dll:1, a file whose diff shows no line, such as a binary, which a review comment "
            "cannot be placed on: post it by hand as a comment on the file",
            "A002 is on src/lock.py:12",
            f"a line {REPOSITORY}#{PULL} does not add or change at {HEAD}",
        )
        github = FakeGitHub(diff=DIFF_WITH_BINARY)
        refused = self.review(github, "--findings-file", str(self.findings_file([dll])), "A001")
        self.assert_refused(github, refused, "a file whose diff shows no line")
        self.assertNotIn("does not add or change", refused[1][0])

    def test_a_finding_on_a_binary_only_renamed_or_given_another_mode_names_the_remedy_too(self) -> None:
        path = self.findings_file([self.audit_finding("A001", "native/Foo.dll", 1, "Moved.")])
        for change, block in UNCHANGED_BINARY.items():
            with self.subTest(change=change):
                github = FakeGitHub(diff=DIFF + block)
                refused = self.review(github, "--findings-file", str(path), "A001")
                self.assert_refused(github, refused, "post it by hand as a comment on the file")
                self.assertNotIn("does not add or change", refused[1][0])

    def test_a_pull_request_that_is_not_open_is_refused(self) -> None:
        github = FakeGitHub(state="closed", merged_at="2026-01-01T00:00:00Z")
        self.assert_refused(github, self.review(github, "--version", "3", "F001"), f"{REPOSITORY}#{PULL} is merged")

    def test_a_findings_file_with_the_audit_placeholder_is_taken_for_the_named_pull_request(self) -> None:
        path = self.findings_file([self.audit_finding("A001", "src/retry.py", 5, "Name it.\n\nRecommendation: do.")])
        github = FakeGitHub(pending=posted(held("PRRC_a", "src/retry.py", 5, "Name it.\n\nRecommendation: do.")))
        code, lines = self.review(github, "--findings-file", str(path), "A001")
        self.assertEqual(0, code, lines)
        self.assertEqual("COMMENT A001 src/retry.py:5 Name it. Recommendation: do.", lines[1])
        _, after = self.review(github, "--findings-file", str(path), "--post", lines[-1][7:], "A001")
        self.assertEqual("Name it.\n\nRecommendation: do.", self.sent_payload(github)["comments"][0]["body"])
        self.assertTrue(after[-2].startswith("PENDING 77 "), after)
        self.assertEqual("POSTED A001 src/retry.py:5 PRRC_a", after[-1])

    def test_a_findings_file_naming_the_same_pull_request_is_taken(self) -> None:
        finding = self.audit_finding("A001", "src/retry.py", 5, "Body.")
        path = self.findings_file([finding], repository=REPOSITORY, pull_number=int(PULL))
        code, lines = self.review(FakeGitHub(), "--findings-file", str(path), "A001")
        self.assertEqual(0, code, lines)

    def test_a_findings_file_naming_any_other_pair_is_refused(self) -> None:
        finding = self.audit_finding("A001", "src/retry.py", 5, "Body.")
        for fields, named in (
            ({"repository": "review-document.local/other"}, "review-document.local/other#1"),
            ({"pull_number": 2}, "review-document.local/skill-audit#2"),
            ({"repository": "example/two", "pull_number": 12}, "example/two#12"),
            ({"repository": REPOSITORY, "pull_number": 13}, "example/one#13"),
        ):
            with self.subTest(fields=fields):
                github = FakeGitHub()
                path = self.findings_file([finding], **fields)
                self.assert_refused(github, self.review(github, "--findings-file", str(path), "A001"), named)
                self.assertEqual([], github.calls)

    def test_a_findings_file_finding_chosen_twice_is_refused_before_github_is_asked(self) -> None:
        path = self.findings_file([self.audit_finding("A001", "src/lock.py", 13, "Release it.")])
        github = FakeGitHub()
        result = self.review(github, "--findings-file", str(path), "A001", "A001")
        self.assert_refused(github, result, "A001 name one finding more than once")
        self.assertEqual([], github.calls)

    def test_a_finding_key_holding_the_separator_reads_as_one_finding(self) -> None:
        path = str(self.findings_file([self.audit_finding("A, B", "src/lock.py", 13, "Release it.")]))
        github = FakeGitHub()
        for names, reason in (
            (("A, B", "A, B"), 'each finding is chosen once; "A, B" name one finding more than once'),
            (("C, D", "E"), 'has no finding "C, D", E'),
        ):
            with self.subTest(names=names):
                self.assert_refused(github, self.review(github, "--findings-file", path, *names), reason)
        self.assertEqual([], github.calls)

    def test_an_unlisted_finding_whose_key_holds_the_separator_reads_as_one_finding(self) -> None:
        chosen = [review_post.Chosen(name, "src/lock.py", 13, "Body.") for name in ("A, B", "C")]
        client = mock.Mock(spec=GitHubClient)
        client.posted_review_comments.return_value = []
        lines = review_post.posted(client, REPOSITORY, 7, 77, chosen)
        self.assertEqual(
            'UNLISTED "A, B", C match no comment of pending review 77 by path, line, and body; give edit its node ID',
            lines[-1],
        )

    def test_a_findings_file_measured_at_another_head_or_lacking_a_key_is_refused(self) -> None:
        finding = self.audit_finding("A001", "src/retry.py", 5, "Body.")
        github = FakeGitHub()
        path = self.findings_file([finding], head_sha=OTHER_HEAD)
        self.assert_refused(
            github, self.review(github, "--findings-file", str(path), "A001"), f"measured at {OTHER_HEAD}"
        )
        github = FakeGitHub()
        path = self.findings_file([finding])
        self.assert_refused(github, self.review(github, "--findings-file", str(path), "A002"), "has no finding A002")
        self.assertEqual([], github.calls)

    def test_a_finding_citing_other_code_names_it_in_a_last_code_span_paragraph(self) -> None:
        cited = self.audit_finding("A001", "src/lock.py", 13, "Body.")
        cited["cited"] = {"path": "src/a `@team`.py", "line": 3, "end_line": 5}
        own = self.audit_finding("A002", "src/lock.py", 14, "Other.")
        own["cited"] = {"path": "src/lock.py", "line": 14}
        path = self.findings_file([cited, own])
        code, draft = self.review(FakeGitHub(), "--findings-file", str(path), "A001", "A002")
        self.assertEqual(0, code, draft)
        github = FakeGitHub()
        code, lines = self.review(github, "--findings-file", str(path), "--post", draft[-1][7:], "A001", "A002")
        self.assertEqual(0, code, lines)
        self.assertEqual(
            ["Body.\n\nCited: ``src/a `@team`.py:3-5``", "Other."],
            [comment["body"] for comment in self.sent_payload(github)["comments"]],
        )

    def test_a_cited_path_holding_backticks_or_a_mention_stays_inside_its_code_span(self) -> None:
        # GitHub links no mention inside a code span, and a span ends only at a run of backticks as long as its fence.
        rendered = {
            "src/```.py": "````src/```.py:2````",
            "`lead.py": "`` `lead.py:2 ``",
            "trail.py`": "``trail.py`:2``",
            "src/\uff20team.py": "`src/\uff20team.py:2`",
            "src/@team.py": "`src/@team.py:2`",
            "@team/a.py": "`@team/a.py:2`",
        }
        findings = []
        for index, relative in enumerate(rendered, start=1):
            finding = self.audit_finding(f"A{index:03}", "src/lock.py", 13, "Body.")
            finding["cited"] = {"path": relative, "line": 2}
            findings.append(finding)
        names = [f"A{index:03}" for index in range(1, len(rendered) + 1)]
        path = self.findings_file(findings)
        code, draft = self.review(FakeGitHub(), "--findings-file", str(path), *names)
        self.assertEqual(0, code, draft)
        github = FakeGitHub()
        code, lines = self.review(github, "--findings-file", str(path), "--post", draft[-1][7:], *names)
        self.assertEqual(0, code, lines)
        bodies = [comment["body"] for comment in self.sent_payload(github)["comments"]]
        for (relative, span), body in zip(rendered.items(), bodies, strict=True):
            with self.subTest(path=relative):
                self.assertEqual(f"Body.\n\nCited: {span}", body)
                fence = span[: len(span) - len(span.lstrip("`"))]
                inside = span[len(fence) : -len(fence)]
                self.assertTrue(span.endswith(fence), span)
                self.assertNotIn(fence, inside, "nothing inside ends the span early")
                self.assertIn(relative, inside)

    def test_a_saved_record_s_finding_citing_other_code_is_posted_with_its_cited_paragraph(self) -> None:
        versions = copy.deepcopy(test_review_fixture.VERSIONS)
        timeout, retry = versions[2]["findings"]
        timeout["cited"] = {"path": "src/lock.py", "line": 14}
        retry["cited"] = {"path": "src/limits.py", "line": 7, "end_line": 9}
        shutil.rmtree(self.archive)
        with mock.patch.object(test_review_fixture, "VERSIONS", versions):
            test_review_fixture.commit_fixture(self.archive)
        code, draft = self.review(FakeGitHub(), "--version", "3", "F001", "F002")
        self.assertEqual(0, code, draft)
        github = FakeGitHub()
        code, lines = self.review(github, "--version", "3", "--post", draft[-1][7:], "F001", "F002")
        self.assertEqual(0, code, lines)
        own, elsewhere = (comment["body"] for comment in self.sent_payload(github)["comments"])
        self.assertNotIn("Cited:", own, "a finding citing its own line adds nothing")
        self.assertTrue(elsewhere.endswith("\n\nCited: `src/limits.py:7-9`"), elsewhere)

    def test_a_chosen_finding_with_only_its_severity_label_is_refused_naming_it(self) -> None:
        path = self.findings_file([self.audit_finding("A001", "src/lock.py", 13, "MUST FIX:")])
        github = FakeGitHub()
        self.assert_refused(
            github, self.review(github, "--findings-file", str(path), "A001"), "A001 has no text but its severity label"
        )
        versions = copy.deepcopy(test_review_fixture.VERSIONS)
        timeout, _ = versions[2]["findings"]
        timeout.pop("title", None)
        timeout["body"] = "MUST FIX:"
        shutil.rmtree(self.archive)
        with mock.patch.object(test_review_fixture, "VERSIONS", versions):
            test_review_fixture.commit_fixture(self.archive)
        github = FakeGitHub()
        self.assert_refused(
            github, self.review(github, "--version", "3", "F001"), "F001 has no text but its severity label"
        )

    def test_the_cited_paragraph_counts_toward_the_body_limit(self) -> None:
        finding = {"path": "src/lock.py", "line": 13, "cited": {"path": "src/other.py", "line": 2}}
        cited = "\n\nCited: `src/other.py:2`"
        fits = "x" * (review_post.BODY_LIMIT - len(cited))
        self.assertEqual(fits + cited, review_post.comment_body("A001", None, fits, finding))
        with self.assertRaisesRegex(review_post.PostError, "A001's comment is 65537 characters, more than the 65536"):
            review_post.comment_body("A001", None, fits + "x", finding)
        self.assertEqual(fits + "x", review_post.comment_body("A001", None, fits + "x"))

    def test_a_body_with_backslashes_and_backticks_arrives_unchanged(self) -> None:
        body = 'Use `re.compile(r"\\d+\\\\")`, not "\\n" in ```python\nprint("\\t")\n```.\n\n$HOME `$(x)` \\'
        path = self.findings_file([self.audit_finding("A001", "src/lock.py", 13, body)])
        _, draft = self.review(FakeGitHub(), "--findings-file", str(path), "A001")
        github = FakeGitHub()
        code, lines = self.review(github, "--findings-file", str(path), "--post", draft[-1][7:], "A001")
        self.assertEqual(0, code, lines)
        self.assertEqual(body, self.sent_payload(github)["comments"][0]["body"])

    def test_a_draft_line_shows_each_format_character_and_the_request_holds_it(self) -> None:
        body = "Compare \u202euser\u202c with \u2066admin\u2069 and a\u200bb."
        path = self.findings_file([self.audit_finding("A001", "src/lock.py", 13, body)])
        code, draft = self.review(FakeGitHub(), "--findings-file", str(path), "A001")
        self.assertEqual(0, code, draft)
        self.assertEqual(
            "COMMENT A001 src/lock.py:13 Compare \\u202euser\\u202c with \\u2066admin\\u2069 and a\\u200bb.",
            draft[1],
        )
        self.assertTrue(draft[1].isascii(), draft[1])
        request = json.loads(payload_path(draft[0]).read_text(encoding="utf-8"))
        self.assertEqual(body, request["comments"][0]["body"])
        github = FakeGitHub()
        code, lines = self.review(github, "--findings-file", str(path), "--post", draft[-1][7:], "A001")
        self.assertEqual(0, code, lines)
        self.assertEqual(body, self.sent_payload(github)["comments"][0]["body"])

    def test_an_edits_body_line_shows_each_format_character_and_the_request_holds_it(self) -> None:
        body = "Use \u202ereturn\u202c here."
        code, draft = self.edit(FakeGitHub(), body.encode("utf-8"))
        self.assertEqual(0, code, draft)
        self.assertEqual("BODY Use \\u202ereturn\\u202c here.", draft[2])
        request = json.loads(payload_path(draft[0]).read_text(encoding="utf-8"))
        self.assertEqual(body, request["variables"]["body"])

    def test_one_leading_severity_label_is_removed_from_a_title_and_a_body(self) -> None:
        body = "**MUST FIX**: Release it.\n\nRecommendation: SHOULD_FIX: keep this one."
        path = self.findings_file([self.audit_finding("A001", "src/lock.py", 13, body)])
        _, lines = self.review(FakeGitHub(), "--findings-file", str(path), "A001")
        self.assertEqual("COMMENT A001 src/lock.py:13 Release it. Recommendation: SHOULD_FIX: keep this one.", lines[1])

    def test_label_forms_the_renderers_write_are_removed_once_and_prose_is_kept(self) -> None:
        for text, kept in (
            ("MUST_FIX: Release it.", "Release it."),
            ("SHOULD FIX: Check it.", "Check it."),
            ("**SUGGESTION** Name it.", "Name it."),
            ("**MUST FIX:** Release it.", "Release it."),
            ("[SUGGESTIONS] — Name it.", "Name it."),
            ("MUST_FIX: SHOULD_FIX: once.", "SHOULD_FIX: once."),
            ("Suggestions for naming the retry limit.", "Suggestions for naming the retry limit."),
            ("SUGGESTION is a word here.", "SUGGESTION is a word here."),
            ("must_fix: lower case is prose.", "must_fix: lower case is prose."),
            ("Note MUST_FIX: later.", "Note MUST_FIX: later."),
        ):
            with self.subTest(text=text):
                self.assertEqual(kept, review_post.without_label(text))

    def test_a_finding_with_only_a_label_is_refused(self) -> None:
        github = FakeGitHub()
        path = self.findings_file([self.audit_finding("A001", "src/lock.py", 13, "MUST_FIX:")])
        self.assert_refused(github, self.review(github, "--findings-file", str(path), "A001"), "has no text")

    def test_an_edit_goes_through_the_graphql_mutation_with_the_comments_node_id(self) -> None:
        body = "SUGGESTION: Rename `x` to `count`, as in C:\\path.\n"
        code, draft = self.edit(FakeGitHub(), body.encode("utf-8"))
        self.assertEqual(0, code, draft)
        self.assertEqual([f"EDIT {NODE} src/lock.py:14", "BODY Rename `x` to `count`, as in C:\\path."], draft[1:3])
        github = FakeGitHub()
        code, lines = self.edit(github, body.encode("utf-8"), "--post", draft[-1][7:])
        self.assertEqual(0, code, lines)
        self.assertEqual(f"EDITED {NODE}", lines[-1])
        request = payload_path(lines[0])
        self.assertEqual([["gh", "api", "graphql", "--input", str(request)]], github.writes())
        self.assertEqual(
            {
                "query": UPDATE_COMMENT_MUTATION,
                "variables": {"id": NODE, "body": "Rename `x` to `count`, as in C:\\path.\n"},
            },
            self.sent_payload(github),
        )

    def test_an_edit_of_a_malformed_node_id_is_refused_without_a_graphql_call(self) -> None:
        github = FakeGitHub()
        result = self.edit(github, b"Text.", comment="bad id; query")
        self.assert_refused(github, result, "'bad id; query' is not a GraphQL node ID")
        self.assertEqual([], [call for call in github.calls if "graphql" in call])

    def test_a_sent_edit_whose_answer_cannot_be_read_says_it_was_sent(self) -> None:
        _, draft = self.edit(FakeGitHub(), b"Text.")
        github = FakeGitHub(edited={"data": {"updatePullRequestReviewComment": None}})
        code, lines = self.edit(github, b"Text.", "--post", draft[-1][7:])
        self.assertEqual(1, code, lines)
        self.assertEqual(1, len(lines), lines)
        self.assertTrue(lines[0].startswith("FAILED the outcome of this request is unknown: it was sent"), lines)
        self.assertIn("updatePullRequestReviewComment", lines[0])
        self.assertEqual(1, len(github.writes()), github.calls)

    def test_an_edit_digest_drafted_for_one_pull_request_is_refused_for_another(self) -> None:
        # The fake's pending review holds the comment for either pull request, so only the destination in the digest
        # tells the two edits apart.
        _, draft = self.edit(FakeGitHub(), b"Text.")
        self.assertEqual(f"{REPOSITORY}#{PULL}", draft[0].split(" ")[1])
        github = FakeGitHub(pull="13")
        result = self.edit(github, b"Text.", "--post", draft[-1][7:], pull="13")
        self.assert_refused(github, result, "run without --post")

    def test_an_edits_digest_covers_its_body(self) -> None:
        _, draft = self.edit(FakeGitHub(), b"First text.")
        github = FakeGitHub()
        self.assert_refused(github, self.edit(github, b"Other text.", "--post", draft[-1][7:]), "run without --post")

    def test_an_edit_of_a_comment_not_in_the_users_pending_review_is_refused(self) -> None:
        for pending, reason in (
            (
                [
                    {
                        "viewerDidAuthor": True,
                        "comments": {"pageInfo": {"hasNextPage": False}, "nodes": [comment("OTHER")]},
                    }
                ],
                "is not a comment of your pending review",
            ),
            (
                [{"viewerDidAuthor": False, "comments": {"pageInfo": {"hasNextPage": False}, "nodes": [comment()]}}],
                "is not a comment of your pending review",
            ),
            ([], "is not a comment of your pending review"),
            (
                [
                    {
                        "viewerDidAuthor": True,
                        "comments": {"pageInfo": {"hasNextPage": True}, "nodes": [comment("OTHER")]},
                    }
                ],
                "more than 100 comments",
            ),
        ):
            with self.subTest(reason=reason, pending=pending):
                github = FakeGitHub(pending=pending)
                self.assert_refused(github, self.edit(github, b"Text."), NODE, reason)

    def test_an_edit_is_refused_when_the_pending_reviews_repeat_a_node_id_or_list_no_node_id(self) -> None:
        def mine(*nodes: dict[str, Any]) -> dict[str, Any]:
            return {"viewerDidAuthor": True, "comments": {"pageInfo": {"hasNextPage": False}, "nodes": list(nodes)}}

        for name, pending, reason in (
            ("twice in one review", [mine(comment(), comment(line=20))], f"nodes[1].id {NODE} is listed twice"),
            ("in two reviews", [mine(comment()), mine(comment(line=20))], f"nodes[0].id {NODE} is listed twice"),
            ("another ID twice", [mine(comment("OTHER"), comment(), comment("OTHER"))], "OTHER is listed twice"),
            ("an ID with a space", [mine(comment("PRRC a"), comment())], "must be a GraphQL node ID"),
            ("an ID after the one found", [mine(comment(), comment("PRRC a"))], "must be a GraphQL node ID"),
        ):
            with self.subTest(name):
                github = FakeGitHub(pending=pending)
                self.assert_refused(github, self.edit(github, b"Text.", "--post", "0" * 64), reason)

    def test_an_edit_finds_its_comment_past_the_first_in_the_viewers_second_review(self) -> None:
        pending = [
            *posted(comment("PRRC_first"), review=76),
            *posted(comment("PRRC_second"), comment(path="src/retry.py", line=5)),
        ]
        code, draft = self.edit(FakeGitHub(pending=pending), b"Text.")
        self.assertEqual(0, code, draft)
        self.assertEqual(f"EDIT {NODE} src/retry.py:5", draft[1])

    def test_an_edit_is_refused_for_an_unconfigured_repository_a_closed_pull_request_and_a_body_that_is_not_text(
        self,
    ) -> None:
        github = FakeGitHub()
        path = self.root / "body.md"
        path.write_text("Text.", encoding="utf-8")
        result = self.run_post(
            github, "edit", "--repository", "example/two", "--pull", PULL, "--comment", NODE, "--body-file", str(path)
        )
        self.assert_refused(github, result, "example/two is not a configured repository")
        self.assertEqual([], github.calls)
        github = FakeGitHub(state="closed", merged_at="2026-01-01T00:00:00Z")
        self.assert_refused(github, self.edit(github, b"Text."), "is merged, not open")
        github = FakeGitHub()
        self.assert_refused(github, self.edit(github, b"\xff\xfe"), "is not UTF-8")
        self.assert_refused(github, self.edit(github, b"MUST_FIX:  \n"), "has no text")
        self.assert_refused(github, self.edit(github, b"Text\x00."), "holds a NUL character")
        self.assert_refused(github, self.edit(github, b"x" * (review_post.BODY_LIMIT + 1)), "more than the 65536")
        self.assertEqual([], github.calls)

    @unittest.skipIf(sys.platform == "win32", "Windows has no FIFO a folder can hold")
    def test_a_fifo_in_the_body_file_s_place_is_refused_before_anything_opens_it(self) -> None:
        # read_bytes() on a FIFO with no writer blocked the edit; its kind is judged before anything opens it.
        github = FakeGitHub()
        path = self.root / "body.md"
        os.mkfifo(path)  # type: ignore[attr-defined, unused-ignore]  # POSIX only: Windows has no os.mkfifo
        arguments = ("--repository", REPOSITORY, "--pull", PULL, "--comment", NODE, "--body-file", str(path))
        with writers_opened(path) as opened:
            result = self.run_post(github, "edit", *arguments)
        self.assert_refused(github, result, "not a file")
        self.assertEqual([], opened)
        self.assertEqual([], github.calls)

    def test_a_body_files_byte_order_mark_is_no_part_of_the_body(self) -> None:
        github = FakeGitHub()
        _, draft = self.edit(FakeGitHub(), b"\xef\xbb\xbfText.")
        code, lines = self.edit(github, b"\xef\xbb\xbfText.", "--post", draft[-1][7:])
        self.assertEqual(0, code, lines)
        self.assertEqual("Text.", self.sent_payload(github)["variables"]["body"])

    def test_an_outdated_comment_is_named_by_its_original_line_or_by_none(self) -> None:
        outdated = {**comment(line=None), "originalLine": 9}
        both = {**comment(line=None), "originalLine": None}
        for node, place in ((outdated, "src/lock.py:9"), (both, "src/lock.py:-")):
            with self.subTest(place=place):
                pending = [{"viewerDidAuthor": True, "comments": {"pageInfo": {"hasNextPage": False}, "nodes": [node]}}]
                code, lines = self.edit(FakeGitHub(pending=pending), b"Text.")
                self.assertEqual(0, code, lines)
                self.assertEqual(f"EDIT {NODE} {place}", lines[1])

    def test_a_record_filed_under_another_pull_request_is_refused(self) -> None:
        pulls = self.archive / "example" / "one" / "pulls"
        shutil.copytree(pulls / PULL, pulls / "13")
        github = FakeGitHub()
        result = self.run_post(github, "review", "--repository", REPOSITORY, "--pull", "13", "--version", "3", "F001")
        self.assert_refused(github, result, "is a review of another pull request")
        self.assertEqual([], github.calls)

    def test_a_version_label_too_long_to_read_is_refused(self) -> None:
        github = FakeGitHub()
        label = "v" + "9" * 5000 + " F001"
        self.assert_refused(github, self.review(github, "--version", "3", label), "too long to read")

    def test_a_findings_file_that_is_not_a_reviewer_result_is_refused(self) -> None:
        values: tuple[object, ...] = ([], {"repository": 7, "pull_number": 12})
        for value in values:
            with self.subTest(value=value):
                path = self.root / "report.findings.json"
                path.write_text(json.dumps(value), encoding="utf-8")
                github = FakeGitHub()
                code, lines = self.review(github, "--findings-file", str(path), "A001")
                self.assertEqual(1, code, lines)
                self.assertTrue(lines[0].startswith("FAILED "), lines)
                self.assertEqual([], github.calls)

    def test_a_findings_file_that_repeats_a_key_is_refused_without_its_text(self) -> None:
        # Any other content json_reader refuses is named by its own words, which quote none of the file; before, the
        # bare refusal was the FAILED line, with no file named.
        path = self.root / "report.findings.json"
        for content, reason in (
            (REPEATED_KEY_JSON, REPEATED_KEY_REASON),
            (b"{", "Expecting property name enclosed in double quotes: line 1 column 2 (char 1)"),
        ):
            with self.subTest(reason=reason):
                path.write_bytes(content)
                github = FakeGitHub()
                code, lines = self.review(github, "--findings-file", str(path), "A001")
                self.assertEqual((1, [f"FAILED the findings file {path} is not valid JSON: {reason}"]), (code, lines))
                self.assertEqual([], github.calls)

    def test_a_finding_longer_than_github_takes_is_refused(self) -> None:
        github = FakeGitHub()
        path = self.findings_file([self.audit_finding("A001", "src/lock.py", 13, "x" * (review_post.BODY_LIMIT + 1))])
        self.assert_refused(github, self.review(github, "--findings-file", str(path), "A001"), "more than the 65536")


class AlwaysEqual(str):
    """A node ID equal to every value, as a caller's value or a field set past `frozen` could hold."""

    @override
    def __eq__(self, other: object) -> bool:
        return True

    @override
    def __hash__(self) -> int:
        return 0


class PostedCommentReadTests(unittest.TestCase):
    """The read of a pending review just created asks for the pull request it names and fails by the kind its
    answer shows."""

    def test_the_read_asks_for_the_pull_requests_pending_reviews_by_owner_name_and_number(self) -> None:
        github = FakeGitHub(pending=posted(held("PRRC_one", "src/lock.py", 14, F001_BODY)))
        held_comments = GitHubClient(github).posted_review_comments(REPOSITORY, 12, 77)
        self.assertEqual([{"node_id": "PRRC_one", "path": "src/lock.py", "line": 14, "body": F001_BODY}], held_comments)
        (read,) = [call for call in github.calls if call[1:3] == ["api", "graphql"]]
        variables = [read[index + 1] for index, argument in enumerate(read) if argument in {"-f", "-F"}]
        self.assertEqual(["owner=example", "name=one", "number=12"], variables[1:])
        self.assertEqual(["-F", "number=12"], read[read.index("number=12") - 1 : read.index("number=12") + 1])

    def test_a_read_passes_over_another_authors_review_listed_first(self) -> None:
        one = held("PRRC_one", "src/lock.py", 14, F001_BODY)
        pending = [*posted(held("PRRC_theirs", "src/lock.py", 14, F001_BODY), review=76, mine=False), *posted(one)]
        held_comments = GitHubClient(FakeGitHub(pending=pending)).posted_review_comments(REPOSITORY, 12, 77)
        self.assertEqual(["PRRC_one"], [comment["node_id"] for comment in held_comments])

    def test_a_comment_with_an_empty_body_is_read_beside_the_others(self) -> None:
        pending = posted(held("PRRC_one", "src/lock.py", 14, F001_BODY), held("PRRC_empty", "src/lock.py", 20, ""))
        held_comments = GitHubClient(FakeGitHub(pending=pending)).posted_review_comments(REPOSITORY, 12, 77)
        self.assertEqual(
            [("PRRC_one", F001_BODY), ("PRRC_empty", "")],
            [(comment["node_id"], comment["body"]) for comment in held_comments],
        )

    def test_a_comment_on_line_one_of_review_one_is_read(self) -> None:
        pending = posted(held("PRRC_one", "src/lock.py", 1, F001_BODY), review=1)
        held_comments = GitHubClient(FakeGitHub(pending=pending)).posted_review_comments(REPOSITORY, 12, 1)
        self.assertEqual([("PRRC_one", 1)], [(comment["node_id"], comment["line"]) for comment in held_comments])

    def test_a_malformed_field_of_a_pending_review_is_refused_by_its_path(self) -> None:
        one = held("PRRC_one", "src/lock.py", 14, F001_BODY)
        (review,) = posted(one)
        comments = review["comments"]
        for name, pending, reason in (
            ("comments", [{**review, "comments": []}], "pending reviews[0].comments must be"),
            ("page info", [{**review, "comments": {**comments, "pageInfo": []}}], "comments.pageInfo must be"),
            (
                "has next page",
                [{**review, "comments": {**comments, "pageInfo": {"hasNextPage": "no"}}}],
                "pending reviews[0].comments.pageInfo.hasNextPage must be",
            ),
            ("nodes", [{**review, "comments": {**comments, "nodes": {}}}], "pending reviews[0].comments.nodes must be"),
            ("a comment", [{**review, "comments": {**comments, "nodes": ["x"]}}], "comments.nodes[0] must be"),
            ("a path", posted({**one, "path": 5}), "pending reviews[0].comments.nodes[0].path must be"),
            ("line zero", posted({**one, "line": 0}), "pending reviews[0].comments.nodes[0].line must be"),
            ("a body", posted({**one, "body": None}), "pending reviews[0].comments.nodes[0].body must be"),
        ):
            with self.subTest(name), self.assertRaises(GitHubError) as raised:
                GitHubClient(FakeGitHub(pending=pending)).posted_review_comments(REPOSITORY, 12, 77)
            self.assertEqual("malformed", raised.exception.kind)
            self.assertIn(reason, str(raised.exception))

    def test_a_read_fails_by_the_kind_its_answer_shows(self) -> None:
        one = held("PRRC_one", "src/lock.py", 14, F001_BODY)
        two = held("PRRC_two", "src/retry.py", 5, F002_BODY)
        for name, pending, kind, reason in (
            ("no pending review of that ID", posted(one, review=78), "not_found", "no pending review 77 of yours"),
            ("more than a hundred comments", posted(one, more=True), "malformed", "more than 100 comments"),
            ("a review ID below one", posted(one, review=0), "malformed", "pending reviews[0].databaseId"),
            (
                "one node ID twice",
                posted(one, two, held("PRRC_one", "src/retry.py", 5, F002_BODY)),
                "malformed",
                "pending reviews[0].comments.nodes[2].id PRRC_one is listed twice",
            ),
            (
                "an ID with a space",
                posted(one, held("PRRC two", "src/retry.py", 5, F002_BODY)),
                "malformed",
                "pending reviews[0].comments.nodes[1].id must be a GraphQL node ID, found 'PRRC two'",
            ),
            (
                "a node ID an earlier review of yours lists",
                [*posted(held("PRRC_one", "src/retry.py", 5, F002_BODY), review=76), *posted(one)],
                "malformed",
                "pending reviews[1].comments.nodes[0].id PRRC_one is listed twice",
            ),
            (
                "a node ID a later review of yours lists",
                [*posted(one), *posted(held("PRRC_one", "src/retry.py", 5, F002_BODY), review=78)],
                "malformed",
                "pending reviews[1].comments.nodes[0].id PRRC_one is listed twice",
            ),
            (
                "an ID that is no node ID in another review of yours",
                [*posted(held("PRRC two", "src/retry.py", 5, F002_BODY), review=76), *posted(one)],
                "malformed",
                "pending reviews[0].comments.nodes[0].id must be a GraphQL node ID",
            ),
            (
                "more than a hundred comments in another review of yours",
                [*posted(two, review=76, more=True), *posted(one)],
                "malformed",
                "pending review 76 has more than 100 comments",
            ),
            (
                "two reviews of yours with that ID",
                [*posted(one), *posted(two)],
                "malformed",
                "pending reviews[1].databaseId 77 is listed for more than one pending review of yours",
            ),
            (
                "an ID ending in a line break",
                posted(held("PRRC_one\n", "src/lock.py", 14, F001_BODY)),
                "malformed",
                "must be a GraphQL node ID",
            ),
            (
                "an ID that is no string",
                posted({**one, "id": 7}),
                "malformed",
                "pending reviews[0].comments.nodes[0].id",
            ),
        ):
            with self.subTest(name):
                with self.assertRaises(GitHubError) as raised:
                    GitHubClient(FakeGitHub(pending=pending)).posted_review_comments(REPOSITORY, 12, 77)
                self.assertEqual(kind, raised.exception.kind)
                self.assertIn(reason, str(raised.exception))


class ClientWriteTests(unittest.TestCase):
    """The client's two writes take one endpoint each, built from their arguments, and nothing but a pending review's
    payload or the one mutation."""

    @override
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.folder = Path(self._temporary.name)
        self.addCleanup(self._temporary.cleanup)
        self.payload = pending_review_payload(HEAD, [{"path": "a.py", "line": 1, "body": "Body."}])

    def test_a_payload_of_any_other_shape_is_refused_before_anything_is_sent(self) -> None:
        github = FakeGitHub()
        client = GitHubClient(github)
        comment = self.payload["comments"][0]
        side = {**self.payload, "comments": [{**comment, "side": "LEFT"}]}
        for payload, reason in (
            ({**self.payload, "event": "COMMENT"}, "never sent with an event"),
            ({**self.payload, "event": "PENDING"}, "never sent with an event"),
            ({**self.payload, "body": "Summary."}, "not commit_id and comments"),
            (side, "the side RIGHT"),
            ({**self.payload, "comments": []}, "holds no comment"),
            ({**self.payload, "commit_id": "xyz"}, "commit_id must be"),
            ({**self.payload, "comments": [{**comment, "line": 0}]}, "comments[0].line must be"),
            ({**self.payload, "comments": [{**comment, "path": 5}]}, "comments[0].path must be"),
            ({**self.payload, "comments": [{**comment, "body": None}]}, "comments[0].body must be"),
        ):
            with self.subTest(reason=reason), self.assertRaises(GitHubError) as raised:
                client.create_pending_review(REPOSITORY, 12, payload, self.folder)
            self.assertIn(reason, str(raised.exception))
            self.assertEqual("input", raised.exception.kind)
        self.assertEqual([], github.calls)
        self.assertEqual([], list(self.folder.iterdir()))

    def test_a_repository_or_number_that_names_another_endpoint_is_refused_before_anything_is_sent(self) -> None:
        github = FakeGitHub()
        client = GitHubClient(github)
        for repository, number in (("example/one/pulls/1/comments", 12), ("example", 12), (REPOSITORY, 0)):
            with self.subTest(repository=repository, number=number), self.assertRaises(ValueError):
                client.create_pending_review(repository, number, self.payload, self.folder)
        self.assertEqual([], github.calls)

    def test_an_answer_that_is_not_a_pending_review_fails_naming_its_state(self) -> None:
        github = FakeGitHub(review={**REVIEW_ANSWER, "state": "COMMENTED"})
        with self.assertRaises(GitHubError) as raised:
            GitHubClient(github).create_pending_review(REPOSITORY, 12, self.payload, self.folder)
        self.assertIn("state COMMENTED, not PENDING", str(raised.exception))

    def found(self, client: GitHubClient) -> PendingComment:
        return client.pending_review_comment(REPOSITORY, 12, NODE)

    def test_a_write_is_never_retried(self) -> None:
        github = FakeGitHub(failing_writes=True)
        client = GitHubClient(github)
        comment = self.found(client)
        with self.assertRaises(GitHubError) as raised:
            client.create_pending_review(REPOSITORY, 12, self.payload, self.folder)
        self.assertEqual("unknown_outcome", raised.exception.kind)
        with self.assertRaises(GitHubError) as raised:
            client.update_pending_comment(comment, "Body.", self.folder)
        self.assertEqual("unknown_outcome", raised.exception.kind)
        self.assertEqual(2, len(github.writes()), github.calls)

    def test_an_edit_takes_only_a_comment_the_pending_review_check_found(self) -> None:
        github = FakeGitHub()
        client = GitHubClient(github)
        with self.assertRaises(GitHubError) as raised:
            client.update_pending_comment(NODE, "Body.", self.folder)  # type: ignore[arg-type]  # a bare node ID
        self.assertEqual("input", raised.exception.kind)
        with self.assertRaises(GitHubError) as raised:
            client.pending_review_comment(REPOSITORY, 12, "bad id; query")
        self.assertEqual("input", raised.exception.kind)
        self.assertEqual([], github.calls)

    def test_an_edit_refuses_every_comment_but_the_one_the_check_found_before_anything_is_written(self) -> None:
        github = FakeGitHub()
        client = GitHubClient(github)
        found = self.found(client)
        elsewhere = self.found(GitHubClient(FakeGitHub()))
        for name, comment in (
            ("dataclasses.replace with another node ID", dataclasses.replace(found, node_id="PRRC_kwDOother")),
            ("dataclasses.replace with nothing changed", dataclasses.replace(found)),
            ("copy.copy", copy.copy(found)),
            ("copy.deepcopy", copy.deepcopy(found)),
            ("a pickle round trip", pickle.loads(pickle.dumps(found))),  # noqa: S301 - the test's own value
            ("built by hand", PendingComment(REPOSITORY, 12, NODE, "src/lock.py", 14)),
            ("found by another client", elsewhere),
        ):
            with self.subTest(name):
                with self.assertRaises(GitHubError) as raised:
                    client.update_pending_comment(comment, "Body.", self.folder)
                self.assertEqual("input", raised.exception.kind)
                self.assertIn("pending_review_comment found", str(raised.exception))
        self.assertEqual([], github.writes())
        self.assertEqual([], list(self.folder.iterdir()))
        request = client.update_pending_comment(found, "Body.", self.folder)
        self.assertEqual([["gh", "api", "graphql", "--input", str(request)]], github.writes())

    def test_a_lookup_takes_only_a_str_node_id_and_returns_the_one_github_listed(self) -> None:
        class Named(str):
            """A str subclass that compares as a str does."""

        github = FakeGitHub()
        client = GitHubClient(github)
        for name, node_id in (
            ("a node ID equal to everything", AlwaysEqual("PRRC_kwDOother")),
            ("a str subclass naming the listed comment", Named(NODE)),
        ):
            with self.subTest(name):
                with self.assertRaises(GitHubError) as raised:
                    client.pending_review_comment(REPOSITORY, 12, node_id)
                self.assertEqual("input", raised.exception.kind)
        self.assertEqual([], github.calls)
        found = self.found(client)
        self.assertIs(str, type(found.node_id))
        self.assertEqual(NODE, found.node_id)
        client.update_pending_comment(found, "Body.", self.folder)
        self.assertEqual(NODE, json.loads(github.sent[0])["variables"]["id"])

    def test_an_edit_refuses_a_found_comment_changed_since_it_was_found(self) -> None:
        class Flipping(PendingComment):
            """A class put in place of a found comment's own, whose node ID differs on each read."""

            reads = 0

            @property
            @override
            def node_id(self) -> str:
                Flipping.reads += 1
                return NODE if Flipping.reads == 1 else "PRRC_kwDOother"

        github = FakeGitHub()
        client = GitHubClient(github)
        for name, field, value in (
            ("another node ID", "node_id", "PRRC_kwDOother"),
            ("another repository", "repository", "example/two"),
            ("another number", "number", 13),
            ("a node ID equal to everything", "node_id", AlwaysEqual("PRRC_kwDOother")),
            ("the number as a bool", "number", True),
            ("a class whose node ID changes between reads", "__class__", Flipping),
        ):
            found = self.found(client)
            object.__setattr__(found, field, value)  # past frozen, as no caller should
            with self.subTest(name):
                with self.assertRaises(GitHubError) as raised:
                    client.update_pending_comment(found, "Body.", self.folder)
                self.assertEqual("input", raised.exception.kind)
        self.assertEqual([], github.writes())
        self.assertEqual([], list(self.folder.iterdir()))

    def test_an_edit_refuses_a_found_comment_any_one_of_whose_fields_changed(self) -> None:
        github = FakeGitHub()
        client = GitHubClient(github)
        for field in dataclasses.fields(PendingComment):
            found = self.found(client)
            held = getattr(found, field.name)
            changed = held + 1 if isinstance(held, int) else f"{held}x"
            object.__setattr__(found, field.name, changed)  # past frozen, as no caller should
            with self.subTest(field.name):
                with self.assertRaises(GitHubError) as raised:
                    client.update_pending_comment(found, "Body.", self.folder)
                self.assertEqual("input", raised.exception.kind)
        self.assertEqual([], github.writes())
        self.assertEqual([], list(self.folder.iterdir()))

    def test_an_edit_sends_only_the_one_mutation_for_a_found_comment(self) -> None:
        github = FakeGitHub()
        client = GitHubClient(github)
        comment = client.pending_review_comment(REPOSITORY, 12, NODE)
        self.assertEqual((NODE, "src/lock.py", 14), (comment.node_id, comment.path, comment.line))
        request = client.update_pending_comment(comment, "Body.", self.folder)
        self.assertEqual([["gh", "api", "graphql", "--input", str(request)]], github.writes())
        self.assertEqual(
            {"query": UPDATE_COMMENT_MUTATION, "variables": {"id": NODE, "body": "Body."}}, json.loads(github.sent[0])
        )

    def test_an_answer_naming_another_comment_fails(self) -> None:
        other = {"data": {"updatePullRequestReviewComment": {"pullRequestReviewComment": {"id": "OTHER"}}}}
        client = GitHubClient(FakeGitHub(edited=other))
        with self.assertRaises(GitHubError) as raised:
            client.update_pending_comment(self.found(client), "Body.", self.folder)
        self.assertIn(f"comment OTHER, not {NODE}", str(raised.exception))
