"""Deterministic update-pr-dashboard steps, so the orchestrating agent only asks the user about reviews.

    collect  read every open pull request and its reviewed head for the selected repositories into a tracker input file
             (by default in a new temporary directory), and, for a repository set, name each repository outside it in
             which the configured user authors, is asked to review, or has reviewed an open pull request
    update   render the owned dashboard section from that file, with every other argument taken from the configuration,
             name each review that went stale since the last update and each status override key that pins no row
             because its repository is no identity or another key differs from it only in letter case, and record the
             pull requests the tracker holds and their reviews beside the configuration
    override list, set, or clear the configuration's `dashboard.status_overrides`, validating the whole configuration
             before it is written; a set must name a pull request that record holds, and the listing marks each override
             it does not hold or that pins no row, but it reads nothing from GitHub, so a closed pull request's override
             clears like any other, as does any key the configuration loads
    item     add, list, edit, or remove an item the user asked the dashboard to hold, each with a status, in a file
             beside the configuration, and show the change at once in the dashboard's owned section, asking GitHub
             nothing and leaving the pull request rows as they were; text follows -- after the options
    repository
             add a repository to the configuration and to a repository set, by default the one `collect` reads, or
             mute or unmute a repository or pattern `collect` names as untracked, validating the whole configuration
             before it is written; a repository with no entry yet gets the generic reviewer
    review-arguments
             print the `review-prs` arguments for the candidates the user confirmed, read from that record and the
             configuration's overrides, or name the confirmed stale ones when the re-review scope is still to be asked

Every command prints machine-readable lines. `collect` names a failed search for untracked repositories, or a failed
read of the reviews that tell whether the user reviewed a pull request it found, on an UNTRACKED_CHECK_FAILED <reason>
line, which alone leaves the exit 0: the selected repositories were still collected.

Exit status:
  0  the command succeeded
  1  a last line FAILED <reason>, a collection in which any repository failed and an update in which any pull
     request's comparison failed included, each failure named before it on its own line: REPOSITORY_FAILED
     <owner/repo> <reason> for a repository collect could not read, and PULL_FAILED <owner/repo#number> <reason>
     for a comparison update could not make
  2  a usage error
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import copy
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import calendar_date
import json_writer
from atomic_file import read_refusals, refuse_unwritable, while_refused
from dashboard_items import (
    STATUS_TO_DO,
    ItemError,
    add_item,
    edit_item,
    is_configuration,
    read_items,
    remove_items,
)
from flat_text import fact_line, flat_text, single_line
from github_client import GitHubError
from path_containment import resolved_path
from path_keys import opens_as
from pr_change import FATAL_ERROR_KINDS, ChangeDetector, at_or_before
from review_archive import ArchiveError, pull_records
from review_config import (
    DASHBOARD_AI_REVIEW_MISSING,
    DEFAULT_CONFIG_NAME,
    ConfigurationError,
    config_lock,
    default_config_path,
    ignored_repository_match,
    load_config,
    normalize_ignored_repository,
    refuse_configuration_in_skills_directory,
    resolve_repositories,
    selected_repository_set,
    validate_config,
    validate_repository_identity,
)
from review_flags import FlagError, default_flags_path, load_store
from review_github import READ, GitHubClient
from review_io import PersistenceError, atomic_write_json, map_in_order, read_json, record_present, working_path
from review_operation import reviewed_head
from review_records import (
    COUNTED_STATES,
    RE_REVIEW_SCOPES,
    LedgerEntry,
    RecordError,
    ReviewRecord,
    flag_anchored,
    flagged_entries,
    ledger_history,
    ledger_id,
    review_hashes,
)
from typed_fields import FieldError
from update_pr_dashboard import (
    CANDIDATE_STATES,
    ComparisonFailures,
    Row,
    TrackerError,
    change_items,
    is_pull_key,
    normalize_overrides,
    normalize_pull_keys,
    override_key,
    read_overrides,
    replacement,
    review_candidates,
    stale_since,
    update_dashboard_rows,
    validate_items,
    validate_tracker_record,
)

# Codex's sandbox refuses this write, so runtime_support derives write-outside-workspace for the skill.
WRITES_OUTSIDE_WORKSPACE = (
    "the code-review configuration, its lock, and the dashboard's tracked items, in the home folder, and the dashboard "
    "file and its record, where it names them"
)
# One query per page of 50 open pull requests. A pull request with more than 100 review requests has that connection
# read again, whole, by `CONNECTION_QUERIES`, so no item is tracked from partial data. The user's latest review is read
# with its body and whether its first comments reply to review threads, since GitHub records a reply to a thread as a
# COMMENTED review with no body that holds only the reply, which is not a review; when that review leaves the user's
# review untold, `USER_REVIEWS_QUERY` reads every review of theirs on the pull request.
LATEST_USER_REVIEW = """
reviews(last: 1, author: $login, states: [APPROVED, CHANGES_REQUESTED, COMMENTED, DISMISSED]) {
  pageInfo { hasPreviousPage }
  nodes {
    id state body submittedAt commit { oid }
    comments(first: 10) { pageInfo { hasNextPage } nodes { replyTo { id } } }
  }
}
""".strip()
PULLS_QUERY = """
query($owner: String!, $name: String!, $login: String!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequests(states: OPEN, first: 50, after: $after, orderBy: {field: CREATED_AT, direction: ASC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number url title isDraft baseRefName headRefOid updatedAt reviewDecision
        baseRef { target { oid } }
        author { login ... on User { name } }
        reviewRequests(first: 100) {
          pageInfo { hasNextPage }
          nodes { requestedReviewer { ... on User { login } ... on Bot { login } ... on Mannequin { login } } }
        }
        LATEST_USER_REVIEW
        decidingReviews: reviews(last: 1, author: $login, states: [APPROVED, CHANGES_REQUESTED, DISMISSED]) {
          nodes { state }
        }
      }
    }
  }
}
""".strip().replace("LATEST_USER_REVIEW", LATEST_USER_REVIEW)
# Every page of one pull request's review requests, by connection name.
CONNECTION_QUERIES = {
    connection: f"""
query($owner: String!, $name: String!, $number: Int!, $after: String) {{
  repository(owner: $owner, name: $name) {{
    pullRequest(number: $number) {{
      {connection}(first: 100, after: $after) {{ pageInfo {{ hasNextPage endCursor }} nodes {{ {fields} }} }}
    }}
  }}
}}
""".strip()
    for connection, fields in (
        (
            "reviewRequests",
            "requestedReviewer { ... on User { login } ... on Bot { login } ... on Mannequin { login } }",
        ),
    )
}
# Every review of the user's on one pull request, oldest first, each with its first 100 comments, read when the latest
# one alone cannot tell which is their review.
USER_REVIEWS_QUERY = """
query($owner: String!, $name: String!, $number: Int!, $login: String!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      reviews(first: 100, after: $after, author: $login, states: [APPROVED, CHANGES_REQUESTED, COMMENTED, DISMISSED]) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id state body submittedAt commit { oid }
          comments(first: 100) { pageInfo { hasNextPage } nodes { replyTo { id } } }
        }
      }
    }
  }
}
""".strip()
# Every comment of one review, read when its first 100 are all replies to review threads and it has more.
REVIEW_COMMENTS_QUERY = """
query($id: ID!, $after: String) {
  node(id: $id) {
    ... on PullRequestReview {
      comments(first: 100, after: $after) { pageInfo { hasNextPage endCursor } nodes { replyTo { id } } }
    }
  }
}
""".strip()
# Every open pull request one search matches, each read only for its repository's name.
SEARCH_QUERY = """
query($q: String!, $after: String) {
  search(type: ISSUE, query: $q, first: 100, after: $after) {
    pageInfo { hasNextPage endCursor }
    nodes { ... on PullRequest { repository { nameWithOwner } } }
  }
}
""".strip()
# Every open pull request the `reviewed-by:` search matches, each read with its repository, its number, and the user's
# latest review as `PULLS_QUERY` reads it, since GitHub's search also matches one whose only review by the user is the
# one GitHub records for a reply to a review thread, which is not a review.
REVIEWED_SEARCH_QUERY = """
query($q: String!, $login: String!, $after: String) {
  search(type: ISSUE, query: $q, first: 100, after: $after) {
    pageInfo { hasNextPage endCursor }
    nodes { ... on PullRequest { number repository { nameWithOwner } LATEST_USER_REVIEW } }
  }
}
""".strip().replace("LATEST_USER_REVIEW", LATEST_USER_REVIEW)
# The searches whose repositories a tracked set should hold: open pull requests the user authored or is asked to review,
# then, through `REVIEWED_SEARCH_QUERY`, those they have reviewed, outside archived repositories, which take no new pull
# requests.
UNTRACKED_SEARCHES = ("author", "review-requested")
# The entry a repository added without one gets: the generic reviewer, the one reviewer that needs no checkout or
# review skill of the repository's own, so it is valid for any repository.
GENERIC_REPOSITORY_ENTRY: dict[str, Any] = {
    "reviewer": {
        "id": "generic",
        "protocol_version": 1,
        "trusted_ref": None,
        "scope": "generic",
        "manifest_path": None,
    },
    "checkout_path": None,
}
GHOST_LOGIN = "ghost"
# The record beside the configuration; the default configuration, named `DEFAULT_CONFIG_NAME`, keeps this plain name.
TRACKER_RECORD = "tracker.json"
# The user's tracked items beside the configuration, named by the same rule.
TRACKED_ITEMS = "items.json"
# The suffix of a configuration whose record drops it, `<name>.tracker.json`; any other name keeps its whole name.
CONFIG_SUFFIX = ".json"
# Whether a repository's first commit is its second commit or an ancestor of it; None when that cannot be told.
Ancestry = Callable[[str, str, str], "bool | None"]


class CollectionError(ValueError):
    pass


EXPECTED_ERRORS = (
    CollectionError,
    json_writer.JsonWriteRefused,
    TrackerError,
    ItemError,
    ConfigurationError,
    GitHubError,
    ArchiveError,
    PersistenceError,
    RecordError,
    FlagError,
    OSError,
)


@dataclass
class Services:
    """External effects, replaceable in tests."""

    github: GitHubClient = field(default_factory=GitHubClient)
    flags_path: Callable[[], Path] = default_flags_path
    now: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))


def configured_login(config: dict[str, Any], github: GitHubClient) -> str:
    """The configured `github_login`, else the account GitHub CLI is authenticated as."""
    return config["github_login"] or github.authenticated_login()


def complete_connections(github: GitHubClient, repository: str, node: Any, login: str) -> Any:
    """The pull-request node with each review-request connection that has another page replaced by every node of it,
    and its reviews by `login` replaced by `_every_user_review` when the latest one leaves the user's review untold,
    each read through `github`; a node of an unexpected shape is returned as it is, for `tracker_item` to refuse."""
    if not isinstance(node, dict) or type(node.get("number")) is not int:
        return node
    owner, name = repository.split("/", 1)
    completed = dict(node)
    if _leaves_user_review_untold(node.get("reviews")):
        completed["reviews"] = _every_user_review(github, repository, node["number"], login)
    for connection, query in CONNECTION_QUERIES.items():
        value = node.get(connection)
        if not (isinstance(value, dict) and isinstance(value.get("pageInfo"), dict)):
            continue
        if value["pageInfo"].get("hasNextPage") is True:
            nodes = github.graphql_nodes(
                query,
                {"owner": owner, "name": name, "number": node["number"]},
                ("repository", "pullRequest", connection),
            )
            completed[connection] = {"pageInfo": {"hasNextPage": False}, "nodes": nodes}
    return completed


def _every_user_review(github: GitHubClient, repository: str, number: int, login: str) -> dict[str, Any]:
    """Every review by `login` on the pull request, oldest first, as a reviews connection with no earlier page. From the
    latest back to the first that counts, a review whose comments read are all replies to review threads and that has
    more is read with every comment, so whether it counts is always told; a review of an unexpected shape stops that
    walk, for `tracker_item` to refuse. A failed read raises, as every GitHub read of the collection does."""
    owner, name = repository.split("/", 1)
    nodes = github.graphql_nodes(
        USER_REVIEWS_QUERY,
        {"owner": owner, "name": name, "number": number, "login": login},
        ("repository", "pullRequest", "reviews"),
    )
    for review in nodes[::-1]:
        try:
            counts = _counts_as_review(review)
            if counts is None and isinstance(review["id"], str):
                comments = github.graphql_nodes(REVIEW_COMMENTS_QUERY, {"id": review["id"]}, ("node", "comments"))
                review["comments"] = {"pageInfo": {"hasNextPage": False}, "nodes": comments}
                counts = _counts_as_review(review)
        except (FieldError, KeyError, TypeError, IndexError, AttributeError):
            break
        if counts is not False:
            break
    return {"pageInfo": {"hasPreviousPage": False}, "nodes": nodes}


def _counts_as_review(review: dict[str, Any]) -> bool | None:
    """Whether one review of the user's is their review of the pull request: true when it has a decision, a body, or a
    comment that starts a thread, false for a COMMENTED review with a blank body and nothing else, as GitHub records a
    reply to a review thread, and None when every comment read replies to a thread and GitHub holds more."""
    blank = not review["body"].strip()
    comments = review["comments"]
    replies = [READ.optional(READ.json_object, node["replyTo"], "comment.replyTo") for node in comments["nodes"]]
    starts_thread = any(reply is None for reply in replies)
    more = READ.boolean(comments["pageInfo"]["hasNextPage"], "review.comments.pageInfo.hasNextPage")
    if review["state"] != "COMMENTED" or not blank or starts_thread:
        return True
    return None if more else False


def _user_review(reviews: dict[str, Any]) -> dict[str, Any] | None:
    """The user's latest review that counts as their review of the pull request, from their reviews oldest first, or
    None when none does. Fails closed: a review that cannot be told from replies, or reviews earlier than those read
    when none read counts, are refused rather than taken as no review. `collect` never meets either, since
    `complete_connections` reads every review and comment that would tell it first."""
    earlier = READ.boolean(reviews["pageInfo"]["hasPreviousPage"], "reviews.pageInfo.hasPreviousPage")
    nodes: list[dict[str, Any]] = reviews["nodes"]
    for review in nodes[::-1]:
        counts = _counts_as_review(review)
        if counts is None:
            raise CollectionError(
                "has a review of the user's whose comments read are all replies to review threads and that has more, "
                "so whether it is their review cannot be told"
            )
        if counts:
            return review
    if earlier:
        raise CollectionError("has reviews of the user's earlier than those read")
    return None


def _leaves_user_review_untold(reviews: Any) -> bool:
    """Whether the reviews read leave the user's review untold, so every one of theirs is read; a connection of an
    unexpected shape is left as it is, for `tracker_item` to refuse."""
    try:
        _user_review(reviews)
    except CollectionError:
        return True
    except (FieldError, KeyError, TypeError, IndexError, AttributeError):
        return False
    return False


def _complete_logins(connection: dict[str, Any], key: str, what: str) -> list[str]:
    if READ.boolean(connection["pageInfo"]["hasNextPage"], f"{what}.pageInfo.hasNextPage"):
        raise CollectionError(f"has more than 100 {what}")
    logins = []
    for node in connection["nodes"]:
        actor = node[key]
        # A team review request, which answers with no field, and a deleted reviewer can never name the configured user.
        if actor is None or actor == {}:
            continue
        logins.append(READ.string(READ.json_object(actor, "actor").get("login"), "actor.login"))
    return logins


def _profile_name(value: Any) -> str | None:
    """An author's profile name, trimmed, or None when the author has none or a blank one."""
    if value is None:
        return None
    return READ.string(value, "author.name", empty=True).strip() or None


def _commit_oid(value: Any, field: str) -> Any:
    """The commit ID a commit GitHub answers holds, or None for a null one or one that names none."""
    return None if value is None else READ.json_object(value, field).get("oid")


def tracker_item(
    repository: str,
    node: dict[str, Any],
    archive_root: Path,
    *,
    ancestry: Ancestry = lambda repository, earlier, later: None,
    flags: Iterable[dict[str, Any]] = (),
) -> dict[str, Any]:
    """One tracker input item from a GraphQL pull-request node and the archive's reviewed head. For a review record,
    it also counts the open and unverified findings `flags` name and what moved since the user's last review, read from
    the ledger the record stores or, for one written before ledgers, the ledger the earlier records compute, placing
    that review among the review versions by when it was submitted and, using `ancestry`, by its commit."""
    flags = list(flags)
    try:
        number = node["number"]
        # A null author is a deleted account, which GitHub shows as its ghost user.
        author = {"login": GHOST_LOGIN} if node["author"] is None else READ.json_object(node["author"], "author")
        # The user's latest review that counts as one: a reply to a review thread is not one.
        latest = _user_review(node["reviews"])
        # When GitHub says that review was submitted, which places it among review versions written at its commit.
        submitted_at = latest["submittedAt"] if latest else None
        # The tip of the base branch as GitHub holds it now, which the tracker record keeps as the base a user review
        # first seen now is compared from; none when the branch is gone or GitHub names no commit for it.
        base = READ.optional(READ.json_object, node["baseRef"], "baseRef")
        base_sha = None if base is None else _commit_oid(base["target"], "baseRef.target")
        decisions = READ.array(node["decidingReviews"]["nodes"], "decidingReviews.nodes")
        deciding = decisions[-1] if decisions else None
        item = {
            "repository": repository,
            "number": number,
            "url": node["url"],
            "title": node["title"],
            "author": READ.string(author.get("login"), "author.login"),
            "author_name": _profile_name(author.get("name")),
            "requested_reviewers": _complete_logins(node["reviewRequests"], "requestedReviewer", "review requests"),
            "draft": node["isDraft"],
            "base_ref": node["baseRefName"],
            "base_sha": base_sha,
            "head_sha": node["headRefOid"],
            "updated_at": node["updatedAt"],
            "review_decision": node["reviewDecision"],
            "user_review_state": latest["state"] if latest else None,
            "user_review_sha": _commit_oid(latest["commit"], "review.commit") if latest else None,
            # GitHub's ID for that review, so a review made again at the same commit is told apart from it.
            "user_review_id": latest["id"] if latest else None,
            "user_review_decision": deciding["state"] if deciding else None,
        }
    except (CollectionError, FieldError) as exc:
        raise CollectionError(f"{repository}#{node.get('number')} {exc}") from exc
    except (KeyError, TypeError, IndexError, AttributeError) as exc:
        raise CollectionError(f"{repository} pull-request data has an unexpected shape") from exc
    # Each record is read and validated once, here; the reviewed head and the ledger both come from this list.
    records = pull_records(archive_root, repository, number)
    reviewed = reviewed_head(archive_root, repository, number, records=records)
    item["reviewed_head_sha"] = reviewed["head_sha"] if reviewed else None
    # The review's version, which tells a review written again at the same head, as a re-review on a new base is, from
    # the one before it; a legacy review has none.
    item["reviewed_version"] = reviewed["version"] if reviewed else None
    # The base the reviewed head was compared with, so a rebase that leaves the diff as it was is not a change. It is
    # the latest record's, the one `reviewed_head` read through its identity; a legacy review recorded none.
    item["reviewed_base_sha"] = reviewed["base_sha"] if reviewed else None
    item["reviewed_incomplete"] = bool(reviewed and reviewed["incomplete"])
    item["ai_review"] = {key: reviewed[key] for key in ("verdict", "counts", "ledger", "report")} if reviewed else None
    # A legacy review has no records to read a ledger from, so its row shows only its counts.
    if reviewed and reviewed["source"] == "record":
        ledger = ledger_history(records)[reviewed["version"]]
        # The open and unverified entries, COUNTED_STATES, as the Findings cell shows them.
        counted = {ledger_id(entry["version"], entry["id"]) for entry in ledger if entry["state"] in COUNTED_STATES}
        # A flag counts against the finding of the review its hash names, as the verdict reads it, so one left from an
        # archive that started again, whose finding IDs now name other findings, counts for nothing.
        reviews = review_hashes(records)
        anchored = [flag for flag in flags if flag_anchored(flag, reviews)]
        item["ai_review"]["flagged"] = len(counted & set(flagged_entries(ledger, anchored, repository, number)))
        baseline = _baseline(records, item["user_review_sha"], submitted_at, repository, ancestry)
        item["ai_review"]["since_review"] = None if baseline is None else _since_review(ledger, baseline)
    return item


def _baseline(
    records: list[ReviewRecord],
    user_review_sha: str | None,
    submitted_at: Any,
    repository: str,
    ancestry: Ancestry,
) -> int | None:
    """The baseline among the review versions written before the user's last review was submitted: the latest whose
    head is that review's commit, else the latest whose head is before it, else 0 when none was written before the
    review or every one's head is after its commit. None when the user has not reviewed, either time cannot be read,
    or GitHub cannot compare the commits. A version written in the same instant as the review, or after it, as a
    re-review on a new base at the same head is, is never the baseline: GitHub states the time to the second, so a
    tie cannot say the user saw it. An exact head match needs no comparison."""
    if user_review_sha is None:
        return None
    submitted = _moment(submitted_at)
    if submitted is None:
        return None
    heads: dict[int, str] = {}
    for record in records:
        written = _moment(record["review"].get("reviewed_at"))
        if written is None:
            return None
        if written < submitted:
            heads[record["review"]["version"]] = record["pull_request"]["head_sha"]
    exact = [version for version, head in heads.items() if head == user_review_sha]
    if exact:
        return max(exact)
    for version in sorted(heads, reverse=True):
        before = ancestry(repository, heads[version], user_review_sha)
        if before is None:
            return None
        if before:
            return version
    return 0


def _moment(value: Any) -> datetime | None:
    """An ISO 8601 time as a UTC moment, reading one without an offset as UTC as a review's report does, or None when
    it is not a string or not a time."""
    return calendar_date.utc_moment(value) if isinstance(value, str) else None


def _since_review(ledger: list[LedgerEntry], baseline: int) -> dict[str, int]:
    """What moved after the baseline version: entries raised since that are open or unverified, COUNTED_STATES, whatever
    the record's version, since an entry no review could verify is still work the user has not seen; and entries raised
    by then that a later review addressed. The two never share an entry."""
    new = sum(entry["state"] in COUNTED_STATES and entry["version"] > baseline for entry in ledger)
    addressed = sum(
        entry["version"] <= baseline
        and entry["state"] == "closed"
        and entry["dispositions"][-1]["disposition"] == "addressed"
        and entry["dispositions"][-1]["version"] > baseline
        for entry in ledger
    )
    return {"version": baseline, "new": new, "addressed": addressed}


@dataclass
class Collection:
    """Each selected repository's open-pull count or its error, and, for a collection of a repository set, the
    repositories outside it in which the user has an open pull request to track, except those
    `dashboard.ignored_repositories` mutes, with how many it muted, or why they could not be found. `untracked` is
    None for named repositories, which are not a set the user keeps."""

    results: dict[str, int | str]
    untracked: list[str] | None = None
    ignored: int = 0
    untracked_error: str | None = None


def untracked_repositories(github: GitHubClient, login: str, tracked: Iterable[str]) -> list[str]:
    """The repositories, lowercase and sorted, outside `tracked` that hold an open pull request `login` authored, is
    asked to review, or has reviewed, a review told by `_has_user_review`. A pull request the `reviewed-by:` search
    finds in a repository already tracked or found has its reviews left unread. Fails closed: a failed read raises its
    GitHubError and a pull request whose review cannot be told raises CollectionError, so no repository is named from
    a check that did not finish."""
    left_out = set(tracked)
    found: set[str] = set()
    for qualifier in UNTRACKED_SEARCHES:
        query = f"is:pr is:open archived:false {qualifier}:{login}"
        for node in github.graphql_nodes(SEARCH_QUERY, {"q": query}, ("search",)):
            name = _search_repository(node)
            if name is not None:
                found.add(name)
    query = f"is:pr is:open archived:false reviewed-by:{login}"
    for node in github.graphql_nodes(REVIEWED_SEARCH_QUERY, {"q": query, "login": login}, ("search",)):
        name = _search_repository(node)
        if name is not None and name not in found | left_out and _has_user_review(github, name, node, login):
            found.add(name)
    return sorted(found - left_out)


def _search_repository(node: dict[str, Any]) -> str | None:
    """The repository, lowercase, of a pull request a search found, or None for a node that names none."""
    name = READ.json_object(node.get("repository", {}), "search node.repository").get("nameWithOwner")
    if name is None:
        return None
    return validate_repository_identity(name, "search node.repository.nameWithOwner")


def _has_user_review(github: GitHubClient, repository: str, node: dict[str, Any], login: str) -> bool:
    """Whether the pull request a `reviewed-by:` search found holds a review of `login`'s that counts as theirs, told
    as `collect` tells it: from the latest one the search read, or from every one when that leaves it untold.

    GitHub's search also matches a pull request whose only review by the user is the one it records for a reply to a
    review thread. Fails closed: a node of an unexpected shape, and a review that cannot be told, raise
    CollectionError, and a failed read raises its GitHubError, rather than name the repository or leave it out."""
    number = node.get("number")
    if not isinstance(number, int) or isinstance(number, bool):
        raise CollectionError(f"{repository} search data has an unexpected shape")
    try:
        reviews = node["reviews"]
        if _leaves_user_review_untold(reviews):
            reviews = _every_user_review(github, repository, number, login)
        return _user_review(reviews) is not None
    except (CollectionError, FieldError) as exc:
        raise CollectionError(f"{repository}#{number} {exc}") from exc
    except (KeyError, TypeError, IndexError, AttributeError) as exc:
        raise CollectionError(f"{repository}#{number} search data has an unexpected shape") from exc


def collect(
    output: Path,
    *,
    repositories: list[str] | None = None,
    repository_set: str | None = None,
    config_path: Path | None = None,
    services: Services | None = None,
) -> Collection:
    """Each selected repository's open-pull count, or its error, and, when no repositories are named, the
    repositories outside the selected set that `untracked_repositories` finds.

    The input file is written only when every repository succeeded. Rendering from a partial collection would
    silently drop the failed repositories' rows, so a failure leaves the dashboard to keep its previous rows.
    Missing GitHub CLI, authentication, and rate-limit failures stop the collection at once. A failed search for
    untracked repositories, or of a read that tells whether the user reviewed a pull request it found, is reported
    rather than failing the collection, since it changes no row.
    """
    services = services or Services()
    config = load_config(config_path)
    selected = resolve_repositories(
        config, explicit=repositories, repository_set=repository_set, operation="update-pr-dashboard"
    )
    refuse_unwritable(output)  # an input this could not write, before GitHub is asked
    login = configured_login(config, services.github)
    archive_root = Path(config["archive_root"])
    flags = load_store(services.flags_path())["flags"]
    results: dict[str, int | str] = {}
    items: list[dict[str, Any]] = []

    def ancestry(repository: str, earlier: str, later: str) -> bool | None:
        return at_or_before(services.github, repository, earlier, later)

    def pulls(repository: str) -> list[dict[str, Any]]:
        owner, name = repository.split("/", 1)
        nodes = services.github.graphql_nodes(
            PULLS_QUERY, {"owner": owner, "name": name, "login": login}, ("repository", "pullRequests")
        )
        complete = [complete_connections(services.github, repository, node, login) for node in nodes]
        return validate_items(
            [tracker_item(repository, node, archive_root, ancestry=ancestry, flags=flags) for node in complete]
        )

    # The whole family `main` reports, an archive's OSError included, so no error one repository's read raises can
    # replace every repository's line with one FAILED line; a second list here would drift from it.
    outcomes = map_in_order(
        pulls,
        selected,
        catch=EXPECTED_ERRORS,
        fatal=lambda error: isinstance(error, GitHubError) and error.kind in FATAL_ERROR_KINDS,
    )
    for repository, (collected, error) in zip(selected, outcomes, strict=True):
        if error is not None or collected is None:  # pulls returns items whenever it raises nothing
            results[repository] = str(error)
            continue
        results[repository] = len(collected)
        items.extend(collected)
    if all(isinstance(value, int) for value in results.values()):
        atomic_write_json(output, validate_items(items))
    collection = Collection(results)
    if repositories is None:
        try:
            found = untracked_repositories(services.github, login, selected)
        except (GitHubError, ConfigurationError, CollectionError) as exc:
            collection.untracked_error = str(exc)
        else:
            ignored = config["dashboard"]["ignored_repositories"]
            collection.untracked = [name for name in found if ignored_repository_match(name, ignored) is None]
            collection.ignored = len(found) - len(collection.untracked)
    return collection


@dataclass(frozen=True)
class Update:
    """What `update` did: the dashboard it wrote and its rows; the pull requests whose review went stale since the
    update that wrote the tracker record (see `stale_since`); each status override key, in key order, that can match
    no pull request, since only the configuration's looser rule takes it (see `is_pull_key`); and each configured key
    that pins nothing because another differs from it only in letter case (see `read_overrides`), as configured, in
    key order."""

    dashboard: Path
    rows: list[Row]
    stale: list[str]
    unmatchable: list[str]
    duplicates: list[str]


def update(
    input_path: Path,
    *,
    removals: list[str] | None = None,
    config_path: Path | None = None,
    services: Services | None = None,
) -> Update:
    """Render the owned section with the configured dashboard, login, markers, overrides, and author names, and
    return what `Update` holds. Without a configured login, GitHub is asked for it only after the refusals
    `update_dashboard_rows` makes before asking anything. A configuration inside a skills directory, beside which the
    tracker record would be written, is refused, as `review_config.py write` refuses one, before anything is read or
    locked."""
    services = services or Services()
    config_path = resolved_path(config_path or default_config_path())
    refuse_configuration_in_skills_directory(config_path)
    config = load_config(config_path)
    dashboard = Path(config["dashboard_file"])
    record = tracker_record_path(config_path)
    previous = read_tracker_record(record)
    rows = update_dashboard_rows(
        input_path,
        dashboard,
        lambda: configured_login(config, services.github),
        detector=ChangeDetector(services.github),
        previous=previous,
        start_marker=config["dashboard"]["start_marker"],
        end_marker=config["dashboard"]["end_marker"],
        overrides=config["dashboard"]["status_overrides"],
        author_names=config["dashboard"]["author_names"],
        removals=removals or [],
        config_path=str(config_path),
        record=record,
        items_file=tracked_items_path(config_path),
    )
    pins, duplicates = read_overrides(config["dashboard"]["status_overrides"])
    return Update(
        dashboard,
        rows,
        stale_since(previous, rows),
        sorted(key for key in pins if not is_pull_key(key)),
        [raw_key for entries in duplicates.values() for raw_key, _ in entries],
    )


def tracker_record_path(config_path: Path) -> Path:
    """Where `update` records the pull requests the tracker holds, the one derivation every command reads it by: the
    file `_beside_configuration` names `tracker.json`."""
    return _beside_configuration(config_path, TRACKER_RECORD)


def tracked_items_path(config_path: Path) -> Path:
    """Where the user's tracked items are kept: the file `_beside_configuration` names `items.json`."""
    return _beside_configuration(config_path, TRACKED_ITEMS)


def _beside_configuration(config_path: Path, file_name: str) -> Path:
    """A configuration's own `file_name`: beside the file the configuration path leads to, through any link, so a
    configuration reached through a link in another folder has the files every other path to it has. It is named after
    that file as its folder opens it: `file_name` for the file `DEFAULT_CONFIG_NAME` opens, `<name>.<file_name>` for the
    file `<name>.json` opens, and the whole configuration file name followed by `-<file_name>` for any other, so no two
    configurations in one folder share a file, whatever their suffixes. `opens_as` asks the folder, so a name given in
    another case than the folder stores, such as `config.JSON`, has the files of the one it opens where the folder
    folds case, unless that one has a second hard link, which `opens_as` never takes for the name it opens, and files
    of its own where the folder does not fold case."""
    resolved = resolved_path(config_path)
    if opens_as(resolved, DEFAULT_CONFIG_NAME):
        name = file_name
    elif opens_as(resolved, f"{resolved.stem}{CONFIG_SUFFIX}"):
        name = f"{resolved.stem}.{file_name}"
    else:
        name = f"{resolved.name}-{file_name}"
    return resolved.parent / name


def read_tracker_record(record: Path) -> dict[str, Any] | None:
    """The validated tracker record at `record`, or None before any update has written it. A record it cannot stat, or
    anything other than a file in its place, is refused as one it cannot read, never one no update has written, and a
    code-review configuration in its place is refused by that cause, so it is never read or replaced as a record. The
    check and the read are each marked `replaced`, since a concurrent update replaces the record, so on Windows a
    check or a read that meets that replace waits out the name hidden for a moment rather than taking the record for
    none or failing."""
    if not record_present(record, replaced=True):
        return None
    value = read_json(record, replaced=True)
    try:
        return validate_tracker_record(value)
    except TrackerError:
        if not is_configuration(value):
            raise
    raise TrackerError(
        f"{record} holds a code-review configuration, not a tracker record: a configuration sits at the tracker "
        "record path; rename that configuration"
    )


def held_pulls(config_path: Path) -> set[str] | None:
    """The pull requests the last `update` with this configuration held, or None before any has recorded them."""
    record = read_tracker_record(tracker_record_path(config_path))
    return None if record is None else set(record["pulls"])


def list_overrides(config_path: Path | None = None) -> list[tuple[str, str, str]]:
    """Each configured status override, in key order, as its line, its key, and its trimmed status: `OVERRIDE` keyed
    as the tracker matches it when the tracker holds its pull request, else `OVERRIDE_UNTRACKED`, and
    `OVERRIDE_DUPLICATE` keyed as configured when another key differs from it only in letter case, so it pins
    nothing."""
    path = config_path or default_config_path()
    pins, duplicates = read_overrides(load_config(path)["dashboard"]["status_overrides"])
    held = held_pulls(path) or set()
    listed = [("OVERRIDE" if key in held else "OVERRIDE_UNTRACKED", key, status) for key, status in pins.items()]
    listed += [
        ("OVERRIDE_DUPLICATE", raw_key, status) for entries in duplicates.values() for raw_key, status in entries
    ]
    return sorted(listed, key=lambda entry: (entry[1].lower(), entry[1]))


def _pull_key(value: str) -> str:
    return next(iter(normalize_pull_keys([value], "override")))


def override_changes(sets: list[str], clears: list[str]) -> dict[str, str | None]:
    """Each named pull request's new status, or None to clear its override, keyed as the tracker matches it. A key to
    set names a repository identity; a key to clear is read by the configuration's own rule, so any key it loads can be
    cleared."""
    changes: dict[str, str | None] = {}
    for value in sets:
        key, separator, status = value.partition("=")
        if not separator:
            raise TrackerError(f"Status override {value!r} must be owner/repo#number=status")
        _add_change(changes, _pull_key(key), status.strip())
    for value in clears:
        _add_change(changes, override_key(value), None)
    return changes


def _add_change(changes: dict[str, str | None], key: str, status: str | None) -> None:
    if key in changes:
        raise TrackerError(f"Status override {key} is named more than once")
    changes[key] = status


def rewrite_config(edit: Callable[[dict[str, Any], dict[str, Any]], None], config_path: Path | None = None) -> Path:
    """Change the configuration file in one validated write, through `edit`, which changes the value as the user
    wrote it in place, given beside it in the normalized form, or raises to write nothing.

    Every other value is kept as the user wrote it rather than in `write_config`'s normalized form, which would fill
    in every default, and it is validated exactly as `review_config.py write` validates it, before `edit` and, before
    and after it is serialized, after it. The layout is normalized, keys sorted and indented two spaces as that command
    writes them, so a file it wrote changes only in what `edit` changed; keeping an arbitrary hand layout would need an
    indentation guess in the shared writer, and JSON holds no comments to lose. A configuration `replacement` refuses
    is not written either. The write replaces the file the configuration path leads to, through any symbolic link, and
    keeps that file's mode. The read is marked `replaced`, since a concurrent change replaces the configuration, so on
    Windows a read that meets that replace waits out the name hidden for a moment rather than failing. A configuration
    inside a skills directory is refused, as `review_config.py write` refuses one, before anything is read.

    The configuration's lock (`config_lock`) is held from the read `edit` changes to the write, so of two runs at once
    neither writes back what the other changed. An editor takes no lock: a file that changed since that read is
    refused, writing nothing, as each try of the replace finds by reading it again, and only a save between that second
    read and the replace itself is lost. `edit` runs twice,
    first on a copy before the lock is taken, since the lock makes a folder beside the configuration, which a refused
    change leaves as it was."""
    path = config_path or default_config_path()
    refuse_configuration_in_skills_directory(path)
    target, mode = replacement(path, "the configuration change")
    trial = read_json(path, replaced=True)
    edit(trial, validate_config(trial))
    validate_config(trial)
    with config_lock(path):
        before = _configuration_bytes(path)

        def unchanged() -> None:
            if _configuration_bytes(path) != before:
                raise ConfigurationError(
                    f"{path} changed while this change was being made, so nothing was written; run the command again"
                )

        raw = read_json(path, replaced=True)
        edit(raw, validate_config(raw))
        atomic_write_json(target, raw, validator=validate_config, mode=mode, check=unchanged)
    return path


def _configuration_bytes(path: Path) -> bytes:
    return while_refused(path.read_bytes, read_refusals(replaced=True))


def change_overrides(
    sets: list[str], clears: list[str], *, config_path: Path | None = None
) -> tuple[Path, dict[str, str | None], dict[str, list[str]]]:
    """Set and clear status overrides in one `rewrite_config` write, changing no other value in the configuration
    file. A change that fails, such as a computed state, a malformed key, clearing an override that is not set, or
    setting one for a pull request the tracker does not hold, writes nothing. Return the configuration, the changes,
    and, for each cleared key, every configured key it removed, as configured, in key order: more than one when keys
    differ only in letter case."""
    path = config_path or default_config_path()
    changes = override_changes(sets, clears)
    removed: dict[str, list[str]] = {}

    def edit(raw: dict[str, Any], _: dict[str, Any]) -> None:
        dashboard = raw.setdefault("dashboard", {})
        current = dashboard.get("status_overrides", {})
        present = {override_key(key) for key in current}
        missing = [key for key, status in changes.items() if status is None and key not in present]
        if missing:
            raise TrackerError(f"No status override for {missing[0]}")
        kept = {key: status for key, status in current.items() if override_key(key) not in changes}
        removed.clear()
        for raw_key in sorted(current):
            key = override_key(raw_key)
            if key in changes and changes[key] is None:
                removed.setdefault(key, []).append(raw_key)
        dashboard["status_overrides"] = {
            **kept,
            **{key: status for key, status in changes.items() if status is not None},
        }
        validate_config(raw)
        _refuse_untracked([key for key, status in changes.items() if status is not None], path)

    return rewrite_config(edit, path), changes, removed


def add_repositories(
    repositories: list[str], *, repository_set: str | None = None, config_path: Path | None = None
) -> tuple[Path, str, list[tuple[str, bool]]]:
    """Add each repository to a repository set in one `rewrite_config` write, giving one with no entry under
    `repositories` the generic reviewer's entry and keeping the entry of one that has its own. The set is the named
    one, else the one `collect` reads without a scope. Return the configuration, the set, and each repository,
    lowercase as the configuration matches it, with whether its entry was added. A malformed identity, a repository
    named twice or already in the set, and a set the configuration does not name are refused, writing nothing."""
    identities = [validate_repository_identity(repository) for repository in repositories]
    for index, identity in enumerate(identities):
        if identity in identities[:index]:
            raise ConfigurationError(f"Repository {identity} is named more than once")
    added: list[tuple[str, bool]] = []
    chosen = ""

    def edit(raw: dict[str, Any], config: dict[str, Any]) -> None:
        nonlocal chosen
        added.clear()
        chosen = selected_repository_set(config, repository_set=repository_set, operation="update-pr-dashboard")
        if chosen not in config["repository_sets"]:
            raise ConfigurationError(f"Unknown repository set: {chosen}")
        for identity in identities:
            if identity in config["repository_sets"][chosen]:
                raise ConfigurationError(f"Repository {identity} is already in repository set {chosen}")
            if identity not in config["repositories"]:
                raw.setdefault("repositories", {})[identity] = copy.deepcopy(GENERIC_REPOSITORY_ENTRY)
            raw["repository_sets"][chosen].append(identity)
            added.append((identity, identity not in config["repositories"]))

    return rewrite_config(edit, config_path), chosen, added


def change_ignored(
    entries: list[str], *, added: bool, config_path: Path | None = None
) -> tuple[Path, list[tuple[str, bool]]]:
    """Add each entry to `dashboard.ignored_repositories`, or with `added` false remove each from it, in one
    `rewrite_config` write, and return the configuration and each entry, lowercase as the configuration holds it, with
    `added`. The command line takes --ignore or --unignore, never both, so one call changes the list one way. A
    malformed entry, one named twice, adding one already there, removing one that is not, and an entry a tracked
    repository matches are refused, writing nothing."""
    names = [normalize_ignored_repository(value, "ignored repository") for value in entries]
    for index, entry in enumerate(names):
        if entry in names[:index]:
            raise ConfigurationError(f"Ignored repository {entry} is named more than once")

    def edit(raw: dict[str, Any], config: dict[str, Any]) -> None:
        current = config["dashboard"]["ignored_repositories"]
        for entry in names:
            if added and entry in current:
                raise ConfigurationError(f"Repository {entry} is already ignored")
            if not added and entry not in current:
                raise ConfigurationError(f"Repository {entry} is not ignored")
        dashboard = raw.setdefault("dashboard", {})
        kept = [value for value in dashboard.get("ignored_repositories", []) if value.lower() not in names]
        dashboard["ignored_repositories"] = kept + (names if added else [])

    return rewrite_config(edit, config_path), [(entry, added) for entry in names]


def _refuse_untracked(keys: list[str], config_path: Path) -> None:
    """Refuse the first key naming no pull request the tracker holds, so a mistyped one never sits unmatched."""
    if not keys:
        return
    held = held_pulls(config_path)
    record = tracker_record_path(config_path)
    for key in keys:
        if held is None:
            raise TrackerError(f"Status override {key} names no tracked pull request: no update has written {record}")
        if key not in held:
            raise TrackerError(f"Status override {key} names no pull request the tracker holds in {record}")


def recorded_candidates(config_path: Path) -> dict[str, str] | None:
    """Each pull request the last update offered for review, with its AI review state: a row it showed whose review is
    missing or stale and that no status override in the configuration pins. None before any update has recorded its
    rows."""
    record = read_tracker_record(tracker_record_path(config_path))
    if record is None:
        return None
    pinned = normalize_overrides(load_config(config_path)["dashboard"]["status_overrides"])
    return {
        key: review["state"]
        for key, review in record["reviews"].items()
        if review["state"] in CANDIDATE_STATES and key not in pinned
    }


def review_arguments(
    confirmed: list[str], scope: str | None, *, config_path: Path | None = None
) -> tuple[list[str], list[str]]:
    """The `review-prs` arguments for the confirmed candidates, in key order: `--pull` for each missing review,
    `--re-review` for each stale one, and `--scope` once when any is stale. Without a scope, a confirmed stale one
    needs the user's choice first, so the arguments are empty and the stale ones are returned instead. A key the last
    update did not offer for review, and a scope no confirmed pull request needs, are refused."""
    path = config_path or default_config_path()
    keys = sorted(normalize_pull_keys(confirmed, "confirmed"))
    if not keys:
        raise TrackerError("Name at least one confirmed pull request")
    candidates = recorded_candidates(path)
    record = tracker_record_path(path)
    if candidates is None:
        raise TrackerError(f"Confirmed pull request {keys[0]} names no candidate: no update has written {record}")
    for key in keys:
        if key not in candidates:
            raise TrackerError(
                f"Confirmed pull request {key} names no pull request the last update offered for review, one whose AI "
                f"review is missing or stale and that no status override pins, in {record}"
            )
    missing = [key for key in keys if candidates[key] == DASHBOARD_AI_REVIEW_MISSING]
    stale = [key for key in keys if candidates[key] != DASHBOARD_AI_REVIEW_MISSING]
    if stale and scope is None:
        return [], stale
    if scope is not None and not stale:
        raise TrackerError("--scope is taken only when a confirmed pull request is stale; leave it out")
    arguments = [argument for key in missing for argument in ("--pull", key)]
    arguments += [argument for key in stale for argument in ("--re-review", key)]
    return arguments + (["--scope", scope] if scope is not None else []), []


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, help="defaults to CODE_REVIEW_CONFIG or the standard config path")
    commands = parser.add_subparsers(dest="command", required=True)
    collect_parser = commands.add_parser("collect")
    scope = collect_parser.add_mutually_exclusive_group()
    scope.add_argument("--repository", action="append", dest="repositories")
    scope.add_argument("--repository-set")
    collect_parser.add_argument("--output", type=Path, help="input file; defaults to a new temporary directory")
    update_parser = commands.add_parser("update")
    update_parser.add_argument("--input", required=True, type=Path)
    update_parser.add_argument(
        "--exclude",
        "--remove",
        action="append",
        default=[],
        dest="exclusions",
        metavar="OWNER/REPO#N",
        help="a pull request this update leaves out; repeatable; --remove is the earlier name",
    )
    update_parser.add_argument("--candidates", action="store_true", help="list missing or stale AI reviews")
    override_parser = commands.add_parser("override")
    override_parser.add_argument(
        "--set", action="append", default=[], dest="sets", metavar="OWNER/REPO#N=STATUS", help="repeatable"
    )
    override_parser.add_argument(
        "--clear",
        action="append",
        default=[],
        dest="clears",
        metavar="OWNER/REPO#N",
        help="repeatable; join a key that starts with - as --clear=KEY",
    )
    _add_item_parsers(commands.add_parser("item"))
    _add_repository_parser(commands.add_parser("repository"))
    arguments_parser = commands.add_parser("review-arguments")
    arguments_parser.add_argument(
        "--confirm",
        action="append",
        required=True,
        dest="confirmed",
        metavar="OWNER/REPO#N",
        help="a candidate the user confirmed; repeatable",
    )
    arguments_parser.add_argument(
        "--scope", choices=RE_REVIEW_SCOPES, help="how review-prs re-reviews the stale ones; taken only when one is"
    )
    return parser


def _add_item_parsers(item_parser: argparse.ArgumentParser) -> None:
    """Each change to an item as a command of its own, its free text a positional that may follow `--`."""
    changes = item_parser.add_subparsers(dest="change", required=True)
    status = "to do, in progress, finished, or one of the user's own"
    add = changes.add_parser("add")
    add.add_argument("--link", metavar="URL", help="an https:// address")
    add.add_argument("--status", default=STATUS_TO_DO, help=f"{status}; defaults to {STATUS_TO_DO}")
    add.add_argument("text")
    changes.add_parser("list")
    edit = changes.add_parser("edit")
    edit.add_argument("--link", metavar="URL", help="an https:// address, or none to take the link away")
    edit.add_argument("--status", help=status)
    edit.add_argument("item_id", metavar="ID")
    edit.add_argument("text", nargs="?", help="a new text; without one the item keeps its own")
    remove = changes.add_parser("remove")
    remove.add_argument("item_ids", nargs="+", metavar="ID")


def _add_repository_parser(repository_parser: argparse.ArgumentParser) -> None:
    """The `repository` command's options, and `usage_error`, which refuses a misuse of them under its own usage."""
    repository_parser.set_defaults(usage_error=repository_parser.error)
    change = repository_parser.add_mutually_exclusive_group(required=True)
    change.add_argument("--add", action="append", dest="additions", metavar="OWNER/REPO", help="repeatable")
    change.add_argument(
        "--ignore", action="append", dest="ignores", metavar="OWNER/REPO", help="a repository or pattern; repeatable"
    )
    change.add_argument(
        "--unignore", action="append", dest="unignores", metavar="OWNER/REPO", help="an ignored entry; repeatable"
    )
    repository_parser.add_argument("--repository-set", help="defaults to the set collect reads without a scope")


def main(arguments: list[str] | None = None, services: Services | None = None) -> int:
    services = services or Services()
    parser = build_parser()
    args = parser.parse_args(arguments)
    if args.command == "repository" and args.repository_set is not None and args.additions is None:
        args.usage_error("--repository-set is taken only with --add")
    try:
        if args.command == "override":
            return _override(args.sets, args.clears, args.config)
        if args.command == "item":
            return _item(args, services)
        if args.command == "review-arguments":
            return _review_arguments(args.confirmed, args.scope, args.config)
        if args.command == "repository" and args.additions is None:
            return _ignore(args.ignores or [], args.unignores or [], args.config)
        if args.command == "repository":
            return _repository(args.additions, args.repository_set, args.config)
        if args.command == "collect":
            return _collect(args, services)
        return _update(args, services)
    except ComparisonFailures as exc:
        for failure in exc.failures:
            print(single_line(f"PULL_FAILED {failure.pull} {flat_text(failure.reason)}"))
        print(f"FAILED {flat_text(str(exc))}")
        return 1
    except EXPECTED_ERRORS as exc:
        print(f"FAILED {flat_text(str(exc))}")
        return 1


def _update(args: argparse.Namespace, services: Services) -> int:
    calls = services.github.call_count
    result = update(args.input, removals=args.exclusions, config_path=args.config, services=services)
    print(single_line(f"UPDATED {result.dashboard} rows={len(result.rows)}"))
    print(single_line(f"GITHUB_CALLS {services.github.call_count - calls}"))
    for key in result.stale:
        print(single_line(f"STALE_SINCE_LAST_UPDATE {key}"))
    for key in result.unmatchable:
        print(single_line(f"OVERRIDE_UNMATCHABLE {key}"))
    for key in result.duplicates:
        print(single_line(f"OVERRIDE_DUPLICATE {key}"))
    if args.candidates:
        for candidate in review_candidates(result.rows):
            print(single_line(f"CANDIDATE {candidate['status']} {candidate['repository']}#{candidate['number']}"))
    return 0


def _collect(args: argparse.Namespace, services: Services) -> int:
    output = working_path(args.output, "update-pr-dashboard-input-", "input.json")
    collection = collect(
        output,
        repositories=args.repositories,
        repository_set=args.repository_set,
        config_path=args.config,
        services=services,
    )
    results = collection.results
    for repository, result in results.items():
        print(
            single_line(
                f"REPOSITORY {repository} pulls={result}"
                if isinstance(result, int)
                else f"REPOSITORY_FAILED {repository} {flat_text(result)}"
            )
        )
    for repository in collection.untracked or []:
        print(single_line(f"UNTRACKED_REPOSITORY {repository}"))
    if collection.ignored:
        print(single_line(f"UNTRACKED_IGNORED {collection.ignored}"))
    if collection.untracked_error is not None:
        print(f"UNTRACKED_CHECK_FAILED {flat_text(collection.untracked_error)}")
    failed = sum(1 for result in results.values() if not isinstance(result, int))
    if failed:
        print(
            single_line(
                f"FAILED {failed} of {len(results)} repositories could not be collected; no input was written "
                "and the dashboard keeps its previous rows"
            )
        )
        return 1
    print(single_line(f"INPUT {output}"))
    return 0


def _review_arguments(confirmed: list[str], scope: str | None, config_path: Path | None) -> int:
    review_prs, needs_scope = review_arguments(confirmed, scope, config_path=config_path)
    for key in needs_scope:
        print(single_line(f"SCOPE_NEEDED {key}"))
    if review_prs:
        print(single_line(f"REVIEW_ARGUMENTS {' '.join(review_prs)}"))
    return 0


def _override(sets: list[str], clears: list[str], config_path: Path | None) -> int:
    if not sets and not clears:
        overrides = list_overrides(config_path)
        for line, key, status in overrides:
            print(single_line(f"{line} {key} {status}"))
        print(single_line(f"OVERRIDES {len(overrides)}"))
        return 0
    path, changes, removed = change_overrides(sets, clears, config_path=config_path)
    for key, change in changes.items():
        for line in [f"CLEARED {raw_key}" for raw_key in removed[key]] if change is None else [f"SET {key} {change}"]:
            print(single_line(line))
    print(single_line(f"WROTE {path}"))
    return 0


def _item(args: argparse.Namespace, services: Services) -> int:
    config_path = resolved_path(args.config or default_config_path())
    if args.change == "list":
        load_config(config_path)  # A mistyped configuration is refused, never read as one with no items.
        items = read_items(tracked_items_path(config_path))["items"]
        for item in items:
            fields = (item[name] for name in ("id", "status", "added", "changed"))
            print(fact_line("ITEM", *fields, item["link"] or "-", item["text"]))
        print(single_line(f"ITEMS {len(items)}"))
        return 0
    refuse_configuration_in_skills_directory(config_path)
    config = load_config(config_path)
    dashboard = Path(config["dashboard_file"])

    def change(held: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        """The changed items, and the line each item it changed is named on."""
        if args.change == "remove":
            held, removed = remove_items(held, args.item_ids)
            return held, [f"REMOVED_ITEM {item['id']} {flat_text(item['text'])}" for item in removed]
        now, link, status = services.now(), args.link, args.status
        if args.change == "add":
            held, item = add_item(held, args.text, status=status, link=link, now=now)
            return held, [f"ADDED_ITEM {item['id']}"]
        held, item = edit_item(held, args.item_id, text=args.text, status=status, link=link, now=now)
        return held, [f"EDITED_ITEM {item['id']}"]

    lines = change_items(
        tracked_items_path(config_path),
        dashboard,
        tracker_record_path(config_path),
        change,
        start_marker=config["dashboard"]["start_marker"],
        end_marker=config["dashboard"]["end_marker"],
    )
    for line in [*lines, f"WROTE {dashboard}"]:
        print(single_line(line))
    return 0


def _repository(additions: list[str], repository_set: str | None, config_path: Path | None) -> int:
    path, chosen, added = add_repositories(additions, repository_set=repository_set, config_path=config_path)
    for repository, entry in added:
        if entry:
            print(single_line(f"ADDED_REPOSITORY {repository} reviewer=generic"))
        print(single_line(f"ADDED_TO_SET {chosen} {repository}"))
    print(single_line(f"WROTE {path}"))
    return 0


def _ignore(ignores: list[str], unignores: list[str], config_path: Path | None) -> int:
    path, changes = change_ignored(ignores or unignores, added=bool(ignores), config_path=config_path)
    for entry, added in changes:
        print(single_line(f"{'IGNORED' if added else 'UNIGNORED'} {entry}"))
    print(single_line(f"WROTE {path}"))
    return 0


if __name__ == "__main__":
    run_main(main)
