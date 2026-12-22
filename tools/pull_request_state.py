"""Write a pull request's current title and body for its checks, and in a run an edit of either started, adopt the
head's full result.

Usage:
  python tools/pull_request_state.py FOLDER

It runs in the Validation workflow on a pull request, and reads that run from the environment GitHub sets:
GITHUB_REPOSITORY, GITHUB_RUN_ID, and the event payload at GITHUB_EVENT_PATH, which names the pull request and its
head. It writes the pull request's title to FOLDER/title.txt and its body to FOLDER/body.md as `gh api` reads them
when it runs, not as the payload held them when the run started, so a code run that waited for runners while the
pull request was edited judges the text it ends with.

An edit of only the title or the body, `edited` with no change of base, starts a text run: the workflow skips every
leg, so this tool then takes the suites' result from the head's full run, a code run, the newest of the workflow's
`pull_request` runs for the head that is not a text run nor this run. A text run's name is TEXT_RUN_NAME, so a pull
request titled exactly that makes its code runs read as text runs, and the tool then finds none and fails, never
passes. It reads that run's Validation job through `gh api`:

- the run finished: it adopts the job's conclusion, or the run's own when the run ended before the job started;
- the run is still going and its Validation job has started: it reads the job every POLL_SECONDS until it finishes,
  at most WAIT_SECONDS, and adopts its conclusion;
- the run is still going and its Validation job has not started: it fails at once, since that job creates its own
  check when it starts, which is then the newest check of the name on the head and stands;
- no code run is on record for the head, none was made or each was deleted or has aged out: it fails and says that a
  push, or closing and reopening the pull request, makes one.

The workflow runs this tool from a checkout of the pull request's base, so a pull request's own copy of it never
decides its runs; a change to this file takes effect once merged.

Exit status:
  0  WROTE <folder>, then in a text run ADOPTED success <run>: the head's full run passed
  1  in a text run, ADOPTED <conclusion> <run>, RUNNING <run>: <why>, UNFINISHED <run>: <why>, or NO_CODE_RUN <why>
     after the WROTE line: the head has no passing full result yet; or a last line FAILED <reason>
  2  a usage error, or an ERROR: line when the environment or the payload is not a pull request run's, or `gh` cannot
     read the pull request or the runs or answers in a shape this does not read
"""

from __future__ import annotations

import os
import re
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))

import json_reader
import whole_number
from console import run_main
from git_client import OBJECT_NAME
from github_client import GitHubClient, GitHubError
from github_remote import OWNER_AND_NAME
from typed_fields import FieldError, FieldReader

from tools.branch_protection import REQUIRED_CHECK
from tools.record_job_seconds import WORKFLOW_FILE

# The Validation workflow's `run-name` for a text run; a code run keeps GitHub's own name, the pull request's title.
TEXT_RUN_NAME = "Validation of an edited title or body"
# How long a text run waits for a code run's Validation job that has started, and how often it reads it: that job
# waits on the pull request checks, which take a minute or two.
WAIT_SECONDS = 600
POLL_SECONDS = 15
TITLE_FILE = "title.txt"
BODY_FILE = "body.md"
REPOSITORY = re.compile(OWNER_AND_NAME)
READ = FieldReader()


@dataclass(frozen=True)
class Event:
    """What this run's event says of the pull request: its repository, this run, the pull request's number and head,
    and whether an edit of only its title or body started the run."""

    repository: str
    run: int
    number: int
    head: str
    text: bool


@dataclass(frozen=True)
class Run:
    """One run of the workflow, as the Actions API lists it."""

    id: int
    title: str
    created: str
    status: str
    conclusion: str | None
    url: str


@dataclass(frozen=True)
class Job:
    """One job of a run, as the Actions API lists it."""

    id: int
    name: str
    status: str
    conclusion: str | None


def is_text_run(title: str) -> bool:
    """Whether a run's name is the one the workflow gives a text run."""
    return title == TEXT_RUN_NAME


def is_text_event(payload: Mapping[str, Any]) -> bool:
    """Whether the event is an edit with no change of base, as the workflow's text-run condition reads it:
    `github.event.action == 'edited' && !github.event.changes.base.sha.from`."""
    changes = payload.get("changes")
    base = changes.get("base") if isinstance(changes, dict) else None
    sha = base.get("sha") if isinstance(base, dict) else None
    old = sha.get("from") if isinstance(sha, dict) else None
    return payload.get("action") == "edited" and not old


def event(environment: Mapping[str, str]) -> Event:
    """The run's event from the environment GitHub sets; a ValueError says what is missing or malformed."""
    repository = environment.get("GITHUB_REPOSITORY", "")
    run = environment.get("GITHUB_RUN_ID", "")
    path = environment.get("GITHUB_EVENT_PATH", "")
    if not REPOSITORY.fullmatch(repository):
        raise ValueError(f"GITHUB_REPOSITORY is {repository!r}, not owner/name")
    refused = ValueError(f"GITHUB_RUN_ID is {run!r}, not a run's id")
    if whole_number.read(run, refused) < 1:
        raise refused
    if not path:
        raise ValueError("GITHUB_EVENT_PATH is not set, so there is no event to read")
    try:
        payload = READ.json_object(json_reader.loads(Path(path).read_bytes()), "the event")
        pull_request = READ.json_object(payload.get("pull_request"), "the event.pull_request")
        number = READ.integer(pull_request.get("number"), "the event.pull_request.number", minimum=1)
        head = READ.json_object(pull_request.get("head"), "the event.pull_request.head")
        sha = READ.string(head.get("sha"), "the event.pull_request.head.sha")
    except OSError as error:
        raise ValueError(f"the event at {path} cannot be read: {error.strerror or error}") from error
    except (ValueError, FieldError) as error:
        raise ValueError(f"the event at {path} is not a pull request's: {error}") from error
    if not OBJECT_NAME.fullmatch(sha):
        raise ValueError(f"the event's head is {sha!r}, not a commit")
    return Event(repository, whole_number.read(run, refused), number, sha, is_text_event(payload))


def _read[T](client: GitHubClient, endpoint: str, read: Callable[[dict[str, Any]], T]) -> T:
    """What `read` makes of the object `gh api endpoint` answers; a failure, or an answer `read` refuses, is a
    ValueError naming the endpoint."""
    try:
        output = client.run(["api", endpoint]).stdout
    except GitHubError as error:
        raise ValueError(f"gh api {endpoint} failed: {error}") from error
    try:
        return read(READ.json_object(json_reader.loads(output), "the answer"))
    except (ValueError, FieldError) as error:
        raise ValueError(f"gh api {endpoint} answered {error}") from error


def _conclusion(value: object, path: str) -> str | None:
    return READ.optional(READ.string, value, path, single_line=True)


def _run(value: object, path: str) -> Run:
    run = READ.json_object(value, path)
    return Run(
        READ.integer(run.get("id"), f"{path}.id", minimum=1),
        READ.string(run.get("display_title"), f"{path}.display_title", empty=True),
        READ.string(run.get("created_at"), f"{path}.created_at", single_line=True),
        READ.string(run.get("status"), f"{path}.status", single_line=True),
        _conclusion(run.get("conclusion"), f"{path}.conclusion"),
        READ.string(run.get("html_url"), f"{path}.html_url", single_line=True),
    )


def _job(value: object, path: str) -> Job:
    job = READ.json_object(value, path)
    return Job(
        READ.integer(job.get("id"), f"{path}.id", minimum=1),
        READ.string(job.get("name"), f"{path}.name"),
        READ.string(job.get("status"), f"{path}.status", single_line=True),
        _conclusion(job.get("conclusion"), f"{path}.conclusion"),
    )


def _text(answer: dict[str, Any]) -> tuple[str, str]:
    title = READ.string(answer.get("title"), "title", empty=True)
    body = READ.optional(READ.string, answer.get("body"), "body", empty=True)
    return title, body or ""


def write_text(client: GitHubClient, found: Event, folder: Path) -> None:
    """Write the pull request's title and body as GitHub holds them now into `folder`, which this creates."""
    title, body = _read(client, f"repos/{found.repository}/pulls/{found.number}", _text)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / TITLE_FILE).write_text(title, encoding="utf-8", newline="")
    (folder / BODY_FILE).write_text(body, encoding="utf-8", newline="")


def code_runs(client: GitHubClient, found: Event) -> list[Run]:
    """The workflow's `pull_request` runs for the head that are not text runs, nor this run, newest first: by when
    each was created, and by its id within one second."""
    endpoint = (
        f"repos/{found.repository}/actions/workflows/{WORKFLOW_FILE}/runs?event=pull_request&head_sha={found.head}"
        "&per_page=100"
    )
    runs = _read(client, endpoint, lambda answer: READ.array(answer.get("workflow_runs"), "workflow_runs", _run))
    chosen = [run for run in runs if run.id != found.run and not is_text_run(run.title)]
    return sorted(chosen, key=lambda run: (run.created, run.id), reverse=True)


def validation_job(client: GitHubClient, repository: str, run: Run) -> Job | None:
    """The run's Validation job, or None when it has none yet."""
    endpoint = f"repos/{repository}/actions/runs/{run.id}/jobs?filter=latest&per_page=100"
    jobs = _read(client, endpoint, lambda answer: READ.array(answer.get("jobs"), "jobs", _job))
    return next((job for job in jobs if job.name == REQUIRED_CHECK), None)


def finished_job(
    client: GitHubClient, repository: str, job: Job, clock: Callable[[], float], sleep: Callable[[float], None]
) -> Job | None:
    """The job once it has finished, read every POLL_SECONDS for at most WAIT_SECONDS, or None if it has not."""
    deadline = clock() + WAIT_SECONDS
    endpoint = f"repos/{repository}/actions/jobs/{job.id}"
    while job.status != "completed":
        if clock() >= deadline:
            return None
        sleep(POLL_SECONDS)
        job = _read(client, endpoint, lambda answer: _job(answer, "the job"))
    return job


def adopted(conclusion: str | None, run: Run) -> tuple[int, str]:
    return (0 if conclusion == "success" else 1), f"ADOPTED {conclusion or 'nothing'} {run.url}"


def verdict(
    client: GitHubClient, found: Event, clock: Callable[[], float], sleep: Callable[[float], None]
) -> tuple[int, str]:
    """The exit code and the line for the head's full result, as the module's docstring describes."""
    runs = code_runs(client, found)
    if not runs:
        return 1, (
            f"NO_CODE_RUN no full run of {found.head} is on record: push, or close and reopen the pull request, to run"
            " one"
        )
    run = runs[0]
    job = validation_job(client, found.repository, run)
    if run.status == "completed":
        return adopted(job.conclusion if job and job.status == "completed" else run.conclusion, run)
    if job is None or job.status not in ("in_progress", "completed"):
        return 1, (
            f"RUNNING {run.url}: the head's full run has not started its Validation job, which reports the head's "
            "result when it finishes"
        )
    finished = finished_job(client, found.repository, job, clock, sleep)
    if finished is None:
        return 1, (
            f"UNFINISHED {run.url}: the head's full run's Validation job did not finish within {WAIT_SECONDS} seconds"
        )
    return adopted(finished.conclusion, run)


def main(
    arguments: list[str] | None = None,
    client: GitHubClient | None = None,
    environment: Mapping[str, str] | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    arguments = sys.argv[1:] if arguments is None else arguments
    if len(arguments) != 1 or not arguments[0]:
        print(__doc__, file=sys.stderr)
        return 2
    folder = Path(arguments[0])
    client = client or GitHubClient()
    try:
        found = event(os.environ if environment is None else environment)
        write_text(client, found, folder)
        print(f"WROTE {folder}", flush=True)
        if not found.text:
            return 0
        code, line = verdict(client, found, clock, sleep)
    except ValueError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    print(line)
    return code


if __name__ == "__main__":
    run_main(lambda: main(sys.argv[1:]), errors="backslashreplace")
