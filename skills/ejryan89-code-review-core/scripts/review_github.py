"""Pull-request-shaped GitHub reads for the code-review pipeline, over ejryan89-skill-core's GitHub CLI client."""

from __future__ import annotations

import base64
import binascii
import contextlib
import re
import sys
from collections.abc import Iterator, Sequence, Set
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import github_client
import json_writer
from github_client import Clock, GitHubError, GitHubErrorKind, Runner, Sleeper, subprocess_runner
from review_config import ConfigurationError, validate_repository_identity
from review_records import Comment
from review_state import utc_date
from typed_fields import FieldError, FieldReader

PULL_PAGE_SIZE = 100  # the most GitHub's REST API returns per page
# The most commits GitHub lists of one pull request; a pull request with more has the rest left off.
PULL_COMMITS_LISTED = 250
# The most files GitHub lists of one commit; a commit that changes more has the rest left off.
COMMIT_FILES_LISTED = 3000
# The entries GitHub's contents API answers as one object that is not a file, in words: a symbolic link whose target
# is not a file in the repository, and a submodule.
NOT_FILE_ENTRIES = {"symlink": "symbolic link", "submodule": "submodule"}
# GitHub's diff endpoint refuses a pull request whose diff is over one of its limits with HTTP 406, naming the limit,
# as in `the diff exceeded the maximum number of files (300)`.
DIFF_LIMIT = re.compile(r"diff exceeded the maximum number of ((?a:[a-z]+)) \((\d+)\)", re.IGNORECASE)
# Each status GitHub's files endpoint gives a changed file.
FILE_STATUSES = ("added", "removed", "modified", "renamed", "copied", "changed", "unchanged")
# A check run's status and conclusion as GitHub's checks API names them, and an annotation's level. A value outside
# them fails the read, so a run GitHub reports in a way this reader does not know is never read as passing.
CHECK_RUN_STATUSES = ("queued", "in_progress", "completed", "waiting", "requested", "pending")
CHECK_RUN_CONCLUSIONS = (
    "success",
    "failure",
    "neutral",
    "cancelled",
    "skipped",
    "timed_out",
    "action_required",
    "stale",
    "startup_failure",
)
ANNOTATION_LEVELS = ("notice", "warning", "failure")
# The one page of a commit's check runs read: GitHub's largest. Its total_count says how many the page leaves out.
CHECK_RUN_PAGE = 100
# A commit status's state in GitHub's GraphQL API, with the check run status and conclusion it is read as.
COMMIT_STATUS_STATES: dict[str, tuple[str, str | None]] = {
    "SUCCESS": ("completed", "success"),
    "FAILURE": ("completed", "failure"),
    "ERROR": ("completed", "failure"),
    "PENDING": ("pending", None),
    "EXPECTED": ("pending", None),
}
# How a workflow run that ended without a check run is read, by its conclusion: one that failed did so before any job
# ran, whatever word GitHub gives it, and one that needs approval waits for it.
UNRUN_WORKFLOW_ENDS: dict[str, tuple[str, str | None]] = {
    "startup_failure": ("completed", "startup_failure"),
    "failure": ("completed", "startup_failure"),
    "timed_out": ("completed", "startup_failure"),
    "action_required": ("waiting", None),
    "cancelled": ("completed", "cancelled"),
    "stale": ("completed", "stale"),
}
PASSED_CONCLUSIONS = ("success", "neutral", "skipped")


class GitHubFieldError(FieldError, GitHubError):
    """A GitHub response field of the wrong kind: a malformed response."""

    kind_of_error: GitHubErrorKind = "malformed"

    def __init__(self, path: str, expected: str, found: str) -> None:
        super().__init__(path, expected, found)
        # GitHubError's own __init__ comes after FieldError's in the method order, so its attributes are set here.
        self.kind = self.kind_of_error
        self.retryable = False
        self.returncode = None


class NotOneFile(GitHubError):
    """A path GitHub answers as a symbolic link or a submodule rather than one file; `entry` names which, in words."""

    def __init__(self, path: str, entry: str) -> None:
        super().__init__(f"Contents response is not one file: {path} is a {entry}", kind="not_file")
        self.entry = entry


class GitHubInputError(GitHubFieldError):
    """An argument of the wrong kind, given to a read before anything is asked of GitHub."""

    kind_of_error: GitHubErrorKind = "input"


class DiffOverLimit(GitHubError):
    """GitHub's diff endpoint refused a pull request's diff as over one of its limits, which `limit` names, as in
    `300 files`."""

    def __init__(self, limit: str) -> None:
        super().__init__(f"GitHub's diff endpoint refuses a diff over {limit}", kind="diff_limit")
        self.limit = limit


READ = FieldReader(GitHubFieldError)


def read_merge_base_commit(compare: object) -> str:
    """The merge base a decoded answer of GitHub's compare endpoint names: its `merge_base_commit`'s commit id. The one
    reader of that field, raising `GitHubFieldError`, naming the part that is wrong, for an answer that is malformed or
    names none."""
    commit = READ.json_object(
        READ.json_object(compare, "compare").get("merge_base_commit"), "compare.merge_base_commit"
    )
    return READ.hex_digest(commit.get("sha"), "compare.merge_base_commit.sha", 40, 64)


ARGUMENTS = FieldReader(GitHubInputError)


@dataclass(frozen=True)
class PullFiles:
    """The files a pull request changes, as GitHub's files endpoint lists them, and how many GitHub counts, with the
    head they were counted at: the endpoint lists at most 3,000, so a listing shorter than the count is not the whole
    change."""

    files: list[dict[str, Any]]
    changed: int
    head: str

    @property
    def cut(self) -> bool:
        """Whether the listing holds other than the files the pull request changes, as a listing GitHub cut at its
        3,000 does, so it is not the whole change and no caller may read it as one."""
        return len(self.files) != self.changed

    def moved_from(self, head: str) -> bool:
        """Whether the pull request's head, as the listing read it before its pages, is no longer `head`, the commit
        its caller reads the change at, so the listing may describe another commit's change."""
        return self.head != head


def _changed_file(value: Any, path: str) -> dict[str, Any]:
    """One entry of GitHub's files listing: its path and earlier path, status, count of changed lines, count of added
    lines, which GitHub gives even where it leaves the patch out, and None where it gives none, head blob, and patch,
    which GitHub leaves out of a binary file's entry and of one whose diff is too large."""
    entry = READ.json_object(value, path)
    return {
        "filename": READ.repository_path(entry.get("filename"), f"{path}.filename"),
        "previous_filename": READ.optional(
            READ.repository_path, entry.get("previous_filename"), f"{path}.previous_filename"
        ),
        "status": READ.one_of(entry.get("status"), f"{path}.status", FILE_STATUSES),
        "changes": READ.integer(entry.get("changes"), f"{path}.changes", minimum=0),
        "additions": READ.optional(READ.integer, entry.get("additions"), f"{path}.additions", minimum=0),
        "sha": READ.optional(READ.hex_digest, entry.get("sha"), f"{path}.sha", 40, 64),
        "patch": READ.optional(READ.string, entry.get("patch"), f"{path}.patch", empty=True),
    }


INT_PARSE_ALLOWED = {
    "_diff_limit": "GitHub writes the limit its diff endpoint names in the error gh prints",
}


def _diff_limit(error: GitHubError) -> str | None:
    """The limit an HTTP 406 from GitHub's diff endpoint names, as in `300 files`, or None for any other failure."""
    message = str(error)
    match = DIFF_LIMIT.search(message)
    if match is None or "http 406" not in message.casefold():
        return None
    return f"{int(match.group(2))} {match.group(1).lower()}"


@dataclass(frozen=True)
class PullListing:
    """The pull requests a listing found and the number of pages it read."""

    pulls: list[dict[str, Any]]
    pages: int


def _updated_date(value: Any) -> date:
    updated = READ.string(READ.json_object(value, "pull").get("updated_at"), "pull.updated_at")
    try:
        return utc_date(updated)
    except ValueError as exc:
        raise GitHubError("Pull response has no valid update time", kind="malformed") from exc


def _normalize_pull(value: Any) -> dict[str, Any] | None:
    pull = READ.json_object(value, "pull")
    state = READ.one_of(pull.get("state"), "pull.state", ("open", "closed"))
    merged_at = READ.optional(READ.string, pull.get("merged_at"), "pull.merged_at")
    if state == "closed" and merged_at is None:
        return None
    base = READ.json_object(pull.get("base"), "pull.base")
    head = READ.json_object(pull.get("head"), "pull.head")
    try:
        return {
            "number": pull["number"],
            "title": pull["title"],
            "url": pull["html_url"],
            "state": "OPEN" if state == "open" else "MERGED",
            "isDraft": pull["draft"],
            "baseRefName": base["ref"],
            "baseRefOid": base["sha"],
            "headRefOid": head["sha"],
            "headRefName": head["ref"],
            "mergedAt": merged_at,
        }
    except KeyError as exc:
        raise GitHubError("Pull response has an unexpected shape", kind="malformed") from exc


REVIEW_THREADS_QUERY = """
query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      reviewThreads(first: 100, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes {
          isResolved isOutdated path line originalLine
          comments(first: 1) { nodes { body url author { __typename login } } }
        }
      }
    }
  }
}
""".strip()


CLOSING_ISSUES_QUERY = """
query($owner: String!, $name: String!, $number: Int!, $first: Int!) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      closingIssuesReferences(first: $first) {
        totalCount
        nodes { number state title body repository { nameWithOwner } }
      }
    }
  }
}
""".strip()


# What a commit's check runs leave out: its commit statuses, and the check suite of each workflow run, which exists
# even when the workflow failed or waits before any job gave a check run, with how many of its own check runs failed
# and passed. The latest attempt's runs count, as in the listing of check runs.
HEAD_CHECKS_QUERY = """
query($owner: String!, $name: String!, $head: GitObjectID!) {
  repository(owner: $owner, name: $name) {
    object(oid: $head) {
      ... on Commit {
        status { contexts { context state } }
        checkSuites(first: 100) {
          totalCount
          nodes {
            status
            conclusion
            branch { prefix name }
            checkRuns(first: 1, filterBy: {checkType: LATEST}) { totalCount }
            failed: checkRuns(
              first: 1
              filterBy: {checkType: LATEST, conclusions: [FAILURE, TIMED_OUT, ACTION_REQUIRED, STARTUP_FAILURE]}
            ) { totalCount }
            passed: checkRuns(first: 1, filterBy: {checkType: LATEST, conclusions: [SUCCESS, NEUTRAL, SKIPPED]}) {
              totalCount
            }
            workflowRun { runNumber event url workflow { databaseId name } }
          }
        }
      }
    }
  }
}
""".strip()


# The GraphQL errors GitHub reports for a closing issue the viewer may not read, such as one in a private repository:
# the node is then null, and the review counts it without its text rather than failing.
UNREADABLE_NODE_ERRORS = ("FORBIDDEN", "NOT_FOUND")
CLOSING_NODE_PATH = ["repository", "pullRequest", "closingIssuesReferences", "nodes"]

# The two writes the suite makes to GitHub, both to a review the user has not submitted. A pending review is one created
# with no `event`: GitHub keeps it visible to its author alone until they submit it in its own interface, and any
# `event` would approve, request changes, or comment instead. The payload holds a review's comments and the commit they
# are on, and nothing else, so a review created from it is always pending.
PENDING_REVIEW_FIELDS = frozenset({"commit_id", "comments"})
PENDING_COMMENT_FIELDS = frozenset({"path", "line", "side", "body"})
# GitHub's REST endpoint that edits a review comment answers 404 for one in a pending review, so an edit goes through
# GraphQL's mutation, the one GraphQL write, given the comment's node ID.
UPDATE_COMMENT_MUTATION = (
    "mutation($id: ID!, $body: String!) { updatePullRequestReviewComment(input: {pullRequestReviewCommentId: $id, "
    "body: $body}) { pullRequestReviewComment { id } } }"
)
# A GraphQL node ID as GitHub writes one, such as PRRC_kwDOABCD1234: letters, digits, `_`, `-`, and `=`.
NODE_ID = re.compile(r"[A-Za-z0-9_=-]{1,200}")
# The viewer's pending reviews of a pull request, which GitHub shows to their author alone, with each one's ID and
# comments.
PENDING_REVIEWS_QUERY = """
query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      reviews(states: [PENDING], first: 100, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes {
          viewerDidAuthor
          databaseId
          comments(first: 100) { pageInfo { hasNextPage } nodes { id path line originalLine body } }
        }
      }
    }
  }
}
""".strip()


@dataclass(frozen=True)
class PendingComment:
    """A comment of a pending review the viewer authored on pull request `number` of `repository`, as
    `GitHubClient.pending_review_comment` found it on GitHub: its node ID, path, and line, or None for a comment whose
    line is gone.

    A value alone proves nothing: the client that found it records the object itself and its fields, and
    `update_pending_comment` edits only that object, unchanged. A copy, made with `dataclasses.replace`, `copy`, or a
    pickle round trip, one built by hand, one another client found, and one whose fields were changed since are each
    refused before anything is written or sent."""

    repository: str
    number: int
    node_id: str
    path: str
    line: int | None


def pending_review_endpoint(repository: str, number: int) -> str:
    """The REST endpoint a pending review of the pull request is created at, the one `create_pending_review` sends
    to."""
    return f"repos/{validate_repository_identity(repository)}/pulls/{number}/reviews"


def request_text(value: dict[str, Any]) -> str:
    """The text a write's request file holds: `value` as JSON, keys sorted and ASCII only, and a newline. A caller's
    digest of it is a digest of the exact bytes gh sends."""
    return json_writer.dumps(value, sort_keys=True) + "\n"


def pending_review_payload(commit: str, comments: list[dict[str, Any]]) -> dict[str, Any]:
    """The payload of a pending review of `commit` holding `comments`, each a path, a line, and a body, on the side of
    the line the pull request adds; it has no `event`."""
    return {
        "commit_id": commit,
        "comments": [
            {"path": comment["path"], "line": comment["line"], "side": "RIGHT", "body": comment["body"]}
            for comment in comments
        ],
    }


def comment_update_request(node_id: str, body: str) -> dict[str, Any]:
    """The GraphQL request that sets the body of the pending review comment `node_id` to `body`."""
    return {"query": UPDATE_COMMENT_MUTATION, "variables": {"id": node_id, "body": body}}


def write_request(folder: Path, name: str, value: dict[str, Any]) -> Path:
    """`value` written to `name` in `folder` as `request_text` gives it, the one form a request file takes, whether it
    is sent or only shown; the path."""
    path = folder / name
    json_writer.write(path, value, sort_keys=True)
    return path


def _checked_payload(payload: dict[str, Any]) -> None:
    """Refuse, as an `input` GitHubError, a payload that is not a pending review's: one with an `event` or any field
    but the commit and the comments, or a comment of any other shape or side."""
    if "event" in payload:
        raise GitHubError("a pending review is never sent with an event, which would submit it", kind="input")
    if set(payload) != PENDING_REVIEW_FIELDS:
        raise GitHubError(
            f"a pending review's payload holds {sorted(payload)}, not commit_id and comments", kind="input"
        )
    ARGUMENTS.hex_digest(payload["commit_id"], "commit_id", 40, 64)
    comments = ARGUMENTS.array(payload["comments"], "comments", ARGUMENTS.json_object)
    if not comments:
        raise GitHubError("a pending review's payload holds no comment", kind="input")
    for index, comment in enumerate(comments):
        if set(comment) != PENDING_COMMENT_FIELDS or comment["side"] != "RIGHT":
            raise GitHubError(f"comments[{index}] is not a path, a line, a body, and the side RIGHT", kind="input")
        ARGUMENTS.string(comment["path"], f"comments[{index}].path")
        ARGUMENTS.integer(comment["line"], f"comments[{index}].line", minimum=1)
        ARGUMENTS.string(comment["body"], f"comments[{index}].body")


@contextlib.contextmanager
def _answer_to_a_sent_request() -> Iterator[None]:
    """Read the answer to a write that went out: a `malformed` GitHubError inside, an answer GitHub gave that cannot
    be read, fails as one saying the request was sent and may have been applied. Every other error passes unchanged,
    since it either stopped the request or, as an `unknown_outcome`, says so already."""
    try:
        yield
    except GitHubError as error:
        if error.kind != "malformed":
            raise
        raise GitHubError(
            f"the outcome of this request is unknown: it was sent, but GitHub's answer could not be read ({error}); "
            "check the pull request before sending it again",
            kind="malformed",
        ) from error


def _unreadable_closing_issue(error: Any) -> bool:
    """Whether a GraphQL error is GitHub refusing the viewer one closing issue, at its node and no wider: its type is
    one of UNREADABLE_NODE_ERRORS and its path is a node of the closing issues, or a field of one."""
    if not isinstance(error, dict) or error.get("type") not in UNREADABLE_NODE_ERRORS:
        return False
    path = error.get("path")
    return (
        isinstance(path, list)
        and len(path) > len(CLOSING_NODE_PATH)
        and path[: len(CLOSING_NODE_PATH)] == CLOSING_NODE_PATH
        and type(path[len(CLOSING_NODE_PATH)]) is int
    )


def _refused_nodes(answer: Any) -> dict[int, set[Any]]:
    """The fields GitHub refused the viewer, by the closing issue's place in the nodes: for each error that
    `_unreadable_closing_issue` takes whose path runs past the node into one of its fields, that field."""
    errors = answer.get("errors") if isinstance(answer, dict) else None
    refused: dict[int, set[Any]] = {}
    for error in errors or []:
        if _unreadable_closing_issue(error) and len(error["path"]) > len(CLOSING_NODE_PATH) + 1:
            node, field = error["path"][len(CLOSING_NODE_PATH) : len(CLOSING_NODE_PATH) + 2]
            refused.setdefault(node, set()).add(field)
    return refused


# The fields that name a closing issue, which a listed one cannot go without: one GitHub refused the viewer and answered
# null leaves the issue out, still counted, as a reference GitHub no longer resolves is.
IDENTITY_FIELDS = ("repository", "number", "state")


def _withholds_identity(issue: dict[str, Any], refused: Set[Any]) -> bool:
    """Whether GitHub refused the viewer a field naming the issue and answered it null, its repository's name
    included."""
    for field in IDENTITY_FIELDS:
        if field not in refused:
            continue
        value = issue.get(field)
        if field == "repository" and isinstance(value, dict):
            value = value.get("nameWithOwner")
        if value is None:
            return True
    return False


def _closing_issue(value: Any, path: str, *, refused: Set[Any] = frozenset()) -> dict[str, Any] | None:
    """One closing issue as a review keeps it, or None for a reference GitHub no longer resolves for the viewer, or for
    one it answered without a field naming the issue, which it `refused` the viewer. One any other field of which
    GitHub refused keeps its repository, number, and state, and is marked `unreadable`, its title and body empty, never
    read as a title or a body its author left empty."""
    if value is None:
        return None
    issue = READ.json_object(value, path)
    if _withholds_identity(issue, refused):
        return None
    if refused:
        issue = {**issue, "title": "", "body": ""}
    owner = READ.json_object(issue.get("repository"), f"{path}.repository")
    name = READ.string(owner.get("nameWithOwner"), f"{path}.repository.nameWithOwner")
    try:
        # A prompt names the issue by its repository, so it must be the owner/repo form a configured one is.
        repository = validate_repository_identity(name)
    except ConfigurationError as exc:
        raise GitHubError(f"{path}.repository.nameWithOwner is not a repository: {exc}", kind="malformed") from exc
    return {
        "repository": repository,
        "number": READ.integer(issue.get("number"), f"{path}.number", minimum=1),
        "state": READ.one_of(issue.get("state"), f"{path}.state", ("OPEN", "CLOSED")),
        "title": READ.string(issue.get("title"), f"{path}.title", empty=True),
        "body": READ.optional(READ.string, issue.get("body"), f"{path}.body", empty=True) or "",
        **({"unreadable": True} if refused else {}),
    }


class GitHubClient:
    """The pull request reads the pipeline and the tracker make, through ejryan89-skill-core's GitHub CLI client.

    That client replaces each byte that is not UTF-8 with U+FFFD, because every caller writes, fingerprints, or
    prints what it gets, and waits out rate limits with the one backoff policy every skill shares.
    """

    def __init__(
        self, runner: Runner = subprocess_runner, *, sleeper: Sleeper | None = None, clock: Clock | None = None
    ) -> None:
        self.github = github_client.GitHubClient(runner, sleeper=sleeper, clock=clock)
        # Each comment pending_review_comment returned, the object itself and its fields as found: the only comments
        # update_pending_comment edits, and what it sends, read from here rather than from the object it is given.
        self._found_comments: list[tuple[PendingComment, tuple[Any, ...]]] = []

    @property
    def call_count(self) -> int:
        """The gh commands this client has run, retries included."""
        return self.github.call_count

    def api_json(self, endpoint: str, *, paginate: bool = False, allow_absent: bool = False) -> Any:
        arguments = ["api"]
        if paginate:
            arguments.extend(["--paginate", "--slurp"])
        arguments.append(endpoint)
        try:
            return self.github.json(arguments)
        except GitHubError as exc:
            if allow_absent and exc.kind == "not_found":
                return None
            raise

    def authenticated_login(self) -> str:
        """The login of the account GitHub CLI is authenticated as."""
        return READ.string(READ.json_object(self.api_json("user"), "user").get("login"), "user.login")

    def graphql_nodes(
        self, query: str, variables: dict[str, str | int], connection: Sequence[str]
    ) -> list[dict[str, Any]]:
        """Every node of one paginated GraphQL connection, or an error; never a partial list.

        The query must declare `$after: String` and select `pageInfo { hasNextPage endCursor }` and
        `nodes` on the connection found by following `connection` from `data`. GraphQL errors, a
        missing connection, a malformed page, and a cursor that does not advance all fail. Integer
        variables are sent typed (`-F`), so they can fill `Int` parameters; strings are sent raw (`-f`).
        """
        nodes: list[dict[str, Any]] = []
        cursor: str | None = None
        seen: set[str] = set()
        while True:
            arguments = ["api", "graphql", "-f", f"query={query}"]
            for key, value in variables.items():
                flag = "-F" if isinstance(value, int) and not isinstance(value, bool) else "-f"
                arguments.extend([flag, f"{key}={value}"])
            if cursor is not None:
                arguments.extend(["-f", f"after={cursor}"])
            path = "graphql response.data"
            page: Any = READ.json_object(self.github.json(arguments, graphql=True), "graphql response").get("data")
            for key in connection:
                page = READ.json_object(page, path).get(key)
                path = f"{path}.{key}"
                if page is None:
                    raise GitHubError(f"GraphQL {'.'.join(connection)} was not found", kind="not_found")
            page = READ.json_object(page, path)
            nodes.extend(READ.array(page.get("nodes"), f"{path}.nodes", READ.json_object))
            info = READ.json_object(page.get("pageInfo"), f"{path}.pageInfo")
            if not READ.boolean(info.get("hasNextPage"), f"{path}.pageInfo.hasNextPage"):
                return nodes
            cursor = READ.string(info.get("endCursor"), f"{path}.pageInfo.endCursor")
            if cursor in seen:
                raise GitHubError("GraphQL pagination did not advance", kind="malformed")
            seen.add(cursor)

    def api_text(self, endpoint: str, *, accept: str) -> tuple[str, int]:
        """The response as text, and how many of its bytes were not UTF-8 and became U+FFFD."""
        result = self.github.run(["api", "-H", f"Accept: {accept}", endpoint])
        return result.stdout, result.replaced

    def get_pull_diff(self, repository: str, number: int) -> tuple[str, int]:
        """The pull request's unified diff as GitHub computes it against the merge base, and how many undecodable
        bytes in it became U+FFFD."""
        repository = validate_repository_identity(repository)
        ARGUMENTS.integer(number, "pull number", minimum=1)
        try:
            return self.api_text(f"repos/{repository}/pulls/{number}", accept="application/vnd.github.diff")
        except GitHubError as exc:
            limit = _diff_limit(exc)
            if limit is None:
                raise
            raise DiffOverLimit(limit) from exc

    def list_pull_files(self, repository: str, number: int) -> PullFiles:
        """Every file the pull request changes, through every page of GitHub's files endpoint, and how many it changes
        as the pull request counts them, read before the pages with its head, so a caller that finds the head unmoved
        after the pages knows they list that head's change."""
        repository = validate_repository_identity(repository)
        ARGUMENTS.integer(number, "pull number", minimum=1)
        pull = READ.json_object(self.api_json(f"repos/{repository}/pulls/{number}"), "pull")
        changed = READ.integer(pull.get("changed_files"), "pull.changed_files", minimum=0)
        head = READ.hex_digest(READ.json_object(pull.get("head"), "pull.head").get("sha"), "pull.head.sha", 40, 64)
        pages = self.api_json(f"repos/{repository}/pulls/{number}/files?per_page={PULL_PAGE_SIZE}", paginate=True)
        listed = READ.array(pages, "file pages", lambda page, path: READ.array(page, path))
        entries = [entry for page in listed for entry in page]
        files = [_changed_file(entry, f"files[{index}]") for index, entry in enumerate(entries)]
        return PullFiles(files, changed, head)

    def get_merge_base(self, repository: str, base: str, head: str) -> str:
        """The commit GitHub diffs a pull request's head against: the merge base of its base and head commits."""
        repository = validate_repository_identity(repository)
        ARGUMENTS.hex_digest(base, "base commit", 40, 64)
        ARGUMENTS.hex_digest(head, "head commit", 40, 64)
        return read_merge_base_commit(self.api_json(f"repos/{repository}/compare/{base}...{head}?per_page=1"))

    def list_pull_commit_ids(self, repository: str, number: int) -> tuple[dict[str, bool], bool]:
        """The pull request's own commits, each with whether it is a merge, and whether GitHub listed them all: it lists
        at most PULL_COMMITS_LISTED, so a list that long may be cut, and a pull request holds at least one commit, so an
        answer with no page, or with a page that lists none, is not whole either."""
        repository = validate_repository_identity(repository)
        ARGUMENTS.integer(number, "pull number", minimum=1)
        pages = self.api_json(f"repos/{repository}/pulls/{number}/commits?per_page={PULL_PAGE_SIZE}", paginate=True)
        listed = READ.array(pages, "pages", lambda page, path: READ.array(page, path, READ.json_object))
        commits = {
            READ.hex_digest(commit.get("sha"), f"pages[{index}][{place}].sha", 40, 64): len(
                READ.array(commit.get("parents"), f"pages[{index}][{place}].parents", READ.json_object)
            )
            > 1
            for index, page in enumerate(listed)
            for place, commit in enumerate(page)
        }
        whole = bool(listed) and all(listed) and sum(len(page) for page in listed) < PULL_COMMITS_LISTED
        return commits, whole

    def list_path_commit_ids(self, repository: str, head: str, path: str) -> tuple[list[str], bool]:
        """The commits the head reaches that touched `path`, newest first, from GitHub's first page of them, and whether
        that page holds them all: a full page may be cut."""
        repository = validate_repository_identity(repository)
        ARGUMENTS.hex_digest(head, "head commit", 40, 64)
        answer = self.api_json(
            f"repos/{repository}/commits?sha={head}&path={quote(path, safe='/')}&per_page={PULL_PAGE_SIZE}"
        )
        commits = READ.array(answer, "commits", READ.json_object)
        ids = [
            READ.hex_digest(commit.get("sha"), f"commits[{index}].sha", 40, 64) for index, commit in enumerate(commits)
        ]
        return ids, len(ids) < PULL_PAGE_SIZE

    def removed_paths(self, repository: str, commit: str) -> set[str]:
        """The paths `commit` deletes, from every page of its files: a removed file's, and a renamed file's old path, as
        git reads a rename without rename detection. A list that may not be whole, with a page that holds no files, no
        page, or GitHub's COMMIT_FILES_LISTED files, is refused, never read as nothing deleted."""
        repository = validate_repository_identity(repository)
        ARGUMENTS.hex_digest(commit, "commit", 40, 64)
        pages = READ.array(
            self.api_json(f"repos/{repository}/commits/{commit}?per_page={PULL_PAGE_SIZE}", paginate=True),
            "pages",
            READ.json_object,
        )
        if not pages:
            raise GitHubError(f"GitHub answered with no page of commit {commit}'s files", kind="malformed")
        removed: set[str] = set()
        listed = 0
        for index, page in enumerate(pages):
            for place, entry in enumerate(READ.array(page.get("files"), f"pages[{index}].files", READ.json_object)):
                listed += 1
                where = f"pages[{index}].files[{place}]"
                path = READ.repository_path(entry.get("filename"), f"{where}.filename")
                status = READ.string(entry.get("status"), f"{where}.status")
                if status == "removed":
                    removed.add(path)
                elif status == "renamed":
                    removed.add(READ.repository_path(entry.get("previous_filename"), f"{where}.previous_filename"))
        if listed >= COMMIT_FILES_LISTED:
            raise GitHubError(
                f"GitHub lists at most {COMMIT_FILES_LISTED} files of a commit, so commit {commit}'s list of "
                f"{listed} may be cut",
                kind="incomplete",
            )
        return removed

    def get_file_blob(self, repository: str, commit: str, path: str, *, maximum: int) -> tuple[str, bytes | None]:
        """The blob id of the file at `path` in `commit`, and its bytes, or None for a file over `maximum` bytes, whose
        content is never fetched. NotOneFile names a path GitHub answers as a symbolic link or a submodule."""
        repository = validate_repository_identity(repository)
        ARGUMENTS.hex_digest(commit, "commit", 40, 64)
        entry = READ.json_object(
            self.api_json(f"repos/{repository}/contents/{quote(path, safe='/')}?ref={commit}"), "contents"
        )
        entry_type = entry.get("type")
        if entry_type != "file":
            if isinstance(entry_type, str) and entry_type in NOT_FILE_ENTRIES:
                raise NotOneFile(path, NOT_FILE_ENTRIES[entry_type])
            raise GitHubError("Contents response is not one file", kind="malformed")
        sha = READ.hex_digest(entry.get("sha"), "contents.sha", 40, 64)
        if READ.integer(entry.get("size"), "contents.size", minimum=0) > maximum:
            return sha, None
        blob = READ.json_object(self.api_json(f"repos/{repository}/git/blobs/{sha}"), "blob")
        if blob.get("encoding") != "base64":
            raise GitHubError("Blob response has an unexpected shape", kind="malformed")
        content = READ.string(blob.get("content"), "blob.content", empty=True)
        try:
            return sha, base64.b64decode(content)
        except (binascii.Error, ValueError) as exc:
            raise GitHubError("Blob response is not base64", kind="malformed") from exc

    def list_open_review_threads(self, repository: str, number: int) -> list[Comment]:
        """Unresolved review threads a person started, as C1, C2, ... in thread order.

        Each is the thread's first comment: the request a reviewer must give a disposition for. Resolved
        threads were already handled, and threads started by a bot (including AI reviewers) are not a
        person's request. A deleted account counts as a person.
        """
        repository = validate_repository_identity(repository)
        ARGUMENTS.integer(number, "pull number", minimum=1)
        owner, name = repository.split("/", 1)
        threads = self.graphql_nodes(
            REVIEW_THREADS_QUERY,
            {"owner": owner, "name": name, "number": number},
            ("repository", "pullRequest", "reviewThreads"),
        )
        comments: list[Comment] = []
        for index, thread in enumerate(threads):
            comment = _open_thread_comment(thread, f"review threads[{index}]")
            if comment is not None:
                comments.append(
                    {
                        "id": f"C{len(comments) + 1}",
                        "author": comment["author"],
                        "path": comment["path"],
                        "line": comment["line"],
                        "outdated": comment["outdated"],
                        "body": comment["body"],
                        "url": comment["url"],
                    }
                )
        return comments

    def list_closing_issues(self, repository: str, number: int, *, first: int) -> tuple[list[dict[str, Any]], int]:
        """The first `first` issues GitHub links as closing the pull request, each its `repository`, `number`, `state`,
        `title`, and `body`, and how many it links in all. A reference the viewer can no longer resolve, such as a
        deleted issue or one in a repository it cannot read, is left out, though `totalCount` still counts it."""
        repository = validate_repository_identity(repository)
        ARGUMENTS.integer(number, "pull number", minimum=1)
        ARGUMENTS.integer(first, "closing issues", minimum=1)
        owner, name = repository.split("/", 1)
        arguments = ["api", "graphql", "-f", f"query={CLOSING_ISSUES_QUERY}", "-f", f"owner={owner}", "-f"]
        arguments.extend([f"name={name}", "-F", f"number={number}", "-F", f"first={first}"])
        path = "graphql response.data"
        answer = self.github.partial_graphql(arguments, _unreadable_closing_issue)
        page: Any = READ.json_object(answer, "graphql response").get("data")
        for key in ("repository", "pullRequest", "closingIssuesReferences"):
            page = READ.json_object(page, path).get(key)
            path = f"{path}.{key}"
            if page is None:
                raise GitHubError(f"GraphQL {path} was not found", kind="not_found")
        connection = READ.json_object(page, path)
        listed = READ.array(connection.get("nodes"), f"{path}.nodes", maximum=first)
        refused = _refused_nodes(answer)
        nodes = [
            _closing_issue(node, f"{path}.nodes[{index}]", refused=refused.get(index, frozenset()))
            for index, node in enumerate(listed)
        ]
        total = READ.integer(connection.get("totalCount"), f"{path}.totalCount", minimum=0)
        return [issue for issue in nodes if issue is not None], total

    def list_check_runs(self, repository: str, head: str) -> tuple[list[dict[str, Any]], int]:
        """The first CHECK_RUN_PAGE check runs of a commit, GitHub's latest run of each check, and how many it has in
        all: each run's `id`, `name`, `status`, `conclusion` (None until it completes), `url`, its output's `title`
        and `summary` (empty when it gives none), and how many `annotations` it has."""
        repository = validate_repository_identity(repository)
        ARGUMENTS.hex_digest(head, "head commit", 40, 64)
        return read_check_runs(self.api_json(f"repos/{repository}/commits/{head}/check-runs?per_page={CHECK_RUN_PAGE}"))

    def list_checks_without_runs(self, repository: str, head: str) -> tuple[list[dict[str, Any]], int]:
        """The checks of a commit its check runs leave out, each in the shape `list_check_runs` gives with an `id` of
        None and its `kind`: each commit `status`, then each `workflow` whose newest run for an event on a branch or
        tag did not succeed, where none of its own check runs says so. Also how many statuses and check suites past
        the first CHECK_RUN_PAGE of each were not read. The suite of an app that started no workflow is no check:
        GitHub opens one for every installed app, and most never report."""
        repository = validate_repository_identity(repository)
        ARGUMENTS.hex_digest(head, "head commit", 40, 64)
        owner, name = repository.split("/", 1)
        arguments = ["api", "graphql", "-f", f"query={HEAD_CHECKS_QUERY}"]
        arguments.extend(["-f", f"owner={owner}", "-f", f"name={name}", "-f", f"head={head}"])
        path = "graphql response.data"
        commit: Any = READ.json_object(self.github.json(arguments, graphql=True), "graphql response").get("data")
        for key in ("repository", "object"):
            commit = READ.json_object(commit, path).get(key)
            path = f"{path}.{key}"
            if commit is None:
                raise GitHubError(f"GraphQL {path} was not found", kind="not_found")
        commit = READ.json_object(commit, path)
        status = READ.optional(READ.json_object, commit.get("status"), f"{path}.status") or {"contexts": []}
        contexts = READ.array(status.get("contexts"), f"{path}.status.contexts", _commit_status)
        connection = READ.json_object(commit.get("checkSuites"), f"{path}.checkSuites")
        total = READ.integer(connection.get("totalCount"), f"{path}.checkSuites.totalCount", minimum=0)
        nodes = f"{path}.checkSuites.nodes"
        suites = READ.array(connection.get("nodes"), nodes, _workflow_suite, maximum=CHECK_RUN_PAGE)
        unread = max(total - len(suites), 0) + max(len(contexts) - CHECK_RUN_PAGE, 0)
        return [*contexts[:CHECK_RUN_PAGE], *_unrun_workflows(suites)], unread

    def list_check_annotations(self, repository: str, run: int, *, first: int) -> list[dict[str, Any]]:
        """The first `first` annotations of a check run: each one's `path`, `line`, `level`, `title` (empty when it
        gives none), and `message`."""
        repository = validate_repository_identity(repository)
        ARGUMENTS.integer(run, "check run", minimum=1)
        ARGUMENTS.integer(first, "annotations", minimum=1, maximum=CHECK_RUN_PAGE)
        return read_annotations(
            self.api_json(f"repos/{repository}/check-runs/{run}/annotations?per_page={first}"), first
        )

    def list_pulls(self, repository: str, *, state: str) -> PullListing:
        """Every pull request in `state`, through every page; closed pull requests that were not merged are dropped."""
        repository = validate_repository_identity(repository)
        ARGUMENTS.one_of(state, "pull state", ("open", "closed", "all"))
        pages = self.api_json(f"repos/{repository}/pulls?state={state}&per_page={PULL_PAGE_SIZE}", paginate=True)
        listed = READ.array(pages, "pull pages", lambda page, path: READ.array(page, path))
        pulls = [_normalize_pull(pull) for page in listed for pull in page]
        return PullListing([pull for pull in pulls if pull is not None], len(listed))

    def list_closed_pulls_since(self, repository: str, since: date) -> PullListing:
        """The merged pull requests updated on or after `since`, most recently updated first, and possibly some older.

        Pages are read sorted by update time until one ends with a pull request updated before `since`, or is short.
        Merging updates a pull request, so every one merged on or after `since` is on a page read. A walk of several
        pages reads the first page again at the end, because a pull request updated during the walk moves to it, and
        a pull request seen twice is kept once, as first seen.
        """
        repository = validate_repository_identity(repository)
        endpoint = f"repos/{repository}/pulls?state=closed&sort=updated&direction=desc&per_page={PULL_PAGE_SIZE}"
        raw: list[Any] = []
        pages = 0
        while True:
            pages += 1
            page = self._closed_page(endpoint, pages)
            raw.extend(page)
            if len(page) < PULL_PAGE_SIZE or _updated_date(page[-1]) < since:
                break
        if pages > 1:
            raw.extend(self._closed_page(endpoint, 1))
            pages += 1
        pulls: dict[int, dict[str, Any]] = {}
        for value in raw:
            pull = _normalize_pull(value)
            if pull is not None:
                pulls.setdefault(pull["number"], pull)
        return PullListing(list(pulls.values()), pages)

    def _closed_page(self, endpoint: str, page: int) -> list[Any]:
        return READ.array(self.api_json(f"{endpoint}&page={page}"), "pull page")

    def get_pull(self, repository: str, number: int) -> dict[str, Any]:
        repository = validate_repository_identity(repository)
        ARGUMENTS.integer(number, "pull number", minimum=1)
        value = self.api_json(f"repos/{repository}/pulls/{number}")
        pull = _normalize_pull(value)
        if pull is None:
            raise GitHubError("Pull request is closed without being merged", kind="ineligible")
        # Only the pull request a review reads carries its description: a listing's pulls are kept in the batch file,
        # where an author's text has no place.
        body = READ.optional(READ.string, value.get("body"), "pull.body", empty=True)
        return {**pull, "body": body or ""}

    def create_pending_review(
        self, repository: str, number: int, payload: dict[str, Any], folder: Path
    ) -> tuple[int, str, Path]:
        """Create a pending review of the pull request from `payload`, which `pending_review_payload` builds, and
        return its ID, its address, and the request file written in `folder`.

        This and `update_pending_comment` are the client's only writes. The payload is written to a file as
        `request_text` gives it and sent with `--input`, never as fields, to the one endpoint the repository and
        number name, by POST, once: it is never retried, so a failure whose outcome GitHub did not give is an
        `unknown_outcome` to check before running it again. A payload with an `event` or of any other shape is refused
        before anything is written or sent, an answer whose state is not PENDING fails naming the state, and one
        that cannot be read fails saying the request was sent.
        """
        repository = validate_repository_identity(repository)
        ARGUMENTS.integer(number, "pull number", minimum=1)
        _checked_payload(payload)
        request = write_request(folder, "review.json", payload)
        endpoint = pending_review_endpoint(repository, number)
        with _answer_to_a_sent_request():
            answer = READ.json_object(
                self.github.json(["api", "--method", "POST", endpoint, "--input", str(request)], retry=False), "review"
            )
            state = READ.string(answer.get("state"), "review.state")
            identifier = READ.integer(answer.get("id"), "review.id", minimum=1)
            address = READ.string(answer.get("html_url"), "review.html_url")
        if state != "PENDING":
            raise GitHubError(
                f"GitHub answered with a review in state {state}, not PENDING; open the pull request to see it",
                kind="malformed",
            )
        return identifier, address, request

    def pending_review_comment(self, repository: str, number: int, node_id: str) -> PendingComment:
        """Comment `node_id` of a pending review the viewer authored on the pull request, with its path and line, or
        an `input` GitHubError when no such review holds it. A node ID that is not a `str` itself, or of any other
        form, is refused before anything is asked, and the comment returned holds the node ID GitHub listed, never the
        caller's value. A pending review whose comments run past the first hundred, without this one among them, is
        refused rather than paged. An answer that lists a comment ID that is no node ID, or one ID twice, among the
        viewer's pending reviews' comments is refused as `malformed`, so no comment is found from it."""
        repository = validate_repository_identity(repository)
        ARGUMENTS.integer(number, "pull number", minimum=1)
        if type(node_id) is not str:
            raise GitHubError(f"a node ID is a str, not a {type(node_id).__name__}", kind="input")
        if not NODE_ID.fullmatch(node_id):
            raise GitHubError(f"{node_id!r} is not a GraphQL node ID", kind="input")
        owner, name = repository.split("/", 1)
        reviews = self.graphql_nodes(
            PENDING_REVIEWS_QUERY,
            {"owner": owner, "name": name, "number": number},
            ("repository", "pullRequest", "reviews"),
        )
        cut = False
        listed_ids: set[str] = set()
        pending: PendingComment | None = None
        for index, review in enumerate(reviews):
            path = f"pending reviews[{index}]"
            if not READ.boolean(review.get("viewerDidAuthor"), f"{path}.viewerDidAuthor"):
                continue
            comments = READ.json_object(review.get("comments"), f"{path}.comments")
            info = READ.json_object(comments.get("pageInfo"), f"{path}.comments.pageInfo")
            cut = cut or READ.boolean(info.get("hasNextPage"), f"{path}.comments.pageInfo.hasNextPage")
            for place, comment in enumerate(READ.array(comments.get("nodes"), f"{path}.comments.nodes")):
                item = READ.json_object(comment, f"{path}.comments.nodes[{place}]")
                listed = _listed_node_id(item, f"{path}.comments.nodes[{place}]", listed_ids)
                if listed == node_id:
                    line = item.get("line") if item.get("line") is not None else item.get("originalLine")
                    found = READ.optional(READ.integer, line, f"{path}.comments.nodes[{place}].line", minimum=1)
                    where = READ.string(item.get("path"), f"{path}.comments.nodes[{place}].path")
                    pending = PendingComment(repository, number, listed, where, found)
        if pending is not None:
            self._found_comments.append((pending, _fields(pending)))
            return pending
        more = "; your pending review has more than 100 comments, which are not read past the first" if cut else ""
        raise GitHubError(
            f"{node_id} is not a comment of your pending review of {repository}#{number}{more}", kind="input"
        )

    def posted_review_comments(self, repository: str, number: int, review: int) -> list[dict[str, Any]]:
        """Each comment of pending review `review`, which the viewer authored on the pull request, as GitHub holds it
        now: its `node_id`, `path`, `line` (None for a comment whose line is gone), and `body`. A GitHubError when no
        pending review of the viewer's has that ID, or, as `malformed`, when more than one does, when the comments of
        any pending review of the viewer's run past the first hundred, which are not paged, or when the comments of
        the viewer's pending reviews list an ID that is no node ID, or one ID twice, so each node ID returned is that
        comment's alone."""
        repository = validate_repository_identity(repository)
        ARGUMENTS.integer(number, "pull number", minimum=1)
        ARGUMENTS.integer(review, "review", minimum=1)
        owner, name = repository.split("/", 1)
        reviews = self.graphql_nodes(
            PENDING_REVIEWS_QUERY,
            {"owner": owner, "name": name, "number": number},
            ("repository", "pullRequest", "reviews"),
        )
        listed_ids: set[str] = set()
        held: list[dict[str, Any]] | None = None
        for index, node in enumerate(reviews):
            path = f"pending reviews[{index}]"
            if not READ.boolean(node.get("viewerDidAuthor"), f"{path}.viewerDidAuthor"):
                continue
            identifier = READ.integer(node.get("databaseId"), f"{path}.databaseId", minimum=1)
            if identifier == review and held is not None:
                raise GitHubError(
                    f"{path}.databaseId {review} is listed for more than one pending review of yours", kind="malformed"
                )
            comments = _whole_review_comments(node, path, identifier, listed_ids)
            if identifier == review:
                held = comments
        if held is None:
            raise GitHubError(f"no pending review {review} of yours is on {repository}#{number}", kind="not_found")
        return held

    def update_pending_comment(self, comment: PendingComment, body: str, folder: Path) -> Path:
        """Set the body of `comment` through GraphQL's `updatePullRequestReviewComment`, the one mutation this client
        sends, and return the request file written in `folder`.

        It edits only a comment this client's `pending_review_comment` found in the viewer's pending review: the very
        object it returned, of that class alone, with each field of the same type and value it had when found, and it
        sends the node ID the client recorded then, never one read from `comment` again. Anything else, a node ID, a
        copy, a value built by hand or found by another client, the found object changed since, or one whose class
        was changed, is refused as `input` before the request file is written or anything is sent. Code that rewrites
        the client's private record, or runs gh itself, is outside what this guards. The request is written as
        `request_text` gives `comment_update_request`, sent with `--input`, once and never retried, and an answer that
        names another comment, or cannot be read, fails saying what GitHub answered or that the request was sent."""
        if not isinstance(comment, PendingComment):
            raise GitHubError("an edit takes a comment pending_review_comment found, not a node ID", kind="input")
        node_id = self._found_node_id(comment)
        ARGUMENTS.string(body, "body")
        request = write_request(folder, "edit.json", comment_update_request(node_id, body))
        with _answer_to_a_sent_request():
            answer = READ.json_object(
                self.github.json(["api", "graphql", "--input", str(request)], retry=False, graphql=True),
                "graphql response",
            )
            data = READ.json_object(answer.get("data"), "graphql response.data")
            update = READ.json_object(
                data.get("updatePullRequestReviewComment"), "graphql response.data.updatePullRequestReviewComment"
            )
            answered = READ.json_object(update.get("pullRequestReviewComment"), "pullRequestReviewComment")
            edited = READ.string(answered.get("id"), "pullRequestReviewComment.id")
        if edited != node_id:
            raise GitHubError(f"GitHub answered with comment {edited}, not {node_id}", kind="malformed")
        return request

    def _found_node_id(self, comment: PendingComment) -> str:
        """The node ID this client recorded when its `pending_review_comment` returned `comment`, unchanged since; an
        `input` GitHubError for any other comment."""
        if type(comment) is PendingComment:
            for found, fields in self._found_comments:
                if found is comment and _same_values(_fields(comment), fields):
                    node_id: str = fields[_NODE_ID]
                    return node_id
        raise GitHubError(
            "an edit takes only the comment this client's pending_review_comment found, unchanged; look the comment "
            "up again and edit what it returns",
            kind="input",
        )


def _whole_review_comments(node: dict[str, Any], path: str, review: int, listed: set[str]) -> list[dict[str, Any]]:
    """Each comment of pending review `review`, the `node` at `path` of a pending reviews answer: its `node_id`, read
    by `_listed_node_id` with `listed`, `path`, `line` (None for a comment whose line is gone), and `body`. A
    `malformed` GitHubError when its comments run past the first hundred, which are not paged."""
    comments = READ.json_object(node.get("comments"), f"{path}.comments")
    info = READ.json_object(comments.get("pageInfo"), f"{path}.comments.pageInfo")
    if READ.boolean(info.get("hasNextPage"), f"{path}.comments.pageInfo.hasNextPage"):
        raise GitHubError(
            f"pending review {review} has more than 100 comments, which are not read past the first", kind="malformed"
        )
    held = []
    for place, comment in enumerate(READ.array(comments.get("nodes"), f"{path}.comments.nodes")):
        where = f"{path}.comments.nodes[{place}]"
        item = READ.json_object(comment, where)
        held.append(
            {
                "node_id": _listed_node_id(item, where, listed),
                "path": READ.string(item.get("path"), f"{where}.path"),
                "line": READ.optional(READ.integer, item.get("line"), f"{where}.line", minimum=1),
                "body": READ.string(item.get("body"), f"{where}.body", empty=True),
            }
        )
    return held


def _listed_node_id(item: dict[str, Any], where: str, listed: set[str]) -> str:
    """The `id` of comment `item` at `where` of a pending reviews answer, taken only as GitHub writes a node ID, which
    `NODE_ID` fully matches, and only when `listed`, the IDs the answer listed before it, does not hold it, which it
    then does. A `malformed` GitHubError otherwise: GitHub's node IDs are unique, so an answer repeating one
    contradicts itself, and no comment is named from it."""
    node_id = READ.string(item.get("id"), f"{where}.id")
    if not NODE_ID.fullmatch(node_id):
        raise READ.fail(f"{where}.id", "a GraphQL node ID", repr(node_id))
    if node_id in listed:
        raise GitHubError(f"{where}.id {node_id} is listed twice in the pending reviews answer", kind="malformed")
    listed.add(node_id)
    return node_id


# Where a PendingComment's node ID sits in what `_fields` returns.
_NODE_ID = 2


def _fields(comment: PendingComment) -> tuple[Any, ...]:
    """Each field of `comment`, in declaration order. Read only once `comment`'s class is `PendingComment` itself, so
    each read is the value the object holds, never a property a subclass put in its place."""
    return (comment.repository, comment.number, comment.node_id, comment.path, comment.line)


def _same_values(now: tuple[Any, ...], found: tuple[Any, ...]) -> bool:
    """Whether each value of `now` is of the very type, and equal to, the value `found` holds in its place. The type is
    compared first, so a value of another class, such as a str whose equality is its own, is never asked."""
    return len(now) == len(found) and all(
        type(value) is type(recorded) and recorded == value for value, recorded in zip(now, found, strict=True)
    )


def read_check_runs(value: Any) -> tuple[list[dict[str, Any]], int]:
    """One page of GitHub's check runs of a commit, as `GitHubClient.list_check_runs` gives it, and the total it
    counts. A run of a shape this reader does not know fails the read as malformed."""
    page = READ.json_object(value, "check runs")
    total = READ.integer(page.get("total_count"), "check runs.total_count", minimum=0)
    return READ.array(page.get("check_runs"), "check runs.check_runs", _check_run, maximum=CHECK_RUN_PAGE), total


def read_annotations(value: Any, maximum: int) -> list[dict[str, Any]]:
    """One page of a check run's annotations, at most `maximum`, as `GitHubClient.list_check_annotations` gives
    them."""
    return READ.array(value, "annotations", _annotation, maximum=maximum)


def _check_run(value: Any, path: str) -> dict[str, Any]:
    """One check run of GitHub's listing, as `list_check_runs` gives it."""
    run = READ.json_object(value, path)
    output = READ.optional(READ.json_object, run.get("output"), f"{path}.output") or {}
    return {
        "id": READ.integer(run.get("id"), f"{path}.id", minimum=1),
        "name": READ.string(run.get("name"), f"{path}.name"),
        "status": READ.one_of(run.get("status"), f"{path}.status", CHECK_RUN_STATUSES),
        "conclusion": READ.optional(READ.one_of, run.get("conclusion"), f"{path}.conclusion", CHECK_RUN_CONCLUSIONS),
        "url": READ.optional(READ.string, run.get("html_url"), f"{path}.html_url"),
        "title": READ.optional(READ.string, output.get("title"), f"{path}.output.title", empty=True) or "",
        "summary": READ.optional(READ.string, output.get("summary"), f"{path}.output.summary", empty=True) or "",
        "annotations": READ.optional(
            READ.integer, output.get("annotations_count"), f"{path}.output.annotations_count", minimum=0
        )
        or 0,
    }


def _without_run(kind: str, name: str, state: tuple[str, str | None], url: str | None, title: str) -> dict[str, Any]:
    """A check no check run shows, as `list_checks_without_runs` gives it."""
    status, conclusion = state
    named = {"id": None, "kind": kind, "name": name, "status": status, "conclusion": conclusion, "url": url}
    return {**named, "title": title, "summary": "", "annotations": 0}


def _commit_status(value: Any, path: str) -> dict[str, Any]:
    """One commit status of GitHub's GraphQL answer, as `list_checks_without_runs` gives it, without its address,
    which whoever posts the status chooses."""
    status = READ.json_object(value, path)
    return _without_run(
        "status",
        READ.string(status.get("context"), f"{path}.context"),
        COMMIT_STATUS_STATES[READ.one_of(status.get("state"), f"{path}.state", tuple(COMMIT_STATUS_STATES))],
        None,
        "A commit status, whose description is not read",
    )


@dataclass(frozen=True)
class _WorkflowSuite:
    """The check suite of a workflow run: the workflow's name, what the run is a run of (the workflow's ID, the event,
    and the branch or tag, empty when GitHub names none), its number, and `check`, the check it is when it did not
    succeed and none of its own check runs says so, or None."""

    name: str
    runs_of: tuple[int, str, str]
    number: int
    check: dict[str, Any] | None


def _workflow_suite(value: Any, path: str) -> _WorkflowSuite | None:
    """One check suite of GitHub's GraphQL answer, or None for an app's that started no workflow."""
    suite = READ.json_object(value, path)
    status = READ.one_of(suite.get("status"), f"{path}.status", _graphql_names(CHECK_RUN_STATUSES)).lower()
    ended = READ.optional(
        READ.one_of, suite.get("conclusion"), f"{path}.conclusion", _graphql_names(CHECK_RUN_CONCLUSIONS)
    )
    ran, failed, passed = (
        READ.integer(
            READ.json_object(suite.get(key), f"{path}.{key}").get("totalCount"), f"{path}.{key}.totalCount", minimum=0
        )
        for key in ("checkRuns", "failed", "passed")
    )
    branch = READ.optional(READ.json_object, suite.get("branch"), f"{path}.branch")
    ref = (
        ""
        if branch is None
        else "".join(READ.string(branch.get(key), f"{path}.branch.{key}") for key in ("prefix", "name"))
    )
    run = READ.optional(READ.json_object, suite.get("workflowRun"), f"{path}.workflowRun")
    if run is None:
        return None
    workflow = READ.json_object(run.get("workflow"), f"{path}.workflowRun.workflow")
    name = READ.string(workflow.get("name"), f"{path}.workflowRun.workflow.name", empty=True)
    url = READ.optional(READ.string, run.get("url"), f"{path}.workflowRun.url")
    state = _unshown_state(status, None if ended is None else ended.lower(), ran, failed, passed)
    title = "The workflow failed, though no check run of it did" if ran else "The workflow failed before any job ran"
    return _WorkflowSuite(
        name=name,
        runs_of=(
            READ.integer(workflow.get("databaseId"), f"{path}.workflowRun.workflow.databaseId", minimum=1),
            READ.string(run.get("event"), f"{path}.workflowRun.event"),
            ref,
        ),
        number=READ.integer(run.get("runNumber"), f"{path}.workflowRun.runNumber", minimum=1),
        check=None if state is None else _without_run("workflow", name, state, url, title),
    )


def _unshown_state(
    status: str, conclusion: str | None, ran: int, failed: int, passed: int
) -> tuple[str, str | None] | None:
    """The status and conclusion of a workflow run that did not succeed, as a check's, or None when it did or one of
    its `ran` check runs says as much: a failure is said only by a run that `failed`, and any other end or wait by a
    run that is not one of those that `passed`."""
    if conclusion in PASSED_CONCLUSIONS:
        return None
    state = (status, None) if conclusion is None else UNRUN_WORKFLOW_ENDS[conclusion]
    if state[1] != "startup_failure":
        return None if ran > passed else state
    if failed:
        return None
    return (status, "timed_out" if conclusion == "timed_out" else "failure") if ran else state


def _graphql_names(names: Sequence[str]) -> tuple[str, ...]:
    """The checks API's names as GitHub's GraphQL API spells them."""
    return tuple(name.upper() for name in names)


def _unrun_workflows(suites: Sequence[_WorkflowSuite | None]) -> list[dict[str, Any]]:
    """The check of each workflow whose newest run for an event on a branch or tag is one, in GitHub's order. GitHub
    gives every workflow file it cannot name one shared workflow ID, so none of those is another's newer run."""
    started = [suite for suite in suites if suite is not None]
    newest: dict[tuple[int, str, str], int] = {}
    for suite in started:
        newest[suite.runs_of] = max(suite.number, newest.get(suite.runs_of, 0))
    return [
        suite.check
        for suite in started
        if suite.check is not None and (not suite.name.strip() or suite.number == newest[suite.runs_of])
    ]


def _annotation(value: Any, path: str) -> dict[str, Any]:
    """One annotation of a check run, as `list_check_annotations` gives it."""
    annotation = READ.json_object(value, path)
    return {
        "path": READ.string(annotation.get("path"), f"{path}.path", empty=True),
        "line": READ.integer(annotation.get("start_line"), f"{path}.start_line", minimum=0),
        "level": READ.one_of(annotation.get("annotation_level"), f"{path}.annotation_level", ANNOTATION_LEVELS),
        "title": READ.optional(READ.string, annotation.get("title"), f"{path}.title", empty=True) or "",
        "message": READ.string(annotation.get("message"), f"{path}.message", empty=True),
    }


def _open_thread_comment(thread: dict[str, Any], path: str) -> dict[str, Any] | None:
    """An unresolved review thread's first comment, when a person wrote it: its author, place, and text."""
    if READ.boolean(thread.get("isResolved"), f"{path}.isResolved"):
        return None
    comments = READ.json_object(thread.get("comments"), f"{path}.comments")
    nodes = READ.array(comments.get("nodes"), f"{path}.comments.nodes", READ.json_object)
    if not nodes:
        return None
    first = nodes[0]
    where = f"{path}.comments.nodes[0]"
    author = READ.optional(READ.json_object, first.get("author"), f"{where}.author")
    if author is not None and READ.string(author.get("__typename"), f"{where}.author.__typename") not in (
        "User",
        "Mannequin",
    ):
        return None
    line = READ.optional(READ.integer, thread.get("line"), f"{path}.line")
    return {
        "author": "ghost" if author is None else READ.string(author.get("login"), f"{where}.author.login"),
        "path": READ.repository_path(thread.get("path"), f"{path}.path"),
        "line": line or READ.optional(READ.integer, thread.get("originalLine"), f"{path}.originalLine"),
        "outdated": READ.boolean(thread.get("isOutdated"), f"{path}.isOutdated"),
        "body": READ.string(first.get("body"), f"{where}.body", empty=True),
        "url": READ.string(first.get("url"), f"{where}.url"),
    }
