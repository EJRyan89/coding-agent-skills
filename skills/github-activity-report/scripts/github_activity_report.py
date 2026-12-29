"""Month-by-month GitHub contribution report for one user, a list of users, or a team in one organization.

Prints the Markdown report on stdout and progress on stderr. A failure prints no table, only lines
`FAILED <reason> [<kind>]` on stdout. A group, or a history file the caller names, gets one comparison table of a
metric instead of the per-user table. With a history, each user's months are written to it as soon as that user's
searches succeed, and the run goes on past a user whose searches fail, printing a FAILED line for each such user at
the end; a user who failed keeps the rows they had. A failure of the machine, the token, or the connection, one
RUN_STOPPING_KINDS names, stops the run at the user it hit instead, and so does a history that cannot be written.
Each write replaces the file whole, so a run stopped between users, or during a write, leaves it holding every user
recorded before, never part of a write. Without a history, a group stops at its first failed user.

Exit status:
  0  the Markdown report was printed
  1  lines FAILED <reason> [<kind>], one for each user whose searches failed in a run with a history, and no table
  2  a usage error, an invalid argument
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import contextlib
import csv
import io
import re
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Generic, TypeVar
from urllib.parse import quote

import calendar_date
import file_lock
import file_presence
import whole_number
from atomic_file import refuse_unwritable, replace_text, replaced_file
from flat_text import flat_text, single_line
from github_client import (
    Clock,
    CommandResult,
    GitHubClient,
    GitHubError,
    GitHubErrorKind,
    Runner,
    Sleeper,
    graphql_failure,
    json_body,
    split_response,
    subprocess_runner,
)
from github_logins import is_login
from skill_roots import skills_directory_holding
from typed_fields import FieldError, FieldReader, describe

T = TypeVar("T")
# A search's first page, a type variable since an entry point compiles on the oldest grammar it refuses, which has no
# type parameters.
Page = TypeVar("Page")
PRINT_ALLOWED = {
    "write_report": "writes the Markdown report the skill shows the user as it is, over many lines",
}
SEARCH_PAGE_SIZE = 100
SEARCH_RESULT_CAP = 1000
# The nominal low end of a second date that falls on or before the day sliced, from before GitHub held any pull request
# or search result. The outermost slices are open-ended, so a date outside the nominal range still falls in one.
SLICE_START = date(2008, 1, 1)
SEARCH_INTERVAL = 2.1
MAX_INTERVAL = 8.0
INTERVAL_GROWTH = 1.5
RECOVERY_STREAK = 10
PAGINATION_PASSES = 3
MAX_MONTHS = 36
READ = FieldReader()
TEAM_PAGE_SIZE = 100
# A team's slug, as GitHub derives it from the team's name.
TEAM_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}")
# Any of these classic token scopes lets a token read an organization's teams.
ORG_READ_SCOPES = frozenset({"read:org", "write:org", "admin:org"})
# Each metric's history column, the Activity field that holds it, and its table heading.
METRICS = {
    "prs_authored": ("authored", "PRs authored"),
    "prs_merged": ("merged", "PRs merged"),
    "commits": ("commits", "Commits"),
    "prs_reviewed": ("prs_reviewed", "PRs reviewed"),
    "reviews_submitted": ("reviews_submitted", "Reviews submitted"),
}
DEFAULT_METRIC = "prs_merged"
# The columns of a history file written before it recorded the cap, which the report still reads.
FIRST_HISTORY_COLUMNS = ("month", "user", *METRICS, "is_partial", "captured_at")
HISTORY_COLUMNS = (*FIRST_HISTORY_COLUMNS, "capped")
# The `capped` value of a row read from a file that did not record the cap; the report searches its month again.
CAP_UNKNOWN = "unknown"
# The metrics each search a cap can truncate counts: `_monthly` names a search by its metric's heading.
CAPPED_METRICS = {heading: (metric,) for metric, (_, heading) in METRICS.items()} | {
    "Reviews": ("prs_reviewed", "reviews_submitted")
}
MONTH_LABEL = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])")
COUNT = re.compile(r"0|[1-9][0-9]*")
# How long a run waits for another that holds the history's lock, which each holds only to read and replace the file,
# and how often it looks.
LOCK_WAIT_SECONDS = 10.0
LOCK_LOOK_SECONDS = 0.05
# The longest history field a refusal quotes; a longer one is named by its length.
QUOTED_FIELD = 40
PARTIAL = {"true": True, "false": False}
# The failures of the machine, the token, or the connection rather than of one user's searches, which every later user
# would meet the same way, so a run with a history stops at the first: gh missing or unable to start, a token GitHub
# refuses, one not authorized for the organization's single sign-on, and a rate limit, a network failure, or a timeout
# the client's retries did not outlast, which each later user would only wait through again. A run goes on past every
# other kind, among them a search that came back short, `incomplete`.
RUN_STOPPING_KINDS: frozenset[GitHubErrorKind] = frozenset(
    {"prerequisite", "execution", "authentication", "sso_partial", "rate_limit", "network", "timeout"}
)

# Each review is read with its body but not its comments: GitHub records a reply to a review thread, made outside a
# review, as a COMMENTED review with a blank body that holds only the reply, which is no review, so only such a review
# has its comments read, by `REVIEW_COMMENTS_QUERY`. Reading every review's comments here would multiply what each
# search page costs against GitHub's GraphQL rate limit by the reviews it holds.
REVIEW_SEARCH_QUERY = """
query($q: String!, $user: String!, $after: String) {
  search(type: ISSUE, query: $q, first: 100, after: $after) {
    issueCount
    pageInfo { hasNextPage endCursor }
    nodes {
      ... on PullRequest {
        id
        author { login }
        reviews(author: $user, first: 100) {
          pageInfo { hasNextPage endCursor }
          nodes { id state body submittedAt }
        }
      }
    }
  }
}
"""

REVIEW_PAGE_QUERY = """
query($id: ID!, $user: String!, $after: String!) {
  node(id: $id) {
    ... on PullRequest {
      id
      reviews(author: $user, first: 100, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes { id state body submittedAt }
      }
    }
  }
}
"""

# The first comments of up to `REVIEW_BATCH` reviews, by their IDs, for whether each comment replies to a review thread.
REVIEW_COMMENTS_QUERY = """
query($ids: [ID!]!) {
  nodes(ids: $ids) {
    ... on PullRequestReview {
      id
      comments(first: 100) {
        pageInfo { hasNextPage endCursor }
        nodes { replyTo { id } }
      }
    }
  }
}
"""

# One more page of one review's comments, read when every comment read so far replies to a review thread.
REVIEW_COMMENT_PAGE_QUERY = """
query($id: ID!, $after: String!) {
  node(id: $id) {
    ... on PullRequestReview {
      id
      comments(first: 100, after: $after) {
        pageInfo { hasNextPage endCursor }
        nodes { replyTo { id } }
      }
    }
  }
}
"""
# The most reviews one `REVIEW_COMMENTS_QUERY` reads, GitHub's limit on the IDs `nodes` takes.
REVIEW_BATCH = 100


class SearchPacer:
    """Spaces search requests to stay under GitHub's search rate limits.

    It leaves at least `interval` between the end of one search request and the start of the next, widens the
    interval after each rate-limited attempt, and narrows it again after a run of clean searches.
    """

    def __init__(self, sleeper: Sleeper, clock: Clock) -> None:
        self.sleeper = sleeper
        self.clock = clock
        self.interval = SEARCH_INTERVAL
        self._last_search: float | None = None
        self._clean_searches = 0

    def before(self) -> None:
        if self._last_search is not None:
            remaining = self.interval - (self.clock() - self._last_search)
            if remaining > 0:
                self.sleeper(remaining)

    def after(self, error: GitHubError | None) -> None:
        self._last_search = self.clock()
        if error is None:
            self._clean_searches += 1
            if self._clean_searches >= RECOVERY_STREAK and self.interval > SEARCH_INTERVAL:
                self.interval = max(SEARCH_INTERVAL, self.interval / INTERVAL_GROWTH)
                self._clean_searches = 0
        elif error.kind == "rate_limit":
            self.interval = min(self.interval * INTERVAL_GROWTH, MAX_INTERVAL)
            self._clean_searches = 0


class ReportFailure(Exception):
    """A failure of the report's own rather than of a GitHub request: a history file it cannot use (`history`), a
    token without the scope reading a team needs (`scope`), or a team it cannot resolve to members (`team`)."""

    def __init__(self, message: str, kind: str) -> None:
        super().__init__(message)
        self.kind = kind


class UsersFailed(Exception):
    """The failures of a run with a history, in the order they happened: each user whose searches failed, the run
    having gone on past them, and last, when one stopped the run, a failure RUN_STOPPING_KINDS names or the history
    that could not be written."""

    def __init__(self, failures: list[GitHubError | ReportFailure]) -> None:
        super().__init__("; ".join(str(failure) for failure in failures))
        self.failures = failures


@contextmanager
def _shape_of(response: str) -> Iterator[None]:
    """Fail a field read inside the block as a malformed response, naming the field and what it held."""
    try:
        yield
    except FieldError as exc:
        raise GitHubError(f"{response} has an unexpected shape: {exc}", kind="malformed") from exc


def _search_payload(result: CommandResult) -> dict[str, Any]:
    """A REST search response, retrying one GitHub cut short."""
    with _shape_of("Search response"):
        response = READ.json_object(json_body(result), "response")
        incomplete = READ.boolean(response.get("incomplete_results"), "response.incomplete_results")
    if incomplete:
        raise GitHubError("GitHub search timed out and returned incomplete results", kind="incomplete", retryable=True)
    return response


def _graphql_payload(result: CommandResult) -> Any:
    """A GraphQL response, failing on the errors its body reports."""
    payload = json_body(result)
    problem = graphql_failure(payload)
    if problem is not None:
        raise problem
    return payload


def _next_cursor(page_info: Any, path: str, followed: set[str]) -> str | None:
    """The cursor of the next page a GraphQL connection's `pageInfo` promises, or None on its last page.

    `hasNextPage` must be a boolean and, when it promises a page, `endCursor` a string not already in `followed`, so a
    page that repeats fails instead of paging without end. The cursor is added to `followed`.
    """
    info = READ.json_object(page_info, path)
    if not READ.boolean(info.get("hasNextPage"), f"{path}.hasNextPage"):
        return None
    cursor = READ.string(info.get("endCursor"), f"{path}.endCursor")
    if cursor in followed:
        raise READ.fail(f"{path}.endCursor", "a cursor not already followed", describe(cursor))
    followed.add(cursor)
    return cursor


@dataclass(frozen=True)
class RangedSearch:
    """A search over a range of days: `template` with `{span}` set to the range, and `slice_by`, a second date
    qualifier that splits a single day still over the cap into parts. `slice_after` says which side of the day the
    second date falls on: on or after it, through `today`, or on or before it, from SLICE_START."""

    template: str
    slice_by: str
    slice_after: bool
    today: date

    def query(self, start: date, end: date) -> str:
        return self.template.replace("{span}", f"{start}..{end}")

    def slice_bounds(self, day: date) -> tuple[date, date]:
        """The nominal range of the second date of the results on `day`, which slicing halves."""
        return (day, self.today) if self.slice_after else (SLICE_START, day)

    def slice_query(self, query: str, low: date, high: date, bounds: tuple[date, date]) -> str:
        """`query` limited to the part low..high of `slice_by`, open-ended where the part reaches either of `bounds`,
        so a result whose second date lies outside them still falls in a part."""
        first = "*" if low == bounds[0] else str(low)
        last = "*" if high == bounds[1] else str(high)
        return f"{query} {self.slice_by}:{first}..{last}"


@dataclass(frozen=True)
class _Searcher(Generic[Page]):  # noqa: UP046 - an entry point compiles as the oldest grammar it refuses
    """How one kind of search reads a query's first page and its count, fetches every result given that page and
    reports whether the cap truncated them, and drops results that repeat across parts."""

    probe: Callable[[str], tuple[Page, int]]
    fetch: Callable[[str, Page], tuple[list[Any], bool]]
    distinct: Callable[[list[Any]], list[Any]]


def _search_range(  # noqa: UP047 - an entry point compiles as the oldest grammar it refuses
    searcher: _Searcher[Page], search: RangedSearch, start: date, end: date
) -> tuple[list[Any], list[str]]:
    """Search start..end, halving the range until each part fits under the cap, and slicing a single day still over it
    by `search.slice_by`. Returns the results and each day a part still exceeded the cap after slicing."""
    query = search.query(start, end)
    page, total = searcher.probe(query)
    if total > SEARCH_RESULT_CAP and start < end:
        middle = start + (end - start) // 2
        left, left_capped = _search_range(searcher, search, start, middle)
        right, right_capped = _search_range(searcher, search, middle + timedelta(days=1), end)
        return left + right, left_capped + right_capped
    bounds = search.slice_bounds(start)
    if total > SEARCH_RESULT_CAP and bounds[0] < bounds[1]:
        print(
            f"{start} matches {total} results, over the search cap; searching it again in parts by {search.slice_by}.",
            file=sys.stderr,
        )
        items, capped = _slices(searcher, search, query, bounds, bounds)
        return searcher.distinct(items), [str(start)] if capped else []
    items, capped = searcher.fetch(query, page)
    return items, [str(start)] if capped else []


def _slices(  # noqa: UP047 - an entry point compiles as the oldest grammar it refuses
    searcher: _Searcher[Page], search: RangedSearch, query: str, span: tuple[date, date], bounds: tuple[date, date]
) -> tuple[list[Any], bool]:
    """The results of `query`, a single day over the cap, in the two halves of `span`, a range of more than one day of
    `search.slice_by` within its `bounds`, each halved again while it is over the cap. Reports whether a part that is a
    single day of it still exceeded the cap.

    Parts are searched oldest first, so a result whose second date moves to today while they are searched, as an
    `updated` date does, is found again in the last part rather than missed, and the caller drops the repeat."""
    low, high = span
    middle = low + (high - low) // 2
    items: list[Any] = []
    capped = False
    for part_low, part_high in ((low, middle), (middle + timedelta(days=1), high)):
        part = search.slice_query(query, part_low, part_high, bounds)
        page, total = searcher.probe(part)
        if total > SEARCH_RESULT_CAP and part_low < part_high:
            found, part_capped = _slices(searcher, search, query, (part_low, part_high), bounds)
        else:
            found, part_capped = searcher.fetch(part, page)
        items += found
        capped = capped or part_capped
    return items, capped


class GitHubSearchClient:
    """The REST and GraphQL searches the report makes, over ejryan89-skill-core's GitHub CLI client.

    Every request reads the response headers, so GitHub's Retry-After and quota reset set the wait, and a response
    missing results from organizations the token is not SSO-authorized for fails. Searches are also paced.
    """

    def __init__(
        self, runner: Runner = subprocess_runner, sleeper: Sleeper = time.sleep, clock: Clock = time.time
    ) -> None:
        self.github = GitHubClient(runner, sleeper=sleeper, clock=clock)
        self.pacer = SearchPacer(sleeper, clock)

    @property
    def interval(self) -> float:
        return self.pacer.interval

    def _request(self, arguments: list[str], parse: Callable[[CommandResult], T], *, search: bool) -> T:
        return self.github.request(["api", *arguments], parse, headers=True, pacer=self.pacer if search else None)

    def _search_page(self, endpoint: str, query: str, page: int, per_page: int) -> dict[str, Any]:
        response = self._request(
            [f"{endpoint}?q={quote(query, safe='')}&per_page={per_page}&page={page}"], _search_payload, search=True
        )
        with _shape_of(f"Search response for {query!r}"):
            READ.array(response.get("items"), "response.items", READ.json_object)
            READ.integer(response.get("total_count"), "response.total_count", minimum=0)
        return response

    def search_all(
        self, endpoint: str, query: str, key: tuple[str, ...], first: dict[str, Any] | None = None
    ) -> tuple[list[dict[str, Any]], bool]:
        """Fetch every distinct result up to the Search API's 1000-result cap; report whether the cap truncated them.

        A pass that ends with fewer results than GitHub reported means results shifted between pages, so the
        search is repeated from the first page and fails closed if it never comes out complete. Commit search can
        legitimately list one commit in several repositories, so only pull request searches must be distinct.
        """
        repeats_allowed = endpoint == "search/commits"
        found = expected = 0
        for attempt in range(PAGINATION_PASSES):
            payload = (
                first if first is not None and attempt == 0 else self._search_page(endpoint, query, 1, SEARCH_PAGE_SIZE)
            )
            items: list[dict[str, Any]] = []
            page = 1
            while True:
                batch = payload["items"]
                items.extend(batch)
                expected = min(payload["total_count"], SEARCH_RESULT_CAP)
                if len(batch) < SEARCH_PAGE_SIZE or len(items) >= expected:
                    break
                page += 1
                payload = self._search_page(endpoint, query, page, SEARCH_PAGE_SIZE)
            unique = _unique(items, key, "Search")
            found = min(len(items), SEARCH_RESULT_CAP) if repeats_allowed else len(unique)
            if found >= expected:
                return unique[:SEARCH_RESULT_CAP], payload["total_count"] > SEARCH_RESULT_CAP
        raise GitHubError(_shortfall(query, found, expected), kind="incomplete")

    def search_range(
        self, endpoint: str, search: RangedSearch, start: date, end: date, key: tuple[str, ...]
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """Search start..end, halving the range until each part fits under the cap and slicing a single day still over
        it by a second date. Returns the items and each day a part still exceeded the cap after slicing."""

        def probe(query: str) -> tuple[dict[str, Any], int]:
            first = self._search_page(endpoint, query, 1, SEARCH_PAGE_SIZE)
            return first, first["total_count"]

        def fetch(query: str, first: dict[str, Any]) -> tuple[list[Any], bool]:
            return self.search_all(endpoint, query, key, first)

        return _search_range(_Searcher(probe, fetch, lambda items: _unique(items, key, "Search")), search, start, end)

    def token_scopes(self) -> frozenset[str] | None:
        """The classic OAuth scopes of gh's token, or None when GitHub names none, as for a fine-grained token."""

        def parse(result: CommandResult) -> frozenset[str] | None:
            scopes = split_response(result.stdout).headers.get("x-oauth-scopes")
            return None if scopes is None else frozenset(part.strip() for part in scopes.split(",") if part.strip())

        return self.github.request(["api", "-i", "user"], parse)

    def team_members(self, org: str, team: str) -> list[str]:
        """The logins of the team's current members, refusing a token whose scopes cannot read the organization's
        teams before asking, and a team GitHub does not show or that has no members."""
        scopes = self.token_scopes()
        if scopes is not None and not scopes & ORG_READ_SCOPES:
            raise ReportFailure(
                f"Reading the members of team {org}/{team} needs the read:org scope, which the gh token lacks; "
                "run gh auth refresh -s read:org and rerun",
                "scope",
            )
        logins: list[str] = []
        page = 1
        try:
            while True:
                batch = self._request(
                    [f"orgs/{org}/teams/{team}/members?per_page={TEAM_PAGE_SIZE}&page={page}"],
                    _member_logins,
                    search=False,
                )
                known = {login.casefold() for login in logins}
                new = [login for login in batch if login.casefold() not in known]
                if batch and not new:
                    raise GitHubError(f"Page {page} of team {org}/{team} repeats earlier members", kind="malformed")
                logins.extend(new)
                if len(batch) < TEAM_PAGE_SIZE:
                    break
                page += 1
        except GitHubError as exc:
            if exc.kind not in ("not_found", "forbidden"):
                raise
            raise ReportFailure(
                f"Team {org}/{team} was not found, or the gh token cannot see it: {exc}; check the team's slug",
                "team",
            ) from exc
        if not logins:
            raise ReportFailure(f"Team {org}/{team} has no members", "team")
        return logins

    def graphql(self, query: str, variables: Mapping[str, str | list[str]], *, search: bool = False) -> dict[str, Any]:
        """The `data` of one GraphQL request. A variable given as a list is passed as an array, one `name[]` field for
        each item, as `gh api` builds one."""
        arguments = ["graphql", "-f", f"query={query}"]
        for name, value in variables.items():
            if isinstance(value, str):
                arguments.extend(["-f", f"{name}={value}"])
            else:
                for item in value:
                    arguments.extend(["-f", f"{name}[]={item}"])
        payload = self._request(arguments, _graphql_payload, search=search)
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            raise GitHubError("GraphQL response has no data", kind="malformed")
        return data

    def _graphql_search_page(self, query: str, user: str, after: str | None) -> dict[str, Any]:
        variables = {"q": query, "user": user}
        if after is not None:
            variables["after"] = after
        data = self.graphql(REVIEW_SEARCH_QUERY, variables, search=True)
        with _shape_of(f"GraphQL search for {query!r}"):
            search = READ.json_object(data.get("search"), "data.search")
            READ.integer(search.get("issueCount"), "data.search.issueCount", minimum=0)
            READ.array(search.get("nodes"), "data.search.nodes")
            READ.json_object(search.get("pageInfo"), "data.search.pageInfo")
        return search

    def graphql_search_range(
        self, search: RangedSearch, user: str, start: date, end: date
    ) -> tuple[list[Any], list[str]]:
        """GraphQL counterpart of `search_range`, returning pull request nodes with the user's reviews inline."""

        def probe(query: str) -> tuple[dict[str, Any], int]:
            page = self._graphql_search_page(query, user, None)
            return page, page["issueCount"]

        def fetch(query: str, page: dict[str, Any]) -> tuple[list[Any], bool]:
            return self._graphql_search_all(query, user, page)

        return _search_range(_Searcher(probe, fetch, _distinct_pull_requests), search, start, end)

    def _graphql_search_all(self, query: str, user: str, page: dict[str, Any]) -> tuple[list[Any], bool]:
        """Every distinct pull request of a GraphQL search up to the cap, given its first page; reports whether the cap
        truncated them. A pass that comes out short is repeated from the first page, as `search_all` repeats one."""
        unique: list[Any] = []
        expected = 0
        for attempt in range(PAGINATION_PASSES):
            if attempt:
                page = self._graphql_search_page(query, user, None)
            nodes = list(page["nodes"])
            followed: set[str] = set()
            while True:
                with _shape_of(f"GraphQL search for {query!r}"):
                    cursor = _next_cursor(page["pageInfo"], "data.search.pageInfo", followed)
                if cursor is None or len(nodes) >= SEARCH_RESULT_CAP:
                    break
                page = self._graphql_search_page(query, user, cursor)
                nodes.extend(page["nodes"])
            expected = min(page["issueCount"], SEARCH_RESULT_CAP)
            unique = _distinct_pull_requests(nodes)
            if len(unique) >= expected:
                return unique[:SEARCH_RESULT_CAP], page["issueCount"] > SEARCH_RESULT_CAP
        raise GitHubError(_shortfall(query, len(unique), expected), kind="incomplete")


def _member_logins(result: CommandResult) -> list[str]:
    """The logins on one page of a team's members."""
    with _shape_of("Team members response"):
        members = READ.array(json_body(result), "response", READ.json_object)
        logins = [READ.string(member.get("login"), f"response[{index}].login") for index, member in enumerate(members)]
    for login in logins:
        if not is_login(login):
            raise GitHubError(f"Team members response names {login!r}, which is not a GitHub login", kind="malformed")
    return logins


def _shortfall(query: str, found: int, expected: int) -> str:
    return (
        f"Search for {query!r} returned {found} distinct results but GitHub reported {expected} after "
        f"{PAGINATION_PASSES} attempts; results changed during pagination, so rerun the report"
    )


def _distinct_pull_requests(nodes: list[Any]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for node in nodes:
        node_id = node.get("id") if isinstance(node, dict) else None
        if not isinstance(node_id, str):
            raise GitHubError("Review search returned a result that is not a readable pull request", kind="forbidden")
        if node_id not in seen:
            seen.add(node_id)
            unique.append(node)
    return unique


def months_window(today: date, months: int) -> list[date]:
    """First day of each of the last `months` calendar months, ending with today's month."""
    year, month = today.year, today.month
    firsts: list[date] = []
    for _ in range(months):
        firsts.append(date(year, month, 1))
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
    return list(reversed(firsts))


def month_label(value: date) -> str:
    return f"{value:%Y-%m}"


def _utc_date(value: Any, path: str) -> date:
    """The UTC date of an ISO 8601 time that states its offset or `Z`.

    A timestamp without one is refused: read in the machine's zone, the same text would fall in a different month
    depending on where the report runs.
    """
    moment = calendar_date.utc_moment(value, offset_required=True) if isinstance(value, str) else None
    if moment is None:
        raise READ.fail(path, calendar_date.MOMENT_WITH_OFFSET, describe(value))
    return moment.date()


@dataclass
class Activity:
    months: list[str]
    authored: dict[str, int]
    merged: dict[str, int]
    commits: dict[str, int]
    prs_reviewed: dict[str, int]
    reviews_submitted: dict[str, int]
    prs_reviewed_total: int
    capped: dict[str, list[str]] = field(default_factory=dict)

    def counts(self, name: str) -> dict[str, int]:
        """The monthly counts of the field a METRICS entry names."""
        return {
            "authored": self.authored,
            "merged": self.merged,
            "commits": self.commits,
            "prs_reviewed": self.prs_reviewed,
            "reviews_submitted": self.reviews_submitted,
        }[name]


def _field(item: Any, path: tuple[str, ...]) -> Any:
    value = item
    for key in path:
        value = value.get(key) if isinstance(value, dict) else None
    return value


def _unique(items: list[dict[str, Any]], key: tuple[str, ...], context: str) -> list[dict[str, Any]]:
    """Drop repeats that appear when results shift between pages or a commit exists in several repositories."""
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for item in items:
        identity = _field(item, key)
        if not isinstance(identity, str):
            raise GitHubError(f"{context} search result has no {'.'.join(key)}", kind="malformed")
        if identity not in seen:
            seen.add(identity)
            unique.append(item)
    return unique


def _monthly(
    client: GitHubSearchClient,
    endpoint: str,
    search: RangedSearch,
    spans: list[tuple[date, date]],
    labels: list[str],
    date_path: tuple[str, ...],
    key: tuple[str, ...],
    column: str,
    capped: dict[str, list[str]],
) -> dict[str, int]:
    """Count search results per UTC month of `labels` by the timestamp at `date_path`, searching each span once."""
    counts = dict.fromkeys(labels, 0)
    items: list[dict[str, Any]] = []
    for start, end in spans:
        found, truncated = client.search_range(endpoint, search, start, end, key)
        items += found
        if truncated:
            capped.setdefault(column, []).extend(truncated)
    for item in items:
        with _shape_of(f"{column} result {_field(item, key)}"):
            label = month_label(_utc_date(_field(item, date_path), ".".join(date_path)))
        if label in counts:
            counts[label] += 1
    return counts


def _review_connection(node: Any, node_id: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """One page of a pull request's reviews and its `pageInfo`. A missing connection means the token cannot read the
    pull request; a review that is not an object is malformed."""
    reviews = node.get("reviews") if isinstance(node, dict) else None
    if (
        not isinstance(reviews, dict)
        or not isinstance(reviews.get("nodes"), list)
        or not isinstance(reviews.get("pageInfo"), dict)
    ):
        raise GitHubError(f"Pull request {node_id} is not readable with this token", kind="forbidden")
    with _shape_of(f"Reviews of pull request {node_id}"):
        return READ.array(reviews["nodes"], "reviews.nodes", READ.json_object), reviews["pageInfo"]


@dataclass(frozen=True)
class SubmittedReview:
    """One review of the user's that is not pending: its ID, the UTC day GitHub says it was submitted, and whether it
    is a review without its comments read, as a decision or a review with a body is. A COMMENTED review with a blank
    body is one only when a comment of it starts a review thread, since GitHub records a reply to a thread, made
    outside a review, as such a review holding only the reply."""

    review_id: str
    day: date
    told: bool


def _submitted_reviews(reviews: list[dict[str, Any]], node_id: str, start: date) -> list[SubmittedReview]:
    """The reviews that are not pending, a pending review having no submission yet, and were submitted on or after
    `start`, the first day of the earliest month counted."""
    found: list[SubmittedReview] = []
    with _shape_of(f"Reviews of pull request {node_id}"):
        for index, review in enumerate(reviews):
            path = f"reviews.nodes[{index}]"
            state = READ.string(review.get("state"), f"{path}.state")
            if state == "PENDING":
                continue
            day = _utc_date(review.get("submittedAt"), f"{path}.submittedAt")
            review_id = READ.string(review.get("id"), f"{path}.id")
            body = READ.string(review.get("body"), f"{path}.body", empty=True)
            if day >= start:
                found.append(SubmittedReview(review_id, day, state != "COMMENTED" or bool(body.strip())))
    return found


def _is_reply(value: object, path: str) -> bool:
    """Whether one comment of a review replies to a review thread rather than starting one."""
    comment = READ.json_object(value, path, required=("replyTo",))
    return READ.optional(READ.json_object, comment["replyTo"], f"{path}.replyTo") is not None


def _starts_thread(client: GitHubSearchClient, review_id: str, node: Any, path: str) -> bool:
    """Whether a comment of the review starts a review thread, from `node`, the review with its first comments as read
    at `path`, reading more of its comments while every one read replies to a thread and GitHub holds more. Fails
    closed: a review GitHub does not return, or comments of an unexpected shape, raise rather than count as no
    review."""
    followed: set[str] = set()
    while True:
        if node is None:
            raise GitHubError(f"Review {review_id} is not readable with this token", kind="forbidden")
        with _shape_of(f"Comments of review {review_id}"):
            review = READ.json_object(node, path, required=("id", "comments"))
            if review["id"] != review_id:
                raise READ.fail(f"{path}.id", f"the review asked for, {review_id}", describe(review["id"]))
            comments = READ.json_object(review["comments"], f"{path}.comments")
            cursor = _next_cursor(comments.get("pageInfo"), f"{path}.comments.pageInfo", followed)
            replies = READ.array(comments.get("nodes"), f"{path}.comments.nodes", _is_reply)
        if not all(replies):
            return True
        if cursor is None:
            return False
        data = client.graphql(REVIEW_COMMENT_PAGE_QUERY, {"id": review_id, "after": cursor})
        node, path = data.get("node"), "data.node"


def _thread_starters(client: GitHubSearchClient, review_ids: list[str]) -> set[str]:
    """The IDs among `review_ids` of the reviews with a comment that starts a review thread, read `REVIEW_BATCH`
    reviews at a time. A failed read, or an answer that does not hold each review asked for, raises, failing the user,
    rather than count or drop a review."""
    starters: set[str] = set()
    for offset in range(0, len(review_ids), REVIEW_BATCH):
        batch = review_ids[offset : offset + REVIEW_BATCH]
        data = client.graphql(REVIEW_COMMENTS_QUERY, {"ids": batch})
        with _shape_of("Review comments"):
            nodes = READ.array(data.get("nodes"), "data.nodes")
        if len(nodes) != len(batch):
            raise GitHubError(
                f"Review comments returned {len(nodes)} reviews for the {len(batch)} asked", kind="malformed"
            )
        for index, (review_id, node) in enumerate(zip(batch, nodes, strict=True)):
            if _starts_thread(client, review_id, node, f"data.nodes[{index}]"):
                starters.add(review_id)
    return starters


def _author_login(node: dict[str, Any], node_id: str) -> str | None:
    """The pull request author's login, or None for an author GitHub no longer has, such as a deleted account."""
    with _shape_of(f"Pull request {node_id}"):
        author = READ.optional(READ.json_object, node.get("author"), "author")
        return None if author is None else READ.string(author.get("login"), "author.login")


def _review_dates(
    client: GitHubSearchClient, org: str, user: str, start: date, today: date, capped: dict[str, list[str]]
) -> dict[str, list[date]]:
    """Submission dates, on or after `start`, of the user's reviews, per pull request someone else authored and updated
    from `start` through `today`. A reply to a review thread, made outside a review, is not one: a COMMENTED review
    with a blank body counts only when `_thread_starters` finds a comment of it that starts a thread."""
    search = RangedSearch(
        f"org:{org} reviewed-by:{user} -author:{user} is:pr updated:{{span}}", "created", slice_after=False, today=today
    )
    nodes, truncated = client.graphql_search_range(search, user, start, today)
    if truncated:
        capped.setdefault("Reviews", []).extend(truncated)
    submitted: dict[str, list[SubmittedReview]] = {}
    for node in nodes:
        node_id = node.get("id") if isinstance(node, dict) else None
        if not isinstance(node_id, str):
            raise GitHubError("Review search returned a result that is not a readable pull request", kind="forbidden")
        login = _author_login(node, node_id)
        if node_id in submitted or (login is not None and login.casefold() == user.casefold()):
            continue
        reviews, page_info = _review_connection(node, node_id)
        followed: set[str] = set()
        while True:
            with _shape_of(f"Reviews of pull request {node_id}"):
                cursor = _next_cursor(page_info, "reviews.pageInfo", followed)
            if cursor is None:
                break
            data = client.graphql(REVIEW_PAGE_QUERY, {"id": node_id, "user": user, "after": cursor})
            more, page_info = _review_connection(data.get("node"), node_id)
            reviews = reviews + more
        submitted[node_id] = _submitted_reviews(reviews, node_id, start)
    untold = [review.review_id for reviews in submitted.values() for review in reviews if not review.told]
    starters = _thread_starters(client, untold)
    return {
        node_id: [review.day for review in reviews if review.told or review.review_id in starters]
        for node_id, reviews in submitted.items()
    }


def month_spans(firsts: list[date], today: date) -> list[tuple[date, date]]:
    """Each run of consecutive months among `firsts`, the first days of months in order, as its first day and its
    last, which is today for the current month."""
    spans: list[tuple[date, date]] = []
    for first in firsts:
        following = date(first.year + first.month // 12, first.month % 12 + 1, 1)
        last = min(following - timedelta(days=1), today)
        if spans and spans[-1][1] + timedelta(days=1) == first:
            spans[-1] = (spans[-1][0], last)
        else:
            spans.append((first, last))
    return spans


def collect_activity(
    client: GitHubSearchClient, org: str, user: str, months: int, today: date, pulled: list[str] | None = None
) -> Activity:
    """The user's activity in each of the last `months` months, or only in those of them `pulled` names. The searches
    by a date cover only those months, one range for each run of consecutive ones. The review search finds pull
    requests by their last update, which can follow a review's month, so it covers every pull request updated from
    the first of those months through today, and counts only the reviews submitted in those months."""
    window = months_window(today, months)
    labels = [month_label(first) for first in window if pulled is None or month_label(first) in pulled]
    spans = month_spans([first for first in window if month_label(first) in labels], today)
    capped: dict[str, list[str]] = {}
    authored = _monthly(
        client,
        "search/issues",
        RangedSearch(f"org:{org} author:{user} is:pr created:{{span}}", "updated", slice_after=True, today=today),
        spans,
        labels,
        ("created_at",),
        ("node_id",),
        "PRs authored",
        capped,
    )
    merged = _monthly(
        client,
        "search/issues",
        RangedSearch(
            f"org:{org} author:{user} is:pr is:merged merged:{{span}}", "created", slice_after=False, today=today
        ),
        spans,
        labels,
        ("pull_request", "merged_at"),
        ("node_id",),
        "PRs merged",
        capped,
    )
    commits = _monthly(
        client,
        "search/commits",
        RangedSearch(f"org:{org} author:{user} author-date:{{span}}", "committer-date", slice_after=True, today=today),
        spans,
        labels,
        ("commit", "author", "date"),
        ("sha",),
        "Commits",
        capped,
    )
    prs_reviewed = dict.fromkeys(labels, 0)
    reviews_submitted = dict.fromkeys(labels, 0)
    reviewed_in_window: set[str] = set()
    for node_id, dates in _review_dates(client, org, user, spans[0][0], today, capped).items():
        months_touched: set[str] = set()
        for value in dates:
            label = month_label(value)
            if label in reviews_submitted:
                reviews_submitted[label] += 1
                months_touched.add(label)
        for label in months_touched:
            prs_reviewed[label] += 1
        if months_touched:
            reviewed_in_window.add(node_id)
    return Activity(labels, authored, merged, commits, prs_reviewed, reviews_submitted, len(reviewed_in_window), capped)


def render_report(activity: Activity, org: str, user: str, today: date) -> str:
    columns = tuple(field for field, _ in METRICS.values())
    lines = [
        f"## GitHub activity for {user} in {org}",
        "",
        f"{activity.months[0]} through {today.isoformat()}. "
        "All dates and months are UTC; the current month is partial.",
        "",
        "| Month | PRs authored | PRs merged | Commits | PRs reviewed | Reviews submitted |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for label in activity.months:
        values = " | ".join(str(activity.counts(column)[label]) for column in columns)
        lines.append(f"| {label} | {values} |")
    totals = [sum(activity.counts(column).values()) for column in columns]
    totals[3] = activity.prs_reviewed_total
    lines.append(f"| **Total** | {' | '.join(f'**{value}**' for value in totals)} |")
    lines += [
        "",
        "Notes:",
        f"- PRs reviewed counts distinct pull requests {user} reviewed in each month; a pull request reviewed in two "
        "months appears in both, but only once in the total. Reviews submitted counts every submitted review, "
        "including re-reviews and comment-only reviews, but not a reply to a review thread made outside a review, "
        f"though GitHub records one as a review. Reviews on {user}'s own pull requests are excluded.",
        f"- Commits counts distinct default-branch commits whose author email is linked to {user}'s account.",
    ]
    lines.append(
        f"- Counts cover only {org} repositories the current token can read; GitHub search omits other "
        "repositories without reporting an error."
    )
    lines += _cap_warnings(activity.capped, "")
    return "\n".join(lines) + "\n"


def _cap_warnings(capped: dict[str, list[str]], whose: str) -> list[str]:
    """A WARNING note for each search the Search API's cap truncated; `whose` names the user in a group."""
    lines: list[str] = []
    for column, days in sorted(capped.items()):
        if column == "Reviews":
            lines.append(
                f"- WARNING: {whose}the review search exceeded GitHub's 1000-result Search API cap for pull requests "
                f"last updated on {', '.join(days)}. Their reviews can fall in any month, so PRs reviewed and "
                "Reviews submitted may be undercounted in every month and in both totals."
            )
        else:
            lines.append(
                f"- WARNING: {whose}{column} for {', '.join(days)} exceeded GitHub's 1000-result Search API cap; "
                "those counts are lower than the true totals."
            )
    return lines


@dataclass(frozen=True)
class HistoryRow:
    """One month of one user's activity in the history file."""

    month: str
    user: str
    counts: dict[str, int]  # keyed by metric
    is_partial: bool
    captured_at: str
    capped: tuple[str, ...] | None  # the metrics a search cap truncated, or None when the file did not record it


History = dict[tuple[str, str], HistoryRow]  # keyed by month and casefolded login


def _history_key(month: str, user: str) -> tuple[str, str]:
    return month, user.casefold()


def _capped_field(value: str) -> tuple[str, ...] | None:
    """The metrics a row's `capped` field names, in METRICS order, or None for CAP_UNKNOWN; ValueError otherwise."""
    if value == CAP_UNKNOWN:
        return None
    metrics = tuple(value.split(" ")) if value else ()
    if metrics != tuple(metric for metric in METRICS if metric in metrics):
        raise ValueError(value)
    return metrics


def _history_row(fields: list[str], line: int, path: Path, columns: tuple[str, ...]) -> HistoryRow:
    """One data row of a history file with `columns`, refusing any field that is not what the report writes."""

    def refuse(what: str) -> ReportFailure:
        return ReportFailure(f"History file {path} line {line} {what}; fix or move the file and rerun", "history")

    if len(fields) != len(columns):
        raise refuse(f"has {len(fields)} fields, not {len(columns)}")
    capped_text = fields[-1] if columns == HISTORY_COLUMNS else CAP_UNKNOWN
    month, user, *counts, partial, captured_at = fields[: len(FIRST_HISTORY_COLUMNS)]
    if not MONTH_LABEL.fullmatch(month):
        raise refuse(f"has month {_quoted(month)}, not YYYY-MM")
    if not is_login(user):
        raise refuse(f"has user {_quoted(user)}, not a GitHub login")
    counted: dict[str, int] = {}
    for metric, count in zip(METRICS, counts, strict=True):
        not_a_count = refuse(f"has {metric} {_quoted(count)}, not a count")
        if not COUNT.fullmatch(count):
            raise not_a_count
        counted[metric] = whole_number.read(count, not_a_count)
    if partial not in PARTIAL:
        raise refuse(f"has is_partial {_quoted(partial)}, not true or false")
    try:
        _utc_date(captured_at, "captured_at")
    except FieldError:
        raise refuse(f"has captured_at {_quoted(captured_at)}, not {calendar_date.MOMENT_WITH_OFFSET}") from None
    try:
        capped = _capped_field(capped_text)
    except ValueError:
        raise refuse(f"has capped {_quoted(capped_text)}, not {CAP_UNKNOWN} or metrics in the header's order") from None
    return HistoryRow(month, user, counted, PARTIAL[partial], captured_at, capped)


def _quoted(field: str) -> str:
    """A history field as a refusal names it: quoted when it is short, else by its length."""
    return repr(field) if len(field) <= QUOTED_FIELD else f"of {len(field)} characters"


@contextmanager
def _history_lock(path: Path) -> Iterator[None]:
    """Hold the lock of the history at `path` for the block, waiting up to LOCK_WAIT_SECONDS for another run to let it
    go, or raise a ReportFailure when it is not taken.

    The lock is of the file `.<name>.lock` beside the history, or beside the file a link there leads to. A folder of
    the user's own would hold it elsewhere, but which folder that is depends on a run's environment and account, so two
    runs could each take a lock of their own."""
    try:
        target = replaced_file(path)[0]
    except OSError as exc:
        raise _unwritable(path, exc.strerror or str(exc)) from exc
    lock = target.with_name(f".{target.name}.lock")
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        try:
            descriptor = file_lock.take(lock)
        except file_lock.FileLockError as exc:
            if exc.unsupported:
                # No run can hold a lock the file system does not offer, so the file is no one's.
                with contextlib.suppress(OSError):
                    lock.unlink()
            step = file_lock.refusal_step(exc, "a history", "the history")
            raise _unwritable(path, f"cannot lock {lock}: {exc.strerror or exc}; {step}") from exc
        except OSError as exc:
            raise _unwritable(path, f"cannot open its lock {lock}: {exc.strerror or exc}") from exc
        if descriptor is not None:
            break
        if time.monotonic() >= deadline:
            raise _unwritable(path, "another run of this report is writing it; rerun once that run has ended")
        time.sleep(LOCK_LOOK_SECONDS)
    try:
        yield
    finally:
        file_lock.release(descriptor, lock)


def _unwritable(path: Path, reason: str) -> ReportFailure:
    return ReportFailure(f"History file {path} cannot be written: {reason}", "history")


def history_to_extend(path: Path) -> History:
    """read_history's rows of a history the run then writes to, refused before GitHub is asked when the write would be:
    a link at `path` that leads to nothing, a read-only file, a folder that takes no new file, or a lock that cannot
    be taken."""
    history = read_history(path)
    try:
        refuse_unwritable(replaced_file(path)[0])
    except OSError as exc:
        raise _unwritable(path, exc.strerror or str(exc)) from exc
    with _history_lock(path):
        return history


def read_history(path: Path) -> History:
    """The rows of the history file at `path`; a file that does not exist yet, or is empty, holds none.

    A file written before the report recorded the cap has no `capped` column; its rows read with `capped` None.
    Anything but a regular file at `path`, such as a FIFO, whose read would block until a writer came, is refused by
    its kind before anything opens it.
    """
    try:
        if not file_presence.is_present(path):
            return {}
        data = path.read_bytes()
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise ReportFailure(f"History file {path} cannot be read: {exc.strerror or exc}", "history") from exc
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ReportFailure(f"History file {path} is not UTF-8 text", "history") from None
    try:
        records = list(csv.reader(io.StringIO(text, newline="")))
    except csv.Error as exc:
        raise ReportFailure(f"History file {path} is not CSV the report wrote: {exc}", "history") from exc
    if not records:
        return {}
    columns = tuple(records[0])
    if columns not in (HISTORY_COLUMNS, FIRST_HISTORY_COLUMNS):
        raise ReportFailure(
            f"History file {path} does not start with the header {','.join(HISTORY_COLUMNS)}; name a history file "
            "this report wrote, or a new path",
            "history",
        )
    history: History = {}
    for line, fields in enumerate(records[1:], start=2):
        row = _history_row(fields, line, path, columns)
        key = _history_key(row.month, row.user)
        if key in history:
            raise ReportFailure(f"History file {path} line {line} repeats {row.month} for {row.user}", "history")
        history[key] = row
    return history


def render_history(history: History) -> str:
    """The history file's text: the header, then one row per month and user, sorted by both."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(HISTORY_COLUMNS)
    for row in sorted(history.values(), key=lambda row: (row.month, row.user.casefold())):
        flag = "true" if row.is_partial else "false"
        capped = CAP_UNKNOWN if row.capped is None else " ".join(row.capped)
        counts = (row.counts[metric] for metric in METRICS)
        writer.writerow([row.month, row.user, *counts, flag, row.captured_at, capped])
    return buffer.getvalue()


def months_to_pull(history: History, user: str, labels: list[str]) -> list[str]:
    """The months of `labels` to search for the user's activity: the last, which is the current, partial month, and
    each month the history lacks or captured while it was still partial, so the first run after a month ends pulls
    it again, each month a file written before the report recorded the cap holds, so its cap becomes known, and
    each month the history records as capped, so a later run, which slices a day over the cap, can count it whole. A
    closed month already in the history with no cap recorded is never searched for again."""
    pulled = []
    for label in labels:
        row = history.get(_history_key(label, user))
        if label == labels[-1] or row is None or row.is_partial or row.capped is None or row.capped:
            pulled.append(label)
    return pulled


def capped_months(activity: Activity) -> dict[str, set[str]]:
    """The metrics a search cap truncated in each of the activity's months.

    A capped day lowers the counts of its own month, except for the review search, which is by the day a pull
    request was last updated: its reviews fall on or before that day, so every month up to the day's is lowered.
    """
    capped: dict[str, set[str]] = {label: set() for label in activity.months}
    for column, days in activity.capped.items():
        for day in days:
            for label in activity.months:
                if label == day[:7] or (column == "Reviews" and label <= day[:7]):
                    capped[label].update(CAPPED_METRICS[column])
    return capped


def _rows_of(activity: Activity, user: str, labels: list[str], current: str, captured_at: str) -> History:
    """History rows for the user's months in `labels`, from this run's activity."""
    capped = capped_months(activity)
    return {
        _history_key(label, user): HistoryRow(
            label,
            user,
            {metric: activity.counts(field)[label] for metric, (field, _) in METRICS.items()},
            label == current,
            captured_at,
            tuple(metric for metric in METRICS if metric in capped[label]),
        )
        for label in labels
    }


METRIC_NOTES = {
    "prs_authored": "PRs authored counts the pull requests each user opened in the month.",
    "prs_merged": "PRs merged counts each user's pull requests merged in the month.",
    "commits": "Commits counts distinct default-branch commits whose author email is linked to each user's account.",
    "prs_reviewed": (
        "PRs reviewed counts distinct pull requests each user reviewed in the month, excluding their own and any "
        "they only replied on in review threads; a pull request reviewed in two months appears in both, and twice in "
        "the total."
    ),
    "reviews_submitted": (
        "Reviews submitted counts every review each user submitted in the month, including re-reviews and "
        "comment-only reviews, excluding reviews on their own pull requests and replies to review threads made "
        "outside a review, which GitHub records as reviews."
    ),
}


@dataclass(frozen=True)
class Comparison:
    """What a comparison table shows: `metric` for `users` over the months `labels`, from `rows`."""

    org: str
    users: list[str]
    labels: list[str]
    metric: str
    rows: History
    warnings: list[str]
    from_history: bool


def render_comparison(comparison: Comparison, today: date) -> str:
    """One table of the metric with a row per month and a column per user, then its notes."""
    users, labels, metric = comparison.users, comparison.labels, comparison.metric
    lines = [
        f"## GitHub activity in {comparison.org}: {METRICS[metric][1]}",
        "",
        f"{labels[0]} through {today.isoformat()}. All dates and months are UTC; the current month is partial.",
        "",
        f"| Month | {' | '.join(users)} |",
        f"|---|{'---:|' * len(users)}",
    ]
    totals = dict.fromkeys(users, 0)
    for label in labels:
        values = [comparison.rows[_history_key(label, user)].counts[metric] for user in users]
        for user, value in zip(users, values, strict=True):
            totals[user] += value
        lines.append(f"| {label} | {' | '.join(map(str, values))} |")
    lines.append(f"| **Total** | {' | '.join(f'**{totals[user]}**' for user in users)} |")
    lines += [
        "",
        "Notes:",
        f"- {METRIC_NOTES[metric]} Total sums the months shown.",
        f"- Counts cover only {comparison.org} repositories the current token can read; GitHub search omits other "
        "repositories without reporting an error.",
    ]
    if comparison.from_history:
        lines.append(
            "- Closed months already in the history file are read from it, not searched again, except once for each "
            "month of a file written before the report recorded GitHub's search cap; the current month and each "
            "month the history records as capped are searched on every run, and a month the history captured while "
            "it was partial once more after it ends."
        )
    lines += comparison.warnings
    return "\n".join(lines) + "\n"


def _captured_at(now: datetime) -> str:
    return now.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class Request:
    """A group report's arguments: whom to report, over how many months, on which metric, and the history file."""

    org: str
    users: list[str]
    months: int
    metric: str
    history_path: Path | None


def _record(path: Path, counted: History, began: History) -> None:
    """Lay `counted` over the rows the history file at `path` holds now, and raise a file that cannot be locked, read,
    or written as a ReportFailure. The history's lock is held from the read to the write, so a row another run wrote for
    a month and user not in `counted` is kept. Of two counts of one user's month the one saved last stands, but a
    partial count never replaces a finished one saved since this run read `began`. A finished row `began` holds too is
    replaced, since a run whose clock was ahead may have written it."""
    with _history_lock(path):
        held = read_history(path)
        finished_since = {key for key, row in held.items() if not row.is_partial and row != began.get(key)}
        saved = {key: row for key, row in counted.items() if not (row.is_partial and key in finished_since)}
        history = {**held, **saved}
        try:
            target, mode = replaced_file(path)
            replace_text(target, render_history(history), mode=mode)
        except OSError as exc:
            raise _unwritable(path, str(exc)) from exc


def compare(client: GitHubSearchClient, request: Request, history: History, now: datetime) -> Comparison:
    """Search each user's activity and merge it into `history`. A user who is not in the request keeps their rows.

    With a history file, each user's rows are written to it (`_record`) as soon as that user's searches succeed, and a
    user whose searches fail is passed over, keeping the rows they had; UsersFailed names every such user once the
    others are done, and stops the run at a failure RUN_STOPPING_KINDS names or a write that fails. Without one, the
    first user who fails ends the run."""
    today = now.astimezone(UTC).date()
    org, users, history_path = request.org, request.users, request.history_path
    labels = [month_label(first) for first in months_window(today, request.months)]
    rows = dict(history)
    warnings: list[str] = []
    failures: list[GitHubError | ReportFailure] = []
    for index, user in enumerate(users, start=1):
        pulled = months_to_pull(history, user, labels)
        print(f"Querying GitHub for {user} ({index} of {len(users)}): {len(pulled)} month(s).", file=sys.stderr)
        try:
            activity = collect_activity(client, org, user, request.months, today, pulled)
        except GitHubError as exc:
            failure = GitHubError(
                f"{user}: {exc}",
                kind=exc.kind,
                retryable=exc.retryable,
                returncode=exc.returncode,
                transient=exc.transient,
                stderr=exc.stderr,
            )
            if history_path is None:
                raise failure from exc
            if exc.kind in RUN_STOPPING_KINDS:
                raise UsersFailed([*failures, failure]) from exc
            failures.append(failure)
            print(
                f"The searches for {user} failed; their months are not recorded, and the run goes on.", file=sys.stderr
            )
            continue
        counted = _rows_of(activity, user, pulled, labels[-1], _captured_at(now))
        rows.update(counted)
        warnings += _cap_warnings(activity.capped, f"for {user}, ")
        if history_path is not None:
            try:
                _record(history_path, counted, history)
            except ReportFailure as exc:
                raise UsersFailed([*failures, exc]) from exc
            print(f"Recorded {user}'s months in {history_path}.", file=sys.stderr)
    if failures:
        raise UsersFailed(failures)
    return Comparison(org, users, labels, request.metric, rows, warnings, history_path is not None)


def _login(value: str) -> str:
    if not is_login(value):
        raise argparse.ArgumentTypeError(f"not a valid GitHub login: {value!r}")
    return value


def _team(value: str) -> str:
    if not TEAM_SLUG.fullmatch(value):
        raise argparse.ArgumentTypeError(f"not a GitHub team slug: {value!r}")
    return value


def _history_path(value: str) -> Path:
    """The history file the caller names: outside every skills directory, and in a folder that exists, since the
    report neither chooses nor creates a place for per-person data."""
    path = Path(value)
    holder = skills_directory_holding(path)
    if holder is not None:
        raise argparse.ArgumentTypeError(f"{value} is inside the skills directory {holder}; name a path outside it")
    if _is_folder(path, value):
        raise argparse.ArgumentTypeError(f"{value} is a folder; name the history file inside it")
    if not _is_folder(path.parent, value):
        # A file in the folder's place is named so, never as a folder that does not exist; a link to nothing is a
        # folder that does not exist, since nothing can be read through it.
        if file_presence.is_there(path.parent):
            raise argparse.ArgumentTypeError(f"the folder of {value} is not a folder; name a history file in a folder")
        raise argparse.ArgumentTypeError(f"the folder of {value} does not exist; the report creates no folder")
    return path


def _is_folder(path: Path, value: str) -> bool:
    """Whether a folder is at `path`, refusing a path whose stat fails with the stat's error, which `Path.is_dir`
    would read as no folder."""
    try:
        return file_presence.is_directory(path, other_is_absent=True)
    except OSError as exc:
        raise argparse.ArgumentTypeError(f"{value} cannot be examined: {exc}") from exc


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--org", type=_login, required=True)
    who = parser.add_mutually_exclusive_group(required=True)
    who.add_argument("--user", type=_login, action="append", help="a login to report; repeat it for a group")
    who.add_argument("--team", type=_team, help="the slug of an organization team, reported as its current members")
    parser.add_argument("--months", type=whole_number.argument(1, MAX_MONTHS), default=12)
    parser.add_argument("--history", type=_history_path, help="a CSV file of every run's months, kept private")
    parser.add_argument("--metric", choices=tuple(METRICS), help=f"the comparison's metric (default {DEFAULT_METRIC})")
    return parser


def _distinct(logins: list[str]) -> list[str]:
    """`logins` without repeats, compared without case as GitHub compares logins."""
    seen: set[str] = set()
    distinct: list[str] = []
    for login in logins:
        if login.casefold() not in seen:
            seen.add(login.casefold())
            distinct.append(login)
    return distinct


def write_report(report: str) -> None:
    """Write the Markdown report the skill shows the user as it is."""
    sys.stdout.write(report)


def main(
    arguments: list[str] | None = None,
    client: GitHubSearchClient | None = None,
    today: date | None = None,
    now: datetime | None = None,
) -> int:
    parser = _parser()
    options = parser.parse_args(arguments)
    users = _distinct(options.user or [])
    group = options.team is not None or len(users) > 1
    if not group and options.history is None and options.metric is not None:
        parser.error("argument --metric: needs a group (--team, or --user more than once) or --history")
    if now is None:
        now = datetime.combine(today, datetime.min.time(), UTC) if today is not None else datetime.now(UTC)
    current = now.astimezone(UTC).date()
    search = client or GitHubSearchClient()
    print(
        f"Querying GitHub for {options.months} month(s); searches are spaced {SEARCH_INTERVAL}s apart.", file=sys.stderr
    )
    try:
        if not group and options.history is None:
            activity = collect_activity(search, options.org, users[0], options.months, current)
            write_report(render_report(activity, options.org, users[0], current))
            return 0
        history = history_to_extend(options.history) if options.history is not None else {}
        if options.team is not None:
            users = search.team_members(options.org, options.team)
        comparison = compare(
            search,
            Request(options.org, users, options.months, options.metric or DEFAULT_METRIC, options.history),
            history,
            now,
        )
    except (GitHubError, ReportFailure, UsersFailed) as exc:
        for failure in exc.failures if isinstance(exc, UsersFailed) else [exc]:
            # The reason can carry gh's multi-line stderr; each FAILED line stays one line.
            print(single_line(f"FAILED {flat_text(str(failure))} [{failure.kind}]"))
        return 1
    write_report(render_comparison(comparison, current))
    return 0


if __name__ == "__main__":
    run_main(main)
