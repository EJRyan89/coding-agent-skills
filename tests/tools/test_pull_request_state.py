"""Regression suite for tools/pull_request_state.py, with `gh api` replaced by a fake runner answering recorded shapes.

The run, job, and pull request documents are trimmed to the fields the tool reads, in the shape the API returns them,
and the names and lines it prints are written here as literals, not read back from the module.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "ejryan89-skill-core" / "scripts"))

from github_client import CommandResult, GitHubClient

from tools import pull_request_state

REPOSITORY = "owner/repo"
HEAD = "ab" * 20
OWN = 900
NUMBER = 42
RUNS = f"repos/{REPOSITORY}/actions/workflows/validate.yml/runs?event=pull_request&head_sha={HEAD}&per_page=100"
PULL = f"repos/{REPOSITORY}/pulls/{NUMBER}"
TITLE_EDIT = {"title": {"from": "an earlier title"}}
BASE_CHANGE = {"base": {"ref": {"from": "release"}, "sha": {"from": "cd" * 20}}}


def jobs_endpoint(run: int) -> str:
    return f"repos/{REPOSITORY}/actions/runs/{run}/jobs?filter=latest&per_page=100"


def job_endpoint(job: int) -> str:
    return f"repos/{REPOSITORY}/actions/jobs/{job}"


def run(
    number: int,
    created: str,
    status: str = "completed",
    conclusion: str | None = "success",
    title: str = "fix(deployer): a pull request's own title",
) -> dict[str, Any]:
    return {
        "id": number,
        "display_title": title,
        "created_at": created,
        "status": status,
        "conclusion": conclusion,
        "html_url": f"https://github.com/{REPOSITORY}/actions/runs/{number}",
        "event": "pull_request",
    }


def text_run(number: int, created: str) -> dict[str, Any]:
    return run(number, created, title="Validation of an edited title or body")


def job(number: int, name: str, status: str = "completed", conclusion: str | None = "success") -> dict[str, Any]:
    return {
        "id": number,
        "name": name,
        "status": status,
        "conclusion": conclusion,
        "html_url": f"https://github.com/{REPOSITORY}/actions/runs/1/job/{number}",
    }


def validation(status: str = "completed", conclusion: str | None = "success", number: int = 7) -> dict[str, Any]:
    return job(number, "Validation", status, conclusion)


LEGS = [job(1, "Windows shard 1/6, Python 3.12"), job(2, "Linux shard 1/4, Python 3.12")]


def payload(action: str = "edited", changes: object = TITLE_EDIT, head: object = HEAD) -> dict[str, Any]:
    return {"action": action, "changes": changes, "pull_request": {"number": NUMBER, "head": {"sha": head}}}


class Outcome:
    """What one run of the tool did: its exit code, output, errors, the endpoints it read, the seconds it slept, and
    the title and body files it wrote, or None for each it did not."""

    def __init__(
        self, code: int, out: str, err: str, read: list[str], slept: list[float], title: str | None, body: str | None
    ) -> None:
        self.code, self.out, self.err, self.read, self.slept, self.title, self.body = (
            code,
            out,
            err,
            read,
            slept,
            title,
            body,
        )


def state(
    runs: list[dict[str, Any]] | None = None,
    jobs: dict[int, list[dict[str, Any]]] | None = None,
    polled: list[dict[str, Any]] | None = None,
    event: object = None,
    pull: dict[str, Any] | None = None,
    failing: str | None = None,
    environment: dict[str, str] | None = None,
    arguments: Sequence[str] | None = None,
) -> Outcome:
    """The tool run on the event `event`, a title edit by default, with the pull request answering `pull`, the runs
    endpoint `runs`, each run's jobs `jobs`, and each read of one job the next of `polled`."""
    answers: dict[str, Any] = {
        PULL: pull if pull is not None else {"title": "ci(validation): a title", "body": "## What and why\n"},
        RUNS: {"total_count": len(runs or []), "workflow_runs": runs or []},
    }
    for number, listed in (jobs or {}).items():
        answers[jobs_endpoint(number)] = {"total_count": len(listed), "jobs": listed}
    queue = list(polled or [])
    read: list[str] = []
    slept: list[float] = []
    now = [0.0]

    def runner(command: Sequence[str]) -> CommandResult:
        assert list(command[:2]) == ["gh", "api"], command
        assert len(command) == 3, command
        endpoint = command[2]
        read.append(endpoint)
        if endpoint == failing:
            return CommandResult(1, "", "gh: Not Found (HTTP 404)")
        if endpoint.startswith(f"repos/{REPOSITORY}/actions/jobs/"):
            return CommandResult(0, json.dumps(queue.pop(0)), "")
        return CommandResult(0, json.dumps(answers[endpoint]), "")

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        now[0] += seconds

    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary) / "pull-request"
        event_path = Path(temporary) / "event.json"
        event_path.write_text(json.dumps(payload() if event is None else event), encoding="utf-8")
        variables = {"GITHUB_REPOSITORY": REPOSITORY, "GITHUB_RUN_ID": str(OWN), "GITHUB_EVENT_PATH": str(event_path)}
        stdout, stderr = io.StringIO(), io.StringIO()
        client = GitHubClient(runner=runner, sleeper=lambda _: None)
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = pull_request_state.main(
                [str(folder)] if arguments is None else list(arguments),
                client=client,
                environment=variables if environment is None else environment,
                clock=lambda: now[0],
                sleep=sleep,
            )
        title, body = folder / "title.txt", folder / "body.md"
        written = [path.read_bytes().decode("utf-8") if path.exists() else None for path in (title, body)]
        out = stdout.getvalue().replace(str(folder), "<folder>")
    return Outcome(code, out, stderr.getvalue(), read, slept, written[0], written[1])


def test_a_code_run_writes_the_pull_requests_current_title_and_body_and_reads_no_run() -> None:
    for event in (payload("synchronize", None), payload("opened", None), payload("edited", BASE_CHANGE)):
        found = state(event=event, pull={"title": "fix: the title now", "body": "The body\r\nnow, with no newline"})
        assert (found.code, found.out) == (0, "WROTE <folder>\n"), event
        assert found.read == [PULL]
        assert (found.title, found.body) == ("fix: the title now", "The body\r\nnow, with no newline")


def test_a_head_named_by_a_sha256_object_name_is_a_commit() -> None:
    # A repository in SHA-256 object format names its commits with 64 hexadecimal digits.
    found = state(event=payload("synchronize", None, head="a" * 64), pull={"title": "fix: x", "body": "b"})
    assert (found.code, found.out) == (0, "WROTE <folder>\n")


def test_a_pull_request_with_no_body_has_an_empty_body_file() -> None:
    found = state(event=payload("reopened", None), pull={"title": "fix: x", "body": None})
    assert (found.code, found.title, found.body) == (0, "fix: x", "")


def test_a_finished_code_run_whose_validation_passed_is_adopted_as_a_pass() -> None:
    found = state([run(5, "2026-12-22T10:00:00Z")], {5: [*LEGS, validation()]})
    assert (found.code, found.out) == (
        0,
        f"WROTE <folder>\nADOPTED success https://github.com/{REPOSITORY}/actions/runs/5\n",
    )
    assert found.read == [PULL, RUNS, jobs_endpoint(5)]
    assert found.slept == []
    assert found.title == "ci(validation): a title"


def test_a_finished_code_run_whose_validation_did_not_pass_is_adopted_as_a_failure() -> None:
    for conclusion in ("failure", "cancelled", "timed_out"):
        found = state(
            [run(5, "2026-12-22T10:00:00Z", conclusion=conclusion)], {5: [*LEGS, validation(conclusion=conclusion)]}
        )
        assert (found.code, found.out) == (
            1,
            f"WROTE <folder>\nADOPTED {conclusion} https://github.com/{REPOSITORY}/actions/runs/5\n",
        )


def test_a_finished_code_run_that_never_reached_its_validation_job_is_adopted_by_its_own_conclusion() -> None:
    found = state([run(5, "2026-12-22T10:00:00Z", conclusion="cancelled")], {5: LEGS})
    assert (found.code, found.out) == (
        1,
        f"WROTE <folder>\nADOPTED cancelled https://github.com/{REPOSITORY}/actions/runs/5\n",
    )


def test_a_running_code_run_whose_validation_has_not_started_fails_at_once_without_waiting() -> None:
    for jobs in ([*LEGS], [*LEGS, validation("queued", None)], [*LEGS, validation("waiting", None)]):
        found = state([run(5, "2026-12-22T10:00:00Z", "in_progress", None)], {5: jobs})
        assert found.code == 1
        assert found.out == (
            f"WROTE <folder>\nRUNNING https://github.com/{REPOSITORY}/actions/runs/5: the head's full run has not"
            " started its Validation job, which reports the head's result when it finishes\n"
        )
        assert found.read == [PULL, RUNS, jobs_endpoint(5)]
        assert found.slept == []


def test_a_running_code_runs_started_validation_is_waited_for_and_then_adopted() -> None:
    polled = [validation("in_progress", None), validation("completed", "failure")]
    found = state(
        [run(5, "2026-12-22T10:00:00Z", "in_progress", None)], {5: [*LEGS, validation("in_progress", None)]}, polled
    )
    assert (found.code, found.out) == (
        1,
        f"WROTE <folder>\nADOPTED failure https://github.com/{REPOSITORY}/actions/runs/5\n",
    )
    assert found.read == [PULL, RUNS, jobs_endpoint(5), job_endpoint(7), job_endpoint(7)]
    assert found.slept == [15, 15]


def test_a_started_validation_that_does_not_finish_within_the_wait_fails() -> None:
    polled = [validation("in_progress", None)] * 40
    found = state(
        [run(5, "2026-12-22T10:00:00Z", "in_progress", None)], {5: [*LEGS, validation("in_progress", None)]}, polled
    )
    assert found.code == 1
    assert found.out == (
        f"WROTE <folder>\nUNFINISHED https://github.com/{REPOSITORY}/actions/runs/5: the head's full run's Validation"
        " job did not finish within 600 seconds\n"
    )
    assert sum(found.slept) == 600


def test_with_no_code_run_on_record_it_fails_and_says_how_to_make_one() -> None:
    expected = (
        f"WROTE <folder>\nNO_CODE_RUN no full run of {HEAD} is on record: push, or close and reopen the pull request,"
        " to run one\n"
    )
    # None listed, only text runs, or only this run itself: none of them carries the head's suites.
    for runs in ([], [text_run(6, "2026-12-22T11:00:00Z")], [run(OWN, "2026-12-22T12:00:00Z")]):
        found = state(runs)
        assert (found.code, found.out) == (1, expected)
        assert found.read == [PULL, RUNS]


def test_the_newest_code_run_is_adopted_and_text_runs_and_this_run_are_passed_over() -> None:
    runs = [
        run(OWN, "2026-12-22T13:00:00Z", "in_progress", None, title="Validation of an edited title or body"),
        text_run(8, "2026-12-22T12:00:00Z"),
        run(6, "2026-12-22T11:00:00Z", conclusion="failure"),
        run(5, "2026-12-22T10:00:00Z"),
        # Created in the same second as run 6, and later, as its higher number says.
        run(7, "2026-12-22T11:00:00Z"),
    ]
    found = state(runs, {7: [*LEGS, validation()]})
    assert (found.code, found.out) == (
        0,
        f"WROTE <folder>\nADOPTED success https://github.com/{REPOSITORY}/actions/runs/7\n",
    )
    assert found.read == [PULL, RUNS, jobs_endpoint(7)]


def test_a_code_run_titled_like_a_text_run_by_its_pull_request_counts_as_one_and_is_never_adopted() -> None:
    # A pull request titled exactly as a text run is named makes its own code runs read as text runs: the tool then
    # finds no code run and fails, never passes.
    found = state([text_run(5, "2026-12-22T10:00:00Z")], {5: [*LEGS, validation()]})
    assert found.code == 1
    assert found.out.startswith("WROTE <folder>\nNO_CODE_RUN ")


def test_an_api_failure_or_a_malformed_answer_is_an_error_never_a_pass() -> None:
    found = state([run(5, "2026-12-22T10:00:00Z")], {5: [*LEGS, validation()]}, failing=RUNS)
    assert (found.code, found.out) == (2, "WROTE <folder>\n")
    assert found.err.startswith(f"ERROR: gh api {RUNS} failed: ")
    found = state(failing=PULL)
    assert (found.code, found.out, found.title) == (2, "", None)
    assert found.err.startswith(f"ERROR: gh api {PULL} failed: ")
    for broken, path in (
        ([{**run(5, "2026-12-22T10:00:00Z"), "id": "5"}], "workflow_runs[0].id"),
        ([{**run(5, "2026-12-22T10:00:00Z"), "status": 3}], "workflow_runs[0].status"),
    ):
        found = state(broken)
        assert (found.code, found.out) == (2, "WROTE <folder>\n")
        assert found.err.startswith(f"ERROR: gh api {RUNS} answered "), found.err
        assert path in found.err, found.err
    found = state(pull={"title": 7, "body": ""})
    assert (found.code, found.title) == (2, None)
    assert found.err.startswith(f"ERROR: gh api {PULL} answered "), found.err


@pytest.mark.parametrize(
    ("environment", "message"),
    [
        ({}, "ERROR: GITHUB_REPOSITORY is '', not owner/name\n"),
        (
            {"GITHUB_REPOSITORY": "owner", "GITHUB_RUN_ID": "1", "GITHUB_EVENT_PATH": "x"},
            "GITHUB_REPOSITORY is 'owner'",
        ),
        ({"GITHUB_REPOSITORY": REPOSITORY, "GITHUB_RUN_ID": "0", "GITHUB_EVENT_PATH": "x"}, "GITHUB_RUN_ID is '0'"),
        # Past Python's digit limit int() raises naming no input; the id is refused as one, by name.
        (
            {"GITHUB_REPOSITORY": REPOSITORY, "GITHUB_RUN_ID": "1" * 5000, "GITHUB_EVENT_PATH": "x"},
            "GITHUB_RUN_ID is '111",
        ),
        ({"GITHUB_REPOSITORY": REPOSITORY, "GITHUB_RUN_ID": "\u0663", "GITHUB_EVENT_PATH": "x"}, "GITHUB_RUN_ID is"),
        ({"GITHUB_REPOSITORY": REPOSITORY, "GITHUB_RUN_ID": "1"}, "GITHUB_EVENT_PATH is not set"),
        (
            {"GITHUB_REPOSITORY": REPOSITORY, "GITHUB_RUN_ID": "1", "GITHUB_EVENT_PATH": "/no/such/event.json"},
            "the event at /no/such/event.json cannot be read",
        ),
    ],
)
def test_an_environment_that_is_not_a_pull_request_runs_is_an_error(environment: dict[str, str], message: str) -> None:
    found = state(environment=environment)
    assert (found.code, found.out, found.read) == (2, "", [])
    assert message in found.err, found.err


def test_an_event_that_is_not_a_pull_requests_is_an_error() -> None:
    for event, message in (
        ({"action": "edited"}, "the event.pull_request"),
        (payload(head="main"), "the event's head is 'main', not a commit"),
        ({**payload(), "pull_request": {"number": 0, "head": {"sha": HEAD}}}, "the event.pull_request.number"),
        ([], "the event"),
    ):
        found = state(event=event)
        assert (found.code, found.out, found.read) == (2, "", []), event
        assert message in found.err, found.err


def test_a_command_line_without_its_one_folder_is_a_usage_error() -> None:
    for arguments in ((), ("a", "b"), ("",)):
        found = state(arguments=arguments)
        assert (found.code, found.out, found.read) == (2, "", []), arguments
        assert "Usage:\n  python tools/pull_request_state.py FOLDER\n" in found.err, found.err


def test_an_edit_with_no_change_of_base_alone_is_a_text_run() -> None:
    assert pull_request_state.is_text_event(payload("edited", TITLE_EDIT))
    assert pull_request_state.is_text_event(payload("edited", {"body": {"from": ""}}))
    assert pull_request_state.is_text_event(payload("edited", None))
    assert not pull_request_state.is_text_event(payload("edited", BASE_CHANGE))
    for action in ("opened", "synchronize", "reopened"):
        assert not pull_request_state.is_text_event(payload(action, None))


def test_the_text_runs_name_is_the_one_the_workflow_gives_it() -> None:
    assert pull_request_state.TEXT_RUN_NAME == "Validation of an edited title or body"
    assert pull_request_state.is_text_run("Validation of an edited title or body")
    for title in ("Validation of an edited title or body ", "fix: x", ""):
        assert not pull_request_state.is_text_run(title)
