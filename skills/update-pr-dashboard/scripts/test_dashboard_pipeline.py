from __future__ import annotations

import contextlib
import errno
import io
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, ClassVar, cast, override
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

import dashboard_pipeline as tp
import path_keys
import review_archive
import review_config
import review_io
import skill_roots
import test_review_fixture as review_fixture
from github_client import CommandResult, GitHubError, GitHubErrorKind
from path_containment import without_extended_prefix
from pr_change import ChangeDetector
from process_identity import ProcessStatus
from review_archive import commit_record
from review_config import load_config, write_config
from review_flags import add_flag
from review_github import GitHubClient
from review_records import (
    ReviewRecord,
    build_record,
    review_hashes,
    validate_adapter_result,
    validate_record_pair,
)
from test_atomic_file import BACK_OFF, hidden_for_a_moment, without_waits
from test_permission_denial import makes_file_links
from test_review_archive import unstatable
from test_review_io import assert_locks_folder_judged
from typed_fields import FieldError
from update_pr_dashboard import TrackerError, normalize_pull_keys, update_dashboard_rows

# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = unittest.skipUnless(makes_file_links(), "Windows withholds the privilege a link needs")

SKIP_ALLOWED = {
    "<module>": "LINKABLE leaves out a test that makes a symbolic link where "
    "test_permission_denial.makes_file_links finds that Windows withholds the privilege it needs",
}

SCRIPT_DIRECTORY = Path(__file__).resolve().parent

HEAD = "b" * 40
OLD_HEAD = "a" * 40
USER_REVIEWED = "c" * 40
# The base commit a record names as the one its head was reviewed on when the test says the base moved since.
REVIEWED_BASE = "d" * 40
# The tip of the base branch every collection reads unless a test moves it, and the tip a force push moves it to.
BASE_TIP = "9" * 40
MOVED_TIP = "8" * 40
# GitHub's ID for the user's latest review, as the collection reads it.
REVIEW_ID = "PRR_kwDOreview"
# When the user's latest review was submitted, as GitHub states it, unless a test names another time: after every
# review version a fixture writes, so the review versions are placed against it by head alone.
SUBMITTED_AFTER_EVERY_VERSION = "2026-12-01T00:00:00Z"
# GitHub's ID for a review it recorded for a reply to a review thread, and for the comment that reply answers.
REPLY_ID = "PRR_kwDOreply"
THREAD_COMMENT_ID = "PRRC_kwDOthread"


def review_comments(*replies: bool, more: bool = False) -> dict[str, Any]:
    """A review's comments as the collection reads them: one per entry, a reply to a review thread when it is true and
    the start of a new thread when it is false, and `more` when GitHub has another page of them."""
    nodes = [{"replyTo": {"id": THREAD_COMMENT_ID} if reply else None} for reply in replies]
    return {"pageInfo": {"hasNextPage": more}, "nodes": nodes}


def thread_reply(review_id: str = REPLY_ID, sha: str = HEAD) -> dict[str, Any]:
    """The review GitHub records for a reply to a review thread: COMMENTED, with no body, holding only the reply."""
    return {
        "id": review_id,
        "state": "COMMENTED",
        "body": "",
        "submittedAt": SUBMITTED_AFTER_EVERY_VERSION,
        "commit": {"oid": sha},
        "comments": review_comments(True),
    }


# Each spelling of a status override key the configuration's rule takes and the pull-request identity rule refuses:
# an owner no GitHub login spells (a leading, trailing, or doubled hyphen, a dot, an underscore that leads, ends, or
# repeats or comes before a hyphen, more than 39 characters) and a name GitHub refuses (only dots, more than 100).
LOOSE_ONLY_KEYS = (
    "a--b/repo#1",
    "-a/repo#1",
    "a-/repo#1",
    "a.b/repo#1",
    "_a/repo#1",
    "a_/repo#1",
    "a_b_c/repo#1",
    "a_b-c/repo#1",
    f"{'a' * 40}/repo#1",
    "owner/.#1",
    "owner/..#1",
    "owner/...#1",
    f"owner/{'r' * 101}#1",
)
# Status overrides whose keys pair up, differing only in letter case, each pair's two statuses different.
CASE_DUPLICATE_OVERRIDES = {
    "a--b/repo#1": "on hold",
    "A--B/repo#1": "delegated",
    "example/two#5": "on hold",
    "Example/Two#5": "x",
}
START = "<!-- code-review-pr-tracker:start -->"
END = "<!-- code-review-pr-tracker:end -->"


def pull_node(number: int, **changes: Any) -> dict[str, Any]:
    node: dict[str, Any] = {
        "number": number,
        "url": f"https://github.com/example/one/pull/{number}",
        "title": f"Change {number}",
        "isDraft": False,
        "baseRefName": "main",
        "baseRef": {"target": {"oid": BASE_TIP}},
        "headRefOid": HEAD,
        "updatedAt": "2026-03-01T00:00:00Z",
        "reviewDecision": None,
        "author": {"login": "ada", "name": "Ada Lovelace"},
        "reviewRequests": {
            "pageInfo": {"hasNextPage": False},
            "nodes": [{"requestedReviewer": {"login": "reviewer"}}, {"requestedReviewer": {}}],
        },
        "reviews": {"nodes": []},
    }
    node.update(changes)
    # Every review of the user's GitHub holds, unless a test says there are earlier ones.
    node["reviews"].setdefault("pageInfo", {"hasPreviousPage": False})
    for review in node["reviews"].get("nodes", []):
        # A review submitted after every fixture's review versions were written, unless a test names its time.
        review.setdefault("submittedAt", SUBMITTED_AFTER_EVERY_VERSION)
        # A review with a body of its own and no comments, unless a test names its content.
        review.setdefault("body", "Reviewed.")
        review.setdefault("comments", review_comments())
    if "decidingReviews" not in changes:
        # The latest review GitHub returns is the latest deciding one when it decided, as the collection reads them.
        deciding = [{"state": review["state"]} for review in node["reviews"]["nodes"] if review["state"] != "COMMENTED"]
        node["decidingReviews"] = {"nodes": deciding[-1:]}
    return node


def comment_page(*replies: bool, cursor: str | None = None) -> str:
    """One page of a review's comments, as the follow-up query reads it, each a reply to a review thread or not."""
    comments = review_comments(*replies, more=cursor is not None)
    comments["pageInfo"]["endCursor"] = cursor
    return json.dumps({"data": {"node": {"comments": comments}}})


def connection_page(connection: str, nodes: list[dict[str, Any]], cursor: str | None = None) -> str:
    """One page of a pull request's review requests, as the follow-up query reads it."""
    info = {"hasNextPage": cursor is not None, "endCursor": cursor}
    return json.dumps({"data": {"repository": {"pullRequest": {connection: {"pageInfo": info, "nodes": nodes}}}}})


def page(nodes: list[dict[str, Any]], cursor: str | None = None) -> str:
    return json.dumps(
        {
            "data": {
                "repository": {
                    "pullRequests": {
                        "pageInfo": {"hasNextPage": cursor is not None, "endCursor": cursor},
                        "nodes": nodes,
                    }
                }
            }
        }
    )


def searches(call: list[str]) -> bool:
    """Whether a gh call is a pull-request search."""
    return any(argument.startswith("q=") for argument in call)


def search_page(repositories: list[str], cursor: str | None = None) -> str:
    """One page of a pull-request search, a pull request in each repository named."""
    nodes = [{"repository": {"nameWithOwner": repository}} for repository in repositories]
    info = {"hasNextPage": cursor is not None, "endCursor": cursor}
    return json.dumps({"data": {"search": {"pageInfo": info, "nodes": nodes}}})


def reviewed_node(repository: str, number: int, *reviews: dict[str, Any], earlier: bool = False) -> dict[str, Any]:
    """A pull request the `reviewed-by:` search finds, with the user's latest reviews read, and `earlier` when GitHub
    holds earlier ones."""
    return {
        "number": number,
        "repository": {"nameWithOwner": repository},
        "reviews": {"pageInfo": {"hasPreviousPage": earlier}, "nodes": list(reviews)},
    }


def reviewed_search_page(nodes: list[dict[str, Any]], cursor: str | None = None) -> str:
    """One page of the `reviewed-by:` search, each node a pull request as `reviewed_node` gives it."""
    info = {"hasNextPage": cursor is not None, "endCursor": cursor}
    return json.dumps({"data": {"search": {"pageInfo": info, "nodes": nodes}}})


def user_review(state: str, body: str, comments: dict[str, Any], review_id: str = REVIEW_ID) -> dict[str, Any]:
    """One review of the user's, as the collection reads it."""
    return {
        "id": review_id,
        "state": state,
        "body": body,
        "submittedAt": "2026-11-01T00:00:00Z",
        "commit": {"oid": USER_REVIEWED},
        "comments": comments,
    }


class FakeGitHub:
    """Serves the GraphQL pages, authenticated user, and comparison calls the tracker pipeline makes."""

    def __init__(self) -> None:
        self.pages: dict[str, list[str]] = {}
        self.failures: dict[str, tuple[str, str]] = {}
        # The follow-up pages of one pull request's connection, by (repository, number, connection), and the error
        # stderr a connection's follow-up fails with.
        self.connection_pages: dict[tuple[str, int, str], list[str]] = {}
        self.connection_failures: dict[tuple[str, int, str], str] = {}
        # The pages of one review's comments, by the review's ID, and the error stderr reading them fails with.
        self.comment_pages: dict[str, list[str]] = {}
        self.comment_failures: dict[str, str] = {}
        # The exit code and stderr of a failed authenticated-user lookup.
        self.user_failure: tuple[int, str] | None = None
        self.comparisons: dict[tuple[str, str], str] = {}
        # The answer to each change comparison or tree, by its endpoint; one not served is not found.
        self.served: dict[str, object] = {}
        # Raised, as a failed gh call would be, by every ancestry comparison, or by every other comparison and tree.
        self.ancestry_failure: GitHubError | None = None
        self.change_failure: GitHubError | None = None
        # Answered, as well-formed JSON, by every comparison and tree a change detection reads, when not None.
        self.change_answer: object = None
        # The pages of one pull-request search, by its query, each one repository name per pull request, and the stderr
        # every search fails with; a search not served finds nothing.
        self.searches: dict[str, list[str]] = {}
        self.search_failure: str | None = None
        self.calls: list[list[str]] = []

    def graphql(self, arguments: list[str]) -> CommandResult:
        """The page one GraphQL call asks for, by its variables, or its failure."""
        fields = dict(value.split("=", 1) for value in arguments[4::2])
        repository = f"{fields.get('owner')}/{fields.get('name')}"
        index = int(fields["after"].removeprefix("cursor-")) if "after" in fields else 0
        if "q" in fields:
            if self.search_failure is not None:
                return CommandResult(1, "", self.search_failure)
            return CommandResult(0, self.searches.get(fields["q"], [search_page([])])[index], "")
        if "id" in fields:
            if fields["id"] in self.comment_failures:
                return CommandResult(1, "", self.comment_failures[fields["id"]])
            return CommandResult(0, self.comment_pages[fields["id"]][index], "")
        if "number" in fields:
            connection = "reviews" if "reviews(" in fields["query"] else "reviewRequests"
            key = (repository, int(fields["number"]), connection)
            if key in self.connection_failures:
                return CommandResult(1, "", self.connection_failures[key])
            return CommandResult(0, self.connection_pages[key][index], "")
        if repository in self.failures:
            return CommandResult(1, "", self.failures[repository][1])
        return CommandResult(0, self.pages[repository][index], "")

    def __call__(self, arguments: Sequence[str]) -> CommandResult:
        arguments = list(arguments)
        self.calls.append(arguments)
        if arguments[:3] == ["gh", "api", "graphql"]:
            return self.graphql(arguments)
        if arguments[-1] == "user":
            if self.user_failure is not None:
                return CommandResult(self.user_failure[0], "", self.user_failure[1])
            return CommandResult(0, json.dumps({"login": "reviewer"}), "")
        if arguments[-1].endswith("?per_page=1"):
            # An ancestry comparison between two commits; one not served cannot be compared.
            commits = arguments[-1].removesuffix("?per_page=1").rsplit("/compare/", 1)[1]
            earlier, _, later = commits.partition("...")
            status = self.comparisons.get((earlier, later))
            if self.ancestry_failure is not None:
                raise self.ancestry_failure
            if status:
                return CommandResult(0, json.dumps({"status": status}), "")
            # A merge base the change detector reads for a reviewed head on another base.
            if arguments[-1] in self.served:
                return CommandResult(0, json.dumps(self.served[arguments[-1]]), "")
        elif self.change_failure is not None:
            raise self.change_failure
        elif self.change_answer is not None:
            return CommandResult(0, json.dumps(self.change_answer), "")
        elif arguments[-1] in self.served:
            return CommandResult(0, json.dumps(self.served[arguments[-1]]), "")
        # Comparisons and trees are unavailable, so any changed head is "unknown" to the change detector.
        return CommandResult(1, "", "HTTP 404: Not Found")


def archived_record(head: str, number: int = 2, base: str = BASE_TIP, version: int = 1) -> ReviewRecord:
    """A record of a review of `head` on the base commit `base`, by default the tip every collection reads, so a
    review of the listed head reads current without a comparison, as review version `version`, which starts its
    findings afresh."""
    request = {
        "repository": "example/one",
        "pull_number": number,
        "pull_url": f"https://github.com/example/one/pull/{number}",
        "title": f"Change {number}",
        "base_ref": "main",
        "base_sha": base,
        "head_sha": head,
        "mode": "initial",
        "adapter": {"name": "generic", "scope": "generic", "source_commit": None, "source_hashes": {}},
    }
    result = validate_adapter_result(
        {
            "protocol_version": 1,
            "repository": "example/one",
            "pull_number": number,
            "head_sha": head,
            "summary": "Fixture",
            "reviewer": "fixture",
            "status": "complete",
            "findings": [
                {
                    "candidate_key": "a",
                    "severity": "MUST_FIX",
                    "category": "Correctness",
                    "path": "a.py",
                    "line": 1,
                    "body": "Fix.",
                    "evidence": "Evidence.",
                    "source": "fixture",
                }
            ],
            "prior_dispositions": [],
            "usage": None,
        },
        expected_repository="example/one",
        expected_number=number,
        expected_head_sha=head,
    )
    return build_record(
        request,
        result,
        version=version,
        policy={"request_changes_for": ["MUST_FIX"], "should_fix_threshold": 3},
        reviewed_at="2026-03-01T12:00:00+00:00",
    )


class TrackerPipelineFixture(unittest.TestCase):
    # Most of these tests have no flag store or tracker record, which a check of a replaced file finds missing only
    # after its waits, so the fixture makes them zero-length; a test of those waits keeps the real ones.
    REAL_WAITS: ClassVar[bool] = False

    @override
    def setUp(self) -> None:
        if not self.REAL_WAITS:
            without_waits(self)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "tracker root with spaces"
        self.root.mkdir()
        self.archive = self.root / "archive"
        self.dashboard = self.root / "dash board.md"
        # Bytes, so its lines end in line feeds on every platform, as the tests comparing its bytes read them.
        self.dashboard.write_bytes(f"# Mine\n{START}\nold rows\n{END}\nNotes stay.\n".encode())
        self.input = self.root / "work" / "tracker input.json"
        self.github = FakeGitHub()
        self.flags_path = self.root / "flags" / "flags.json"
        self.waits: list[float] = []
        github = GitHubClient(runner=self.github, sleeper=self.waits.append)
        self.services = tp.Services(github=github, flags_path=lambda: self.flags_path)
        self.configure()

    def configure(
        self,
        *,
        login: str | None = "reviewer",
        overrides: dict[str, str] | None = None,
        author_names: dict[str, str] | None = None,
    ) -> None:
        generic = {
            "reviewer": {
                "id": "generic",
                "protocol_version": 1,
                "trusted_ref": None,
                "scope": "generic",
                "manifest_path": None,
            },
            "checkout_path": None,
        }
        self.config_path = self.root / "config.json"
        write_config(
            {
                "schema_version": 1,
                "default_repository_set": "primary",
                "repository_sets": {"primary": ["example/one"], "tracked": ["example/one", "example/two"]},
                "repositories": {"example/one": generic, "example/two": generic},
                "operation_repository_sets": {"update-pr-dashboard": "tracked"},
                "archive_root": str(self.archive),
                "local_mirror_root": None,
                "summary_root": str(self.root / "summaries"),
                "dashboard_file": str(self.dashboard),
                "github_login": login,
                "runtime": "auto",
                "dashboard": {"status_overrides": overrides or {}, "author_names": author_names or {}},
            },
            self.config_path,
        )

    def track(self, *keys: str) -> None:
        """Record `keys` as the pull requests the tracker holds, as the last update would have."""
        self.record.write_text(json.dumps({"schema_version": 1, "pulls": list(keys)}), encoding="utf-8")

    @property
    def record(self) -> Path:
        return self.config_path.parent / "tracker.json"

    def assert_one_fact_per_line(self, out: str) -> None:
        """Every line starts with a line the skill names, and the last is the FAILED line."""
        lines = out.splitlines()
        known = ("REPOSITORY ", "REPOSITORY_FAILED ", "PULL_FAILED ", "FAILED ")
        for line in lines:
            self.assertTrue(line.startswith(known), lines)
        self.assertTrue(lines[-1].startswith("FAILED "), lines)

    def run_main(self, *arguments: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = tp.main(["--config", str(self.config_path), *arguments], services=self.services)
        return code, out.getvalue(), err.getvalue()

    def serve_default_pages(self) -> None:
        reviewed = pull_node(
            2,
            author={"login": "bob", "name": "  "},
            reviewDecision="REVIEW_REQUIRED",
            reviews={"nodes": [{"id": REVIEW_ID, "state": "CHANGES_REQUESTED", "commit": {"oid": USER_REVIEWED}}]},
        )
        mine = pull_node(
            3,
            author={"login": "reviewer", "name": None},
            isDraft=True,
            reviewRequests={"pageInfo": {"hasNextPage": False}, "nodes": []},
        )
        self.github.pages["example/one"] = [page([pull_node(1)], "cursor-1"), page([reviewed, mine])]
        self.github.pages["example/two"] = [
            page([pull_node(5, author=None, url="https://github.com/example/two/pull/5")])
        ]


class CollectTests(TrackerPipelineFixture):
    def test_collect_writes_the_validated_input_from_paginated_graphql_and_the_archive(self) -> None:
        commit_record(
            self.archive, "example/one", 2, archived_record(OLD_HEAD, base=REVIEWED_BASE), expected_latest_version=None
        )
        self.serve_default_pages()
        code, out, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual(0, code, err)
        self.assertEqual(
            ["REPOSITORY example/one pulls=3", "REPOSITORY example/two pulls=1", f"INPUT {self.input}"],
            out.splitlines(),
        )
        graphql = [call for call in self.github.calls if call[:3] == ["gh", "api", "graphql"] and not searches(call)]
        self.assertEqual(3, len(graphql), "one call per page, no per-pull calls")
        self.assertIn("after=cursor-1", graphql[1])
        self.assertIn("login=reviewer", graphql[0])
        self.assertNotIn(["gh", "api", "user"], self.github.calls, "a configured login needs no lookup")
        items = {
            f"{item['repository']}#{item['number']}": item
            for item in json.loads(self.input.read_text(encoding="utf-8"))
        }
        self.assertEqual(
            {
                "repository": "example/one",
                "number": 1,
                "url": "https://github.com/example/one/pull/1",
                "title": "Change 1",
                "author": "ada",
                "author_name": "Ada Lovelace",
                "requested_reviewers": ["reviewer"],
                "draft": False,
                "base_ref": "main",
                "base_sha": BASE_TIP,
                "head_sha": HEAD,
                "updated_at": "2026-03-01T00:00:00Z",
                "review_decision": None,
                "user_review_state": None,
                "user_review_sha": None,
                "user_review_id": None,
                "user_review_decision": None,
                "reviewed_head_sha": None,
                "reviewed_base_sha": None,
                "reviewed_version": None,
                "reviewed_incomplete": False,
                "ai_review": None,
            },
            items["example/one#1"],
        )
        second = items["example/one#2"]
        self.assertIsNone(second["author_name"], "a blank display name is unset")
        self.assertEqual(
            ("CHANGES_REQUESTED", USER_REVIEWED, REVIEW_ID, "CHANGES_REQUESTED"),
            (
                second["user_review_state"],
                second["user_review_sha"],
                second["user_review_id"],
                second["user_review_decision"],
            ),
        )
        self.assertEqual((OLD_HEAD, 1), (second["reviewed_head_sha"], second["reviewed_version"]))
        self.assertEqual(REVIEWED_BASE, second["reviewed_base_sha"], "the base the record says it was reviewed on")
        self.assertEqual("CHANGES_REQUESTED", second["ai_review"]["verdict"])
        self.assertEqual({"MUST_FIX": 1, "SHOULD_FIX": 0, "SUGGESTION": 0}, second["ai_review"]["counts"])
        self.assertTrue(second["ai_review"]["report"].endswith("review.md"))
        self.assertTrue(items["example/one#3"]["draft"])
        self.assertEqual("ghost", items["example/two#5"]["author"], "a deleted account is GitHub's ghost user")

    def test_a_retargeted_head_reviewed_at_a_new_version_is_collected_as_the_new_review(self) -> None:
        # Pinned before the collection read the review through review_identity: the re-review of the same head on
        # the base GitHub retargeted it to is the review the row holds, its version and base, not the first's.
        retargeted = "e" * 40
        commit_record(
            self.archive, "example/one", 2, archived_record(OLD_HEAD, base=REVIEWED_BASE), expected_latest_version=None
        )
        commit_record(
            self.archive,
            "example/one",
            2,
            archived_record(OLD_HEAD, base=retargeted, version=2),
            expected_latest_version=1,
        )
        self.serve_default_pages()
        code, out, err = self.run_main("collect", "--repository", "example/one", "--output", str(self.input))
        self.assertEqual((0, ""), (code, err), out)
        collected = {item["number"]: item for item in json.loads(self.input.read_text(encoding="utf-8"))}
        self.assertEqual(
            (OLD_HEAD, retargeted, 2),
            (
                collected[2]["reviewed_head_sha"],
                collected[2]["reviewed_base_sha"],
                collected[2]["reviewed_version"],
            ),
        )

    def test_collect_writes_its_input_under_a_new_temporary_directory_by_default(self) -> None:
        self.serve_default_pages()
        temporary = self.root / "tmp"
        temporary.mkdir()
        with mock.patch.object(tempfile, "tempdir", str(temporary)):
            code, out, err = self.run_main("collect")
        self.assertEqual(0, code, err)
        last = out.splitlines()[-1]
        self.assertTrue(last.startswith("INPUT "), out)
        input_path = Path(last.removeprefix("INPUT "))
        self.assertEqual(temporary, input_path.parent.parent)
        self.assertTrue(input_path.parent.name.startswith("update-pr-dashboard-input-"), input_path)
        self.assertEqual(4, len(json.loads(input_path.read_text(encoding="utf-8"))))
        code, out, err = self.run_main("update", "--input", str(input_path))
        self.assertEqual(0, code, err)

    def test_collect_refuses_an_input_file_inside_a_skill_tree(self) -> None:
        self.serve_default_pages()
        skills_root = Path(tp.__file__).resolve().parents[2]
        home = self.root / "home"
        targets = [
            skills_root / "update-pr-dashboard" / "input.json",  # beside SKILL.md, as the issue found it
            skills_root / "review-prs" / "input.json",
            home / ".claude" / "skills" / "update-pr-dashboard" / "input.json",
            home / ".agents" / "skills" / "update-pr-dashboard" / "input.json",
        ]
        with mock.patch.dict(os.environ, {"USERPROFILE": str(home), "HOME": str(home)}):
            for target in targets:
                self.addCleanup(target.unlink, missing_ok=True)  # if a regression wrote it
                with self.subTest(target=target):
                    code, out, err = self.run_main("collect", "--output", str(target))
                    self.assertEqual((1, ""), (code, err))
                    self.assertEqual(1, len(out.splitlines()), out)
                    self.assertTrue(out.startswith(f"FAILED {target} is inside the skills directory "), out)
                    self.assertFalse(target.exists())
        self.assertEqual([], self.github.calls)

    def test_explicit_repository_and_authenticated_login(self) -> None:
        self.configure(login=None)
        self.serve_default_pages()
        code, out, err = self.run_main("collect", "--repository", "example/two", "--output", str(self.input))
        self.assertEqual(0, code, err)
        self.assertEqual(["REPOSITORY example/two pulls=1", f"INPUT {self.input}"], out.splitlines())
        self.assertIn(["gh", "api", "user"], self.github.calls)

    def test_a_failed_repository_writes_no_input(self) -> None:
        self.serve_default_pages()
        self.input.parent.mkdir(parents=True)
        self.input.write_text("[]", encoding="utf-8")
        self.github.failures["example/two"] = ("", "GraphQL: Could not resolve to a Repository (repository)")
        code, out, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual((1, ""), (code, err))
        lines = out.splitlines()
        self.assertEqual("REPOSITORY example/one pulls=3", lines[0])
        self.assertTrue(lines[1].startswith("REPOSITORY_FAILED example/two GraphQL: Could not resolve"), lines)
        self.assertEqual(
            "FAILED 1 of 2 repositories could not be collected; no input was written and the dashboard keeps its "
            "previous rows",
            lines[-1],
        )
        self.assertNotIn("INPUT", out)
        self.assertEqual("[]", self.input.read_text(encoding="utf-8"), "the previous input is left untouched")

    def test_an_archive_that_cannot_be_read_fails_its_own_repository_and_keeps_the_others(self) -> None:
        # example/two#5's archive folder is a plain file, so listing it raises NotADirectoryError, an OSError no
        # narrower error wraps: the healthy repository keeps its line and the failing one is named.
        self.serve_default_pages()
        pulls = self.archive / "example" / "two" / "pulls"
        pulls.mkdir(parents=True)
        (pulls / "5").write_text("not a folder", encoding="utf-8")
        code, out, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual((1, ""), (code, err))
        self.assert_one_fact_per_line(out)
        lines = out.splitlines()
        self.assertEqual("REPOSITORY example/one pulls=3", lines[0])
        self.assertTrue(lines[1].startswith("REPOSITORY_FAILED example/two "), lines)
        # The reason names the folder; Windows prints its path's separators escaped, as a repr does.
        self.assertRegex(lines[1], r"two[\\/]+pulls[\\/]+5\b")
        self.assertTrue(lines[-1].startswith("FAILED 1 of 2 repositories"), lines)
        self.assertFalse(self.input.exists())

    def test_an_archive_read_error_of_each_os_kind_fails_only_its_repository(self) -> None:
        # Holds on every platform, by an injected error from the archive read of example/two alone.
        self.serve_default_pages()
        real = review_archive.pull_records
        for error in (
            PermissionError(errno.EACCES, os.strerror(errno.EACCES), "pulls/5"),
            NotADirectoryError(errno.ENOTDIR, os.strerror(errno.ENOTDIR), "pulls/5"),
            OSError(errno.EIO, os.strerror(errno.EIO), "pulls/5"),
        ):

            def pull_records(root: Path, repository: str, number: int, error: OSError = error) -> Any:
                if repository == "example/two":
                    raise error
                return real(root, repository, number)

            with self.subTest(type(error).__name__), mock.patch.object(tp, "pull_records", pull_records):
                code, out, err = self.run_main("collect", "--output", str(self.input))
                self.assertEqual((1, ""), (code, err))
                lines = out.splitlines()
                self.assertEqual("REPOSITORY example/one pulls=3", lines[0])
                self.assertEqual(f"REPOSITORY_FAILED example/two {error}", lines[1])
                self.assertTrue(lines[-1].startswith("FAILED 1 of 2 repositories"), lines)

    def crowded(self) -> None:
        """example/one#1 with a second page of review requests."""
        crowded = pull_node(
            1,
            reviewRequests={"pageInfo": {"hasNextPage": True}, "nodes": [{"requestedReviewer": {"login": "r0"}}]},
        )
        self.github.pages = {"example/one": [page([crowded, pull_node(2)])], "example/two": [page([])]}
        self.github.connection_pages[("example/one", 1, "reviewRequests")] = [
            connection_page(
                "reviewRequests", [{"requestedReviewer": {"login": f"r{n}"}} for n in range(100)], "cursor-1"
            ),
            connection_page(
                "reviewRequests", [{"requestedReviewer": {"login": "reviewer"}}, {"requestedReviewer": {}}]
            ),
        ]

    def test_a_pull_request_with_more_than_100_review_requests_is_collected_whole(self) -> None:
        self.crowded()
        code, out, err = self.run_main("collect", "--repository", "example/one", "--output", str(self.input))
        self.assertEqual(0, code, err)
        self.assertEqual(["REPOSITORY example/one pulls=2", f"INPUT {self.input}"], out.splitlines())
        item = json.loads(self.input.read_text(encoding="utf-8"))[0]
        self.assertEqual([f"r{n}" for n in range(100)] + ["reviewer"], item["requested_reviewers"])
        follow_ups = [call for call in self.github.calls if "number=1" in call]
        self.assertEqual(2, len(follow_ups), "two pages, for the crowded pull request alone")
        self.assertTrue(all(call[call.index("number=1") - 1] == "-F" for call in follow_ups), "the number is typed")

    def test_a_failed_follow_up_page_fails_its_repository(self) -> None:
        self.crowded()
        self.github.connection_failures[("example/one", 1, "reviewRequests")] = "HTTP 502: Bad Gateway"
        code, out, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual((1, ""), (code, err))
        lines = out.splitlines()
        self.assertTrue(lines[0].startswith("REPOSITORY_FAILED example/one HTTP 502: Bad Gateway"), lines)
        self.assertTrue(lines[-1].startswith("FAILED 1 of 2 repositories"), lines)
        self.assertFalse(self.input.exists())

    def test_a_multi_line_gh_error_is_printed_on_one_line(self) -> None:
        self.serve_default_pages()
        self.github.failures["example/two"] = ("", "GraphQL: Could not resolve\nREPOSITORY example/three pulls=9")
        code, out, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual((1, ""), (code, err))
        self.assert_one_fact_per_line(out)
        self.assertIn("REPOSITORY_FAILED example/two GraphQL: Could not resolve REPOSITORY example/three pulls=9", out)
        # A sign-in failure stops the collection with GitHub CLI's two-line message as one FAILED line.
        self.configure(login=None)
        self.github.user_failure = (
            4,
            "To get started with GitHub CLI, please run:  gh auth login\n"
            "Alternatively, populate the GH_TOKEN environment variable with a GitHub API authentication token.\n",
        )
        code, out, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual((1, ""), (code, err))
        self.assertEqual(
            [
                "FAILED To get started with GitHub CLI, please run: gh auth login Alternatively, populate the GH_TOKEN "
                "environment variable with a GitHub API authentication token."
            ],
            out.splitlines(),
        )

    def test_active_review_without_a_commit_fails_its_repository(self) -> None:
        orphan = pull_node(1, reviews={"nodes": [{"id": REVIEW_ID, "state": "APPROVED", "commit": None}]})
        self.github.pages["example/one"] = [page([orphan])]
        code, out, _ = self.run_main("collect", "--repository", "example/one", "--output", str(self.input))
        self.assertEqual(1, code)
        self.assertIn("user_review_sha is required for APPROVED", out)

    def test_a_base_branch_gone_or_naming_no_commit_collects_no_base_and_records_none(self) -> None:
        review = {"nodes": [{"id": REVIEW_ID, "state": "CHANGES_REQUESTED", "commit": {"oid": USER_REVIEWED}}]}
        bases: tuple[dict[str, Any] | None, ...] = (None, {"target": None}, {"target": {}})
        for base in bases:
            with self.subTest(base=base):
                self.github.pages["example/one"] = [page([pull_node(2, baseRef=base, reviews=review)])]
                code, out, err = self.run_main("collect", "--repository", "example/one", "--output", str(self.input))
                self.assertEqual((0, ""), (code, err), out)
                [collected] = json.loads(self.input.read_text(encoding="utf-8"))
                self.assertIsNone(collected["base_sha"])
                code, out, err = self.run_main("update", "--input", str(self.input))
                self.assertEqual((0, ""), (code, err), out)
                self.assertEqual({}, json.loads(self.record.read_text(encoding="utf-8"))["user_reviews"])

    def test_collect_reads_the_user_s_latest_deciding_review_beside_the_latest_review(self) -> None:
        commented = {"id": REVIEW_ID, "state": "COMMENTED", "commit": {"oid": USER_REVIEWED}}
        nodes = [
            pull_node(1, reviews={"nodes": [commented]}, decidingReviews={"nodes": [{"state": "APPROVED"}]}),
            pull_node(2, reviews={"nodes": [commented]}, decidingReviews={"nodes": []}),
            pull_node(3),
        ]
        self.github.pages["example/one"] = [page(nodes)]
        code, _, err = self.run_main("collect", "--repository", "example/one", "--output", str(self.input))
        self.assertEqual(0, code, err)
        graphql = next(call for call in self.github.calls if call[:3] == ["gh", "api", "graphql"])
        self.assertIn("states: [APPROVED, CHANGES_REQUESTED, DISMISSED]", " ".join(graphql))
        items = json.loads(self.input.read_text(encoding="utf-8"))
        self.assertEqual(
            [("COMMENTED", "APPROVED"), ("COMMENTED", None), (None, None)],
            [(value["user_review_state"], value["user_review_decision"]) for value in items],
        )

    def test_a_deciding_review_that_is_not_the_latest_deciding_one_fails_its_repository(self) -> None:
        approved = pull_node(
            1,
            reviews={"nodes": [{"id": REVIEW_ID, "state": "APPROVED", "commit": {"oid": HEAD}}]},
            decidingReviews={"nodes": [{"state": "CHANGES_REQUESTED"}]},
        )
        self.github.pages["example/one"] = [page([approved])]
        code, out, _ = self.run_main("collect", "--repository", "example/one", "--output", str(self.input))
        self.assertEqual(1, code)
        self.assertIn("user_review_decision must be APPROVED", out)

    def test_a_pull_request_without_its_deciding_reviews_fails_its_repository(self) -> None:
        node = pull_node(1)
        del node["decidingReviews"]
        self.github.pages["example/one"] = [page([node])]
        code, out, _ = self.run_main("collect", "--repository", "example/one", "--output", str(self.input))
        self.assertEqual(1, code)
        self.assertIn("REPOSITORY_FAILED example/one example/one pull-request data has an unexpected shape", out)

    def test_a_review_without_its_submitted_time_fails_its_repository(self) -> None:
        node = pull_node(1, reviews={"nodes": [{"id": REVIEW_ID, "state": "COMMENTED", "commit": {"oid": HEAD}}]})
        del node["reviews"]["nodes"][0]["submittedAt"]
        self.github.pages["example/one"] = [page([node])]
        code, out, _ = self.run_main("collect", "--repository", "example/one", "--output", str(self.input))
        self.assertEqual(1, code)
        self.assertIn("REPOSITORY_FAILED example/one example/one pull-request data has an unexpected shape", out)

    def test_rate_limit_stops_the_collection(self) -> None:
        for limited in ("example/one", "example/two"):  # first or later repository; both are collected at once
            with self.subTest(limited=limited):
                self.serve_default_pages()
                self.github.failures = {limited: ("", "API rate limit exceeded")}
                code, out, err = self.run_main("collect", "--output", str(self.input))
                self.assertEqual((1, ""), (code, err))
                self.assertEqual(1, len(out.splitlines()), out)
                self.assertTrue(out.startswith("FAILED API rate limit exceeded"), out)
                self.assertFalse(self.input.exists())
                # The limit was waited out with ejryan89-skill-core's bounded backoff before it stopped the collection.
                self.assertEqual([5.0, 10.0, 20.0, 40.0, 80.0], self.waits)
                self.waits.clear()

    def test_a_failed_ancestry_comparison_fails_its_repository(self) -> None:
        review_fixture.commit_fixture(self.archive)
        reviews = [
            {"id": REVIEW_ID, "state": "COMMENTED", "commit": {"oid": USER_REVIEWED}}
        ]  # not a review's head, so compared
        node = pull_node(12, headRefOid=review_fixture.HEADS[3], reviews={"nodes": reviews})
        self.github.pages = {"example/one": [page([node])], "example/two": [page([])]}
        cases: tuple[tuple[GitHubErrorKind, list[str]], ...] = (
            ("api", ["REPOSITORY_FAILED example/one HTTP 502: Bad Gateway", "REPOSITORY example/two pulls=0"]),
            ("forbidden", ["REPOSITORY_FAILED example/one HTTP 502: Bad Gateway", "REPOSITORY example/two pulls=0"]),
            ("network", []),  # stops the collection at once
            ("timeout", []),
        )
        for kind, expected in cases:
            with self.subTest(kind=kind):
                self.github.ancestry_failure = GitHubError("HTTP 502: Bad Gateway", kind=kind)
                code, out, err = self.run_main("collect", "--output", str(self.input))
                self.assertEqual((1, ""), (code, err))
                summary = (
                    "FAILED 1 of 2 repositories could not be collected; no input was written and the dashboard "
                    "keeps its previous rows"
                    if expected
                    else "FAILED HTTP 502: Bad Gateway"
                )
                self.assertEqual([*expected, summary], out.splitlines())
                self.assertFalse(self.input.exists())

    def serve_searches(self) -> None:
        """Open pull requests of the configured user in tracked and untracked repositories, one search over two
        pages."""
        self.github.searches = {
            "is:pr is:open archived:false author:reviewer": [search_page(["example/one", "Other/Three"])],
            "is:pr is:open archived:false review-requested:reviewer": [
                search_page(["other/four"], "cursor-1"),
                search_page(["example/two"]),
            ],
            "is:pr is:open archived:false reviewed-by:reviewer": [
                reviewed_search_page([reviewed_node("other/three", 3, user_review("APPROVED", "", review_comments()))])
            ],
        }

    def test_collect_names_each_repository_outside_the_set_where_the_user_has_an_open_pull_request(self) -> None:
        self.serve_default_pages()
        self.serve_searches()
        code, out, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(
            [
                "REPOSITORY example/one pulls=3",
                "REPOSITORY example/two pulls=1",
                "UNTRACKED_REPOSITORY other/four",
                "UNTRACKED_REPOSITORY other/three",
                f"INPUT {self.input}",
            ],
            out.splitlines(),
        )
        self.assertEqual(4, sum(searches(call) for call in self.github.calls), "every page of each search")
        # A named set is the set compared with.
        code, out, err = self.run_main("collect", "--repository-set", "primary", "--output", str(self.input))
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(
            ["UNTRACKED_REPOSITORY example/two", "UNTRACKED_REPOSITORY other/four", "UNTRACKED_REPOSITORY other/three"],
            [line for line in out.splitlines() if line.startswith("UNTRACKED_")],
        )

    def test_collect_of_named_repositories_searches_for_no_untracked_one(self) -> None:
        self.serve_default_pages()
        self.serve_searches()
        code, out, err = self.run_main("collect", "--repository", "example/one", "--output", str(self.input))
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(["REPOSITORY example/one pulls=3", f"INPUT {self.input}"], out.splitlines())
        self.assertFalse(any(searches(call) for call in self.github.calls))

    def test_a_failed_search_for_untracked_repositories_is_reported_without_failing_the_collection(self) -> None:
        self.serve_default_pages()
        self.github.search_failure = "HTTP 422: Validation Failed\nthe users cannot be searched"
        code, out, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(
            [
                "REPOSITORY example/one pulls=3",
                "REPOSITORY example/two pulls=1",
                "UNTRACKED_CHECK_FAILED HTTP 422: Validation Failed the users cannot be searched",
                f"INPUT {self.input}",
            ],
            out.splitlines(),
        )
        self.assertEqual(4, len(json.loads(self.input.read_text(encoding="utf-8"))))
        # A failed repository still fails the collection, with its FAILED line last.
        self.github.failures["example/two"] = ("", "HTTP 404: Not Found")
        code, out, _ = self.run_main("collect", "--output", str(self.root / "second.json"))
        self.assertEqual(1, code)
        self.assertIn(
            "UNTRACKED_CHECK_FAILED HTTP 422: Validation Failed the users cannot be searched", out.splitlines()
        )
        self.assertTrue(out.splitlines()[-1].startswith("FAILED 1 of 2 repositories"), out)


class ThreadReplyTests(TrackerPipelineFixture):
    """GitHub records a reply to a review thread as a COMMENTED review with no body that holds only the reply. Such a
    review is not the user's review of the pull request: the user's review is their latest one with a decision, a
    body, or a comment that starts a thread, read from every review of theirs when the latest one is not."""

    def collected(self, *nodes: dict[str, Any]) -> list[dict[str, Any]]:
        self.github.pages = {"example/one": [page(list(nodes))], "example/two": [page([])]}
        code, out, err = self.run_main("collect", "--repository", "example/one", "--output", str(self.input))
        self.assertEqual((0, ""), (code, err), out)
        return cast(list[dict[str, Any]], json.loads(self.input.read_text(encoding="utf-8")))

    def refused(self, *nodes: dict[str, Any]) -> str:
        """The collect output for `nodes`, which must fail example/one and write no input."""
        self.github.pages = {"example/one": [page(list(nodes))], "example/two": [page([])]}
        code, out, err = self.run_main("collect", "--repository", "example/one", "--output", str(self.input))
        self.assertEqual((1, ""), (code, err), out)
        self.assertFalse(self.input.exists())
        return out

    def follow_ups(self) -> list[list[str]]:
        """The gh calls that read one pull request's reviews again."""
        return [call for call in self.github.calls if "number=1" in call]

    @staticmethod
    def user_review(item: dict[str, Any]) -> tuple[Any, ...]:
        return item["user_review_state"], item["user_review_sha"], item["user_review_id"], item["user_review_decision"]

    @staticmethod
    def review(state: str, body: str, comments: dict[str, Any], review_id: str = REVIEW_ID) -> dict[str, Any]:
        return {
            "id": review_id,
            "state": state,
            "body": body,
            "submittedAt": "2026-11-01T00:00:00Z",
            "commit": {"oid": USER_REVIEWED},
            "comments": comments,
        }

    def test_a_reply_alone_is_no_review_and_leaves_the_pull_request_open_to_review(self) -> None:
        [item] = self.collected(pull_node(1, reviews={"nodes": [thread_reply()]}))
        self.assertEqual((None, None, None, None), self.user_review(item))
        self.assertEqual([], self.follow_ups(), "GitHub holds no earlier review of the user's")
        code, _, err = self.run_main("update", "--input", str(self.input))
        self.assertEqual((0, ""), (code, err))
        content = self.dashboard.read_text(encoding="utf-8")
        self.assertIn("### To Review (1)", content)
        self.assertIn("| example/one | [#1 Change 1](https://github.com/example/one/pull/1) | Open |", content)
        self.assertNotIn("Awaiting Response", content)
        self.assertNotIn("Reviewed with Comments", content)
        self.assertEqual({}, json.loads(self.record.read_text(encoding="utf-8"))["user_reviews"])

    def test_a_reply_after_a_review_leaves_that_review_the_user_s(self) -> None:
        cases = {
            "COMMENTED": None,
            "CHANGES_REQUESTED": "CHANGES_REQUESTED",
            "APPROVED": "APPROVED",
            "DISMISSED": "DISMISSED",
        }
        for state, decision in cases.items():
            with self.subTest(state=state):
                self.github.calls.clear()
                earlier = self.review(state, "Two questions.", review_comments(False))
                deciding = {"nodes": [{"state": decision}] if decision else []}
                node = pull_node(
                    1,
                    reviews={"pageInfo": {"hasPreviousPage": True}, "nodes": [thread_reply()]},
                    decidingReviews=deciding,
                )
                # Every review of the user's, two pages of them, the reply the latest.
                self.github.connection_pages[("example/one", 1, "reviews")] = [
                    connection_page("reviews", [earlier], "cursor-1"),
                    connection_page("reviews", [thread_reply()]),
                ]
                [item] = self.collected(node)
                self.assertEqual((state, USER_REVIEWED, REVIEW_ID, decision), self.user_review(item))
                follow_ups = self.follow_ups()
                self.assertEqual(2, len(follow_ups), "both pages of the user's reviews")
                for call in follow_ups:
                    self.assertIn("login=reviewer", call)
                    self.assertEqual("-F", call[call.index("number=1") - 1], "the number is typed")

    def test_replies_after_no_review_leave_no_review(self) -> None:
        node = pull_node(1, reviews={"pageInfo": {"hasPreviousPage": True}, "nodes": [thread_reply("PRR_kwDOlast")]})
        self.github.connection_pages[("example/one", 1, "reviews")] = [
            connection_page("reviews", [thread_reply(), thread_reply("PRR_kwDOlast")])
        ]
        [item] = self.collected(node)
        self.assertEqual((None, None, None, None), self.user_review(item))
        self.assertEqual(1, len(self.follow_ups()))

    def test_a_commented_review_with_content_of_its_own_counts_without_reading_earlier_reviews(self) -> None:
        cases = {
            "a comment that starts a thread, as a single comment on a line leaves": ("", review_comments(False)),
            "a reply and a comment that starts a thread": ("", review_comments(True, False)),
            "a body beside a reply": ("Looks right.", review_comments(True)),
            "a body alone": ("Looks right.", review_comments()),
        }
        for name, (body, comments) in cases.items():
            with self.subTest(name):
                self.github.calls.clear()
                review = self.review("COMMENTED", body, comments)
                node = pull_node(1, reviews={"pageInfo": {"hasPreviousPage": True}, "nodes": [review]})
                [item] = self.collected(node)
                self.assertEqual(("COMMENTED", USER_REVIEWED, REVIEW_ID, None), self.user_review(item))
                self.assertEqual([], self.follow_ups())

    def test_a_decision_holding_only_a_reply_counts(self) -> None:
        for state in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            with self.subTest(state=state):
                self.github.calls.clear()
                review = self.review(state, "", review_comments(True))
                node = pull_node(1, reviews={"pageInfo": {"hasPreviousPage": True}, "nodes": [review]})
                [item] = self.collected(node)
                self.assertEqual((state, USER_REVIEWED, REVIEW_ID, state), self.user_review(item))
                self.assertEqual([], self.follow_ups())

    def test_a_commented_review_with_a_blank_body_and_no_comment_that_starts_a_thread_is_no_review(self) -> None:
        cases = {
            "no comments, as a reply deleted later leaves": ("", review_comments()),
            "a blank body beside a reply": (" \n", review_comments(True)),
            "replies alone": ("", review_comments(True, True)),
        }
        for name, (body, comments) in cases.items():
            with self.subTest(name):
                self.github.calls.clear()
                [item] = self.collected(pull_node(1, reviews={"nodes": [self.review("COMMENTED", body, comments)]}))
                self.assertEqual((None, None, None, None), self.user_review(item))

    def test_a_review_whose_first_comments_are_all_replies_is_read_with_more_of_them(self) -> None:
        first = self.review("COMMENTED", "", review_comments(*[True] * 10, more=True))
        node = pull_node(1, reviews={"nodes": [first]})
        whole = self.review("COMMENTED", "", review_comments(*[True] * 10, False))
        self.github.connection_pages[("example/one", 1, "reviews")] = [connection_page("reviews", [whole])]
        [item] = self.collected(node)
        self.assertEqual(("COMMENTED", USER_REVIEWED, REVIEW_ID, None), self.user_review(item))
        self.assertEqual(1, len(self.follow_ups()))

    def crowded(self, rest: list[bool]) -> dict[str, Any]:
        """example/one#1, whose user's latest review has no body and 100 comments read, all replies to review threads,
        then `rest` past them, after an earlier review with a body."""
        first = self.review("COMMENTED", "", review_comments(*[True] * 10, more=True), REPLY_ID)
        crowded = self.review("COMMENTED", "", review_comments(*[True] * 100, more=True), REPLY_ID)
        earlier = self.review("COMMENTED", "A question.", review_comments())
        self.github.connection_pages[("example/one", 1, "reviews")] = [connection_page("reviews", [earlier, crowded])]
        self.github.comment_pages[REPLY_ID] = [
            comment_page(*[True] * 100, cursor="cursor-1"),
            comment_page(*rest),
        ]
        return pull_node(1, reviews={"nodes": [first]})

    def test_a_review_whose_hundred_comments_read_are_all_replies_is_read_with_every_comment(self) -> None:
        cases = {
            "a comment past them that starts a thread makes it the user's review": ([True, False], REPLY_ID),
            "replies alone past them leave the earlier review the user's": ([True, True], REVIEW_ID),
        }
        for name, (rest, review_id) in cases.items():
            with self.subTest(name):
                self.github.calls.clear()
                [item] = self.collected(self.crowded(rest))
                self.assertEqual(("COMMENTED", USER_REVIEWED, review_id, None), self.user_review(item))
                comment_reads = [call for call in self.github.calls if f"id={REPLY_ID}" in call]
                self.assertEqual(2, len(comment_reads), "both pages of the crowded review's comments")

    def test_a_failed_read_of_the_user_s_reviews_fails_its_repository_and_leaves_the_dashboard_as_it_was(self) -> None:
        """What the user sees: a REPOSITORY_FAILED line naming the error and a last FAILED line, with no input written,
        so the skill stops before the update and every row of the dashboard stays as it was."""
        # Each read that fails: GitHub's answer to the reading of every review, then to that of a review's comments.
        failures: dict[str, tuple[dict[tuple[str, int, str], str], dict[str, str]]] = {
            "every review": ({("example/one", 1, "reviews"): "HTTP 404: Not Found"}, {}),
            "a review's comments": ({}, {REPLY_ID: "HTTP 404: Not Found"}),
        }
        before = self.dashboard.read_text(encoding="utf-8")
        for name, (connection_failures, comment_failures) in failures.items():
            with self.subTest(name):
                self.github.connection_failures = connection_failures
                self.github.comment_failures = comment_failures
                lines = self.refused(self.crowded([False])).splitlines()
                self.assertTrue(lines[0].startswith("REPOSITORY_FAILED example/one HTTP 404: Not Found"), lines)
                self.assertTrue(lines[-1].startswith("FAILED 1 of 1 repositories"), lines)
                self.assertEqual(before, self.dashboard.read_text(encoding="utf-8"))

    def test_a_review_of_an_unexpected_shape_among_every_review_fails_its_repository(self) -> None:
        cases: dict[str, tuple[dict[str, Any], str]] = {
            "a review without its body": (
                {k: v for k, v in thread_reply().items() if k != "body"},
                "example/one pull-request data has an unexpected shape",
            ),
            "a crowded review without an ID to read its comments by": (
                {**self.review("COMMENTED", "", review_comments(True, more=True)), "id": None},
                "example/one#1 has a review of the user's whose comments read are all replies to review threads",
            ),
        }
        for name, (review, message) in cases.items():
            with self.subTest(name):
                self.github.calls.clear()
                self.github.connection_pages[("example/one", 1, "reviews")] = [connection_page("reviews", [review])]
                node = pull_node(1, reviews={"pageInfo": {"hasPreviousPage": True}, "nodes": [thread_reply()]})
                self.assertIn(f"REPOSITORY_FAILED example/one {message}", self.refused(node))
                self.assertEqual([], [call for call in self.github.calls if any(a.startswith("id=") for a in call)])

    def test_a_pull_request_only_replied_on_and_never_asked_for_review_drops_off_the_dashboard(self) -> None:
        """A tracking change of this fix: a reply was a review before, which kept such a pull request on the dashboard
        under Awaiting Response; now it is not the user's to track."""
        unrequested = {"pageInfo": {"hasNextPage": False}, "nodes": []}
        node = pull_node(1, reviewRequests=unrequested, reviews={"nodes": [thread_reply()]})
        self.track("example/one#1")
        self.collected(node)
        code, out, err = self.run_main("update", "--input", str(self.input))
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(f"UPDATED {self.dashboard} rows=0", out.splitlines()[0])
        record = json.loads(self.record.read_text(encoding="utf-8"))
        self.assertEqual(([], {}), (record["pulls"], record["user_reviews"]))

    def test_a_review_without_its_body_comments_or_reply_links_fails_its_repository(self) -> None:
        def without(*path: str | int) -> dict[str, Any]:
            node = pull_node(1, reviews={"pageInfo": {"hasPreviousPage": True}, "nodes": [thread_reply()]})
            parent: Any = node["reviews"]
            for key in path[:-1]:
                parent = parent[key]
            del parent[path[-1]]
            return node

        for path in (
            ("pageInfo",),
            ("pageInfo", "hasPreviousPage"),
            ("nodes", 0, "body"),
            ("nodes", 0, "comments"),
            ("nodes", 0, "comments", "pageInfo"),
            ("nodes", 0, "comments", "nodes", 0, "replyTo"),
        ):
            with self.subTest(path=path):
                self.github.calls.clear()
                out = self.refused(without(*path))
                self.assertIn(
                    "REPOSITORY_FAILED example/one example/one pull-request data has an unexpected shape", out
                )
                self.assertEqual([], self.follow_ups())

    def test_a_decision_without_its_body_or_comments_fails_its_repository(self) -> None:
        for field in ("body", "comments"):
            with self.subTest(field=field):
                node = pull_node(1, reviews={"nodes": [self.review("APPROVED", "Ship it.", review_comments())]})
                del node["reviews"]["nodes"][0][field]
                out = self.refused(node)
                self.assertIn("pull-request data has an unexpected shape", out)

    def test_reviews_read_in_part_are_refused_rather_than_taken_as_no_review(self) -> None:
        cases = {
            "earlier reviews left unread": (
                {"pageInfo": {"hasPreviousPage": True}, "nodes": [thread_reply()]},
                "has reviews of the user's earlier than those read",
            ),
            "comments left unread": (
                {
                    "pageInfo": {"hasPreviousPage": False},
                    "nodes": [self.review("COMMENTED", "", review_comments(True, more=True))],
                },
                "has a review of the user's whose comments read are all replies to review threads and that has more",
            ),
        }
        for name, (reviews, message) in cases.items():
            with self.subTest(name):
                node = pull_node(1, reviews=reviews)
                with self.assertRaisesRegex(tp.CollectionError, f"^example/one#1 {message}"):
                    tp.tracker_item("example/one", node, self.archive)


class UntrackedReplyTests(TrackerPipelineFixture):
    """GitHub's `reviewed-by:` search also finds a pull request whose only review by the user is the one GitHub records
    for a reply to a review thread. A repository is named as untracked on that search's account only when a pull
    request it found holds a review of the user's that counts, told as the collection tells it."""

    REVIEWED = "is:pr is:open archived:false reviewed-by:reviewer"

    def untracked(self, *nodes: dict[str, Any]) -> list[str]:
        """The UNTRACKED_ lines a collection of the default set prints when the `reviewed-by:` search finds `nodes`;
        the collection itself succeeds and writes its input."""
        self.serve_default_pages()
        self.github.searches[self.REVIEWED] = [reviewed_search_page(list(nodes))]
        code, out, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual((0, ""), (code, err), out)
        self.assertEqual(f"INPUT {self.input}", out.splitlines()[-1])
        return [line for line in out.splitlines() if line.startswith("UNTRACKED_")]

    def follow_ups(self) -> list[list[str]]:
        """The gh calls that read one pull request's reviews or one review's comments again."""
        return [call for call in self.github.calls if any(arg.startswith(("number=", "id=")) for arg in call)]

    def test_the_page_query_and_the_reviewed_search_read_the_same_latest_review(self) -> None:
        def flat(query: str) -> str:
            return " ".join(query.split())

        selection = flat(
            """
            reviews(last: 1, author: $login, states: [APPROVED, CHANGES_REQUESTED, COMMENTED, DISMISSED]) {
              pageInfo { hasPreviousPage }
              nodes {
                id state body submittedAt commit { oid }
                comments(first: 10) { pageInfo { hasNextPage } nodes { replyTo { id } } }
              }
            }
            """
        )
        pulls = flat(tp.PULLS_QUERY)
        search = flat(tp.REVIEWED_SEARCH_QUERY)
        for name, query in (("PULLS_QUERY", pulls), ("REVIEWED_SEARCH_QUERY", search)):
            with self.subTest(name):
                self.assertNotIn("LATEST_USER_REVIEW", query)
                self.assertEqual(1, query.count(selection), query)
        self.assertIn(f"nodes {{ ... on PullRequest {{ number repository {{ nameWithOwner }} {selection} }} }}", search)
        self.assertIn(f"}} }} {selection} decidingReviews: reviews(last: 1, author: $login,", pulls)
        self.assertIn("query($q: String!, $login: String!, $after: String)", search)

    def test_a_repository_where_the_user_only_replied_is_not_named(self) -> None:
        cases = {
            "a reply to a thread": thread_reply(),
            "several replies submitted together": user_review("COMMENTED", "", review_comments(True, True)),
            "a blank body beside a reply": user_review("COMMENTED", " \n", review_comments(True)),
            "no comments, as a reply deleted later leaves": user_review("COMMENTED", "", review_comments()),
        }
        for name, review in cases.items():
            with self.subTest(name):
                self.github.calls.clear()
                self.assertEqual([], self.untracked(reviewed_node("other/five", 5, review)))
                self.assertEqual([], self.follow_ups(), "GitHub holds no earlier review of the user's")

    def test_a_repository_where_the_user_reviewed_is_named_without_reading_more(self) -> None:
        cases = {
            "a comment that starts a thread": user_review("COMMENTED", "", review_comments(False)),
            "a reply and a comment that starts a thread": user_review("COMMENTED", "", review_comments(True, False)),
            "a body beside a reply": user_review("COMMENTED", "Looks right.", review_comments(True)),
            "a decision holding only a reply": user_review("APPROVED", "", review_comments(True)),
            "a dismissed review": user_review("DISMISSED", "", review_comments()),
        }
        for name, review in cases.items():
            with self.subTest(name):
                self.github.calls.clear()
                node = reviewed_node("Other/Five", 5, review, earlier=True)
                self.assertEqual(["UNTRACKED_REPOSITORY other/five"], self.untracked(node))
                self.assertEqual([], self.follow_ups())

    def test_every_review_of_the_user_s_is_read_when_the_latest_is_a_reply(self) -> None:
        cases = {
            "an earlier review with a body": ([user_review("COMMENTED", "A question.", review_comments())], True),
            "earlier replies alone": ([thread_reply("PRR_kwDOfirst")], False),
        }
        for name, (earlier, named) in cases.items():
            with self.subTest(name):
                self.github.calls.clear()
                self.github.connection_pages[("other/five", 5, "reviews")] = [
                    connection_page("reviews", [*earlier, thread_reply()])
                ]
                lines = self.untracked(reviewed_node("other/five", 5, thread_reply(), earlier=True))
                self.assertEqual(["UNTRACKED_REPOSITORY other/five"] if named else [], lines)
                [call] = self.follow_ups()
                self.assertIn("login=reviewer", call)
                self.assertEqual("-F", call[call.index("number=5") - 1], "the number is typed")

    def test_a_review_whose_comments_read_are_all_replies_is_read_with_every_comment(self) -> None:
        for rest, named in (((True, False), True), ((True,), False)):
            with self.subTest(rest=rest):
                self.github.calls.clear()
                latest = user_review("COMMENTED", "", review_comments(*[True] * 10, more=True), REPLY_ID)
                crowded = user_review("COMMENTED", "", review_comments(*[True] * 100, more=True), REPLY_ID)
                self.github.connection_pages[("other/five", 5, "reviews")] = [connection_page("reviews", [crowded])]
                self.github.comment_pages[REPLY_ID] = [
                    comment_page(*[True] * 100, cursor="cursor-1"),
                    comment_page(*rest),
                ]
                lines = self.untracked(reviewed_node("other/five", 5, latest))
                self.assertEqual(["UNTRACKED_REPOSITORY other/five"] if named else [], lines)
                self.assertEqual(3, len(self.follow_ups()), "every review, then both comment pages")

    def test_no_review_is_read_in_a_repository_already_tracked_or_named(self) -> None:
        self.github.searches["is:pr is:open archived:false author:reviewer"] = [search_page(["Other/Four"])]
        reviewed = user_review("COMMENTED", "Looks right.", review_comments())
        nodes = [
            reviewed_node("example/one", 1, thread_reply(), earlier=True),
            reviewed_node("other/four", 4, thread_reply(), earlier=True),
            reviewed_node("other/five", 5, reviewed),
            reviewed_node("other/five", 6, thread_reply(), earlier=True),
        ]
        self.assertEqual(["UNTRACKED_REPOSITORY other/five", "UNTRACKED_REPOSITORY other/four"], self.untracked(*nodes))
        self.assertEqual([], self.follow_ups())

    def test_a_failed_read_of_the_user_s_reviews_fails_the_check_and_names_no_repository(self) -> None:
        reviewed = reviewed_node("other/four", 4, user_review("APPROVED", "", review_comments()))
        cases = {
            "every review": ("connection", reviewed_node("other/five", 5, thread_reply(), earlier=True)),
            "a review's comments": (
                "comments",
                reviewed_node(
                    "other/five", 5, user_review("COMMENTED", "", review_comments(True, more=True), REPLY_ID)
                ),
            ),
        }
        for name, (read, node) in cases.items():
            with self.subTest(name):
                self.github.connection_failures.clear()
                self.github.comment_failures.clear()
                crowded = user_review("COMMENTED", "", review_comments(*[True] * 100, more=True), REPLY_ID)
                self.github.connection_pages[("other/five", 5, "reviews")] = [connection_page("reviews", [crowded])]
                if read == "connection":
                    self.github.connection_failures[("other/five", 5, "reviews")] = "HTTP 404: Not Found"
                else:
                    self.github.comment_failures[REPLY_ID] = "HTTP 404: Not Found"
                [line] = self.untracked(reviewed, node)
                self.assertTrue(line.startswith("UNTRACKED_CHECK_FAILED "), line)
                self.assertIn("HTTP 404: Not Found", line)
                self.assertEqual(4, len(json.loads(self.input.read_text(encoding="utf-8"))), "the input is written")

    def test_a_pull_request_of_an_unexpected_shape_fails_the_check_and_names_no_repository(self) -> None:
        def shaped(edit: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
            node = reviewed_node("other/five", 5, thread_reply())
            edit(node)
            return node

        cases: dict[str, tuple[dict[str, Any], str]] = {
            "no number": (shaped(lambda node: node.pop("number")), "other/five search data has an unexpected shape"),
            "a number that is text": (
                shaped(lambda node: node.update(number="5")),
                "other/five search data has an unexpected shape",
            ),
            "a number that is true": (
                shaped(lambda node: node.update(number=True)),
                "other/five search data has an unexpected shape",
            ),
            "no reviews": (
                shaped(lambda node: node.pop("reviews")),
                "other/five#5 search data has an unexpected shape",
            ),
            "reviews without their pageInfo": (
                shaped(lambda node: node["reviews"].pop("pageInfo")),
                "other/five#5 search data has an unexpected shape",
            ),
            "a review without its body": (
                shaped(lambda node: node["reviews"]["nodes"][0].pop("body")),
                "other/five#5 search data has an unexpected shape",
            ),
            "a review without its comments": (
                shaped(lambda node: node["reviews"]["nodes"][0].pop("comments")),
                "other/five#5 search data has an unexpected shape",
            ),
            "a comment without its replyTo": (
                shaped(lambda node: node["reviews"]["nodes"][0]["comments"]["nodes"][0].pop("replyTo")),
                "other/five#5 search data has an unexpected shape",
            ),
            "a page flag that is null": (
                shaped(lambda node: node["reviews"]["pageInfo"].update(hasPreviousPage=None)),
                "other/five#5 reviews.pageInfo.hasPreviousPage must be a boolean, found null",
            ),
        }
        reviewed = reviewed_node("other/four", 4, user_review("APPROVED", "", review_comments()))
        for name, (node, message) in cases.items():
            with self.subTest(name):
                self.assertEqual([f"UNTRACKED_CHECK_FAILED {message}"], self.untracked(reviewed, node))

    def test_a_review_whose_comments_cannot_be_read_further_fails_the_check(self) -> None:
        crowded = user_review("COMMENTED", "", review_comments(True, more=True))
        crowded["id"] = None
        self.github.connection_pages[("other/five", 5, "reviews")] = [connection_page("reviews", [crowded])]
        node = reviewed_node("other/five", 5, user_review("COMMENTED", "", review_comments(True, more=True)))
        [line] = self.untracked(node)
        self.assertEqual(
            "UNTRACKED_CHECK_FAILED other/five#5 has a review of the user's whose comments read are all replies to "
            "review threads and that has more, so whether it is their review cannot be told",
            line,
        )


class ExitContractTests(TrackerPipelineFixture):
    """The process-level contract: 1 with a last stdout line FAILED for a failure, 2 for usage alone."""

    def execute(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable,
                "-B",
                str(SCRIPT_DIRECTORY / "dashboard_pipeline.py"),
                "--config",
                str(self.config_path),
                *arguments,
            ],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )

    def test_a_runtime_failure_exits_1_with_failed_on_stdout(self) -> None:
        result = self.execute("update", "--input", str(self.root / "absent.json"))
        self.assertEqual((1, ""), (result.returncode, result.stderr))
        self.assertEqual(1, len(result.stdout.splitlines()), result.stdout)
        self.assertTrue(result.stdout.startswith("FAILED "), result.stdout)
        self.assertIn("absent.json", result.stdout)

    def test_a_usage_error_exits_2(self) -> None:
        for arguments in ((), ("unknown",), ("update",), ("override", "--set"), ("repository",)):
            with self.subTest(arguments=arguments):
                result = self.execute(*arguments)
                self.assertEqual((2, ""), (result.returncode, result.stdout))
                self.assertIn("usage:", result.stderr)


class UnwritableInputTests(TrackerPipelineFixture):
    def test_collect_refuses_an_input_it_cannot_write_before_github_is_asked(self) -> None:
        self.serve_default_pages()
        self.configure(login=None)  # so the first request would be the login's
        held = self.root / "held.json"
        held.write_text("[]", encoding="utf-8")
        held.chmod(stat.S_IREAD)
        self.addCleanup(held.chmod, stat.S_IREAD | stat.S_IWRITE)
        folder = self.root / "folder.json"
        folder.mkdir()
        blocker = self.root / "blocker"
        blocker.write_text("not a folder", encoding="utf-8")
        for output, reason in (
            (held, "the file is read-only; make it writable to replace it"),
            (folder, "a folder is in the file's place"),
            (blocker / "input.json", "its folder takes no new file"),
        ):
            with self.subTest(output=output.name):
                before = sorted(self.root.rglob("*"))
                code, out, err = self.run_main("collect", "--output", str(output))
                self.assertEqual((1, "", 1), (code, err, len(out.splitlines())), out)
                self.assertTrue(out.startswith("FAILED "), out)
                self.assertIn(reason, out)
                self.assertEqual([], self.github.calls)
                self.assertEqual(before, sorted(self.root.rglob("*")))


class UpdateTests(TrackerPipelineFixture):
    def collect(self) -> None:
        commit_record(self.archive, "example/one", 2, archived_record(OLD_HEAD), expected_latest_version=None)
        self.serve_default_pages()
        code, _, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual(0, code, err)

    def test_update_takes_every_other_argument_from_the_configuration(self) -> None:
        self.collect()
        self.configure(overrides={"example/two#5": "on hold"}, author_names={"BOB": "Robert Tables"})
        code, out, err = self.run_main("update", "--input", str(self.input), "--candidates")
        self.assertEqual(0, code, err)
        self.assertEqual(
            [
                f"UPDATED {self.dashboard} rows=4",
                # Pull 2's two commits for the user's review and its reviewed head for the AI's, each from the base
                # branch, which is still at the base tip recorded for the review.
                "GITHUB_CALLS 3",
                "CANDIDATE missing example/one#1",
                "CANDIDATE stale example/one#2",
                "CANDIDATE missing example/one#3",
            ],
            out.splitlines(),
        )
        content = self.dashboard.read_text(encoding="utf-8")
        self.assertTrue(content.startswith(f"# Mine\n{START}\n"))
        self.assertTrue(content.endswith(f"{END}\nNotes stay.\n"))
        self.assertNotIn("old rows", content)
        self.assertIn("| example/one | [#1 Change 1](https://github.com/example/one/pull/1) | Open |", content)
        self.assertIn("### Awaiting Response (1)", content)
        self.assertIn(
            "| Robert Tables | example/one | [#2 Change 2](https://github.com/example/one/pull/2) | "
            "Changes Requested |",
            content,
            "configured name replaces a blank profile name",
        )
        self.assertIn("### On Hold (1)", content)
        self.assertIn("| example/two | [#5 Change 5](https://github.com/example/two/pull/5) | Open |", content)
        self.assertIn(f"vscode://file/{self.config_path.as_posix().replace(' ', '%20')}", content)
        self.assertIn("### My PRs (1)", content)
        missing = {"state": "missing", "reviewed_head_sha": None, "reviewed_version": None}
        self.assertEqual(
            {
                "schema_version": 4,
                "pulls": ["example/one#1", "example/one#2", "example/one#3", "example/two#5"],
                "reviews": {
                    "example/one#1": missing,
                    "example/one#2": {"state": "stale", "reviewed_head_sha": OLD_HEAD, "reviewed_version": 1},
                    "example/one#3": missing,
                    "example/two#5": missing,
                },
                "user_reviews": {
                    "example/one#2": {
                        "user_review_sha": USER_REVIEWED,
                        "base_sha": BASE_TIP,
                        "user_review_id": REVIEW_ID,
                    }
                },
            },
            json.loads(self.record.read_text(encoding="utf-8")),
        )

    def test_update_records_every_pull_request_the_user_relates_to_whether_or_not_its_row_shows(self) -> None:
        unrelated = pull_node(7, reviewRequests={"pageInfo": {"hasNextPage": False}, "nodes": []})
        approved = pull_node(8, reviews={"nodes": [{"id": REVIEW_ID, "state": "APPROVED", "commit": {"oid": HEAD}}]})
        self.github.pages["example/one"] = [page([pull_node(1), unrelated, approved])]
        self.github.pages["example/two"] = [page([])]
        self.track("example/one#99")
        code, _, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual(0, code, err)
        code, out, err = self.run_main("update", "--input", str(self.input), "--remove", "example/one#1")
        self.assertEqual(0, code, err)
        self.assertEqual(f"UPDATED {self.dashboard} rows=0", out.splitlines()[0], "removed and approved rows hide")
        # The record replaces the last one: a removed or approved pull request is still held, an unrelated one never.
        self.assertEqual(
            {
                "schema_version": 4,
                "pulls": ["example/one#1", "example/one#8"],
                "reviews": {},
                # The approved pull request keeps the base its review is compared from, though its row is hidden.
                "user_reviews": {
                    "example/one#8": {"user_review_sha": HEAD, "base_sha": BASE_TIP, "user_review_id": REVIEW_ID}
                },
            },
            json.loads(self.record.read_text(encoding="utf-8")),
        )

    def test_an_update_that_writes_no_dashboard_records_nothing(self) -> None:
        self.collect()
        self.dashboard.write_text("no markers\n", encoding="utf-8")
        code, out, _ = self.run_main("update", "--input", str(self.input))
        self.assertEqual(1, code)
        self.assertIn("marker", out)
        self.assertFalse(self.record.exists())

    def collect_fixture(self, reviews: list[dict[str, Any]], version: int = 3) -> tuple[dict[str, Any], str]:
        """Collect and render example/one#12 of the review fixture, at the head of its review `version`, with the
        configured user's reviews, listed on the base commit the fixture's records name, so its reviewed head needs no
        comparison."""
        node = pull_node(
            12,
            url="https://github.com/example/one/pull/12",
            headRefOid=review_fixture.head_of(version),
            baseRef={"target": {"oid": "0" * 40}},
            reviews={"nodes": reviews},
        )
        self.github.pages["example/one"] = [page([node])]
        self.github.pages["example/two"] = [page([])]
        code, _, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual(0, code, err)
        item = next(item for item in json.loads(self.input.read_text(encoding="utf-8")) if item["number"] == 12)
        code, _, err = self.run_main("update", "--input", str(self.input))
        self.assertEqual(0, code, err)
        row = next(line for line in self.dashboard.read_text(encoding="utf-8").splitlines() if "#12 " in line)
        return item, row

    def test_collect_reads_each_record_once(self) -> None:
        review_fixture.commit_fixture(self.archive)
        reviews = [{"id": REVIEW_ID, "state": "COMMENTED", "commit": {"oid": review_fixture.HEADS[1]}}]
        validate = validate_record_pair
        with mock.patch.object(review_archive, "validate_record_pair", wraps=validate) as read:
            item, _ = self.collect_fixture(reviews)
        self.assertEqual(3, read.call_count, "three versions, each validated once")
        self.assertEqual(review_fixture.HEADS[3], item["reviewed_head_sha"])
        self.assertEqual({"version": 1, "new": 1, "addressed": 1}, item["ai_review"]["since_review"])

    def compares(self) -> list[list[str]]:
        return [call for call in self.github.calls if call[-1].endswith("?per_page=1")]

    def test_the_findings_cell_shows_open_findings_and_what_moved_since_the_users_review(self) -> None:
        review_fixture.commit_fixture(self.archive)
        heads = review_fixture.HEADS
        between = "e" * 40  # a commit after version 2's head and before version 3's
        self.github.comparisons = {
            (heads[3], between): "behind",
            (heads[2], between): "ahead",
            (heads[3], OLD_HEAD): "behind",
            (heads[2], OLD_HEAD): "behind",
            (heads[1], OLD_HEAD): "behind",
        }
        for sha, since, cell, compared in (
            (
                heads[1],
                {"version": 1, "new": 1, "addressed": 1},
                "1M 1S open (1 repeat) · 1 new, 1 addressed since your review",
                0,
            ),
            (between, {"version": 2, "new": 1, "addressed": 0}, "1M 1S open (1 repeat) · 1 new since your review", 2),
            (OLD_HEAD, {"version": 0, "new": 2, "addressed": 0}, "1M 1S open (1 repeat) · 2 new since your review", 3),
            (
                heads[3],
                {"version": 3, "new": 0, "addressed": 0},
                "1M 1S open (1 repeat) · unchanged since your review",
                0,
            ),
            (USER_REVIEWED, None, "1M 1S open (1 repeat) · 1 addressed", 1),  # GitHub cannot compare it
            (None, None, "1M 1S open (1 repeat) · 1 addressed", 0),
        ):
            with self.subTest(sha=sha):
                self.github.calls.clear()
                reviews = [{"id": REVIEW_ID, "state": "COMMENTED", "commit": {"oid": sha}}] if sha else []
                item, row = self.collect_fixture(reviews)
                self.assertEqual(
                    {
                        "open": {"MUST_FIX": 1, "SHOULD_FIX": 0, "SUGGESTION": 1},
                        "repeats": 1,
                        "unverified": {"MUST_FIX": 0, "SHOULD_FIX": 0, "SUGGESTION": 0},
                        "addressed": 1,
                        "since": 1,
                        "version": 3,
                    },
                    item["ai_review"]["ledger"],
                )
                self.assertEqual((since, 0), (item["ai_review"]["since_review"], item["ai_review"]["flagged"]))
                self.assertIn(f"| Changes Requested | {cell} | [AI Review]", row)
                self.assertEqual(compared, len(self.compares()), "an exact head match needs no comparison")

    def test_a_version_written_after_the_users_review_at_its_commit_is_not_the_baseline(self) -> None:
        review_fixture.commit_fixture(self.archive)
        heads = review_fixture.HEADS
        # Version 1 was written at 2026-10-01T09:30Z and version 2 at 2026-10-02T09:30Z.
        for submitted, since, cell in (
            # Before version 1 was written at the commit the user reviewed: every open finding is new.
            ("2026-10-01T09:00:00Z", {"version": 0, "new": 2, "addressed": 0}, "· 2 new since your review"),
            # In the same second: the user cannot be said to have seen it.
            ("2026-10-01T09:30:00Z", {"version": 0, "new": 2, "addressed": 0}, "· 2 new since your review"),
            # The same instant, in another offset.
            ("2026-10-01T11:30:00+02:00", {"version": 0, "new": 2, "addressed": 0}, "· 2 new since your review"),
            # After it: version 1 is the baseline.
            (
                "2026-10-01T09:30:01Z",
                {"version": 1, "new": 1, "addressed": 1},
                "· 1 new, 1 addressed since your review",
            ),
            # GitHub states no time, so the review cannot be placed: the cell falls back to what was addressed.
            (None, None, "· 1 addressed"),
            ("not a time", None, "· 1 addressed"),
        ):
            with self.subTest(submitted=submitted):
                self.github.calls.clear()
                review = {"id": REVIEW_ID, "state": "COMMENTED", "commit": {"oid": heads[1]}, "submittedAt": submitted}
                item, row = self.collect_fixture([review])
                self.assertEqual(since, item["ai_review"]["since_review"])
                self.assertIn(f"| Changes Requested | 1M 1S open (1 repeat) {cell} | [AI Review]", row)
                self.assertEqual([], self.compares(), "a version written after the review is never compared")

    def test_a_review_recorded_before_ledgers_renders_from_the_ledger_its_records_compute(self) -> None:
        heads = review_fixture.HEADS

        def record(version: int, keys: list[tuple[str, str, int]]) -> ReviewRecord:
            mode = "initial" if version == 1 else "re-review"
            findings = [
                {
                    "candidate_key": key,
                    "severity": severity,
                    "category": "Correctness",
                    "path": "src/file.py",
                    "line": line,
                    "body": f"Problem {key}.",
                    "evidence": "The added line shows it.",
                    "source": "fixture",
                }
                for key, severity, line in keys
            ]
            result = {
                "protocol_version": 1,
                "repository": "example/one",
                "pull_number": 12,
                "head_sha": heads[version],
                "summary": "Fixture",
                "reviewer": "fixture",
                "status": "complete",
                "findings": findings,
                "prior_dispositions": [],
                "usage": None,
            }
            request = {
                "repository": "example/one",
                "pull_number": 12,
                "pull_url": "https://github.com/example/one/pull/12",
                "title": "Change 12",
                "base_ref": "main",
                "base_sha": REVIEWED_BASE,
                "head_sha": heads[version],
                "mode": mode,
                "adapter": {"name": "generic", "scope": "generic", "source_commit": None, "source_hashes": {}},
            }
            if mode == "re-review":
                request["scope"] = {
                    "requested": "incremental",
                    "used": "incremental",
                    "reason": "requested",
                    "since_version": version - 1,
                    "files_changed": 1,
                    "files_total": 1,
                    "lines_changed": 1,
                    "lines_total": 3,
                }
            built = build_record(
                request,
                validate_adapter_result(
                    result, expected_repository="example/one", expected_number=12, expected_head_sha=heads[version]
                ),
                version=version,
                policy={"request_changes_for": ["MUST_FIX"], "should_fix_threshold": 3},
                reviewed_at=f"2026-03-0{version}T12:00:00+00:00",
            )
            del built["ledger"]
            return built

        commit_record(
            self.archive,
            "example/one",
            12,
            record(1, [("lock", "MUST_FIX", 10), ("null", "SHOULD_FIX", 20)]),
            expected_latest_version=None,
        )
        # Before ledgers, a re-review disposed bare IDs and counted only the findings it raised itself.
        legacy = record(2, [("retry", "SUGGESTION", 30)])
        legacy["prior_dispositions"] = [
            {"finding_id": "F001", "disposition": "still_present", "rationale": "Still there."},
            {"finding_id": "F002", "disposition": "addressed", "rationale": "Fixed."},
        ]
        commit_record(self.archive, "example/one", 12, legacy, expected_latest_version=1)
        for sha, since, cell in (
            (None, None, "1M 1S open · 1 addressed"),
            (heads[1], {"version": 1, "new": 1, "addressed": 1}, "1M 1S open · 1 new, 1 addressed since your review"),
        ):
            with self.subTest(sha=sha):
                reviews = [{"id": REVIEW_ID, "state": "COMMENTED", "commit": {"oid": sha}}] if sha else []
                item, row = self.collect_fixture(reviews)
                self.assertEqual({"MUST_FIX": 0, "SHOULD_FIX": 0, "SUGGESTION": 1}, item["ai_review"]["counts"])
                self.assertEqual(
                    {
                        "open": {"MUST_FIX": 1, "SHOULD_FIX": 0, "SUGGESTION": 1},
                        "repeats": 0,
                        "unverified": {"MUST_FIX": 0, "SHOULD_FIX": 0, "SUGGESTION": 0},
                        "addressed": 1,
                        "since": 1,
                        "version": 2,
                    },
                    item["ai_review"]["ledger"],
                )
                self.assertEqual((since, 0), (item["ai_review"]["since_review"], item["ai_review"]["flagged"]))
                # The verdict is the record's own, which counted only the suggestion it raised.
                self.assertIn(f"| Approved | {cell} | [AI Review]", row)

    def test_a_legacy_review_shows_its_counts_alone(self) -> None:
        directory = self.archive / "example" / "one" / "pulls" / "12"
        directory.mkdir(parents=True)
        index = {
            "schema_version": 1,
            "kind": "legacy-review-index",
            "repository": "example/one",
            "pull_number": 12,
            "reviewed_at": "2026-01-01T00:00:00+00:00",
            "reviewed_head_sha": review_fixture.HEADS[3],
            "verdict": "CHANGES_REQUESTED",
            "source_sha256": "0" * 64,
            "source_path": "C:/legacy/review-12.md",
            "source_file_sha256": "0" * 64,
        }
        (directory / "legacy-review.json").write_text(json.dumps(index), encoding="utf-8")
        (directory / "legacy-review.md").write_text(
            "<summary><strong>SHOULD FIX (1)</strong></summary>\n<summary><strong>SUGGESTIONS (2)</strong></summary>\n",
            encoding="utf-8",
        )
        item, row = self.collect_fixture(
            [{"id": REVIEW_ID, "state": "COMMENTED", "commit": {"oid": review_fixture.HEADS[1]}}]
        )
        self.assertEqual(
            {
                "open": {"MUST_FIX": 0, "SHOULD_FIX": 1, "SUGGESTION": 2},
                "addressed": None,
                "since": None,
                "version": None,
            },
            item["ai_review"]["ledger"],
        )
        self.assertNotIn("since_review", item["ai_review"])
        self.assertIn("| Changes Requested | 1H 2S open | [AI Review]", row)

    def test_malformed_legacy_verdicts_collect_and_render_as_missing_without_a_review_result(self) -> None:
        directory = self.archive / "example" / "one" / "pulls" / "12"
        directory.mkdir(parents=True)
        index = {
            "schema_version": 1,
            "kind": "legacy-review-index",
            "repository": "example/one",
            "pull_number": 12,
            "reviewed_at": "2026-01-01T00:00:00+00:00",
            "reviewed_head_sha": review_fixture.HEADS[3],
            "source_sha256": "0" * 64,
            "source_path": "legacy.md",
            "source_file_sha256": "0" * 64,
        }
        report = directory / "legacy-review.md"
        report.write_text("<summary><strong>MUST FIX (1)</strong></summary>\n", encoding="utf-8")
        verdicts: tuple[object, ...] = (None, True, 7, 0.5, [], {})
        path = directory / "legacy-review.json"
        for overrides in ({}, *({"verdict": value} for value in verdicts)):
            with self.subTest(overrides=overrides):
                path.write_text(json.dumps({**index, **overrides}), encoding="utf-8")
                before = path.read_bytes()
                item, row = self.collect_fixture([])
                self.assertIsNone(item["reviewed_head_sha"])
                self.assertFalse(item["reviewed_incomplete"])
                self.assertIsNone(item["ai_review"], "no verdict, counts, ledger or report is manufactured")
                self.assertIn("| - | - | - |", row)
                self.assertNotIn("[AI Review]", row)
                code, out, err = self.run_main("update", "--input", str(self.input), "--candidates")
                self.assertEqual((0, ""), (code, err))
                self.assertIn("CANDIDATE missing example/one#12", out.splitlines())
                self.assertEqual(before, path.read_bytes())
                self.assertEqual("<summary><strong>MUST FIX (1)</strong></summary>\n", report.read_text("utf-8"))
        for verdict, label in (
            ("APPROVED", "Approved"),
            ("CHANGES REQUESTED", "Changes Requested"),
            ("CHANGES_REQUESTED", "Changes Requested"),
        ):
            with self.subTest(verdict=verdict):
                path.write_text(json.dumps({**index, "verdict": verdict}), encoding="utf-8")
                item, row = self.collect_fixture([])
                self.assertEqual(review_fixture.HEADS[3], item["reviewed_head_sha"])
                self.assertEqual(verdict.replace(" ", "_"), item["ai_review"]["verdict"])
                self.assertIn(f"| {label} | 1M open | [AI Review]", row)
                rows = update_dashboard_rows(
                    self.input, self.dashboard, "reviewer", detector=ChangeDetector(self.services.github)
                )
                self.assertEqual(["current"], [row.ai_review for row in rows])

    def test_the_findings_cell_counts_flagged_open_findings(self) -> None:
        records = review_fixture.commit_fixture(self.archive)
        add_flag(
            self.flags_path,
            category="noise",
            body="Handled by the caller.",
            repository="example/one",
            pull_number=12,
            review_version=3,
            finding_id="F001",
            review_sha256=review_hashes(records)[3],
        )
        item, row = self.collect_fixture([])
        self.assertEqual(1, item["ai_review"]["flagged"])
        self.assertIn("| 1M 1S open (1 repeat, 1 flagged) · 1 addressed |", row)
        self.flags_path.write_text("{}", encoding="utf-8")
        code, out, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual(
            (
                1,
                "FAILED flag-store must be an object with fields flags, next_id, schema_version, found an object "
                "without them\n",
                "",
            ),
            (code, out, err),
        )

    def test_the_findings_cell_counts_a_flag_only_against_the_review_its_hash_names(self) -> None:
        # A flag naming v3 F001 by another record's hash, as one left from an archive that started again does, and one
        # naming no review by hash, as one written before flags did, count for nothing, as the verdict reads them.
        records = review_fixture.commit_fixture(self.archive)
        for named, flagged in ((review_hashes(records)[2], 0), (None, 0), (review_hashes(records)[3], 1)):
            with self.subTest(named=named):
                self.flags_path.unlink(missing_ok=True)
                add_flag(
                    self.flags_path,
                    category="noise",
                    body="Handled by the caller.",
                    repository="example/one",
                    pull_number=12,
                    review_version=3,
                    finding_id="F001",
                    review_sha256=named,
                )
                item, _ = self.collect_fixture([])
                self.assertEqual(flagged, item["ai_review"]["flagged"])

    def test_the_findings_cell_counts_unverified_findings_beside_open_ones(self) -> None:
        # A fourth review keeps the must-fix open and cannot verify the suggestion version 3 raised: the verdict counts
        # both, so the cell shows both, a flag on the unverified one counts, and so does it as new since a
        # review of version 1.
        fourth = {
            "mode": "re-review",
            "used": "incremental",
            "findings": [],
            "dispositions": [
                {"finding_id": "v1:F001", "disposition": "still_present", "rationale": "Still returns early."},
                {"finding_id": "v3:F002", "disposition": "unable_to_verify", "rationale": "The file is not reachable."},
            ],
        }
        records = review_fixture.commit_fixture(self.archive, extra=[fourth])
        self.assertEqual("unverified", records[3]["ledger"][-1]["state"])
        add_flag(
            self.flags_path,
            category="noise",
            body="The constant is named elsewhere.",
            repository="example/one",
            pull_number=12,
            review_version=3,
            finding_id="F002",
            review_sha256=review_hashes(records)[3],
        )
        reviews = [{"id": REVIEW_ID, "state": "COMMENTED", "commit": {"oid": review_fixture.HEADS[1]}}]
        item, row = self.collect_fixture(reviews, version=4)
        self.assertEqual("CHANGES_REQUESTED", item["ai_review"]["verdict"])
        self.assertEqual(1, item["ai_review"]["flagged"])
        self.assertEqual({"version": 1, "new": 1, "addressed": 1}, item["ai_review"]["since_review"])
        self.assertIn(
            "| Changes Requested | 1M open, 1S unverified (1 flagged) · 1 new, 1 addressed since your review |", row
        )

    def test_exclude_drops_one_row_and_no_candidates_without_the_flag(self) -> None:
        self.collect()
        code, out, err = self.run_main("update", "--input", str(self.input), "--exclude", "Example/One#1")
        self.assertEqual(0, code, err)
        self.assertEqual([f"UPDATED {self.dashboard} rows=3", "GITHUB_CALLS 3"], out.splitlines())
        self.assertNotIn("example/one/pull/1)", self.dashboard.read_text(encoding="utf-8"))

    def test_an_exclusion_naming_no_tracked_pull_request_is_refused_before_github_is_asked(self) -> None:
        self.collect()
        before = self.dashboard.read_bytes()
        reason = (
            "names no collected pull request the configured user authored, is asked to review, or has reviewed; "
            "check the number, or leave it out if the pull request has closed"
        )
        # A mistyped number, a pull request in another repository, and one the user does not relate to.
        unrelated = pull_node(7, reviewRequests={"pageInfo": {"hasNextPage": False}, "nodes": []})
        self.github.pages["example/two"] = [page([unrelated])]
        code, _, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual(0, code, err)
        for key in ("example/one#4", "other/one#1", "Example/Two#7"):
            with self.subTest(key=key):
                calls = len(self.github.calls)
                code, out, err = self.run_main(
                    "update", "--input", str(self.input), "--exclude", "example/one#1", "--exclude", key
                )
                expected = f"FAILED Excluded pull request {key.lower()} {reason}"
                self.assertEqual((1, "", [expected]), (code, err, out.splitlines()))
                self.assertEqual(calls, len(self.github.calls), "GitHub is asked nothing")
                self.assertEqual(before, self.dashboard.read_bytes())
        code, out, err = self.run_main("update", "--input", str(self.input), "--exclude", "example/one#1")
        self.assertEqual(0, code, err)
        self.assertNotIn("example/one/pull/1)", self.dashboard.read_text(encoding="utf-8"))

    def test_without_a_configured_login_a_refusal_asks_github_at_most_for_the_login(self) -> None:
        self.collect()
        self.configure(login=None)
        before = self.dashboard.read_bytes()
        # A dashboard a replacement refuses is refused before GitHub is asked anything.
        other = self.root / "other name.md"
        os.link(self.dashboard, other)
        calls = len(self.github.calls)
        code, out, err = self.run_main("update", "--input", str(self.input), "--exclude", "example/one#4")
        self.assertEqual((1, ""), (code, err))
        self.assertTrue(out.startswith(f"FAILED {self.dashboard} has another hard link"), out)
        self.assertEqual([], self.github.calls[calls:])
        other.unlink()
        # An exclusion naming no tracked pull request needs the user, so only the login lookup runs before it.
        calls = len(self.github.calls)
        code, out, err = self.run_main("update", "--input", str(self.input), "--exclude", "example/one#4")
        self.assertEqual((1, ""), (code, err))
        self.assertTrue(
            out.startswith("FAILED Excluded pull request example/one#4 names no collected pull request"), out
        )
        self.assertEqual([["gh", "api", "user"]], self.github.calls[calls:])
        self.assertEqual(before, self.dashboard.read_bytes())
        self.assertFalse(self.record.exists())

    def test_a_read_only_dashboard_or_record_is_refused_before_github_is_asked(self) -> None:
        self.collect()
        self.assertEqual(0, self.run_main("update", "--input", str(self.input))[0])
        self.assertTrue(self.record.is_file())
        self.configure(login=None)
        for name, target in (("dashboard", self.dashboard), ("record", self.record)):
            with self.subTest(file=name):
                before = target.read_bytes()
                target.chmod(stat.S_IREAD)
                try:
                    calls = len(self.github.calls)
                    code, out, err = self.run_main("update", "--input", str(self.input))
                    self.assertEqual((1, ""), (code, err))
                    self.assertEqual(
                        [f"FAILED {target} is read-only; make it writable for the update to replace it"],
                        out.splitlines(),
                    )
                    self.assertEqual([], self.github.calls[calls:])
                    self.assertEqual(before, target.read_bytes())
                    self.assertEqual([], [path.name for path in target.parent.iterdir() if path.suffix == ".tmp"])
                finally:
                    target.chmod(stat.S_IREAD | stat.S_IWRITE)

    def test_a_read_only_configuration_is_refused_as_the_configuration_change_s_file(self) -> None:
        self.configure(overrides={"example/one#2": "waiting"})
        self.track("example/one#3")
        commands = {
            "override": ("override", "--set", "example/one#3=on hold"),
            "override --clear": ("override", "--clear", "example/one#2"),
            "repository": ("repository", "--add", "other/three"),
        }
        before = self.config_path.read_bytes()
        self.config_path.chmod(stat.S_IREAD)
        try:
            for name, arguments in commands.items():
                with self.subTest(command=name):
                    code, out, err = self.run_main(*arguments)
                    self.assertEqual((1, ""), (code, err))
                    self.assertEqual(
                        [
                            f"FAILED {self.config_path} is read-only; make it writable for the configuration change "
                            "to replace it"
                        ],
                        out.splitlines(),
                    )
                    self.assertEqual(before, self.config_path.read_bytes())
        finally:
            self.config_path.chmod(stat.S_IREAD | stat.S_IWRITE)

    def test_the_default_configuration_keeps_the_plain_tracker_record_name(self) -> None:
        # Independent literals: review_config names the default file config.json, and its record is tracker.json.
        with mock.patch.dict(os.environ, {"CODE_REVIEW_CONFIG": ""}):
            default = review_config.default_config_path()
        self.assertEqual("config.json", default.name)
        self.assertEqual("tracker.json", tp.tracker_record_path(default).name)
        self.assertEqual("other.tracker.json", tp.tracker_record_path(default.with_name("other.json")).name)

    def test_configurations_that_share_a_stem_keep_records_of_their_own(self) -> None:
        # Independent literals: a configuration named <name>.json keeps <name>.tracker.json, and any other name the
        # whole file name before -tracker.json, so none of these four shares a record.
        expected = {
            "config.json": "tracker.json",
            "work.json": "work.tracker.json",
            "work.cfg": "work.cfg-tracker.json",
            "work": "work-tracker.json",
            "work.tracker.json": "work.tracker.tracker.json",
        }
        folder = self.root / "configurations"
        folder.mkdir()
        for name in expected:
            (folder / name).write_text("{}", encoding="utf-8")
        for name, record in expected.items():
            with self.subTest(name=name):
                self.assertEqual(folder / record, tp.tracker_record_path(folder / name))

    def test_a_name_in_another_case_has_the_record_of_the_file_it_opens(self) -> None:
        # Where the folder folds case, config.JSON opens config.json and work.JSON opens work.json, so each has that
        # file's record; where it keeps case apart, each is a file of its own with a record of its own.
        work = self.root / "work.json"
        work.write_text("{}", encoding="utf-8")
        if path_keys.folds_case(self.root):
            self.assertEqual(self.root / "tracker.json", tp.tracker_record_path(self.root / "config.JSON"))
            self.assertEqual(self.root / "work.tracker.json", tp.tracker_record_path(self.root / "work.JSON"))
        else:
            for name in ("config.JSON", "work.JSON"):
                (self.root / name).write_text("{}", encoding="utf-8")
            self.assertEqual(self.root / "config.JSON-tracker.json", tp.tracker_record_path(self.root / "config.JSON"))
            self.assertEqual(self.root / "work.JSON-tracker.json", tp.tracker_record_path(self.root / "work.JSON"))
        self.assertEqual(self.root / "tracker.json", tp.tracker_record_path(self.config_path))
        self.assertEqual(self.root / "work.tracker.json", tp.tracker_record_path(work))

    def test_update_names_each_review_that_went_stale_since_the_last_update(self) -> None:
        # The last update showed example/one#1 with no review, example/one#2 reviewed at its head, and example/one#3
        # already stale.
        reviewed = pull_node(2)
        stale = pull_node(3, headRefOid=HEAD)
        for number, head in ((2, HEAD), (3, OLD_HEAD)):
            commit_record(
                self.archive, "example/one", number, archived_record(head, number), expected_latest_version=None
            )
        self.github.pages = {"example/one": [page([pull_node(1), reviewed, stale])], "example/two": [page([])]}
        code, _, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual(0, code, err)
        code, out, err = self.run_main("update", "--input", str(self.input), "--candidates")
        self.assertEqual(0, code, err)
        self.assertEqual(["CANDIDATE missing example/one#1", "CANDIDATE stale example/one#3"], out.splitlines()[2:])
        # An update with nothing moved names nothing.
        code, out, err = self.run_main("update", "--input", str(self.input))
        self.assertEqual(0, code, err)
        self.assertNotIn("STALE_SINCE_LAST_UPDATE", out)
        # During the run example/one#1 was reviewed at its head, which then moved, as did example/one#2's head;
        # example/one#3 stays stale as it was.
        commit_record(self.archive, "example/one", 1, archived_record(OLD_HEAD, 1), expected_latest_version=None)
        moved = "e" * 40
        self.github.pages["example/one"] = [
            page([pull_node(1, headRefOid=moved), {**reviewed, "headRefOid": moved}, stale])
        ]
        code, _, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual(0, code, err)
        code, out, err = self.run_main("update", "--input", str(self.input))
        self.assertEqual(0, code, err)
        self.assertEqual(
            [
                f"UPDATED {self.dashboard} rows=3",
                # Each reviewed head and each current head with main, which is still at the base each record names,
                # each commit once: OLD_HEAD, HEAD, and the moved head.
                "GITHUB_CALLS 3",
                "STALE_SINCE_LAST_UPDATE example/one#1",
                "STALE_SINCE_LAST_UPDATE example/one#2",
            ],
            out.splitlines(),
        )

    def test_a_pull_request_the_user_neither_authored_nor_was_asked_to_review_is_tracked_only_once_reviewed(
        self,
    ) -> None:
        unrequested = {"pageInfo": {"hasNextPage": False}, "nodes": []}
        # GitHub lists the user among the participants of a pull request they only pushed a commit to.
        participant = {"pageInfo": {"hasNextPage": False}, "nodes": [{"login": "ada"}, {"login": "reviewer"}]}
        committed = pull_node(1, reviewRequests=unrequested, participants=participant)
        # A review comment alone, one that starts a thread, leaves a COMMENTED review with no body.
        alone = {"body": "", "comments": review_comments(False)}
        commented = pull_node(
            2,
            reviewRequests=unrequested,
            participants=participant,
            reviews={"nodes": [{"id": REVIEW_ID, "state": "COMMENTED", "commit": {"oid": USER_REVIEWED}, **alone}]},
        )
        # A reply to a review thread alone leaves one too, which is not reviewing the pull request.
        replied = pull_node(
            3, reviewRequests=unrequested, participants=participant, reviews={"nodes": [thread_reply()]}
        )
        self.github.pages = {"example/one": [page([committed, commented, replied])], "example/two": [page([])]}
        code, _, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual((0, ""), (code, err))
        code, out, err = self.run_main("update", "--input", str(self.input), "--candidates")
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(
            [f"UPDATED {self.dashboard} rows=1", "GITHUB_CALLS 2", "CANDIDATE missing example/one#2"], out.splitlines()
        )
        self.assertEqual(["example/one#2"], json.loads(self.record.read_text(encoding="utf-8"))["pulls"])

    def rebased(self, served: dict[str, object]) -> str:
        """The update lines for example/one#2, reviewed at OLD_HEAD on REVIEWED_BASE: one update while its head is the
        reviewed one, then one after a force push to the lower branch beneath it rebased it to HEAD, `served` giving
        the comparisons and trees GitHub answers then."""
        record = archived_record(OLD_HEAD, base=REVIEWED_BASE)
        commit_record(self.archive, "example/one", 2, record, expected_latest_version=None)
        listed = pull_node(2, headRefOid=OLD_HEAD, baseRef={"target": {"oid": REVIEWED_BASE}})
        self.github.pages = {"example/one": [page([listed])], "example/two": [page([])]}
        out = ""
        for head in (OLD_HEAD, HEAD):
            if head == HEAD:
                self.assertEqual(2, len(out.splitlines()), "the review is current at its own head and base")
                self.github.pages["example/one"] = [page([pull_node(2, headRefOid=HEAD)])]
                self.github.served = served
            code, _, err = self.run_main("collect", "--output", str(self.input))
            self.assertEqual((0, ""), (code, err))
            code, out, err = self.run_main("update", "--input", str(self.input), "--candidates")
            self.assertEqual((0, ""), (code, err))
        return out

    @staticmethod
    def evidence(after: str = "blob1", mode: str = "100644", reviewed_base: bool = True) -> dict[str, object]:
        """GitHub's answers once example/one#2 was rebased: its own change, `a.py`, as the reviewed head left it on its
        reviewed base and as `after` leaves it on main, the reviewed head on main counting the commits the force push
        dropped as its own, and each head's tree."""

        def compared(*files: tuple[str, str]) -> dict[str, object]:
            return {
                "status": "ahead",
                "files": [{"filename": name, "status": "modified", "sha": blob} for name, blob in files],
            }

        def tree(file_mode: str) -> dict[str, object]:
            return {"truncated": False, "tree": [{"path": "a.py", "mode": file_mode, "type": "blob"}]}

        served: dict[str, object] = {
            f"repos/example/one/compare/main...{OLD_HEAD}": compared(("a.py", "blob1"), ("lower.py", "dropped")),
            f"repos/example/one/compare/main...{HEAD}": compared(("a.py", after)),
            f"repos/example/one/git/trees/{OLD_HEAD}?recursive=1": tree("100644"),
            f"repos/example/one/git/trees/{HEAD}?recursive=1": tree(mode),
        }
        if reviewed_base:
            served[f"repos/example/one/compare/{REVIEWED_BASE}...{OLD_HEAD}"] = compared(("a.py", "blob1"))
        return served

    def test_a_rebase_that_left_the_diff_as_it_was_keeps_the_review_current(self) -> None:
        out = self.rebased(self.evidence())
        self.assertEqual([f"UPDATED {self.dashboard} rows=1", "GITHUB_CALLS 4"], out.splitlines())
        self.assertNotIn("(stale)", self.dashboard.read_text(encoding="utf-8"))

    def assert_went_stale(self, out: str) -> None:
        self.assertEqual(
            ["STALE_SINCE_LAST_UPDATE example/one#2", "CANDIDATE stale example/one#2"], out.splitlines()[2:]
        )

    def test_a_retarget_with_no_new_head_is_stale_only_when_its_merge_base_moved(self) -> None:
        # The lower pull request was squash-merged, and GitHub retargeted this one to main with its reviewed head: its
        # merge base with main no longer holds the lower branch's commits, so its diff there holds them too. A merge
        # into main of the lower branch itself would leave the merge base, and the diff, as they were.
        record = archived_record(OLD_HEAD, base=REVIEWED_BASE)
        commit_record(self.archive, "example/one", 2, record, expected_latest_version=None)
        self.github.pages = {"example/one": [page([pull_node(2, headRefOid=OLD_HEAD)])], "example/two": [page([])]}
        for merge_base, expected in (("1" * 40, ["CANDIDATE stale example/one#2"]), ("2" * 40, [])):
            with self.subTest(merge_base=merge_base):
                self.github.served = {
                    f"repos/example/one/compare/{REVIEWED_BASE}...{OLD_HEAD}?per_page=1": {
                        "merge_base_commit": {"sha": "2" * 40}
                    },
                    f"repos/example/one/compare/main...{OLD_HEAD}?per_page=1": {
                        "merge_base_commit": {"sha": merge_base}
                    },
                }
                code, _, err = self.run_main("collect", "--output", str(self.input))
                self.assertEqual((0, ""), (code, err))
                code, out, err = self.run_main("update", "--input", str(self.input), "--candidates")
                self.assertEqual((0, ""), (code, err))
                self.assertEqual([f"UPDATED {self.dashboard} rows=1", "GITHUB_CALLS 2", *expected], out.splitlines())

    def test_a_review_written_again_at_the_same_head_on_a_new_base_that_went_stale_is_named(self) -> None:
        # An update shows example/one#2 stale after a retarget moved its merge base, and records its review as stale at
        # OLD_HEAD. review-prs --re-review then reviews OLD_HEAD again on the new base as version 2, and a push makes
        # that review stale before the next update, which names it.
        commit_record(
            self.archive, "example/one", 2, archived_record(OLD_HEAD, base=REVIEWED_BASE), expected_latest_version=None
        )
        self.github.pages = {"example/one": [page([pull_node(2, headRefOid=OLD_HEAD)])], "example/two": [page([])]}
        self.github.served = {
            f"repos/example/one/compare/{REVIEWED_BASE}...{OLD_HEAD}?per_page=1": {
                "merge_base_commit": {"sha": "2" * 40}
            },
            f"repos/example/one/compare/main...{OLD_HEAD}?per_page=1": {"merge_base_commit": {"sha": "1" * 40}},
        }
        code, _, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual((0, ""), (code, err))
        code, out, err = self.run_main("update", "--input", str(self.input), "--candidates")
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(["CANDIDATE stale example/one#2"], out.splitlines()[2:])
        commit_record(self.archive, "example/one", 2, archived_record(OLD_HEAD, version=2), expected_latest_version=1)
        self.github.pages["example/one"] = [page([pull_node(2, headRefOid=HEAD)])]
        self.github.served = self.evidence(after="blob2", reviewed_base=False)
        code, _, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual((0, ""), (code, err))
        code, out, err = self.run_main("update", "--input", str(self.input), "--candidates")
        self.assertEqual((0, ""), (code, err))
        self.assert_went_stale(out)
        self.assertEqual(
            {"state": "stale", "reviewed_head_sha": OLD_HEAD, "reviewed_version": 2},
            json.loads(self.record.read_text(encoding="utf-8"))["reviews"]["example/one#2"],
        )

    def test_a_rebase_that_changed_a_file_makes_the_review_stale(self) -> None:
        self.assert_went_stale(self.rebased(self.evidence(after="blob2")))

    def test_a_rebase_that_changed_only_a_mode_makes_the_review_stale(self) -> None:
        self.assert_went_stale(self.rebased(self.evidence(mode="100755")))

    def test_a_rebase_whose_reviewed_base_cannot_be_compared_makes_the_review_stale(self) -> None:
        self.assert_went_stale(self.rebased(self.evidence(reviewed_base=False)))

    def user_rebased(self, state: str, served: dict[str, object]) -> str:
        """The dashboard after two updates of example/one#2, which the user reviewed with `state` at USER_REVIEWED while
        the base branch's tip was BASE_TIP: one while its head is the reviewed commit, then one after a force push to
        the lower branch beneath it moved that tip to MOVED_TIP and rebased the pull request to HEAD, `served` giving
        the comparisons and trees GitHub answers then."""
        review = {"nodes": [{"id": REVIEW_ID, "state": state, "commit": {"oid": USER_REVIEWED}}]}
        self.record.unlink(missing_ok=True)
        self.github.pages["example/two"] = [page([])]
        for head, tip in ((USER_REVIEWED, BASE_TIP), (HEAD, MOVED_TIP)):
            node = pull_node(2, headRefOid=head, baseRef={"target": {"oid": tip}}, reviews=review)
            self.github.pages["example/one"] = [page([node])]
            self.github.served = served if head == HEAD else {}
            code, _, err = self.run_main("collect", "--output", str(self.input))
            self.assertEqual((0, ""), (code, err))
            code, _, err = self.run_main("update", "--input", str(self.input))
            self.assertEqual((0, ""), (code, err))
        return self.dashboard.read_text(encoding="utf-8")

    @staticmethod
    def user_evidence(after: str = "blob1", mode: str = "100644", recorded_base: bool = True) -> dict[str, object]:
        """GitHub's answers once example/one#2 was rebased: its own change, `a.py`, as the user's review commit left it
        on the base tip recorded for it and as `after` leaves it on main, the review commit on main counting the
        commits the force push dropped as its own, and each commit's tree."""

        def compared(*files: tuple[str, str]) -> dict[str, object]:
            return {
                "status": "ahead",
                "files": [{"filename": name, "status": "modified", "sha": blob} for name, blob in files],
            }

        def tree(file_mode: str) -> dict[str, object]:
            return {"truncated": False, "tree": [{"path": "a.py", "mode": file_mode, "type": "blob"}]}

        served: dict[str, object] = {
            f"repos/example/one/compare/main...{USER_REVIEWED}": compared(("a.py", "blob1"), ("lower.py", "dropped")),
            f"repos/example/one/compare/main...{HEAD}": compared(("a.py", after)),
            f"repos/example/one/git/trees/{USER_REVIEWED}?recursive=1": tree("100644"),
            f"repos/example/one/git/trees/{HEAD}?recursive=1": tree(mode),
        }
        if recorded_base:
            served[f"repos/example/one/compare/{BASE_TIP}...{USER_REVIEWED}"] = compared(("a.py", "blob1"))
        return served

    def test_a_rebase_that_left_the_diff_as_it_was_keeps_the_user_s_review_where_it_was(self) -> None:
        self.assertIn("### Awaiting Response (1)", self.user_rebased("CHANGES_REQUESTED", self.user_evidence()))
        self.assertIn("_No matching open pull requests_", self.user_rebased("APPROVED", self.user_evidence()))

    def test_a_rebase_that_changed_a_file_or_mode_puts_the_user_s_review_back_to_review(self) -> None:
        for state in ("CHANGES_REQUESTED", "COMMENTED", "APPROVED"):
            for evidence in (self.user_evidence(after="blob2"), self.user_evidence(mode="100755")):
                with self.subTest(state=state, evidence=evidence):
                    self.assertIn("### To Review (1)", self.user_rebased(state, evidence))

    def test_a_rebase_whose_recorded_base_cannot_be_compared_reads_from_the_base_branch(self) -> None:
        # The base branch counts the commits the force push dropped as the review commit's own, so it reads changed.
        for state in ("CHANGES_REQUESTED", "APPROVED"):
            with self.subTest(state=state):
                content = self.user_rebased(state, self.user_evidence(recorded_base=False))
                self.assertIn("### To Review (1)", content)

    @LINKABLE
    def test_update_writes_the_file_a_linked_dashboard_leads_to_and_keeps_its_mode(self) -> None:
        self.collect()
        notes = self.root / "synced notes"
        notes.mkdir()
        target = notes / "PullRequests.md"
        target.write_bytes(self.dashboard.read_bytes())
        target.chmod(0o644)
        self.dashboard.unlink()
        self.dashboard.symlink_to(target)
        code, out, err = self.run_main("update", "--input", str(self.input))
        self.assertEqual(0, code, err)
        self.assertEqual(f"UPDATED {self.dashboard} rows=4", out.splitlines()[0])
        self.assertIn("### My PRs (1)", target.read_text(encoding="utf-8"))
        self.assertTrue(self.dashboard.is_symlink(), "the link stays a link")
        if sys.platform != "win32":  # Windows keeps no permission bits but read-only
            self.assertEqual(0o644, target.stat().st_mode & 0o777)
        self.assertEqual([target.name], [path.name for path in notes.iterdir()], "no copy is left beside it")

    def test_update_refuses_a_hard_linked_dashboard_before_github_is_asked(self) -> None:
        self.collect()
        other = self.root / "other name.md"
        os.link(self.dashboard, other)
        before = self.dashboard.read_bytes()
        calls = len(self.github.calls)
        code, out, err = self.run_main("update", "--input", str(self.input))
        reason = "has another hard link, which a replacement would leave with the old content; give it one name"
        self.assertEqual((1, "", [f"FAILED {self.dashboard} {reason}"]), (code, err, out.splitlines()))
        self.assertEqual(calls, len(self.github.calls))
        self.assertEqual((before, before), (self.dashboard.read_bytes(), other.read_bytes()))
        self.assertFalse(self.record.exists())

    def test_a_multi_line_comparison_error_is_printed_on_one_line(self) -> None:
        self.collect()
        self.github.change_failure = GitHubError("HTTP 502\nFAILED shaped second line", kind="api")
        code, out, err = self.run_main("update", "--input", str(self.input))
        self.assertEqual((1, ""), (code, err))
        self.assert_one_fact_per_line(out)
        self.assertEqual("PULL_FAILED example/one#2 HTTP 502 FAILED shaped second line", out.splitlines()[0])

    def test_a_failed_comparison_fails_the_update_instead_of_marking_its_review_stale(self) -> None:
        self.collect()
        before = self.dashboard.read_text(encoding="utf-8")
        for kind in ("forbidden", "sso_partial", "api", "malformed", "network", "timeout"):
            with self.subTest(kind=kind):
                self.github.change_failure = GitHubError("GitHub could not compare the commits", kind=kind)
                code, out, err = self.run_main("update", "--input", str(self.input), "--candidates")
                self.assertEqual((1, ""), (code, err))
                if kind in ("network", "timeout"):  # every call would fail alike, so the update stops at once
                    expected = ["FAILED GitHub could not compare the commits"]
                else:
                    expected = [
                        "PULL_FAILED example/one#2 GitHub could not compare the commits",
                        "FAILED 1 of 4 pull requests could not be compared; the dashboard keeps its previous rows",
                    ]
                self.assertEqual(expected, out.splitlines())
                self.assertNotIn("CANDIDATE", out)
                self.assertEqual(before, self.dashboard.read_text(encoding="utf-8"))
        self.github.change_failure = GitHubError("HTTP 404: Not Found", kind="not_found")
        code, out, err = self.run_main("update", "--input", str(self.input), "--candidates")
        self.assertEqual(0, code, err)
        self.assertIn("CANDIDATE stale example/one#2", out.splitlines(), "a missing commit is still unknown")

    def test_a_comparison_answer_of_the_wrong_shape_fails_the_update_instead_of_marking_its_review_stale(self) -> None:
        # Well-formed JSON whose fields are of the wrong kind is a malformed response, as JSON that does not parse is.
        self.collect()
        before = self.dashboard.read_text(encoding="utf-8")
        for answer, field in (({"files": "wrong kind"}, "comparison.files"), ([], "comparison")):
            with self.subTest(answer=answer):
                self.github.change_answer = answer
                code, out, err = self.run_main("update", "--input", str(self.input), "--candidates")
                self.assertEqual((1, ""), (code, err))
                lines = out.splitlines()
                self.assertEqual(2, len(lines), out)
                self.assertRegex(lines[0], f"^PULL_FAILED example/one#2 {field} ")
                self.assertEqual(
                    "FAILED 1 of 4 pull requests could not be compared; the dashboard keeps its previous rows", lines[1]
                )
                self.assertEqual(before, self.dashboard.read_text(encoding="utf-8"))

    def test_failed_update_leaves_the_dashboard_untouched(self) -> None:
        self.collect()
        original = "No markers here.\n"
        self.dashboard.write_text(original, encoding="utf-8")
        code, out, err = self.run_main("update", "--input", str(self.input))
        self.assertEqual((1, ""), (code, err))
        self.assertEqual(1, len(out.splitlines()), out)
        self.assertTrue(out.startswith("FAILED Dashboard must contain exactly one marker pair"), out)
        self.assertEqual(original, self.dashboard.read_text(encoding="utf-8"))

    def test_output_survives_a_console_that_cannot_encode_it(self) -> None:
        # Windows pipes default to a legacy code page; UPDATED names the configured dashboard, whatever its path.
        self.dashboard = self.root / "dash board ← ✓.md"
        self.dashboard.write_text(f"# Mine\n{START}\nold rows\n{END}\n", encoding="utf-8")
        self.configure()
        self.input.parent.mkdir(parents=True)
        self.input.write_text("[]", encoding="utf-8")
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                str(SCRIPT_DIRECTORY / "dashboard_pipeline.py"),
                "--config",
                str(self.config_path),
                "update",
                "--input",
                str(self.input),
            ],
            capture_output=True,
            env={**os.environ, "PYTHONIOENCODING": "cp1252"},
            check=False,
        )
        self.assertEqual(0, result.returncode, result.stderr.decode("utf-8", "replace"))
        self.assertEqual(
            [f"UPDATED {self.dashboard} rows=0", "GITHUB_CALLS 0"], result.stdout.decode("utf-8").splitlines()
        )


class ConfigurationRewriteReadRefusedForAMomentTests(TrackerPipelineFixture):
    """`rewrite_config` reads the configuration that a concurrent override or repository change replaces through
    atomic_file. Holds on every platform, by injected errors."""

    REAL_WAITS: ClassVar[bool] = True

    def rewrite(self, absences: int | None, *, under_lock: bool = False) -> tuple[Any, list[float], int]:
        """rewrite_config, adding an author name, over a configuration whose read finds its name absent `absences`
        times, or every time for None, from the first read on or, `under_lock`, from the first one the lock is held
        for. Returns the path or what it raised, the waits, and the absences."""
        real_open = Path.open
        raised: list[OSError] = []
        waits: list[float] = []
        config, lock = self.config_path, self.config_path.parent / ".locks" / "config.lock"

        def open_(self: Path, *arguments: Any, **keywords: Any) -> Any:
            hidden = self == config and (lock.exists() or not under_lock)
            if hidden and (absences is None or len(raised) < absences):
                raised.append(FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(self)))
                raise raised[-1]
            return real_open(self, *arguments, **keywords)

        def edit(raw: dict[str, Any], _: dict[str, Any]) -> None:
            raw["dashboard"]["author_names"] = {"bob": "Bob"}

        with (
            mock.patch.object(Path, "open", open_),
            mock.patch.object(time, "sleep", waits.append),
            # Taking the lock starts the process probe, whose own wait for its command would be counted here.
            mock.patch.object(review_io, "process_status", return_value=ProcessStatus(True, None)),
        ):
            try:
                result: Any = tp.rewrite_config(edit, config)
            except review_io.PersistenceError as error:
                result = error
        return result, waits, len(raised)

    def test_a_configuration_whose_name_is_absent_for_a_while_is_rewritten_after_short_waits(self) -> None:
        before = load_config(self.config_path)
        self.assertEqual((self.config_path, [0.01, 0.02], 2), self.rewrite(2))
        self.assertEqual({"bob": "Bob"}, load_config(self.config_path)["dashboard"]["author_names"])
        self.assertEqual(before["repositories"], load_config(self.config_path)["repositories"])

    def test_a_configuration_whose_name_is_absent_once_the_lock_is_held_is_rewritten_after_short_waits(self) -> None:
        self.assertEqual((self.config_path, [0.01, 0.02], 2), self.rewrite(2, under_lock=True))
        self.assertEqual({"bob": "Bob"}, load_config(self.config_path)["dashboard"]["author_names"])

    def test_a_configuration_absent_throughout_is_unreadable_after_the_back_off_and_nothing_is_written(self) -> None:
        before = self.config_path.read_bytes()
        error, waits, absences = self.rewrite(None)
        self.assertIsInstance(error, review_io.FileUnreadable)
        self.assertEqual(([0.01, 0.02, 0.04, 0.08, 0.16], 6), (waits, absences))
        self.assertEqual(before, self.config_path.read_bytes())


# Another run's change of the configuration: it takes the lock, reads the file, says so, and writes once it is told to.
OTHER_RUN = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[2])
import review_io
path = Path(sys.argv[1])
with review_io.ResourceLock(path.parent / ".locks" / "config.lock", place="the code-review configuration"):
    value = json.loads(path.read_text(encoding="utf-8"))
    print("HELD", flush=True)
    sys.stdin.readline()
    value["dashboard"]["author_names"] = {"bob": "Bob"}
    path.write_text(json.dumps(value), encoding="utf-8")
"""


class ConfigurationChangedByAnotherRunTests(TrackerPipelineFixture):
    """Each command that changes part of the configuration reads and writes it under one lock, so of two runs at once
    neither writes back what the other changed, and a save that takes no lock, such as an editor's, is refused over."""

    COMMANDS: ClassVar[dict[str, tuple[str, ...]]] = {
        "override --set": ("override", "--set", "example/one#1=blocked"),
        "repository --add": ("repository", "--add", "example/three"),
        "repository --ignore": ("repository", "--ignore", "other/*"),
    }

    def test_each_change_waits_for_another_run_s_and_both_are_kept(self) -> None:
        for name, arguments in self.COMMANDS.items():
            with self.subTest(command=name):
                self.configure()
                self.track("example/one#1")
                scripts = Path(review_io.__file__).parent
                with subprocess.Popen(
                    [sys.executable, "-B", "-c", OTHER_RUN, str(self.config_path), str(scripts)],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                ) as other:
                    self.assertEqual("HELD\n", cast(io.TextIOWrapper, other.stdout).readline())
                    waits: list[float] = []

                    def finish(
                        seconds: float, other: subprocess.Popen[str] = other, waits: list[float] = waits
                    ) -> None:
                        waits.append(seconds)
                        if len(waits) == 1:
                            other.communicate("\n")

                    # Without the probe, whose own wait for its command would sleep too, the only sleep is the lock's.
                    with (
                        mock.patch.object(review_io, "process_status", return_value=ProcessStatus(True, None)),
                        mock.patch.object(time, "sleep", finish),
                    ):
                        code, out, err = self.run_main(*arguments)
                    waited = len(waits)
                    if not waited:
                        finish(0)
                self.assertEqual((1, 0, 0, ""), (waited, other.returncode, code, err), out)
                after = load_config(self.config_path)
                self.assertEqual({"bob": "Bob"}, after["dashboard"]["author_names"])
                changed = {
                    "override --set": after["dashboard"]["status_overrides"] == {"example/one#1": "blocked"},
                    "repository --add": "example/three" in after["repository_sets"]["tracked"],
                    "repository --ignore": after["dashboard"]["ignored_repositories"] == ["other/*"],
                }
                self.assertTrue(changed[name], after)

    def test_a_change_the_lock_never_reaches_is_refused_and_writes_nothing(self) -> None:
        before = self.config_path.read_bytes()
        lock = self.config_path.parent / ".locks" / "config.lock"

        def brief(path: Path) -> review_io.ResourceLock:
            waiter = review_config.config_lock(path)
            waiter.timeout_seconds = 0.01
            return waiter

        with review_config.config_lock(self.config_path), mock.patch.object(tp, "config_lock", brief):
            result = self.run_main("repository", "--add", "example/three")
        reason = "another change to the code-review configuration holds it"
        self.assertEqual((1, f"FAILED Timed out waiting for lock {lock}: {reason}\n", ""), result)
        self.assertEqual(before, self.config_path.read_bytes())

    def test_an_editor_s_save_before_the_write_is_kept_and_the_change_refused(self) -> None:
        # An editor takes no lock, so only a second read finds its save.
        edited = self.config_path.read_text(encoding="utf-8").replace("reviewer", "someone", 1).encode() + b"\n"
        real, held = review_config.selected_repository_set, self.config_path.parent / ".locks" / "config.lock"

        def saved_meanwhile(*arguments: Any, **keywords: Any) -> str:
            if held.exists():  # the change itself, not the trial of it before the lock
                self.config_path.write_bytes(edited)
            return real(*arguments, **keywords)

        with mock.patch.object(tp, "selected_repository_set", saved_meanwhile):
            result = self.run_main("repository", "--add", "example/three")
        self.assertEqual(
            (
                1,
                f"FAILED {self.config_path} changed while this change was being made, so nothing was written; run the "
                "command again\n",
                "",
            ),
            result,
        )
        self.assertEqual(edited, self.config_path.read_bytes())

    def test_an_editor_s_save_as_the_new_configuration_is_staged_is_kept_and_the_change_refused(self) -> None:
        edited = self.config_path.read_text(encoding="utf-8").replace("reviewer", "someone", 1).encode() + b"\n"
        fsync, saves = os.fsync, list[int]()

        def saved_meanwhile(descriptor: int) -> None:
            if any(self.config_path.parent.glob(f".{self.config_path.name}.*.tmp")):  # not the lock's own file
                saves.append(self.config_path.write_bytes(edited))
            fsync(descriptor)

        with mock.patch("atomic_file.os.fsync", saved_meanwhile):
            code, out, _ = self.run_main("repository", "--add", "example/three")
        self.assertEqual((1, True), (code, bool(saves)), out)
        self.assertIn(f"FAILED {self.config_path} changed while this change was being made", out)
        self.assertEqual(edited, self.config_path.read_bytes())

    @LINKABLE
    def test_a_link_to_the_configuration_takes_the_lock_of_the_file_it_leads_to(self) -> None:
        link = self.root / "elsewhere" / "linked.json"
        link.parent.mkdir()
        link.symlink_to(self.config_path)
        self.assertEqual(
            review_config.config_lock(self.config_path).directory, review_config.config_lock(link).directory
        )

    def test_a_change_refused_for_what_it_asks_leaves_the_folder_as_it_was(self) -> None:
        refused = {
            "an override the tracker does not hold": ("override", "--set", "example/one#1=blocked"),
            "an override that is not set": ("override", "--clear", "example/one#1"),
            "a repository already in the set": ("repository", "--add", "example/one"),
            "a repository not ignored": ("repository", "--unignore", "other/*"),
            "a tracked repository to ignore": ("repository", "--ignore", "example/one"),
        }
        (self.root / "asked").mkdir()
        self.config_path = self.config_path.replace(self.root / "asked" / "config.json")
        before = self.config_path.read_bytes()
        for name, arguments in refused.items():
            with self.subTest(name):
                code, out, _ = self.run_main(*arguments)
                self.assertEqual((1, "FAILED "), (code, out[:7]), out)
                self.assertEqual([self.config_path], list(self.config_path.parent.iterdir()))
                self.assertEqual(before, self.config_path.read_bytes())

    def test_a_configuration_no_change_can_be_made_to_leaves_its_folder_as_it_was(self) -> None:
        # Each is refused before the lock, whose folder would otherwise be left beside a file nothing was written to.
        for name, content in (("missing", None), ("not JSON", b"{"), ("not a configuration", b"{}")):
            with self.subTest(name):
                folder = self.root / name
                folder.mkdir()
                self.config_path = folder / "config.json"
                if content is not None:
                    self.config_path.write_bytes(content)
                before = {path: path.read_bytes() for path in folder.iterdir()}
                code, out, _ = self.run_main("repository", "--add", "example/three")
                self.assertEqual((1, "FAILED "), (code, out[:7]), out)
                self.assertEqual(before, {path: path.read_bytes() for path in folder.iterdir()})


class LinkedLocksFolderTests(TrackerPipelineFixture):
    def test_each_command_that_changes_a_file_beside_the_configuration_judges_where_a_linked_locks_folder_leads(
        self,
    ) -> None:
        tp.tracker_record_path(self.config_path).write_text(
            json.dumps({"schema_version": 1, "pulls": ["example/one#1"]}), encoding="utf-8"
        )
        for arguments in (
            ("override", "--set", "example/one#1=blocked"),
            ("repository", "--add", "example/three"),
            ("repository", "--ignore", "other/*"),
            ("item", "add", "--", "One"),
        ):

            def run(arguments: tuple[str, ...] = arguments) -> str:
                code, out, err = self.run_main(*arguments)
                self.assertEqual("", err)
                return out if code else ""

            with self.subTest(command=" ".join(arguments)):
                assert_locks_folder_judged(self, self.config_path.parent, run)

    def test_an_update_judges_where_a_linked_locks_folder_leads(self) -> None:
        self.serve_default_pages()
        self.assertEqual(0, self.run_main("collect", "--output", str(self.input))[0])

        def run() -> str:
            code, out, err = self.run_main("update", "--input", str(self.input))
            self.assertEqual("", err)
            return out if code else ""

        assert_locks_folder_judged(self, self.config_path.parent, run)


class ConfigurationInsideASkillsDirectoryTests(TrackerPipelineFixture):
    """A configuration named inside a skills directory, the running skills' own or one the deployer owns, which
    `override`, `repository`, `item`, and `update` would rewrite or write a file of theirs beside: each refuses it
    before reading or locking anything, as `review_config.py write` refuses one, leaving that skill as it was."""

    COMMANDS: ClassVar[dict[str, tuple[str, ...]]] = {
        "override --set": ("override", "--set", "example/one#1=blocked"),
        "repository --add": ("repository", "--add", "example/three"),
        "repository --ignore": ("repository", "--ignore", "other/*"),
        "item add": ("item", "add", "--", "One"),
        "update": ("update", "--input", "tracker input.json"),
    }

    @override
    def setUp(self) -> None:
        super().setUp()
        self.roots = tuple(self.root / name for name in ("source skills", "claude skills", "agents skills"))
        for patcher in (
            mock.patch.object(skill_roots, "SKILLS_ROOT", self.roots[0]),
            mock.patch.object(skill_roots, "deployed_skill_roots", return_value=self.roots[1:]),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_each_command_refuses_the_configuration_before_reading_or_writing_anything(self) -> None:
        for root in self.roots:
            folder = root / "review-prs"
            folder.mkdir(parents=True)
            configuration = folder / "config.json"
            configuration.write_bytes(self.config_path.read_bytes())
            (folder / "tracker.json").write_text(
                json.dumps({"schema_version": 1, "pulls": ["example/one#1"]}), encoding="utf-8"
            )
            (folder / "tracker input.json").write_text("{}", encoding="utf-8")
            before = {path: path.read_bytes() for path in folder.iterdir()}
            for name, arguments in self.COMMANDS.items():
                if arguments[0] == "update":
                    arguments = (*arguments[:-1], str(folder / arguments[-1]))
                with (
                    self.subTest(root=root.name, command=name),
                    mock.patch.object(tp, "load_config", side_effect=AssertionError("the configuration was loaded")),
                    mock.patch.object(tp, "read_json", side_effect=AssertionError("the configuration was read")),
                ):
                    out, err = io.StringIO(), io.StringIO()
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                        code = tp.main(["--config", str(configuration), *arguments], services=self.services)
                    self.assertEqual(
                        (
                            1,
                            f"FAILED {configuration} is inside the skills directory {root}; write the configuration "
                            "outside every skills directory\n",
                            "",
                        ),
                        (code, out.getvalue(), err.getvalue()),
                    )
                    self.assertEqual(before, {path: path.read_bytes() for path in folder.iterdir()})
                    self.assertEqual([], self.github.calls)

    def test_a_configuration_outside_every_skills_directory_is_still_changed(self) -> None:
        # The refusal reads the path alone: the fixture's configuration, outside the three, is written as before.
        code, out, err = self.run_main("repository", "--add", "example/three")
        self.assertEqual((0, ""), (code, err), out)
        self.assertIn("example/three", load_config(self.config_path)["repository_sets"]["tracked"])


class TrackerRecordReadRefusedForAMomentTests(unittest.TestCase):
    """The tracker record, which a concurrent update replaces through atomic_file, read while Windows refuses its read
    or hides its name for a moment. Holds on every platform, by injected errors."""

    RECORD: ClassVar[dict[str, Any]] = {"schema_version": 1, "pulls": ["example/one#1"]}

    def read(self, refusals: int | None, kinds: Sequence[type[OSError]]) -> tuple[Any, list[float], list[OSError]]:
        """read_tracker_record over a record whose reads fail `refusals` times, or every time for None, each try with
        the next of `kinds` in turn. Returns the record or what it raised, the waits, and each error."""
        real_open = Path.open
        raised: list[OSError] = []
        waits: list[float] = []
        codes = {PermissionError: errno.EACCES, FileNotFoundError: errno.ENOENT, IsADirectoryError: errno.EISDIR}
        with tempfile.TemporaryDirectory() as temporary:
            record = Path(temporary) / "tracker.json"
            record.write_text(json.dumps(self.RECORD), encoding="utf-8")

            def open_(self: Path, *arguments: Any, **keywords: Any) -> Any:
                if self == record and (refusals is None or len(raised) < refusals):
                    kind = kinds[len(raised) % len(kinds)]
                    raised.append(kind(codes[kind], os.strerror(codes[kind]), str(self)))
                    raise raised[-1]
                return real_open(self, *arguments, **keywords)

            with mock.patch.object(Path, "open", open_), mock.patch.object(time, "sleep", waits.append):
                try:
                    result: Any = tp.read_tracker_record(record)
                except review_io.PersistenceError as error:
                    result = error
        return result, waits, raised

    def test_a_record_whose_name_is_absent_for_a_while_is_read_after_short_waits(self) -> None:
        for kinds in ((FileNotFoundError,), (FileNotFoundError, PermissionError), (PermissionError,)):
            with self.subTest(kinds=[kind.__name__ for kind in kinds]):
                record, waits, raised = self.read(3, kinds)
                self.assertEqual(["example/one#1"], record["pulls"])
                self.assertEqual(([0.01, 0.02, 0.04], 3), (waits, len(raised)))

    def test_a_record_absent_throughout_is_unreadable_from_the_last_absence_after_the_back_off(self) -> None:
        error, waits, raised = self.read(None, (FileNotFoundError,))
        self.assertIsInstance(error, review_io.FileUnreadable)
        self.assertEqual([0.01, 0.02, 0.04, 0.08, 0.16], waits)
        self.assertEqual(6, len(raised))
        self.assertIs(raised[-1], error.__cause__, "the failure names the last try's error")

    def test_another_read_error_is_unreadable_at_once(self) -> None:
        error, waits, raised = self.read(None, (IsADirectoryError,))
        self.assertIsInstance(error, review_io.FileUnreadable)
        self.assertEqual(([], 1), (waits, len(raised)))

    def test_a_record_hidden_from_its_check_is_read_never_taken_for_none(self) -> None:
        # The check before the read meets the same window: read as no record, the override and review-arguments
        # commands would refuse every tracked pull request, and update would name no review stale.
        with tempfile.TemporaryDirectory() as temporary:
            record = Path(temporary) / "tracker.json"
            record.write_text(json.dumps(self.RECORD), encoding="utf-8")
            for tries in (1, 5):
                with self.subTest(tries=tries):
                    with hidden_for_a_moment(record, tries) as waits:
                        self.assertEqual(
                            self.RECORD["pulls"], cast(dict[str, Any], tp.read_tracker_record(record))["pulls"]
                        )
                    self.assertEqual(BACK_OFF[:tries], waits)

    def test_a_record_missing_throughout_is_none_once_the_back_off_is_spent(self) -> None:
        # The admitted form: before the first update writes it, there is no record.
        with tempfile.TemporaryDirectory() as temporary:
            record = Path(temporary) / "tracker.json"
            with hidden_for_a_moment(record, None) as waits:
                self.assertIsNone(tp.read_tracker_record(record))
            self.assertEqual(BACK_OFF, waits)


class BaselineTests(unittest.TestCase):
    """Where the user's last review falls among the review versions: by when each was written against when the review
    was submitted, then by head. Versions 1 and 2 are at one head, as a re-review on a new base writes them, and
    version 3 at the next."""

    SAME_HEAD = "1" * 40
    NEXT_HEAD = "3" * 40
    WRITTEN: ClassVar[dict[int, str]] = {
        1: "2026-03-01T12:00:00+00:00",
        2: "2026-03-02T12:00:00+00:00",
        3: "2026-03-03T12:00:00+00:00",
    }

    def records(self, **written: Any) -> list[ReviewRecord]:
        """The three versions, each written at its `WRITTEN` time unless `v<n>` names another, or none to leave it
        out."""
        heads = {1: self.SAME_HEAD, 2: self.SAME_HEAD, 3: self.NEXT_HEAD}
        built = []
        for version, head in heads.items():
            review: dict[str, Any] = {"version": version}
            at = written.get(f"v{version}", self.WRITTEN[version])
            if at is not None:
                review["reviewed_at"] = at
            built.append(cast(ReviewRecord, {"review": review, "pull_request": {"head_sha": head}}))
        return built

    def baseline(
        self, records: list[ReviewRecord], sha: str | None, submitted: Any, places: Mapping[str, bool] | None = None
    ) -> tuple[int | None, list[str]]:
        """The baseline, and the heads compared with `sha`, each placed before it or not by `places`."""
        compared: list[str] = []

        def ancestry(repository: str, earlier: str, later: str) -> bool | None:
            self.assertEqual(("example/one", sha), (repository, later))
            compared.append(earlier)
            return (places or {}).get(earlier)

        return tp._baseline(records, sha, submitted, "example/one", ancestry), compared

    def test_a_re_review_at_the_same_head_after_the_users_review_is_not_the_baseline(self) -> None:
        for submitted, expected in (
            ("2026-03-01T18:00:00Z", 1),  # between the two versions at the head the user reviewed
            ("2026-03-02T18:00:00Z", 2),  # after both
            ("2026-03-01T06:00:00Z", 0),  # before both
        ):
            with self.subTest(submitted=submitted):
                self.assertEqual((expected, []), self.baseline(self.records(), self.SAME_HEAD, submitted))

    def test_a_version_written_in_the_same_instant_as_the_review_is_after_it(self) -> None:
        for submitted in ("2026-03-02T12:00:00Z", "2026-03-02T12:00:00+00:00", "2026-03-02T07:00:00-05:00"):
            with self.subTest(submitted=submitted):
                self.assertEqual((1, []), self.baseline(self.records(), self.SAME_HEAD, submitted))

    def test_a_time_in_another_form_or_outside_the_calendar_leaves_no_baseline(self) -> None:
        for submitted in ("2026-W47T10", "20261123T100000Z", "9999-12-31T23:59:59-01:00"):
            with self.subTest(submitted=submitted):
                self.assertEqual((None, []), self.baseline(self.records(), self.SAME_HEAD, submitted))

    def test_a_time_without_an_offset_is_read_as_utc(self) -> None:
        self.assertEqual((1, []), self.baseline(self.records(), self.SAME_HEAD, "2026-03-01T18:00:00"))
        records = self.records(v2="2026-03-01T18:00:00")
        self.assertEqual((1, []), self.baseline(records, self.SAME_HEAD, "2026-03-01T17:59:59Z"))
        self.assertEqual((2, []), self.baseline(records, self.SAME_HEAD, "2026-03-01T18:00:01Z"))

    def test_an_unreadable_time_places_no_baseline(self) -> None:
        for submitted in (None, "", "yesterday", "2026-13-01T00:00:00Z", 1772366400, ["2026-03-04T00:00:00Z"]):
            with self.subTest(submitted=submitted):
                self.assertEqual((None, []), self.baseline(self.records(), self.SAME_HEAD, submitted))
        for written in (None, "", "yesterday", 5):
            with self.subTest(written=written):
                records = self.records(v3=written)
                self.assertEqual((None, []), self.baseline(records, self.SAME_HEAD, "2026-03-04T00:00:00Z"))

    def test_a_commit_between_heads_is_compared_only_with_versions_written_before_the_review(self) -> None:
        between = "e" * 40
        # Version 3's head is before the commit, but version 3 was written after the review, so it is never compared.
        places = {self.NEXT_HEAD: True, self.SAME_HEAD: True}
        self.assertEqual((2, [self.SAME_HEAD]), self.baseline(self.records(), between, "2026-03-02T18:00:00Z", places))
        self.assertEqual((3, [self.NEXT_HEAD]), self.baseline(self.records(), between, "2026-03-04T00:00:00Z", places))
        # None written before the review: version 0, with no comparison.
        self.assertEqual((0, []), self.baseline(self.records(), between, "2026-02-01T00:00:00Z", places))
        # GitHub cannot compare: no baseline.
        self.assertEqual((None, [self.SAME_HEAD]), self.baseline(self.records(), between, "2026-03-02T18:00:00Z"))

    def test_without_a_review_commit_there_is_no_baseline(self) -> None:
        self.assertEqual((None, []), self.baseline(self.records(), None, "2026-03-04T00:00:00Z"))


class ActorFieldTests(TrackerPipelineFixture):
    """The logins and profile names a pull-request node gives: a team, a deleted account, and an account with no name
    are the absences GitHub answers with, and anything else that is no name fails its repository."""

    def requested(self, *actors: Any) -> list[str]:
        """The logins of the review requests of `actors`, between two well-formed ones."""
        nodes = [{"requestedReviewer": actor} for actor in ({"login": "ada"}, *actors, {"login": "grace"})]
        requests = {"pageInfo": {"hasNextPage": False}, "nodes": nodes}
        return tp._complete_logins(requests, "requestedReviewer", "review requests")

    def test_a_team_and_a_deleted_reviewer_are_passed_over(self) -> None:
        self.assertEqual(["ada", "grace"], self.requested({}, None))

    def test_a_malformed_reviewer_is_refused_never_passed_over(self) -> None:
        malformed: tuple[Any, ...] = (
            *({"login": login} for login in (None, "", " ", 5, True, ["ada"], {"login": "ada"})),
            *("ada", ["ada"], 7, False),
        )
        for actor in malformed:
            with self.subTest(actor=actor), self.assertRaises(FieldError):
                self.requested(actor)

    def test_an_absent_or_blank_profile_name_is_none(self) -> None:
        self.assertEqual("Ada Lovelace", tp._profile_name("  Ada Lovelace "))
        for value in (None, "", "  "):
            with self.subTest(value=value):
                self.assertIsNone(tp._profile_name(value))

    def test_a_malformed_profile_name_is_refused_never_read_as_none(self) -> None:
        for value in (5, True, False, 1.5, ["Ada"], [], {"name": "Ada"}):
            with self.subTest(value=value), self.assertRaises(FieldError):
                tp._profile_name(value)

    def test_a_malformed_name_fails_its_repository_naming_the_pull_request(self) -> None:
        requests = {"pageInfo": {"hasNextPage": False}, "nodes": [{"requestedReviewer": {"login": 5}}]}
        cases: tuple[tuple[dict[str, Any], str], ...] = (
            ({"reviewRequests": requests}, "actor.login"),
            ({"author": {"login": "ada", "name": 5}}, "author.name"),
        )
        for changes, field in cases:
            with self.subTest(field=field):
                self.github.pages = {"example/one": [page([pull_node(1, **changes)])], "example/two": [page([])]}
                code, out, err = self.run_main("collect", "--output", str(self.input))
                self.assertEqual((1, ""), (code, err))
                self.assertTrue(out.startswith(f"REPOSITORY_FAILED example/one example/one#1 {field} must be "), out)
                self.assertFalse(self.input.exists())

    def test_only_null_is_an_absent_field_and_any_other_shape_fails_its_repository(self) -> None:
        reviewed = {"id": REVIEW_ID, "state": "APPROVED"}
        fields: dict[str, tuple[Callable[[Any], dict[str, Any]], str]] = {
            "author": (lambda value: {"author": value}, "author"),
            "baseRef": (lambda value: {"baseRef": value}, "baseRef"),
            "baseRef.target": (lambda value: {"baseRef": {"target": value}}, "baseRef.target"),
            "review.commit": (lambda value: {"reviews": {"nodes": [{**reviewed, "commit": value}]}}, "review.commit"),
        }
        for name, (changed, field) in fields.items():
            with self.subTest(name, value=None):
                self.assertEqual(
                    1, tp.tracker_item("example/one", pull_node(1, **changed(None)), self.archive)["number"]
                )
            for value in (False, 0, "", [], 5, "ada", ["ada"]):
                refused = f"^example/one#1 {re.escape(field)} must be an object"
                with self.subTest(name, value=value), self.assertRaisesRegex(tp.CollectionError, refused):
                    tp.tracker_item("example/one", pull_node(1, **changed(value)), self.archive)
        for node in (pull_node(1, author={}), pull_node(1, author={"login": ""}), pull_node(1, baseRef={})):
            with self.subTest(author=node["author"], base=node["baseRef"]), self.assertRaises(tp.CollectionError):
                tp.tracker_item("example/one", node, self.archive)
        absent: tuple[Any, ...] = (None, False, 0, "", {})
        for nodes in absent:
            refused = r"^example/one#1 decidingReviews\.nodes must be an array"
            with (
                self.subTest("decidingReviews.nodes", value=nodes),
                self.assertRaisesRegex(tp.CollectionError, refused),
            ):
                tp.tracker_item("example/one", pull_node(1, decidingReviews={"nodes": nodes}), self.archive)

    def test_a_page_flag_that_is_no_boolean_fails_its_repository_never_read_as_the_last_page(self) -> None:
        cases: dict[str, tuple[Callable[[Any], dict[str, Any]], str]] = {
            "review requests": (
                lambda flag: {"reviewRequests": {"pageInfo": {"hasNextPage": flag}, "nodes": []}},
                "review requests.pageInfo.hasNextPage",
            ),
            "reviews": (
                lambda flag: {"reviews": {"pageInfo": {"hasPreviousPage": flag}, "nodes": []}},
                "reviews.pageInfo.hasPreviousPage",
            ),
            "a review's comments": (
                lambda flag: {
                    "reviews": {"nodes": [{**thread_reply(), "comments": self.comments(flag, {"id": "PRRC_1"})}]}
                },
                "review.comments.pageInfo.hasNextPage",
            ),
        }
        malformed: tuple[Any, ...] = (None, 0, "", [], {}, 1, "false")
        for name, (changed, field) in cases.items():
            for flag in malformed:
                with self.subTest(name, flag=flag):
                    self.assert_refused(changed(flag), f"{field} must be a boolean")

    def test_a_malformed_flag_among_every_review_read_fails_its_repository(self) -> None:
        # The latest review replies to a thread and there are earlier ones, so every review of the user's is read.
        crowded = {**thread_reply(), "comments": self.comments(None, {"id": "PRRC_1"})}
        self.github.connection_pages[("example/one", 1, "reviews")] = [connection_page("reviews", [crowded])]
        node = pull_node(1, reviews={"pageInfo": {"hasPreviousPage": True}, "nodes": [thread_reply()]})
        self.github.pages = {"example/one": [page([node])], "example/two": [page([])]}
        code, out, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual((1, ""), (code, err))
        problem = "review.comments.pageInfo.hasNextPage must be a boolean, found null"
        self.assertTrue(out.startswith(f"REPOSITORY_FAILED example/one example/one#1 {problem}"), out)

    def test_a_comment_whose_reply_is_no_object_fails_its_repository_never_read_as_a_reply(self) -> None:
        malformed: tuple[Any, ...] = (False, 0, "", [], "PRRC_1")
        for reply in malformed:
            with self.subTest(reply=reply):
                review = {**thread_reply(), "comments": self.comments(False, reply)}
                self.assert_refused({"reviews": {"nodes": [review]}}, "comment.replyTo must be an object")

    @staticmethod
    def comments(flag: Any, reply: Any) -> dict[str, Any]:
        return {"pageInfo": {"hasNextPage": flag}, "nodes": [{"replyTo": reply}]}

    def assert_refused(self, changes: dict[str, Any], problem: str) -> None:
        """A collection of a pull request with `changes` fails its repository, naming the pull request and `problem`,
        and reads nothing more of it from GitHub."""
        self.github.calls.clear()
        self.github.pages = {"example/one": [page([pull_node(1, **changes)])], "example/two": [page([])]}
        code, out, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual((1, ""), (code, err))
        self.assertTrue(out.startswith(f"REPOSITORY_FAILED example/one example/one#1 {problem}"), out)
        self.assertFalse(self.input.exists())
        self.assertEqual([], [call for call in self.github.calls if any(arg.startswith("number=") for arg in call)])

    def test_a_pull_request_number_that_is_true_is_refused_before_anything_is_asked_about_it(self) -> None:
        crowded = {"pageInfo": {"hasNextPage": True}, "nodes": []}
        node = {**pull_node(1, reviewRequests=crowded), "number": True}
        self.github.pages = {"example/one": [page([node])], "example/two": [page([])]}
        code, out, err = self.run_main("collect", "--repository", "example/one", "--output", str(self.input))
        self.assertEqual((1, ""), (code, err))
        self.assertTrue(out.startswith("REPOSITORY_FAILED example/one "), out)
        self.assertEqual([], [call for call in self.github.calls if "number=True" in call or "number=true" in call])


class OverrideTests(TrackerPipelineFixture):
    """`override` lists, sets, and clears `dashboard.status_overrides` without GitHub, validating the whole file."""

    def written(self) -> dict[str, Any]:
        value: dict[str, Any] = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertIsInstance(value, dict)
        return value

    def test_override_alone_lists_each_override_as_the_tracker_matches_it(self) -> None:
        self.configure(overrides={"example/two#5": "on hold", "Example/One#2": " delegated "})
        self.track("example/one#2", "example/two#5")
        code, out, err = self.run_main("override")
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(
            ["OVERRIDE example/one#2 delegated", "OVERRIDE example/two#5 on hold", "OVERRIDES 2"], out.splitlines()
        )
        self.assertEqual([], self.github.calls)

    def test_the_listing_marks_each_override_the_tracker_no_longer_holds(self) -> None:
        self.configure(overrides={"example/two#5": "on hold", "example/one#2": "delegated"})
        self.track("Example/Two#5")
        code, out, err = self.run_main("override")
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(
            ["OVERRIDE_UNTRACKED example/one#2 delegated", "OVERRIDE example/two#5 on hold", "OVERRIDES 2"],
            out.splitlines(),
        )
        # Before any update has recorded what the tracker holds, it holds none of them.
        self.record.unlink()
        code, out, err = self.run_main("override")
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(
            ["OVERRIDE_UNTRACKED example/one#2 delegated", "OVERRIDE_UNTRACKED example/two#5 on hold", "OVERRIDES 2"],
            out.splitlines(),
        )

    def test_set_and_clear_change_only_the_overrides_and_rewrite_the_file_in_normalized_layout(self) -> None:
        raw = {
            "schema_version": 1,
            "default_repository_set": "primary",
            "repository_sets": {"primary": ["example/one"]},
            "repositories": {"example/one": {"reviewer": {"id": "generic", "protocol_version": 1, "scope": "generic"}}},
            "archive_root": str(self.archive),
            "summary_root": str(self.root / "summaries"),
            "dashboard_file": str(self.dashboard),
            "dashboard": {"status_overrides": {"example/one#1": "waiting"}, "author_names": {"bob": "Robert"}},
        }
        self.config_path.write_text(json.dumps(raw, indent=4), encoding="utf-8")
        self.track("example/one#2")
        code, out, err = self.run_main("override", "--set", "Example/One#2= on hold ", "--clear", "example/one#1")
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(
            ["SET example/one#2 on hold", "CLEARED example/one#1", f"WROTE {self.config_path}"], out.splitlines()
        )
        expected = json.loads(json.dumps(raw))
        expected["dashboard"]["status_overrides"] = {"example/one#2": "on hold"}
        self.assertEqual(expected, self.written(), "no default is filled in")
        # Every value is kept, but the layout is the configuration writer's: keys sorted, two-space indentation.
        text = self.config_path.read_text(encoding="utf-8")
        self.assertTrue(text.startswith('{\n  "archive_root": '), text)
        self.assertIn(
            '  "dashboard": {\n    "author_names": {\n      "bob": "Robert"\n    },\n'
            '    "status_overrides": {\n      "example/one#2": "on hold"\n    }\n  },\n',
            text,
        )
        self.assertIn('\n  "schema_version": 1,\n  "summary_root": ', text)
        self.assertTrue(text.endswith('"\n}\n'), text)
        self.assertEqual({"example/one#2": "on hold"}, load_config(self.config_path)["dashboard"]["status_overrides"])
        self.assertEqual([], self.github.calls)

    def test_the_skill_names_every_line_the_command_prints(self) -> None:
        # The agent reads only SKILL.md, so a line it does not name is output the agent has to guess at.
        self.configure(overrides={"example/one#2": "waiting", "example/one#4": "on hold"})
        self.track("example/one#3", "example/one#4")
        printed: set[str] = set()
        for arguments in ([], ["--set", "example/one#3=on hold"], ["--clear", "example/one#2"]):
            code, out, err = self.run_main("override", *arguments)
            self.assertEqual((0, ""), (code, err))
            printed |= {line.split()[0] for line in out.splitlines()}
        self.assertEqual({"OVERRIDE", "OVERRIDE_UNTRACKED", "OVERRIDES", "SET", "CLEARED", "WROTE"}, printed)
        skill = (SCRIPT_DIRECTORY.parent / "SKILL.md").read_text(encoding="utf-8")
        for word in sorted(printed):
            with self.subTest(line=word):
                self.assertTrue(f"`{word}`" in skill or f"`{word} <" in skill, word)

    def test_set_replaces_the_override_of_the_same_pull_request_whatever_its_case(self) -> None:
        self.configure(overrides={"Example/One#2": "waiting", "example/two#5": "on hold"})
        self.track("example/one#2")
        code, out, err = self.run_main("override", "--set", "example/one#2=delegated")
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(["SET example/one#2 delegated", f"WROTE {self.config_path}"], out.splitlines())
        self.assertEqual(
            {"example/one#2": "delegated", "example/two#5": "on hold"}, self.written()["dashboard"]["status_overrides"]
        )

    def test_an_override_whose_pull_request_is_gone_clears_like_any_other(self) -> None:
        self.github.pages["example/one"] = [page([pull_node(1)])]
        self.github.pages["example/two"] = [page([])]
        self.configure(overrides={"example/two#99": "on hold"})
        code, _, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual(0, code, err)
        calls = len(self.github.calls)
        code, out, err = self.run_main("override", "--clear", "example/two#99")
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(["CLEARED example/two#99", f"WROTE {self.config_path}"], out.splitlines())
        self.assertEqual(calls, len(self.github.calls), "clearing reads nothing from GitHub")
        self.assertEqual({}, self.written()["dashboard"]["status_overrides"])

    def test_a_set_naming_a_pull_request_the_tracker_does_not_hold_is_refused_and_writes_nothing(self) -> None:
        self.configure(overrides={"example/one#2": "waiting"})
        original = self.config_path.read_bytes()
        held = f"Status override example/one#3 names no pull request the tracker holds in {self.record}"
        unwritten = f"Status override example/one#3 names no tracked pull request: no update has written {self.record}"
        for recorded, key, reason in ((True, "example/one#3", held), (False, "Example/One#3", unwritten)):
            with self.subTest(recorded=recorded):
                if recorded:
                    self.track("example/one#2", "example/two#3", "other/one#3")
                else:
                    self.record.unlink()
                # A mistyped key is refused even beside a valid change, which is not written either.
                code, out, err = self.run_main("override", "--set", f"{key}=on hold", "--clear", "example/one#2")
                self.assertEqual((1, "", [f"FAILED {reason}"]), (code, err, out.splitlines()))
                self.assertEqual(original, self.config_path.read_bytes())
        # Clearing needs no record, and a pull request the record holds is written.
        self.track("example/one#3")
        code, out, err = self.run_main("override", "--set", "example/one#3=on hold", "--clear", "example/one#2")
        self.assertEqual((0, ""), (code, err))
        self.assertEqual({"example/one#3": "on hold"}, self.written()["dashboard"]["status_overrides"])

    def test_a_set_checks_the_record_the_last_update_wrote(self) -> None:
        self.serve_default_pages()
        code, _, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual(0, code, err)
        code, _, err = self.run_main("update", "--input", str(self.input))
        self.assertEqual(0, code, err)
        calls = len(self.github.calls)
        code, out, _ = self.run_main("override", "--set", "example/two#6=on hold")
        reason = f"Status override example/two#6 names no pull request the tracker holds in {self.record}"
        self.assertEqual((1, [f"FAILED {reason}"]), (code, out.splitlines()))
        code, out, err = self.run_main("override", "--set", "example/two#5=on hold")
        self.assertEqual((0, ""), (code, err))
        self.assertEqual({"example/two#5": "on hold"}, self.written()["dashboard"]["status_overrides"])
        self.assertEqual(calls, len(self.github.calls), "override reads nothing from GitHub")

    def test_two_configurations_in_one_folder_keep_records_of_their_own(self) -> None:
        self.serve_default_pages()
        code, _, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual(0, code, err)
        default = self.config_path
        other = self.root / "other.json"
        other.write_bytes(default.read_bytes())
        for config in (default, other):
            self.config_path = config
            with self.subTest(config=config.name):
                code, _, err = self.run_main("update", "--input", str(self.input), "--remove", "example/two#5")
                self.assertEqual(0, code, err)
        self.assertTrue((self.root / "tracker.json").exists())
        self.assertTrue((self.root / "other.tracker.json").exists())
        # A set is checked against its own configuration's record.
        (self.root / "other.tracker.json").unlink()
        code, out, _ = self.run_main("override", "--set", "example/two#5=on hold")
        record = self.root / "other.tracker.json"
        reason = f"Status override example/two#5 names no tracked pull request: no update has written {record}"
        self.assertEqual((1, [f"FAILED {reason}"]), (code, out.splitlines()))
        self.config_path = default
        code, out, err = self.run_main("override", "--set", "example/two#5=on hold")
        self.assertEqual((0, ""), (code, err))

    def test_a_configuration_sharing_another_s_stem_never_reads_its_record(self) -> None:
        # team.json's update writes team.tracker.json; team.cfg and team, which never ran one, have no record, so a set
        # through either is refused and neither configuration changes.
        self.serve_default_pages()
        code, _, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual(0, code, err)
        team = self.root / "team.json"
        team.write_bytes(self.config_path.read_bytes())
        self.config_path = team
        code, _, err = self.run_main("update", "--input", str(self.input))
        self.assertEqual(0, code, err)
        self.assertIn(
            "example/two#5", json.loads((self.root / "team.tracker.json").read_text(encoding="utf-8"))["pulls"]
        )
        for name in ("team.cfg", "team"):
            other = self.root / name
            other.write_bytes(team.read_bytes())
            self.config_path = other
            with self.subTest(name=name):
                code, out, _ = self.run_main("override", "--set", "example/two#5=on hold")
                record = self.root / f"{name}-tracker.json"
                reason = f"Status override example/two#5 names no tracked pull request: no update has written {record}"
                self.assertEqual((1, [f"FAILED {reason}"]), (code, out.splitlines()))
                self.assertEqual(team.read_bytes(), other.read_bytes())

    def test_a_configuration_at_the_record_path_is_refused_by_that_cause(self) -> None:
        # A configuration named work.tracker.json sits where work.json's record goes: every command reading that
        # record is refused naming the cause, and the configuration there is never replaced.
        self.serve_default_pages()
        code, _, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual(0, code, err)
        work = self.root / "work.json"
        work.write_bytes(self.config_path.read_bytes())
        sitting = self.root / "work.tracker.json"
        sitting.write_bytes(self.config_path.read_bytes())
        before = sitting.read_bytes()
        self.config_path = work
        reason = (
            f"{sitting} holds a code-review configuration, not a tracker record: a configuration sits at the tracker "
            "record path; rename that configuration"
        )
        for arguments in (
            ("update", "--input", str(self.input)),
            ("override",),
            ("override", "--set", "example/two#5=on hold"),
            ("review-arguments", "--confirm", "example/two#5"),
        ):
            with self.subTest(arguments=arguments):
                code, out, _ = self.run_main(*arguments)
                self.assertEqual((1, f"FAILED {reason}"), (code, out.splitlines()[-1]))
                self.assertEqual(before, sitting.read_bytes())
        # The configuration sitting there runs as any other, with a record of its own.
        self.config_path = sitting
        code, out, err = self.run_main("override")
        self.assertEqual((0, ""), (code, err))

    def test_a_record_it_cannot_stat_is_refused_never_read_as_no_update(self) -> None:
        self.track("example/two#5")
        for arguments in (("override", "--set", "example/two#5=on hold"), ("override",)):
            with self.subTest(arguments=arguments), unstatable(self.record):
                code, out, err = self.run_main(*arguments)
            reason = f"[Errno 13] Permission denied: {str(self.record)!r}"
            self.assertEqual(
                (1, [f"FAILED Cannot read valid JSON from {self.record}: {reason}"], ""), (code, out.splitlines(), err)
            )
        self.assertEqual({}, load_config(self.config_path)["dashboard"]["status_overrides"])

    def test_a_folder_in_the_record_s_place_is_refused_never_read_as_no_update(self) -> None:
        self.record.mkdir()
        for arguments in (("override", "--set", "example/two#5=on hold"), ("override",)):
            with self.subTest(arguments=arguments):
                code, out, err = self.run_main(*arguments)
            reason = f"[Errno {errno.EISDIR}] not a file: {str(self.record)!r}"
            self.assertEqual(
                (1, [f"FAILED Cannot read valid JSON from {self.record}: {reason}"], ""), (code, out.splitlines(), err)
            )
        self.assertEqual({}, load_config(self.config_path)["dashboard"]["status_overrides"])

    @LINKABLE
    def test_a_record_or_dashboard_that_is_a_link_to_nothing_is_refused_before_github_is_asked_and_stays(self) -> None:
        # The file it leads to may be on a disk that is not mounted: a new one in the link's place would leave the
        # record, which holds the bases of the user's own reviews, with nothing leading to it.
        self.serve_default_pages()
        code, _, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual(0, code, err)
        target = self.root / "elsewhere" / "kept"
        reason = "a link to a file that is not there; bring the file back, or remove the link"
        calls, config = len(self.github.calls), self.config_path.read_bytes()
        for place, refusal in (
            (self.record, f"Cannot examine {self.record}: {reason}"),
            (self.dashboard, f"[Errno {errno.ENOENT}] {reason}: {str(self.dashboard)!r}"),
        ):
            with self.subTest(place=place.name):
                before = place.read_bytes() if place.exists() else None
                place.unlink(missing_ok=True)
                place.symlink_to(target)
                code, out, err = self.run_main("update", "--input", str(self.input))
                self.assertEqual((1, [f"FAILED {refusal}"], ""), (code, out.splitlines(), err))
                self.assertEqual(target, without_extended_prefix(place.readlink()))
                self.assertFalse(target.parent.exists())
                place.unlink()
                if before is not None:
                    place.write_bytes(before)
        self.assertEqual((calls, config), (len(self.github.calls), self.config_path.read_bytes()))
        self.assertFalse(self.record.exists())

    @LINKABLE
    def test_the_overrides_are_listed_while_the_record_is_a_link_to_nothing(self) -> None:
        # Reading takes a link to nothing for a file that is not there, as every reader of a store does.
        self.configure(overrides={"example/one#2": "waiting"})
        self.record.symlink_to(self.root / "elsewhere" / "kept")
        code, out, err = self.run_main("override")
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(["OVERRIDE_UNTRACKED example/one#2 waiting", "OVERRIDES 1"], out.splitlines())

    @LINKABLE
    def test_a_configuration_reached_through_a_link_has_the_record_update_wrote_and_stays_linked(self) -> None:
        self.serve_default_pages()
        code, _, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual(0, code, err)
        target = self.config_path
        target.chmod(0o644)
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        self.config_path = elsewhere / "config.json"
        self.config_path.symlink_to(target)
        code, _, err = self.run_main("update", "--input", str(self.input))
        self.assertEqual(0, code, err)
        self.assertEqual([], list(elsewhere.iterdir())[1:], "no record is written beside the link")
        code, out, err = self.run_main("override", "--set", "example/two#5=on hold")
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(["SET example/two#5 on hold", f"WROTE {self.config_path}"], out.splitlines())
        self.assertEqual({"example/two#5": "on hold"}, load_config(target)["dashboard"]["status_overrides"])
        code, out, err = self.run_main("override")
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(["OVERRIDE example/two#5 on hold", "OVERRIDES 1"], out.splitlines())
        self.assertTrue(self.config_path.is_symlink(), "the link stays a link")
        if sys.platform != "win32":  # Windows keeps no permission bits but read-only
            self.assertEqual(0o644, target.stat().st_mode & 0o777)

    def test_an_unreadable_record_fails_the_listing_and_a_set(self) -> None:
        self.configure(overrides={"example/one#2": "waiting"})
        original = self.config_path.read_bytes()
        stale = {"state": "stale", "reviewed_head_sha": HEAD}
        for record, reason in (
            ({"schema_version": 5, "pulls": []}, "tracker.schema_version must be one of 1, 2, 3, 4, found integer 5"),
            (
                {
                    "schema_version": 4,
                    "pulls": ["example/one#2"],
                    "reviews": {"example/one#2": stale},
                    "user_reviews": {},
                },
                "tracker.reviews.example/one#2 must be an object with field reviewed_version",
            ),
            (
                {
                    "schema_version": 4,
                    "pulls": ["example/one#2"],
                    "reviews": {},
                    "user_reviews": {"example/one#2": {"user_review_sha": HEAD, "base_sha": BASE_TIP}},
                },
                "tracker.user_reviews.example/one#2 must be an object with field user_review_id",
            ),
            ({"schema_version": 2, "pulls": []}, "tracker must be an object with field reviews"),
            ({"schema_version": 3, "pulls": [], "reviews": {}}, "tracker must be an object with field user_reviews"),
            ({"schema_version": 2, "pulls": [], "reviews": {}, "user_reviews": {}}, 'unknown field "user_reviews"'),
            ({"schema_version": 1, "pulls": [], "reviews": {}}, "tracker"),
            ({"schema_version": 1, "pulls": ["example/one"]}, "Invalid tracker pull-request identity"),
            ({"schema_version": 1, "pulls": ["example/one#2", "Example/One#2"]}, "Duplicate tracker pull-request"),
            ({"schema_version": 2, "pulls": [], "reviews": {"example/one#2": stale}}, "names no pull request"),
            (
                {
                    "schema_version": 2,
                    "pulls": ["example/one#2"],
                    "reviews": {"example/one#2": {**stale, "state": "x"}},
                },
                "tracker.reviews.example/one#2.state must be one of",
            ),
            (
                {
                    "schema_version": 2,
                    "pulls": ["example/one#2"],
                    "reviews": {"example/one#2": {**stale, "state": "missing"}},
                },
                "must name a reviewed head exactly when its review is not missing",
            ),
            (
                {
                    "schema_version": 3,
                    "pulls": [],
                    "reviews": {},
                    "user_reviews": {"example/one#2": {"user_review_sha": HEAD, "base_sha": BASE_TIP}},
                },
                "Tracker user review example/one#2 names no pull request",
            ),
            (
                {
                    "schema_version": 3,
                    "pulls": ["example/one#2"],
                    "reviews": {},
                    "user_reviews": {"example/one#2": {"user_review_sha": HEAD}},
                },
                "tracker.user_reviews.example/one#2 must be an object with field base_sha",
            ),
            (
                {
                    "schema_version": 3,
                    "pulls": ["example/one#2"],
                    "reviews": {},
                    "user_reviews": {"example/one#2": {"user_review_sha": HEAD, "base_sha": ""}},
                },
                "tracker.user_reviews.example/one#2.base_sha must be a non-empty string",
            ),
        ):
            self.record.write_text(json.dumps(record), encoding="utf-8")
            for arguments in ([], ["--set", "example/one#2=on hold"]):
                with self.subTest(record=record, arguments=arguments):
                    code, out, err = self.run_main("override", *arguments)
                    self.assertEqual((1, ""), (code, err))
                    self.assertEqual(1, len(out.splitlines()), out)
                    self.assertTrue(out.startswith("FAILED "), out)
                    self.assertIn(reason, out)
                    self.assertEqual(original, self.config_path.read_bytes())

    def test_a_refused_change_writes_nothing(self) -> None:
        self.configure(overrides={"example/one#2": "waiting"})
        self.track("example/one#3")
        original = self.config_path.read_bytes()
        # Every computed tracker state, in another case, as the configuration's validator refuses it.
        computed = [
            "to review",
            "awaiting response",
            "my pull requests",
            "drafts",
            "missing",
            "current",
            "stale",
            "incomplete",
        ]
        cases: list[tuple[list[str], str]] = [
            (["--set", f"example/one#3={state.title()}"], "duplicates a computed tracker state") for state in computed
        ]
        cases += [
            (["--set", "example/one#3= INCOMPLETE "], "duplicates a computed tracker state"),
            (
                ["--set", "example/one#3=  "],
                "config.dashboard.status_overrides.example/one#3 must be a non-empty string, found an empty string",
            ),
            (["--set", "example/one#3"], "must be owner/repo#number=status"),
            (["--set", "example/one=on hold"], "Invalid override pull-request identity"),
            (["--clear", "example/one#9"], "No status override for example/one#9"),
            (["--set", "example/one#3=on hold", "--clear", "Example/One#3"], "example/one#3 is named more than once"),
            (["--set", "example/one#3=on hold", "--set", "example/one#4=drafts"], "duplicates a computed tracker"),
        ]
        for arguments, reason in cases:
            with self.subTest(arguments=arguments):
                code, out, err = self.run_main("override", *arguments)
                self.assertEqual((1, ""), (code, err))
                self.assertEqual(1, len(out.splitlines()), out)
                self.assertTrue(out.startswith("FAILED "), out)
                self.assertIn(reason, out)
                self.assertEqual(original, self.config_path.read_bytes())

    def test_an_invalid_configuration_is_refused_before_any_change(self) -> None:
        self.config_path.write_text(json.dumps({"schema_version": 1}), encoding="utf-8")
        code, out, _ = self.run_main("override", "--set", "example/one#3=on hold")
        self.assertEqual(1, code)
        self.assertTrue(out.startswith("FAILED "), out)
        self.assertEqual({"schema_version": 1}, self.written())


class LooseOverrideKeyTests(TrackerPipelineFixture):
    """A status override key the configuration loads by its looser rule, though its repository is no identity, can be
    listed and cleared, and neither an update nor any other override change fails for it."""

    def collect(self) -> None:
        self.serve_default_pages()
        code, _, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual(0, code, err)

    def overrides(self) -> dict[str, str]:
        value: dict[str, str] = json.loads(self.config_path.read_text(encoding="utf-8"))["dashboard"][
            "status_overrides"
        ]
        return value

    def test_each_key_loads_by_the_configuration_s_rule_and_is_no_pull_key(self) -> None:
        for key in LOOSE_ONLY_KEYS:
            with self.subTest(key=key):
                self.configure(overrides={key: "on hold"})
                self.assertEqual({key: "on hold"}, load_config(self.config_path)["dashboard"]["status_overrides"])
                with self.assertRaisesRegex(TrackerError, "Invalid override pull-request identity"):
                    normalize_pull_keys([key], "override")

    def test_the_listing_names_each_such_key_as_one_the_tracker_does_not_hold(self) -> None:
        for key in LOOSE_ONLY_KEYS:
            with self.subTest(key=key):
                self.configure(overrides={key: " on hold ", "example/one#2": "waiting"})
                self.track("example/one#2")
                code, out, err = self.run_main("override")
                self.assertEqual((0, ""), (code, err))
                self.assertEqual(
                    sorted([f"OVERRIDE_UNTRACKED {key.lower()} on hold", "OVERRIDE example/one#2 waiting"]),
                    sorted(out.splitlines()[:-1]),
                )
                self.assertEqual("OVERRIDES 2", out.splitlines()[-1])

    def test_clear_removes_such_a_key_named_in_any_case(self) -> None:
        for key in LOOSE_ONLY_KEYS:
            for named in (key, key.upper()):
                with self.subTest(key=key, named=named):
                    self.configure(overrides={key: "on hold", "example/one#2": "waiting"})
                    # The listing's key may start with a hyphen, which only the joined form passes as a value.
                    code, out, err = self.run_main("override", f"--clear={named}")
                    self.assertEqual((0, ""), (code, err))
                    self.assertEqual([f"CLEARED {key.lower()}", f"WROTE {self.config_path}"], out.splitlines())
                    self.assertEqual({"example/one#2": "waiting"}, self.overrides())

    def test_set_and_clear_of_another_key_keep_such_a_key(self) -> None:
        for key in LOOSE_ONLY_KEYS:
            with self.subTest(key=key):
                self.configure(overrides={key: "on hold", "example/one#2": "waiting"})
                self.track("example/one#3")
                code, out, err = self.run_main(
                    "override", "--set", "example/one#3=delegated", "--clear", "example/one#2"
                )
                self.assertEqual((0, ""), (code, err), out)
                self.assertEqual({key: "on hold", "example/one#3": "delegated"}, self.overrides())

    def test_update_names_each_such_key_and_still_pins_the_others(self) -> None:
        self.collect()
        self.configure(overrides={**dict.fromkeys(LOOSE_ONLY_KEYS, "on hold"), "example/two#5": "on hold"})
        code, out, err = self.run_main("update", "--input", str(self.input), "--candidates")
        self.assertEqual(0, code, err)
        lines = out.splitlines()
        self.assertEqual(
            [f"OVERRIDE_UNMATCHABLE {key}" for key in sorted(key.lower() for key in LOOSE_ONLY_KEYS)],
            [line for line in lines if line.startswith("OVERRIDE_UNMATCHABLE ")],
        )
        self.assertEqual(f"UPDATED {self.dashboard} rows=4", lines[0])
        self.assertNotIn("CANDIDATE missing example/two#5", lines, "the identity key still pins its row")
        self.assertIn("### On Hold (1)", self.dashboard.read_text(encoding="utf-8"))
        # The candidates review-arguments reads the overrides to pin are read past such a key too.
        code, out, err = self.run_main("review-arguments", "--confirm", "example/one#1")
        self.assertEqual((0, "", ["REVIEW_ARGUMENTS --pull example/one#1"]), (code, err, out.splitlines()))

    def test_a_new_set_needs_an_identity_and_a_clear_a_present_key_the_configuration_loads(self) -> None:
        self.configure(overrides={"a--b/repo#1": "on hold"})
        self.track("example/one#3")
        original = self.config_path.read_bytes()
        for arguments, reason in (
            (["--set=-a/repo#1=on hold"], "Invalid override pull-request identity: '-a/repo#1'"),
            (["--set", "owner/..#1=on hold"], "Invalid override pull-request identity: 'owner/..#1'"),
            (["--clear", "a--c/repo#1"], "No status override for a--c/repo#1"),
            (["--clear", "a b/repo#1"], "Invalid override pull-request identity: 'a b/repo#1'"),
            (["--clear", "a--b/repo#01"], "Invalid override pull-request identity: 'a--b/repo#01'"),
            (["--clear", "a--b/repo"], "Invalid override pull-request identity: 'a--b/repo'"),
            (
                ["--clear", "a--b/repo#1", "--clear", "A--B/Repo#1"],
                "Status override a--b/repo#1 is named more than once",
            ),
        ):
            with self.subTest(arguments=arguments):
                code, out, err = self.run_main("override", *arguments)
                self.assertEqual((1, ""), (code, err))
                self.assertEqual([f"FAILED {reason}"], out.splitlines())
                self.assertEqual(original, self.config_path.read_bytes())


class DuplicateOverrideKeyTests(TrackerPipelineFixture):
    """Status override keys that differ only in letter case all load, so none of them pins a row, since which status
    is meant cannot be told; each is named, listed, and cleared rather than failing every command."""

    def test_the_listing_names_each_key_as_configured_with_its_status(self) -> None:
        self.configure(overrides={**CASE_DUPLICATE_OVERRIDES, "example/one#2": "waiting"})
        self.track("example/one#2", "example/two#5")
        code, out, err = self.run_main("override")
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(
            [
                "OVERRIDE_DUPLICATE A--B/repo#1 delegated",
                "OVERRIDE_DUPLICATE a--b/repo#1 on hold",
                "OVERRIDE example/one#2 waiting",
                "OVERRIDE_DUPLICATE Example/Two#5 x",
                "OVERRIDE_DUPLICATE example/two#5 on hold",
                "OVERRIDES 5",
            ],
            out.splitlines(),
        )

    def test_clear_removes_every_key_of_a_case_and_names_each(self) -> None:
        for named, removed in (
            ("A--b/Repo#1", ["A--B/repo#1", "a--b/repo#1"]),
            ("example/two#5", ["Example/Two#5", "example/two#5"]),
        ):
            with self.subTest(named=named):
                self.configure(overrides={**CASE_DUPLICATE_OVERRIDES, "example/one#2": "waiting"})
                code, out, err = self.run_main("override", f"--clear={named}")
                self.assertEqual((0, ""), (code, err))
                self.assertEqual(
                    [*(f"CLEARED {key}" for key in removed), f"WROTE {self.config_path}"], out.splitlines()
                )
                kept = {key: status for key, status in CASE_DUPLICATE_OVERRIDES.items() if key not in removed}
                self.assertEqual(
                    {**kept, "example/one#2": "waiting"},
                    json.loads(self.config_path.read_text(encoding="utf-8"))["dashboard"]["status_overrides"],
                )

    def test_update_prints_stale_unmatchable_duplicate_and_candidate_lines_in_order_and_pins_neither_duplicate(
        self,
    ) -> None:
        reviewed = pull_node(2)
        other = pull_node(5, url="https://github.com/example/two/pull/5")
        commit_record(self.archive, "example/one", 2, archived_record(HEAD, 2), expected_latest_version=None)
        self.github.pages = {"example/one": [page([reviewed])], "example/two": [page([other])]}
        self.configure(overrides={**CASE_DUPLICATE_OVERRIDES, "-a/repo#1": "on hold"})
        out = ""
        for _ in range(2):
            code, _, err = self.run_main("collect", "--output", str(self.input))
            self.assertEqual(0, code, err)
            code, out, err = self.run_main("update", "--input", str(self.input), "--candidates")
            self.assertEqual(0, code, err)
            # The second update finds example/one#2's head moved past the review the first found current.
            self.github.pages["example/one"] = [page([{**reviewed, "headRefOid": "e" * 40}])]
        self.assertEqual(
            [
                "STALE_SINCE_LAST_UPDATE example/one#2",
                "OVERRIDE_UNMATCHABLE -a/repo#1",
                "OVERRIDE_DUPLICATE A--B/repo#1",
                "OVERRIDE_DUPLICATE a--b/repo#1",
                "OVERRIDE_DUPLICATE Example/Two#5",
                "OVERRIDE_DUPLICATE example/two#5",
                "CANDIDATE stale example/one#2",
                "CANDIDATE missing example/two#5",
            ],
            out.splitlines()[2:],
        )
        self.assertNotIn("### On Hold", self.dashboard.read_text(encoding="utf-8"))
        code, out, err = self.run_main("review-arguments", "--confirm", "example/two#5")
        self.assertEqual((0, "", ["REVIEW_ARGUMENTS --pull example/two#5"]), (code, err, out.splitlines()))


class RepositoryTests(TrackerPipelineFixture):
    """`repository --add` adds a repository to the configuration and a repository set without GitHub, validating the
    whole file."""

    def written(self) -> Any:
        return json.loads(self.config_path.read_text(encoding="utf-8"))

    def test_add_gives_a_new_repository_the_generic_reviewer_and_adds_it_to_the_dashboard_set(self) -> None:
        raw = {
            "schema_version": 1,
            "default_repository_set": "primary",
            "repository_sets": {"primary": ["example/one"], "tracked": ["Example/One"]},
            "repositories": {"Example/One": {"reviewer": {"id": "generic", "protocol_version": 1, "scope": "generic"}}},
            "operation_repository_sets": {"update-pr-dashboard": "tracked"},
            "archive_root": str(self.archive),
            "summary_root": str(self.root / "summaries"),
            "dashboard_file": str(self.dashboard),
        }
        self.config_path.write_text(json.dumps(raw, indent=4), encoding="utf-8")
        code, out, err = self.run_main("repository", "--add", "Other/Three", "--add", "other/four")
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(
            [
                "ADDED_REPOSITORY other/three reviewer=generic",
                "ADDED_TO_SET tracked other/three",
                "ADDED_REPOSITORY other/four reviewer=generic",
                "ADDED_TO_SET tracked other/four",
                f"WROTE {self.config_path}",
            ],
            out.splitlines(),
        )
        generic = {
            "reviewer": {
                "id": "generic",
                "protocol_version": 1,
                "trusted_ref": None,
                "scope": "generic",
                "manifest_path": None,
            },
            "checkout_path": None,
        }
        expected = json.loads(json.dumps(raw))
        expected["repository_sets"]["tracked"] += ["other/three", "other/four"]
        expected["repositories"].update({"other/three": generic, "other/four": generic})
        self.assertEqual(expected, self.written(), "no default is filled in and no other value changes")
        self.assertTrue(self.config_path.read_text(encoding="utf-8").startswith('{\n  "archive_root": '))
        config = load_config(self.config_path)
        self.assertEqual(["example/one", "other/three", "other/four"], config["repository_sets"]["tracked"])
        self.assertEqual("generic", config["repositories"]["other/four"]["reviewer"]["scope"])
        self.assertEqual([], self.github.calls)

    def test_an_added_repository_is_collected_and_no_longer_untracked(self) -> None:
        self.serve_default_pages()
        self.github.pages["other/three"] = [page([])]
        self.github.searches = {"is:pr is:open archived:false author:reviewer": [search_page(["other/three"])]}
        code, out, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual((0, ""), (code, err))
        self.assertIn("UNTRACKED_REPOSITORY other/three", out.splitlines())
        code, out, err = self.run_main("repository", "--add", "other/three")
        self.assertEqual((0, ""), (code, err))
        code, out, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(
            [
                "REPOSITORY example/one pulls=3",
                "REPOSITORY example/two pulls=1",
                "REPOSITORY other/three pulls=0",
                f"INPUT {self.input}",
            ],
            out.splitlines(),
        )

    def test_a_repository_with_an_entry_keeps_it_and_joins_the_named_set(self) -> None:
        before = self.written()["repositories"]["example/two"]
        code, out, err = self.run_main("repository", "--add", "Example/Two", "--repository-set", "primary")
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(["ADDED_TO_SET primary example/two", f"WROTE {self.config_path}"], out.splitlines())
        written = self.written()
        self.assertEqual(before, written["repositories"]["example/two"])
        self.assertEqual(["example/one", "example/two"], written["repository_sets"]["primary"])
        self.assertEqual(["example/one", "example/two"], written["repository_sets"]["tracked"])

    def test_the_skill_names_every_line_the_command_and_collect_print(self) -> None:
        # The agent reads only SKILL.md, so a line it does not name is output the agent has to guess at.
        printed: set[str] = set()
        code, out, err = self.run_main("repository", "--add", "other/three")
        self.assertEqual((0, ""), (code, err))
        printed |= {line.split()[0] for line in out.splitlines()}
        for change in ("--ignore", "--unignore", "--ignore"):
            code, out, err = self.run_main("repository", change, "other/five")
            self.assertEqual((0, ""), (code, err))
            printed |= {line.split()[0] for line in out.splitlines()}
        self.serve_default_pages()
        self.github.pages["other/three"] = [page([])]
        self.github.searches = {
            "is:pr is:open archived:false author:reviewer": [search_page(["other/four", "other/five"])]
        }
        code, out, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual((0, ""), (code, err))
        printed |= {line.split()[0] for line in out.splitlines()}
        self.github.search_failure = "HTTP 422: Validation Failed"
        code, out, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual((0, ""), (code, err))
        printed |= {line.split()[0] for line in out.splitlines()}
        self.assertEqual(
            {
                "ADDED_REPOSITORY",
                "ADDED_TO_SET",
                "IGNORED",
                "UNIGNORED",
                "WROTE",
                "REPOSITORY",
                "UNTRACKED_REPOSITORY",
                "UNTRACKED_IGNORED",
                "UNTRACKED_CHECK_FAILED",
                "INPUT",
            },
            printed,
        )
        skill = (SCRIPT_DIRECTORY.parent / "SKILL.md").read_text(encoding="utf-8")
        for word in sorted(printed):
            with self.subTest(line=word):
                self.assertTrue(f"`{word}`" in skill or f"`{word} <" in skill, word)

    def test_a_refused_addition_writes_nothing(self) -> None:
        original = self.config_path.read_bytes()
        cases: list[tuple[list[str], str]] = [
            (["--add", "Example/One"], "Repository example/one is already in repository set tracked"),
            (
                ["--add", "other/three", "--add", "example/two"],
                "Repository example/two is already in repository set tracked",
            ),
            (["--add", "example/one", "--repository-set", "primary"], "already in repository set primary"),
            (["--add", "other/three", "--repository-set", "absent"], "Unknown repository set: absent"),
            (["--add", "other/three", "--add", "Other/Three"], "Repository other/three is named more than once"),
            (["--add", "other"], "Invalid repository identity: 'other'"),
            (["--add", "other/three/four"], "Invalid repository identity"),
        ]
        for arguments, reason in cases:
            with self.subTest(arguments=arguments):
                code, out, err = self.run_main("repository", *arguments)
                self.assertEqual((1, ""), (code, err))
                self.assertEqual(1, len(out.splitlines()), out)
                self.assertTrue(out.startswith("FAILED "), out)
                self.assertIn(reason, out)
                self.assertEqual(original, self.config_path.read_bytes())
        self.assertEqual([], self.github.calls)

    def test_a_configuration_that_does_not_validate_is_refused_before_any_change(self) -> None:
        missing_set = json.loads(self.config_path.read_text(encoding="utf-8"))
        missing_set["repository_sets"]["tracked"].append("example/three")  # a set member with no entry
        outputs: list[str] = []
        for content in ("{", json.dumps({"schema_version": 1}), json.dumps(missing_set)):
            with self.subTest(content=content):
                self.config_path.write_text(content, encoding="utf-8")
                code, out, err = self.run_main("repository", "--add", "other/three")
                outputs.append(out)
                self.assertEqual((1, ""), (code, err))
                self.assertEqual(1, len(out.splitlines()), out)
                self.assertTrue(out.startswith("FAILED "), out)
                self.assertEqual(content, self.config_path.read_text(encoding="utf-8"))
        self.assertIn("Missing per-repository configuration for: example/three", outputs[-1])

    def test_ignore_and_unignore_change_only_the_ignored_list(self) -> None:
        original = self.written()
        code, out, err = self.run_main("repository", "--ignore", "Other/Three", "--ignore", "sandbox/*")
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(["IGNORED other/three", "IGNORED sandbox/*", f"WROTE {self.config_path}"], out.splitlines())
        expected = json.loads(json.dumps(original))
        expected["dashboard"]["ignored_repositories"] = ["other/three", "sandbox/*"]
        self.assertEqual(expected, self.written())
        code, out, err = self.run_main("repository", "--unignore", "OTHER/three")
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(["UNIGNORED other/three", f"WROTE {self.config_path}"], out.splitlines())
        expected["dashboard"]["ignored_repositories"] = ["sandbox/*"]
        self.assertEqual(expected, self.written())
        self.assertEqual([], self.github.calls)

    def test_change_ignored_takes_one_direction_as_the_command_line_gives_it(self) -> None:
        # The command line takes --ignore or --unignore, never both, so the change names one direction for its entries.
        path, changes = tp.change_ignored(["Other/Three", "sandbox/*"], added=True, config_path=self.config_path)
        self.assertEqual((self.config_path, [("other/three", True), ("sandbox/*", True)]), (path, changes))
        _, changes = tp.change_ignored(["OTHER/three"], added=False, config_path=self.config_path)
        self.assertEqual([("other/three", False)], changes)
        self.assertEqual(["sandbox/*"], self.written()["dashboard"]["ignored_repositories"])

    def test_collect_mutes_ignored_repositories_and_counts_them_without_changing_the_input(self) -> None:
        self.serve_default_pages()
        self.github.searches = {
            "is:pr is:open archived:false author:reviewer": [
                search_page(["example/one", "Other/Three", "sandbox/test-a", "sandbox/keep"])
            ],
            "is:pr is:open archived:false review-requested:reviewer": [search_page(["other/four"])],
        }
        code, out, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual((0, ""), (code, err))
        unmuted = self.input.read_bytes()
        self.assertEqual(
            [
                "UNTRACKED_REPOSITORY other/four",
                "UNTRACKED_REPOSITORY other/three",
                "UNTRACKED_REPOSITORY sandbox/keep",
                "UNTRACKED_REPOSITORY sandbox/test-a",
            ],
            [line for line in out.splitlines() if line.startswith("UNTRACKED_")],
        )
        code, _, err = self.run_main("repository", "--ignore", "other/three", "--ignore", "Sandbox/Test-*")
        self.assertEqual((0, ""), (code, err))
        code, out, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(
            [
                "REPOSITORY example/one pulls=3",
                "REPOSITORY example/two pulls=1",
                "UNTRACKED_REPOSITORY other/four",
                "UNTRACKED_REPOSITORY sandbox/keep",
                "UNTRACKED_IGNORED 2",
                f"INPUT {self.input}",
            ],
            out.splitlines(),
        )
        self.assertEqual(unmuted, self.input.read_bytes(), "muting changes nothing collected")
        # Nothing muted prints no count, and named repositories search for no untracked one at all.
        code, _, err = self.run_main("repository", "--unignore", "other/three", "--unignore", "sandbox/test-*")
        self.assertEqual((0, ""), (code, err))
        code, out, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual((0, ""), (code, err))
        self.assertNotIn("UNTRACKED_IGNORED", out)

    def test_a_repository_whose_name_starts_with_a_dot_is_named_untracked_and_a_mute_clears_it(self) -> None:
        # GitHub names an organization's community-health repository `.github`; one pull request there is one
        # untracked repository, never a failed check, and the mute SKILL.md offers for it is one the check reaches.
        self.serve_default_pages()
        self.github.searches = {
            "is:pr is:open archived:false author:reviewer": [search_page(["example/one", "Other/.github"])]
        }
        code, out, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(
            ["UNTRACKED_REPOSITORY other/.github"], [line for line in out.splitlines() if line.startswith("UNTRACKED_")]
        )
        code, out, err = self.run_main("repository", "--ignore", "other/.github")
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(["IGNORED other/.github", f"WROTE {self.config_path}"], out.splitlines())
        code, out, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(["UNTRACKED_IGNORED 1"], [line for line in out.splitlines() if line.startswith("UNTRACKED_")])

    def test_a_refused_ignore_or_unignore_writes_nothing(self) -> None:
        code, _, err = self.run_main("repository", "--ignore", "other/three")
        self.assertEqual((0, ""), (code, err))
        original = self.config_path.read_bytes()
        cases: list[tuple[list[str], str]] = [
            (["--ignore", "Example/Two"], "Repository example/two in repository set tracked matches"),
            (["--ignore", "example/*"], "entry example/*; a tracked repository cannot be ignored"),
            (["--ignore", "Other/Three"], "Repository other/three is already ignored"),
            (["--unignore", "other/four"], "Repository other/four is not ignored"),
            (
                ["--ignore", "other/four", "--ignore", "OTHER/four"],
                "Ignored repository other/four is named more than once",
            ),
            (
                ["--ignore", "other"],
                "FAILED ignored repository must be an owner/repo identity, or a pattern of one using only * and ? "
                'as wildcards, found string "other"',
            ),
            (["--ignore", "other/[ab]"], "an owner/repo identity, or a pattern"),
            # A repository an ignored entry matches cannot be added to a set either.
            (["--add", "other/three"], "Repository other/three in repository set tracked matches"),
        ]
        for arguments, reason in cases:
            with self.subTest(arguments=arguments):
                code, out, err = self.run_main("repository", *arguments)
                self.assertEqual((1, ""), (code, err))
                self.assertEqual(1, len(out.splitlines()), out)
                self.assertTrue(out.startswith("FAILED "), out)
                self.assertIn(reason, out)
                self.assertEqual(original, self.config_path.read_bytes())
        # Muting and adding are separate commands, and a set is named only for an addition.
        for arguments in (
            ["--ignore", "other/four", "--add", "other/five"],
            ["--ignore", "other/four", "--unignore", "other/three"],
            ["--ignore", "other/four", "--repository-set", "primary"],
            [],
        ):
            with self.subTest(arguments=arguments):
                with self.assertRaises(SystemExit) as raised:
                    self.run_main("repository", *arguments)
                self.assertEqual(2, raised.exception.code)
                self.assertEqual(original, self.config_path.read_bytes())
        self.assertEqual([], self.github.calls)

    def test_a_set_named_beside_a_mute_is_a_usage_error_naming_why_under_the_command_s_own_usage(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as raised:
            tp.main(["--config", str(self.config_path), "repository", "--ignore", "o/x", "--repository-set", "primary"])
        self.assertEqual(2, raised.exception.code)
        self.assertRegex(err.getvalue(), r"\Ausage: \S.* repository \[-h\]")
        self.assertRegex(err.getvalue(), r"\n\S.* repository: error: --repository-set is taken only with --add\n\Z")

    def test_the_repository_help_names_each_option_with_its_argument_and_purpose(self) -> None:
        out = io.StringIO()
        with (
            mock.patch.dict(os.environ, {"COLUMNS": "200"}),
            contextlib.redirect_stdout(out),
            self.assertRaises(SystemExit) as raised,
        ):
            tp.main(["repository", "--help"])
        self.assertEqual(0, raised.exception.code)
        text = " ".join(out.getvalue().split())
        for line in (
            "(--add OWNER/REPO | --ignore OWNER/REPO | --unignore OWNER/REPO)",
            "--add OWNER/REPO repeatable",
            "--ignore OWNER/REPO a repository or pattern; repeatable",
            "--unignore OWNER/REPO an ignored entry; repeatable",
        ):
            with self.subTest(line=line):
                self.assertIn(line, text)

    def test_ignore_writes_a_dashboard_into_a_configuration_without_one(self) -> None:
        raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        del raw["dashboard"]
        self.config_path.write_text(json.dumps(raw), encoding="utf-8")
        code, _, err = self.run_main("repository", "--ignore", "Other/Three")
        self.assertEqual((0, ""), (code, err))
        self.assertEqual({"ignored_repositories": ["other/three"]}, self.written()["dashboard"])
        # A dashboard without the list gains it, and keeps what it held.
        raw["dashboard"] = {"author_names": {"ada": "Ada"}}
        self.config_path.write_text(json.dumps(raw), encoding="utf-8")
        code, _, err = self.run_main("repository", "--ignore", "other/four")
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(
            {"author_names": {"ada": "Ada"}, "ignored_repositories": ["other/four"]}, self.written()["dashboard"]
        )

    def test_a_collection_that_mutes_nothing_counts_zero(self) -> None:
        self.serve_default_pages()
        named = tp.collect(
            self.input, repositories=["example/one"], config_path=self.config_path, services=self.services
        )
        self.assertEqual((None, 0), (named.untracked, named.ignored))
        self.github.search_failure = "HTTP 422: Validation Failed"
        failed = tp.collect(self.input, config_path=self.config_path, services=self.services)
        self.assertEqual((None, 0), (failed.untracked, failed.ignored))


class ReviewArgumentsTests(TrackerPipelineFixture):
    """`review-arguments` turns the candidates the user confirmed into the `review-prs` arguments, without GitHub."""

    def recorded(self, reviews: dict[str, str]) -> None:
        """Record each key's AI review state as the last update would have shown its row."""
        states = {
            key: {"state": state, "reviewed_head_sha": None if state == "missing" else HEAD}
            for key, state in reviews.items()
        }
        record = {"schema_version": 2, "pulls": sorted(reviews), "reviews": states}
        self.record.write_text(json.dumps(record), encoding="utf-8")

    def confirm(self, *keys: str, scope: str | None = None) -> tuple[int, list[str], str]:
        arguments = [argument for key in keys for argument in ("--confirm", key)]
        code, out, err = self.run_main("review-arguments", *arguments, *(["--scope", scope] if scope else []))
        return code, out.splitlines(), err

    def test_the_candidates_an_update_prints_become_one_review_prs_argument_line(self) -> None:
        stale = pull_node(3, headRefOid=HEAD)
        commit_record(self.archive, "example/one", 3, archived_record(OLD_HEAD, 3), expected_latest_version=None)
        self.github.pages = {"example/one": [page([pull_node(1), stale])], "example/two": [page([])]}
        code, _, err = self.run_main("collect", "--output", str(self.input))
        self.assertEqual(0, code, err)
        code, out, err = self.run_main("update", "--input", str(self.input), "--candidates")
        self.assertEqual(0, code, err)
        self.assertEqual(["CANDIDATE missing example/one#1", "CANDIDATE stale example/one#3"], out.splitlines()[2:])
        calls = len(self.github.calls)
        # A missing review is asked for with --pull, and needs no scope.
        self.assertEqual((0, ["REVIEW_ARGUMENTS --pull example/one#1"], ""), self.confirm("example/one#1"))
        # A stale one needs the scope the user chooses, so without it the command names the stale ones instead.
        self.assertEqual((0, ["SCOPE_NEEDED example/one#3"], ""), self.confirm("Example/One#3", "example/one#1"))
        for scope in ("auto", "full", "incremental"):
            with self.subTest(scope=scope):
                self.assertEqual(
                    (0, [f"REVIEW_ARGUMENTS --pull example/one#1 --re-review example/one#3 --scope {scope}"], ""),
                    self.confirm("example/one#3", "example/one#1", scope=scope),
                )
        self.assertEqual(
            (0, ["REVIEW_ARGUMENTS --re-review example/one#3 --scope full"], ""),
            self.confirm("example/one#3", scope="full"),
        )
        self.assertEqual(calls, len(self.github.calls), "review-arguments reads nothing from GitHub")

    def test_every_missing_and_stale_key_is_passed_once_in_key_order_with_one_scope(self) -> None:
        self.recorded(
            {
                "example/two#5": "stale",
                "example/one#2": "missing",
                "example/one#10": "stale",
                "example/one#1": "missing",
            }
        )
        code, lines, err = self.confirm("example/two#5", "example/one#2", "example/one#10", "example/one#1")
        self.assertEqual((0, ["SCOPE_NEEDED example/one#10", "SCOPE_NEEDED example/two#5"], ""), (code, lines, err))
        code, lines, err = self.confirm(
            "example/two#5", "example/one#2", "example/one#10", "example/one#1", scope="auto"
        )
        expected = (
            "REVIEW_ARGUMENTS --pull example/one#1 --pull example/one#2 --re-review example/one#10 "
            "--re-review example/two#5 --scope auto"
        )
        self.assertEqual((0, [expected], ""), (code, lines, err))

    def test_a_key_the_last_update_did_not_offer_for_review_is_refused(self) -> None:
        self.configure(overrides={"example/one#4": "on hold"})
        self.recorded(
            {
                "example/one#1": "missing",
                "example/one#2": "current",
                "example/one#3": "incomplete",
                "example/one#4": "stale",
            }
        )
        reason = (
            "names no pull request the last update offered for review, one whose AI review is missing or stale and "
            f"that no status override pins, in {self.record}"
        )
        # A current or incomplete review, one an override pins, and one the last update did not show.
        for key in ("example/one#2", "example/one#3", "Example/One#4", "example/one#9", "other/one#1"):
            with self.subTest(key=key):
                expected = f"FAILED Confirmed pull request {key.lower()} {reason}"
                self.assertEqual((1, [expected], ""), self.confirm("example/one#1", key))
        self.assertEqual(
            (1, ["FAILED Duplicate confirmed pull-request identity: example/one#1"], ""),
            self.confirm("example/one#1", "Example/One#1"),
        )
        self.record.unlink()
        unwritten = (
            f"FAILED Confirmed pull request example/one#1 names no candidate: no update has written {self.record}"
        )
        self.assertEqual((1, [unwritten], ""), self.confirm("example/one#1"))

    def test_a_scope_is_refused_unless_a_confirmed_pull_request_is_stale(self) -> None:
        self.recorded({"example/one#1": "missing", "example/one#2": "stale"})
        self.assertEqual(
            (1, ["FAILED --scope is taken only when a confirmed pull request is stale; leave it out"], ""),
            self.confirm("example/one#1", scope="full"),
        )
        # A scope that is not one review-prs takes, and no confirmed pull request, are usage errors.
        for arguments in (["--confirm", "example/one#2", "--scope", "partial"], []):
            with (
                self.subTest(arguments=arguments),
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as raised,
            ):
                tp.main(["--config", str(self.config_path), "review-arguments", *arguments])
            self.assertEqual(2, raised.exception.code)

    def test_the_skill_names_every_line_the_command_prints(self) -> None:
        # The agent reads only SKILL.md, so a line it does not name is output the agent has to guess at.
        self.recorded({"example/one#1": "missing", "example/one#2": "stale"})
        printed: set[str] = set()
        for scope in (None, "auto"):
            code, lines, err = self.confirm("example/one#1", "example/one#2", scope=scope)
            self.assertEqual((0, ""), (code, err))
            printed |= {line.split()[0] for line in lines}
        self.assertEqual({"REVIEW_ARGUMENTS", "SCOPE_NEEDED"}, printed)
        skill = (SCRIPT_DIRECTORY.parent / "SKILL.md").read_text(encoding="utf-8")
        for word in sorted(printed):
            with self.subTest(line=word):
                self.assertTrue(f"`{word} <" in skill, word)


def test_an_override_line_holding_a_line_break_prints_on_one_line() -> None:
    # An override's key and the configured path are values a user typed or configured.
    folder = "config" + chr(10) + "WROTE elsewhere"
    changes: tuple[Path, dict[str, str | None], dict[str, list[str]]] = (
        Path("/", folder),
        {"o/r#1\u2028SET x": "merged"},
        {},
    )
    output = io.StringIO()
    with mock.patch.object(tp, "change_overrides", return_value=changes), contextlib.redirect_stdout(output):
        assert tp._override(["o/r#1=merged"], [], None) == 0
    assert output.getvalue().splitlines() == [
        "SET o/r#1 SET x merged",
        f"WROTE {Path('/config WROTE elsewhere')}",
    ]
