"""Ask GitHub whether a pull request's base changed after its newest Validation run started.

Usage: python -B tests/pull_request_base.py

A base change does not rerun Validation, and the title-and-body check's own event reads only that event, so a title or
body edit after a retarget would pass it while the only Validation on the head ran against the old base. This program
reads the pull request's state instead: from the event payload GITHUB_EVENT_PATH names, its number, its head commit,
and its repository; from the pull request's timeline, through gh, its newest event in BASE_CHANGES; and, only when
there is one, the newest Validation run, VALIDATE_WORKFLOW, that a pull request event started on the head commit. It
passes when the base never changed, or when that run was created after the newest change, since a push or a reopening,
which start Validation against the base of their time, are what run it against the new base. A push or a reopening
starts this check and Validation at once, so for those events it asks again, ATTEMPTS times in all, WAIT_SECONDS
apart, until the run is there; an edit starts no Validation, so it is answered at once.

It prints one line: `Pull request base: never changed, so no Validation run was asked about.`, `Pull request base:
changed at <time>, and Validation started on <commit> at <time>, after it.`, or a FAILED line naming the change and
the newest run, or what could not be read: a payload, a gh that cannot answer, or an answer of another shape fails,
never passes. It imports ejryan89-skill-core alone, none of the policy checks or suites tests/run_validation.py runs,
so the token pull-request-text.yml gives the one step that runs it reaches this program and the modules it imports;
tests/test_pull_request_base.py pins the set it loads. On a pull request they are the pull request's own, from its
merge commit, so the job's read-only permissions, not this file, bound what the token may do.

Exit status:
  0  the base never changed, or Validation started on the head after the newest change
  1  a FAILED line: Validation on the head started only before the newest base change, or never, or an answer, the
     payload, or gh could not be read
  2  a usage error: it takes no argument
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "skills" / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import os
import time
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any, NamedTuple, TextIO

import calendar_date
import json_reader
from github_client import GitHubClient, GitHubError
from typed_fields import FieldError, FieldReader

# The workflow whose runs are Validation, the required check beside this one.
VALIDATE_WORKFLOW = "validate.yml"
# The timeline events GitHub records when a pull request's base branch changes: the first when someone edits it, the
# second when GitHub moves the pull request to the next base, as it does once its own base is merged and deleted.
BASE_CHANGES = ("base_ref_changed", "automatic_base_change_succeeded")
# The events that start Validation as they start this check, for which the run may not yet exist when it asks.
STARTS_VALIDATION = frozenset({"opened", "synchronize", "reopened"})
# How many times it asks for the run after such an event, and how long it waits between asks.
ATTEMPTS = 6
WAIT_SECONDS = 20.0
RERUN = "push, or close and reopen the pull request, so Validation runs against the new base."


class CheckError(Exception):
    """An answer the check cannot read, which fails it."""


class AnswerFieldError(FieldError, CheckError):
    """A field of the payload or of GitHub's answer that is not of the kind GitHub writes."""


READ = FieldReader(AnswerFieldError, name_unknown=False)


class PullRequest(NamedTuple):
    repository: str
    number: int
    head: str
    action: str


def pull_request(environment: Mapping[str, str]) -> PullRequest:
    """The repository, number, head commit, and action of the event payload GITHUB_EVENT_PATH names."""
    named = environment.get("GITHUB_EVENT_PATH")
    if not named:
        raise CheckError("GITHUB_EVENT_PATH names no event payload, so the pull request's base cannot be checked")
    path = Path(named)
    try:
        event = READ.json_object(json_reader.read_file(path), path.name)
    except (OSError, ValueError) as error:
        if isinstance(error, AnswerFieldError):
            raise
        raise CheckError(f"the event payload {path.name} cannot be read: {error}") from error
    request = READ.json_object(event.get("pull_request"), f"{path.name}.pull_request")
    head = READ.json_object(request.get("head"), f"{path.name}.pull_request.head")
    repository = READ.json_object(event.get("repository"), f"{path.name}.repository")
    return PullRequest(
        READ.string(repository.get("full_name"), f"{path.name}.repository.full_name"),
        READ.integer(request.get("number"), f"{path.name}.pull_request.number", minimum=1),
        READ.string(head.get("sha"), f"{path.name}.pull_request.head.sha"),
        READ.string(event.get("action"), f"{path.name}.action"),
    )


def moment(value: object, path: str) -> datetime:
    """A time GitHub writes, an ISO 8601 text with its offset."""
    text = READ.string(value, path)
    parsed = calendar_date.utc_moment(text, offset_required=True)
    if parsed is None:
        raise READ.fail(path, calendar_date.MOMENT_WITH_OFFSET, f"string {text!r}")
    return parsed


def ask(client: GitHubClient, arguments: list[str]) -> Any:
    try:
        return client.json(arguments)
    except GitHubError as error:
        raise CheckError(f"gh cannot answer {arguments[-1]}: {error}") from error


def newest_base_change(client: GitHubClient, request: PullRequest) -> tuple[str, datetime] | None:
    """The time of the pull request's newest base change, as written and as a time, or None when it never changed."""
    endpoint = f"repos/{request.repository}/issues/{request.number}/timeline?per_page=100"
    pages = READ.array(ask(client, ["api", "--paginate", "--slurp", endpoint]), "the timeline")
    changes: list[tuple[str, datetime]] = []
    for page in pages:
        for event in READ.array(page, "the timeline's page"):
            fields = READ.json_object(event, "the timeline's event")
            if (kind := fields.get("event")) in BASE_CHANGES:
                path = f"the timeline's {kind} event's created_at"
                changes.append((str(fields.get("created_at")), moment(fields.get("created_at"), path)))
    return max(changes, key=lambda change: change[1]) if changes else None


def newest_validation(client: GitHubClient, request: PullRequest) -> tuple[str, datetime] | None:
    """The creation time of the newest Validation run a pull request event started on the head commit, or None."""
    endpoint = (
        f"repos/{request.repository}/actions/workflows/{VALIDATE_WORKFLOW}/runs"
        f"?head_sha={request.head}&event=pull_request&per_page=100"
    )
    answer = READ.json_object(ask(client, ["api", endpoint]), "the Validation runs")
    started: list[tuple[str, datetime]] = []
    for item in READ.array(answer.get("workflow_runs"), "the Validation runs"):
        fields = READ.json_object(item, "a Validation run")
        if fields.get("event") == "pull_request":
            path = "a Validation run's created_at"
            started.append((str(fields.get("created_at")), moment(fields.get("created_at"), path)))
    return max(started, key=lambda run: run[1]) if started else None


def verdict(client: GitHubClient, request: PullRequest, sleep: Callable[[float], None]) -> str:
    """The line the check prints when it passes; a CheckError naming why when it does not."""
    change = newest_base_change(client, request)
    if change is None:
        return "Pull request base: never changed, so no Validation run was asked about."
    attempts = ATTEMPTS if request.action in STARTS_VALIDATION else 1
    run = None
    for attempt in range(attempts):
        if attempt:
            sleep(WAIT_SECONDS)
        run = newest_validation(client, request)
        if run is not None and run[1] > change[1]:
            return (
                f"Pull request base: changed at {change[0]}, and Validation started on {request.head} at {run[0]}, "
                "after it."
            )
    if run is None:
        raise CheckError(
            f"The base changed at {change[0]}, and no Validation run on {request.head} has started since: {RERUN}"
        )
    raise CheckError(
        f"The base changed at {change[0]}, and the newest Validation run on {request.head} started at {run[0]}, "
        f"before it: {RERUN}"
    )


def main(
    argv: list[str] | None = None,
    *,
    environment: Mapping[str, str] | None = None,
    client: GitHubClient | None = None,
    sleep: Callable[[float], None] = time.sleep,
    out: TextIO | None = None,
) -> int:
    """Print whether the pull request's base changed after its newest Validation run started, and return 1 when it
    did, or when an answer cannot be read; any argument is a usage error, exit 2, since it takes none."""
    argparse.ArgumentParser(description="Ask whether a pull request's base changed since Validation ran.").parse_args(
        argv
    )
    out = sys.stdout if out is None else out
    try:
        request = pull_request(os.environ if environment is None else environment)
        line = verdict(client or GitHubClient(), request, sleep)
    except CheckError as error:
        print(f"FAILED {error}", file=out)
        return 1
    print(line, file=out)
    return 0


if __name__ == "__main__":
    run_main(main)
