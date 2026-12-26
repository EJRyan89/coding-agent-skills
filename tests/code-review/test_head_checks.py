"""What a review says of a head's checks, from GitHub's own answers for real commits: the captured answers go through
the GitHub client, the CI results' account, the prompt's sentence, and the report's row, as `prepare` and `finalize`
take them, so a workflow or a commit status that gives no check run is never read as a pass."""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from github_client import CommandResult
from skill_roots import sibling_scripts

sys.path.insert(0, str(sibling_scripts("ejryan89-code-review-core")))

import review_pipeline
import review_records
import review_runtime
import review_specialists
from review_github import GitHubClient

REPOSITORY = Path(__file__).resolve().parents[2]
# Captured with its provenance in tests/fixtures/captured-output/provenance.json.
CAPTURED: dict[str, dict[str, Any]] = json.loads(
    (REPOSITORY / "tests" / "fixtures" / "captured-output" / "gh" / "head-checks.json").read_text(encoding="utf-8")
)


def said(answers: dict[str, Any]) -> tuple[str, str, list[str]]:
    """The state a head with these answers is given, the prompt's sentence of it, and the report's row. GitHub refuses
    the listing whose answer is None."""

    def gh(arguments: Sequence[str]) -> CommandResult:
        if "/annotations?" in arguments[-1]:
            return CommandResult(0, "[]", "")
        answer = answers["graphql" if "graphql" in arguments else "check_runs"]
        return CommandResult(1, "", "HTTP 403") if answer is None else CommandResult(0, json.dumps(answer), "")

    read = review_pipeline._read_ci(GitHubClient(gh), "example/one", "a" * 40)
    _, account = review_runtime.given_ci_results(read)
    _, sentence = review_specialists.ci_input({"ci": {**account, "file": "ci-results.json"}})
    pull: Any = {"ci": account}
    return account["state"], " ".join(sentence.split()), review_records._ci_row(pull)


@pytest.mark.parametrize(
    ("case", "state", "sentence", "row"),
    [
        pytest.param(
            "failed-and-unstarted",
            "failing",
            "2 of the 12 checks read failed: K1 and K2. K2 is a workflow that failed before any job ran.",
            "failing&#58; 12 of 12 checks read&#59; K1 Mutation gate &#40;failure&#41;&#59; "
            "K2 Validation &#40;startup&#95;failure&#41;",
            id="a workflow failed to start beside a failing run",
        ),
        pytest.param(
            "broken-workflow-file",
            "failing",
            "1 of the 3 checks read failed: K1. K1 is a workflow that failed before any job ran.",
            "failing&#58; 3 of 3 checks read&#59; K1 workflow 1 &#40;startup&#95;failure&#41;",
            id="a workflow file GitHub cannot run",
        ),
        pytest.param(
            "blank-workflow-name",
            "failing",
            "1 of the 2 checks read failed: K1. K1 is a workflow that failed before any job ran.",
            "failing&#58; 2 of 2 checks read&#59; K1 &#40;blank name&#41; &#40;startup&#95;failure&#41;",
            id="a broken workflow GitHub gives no name",
        ),
        pytest.param(
            "two-blank-workflow-names",
            "failing",
            "2 of the 17 checks read failed: K1 and K2. K1 and K2 are workflows that failed before any job ran.",
            "failing&#58; 17 of 17 checks read&#59; K1 &#40;blank name&#41; &#40;startup&#95;failure&#41;&#59; "
            "K2 &#40;blank name&#41; &#40;startup&#95;failure&#41;",
            id="two broken workflows GitHub gives one ID",
        ),
        pytest.param(
            "unstarted-and-queued",
            "failing",
            "1 of the 6 checks read failed: K1. K1 is a workflow that failed before any job ran.",
            "failing&#58; 6 of 6 checks read&#59; K1 workflow 4 &#40;startup&#95;failure&#41;&#59; 3 not finished",
            id="a workflow failed to start while others wait",
        ),
        pytest.param(
            "awaiting-approval",
            "pending",
            "None of the 14 checks failed, but 4 had not finished and 0 were cancelled when the review started.",
            "not finished&#58; 14 of 14 checks read&#59; 4 not finished",
            id="workflows that wait for approval",
        ),
        pytest.param(
            "statuses-alone",
            "pending",
            "None of the 13 checks failed, but 1 had not finished and 0 were cancelled when the review started.",
            "not finished&#58; 13 of 13 checks read&#59; 1 not finished",
            id="commit statuses and no check run",
        ),
        pytest.param(
            "running-with-every-run-finished",
            "pending",
            "None of the 37 checks failed, but 1 had not finished and 0 were cancelled when the review started.",
            "not finished&#58; 37 of 37 checks read&#59; 1 not finished",
            id="a workflow still running whose check runs all finished",
        ),
    ],
)
def test_a_head_s_unseen_ci_is_stated(case: str, state: str, sentence: str, row: str) -> None:
    assert said(CAPTURED[case]) == (state, sentence, [f"| **CI** | {row} |"])


def suite(
    event: str, number: int, conclusion: str, *, runs: int = 0, passed: int = 0, branch: str = "refs/heads/work"
) -> dict[str, Any]:
    """The check suite of a run of the workflow Build whose `runs` check runs did not fail, `passed` of them passing."""
    folder, _, name = branch.rpartition("/")
    return {
        "status": "COMPLETED",
        "conclusion": conclusion,
        "branch": {"prefix": f"{folder}/", "name": name},
        "checkRuns": {"totalCount": runs},
        "failed": {"totalCount": 0},
        "passed": {"totalCount": passed},
        "workflowRun": {
            "runNumber": number,
            "event": event,
            "url": None,
            "workflow": {"databaseId": 1, "name": "Build"},
        },
    }


def head(contexts: Sequence[dict[str, Any]], suites: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """GitHub's answers for a head with these commit statuses and check suites and no check run."""
    listed = {"totalCount": len(suites), "nodes": list(suites)}
    commit = {"status": {"contexts": list(contexts)}, "checkSuites": listed}
    graphql = {"data": {"repository": {"object": commit}}}
    return {"graphql": graphql, "check_runs": {"total_count": 0, "check_runs": []}}


def test_a_passing_push_run_never_hides_a_pull_request_run_that_never_started() -> None:
    started = suite("pull_request", 7, "STARTUP_FAILURE")
    state, sentence, _ = said(head([], [started, suite("push", 8, "SUCCESS", runs=2, passed=2)]))
    assert (state, sentence) == (
        "failing",
        "1 of the 1 checks read failed: K1. K1 is a workflow that failed before any job ran.",
    )


def test_a_passing_tag_push_never_hides_a_branch_push_that_never_started() -> None:
    started = suite("push", 7, "STARTUP_FAILURE", branch="refs/heads/release")
    for tag in ("refs/tags/v1", "refs/tags/release"):
        state, sentence, _ = said(head([], [started, suite("push", 8, "SUCCESS", runs=2, passed=2, branch=tag)]))
        assert (state, sentence) == (
            "failing",
            "1 of the 1 checks read failed: K1. K1 is a workflow that failed before any job ran.",
        )


def test_a_workflow_that_failed_though_every_check_run_of_it_passed_is_failing_and_is_not_said_to_be_unstarted() -> (
    None
):
    state, sentence, [row] = said(head([], [suite("pull_request", 7, "FAILURE", runs=2, passed=2)]))
    assert (state, sentence) == ("failing", "1 of the 1 checks read failed: K1.")
    assert "K1 Build &#40;failure&#41;" in row


def test_a_listing_github_refuses_beside_a_failing_check_is_counted_as_one_check_not_read() -> None:
    failed = {"id": 1, "name": "Tests", "status": "completed", "conclusion": "failure", "html_url": None, "output": {}}
    unstarted = head([], [suite("pull_request", 7, "STARTUP_FAILURE")])
    for refused, answers, sentence in (
        (
            "graphql",
            {"check_runs": {"total_count": 1, "check_runs": [failed]}},
            "1 of the 1 checks read failed: K1. The rest of the head's 2 checks were not read.",
        ),
        (
            "check_runs",
            unstarted,
            "1 of the 1 checks read failed: K1. K1 is a workflow that failed before any job ran. "
            "The rest of the head's 2 checks were not read.",
        ),
    ):
        state, stated, [row] = said({**answers, refused: None})
        assert (state, stated) == ("failing", sentence)
        assert "failing&#58; 1 of 2 checks read&#59;" in row


def test_statuses_past_the_first_100_are_unread_never_passing_though_one_of_them_failed() -> None:
    passed = [{"context": f"ci/{number}", "state": "SUCCESS", "targetUrl": None} for number in range(100)]
    assert said(head(passed, []))[0] == "passing"
    failed = {"context": "ci/last", "state": "FAILURE", "targetUrl": None}
    state, sentence, _ = said(head([*passed, failed], []))
    assert (state, sentence) == ("unread", "The checks were not all read, as the file's reason says.")
