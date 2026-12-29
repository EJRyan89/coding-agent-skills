"""Tests for tests/pull_request_base.py, which asks GitHub whether a pull request's base changed after its newest
Validation run started."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests" / "validation"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests" / "malformed_input"))

import workflows
from github_client import CommandResult, GitHubClient
from reader_table import module_at

from deployer import platform_support
from tests import pull_request_base

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
ENTRY_POINT = REPOSITORY_ROOT / "tests" / "pull_request_base.py"
# Every repository module the program loads, written out rather than derived, so a new import, and so a module the
# token reaches, fails here until it is named. All are ejryan89-skill-core's; none is a policy module or a suite.
LOADED = [
    f"skills/ejryan89-skill-core/scripts/{module}.py"
    for module in (
        "apple_double",
        "atomic_file",
        "bounded_process",
        "calendar_date",
        "console",
        "device_names",
        "ds_store",
        "executable_locator",
        "file_presence",
        "flat_text",
        "folder_walk",
        "gh_shorthands",
        "github_client",
        "json_reader",
        "json_writer",
        "link_probe",
        "name_lists",
        "nesting_depth",
        "ordinal_case",
        "path_containment",
        "path_keys",
        "process_exit",
        "python_floor",
        "text_lines",
        "typed_fields",
        "whole_number",
    )
]
# Print each repository module the program's imports load, without running its main.
PROBE = (
    "import runpy, sys\n"
    "from pathlib import Path\n"
    "root = Path(sys.argv[2])\n"
    "runpy.run_path(sys.argv[1], run_name='probe')\n"
    "files = (Path(module.__file__).resolve() for module in list(sys.modules.values()) "
    "if getattr(module, '__file__', None))\n"
    "print('\\n'.join(sorted(file.relative_to(root).as_posix() for file in files if file.is_relative_to(root))))\n"
)
SHEPHERD = REPOSITORY_ROOT / ".claude" / "skills" / "shepherd-pull-requests" / "scripts" / "shepherd_pull_requests.py"
REPOSITORY = "example/project"
SHA = "0123456789abcdef0123456789abcdef01234567"
TIMELINE = f"repos/{REPOSITORY}/issues/7/timeline?per_page=100"
RUNS = f"repos/{REPOSITORY}/actions/workflows/validate.yml/runs?head_sha={SHA}&event=pull_request&per_page=100"


def payload(action: str = "synchronize", **changes: object) -> dict[str, object]:
    return {
        "action": action,
        "pull_request": {"number": 7, "head": {"sha": SHA}},
        "repository": {"full_name": REPOSITORY},
        **changes,
    }


def base_change(at: str, event: str = "base_ref_changed") -> dict[str, object]:
    return {"event": event, "created_at": at}


def run(at: str, event: str = "pull_request") -> dict[str, object]:
    return {"event": event, "created_at": at}


class Answers:
    """A gh that answers the timeline with `timeline`'s pages and each ask of the runs with the next of `runs`, the last
    repeated, and records every command it is asked."""

    def __init__(self, timeline: object, runs: Sequence[object] = (), *, failing: str | None = None) -> None:
        self.timeline = timeline
        self.runs = list(runs)
        self.failing = failing
        self.asked: list[list[str]] = []

    def __call__(self, command: Sequence[str]) -> CommandResult:
        self.asked.append(list(command))
        endpoint = next(argument for argument in command if argument.startswith("repos/"))
        if endpoint == self.failing:
            return CommandResult(1, "", "HTTP 403: Resource not accessible by integration")
        if endpoint == TIMELINE:
            return CommandResult(0, json.dumps(self.timeline), "")
        if endpoint == RUNS:
            answer = self.runs.pop(0) if len(self.runs) > 1 else self.runs[0]
            return CommandResult(0, json.dumps(answer), "")
        raise AssertionError(f"asked {command}")

    def endpoints(self) -> list[str]:
        return [next(argument for argument in command if argument.startswith("repos/")) for command in self.asked]


def check(event: object, answers: Answers, waits: list[float] | None = None) -> tuple[int, list[str]]:
    waits = [] if waits is None else waits
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "event.json"
        path.write_text(event if isinstance(event, str) else json.dumps(event), encoding="utf-8")
        out = io.StringIO()
        status = pull_request_base.main(
            [],
            environment={"GITHUB_EVENT_PATH": str(path)},
            client=GitHubClient(runner=answers, sleeper=lambda seconds: None),
            sleep=waits.append,
            out=out,
        )
    return status, out.getvalue().splitlines()


def test_the_program_loads_ejryan89_skill_core_alone_and_no_policy_or_suite() -> None:
    result = subprocess.run(
        [sys.executable, "-B", "-c", PROBE, str(ENTRY_POINT), str(REPOSITORY_ROOT)],
        capture_output=True,
        encoding="utf-8",
        check=False,
        cwd=REPOSITORY_ROOT,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == LOADED


def test_a_base_never_changed_passes_without_asking_about_any_run() -> None:
    answers = Answers([[{"event": "committed"}, {"event": "labeled", "created_at": "2026-01-02T00:00:00Z"}]])
    assert check(payload(), answers) == (0, ["Pull request base: never changed, so no Validation run was asked about."])
    assert answers.endpoints() == [TIMELINE]
    assert answers.asked[0][:4] == ["gh", "api", "--paginate", "--slurp"]


def test_a_title_edit_after_a_base_change_fails_while_validation_ran_only_against_the_old_base() -> None:
    # The issue's reproduction: Validation ran at 10:00, the base changed at 11:00, and a title edit followed, whose
    # event carries no changes.base; an edit starts no Validation, so it is answered at once.
    answers = Answers([[base_change("2026-01-02T11:00:00Z")]], [{"workflow_runs": [run("2026-01-02T10:00:00Z")]}])
    waits: list[float] = []
    status, lines = check(payload("edited", changes={"title": {"from": "old"}}), answers, waits)
    assert (status, waits) == (1, [])
    assert lines == [
        f"FAILED The base changed at 2026-01-02T11:00:00Z, and the newest Validation run on {SHA} started at "
        "2026-01-02T10:00:00Z, before it: push, or close and reopen the pull request, so Validation runs against the "
        "new base."
    ]


def test_a_base_github_changes_by_itself_fails_while_validation_ran_only_against_the_old_base() -> None:
    # GitHub moves a pull request to the next base when its own is merged and deleted, and records no base_ref_changed.
    # A later base change by hand, or one it could not make, leaves the newest change to be judged.
    moved = base_change("2026-01-02T11:00:00Z", "automatic_base_change_succeeded")
    ran = [{"workflow_runs": [run("2026-01-02T10:00:00Z")]}]
    status, lines = check(payload("edited"), Answers([[base_change("2026-01-02T09:00:00Z"), moved]], ran))
    assert status == 1
    assert lines[0].startswith("FAILED The base changed at 2026-01-02T11:00:00Z, and the newest Validation run on ")
    status, lines = check(payload("edited"), Answers([[moved]], [{"workflow_runs": [run("2026-01-02T12:00:00Z")]}]))
    assert (status, lines[0].split(",")[0]) == (0, "Pull request base: changed at 2026-01-02T11:00:00Z")


def test_a_base_change_github_could_not_make_or_a_push_to_the_base_is_no_base_change() -> None:
    kept = [
        base_change("2026-01-02T11:00:00Z", event)
        for event in ("automatic_base_change_failed", "base_ref_force_pushed", "base_ref_deleted")
    ]
    assert check(payload("edited"), Answers([kept])) == (
        0,
        ["Pull request base: never changed, so no Validation run was asked about."],
    )


def test_validation_started_after_the_newest_base_change_passes() -> None:
    timeline = [[base_change("2026-01-02T09:00:00Z")], [base_change("2026-01-02T11:00:00Z")]]
    answers = Answers(timeline, [{"workflow_runs": [run("2026-01-02T12:00:00Z"), run("2026-01-02T10:00:00Z")]}])
    assert check(payload(), answers) == (
        0,
        [
            f"Pull request base: changed at 2026-01-02T11:00:00Z, and Validation started on {SHA} at "
            "2026-01-02T12:00:00Z, after it."
        ],
    )
    assert answers.endpoints() == [TIMELINE, RUNS]


def test_a_push_waits_for_its_own_validation_run_to_be_created() -> None:
    # A push starts this check and Validation at once, so the run for the new head may not exist yet when it asks.
    answers = Answers(
        [[base_change("2026-01-02T11:00:00Z")]],
        [{"workflow_runs": []}, {"workflow_runs": [run("2026-01-02T11:30:00Z")]}],
    )
    waits: list[float] = []
    status, lines = check(payload("synchronize"), answers, waits)
    assert (status, waits) == (0, [pull_request_base.WAIT_SECONDS])
    assert lines[-1].endswith("started on " + SHA + " at 2026-01-02T11:30:00Z, after it.")


def test_a_push_whose_validation_never_starts_after_the_base_change_fails_after_its_waits() -> None:
    answers = Answers([[base_change("2026-01-02T11:00:00Z")]], [{"workflow_runs": []}])
    waits: list[float] = []
    status, lines = check(payload("reopened"), answers, waits)
    assert status == 1
    assert waits == [pull_request_base.WAIT_SECONDS] * (pull_request_base.ATTEMPTS - 1)
    assert answers.endpoints() == [TIMELINE, *[RUNS] * pull_request_base.ATTEMPTS]
    assert lines == [
        f"FAILED The base changed at 2026-01-02T11:00:00Z, and no Validation run on {SHA} has started since: push, or "
        "close and reopen the pull request, so Validation runs against the new base."
    ]


def test_a_run_no_pull_request_event_started_does_not_count() -> None:
    answers = Answers(
        [[base_change("2026-01-02T11:00:00Z")]],
        [{"workflow_runs": [run("2026-01-02T12:00:00Z", "push"), run("2026-01-02T10:00:00Z")]}],
    )
    status, lines = check(payload("edited"), answers)
    assert status == 1
    assert "started at 2026-01-02T10:00:00Z, before it" in lines[0]


def test_times_are_compared_as_times_not_as_text() -> None:
    answers = Answers([[base_change("2026-01-02T11:00:00Z")]], [{"workflow_runs": [run("2026-01-02T12:00:00+01:00")]}])
    assert check(payload("edited"), answers)[0] == 1


@pytest.mark.parametrize(
    ("event", "answers", "reason"),
    [
        pytest.param("{", Answers([[]]), "the event payload event.json cannot be read", id="a payload that is no JSON"),
        pytest.param(
            "[]", Answers([[]]), "FAILED event.json must be an object, found an array", id="a payload that is no object"
        ),
        pytest.param(
            {"pull_request": {"head": {"sha": SHA}}, "repository": {"full_name": REPOSITORY}},
            Answers([[]]),
            "event.json.pull_request.number",
            id="no pull request number",
        ),
        pytest.param(
            {"pull_request": {"number": 7, "head": {}}, "repository": {"full_name": REPOSITORY}},
            Answers([[]]),
            "event.json.pull_request.head.sha",
            id="no head commit",
        ),
        pytest.param(
            {"pull_request": {"number": 7, "head": {"sha": SHA}}},
            Answers([[]]),
            "event.json.repository",
            id="no repository",
        ),
        pytest.param(payload(), Answers([[]], failing=TIMELINE), "HTTP 403", id="a timeline gh cannot read"),
        pytest.param(
            payload(), Answers({"event": "labeled"}), "the timeline", id="a timeline that is no list of pages"
        ),
        pytest.param(
            payload(),
            Answers([[{"event": "base_ref_changed"}]]),
            "the timeline's base_ref_changed event's created_at",
            id="a base change with no time",
        ),
        pytest.param(
            payload(),
            Answers([[{"event": "automatic_base_change_succeeded"}]]),
            "the timeline's automatic_base_change_succeeded event's created_at",
            id="a base change GitHub made with no time",
        ),
        pytest.param(
            payload(),
            Answers([[base_change("yesterday")]]),
            "the timeline's base_ref_changed event's created_at",
            id="a base change whose time is no time",
        ),
        pytest.param(
            payload(),
            Answers([[base_change("2026-W01-5T11:00:00Z")]]),
            "an ISO 8601 time with its offset",
            id="a base change whose time is a week date",
        ),
        pytest.param(
            payload(),
            Answers([[base_change("2026-01-02T11:00:00")]]),
            "an ISO 8601 time with its offset",
            id="a base change whose time has no offset",
        ),
        pytest.param(
            payload(),
            Answers([[base_change("2026-01-02T11:00:00Z")]], failing=RUNS),
            "HTTP 403",
            id="runs gh cannot read",
        ),
        pytest.param(
            payload(),
            Answers([[base_change("2026-01-02T11:00:00Z")]], [{"runs": []}]),
            "the Validation runs",
            id="runs that are no list",
        ),
        pytest.param(
            payload(),
            Answers([[base_change("2026-01-02T11:00:00Z")]], [{"workflow_runs": [{"event": "pull_request"}]}]),
            "a Validation run's created_at",
            id="a run with no time",
        ),
    ],
)
def test_an_answer_that_cannot_be_read_fails_naming_it(event: object, answers: Answers, reason: str) -> None:
    status, lines = check(event, answers)
    assert status == 1
    assert len(lines) == 1, lines
    assert lines[0].startswith("FAILED "), lines
    assert reason in lines[0], lines


def test_an_event_payload_that_is_not_there_fails_without_asking_github(tmp_path: Path) -> None:
    answers = Answers([[]])
    out = io.StringIO()
    missing = tmp_path / "event.json"
    environment = {"GITHUB_EVENT_PATH": str(missing)}
    status = pull_request_base.main([], environment=environment, client=GitHubClient(runner=answers), out=out)
    assert status == 1
    (line,) = out.getvalue().splitlines()
    assert line.startswith("FAILED the event payload event.json cannot be read: "), line
    assert answers.asked == []


def test_no_event_payload_fails_without_asking_github() -> None:
    answers = Answers([[]])
    out = io.StringIO()
    status = pull_request_base.main([], environment={}, client=GitHubClient(runner=answers), out=out)
    assert status == 1
    assert out.getvalue().splitlines() == [
        "FAILED GITHUB_EVENT_PATH names no event payload, so the pull request's base cannot be checked"
    ]
    assert answers.asked == []


@pytest.mark.parametrize("argument", ["--full", "extra"])
def test_any_argument_is_a_usage_error_before_github_is_asked(
    argument: str, capsys: pytest.CaptureFixture[str]
) -> None:
    answers = Answers([[]])
    with pytest.raises(SystemExit) as raised:
        pull_request_base.main([argument], environment={}, client=GitHubClient(runner=answers))
    assert raised.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err
    assert answers.asked == []


def shepherd_check(log: str) -> str | None:
    """The check the shepherd names a red title and body check by, read from a job log as its judge_text reads it."""
    shepherd = module_at(SHEPHERD)
    check: str | None = shepherd.first_failing_check(shepherd.log_lines(log))
    return check


def text_step(name: str) -> str:
    """The script of the title-and-body job's step by its name, read from the workflow as it runs."""
    tree = workflows.read_workflow(
        (REPOSITORY_ROOT / ".github" / "workflows" / "pull-request-text.yml").read_text(encoding="utf-8")
    )
    steps = workflows._steps(workflows._mapping(tree, "jobs", "title-and-body"))
    (step,) = [found for found in steps if found.get("name") == name]
    script = step["run"]
    assert isinstance(script, str), step
    return script


def bash_run(script: str, environment: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """The script run as GitHub runs a step's, under Bash with -e."""
    bash = platform_support.find_bash()
    if bash is None:
        pytest.fail("Bash is a validation prerequisite")
    return subprocess.run(
        [bash, "-e", "-c", script],
        env={**os.environ, **environment},
        capture_output=True,
        encoding="utf-8",
        check=False,
    )


@pytest.mark.parametrize("result", ["failure", "cancelled", "skipped"])
def test_a_base_check_that_did_not_pass_is_named_by_the_shepherd(result: str) -> None:
    # The required job's gate step fails while the base job did not pass, and its log names the base check where the
    # shepherd reads a failing check's name, so its DEFECT line names it too.
    completed = bash_run(text_step("Require the base check to pass"), {"BASE": result})
    assert completed.returncode == 1, completed
    assert f"::error::The base check did not pass: {result}." in completed.stdout.splitlines()
    assert shepherd_check(completed.stdout) == "Pull request base"


def test_the_refusal_of_a_base_change_is_named_by_the_shepherd() -> None:
    # The checking step refuses the edit that changes the base before it reads the text. Its branch is run alone, the
    # lines between its jq test and its fi, so no jq is needed, and its log names the base check as the gate's does.
    lines = text_step("Check the title and the body").splitlines()
    (opening,) = [index for index, line in enumerate(lines) if line.startswith("if jq ") and ".changes.base" in line]
    closing = lines.index("fi", opening)
    completed = bash_run("\n".join(lines[opening + 1 : closing]), {})
    assert completed.returncode == 1, completed
    assert completed.stdout.splitlines()[0].startswith("::error::The base changed"), completed
    assert shepherd_check(completed.stdout) == "Pull request base"
