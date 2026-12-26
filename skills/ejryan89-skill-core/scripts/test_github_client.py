"""Regression tests for the GitHub CLI client every skill that runs gh shares."""

from __future__ import annotations

import dataclasses
import errno
import json
import os
import sys
import tempfile
import types
import unittest
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, ClassVar, get_args
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bounded_process
import github_client
from flat_text import REASON_CHARACTERS, reason_line
from github_client import (
    Backoff,
    CommandResult,
    GitHubClient,
    GitHubError,
    Listing,
    classify_failure,
    graphql_failure,
    replace_undecodable,
    split_response,
)

SECONDARY_LIMIT = "gh: You have exceeded a secondary rate limit. (HTTP 403)"
USER_NOT_FOUND = json.dumps({"errors": [{"type": "NOT_FOUND", "message": "Could not resolve to a User."}]})


def sanitized_environment(test: unittest.TestCase) -> tuple[Path, Path]:
    """A PATH of one empty temporary folder and a fresh local application data folder for the rest of a test, so the
    only gh the locator finds is one the test puts in the first or in WinGet's Links folder under the second; returns
    the two folders. Off Windows, where no package manager links commands into a folder of its own, the second is the
    folder PATH names after the first, the place the locator looks next."""
    temporary = tempfile.TemporaryDirectory(prefix="gh locator ")
    test.addCleanup(temporary.cleanup)
    root = Path(temporary.name)
    path_folder = root / "on path"
    if sys.platform == "win32":
        links = root / "local app data" / "Microsoft" / "WinGet" / "Links"
        environment = {"PATH": str(path_folder), "PATHEXT": ".com;.exe", "LOCALAPPDATA": str(root / "local app data")}
    else:
        links = root / "later on path"
        environment = {"PATH": os.pathsep.join((str(path_folder), str(links)))}
    path_folder.mkdir()
    links.mkdir(parents=True)
    patch = mock.patch.dict(os.environ, environment)
    patch.start()
    test.addCleanup(patch.stop)
    return path_folder, links


def install_gh(folder: Path) -> Path:
    """A GitHub CLI as its installer leaves it: `gh.exe` on Windows, and an executable `gh` elsewhere."""
    program = folder / ("gh.exe" if sys.platform == "win32" else "gh")
    program.write_bytes(b"fixture")
    program.chmod(0o755)
    return program


def undecodable(data: bytes) -> str:
    """What subprocess_runner returns for these bytes."""
    return data.decode("utf-8", "surrogateescape")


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
    """A runner that answers each call with the next response and records the arguments."""
    queue = list(responses)
    calls: list[list[str]] = []

    def run(arguments: Sequence[str]) -> CommandResult:
        calls.append(list(arguments))
        return queue.pop(0)

    return run, calls


def client_for(run: Callable[[Sequence[str]], CommandResult], now: float = 1000.0) -> tuple[GitHubClient, Recorder]:
    sleeper = Recorder(now)
    return GitHubClient(run, sleeper=sleeper, clock=sleeper.clock), sleeper


def ok(stdout: str = "{}") -> CommandResult:
    return CommandResult(0, stdout, "")


def failed(stderr: str, stdout: str = "") -> CommandResult:
    return CommandResult(1, stdout, stderr)


class ClassifierTests(unittest.TestCase):
    def test_response_status_and_quota_headers_mark_a_rate_limit(self) -> None:
        self.assertEqual("rate_limit", classify_failure("gh: HTTP 403", 403, {"x-ratelimit-remaining": "0"}))
        self.assertEqual("forbidden", classify_failure("gh: HTTP 403", 403, {"x-ratelimit-remaining": "12"}))
        self.assertEqual("rate_limit", classify_failure("", 429, {}))

    def test_graphql_body_errors_are_classified_by_type(self) -> None:
        error = graphql_failure({"errors": [{"type": "FORBIDDEN", "message": "SSO"}]})
        self.assertEqual("GraphQL request failed (FORBIDDEN): SSO", str(error))
        self.assertIsNone(graphql_failure({"data": {}}))
        self.assertIsNone(graphql_failure([]))


class BackoffTests(unittest.TestCase):
    def test_a_rate_limit_backs_off_then_succeeds(self) -> None:
        run, calls = scripted(failed(SECONDARY_LIMIT), ok('{"login": "octo"}'))
        client, sleeper = client_for(run)
        self.assertEqual('{"login": "octo"}', client.run(["api", "user"]).stdout)
        self.assertEqual([5.0], sleeper.waits)
        self.assertEqual([["gh", "api", "user"], ["gh", "api", "user"]], calls)

    def test_call_count_counts_every_command_run_retries_included_across_threads(self) -> None:
        run, _ = scripted(failed(SECONDARY_LIMIT), ok(), failed("HTTP 404: Not Found"))
        client, _ = client_for(run)
        client.run(["api", "user"])
        with self.assertRaises(GitHubError):
            client.run(["api", "repos/o/r"])
        self.assertEqual(3, client.call_count)
        threaded = GitHubClient(lambda arguments: ok(), sleeper=Recorder())
        with ThreadPoolExecutor(max_workers=8) as executor:
            list(executor.map(lambda _: threaded.run(["api", "user"]), range(400)))
        self.assertEqual(400, threaded.call_count)

    def test_exhausting_retries_raises_the_rate_limit_after_the_bounded_waits(self) -> None:
        run, calls = scripted(*[failed(SECONDARY_LIMIT)] * 6)
        client, sleeper = client_for(run)
        with self.assertRaises(GitHubError) as context:
            client.run(["api", "user"])
        self.assertEqual("rate_limit", context.exception.kind)
        self.assertEqual(f"{SECONDARY_LIMIT} (gave up after 5 retries)", str(context.exception))
        self.assertEqual([5.0, 10.0, 20.0, 40.0, 80.0], sleeper.waits)
        self.assertEqual(6, len(calls))

    def test_retry_after_header_sets_the_wait(self) -> None:
        head = "HTTP/2.0 403 Forbidden\r\nRetry-After: 42\r\nX-Ratelimit-Remaining: 3\r\n\r\n{}"
        client, sleeper = client_for(scripted(failed(SECONDARY_LIMIT, head), ok("{}"))[0])
        client.run(["api", "search/issues?q=x"], headers=True)
        self.assertEqual([42.0], sleeper.waits)

    def test_a_retry_after_that_is_no_ascii_whole_number_is_no_wait(self) -> None:
        # isdigit() passed a superscript two, which float() then refused with a ValueError naming no header.
        for value in ("\u00b2", "\u0663", "1_0", "-1", "4.5", "+4"):
            with self.subTest(value=ascii(value)):
                head = f"HTTP/2.0 403 Forbidden\r\nRetry-After: {value}\r\n\r\n{{}}"
                client, sleeper = client_for(scripted(failed(SECONDARY_LIMIT, head), ok("{}"))[0])
                client.run(["api", "user"], headers=True)
                self.assertEqual([Backoff().base], sleeper.waits)

    def test_a_retry_after_or_reset_too_large_for_a_float_fails_as_too_long(self) -> None:
        for header in ("Retry-After: " + "9" * 400, "X-Ratelimit-Remaining: 0\r\nX-Ratelimit-Reset: " + "9" * 400):
            with self.subTest(header=header[:20]):
                head = f"HTTP/2.0 403 Forbidden\r\n{header}\r\n\r\n{{}}"
                client, sleeper = client_for(scripted(failed(SECONDARY_LIMIT, head))[0])
                with self.assertRaises(GitHubError) as context:
                    client.run(["api", "user"], headers=True)
                self.assertEqual("rate_limit", context.exception.kind)
                self.assertEqual(
                    "GitHub asked to wait longer than 300s before retrying; rerun later", str(context.exception)
                )
                self.assertEqual([], sleeper.waits)

    def test_a_wait_is_read_as_a_float_up_to_two_to_the_fifty_third_seconds_and_as_too_long_past_it(self) -> None:
        # The boundary is the last whole number a float holds exactly, so the wait printed is the one asked for.
        for seconds, message in (
            ("9007199254740992", "GitHub asked to wait 9007199254740992s before retrying; rerun later"),
            ("9007199254740993", "GitHub asked to wait longer than 300s before retrying; rerun later"),
        ):
            with self.subTest(seconds=seconds), self.assertRaises(GitHubError) as context:
                Backoff().wait(0, {"retry-after": seconds}, 0.0)
            self.assertEqual(message, str(context.exception))

    def test_exhausted_quota_waits_until_the_reset_time(self) -> None:
        head = "HTTP/2.0 403 Forbidden\r\nX-Ratelimit-Remaining: 0\r\nX-Ratelimit-Reset: 1030\r\n\r\n{}"
        client, sleeper = client_for(scripted(failed("gh: HTTP 403", head), ok("{}"))[0], now=1000.0)
        client.run(["api", "user"], headers=True)
        self.assertEqual([31.0], sleeper.waits)

    def test_a_wait_longer_than_the_limit_fails_instead_of_sleeping(self) -> None:
        head = "HTTP/2.0 403 Forbidden\r\nRetry-After: 3600\r\n\r\n{}"
        client, sleeper = client_for(scripted(failed(SECONDARY_LIMIT, head))[0])
        with self.assertRaises(GitHubError) as context:
            client.run(["api", "user"], headers=True)
        self.assertEqual("rate_limit", context.exception.kind)
        self.assertEqual("GitHub asked to wait 3600s before retrying; rerun later", str(context.exception))
        self.assertEqual([], sleeper.waits)

    def test_the_policy_values(self) -> None:
        policy = Backoff()
        self.assertEqual((5.0, 5, 300.0), (policy.base, policy.retries, policy.longest))
        self.assertEqual([5.0, 10.0, 20.0, 40.0, 80.0], [policy.wait(attempt, {}, 0.0) for attempt in range(5)])

    def test_without_retry_a_rate_limit_fails_at_once(self) -> None:
        run, calls = scripted(failed(SECONDARY_LIMIT))
        client, sleeper = client_for(run)
        with self.assertRaises(GitHubError) as context:
            client.run(["pr", "view"], retry=False)
        self.assertEqual(("rate_limit", SECONDARY_LIMIT), (context.exception.kind, str(context.exception)))
        self.assertEqual(([], 1), (sleeper.waits, len(calls)))

    def test_other_failures_are_not_retried(self) -> None:
        run, calls = scripted(failed("gh: Bad credentials (HTTP 401)"))
        client, sleeper = client_for(run)
        with self.assertRaises(GitHubError) as context:
            client.run(["api", "user"])
        self.assertEqual("authentication", context.exception.kind)
        self.assertEqual(([], 1), (sleeper.waits, len(calls)))

    def test_a_failure_s_reason_is_one_bounded_line_and_its_stderr_is_kept_whole(self) -> None:
        # A failure a caller prints whole, such as an error page gh relays, says why in one bounded line.
        stderr = "".join(f"gh: line {index} of an error page\n" for index in range(60))
        client, _ = client_for(scripted(failed(stderr))[0])
        with self.assertRaises(GitHubError) as context:
            client.run(["pr", "view", "1"])
        self.assertEqual(reason_line(stderr), str(context.exception))
        self.assertLessEqual(len(str(context.exception)), REASON_CHARACTERS + len("..."))
        self.assertEqual((stderr, 1), (context.exception.stderr, context.exception.returncode))

    def test_a_refused_api_request_s_reasons_join_its_stderr_on_one_bounded_line(self) -> None:
        # The reasons a refused request's body gives join gh's stderr, and the whole is bounded, however many there are.
        reasons = [
            {"message": f"Reason {index} of a long refusal,\nover two lines.", "code": "invalid"} for index in range(40)
        ]
        client, _ = client_for(
            scripted(failed("gh: Validation Failed (HTTP 422)\n", json.dumps({"errors": reasons})))[0]
        )
        with self.assertRaises(GitHubError) as context:
            client.run(["api", "search/issues?q=author:nobody"])
        message = str(context.exception)
        self.assertTrue(
            message.startswith("gh: Validation Failed (HTTP 422): Reason 0 of a long refusal, over two"), message
        )
        self.assertNotIn("\n", message)
        self.assertLessEqual(len(message), REASON_CHARACTERS + len("..."))

    def test_a_graphql_failure_s_messages_are_one_bounded_line(self) -> None:
        errors = [
            {"type": "FORBIDDEN", "message": f"Resource {index} not accessible\nby this token."} for index in range(40)
        ]
        error = graphql_failure({"errors": errors})
        assert error is not None
        self.assertTrue(
            str(error).startswith("GraphQL request failed (FORBIDDEN): Resource 0 not accessible by"), error
        )
        self.assertNotIn("\n", str(error))
        self.assertLessEqual(len(str(error)), REASON_CHARACTERS + len("..."))

    def test_an_empty_stderr_still_names_the_failure_and_its_exit_code(self) -> None:
        client, _ = client_for(scripted(CommandResult(4, "", ""))[0])
        with self.assertRaisesRegex(GitHubError, "gh api failed with exit code 4") as context:
            client.run(["api", "user"])
        self.assertEqual(4, context.exception.returncode)

    def test_a_gh_a_signal_or_a_windows_status_ended_is_named_with_the_status(self) -> None:
        for code, ended in ((-15, "-15 (status SIGTERM)"), (3_221_225_477, "3221225477 (status 0xC0000005)")):
            client, _ = client_for(scripted(CommandResult(code, "", ""))[0])
            with self.subTest(code=code), self.assertRaises(GitHubError) as context:
                client.run(["api", "user"])
            self.assertEqual(f"gh api failed with exit code {ended}", str(context.exception))

    def test_a_refused_api_request_carries_the_reasons_its_body_gives(self) -> None:
        reason = "The listed users cannot be searched either because the users do not exist\nor you cannot view them."
        body = json.dumps(
            {"message": "Validation Failed", "errors": [{"message": reason, "code": "invalid"}, {"code": "missing"}]}
        )
        head = "HTTP/2.0 422 Unprocessable Entity\r\nContent-Type: application/json\r\n\r\n"
        for stdout, headers in ((head + body, True), (body, False)):
            client, sleeper = client_for(scripted(failed("gh: Validation Failed (HTTP 422)\n", stdout))[0])
            with self.subTest(headers=headers), self.assertRaises(GitHubError) as context:
                client.run(["api", "search/issues?q=author:nobody"], headers=headers)
            self.assertEqual(
                "gh: Validation Failed (HTTP 422): The listed users cannot be searched either because the users do "
                "not exist or you cannot view them.",
                str(context.exception),
            )
            self.assertEqual(("api", []), (context.exception.kind, sleeper.waits))

    def test_a_reason_gh_already_printed_or_a_body_without_reasons_adds_nothing(self) -> None:
        client, _ = client_for(scripted(failed("gh: pull request not found\n", USER_NOT_FOUND))[0])
        with self.assertRaises(GitHubError) as context:
            client.run(["pr", "view", "5"])
        self.assertEqual("gh: pull request not found", str(context.exception), "only gh api prints a response body")


BAD_GATEWAY = "gh: Bad Gateway (HTTP 502)"
UNKNOWN_OUTCOME = "GitHub may have applied it, so check before repeating it"


class PartialGraphqlTests(unittest.TestCase):
    """A GraphQL answer whose only errors the caller accepts, as a node the viewer may not read, is a result, with its
    data, whether gh exited 0 or 1 with it; any other error, an answer without data, or another failure still fails."""

    FORBIDDEN: ClassVar[dict[str, Any]] = {
        "type": "FORBIDDEN",
        "path": ["node", 0],
        "message": "Resource not accessible",
    }
    DATA: ClassVar[dict[str, Any]] = {"node": [None, {"id": 1}]}

    @staticmethod
    def accept(error: Any) -> bool:
        return isinstance(error, dict) and error.get("type") == "FORBIDDEN"

    def test_an_accepted_error_keeps_the_data_whether_gh_exits_0_or_1(self) -> None:
        body = json.dumps({"data": self.DATA, "errors": [self.FORBIDDEN]})
        for answer in (ok(body), failed("gh: Resource not accessible", body)):
            with self.subTest(code=answer.returncode):
                run, calls = scripted(answer)
                client, _sleeper = client_for(run)
                self.assertEqual(self.DATA, client.partial_graphql(["api", "graphql"], self.accept)["data"])
                self.assertEqual([["gh", "api", "graphql"]], calls)

    def test_an_error_the_caller_refuses_or_no_data_fails_as_a_graphql_error_does(self) -> None:
        other = {"type": "INTERNAL", "message": "boom"}
        cases = [
            (ok(json.dumps({"data": self.DATA, "errors": [self.FORBIDDEN, other]})), "INTERNAL"),
            (failed("gh: boom", json.dumps({"data": self.DATA, "errors": [other]})), "boom"),
            (ok(json.dumps({"data": None, "errors": [self.FORBIDDEN]})), "FORBIDDEN"),
            (failed("gh: Resource not accessible", json.dumps({"errors": [self.FORBIDDEN]})), "not accessible"),
            (failed("gh: Resource not accessible", "not json"), "not accessible"),
            (CommandResult(2, json.dumps({"data": self.DATA, "errors": [self.FORBIDDEN]}), "gh: crashed"), "crashed"),
        ]
        for answer, message in cases:
            with self.subTest(message=message):
                run, _calls = scripted(answer)
                client, _sleeper = client_for(run)
                with self.assertRaisesRegex(GitHubError, message):
                    client.partial_graphql(["api", "graphql"], self.accept, retry=False)

    def test_an_answer_without_errors_is_returned_as_it_is(self) -> None:
        run, _calls = scripted(ok(json.dumps({"data": self.DATA})))
        client, _sleeper = client_for(run)
        self.assertEqual({"data": self.DATA}, client.partial_graphql(["api", "graphql"], self.accept))


class CappedListTests(unittest.TestCase):
    def test_a_listing_asks_for_one_more_and_says_when_github_held_more(self) -> None:
        run, calls = scripted(ok("[1, 2, 3]"), ok("[1, 2]"), ok("[]"))
        client, _sleeper = client_for(run)
        arguments = ["pr", "list", "--state", "open", "--json", "number"]
        self.assertEqual(Listing([1, 2], cut=True), client.capped_list(arguments, 2))
        self.assertEqual(["gh", *arguments, "--limit", "3"], calls[0])
        self.assertEqual(Listing([1, 2], cut=False), client.capped_list(arguments, 2))
        self.assertEqual(Listing([], cut=False), client.capped_list(arguments, 2))

    def test_a_limit_of_its_own_or_below_one_is_refused_before_gh_runs(self) -> None:
        run, calls = scripted()
        client, _sleeper = client_for(run)
        for arguments, limit in (
            (["pr", "list", "--limit", "5"], 2),
            (["pr", "list", "--limit=5"], 2),
            (["pr", "list", "-L5"], 2),
            (["pr", "list", "-L", "5"], 2),
            (["pr", "list"], 0),
            (["pr", "list"], True),
        ):
            with self.subTest(arguments=arguments, limit=limit), self.assertRaises(GitHubError) as context:
                client.capped_list(arguments, limit)
            self.assertEqual("input", context.exception.kind)
        self.assertEqual([], calls)

    def test_an_answer_that_is_not_a_list_is_malformed(self) -> None:
        run, _calls = scripted(ok('{"number": 1}'))
        client, _sleeper = client_for(run)
        with self.assertRaises(GitHubError) as context:
            client.capped_list(["pr", "list", "--state", "open"], 2)
        self.assertEqual("malformed", context.exception.kind)
        self.assertEqual("gh pr list answered with something that is not a list", str(context.exception))

    def test_a_limit_of_one_asks_for_two(self) -> None:
        run, calls = scripted(ok("[1]"))
        client, _sleeper = client_for(run)
        self.assertEqual(Listing([1], cut=False), client.capped_list(["pr", "list"], 1))
        self.assertEqual(["gh", "pr", "list", "--limit", "2"], calls[0])

    def test_the_refusals_name_what_is_wrong(self) -> None:
        client, _sleeper = client_for(scripted()[0])
        with self.assertRaises(GitHubError) as low:
            client.capped_list(["pr", "list"], 0)
        self.assertEqual("a capped listing needs a limit of at least 1, not 0", str(low.exception))
        with self.assertRaises(GitHubError) as own:
            client.capped_list(["pr", "list", "--limit=5"], 2)
        self.assertEqual("a capped listing sets its own --limit; the arguments name one", str(own.exception))

    def test_a_limit_inside_a_shorthand_cluster_is_refused_as_gh_reads_it(self) -> None:
        # gh reads -wL5 as -w and -L 5, and -L=5 as -L 5; a letter that takes a value takes the rest of the word.
        client, _sleeper = client_for(scripted()[0])
        for limit in (["-L", "5"], ["-L5"], ["-L=5"], ["-wL5"], ["-wL", "5"], ["--limit", "5"]):
            with self.subTest(limit=limit), self.assertRaises(GitHubError) as own:
                client.capped_list(["pr", "list", *limit], 2)
            self.assertEqual("input", own.exception.kind)
        run, calls = scripted(ok("[]"))
        client, _sleeper = client_for(run)
        self.assertEqual(Listing([], cut=False), client.capped_list(["pr", "list", "-sLOCKED", "-RL/r"], 2))
        self.assertEqual(["gh", "pr", "list", "-sLOCKED", "-RL/r", "--limit", "3"], calls[0])

    def test_a_rate_limit_is_waited_out_unless_the_caller_turns_retry_off(self) -> None:
        run, calls = scripted(failed(SECONDARY_LIMIT), ok("[]"))
        client, sleeper = client_for(run)
        self.assertEqual(Listing([], cut=False), client.capped_list(["pr", "list"], 2))
        self.assertEqual(2, len(calls))
        self.assertEqual(1, len(sleeper.waits))
        run, calls = scripted(failed(SECONDARY_LIMIT))
        client, sleeper = client_for(run)
        with self.assertRaises(GitHubError) as context:
            client.capped_list(["pr", "list"], 2, retry=False)
        self.assertEqual("rate_limit", context.exception.kind)
        self.assertEqual((1, []), (len(calls), sleeper.waits))


class TransientTests(unittest.TestCase):
    def test_a_transient_read_is_retried_then_succeeds(self) -> None:
        run, calls = scripted(failed(BAD_GATEWAY), ok('{"login": "octo"}'))
        client, sleeper = client_for(run)
        self.assertEqual('{"login": "octo"}', client.run(["api", "user"]).stdout)
        self.assertEqual([2.0], sleeper.waits)
        self.assertEqual([["gh", "api", "user"]] * 2, calls)

    def test_a_transient_read_fails_after_its_retries_in_the_existing_shape(self) -> None:
        run, calls = scripted(*[failed(BAD_GATEWAY)] * 3)
        client, sleeper = client_for(run)
        with self.assertRaises(GitHubError) as context:
            client.json(["pr", "view", "7", "--json", "title"])
        self.assertEqual(f"{BAD_GATEWAY} (gave up after 2 retries)", str(context.exception))
        self.assertEqual(("api", True), (context.exception.kind, context.exception.transient))
        self.assertEqual(BAD_GATEWAY, context.exception.stderr)
        self.assertEqual([2.0, 4.0], sleeper.waits)
        self.assertEqual(3, len(calls))

    def test_a_dropped_connection_on_a_download_is_retried(self) -> None:
        answers = [failed("connection reset by peer"), ok("")]

        def downloader(arguments: Sequence[str], target: Path) -> CommandResult:
            return answers.pop(0)

        sleeper = Recorder()
        client = GitHubClient(sleeper=sleeper, clock=sleeper.clock, downloader=downloader)
        with tempfile.TemporaryDirectory() as temporary:
            client.download(["api", "repos/o/r/tarball/abc"], Path(temporary) / "source.tar.gz")
        self.assertEqual(([2.0], []), (sleeper.waits, answers))

    def test_without_retry_a_transient_read_fails_at_once_unchanged(self) -> None:
        run, calls = scripted(failed(BAD_GATEWAY))
        client, sleeper = client_for(run)
        with self.assertRaises(GitHubError) as context:
            client.run(["api", "user"], retry=False)
        self.assertEqual(("api", BAD_GATEWAY), (context.exception.kind, str(context.exception)))
        self.assertEqual(([], 1), (sleeper.waits, len(calls)))

    def test_a_change_that_ran_out_its_time_limit_is_an_unknown_outcome_and_a_read_stays_a_timeout(self) -> None:
        stalled = "GitHub CLI did not finish within 1 seconds"

        def stall(arguments: Sequence[str]) -> CommandResult:
            raise GitHubError(stalled, kind="timeout")

        client, sleeper = client_for(stall)
        with self.assertRaises(GitHubError) as context:
            client.run(["pr", "merge", "7", "--squash"])
        self.assertEqual("unknown_outcome", context.exception.kind)
        self.assertEqual(
            f"{stalled} (the outcome of this gh pr merge request is unknown: {UNKNOWN_OUTCOME})",
            str(context.exception),
        )
        with self.assertRaises(GitHubError) as context:
            client.run(["pr", "view", "7"])
        self.assertEqual(("timeout", stalled), (context.exception.kind, str(context.exception)))
        self.assertEqual([], sleeper.waits)

    def test_a_change_still_fails_permanently_and_waits_out_a_rate_limit(self) -> None:
        arguments = ["api", "-X", "DELETE", "repos/o/r/git/refs/heads/topic"]
        client, sleeper = client_for(scripted(failed("gh: Not Found (HTTP 404)"))[0])
        with self.assertRaises(GitHubError) as context:
            client.run(arguments)
        self.assertEqual(("not_found", []), (context.exception.kind, sleeper.waits))
        run, calls = scripted(failed(SECONDARY_LIMIT), ok())
        client, sleeper = client_for(run)
        client.run(arguments)
        self.assertEqual(([5.0], 2), (sleeper.waits, len(calls)))

    def test_rate_limits_and_transient_failures_keep_separate_bounded_counts(self) -> None:
        run, calls = scripted(
            failed(SECONDARY_LIMIT), failed(BAD_GATEWAY), failed(SECONDARY_LIMIT), failed(BAD_GATEWAY), ok()
        )
        client, sleeper = client_for(run)
        client.run(["api", "user"])
        self.assertEqual([5.0, 2.0, 10.0, 4.0], sleeper.waits)
        self.assertEqual(5, len(calls))

    def test_the_worst_case_is_a_finite_number_of_bounded_attempts(self) -> None:
        # Every rate-limit retry and every transient retry spent on one read, each attempt failing.
        answers = [failed(SECONDARY_LIMIT)] * 5 + [failed(BAD_GATEWAY)] * 2 + [failed(SECONDARY_LIMIT)]
        run, calls = scripted(*answers)
        client, sleeper = client_for(run)
        with self.assertRaises(GitHubError) as context:
            client.run(["api", "user"])
        self.assertEqual(f"{SECONDARY_LIMIT} (gave up after 5 retries)", str(context.exception))
        self.assertEqual(8, len(calls))
        self.assertEqual(161.0, sum(sleeper.waits))

    def test_the_transient_policy_values(self) -> None:
        policy = Backoff()
        self.assertEqual((2.0, 2), (policy.transient_base, policy.transient_retries))
        self.assertEqual([2.0, 4.0], [policy.transient_wait(attempt) for attempt in range(2)])
        self.assertEqual(frozenset({502, 503, 504}), github_client.TRANSIENT_STATUSES)


class RequestTests(unittest.TestCase):
    def test_parse_may_ask_for_a_retry_or_fail(self) -> None:
        answers = iter([GitHubError("timed out", kind="incomplete", retryable=True), None])

        def parse(result: CommandResult) -> str:
            problem = next(answers)
            if problem is not None:
                raise problem
            return result.stdout

        client, sleeper = client_for(scripted(ok("first"), ok("second"))[0])
        self.assertEqual("second", client.request(["api", "search/issues"], parse))
        self.assertEqual([5.0], sleeper.waits)

        def fatal(result: CommandResult) -> str:
            raise GitHubError("bad shape", kind="malformed")

        client, sleeper = client_for(scripted(ok())[0])
        with self.assertRaises(GitHubError) as context:
            client.request(["api", "user"], fatal)
        self.assertEqual(("malformed", []), (context.exception.kind, sleeper.waits))

    def test_headers_are_requested_and_split_from_the_body(self) -> None:
        stdout = 'HTTP/2.0 200 OK\r\nX-Ratelimit-Remaining: 29\r\n\r\n{"items": []}'
        run, calls = scripted(ok(stdout))
        client, _ = client_for(run)
        self.assertEqual('{"items": []}', client.run(["api", "search/issues?q=x"], headers=True).stdout)
        self.assertEqual(["gh", "api", "-i", "search/issues?q=x"], calls[0])

    def test_sso_partial_results_fail_closed(self) -> None:
        stdout = "HTTP/2.0 200 OK\r\nX-Github-Sso: partial-results; organizations=21955855\r\n\r\n{}"
        client, sleeper = client_for(scripted(ok(stdout))[0])
        with self.assertRaises(GitHubError) as context:
            client.run(["api", "search/issues?q=x"], headers=True)
        self.assertEqual(("sso_partial", []), (context.exception.kind, sleeper.waits))
        self.assertIn("21955855", str(context.exception))

    def test_an_sso_header_listing_many_organizations_is_one_bounded_line(self) -> None:
        organizations = ",".join(str(21955855 + index) for index in range(200))
        stdout = f"HTTP/2.0 200 OK\r\nX-Github-Sso: partial-results; organizations={organizations}\r\n\r\n{{}}"
        client, _sleeper = client_for(scripted(ok(stdout))[0])
        with self.assertRaises(GitHubError) as context:
            client.run(["api", "search/issues?q=x"], headers=True)
        message = str(context.exception)
        self.assertTrue(message.startswith("GitHub omitted results from organizations this token is not"), message)
        self.assertIn("21955855", message)
        self.assertLessEqual(len(message), REASON_CHARACTERS + len("..."))

    def test_a_pacer_sees_every_attempt_in_order(self) -> None:
        events: list[str] = []

        class Pacer:
            def before(self) -> None:
                events.append("before")

            def after(self, error: GitHubError | None) -> None:
                events.append("ok" if error is None else error.kind)

        client, _ = client_for(scripted(failed(SECONDARY_LIMIT), ok())[0])
        client.run(["api", "search/issues"], pacer=Pacer())
        self.assertEqual(["before", "rate_limit", "before", "ok"], events)

    def test_split_response_reads_the_status_line_and_headers(self) -> None:
        response = split_response("HTTP/2.0 404 Not Found\r\nRetry-After: 7\r\nX-A: b\r\n\r\nbody\n\nmore")
        self.assertEqual((404, {"retry-after": "7", "x-a": "b"}, "body\n\nmore"), response)
        self.assertEqual((None, {}, '{"plain": true}'), split_response('{"plain": true}'))

    def test_a_header_holding_a_character_http_ends_no_line_at_is_one_header(self) -> None:
        # gh ends a header line at CRLF, never at a line separator or a next line, which stay in the value.
        response = split_response("HTTP/2.0 200 OK\r\nX-A: a\u2028b\r\nX-B: c\x85d\r\nLink: e\r\n\r\nbody")
        self.assertEqual((200, {"x-a": "a\u2028b", "x-b": "c\x85d", "link": "e"}, "body"), response)


class DecodingTests(unittest.TestCase):
    def test_a_failure_message_is_valid_unicode(self) -> None:
        client, _ = client_for(scripted(failed(undecodable(b"gh: caf\xe9 Not Found (HTTP 404)")))[0])
        with self.assertRaises(GitHubError) as context:
            client.run(["api", "repos/o/r"])
        self.assertEqual(
            ("not_found", "gh: caf\ufffd Not Found (HTTP 404)"), (context.exception.kind, str(context.exception))
        )
        str(context.exception).encode("utf-8")

    def test_command_result_is_frozen(self) -> None:
        result = CommandResult(0, "out", "err")
        self.assertEqual(0, result.replaced)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            result.stdout = "changed"  # type: ignore[misc]  # the assignment is what the test proves fails

    def test_runner_decodes_bytes_that_are_not_utf8_without_losing_them(self) -> None:
        program = "import sys; sys.stdout.buffer.write(b'caf\\xe9'); sys.stderr.buffer.write(b'bad \\xff')"
        result = github_client.subprocess_runner([sys.executable, "-c", program])
        self.assertEqual((0, "caf\udce9", "bad \udcff"), (result.returncode, result.stdout, result.stderr))

    def test_missing_cli_is_a_prerequisite_error(self) -> None:
        sanitized_environment(self)
        with (
            mock.patch.object(github_client, "run_bounded") as run,
            self.assertRaises(GitHubError) as context,
        ):
            github_client.subprocess_runner(["gh", "api", "user"])
        self.assertEqual("prerequisite", context.exception.kind)
        self.assertEqual(github_client.MISSING_CLI, str(context.exception))
        run.assert_not_called()

    def test_a_temporary_file_or_folder_the_runner_cannot_use_is_an_execution_error_never_a_missing_cli(self) -> None:
        # With no writable temporary directory, as in a read-only sandbox, tempfile raises FileNotFoundError before gh
        # starts, and a working folder that does not exist fails the start the same way; gh is installed in both.
        install_gh(sanitized_environment(self)[0])
        refused = FileNotFoundError(errno.ENOENT, "No usable temporary directory found in ['a read-only folder']")

        def no_temporary_file(*_: object, **__: object) -> None:
            raise refused

        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "out"
            attempts: dict[str, Callable[[], object]] = {
                "run": lambda: github_client.subprocess_runner(["gh", "--version"]),
                "download": lambda: github_client.subprocess_downloader(["gh", "--version"], target),
            }
            for name, attempt in attempts.items():
                with self.subTest(attempt=name):
                    with (
                        mock.patch.object(
                            bounded_process, "tempfile", types.SimpleNamespace(TemporaryFile=no_temporary_file)
                        ),
                        self.assertRaises(GitHubError) as context,
                    ):
                        attempt()
                    self.assertEqual(
                        ("execution", f"GitHub CLI could not be started: {refused}"),
                        (context.exception.kind, str(context.exception)),
                    )
                    self.assertIs(refused, context.exception.__cause__)
            with self.subTest(attempt="missing working folder"):
                missing = Path(temporary) / "no such folder"
                with self.assertRaises(GitHubError) as context:
                    github_client.subprocess_runner(["gh", "--version"], cwd=missing)
                self.assertEqual("execution", context.exception.kind)
                self.assertIsInstance(context.exception.__cause__, OSError)
                self.assertNotEqual(github_client.MISSING_CLI, str(context.exception))

    def test_a_cli_that_cannot_start_is_an_execution_error(self) -> None:
        install_gh(sanitized_environment(self)[0])
        with (
            mock.patch.object(github_client, "run_bounded", side_effect=PermissionError("denied")),
            self.assertRaises(GitHubError) as context,
        ):
            github_client.subprocess_runner(["gh", "api", "user"])
        self.assertEqual("execution", context.exception.kind)


class DownloadTests(unittest.TestCase):
    def test_download_writes_the_exact_bytes(self) -> None:
        data = bytes(range(256)) * 4
        program = f"import sys; sys.stdout.buffer.write({data!r})"
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "archive.tar.gz"
            result = github_client.subprocess_downloader([sys.executable, "-c", program], target)
            self.assertEqual(0, result.returncode)
            self.assertEqual(data, target.read_bytes())

    def test_download_retries_a_rate_limit_and_classifies_failures(self) -> None:
        answers = [failed(SECONDARY_LIMIT), ok(""), failed("gh: Not Found (HTTP 404)")]
        calls: list[tuple[list[str], Path]] = []

        def downloader(arguments: Sequence[str], target: Path) -> CommandResult:
            calls.append((list(arguments), target))
            target.write_bytes(b"partial" if answers[0].returncode else b"whole")
            return answers.pop(0)

        sleeper = Recorder()
        client = GitHubClient(sleeper=sleeper, clock=sleeper.clock, downloader=downloader)
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "source.tar.gz"
            client.download(["api", "repos/o/r/tarball/abc"], target)
            self.assertEqual(b"whole", target.read_bytes())
            self.assertEqual([5.0], sleeper.waits)
            self.assertEqual([["gh", "api", "repos/o/r/tarball/abc"]] * 2, [call[0] for call in calls])
            with self.assertRaises(GitHubError) as context:
                client.download(["api", "repos/o/r/tarball/abc"], target)
            self.assertEqual("not_found", context.exception.kind)

    def test_missing_cli_is_a_prerequisite_error_for_a_download(self) -> None:
        sanitized_environment(self)
        with (
            tempfile.TemporaryDirectory() as temporary,
            mock.patch.object(github_client, "run_bounded") as run,
            self.assertRaises(GitHubError) as context,
        ):
            github_client.subprocess_downloader(["gh", "api", "x"], Path(temporary) / "out")
        self.assertEqual("prerequisite", context.exception.kind)
        run.assert_not_called()


class JsonTests(unittest.TestCase):
    def test_json_parses_the_body_or_fails_as_malformed(self) -> None:
        client, _ = client_for(scripted(ok('{"login": "octo"}'), ok("not-json"))[0])
        payload: Any = client.json(["api", "user"])
        self.assertEqual({"login": "octo"}, payload)
        with self.assertRaises(GitHubError) as context:
            client.json(["api", "user"])
        self.assertEqual("malformed", context.exception.kind)
        self.assertIn("malformed JSON", str(context.exception))

    def test_json_fails_as_malformed_on_a_repeated_key_nan_or_an_over_long_integer(self) -> None:
        for body in ('{"login": "a", "login": "b"}', '{"count": NaN}', "9" * 5000):
            with self.subTest(body=body[:20]), self.assertRaises(GitHubError) as context:
                github_client.json_body(github_client.CommandResult(0, body, ""))
            self.assertEqual("malformed", context.exception.kind)

    def test_a_refused_body_that_is_not_such_json_gives_no_reason(self) -> None:
        self.assertEqual(["bad"], github_client.body_reasons('{"errors": [{"message": "bad"}]}'))
        for body in ('{"errors": [], "errors": [{"message": "bad"}]}', '{"errors": NaN}', "9" * 5000, "["):
            with self.subTest(body=body[:20]):
                self.assertEqual([], github_client.body_reasons(body))

    def test_json_body_is_the_one_parse_a_callers_own_parse_reuses(self) -> None:
        self.assertEqual([1, "two"], github_client.json_body(github_client.CommandResult(0, '[1, "two"]', "")))

    def test_json_retries_a_graphql_rate_limit_in_the_body(self) -> None:
        limited = json.dumps({"errors": [{"type": "RATE_LIMITED", "message": "slow down"}]})
        client, sleeper = client_for(scripted(ok(limited), ok('{"data": {}}'))[0])
        self.assertEqual({"data": {}}, client.json(["api", "graphql"], graphql=True))
        self.assertEqual([5.0], sleeper.waits)


class SubprocessRunnerContractTests(unittest.TestCase):
    def test_runner_runs_through_the_bounded_layer_and_captures_both_streams(self) -> None:
        program = str(install_gh(sanitized_environment(self)[0]))
        finished = bounded_process.Finished(3, b"o", b"e")
        with mock.patch.object(github_client, "run_bounded", return_value=finished) as run:
            result = github_client.subprocess_runner(["gh", "api", "user"])
        self.assertEqual(CommandResult(3, "o", "e"), result)
        self.assertEqual(mock.call([program, "api", "user"], 300.0, stdout=None, cwd=None), run.call_args)

    def test_both_runners_start_the_gh_the_shared_locator_finds_by_its_absolute_path(self) -> None:
        # A GitHub CLI only in WinGet's Links folder, as `deploy.py check` finds it, runs from there, and one on
        # PATH comes first; process creation alone would look on PATH only.
        path_folder, links = sanitized_environment(self)
        linked = install_gh(links)
        finished = bounded_process.Finished(0, b"", b"")
        with (
            mock.patch.object(github_client, "run_bounded", return_value=finished) as run,
            tempfile.TemporaryDirectory() as temporary,
        ):
            github_client.subprocess_runner(["gh", "api", "user"])
            github_client.subprocess_downloader(["gh", "api", "x"], Path(temporary) / "out")
            on_path = install_gh(path_folder)
            github_client.subprocess_runner(["gh", "api", "user"])
        started = [Path(call.args[0][0]) for call in run.call_args_list]
        self.assertEqual([linked, linked, on_path], started)
        self.assertTrue(all(program.is_absolute() for program in started))
        self.assertEqual(
            [["api", "user"], ["api", "x"], ["api", "user"]], [call.args[0][1:] for call in run.call_args_list]
        )

    def test_runner_runs_in_the_directory_it_is_given(self) -> None:
        directory = Path(self.directory()) / "a repository"
        directory.mkdir()
        result = github_client.subprocess_runner([sys.executable, "-c", "import os; print(os.getcwd())"], cwd=directory)
        self.assertEqual(directory.resolve(), Path(result.stdout.strip()).resolve())

    def test_a_command_that_runs_too_long_is_a_timeout_and_is_not_retried(self) -> None:
        program = "import time; time.sleep(30)"
        with self.assertRaises(GitHubError) as context:
            github_client.subprocess_runner([sys.executable, "-c", program], timeout=0.5)
        self.assertEqual(("timeout", False), (context.exception.kind, context.exception.retryable))
        self.assertIn("did not finish within 0.5 seconds", str(context.exception))
        with self.assertRaises(GitHubError) as context:
            github_client.subprocess_downloader(
                [sys.executable, "-c", program], Path(self.directory()) / "out", timeout=0.5
            )
        self.assertEqual("timeout", context.exception.kind)

        calls: list[Sequence[str]] = []

        def stalled(arguments: Sequence[str]) -> CommandResult:
            calls.append(arguments)
            raise GitHubError("GitHub CLI did not finish within 1 seconds", kind="timeout")

        client, sleeper = client_for(stalled)
        with self.assertRaises(GitHubError) as context:
            client.run(["api", "user"])
        self.assertEqual(("timeout", 1, []), (context.exception.kind, len(calls), sleeper.waits))

    def test_the_client_timeout_bounds_its_default_runners(self) -> None:
        install_gh(sanitized_environment(self)[0])
        finished = bounded_process.Finished(0, b"{}", b"")
        with (
            mock.patch.object(github_client, "run_bounded", return_value=finished) as run,
            tempfile.TemporaryDirectory() as temporary,
        ):
            client = GitHubClient(timeout=7.5)
            client.run(["api", "user"])
            client.download(["api", "x"], Path(temporary) / "out")
            GitHubClient().run(["api", "user"])
        self.assertEqual([7.5, 7.5, 300.0], [call.args[1] for call in run.call_args_list])
        self.assertEqual(300.0, github_client.DEFAULT_TIMEOUT_SECONDS)

    def directory(self) -> str:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        return temporary.name


def command_id(value: object) -> str | None:
    """A test ID that reads an argument list as the gh command it runs, leaving every other value's ID to pytest."""
    return " ".join(["gh", *value]) if isinstance(value, list) else None


@pytest.mark.parametrize(
    ("stderr", "kind"),
    [
        pytest.param("gh: API rate limit exceeded for user ID 1234. (HTTP 403)", "rate_limit", id="primary-limit"),
        pytest.param(SECONDARY_LIMIT, "rate_limit", id="secondary-limit"),
        pytest.param("gh: HTTP 429: Too Many Requests", "rate_limit", id="too-many-requests"),
        pytest.param("gh: Bad credentials (HTTP 401)", "authentication", id="bad-credentials"),
        pytest.param("gh: Requires authentication (HTTP 401)", "authentication", id="requires-authentication"),
        pytest.param(
            "You are not logged into any GitHub hosts. To log in, run: gh auth login",
            "authentication",
            id="not-logged-in",
        ),
        pytest.param("To get started with GitHub CLI, please run:  gh auth login", "authentication", id="get-started"),
        pytest.param("gh: Only the first 1000 search results are available (HTTP 422)", "search_cap", id="search-cap"),
        pytest.param(
            "gh: Resource protected by organization SAML enforcement. (HTTP 403)", "forbidden", id="saml-enforcement"
        ),
        pytest.param("gh: Not Found (HTTP 404)", "not_found", id="not-found"),
        pytest.param(
            "HTTP 404: Not Found (https://api.github.com/repos/o/r/pulls/9)", "not_found", id="not-found-with-a-url"
        ),
        pytest.param(
            "error connecting to api.github.com\ncheck your internet connection or https://githubstatus.com",
            "network",
            id="error-connecting",
        ),
        pytest.param(
            'Get "https://api.github.com/user": dial tcp: lookup api.github.com: no such host',
            "network",
            id="no-such-host",
        ),
        pytest.param(
            "read tcp 10.0.0.2:51000->140.82.112.6:443: wsarecv: connection reset by peer",
            "network",
            id="connection-reset",
        ),
        pytest.param("dial tcp 140.82.112.6:443: connect: connection refused", "network", id="connection-refused"),
        pytest.param(
            'Post "https://api.github.com/graphql": net/http: TLS handshake timeout',
            "network",
            id="tls-handshake-timeout",
        ),
        pytest.param("dial tcp 140.82.112.6:443: i/o timeout", "network", id="i-o-timeout"),
        pytest.param("gh: Validation Failed (HTTP 422)", "api", id="validation-failed"),
        pytest.param("gh: Server Error (HTTP 502)", "api", id="server-error"),
        pytest.param(
            "GraphQL: Could not resolve to a Repository with the name 'o/r'. (repository)",
            "api",
            id="graphql-could-not-resolve",
        ),
        pytest.param("", "api", id="empty"),
    ],
)
def test_every_failure_class_from_literal_gh_stderr(stderr: str, kind: str) -> None:
    assert kind == classify_failure(stderr)


@pytest.mark.parametrize(
    ("errors", "kind", "retryable"),
    [
        pytest.param([{"type": "RATE_LIMITED", "message": "slow down"}], "rate_limit", True, id="RATE_LIMITED"),
        pytest.param([{"type": "NOT_FOUND", "message": "gone"}], "not_found", False, id="NOT_FOUND"),
        pytest.param([{"type": "FORBIDDEN", "message": "SSO"}], "forbidden", False, id="FORBIDDEN"),
        pytest.param([{"type": "SOMETHING", "message": "odd"}], "api", False, id="another-type"),
        pytest.param({"message": "a lone error"}, "api", False, id="a-lone-error"),
    ],
)
def test_graphql_body_errors_are_classified_by_type(errors: object, kind: str, retryable: bool) -> None:
    error = graphql_failure({"errors": errors})
    if error is None:
        raise AssertionError("each case is a GraphQL failure")
    assert (kind, retryable) == (error.kind, error.retryable)
    assert str(error).startswith("GraphQL request failed"), str(error)


@pytest.mark.parametrize(
    "stderr", ["gh: HTTP 429", "gh: HTTP 401", "error connecting to api.github.com", "gh: HTTP 502"]
)
def test_only_a_rate_limit_is_retryable(stderr: str) -> None:
    client, _ = client_for(scripted(failed(stderr))[0])
    with pytest.raises(GitHubError) as context:
        client.run(["api", "user"], retry=False)
    assert stderr.startswith("gh: HTTP 429") == context.value.retryable


@pytest.mark.parametrize(
    "stdout",
    [
        pytest.param(USER_NOT_FOUND, id="a-graphql-body"),
        pytest.param("", id="empty"),
        pytest.param("not json", id="not-json"),
        pytest.param("[]", id="an-empty-array"),
        pytest.param('{"errors": "text"}', id="errors-as-text"),
        pytest.param('{"errors": [{"message": 5}]}', id="a-message-that-is-not-text"),
    ],
)
def test_a_reason_gh_already_printed_or_a_body_without_reasons_adds_nothing(stdout: str) -> None:
    client, _ = client_for(scripted(failed("gh: Could not resolve to a User.\n", stdout))[0])
    with pytest.raises(GitHubError) as context:
        client.run(["api", "graphql"])
    assert str(context.value) == "gh: Could not resolve to a User."


@pytest.mark.parametrize(
    ("stderr", "stdout", "headers", "transient"),
    [
        pytest.param(BAD_GATEWAY, "", False, True, id="bad-gateway"),
        pytest.param(
            "HTTP 503: Service Unavailable (https://api.github.com/graphql)",
            "",
            False,
            True,
            id="service-unavailable",
        ),
        pytest.param("gh: Gateway Timeout (HTTP 504)", "", False, True, id="gateway-timeout"),
        pytest.param(
            "read tcp 10.0.0.2:51000->140.82.112.6:443: wsarecv: connection reset by peer",
            "",
            False,
            True,
            id="connection-reset",
        ),
        pytest.param("dial tcp 140.82.112.6:443: i/o timeout", "", False, True, id="i-o-timeout"),
        pytest.param(
            'Post "https://api.github.com/graphql": net/http: TLS handshake timeout',
            "",
            False,
            True,
            id="tls-handshake-timeout",
        ),
        pytest.param('Get "https://api.github.com/user": unexpected EOF', "", False, True, id="unexpected-eof"),
        pytest.param(
            "http2: server sent GOAWAY and closed the connection; LastStreamID=1999", "", False, True, id="goaway"
        ),
        pytest.param("gh: Server Error (HTTP 500)", "", False, False, id="server-error"),
        pytest.param("gh: Validation Failed (HTTP 422)", "", False, False, id="validation-failed"),
        pytest.param("gh: Not Found (HTTP 404)", "", False, False, id="not-found"),
        pytest.param("gh: Bad credentials (HTTP 401)", "", False, False, id="bad-credentials"),
        pytest.param(SECONDARY_LIMIT, "", False, False, id="secondary-limit"),
        pytest.param(
            "error connecting to api.github.com\ncheck your internet connection or https://githubstatus.com",
            "",
            False,
            False,
            id="error-connecting",
        ),
        pytest.param(
            "dial tcp 140.82.112.6:443: connect: connection refused", "", False, False, id="connection-refused"
        ),
        pytest.param("", "", False, False, id="empty"),
        *(
            pytest.param(
                "gh: request failed", f"HTTP/2.0 {status} Status\r\n\r\n{{}}", True, transient, id=f"status-{status}"
            )
            for status, transient in ((502, True), (503, True), (504, True), (500, False), (404, False))
        ),
    ],
)
def test_transient_failures_from_literal_gh_stderr_and_status(
    stderr: str, stdout: str, headers: bool, transient: bool
) -> None:
    client, _ = client_for(scripted(failed(stderr, stdout))[0])
    with pytest.raises(GitHubError) as context:
        client.run(["api", "user"], retry=False, headers=headers)
    assert transient == context.value.transient


@pytest.mark.parametrize(
    ("stderr", "kind"),
    [
        ("gh: Server Error (HTTP 500)", "api"),
        ("gh: Not Found (HTTP 404)", "not_found"),
        ("gh: Bad credentials (HTTP 401)", "authentication"),
        ("dial tcp 140.82.112.6:443: connect: connection refused", "network"),
    ],
)
def test_a_permanent_read_failure_is_not_retried(stderr: str, kind: str) -> None:
    run, calls = scripted(failed(stderr))
    client, sleeper = client_for(run)
    with pytest.raises(GitHubError) as context:
        client.run(["api", "repos/o/r"])
    assert (kind, stderr) == (context.value.kind, str(context.value))
    assert (sleeper.waits, len(calls)) == ([], 1)


@pytest.mark.parametrize("retry", [True, False])
@pytest.mark.parametrize(
    ("arguments", "change"),
    [
        (["api", "-X", "PATCH", "repos/o/r/issues/1", "-f", "state=closed"], "PATCH"),
        (["api", "repos/o/r/issues/1/comments", "-f", "body=hello"], "POST"),
        (["api", "graphql", "-f", "query=mutation { addStar(input: {}) { clientMutationId } }"], "POST"),
        (["pr", "comment", "7", "--body", "hello"], "gh pr comment"),
    ],
    ids=command_id,
)
def test_a_transient_failure_on_a_change_is_an_unknown_outcome_never_retried(
    arguments: list[str], change: str, retry: bool
) -> None:
    run, calls = scripted(failed(BAD_GATEWAY))
    client, sleeper = client_for(run)
    with pytest.raises(GitHubError) as context:
        client.run(arguments, retry=retry)
    assert context.value.kind == "unknown_outcome"
    assert f"{BAD_GATEWAY} (the outcome of this {change} request is unknown: {UNKNOWN_OUTCOME})" == str(context.value)
    assert context.value.stderr == BAD_GATEWAY
    assert (context.value.retryable, context.value.transient) == (False, True)
    assert (sleeper.waits, len(calls)) == ([], 1)


@pytest.mark.parametrize(
    ("arguments", "change"),
    [
        (["api", "user"], None),
        (["api", "--paginate", "--slurp", "repos/o/r/pulls?state=open"], None),
        (["api", "-H", "Accept: application/vnd.github.diff", "repos/o/r/pulls/7"], None),
        (["api", "--hostname", "github.com", "rate_limit"], None),
        (["api", "-X", "GET", "search/issues", "-f", "q=is:pr"], None),
        (["api", "--method=get", "search/issues", "-F", "per_page=100"], None),
        (["api", "-XHEAD", "repos/o/r"], None),
        (["api", "graphql", "-f", "query=query($after: String) { viewer { login } }", "-F", "n=5"], None),
        (["api", "graphql", "-F", "query={ viewer { login } }"], None),
        (["pr", "view", "7", "--json", "title"], None),
        (["pr", "list", "--repo", "o/r", "--json", "number"], None),
        (["run", "view", "42", "--log"], None),
        (["pr", "diff", "7"], None),
        (["pr", "checks", "7"], None),
        (["auth", "status"], None),
        (["search", "prs", "--author", "octo"], None),
        (["api", "repos/o/r/issues", "-f", "title=x"], "POST"),
        (["api", "repos/o/r/issues", "--raw-field=title=x"], "POST"),
        (["api", "repos/o/r/issues", "--input", "body.json"], "POST"),
        (["api", "-X", "PUT", "repos/o/r/topics"], "PUT"),
        (["api", "--method", "delete", "repos/o/r"], "DELETE"),
        (["api", "graphql", "-f", "query=mutation { addStar(input: {}) { clientMutationId } }"], "POST"),
        (["api", "graphql", "-f", "query=# a note\nmutation Close { closeIssue }"], "POST"),
        (["api", "graphql", "-F", "query=@query.graphql"], "POST"),
        (["api", "graphql", "--input", "query.json"], "POST"),
        (["api", "graphql"], None),  # gh sends a request with no fields as a GET
        (["api", "-H", "-X", "repos/o/r"], None),
        (["pr", "comment", "7", "--body", "x"], "gh pr comment"),
        (["pr", "merge", "7", "--squash"], "gh pr merge"),
        (["issue", "create", "--title", "x"], "gh issue create"),
        (["pr", "edit", "7", "--add-label", "view"], "gh pr edit"),
        (["workflow", "run", "validate.yml"], "gh workflow run"),
        (["browse"], "gh browse"),
        ([], "gh"),
    ],
    ids=command_id,
)
def test_reads_are_recognized_and_everything_else_is_a_change(arguments: list[str], change: str | None) -> None:
    assert change == github_client.change_of(arguments)


COMMENTS = "repos/o/r/issues/1/comments"


# gh's flag parser reads a word of shorthands letter by letter: -i (--include) takes no value, the first letter that
# takes one takes the rest of the word, a `=` before it dropped, or else the next word, and a letter `gh api` does not
# read leaves what gh sends unknown, so it counts as a change.
@pytest.mark.parametrize(
    ("arguments", "change", "attempts"),
    [
        (["api", COMMENTS, "-ifbody=hello"], "POST", 1),
        (["api", COMMENTS, "-iFbody=hello"], "POST", 1),
        (["api", COMMENTS, "-iXPOST"], "POST", 1),
        (["api", COMMENTS, "-iX", "POST"], "POST", 1),
        (["api", COMMENTS, "-fbody=hello"], "POST", 1),
        (["api", COMMENTS, "-X=POST"], "POST", 1),
        (["api", COMMENTS, "-i=true", "-f", "body=hello"], "POST", 1),
        (["api", "graphql", "-iFquery=mutation { addStar(input: {}) { clientMutationId } }"], "POST", 1),
        (["api", COMMENTS, "-zfbody=hello"], "gh api", 1),
        (["api", COMMENTS, "-h"], "gh api", 1),
        (["api", COMMENTS, "-X=GET"], None, 3),
        (["api", COMMENTS, "-iX=GET"], None, 3),
        (["api", COMMENTS, "-iXGET", "-fper_page=5"], None, 3),
        (["api", COMMENTS, "-iHAccept:x"], None, 3),
        (["api", "graphql", "-iFquery={ viewer { login } }"], None, 3),
        # No skill script may filter gh's output, so the client does not read a filter: its shorthand is a letter
        # `gh api` is not read for, and a long filter's value taken for the endpoint makes a GraphQL read a change.
        (["api", "-q", ".data", "graphql", "-f", "query={ viewer { login } }"], "gh api", 1),
        (["api", "--jq", ".data", "graphql", "-f", "query={ viewer { login } }"], "POST", 1),
        (["api", COMMENTS, "-i"], None, 3),
    ],
    ids=command_id,
)
def test_a_shorthand_cluster_is_read_as_gh_reads_it(arguments: list[str], change: str | None, attempts: int) -> None:
    assert change == github_client.change_of(arguments)
    run, calls = scripted(*[failed(BAD_GATEWAY)] * 3)
    client, _sleeper = client_for(run)
    with pytest.raises(GitHubError) as context:
        client.run(arguments)
    assert context.value.kind == ("unknown_outcome" if change else "api")
    assert [["gh", *arguments]] * attempts == calls


VIEWER = "query={ viewer { login } }"


# With --input, gh sends the file as the request body and puts every field in the URL's query string, so a `query`
# field does not make the request a GraphQL read: the body is the file's, which is not known, so it is a change.
@pytest.mark.parametrize(
    ("arguments", "change", "attempts"),
    [
        (["api", "graphql", "--input", "mutation.json", "-f", VIEWER], "POST", 1),
        (["api", "graphql", "--input=mutation.json", "-f", VIEWER], "POST", 1),
        (["api", "graphql", "--input", "-", "-f", VIEWER], "POST", 1),
        (["api", "graphql", "-f", VIEWER, "--input", "mutation.json"], "POST", 1),
        (["api", "graphql", "-F", VIEWER, "--input", "mutation.json"], "POST", 1),
        (["api", "graphql", "--raw-field", VIEWER, "--input=-"], "POST", 1),
        (["api", "graphql", f"--field={VIEWER}", "--input", "mutation.json"], "POST", 1),
        (["api", "graphql", f"-iF{VIEWER}", "--input", "mutation.json"], "POST", 1),
        (["api", "graphql", "--input", "mutation.json", f"-f{VIEWER}"], "POST", 1),
        (["api", "graphql", "-f", VIEWER], None, 3),
        (["api", "graphql", "-F", VIEWER], None, 3),
        (["api", "graphql", f"-iF{VIEWER}"], None, 3),
    ],
    ids=command_id,
)
def test_an_input_body_overrides_a_graphql_query_field(arguments: list[str], change: str | None, attempts: int) -> None:
    assert change == github_client.change_of(arguments)
    run, calls = scripted(*[failed(BAD_GATEWAY)] * 3)
    client, sleeper = client_for(run)
    with pytest.raises(GitHubError) as context:
        client.run(arguments)
    assert context.value.kind == ("unknown_outcome" if change else "api")
    assert [["gh", *arguments]] * attempts == calls
    assert len(sleeper.waits) == attempts - 1


@pytest.mark.parametrize(
    ("data", "text", "count"),
    [
        (b"caf\xe9", "caf\ufffd", 1),
        (b"\xe2\x82 cut short", "\ufffd\ufffd cut short", 2),  # a truncated sequence is two bytes
        ("caf\ufffd already".encode(), "caf\ufffd already", 0),  # a real U+FFFD is not counted
        (b"plain", "plain", 0),
    ],
)
def test_undecodable_bytes_are_replaced_and_counted(data: bytes, text: str, count: int) -> None:
    assert (text, count) == replace_undecodable(undecodable(data))
    client, _ = client_for(scripted(CommandResult(0, undecodable(data), undecodable(b"warn \xff")))[0])
    result = client.run(["api", "user"])
    assert (text, count, "warn \ufffd") == (result.stdout, result.replaced, result.stderr)


@pytest.mark.parametrize("stdout", [pytest.param("", id="empty"), "not-json", "{"])
def test_json_body_is_the_one_parse_a_callers_own_parse_reuses(stdout: str) -> None:
    with pytest.raises(GitHubError) as context:
        github_client.json_body(github_client.CommandResult(0, stdout, ""))
    assert (context.value.kind, context.value.retryable) == ("malformed", False)
    assert str(context.value).startswith("GitHub returned malformed JSON: ")


def test_a_github_error_names_the_clients_classes_and_those_callers_raise() -> None:
    assert get_args(github_client.GitHubErrorKind) == (
        "api",
        "prerequisite",
        "execution",
        "timeout",
        "rate_limit",
        "authentication",
        "search_cap",
        "forbidden",
        "not_found",
        "network",
        "malformed",
        "sso_partial",
        "unknown_outcome",
        "not_file",
        "input",
        "ineligible",
        "incomplete",
        "refused",
        "diff_limit",
    )
