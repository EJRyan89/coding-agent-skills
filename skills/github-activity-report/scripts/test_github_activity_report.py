from __future__ import annotations

import contextlib
import csv
import errno
import io
import json
import os
import re
import runpy
import stat
import subprocess
import sys
import threading
import unittest
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any, override
from unittest import mock
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts"))

import console

import file_lock
import github_activity_report as report
from atomic_file import replace_text
from bounded_process import Finished
from github_activity_report import (
    MAX_INTERVAL,
    SEARCH_INTERVAL,
    Activity,
    GitHubSearchClient,
    RangedSearch,
    collect_activity,
    main,
    months_window,
    render_report,
)
from github_client import BACKOFF, CommandResult, GitHubError, subprocess_runner
from markdown_sections import markdown_section
from path_containment import without_extended_prefix
from skill_roots import SKILLS_ROOT
from test_permission_denial import can_deny_access, makes_file_links

# Leaves out a test that makes a symbolic link where Windows lets the account make none.
LINKABLE = pytest.mark.skipif(not makes_file_links(), reason="Windows withholds the privilege a link needs")
DENIABLE = pytest.mark.skipif(not can_deny_access(), reason="a mode refuses root nothing on Linux and macOS")

SKIP_ALLOWED = {
    "<module>": "LINKABLE leaves out a test that makes a symbolic link where "
    "test_permission_denial.makes_file_links finds that Windows withholds the privilege it needs; and DENIABLE, for "
    "root on Linux and macOS, one whose permission refuses root nothing there, so that its outcome never depends on "
    "who runs it, as test_permission_denial.can_deny_access reads the user",
}

SPAN = re.compile(r"(\d{4}-\d{2}-\d{2})\.\.(\d{4}-\d{2}-\d{2})")
# Any date range, open-ended or not, and the slice a single day over the cap ends its query with.
RANGE = re.compile(r"(\*|\d{4}-\d{2}-\d{2})\.\.(\*|\d{4}-\d{2}-\d{2})")
SLICE = re.compile(r" ([a-z-]+):(\*|\d{4}-\d{2}-\d{2})\.\.(\*|\d{4}-\d{2}-\d{2})$")
# The key of a fake result's second date, which a slice selects by; a result without one has its own day.
SLICED_ON = "_sliced_on"
SECONDARY_LIMIT = "gh: You have exceeded a secondary rate limit. (HTTP 403)"
TODAY = date(2026, 5, 20)


def ok(payload: Any, headers: str = "") -> CommandResult:
    body = json.dumps(payload)
    return CommandResult(0, f"HTTP/2.0 200 OK\n{headers}\n{body}" if headers else body, "")


def failed(stderr: str, head: str = "") -> CommandResult:
    return CommandResult(1, head, stderr)


def search_page(items: list[Any], total: object = None) -> dict[str, Any]:
    return {"total_count": len(items) if total is None else total, "incomplete_results": False, "items": items}


class Recorder:
    """A sleeper that records waits and advances a fake clock instead of sleeping."""

    def __init__(self, now: float = 1000.0) -> None:
        self.waits: list[float] = []
        self.now = now

    def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)
        self.now += seconds

    def clock(self) -> float:
        return self.now


def scripted(*responses: CommandResult) -> tuple[Callable[[Sequence[str]], CommandResult], list[list[str]]]:
    queue = list(responses)
    calls: list[list[str]] = []

    def run(arguments: Sequence[str]) -> CommandResult:
        calls.append(list(arguments))
        return queue.pop(0)

    return run, calls


def bounded(*answers: CommandResult) -> tuple[Callable[[Sequence[str]], CommandResult], list[list[str]]]:
    """A runner that answers with `answers` in turn, repeating the last, and fails a test that pages without end."""
    calls: list[list[str]] = []

    def run(arguments: Sequence[str]) -> CommandResult:
        calls.append(list(arguments))
        if len(calls) > 5:
            raise AssertionError("pagination did not stop")
        return answers[min(len(calls), len(answers)) - 1]

    return run, calls


KEY = ("id",)


def rows(count: int, start: int = 0) -> list[dict[str, str]]:
    return [{"id": f"i{index}"} for index in range(start, start + count)]


def ranged(
    template: str = "q {span}", slice_by: str = "created", slice_after: bool = False, today: date = date(2026, 1, 31)
) -> RangedSearch:
    return RangedSearch(template, slice_by, slice_after, today)


def fetch(client: GitHubSearchClient) -> int:
    return len(client.search_all("search/issues", "q", KEY)[0])


def client_for(
    run: Callable[[Sequence[str]], CommandResult], clock: float = 1000.0
) -> tuple[GitHubSearchClient, Recorder]:
    sleeper = Recorder(clock)
    return GitHubSearchClient(run, sleeper, sleeper.clock), sleeper


class WindowTests(unittest.TestCase):
    def test_window_is_calendar_aligned_and_ends_with_the_current_month(self) -> None:
        window = months_window(date(2026, 9, 30), 12)
        self.assertEqual(12, len(window))
        self.assertEqual(date(2025, 10, 1), window[0])
        self.assertEqual(date(2026, 9, 1), window[-1])

    def test_window_rolls_over_the_year(self) -> None:
        self.assertEqual([date(2025, 11, 1), date(2025, 12, 1), date(2026, 1, 1)], months_window(date(2026, 1, 15), 3))


class SearchTests(unittest.TestCase):
    def test_pagination_stops_at_a_short_page(self) -> None:
        run, calls = scripted(ok(search_page(rows(100), 150)), ok(search_page(rows(50, 100), 150)))
        client, sleeper = client_for(run)
        items, capped = client.search_all("search/issues", "org:acme author:octo", KEY)
        self.assertEqual((150, False), (len(items), capped))
        self.assertEqual(2, len(calls))
        self.assertEqual([SEARCH_INTERVAL], sleeper.waits)
        query = parse_qs(urlsplit(calls[1][-1]).query)
        self.assertEqual(["org:acme author:octo"], query["q"])
        self.assertEqual((["100"], ["2"]), (query["per_page"], query["page"]))
        self.assertEqual(["gh", "api", "-i"], calls[0][:3])

    def test_pagination_stops_when_the_total_is_reached_on_a_full_page(self) -> None:
        run, calls = scripted(ok(search_page(rows(100), 200)), ok(search_page(rows(100, 100), 200)))
        client, _ = client_for(run)
        self.assertEqual(200, len(client.search_all("search/issues", "q", KEY)[0]))
        self.assertEqual(2, len(calls))

    def test_pagination_stops_at_the_search_cap_and_reports_truncation(self) -> None:
        run, calls = scripted(*[ok(search_page(rows(100, index * 100), 2500)) for index in range(12)])
        client, _ = client_for(run)
        items, capped = client.search_all("search/commits", "q", KEY)
        self.assertEqual((1000, True), (len(items), capped))
        self.assertEqual(10, len(calls))

    def test_range_under_the_cap_is_fetched_with_one_query(self) -> None:
        github = DatedSearch({"q": [(date(2026, 1, day), {"id": str(day)}) for day in range(1, 31)]})
        client, _ = client_for(github)
        items, capped = client.search_range("search/issues", ranged(), date(2026, 1, 1), date(2026, 1, 31), KEY)
        self.assertEqual((30, []), (len(items), capped))
        self.assertEqual(["q 2026-01-01..2026-01-31"], github.queries)

    def test_range_over_the_cap_is_split_until_each_part_fits(self) -> None:
        dated = [(date(2026, 1, 1) + timedelta(days=index % 60), {"id": str(index)}) for index in range(1500)]
        github = DatedSearch({"q": dated})
        client, _ = client_for(github)
        items, capped = client.search_range("search/issues", ranged(), date(2026, 1, 1), date(2026, 3, 1), KEY)
        self.assertEqual(1500, len(items))
        self.assertEqual([], capped)
        self.assertEqual("q 2026-01-01..2026-03-01", github.queries[0])
        self.assertIn("q 2026-01-01..2026-01-30", github.queries)
        self.assertIn("q 2026-01-31..2026-03-01", github.queries)

    def test_a_single_day_over_the_cap_is_sliced_by_its_second_date(self) -> None:
        day = date(2026, 1, 5)
        dated = [
            (day, {"id": str(index), SLICED_ON: date(2010, 1, 1) + timedelta(days=2 * index)}) for index in range(2500)
        ]
        # A result whose second date moved while the day was searched is listed in two parts and counted once.
        dated.append((day, {"id": "0", SLICED_ON: date(2025, 12, 31)}))
        github = DatedSearch({"q": dated})
        client, _ = client_for(github)
        items, capped = client.search_range("search/issues", ranged(), date(2026, 1, 1), date(2026, 1, 8), KEY)
        self.assertEqual((2500, []), (len({item["id"] for item in items}), capped))
        self.assertEqual(2500, len(items), "a result found in two parts is kept once")
        sliced = [query for query in github.queries if len(RANGE.findall(query)) == 2]
        self.assertEqual("q 2026-01-05..2026-01-05 created:*..2017-01-02", sliced[0], "from 2008-01-01 to the day")
        self.assertIn("q 2026-01-05..2026-01-05 created:2017-01-03..*", sliced)
        self.assertTrue(sliced[-1].endswith("..*"), "the last part stays open-ended")
        self.assertGreater(len(sliced), 2, "a half over the cap is halved again")
        self.assertTrue(all(query.startswith("q 2026-01-05..2026-01-05 created:") for query in sliced))

    def test_a_part_still_over_the_cap_reports_its_day_as_capped(self) -> None:
        day = date(2026, 1, 5)
        crowded = [(day, {"id": f"c{index}"}) for index in range(1200)]
        spread = [
            (day, {"id": f"s{index}", SLICED_ON: date(2020, 1, 1) + timedelta(days=index)}) for index in range(300)
        ]
        github = DatedSearch({"q": crowded + spread})
        client, _ = client_for(github)
        items, capped = client.search_range("search/issues", ranged(), date(2026, 1, 1), date(2026, 1, 8), KEY)
        self.assertEqual(["2026-01-05"], capped)
        self.assertEqual(1300, len(items), "the parts under the cap are kept whole, the one over it to the cap")
        self.assertIn("q 2026-01-05..2026-01-05 created:2026-01-05..*", github.queries)

    def test_a_multi_day_part_under_the_cap_is_not_sliced(self) -> None:
        dated = [(date(2026, 1, 1) + timedelta(days=index % 8), {"id": str(index)}) for index in range(1500)]
        github = DatedSearch({"q": dated})
        client, _ = client_for(github)
        items, capped = client.search_range("search/issues", ranged(), date(2026, 1, 1), date(2026, 1, 8), KEY)
        self.assertEqual((1500, []), (len(items), capped))
        self.assertTrue(all(len(RANGE.findall(query)) == 1 for query in github.queries), github.queries)

    def test_rate_limits_widen_the_spacing_between_searches(self) -> None:
        run, _ = scripted(
            ok(search_page([])),
            failed(SECONDARY_LIMIT),
            ok(search_page([])),
            failed(SECONDARY_LIMIT),
            failed(SECONDARY_LIMIT),
            failed(SECONDARY_LIMIT),
            ok(search_page([])),
            ok(search_page([])),
        )
        client, sleeper = client_for(run)
        for _ in range(4):
            fetch(client)
        expected = [SEARCH_INTERVAL, 5.0, SEARCH_INTERVAL * 1.5, 5.0, 10.0, 20.0, MAX_INTERVAL]
        self.assertEqual(len(expected), len(sleeper.waits))
        for want, got in zip(expected, sleeper.waits, strict=True):
            self.assertAlmostEqual(want, got)

    def test_spacing_recovers_after_a_run_of_clean_searches(self) -> None:
        run, _ = scripted(failed(SECONDARY_LIMIT), *[ok(search_page([]))] * 12)
        client, _ = client_for(run)
        fetch(client)
        self.assertAlmostEqual(SEARCH_INTERVAL * 1.5, client.interval)
        for _ in range(9):
            fetch(client)
        self.assertAlmostEqual(SEARCH_INTERVAL, client.interval)

    def test_spacing_is_measured_from_the_end_of_the_previous_request(self) -> None:
        sleeper = Recorder()

        def slow(arguments: Sequence[str]) -> CommandResult:
            sleeper.now += 1.5
            return ok(search_page([]))

        client = GitHubSearchClient(slow, sleeper, sleeper.clock)
        fetch(client)
        fetch(client)
        self.assertEqual([SEARCH_INTERVAL], sleeper.waits)

    def test_graphql_searches_are_paced_but_other_graphql_requests_are_not(self) -> None:
        search = {"data": {"search": {"issueCount": 0, "pageInfo": {"hasNextPage": False}, "nodes": []}}}
        run, _ = scripted(ok(search), ok({"data": {"node": {}}}), ok(search))
        client, sleeper = client_for(run)
        client.graphql_search_range(ranged(), "octo", date(2026, 1, 1), date(2026, 1, 31))
        client.graphql("query", {"id": "PR_1"})
        client.graphql_search_range(ranged(), "octo", date(2026, 1, 1), date(2026, 1, 31))
        self.assertEqual([SEARCH_INTERVAL], sleeper.waits)

    def test_underfilled_search_is_repeated_until_complete(self) -> None:
        shifted = [ok(search_page(rows(100), 150)), ok(search_page(rows(40, 100), 150))]
        complete = [ok(search_page(rows(100), 150)), ok(search_page(rows(50, 100), 150))]
        run, calls = scripted(*shifted, *complete)
        client, _ = client_for(run)
        self.assertEqual(150, fetch(client))
        self.assertEqual(4, len(calls))

    def test_repeated_pull_requests_mean_results_shifted(self) -> None:
        duplicated = [ok(search_page(rows(100), 150)), ok(search_page(rows(50, 99), 150))]
        run, _ = scripted(*duplicated * 3)
        client, _ = client_for(run)
        with self.assertRaises(GitHubError) as context:
            fetch(client)
        self.assertEqual("incomplete", context.exception.kind)
        self.assertIn("returned 149 distinct results but GitHub reported 150", str(context.exception))

    def test_commit_search_may_list_one_commit_twice(self) -> None:
        run, calls = scripted(ok(search_page(rows(2) + rows(1), 3)))
        client, _ = client_for(run)
        items, capped = client.search_all("search/commits", "q", KEY)
        self.assertEqual((2, False, 1), (len(items), capped, len(calls)))

    def test_underfilled_commit_search_fails_closed(self) -> None:
        run, calls = scripted(*[ok(search_page(rows(2), 3))] * 3)
        client, _ = client_for(run)
        with self.assertRaises(GitHubError) as context:
            client.search_all("search/commits", "q", KEY)
        self.assertEqual("incomplete", context.exception.kind)
        self.assertEqual(3, len(calls))

    def test_underfilled_graphql_search_is_repeated_then_fails_closed(self) -> None:
        def page(nodes: int, count: int) -> CommandResult:
            return ok(
                {
                    "data": {
                        "search": {
                            "issueCount": count,
                            "pageInfo": {"hasNextPage": False},
                            "nodes": [{"id": f"PR_{index}"} for index in range(nodes)],
                        }
                    }
                }
            )

        run, calls = scripted(page(2, 3), page(3, 3))
        client, _ = client_for(run)
        nodes, capped = client.graphql_search_range(ranged(), "octo", date(2026, 1, 1), date(2026, 1, 31))
        self.assertEqual((3, [], 2), (len(nodes), capped, len(calls)))
        run, calls = scripted(*[page(2, 3)] * 3)
        client, _ = client_for(run)
        with self.assertRaises(GitHubError) as context:
            client.graphql_search_range(ranged(), "octo", date(2026, 1, 1), date(2026, 1, 31))
        self.assertEqual("incomplete", context.exception.kind)
        self.assertEqual(3, len(calls))

    def test_a_search_result_must_be_an_object(self) -> None:
        client, _ = client_for(scripted(ok(search_page([{"id": "i0"}, "i1"])))[0])
        with self.assertRaises(GitHubError) as context:
            fetch(client)
        self.assertEqual("malformed", context.exception.kind)
        self.assertIn("response.items[1] must be an object", str(context.exception))

    def test_graphql_search_page_info_must_be_typed_and_advance(self) -> None:
        def page(page_info: dict[str, Any]) -> CommandResult:
            return ok({"data": {"search": {"issueCount": 5, "pageInfo": page_info, "nodes": [{"id": "PR_1"}]}}})

        cases: dict[str, dict[str, Any]] = {
            "data.search.pageInfo.hasNextPage must be a boolean": {"hasNextPage": "false", "endCursor": None},
            "data.search.pageInfo.endCursor must be a non-empty string": {"hasNextPage": True, "endCursor": None},
            "data.search.pageInfo.endCursor must be a cursor not already followed": {
                "hasNextPage": True,
                "endCursor": "c1",
            },
        }
        calls: list[list[str]] = []
        for message, page_info in cases.items():
            run, calls = bounded(page(page_info))
            client, _ = client_for(run)
            with self.subTest(message=message), self.assertRaises(GitHubError) as context:
                client.graphql_search_range(ranged(), "octo", date(2026, 1, 1), date(2026, 1, 31))
            self.assertEqual("malformed", context.exception.kind)
            self.assertIn(message, str(context.exception))
            self.assertLessEqual(len(calls), 2)
        self.assertIn("-f", calls[1])
        self.assertIn("after=c1", calls[1], "the cursor GitHub gave is followed once, then refused when it repeats")

    def test_invalid_json_fails_closed(self) -> None:
        client, _ = client_for(scripted(CommandResult(0, "not json", ""))[0])
        with self.assertRaises(GitHubError) as context:
            fetch(client)
        self.assertEqual("malformed", context.exception.kind)


class RetryTests(unittest.TestCase):
    def test_secondary_rate_limit_backs_off_then_succeeds(self) -> None:
        run, calls = scripted(failed(SECONDARY_LIMIT), ok(search_page(rows(7))))
        client, sleeper = client_for(run)
        self.assertEqual(7, fetch(client))
        self.assertEqual([5.0], sleeper.waits)
        self.assertEqual(2, len(calls))

    def test_retry_after_header_sets_the_wait(self) -> None:
        head = "HTTP/2.0 403 Forbidden\nRetry-After: 42\r\nX-Ratelimit-Remaining: 3\r\n\r\n{}"
        client, sleeper = client_for(scripted(failed(SECONDARY_LIMIT, head), ok(search_page([], 0)))[0])
        fetch(client)
        self.assertEqual([42.0], sleeper.waits)

    def test_exhausted_quota_waits_until_the_reset_time(self) -> None:
        head = "HTTP/2.0 403 Forbidden\nX-Ratelimit-Remaining: 0\r\nX-Ratelimit-Reset: 1030\r\n\r\n{}"
        client, sleeper = client_for(scripted(failed("gh: HTTP 403", head), ok(search_page([], 0)))[0], clock=1000.0)
        fetch(client)
        self.assertEqual([31.0], sleeper.waits)

    def test_http_429_is_retried(self) -> None:
        client, sleeper = client_for(scripted(failed("gh: HTTP 429"), ok(search_page([], 0)))[0])
        fetch(client)
        self.assertEqual([5.0], sleeper.waits)

    def test_a_wait_longer_than_the_limit_fails_instead_of_sleeping(self) -> None:
        head = "HTTP/2.0 403 Forbidden\nRetry-After: 3600\r\n\r\n{}"
        client, sleeper = client_for(scripted(failed(SECONDARY_LIMIT, head))[0])
        with self.assertRaises(GitHubError) as context:
            fetch(client)
        self.assertEqual("rate_limit", context.exception.kind)
        self.assertEqual([], sleeper.waits)

    def test_exhausting_retries_raises_a_rate_limit_error(self) -> None:
        run, calls = scripted(*[failed(SECONDARY_LIMIT)] * (BACKOFF.retries + 1))
        client, sleeper = client_for(run)
        with self.assertRaises(GitHubError) as context:
            fetch(client)
        self.assertEqual("rate_limit", context.exception.kind)
        self.assertEqual([5.0, 10.0, 20.0, 40.0, 80.0], sleeper.waits)
        self.assertEqual(BACKOFF.retries + 1, len(calls))

    def test_incomplete_search_results_are_retried(self) -> None:
        incomplete = dict(search_page([], 0), incomplete_results=True)
        client, sleeper = client_for(scripted(ok(incomplete), ok(search_page(rows(1))))[0])
        self.assertEqual(1, fetch(client))
        self.assertEqual([5.0], sleeper.waits)

    def test_graphql_rate_limit_is_retried_and_other_errors_fail(self) -> None:
        limited = {"errors": [{"type": "RATE_LIMITED", "message": "slow down"}]}
        client, sleeper = client_for(scripted(ok(limited), ok({"data": {"nodes": []}}))[0])
        self.assertEqual({"nodes": []}, client.graphql("query", {"id": "PR_1"}))
        self.assertEqual([5.0], sleeper.waits)
        client, _ = client_for(scripted(ok({"errors": [{"type": "FORBIDDEN", "message": "SSO"}]}))[0])
        with self.assertRaisesRegex(GitHubError, "FORBIDDEN"):
            client.graphql("query", {"id": "PR_1"})

    def test_output_that_is_not_utf8_is_replaced_instead_of_failing(self) -> None:
        body = json.dumps(search_page([{"id": "i0", "title": "TITLE"}])).replace("TITLE", "caf\xe9")
        process = Finished(0, body.encode("latin-1"), b"")
        with mock.patch("github_client.run_bounded", return_value=process):
            items, _ = GitHubSearchClient(sleeper=Recorder()).search_all("search/issues", "q", KEY)
        self.assertEqual("caf\ufffd", items[0]["title"])

    def test_missing_cli_fails_with_prerequisite_error(self) -> None:
        with (
            mock.patch("github_client.located_command", side_effect=FileNotFoundError("gh")),
            self.assertRaises(GitHubError) as context,
        ):
            subprocess_runner(["gh", "api", "user"])
        self.assertEqual("prerequisite", context.exception.kind)


def selected(dated: dict[str, list[tuple[date, dict[str, Any]]]], query: str) -> list[dict[str, Any]]:
    """The results of `dated` that `query` selects: those of its template on a day in its span and, when it ends with
    a slice, whose SLICED_ON date, or their own day without one, falls in the slice."""
    sliced = SLICE.search(query) if len(RANGE.findall(query)) == 2 else None
    if sliced is not None:
        query = query[: sliced.start()]
    match = SPAN.search(query)
    if match is None:
        raise AssertionError(query)
    key = (query[: match.start()] + query[match.end() :]).strip()
    first, last = date.fromisoformat(match[1]), date.fromisoformat(match[2])
    found = [(day, item) for day, item in dated.get(key, []) if first <= day <= last]
    if sliced is not None:
        low = date.min if sliced[2] == "*" else date.fromisoformat(sliced[2])
        high = date.max if sliced[3] == "*" else date.fromisoformat(sliced[3])
        found = [(day, item) for day, item in found if low <= item.get(SLICED_ON, day) <= high]
    return [{name: value for name, value in item.items() if name != SLICED_ON} for _, item in found]


class DatedSearch:
    """Answers searches by filtering dated items to the query's date range, then paginating."""

    def __init__(self, dated: dict[str, list[tuple[date, dict[str, Any]]]] | None = None) -> None:
        self.dated = dated or {}
        self.queries: list[str] = []

    def __call__(self, arguments: Sequence[str]) -> CommandResult:
        if arguments[3] == "graphql":
            return self.graphql(list(arguments[4:]))
        parameters = parse_qs(urlsplit(arguments[3]).query)
        query = parameters["q"][0]
        self.queries.append(query)
        items = selected(self.dated, query)
        page, size = int(parameters["page"][0]), int(parameters["per_page"][0])
        return ok(search_page(items[(page - 1) * size : page * size], len(items)))

    def graphql(self, arguments: list[str]) -> CommandResult:
        raise AssertionError("unexpected GraphQL request")


class FakeGitHub(DatedSearch):
    def __init__(self) -> None:
        super().__init__()
        self.reviews: dict[str, list[dict[str, Any]]] = {}
        # Each review's comments, by its ID, as the comment each replies to or None for one that starts a thread, and
        # the review IDs each read of review comments asked for.
        self.comments: dict[str, list[str | None]] = {}
        self.comment_reads: list[list[str]] = []

    @override
    def graphql(self, arguments: list[str]) -> CommandResult:
        pairs = [entry.partition("=")[::2] for entry in arguments[1::2]]
        values = dict(pairs)
        if "q" in values:
            return self.search(values["q"], int(values.get("after", "0")))
        ids = [value for name, value in pairs if name == "ids[]"]
        if ids:
            self.comment_reads.append(ids)
            nodes = [{"id": review_id, "comments": comment_page(self.comments[review_id])} for review_id in ids]
            return ok({"data": {"nodes": nodes}})
        node_id = values["id"]
        second = self.reviews[node_id][1]
        return ok(
            {
                "data": {
                    "node": {
                        "id": node_id,
                        "reviews": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": second["nodes"]},
                    }
                }
            }
        )

    def search(self, query: str, offset: int) -> CommandResult:
        """GraphQL search: pull request nodes carry the user's first page of reviews; `after` is an offset."""
        self.queries.append(query)
        matches = selected(self.dated, query)
        nodes = []
        for node in matches[offset : offset + 100]:
            pages = self.reviews.get(node.get("id", ""), [{"nodes": []}])
            nodes.append(
                dict(
                    node,
                    reviews={
                        "pageInfo": {"hasNextPage": len(pages) > 1, "endCursor": "c1"},
                        "nodes": pages[0]["nodes"],
                    },
                )
            )
        more = offset + 100 < len(matches)
        return ok(
            {
                "data": {
                    "search": {
                        "issueCount": len(matches),
                        "pageInfo": {"hasNextPage": more, "endCursor": str(offset + 100) if more else None},
                        "nodes": nodes,
                    }
                }
            }
        )


def review(state: str, submitted: str, body: str = "Looks right.", review_id: str | None = None) -> dict[str, str]:
    return {"id": review_id or f"R_{state}_{submitted}", "state": state, "body": body, "submittedAt": submitted}


def comment_page(replies: list[str | None], cursor: str | None = None) -> dict[str, Any]:
    """One page of a review's comments, each replying to the comment its ID names, or starting a thread for None."""
    nodes = [{"replyTo": None if to is None else {"id": to}} for to in replies]
    return {"pageInfo": {"hasNextPage": cursor is not None, "endCursor": cursor}, "nodes": nodes}


def commit(sha: str, when: str) -> dict[str, Any]:
    return {"sha": sha, "commit": {"author": {"date": when}}}


AUTHORED = "org:acme author:octo is:pr created:"
MERGED = "org:acme author:octo is:pr is:merged merged:"
COMMITS = "org:acme author:octo author-date:"
REVIEWED = "org:acme reviewed-by:octo -author:octo is:pr updated:"


def reviews_of(page_info: dict[str, Any], nodes: list[Any], author: object = None) -> tuple[Any, list[Any]]:
    """`_review_dates` over one pull request whose every review page answers `page_info` and `nodes`."""
    connection = {"pageInfo": page_info, "nodes": nodes}
    pull = {"id": "PR_1", "author": author, "reviews": connection}
    search = {"data": {"search": {"issueCount": 1, "pageInfo": {"hasNextPage": False}, "nodes": [pull]}}}
    run, calls = bounded(ok(search), ok({"data": {"node": pull}}))
    client = GitHubSearchClient(run, Recorder())
    try:
        return report._review_dates(client, "acme", "octo", date(2026, 1, 1), date(2026, 1, 31), {}), calls
    except GitHubError as exc:
        return exc, calls


class CollectTests(unittest.TestCase):
    def fake(self) -> FakeGitHub:
        github = FakeGitHub()
        github.dated[AUTHORED] = [(date(2026, 3, 15), {"node_id": "PR_a", "created_at": "2026-03-15T10:00:00Z"})]
        github.dated[MERGED] = [
            (date(2026, 5, 2), {"node_id": "PR_a", "pull_request": {"merged_at": "2026-05-02T10:00:00Z"}}),
        ]
        github.dated[COMMITS] = [
            (date(2026, 3, 10), commit("a" * 40, "2026-03-10T12:00:00Z")),
            (date(2026, 3, 31), commit("b" * 40, "2026-03-31T22:30:00-05:00")),
            (date(2026, 3, 10), commit("a" * 40, "2026-03-10T12:00:00Z")),
        ]
        github.dated[REVIEWED] = [
            (date(2026, 4, 10), {"id": "PR_1", "author": {"login": "someone"}}),
            (date(2026, 4, 11), {"id": "PR_self", "author": {"login": "Octo"}}),
            (date(2026, 5, 3), {"id": "PR_2", "author": None}),
        ]
        github.reviews["PR_1"] = [
            {
                "nodes": [
                    review("COMMENTED", "2026-03-02T09:00:00Z"),
                    review("APPROVED", "2026-03-05T09:00:00Z"),
                    review("PENDING", "2026-04-01T09:00:00Z"),
                    review("APPROVED", "2026-04-02T09:00:00Z"),
                    review("APPROVED", "2025-12-31T23:59:00Z"),
                ]
            }
        ]
        github.reviews["PR_2"] = [
            {"nodes": [review("CHANGES_REQUESTED", "2026-05-01T09:00:00Z")]},
            {"nodes": [review("APPROVED", "2026-05-03T09:00:00Z")]},
        ]
        return github

    def collect(self, github: FakeGitHub) -> Activity:
        return collect_activity(GitHubSearchClient(github, Recorder()), "acme", "octo", 3, TODAY)

    def test_every_window_month_is_present_with_zero_defaults(self) -> None:
        activity = self.collect(self.fake())
        self.assertEqual(["2026-03", "2026-04", "2026-05"], activity.months)
        for counts in (
            activity.authored,
            activity.merged,
            activity.commits,
            activity.prs_reviewed,
            activity.reviews_submitted,
        ):
            self.assertEqual(activity.months, list(counts))

    def test_each_category_is_searched_once_for_the_whole_window(self) -> None:
        github = self.fake()
        self.collect(github)
        self.assertEqual(
            [f"{prefix}2026-03-01..2026-05-20" for prefix in (AUTHORED, MERGED, COMMITS, REVIEWED)], github.queries
        )

    def test_pull_requests_bucket_by_creation_and_merge_month(self) -> None:
        activity = self.collect(self.fake())
        self.assertEqual({"2026-03": 1, "2026-04": 0, "2026-05": 0}, activity.authored)
        self.assertEqual({"2026-03": 0, "2026-04": 0, "2026-05": 1}, activity.merged)

    def test_commits_are_deduplicated_and_bucketed_by_utc_author_date(self) -> None:
        activity = self.collect(self.fake())
        self.assertEqual({"2026-03": 1, "2026-04": 1, "2026-05": 0}, activity.commits)

    def test_reviews_count_submissions_and_distinct_pull_requests_per_month(self) -> None:
        activity = self.collect(self.fake())
        self.assertEqual({"2026-03": 2, "2026-04": 1, "2026-05": 2}, activity.reviews_submitted)
        self.assertEqual({"2026-03": 1, "2026-04": 1, "2026-05": 1}, activity.prs_reviewed)
        self.assertEqual(2, activity.prs_reviewed_total)
        self.assertEqual({}, activity.capped)

    def test_self_authored_pull_requests_are_excluded_from_reviews(self) -> None:
        github = self.fake()
        self.collect(github)
        self.assertNotIn("PR_self", github.reviews)
        self.assertTrue(all("-author:octo" in query for query in github.queries if "reviewed-by" in query))

    def test_capped_days_are_recorded_per_column(self) -> None:
        github = self.fake()
        github.dated[COMMITS] += [
            (date(2026, 4, 2), commit(f"{index:040x}", "2026-04-02T00:00:00Z")) for index in range(1001)
        ]
        activity = self.collect(github)
        self.assertEqual({"Commits": ["2026-04-02"]}, activity.capped)
        self.assertEqual(1001, activity.commits["2026-04"])
        self.assertEqual(1, activity.commits["2026-03"])

    def test_unreadable_pull_request_fails_closed(self) -> None:
        github = self.fake()
        original = github.search

        def hide_first(query: str, offset: int) -> CommandResult:
            payload = json.loads(original(query, offset).stdout)
            payload["data"]["search"]["nodes"][0] = {}
            return ok(payload)

        with mock.patch.object(github, "search", hide_first), self.assertRaises(GitHubError) as context:
            self.collect(github)
        self.assertEqual("forbidden", context.exception.kind)

    def test_review_cap_is_reported_for_both_review_columns_across_the_window(self) -> None:
        github = self.fake()
        github.dated[REVIEWED] = [
            (date(2026, 5, 20), {"id": f"PR_{index}", "author": {"login": "someone"}}) for index in range(1200)
        ]
        for index in range(1200):
            github.reviews[f"PR_{index}"] = [{"nodes": [review("APPROVED", "2026-03-15T09:00:00Z")]}]
        activity = self.collect(github)
        self.assertEqual({"Reviews": ["2026-05-20"]}, activity.capped)
        self.assertEqual(1000, activity.reviews_submitted["2026-03"])
        text = render_report(activity, "acme", "octo", TODAY)
        self.assertIn("pull requests last updated on 2026-05-20", text)
        self.assertIn("PRs reviewed and Reviews submitted may be undercounted in every month and in both totals", text)
        self.assertNotIn("Reviews for 2026-05-20", text)

    def test_a_review_day_over_the_cap_is_sliced_by_creation_date_and_counted_whole(self) -> None:
        github = self.fake()
        github.dated[REVIEWED] = [
            (
                date(2026, 5, 20),
                {
                    "id": f"PR_{index}",
                    "author": {"login": "someone"},
                    SLICED_ON: date(2019, 1, 1) + timedelta(days=index),
                },
            )
            for index in range(1200)
        ]
        for index in range(1200):
            github.reviews[f"PR_{index}"] = [{"nodes": [review("APPROVED", "2026-03-15T09:00:00Z")]}]
        activity = self.collect(github)
        self.assertEqual({}, activity.capped)
        self.assertEqual((1200, 1200), (activity.reviews_submitted["2026-03"], activity.prs_reviewed_total))
        self.assertIn(f"{REVIEWED}2026-05-20..2026-05-20 created:*..2017-03-11", github.queries)
        self.assertNotIn("WARNING", render_report(activity, "acme", "octo", TODAY))

    def test_each_search_slices_a_day_over_the_cap_by_its_own_second_date(self) -> None:
        day = date(2026, 4, 2)

        def after(index: int) -> date:
            return day + timedelta(days=index % 40)

        def before(index: int) -> date:
            return date(2018, 1, 1) + timedelta(days=index)

        # Each search's second date, the side of the day it falls on, and the two halves its slicing starts with: the
        # day through today when it follows the day, 2008-01-01 through the day when it precedes it.
        searches: dict[str, tuple[str, Callable[[int], dict[str, Any]], Callable[[int], date], tuple[str, str]]] = {
            AUTHORED: (
                "updated",
                lambda index: {"node_id": f"PR_{index}", "created_at": f"{day}T10:00:00Z"},
                after,
                ("*..2026-04-26", "2026-04-27..*"),
            ),
            MERGED: (
                "created",
                lambda index: {"node_id": f"PR_{index}", "pull_request": {"merged_at": f"{day}T10:00:00Z"}},
                before,
                ("*..2017-02-15", "2017-02-16..*"),
            ),
            COMMITS: (
                "committer-date",
                lambda index: commit(f"{index:040x}", f"{day}T10:00:00Z"),
                after,
                ("*..2026-04-26", "2026-04-27..*"),
            ),
        }
        for prefix, (qualifier, result, second, halves) in searches.items():
            github = self.fake()
            github.dated[prefix] = [(day, {**result(index), SLICED_ON: second(index)}) for index in range(1001)]
            with self.subTest(qualifier=qualifier):
                activity = self.collect(github)
                self.assertEqual({}, activity.capped)
                for half in halves:
                    self.assertIn(f"{prefix}{day}..{day} {qualifier}:{half}", github.queries)
                counts = {AUTHORED: activity.authored, MERGED: activity.merged, COMMITS: activity.commits}[prefix]
                self.assertEqual(1001, counts["2026-04"])

    def test_a_day_whose_second_date_can_only_be_that_day_is_not_sliced(self) -> None:
        github = self.fake()
        github.dated[AUTHORED] = [
            (TODAY, {"node_id": f"PR_{index}", "created_at": f"{TODAY}T10:00:00Z"}) for index in range(1001)
        ]
        activity = self.collect(github)
        self.assertEqual({"PRs authored": [str(TODAY)]}, activity.capped, "updated falls on today, which cannot split")
        self.assertFalse([query for query in github.queries if query.startswith(AUTHORED) and " updated:" in query])

    def test_review_search_splits_and_pages_past_the_cap(self) -> None:
        github = self.fake()
        github.dated[REVIEWED] = [
            (date(2026, 3, 1) + timedelta(days=index % 80), {"id": f"PR_{index}", "author": {"login": "someone"}})
            for index in range(1500)
        ]
        for index in range(1500):
            github.reviews[f"PR_{index}"] = [{"nodes": [review("APPROVED", "2026-04-15T09:00:00Z")]}]
        activity = self.collect(github)
        self.assertEqual(1500, activity.prs_reviewed_total)
        self.assertEqual({}, activity.capped)
        self.assertEqual(
            f"{REVIEWED}2026-03-01..2026-05-20", next(query for query in github.queries if "reviewed-by" in query)
        )

    def test_a_review_timestamp_must_state_its_offset(self) -> None:
        failure, _ = reviews_of({"hasNextPage": False}, [review("APPROVED", "2026-01-31T22:00:00")])
        self.assertIsInstance(failure, GitHubError)
        self.assertEqual("malformed", failure.kind)
        expected = "reviews.nodes[0].submittedAt must be an ISO 8601 time with its offset such as 2026-01-31T10:00:00Z"
        self.assertIn(expected, str(failure))
        accepted = [review("APPROVED", "2026-01-31T22:00:00Z"), review("COMMENTED", "2026-01-31T22:00:00-05:00")]
        dates, _ = reviews_of({"hasNextPage": False}, accepted)
        self.assertEqual({"PR_1": [date(2026, 1, 31), date(2026, 2, 1)]}, dates)

    def test_a_search_result_timestamp_must_state_its_offset(self) -> None:
        github = self.fake()
        github.dated[AUTHORED] = [(date(2026, 3, 31), {"node_id": "PR_a", "created_at": "2026-03-31T22:00:00"})]
        with self.assertRaises(GitHubError) as context:
            self.collect(github)
        self.assertEqual("malformed", context.exception.kind)
        expected = "created_at must be an ISO 8601 time with its offset such as 2026-01-31T10:00:00Z"
        self.assertIn(expected, str(context.exception))

    def test_search_results_without_identity_fail_closed(self) -> None:
        github = self.fake()
        github.dated[AUTHORED] = [(date(2026, 3, 15), {"created_at": "2026-03-15T10:00:00Z"})]
        with self.assertRaises(GitHubError) as context:
            self.collect(github)
        self.assertEqual("malformed", context.exception.kind)

    def test_a_pull_request_only_replied_on_counts_neither_as_reviewed_nor_as_a_review(self) -> None:
        github = self.fake()
        github.dated[REVIEWED].append((date(2026, 4, 20), {"id": "PR_3", "author": {"login": "someone"}}))
        github.reviews["PR_3"] = [
            {
                "nodes": [
                    review("COMMENTED", "2026-04-20T09:00:00Z", "", "R_reply"),
                    review("COMMENTED", "2026-04-21T09:00:00Z", " \n", "R_replies"),
                ]
            }
        ]
        github.comments.update(R_reply=["C_1"], R_replies=["C_1", "C_2"])
        activity = self.collect(github)
        self.assertEqual({"2026-03": 2, "2026-04": 1, "2026-05": 2}, activity.reviews_submitted)
        self.assertEqual({"2026-03": 1, "2026-04": 1, "2026-05": 1}, activity.prs_reviewed)
        self.assertEqual(2, activity.prs_reviewed_total)
        self.assertEqual([["R_reply", "R_replies"]], github.comment_reads)

    def test_a_comment_on_a_line_made_outside_a_review_counts_as_a_review(self) -> None:
        github = self.fake()
        github.dated[REVIEWED].append((date(2026, 4, 20), {"id": "PR_3", "author": {"login": "someone"}}))
        github.reviews["PR_3"] = [{"nodes": [review("COMMENTED", "2026-04-20T09:00:00Z", "", "R_line")]}]
        github.comments["R_line"] = [None]
        activity = self.collect(github)
        self.assertEqual({"2026-03": 2, "2026-04": 2, "2026-05": 2}, activity.reviews_submitted)
        self.assertEqual({"2026-03": 1, "2026-04": 2, "2026-05": 1}, activity.prs_reviewed)
        self.assertEqual(3, activity.prs_reviewed_total)

    def test_reviews_with_a_body_or_a_decision_are_counted_without_reading_their_comments(self) -> None:
        github = self.fake()
        self.collect(github)
        self.assertEqual([], github.comment_reads)


def sample_activity(capped: dict[str, list[str]] | None = None) -> Activity:
    months = ["2026-04", "2026-05"]
    return Activity(
        months,
        {"2026-04": 2, "2026-05": 1},
        {"2026-04": 1, "2026-05": 1},
        {"2026-04": 10, "2026-05": 0},
        {"2026-04": 3, "2026-05": 2},
        {"2026-04": 4, "2026-05": 2},
        4,
        capped or {},
    )


class RenderTests(unittest.TestCase):
    def test_counts_gives_each_metric_field_its_monthly_counts(self) -> None:
        activity = sample_activity()
        self.assertEqual(
            {
                "authored": {"2026-04": 2, "2026-05": 1},
                "merged": {"2026-04": 1, "2026-05": 1},
                "commits": {"2026-04": 10, "2026-05": 0},
                "prs_reviewed": {"2026-04": 3, "2026-05": 2},
                "reviews_submitted": {"2026-04": 4, "2026-05": 2},
            },
            {field: activity.counts(field) for field, _ in report.METRICS.values()},
        )
        with self.assertRaises(KeyError):
            activity.counts("months")

    def test_table_has_a_row_per_month_and_a_total_row(self) -> None:
        text = render_report(sample_activity(), "acme", "octo", TODAY)
        self.assertIn("| Month | PRs authored | PRs merged | Commits | PRs reviewed | Reviews submitted |", text)
        self.assertIn("| 2026-04 | 2 | 1 | 10 | 3 | 4 |", text)
        self.assertIn("| 2026-05 | 1 | 1 | 0 | 2 | 2 |", text)
        self.assertIn("| **Total** | **3** | **2** | **10** | **4** | **6** |", text)
        self.assertIn("only once in the total", text)
        self.assertIn("All dates and months are UTC", text)
        self.assertIn("Counts cover only acme repositories the current token can read", text)
        self.assertNotIn("WARNING", text)

    def test_cap_warning_appears_only_when_capped(self) -> None:
        text = render_report(sample_activity({"Commits": ["2026-04"]}), "acme", "octo", TODAY)
        self.assertIn("WARNING: Commits for 2026-04 exceeded GitHub's 1000-result Search API cap", text)


def run_report(arguments: list[str], client: GitHubSearchClient | None = None) -> tuple[int, str, str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        try:
            code = main(arguments, client, TODAY)
        except SystemExit as exit_:
            if not isinstance(exit_.code, int):
                raise AssertionError(f"exit code {exit_.code!r}") from exit_
            code = exit_.code
    return code, stdout.getvalue(), stderr.getvalue()


class MainTests(unittest.TestCase):
    def test_prints_the_report(self) -> None:
        client = GitHubSearchClient(CollectTests().fake(), Recorder())
        code, stdout, _ = run_report(["--org", "acme", "--user", "octo", "--months", "3"], client)
        self.assertEqual(0, code)
        self.assertTrue(stdout.startswith("## GitHub activity for octo in acme"))

    def test_an_enterprise_managed_login_is_reported(self) -> None:
        client = GitHubSearchClient(CollectTests().fake(), Recorder())
        code, stdout, _ = run_report(["--org", "acme", "--user", "mona-lisa_acme", "--months", "3"], client)
        self.assertEqual(0, code)
        self.assertTrue(stdout.startswith("## GitHub activity for mona-lisa_acme in acme"))

    def test_api_errors_print_a_failed_line_and_exit_1(self) -> None:
        run, _ = scripted(failed("gh: HTTP 401: Bad credentials"))
        code, stdout, stderr = run_report(["--org", "acme", "--user", "octo"], GitHubSearchClient(run, Recorder()))
        self.assertEqual((1, "FAILED gh: HTTP 401: Bad credentials [authentication]\n"), (code, stdout))
        self.assertEqual(
            "Querying GitHub for 12 month(s); searches are spaced 2.1s apart.\n",
            stderr,
            "stderr carries only progress, never the failure",
        )

    def test_a_multi_line_failure_is_one_failed_line(self) -> None:
        run, _ = scripted(failed("gh: HTTP 404: Not Found\n(https://api.github.com/search/issues)\n"))
        code, stdout, _ = run_report(["--org", "acme", "--user", "octo"], GitHubSearchClient(run, Recorder()))
        self.assertEqual(
            (1, "FAILED gh: HTTP 404: Not Found (https://api.github.com/search/issues) [not_found]\n"), (code, stdout)
        )

    def test_an_unsearchable_user_fails_with_the_reason_github_gives(self) -> None:
        reason = (
            "The listed users cannot be searched either because the users do not exist or you do not have "
            "permission to view the users."
        )
        body = json.dumps({"message": "Validation Failed", "errors": [{"message": reason, "code": "invalid"}]})
        head = "HTTP/2.0 422 Unprocessable Entity\r\nContent-Type: application/json\r\n\r\n"
        run, _ = scripted(failed("gh: Validation Failed (HTTP 422)\n", head + body))
        code, stdout, _ = run_report(["--org", "acme", "--user", "octo"], GitHubSearchClient(run, Recorder()))
        self.assertEqual((1, f"FAILED gh: Validation Failed (HTTP 422): {reason} [api]\n"), (code, stdout))

    def test_output_survives_a_console_that_cannot_encode_it(self) -> None:
        # A Windows pipe defaults to a legacy code page, and a failure quotes gh's stderr as it came. The child runs
        # the script as a program with gh replaced, so nothing reaches the network.
        script = str(Path(report.__file__).resolve())
        core = str(Path(report.__file__).resolve().parents[2] / "ejryan89-skill-core" / "scripts")
        program = (
            "import runpy, sys\n"
            f"sys.path.insert(0, {core!r})\n"
            "import bounded_process\n"
            "def fake(command, timeout, **options):\n"
            "    stderr = 'gh: HTTP 500: proxy \\u2192 upstream \\u2713'.encode()\n"
            "    return bounded_process.Finished(1, b'', stderr)\n"
            "bounded_process.run_bounded = fake\n"
            f"sys.argv = [{script!r}, '--org', 'acme', '--user', 'octo', '--months', '1']\n"
            f"runpy.run_path({script!r}, run_name='__main__')\n"
        )
        result = subprocess.run(
            [sys.executable, "-B", "-c", program],
            capture_output=True,
            env={**os.environ, "PYTHONIOENCODING": "cp1252"},
            check=False,
        )
        self.assertEqual(1, result.returncode, result.stderr.decode("utf-8", "replace"))
        self.assertEqual(["FAILED gh: HTTP 500: proxy → upstream ✓ [api]"], result.stdout.decode("utf-8").splitlines())


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({"total_count": 1}, id="no-items"),
        pytest.param({"items": []}, id="no-total"),
        pytest.param([], id="a-list"),
        pytest.param({"items": [], "total_count": "1"}, id="a-string-total"),
    ],
)
def test_malformed_search_responses_fail_closed(payload: object) -> None:
    client, _ = client_for(scripted(ok(payload))[0])
    with pytest.raises(GitHubError) as context:
        client.search_all("search/issues", "q", KEY)
    assert context.value.kind == "malformed"


COUNTS_REFUSED = [
    pytest.param(True, id="true"),
    pytest.param(False, id="false"),
    pytest.param("1", id="a-string"),
    pytest.param(1.0, id="a-float"),
    pytest.param(-1, id="negative"),
]


@pytest.mark.parametrize("count", COUNTS_REFUSED)
def test_a_search_count_must_be_a_non_negative_integer(count: object) -> None:
    client, _ = client_for(scripted(ok(search_page([], count)))[0])
    with pytest.raises(GitHubError) as context:
        client.search_all("search/issues", "q", KEY)
    assert context.value.kind == "malformed"
    assert "response.total_count must be an integer of at least 0" in str(context.value)


def test_a_search_count_that_is_a_non_negative_integer_is_read() -> None:
    client, _ = client_for(scripted(ok(search_page(rows(1), 1)))[0])
    assert fetch(client) == 1


def graphql_count_page(count: object) -> CommandResult:
    nodes = [{"id": "PR_1"}]
    return ok({"data": {"search": {"issueCount": count, "pageInfo": {"hasNextPage": False}, "nodes": nodes}}})


@pytest.mark.parametrize("count", COUNTS_REFUSED)
def test_a_graphql_search_count_must_be_a_non_negative_integer(count: object) -> None:
    client, _ = client_for(scripted(graphql_count_page(count))[0])
    with pytest.raises(GitHubError) as context:
        client.graphql_search_range(ranged(), "octo", date(2026, 1, 1), date(2026, 1, 31))
    assert context.value.kind == "malformed"
    assert "data.search.issueCount must be an integer of at least 0" in str(context.value)


def test_a_graphql_search_count_that_is_a_non_negative_integer_is_read() -> None:
    client, _ = client_for(scripted(graphql_count_page(1))[0])
    nodes, capped = client.graphql_search_range(ranged(), "octo", date(2026, 1, 1), date(2026, 1, 31))
    assert (len(nodes), capped) == (1, [])


@pytest.mark.parametrize(
    "search",
    [
        pytest.param(None, id="null"),
        pytest.param([], id="a-list"),
        pytest.param({"issueCount": 0, "pageInfo": {"hasNextPage": False}}, id="no-nodes"),
        pytest.param({"issueCount": 0, "nodes": []}, id="no-page-info"),
        pytest.param({"issueCount": 0, "pageInfo": [], "nodes": []}, id="a-list-page-info"),
    ],
)
def test_malformed_graphql_search_responses_fail_closed(search: object) -> None:
    client, _ = client_for(scripted(ok({"data": {"search": search}}))[0])
    with pytest.raises(GitHubError) as context:
        client.graphql_search_range(ranged(), "octo", date(2026, 1, 1), date(2026, 1, 31))
    assert context.value.kind == "malformed"


@pytest.mark.parametrize("value", ["true", 1, None])
def test_incomplete_results_must_be_a_boolean(value: object) -> None:
    run, calls = scripted(ok(dict(search_page([], 0), incomplete_results=value)))
    client, sleeper = client_for(run)
    with pytest.raises(GitHubError) as context:
        fetch(client)
    assert (context.value.kind, len(calls), sleeper.waits) == ("malformed", 1, [])
    assert "response.incomplete_results must be a boolean" in str(context.value)


@pytest.mark.parametrize(
    ("stderr", "kind"),
    [
        pytest.param("gh: HTTP 401: Bad credentials", "authentication", id="bad-credentials"),
        pytest.param("You are not logged into any GitHub hosts", "authentication", id="not-logged-in"),
        pytest.param(
            "gh: Resource protected by organization SAML enforcement (HTTP 403)", "forbidden", id="saml-enforcement"
        ),
        pytest.param("Only the first 1000 search results are available (HTTP 422)", "search_cap", id="search-cap"),
        pytest.param("gh: Validation Failed (HTTP 422)", "api", id="validation-failed"),
        pytest.param("gh: Not Found (HTTP 404)", "not_found", id="not-found"),
        pytest.param(
            "error connecting to api.github.com\ncheck your internet connection or https://githubstatus.com",
            "network",
            id="network",
        ),
    ],
)
def test_failures_are_classified(stderr: str, kind: str) -> None:
    client, sleeper = client_for(scripted(failed(stderr))[0])
    with pytest.raises(GitHubError) as context:
        fetch(client)
    assert kind == context.value.kind
    assert sleeper.waits == []


@pytest.mark.parametrize("request_kind", ["search", "graphql"])
def test_sso_partial_results_fail_closed(request_kind: str) -> None:
    header = "X-Github-Sso: partial-results; organizations=21955855\r\n"
    payload = search_page(rows(1)) if request_kind == "search" else {"data": {"node": {}}}
    client, sleeper = client_for(scripted(ok(payload, header))[0])

    def request() -> object:
        if request_kind == "search":
            return fetch(client)
        return client.graphql("query", {"id": "PR_1"})

    with pytest.raises(GitHubError) as context:
        request()
    assert context.value.kind == "sso_partial"
    assert "21955855" in str(context.value)
    assert sleeper.waits == []


@pytest.mark.parametrize(
    ("message", "page_info"),
    [
        ("reviews.pageInfo.hasNextPage must be a boolean", {"hasNextPage": "false"}),
        ("reviews.pageInfo.endCursor must be a non-empty string", {"hasNextPage": True, "endCursor": 7}),
        (
            "reviews.pageInfo.endCursor must be a cursor not already followed",
            {"hasNextPage": True, "endCursor": "r1"},
        ),
    ],
)
def test_review_page_info_must_be_typed_and_advance(message: str, page_info: dict[str, Any]) -> None:
    failure, calls = reviews_of(page_info, [])
    assert isinstance(failure, GitHubError)
    assert failure.kind == "malformed"
    assert message in str(failure)
    assert len(calls) <= 2


SUBMITTED = {"submittedAt": "2026-01-10T00:00:00Z"}


@pytest.mark.parametrize(
    ("message", "nodes"),
    [
        ("reviews.nodes[0] must be an object, found null", [None, dict(SUBMITTED, state="APPROVED")]),
        ("reviews.nodes[1] must be an object, found string", [dict(SUBMITTED, state="APPROVED"), "x"]),
        ("reviews.nodes[0].state must be a non-empty string, found null", [SUBMITTED]),
        ("reviews.nodes[0].state must be a non-empty string, found integer 5", [dict(SUBMITTED, state=5)]),
    ],
)
def test_a_review_must_be_an_object_with_a_state(message: str, nodes: list[Any]) -> None:
    failure, _ = reviews_of({"hasNextPage": False}, nodes)
    assert isinstance(failure, GitHubError)
    assert failure.kind == "malformed"
    assert message in str(failure)


@pytest.mark.parametrize(
    "author",
    [
        pytest.param({"login": 5}, id="a-number-login"),
        pytest.param({}, id="no-login"),
        pytest.param("octo", id="a-string"),
    ],
)
def test_a_pull_request_author_must_be_an_object_with_a_login(author: object) -> None:
    failure, _ = reviews_of({"hasNextPage": False}, [], author)
    assert isinstance(failure, GitHubError)
    assert failure.kind == "malformed"
    assert "author" in str(failure)


def read_reviews(nodes: list[Any], *answers: CommandResult) -> tuple[Any, list[list[str]]]:
    """`_review_dates` from 2026-01-01 over one pull request whose only page of reviews holds `nodes`, each GraphQL
    request after the search answered by the next of `answers`: the dates or the GitHubError raised, and the requests.
    A request past the last answer fails the test."""
    pull = {"id": "PR_1", "author": None, "reviews": {"pageInfo": {"hasNextPage": False}, "nodes": nodes}}
    search = {"data": {"search": {"issueCount": 1, "pageInfo": {"hasNextPage": False}, "nodes": [pull]}}}
    queue = [ok(search), *answers]
    calls: list[list[str]] = []

    def run(arguments: Sequence[str]) -> CommandResult:
        calls.append(list(arguments))
        if not queue:
            raise AssertionError(f"unexpected request {arguments}")
        return queue.pop(0)

    client = GitHubSearchClient(run, Recorder())
    try:
        return report._review_dates(client, "acme", "octo", date(2026, 1, 1), date(2026, 1, 31), {}), calls
    except GitHubError as exc:
        return exc, calls


def comments_of(review_id: str, replies: list[str | None], cursor: str | None = None) -> dict[str, Any]:
    return {"id": review_id, "comments": comment_page(replies, cursor)}


def first_comments(*nodes: Any) -> CommandResult:
    """The answer to a read of the first comments of several reviews by their IDs."""
    return ok({"data": {"nodes": list(nodes)}})


def more_comments(node: Any) -> CommandResult:
    """The answer to a read of one more page of one review's comments."""
    return ok({"data": {"node": node}})


def asked(call: list[str], name: str) -> list[str]:
    """The values `call` passes for the GraphQL variable `name`, an array's items for `name[]`."""
    return [entry.partition("=")[2] for entry in call if entry.partition("=")[0] == name]


BLANK = pytest.mark.parametrize("body", [pytest.param("", id="an-empty-body"), pytest.param(" \n\t", id="whitespace")])
DAY = "2026-01-12T10:00:00Z"


@BLANK
@pytest.mark.parametrize(
    ("replies", "counted"),
    [
        pytest.param(["C_0"], False, id="a-reply-to-a-thread"),
        pytest.param(["C_0", "C_1"], False, id="several-replies-submitted-together"),
        pytest.param([], False, id="no-comment-left-as-deleting-the-reply-leaves"),
        pytest.param([None], True, id="a-comment-on-a-line-made-outside-a-review"),
        pytest.param(["C_0", None], True, id="a-reply-and-a-new-thread"),
    ],
)
def test_a_commented_review_with_a_blank_body_counts_only_when_a_comment_starts_a_thread(
    body: str, replies: list[str | None], counted: bool
) -> None:
    dates, calls = read_reviews([review("COMMENTED", DAY, body, "R_1")], first_comments(comments_of("R_1", replies)))
    assert dates == {"PR_1": [date(2026, 1, 12)] if counted else []}
    assert asked(calls[1], "ids[]") == ["R_1"]


def test_a_review_with_a_body_or_a_decision_counts_without_its_comments_read() -> None:
    nodes = [
        review("COMMENTED", DAY, "Two questions inline."),
        review("APPROVED", "2026-01-13T10:00:00Z", ""),
        review("CHANGES_REQUESTED", "2026-01-14T10:00:00Z", ""),
        review("DISMISSED", "2026-01-15T10:00:00Z", ""),
    ]
    dates, calls = read_reviews(nodes)
    assert dates == {"PR_1": [date(2026, 1, day) for day in (12, 13, 14, 15)]}
    assert len(calls) == 1


def test_a_pending_review_is_neither_counted_nor_read() -> None:
    dates, calls = read_reviews([{"id": "R_1", "state": "PENDING", "body": "", "submittedAt": None}])
    assert (dates, len(calls)) == ({"PR_1": []}, 1)


def test_a_review_submitted_before_the_window_is_neither_counted_nor_read() -> None:
    nodes = [
        review("COMMENTED", "2026-01-01T02:00:00+05:00", "", "R_1"),
        review("APPROVED", "2025-12-31T23:59:00Z"),
        review("APPROVED", "2026-01-01T00:00:00Z"),
    ]
    dates, calls = read_reviews(nodes)
    assert (dates, len(calls)) == ({"PR_1": [date(2026, 1, 1)]}, 1)


@pytest.mark.parametrize(("last", "counted"), [(["C_2"], False), (["C_2", None], True)])
def test_a_review_whose_comments_read_are_all_replies_is_read_page_by_page(
    last: list[str | None], counted: bool
) -> None:
    dates, calls = read_reviews(
        [review("COMMENTED", DAY, "", "R_1")],
        first_comments(comments_of("R_1", ["C_0"], "c1")),
        more_comments(comments_of("R_1", ["C_1"], "c2")),
        more_comments(comments_of("R_1", last)),
    )
    assert dates == {"PR_1": [date(2026, 1, 12)] if counted else []}
    assert [(asked(call, "id"), asked(call, "after")) for call in calls[2:]] == [(["R_1"], ["c1"]), (["R_1"], ["c2"])]


def test_a_review_is_read_no_further_than_its_first_comment_that_starts_a_thread() -> None:
    dates, calls = read_reviews(
        [review("COMMENTED", DAY, "", "R_1")], first_comments(comments_of("R_1", ["C_0", None], "c1"))
    )
    assert (dates, len(calls)) == ({"PR_1": [date(2026, 1, 12)]}, 2)


def test_reviews_have_their_comments_read_a_hundred_at_a_time() -> None:
    ids = [f"R_{index}" for index in range(101)]
    nodes = [review("COMMENTED", DAY, "", review_id) for review_id in ids]
    replies: list[str | None] = ["C_0"]
    dates, calls = read_reviews(
        nodes,
        first_comments(*(comments_of(review_id, replies) for review_id in ids[:100])),
        first_comments(comments_of("R_100", [None])),
    )
    assert dates == {"PR_1": [date(2026, 1, 12)]}
    assert [asked(call, "ids[]") for call in calls[1:]] == [ids[:100], ids[100:]]


def test_graphql_passes_a_list_as_an_array_variable() -> None:
    run, calls = scripted(ok({"data": {}}))
    client_for(run)[0].graphql("query", {"ids": ["R_1", "R_2"], "after": "c1"})
    assert calls[0][-6:] == ["-f", "ids[]=R_1", "-f", "ids[]=R_2", "-f", "after=c1"]


NOT_FOUND = "gh: Not Found (HTTP 404)"


@pytest.mark.parametrize(
    ("answers", "kind", "message"),
    [
        pytest.param([failed(NOT_FOUND)], "not_found", "Not Found", id="a-failed-read"),
        pytest.param([ok({"data": {"nodes": None}})], "malformed", "data.nodes must be an array", id="no-nodes"),
        pytest.param([first_comments()], "malformed", "returned 0 reviews for the 1 asked", id="too-few"),
        pytest.param(
            [first_comments(None)], "forbidden", "Review R_1 is not readable with this token", id="an-unreadable-one"
        ),
        pytest.param(
            [first_comments({})], "malformed", "data.nodes[0] must be an object with fields comments, id", id="not-one"
        ),
        pytest.param(
            [first_comments(comments_of("R_2", [None]))],
            "malformed",
            'data.nodes[0].id must be the review asked for, R_1, found string "R_2"',
            id="another-review",
        ),
        pytest.param(
            [first_comments({"id": "R_1", "comments": {"nodes": [{"replyTo": None}]}})],
            "malformed",
            "data.nodes[0].comments.pageInfo must be an object, found null",
            id="no-page-info",
        ),
        pytest.param(
            [first_comments({"id": "R_1", "comments": {"pageInfo": {"hasNextPage": False}, "nodes": [{}]}})],
            "malformed",
            "data.nodes[0].comments.nodes[0] must be an object with field replyTo",
            id="a-comment-without-reply-to",
        ),
        pytest.param(
            [
                first_comments(
                    {"id": "R_1", "comments": {"pageInfo": {"hasNextPage": False}, "nodes": [{"replyTo": "C_0"}]}}
                )
            ],
            "malformed",
            "data.nodes[0].comments.nodes[0].replyTo must be an object or null",
            id="a-reply-to-that-is-no-object",
        ),
        pytest.param(
            [first_comments(comments_of("R_1", ["C_0"], "c1")), failed(NOT_FOUND)],
            "not_found",
            "Not Found",
            id="a-failed-later-page",
        ),
        pytest.param(
            [first_comments(comments_of("R_1", ["C_0"], "c1")), more_comments(None)],
            "forbidden",
            "Review R_1 is not readable with this token",
            id="an-unreadable-later-page",
        ),
        pytest.param(
            [first_comments(comments_of("R_1", ["C_0"], "c1")), more_comments(comments_of("R_1", ["C_1"], "c1"))],
            "malformed",
            "data.node.comments.pageInfo.endCursor must be a cursor not already followed",
            id="a-page-that-repeats",
        ),
    ],
)
def test_comments_that_cannot_be_read_whole_fail_the_user_rather_than_count(
    answers: list[CommandResult], kind: str, message: str
) -> None:
    failure, _ = read_reviews([review("COMMENTED", DAY, "", "R_1")], *answers)
    assert isinstance(failure, GitHubError)
    assert failure.kind == kind
    assert message in str(failure)


@pytest.mark.parametrize(
    ("node", "message"),
    [
        pytest.param(
            {"state": "APPROVED", "body": "", "submittedAt": DAY},
            "reviews.nodes[0].id must be a non-empty string, found null",
            id="no-id",
        ),
        pytest.param(
            {"id": "R_1", "state": "COMMENTED", "submittedAt": DAY},
            "reviews.nodes[0].body must be a string, found null",
            id="no-body",
        ),
        pytest.param(
            {"id": "R_1", "state": "APPROVED", "body": 5, "submittedAt": DAY},
            "reviews.nodes[0].body must be a string, found integer 5",
            id="a-body-that-is-no-string-on-a-decision",
        ),
    ],
)
def test_a_review_must_have_an_id_and_a_body(node: dict[str, Any], message: str) -> None:
    failure, calls = read_reviews([node])
    assert isinstance(failure, GitHubError)
    assert failure.kind == "malformed"
    assert message in str(failure)
    assert len(calls) == 1


@pytest.mark.parametrize(
    "arguments",
    [
        pytest.param(["--org", "acme corp", "--user", "octo"], id="an-org-with-a-space"),
        pytest.param(["--org", "acme", "--user", "octo:repo"], id="a-user-with-a-colon"),
        pytest.param(["--org", "acme", "--user", "o" * 40], id="a-user-of-40-characters"),
        pytest.param(["--org", "acme", "--user", "octo--cat"], id="a-user-with-a-double-hyphen"),
        pytest.param(["--org", "acme", "--user", "octo_"], id="a-user-ending-in-an-underscore"),
        pytest.param(["--org", "-acme", "--user", "octo"], id="an-org-starting-with-a-hyphen"),
        pytest.param(["--org", "acme", "--user", "octo", "--months", "0"], id="zero-months"),
        pytest.param(["--org", "acme", "--user", "octo", "--months", "37"], id="37-months"),
        pytest.param(["--org", "acme", "--user", "octo", "--months", "\u00b2"], id="superscript-months"),
        pytest.param(["--org", "acme", "--user", "octo", "--months", "1" * 5000], id="months-past-the-digit-limit"),
    ],
)
def test_invalid_arguments_are_rejected_before_querying(arguments: list[str]) -> None:
    run, calls = scripted()
    code, _, _ = run_report(arguments, GitHubSearchClient(run, Recorder()))
    assert code == 2
    assert calls == []


@pytest.mark.parametrize("value", ["0", "37", "²", "1" * 5000, "", "+3", " 3"])
def test_months_refuses_what_is_no_whole_number_in_range_with_a_message_naming_the_range(value: str) -> None:
    # argparse would turn int()'s ValueError into a usage error too, but one that names no range.
    code, _, stderr = run_report(["--org", "acme", "--user", "octo", "--months", value])
    assert code == 2
    assert f"argument --months: must be a whole number from 1 to 36 in ASCII digits, not {value!r}" in stderr
    for months in (1, 36):
        options = report._parser().parse_args(["--org", "acme", "--user", "octo", "--months", str(months)])
        assert options.months == months


class GroupGitHub(FakeGitHub):
    """FakeGitHub for several users that also answers the token's scopes and a team's members, fails every search for
    each user `failing` names with the stderr it names, and raises KeyboardInterrupt, as a run stopped part way would
    end, at the first search for the user `interrupted`."""

    def __init__(self, members: list[str] | None = None, scopes: str | None = "repo, read:org") -> None:
        super().__init__()
        self.members = members or []
        self.scopes = scopes
        self.failing: dict[str, str] = {}
        self.interrupted: str | None = None
        self.endpoints: list[str] = []
        # The stderr every team-members request fails with, and each page's members when not `members` alone.
        self.team_failure: str | None = None
        self.member_pages: list[list[str]] | None = None

    @override
    def __call__(self, arguments: Sequence[str]) -> CommandResult:
        endpoint = arguments[3]
        self.endpoints.append(endpoint)
        if endpoint == "user":
            return ok({}, "" if self.scopes is None else f"X-OAuth-Scopes: {self.scopes}\r\n")
        if endpoint.startswith("orgs/acme/teams/core/members?"):
            if self.team_failure is not None:
                return failed(self.team_failure)
            if self.member_pages is not None:
                page = int(parse_qs(urlsplit(endpoint).query)["page"][0])
                return ok([{"login": login} for login in self.member_pages[page - 1]])
            return ok([{"login": login} for login in self.members])
        request = unquote(" ".join(arguments))
        for user, stderr in self.failing.items():
            if f"author:{user} " in request:
                return failed(stderr)
        if self.interrupted is not None and f"author:{self.interrupted} " in request:
            raise KeyboardInterrupt
        return super().__call__(arguments)

    def add_pull_requests(self, user: str, *days: date) -> None:
        """Pull requests `user` opened on each of `days` and merged the same day."""
        authored = self.dated.setdefault(f"org:acme author:{user} is:pr created:", [])
        merged = self.dated.setdefault(f"org:acme author:{user} is:pr is:merged merged:", [])
        for day in days:
            node, stamp = f"PR_{user}_{len(authored)}", f"{day}T10:00:00Z"
            authored.append((day, {"node_id": node, "created_at": stamp}))
            merged.append((day, {"node_id": node, "pull_request": {"merged_at": stamp}}))


def group_github(members: list[str] | None = None, scopes: str | None = "repo, read:org") -> GroupGitHub:
    github = GroupGitHub(members, scopes)
    github.add_pull_requests("octo", date(2026, 3, 15), date(2026, 5, 2))
    github.add_pull_requests("mona", date(2026, 4, 10), date(2026, 4, 11))
    return github


def at(day: date) -> datetime:
    return datetime.combine(day, time(8), UTC)


def run_group(arguments: list[str], github: GroupGitHub, now: datetime) -> tuple[int, str, str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        try:
            code = main(arguments, GitHubSearchClient(github, Recorder()), now=now)
        except SystemExit as exit_:
            if not isinstance(exit_.code, int):
                raise AssertionError(f"exit code {exit_.code!r}") from exit_
            code = exit_.code
    return code, stdout.getvalue(), stderr.getvalue()


GROUP = ["--org", "acme", "--user", "octo", "--user", "mona", "--months", "3"]
COMPARISON = """\
| Month | octo | mona |
|---|---:|---:|
| 2026-03 | 1 | 0 |
| 2026-04 | 0 | 2 |
| 2026-05 | 1 | 0 |
| **Total** | **2** | **2** |
"""
FIRST_HISTORY = """\
month,user,prs_authored,prs_merged,commits,prs_reviewed,reviews_submitted,is_partial,captured_at,capped
2026-03,mona,0,0,0,0,0,false,2026-05-20T08:00:00Z,
2026-03,octo,1,1,0,0,0,false,2026-05-20T08:00:00Z,
2026-04,mona,2,2,0,0,0,false,2026-05-20T08:00:00Z,
2026-04,octo,0,0,0,0,0,false,2026-05-20T08:00:00Z,
2026-05,mona,0,0,0,0,0,true,2026-05-20T08:00:00Z,
2026-05,octo,1,1,0,0,0,true,2026-05-20T08:00:00Z,
"""


def history_lines(path: Path) -> dict[str, str]:
    """The history's data rows keyed by their month and user."""
    return {",".join(line.split(",")[:2]): line for line in path.read_text(encoding="utf-8").splitlines()[1:]}


def history_lock(history: Path) -> Path:
    """The file whose lock a run holds while it writes `history`."""
    return history.with_name(f".{history.name}.lock")


def files_left(folder: Path) -> list[str]:
    """The names a run left in the folder of activity.csv, without the lock's own empty file on Windows, where a
    release leaves it."""
    names = sorted(path.name for path in folder.iterdir())
    lock = history_lock(folder / "activity.csv").name
    return names if file_lock.DELETES_AT_RELEASE else [name for name in names if name != lock]


@contextlib.contextmanager
def held_elsewhere(history: Path) -> Iterator[None]:
    """The history's lock held by another open of its file, as another run holds it, with no wait for it."""
    lock = history_lock(history)
    descriptor = file_lock.take(lock)
    assert descriptor is not None
    try:
        with mock.patch.object(report, "LOCK_WAIT_SECONDS", 0.0):
            yield
    finally:
        file_lock.release(descriptor, lock)


def query_starts(queries: list[str]) -> set[str]:
    starts = set()
    for query in queries:
        match = SPAN.search(query)
        if match is None:
            raise AssertionError(query)
        starts.add(match[1])
    return starts


def test_a_group_gets_one_comparison_table() -> None:
    code, stdout, stderr = run_group(GROUP, group_github(), at(TODAY))
    assert code == 0, stdout
    assert stdout.startswith("## GitHub activity in acme: PRs merged\n")
    assert COMPARISON in stdout
    assert stdout.count("| Month |") == 1
    assert "Querying GitHub for mona (2 of 2): 3 month(s)." in stderr


def test_a_comparison_shows_the_metric_named() -> None:
    code, stdout, _ = run_group([*GROUP, "--metric", "prs_authored"], group_github(), at(TODAY))
    assert code == 0, stdout
    assert stdout.startswith("## GitHub activity in acme: PRs authored\n")
    assert "| 2026-04 | 0 | 2 |" in stdout


def test_a_team_is_reported_as_its_members() -> None:
    github = group_github(members=["octo", "mona"])
    code, stdout, _ = run_group(["--org", "acme", "--team", "core", "--months", "3"], github, at(TODAY))
    assert code == 0, stdout
    assert COMPARISON in stdout


def test_a_team_needs_a_token_that_can_read_the_organization() -> None:
    github = group_github(members=["octo", "mona"], scopes="repo, gist")
    code, stdout, _ = run_group(["--org", "acme", "--team", "core"], github, at(TODAY))
    assert code == 1
    assert stdout == (
        "FAILED Reading the members of team acme/core needs the read:org scope, which the gh token lacks; "
        "run gh auth refresh -s read:org and rerun [scope]\n"
    )
    assert github.endpoints == ["user"], "nothing but the token's scopes is asked for"


def test_a_token_that_names_no_scopes_reads_the_team() -> None:
    github = group_github(members=["octo"], scopes=None)
    code, stdout, _ = run_group(["--org", "acme", "--team", "core", "--months", "3"], github, at(TODAY))
    assert code == 0, stdout
    assert "| Month | octo |" in stdout


def test_a_team_without_members_is_refused_rather_than_reported_empty() -> None:
    code, stdout, _ = run_group(["--org", "acme", "--team", "core"], group_github(), at(TODAY))
    assert (code, stdout) == (1, "FAILED Team acme/core has no members [team]\n")


def test_a_history_is_written_once_every_user_succeeds(tmp_path: Path) -> None:
    history = tmp_path / "activity.csv"
    code, stdout, _ = run_group([*GROUP, "--history", str(history)], group_github(), at(TODAY))
    assert code == 0, stdout
    assert history.read_text(encoding="utf-8") == FIRST_HISTORY
    assert COMPARISON in stdout
    assert "Closed months already in the history file are read from it" in stdout


@pytest.mark.skipif(sys.platform == "win32", reason="a symbolic link to a file needs a privilege on Windows")
def test_a_history_reached_through_a_link_is_written_where_the_link_leads_and_stays_linked(tmp_path: Path) -> None:
    # A history linked into a synced folder was read through the link and then written in the link's place, so the
    # synced file stopped being updated and no line said so.
    synced = tmp_path / "synced" / "activity.csv"
    synced.parent.mkdir()
    synced.write_text("", encoding="utf-8")
    synced.chmod(0o644)
    history = tmp_path / "activity.csv"
    history.symlink_to(synced)
    code, stdout, _ = run_group([*GROUP, "--history", str(history)], group_github(), at(TODAY))
    assert code == 0, stdout
    assert synced.read_text(encoding="utf-8") == FIRST_HISTORY
    assert stat.S_IMODE(synced.stat().st_mode) == 0o644
    assert history.is_symlink()
    assert files_left(synced.parent) == ["activity.csv"]


def test_a_second_run_changes_only_the_partial_month(tmp_path: Path) -> None:
    history = tmp_path / "activity.csv"
    github = group_github()
    assert run_group([*GROUP, "--history", str(history)], github, at(TODAY))[0] == 0
    first = history_lines(history)
    github.add_pull_requests("octo", date(2026, 4, 25), date(2026, 5, 21))
    github.queries.clear()
    code, stdout, _ = run_group([*GROUP, "--history", str(history)], github, at(date(2026, 5, 22)))
    assert code == 0, stdout
    second = history_lines(history)
    changed = {key for key in first if first[key] != second[key]}
    assert (changed, set(second) - set(first)) == ({"2026-05,mona", "2026-05,octo"}, set())
    assert second["2026-05,octo"] == "2026-05,octo,2,2,0,0,0,true,2026-05-22T08:00:00Z,"
    assert second["2026-04,octo"] == first["2026-04,octo"], "a closed month is not searched again"
    assert query_starts(github.queries) == {"2026-05-01"}
    assert "WARNING" not in stdout, "an uncapped month read back from the history carries no warning"


def capped_commits(github: GroupGitHub, day: date) -> None:
    """More of octo's commits on `day` than one search returns, so the search for that day is capped."""
    github.dated.setdefault(COMMITS, []).extend(
        (day, commit(f"{index:040x}", f"{day}T00:00:00Z")) for index in range(1001)
    )


def test_a_month_recorded_as_capped_is_searched_again_until_it_is_counted_whole(tmp_path: Path) -> None:
    history = tmp_path / "activity.csv"
    github = group_github()
    day = date(2026, 4, 2)
    capped_commits(github, day)
    code, stdout, _ = run_group([*GROUP, "--history", str(history)], github, at(TODAY))
    assert code == 0, stdout
    assert "WARNING: for octo, Commits for 2026-04-02 exceeded GitHub's 1000-result Search API cap" in stdout
    first = history_lines(history)
    assert first["2026-04,octo"] == "2026-04,octo,0,0,1000,0,0,false,2026-05-20T08:00:00Z,commits"
    assert first["2026-03,octo"].endswith(",false,2026-05-20T08:00:00Z,"), "a cap lowers only its own month"
    github.queries.clear()
    code, stdout, _ = run_group([*GROUP, "--history", str(history)], github, at(date(2026, 5, 22)))
    assert code == 0, stdout
    starts = query_starts(github.queries)
    assert "2026-04-01" in starts, "the month recorded as capped is searched again"
    assert "2026-03-01" not in starts, "a closed month with no cap recorded is not"
    assert "WARNING: for octo, Commits for 2026-04-02 exceeded GitHub's 1000-result Search API cap" in stdout
    assert stdout.count("WARNING") == 1, "no other month, and not mona, is warned about"
    assert history_lines(history)["2026-04,octo"] == "2026-04,octo,0,0,1000,0,0,false,2026-05-22T08:00:00Z,commits"
    # The commits' committer dates now separate them, as when a run that slices reads a month an earlier one capped.
    for index, (_, found) in enumerate(github.dated[COMMITS]):
        found[SLICED_ON] = day + timedelta(days=index % 40)
    code, stdout, _ = run_group([*GROUP, "--history", str(history)], github, at(date(2026, 5, 23)))
    assert code == 0, stdout
    assert "WARNING" not in stdout
    assert history_lines(history)["2026-04,octo"] == "2026-04,octo,0,0,1001,0,0,false,2026-05-23T08:00:00Z,"
    github.queries.clear()
    assert run_group([*GROUP, "--history", str(history)], github, at(date(2026, 5, 24)))[0] == 0
    assert query_starts(github.queries) == {"2026-05-01"}, "once counted whole, a closed month is not searched again"


def test_a_review_cap_is_recorded_for_every_month_up_to_the_capped_day(tmp_path: Path) -> None:
    history = tmp_path / "activity.csv"
    github = group_github()
    github.dated[REVIEWED] = [
        (date(2026, 4, 20), {"id": f"PR_{index}", "author": {"login": "someone"}}) for index in range(1001)
    ]
    code, stdout, _ = run_group([*GROUP, "--history", str(history)], github, at(TODAY))
    assert code == 0, stdout
    rows = history_lines(history)
    assert rows["2026-03,octo"].endswith(",prs_reviewed reviews_submitted")
    assert rows["2026-04,octo"].endswith(",prs_reviewed reviews_submitted")
    assert rows["2026-05,octo"].endswith(",true,2026-05-20T08:00:00Z,"), "reviews of a later month are not lowered"
    github.queries.clear()
    code, stdout, _ = run_group([*GROUP, "--history", str(history)], github, at(date(2026, 5, 22)))
    assert code == 0, stdout
    assert f"{REVIEWED}2026-03-01..2026-05-22" in github.queries, "the months recorded as capped are searched again"
    assert (
        "for octo, the review search exceeded GitHub's 1000-result Search API cap for pull requests last updated on "
        "2026-04-20" in stdout
    )
    rows = history_lines(history)
    assert rows["2026-03,octo"].endswith(",2026-05-22T08:00:00Z,prs_reviewed reviews_submitted")


def test_a_review_day_sliced_under_the_cap_is_recorded_uncapped(tmp_path: Path) -> None:
    history = tmp_path / "activity.csv"
    github = group_github()
    github.dated[REVIEWED] = [
        (
            date(2026, 4, 20),
            {"id": f"PR_{index}", "author": {"login": "someone"}, SLICED_ON: date(2016, 1, 1) + timedelta(days=index)},
        )
        for index in range(1001)
    ]
    code, stdout, _ = run_group([*GROUP, "--history", str(history)], github, at(TODAY))
    assert code == 0, stdout
    assert "WARNING" not in stdout
    rows = history_lines(history)
    for month in ("2026-03", "2026-04"):
        assert rows[f"{month},octo"].endswith(",false,2026-05-20T08:00:00Z,"), "a sliced day records no cap"
    assert f"{REVIEWED}2026-04-20..2026-04-20 created:*..2017-02-24" in github.queries


def old_format(text: str) -> str:
    """`text` as a history file written before the report recorded the cap: without the `capped` column."""
    return "".join(line.rsplit(",", 1)[0] + "\n" for line in text.splitlines())


def test_a_history_written_before_the_cap_was_recorded_is_read_and_searched_again(tmp_path: Path) -> None:
    history = tmp_path / "activity.csv"
    history.write_text(old_format(FIRST_HISTORY), encoding="utf-8", newline="\n")
    github = group_github()
    capped_commits(github, date(2026, 3, 9))
    arguments = ["--org", "acme", "--user", "octo", "--months", "3", "--history", str(history)]
    code, stdout, _ = run_group(arguments, github, at(date(2026, 5, 22)))
    assert code == 0, stdout
    assert query_starts(github.queries) >= {"2026-03-01"}, "months with no cap recorded are searched again"
    assert "WARNING: for octo, Commits for 2026-03-09 exceeded GitHub's 1000-result Search API cap" in stdout
    assert "except once for each month of a file written before the report recorded GitHub's search cap" in stdout
    text = history.read_text(encoding="utf-8")
    assert text.startswith(FIRST_HISTORY.splitlines()[0] + "\n"), "the file is rewritten in the current format"
    rows = history_lines(history)
    assert rows["2026-03,octo"] == "2026-03,octo,1,1,1000,0,0,false,2026-05-22T08:00:00Z,commits"
    assert rows["2026-04,octo"] == "2026-04,octo,0,0,0,0,0,false,2026-05-22T08:00:00Z,"
    assert rows["2026-04,mona"] == "2026-04,mona,2,2,0,0,0,false,2026-05-20T08:00:00Z,unknown", "kept as it was"
    github.queries.clear()
    assert run_group(arguments, github, at(date(2026, 5, 23)))[0] == 0
    starts = query_starts(github.queries)
    assert "2026-03-01" in starts, "the month recorded as capped is searched again"
    assert not [start for start in starts if start.startswith("2026-04")], "once recorded uncapped, a month is not"


def test_the_first_run_after_a_month_ends_pulls_it_again(tmp_path: Path) -> None:
    history = tmp_path / "activity.csv"
    github = group_github()
    assert run_group([*GROUP, "--history", str(history)], github, at(TODAY))[0] == 0
    first = history_lines(history)
    github.add_pull_requests("octo", date(2026, 4, 25), date(2026, 5, 31))
    code, stdout, _ = run_group([*GROUP, "--history", str(history)], github, at(date(2026, 6, 2)))
    assert code == 0, stdout
    rolled = history_lines(history)
    assert rolled["2026-05,octo"] == "2026-05,octo,2,2,0,0,0,false,2026-06-02T08:00:00Z,"
    assert rolled["2026-06,octo"] == "2026-06,octo,0,0,0,0,0,true,2026-06-02T08:00:00Z,"
    assert rolled["2026-04,octo"] == first["2026-04,octo"]
    assert rolled["2026-03,octo"] == first["2026-03,octo"], "a month that left the window keeps its row"
    github.add_pull_requests("octo", date(2026, 5, 30))
    github.queries.clear()
    assert run_group([*GROUP, "--history", str(history)], github, at(date(2026, 6, 3)))[0] == 0
    assert history_lines(history)["2026-05,octo"] == rolled["2026-05,octo"], "a closed month is pulled again once"
    assert query_starts(github.queries) == {"2026-06-01"}


# A failure of one user's searches, after which the run goes on, and one of the token, which stops it.
PER_USER = "gh: Validation Failed (HTTP 422)"
BAD_CREDENTIALS = "gh: HTTP 401: Bad credentials"
TRIO = ["--org", "acme", "--user", "octo", "--user", "mona", "--user", "lisa", "--months", "3"]


def trio_github() -> GroupGitHub:
    """group_github with a third user, lisa, searched after mona."""
    github = group_github()
    github.add_pull_requests("lisa", date(2026, 4, 2))
    return github


def recorded_trio(history: Path) -> tuple[GroupGitHub, dict[str, str]]:
    """A history of a first run of TRIO, the fake that wrote it, and its rows."""
    github = trio_github()
    code, stdout, _ = run_group([*TRIO, "--history", str(history)], github, at(TODAY))
    assert code == 0, stdout
    return github, history_lines(history)


def test_a_failed_user_is_named_and_every_other_user_is_recorded(tmp_path: Path) -> None:
    history = tmp_path / "activity.csv"
    github, first = recorded_trio(history)
    github.add_pull_requests("octo", date(2026, 5, 21))
    github.add_pull_requests("mona", date(2026, 5, 21))
    github.add_pull_requests("lisa", date(2026, 5, 21))
    github.failing = {"mona": PER_USER}
    code, stdout, stderr = run_group([*TRIO, "--history", str(history)], github, at(date(2026, 5, 22)))
    assert (code, stdout) == (1, "FAILED mona: gh: Validation Failed (HTTP 422) [api]\n")
    second = history_lines(history)
    assert second["2026-05,octo"] == "2026-05,octo,2,2,0,0,0,true,2026-05-22T08:00:00Z,", "a user before the failure"
    assert second["2026-05,lisa"] == "2026-05,lisa,1,1,0,0,0,true,2026-05-22T08:00:00Z,", "a user after the failure"
    assert {key: line for key, line in second.items() if key.endswith(",mona")} == {
        key: line for key, line in first.items() if key.endswith(",mona")
    }, "the failed user's rows are left as they were"
    assert files_left(tmp_path) == ["activity.csv"]
    assert f"Recorded octo's months in {history}." in stderr
    assert "The searches for mona failed; their months are not recorded, and the run goes on." in stderr
    assert f"Recorded lisa's months in {history}." in stderr


def test_every_failed_user_is_named_and_the_history_is_left_as_it_was(tmp_path: Path) -> None:
    history = tmp_path / "activity.csv"
    github, _ = recorded_trio(history)
    before = history.read_bytes()
    github.add_pull_requests("octo", date(2026, 5, 21))
    github.failing = dict.fromkeys(("octo", "mona", "lisa"), PER_USER)
    code, stdout, _ = run_group([*TRIO, "--history", str(history)], github, at(date(2026, 5, 22)))
    assert (code, stdout) == (
        1,
        "FAILED octo: gh: Validation Failed (HTTP 422) [api]\n"
        "FAILED mona: gh: Validation Failed (HTTP 422) [api]\n"
        "FAILED lisa: gh: Validation Failed (HTTP 422) [api]\n",
    )
    assert history.read_bytes() == before
    assert files_left(tmp_path) == ["activity.csv"]


def test_a_new_history_every_user_failed_for_is_not_created(tmp_path: Path) -> None:
    history = tmp_path / "activity.csv"
    github = trio_github()
    github.failing = dict.fromkeys(("octo", "mona", "lisa"), PER_USER)
    code, stdout, _ = run_group([*TRIO, "--history", str(history)], github, at(TODAY))
    assert code == 1
    assert stdout.count("FAILED ") == 3
    assert files_left(tmp_path) == []


def test_a_run_stopped_between_users_keeps_every_user_recorded_before_it(tmp_path: Path) -> None:
    history = tmp_path / "activity.csv"
    github, first = recorded_trio(history)
    github.add_pull_requests("octo", date(2026, 5, 21))
    github.add_pull_requests("lisa", date(2026, 5, 21))
    github.interrupted = "mona"
    with pytest.raises(KeyboardInterrupt):
        run_group([*TRIO, "--history", str(history)], github, at(date(2026, 5, 22)))
    stopped = history_lines(history)
    assert stopped["2026-05,octo"] == "2026-05,octo,2,2,0,0,0,true,2026-05-22T08:00:00Z,"
    assert {key: line for key, line in stopped.items() if not key.endswith(",octo")} == {
        key: line for key, line in first.items() if not key.endswith(",octo")
    }, "a user the run did not reach is left as they were"
    assert files_left(tmp_path) == ["activity.csv"]


def test_a_group_without_a_history_stops_at_the_first_failed_user() -> None:
    github = trio_github()
    github.failing = {"octo": PER_USER}
    code, stdout, _ = run_group(TRIO, github, at(TODAY))
    assert (code, stdout) == (1, "FAILED octo: gh: Validation Failed (HTTP 422) [api]\n")
    assert not [query for query in github.queries if "author:mona " in query or "author:lisa " in query]


def test_a_users_failure_keeps_every_field_of_ghs_own(tmp_path: Path) -> None:
    original = GitHubError(
        "gh failed", kind="rate_limit", retryable=True, returncode=4, transient=True, stderr="gh: every line\nit wrote"
    )
    for history in (None, tmp_path / "activity.csv"):
        request = report.Request("acme", ["octo"], 3, "commits", history)
        with (
            mock.patch.object(report, "collect_activity", side_effect=original),
            contextlib.redirect_stderr(io.StringIO()),
            pytest.raises((GitHubError, report.UsersFailed)) as caught,
        ):
            report.compare(GitHubSearchClient(group_github(), Recorder()), request, {}, at(TODAY))
        failure = caught.value.failures[0] if isinstance(caught.value, report.UsersFailed) else caught.value
        assert str(failure) == "octo: gh failed"
        assert {**vars(failure)} == vars(original)


def test_rows_another_run_records_during_the_searches_are_kept(tmp_path: Path) -> None:
    # The run reads the history before its searches, which take minutes, and wrote back what it had read then.
    history = tmp_path / "activity.csv"
    github = trio_github()
    assert run_group([*GROUP, "--history", str(history)], github, at(TODAY))[0] == 0
    collect, meanwhile = report.collect_activity, list[int]()

    def overlapped(*arguments: Any) -> Activity:
        if not meanwhile:
            meanwhile.append(0)
            other = ["--org", "acme", "--user", "lisa", "--months", "3", "--history", str(history)]
            meanwhile[0] = run_group(other, github, at(TODAY))[0]
        return collect(*arguments)

    with mock.patch.object(report, "collect_activity", overlapped):
        code, stdout, _ = run_group([*GROUP, "--history", str(history)], github, at(TODAY))
    assert (code, meanwhile) == (0, [0]), stdout
    assert COMPARISON in stdout
    assert {key.split(",")[1] for key in history_lines(history)} == {"octo", "mona", "lisa"}


def overlapped_run(history: Path, github: GroupGitHub, now: datetime, later: datetime) -> dict[str, str]:
    """The rows two runs leave: one of octo and mona at `now`, during whose first search a run of octo alone, at
    `later`, starts and ends."""
    collect, meanwhile = report.collect_activity, list[int]()

    def overlapped(*arguments: Any) -> Activity:
        if not meanwhile:
            meanwhile.append(-1)
            other = ["--org", "acme", "--user", "octo", "--months", "3", "--history", str(history)]
            meanwhile[0] = run_group(other, github, later)[0]
        return collect(*arguments)

    with mock.patch.object(report, "collect_activity", overlapped):
        code, stdout, _ = run_group([*GROUP, "--history", str(history)], github, now)
    assert (code, meanwhile) == (0, [0]), stdout
    return history_lines(history)


LAST_MINUTE = datetime(2026, 5, 31, 23, 59, tzinfo=UTC)
AFTER_MONTH = datetime(2026, 6, 1, 0, 1, tzinfo=UTC)
FINISHED_MAY = "2026-05,octo,1,1,0,0,0,false,2026-06-01T00:01:00Z,"


@pytest.mark.parametrize("recorded", [False, True], ids=["a first history", "a month recorded as partial"])
def test_a_month_another_run_finished_meanwhile_is_not_made_partial_again(tmp_path: Path, recorded: bool) -> None:
    # The first run starts in the month's last minute and saves after another run, begun once it ended, counted it.
    history = tmp_path / "activity.csv"
    github = group_github()
    if recorded:
        assert run_group([*GROUP, "--history", str(history)], github, at(TODAY))[0] == 0
    rows = overlapped_run(history, github, LAST_MINUTE, AFTER_MONTH)
    assert rows["2026-05,octo"] == FINISHED_MAY
    assert rows["2026-06,octo"] == "2026-06,octo,0,0,0,0,0,true,2026-06-01T00:01:00Z,"
    assert rows["2026-05,mona"] == "2026-05,mona,0,0,0,0,0,true,2026-05-31T23:59:00Z,", "no other run counted this one"


def test_a_month_recorded_as_finished_before_the_run_began_is_corrected_by_its_partial_count(tmp_path: Path) -> None:
    # A run while the clock was ahead recorded May as finished; no other run saves meanwhile, so May's own run stands.
    history = tmp_path / "activity.csv"
    github = group_github()
    assert run_group([*GROUP, "--history", str(history)], github, AFTER_MONTH)[0] == 0
    assert history_lines(history)["2026-05,octo"] == FINISHED_MAY
    assert run_group([*GROUP, "--history", str(history)], github, at(TODAY))[0] == 0
    assert history_lines(history)["2026-05,octo"] == "2026-05,octo,1,1,0,0,0,true,2026-05-20T08:00:00Z,"


def test_of_two_counts_of_the_current_month_the_one_saved_last_stays(tmp_path: Path) -> None:
    history = tmp_path / "activity.csv"
    rows = overlapped_run(history, group_github(), at(TODAY), at(date(2026, 5, 21)))
    assert rows["2026-05,octo"] == "2026-05,octo,1,1,0,0,0,true,2026-05-20T08:00:00Z,"


def test_two_runs_that_write_one_history_at_once_both_keep_their_rows(tmp_path: Path) -> None:
    # The second run writes between the first one's read of the history and its replace, unless the lock makes it wait.
    history = tmp_path / "activity.csv"
    _, rows = recorded_trio(history)
    recorded = report.read_history(history)
    history.unlink()
    first, second = ({key: row for key, row in recorded.items() if row.user == user} for user in ("octo", "lisa"))
    went_on, written = threading.Event(), threading.Event()
    refused: list[report.ReportFailure] = []

    def run() -> None:
        try:
            report._record(history, second, {})
        except report.ReportFailure as exc:
            refused.append(exc)
        finally:
            went_on.set()

    other = threading.Thread(target=run)

    def replaced(*arguments: Any, **options: Any) -> None:
        if threading.current_thread() is not other:
            other.start()
            went_on.wait()
        replace_text(*arguments, **options)

    def waited(_seconds: float) -> None:
        went_on.set()
        written.wait()

    with (
        mock.patch.object(report, "replace_text", replaced),
        mock.patch("github_activity_report.time.sleep", waited),
    ):
        try:
            report._record(history, first, {})
        finally:
            written.set()
        other.join()
    assert refused == []
    assert history_lines(history) == {key: line for key, line in rows.items() if not key.endswith(",mona")}
    assert files_left(tmp_path) == ["activity.csv"]


HELD = "another run of this report is writing it; rerun once that run has ended"


@pytest.mark.parametrize("linked", [False, pytest.param(True, marks=LINKABLE)], ids=["its-own-path", "a-link-to-it"])
def test_a_history_another_run_holds_is_refused_before_querying(linked: bool, tmp_path: Path) -> None:
    kept = tmp_path / "kept" / "activity.csv"
    kept.parent.mkdir()
    kept.write_text(FIRST_HISTORY, encoding="utf-8")
    named = tmp_path / "activity.csv" if linked else kept
    if linked:
        named.symlink_to(kept)
    github = group_github()
    with held_elsewhere(kept):
        code, stdout, _ = run_group([*GROUP, "--history", str(named)], github, at(TODAY))
    assert (code, stdout) == (1, f"FAILED History file {named} cannot be written: {HELD} [history]\n")
    assert (github.endpoints, kept.read_text(encoding="utf-8")) == ([], FIRST_HISTORY)


def test_a_history_another_run_holds_at_the_write_ends_the_run_and_is_kept(tmp_path: Path) -> None:
    history = tmp_path / "activity.csv"
    history.write_text(FIRST_HISTORY, encoding="utf-8")
    github, collect = group_github(), report.collect_activity
    with contextlib.ExitStack() as held:

        def overlapped(*arguments: Any) -> Activity:
            held.enter_context(held_elsewhere(history))
            return collect(*arguments)

        with mock.patch.object(report, "collect_activity", overlapped):
            code, stdout, _ = run_group([*GROUP, "--history", str(history)], github, at(TODAY))
    assert (code, stdout) == (1, f"FAILED History file {history} cannot be written: {HELD} [history]\n")
    assert history.read_text(encoding="utf-8") == FIRST_HISTORY
    assert not [query for query in github.queries if "author:mona " in query], "no user after the write is searched"


@pytest.mark.parametrize(
    ("code", "step", "left"),
    [
        pytest.param(errno.ENOTSUP, "supports file locks", [], id="no-lock-at-all"),
        pytest.param(errno.ENOLCK, "retry in a moment", [".activity.csv.lock"], id="a-refusal-that-may-pass"),
    ],
)
def test_a_history_whose_file_system_refuses_the_lock_is_refused_before_querying(
    code: int, step: str, left: list[str], tmp_path: Path
) -> None:
    history = tmp_path / "activity.csv"
    github = group_github()
    refused = file_lock.FileLockError(code, "refused here")
    with mock.patch.object(file_lock, "try_lock", side_effect=refused):
        exit_code, stdout, _ = run_group([*GROUP, "--history", str(history)], github, at(TODAY))
    assert (exit_code, github.endpoints) == (1, [])
    lock = history_lock(history)
    assert stdout.startswith(f"FAILED History file {history} cannot be written: cannot lock {lock}: refused here; ")
    assert step in stdout
    assert stdout.endswith(" [history]\n")
    assert [path.name for path in tmp_path.iterdir()] == left, "a file another run may hold the lock of is kept"


def test_a_history_whose_lock_file_cannot_be_opened_is_refused_before_querying(tmp_path: Path) -> None:
    history = tmp_path / "activity.csv"
    lock = history_lock(history)
    lock.mkdir()
    github = group_github()
    code, stdout, _ = run_group([*GROUP, "--history", str(history)], github, at(TODAY))
    assert (code, github.endpoints) == (1, [])
    assert stdout.startswith(f"FAILED History file {history} cannot be written: cannot open its lock {lock}: "), stdout
    assert stdout.endswith(" [history]\n")
    assert [path.name for path in tmp_path.iterdir()] == [lock.name]


def test_a_history_that_stops_being_one_during_the_searches_is_kept_and_ends_the_run(tmp_path: Path) -> None:
    history = tmp_path / "activity.csv"
    github = trio_github()
    assert run_group([*GROUP, "--history", str(history)], github, at(TODAY))[0] == 0
    collect = report.collect_activity

    def overwritten(*arguments: Any) -> Activity:
        history.write_text("notes of the user's\n", encoding="utf-8")
        return collect(*arguments)

    with mock.patch.object(report, "collect_activity", overwritten):
        code, stdout, _ = run_group([*GROUP, "--history", str(history)], github, at(TODAY))
    assert (code, stdout.count("\n")) == (1, 1), stdout
    assert stdout.startswith(f"FAILED History file {history} does not start with the header "), stdout
    assert stdout.endswith(" [history]\n")
    assert history.read_text(encoding="utf-8") == "notes of the user's\n"


@LINKABLE
def test_a_history_that_becomes_a_link_to_nothing_during_the_searches_ends_the_run_and_the_link_is_kept(
    tmp_path: Path,
) -> None:
    history, away = tmp_path / "activity.csv", tmp_path / "away" / "activity.csv"
    github, collect = group_github(), report.collect_activity
    github.failing = {"octo": PER_USER}

    def unmounted(*arguments: Any) -> Activity:
        if not history.is_symlink():
            history.symlink_to(away)
        return collect(*arguments)

    with mock.patch.object(report, "collect_activity", unmounted):
        code, stdout, _ = run_group([*GROUP, "--history", str(history)], github, at(TODAY))
    assert (code, stdout) == (
        1,
        "FAILED octo: gh: Validation Failed (HTTP 422) [api]\n"
        f"FAILED History file {history} cannot be written: a link to a file that is not there; bring the file back, "
        "or remove the link [history]\n",
    )
    assert (without_extended_prefix(history.readlink()), files_left(tmp_path)) == (away, ["activity.csv"])


def test_a_failure_of_the_token_or_the_machine_stops_the_run_keeping_the_users_saved_before_it(tmp_path: Path) -> None:
    history = tmp_path / "activity.csv"
    github = trio_github()
    github.failing = {"octo": PER_USER, "mona": BAD_CREDENTIALS}
    arguments = ["--org", "acme", *("--user", "lisa", "--user", "octo", "--user", "mona", "--user", "hubot")]
    code, stdout, _ = run_group([*arguments, "--months", "3", "--history", str(history)], github, at(TODAY))
    assert (code, stdout) == (
        1,
        "FAILED octo: gh: Validation Failed (HTTP 422) [api]\n"
        "FAILED mona: gh: HTTP 401: Bad credentials [authentication]\n",
    )
    assert {key.split(",")[1] for key in history_lines(history)} == {"lisa"}, "only the user before the stop is saved"
    assert not [query for query in github.queries if "author:hubot " in query], "no user after the stop is searched"


def test_the_failures_that_stop_a_run_are_those_of_the_machine_the_token_or_the_connection() -> None:
    assert {
        "prerequisite",
        "execution",
        "authentication",
        "sso_partial",
        "rate_limit",
        "network",
        "timeout",
    } == report.RUN_STOPPING_KINDS


def test_a_user_removed_from_the_group_keeps_their_rows(tmp_path: Path) -> None:
    history = tmp_path / "activity.csv"
    github = group_github()
    assert run_group([*GROUP, "--history", str(history)], github, at(TODAY))[0] == 0
    first = history_lines(history)
    arguments = ["--org", "acme", "--user", "octo", "--months", "3", "--history", str(history)]
    code, stdout, _ = run_group(arguments, github, at(date(2026, 6, 2)))
    assert code == 0, stdout
    assert "| Month | octo |\n" in stdout
    kept = history_lines(history)
    assert {key: kept[key] for key in first if key.endswith(",mona")} == {
        key: line for key, line in first.items() if key.endswith(",mona")
    }
    assert "2026-06,mona" not in kept


def test_a_history_inside_a_skills_directory_is_refused_before_querying() -> None:
    inside = SKILLS_ROOT / "github-activity-report" / "activity.csv"
    github = group_github()
    code, stdout, stderr = run_group([*GROUP, "--history", str(inside)], github, at(TODAY))
    assert (code, stdout) == (2, "")
    assert f"is inside the skills directory {SKILLS_ROOT}" in stderr
    assert (github.endpoints, inside.exists()) == ([], False)


@pytest.mark.skipif(sys.platform == "win32", reason="a symbolic link to a file needs a privilege on Windows")
def test_a_history_that_leads_into_a_skills_directory_through_a_link_is_refused_before_querying(tmp_path: Path) -> None:
    inside = SKILLS_ROOT / "github-activity-report" / "activity.csv"
    history = tmp_path / "activity.csv"
    history.symlink_to(inside)
    github = group_github()
    code, stdout, stderr = run_group([*GROUP, "--history", str(history)], github, at(TODAY))
    assert (code, stdout) == (2, "")
    assert f"is inside the skills directory {SKILLS_ROOT}" in stderr
    assert (github.endpoints, inside.exists(), history.is_symlink()) == ([], False, True)


@pytest.mark.skipif(sys.platform == "win32", reason="a symbolic link to a file needs a privilege on Windows")
@pytest.mark.parametrize("content", ["kept\n", "a,b\n1,2\n", "\n"])
def test_a_history_linked_to_a_file_that_is_no_history_is_refused_before_querying_and_the_file_kept(
    content: str, tmp_path: Path
) -> None:
    # A checkout somebody else wrote may hold a link at the history's path to any file.
    kept = tmp_path / "kept.txt"
    kept.write_text(content, encoding="utf-8")
    history = tmp_path / "activity.csv"
    history.symlink_to(kept)
    github = group_github()
    code, stdout, _ = run_group([*GROUP, "--history", str(history)], github, at(TODAY))
    assert code == 1
    assert "does not start with the header" in stdout
    assert (github.endpoints, kept.read_text(encoding="utf-8"), history.is_symlink()) == ([], content, True)


@pytest.mark.skipif(sys.platform == "win32", reason="a symbolic link to a file needs a privilege on Windows")
def test_a_history_linked_to_nothing_is_refused_before_querying_and_the_link_kept(tmp_path: Path) -> None:
    history = tmp_path / "activity.csv"
    history.symlink_to(tmp_path / "away" / "activity.csv")
    github = group_github()
    code, stdout, _ = run_group([*GROUP, "--history", str(history)], github, at(TODAY))
    assert code == 1
    assert stdout == (
        f"FAILED History file {history} cannot be written: a link to a file that is not there; bring the file back, or "
        "remove the link [history]\n"
    )
    assert (github.endpoints, list(tmp_path.iterdir()), history.is_symlink()) == ([], [history], True)


def test_a_read_only_history_is_refused_before_querying(tmp_path: Path) -> None:
    history = tmp_path / "activity.csv"
    history.write_text(FIRST_HISTORY, encoding="utf-8")
    history.chmod(stat.S_IREAD)
    github = group_github()
    try:
        code, stdout, _ = run_group([*GROUP, "--history", str(history)], github, at(TODAY))
    finally:
        history.chmod(stat.S_IREAD | stat.S_IWRITE)
    assert (code, stdout) == (
        1,
        f"FAILED History file {history} cannot be written: the file is read-only; make it writable to replace it "
        "[history]\n",
    )
    assert (github.endpoints, history.read_text(encoding="utf-8")) == ([], FIRST_HISTORY)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows gives a folder no permission that refuses a new file")
@DENIABLE
@pytest.mark.parametrize("held", [FIRST_HISTORY, None], ids=["a-history", "none-yet"])
def test_a_history_in_a_folder_that_takes_no_new_file_is_refused_before_querying(
    held: str | None, tmp_path: Path
) -> None:
    folder = tmp_path / "kept"
    folder.mkdir()
    history = folder / "activity.csv"
    if held is not None:
        history.write_text(held, encoding="utf-8")
    before = list(folder.iterdir())
    folder.chmod(stat.S_IRUSR | stat.S_IXUSR)
    github = group_github()
    try:
        code, stdout, _ = run_group([*GROUP, "--history", str(history)], github, at(TODAY))
    finally:
        folder.chmod(stat.S_IRWXU)
    assert code == 1
    assert stdout.startswith(f"FAILED History file {history} cannot be written: its folder takes no new file, ")
    assert (github.endpoints, list(folder.iterdir())) == ([], before)


def test_a_history_in_a_folder_that_does_not_exist_is_refused(tmp_path: Path) -> None:
    github = group_github()
    missing = tmp_path / "missing" / "activity.csv"
    code, _, stderr = run_group([*GROUP, "--history", str(missing)], github, at(TODAY))
    assert code == 2
    assert "the report creates no folder" in stderr
    assert (github.endpoints, missing.parent.exists()) == ([], False)


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        pytest.param("month,user\n", "does not start with the header", id="another-header"),
        pytest.param(FIRST_HISTORY.replace("2026-03,mona,0", "2026-13,mona,0"), "not YYYY-MM", id="a-bad-month"),
        pytest.param(FIRST_HISTORY.replace("octo,1,1", "octo,one,1", 1), "not a count", id="a-bad-count"),
        pytest.param(FIRST_HISTORY.replace(",true,", ",yes,", 1), "not true or false", id="a-bad-flag"),
        pytest.param(FIRST_HISTORY.replace(",false,2026", ",2026", 1), "has 9 fields", id="a-short-row"),
        pytest.param(FIRST_HISTORY + FIRST_HISTORY.splitlines()[1] + "\n", "repeats 2026-03 for mona", id="a-repeat"),
        pytest.param(FIRST_HISTORY.replace("Z,\n", "Z,stars\n", 1), "has capped 'stars'", id="an-unknown-metric"),
        pytest.param(FIRST_HISTORY.replace("Z,\n", "Z,commits prs_merged\n", 1), "header's order", id="out-of-order"),
        pytest.param(
            old_format(FIRST_HISTORY).replace("Z\n", "Z,\n", 1), "has 10 fields, not 9", id="an-old-row-too-long"
        ),
    ],
)
def test_a_history_the_report_did_not_write_is_refused_before_querying(tmp_path: Path, text: str, reason: str) -> None:
    history = tmp_path / "activity.csv"
    history.write_text(text, encoding="utf-8", newline="\n")
    github = group_github()
    code, stdout, _ = run_group([*GROUP, "--history", str(history)], github, at(TODAY))
    assert code == 1
    assert stdout.startswith(f"FAILED History file {history} ")
    assert reason in stdout
    assert stdout.endswith(" [history]\n")
    assert github.endpoints == []
    assert history.read_text(encoding="utf-8") == text


def test_a_metric_needs_a_group_or_a_history() -> None:
    github = group_github()
    code, _, stderr = run_group(["--org", "acme", "--user", "octo", "--metric", "commits"], github, at(TODAY))
    assert code == 2
    assert "argument --metric: needs a group" in stderr
    assert github.endpoints == []


def test_one_user_named_twice_keeps_the_per_user_table() -> None:
    code, stdout, _ = run_group(["--org", "acme", "--user", "octo", "--user", "Octo"], group_github(), at(TODAY))
    assert code == 0, stdout
    assert stdout.startswith("## GitHub activity for octo in acme")


def test_a_history_with_a_gap_searches_only_the_months_it_lacks(tmp_path: Path) -> None:
    history = tmp_path / "activity.csv"
    github = group_github()
    arguments = ["--org", "acme", "--user", "octo", "--history", str(history)]
    assert run_group([*arguments, "--months", "3"], github, at(date(2026, 6, 2)))[0] == 0
    first = history_lines(history)
    github.queries.clear()
    code, stdout, stderr = run_group([*arguments, "--months", "6"], github, at(date(2026, 6, 3)))
    assert code == 0, stdout
    assert "Querying GitHub for octo (1 of 1): 4 month(s)." in stderr
    spans = {query: match[0] for query in github.queries if (match := SPAN.search(query)) is not None}
    assert {span for query, span in spans.items() if not query.startswith(REVIEWED)} == {
        "2026-01-01..2026-03-31",
        "2026-06-01..2026-06-03",
    }, "the closed months the history holds after its gap are not searched again"
    reviewed = [query for query in github.queries if query.startswith(REVIEWED)]
    assert reviewed == [f"{REVIEWED}2026-01-01..2026-06-03"], "reviews are found by a pull request's last update"
    rows = history_lines(history)
    assert (rows["2026-04,octo"], rows["2026-05,octo"]) == (first["2026-04,octo"], first["2026-05,octo"])
    assert rows["2026-03,octo"] == "2026-03,octo,1,1,0,0,0,false,2026-06-03T08:00:00Z,"
    assert "| 2026-03 | 1 |" in stdout


def test_month_spans_join_consecutive_months_and_end_the_current_one_today() -> None:
    firsts = [date(2025, 11, 1), date(2025, 12, 1), date(2026, 1, 1), date(2026, 3, 1), date(2026, 5, 1)]
    assert report.month_spans(firsts, date(2026, 5, 20)) == [
        (date(2025, 11, 1), date(2026, 1, 31)),
        (date(2026, 3, 1), date(2026, 3, 31)),
        (date(2026, 5, 1), date(2026, 5, 20)),
    ]
    assert report.month_spans([date(2024, 2, 1)], date(2026, 5, 20)) == [(date(2024, 2, 1), date(2024, 2, 29))]


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        pytest.param(
            FIRST_HISTORY.replace("octo,1,1", "octo," + "1" * 5000 + ",1", 1),
            "has prs_authored of 5000 characters, not a count",
            id="a-count-past-the-integer-digit-limit",
        ),
        pytest.param(FIRST_HISTORY.replace("2026-03,mona,", "2026-03,mo na,", 1), "has user 'mo na'", id="a-bad-user"),
        pytest.param(
            FIRST_HISTORY.replace(",2026-05-20T08:00:00Z,", ",2026-05-20T08:00:00,", 1),
            "has captured_at '2026-05-20T08:00:00', not an ISO 8601 time with its offset such as 2026-01-31T10:00:00Z",
            id="a-captured-at-without-an-offset",
        ),
        pytest.param(
            FIRST_HISTORY.replace(",2026-05-20T08:00:00Z,", ",20260520T080000Z,", 1),
            "has captured_at '20260520T080000Z', not an ISO 8601 time with its offset such as 2026-01-31T10:00:00Z",
            id="a-captured-at-in-the-basic-form",
        ),
        pytest.param(
            FIRST_HISTORY.replace(",2026-05-20T08:00:00Z,", ",0001-01-01T00:00:00+01:00,", 1),
            "has captured_at '0001-01-01T00:00:00+01:00', not an ISO 8601 time with its offset",
            id="a-captured-at-outside-the-calendar",
        ),
        pytest.param(
            FIRST_HISTORY.replace("2026-03,mona,", "2026-" + "3" * 5000 + ",mona,", 1),
            "has month of 5005 characters, not YYYY-MM",
            id="a-long-month",
        ),
        pytest.param(
            FIRST_HISTORY.replace("2026-03,mona,", "2026-03," + "-" * 5000 + ",", 1),
            "has user of 5000 characters, not a GitHub login",
            id="a-long-user",
        ),
        pytest.param(
            FIRST_HISTORY.replace(",0,false,2026-05-20T08:00:00Z,", ",0," + "f" * 5000 + ",2026-05-20T08:00:00Z,", 1),
            "has is_partial of 5000 characters, not true or false",
            id="a-long-is-partial",
        ),
        pytest.param(
            FIRST_HISTORY.replace(",2026-05-20T08:00:00Z,", "," + "2" * 5000 + ",", 1),
            "has captured_at of 5000 characters, not an ISO 8601 time with its offset",
            id="a-long-captured-at",
        ),
        pytest.param(
            FIRST_HISTORY.replace("2026-05-20T08:00:00Z,\n", "2026-05-20T08:00:00Z," + "c" * 5000 + "\n", 1),
            "has capped of 5000 characters, not",
            id="a-long-capped",
        ),
        pytest.param(
            FIRST_HISTORY + '2026-03,octo,"' + "x" * (csv.field_size_limit() + 1) + '"\n',
            "is not CSV the report wrote: field larger than field limit",
            id="not-csv",
        ),
    ],
)
def test_a_history_row_the_report_did_not_write_is_refused_by_name(tmp_path: Path, text: str, reason: str) -> None:
    history = tmp_path / "activity.csv"
    history.write_text(text, encoding="utf-8", newline="\n")
    github = group_github()
    code, stdout, _ = run_group([*GROUP, "--history", str(history)], github, at(TODAY))
    assert (code, github.endpoints) == (1, [])
    assert stdout.startswith(f"FAILED History file {history} ")
    assert reason in stdout
    assert stdout.endswith(" [history]\n")
    assert len(stdout) < 400, "a long field is named by its length, not quoted"


def test_a_history_that_is_not_utf8_is_refused(tmp_path: Path) -> None:
    history = tmp_path / "activity.csv"
    history.write_bytes(FIRST_HISTORY.encode("utf-8") + b"\xff\n")
    code, stdout, _ = run_group([*GROUP, "--history", str(history)], group_github(), at(TODAY))
    assert (code, stdout) == (1, f"FAILED History file {history} is not UTF-8 text [history]\n")


def test_a_history_that_cannot_be_read_is_refused(tmp_path: Path) -> None:
    history = tmp_path / "activity.csv"
    history.write_text(FIRST_HISTORY, encoding="utf-8", newline="\n")
    denied = PermissionError(13, "Permission denied")
    with mock.patch.object(Path, "read_bytes", side_effect=denied):
        code, stdout, _ = run_group([*GROUP, "--history", str(history)], group_github(), at(TODAY))
    assert (code, stdout) == (1, f"FAILED History file {history} cannot be read: Permission denied [history]\n")


@contextlib.contextmanager
def released(fifo: Path) -> Iterator[list[Path]]:
    """While the block runs, open and close the FIFO's writing end every RELEASE_INTERVAL seconds, so a reader that
    opens it gets its end of file at once rather than blocking: code that opens it fails the test's assertions, never
    hangs it. A nonblocking open of the writing end succeeds only while a reader holds the FIFO open, so the list it
    gives names the FIFO once the block's code opened it, and stays empty while it never did."""
    done = threading.Event()
    opened: list[Path] = []

    def release() -> None:
        while not done.wait(RELEASE_INTERVAL):
            with contextlib.suppress(OSError):
                os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))  # type: ignore[attr-defined, unused-ignore]  # POSIX only
                opened.append(fifo)

    releaser = threading.Thread(target=release, daemon=True)
    releaser.start()
    try:
        yield opened
    finally:
        done.set()
        releaser.join()


# How often `released` opens the FIFO's writing end, which ends a read blocked opening it.
RELEASE_INTERVAL = 0.2


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no FIFO a folder can hold")
def test_a_history_that_is_a_fifo_is_refused_before_querying_and_never_opened(tmp_path: Path) -> None:
    # read_bytes() on a FIFO with no writer blocked forever, before any search; the kind is judged before the read.
    history = tmp_path / "activity.csv"
    os.mkfifo(history)  # type: ignore[attr-defined, unused-ignore]  # POSIX only: Windows has no os.mkfifo
    github = group_github()
    with released(history) as opened:
        code, stdout, _ = run_group([*GROUP, "--history", str(history)], github, at(TODAY))
    assert (code, stdout, github.endpoints) == (
        1,
        f"FAILED History file {history} cannot be read: not a file [history]\n",
        [],
    )
    assert opened == []


def test_a_history_that_cannot_be_written_stops_the_run_at_the_first_user_searched(tmp_path: Path) -> None:
    history = tmp_path / "activity.csv"
    github = group_github()
    with mock.patch.object(report, "replace_text", side_effect=OSError("disk full")):
        code, stdout, _ = run_group([*GROUP, "--history", str(history)], github, at(TODAY))
    assert (code, stdout) == (1, f"FAILED History file {history} cannot be written: disk full [history]\n")
    assert not history.exists()
    assert not [query for query in github.queries if "author:mona " in query], "no user after the write is searched"


def test_a_history_write_failure_after_a_failed_user_names_both(tmp_path: Path) -> None:
    history = tmp_path / "activity.csv"
    github = group_github()
    github.failing = {"mona": PER_USER}
    arguments = ["--org", "acme", "--user", "mona", "--user", "octo", "--months", "3", "--history", str(history)]
    with mock.patch.object(report, "replace_text", side_effect=OSError("disk full")):
        code, stdout, _ = run_group(arguments, github, at(TODAY))
    assert (code, stdout) == (
        1,
        "FAILED mona: gh: Validation Failed (HTTP 422) [api]\n"
        f"FAILED History file {history} cannot be written: disk full [history]\n",
    )
    assert not history.exists()


def test_a_history_naming_a_folder_is_refused_before_querying(tmp_path: Path) -> None:
    github = group_github()
    code, stdout, stderr = run_group([*GROUP, "--history", str(tmp_path)], github, at(TODAY))
    assert (code, stdout, github.endpoints) == (2, "", [])
    assert f"{tmp_path} is a folder; name the history file inside it" in stderr


def test_a_history_whose_folder_is_a_file_is_refused_as_no_folder_never_as_missing(tmp_path: Path) -> None:
    notes = tmp_path / "notes.txt"
    notes.write_text("", encoding="utf-8")
    history = notes / "activity.csv"
    github = group_github()
    code, stdout, stderr = run_group([*GROUP, "--history", str(history)], github, at(TODAY))
    assert (code, stdout, github.endpoints) == (2, "", [])
    assert f"the folder of {history} is not a folder; name a history file in a folder" in stderr
    missing = tmp_path / "absent" / "activity.csv"
    code, stdout, stderr = run_group([*GROUP, "--history", str(missing)], github, at(TODAY))
    assert (code, stdout, github.endpoints) == (2, "", [])
    assert f"the folder of {missing} does not exist; the report creates no folder" in stderr


@LINKABLE
def test_a_history_whose_folder_is_a_link_to_nothing_is_refused_as_a_folder_that_does_not_exist(tmp_path: Path) -> None:
    # Nothing can be read through a link to nothing, so the folder does not exist, never is of another kind.
    folder = tmp_path / "linked"
    folder.symlink_to(tmp_path / "nowhere", target_is_directory=True)
    history = folder / "activity.csv"
    github = group_github()
    code, stdout, stderr = run_group([*GROUP, "--history", str(history)], github, at(TODAY))
    assert (code, stdout, github.endpoints) == (2, "", [])
    assert f"the folder of {history} does not exist; the report creates no folder" in stderr
    assert not (tmp_path / "nowhere").exists()


@pytest.mark.parametrize("unstatable", ["history", "folder"])
def test_a_history_or_its_folder_that_cannot_be_examined_is_refused_with_the_error_never_as_absent(
    tmp_path: Path, unstatable: str
) -> None:
    # Path.is_dir answers False for a stat that fails, which read as "does not exist" for a folder that could not be
    # examined, and passed a history file that could not be.
    history = tmp_path / "activity.csv"
    target = history if unstatable == "history" else tmp_path
    real_stat = Path.stat

    def stat(self: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if self == target:
            raise PermissionError(13, "Permission denied", str(target))
        return real_stat(self, follow_symlinks=follow_symlinks)

    github = group_github()
    with mock.patch.object(Path, "stat", autospec=True, side_effect=stat):
        code, stdout, stderr = run_group([*GROUP, "--history", str(history)], github, at(TODAY))
    assert (code, stdout, github.endpoints) == (2, "", [])
    assert f"{history} cannot be examined: [Errno 13] Permission denied: {str(target)!r}" in stderr


def test_a_team_slug_that_is_not_one_is_refused_before_querying() -> None:
    github = group_github(members=["octo"])
    code, stdout, stderr = run_group(["--org", "acme", "--team", "core team"], github, at(TODAY))
    assert (code, stdout, github.endpoints) == (2, "", [])
    assert "argument --team: not a GitHub team slug: 'core team'" in stderr


@pytest.mark.parametrize(
    "stderr",
    [
        pytest.param("gh: Not Found (HTTP 404)", id="not-found"),
        pytest.param("gh: Forbidden (HTTP 403)", id="forbidden"),
    ],
)
def test_a_team_the_token_cannot_see_is_refused(stderr: str) -> None:
    github = group_github(members=["octo"])
    github.team_failure = stderr
    code, stdout, _ = run_group(["--org", "acme", "--team", "core"], github, at(TODAY))
    assert code == 1
    assert stdout.startswith("FAILED Team acme/core was not found, or the gh token cannot see it: ")
    assert stdout.endswith("; check the team's slug [team]\n")


def test_a_team_page_that_repeats_earlier_members_is_refused() -> None:
    github = group_github()
    page = [f"member{index}" for index in range(100)]
    github.member_pages = [page, list(reversed(page))]
    code, stdout, _ = run_group(["--org", "acme", "--team", "core"], github, at(TODAY))
    assert (code, stdout) == (1, "FAILED Page 2 of team acme/core repeats earlier members [malformed]\n")


def test_a_team_member_whose_login_is_not_one_is_refused() -> None:
    github = group_github()
    github.member_pages = [["octo", "not a login"]]
    code, stdout, _ = run_group(["--org", "acme", "--team", "core"], github, at(TODAY))
    assert (code, stdout) == (
        1,
        "FAILED Team members response names 'not a login', which is not a GitHub login [malformed]\n",
    )


def test_the_review_search_names_the_user_and_the_span_it_searches() -> None:
    dates, calls = reviews_of({"hasNextPage": False}, [review("APPROVED", "2026-01-12T10:00:00Z")])
    assert dates == {"PR_1": [date(2026, 1, 12)]}
    assert "user=octo" in calls[0]
    assert f"q={REVIEWED}2026-01-01..2026-01-31" in calls[0]


@pytest.mark.parametrize(
    ("count", "shown"),
    [
        pytest.param("one", "'one'", id="a-short-field-is-quoted"),
        pytest.param("x" * 40, repr("x" * 40), id="a-field-of-forty-characters-is-quoted"),
        pytest.param("x" * 41, "of 41 characters", id="a-longer-field-is-named-by-its-length"),
    ],
)
def test_a_refused_count_is_quoted_up_to_forty_characters(tmp_path: Path, count: str, shown: str) -> None:
    history = tmp_path / "activity.csv"
    history.write_text(FIRST_HISTORY.replace("octo,1,1", f"octo,{count},1", 1), encoding="utf-8", newline="\n")
    code, stdout, _ = run_group([*GROUP, "--history", str(history)], group_github(), at(TODAY))
    assert (code, stdout) == (
        1,
        f"FAILED History file {history} line 3 has prs_authored {shown}, not a count; fix or move the file and rerun "
        "[history]\n",
    )


def test_a_comparison_with_a_history_says_which_months_it_searches_again(tmp_path: Path) -> None:
    history = tmp_path / "activity.csv"
    code, stdout, _ = run_group([*GROUP, "--history", str(history)], group_github(), at(TODAY))
    assert code == 0, stdout
    assert (
        "- Closed months already in the history file are read from it, not searched again, except once for each "
        "month of a file written before the report recorded GitHub's search cap; the current month and each month "
        "the history records as capped are searched on every run, and a month the history captured while it was "
        "partial once more after it ends.\n"
    ) in stdout


def test_the_notes_say_a_reply_to_a_review_thread_is_not_a_review() -> None:
    text = render_report(sample_activity(), "acme", "octo", TODAY)
    assert (
        "Reviews submitted counts every submitted review, including re-reviews and comment-only reviews, but not a "
        "reply to a review thread made outside a review, though GitHub records one as a review."
    ) in text
    assert report.METRIC_NOTES["reviews_submitted"] == (
        "Reviews submitted counts every review each user submitted in the month, including re-reviews and "
        "comment-only reviews, excluding reviews on their own pull requests and replies to review threads made "
        "outside a review, which GitHub records as reviews."
    )
    assert report.METRIC_NOTES["prs_reviewed"] == (
        "PRs reviewed counts distinct pull requests each user reviewed in the month, excluding their own and any "
        "they only replied on in review threads; a pull request reviewed in two months appears in both, and twice in "
        "the total."
    )


def test_the_failures_section_names_each_line_run_main_ends_a_run_with() -> None:
    # The section named FAILED <type>: <message> alone, though run_main prints FAILED <type> for an exception with an
    # empty message, and FAILED interrupted for Ctrl+C. Each line is taken from run_main called as the script's
    # __main__ block calls it, with the exception's type and message as their placeholders.
    with mock.patch.object(console, "run_main") as recorded, mock.patch.object(sys, "path", list(sys.path)):
        runpy.run_path(report.__file__, run_name="__main__")
    (_main,), options = recorded.call_args

    def interrupted() -> int:
        raise KeyboardInterrupt

    def unexpected() -> int:
        raise type("<type>", (Exception,), {})("<message>")

    def unexpected_without_a_message() -> int:
        raise type("<type>", (Exception,), {})()

    printed = []
    for stop in (interrupted, unexpected, unexpected_without_a_message):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), pytest.raises(SystemExit) as exited:
            console.run_main(stop, **options)
        printed.append((exited.value.code, output.getvalue().splitlines()[-1]))
    assert printed == [(130, "FAILED interrupted"), (1, "FAILED <type>: <message>"), (1, "FAILED <type>")]
    skill = (Path(report.__file__).resolve().parents[1] / "SKILL.md").read_text(encoding="utf-8")
    section = markdown_section(skill, "## Failures")
    assert section is not None
    failures = section[: section.index("An argument the script refuses")]
    assert [line for _, line in printed if f"`{line}`" not in failures] == []
    assert (
        "`FAILED interrupted` means the run was stopped, and exits 130, as every skill script does when Ctrl+C stops "
        "it; tell the user that rerunning the whole command finishes the report."
    ) in failures
